#!/usr/bin/env python
"""S3a「听」的自证脚本：设备 / 常听 / 防自听 / 热键 / 长稳，一条命令一类证据。

**第一行断言解释器在项目 venv 内**（系统 python 3.9 与 DSH 共享解释器都不许用）。

用法（在 ``app`` 目录下跑）::

    D:\\mashiro dsh\\.venv\\Scripts\\python.exe host/voice/selfcheck_s3a.py --devices
    ... --mic 10                     # 真麦克风 10 s（对着麦说「小真白，你好」）
    ... --mic 10 --inject resources/asr/_selftest/wake_zh.wav   # 无人值守：同链路 WAV 注入
    ... --self-hearing               # 证明「播放中采集被暂停」
    ... --hotkey                     # 证明「热键压过常听 / 播放中也能录」
    ... --soak 1h                    # 长稳：CPU / 内存
    ... --selfcheck-report           # 自证 selfcheck() 三种失败态 + 启动失败必须抛异常

注入自证素材（SAPI 合成中文，约 500 KB）放在 ``resources/asr/_selftest/``，
缺失时会自动用 Windows SAPI（Microsoft Huihui Desktop）重新合成；合成不了就
跳过需要人声的检查并**明确打印 SKIP**（不假装通过）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

# --------------------------------------------------------------------------- #
# 0) 第一件事：断言在项目 venv 里（这一行必须最先执行，任何 import 之后立刻）
# --------------------------------------------------------------------------- #
_THIS_FILE = Path(__file__).resolve()
APP_ROOT = _THIS_FILE.parents[2]          # app/
_IMPL = Path(sys.executable).resolve()


def _assert_project_venv() -> None:
    """sys.executable 必须在项目 venv（``<venv>/Scripts/python.exe``）里。"""
    venv_root = _IMPL.parent.parent
    in_venv = (venv_root / "pyvenv.cfg").is_file() and _IMPL.parent.name.lower() == "scripts"
    same_prefix = Path(sys.prefix).resolve() == venv_root
    print(f"[venv] executable = {sys.executable}")
    print(f"[venv] prefix     = {sys.prefix}")
    print(f"[venv] venv_root  = {venv_root}  (pyvenv.cfg={'Y' if (venv_root / 'pyvenv.cfg').is_file() else 'N'}, "
          f"prefix_match={'Y' if same_prefix else 'N'})")
    if not (in_venv and same_prefix):
        print(f"[venv] FAIL：必须用项目 venv 的 Python 运行（当前 {sys.executable}；系统 python / 其他解释器都不许用）")
        raise SystemExit(2)
    print("[venv] OK：解释器在项目 venv 内")


_assert_project_venv()

if str(APP_ROOT) not in sys.path:          # 让 host/shared 可 import（不依赖 cwd）
    sys.path.insert(0, str(APP_ROOT))

import numpy as np  # noqa: E402

from shared.events import (  # noqa: E402
    FinalTranscript,
    PartialTranscript,
    SpeechEnd,
    SpeechStart,
    WakeEvent,
)
import host.voice.service_listen as service_mod  # noqa: E402
from host.voice.asr import AsrConfig, FasterWhisperAsr, StubAsr, probe_whisper_model  # noqa: E402
from host.voice.capture import (  # noqa: E402
    SAMPLE_RATE,
    CaptureError,
    default_input_device,
    list_input_devices,
)
from host.voice.kws import KwsConfig, probe_kws_model  # noqa: E402
from host.voice.service_listen import ListenConfig, ListenService  # noqa: E402
from host.voice.vad import probe_silero_model  # noqa: E402

log = logging.getLogger("selfcheck")

SELFTEST_DIR = APP_ROOT / "resources" / "asr" / "_selftest"
KWS_MODEL_DIR = APP_ROOT / "resources" / "asr" / "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
WHISPER_DIR = APP_ROOT / "resources" / "asr" / "faster-whisper-small"
SILERO_PATH = APP_ROOT / "resources" / "asr" / "silero-vad" / "onnx" / "model.onnx"


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def configure_logging(verbose: bool = False) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(name)-20s %(message)s", "%H:%M:%S"))
    root.addHandler(handler)
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)


class EventRecorder:
    """把 AsrBackend 事件打一行日志 + 存下来给统计。"""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.events: list[tuple[float, object]] = []
        self._last_speech_end: float | None = None
        self.final_latencies_ms: list[float] = []

    def __call__(self, event: object) -> None:
        now = time.monotonic() - self.t0
        self.events.append((now, event))
        kind = type(event).__name__
        extra = ""
        if isinstance(event, FinalTranscript):
            extra = f" text={event.text!r} lang={event.lang} duration_s={event.duration_s} from_hotkey={event.from_hotkey}"
            if self._last_speech_end is not None:
                lat = (now - self._last_speech_end) * 1000.0
                self.final_latencies_ms.append(lat)
                extra += f"  [说完→出字={lat:.0f}ms]"
        elif isinstance(event, WakeEvent):
            extra = f" keyword={event.keyword!r} score={event.score}"
        elif isinstance(event, SpeechEnd):
            self._last_speech_end = now
            extra = f" duration_s={event.duration_s}"
        elif isinstance(event, PartialTranscript):
            extra = f" text={event.text!r}（只给 UI）"
        print(f"[EVT  {now:7.3f}s] {kind:<18}{extra}")

    @property
    def count(self) -> int:
        return len(self.events)

    def of(self, cls: type) -> list[tuple[float, object]]:
        return [(ts, e) for ts, e in self.events if isinstance(e, cls)]

    def since(self, marker: int) -> list[tuple[float, object]]:
        return self.events[marker:]

    def asr_like_since(self, marker: int) -> list[tuple[float, object]]:
        kinds = (WakeEvent, SpeechStart, SpeechEnd, PartialTranscript, FinalTranscript)
        return [(ts, e) for ts, e in self.events[marker:] if isinstance(e, kinds)]


def parse_duration(text: str) -> float:
    """``1h`` / ``30min`` / ``90s`` / ``600``（纯数字 = 秒）→ 秒。"""
    raw = str(text).strip().lower()
    units = (("ms", 0.001), ("s", 1.0), ("sec", 1.0), ("m", 60.0), ("min", 60.0),
             ("h", 3600.0), ("hr", 3600.0))
    for suffix, mul in units:
        if raw.endswith(suffix):
            return float(raw[: -len(suffix)]) * mul
    return float(raw)


def fmt_ts(mono: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(time.time() - (time.monotonic() - mono))) + \
        f".{int((mono % 1) * 1000):03d}"


def _fmt_elapsed(value: object) -> str:
    """耗时字段的显示（None = 该后端没有这一步，例如 stub 不加载权重）。"""
    if value is None:
        return "N/A"
    try:
        return f"{float(value):.2f}s"
    except (TypeError, ValueError):
        return str(value)


def stage_summary(stats: dict) -> dict[str, float]:
    lat = stats.get("latency", {})
    return {
        "kws_avg_ms": lat.get("kws_block_ms", {}).get("avg_ms", 0.0),
        "kws_max_ms": lat.get("kws_block_ms", {}).get("max_ms", 0.0),
        "vad_avg_ms": lat.get("vad_block_ms", {}).get("avg_ms", 0.0),
        "vad_max_ms": lat.get("vad_block_ms", {}).get("max_ms", 0.0),
        "asr_avg_ms": lat.get("asr_elapsed_ms", {}).get("avg_ms", 0.0),
        "asr_max_ms": lat.get("asr_elapsed_ms", {}).get("max_ms", 0.0),
        "wake_max_ms": lat.get("wake_to_window_ms", {}).get("max_ms", 0.0),
        "end_to_final_avg_ms": lat.get("speech_end_to_final_ms", {}).get("avg_ms", 0.0),
        "end_to_final_max_ms": lat.get("speech_end_to_final_ms", {}).get("max_ms", 0.0),
    }


# --------------------------------------------------------------------------- #
# 自证素材（SAPI 合成；缺了就现场合成）
# --------------------------------------------------------------------------- #
_TEST_TEXTS = {
    "wake_zh.wav": "小真白，你在吗？今天想听你唱歌。",
    "ask_zh.wav": "真白，晚上好。最近过得怎么样？",
    "hotkey_zh.wav": "帮我放一首歌吧。",
    "long_zh.wav": "今天天气不错，我们出去走走吧。你给我讲讲最近发生的事情，我一直在听。",
}
_PS1_TEMPLATE = r"""param([string]$Out, [string]$Text, [string]$Voice = "Microsoft Huihui Desktop")
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $s.SelectVoice($Voice) } catch { exit 3 }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($Out, $fmt)
$s.Speak($Text)
$s.SetOutputToNull()
$s.Dispose()
"""


def ensure_test_audio(*names: str, force: bool = False) -> dict[str, Path]:
    """确保自证 WAV 存在；缺失时用 Windows SAPI（Huihui，中文）现场合成。"""
    SELFTEST_DIR.mkdir(parents=True, exist_ok=True)
    wanted = list(names) if names else list(_TEST_TEXTS)
    have: dict[str, Path] = {}
    missing: list[str] = []
    for name in wanted:
        path = SELFTEST_DIR / name
        if path.is_file() and path.stat().st_size > 10_000 and not force:
            have[name] = path
        elif name in _TEST_TEXTS:
            missing.append(name)
    if missing and sys.platform == "win32":
        script = SELFTEST_DIR / "gen_sapi.ps1"
        script.write_text(_PS1_TEMPLATE, encoding="utf-8")
        exe = Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
        if not exe.is_file():
            exe = Path("powershell.exe")
        import subprocess
        for name in missing:
            path = SELFTEST_DIR / name
            try:
                result = subprocess.run(
                    [str(exe), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                     "-Out", str(path), "-Text", _TEST_TEXTS[name]],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=120,
                )
            except Exception as exc:                          # noqa: BLE001
                print(f"[asset] SAPI 合成失败 {name}: {type(exc).__name__}: {exc}")
                continue
            if result.returncode == 0 and path.is_file() and path.stat().st_size > 10_000:
                have[name] = path
                print(f"[asset] 已用 SAPI 合成 {path.name} ({path.stat().st_size} bytes)")
            else:
                print(f"[asset] SAPI 合成失败 {name}: rc={result.returncode}")
    for name in needed_but_missing(wanted, have):
        print(f"[asset] WARN 缺少自证素材 {name}（无 SAPI 或合成失败），相关检查会标 SKIP")
    return have


def needed_but_missing(wanted: list[str], have: dict[str, Path]) -> list[str]:
    return [n for n in wanted if n not in have]


def _fallback_audio() -> list[str]:
    """SAPI 不可用时的兜底素材：项目自带的日文参考音频（只够验 VAD/采集，不验中文 ASR）。"""
    ref = APP_ROOT / "resources" / "audio_reference"
    files = sorted([*ref.glob("*.mp3"), *ref.glob("*.wav")])
    print(f"[asset] 用 resources/audio_reference 兜底：{len(files)} 个文件（仅能验 VAD/采集）")
    return [str(f) for f in files[:2]]


# --------------------------------------------------------------------------- #
# 公共：起一个 ListenService 跑一段
# --------------------------------------------------------------------------- #
class Session:
    def __init__(self, cfg: ListenConfig) -> None:
        self.cfg = cfg
        self.recorder = EventRecorder()
        self.service = ListenService(cfg)
        self.service.subscribe(self.recorder)
        self.started_at = 0.0
        self.start_elapsed_s = 0.0

    async def __aenter__(self) -> "Session":
        t0 = time.monotonic()
        print(f"\n[selfcheck] 启动 ListenService（inject={self.cfg.inject!r}, device={self.cfg.device!r}）...")
        try:
            await self.service.start()
        except Exception as exc:                              # noqa: BLE001
            print(f"[selfcheck] FAIL 启动失败（这是「不许静默降级」的正确行为）: "
                  f"{type(exc).__name__}: {exc}")
            raise
        self.start_elapsed_s = time.monotonic() - t0
        self.started_at = time.monotonic()
        stats = self.service.stats
        print(f"[selfcheck] 启动完成 {self.start_elapsed_s:.2f}s | capture={stats['capture'].get('source')} "
              f"| ASR={stats['asr'].get('backend')} load={_fmt_elapsed(stats['asr'].get('load_s'))} "
              f"warmup={_fmt_elapsed(stats['asr'].get('warmup_s'))}")
        problems = await self.service.selfcheck()
        print(f"[selfcheck] selfcheck() = {problems if problems else '[] （正常）'}")
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        try:
            stats = self.service.stats
            await self.service.stop()
        finally:
            self.stats = stats  # type: ignore[attr-defined]


def _print_stage_tables(stats: dict) -> dict[str, float]:
    s = stage_summary(stats)
    print("\n[三段耗时]")
    print(f"  KWS : avg {s['kws_avg_ms']:.2f} ms/块  max {s['kws_max_ms']:.2f} ms/块"
          f"   （块 = 32 ms 音频）")
    print(f"  VAD : avg {s['vad_avg_ms']:.2f} ms/块  max {s['vad_max_ms']:.2f} ms/块")
    print(f"  ASR : avg {s['asr_avg_ms']:.0f} ms/段  max {s['asr_max_ms']:.0f} ms/段"
          f"   （faster-whisper small/int8 常驻）")
    print(f"  唤醒→在听 : max {s['wake_max_ms']:.1f} ms   （目标 < 200 ms）")
    print(f"  VAD说完→出字 : avg {s['end_to_final_avg_ms']:.0f} ms  max "
          f"{s['end_to_final_max_ms']:.0f} ms   （目标 < 1500 ms）")
    return s


def _verdict(checks: list[tuple[str, bool, str]]) -> int:
    print("\n[结论]")
    failed = 0
    for name, ok, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{('：' + detail) if detail else ''}")
        if not ok:
            failed += 1
    print(f"\n[结论] {'ALL PASS' if not failed else f'{failed} FAILED'}")
    return 0 if not failed else 1


# --------------------------------------------------------------------------- #
# 模式 1：--devices
# --------------------------------------------------------------------------- #
def cmd_devices(args: argparse.Namespace) -> int:
    print("\n[devices] 输入设备枚举（sounddevice / PortAudio）")
    try:
        devices = list_input_devices()
    except CaptureError as exc:
        print(f"[devices] FAIL {exc}")
        return 2
    print(f"  {'idx':>3} | {'in':>2} | {'rate':>8} | {'hostapi':<22} | name")
    print("  " + "-" * 96)
    for dev in devices:
        print("  " + dev.line())
    default = default_input_device()
    print(f"\n[devices] 输入设备数 = {len(devices)}，默认输入 = {default}"
          f"（{next((d.name for d in devices if d.index == default), '无')}）")
    if not devices:
        print("[devices] FAIL：没有可用输入设备（可用 --inject WAV 走注入自证）")
        return 2
    return 0


# --------------------------------------------------------------------------- #
# 模式 2：--mic SECONDS
# --------------------------------------------------------------------------- #
async def _cmd_mic_async(args: argparse.Namespace) -> int:
    inject = args.inject
    # --backend 是 D-051 的后端选择；字段名必须是 ListenConfig.asr_backend_kind
    # （绝不能写成 asr_backend —— 那是「注入后端对象」的单测口子）
    requested_backend = getattr(args, "backend", None)
    if requested_backend and args.stub and requested_backend != "stub":
        print(f"[mic] FAIL：--stub 与 --backend {requested_backend} 互斥"
              f"（--stub 等价于 --backend stub；别让两种写法给出矛盾的结论）")
        return 2
    cfg_kwargs: dict[str, object] = {
        "device": args.device,
        "inject": inject,
        "inject_loop": args.loop,
        "partials_enabled": not args.no_partials,
        "use_stub_asr": args.stub,
    }
    if requested_backend is not None:
        cfg_kwargs["asr_backend_kind"] = requested_backend
    cfg = ListenConfig(**cfg_kwargs)
    print(f"[mic] ASR 后端：{requested_backend or '未传 --backend（保持代码默认 faster-whisper）'}")
    if args.no_partials:
        print("[mic] 已关闭中间转写（partials）——只测最终转写链路")
    if inject:
        print(f"[mic] 注入自证：{inject}（与真麦克风同一个队列/同一套 KWS-VAD-ASR）")
    else:
        print("[mic] 真麦克风模式：请对着麦克风说「小真白，你好」/随便一句中文")
    async with Session(cfg) as session:
        print(f"\n[mic] 采集 {args.seconds:.1f}s ...")
        await asyncio.sleep(args.seconds)
    rec = session.recorder
    stats = session.stats
    await session.service.selfcheck()

    # ---- 汇总 ----
    wakes = rec.of(WakeEvent)
    starts = rec.of(SpeechStart)
    ends = rec.of(SpeechEnd)
    finals = rec.of(FinalTranscript)
    print("\n[唤醒命中]")
    if wakes:
        for ts, ev in wakes:
            print(f"  @ {ts:7.3f}s  keyword={ev.keyword!r}  score={ev.score}")
    else:
        print("  （无）")
    print("\n[VAD 切段]")
    if ends:
        for i, (ts, ev) in enumerate(ends, 1):
            start_ts = starts[i - 1][0] if i - 1 < len(starts) else float("nan")
            print(f"  #{i}  start@{start_ts:7.3f}s  end@{ts:7.3f}s  duration={ev.duration_s:.2f}s")
    else:
        print("  （无）")
    print("\n[ASR 文本]")
    if finals:
        for i, (ts, ev) in enumerate(finals, 1):
            lat = rec.final_latencies_ms[i - 1] if i - 1 < len(rec.final_latencies_ms) else float("nan")
            flag = " [热键]" if ev.from_hotkey else ""
            print(f"  #{i}  {ev.text!r}  lang={ev.lang}  audio={ev.duration_s:.2f}s  "
                  f"说完→出字={lat:.0f}ms{flag}")
    else:
        print("  （无）")
    stage = _print_stage_tables(stats)
    # 验收证据：实际被加载的后端 + 加载耗时（可能因 asr.backend_fallback 与请求不同）
    asr_stats = stats.get("asr") or {}
    actual_backend = asr_stats.get("backend") or stats.get("name")
    print("\n[ASR 后端]")
    print(f"  请求 : {requested_backend or '未传 --backend（保持代码默认 faster-whisper）'}")
    print(f"  实际 : {actual_backend}（service.name={stats.get('name')}）")
    print(f"  加载 : load={_fmt_elapsed(asr_stats.get('load_s'))} "
          f"warmup={_fmt_elapsed(asr_stats.get('warmup_s'))} "
          f"整段启动={_fmt_elapsed(stats.get('start_s'))}")
    print(f"\n[计数] {stats['counts']}")
    cap = stats.get("capture", {})
    print(f"[采集] source={cap.get('source')} 采到={cap.get('blocks_captured')} 块 "
          f"({cap.get('seconds_captured')}s) 队列丢块={cap.get('blocks_dropped_full')} "
          f"暂停丢块={cap.get('blocks_dropped_paused')}")

    checks: list[tuple[str, bool, str]] = []
    if inject:
        checks.append(("注入链路产生了事件", rec.count > 0, f"{rec.count} 条"))
        checks.append(("唤醒命中（KWS）", len(wakes) >= 1, f"{len(wakes)} 次"))
        checks.append(("VAD 切段", len(ends) >= 1, f"{len(ends)} 段"))
        checks.append(("ASR 出字（FinalTranscript）", len(finals) >= 1,
                       f"{len(finals)} 条: {[ev.text for _ts, ev in finals]}"))
        checks.append(("语言固定为 zh", all(ev.lang == "zh" for _ts, ev in finals),
                       f"{[ev.lang for _ts, ev in finals]}"))
    else:
        checks.append(("真麦克风已打开并采集", cap.get("blocks_captured", 0) > 0,
                       f"{cap.get('blocks_captured')} 块"))
        if not wakes and not finals:
            print("\n[mic] 说明：真麦克风模式在无人说话时没有唤醒/转写是**正常**的；"
                  "上面已给出设备、采集与三段耗时。要可复现的字，用 --inject 注入。")
    checks.append(("唤醒→在听 < 200 ms", stage["wake_max_ms"] < 200.0,
                   f"max={stage['wake_max_ms']:.1f}ms"))
    if finals:
        checks.append(("VAD说完→出字 < 1500 ms", stage["end_to_final_max_ms"] < 1500.0,
                       f"max={stage['end_to_final_max_ms']:.0f}ms"))
    return _verdict(checks)


# --------------------------------------------------------------------------- #
# 模式 3：--self-hearing（证明播放中采集被暂停）
# --------------------------------------------------------------------------- #
async def _cmd_self_hearing_async(args: argparse.Namespace) -> int:
    have = ensure_test_audio("wake_zh.wav")
    if args.inject:
        inject = args.inject
    elif "wake_zh.wav" in have:
        inject = str(have["wake_zh.wav"])
    else:
        fallback = _fallback_audio()
        if not fallback:
            print("[self-hearing] SKIP：没有可注入的音频（SAPI 与 audio_reference 都不可用）")
            return 0
        inject = fallback[0]
    cfg = ListenConfig(inject=inject, inject_loop=True, device=args.device)
    print(f"\n[self-hearing] 注入源循环播放 {inject}")
    print("[self-hearing] 阶段 1：播放前（暂停=OFF）——对照：链路确实会听见并转写")
    async with Session(cfg) as session:
        rec = session.recorder
        # 阶段 1：等到出现 final（最多 15s）
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not rec.of(FinalTranscript):
            await asyncio.sleep(0.1)
        phase1_events = rec.count
        print(f"[self-hearing] 阶段 1 结束：事件 {phase1_events} 条，"
              f"Final {len(rec.of(FinalTranscript))} 条（这就是「不暂停就会自听」的负向对照）")

        # 阶段 2：模拟 TTS 开始播放 → set_paused(True)
        marker = rec.count
        dropped_before = session.service.stats["capture"].get("blocks_dropped_paused", 0)
        pause_wall = time.strftime("%H:%M:%S")
        print(f"\n[self-hearing] 阶段 2：模拟播放开始 @ {pause_wall} → set_paused(True)")
        if args.live:
            _play_async(inject)
        await session.service.set_paused(True)
        paused_at = time.monotonic()
        await asyncio.sleep(args.pause_seconds)
        during = rec.asr_like_since(marker)
        stats_mid = session.service.stats
        dropped_after = stats_mid["capture"].get("blocks_dropped_paused", 0)
        resume_wall = time.strftime("%H:%M:%S")
        print(f"[self-hearing] 阶段 2 结束：暂停时长 {time.monotonic() - paused_at:.2f}s，"
              f"期间 ASR 类事件 = {len(during)}（必须为 0）")
        print(f"[self-hearing]            期间采集回调收到并丢弃 {dropped_after - dropped_before} 块 "
              f"(≈{(dropped_after - dropped_before) * 512 / SAMPLE_RATE:.2f}s 音频)，"
              f"capture.paused={stats_mid['capture'].get('paused')}")

        # 阶段 3：恢复 → 应重新有事件（证明暂停不是坏了）
        marker2 = rec.count
        print(f"\n[self-hearing] 阶段 3：模拟播放结束 @ {resume_wall} → set_paused(False)")
        await session.service.set_paused(False)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not rec.asr_like_since(marker2):
            await asyncio.sleep(0.1)
        resumed = rec.asr_like_since(marker2)
        print(f"[self-hearing] 阶段 3 结束：恢复后事件 {len(resumed)} 条")

    stats = session.stats
    print("\n[暂停窗记录]（由 ListenService 记录的权威证据）")
    windows = stats.get("pause_windows", [])
    if not windows:
        print("  （无）")
    for win in windows:
        print(f"  paused_wall={time.strftime('%H:%M:%S', time.localtime(win.get('paused_wall', 0)))}"
              f"  resumed_wall={time.strftime('%H:%M:%S', time.localtime(win.get('resumed_wall', 0)))}"
              f"  时长={win.get('resumed_at', 0) - win.get('paused_at', 0):.2f}s"
              f"  采集丢块={win.get('dropped_during_pause')}"
              f"  ASR事件={win.get('asr_events_during_pause')}")
    print("\n[暂停前后时间戳]（来自日志行「挂起常听/恢复常听」）")
    print(f"  暂停(模拟播放开始) @ {pause_wall}   恢复(模拟播放结束) @ {resume_wall}")

    windows = stats.get("pause_windows", [])
    asr_during = sum(int(w.get("asr_events_during_pause", 0)) for w in windows)
    dropped = sum(int(w.get("dropped_during_pause", 0)) for w in windows)
    checks = [
        ("阶段1（未暂停）有 ASR 事件（负向对照）", phase1_events > 0, f"{phase1_events} 条"),
        ("暂停期间 ASR 类事件 = 0", len(during) == 0 and asr_during == 0,
         f"recorder={len(during)} service={asr_during}"),
        ("暂停期间采集回调确实在丢块（音频在流但被丢）", dropped > 0, f"{dropped} 块 ≈{dropped*512/SAMPLE_RATE:.2f}s"),
        ("暂停窗记录里有 pause/resume 时间戳", bool(windows) and windows[0].get("resumed_at") is not None,
         f"{len(windows)} 个窗口"),
        ("恢复后重新有事件", len(resumed) > 0, f"{len(resumed)} 条"),
        ("全程没有热键事件（本模式不按热键）", stats["counts"].get("hotkey_press", 0) == 0, ""),
    ]
    return _verdict(checks)


def _play_async(path: str) -> None:
    """--live：真的从扬声器播出来（让对方麦克风能听见，用于人工验证自听抑制）。"""
    try:
        import sounddevice as sd  # noqa: PLC0415
        from host.voice.capture import read_wav_16k  # noqa: PLC0415
        data = read_wav_16k(path)
        sd.play(data, SAMPLE_RATE)
        print(f"[self-hearing] --live：已开始从默认扬声器播放 {Path(path).name}（模拟 TTS 出声）")
    except Exception as exc:                                  # noqa: BLE001
        print(f"[self-hearing] --live 播放失败（不影响暂停证明）: {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# 模式 4：--hotkey（证明热键压过常听、播放中也能录）
# --------------------------------------------------------------------------- #
async def _cmd_hotkey_async(args: argparse.Namespace) -> int:
    have = ensure_test_audio("wake_zh.wav", "hotkey_zh.wav")
    if args.inject:
        inject = args.inject
    elif "wake_zh.wav" in have and "hotkey_zh.wav" in have:
        # 先播唤醒词（让常听处于 window 态），再播热键要说的话
        inject = f"{have['wake_zh.wav']};{have['hotkey_zh.wav']}"
    else:
        print("[hotkey] SKIP：缺自证素材")
        return 0
    cfg = ListenConfig(inject=inject, inject_loop=True, device=args.device,
                       use_stub_asr=args.stub, partials_enabled=False)
    print(f"\n[hotkey] 注入源循环播放 {inject}")
    print("[hotkey] 证明目标：① 热键按住时压过常听（同一时刻只有一条录音流）"
          "② 播放暂停中热键也能录")
    async with Session(cfg) as session:
        rec = session.recorder
        svc = session.service
        results: list[dict] = []

        # 等第一次唤醒：之后按已知的播放表对齐（wake_zh 5.26s + gap 0.8s + hotkey_zh 2.35s）
        wakes = await _wait_event(rec, WakeEvent, timeout=20.0)
        if wakes is None:
            print("[hotkey] FAIL：注入源没有触发唤醒（KWS 链路有问题）")
            return 1
        wake_rel, _wake_ev = wakes
        wake_abs = rec.t0 + wake_rel

        # ---- 第一次：唤醒窗内按热键，且对准 hotkey_zh.wav 的语音段 ----
        target1 = wake_abs + 5.50        # hotkey_zh 从 wake_abs+5.26 开始播
        await _sleep_until(target1)
        state_before = svc.stats["state"]
        paused_before = svc.stats["capture"].get("paused")
        print(f"\n[hotkey] 常听状态={state_before}（window=唤醒窗内），开始第 1 次热键按下")
        press1 = time.monotonic()
        await svc.hotkey_down()
        press_events = len(rec.events)
        await asyncio.sleep(args.hold_seconds)
        held1 = time.monotonic() - press1
        paused_during = svc.stats["capture"].get("paused")
        await svc.hotkey_up()
        final1 = await _wait_final(rec, timeout=8.0, marker=press_events, from_hotkey=True)
        results.append({
            "press": 1, "state_before": state_before, "capture_paused_before": paused_before,
            "capture_paused_during": paused_during, "hold_s": held1, "final": final1,
        })
        print(f"[hotkey] 第 1 次结果: {final1.text if final1 else '（无 final）'}")

        # ---- 第二次：宿主播放中（set_paused(True)）按热键 ----
        print("\n[hotkey] 模拟 TTS 播放开始 → set_paused(True)，观察热键是否压过播放暂停")
        await _sleep_until(wake_abs + 8.30)
        await svc.set_paused(True)
        await asyncio.sleep(0.5)
        paused_before2 = svc.stats["capture"].get("paused")
        state_before2 = svc.stats["state"]
        print(f"[hotkey] 播放中：capture.paused={paused_before2}（期望 True）")
        press2 = time.monotonic()
        await svc.hotkey_down()
        await asyncio.sleep(0.2)
        paused_after_down = svc.stats["capture"].get("paused")
        print(f"[hotkey] 播放中按下热键后：capture.paused={paused_after_down}"
              f"（期望 False = 热键压过播放暂停）")
        press_events2 = len(rec.events)
        await asyncio.sleep(args.hold_seconds)
        held2 = time.monotonic() - press2
        await svc.hotkey_up()
        final2 = await _wait_final(rec, timeout=8.0, marker=press_events2, from_hotkey=True)
        results.append({
            "press": 2, "state_before": state_before2, "capture_paused_before": paused_before2,
            "capture_paused_during": paused_after_down, "hold_s": held2, "final": final2,
        })
        print(f"[hotkey] 第 2 次结果: {final2.text if final2 else '（无 final）'}")
        await svc.set_paused(False)

    stats = session.stats
    print("\n[热键记录]")
    for item in results:
        fin = item["final"]
        print(f"  第{item['press']}次: 按下前常听状态={item['state_before']}  "
              f"按下前capture.paused={item['capture_paused_before']}  "
              f"按住{item['hold_s']:.2f}s  "
              f"final={(fin.text if fin else None)!r} "
              f"from_hotkey={getattr(fin, 'from_hotkey', None)}")
    print(f"\n[计数] {stats['counts']}")
    finals_hotkey = [e for _ts, e in rec.of(FinalTranscript) if e.from_hotkey]
    checks = [
        ("热键在唤醒窗内可用（压过常听）",
         results[0]["state_before"] == "window" and results[0]["final"] is not None,
         f"state={results[0]['state_before']}"),
        ("第 1 次热键出了 FinalTranscript(from_hotkey=True)",
         results[0]["final"] is not None and results[0]["final"].from_hotkey,
         repr(results[0]["final"].text if results[0]["final"] else None)),
        ("播放暂停中热键能恢复采集（压过播放暂停）",
         results[1]["capture_paused_before"] is True
         and results[1]["capture_paused_during"] is False,
         f"before={results[1]['capture_paused_before']} during={results[1]['capture_paused_during']}"),
        ("第 2 次热键出了 FinalTranscript(from_hotkey=True)",
         results[1]["final"] is not None and results[1]["final"].from_hotkey,
         repr(results[1]["final"].text if results[1]["final"] else None)),
        ("热键 final 共 ≥2 条", len(finals_hotkey) >= 2, f"{len(finals_hotkey)} 条"),
    ]
    return _verdict(checks)


async def _wait_final(recorder: EventRecorder, *, timeout: float,
                      marker: int = 0, from_hotkey: bool | None = None) -> FinalTranscript | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        finals = [e for _ts, e in recorder.since(marker)
                  if isinstance(e, FinalTranscript)
                  and (from_hotkey is None or e.from_hotkey == from_hotkey)]
        if finals:
            return finals[0]
        await asyncio.sleep(0.05)
    return None


async def _wait_event(recorder: EventRecorder, cls: type,
                      timeout: float) -> tuple[float, object] | None:
    """等第一个 ``cls`` 类型事件，返回 ``(相对时间, 事件)``。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = recorder.of(cls)
        if found:
            return found[0]
        await asyncio.sleep(0.05)
    return None


