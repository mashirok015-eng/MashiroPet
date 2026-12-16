# -*- coding: utf-8 -*-
"""S8 双端 companion 协议编解码（对齐 ``docs/ARCHITECTURE.md`` §18）。

纯标准库实现，不依赖任何可选第三方包，保证离线测试与非 companion 启动路径零负担。

协议要点：
* mDNS 发现：``_bandoripet._tcp.local.``，TXT ``{instance, name, v}``；
* 二维码配对：``bandoripet://pair?data=<b64url_nopad(json)>``，
  payload ``{v, instanceId, name, hosts[], port, pinSha256, token, expiresAt}``；
* WebSocket 信封：
  - 请求 ``{v, id<=128, method<=80, params}``
  - 响应 ``{v, id, ok, result}`` 或 ``{v, id, ok: false, error: {code, message}}``
  - 事件 ``{v, seq, event, data}``
* 安全校验：带 ``Origin`` 头的 HTTP/WS 握手直接拒连 403。
"""

from __future__ import annotations

import base64
import json
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "DEFAULT_PORT",
    "ERR_BAD_VERSION",
    "ERR_BUSY",
    "ERR_FORBIDDEN",
    "ERR_INTERNAL",
    "ERR_INVALID_PARAMS",
    "ERR_INVALID_REQUEST",
    "ERR_NOT_AVAILABLE",
    "ERR_NOT_FOUND",
    "ERR_RATE_LIMITED",
    "ERR_UNAUTHORIZED",
    "ERR_UNKNOWN_METHOD",
    "EVENTS",
    "MAX_ID_LEN",
    "MAX_METHOD_LEN",
    "MDNS_SERVICE_TYPE",
    "METHODS",
    "PAIRING_SCHEME",
    "PROTOCOL_VERSION",
    "WS_PATH",
    "CompanionProtocolError",
    "CompanionRequest",
    "b64url_nopad_decode",
    "b64url_nopad_encode",
    "build_mdns_txt",
    "build_pairing_payload",
    "decode_message",
    "decode_pairing_uri",
    "decode_request",
    "encode_event",
    "encode_event_json",
    "encode_pairing_uri",
    "encode_response_error",
    "encode_response_error_json",
    "encode_response_ok",
    "encode_response_ok_json",
    "is_origin_rejected",
    "mdns_service_name",
]

PROTOCOL_VERSION = 1
DEFAULT_PORT = 38474
MDNS_SERVICE_TYPE = "_bandoripet._tcp.local."
WS_PATH = "/v1/ws"
PAIR_PATH = "/v1/pair"
PAIRING_SCHEME = "bandoripet"

MAX_ID_LEN = 128
MAX_METHOD_LEN = 80

#: 协议方法表（ARCHITECTURE.md §18.2）
METHODS: frozenset[str] = frozenset({
    "state.get",
    "history.list",
    "history.messages",
    "chat.select",
    "chat.new",
    "chat.send",
    "chat.stop",
    "chat.retry",
    "history.delete_conversation",
    "tts.replay",
})

#: 服务端推送事件表（ARCHITECTURE.md §18.2）
EVENTS: frozenset[str] = frozenset({
    "session.hello",
    "state.changed",
    "generation.delta",
    "profile.changed",
    "capabilities.changed",
    "tts.started",
    "tts.finished",
    "tts.error",
    "tts.stopped",
    "action.play",
})

ERR_INVALID_REQUEST = "INVALID_REQUEST"
ERR_BAD_VERSION = "BAD_VERSION"
ERR_UNKNOWN_METHOD = "UNKNOWN_METHOD"
ERR_INVALID_PARAMS = "INVALID_PARAMS"
ERR_UNAUTHORIZED = "UNAUTHORIZED"
ERR_FORBIDDEN = "FORBIDDEN"
ERR_RATE_LIMITED = "RATE_LIMITED"
ERR_NOT_FOUND = "NOT_FOUND"
ERR_BUSY = "BUSY"
ERR_NOT_AVAILABLE = "NOT_AVAILABLE"
ERR_INTERNAL = "INTERNAL_ERROR"


class CompanionProtocolError(ValueError):
    """请求/信封/配对 URI 解析或校验失败（携带协议错误码与可选请求 id）。"""

    def __init__(self, code: str, message: str, *, req_id: str = "") -> None:
        super().__init__(message)
        self.code = str(code or ERR_INVALID_REQUEST)
        self.message = str(message or "")
        self.req_id = str(req_id or "")


@dataclass(frozen=True, slots=True)
class CompanionRequest:
    """已校验的 companion JSON-RPC 请求信封。"""

    v: int
    id: str
    method: str
    params: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Base64URL (无填充) + 二维码配对 URI
# --------------------------------------------------------------------------- #
def b64url_nopad_encode(raw: bytes) -> str:
    """标准 URL-safe Base64（去掉末尾 ``=`` 填充）。"""
    return base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode("ascii")


