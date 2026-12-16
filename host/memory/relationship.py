"""关系状态与「关于用户，你记得的」块。

三层，照 ``ARCHITECTURE.md`` §12 与参照 bot 的 ``owner_memory``：

1. **关系数值**（``relationship_states``）：好感/信任/熟悉度 + 心情 + 强度；
   每轮由 :func:`analyze_interaction` 的纯规则给出小增量（**不花 token**），
   有模型时由 :mod:`host.memory.extractor` 的结果覆盖。
2. **长期记忆**（``character_memories``）：只存「关于他的稳定信息」，
   注入时按**字符二元组重叠**打分取最相关的几条（不引向量库，检索 0 成本）。
3. **关系基线 / 模式**（用户 2026-12-01 实测修正）：默认 **generic 通用递增**——好感/信任/
   熟悉度从低值开始，随每轮互动**可升可降**（不再锁死 100）；mood 始终保持动态。
   「恋人拉满 + 只升不降」保留为**显式可选**：``relationship.preset="lover"`` 且
   ``enforce_floor=true`` 时三值默认 100，并由 ``floors`` 施加下限保护。
   配置见 ``relationship.*``；:func:`baseline_from_config` / :func:`apply_floor` 是本层纯函数，
   真值写入与持久化在 :mod:`host.memory.db`（``ensure_relationship_baseline`` / ``floors``）。
4. **动作 → mood（13 个 MOOD_LABELS 中的 9 种动作目标 mood，旧首脑第十七轮 2026-11-24 定稿）**：
   :func:`mood_from_actions` 从 actions 末尾往前扫，返回**最后一个可映射动作**的 mood（映射不到 → ``""``）；
   映射目标属于已有的 13 个 ``MOOD_LABELS``（动作表仅映射到其中 9 种，与 ``mood_events``/UI 分档标签对齐），
   **不新增 mood 枚举**，13 情绪展示层（``host.brain.emotion``）完全不动。

注入格式（块标题由 :mod:`host.brain.context_blocks` 给，这里只给正文）
--------------------------------------------------------------------
::

    关系：好感度 100/100（非常亲近），信任 100/100，熟悉度 100/100。当前心情：开心（强度 60/100）。
    你记得这些：
    - 偏好：最喜欢的乐队是 MyGO，最喜欢高松灯
    他最近说过：
    - 今天好累，刚加完班
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

DEFAULT_USER_KEY = "__default__"

#: 「跨角色用户档案」的 character 值（``extractor`` 里 ``scope=user`` 的记忆落这一行）。
GLOBAL_CHARACTER = "__global__"

#: 注入候选的每 scope 上限：默认 ``memory.max_memories=300``/scope，600 足以覆盖两 scope 全量。
#: 取数走 ``db.list_memories``（按 scope 各取一次再合并），等价于 SQL 的
#: ``WHERE user_key=? AND character IN (?, '__global__')``，但不需改 ``db.py``。
MEMORY_CANDIDATE_LIMIT = 600

# --------------------------------------------------------------------------- #
# 关系基线 / 模式（默认 generic 递增；lover 为显式可选）
# --------------------------------------------------------------------------- #
#: 可做下限保护的三个关系维度。**mood / mood_intensity 不在此列**（用户：心情保持动态）。
RELATIONSHIP_METRIC_KEYS: Tuple[str, ...] = ("affection", "trust", "familiarity")

#: 默认模式：通用递增（三值随互动变化；用户 2026-12-01 实测要求，不再锁死 100）。
GENERIC_PRESET = "generic"

#: 可选模式：恋人预设（``relationship.preset``；需同时 ``enforce_floor=true`` 才生效）。
LOVER_PRESET = "lover"

#: 恋人基线默认值：三项拉满（显式 lover + enforce_floor=true 时使用）。
DEFAULT_LOVER_FLOORS: Dict[str, int] = {"affection": 100, "trust": 100, "familiarity": 100}

MOOD_LABELS = {
    "calm": "平静",
    "happy": "开心",
    "excited": "兴奋",
    "soft": "柔和",
    "concerned": "担心",
    "sad": "低落",
    "hurt": "受伤",
    "annoyed": "有点生气",
    "angry": "生气",
    "shy": "害羞",
    "thoughtful": "思考中",
    "surprised": "惊讶",
    "tired": "疲惫",
}

MEMORY_KIND_LABELS = {
    "manual": "手动记忆",
    "favorite": "收藏语句",
    "profile": "用户信息",
    "preference": "偏好",
    "relationship": "关系",
    "note": "记录",
}

_MOOD_INTENSITY_MAP: Tuple[Tuple[int, str], ...] = (
    (10, "angry"), (25, "annoyed"), (35, "hurt"), (45, "sad"), (55, "concerned"),
    (65, "tired"), (75, "calm"), (85, "thoughtful"), (92, "soft"), (97, "shy"),
    (99, "happy"), (100, "excited"),
)

_POSITIVE_TERMS = (
    "谢谢", "感谢", "辛苦了", "喜欢你", "爱你", "想你", "可爱", "真好", "好棒", "厉害",
    "开心", "高兴", "抱抱",
)
_STRONG_AFFECTION_TERMS = ("喜欢你", "爱你", "最喜欢你", "想你", "抱抱")
_THANKS_TERMS = ("谢谢", "感谢", "辛苦了", "帮大忙")
_DISTRESS_TERMS = ("难过", "伤心", "痛苦", "害怕", "焦虑", "压力", "好累", "累死", "孤独", "失眠", "不开心")
_NEGATIVE_DIRECT_TERMS = ("讨厌你", "烦死你", "闭嘴", "滚", "笨蛋", "没用", "失望", "生气了")
_APOLOGY_TERMS = ("对不起", "抱歉", "不好意思", "我错了")

#: 原版 ``relationship_memory.py:141-160`` 的 **9 种动作目标 mood / 18 动作**映射（旧首脑第十七轮核校：
#: ``MOOD_LABELS`` 共 13 个，此处仅列出动作可映射到的 9 种；逐字照抄）。取值规则：从 actions 末尾往前扫，
#: **最后一个可映射的动作生效**；一个都映射不上 → ``""``（不是 ``calm``）。
_ACTION_MOOD = {
    "smile": "happy", "wink": "happy",
    "gattsu": "excited", "jaan": "excited",
    "kandou": "soft",
    "sad": "sad", "cry": "sad",
    "angry": "annoyed", "pui": "annoyed",
    "thinking": "thoughtful", "nf": "thoughtful", "nnf": "thoughtful",
    "eeto": "thoughtful", "odoodo": "thoughtful",
    "shame": "shy",
    "surprised": "surprised", "scared": "surprised",
    "sleep": "tired",
}

#: **我们模型独有动作组** → 上面 9 种动作目标 mood 的补映射（旧首脑第十七轮给的口径；
#: **不新增 mood 枚举**，``MOOD_LABELS`` 维持 13 个，13 情绪展示层不动）。原版没有的组才放这里：
#: * ``kime``（决め颜）：旧首脑倾向 soft/excited，先按 **soft** 实现（可调，progress-S4 有记）；
#: * ``uziuzi``（含 uziuzi01–04：不安/害羞/伤心扭捏）→ ``thoughtful``；
#: * 方向变体 ``nf_left/nf_right/nnf_left/nnf_right`` → ``thoughtful``（与 nf/nnf 同族）；
#: * ``bye/hello/idle`` 等无情绪组**不映射**（查表落空 → 返回 ""）。
_ACTION_MOOD_EXTRA = {
    "kime": "soft",
    "uziuzi": "thoughtful",
    "nf_left": "thoughtful", "nf_right": "thoughtful",
    "nnf_left": "thoughtful", "nnf_right": "thoughtful",
}


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _contains_any(text: str, terms: Sequence[str]) -> bool:
    return any(term in text for term in terms)


def _trim(text: Any, limit: int = 180) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip(" ：:，,。. ")
    if len(value) > limit:
        value = value[:limit].rstrip() + "..."
    return value


def mood_label(mood: str) -> str:
    return MOOD_LABELS.get(str(mood or "").strip(), str(mood or "") or MOOD_LABELS["calm"])


def mood_from_intensity(value: int) -> str:
    number = max(0, min(100, int(value or 0)))
    for threshold, mood in _MOOD_INTENSITY_MAP:
        if number <= threshold:
            return mood
    return "calm"


def affection_label(value: int) -> str:
    number = int(value or 0)
    if number >= 85:
        return "非常亲近"
    if number >= 70:
        return "亲近"
    if number >= 55:
        return "熟悉"
    if number >= 40:
        return "普通"
    if number >= 25:
        return "疏离"
    return "紧张"


def display_user_name(user_name: str = "") -> str:
    return str(user_name or "").strip() or "用户"


# --------------------------------------------------------------------------- #
# 关系基线 / 模式（默认 generic；lover 为显式可选）
# --------------------------------------------------------------------------- #
def _bounded_metric(value: Any, default: int = 0) -> int:
    """关系维度归一化：非数字 → default；否则钳到 0..100。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(100, number))


