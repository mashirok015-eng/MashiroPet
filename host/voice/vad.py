"""silero-vad（onnxruntime）流式语音活动检测 + 切段器。

参数（与 ``ARCHITECTURE.md`` §7、``shared/config.py`` 的 ``asr.*`` 一致）
----------------------------------------------------------------------
* ``min_speech_ms = 250``：连续 250 ms 判为语音才算「开口」（滤掉键盘/椅子声）。
* ``min_silence_ms = 600``：连续 600 ms 静音判为「说完」。
* ``pad_ms = 200``：开口时**回填** 200 ms 之前的音频（否则第一个字会被切掉）。
* ``max_utterance_s = 20``：一句话最长 20 s，到点强制切（防止一直说导致内存涨）。

模型兼容
--------
silero-vad 有两代 onnx 接口，这里**按输入名自动识别**（不写死版本）：

* v4：``input`` / ``sr`` / ``h`` / ``c`` → ``output`` / ``hn`` / ``cn``
* v5：``input`` / ``state`` / ``sr``      → ``output`` / ``stateN``

本文件不碰音频回调线程：:class:`VadSegmenter` 一律由 pipeline 线程调用。
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

__all__ = [
    "VAD_WINDOW",
    "VadConfig",
    "VadError",
    "VadEvent",
    "SileroVad",
    "VadSegmenter",
    "load_silero_vad",
    "probe_silero_model",
]

log = logging.getLogger("voice.vad")

#: silero-vad 在 16 kHz 下每次必须恰好喂这么多采样点（512 = 32 ms）
VAD_WINDOW = 512


class VadError(RuntimeError):
    """VAD 权重缺失 / 加载失败 / onnxruntime 不可用。"""


@dataclass(frozen=True, slots=True)
class VadConfig:
    """切段参数（单位 ms / s，和配置项同名，便于直接 ``**dict`` 传入）。"""

    sample_rate: int = 16_000
    block_size: int = VAD_WINDOW
    min_speech_ms: int = 250
    min_silence_ms: int = 600
    pad_ms: int = 200
    max_utterance_s: float = 20.0
    threshold: float = 0.5
    #: 结束事件里保留的尾部静音（太长的尾巴白送 ASR 时间）
    tail_keep_ms: int = 96

    @property
    def block_ms(self) -> float:
        return self.block_size * 1000.0 / self.sample_rate

    @property
    def min_speech_blocks(self) -> int:
        return max(1, math.ceil(self.min_speech_ms / self.block_ms))

    @property
    def min_silence_blocks(self) -> int:
        return max(1, math.ceil(self.min_silence_ms / self.block_ms))

    @property
    def pad_blocks(self) -> int:
        return max(0, math.ceil(self.pad_ms / self.block_ms))

    @property
    def tail_keep_blocks(self) -> int:
        return max(0, math.ceil(self.tail_keep_ms / self.block_ms))

    @property
    def max_utterance_samples(self) -> int:
        return int(self.max_utterance_s * self.sample_rate)


@dataclass(slots=True)
class VadEvent:
    """切段事件：``kind == "start"`` 时 ``pcm`` 为 None；``kind == "end"`` 时带着整段音频。"""

    kind: str
    pcm: np.ndarray | None = None
    duration_s: float = 0.0
    ts: float = field(default_factory=time.monotonic)


# --------------------------------------------------------------------------- #
# silero-vad onnx
# --------------------------------------------------------------------------- #
class SileroVad:
    """silero-vad 的极薄封装：:meth:`process` 吃 32 ms 块，返回语音概率 0..1。

    所有推理都在**调用者线程**（pipeline），本类不自带线程。
    """

    def __init__(self, model_path: str | Path, *, sample_rate: int = 16_000,
                 threshold: float = 0.5, num_threads: int = 1) -> None:
        self.model_path = Path(model_path)
        self.sample_rate = int(sample_rate)
        self.threshold = float(threshold)
        if not self.model_path.is_file():
            raise VadError(f"silero-vad 权重不存在: {self.model_path}")
        try:
            import onnxruntime as ort  # noqa: PLC0415
        except Exception as exc:                              # noqa: BLE001
            raise VadError(f"onnxruntime 不可用: {type(exc).__name__}: {exc}") from exc

        so = ort.SessionOptions()
        so.intra_op_num_threads = int(num_threads)
        so.inter_op_num_threads = 1
        so.log_severity_level = 3
        try:
            self._session = ort.InferenceSession(str(self.model_path), so,
                                                 providers=["CPUExecutionProvider"])
        except Exception as exc:                              # noqa: BLE001
            raise VadError(f"加载 silero-vad 失败 ({self.model_path}): "
                           f"{type(exc).__name__}: {exc}") from exc

        self._input_names = {i.name for i in self._session.get_inputs()}
        self._outputs = [o.name for o in self._session.get_outputs()]
        self._sr_dtype = np.int64
        for spec in self._session.get_inputs():
            if spec.name == "sr":
                self._sr_dtype = np.int64 if "int64" in str(spec.type) else np.int32
        # v5: state 是单输入；v4: h + c 双输入。
        self._is_v5 = "state" in self._input_names
        self.reset()

    # -- 状态 ---------------------------------------------------------- #
    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._h = np.zeros((2, 1, 128), dtype=np.float32)
        self._c = np.zeros((2, 1, 128), dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)
        self._last_prob = 0.0

    @property
    def version(self) -> str:
        return "v5" if self._is_v5 else "v4"

    @property
    def last_prob(self) -> float:
        return self._last_prob

    # -- 推理 ---------------------------------------------------------- #
    def process(self, block: np.ndarray | list[np.ndarray]) -> list[float]:
        """喂一块（或一批块）；返回每 512 点窗口的语音概率。

        块长不是 512 的整数倍时内部缓存余量（尾块补零），不会丢样本。
        """
        data = np.asarray(block, dtype=np.float32).reshape(-1)
        self._pending = np.concatenate([self._pending, data]) if self._pending.size else data
        probs: list[float] = []
        while self._pending.size >= VAD_WINDOW:
            window = self._pending[:VAD_WINDOW]
            self._pending = self._pending[VAD_WINDOW:]
            probs.append(self._infer(window))
        return probs

    def _infer(self, window: np.ndarray) -> float:
        x = window.reshape(1, -1).astype(np.float32)
        sr = np.array(self.sample_rate, dtype=self._sr_dtype)
        feeds: dict[str, np.ndarray] = {"input": x}
        if "sr" in self._input_names:
            feeds["sr"] = sr
        if self._is_v5:
            feeds["state"] = self._state
            out = self._session.run(None, feeds)
            # outputs: [output, stateN]
            prob = float(np.asarray(out[0]).reshape(-1)[0])
            self._state = np.asarray(out[1], dtype=np.float32)
        else:
            feeds["h"] = self._h
            feeds["c"] = self._c
            out = self._session.run(None, feeds)
            prob = float(np.asarray(out[0]).reshape(-1)[0])
            self._h = np.asarray(out[1], dtype=np.float32)
            self._c = np.asarray(out[2], dtype=np.float32)
        self._last_prob = prob
        return prob

    def flush(self) -> float:
        """把不足 512 的尾巴补零推一次（结尾用）。"""
        if self._pending.size == 0:
            return 0.0
        padded = np.zeros(VAD_WINDOW, dtype=np.float32)
        padded[: self._pending.size] = self._pending
        self._pending = np.zeros(0, dtype=np.float32)
        return self._infer(padded)


def load_silero_vad(model_path: str | Path, *, sample_rate: int = 16_000,
                    threshold: float = 0.5) -> SileroVad:
    """工厂：加载失败时抛 :class:`VadError`（带路径，自证里能直接看出缺哪个文件）。"""
    return SileroVad(model_path, sample_rate=sample_rate, threshold=threshold)


def probe_silero_model(model_path: str | Path) -> list[str]:
    """自证用：只看文件，不加载模型。返回问题列表（空 = 文件齐）。"""
    p = Path(model_path)
    if not p.is_file():
        return [f"silero-vad 权重缺失: {p}（文件不存在）"]
    size = p.stat().st_size
    if size < 1024 * 100:
        return [f"silero-vad 权重未就绪: {p} 只有 {size} 字节，像没下载完"]
    try:
        import onnxruntime  # noqa: F401,PLC0415
    except Exception as exc:                                  # noqa: BLE001
        return [f"VAD 权重未就绪: onnxruntime 不可用: {type(exc).__name__}: {exc}"]
    return []


# --------------------------------------------------------------------------- #
# 切段器（纯状态机，方便单测：不用麦克风、不用模型也能跑）
# --------------------------------------------------------------------------- #
class VadSegmenter:
    """用「每块语音概率」驱动的最小切段状态机。

    输入是 *概率* 而不是音频，所以单测可以直接喂假概率序列；真实链路里概率由
    :class:`SileroVad` 给。:meth:`feed` 返回本次产生的事件（0~2 个）。
    """

    def __init__(self, config: VadConfig | None = None) -> None:
        self.config = config or VadConfig()
        self._recent: deque[np.ndarray] = deque(
            maxlen=self.config.pad_blocks + self.config.min_speech_blocks + 1
        )
        self._utt: list[np.ndarray] = []
        self._speaking = False
        self._speech_run = 0
        self._silence_run = 0
        self._utt_samples = 0
        self.started = 0
        self.ended = 0
        self.forced = 0

    # -- 读数 ---------------------------------------------------------- #
    @property
    def speaking(self) -> bool:
        return self._speaking

    @property
    def utterance_duration_s(self) -> float:
        return self._utt_samples / float(self.config.sample_rate)

    @property
    def trailing_silence_blocks(self) -> int:
        """当前句末尾已连续判为静音的块数（0 = 刚还在说话）。"""
        return self._silence_run if self._speaking else 0

    @property
    def trailing_silence_ms(self) -> float:
        return self.trailing_silence_blocks * self.config.block_ms

    def current_audio(self) -> np.ndarray:
        """当前这句话到目前为止的音频（部分转写用）；没在说时返回空数组。"""
        if not self._speaking or not self._utt:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._utt).copy()

    def reset(self) -> None:
        """清空状态（暂停 / 热键抢占 / 重新打开时调用）。"""
        self._recent.clear()
        self._utt.clear()
        self._speaking = False
        self._speech_run = 0
        self._silence_run = 0
        self._utt_samples = 0

    # -- 主入口 -------------------------------------------------------- #
    def feed(self, block: np.ndarray, prob: float) -> list[VadEvent]:
        """喂一块音频 + 它的语音概率，返回产生的事件。"""
        cfg = self.config
        data = np.asarray(block, dtype=np.float32).reshape(-1)
        events: list[VadEvent] = []

        if not self._speaking:
            self._recent.append(data)
            if prob >= cfg.threshold:
                self._speech_run += 1
            else:
                self._speech_run = 0
            if self._speech_run >= cfg.min_speech_blocks:
                # 开口：把 pad_ms 的前置音频一起算进这句（否则第一个字被切）
                self._speaking = True
                self._utterance_blocks = list(self._recent)
                self._utt = list(self._utterance_blocks)
                self._utt_samples = sum(int(b.size) for b in self._utt)
                self._silence_run = 0
                self.started += 1
                events.append(VadEvent(kind="start", ts=time.monotonic()))
            return events

        # ---- 正在说话 ----
        self._utt.append(data)
        self._utt_samples += int(data.size)
        if prob < cfg.threshold:
            self._silence_run += 1
        else:
            self._silence_run = 0
        if self._silence_run >= cfg.min_silence_blocks:
            events.append(self._end())
        elif self._utt_samples >= cfg.max_utterance_samples:
            self.forced += 1
            events.append(self._end())
        return events

    def flush(self, *, reason: str = "") -> list[VadEvent]:
        """强制结束当前句（热键松开 / 暂停 / 停机）。没在说时返回空。"""
        if not self._speaking:
            self.reset()
            return []
        self.forced += 1
        if reason:
            log.debug("VAD 强制结束: %s", reason)
        return [self._end()]

    # -- 内部 ---------------------------------------------------------- #
    def _end(self) -> VadEvent:
        cfg = self.config
        pcm = np.concatenate(self._utt) if self._utt else np.zeros(0, dtype=np.float32)
        # 去掉多余尾巴，只保留 tail_keep_ms
        trim_blocks = max(0, self._silence_run - cfg.tail_keep_blocks)
        if trim_blocks > 0 and pcm.size > trim_blocks * cfg.block_size:
            pcm = pcm[: pcm.size - trim_blocks * cfg.block_size]
        duration_s = pcm.size / float(cfg.sample_rate)
        self._speaking = False
        self._speech_run = 0
        self._silence_run = 0
        self._utt = []
        self._utt_samples = 0
        self._recent.clear()
        self.ended += 1
        return VadEvent(kind="end", pcm=pcm, duration_s=duration_s, ts=time.monotonic())

    def stats(self) -> dict[str, Any]:
        return {
            "speaking": self._speaking,
            "started": self.started,
            "ended": self.ended,
            "forced": self.forced,
            "config": {
                "min_speech_ms": self.config.min_speech_ms,
                "min_silence_ms": self.config.min_silence_ms,
                "pad_ms": self.config.pad_ms,
                "max_utterance_s": self.config.max_utterance_s,
                "threshold": self.config.threshold,
            },
        }