async def _sleep_until(mono_deadline: float) -> None:
    """睡到绝对 monotonic 时刻（相位对齐用）。"""
    while True:
        remaining = mono_deadline - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(min(remaining, 0.1))


# --------------------------------------------------------------------------- #
# 模式 5：--soak DURATION
# --------------------------------------------------------------------------- #
async def _cmd_soak_async(args: argparse.Namespace) -> int:
    raw_duration = args.seconds if args.seconds is not None else (args.duration or "60")
    duration = raw_duration if isinstance(raw_duration, float) else parse_duration(str(raw_duration))
    inject = args.inject
    cfg = ListenConfig(device=args.device, inject=inject, inject_loop=bool(inject))
    print(f"\n[soak] 时长 {duration:.0f}s（{duration/60:.1f} min）；"
          f"来源={'注入 ' + inject if inject else '真实麦克风 device=' + repr(args.device)}")
    print("[soak] 目标：CPU < 5%（进程平均，单核百分比）、内存平稳（±15%）")
    try:
        import psutil  # noqa: PLC0415
    except Exception as exc:                                  # noqa: BLE001
        print(f"[soak] FAIL 缺 psutil: {type(exc).__name__}: {exc}")
        return 2
    proc = psutil.Process()
    rows: list[tuple[float, float, float]] = []
    async with Session(cfg) as session:
        # 基线在**模型加载完成之后**取：否则 RSS 会把 440 MB 权重算成「内存泄漏」
        proc.cpu_percent(None)                                # 初始化窗口
        rss0 = proc.memory_info().rss
        t0 = time.monotonic()
        next_report = 5.0
        rss_end = rss0
        while True:
            await asyncio.sleep(1.0)
            elapsed = time.monotonic() - t0
            rss_end = proc.memory_info().rss
            if elapsed >= next_report or elapsed >= duration:
                cpu = proc.cpu_percent(None)
                rows.append((elapsed, cpu, rss_end / (1024 * 1024)))
                print(f"  [soak] t={elapsed:6.1f}s  cpu={cpu:5.1f}%  rss={rss_end/1024/1024:7.1f}MB  "
                      f"blocks={session.service.stats['blocks']}")
                next_report += 5.0
            if elapsed >= duration:
                break
        stats = session.stats
    cpu_values = [cpu for _t, cpu, _r in rows]
    rss_values = [r for _t, _c, r in rows]
    avg_cpu = sum(cpu_values) / len(cpu_values) if cpu_values else 0.0
    max_cpu = max(cpu_values) if cpu_values else 0.0
    delta_pct = abs(rss_end - rss0) / rss0 * 100.0 if rss0 else 0.0
    print("\n[soak] 采样表")
    for elapsed, cpu, rss in rows:
        print(f"  t={elapsed:7.1f}s  cpu={cpu:5.1f}%  rss={rss:7.1f}MB")
    print(f"\n[soak] CPU: avg={avg_cpu:.2f}%  max={max_cpu:.2f}%")
    print(f"[soak] 内存: start={rss0/1024/1024:.1f}MB  end={rss_end/1024/1024:.1f}MB  "
          f"delta={delta_pct:.1f}%  (max={max(rss_values):.1f}MB min={min(rss_values):.1f}MB)")
    print(f"[soak] 服务计数: {stats['counts']}  采集: {stats.get('capture')}")
    return _verdict([
        ("CPU < 5%", avg_cpu < 5.0, f"avg={avg_cpu:.2f}% max={max_cpu:.2f}%"),
        ("内存平稳（波动 < 15%）", delta_pct < 15.0, f"delta={delta_pct:.1f}%"),
        ("没有异常错误", stats.get("last_error") is None, str(stats.get("last_error"))),
    ])


