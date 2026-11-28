"""「听」的状态机：实现 ``host/voice/service.py`` 里冻结的 :class:`AsrBackend`。
它把四条链路接起来（全部在**自己的** asyncio 循环 + 单线程 ASR 池里，绝不在音频回调里）：

::

    AudioCapture(queue) ──drain_wait──▶ pipeline task（AsyncLoopThread 的循环线程）
        ├─ KWS（唤醒词，只在 idle 态跑）
        ├─ VAD（切段；min_speech 250 / min_silence 600 / pad 200 / max 20s）
        ├─ 热键通道（按住 → 独占录音；压过常听；也压过播放暂停）
        └─ ASR（单线程 executor，模型常驻；语言固定）──▶ FinalTranscript

状态机（``ARCHITECTURE.md`` §6.2 / §6.4）
----------------------------------------
::

    idle ──KWS 命中──▶ window(8 s，可续) ──VAD 说完──▶ ASR ──▶ FinalTranscript ──▶ 顺延窗口
      ▲                    │
      └──窗口到期───────────┘
    hotkey（任何时刻按下）──▶ 独占录音 ──松开──▶ ASR ──▶ FinalTranscript(from_hotkey=True)
    paused（宿主 TTS 播放中）──▶ 采集回调直接丢块；除热键外不产任何事件

线程纪律
--------
* 音频回调（sounddevice 线程）：只 copy + 入队（``capture.py`` 负责）。
* pipeline（本文件 ``_pipeline``，跑在 ``AsyncLoopThread`` 上）：KWS/VAD 推理、状态机、发事件。
* ASR（单线程 ``ThreadPoolExecutor``）：faster-whisper 串行调用（模型不是线程安全的）。
* 控制面（``hotkey_down/up``、``set_paused``，宿主线程）：只改 ``threading.Event`` +
  采集暂停开关；状态迁移一律由 pipeline 线程做，避免两条线程同时改状态机。

对外只发 ``shared.events`` 的五个事件（WakeEvent / SpeechStart / PartialTranscript /
SpeechEnd / FinalTranscript），**不产 pet 总线消息、不写编排**（要不要应答是 S4 的事）。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from shared.events import (
    FinalTranscript,
    PartialTranscript,
    SpeechEnd,
    SpeechStart,
    VoiceEvent,
    WakeEvent,
)
from shared.loopbridge import AsyncLoopThread
from shared.paths import app_root, resolve

from host.voice.asr import (
    AsrConfig,
    AsrError,
    AsrResult,
    FasterWhisperAsr,
    StubAsr,
    probe_whisper_model,
)
from host.voice.asr_sensevoice import SenseVoiceAsr, SenseVoiceConfig, probe_sensevoice
from host.voice.capture import (
    BLOCK_SIZE,
    SAMPLE_RATE,
    AudioCapture,
    CaptureError,
    WavFileSource,
    list_input_devices,
    read_wav_16k,
)
from host.voice.kws import KwsConfig, KwsError, KeywordSpotter, probe_kws_model
from host.voice.vad import (
    SileroVad,
    VadConfig,
    VadError,
    VadSegmenter,
    load_silero_vad,
    probe_silero_model,
)

__all__ = [
    "ASR_BACKEND_KINDS",
    "ListenConfig",
    "ListenService",
    "build_asr_backend",
    "make_service_from_config",
    "prepare_asr_backend",
    "probe_asr_backend",
]

log = logging.getLogger("voice.listen")


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class ListenConfig:
    """常听链路参数。默认值对齐 ``shared/config.py`` 的 ``asr.*``（S6 从这里读配置）。"""

    # -- 采集 --
    device: int | str | None = None
    #: 自证注入：单个音频文件、目录（按名字排序），或 ``"a.wav;b.wav"`` 多文件串
    #: （``;`` 分隔，按顺序播放）。走**同一条**队列/同一套 KWS-VAD-ASR。
    inject: str | None = None
    inject_loop: bool = False
    inject_gap_s: float = 0.8
    #: 注入源是否按真实时间节奏推进（单测设 False 跑得快）
    inject_realtime: bool = True

    # -- 唤醒 --
    wake_word_enabled: bool = True
    wake_words: tuple[str, ...] = ("小真白", "真白")
    #: 显式关键词文件（覆盖内置拼音映射；「词表可配」的正式口子）
    wake_keywords_file: str | None = None
    #: 默认指向 resources/asr：kws.py 会自动找到其中含 tokens.txt 的模型子目录
    kws_model_dir: str = "resources/asr"
    conversation_window_s: float = 8.0

    # -- VAD --
    vad_min_speech_ms: int = 250
    vad_min_silence_ms: int = 600
    vad_pad_ms: int = 200
    max_utterance_s: float = 20.0
    vad_threshold: float = 0.5
    silero_model: str = "resources/asr/silero-vad/onnx/model.onnx"

    # -- ASR --
    whisper_model_dir: str = "resources/asr/faster-whisper-small"
    language: str = "zh"                       # 固定语言，不许 auto
    compute_type: str = "int8"
    cpu_threads: int = 4
    beam_size: int = 2
    #: True 时用可控桩 ASR（权重没到位/单测）；日志与自证里会明确打 ``[stub]``
    use_stub_asr: bool = False
    #: D-051：ASR 后端选择（``faster-whisper`` | ``sensevoice`` | ``stub``）。
    #: **默认保持已验收的 faster-whisper**；sensevoice 需要先归档运行时（见 resources/asr/funasr-llamacpp/SOURCE.md）。
    asr_backend_kind: str = "faster-whisper"
    #: 新后端加载失败时回退到哪个后端（"" = 不回退）。**绝不允许回退成 stub**（静默降级）。
    asr_backend_fallback: str = "faster-whisper"
    # -- SenseVoice（llama.cpp/GGUF，无 Python 依赖；D-051）--
    sensevoice_dir: str = "resources/asr/funasr-llamacpp"
    #: 空 = ``<sensevoice_dir>/llama-funasr-sensevoice.exe``
    sensevoice_exe: str = ""
    sensevoice_model: str = "sensevoice-small-q8.gguf"
    sensevoice_vad: str = "fsmn-vad.gguf"
    #: exe 的 ``--backend``（cpu | cuda | vulkan）。当前下载包是 CUDA arch 86（本机 RTX 50 是 sm_120）→ cpu
    sensevoice_backend: str = "cpu"
    sensevoice_timeout_s: float = 60.0
    partials_enabled: bool = True
    partial_interval_s: float = 2.0
    partial_min_speech_s: float = 1.0
    #: 中间结果只取句尾这段音频（UI 用；也给 final 让出 CPU，免得「说完→出字」被拖慢）
    partial_max_audio_s: float = 2.0

    # -- 热键 / 防自听 --
    hotkey_min_speech_s: float = 0.30
    pause_while_speaking: bool = True

    # -- 测试注入 --
    asr_backend: Any = None
    kws_backend: Any = None
    vad_backend: Any = None
    capture: AudioCapture | None = None

    def vad_config(self) -> VadConfig:
        return VadConfig(
            sample_rate=SAMPLE_RATE,
            block_size=BLOCK_SIZE,
            min_speech_ms=int(self.vad_min_speech_ms),
            min_silence_ms=int(self.vad_min_silence_ms),
            pad_ms=int(self.vad_pad_ms),
            max_utterance_s=float(self.max_utterance_s),
            threshold=float(self.vad_threshold),
        )

    def asr_config(self) -> AsrConfig:
        return AsrConfig(
            model_dir=str(resolve(self.whisper_model_dir)),
            language=self.language,          # 固定
            compute_type=self.compute_type,
            cpu_threads=int(self.cpu_threads),
            beam_size=int(self.beam_size),
        )

    def sensevoice_config(self) -> SenseVoiceConfig:
        """SenseVoice 后端参数（D-051）；路径解析交给 ``SenseVoiceConfig``（相对 app/ 根）。"""
        return SenseVoiceConfig(
            model_dir=self.sensevoice_dir,
            exe=self.sensevoice_exe,
            model=self.sensevoice_model,
            vad=self.sensevoice_vad,
            backend=self.sensevoice_backend,
            timeout_s=float(self.sensevoice_timeout_s),
            language=self.language,          # 固定语言，不许 auto
        )

    def kws_config(self) -> KwsConfig:
        return KwsConfig(
            model_dir=str(resolve(self.kws_model_dir)),
            wake_words=tuple(self.wake_words),
            keywords_file=(str(resolve(self.wake_keywords_file))
                           if self.wake_keywords_file else None),
            num_threads=1,
        )


def _inject_files(inject: str) -> list[Path]:
    """解析注入路径：``;`` 分隔的多文件串 / 目录 / 单文件。"""
    parts = [p.strip() for p in str(inject).split(";") if p.strip()]
    files: list[Path] = []
    for part in parts:
        p = resolve(part)
        if p.is_dir():
            found = sorted([*p.glob("*.wav"), *p.glob("*.mp3"), *p.glob("*.flac")])
            if not found:
                raise CaptureError(f"注入目录里没有音频文件: {p}")
            files.extend(found)
        elif p.is_file():
            files.append(p)
        else:
            raise CaptureError(f"注入音频不存在: {p}")
    if not files:
        raise CaptureError("注入路径为空")
    return files


# --------------------------------------------------------------------------- #
# ASR 后端工厂（D-051：配置驱动切换；默认 faster-whisper 不变）
# --------------------------------------------------------------------------- #
#: 合法的 ``asr.backend`` 值。stub 只能**显式**选（权重缺失时的链路自证），不会被自动回退命中。
ASR_BACKEND_KINDS = ("faster-whisper", "sensevoice", "stub")

_ASR_BACKEND_ALIASES = {
    "faster_whisper": "faster-whisper",
    "fasterwhisper": "faster-whisper",
    "whisper": "faster-whisper",
    "sense-voice": "sensevoice",
    "sv": "sensevoice",
    "stub-asr": "stub",
    "stub_asr": "stub",
}


def _normalize_asr_kind(kind: str | None) -> str:
    name = str(kind or "").strip().lower()
    return _ASR_BACKEND_ALIASES.get(name, name)


def _configured_asr_kind(config: ListenConfig) -> str:
    """配置里的后端名；``use_stub_asr=True``（旧单测/自证开关）压过 ``asr.backend``。"""
    if getattr(config, "use_stub_asr", False):
        return "stub"
    return _normalize_asr_kind(getattr(config, "asr_backend_kind", "faster-whisper"))


def _check_asr_kind(kind: str, *, what: str) -> str:
    if kind not in ASR_BACKEND_KINDS:
        raise AsrError(
            f"{what} 非法: {kind!r}（可选 {' | '.join(ASR_BACKEND_KINDS)}）"
        )
    return kind


def build_asr_backend(config: ListenConfig, *, kind: str | None = None) -> Any:
    """按 ``asr.backend`` 构造后端（**只构造**，不 load/warmup；重活在 :func:`prepare_asr_backend`）。"""
    resolved = _check_asr_kind(
        _normalize_asr_kind(kind) if kind is not None else _configured_asr_kind(config),
        what="asr.backend",
    )
    if resolved == "faster-whisper":
        return FasterWhisperAsr(config.asr_config())
    if resolved == "sensevoice":
        return SenseVoiceAsr(config.sensevoice_config())
    log.warning("ASR 显式选择了可控桩（stub）：真实权重不参与，仅用于链路自证/单测")
    return StubAsr()


def probe_asr_backend(config: ListenConfig) -> list[str]:
    """按当前 ``asr.backend`` 选权重探针（selfcheck 用；默认仍是 faster-whisper 的探针）。"""
    resolved = _configured_asr_kind(config)
    if resolved == "sensevoice":
        return probe_sensevoice(config.sensevoice_config())
    if resolved == "stub":
        return []
    if resolved != "faster-whisper":
        return [f"asr.backend 非法: {resolved!r}（可选 {' | '.join(ASR_BACKEND_KINDS)}）"]
    return probe_whisper_model(resolve(config.whisper_model_dir))


def prepare_asr_backend(config: ListenConfig) -> Any:
    """构造 + ``load()`` + ``warmup()``；失败按 ``asr.backend_fallback`` 回退一次。

    回退规则（D-051，任务卡硬约束）：

    * 只有 ``backend_fallback`` 非空、且不等于当前后端时才回退；回退成功打 **warning**；
    * **禁止回退成 stub**——静默降级成「假听得见」是明令禁止的，配置成 stub 直接报错；
    * 未知后端名（配置写错）**不回退**，属于配置错误，直接抛 :class:`AsrError`。
    """
    primary = _check_asr_kind(_configured_asr_kind(config), what="asr.backend")
    fallback = _normalize_asr_kind(getattr(config, "asr_backend_fallback", ""))
    if fallback:
        _check_asr_kind(fallback, what="asr.backend_fallback")
    try:
        backend = build_asr_backend(config, kind=primary)
        backend.load()
        backend.warmup()
        return backend
    except AsrError as exc:
        if not fallback or fallback == primary:
            raise
        if fallback == "stub":
            raise AsrError(
                f"ASR 后端 {primary} 加载失败（{exc}）；asr.backend_fallback=stub 被拒绝："
                f"禁止静默降级成可控桩"
            ) from exc
        log.warning("ASR 后端 %s 加载失败（%s）；按 asr.backend_fallback 回退到 %s",
                    primary, exc, fallback)
        backend = build_asr_backend(config, kind=fallback)
        backend.load()
        backend.warmup()
        return backend


# --------------------------------------------------------------------------- #
# 服务
# --------------------------------------------------------------------------- #
class ListenService:
    """实现 :class:`host.voice.service.AsrBackend` 的常听服务。"""

    #: 未加载 ASR 时的兜底名；加载后 :attr:`name` 反映真实后端（D-051 可切换）
    _DEFAULT_NAME = "local-faster-whisper"

    def __init__(self, config: ListenConfig | None = None) -> None:
        self.config = config or ListenConfig()
        self._listeners: list[Any] = []
        self._loop = AsyncLoopThread("voice-listen", on_error=self._on_loop_error)
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="voice-asr"
        )
        self._capture: AudioCapture | None = None
        self._kws: KeywordSpotter | None = None
        self._vad_model: SileroVad | None = None
        self._segmenter: VadSegmenter = VadSegmenter(self.config.vad_config())
        self._asr: Any | None = None
        self._running = False
        self._pipeline_task: asyncio.Task[None] | None = None
        self._started_at: float | None = None
        self._start_elapsed_s: float | None = None

        # -- 控制面（宿主线程只写 Event；状态迁移在 pipeline 线程） --
        self._hotkey_down = threading.Event()
        self._pause_requested = threading.Event()
        self._stop_requested = threading.Event()
        self._pause_acked = False
        self._ignore_hotkey_until_release = False

        # -- 状态机（只允许 pipeline 线程改） --
        self._state = "idle"                 # idle | window | hotkey
        self._window_until = 0.0
        self._hotkey_buf: list[np.ndarray] = []
        self._hotkey_started_at = 0.0
        self._generation = 0                 # 丢弃/暂停/热键抢占时 +1；旧 ASR 结果作废
        self._utterance_id = 0               # 每次 VAD 开口 +1；中间结果只对当前句有效
        self._partial_inflight = False
        self._partial_future: concurrent.futures.Future[Any] | None = None
        self._last_partial_at = 0.0

        # -- 统计 / 自证证据 --
        self._event_log: list[tuple[float, str]] = []    # (monotonic, 事件名小写)
        self._counts: dict[str, int] = {
            "wake": 0, "speech_start": 0, "speech_end": 0,
            "partial": 0, "final": 0, "hotkey_press": 0, "hotkey_final": 0,
        }
        self._latencies: dict[str, list[float]] = {
            "wake_to_window_ms": [],
            "speech_end_to_final_ms": [],
            "asr_elapsed_ms": [],
            "vad_block_ms": [],
            "kws_block_ms": [],
        }
        self._pause_windows: list[dict[str, Any]] = []
        self._active_pause: dict[str, Any] | None = None
        self._load_errors: list[str] = []
        self._block_count = 0
        self._last_error: str | None = None

    # ------------------------------------------------------------------ #
    # AsrBackend 协议
    # ------------------------------------------------------------------ #
    @property
    def name(self) -> str:
        """后端名：反映真实 ASR 后端（D-051 可切换；未加载时用默认名）。"""
        backend = self._asr
        if backend is not None:
            backend_name = getattr(backend, "name", None)
            if backend_name:
                return str(backend_name)
        return self._DEFAULT_NAME

    def subscribe(self, on_event: Any) -> None:
        """注册事件回调（可多次）。回调在 pipeline 线程被同步调用，**必须快速返回**。"""
        if on_event is not None:
            self._listeners.append(on_event)

    async def start(self) -> None:
        """打开麦克风 + 加载/预热模型。失败**抛异常**（不许静默降级）。"""
        if self._running:
            return
        # 允许 stop() 之后再次 start()：线程池被 shutdown 过就重建一个
        if getattr(self._executor, "_shutdown", False):
            self._executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="voice-asr"
            )
        self._stop_requested.clear()
        self._pause_requested.clear()
        self._hotkey_down.clear()
        self._pause_acked = False
        t0 = time.monotonic()
        self._loop.start()
        try:
            await asyncio.get_running_loop().run_in_executor(self._executor, self._blocking_start)
        except BaseException:
            self._safe_close_capture()
            self._loop.stop()
            raise
        self._running = True
        self._started_at = time.monotonic()
        self._start_elapsed_s = time.monotonic() - t0
        self._stop_requested.clear()
        # spawn：异常走 AsyncLoopThread.on_error，不会被静默吞掉
        self._loop.spawn(self._pipeline())
        log.info(
            "ListenService 已启动 (%.2fs): capture=%s state=%s wake=%s lang=%s",
            self._start_elapsed_s,
            self._capture.source_name if self._capture else "none",
            self._state, self.config.wake_word_enabled, self.config.language,
        )

    async def stop(self) -> None:
        """幂等释放：停 pipeline → 关设备 → 停线程池。"""
        if not self._running and self._loop.loop is None:
            return
        self._running = False
        self._stop_requested.set()
        if self._loop.running:
            try:
                await asyncio.wrap_future(self._loop.submit(self._cancel_pipeline()))
            except Exception:                                 # noqa: BLE001
                log.debug("取消 pipeline 时出错", exc_info=True)
        try:
            await asyncio.get_running_loop().run_in_executor(self._executor, self._safe_close_capture)
        except Exception:                                     # noqa: BLE001
            log.debug("关闭采集时出错", exc_info=True)
        self._loop.stop()
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:                                     # noqa: BLE001
            log.debug("关闭 ASR 线程池出错", exc_info=True)
        log.info("ListenService 已停止: %s", _fmt_counts(self._counts))

    async def set_paused(self, paused: bool) -> None:
        """宿主在 TTS 开始/结束时调。播放期间暂停常听采集（防自听）。

        * 暂停对「常听」**立即**生效：采集回调直接丢块，链路里一个样本都进不来；
          随后 pipeline 会丢掉在途段并让在跑的 ASR 结果作废（本方法等它确认）。
        * **热键优先**：热键按住期间即使宿主说「在播放」，也照录（``ARCHITECTURE.md`` §6.4）。
        """
        paused = bool(paused)
        if not self.config.pause_while_speaking:
            log.info("set_paused(%s) 被忽略：配置 pause_while_speaking=false", paused)
            return
        was_paused = self._pause_requested.is_set()
        if paused == was_paused:
            return
        if paused:
            self._pause_requested.set()
            self._generation += 1                             # 在跑的 ASR 结果作废
            if self._capture is not None and not self._hotkey_down.is_set():
                self._apply_capture_pause()
                self._capture.discard_pending()
            self._active_pause = {
                "paused_at": time.monotonic(),
                "paused_wall": time.time(),
                "events_at_pause": len(self._event_log),
                "dropped_at_pause": self._capture.blocks_dropped_paused if self._capture else 0,
                "hotkey_active": self._hotkey_down.is_set(),
            }
            log.info("挂起常听（播放开始）@ %.3f", self._active_pause["paused_at"])
            await self._wait_pause_ack()
            if not self._hotkey_down.is_set() and self._active_pause is not None:
                self._active_pause["paused_at"] = time.monotonic()
                self._active_pause["ack_at"] = self._active_pause["paused_at"]
        else:
            self._pause_requested.clear()
            if self._active_pause is not None:
                win = self._active_pause
                win["resumed_at"] = time.monotonic()
                win["resumed_wall"] = time.time()
                win["events_during_pause"] = len(self._event_log) - int(win["events_at_pause"])
                win["dropped_during_pause"] = (
                    (self._capture.blocks_dropped_paused if self._capture else 0)
                    - int(win["dropped_at_pause"])
                )
                win["asr_events_during_pause"] = sum(
                    1 for _ts, name in self._event_log[int(win["events_at_pause"]):]
                    if name in ("wake", "speech_start", "speech_end", "partial", "final")
                )
                self._pause_windows.append(win)
                log.info(
                    "恢复常听（播放结束）@ %.3f：暂停 %.2fs，期间采集丢块=%d，ASR 事件=%d",
                    win["resumed_at"], win["resumed_at"] - win["paused_at"],
                    win["dropped_during_pause"], win["asr_events_during_pause"],
                )
                self._active_pause = None
            self._apply_capture_pause()

    async def _wait_pause_ack(self, timeout_s: float = 1.0) -> None:
        """等 pipeline 把「暂停」处理完（最多 1 s；没启动的话直接返回）。"""
        if not self._running:
            return
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._pause_acked:
                return
            await asyncio.sleep(0.005)
        log.warning("等 pipeline 确认暂停超时（%.1fs）；采集已暂停，状态机会在下个 tick 补齐",
                    timeout_s)

    async def selfcheck(self) -> list[str]:
        """自证：返回问题列表（空 = 正常）。覆盖「无麦 / 模型缺失 / 权重未就绪」三种态。"""
        problems: list[str] = []

        # 1) 依赖
        for module, label in (("sounddevice", "sounddevice"), ("numpy", "numpy")):
            try:
                __import__(module)
            except Exception as exc:                          # noqa: BLE001
                problems.append(f"缺少依赖 {label}: {type(exc).__name__}: {exc}")

        # 2) 无麦
        try:
            devices = list_input_devices()
            if not devices:
                problems.append("无麦克风：系统没有可用的输入设备（可用 --inject WAV 走注入自证链路）")
        except CaptureError as exc:
            problems.append(f"无麦克风：{exc}")

        # 3) 模型缺失 / 权重未就绪（D-051：按 asr.backend 选探针；默认仍是 faster-whisper）
        problems.extend(probe_asr_backend(self.config))
        problems.extend(probe_kws_model(self.config.kws_config()))
        problems.extend(probe_silero_model(resolve(self.config.silero_model)))
        problems.extend(self._load_errors)

        if self._running:
            for label, backend in (("ASR", self._asr), ("KWS", self._kws), ("VAD", self._vad_model)):
                if backend is None:
                    continue
                if not getattr(backend, "ready", True):
                    problems.append(f"权重未就绪: {label} 未成功加载")
            if self._asr is not None and getattr(self._asr, "warmup_elapsed_s", None) is None:
                problems.append("权重未就绪: ASR 尚未预热（warmup 未完成）")
        return problems

    # ------------------------------------------------------------------ #
    # 热键（S6 绑定真实键盘后调这两个；协议外的公开扩展）
    # ------------------------------------------------------------------ #
    async def hotkey_down(self) -> None:
        """按下热键：**立刻压过常听**（同一时刻只有一条录音流）。

        这里只改 Event + 采集开关（线程安全的控制面动作）；真正的状态迁移由
        pipeline 线程在下一个 tick 完成（≤50 ms）。
        """
        if self._hotkey_down.is_set():
            return
        self._hotkey_down.set()
        self._ignore_hotkey_until_release = False
        self._counts["hotkey_press"] += 1
        log.info("热键按下：常听立即让路（当时 state=%s, 播放暂停=%s）",
                 self._state, self._pause_requested.is_set())
        self._apply_capture_pause()          # 播放中按热键 → 把采集恢复
        self._wake_pipeline()

    async def hotkey_up(self) -> None:
        """松开热键：这段音频送 ASR，出 ``FinalTranscript(from_hotkey=True)``。"""
        if not self._hotkey_down.is_set():
            return
        # 先把「松开前已经进队列」的音频交给 pipeline 吃掉（≤150 ms），
        # 否则最后几十毫秒的话音会丢（pipeline 每 50 ms 才醒一次）。
        deadline = time.monotonic() + 0.15
        while time.monotonic() < deadline:
            queue_len = self._capture.stats()["queue_len"] if self._capture is not None else 0
            if queue_len == 0:
                break
            await asyncio.sleep(0.005)
        self._hotkey_down.clear()
        self._ignore_hotkey_until_release = False
        # 若宿主仍在播放：热键松开后重新暂停常听
        self._apply_capture_pause()
        self._wake_pipeline()

    def _wake_pipeline(self) -> None:
        """让 pipeline 尽快跑一轮（它本来 50 ms 也会醒；这里只是别让唤醒延迟叠两拍）。"""
        loop = self._loop.loop
        if loop is not None and loop.is_running():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(lambda: None)

    # ------------------------------------------------------------------ #
    # 启动 / 关闭（阻塞部分，跑在 executor 里）
    # ------------------------------------------------------------------ #
    def _blocking_start(self) -> None:
        cfg = self.config
        self._load_errors.clear()

        # 1) 先把模型装好、预热完，**最后**才打开采集：
        #    否则加载的 4~5 秒里采集队列会堆满（注入源还会直接喂进开头的字）。
        # 2) VAD：权重缺失 = 启动失败（不许静默降级）
        if cfg.vad_backend is not None:
            self._vad_model = cfg.vad_backend
        else:
            try:
                self._vad_model = load_silero_vad(
                    resolve(cfg.silero_model), sample_rate=SAMPLE_RATE, threshold=cfg.vad_threshold
                )
            except VadError as exc:
                self._load_errors.append(f"VAD 权重未就绪: {exc}")
                raise
            log.info("silero-vad 已加载 (%s): %s", self._vad_model.version,
                     resolve(cfg.silero_model))

        # 3) KWS（可选：wake_word_enabled=False 时不加载）
        if cfg.wake_word_enabled:
            if cfg.kws_backend is not None:
                self._kws = cfg.kws_backend
            else:
                try:
                    self._kws = KeywordSpotter(cfg.kws_config())
                    self._kws.load()
                except KwsError as exc:
                    self._load_errors.append(f"KWS 权重未就绪: {exc}")
                    raise
                log.info("KWS 已就绪: 唤醒词=%s", "/".join(cfg.wake_words))
        else:
            log.info("唤醒词关闭：VAD 切出语音就直接转写（§6.3 模式）")

        # 4) ASR：按 asr.backend 选后端（D-051；默认仍是已验收的 faster-whisper），
        #    加载失败按 asr.backend_fallback 回退（**不回退成 stub**）；注入后端优先（单测/自证）
        if cfg.asr_backend is not None:
            self._asr = cfg.asr_backend
            try:
                self._asr.load()
                self._asr.warmup()
            except AsrError as exc:
                self._load_errors.append(f"ASR 权重未就绪: {exc}")
                raise
        else:
            try:
                self._asr = prepare_asr_backend(cfg)
            except AsrError as exc:
                self._load_errors.append(f"ASR 权重未就绪: {exc}")
                raise
        log.info("ASR 已就绪: %s（asr.backend=%s，language=%s 固定）",
                 self._asr.name, _configured_asr_kind(cfg), cfg.language)

        # 5) 采集最后打开（设备/注入源），失败要抛
        try:
            self._capture = self._build_capture()
        except CaptureError as exc:
            self._load_errors.append(f"无麦克风: {exc}")
            raise
        self._capture.open()
        if self._pause_requested.is_set() and not self._hotkey_down.is_set():
            self._apply_capture_pause()          # 启动前宿主就在播放：一开始就不采

    def _build_capture(self) -> AudioCapture:
        cfg = self.config
        if cfg.capture is not None:
            return cfg.capture
        if not cfg.inject:
            return AudioCapture(device=cfg.device)
        files = _inject_files(cfg.inject)
        capture = AudioCapture(device=cfg.device)
        capture._source = WavFileSource(       # noqa: SLF001 - 注入源要绑同一条回调
            capture._on_block,                # noqa: SLF001
            files,
            gap_s=cfg.inject_gap_s,
            loop=cfg.inject_loop,
            realtime=cfg.inject_realtime,
        )
        log.info("采集使用注入源（自证）：%d 个文件，loop=%s，共 %.2fs",
                 len(files), cfg.inject_loop,
                 sum(read_wav_16k(f).size for f in files) / SAMPLE_RATE)
        return capture

    def _safe_close_capture(self) -> None:
        capture, self._capture = self._capture, None
        if capture is not None:
            with contextlib.suppress(Exception):
                capture.close()

    async def _cancel_pipeline(self) -> None:
        task, self._pipeline_task = self._pipeline_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ------------------------------------------------------------------ #
    # pipeline（跑在 voice-listen 的 asyncio 循环线程）
    # ------------------------------------------------------------------ #
    async def _pipeline(self) -> None:
        loop = asyncio.get_running_loop()
        capture = self._capture
        assert capture is not None
        self._pipeline_task = asyncio.current_task()
        log.info("pipeline 启动: %s", capture.source_name)
        last_partial_check = 0.0
        try:
            while self._running and not self._stop_requested.is_set():
                # 1) 热键状态迁移（暂停中按热键也要能开始录音）
                self._sync_hotkey(time.monotonic())
                # 2) 暂停态：不处理任何块（采集回调已经在丢），只等恢复/热键
                if self._pause_requested.is_set() and not self._hotkey_down.is_set():
                    if not self._pause_acked:
                        self._segmenter.reset()
                        if self._kws is not None:
                            self._kws.reset()
                        self._state = "idle"
                        self._window_until = 0.0
                        self._pause_acked = True
                        log.info("常听已挂起（播放中）：采集丢块、在途段丢弃、不产 ASR 事件")
                    capture.discard_pending()
                    await asyncio.sleep(0.02)
                    continue
                if self._pause_acked:
                    self._pause_acked = False
                    self._segmenter.reset()
                    # 注意：热键按住时状态是 hotkey，别把它重置回 idle（否则会重复开录）
                    if self._state != "hotkey":
                        self._state = "idle"
                        self._window_until = 0.0
                    log.info("常听已恢复（播放结束）" if self._state != "hotkey"
                             else "常听恢复判定：热键仍在按住，保持独占录音")
                # 3) 取块 → 处理
                blocks = await loop.run_in_executor(None, capture.drain_wait, 0.05, 64)
                for block in blocks:
                    if self._stop_requested.is_set():
                        break
                    self._handle_block(block, time.monotonic())
                self._sync_hotkey(time.monotonic())
                now = time.monotonic()
                self._tick(now)
                if self.config.partials_enabled and now - last_partial_check >= 0.2:
                    last_partial_check = now
                    self._maybe_schedule_partial(now)
        except asyncio.CancelledError:
            log.info("pipeline 被取消")
            raise
        except Exception:                                     # noqa: BLE001
            log.exception("pipeline 异常退出")
            raise

    def _sync_hotkey(self, now: float) -> None:
        """把「热键 Event」翻译成状态迁移（只允许 pipeline 线程调）。"""
        down = self._hotkey_down.is_set()
        if down and self._state != "hotkey" and not self._ignore_hotkey_until_release:
            self._start_hotkey_recording()
        elif not down and self._state == "hotkey":
            self._finish_hotkey_recording()

    def _tick(self, now: float) -> None:
        """时间驱动的逻辑：唤醒窗到期 / 热键按住超时。"""
        if self._state == "window" and now >= self._window_until:
            self._state = "idle"
            self._window_until = 0.0
            if self._kws is not None:
                self._kws.reset()
            log.info("唤醒窗到期 → 回到 idle（等唤醒词）")
        if self._state == "hotkey" and now - self._hotkey_started_at >= self.config.max_utterance_s:
            log.warning("热键按住超过 %.0fs，强制收尾", self.config.max_utterance_s)
            self._ignore_hotkey_until_release = True
            self._finish_hotkey_recording()

    def _handle_block(self, block: np.ndarray, now: float) -> None:
        """一块音频的处理（pipeline 线程；KWS/VAD 推理都在这里，**不在回调线程**）。"""
        self._block_count += 1

        # 热键态边界：松开发生在两个块之间时，这里先把热键段收尾
        if self._state == "hotkey" and not self._hotkey_down.is_set():
            self._finish_hotkey_recording()

        # 热键态：只往热键缓冲里攒，不跑常听 KWS/VAD（一条录音流）
        if self._state == "hotkey" and self._hotkey_down.is_set():
            self._hotkey_buf.append(block)
            return
        # 宿主正在播放（常听暂停）：这块直接丢
        if self._pause_requested.is_set() and not self._hotkey_down.is_set():
            return

        # ---- KWS（只在 idle 态跑）----
        if self._kws is not None and self._state == "idle":
            t0 = time.monotonic()
            try:
                hits = self._kws.process(block)
            except Exception:                                 # noqa: BLE001
                log.exception("KWS 推理失败")
                hits = []
            self._latencies["kws_block_ms"].append((time.monotonic() - t0) * 1000.0)
            for keyword, score in hits:
                self._on_wake(keyword, score, now)

        # ---- VAD 切段 ----
        probs: list[float] = []
        t0 = time.monotonic()
        if self._vad_model is not None:
            try:
                probs = self._vad_model.process(block)
            except Exception:                                 # noqa: BLE001
                log.exception("VAD 推理失败")
                probs = []
        self._latencies["vad_block_ms"].append((time.monotonic() - t0) * 1000.0)
        prob = probs[-1] if probs else 0.0
        for event in self._segmenter.feed(block, prob):
            self._on_vad_event(event, now)

    # ---- 事件处理 ---------------------------------------------------- #
    def _on_wake(self, keyword: str, score: float, now: float) -> None:
        # KWS 命中后先把窗口开起来再发事件（「唤醒→在听」同一个 tick，实测 < 1 ms）
        self._state = "window"
        self._window_until = now + float(self.config.conversation_window_s)
        self._segmenter.reset()
        if self._kws is not None:
            self._kws.reset()
        self._counts["wake"] += 1
        self._latencies["wake_to_window_ms"].append((time.monotonic() - now) * 1000.0)
        self._emit(WakeEvent(keyword=keyword, score=float(score)))
        log.info("唤醒命中: keyword=%s → 进入 %.0fs 对话窗（唤醒→在听 %.1fms）",
                 keyword, self.config.conversation_window_s,
                 self._latencies["wake_to_window_ms"][-1])

    def _on_vad_event(self, event: Any, now: float) -> None:
        if event.kind == "start":
            self._utterance_id += 1
            if self._state != "window" and self.config.wake_word_enabled:
                log.debug("收到语音但当前非唤醒窗（idle）：忽略这段")
                return
            self._counts["speech_start"] += 1
            self._window_until = now + float(self.config.conversation_window_s)
            self._emit(SpeechStart())
            log.info("VAD 开口")
            return

        if event.kind != "end":
            return
        pcm = np.asarray(event.pcm if event.pcm is not None else np.zeros(0, np.float32),
                         dtype=np.float32)
        duration = float(event.duration_s)
        if self.config.wake_word_enabled and self._state != "window":
            log.debug("非唤醒窗的整段语音被丢弃 (%.2fs)", duration)
            return
        self._counts["speech_end"] += 1
        self._emit(SpeechEnd(duration_s=round(duration, 3)))
        self._window_until = now + float(self.config.conversation_window_s)
        log.info("VAD 说完: %.2fs / %d 采样，送 ASR", duration, pcm.size)
        self._schedule_final({
            "generation": self._generation,
            "pcm": pcm,
            "duration_s": duration,
            "t_end": time.monotonic(),
            "from_hotkey": False,
        })

    # ---- 热键 -------------------------------------------------------- #
    def _start_hotkey_recording(self) -> None:
        if self._state == "hotkey":
            return
        self._state = "hotkey"
        self._discard_inflight("热键按下：常听在途段丢弃")
        self._hotkey_started_at = time.monotonic()
        pad = int(SAMPLE_RATE * self.config.vad_pad_ms / 1000)
        pre = self._capture.ring.last(pad) if self._capture is not None else np.zeros(0, np.float32)
        self._hotkey_buf = [pre] if pre.size else []
        self._counts["speech_start"] += 1
        self._emit(SpeechStart())
        log.info("热键开始录音（含 %d ms 前置 pad，独占录音流）", self.config.vad_pad_ms)

    def _finish_hotkey_recording(self) -> None:
        if self._state != "hotkey":
            return
        self._state = "idle"
        self._window_until = time.monotonic() + float(self.config.conversation_window_s)
        pcm = (np.concatenate(self._hotkey_buf) if self._hotkey_buf
               else np.zeros(0, dtype=np.float32))
        self._hotkey_buf = []
        duration = pcm.size / float(SAMPLE_RATE)
        self._counts["speech_end"] += 1
        self._emit(SpeechEnd(duration_s=round(duration, 3)))
        log.info("热键松开：%.2fs / %d 采样，送 ASR（from_hotkey=True）", duration, pcm.size)
        if duration < self.config.hotkey_min_speech_s:
            log.warning("热键段太短（%.2fs < %.2fs），不送 ASR", duration,
                        self.config.hotkey_min_speech_s)
            return
        self._schedule_final({
            "generation": self._generation,
            "pcm": pcm,
            "duration_s": duration,
            "t_end": time.monotonic(),
            "from_hotkey": True,
        })

    def _discard_inflight(self, reason: str) -> None:
        """把在途的常听 utterance 丢掉，并让在跑的 ASR 结果作废。"""
        had = self._segmenter.speaking
        self._generation += 1
        self._last_partial_at = 0.0
        self._segmenter.reset()
        if self._kws is not None:
            self._kws.reset()
        if had:
            log.info("%s", reason)

    # ---- ASR 调度 ---------------------------------------------------- #
    def _schedule_final(self, job: dict[str, Any]) -> None:
        loop = self._loop.loop
        if loop is None or not loop.is_running():
            log.warning("ASR 结果丢弃：voice-listen 循环已停")
            return
        loop.call_soon_threadsafe(lambda: self._submit_final(job))

    def _submit_final(self, job: dict[str, Any]) -> None:
        """final 优先：把还没开跑的中间转写作废。"""
        pending, self._partial_future = self._partial_future, None
        if pending is not None and pending.cancel():
            self._partial_inflight = False
            log.info("取消排队中的中间转写，给 final 让路")
        loop = self._loop.loop
        assert loop is not None
        loop.create_task(self._asr_job(job, partial=False))

    def _maybe_schedule_partial(self, now: float) -> None:
        if not self._segmenter.speaking or self._partial_inflight:
            return
        if self._segmenter.utterance_duration_s < self.config.partial_min_speech_s:
            return
        # 末尾已经开始静音 = 这句话快要结束了，别再抢 CPU（否则 final 要等它）
        if self._segmenter.trailing_silence_blocks > 0:
            return
        if now - self._last_partial_at < self.config.partial_interval_s:
            return
        pcm = self._segmenter.current_audio()
        if pcm.size == 0:
            return
        max_samples = int(self.config.partial_max_audio_s * SAMPLE_RATE)
        if pcm.size > max_samples:
            pcm = pcm[-max_samples:]
        self._last_partial_at = now
        self._partial_inflight = True
        job = {"generation": self._generation, "utterance": self._utterance_id, "pcm": pcm,
               "duration_s": pcm.size / SAMPLE_RATE, "t_end": now, "from_hotkey": False}
        loop = self._loop.loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: loop.create_task(self._asr_job(job, partial=True)))

    async def _asr_job(self, job: dict[str, Any], *, partial: bool) -> None:
        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(self._executor, self._transcribe_sync, job["pcm"], partial)
            if partial:
                self._partial_future = future
            result = await future
        except concurrent.futures.CancelledError:
            log.info("中间转写已取消（final 优先）")
            if partial:
                self._partial_inflight = False
            return
        except AsrError as exc:
            log.error("ASR 失败: %s", exc)
            self._last_error = str(exc)
            if partial:
                self._partial_inflight = False
            return
        except Exception:                                     # noqa: BLE001
            log.exception("ASR 任务异常")
            if partial:
                self._partial_inflight = False
            return
        if partial:
            self._partial_inflight = False
            self._partial_future = None
            if (int(job["generation"]) != self._generation
                    or int(job["utterance"]) != self._utterance_id):
                log.debug("丢弃过期中间结果 (gen=%s utt=%s)", job["generation"], job["utterance"])
                return
        elif int(job["generation"]) != self._generation:
            log.info("丢弃过期 final（期间被暂停/热键抢占过，gen=%s != %s）",
                     job["generation"], self._generation)
            return
        if partial:
            if result.text:
                self._counts["partial"] += 1
                self._latencies["asr_elapsed_ms"].append(result.elapsed_s * 1000.0)
                self._emit(PartialTranscript(text=result.text))
                log.info("部分转写: %r (%.2fs) [只给 UI，不触发对话]", result.text,
                         result.elapsed_s)
            return
        if not result.text:
            log.info("ASR 结果为空（静音/太短）：不产 FinalTranscript")
            return
        latency_ms = (time.monotonic() - float(job["t_end"])) * 1000.0
        self._latencies["speech_end_to_final_ms"].append(latency_ms)
        self._latencies["asr_elapsed_ms"].append(result.elapsed_s * 1000.0)
        self._counts["final"] += 1
        if job["from_hotkey"]:
            self._counts["hotkey_final"] += 1
        self._emit(FinalTranscript(
            text=result.text,
            lang=self.config.language,                    # 固定语言，不用检测结果
            duration_s=round(float(job["duration_s"]), 3),
            from_hotkey=bool(job["from_hotkey"]),
        ))
        log.info(
            "最终转写%s: %r (audio=%.2fs asr=%.2fs，VAD说完→出字=%.0fms)",
            "[热键]" if job["from_hotkey"] else "",
            result.text, job["duration_s"], result.elapsed_s, latency_ms,
        )

    def _transcribe_sync(self, pcm: np.ndarray, partial: bool) -> AsrResult:
        assert self._asr is not None
        return self._asr.transcribe(pcm, partial=partial)

    # ---- 暂停 / 采集 -------------------------------------------------- #
    def _apply_capture_pause(self) -> None:
        """采集的暂停态 = 宿主要求暂停 且 热键没按住（热键优先）。线程安全。"""
        if self._capture is None:
            return
        should_pause = self._pause_requested.is_set() and not self._hotkey_down.is_set()
        self._capture.set_paused(should_pause, reason="host-playback")

    # ---- 事件发射 ---------------------------------------------------- #
    _EVENT_KEYS = {
        "WakeEvent": "wake",
        "SpeechStart": "speech_start",
        "SpeechEnd": "speech_end",
        "PartialTranscript": "partial",
        "FinalTranscript": "final",
    }

    def _emit(self, event: VoiceEvent) -> None:
        name = type(event).__name__
        self._event_log.append((time.monotonic(), self._EVENT_KEYS.get(name, name.lower())))
        if len(self._event_log) > 4096:
            del self._event_log[:2048]
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:                                 # noqa: BLE001
                log.exception("事件回调抛异常（已隔离）: %s", name)

    def _on_loop_error(self, exc: BaseException) -> None:
        log.error("voice-listen 循环内未捕获异常: %s: %s", type(exc).__name__, exc)
        self._last_error = f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------ #
    # 自证读数
    # ------------------------------------------------------------------ #
    @property
    def stats(self) -> dict[str, Any]:
        def agg(key: str) -> dict[str, float]:
            values = self._latencies.get(key) or []
            if not values:
                return {"n": 0, "avg_ms": 0.0, "max_ms": 0.0}
            return {"n": len(values), "avg_ms": round(sum(values) / len(values), 3),
                    "max_ms": round(max(values), 3)}

        return {
            "name": self.name,
            "running": self._running,
            "state": self._state,
            "start_s": None if self._start_elapsed_s is None else round(self._start_elapsed_s, 3),
            "config": {
                "device": self.config.device,
                "inject": self.config.inject,
                "wake_word_enabled": self.config.wake_word_enabled,
                "wake_words": list(self.config.wake_words),
                "conversation_window_s": self.config.conversation_window_s,
                "language": self.config.language,
                "partials_enabled": self.config.partials_enabled,
                "pause_while_speaking": self.config.pause_while_speaking,
            },
            "counts": dict(self._counts),
            "latency": {
                "wake_to_window_ms": agg("wake_to_window_ms"),
                "speech_end_to_final_ms": agg("speech_end_to_final_ms"),
                "asr_elapsed_ms": agg("asr_elapsed_ms"),
                "vad_block_ms": agg("vad_block_ms"),
                "kws_block_ms": agg("kws_block_ms"),
            },
            "blocks": self._block_count,
            "capture": self._capture.stats() if self._capture is not None else {},
            "vad": self._segmenter.stats(),
            "asr": (self._asr.stats() if self._asr is not None and hasattr(self._asr, "stats")
                    else {}),
            "kws": (self._kws.stats() if self._kws is not None and hasattr(self._kws, "stats")
                    else {}),
            "pause_windows": list(self._pause_windows),
            "active_pause": dict(self._active_pause) if self._active_pause else None,
            "load_errors": list(self._load_errors),
            "last_error": self._last_error,
            "events": [name for _ts, name in self._event_log[-64:]],
        }


def _fmt_counts(counts: dict[str, int]) -> str:
    return " ".join(f"{k}={v}" for k, v in counts.items())


def make_service_from_config(cfg_like: dict[str, Any] | None = None) -> ListenService:
    """从 ``shared.config.DEFAULT_CONFIG["asr"]`` 这类 dict 建服务（给 S6 接配置）。"""
    data = dict(cfg_like or {})
    kwargs: dict[str, Any] = {}
    mapping = {
        "wake_word_enabled": "wake_word_enabled",
        "wake_words": "wake_words",
        "conversation_window_s": "conversation_window_s",
        "language": "language",
        "vad_min_speech_ms": "vad_min_speech_ms",
        "vad_min_silence_ms": "vad_min_silence_ms",
        "max_utterance_s": "max_utterance_s",
        "whisper_compute": "compute_type",
        # D-051：ASR 后端可切换（默认 faster-whisper；sensevoice = llama.cpp/GGUF 单二进制）
        "backend": "asr_backend_kind",
        "backend_fallback": "asr_backend_fallback",
        "sensevoice_dir": "sensevoice_dir",
        "sensevoice_exe": "sensevoice_exe",
        "sensevoice_model": "sensevoice_model",
        "sensevoice_vad": "sensevoice_vad",
        "sensevoice_backend": "sensevoice_backend",
        "sensevoice_timeout_s": "sensevoice_timeout_s",
    }
    for src, dst in mapping.items():
        if src in data and data[src] is not None:
            kwargs[dst] = data[src]
    if isinstance(kwargs.get("wake_words"), list):
        kwargs["wake_words"] = tuple(kwargs["wake_words"])
    # 配置里的 whisper_model 是 "small" 这类名字，映射到 resources/asr/faster-whisper-<name>
    whisper = data.get("whisper_model")
    if whisper:
        name = str(whisper).strip()
        candidate = app_root() / "resources" / "asr" / f"faster-whisper-{name}"
        if candidate.is_dir():
            kwargs["whisper_model_dir"] = str(candidate)
    return ListenService(ListenConfig(**kwargs))
