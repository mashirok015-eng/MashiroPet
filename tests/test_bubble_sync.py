# -*- coding: utf-8 -*-
"""D-006j / task-9 单测：**气泡 / 动作 / 表情与语音同时刻出现**（SpeakStart 同步发；SpeakEnd 回 idle）。

用户需求（用户 @ 2026-11-17 20:20 原话）：

> 「啊聊天框里的可以提前出现，但是**气泡和语音还是一起出现吧**」
> 后续扩展：「**动作和表情也要和气泡、语音同步**」。

实现（`host/integrate.py`，D-006j）：

* **聊天窗文本保持流式提前**（``_echo`` 不变）；
* **有语音预期**（``_tts_enabled and _tts_ready and tts is not None``，与 ``_speak_or_skip``
  同一判定）时：流式期**不发** ``pet.bubble``、动作 delta 先**暂存**；收到 ``SpeakStart``
  （语音真正开播）时一次性发 **动作 → 表情 → 气泡**（同一批、同一个 trace）；
* ``SpeakEnd``（含 ``interrupted=True``）后发一条 ``pet.action(tag="idle01", source="system")``
  让宠物回待机（每回合恰好一次，幂等）；
* **无语音路径**（``--no-tts`` / TTS 未就绪）与**语音被 policy 跳过（没有 SpeakStart）**：
  回放旧行为（流式 ``append`` + 收尾 ``replace`` + 收尾发情绪/动作，不丢）。

**只测接线判断**，不启动总线 / pet / GSV、不弹窗口、不联网、不开声卡：
用 ``Integration.__new__(Integration)`` 造最小对象（手法同 ``tests/test_integrate_quit.py``），
配 fake brain / fake tts / fake server，直接驱动 ``_run_turn`` 与 ``_tts_event_loop``。

跑法::

    cd app
    .venv\\Scripts\\python.exe tests/test_bubble_sync.py
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import sys
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                                  # noqa: E402
from shared.contracts import Msg                              # noqa: E402
from shared.events import SpeakEnd, SpeakStart                # noqa: E402


# --------------------------------------------------------------------------- #
# 自证用：捕获 host.integrate 的同步日志（原样贴 docs/progress-S6.md §8.11）
# --------------------------------------------------------------------------- #
_SYNC_LOGS: list[str] = []


class _CaptureSyncLogs(logging.Handler):
    """只收「同步」相关 INFO 行：`[sync]` / `[bubble]` / SpeakStart / SpeakEnd。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:                                      # noqa: BLE001
            return
        if any(key in msg for key in ("[sync]", "[bubble]", "SpeakStart", "SpeakEnd")):
            _SYNC_LOGS.append(msg)


def _install_log_capture() -> logging.Handler:
    logger = logging.getLogger("host.integrate")
    logger.setLevel(logging.INFO)
    handler = _CaptureSyncLogs()
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    return handler


# --------------------------------------------------------------------------- #
# 最小对象：fake cfg / fake server / fake brain / fake tts / Integration.__new__
# --------------------------------------------------------------------------- #
class _FakeCfg:
    """`cfg.get("a.b", default)`：测试只需要几个缺省值，绝不读真实 config.json。"""

    def __init__(self, values: dict | None = None) -> None:
        self._values = dict(values or {})

    def get(self, key: str, default=None):
        return self._values.get(key, default)


class _FakeServer:
    """记录所有出站信封（不启总线）；``mark`` 用于在时间线上打「流式期结束」标记。"""

    def __init__(self) -> None:
        self.sent: list = []
        self.marks: dict[str, int] = {}

    async def send(self, env, peer: str = "") -> int:            # noqa: ANN001
        self.sent.append(env)
        return 1

    def mark(self, name: str) -> None:
        self.marks[name] = len(self.sent)


