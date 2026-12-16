# -*- coding: utf-8 -*-
"""Irodori v4 / v5 客户端离线自证（本地假 HTTP 服务，不碰 GPU、不依赖 voices.json）。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.voice import gsv as gsv_mod  # noqa: E402
from host.voice import irodori  # noqa: E402
from host.voice import player as player_mod  # noqa: E402
from host.voice import service_speak  # noqa: E402
from host.voice.selfcheck_s3b import FakeTranslator  # noqa: E402

WAV = (b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
       + (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (48000).to_bytes(4, "little")
       + (96000).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
       + b"data" + (0).to_bytes(4, "little"))

_TEST_ROOT = ROOT / "_data" / "test-tmp"


@contextmanager
def _empty_app_root():
    """把 MASHIRO_APP_ROOT 指到一个空目录（明确不存在 resources/tts/voices.json）。"""
    tmp = _TEST_ROOT / f"irodori-novoice-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=False)
    prev = os.environ.get("MASHIRO_APP_ROOT")
    os.environ["MASHIRO_APP_ROOT"] = str(tmp)
    try:
        yield tmp
    finally:
        if prev is None:
            os.environ.pop("MASHIRO_APP_ROOT", None)
        else:
            os.environ["MASHIRO_APP_ROOT"] = prev
        shutil.rmtree(tmp, ignore_errors=True)


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.005) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class _V5Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        server = self.server
        if self.path.startswith("/health"):
            server.health_hits += 1  # type: ignore[attr-defined]
            body = json.dumps({"status": "ok", "runtime": {"loaded": True, "checkpoint": "x"},
                               "model": {"model_device": "cuda"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):  # noqa: N802
        server = self.server
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        server.seen.update({"path": self.path, "payload": payload})  # type: ignore[attr-defined]
        if getattr(server, "slow_mode", False):
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.end_headers()
            try:
                self.wfile.write(WAV[:12])
                self.wfile.flush()
                server.first_chunk_sent.set()  # type: ignore[attr-defined]
                for _ in range(100):
                    if server.stop_slow.is_set():  # type: ignore[attr-defined]
                        break
                    time.sleep(0.05)
                    self.wfile.write(b"\x00" * 64)
                    self.wfile.flush()
            except OSError:
                server.closed_early = True  # type: ignore[attr-defined]
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(WAV)))
        self.end_headers()
        self.wfile.write(WAV)


class _V4Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        server = self.server
        if self.path.startswith("/health"):
            server.health_hits += 1  # type: ignore[attr-defined]
            body = json.dumps({"ok": True, "device": "cuda"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):  # noqa: N802
        server = self.server
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        server.seen.update({"path": self.path, "payload": payload})  # type: ignore[attr-defined]
        if getattr(server, "slow_mode", False):
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.end_headers()
            try:
                self.wfile.write(WAV[:12])
                self.wfile.flush()
                server.first_chunk_sent.set()  # type: ignore[attr-defined]
                for _ in range(100):
                    if server.stop_slow.is_set():  # type: ignore[attr-defined]
                        break
                    time.sleep(0.05)
                    self.wfile.write(b"\x00" * 64)
                    self.wfile.flush()
            except OSError:
                server.closed_early = True  # type: ignore[attr-defined]
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(WAV)))
        self.end_headers()
        self.wfile.write(WAV)


def _start_server(handler_cls, *, slow_mode: bool = False):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.health_hits = 0  # type: ignore[attr-defined]
    server.seen = {}  # type: ignore[attr-defined]
    server.slow_mode = slow_mode  # type: ignore[attr-defined]
    server.first_chunk_sent = threading.Event()  # type: ignore[attr-defined]
    server.stop_slow = threading.Event()  # type: ignore[attr-defined]
    server.closed_early = False  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_irodori_v5_basic_openai_request_and_down() -> None:
    server = _start_server(_V5Handler)
    try:
        port = server.server_address[1]
        client = irodori.IrodoriV5Client(endpoint=f"http://127.0.0.1:{port}")
        try:
            probe = client.probe()
            assert probe.ok, probe
            data = client.tts("おかえりなさい。", speed=1.25)
            assert data[:4] == b"RIFF"
            assert server.seen["path"] == "/v1/audio/speech"  # type: ignore[attr-defined]
            p = server.seen["payload"]  # type: ignore[attr-defined]
            assert p["model"] == "irodori-tts" and p["input"] == "おかえりなさい。"
            assert p["voice"] == "mashiro" and p["response_format"] == "wav"
            assert p["speed"] == 1.25
            assert p["irodori"]["style_caption"] == irodori.DEFAULT_V5_STYLE

            # 单次请求可覆盖默认 caption（brain 情绪映射走这里）
            custom = "嬉しそうな、やや早口、大きめの声、抑揚ゆたか"
            assert client.tts("おかえりなさい。", style_caption=custom)[:4] == b"RIFF"
            assert server.seen["payload"]["irodori"]["style_caption"] == custom  # type: ignore[attr-defined]

            assert client.set_weights() and "irodori-v5" in client.set_weights()[0]
            assert "irodori-v5" in client.set_refer_audio()
        finally:
            client.close()

        down = irodori.IrodoriV5Client(endpoint="http://127.0.0.1:1")
        try:
            assert not down.available and down.probe().kind == "service_down"
        finally:
            down.close()
    finally:
        server.shutdown()
        server.server_close()


def test_irodori_decoupled_from_voices_json() -> None:
    """无 voices.json 目录下：IrodoriV5Client / IrodoriClient / create_tts_backend + prepare() 全成功。"""
    v5_srv = _start_server(_V5Handler)
    v4_srv = _start_server(_V4Handler)
    try:
        v5_url = f"http://127.0.0.1:{v5_srv.server_address[1]}"
        v4_url = f"http://127.0.0.1:{v4_srv.server_address[1]}"
        with _empty_app_root() as tmp:
            assert not (tmp / "resources" / "tts" / "voices.json").exists()

            # 客户端直接构造不读 voices.json
            c5 = irodori.IrodoriV5Client(endpoint=v5_url)
            c4 = irodori.IrodoriClient(endpoint=v4_url)
            try:
                assert c5.profile.voice_id == "mashiro"
                assert c4.profile.voice_id == "mashiro"
                assert c5.probe().ok and c4.probe().ok
            finally:
                c5.close()
                c4.close()

            # create_tts_backend({"tts": {"backend": "irodori-v5"}}) 默认构造也不触碰 voices.json
            bare_v5 = service_speak.create_tts_backend({"tts": {"backend": "irodori-v5"}})
            try:
                assert bare_v5.name == "irodori-tts-v5"
                assert bare_v5._client.endpoint == "http://127.0.0.1:8088"
            finally:
                bare_v5._shutdown()

            # 无 voices.json 下完整 create_tts_backend + prepare() 全部通过
            b5 = service_speak.create_tts_backend(
                {"tts": {"backend": "irodori-v5", "endpoint": v5_url}},
                translator=FakeTranslator(),
                player=player_mod.Player(mute=True, realtime=False),
            )
            b4 = service_speak.create_tts_backend(
                {"tts": {"backend": "irodori", "endpoint": v4_url}},
                translator=FakeTranslator(),
                player=player_mod.Player(mute=True, realtime=False),
            )
            try:
                issues5 = asyncio.run(b5.prepare())
                issues4 = asyncio.run(b4.prepare())
                assert issues5 == [], issues5
                assert issues4 == [], issues4
                assert b5._prepared is True and b4._prepared is True
            finally:
                b5._shutdown()
                b4._shutdown()
    finally:
        v5_srv.shutdown()
        v5_srv.server_close()
        v4_srv.shutdown()
        v4_srv.server_close()


def test_irodori_probe_cache_and_force_bypass() -> None:
    """probe() 遵循 30 s 缓存、force=True 穿透、TTL 过期与 set_weights() 清缓存。"""
    v5_srv = _start_server(_V5Handler)
    v4_srv = _start_server(_V4Handler)
    try:
        for client_cls, srv in ((irodori.IrodoriV5Client, v5_srv), (irodori.IrodoriClient, v4_srv)):
            now = [1000.0]
            url = f"http://127.0.0.1:{srv.server_address[1]}"
            client = client_cls(endpoint=url, probe_cache_s=30.0, clock=lambda: now[0])
            try:
                assert client.probe(deep=False).ok
                assert srv.health_hits == 1
                # 缓存期内重复 probe / available 不发新请求
                now[0] += 10.0
                assert client.probe(deep=False).ok
                assert client.available is True
                assert srv.health_hits == 1
                # force=True 穿透缓存
                assert client.probe(deep=False, force=True).ok
                assert srv.health_hits == 2
                # use_cache=False 穿透缓存
                assert client.probe(deep=False, use_cache=False).ok
                assert srv.health_hits == 3
                # TTL 过期后重新请求
                now[0] += 31.0
                assert client.probe(deep=False).ok
                assert srv.health_hits == 4
                # set_weights() 使缓存失效
                client.set_weights()
                assert client.probe(deep=False).ok
                assert srv.health_hits == 5
            finally:
                client.close()
    finally:
        v5_srv.shutdown()
        v5_srv.server_close()
        v4_srv.shutdown()
        v4_srv.server_close()


def test_irodori_close_active_abort_raises_gsv_aborted() -> None:
    """close_active() 中断流式读取及 post 异常时统一抛出 GsvAborted。"""
    v5_srv = _start_server(_V5Handler, slow_mode=True)
    v4_srv = _start_server(_V4Handler, slow_mode=True)
    try:
        for client_cls, srv in ((irodori.IrodoriV5Client, v5_srv), (irodori.IrodoriClient, v4_srv)):
            url = f"http://127.0.0.1:{srv.server_address[1]}"
            client = client_cls(endpoint=url, timeout_s=10.0)
            outcome: dict[str, object] = {}

            def worker() -> None:
                try:
                    client.tts("あ" * 20)
                    outcome["kind"] = "ok"
                except gsv_mod.GsvAborted as exc:
                    outcome["kind"] = "aborted"
                    outcome["msg"] = str(exc)
                except BaseException as exc:  # noqa: BLE001
                    outcome["kind"] = f"other:{type(exc).__name__}"
                    outcome["msg"] = repr(exc)

            try:
                t = threading.Thread(target=worker, daemon=True)
                t.start()
                assert srv.first_chunk_sent.wait(3.0), f"{client_cls.__name__} 假服务未开始发送"
                assert _wait_until(lambda: client._active_response is not None, timeout=2.0)
                t0 = time.perf_counter()
                assert client.close_active() is True
                t.join(2.0)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                assert not t.is_alive(), "读线程未退出"
                assert elapsed_ms < 500.0, f"close_active 卡了 {elapsed_ms:.0f} ms"
                assert outcome.get("kind") == "aborted", outcome
            finally:
                srv.stop_slow.set()
                client.close()

            # post() 阶段遇到 RequestException 且 _cancel 已置位 → 也必须抛 GsvAborted
            class _AbortOnPostSession:
                def post(self, *args, **kwargs):
                    client_post.close_active()
                    raise requests.ConnectionError("aborted during post")

                def close(self):
                    pass

            client_post = client_cls(endpoint=url, session=_AbortOnPostSession())  # type: ignore[arg-type]
            try:
                try:
                    client_post.tts("あいう")
                except gsv_mod.GsvAborted:
                    pass
                else:
                    raise AssertionError(f"{client_cls.__name__} post 中断未抛 GsvAborted")
            finally:
                client_post.close()
    finally:
        v5_srv.stop_slow.set()
        v4_srv.stop_slow.set()
        v5_srv.shutdown()
        v5_srv.server_close()
        v4_srv.shutdown()
        v4_srv.server_close()


def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"  PASS  {name}")
            except BaseException as exc:  # noqa: BLE001
                failed += 1
                print(f"  FAIL  {name}: {exc!r}")
                import traceback
                traceback.print_exc()
    print(f"irodori v5 client tests: {total - failed}/{total} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
