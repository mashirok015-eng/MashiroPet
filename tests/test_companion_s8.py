# -*- coding: utf-8 -*-
"""S8 双端 / 手机伴游离线自证测试（standalone + pytest 兼容）。

设计原则：
* 纯离线运行，不联网、不碰真实 ``config.json`` / ``data/`` / ``_data/``；
* 即使 ``aiohttp`` / ``cryptography`` / ``zeroconf`` / ``qrcode`` 尚未安装，
  仍完整验证协议、token 限速与过期、设备凭证、BPAT 封包/V5 WAV 提取、路由判定、
  服务端请求分发、可选依赖守卫与 UI 文本降级；
* 若本机已安装 ``cryptography`` / ``aiohttp`` / ``qrcode`` / ``PySide6``，
  则顺带覆盖真实 EC P-256 TLS、WSS 握手/Origin 403/BPAT 推流与离屏二维码渲染。

跑法::

    python tests/test_companion_s8.py
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import os
import re
import ssl
import struct
import sys
import tempfile
import unittest.mock as mock
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import host.companion as companion_pkg  # noqa: E402
from host.companion import (  # noqa: E402
    BPAT_FORMAT_LEN8,
    BPAT_FORMAT_STREAM26,
    BPAT_MAGIC,
    DEFAULT_BPAT_FORMAT,
    METHODS,
    PROTOCOL_VERSION,
    BpatError,
    CompanionCallbacks,
    CompanionConfig,
    CompanionDependencyError,
    CompanionMethodError,
    CompanionProtocolError,
    CompanionSecurityManager,
    CompanionService,
    MdnsAdvertiser,
    PairingTokenManager,
    build_mdns_txt,
    build_pairing_payload,
    chunk_pcm_s16le,
    compute_spki_pin_sha256,
    decode_message,
    decode_pairing_uri,
    decode_request,
    dependency_status,
    encode_event,
    encode_pairing_uri,
    encode_response_error,
    encode_response_ok,
    extract_pcm_s16le_from_wav,
    has_aiohttp,
    has_cryptography,
    is_origin_rejected,
    iter_bpat_frames_from_wav,
    mdns_service_name,
    normalize_bpat_format,
    pack_bpat_frame,
    pack_bpat_stream_frame,
    require_aiohttp,
    require_zeroconf,
    resolve_tts_routing,
    unpack_bpat_frame,
    unpack_bpat_stream,
    unpack_bpat_stream_frame,
)


def _make_pcm16_wav(samples: list[int], *, sample_rate: int = 48000, channels: int = 1) -> bytes:
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2
    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        16,
    )
    data_chunk = struct.pack("<4sI", b"data", len(pcm)) + pcm
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    return struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE") + fmt_chunk + data_chunk


def _make_float32_wav(samples: list[float], *, sample_rate: int = 48000, channels: int = 1) -> bytes:
    raw = struct.pack(f"<{len(samples)}f", *samples)
    byte_rate = sample_rate * channels * 4
    block_align = channels * 4
    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        3,  # WAVE_FORMAT_IEEE_FLOAT
        channels,
        sample_rate,
        byte_rate,
        block_align,
        32,
    )
    fact_chunk = struct.pack("<4sII", b"fact", 4, len(samples) // channels)
    data_chunk = struct.pack("<4sI", b"data", len(raw)) + raw
    riff_size = 4 + len(fmt_chunk) + len(fact_chunk) + len(data_chunk)
    return struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE") + fmt_chunk + fact_chunk + data_chunk


# --------------------------------------------------------------------------- #
# 1. 可选依赖守卫
# --------------------------------------------------------------------------- #
def test_optional_import_guards() -> None:
    status = dependency_status()
    assert set(status.keys()) == {"aiohttp", "cryptography", "zeroconf", "qrcode"}
    assert all(isinstance(v, bool) for v in status.values())
    assert hasattr(companion_pkg, "CompanionService")

    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"aiohttp", "cryptography", "zeroconf", "qrcode"}:
            return None
        return real_find_spec(name, *args, **kwargs)

    with mock.patch("importlib.util.find_spec", side_effect=_fake_find_spec):
        blocked_status = dependency_status()
        assert blocked_status == {
            "aiohttp": False,
            "cryptography": False,
            "zeroconf": False,
            "qrcode": False,
        }

    with mock.patch.dict(sys.modules, {"aiohttp": None, "cryptography": None, "zeroconf": None}):
        try:
            require_aiohttp()
            raise AssertionError("expected CompanionDependencyError for aiohttp")
        except CompanionDependencyError as exc:
            assert "aiohttp" in str(exc)

        try:
            require_zeroconf()
            raise AssertionError("expected CompanionDependencyError for zeroconf")
        except CompanionDependencyError as exc:
            assert "zeroconf" in str(exc)

        with tempfile.TemporaryDirectory() as td:
            sec = CompanionSecurityManager(td)
            try:
                sec.ensure_certificate()
                raise AssertionError("expected CompanionDependencyError for cryptography")
            except CompanionDependencyError as exc:
                assert "cryptography" in str(exc)


# --------------------------------------------------------------------------- #
# 2. 协议：配对 URI、mDNS TXT、Origin 403、JSON 信封
# --------------------------------------------------------------------------- #
def test_protocol_pairing_uri_and_mdns() -> None:
    pin = compute_spki_pin_sha256(b"dummy-spki-der-bytes")
    payload = build_pairing_payload(
        instance_id="inst-12345678",
        name="Mashiro Desktop",
        hosts=["192.168.1.20", "10.0.0.5"],
        port=38474,
        pin_sha256=pin,
        token="tok-abc",
        expires_at=1800000120,
    )
    uri = encode_pairing_uri(payload)
    assert uri.startswith("bandoripet://pair?data=")
    assert "=" not in uri.split("data=", 1)[1]

    decoded = decode_pairing_uri(uri)
    assert decoded == payload

    txt = build_mdns_txt(instance_id="inst-12345678", name="Mashiro Desktop")
    assert txt == {"instance": "inst-12345678", "name": "Mashiro Desktop", "v": "1"}
    svc = mdns_service_name("inst-12345678", "Mashiro.Desktop")
    assert svc.endswith("._bandoripet._tcp.local.")

    assert is_origin_rejected({"Origin": "https://evil.example"}) is True
    assert is_origin_rejected({"origin": "http://localhost:3000"}) is True
    assert is_origin_rejected({"Origin": "   "}) is False
    assert is_origin_rejected({"X-Bandori-Device": "dev-1"}) is False
    assert is_origin_rejected(None) is False


def test_protocol_request_response_event_codecs() -> None:
    for method in sorted(METHODS):
        req = decode_request({"v": PROTOCOL_VERSION, "id": "r1", "method": method, "params": {"a": 1}})
        assert req.method == method
        assert req.params == {"a": 1}

    # 版本不匹配
    try:
        decode_request('{"v":2,"id":"r2","method":"state.get","params":{}}')
        raise AssertionError("expected BAD_VERSION")
    except CompanionProtocolError as exc:
        assert exc.code == "BAD_VERSION"
        assert exc.req_id == "r2"

    # id 超长 (>128)
    try:
        decode_request({"v": 1, "id": "x" * 129, "method": "state.get"})
        raise AssertionError("expected INVALID_REQUEST for id length")
    except CompanionProtocolError as exc:
        assert exc.code == "INVALID_REQUEST"

    # method 超长 (>80)
    try:
        decode_request({"v": 1, "id": "ok", "method": "m" * 81})
        raise AssertionError("expected INVALID_REQUEST for method length")
    except CompanionProtocolError as exc:
        assert exc.code == "INVALID_REQUEST"

    # 未知方法
    try:
        decode_request({"v": 1, "id": "ok", "method": "unknown.cmd"})
        raise AssertionError("expected UNKNOWN_METHOD")
    except CompanionProtocolError as exc:
        assert exc.code == "UNKNOWN_METHOD"
        assert exc.req_id == "ok"

    ok_env = encode_response_ok("r1", {"ready": True})
    assert ok_env == {"v": 1, "id": "r1", "ok": True, "result": {"ready": True}}
    err_env = encode_response_error("r1", "BUSY", "turn in progress")
    assert err_env == {
        "v": 1,
        "id": "r1",
        "ok": False,
        "error": {"code": "BUSY", "message": "turn in progress"},
    }
    evt_env = encode_event(7, "generation.delta", {"text": "你好"})
    assert evt_env == {"v": 1, "seq": 7, "event": "generation.delta", "data": {"text": "你好"}}


# --------------------------------------------------------------------------- #
# 3. 安全：120s token 过期、sha256 仅存摘要、5 次/60s 限速、设备凭证
# --------------------------------------------------------------------------- #
def test_security_token_expiry_hash_only_and_rate_limit() -> None:
    now_box = [1000.0]
    mgr = PairingTokenManager(ttl_s=120.0, rate_limit_max=5, rate_limit_window_s=60.0, clock=lambda: now_box[0])

    token, expires_at = mgr.issue()
    assert expires_at == 1120.0
    status = mgr.active_status()
    assert status["has_active"] is True
    # 服务端仅存 sha256，不存明文 token
    assert token not in str(status)
    assert status["token_hash_prefix"] == hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]

    # 1) 错误 token 5 次均拦截为 invalid_token，第 6 次（60s 内）触发 rate_limited
    for i in range(5):
        ok, reason = mgr.verify_and_consume(f"wrong-{i}", client_ip="192.168.1.50")
        assert ok is False and reason == "invalid_token"
    ok, reason = mgr.verify_and_consume(token, client_ip="192.168.1.50")
    assert ok is False and reason == "rate_limited"

    # 2) 超过 60s 窗口后恢复；另一 IP 不受影响；正常消费后变成一次性作废
    now_box[0] += 61.0  # t=1061.0 (< 1120.0 未过期)
    ok, reason = mgr.verify_and_consume(token, client_ip="192.168.1.50")
    assert ok is True and reason == "ok"
    ok2, reason2 = mgr.verify_and_consume(token, client_ip="192.168.1.50")
    assert ok2 is False and reason2 == "token_used"

    # 3) 120s 过期测试
    token2, _ = mgr.issue()
    now_box[0] += 120.1
    ok3, reason3 = mgr.verify_and_consume(token2, client_ip="192.168.1.51")
    assert ok3 is False and reason3 == "token_expired"


def test_security_device_credentials_and_persistence() -> None:
    expected_b64 = base64.b64encode(hashlib.sha256(b"spki-bytes").digest()).decode("ascii")
    assert compute_spki_pin_sha256(b"spki-bytes") == expected_b64

    with tempfile.TemporaryDirectory() as td:
        now_box = [2000.0]
        sec = CompanionSecurityManager(td, max_devices=1, clock=lambda: now_box[0])
        tok1, _ = sec.issue_pairing_token()
        ok, reason, res1 = sec.complete_pairing(tok1, client_ip="10.0.0.2", device_id="phone-1", device_name="Pixel")
        assert ok is True and reason == "ok"
        cred1 = res1["credential"]
        assert cred1

        # 磁盘上不存明文 credential
        devices_text = (Path(td) / "devices.json").read_text(encoding="utf-8")
        assert cred1 not in devices_text

        # 重新加载磁盘持久化后仍能校验通过
        sec_reloaded = CompanionSecurityManager(td, max_devices=1, clock=lambda: now_box[0])
        auth_ok, auth_reason, dev_id = sec_reloaded.authenticate_headers({
            "X-Bandori-Device": "phone-1",
            "Authorization": f"Bearer {cred1}",
        })
        assert auth_ok is True and auth_reason == "ok" and dev_id == "phone-1"

        bad_ok, bad_reason, _ = sec_reloaded.authenticate_headers({
            "X-Bandori-Device": "phone-1",
            "Authorization": "Bearer wrong-secret",
        })
        assert bad_ok is False and bad_reason == "invalid_credential"

        # max_devices=1 时新设备配对淘汰旧设备
        tok2, _ = sec_reloaded.issue_pairing_token()
        ok2, _, res2 = sec_reloaded.complete_pairing(tok2, client_ip="10.0.0.3", device_id="phone-2")
        assert ok2 is True
        assert res2["evictedDeviceIds"] == ["phone-1"]
        old_ok, old_reason, _ = sec_reloaded.authenticate_headers({
            "X-Bandori-Device": "phone-1",
            "Authorization": f"Bearer {cred1}",
        })
        assert old_ok is False and old_reason == "device_revoked"


# --------------------------------------------------------------------------- #
# 4. BPAT 帧封包 + V5 48 kHz WAV 提取 + tts_routing 路由判定
# --------------------------------------------------------------------------- #
def test_audio_bpat_and_wav_extraction() -> None:
    pcm_sample = struct.pack("<4h", 0, 1234, -2345, 32767)
    frame = pack_bpat_frame(pcm_sample)
    assert frame[:4] == BPAT_MAGIC
    assert struct.unpack(">I", frame[4:8])[0] == len(pcm_sample)
    assert unpack_bpat_frame(frame) == pcm_sample

    # 流式拆包（半帧 + 多帧）
    frame2 = pack_bpat_frame(struct.pack("<2h", 100, -100))
    stream = frame + frame2
    parsed_first, rem = unpack_bpat_stream(stream[:10])
    assert parsed_first == []
    parsed_all, rem2 = unpack_bpat_stream(rem + stream[10:])
    assert parsed_all == [pcm_sample, struct.pack("<2h", 100, -100)]
    assert rem2 == b""

    # 可选 26B 变体互转校验 + 双格式默认值校验
    assert DEFAULT_BPAT_FORMAT == BPAT_FORMAT_STREAM26 == "stream26"
    assert normalize_bpat_format(None) == "stream26"
    assert normalize_bpat_format("len8") == BPAT_FORMAT_LEN8
    assert normalize_bpat_format("8b") == BPAT_FORMAT_LEN8
    assert CompanionConfig.from_config({}).bpat_format == "stream26"
    assert CompanionConfig.from_config({"companion": {"bpat_format": "len8"}}).bpat_format == "len8"

    sid = b"\xaa" * 16
    sf = pack_bpat_stream_frame(pcm_sample, stream_id=sid, seq=100001)
    assert len(sf) == 26 + len(pcm_sample)
    assert unpack_bpat_stream_frame(sf) == (sid, 100001, pcm_sample)

    # V5 48 kHz 单声道 16-bit WAV 提取与双格式分片
    samples = [int((i % 100 - 50) * 300) for i in range(4800)]  # 0.1s @ 48 kHz
    wav_16 = _make_pcm16_wav(samples, sample_rate=48000, channels=1)

    # 默认 stream26 (26B 头)
    wav_info, frames_26 = iter_bpat_frames_from_wav(
        wav_16, chunk_bytes=2048, stream_id=sid, chunk_sequence=2
    )
    assert wav_info.sample_rate == 48000
    assert wav_info.channels == 1
    assert len(frames_26) >= 4
    unpacked_26 = [unpack_bpat_stream_frame(f) for f in frames_26]
    assert all(item[0] == sid for item in unpacked_26)
    assert [item[1] for item in unpacked_26] == [200000 + i for i in range(len(frames_26))]
    rebuilt_pcm_26 = b"".join(item[2] for item in unpacked_26)
    assert rebuilt_pcm_26 == wav_info.pcm_s16le
    assert rebuilt_pcm_26 == struct.pack(f"<{len(samples)}h", *samples)

    # len8 (8B 简化头)
    _, frames_8 = iter_bpat_frames_from_wav(wav_16, chunk_bytes=2048, bpat_format="len8")
    assert len(frames_8) == len(frames_26)
    rebuilt_pcm_8 = b"".join(unpack_bpat_frame(f) for f in frames_8)
    assert rebuilt_pcm_8 == wav_info.pcm_s16le

    # 48 kHz 立体声 32-bit IEEE float WAV 提取（帧边界对齐）
    float_samples = [0.5, -0.5, 0.25, -0.25, 1.0, -1.0]
    wav_f32 = _make_float32_wav(float_samples, sample_rate=48000, channels=2)
    f_info = extract_pcm_s16le_from_wav(wav_f32)
    assert f_info.sample_rate == 48000 and f_info.channels == 2
    pieces = list(chunk_pcm_s16le(f_info.pcm_s16le, channels=2, chunk_bytes=5))
    # chunk_bytes=5 会向下对齐到 2*channels=4 字节边界
    assert all(len(p) % 4 == 0 for p in pieces)
    assert b"".join(pieces) == f_info.pcm_s16le

    try:
        extract_pcm_s16le_from_wav(b"NOT_A_WAV")
        raise AssertionError("expected BpatError")
    except BpatError:
        pass

    # tts_routing 矩阵
    d1 = resolve_tts_routing("origin", origin="desktop", companion_connected=True)
    assert d1.play_desktop is True and d1.send_companion is False

    d2 = resolve_tts_routing("origin", origin="companion", companion_connected=True)
    assert d2.play_desktop is False and d2.send_companion is True

    d3 = resolve_tts_routing("both", origin="desktop", companion_connected=True)
    assert d3.play_desktop is True and d3.send_companion is True

    d4 = resolve_tts_routing("both", origin="companion", companion_connected=False)
    assert d4.play_desktop is True and d4.send_companion is False


# --------------------------------------------------------------------------- #
# 5. Server 离线请求分发 & Fake mDNS & 可选 TLS/WSS 全链路
# --------------------------------------------------------------------------- #
def test_server_dispatch_offline_and_fake_mdns() -> None:
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as td:
            seen_calls: list[tuple[str, dict[str, Any]]] = []

            async def handle_chat_send(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
                seen_calls.append(("chat.send", {"params": params, "context": context}))
                return {"accepted": True, "origin": context.get("origin")}

            def handle_state_get(params: dict[str, Any]) -> dict[str, Any]:
                seen_calls.append(("state.get", params))
                return {"characterId": "mashiro", "convId": 1}

            def handle_busy(_params: dict[str, Any]) -> dict[str, Any]:
                raise CompanionMethodError("BUSY", "generation active")

            callbacks = CompanionCallbacks(
                state_get=handle_state_get,
                history_list=lambda _p: {"conversations": []},
                history_messages=lambda p: {"convId": p.get("convId"), "messages": []},
                chat_select=lambda p: {"convId": p.get("convId")},
                chat_new=lambda _p: {"convId": 2},
                chat_send=handle_chat_send,
                chat_stop=lambda _p: {"stopped": True},
                chat_retry=handle_busy,
                history_delete_conversation=lambda p: {"deleted": p.get("convId")},
                tts_replay=None,
            )
            cfg = CompanionConfig(identity_dir=td, port=38474, device_name="TestHost")
            svc = CompanionService(cfg, callbacks=callbacks)

            # 离线配对 URI 构造（显式传入 pin_sha256，不依赖 cryptography）
            bundle = svc.get_pairing_bundle(
                hosts=["192.168.1.99"],
                pin_sha256=compute_spki_pin_sha256(b"offline-spki"),
                now=5000.0,
            )
            parsed = decode_pairing_uri(bundle["uri"])
            assert parsed["port"] == 38474
            assert parsed["expiresAt"] == 5120

            # 方法分发校验
            r_state = await svc.dispatch_request({"v": 1, "id": "1", "method": "state.get", "params": {}})
            assert r_state["ok"] is True and r_state["result"]["characterId"] == "mashiro"

            r_send = await svc.dispatch_request(
                {"v": 1, "id": "2", "method": "chat.send", "params": {"text": "你好"}},
                context={"device_id": "dev1", "origin": "companion"},
            )
            assert r_send["ok"] is True and r_send["result"]["origin"] == "companion"
            assert seen_calls[-1][0] == "chat.send"

            r_busy = await svc.dispatch_request({"v": 1, "id": "3", "method": "chat.retry", "params": {}})
            assert r_busy["ok"] is False and r_busy["error"]["code"] == "BUSY"

            r_unimpl = await svc.dispatch_request({"v": 1, "id": "4", "method": "tts.replay", "params": {}})
            assert r_unimpl["ok"] is False and r_unimpl["error"]["code"] == "NOT_AVAILABLE"

            r_bad_ver = await svc.dispatch_request({"v": 2, "id": "5", "method": "state.get"})
            assert r_bad_ver["ok"] is False and r_bad_ver["error"]["code"] == "BAD_VERSION"

            # Fake mDNS 测试（不依赖真 zeroconf）
            class FakeZeroconf:
                def __init__(self) -> None:
                    self.registered: list[Any] = []
                    self.unregistered: list[Any] = []
                    self.closed = False

                def register_service(self, info: Any) -> None:
                    self.registered.append(info)

                def unregister_service(self, info: Any) -> None:
                    self.unregistered.append(info)

                def close(self) -> None:
                    self.closed = True

            fake_zc = FakeZeroconf()
            mdns = MdnsAdvertiser(zeroconf_factory=lambda: fake_zc)
            started = await mdns.start(
                instance_id="inst-9999",
                name="TestHost",
                port=38474,
                addresses=["192.168.1.99"],
            )
            assert started is True and mdns.active is True
            assert len(fake_zc.registered) == 1
            assert fake_zc.registered[0]["properties"]["instance"] == "inst-9999"
            await mdns.stop()
            assert mdns.active is False and fake_zc.closed is True

    asyncio.run(_run())


def test_tls_and_wss_roundtrip_if_installed() -> None:
    if not has_cryptography():
        print("  SKIP  test_tls_and_wss_roundtrip（未安装 cryptography）")
        return

    with tempfile.TemporaryDirectory() as td:
        sec = CompanionSecurityManager(td)
        cert1 = sec.ensure_certificate()
        assert cert1.cert_path.is_file() and cert1.key_path.is_file()
        assert cert1.subject_cn.startswith("BandoriPet-")
        assert len(base64.b64decode(cert1.pin_sha256)) == 32

        # 重建实例后加载同一持久证书，pinSha256 不变
        sec2 = CompanionSecurityManager(td)
        cert2 = sec2.ensure_certificate()
        assert cert2.pin_sha256 == cert1.pin_sha256

        if not has_aiohttp():
            print("  SKIP  test_wss_roundtrip（未安装 aiohttp，已完成 EC P-256 证书持久化自证）")
            return

        async def _run_wss() -> None:
            import aiohttp  # noqa: PLC0415

            pcm_samples = [120, -240, 360, -480] * 100
            wav_bytes = _make_pcm16_wav(pcm_samples, sample_rate=48000, channels=1)

            service_ref: list[CompanionService] = []

            async def on_chat_send(params: dict[str, Any]) -> dict[str, Any]:
                svc_inst = service_ref[0]

                async def _emit_turn() -> None:
                    await svc_inst.emit_generation_delta(turn_id="t1", text="你好呀", done=False)
                    await svc_inst.emit_generation_delta(turn_id="t1", text="", done=True)
                    await svc_inst.emit_tts_wav(
                        wav_bytes,
                        utterance_id="utt1",
                        text="你好呀",
                        chunk_bytes=256,
                        bpat_format="len8",
                        pace_s=0.0,
                    )

                asyncio.create_task(_emit_turn())
                return {"accepted": True, "text": params.get("text", "")}

            callbacks = CompanionCallbacks(
                state_get=lambda _p: {"characterId": "mashiro", "ready": True},
                chat_send=on_chat_send,
            )
            cfg = CompanionConfig(
                host="127.0.0.1",
                port=0,
                identity_dir=td,
                mdns_enabled=False,
                tts_routing="origin",
            )
            svc = CompanionService(cfg, callbacks=callbacks)
            service_ref.append(svc)
            port = await svc.start()
            assert port > 0

            client_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            client_ssl.check_hostname = False
            client_ssl.verify_mode = ssl.CERT_NONE

            try:
                async with aiohttp.ClientSession() as session:
                    bundle = svc.get_pairing_bundle(hosts=["127.0.0.1"], port=port)
                    pair_info = decode_pairing_uri(bundle["uri"])

                    # 1) Origin 头必须返回 403
                    async with session.get(
                        f"https://127.0.0.1:{port}/v1/ws",
                        headers={"Origin": "https://attacker.example"},
                        ssl=client_ssl,
                    ) as resp_403:
                        assert resp_403.status == 403

                    # 2) POST /v1/pair 消费 token 换取 credential
                    async with session.post(
                        f"https://127.0.0.1:{port}/v1/pair",
                        json={"token": pair_info["token"], "deviceId": "apk-1", "deviceName": "Phone"},
                        ssl=client_ssl,
                    ) as pair_resp:
                        assert pair_resp.status == 200
                        pair_json = await pair_resp.json()
                        assert pair_json["ok"] is True
                        credential = pair_json["result"]["credential"]
                        assert pair_json["result"]["pinSha256"] == cert1.pin_sha256

                    # 同 token 二次配对必须 401
                    async with session.post(
                        f"https://127.0.0.1:{port}/v1/pair",
                        json={"token": pair_info["token"], "deviceId": "apk-2"},
                        ssl=client_ssl,
                    ) as reuse_resp:
                        assert reuse_resp.status == 401

                    # 3) 用 credential 建连 WSS -> hello -> state.get -> chat.send -> BPAT
                    headers = {
                        "X-Bandori-Device": "apk-1",
                        "Authorization": f"Bearer {credential}",
                    }
                    async with session.ws_connect(
                        f"wss://127.0.0.1:{port}/v1/ws",
                        headers=headers,
                        ssl=client_ssl,
                    ) as ws:
                        hello = decode_message(await ws.receive_str())
                        assert hello["event"] == "session.hello"
                        assert hello["data"]["deviceId"] == "apk-1"

                        await ws.send_json({"v": 1, "id": "q1", "method": "state.get", "params": {}})
                        resp1 = decode_message(await ws.receive_str())
                        assert resp1["id"] == "q1" and resp1["ok"] is True

                        await ws.send_json(
                            {"v": 1, "id": "q2", "method": "chat.send", "params": {"text": "在吗"}}
                        )
                        received_pcm: list[bytes] = []
                        saw_delta = False
                        saw_started = False
                        saw_finished = False
                        for _ in range(30):
                            msg = await asyncio.wait_for(ws.receive(), timeout=3.0)
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                obj = decode_message(msg.data)
                                if obj.get("event") == "generation.delta":
                                    saw_delta = True
                                elif obj.get("event") == "tts.started":
                                    saw_started = True
                                    assert obj["data"]["sampleRate"] == 48000
                                elif obj.get("event") == "tts.finished":
                                    saw_finished = True
                                    break
                            elif msg.type == aiohttp.WSMsgType.BINARY:
                                received_pcm.append(unpack_bpat_frame(msg.data))
                        assert saw_delta and saw_started and saw_finished
                        assert b"".join(received_pcm) == struct.pack(f"<{len(pcm_samples)}h", *pcm_samples)

                        # 默认 stream26 26B 头推流 + tts.stopped 打断时序校验
                        svc.config.bpat_format = "stream26"
                        svc.config.bpat_pace_s = 0.02
                        stream_task = asyncio.create_task(
                            svc.emit_tts_wav(
                                wav_bytes,
                                utterance_id="utt-stop",
                                text="打断测试",
                                chunk_bytes=128,
                            )
                        )
                        await asyncio.sleep(0.015)
                        await svc.emit_tts_stopped(utterance_id="utt-stop", reason="user_stop")
                        await stream_task

                        events_seq: list[str] = []
                        stream26_frames: list[tuple[bytes, int, bytes]] = []
                        for _ in range(40):
                            msg = await asyncio.wait_for(ws.receive(), timeout=3.0)
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                obj = decode_message(msg.data)
                                ev = str(obj.get("event") or "")
                                events_seq.append(ev)
                                if ev == "tts.started":
                                    assert obj["data"]["bpatFormat"] == "stream26"
                                    assert len(obj["data"]["streamId"]) == 32
                                elif ev == "tts.finished":
                                    assert obj["data"]["interrupted"] is True
                                elif ev == "tts.stopped":
                                    break
                            elif msg.type == aiohttp.WSMsgType.BINARY:
                                events_seq.append("BPAT")
                                stream26_frames.append(unpack_bpat_stream_frame(msg.data))
                        assert events_seq[0] == "tts.started"
                        assert "tts.finished" in events_seq and events_seq[-1] == "tts.stopped"
                        assert events_seq.index("tts.finished") < events_seq.index("tts.stopped")
                        # 全部 BPAT 帧都在 tts.finished 之前
                        bpat_indices = [i for i, e in enumerate(events_seq) if e == "BPAT"]
                        assert bpat_indices and max(bpat_indices) < events_seq.index("tts.finished")
                        assert [f[1] for f in stream26_frames] == list(range(len(stream26_frames)))

                    # 4) 吊销后无法重连
                    await svc.revoke_and_disconnect("apk-1")
                    async with session.get(
                        f"https://127.0.0.1:{port}/v1/ws",
                        headers=headers,
                        ssl=client_ssl,
                    ) as revoked_resp:
                        assert revoked_resp.status == 401
            finally:
                await svc.stop()

        asyncio.run(_run_wss())


# --------------------------------------------------------------------------- #
# 6. 配对 UI 静态规范 + 离屏降级测试
# --------------------------------------------------------------------------- #
def test_pairing_ui_offscreen_if_pyside6_installed() -> None:
    pairing_src = (APP_ROOT / "host" / "ui" / "pairing.py").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{6}\b", pairing_src), "pairing.py 不允许裸 hex 色值"
    assert ".setStyleSheet(" not in pairing_src, "pairing.py 不允许页面级 setStyleSheet"
    assert "QTextEdit" not in pairing_src and "QPlainTextEdit" not in pairing_src

    if importlib.util.find_spec("PySide6") is None:
        print("  SKIP  test_pairing_ui_offscreen（未安装 PySide6）")
        return

    from PySide6.QtWidgets import QApplication  # noqa: E402
    from host.ui.pairing import PairingDialog, has_qrcode, render_qr_pixmap  # noqa: E402
    from host.ui.tokens import build_qss  # noqa: E402

    app = QApplication.instance() or QApplication([])
    if not getattr(app, "_pairing_s8_qss", False):
        app.setStyleSheet(build_qss("light"))
        setattr(app, "_pairing_s8_qss", True)

    sample_payload = build_pairing_payload(
        instance_id="ui-inst-1",
        name="Mashiro Desktop",
        hosts=["192.168.1.10"],
        port=38474,
        pin_sha256=compute_spki_pin_sha256(b"ui-spki"),
        token="tok-ui",
        expires_at=4102444800,
    )
    sample_uri = encode_pairing_uri(sample_payload)
    bundle = {
        "uri": sample_uri,
        "payload": sample_payload,
        "hosts": sample_payload["hosts"],
        "port": 38474,
        "pinSha256": sample_payload["pinSha256"],
        "expiresAt": sample_payload["expiresAt"],
    }

    # 1) 强制降级（模拟缺失 qrcode）
    dlg_fb = PairingDialog(bundle, qr_renderer=lambda _u: None)
    try:
        assert dlg_fb.isModal() is False
        assert dlg_fb.qr_mode == "text_fallback"
        assert dlg_fb.uri_edit.text() == sample_uri
        assert "192.168.1.10" in dlg_fb.endpoint_label.text()
        dlg_fb.set_connected_devices(["dev-1"])
        assert "1" in dlg_fb.device_status_label.text()
    finally:
        dlg_fb.hide()
        dlg_fb.deleteLater()
        app.processEvents()

    # 2) 若安装了 qrcode，校验真正渲染出非空 QPixmap
    if has_qrcode():
        pm = render_qr_pixmap(sample_uri)
        assert pm is not None and not pm.isNull()
        dlg_qr = PairingDialog(bundle)
        try:
            assert dlg_qr.qr_mode == "qr"
            assert dlg_qr.qr_label.pixmap() is not None and not dlg_qr.qr_label.pixmap().isNull()
        finally:
            dlg_qr.hide()
            dlg_qr.deleteLater()
            app.processEvents()


# --------------------------------------------------------------------------- #
# 7. s8_probe 独立联调测试台纯离线冒烟
# --------------------------------------------------------------------------- #
def test_s8_probe_offline_smoke() -> None:
    import tools.s8_probe as s8_probe  # noqa: E402

    wav = s8_probe.generate_chime_wav(duration_s=0.1)
    pcm_info = extract_pcm_s16le_from_wav(wav)
    assert pcm_info.sample_rate == 48000 and pcm_info.channels == 1 and len(pcm_info.pcm_s16le) > 0

    with tempfile.TemporaryDirectory() as td:
        assert s8_probe.main(["--check", "--port", "0", "--identity-dir", td]) == 0

        async def _check_probe_methods() -> None:
            svc, _state = s8_probe.build_probe_service(
                port=38474,
                identity_dir=td,
                bpat_format="stream26",
                mdns_enabled=False,
            )
            assert svc.config.bpat_format == "stream26"

            r1 = await svc.dispatch_request({"v": 1, "id": "m1", "method": "state.get", "params": {}})
            assert r1["ok"] is True and r1["result"]["currentConvId"] == 1

            r2 = await svc.dispatch_request({"v": 1, "id": "m2", "method": "chat.new", "params": {"title": "测试"}})
            assert r2["ok"] is True
            new_cid = r2["result"]["convId"]

            r3 = await svc.dispatch_request({"v": 1, "id": "m3", "method": "history.list", "params": {}})
            assert r3["ok"] is True and any(c["id"] == new_cid for c in r3["result"]["conversations"])

            r4 = await svc.dispatch_request({"v": 1, "id": "m4", "method": "chat.select", "params": {"convId": 1}})
            assert r4["ok"] is True

            r5 = await svc.dispatch_request({"v": 1, "id": "m5", "method": "history.messages", "params": {"convId": 1}})
            assert r5["ok"] is True and len(r5["result"]["messages"]) >= 1

            r6 = await svc.dispatch_request({"v": 1, "id": "m6", "method": "chat.send", "params": {"text": "你好"}})
            assert r6["ok"] is True and r6["result"]["accepted"] is True
            await asyncio.sleep(0.08)

            r7 = await svc.dispatch_request({"v": 1, "id": "m7", "method": "chat.retry", "params": {}})
            assert r7["ok"] is True
            await asyncio.sleep(0.08)

            r8 = await svc.dispatch_request({"v": 1, "id": "m8", "method": "chat.stop", "params": {}})
            assert r8["ok"] is True and r8["result"]["stopped"] is True

            r9 = await svc.dispatch_request({"v": 1, "id": "m9", "method": "tts.replay", "params": {}})
            assert r9["ok"] is True and r9["result"]["replayed"] is True

            r10 = await svc.dispatch_request({
                "v": 1, "id": "m10", "method": "history.delete_conversation", "params": {"convId": new_cid}
            })
            assert r10["ok"] is True and r10["result"]["deleted"] == new_cid

        asyncio.run(_check_probe_methods())


def main() -> int:
    tests = [
        ("optional_import_guards", test_optional_import_guards),
        ("protocol_pairing_uri_and_mdns", test_protocol_pairing_uri_and_mdns),
        ("protocol_request_response_event_codecs", test_protocol_request_response_event_codecs),
        ("security_token_expiry_hash_only_and_rate_limit", test_security_token_expiry_hash_only_and_rate_limit),
        ("security_device_credentials_and_persistence", test_security_device_credentials_and_persistence),
        ("audio_bpat_and_wav_extraction", test_audio_bpat_and_wav_extraction),
        ("server_dispatch_offline_and_fake_mdns", test_server_dispatch_offline_and_fake_mdns),
        ("tls_and_wss_roundtrip_if_installed", test_tls_and_wss_roundtrip_if_installed),
        ("pairing_ui_offscreen_if_pyside6_installed", test_pairing_ui_offscreen_if_pyside6_installed),
        ("s8_probe_offline_smoke", test_s8_probe_offline_smoke),
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"\ncompanion s8 tests: {len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
