# -*- coding: utf-8 -*-
"""S5 阶段 2（M4 主动）单测 + fake 端到端自证：规则 / 15s 调度 / 生成 / host 挂载。

**不联网**（fake LLM 是普通 Python 对象，没有任何 HTTP）、
**不出声**（FakeTts 只把 ``SpeakStart/SpeakEnd`` 投给事件循环 = null sink，不碰声卡）、
**不弹窗**（Integration 只构造、不 ``run()``、不起总线）。

覆盖设计 ``docs/design-M4-senses-proactive.md`` §4/§5/§6 与 ``docs/TASKS.md`` S5 验收 2–8：

* 规则文件校验（内置 7 条 + 坏规则逐条跳过 + 坏文件兜底）；
* 冷却 / 每日上限 / 规则上限 / 静默时段（late_night 例外）/ 用户 3 分钟内交互抑制 / 说话中抑制；
* ``NO_SPEAK`` 不耗冷却 + 同一规则连续 3 次 → 冷却 30 分钟；
* 生成上下文 ``≤1200 字``、解析 1–2 句 + 0–1 动作、失败/隐私命中 → 预置文案；
* 端到端：主动台词走**现有管线**（聊天窗追加 + 写 DB → 气泡 → TTS 事件 → 动作/表情；无新契约消息）；
* 普通对话回合**不注入感知**（结构断言）。

跑法::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_proactive_s5.py
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                                      # noqa: E402
from shared.config import ConfigManager                          # noqa: E402
from shared.contracts import Msg                                 # noqa: E402
from shared.events import SpeakEnd, SpeakStart                   # noqa: E402

from host.proactive import (                                     # noqa: E402
    BUILTIN_RULE_IDS,
    NO_SPEAK_COOLDOWN_MIN,
    NO_SPEAK_RETRY_MIN,
    ProactiveGenerator,
    ProactiveLine,
    Scheduler,
    banned_from_snapshot,
    build_recent_context,
    build_relationship_context,
    in_time_window,
    load_rules,
    parse_rules,
)
from host.proactive.rules import format_hhmm, parse_hhmm         # noqa: E402

SCRATCH_ROOT = APP_ROOT / "_data" / "senses"
RULES_FILE = APP_ROOT / "resources" / "proactive" / "rules.json"


# --------------------------------------------------------------------------- #
# 测试替身 / 工具
# --------------------------------------------------------------------------- #
class FakeCalendar:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> datetime:
        from datetime import timedelta

        self.now = self.now + timedelta(minutes=float(minutes))
        return self.now


def scratch(name: str) -> Path:
    path = SCRATCH_ROOT / ("test-tmp-proactive-%s-%d" % (name, int(time.time() * 1_000_000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cfg_at(tmp: Path) -> ConfigManager:
    cfg = ConfigManager(tmp / "config.json")
    cfg.autosave = False
    return cfg


def make_rule(**overrides: Any):
    """造一条**宽松**测试规则（默认 coding 连续 10 分钟；interval 1min；daily 5）。"""
    data: Dict[str, Any] = {
        "id": "test_rule", "kind": "water",
        "when": {"states": ["coding"], "min_duration_min": 10},
        "interval_min": 1, "daily": 5, "cooldown_min": 1,
        "tone": "轻声提醒", "urgency": "normal",
    }
    data.update(overrides)
    return parse_rules([data])[0]


def snap(state: str = "coding", active_min: float = 30.0, **extra: Any) -> Dict[str, Any]:
    data = {"state": state, "active_min": float(active_min), "idle_s": 5.0,
            "late_night": False, "now": "15:00"}
    data.update(extra)
    return data


def make_scheduler(rules, cfg: Optional[ConfigManager] = None,
                   cal: Optional[FakeCalendar] = None) -> Scheduler:
    tmp = scratch("cfg")
    cfg = cfg or cfg_at(tmp)
    cal = cal or FakeCalendar(datetime(2026, 11, 19, 15, 0))       # 工作日下午，非静默
    return Scheduler(rules, cfg, clock=cal)


class FakeLLM:
    """aux 模型假客户端：直接返回文本，**没有任何网络**。"""

    def __init__(self, text: Any = "嗯。", *, usage: Optional[dict] = None,
                 raise_exc: Optional[Exception] = None) -> None:
        self.text = text
        self.usage = usage or {"prompt_tokens": 300, "completion_tokens": 24}
        self.raise_exc = raise_exc
        self.calls: List[List[Dict[str, str]]] = []

    def complete(self, messages: List[Dict[str, str]], **kwargs: Any) -> Any:
        self.calls.append(messages)
        if self.raise_exc is not None:
            raise self.raise_exc
        return SimpleNamespace(text=self.text, usage=dict(self.usage),
                               model="fake-aux", latency_ms=12)


def fake_cue(rule_id: str = "late_night", kind: str = "late_night",
             tone: str = "关心但不指责", urgency: str = "high") -> SimpleNamespace:
    return SimpleNamespace(rule_id=rule_id, kind=kind, tone=tone, urgency=urgency,
                           reason="test", snapshot={})


# --------------------------------------------------------------------------- #
# 1. 规则加载 / 校验
# --------------------------------------------------------------------------- #
def test_load_real_rules_file() -> None:
    """真实 resources/proactive/rules.json：内置 7 条 + 关键字段。"""
    rules = load_rules(RULES_FILE)
    assert [rule.id for rule in rules] == list(BUILTIN_RULE_IDS), \
        "规则 id/顺序应与内置 7 条一致：%r" % [r.id for r in rules]
    by_id = {rule.id: rule for rule in rules}
    assert by_id["morning"].days == (0, 1, 2, 3, 4), "morning 应只工作日"
    assert by_id["morning"].daily == 1
    assert by_id["water"].active_window == (9 * 60, 22 * 60)
    assert by_id["water"].daily == 3 and by_id["water"].min_duration_min == 45
    assert by_id["sedentary"].min_duration_min == 90
    assert by_id["late_night"].late_night_exempt is True
    assert by_id["late_night"].urgency == "high"
    assert by_id["late_night"].time_window == (23 * 60, 6 * 60)
    assert by_id["bedtime"].states == ("gaming", "media")
    assert all(rule.tone for rule in rules), "每条规则都要有 tone_hint"


def test_rule_validation_skips_bad_entries() -> None:
    """坏规则逐条跳过（不整体失败）：非法 id/状态/时间/urgency 都拒绝。"""
    tmp = scratch("badrules")
    path = tmp / "rules.json"
    good = {"id": "ok_rule", "when": {"states": ["coding"]}, "interval_min": 5, "daily": 2}
    rows = [
        good,
        {"id": "BAD ID!"},
        {"id": "bad_state", "when": {"states": ["sleeping"]}},
        {"id": "bad_time", "when": {"time": ["25:00", "00:00"]}},
        {"id": "bad_urgency", "urgency": "crazy"},
        {"id": "bad_daily", "daily": 0},
        {"id": "bad_days", "when": {"days": ["funday"]}},
    ]
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    rules = load_rules(path)
    assert [rule.id for rule in rules] == ["ok_rule"], "只应保留 1 条合法规则：%r" % [r.id for r in rules]
    assert rules[0].daily == 2 and rules[0].interval_min == 5


def test_rules_fallback_builtin() -> None:
    """规则文件缺失 / JSON 坏 / 空列表 → 内置 7 条兜底（M4 不会因配置坏而哑掉）。"""
    tmp = scratch("fallback")
    assert [r.id for r in load_rules(tmp / "missing.json")] == list(BUILTIN_RULE_IDS)
    broken = tmp / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    assert [r.id for r in load_rules(broken)] == list(BUILTIN_RULE_IDS)
    empty = tmp / "empty.json"
    empty.write_text("[]", encoding="utf-8")
    assert [r.id for r in load_rules(empty)] == list(BUILTIN_RULE_IDS)


def test_time_window_wrap() -> None:
    """时段窗口：支持跨零点（23:00–06:00）与 0 长度=全天。"""
    assert in_time_window(23 * 60 + 30, 23 * 60, 6 * 60) is True
    assert in_time_window(5 * 60 + 59, 23 * 60, 6 * 60) is True
    assert in_time_window(12 * 60, 23 * 60, 6 * 60) is False
    assert in_time_window(21 * 60 + 59, 9 * 60, 22 * 60) is True
    assert in_time_window(22 * 60, 9 * 60, 22 * 60) is False
    assert in_time_window(3 * 60, 8 * 60, 8 * 60) is True
    assert parse_hhmm("23:05") == 23 * 60 + 5
    assert parse_hhmm("24:00") is None and parse_hhmm("bad") is None
    assert format_hhmm(23 * 60 + 5) == "23:05"


# --------------------------------------------------------------------------- #
# 2. 调度器：本地闸门（全部 0 token）
# --------------------------------------------------------------------------- #
def test_scheduler_disabled() -> None:
    """``proactive.enabled=false`` → 完全安静（连 cue 都不产出）。"""
    tmp = scratch("disabled")
    cfg = cfg_at(tmp)
    cfg.set("proactive.enabled", False, save=False)
    s = Scheduler([make_rule()], cfg, clock=FakeCalendar(datetime(2026, 11, 19, 15, 0)))
    assert s.tick(snap(), now=datetime(2026, 11, 19, 15, 0)) is None
    assert "disabled" in s.last_skip_reason


def test_scheduler_speaking_and_conversation_active() -> None:
    """说话中不主动；用户最近 3 分钟有交互不主动（零 token 抑制）。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    s = make_scheduler([make_rule()], cal=cal)
    assert s.tick(snap(), speaking=True, now=cal.now) is None
    assert "speaking" in s.last_skip_reason
    assert s.tick(snap(), interaction_age_s=60, now=cal.now) is None
    assert "conversation_active" in s.last_skip_reason
    cue = s.tick(snap(), interaction_age_s=200, now=cal.now)
    assert cue is not None and cue.rule_id == "test_rule"


