"""本地流式转写后端：faster-whisper（CPU / int8、模型常驻、启动预热、**语言固定**）。

四条硬要求（来自 ``docs/directive-S3a.md`` D-001 的坑 + 任务卡）
--------------------------------------------------------------
1. **语言固定**：``language`` 一律显式传（默认 ``zh``），**绝不**让它自动检测——
   中/日混说时同一句话的转写会因为检测抖动而飘。事件里的 ``lang`` 也用固定值。
2. **模型常驻**：:class:`FasterWhisperAsr` 只加载一次，``start()`` 里 ``load()`` +
   ``warmup()``；之后每次转写复用同一个 ``WhisperModel``。
3. **启动预热**：首次调用含算子初始化/内存分配，冷启动能到好几秒。``warmup()`` 拿
   半秒静音先跑一遍，把耗时留在启动期（日志里有 ``warmup`` 耗时）。
4. **失败要响**：权重不在/加载失败抛 :class:`AsrError`，不许静默降级成「听不到」。
   缺权重时的可自证降级是 :class:`StubAsr`（**只给自证/单测用，名字里带 stub**）。

``StubAsr`` 为什么放在这里
--------------------------
任务卡要求「下载不通时用可控桩 ASR 让链路可自证」。桩不是「假装通过」：
它只替换「音频→文本」这一步，KWS/VAD/状态机/线程模型全是真的；自证日志里会明确
打 ``[stub]`` 标记，progress 里也会写清楚哪一条自证用了桩。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

__all__ = [
    "SAMPLE_RATE",
    "AsrError",
    "AsrResult",
    "AsrConfig",
    "FasterWhisperAsr",
    "StubAsr",
    "probe_whisper_model",
]

log = logging.getLogger("voice.asr")

SAMPLE_RATE = 16_000


class AsrError(RuntimeError):
    """权重缺失 / 模型加载失败 / 转写失败。"""


@dataclass(frozen=True, slots=True)
class AsrResult:
    """一次转写的结果（内部用；对外只发 :class:`shared.events.FinalTranscript`）。"""

    text: str
    lang: str
    duration_s: float
    elapsed_s: float
    partial: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.text.strip())


@dataclass(frozen=True, slots=True)
class AsrConfig:
    """faster-whisper 参数；默认值对齐 ``shared/config.py`` 的 ``asr.*``。"""

    model_dir: str = "resources/asr/faster-whisper-small"
    language: str = "zh"                 # 固定，不许 "auto"
    device: str = "cpu"
    compute_type: str = "int8"
    beam_size: int = 2
    cpu_threads: int = 4
    #: 短于这个时长的段不送 ASR（防止静音/咳嗽触发幻觉）
    min_duration_s: float = 0.30
    #: 峰值低于这个值视为静音（float32，1.0 = 满幅）
    silence_peak: float = 5e-4
    #: 初始提示。**实测**：whisper 对普通话默认会输出繁体（「嗎/聽」）；
    #: 这句提示把它压回简体 + 带标点（见 progress-S3a.md 自证输出里的对照）。
    initial_prompt: str = "以下是普通话的句子，用简体中文输出。"

    @property
    def model_path(self) -> Path:
        return Path(self.model_dir)


def probe_whisper_model(model_dir: str | Path) -> list[str]:
    """不加载模型、只看文件：返回问题列表（空 = 文件齐）。给 selfcheck 用。"""
    p = Path(model_dir)
    problems: list[str] = []
    if not p.is_dir():
        return [f"faster-whisper 权重缺失: {p}（目录不存在）"]
    needed = ("config.json", "model.bin")
    missing = [name for name in needed if not (p / name).is_file()]
    if missing:
        problems.append(f"faster-whisper 权重缺失: {p}（缺 {', '.join(missing)}）")
    elif (p / "model.bin").stat().st_size < 1024 * 1024:
        problems.append(f"faster-whisper 权重未就绪: {p / 'model.bin'} 只有 "
                        f"{(p / 'model.bin').stat().st_size} 字节，像是下载没完成")
    if not ((p / "tokenizer.json").is_file() or (p / "vocabulary.txt").is_file()):
        problems.append(f"faster-whisper 权重缺失: {p}（缺 tokenizer.json / vocabulary.txt）")
    return problems


class FasterWhisperAsr:
    """faster-whisper 后端（实现 service_listen 需要的极小接口）。

    接口（:class:`~host.voice.service_listen.ListenService` 只依赖这些）::

        ready: bool
        load() -> None          # 加载模型（阻塞，放在 executor 里）
        warmup() -> float       # 预热，返回耗时秒
        transcribe(pcm, partial=False) -> AsrResult
        name: str

    线程安全：``WhisperModel`` 不是线程安全的。调用方必须保证**串行**调用
    ``transcribe``（service_listen 用单线程 executor 保证）。
    """

    name = "local-faster-whisper"

    def __init__(self, config: AsrConfig | None = None) -> None:
        self.config = config or AsrConfig()
        self._model: Any | None = None
        self.load_elapsed_s: float | None = None
        self.warmup_elapsed_s: float | None = None
        self.last_elapsed_s: float | None = None
        self.calls = 0
        self.calls_partial = 0
        self.empty_results = 0

    # -- 状态 ---------------------------------------------------------- #
    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def language(self) -> str:
        return self.config.language

    @property
    def model_path(self) -> Path:
        return self.config.model_path

    def probe(self) -> list[str]:
        return probe_whisper_model(self.config.model_path)

    # -- 生命周期 ------------------------------------------------------ #
    def load(self) -> None:
        if self._model is not None:
            return
        problems = self.probe()
        if problems:
            raise AsrError("; ".join(problems))
        try:
            from faster_whisper import WhisperModel  # noqa: PLC0415
        except Exception as exc:                              # noqa: BLE001
            raise AsrError(f"faster-whisper 不可用: {type(exc).__name__}: {exc}") from exc
        t0 = time.monotonic()
        try:
            self._model = WhisperModel(
                str(self.config.model_path),
                device=self.config.device,
                compute_type=self.config.compute_type,
                cpu_threads=self.config.cpu_threads,
                num_workers=1,
                local_files_only=True,
            )
        except Exception as exc:                              # noqa: BLE001
            raise AsrError(
                f"加载 faster-whisper 失败 ({self.config.model_path}, "
                f"{self.config.device}/{self.config.compute_type}): {type(exc).__name__}: {exc}"
            ) from exc
        self.load_elapsed_s = time.monotonic() - t0
        log.info("faster-whisper 已加载: %s (%s/%s, language=%s) 耗时 %.2fs",
                 self.config.model_path, self.config.device, self.config.compute_type,
                 self.config.language, self.load_elapsed_s)

    def warmup(self) -> float:
        """预热：把首跑开销（算子/内存分配）留在启动期。返回耗时秒。"""
        if self._model is None:
            self.load()
        t0 = time.monotonic()
        samples = np.full(int(SAMPLE_RATE * 0.5), 1e-4, dtype=np.float32)
        try:
            self._transcribe_raw(samples, partial=True)
        except Exception as exc:                              # noqa: BLE001
            raise AsrError(f"ASR 预热失败: {type(exc).__name__}: {exc}") from exc
        self.warmup_elapsed_s = time.monotonic() - t0
        log.info("ASR 预热完成 (warmup=%.2fs, 模型常驻)", self.warmup_elapsed_s)
        return self.warmup_elapsed_s

    # -- 转写 ---------------------------------------------------------- #
    def transcribe(self, pcm: np.ndarray, *, partial: bool = False) -> AsrResult:
        """把一段 16 kHz mono float32 音频转成文本。**语言固定**。"""
        if self._model is None:
            raise AsrError("ASR 模型未加载（先调 load()/warmup()）")
        audio = np.asarray(pcm, dtype=np.float32).reshape(-1)
        duration = audio.size / float(SAMPLE_RATE)
        if duration < self.config.min_duration_s:
            self.empty_results += 1
            return AsrResult("", self.config.language, duration, 0.0, partial)
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        if peak < self.config.silence_peak:
            self.empty_results += 1
            return AsrResult("", self.config.language, duration, 0.0, partial)

        t0 = time.monotonic()
        try:
            text = self._transcribe_raw(audio, partial=partial)
        except Exception as exc:                              # noqa: BLE001
            raise AsrError(f"转写失败: {type(exc).__name__}: {exc}") from exc
        elapsed = time.monotonic() - t0
        self.last_elapsed_s = elapsed
        if partial:
            self.calls_partial += 1
        else:
            self.calls += 1
        if not text:
            self.empty_results += 1
        return AsrResult(text, self.config.language, duration, elapsed, partial)

    def _transcribe_raw(self, audio: np.ndarray, *, partial: bool) -> str:
        assert self._model is not None
        beam = 1 if partial else max(1, int(self.config.beam_size))
        # 中间结果也用同一条 prompt：否则 UI 上会先闪繁体再变简体（实测会飘）
        prompt = self.config.initial_prompt or None
        segments, _info = self._model.transcribe(
            audio,
            language=self.config.language,       # <-- 固定语言，绝不自动检测
            task="transcribe",
            beam_size=beam,
            best_of=1,
            vad_filter=False,                    # VAD 我们已经自己做了，别再做一遍
            without_timestamps=True,
            condition_on_previous_text=False,    # 防串话/复读
            temperature=0.0,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
            initial_prompt=prompt,
        )
        parts: list[str] = []
        for seg in segments:
            piece = str(getattr(seg, "text", "") or "")
            if piece:
                parts.append(piece)
        return _clean_text("".join(parts))

    def stats(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "ready": self.ready,
            "model_dir": str(self.config.model_path),
            "device": self.config.device,
            "compute_type": self.config.compute_type,
            "language": self.config.language,
            "load_s": self.load_elapsed_s,
            "warmup_s": self.warmup_elapsed_s,
            "last_elapsed_s": self.last_elapsed_s,
            "calls": self.calls,
            "calls_partial": self.calls_partial,
            "empty_results": self.empty_results,
        }


def _clean_text(text: str) -> str:
    """收拾 whisper 的输出：压空白、去首尾、去掉整句只有标点的情况。"""
    cleaned = " ".join(str(text).split())
    if not cleaned:
        return ""
    # 只有标点/空白 → 视为空（静音幻觉常见产物）
    if all(not ch.isalnum() for ch in cleaned):
        return ""
    return cleaned


# --------------------------------------------------------------------------- #
# 可控桩（仅自证/单测；日志与 progress 里必须标明）
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class StubAsr:
    """可控桩 ASR：不加载任何权重，按「第几次调用」返回预设文本。

    用途：(1) 权重下载不通时的链路自证；(2) 状态机单测（不需要真模型）。
    行为故意做得和 :class:`FasterWhisperAsr` 一样（``ready/load/warmup/transcribe``），
    所以 service_listen 不知道也不关心用的是哪个。
    """

    name: str = "stub-asr"
    language: str = "zh"
    #: 最终转写按顺序吐这些文本；用完后循环最后一个
    texts: list[str] = field(default_factory=lambda: ["（桩）今天想听你唱歌。"])
    #: 中间结果文本
    partial_texts: list[str] = field(default_factory=lambda: ["（桩）今天想听"])
    #: 固定延迟（模拟真实 ASR 耗时，便于测「说完→出字」）
    delay_s: float = 0.05
    ready: bool = field(default=False, init=False)
    calls: int = field(default=0, init=False)
    calls_partial: int = field(default=0, init=False)
    load_elapsed_s: float | None = field(default=None, init=False)
    warmup_elapsed_s: float | None = field(default=None, init=False)
    texts_seen: list[str] = field(default_factory=list, init=False)

    def load(self) -> None:
        self.ready = True
        log.warning("ASR 使用【桩】(stub-asr)：真实权重未参与，仅用于链路自证")

    def warmup(self) -> float:
        if not self.ready:
            self.load()
        self.warmup_elapsed_s = 0.01
        return self.warmup_elapsed_s

    def transcribe(self, pcm: np.ndarray, *, partial: bool = False) -> AsrResult:
        audio = np.asarray(pcm, dtype=np.float32).reshape(-1)
        duration = audio.size / float(SAMPLE_RATE)
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        else:
            time.sleep(0)
        if partial:
            self.calls_partial += 1
            pool = self.partial_texts or self.texts
            text = pool[min(self.calls_partial - 1, len(pool) - 1)]
            return AsrResult(text, self.language, duration, self.delay_s, True)
        self.calls += 1
        text = self.texts[min(self.calls - 1, len(self.texts) - 1)]
        self.texts_seen.append(text)
        return AsrResult(text, self.language, duration, self.delay_s, False)

    def stats(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "ready": self.ready,
            "language": self.language,
            "calls": self.calls,
            "calls_partial": self.calls_partial,
            "load_s": self.load_elapsed_s,
            "warmup_s": self.warmup_elapsed_s,
            "last_elapsed_s": self.delay_s,
            "empty_results": 0,
            "stub": True,
        }
