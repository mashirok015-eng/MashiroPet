# -*- coding: utf-8 -*-
"""主动问候单测（task-4 + task-11）：**启动问候 + 回座问候** 规则/状态机/文案/冷却桶解耦。

用户拍板（2026-11-28）：只加这两项、默认启用；午间/下午窗口与 water/sedentary 触发条件不变。

task-11（lead1 @14:12 §4③）：事件型问候用**独立冷却桶** ``proactive.greeting_cooldown_min``，
**不占/不吃** ``global_cooldown_min``——否则 startup 在 coding/work ×2=60min 下会把首次
water 提醒从 45min 推迟到 ~60min。同时核对 lead1 §4 其它避坑点（首 tick 不触发 / 同 tick 不双发 /
回座需离开≥30min 且期间无对话 / 启动后 <5min 不连发 / 每启动周期一次）。

覆盖：

* 规则数据：``resources/proactive/rules.json`` 7 条（原 5 条语义不变 + startup/return），
  ``kind`` 唯一、``greeting_kind()`` 映射正确、内置兜底同步；
* **startup**：延迟到点触发一次 / delay_s 可配置 / 首 tick 不触发 / quiet_hours 内启动不触发且
  不补发 / 跨入静默时段后过期不补发 / 到点后窗口被闸门挡住作废不补发 / 每进程只一次 / disabled；
* **return**：离开 ≥absence_min 后首次在场触发 / 不足阈值不触发 / 每个事件只一次 /
  无 senses 时退化为「距上次交互 ≥absence_min 的首个新交互」（受 3min 交互抑制且期间有对话不触发）/
  quiet_hours 内不触发 / 启动后 <5min 不连发 / disabled；
* **冷却桶解耦（task-11 核心）**：startup 开口后 water 仍按 45min 准点（不被 60min 全局冷却拖延）；
  回座问候不被普通全局冷却挡住；普通规则 global_cooldown_min（coding/work ×2）语义不变；
  问候自己的 ``greeting_cooldown_min`` 可配；per_day_cap / suppress_after_interaction_min /
  quiet_hours 等全局闸门对问候仍生效；
* 文案：问候走现有 generator；失败/超时 fallback 用**按 kind 专用**预置文案
  （不会落到「记得喝水哦」这种通用句）；NO_SPEAK 静默且不耗冷却；
* host 接线：``_proactive_loop`` 已把 snapshot(含 state/idle_s) 与 interaction_age_s
  传给 scheduler；TTS 未就绪时走既有 ``_emit_turn_fallback``（只出文字一次）→
  本任务**不需要改 host/integrate.py**（结构断言）。

不联网、不出声、不弹窗、不读写真实 config.json（临时目录 ConfigManager）。
跑法::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe -X utf8 tests/test_proactive_greeting.py
"""

from __future__ import annotations

import inspect
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                                  # noqa: E402

from host.proactive import (                                             # noqa: E402
    BUILTIN_RULE_IDS,
    DEFAULT_FALLBACKS,
    GREETING_KINDS,
    ProactiveGenerator,
    Scheduler,
    build_scheduler,
    greeting_kind,
    is_greeting_rule,
    load_rules,
    parse_rules,
)
from host.proactive.rules import parse_hhmm                             # noqa: E402

SCRATCH_ROOT = APP_ROOT / "_data" / "senses"
RULES_FILE = APP_ROOT / "resources" / "proactive" / "rules.json"
T0 = datetime(2026, 11, 19, 15, 0)                 # 工作日下午 15:00（非静默）


# --------------------------------------------------------------------------- #
# 工具 / 测试替身
# --------------------------------------------------------------------------- #
class FakeCalendar:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float = 0.0, seconds: float = 0.0) -> datetime:
        self.now = self.now + timedelta(minutes=float(minutes), seconds=float(seconds))
        return self.now


