# -*- coding: utf-8 -*-
"""D3 阶段二回归：
1. `pet/main.py::build_bridge()` 正确读取 `voice.lip_max_open` 并下发给渲染器控件；
2. V5 整段合成下 `Integration` + `BusServer` + `BusClient` + `PetBridge` 端到端链路：
   `pet.ready` 同步、不分句整段一次合成、`SpeakStart` 同刻触发 `pet.action` + `pet.emotion` +
   30s `pet.bubble(replace)`、连续 `pet.lip` 应用到渲染器、`SpeakEnd` 短 TTL 气泡 + 回 `idle01` + 口型归零；
3. V5 整段播放中途打断：`SpeakStart` 后触发 `_interrupt_active()` → `SpeakEnd(interrupted=True)` →
   短 TTL 气泡收尾 + 回 `idle01` + 口型静音归零。

纯离线、不弹窗、不启真实 TTS/LLM、不占显存（可被 `tools/run_all_tests.py` 或 pytest 收集）。
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import shutil
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

import numpy as np                                     # noqa: E402
import soundfile as sf                                 # noqa: E402

from host.brain.facade import Brain                    # noqa: E402
from host.brain.llm_client import LLMClient, LLMConfig  # noqa: E402
from host.brain.selfcheck_s4 import FakeLLM            # noqa: E402
from host.integrate import Integration                 # noqa: E402
from host.memory.db import MemoryDB                    # noqa: E402
from host.voice import irodori                         # noqa: E402
from host.voice.selfcheck_s3b import FakeTranslator, make_player  # noqa: E402
from pet import main as pet_main                       # noqa: E402
from pet.bridge import PetBridge                       # noqa: E402
from pet.modelinfo import ModelManifest, costume_has_model, load_manifest  # noqa: E402
from pet.render.stub import StubRenderer               # noqa: E402
from shared import bus as busmod                       # noqa: E402
from shared.config import ConfigManager                # noqa: E402


def _scratch_dir(prefix: str) -> Path:
    base = APP_ROOT / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}-{uuid.uuid4().hex[:10]}"
    path.mkdir()
    return path


def _load_test_manifest() -> ModelManifest:
    candidates: list[str] = ["resources/models_patched"]
    try:
        configured = str(ConfigManager().get("models.models_dir", "") or "").strip()
        if configured:
            candidates.append(configured)
    except Exception:                                  # noqa: BLE001
        pass
    candidates.append("resources/models")

    for models_dir in candidates:
        if costume_has_model("mashiro", "casual_winter-2023", models_dir):
            return load_manifest("mashiro", "casual_winter-2023", models_dir)

    return ModelManifest(
        character="mashiro",
        costume="casual_winter-2023",
        model_path="resources/models_patched/mashiro/casual_winter-2023/model.json",
        model_format="moc",
        motion_names=(
            "angry01", "bye01", "cry01", "idle01", "kandou01", "kime01",
            "nf01", "nf02", "nf03", "nf_left01", "nf_right01",
            "nnf01", "nnf_right01", "sad01", "sad02", "serious01",
            "smile01", "smile02", "smile03", "surprised01", "thinking01",
            "uziuzi01", "uziuzi02", "uziuzi03", "uziuzi04",
        ),
        expression_names=(
            "angry01", "cry01", "default", "idle01", "kime01", "sad01",
            "serious01", "smile01", "smile02", "smile03", "surprised01",
        ),
        hit_areas=("body", "head"),
    )


def _make_tone_wav(seconds: float, *, rate: int = 48000) -> bytes:
    n = max(1, int(round(seconds * rate)))
    t = np.arange(n, dtype=np.float32) / float(rate)
    audio = (0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, audio, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class _FakeV5Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        logging.getLogger("test.fake-v5-e2e").debug(fmt, *args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/health":
            body = json.dumps({
                "status": "ok",
                "runtime": {"loaded": True, "checkpoint": "fake-v5"},
            }).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
            return
        self._send(404, b'{"error":"not found"}', "application/json")

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/v1/audio/speech":
            self._send(404, b'{"error":"not found"}', "application/json")
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            payload = {"_raw": raw[:200].decode("utf-8", "replace")}
        srv: _FakeV5Server = self.server  # type: ignore[assignment]
        with srv.lock:
            srv.requests.append(payload)
        self._send(200, srv.wav_bytes, "audio/wav")


class _FakeV5Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, duration_s: float = 0.45) -> None:
        super().__init__(("127.0.0.1", 0), _FakeV5Handler)
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.wav_bytes = _make_tone_wav(duration_s)
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "_FakeV5Server":
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self.serve_forever, name="fake-v5-e2e", daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        with contextlib.suppress(Exception):
            self.shutdown()
        with contextlib.suppress(Exception):
            self.server_close()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def __enter__(self) -> "_FakeV5Server":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()


class _RecordingBubble:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, str]] = []

    def show_text(self, text: str, ttl_ms: int, mode: str) -> None:
        self.calls.append((str(text), int(ttl_ms), str(mode)))


class _RecordingWindowFx:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def apply(self, kind: str, intensity: int) -> None:
        self.calls.append((str(kind), int(intensity)))


async def _pump_until(bridge: PetBridge, predicate, *, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        bridge.pump()
        if predicate():
            return True
        await asyncio.sleep(0.01)
    bridge.pump()
    return bool(predicate())


# --------------------------------------------------------------------------- #
# 1) P0 回归：pet/main.py::build_bridge 必须正确读取 voice.lip_max_open
# --------------------------------------------------------------------------- #
def test_pet_main_build_bridge_applies_lip_max_open() -> None:
    tmp = _scratch_dir("lip-max-open")
    orig_build_renderer = pet_main._build_renderer
    orig_build_sinks = pet_main._build_sinks
    orig_load_manifest = pet_main.load_manifest
    orig_cfg_cls = pet_main.ConfigManager
    try:
        class _FakeWidget:
            def __init__(self) -> None:
                self.max_open_calls: list[float] = []

            def set_lip_sync_max_open(self, value: float) -> None:
                self.max_open_calls.append(float(value))

        class _FakeRendererWithWidget(StubRenderer):
            def __init__(self) -> None:
                super().__init__()
                self.widget = _FakeWidget()

        cfg_path = tmp / "config.json"
        cfg = ConfigManager(cfg_path, autosave=False)
        cfg.set("voice.lip_max_open", 0.63, save=False)

        renderer_custom = _FakeRendererWithWidget()
        manifest = _load_test_manifest()
        pet_main.ConfigManager = lambda: cfg
        pet_main.load_manifest = lambda *_a, **_kw: manifest
        pet_main._build_renderer = lambda _args: (renderer_custom, "")
        pet_main._build_sinks = lambda _renderer: (None, None, None)

        args = SimpleNamespace(
            character="mashiro",
            costume="casual_winter-2023",
            models_dir="resources/models_patched",
            port=0,
            token="test-token",
            peer="pet-lip-test",
            renderer="stub",
            no_gui=True,
            scale=1.0,
            quality="balanced",
            fps=60,
        )
        bridge, failure = pet_main.build_bridge(args)
        assert failure == "", failure
        assert renderer_custom.widget.max_open_calls == [0.63], renderer_custom.widget.max_open_calls
        bridge.shutdown("test custom lip_max_open")

        # 缺省键时回落 0.55（仍不触发 NameError）
        cfg_default = ConfigManager(tmp / "config-default.json", autosave=False)
        renderer_default = _FakeRendererWithWidget()
        pet_main.ConfigManager = lambda: cfg_default
        pet_main._build_renderer = lambda _args: (renderer_default, "")
        bridge2, failure2 = pet_main.build_bridge(args)
        assert failure2 == "", failure2
        assert renderer_default.widget.max_open_calls == [0.55], renderer_default.widget.max_open_calls
        bridge2.shutdown("test default lip_max_open")
    finally:
        pet_main._build_renderer = orig_build_renderer
        pet_main._build_sinks = orig_build_sinks
        pet_main.load_manifest = orig_load_manifest
        pet_main.ConfigManager = orig_cfg_cls
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 2) V5 整段合成端到端总线联调（PetBridge 收到完整 action/emotion/bubble/lip）
# --------------------------------------------------------------------------- #
def test_v5_whole_reply_bus_e2e_bubble_lip_action() -> None:
    tmp = _scratch_dir("v5-e2e")
    reply = "今日はいい天気ですね。明日も元気でいきましょう。"

    async def scenario() -> dict[str, Any]:
        with _FakeV5Server(duration_s=0.45) as v5_server, FakeLLM([f"{reply}[smile]"]) as llm_srv:
            cfg = ConfigManager(tmp / "config.json", autosave=False)
            cfg.set("models.active_character", "mashiro", save=False)
            cfg.set("brain.base_url", llm_srv.url, save=False)
            cfg.set("brain.api_key", "sk-fake", save=False)
            cfg.set("brain.model", "fake-model", save=False)
            cfg.set("tts.backend", "irodori-v5", save=False)
            cfg.set("tts.endpoint", v5_server.base_url, save=False)
            cfg.set("tts.min_chars", 4, save=False)
            cfg.set("tts.voice_id", "mashiro", save=False)
            cfg.set("tts.style_caption", "落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう", save=False)
            cfg.set("voice.continuous_playback", True, save=False)
            cfg.set("voice.split_max_chars", 30, save=False)
            cfg.set("pet.action_tail_ms", 20, save=False)
            cfg.set("pet.idle_expression_restore_ms", 20, save=False)
            cfg.set("ui.bubble_sync_ttl_ms", 30000, save=False)
            cfg.set("ui.bubble_after_speech_ms", 1200, save=False)

            brain = Brain(
                cfg,
                db=MemoryDB(tmp / "e2e.db"),
                llm=LLMClient(LLMConfig.from_config(cfg)),
                extractor=None,
                character="mashiro",
                display_name="仓田真白",
            )
            backend = irodori.IrodoriV5SpeakBackend(
                cfg,
                endpoint=v5_server.base_url,
                translator=FakeTranslator(),
                player=make_player(realtime=True),
                warmup=False,
            )
            integration = Integration(cfg, port=0, token="v5-e2e-token")
            integration._loop = asyncio.get_running_loop()
            integration._tts_events = asyncio.Queue(maxsize=8192)
            integration._voice_events = asyncio.Queue(maxsize=8192)
            integration._input_q = asyncio.Queue()
            integration.brain = brain
            integration.tts = backend
            integration.tts.subscribe(integration._on_tts_event)
            integration._tts_enabled = True
            integration._tts_ready = True
            integration._echo = lambda _t: None  # type: ignore[method-assign]

            port = await integration._start_bus()
            tts_task = asyncio.create_task(integration._tts_event_loop(), name="v5-e2e-tts")

            renderer = StubRenderer()
            bubble_sink = _RecordingBubble()
            fx_sink = _RecordingWindowFx()
            manifest = _load_test_manifest()
            loop = asyncio.get_running_loop()
            act_timers: list[asyncio.TimerHandle] = []

            def _act_schedule(delay_ms: int, fn) -> asyncio.TimerHandle:
                handle = loop.call_later(max(0.0, float(delay_ms)) / 1000.0, fn)
                act_timers.append(handle)
                return handle

            bridge = PetBridge(
                client=busmod.BusClient(token="v5-e2e-token", port=port, peer="pet-e2e"),
                renderer=renderer,
                manifest=manifest,
                bubble=bubble_sink,
                window_fx=fx_sink,
                clock=time.monotonic,
                act_schedule=_act_schedule,
            )
            bridge.start()
            try:
                ready_ok = await _pump_until(
                    bridge, lambda: integration._pet_ready.is_set(), timeout=5.0)
                assert ready_ok, "PetBridge 未能完成 pet.ready 握手"
                assert brain.vocabulary().tags, "pet.ready 后 brain 词表不应为空"

                turn_task = asyncio.create_task(
                    integration._submit("今天天气真好呀！", "text"), name="v5-e2e-turn")

                def _done_on_pet() -> bool:
                    motions = [c.args[0] for c in renderer.calls_named("start_motion")]
                    return (
                        len(bubble_sink.calls) >= 2
                        and "idle01" in motions
                        and len(renderer.lip_history) >= 2
                        and renderer.lip_history[-1] == (0.0, 0.0)
                    )

                settled = await _pump_until(bridge, _done_on_pet, timeout=10.0)
                await asyncio.wait_for(turn_task, timeout=5.0)
                await integration._wait_current_turn(timeout=5.0)
                assert settled, (
                    f"PetBridge 未在超时内收齐同步消息：bubbles={bubble_sink.calls} "
                    f"motions={renderer.calls_named('start_motion')} "
                    f"lip_history_tail={renderer.lip_history[-3:]}"
                )
                return {
                    "v5_requests": list(v5_server.requests),
                    "bubbles": list(bubble_sink.calls),
                    "motions": [c.args[0] for c in renderer.calls_named("start_motion")],
                    "lip_history": list(renderer.lip_history),
                    "lip_accepted": bridge.lip_accepted,
                    "lip_zeroed": bridge.lip_zeroed,
                    "lip_level": bridge._lip_level,
                    "speak_end_interrupted": integration._speak_end_interrupted,
                }
            finally:
                for handle in act_timers:
                    handle.cancel()
                integration._cancel_idle_catchup()
                for aux in list(integration._aux_tasks):
                    aux.cancel()
                if integration._tts_events is not None:
                    with contextlib.suppress(Exception):
                        integration._tts_events.put_nowait(None)
                tts_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await tts_task
                bridge.shutdown("v5 e2e done")
                await integration.server.stop()
                backend._shutdown()
                brain.close()

    try:
        out = asyncio.run(scenario())
        assert len(out["v5_requests"]) == 1, out["v5_requests"]
        assert out["v5_requests"][0]["input"] == reply, out["v5_requests"][0]
        assert float(out["v5_requests"][0]["speed"]) == 1.0, out["v5_requests"][0]
        assert out["v5_requests"][0]["irodori"]["style_caption"], out["v5_requests"][0]

        # SpeakStart (30000ms replace) -> SpeakEnd (1200ms replace)，无流式 append
        assert out["bubbles"] == [
            (reply, 30000, "replace"),
            (reply, 1200, "replace"),
        ], out["bubbles"]
        assert any(str(m).startswith("smile") for m in out["motions"]), out["motions"]
        assert out["motions"][-1] == "idle01", out["motions"]
        assert out["lip_accepted"] >= 1, out
        assert any(lv > 0.0 for lv, _fm in out["lip_history"]), out["lip_history"]
        assert out["lip_history"][-1] == (0.0, 0.0), out["lip_history"][-5:]
        assert out["lip_level"] == 0.0, out
        assert out["speak_end_interrupted"] is False, out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 3) V5 整段播放中途打断：SpeakStart 后 abort → SpeakEnd(interrupted=True) → 收尾
# --------------------------------------------------------------------------- #
def test_v5_whole_reply_bus_mid_playback_interrupt() -> None:
    tmp = _scratch_dir("v5-e2e-abort")
    reply = "今日は本当にいい天気ですね。ゆっくりお話ししましょうか。"

    async def scenario() -> dict[str, Any]:
        with _FakeV5Server(duration_s=2.5) as v5_server, FakeLLM([f"{reply}[smile]"]) as llm_srv:
            cfg = ConfigManager(tmp / "config.json", autosave=False)
            cfg.set("models.active_character", "mashiro", save=False)
            cfg.set("brain.base_url", llm_srv.url, save=False)
            cfg.set("brain.api_key", "sk-fake", save=False)
            cfg.set("brain.model", "fake-model", save=False)
            cfg.set("tts.backend", "irodori-v5", save=False)
            cfg.set("tts.endpoint", v5_server.base_url, save=False)
            cfg.set("tts.min_chars", 4, save=False)
            cfg.set("tts.voice_id", "mashiro", save=False)
            cfg.set("voice.continuous_playback", True, save=False)
            cfg.set("voice.split_max_chars", 30, save=False)
            cfg.set("pet.action_tail_ms", 20, save=False)
            cfg.set("pet.idle_expression_restore_ms", 20, save=False)
            cfg.set("ui.bubble_sync_ttl_ms", 30000, save=False)
            cfg.set("ui.bubble_after_speech_ms", 1200, save=False)

            brain = Brain(
                cfg,
                db=MemoryDB(tmp / "abort.db"),
                llm=LLMClient(LLMConfig.from_config(cfg)),
                extractor=None,
                character="mashiro",
                display_name="仓田真白",
            )
            backend = irodori.IrodoriV5SpeakBackend(
                cfg,
                endpoint=v5_server.base_url,
                translator=FakeTranslator(),
                player=make_player(realtime=True),
                warmup=False,
            )
            integration = Integration(cfg, port=0, token="v5-abort-token")
            integration._loop = asyncio.get_running_loop()
            integration._tts_events = asyncio.Queue(maxsize=8192)
            integration._voice_events = asyncio.Queue(maxsize=8192)
            integration._input_q = asyncio.Queue()
            integration.brain = brain
            integration.tts = backend
            integration.tts.subscribe(integration._on_tts_event)
            integration._tts_enabled = True
            integration._tts_ready = True
            integration._echo = lambda _t: None  # type: ignore[method-assign]

            port = await integration._start_bus()
            tts_task = asyncio.create_task(integration._tts_event_loop(), name="v5-abort-tts")

            renderer = StubRenderer()
            bubble_sink = _RecordingBubble()
            manifest = _load_test_manifest()
            loop = asyncio.get_running_loop()
            act_timers: list[asyncio.TimerHandle] = []

            def _act_schedule(delay_ms: int, fn) -> asyncio.TimerHandle:
                handle = loop.call_later(max(0.0, float(delay_ms)) / 1000.0, fn)
                act_timers.append(handle)
                return handle

            bridge = PetBridge(
                client=busmod.BusClient(token="v5-abort-token", port=port, peer="pet-abort"),
                renderer=renderer,
                manifest=manifest,
                bubble=bubble_sink,
                clock=time.monotonic,
                act_schedule=_act_schedule,
            )
            bridge.start()
            try:
                ready_ok = await _pump_until(
                    bridge, lambda: integration._pet_ready.is_set(), timeout=5.0)
                assert ready_ok, "PetBridge 未能完成 pet.ready 握手"

                turn_task = asyncio.create_task(
                    integration._submit("我们来聊会儿天吧", "text"), name="v5-abort-turn")
                # 注意 _submit 内部有 await，先让出事件循环使 _turn_task 建好，并等待开播 + 收到口型帧
                started = await _pump_until(
                    bridge,
                    lambda: len(bubble_sink.calls) >= 1 and len(renderer.lip_history) >= 1,
                    timeout=8.0,
                )
                assert started, "V5 播放未在超时内开播并下发口型"

                await integration._interrupt_active("test-v5-mid-abort")
                await asyncio.wait_for(turn_task, timeout=5.0)
                await integration._wait_current_turn(timeout=5.0)

                def _settled_after_abort() -> bool:
                    motions = [c.args[0] for c in renderer.calls_named("start_motion")]
                    return (
                        len(bubble_sink.calls) >= 2
                        and "idle01" in motions
                        and bool(renderer.lip_history)
                        and renderer.lip_history[-1] == (0.0, 0.0)
                        and bridge.lip_zeroed >= 1
                    )

                settled = await _pump_until(bridge, _settled_after_abort, timeout=10.0)
                assert settled, (
                    f"打断后 PetBridge 未完成收尾：bubbles={bubble_sink.calls} "
                    f"motions={renderer.calls_named('start_motion')} lip_zeroed={bridge.lip_zeroed}"
                )
                return {
                    "bubbles": list(bubble_sink.calls),
                    "motions": [c.args[0] for c in renderer.calls_named("start_motion")],
                    "lip_history": list(renderer.lip_history),
                    "lip_zeroed": bridge.lip_zeroed,
                    "speak_end_interrupted": integration._speak_end_interrupted,
                }
            finally:
                for handle in act_timers:
                    handle.cancel()
                integration._cancel_idle_catchup()
                for aux in list(integration._aux_tasks):
                    aux.cancel()
                if integration._tts_events is not None:
                    with contextlib.suppress(Exception):
                        integration._tts_events.put_nowait(None)
                tts_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await tts_task
                bridge.shutdown("v5 abort e2e done")
                await integration.server.stop()
                backend._shutdown()
                brain.close()

    try:
        out = asyncio.run(scenario())
        assert out["speak_end_interrupted"] is True, out
        assert out["bubbles"] == [
            (reply, 30000, "replace"),
            (reply, 1200, "replace"),
        ], out["bubbles"]
        assert out["motions"][-1] == "idle01", out["motions"]
        assert out["lip_history"][-1] == (0.0, 0.0), out["lip_history"][-5:]
        assert out["lip_zeroed"] >= 1, out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            started = time.perf_counter()
            try:
                fn()
                print(f"  PASS  {name}（{(time.perf_counter() - started) * 1000:.0f} ms）")
            except BaseException as exc:                   # noqa: BLE001
                failed += 1
                print(f"  FAIL  {name}: {exc!r}")
                import traceback
                traceback.print_exc()
    print("D3 V5 bus e2e tests:", f"ALL PASS（{total} 条）" if not failed else f"{failed}/{total} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