class _FakeBrain:
    """最小脑：只实现 S6 接线要用的 4 个出站方法（不跑 LLM/DB/记忆）。"""

    character = "mashiro"

    def __init__(self, deltas: list, server: _FakeServer) -> None:
        self._deltas = list(deltas)
        self._server = server

    async def handle_turn(self, turn):                          # noqa: ANN001
        for delta in self._deltas:
            if delta.kind == "done":
                self._server.mark("before_done")               # 流式期到此结束
            yield delta

    def action_envelope(self, tag: str, *, trace: str = "", source: str = "chat"):
        return contracts.pet_action(self.character, tag, source=source, trace=trace)

    def bubble_envelope(self, text: str, *, trace: str = "", ttl_ms: int = 6000,
                        mode: str = "replace"):
        return contracts.pet_bubble(self.character, text, ttl_ms=int(ttl_ms),
                                    mode=mode, trace=trace)

    def emotion_envelope(self, emotion=None, *, trace: str = "", **_kwargs):  # noqa: ANN001
        """与真实 facade 同语义：无信号（空 dict）→ ``None``（D-007 不发空包）。"""
        data = dict(emotion or {})
        if not data:
            return None
        return contracts.pet_emotion(
            self.character,
            motion_tags=data.get("motion_tags") or [],
            expression_tags=data.get("expression_tags") or [],
            intensity=int(data.get("intensity", 60)),
            source_actions=data.get("source_actions") or [],
            window_fx=str(data.get("window_fx") or ""),
            trace=trace,
        )

    def interrupt(self) -> None:
        pass


class _FakeTts:
    """假 TTS：记录 SpeakRequest，按脚本发 SpeakStart / SpeakEnd（不联网、不开声卡）。"""

    name = "fake-tts"

    def __init__(self, owner, *, starts: int = 1, ends: int = 1,
                 interrupted: bool = False, emit_events: bool = True,
                 spoke: int | None = None) -> None:
        self.owner = owner
        self.starts = int(starts)
        self.ends = int(ends)
        self.interrupted = bool(interrupted)
        self.emit_events = bool(emit_events)
        self.spoke = spoke
        self.requests: list = []

    async def speak_batch(self, requests: list) -> int:
        self.requests = list(requests or [])
        if not self.emit_events:
            self.spoke = 0 if self.spoke is None else self.spoke
            return self.spoke
        uid = self.requests[0].utterance_id if self.requests else "fake-utterance"
        first_text = self.requests[0].text if self.requests else ""
        for _ in range(self.starts):
            self.owner._on_tts_event(SpeakStart(utterance_id=uid, text=first_text))
        # 模拟「正在播放」：让事件循环先把 SpeakStart 落地（同步发气泡的时机）
        await asyncio.sleep(0.01)
        for _ in range(self.ends):
            self.owner._on_tts_event(SpeakEnd(
                utterance_id=uid, interrupted=self.interrupted, played_s=0.05))
        self.spoke = len(self.requests) if self.spoke is None else self.spoke
        return self.spoke


def _make_integration(*, tts_enabled: bool = False, tts_ready: bool = False):
    """最小 ``Integration``：跳过 ``__init__``（不建 bus/brain/pet/GSV），只补必要属性。"""
    from host.integrate import Integration

    inst = Integration.__new__(Integration)
    inst.cfg = _FakeCfg()
    inst.character = "mashiro"
    inst.brain = None
    inst.tts = None
    inst._tts_enabled = bool(tts_enabled)
    inst._tts_ready = bool(tts_ready)
    inst._tts_issues = []
    inst._tts_events = asyncio.Queue()
    inst._loop = asyncio.get_running_loop()
    inst.server = _FakeServer()
    inst._pet_peer = "pet-1"
    inst._pet_ready = asyncio.Event()
    inst._pet_ready.set()
    inst._pet_dropped = 0
    inst._stop = asyncio.Event()
    inst._turn_seq = 0
    inst._active_trace = ""
    inst._abort_requested = False
    inst._speak_end_interrupted = False
    inst._speak_end_total = 0
    inst._speaking = False
    inst._listen_started = False
    inst.listen = None
    inst._echoed = False
    inst._lip_total = 0
    inst._lip_win = None
    inst._lip_win_seq = 0
    inst._lip_intervals = []
    inst._lip_prev_mono = 0.0
    inst._lip_last_mono = 0.0
    inst._sync = {}
    inst._aux_tasks = set()
    inst.interrupt_after = 0.0
    inst._interrupt_scheduled = False
    return inst