def scratch(name: str) -> Path:
    path = SCRATCH_ROOT / ("test-tmp-greeting-%s-%d"
                           % (name, int(time.time() * 1_000_000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cfg_at(tmp: Path) -> ConfigManager:
    cfg = ConfigManager(tmp / "config.json")
    cfg.autosave = False
    return cfg


def real_rules(ids: Optional[List[str]] = None):
    """从真实 rules.json 取规则；``ids`` 给定时按给定顺序返回（缺规则直接报错）。"""
    rules = load_rules(RULES_FILE)
    if ids is None:
        return rules
    by_id = {rule.id: rule for rule in rules}
    missing = [rule_id for rule_id in ids if rule_id not in by_id]
    assert not missing, "rules.json 缺少规则：%r" % missing
    return [by_id[rule_id] for rule_id in ids]


def greeting_rules():
    return real_rules(["startup", "return"])


def return_only():
    return real_rules(["return"])


def present_snap(state: str = "coding", idle_s: float = 5.0,
                 active_min: float = 30.0) -> Dict[str, Any]:
    """用户在场快照（senses 分类器口径：活跃状态 + 输入空闲 <120s）。"""
    return {"state": state, "idle_s": idle_s, "active_min": active_min,
            "late_night": False, "now": "15:00"}


def away_snap(idle_s: float = 1800.0) -> Dict[str, Any]:
    """用户离开快照（state=away；idle_s 与 senses 的 away_after_s=900 对齐）。"""
    return {"state": "away", "idle_s": idle_s, "active_min": 0.0,
            "late_night": False, "now": "15:00"}


def at(cal: FakeCalendar, s: Scheduler, snap: Dict[str, Any],
       *, interaction_age_s: Optional[float] = None, speaking: bool = False) -> Any:
    """在 FakeCalendar 当前时刻 tick 一次（不推进时间）。"""
    return s.tick(snap, interaction_age_s=interaction_age_s, speaking=speaking,
                  now=cal.now)


class FakeLLM:
    """aux 模型假客户端（无网络）：固定返回文本/抛异常。"""

    def __init__(self, text: Any = "嗯。", *, raise_exc: Optional[Exception] = None) -> None:
        self.text = text
        self.raise_exc = raise_exc
        self.calls: List[List[Dict[str, str]]] = []

    def complete(self, messages: List[Dict[str, str]], **kwargs: Any) -> Any:
        self.calls.append(messages)
        if self.raise_exc is not None:
            raise self.raise_exc
        return SimpleNamespace(text=self.text, usage={}, model="fake-aux", latency_ms=5)


def fake_greeting_cue(kind: str = "startup") -> SimpleNamespace:
    tone = {"startup": "轻轻打个招呼就好，自然、不要求回应",
            "return": "欢迎回来式的轻问候，自然、不追问"}.get(kind, "")
    return SimpleNamespace(rule_id=kind, kind=kind, tone=tone, urgency="low",
                           reason="test", snapshot={})


def make_rule(**overrides: Any):
    """造一条**宽松**普通规则（默认 coding 连续 5min；interval/cooldown 1min；daily 9）。"""
    data: Dict[str, Any] = {
        "id": "test_rule", "kind": "water",
        "when": {"states": ["coding"], "min_duration_min": 5},
        "interval_min": 1, "daily": 9, "cooldown_min": 1,
        "tone": "轻声提醒", "urgency": "normal",
    }
    data.update(overrides)
    return parse_rules([data])[0]


# --------------------------------------------------------------------------- #
# 1. 规则数据：新增两条问候规则，原 5 条语义不变
# --------------------------------------------------------------------------- #
def test_rules_file_has_seven_rules_and_greetings() -> None:
    """真实 rules.json：7 条 = 原 5 条（语义未改）+ startup + return；id 唯一。"""
    rules = load_rules(RULES_FILE)
    ids = [rule.id for rule in rules]
    assert ids == list(BUILTIN_RULE_IDS), "资源文件与内置兜底应一致：%r" % ids
    assert len(ids) == len(set(ids)) == 7, "id 必须唯一且 7 条：%r" % ids
    by_id = {rule.id: rule for rule in rules}

    # 原 5 条语义不动（用户拍板：午间/下午窗口、water/sedentary 一律不改）
    assert by_id["morning"].days == (0, 1, 2, 3, 4)
    assert by_id["morning"].time_window == (parse_hhmm("08:00"), parse_hhmm("10:00"))
    assert by_id["water"].states == ("coding", "work", "gaming")
    assert by_id["water"].min_duration_min == 45
    assert by_id["water"].active_window == (9 * 60, 22 * 60)
    assert by_id["sedentary"].states == ("coding", "work")
    assert by_id["sedentary"].min_duration_min == 90
    assert by_id["late_night"].time_window == (23 * 60, 6 * 60)
    assert by_id["late_night"].late_night_exempt is True
    assert by_id["bedtime"].states == ("gaming", "media")

    # 新增两条
    assert [by_id["startup"].kind, by_id["return"].kind] == ["startup", "return"]
    assert by_id["startup"].daily == 1, "启动问候每进程/每天只一次"
    assert by_id["return"].daily == 3
    # P0-6：七条规则都补了 max_per_session（morning/bedtime 外 ≤1；当前全 1）
    assert all(rule.max_per_session == 1 for rule in rules), \
        [(rule.id, rule.max_per_session) for rule in rules]
    assert by_id["startup"].tone and by_id["return"].tone
    assert by_id["startup"].urgency == "low" and by_id["return"].urgency == "low"
    # 事件型问候不写 when 常规条件（states/time/duration 都为空 → 不会被场景条件挡住）
    for rule_id in ("startup", "return"):
        rule = by_id[rule_id]
        assert not rule.states and not rule.time_window and rule.min_duration_min == 0


def test_greeting_kind_mapping() -> None:
    """kind → 条件判定：只有 startup/return 是事件型问候，其它 kind 走 when 常规条件。"""
    assert GREETING_KINDS == ("startup", "return")
    by_id = {rule.id: rule for rule in load_rules(RULES_FILE)}
    assert greeting_kind(by_id["startup"]) == "startup"
    assert greeting_kind(by_id["return"]) == "return"
    assert is_greeting_rule(by_id["startup"]) is True
    for rule_id in ("morning", "water", "sedentary", "late_night", "bedtime"):
        assert greeting_kind(by_id[rule_id]) is None, rule_id
        assert is_greeting_rule(by_id[rule_id]) is False, rule_id
    # 坏文件兜底也要包含两条问候（不然规则文件坏掉问候就消失）
    builtin_ids = list(BUILTIN_RULE_IDS)
    assert builtin_ids[-2:] == ["startup", "return"], builtin_ids


def test_greeting_rules_do_not_preempt_existing_rule() -> None:
    """同一 tick 原规则（late_night）优先命中：问候是追加规则、不改变既有优先级。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    s = Scheduler(real_rules(), cfg_at(scratch("priority")), clock=cal)
    snap = {"state": "gaming", "idle_s": 5.0, "active_min": 47.0,
            "late_night": True, "now": "23:40"}
    cue = at(cal, s, snap, interaction_age_s=9999)
    assert cue is not None and cue.rule_id == "late_night", \
        "既有规则应保持优先（问候不能抢 late_night）：%r" % (cue and cue.rule_id)


# --------------------------------------------------------------------------- #
# 2. startup：延迟触发 / quiet_hours / 窗口 / 只一次 / 开关
# --------------------------------------------------------------------------- #
def test_startup_fires_after_delay() -> None:
    """启动后 delay_s（默认 30s）到点触发一次轻问候；**首 tick 只记录、不触发**（lead1 §4①）。"""
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg_at(scratch("startup-delay")), clock=cal)
    assert at(cal, s, present_snap()) is None, "首 tick 不应触发问候（UI/窗口刚建）"
    assert "startup_first_tick" in s.last_skip_reason, s.last_skip_reason
    cal.advance(seconds=20)
    assert at(cal, s, present_snap()) is None
    assert "startup_delay" in s.last_skip_reason, s.last_skip_reason
    cal.advance(seconds=11)                                    # 共 31s ≥ 30s
    cue = at(cal, s, present_snap())
    assert cue is not None and cue.rule_id == "startup", s.last_skip_reason
    assert cue.kind == "startup" and cue.urgency == "low"
    assert "启动问候" in cue.reason, cue.reason
    assert cue.tone, "问候规则必须带 tone_hint 进 prompt"
    s.mark_result(cue, "spoke", now=cal.now)
    assert s.status(now=cal.now)["spoke_today"] == 1
    assert s.status(now=cal.now)["startup_greeting"]["fired"] is True


def test_startup_delay_and_window_configurable() -> None:
    """``proactive.startup_greeting.delay_s`` 可配置（0 = 第二个 tick 起；首 tick 仍不触发）。"""
    tmp = scratch("startup-cfg")
    cfg = cfg_at(tmp)
    cfg.set("proactive.startup_greeting.delay_s", 10, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg, clock=cal)
    assert at(cal, s, present_snap()) is None
    cal.advance(seconds=9)
    assert at(cal, s, present_snap()) is None
    cal.advance(seconds=2)                                     # 11s ≥ 10s
    cue = at(cal, s, present_snap())
    assert cue is not None and cue.rule_id == "startup"

    # delay_s=0：首 tick 只记录启动时刻（first-tick 保护），第二个 tick 才可开口（lead1 §4①）
    cfg0 = cfg_at(scratch("startup-cfg0"))
    cfg0.set("proactive.startup_greeting.delay_s", 0, save=False)
    cal0 = FakeCalendar(T0)
    s0 = Scheduler(greeting_rules(), cfg0, clock=cal0)
    assert at(cal0, s0, present_snap()) is None, "delay=0 也不能在首 tick 触发"
    assert "startup_first_tick" in s0.last_skip_reason, s0.last_skip_reason
    cal0.advance(seconds=15)                                   # 第二个 tick
    cue0 = at(cal0, s0, present_snap())
    assert cue0 is not None and cue0.rule_id == "startup", \
        "delay=0 时窗口 10min 内第二 tick 应开口：%s" % s0.last_skip_reason

    # 到点后的有效窗口可配置
    cfgw = cfg_at(scratch("startup-window"))
    cfgw.set("proactive.startup_greeting.delay_s", 0, save=False)
    cfgw.set("proactive.startup_greeting.window_min", 1, save=False)
    calw = FakeCalendar(T0)
    sw = Scheduler(greeting_rules(), cfgw, clock=calw)
    at(calw, sw, present_snap(), speaking=True)               # 首 tick 记录启动时刻（说话中挡住）
    assert "speaking" in sw.last_skip_reason
    calw.advance(minutes=2)                                    # 超过 1 分钟窗口
    assert at(calw, sw, present_snap()) is None
    assert "startup_window_expired" in sw.last_skip_reason, sw.last_skip_reason


def test_startup_quiet_hours_no_catchup() -> None:
    """quiet_hours（00:30–08:00）内启动：本次不问候、**08:00 后也不补发**。"""
    cal = FakeCalendar(datetime(2026, 11, 20, 0, 40))          # 静默时段内
    s = Scheduler(real_rules(["startup"]), cfg_at(scratch("startup-quiet")), clock=cal)
    assert at(cal, s, away_snap()) is None
    assert s.status(now=cal.now)["startup_greeting"]["cancelled"] is True
    assert s.status(now=cal.now)["startup_greeting"]["cancel_reason"] == "quiet_hours"
    # 直接在 08:10 tick：窗口早已过期，不能补发
    cal.now = datetime(2026, 11, 20, 8, 10)
    assert at(cal, s, present_snap()) is None, "静默时段内启动后不允许补发启动问候"
    assert "startup" in s.last_skip_reason and "startup_skipped" in s.last_skip_reason, \
        s.last_skip_reason
    assert s.status(now=cal.now)["startup_greeting"]["fired"] is False


def test_startup_crossing_into_quiet_expires() -> None:
    """启动时非静默、到点已跨入静默（00:30 边界）：不问候，且静默结束后过期不补发。"""
    cal = FakeCalendar(datetime(2026, 11, 20, 0, 29, 50))      # 00:29:50 非静默
    s = Scheduler(greeting_rules(), cfg_at(scratch("startup-cross")), clock=cal)
    assert at(cal, s, present_snap()) is None                  # 记录启动、进入 30s 延迟
    cal.now = datetime(2026, 11, 20, 0, 30, 20)                # 到点，但已静默
    assert at(cal, s, present_snap()) is None
    assert "quiet_hours" in s.last_skip_reason, s.last_skip_reason
    cal.now = datetime(2026, 11, 20, 8, 0, 30)                 # 静默结束
    assert at(cal, s, present_snap()) is None, "跨入静默后不允许 08:00 补发"
    assert "startup_window_expired" in s.last_skip_reason, s.last_skip_reason


def test_startup_window_expiry_no_catchup() -> None:
    """到点后窗口内一直被闸门挡住（说话中/交互抑制）→ 作废，迟到的 tick 不补发。"""
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg_at(scratch("startup-window2")), clock=cal)
    assert at(cal, s, present_snap()) is None
    cal.advance(seconds=31)
    assert at(cal, s, present_snap(), speaking=True) is None    # 说话中挡住
    assert "speaking" in s.last_skip_reason
    cal.advance(minutes=12)                                    # 超过 10 分钟窗口
    assert at(cal, s, present_snap()) is None
    assert "startup_window_expired" in s.last_skip_reason, s.last_skip_reason


def test_startup_only_once_per_process() -> None:
    """每进程只问候一次：当天/次日再 tick 都不会第二次（重启才重置）。"""
    tmp = scratch("startup-once")
    cfg = cfg_at(tmp)
    cfg.set("proactive.global_cooldown_min", 1, save=False)    # 让冷却不是干扰项
    cal = FakeCalendar(T0)
    s = Scheduler(real_rules(["startup"]), cfg, clock=cal)
    at(cal, s, present_snap("gaming"))
    cal.advance(seconds=31)
    cue = at(cal, s, present_snap("gaming"))
    assert cue is not None and cue.rule_id == "startup"
    s.mark_result(cue, "spoke", now=cal.now)
    for minutes in (5, 60, 24 * 60):                           # 含跨天
        cal.advance(minutes=minutes)
        assert at(cal, s, present_snap("gaming")) is None, \
            "启动问候已发过，不应重复：%d min" % minutes
        assert "startup_done" in s.last_skip_reason, s.last_skip_reason


def test_startup_disabled_switch() -> None:
    """``proactive.startup_greeting.enabled=false`` → 启动问候不触发（其余规则不受影响）。"""
    tmp = scratch("startup-off")
    cfg = cfg_at(tmp)
    cfg.set("proactive.startup_greeting.enabled", False, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg, clock=cal)
    for _ in range(3):
        cal.advance(seconds=20)
        assert at(cal, s, present_snap()) is None
    assert "startup_disabled" in s.last_skip_reason, s.last_skip_reason
    assert s.status(now=cal.now)["startup_greeting"]["fired"] is False


def test_proactive_disabled_returns_no_scheduler() -> None:
    """``proactive.enabled=false``（总开关）→ build_scheduler 返回 None（问候也完全安静）。"""
    cfg = cfg_at(scratch("proactive-off"))
    cfg.set("proactive.enabled", False, save=False)
    assert build_scheduler(cfg) is None


# --------------------------------------------------------------------------- #
# 3. return：离开-回来阈值 / 只一次 / 兜底口径 / 开关 / 静默
# --------------------------------------------------------------------------- #
def test_return_presence_after_absence() -> None:
    """离开 ≥30min 后首次检测到在场 → 触发一次「回座」问候（senses 口径）。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-presence")), clock=cal)
    assert at(cal, s, present_snap()) is None                  # 先有在场基线
    cal.advance(minutes=5)
    assert at(cal, s, present_snap()) is None
    cal.advance(minutes=25)                                    # 离开开始（t+30）
    assert at(cal, s, away_snap(1800.0)) is None
    assert "no_return_event" in s.last_skip_reason
    cal.advance(minutes=10)                                    # 离开已 10min
    assert at(cal, s, away_snap(2400.0)) is None
    cal.advance(minutes=1)                                     # 回来（无输入已 40min）
    cue = at(cal, s, present_snap())
    assert cue is not None and cue.rule_id == "return", s.last_skip_reason
    assert cue.kind == "return" and "回座" in cue.reason, cue.reason
    assert "40" in cue.reason, "reason 应体现离开约 40 分钟：%r" % cue.reason
    s.mark_result(cue, "spoke", now=cal.now)
    st = s.status(now=cal.now)
    assert st["spoke_today"] == 1
    assert st["return_greeting"]["last_absence_min"] == 40.0, st["return_greeting"]


def test_return_below_threshold_no_greeting() -> None:
    """离开不足 absence_min（默认 30min）→ 不触发回座问候。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-short")), clock=cal)
    assert at(cal, s, present_snap()) is None
    cal.advance(minutes=5)
    assert at(cal, s, away_snap(900.0)) is None
    cal.advance(minutes=24)                                    # 离开约 24min < 30min
    assert at(cal, s, present_snap()) is None, "不足阈值不应问候"
    assert "no_return_event" in s.last_skip_reason, s.last_skip_reason
    assert s.status(now=cal.now)["return_greeting"]["pending"] is False


def test_return_only_once_per_event() -> None:
    """一次离开-回来只问候一次；继续在场不会重复；下一次离开回来可再问候。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-once")), clock=cal)
    assert at(cal, s, present_snap("gaming")) is None
    cal.advance(minutes=5)
    at(cal, s, away_snap(900.0))
    cal.advance(minutes=35)
    at(cal, s, away_snap(2400.0))
    cal.advance(minutes=1)
    cue1 = at(cal, s, present_snap("gaming"))
    assert cue1 is not None and cue1.rule_id == "return", s.last_skip_reason
    s.mark_result(cue1, "spoke", now=cal.now)
    # 同一事件：继续在场很多 tick 都不再问候
    for _ in range(4):
        cal.advance(minutes=5)
        assert at(cal, s, present_snap("gaming")) is None
    # 第二次离开 ≥30min 后回来（距上次开口 >60min 的 interval）→ 可再次问候
    cal.advance(minutes=5)
    at(cal, s, away_snap(900.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(3000.0))
    cal.advance(minutes=1)
    cue2 = at(cal, s, present_snap("gaming"))
    assert cue2 is not None and cue2.rule_id == "return", \
        "第二次离开-回来应可再问候：%s" % s.last_skip_reason


def test_return_interaction_fallback_without_senses() -> None:
    """无 senses 在场信号时：距上次交互 ≥30min 的首个新交互也判回座（受 3min 交互抑制）。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-interaction")), clock=cal)
    unknown = {"state": "unknown", "idle_s": 0.0, "active_min": 0.0, "late_night": False}
    assert at(cal, s, unknown, interaction_age_s=None) is None
    cal.advance(minutes=5)
    assert at(cal, s, unknown, interaction_age_s=300.0) is None
    cal.advance(minutes=30)
    assert at(cal, s, unknown, interaction_age_s=2100.0) is None   # 35min 无交互
    cal.advance(seconds=15)
    # 新交互（interaction_age 从 2100s 掉回 15s）→ 回座事件 latch，但 3min 交互抑制挡住
    assert at(cal, s, unknown, interaction_age_s=15.0) is None
    assert "conversation_active" in s.last_skip_reason, s.last_skip_reason
    assert s.status(now=cal.now)["return_greeting"]["pending"] is True
    cal.advance(minutes=3, seconds=5)                          # 过 3min 交互抑制
    cue = at(cal, s, unknown, interaction_age_s=200.0)
    assert cue is not None and cue.rule_id == "return", s.last_skip_reason
    assert "interaction" in cue.reason, cue.reason
    s.mark_result(cue, "spoke", now=cal.now)


def test_return_blocked_in_quiet_hours() -> None:
    """quiet_hours（00:30–08:00）内回来也不问候（不破静默时段）。"""
    cal = FakeCalendar(datetime(2026, 11, 20, 0, 40))
    s = Scheduler(return_only(), cfg_at(scratch("return-quiet")), clock=cal)
    at(cal, s, away_snap(1800.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(4200.0))
    cal.advance(minutes=1)
    assert at(cal, s, present_snap("gaming")) is None
    assert "quiet_hours" in s.last_skip_reason, s.last_skip_reason


def test_return_disabled_switch() -> None:
    """``proactive.return_greeting.enabled=false`` → 不再触发回座问候。"""
    tmp = scratch("return-off")
    cfg = cfg_at(tmp)
    cfg.set("proactive.return_greeting.enabled", False, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg, clock=cal)
    at(cal, s, present_snap())
    cal.advance(minutes=5)
    at(cal, s, away_snap(900.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(3000.0))
    cal.advance(minutes=1)
    assert at(cal, s, present_snap()) is None
    assert "return_disabled" in s.last_skip_reason, s.last_skip_reason


# --------------------------------------------------------------------------- #
# 4. 冷却桶解耦（2026-11-28 lead1 §4③）+ 其余全局闸门仍生效
# --------------------------------------------------------------------------- #
def test_startup_does_not_delay_water() -> None:
    """**核心回归**：startup 开口后不占 global_cooldown_min → 首次 water 仍按 45min 触发。

    旧行为：startup 在 coding 状态把全局冷却设为 30min×2=60min → water（45min）被推迟到 ~60min。
    新行为：问候进独立冷却桶（默认 0），water 的全局桶仍是空的 → 13:45 准点提醒。
    """
    cal = FakeCalendar(datetime(2026, 11, 28, 13, 0, 0))
    s = Scheduler(real_rules(["startup", "water"]), cfg_at(scratch("water-after-startup")),
                  clock=cal)
    # 启动（13:00:00 coding 连续活跃 0.5min）→ 13:00:31 启动问候
    assert at(cal, s, present_snap("coding", active_min=0.5)) is None
    cal.advance(seconds=31)
    startup_cue = at(cal, s, present_snap("coding", active_min=1.0))
    assert startup_cue is not None and startup_cue.rule_id == "startup", s.last_skip_reason
    s.mark_result(startup_cue, "spoke", now=cal.now)
    st = s.status(now=cal.now)
    assert st["last_greeting_min_ago"] is not None, "问候应进独立桶：%s" % st
    assert st["last_non_greeting_min_ago"] is None, \
        "问候不应写普通规则的全局冷却桶：%s" % st
    # 45min 连续 coding → water 应准点开口（旧行为会被 60min 全局冷却挡到 ~60min）
    cal.advance(minutes=45)
    cue = at(cal, s, present_snap("coding", active_min=45.5))
    assert cue is not None and cue.rule_id == "water", \
        "startup 后 water 不应被全局冷却推迟：%s" % s.last_skip_reason
    assert "global_cooldown" not in s.last_skip_reason

    # 反向对照：若把 startup 时间写进「普通全局桶」（= 旧实现行为），同一时刻 water 会被挡
    cal2 = FakeCalendar(datetime(2026, 11, 28, 13, 0, 0))
    s2 = Scheduler(real_rules(["startup", "water"]), cfg_at(scratch("water-counterfactual")),
                   clock=cal2)
    at(cal2, s2, present_snap("coding", active_min=0.5))
    cal2.advance(seconds=31)
    s2.tick(present_snap("coding", active_min=1.0), now=cal2.now)
    s2._last_non_greeting_spoke_at = cal2.now        # 模拟旧实现：问候占全局桶
    s2.mark_result(s2.pending, "spoke", now=cal2.now)
    cal2.advance(minutes=45)
    assert at(cal2, s2, present_snap("coding", active_min=45.5)) is None
    assert "global_cooldown" in s2.last_skip_reason, s2.last_skip_reason


def test_non_greeting_still_respects_global_cooldown() -> None:
    """普通规则语义不变：开口后仍受 global_cooldown_min（coding/work ×2）约束。"""
    cal = FakeCalendar(T0)
    s = Scheduler([make_rule()], cfg_at(scratch("normal-cooldown")), clock=cal)
    cue = at(cal, s, present_snap("coding", active_min=10))
    assert cue is not None and cue.rule_id == "test_rule"
    s.mark_result(cue, "spoke", now=cal.now)
    assert s.status(now=cal.now)["last_non_greeting_min_ago"] is not None
    cal.advance(minutes=5)
    assert at(cal, s, present_snap("coding", active_min=15)) is None
    assert "global_cooldown" in s.last_skip_reason, s.last_skip_reason
    assert "×2" in s.last_skip_reason, "coding 仍应 ×2：%s" % s.last_skip_reason


def test_return_not_blocked_by_global_cooldown() -> None:
    """回座问候与 global_cooldown_min 解耦：普通规则刚说过，回来仍可问候。"""
    cal = FakeCalendar(T0)
    s = Scheduler([make_rule(), *return_only()], cfg_at(scratch("return-decoupled")),
                  clock=cal)
    normal_cue = at(cal, s, present_snap("coding", active_min=10))
    assert normal_cue is not None and normal_cue.rule_id == "test_rule"
    s.mark_result(normal_cue, "spoke", now=cal.now)          # 普通全局桶开始走（coding ×2=60min）
    cal.advance(minutes=5)
    at(cal, s, away_snap(1800.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(4200.0))
    cal.advance(minutes=1)                                   # t+46min：普通冷却还剩 ~14min
    cue = at(cal, s, present_snap("coding", active_min=10))
    assert cue is not None and cue.rule_id == "return", \
        "回座问候不应被普通全局冷却挡住：%s" % s.last_skip_reason
    s.mark_result(cue, "spoke", now=cal.now)


def test_greeting_cooldown_bucket_configurable() -> None:
    """``proactive.greeting_cooldown_min`` 是问候自己的冷却桶（默认 0=关闭）。"""
    tmp = scratch("greeting-bucket")
    cfg = cfg_at(tmp)
    cfg.set("proactive.greeting_cooldown_min", 60, save=False)
    cfg.set("proactive.return_greeting.window_min", 120, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg, clock=cal)
    at(cal, s, present_snap("gaming"))
    cal.advance(seconds=31)
    startup_cue = at(cal, s, present_snap("gaming"))
    assert startup_cue is not None and startup_cue.rule_id == "startup"
    s.mark_result(startup_cue, "spoke", now=cal.now)
    assert s.status(now=cal.now)["greeting_cooldown_min"] == 60.0
    # 46min 后回来：回座事件产生，但问候冷却桶 60min 未到 → 挡
    cal.advance(minutes=5)
    at(cal, s, away_snap(1800.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(4200.0))
    cal.advance(minutes=1)
    assert at(cal, s, present_snap("gaming")) is None
    assert "greeting_cooldown" in s.last_skip_reason, s.last_skip_reason
    # 再过 20min（>60min 且回座事件窗口 120min 内）→ 放行
    cal.advance(minutes=20)
    cue = at(cal, s, present_snap("gaming"))
    assert cue is not None and cue.rule_id == "return", s.last_skip_reason


def test_return_min_after_startup_no_double_greeting() -> None:
    """lead1 §4④：启动后 <5min 回来不与启动问候连发（返回时挂到 5min 之后再问候）。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-after-startup")), clock=cal)
    at(cal, s, away_snap(2400.0))                            # 启动时用户已离开 40min
    cal.advance(minutes=2)                                   # 启动 2min 后回来
    assert at(cal, s, present_snap("gaming")) is None
    assert "return_after_startup" in s.last_skip_reason, s.last_skip_reason
    assert s.status(now=cal.now)["return_greeting"]["pending"] is True
    cal.advance(minutes=4)                                   # 启动 6min 后：窗口内放行
    cue = at(cal, s, present_snap("gaming"))
    assert cue is not None and cue.rule_id == "return", s.last_skip_reason


def test_return_requires_no_conversation_during_absence() -> None:
    """lead1 §4④：离开期间有对话（交互不断）→ 不满足「连续无交互 ≥30min」→ 不问候。"""
    cal = FakeCalendar(T0)
    s = Scheduler(return_only(), cfg_at(scratch("return-chatting")), clock=cal)
    unknown = {"state": "unknown", "idle_s": 0.0, "active_min": 0.0, "late_night": False}
    at(cal, s, unknown, interaction_age_s=None)
    for age in (300.0, 900.0, 1500.0):                       # 每 ≤25min 就有一次交互
        cal.advance(minutes=10)
        assert at(cal, s, unknown, interaction_age_s=age) is None
    cal.advance(minutes=10)
    assert at(cal, s, unknown, interaction_age_s=5.0) is None   # 新交互，但只隔了 25min
    assert s.status(now=cal.now)["return_greeting"]["pending"] is False
    cal.advance(minutes=10)
    assert at(cal, s, unknown, interaction_age_s=605.0) is None
    assert "no_return_event" in s.last_skip_reason, s.last_skip_reason


def test_greeting_no_double_send_same_tick() -> None:
    """lead1 §4②：单调度器串行——一个 tick 只产出一个 cue，pending 未结算前不双发。"""
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg_at(scratch("no-double")), clock=cal)
    at(cal, s, present_snap())
    cal.advance(seconds=31)
    cue = at(cal, s, present_snap())
    assert cue is not None and cue.rule_id == "startup"
    # 同一时刻（生成尚未结束时）再 tick → 只会得到 pending，不会再出第二条 cue
    again = s.tick(present_snap(), now=cal.now)
    assert again is None and "pending" in s.last_skip_reason, s.last_skip_reason
    # 结算后同一时刻再 tick：启动问候已消费，也不会补发
    s.mark_result(cue, "spoke", now=cal.now)
    assert s.tick(present_snap(), now=cal.now) is None
    assert "startup_done" in s.last_skip_reason, s.last_skip_reason


def test_return_respects_daily_cap() -> None:
    """per_day_cap=1：启动问候已用完当天额度 → 回座问候被每日上限挡住（日上限不参与解耦）。"""
    tmp = scratch("return-cap")
    cfg = cfg_at(tmp)
    cfg.set("proactive.per_day_cap", 1, save=False)
    cfg.set("proactive.global_cooldown_min", 1, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg, clock=cal)
    at(cal, s, present_snap("gaming"))
    cal.advance(seconds=31)
    startup_cue = at(cal, s, present_snap("gaming"))
    assert startup_cue is not None
    s.mark_result(startup_cue, "spoke", now=cal.now)
    assert s.status(now=cal.now)["spoke_today"] == 1
    cal.advance(minutes=40)
    at(cal, s, away_snap(1800.0))
    cal.advance(minutes=40)
    at(cal, s, away_snap(4200.0))
    cal.advance(minutes=1)
    assert at(cal, s, present_snap("gaming")) is None
    assert "daily_cap" in s.last_skip_reason, s.last_skip_reason


def test_greeting_respects_suppress_after_interaction() -> None:
    """启动问候到点时用户刚交互（<3min）→ 被交互抑制挡住，窗口内也不硬说。"""
    tmp = scratch("startup-suppress")
    cfg = cfg_at(tmp)
    cfg.set("proactive.startup_greeting.delay_s", 0, save=False)
    cal = FakeCalendar(T0)
    s = Scheduler(real_rules(["startup"]), cfg, clock=cal)
    assert at(cal, s, present_snap(), interaction_age_s=60.0) is None
    assert "conversation_active" in s.last_skip_reason, s.last_skip_reason
    cal.advance(minutes=2, seconds=1)                          # 仍 <3min
    assert at(cal, s, present_snap(), interaction_age_s=121.0) is None
    assert "conversation_active" in s.last_skip_reason
    cal.advance(minutes=2)                                     # >3min：放行（窗口 10min 内）
    cue = at(cal, s, present_snap(), interaction_age_s=241.0)
    assert cue is not None and cue.rule_id == "startup", s.last_skip_reason


# --------------------------------------------------------------------------- #
# 5. 文案：generator + 按 kind 专用 fallback / NO_SPEAK
# --------------------------------------------------------------------------- #
def test_greeting_generator_fallback() -> None:
    """问候生成失败/无模型 → 按 kind 专用预置文案（不是通用的「记得喝水哦」）。"""
    tmp = scratch("gen-fallback")
    cfg = cfg_at(tmp)
    generic = list(cfg.get("proactive.fallback_lines", []))
    startup_lines = list(cfg.get("proactive.startup_greeting.fallback_lines", []))
    return_lines = list(cfg.get("proactive.return_greeting.fallback_lines", []))
    assert startup_lines and return_lines, "config 默认应带按 kind 的预置文案"

    gen = ProactiveGenerator(FakeLLM(raise_exc=RuntimeError("boom")), cfg,
                             character="mashiro", display_name="仓田真白")
    line = gen.generate(fake_greeting_cue("startup"), "当前：写代码")
    assert line.speak is True and line.source == "fallback"
    # P0-6：历史配置里的「（她……）」会被清洗后再进聊天/TTS
    from host.proactive.generator import _sanitize_fallback_text
    startup_expected = [_sanitize_fallback_text(text) for text in startup_lines]
    return_expected = [_sanitize_fallback_text(text) for text in return_lines]
    assert line.text in startup_expected, "启动问候失败应退「问候」文案：%r" % line.text
    assert "（" not in line.text and "）" not in line.text, line.text
    line2 = gen.generate(fake_greeting_cue("return"), "当前：写代码")
    assert line2.text in return_expected, line2.text
    assert "（" not in line2.text and "）" not in line2.text, line2.text

    # 没有配置/没有模型 → 内置 DEFAULT_FALLBACKS 的问候句
    gen2 = ProactiveGenerator(None)
    assert gen2.generate(fake_greeting_cue("startup"), "x").text == DEFAULT_FALLBACKS["startup"]
    assert gen2.generate(fake_greeting_cue("return"), "x").text == DEFAULT_FALLBACKS["return"]

    # 非问候规则保持原行为：仍走 proactive.fallback_lines（不能把 water 也换成问候文案）
    water_cue = SimpleNamespace(rule_id="water", kind="water", tone="轻声提醒喝水",
                                urgency="normal", reason="", snapshot={})
    generic_expected = [_sanitize_fallback_text(text) for text in generic]
    line3 = gen.generate(water_cue, "当前：写代码")
    assert line3.text in generic_expected, "非问候规则的兜底行为不应变化：%r" % line3.text
    assert "（" not in line3.text and "）" not in line3.text, line3.text


def test_greeting_generator_no_speak() -> None:
    """问候也可以被模型 NO_SPEAK：本次静默、不消耗全局冷却（走现有协议）。"""
    gen = ProactiveGenerator(FakeLLM("NO_SPEAK"), cfg_at(scratch("gen-ns")))
    line = gen.generate(fake_greeting_cue("return"), "当前：写代码")
    assert line.speak is False and line.source == "no_speak" and line.text == ""


def test_greeting_prompt_uses_tone_and_no_speak_option() -> None:
    """问候 prompt 仍走现有 generator：带规则 tone、给模型 NO_SPEAK 选项、预算 ≤1200 字。"""
    gen = ProactiveGenerator(FakeLLM("……你回来啦。"), cfg_at(scratch("gen-prompt")))
    messages, stats = gen.build_messages(fake_greeting_cue("return"), "当前：写代码")
    joined = "\n".join(m["content"] for m in messages)
    assert "欢迎回来式的轻问候" in joined, joined
    assert "NO_SPEAK" in messages[0]["content"]
    assert stats["chars"] <= 1200, stats
    line = gen.generate(fake_greeting_cue("return"), "当前：写代码")
    assert line.speak is True and line.source == "llm" and line.text == "……你回来啦。"


# --------------------------------------------------------------------------- #
# 6. host 接线（结构断言）+ status 观测字段
# --------------------------------------------------------------------------- #
def test_host_loop_passes_greeting_signals() -> None:
    """host 接线：tick 输入齐全 + TTS 未就绪只出文字一次 → 无需改 integrate.py。"""
    from host.integrate import Integration

    loop_src = inspect.getsource(Integration._proactive_loop)
    assert "self._proactive_snapshot()" in loop_src, "tick 输入应来自 senses 快照"
    assert "interaction_age_s" in loop_src, "tick 输入应带交互年龄（回座兜底口径）"
    assert "scheduler.tick(" in loop_src
    snap_src = inspect.getsource(Integration._proactive_snapshot)
    assert "idle_s" in snap_src and "state" in snap_src
    # lead1 §4⑤：TTS 未就绪 → 既有 `_voice_expected` false 分支只发一次气泡/文字
    # （`_emit_turn_fallback` 是 TTS 未就绪/未出声时的一次性文字兜底，不会补两次）。
    run_src = inspect.getsource(Integration._run_proactive)
    assert "_emit_turn_fallback" in run_src, "主动台词的 TTS 兜底应复用既有 helper"
    assert "_emit_turn_bubble" in run_src
    assert "_voice_expected" in run_src


def test_status_exposes_greeting_state() -> None:
    """status() 暴露两项问候的本地观测字段（日志/验收用；无隐私）。"""
    cal = FakeCalendar(T0)
    s = Scheduler(greeting_rules(), cfg_at(scratch("status")), clock=cal)
    at(cal, s, present_snap())
    st = s.status(now=cal.now)
    sg = st["startup_greeting"]
    rg = st["return_greeting"]
    assert sg["enabled"] is True and sg["fired"] is False and sg["cancelled"] is False
    assert sg["delay_s"] == 30.0
    assert rg["enabled"] is True and rg["pending"] is False
    assert rg["absence_min"] == 30.0
    assert rg["min_after_startup_min"] == 5.0
    assert rg["present"] is True and rg["absent"] is False
    assert rg["last_absence_min"] is None
    # 2026-11-28 冷却桶解耦（lead1 §4③）：status 暴露两个桶的独立观测
    assert st["greeting_cooldown_min"] == 0.0
    assert st["last_greeting_min_ago"] is None
    assert st["last_non_greeting_min_ago"] is None
    # 不含 exe/title 等隐私字段（status 只给本地观测）
    assert "exe" not in str(sg) and "title" not in str(rg)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: Optional[List[str]] = None) -> int:
    argv = list(argv or [])
    failed = 0
    total = 0
    print("主动问候单测（task-4：startup / return 规则 + 调度状态机 + 文案兜底 + 闸门）")
    print("=" * 92)
    for name, fn in sorted(globals().items()):
        if not (name.startswith("test_") and callable(fn)):
            continue
        total += 1
        try:
            fn()
            print("  PASS  %s" % name)
        except AssertionError as exc:
            failed += 1
            print("  FAIL  %s: %s" % (name, exc))
        except Exception as exc:                             # noqa: BLE001
            failed += 1
            print("  ERROR %s: %r" % (name, exc))
    print("-" * 92)
    if failed:
        print("greeting tests: FAIL %d/%d" % (failed, total))
        return 1
    print("greeting tests: PASS %d/%d" % (total, total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
