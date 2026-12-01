"""本地规则调度：15s tick、**零 token**（M4 · D-049）。

闸门顺序（与 ``ARCHITECTURE.md`` §9.3 一致；全部本地计算，命中才交给 generator 调 1 次模型）::

    proactive.enabled
      → 事件信号观测（启动时间 / 在场-离开状态机，纯本地；2026-11-28 问候）
      → 说话中（speaking）静默
      → 用户最近 suppress_after_interaction_min 分钟有交互 → 静默
      → 静默时段 quiet_hours（late_night 规则可豁免：规则 + 全局配置都为真才豁免）
      → 冷却桶（2026-11-28 lead1 §4③：**两桶解耦**）
        · 普通规则 → global_cooldown_min（当前状态 coding/work 时 ×2，语义不变）
        · 事件型问候 → greeting_cooldown_min（默认 0 = 关闭；不占/不吃全局冷却）
      → 规则条件（状态 / 连续活跃时长 / 时段 / 星期 / active_window）
        · kind=startup：启动延迟是否到点（首 tick 永不触发；quiet_hours 内启动 → 不触发、不补发）
        · kind=return ：是否刚发生「离开 ≥absence_min 后回来」事件
      → 每日总上限 per_day_cap（**所有**开口都计入，问候不例外）
      → 规则级：单会话上限 max_per_session（P0-6；0=不限，按「一次在场」计）
                 每日上限 daily / 冷却 cooldown_min / 间隔 interval_min
      → 产出 ProactiveCue

**事件型问候（2026-11-28 用户拍板：只加「启动问候 + 回座问候」，默认启用）**

* ``startup``：本进程第一次 tick 只记录启动时刻（**首 tick 不触发**，UI/窗口刚建）；
  ``proactive.startup_greeting.delay_s`` 秒后到点。若**启动时刻**落在 quiet_hours →
  该进程永不触发（不补发）；到点后 ``window_min`` 分钟内被闸门挡住就作废（也不补发）。
  每进程至多一次。
* ``return``：用 senses 快照的 ``state``/``idle_s`` 判「离开 → 回来」：
  ``state=away`` 或 ``idle_s ≥ away_idle_s`` = 离开；``state ∈ 活跃类`` 且
  ``idle_s < present_idle_s`` = 在场。离开时长 ≥ ``absence_min`` 后首次在场 →
  latch 一个回座事件，``window_min`` 分钟内首次规则命中即说一句；每事件一次；
  启动后 ``min_after_startup_min``（默认 5min）内不做回座问候（防连发）。
  没有 senses 信号时退化为「距上次交互 ≥absence_min 的首个新交互」（会被
  3 分钟交互抑制延后）。两条问候都**不绕过**每日上限 / 交互抑制 / 静默时段；
  **不占普通规则的全局冷却**（独立桶，见上）。

**NO_SPEAK 协议**（验收 5）：模型返回 ``NO_SPEAK`` → 本次静默、**不消耗冷却**；
连续 3 次 → 该规则冷却 30 分钟。为了不把「不耗冷却」变成 token 反弹，另加一条**本地**
重试闸门：同一规则 NO_SPEAK 后 10 分钟内不再触发（依然零 token）。

**单会话上限（P0-6）**：``Rule.max_per_session`` 限制同一规则在一次「会话」里最多开口几次，
防止同一类提醒（尤其 water）反复播报。会话边界 = 用户离开后回来（senses 的 away→present，
复用现有问候状态机）或跨天；因此 water 在一次连续在场里只说一次，离开再回来才会重置。
``max_per_session=0``（旧规则文件省略该键时）表示不限制，保持向后兼容。
事件型问候（startup/return）已有「每进程/每事件一次」状态机，不参与本闸门计数。

计数都在内存里（host 重启清零；M4 MVP 取舍，见 ``docs/progress-S5.md``）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from host.senses.classifier import ACTIVE_STATES, state_label

from .rules import (
    GREETING_KINDS,
    Rule,
    format_hhmm,
    greeting_kind,
    in_time_window,
    load_rules,
    parse_hhmm,
    window_text,
)

log = logging.getLogger("proactive.scheduler")

__all__ = ["ProactiveCue", "Scheduler", "NO_SPEAK_COOLDOWN_MIN", "NO_SPEAK_RETRY_MIN"]

#: 连续 N 次 NO_SPEAK → 该规则冷却多久（设计 D-049 §4：30 分钟）
NO_SPEAK_COOLDOWN_MIN = 30.0
#: 同一规则 NO_SPEAK/失败后的本地重试闸门（零 token；防 15s tick 反复打模型）
NO_SPEAK_RETRY_MIN = 10.0
#: 连续 NO_SPEAK 次数阈值
NO_SPEAK_STREAK_LIMIT = 3
#: coding/work 状态下全局冷却乘子（验收 3：coding 冷却 ×2）
STATE_COOLDOWN_MULTIPLIER = {"coding": 2.0, "work": 2.0}
#: 默认静默时段（与 shared/config.py 的 proactive.quiet_hours 一致）
DEFAULT_QUIET_HOURS = ("00:30", "08:00")

# ---- 问候（2026-11-28）默认值：与 shared/config.py 的 proactive.*_greeting 一致 ----
#: 启动后延迟多少秒问候（用户口径 20–40s，取中值）
DEFAULT_STARTUP_DELAY_S = 30.0
#: 启动问候到点后的有效窗口（分钟）；窗口内被闸门挡住也不补发
DEFAULT_STARTUP_WINDOW_MIN = 10.0
#: 连续离开多久（分钟）算「离开过」
DEFAULT_RETURN_ABSENCE_MIN = 30.0
#: 回座事件 latch 后的有效窗口（分钟；>suppress 3min + tick 15s）
DEFAULT_RETURN_WINDOW_MIN = 15.0
#: idle_s ≥ 该值 → 离开（对齐 senses classifier 的 away_after_s=900）
DEFAULT_RETURN_AWAY_IDLE_S = 900.0
#: idle_s < 该值且状态活跃 → 在场 / 回来
DEFAULT_RETURN_PRESENT_IDLE_S = 120.0
#: 问候独立冷却桶默认值（分钟）：0 = 完全不设问候级冷却（仍受 per_day_cap/交互抑制/静默/规则
#: interval 约束）；与 global_cooldown_min 解耦，事件型问候**不占**也不吃普通规则的全局冷却。
DEFAULT_GREETING_COOLDOWN_MIN = 0.0
#: 启动后多少分钟内不做「回座问候」（lead1 §4④：启动后 <5min 回来不连发两次问候）
DEFAULT_RETURN_MIN_AFTER_STARTUP_MIN = 5.0


@dataclass
class ProactiveCue:
    """一次规则命中的「待生成」提示（还没花 token）。"""

    rule_id: str
    kind: str
    tone: str
    urgency: str
    reason: str
    snapshot: Dict[str, Any]
    created_at: datetime

    def brief(self) -> str:
        return "rule=%s urgency=%s state=%s reason=%s" % (
            self.rule_id, self.urgency,
            state_label(str(self.snapshot.get("state") or "unknown")), self.reason)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id, "kind": self.kind, "tone": self.tone,
            "urgency": self.urgency, "reason": self.reason,
            "created_at": self.created_at.isoformat(timespec="seconds"),
            "snapshot": dict(self.snapshot or {}),
        }


@dataclass
class _RuleState:
    """某条规则的运行计数（内存）。"""

    last_spoke_at: Optional[datetime] = None
    cooldown_until: Optional[datetime] = None
    no_speak_streak: int = 0
    no_speak_last_at: Optional[datetime] = None
    count_today: int = 0
    session_count: int = 0                              # P0-6：本次会话已开口次数


class Scheduler:
    """把规则 + 快照 + 计数变成 ``ProactiveCue``（纯本地，不碰网络/模型）。"""

    def __init__(
        self,
        rules: Sequence[Rule],
        cfg: Any = None,
        *,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.rules: List[Rule] = list(rules)
        self._clock = clock or datetime.now
        self.enabled = self._cfg_bool(cfg, "proactive.enabled", True)
        quiet = self._cfg_get(cfg, "proactive.quiet_hours", list(DEFAULT_QUIET_HOURS))
        self.quiet_hours = self._parse_quiet(quiet)
        self.global_cooldown_min = max(
            1.0, self._cfg_float(cfg, "proactive.global_cooldown_min", 30.0))
        self.per_day_cap = max(1, self._cfg_int(cfg, "proactive.per_day_cap", 8))
        self.suppress_after_interaction_min = max(
            0.0, self._cfg_float(cfg, "proactive.suppress_after_interaction_min", 3.0))
        self.late_night_exempt = self._cfg_bool(cfg, "proactive.late_night_exempt", True)
        # 2026-11-28（lead1 §4③）：事件型问候用**独立冷却桶**，不占也不吃
        # global_cooldown_min（否则 startup 在 coding/work ×2 下会把首次 water 从 45min
        # 推迟到 ~60min）；0 = 问候级冷却关闭（仍受日上限/交互抑制/静默/规则 interval）。
        self.greeting_cooldown_min = max(
            0.0, self._cfg_float(cfg, "proactive.greeting_cooldown_min",
                                 DEFAULT_GREETING_COOLDOWN_MIN))

        # ---- 问候配置（2026-11-28）：default 值即生效，config.json 缺键不影响 ----
        sg = self._cfg_group(cfg, "proactive.startup_greeting")
        self.startup_enabled = self._as_bool(sg.get("enabled"), True)
        self.startup_delay_s = max(
            0.0, self._as_float(sg.get("delay_s"), DEFAULT_STARTUP_DELAY_S))
        self.startup_window_min = max(
            1.0, self._as_float(sg.get("window_min"), DEFAULT_STARTUP_WINDOW_MIN))
        rg = self._cfg_group(cfg, "proactive.return_greeting")
        self.return_enabled = self._as_bool(rg.get("enabled"), True)
        self.return_absence_min = max(
            1.0, self._as_float(rg.get("absence_min"), DEFAULT_RETURN_ABSENCE_MIN))
        self.return_window_min = max(
            1.0, self._as_float(rg.get("window_min"), DEFAULT_RETURN_WINDOW_MIN))
        self.return_away_idle_s = max(
            60.0, self._as_float(rg.get("away_idle_s"), DEFAULT_RETURN_AWAY_IDLE_S))
        self.return_present_idle_s = max(
            1.0, self._as_float(rg.get("present_idle_s"), DEFAULT_RETURN_PRESENT_IDLE_S))
        self.return_min_after_startup_min = max(
            0.0, self._as_float(rg.get("min_after_startup_min"),
                                DEFAULT_RETURN_MIN_AFTER_STARTUP_MIN))

        # 运行态（内存）
        self._rule_state: Dict[str, _RuleState] = {rule.id: _RuleState() for rule in self.rules}
        self._day: Optional[date] = None
        self._spoke_today = 0
        self._session_epoch = 0                              # P0-6：会话代际（离开-回来/跨天 +1）
        self._last_spoke_at: Optional[datetime] = None      # 任意开口（status/观测用）
        self._last_non_greeting_spoke_at: Optional[datetime] = None   # 普通规则全局冷却桶
        self._last_greeting_spoke_at: Optional[datetime] = None       # 问候独立冷却桶
        self._last_attempt_at: Optional[datetime] = None
        self._pending: Optional[ProactiveCue] = None
        self._last_skip_reason = "init"
        self.trigger_count = 0
        self.no_speak_count = 0
        self.last_outcome = ""
        self._last_cue: Optional[ProactiveCue] = None

        # ---- 问候运行态（全内存；host 重启 = 新一轮启动问候/离开判定）----
        # startup：第一次 tick 记录启动时刻；delay 到点 + window 内有效；每进程至多一次。
        self._startup_at: Optional[datetime] = None
        self._startup_due_at: Optional[datetime] = None
        self._startup_fired = False
        self._startup_cancelled = False
        self._startup_cancel_reason = ""
        # return：在场/离开状态机 + 回座事件 latch。
        self._presence: Optional[bool] = None          # True=在场 / False=离开 / None=未知
        self._presence_known = False                   # 本次进程是否拿到过可靠的 senses 信号
        self._absent_since: Optional[datetime] = None
        self._last_away_idle_s = 0.0
        self._last_present_at: Optional[datetime] = None
        self._return_event_at: Optional[datetime] = None
        self._return_event_source = ""
        self._return_absence_s = 0.0
        self._last_return_absence_min: Optional[float] = None
        # 交互信号（无 senses 时的回座兜底）：上一 tick 看到的 interaction_age_s。
        self._last_interaction_age_s: Optional[float] = None

    # -- 配置读取（坏配置按默认，不抛）-------------------------------------
    @staticmethod
    def _cfg_get(cfg: Any, key: str, default: Any) -> Any:
        if cfg is None:
            return default
        try:
            value = cfg.get(key, default)
            return default if value is None else value
        except Exception:                                        # noqa: BLE001
            return default

    @classmethod
    def _cfg_bool(cls, cfg: Any, key: str, default: bool) -> bool:
        value = cls._cfg_get(cfg, key, default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")

    @classmethod
    def _cfg_int(cls, cfg: Any, key: str, default: int) -> int:
        try:
            return int(cls._cfg_get(cfg, key, default))
        except (TypeError, ValueError):
            return int(default)

    @classmethod
    def _cfg_float(cls, cfg: Any, key: str, default: float) -> float:
        try:
            return float(cls._cfg_get(cfg, key, default))
        except (TypeError, ValueError):
            return float(default)

    @classmethod
    def _cfg_group(cls, cfg: Any, key: str) -> Dict[str, Any]:
        """读一个配置分组（``{"enabled":…, "delay_s":…}``）；坏值/缺键 → 空 dict（用默认）。"""
        value = cls._cfg_get(cfg, key, {})
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _as_bool(value: Any, default: bool) -> bool:
        if value is None:
            return bool(default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")

    @staticmethod
    def _as_float(value: Any, default: float) -> float:
        if value is None:
            return float(default)
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    @staticmethod
    def _parse_quiet(value: Any) -> Optional[Tuple[int, int]]:
        try:
            start, end = parse_hhmm(value[0]), parse_hhmm(value[1])
        except (TypeError, IndexError, KeyError):
            return (parse_hhmm(DEFAULT_QUIET_HOURS[0]), parse_hhmm(DEFAULT_QUIET_HOURS[1]))
        if start is None or end is None:
            return (parse_hhmm(DEFAULT_QUIET_HOURS[0]), parse_hhmm(DEFAULT_QUIET_HOURS[1]))
        return int(start), int(end)

    @property
    def last_skip_reason(self) -> str:
        return self._last_skip_reason

    @property
    def pending(self) -> Optional[ProactiveCue]:
        return self._pending

    # -- 主判定：15s tick ---------------------------------------------------
    def tick(
        self,
        snapshot: Optional[Dict[str, Any]] = None,
        *,
        interaction_age_s: Optional[float] = None,
        speaking: bool = False,
        now: Optional[datetime] = None,
    ) -> Optional[ProactiveCue]:
        """本地判定一次；命中返回 cue（并置 pending），否则返回 ``None`` 并记 skip 原因。"""
        current = now or self._clock()
        if isinstance(current, (int, float)):
            current = datetime.fromtimestamp(float(current))

        if not self.enabled:
            return self._skip("disabled")
        # 事件信号观测先于所有闸门：离开/在场状态机与启动计时不能因为「说话中/交互抑制」停摆。
        self._roll_day(current)
        snap = dict(snapshot or {})
        self._observe_greeting_signals(snap, interaction_age_s, current)

        if self._pending is not None:
            return self._skip("pending")
        if speaking:
            return self._skip("speaking")
        suppress_s = max(0.0, self.suppress_after_interaction_min) * 60.0
        if interaction_age_s is not None and 0 <= float(interaction_age_s) < suppress_s:
            return self._skip("conversation_active(%.0fs<%.0fs)"
                              % (float(interaction_age_s), suppress_s))

        state = str(snap.get("state") or "unknown")
        minutes = current.hour * 60 + current.minute
        quiet = self._in_quiet(minutes)

        # 每日总上限（**所有**主动开口都计入，问候不例外；2026-11-28 解耦只针对冷却桶）
        if self._spoke_today >= self.per_day_cap:
            return self._skip("daily_cap(%d/%d)" % (self._spoke_today, self.per_day_cap))

        reasons: List[str] = []
        day_key = current.weekday()
        for rule in self.rules:
            ok, reason = self._rule_can_fire(
                rule, snap=snap, state=state, active_min=float(snap.get("active_min") or 0.0),
                minutes=minutes, day_key=day_key, quiet=quiet, now=current,
            )
            if not ok:
                reasons.append("%s:%s" % (rule.id, reason))
                continue
            cue = ProactiveCue(
                rule_id=rule.id, kind=rule.kind, tone=rule.tone, urgency=rule.urgency,
                reason=self._cue_reason(rule, snap=snap, state=state,
                                        active_min=float(snap.get("active_min") or 0.0),
                                        now=current),
                snapshot=snap, created_at=current,
            )
            self._pending = cue
            self._last_cue = cue
            self._last_attempt_at = current
            self._consume_greeting_event(rule)
            self.trigger_count += 1
            self._skip("fired")
            log.info("[proactive] cue 命中 %s（本次生成会调 1 次 aux 模型，上下文≤1200 字）",
                     cue.brief())
            return cue
        self._skip("no_rule_matched[%s]" % (";".join(reasons[:4]) if reasons else "无规则"))
        return None

    def _rule_can_fire(
        self,
        rule: Rule,
        *,
        snap: Dict[str, Any],
        state: str,
        active_min: float,
        minutes: int,
        day_key: int,
        quiet: bool,
        now: datetime,
    ) -> Tuple[bool, str]:
        """单条规则的全部本地闸门；返回 (可触发, 不可触发原因)。"""
        # 0) 单会话上限（P0-6）：**最先**判，保证「同类提醒本会话已说过」的 skip 原因稳定是
        #    rule_session_cap，而不会被冷却/间隔等更早的闸门盖掉。0 = 不限制（旧配置兼容）。
        #    事件型问候（startup/return）已有自己的「每进程/每事件一次」状态机，
        #    这里不重复计数，避免把 startup_done / no_return_event 等既有 skip 原因盖掉。
        rs = self._rule_state.setdefault(rule.id, _RuleState())
        session_cap = int(getattr(rule, "max_per_session", 0) or 0)
        if session_cap > 0 and greeting_kind(rule) is None and rs.session_count >= session_cap:
            return False, "rule_session_cap(%d/%d)" % (rs.session_count, session_cap)
        # 1) 静默时段（late_night 豁免：规则 + 全局都为真）
        exempt = bool(rule.late_night_exempt and self.late_night_exempt)
        if quiet and not exempt:
            return False, "quiet_hours(%s)" % window_text(*(self.quiet_hours or (None, None)))
        # 2) 冷却桶（2026-11-28 lead1 §4③）：
        #    事件型问候 → 独立 greeting 冷却桶（不占/不吃 global_cooldown_min）；
        #    普通规则 → 原 global_cooldown_min（coding/work ×2，语义不变）。
        greeting = greeting_kind(rule)
        if greeting is not None:
            cooldown_reason = self._greeting_cooldown_reason(now)
        else:
            cooldown_reason = self._global_cooldown_reason(state, now)
        if cooldown_reason:
            return False, cooldown_reason
        # 3) 事件型问候：kind 即条件（startup / return），不走 when 常规条件
        if greeting == "startup":
            ok, reason = self._can_startup(rule, now)
            if not ok:
                return False, reason
        elif greeting == "return":
            ok, reason = self._can_return(rule, now)
            if not ok:
                return False, reason
        else:
            # 3b) 状态
            if rule.states and state not in rule.states:
                return False, "state=%s∉{%s}" % (state, "/".join(rule.states))
            # 4) 连续活跃时长
            if rule.min_duration_min > 0 and active_min + 1e-6 < rule.min_duration_min:
                return False, "duration=%.0f<%dmin" % (active_min, rule.min_duration_min)
            # 5) 条件时段 when.time
            if rule.time_window and not in_time_window(minutes, *rule.time_window):
                return False, "when_time∉%s" % window_text(*rule.time_window)
            # 6) 星期
            if rule.days and day_key not in rule.days:
                return False, "day∉%s" % (rule.days,)
        # 7) 允许开口时段 active_window
        if rule.active_window and not in_time_window(minutes, *rule.active_window):
            return False, "active_window∉%s" % window_text(*rule.active_window)
        # 8) 规则级冷却/每日上限/间隔
        if rs.cooldown_until is not None and now < rs.cooldown_until:
            return False, "rule_cooldown(until %s)" % rs.cooldown_until.strftime("%H:%M")
        if rs.count_today >= rule.daily:
            return False, "rule_daily_cap(%d/%d)" % (rs.count_today, rule.daily)
        # NO_SPEAK/失败后的本地重试闸门（零 token）
        if rs.no_speak_last_at is not None:
            retry_left = NO_SPEAK_RETRY_MIN - (now - rs.no_speak_last_at).total_seconds() / 60.0
            if retry_left > 0:
                return False, "no_speak_retry(%.0fmin)" % retry_left
        if rs.last_spoke_at is not None:
            gap = (now - rs.last_spoke_at).total_seconds() / 60.0
            need = max(rule.interval_min, rule.cooldown_min)
            if gap + 1e-6 < need:
                return False, "interval(%.0f/%.0fmin)" % (gap, need)
        return True, ""

    def _global_cooldown_reason(self, state: str, now: datetime) -> Optional[str]:
        """普通规则全局冷却（既有语义：global_cooldown_min，coding/work ×2）。

        只看**普通规则/早晚安等**上次开口时间；事件型问候的开口不进这个桶。
        """
        if self._last_non_greeting_spoke_at is None:
            return None
        multiplier = float(STATE_COOLDOWN_MULTIPLIER.get(state, 1.0))
        cooldown = max(1.0, self.global_cooldown_min * multiplier)
        elapsed_min = (now - self._last_non_greeting_spoke_at).total_seconds() / 60.0
        if elapsed_min < cooldown:
            return "global_cooldown(%.0f/%.0fmin%s)" % (
                elapsed_min, cooldown, " ×2" if multiplier > 1.0 else "")
        return None

    def _greeting_cooldown_reason(self, now: datetime) -> Optional[str]:
        """事件型问候独立冷却桶（``proactive.greeting_cooldown_min``，0=关闭）。"""
        if self.greeting_cooldown_min <= 0 or self._last_greeting_spoke_at is None:
            return None
        elapsed_min = (now - self._last_greeting_spoke_at).total_seconds() / 60.0
        if elapsed_min < self.greeting_cooldown_min:
            return "greeting_cooldown(%.0f/%.0fmin)" % (
                elapsed_min, self.greeting_cooldown_min)
        return None

    def _cue_reason(self, rule: Rule, *, snap: Dict[str, Any], state: str,
                    active_min: float, now: datetime) -> str:
        greeting = greeting_kind(rule)
        if greeting == "startup":
            delay = 0.0
            if self._startup_at is not None:
                delay = max(0.0, (now - self._startup_at).total_seconds())
            return "%s 启动问候（host 启动 %.0f 秒后首次 tick；每进程一次）" % (
                now.strftime("%H:%M"), delay)
        if greeting == "return":
            return "%s 回座问候（离开约 %.0f 分钟后回来；来源=%s）" % (
                now.strftime("%H:%M"), self._return_absence_s / 60.0,
                self._return_event_source or "presence")
        late = "；深夜" if snap.get("late_night") else ""
        return "%s 状态=%s 连续活跃 %.0f 分钟%s" % (
            now.strftime("%H:%M"), state_label(state), active_min, late)

    # -- 问候事件（startup / return）---------------------------------------
    def _observe_greeting_signals(self, snap: Dict[str, Any],
                                  interaction_age_s: Optional[float],
                                  now: datetime) -> None:
        """每 tick 本地观测：记录启动时刻 / 更新在场-离开状态机 / latch 回座事件。

        **纯本地、零 token**；先于所有闸门跑，所以「说话中」「交互抑制」期间状态机也不停摆。
        """
        # 1) startup：本进程第一次 tick = 启动时刻（循环启动后立即 tick）。
        if self._startup_at is None:
            self._startup_at = now
            self._startup_due_at = now + timedelta(seconds=self.startup_delay_s)
            if self._in_quiet(now.hour * 60 + now.minute):
                # 用户口径：quiet_hours 内启动 → 本次不触发、不补发（重启一次最多一次）。
                self._startup_cancelled = True
                self._startup_cancel_reason = "quiet_hours"

        # 2) 交互信号：先更新/判断「新交互」（无 senses 时的回座兜底）。
        age: Optional[float] = None
        try:
            if interaction_age_s is not None:
                age = max(0.0, float(interaction_age_s))
        except (TypeError, ValueError):
            age = None
        new_interaction = False
        prev_age = self._last_interaction_age_s
        if age is not None:
            if prev_age is not None and age + 1.0 < prev_age:
                new_interaction = True
            self._last_interaction_age_s = age

        # 3) 在场 / 离开（senses 信号）：state=away 或 idle_s≥away_idle_s = 离开；
        #    活跃状态且 idle_s<present_idle_s = 在场；其余（idle 300–900s / unknown）= 不判定。
        state = str(snap.get("state") or "unknown").strip().lower()
        try:
            idle_s = max(0.0, float(snap.get("idle_s") or 0.0))
        except (TypeError, ValueError):
            idle_s = 0.0
        away = bool(state == "away" or idle_s >= self.return_away_idle_s)
        present = bool(state in ACTIVE_STATES and idle_s < self.return_present_idle_s)
        if away:
            self._presence = False
            self._presence_known = True
            if self._absent_since is None:
                self._absent_since = now
                log.info("[proactive] 检测到离开（state=%s idle=%.0fs）→ 开始计缺席", state, idle_s)
            self._last_away_idle_s = max(self._last_away_idle_s, idle_s)
        elif present:
            was_absent = self._presence is False or self._absent_since is not None
            self._presence = True
            self._presence_known = True
            self._last_present_at = now
            if was_absent:
                # P0-6：离开后回来 = 新会话 → 清空各规则的单会话计数
                # （water 等普通提醒可在新一次在场里再说一次；return 问候本身的 cap 也随之重置）。
                self._begin_new_session("return")
                absent_since = self._absent_since or now
                tracked_s = max(0.0, (now - absent_since).total_seconds())
                # 真实离开时长 ≈ 离开期间最后一次采样看到的 idle_s（idle 秒=距上次输入），
                # 与「从判定 away 起算」的时长取大，避免阈值差一个 away_after_s。
                absence_s = max(tracked_s, self._last_away_idle_s)
                self._absent_since = None
                self._last_away_idle_s = 0.0
                if absence_s >= self.return_absence_min * 60.0:
                    self._latch_return_event(now, absence_s, "presence")
        # 中性状态（idle 300–900s / unknown）不开始也不结束缺席判定：只累计时间。

        # 4) 兜底：没有可靠 senses 在场信号时，「距上次交互 ≥absence_min 的首个新交互」也算回座。
        if new_interaction:
            self._handle_new_interaction(now, prev_age or 0.0)

    def _handle_new_interaction(self, now: datetime, prev_age_s: float) -> None:
        """新交互观测：latch 回座事件（兜底口径），或取消已被后续交互覆盖的旧事件。"""
        has_presence_absence = self._absent_since is not None
        no_presence_signal = not self._presence_known
        if (
            prev_age_s >= self.return_absence_min * 60.0
            and (has_presence_absence or no_presence_signal)
        ):
            # 交互口径：此刻用户刚回来（首个新交互）。交互抑制会让问候延后到 3 分钟后。
            self._latch_return_event(now, prev_age_s, "interaction")
            return
        # 回座事件还挂着、用户又主动交互了一次 → 说明已经在互动，不再补「你回来啦」。
        if self._return_event_at is not None and self._return_event_at < now:
            log.info("[proactive] 回座问候作废：用户在问候发出前已主动交互")
            self._return_event_at = None
            self._return_event_source = ""
            self._return_absence_s = 0.0

    def _latch_return_event(self, now: datetime, absence_s: float, source: str) -> None:
        """latch 一个「回座」事件（window 内有效；每个事件至多换一次 cue）。"""
        if self._return_event_at is not None:
            return                                     # 已有待发事件：不叠加
        self._return_event_at = now
        self._return_event_source = source
        self._return_absence_s = max(0.0, float(absence_s))
        self._last_return_absence_min = round(self._return_absence_s / 60.0, 1)
        log.info("[proactive] 检测到回座（离开约 %.0f 分钟，来源=%s）→ 等待闸门放行",
                 self._return_absence_s / 60.0, source)

    def _can_startup(self, rule: Rule, now: datetime) -> Tuple[bool, str]:
        """启动问候条件：本进程一次、延迟到点、启动非静默、窗口未过期。

        lead1 §4①：**第一个 tick 永远不触发**（UI/窗口刚建，气泡位置/焦点会错）——
        第一次 tick 只记录启动时刻，最早从第二个 tick 起才可能开口（默认 delay 30s 时天然如此）。
        """
        if not self.startup_enabled:
            return False, "startup_disabled(config)"
        if self._startup_fired:
            return False, "startup_done"
        if self._startup_at is None or self._startup_due_at is None:
            return False, "startup_pending"
        if self._startup_cancelled:
            return False, "startup_skipped(%s)" % (self._startup_cancel_reason or "cancelled")
        if now <= self._startup_at:
            return False, "startup_first_tick"
        if now < self._startup_due_at:
            return False, "startup_delay(%.0fs)" % (
                self._startup_due_at - now).total_seconds()
        if now > self._startup_due_at + timedelta(minutes=self.startup_window_min):
            self._startup_cancelled = True
            self._startup_cancel_reason = "window_expired"
            return False, "startup_window_expired"
        return True, ""

    def _can_return(self, rule: Rule, now: datetime) -> Tuple[bool, str]:
        """回座问候条件：有待发事件且未过期；每事件一次（cue 产出即消费）。

        lead1 §4④：启动后 ``min_after_startup_min``（默认 5 分钟）内不做回座问候——
        避免「启动问候 + 回来啦」在刚启动时连发两次。
        """
        if not self.return_enabled:
            return False, "return_disabled(config)"
        if self._return_event_at is None:
            return False, "no_return_event"
        if self._startup_at is not None:
            started_min = (now - self._startup_at).total_seconds() / 60.0
            if started_min < self.return_min_after_startup_min:
                return False, "return_after_startup(%.0f/%.0fmin)" % (
                    started_min, self.return_min_after_startup_min)
        age_s = (now - self._return_event_at).total_seconds()
        if age_s < 0:
            return False, "return_event_clock_skew"
        if age_s > self.return_window_min * 60.0:
            self._return_event_at = None
            self._return_event_source = ""
            self._return_absence_s = 0.0
            return False, "return_window_expired"
        return True, ""

    def _consume_greeting_event(self, rule: Rule) -> None:
        """cue 已产出 → 消费对应问候事件（每次启动/每次离开最多问候一次）。"""
        greeting = greeting_kind(rule)
        if greeting == "startup":
            self._startup_fired = True
            log.info("[proactive] 启动问候已触发（本进程仅一次）")
        elif greeting == "return":
            self._return_event_at = None
            self._return_event_source = ""
            self._return_absence_s = 0.0

    # -- 结果记账 -----------------------------------------------------------
    def mark_result(self, cue: Optional[ProactiveCue], outcome: str,
                    *, now: Optional[datetime] = None) -> Dict[str, Any]:
        """生成结束后的本地记账（0 token）。

        * ``spoke`` / ``fallback``：消耗**对应冷却桶**（普通规则 → global_cooldown_min；
          问候 kind → 独立 greeting_cooldown_min，2026-11-28 lead1 §4③）+ 每日计数 + 规则计数；
        * ``no_speak``：不消耗冷却；同规则连续 3 次 → 该规则冷却 30 分钟；
        * ``error``：不消耗冷却，但同一规则 10 分钟内不重试（防 token 反弹）。
        """
        current = now or self._clock()
        if isinstance(current, (int, float)):
            current = datetime.fromtimestamp(float(current))
        result = {"rule_id": "", "outcome": "", "spoke": False}
        if cue is not None:
            self._pending = None
        if cue is None:
            result["outcome"] = "no_cue"
            return result
        rule_id = cue.rule_id
        normalized = str(outcome or "").strip().lower()
        result["rule_id"] = rule_id
        rs = self._rule_state.setdefault(rule_id, _RuleState())
        self._roll_day(current)

        if normalized in ("spoke", "fallback", "said", "ok"):
            self._last_spoke_at = current
            is_greeting = str(getattr(cue, "kind", "") or "").strip().lower() in GREETING_KINDS
            if is_greeting:
                # 事件型问候：只进独立问候冷却桶，**不占**普通规则的全局冷却
                self._last_greeting_spoke_at = current
            else:
                self._last_non_greeting_spoke_at = current
            self._spoke_today += 1
            rs.last_spoke_at = current
            rs.count_today += 1
            rs.session_count += 1
            rs.no_speak_streak = 0
            rs.no_speak_last_at = None
            self.last_outcome = "spoke"
            result.update({"outcome": "spoke", "spoke": True,
                           "spoke_today": self._spoke_today,
                           "per_day_cap": self.per_day_cap,
                           "cooldown_bucket": "greeting" if is_greeting else "global"})
            if is_greeting:
                log.info("[proactive] 已开口（%s，问候）→ 今日 %d/%d 次；"
                         "问候冷却桶 %.0f 分钟（不占全局冷却 %.0f 分钟）",
                         rule_id, self._spoke_today, self.per_day_cap,
                         self.greeting_cooldown_min, self.global_cooldown_min)
            else:
                log.info("[proactive] 已开口（%s）→ 今日 %d/%d 次；全局冷却 %.0f 分钟",
                         rule_id, self._spoke_today, self.per_day_cap,
                         self.global_cooldown_min)
            return result

        if normalized == "no_speak":
            self.no_speak_count += 1
            rs.no_speak_streak += 1
            rs.no_speak_last_at = current
            self.last_outcome = "no_speak"
            result.update({"outcome": "no_speak", "no_speak_streak": rs.no_speak_streak})
            if rs.no_speak_streak >= NO_SPEAK_STREAK_LIMIT:
                rs.cooldown_until = current + timedelta(minutes=NO_SPEAK_COOLDOWN_MIN)
                rs.no_speak_streak = 0
                rs.no_speak_last_at = None
                result["rule_cooldown_min"] = NO_SPEAK_COOLDOWN_MIN
                log.info("[proactive] %s 连续 %d 次 NO_SPEAK → 该规则冷却 %.0f 分钟（不消耗全局冷却）",
                         rule_id, NO_SPEAK_STREAK_LIMIT, NO_SPEAK_COOLDOWN_MIN)
            else:
                log.info("[proactive] %s NO_SPEAK → 本次静默（不消耗全局冷却；%.0f 分钟后可再试）",
                         rule_id, NO_SPEAK_RETRY_MIN)
            return result

        # error / skipped / 其它：不消耗全局冷却，但同一规则 10 分钟内不重试
        rs.no_speak_last_at = current
        self.last_outcome = normalized or "error"
        result["outcome"] = normalized or "error"
        log.info("[proactive] %s 生成结果=%s → 不消耗冷却；%.0f 分钟后可重试",
                 rule_id, normalized or "error", NO_SPEAK_RETRY_MIN)
        return result

    # -- 状态/观测 ----------------------------------------------------------
    def status(self, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        current = now or self._clock()
        if isinstance(current, (int, float)):
            current = datetime.fromtimestamp(float(current))
        self._roll_day(current)
        last_min = None
        if self._last_spoke_at is not None:
            last_min = (current - self._last_spoke_at).total_seconds() / 60.0
        greeting_min = None
        if self._last_greeting_spoke_at is not None:
            greeting_min = (current - self._last_greeting_spoke_at).total_seconds() / 60.0
        non_greeting_min = None
        if self._last_non_greeting_spoke_at is not None:
            non_greeting_min = (current - self._last_non_greeting_spoke_at).total_seconds() / 60.0
        return {
            "enabled": self.enabled,
            "rules": len(self.rules),
            "spoke_today": self._spoke_today,
            "per_day_cap": self.per_day_cap,
            "last_spoke_min_ago": None if last_min is None else round(last_min, 1),
            "trigger_count": self.trigger_count,
            "no_speak_count": self.no_speak_count,
            "global_cooldown_min": self.global_cooldown_min,
            # 2026-11-28 lead1 §4③：问候独立冷却桶（不占 global_cooldown_min）
            "greeting_cooldown_min": self.greeting_cooldown_min,
            "last_greeting_min_ago": None if greeting_min is None else round(greeting_min, 1),
            "last_non_greeting_min_ago": (
                None if non_greeting_min is None else round(non_greeting_min, 1)),
            "quiet_hours": list(self.quiet_hours) if self.quiet_hours else [],
            "last_skip_reason": self._last_skip_reason,
            "last_outcome": self.last_outcome,
            # 2026-11-28 问候观测（本地，便于日志/验收；不含隐私）
            "startup_greeting": {
                "enabled": self.startup_enabled,
                "delay_s": self.startup_delay_s,
                "fired": self._startup_fired,
                "cancelled": self._startup_cancelled,
                "cancel_reason": self._startup_cancel_reason,
            },
            "return_greeting": {
                "enabled": self.return_enabled,
                "absence_min": self.return_absence_min,
                "min_after_startup_min": self.return_min_after_startup_min,
                "pending": self._return_event_at is not None,
                "present": self._presence,
                "absent": self._absent_since is not None,
                "last_absence_min": self._last_return_absence_min,
            },
        }

    def status_line(self, *, now: Optional[datetime] = None) -> str:
        """拼进 state_block 的一行：``今日主动 2/8 次｜上一次主动 39 分钟前``。"""
        data = self.status(now=now)
        if data["last_spoke_min_ago"] is None:
            return "今日主动 %d/%d 次｜今天还没主动开口" % (
                data["spoke_today"], data["per_day_cap"])
        return "今日主动 %d/%d 次｜上一次主动 %.0f 分钟前" % (
            data["spoke_today"], data["per_day_cap"], data["last_spoke_min_ago"])

    # -- 内部 ---------------------------------------------------------------
    def _begin_new_session(self, reason: str) -> None:
        """P0-6：开启新会话 → 清空各规则的 ``session_count``（离开-回来 / 跨天）。"""
        self._session_epoch += 1
        for rs in self._rule_state.values():
            rs.session_count = 0
        log.debug("[proactive] 新会话（%s）→ 规则单会话计数清零（epoch=%d）",
                  reason, self._session_epoch)

    def _roll_day(self, current: datetime) -> None:
        day = current.date()
        if self._day == day:
            return
        self._day = day
        self._spoke_today = 0
        # P0-6：跨天也算新会话，重置单会话计数（否则 water 等会因昨天说过而今天哑掉）。
        self._session_epoch += 1
        for rs in self._rule_state.values():
            rs.count_today = 0
            rs.cooldown_until = None
            rs.session_count = 0

    def _in_quiet(self, minutes: int) -> bool:
        if not self.quiet_hours:
            return False
        return in_time_window(minutes, *self.quiet_hours)

    def _skip(self, reason: str) -> None:
        self._last_skip_reason = str(reason or "")
        return None


def build_scheduler(cfg: Any = None, *, rules: Optional[Sequence[Rule]] = None,
                    clock: Optional[Callable[[], datetime]] = None) -> Optional[Scheduler]:
    """按配置装配调度器；``proactive.enabled=false`` 返回 ``None``（完全安静）。"""
    if cfg is not None:
        try:
            if not bool(cfg.get("proactive.enabled", True)):
                return None
        except Exception:                                        # noqa: BLE001
            pass
    rule_list = list(rules) if rules is not None else load_rules(
        str(cfg.get("proactive.rules_file", "resources/proactive/rules.json")
            if cfg is not None else "resources/proactive/rules.json"))
    return Scheduler(rule_list, cfg, clock=clock)
