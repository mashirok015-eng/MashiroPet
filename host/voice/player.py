# -*- coding: utf-8 -*-
"""播放：``sounddevice`` 输出流 + 打断 + 口型发帧（``at`` = 实际播放位置）+ null sink 静音开关。

口型（**移植 BandoriPet**，见 ``host/voice/viseme.py`` 的移植说明）
-----------------------------------------------------------------
* 音频回调里按 BandoriPet 原逻辑抬高 ``level``（只有抬升即时，块语义与 PortAudio 回调一致）；
* 每 **33 ms** 定时调 :meth:`LipSyncState.emit_level` → 发一帧 ``(mouth_open, mouth_form)``；
* **``at`` 用实际播放位置**：``已播采样数 / sample_rate``（不是 ``seq/30``）；
* 首帧**不提前发**：等「已播采样数 > 0」才发 seq0 并用该位置当 ``at``
  （修掉真机 seq0→seq1 的 200 ms 空档，避免 pet 进入「全判迟到」）；
* 播完判定照抄原 ``_emit_level``：音频送完 + 当前块播完 + ``level < 0.01`` → 发 ``(0.0, 0.0)`` 收尾。

静音开关（用户投诉：自证/测试不能直接出声）
--------------------------------------------
* 配置 ``voice.mute`` 或环境 ``BANDORIPET_NO_AUDIO=1`` → **null sink**：照常按真实时间推进
  「已播采样数」、照常跑口型状态机，只是不写音频设备；
* 自证默认 null sink；只有显式 ``--real-audio`` 才真放（见 ``selfcheck_s3b.py``）。

线程模型（D-001：音频回调里绝不做重活）
--------------------------------------
::

    调用线程 (asyncio.to_thread): decode wav → 准备采样 → 等播完/收尾
    PortAudio 回调线程:           从采样缓冲 copy 一块 + 能量/口型基准更新（原 _audio_callback）
    emitter 线程 (33 ms):         调 LipSyncState.emit_level → 发 LipFrame（at=已播位置）
    上层 (service_speak):         SpeakStart/帧/SpeakEnd 由 emitter 与返回值驱动

失败降级：设备打不开 → 切换默认设备重试一次 → 仍失败走静音虚拟输出（口型照发、不崩）。
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from host.voice import viseme

__all__ = [
    "BLOCK_MS",
    "PlayResult",
    "Player",
    "PlayerError",
    "SequenceItem",
    "decode_wav",
    "no_audio_requested",
]

log = logging.getLogger("voice.player")

#: 虚拟/null sink 每次推进的块长（毫秒）。5 ms：已播采样数足够细。
BLOCK_MS = 5.0

#: 等播放结束后的排空时间上限（秒）。
DRAIN_MAX_S = 0.35

#: emitter 轮询间隔（秒）：比 33 ms 细得多，才不会有 200 ms 级空档。
LIP_POLL_S = 0.002

#: 收尾等待：音频送完后 level 从 0.55 衰减到 <0.01 约 7 帧（233 ms），留足余量。
LIP_TAIL_TIMEOUT_S = 1.5

#: 边播边续（D-006k hybrid）的总兜底：后端长尾再久也不许把播放线程永久挂住。
LIVE_MAX_S = 600.0

#: 静音开关环境变量（用户投诉「测试语音直接外放」）。
NO_AUDIO_ENV = "BANDORIPET_NO_AUDIO"


def no_audio_requested(env: dict[str, str] | None = None) -> bool:
    """环境变量静音开关：``BANDORIPET_NO_AUDIO=1/true/yes/on`` → True。"""
    environ = os.environ if env is None else env
    value = str(environ.get(NO_AUDIO_ENV, "") or "").strip().lower()
    return value in ("1", "true", "yes", "on")


class PlayerError(RuntimeError):
    """播放失败（wav 解不开 / 设备彻底不可用且不允许静音）。"""


# --------------------------------------------------------------------------- #
# wav 解码
# --------------------------------------------------------------------------- #
def decode_wav(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    """wav 字节 → ``(float32 audio, samplerate)``（``(n,)`` 或 ``(n, channels)``）。"""
    if not wav_bytes:
        raise PlayerError("空音频（0 字节）")
    try:
        import soundfile as sf                                   # noqa: PLC0415
    except ImportError as exc:                                   # pragma: no cover
        raise PlayerError("缺 soundfile（不能解码 wav）") from exc
    try:
        audio, rate = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
    except Exception as exc:                                     # noqa: BLE001
        raise PlayerError(f"wav 解码失败：{exc}") from exc
    data = np.ascontiguousarray(np.asarray(audio, dtype=np.float32))
    if data.ndim > 2:
        raise PlayerError(f"音频维度不对：shape={data.shape}")
    if data.size == 0:
        raise PlayerError("wav 解出来是 0 个采样")
    rate = int(rate)
    if rate <= 0:
        raise PlayerError(f"wav 采样率不合法：{rate}")
    return np.nan_to_num(data, nan=0.0, posinf=1.0, neginf=-1.0), rate


def _mono_view(data: np.ndarray) -> np.ndarray:
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    return arr.reshape(-1)


# --------------------------------------------------------------------------- #
# 结果
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PlayResult:
    """一句播放的结果。"""

    played_s: float
    interrupted: bool
    silent: bool = False
    muted: bool = False
    device: str = ""
    frames_emitted: int = 0
    underruns: int = 0
    device_fallbacks: int = 0

    @property
    def ok(self) -> bool:
        return not self.silent


@dataclass(frozen=True, slots=True)
class SequenceItem:
    """连续播放队列里的一段：wav + 本段 TTS 文本（口型 viseme 来源）+ 语言（单元速率）。

    ``at`` 时钟**跨段连续**（拼接成一条采样流，不按段 reset）：30 Hz 口型不重置，
    句间没有「再打开设备/等合成」的空档（D-006i）。
    """

    wav: bytes
    text: str = ""
    language: str = ""


@dataclass(frozen=True, slots=True)
class _LipChunk:
    """拼接音频里一段的采样边界（口型 viseme 队列按段切换，``at`` 时钟不 reset）。"""

    start: int
    end: int
    text: str = ""
    language: str = ""


# --------------------------------------------------------------------------- #
# 一次播放的内部状态（音频回调 / null sink / emitter 共享）
# --------------------------------------------------------------------------- #
class _Playback:
    """采样缓冲 + 已播采样数 + BandoriPet 口型状态机。"""

    def __init__(
        self,
        audio: np.ndarray,
        rate: int,
        fps: float,
        on_frame: Callable[[int, float, float, float], None] | None,
        on_start: Callable[[], None] | None,
        chunks: tuple[_LipChunk, ...] | None = None,
        max_open: float | None = None,
    ) -> None:
        self.rate = int(rate)
        self.fps = float(fps)
        channels = 1 if audio.ndim == 1 else int(audio.shape[1])
        self.channels = max(1, channels)
        samples = np.asarray(audio, dtype=np.float32)
        if samples.ndim == 1:
            samples = samples.reshape(-1, 1)
        self.samples = np.ascontiguousarray(samples)
        self.frame_count = int(self.samples.shape[0])
        self.duration_s = self.frame_count / float(self.rate)
        self.on_frame = on_frame
        self.on_start = on_start
        #: 连续播放多段（D-006i）：每段采样边界；``None`` = 单段旧语义（一次 begin_chunk）。
        self.chunks = chunks
        self._chunk_index = 0
        self._chunk_started = False
        #: 移植的口型状态机（viseme.py，BandoriPet GPL-3.0）。
        self.sync = viseme.LipSyncState(max_open=max_open)
        #: BandoriPet 原实现每块音频回调都更新 level/pose；null sink 的块长。
        self.block = max(256, int(round(self.rate * BLOCK_MS / 1000.0)))
        self.lock = threading.Lock()
        self.consumed = 0                      # 已播采样数（口型 at 的唯一来源）
        self.sent_frames = 0
        self.underruns = 0
        self.started = False
        self.done = threading.Event()          # 全部采样都已送设备
        self.lip_finished = threading.Event()  # 口型收尾（原：(0,0) 发完）
        self.abort = threading.Event()         # 打断
        self.error: BaseException | None = None
        self.frames_emitted = 0
        self.start_emitted = False

    # -- 音频回调 / null sink 只调这一个 -----------------------------------
    def feed(self, outdata: np.ndarray | None, frames: int) -> None:
        """把最多 ``frames`` 个采样送出去，并按 BandoriPet 原逻辑更新口型状态。"""
        frames = int(frames)
        if frames <= 0:
            return
        with self.lock:
            start = self.consumed
            end = min(start + frames, self.frame_count)
            count = max(0, end - start)
            chunk = self.samples[start:end]
            if outdata is not None:
                if count:
                    if outdata.ndim == 1:
                        outdata[:count] = chunk[:, 0]
                    else:
                        outdata[:count, :] = chunk
                if count < frames:
                    outdata[count:] = 0
            self.consumed = end
            self.sent_frames += frames
            done = end >= self.frame_count
            finished_early = count < frames
        if count:
            if self.chunks is None:
                # 单段旧语义：原 _audio_callback —— 能量抬高 + _update_mouth_pose_for_range
                self.sync.feed_audio(chunk)
            else:
                # 连续多段：到段边界切 viseme 队列（at 时钟仍由 consumed 连续推进）
                self._feed_chunked(chunk, start)
        if not self.started:
            self.started = True
        if finished_early and not done:
            self.underruns += 1
        if done:
            self.done.set()

    def _feed_chunked(self, chunk: np.ndarray, start_sample: int) -> None:
        """连续播放：把一块音频按段边界切开喂给口型状态机（每段一次 ``begin_chunk``）。"""
        pos = 0
        total = int(chunk.shape[0])
        offset = int(start_sample)
        while pos < total and self._chunk_index < len(self.chunks or ()):  # type: ignore[arg-type]
            current = self.chunks[self._chunk_index]                       # type: ignore[index]
            if not self._chunk_started:
                self.sync.begin_chunk(
                    max(1, current.end - current.start), self.rate,
                    current.text, current.language,
                )
                self._chunk_started = True
            take = min(total - pos, current.end - offset)
            if take <= 0:                                                  # 防御：跳过空段
                self._chunk_index += 1
                self._chunk_started = False
                continue
            self.sync.feed_audio(chunk[pos:pos + take])
            pos += take
            offset += take
            if offset >= current.end:
                self._chunk_index += 1
                self._chunk_started = False

    # -- emitter 用 --------------------------------------------------------
    def played_seconds(self) -> float:
        """**实际播放位置** = 已播采样数 / sample_rate（口型 at 的唯一来源）。"""
        with self.lock:
            return self.consumed / float(self.rate)

    def drop_remaining(self) -> float:
        """打断时丢弃还没播的采样，返回丢弃的毫秒数。"""
        with self.lock:
            remaining = self.frame_count - self.consumed
            self.consumed = self.frame_count
        self.done.set()
        return remaining / float(self.rate) * 1000.0


# --------------------------------------------------------------------------- #
# 输出后端：真实 OutputStream / 虚拟（静音但走真实时钟）/ null sink（静音开关）
# --------------------------------------------------------------------------- #
class _StreamOutput:
    """包一层 ``sd.OutputStream``（回调只做：从采样缓冲 copy + 口型状态更新）。"""

    def __init__(self, stream: Any, pb: _Playback) -> None:
        self.stream = stream
        self.pb = pb
        self._closed = False
        self.muted = False

    @property
    def latency(self) -> float:
        try:
            return float(self.stream.latency)
        except Exception:                                        # noqa: BLE001
            return 0.0

    def start(self) -> None:
        self.stream.start()

    def stop(self, *, abort: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if abort:
                self.stream.abort()
            else:
                self.stream.stop()
        except Exception:                                        # noqa: BLE001
            log.debug("[player] stream stop/abort 异常（忽略）", exc_info=True)
        try:
            self.stream.close()
        except Exception:                                        # noqa: BLE001
            log.debug("[player] stream close 异常（忽略）", exc_info=True)


class _PacedOutput:
    """不写设备的输出：按真实时钟推进「已播采样数」，口型状态机照跑。

    * ``muted=True``：null sink（用户静音开关命中）；
    * ``muted=False``：设备不可用时的降级虚拟输出。
    """

    def __init__(self, pb: _Playback, *, realtime: bool = True, muted: bool = False) -> None:
        self.pb = pb
        self.realtime = bool(realtime)
        self.muted = bool(muted)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def latency(self) -> float:
        return 0.0

    def start(self) -> None:
        name = "tts-null-sink" if self.muted else "tts-virtual-out"
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        step = self.pb.block / float(self.pb.rate) if self.realtime else 0.0
        while not self._stop.is_set() and not self.pb.abort.is_set():
            if self.pb.done.is_set():                       # 固定段：播完；边播边续：输入结束且放空
                break
            frame_count = getattr(self.pb, "frame_count", None)
            if frame_count is not None and self.pb.consumed >= frame_count:
                break
            try:
                before = self.pb.consumed
                self.pb.feed(None, self.pb.block)
            except Exception as exc:                             # noqa: BLE001
                self.pb.error = exc
                break
            if step <= 0.0:
                # 假时间：边播边续若正在等下一段（没有新采样可放），别空转
                if self.pb.consumed == before:
                    time.sleep(0.002)
                continue
            # 固定节拍：迟到也不补发（补发会让「已播采样数」跳变 → Δat 毛刺）。
            # 用 time.sleep（Windows 高精度计时器），别用 Event.wait（~15 ms 粒度会拖慢 3 倍）。
            time.sleep(step)

    def stop(self, *, abort: bool = False) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(0.5)
            self._thread = None


# --------------------------------------------------------------------------- #
# 边播边续（D-006k hybrid）：追加式采样流 + 句柄
# --------------------------------------------------------------------------- #
class _LivePlayback:
    """追加式采样流：``append`` 一段段喂，音频回调连续取用（句间采样级无缝）。

    与固定段 ``_Playback`` 的区别：
    * 段数是**动态的**（首段开播后还能 append），``at``（已播采样数/rate）跨段连续不 reset；
    * 队列空且生产端还没 ``finish`` → 写静音等下一段（唯一可能的「合成长尾空档」，记进 ``gaps_ms``）；
    * 口型 viseme 按段 ``begin_chunk``（算法与单段 ``play()`` 完全相同）；``seq``/帧全局连续。
    """

    def __init__(
        self,
        rate: int,
        fps: float,
        on_frame: Callable[[int, float, float, float], None] | None,
        on_start: Callable[[], None] | None,
        max_open: float | None = None,
    ) -> None:
        self.rate = int(rate)
        self.fps = float(fps)
        self.channels = 1
        self.block = max(256, int(round(self.rate * BLOCK_MS / 1000.0)))
        self.on_frame = on_frame
        self.on_start = on_start
        self.sync = viseme.LipSyncState(max_open=max_open)
        self.lock = threading.RLock()
        self._queue: deque[tuple[np.ndarray, str, str]] = deque()
        self._current: np.ndarray | None = None
        self._current_pos = 0
        self.consumed = 0
        self.frames_emitted = 0
        self.underruns = 0
        self.underrun_frames = 0
        #: 每次「队列空→下一段就绪」的空档（毫秒）；service_speak 用它打 hybrid 等待日志。
        self.gaps_ms: list[float] = []
        self._gap_frames = 0
        self.finished_input = False
        self.done = threading.Event()
        self.lip_finished = threading.Event()
        self.abort = threading.Event()
        self.error: BaseException | None = None
        #: 是否按墙钟 paced（``False``=假时间：等待下一段时不灌假静音，避免 consumed 暴涨）
        self.realtime = True
        #: 播放结果字段（由 Player.start_stream 填）
        self.silent = False
        self.muted = False
        self.device = ""
        self.fallbacks = 0

    # -- 生产端（事件循环线程） -------------------------------------------
    def append(self, samples: np.ndarray, text: str = "", language: str = "") -> None:
        data = np.ascontiguousarray(np.asarray(samples, dtype=np.float32).reshape(-1))
        if data.size == 0:
            return
        with self.lock:
            self._queue.append((data, str(text or ""), str(language or "")))

    def mark_finished(self) -> None:
        with self.lock:
            self.finished_input = True
            if self._current is None and not self._queue and not self.abort.is_set():
                self.done.set()

    # -- 音频回调线程 ------------------------------------------------------
    def feed(self, outdata: np.ndarray | None, frames: int) -> None:
        frames = int(frames)
        if frames <= 0:
            return
        with self.lock:
            offset = 0
            remaining = frames
            while remaining > 0:
                if self._current is None:
                    if self._queue:
                        current, text, language = self._queue.popleft()
                        self._current = current
                        self._current_pos = 0
                        self.sync.begin_chunk(int(current.shape[0]), self.rate, text, language)
                        if self._gap_frames:              # 上一段播完→这一段就绪：结算空档
                            gap_ms = self._gap_frames / float(self.rate) * 1000.0
                            self.gaps_ms.append(gap_ms)
                            log.info("[player] 直播流等待下一段 %.0f ms（合成长尾）", gap_ms)
                            self._gap_frames = 0
                        continue
                    if self.finished_input:               # 输入结束且已放空 → 收尾
                        self.done.set()
                        if outdata is not None:
                            outdata[offset:] = 0
                        self.consumed += remaining
                        return
                    # 生产端还没给下一段（合成长尾）：写静音等它
                    if not self.realtime and outdata is None:
                        # 假时间（realtime=False）不按墙钟灌静音：等生产端 append 再继续，
                        # 避免 consumed 暴涨把 played_s 冲成天文数字（自证/单测场景）。
                        return
                    self.underruns += 1
                    self._gap_frames += remaining
                    self.underrun_frames += remaining
                    if outdata is not None:
                        outdata[offset:] = 0
                    self.consumed += remaining
                    return
                current = self._current
                position = self._current_pos
                take = min(remaining, int(current.shape[0]) - position)
                if take > 0:
                    if outdata is not None:
                        if outdata.ndim == 1:
                            outdata[offset:offset + take] = current[position:position + take]
                        else:
                            outdata[offset:offset + take, :] = current[position:position + take, None]
                    self.sync.feed_audio(current[position:position + take])
                    self._current_pos = position + take
                    offset += take
                    remaining -= take
                    self.consumed += take
                if self._current_pos >= int(current.shape[0]):
                    self._current = None
                    self._current_pos = 0
                    if self.finished_input and not self._queue:
                        self.done.set()

    # -- 查询 / 打断 -------------------------------------------------------
    def played_seconds(self) -> float:
        with self.lock:
            return self.consumed / float(self.rate)

    def drop_remaining(self) -> float:
        """打断：丢掉未播采样（当前段剩余 + 队列），返回丢弃毫秒数。"""
        with self.lock:
            remaining_frames = self._gap_frames
            if self._current is not None:
                remaining_frames += max(0, int(self._current.shape[0]) - self._current_pos)
            for data, _, _ in self._queue:
                remaining_frames += int(data.shape[0])
            self._queue.clear()
            self._current = None
            self._current_pos = 0
            self.done.set()
        return remaining_frames / float(self.rate) * 1000.0


class _LiveStream:
    """``Player.start_stream()`` 的句柄：**边播边续**（append / finish / wait / abort）。

    * ``append(wav, text, language)``：合成完一段就追加（事件循环线程调用，线程安全）；
    * ``finish()``：不会再有新段；
    * ``wait()``：阻塞到整段播完/被打断，返回 ``PlayResult``（放 ``asyncio.to_thread`` 里）；
    * ``gaps_ms``：句间「等下一段」的合成长尾空档记录（正常 0 条）。
    """

    def __init__(
        self,
        player: "Player",
        pb: _LivePlayback,
        output: Any,
        generation: int,
        use_realtime: bool,
    ) -> None:
        self._player = player
        self.pb = pb
        self._output = output
        self._generation = generation
        self._use_realtime = use_realtime
        self._result: PlayResult | None = None
        self._error: BaseException | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tts-live-runner", daemon=True)
        self._started = False
        self.device = pb.device

    # -- 生命周期 ----------------------------------------------------------
    def start(self) -> "_LiveStream":
        self._started = True
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            self._result = self._player._run_live_stream(
                self.pb, self._output, self._use_realtime, self._generation,
            )
        except BaseException as exc:                             # noqa: BLE001
            self._error = exc
        finally:
            self._done.set()

    # -- 生产端 ------------------------------------------------------------
    def append(self, wav_bytes: bytes, text: str = "", language: str = "") -> None:
        """追加一段 wav（解码/重采样到本流采样率；采样率不同就线性重采样兜底）。"""
        if self._done.is_set():
            raise PlayerError("live stream 已结束，不能再 append")
        audio, rate = decode_wav(wav_bytes)
        mono = _mono_view(audio)
        if int(rate) != self.pb.rate:
            mono = _resample_linear(mono, int(rate), self.pb.rate)
        self.pb.append(mono, text, language)

    def finish(self) -> None:
        """声明不会再有新段（播完队列后收尾）。"""
        self.pb.mark_finished()

    # -- 消费端 ------------------------------------------------------------
    def wait(self, timeout: float | None = None) -> PlayResult:
        if not self._started:
            raise PlayerError("live stream 尚未启动")
        if not self._done.wait(timeout):
            raise PlayerError("live stream 等待超时（后端长尾过久）")
        if self._error is not None:
            raise self._error
        if self._result is None:
            raise PlayerError("live stream 没有结果")
        return self._result

    def abort(self) -> None:
        """打断整条流（等价 player.abort()；End 由 service_speak 发 interrupted=True）。"""
        self._player.abort()

    # -- 只读状态（service_speak 日志/自证用） -----------------------------
    @property
    def gaps_ms(self) -> list[float]:
        return list(self.pb.gaps_ms)

    @property
    def underrun_frames(self) -> int:
        return int(self.pb.underrun_frames)

    @property
    def played_seconds(self) -> float:
        return self.pb.played_seconds()

    @property
    def finished(self) -> bool:
        return self._done.is_set()


# --------------------------------------------------------------------------- #
# 播放器
# --------------------------------------------------------------------------- #
class Player:
    """把 wav 播出去，同时按真实播放位置发 30 Hz 口型帧；支持打断、静音、设备降级。"""

    name = "sounddevice-player"

    def __init__(
        self,
        *,
        device: str | int | None = None,
        fps: float = 1000.0 / 33.0,           # BandoriPet QTimer 33 ms → 30.3 Hz
        realtime: bool = True,
        sd_module: Any = None,
        auto_default_retry: bool = True,
        force_virtual: bool = False,
        mute: bool | None = None,
        env: dict[str, str] | None = None,
        latency: str | float | None = "low",
        max_open: float | None = None,
    ) -> None:
        self.device = device if device not in ("", None) else None
        self.fps = float(fps)                            # 1000/33 ms ≈ 30.3 Hz（原 QTimer 33 ms）
        self.realtime = bool(realtime)
        self._sd_override = sd_module
        self._auto_default_retry = bool(auto_default_retry)
        self._force_virtual = bool(force_virtual)
        self.mute = no_audio_requested(env) if mute is None else bool(mute)
        self.latency = latency
        self.max_open = None if max_open is None else max(0.0, min(1.0, float(max_open)))
        self._generation = 0
        self._active_lock = threading.Lock()
        self._active_pb: _Playback | None = None
        self._active_output: _PacedOutput | _StreamOutput | None = None
        self._last_device_name = ""
        self._device_fallbacks = 0
        self._closed = False
        self.last_result: PlayResult | None = None
        if self.mute:
            log.info("[player] 静音开关命中（voice.mute / %s=1）→ null sink：口型照发、不写设备",
                     NO_AUDIO_ENV)

    # -- 设备 ---------------------------------------------------------------
    def _sd(self) -> Any:
        if self._sd_override is not None:
            return self._sd_override
        try:
            import sounddevice as sd                              # noqa: PLC0415
            return sd
        except Exception as exc:                                 # noqa: BLE001
            log.warning("[player] sounddevice 不可用（%s）→ 走静音虚拟输出", exc)
            return None

    @staticmethod
    def _device_label(sd: Any, device: Any) -> str:
        if device is None:
            try:
                device = sd.default.device[1]
            except Exception:                                    # noqa: BLE001
                return "(默认设备)"
        try:
            info = sd.query_devices(device, "output")
            return f"{info.get('name', device)}"
        except Exception:                                        # noqa: BLE001
            return str(device)

    def _device_candidates(self, sd: Any) -> list[Any]:
        candidates: list[Any] = []
        if self.device is not None:
            candidates.append(self.device)
        if self._auto_default_retry or not candidates:
            candidates.append(None)                              # 默认设备
        if self._auto_default_retry and self.device is not None:
            candidates.append(None)                              # 显式设备坏了 → 切默认
        try:
            devices = sd.query_devices()
            for index, info in enumerate(devices):
                if int(info.get("max_output_channels") or 0) > 0:
                    if index not in candidates:
                        candidates.append(index)
                    break
        except Exception:                                        # noqa: BLE001
            pass
        seen: list[Any] = []
        for item in candidates:
            if item not in seen:
                seen.append(item)
        return seen

    def _open_output(self, pb: _Playback, rate: int) -> tuple[Any, bool, int, bool]:
        """打开输出。返回 ``(output, silent, fallbacks, muted)``；永不抛（最差=静音虚拟输出）。"""
        if self.mute:                                            # ← 用户静音开关：null sink
            self._last_device_name = "(null sink/muted)"
            return _PacedOutput(pb, realtime=self.realtime, muted=True), True, 0, True
        if self._force_virtual:
            self._last_device_name = "(virtual/forced)"
            return _PacedOutput(pb, realtime=self.realtime, muted=False), True, 0, False
        sd = self._sd()
        if sd is None:
            self._last_device_name = "(virtual/no-sounddevice)"
            return _PacedOutput(pb, realtime=self.realtime, muted=False), True, 0, False

        def callback(outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            # ← 音频回调：**只做 copy + 口型状态更新**，不碰重活/不调事件回调。
            try:
                if status:
                    log.debug("[player] PortAudio status=%s", status)
                pb.feed(outdata, frames)
            except Exception as exc:                             # noqa: BLE001
                pb.error = exc
                try:
                    outdata.fill(0)
                except Exception:                                # noqa: BLE001
                    pass

        candidates = self._device_candidates(sd)
        errors: list[str] = []
        for index, device in enumerate(candidates):
            try:
                kwargs: dict[str, Any] = dict(
                    samplerate=rate,
                    channels=pb.channels,
                    dtype="float32",
                    blocksize=pb.block,
                    callback=callback,
                    device=device,
                )
                if self.latency is not None:
                    kwargs["latency"] = self.latency
                try:
                    stream = sd.OutputStream(**kwargs)
                except Exception as exc:                         # noqa: BLE001
                    lowered = str(exc).lower()
                    if not (isinstance(exc, TypeError) or "latency" in lowered
                            or "keyword" in lowered or "unexpected" in lowered):
                        raise                                    # 设备忙/被占等：交给外层换设备
                    kwargs.pop("latency", None)                  # 旧版/不支持 latency → 再试
                    stream = sd.OutputStream(**kwargs)
                name = self._device_label(sd, device)
                self._last_device_name = name
                if index > 0:
                    log.warning(
                        "[player] 播放设备打不开（%s）→ 切换默认设备重试成功：%s",
                        "; ".join(errors[-1:]) or "?", name,
                    )
                return _StreamOutput(stream, pb), False, index, False
            except Exception as exc:                             # noqa: BLE001 —— 设备问题不崩
                errors.append(f"{device!r}: {exc}")
                log.warning("[player] 打开输出设备失败（%s），试下一个", errors[-1])
        log.warning("[player] 所有输出设备都不可用（%s）→ 静音虚拟输出，口型照发", " | ".join(errors))
        self._device_fallbacks = len(candidates)
        self._last_device_name = "(virtual/no-device)"
        return _PacedOutput(pb, realtime=self.realtime, muted=False), True, len(candidates), False

    # -- emitter（33 ms 定时；at = 实际播放位置；算法照抄 BandoriPet） --------
    def _emit_loop(self, pb: _Playback, generation: int) -> None:
        frame_dt = 1.0 / pb.fps
        start_announced = False
        last_emit_wall = 0.0
        last_at = -1.0

        def emit(mouth_open: float, mouth_form: float, at: float) -> None:
            pb.frames_emitted += 1
            if pb.on_frame is None:
                return
            try:
                pb.on_frame(pb.frames_emitted - 1, float(mouth_open), float(mouth_form), float(at))
            except Exception:                                    # noqa: BLE001
                log.exception("[player] on_frame 回调失败（忽略）")

        try:
            while True:
                if pb.abort.is_set() or self._generation != generation:
                    break
                if pb.error is not None:
                    break
                # ① 等真的开始送设备（已播采样数 > 0）才发首帧；at 用那一刻的位置
                if not start_announced:
                    if pb.consumed <= 0:
                        if pb.done.is_set():
                            break
                        time.sleep(LIP_POLL_S)
                        continue
                    start_announced = True
                    if pb.on_start is not None:
                        try:
                            pb.on_start()
                        except Exception:                        # noqa: BLE001
                            log.exception("[player] on_start 回调失败（忽略）")
                    last_emit_wall = time.monotonic() - frame_dt
                # ② 33 ms 节拍（原 QTimer.setInterval(33)；落后太多就重置，不 burst）
                now = time.monotonic()
                wait = frame_dt - (now - last_emit_wall)
                if wait > 0:
                    time.sleep(min(LIP_POLL_S, wait))
                    continue
                last_emit_wall += frame_dt
                if last_emit_wall < now - frame_dt:
                    last_emit_wall = now
                pose = pb.sync.emit_level()
                at = pb.played_seconds()
                if at <= last_at:
                    # 防御：同一位置不重复发帧（at 必须严格递增；音频送完后的收尾帧也走这里，
                    # 相当于按 33 ms 延续时基）。真实播放时位置正常前进，几乎不会走到这里。
                    at = last_at + frame_dt
                last_at = at
                emit(pose.mouth_open, pose.mouth_form, at)
                # ③ 播完判定（原 _emit_level）：音频送完 + 当前块播完 + level < 0.01
                #    → 发 (0.0, 0.0) 收尾（pet 侧用这帧把嘴闭上）
                if pb.done.is_set() and pb.sync.chunk_done and pose.level < viseme.LEVEL_FLOOR:
                    emit(0.0, 0.0, last_at + frame_dt)       # 收尾帧 (0,0)；at 继续递增一帧
                    break
        finally:
            pb.lip_finished.set()

    # -- 对外 ---------------------------------------------------------------
    def abort(self) -> None:
        """打断：generation 自增 + 立刻 abort 输出流 + 丢弃未播采样。**幂等、不抛**。"""
        self._generation += 1
        with self._active_lock:
            pb = self._active_pb
            output = self._active_output
        if pb is not None:
            pb.abort.set()
            dropped_ms = pb.drop_remaining()
            log.info("[player] 打断：丢弃未播 %.0f ms + abort 输出流", dropped_ms)
        if output is not None:
            output.stop(abort=True)

    def play(
        self,
        wav_bytes: bytes,
        text: str,
        *,
        language: str = "",
        on_frame: Callable[[int, float, float, float], None] | None = None,
        on_start: Callable[[], None] | None = None,
        realtime: bool | None = None,
    ) -> PlayResult:
        """播完一句 wav（阻塞直到播完/被打断），同时按**实际播放位置**发口型帧。

        :param text: 本句 TTS 文本（口型 viseme 队列来源）。
        :param language: viseme 单元速率用（``japanese``=8/s、``english``=10/s、其它 7/s）。
        """
        if self._closed:
            raise PlayerError("player 已关闭")
        use_realtime = self.realtime if realtime is None else bool(realtime)
        audio, rate = decode_wav(wav_bytes)
        pb = _Playback(audio, rate, self.fps, on_frame, on_start, max_open=self.max_open)
        pb.sync.begin_chunk(pb.frame_count, rate, str(text or ""), str(language or ""))
        return self._play_pb(pb, use_realtime)

    def play_sequence(
        self,
        items: list[SequenceItem],
        *,
        on_frame: Callable[[int, float, float, float], None] | None = None,
        on_start: Callable[[], None] | None = None,
        realtime: bool | None = None,
    ) -> PlayResult:
        """**连续播放**多段已合成好的 wav（D-006i）：拼成一条采样流，句间无空隙。

        * 所有 wav 先解码/拼接（采样率不一致时线性重采样到第一段），**一次**打开输出流；
        * ``on_start`` 只在第一段真正出声时回调一次；``on_frame`` 的 ``at`` 跨句**连续递增**
          （= 已播采样数 / rate，不按句 reset），``seq`` 也跨句连续；
        * 口型 viseme 队列按段切换（每段自己的文本/语言），算法与单段 ``play()`` 完全相同；
        * 打断走同一套 :meth:`abort`（generation + abort 输出流 + 丢未播采样），返回 ``interrupted=True``。

        单段 ``play()`` 的语义/时基**未改**：它仍是一句一条采样流、一次 ``begin_chunk``。
        """
        if self._closed:
            raise PlayerError("player 已关闭")
        use_realtime = self.realtime if realtime is None else bool(realtime)
        sequence = list(items)
        if not sequence:
            result = PlayResult(
                played_s=0.0, interrupted=False,
                silent=bool(self.mute), muted=bool(self.mute),
                device=self._last_device_name or "(empty-sequence)",
            )
            self.last_result = result
            return result
        audio, rate, chunks = _concat_sequence(sequence)
        pb = _Playback(audio, rate, self.fps, on_frame, on_start, chunks=chunks,
                       max_open=self.max_open)
        return self._play_pb(pb, use_realtime)

    def _play_pb(self, pb: _Playback, use_realtime: bool) -> PlayResult:
        """播放一个已准备好的 ``_Playback``（单段/连续多段共用；语义与旧 ``play`` 完全一致）。"""
        rate = pb.rate
        generation = self._generation
        output, silent, fallbacks, muted = self._open_output(pb, rate)
        self._device_fallbacks = fallbacks
        if isinstance(output, _PacedOutput):
            output.realtime = use_realtime
        with self._active_lock:
            self._active_pb = pb
            self._active_output = output
        emitter: threading.Thread | None = None
        interrupted = False
        try:
            output.start()
            emitter = threading.Thread(
                target=self._emit_loop, args=(pb, generation),
                name="tts-lip-emitter", daemon=True,
            )
            emitter.start()
            # 等：音频全部送完 / 被打断 / 设备报错（兜底 watchdog，任何情况下都不许挂死）
            deadline = time.monotonic() + max(1.0, pb.duration_s) + 3.0
            while True:
                if self._generation != generation or pb.abort.is_set():
                    interrupted = True
                    break
                if pb.error is not None:
                    log.error("[player] 输出流内部错误：%s（按播放结束处理，不崩）", pb.error)
                    break
                if pb.done.is_set():
                    break
                if time.monotonic() > deadline:
                    log.error("[player] 播放超时（%.1fs + 3s 兜底）→ 强制结束，不挂死",
                              pb.duration_s)
                    pb.error = TimeoutError("play watchdog timeout")
                    break
                time.sleep(0.004)
            if not interrupted:
                # 排空设备缓冲；口型侧继续按 33 ms 衰减到 (0,0) 收尾
                deadline = time.monotonic() + max(
                    0.02, min(DRAIN_MAX_S, output.latency + pb.block / float(pb.rate))
                )
                while time.monotonic() < deadline:
                    if self._generation != generation or pb.abort.is_set():
                        interrupted = True
                        break
                    time.sleep(0.004)
                if not interrupted:
                    lip_deadline = time.monotonic() + LIP_TAIL_TIMEOUT_S
                    while not pb.lip_finished.is_set() and time.monotonic() < lip_deadline:
                        if self._generation != generation:
                            interrupted = True
                            break
                        time.sleep(0.004)
        finally:
            if isinstance(output, _PacedOutput):
                output.realtime = True                           # 恢复默认，别影响下次
            if emitter is not None:
                emitter.join(timeout=1.5)
            output.stop(abort=interrupted)
            with self._active_lock:
                self._active_pb = None
                self._active_output = None
        played_s = pb.played_seconds()
        if not interrupted:
            played_s = pb.duration_s
        result = PlayResult(
            played_s=round(max(0.0, played_s), 4),
            interrupted=interrupted,
            silent=silent,
            muted=muted,
            device=self._last_device_name,
            frames_emitted=pb.frames_emitted,
            underruns=pb.underruns,
            device_fallbacks=fallbacks,
        )
        self.last_result = result
        return result

    def close(self) -> None:
        """停止一切播放并释放设备（幂等）。"""
        self._closed = True
        self.abort()

    # -- 边播边续（D-006k hybrid）：先开播，再 append 后续段 -----------------
    def start_stream(
        self,
        wav_bytes: bytes,
        text: str = "",
        *,
        language: str = "",
        on_frame: Callable[[int, float, float, float], None] | None = None,
        on_start: Callable[[], None] | None = None,
        realtime: bool | None = None,
    ) -> _LiveStream:
        """开始一条**连续播放流**：``wav_bytes`` 立刻起播，后续用 ``stream.append`` 边播边续。

        用途（hybrid 模式）：首段合成好即开播，后面每段合成完追加进同一条采样流——
        **不换输出流、不重开设备**，所以段间采样级无缝；``at``/``seq`` 跨段连续不 reset。
        若某段在前段播完时还没 ``append``：输出静音等它（``gaps_ms`` 记录，唯一可能的句间空隙）。
        """
        if self._closed:
            raise PlayerError("player 已关闭")
        use_realtime = self.realtime if realtime is None else bool(realtime)
        audio, rate = decode_wav(wav_bytes)
        mono = _mono_view(audio)
        pb = _LivePlayback(rate, self.fps, on_frame, on_start, max_open=self.max_open)
        pb.append(mono, str(text or ""), str(language or ""))
        pb.realtime = use_realtime
        output, silent, fallbacks, muted = self._open_output(pb, rate)
        pb.silent = silent
        pb.muted = muted
        pb.device = self._last_device_name
        pb.fallbacks = fallbacks
        self._device_fallbacks = fallbacks
        if isinstance(output, _PacedOutput):
            output.realtime = use_realtime
        return _LiveStream(self, pb, output, self._generation, use_realtime).start()

    def _run_live_stream(
        self,
        pb: _LivePlayback,
        output: Any,
        use_realtime: bool,
        generation: int,
    ) -> PlayResult:
        """``start_stream`` 的后台播放线程主体：等生产端 finish + 队列放空/打断/超时。"""
        if isinstance(output, _PacedOutput):
            output.realtime = use_realtime
        with self._active_lock:
            self._active_pb = pb
            self._active_output = output
        emitter: threading.Thread | None = None
        interrupted = False
        try:
            output.start()
            emitter = threading.Thread(
                target=self._emit_loop, args=(pb, generation),
                name="tts-lip-emitter", daemon=True,
            )
            emitter.start()
            deadline = time.monotonic() + LIVE_MAX_S
            while True:
                if self._generation != generation or pb.abort.is_set():
                    interrupted = True
                    break
                if pb.error is not None:
                    log.error("[player] 直播流内部错误：%s（按播放结束处理，不崩）", pb.error)
                    break
                if pb.done.is_set():
                    break
                if time.monotonic() > deadline:
                    log.error("[player] 直播流超时（%.0fs 兜底）→ 强制结束，不挂死", LIVE_MAX_S)
                    pb.error = TimeoutError("live stream watchdog timeout")
                    break
                time.sleep(0.004)
            if not interrupted:
                # 排空设备缓冲；口型侧继续按 33 ms 衰减到 (0,0) 收尾
                drain = time.monotonic() + max(
                    0.02, min(DRAIN_MAX_S, output.latency + pb.block / float(pb.rate))
                )
                while time.monotonic() < drain:
                    if self._generation != generation or pb.abort.is_set():
                        interrupted = True
                        break
                    time.sleep(0.004)
                if not interrupted:
                    lip_deadline = time.monotonic() + LIP_TAIL_TIMEOUT_S
                    while not pb.lip_finished.is_set() and time.monotonic() < lip_deadline:
                        if self._generation != generation:
                            interrupted = True
                            break
                        time.sleep(0.004)
        finally:
            if isinstance(output, _PacedOutput):
                output.realtime = True
            if emitter is not None:
                emitter.join(timeout=1.5)
            output.stop(abort=interrupted)
            with self._active_lock:
                if self._active_pb is pb:
                    self._active_pb = None
                if self._active_output is output:
                    self._active_output = None
        result = PlayResult(
            played_s=round(max(0.0, pb.played_seconds()), 4),
            interrupted=interrupted,
            silent=pb.silent,
            muted=pb.muted,
            device=pb.device,
            frames_emitted=pb.frames_emitted,
            underruns=pb.underruns,
            device_fallbacks=pb.fallbacks,
        )
        self.last_result = result
        return result


def _resample_linear(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """线性重采样（只给 ``play_sequence`` 兜底不同采样率的 wav；GSV 全是 48k，正常不走）。"""
    if src_rate == dst_rate or audio.size == 0:
        return audio
    count = max(1, int(round(audio.shape[0] * float(dst_rate) / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, num=audio.shape[0], endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=count, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def _concat_sequence(
    items: list[SequenceItem],
) -> tuple[np.ndarray, int, tuple[_LipChunk, ...]]:
    """把多段 wav 拼成一条采样流 + 每段边界（``play_sequence`` 用；不改单段路径）。"""
    parts: list[np.ndarray] = []
    chunks: list[_LipChunk] = []
    rate = 0
    cursor = 0
    for index, item in enumerate(items):
        if not isinstance(item, SequenceItem):
            raise PlayerError(
                f"play_sequence 第 {index} 项不是 SequenceItem：{type(item).__name__}"
            )
        data, item_rate = decode_wav(item.wav)
        mono = _mono_view(data)
        if rate == 0:
            rate = item_rate
        elif item_rate != rate:
            log.warning("[player] play_sequence 第 %d 段采样率 %d != %d → 线性重采样",
                        index, item_rate, rate)
            mono = _resample_linear(mono, item_rate, rate)
        end = cursor + int(mono.shape[0])
        parts.append(np.ascontiguousarray(mono, dtype=np.float32))
        chunks.append(_LipChunk(cursor, end, str(item.text or ""), str(item.language or "")))
        cursor = end
    if rate <= 0 or not parts:
        raise PlayerError("play_sequence：没有可播放的音频")
    audio = np.concatenate(parts) if len(parts) > 1 else parts[0]
    return np.ascontiguousarray(audio, dtype=np.float32), rate, tuple(chunks)
