"""S5 主动性包（M4 · D-049）：**15s 本地规则 tick（零 token）→ 命中才调 1 次 aux 模型**。

数据流::

    rules.py        rules.json 加载/校验（内置 7 条：morning/water/sedentary/late_night/
                    bedtime + 2026-11-28 用户拍板的 startup/return 两条事件型问候）；
                    kind → 条件判定：greeting_kind() 识别 startup/return
    scheduler.py    15s tick；enabled/静默时段/用户交互/说话中/全局冷却/每日上限/规则冷却
                    + **启动延迟状态机 + 离开-回来状态机**（问候，纯本地）
                    → ProactiveCue（全程本地，0 token）
    generator.py    拼 ≤1200 字上下文 → 1 次 aux 模型 → NO_SPEAK / 1–2 句 + 动作 / 预置文案兜底
                    （问候 kind 有自己的预置文案，不会落到「记得喝水」这种通用句）
    __init__.py     对外导出（宿主 host/integrate.py 只认这几个名字）

**默认不刷屏**（用户约束）：全局冷却 30 分钟、每日 ≤8 次、静默时段 00:30–08:00、
用户 3 分钟内有交互不开口、说话中不开口；``NO_SPEAK`` 不消耗冷却。

**问候（2026-11-28 用户拍板，默认启用）**：只加「启动问候 + 回座问候」；午间/下午窗口、
water/sedentary 触发条件保持不变。两条问候同样走上面的全局闸门，不绕过冷却/日上限/交互抑制。
"""

from __future__ import annotations

from .generator import (
    DEFAULT_FALLBACKS,
    ProactiveGenerator,
    ProactiveLine,
    banned_from_snapshot,
    build_recent_context,
    build_relationship_context,
)
from .rules import (
    BUILTIN_RULE_IDS,
    BUILTIN_RULES,
    GREETING_KINDS,
    PROACTIVE_KIND_EMOTIONS,
    Rule,
    RuleError,
    emotion_for_cue,
    format_hhmm,
    greeting_kind,
    in_time_window,
    is_greeting_rule,
    load_rules,
    parse_hhmm,
    parse_rules,
)
from .scheduler import (
    NO_SPEAK_COOLDOWN_MIN,
    NO_SPEAK_RETRY_MIN,
    ProactiveCue,
    Scheduler,
    build_scheduler,
)

__all__ = [
    "BUILTIN_RULES", "BUILTIN_RULE_IDS", "Rule", "RuleError", "parse_rules", "load_rules",
    "parse_hhmm", "format_hhmm", "in_time_window",
    "GREETING_KINDS", "PROACTIVE_KIND_EMOTIONS", "emotion_for_cue", "greeting_kind", "is_greeting_rule",
    "Scheduler", "ProactiveCue", "build_scheduler",
    "NO_SPEAK_COOLDOWN_MIN", "NO_SPEAK_RETRY_MIN",
    "ProactiveGenerator", "ProactiveLine", "DEFAULT_FALLBACKS",
    "build_recent_context", "build_relationship_context", "banned_from_snapshot",
]