def baseline_from_config(cfg: Any = None) -> Dict[str, int]:
    """从配置读「关系基线（下限）」，返回 ``{affection, trust, familiarity}``（均 0..100）。

    用户 2026-12-01 实测修正：默认不再把三项锁死 100，改为 **generic 通用递增**
    （返回 0 → 不做下限保护，数值随每轮互动可升可降）；「恋人拉满、只升不降」保留为
    显式可选（``preset="lover"`` + ``enforce_floor=true``）。

    防御性语义（任何异常都不影响对话）：
    * ``cfg=None`` / 默认配置 / 读配置抛异常 → **通用默认 0/0/0**（动态递增）；
    * ``relationship.preset != "lover"`` 或 ``relationship.enforce_floor=False`` →
      三项都返回 **0**（= 不做下限保护）；
    * 显式 ``preset="lover"`` + ``enforce_floor=True`` → 三项默认 **100/100/100**；
      三项可单独覆盖（例如 60），越界按 0..100 钳制。
    * lover 预设下三项**全为 0** 视为「只开了 preset、没自定义数值」→ 回退 100
      （与旧版 ``config.json`` 的 lover 块语义一致；确实要 0 请用 generic / 关 enforce）。
    """
    zeros = {key: 0 for key in RELATIONSHIP_METRIC_KEYS}
    try:
        if cfg is None:
            return zeros
        preset = str(cfg.get("relationship.preset", GENERIC_PRESET) or "").strip().lower()
        if preset != LOVER_PRESET:
            return zeros
        if not bool(cfg.get("relationship.enforce_floor", True)):
            return zeros
        values = {
            key: _bounded_metric(cfg.get("relationship." + key, 0), 0)
            for key in RELATIONSHIP_METRIC_KEYS
        }
        if not any(values.values()):
            return dict(DEFAULT_LOVER_FLOORS)
        return values
    except Exception:                                # noqa: BLE001 —— 坏配置不许影响对话
        return zeros


