# -*- coding: utf-8 -*-
"""S8 双端服务端：``aiohttp`` WSS 服务 + ``zeroconf`` mDNS 广播 + 回调桥接。

依赖守卫
--------
``aiohttp``、``cryptography``、``zeroconf`` 全部采用**延迟/可选导入**：
* 模块级 ``import host.companion.server`` 不需要上述依赖；
* ``CompanionService.get_pairing_bundle()`` 在显式传入 ``pin_sha256`` 时可纯离线运行；
* 仅当调用 ``start()`` 启动真实 WSS 服务时校验 ``aiohttp`` 与 ``cryptography``；
* ``zeroconf`` 缺失或广播受阻时仅记 warning 并优雅降级（仍可通过二维码/手动地址连接）。
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import inspect
import logging
import socket
import uuid
import weakref
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .audio_bpat import (
    BPAT_FORMAT_LEN8,
    DEFAULT_BPAT_FORMAT,
    DEFAULT_CHUNK_BYTES,
    TTS_ROUTING_ORIGIN,
    BpatError,
    chunk_pcm_s16le,
    extract_pcm_s16le_from_wav,
    normalize_bpat_format,
    normalize_tts_routing,
    pack_bpat_frame,
    pack_bpat_stream_frame,
)
from .protocol import (
    DEFAULT_PORT,
    ERR_INTERNAL,
    ERR_NOT_AVAILABLE,
    MDNS_SERVICE_TYPE,
    PAIR_PATH,
    PROTOCOL_VERSION,
    WS_PATH,
    CompanionProtocolError,
    build_mdns_txt,
    build_pairing_payload,
    decode_request,
    encode_event_json,
    encode_pairing_uri,
    encode_response_error,
    encode_response_ok,
    is_origin_rejected,
    mdns_service_name,
)
from .security import (
    DEFAULT_PAIRING_TTL_S,
    CompanionDependencyError,
    CompanionSecurityManager,
)

log = logging.getLogger("host.companion.server")

__all__ = [
    "CompanionCallbacks",
    "CompanionConfig",
    "CompanionMethodError",
    "CompanionService",
    "MdnsAdvertiser",
    "discover_local_ipv4_hosts",
    "has_aiohttp",
    "has_zeroconf",
    "require_aiohttp",
    "require_zeroconf",
]


def has_aiohttp() -> bool:
    """检查 ``aiohttp`` 是否已安装（无导入副作用）。"""
    return importlib.util.find_spec("aiohttp") is not None


def has_zeroconf() -> bool:
    """检查 ``zeroconf`` 是否已安装（无导入副作用）。"""
    return importlib.util.find_spec("zeroconf") is not None


def require_aiohttp() -> Any:
    try:
        import aiohttp  # noqa: PLC0415
        from aiohttp import web  # noqa: F401, PLC0415
        return aiohttp
    except ImportError as exc:  # pragma: no cover
        raise CompanionDependencyError(
            "缺少依赖 aiohttp，无法启动双端 WSS 服务；请先安装：pip install aiohttp>=3.9"
        ) from exc


def require_zeroconf() -> Any:
    try:
        import zeroconf  # noqa: PLC0415
        return zeroconf
    except ImportError as exc:  # pragma: no cover
        raise CompanionDependencyError(
            "缺少依赖 zeroconf，无法进行 mDNS 局域网发现；请先安装：pip install zeroconf>=0.131"
        ) from exc


class CompanionMethodError(RuntimeError):
    """方法处理器显式抛出的业务错误（映射为协议 error 信封）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code or ERR_INTERNAL)
        self.message = str(message or "")


def _cfg_get(cfg: Any, dotted: str, default: Any = None) -> Any:
    if cfg is None:
        return default
    getter = getattr(cfg, "get", None)
    if callable(getter):
        try:
            # ConfigManager.get 支持点分键；普通 dict 只支持顶层键
            if "." in dotted and isinstance(cfg, Mapping):
                node: Any = cfg
                for part in dotted.split("."):
                    if not isinstance(node, Mapping) or part not in node:
                        return default
                    node = node[part]
                return node
            return getter(dotted, default)
        except Exception:  # noqa: BLE001
            return default
    return default


