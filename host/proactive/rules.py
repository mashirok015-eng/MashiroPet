"""规则加载 / 校验：``resources/proactive/rules.json``（M4 · D-049）。

规则字段（对齐 ``ARCHITECTURE.md`` §9.3 与设计 D-049 §4）::

    {"id": "late_night", "kind": "late_night",
     "when": {"states": ["gaming", "media", "coding"],
              "time": ["23:00", "06:00"], "min_duration_min": 30,
              "days": ["mon", "tue"]},              # days 可选（省略=每天）
     "active_window": ["09:00", "22:00"],        # 可选：允许开口的时段（可跨零点）
     "interval_min": 30,        # 同一规则两次开口的最小间隔
     "daily": 2,                # 同一规则每天最多开口几次
     "max_per_session": 1,      # 同一规则一个「会话」最多开口几次（P0-6；0/省略=不限）
     "cooldown_min": 30,        # 规则级冷却（默认=interval_min）
     "tone": "关心但不指责",     # tone_hint，进生成 prompt
     "urgency": "high",         # low / normal / high（只是给模型的语气强度）
     "late_night_exempt": true} # 静默时段例外（再与全局 proactive.late_night_exempt 与）

内置 7 条（``resources/proactive/rules.json``，本文件 ``BUILTIN_RULES`` 是**文件缺失/损坏时**
的兜底，改规则请改资源文件，不要改这里）：

| id | kind | 触发 | 基调 |
|---|---|---|---|
| morning | morning | 工作日 08:00–10:00 | 早安式自然问候 |
| water | water | coding/work/gaming 连续 45min，09:00–22:00 | 轻声提醒喝水 |
| sedentary | sedentary | coding/work 连续 90min，09:00–22:00 | 起来活动、护肩颈眼睛 |
| late_night | late_night | 23:00–06:00 且 gaming/media/coding 连续活跃 30min | 关心但不指责 |
| bedtime | bedtime | 00:00–01:30 且 gaming/media | 催促睡觉但不命令 |
| startup | startup | host 启动后延迟 ``proactive.startup_greeting.delay_s`` 秒（**每进程一次**） | 轻问候、不要求回应 |
| return | return | 离开 ≥ ``proactive.return_greeting.absence_min`` 分钟后回来（**每次离开一次**） | 欢迎回来、不追问 |

**kind → 条件判定**：普通规则用 ``when``（states/time/days/min_duration/active_window）做本地条件；
两条问候规则是**事件型**，condition 不在 JSON 里，而由 scheduler 的状态机提供
（启动延迟 / 离开-回来），``kind`` 即条件名——见 :func:`greeting_kind`：

* ``kind == "startup"`` → 本次 host 进程的「启动问候」是否到点（含 quiet_hours 不补发）；
* ``kind == "return"`` → 是否刚发生「离开 ≥absence_min 后回来」事件；
* 其它 kind（morning/water/…）→ 走 :attr:`Rule.when` 常规条件。

校验策略：**逐条校验**——坏规则记 warning 跳过，其余可用；整份文件坏/全坏 → 用
``BUILTIN_RULES`` 兜底（M4 不会因为一份 JSON 写错就整个哑掉）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger("proactive.rules")

__all__ = [
    "BUILTIN_RULES", "BUILTIN_RULE_IDS", "Rule", "RuleError",
    "GREETING_KINDS", "greeting_kind", "is_greeting_rule",
    "PROACTIVE_KIND_EMOTIONS", "emotion_for_cue",
    "load_rules", "parse_rules", "parse_hhmm", "format_hhmm",
    "in_time_window", "window_text",
]

DEFAULT_RULES_FILE = "resources/proactive/rules.json"

#: 事件型问候规则的 kind 集合（2026-11-28 用户拍板：只加「启动问候 + 回座问候」）。
#: 这些 kind 的条件由 scheduler 状态机判定（启动延迟 / 离开-回来），不读 ``when`` 常规条件。
GREETING_KINDS: Tuple[str, ...] = ("startup", "return")
_GREETING_KIND_SET = frozenset(GREETING_KINDS)

VALID_STATES = frozenset(
    {"gaming", "coding", "work", "media", "browsing", "chatting", "idle", "away", "unknown"})
VALID_DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
VALID_URGENCY = ("low", "normal", "high")
MAX_DAILY = 24
MAX_INTERVAL_MIN = 24 * 60
#: 单规则单会话上限；0 = 不限制（旧规则文件/测试规则省略该键时的兼容默认）
MAX_PER_SESSION = 24

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

#: 内置 7 条（与 ``resources/proactive/rules.json`` 内容一致；资源文件缺失/损坏时兜底）
BUILTIN_RULES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "morning", "kind": "morning",
        "when": {"time": ["08:00", "10:00"], "days": ["mon", "tue", "wed", "thu", "fri"]},
        "interval_min": 1440, "daily": 1, "max_per_session": 1, "cooldown_min": 720,
        "tone": "轻轻确认今天要做什么，语气是早安式的自然问候，不说教",
        "urgency": "low",
    },
    {
        "id": "water", "kind": "water",
        "when": {"states": ["coding", "work", "gaming"], "min_duration_min": 45},
        "active_window": ["09:00", "22:00"],
        "interval_min": 90, "daily": 3, "max_per_session": 1, "cooldown_min": 90,
        "tone": "轻声提醒喝水，一句话就好，不说教也不命令",
        "urgency": "normal",
    },
    {
        "id": "sedentary", "kind": "sedentary",
        "when": {"states": ["coding", "work"], "min_duration_min": 90},
        "active_window": ["09:00", "22:00"],
        "interval_min": 60, "daily": 2, "max_per_session": 1, "cooldown_min": 60,
        "tone": "温柔提醒起来动动、护一下肩颈和眼睛，不要像健康播报",
        "urgency": "normal",
    },
    {
        "id": "late_night", "kind": "late_night",
        "when": {"states": ["gaming", "media", "coding"], "time": ["23:00", "06:00"],
                 "min_duration_min": 30},
        "interval_min": 30, "daily": 2, "max_per_session": 1, "cooldown_min": 30,
        "tone": "关心但不指责，明确劝睡；不说『你怎么又熬夜』这种话",
        "urgency": "high", "late_night_exempt": True,
    },
    {
        "id": "bedtime", "kind": "bedtime",
        "when": {"time": ["00:00", "01:30"], "states": ["gaming", "media"]},
        "interval_min": 1440, "daily": 1, "max_per_session": 1, "cooldown_min": 720,
        "tone": "催促睡觉但不命令，可以带一点困倦的撒娇感",
        "urgency": "high",
    },
    {
        # 启动问候（2026-11-28 用户拍板）：host 启动后延迟 delay_s 秒说一句轻问候；
        # quiet_hours 内启动不触发、不补发；条件由 scheduler 状态机提供（kind=startup）。
        "id": "startup", "kind": "startup",
        "when": {"greeting": "startup"},
        "interval_min": 1440, "daily": 1, "max_per_session": 1, "cooldown_min": 720,
        "tone": "轻轻打个招呼就好，自然、不要求回应，也不要提问",
        "urgency": "low",
    },
    {
        # 回座问候：离开 ≥absence_min 后回来触发一次（kind=return，
        # 判定口径见 shared/config.py::proactive.return_greeting 与 docs/progress-greeting.md）。
        "id": "return", "kind": "return",
        "when": {"greeting": "return"},
        "interval_min": 60, "daily": 3, "max_per_session": 1, "cooldown_min": 60,
        "tone": "欢迎回来式的轻问候，自然、不追问你去做什么、不要求回应",
        "urgency": "low",
    },
)
BUILTIN_RULE_IDS: Tuple[str, ...] = (
    "morning", "water", "sedentary", "late_night", "bedtime", "startup", "return")


#: 主动规则 kind → 基础情绪兜底映射（与 ``host/brain/emotion.py::EMOTIONS`` 对齐，不耦合 ``host/voice/``）。
#: Batch 2 接入 ``host/integrate.py::_run_proactive`` 时：先跑 ``infer_emotion_or_none(text, actions)``；
#: 若返回空 ``{}``（无动作标签且未命中情绪关键词），再用 ``emotion_for_cue(cue)`` 取兜底情绪，
#: 经 ``behavior_for(name)`` + ``refine_for_display(..., available_expressions=...)`` 驱动 ``pet.emotion``
#: 与 V5 ``style_caption_for_emotion``（同时保留按文本补问句/感叹语气的能力）。
PROACTIVE_KIND_EMOTIONS: Dict[str, str] = {
    "morning": "soft",
    "startup": "soft",
    "return": "soft",
    "water": "soft",
    "sedentary": "soft",
    "late_night": "concerned",
    "bedtime": "tired",
}


def emotion_for_cue(cue_or_kind: Any, *, default: str = "soft") -> str:
    """将主动触发（``ProactiveCue`` / ``Rule`` / ``kind`` 字符串）映射为 ``EMOTIONS`` 内的兜底情绪。

    设计边界：本函数只做纯数据映射，不导入 ``host/voice/`` 或 ``host/brain/``。
    * 已知内置 kind：``morning/startup/return/water/sedentary -> "soft"``、
      ``late_night -> "concerned"``、``bedtime -> "tired"``；
    * 非空未知 kind（如用户自定义规则）→ 回落 ``default``（默认 ``"soft"``）；
    * ``None`` 或空串 → 返回 ``""``（交由调用方继续按空情绪处理）。

    Batch 2 接入示例（``host/integrate.py::_run_proactive``）::

        behavior = infer_emotion_or_none(text, [action] if action else [])
        if not behavior:
            fallback_name = emotion_for_cue(cue)
            if fallback_name:
                behavior = behavior_for(fallback_name)
        if behavior:
            emotion = refine_for_display(
                behavior, [action] if action else [],
                available_expressions=...,
            )
    """
    if cue_or_kind is None:
        return ""
    if isinstance(cue_or_kind, str):
        key = cue_or_kind.strip().lower()
    else:
        key = str(
            getattr(cue_or_kind, "kind", "") or getattr(cue_or_kind, "rule_id", "") or ""
        ).strip().lower()
    if not key:
        return ""
    return PROACTIVE_KIND_EMOTIONS.get(key, str(default or "").strip().lower())


def greeting_kind(rule: Rule) -> Optional[str]:
    """``kind`` → 事件型问候条件名：``"startup"`` / ``"return"``；非问候规则返回 ``None``。

    这是 **kind → 条件判定** 的唯一映射点：scheduler 只认这两个 kind 的事件条件，
    其余 kind 一律走规则 JSON 的 ``when`` 常规条件（状态/时段/连续活跃）。
    """
    kind = str(getattr(rule, "kind", "") or getattr(rule, "id", "")).strip().lower()
    return kind if kind in _GREETING_KIND_SET else None


def is_greeting_rule(rule: Rule) -> bool:
    """是否事件型问候规则（startup / return）。"""
    return greeting_kind(rule) is not None


class RuleError(ValueError):
    """单条规则不合法（load_rules 会跳过并记 warning）。"""


def _app_root() -> Path:
    from shared.paths import app_root

    return app_root()


def _resolve_path(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else _app_root() / p


def parse_hhmm(value: Any) -> Optional[int]:
    """``"HH:MM"`` → 一天中的分钟数；非法返回 ``None``。"""
    if not isinstance(value, str):
        return None
    match = _HHMM_RE.match(value.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def format_hhmm(minutes: int) -> str:
    minutes = int(minutes) % (24 * 60)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def in_time_window(minutes: int, start: int, end: int) -> bool:
    """分钟数是否落在 ``[start, end)`` 窗口（支持跨零点，如 23:00→06:00）。"""
    minutes = int(minutes) % (24 * 60)
    start = int(start) % (24 * 60)
    end = int(end) % (24 * 60)
    if start == end:
        return True                        # 0 长度 = 全天（方便配置）
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def window_text(start: Optional[int], end: Optional[int]) -> str:
    if start is None or end is None:
        return "全天"
    return "%s–%s" % (format_hhmm(start), format_hhmm(end))


def _parse_window(value: Any, *, field: str) -> Optional[Tuple[int, int]]:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise RuleError("%s 必须是 [\"HH:MM\", \"HH:MM\"] 或 null" % field)
    start, end = parse_hhmm(value[0]), parse_hhmm(value[1])
    if start is None or end is None:
        raise RuleError("%s 时间格式非法：%r" % (field, value))
    return int(start), int(end)


def _parse_days(value: Any) -> Tuple[int, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise RuleError("when.days 必须是星期数组，如 [\"mon\",\"tue\"]")
    days: List[int] = []
    for item in value:
        key = str(item or "").strip().lower()
        if key not in VALID_DAYS:
            raise RuleError("when.days 含非法星期：%r（允许 %s）" % (item, "/".join(VALID_DAYS)))
        if VALID_DAYS[key] not in days:
            days.append(VALID_DAYS[key])
    return tuple(sorted(days))


def _as_int(value: Any, *, field: str, low: int, high: int, default: int) -> int:
    if value is None:
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RuleError("%s 必须是整数：%r" % (field, value)) from None
    if not (low <= number <= high):
        raise RuleError("%s 超出范围 [%d, %d]：%r" % (field, low, high, number))
    return number


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")


@dataclass(frozen=True)
class Rule:
    """一条已校验的主动规则（不可变；scheduler 只读）。"""

    id: str
    kind: str
    states: Tuple[str, ...] = ()
    time_window: Optional[Tuple[int, int]] = None        # when.time（条件窗口）
    days: Tuple[int, ...] = ()                           # when.days（0=周一）
    min_duration_min: int = 0
    active_window: Optional[Tuple[int, int]] = None      # 允许开口的时段
    interval_min: int = 30
    daily: int = 1
    max_per_session: int = 0                              # 0 = 不限制（旧配置兼容）
    cooldown_min: int = 30
    tone: str = ""
    urgency: str = "normal"
    late_night_exempt: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "when": {
                "states": list(self.states),
                "time": ([format_hhmm(self.time_window[0]), format_hhmm(self.time_window[1])]
                         if self.time_window else None),
                "days": [key for key, value in VALID_DAYS.items() if value in self.days],
                "min_duration_min": self.min_duration_min,
            },
            "active_window": ([format_hhmm(self.active_window[0]),
                               format_hhmm(self.active_window[1])] if self.active_window else None),
            "interval_min": self.interval_min,
            "daily": self.daily,
            "max_per_session": self.max_per_session,
            "cooldown_min": self.cooldown_min,
            "tone": self.tone,
            "urgency": self.urgency,
            "late_night_exempt": self.late_night_exempt,
        }


def _parse_rule(raw: Any, index: int) -> Rule:
    if not isinstance(raw, dict):
        raise RuleError("#%d 规则不是对象" % index)
    rule_id = str(raw.get("id") or "").strip().lower()
    if not _ID_RE.match(rule_id):
        raise RuleError("#%d id 非法（小写字母开头、2–32 位字母数字下划线）：%r" % (index, raw.get("id")))
    when = raw.get("when") if isinstance(raw.get("when"), dict) else {}
    if not isinstance(raw.get("when", {}), dict):
        raise RuleError("%s 的 when 必须是对象" % rule_id)

    raw_states = when.get("states")
    states: List[str] = []
    if raw_states is not None:
        if not isinstance(raw_states, (list, tuple)):
            raise RuleError("%s 的 when.states 必须是数组" % rule_id)
        for item in raw_states:
            state = str(item or "").strip().lower()
            if state not in VALID_STATES:
                raise RuleError("%s 的 when.states 含非法状态：%r" % (rule_id, item))
            if state not in states:
                states.append(state)

    time_window = _parse_window(when.get("time"), field="%s 的 when.time" % rule_id)
    days = _parse_days(when.get("days"))
    min_duration = _as_int(when.get("min_duration_min"), field="%s 的 when.min_duration_min" % rule_id,
                           low=0, high=24 * 60, default=0)
    active_window = _parse_window(raw.get("active_window"), field="%s 的 active_window" % rule_id)
    interval_min = _as_int(raw.get("interval_min"), field="%s 的 interval_min" % rule_id,
                           low=1, high=MAX_INTERVAL_MIN, default=30)
    daily = _as_int(raw.get("daily"), field="%s 的 daily" % rule_id, low=1, high=MAX_DAILY, default=1)
    max_per_session = _as_int(
        raw.get("max_per_session"), field="%s 的 max_per_session" % rule_id,
        low=0, high=MAX_PER_SESSION, default=0)
    cooldown_min = _as_int(raw.get("cooldown_min"), field="%s 的 cooldown_min" % rule_id,
                           low=0, high=MAX_INTERVAL_MIN, default=interval_min)
    urgency = str(raw.get("urgency") or "normal").strip().lower()
    if urgency not in VALID_URGENCY:
        raise RuleError("%s 的 urgency 非法：%r（%s）" % (rule_id, urgency, "/".join(VALID_URGENCY)))
    tone = str(raw.get("tone") or "").strip()[:80]
    kind = str(raw.get("kind") or rule_id).strip().lower()[:32] or rule_id
    return Rule(
        id=rule_id, kind=kind, states=tuple(states), time_window=time_window, days=days,
        min_duration_min=min_duration, active_window=active_window,
        interval_min=interval_min, daily=daily, max_per_session=max_per_session,
        cooldown_min=cooldown_min,
        tone=tone, urgency=urgency,
        late_night_exempt=_as_bool(raw.get("late_night_exempt"), False),
    )


def parse_rules(data: Any) -> List[Rule]:
    """解析规则数组 → ``[Rule]``；**逐条**校验，坏条目 warning 跳过（不整体失败）。"""
    raw_rules = data
    if isinstance(data, dict):
        raw_rules = data.get("rules")
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, (list, tuple)):
        raise RuleError("rules 根节点必须是数组（或 {\"rules\": [...]}）")
    rules: List[Rule] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_rules):
        try:
            rule = _parse_rule(raw, index)
        except RuleError as exc:
            log.warning("[proactive] 跳过非法规则：%s", exc)
            continue
        if rule.id in seen:
            log.warning("[proactive] 跳过重复规则 id：%s", rule.id)
            continue
        seen.add(rule.id)
        rules.append(rule)
    return rules


def load_rules(path: str | Path = DEFAULT_RULES_FILE) -> List[Rule]:
    """加载规则文件；文件缺失/JSON 坏/全非法 → ``BUILTIN_RULES`` 兜底（记 error）。"""
    target = _resolve_path(path)
    if not target.exists():
        log.error("[proactive] 规则文件不存在：%s → 使用内置 7 条兜底", target)
        return parse_rules(list(BUILTIN_RULES))
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:                                     # noqa: BLE001
        log.error("[proactive] 规则文件解析失败（%s）：%s → 使用内置 7 条兜底", target, exc)
        return parse_rules(list(BUILTIN_RULES))
    try:
        rules = parse_rules(data)
    except RuleError as exc:
        log.error("[proactive] 规则结构非法（%s）→ 使用内置 7 条兜底", exc)
        return parse_rules(list(BUILTIN_RULES))
    if not rules:
        log.error("[proactive] 规则文件里没有一条合法规则 → 使用内置 7 条兜底")
        return parse_rules(list(BUILTIN_RULES))
    ids = [rule.id for rule in rules]
    log.info("[proactive] 规则已加载：%d 条（%s）", len(rules), "、".join(ids))
    return rules
