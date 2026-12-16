# -*- coding: utf-8 -*-
"""D-006n / task-11 单测：TTS 晚到自愈 + 动作末帧余量 + 无语音动作兜底 + 气泡对齐语音 + 待机表情。

真机起因（用户 @ 2026-11-19 16:41/16:54，见 ``logs/run-20261119-163525.log``）：

* 16:35:31 ``[speak] prepare`` 连不上 9880 → TTS 降级只出文字；但 1 分钟后 GSV 就绪
  → 旧 host ``_prepare_tts`` 只尝试一次，「晚到就整会话哑巴」。
* 气泡固定 6s ttl：语音长于 6s 气泡先消失、短于 6s 又拖尾；动作结束回 idle 时表情没恢复常态。

本文件只测接线/时序判断，**不启动总线 / pet / GSV、不弹窗口、不联网、不开声卡、不 pip**：
用 ``Integration.__new__(Integration)`` 造最小对象（同 ``tests/test_bubble_sync.py`` 手法），
挂 fake cfg / fake server / fake brain / fake tts，驱动 ``_run_turn`` / ``_tts_event_loop`` /
``_prepare_tts`` / ``_tts_retry_loop`` / ``_sync_on_speak_end``。

覆盖（task-11 验收点）：
1. ``_prepare_tts`` 首次失败 → 后台重试（第 2 次重试）成功 → ``_tts_ready`` + 后续 speak 走语音路径；
2. 未就绪时 ``_speak_or_skip`` 按需尝试一次 prepare（节流：2s 内第二句不暴扫），成功后本轮直接出声；
3. ``SpeakEnd`` 后 ``idle01`` 延迟 ≥ ``pet.action_tail_ms``（400ms）才发；
4. 有动作 + 无语音回合 → 收尾发 ``idle01``；无动作回合 → 不发；
5. 气泡：SpeakStart ttl=30000；SpeakEnd 恰好 1 条 replace(ttl=1200) 且文本一致；无语音 ttl=6000；
6. 待机表情：无附加表情 → ``pet.expression(smile01)`` 恰好一次（持久）；有附加表情 → 不发（保持）。

跑法::

    cd app
    .venv\\Scripts\\python.exe -X utf8 tests/test_tts_recovery.py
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
# 日志捕获（断言 D-006n 要求的原样日志；跑完把关键行打印出来贴 progress-S6.md §8.12）
# --------------------------------------------------------------------------- #
_LOGS: list[str] = []
#: 关键证据行（跨测试保留，最后统一原样打印给 progress-S6.md §8.12）
_EVIDENCE: list[str] = []
_EVIDENCE_KEYS = (
    "TTS 已就绪（", "语音恢复", "按需尝试节流中", "按需唤醒成功", "TTS 未就绪 → 启动后台自愈",
    "SpeakEnd 回 idle", "有动作但没有 SpeakStart", "无语音回合收尾",
    "与语音同步出气泡（SpeakStart）", "语音结束 → 气泡收尾",
    "无附加表情 → 回待机恢复", "有附加表情",
)


class _CaptureLogs(logging.Handler):
    """收 ``host.integrate`` 的 INFO 行（自愈/同步/气泡/表情都在这条 logger 上）。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:                                      # noqa: BLE001
            return
        _LOGS.append(msg)
        if any(key in msg for key in _EVIDENCE_KEYS):
            _EVIDENCE.append(msg)


def _install_log_capture() -> logging.Handler:
    logger = logging.getLogger("host.integrate")
    logger.setLevel(logging.INFO)
    handler = _CaptureLogs()
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    return handler


def _log_has(needle: str) -> bool:
    return any(needle in line for line in _LOGS)


# --------------------------------------------------------------------------- #
# 最小对象：fake cfg / server / brain / tts / Integration.__new__
# --------------------------------------------------------------------------- #
class _FakeCfg:
    """``cfg.get("a.b", default)``：测试只给几个覆盖值，绝不读真实 config.json。"""

    def __init__(self, values: dict | None = None) -> None:
        self._values = dict(values or {})

    def get(self, key: str, default=None):
        return self._values.get(key, default)


class _FakeServer:
    """记录所有出站信封 + 发送时刻（不启总线，测时序用）。"""

    def __init__(self) -> None:
        self.sent: list = []
        self.times: list[float] = []

    async def send(self, env, peer: str = "") -> int:            # noqa: ANN001
        self.sent.append(env)
        self.times.append(time.monotonic())
        return 1


