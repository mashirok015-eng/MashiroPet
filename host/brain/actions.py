"""动作标签：解析 / 半截缓冲 / 剔除 / 词表。

三个用途
--------
1. **文本卫生（现在就做）**：``[smile]`` 这类标签绝不能当台词念出来，也不能进 TTS。
   流式时 ``[sm`` 会被切成两块 SSE，不缓冲就会漏标或把半截标签念出去。
2. **数据留存（现在就做）**：标签抽出来带进 ``AssistantTurn.actions``，
   表情/动作联调时直接消费，不用回头改生成逻辑。
3. **词表（现在就做，保守）**：动作表要进 system prompt（人设要求最后加标签）。
   双源合并 = ``pet.ready`` 的模型真实动作 ∩ ``resources/prompt.json`` 的人写释义。

⚠ 契约 v2 未冻结的字段（task-cards §3）
--------------------------------------
``pet.ready.motion_groups``（⏳A2）还没冻结，所以 :func:`group_motion_names` 是
**占位实现**：拿不到 ``motion_groups`` 时按名字前缀分组（``smile01`` → ``smile``）。
契约 v2 到位后，把 :func:`groups_from_ready` 的第一分支换成读 ``payload["motion_groups"]``
即可 —— 名字由 S2 定，S4 不自己造字段。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

log = logging.getLogger("brain.actions")

ACTION_PATTERN = re.compile(r"\[([^\]]+)\]")
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]+$")
#: 尾部「像半截标签」的片段：``[`` + 标签字符集，直到文本末尾（P0-1/G2）。
#: 例：``"你好[smi"`` → 片段 ``"[smi"``。注意**只认 ASCII 标签字符**，
#: 普通文本里的 ``[世界`` 不匹配，不会被误删。
_PARTIAL_TAG_RE = re.compile(r"\[[A-Za-z0-9_.\-]*$")
_MOC3_PREFIX = "mtn_"
_MOC3_SUFFIXES = ("_c", "_l", "_r")

#: 站姿/待机，不列进「动作表」（列了模型会每句都发 [idle]）
EXCLUDED_GROUPS = {"idle", "idle01", "default"}

#: 动作名的同义词簇（``thinking`` 在真白模型里叫 ``nf``/``nnf``/``thinking01``）
ALIASES: Dict[str, Tuple[str, ...]] = {
    "thinking": ("nf", "nnf", "thinking", "eeto", "odoodo"),
}


def base_group_name(name: str) -> str:
    """分组/动作名归一：``mtn_smile01_C`` → ``smile``；``nf_left01`` → ``nf_left``。"""
    low = str(name or "").strip().lower()
    for suffix in _MOC3_SUFFIXES:
        if low.endswith(suffix):
            low = low[: -len(suffix)]
            break
    if low.startswith(_MOC3_PREFIX):
        low = low[len(_MOC3_PREFIX):]
    return re.sub(r"[_\-\s]*\d+$", "", low) or str(name or "").strip().lower()


def is_excluded_group(name: str) -> bool:
    return base_group_name(name) in {g.lower() for g in EXCLUDED_GROUPS}


# --------------------------------------------------------------------------- #
# 1) 解析 / 剔除 / 半截缓冲
# --------------------------------------------------------------------------- #
def parse_action_tags(text: str) -> List[str]:
    """抽全部完整标签，去重保序；``[DONE]`` 与非法字符的丢掉。"""
    source = str(text or "").replace("[DONE]", "")
    out: List[str] = []
    seen = set()
    for tag in ACTION_PATTERN.findall(source):
        tag = tag.strip()
        if tag.lower() in ("done", "d o n e"):
            continue
        if not _TOKEN_PATTERN.match(tag):
            continue
        if tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
    return out


def strip_action_tags(text: str) -> str:
    """去掉完整标签（半截标签不在这里处理，见 :class:`TagStreamFilter`）。"""
    return ACTION_PATTERN.sub("", str(text or ""))


def is_partial_tag_fragment(text: str) -> bool:
    """``text`` 整体是不是一个**未闭合**的标签片段（如 ``"[smi"``）。

    P0-1/G2：流式最后一帧可能停在 ``"[smi"``。它既不是完整标签（不该进
    ``actions``），也**不是台词**（不该进气泡/TTS）。所以 :meth:`TagStreamFilter.flush`
    直接丢弃它；:func:`host.brain.postprocess.clean_reply` 另有尾部落网兜底。
    """
    return bool(_PARTIAL_TAG_RE.fullmatch(str(text or "")))


def consume_stream_action_tags(buffer: str, chunk: str) -> Tuple[List[str], str]:
    """纯函数版（参照 bot 原样）：返回 (完整标签, 需要扣到下一块的半截)。

    流式下 ``[sm`` + ``ile]`` 必须拼起来再解析，否则半截标签会被当正文。
    """
    source = str(buffer or "") + str(chunk or "")
    next_buffer = ""
    complete = source
    last_open = source.rfind("[")
    if last_open >= 0 and source.find("]", last_open + 1) < 0:
        fragment = source[last_open:]
        if re.fullmatch(r"\[[A-Za-z0-9_.\-]*", fragment):
            complete = source[:last_open]
            next_buffer = fragment
    return parse_action_tags(complete), next_buffer


class TagStreamFilter:
    """增量过滤器：``feed()`` 进原文，出 (可见文本, 本块完整标签)。回合结束调 ``flush()``。

    可见文本里既没有完整标签，也没有半截标签 —— 这是「半截标签不会进 TTS」的实现：
    ``[sm`` 先扣住，等下一块拼成 ``[smile]`` 再交出来。

    P0-1/G2（2026-12-01）：流结束时扣住的那半截**直接丢弃**（以前 ``flush`` 会把它当正文
    吐出去 → ``feed("你好[smi")`` 后气泡/TTS 出现 ``[smi``）。孤立 ``[`` 也同理；
    正常正文（不含未闭合 ASCII 标签片段）不受影响。

    ``rejected`` 收的是「模型想当标签、但字符集不合法」的内容（如 ``[微笑]``），
    供上层降级成真动作用（验收：中文标签要降级为随机动作）。
    """

    def __init__(self) -> None:
        self._buffer = ""
        self.rejected: List[str] = []

    @staticmethod
    def _split(source: str) -> Tuple[List[str], List[str]]:
        valid = parse_action_tags(source)
        invalid: List[str] = []
        for token in ACTION_PATTERN.findall(str(source or "").replace("[DONE]", "")):
            tag = token.strip()
            if not tag or tag.lower() in ("done", "d o n e"):
                continue
            if not _TOKEN_PATTERN.match(tag) and tag not in invalid:
                invalid.append(tag)
        return valid, invalid

    def feed(self, chunk: str) -> Tuple[str, List[str]]:
        source = self._buffer + str(chunk or "")
        self._buffer = ""
        last_open = source.rfind("[")
        if last_open >= 0 and source.find("]", last_open + 1) < 0:
            fragment = source[last_open:]
            if re.fullmatch(r"\[[A-Za-z0-9_.\-]*", fragment):
                self._buffer = fragment
                source = source[:last_open]
        valid, invalid = self._split(source)
        for tag in invalid:
            if tag not in self.rejected:
                self.rejected.append(tag)
        return strip_action_tags(source), valid

    def flush(self) -> Tuple[str, List[str]]:
        rest, self._buffer = self._buffer, ""
        # P0-1/G2：尾部的未闭合标签片段不是台词。以前这里走 ``strip_action_tags``
        # 原样返回 ``"[smi"``，会漏进气泡与 TTS；现在整段丢弃（前面的正常文本照常返回）。
        if rest and is_partial_tag_fragment(rest):
            log.debug("flush 丢弃尾部未闭合标签片段：%r", rest)
            rest = ""
        valid, invalid = self._split(rest)
        for tag in invalid:
            if tag not in self.rejected:
                self.rejected.append(tag)
        return strip_action_tags(rest), valid


# --------------------------------------------------------------------------- #
# 2) 词表（双源合并）
# --------------------------------------------------------------------------- #
@dataclass
class ActionVocabulary:
    """给 prompt 用的动作词表。``tags`` 是让模型输出的标签，``groups`` 是模型真实分组。"""

    tags: List[str] = field(default_factory=list)
    groups: Dict[str, List[str]] = field(default_factory=dict)
    glosses: Dict[str, str] = field(default_factory=dict)
    identity: str = ""
    experience: str = ""
    format: str = "moc"
    source: str = ""
    excluded: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.tags)

    def contains(self, tag: str) -> bool:
        low = str(tag or "").strip().lower()
        return any(low == t.lower() for t in self.tags)

    def group_for(self, tag: str) -> str:
        """标签 → 分组名（moc3 下 ``mtn_smile01_C`` → ``mtn_smile``）。"""
        low = str(tag or "").strip().lower()
        if low in {g.lower() for g in self.groups}:
            return next(g for g in self.groups if g.lower() == low)
        for group, names in self.groups.items():
            if any(low == n.lower() for n in names):
                return group
        return ""

    def resolve(self, tag: str) -> str:
        """模糊兜底：模型给了 ``smile01``/``[smile]``/同义词，也要能落到词表里的标签。"""
        raw = str(tag or "").strip().strip("[] \t\n")
        if not raw:
            return ""
        if self.contains(raw):
            return next(t for t in self.tags if t.lower() == raw.lower())
        low = raw.lower()
        # ① 同义词簇（thinking → nf/nnf/…）
        for canonical, clusters in ALIASES.items():
            if low == canonical or low in clusters:
                for candidate in clusters:
                    hit = next((t for t in self.tags if t.lower() == candidate), "")
                    if hit:
                        return hit
        # ② 前缀：smile → smile01 所在组的标签
        for tag in self.tags:
            if tag.lower().startswith(low) or low.startswith(tag.lower()):
                return tag
        # ③ 动作名 → 分组
        group = self.group_for(raw)
        if group:
            hit = next((t for t in self.tags if t.lower() == group.lower()), "")
            if hit:
                return hit
        return ""


def normalize_tag(tag: str) -> str:
    value = str(tag or "").strip()
    value = value.strip("[] \t\r\n")
    value = value.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return value.strip()


def group_motion_names(names: Iterable[str]) -> Dict[str, List[str]]:
    """**兜底**分组（只在 S2 的 ``pet.naming`` 不可导入时才用）。

    契约 §2.6 把归一化规则交给 S2（``pet/naming.build_motion_groups``），这里按同一套
    规则的简化版实现，只为了让「pet 包还没落地」的离线自证也能出动作表 ——
    **不是第二套权威归一化**，能 import ``pet.naming`` 时永远优先用它。
    """
    groups: Dict[str, List[str]] = {}
    for name in names or ():
        text = str(name or "").strip()
        if not text:
            continue
        low = text.lower()
        base = low
        for suffix in _MOC3_SUFFIXES:
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        base = re.sub(r"[_\-\s]*\d+$", "", base) or low
        base = re.sub(r"[_\-\s]*\d+$", "", base) or base
        groups.setdefault(base, []).append(text)
    return groups


def groups_from_ready(payload: Optional[dict]) -> Tuple[Dict[str, List[str]], str]:
    """从 ``pet.ready`` 取分组。返回 (groups, source_note)。

    契约 v2：有 ``motion_groups`` 就**原样用**（S2 已按 §2.6 归一化，S4 不再处理一次）；
    没有（M0 的 pet 就不发）就退兜底，**不许报错、不许空掉动作表**。
    """
    payload = payload or {}
    frozen = payload.get("motion_groups")
    if isinstance(frozen, dict) and frozen:
        groups = {
            str(k): [str(x) for x in (v or []) if str(x).strip()]
            for k, v in frozen.items()
            if str(k).strip()
        }
        return {k: v for k, v in groups.items() if v}, "pet.ready.motion_groups(v2)"
    names = [str(n) for n in (payload.get("motion_names") or []) if str(n).strip()]
    if not names:
        return {}, "none"
    # 兜底优先复用 S2 的归一化（同一条规则，不许两边分叉）
    try:
        from pet.naming import build_motion_groups  # noqa: PLC0415（只在缺字段时才需要）

        groups = build_motion_groups(names)
        if groups:
            return groups, "fallback:pet.naming.build_motion_groups(⏳无 motion_groups)"
    except Exception:                            # noqa: BLE001  pet 包不可导入
        pass
    return group_motion_names(names), "fallback:local-digit-strip(⏳无 motion_groups)"


def load_prompt_json(path: Optional[str | Path] = None) -> Optional[dict]:
    """读 ``resources/prompt.json``（源 B：62 角色的 identity/action_rules/tags）。

    这份文件目前不在工作区（只在 APK 的 ``assets/`` 里），缺失时**安静降级**，
    由 :func:`build_vocabulary` 退回「只用模型真实动作 + 不编释义」。
    """
    if path:
        candidate = Path(path)
    else:
        from shared.paths import app_root

        candidate = app_root() / "resources" / "prompt.json"
    if not candidate.exists():
        return None
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception as exc:                         # noqa: BLE001
        log.warning("prompt.json 读取失败（忽略）：%s", exc)
        return None
    return data if isinstance(data, dict) else None


def load_glossary_entries(path: Optional[str | Path] = None) -> Dict[str, Dict[str, str]]:
    """读 ``resources/motion_glossary.json`` 的**原始条目**（含 ``confidence``）。

    结构（首脑归位时的实际形状）::

        {"_meta": {...}, "tags": {"smile": {"meaning": "微笑", "emotion": "happy",
                                           "source": "PROMPT.md", "confidence": "high"}, …}}

    也兼容扁平写法 ``{"smile": "微笑"}``（confidence 记 ``unknown``）。
    """
    if path:
        candidate = Path(path)
    else:
        from shared.paths import app_root

        candidate = app_root() / "resources" / "motion_glossary.json"
    if not candidate.exists():
        return {}
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception as exc:                         # noqa: BLE001
        log.warning("motion_glossary.json 读取失败（忽略）：%s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    table = data.get("tags") if isinstance(data.get("tags"), dict) else data
    out: Dict[str, Dict[str, str]] = {}
    for key, value in table.items():
        name = str(key or "").strip().lower()
        if not name or name.startswith("_"):
            continue
        if isinstance(value, dict):
            entry = {
                "meaning": str(value.get("meaning") or value.get("gloss") or "").strip(),
                "emotion": str(value.get("emotion") or "").strip(),
                "source": str(value.get("source") or "").strip(),
                "confidence": str(value.get("confidence") or "unknown").strip().lower(),
            }
        else:
            entry = {"meaning": str(value or "").strip(), "emotion": "", "source": "", "confidence": "unknown"}
        if entry["meaning"]:
            out[name] = entry
    return out


def load_glossary(path: Optional[str | Path] = None, *, include_inferred: bool = False) -> Dict[str, str]:
    """``{tag: 中文释义}``。默认**丢掉 confidence=inferred** 的条目。

    首脑在 D-004 里点明：``inferred`` 那 8 条是按命名惯例推断的，**别当权威用**。
    释义进的是 system prompt，模型会照着它挑动作，所以宁可少一条也不给错的。
    """
    entries = load_glossary_entries(path)
    out: Dict[str, str] = {}
    skipped = 0
    for tag, meta in entries.items():
        if not include_inferred and meta.get("confidence") == "inferred":
            skipped += 1
            continue
        if meta.get("meaning"):
            out[tag] = meta["meaning"]
    if skipped:
        log.info("motion_glossary：跳过 %d 条 confidence=inferred 的释义（D-004）", skipped)
    return out


def build_vocabulary(
    *,
    character_id: str = "",
    ready_payload: Optional[dict] = None,
    prompt_data: Optional[dict] = None,
    glossary: Optional[Dict[str, str]] = None,
    core_tags: Optional[Sequence[str]] = None,
    model_format: str = "",
    enabled_motions: Optional[Sequence[str]] = None,
) -> ActionVocabulary:
    """双源合并（``ARCHITECTURE.md`` §10.4）。

    * 源 A = ``pet.ready`` 的真实动作（当前模型有什么）；
    * 源 B = ``prompt.json`` 的人写释义与标签；
    * 合并 = 以 A 为准过滤 B；B 里没有的组只在有释义时补进去；再没有就只列名字。

    ``enabled_motions``（D-043，用户 2026-11-18 锁定）：只允许这些**具体动作文件名**进词表。
    给了它之后：
    * 混合分组（如 ``nf`` 组里只有 ``nf03`` 可用）→ 丢掉组名，改用具体动作名（``nf03``）；
    * 整组都不可用（如 ``serious``）→ 整组剔除并记录进 ``excluded``；
    * 全部可用 → 原样保留组名。
    """
    groups, note = groups_from_ready(ready_payload)
    payload = ready_payload or {}
    motion_names = [str(n) for n in (payload.get("motion_names") or [])]
    fmt = str(model_format or payload.get("model_format") or "").lower()
    if not fmt:
        fmt = "moc3" if any(n.lower().startswith(_MOC3_PREFIX) for n in motion_names) else "moc"

    prompt_data = prompt_data if prompt_data is not None else load_prompt_json()
    glossary = dict(glossary if glossary is not None else load_glossary())
    chars = (prompt_data or {}).get("characters") or {}
    entry = chars.get(character_id) or {}

    b_tags = [normalize_tag(t).lower() for t in (entry.get("tags") or []) if str(t).strip()]
    identity = str(entry.get("identity") or "").strip()
    experience = str(entry.get("action_rules") or "").strip()

    excluded: List[str] = []
    if groups:
        # 源 A 就绪：以 A 为准过滤 B（模型里没有的动作绝不列给模型）
        group_keys = {g.lower() for g in groups}
        base_keys = {base_group_name(g) for g in groups}
        allowed: List[str] = []
        for tag in b_tags:
            if tag.endswith(".exp"):
                continue                             # prompt.json 里混着表情名，不是动作组
            if is_excluded_group(tag):
                excluded.append(tag)
                continue
            if (tag in group_keys or base_group_name(tag) in base_keys) and tag not in allowed:
                allowed.append(tag)
        if not allowed:
            # B∩A = 空（或源 B 缺失）：只列模型真实动作，不编释义
            allowed = [g for g in groups if not is_excluded_group(g)]
        # B 没写、但有释义的真实分组：补进去（释义来自 motion_glossary.json）
        for group in groups:
            low = group.lower()
            if low in allowed or base_group_name(group) in {base_group_name(a) for a in allowed}:
                continue
            if is_excluded_group(group):
                if group not in excluded:
                    excluded.append(group)
                continue
            if base_group_name(group) in glossary:
                allowed.append(low)
        tags: List[str] = list(allowed)
        if fmt == "moc3" and allowed:
            # moc3 直接给真实动作名（原版也是这么做的），分组只用来查释义
            names: List[str] = []
            for group, members in groups.items():
                if group.lower() in {t.lower() for t in allowed}:
                    names.extend(members)
            if names:
                tags = names
        source = "pet.ready(⏳A2 %s) ∩ prompt.json" % note if b_tags else "pet.ready(⏳A2 %s)" % note
        gloss_source: Dict[str, str] = {}
        for tag in allowed:
            gloss_source[tag.lower()] = (
                glossary.get(tag.lower()) or glossary.get(base_group_name(tag), "")
            )
        if fmt == "moc3":
            gloss_source = {
                t.lower(): glossary.get(base_group_name(t), "") or glossary.get(t.lower(), "")
                for t in tags
            }
    else:
        # 源 A 缺失（S2 还没跑起来）：退回源 B / core_tags，保证 prompt 可生成
        # P1-5：``*.exp`` 是表情名（prompt.json 里混着），不是动作组；缺源 A 时也
        # 不许漏进动作表（否则模型会对着表情发动作标签）。
        base_tags = [t for t in b_tags
                     if t not in EXCLUDED_GROUPS and not t.endswith(".exp")]
        excluded = [t for t in b_tags
                    if t in EXCLUDED_GROUPS or t.endswith(".exp")]
        if not base_tags:
            base_tags = [normalize_tag(t).lower() for t in (core_tags or ()) if normalize_tag(t)]
            source = "core_tags(no pet.ready/prompt.json)"
        else:
            source = "prompt.json(no pet.ready)"
        tags = list(dict.fromkeys(base_tags))
        gloss_source = {t.lower(): glossary.get(t.lower(), "") for t in tags}

    glosses = {k: v for k, v in gloss_source.items() if v}
    tags = [str(t) for t in tags]
    if enabled_motions:
        allowed_set = {str(m).strip().lower() for m in enabled_motions if str(m).strip()}
        kept: List[str] = []
        for tag in tags:
            low = tag.lower()
            if fmt == "moc3":
                if low in allowed_set:
                    kept.append(tag)
                elif tag not in excluded:
                    excluded.append(tag)
                continue
            members = [str(m).lower() for m in (groups.get(tag) or [])]
            if not members:
                # 不是分组名（已经是具体动作名）：直接按白名单判
                if low in allowed_set:
                    kept.append(tag)
                elif tag not in excluded:
                    excluded.append(tag)
                continue
            ok = [m for m in members if m in allowed_set]
            if not ok:
                if tag not in excluded:
                    excluded.append(tag)
            elif len(ok) == len(members):
                kept.append(tag)
            else:
                # 混合分组：只把可用的具体动作名列给模型（如 nf 组 → nf03）
                dropped = [m for m in members if m not in allowed_set]
                for member in ok:
                    if member not in {k.lower() for k in kept}:
                        kept.append(member)
                        glosses.setdefault(member, glossary.get(base_group_name(member), ""))
                if tag not in excluded:
                    excluded.append(tag)
                log.debug("动作词表：分组 %r 混合可用/禁用（禁用 %s）→ 改用具体动作 %s",
                          tag, dropped, ok)
        tags = list(dict.fromkeys(kept))
    return ActionVocabulary(
        tags=tags,
        groups=groups,
        glosses=glosses,
        identity=identity,
        experience=experience,
        format=fmt,
        source=source,
        excluded=excluded,
    )