def b64url_nopad_decode(text: str) -> bytes:
    """解码无填充（或有填充）的 URL-safe Base64。"""
    s = str(text or "").strip()
    if not s:
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "empty base64url payload")
    pad = (-len(s)) % 4
    try:
        return base64.urlsafe_b64decode((s + ("=" * pad)).encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise CompanionProtocolError(ERR_INVALID_REQUEST, f"invalid base64url payload: {exc}") from exc


def build_pairing_payload(
    *,
    instance_id: str,
    name: str,
    hosts: Sequence[str],
    port: int,
    pin_sha256: str,
    token: str,
    expires_at: int | float,
    v: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    """构造 ``bandoripet://pair`` 的 JSON payload。"""
    inst = str(instance_id or "").strip()
    dev_name = str(name or "").strip() or "MashiroPet"
    pin = str(pin_sha256 or "").strip()
    tok = str(token or "").strip()
    if not inst:
        raise ValueError("instance_id must not be empty")
    if not pin:
        raise ValueError("pin_sha256 must not be empty")
    if not tok:
        raise ValueError("token must not be empty")
    port_num = int(port)
    if not (1 <= port_num <= 65535):
        raise ValueError(f"port out of range: {port_num}")
    clean_hosts = [str(h).strip() for h in (hosts or ()) if str(h or "").strip()]
    if not clean_hosts:
        raise ValueError("hosts must contain at least one address")
    return {
        "v": int(v),
        "instanceId": inst,
        "name": dev_name,
        "hosts": clean_hosts,
        "port": port_num,
        "pinSha256": pin,
        "token": tok,
        "expiresAt": int(expires_at),
    }


def encode_pairing_uri(payload: Mapping[str, Any]) -> str:
    """编码为 ``bandoripet://pair?data=<b64url_nopad(json)>``。"""
    raw = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{PAIRING_SCHEME}://pair?data={b64url_nopad_encode(raw)}"


def decode_pairing_uri(uri: str) -> dict[str, Any]:
    """解析并校验 ``bandoripet://pair?data=...``。"""
    text = str(uri or "").strip()
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme != PAIRING_SCHEME or parsed.netloc != "pair":
        raise CompanionProtocolError(ERR_INVALID_REQUEST, f"invalid pairing URI scheme/host: {text!r}")
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    data_list = qs.get("data") or []
    if not data_list:
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "pairing URI missing 'data' query parameter")
    raw = b64url_nopad_decode(data_list[0])
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise CompanionProtocolError(ERR_INVALID_REQUEST, f"invalid pairing JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "pairing payload must be a JSON object")
    required = ("v", "instanceId", "name", "hosts", "port", "pinSha256", "token", "expiresAt")
    missing = [key for key in required if key not in obj]
    if missing:
        raise CompanionProtocolError(
            ERR_INVALID_REQUEST, f"pairing payload missing fields: {', '.join(missing)}"
        )
    v_val = obj["v"]
    if isinstance(v_val, bool) or not isinstance(v_val, int) or v_val != PROTOCOL_VERSION:
        raise CompanionProtocolError(
            ERR_BAD_VERSION, f"unsupported pairing version: {obj['v']!r}"
        )
    if not isinstance(obj["hosts"], list) or not obj["hosts"]:
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "pairing payload 'hosts' must be non-empty list")
    return obj


# --------------------------------------------------------------------------- #
# mDNS TXT + 安全请求头判定
# --------------------------------------------------------------------------- #
def build_mdns_txt(
    *,
    instance_id: str,
    name: str,
    v: int = PROTOCOL_VERSION,
) -> dict[str, str]:
    """构造 ``_bandoripet._tcp.local.`` 的 mDNS TXT 记录 ``{instance, name, v}``。"""
    inst = str(instance_id or "").strip()
    dev_name = str(name or "").strip() or "MashiroPet"
    if not inst:
        raise ValueError("instance_id must not be empty")
    return {
        "instance": inst,
        "name": dev_name,
        "v": str(int(v)),
    }


def mdns_service_name(instance_id: str, name: str = "") -> str:
    """生成合法的 DNS-SD 服务全名（以 ``._bandoripet._tcp.local.`` 结尾）。"""
    label_base = (str(name or "").strip() or "MashiroPet").replace(".", "-")
    suffix = str(instance_id or "").strip()[:8] or "host"
    label = f"{label_base}-{suffix}"
    # DNS label 上限 63 字节（UTF-8）
    encoded = label.encode("utf-8")[:63]
    safe_label = encoded.decode("utf-8", errors="ignore").strip("-") or "MashiroPet"
    return f"{safe_label}.{MDNS_SERVICE_TYPE}"


def is_origin_rejected(headers: Mapping[str, Any] | None) -> bool:
    """若请求带了非空 ``Origin`` 头，返回 ``True``（服务端应直接回 403）。

    原生手机客户端不会发浏览器 ``Origin`` 头；带 ``Origin`` 说明来自浏览器/CSWSH 跨站试探。
    """
    if not headers:
        return False
    for key, val in headers.items():
        if str(key or "").strip().lower() == "origin":
            if isinstance(val, (list, tuple)):
                return any(str(v or "").strip() for v in val)
            return bool(str(val or "").strip())
    return False


# --------------------------------------------------------------------------- #
# WS 请求 / 响应 / 事件编解码
# --------------------------------------------------------------------------- #
def _extract_req_id_for_error(obj: Any) -> str:
    if isinstance(obj, Mapping):
        raw_id = obj.get("id")
        if isinstance(raw_id, str) and 0 < len(raw_id) <= MAX_ID_LEN:
            return raw_id
    return ""


def decode_request(
    raw: str | bytes | Mapping[str, Any],
    *,
    validate_method: bool = True,
) -> CompanionRequest:
    """解析并严格校验 companion 请求信封 ``{v, id<=128, method<=80, params}``。"""
    if isinstance(raw, (bytes, bytearray)):
        try:
            text = bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CompanionProtocolError(ERR_INVALID_REQUEST, f"invalid UTF-8: {exc}") from exc
        raw_obj: Any = _parse_json_object(text)
    elif isinstance(raw, str):
        raw_obj = _parse_json_object(raw)
    elif isinstance(raw, Mapping):
        raw_obj = raw
    else:
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "request must be JSON text or object")

    req_id_hint = _extract_req_id_for_error(raw_obj)

    v_raw = raw_obj.get("v")
    if isinstance(v_raw, bool) or not isinstance(v_raw, int):
        raise CompanionProtocolError(
            ERR_BAD_VERSION, f"invalid protocol version: {v_raw!r}", req_id=req_id_hint
        )
    if v_raw != PROTOCOL_VERSION:
        raise CompanionProtocolError(
            ERR_BAD_VERSION,
            f"unsupported protocol version {v_raw} (expected {PROTOCOL_VERSION})",
            req_id=req_id_hint,
        )

    req_id = raw_obj.get("id")
    if not isinstance(req_id, str) or not req_id.strip():
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "missing or empty 'id'", req_id="")
    if len(req_id) > MAX_ID_LEN:
        raise CompanionProtocolError(
            ERR_INVALID_REQUEST, f"'id' exceeds {MAX_ID_LEN} chars", req_id=""
        )

    method = raw_obj.get("method")
    if not isinstance(method, str) or not method.strip():
        raise CompanionProtocolError(
            ERR_INVALID_REQUEST, "missing or empty 'method'", req_id=req_id
        )
    if len(method) > MAX_METHOD_LEN:
        raise CompanionProtocolError(
            ERR_INVALID_REQUEST, f"'method' exceeds {MAX_METHOD_LEN} chars", req_id=req_id
        )
    if validate_method and method not in METHODS:
        raise CompanionProtocolError(
            ERR_UNKNOWN_METHOD, f"unknown method: {method!r}", req_id=req_id
        )

    params_raw = raw_obj.get("params")
    if params_raw is None:
        params: dict[str, Any] = {}
    elif isinstance(params_raw, Mapping):
        params = dict(params_raw)
    else:
        raise CompanionProtocolError(
            ERR_INVALID_PARAMS, "'params' must be an object", req_id=req_id
        )

    return CompanionRequest(v=v_raw, id=req_id, method=method, params=params)