def _delta(kind: str, *, text: str = "", tag: str = "", data: dict | None = None):
    from host.brain.types import AssistantDelta

    return AssistantDelta(kind=kind, text=text, tag=tag, data=dict(data or {}))


def _done(text: str, *, actions: list | None = None, emotion: dict | None = None,
          outcome: str = "ok", interrupted: bool = False):
    return _delta("done", data={
        "text": text,
        "outcome": outcome,
        "actions": list(actions or []),
        "emotion": dict(emotion or {}),
        "interrupted": bool(interrupted),
        "usage": {},
        "latency_ms": 120,
        "first_text_ms": 80,
    })


def _emotion_happy_with_expression() -> dict:
    """常见真实形状（D-043 refine 后）：LLM 给了动作 → motion_tags 清空、只留搭配表情。"""
    return {
        "emotion": "happy", "intensity": 70,
        "motion_tags": [], "expression_tags": ["smile01"],
        "source_actions": ["smile01"], "window_fx": "hop", "tts_rate": 1.0,
    }


async def _drive_turn(inst, *, text: str = "今天好累"):
    """起 TTS 事件循环 → 跑一轮 → 等事件落地 → 停循环；返回 (done, 聊天窗文本)。"""
    loop_task = asyncio.create_task(inst._tts_event_loop(), name="tts-events-test")
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            done = await inst._run_turn(text, "text")
        await asyncio.sleep(0.05)                     # 让 SpeakStart/SpeakEnd 事件全部落地
        return done, out.getvalue()
    finally:
        with contextlib.suppress(Exception):
            inst._tts_events.put_nowait(None)          # 哨兵：让事件循环退出
        with contextlib.suppress(Exception):
            # pet.action_tail_ms=1150ms（2026-11-23 用户要求 +0.75s）：事件循环要在
            # SpeakEnd 处理器里 sleep 完 1150ms 才会发 idle01，原 1.0s 超时会把任务取消掉。
            await asyncio.wait_for(loop_task, timeout=3.0)


