"""S3a「听」的单元测试（不依赖 pytest；也可被 pytest 收集）。

覆盖点（对应任务卡与 directive 的硬约束）::

    capture.py     环形缓冲 wrap/最近 N 点、回调路径「只 copy+入队」、暂停丢块、队列满丢最旧
    vad.py         切段状态机：min_speech 250 / min_silence 600 / pad 200 / max 20 s / flush
    kws.py         唤醒词→拼音 token 编码（对真实 tokens.txt 校验）、权重探针
    asr.py         语言固定 zh、StubAsr 行为、模型文件探针、文本清洗
    asr_sensevoice D-051 新后端：stdout/stderr 分离、16k mono s16 WAV、非零退出/超时/垃圾输出→AsrError、
                   partial 不起进程、探针缺文件清单、重采样/量化
    service_listen 状态机：唤醒窗→VAD→FinalTranscript；暂停期间 0 事件；热键压过常听；
                   暂停中按热键能录（from_hotkey=True）；实现冻结的 AsrBackend Protocol；
                   D-051 工厂：asr.backend 选后端、backend_fallback 回退（不回落 stub）

跑法（必须用项目 venv）::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_voice_asr_s3a.py

**不加载真模型**：ASR 用可控桩（StubAsr）或 fake subprocess，KWS/VAD 用假后端，所以 1 秒内跑完；
真权重的端到端由 ``host/voice/selfcheck_s3a.py`` 负责（那份贴原样日志），
SenseVoice 真机对比见 ``docs/progress-S3a.md``（D-051 一节）。
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
import time
import uuid
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.events import (  # noqa: E402
    FinalTranscript,
    PartialTranscript,
    SpeechEnd,
    SpeechStart,
    WakeEvent,
)
from host.voice.asr import (  # noqa: E402
    AsrConfig,
    AsrError,
    FasterWhisperAsr,
    StubAsr,
    _clean_text,
    probe_whisper_model,
)
from host.voice import asr_sensevoice as sv_mod  # noqa: E402
from host.voice.asr_sensevoice import (  # noqa: E402
    SenseVoiceAsr,
    SenseVoiceConfig,
    probe_sensevoice,
    resample_linear,
    write_wav_16k_mono_s16,
)
from host.voice.capture import (  # noqa: E402
    BLOCK_SIZE,
    SAMPLE_RATE,
    AudioCapture,
    RingBuffer,
    WavFileSource,
    read_wav_16k,
)
from host.voice.kws import (  # noqa: E402
    KwsConfig,
    _encode_wake_words,
    _read_tokens,
    find_kws_files,
    probe_kws_model,
)
from host.voice.service import AsrBackend  # noqa: E402
from host.voice import service_listen as service_listen_mod  # noqa: E402
from host.voice.service_listen import (  # noqa: E402
    ListenConfig,
    ListenService,
    build_asr_backend,
    make_service_from_config,
    prepare_asr_backend,
    probe_asr_backend,
)
from host.voice.vad import (  # noqa: E402
    SileroVad,
    VadConfig,
    VadSegmenter,
    probe_silero_model,
)

RESOURCES = APP_ROOT / "resources" / "asr"
WHISPER_DIR = RESOURCES / "faster-whisper-small"
KWS_DIR = RESOURCES / "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
SILERO = RESOURCES / "silero-vad" / "onnx" / "model.onnx"
SENSEVOICE_DIR = RESOURCES / "funasr-llamacpp"
AUDIO_REF = APP_ROOT / "resources" / "audio_reference"


def _is_file(path: Path) -> bool:
    """权重的「在/不在」探测：**权限不可读也当不在**（只跳相关用例，不炸整个文件）。

    本机这份 checkout 上 KWS 权重目录曾被权限（0700 类 ACL）挡住（`PermissionError
    [WinError 5]`，与本轮改动无关）；测试文件在 import 期探测权重，必须容错，
    否则一条环境权限问题会让整套 18 条用例在收集阶段就崩掉。
    """
    try:
        return path.is_file()
    except OSError:
        return False


#: 权重不在（例如别人 checkout 没下载）时，只跳过「权重相关」用例，不整体失败
HAVE_WHISPER = _is_file(WHISPER_DIR / "model.bin")
HAVE_KWS = _is_file(KWS_DIR / "tokens.txt")
HAVE_SILERO = _is_file(SILERO)
HAVE_SENSEVOICE = (_is_file(SENSEVOICE_DIR / "llama-funasr-sensevoice.exe")
                   and _is_file(SENSEVOICE_DIR / "sensevoice-small-q8.gguf"))


# --------------------------------------------------------------------------- #
# 假后端：把「音频 → 事件」里最难等的两级换掉，状态机保持真身
# --------------------------------------------------------------------------- #
class PushSource:
    """测试用采集源：测试线程直接 push 块（不打开任何设备）。"""

    name = "test-push"

    def __init__(self, on_block) -> None:            # noqa: ANN001
        self.on_block = on_block
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def push(self, blocks: int, *, value: float = 0.1) -> None:
        block = np.full(BLOCK_SIZE, value, dtype=np.float32)
        for _ in range(int(blocks)):
            self.on_block(block.copy())


class FakeKws:
    """第 ``hit_at`` 次调用返回一次唤醒命中，之后不命中。"""

    ready = True

    def __init__(self, hit_at: int = 1, keyword: str = "小真白") -> None:
        self.hit_at = int(hit_at)
        self.keyword = keyword
        self.calls = 0
        self.resets = 0

    def load(self) -> None:
        self.ready = True

    def reset(self) -> None:
        self.resets += 1

    def process(self, block: np.ndarray) -> list[tuple[str, float]]:
        self.calls += 1
        if self.calls == self.hit_at:
            return [(self.keyword, 0.0)]
        return []

    def stats(self) -> dict:
        return {"ready": True, "calls": self.calls, "hits": 1 if self.calls >= self.hit_at else 0}


class FakeVad:
    """按给定概率序列逐块返回（模拟 silero-vad 的概率输出）。"""

    def __init__(self, probs: list[float]) -> None:
        self.probs = list(probs)
        self.i = 0

    def process(self, block: np.ndarray) -> list[float]:
        if self.i < len(self.probs):
            prob = self.probs[self.i]
        else:
            prob = 0.0
        self.i += 1
        return [prob]


def _speech_probs(*, lead_silent: int = 12, speech: int = 12, tail_silent: int = 22) -> list[float]:
    """够触发「开口 + 说完」的假概率序列（32 ms/块）。"""
    return [0.0] * lead_silent + [0.95] * speech + [0.0] * tail_silent


def _make_service(*, probs: list[float] | None = None, kws: FakeKws | None = None,
                  asr: StubAsr | None = None, **cfg_kwargs) -> tuple[ListenService, PushSource]:
    capture = AudioCapture()
    source = PushSource(capture._on_block)          # noqa: SLF001 - 测试要直接推块
    capture._source = source                        # noqa: SLF001
    cfg = ListenConfig(
        capture=capture,
        kws_backend=kws or FakeKws(hit_at=1),
        vad_backend=FakeVad(probs or _speech_probs()),
        asr_backend=asr or StubAsr(texts=["今天想听你唱歌。"], delay_s=0.01),
        partials_enabled=False,
        **cfg_kwargs,
    )
    return ListenService(cfg), source


def _collect(service: ListenService) -> list[object]:
    events: list[object] = []
    service.subscribe(events.append)
    return events


async def _wait_until(predicate, timeout: float = 5.0) -> bool:  # noqa: ANN001
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return False


# --------------------------------------------------------------------------- #
# capture.py
# --------------------------------------------------------------------------- #
def test_ring_buffer_wraps_and_keeps_last_n() -> None:
    ring = RingBuffer(capacity_samples=8)
    ring.write(np.arange(5, dtype=np.float32))
    assert ring.last(8).tolist() == [0, 1, 2, 3, 4]
    ring.write(np.arange(5, 10, dtype=np.float32))          # 溢出：只剩最近 8 个
    assert ring.filled == 8
    assert ring.last(8).tolist() == [2, 3, 4, 5, 6, 7, 8, 9]
    assert ring.last(3).tolist() == [7, 8, 9]
    ring.write(np.arange(100, 110, dtype=np.float32))        # 一块比容量还大
    assert ring.last(8).tolist() == [102, 103, 104, 105, 106, 107, 108, 109]
    ring.clear()
    assert ring.filled == 0 and ring.last(8).size == 0


def test_capture_paused_drops_blocks_at_source() -> None:
    capture = AudioCapture()
    source = PushSource(capture._on_block)          # noqa: SLF001
    capture._source = source                        # noqa: SLF001
    capture.open()
    try:
        source.push(3)
        blocks = capture.drain()
        assert len(blocks) == 3 and capture.blocks_captured == 3
        assert capture.set_paused(True, reason="test") is True
        assert capture.set_paused(True) is False              # 幂等
        source.push(4)
        assert capture.blocks_dropped_paused == 4
        assert capture.drain() == []
        capture.set_paused(False)
        source.push(1)
        assert len(capture.drain()) == 1
    finally:
        capture.close()


def test_capture_queue_full_drops_oldest_not_block() -> None:
    capture = AudioCapture(max_queue_blocks=2)
    source = PushSource(capture._on_block)          # noqa: SLF001
    capture._source = source                        # noqa: SLF001
    capture.open()
    try:
        source.push(5)                                        # 不 drain → 队列满，丢最旧
        assert capture.blocks_dropped_full == 3
        assert capture.stats()["queue_len"] == 2
        assert len(capture.drain()) == 2
    finally:
        capture.close()


def test_read_wav_16k_handles_reference_mp3() -> None:
    mp3s = sorted(AUDIO_REF.glob("*.mp3"))
    if not mp3s:
        print("      (skip: resources/audio_reference 下没有 mp3)")
        return
    samples = read_wav_16k(mp3s[0])
    assert samples.dtype == np.float32 and samples.ndim == 1
    assert samples.size / SAMPLE_RATE > 1.0                  # 至少 1 秒
    assert float(np.abs(samples).max()) > 0.01               # 不是静音


# --------------------------------------------------------------------------- #
# vad.py
# --------------------------------------------------------------------------- #
def test_vad_segmenter_start_pad_and_end() -> None:
    seg = VadSegmenter(VadConfig())
    events = []
    for prob in _speech_probs(lead_silent=5, speech=10, tail_silent=25):
        events.extend(seg.feed(np.zeros(BLOCK_SIZE, dtype=np.float32), prob))
    starts = [e for e in events if e.kind == "start"]
    ends = [e for e in events if e.kind == "end"]
    assert len(starts) == 1 and len(ends) == 1
    end = ends[0]
    # 250 ms min_speech（8 块）+ 200 ms pad（7 块）；尾部只留 ~96 ms
    expected_min = (VadConfig().min_speech_blocks + VadConfig().pad_blocks) * BLOCK_SIZE
    assert end.pcm.size >= expected_min
    assert 0.2 < end.duration_s < 1.5
    assert not seg.speaking


def test_vad_short_noise_does_not_trigger() -> None:
    seg = VadSegmenter(VadConfig())
    events = []
    for prob in [0.0] * 5 + [0.9] * 5 + [0.0] * 30:        # 5 块 = 160 ms < 250 ms
        events.extend(seg.feed(np.zeros(BLOCK_SIZE, np.float32), prob))
    assert events == []


def test_vad_max_utterance_forces_end() -> None:
    cfg = VadConfig(max_utterance_s=0.5)                     # 0.5 s = ~16 块
    seg = VadSegmenter(cfg)
    events = []
    for prob in [0.0] * 2 + [0.95] * 40:                     # 一直说，不给静音
        events.extend(seg.feed(np.zeros(BLOCK_SIZE, np.float32), prob))
        if any(e.kind == "end" for e in events):
            break
    ends = [e for e in events if e.kind == "end"]
    assert ends, "max_utterance 没有强制切段"
    assert ends[0].duration_s >= 0.5
    assert seg.forced >= 1


def test_vad_flush_and_reset() -> None:
    seg = VadSegmenter(VadConfig())
    for prob in [0.0] * 2 + [0.95] * 10:
        seg.feed(np.zeros(BLOCK_SIZE, np.float32), prob)
    assert seg.speaking
    flushed = seg.flush(reason="hotkey")
    assert len(flushed) == 1 and flushed[0].kind == "end"
    assert not seg.speaking
    assert seg.flush() == []
    for prob in [0.0] * 2 + [0.95] * 10:
        seg.feed(np.zeros(BLOCK_SIZE, np.float32), prob)
    seg.reset()
    assert not seg.speaking and seg.utterance_duration_s == 0.0


# --------------------------------------------------------------------------- #
# kws.py
# --------------------------------------------------------------------------- #
def test_kws_keyword_encoding_matches_real_vocab() -> None:
    if not HAVE_KWS:
        print("      (skip: KWS 权重不在)")
        return
    files = find_kws_files(KWS_DIR)
    tokens = _read_tokens(files["tokens"])
    encoded = _encode_wake_words(KwsConfig(), tokens)
    names = [word for word, _piece in encoded]
    assert names == ["小真白", "真白"]
    for _word, piece in encoded:
        assert piece, "唤醒词编码为空"
        assert all(tok in tokens for tok in piece), f"{piece} 有 token 不在词表"
    assert probe_kws_model(KwsConfig(model_dir=str(KWS_DIR))) == []


# --------------------------------------------------------------------------- #
# asr.py
# --------------------------------------------------------------------------- #
def test_asr_language_is_fixed_and_stub_contract() -> None:
    cfg = AsrConfig(language="zh")
    assert cfg.language == "zh" and cfg.language != "auto"
    asr = StubAsr(texts=["你好。"], language="zh")
    assert asr.ready is False
    asr.load()
    assert asr.ready is True
    result = asr.transcribe(np.zeros(SAMPLE_RATE, np.float32))
    assert result.text == "你好。" and result.lang == "zh"
    # 桩也必须走「语言固定」这一条：出来永远是配置语言
    assert StubAsr(language="ja").transcribe(np.zeros(SAMPLE_RATE, np.float32)).lang == "ja"


def test_clean_text_drops_punctuation_only_and_strips() -> None:
    assert _clean_text("  你好，世界。 ") == "你好，世界。"
    assert _clean_text("。。。") == ""
    assert _clean_text("") == ""


def test_whisper_weight_probe() -> None:
    if not HAVE_WHISPER:
        print("      (skip: faster-whisper 权重不在)")
        return
    assert probe_whisper_model(WHISPER_DIR) == []
    problems = probe_whisper_model(RESOURCES / "__missing__")
    assert problems and "缺失" in problems[0]
    asr = FasterWhisperAsr(AsrConfig(model_dir=str(WHISPER_DIR)))
    assert asr.ready is False and asr.probe() == []
    assert SILERO.exists(), "silero 权重应存在"
    assert probe_silero_model(SILERO) == []


# --------------------------------------------------------------------------- #
# asr_sensevoice.py（D-051：SenseVoiceSmall / llama.cpp GGUF；还全程 fake subprocess）
# --------------------------------------------------------------------------- #
#: 与生产共用同一个仓库内临时目录（DSH 沙箱下系统 %TEMP% 不可写，见 test_ui_s6.py）
_SV_TMP = APP_ROOT / "_data" / "asr-tmp"


class _FakeCompleted:
    """替身 ``subprocess.CompletedProcess``（stdout/stderr 分开，模拟真 exe 行为）。"""

    def __init__(self, args: list[str], *, returncode: int = 0,
                 stdout: bytes | str = b"", stderr: bytes | str = b"") -> None:
        self.args = args
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _FakeRunner:
    """fake ``subprocess.run``：记录每次 cmd/kwargs，按设定返回或抛异常。"""

    def __init__(self, *, stdout: bytes | str = b"", stderr: bytes | str = b"",
                 returncode: int = 0, exc: BaseException | None = None,
                 on_call=None) -> None:            # noqa: ANN001
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.exc = exc
        self.on_call = on_call
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, cmd, **kwargs):               # noqa: ANN001
        self.calls.append((list(cmd), dict(kwargs)))
        if self.on_call is not None:
            self.on_call(cmd, kwargs)
        if self.exc is not None:
            raise self.exc
        return _FakeCompleted(list(cmd), returncode=self.returncode,
                              stdout=self.stdout, stderr=self.stderr)


def _sv_fake_model_dir(tag: str) -> Path:
    """造一个「文件齐全」的假运行时目录（占位字节，永远不会被执行）。"""
    base = _SV_TMP / f"unit-model-{tag}-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    (base / "llama-funasr-sensevoice.exe").write_bytes(
        b"MZ" + b"\x00" * (sv_mod.MIN_EXE_BYTES + 1024))
    (base / "sensevoice-small-q8.gguf").write_bytes(
        b"GG" + b"\x00" * (sv_mod.MIN_MODEL_BYTES + 1024))
    (base / "fsmn-vad.gguf").write_bytes(
        b"VV" + b"\x00" * (sv_mod.MIN_VAD_BYTES + 1024))
    return base


def _rmtree(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except OSError:
        pass


def _sv_asr(fake: _FakeRunner, tag: str = "t", **cfg_kwargs) -> SenseVoiceAsr:
    """建后端并在 fake subprocess 下完成 load()+warmup()（不碰真 exe）。"""
    asr = SenseVoiceAsr(SenseVoiceConfig(**cfg_kwargs))
    with patch.object(sv_mod.subprocess, "run", fake):
        asr.load()
        asr.warmup()
    return asr


def test_sensevoice_transcribe_stdout_only_and_wav_format() -> None:
    """fake subprocess 返回文本 → 输出正确；stdout/stderr 分离；临时 WAV = 16k mono s16。"""
    base = _sv_fake_model_dir("fmt")
    captured: dict = {}

    def _inspect(cmd, _kwargs) -> None:              # noqa: ANN001
        wav_path = Path(cmd[cmd.index("-a") + 1])
        captured["wav"] = wav_path
        try:
            with wave.open(str(wav_path), "rb") as handle:
                captured["header"] = (handle.getnchannels(), handle.getsampwidth(),
                                      handle.getframerate(), handle.getnframes())
        except OSError as exc:                        # pragma: no cover - 断言里会报
            captured["error"] = exc

    fake = _FakeRunner(
        stdout="真白，晚上好。\n".encode("utf-8"),
        stderr=b"[sensevoice] model ready: 919 tensors\n[sensevoice] done 0.79s\n",
        on_call=_inspect,
    )
    try:
        asr = _sv_asr(fake, tag="fmt", model_dir=str(base))
        assert asr.ready and asr.load_elapsed_s is not None
        assert asr.warmup_elapsed_s is not None

        pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)      # 1 s，非静音
        with patch.object(sv_mod.subprocess, "run", fake):
            result = asr.transcribe(pcm)
        assert result.text == "真白，晚上好。", result.text
        assert "sensevoice" not in result.text and "919" not in result.text
        assert result.lang == "zh"                              # 语言固定
        assert abs(result.duration_s - 1.0) < 1e-6
        assert result.elapsed_s >= 0.0 and result.partial is False

        # 临时 WAV 参数：16 kHz / mono / s16 / 满 1 s
        assert "error" not in captured, captured.get("error")
        assert captured["header"] == (1, 2, SAMPLE_RATE, SAMPLE_RATE), captured["header"]
        # 临时文件自清理
        assert not captured["wav"].exists(), f"临时 wav 应删掉: {captured['wav']}"

        # 命令参数：exe / -m / --vad / -a / --backend cpu；stdout+stderr 分开接
        cmd, kwargs = fake.calls[-1]
        assert cmd[0] == str(base / "llama-funasr-sensevoice.exe")
        assert cmd[cmd.index("-m") + 1] == str(base / "sensevoice-small-q8.gguf")
        assert cmd[cmd.index("--vad") + 1] == str(base / "fsmn-vad.gguf")
        assert cmd[cmd.index("-a") + 1].endswith(".wav")
        assert cmd[cmd.index("--backend") + 1] == "cpu"
        assert kwargs["capture_output"] is True
        assert kwargs["timeout"] == 60.0
        assert kwargs["cwd"] == str(base)                       # cwd = exe 目录（DLL 同目录）
        # load + warmup + transcribe = 3 次进程
        assert asr.stats()["processes"] == 3, asr.stats()
    finally:
        _rmtree(base)


def test_sensevoice_multiline_join_and_int16_pcm() -> None:
    """VAD 多段（多行）拼接；int16 PCM 按满幅归一化后写 WAV（不丢增益）。"""
    base = _sv_fake_model_dir("multi")
    frames: dict = {}

    def _inspect(cmd, _kwargs) -> None:              # noqa: ANN001
        with wave.open(cmd[cmd.index("-a") + 1], "rb") as handle:
            raw = handle.readframes(handle.getnframes())
        frames["samples"] = np.frombuffer(raw, dtype="<i2")

    fake = _FakeRunner(stdout="第一句。\n第二句。\n".encode("utf-8"), on_call=_inspect)
    try:
        asr = _sv_asr(fake, tag="multi", model_dir=str(base))
        pcm16 = np.full(SAMPLE_RATE // 2, 3000, dtype=np.int16)   # 0.5 s int16
        with patch.object(sv_mod.subprocess, "run", fake):
            result = asr.transcribe(pcm16)
        assert result.text == "第一句。第二句。", result.text
        # int16 3000 / 32768 ≈ 0.0916 → 写回 s16 ≈ 3000（±1 量化误差）
        assert abs(int(frames["samples"].max()) - 3000) <= 1, frames["samples"].max()
        assert abs(int(frames["samples"].min()) - 3000) <= 1
        assert frames["samples"].size == SAMPLE_RATE // 2
    finally:
        _rmtree(base)


def test_sensevoice_nonzero_exit_raises() -> None:
    base = _sv_fake_model_dir("err")
    try:
        asr = _sv_asr(_FakeRunner(), tag="err", model_dir=str(base))
        bad = _FakeRunner(returncode=3, stderr=b"error: failed to load model\n")
        pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
        with patch.object(sv_mod.subprocess, "run", bad):
            try:
                asr.transcribe(pcm)
                assert False, "非零退出必须抛 AsrError（不许静默降级）"
            except AsrError as exc:
                message = str(exc)
                assert "退出码 3" in message, message
                assert "failed to load model" in message, message
    finally:
        _rmtree(base)


def test_sensevoice_timeout_raises() -> None:
    base = _sv_fake_model_dir("timeout")
    try:
        asr = _sv_asr(_FakeRunner(), tag="timeout", model_dir=str(base))
        timed_out = _FakeRunner(
            exc=subprocess.TimeoutExpired(["llama-funasr-sensevoice.exe"], 60.0))
        pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
        with patch.object(sv_mod.subprocess, "run", timed_out):
            try:
                asr.transcribe(pcm)
                assert False, "超时必须抛 AsrError"
            except AsrError as exc:
                assert "超时" in str(exc), str(exc)
    finally:
        _rmtree(base)


def test_sensevoice_garbage_output_raises() -> None:
    """二进制输出 / 进度日志串到 stdout → AsrError（信息可读），不当成文本。"""
    base = _sv_fake_model_dir("junk")
    pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
    try:
        asr = _sv_asr(_FakeRunner(), tag="junk", model_dir=str(base))
        for payload, expected in (
            (b"\x00\x01\x02\xff\xfe garbage", "UTF-8"),            # 非法 UTF-8
            ("[sensevoice] model ready: 919 tensors\n".encode("utf-8"), "进度日志"),
        ):
            fake = _FakeRunner(stdout=payload)
            with patch.object(sv_mod.subprocess, "run", fake):
                try:
                    asr.transcribe(pcm)
                    assert False, f"垃圾输出必须抛 AsrError: {payload!r}"
                except AsrError as exc:
                    assert expected in str(exc), (expected, str(exc))
    finally:
        _rmtree(base)


def test_sensevoice_partial_default_does_not_spawn_process() -> None:
    """默认 partial 不起进程（CLI 无流式；每 2 s 起进程会把 final 出字拖慢）。"""
    base = _sv_fake_model_dir("partial")
    try:
        asr = _sv_asr(_FakeRunner(), tag="partial", model_dir=str(base))
        counting = _FakeRunner(stdout="半句".encode("utf-8"))
        pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
        with patch.object(sv_mod.subprocess, "run", counting):
            result = asr.transcribe(pcm, partial=True)
        assert result.text == "" and result.partial is True
        assert counting.calls == [], "默认 partial 不许起进程"
        assert asr.calls_partial == 1 and asr.calls == 0
    finally:
        _rmtree(base)


def test_sensevoice_partial_via_process_when_enabled() -> None:
    """``partial_via_process=True``（自证/做对比时可开）：partial 也走真进程。"""
    base = _sv_fake_model_dir("partial2")
    try:
        asr = _sv_asr(_FakeRunner(), tag="partial2", model_dir=str(base),
                      partial_via_process=True)
        fake = _FakeRunner(stdout="半句话".encode("utf-8"))
        pcm = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
        with patch.object(sv_mod.subprocess, "run", fake):
            result = asr.transcribe(pcm, partial=True)
        assert result.text == "半句话" and result.partial is True
        assert len(fake.calls) == 1
        assert asr.calls_partial == 1
    finally:
        _rmtree(base)


def test_sensevoice_silence_and_short_audio_guards() -> None:
    """静音/过短：不送 exe（省 0.7 s 进程），返回空结果。"""
    base = _sv_fake_model_dir("quiet")
    try:
        asr = _sv_asr(_FakeRunner(), tag="quiet", model_dir=str(base))
        counting = _FakeRunner(stdout=b"x")
        with patch.object(sv_mod.subprocess, "run", counting):
            silent = asr.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
            short = asr.transcribe(np.full(int(SAMPLE_RATE * 0.1), 0.2, dtype=np.float32))
        assert silent.text == "" and short.text == ""
        assert counting.calls == [], "静音/过短不许起进程"
        assert asr.empty_results == 2
    finally:
        _rmtree(base)


def test_sensevoice_write_wav_resample_and_clip() -> None:
    """PCM→WAV 工具：任意采样率线性重采样到 16 k；float 超界 clip 到 int16 范围。"""
    out = _SV_TMP / f"unit-wav-{uuid.uuid4().hex[:8]}.wav"
    try:
        write_wav_16k_mono_s16(np.linspace(-1.0, 1.0, 8000, dtype=np.float32),
                               out, sample_rate=8000)
        with wave.open(str(out), "rb") as handle:
            assert (handle.getnchannels(), handle.getsampwidth(),
                    handle.getframerate()) == (1, 2, SAMPLE_RATE)
            assert handle.getnframes() == 16000, handle.getnframes()

        write_wav_16k_mono_s16(np.array([2.0, -2.0, 0.0], dtype=np.float32), out)
        with wave.open(str(out), "rb") as handle:
            samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
        assert samples.tolist() == [32767, -32767, 0], samples.tolist()

        assert resample_linear(np.zeros(8000, dtype=np.float32), 8000).size == 16000
        assert resample_linear(np.zeros(16000, dtype=np.float32), 16000).size == 16000
    finally:
        out.unlink(missing_ok=True)


def test_sensevoice_probe_missing_and_not_ready() -> None:
    """probe() 报缺失清单（可读路径）；文件不完整也报「未就绪」；load() 必须抛。"""
    missing = probe_sensevoice(SenseVoiceConfig(model_dir=str(RESOURCES / "__missing_sv__")))
    assert missing, "缺失运行时必须报问题"
    assert any("可执行文件缺失" in item for item in missing), missing
    assert any("模型缺失" in item for item in missing), missing
    assert any("__missing_sv__" in item for item in missing), missing   # 可读路径

    base = _SV_TMP / f"unit-bad-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    (base / "llama-funasr-sensevoice.exe").write_bytes(b"MZ")
    try:
        problems = probe_sensevoice(SenseVoiceConfig(model_dir=str(base)))
        assert any("未就绪" in item for item in problems), problems
        assert any("模型缺失" in item for item in problems), problems
        with patch.object(sv_mod.subprocess, "run", _FakeRunner()):
            try:
                SenseVoiceAsr(SenseVoiceConfig(model_dir=str(base))).load()
                assert False, "运行时缺失时 load() 必须抛 AsrError"
            except AsrError as exc:
                assert "sensevoice" in str(exc), str(exc)
        # 非法 backend 也要在探针里报出来
        bad_backend = probe_sensevoice(SenseVoiceConfig(model_dir=str(base), backend="gpu"))
        assert any("backend 非法" in item for item in bad_backend), bad_backend
    finally:
        _rmtree(base)


def test_sensevoice_probe_archived_runtime() -> None:
    """归档目录（resources/asr/funasr-llamacpp）与默认配置对齐 → probe 为空。"""
    if not HAVE_SENSEVOICE:
        print("      (skip: SenseVoice 运行时不在 resources/asr/funasr-llamacpp)")
        return
    assert probe_sensevoice(SenseVoiceConfig()) == []
    asr = SenseVoiceAsr(SenseVoiceConfig())
    assert asr.ready is False and asr.probe() == []
    stats = asr.stats()
    assert stats["backend_kind"] == "sensevoice" and stats["ready"] is False
    assert stats["process_backend"] == "cpu"


# --------------------------------------------------------------------------- #
# service_listen.py 工厂（D-051：asr.backend 选后端 + backend_fallback 回退）
# --------------------------------------------------------------------------- #
class _FakeFasterWhisperAsr:
    """替身 faster-whisper 后端（回退测试用：不加载 461 MB 真权重）。"""

    name = "local-faster-whisper"

    def __init__(self, config) -> None:              # noqa: ANN001
        self.config = config
        self.ready = False
        self.loads = 0
        self.warmups = 0

    def load(self) -> None:
        self.loads += 1
        self.ready = True

    def warmup(self) -> float:
        self.warmups += 1
        return 0.01

    def stats(self) -> dict:
        return {"backend": self.name, "ready": self.ready}


class _CaptureWarnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_factory_selects_backend_by_config() -> None:
    """asr.backend：sensevoice → SenseVoiceAsr；默认 → FasterWhisperAsr；显式 stub → StubAsr。"""
    sv_backend = build_asr_backend(ListenConfig(
        asr_backend_kind="sensevoice",
        sensevoice_dir=str(SENSEVOICE_DIR),
    ))
    assert isinstance(sv_backend, SenseVoiceAsr)
    assert sv_backend.name == "local-sensevoice-gguf"
    assert sv_backend.config.language == "zh"

    default_backend = build_asr_backend(ListenConfig())
    assert isinstance(default_backend, FasterWhisperAsr)
    assert default_backend.ready is False                    # 只构造，不加载

    assert isinstance(build_asr_backend(ListenConfig(use_stub_asr=True)), StubAsr)
    # 别名归一化（配置里写成下划线/大写也不炸）
    assert isinstance(build_asr_backend(ListenConfig(asr_backend_kind="SENSEVOICE")),
                      SenseVoiceAsr)


def test_factory_unknown_backend_raises() -> None:
    try:
        build_asr_backend(ListenConfig(asr_backend_kind="nonsense"))
        assert False, "未知后端必须抛 AsrError（不许默认成 stub/whisper）"
    except AsrError as exc:
        assert "asr.backend" in str(exc) and "nonsense" in str(exc), str(exc)


def test_factory_fallback_sensevoice_to_faster_whisper() -> None:
    """sensevoice 加载失败（运行时缺失）+ fallback=faster-whisper → 回退并打 warning（不是 stub）。"""
    cfg = ListenConfig(
        asr_backend_kind="sensevoice",
        sensevoice_dir=str(RESOURCES / "__missing_sv__"),
        asr_backend_fallback="faster-whisper",
    )
    capture = _CaptureWarnings()
    logger = logging.getLogger("voice.listen")
    logger.addHandler(capture)
    try:
        with patch.object(service_listen_mod, "FasterWhisperAsr", _FakeFasterWhisperAsr):
            backend = prepare_asr_backend(cfg)
    finally:
        logger.removeHandler(capture)
    assert isinstance(backend, _FakeFasterWhisperAsr), type(backend)
    assert not isinstance(backend, StubAsr)
    assert backend.loads == 1 and backend.warmups == 1
    assert any("回退" in message and "faster-whisper" in message for message in capture.messages), \
        capture.messages
    # 回退后服务名跟着真实后端走（D-051：name 反映后端）
    service = ListenService(ListenConfig(asr_backend_kind="faster-whisper"))
    assert service.name == "local-faster-whisper"


def test_factory_refuses_stub_fallback() -> None:
    """backend_fallback=stub 明令禁止；回退为空则原样抛出 sensevoice 的加载错误。"""
    base_kwargs = dict(
        asr_backend_kind="sensevoice",
        sensevoice_dir=str(RESOURCES / "__missing_sv__"),
    )
    try:
        prepare_asr_backend(ListenConfig(**base_kwargs, asr_backend_fallback="stub"))
        assert False, "禁止回退成 stub"
    except AsrError as exc:
        assert "stub" in str(exc) and "禁止静默降级" in str(exc), str(exc)

    try:
        prepare_asr_backend(ListenConfig(**base_kwargs, asr_backend_fallback=""))
        assert False, "没有 fallback 时必须把原始错误抛出来"
    except AsrError as exc:
        assert "可执行文件缺失" in str(exc), str(exc)

    # fallback 名字非法 → 配置错误（不静默）
    try:
        prepare_asr_backend(ListenConfig(**base_kwargs, asr_backend_fallback="nope"))
        assert False, "非法 backend_fallback 必须报错"
    except AsrError as exc:
        assert "asr.backend_fallback" in str(exc), str(exc)


def test_probe_asr_backend_follows_config() -> None:
    """selfcheck 的权重探针跟着 asr.backend 走（sensevoice 报运行时问题，stub 不报）。"""
    sv_problems = probe_asr_backend(ListenConfig(
        asr_backend_kind="sensevoice",
        sensevoice_dir=str(RESOURCES / "__missing_sv__"),
    ))
    assert sv_problems and any("sensevoice" in item for item in sv_problems), sv_problems
    assert probe_asr_backend(ListenConfig(asr_backend_kind="stub")) == []
    if HAVE_WHISPER:
        assert probe_asr_backend(ListenConfig()) == []
    illegal = probe_asr_backend(ListenConfig(asr_backend_kind="nonsense"))
    assert illegal and "asr.backend" in illegal[0], illegal


def test_make_service_from_config_maps_backend_keys() -> None:
    """S6 入口 make_service_from_config：asr.* 的 D-051 键要映射到 ListenConfig。"""
    service = make_service_from_config({
        "backend": "sensevoice",
        "backend_fallback": "faster-whisper",
        "sensevoice_dir": "resources/asr/funasr-llamacpp",
        "sensevoice_backend": "cpu",
        "sensevoice_timeout_s": 42,
        "language": "zh",
    })
    assert service.config.asr_backend_kind == "sensevoice"
    assert service.config.asr_backend_fallback == "faster-whisper"
    assert service.config.sensevoice_dir == "resources/asr/funasr-llamacpp"
    assert service.config.sensevoice_backend == "cpu"
    assert service.config.sensevoice_timeout_s == 42
    sv_config = service.config.sensevoice_config()
    assert isinstance(sv_config, SenseVoiceConfig)
    assert sv_config.language == "zh"                        # 语言固定
    # 默认保持 faster-whisper（验收前不许悄悄切默认；切换是首脑的决定）
    assert make_service_from_config({}).config.asr_backend_kind == "faster-whisper"


# --------------------------------------------------------------------------- #
# service_listen.py：状态机（假 KWS/VAD + 桩 ASR，全部真线程/真 asyncio）
# --------------------------------------------------------------------------- #
def test_service_implements_protocol() -> None:
    service, _source = _make_service()
    assert isinstance(service, AsrBackend)
    assert service.name


def test_service_name_reflects_loaded_backend() -> None:
    """D-051：服务名反映真实 ASR 后端（本用例是桩 → stub-asr；默认未加载时用兜底名）。"""

    async def run() -> None:
        service, _source = _make_service()
        assert service.name == ListenService._DEFAULT_NAME
        await service.start()
        try:
            assert service.name == "stub-asr"
        finally:
            await service.stop()

    asyncio.run(run())


def test_service_wake_to_final_pipeline() -> None:
    async def run() -> None:
        service, source = _make_service()
        events = _collect(service)
        await service.start()
        try:
            source.push(3)                               # 第 1 块 KWS 命中唤醒
            ok = await _wait_until(lambda: any(isinstance(e, WakeEvent) for e in events))
            assert ok, f"没有 WakeEvent: {events}"
            source.push(12 + 12 + 25)                    # 静音+说话+静音 → VAD 开口/说完
            ok = await _wait_until(lambda: any(isinstance(e, FinalTranscript) for e in events),
                                   timeout=8.0)
            assert ok, f"没有 FinalTranscript: {[type(e).__name__ for e in events]}"
        finally:
            await service.stop()
        kinds = [type(e).__name__ for e in events]
        assert kinds.index("WakeEvent") < kinds.index("SpeechStart") < kinds.index("SpeechEnd")
        assert kinds.index("SpeechEnd") < kinds.index("FinalTranscript")
        final = next(e for e in events if isinstance(e, FinalTranscript))
        assert final.text == "今天想听你唱歌。"
        assert final.lang == "zh"
        assert final.from_hotkey is False
        stats = service.stats
        assert stats["counts"]["wake"] == 1 and stats["counts"]["final"] == 1
        assert stats["latency"]["wake_to_window_ms"]["max_ms"] < 200.0

    asyncio.run(run())


def test_service_paused_produces_no_asr_events() -> None:
    """播放暂停期间：采集被关，灌多少块都不许出 Wake/Speech/Final。"""

    async def run() -> None:
        service, source = _make_service()
        events = _collect(service)
        await service.start()
        try:
            await service.set_paused(True)               # 宿主开始播放
            assert service.stats["capture"]["paused"] is True
            source.push(80)                              # 80 块 = 2.56 s，KWS/VAD 本该命中
            await asyncio.sleep(0.5)
            asr_kinds = (WakeEvent, SpeechStart, SpeechEnd, PartialTranscript, FinalTranscript)
            leaked = [e for e in events if isinstance(e, asr_kinds)]
            assert leaked == [], f"暂停中漏出了事件: {[type(e).__name__ for e in leaked]}"
            await service.set_paused(False)
            windows = service.stats["pause_windows"]
            assert windows, "没有记录暂停窗"
            assert windows[0]["asr_events_during_pause"] == 0
            assert windows[0]["dropped_during_pause"] >= 80
        finally:
            await service.stop()

    asyncio.run(run())


def test_service_hotkey_preempts_always_listening() -> None:
    """热键按下 → 常听让路；松开 → 只出一条 from_hotkey=True 的 Final。"""

    async def run() -> None:
        probs = [0.0] * 5 + [0.95] * 200                # 一直「在说话」，保证有在途常听段
        service, source = _make_service(probs=probs,
                                        asr=StubAsr(texts=["帮我放一首歌吧。"], delay_s=0.01))
        events = _collect(service)
        await service.start()
        try:
            source.push(2)                               # 先唤醒，进入 window
            assert await _wait_until(lambda: any(isinstance(e, WakeEvent) for e in events))
            source.push(10)                              # 常听已经开始切段（在途）
            await service.hotkey_down()
            assert await _wait_until(lambda: service.stats["state"] == "hotkey")
            source.push(30)                              # 热键独占录音
            await service.hotkey_up()
            ok = await _wait_until(
                lambda: any(isinstance(e, FinalTranscript) for e in events), timeout=8.0)
            assert ok, f"热键没有出 Final: {[type(e).__name__ for e in events]}"
        finally:
            await service.stop()
        finals = [e for e in events if isinstance(e, FinalTranscript)]
        assert len(finals) == 1, f"热键应只出 1 条 final（常听在途段必须丢弃）: {finals}"
        assert finals[0].from_hotkey is True
        assert finals[0].text == "帮我放一首歌吧。"
        assert service.stats["counts"]["hotkey_press"] == 1
        assert service.stats["counts"]["hotkey_final"] == 1

    asyncio.run(run())


def test_service_hotkey_overrides_playback_pause() -> None:
    """播放暂停中按热键：采集恢复 → 松开出 from_hotkey=True 的 Final。"""

    async def run() -> None:
        service, source = _make_service()
        events = _collect(service)
        await service.start()
        try:
            await service.set_paused(True)
            assert service.stats["capture"]["paused"] is True
            source.push(10)                              # 暂停中：全部丢弃
            await service.hotkey_down()
            assert await _wait_until(lambda: service.stats["state"] == "hotkey")
            assert service.stats["capture"]["paused"] is False
            source.push(30)
            await service.hotkey_up()
            ok = await _wait_until(
                lambda: any(isinstance(e, FinalTranscript) for e in events), timeout=8.0)
            assert ok, "播放暂停中热键没有出 Final"
        finally:
            await service.stop()
        finals = [e for e in events if isinstance(e, FinalTranscript)]
        assert len(finals) == 1 and finals[0].from_hotkey is True
        assert service.stats["counts"]["hotkey_final"] == 1

    asyncio.run(run())


def test_service_stop_is_idempotent() -> None:
    async def run() -> None:
        service, _source = _make_service()
        await service.start()
        await service.stop()
        await service.stop()                             # 二次 stop 不许抛

    asyncio.run(run())


# --------------------------------------------------------------------------- #
# 运行器
# --------------------------------------------------------------------------- #
def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if not (name.startswith("test_") and callable(fn)):
            continue
        total += 1
        try:
            fn()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:                          # noqa: BLE001
            failed += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\ntest_voice_asr_s3a: {total - failed}/{total} PASS"
          + ("" if not failed else f"（{failed} FAILED）"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