def _parse_json_object(text: str) -> Mapping[str, Any]:
    try:
        obj = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        raise CompanionProtocolError(ERR_INVALID_REQUEST, f"invalid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise CompanionProtocolError(ERR_INVALID_REQUEST, "JSON payload must be an object")
    return obj


def encode_response_ok(
    req_id: str,
    result: Any = None,
    *,
    v: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    """构造成功响应 ``{v, id, ok: true, result}``。"""
    return {
        "v": int(v),
        "id": str(req_id),
        "ok": True,
        "result": {} if result is None else result,
    }


def encode_response_ok_json(
    req_id: str,
    result: Any = None,
    *,
    v: int = PROTOCOL_VERSION,
) -> str:
    return json.dumps(encode_response_ok(req_id, result, v=v), ensure_ascii=False)


def encode_response_error(
    req_id: str,
    code: str,
    message: str,
    *,
    v: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    """构造失败响应 ``{v, id, ok: false, error: {code, message}}``。"""
    return {
        "v": int(v),
        "id": str(req_id or ""),
        "ok": False,
        "error": {
            "code": str(code or ERR_INTERNAL),
            "message": str(message or ""),
        },
    }


def encode_response_error_json(
    req_id: str,
    code: str,
    message: str,
    *,
    v: int = PROTOCOL_VERSION,
) -> str:
    return json.dumps(encode_response_error(req_id, code, message, v=v), ensure_ascii=False)


def encode_event(
    seq: int,
    event: str,
    data: Any = None,
    *,
    v: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    """构造服务端事件信封 ``{v, seq, event, data}``。"""
    return {
        "v": int(v),
        "seq": int(seq),
        "event": str(event),
        "data": {} if data is None else data,
    }


def encode_event_json(
    seq: int,
    event: str,
    data: Any = None,
    *,
    v: int = PROTOCOL_VERSION,
) -> str:
    return json.dumps(encode_event(seq, event, data, v=v), ensure_ascii=False)


def decode_message(raw: str | bytes) -> dict[str, Any]:
    """通用解码 JSON 文本/字节为 dict（用于客户端/测试解析响应或事件）。"""
    text = bytes(raw).decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
    return dict(_parse_json_object(text))