@dataclass(slots=True)
class CompanionConfig:
    """Companion 服务配置快照（可从 ``ConfigManager`` 或默认构造）。"""

    enabled: bool = False
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    character_id: str = "mashiro"
    device_name: str = "MashiroPet Desktop"
    identity_dir: Path | str | None = None
    mdns_enabled: bool = True
    pairing_ttl_s: float = DEFAULT_PAIRING_TTL_S
    max_devices: int = 1
    tts_routing: str = TTS_ROUTING_ORIGIN
    bpat_format: str = DEFAULT_BPAT_FORMAT
    bpat_chunk_bytes: int = DEFAULT_CHUNK_BYTES
    bpat_pace_s: float = 0.012
    ws_heartbeat_s: float = 20.0

    @classmethod
    def from_config(cls, cfg: Any = None) -> "CompanionConfig":
        raw_port = _cfg_get(cfg, "companion.port", DEFAULT_PORT)
        try:
            port = int(raw_port if raw_port is not None else DEFAULT_PORT)
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        raw_ttl = _cfg_get(cfg, "companion.pairing_ttl_s", DEFAULT_PAIRING_TTL_S)
        try:
            ttl_s = max(10.0, float(raw_ttl or DEFAULT_PAIRING_TTL_S))
        except (TypeError, ValueError):
            ttl_s = DEFAULT_PAIRING_TTL_S
        raw_max_dev = _cfg_get(cfg, "companion.max_devices", 1)
        try:
            max_devices = max(1, int(raw_max_dev or 1))
        except (TypeError, ValueError):
            max_devices = 1
        raw_chunk = _cfg_get(cfg, "companion.bpat_chunk_bytes", DEFAULT_CHUNK_BYTES)
        try:
            chunk_bytes = max(1024, int(raw_chunk or DEFAULT_CHUNK_BYTES))
        except (TypeError, ValueError):
            chunk_bytes = DEFAULT_CHUNK_BYTES
        raw_pace = _cfg_get(cfg, "companion.bpat_pace_s", 0.012)
        try:
            pace_s = max(0.0, float(0.012 if raw_pace is None else raw_pace))
        except (TypeError, ValueError):
            pace_s = 0.012

        identity_raw = _cfg_get(cfg, "companion.identity_dir", None)
        identity_dir = str(identity_raw).strip() if identity_raw else None
        return cls(
            enabled=bool(_cfg_get(cfg, "companion.enabled", False)),
            host=str(_cfg_get(cfg, "companion.host", "0.0.0.0") or "0.0.0.0").strip(),
            port=max(0, min(65535, port)),
            character_id=str(_cfg_get(cfg, "models.active_character", "mashiro") or "mashiro").strip(),
            device_name=str(
                _cfg_get(cfg, "companion.device_name", "MashiroPet Desktop") or "MashiroPet Desktop"
            ).strip(),
            identity_dir=identity_dir,
            mdns_enabled=bool(_cfg_get(cfg, "companion.mdns", True)),
            pairing_ttl_s=ttl_s,
            max_devices=max_devices,
            tts_routing=normalize_tts_routing(_cfg_get(cfg, "companion.tts_routing", TTS_ROUTING_ORIGIN)),
            bpat_format=normalize_bpat_format(_cfg_get(cfg, "companion.bpat_format", DEFAULT_BPAT_FORMAT)),
            bpat_chunk_bytes=chunk_bytes,
            bpat_pace_s=pace_s,
            ws_heartbeat_s=max(5.0, float(_cfg_get(cfg, "companion.ws_heartbeat_s", 20.0) or 20.0)),
        )


MethodHandler = Callable[..., Awaitable[Any] | Any]


@dataclass(slots=True)
class CompanionCallbacks:
    """宿主（Integration / Brain / DB / TTS）向 CompanionService 注入的回调表。"""

    state_get: MethodHandler | None = None
    history_list: MethodHandler | None = None
    history_messages: MethodHandler | None = None
    chat_select: MethodHandler | None = None
    chat_new: MethodHandler | None = None
    chat_send: MethodHandler | None = None
    chat_stop: MethodHandler | None = None
    chat_retry: MethodHandler | None = None
    history_delete_conversation: MethodHandler | None = None
    tts_replay: MethodHandler | None = None
    on_device_connected: Callable[[str], Awaitable[None] | None] | None = None
    on_device_disconnected: Callable[[str], Awaitable[None] | None] | None = None

    def handler_for(self, method: str) -> MethodHandler | None:
        mapping: dict[str, MethodHandler | None] = {
            "state.get": self.state_get,
            "history.list": self.history_list,
            "history.messages": self.history_messages,
            "chat.select": self.chat_select,
            "chat.new": self.chat_new,
            "chat.send": self.chat_send,
            "chat.stop": self.chat_stop,
            "chat.retry": self.chat_retry,
            "history.delete_conversation": self.history_delete_conversation,
            "tts.replay": self.tts_replay,
        }
        return mapping.get(method)


