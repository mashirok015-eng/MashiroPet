# -*- coding: utf-8 -*-
"""S3b「说」自证脚本（**内置假 GSV 服务**；真实服务起来后加 ``--real`` 复跑）。

跑法（只用项目 venv 的 Python，D-003 同款约束）::

    cd app
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --probe
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --speak "……嗯。我在。"
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --latency          # 假服务链路
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --latency --real   # 真实 GSV 首音
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --lip-dump
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --abort
    ..\\.venv\\Scripts\\python.exe -m host.voice.selfcheck_s3b --all              # 全跑（真服务在就用真的量首音）

对应 task-cards.md S3b 的 5 条自证 + D-001 的 ``--lip-dump`` 追加项。

**假服务只在本文件里**（D-002：不进产品代码路径）：
:class:`FakeGsvServer` 用 ``ThreadingHTTPServer`` 起在 127.0.0.1 的随机端口，
实现 ``/set_gpt_weights`` / ``/set_sovits_weights`` / ``/set_refer_audio`` / ``/tts``，
返回**固定 wav**（tone / silence / tone，时长与静音窗口固定可断言）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import logging
import math
import queue
import sys
import threading
import time
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterable

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import numpy as np                                                    # noqa: E402
import soundfile as sf                                                # noqa: E402

from shared import contracts                                          # noqa: E402
from shared.events import LipFrame, SpeakEnd, SpeakRequest, SpeakStart  # noqa: E402
from host.voice import gsv as gsv_mod                                 # noqa: E402
from host.voice import player as player_mod                           # noqa: E402
from host.voice import service_speak                                  # noqa: E402
from host.voice import tts_text, translate, viseme                    # noqa: E402
from host.voice.policy import VoicePolicy                             # noqa: E402

log = logging.getLogger("voice.selfcheck")

#: 假音频采样率 / 音高 / 幅度（固定值，方便断言 level）。
SAMPLE_RATE = 48000
TONE_FREQ = 220.0
TONE_AMP = 0.25

#: 默认假音频图案：0.4 s tone + 0.35 s 静音 + 0.35 s tone（静音窗口 = (0.4, 0.75)）。
DEMO_PATTERN: tuple[tuple[str, float], ...] = (("tone", 0.4), ("silence", 0.35), ("tone", 0.35))

#: `--speak` 默认文本（task-cards 指定：固定短句绝不配音）。
DEFAULT_SKIP_TEXT = "……嗯。我在。"

#: 固定短句 skip 的日志证据（自证输出里贴这几行）。
EXPECTED_SKIP_LOG_HINT = "SKIP at check1"


# --------------------------------------------------------------------------- #
# 解释器断言（和 S4 一样：不许系统 3.9 / DSH 解释器跑）
# --------------------------------------------------------------------------- #
def assert_project_venv() -> None:
    exe = Path(sys.executable).resolve()
    expected = Path(__file__).resolve().parents[3] / ".venv"
    override = Path(__import__("os").environ.get("BANDORIPET_VENV") or expected)
    try:
        exe.relative_to(override.resolve())
        return
    except ValueError:
        pass
    print("S3b 自证必须用项目 venv 的 Python（D-003 同款）。")
    print(f"  当前解释器：{exe}")
    print(f"  期望在：    {override.resolve()}")
    print(f"  正确跑法：  & \"{override.resolve() / 'Scripts' / 'python.exe'}\" -m host.voice.selfcheck_s3b --all")
    raise SystemExit(2)


# --------------------------------------------------------------------------- #
# 假音频
# --------------------------------------------------------------------------- #
def make_tone(seconds: float, *, rate: int = SAMPLE_RATE, freq: float = TONE_FREQ,
              amp: float = TONE_AMP) -> np.ndarray:
    t = np.arange(max(0, int(round(seconds * rate))), dtype=np.float32) / float(rate)
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def make_silence(seconds: float, *, rate: int = SAMPLE_RATE) -> np.ndarray:
    return np.zeros(max(0, int(round(seconds * rate))), dtype=np.float32)


def pattern_to_audio(
    pattern: Iterable[tuple[str, float]] = DEMO_PATTERN,
    *,
    rate: int = SAMPLE_RATE,
) -> tuple[np.ndarray, float, list[tuple[float, float]]]:
    """``pattern`` → (音频, 总时长, 静音窗口列表)。"""
    pieces: list[np.ndarray] = []
    silence_windows: list[tuple[float, float]] = []
    cursor = 0.0
    for kind, seconds in pattern:
        seconds = max(0.0, float(seconds))
        if kind == "tone":
            pieces.append(make_tone(seconds, rate=rate))
        else:
            pieces.append(make_silence(seconds, rate=rate))
            silence_windows.append((cursor, cursor + seconds))
        cursor += seconds
    audio = np.concatenate(pieces) if pieces else make_silence(0.2, rate=rate)
    return audio, cursor, silence_windows


def audio_to_wav_bytes(audio: np.ndarray, *, rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.asarray(audio, dtype=np.float32), rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 假 GSV 服务（只在自证里；实现 api_v2 的 4 个端点）
# --------------------------------------------------------------------------- #
class _FakeGsvHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> "FakeGsvServer":
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt: str, *args: Any) -> None:          # noqa: N802 —— 压掉 http 日志
        log.debug("[fake-gsv] " + fmt, *args)

    # -- 响应工具 ---------------------------------------------------------
    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    # -- 路由 -------------------------------------------------------------
    def do_GET(self) -> None:                                     # noqa: N802
        path = self.path.split("?", 1)[0]
        fake = self.fake
        with fake.lock:
            fake.get_paths.append(path)
        if path in ("/set_gpt_weights", "/set_sovits_weights", "/set_refer_audio"):
            with fake.lock:
                fake.weight_calls.append(path)
            self._send_json(200, {"message": "success"})
            return
        self._send_json(404, {"message": "not found"})

    def do_POST(self) -> None:                                    # noqa: N802
        path = self.path.split("?", 1)[0]
        fake = self.fake
        if path != "/tts":
            self._send_json(404, {"message": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            payload = {"_raw": raw[:200].decode("utf-8", "replace")}
        if not isinstance(payload, dict):
            payload = {"_payload": payload}
        with fake.lock:
            fake.tts_requests.append(payload)
            fake.tts_payloads.append(dict(payload))
        if fake.mode == "weights_error":
            self._send_json(400, {"message": "GPT weights are not loaded. Please set GPT/SoVITS weights first."})
            return
        if fake.mode == "ref_error":
            self._send_json(400, {"message": "ref_audio_path not found: D:/__missing__/ref.mp3"})
            return
        if fake.mode == "no_audio":
            self._send_json(200, {"message": "internal inference error: empty audio"})
            return
        wav = fake.wav_bytes
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(wav)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.flush()
            if fake.mode == "slow":
                chunk = max(1, len(wav) // max(1, fake.chunk_count))
                for offset in range(0, len(wav), chunk):
                    if fake.server_stop.is_set():
                        break
                    self.wfile.write(wav[offset:offset + chunk])
                    self.wfile.flush()
                    with fake.lock:
                        fake.chunks_sent += 1
                    fake.first_chunk_sent.set()
                    time.sleep(fake.chunk_delay_s)
            else:
                self.wfile.write(wav)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
            with fake.lock:
                fake.closed_early = True
                fake.closed_early_at = time.perf_counter()


class FakeGsvServer(ThreadingHTTPServer):
    """假 GSV 服务：固定 wav + 可配置故障模式（**只给自证/单测用**）。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        *,
        mode: str = "ok",
        pattern: tuple[tuple[str, float], ...] = DEMO_PATTERN,
        chunk_delay_s: float = 0.08,
        chunk_count: int = 20,
        host: str = "127.0.0.1",
    ) -> None:
        super().__init__((host, 0), _FakeGsvHandler)
        if mode not in ("ok", "weights_error", "ref_error", "no_audio", "slow"):
            raise ValueError(f"unknown fake mode: {mode!r}")
        self.mode = mode
        self.chunk_delay_s = float(chunk_delay_s)
        self.chunk_count = int(chunk_count)
        audio, duration, silence_windows = pattern_to_audio(pattern)
        self.wav_bytes = audio_to_wav_bytes(audio)
        self.wav_duration_s = duration
        self.silence_windows = silence_windows
        self.lock = threading.Lock()
        self.get_paths: list[str] = []
        self.weight_calls: list[str] = []
        self.tts_requests: list[dict[str, Any]] = []
        self.tts_payloads: list[dict[str, Any]] = []
        self.chunks_sent = 0
        self.closed_early = False
        self.closed_early_at = 0.0
        self.first_chunk_sent = threading.Event()
        self.server_stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- 生命周期 ---------------------------------------------------------
    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        return f"http://{host}:{port}"

    def start(self) -> "FakeGsvServer":
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self.serve_forever, name="fake-gsv-server", daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self.server_stop.set()
        with contextlib.suppress(Exception):
            self.shutdown()
        with contextlib.suppress(Exception):
            self.server_close()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def handle_error(self, request: Any, client_address: Any) -> None:
        """压掉「客户端打断了 HTTP 连接」这类预期内的噪音（打断自证本来就要断连）。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)

    def __enter__(self) -> "FakeGsvServer":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- 诊断 -------------------------------------------------------------
    def tts_count(self) -> int:
        with self.lock:
            return len(self.tts_requests)

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return {
                "mode": self.mode,
                "tts_requests": len(self.tts_requests),
                "weight_calls": list(self.weight_calls),
                "chunks_sent": self.chunks_sent,
                "closed_early": self.closed_early,
                "wav_duration_s": self.wav_duration_s,
            }


# --------------------------------------------------------------------------- #
# 自证用的假翻译器 / 事件记录器 / 配置
# --------------------------------------------------------------------------- #
class FakeTranslator:
    """假翻译器：记录调用次数与输入，返回固定日语（**只证明链路与「跳过在翻译前」**）。"""

    name = "fake-translator(selfcheck)"

    def __init__(self, output: str = "あ、あの……きょうも、おつかれさま、でした……") -> None:
        self.output = output
        self.calls: list[str] = []
        self.lock = threading.Lock()

    @property
    def available(self) -> bool:
        return True

    def translate(self, text: str, *, timeout_s: float | None = None) -> str:
        with self.lock:
            self.calls.append(str(text))
        return self.output

    def status_text(self) -> str:
        return "假翻译器（自证用，不联网）"


class RecordingListener:
    """收集 ``SpeakStart/LipFrame/SpeakEnd`` 事件（带墙钟时间，量打断时延用）。"""

    def __init__(self) -> None:
        self.events: list[Any] = []
        self.times: list[float] = []
        self.lock = threading.Lock()

    def __call__(self, event: Any) -> None:
        with self.lock:
            self.events.append(event)
            self.times.append(time.perf_counter())

    # -- 查询 -------------------------------------------------------------
    def of(self, cls: type) -> list[Any]:
        with self.lock:
            return [event for event in self.events if isinstance(event, cls)]

    def timed(self, cls: type) -> list[tuple[float, Any]]:
        with self.lock:
            return [
                (stamp, event)
                for stamp, event in zip(self.times, self.events)
                if isinstance(event, cls)
            ]

    def last_frame_time(self) -> float:
        frames = self.timed(LipFrame)
        return frames[-1][0] if frames else 0.0


class FakeCfg:
    """最小配置对象（``GsvSpeakBackend`` 只用到 ``cfg.get(dotted, default)``）。"""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self._data = data or {}

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


# --------------------------------------------------------------------------- #
# 构造真实/假客户端与后端
# --------------------------------------------------------------------------- #
def real_voice_profile() -> gsv_mod.VoiceProfile:
    return gsv_mod.load_voice_profile()


def fake_profile(
    endpoint: str,
    *,
    ref_missing: bool = False,
    weights_missing: bool = False,
) -> gsv_mod.VoiceProfile:
    """把真实音色配置的 endpoint 换成本地假服务（只改内存副本，不碰 resources）。"""
    kwargs: dict[str, Any] = {"api_base": endpoint}
    if ref_missing:
        kwargs["ref_audio"] = Path("D:/__s3b_missing__/ref.mp3")
    if weights_missing:
        kwargs["gpt_weights"] = Path("D:/__s3b_missing__/fake.ckpt")
    return replace(real_voice_profile(), **kwargs)


def make_fake_client(
    server: FakeGsvServer,
    *,
    ref_missing: bool = False,
    weights_missing: bool = False,
    timeout_s: float = 10.0,
) -> gsv_mod.GsvClient:
    return gsv_mod.GsvClient(
        profile=fake_profile(
            server.base_url, ref_missing=ref_missing, weights_missing=weights_missing,
        ),
        timeout_s=timeout_s,
        probe_cache_s=0.0,                     # 自证要每次真探
    )


def make_player(*, realtime: bool = False, real_audio: bool = False) -> player_mod.Player:
    """自证用 player：默认 **null sink**（不写设备，口型/时基照常）；``real_audio=True`` 才真放。"""
    return player_mod.Player(mute=not real_audio, realtime=realtime)


def make_fake_backend(
    server: FakeGsvServer | None,
    *,
    translator: Any = None,
    player: player_mod.Player | None = None,
    min_chars: int = 4,
    warmup: bool = False,
    endpoint: str | None = None,
    real_audio: bool = False,
) -> service_speak.GsvSpeakBackend:
    if server is not None:
        client = make_fake_client(server)
    else:
        client = gsv_mod.GsvClient(
            profile=fake_profile(endpoint or "http://127.0.0.1:1"),
            timeout_s=3.0,
            probe_cache_s=0.0,
        )
    return service_speak.GsvSpeakBackend(
        FakeCfg({"models": {"active_character": "mashiro"}, "tts": {"min_chars": min_chars}}),
        client=client,
        translator=translator if translator is not None else FakeTranslator(),
        player=player or make_player(realtime=False, real_audio=real_audio),
        warmup=warmup,
    )


# --------------------------------------------------------------------------- #
# 报告器
# --------------------------------------------------------------------------- #
class Report:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}", flush=True)
        if detail:
            print(f"        {detail}", flush=True)
        return bool(ok)

    def info(self, text: str) -> None:
        print(f"        {text}", flush=True)

    def summary(self, banner: str) -> int:
        failed = [name for name, ok, _ in self.results if not ok]
        print("-" * 78, flush=True)
        if failed:
            print(f"S3b selfcheck: {len(self.results) - len(failed)}/{len(self.results)} PASS，"
                  f"{len(failed)} FAIL：{failed}", flush=True)
            return 1
        print(f"S3b selfcheck: ALL PASS（{len(self.results)}/{len(self.results)}）· {banner}", flush=True)
        return 0


def header(title: str) -> None:
    print("", flush=True)
    print("=" * 78, flush=True)
    print(title, flush=True)
    print("=" * 78, flush=True)


# --------------------------------------------------------------------------- #
# ① --probe：三种具体错
# --------------------------------------------------------------------------- #
def check_probe(report: Report, *, real_probe: gsv_mod.ProbeResult | None = None) -> None:
    header("自证 1 · --probe：「服务未起 / 权重未设 / 参考音频缺失」三种具体错")

    if real_probe is not None:
        report.info(f"真实服务 9880：kind={real_probe.kind} / {real_probe.message}（{real_probe.elapsed_s:.2f} s）")

    # ① 服务未起（连一个没人监听的端口）
    down = gsv_mod.GsvClient(profile=fake_profile("http://127.0.0.1:1"), timeout_s=3.0,
                             probe_cache_s=0.0)
    down_result = down.probe(deep=False, force=True)
    down.close()
    report.check("① 服务未起", down_result.kind == "service_down",
                 f"kind={down_result.kind} / {down_result.message}")

    # ② 权重未设（假服务活着，但 /tts 报「权重未加载」）
    with FakeGsvServer(mode="weights_error") as fake:
        client = make_fake_client(fake)
        weights_result = client.probe(deep=True, force=True)
        client.close()
        report.check("② 权重未设", weights_result.kind == "weights_unset",
                     f"kind={weights_result.kind} / {weights_result.message}")

    # ③ 参考音频缺失（本地 ref_audio 指向不存在的文件）
    with FakeGsvServer(mode="ok") as fake:
        client = make_fake_client(fake, ref_missing=True)
        ref_result = client.probe(deep=False, force=True)
        client.close()
        report.check("③ 参考音频缺失", ref_result.kind == "ref_audio_missing",
                     f"kind={ref_result.kind} / {ref_result.message}")

    # 附加：prepare() 也要能分别报出来（TtsBackend.prepare 的 docstring 要求）
    print("  -- prepare() 的问题列表 --", flush=True)
    backend = make_fake_backend(None, endpoint="http://127.0.0.1:1")
    issues = asyncio.run(backend.prepare())
    backend._shutdown()
    report.check("prepare() 报「服务未起」", any("服务未起" in s for s in issues),
                 f"issues={issues}")

    with FakeGsvServer(mode="weights_error") as fake:
        backend = make_fake_backend(fake, warmup=True)
        issues = asyncio.run(backend.prepare())
        backend._shutdown()
        report.check("prepare() 报「权重未设」", any("权重未设" in s for s in issues),
                     f"issues={issues}")

    with FakeGsvServer(mode="ok") as fake:
        backend = service_speak.GsvSpeakBackend(
            FakeCfg({"models": {"active_character": "mashiro"}}),
            client=make_fake_client(fake, ref_missing=True),
            translator=FakeTranslator(),
            player=make_player(realtime=False),
            warmup=False,
        )
        issues = asyncio.run(backend.prepare())
        backend._shutdown()
        report.check("prepare() 报「参考音频缺失」", any("参考音频缺失" in s for s in issues),
                     f"issues={issues}")


# --------------------------------------------------------------------------- #
# ② --speak：跳过发生在翻译之前
# --------------------------------------------------------------------------- #
def check_speak(report: Report, text: str = DEFAULT_SKIP_TEXT) -> None:
    header(f"自证 2 · --speak {text!r}：证明跳过发生在翻译之前（不翻译、不合成）")

    with FakeGsvServer(mode="ok") as fake:
        translator = FakeTranslator()
        listener = RecordingListener()
        backend = make_fake_backend(fake, translator=translator)
        backend.subscribe(listener)
        print(f"  → speak({text!r})", flush=True)
        asyncio.run(backend.speak(SpeakRequest(text=text, lang="ja")))
        starts = listener.of(SpeakStart)
        frames = listener.of(LipFrame)
        ends = listener.of(SpeakEnd)
        decision = backend.stats["last_decision"]
        report.check("跳过发生在翻译之前：translator_calls = 0",
                     len(translator.calls) == 0, f"translator_calls={len(translator.calls)}")
        report.check("跳过发生在合成之前：GSV /tts 请求 = 0",
                     fake.tts_count() == 0, f"gsv_tts_requests={fake.tts_count()}")
        report.check("没有出声：无 SpeakStart / LipFrame",
                     not starts and not frames, f"starts={len(starts)} frames={len(frames)}")
        report.check("skip 阶段 = check1（该不该出声）",
                     decision.get("stage") == "check1" and decision.get("should_speak") is False,
                     f"decision={decision} reason={backend.stats['last_skip_reason']}")
        report.info(f"SpeakEnd={len(ends)}（跳过的句子不发声，也不发说话事件）")
        backend._shutdown()

    # 反向：正常句子应当完整走通 翻译 → 合成 → 播放 → 事件
    print("  -- 反向对照：正常句子应完整走通 --", flush=True)
    with FakeGsvServer(mode="ok") as fake:
        translator = FakeTranslator()
        listener = RecordingListener()
        backend = make_fake_backend(fake, translator=translator)
        backend.subscribe(listener)
        normal_text = "今天也辛苦了，早点休息吧。"
        print(f"  → speak({normal_text!r})", flush=True)
        asyncio.run(backend.speak(SpeakRequest(text=normal_text, lang="ja")))
        starts = listener.of(SpeakStart)
        frames = listener.of(LipFrame)
        ends = listener.of(SpeakEnd)
        ok_chain = (
            len(translator.calls) == 1
            and fake.tts_count() == 1
            and len(starts) == 1
            and len(frames) > 0
            and len(ends) == 1
        )
        report.check("正常句：翻译 1 次 + 合成 1 次 + SpeakStart/LipFrame/SpeakEnd 齐",
                     ok_chain,
                     f"translator_calls={len(translator.calls)} gsv_tts={fake.tts_count()} "
                     f"starts={len(starts)} frames={len(frames)} ends={len(ends)} "
                     f"interrupted={ends[0].interrupted if ends else None}")
        # 20 参数自证
        payload = fake.tts_payloads[-1] if fake.tts_payloads else {}
        report.check("POST /tts 的 20 个参数齐全",
                     len(payload) == len(gsv_mod.TTS_PARAM_KEYS)
                     and set(payload) == set(gsv_mod.TTS_PARAM_KEYS),
                     f"参数个数={len(payload)} 文本={payload.get('text')!r} "
                     f"text_lang={payload.get('text_lang')} media_type={payload.get('media_type')} "
                     f"speed_factor={payload.get('speed_factor')} repetition_penalty={payload.get('repetition_penalty')}")
        backend._shutdown()


# --------------------------------------------------------------------------- #
# ③ --latency：30 字首音时延
# --------------------------------------------------------------------------- #
#: 30 个字符左右的日语句（真实模式下不走翻译，只量「GSV 合成 → 首音」）。
LATENCY_TEXT = "あの、きょうは、とても、たのしかったですね……ありがとう"
#: 分句上限内的句子（日语 ≤25 字）：这才是**真实逐句**的合成量（S4 会先分句）。
LATENCY_TEXT_JA_LIMIT = "きょうは、とても、たのしかったですね……ありがとう"


def _latency_rows(report: Report, backend: service_speak.GsvSpeakBackend, *, label: str,
                  text: str, rounds: int = 3, budget_ms: float = 1500.0,
                  enforce: bool = True) -> list[float]:
    rows: list[float] = []
    print(f"  [{label}] 文本 {len(text)} 字：{text}", flush=True)
    print("  round | 合成(ms) | 首音(ms) | 预算(ms)", flush=True)
    for index in range(rounds):
        asyncio.run(backend.speak(SpeakRequest(text=text, lang="ja")))
        synth_ms = float(backend.stats["last_synth_ms"])
        first_ms = float(backend.stats["last_first_audio_ms"])
        rows.append(first_ms)
        print(f"    {index + 1:2d}  | {synth_ms:8.0f} | {first_ms:8.0f} | {budget_ms:8.0f}", flush=True)
    worst = max(rows) if rows else float("inf")
    avg = sum(rows) / len(rows) if rows else float("inf")
    if enforce:
        # 卡里的指标是「首音时延表（目标 < 1.5 s）」：按多轮平均判，最差值单独贴出来
        report.check(f"{label}：首音均值 {avg:.0f} ms < {budget_ms:.0f} ms"
                     f"（最差 {worst:.0f} ms）",
                     avg < budget_ms, f"rows_ms={[round(v) for v in rows]}")
    else:
        report.info(f"{label}：首音均值 {avg:.0f} ms / 最差 {worst:.0f} ms"
                    f"（预算 {budget_ms:.0f} ms；仅参考，不计 PASS/FAIL）rows_ms={[round(v) for v in rows]}")
    return rows


def check_latency(report: Report, *, real: bool) -> None:
    header(f"自证 3 · --latency：30 字句首音时延（{'真实 GSV 9880' if real else '假 GSV 服务'}）")
    if not real:
        report.info("【假服务】合成是假的：只证明「分句→翻译→合成→首音」的计时口径；真实首音用 --latency --real")
        with FakeGsvServer(mode="ok") as fake:
            translator = FakeTranslator()
            backend = make_fake_backend(
                fake, translator=translator,
                player=make_player(realtime=False),
            )
            backend.subscribe(RecordingListener())
            _latency_rows(report, backend, label="假服务（链路自证）", text=LATENCY_TEXT)
            backend._shutdown()
        return

    client = gsv_mod.GsvClient()
    backend = service_speak.GsvSpeakBackend(
        FakeCfg({"models": {"active_character": "mashiro"}, "tts": {"min_chars": 4}}),
        client=client,
        translator=FakeTranslator(),          # 日语文本不需要翻译，这里只占位
        player=make_player(realtime=False),   # 首音测量不需要出声 → null sink
        warmup=True,
    )
    backend.subscribe(RecordingListener())
    issues = asyncio.run(backend.prepare())
    if issues:
        report.info(f"prepare() issues：{issues}")
    else:
        report.info(f"prepare() 就绪（权重已设 + 预热合成 {backend._warmup_ms:.0f} ms；"
                    f"之后每次 speak 只含单句合成）")
    _latency_rows(report, backend, label="真实 GSV · 30 字级", text=LATENCY_TEXT)
    report.info("（注：S4 会先按分句上限切句——日语 ≤25 字、中文 ≤30 字——所以真实逐句更接近下面这行；"
                "本行只作参考，30 字级那行才是卡里的验收项）")
    _latency_rows(report, backend, label="真实 GSV · 分句上限内（25 字级）",
                  text=LATENCY_TEXT_JA_LIMIT, enforce=False)
    backend._shutdown()


# --------------------------------------------------------------------------- #
# ④ --lip-dump：at=实际播放位置（非 seq/30）+ peak-hold 形状 + form 差异 + 静音/闭口 + 契约
# --------------------------------------------------------------------------- #
LIP_DUMP_TEXT = "あいうえおまみむめも"


def _print_lip_table(frames: list[LipFrame], limit: int = 14) -> None:
    print("  seq |    at(s) |  Δat(ms) | level | form ", flush=True)
    for index, frame in enumerate(frames[:limit]):
        if index == 0:
            print(f"  {frame.seq:3d} | {frame.at:7.4f} |        - | {frame.level:.3f} | {frame.form:+.2f}",
                  flush=True)
        else:
            prev = float(frames[index - 1].at)
            print(f"  {frame.seq:3d} | {frame.at:7.4f} | {(float(frame.at) - prev) * 1000:8.1f} | "
                  f"{frame.level:.3f} | {frame.form:+.2f}", flush=True)
    if len(frames) > limit:
        print("   ...", flush=True)
        start = max(limit, len(frames) - 6)
        for index in range(start, len(frames)):
            frame = frames[index]
            if index == 0:
                delta = "       -"
            else:
                delta = f"{(float(frame.at) - float(frames[index - 1].at)) * 1000:8.1f}"
            print(f"  {frame.seq:3d} | {frame.at:7.4f} | {delta} | {frame.level:.3f} | "
                  f"{frame.form:+.2f}", flush=True)


def check_lip_dump(report: Report, *, real_audio: bool = False) -> None:
    header("自证 4 · --lip-dump：移植 BandoriPet 口型（抬升即时 / ~100ms 衰减 / aa·iy·uw form / at=实际播放位置）")
    mode = "真实设备（--real-audio）" if real_audio else "null sink（静音开关缺省；口型/时基照常）"
    report.info(f"音频输出：{mode}")
    pattern = (("tone", 0.4), ("silence", 0.5), ("tone", 0.4))     # 1.3 s；静音窗口 (0.4, 0.9)
    language = "japanese"
    with FakeGsvServer(mode="ok", pattern=pattern) as fake:
        listener = RecordingListener()
        backend = make_fake_backend(
            fake, player=make_player(realtime=True, real_audio=real_audio),
        )
        backend.subscribe(listener)
        started = time.perf_counter()
        asyncio.run(backend.speak(SpeakRequest(text=LIP_DUMP_TEXT, lang="ja")))
        wall_s = time.perf_counter() - started
        frames = listener.of(LipFrame)
        backend._shutdown()

    if not frames:
        report.check("有口型帧", False, "LipFrame 数量 = 0")
        return

    ats = [float(frame.at) for frame in frames]
    seqs = [int(frame.seq) for frame in frames]
    diffs = [b - a for a, b in zip(ats, ats[1:])]
    print(f"  播放墙钟 {wall_s:.2f} s；共 {len(frames)} 帧（移植版：33 ms 定时发帧）", flush=True)
    _print_lip_table(frames)

    # 1) at = 实际播放位置（不许 seq/30 名义推进；首帧不早发；无 200ms 空档）
    nominal = [index / viseme.FPS for index in range(len(frames))]
    off_nominal = sum(1 for at, nom in zip(ats, nominal) if abs(at - nom) > 1e-4)
    report.check("首帧 at 来自实际播放位置（>0，不许名义 0）",
                 0.0 < ats[0] < 0.2, f"first_at={ats[0]:.4f}s（回调产出后的位置）")
    report.check("at 同句单调递增（不倒退）", all(b > a for a, b in zip(ats, ats[1:])),
                 f"first={ats[0]:.4f} last={ats[-1]:.4f} frames={len(ats)}")
    med = sorted(diffs)[len(diffs) // 2] if diffs else 0.0
    report.check("at 相邻差值 ≈ 33 ms（真实播放节奏，非 seq/30）",
                 min(diffs) > 0.0 and max(diffs) < 0.055 and abs(med - 1 / viseme.FPS) < 0.012,
                 f"Δat min={min(diffs) * 1000:.1f} / med={med * 1000:.1f} / max={max(diffs) * 1000:.1f} ms"
                 f"（验收：max 不得超 ~50 ms）")
    report.check("seq0→seq1 间隔 < 60 ms（不许 200ms+ 空档）",
                 diffs[0] < 0.06, f"seq0→seq1 = {diffs[0] * 1000:.1f} ms")
    report.check("at 不是 seq/30 名义时间（多数帧偏离名义值）",
                 off_nominal >= max(1, len(frames) // 2),
                 f"{off_nominal}/{len(frames)} 帧偏离 seq/30")
    report.check("seq 从 0 连续（句内帧号）", seqs == list(range(len(seqs))),
                 f"seq={seqs[0]}..{seqs[-1]}，共 {len(seqs)} 帧")

    # 2) 抬升即时（原 _emit_level / _audio_callback）：第一帧就该有较大开口
    first_opens = [float(frame.level) for frame in frames[:3]]
    report.check("抬升即时：首帧 mouth_open 就 ≥ 0.3（不是从 0 缓慢爬）",
                 bool(first_opens) and max(first_opens) >= 0.3,
                 f"前 3 帧 mouth_open={first_opens}")

    # 3) 收尾衰减（原 _emit_level 播完判定）：音频结束后 level ×0.55 递减，~100ms 后很小，最后 (0,0)
    duration = fake.wav_duration_s
    tail = [frame for frame in frames if float(frame.at) > duration + 0.01]
    tail_opens = [float(frame.level) for frame in tail]
    decaying = all(b <= a + 1e-9 for a, b in zip(tail_opens, tail_opens[1:]))
    report.check("收尾 ~100 ms 衰减：音频结束后 mouth_open 单调递减（×0.55/帧）",
                 len(tail_opens) >= 3 and decaying and tail_opens[0] > tail_opens[2],
                 f"audio_end 后帧数={len(tail_opens)} opens={[round(v, 4) for v in tail_opens[:6]]}")
    at_100ms = [float(frame.level) for frame in tail
                if float(frame.at) >= duration + 0.09]
    report.check("收尾 ~100 ms 后 mouth_open 已很小（≤0.02）",
                 bool(at_100ms) and max(at_100ms) <= 0.02,
                 f"100ms 后 max_open={max(at_100ms) if at_100ms else None}")
    report.check("收尾最后一帧 = (0.0, 0.0)（原 mouth_pose_changed.emit(0,0)）",
                 frames[-1].level == 0.0 and frames[-1].form == 0.0,
                 f"last=({frames[-1].level}, {frames[-1].form})")

    # 4) 按移植版 viseme 队列分配（原 _allocate_chunk_visemes）给每帧分类
    frame_count = int(round(duration * SAMPLE_RATE))
    allocated = viseme.allocate_visemes(LIP_DUMP_TEXT, frame_count, SAMPLE_RATE, language)
    pose_open = {entry[0]: entry[1] for entry in allocated}
    pose_form = {entry[0]: entry[2] for entry in allocated}

    def pose_at(frame: LipFrame) -> tuple[float, float]:
        index = min(frame_count - 1, max(0, int(float(frame.at) * SAMPLE_RATE)))
        for end_frame, open_value, form_value in allocated:
            if index < end_frame:
                return open_value, form_value
        return allocated[-1][1], allocated[-1][2]

    per_pose: dict[str, list[LipFrame]] = {}
    for frame in frames:
        open_value, form_value = pose_at(frame)
        per_pose.setdefault(viseme.pose_name(open_value, form_value), []).append(frame)

    def _forms(name: str) -> list[float]:
        return [float(frame.form) for frame in per_pose.get(name, [])]

    aa_forms, iy_forms, uw_forms = _forms("aa"), _forms("iy"), _forms("uw")
    report.check("aa/iy/uw 三种 form 差异可辨（目标 0.00 / +0.82 / -1.00）",
                 aa_forms and iy_forms and uw_forms
                 and abs(max(aa_forms) - 0.0) < 0.05
                 and abs(max(iy_forms) - 0.82) < 0.05
                 and abs(min(uw_forms) - (-1.0)) < 0.05,
                 f"aa={max(aa_forms) if aa_forms else None} "
                 f"iy={max(iy_forms) if iy_forms else None} "
                 f"uw={min(uw_forms) if uw_forms else None}（原 _VISEME_POSES）")

    # 5) 闭口音（原 _emit_level）：min(level*0.2, 0.04) —— ≤0.04 但**非恒零、随音量微动**
    mbp_opens = [float(frame.level) for frame in per_pose.get("mbp", [])]
    positive = [value for value in mbp_opens if value > 0.0]
    report.check("闭口音 level ≤ 0.04 且非恒零（随音量微动）",
                 bool(mbp_opens) and max(mbp_opens) <= 0.04
                 and len({round(value, 5) for value in positive}) >= 2,
                 f"mbp 帧数={len(mbp_opens)} max={max(mbp_opens) if mbp_opens else None} "
                 f"非零取值={sorted({round(v, 4) for v in positive})[:6]}")

    # 6) 文本兜底：viseme 队列空/未就绪 → neutral=(0.24,0.0)，仍由音频驱动
    state = viseme.LipSyncState()
    state.begin_chunk(SAMPLE_RATE, SAMPLE_RATE, "", "")
    state.feed_audio(np.full(int(SAMPLE_RATE * 0.03), 0.2, dtype=np.float32))
    fallback = state.emit_level()
    report.check("文本兜底：viseme 空但音频有能量 → mouth_open>0 且 form=0（neutral）",
                 fallback.mouth_open > 0.1 and fallback.mouth_form == 0.0,
                 f"mouth_open={fallback.mouth_open:.3f} mouth_form={fallback.mouth_form:.3f}")

    # 7) 用 contracts.pet_lip 构造 pet.lip（不手写 dict），并过契约校验 + 往返
    envelopes = [service_speak.lip_envelope("mashiro", frame) for frame in frames[:5]]
    problems = [problem for envelope in envelopes for problem in contracts.validate(envelope)]
    roundtrip = contracts.Envelope.from_line(envelopes[0].to_line())
    report.check("pet.lip 用 contracts.pet_lip 构造、过 validate()、可往返",
                 not problems
                 and roundtrip.type == "pet.lip"
                 and roundtrip.payload.get("at") == round(frames[0].at, 4)
                 and roundtrip.payload.get("seq") == frames[0].seq,
                 f"problems={problems} 样例={envelopes[0].to_line().decode().strip()}")


# --------------------------------------------------------------------------- #
# ⑤ --abort：播放中打断 < 300 ms + HTTP 被 close
# --------------------------------------------------------------------------- #
def check_playback_abort(report: Report) -> None:
    header("自证 5a · --abort（播放中）：< 300 ms 静音 + SpeakEnd.interrupted")

    async def scenario() -> dict[str, Any]:
        with FakeGsvServer(mode="ok", pattern=(("tone", 4.0),)) as fake:
            listener = RecordingListener()
            backend = make_fake_backend(
                fake,
                player=make_player(realtime=True),
            )
            backend.subscribe(listener)
            task = asyncio.create_task(backend.speak(SpeakRequest(text="あ" * 10)))
            deadline = time.monotonic() + 5.0
            while not listener.of(LipFrame) and time.monotonic() < deadline:
                await asyncio.sleep(0.005)
            await asyncio.sleep(0.25)                 # 播放中
            frames_before = len(listener.of(LipFrame))
            abort_at = time.perf_counter()
            await backend.abort(reason="selfcheck: 播放中打断")
            await asyncio.wait_for(task, timeout=2.0)
            return_ms = (time.perf_counter() - abort_at) * 1000.0
            await asyncio.sleep(0.2)                  # 观察是否还有帧
            frames_after = len(listener.of(LipFrame))
            last_frame_at = listener.last_frame_time()
            ends = listener.of(SpeakEnd)
            result = {
                "frames_before": frames_before,
                "frames_after": frames_after,
                "return_ms": return_ms,
                # 打断时可能已经比最后一帧晚（30 Hz 的正常间隔）→ 静音时延记 0
                "silence_ms": max(0.0, (last_frame_at - abort_at) * 1000.0) if last_frame_at else 0.0,
                "interrupted": bool(ends and ends[-1].interrupted),
                "played_s": ends[-1].played_s if ends else None,
                "fake": fake.summary(),
            }
            backend._shutdown()
            return result

    result = asyncio.run(scenario())
    report.info(f"打断前已发 {result['frames_before']} 帧；打断后 200 ms 内新增 "
                f"{result['frames_after'] - result['frames_before']} 帧")
    report.check("打断后 300 ms 内静音（无新口型帧，最后一帧 ≤ abort+300 ms）",
                 result["silence_ms"] < 300.0
                 and result["frames_after"] == result["frames_before"],
                 f"abort → 最后口型帧 = {result['silence_ms']:.1f} ms；"
                 f"打断后新增帧 = {result['frames_after'] - result['frames_before']}")
    report.check("speak() 300 ms 内返回（不抛）", result["return_ms"] < 300.0,
                 f"abort → speak 返回 = {result['return_ms']:.1f} ms")
    report.check("SpeakEnd.interrupted = True", result["interrupted"],
                 f"played_s={result['played_s']}")


def check_http_abort(report: Report) -> None:
    header("自证 5b · --abort（合成中）：close 未完成的 HTTP 响应（防挂死/连接泄漏）")

    async def scenario() -> dict[str, Any]:
        with FakeGsvServer(mode="slow", pattern=(("tone", 10.0),), chunk_delay_s=0.08) as fake:
            listener = RecordingListener()
            backend = make_fake_backend(
                fake,
                player=make_player(realtime=True),
            )
            backend.subscribe(listener)
            threads_before = threading.active_count()
            task = asyncio.create_task(backend.speak(SpeakRequest(text="あ" * 20)))
            got_chunk = await asyncio.get_running_loop().run_in_executor(
                None, fake.first_chunk_sent.wait, 5.0
            )
            abort_at = time.perf_counter()
            await backend.abort(reason="selfcheck: 合成中打断")
            await asyncio.wait_for(task, timeout=2.0)
            return_ms = (time.perf_counter() - abort_at) * 1000.0
            # 给读线程/假服务一点时间发现连接被关
            await asyncio.sleep(0.4)
            frames = listener.of(LipFrame)
            ends = listener.of(SpeakEnd)
            result = {
                "got_chunk": bool(got_chunk),
                "return_ms": return_ms,
                "closed_early": fake.closed_early,
                "chunks_sent": fake.chunks_sent,
                "frames": len(frames),
                "speak_ends": len(ends),
                "http_closed": fake.summary(),
                "threads_before": threads_before,
                "threads_after": threading.active_count(),
            }
            backend._shutdown()
            return result

    result = asyncio.run(scenario())
    report.info(f"假服务已发出 {result['chunks_sent']} 个 body 分片（慢流）后被打断")
    report.check("合成阶段 speak() 300 ms 内返回（不挂死）", result["return_ms"] < 300.0,
                 f"abort → speak 返回 = {result['return_ms']:.1f} ms")
    report.check("未完成的 HTTP 响应被 close（假服务端看到断连）", bool(result["closed_early"]),
                 f"closed_early={result['closed_early']}（服务端写 body 时 BrokenPipe）")
    report.check("合成被打断 → 没有开始播放（无 LipFrame/SpeakEnd）",
                 result["frames"] == 0 and result["speak_ends"] == 0,
                 f"frames={result['frames']} SpeakEnd={result['speak_ends']}")
    report.info(f"线程数 before={result['threads_before']} after={result['threads_after']}"
                "（+1 可能是线程池/假服务收尾，属正常）")


def check_abort(report: Report) -> None:
    check_playback_abort(report)
    check_http_abort(report)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def _probe_real() -> gsv_mod.ProbeResult | None:
    try:
        client = gsv_mod.GsvClient(timeout_s=20.0)
    except Exception as exc:                                       # noqa: BLE001
        log.warning("读取音色配置失败：%s", exc)
        return None
    try:
        return client.probe(deep=False, force=True)
    finally:
        client.close()


def main(argv: list[str] | None = None) -> int:
    assert_project_venv()
    parser = argparse.ArgumentParser(
        description="S3b「说」自证：假 GSV 服务覆盖全链路；真实服务用 --real",
    )
    parser.add_argument("--probe", action="store_true", help="三种具体错（服务未起/权重未设/参考音频缺失）")
    parser.add_argument("--speak", nargs="?", const=DEFAULT_SKIP_TEXT, default=None,
                        help="证明固定短句跳过发生在翻译之前（默认「……嗯。我在。」）")
    parser.add_argument("--latency", action="store_true", help="30 字句首音时延表（--real 用真实 GSV）")
    parser.add_argument("--lip-dump", action="store_true", dest="lip_dump",
                        help="口型帧 at/level/form 序列 + 契约")
    parser.add_argument("--abort", action="store_true", help="播放中打断 + 合成中 close HTTP")
    parser.add_argument("--all", action="store_true", help="全部跑")
    parser.add_argument("--real", action="store_true", help="首音用真实 9880 服务（服务未起则失败退出）")
    parser.add_argument("--real-audio", action="store_true", dest="real_audio",
                        help="真的写入音频设备（默认 null sink：口型/时基照常但不出声）")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-5s %(name)-16s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    for noisy in ("http.server", "urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    print(f"解释器：{sys.executable}", flush=True)
    print(f"tts_text.normalize_for_tts 开关：ENABLED={tts_text.is_enabled()}（空实现，S7 才填规则）", flush=True)

    run_all = args.all or not any([args.probe, args.speak is not None, args.latency,
                                   args.lip_dump, args.abort])
    real_probe = _probe_real()
    real_ok = bool(real_probe and real_probe.ok)
    if args.real and not real_ok:
        print(f"✗ --real 要求 9880 服务可用，但探针结果："
              f"{real_probe.kind if real_probe else 'unknown'} / "
              f"{real_probe.message if real_probe else '读取配置失败'}", flush=True)
        return 2
    banner = (
        f"真实 GSV 9880 {'可用' if real_ok else '未起/不可用'}；"
        + ("--real 用真实服务" if args.real else "其余自证用内置假服务")
        + ("；音频=真实设备（--real-audio）" if args.real_audio else "；音频=null sink（不出声，口型/时基照常）")
    )
    print(f"模式：{banner}", flush=True)

    report = Report()
    try:
        if run_all or args.probe:
            check_probe(report, real_probe=real_probe)
        if run_all or args.speak is not None:
            check_speak(report, args.speak or DEFAULT_SKIP_TEXT)
        if run_all or args.latency:
            check_latency(report, real=bool(args.real and real_ok))
        if run_all or args.lip_dump:
            check_lip_dump(report, real_audio=bool(args.real_audio))
        if run_all or args.abort:
            check_abort(report)
    finally:
        # 兜底：别把非 daemon 线程留在进程里
        for thread in threading.enumerate():
            if thread is not threading.current_thread() and not thread.daemon:
                log.debug("非 daemon 线程仍在运行：%s", thread.name)
    return report.summary(banner)


if __name__ == "__main__":
    raise SystemExit(main())