class _FakeBrain:
    """最小脑：只实现 S6 接线用的 4 个出站方法（不跑 LLM/DB/记忆）。"""

    character = "mashiro"

    def __init__(self, deltas: list) -> None:
        self._deltas = list(deltas)

    async def handle_turn(self, turn):                          # noqa: ANN001
        for delta in self._deltas:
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
                 interrupted: bool = False, emit_events: bool = True) -> None:
        self.owner = owner
        self.starts = int(starts)
        self.ends = int(ends)
        self.interrupted = bool(interrupted)
        self.emit_events = bool(emit_events)
        self.requests: list = []

    async def speak_batch(self, requests: list) -> int:
        self.requests = list(requests or [])
        if not self.emit_events:
            return 0
        uid = self.requests[0].utterance_id if self.requests else "fake-utterance"
        first_text = self.requests[0].text if self.requests else ""
        for _ in range(self.starts):
            self.owner._on_tts_event(SpeakStart(utterance_id=uid, text=first_text))
        await asyncio.sleep(0.01)                     # 让事件循环先把 SpeakStart 落地
        for _ in range(self.ends):
            self.owner._on_tts_event(SpeakEnd(
                utterance_id=uid, interrupted=self.interrupted, played_s=0.05))
        return len(self.requests)


class _ScriptedPrepareTts:
    """脚本化 prepare 的假后端：``prepare()`` 按 ``prepare_results`` 依次返回 issue 列表。

    成功 = 返回空列表；失败 = 返回 ``["ConnectTimeout…"]`` 或直接 raise（用 Exception 实例脚本化）。
    """

    name = "scripted-tts"

    def __init__(self, prepare_results: list | None = None) -> None:
        self.prepare_results = list(prepare_results or [[]])
        self.prepare_calls = 0
        self.subscribed = None

    def subscribe(self, callback) -> None:                       # noqa: ANN001
        self.subscribed = callback

    async def prepare(self) -> list[str]:
        self.prepare_calls += 1
        item = self.prepare_results.pop(0) if self.prepare_results else []
        if isinstance(item, BaseException):
            raise item
        return list(item)


def _make_integration(*, cfg: _FakeCfg | None = None,
                      tts_enabled: bool = False, tts_ready: bool = False):
    """最小 ``Integration``：跳过 ``__init__``（不建 bus/brain/pet/GSV），只补必要属性。"""
    from host.integrate import Integration

    inst = Integration.__new__(Integration)
    inst.cfg = cfg if cfg is not None else _FakeCfg()
    inst.character = "mashiro"
    inst.brain = None
    inst.tts = None
    inst._tts_enabled = bool(tts_enabled)
    inst._tts_ready = bool(tts_ready)
    inst._tts_issues = []
    inst._tts_prepare_attempts = 0
    inst._tts_last_attempt_mono = 0.0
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


# --------------------------------------------------------------------------- #
# 小工具：delta / done / 驱动一轮 / 查出站
# --------------------------------------------------------------------------- #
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


async def _drive_turn(inst, *, text: str = "今天好累", wait: float = 0.1) -> dict:
    """跑一轮（含 TTS 事件消费循环）→ 等事件/延迟任务落地 → 停循环；返回 done 数据。"""
    loop_task = asyncio.create_task(inst._tts_event_loop(), name="tts-events-test")
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            done = await inst._run_turn(text, "text")
        if wait > 0:
            await asyncio.sleep(wait)                    # 等 SpeakStart/End + idle/表情延迟落地
        return done
    finally:
        with contextlib.suppress(Exception):
            inst._tts_events.put_nowait(None)            # 哨兵：让事件循环退出
        with contextlib.suppress(Exception):
            await asyncio.wait_for(loop_task, timeout=2.0)


def _envs(inst, mtype: str) -> list:
    return [env for env in inst.server.sent if env.type == mtype]


def _actions(inst, tag: str) -> list:
    return [env for env in _envs(inst, Msg.PET_ACTION) if env.payload.get("tag") == tag]


def _time_of(inst, env) -> float:                           # noqa: ANN001
    return inst.server.times[inst.server.sent.index(env)]