async def _wait_for_idle(inst, *, timeout: float = 3.0) -> None:
    """等待 SpeakEnd 后的延迟 idle01。

    用户 2026-11-23 把 ``pet.action_tail_ms`` 从 400ms 提到 **1150ms**（动作/表情多留 0.75s），
    本测试原只 ``sleep(0.05)`` 就断言 idle，必然抢跑。这里等到 idle 真正出现（上限 timeout）。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(env.type == Msg.PET_ACTION
               and str((env.payload or {}).get("tag") or "") == "idle01"
               for env in inst.server.sent):
            return
        await asyncio.sleep(0.05)


def _envs(inst, mtype: str) -> list:
    return [env for env in inst.server.sent if env.type == mtype]


def _first_index(inst, predicate) -> int:                     # noqa: ANN001
    for index, env in enumerate(inst.server.sent):
        if predicate(env):
            return index
    return -1


# --------------------------------------------------------------------------- #
# ① 有语音路径：流式期 0 气泡；SpeakStart 同批发 action→emotion→bubble；SpeakEnd 回 idle
# --------------------------------------------------------------------------- #
def test_voice_path_syncs_action_emotion_bubble_on_speakstart() -> None:
    """D-006j 核心：气泡/动作/表情与语音开播（SpeakStart）同一刻；SpeakEnd 后回 idle。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天"),
            _delta("text", text="好累"),
            _delta("action", tag="smile01"),               # 流式期被暂存，不提前发
            _done("今天好累", actions=["smile01"],
                  emotion=_emotion_happy_with_expression()),
        ], inst.server)
        inst.tts = _FakeTts(inst)
        result = await _drive_turn(inst)
        await _wait_for_idle(inst)          # tail=1150ms：等 idle 落地再断言
        return inst, result

    inst, (done, chat_text) = asyncio.run(scenario())
    sent = inst.server.sent

    # 聊天窗文本照旧**提前**流式出现（用户要求保持）
    assert "今天好累" in chat_text, f"聊天窗文本没流式输出：{chat_text!r}"
    assert done.get("outcome") == "ok"

    # ①-A 流式期（done 之前）**一条 pet.bubble 都没有**
    stream_end = inst.server.marks.get("before_done")
    assert stream_end is not None, "fake brain 没打 before_done 标记"
    pre_types = [env.type for env in sent[:stream_end]]
    assert Msg.PET_BUBBLE not in pre_types, f"流式期不该发气泡，实际出站={pre_types}"

    # ①-B D-006n：SpeakStart 开播气泡 ttl=30000（朗读期间不消失）+ SpeakEnd 同文本 replace ttl=1200
    bubbles = _envs(inst, Msg.PET_BUBBLE)
    assert len(bubbles) == 2, (
        f"应为 2 条 bubble（开播 ttl=30000 + 语音结束 replace ttl=1200），实际 {len(bubbles)} 条")
    bubble = bubbles[0]
    assert bubble.payload.get("mode") == "replace", bubble.payload
    assert bubble.payload.get("text") == "今天好累", bubble.payload
    assert bubble.payload.get("ttl_ms") == 30000, bubble.payload
    after_bubble = bubbles[1]
    assert after_bubble.payload.get("mode") == "replace", after_bubble.payload
    assert after_bubble.payload.get("text") == "今天好累", after_bubble.payload
    assert after_bubble.payload.get("ttl_ms") == 1200, after_bubble.payload

    # ①-C 同一批：动作 → 表情 → 气泡（顺序写死，同一 trace）
    index_action = _first_index(
        inst, lambda env: env.type == Msg.PET_ACTION and env.payload.get("tag") == "smile01")
    index_emotion = _first_index(inst, lambda env: env.type == Msg.PET_EMOTION)
    index_bubble = sent.index(bubble)
    assert index_action >= 0, "SpeakStart 时没发本回合最终动作（smile01）"
    assert index_emotion >= 0, "SpeakStart 时没发本回合情绪包"
    assert index_action < index_emotion < index_bubble, (
        f"顺序应为 动作→表情→气泡，实际 action={index_action} "
        f"emotion={index_emotion} bubble={index_bubble}")
    action = sent[index_action]
    assert action.payload.get("source") == "system", action.payload
    emotion_payload = sent[index_emotion].payload
    assert emotion_payload.get("motion_tags") == [], emotion_payload
    assert emotion_payload.get("expression_tags") == ["smile01"], emotion_payload
    assert emotion_payload.get("window_fx") == "hop", emotion_payload
    assert emotion_payload.get("intensity") == 70, emotion_payload
    assert emotion_payload.get("source_actions") == ["smile01"], emotion_payload
    traces = {action.trace, sent[index_emotion].trace, bubble.trace}
    assert len(traces) == 1 and next(iter(traces)), f"同批 trace 不一致：{traces}"

    # ①-D 本回合动作只发一次（不重复）：非 idle 动作恰好 1 条
    actions = _envs(inst, Msg.PET_ACTION)
    non_idle = [env for env in actions if env.payload.get("tag") != "idle01"]
    assert len(non_idle) == 1, f"动作应只发 1 条（不重复），实际 {[a.payload for a in actions]}"

    # ①-E SpeakEnd 后恰好 1 条 idle01(source=system)，且在气泡之后
    idle = [env for env in actions if env.payload.get("tag") == "idle01"]
    assert len(idle) == 1, f"SpeakEnd 后应恰好 1 条 idle01，实际 {len(idle)} 条"
    assert idle[0].payload.get("source") == "system", idle[0].payload
    assert sent.index(idle[0]) > index_bubble, "idle 必须在气泡/语音之后才发"

    # ①-F 真的调用了 TTS（证明是「与语音同刻」而不是本轮没播）
    assert inst.tts.requests, "fake TTS 没收到 speak_batch 请求"
    assert inst._sync.get("speak_started") is True
    assert inst._sync.get("idle_sent") is True


