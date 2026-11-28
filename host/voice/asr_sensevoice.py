"""SenseVoiceSmall（FunASR on llama.cpp / GGUF）ASR 后端——**纯 C++ 单二进制，运行时无 Python 依赖**。

来历（D-051）
-------------
已验收的 :class:`host.voice.asr.FasterWhisperAsr` 依赖 ``faster_whisper``（CTranslate2 等 Python 生态）。
D-051 增加这条**纯 C++ 单二进制**的后端做对比/备选：FunASR 官方把 SenseVoiceSmall 导出成 GGUF，
``llama-funasr-sensevoice.exe`` 负责全部推理（kaldi fbank 前端 + SAN-M encoder + CTC + 内置 FSMN-VAD），
本文件只做「numpy PCM → 临时 WAV → 子进程 → 文本」这一段胶水。

接口
----
与 :class:`host.voice.asr.FasterWhisperAsr` **同形**（``ListenService`` 只依赖这些）::

    ready: bool
    probe() -> list[str]              # 文件级自检，不加载
    load() -> None                    # 校验文件 + 起一次极短静音进程确认 exe 可跑
    warmup() -> float                 # 再跑一次短静音并记耗时（把进程冷启动留在启动期）
    transcribe(pcm, partial=False) -> AsrResult
    stats() -> dict
    name: str                         # "local-sensevoice-gguf"

``AsrResult`` / ``AsrError`` / ``SAMPLE_RATE`` 直接复用 ``host.voice.asr``（同一份语义），
``lang`` 一律用**配置语言**（默认 zh）：D-001 的硬要求是语言固定、绝不自动检测。

进程模型（本后端的核心取舍，必须知道）
------------------------------------
exe 是**一次性 CLI**，没有常驻/流式模式：每次 ``transcribe`` 都起一个新进程，
固定成本 = 模型加载 ~0.6–0.7 s（298 MB GGUF），另加推理（0.2 s 音频 ≈ 0.01 s，
4.8 s 音频 ≈ 0.8 s）。所以：

* **每次调用约 0.7 s 的加载开销是本后端的固有成本**，不是 bug。验收看的是
  「VAD 说完 → FinalTranscript 出字」总延迟是否仍在可接受范围（实测对比见
  ``docs/progress-S3a.md`` 的 D-051 一节）。
* **不实现常驻进程**：要消掉这 0.7 s 只能给 exe 加 mmap/管道常驻协议（改 C++），
  上游包里的 ``server/funasr_gguf_server.py`` 也是「每请求起子进程」，同样省不掉。本轮不做。
* **partial 不支持（默认）**：CLI 没有流式接口；若每个中间结果（约每 2 s 一个）都起进程，
  每次 ~1.2 s 会打满 CPU，并把 final 出字往后拖。``partial_via_process=False`` 时
  partial 直接返回空文本（**不产进程**）。要打开可以配置，代价见上。

临时文件（DSH 沙箱注意）
------------------------
临时 WAV 写到仓库内 ``_data/asr-tmp/``（``config.tmp_dir``），**不用**
``tempfile.mkdtemp()``：DSH workspace-write 沙箱下系统临时目录建出来是 0700、进程不可写
（同 ``tests/test_ui_s6.py`` 的处理）。每次 ``transcribe`` 完立即删；启动时顺手清 10 分钟前的残留。
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from host.voice.asr import SAMPLE_RATE, AsrError, AsrResult, _clean_text
from shared.paths import resolve

__all__ = [
    "DEFAULT_EXE",
    "DEFAULT_MODEL",
    "DEFAULT_TMP_DIR",
    "DEFAULT_VAD",
    "SAMPLE_RATE",
    "SenseVoiceAsr",
    "SenseVoiceConfig",
    "probe_sensevoice",
    "resample_linear",
    "write_wav_16k_mono_s16",
]

log = logging.getLogger("voice.asr.sensevoice")

#: exe 文件名（放在 ``model_dir`` 里；``config.exe`` 为空时用它）
DEFAULT_EXE = "llama-funasr-sensevoice.exe"
DEFAULT_MODEL = "sensevoice-small-q8.gguf"
DEFAULT_VAD = "fsmn-vad.gguf"
#: 仓库内临时目录（不用系统 %TEMP%：DSH 沙箱下不可写）
DEFAULT_TMP_DIR = "_data/asr-tmp"

#: 文件级自检的最小体积（防止「下载了一半」被当成就绪）
MIN_EXE_BYTES = 1 * 1024 * 1024
MIN_MODEL_BYTES = 1024 * 1024
MIN_VAD_BYTES = 100 * 1024
#: 合法进程后端（exe 的 ``--backend``）
VALID_PROCESS_BACKENDS = ("cpu", "cuda", "vulkan")


# --------------------------------------------------------------------------- #
# 配置 / 探针
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SenseVoiceConfig:
    """SenseVoice 后端参数；默认值对齐 ``shared/config.py`` 的 ``asr.sensevoice_*``。"""

    #: 运行时目录（exe + 两个 gguf 都默认放这里）
    model_dir: str = "resources/asr/funasr-llamacpp"
    #: exe 路径；空 = ``<model_dir>/llama-funasr-sensevoice.exe``（可给相对/绝对路径覆盖）
    exe: str = ""
    #: GGUF 模型；相对名 = 相对 ``model_dir``
    model: str = DEFAULT_MODEL
    #: 内置 FSMN-VAD（空 = 不传 ``--vad``：长音频整段转写，不切段。一般不这么用）
    vad: str = DEFAULT_VAD
    #: exe 的 ``--backend``（cpu | cuda | vulkan）。当前下载包是 CUDA arch 86，
    #: 本机 RTX 50 是 sm_120 → 默认 cpu（cuda 需要 Blackwell 包，见 SOURCE.md）
    backend: str = "cpu"
    #: 单次进程超时（秒）；超时抛 AsrError，不静默降级
    timeout_s: float = 60.0
    #: 固定语言（对外事件里的 lang）；不许 "auto"
    language: str = "zh"
    #: 临时 WAV 目录（仓库内相对路径）
    tmp_dir: str = DEFAULT_TMP_DIR
    #: 短于这个时长的段不送 ASR（防静音/咳嗓子触发幻觉；与 faster-whisper 同门限）
    min_duration_s: float = 0.30
    #: 峰值低于这个值视为静音（float32，1.0 = 满幅）
    silence_peak: float = 5e-4
    #: True 时 partial 也起进程（贵：每次 ~1.2 s；默认 False，见模块文档）
    partial_via_process: bool = False
    #: 调试：保留临时 WAV 不删（默认 False，自清理）
    keep_tmp: bool = False

    # -- 路径解析（相对路径一律按 app/ 根解析，与 shared.paths.resolve 一致） --
    @property
    def model_dir_path(self) -> Path:
        return resolve(self.model_dir)

    @property
    def exe_path(self) -> Path:
        if self.exe:
            return resolve(self.exe)
        return self.model_dir_path / DEFAULT_EXE

    def _in_dir(self, name: str) -> Path:
        p = Path(name)
        return p if p.is_absolute() else (self.model_dir_path / p)

    @property
    def model_path(self) -> Path:
        return self._in_dir(self.model)

    @property
    def vad_path(self) -> Path | None:
        return self._in_dir(self.vad) if self.vad else None


def probe_sensevoice(config: SenseVoiceConfig) -> list[str]:
    """文件级自检：返回问题清单（空 = 文件齐）。**不跑进程、不加载模型。**

    覆盖三种可读的失败态：exe 缺失 / 模型缺失 / 文件不完整（下载没完成）。
    """
    problems: list[str] = []

    exe = config.exe_path
    if not exe.is_file():
        problems.append(
            f"sensevoice 可执行文件缺失: {exe}（把 llama-funasr-sensevoice.exe 放进该目录，"
            f"来源见 resources/asr/funasr-llamacpp/SOURCE.md）"
        )
    elif exe.stat().st_size < MIN_EXE_BYTES:
        problems.append(
            f"sensevoice 可执行文件未就绪: {exe} 只有 {exe.stat().st_size} 字节，像是下载没完成"
        )

    model = config.model_path
    if not model.is_file():
        problems.append(f"sensevoice 模型缺失: {model}")
    elif model.stat().st_size < MIN_MODEL_BYTES:
        problems.append(
            f"sensevoice 模型未就绪: {model} 只有 {model.stat().st_size} 字节，像是下载没完成"
        )

    vad = config.vad_path
    if vad is not None:
        if not vad.is_file():
            problems.append(f"fsmn-vad 模型缺失: {vad}（--vad 是 sensevoice 的长音频切段依赖）")
        elif vad.stat().st_size < MIN_VAD_BYTES:
            problems.append(
                f"fsmn-vad 模型未就绪: {vad} 只有 {vad.stat().st_size} 字节，像是下载没完成"
            )

    if str(config.backend).strip().lower() not in VALID_PROCESS_BACKENDS:
        problems.append(
            f"sensevoice backend 非法: {config.backend!r}（可选 {' | '.join(VALID_PROCESS_BACKENDS)}）"
        )
    if not str(config.model_dir).strip():
        problems.append("sensevoice_dir 为空（asr.sensevoice_dir 必须指向运行目录）")
    return problems


# --------------------------------------------------------------------------- #
# PCM / WAV 工具（不引入新依赖：numpy + 标准库 wave 足够）
# --------------------------------------------------------------------------- #
def _as_float_mono(pcm: Any) -> np.ndarray:
    """任意输入 → 1 维 float32（[-1, 1] 量级）。

    * int16 / int32 等整数 PCM：按该 dtype 满幅归一化（int16 → /32768，不引入缩放误差）；
    * float32/float64：原样（仅 reshape + 转 float32）；
    * 多通道：直接 reshape 成一维（调用方给的是 mono；真给立体声会变成交错的单声道，
      仅作兜底，不假装做了下混）。
    """
    audio = np.asarray(pcm)
    if audio.size == 0:
        return np.zeros(0, dtype=np.float32)
    if np.issubdtype(audio.dtype, np.integer):
        info = np.iinfo(audio.dtype)
        scale = float(info.max) + 1.0
        audio = audio.astype(np.float32) / scale
    return np.asarray(audio, dtype=np.float32).reshape(-1)


def resample_linear(audio: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    """线性插值重采样（numpy 足够；自证/麦克风素材够用，不引入 scipy）。

    capture 的 PCM 本来就是 16 kHz，这里只是**兜底**：万一路径变了（例如以后接了
    48 kHz 的 WASAPI 直采），不会把 48 kHz 当 16 kHz 喂给 exe（那会变成 3 倍速鸟叫）。
    """
    data = _as_float_mono(audio)
    src_rate = int(src_rate)
    dst_rate = int(dst_rate)
    if data.size == 0 or src_rate <= 0 or src_rate == dst_rate:
        return data
    n_out = int(round(data.size * dst_rate / float(src_rate)))
    if n_out <= 0:
        return np.zeros(0, dtype=np.float32)
    x_old = np.arange(data.size, dtype=np.float64)
    x_new = np.linspace(0.0, data.size - 1.0, n_out)
    return np.interp(x_new, x_old, data).astype(np.float32)


def write_wav_16k_mono_s16(audio: Any, path: str | Path, *, sample_rate: int = SAMPLE_RATE) -> Path:
    """把 PCM 写成 **16 kHz / mono / s16le WAV**（exe 用包内 miniaudio 读，但这格式最保险）。

    返回实际写出的路径（父目录不存在会建）。float 输入限制在 [-1, 1] 再量化成 int16。
    """
    data = _as_float_mono(audio)
    if int(sample_rate) != SAMPLE_RATE:
        data = resample_linear(data, int(sample_rate), SAMPLE_RATE)
    pcm16 = np.rint(np.clip(data, -1.0, 1.0) * 32767.0).astype(np.int16)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)          # s16le = 2 字节
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm16.tobytes())
    return out


# --------------------------------------------------------------------------- #
# 后端
# --------------------------------------------------------------------------- #
class SenseVoiceAsr:
    """SenseVoiceSmall（llama.cpp/GGUF）后端，实现 ``AsrBackend`` 需要的极小接口。

    线程安全：每次 ``transcribe`` 都是独立子进程 + 独立临时 WAV，理论上可并发；
    但 ``ListenService`` 用单线程 executor 串行调用（与 faster-whisper 同一调度），
    本类也按串行设计（计数不加锁）。
    """

    name = "local-sensevoice-gguf"

    def __init__(self, config: SenseVoiceConfig | None = None) -> None:
        self.config = config or SenseVoiceConfig()
        self._ready = False
        self.load_elapsed_s: float | None = None
        self.warmup_elapsed_s: float | None = None
        self.last_elapsed_s: float | None = None
        self.last_stderr_tail: str = ""
        self.calls = 0
        self.calls_partial = 0
        self.empty_results = 0
        self.processes_spawned = 0

    # -- 状态 ---------------------------------------------------------- #
    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def language(self) -> str:
        return self.config.language

    @property
    def model_path(self) -> Path:
        return self.config.model_path

    def probe(self) -> list[str]:
        return probe_sensevoice(self.config)

    # -- 生命周期 ------------------------------------------------------ #
    def load(self) -> None:
        """校验文件 + 用一条 0.2 s 静音**真跑一次 exe**（确认能启动、能退出 0）。

        这一步严格说不是「加载模型」（模型在子进程里，进程退出就没了），
        而是把「exe 能不能在这个环境跑起来」提前到启动期暴露；找不到 DLL、
        路径写错、非零退出都在这里抛 :class:`AsrError`（不静默降级）。
        """
        if self._ready:
            return
        problems = self.probe()
        if problems:
            raise AsrError("; ".join(problems))
        t0 = time.monotonic()
        self._cleanup_stale()
        smoke = np.zeros(int(SAMPLE_RATE * 0.20), dtype=np.float32)
        path = self._write_tmp_wav(smoke)
        try:
            result = self._run_exe(path, duration_s=0.20,
                                   timeout_s=min(float(self.config.timeout_s), 30.0))
        finally:
            self._discard_tmp(path)
        self._check_returncode(result, duration_s=0.20)
        self.load_elapsed_s = time.monotonic() - t0
        self._ready = True
        log.info(
            "SenseVoice 已就绪: exe=%s model=%s backend=%s（load=%.2fs，每次转写起一个进程）",
            self.config.exe_path, self.config.model_path, self.config.backend,
            self.load_elapsed_s,
        )

    def warmup(self) -> float:
        """预热：跑一段 0.5 s 近静音，把进程冷启动成本留在启动期。返回耗时秒。"""
        if not self._ready:
            self.load()
        if self.warmup_elapsed_s is not None:
            return self.warmup_elapsed_s
        t0 = time.monotonic()
        probe_audio = np.full(int(SAMPLE_RATE * 0.5), 1e-4, dtype=np.float32)
        path = self._write_tmp_wav(probe_audio)
        try:
            result = self._run_exe(path, duration_s=0.5)
        finally:
            self._discard_tmp(path)
        self._check_returncode(result, duration_s=0.5)
        self.warmup_elapsed_s = time.monotonic() - t0
        log.info(
            "SenseVoice 预热完成 (warmup=%.2fs；exe 无常驻模式，之后每次调用仍有 ~0.7 s 进程加载)",
            self.warmup_elapsed_s,
        )
        return self.warmup_elapsed_s

    # -- 转写 ---------------------------------------------------------- #
    def transcribe(self, pcm: np.ndarray, *, partial: bool = False) -> AsrResult:
        """把一段 16 kHz mono PCM（float32 或 int16）转成文本。

        流程：numpy PCM → 16 kHz mono s16 WAV（``_data/asr-tmp/``）→ 子进程 →
        stdout 文本；stderr 只进 debug 日志。超时/非零退出/垃圾输出一律 :class:`AsrError`。
        """
        if not self._ready:
            raise AsrError("SenseVoice 后端未加载（先调 load()/warmup()）")
        audio = _as_float_mono(pcm)
        duration = audio.size / float(SAMPLE_RATE)

        # partial：CLI 无流式接口，默认不起进程（见模块文档「进程模型」）
        if partial and not self.config.partial_via_process:
            self.calls_partial += 1
            return AsrResult("", self.config.language, duration, 0.0, True)

        if duration < float(self.config.min_duration_s):
            self.empty_results += 1
            return AsrResult("", self.config.language, duration, 0.0, partial)
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        if peak < float(self.config.silence_peak):
            self.empty_results += 1
            return AsrResult("", self.config.language, duration, 0.0, partial)

        t0 = time.monotonic()
        path = self._write_tmp_wav(audio)
        try:
            result = self._run_exe(path, duration_s=duration)
            self._check_returncode(result, duration_s=duration)
            text = self._parse_stdout(result.stdout, duration_s=duration)
        finally:
            self._discard_tmp(path)
        elapsed = time.monotonic() - t0
        self.last_elapsed_s = elapsed
        if partial:
            self.calls_partial += 1
        else:
            self.calls += 1
        if not text:
            self.empty_results += 1
        return AsrResult(text, self.config.language, duration, elapsed, partial)

    # -- 子进程 -------------------------------------------------------- #
    def _run_exe(self, wav_path: Path, *, duration_s: float,
                 timeout_s: float | None = None) -> subprocess.CompletedProcess:
        """调 exe；stdout/stderr **分开接**（stdout = 纯文本，stderr = 进度日志）。"""
        exe = self.config.exe_path
        cmd: list[str] = [str(exe), "-m", str(self.config.model_path)]
        vad = self.config.vad_path
        if vad is not None:
            cmd += ["--vad", str(vad)]
        cmd += ["-a", str(wav_path), "--backend", str(self.config.backend).strip().lower()]
        timeout = float(timeout_s if timeout_s is not None else self.config.timeout_s)
        kwargs: dict[str, Any] = {
            "capture_output": True,
            # cwd = exe 所在目录：CUDA 包的两个 cublas DLL 与 exe 同目录（Windows 会先搜 exe 目录，
            # 但保持 cwd 一致便于将来 native server/相对资源路径复用）
            "cwd": str(exe.parent),
            "timeout": timeout,
        }
        if os.name == "nt":
            # 用户正在用这台机器：起子进程不许弹控制台窗口
            kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            completed = subprocess.run(cmd, **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise AsrError(
                f"sensevoice 转写超时（>{timeout:g}s，音频 {duration_s:.2f}s，"
                f"backend={self.config.backend}）: {exe.name}"
            ) from exc
        except OSError as exc:
            raise AsrError(
                f"sensevoice 进程起不来（{exe}）：{type(exc).__name__}: {exc}"
                f"（常见原因：exe 缺失/被杀软拦截/缺同目录 DLL——缺 cublas64_13.dll 时为 0xC0000135）"
            ) from exc
        self.processes_spawned += 1
        stderr_text = _decode_loose(completed.stderr)
        self.last_stderr_tail = _tail(stderr_text, 1000)
        if stderr_text:
            log.debug("sensevoice stderr（进度日志）: %s", _tail(stderr_text, 500))
        return completed

    def _check_returncode(self, result: Any, *, duration_s: float) -> None:
        code = int(getattr(result, "returncode", 0) or 0)
        if code == 0:
            return
        stderr_tail = _tail(_decode_loose(getattr(result, "stderr", b"")), 400)
        hint = ""
        if code in (-1073741515, 0xC0000135 - 0x100000000):        # pragma: no cover - 平台相关
            hint = "；-1073741515/0xC0000135 = 缺 DLL（cublas64_13.dll / cublasLt64_13.dll 要和 exe 同目录）"
        raise AsrError(
            f"sensevoice 退出码 {code}（音频 {duration_s:.2f}s，"
            f"backend={self.config.backend}）{hint}"
            + (f"；stderr 末尾: {stderr_tail}" if stderr_tail else "；stderr 为空")
        )

    def _parse_stdout(self, raw: bytes | str | None, *, duration_s: float) -> str:
        """把 stdout 解成文本；二进制/进度日志串台/纯标点 → 空或 :class:`AsrError`。"""
        if raw is None:
            return ""
        if isinstance(raw, str):
            text = raw
        else:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise AsrError(
                    f"sensevoice 输出不是有效 UTF-8（像是二进制/日志串台，音频 {duration_s:.2f}s）: {exc}"
                ) from exc
        if "\x00" in text or any(ord(ch) < 32 and ch not in "\t\r\n" for ch in text):
            raise AsrError(
                f"sensevoice 输出含控制字符（像是二进制/进度日志串到了 stdout，音频 {duration_s:.2f}s）"
            )
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        leaked = [line for line in lines if line.startswith("[sensevoice]")]
        if leaked:
            raise AsrError(
                f"sensevoice stdout 里出现进度日志（stdout/stderr 接反了或版 exe 行为变了）: "
                f"{leaked[0][:120]!r}"
            )
        # VAD 多段 → 每段一行；中文直接拼接（英文句间本来有空格，靠 _clean_text 收尾）
        return _clean_text("".join(lines))

    # -- 临时文件 ------------------------------------------------------ #
    def _tmph_dir(self) -> Path:
        return resolve(self.config.tmp_dir)

    def _write_tmp_wav(self, audio: np.ndarray) -> Path:
        path = self._tmph_dir() / f"sv-{uuid.uuid4().hex[:12]}.wav"
        return write_wav_16k_mono_s16(audio, path, sample_rate=SAMPLE_RATE)

    def _discard_tmp(self, path: Path) -> None:
        if self.config.keep_tmp:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:                                     # pragma: no cover - 磁盘异常
            log.debug("删除临时 wav 失败: %s", path, exc_info=True)

    def _cleanup_stale(self, max_age_s: float = 600.0) -> int:
        """清掉 ``_data/asr-tmp/sv-*.wav`` 里 10 分钟前的残留（进程被杀等异常退出会留）。"""
        tmp_dir = self._tmph_dir()
        if not tmp_dir.is_dir():
            return 0
        removed = 0
        now = time.time()
        try:
            paths = list(tmp_dir.glob("sv-*.wav"))
        except OSError:                                     # pragma: no cover
            return 0
        for path in paths:
            try:
                if now - path.stat().st_mtime > max_age_s:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:                                 # pragma: no cover
                continue
        if removed:
            log.info("清理 SenseVoice 临时 WAV 残留: %d 个（>%.0fs）", removed, max_age_s)
        return removed

    # -- 自证读数 ------------------------------------------------------ #
    def stats(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "backend_kind": "sensevoice",
            "ready": self.ready,
            "model_dir": str(self.config.model_dir_path),
            "exe": str(self.config.exe_path),
            "model": str(self.config.model_path),
            "vad": (str(self.config.vad_path) if self.config.vad_path is not None else None),
            "process_backend": self.config.backend,
            "language": self.config.language,
            "load_s": self.load_elapsed_s,
            "warmup_s": self.warmup_elapsed_s,
            "last_elapsed_s": self.last_elapsed_s,
            "calls": self.calls,
            "calls_partial": self.calls_partial,
            "empty_results": self.empty_results,
            "processes": self.processes_spawned,
            "partial_via_process": self.config.partial_via_process,
            "last_stderr_tail": self.last_stderr_tail,
        }


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _decode_loose(raw: Any) -> str:
    """解 exe 的 stderr（只进日志/错误信息，坏字节替换掉即可，不能因此失败）。"""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return str(raw)


def _tail(text: str, limit: int = 500) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else "…" + text[-limit:]