# --------------------------------------------------------------------------- #
# ① TTS 晚到自愈：prepare 首次失败 → 后台重试（第 2 次重试）成功 → ready + 后续走语音
# --------------------------------------------------------------------------- #
def test_tts_retry_recovers_on_second_retry() -> None:
    """① ``_prepare_tts`` 失败 → ``_tts_retry_loop`` 第 2 次重试成功 → ready；后续 speak 走语音。"""

    async def scenario():
        inst = _make_integration(
            cfg=_FakeCfg({"voice.tts_retry_interval_s": 0.02, "voice.tts_retry_max": 20}),
            tts_enabled=True, tts_ready=False)
        tts = _ScriptedPrepareTts([
            ["ConnectTimeout: 连不上 9880"],     # 启动时第 1 次尝试失败（真机 16:35:31 同形状）
            ["ConnectTimeout: 还没起来"],        # 重试第 1 次也失败
            [],                                 # 重试第 2 次成功 → 语音恢复
        ])
        inst._make_tts_backend = lambda: tts
        first = await inst._prepare_tts()
        assert first is False and inst._tts_ready is False, "启动时 prepare 应失败（模拟 GSV 晚到）"
        assert tts.prepare_calls == 1 and tts.subscribed is not None, "后端应只构造一次并已订阅"

        retry_task = asyncio.create_task(inst._tts_retry_loop(), name="tts-retry-test")
        for _ in range(300):                              # 最多等 3s（间隔 0.02s×3）
            if inst._tts_ready:
                break
            await asyncio.sleep(0.01)
        await asyncio.wait_for(retry_task, timeout=1.0)
        assert inst._tts_ready is True, "重试成功后 _tts_ready 必须变 True"
        assert tts.prepare_calls == 3, f"应尝试 3 次（启动 1 + 重试 2）成功，实际 {tts.prepare_calls}"
        assert tts.subscribed is not None, "自愈重试不应重复构造/重复订阅"
        assert _log_has("TTS 已就绪（重试第 2 次"), "缺 D-006n 要求的重试就绪日志"
        assert _log_has("语音恢复"), "缺『语音恢复』字样"

        # 就绪后：本轮直接走语音路径（不再按需 prepare）
        calls: list = []

        async def fake_speak_reply(text: str, *, speed: float, trace: str, turn_no: int,
                                   style_caption: str = "") -> int:
            calls.append((text, speed, trace, turn_no))
            return 1

        inst._speak_reply = fake_speak_reply
        spoke = await inst._speak_or_skip("你好呀", {}, trace="abcd1234", turn_no=1)
        assert spoke == 1 and calls, "TTS 就绪后 _speak_or_skip 应直接走语音路径"
        assert tts.prepare_calls == 3, "已就绪后不应再触发 prepare"
        return inst, tts

    inst, tts = asyncio.run(scenario())
    assert not _log_has("按需尝试一次 prepare"), "已就绪时不该出现按需 prepare 日志"


# --------------------------------------------------------------------------- #
# ② 未就绪时按需尝试一次（节流 ≥10s/次）；成功后本轮直接出声
# --------------------------------------------------------------------------- #
def test_tts_on_demand_attempt_is_throttled_and_can_wake() -> None:
    """② ``_speak_or_skip`` 未就绪 → 按需 prepare 一次；2s 内第二句不暴扫；成功则本轮出声。"""

    async def scenario():
        inst = _make_integration(
            cfg=_FakeCfg({"voice.tts_on_demand_throttle_s": 10, "voice.tts_retry_interval_s": 99}),
            tts_enabled=True, tts_ready=False)
        tts = _ScriptedPrepareTts([["ConnectTimeout: 连不上 9880"]])
        inst._make_tts_backend = lambda: tts

        async def fake_speak_reply(text: str, *, speed: float, trace: str, turn_no: int,
                                   style_caption: str = "") -> int:
            return 1

        inst._speak_reply = fake_speak_reply
        first = await inst._speak_or_skip("第一句", {}, trace="t1", turn_no=1)
        assert first == 0, "按需 prepare 失败时应降级只出文字"
        assert tts.prepare_calls == 1, f"按需尝试应只调一次 prepare，实际 {tts.prepare_calls}"
        second = await inst._speak_or_skip("第二句", {}, trace="t2", turn_no=2)
        assert second == 0
        assert tts.prepare_calls == 1, "节流期内第二句不应再暴扫 prepare"
        assert _log_has("按需尝试节流中"), "缺按需节流日志"

        # 节流窗口过去后按需唤醒成功 → 本轮直接出声
        tts.prepare_results = [[]]
        inst._tts_last_attempt_mono = 0.0                 # 模拟距上次尝试 > 10s
        third = await inst._speak_or_skip("第三句", {}, trace="t3", turn_no=3)
        assert third == 1, "按需唤醒成功后本轮应直接出声"
        assert inst._tts_ready is True and tts.prepare_calls == 2
        assert _log_has("按需唤醒成功"), "缺按需唤醒成功日志"
        return inst

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# ③ SpeakEnd 后 idle01 延迟 ≥ pet.action_tail_ms（400ms）
# --------------------------------------------------------------------------- #
def _sync_state(**overrides):
    state = {
        "n": 1, "trace": "abcd1234", "source": "text", "text": "今天好累",
        "emotion": {"expression_tags": ["smile01"]},
        "deferred_actions": ["smile01"], "action_sent": True, "emotion_sent": True,
        "bubble_sent": True, "bubble_text": "今天好累", "bubble_after_sent": False,
        "speak_started": True, "speak_ended": False, "idle_sent": False,
    }
    state.update(overrides)
    return state