# --------------------------------------------------------------------------- #
# ② 无语音路径：流式 append + 收尾 replace（旧行为回放）
# --------------------------------------------------------------------------- #
async def _run_no_voice_case(*, tts_enabled: bool, tts_ready: bool):
    inst = _make_integration(tts_enabled=tts_enabled, tts_ready=tts_ready)
    inst.brain = _FakeBrain([
        _delta("text", text="今天"),
        _delta("text", text="好累"),
        _delta("action", tag="smile01"),
        _done("今天好累", actions=["smile01"], emotion=_emotion_happy_with_expression()),
    ], inst.server)
    inst.tts = None if not tts_enabled else _FakeTts(inst, emit_events=False)
    done, chat_text = await _drive_turn(inst)
    return inst, done, chat_text


def _assert_old_no_voice_behavior(inst, done, chat_text) -> None:
    """旧行为：流式 2 条 append + 收尾 1 条 replace；动作在流式期发；无 idle。"""
    assert "今天好累" in chat_text
    bubbles = _envs(inst, Msg.PET_BUBBLE)
    modes = [env.payload.get("mode") for env in bubbles]
    texts = [env.payload.get("text") for env in bubbles]
    assert modes == ["append", "append", "replace"], f"应为 流式append×2+收尾replace，实际 {modes} {texts}"
    assert texts[:2] == ["今天", "好累"], texts
    assert texts[-1] == "今天好累", texts
    # 动作照旧在流式期发（source=回合 source "text"），且在终稿气泡之前
    actions = _envs(inst, Msg.PET_ACTION)
    assert len(actions) == 1, f"无语音路径动作应照常发 1 条，实际 {[a.payload for a in actions]}"
    assert actions[0].payload.get("tag") == "smile01", actions[0].payload
    assert actions[0].payload.get("source") == "text", actions[0].payload
    index_replace = inst.server.sent.index(bubbles[-1])
    assert inst.server.sent.index(actions[0]) < index_replace, "动作应在流式期先于终稿气泡"
    # 情绪照旧在收尾发；没有 SpeakEnd → 不发 idle
    assert len(_envs(inst, Msg.PET_EMOTION)) == 1
    assert [a for a in actions if a.payload.get("tag") == "idle01"] == []
    assert inst._sync.get("speak_started") is False


def test_no_voice_keeps_append_and_final_replace() -> None:
    """② 无语音（TTS 未就绪）：流式期照旧 append、收尾 replace（回放旧行为）。"""
    inst, done, chat_text = asyncio.run(
        _run_no_voice_case(tts_enabled=True, tts_ready=False))
    _assert_old_no_voice_behavior(inst, done, chat_text)


def test_no_tts_switch_keeps_append_and_final_replace() -> None:
    """② --no-tts（voice 关闭）：同样回放旧行为，气泡照常。"""
    inst, done, chat_text = asyncio.run(
        _run_no_voice_case(tts_enabled=False, tts_ready=False))
    _assert_old_no_voice_behavior(inst, done, chat_text)


