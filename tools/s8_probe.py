# -*- coding: utf-8 -*-
"""S8 真机联调独立测试台 CLI。

用途：
* 不启动完整桌宠/LLM/TTS，即可单独拉起符合 ``com.bandori.pet`` 协议的 WSS 服务；
* 自动打印局域网 IP、TLS ``pinSha256``、``bandoripet://pair?data=...`` 配对串与终端二维码；
* 内置全部 10 个 RPC 方法的内存模拟（含流式 ``generation.delta`` 与 48 kHz 提示音 BPAT 推流）；
* 支持运行时在 ``stream26``（26B 原版头）与 ``len8``（8B 简化头）间切换。

用法::

    .venv\\Scripts\\python.exe -X utf8 tools\\s8_probe.py --check
    .venv\\Scripts\\python.exe -X utf8 tools\\s8_probe.py --port 38474 --bpat-format stream26
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import logging
import math
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.companion import (  # noqa: E402
    DEFAULT_BPAT_FORMAT,
    DEFAULT_PORT,
    CompanionCallbacks,
    CompanionConfig,
    CompanionMethodError,
    CompanionService,
    compute_spki_pin_sha256,
    dependency_status,
    discover_local_ipv4_hosts,
    has_cryptography,
    normalize_bpat_format,
    normalize_tts_routing,
)
from host.companion.protocol import ERR_NOT_FOUND  # noqa: E402

log = logging.getLogger("s8_probe")


def generate_chime_wav(
    *,
    sample_rate: int = 48000,
    duration_s: float = 0.6,
    freq_hz: float = 523.25,
    amplitude: float = 0.25,
) -> bytes:
    """生成 48 kHz 单声道 16-bit PCM 提示音 WAV（纯标准库，用于真机音频通路验证）。"""
    total_samples = max(1, int(round(sample_rate * duration_s)))
    samples: list[int] = []
    fade = max(1, min(total_samples // 10, int(sample_rate * 0.02)))
    for i in range(total_samples):
        env = 1.0
        if i < fade:
            env = i / float(fade)
        elif i >= total_samples - fade:
            env = (total_samples - 1 - i) / float(fade)
        # 温和两音和弦（C5 + E5）
        t = i / float(sample_rate)
        val = 0.65 * math.sin(2.0 * math.pi * freq_hz * t) + 0.35 * math.sin(
            2.0 * math.pi * (freq_hz * 1.25) * t
        )
        sample = int(max(-32767, min(32767, round(val * env * amplitude * 32767.0))))
        samples.append(sample)

    pcm = struct.pack(f"<{len(samples)}h", *samples)
    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
    )
    data_chunk = struct.pack("<4sI", b"data", len(pcm)) + pcm
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    return struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE") + fmt_chunk + data_chunk


def render_ascii_qr(uri: str) -> str:
    """用 ``qrcode`` 生成终端可扫 ASCII 二维码；未安装时返回提示。"""
    try:
        import qrcode  # noqa: PLC0415
        from qrcode.constants import ERROR_CORRECT_M  # noqa: PLC0415
    except ImportError:
        return "(未安装 qrcode，无法绘制终端二维码；请直接使用上方 bandoripet://pair 链接)"

    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=1, border=4)
    qr.add_data(uri)
    qr.make(fit=True)
    buf = io.StringIO()
    qr.print_ascii(out=buf, invert=True)
    return buf.getvalue().rstrip()


class ProbeMemoryState:
    """联调测试台的内存态会话与消息模拟（不碰真实 mashiro.db）。"""

    def __init__(self, character_id: str = "mashiro") -> None:
        self.character_id = character_id
        self.current_conv_id = 1
        self._next_conv_id = 2
        self._next_msg_id = 2
        now_ms = int(time.time() * 1000)
        self.conversations: dict[int, dict[str, Any]] = {
            1: {
                "id": 1,
                "characterId": character_id,
                "title": "S8 真机联调会话",
                "updatedAt": now_ms,
            }
        }
        self.messages: dict[int, list[dict[str, Any]]] = {
            1: [
                {
                    "id": 1,
                    "convId": 1,
                    "role": "assistant",
                    "content": "这里是 MashiroPet S8 联调测试台，连接成功啦。",
                    "createdAt": now_ms,
                }
            ]
        }
        self.last_wav: bytes = generate_chime_wav()
        self.last_utterance_id: str = "probe-init"

    def snapshot(self) -> dict[str, Any]:
        conv_id = self.current_conv_id
        msgs = list(self.messages.get(conv_id, []))[-40:]
        return {
            "characterId": self.character_id,
            "currentConvId": conv_id,
            "generating": False,
            "conversations": sorted(self.conversations.values(), key=lambda c: c["id"], reverse=True),
            "messages": msgs,
        }

    def add_message(self, conv_id: int, role: str, content: str) -> dict[str, Any]:
        mid = self._next_msg_id
        self._next_msg_id += 1
        now_ms = int(time.time() * 1000)
        item = {
            "id": mid,
            "convId": conv_id,
            "role": role,
            "content": content,
            "createdAt": now_ms,
        }
        self.messages.setdefault(conv_id, []).append(item)
        if conv_id in self.conversations:
            self.conversations[conv_id]["updatedAt"] = now_ms
            if role == "user" and self.conversations[conv_id]["title"] in ("", "新聊天"):
                self.conversations[conv_id]["title"] = content[:32]
        return item


def build_probe_service(
    *,
    host: str = "0.0.0.0",
    port: int = DEFAULT_PORT,
    device_name: str = "MashiroPet Probe",
    identity_dir: Path | str | None = None,
    bpat_format: str = DEFAULT_BPAT_FORMAT,
    tts_routing: str = "origin",
    mdns_enabled: bool = True,
) -> tuple[CompanionService, ProbeMemoryState]:
    """构建带完整 10 方法内存模拟回调的 ``CompanionService``（便于测试与 CLI 共用）。"""
    state = ProbeMemoryState()
    svc_holder: list[CompanionService] = []

    async def on_state_get(_params: dict[str, Any]) -> dict[str, Any]:
        return state.snapshot()

    async def on_history_list(_params: dict[str, Any]) -> dict[str, Any]:
        return {
            "conversations": sorted(
                state.conversations.values(), key=lambda c: c["id"], reverse=True
            )
        }

    async def on_history_messages(params: dict[str, Any]) -> dict[str, Any]:
        cid = int(params.get("convId") or state.current_conv_id)
        if cid not in state.conversations:
            raise CompanionMethodError(ERR_NOT_FOUND, f"conversation {cid} not found")
        return {"convId": cid, "messages": list(state.messages.get(cid, []))}

    async def on_chat_select(params: dict[str, Any]) -> dict[str, Any]:
        cid = int(params.get("convId") or 0)
        if cid not in state.conversations:
            raise CompanionMethodError(ERR_NOT_FOUND, f"conversation {cid} not found")
        state.current_conv_id = cid
        return {"convId": cid}

    async def on_chat_new(params: dict[str, Any]) -> dict[str, Any]:
        cid = state._next_conv_id
        state._next_conv_id += 1
        title = str(params.get("title") or "新聊天")
        state.conversations[cid] = {
            "id": cid,
            "characterId": state.character_id,
            "title": title,
            "updatedAt": int(time.time() * 1000),
        }
        state.messages[cid] = []
        state.current_conv_id = cid
        return {"convId": cid}

    async def on_chat_send(params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text") or "").strip()
        if not text:
            raise CompanionMethodError("INVALID_PARAMS", "text must not be empty")
        cid = int(params.get("convId") or state.current_conv_id)
        if cid not in state.conversations:
            cid = state.current_conv_id
        state.add_message(cid, "user", text)

        svc = svc_holder[0]
        turn_id = f"probe-turn-{int(time.time() * 1000)}"
        reply = f"【S8测试台回声】收到：{text}"

        async def _simulate_turn() -> None:
            midpoint = max(1, len(reply) // 2)
            await svc.emit_generation_delta(turn_id=turn_id, text=reply[:midpoint], done=False)
            await asyncio.sleep(0.05)
            await svc.emit_generation_delta(turn_id=turn_id, text=reply[midpoint:], done=False)
            await svc.emit_generation_delta(turn_id=turn_id, text="", done=True)
            state.add_message(cid, "assistant", reply)
            await svc.emit_state_changed(state.snapshot())
            utt_id = f"utt-{int(time.time() * 1000)}"
            wav = generate_chime_wav()
            state.last_wav = wav
            state.last_utterance_id = utt_id
            await svc.emit_tts_wav(wav, utterance_id=utt_id, text=reply)

        asyncio.create_task(_simulate_turn())
        return {"accepted": True, "convId": cid, "turnId": turn_id}

    async def on_chat_stop(_params: dict[str, Any]) -> dict[str, Any]:
        svc = svc_holder[0]
        await svc.emit_tts_stopped(utterance_id=state.last_utterance_id, reason="chat.stop")
        return {"stopped": True}

    async def on_chat_retry(params: dict[str, Any]) -> dict[str, Any]:
        cid = int(params.get("convId") or state.current_conv_id)
        msgs = state.messages.get(cid, [])
        last_user = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "重试问候")
        return await on_chat_send({"convId": cid, "text": last_user})

    async def on_history_delete_conversation(params: dict[str, Any]) -> dict[str, Any]:
        cid = int(params.get("convId") or 0)
        if cid not in state.conversations:
            raise CompanionMethodError(ERR_NOT_FOUND, f"conversation {cid} not found")
        state.conversations.pop(cid, None)
        state.messages.pop(cid, None)
        if not state.conversations:
            await on_chat_new({})
        elif state.current_conv_id == cid:
            state.current_conv_id = max(state.conversations.keys())
        return {"deleted": cid, "currentConvId": state.current_conv_id}

    async def on_tts_replay(params: dict[str, Any]) -> dict[str, Any]:
        svc = svc_holder[0]
        utt_id = str(params.get("utteranceId") or state.last_utterance_id)
        frames = await svc.emit_tts_wav(state.last_wav, utterance_id=utt_id, text="重播测试提示音")
        return {"replayed": True, "utteranceId": utt_id, "frames": frames}

    callbacks = CompanionCallbacks(
        state_get=on_state_get,
        history_list=on_history_list,
        history_messages=on_history_messages,
        chat_select=on_chat_select,
        chat_new=on_chat_new,
        chat_send=on_chat_send,
        chat_stop=on_chat_stop,
        chat_retry=on_chat_retry,
        history_delete_conversation=on_history_delete_conversation,
        tts_replay=on_tts_replay,
        on_device_connected=lambda dev_id: print(f"\n[probe] 手机已连接: deviceId={dev_id}", flush=True),
        on_device_disconnected=lambda dev_id: print(f"\n[probe] 手机已断开: deviceId={dev_id}", flush=True),
    )

    cfg = CompanionConfig(
        enabled=True,
        host=host,
        port=port,
        device_name=device_name,
        identity_dir=identity_dir or (APP_ROOT / "_data" / "companion-probe"),
        mdns_enabled=mdns_enabled,
        bpat_format=normalize_bpat_format(bpat_format),
        tts_routing=normalize_tts_routing(tts_routing),
    )
    svc = CompanionService(cfg, callbacks=callbacks)
    svc_holder.append(svc)
    return svc, state


def _check_tcp_bindable(host: str, port: int) -> tuple[bool, str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return True, f"TCP {host}:{port} 可绑定"
    except OSError as exc:
        return False, f"TCP {host}:{port} 绑定失败（可能被占用）：{exc}"
    finally:
        sock.close()


def run_check(args: argparse.Namespace) -> int:
    """纯离线连通与依赖自检（不长期驻留）。"""
    status = dependency_status()
    hosts = discover_local_ipv4_hosts()
    svc, _ = build_probe_service(
        host=args.host,
        port=args.port,
        device_name=args.name,
        identity_dir=args.identity_dir,
        bpat_format=args.bpat_format,
        tts_routing=args.tts_routing,
        mdns_enabled=not args.no_mdns,
    )
    pin_override = None if has_cryptography() else compute_spki_pin_sha256(b"probe-offline-check")
    bundle_port = int(args.port) if int(args.port or 0) > 0 else DEFAULT_PORT
    bundle = svc.get_pairing_bundle(hosts=hosts, port=bundle_port, pin_sha256=pin_override)
    bind_ok, bind_msg = _check_tcp_bindable(args.host, args.port)

    print("=== MashiroPet S8 真机联调测试台 · 环境自检 ===")
    print(f"可选依赖状态：{status}")
    print(f"局域网 IPv4：{hosts}")
    print(f"端口检测：{bind_msg}")
    print(f"BPAT 帧格式：{svc.config.bpat_format} | tts_routing：{svc.config.tts_routing}")
    print(f"pinSha256：{bundle['pinSha256']}{' (离线占位)' if pin_override else ''}")
    print(f"示例配对 URI：{bundle['uri']}")
    if args.qr_ascii:
        print("\n" + render_ascii_qr(bundle["uri"]))
    if not status["aiohttp"] or not status["cryptography"]:
        print("\n[提示] 启动真实 WSS 需要安装：pip install aiohttp cryptography")
    return 0 if bind_ok or args.port == 0 else 0


async def _run_live(args: argparse.Namespace) -> int:
    svc, state = build_probe_service(
        host=args.host,
        port=args.port,
        device_name=args.name,
        identity_dir=args.identity_dir,
        bpat_format=args.bpat_format,
        tts_routing=args.tts_routing,
        mdns_enabled=not args.no_mdns,
    )
    port = await svc.start()

    def _print_pairing() -> None:
        bundle = svc.get_pairing_bundle(port=port)
        print("\n=== 配对信息（120 秒有效，一次性） ===", flush=True)
        print(f"WSS 地址：wss://<host>:{port}/v1/ws | hosts={bundle['hosts']}", flush=True)
        print(f"pinSha256：{bundle['pinSha256']}", flush=True)
        print(f"BPAT 格式：{svc.config.bpat_format} | tts_routing：{svc.config.tts_routing}", flush=True)
        print(f"配对链接：{bundle['uri']}", flush=True)
        print(render_ascii_qr(bundle["uri"]), flush=True)
        print("指令：/qr 刷新二维码 | /tts [文本] 推提示音 | /stop 打断 | /bpat stream26|len8 | /devices | /quit\n", flush=True)

    _print_pairing()

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    cmd_q: asyncio.Queue[str | None] = asyncio.Queue()

    def _stdin_worker() -> None:
        try:
            while not stop_event.is_set():
                line = sys.stdin.readline()
                if not line:
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(cmd_q.put_nowait, None)
                    return
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(cmd_q.put_nowait, line.strip())
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_stdin_worker, name="s8-probe-stdin", daemon=True).start()

    try:
        while not stop_event.is_set():
            try:
                cmd = await asyncio.wait_for(cmd_q.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if cmd is None:
                await stop_event.wait()
                break
            if not cmd:
                continue
            if cmd in ("/quit", "/exit", "quit", "exit"):
                break
            if cmd == "/qr":
                _print_pairing()
            elif cmd == "/devices":
                print(
                    f"[probe] 在线={svc.connected_devices} | 已配对={svc.security.devices.list_devices()}",
                    flush=True,
                )
            elif cmd.startswith("/bpat "):
                fmt = normalize_bpat_format(cmd.split(None, 1)[1])
                svc.config.bpat_format = fmt
                print(f"[probe] 已切换 BPAT 格式为：{fmt}", flush=True)
            elif cmd == "/stop":
                sent = await svc.emit_tts_stopped(utterance_id=state.last_utterance_id, reason="probe /stop")
                print(f"[probe] 已发送 tts.stopped（设备数={sent}）", flush=True)
            elif cmd == "/tts" or cmd.startswith("/tts "):
                text = cmd[4:].strip() or "测试语音提示音"
                wav = generate_chime_wav()
                state.last_wav = wav
                utt_id = f"probe-{int(time.time() * 1000)}"
                state.last_utterance_id = utt_id
                frames = await svc.emit_tts_wav(wav, utterance_id=utt_id, text=text)
                print(
                    f"[probe] 已推送 BPAT 音频：format={svc.config.bpat_format} frames={frames} 设备={svc.connected_devices}",
                    flush=True,
                )
            elif cmd == "/help":
                print("可用命令：/qr | /tts [文本] | /stop | /bpat stream26|len8 | /devices | /quit", flush=True)
            else:
                print(f"未知命令：{cmd}（输入 /help 查看）", flush=True)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        stop_event.set()
        await svc.stop()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MashiroPet S8 真机联调独立测试台")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--name", default="MashiroPet Probe", help="设备展示名")
    parser.add_argument("--identity-dir", default=None, help="证书与设备凭证持久化目录")
    parser.add_argument(
        "--bpat-format",
        default=DEFAULT_BPAT_FORMAT,
        choices=["stream26", "len8"],
        help="BPAT 帧头格式：stream26（26B 原版头，默认）或 len8（8B 简化头）",
    )
    parser.add_argument(
        "--tts-routing",
        default="origin",
        choices=["origin", "both"],
        help="TTS 路由模式（origin / both）",
    )
    parser.add_argument("--no-mdns", action="store_true", help="禁用 mDNS 广播")
    parser.add_argument("--check", action="store_true", help="仅做离线环境与配对 URI 自检并退出")
    parser.add_argument("--qr-ascii", action="store_true", help="--check 时同时打印 ASCII 二维码")
    parser.add_argument("--verbose", action="store_true", help="打印 DEBUG 级别日志")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.check:
        return run_check(args)
    try:
        return asyncio.run(_run_live(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
