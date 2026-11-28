"""16 kHz / 单声道 / float32 采集 + 环形缓冲（S3a「听」的输入端）。

线程模型（``ARCHITECTURE.md`` §3.1 的 ``voice.capture`` 那一行）
------------------------------------------------------------------
::

    sounddevice 回调线程     只做 indata[:, 0].copy() + queue.put_nowait
            │
            ▼  queue.Queue（有界，满了丢最旧并计数，绝不在回调里阻塞）
    pipeline 线程（service_listen 的 AsyncLoopThread）
            ├─ 写 RingBuffer（0.5 s 滑窗，给 VAD 的 pad 用）
            └─ 喂 KWS / VAD

**硬规则**：回调里不许做任何重活——不写日志、不做推理、不做格式转换、不碰 asyncio。
本文件把这条规则集中到 :meth:`AudioCapture._on_block`：它只做「暂停判定 → copy → 入队」，
并在 :meth:`AudioCapture._on_block` 的 docstring 里写死。

为什么还支持「注入源」
----------------------
自证脚本（``selfcheck_s3a.py``）需要在**无人值守**的机器上跑出可复现的结果，
所以采集层抽象出 :class:`BlockSource`：真实麦克风（:class:`SoundDeviceSource`）、
WAV 文件回放（:class:`WavFileSource`）。**两者之后走同一条队列/同一个 ring/
同一套 KWS-VAD-ASR**，所以注入路径证明的是真链路，不是另一条假链路。
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

__all__ = [
    "SAMPLE_RATE",
    "BLOCK_SIZE",
    "MS_PER_BLOCK",
    "CaptureError",
    "DeviceInfo",
    "RingBuffer",
    "AudioCapture",
    "BlockSource",
    "SoundDeviceSource",
    "WavFileSource",
    "list_input_devices",
    "default_input_device",
]

log = logging.getLogger("voice.capture")

#: 采集参数（与 ``ARCHITECTURE.md`` §7 一致：16 kHz / mono / float32 / blocksize 512 = 32 ms）
SAMPLE_RATE = 16_000
BLOCK_SIZE = 512
#: 一个块覆盖的毫秒数（512 / 16000 * 1000 = 32 ms）
MS_PER_BLOCK = BLOCK_SIZE * 1000.0 / SAMPLE_RATE


class CaptureError(RuntimeError):
    """采集打不开/掉了。**必须抛给上层**，不许静默降级成「听不到」。"""


# --------------------------------------------------------------------------- #
# 设备枚举
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class DeviceInfo:
    index: int
    name: str
    hostapi: str
    max_input_channels: int
    default_samplerate: float
    default: bool = False

    def line(self) -> str:
        mark = "  <-- default" if self.default else ""
        return (f"{self.index:>3} | in {self.max_input_channels:>2} | "
                f"{self.default_samplerate:>6.0f} Hz | {self.hostapi:<22} | {self.name}{mark}")


def _sd() -> Any:
    """延迟导入 sounddevice：单元测试不需要声卡也能 import 本模块。"""
    try:
        import sounddevice as sd  # noqa: PLC0415
    except Exception as exc:                                  # noqa: BLE001
        raise CaptureError(f"sounddevice 不可用: {type(exc).__name__}: {exc}") from exc
    return sd


def list_input_devices() -> list[DeviceInfo]:
    """枚举**有输入通道**的设备（没有声卡时抛 :class:`CaptureError`）。"""
    sd = _sd()
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = None
        try:
            default_in = int(sd.default.device[0])
        except Exception:                                     # noqa: BLE001
            default_in = None
    except Exception as exc:                                  # noqa: BLE001
        raise CaptureError(f"枚举音频设备失败: {type(exc).__name__}: {exc}") from exc

    out: list[DeviceInfo] = []
    for index, dev in enumerate(devices):
        channels = int(dev.get("max_input_channels", 0))
        if channels <= 0:
            continue
        hostapi_index = int(dev.get("hostapi", -1))
        hostapi_name = hostapis[hostapi_index]["name"] if 0 <= hostapi_index < len(hostapis) else "?"
        out.append(DeviceInfo(
            index=index,
            name=str(dev.get("name", "")),
            hostapi=hostapi_name,
            max_input_channels=channels,
            default_samplerate=float(dev.get("default_samplerate", 0.0)),
            default=(index == default_in),
        ))
    return out


def default_input_device() -> int | None:
    """系统默认输入设备下标；没有可用输入返回 ``None``。"""
    try:
        sd = _sd()
        index = int(sd.default.device[0])
        if index < 0:
            return None
        dev = sd.query_devices(index)
        return index if int(dev.get("max_input_channels", 0)) > 0 else None
    except Exception:                                         # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
# 环形缓冲
# --------------------------------------------------------------------------- #
class RingBuffer:
    """定长环形缓冲：单写者（pipeline 线程）、可多读者快照。

    VAD 判定开口时要回填 ``pad_ms``（200 ms）之前的音频，就靠它。
    """

    def __init__(self, capacity_samples: int = SAMPLE_RATE) -> None:
        if capacity_samples <= 0:
            raise ValueError("capacity_samples must be > 0")
        self._buf = np.zeros(int(capacity_samples), dtype=np.float32)
        self._pos = 0
        self._filled = 0
        self.total_written = 0

    @property
    def capacity(self) -> int:
        return int(self._buf.size)

    @property
    def filled(self) -> int:
        return self._filled

    def clear(self) -> None:
        self._buf[:] = 0.0
        self._pos = 0
        self._filled = 0

    def write(self, block: np.ndarray) -> None:
        """写入一块（单写者；多写者请自己加锁，本类不负责）。"""
        data = np.asarray(block, dtype=np.float32).reshape(-1)
        n = int(data.size)
        if n <= 0:
            return
        self.total_written += n
        if n >= self.capacity:
            self._buf[:] = data[-self.capacity:]
            self._pos = 0
            self._filled = self.capacity
            return
        end = self._pos + n
        if end <= self.capacity:
            self._buf[self._pos:end] = data
        else:
            first = self.capacity - self._pos
            self._buf[self._pos:] = data[:first]
            self._buf[: end - self.capacity] = data[first:]
        self._pos = end % self.capacity
        self._filled = min(self.capacity, self._filled + n)

    def last(self, samples: int) -> np.ndarray:
        """取最近 ``samples`` 个采样点的**拷贝**（不足则从头给全）。"""
        want = max(0, min(int(samples), self._filled))
        if want == 0:
            return np.zeros(0, dtype=np.float32)
        start = (self._pos - want) % self.capacity
        if start < self._pos and start + want <= self.capacity:
            return self._buf[start:start + want].copy()
        tail = self._buf[start:].copy()
        head = self._buf[:(want - tail.size)].copy()
        return np.concatenate([tail, head])

    def snapshot(self) -> np.ndarray:
        """整段拷贝（调试/自证用，正常链路别每块调）。"""
        return self.last(self._filled)


# --------------------------------------------------------------------------- #
# 采集源：真实麦克风 / WAV 回放（自证注入）
# --------------------------------------------------------------------------- #
class BlockSource(Protocol):
    """往 ``on_block`` 推 16 kHz mono float32 块的源。"""

    name: str

    def start(self) -> None: ...
    def stop(self) -> None: ...


class SoundDeviceSource:
    """真实麦克风源。回调里只把数据交给 ``on_block``（由 capture 保证只 copy+入队）。"""

    name = "sounddevice"

    def __init__(
        self,
        on_block: Callable[[np.ndarray], None],
        *,
        device: int | str | None = None,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = BLOCK_SIZE,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.on_block = on_block
        self.device = device
        self.samplerate = int(samplerate)
        self.blocksize = int(blocksize)
        self.on_status = on_status
        self._stream: Any | None = None
        self.overflow_blocks = 0
        self.callback_errors = 0

    def start(self) -> None:
        sd = _sd()
        try:
            sd.check_input_settings(
                device=self.device, samplerate=self.samplerate, channels=1, dtype="float32"
            )
        except Exception as exc:                              # noqa: BLE001
            raise CaptureError(
                f"麦克风打不开（device={self.device!r}, {self.samplerate} Hz mono float32）: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            # ---- 音频回调：只准 copy + 入队（本函数由 sounddevice 的实时线程调用）----
            if status:
                self.overflow_blocks += 1
                if self.on_status is not None and self.overflow_blocks % 50 == 1:
                    self.on_status(f"capture status: {status}")
            try:
                self.on_block(np.array(indata[:, 0], dtype=np.float32, copy=True))
            except Exception:                                 # noqa: BLE001
                # 回调里不许抛（会把 PortAudio 线程带崩），记数即可。
                self.callback_errors += 1

        try:
            self._stream = sd.InputStream(
                device=self.device,
                samplerate=self.samplerate,
                channels=1,
                dtype="float32",
                blocksize=self.blocksize,
                callback=_callback,
            )
            self._stream.start()
        except Exception as exc:                              # noqa: BLE001
            raise CaptureError(
                f"打开麦克风流失败（device={self.device!r}）: {type(exc).__name__}: {exc}"
            ) from exc

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception:                                     # noqa: BLE001
            log.debug("关闭麦克风流时出错", exc_info=True)


def read_wav_16k(path: str | Path) -> np.ndarray:
    """读常见格式（wav/mp3/flac）音频 → 16 kHz mono float32。

    ``soundfile`` 0.14 自带 libsndfile（Windows 包支持 mp3），所以 ``resources/audio_reference/*.mp3``
    可以直接当自证素材；读不了时给出**明确的**错误。
    """
    try:
        import soundfile as sf  # noqa: PLC0415
    except Exception as exc:                                  # noqa: BLE001
        raise CaptureError(f"读音频需要 soundfile: {type(exc).__name__}: {exc}") from exc
    p = Path(path)
    try:
        data, sr = sf.read(str(p), dtype="float32", always_2d=True)
    except Exception as exc:                                  # noqa: BLE001
        raise CaptureError(f"读不了音频 {p}: {type(exc).__name__}: {exc}") from exc
    mono = data.mean(axis=1).astype(np.float32, copy=False)
    if int(sr) == SAMPLE_RATE:
        return mono
    # 16k 目标；不用 scipy（依赖没装），用线性插值——自证素材够用。
    n_out = int(round(mono.size * SAMPLE_RATE / float(sr)))
    if n_out <= 0:
        return np.zeros(0, dtype=np.float32)
    x_old = np.arange(mono.size, dtype=np.float64)
    x_new = np.linspace(0.0, mono.size - 1.0, n_out)
    return np.interp(x_new, x_old, mono).astype(np.float32)


class WavFileSource:
    """**自证注入源**：按真实时间节奏把 WAV 文件喂进采集链路（可接多个文件 + 中间插静音）。

    这不是「另一条假链路」：它把块推进同一个 :class:`AudioCapture` 队列，
    之后和麦克风完全同一条 KWS/VAD/ASR 路径。
    """

    name = "wav-inject"

    def __init__(
        self,
        on_block: Callable[[np.ndarray], None],
        files: Sequence[str | Path],
        *,
        gap_s: float = 0.8,
        loop: bool = False,
        realtime: bool = True,
        blocksize: int = BLOCK_SIZE,
        lead_silence_s: float = 0.3,
        tail_silence_s: float = 0.8,
    ) -> None:
        if not files:
            raise ValueError("WavFileSource 至少需要一个文件")
        self.on_block = on_block
        self.files = [Path(f) for f in files]
        self.gap_s = max(0.0, float(gap_s))
        self.loop = bool(loop)
        self.realtime = bool(realtime)
        self.blocksize = int(blocksize)
        self.lead_silence_s = max(0.0, float(lead_silence_s))
        self.tail_silence_s = max(0.0, float(tail_silence_s))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.finished = threading.Event()
        self.audio: list[np.ndarray] = []          # 自证统计：一共喂了多少

    # -- 内部 ---------------------------------------------------------- #
    def _silence(self, seconds: float) -> np.ndarray:
        return np.zeros(int(self.blocksize * max(1, round(seconds * SAMPLE_RATE / self.blocksize))),
                        dtype=np.float32)

    def _push_stream(self, data: np.ndarray) -> bool:
        """按 32 ms 块推进；``realtime=False`` 时不睡（单测）。返回 False = 被叫停。"""
        for start in range(0, data.size, self.blocksize):
            if self._stop.is_set():
                return False
            block = np.array(data[start:start + self.blocksize], dtype=np.float32, copy=True)
            if block.size < self.blocksize:                 # 尾块补零
                block = np.concatenate([block, np.zeros(self.blocksize - block.size, np.float32)])
            self.on_block(block)
            if self.realtime:
                # 绝对时基，避免 sleep 漂移累积
                self._deadline += block.size / SAMPLE_RATE
                wait = self._deadline - time.monotonic()
                if wait > 0:
                    self._stop.wait(wait)
        return True

    def _run(self) -> None:
        try:
            self._deadline = time.monotonic()
            if not self._push_stream(self._silence(self.lead_silence_s)):
                return
            while not self._stop.is_set():
                for path in self.files:
                    if self._stop.is_set():
                        return
                    data = read_wav_16k(path)
                    self.audio.append(data)
                    if not self._push_stream(data):
                        return
                    if not self._push_stream(self._silence(self.gap_s)):
                        return
                if not self.loop:
                    break
            if not self._stop.is_set() and self.tail_silence_s > 0:
                self._push_stream(self._silence(self.tail_silence_s))
        finally:
            self.finished.set()

    # -- 生命周期 ------------------------------------------------------ #
    def start(self) -> None:
        self._stop.clear()
        self.finished.clear()
        self._thread = threading.Thread(target=self._run, name="wav-inject", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.finished.set()
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None

    @property
    def duration_s(self) -> float:
        return sum(d.size for d in self.audio) / SAMPLE_RATE if self.audio else 0.0


# --------------------------------------------------------------------------- #
# 采集主体
# --------------------------------------------------------------------------- #
class AudioCapture:
    """把「设备/注入源 → 有界队列」这一段包好，下游只跟队列和 ring 打交道。

    回调/源线程只调 :meth:`_on_block`；:meth:`drain` / :meth:`drain_wait` 由 pipeline 线程调。
    """

    def __init__(
        self,
        *,
        device: int | str | None = None,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = BLOCK_SIZE,
        max_queue_blocks: int = 128,
        ring_capacity_s: float = 0.5,
        source: BlockSource | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.device = device
        self.samplerate = int(samplerate)
        self.blocksize = int(blocksize)
        self.max_queue_blocks = int(max_queue_blocks)
        self.ring = RingBuffer(int(self.samplerate * ring_capacity_s))
        self.on_status = on_status
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=self.max_queue_blocks)
        self._paused = threading.Event()
        self._source = source
        self._started = False
        self.blocks_captured = 0
        self.blocks_dropped_paused = 0
        self.blocks_dropped_full = 0
        self.last_block_ts: float | None = None
        self.peak_since_drain = 0.0
        self.total_samples = 0

    # -- 源线程唯一入口：只准 copy + 入队 --------------------------------- #
    def _on_block(self, block: np.ndarray) -> None:
        """**音频回调路径的唯一入口。这里只准：暂停判定 → 入队。**

        不许：写日志、做推理、做重采样、加锁等重活、碰 asyncio。
        块已经由源线程 copy 过（``np.array(..., copy=True)``），这里不再二次 copy。
        """
        if self._paused.is_set():
            self.blocks_dropped_paused += 1
            return
        try:
            self._q.put_nowait(block)
        except queue.Full:
            # 队列满 = 下游卡了；丢最旧，绝不阻塞回调线程。
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self.blocks_dropped_full += 1
            try:
                self._q.put_nowait(block)
            except queue.Full:
                pass

    # -- 生命周期 ------------------------------------------------------ #
    def open(self) -> None:
        if self._started:
            return
        if self._source is None:
            self._source = SoundDeviceSource(
                self._on_block,
                device=self.device,
                samplerate=self.samplerate,
                blocksize=self.blocksize,
                on_status=self.on_status,
            )
        self._source.start()
        self._started = True
        log.info("采集已打开: %s (device=%r, %d Hz mono float32)", self._source.name,
                 self.device, self.samplerate)

    def close(self) -> None:
        """幂等关闭。"""
        source, self._source = self._source, None
        self._started = False
        if source is not None:
            try:
                source.stop()
            except Exception:                                 # noqa: BLE001
                log.debug("关闭采集源出错", exc_info=True)
        self._drain_discard()
        log.info("采集已关闭: captured=%d paused_dropped=%d queue_dropped=%d",
                 self.blocks_captured, self.blocks_dropped_paused, self.blocks_dropped_full)

    @property
    def source_name(self) -> str:
        return self._source.name if self._source is not None else "none"

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def set_paused(self, paused: bool, *, reason: str = "") -> bool:
        """暂停/恢复采集。**幂等**；返回是否有状态变化（给日志用）。

        暂停时回调直接丢块（连 copy 都不做），所以「播放中的声音」根本进不了链路。
        """
        paused = bool(paused)
        changed = paused != self._paused.is_set()
        if not changed:
            return False
        if paused:
            self._paused.set()
            log.info("采集暂停 (reason=%s, captured=%d)", reason or "-", self.blocks_captured)
        else:
            self._paused.clear()
            log.info("采集恢复 (reason=%s, 暂停期间丢弃块=%d)",
                     reason or "-", self.blocks_dropped_paused)
        return True

    # -- 下游（pipeline 线程）------------------------------------------ #
    def drain(self, max_blocks: int = 64) -> list[np.ndarray]:
        """非阻塞取一批块（并写 ring 缓冲）。"""
        out: list[np.ndarray] = []
        for _ in range(max(1, int(max_blocks))):
            try:
                block = self._q.get_nowait()
            except queue.Empty:
                break
            out.append(block)
            self.ring.write(block)
            self.blocks_captured += 1
            self.total_samples += int(block.size)
            self.last_block_ts = time.monotonic()
            peak = float(np.abs(block).max()) if block.size else 0.0
            if peak > self.peak_since_drain:
                self.peak_since_drain = peak
        return out

    def drain_wait(self, timeout_s: float = 0.05, max_blocks: int = 64) -> list[np.ndarray]:
        """阻塞等第一块（最多 ``timeout_s``），然后尽量多取。给 pipeline 的 asyncio.to_thread 用。"""
        first: np.ndarray | None = None
        try:
            first = self._q.get(timeout=max(0.0, float(timeout_s)))
        except queue.Empty:
            return []
        out: list[np.ndarray] = [first]
        for _ in range(max(1, int(max_blocks)) - 1):
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                break
        for block in out:
            self.ring.write(block)
            self.blocks_captured += 1
            self.total_samples += int(block.size)
            self.last_block_ts = time.monotonic()
            peak = float(np.abs(block).max()) if block.size else 0.0
            if peak > self.peak_since_drain:
                self.peak_since_drain = peak
        return out

    def discard_pending(self) -> int:
        """丢弃队列里还没处理的块（暂停/热键抢占时用），返回丢弃数量。"""
        dropped = 0
        while True:
            try:
                self._q.get_nowait()
                dropped += 1
            except queue.Empty:
                return dropped

    def _drain_discard(self) -> None:
        self.discard_pending()

    def stats(self) -> dict[str, Any]:
        return {
            "source": self.source_name,
            "device": self.device,
            "paused": self.paused,
            "blocks_captured": self.blocks_captured,
            "blocks_dropped_paused": self.blocks_dropped_paused,
            "blocks_dropped_full": self.blocks_dropped_full,
            "queue_len": self._q.qsize(),
            "seconds_captured": round(self.total_samples / float(self.samplerate), 3),
            "ring_filled": self.ring.filled,
        }