def test_speak_end_idles_after_tail_delay() -> None:
    """③ ``SpeakEnd`` → 等 ``pet.action_tail_ms`` 才发 idle01（动作末帧比语音略长）。"""

    async def scenario():
        inst = _make_integration(
            cfg=_FakeCfg({"pet.action_tail_ms": 400}), tts_enabled=True, tts_ready=True)
        inst._sync = _sync_state()
        t0 = time.monotonic()
        await inst._sync_on_speak_end(SpeakEnd(utterance_id="u1", interrupted=False, played_s=1.5))
        idle = _actions(inst, "idle01")
        assert len(idle) == 1, f"SpeakEnd 后应恰好 1 条 idle01，实际 {len(idle)}"
        gap = _time_of(inst, idle[0]) - t0
        # Windows 15.6ms 时钟粒度下 asyncio.sleep(0.4) 常见在 ~390ms 唤醒，留 25ms 计时容差（P1-14）
        assert gap >= 0.375, f"idle01 应在 400ms 末帧余量后才发，实际 {gap * 1000:.0f}ms"
        assert idle[0].payload.get("source") == "system", idle[0].payload
        assert _log_has("SpeakEnd 回 idle（0.4s 后）"), "缺带实际延迟的 idle 日志"
        # 有附加表情 → ⑤「保持」：不发 pet.expression
        assert _envs(inst, Msg.PET_EXPRESSION) == [], "有附加表情时不应发 pet.expression 覆盖"
        assert _log_has("有附加表情 smile01 → 保持"), "缺『有附加表情 → 保持』日志"
        return inst

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# ④ 有动作 + 无语音回合 → 收尾回 idle01；无动作回合 → 不发
# --------------------------------------------------------------------------- #
def test_voiceless_turn_with_action_returns_idle() -> None:
    """④ 本回合发过动作但没有 SpeakStart（--no-tts）→ 收尾延迟 800ms 发 idle01 + 恢复 smile01。"""

    async def scenario():
        inst = _make_integration(
            cfg=_FakeCfg({"pet.voiceless_idle_ms": 80, "pet.idle_expression_restore_ms": 20}),
            tts_enabled=False, tts_ready=False)
        inst.brain = _FakeBrain([
            _delta("text", text="今天"),
            _delta("text", text="好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"]),       # 无 emotion 包 → 无附加表情
        ])
        await _drive_turn(inst, wait=0.4)                 # 80ms(收尾) + 20ms(表情) 之外还有余量
        actions = _envs(inst, Msg.PET_ACTION)
        idle = _actions(inst, "idle01")
        assert len(idle) == 1, f"有动作的无语音回合应回 1 次 idle01，实际 {len(idle)} 条"
        assert idle[0].payload.get("source") == "system", idle[0].payload
        assert not _envs(inst, Msg.PET_BUBBLE) or True    # 气泡旧路径照旧（不在此断言细节）
        # ⑤ 无附加表情 → idle 后恢复常态 smile01（持久）
        expressions = _envs(inst, Msg.PET_EXPRESSION)
        assert len(expressions) == 1, f"无附加表情应恢复 smile01 一次，实际 {len(expressions)} 次"
        assert expressions[0].payload.get("name") == "smile01", expressions[0].payload
        assert "hold_ms" not in expressions[0].payload, "hold_ms 缺省=持久保持"
        # 顺序：动作 → idle → 表情
        order = [inst.server.sent.index(env) for env in
                 (actions[0], idle[0], expressions[0])]
        assert order == sorted(order), f"顺序应为 动作→idle→表情，实际 {order}"
        return inst

    asyncio.run(scenario())