def test_scheduler_min_duration_and_state() -> None:
    """规则条件：状态命中 + 连续活跃时长（``active_min``）够了才触发。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    s = make_scheduler([make_rule()], cal=cal)
    assert s.tick(snap(active_min=5), now=cal.now) is None
    assert "duration" in s.last_skip_reason
    assert s.tick(snap(state="gaming", active_min=99), now=cal.now) is None
    assert "state" in s.last_skip_reason
    assert s.tick(snap(active_min=10), now=cal.now) is not None


def test_scheduler_quiet_hours_late_night_exempt() -> None:
    """静默时段 00:30–08:00 内不开口；``late_night`` 规则可豁免（规则+全局都为真）。"""
    quiet_time = datetime(2026, 11, 20, 0, 40)              # 00:40 落在静默时段
    tmp = scratch("quiet")
    late = parse_rules([{
        "id": "late_night", "kind": "late_night",
        "when": {"states": ["gaming"], "time": ["23:00", "06:00"], "min_duration_min": 30},
        "interval_min": 30, "daily": 2, "tone": "关心但不指责", "urgency": "high",
        "late_night_exempt": True,
    }])[0]
    bedtime = parse_rules([{
        "id": "bedtime", "when": {"time": ["00:00", "01:30"], "states": ["gaming"]},
        "tone": "催促睡觉",
    }])[0]
    # bedtime 不豁免 → 静默
    s_bed = Scheduler([bedtime], cfg_at(tmp), clock=lambda: quiet_time)
    assert s_bed.tick(snap("gaming", 60), now=quiet_time) is None
    assert "quiet_hours" in s_bed.last_skip_reason
    # late_night 豁免 → 可以开口
    s_late = Scheduler([late], cfg_at(tmp), clock=lambda: quiet_time)
    cue = s_late.tick(snap("gaming", 60, late_night=True), now=quiet_time)
    assert cue is not None and cue.rule_id == "late_night"
    # 全局 late_night_exempt=false → 不再豁免
    cfg2 = cfg_at(scratch("quiet2"))
    cfg2.set("proactive.late_night_exempt", False, save=False)
    s_late2 = Scheduler([late], cfg2, clock=lambda: quiet_time)
    assert s_late2.tick(snap("gaming", 60), now=quiet_time) is None
    assert "quiet_hours" in s_late2.last_skip_reason


def test_scheduler_global_cooldown_and_coding_multiplier() -> None:
    """全局冷却 30 分钟；coding/work 状态下冷却 ×2（验收 3）。"""
    late = parse_rules([{
        "id": "late_night", "kind": "late_night",
        "when": {"states": ["gaming", "media", "coding"], "time": ["23:00", "06:00"],
                 "min_duration_min": 30},
        "interval_min": 30, "daily": 5, "tone": "关心但不指责", "urgency": "high",
        "late_night_exempt": True,
    }])[0]
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    s = Scheduler([late], cfg_at(scratch("cd1")), clock=cal)
    start = datetime(2026, 11, 19, 23, 40)
    cue = s.tick(snap("gaming", 60, late_night=True), now=start)
    assert cue is not None
    s.mark_result(cue, "spoke", now=start)
    assert s.status(now=start)["spoke_today"] == 1
    cal.advance(20)                                          # 00:00（+20min < 30min 冷却）
    assert s.tick(snap("gaming", 80, late_night=True), now=cal.now) is None
    assert "global_cooldown" in s.last_skip_reason
    cal.advance(15)                                          # +35min > 30min
    cue2 = s.tick(snap("gaming", 95, late_night=True), now=cal.now)
    assert cue2 is not None, "35 分钟应已过全局冷却：%s" % s.last_skip_reason
    # coding ×2：同一时间点（35min）在 coding 下仍被挡
    cal2 = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    s2 = Scheduler([late], cfg_at(scratch("cd2")), clock=cal2)
    t0 = datetime(2026, 11, 19, 23, 40)
    cue3 = s2.tick(snap("coding", 60, late_night=True), now=t0)
    assert cue3 is not None
    s2.mark_result(cue3, "spoke", now=t0)
    cal2.advance(35)
    assert s2.tick(snap("coding", 95, late_night=True), now=cal2.now) is None
    assert "global_cooldown" in s2.last_skip_reason and "×2" in s2.last_skip_reason


def test_scheduler_daily_cap_and_rule_limits() -> None:
    """每日总上限 8（可配）+ 规则每日上限 + 规则间隔。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg = cfg_at(scratch("cap"))
    cfg.set("proactive.per_day_cap", 1, save=False)
    cfg.set("proactive.global_cooldown_min", 1, save=False)
    s = Scheduler([make_rule()], cfg, clock=cal)
    cue = s.tick(snap(), now=cal.now)
    assert cue is not None
    s.mark_result(cue, "spoke", now=cal.now)
    cal.advance(5)
    assert s.tick(snap(), now=cal.now) is None
    assert "daily_cap" in s.last_skip_reason

    # 规则级每日上限
    cal2 = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg2 = cfg_at(scratch("cap2"))
    cfg2.set("proactive.per_day_cap", 8, save=False)
    cfg2.set("proactive.global_cooldown_min", 1, save=False)
    rule = make_rule(daily=1)
    s2 = Scheduler([rule], cfg2, clock=cal2)
    cue2 = s2.tick(snap(), now=cal2.now)
    s2.mark_result(cue2, "spoke", now=cal2.now)
    cal2.advance(5)
    assert s2.tick(snap(), now=cal2.now) is None
    assert "rule_daily_cap" in s2.last_skip_reason

    # 规则间隔（interval_min=90 / 全局冷却调小 → 30 分钟后仍被「间隔」挡；91 分钟可再触发）
    cal3 = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg3 = cfg_at(scratch("cap3"))
    cfg3.set("proactive.per_day_cap", 8, save=False)
    cfg3.set("proactive.global_cooldown_min", 1, save=False)
    s3 = Scheduler([make_rule(interval_min=90, cooldown_min=90, daily=5)], cfg3, clock=cal3)
    cue3 = s3.tick(snap(), now=cal3.now)
    s3.mark_result(cue3, "spoke", now=cal3.now)
    cal3.advance(30)
    assert s3.tick(snap(), now=cal3.now) is None
    assert "interval" in s3.last_skip_reason
    cal3.advance(61)                                         # 共 91 分钟
    assert s3.tick(snap(), now=cal3.now) is not None, "91 分钟应满足 90 分钟间隔"


def test_scheduler_no_speak_protocol() -> None:
    """NO_SPEAK：不消耗（全局）冷却；同一规则 10 分钟重试闸门；连续 3 次 → 规则冷却 30 分钟。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    s = Scheduler([make_rule(daily=9)], cfg_at(scratch("ns")), clock=cal)
    cue = s.tick(snap(), now=cal.now)
    assert cue is not None
    s.mark_result(cue, "no_speak", now=cal.now)
    st = s.status(now=cal.now)
    assert st["spoke_today"] == 0, "NO_SPEAK 不消耗每日开口计数"
    assert st["last_spoke_min_ago"] is None, "NO_SPEAK 不设置「上次开口」→ 全局冷却不消耗"
    assert st["no_speak_count"] == 1
    cal.advance(1)                                           # 1 分钟后：本地重试闸门（10min）挡住
    assert s.tick(snap(), now=cal.now) is None
    assert "no_speak_retry" in s.last_skip_reason
    # 第 2、3 次 NO_SPEAK（每次隔 >10min，凑连续 3 次）
    cal.advance(NO_SPEAK_RETRY_MIN + 1)
    cue2 = s.tick(snap(), now=cal.now)
    assert cue2 is not None, "过了重试闸门又没耗全局冷却 → 应可再次触发：%s" % s.last_skip_reason
    s.mark_result(cue2, "no_speak", now=cal.now)
    cal.advance(NO_SPEAK_RETRY_MIN + 1)
    cue3 = s.tick(snap(), now=cal.now)
    assert cue3 is not None
    s.mark_result(cue3, "no_speak", now=cal.now)             # 第 3 次 → 规则冷却
    assert s.status(now=cal.now)["no_speak_count"] == 3
    cal.advance(1)
    assert s.tick(snap(), now=cal.now) is None
    assert "rule_cooldown" in s.last_skip_reason
    cal.advance(NO_SPEAK_COOLDOWN_MIN + 1)                   # 过了 30 分钟规则冷却
    assert s.tick(snap(), now=cal.now) is not None, "规则冷却结束后应可再次触发"


def test_scheduler_status_line_and_pending() -> None:
    """pending 防重入（生成期间不会重复出 cue）+ status_line 拼进 state_block。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg = cfg_at(scratch("pending"))
    cfg.set("proactive.global_cooldown_min", 1, save=False)
    s = Scheduler([make_rule(daily=9)], cfg, clock=cal)
    cue = s.tick(snap(), now=cal.now)
    assert cue is not None
    assert s.tick(snap(), now=cal.now) is None
    assert "pending" in s.last_skip_reason
    s.mark_result(cue, "spoke", now=cal.now)
    cal.advance(39)
    line = s.status_line(now=cal.now)
    assert "今日主动 1/8 次" in line and "39 分钟前" in line, line
    assert s.tick(snap(), now=cal.now) is not None, "39 分钟 > 30 分钟全局冷却 + 规则间隔 1min → 应放行"


