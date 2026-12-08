"""情绪行为：13 情绪表 + 「动作标签 / 文本」→ 情绪推断（S4 验收 7 的后半）。

参数出处（**一个数都不许改**）
------------------------------
``ACTION_EMOTION`` / ``EMOTION_BEHAVIOR`` / ``_EMOTION_KEYWORDS`` 与强度/语速公式，
全部**照抄**参照 bot 的 ``dig/app-320/emotion_behavior.py``（原版实测值，不是拍脑袋）。
将来要调参，回原版样本重测，不在这里随手改数字。

与原版的两处**有意差异**（都不是数值，记在这里便于对照）
--------------------------------------------------------
1. **字段名**：原版表里的键叫 ``window``；本模块对外给出契约里的名字 ``window_fx``
   （``contracts.pet_emotion`` 的字段，枚举见 ``contracts.WINDOW_FX_KINDS``）。
   :data:`EMOTION_BEHAVIOR` 保留原版原样的 ``window`` 键以便逐字比对，
   :func:`behavior_for` / :func:`infer_emotion` 输出里则是 ``window_fx``。
2. **无信号时**：原版 ``infer_emotion_behavior()`` 返回 ``{}``（宠物端「本轮不干预」）。
   brain 的一轮对话需要一个**可消费**的 ``pet.emotion``（D-006：一轮只发一个），
   所以 :func:`infer_emotion` 把「动作与文本都没信号」映射为表里的兜底 ``calm``：
   ``expressions=("default",)`` / ``motions=()``（**不会**和 ``pet.action`` 抢动作）/
   ``window_fx=""`` / ``tts_rate=1.0``。要原版语义请用 :func:`infer_emotion_or_none`。

谁产 / 谁销
-----------
* ``host/brain/turn.py``：台词定稿、动作解析完（一轮 ≤1 个）之后调 :func:`infer_emotion`
  **一次**，结果放进 ``AssistantTurn.emotion`` —— 一轮最多一个情绪是结构保证的（单个 dict）。
* ``host/brain/facade.py::emotion_envelope()``：把该 dict 组装成 ``pet.emotion``（带本轮 trace）。
* ``tts_rate`` **不进** ``pet.emotion`` 的 payload（契约里没有这个字段），它给 S3b 的
  ``SpeakRequest.speed`` 用：``speed = emotion["tts_rate"]``。

动态表情过滤（按当前模型实际可用表情）
-------------------------------------
表情候选表（:data:`EXPRESSION_OVERRIDE` / 原版表）是**静态**的，候选表里没有的名字永远
选不到；而不同模型包的表情集不同（``casual_winter-2023`` 11 个，``live_event_345_sr``
12 个，多 ``cry03``；个别模型没有 ``smile01``）。所以 :func:`refine_for_display` 增加
**可选**参数 ``available_expressions``（当前模型 ``pet.ready.expression_names``）：
给了就只输出模型真实存在的表情（同家族回退 → ``default`` → 空），
不给（默认 ``None``）时行为与改动前**逐字一致**。纯函数：
:func:`filter_available`（候选 ∩ 可用集）、:func:`resolve_expression`（单候选回退链）。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from shared.contracts import WINDOW_FX_KINDS

__all__ = [
    "ACTION_EMOTION",
    "EMOTIONS",
    "EMOTION_BEHAVIOR",
    "EXPRESSION_BANNED",
    "EXPRESSION_OVERRIDE",
    "FALLBACK_EMOTION",
    "MASHIRO_EXPRESSIONS",
    "MASHIRO_MOTIONS",
    "MOTION_BANNED",
    "MOTION_EXPRESSION_PAIRS",
    "MOTION_OVERRIDE",
    "NEGATIVE_EMOTIONS",
    "behavior_for",
    "emotion_tts_rate",
    "filter_available",
    "refine_for_display",
    "reset_display_rotation",
    "resolve_expression",
    "WINDOW_FX_ENUM",
    "infer_emotion",
    "infer_emotion_or_none",
    "normalize_actions",
]

#: 动作标签（motion 文件基名）→ 情绪。照抄 ``dig/app-320/emotion_behavior.py``。
ACTION_EMOTION: Dict[str, str] = {
    "smile": "happy",
    "f": "happy",
    "wink": "happy",
    "gattsu": "excited",
    "jaan": "excited",
    "oowarai": "excited",
    "kandou": "soft",
    "ando": "soft",
    "sad": "sad",
    "cry": "sad",
    "angry": "angry",
    "pui": "angry",
    "kuyasii": "annoyed",
    "sigh": "annoyed",
    "thinking": "thoughtful",
    "nf": "thoughtful",
    "nnf": "thoughtful",
    "eeto": "thoughtful",
    "odoodo": "thoughtful",
    "mitore": "thoughtful",
    "shame": "shy",
    "surprised": "surprised",
    "scared": "surprised",
    "awate": "surprised",
    "sleep": "tired",
    "akubi": "tired",
}

#: 13 情绪 → 表情候选 / 动作候选 / 整窗动效 / 语速基准。照抄原版 ``EMOTION_BEHAVIOR``。
#:
#: 语义（原版注释，复刻时别漏）：
#: * ``expressions`` / ``motions`` 是**候选优先级列表**，执行端只取第一个能在当前模型里
#:   解析到的，然后 return（表情/动作执行在 S2，S4 只给候选）；
#: * ``window`` 不是 Live2D 窗口，是**整个宠物窗口的位移动效**（S2 负责播放）；
#: * ``tts_rate`` 是**语速基准**，还会被 intensity 二次缩放（见 :func:`_scaled_tts_rate`）；
#: * ``calm`` 是兜底情绪，``motions`` 为空所以不会强插动作。
EMOTION_BEHAVIOR: Dict[str, Dict[str, Any]] = {
    "happy": {
        "expressions": ("smile", "f", "wink"),
        "motions": ("smile", "gattsu", "jaan"),
        "window": "hop",
        "tts_rate": 1.06,
    },
    "excited": {
        "expressions": ("smile", "surprised"),
        "motions": ("gattsu", "jaan", "smile"),
        "window": "hop",
        "tts_rate": 1.12,
    },
    "soft": {
        "expressions": ("smile", "default"),
        "motions": ("kandou", "ando", "smile"),
        "window": "settle",
        "tts_rate": 0.96,
    },
    "shy": {
        "expressions": ("shame", "smile"),
        "motions": ("shame", "odoodo", "eeto"),
        "window": "back",
        "tts_rate": 0.92,
    },
    "angry": {
        "expressions": ("angry", "serious"),
        "motions": ("angry", "pui", "kuyasii"),
        "window": "forward",
        "tts_rate": 1.10,
    },
    "annoyed": {
        "expressions": ("angry", "serious", "sad"),
        "motions": ("pui", "sigh", "angry"),
        "window": "wobble",
        "tts_rate": 1.04,
    },
    "sad": {
        "expressions": ("sad", "cry"),
        "motions": ("sad", "cry", "sigh"),
        "window": "settle",
        "tts_rate": 0.88,
    },
    "hurt": {
        "expressions": ("sad", "cry"),
        "motions": ("sad", "cry", "sigh"),
        "window": "back",
        "tts_rate": 0.86,
    },
    "concerned": {
        "expressions": ("sad", "serious", "default"),
        "motions": ("thinking", "eeto", "nf"),
        "window": "settle",
        "tts_rate": 0.94,
    },
    "thoughtful": {
        "expressions": ("default", "serious"),
        "motions": ("thinking", "nf", "nnf", "eeto", "odoodo"),
        "window": "",
        "tts_rate": 0.98,
    },
    "surprised": {
        "expressions": ("surprised", "scared"),
        "motions": ("surprised", "awate", "scared"),
        "window": "shake",
        "tts_rate": 1.08,
    },
    "tired": {
        "expressions": ("sleep", "sad", "default"),
        "motions": ("sleep", "akubi", "sigh"),
        "window": "settle",
        "tts_rate": 0.84,
    },
    "calm": {
        "expressions": ("default",),
        "motions": (),
        "window": "",
        "tts_rate": 1.0,
    },
}

#: 13 个情绪名（顺序即原版表顺序；``happy`` 在表头，``calm`` 是兜底）。
EMOTIONS: tuple[str, ...] = tuple(EMOTION_BEHAVIOR)

#: 本项目覆盖层（D-041，用户 2026-11-17 20:45 裁决 **A 方案**；21:16 又有一轮修正）：
#: 情绪 → **当前模型真实表情名**。
#:
#: 为什么单独一张表：``EMOTION_BEHAVIOR`` 是**照抄 BandoriPet 原版**的数据（原版模型有
#: ``smile`` / ``f`` / ``wink`` / ``shame`` / ``sleep`` 等表情名），而当前模型
#: ``casual_winter-2023`` 只有 11 个：
#: ``angry01 / cry01 / default / idle01 / kime01 / sad01 / serious01 /
#: smile01 / smile02 / smile03 / surprised01``。
#: 原版表继续作为「动作候选 / 整窗动效 / 语速」的基准（不动它，便于逐字对照）；
#: 表情候选由本表覆盖，pet 端仍按候选顺序解析真实名字，取第一个有效且非 ``default`` 的并**持久**保持。
#:
#: 用户 2026-11-17 21:16 口述的修正（**优先于早期猜测**）：
#: * ``excited`` → **smile02**（不是 smile03）；
#: * ``concerned``（担心）→ **idle01**（不是 sad/serious）；
#: * ``tired`` → **不要 sad**；
#: * **``serious01`` 表情极其严厉，全局禁用**（见 :data:`EXPRESSION_BANNED`）。
#:
#: 用户 2026-11-23 10:37 修订（A 组）：**uziuzi 组一律不配表情**
#: （01/02 不安、03 害羞、04 伤心，都靠动作自带表情，不额外叠，见 :data:`MOTION_EXPRESSION_PAIRS`）。
EXPRESSION_OVERRIDE: Dict[str, tuple[str, ...]] = {
    "happy": ("smile02", "smile01"),                      # 明显的笑
    "excited": ("smile02", "smile03"),                    # 兴奋（用户指定 smile02）
    "soft": ("smile01", "smile02"),                       # 温柔微笑
    # 用户 2026-11-23 修订：去掉 idle01（保留 smile02/smile01）
    "shy": ("smile02", "smile01"),                        # 模型无 shame → 含笑
    "angry": ("angry01",),                                # serious01 禁用
    "annoyed": ("angry01",),                              # 不悦（唯一可用怒脸；不叠加严重）
    "sad": ("sad01", "cry01"),
    "hurt": ("cry01", "sad01"),                           # 受伤更重
    "concerned": ("idle01",),                             # 用户指定：担心用 idle
    "thoughtful": ("idle01", "smile01"),                  # 思考（serious01 禁用；具体动作组合见 motion 表）
    "surprised": ("surprised01", "idle01"),
    "tired": ("idle01",),                                 # 用户指定：不要 sad
    "calm": ("smile01", "idle01"),                        # 常态 = smile01（用户指定）
}

#: **全局禁用的表情**（用户 2026-11-17：「serious01 表情极其严厉，不可使用」）。
EXPRESSION_BANNED: tuple[str, ...] = ("serious01",)

#: 用户 2026-12-01 实测：负面/强情绪**必须有对应表情**，不能一直挂 smile01。
#:
#: 现场日志：``情绪 annoyed/angry ... 表情搭配=[]`` —— LLM 给了动作（如 ``uziuzi``），
#: 动作在 :data:`MOTION_EXPRESSION_PAIRS` 里没有搭配，旧规则就**清空**表情，
#: 于是 pet 端保持上一张脸（smile01），负面台词全程微笑。
#:
#: 命中这些情绪且动作没有搭配时，按 :func:`_expressions_for` 取第一个可用表情
#: （过滤 ``default`` 与 :data:`EXPRESSION_BANNED`）；``happy`` / ``calm`` / ``soft`` /
#: ``shy`` / ``concerned`` / ``thoughtful`` / ``tired`` 仍是旧规则「动作自带表情，不叠」。
NEGATIVE_EMOTIONS: tuple[str, ...] = ("angry", "annoyed", "sad", "hurt", "surprised")

#: 当前模型可用表情（casual_winter-2023 的 11 个 .exp.json）。仅用于自检/测试断言，运行时不依赖。
MASHIRO_EXPRESSIONS: tuple[str, ...] = (
    "angry01", "cry01", "default", "idle01", "kime01", "sad01",
    "serious01", "smile01", "smile02", "smile03", "surprised01",
)


def _expressions_for(emotion: str) -> List[str]:
    """情绪 → 表情候选（覆盖层优先；没有覆盖就走原版表）。"""
    key = str(emotion or "").strip().lower()
    if key in EXPRESSION_OVERRIDE:
        return list(EXPRESSION_OVERRIDE[key])
    base = EMOTION_BEHAVIOR.get(key) or EMOTION_BEHAVIOR[FALLBACK_EMOTION]
    return list(base["expressions"])


# --------------------------------------------------------------------------- #
# 动态表情过滤（当前模型实际可用表情 → 候选的交集 / 家族回退 / default 兜底）
#
# 背景：:func:`_expressions_for` 返回的是**静态**候选（覆盖层 / 原版表），候选表里没有的
# 表情永远选不到。但不同模型包的表情数不一样：``casual_winter-2023`` 有 11 个，
# ``live_event_345_sr`` 有 12 个（多一个 ``cry03``）。所以 ``refine_for_display`` 支持
# 可选的 ``available_expressions``（当前模型 ``pet.ready.expression_names``）：
# 给了就保证 ``expression_tags`` **只含模型里真实存在的名字**；不给（``None``）= 旧行为。
#
# 解析顺序（:func:`resolve_expression`）：
#   首选可用 → 首选；否则同家族（cry01 ↔ cry03 / smile01 ↔ smile02 / sad01 ↔ sad02 /
#   serious01 ↔ serious02）；否则 ``default``；否则 ``""``。
# --------------------------------------------------------------------------- #

#: 表情「变体号」在名字末尾（``smile01`` / ``cry03``）；家族 = 去掉末尾数字后的前缀。
_EXPRESSION_TAIL_NUMBER_RE = re.compile(r"^(.*?)(\d+)$")


def _bare_expression(name: Any) -> str:
    """表情名规范形（与 pet 端 ``find_expression`` 同口径）：小写、去 ``.exp`` / ``exp_`` 装饰。"""
    text = str(name or "").strip().lower()
    if text.endswith(".exp"):
        text = text[: -len(".exp")]
    if text.startswith("exp_"):
        text = text[len("exp_"):]
    return text


def _expression_family(name: Any) -> str:
    """表情家族：``cry01`` / ``cry03`` → ``cry``；没有数字的名字（``default``）整名就是家族。"""
    bare = _bare_expression(name)
    match = _EXPRESSION_TAIL_NUMBER_RE.match(bare)
    return match.group(1) if match else bare


#: 禁用表情的规范名（如 ``serious01``）：家族回退时也**不参与**，见 :func:`resolve_expression`。
_BANNED_BARE_EXPRESSIONS = frozenset(_bare_expression(tag) for tag in EXPRESSION_BANNED)


def _available_index(available: Optional[Sequence[str]]) -> Dict[str, str]:
    """可用表情的「规范名 → 模型里的原名」（第一次出现优先，保序）。"""
    index: Dict[str, str] = {}
    for raw in available or ():
        text = str(raw or "").strip()
        if not text:
            continue
        index.setdefault(_bare_expression(text), text)
    return index


def filter_available(candidates: Sequence[str], available: Optional[Sequence[str]]) -> List[str]:
    """候选 ∩ 可用集：**保序、去重、大小写与 ``.exp`` 后缀不敏感**。

    * 输出顺序 = 候选顺序（优先级不丢）；
    * 重复（``smile01`` / ``Smile01.exp``）只留第一个；
    * 返回的是 ``available`` 里的**原名**（模型里怎么写就怎么返回，pet 端可直接解析）；
    * ``available`` 为空 → ``[]``（这里**不**回退 ``default``；回退是
      :func:`resolve_expression` 的职责）。
    """
    index = _available_index(available)
    picked: List[str] = []
    seen: set[str] = set()
    for raw in candidates or ():
        bare = _bare_expression(raw)
        if not bare or bare in seen:
            continue
        name = index.get(bare)
        if name is None:
            continue
        seen.add(bare)
        picked.append(name)
    return picked


def _family_candidate(name: Any, index: Dict[str, str]) -> str:
    """家族回退：可用集里同家族的第一个（按规范名排序，结果确定）。

    例：首选 ``cry01`` 不可用、可用集有 ``cry03`` → ``cry03``；
    ``smile01`` 不可用、有 ``smile02`` / ``smile03`` → ``smile02``。
    禁用表情（:data:`EXPRESSION_BANNED`）永不参与；家族里只有它也视为没有。
    """
    family = _expression_family(name)
    if not family:
        return ""
    hits = sorted(
        (bare, original)
        for bare, original in index.items()
        if bare not in _BANNED_BARE_EXPRESSIONS and _expression_family(bare) == family
    )
    return hits[0][1] if hits else ""


def _resolve_with_index(
    name: Any,
    index: Dict[str, str],
    *,
    allow_default: bool = True,
) -> str:
    bare = _bare_expression(name)
    if not bare:
        return ""
    if bare in _BANNED_BARE_EXPRESSIONS:
        # 禁用表情：不直接选、也不借家族绕过去；要兜底只能走 default（负面兜底则视为没有）
        return index.get("default", "") if allow_default else ""
    direct = index.get(bare)
    if direct is not None:
        return direct
    family = _family_candidate(bare, index)
    if family:
        return family
    if allow_default:
        return index.get("default", "")
    return ""


def resolve_expression(
    name: str,
    available: Optional[Sequence[str]],
    allow_default: bool = True,
) -> str:
    """把**一个**表情候选解析成「当前模型真实可用」的名字（绝不返回不可用名）。

    回退链：首选可用 → 首选；否则同家族（``cry01`` ↔ ``cry03`` / ``smile01`` ↔
    ``smile02`` / ``sad01`` ↔ ``sad02`` / ``serious01`` ↔ ``serious02``）；
    否则 ``default``（``allow_default=True`` 时）；否则 ``""``。

    大小写、``.exp`` / ``exp_`` 装饰都忽略；禁用表情（:data:`EXPRESSION_BANNED`）
    **不会**被这条链放回来。``available=None`` → 原样返回候选（旧行为）。
    """
    if available is None:
        return str(name or "").strip()
    return _resolve_with_index(name, _available_index(available), allow_default=allow_default)


def _resolve_candidates(
    candidates: Sequence[str],
    index: Dict[str, str],
    *,
    allow_default: bool = True,
) -> List[str]:
    """按候选顺序逐个 :func:`_resolve_with_index` 并去重保序（用作表情轮换池）。"""
    picked: List[str] = []
    seen: set[str] = set()
    for raw in candidates or ():
        resolved = _resolve_with_index(raw, index, allow_default=allow_default)
        if not resolved:
            continue
        bare = _bare_expression(resolved)
        if bare in seen:
            continue
        seen.add(bare)
        picked.append(resolved)
    return picked


#: 用户 2026-11-18 00:1x 锁定的**可用动作**（19 个，具体文件名；其余 14 个禁用）。
#: 完整语义/搭配见 ``docs/design-motion-expression.md``（v2，用户已审）。
MASHIRO_MOTIONS: tuple[str, ...] = (
    "idle01", "smile01", "smile02", "smile03", "nf03", "nnf_right01",
    "sad01", "sad02", "angry01", "cry01", "surprised01", "thinking01",
    "kime01", "kandou01", "bye01", "uziuzi01", "uziuzi02", "uziuzi03", "uziuzi04",
)

#: 用户 2026-11-18：「这些都不用」——以下动作从词表剔除（模型里有也不选）。
MOTION_BANNED: tuple[str, ...] = (
    "nf01", "nf02", "nf04", "nf05", "nf_left01", "nf_right01",
    "nnf01", "nnf02", "nnf03", "nnf04", "nnf05", "nnf_left01",
    "serious01", "serious02",
)

#: 情绪 → 动作候选（**随机轮换**，用户 2026-11-18 00:17 确认；``""`` = 本轮不播动作、只出表情）。
#: 用户 2026-11-23 10:37 修订：``shy`` 去掉 ``uziuzi01``；其余情绪表不动。
MOTION_OVERRIDE: Dict[str, tuple[str, ...]] = {
    "happy": ("smile01", "smile02", "bye01", ""),
    "excited": ("smile02", "kandou01", "smile03", ""),
    "soft": ("smile01", "nf03", ""),
    "shy": ("uziuzi03", "smile02", ""),                  # 用户 2026-11-23：去掉 uziuzi01
    "angry": ("angry01", ""),
    "annoyed": ("angry01", "uziuzi01", ""),
    "sad": ("sad01", "sad02", "uziuzi04", ""),          # sad01/sad02 差别不大 → 随机
    "hurt": ("cry01", "uziuzi02", ""),
    "concerned": ("uziuzi01", ""),
    "thoughtful": ("thinking01", "nf03", "nnf_right01", ""),
    "surprised": ("surprised01", ""),
    "tired": ("uziuzi04", "idle01", ""),
    "calm": ("",),
}

#: 动作 → **必须搭配的表情**（用户 2026-11-17/18 指定；2026-11-23 修订）。
#: 未列出的动作 = 动作自带表情，**不再叠表情**（用户："不必搭配表情文件"）。
#: 用户 2026-11-23 10:37 修订（A 组）：**uziuzi 组一律不配表情** —— 删除旧搭配
#: ``uziuzi02: ("sad01","cry01")`` 与 ``uziuzi03: ("smile02",)``：
#: uziuzi01/02 = 不安、uziuzi03 = 害羞、uziuzi04 = 伤心，**都不需要额外叠表情**。
MOTION_EXPRESSION_PAIRS: Dict[str, tuple[str, ...]] = {
    "bye01": ("smile01",),                  # 默认 smile01（开心答应）；sad 变体由情绪另行指定
    "nf03": ("smile01",),                   # 思考/清纯举动最好配 smile01
    "nnf_right01": ("smile01",),            # 与 nf03 同类
}

#: LLM 动作标签可能只给组名；解析到具体文件用。
_MOTION_ALIASES: Dict[str, str] = {
    "bye": "bye01",
    "nf": "nf03",
    "nnf_right": "nnf_right01",
    "uziuzi": "uziuzi03",
}


def _motions_for(emotion: str) -> List[str]:
    key = str(emotion or "").strip().lower()
    return list(MOTION_OVERRIDE.get(key, ()))


#: 随机轮换状态（每情绪一套；测试可调 :func:`reset_display_rotation` 复位）。
_MOTION_ROTATION: Dict[str, int] = {}
_EXPRESSION_ROTATION: Dict[str, int] = {}
#: 上一次真正播出的动作（D-043b，用户 2026-11-19）：**避免连续两轮同一动作**；
#: 不要求全局不重复（用户："不必加这个约束，不重复连续可以做"）。
_LAST_MOTION_PICK: str = ""


def reset_display_rotation() -> None:
    """清空轮换状态（测试用；生产不需要）。"""
    global _LAST_MOTION_PICK
    _MOTION_ROTATION.clear()
    _EXPRESSION_ROTATION.clear()
    _LAST_MOTION_PICK = ""


def _rotating(kind: str, key: str, candidates: Sequence[str]) -> str:
    global _LAST_MOTION_PICK
    seq = [str(c) for c in candidates if str(c)]
    if not seq:
        return ""
    if len(seq) == 1:
        return seq[0]
    store = _MOTION_ROTATION if kind == "motion" else _EXPRESSION_ROTATION
    idx = store.get(key, 0)
    store[key] = idx + 1
    pick = seq[idx % len(seq)]
    if kind == "motion" and pick and pick == _LAST_MOTION_PICK:
        # 连续两轮同一动作 → 顺延到下一个候选（D-043b；只防"连续"，不防"重复"）
        pick = seq[(idx + 1) % len(seq)]
    if kind == "motion" and pick:
        _LAST_MOTION_PICK = pick
    return pick


def _pair_for_action(actions: Sequence[str]) -> List[str]:
    """LLM 已给动作标签时：用动作的固定搭配表情；没有搭配就空（动作自带表情）。

    用户 2026-11-23 修订后 ``uziuzi`` 组（01/02/03/04，含组标签 ``uziuzi`` 的 alias）**没有**
    任何搭配 → 一律返回空（不叠表情，依赖动作自带）。

    注意：**「空」只是本函数的结论**；负面/强情绪的空结果会被
    :func:`refine_for_display` 用 :func:`_negative_expression_for` 补上表情（用户 2026-12-01）。
    """
    for raw in reversed(list(actions or [])):
        tag = str(raw).strip().lower()
        base = re.sub(r"\d+$", "", tag)
        for key in (tag, base + "01" if base else ""):
            if key and key in MOTION_EXPRESSION_PAIRS:
                return list(MOTION_EXPRESSION_PAIRS[key])
        alias = _MOTION_ALIASES.get(base)
        if alias and alias in MOTION_EXPRESSION_PAIRS:
            return list(MOTION_EXPRESSION_PAIRS[alias])
    return []


def _negative_expression_for(
    emotion: str,
    available_expressions: Optional[Sequence[str]] = None,
) -> List[str]:
    """负面/强情绪的表情兜底（用户 2026-12-01）：**永不返回空**给负面情绪。

    * 情绪不在 :data:`NEGATIVE_EMOTIONS` → ``[]``（保留旧规则：动作自带表情，不叠）；
    * 在 → 取 :func:`_expressions_for` 里第一个可用表情（跳过 ``default`` 与
      :data:`EXPRESSION_BANNED`），例如 ``angry``/``annoyed`` → ``angry01``、
      ``sad`` → ``sad01``、``hurt`` → ``cry01``；
    * 给了 ``available_expressions``（S4 动态过滤）→ 逐个候选按
      :func:`resolve_expression` 解析（直接 → 家族 → 无），**绝不返回模型里没有的名字**；
      ``default`` 仍不参与负面兜底（用户要的是「有情绪的脸」，不是清空）。
    """
    key = str(emotion or "").strip().lower()
    if key not in NEGATIVE_EMOTIONS:
        return []
    index = None if available_expressions is None else _available_index(available_expressions)
    for raw in _expressions_for(key):
        tag = str(raw or "").strip()
        bare = _bare_expression(tag)
        if not bare or bare == "default" or bare in _BANNED_BARE_EXPRESSIONS:
            continue
        if index is None:
            return [tag]
        resolved = _resolve_with_index(tag, index, allow_default=False)
        if resolved:
            return [resolved]
    return []


def refine_for_display(
    behavior: Dict[str, Any],
    actions: Optional[Sequence[str]] = None,
    available_expressions: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """v2 展示规则（D-043，用户 2026-11-18 00:17 确认）：动作随机轮换 + 表情搭配。

    输入 = :func:`infer_emotion` / ``infer_emotion_or_none`` 的结果（原版候选表），输出：

    * ``motion_tags``：**单个**动作（先按情绪表随机轮换；``""`` → 本轮不播动作）；
    * ``expression_tags``：
        - LLM 已给动作标签 → 动作固定搭配（如 bye01→smile01）；
        - **动作没有搭配**（如 ``uziuzi`` 组）→ 旧规则「不叠表情」（动作自带表情）；
          **但负面/强情绪例外**（用户 2026-12-01，见 :func:`_negative_expression_for`）：
          angry/annoyed/sad/hurt/surprised 必须有对应表情，否则 pet 会一直保持 smile01；
        - 情绪动作在 :data:`MOTION_EXPRESSION_PAIRS` → 用搭配；
        - 情绪动作自带表情 → **空**（不叠；负面/强情绪同样按上面的例外补表情）；
        - 本轮无动作 → 按情绪表轮换出一个表情（如 calm→smile01）。

    这样动作之间会轮换（不会每轮都一样），且不会拿表情去盖动作自带的表演 ——
    只有「负面/强情绪 + 动作不在搭配表里」这一种情况会补表情，happy/calm 不会被每轮硬刷。

    ``available_expressions``（可选，S4 动态表情过滤）：
    当前模型 ``pet.ready.expression_names``。**默认 ``None`` = 完全旧行为**（不做任何过滤，
    候选原样进 ``expression_tags``，pet 端自己解析）。给了就保证 ``expression_tags`` 里
    **只有模型真实存在的表情**：每个候选按 :func:`resolve_expression` 解析（自身 → 同家族
    ``cry01``↔``cry03`` / ``smile01``↔``smile02`` / ``sad01``↔``sad02`` / ``serious01``↔
    ``serious02`` → ``default`` → 丢弃）；可用集为空时该字段为 ``[]``。
    动作链路、轮换规则、契约字段都**不变**。
    """
    data = dict(behavior or {})
    emotion = str(data.get("emotion") or FALLBACK_EMOTION)
    acts = [str(a) for a in (actions if actions is not None else data.get("source_actions") or [])]
    index = None if available_expressions is None else _available_index(available_expressions)

    if acts:                                     # LLM 显式动作：不再叠加情绪动作
        data["motion_tags"] = []
        expression = _pair_for_action(acts)
        if index is not None and expression:
            expression = _resolve_candidates(expression, index)
        if not expression:                       # 用户 2026-12-01：负面情绪不清空表情
            expression = _negative_expression_for(emotion, available_expressions)
        data["expression_tags"] = expression
        return data

    motion = _rotating("motion", emotion, _motions_for(emotion))
    expression: List[str] = []
    if motion:
        pairs = MOTION_EXPRESSION_PAIRS.get(motion)
        if pairs:
            pair = [pairs[-1] if emotion == "hurt" else pairs[0]]
            expression = _resolve_candidates(pair, index) if index is not None else pair
        else:
            # 无搭配 → 动作自带表情，留空；负面/强情绪例外（用户 2026-12-01）
            expression = _negative_expression_for(emotion, available_expressions)
    else:
        candidates = _expressions_for(emotion)
        if index is not None:
            candidates = _resolve_candidates(candidates, index)
            if len(candidates) > 1:              # 有真实表情时不要拿 default 参与轮换
                candidates = [tag for tag in candidates
                              if _bare_expression(tag) != "default"] or candidates
        expression = [_rotating("expression", emotion, candidates)] if candidates else []
    data["motion_tags"] = [motion] if motion else []
    data["expression_tags"] = expression
    return data



#: 兜底情绪（原版 ``EMOTION_BEHAVIOR.get(emotion, EMOTION_BEHAVIOR["calm"])`` 的 calm）。
FALLBACK_EMOTION = "calm"

#: 文本关键词表（12 组、**有序**；calm 没有关键词，只能由兜底得到）。照抄原版。
_EMOTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("shy", ("害羞", "脸红", "不好意思", "羞", "欸嘿", "诶嘿")),
    ("angry", ("生气", "气死", "笨蛋", "不许", "哼", "过分")),
    ("annoyed", ("烦", "讨厌", "真是的", "没办法", "无语")),
    ("sad", ("难过", "伤心", "哭", "呜", "低落", "寂寞")),
    ("hurt", ("受伤", "心痛", "委屈", "失望")),
    ("concerned", ("担心", "没事吧", "还好吗", "小心", "注意身体")),
    ("surprised", ("惊讶", "吓", "欸", "诶", "什么", "不会吧", "真的假的")),
    ("excited", ("太棒", "超开心", "最棒", "冲呀", "好耶", "哇")),
    ("happy", ("开心", "高兴", "喜欢", "可爱", "谢谢", "真好", "太好", "加油", "嘿嘿", "哈哈")),
    ("thoughtful", ("想想", "思考", "也许", "可能", "让我想")),
    ("tired", ("困", "累", "晚安", "睡", "哈欠")),
    ("soft", ("安心", "温柔", "没关系", "放心", "抱抱")),
)

#: 强度用的「连打感叹/问号」判定。照抄原版。
_INTENSE_PUNCT_RE = re.compile(r"[!！?？]{2,}")


# --------------------------------------------------------------------------- #
# 对外：行为表 / 推断
# --------------------------------------------------------------------------- #
def behavior_for(emotion: str) -> Dict[str, Any]:
    """取某情绪的行为（未知/空 → 兜底 ``calm``，与原版 ``EMOTION_BEHAVIOR.get`` 一致）。

    返回的是**契约命名**的副本：``expressions`` / ``motions`` / ``window_fx`` / ``tts_rate``。
    """
    key = str(emotion or "").strip().lower()
    if key not in EMOTION_BEHAVIOR:
        key = FALLBACK_EMOTION
    base = EMOTION_BEHAVIOR[key]
    return {
        "emotion": key,
        "expressions": _expressions_for(key),
        "motions": list(base["motions"]),
        # 原版键名 window → 契约字段名 window_fx（值不动）
        "window_fx": str(base["window"]),
        "tts_rate": float(base["tts_rate"]),
    }


def normalize_actions(actions: Optional[Sequence[str]]) -> List[str]:
    """归一化动作标签：``"[Smile]"`` → ``"smile"``（照抄原版 listcomp）。"""
    normalized: List[str] = []
    for action in actions or ():
        raw = str(action or "").strip()
        if not raw:
            continue
        normalized.append(raw.lower().strip("[]"))
    return normalized


def infer_emotion(text: str, actions: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """**一轮只调一次**：从「模型显式给的动作标签 + 台词」推断情绪行为。

    优先级照抄原版：

    1. **动作标签**（模型显式给的，取**倒数第一个**能识别的）→ 情绪；
    2. 文本关键词计分 → 情绪（命中词数最多者；平局取表里靠前的组）；
    3. 都没有 → 兜底 ``calm``（原版这里返回 ``{}``，差异见模块 docstring）。

    返回（**永远非空**，一轮对话因此恰好一个情绪事件）::

        {
          "emotion": str,                 # 13 个之一
          "intensity": int,               # 20–100（钳制过）
          "expression_tags": [str, ...],  # 表情候选（S2 取第一个能解析的）
          "motion_tags": [str, ...],      # 动作候选（同上）
          "window_fx": str,               # "" 或 hop/settle/back/forward/shake/wobble
          "tts_rate": float,              # 0.75–1.25，给 S3b 的 SpeakRequest.speed
          "source_actions": [str, ...],   # 推导所用的动作标签（原样回给 pet 做去重）
        }
    """
    body = str(text or "")
    normalized = normalize_actions(actions)
    emotion = _emotion_from_actions(normalized) or _emotion_from_text(body) or FALLBACK_EMOTION
    return _describe(emotion, body, normalized)


def infer_emotion_or_none(text: str, actions: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """原版语义：动作与文本都没信号时返回 ``{}``（「本轮不干预」）。

    brain 的正式路径用 :func:`infer_emotion`（永远有情绪）；这个函数留给
    「不想每轮都动表情」的调用方 / 对照原版行为用。
    """
    body = str(text or "")
    normalized = normalize_actions(actions)
    emotion = _emotion_from_actions(normalized) or _emotion_from_text(body)
    if not emotion:
        return {}
    return _describe(emotion, body, normalized)


def emotion_tts_rate(text: str, actions: Optional[Sequence[str]] = None) -> float:
    """只要语速倍率（照抄原版）；异常/空时 1.0，并钳制到 0.75–1.25。"""
    behavior = infer_emotion(text, actions)
    try:
        return max(0.75, min(1.25, float(behavior.get("tts_rate", 1.0))))
    except (TypeError, ValueError):
        return 1.0


# --------------------------------------------------------------------------- #
# 内部：照抄原版的判定 / 强度 / 语速缩放
# --------------------------------------------------------------------------- #
def _describe(emotion: str, text: str, normalized_actions: List[str]) -> Dict[str, Any]:
    intensity = _emotion_intensity(text, normalized_actions, emotion)
    base = EMOTION_BEHAVIOR.get(emotion, EMOTION_BEHAVIOR[FALLBACK_EMOTION])
    return {
        "emotion": emotion,
        "intensity": intensity,
        "expression_tags": _expressions_for(emotion),
        "motion_tags": list(base["motions"]),
        "window_fx": str(base["window"]),
        "tts_rate": _scaled_tts_rate(float(base["tts_rate"]), intensity),
        "source_actions": list(normalized_actions),
    }


def _emotion_from_actions(actions: List[str]) -> str:
    """从后往前找：最后一个动作标签最「新」，覆盖前面的。"""
    for action in reversed(actions):
        if action in ACTION_EMOTION:
            return ACTION_EMOTION[action]
        base = action.rsplit(".", 1)[0]              # "smile.mtn" / "smile.exp" → "smile"
        if base in ACTION_EMOTION:
            return ACTION_EMOTION[base]
    return ""


def _emotion_from_text(text: str) -> str:
    lowered = text.lower()
    best_emotion, best_score = "", 0
    for emotion, terms in _EMOTION_KEYWORDS:
        score = sum(1 for term in terms if term and term.lower() in lowered)
        if score > best_score:                       # 严格大于 => 先出现的组优先（表序即优先级）
            best_emotion, best_score = emotion, score
    return best_emotion


def _emotion_intensity(text: str, actions: List[str], emotion: str) -> int:
    """强度：基准 + 动作 + 连打标点 + 省略号 + 短句，最后钳到 [20, 100]（照抄原版）。"""
    intensity = 56 if emotion in {"calm", "thoughtful", "soft"} else 64
    if actions:
        intensity += 10                              # 有动作标签
    if _INTENSE_PUNCT_RE.search(text):
        intensity += 12                              # !! / ?? / ！？ 连打
    if any(mark in text for mark in ("...", "……")) and emotion in {"sad", "hurt", "shy", "tired"}:
        intensity += 8                               # 省略号 + 消极/害羞
    if len(text) <= 12 and emotion in {"shy", "surprised", "angry"}:
        intensity += 5                               # 短句 + 强情绪
    return max(20, min(100, intensity))


def _scaled_tts_rate(base_rate: float, intensity: int) -> float:
    """语速按强度二次缩放：82 分以上火力全开，结果钳到 0.75–1.25（照抄原版）。"""
    delta = base_rate - 1.0
    scale = max(0.45, min(1.0, intensity / 82.0))
    return round(max(0.75, min(1.25, 1.0 + delta * scale)), 3)


#: 契约里的合法 window_fx 枚举（从 ``shared.contracts`` 取，避免 S4 自己抄一份又抄错）。
WINDOW_FX_ENUM: tuple[str, ...] = tuple(WINDOW_FX_KINDS)