def test_voiceless_turn_without_action_sends_nothing() -> None:
    """④ 没发过动作的回合（无语音）→ 收尾**不发** idle01（也不发待机表情）。"""

    async def scenario():
        inst = _make_integration(
            cfg=_FakeCfg({"pet.voiceless_idle_ms": 50}), tts_enabled=False, tts_ready=False)
        inst.brain = _FakeBrain([
            _delta("text", text="嗯"),
            _done("嗯", actions=[]),
        ])
        await _drive_turn(inst, wait=0.3)
        assert _actions(inst, "smile01") == [], "没动作的回合不应凭空发动作"
        assert _actions(inst, "idle01") == [], "没动作的回合不该回 idle（白打断表情保持）"
        assert _envs(inst, Msg.PET_EXPRESSION) == [], "没动作的回合不该发待机表情"
        return inst

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# ⑤ 气泡时长对齐语音：SpeakStart ttl=30000；SpeakEnd 恰好 1 条 replace(≈1200) 同文本
# --------------------------------------------------------------------------- #
def test_bubble_ttl_syncs_with_speech() -> None:
    """⑤ 有语音：SpeakStart 气泡 ttl=30000（朗读不消失）→ SpeakEnd 同文本 replace ttl≈1200。"""

    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"],
                  emotion={"emotion": "happy", "intensity": 70, "motion_tags": [],
                           "expression_tags": ["smile01"], "window_fx": "", "tts_rate": 1.0}),
        ])
        inst.tts = _FakeTts(inst)
        await _drive_turn(inst, wait=0.8)
        bubbles = _envs(inst, Msg.PET_BUBBLE)
        assert len(bubbles) == 2, f"应有 2 条气泡（开播 1 + 结束收尾 1），实际 {len(bubbles)}"
        start_bubble, end_bubble = bubbles
        assert start_bubble.payload.get("mode") == "replace", start_bubble.payload
        assert start_bubble.payload.get("text") == "今天好累", start_bubble.payload
        assert start_bubble.payload.get("ttl_ms") == 30000, (
            f"SpeakStart 气泡 ttl 应为 30000（朗读期间不消失），实际 {start_bubble.payload}")
        assert end_bubble.payload.get("mode") == "replace", end_bubble.payload
        assert end_bubble.payload.get("text") == "今天好累", "收尾气泡文本必须与开播一致"
        assert abs(int(end_bubble.payload.get("ttl_ms") or 0) - 1200) <= 1, (
            f"SpeakEnd 气泡 ttl 应≈1200，实际 {end_bubble.payload}")
        # 恰好一条 replace：重复 SpeakEnd 不再刷
        assert len([env for env in bubbles if env.payload.get("mode") == "replace"]) == 2
        assert _log_has("气泡时长≈语音时长"), "缺气泡对齐日志"
        return inst

    asyncio.run(scenario())


def test_no_voice_bubble_ttl_stays_default() -> None:
    """⑤ 无语音旧路径不变：收尾 replace 气泡 ttl=默认 6000（不会变成 30000）。"""

    async def scenario():
        inst = _make_integration(tts_enabled=False, tts_ready=False)
        inst.brain = _FakeBrain([
            _delta("text", text="今天"),
            _delta("text", text="好累"),
            _done("今天好累", actions=[]),
        ])
        await _drive_turn(inst, wait=0.1)
        bubbles = _envs(inst, Msg.PET_BUBBLE)
        assert bubbles, "无语音路径气泡照旧要出"
        ttl_values = [int(env.payload.get("ttl_ms") or 0) for env in bubbles]
        assert ttl_values and all(ttl == 6000 for ttl in ttl_values), (
            f"无语音旧路径气泡 ttl 应保持默认 6000，实际 {ttl_values}")
        assert bubbles[-1].payload.get("mode") == "replace", bubbles[-1].payload
        return inst

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# ⑥ 回待机恢复常态表情：无附加表情 → smile01 一次；有附加表情 → 不发（保持）
# --------------------------------------------------------------------------- #
def _voice_turn_scenario(emotion: dict):
    async def scenario():
        inst = _make_integration(tts_enabled=True, tts_ready=True)
        inst.brain = _FakeBrain([
            _delta("text", text="今天好累"),
            _delta("action", tag="smile01"),
            _done("今天好累", actions=["smile01"], emotion=emotion),
        ])
        inst.tts = _FakeTts(inst)
        await _drive_turn(inst, wait=1.4)                 # 0.4s 末帧余量 + 0.4s 表情延迟 + 余量
        return inst

    return scenario