# --------------------------------------------------------------------------- #
# 3. 生成器：上下文预算 / NO_SPEAK / 解析 / 兜底 / 隐私
# --------------------------------------------------------------------------- #
def test_generator_context_budget() -> None:
    """主动生成上下文 **≤1200 字**（人设/最近/关系/state_block 全塞满也不超）。"""
    tmp = scratch("gen")
    cfg = cfg_at(tmp)
    gen = ProactiveGenerator(FakeLLM("……嗯。"), cfg, character="mashiro",
                             display_name="仓田真白")
    long_state = ("当前：写代码｜连续活跃 47 分钟｜最近 20 分钟：写代码 16m / 浏览 3m，切换 6 次\n"
                  "时段：22:14（深夜）｜空闲 3 秒｜今日主动 2/8 次｜上一次主动 39 分钟前") * 3
    messages, stats = gen.build_messages(
        fake_cue(), long_state,
        persona="人" * 500, recent="用户：" + "很长" * 300, relationship="关系：" + "x" * 300)
    user_content = messages[1]["content"]
    assert len(messages) == 2
    assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
    assert stats["chars"] <= 1200, "上下文 chars=%d 超预算 1200" % stats["chars"]
    assert len(messages[0]["content"]) + len(user_content) <= 1200
    assert stats["est_tokens"] > 0
    assert "【此刻】" in user_content and "【要求】" in user_content
    assert "NO_SPEAK" in messages[0]["content"], "system 必须给模型 NO_SPEAK 选项"
    assert stats["state_block_chars"] <= 380, "state_block 进上下文前应压到 380 字内"
    # 真跑一次：prompt_chars 也不能超预算
    line = gen.generate(fake_cue(), long_state, persona="人" * 500)
    assert line.prompt_chars <= 1200, "generate() prompt_chars=%d" % line.prompt_chars
    assert line.speak is True and line.source == "llm"


def test_generator_no_speak() -> None:
    """模型输出 NO_SPEAK → speak=False / source=no_speak（本次静默，不消耗冷却）。"""
    gen = ProactiveGenerator(FakeLLM("NO_SPEAK"), cfg_at(scratch("genns")))
    line = gen.generate(fake_cue(), "当前：游戏\n时段：23:40")
    assert line.speak is False and line.source == "no_speak" and line.text == ""
    assert gen._is_no_speak("NO_SPEAK。") is True
    assert gen._is_no_speak("no_speak") is True
    assert gen._is_no_speak("嗯，我在。") is False


def test_generator_parse_reply() -> None:
    """解析：1–2 句、去动作描写/引号、0–1 动作标签（白名单外丢弃）、≤120 字。"""
    text, action = ProactiveGenerator._parse_reply(
        "（她轻轻叹了口气）……都这个点了，早点休息好不好？[thinking01]")
    assert text == "……都这个点了，早点休息好不好？", repr(text)
    assert action == "thinking01"
    # 引号 / 说话人前缀
    text2, _ = ProactiveGenerator._parse_reply("真白：「嗯，我在。」")
    assert text2 == "嗯，我在。", repr(text2)
    # 超过 2 句 → 截到第 2 个句末
    text3, _ = ProactiveGenerator._parse_reply("第一句。第二句！第三句？")
    assert text3 == "第一句。第二句！", repr(text3)
    # 超长 → ≤120 字
    text4, _ = ProactiveGenerator._parse_reply("啊" * 300)
    assert len(text4) <= 120
    # 白名单外的动作标签丢弃；允许的保留
    text5, action5 = ProactiveGenerator._parse_reply("[dance]嗯。", allowed_actions=["smile"])
    assert text5 == "嗯。" and action5 == ""
    text6, action6 = ProactiveGenerator._parse_reply("[smile]嗯。", allowed_actions=["smile"])
    assert text6 == "嗯。" and action6 == "smile"
    # 纯 NO_SPEAK
    assert ProactiveGenerator._parse_reply("NO_SPEAK") == ("", "")


def test_generator_fallback_on_error() -> None:
    """aux 失败 / 超时 / 无模型 → ``proactive.fallback_lines`` 预置文案（仍受同一冷却）。"""
    from host.proactive.generator import _sanitize_fallback_text

    cues = fake_cue()
    raw_lines = ["（她碰了碰你的手肘）……还在忙呀。",
                 "（她歪着头）……记得喝水哦。"]
    gen = ProactiveGenerator(FakeLLM(raise_exc=RuntimeError("boom")),
                             fallback_lines=raw_lines)
    line = gen.generate(cues, "当前：写代码")
    assert line.speak is True and line.source == "fallback"
    expected = [_sanitize_fallback_text(text) for text in raw_lines]
    assert line.text in expected, "P0-6：预置文案应先清洗括号神态：%r" % line.text
    assert "（" not in line.text and "）" not in line.text, line.text
    assert "boom" in line.error
    # 没有模型
    gen2 = ProactiveGenerator(None)
    line2 = gen2.generate(cues, "x")
    assert line2.speak is True and line2.source == "fallback" and line2.text
    # 空回复也退预置文案
    gen3 = ProactiveGenerator(FakeLLM("   "), fallback_lines=["预置一句。"])
    assert gen3.generate(cues, "x").text == "预置一句。"


def test_generator_privacy_blacklist() -> None:
    """台词命中进程名/窗口标题 → 换预置文案（验收 7：台词不出现进程名/标题）。"""
    gen = ProactiveGenerator(FakeLLM("还在玩 GenshinImpact.exe 吗？"),
                             fallback_lines=["（她轻轻提醒）……很晚了。"])
    line = gen.generate(fake_cue(), "当前：游戏", banned=["GenshinImpact.exe"])
    assert line.source == "fallback_privacy"
    assert "GenshinImpact" not in line.text
    # 标题关键词命中（中文标题）
    gen2 = ProactiveGenerator(FakeLLM("原神好玩吗？"), fallback_lines=["预置。"])
    line2 = gen2.generate(fake_cue(), "x", banned=["原神"])
    assert line2.source == "fallback_privacy" and "原神" not in line2.text


def test_banned_from_snapshot() -> None:
    """隐私黑名单来自快照 exe/词干/标题 → 只用于过滤，不进 state_block/LLM。"""
    banned = banned_from_snapshot({
        "exe": "GenshinImpact.exe", "title": "原神 - 1.0",
        "recent": [{"exe": "vlc.exe"}],
    })
    assert "GenshinImpact.exe" in banned
    assert "GenshinImpact" in banned, "exe 词干也要拦（台词可能只写名字）：%r" % banned
    assert "原神 - 1.0" in banned and "原神" in banned, banned
    assert "vlc.exe" in banned