# --------------------------------------------------------------------------- #
# ③ 语音被 policy 跳过（没有 SpeakStart）：收尾兜底恰好 1 条 replace 气泡
# --------------------------------------------------------------------------- #
def test_policy_skip_falls_back_to_closeout_bubble() -> None:
    """③ 有语音预期但 TTS 一句都没播（policy 跳过）→ 收尾兜底发动作/气泡/情绪，恰好 1 条。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天"),
            _delta("text", text="好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"],
                  emotion=_emotion_happy_with_expression()),
        ], inst.server)
        inst.tts = _FakeTts(inst, emit_events=False)       # 一句都不播 → 没有 SpeakStart
        return inst, await _drive_turn(inst)

    inst, (done, chat_text) = asyncio.run(scenario())
    assert "今天好累" in chat_text
    # 流式期仍然不刷气泡（有语音预期）；最终兜底补 1 条 replace
    bubbles = _envs(inst, Msg.PET_BUBBLE)
    assert len(bubbles) == 1, f"兜底应恰好 1 条气泡，实际 {len(bubbles)} 条"
    assert bubbles[0].payload.get("mode") == "replace", bubbles[0].payload
    assert bubbles[0].payload.get("text") == "今天好累", bubbles[0].payload
    # 被暂存的动作没丢：收尾兜底发（source=回合 source）
    actions = _envs(inst, Msg.PET_ACTION)
    assert len(actions) == 1, f"兜底应把暂存动作补发 1 条，实际 {[a.payload for a in actions]}"
    assert actions[0].payload.get("tag") == "smile01", actions[0].payload
    assert actions[0].payload.get("source") == "text", actions[0].payload
    # 顺序：动作 → 终稿气泡 → 情绪（旧行为顺序）
    index_action = inst.server.sent.index(actions[0])
    index_bubble = inst.server.sent.index(bubbles[0])
    index_emotion = _first_index(inst, lambda env: env.type == Msg.PET_EMOTION)
    assert index_action < index_bubble < index_emotion, (
        f"兜底顺序应为 动作→气泡→情绪，实际 {index_action}/{index_bubble}/{index_emotion}")
    # 没有 SpeakStart/SpeakEnd → 不回 idle
    assert not [a for a in actions if a.payload.get("tag") == "idle01"]
    assert inst._sync.get("speak_started") is False
    assert inst._sync.get("idle_sent") is False


# --------------------------------------------------------------------------- #
# ④ SpeakStart 重复事件 → 不重发气泡/动作/情绪
# --------------------------------------------------------------------------- #
def test_speakstart_duplicated_does_not_refresh_bubble() -> None:
    """④ 同一回合重复 SpeakStart/SpeakEnd → 气泡/动作/情绪/idle 都只发一次（幂等）。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"],
                  emotion=_emotion_happy_with_expression()),
        ], inst.server)
        inst.tts = _FakeTts(inst, starts=3, ends=3)        # 重复事件
        result = await _drive_turn(inst)
        await _wait_for_idle(inst)
        return inst, result

    inst, (_done_data, _chat) = asyncio.run(scenario())
    bubbles = _envs(inst, Msg.PET_BUBBLE)
    # D-006n：正常是「开播 1 条 + 语音结束收尾 1 条」= 2 条；重复事件不得再刷
    assert len(bubbles) == 2, (
        f"应为 1 条开播气泡 + 1 条收尾 replace（重复事件不刷），实际 {len(bubbles)} 条")
    assert len([env for env in bubbles
                if int(env.payload.get("ttl_ms") or 0) >= 30000]) == 1, "重复 SpeakStart 不应刷开播气泡"
    assert len([env for env in bubbles
                if int(env.payload.get("ttl_ms") or 0) == 1200]) == 1, "重复 SpeakEnd 不应刷收尾气泡"
    assert len(_envs(inst, Msg.PET_EMOTION)) == 1, "重复 SpeakStart 不应重发情绪"
    actions = _envs(inst, Msg.PET_ACTION)
    non_idle = [env for env in actions if env.payload.get("tag") != "idle01"]
    idle = [env for env in actions if env.payload.get("tag") == "idle01"]
    assert len(non_idle) == 1, f"动作应只发一次，实际 {[a.payload for a in actions]}"
    assert len(idle) == 1, f"重复 SpeakEnd 应只回 1 次 idle，实际 {len(idle)} 条"