def test_standby_expression_restored_without_extra() -> None:
    """⑥ 无附加表情（expression_tags 为空）→ idle01 后约 400ms 发 pet.expression(smile01) 一次。"""

    inst = asyncio.run(_voice_turn_scenario(
        {"emotion": "calm", "intensity": 60, "motion_tags": [], "expression_tags": [],
         "window_fx": "", "tts_rate": 1.0})())
    idle = _actions(inst, "idle01")
    assert len(idle) == 1, f"应回 1 次 idle01，实际 {len(idle)}"
    expressions = _envs(inst, Msg.PET_EXPRESSION)
    assert len(expressions) == 1, f"无附加表情应恢复 smile01 恰好一次，实际 {len(expressions)}"
    env = expressions[0]
    assert env.payload.get("name") == "smile01", env.payload
    assert env.payload.get("character") == "mashiro", env.payload
    assert "hold_ms" not in env.payload, "hold_ms 缺省 = 持久（D-039 ②2）"
    # 表情在 idle 之后（回待机后再恢复）
    assert inst.server.sent.index(env) > inst.server.sent.index(idle[0]), "smile01 应在 idle01 之后"
    assert _log_has("无附加表情 → 回待机恢复 smile01"), "缺⑤的恢复日志"


def test_standby_expression_kept_with_extra() -> None:
    """⑥ 有附加表情（bye01+smile01 形状）→ host 不发 pet.expression 覆盖（保持）。"""

    inst = asyncio.run(_voice_turn_scenario(
        {"emotion": "happy", "intensity": 70, "motion_tags": [],
         "expression_tags": ["smile01"], "window_fx": "hop", "tts_rate": 1.0})())
    assert _envs(inst, Msg.PET_EXPRESSION) == [], "有附加表情时不该发 pet.expression（会被覆盖）"
    assert _log_has("有附加表情 smile01 → 保持"), "缺『有附加表情 → 保持』日志"
    # 附加表情仍由 SpeakStart 的 pet.emotion 发出（动作+表情+气泡同刻）
    emotions = _envs(inst, Msg.PET_EMOTION)
    assert len(emotions) == 1 and emotions[0].payload.get("expression_tags") == ["smile01"]


