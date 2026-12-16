# -*- coding: utf-8 -*-
"""Irodori 原生客户端的离线自证（不碰 GPU/真服务：本地起一个假 HTTP 服务）。"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.voice import irodori  # noqa: E402

# 44 字节合法 WAV 头（RIFF/WAVE），足够让客户端判定为音频
WAV = (b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
       + (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (48000).to_bytes(4, "little")
       + (96000).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
       + b"data" + (0).to_bytes(4, "little"))

hits = {"health": 0, "tts": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静音
        pass

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/health"):
            hits["health"] += 1
            body = json.dumps({"ok": True, "device": "cuda", "sample_rate": 48000}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        assert self.path == "/tts" and payload.get("text"), payload
        hits["tts"] += 1
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(WAV)))
        self.end_headers()
        self.wfile.write(WAV)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    client = irodori.IrodoriClient(endpoint=f"http://127.0.0.1:{port}")

    probe = client.probe()
    assert probe.ok and probe.kind == "ok", probe
    data = client.tts("こんばんは。", speed=1.0)
    assert data[:4] == b"RIFF" and len(data) == len(WAV)
    assert client.last_tts_ms >= 0.0  # Windows 时钟粒度 15.6ms，本地假服务可能测到 0

    messages = client.set_weights()
    assert isinstance(messages, list) and messages and "irodori" in messages[0]
    assert "irodori" in client.set_refer_audio()

    down = irodori.IrodoriClient(endpoint="http://127.0.0.1:1", probe_cache_s=0)
    assert not down.available
    assert down.probe().kind == "service_down"

    server.shutdown()
    print(f"irodori client tests: ALL PASS (health={hits['health']} tts={hits['tts']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
