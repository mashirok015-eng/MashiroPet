"""共享契约层：host 与 pet 之间唯一的接口定义。

约定
----
* 所有跨进程消息都是一个 JSON 对象（Envelope），一行一条（``\\n`` 结尾）。
* ``v`` 是协议版本，双方必须一致；不一致直接拒绝连接，不做兼容猜测。
* ``type`` 必须在已知类型表里；未知类型 = 协议错误（不要静默丢弃，那会让调试变成猜谜）。
* 时间戳 ``ts`` 是 ``time.time()``，只用于日志对齐，不参与逻辑。
* ``id`` 可选，用于请求/响应配对的（如 ``pet.state.query``）。
* ``trace`` 可选（v2）：8 位十六进制，串起「同一轮对话产生的所有跨进程消息」，回执回填同一个值。

v2 变更（2026-11，PROTOCOL_VERSION 1 → 2）
------------------------------------------
1. ``pet.lip`` 增加 ``at``（音频时基，秒）与 ``seq`` —— 见 :func:`pet_lip`。
2. ``pet.ready`` 增加 ``motion_groups``（组名 → 组内动作名）—— 见 :func:`pet_ready`。
3. 信封增加 ``trace``。
4. 新增 :data:`REQUIRED` / :func:`validate`：``self_check()`` 现在真正校验 payload（「契约的牙齿」）。

v3 变更（2026-11-20，PROTOCOL_VERSION 2 → 3）
-------------------------------------------
1. 新增 ``pet.menu``（pet → host）：右键菜单的**显式命令**（``open_chat`` / ``open_memory``），
   取代「两次合成 ``pet.hit`` + host 450ms 双击窗口」的隐式约定（D-051/D-056 的历史债）。
2. 由用户 2026-11-20 批准（记忆库架构方案 A 的入口链路）；``open_memory`` 依赖记忆库 v0 窗口。
3. 新增 :data:`PET_MENU_ACTIONS` 枚举 + :func:`pet_menu` 便利构造函数 + payload 校验。

谁改这里，必须同时改 ``app/docs/contracts.md`` 并把 ``PROTOCOL_VERSION`` +1。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

PROTOCOL_VERSION = 3              # v3：新增 pet.menu（右键菜单显式命令）；v2：lip.at/ready.motion_groups/trace/payload 校验
MAX_LINE_BYTES = 1 << 20          # 单行上限 1 MiB（超过视为协议错误）
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 38480              # 与 BandoriPet 的 38472/38473/38474 错开


class ProtocolError(RuntimeError):
    """协议层错误（版本不符 / 未知类型 / 字段缺失 / 超长行）。"""


# --------------------------------------------------------------------------- #
# 消息类型
# --------------------------------------------------------------------------- #
class Msg:
    # 握手与心跳
    HELLO = "hello"                 # pet -> host（携带 token）
    WELCOME = "welcome"             # host -> pet（回执，含会话信息）
    PING = "ping"
    PONG = "pong"

    # host -> pet
    PET_MODEL_SET = "pet.model.set"
    PET_VIEW = "pet.view"
    PET_ACTION = "pet.action"
    PET_EXPRESSION = "pet.expression"
    PET_EMOTION = "pet.emotion"
    PET_LIP = "pet.lip"
    PET_WINDOW_FX = "pet.window_fx"
    PET_BUBBLE = "pet.bubble"
    PET_PREVIEW = "pet.preview"
    PET_STATE_QUERY = "pet.state.query"
    PET_SHUTDOWN = "pet.shutdown"

    # pet -> host
    PET_READY = "pet.ready"
    PET_HIT = "pet.hit"
    PET_MENU = "pet.menu"           # v3：右键菜单显式命令（open_chat / open_memory）
    PET_MOTION_FINISHED = "pet.motion.finished"
    PET_STATE = "pet.state"
    PET_ERROR = "pet.error"


HOST_TO_PET = {
    Msg.PET_MODEL_SET, Msg.PET_VIEW, Msg.PET_ACTION, Msg.PET_EXPRESSION,
    Msg.PET_EMOTION, Msg.PET_LIP, Msg.PET_WINDOW_FX, Msg.PET_BUBBLE,
    Msg.PET_PREVIEW, Msg.PET_STATE_QUERY, Msg.PET_SHUTDOWN,
    Msg.PING, Msg.WELCOME,
}

PET_TO_HOST = {
    Msg.PET_READY, Msg.PET_HIT, Msg.PET_MENU, Msg.PET_MOTION_FINISHED, Msg.PET_STATE,
    Msg.PET_ERROR, Msg.PONG, Msg.HELLO,
}

ALL_TYPES = HOST_TO_PET | PET_TO_HOST

#: 只保留最新值的类型（接收端可以丢旧消息）。LIP 是 30–60 Hz，丢旧无害。
LATEST_ONLY = {Msg.PET_LIP}


# --------------------------------------------------------------------------- #
# Envelope
# --------------------------------------------------------------------------- #
@dataclass
class Envelope:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    v: int = PROTOCOL_VERSION
    ts: float = field(default_factory=time.time)
    id: str = ""
    trace: str = ""

    # -- 序列化 ------------------------------------------------------------
    def to_line(self) -> bytes:
        body = {
            "v": self.v,
            "type": self.type,
            "ts": round(self.ts, 3),
            "payload": self.payload,
        }
        if self.id:
            body["id"] = self.id
        if self.trace:
            body["trace"] = self.trace
        line = json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n"
        raw = line.encode("utf-8")
        if len(raw) > MAX_LINE_BYTES:
            raise ProtocolError(f"message too large: {len(raw)} bytes > {MAX_LINE_BYTES}")
        return raw

    @classmethod
    def from_line(cls, raw: bytes | str) -> "Envelope":
        if isinstance(raw, bytes):
            if len(raw) > MAX_LINE_BYTES:
                raise ProtocolError(f"line too long: {len(raw)} bytes")
            text = raw.decode("utf-8", "replace")
        else:
            text = raw
        text = text.strip()
        if not text:
            raise ProtocolError("empty line")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise ProtocolError("envelope must be a JSON object")

        v = obj.get("v")
        if v != PROTOCOL_VERSION:
            raise ProtocolError(f"protocol version mismatch: got {v!r}, want {PROTOCOL_VERSION}")

        mtype = obj.get("type")
        if not isinstance(mtype, str) or mtype not in ALL_TYPES:
            raise ProtocolError(f"unknown message type: {mtype!r}")

        payload = obj.get("payload") or {}
        if not isinstance(payload, dict):
            raise ProtocolError("payload must be an object")

        return cls(
            type=mtype,
            payload=payload,
            v=v,
            ts=float(obj.get("ts") or time.time()),
            id=str(obj.get("id") or ""),
            trace=str(obj.get("trace") or ""),
        )


def make(mtype: str, *, trace: str = "", **payload: Any) -> Envelope:
    """构造一条消息。未知类型直接抛错，避免手滑写出永远没人收的消息。

    ``trace``（v2）：同一轮对话产生的消息共用一个 8 位 hex 值，回执原样带回。
    """
    if mtype not in ALL_TYPES:
        raise ProtocolError(f"unknown message type: {mtype!r}")
    return Envelope(type=mtype, payload=payload, trace=trace)


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def new_trace() -> str:
    """生成一个 trace id（8 位 hex）。"""
    return uuid.uuid4().hex[:8]


# --------------------------------------------------------------------------- #
# 常用 payload 的构造/校验（给 S2/S4/S5 用，避免各处手写 dict 拼错）
# --------------------------------------------------------------------------- #
def pet_ready(
    character: str,
    model_path: str = "",
    model_format: str = "moc",
    motion_names: list[str] | None = None,
    expression_names: list[str] | None = None,
    hit_areas: list[str] | None = None,
    motion_groups: dict[str, list[str]] | None = None,
) -> Envelope:
    """``pet.ready``：模型就绪上报。

    ``motion_groups``（v2）是「组名 → 该组内的动作名」，例如
    ``{"smile": ["smile01","smile02","smile03"], "nf": ["nf01",…], "angry": ["angry01"]}``。
    生产端（S2）应尽量提供；缺失时消费端（S4）必须退回「从 motion_names 剥数字」的兜底。
    """
    if model_format not in ("moc", "moc3"):
        raise ProtocolError(f"bad model_format: {model_format!r}")
    payload: dict[str, Any] = dict(
        character=character,
        model_path=model_path,
        model_format=model_format,
        motion_names=list(motion_names or []),
        expression_names=list(expression_names or []),
        hit_areas=list(hit_areas or []),
    )
    if motion_groups is not None:
        payload["motion_groups"] = {
            str(k): [str(n) for n in v] for k, v in motion_groups.items()
        }
    return make(Msg.PET_READY, **payload)


def pet_action(character: str, tag: str, source: str = "chat", trace: str = "") -> Envelope:
    """``trace`` 是便利参数：v2 的 ``trace`` 在信封层，线上形状不变。"""
    if not tag:
        raise ProtocolError("action tag is empty")
    return make(Msg.PET_ACTION, trace=trace, character=character, tag=tag, source=source)


def pet_lip(
    character: str,
    level: float,
    form: float = 0.0,
    at: float | None = None,
    seq: int | None = None,
) -> Envelope:
    """``pet.lip``：口型帧（30–60 Hz，接收端只保留最新）。

    ``at``（v2）= 这一帧对应**本句音频播放的秒数**（同句单调递增，从 0 起）。
    生产端（S3b）必须填；消费端（S2）按它排程，**落后超过 120 ms 的帧直接丢弃**。
    ``at`` 缺失时消费端按「收到即应用」处理（兼容 M0 的自发口型与离线调试）。
    """
    payload: dict[str, Any] = dict(
        character=character,
        level=max(0.0, min(1.0, float(level))),
        form=max(-1.0, min(1.0, float(form))),
    )
    if at is not None:
        payload["at"] = round(max(0.0, float(at)), 4)
    if seq is not None:
        payload["seq"] = int(seq)
    return make(Msg.PET_LIP, **payload)


def pet_emotion(
    character: str,
    motion_tags: list[str] | None = None,
    expression_tags: list[str] | None = None,
    intensity: int = 60,
    source_actions: list[str] | None = None,
    window_fx: str = "",
    trace: str = "",
) -> Envelope:
    return make(
        Msg.PET_EMOTION,
        trace=trace,
        character=character,
        intensity=max(20, min(100, int(intensity))),
        motion_tags=list(motion_tags or []),
        expression_tags=list(expression_tags or []),
        source_actions=list(source_actions or []),
        window_fx=window_fx,
    )


def pet_bubble(
    character: str, text: str, ttl_ms: int = 6000, mode: str = "replace", trace: str = ""
) -> Envelope:
    if mode not in ("replace", "append"):
        raise ProtocolError(f"bad bubble mode: {mode!r}")
    return make(Msg.PET_BUBBLE, trace=trace, character=character, text=text,
                ttl_ms=int(ttl_ms), mode=mode)


def pet_view(**kwargs: Any) -> Envelope:
    allowed = {"scale", "quality", "opacity", "fps", "vsync", "click_through", "show_bubble"}
    bad = set(kwargs) - allowed
    if bad:
        raise ProtocolError(f"unknown view keys: {sorted(bad)}")
    return make(Msg.PET_VIEW, **kwargs)


def pet_error(code: str, message: str, fatal: bool = False) -> Envelope:
    return make(Msg.PET_ERROR, code=code, message=message, fatal=bool(fatal))


#: ``pet.menu`` 的合法命令（v3）：右键菜单是显式命令，不再靠双击计时猜。
PET_MENU_ACTIONS = ("open_chat", "open_memory")


def pet_menu(action: str) -> Envelope:
    """右键菜单显式命令（v3）：``open_chat`` 打开聊天窗 / ``open_memory`` 打开记忆库窗。"""
    value = str(action or "").strip()
    if value not in PET_MENU_ACTIONS:
        raise ProtocolError(f"unknown menu action: {action!r}")
    return make(Msg.PET_MENU, action=value)


# --------------------------------------------------------------------------- #
# payload 校验（v2）：让「契约」长牙齿
# --------------------------------------------------------------------------- #
#: 必填键。**可选键不在这里**（例如 ``pet.lip.at`` 缺失时接收端按「收到即应用」处理）。
REQUIRED: dict[str, tuple[str, ...]] = {
    Msg.HELLO: ("token", "peer"),
    Msg.WELCOME: ("session", "server_time"),
    Msg.PING: ("seq",),
    Msg.PONG: ("seq",),
    Msg.PET_MODEL_SET: ("character", "path", "format"),
    Msg.PET_VIEW: (),
    Msg.PET_ACTION: ("character", "tag", "source"),
    Msg.PET_EXPRESSION: ("character", "name"),
    Msg.PET_EMOTION: ("character", "intensity", "motion_tags", "expression_tags"),
    Msg.PET_LIP: ("character", "level", "form"),
    Msg.PET_WINDOW_FX: ("kind", "intensity"),
    Msg.PET_BUBBLE: ("character", "text"),
    Msg.PET_PREVIEW: ("kind", "tag"),
    Msg.PET_STATE_QUERY: (),
    Msg.PET_SHUTDOWN: (),
    Msg.PET_READY: ("character", "model_format", "motion_names", "expression_names"),
    Msg.PET_HIT: ("character", "area", "x", "y"),
    Msg.PET_MENU: ("action",),
    Msg.PET_MOTION_FINISHED: ("character", "tag"),
    Msg.PET_STATE: ("character",),
    Msg.PET_ERROR: ("code", "message"),
}

#: 整窗动效的合法取值。
WINDOW_FX_KINDS = ("hop", "settle", "back", "forward", "shake", "wobble")

#: 枚举键 → 合法取值。
ENUMS: dict[str, dict[str, tuple[str, ...]]] = {
    Msg.PET_MODEL_SET: {"format": ("moc", "moc3")},
    Msg.PET_READY: {"model_format": ("moc", "moc3")},
    Msg.PET_BUBBLE: {"mode": ("replace", "append")},
    Msg.PET_PREVIEW: {"kind": ("motion", "expression")},
    Msg.PET_WINDOW_FX: {"kind": WINDOW_FX_KINDS},
    Msg.PET_EMOTION: {"window_fx": ("",) + WINDOW_FX_KINDS},
    Msg.PET_MENU: {"action": PET_MENU_ACTIONS},
}

#: 数值范围（闭区间）。
RANGES: dict[str, dict[str, tuple[float, float]]] = {
    Msg.PET_LIP: {"level": (0.0, 1.0), "form": (-1.0, 1.0), "at": (0.0, 86400.0)},
    Msg.PET_EMOTION: {"intensity": (20, 100)},
    Msg.PET_WINDOW_FX: {"intensity": (0, 100)},
    Msg.PET_BUBBLE: {"ttl_ms": (1, 600_000)},
    Msg.PET_EXPRESSION: {"hold_ms": (0, 600_000)},
}


def validate(env: Envelope) -> list[str]:
    """校验一条消息的 payload；返回问题列表，空列表表示合规。

    **故意不抛异常**：线上收到脏消息时由调用方决定「记日志丢弃」还是「直接断开」
    （见 ``docs/contracts.md`` §4），库层不替它做这个决定。
    """
    problems: list[str] = []
    p = env.payload
    for key in REQUIRED.get(env.type, ()):
        if key not in p:
            problems.append(f"{env.type}: missing required key {key!r}")
    for key, allowed in ENUMS.get(env.type, {}).items():
        if key in p and p[key] not in allowed:
            problems.append(f"{env.type}: {key}={p[key]!r} not in {allowed}")
    for key, (lo, hi) in RANGES.get(env.type, {}).items():
        if key not in p:
            continue
        try:
            value = float(p[key])
        except (TypeError, ValueError):
            problems.append(f"{env.type}: {key}={p[key]!r} is not a number")
            continue
        if not lo <= value <= hi:
            problems.append(f"{env.type}: {key}={value} out of [{lo}, {hi}]")
    if "seq" in p and not isinstance(p["seq"], int):
        problems.append(f"{env.type}: seq must be int, got {type(p['seq']).__name__}")
    return problems


# --------------------------------------------------------------------------- #
# 自检：每种类型都能序列化/反序列化且字段齐全
# --------------------------------------------------------------------------- #
_SAMPLES = {
    Msg.HELLO: dict(token="t", peer="pet-1"),
    Msg.WELCOME: dict(session="BandoriPet-test", server_time=time.time()),
    Msg.PING: dict(seq=1),
    Msg.PONG: dict(seq=1),
    Msg.PET_MODEL_SET: dict(character="mashiro", costume="casual-2023", path="", format="moc"),
    Msg.PET_VIEW: dict(scale=1.0, fps=60),
    Msg.PET_ACTION: dict(character="mashiro", tag="smile", source="chat"),
    Msg.PET_EXPRESSION: dict(character="mashiro", name="smile01", hold_ms=5000),
    Msg.PET_EMOTION: dict(character="mashiro", intensity=60, motion_tags=["smile"],
                          expression_tags=["smile01"], source_actions=["smile"], window_fx="hop"),
    Msg.PET_LIP: dict(character="mashiro", level=0.4, form=0.1, at=1.2345, seq=42),
    Msg.PET_WINDOW_FX: dict(kind="shake", intensity=72),
    Msg.PET_BUBBLE: dict(character="mashiro", text="嗯。", ttl_ms=6000, mode="replace"),
    Msg.PET_PREVIEW: dict(kind="motion", tag="smile"),
    Msg.PET_STATE_QUERY: dict(),
    Msg.PET_SHUTDOWN: dict(reason="host exit"),
    Msg.PET_READY: dict(character="mashiro", model_path="", model_format="moc",
                        motion_names=["smile01"], expression_names=["default"], hit_areas=["head"],
                        motion_groups={"smile": ["smile01"]}),
    Msg.PET_HIT: dict(character="mashiro", area="head", x=10, y=20, button="left"),
    Msg.PET_MENU: dict(action="open_memory"),
    Msg.PET_MOTION_FINISHED: dict(character="mashiro", tag="smile"),
    Msg.PET_STATE: dict(character="mashiro", motion="", expression="", fps=60.0, draw_ms=1.0),
    Msg.PET_ERROR: dict(code="render_failed", message="boom", fatal=True),
}


def self_check() -> list[str]:
    """返回问题列表，空列表表示契约自检通过。

    v2 起它不只查往返，还查三件事：样例能过 :func:`validate`、必填键都出现在样例里、
    ``trace`` 能往返。也就是说**契约漂移会在这里当场被抓到**。
    """
    problems: list[str] = []
    for mtype, payload in _SAMPLES.items():
        try:
            env = make(mtype, **payload)
            back = Envelope.from_line(env.to_line())
        except Exception as exc:                      # noqa: BLE001
            problems.append(f"{mtype}: {type(exc).__name__}: {exc}")
            continue
        if back.type != mtype:
            problems.append(f"{mtype}: type mismatch after roundtrip ({back.type})")
        if set(back.payload) != set(payload):
            problems.append(f"{mtype}: payload keys differ {sorted(back.payload)} != {sorted(payload)}")
        problems.extend(f"sample invalid: {p}" for p in validate(env))
        missing_keys = set(REQUIRED.get(mtype, ())) - set(payload)
        if missing_keys:
            problems.append(f"{mtype}: sample misses required keys {sorted(missing_keys)}")
    missing = ALL_TYPES - set(_SAMPLES)
    if missing:
        problems.append(f"no sample for: {sorted(missing)}")

    traced = make(Msg.PING, trace="deadbeef", seq=1)
    if Envelope.from_line(traced.to_line()).trace != "deadbeef":
        problems.append("envelope: trace lost in roundtrip")
    if make(Msg.PING, seq=1).to_line().find(b'"trace"') != -1:
        problems.append("envelope: empty trace must be omitted")
    return problems


if __name__ == "__main__":
    issues = self_check()
    print("PROTOCOL_VERSION =", PROTOCOL_VERSION)
    print("types:", len(ALL_TYPES))
    print("self_check:", "OK" if not issues else issues)