# --------------------------------------------------------------------------- #
# ⑤ 播放中被打断（SpeakEnd interrupted=True）→ 不崩、气泡保留、idle 仍发 1 条
# --------------------------------------------------------------------------- #
def test_interrupted_speakeend_keeps_bubble_and_idles() -> None:
    """⑤ 打断（SpeakEnd interrupted=True）→ 不 crash；气泡已显示就保留；idle 仍恰好 1 条。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"],
                  emotion=_emotion_happy_with_expression()),
        ], inst.server)
        inst.tts = _FakeTts(inst, interrupted=True)
        result = await _drive_turn(inst)
        await _wait_for_idle(inst)
        return inst, result

    inst, (done, _chat) = asyncio.run(scenario())
    assert done.get("outcome") == "ok"
    bubbles = _envs(inst, Msg.PET_BUBBLE)
    # D-006n：开播 1 条（ttl=30000）+ 打断后短 ttl replace 收尾 1 条（ttl=1200），文本都是本回合台词
    assert len(bubbles) == 2, "打断后开播气泡应保留 + 语音结束 replace 收尾 1 条"
    assert bubbles[0].payload.get("text") == "今天好累"
    assert bubbles[1].payload.get("text") == "今天好累"
    assert bubbles[1].payload.get("ttl_ms") == 1200, bubbles[1].payload
    idle = [env for env in _envs(inst, Msg.PET_ACTION) if env.payload.get("tag") == "idle01"]
    assert len(idle) == 1, f"打断后也应恰好回 1 次 idle，实际 {len(idle)} 条"
    assert inst._speak_end_interrupted is True, "fake SpeakEnd 的 interrupted 标志没被记录"


# --------------------------------------------------------------------------- #
# ⑥ handler 级幂等/去重：动作已发过不重发；无动作不回 idle；陈旧 SpeakStart 不抢发
# --------------------------------------------------------------------------- #
def test_speak_handlers_idempotent_and_no_duplicate_action() -> None:
    """⑥ 已发过动作 → SpeakStart 不重发动作（气泡/表情照发）；无动作 → SpeakEnd 不回 idle。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([], inst.server)
        # 动作已发过（例如流式期/兜底已发）→ 同步时不得重复
        inst._sync = {
            "n": 1, "trace": "abcd1234", "source": "text", "text": "今天好累",
            "emotion": {"emotion": "happy", "intensity": 70, "motion_tags": ["happy01"],
                        "expression_tags": ["happy02"], "window_fx": "hop",
                        "source_actions": []},
            "deferred_actions": ["smile01"], "action_sent": True,
            "emotion_sent": False, "bubble_sent": False,
            "speak_started": False, "speak_ended": False, "idle_sent": False,
        }
        await inst._sync_on_speak_start(SpeakStart(utterance_id="u1"))
        await inst._sync_on_speak_start(SpeakStart(utterance_id="u1"))   # 重复事件
        first_round = list(inst.server.sent)
        # 无动作的回合：SpeakEnd 不应发 idle
        empty = _make_integration(tts_enabled=True, tts_ready=True)
        empty.brain = _FakeBrain([], empty.server)
        empty._sync = {
            "n": 2, "trace": "ef018273", "source": "text", "text": "嗯",
            "emotion": {}, "deferred_actions": [], "action_sent": False,
            "emotion_sent": False, "bubble_sent": False,
            "speak_started": False, "speak_ended": False, "idle_sent": False,
        }
        await empty._sync_on_speak_end(SpeakEnd(utterance_id="u2"))
        # 陈旧 SpeakStart（没有待同步回合）→ 一条都不发
        stale = _make_integration(tts_enabled=True, tts_ready=True)
        stale.brain = _FakeBrain([], stale.server)
        stale._sync = {}
        await stale._sync_on_speak_start(SpeakStart(utterance_id="u3"))
        return inst, first_round, empty, stale

    inst, first_round, empty, stale = asyncio.run(scenario())
    types = [env.type for env in first_round]
    assert Msg.PET_ACTION not in types, (
        f"动作已在流式期发过 → SpeakStart 不得重复发动作，实际出站={types}")
    assert types.count(Msg.PET_EMOTION) == 1, f"情绪应恰好 1 条，实际={types}"
    assert types.count(Msg.PET_BUBBLE) == 1, f"气泡应恰好 1 条（重复 SpeakStart 不刷），实际={types}"
    assert types.index(Msg.PET_EMOTION) < types.index(Msg.PET_BUBBLE), "表情应在气泡之前"
    assert not [env for env in empty.server.sent if env.type == Msg.PET_ACTION], (
        "没发过动作的回合 SpeakEnd 不应回 idle")
    assert stale.server.sent == [], f"陈旧 SpeakStart 不应发任何消息，实际={stale.server.sent}"