# --------------------------------------------------------------------------- #
# 模式 6：--selfcheck-report（selfcheck() 三种失败态 + 启动必须抛异常）
# --------------------------------------------------------------------------- #
async def _cmd_report_async(args: argparse.Namespace) -> int:
    print("\n[report] 1) 正常环境 selfcheck()")
    normal = ListenService(ListenConfig())
    problems = await normal.selfcheck()
    print(f"  → {problems if problems else '[] （正常）'}")
    checks: list[tuple[str, bool, str]] = [("正常环境 selfcheck() = []", not problems, str(problems))]

    print("\n[report] 2) 模拟「无麦克风」")
    original = service_mod.list_input_devices

    def _no_mic() -> list:
        return []

    service_mod.list_input_devices = _no_mic                     # type: ignore[assignment]
    try:
        no_mic = ListenService(ListenConfig())
        problems = await no_mic.selfcheck()
    finally:
        service_mod.list_input_devices = original                # type: ignore[assignment]
    print(f"  → {problems}")
    checks.append(("无麦克风态能被 selfcheck 报出", any("无麦克风" in p for p in problems), str(problems)))

    print("\n[report] 3) 模拟「模型缺失」")
    missing = ListenService(ListenConfig(
        whisper_model_dir="resources/asr/__missing_whisper__",
        kws_model_dir="resources/asr/__missing_kws__",
        silero_model="resources/asr/__missing_silero__.onnx",
    ))
    problems = await missing.selfcheck()
    print(f"  → {problems}")
    checks.append(("模型缺失态能被 selfcheck 报出",
                   sum("缺失" in p for p in problems) >= 3, str(problems)))

    print("\n[report] 4) 模拟「权重未就绪」（文件在但不像完整权重）")
    fake_dir = SELFTEST_DIR / "fake_weights"
    temp_root: Path | None = None
    try:
        fake_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # 受限令牌/沙箱下 venv python 可能写不了 resources/asr（本机实测 WinError 5）；
        # 假权重是拿完就丢的，改写到临时目录，别让整份报告崩在「造素材」这一步。
        temp_root = Path(tempfile.mkdtemp(prefix="selfcheck-s3a-"))
        fake_dir = temp_root / "fake_weights"
        fake_dir.mkdir(parents=True, exist_ok=True)
        print(f"  （{SELFTEST_DIR} 不可写：{type(exc).__name__}: {exc}；"
              f"假权重改写到临时目录 {temp_root}）")
    (fake_dir / "model.bin").write_bytes(b"\x00" * 128)
    (fake_dir / "config.json").write_text("{}", encoding="utf-8")
    (fake_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
    fake_silero = fake_dir / "silero_fake.onnx"
    fake_silero.write_bytes(b"\x00" * 64)
    not_ready = ListenService(ListenConfig(
        whisper_model_dir=str(fake_dir),
        silero_model=str(fake_silero),
    ))
    problems = await not_ready.selfcheck()
    print(f"  → {problems}")
    checks.append(("权重未就绪态能被 selfcheck 报出",
                   any("未就绪" in p for p in problems), str(problems)))
    if temp_root is not None:
        shutil.rmtree(temp_root, ignore_errors=True)

    print("\n[report] 5) 启动失败必须抛异常（不许静默降级成「听不到」）")
    try:
        await missing.start()
    except Exception as exc:                                  # noqa: BLE001
        print(f"  → 正确抛出 {type(exc).__name__}: {exc}")
        checks.append(("模型缺失时 start() 抛异常", True, type(exc).__name__))
    else:
        print("  → FAIL：start() 没抛异常（静默降级，违反 AsrBackend 契约）")
        checks.append(("模型缺失时 start() 抛异常", False, "没有异常"))
    finally:
        await missing.stop()

    print("\n[report] 6) 权重自查（文件级）")
    for label, probs in (
        ("faster-whisper", probe_whisper_model(WHISPER_DIR)),
        ("KWS", probe_kws_model(KwsConfig(model_dir=str(APP_ROOT / "resources" / "asr")))),
        ("silero-vad", probe_silero_model(SILERO_PATH)),
    ):
        print(f"  {label}: {'OK' if not probs else probs}")
        checks.append((f"{label} 权重文件齐", not probs, str(probs)))
    return _verdict(checks)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="S3a「听」自证脚本（必须用项目 venv 的 python 运行）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = p.add_subparsers(dest="mode")

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--device", default=None,
                        help="输入设备下标（默认用系统默认输入）；注入模式下忽略")
        sp.add_argument("--inject", default=None,
                        help="注入自证音频（文件/目录/分号分隔多文件），走同一条链路")
        sp.add_argument("--loop", action="store_true", help="注入源循环播放")
        sp.add_argument("--no-partials", action="store_true", help="关闭中间转写（只测最终转写）")
        sp.add_argument("--stub", action="store_true", help="用可控桩 ASR（链路自证，日志有标记）")
        sp.add_argument("--live", action="store_true", help="真的从扬声器播放（人工验证自听抑制）")
        sp.add_argument("--verbose", action="store_true", help="DEBUG 日志")

    sp = sub.add_parser("devices", help="枚举输入设备")
    sp.set_defaults(func=cmd_devices, needs_async=False)

    sp = sub.add_parser("mic", help="常听链路：唤醒/VAD/ASR/三段耗时")
    sp.add_argument("--seconds", type=float, default=10.0)
    sp.add_argument("--backend", choices=service_mod.ASR_BACKEND_KINDS, default=None,
                    help="ASR 后端（默认不传 = 保持代码默认 faster-whisper，行为不变；"
                         "stub 仅用于链路自证，日志会打 [stub]）")
    common(sp)
    sp.set_defaults(func=_cmd_mic_async, needs_async=True)

    sp = sub.add_parser("self-hearing", help="证明播放期间采集被暂停（防自听）")
    sp.add_argument("--pause-seconds", type=float, default=5.0)
    common(sp)
    sp.set_defaults(func=_cmd_self_hearing_async, needs_async=True)

    sp = sub.add_parser("hotkey", help="证明热键压过常听、播放中也能录")
    sp.add_argument("--hold-seconds", type=float, default=2.0)
    common(sp)
    sp.set_defaults(func=_cmd_hotkey_async, needs_async=True)

    sp = sub.add_parser("soak", help="长稳：CPU / 内存")
    sp.add_argument("duration", nargs="?", default=None,
                    help="时长：1h / 30min / 60s / 纯数字=秒（兼容 --soak 1h 的写法）")
    sp.add_argument("--seconds", type=float, default=None)
    common(sp)
    sp.set_defaults(func=_cmd_soak_async, needs_async=True)

    sp = sub.add_parser("report", help="selfcheck() 三种失败态 + 启动失败必须抛异常")
    common(sp)
    sp.set_defaults(func=_cmd_report_async, needs_async=True)
    return p