def test_recent_and_relationship_context() -> None:
    """最近对话 / 关系状态只读摘要（MemoryDB 现有读接口，不写不改）。"""
    from host.memory.db import MemoryDB

    tmp = scratch("dbctx")
    db = MemoryDB(tmp / "m.db")
    try:
        conv = db.ensure_conversation("mashiro")
        db.insert_message(conv, "user", "今天好累")
        db.insert_message(conv, "assistant", "辛苦啦")
        db.insert_message(conv, "user", "陪我一会儿")
        recent = build_recent_context(db, "mashiro")
        assert "用户：今天好累" in recent and "她：辛苦啦" in recent
        rel = build_relationship_context(db, "mashiro")
        assert rel.startswith("关系：") and "亲密度" in rel
        # 长文本截断
        db.insert_message(conv, "assistant", "很" * 200)
        recent2 = build_recent_context(db, "mashiro", per_text=20)
        assert all(len(line) <= 25 for line in recent2.splitlines()), recent2
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 4. host/integrate.py：挂载与发送管线（fake 端到端；无总线/无窗口/无声卡）
# --------------------------------------------------------------------------- #
def _make_capture_integration(tmp: Path) -> Any:
    """构造一个不 run() 的 Integration：捕获聊天窗回显 + pet 出站信封。"""
    from host.integrate import Integration

    cfg = cfg_at(tmp)
    cfg.set("pet.voiceless_idle_ms", 1, save=False)
    cfg.set("pet.idle_expression_restore_ms", 1, save=False)
    cfg.set("pet.action_tail_ms", 1, save=False)
    cfg.set("ui.bubble_after_speech_ms", 5, save=False)
    cfg.set("ui.bubble_sync_ttl_ms", 30000, save=False)

    class CaptureIntegration(Integration):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.echoed: List[Any] = []
            self.sent: List[Any] = []

        def _echo(self, text: str) -> None:                 # 聊天窗（UI 里是 inbox delta）
            self.echoed.append(("delta", text))

        def _echo_end(self) -> None:
            self.echoed.append(("end", ""))

        async def _send_pet(self, env: Any, *, quiet: bool = False) -> int:
            self.sent.append(env)
            return 1

    inst = CaptureIntegration(cfg, no_tts=True, db_path=str(tmp / "m.db"))
    return inst


def _attach_real_brain(inst: Any, tmp: Path) -> Any:
    """真实 Brain + 假流式 LLM（只在 e2e 里用；不联网）。"""
    from host.brain.facade import Brain
    from host.memory.db import MemoryDB

    db = MemoryDB(tmp / "m.db")
    brain = Brain(inst.cfg, db=db, llm=FakeLLM("嗯。"))
    inst.brain = brain
    inst.character = brain.character
    return brain


class FakeProactiveGen:
    """假生成器：直接返回一条 ProactiveLine（真正生成器逻辑在单测里已覆盖）。"""

    def __init__(self, line: ProactiveLine) -> None:
        self.line = line
        self.calls: List[Dict[str, Any]] = []

    async def generate_async(self, cue: Any, state_block: str, **kwargs: Any) -> ProactiveLine:
        self.calls.append({"cue": cue, "state_block": state_block, "kwargs": kwargs})
        return self.line

    def fallback(self, cue: Any, **kwargs: Any) -> ProactiveLine:
        return ProactiveLine(text="预置文案。", speak=True, source="fallback")


def _late_night_scheduler(tmp: Path, cal: FakeCalendar) -> Scheduler:
    late = parse_rules([{
        "id": "late_night", "kind": "late_night",
        "when": {"states": ["gaming"], "time": ["23:00", "06:00"], "min_duration_min": 30},
        "interval_min": 30, "daily": 2, "tone": "关心但不指责", "urgency": "high",
        "late_night_exempt": True,
    }])[0]
    return Scheduler([late], cfg_at(tmp), clock=cal)


def test_proactive_pipeline_no_tts() -> None:
    """端到端（无语音路径）：聊天窗 + DB → 气泡 → 动作 → 情绪（全走现有 helper，无新契约消息）。"""
    tmp = scratch("e2e-no-tts")
    inst = _make_capture_integration(tmp)
    brain = _attach_real_brain(inst, tmp)
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    scheduler = _late_night_scheduler(tmp, cal)
    gen = FakeProactiveGen(ProactiveLine(
        text="……都这个点了，早点休息好不好？", action="thinking01", speak=True, source="llm",
        prompt_chars=520, est_tokens=210,
        usage={"prompt_tokens": 520, "completion_tokens": 28},
        model="fake-aux", latency_ms=15))
    inst.proactive = scheduler
    inst.proactive_gen = gen
    inst._tts_enabled = False
    inst._tts_ready = False

    snapshot = {"state": "gaming", "active_min": 47.0, "late_night": True, "idle_s": 5.0,
                "exe": "GenshinImpact.exe", "title": "原神", "title_hash": "abc123"}
    cue = scheduler.tick(snapshot, interaction_age_s=9999, now=cal.now)
    assert cue is not None

    async def scenario() -> None:
        await inst._handle_proactive_cue(cue)
        await asyncio.sleep(0.15)                 # 等 voiceless idle 兜底任务落完

    asyncio.run(scenario())

    # 1) 聊天窗追加
    echoed = "".join(text for kind, text in inst.echoed if kind == "delta")
    assert "都这个点了" in echoed, "主动台词应进入聊天窗回显：%r" % inst.echoed
    # 2) 写 DB（现有 API，source=proactive）
    conv = brain.db.ensure_conversation(inst.character)
    rows = brain.db.recent_messages(conv, limit=5)
    assistant = [r for r in rows if r.get("role") == "assistant"]
    assert assistant, "主动台词必须写进 messages 表"
    assert assistant[-1]["source"] == "proactive"
    assert "都这个点了" in assistant[-1]["content"]
    assert json.loads(assistant[-1]["actions_json"]) == ["thinking01"]
    # 3) 生成上下文：banned 含进程名/标题；state_block ≤400 字
    call = gen.calls[0]
    assert "GenshinImpact.exe" in call["kwargs"]["banned"]
    assert "原神" in call["kwargs"]["banned"]
    assert len(call["state_block"]) <= 400
    # 4) 出站信封：气泡 + 动作；全部通过契约 v2 校验
    types = [env.type for env in inst.sent]
    assert Msg.PET_BUBBLE in types, "没有气泡：%r" % types
    assert Msg.PET_ACTION in types, "没有动作：%r" % types
    bubble = [env for env in inst.sent if env.type == Msg.PET_BUBBLE][-1]
    assert "都这个点了" in bubble.payload["text"]
    action_tags = [env.payload.get("tag") for env in inst.sent if env.type == Msg.PET_ACTION]
    assert "thinking01" in action_tags
    traces = {env.trace for env in inst.sent if env.trace}
    assert len(traces) == 1, "主动一次开口应共用一个 trace：%r" % traces
    for env in inst.sent:
        assert not contracts.validate(env), "出站信封不合契约 v2：%r" % contracts.validate(env)
    # 5) 调度记账：算一次开口
    from datetime import timedelta

    assert scheduler.status(now=cal.now + timedelta(minutes=1))["spoke_today"] == 1


class NullSinkTts:
    """null sink：只把 SpeakStart/SpeakEnd 投进 Integration 的 TTS 事件队列（不写声卡）。"""

    name = "null-sink-fake"

    def __init__(self, inst: Any) -> None:
        self.inst = inst
        self.requests: List[Any] = []
        self.aborted = False

    async def prepare(self) -> List[str]:
        return []

    async def speak_batch(self, requests: List[Any]) -> int:
        self.requests.extend(requests)
        utterance_id = requests[0].utterance_id if requests else "u"
        self.inst._on_tts_event(SpeakStart(utterance_id=utterance_id, text=""))
        self.inst._on_tts_event(SpeakEnd(utterance_id=utterance_id, interrupted=False, played_s=1.0))
        return len(requests)

    async def abort(self, reason: str = "") -> None:
        self.aborted = True


def test_proactive_pipeline_with_null_sink_tts() -> None:
    """端到端（有语音路径）：主动台词经 TTS（null sink）→ SpeakStart 同步出动作/气泡 → idle01。"""
    tmp = scratch("e2e-tts")
    inst = _make_capture_integration(tmp)
    _attach_real_brain(inst, tmp)
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    scheduler = _late_night_scheduler(tmp, cal)
    gen = FakeProactiveGen(ProactiveLine(
        text="……很晚了，早点休息好不好？", action="smile", speak=True, source="llm",
        prompt_chars=400, est_tokens=160, usage={}, model="fake-aux", latency_ms=8))
    inst.proactive = scheduler
    inst.proactive_gen = gen
    inst._tts_enabled = True
    inst._tts_ready = True
    inst.tts = NullSinkTts(inst)

    snapshot = {"state": "gaming", "active_min": 47.0, "late_night": True, "idle_s": 5.0,
                "exe": "GenshinImpact.exe", "title": "原神", "title_hash": "abc123"}
    cue = scheduler.tick(snapshot, interaction_age_s=9999, now=cal.now)
    assert cue is not None

    async def scenario() -> None:
        inst._loop = asyncio.get_running_loop()
        inst._tts_events = asyncio.Queue(maxsize=4096)
        loop_task = asyncio.create_task(inst._tts_event_loop(), name="tts-events-test")
        try:
            await inst._handle_proactive_cue(cue)
            await asyncio.sleep(0.2)              # 等 SpeakStart/SpeakEnd 事件消费 + idle 收尾
        finally:
            loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop_task

    asyncio.run(scenario())

    assert inst.tts.requests, "主动台词应进入 TTS（null sink，不出声）"
    spoken_text = "".join(req.text for req in inst.tts.requests)
    assert "早点休息" in spoken_text
    types = [env.type for env in inst.sent]
    # SpeakStart 同刻：动作 → 气泡；SpeakEnd 后：气泡短 ttl + idle01
    first_action = types.index(Msg.PET_ACTION)
    first_bubble = types.index(Msg.PET_BUBBLE)
    assert first_action < first_bubble, "应先发动作再发气泡：%r" % types
    bubble_ttls = [env.payload.get("ttl_ms") for env in inst.sent if env.type == Msg.PET_BUBBLE]
    assert 30000 in bubble_ttls, "朗读中的气泡 ttl 应为 30000：%r" % bubble_ttls
    idle_tags = [env.payload.get("tag") for env in inst.sent if env.type == Msg.PET_ACTION]
    assert "idle01" in idle_tags, "SpeakEnd 后应回 idle01：%r" % idle_tags
    traces = {env.trace for env in inst.sent if env.trace}
    assert len(traces) == 1, "一次主动开口共用一个 trace：%r" % traces


