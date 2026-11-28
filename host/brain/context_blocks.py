"""动态上下文块 + 历史窗口 + 最终 messages 装配。

四条设计（全部来自实测，不是洁癖）
----------------------------------
1. **动态块放最后一条 user 消息末尾，不塞 system**（``ARCHITECTURE.md`` §10.2 末段）。
   system 越稳定，前缀缓存命中越多；动态内容每轮都变，塞 system 就等于每轮作废缓存。
2. **顺序固定、空块跳过**。固定顺序 = 缓存稳定；空块跳过 = 不白占 token。
3. **历史按 token 截断（≈1200），成块淘汰**。逐条砍会让前缀每轮移动，缓存全废。
4. 块内只放「这一轮真的会用得到」的东西，且有上限（记忆 5+2 条、摘要 2 条、资料一段）。

四个块（标题逐字照 S4 任务卡）::

    【现在】              —— 当前时间，且只以这条为准
    【之前发生过什么】     —— 最近 N 条会话摘要
    【关于浅仓月，你记得的】—— 关系状态 + 长期记忆
    【刚查到的资料】       —— 只放 summary，不放正文（v1 没有搜索，留口）
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .llm_client import estimate_messages_tokens, estimate_tokens
from .types import PromptBuild, Segment

DYNAMIC_ORDER: Tuple[str, ...] = ("now", "summary", "memory", "reference")

TITLE_NOW = "现在"
TITLE_SUMMARY = "之前发生过什么"
TITLE_REFERENCE = "刚查到的资料"

DEFAULT_WINDOW_BUDGET = 1200
#: 保底：最近这么多条**永远不丢**。宁可超一点预算，也不能让她「失忆」——
#: 一次把历史清空的表现是「刚才说什么来着」，比多花几百 token 贵得多。
HISTORY_FLOOR = 6
DEFAULT_USER_NAME = "浅仓月"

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
    """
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

    total = estimate_messages_tokens(msgs)
    degraded = False
    if budget and budget > 0 and total > budget:
        # 成块淘汰：一次丢 10 条（或丢到保底线为止），别逐条砍
        step = 10
        while msgs and total > budget and len(msgs) > HISTORY_FLOOR:
            drop_count = min(step, len(msgs) - HISTORY_FLOOR)
            drop = msgs[:drop_count]
            msgs = msgs[drop_count:]
            total -= estimate_messages_tokens(drop)
            degraded = True
    return msgs, total, degraded


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
@dataclass
class AssembledPrompt(PromptBuild):
    history_tokens: int = 0
    window_budget: int = DEFAULT_WINDOW_BUDGET


def assemble(
    *,
    system_text: str,
    system_sections: Sequence[Segment] = (),
    dynamic: List[Segment] = (),
    history_rows: Sequence[Mapping[str, Any]] = (),
    window_budget: int = DEFAULT_WINDOW_BUDGET,
    history_tag_resolver: Optional[Callable[[str], str]] = None,
) -> AssembledPrompt:
    """最终 messages = [system] + 历史 + （动态块追加到最后一条 user）。"""
    history, history_tokens, degraded = build_history(
        history_rows, window_budget, tag_resolver=history_tag_resolver)
    dyn_text = blocks_as_text(dynamic)

    messages: List[Dict[str, str]] = [{"role": "system", "content": system_text}]
    messages.extend(history)

    if dyn_text:
        if messages and messages[-1].get("role") == "user":
            messages[-1] = {
                "role": "user",
                "content": messages[-1]["content"] + "\n\n" + dyn_text,
            }
        else:
            # 没有待回的 user 消息（主动开口等场景）才单独起一条
            messages.append({"role": "user", "content": dyn_text})

    est = estimate_tokens(system_text) + history_tokens + estimate_tokens(dyn_text)
    return AssembledPrompt(
        messages=messages,
        segments=list(system_sections) + list(dynamic),
        est_input_tokens=est,
        degraded=degraded,
        history_tokens=history_tokens,
        window_budget=window_budget,
    )


def summarize_rows(rows: Iterable[Mapping[str, Any]], limit: int = 2) -> str:
    """【之前发生过什么】：把摘要行拼成短列表（调用方给的是已提炼的摘要）。"""
    lines = []
    for row in list(rows or ())[:limit]:
        content = re.sub(r"\s+", " ", _row_content(row)).strip()
        if content:
            lines.append("- " + content)
    return "\n".join(lines)