def apply_floor(values: Mapping[str, Any], floors: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """纯函数：对 ``affection/trust/familiarity`` 取 ``max(值, floor)`` 并钳 0..100。

    * **只动三个关系维度**：``mood`` / ``mood_intensity`` / 其它键原样保留（心情保持动态）；
    * ``floors`` 缺失/坏值按 0 处理；返回值是**新 dict**，不修改入参。
    """
    out: Dict[str, Any] = dict(values or {})
    floor_map: Mapping[str, Any] = floors if isinstance(floors, Mapping) else {}
    for key in RELATIONSHIP_METRIC_KEYS:
        floor = _bounded_metric(floor_map.get(key, 0), 0)
        current = _bounded_metric(out.get(key, 0), 0)
        out[key] = max(current, floor)
    return out


# --------------------------------------------------------------------------- #
# 纯规则：一轮互动的增量（0 token）
# --------------------------------------------------------------------------- #
def _action_mood_candidates(action: Any) -> Tuple[str, ...]:
    """动作名 → 归一化候选 key（去方括号/``.mtn``/``.exp``/``mtn_`` 前缀/``_C/_L/_R``/尾号）。

    兼容三种写法：组名（``smile``/``uziuzi``）、具体动作名（``uziuzi03``/``nf03``）、
    moc3 风格（``mtn_smile01_C``）。返回 ``(去尾号前的 tag, 去尾号后的 base)`` 两个候选。
    """
    tag = str(action or "").strip().lower().strip("[]")
    if not tag:
        return ()
    tag = tag.rsplit(".", 1)[0]                    # smile.mtn / smile01.exp
    if tag.startswith("mtn_"):
        tag = tag[4:]
    tag = re.sub(r"_(?:c|l|r)$", "", tag)          # moc3 的 _C / _L / _R 变体
    base = re.sub(r"\d+$", "", tag)                # smile01 → smile；uziuzi03 → uziuzi
    out: List[str] = []
    for key in (tag, base):
        if key and key not in out:
            out.append(key)
    return tuple(out)


def mood_from_actions(actions: Sequence[str]) -> str:
    """动作 → mood（照原版 ``_mood_from_actions`` 语义：**从末尾往前扫，最后一个可映射的生效**）。

    * 只映射为 ``MOOD_LABELS``（共 13 个）中的 9 种动作目标 mood
      （happy/excited/soft/sad/annoyed/thoughtful/shy/surprised/tired），
      **不新增枚举**；13 情绪展示层（``host.brain.emotion``）不动；
    * 我们组名已补映射：``kime→soft``、``uziuzi(01–04)→thoughtful``、``nf/nnf 方向变体→thoughtful``；
    * 无匹配 / 空列表 → 返回 ``""``（原版空串；兜底由 ``analyze_interaction`` 的文本规则决定）。
    """
    for action in reversed(list(actions or ())):
        for key in _action_mood_candidates(action):
            mood = _ACTION_MOOD.get(key) or _ACTION_MOOD_EXTRA.get(key)
            if mood:
                return mood
    return ""


def _mood_from_actions(actions: Sequence[str]) -> str:
    """旧私有名兼容（等价 :func:`mood_from_actions`；外部/测试请用公开名）。"""
    return mood_from_actions(actions)


def analyze_interaction(user_text: str, actions: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """关键词规则：任何一轮都能算，**不需要模型**（有模型时用它覆盖）。"""
    text = str(user_text or "")
    affection_delta = 0
    trust_delta = 0
    familiarity_delta = 1 if text.strip() else 0
    mood = mood_from_actions(actions or ())
    mood_intensity: Optional[int] = None
    reasons: List[str] = []

    if _contains_any(text, _STRONG_AFFECTION_TERMS):
        affection_delta += 5
        trust_delta += 2
        mood = mood or "shy"
        mood_intensity = 70
        reasons.append("用户表达了亲近感")
    elif _contains_any(text, _POSITIVE_TERMS):
        affection_delta += 2
        trust_delta += 1
        mood = mood or "happy"
        mood_intensity = 55
        reasons.append("用户语气积极")

    if _contains_any(text, _THANKS_TERMS):
        affection_delta += 1
        trust_delta += 2
        mood = mood or "soft"
        mood_intensity = max(mood_intensity or 0, 45) or None
        reasons.append("用户表达感谢")

    if _contains_any(text, _DISTRESS_TERMS):
        trust_delta += 1
        mood = "concerned"
        mood_intensity = 65
        reasons.append("用户表达了压力或低落")

    if _contains_any(text, _NEGATIVE_DIRECT_TERMS):
        affection_delta -= 5
        trust_delta -= 3
        mood = "hurt"
        mood_intensity = 70
        reasons.append("用户语气伤人")

    if _contains_any(text, _APOLOGY_TERMS):
        affection_delta += 1
        trust_delta += 2
        mood = "soft" if mood in {"", "hurt", "annoyed", "angry"} else mood
        mood_intensity = max(mood_intensity or 0, 45) or None
        reasons.append("用户表达歉意")

    return {
        "affection_delta": max(-5, min(5, affection_delta)),
        "trust_delta": max(-5, min(5, trust_delta)),
        "familiarity_delta": max(0, min(3, familiarity_delta)),
        "mood": mood or "calm",
        "mood_intensity": mood_intensity if mood_intensity is not None else (35 if reasons else 24),
        "reason": "；".join(reasons) or "普通互动",
    }


# --------------------------------------------------------------------------- #
# 记忆检索（字符二元组重叠，不引向量库）
# --------------------------------------------------------------------------- #
def _bigrams(text: str) -> set:
    body = "".join(ch for ch in str(text or "") if ch.strip())
    return {body[i:i + 2] for i in range(len(body) - 1)} if len(body) > 1 else set()


def _score(query: set, text: str) -> int:
    return len(query & _bigrams(text))


def pick_memories(
    memories: Sequence[Dict[str, Any]],
    query: str,
    *,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """相关的优先，不够就用「重要性 + 新近」补齐（宁可让她记得，也不要空着）。"""
    rows = list(memories or ())
    if not rows:
        return []
    grams = _bigrams(query)
    scored = sorted(
        rows,
        key=lambda m: (-_score(grams, str(m.get("content") or "")),
                       -int(m.get("importance") or 0), -int(m.get("id") or 0)),
    )
    return scored[:limit]


def relationship_line(state: Dict[str, Any]) -> str:
    affection = int(state.get("affection") or 50)
    trust = int(state.get("trust") or 50)
    familiarity = int(state.get("familiarity") or 0)
    mood = mood_label(str(state.get("mood") or "calm"))
    intensity = int(state.get("mood_intensity") or 20)
    return (
        "关系：好感度 %d/100（%s），信任 %d/100，熟悉度 %d/100。当前心情：%s（强度 %d/100）。"
        % (affection, affection_label(affection), trust, familiarity, mood, intensity)
    )


def memory_lines(memories: Sequence[Dict[str, Any]], *, with_kind: bool = True) -> List[str]:
    lines: List[str] = []
    for memory in memories:
        content = re.sub(r"\s+", " ", str(memory.get("content") or "")).strip()
        if not content:
            continue
        if with_kind:
            kind = MEMORY_KIND_LABELS.get(str(memory.get("kind") or "note"), str(memory.get("kind") or "记录"))
            lines.append("- %s：%s" % (kind, content))
        else:
            lines.append("- " + content)
    return lines


def build_memory_block(
    db: Any,
    *,
    character: str,
    user_key: str = DEFAULT_USER_KEY,
    conv_id: Optional[int] = None,
    query: str = "",
    user_name: str = "用户",
    max_facts: int = 5,
    max_recent: int = 2,
    include_state: bool = True,
) -> Tuple[str, List[Dict[str, Any]]]:
    """产出「关于用户，你记得的」的正文，以及本次用到的记忆引用（进 trace）。

    取不到就返回空串 —— 空块不占 token（``context_blocks`` 会跳过）。
    """
    key = user_key or DEFAULT_USER_KEY
    pieces: List[str] = []
    refs: List[Dict[str, Any]] = []

    if include_state:
        state = db.get_relationship_state(character, key)
        pieces.append(relationship_line(state))

    # S4m task-8（记忆库 Q12）：**只取「当前角色 + 跨角色档案」**。
    # 以前用 ``db.search_memories(user_key)``（只按 user_key 过滤）→ 多角色时会把**其它角色的
    # 记忆**也纳入候选、串进当前角色的注入块。改为按 scope 各取一次再合并（结果集等价于
    # ``character IN (?, '__global__')``；不动 db.py 以免和并行任务交叉改同一文件）。
    candidates = (
        db.list_memories(character, key, limit=MEMORY_CANDIDATE_LIMIT)
        + db.list_memories(GLOBAL_CHARACTER, key, limit=MEMORY_CANDIDATE_LIMIT)
    )
    if candidates:
        picked = pick_memories(candidates, query, limit=max_facts)
        lines = memory_lines(picked)
        if lines:
            pieces.append("你记得这些：")
            pieces.extend(lines)
            refs.extend({"kind": "memory", "id": int(m.get("id") or 0)} for m in picked)

    if conv_id and max_recent > 0:
        rows = db.recent_messages(int(conv_id), limit=max(12, max_recent * 4))
        said = [
            re.sub(r"\s+", " ", str(r.get("content") or "")).strip()
            for r in rows
            if str(r.get("role")) == "user" and str(r.get("content") or "").strip()
        ]
        recent = said[-max_recent:] if len(said) > max_recent else said
        if recent:
            pieces.append("他最近说过：")
            pieces.extend("- " + item for item in reversed(recent))

    text = "\n".join(pieces).strip()
    return text, refs


def now_seconds() -> int:
    return int(time.time())
