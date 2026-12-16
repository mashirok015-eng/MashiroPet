"""动态上下文块 + 历史窗口 + 最终 messages 装配。

四条设计（全部来自实测，不是洁癖）
----------------------------------
1. **动态块放最后一条 user 消息末尾，不塞 system**（``ARCHITECTURE.md`` §10.2 末段）。
   system 越稳定，前缀缓存命中越多；动态内容每轮都变，塞 system 就等于每轮作废缓存。
2. **顺序固定、空块跳过**。固定顺序 = 缓存稳定；空块跳过 = 不白占 token。
3. **历史按 token 截断（≈1200），成块淘汰**。逐条砍会让前缀每轮移动，缓存全废。
4. 块内只放「这一轮真的会用得到」的东西，且有上限（记忆 5+2 条、摘要 2 条、资料一段）。

P0-2（2026-12-01）：只有 1200 的**历史窗口**预算是不够的 —— ``HISTORY_FLOOR`` 保底 6 条
一旦每条都很长（实测 40×1250 字 → 留 6 条仍 4,668 tok，3.9×），窗口预算就被保底整条击穿，
而 system + 动态块本身还有几千 token 完全没人管。所以这里再加一道**总预算**
（``DEFAULT_TOTAL_BUDGET``，system + 历史 + 动态块）。

P0-3（2026-12-08）预算升级后，冲突策略按**用户拍板的优先级**重写：

1 system 指令/安全边界（不可删）> 2 核心人设（不可删）> 3 当前输入 >
4 最近 4–6 轮 > 5 记忆/事实 > 6 更早历史。

裁剪顺序 = **更早历史 → 事实/记忆块 → 压缩最近轮次**（当前输入永不裁）。
旧实现的 ``DYNAMIC_ORDER`` 先裁动态块，会把「记忆」丢在「更早历史」之前（反优先级），
现在动态块只在更早历史裁完后才动手。

``hard_limit = min(prompt_total_budget(>0), window - reserved - safety)``；
``context_window_tokens=0`` 时退回旧行为（只看 total_budget）。若
``system + core > hard_limit``（固定部分已经放不下）→ 降级为
``messages=[system, current_user]``（``minimal=True``，丢历史/记忆/事实/摘要）；
若 system 指令（不含人设）本身就超 ``hard_limit`` → 仍返回 minimal，但
``blocked=True`` / ``degraded_reason="persona_overflow"``，由 turn 层拒绝本轮**不调 LLM**。
人设（system 第一段）**任何情况下都不裁**。

四个块（标题逐字照 S4 任务卡）::

    【现在】              —— 当前时间，且只以这条为准
    【之前发生过什么】     —— 最近 N 条会话摘要
    【关于用户，你记得的】—— 关系状态 + 长期记忆
    【刚查到的资料】       —— 只放 summary，不放正文（v1 没有搜索，留口）
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .llm_client import estimate_messages_tokens, estimate_tokens
from .types import PromptBuild, Segment

log = logging.getLogger("brain.context")

DYNAMIC_ORDER: Tuple[str, ...] = ("now", "summary", "memory", "reference")

TITLE_NOW = "现在"
TITLE_SUMMARY = "之前发生过什么"
TITLE_REFERENCE = "刚查到的资料"

#: 历史窗口默认 token 预算（从 1200 放宽到 4000，减少短窗口对正常对话的提前成块淘汰；
#: 0 = 关闭小窗口预截断；运行时可在 config.json 的 brain.history_token_budget 设为 8000 或 0）。
DEFAULT_WINDOW_BUDGET = 4000
#: 单轮输入总预算（system + 历史 + 动态块）。真白人设 A+soul≈9,053 字 ≈ 4.3k tok，
#: 再留 ~1.2k 历史 + 动态块，默认 8,000 够用且不挤爆常见 32k 上下文模型。
#: 0 / 负数 = 不启用总预算（只做历史窗口，向后兼容）。
DEFAULT_TOTAL_BUDGET = 8000
#: 模型上下文窗口（P0-3）。0 = 关闭窗口约束，退回「只看总预算」旧行为。
DEFAULT_CONTEXT_WINDOW = 32768
#: 输出预留：max_tokens 之外再给回复留出的窗口份额（保守值，按模型/服务商可调）。
DEFAULT_RESERVED_OUTPUT = 1024
#: 窗口与预留之外的安全余量（估算是粗估，留一点避免卡线）。
DEFAULT_SAFETY_TOKENS = 512
#: 保底：最近这么多条**永远不丢**。宁可超一点预算，也不能让她「失忆」——
#: 一次把历史清空的表现是「刚才说什么来着」，比多花几百 token 贵得多。
#: P0-3 起：窗口内仍保底；与**总预算**冲突时以总预算为准（裁到保底以下并记原因），
#: 不再「照发且只警告」。
HISTORY_FLOOR = 6
#: 核心人设的 section 名（system_sections 里这些段算「不可删的人设」）。
CORE_SECTION_MARKERS: Tuple[str, ...] = ("人设", "persona", "soul")
DEFAULT_USER_NAME = "你"

_WEEKDAYS = "一二三四五六日"


def memory_title(user_name: str = DEFAULT_USER_NAME) -> str:
    return "关于%s，你记得的" % (str(user_name or "").strip() or DEFAULT_USER_NAME)


def day_part(hour: int) -> str:
    if hour < 5:
        return "凌晨"
    if hour < 9:
        return "早上"
    if hour < 12:
        return "上午"
    if hour < 14:
        return "中午"
    if hour < 18:
        return "下午"
    if hour < 23:
        return "晚上"
    return "深夜"


def now_text(ts: Optional[float] = None) -> str:
    """【现在】。带上「只以这条为准」，否则她会拿历史里的时间当现在（实测踩过）。"""
    t = time.localtime(time.time() if ts is None else ts)
    return (
        "%d 年 %d 月 %d 日 星期%s，现在是 %02d:%02d（%s）。\n"
        "现在的时间判断只以上面这条为准。历史消息或长期记忆里提到的"
        "晚上、凌晨、昨天等都只代表当时情境，不代表现在。"
        % (t.tm_year, t.tm_mon, t.tm_mday, _WEEKDAYS[t.tm_wday], t.tm_hour, t.tm_min, day_part(t.tm_hour))
    )


# --------------------------------------------------------------------------- #
# 动态块
# --------------------------------------------------------------------------- #
def _block_text(title: str, body: str) -> str:
    body = str(body or "").strip()
    return "【%s】\n%s" % (title, body) if body else ""


def build_dynamic_blocks(
    *,
    now: str = "",
    summary: str = "",
    memory: str = "",
    reference: str = "",
    user_name: str = DEFAULT_USER_NAME,
) -> List[Segment]:
    """按固定顺序产出非空块。空块不产生 Segment（不占 token）。"""
    mapping: Dict[str, Tuple[str, str]] = {
        "now": (TITLE_NOW, now),
        "summary": (TITLE_SUMMARY, summary),
        "memory": (memory_title(user_name), memory),
        "reference": (TITLE_REFERENCE, reference),
    }
    out: List[Segment] = []
    for name in DYNAMIC_ORDER:
        title, body = mapping[name]
        text = _block_text(title, body)
        if text:
            out.append(Segment(name="dyn:" + name, text=text, source="dynamic", dynamic=True))
    return out


def blocks_as_text(blocks: Sequence[Segment]) -> str:
    return "\n\n".join(b.text for b in blocks if b.text.strip())


# --------------------------------------------------------------------------- #
# 预算计划（P0-3）
# --------------------------------------------------------------------------- #
def _scale_tokens(tokens: int, scale: float = 1.0) -> int:
    value = max(0, int(tokens or 0))
    try:
        factor = float(scale)
    except (TypeError, ValueError):
        factor = 1.0
    if not factor or factor <= 0:
        return value
    return max(0, int(round(value * factor)))


def _scaled_est(text: str, scale: float = 1.0) -> int:
    return _scale_tokens(estimate_tokens(text), scale)


def _block_tokens(blocks: Sequence[Segment], scale: float = 1.0) -> int:
    return _scaled_est(blocks_as_text(blocks), scale)


@dataclass
class PromptBudget:
    """一次装配的预算计划（给 trace / 日志 / 测试看，不参与请求体）。

    字段全部是**校准后**的估算 token（``scale`` 为 provider usage 校准系数）：

    ``hard_limit``  min(prompt_total_budget, window - reserved - safety)
    ``system``      system 里**非人设**的指令/安全边界（不可删，优先级 1）
    ``core``        核心人设（不可删，优先级 2；system_sections 里的「人设」段）
    ``current``     当前用户输入（永不裁，优先级 3）
    ``recent``      实际保留的最近历史（不含当前输入，优先级 4）
    ``facts``       实际保留的动态块（记忆/摘要/资料/现在，优先级 5）
    ``old``         被裁掉的更早历史 token 估算（优先级 6，先裁）
    ``history``     实际保留的历史总估算（``recent + current``）
    """

    hard_limit: int = 0
    cap: int = 0
    window: int = 0
    window_limit: int = 0
    reserved_output: int = 0
    safety: int = 0
    scale: float = 1.0
    system: int = 0
    core: int = 0
    current: int = 0
    recent: int = 0
    facts: int = 0
    old: int = 0
    history: int = 0
    dynamic: int = 0
    est: int = 0
    dropped_old: int = 0
    dropped_recent: int = 0
    dropped_facts: int = 0
    minimal: bool = False
    blocked: bool = False
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "hard_limit": int(self.hard_limit),
            "cap": int(self.cap),
            "window": int(self.window),
            "window_limit": int(self.window_limit),
            "reserved_output": int(self.reserved_output),
            "safety": int(self.safety),
            "scale": round(float(self.scale), 4),
            "system": int(self.system),
            "core": int(self.core),
            "current": int(self.current),
            "recent": int(self.recent),
            "facts": int(self.facts),
            "old": int(self.old),
            "history": int(self.history),
            "dynamic": int(self.dynamic),
            "est": int(self.est),
            "dropped_old": int(self.dropped_old),
            "dropped_recent": int(self.dropped_recent),
            "dropped_facts": int(self.dropped_facts),
            "minimal": bool(self.minimal),
            "blocked": bool(self.blocked),
            "reason": str(self.reason or ""),
        }


def _is_core_section(name: Any) -> bool:
    low = str(name or "").lower()
    return any(marker in low for marker in CORE_SECTION_MARKERS)


def _split_system_tokens(
    system_text: str,
    system_sections: Sequence[Segment],
    scale: float = 1.0,
) -> Tuple[int, int]:
    """把 system 拆成 ``(非人设指令, 核心人设)``（校准后的估算）。

    - 有 section 且能认出「人设」段 → 人设段算 core，其余算 system 指令；
    - 有 section 但认不出人设段 → 全部算 system 指令（调用方明确给了结构）；
    - 完全没有 section（直接 ``assemble(system_text=...)``）→ **整段当核心人设**。
      这是保守选择：system_text 在本项目里就是「人设 + 九段」的拼接结果，
      未知结构时不能把它当成可裁的指令，否则会静默砍人设。
    """
    raw = _scaled_est(system_text, scale)
    core = 0
    has_persona = False
    for section in system_sections or ():
        if _is_core_section(getattr(section, "name", "")):
            has_persona = True
            core += estimate_tokens(getattr(section, "text", "") or "")
    if has_persona:
        return max(0, raw - _scale_tokens(core, scale)), _scale_tokens(core, scale)
    if system_sections:
        return raw, 0
    return 0, raw


# --------------------------------------------------------------------------- #
# 历史窗口
# --------------------------------------------------------------------------- #
def _row_content(row: Mapping[str, Any]) -> str:
    return str(row.get("content") or "").strip()


def _stored_action_tag(row: Mapping[str, Any]) -> str:
    """消息里存的已播动作标签（``messages.actions_json``）；没有/坏值 → ""。"""
    raw = row.get("actions_json")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return ""
    if isinstance(raw, (list, tuple)) and raw:
        return str(raw[0] or "").strip().strip("[]")
    return ""


@dataclass
class HistoryWindow:
    """一次历史窗口裁剪的结果（``build_history`` 的可解释版，装配层据此写原因）。"""

    messages: List[Dict[str, str]]
    tokens: int
    degraded: bool = False
    floor_conflict: bool = False
    dropped: int = 0
    budget: int = 0
    reason: str = ""


def _window_rows(
    rows: Sequence[Mapping[str, Any]],
    budget: int,
    *,
    tag_resolver: Optional[Callable[[str], str]] = None,
    log_floor: bool = True,
    scale: float = 1.0,
) -> HistoryWindow:
    msgs: List[Dict[str, str]] = []
    for row in rows or ():
        content = _row_content(row)
        if not content:
            continue
        role = "assistant" if str(row.get("role")) == "assistant" else "user"
        if role == "assistant":
            tag = _stored_action_tag(row)
            if not tag and callable(tag_resolver):
                tag = str(tag_resolver(content) or "").strip()
            if tag:
                content = content + "[" + tag.strip("[]") + "]"
        msgs.append({"role": role, "content": content})

    total = _scale_tokens(estimate_messages_tokens(msgs), scale)
    degraded = False
    dropped = 0
    if budget and budget > 0 and total > budget:
        # 成块淘汰：一次丢 10 条（或丢到保底线为止），别逐条砍
        step = 10
        while msgs and total > budget and len(msgs) > HISTORY_FLOOR:
            drop_count = min(step, len(msgs) - HISTORY_FLOOR)
            drop = msgs[:drop_count]
            msgs = msgs[drop_count:]
            total -= _scale_tokens(estimate_messages_tokens(drop), scale)
            dropped += drop_count
            degraded = True

    floor_conflict = bool(budget and budget > 0 and total > budget and len(msgs) <= HISTORY_FLOOR)
    reason = ""
    if floor_conflict:
        reason = (
            "history_floor: 历史窗口预算 %d tok 与保底冲突（保留 %d 条 / 约 %d tok%s）"
            % (int(budget), len(msgs), total,
               "，超 %.1f×" % (total / float(budget)) if budget else "")
        )
        if log_floor:
            log.warning("%s —— 窗口内保底；若总预算冲突，由 assemble 以总预算为准（P0-3）", reason)
    return HistoryWindow(
        messages=msgs, tokens=total, degraded=degraded,
        floor_conflict=floor_conflict, dropped=dropped, budget=int(budget or 0),
        reason=reason,
    )


def build_history(
    rows: Sequence[Mapping[str, Any]],
    budget: int = DEFAULT_WINDOW_BUDGET,
    *,
    tag_resolver: Optional[Callable[[str], str]] = None,
) -> Tuple[List[Dict[str, str]], int, bool]:
    """DB 行 → chat messages，按 token 预算成块截断。

    返回 ``(messages, est_tokens, degraded)``。桌面端是 1:1 对话，
    **不加发言人前缀**（群里才需要，前缀是实打实的 token）。

    ``tag_resolver``（2026-11-20 真机修复）：历史里的 assistant 回复**补上动作标签**。
    原因：模型会强烈模仿上下文格式 —— 历史全是不带 ``[tag]`` 的回复时，system 的
    「必须加标签」会被完全压过去（真实历史副本实测：空历史出标签、真实历史 100% 不出）。
    优先用消息里存的 ``actions_json``；没有就用 ``tag_resolver(content)`` 确定性补一个。

    P0-2：保底线（``HISTORY_FLOOR``）与 ``budget`` 冲突时**保底优先**，但会打
    ``brain.context`` WARNING 说明「保留几条 / 多少 tok / 超几倍」；总预算在
    :func:`assemble` 里再兜一层。
    """
    window = _window_rows(rows, budget, tag_resolver=tag_resolver, log_floor=True)
    return window.messages, window.tokens, window.degraded


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
@dataclass
class AssembledPrompt(PromptBuild):
    history_tokens: int = 0
    window_budget: int = DEFAULT_WINDOW_BUDGET
    total_budget: int = DEFAULT_TOTAL_BUDGET
    system_tokens: int = 0
    dynamic_tokens: int = 0
    dynamic_dropped: int = 0
    degrade_reason: str = ""
    #: P0-3 预算计划（hard_limit / system / core / current / recent / facts / old…）。
    budget_plan: Dict[str, Any] = field(default_factory=dict)
    #: 固定部分（system 指令 + 人设）已超过硬上限 → 只发 [system, 当前输入]。
    minimal: bool = False
    #: system 指令（不含人设）本身就超过硬上限 → turn 层拒绝本轮，**不调 LLM**。
    blocked: bool = False
    #: 未乘校准系数的估算（usage 校准用的分母，不能拿已放大的 est 去除）。
    base_input_tokens: int = 0

    def trace_segments(self) -> List[Dict[str, Any]]:
        """段列表 + 一条 ``budget_plan``（借 ``segments_json`` 落 trace，不改 DB schema）。"""
        items = [s.to_trace() for s in self.segments]
        if self.budget_plan:
            items.append({
                "name": "budget_plan",
                "source": "context_blocks",
                "chars": 0,
                "minimal": bool(self.minimal),
                "blocked": bool(self.blocked),
                "budget_plan": dict(self.budget_plan),
            })
        return items


def _trim_dynamic(
    blocks: Sequence[Segment], room: int, scale: float = 1.0
) -> Tuple[List[Segment], int, int]:
    """按优先级保留动态块**前缀**：放不下的从末段开始整段丢（不做「跳过中间」）。"""
    kept: List[Segment] = []
    for index, block in enumerate(blocks):
        candidate = kept + [block]
        if _block_tokens(candidate, scale) <= room:
            kept = candidate
        else:
            return kept, _block_tokens(kept, scale), len(blocks) - index
    return kept, _block_tokens(kept, scale), 0


def _split_current(
    messages: Sequence[Dict[str, str]],
) -> Tuple[List[Dict[str, str]], Optional[Dict[str, str]]]:
    """把「当前输入」从历史里分出来（调用方已先把本轮用户消息落库 → 它在最后一条）。

    最后一条不是 user（主动开口等）时没有当前输入，全部按历史处理。
    """
    pool = [dict(msg) for msg in messages]
    if pool and pool[-1].get("role") == "user":
        return pool[:-1], pool[-1]
    return pool, None


def assemble(
    *,
    system_text: str,
    system_sections: Sequence[Segment] = (),
    dynamic: List[Segment] = (),
    history_rows: Sequence[Mapping[str, Any]] = (),
    window_budget: int = DEFAULT_WINDOW_BUDGET,
    history_tag_resolver: Optional[Callable[[str], str]] = None,
    total_budget: Optional[int] = None,
    context_window_tokens: int = 0,
    reserved_output_tokens: int = DEFAULT_RESERVED_OUTPUT,
    budget_safety_tokens: int = DEFAULT_SAFETY_TOKENS,
    estimate_scale: float = 1.0,
) -> AssembledPrompt:
    """最终 messages = [system] + 历史 + （动态块追加到最后一条 user）。

    ``total_budget``（P0-2）：system + 历史 + 动态块的单轮总预算；``None`` 用
    :data:`DEFAULT_TOTAL_BUDGET`，``<=0`` 关闭总预算（只做历史窗口，向后兼容）。

    P0-3 预算升级：

    * ``hard_limit = min(total_budget(>0), window - reserved - safety)``；
      ``context_window_tokens=0`` 时退回旧行为（只看 total_budget）。
    * ``estimate_scale``：provider usage 校准系数（只影响预算，不改 prompt 文本）。
    * 裁剪顺序 **更早历史 → 事实/记忆块 → 压缩最近轮次**；当前输入永不裁。
    * 固定部分（system 指令 + 核心人设）> 硬上限 → ``minimal=True``，只发
      ``[system, 当前输入]``；system 指令本身超限 → 额外 ``blocked=True``。
    * 保底 ``HISTORY_FLOOR`` 仍守，但**总预算与保底冲突时以总预算为准**（裁到保底
      以下并在 ``degrade_reason`` / WARNING 写清），不再「照发且只警告」。
    """
    try:
        scale = float(estimate_scale)
    except (TypeError, ValueError):
        scale = 1.0
    if not scale or scale <= 0:
        scale = 1.0

    cap = DEFAULT_TOTAL_BUDGET if total_budget is None else int(total_budget)
    cap = max(0, cap)
    window = max(0, int(context_window_tokens or 0))
    reserved = max(0, int(reserved_output_tokens or 0))
    safety = max(0, int(budget_safety_tokens or 0))
    window_limit = max(1, window - reserved - safety) if window > 0 else 0
    if window_limit and cap > 0:
        hard_limit = min(cap, window_limit)
    elif window_limit:
        hard_limit = window_limit
    else:
        hard_limit = cap

    system_instruction_tokens, core_tokens = _split_system_tokens(
        system_text, system_sections, scale)
    fixed_tokens = system_instruction_tokens + core_tokens
    base_system_tokens = estimate_tokens(system_text)

    win = _window_rows(history_rows, window_budget,
                       tag_resolver=history_tag_resolver, log_floor=False, scale=scale)
    pool, current_message = _split_current(win.messages)
    current_tokens = (
        _scale_tokens(estimate_messages_tokens([current_message]), scale)
        if current_message else 0
    )
    base_current_tokens = (
        estimate_messages_tokens([current_message]) if current_message else 0
    )

    dynamic_all = list(dynamic or ())
    dynamic_blocks = list(dynamic_all)
    dynamic_tokens = _block_tokens(dynamic_blocks, scale)

    old_dropped_tokens = 0
    old_dropped_count = 0
    recent_dropped_count = 0
    dynamic_dropped = 0

    # ---- 固定部分已经放不下：降级为「仅人设 + 当前输入」 --------------------
    if hard_limit > 0 and fixed_tokens > hard_limit:
        blocked = system_instruction_tokens > hard_limit
        if blocked:
            detail = (
                "system 指令 %d tok 已超硬上限 %d tok（system 总 %d tok；本轮不调用模型）"
                % (system_instruction_tokens, hard_limit, fixed_tokens)
            )
            reason = "persona_overflow"
        else:
            detail = (
                "system 指令 %d + 核心人设 %d = %d tok > 硬上限 %d tok"
                "（丢历史/记忆/事实/摘要，仅保留 system + 当前输入）"
                % (system_instruction_tokens, core_tokens, fixed_tokens, hard_limit)
            )
            reason = "minimal"
        old_dropped_tokens = _scale_tokens(estimate_messages_tokens(pool), scale)
        old_dropped_count = len(pool)
        dynamic_dropped = len(dynamic_all)
        est = fixed_tokens + current_tokens
        messages: List[Dict[str, str]] = [{"role": "system", "content": system_text}]
        if current_message:
            messages.append(dict(current_message))
        plan = PromptBudget(
            hard_limit=hard_limit, cap=cap, window=window, window_limit=window_limit,
            reserved_output=reserved, safety=safety, scale=scale,
            system=system_instruction_tokens, core=core_tokens,
            current=current_tokens, recent=0, facts=0, old=old_dropped_tokens,
            history=current_tokens, dynamic=0, est=est,
            dropped_old=old_dropped_count, dropped_recent=0,
            dropped_facts=dynamic_dropped, minimal=True, blocked=blocked,
            reason=reason,
        )
        log.warning("上下文降级（%s）：%s", reason, detail)
        return AssembledPrompt(
            messages=messages,
            segments=list(system_sections),
            est_input_tokens=est,
            degraded=True,
            history_tokens=current_tokens,
            window_budget=window_budget,
            total_budget=cap,
            system_tokens=fixed_tokens,
            dynamic_tokens=0,
            dynamic_dropped=dynamic_dropped,
            degrade_reason=reason,
            budget_plan=plan.as_dict(),
            minimal=True,
            blocked=blocked,
            base_input_tokens=base_system_tokens + base_current_tokens,
        )

    # ---- 固定部分放得下（但当前输入可能自己就超限）：正常裁剪 --------------
    reasons: List[str] = []
    kept_pool = list(pool)
    keep_recent = min(HISTORY_FLOOR, len(kept_pool) + (1 if current_message else 0))
    pool_keep = max(0, keep_recent - (1 if current_message else 0))
    pool_keep = min(len(kept_pool), pool_keep)

    def pool_tokens(items: Sequence[Dict[str, str]]) -> int:
        return _scale_tokens(estimate_messages_tokens(items), scale)

    def over_limit() -> bool:
        if hard_limit <= 0:
            return False
        return (fixed_tokens + current_tokens + pool_tokens(kept_pool) + dynamic_tokens
                > hard_limit)

    # ① 先丢更早历史（保底 6 条以内先不动）
    if over_limit():
        while len(kept_pool) > pool_keep and over_limit():
            dropped = kept_pool.pop(0)
            old_dropped_count += 1
            old_dropped_tokens += pool_tokens([dropped])
        if old_dropped_count:
            reason = "history_dropped: 丢弃 %d 条更早历史（约 %d tok），保留最近 %d 条" % (
                old_dropped_count, old_dropped_tokens, len(kept_pool) + (1 if current_message else 0))
            reasons.append(reason)
            log.info("%s（总预算 %d tok）", reason, hard_limit)

    # ② 再丢事实/记忆块（动态块从末段整段丢；【现在】尽量最后才丢）
    if over_limit():
        room = max(0, hard_limit - fixed_tokens - current_tokens - pool_tokens(kept_pool))
        dynamic_blocks, dynamic_tokens, dynamic_dropped = _trim_dynamic(
            dynamic_blocks, room, scale)
        if dynamic_dropped:
            reason = "dynamic_dropped: 丢弃 %d/%d 段事实/记忆块（总预算 %d tok）" % (
                dynamic_dropped, len(dynamic_all), hard_limit)
            reasons.append(reason)
            log.info("%s", reason)

    # ③ 最后才压缩最近轮次（保底与总预算冲突 → 以总预算为准，不再照发）
    if over_limit():
        while kept_pool and over_limit():
            kept_pool.pop(0)
            recent_dropped_count += 1
        if recent_dropped_count:
            reason = (
                "total_floor_conflict: 总预算 %d tok 与最近 %d 条保底冲突"
                "（实际保留 %d 条 / 约 %d tok），以总预算为准"
                % (hard_limit, keep_recent, len(kept_pool) + (1 if current_message else 0),
                   pool_tokens(kept_pool) + current_tokens)
            )
            reasons.append(reason)
            log.warning("%s", reason)

    kept_history = list(kept_pool)
    if current_message:
        kept_history.append(dict(current_message))
    history_tokens = pool_tokens(kept_pool) + current_tokens
    dynamic_tokens = _block_tokens(dynamic_blocks, scale)
    est = fixed_tokens + history_tokens + dynamic_tokens

    if hard_limit > 0 and est > hard_limit:
        # 只剩「当前输入永不裁」能解释（固定部分在函数开头已判过）。
        reason = (
            "total_budget_overflow: system %d + 历史 %d + 动态 %d = %d tok > 硬上限 %d tok"
            "（当前输入永不裁，已尽量丢历史/事实）"
            % (fixed_tokens, history_tokens, dynamic_tokens, est, hard_limit)
        )
        reasons.append(reason)
        log.warning("%s", reason)
    elif win.floor_conflict:
        log.info("总预算内让步：%s", win.reason)

    # 32k 窗口模式下若最终总预算完全装得下（est <= hard_limit），小窗口撞到 HISTORY_FLOOR
    # 只是正常让步，不作为降级失败标为 degraded；context_window_tokens=0 旧模式或总预算仍超限时保留。
    if win.floor_conflict and (window <= 0 or hard_limit <= 0 or est > hard_limit):
        reasons.insert(0, win.reason)

    dyn_text = blocks_as_text(dynamic_blocks)
    messages = [{"role": "system", "content": system_text}]
    messages.extend(kept_history)

    if dyn_text:
        if messages and messages[-1].get("role") == "user":
            messages[-1] = {
                "role": "user",
                "content": messages[-1]["content"] + "\n\n" + dyn_text,
            }
        else:
            # 没有待回的 user 消息（主动开口等场景）才单独起一条
            messages.append({"role": "user", "content": dyn_text})

    base_history_tokens = estimate_messages_tokens(kept_pool) + base_current_tokens
    base_input_tokens = (base_system_tokens + base_history_tokens
                         + estimate_tokens(blocks_as_text(dynamic_blocks)))
    plan = PromptBudget(
        hard_limit=hard_limit, cap=cap, window=window, window_limit=window_limit,
        reserved_output=reserved, safety=safety, scale=scale,
        system=system_instruction_tokens, core=core_tokens, current=current_tokens,
        recent=pool_tokens(kept_pool), facts=dynamic_tokens, old=old_dropped_tokens,
        history=history_tokens, dynamic=dynamic_tokens, est=est,
        dropped_old=old_dropped_count, dropped_recent=recent_dropped_count,
        dropped_facts=dynamic_dropped, minimal=False, blocked=False,
        reason="; ".join(reasons),
    )
    return AssembledPrompt(
        messages=messages,
        segments=list(system_sections) + dynamic_blocks,
        est_input_tokens=est,
        degraded=bool(reasons) or win.degraded,
        history_tokens=history_tokens,
        window_budget=window_budget,
        total_budget=cap,
        system_tokens=fixed_tokens,
        dynamic_tokens=dynamic_tokens,
        dynamic_dropped=dynamic_dropped,
        degrade_reason="; ".join(reasons),
        budget_plan=plan.as_dict(),
        minimal=False,
        blocked=False,
        base_input_tokens=base_input_tokens,
    )


def summarize_rows(rows: Iterable[Mapping[str, Any]], limit: int = 2) -> str:
    """【之前发生过什么】：把摘要行拼成短列表（调用方给的是已提炼的摘要）。"""
    lines = []
    for row in list(rows or ())[:limit]:
        content = re.sub(r"\s+", " ", _row_content(row)).strip()
        if content:
            lines.append("- " + content)
    return "\n".join(lines)
