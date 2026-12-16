# -*- coding: utf-8 -*-
"""TTS backend/endpoint 纠偏（纯函数，离线）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.voice import player as player_mod  # noqa: E402
from host.voice.selfcheck_s3b import FakeTranslator  # noqa: E402
from host.voice.service_speak import (  # noqa: E402
    canonical_tts_backend,
    create_tts_backend,
    resolve_tts_endpoint,
)


def main() -> int:
    assert canonical_tts_backend("irodori-v5") == "irodori-v5"
    assert canonical_tts_backend("irodori5") == "irodori-v5"
    assert canonical_tts_backend("irodori") == "irodori"
    assert canonical_tts_backend("irodori-tts-v4") == "irodori"
    assert canonical_tts_backend("gsv") == "gsv"
    assert canonical_tts_backend("nope") == "irodori-v5"

    assert resolve_tts_endpoint("irodori-v5", "") == "http://127.0.0.1:8088"
    assert resolve_tts_endpoint("gsv", None) == "http://127.0.0.1:9880"
    assert resolve_tts_endpoint("irodori", "http://127.0.0.1:9881") == "http://127.0.0.1:9881"
    # 后端与 endpoint 明显不匹配 → 纠正到该后端默认地址
    assert resolve_tts_endpoint("irodori-v5", "http://127.0.0.1:9880") == "http://127.0.0.1:8088"
    assert resolve_tts_endpoint("gsv", "http://127.0.0.1:8088") == "http://127.0.0.1:9880"
    assert resolve_tts_endpoint("irodori", "http://127.0.0.1:9880") == "http://127.0.0.1:9881"
    # 自定义地址保留（只去尾部斜杠）
    assert resolve_tts_endpoint("irodori-v5", "http://10.0.0.5:9000/") == "http://10.0.0.5:9000"
    assert resolve_tts_endpoint("gsv", "http://127.0.0.1:9880/") == "http://127.0.0.1:9880"

    # 嵌套 dict 配置也能正确分发并纠偏 endpoint
    b_v5 = create_tts_backend(
        {"tts": {"backend": "irodori-v5", "endpoint": "http://127.0.0.1:9880"}},
        translator=FakeTranslator(),
        player=player_mod.Player(mute=True, realtime=False),
    )
    b_v4 = create_tts_backend(
        {"tts": {"backend": "irodori", "endpoint": "http://127.0.0.1:8088"}},
        translator=FakeTranslator(),
        player=player_mod.Player(mute=True, realtime=False),
    )
    try:
        assert b_v5.name == "irodori-tts-v5"
        assert b_v5._client.endpoint == "http://127.0.0.1:8088"
        assert b_v4.name == "irodori-tts-v4"
        assert b_v4._client.endpoint == "http://127.0.0.1:9881"
    finally:
        b_v5._shutdown()
        b_v4._shutdown()

    print("tts endpoint guard tests: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