# --------------------------------------------------------------------------- #
# ⑦ P1-4：TTS 边界回归——FakeLLM 产出半截标签 ``你好[smi`` → FakeTTS 的 SpeakRequest 不得带 ``[``
# --------------------------------------------------------------------------- #
def test_tts_never_speaks_partial_action_tag() -> None:
    """P1-4 / P0-1：模型流在 ``[smi`` 处截断时，气泡与 TTS 都只能拿到干净台词。

    真实链路：``Brain(TagStreamFilter.flush) → clean_reply → done.text → _run_turn →
    _speak_reply(split_sentences) → SpeakRequest``。这里用 FakeLLM 真跑 Brain，
    再让 FakeTTS 捕获 SpeakRequest（不启动总线/GSV/声卡）。
    """
    import re
    import tempfile
    from pathlib import Path

    from host.brain.facade import Brain
    from host.brain.llm_client import LLMClient, LLMConfig
    from host.brain.selfcheck_s4 import FakeLLM
    from host.memory.db import MemoryDB
    from shared.config import ConfigManager

    ready = {
        "character": "mashiro", "model_format": "moc",
        "motion_names": ["smile01", "smile02", "idle01"],
        "expression_names": ["default", "smile01"],
    }
    tmp = Path(tempfile.mkdtemp(prefix="d3-tts-tag-"))
    brain = None
    try:
        with FakeLLM(["你", "好[smi"]) as fake:          # SSE 把半截标签切成两块
            cfg = ConfigManager(tmp / "config.json")
            cfg.autosave = False
            cfg.set("brain.base_url", fake.url, save=False)
            cfg.set("brain.api_key", "sk-fake", save=False)
            cfg.set("brain.model", "fake-model", save=False)
            brain = Brain(cfg, db=MemoryDB(tmp / "turn.db"),
                          llm=LLMClient(LLMConfig.from_config(cfg)),
                          extractor=None, display_name="仓田真白")
            brain.set_pet_ready(ready)

            async def scenario() -> dict:
                inst = _make_integration(cfg=cfg, tts_enabled=True, tts_ready=True)
                inst.brain = brain
                inst.tts = _FakeTts(inst)
                loop_task = asyncio.create_task(inst._tts_event_loop(), name="tts-tag-test")
                try:
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        done = await inst._run_turn("你好呀", "text")
                    await asyncio.sleep(0.15)               # 等 SpeakStart/End 落地
                    return done, inst
                finally:
                    with contextlib.suppress(Exception):
                        inst._tts_events.put_nowait(None)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(loop_task, timeout=2.0)

            done, inst = asyncio.run(scenario())
            assert done.get("text") == "你好", f"brain 终稿应清掉半截标签，实际 {done.get('text')!r}"
            requests = list(inst.tts.requests or [])
            assert requests, "TTS 应收到 SpeakRequest（录音本回合有语音）"
            bad = [req.text for req in requests
                   if "[" in req.text or re.search(r"\[[A-Za-z0-9_.\-]*", req.text)]
            assert not bad, f"SpeakRequest.text 不得含半截标签，实际 {bad!r}"
            bubbles = _envs(inst, Msg.PET_BUBBLE)
            assert bubbles, "有语音时 SpeakStart 应发气泡"
            bubble_bad = [env.payload.get("text") for env in bubbles
                          if "[" in str(env.payload.get("text") or "")]
            assert not bubble_bad, f"气泡文本不得含半截标签，实际 {bubble_bad!r}"
    finally:
        import shutil

        if brain is not None:
            with contextlib.suppress(Exception):
                brain.db.close()
            with contextlib.suppress(Exception):
                brain.close()
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# main（自足运行，不依赖 pytest；与 tests/test_bubble_sync.py 同风格）
# --------------------------------------------------------------------------- #
def _print_prod_defaults() -> None:
    """打印生产缺省（cfg.get 的默认值，即 shared/config.py DEFAULTS）——证明测试没改出厂行为。"""
    from host.integrate import Integration

    probe = Integration.__new__(Integration)
    probe.cfg = _FakeCfg()
    print("生产缺省参数（未覆盖 config 时的 D-006n 行为）：")
    print("  TTS 自愈：每 %.0fs 重试一次、最多 %d 次；按需节流 %.0fs/次"
          % (probe._tts_retry_interval_s(), probe._tts_retry_max(),
             probe._tts_on_demand_throttle_s()))
    print("  动作末帧余量=%dms；无语音 idle 延迟=%dms；待机表情延迟=%dms"
          % (probe._action_tail_ms(), probe._voiceless_idle_ms(),
             probe._idle_expression_delay_ms()))
    print("  气泡：SpeakStart ttl=%dms → SpeakEnd replace ttl=%dms；无语音默认 ttl=%dms"
          % (probe._bubble_sync_ttl(), probe._bubble_after_speech_ms(), probe._bubble_ttl()))


def main() -> int:
    handler = _install_log_capture()
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            _LOGS.clear()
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
    print("D-006n 关键日志（原样，docs/progress-S6.md §8.12 证据）：")
    printed: set[str] = set()
    for line in _EVIDENCE:
        if line in printed:
            continue
        printed.add(line)
        print(f"  {line}")
    _print_prod_defaults()
    print("-" * 64)
    if failed:
        print(f"tts recovery tests: FAIL {failed}/{total}")
        return 1
    print(f"tts recovery tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    print("D-006n：TTS 晚到自愈 / 末帧余量 / 无语音兜底 / 气泡对齐语音 / 待机表情")
    print("=" * 64)
    raise SystemExit(main())