# --------------------------------------------------------------------------- #
# main（自足运行，不依赖 pytest；与 tests/test_integrate_quit.py 同风格）
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# ⑦ D-006p：动作来自 emotion.motion_tags 时，emotion 包不再重复携带 motion_tags（防双播）
# --------------------------------------------------------------------------- #
def test_emotion_driven_action_not_replayed() -> None:
    """D-006p（2026-11-19 真机日志 16:48:32 双播 smile01 的回归）：

    动作取自 ``emotion.motion_tags[0]`` 时，host 先发独立 ``pet.action``，
    随后 emotion 包必须把 motion_tags 清空——否则 pet ``_handle_emotion`` 会再播一次。
    """

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        emotion = {
            "emotion": "sad", "intensity": 64,
            "motion_tags": ["sad01"], "expression_tags": [],
            "source_actions": [], "window_fx": "", "tts_rate": 0.88,
        }
        inst.brain = _FakeBrain([
            _delta("text", text="有点难过"),
            _done("有点难过", actions=[], emotion=emotion),
        ], inst.server)
        inst.tts = _FakeTts(inst)
        return inst, await _drive_turn(inst)

    inst, (_done_data, _chat) = asyncio.run(scenario())
    sent = inst.server.sent
    actions = [env for env in sent
               if env.type == Msg.PET_ACTION and env.payload.get("tag") == "sad01"]
    assert len(actions) == 1, (
        "D-006p：动作应只发一次（不能 action+emotion 双播），"
        f"实际 {len(actions)}；actions={[e.payload.get('tag') for e in sent if e.type == Msg.PET_ACTION]}")
    emotions = [env for env in sent if env.type == Msg.PET_EMOTION]
    assert len(emotions) == 1, f"情绪包应恰好 1 条，实际 {len(emotions)}"
    assert emotions[0].payload.get("motion_tags") == [], (
        f"D-006p：emotion 不应再带 motion_tags（否则 pet 再播一次）：{emotions[0].payload}")
    assert emotions[0].payload.get("expression_tags") == [], emotions[0].payload


def main() -> int:
    handler = _install_log_capture()
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
            except Exception as exc:                            # noqa: BLE001
                failed += 1
                print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    logging.getLogger("host.integrate").removeHandler(handler)

    print("-" * 64)
    print("关键同步日志（原样，docs/progress-S6.md §8.11 证据）：")
    for line in _SYNC_LOGS:
        print(f"  {line}")
    print("-" * 64)
    if failed:
        print(f"bubble sync tests: FAIL {failed}/{total}")
        return 1
    print(f"bubble sync tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    print("D-006j/task-9：气泡/动作/表情与语音同时刻出现（无总线/无 pet/无 GSV、无窗口、不联网）")
    print("=" * 64)
    raise SystemExit(main())