def _flatten_legacy_args(parser: argparse.ArgumentParser, argv: list[str]) -> list[str]:
    """兼容任务卡里的 ``--mic 10`` / ``--soak 1h`` 写法：翻成子命令。"""
    if not argv:
        return argv
    aliases = {"--mic": "mic", "--self-hearing": "self-hearing", "--hotkey": "hotkey",
               "--devices": "devices", "--soak": "soak", "--selfcheck-report": "report"}
    first = argv[0]
    if first == "--mic":
        rest = argv[1:]
        if rest and not rest[0].startswith("--"):
            return ["mic", "--seconds", rest[0], *rest[1:]]
        return ["mic", *rest]
    if first == "--soak":
        rest = argv[1:]
        if rest and not rest[0].startswith("--"):
            return ["soak", rest[0], *rest[1:]]
        return ["soak", *rest]
    if first in aliases:
        return [aliases[first], *argv[1:]]
    return argv


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # 后台跑 --soak 1h 时输出要按行落盘（否则看日志只能看到块缓冲）
    try:
        sys.stdout.reconfigure(line_buffering=True)      # type: ignore[attr-defined]
        sys.stderr.reconfigure(line_buffering=True)      # type: ignore[attr-defined]
    except Exception:                                     # noqa: BLE001
        pass
    parser = build_parser()
    args = parser.parse_args(_flatten_legacy_args(parser, raw))
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    configure_logging(getattr(args, "verbose", False))
    if getattr(args, "needs_async", False):
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