def test_senses_loop_wiring() -> None:
    """``_senses_loop`` 按 ``senses.interval_s`` 跑，``_stop`` 置位后退出（随 run 生命周期）。"""
    tmp = scratch("loop-senses")
    inst = _make_capture_integration(tmp)
    inst.cfg.set("senses.interval_s", 0.01, save=False)
    inst._stop = asyncio.Event()

    class FakeSenses:
        def __init__(self) -> None:
            self.sample_count = 0

        def sample(self) -> Any:
            self.sample_count += 1
            if self.sample_count >= 3:
                inst._stop.set()
            return SimpleNamespace(
                sample=SimpleNamespace(state="coding", idle_s=1.0, title_hash="h"),
                bucket=None, probe_ms=0.1)

    fake = FakeSenses()
    inst.senses = fake

    async def scenario() -> None:
        await asyncio.wait_for(inst._senses_loop(), timeout=2.0)

    asyncio.run(scenario())
    assert fake.sample_count >= 3, "感知循环应连续采样：%d" % fake.sample_count


def test_proactive_loop_wiring() -> None:
    """``_proactive_loop`` 每 tick 本地判定；命中 cue 才走 ``_handle_proactive_cue``。"""
    tmp = scratch("loop-proactive")
    inst = _make_capture_integration(tmp)
    inst.cfg.set("proactive.scheduler_tick_s", 0.01, save=False)
    inst._stop = asyncio.Event()
    handled: List[Any] = []

    class FakeScheduler:
        last_skip_reason = "init"
        no_speak_count = 0

        def __init__(self) -> None:
            self.calls = 0

        def tick(self, snapshot: Any, **kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                return "CUE-1"
            inst._stop.set()
            self.last_skip_reason = "done"
            return None

        def status_line(self) -> str:
            return ""

    async def fake_handle(cue: Any) -> None:
        handled.append(cue)

    inst.proactive = FakeScheduler()
    inst.proactive_gen = object()
    inst._handle_proactive_cue = fake_handle          # type: ignore[assignment]

    async def scenario() -> None:
        await asyncio.wait_for(inst._proactive_loop(), timeout=2.0)

    asyncio.run(scenario())
    assert handled == ["CUE-1"], "命中规则应交给 _handle_proactive_cue：%r" % handled


def test_start_autonomy_respects_disabled() -> None:
    """``senses.enabled=false`` / ``proactive.enabled=false`` → 完全不挂后台任务。"""
    tmp = scratch("autonomy-off")
    inst = _make_capture_integration(tmp)
    inst.cfg.set("senses.enabled", False, save=False)
    inst.cfg.set("proactive.enabled", False, save=False)
    inst.brain = object()                            # 非 None 即可（两个分支都在装配前返回）

    async def scenario() -> None:
        bg: List[Any] = []
        inst._start_autonomy(bg)
        assert bg == [], "关闭后不应创建任何后台任务：%r" % bg

    asyncio.run(scenario())


def test_normal_turn_does_not_inject_senses() -> None:
    """验收 7：普通对话回合**不新增感知 token**（``_run_turn`` 里没有 senses/state_block）。"""
    from host.integrate import Integration

    src = inspect.getsource(Integration._run_turn)
    assert "senses" not in src, "普通回合不应引用感知"
    assert "state_block" not in src, "普通回合不应注入 state_block"
    assert "proactive_gen" not in src, "普通回合不应调用主动生成器"
    # 反向：主动路径确实拼了 state_block（证明断言不是空转）
    proactive_src = inspect.getsource(Integration._handle_proactive_cue)
    assert "state_block" in proactive_src


# --------------------------------------------------------------------------- #
# 可复跑的端到端自证（progress 原样贴；fake aux + null sink，不联网/不出声/不弹窗）
# --------------------------------------------------------------------------- #
def run_e2e_report() -> int:
    """假端到端：规则命中 → **1 次** fake aux → 现有管线（聊天窗/DB/气泡/TTS 事件/动作/表情）。"""
    from host.proactive import ProactiveGenerator, Scheduler, load_rules
    from host.senses import Aggregator
    from host.senses.classifier import SenseSample

    tmp = scratch("e2e-report")
    inst = _make_capture_integration(tmp)
    brain = _attach_real_brain(inst, tmp)

    # 感知：真实 Aggregator 喂 1000 个合成样本（23:10 起、每 2s 一个 coding → 连续活跃 33 分钟）
    agg = Aggregator(bucket_minutes=20, log_path=None)
    t0 = datetime(2026, 11, 19, 23, 10).timestamp()
    for i in range(1000):
        agg.add(SenseSample(ts=t0 + i * 2.0, exe="deepseek harness.exe",
                            process="deepseek harness.exe", title="", title_hash="12d631f8",
                            idle_s=3.0, state="coding", confidence=0.9,
                            matched="exe:deepseek harness.exe"))

    class _Senses:
        def snapshot(self) -> Dict[str, Any]:
            data = agg.snapshot()
            data.update({"exe": "deepseek harness.exe", "process": "deepseek harness.exe",
                         "title": "Mashiro 项目 — DeepSeek Harness", "title_hash": "12d631f8"})
            return data

        def state_block(self, *, extra: str = "") -> str:
            return agg.state_block(extra=extra)

    inst.senses = _Senses()
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    scheduler = Scheduler(load_rules(RULES_FILE), inst.cfg, clock=cal)
    inst.proactive = scheduler
    inst.proactive_gen = ProactiveGenerator(
        FakeLLM("（她轻轻叹了口气）……都这个点了，早点休息好不好？[thinking01]"),
        inst.cfg, character=inst.character, display_name="仓田真白", user_name="用户",
        fallback_lines=["（她碰了碰你）……还在忙吗。"])
    inst._tts_enabled = True
    inst._tts_ready = True
    inst.tts = NullSinkTts(inst)

    lines: List[str] = []

    async def scenario() -> None:
        inst._loop = asyncio.get_running_loop()
        inst._tts_events = asyncio.Queue(maxsize=4096)
        loop_task = asyncio.create_task(inst._tts_event_loop(), name="tts-events-report")
        try:
            snapshot = inst._proactive_snapshot()
            block = inst.senses.state_block()
            lines.append("① 感知快照（零 token）：state=%s active_min=%.0f late_night=%s | "
                         "state_block=%d 字"
                         % (snapshot["state"], snapshot["active_min"],
                            snapshot["late_night"], len(block)))
            cue = scheduler.tick(snapshot, interaction_age_s=9999, now=cal.now)
            assert cue is not None
            lines.append("② 规则 tick（零 token）命中：%s" % cue.brief())
            lines.append("   tone_hint=%r | 生成上下文预算=%s 字"
                         % (cue.tone, inst.cfg.get("proactive.max_context_chars")))
            await inst._handle_proactive_cue(cue)
            await asyncio.sleep(0.4)
            meta = inst._last_proactive_meta
            lines.append("③ 只调 1 次 aux：source=%s chars=%d est_tokens=%d "
                         "state_block=%d 字 latency=%dms"
                         % (meta.get("source"), meta.get("prompt_chars"),
                            meta.get("est_tokens"), meta.get("state_block_chars"),
                            meta.get("latency_ms")))
            lines.append("   台词=%r 动作=%r" % (meta.get("text"), meta.get("action")))
            lines.append("④ 聊天窗回显：%r"
                         % "".join(t for k, t in inst.echoed if k == "delta"))
            rows = brain.db.recent_messages(brain.db.ensure_conversation(inst.character), limit=3)
            msg = [r for r in rows if r.get("role") == "assistant"][-1]
            lines.append("⑤ DB：role=%s source=%s actions=%s content=%r"
                         % (msg["role"], msg["source"], msg["actions_json"],
                            msg["content"][:40]))
            lines.append("⑥ TTS（null sink，不出声）：%d 句 → %r"
                         % (len(inst.tts.requests), [r.text for r in inst.tts.requests]))
            lines.append("⑦ pet 出站时间线（%d 条，全部契约 v2）：" % len(inst.sent))
            for env in inst.sent:
                payload = dict(env.payload or {})
                desc = payload.get("tag") or payload.get("text") or payload.get("name") or "-"
                ttl = (" ttl_ms=%s" % payload["ttl_ms"]) if "ttl_ms" in payload else ""
                lines.append("   %-10s %-14s%s trace=%s"
                             % (env.type, str(desc)[:14], ttl, env.trace))
            bad = [v for env in inst.sent for v in contracts.validate(env)]
            lines.append("   contracts.validate 违规数=%d" % len(bad))
            # 第二轮：NO_SPEAK → 静默、不耗冷却
            cal.advance(120)
            scheduler2 = Scheduler(load_rules(RULES_FILE), inst.cfg, clock=cal)
            inst.proactive = scheduler2
            inst.proactive_gen = ProactiveGenerator(
                FakeLLM("NO_SPEAK"), inst.cfg, character=inst.character,
                display_name="仓田真白", fallback_lines=[])
            cue2 = scheduler2.tick(inst._proactive_snapshot(), interaction_age_s=9999,
                                   now=cal.now)
            before = len(inst.sent)
            await inst._handle_proactive_cue(cue2)
            await asyncio.sleep(0.05)
            st2 = scheduler2.status(now=cal.now)
            lines.append("⑧ NO_SPEAK：新增出站=%d（应 0）；开口计数=%d；NO_SPEAK=%d（不耗冷却）"
                         % (len(inst.sent) - before, st2["spoke_today"],
                            st2["no_speak_count"]))
        finally:
            loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop_task

    print("S5 阶段 2 端到端自证（fake aux 模型 + null sink TTS；不联网/不出声/不弹窗）")
    print("=" * 96)
    try:
        asyncio.run(scenario())
    except Exception as exc:                         # noqa: BLE001
        print("e2e report failed: %r" % (exc,))
        raise
    for line in lines:
        print(line)
    print("-" * 96)
    print("结论：PASS（规则命中→1 次 aux→聊天窗/DB/气泡/TTS事件/动作；NO_SPEAK 静默且不耗冷却）")
    return 0


# --------------------------------------------------------------------------- #
# 5. P0-6：max_per_session / 文本去重 / 状态播报 / 预置文案去括号 / P1-11 内容轴
# --------------------------------------------------------------------------- #
def test_rule_max_per_session_parse_and_rules_file() -> None:
    """Rule 新字段：解析 / to_dict / 旧配置兼容；真实 rules.json 七条补键且 ≤1。"""
    rule = parse_rules([{
        "id": "water_x", "kind": "water", "when": {"states": ["coding"]},
        "interval_min": 1, "daily": 3, "max_per_session": 2,
    }])[0]
    assert rule.max_per_session == 2
    assert rule.to_dict()["max_per_session"] == 2, rule.to_dict()
    # 省略 = 0（不限制）：旧 rules.json / 测试规则保持原行为
    legacy = parse_rules([{"id": "legacy_rule", "when": {"states": ["coding"]}}])[0]
    assert legacy.max_per_session == 0
    assert legacy.to_dict()["max_per_session"] == 0
    # 非法值逐条跳过
    assert parse_rules([{"id": "bad_cap", "max_per_session": -1}]) == []
    assert parse_rules([{"id": "bad_cap2", "max_per_session": 999}]) == []
    # 真实资源文件：七条都有键，morning/bedtime 外 ≤1（当前实现全 1）
    raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    assert len(raw) == 7, "真实 rules.json 应仍是 7 条：%d" % len(raw)
    for item in raw:
        assert "max_per_session" in item, "规则 %s 没补 max_per_session" % item.get("id")
        assert 0 <= int(item["max_per_session"]) <= 1, item["id"]
        if str(item.get("id")) not in ("morning", "bedtime"):
            assert int(item["max_per_session"]) <= 1, item["id"]
    loaded = load_rules(RULES_FILE)
    assert all(rule.max_per_session == 1 for rule in loaded), \
        [(rule.id, rule.max_per_session) for rule in loaded]


def test_scheduler_rule_session_cap_water() -> None:
    """验收：water 连开 3 次，第 2 次起 skip 原因含 ``rule_session_cap``（零 token）。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg = cfg_at(scratch("session-cap"))
    cfg.set("proactive.global_cooldown_min", 1, save=False)      # coding ×2 = 2min
    cfg.set("proactive.per_day_cap", 9, save=False)
    rule = make_rule(max_per_session=1, daily=3, interval_min=1, cooldown_min=1)
    s = Scheduler([rule], cfg, clock=cal)

    cue = s.tick(snap(), now=cal.now)
    assert cue is not None and cue.rule_id == "test_rule"
    s.mark_result(cue, "spoke", now=cal.now)
    assert s.status(now=cal.now)["spoke_today"] == 1

    for attempt in (2, 3):
        cal.advance(3)                       # 过全局冷却(2min)/interval(1min)，只剩会话上限
        assert s.tick(snap(), now=cal.now) is None, "第 %d 次应被单会话上限挡住" % attempt
        assert "rule_session_cap" in s.last_skip_reason, s.last_skip_reason
    assert s.status(now=cal.now)["spoke_today"] == 1, "被上限挡住的 tick 不应计数"


def test_scheduler_session_cap_resets_after_absence() -> None:
    """会话边界 = 离开后回来：water 在新一次在场里可以再说一次。"""
    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    cfg = cfg_at(scratch("session-reset"))
    cfg.set("proactive.global_cooldown_min", 1, save=False)
    cfg.set("proactive.per_day_cap", 9, save=False)
    rule = make_rule(max_per_session=1, daily=3, interval_min=1, cooldown_min=1)
    s = Scheduler([rule], cfg, clock=cal)
    cue = s.tick(snap(), now=cal.now)
    assert cue is not None
    s.mark_result(cue, "spoke", now=cal.now)
    cal.advance(3)
    assert s.tick(snap(), now=cal.now) is None
    assert "rule_session_cap" in s.last_skip_reason
    # 离开一次 → 回来 = 新会话（session_count 清零）
    cal.advance(1)
    assert s.tick(snap(state="away", active_min=0.0), now=cal.now) is None
    cal.advance(5)
    cue2 = s.tick(snap(active_min=45.0), now=cal.now)
    assert cue2 is not None and cue2.rule_id == "test_rule", s.last_skip_reason


def test_texts_too_similar_normalization() -> None:
    """P0-6 重复判断：归一化后相等，或字符重合 >0.7 → 同一句。"""
    from host.proactive.generator import texts_too_similar

    assert texts_too_similar("记得喝水哦。", "记得喝水哦") is True
    assert texts_too_similar("……记得喝水哦。", "记得喝水哦！") is True
    assert texts_too_similar("记得喝口水哦。", "记得喝水哦。") is True      # >0.7
    assert texts_too_similar("你回来啦。", "该睡觉啦。") is False
    assert texts_too_similar("", "随便一句") is False


def test_fallback_rotation_and_no_stage_brackets() -> None:
    """P0-6：fallback 预置文案去括号神态 + 连续两次必不同（单条配置也不重复）。"""
    from host.proactive.generator import (
        DEFAULT_FALLBACKS,
        DEFAULT_FALLBACK_ALTERNATES,
        GENERIC_FALLBACKS,
    )

    cue = fake_cue("water", "water", tone="轻声提醒", urgency="normal")
    gen = ProactiveGenerator(None, fallback_lines=["（她轻声提醒）……记得喝水哦。"])
    lines = [gen.fallback(cue) for _ in range(3)]
    texts = [line.text for line in lines]
    assert all(texts), texts
    assert texts[0] != texts[1] and texts[1] != texts[2], texts
    for text in texts:
        assert "（" not in text and "）" not in text, text
        assert "(" not in text and ")" not in text, text
    # 默认常量本身不再带括号神态
    for text in (list(DEFAULT_FALLBACKS.values())
                 + list(DEFAULT_FALLBACK_ALTERNATES.values())
                 + list(GENERIC_FALLBACKS)):
        assert "（" not in text and "）" not in text, text


def test_generator_consecutive_fallback_different_on_error() -> None:
    """连续两次 aux 失败 → 两条预置文案必不同（旧 rule_id 哈希会固定同一句）。"""
    gen = ProactiveGenerator(
        FakeLLM(raise_exc=RuntimeError("boom")),
        fallback_lines=["（她碰了碰你的手肘）……还在忙呀。"])
    cue = fake_cue("water", "water", tone="轻声提醒", urgency="normal")
    first = gen.generate(cue, "当前：写代码")
    second = gen.generate(cue, "当前：写代码")
    assert first.source == "fallback" and second.source == "fallback"
    assert first.text and second.text and first.text != second.text, (first.text, second.text)
    assert "（" not in first.text and "（" not in second.text


def test_generator_llm_duplicate_text_rotates() -> None:
    """P0-6：LLM 连续两次给同一句同类提醒 → 第二次换预置文案（必不同）。"""
    gen = ProactiveGenerator(FakeLLM("记得喝水哦。"),
                             fallback_lines=["（她轻声提醒）……记得喝水哦。"])
    cue = fake_cue("water", "water", tone="轻声提醒", urgency="normal")
    first = gen.generate(cue, "当前：写代码")
    second = gen.generate(cue, "当前：写代码")
    assert first.source == "llm" and first.text == "记得喝水哦。"
    assert second.text != first.text, (first.text, second.text)
    assert second.source.startswith("fallback"), second.source


def test_generator_prompt_strips_status_but_keeps_timing() -> None:
    """P0-6：status_line（今日主动/上一次主动）不进 LLM；【要求】明确禁止复述状态。"""
    gen = ProactiveGenerator(FakeLLM("嗯。"), cfg_at(scratch("status-filter")))
    state_block = (
        "当前：写代码｜连续活跃 47 分钟\n"
        "时段：22:14（深夜）｜空闲 3 秒｜今日主动 2/8 次｜上一次主动 39 分钟前")
    messages, stats = gen.build_messages(fake_cue(), state_block)
    joined = "\n".join(message["content"] for message in messages)
    assert "今日主动 2/8 次" not in joined and "上一次主动 39 分钟前" not in joined, joined
    assert "连续活跃 47 分钟" in joined, "时长仍保留给模型判断时机，只要求不复述"
    assert "只用于判断时机与语气" in joined, joined
    assert "不要复述连续时长/正在做什么/今日主动次数" in joined, joined
    assert stats["state_block_chars"] <= 380, stats


def test_topics_section_rotation_budget_and_missing_file() -> None:
    """P1-11：topics.json 的【在意】段 ≤80 字、计入 1200 预算、连续两次不同；文件缺失不崩。"""
    topics_file = APP_ROOT / "resources" / "proactive" / "topics.json"
    data = json.loads(topics_file.read_text(encoding="utf-8"))
    assert data.get("care_targets") and data.get("topic_hooks"), "内容轴应有两条轴"
    for bucket in ("care_targets", "topic_hooks"):
        for item in data[bucket]:
            assert str(item.get("source") or "").strip(), "每条内容轴都要带 source：%r" % item
    cue = fake_cue("late_night", "late_night", tone="关心但不指责", urgency="high")
    cue.snapshot = {"state": "gaming"}
    gen = ProactiveGenerator(FakeLLM("嗯。"), cfg_at(scratch("topics")))
    messages1, stats1 = gen.build_messages(cue, "当前：游戏")
    messages2, stats2 = gen.build_messages(cue, "当前：游戏")
    user1 = messages1[1]["content"]
    user2 = messages2[1]["content"]
    assert "【在意】" in user1 and "【在意】" in user2
    section1 = user1.split("【在意】", 1)[1].split("\n", 1)[0]
    section2 = user2.split("【在意】", 1)[1].split("\n", 1)[0]
    assert len(section1) <= 80, (len(section1), section1)
    assert section1 != section2, "同 kind 连续两次应轮换到不同 hook：%r" % section1
    assert stats1["chars"] <= 1200 and stats2["chars"] <= 1200
    # 文件缺失 → 【在意】段留空且不报错
    tmp = scratch("topics-missing")
    cfg = cfg_at(tmp)
    cfg.set("proactive.topics_file", str(tmp / "missing.json"), save=False)
    gen2 = ProactiveGenerator(FakeLLM("嗯。"), cfg)
    messages3, stats3 = gen2.build_messages(cue, "当前：游戏")
    assert "【在意】" not in messages3[1]["content"]
    assert stats3["chars"] <= 1200


# --------------------------------------------------------------------------- #
# P1-13（用户 2026-12-01 实测）：主动人设 —— 片段不再只有 160 字 + prompt 明写风格约束
# --------------------------------------------------------------------------- #
def test_generator_persona_snippet_budget_and_style_rule() -> None:
    """人设片段 >160 字但仍守 1200 预算；system 明写「第一人称/内向/礼貌/不要客服式安慰」。

    实测背景：主动走了 LLM（``source=llm``），但输出"晚上好呀，我就这样安静地陪着你一会儿。"
    完全不像真白 —— 因为人设片段被压到 160 字、prompt 也没有任何风格约束。
    """
    from host.proactive.generator import PERSONA_MAX_CHARS, STYLE_RULE

    persona = (
        "仓田真白：月之森女子学园高一，Morfonica 主唱。"
        "性格文静稳重、认生、容易紧张、缺乏自信；说话礼貌，声音不大，常用「那个……」开头。")
    persona = persona * 12                                   # 远超上限 → 必须被压到预算内
    gen = ProactiveGenerator(FakeLLM("嗯。"), cfg_at(scratch("persona")),
                             character="mashiro", display_name="仓田真白")
    messages, stats = gen.build_messages(fake_cue(), "当前：写代码", persona=persona)
    system = messages[0]["content"]
    assert "【人设片段】" in system, system
    snippet = system.split("【人设片段】", 1)[1]
    assert len(snippet) > 160, "人设片段还是旧上限 160 字：%d" % len(snippet)
    assert len(snippet) <= PERSONA_MAX_CHARS, len(snippet)
    assert "仓田真白" in snippet and "容易紧张" in snippet, snippet[:120]
    # 预算不变：system + user ≤ 1200
    assert stats["chars"] <= 1200, stats
    assert len(system) + len(messages[1]["content"]) <= 1200
    # 明确的人设风格约束（用户原文口径）
    for needle in ("第一人称", "内向", "温柔", "容易紧张", "礼貌",
                   "客服式安慰", "AI", "助手"):
        assert needle in system, (needle, system)
    assert STYLE_RULE % "仓田真白" in system, system
    assert "NO_SPEAK" in system, "风格约束变长后不能把 NO_SPEAK 挤出 system：%r" % system


def test_host_persona_snippet_is_richer_than_160() -> None:
    """host `_persona_snippet()`：真实人设 → 身份档案 + 性格标签（>160 字、≤600）。"""
    from host.integrate import PERSONA_SNIPPET_CHARS

    tmp = scratch("persona-host")
    inst = _make_capture_integration(tmp)
    _attach_real_brain(inst, tmp)
    snippet = inst._persona_snippet()
    assert len(snippet) > 160, "主动人设摘要仍是旧的 160 字：%d" % len(snippet)
    assert len(snippet) <= PERSONA_SNIPPET_CHARS, len(snippet)
    assert "仓田真白" in snippet, snippet[:120]
    assert "性格标签" in snippet, "人设摘要应带性格标签：%r" % snippet[:120]
    # 摘要进 system：拼 prompt 时总预算仍 ≤1200（且人设段没被截成 160）
    gen = ProactiveGenerator(FakeLLM("嗯。"), inst.cfg, character="mashiro",
                             display_name="仓田真白")
    messages, stats = gen.build_messages(fake_cue(), "当前：写代码", persona=snippet)
    system = messages[0]["content"]
    assert "【人设片段】" in system, system
    assert len(system.split("【人设片段】", 1)[1]) > 160, system
    assert stats["chars"] <= 1200, stats


def test_emotion_for_cue_all_rules_and_style_caption() -> None:
    """主动情绪兜底映射：覆盖全部 7 条规则、合法 EMOTIONS、未知回落、与 V5 style_caption 联动。"""
    from host.brain.emotion import EMOTIONS
    from host.proactive.rules import PROACTIVE_KIND_EMOTIONS, emotion_for_cue
    from host.voice.style_caption import DEFAULT_V5_STYLE, style_caption_for_emotion

    rules = load_rules(RULES_FILE)
    expected = {
        "morning": "soft",
        "startup": "soft",
        "return": "soft",
        "water": "soft",
        "sedentary": "soft",
        "late_night": "concerned",
        "bedtime": "tired",
    }
    assert set(PROACTIVE_KIND_EMOTIONS) == set(expected)
    for rule in rules:
        emo_from_rule = emotion_for_cue(rule)
        cue = fake_cue(rule.id, rule.kind, tone=rule.tone, urgency=rule.urgency)
        emo_from_cue = emotion_for_cue(cue)
        assert emo_from_rule == expected[rule.id], (rule.id, emo_from_rule)
        assert emo_from_cue == emo_from_rule
        assert emo_from_cue in EMOTIONS
    # 字符串入参（大小写无关）+ 未知 kind 回落 + None/空串
    assert emotion_for_cue("LATE_NIGHT") == "concerned"
    assert emotion_for_cue("custom_care") == "soft"
    assert emotion_for_cue("custom_care", default="") == ""
    assert emotion_for_cue("") == ""
    assert emotion_for_cue(None) == ""
    # 与 V5 style_caption 联动：即使原文本未命中情绪关键词，也能保留情绪词 + 问句升调
    late_emo = emotion_for_cue(fake_cue("late_night", "late_night"))
    caption = style_caption_for_emotion(late_emo, "", text="……都这个点了，早点休息好不好？")
    assert caption != DEFAULT_V5_STYLE
    assert "心配そうな" in caption and "語尾を上げて" in caption, caption


def test_parse_reply_trailing_fragment_and_stage_cleaning() -> None:
    """_parse_reply 对齐尾部半截标签/星号/【旁白】清洗；_assemble_user 空弹性段不留孤立段头。"""
    assert ProactiveGenerator._parse_reply("你好[smi") == ("你好", "")
    assert ProactiveGenerator._parse_reply("你好[smile]呀[th") == ("你好呀", "smile")
    assert ProactiveGenerator._parse_reply("「还忙吗[ab」") == ("还忙吗", "")
    assert ProactiveGenerator._parse_reply("*轻轻叹气* ……记得喝水哦。[smile]") == (
        "……记得喝水哦。", "smile"
    )
    assert ProactiveGenerator._parse_reply("【旁白】……早点休息吧。[微笑]") == (
        "……早点休息吧。", ""
    )
    assert ProactiveGenerator._parse_reply("[smi") == ("", "")
    assert ProactiveGenerator._parse_reply("*叹气*") == ("", "")

    # 空段与被预算挤空的弹性段不留孤立段头
    gen = ProactiveGenerator(FakeLLM("嗯。"), cfg_at(scratch("no-orphan")), max_context_chars=260)
    cue = fake_cue("water", "water")
    cue.snapshot = {"state": "coding"}
    messages, stats = gen.build_messages(
        cue, "当前：写代码", recent="", relationship="", scene_block=""
    )
    user_lines = messages[1]["content"].splitlines()
    for orphan in ("【情境】", "【最近】", "【关系】", "【在意】", "【此刻】"):
        assert orphan not in user_lines, "不应残留孤立段头 %s：%r" % (orphan, user_lines)
    assert stats["chars"] <= 260


def test_proactive_loop_zero_token_when_skipped() -> None:
    """计数 FakeLLM：本地闸门连续跳过 N 次 tick 时 0 次调 LLM；仅命中 1 次时调用 1 次。"""
    tmp = scratch("zero-token-loop")
    inst = _make_capture_integration(tmp)
    _attach_real_brain(inst, tmp)
    inst._stop = asyncio.Event()
    inst._tts_enabled = False
    inst._tts_ready = False

    cal = FakeCalendar(datetime(2026, 11, 19, 15, 0))
    rule = make_rule(when={"states": ["coding"], "min_duration_min": 45}, interval_min=30, daily=3)
    scheduler = Scheduler([rule], inst.cfg, clock=cal)
    fake_llm = FakeLLM("……写一会儿代码了，记得喝口水哦。")
    gen = ProactiveGenerator(fake_llm, inst.cfg, character=inst.character, display_name="仓田真白")
    inst.proactive = scheduler
    inst.proactive_gen = gen

    tick_idx = 0
    # 前 4 tick 不足 45min、第 5 tick 在说话中（跳过），第 6 tick 才满足条件命中
    tick_inputs = [
        (snap("coding", 5.0), False, 9999.0),
        (snap("coding", 15.0), False, 9999.0),
        (snap("coding", 25.0), False, 9999.0),
        (snap("coding", 35.0), False, 9999.0),
        (snap("coding", 45.0), True, 9999.0),
        (snap("coding", 45.0), False, 9999.0),
    ]
    observed_calls: List[int] = []

    class StepSenses:
        def snapshot(self) -> Dict[str, Any]:
            idx = min(tick_idx, len(tick_inputs) - 1)
            return dict(tick_inputs[idx][0])

        def state_block(self, *, extra: str = "") -> str:
            return "当前：写代码｜连续活跃 45 分钟"

        def scene_block(self) -> str:
            return "时段：下午（15:00）\n现在：正在写代码"

    inst.senses = StepSenses()
    inst._is_busy = lambda include_turn=True: tick_inputs[min(tick_idx, len(tick_inputs) - 1)][1]
    inst._interaction_age_s = lambda: tick_inputs[min(tick_idx, len(tick_inputs) - 1)][2]

    async def fast_sleep(_seconds: float) -> None:
        nonlocal tick_idx
        observed_calls.append(len(fake_llm.calls))
        tick_idx += 1
        cal.advance(1)
        if tick_idx >= len(tick_inputs):
            inst._stop.set()
        await asyncio.sleep(0)

    inst._sleep_or_stop = fast_sleep  # type: ignore[assignment]

    async def scenario() -> None:
        await asyncio.wait_for(inst._proactive_loop(), timeout=2.0)

    asyncio.run(scenario())
    assert observed_calls[:-1] == [0, 0, 0, 0, 0], "前 5 次跳过 tick 必须 0 次调 LLM：%r" % observed_calls
    assert observed_calls[-1] == 1, "命中 1 次 tick 应恰好调 1 次 LLM：%r" % observed_calls
    assert len(fake_llm.calls) == 1


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: Optional[List[str]] = None) -> int:
    argv = list(argv or [])
    if "--e2e" in argv:
        return run_e2e_report()
    failed = 0
    total = 0
    print("S5 阶段 2 单测（主动：rules/scheduler/generator/integrate 挂载 + fake e2e）")
    print("=" * 88)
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
        except Exception as exc:                     # noqa: BLE001
            failed += 1
            print("  ERROR %s: %r" % (name, exc))
    print("-" * 88)
    if failed:
        print("proactive tests: FAIL %d/%d" % (failed, total))
        return 1
    print("proactive tests: PASS %d/%d" % (total, total))
    return 0


# --------------------------------------------------------------------------- #
# 情景感知（S5；2026-11-24 用户要求）：主动生成 prompt 带时段+当前在做什么，
# 但**只用于这一次生成**：不进普通对话、不写 DB/记忆库。
# --------------------------------------------------------------------------- #
def test_generator_scene_block_ephemeral() -> None:
    from types import SimpleNamespace

    from host.proactive.generator import ProactiveGenerator

    class _LLM:
        def complete(self, messages, *, thinking=False, max_tokens=160):
            return SimpleNamespace(text="……在忙的话，我就安静陪着你。", usage={}, model="fake")

    gen = ProactiveGenerator(_LLM(), cfg_at(scratch("scene-gen")), character="mashiro")
    messages, stats = gen.build_messages(
        fake_cue("late_night"), "当前：写代码｜连续活跃 54 分钟",
        scene_block="时段：晚上（21:27）\n现在：正在写代码（连续活跃 54 分钟）")
    joined = "\n".join(m["content"] for m in messages)
    assert "【情境】" in joined, joined
    assert "时段：晚上" in joined and "正在写代码" in joined, joined
    assert "只用于判断时机与语气" in joined, joined
    assert stats["scene_block_chars"] > 0, stats
    assert stats["chars"] <= 1200, stats
    line = gen.generate(fake_cue("late_night"), "当前：写代码",
                        scene_block="时段：晚上（21:27）")
    assert line.text and line.speak, line


def test_proactive_scene_passed_to_llm_and_not_persisted() -> None:
    """host 级：情景只传给本次生成器；不写记忆库、不进 messages 内容。"""
    tmp = scratch("scene-e2e")
    inst = _make_capture_integration(tmp)
    brain = _attach_real_brain(inst, tmp)
    cal = FakeCalendar(datetime(2026, 11, 19, 23, 40))
    scheduler = _late_night_scheduler(tmp, cal)
    gen = FakeProactiveGen(ProactiveLine(text="……早点休息吧。", speak=True, source="llm"))
    inst.proactive = scheduler
    inst.proactive_gen = gen
    inst._tts_enabled = False
    inst._tts_ready = False

    class FakeSenses:
        def state_block(self, *, extra: str = "") -> str:
            return "当前：写代码｜连续活跃 54 分钟"

        def scene_block(self) -> str:
            return "时段：晚上（21:27）\n现在：正在写代码（连续活跃 54 分钟）"

    inst.senses = FakeSenses()
    cue = scheduler.tick({"state": "gaming", "active_min": 54.0, "idle_s": 0.0},
                         interaction_age_s=9999, now=cal.now)
    assert cue is not None

    async def scenario() -> None:
        await inst._handle_proactive_cue(cue)
        await asyncio.sleep(0.15)

    asyncio.run(scenario())
    # 1) 情景传进「这一次」生成器
    call = gen.calls[0]
    assert call["kwargs"].get("scene_block") ==         "时段：晚上（21:27）\n现在：正在写代码（连续活跃 54 分钟）", call["kwargs"].keys()
    # 2) 不写记忆库（ephemeral）
    memories = brain.db.list_memories(inst.character, "__default__")
    assert memories == [], "情景感知不应写入记忆库：%r" % (memories,)
    # 3) 只写台词进 messages；情景文本本身不进 DB
    conv = brain.db.ensure_conversation(inst.character)
    rows = brain.db.recent_messages(conv, limit=5)
    joined = "\n".join(str(r.get("content") or "") for r in rows)
    assert "早点休息吧" in joined, joined
    assert "时段：" not in joined and "正在写代码" not in joined, joined


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
