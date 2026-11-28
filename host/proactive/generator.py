"""主动台词生成：拼 **≤1200 字**上下文 → 调 **1 次** aux 模型 → 解析 1–2 句 + 0–1 动作（M4 · D-049）。

流程（验收 5/6/7）
-----------------
1. 拼上下文（**总上下文 ≤ ``proactive.max_context_chars``=1200 字**，超了按优先级截断并打日志）：
   人设摘要（brain 只读）+ 最近对话摘要（MemoryDB 只读）+ 关系状态（只读）+ ``state_block``
   + ``scene_block``（S5 情景：时段 + 当前在做什么；**ephemeral，不写 DB/记忆库**）
   （≤400 字，来自 senses）+ 规则 ``tone`` + ``NO_SPEAK`` 选项 + **隐私约束**；
2. 调 **一次** aux 模型（``LLMClient.complete``，非流式；失败/超时 → 预置文案）；
3. 解析：``NO_SPEAK`` → 本次静默；否则 1–2 句台词 + 0–1 个 ``[tag]`` 动作；清洗掉
   括号动作描写/引号/多余句子；**台词不得出现进程名/窗口标题**（命中黑名单 → 换预置文案）；
4. 失败/超时/解析不了 → ``proactive.fallback_lines`` 预置文案（保证「半夜提醒」永远能说出口）。

预算（用户重点：别把感知变成 token 洪水）
----------------------------------------
* 只有「规则命中且过冷却」才走到这里 → **一次主动 = 一次 aux 调用**；
* 正常对话回合**不经过本模块**，也不会注入 senses；
* ``state_block`` 与上下文长度都断言 ≤ 预算，日志打 ``chars`` / ``est_tokens``。

与 brain 的关系：**只读**。生成器只拿 ``brain.llm``（现有 LLMClient）与人设/关系/最近对话的
只读文本，自带 prompt，**不塞进正常对话的 system prompt、不改 host/brain/**。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .rules import Rule

log = logging.getLogger("proactive.generator")

__all__ = [
    "ProactiveGenerator", "ProactiveLine", "build_recent_context",
    "build_relationship_context", "banned_from_snapshot", "DEFAULT_FALLBACKS",
]

#: 生成上下文预算（与 shared/config.py 的 proactive.max_context_chars 一致）
DEFAULT_MAX_CONTEXT_CHARS = 1200
#: 台词长度上限（1–2 句；超了截断）
MAX_LINE_CHARS = 120
#: 单次生成输出上限（1–2 句中文 ≈ 30–60 token；160 足够且便宜）
MAX_OUTPUT_TOKENS = 160
#: 同一次生成里允许的动作标签数（设计：0–1 个）
MAX_ACTIONS = 1

_ACTION_RE = re.compile(r"\[\s*([A-Za-z_][A-Za-z0-9_]{0,31})\s*\]")
_STAGE_RE = re.compile(r"[（(][^）)]{0,40}[）)]")
_SENTENCE_END_RE = re.compile(r"[。！？!?…]+")
_QUOTES = "\"'“”‘’「」『』『』"
_NO_SPEAK_RE = re.compile(r"^[\s\-—_:：\"'“”‘’「」]*NO[_ ]?SPEAK[\s。.!！?？~～]*$", re.I)
_EXE_RE = re.compile(r"[\w.-]+\.(?:exe|dll|bat|cmd)\b", re.I)

#: 没有配置 fallback_lines 时的按规则兜底（保证失败也「能说出口」）
DEFAULT_FALLBACKS: Dict[str, str] = {
    "morning": "（她朝你挥挥手）……早上好。",
    "water": "（她轻声提醒）……记得喝口水哦。",
    "sedentary": "（她轻轻拉了拉你的袖子）……起来活动一下吧。",
    "late_night": "（她有点担心地看着你）……很晚了，早点休息好不好。",
    "bedtime": "（她打了个小小的哈欠）……该睡觉啦。",
    # 2026-11-28 问候（kind=startup / return）：失败时也要像「打个招呼/欢迎回来」，
    # 不能落到通用的「还在忙呀/记得喝水」（那两句当问候很怪）。
    "startup": "（她抬起头，朝你轻轻挥了挥手）……我在这儿呢。",
    "return": "（她看到你回来，肩膀放松了一点）……你回来啦。",
}
GENERIC_FALLBACK = "（她歪着头看了看你）……我在这里哦。"

#: 问候 kind → shared/config.py 里的配置分组（用于读「按 kind 专用」的 fallback_lines）
GREETING_FALLBACK_GROUP: Dict[str, str] = {
    "startup": "proactive.startup_greeting",
    "return": "proactive.return_greeting",
}

PRIVACY_RULE = (
    "台词里**不要出现**任何程序名、进程名（*.exe）、窗口标题或文件名；也不要提你在看什么程序，"
    "只用「你还在忙」「屏幕」这类泛称。"
)


@dataclass
class ProactiveLine:
    """一次主动生成的结果（可直接交给宿主发送管线）。"""

    text: str = ""
    action: str = ""
    speak: bool = False
    source: str = "llm"                 # llm / fallback / fallback_privacy / no_speak
    prompt_chars: int = 0
    est_tokens: int = 0
    usage: Dict[str, Any] = field(default_factory=dict)
    model: str = ""
    latency_ms: int = 0
    error: str = ""

    def brief(self) -> str:
        return "source=%s speak=%s text=%r action=%r chars=%d est_tokens=%d" % (
            self.source, self.speak, self.text, self.action,
            self.prompt_chars, self.est_tokens)


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _trim(text: str, limit: int) -> str:
    """压掉空白并截到 ``limit`` 字（不加省略号，用于分段预算）。"""
    body = _collapse(text)
    if len(body) <= limit:
        return body
    return body[: max(0, limit - 1)] + "…"


def _estimate_tokens(text: str) -> int:
    try:
        from host.brain.llm_client import estimate_tokens as _est

        return int(_est(text))
    except Exception:                                            # noqa: BLE001
        return max(1, int(round(len(text) * 0.62)))


# --------------------------------------------------------------------------- #
# 只读上下文：最近对话 / 关系（MemoryDB 的现有读接口；不改 db）
# --------------------------------------------------------------------------- #
def build_recent_context(
    db: Any,
    character: str,
    *,
    limit: int = 8,
    turns: int = 4,
    per_text: int = 60,
) -> str:
    """从 MemoryDB 读最近 ``turns`` 轮（≈``limit`` 条）压成一段摘要（只读）。"""
    if db is None:
        return ""
    try:
        conv_id = db.ensure_conversation(character, title="")
        rows = db.recent_messages(conv_id, limit=max(2, int(limit)))
    except Exception as exc:                                     # noqa: BLE001
        log.debug("[proactive] 最近对话读取失败（忽略）：%s", exc)
        return ""
    lines: List[str] = []
    for row in rows:
        role = str(row.get("role") or "")
        content = _trim(str(row.get("content") or ""), per_text)
        if not content:
            continue
        if role == "user":
            lines.append("用户：" + content)
        elif role == "assistant":
            lines.append("她：" + content)
    if not lines:
        return ""
    # 只留最后 turns*2 条（≈turns 轮）
    return "\n".join(lines[-max(2, turns * 2):])


def build_relationship_context(db: Any, character: str, *, user_key: str = "__default__",
                               summary_chars: int = 28) -> str:
    """关系状态一行（只读）：亲密度/信任/熟悉度/心情（+ 可选摘要）。"""
    if db is None:
        return ""
    try:
        rel = db.get_relationship_state(character, user_key=user_key or "__default__")
    except Exception as exc:                                     # noqa: BLE001
        log.debug("[proactive] 关系状态读取失败（忽略）：%s", exc)
        return ""
    if not isinstance(rel, dict):
        return ""
    parts = [
        "亲密度 %s" % rel.get("affection", 50),
        "信任 %s" % rel.get("trust", 50),
        "熟悉度 %s" % rel.get("familiarity", 0),
        "心情 %s" % (rel.get("mood") or "calm"),
    ]
    text = "关系：" + "｜".join(parts)
    summary = _trim(str(rel.get("summary") or ""), summary_chars)
    if summary:
        text += "｜" + summary
    return text


def banned_from_snapshot(snapshot: Optional[Dict[str, Any]]) -> List[str]:
    """从感知快照里取「不能出现在台词里」的词：exe 名 / exe 词干 / 窗口标题。"""
    banned: List[str] = []
    snap = snapshot or {}

    def _add(value: Any, *, min_len: int = 3) -> None:
        text = str(value or "").strip()
        if len(text) < min_len:
            return
        if text not in banned:
            banned.append(text)

    exe = str(snap.get("exe") or snap.get("process") or "").strip()
    if exe:
        _add(exe)
        stem = exe.rsplit(".", 1)[0]
        _add(stem)
    title = str(snap.get("title") or "").strip()
    if title:
        _add(title, min_len=2)
        for token in re.split(r"[\s\-–—|/\\:：·]+", title):
            token = token.strip()
            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", token))
            if len(token) >= (2 if has_cjk else 3):
                _add(token, min_len=2 if has_cjk else 3)
    recent = snap.get("recent") or []
    if isinstance(recent, (list, tuple)):
        for row in recent[-2:]:
            if isinstance(row, dict):
                _add(row.get("exe") or row.get("process") or "")
    return banned


# --------------------------------------------------------------------------- #
# 生成器
# --------------------------------------------------------------------------- #
class ProactiveGenerator:
    """一次主动触发 = 一次 aux 生成（上下文 ≤1200 字）。"""

    def __init__(
        self,
        llm: Any,
        cfg: Any = None,
        *,
        character: str = "",
        display_name: str = "",
        user_name: str = "浅仓月",
        fallback_lines: Optional[Sequence[str]] = None,
        max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> None:
        self.llm = llm
        self.cfg = cfg
        self.character = str(character or "")
        self.display_name = str(display_name or self.character or "她")
        self.user_name = str(user_name or "浅仓月")
        self.max_context_chars = max(240, int(max_context_chars))
        self.max_output_tokens = max(16, int(max_output_tokens))
        lines = [str(x).strip() for x in (fallback_lines or []) if str(x).strip()]
        if not lines and cfg is not None:
            try:
                raw = cfg.get("proactive.fallback_lines", []) or []
                lines = [str(x).strip() for x in raw if str(x).strip()]
            except Exception:                                    # noqa: BLE001
                lines = []
        self.fallback_lines: List[str] = lines

    # -- 装配 ---------------------------------------------------------------
    def build_messages(
        self,
        cue: ProactiveCueLike,
        state_block: str,
        *,
        persona: str = "",
        recent: str = "",
        relationship: str = "",
        allowed_actions: Optional[Sequence[str]] = None,
        scene_block: str = "",
    ) -> Tuple[List[Dict[str, str]], Dict[str, int]]:
        """拼 system+user，返回 (messages, 统计)；**保证总字符 ≤ max_context_chars**。"""
        action_hint = "、".join(list(allowed_actions or [])[:8]) or "如 smile/thinking01"
        system_text = _trim(
            "你是%s，正在和%s相处。只输出她**这一刻会说的台词**：1–2 句口语，短一点。"
            "不要写神态/心理/旁白，不要用括号或星号；不要解释设定，不要提 AI/模型/程序。%s"
            "可以带 0–1 个方括号动作标签（例如 [%s]）放在句首或句尾。"
            "如果你觉得此刻不该开口，就只输出 NO_SPEAK。"
            % (self.display_name, self.user_name, PRIVACY_RULE, action_hint),
            min(320, max(120, self.max_context_chars // 3)),
        )
        persona_text = _trim(persona, min(160, max(60, self.max_context_chars // 8)))
        if persona_text:
            system_text += "\n【人设片段】" + persona_text

        sections: List[Tuple[str, str, int]] = [
            ("【此刻】", _trim(state_block, 380), 380),
            ("【情境】", _trim(scene_block, 220), 220),
            ("【最近】", _trim(recent, 240), 240),
            ("【关系】", _trim(relationship, 100), 100),
            ("【这次】", _trim(self._cue_hint(cue), 120), 120),
            ("【要求】", "1–2 句，只说话；【情境】只用于判断场景与语气，不要复述；不要提到具体程序/窗口/文件名。", 120),
        ]
        budget = self.max_context_chars - len(system_text)
        user_text = self._assemble_user(sections, budget)
        # 极端情况（system 就快吃满预算）：硬截
        if len(system_text) + len(user_text) > self.max_context_chars:
            user_text = _trim(user_text, max(0, self.max_context_chars - len(system_text)))
        stats = {
            "chars": len(system_text) + len(user_text),
            "system_chars": len(system_text),
            "user_chars": len(user_text),
            "state_block_chars": len(_trim(state_block, 380)),
            "scene_block_chars": len(_trim(scene_block, 220)),
        }
        stats["est_tokens"] = _estimate_tokens(system_text + user_text)
        return [
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_text},
        ], stats

    @staticmethod
    def _assemble_user(sections: List[Tuple[str, str, int]],
                       budget: int) -> str:
        """按预算拼 user 内容：不够时优先缩最长的弹性段（最近 > 关系 > 此刻）。"""
        items = [[label, text, cap] for label, text, cap in sections]
        def _total() -> int:
            return sum(len(label) + len(text) + 1 for label, text, _cap in items)
        while _total() > budget:
            flexible = [item for item in items if item[0] in ("【最近】", "【关系】", "【此刻】", "【情境】")]
            if not flexible:
                break
            # 选当前最长的弹性段缩 20%
            target = max(flexible, key=lambda item: len(item[1]))
            current = len(target[1])
            new_len = max(24, int(current * 0.8))
            if new_len >= current:
                new_len = current - 8
            target[1] = target[1][:new_len]
            if len(target[1]) <= 8:
                target[1] = ""
        return "\n".join(("%s%s" % (label, text)).rstrip("：") if text else label
                         for label, text, _cap in items)

    def _cue_hint(self, cue: ProactiveCueLike) -> str:
        urgency_text = {"high": "重要", "normal": "自然", "low": "轻"}.get(
            str(cue.urgency or "normal"), "自然")
        return "%s（紧急度=%s，语气：%s）" % (
            str(cue.kind or cue.rule_id or "关心"), urgency_text, str(cue.tone or "自然、简短"))

    # -- 生成 ---------------------------------------------------------------
    def generate(
        self,
        cue: ProactiveCueLike,
        state_block: str,
        *,
        persona: str = "",
        recent: str = "",
        relationship: str = "",
        allowed_actions: Optional[Sequence[str]] = None,
        banned: Optional[Sequence[str]] = None,
        scene_block: str = "",
    ) -> ProactiveLine:
        """同步跑一次 aux 生成（宿主用 ``asyncio.to_thread`` 包出去，别堵事件循环）。"""
        messages, stats = self.build_messages(
            cue, state_block, persona=persona, recent=recent,
            relationship=relationship, allowed_actions=allowed_actions,
            scene_block=scene_block)
        base = ProactiveLine(prompt_chars=stats["chars"], est_tokens=stats["est_tokens"])
        log.info("[proactive] 生成上下文 chars=%d est_tokens=%d（预算 %d 字；"
                 "state_block=%d 字，scene=%d 字）",
                 stats["chars"], stats["est_tokens"], self.max_context_chars,
                 stats["state_block_chars"], stats.get("scene_block_chars", 0))
        if self.llm is None:
            return self.fallback(cue, error="no_model", base=base)
        started = time.monotonic()
        try:
            reply = self.llm.complete(
                messages, thinking=False, max_tokens=self.max_output_tokens)
        except Exception as exc:                                 # noqa: BLE001 —— 失败退预置文案
            log.warning("[proactive] aux 生成失败（%.0fms）→ 退预置文案：%s",
                        (time.monotonic() - started) * 1000.0, exc)
            return self.fallback(cue, error=str(exc), base=base)
        latency_ms = int((time.monotonic() - started) * 1000)
        raw = str(getattr(reply, "text", "") or "")
        usage = dict(getattr(reply, "usage", {}) or {})
        model = str(getattr(reply, "model", "") or "")
        base.latency_ms = latency_ms
        base.usage = usage
        base.model = model

        if self._is_no_speak(raw):
            log.info("[proactive] 模型选择 NO_SPEAK（%dms）→ 本次静默（不消耗冷却）", latency_ms)
            return ProactiveLine(
                text="", action="", speak=False, source="no_speak",
                prompt_chars=stats["chars"], est_tokens=stats["est_tokens"],
                usage=usage, model=model, latency_ms=latency_ms)

        text, action = self._parse_reply(raw, allowed_actions=allowed_actions)
        if not text:
            log.warning("[proactive] 生成结果解析为空（raw=%r）→ 退预置文案", raw[:80])
            return self.fallback(cue, error="empty_reply", base=base)
        if self._contains_banned(text, banned):
            log.warning("[proactive] 台词命中隐私黑名单（进程名/窗口标题）→ 换预置文案：%r",
                        text[:60])
            return self.fallback(cue, error="privacy_banned", base=base,
                                 source="fallback_privacy")
        base.text, base.action, base.speak, base.source = text, action, True, "llm"
        log.info("[proactive] 生成成功 latency=%dms source=llm text=%r action=%r usage=%s",
                 latency_ms, text, action, usage.get("completion_tokens"))
        return base

    async def generate_async(self, cue: ProactiveCueLike, state_block: str, **kwargs: Any) -> ProactiveLine:
        import asyncio

        return await asyncio.to_thread(self.generate, cue, state_block, **kwargs)

    # -- 解析 / 兜底 --------------------------------------------------------
    @staticmethod
    def _is_no_speak(raw: str) -> bool:
        text = str(raw or "").strip()
        if not text:
            return False
        return bool(_NO_SPEAK_RE.match(text)) or text.upper().startswith("NO_SPEAK")

    @staticmethod
    def _parse_reply(raw: str, *,
                     allowed_actions: Optional[Sequence[str]] = None) -> Tuple[str, str]:
        """清洗模型输出 → (台词, 动作标签)；只保留 0–1 个动作、1–2 句、≤120 字。"""
        text = str(raw or "").strip()
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
        # 动作标签（最多 1 个；白名单外丢弃）
        raw_actions = _ACTION_RE.findall(text)
        text = _ACTION_RE.sub("", text)
        action = ""
        allowed = [str(x) for x in (allowed_actions or []) if str(x)]
        for tag in raw_actions:
            if not allowed or tag in allowed:
                action = tag
                break
        # 去掉括号动作描写（模型常写成「（她叹了口气）……」；人设要求只说话）
        text = _STAGE_RE.sub("", text)
        # 去掉说话人前缀（「真白：」）与引号
        text = re.sub(r"^\s*[\w\u4e00-\u9fff]{1,12}\s*[:：]\s*", "", text)
        text = _collapse(text).strip(_QUOTES + " ")
        text = _collapse(text)
        if not text or text.upper().strip(" .。!！") == "NO_SPEAK":
            return "", ""
        # 1–2 句：超过 2 个句末标点就截到第 2 个
        ends = list(_SENTENCE_END_RE.finditer(text))
        if len(ends) > 2:
            text = text[: ends[1].end()]
        if len(text) > MAX_LINE_CHARS:
            text = text[: MAX_LINE_CHARS - 1] + "…"
        return text.strip(), action

    @staticmethod
    def _contains_banned(text: str, banned: Optional[Sequence[str]]) -> bool:
        body = str(text or "")
        if not body:
            return False
        if _EXE_RE.search(body):
            return True
        for token in banned or []:
            needle = str(token or "").strip()
            if len(needle) < 2:
                continue
            if needle.lower() in body.lower():
                return True
        return False

    def fallback(self, cue: ProactiveCueLike, *, error: str = "",
                 base: Optional[ProactiveLine] = None,
                 source: str = "fallback") -> ProactiveLine:
        """预置文案兜底：问候 kind 专用文案 → ``proactive.fallback_lines`` → 按 kind 内置 → 通用。"""
        kind = str(getattr(cue, "kind", "") or getattr(cue, "rule_id", "")).strip().lower()
        pool: List[str] = self._kind_fallback_pool(kind) or list(self.fallback_lines or [])
        if not pool:
            kind_fallback = DEFAULT_FALLBACKS.get(kind)
            pool = [kind_fallback] if kind_fallback else [GENERIC_FALLBACK]
        index = sum(ord(ch) for ch in str(cue.rule_id or "")) % len(pool)
        text = pool[index]
        line = base or ProactiveLine()
        line.text = str(text)
        line.action = ""
        line.speak = bool(text)
        line.source = source
        line.error = str(error or "")
        log.info("[proactive] 使用预置文案（%s%s）：%r",
                 source, "；原因=" + error if error else "", text)
        return line

    def _kind_fallback_pool(self, kind: str) -> List[str]:
        """问候 kind 的专用预置文案（config 分组里的 ``fallback_lines`` 优先，其次内置单句）。

        通用 ``proactive.fallback_lines``（「还在忙呀 / 记得喝水哦」）当「启动/回座问候」很怪，
        所以这两类 kind 单独取文案；其它规则保持原有行为不变。
        """
        if kind not in GREETING_FALLBACK_GROUP:
            return []
        lines: List[str] = []
        if self.cfg is not None:
            try:
                raw = self.cfg.get(GREETING_FALLBACK_GROUP[kind] + ".fallback_lines", []) or []
                lines = [str(x).strip() for x in raw if str(x).strip()]
            except Exception:                                    # noqa: BLE001 —— 坏配置不拖垮兜底
                lines = []
        if not lines:
            single = DEFAULT_FALLBACKS.get(kind)
            lines = [single] if single else []
        return lines


class ProactiveCueLike:
    """结构化提示（duck typing；真正类型是 ``proactive.scheduler.ProactiveCue``）。"""

    rule_id: str = ""
    kind: str = ""
    tone: str = ""
    urgency: str = "normal"
    reason: str = ""