def discover_local_ipv4_hosts() -> list[str]:
    """探测本机局域网 IPv4 地址列表（纯标准库，不发真实外网包）。"""
    found: list[str] = []

    def _add(ip: str) -> None:
        s = str(ip or "").strip()
        if not s or ":" in s or s.startswith("127.") or s.startswith("169.254."):
            return
        if s not in found:
            found.append(s)

    # 1) 通过路由表探测默认出网接口 IP（UDP connect 不发包）
    for target in ("192.0.2.1", "10.255.255.255"):
        with contextlib.suppress(OSError):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect((target, 1))
                _add(sock.getsockname()[0])
            finally:
                sock.close()

    # 2) 主机名解析补充多网卡地址
    with contextlib.suppress(OSError):
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            _add(info[4][0])

    return found or ["127.0.0.1"]


def _accepts_context_kwarg(handler: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(handler)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == "context" and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


# --------------------------------------------------------------------------- #
# mDNS 广播（zeroconf 可选，在 executor 线程中注册/注销）
# --------------------------------------------------------------------------- #
class MdnsAdvertiser:
    """``_bandoripet._tcp.local.`` mDNS 服务广播包装器。"""

    def __init__(self, zeroconf_factory: Callable[[], Any] | None = None) -> None:
        self._zc_factory = zeroconf_factory
        self._zc: Any = None
        self._info: Any = None
        self.active = False

    def _register_sync(
        self,
        *,
        instance_id: str,
        name: str,
        port: int,
        addresses: Sequence[str],
    ) -> bool:
        if self._zc_factory is not None:
            zc_mod = None
            zc = self._zc_factory()
        else:
            zc_mod = require_zeroconf()
            zc = zc_mod.Zeroconf()

        txt = build_mdns_txt(instance_id=instance_id, name=name, v=PROTOCOL_VERSION)
        svc_name = mdns_service_name(instance_id, name)
        packed_addrs = []
        for ip in addresses:
            with contextlib.suppress(OSError):
                packed_addrs.append(socket.inet_aton(ip))
        if not packed_addrs:
            packed_addrs.append(socket.inet_aton("127.0.0.1"))

        if zc_mod is not None:
            info = zc_mod.ServiceInfo(
                MDNS_SERVICE_TYPE,
                svc_name,
                addresses=packed_addrs,
                port=int(port),
                properties={k: v.encode("utf-8") for k, v in txt.items()},
                server=f"{svc_name.split('.')[0]}.local.",
            )
        else:
            # 注入测试桩场景
            info = {
                "type": MDNS_SERVICE_TYPE,
                "name": svc_name,
                "port": int(port),
                "addresses": list(addresses),
                "properties": txt,
            }

        zc.register_service(info)
        self._zc = zc
        self._info = info
        self.active = True
        log.info("[companion.mdns] mDNS 已注册：%s port=%d hosts=%s", svc_name, port, list(addresses))
        return True

    def _unregister_sync(self) -> None:
        zc, info = self._zc, self._info
        self._zc = None
        self._info = None
        self.active = False
        if zc is None:
            return
        with contextlib.suppress(Exception):
            if info is not None:
                zc.unregister_service(info)
        with contextlib.suppress(Exception):
            zc.close()
        log.info("[companion.mdns] mDNS 已注销")

    async def start(
        self,
        *,
        instance_id: str,
        name: str,
        port: int,
        addresses: Sequence[str],
    ) -> bool:
        if self._zc_factory is None and not has_zeroconf():
            log.warning(
                "[companion.mdns] 未安装 zeroconf，跳过 mDNS 广播（仍可通过二维码/手动地址配对）"
            )
            return False
        try:
            return await asyncio.to_thread(
                self._register_sync,
                instance_id=instance_id,
                name=name,
                port=port,
                addresses=addresses,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("[companion.mdns] mDNS 注册失败（忽略，不影响扫码直连）：%s", exc)
            self._unregister_sync()
            return False

    async def stop(self) -> None:
        await asyncio.to_thread(self._unregister_sync)


# --------------------------------------------------------------------------- #
# CompanionService（aiohttp WSS + 鉴权 + 请求分发 + 事件/BPAT 推送）
# --------------------------------------------------------------------------- #
class CompanionService:
    """MashiroPet 双端伴游服务（``wss://<host>:38474/v1/ws``）。"""

    def __init__(
        self,
        config: CompanionConfig | None = None,
        *,
        callbacks: CompanionCallbacks | None = None,
        security: CompanionSecurityManager | None = None,
        mdns: MdnsAdvertiser | None = None,
    ) -> None:
        self.config = config or CompanionConfig()
        self.callbacks = callbacks or CompanionCallbacks()
        self.security = security or CompanionSecurityManager(
            self.config.identity_dir,
            device_name=self.config.device_name,
            pairing_ttl_s=self.config.pairing_ttl_s,
            max_devices=self.config.max_devices,
        )
        self.mdns = mdns or MdnsAdvertiser()

        self._app: Any = None
        self._runner: Any = None
        self._site: Any = None
        self._bound_port: int = int(self.config.port)
        self._running = False
        self._seq = 0
        self._tts_generation = 0

        self._clients: dict[str, Any] = {}
        self._client_locks: dict[str, asyncio.Lock] = {}
        self._ws_tasks: weakref.WeakSet[Any] = weakref.WeakSet()

    @property
    def running(self) -> bool:
        return self._running

    @property
    def port(self) -> int:
        return self._bound_port

    @property
    def connected_devices(self) -> list[str]:
        return list(self._clients.keys())

    @property
    def has_connected_device(self) -> bool:
        return bool(self._clients)

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    # -- 二维码配对数据 --------------------------------------------------- #
    def get_pairing_bundle(
        self,
        *,
        hosts: Sequence[str] | None = None,
        port: int | None = None,
        pin_sha256: str | None = None,
        ttl_s: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """签发一次性配对 token 并构造 ``bandoripet://pair?data=...``。

        ``pin_sha256`` 为空时从持久化自签 EC P-256 证书现算（需要 ``cryptography``）。
        测试可显式传入 ``pin_sha256`` 实现纯离线构造。
        """
        pin = str(pin_sha256 or "").strip()
        if not pin:
            pin = self.security.ensure_certificate().pin_sha256

        host_list = list(hosts) if hosts else discover_local_ipv4_hosts()
        target_port = int(port if port is not None else (self._bound_port or self.config.port or DEFAULT_PORT))
        token, expires_at = self.security.issue_pairing_token(ttl_s=ttl_s, now=now)
        payload = build_pairing_payload(
            instance_id=self.security.instance_id,
            name=self.config.device_name,
            hosts=host_list,
            port=target_port,
            pin_sha256=pin,
            token=token,
            expires_at=expires_at,
        )
        uri = encode_pairing_uri(payload)
        return {
            "uri": uri,
            "payload": payload,
            "pinSha256": pin,
            "expiresAt": int(expires_at),
            "port": target_port,
            "hosts": payload["hosts"],
        }

    # -- 生命周期：start / stop ------------------------------------------- #
    async def start(self) -> int:
        """启动 WSS 服务端并尝试广播 mDNS；返回实际监听端口。"""
        if self._running:
            return self._bound_port

        aiohttp = require_aiohttp()
        web = aiohttp.web
        ssl_ctx = self.security.create_ssl_context()

        app = web.Application()
        app.router.add_get("/health", self._http_health)
        app.router.add_post(PAIR_PATH, self._http_pair)
        app.router.add_get(WS_PATH, self._ws_handler)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(
                runner,
                host=self.config.host,
                port=int(self.config.port),
                ssl_context=ssl_ctx,
            )
            await site.start()
        except Exception:
            await runner.cleanup()
            raise

        self._app = app
        self._runner = runner
        self._site = site
        self._bound_port = self._resolve_bound_port(site)
        self._running = True

        if self.config.mdns_enabled:
            await self.mdns.start(
                instance_id=self.security.instance_id,
                name=self.config.device_name,
                port=self._bound_port,
                addresses=discover_local_ipv4_hosts(),
            )

        log.info(
            "[companion] WSS 服务已启动：wss://%s:%d%s (pinSha256=%s, routing=%s)",
            self.config.host,
            self._bound_port,
            WS_PATH,
            self.security.ensure_certificate().pin_sha256,
            self.config.tts_routing,
        )
        return self._bound_port

    @staticmethod
    def _resolve_bound_port(site: Any) -> int:
        server = getattr(site, "_server", None)
        sockets = getattr(server, "sockets", None) or ()
        for sock in sockets:
            with contextlib.suppress(Exception):
                return int(sock.getsockname()[1])
        return DEFAULT_PORT

    async def stop(self) -> None:
        """优雅关闭 WSS 服务与 mDNS 广播（幂等）。"""
        if not self._running and self._runner is None:
            return
        self._running = False

        with contextlib.suppress(Exception):
            await self.mdns.stop()

        for device_id in list(self._clients.keys()):
            ws = self._clients.pop(device_id, None)
            self._client_locks.pop(device_id, None)
            if ws is not None:
                with contextlib.suppress(Exception):
                    await ws.close(code=1001, message=b"server shutdown")

        runner = self._runner
        self._runner = None
        self._site = None
        self._app = None
        if runner is not None:
            with contextlib.suppress(Exception):
                await runner.cleanup()
        log.info("[companion] WSS 服务已停止")

    # -- HTTP / WS 端点 --------------------------------------------------- #
    async def _http_health(self, request: Any) -> Any:
        from aiohttp import web  # noqa: PLC0415

        if is_origin_rejected(request.headers):
            return web.json_response(
                {"v": PROTOCOL_VERSION, "ok": False, "error": {"code": "FORBIDDEN", "message": "Origin rejected"}},
                status=403,
            )
        return web.json_response({
            "v": PROTOCOL_VERSION,
            "ok": True,
            "instanceId": self.security.instance_id,
            "name": self.config.device_name,
            "port": self._bound_port,
            "connectedDevices": self.connected_devices,
        })

    async def _http_pair(self, request: Any) -> Any:
        from aiohttp import web  # noqa: PLC0415

        if is_origin_rejected(request.headers):
            return web.json_response(
                {"v": PROTOCOL_VERSION, "ok": False, "error": {"code": "FORBIDDEN", "message": "Origin header rejected"}},
                status=403,
            )
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        if not isinstance(body, dict):
            body = {}

        token = str(body.get("token") or "").strip()
        if not token:
            auth = str(request.headers.get("Authorization") or "")
            if auth.lower().startswith("bearer "):
                token = auth.split(None, 1)[1].strip()
        device_id = str(body.get("deviceId") or request.headers.get("X-Bandori-Device") or "").strip() or None
        device_name = str(body.get("deviceName") or "").strip()
        client_ip = str(request.remote or "unknown")

        ok, reason, result = self.security.complete_pairing(
            token,
            client_ip=client_ip,
            device_id=device_id,
            device_name=device_name,
        )
        if not ok:
            status = 429 if reason == "rate_limited" else 401
            code = "RATE_LIMITED" if reason == "rate_limited" else "UNAUTHORIZED"
            return web.json_response(
                {"v": PROTOCOL_VERSION, "ok": False, "error": {"code": code, "message": reason}},
                status=status,
            )

        for evicted_id in result.pop("evictedDeviceIds", []):
            await self._disconnect_device(evicted_id, code=4003, reason=b"device evicted")

        cert_info = self.security.ensure_certificate()
        result.update({
            "instanceId": self.security.instance_id,
            "name": self.config.device_name,
            "pinSha256": cert_info.pin_sha256,
        })
        return web.json_response({"v": PROTOCOL_VERSION, "ok": True, "result": result})

    async def _ws_handler(self, request: Any) -> Any:
        from aiohttp import WSMsgType, web  # noqa: PLC0415

        # 1) 浏览器 Origin 头直接 403
        if is_origin_rejected(request.headers):
            log.warning("[companion] 拒绝带 Origin 头的 WS 连接：%s", request.headers.get("Origin"))
            return web.Response(status=403, text="Forbidden: Origin header not allowed")

        client_ip = str(request.remote or "unknown")
        issued_credential = ""
        ok, reason, device_id = self.security.authenticate_headers(request.headers)

        # 2) 兼容直接携带一次性配对 token 建连的客户端路径
        if not ok:
            pair_token = str(request.query.get("token") or "").strip()
            if not pair_token and reason in ("missing_device_id", "unknown_device"):
                auth = str(request.headers.get("Authorization") or "")
                if auth.lower().startswith("bearer "):
                    pair_token = auth.split(None, 1)[1].strip()
            if pair_token:
                dev_hint = str(request.headers.get("X-Bandori-Device") or "").strip() or None
                dev_name = str(request.headers.get("X-Bandori-Device-Name") or "").strip()
                pair_ok, pair_reason, pair_res = self.security.complete_pairing(
                    pair_token,
                    client_ip=client_ip,
                    device_id=dev_hint,
                    device_name=dev_name,
                )
                if not pair_ok:
                    status = 429 if pair_reason == "rate_limited" else 401
                    return web.Response(status=status, text=f"Pairing rejected: {pair_reason}")
                for evicted_id in pair_res.pop("evictedDeviceIds", []):
                    await self._disconnect_device(evicted_id, code=4003, reason=b"device evicted")
                device_id = str(pair_res["deviceId"])
                issued_credential = str(pair_res["credential"])
                ok = True

        if not ok or not device_id:
            return web.Response(status=401, text=f"Unauthorized: {reason}")

        # 3) 踢掉旧连接（单设备 / 重连替换）
        await self._disconnect_device(device_id, code=4000, reason=b"replaced")
        if len(self._clients) >= self.config.max_devices:
            for existing_id in list(self._clients.keys()):
                if len(self._clients) < self.config.max_devices:
                    break
                await self._disconnect_device(existing_id, code=4003, reason=b"max devices reached")

        ws = web.WebSocketResponse(heartbeat=self.config.ws_heartbeat_s, max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        self._clients[device_id] = ws
        self._client_locks[device_id] = asyncio.Lock()

        hello_data: dict[str, Any] = {
            "protocolVersion": PROTOCOL_VERSION,
            "instanceId": self.security.instance_id,
            "name": self.config.device_name,
            "characterId": self.config.character_id,
            "deviceId": device_id,
            "ttsRouting": self.config.tts_routing,
            "bpatFormat": normalize_bpat_format(self.config.bpat_format),
            "capabilities": {
                "audioBpat": True,
                "bpatFormat": normalize_bpat_format(self.config.bpat_format),
                "tts": True,
                "ttsReplay": self.callbacks.tts_replay is not None,
                "history": True,
            },
        }
        if issued_credential:
            hello_data["credential"] = issued_credential

        await self._send_text_to(device_id, encode_event_json(self.next_seq(), "session.hello", hello_data))
        if self.callbacks.on_device_connected is not None:
            with contextlib.suppress(Exception):
                await _maybe_await(self.callbacks.on_device_connected(device_id))

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    resp = await self.dispatch_request(
                        msg.data,
                        context={"device_id": device_id, "remote": client_ip, "origin": "companion"},
                    )
                    await self._send_json_to(device_id, resp)
                elif msg.type == WSMsgType.ERROR:
                    log.debug("[companion] WS error on device=%s: %s", device_id, ws.exception())
                    break
        finally:
            if self._clients.get(device_id) is ws:
                self._clients.pop(device_id, None)
                self._client_locks.pop(device_id, None)
            if device_id not in self._clients and self.callbacks.on_device_disconnected is not None:
                with contextlib.suppress(Exception):
                    await _maybe_await(self.callbacks.on_device_disconnected(device_id))
        return ws

    async def _disconnect_device(self, device_id: str, *, code: int = 4003, reason: bytes = b"revoked") -> bool:
        ws = self._clients.pop(device_id, None)
        self._client_locks.pop(device_id, None)
        if ws is None:
            return False
        with contextlib.suppress(Exception):
            await ws.close(code=code, message=reason)
        return True

    async def revoke_and_disconnect(self, device_id: str) -> bool:
        """吊销设备凭证并主动断开其活跃 WS（关闭码 4003）。"""
        revoked = self.security.devices.revoke(device_id)
        disconnected = await self._disconnect_device(device_id, code=4003, reason=b"device revoked")
        return revoked or disconnected

    # -- 请求分发（支持纯离线单测直接调用） ------------------------------- #
    async def dispatch_request(
        self,
        raw: str | bytes | Mapping[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """解析 WS 请求并调用对应回调，返回响应信封字典。"""
        try:
            req = decode_request(raw, validate_method=True)
        except CompanionProtocolError as exc:
            return encode_response_error(exc.req_id, exc.code, exc.message)

        handler = self.callbacks.handler_for(req.method)
        if handler is None:
            return encode_response_error(
                req.id,
                ERR_NOT_AVAILABLE,
                f"method {req.method!r} is not implemented",
            )

        try:
            if context is not None and _accepts_context_kwarg(handler):
                result = await _maybe_await(handler(dict(req.params), context=dict(context)))
            else:
                result = await _maybe_await(handler(dict(req.params)))
            return encode_response_ok(req.id, result)
        except CompanionMethodError as exc:
            return encode_response_error(req.id, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001
            log.exception("[companion] method %s 执行异常", req.method)
            return encode_response_error(req.id, ERR_INTERNAL, f"{type(exc).__name__}: {exc}")

    # -- 底层发送与序列化（单设备锁保护帧顺序） --------------------------- #
    async def _send_text_to(self, device_id: str, text: str) -> bool:
        ws = self._clients.get(device_id)
        lock = self._client_locks.get(device_id)
        if ws is None or lock is None:
            return False
        try:
            async with lock:
                if getattr(ws, "closed", False):
                    return False
                await ws.send_str(text)
            return True
        except Exception as exc:  # noqa: BLE001
            log.debug("[companion] 发送文本到 %s 失败：%s", device_id, exc)
            return False

    async def _send_json_to(self, device_id: str, obj: Mapping[str, Any]) -> bool:
        import json  # noqa: PLC0415

        return await self._send_text_to(device_id, json.dumps(dict(obj), ensure_ascii=False))

    def _target_device_ids(self, device_id: str | None = None) -> list[str]:
        if device_id:
            return [device_id] if device_id in self._clients else []
        return list(self._clients.keys())

    # -- 对外推送事件 / BPAT 音频流 --------------------------------------- #
    async def emit_event(
        self,
        event: str,
        data: Any = None,
        *,
        device_id: str | None = None,
    ) -> int:
        """推送一条协议事件到指定或全部已连接手机，返回成功发送的设备数。"""
        targets = self._target_device_ids(device_id)
        if not targets:
            return 0
        payload_text = encode_event_json(self.next_seq(), event, data)
        sent = 0
        for dev_id in targets:
            if await self._send_text_to(dev_id, payload_text):
                sent += 1
        return sent

    async def emit_generation_delta(
        self,
        *,
        turn_id: str,
        text: str,
        done: bool = False,
        character_id: str = "",
        trace: str = "",
        device_id: str | None = None,
    ) -> int:
        return await self.emit_event(
            "generation.delta",
            {
                "turnId": str(turn_id),
                "characterId": str(character_id or self.config.character_id),
                "text": str(text or ""),
                "done": bool(done),
                "trace": str(trace or ""),
            },
            device_id=device_id,
        )

    async def emit_state_changed(
        self,
        state: dict[str, Any],
        *,
        device_id: str | None = None,
    ) -> int:
        return await self.emit_event("state.changed", dict(state or {}), device_id=device_id)

    async def emit_tts_started(
        self,
        *,
        utterance_id: str,
        sample_rate: int,
        channels: int = 1,
        text: str = "",
        character_id: str = "",
        duration_ms: int | None = None,
        device_id: str | None = None,
    ) -> int:
        data: dict[str, Any] = {
            "utteranceId": str(utterance_id),
            "characterId": str(character_id or self.config.character_id),
            "sampleRate": int(sample_rate),
            "channels": int(channels),
            "encoding": "pcm_s16le",
            "text": str(text or ""),
        }
        if duration_ms is not None:
            data["durationMs"] = int(duration_ms)
        return await self.emit_event("tts.started", data, device_id=device_id)

    async def emit_tts_finished(
        self,
        *,
        utterance_id: str,
        interrupted: bool = False,
        character_id: str = "",
        frames: int = 0,
        device_id: str | None = None,
    ) -> int:
        return await self.emit_event(
            "tts.finished",
            {
                "utteranceId": str(utterance_id),
                "characterId": str(character_id or self.config.character_id),
                "interrupted": bool(interrupted),
                "frames": int(frames),
            },
            device_id=device_id,
        )

    async def emit_tts_error(
        self,
        *,
        utterance_id: str,
        code: str,
        message: str,
        character_id: str = "",
        device_id: str | None = None,
    ) -> int:
        return await self.emit_event(
            "tts.error",
            {
                "utteranceId": str(utterance_id),
                "characterId": str(character_id or self.config.character_id),
                "code": str(code or "TTS_ERROR"),
                "message": str(message or ""),
            },
            device_id=device_id,
        )

    async def emit_tts_stopped(
        self,
        *,
        utterance_id: str = "",
        character_id: str = "",
        reason: str = "",
        device_id: str | None = None,
    ) -> int:
        """打断手机端音频播放：递增 TTS 代际（立即终止在途 BPAT 推流）并下发 ``tts.stopped``。"""
        self._tts_generation += 1
        return await self.emit_event(
            "tts.stopped",
            {
                "utteranceId": str(utterance_id or ""),
                "characterId": str(character_id or self.config.character_id),
                "reason": str(reason or ""),
            },
            device_id=device_id,
        )

    async def emit_tts_wav(
        self,
        wav_bytes: bytes,
        *,
        utterance_id: str,
        text: str = "",
        character_id: str = "",
        chunk_bytes: int | None = None,
        bpat_format: str | None = None,
        stream_id: bytes | None = None,
        chunk_sequence: int = 0,
        pace_s: float | None = None,
        device_id: str | None = None,
    ) -> int:
        """把完整 WAV（含 V5 48 kHz wav）转为 ``tts.started`` + BPAT PCM 帧 + ``tts.finished``。

        * 按 ``bpat_format``（``"stream26"`` 26B 原版头或 ``"len8"`` 8B 简化头）封包；
        * 多帧发送支持轻量帧间节流（``pace_s`` / ``config.bpat_pace_s``），防止 WS 缓冲积压；
        * 若途中收到 ``emit_tts_stopped()``，立刻停止发送剩余帧并先补发 ``tts.finished(interrupted=True)``。
        """
        targets = self._target_device_ids(device_id)
        if not targets:
            return 0
        try:
            wav = extract_pcm_s16le_from_wav(wav_bytes)
        except BpatError as exc:
            await self.emit_tts_error(
                utterance_id=utterance_id,
                code="WAV_DECODE_ERROR",
                message=str(exc),
                character_id=character_id,
                device_id=device_id,
            )
            return 0

        fmt = normalize_bpat_format(bpat_format or self.config.bpat_format)
        step = int(chunk_bytes or self.config.bpat_chunk_bytes or DEFAULT_CHUNK_BYTES)
        pieces = list(chunk_pcm_s16le(wav.pcm_s16le, channels=wav.channels, chunk_bytes=step))
        sid = bytes(stream_id) if stream_id is not None else uuid.uuid4().bytes
        if len(sid) != 16:
            sid = uuid.uuid5(uuid.NAMESPACE_OID, f"bpat:{utterance_id}:{sid.hex()}").bytes

        if fmt == BPAT_FORMAT_LEN8:
            bpat_frames = [pack_bpat_frame(piece) for piece in pieces]
        else:
            base_seq = max(0, int(chunk_sequence)) * 100000
            bpat_frames = [
                pack_bpat_stream_frame(piece, stream_id=sid, seq=base_seq + idx)
                for idx, piece in enumerate(pieces)
            ]

        char_id = str(character_id or self.config.character_id)
        started_payload: dict[str, Any] = {
            "utteranceId": str(utterance_id),
            "characterId": char_id,
            "sampleRate": wav.sample_rate,
            "channels": wav.channels,
            "encoding": "pcm_s16le",
            "text": str(text or ""),
            "durationMs": int(round(wav.duration_s * 1000.0)),
            "bpatFormat": fmt,
            "chunkSequence": int(chunk_sequence),
        }
        if fmt != BPAT_FORMAT_LEN8:
            started_payload["streamId"] = sid.hex()

        started_json = encode_event_json(self.next_seq(), "tts.started", started_payload)
        pace = max(0.0, float(self.config.bpat_pace_s if pace_s is None else pace_s))
        gen = self._tts_generation

        sent_frames = 0
        for dev_id in targets:
            ws = self._clients.get(dev_id)
            lock = self._client_locks.get(dev_id)
            if ws is None or lock is None:
                continue
            dev_sent = 0
            interrupted = False
            try:
                async with lock:
                    if getattr(ws, "closed", False):
                        continue
                    await ws.send_str(started_json)
                    total_frames = len(bpat_frames)
                    for idx, frame in enumerate(bpat_frames):
                        if self._tts_generation != gen:
                            interrupted = True
                            break
                        await ws.send_bytes(frame)
                        dev_sent += 1
                        sent_frames += 1
                        if pace > 0.0 and idx + 1 < total_frames:
                            await asyncio.sleep(pace)
                    if self._tts_generation != gen:
                        interrupted = True
                    finished_json = encode_event_json(
                        self.next_seq(),
                        "tts.finished",
                        {
                            "utteranceId": str(utterance_id),
                            "characterId": char_id,
                            "interrupted": interrupted,
                            "frames": dev_sent,
                        },
                    )
                    await ws.send_str(finished_json)
            except Exception as exc:  # noqa: BLE001
                log.warning("[companion] 推送 BPAT 音频到 %s 失败：%s", dev_id, exc)
        return sent_frames
