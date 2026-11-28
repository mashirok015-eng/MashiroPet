# -*- coding: utf-8 -*-
"""朗读层文本归一化（S7 实现，``ENABLED=True``）。

为什么单独一个文件
-----------------
人设文本要保住（结巴、省略号、口癖都是真白的一部分），但「读出来」的文本
可以单独收敛：真正的长文本念出来会显得啰嗦。所以**朗读轨**跟**聊天文字**分离：
聊天文字原样显示，朗读前过 :func:`normalize_for_tts`。

本文件规则（只作用于朗读轨，**不改聊天文字、不改人设**）
--------------------------------------------------------
1. **句首填充词反复剥离**：``あ、あの…`` / ``あの…`` / ``えっと、`` / ``その…`` /
   ``えっ…`` 等，逐轮剥到句首不再是填充词（真机实测翻译层会主动加）。
2. **省略号收敛**：``…`` / ``……`` / ``・・・`` 统一成 ``……``，句首/标点后紧贴的
   省略号去掉，**每句最多留 1 个**（与文本轨 ``clean_reply`` 口径一致）。
3. **重复假名结巴收敛**：``じゅ…じゅ`` → ``じゅ``；``じゅじゅ`` → ``じゅ``（只压
   确定性可判的重复，不碰正常词）。
4. **かも 上限**：同一句里句尾式「かも」最多 1 次（超出去掉后面多余的）——
   它是她的辨识度，**不全部删光**；``かもしれない`` 这类正常语法不算口癖。
5. **兜底**：规则后若为空/只剩标点，返回原文，绝不把整句吞掉。
   规则可关（``ENABLED`` / ``enabled=`` 参数），只读不落盘。

调用方（``service_speak.py``）已经接好：翻译/判定之后、合成之前过
:func:`normalize_for_tts`，本文件打开开关即生效，不需要改接线。
"""

from __future__ import annotations

import re

__all__ = ["ENABLED", "normalize_for_tts", "is_enabled"]

#: 朗读层归一化总开关（S7 已填规则并打开）。
ENABLED = True

# 假名范围（结巴收敛/兜底内容判断用）
_HIRA = "\u3041-\u3096"
_KATA = "\u30a1-\u30fa"

#: 句末标点分句（保留标点；省略号/かも 的「每句」口径按这个切）。
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")

#: 句首填充词（长的排前面；只在**后面紧跟标点/省略号/空白**时才算填充词，
#: 这样 ``あの子`` / ``あの日の`` 这种正文不会被误伤）。
_LEADING_FILLER_TOKENS = (
    "あのー", "あのう", "あのね", "あのさ", "あの", "あっ", "あー", "あ",
    "えっとー", "えっと", "えーと", "えと", "えー", "えっ",
    "そのー", "そのう", "その", "んー", "んっと", "うーん",
)
_LEADING_FILLER_RE = re.compile(
    r"^(?:\s*(?:"
    + "|".join(re.escape(token) for token in _LEADING_FILLER_TOKENS)
    + r")[…、，,．.!！?？\s]+)+"
)

#: 省略号的各种写法（统一成 ``……``）
_ELLIPSIS_LIKE_RE = re.compile(r"[…]+|[・･]{2,}|[.．]{3,}")
#: 统一后的省略号 token
_ELLIPSIS_TOKEN_RE = re.compile(r"……")
#: 标点后紧贴的省略号（多余的停顿：``。……`` / ``、……``）
_ELLIPSIS_AFTER_PUNCT_RE = re.compile(r"(?<=[。！？!?；;、，,])\s*……")
#: 句首光秃秃的省略号
_ELLIPSIS_LEAD_RE = re.compile(r"^\s*……")

#: 「假名 + 省略号 + 同一假名」式结巴：``じゅ…じゅ`` / ``あ…あ`` → 单个
_STUTTER_ELLIPSIS_RE = re.compile(
    r"([" + _HIRA + _KATA + r"]{1,2})[…]{1,3}\1"
)
#: 连续重复同一个小假名音节：``じゅじゅ`` → ``じゅ``（只压含 ゃゅょ 的音节，
#: ``いい`` / ``そうそう`` 这类正常词不动）
_STUTTER_KANA_RE = re.compile(
    r"([" + _HIRA + _KATA + r"][ゃゅょァォィェゥョュ])\1"
)

#: 句尾式「かも」（后接标点/空白/句末才算；``かもしれない`` 不算口癖）
_KAMO_TAIL_RE = re.compile(r"かも(?=[。！？!?…、，,\s]|$)")

#: 有实际可读内容的字符（汉字/假名/拉丁/数字）
_CONTENT_RE = re.compile(r"[" + _HIRA + _KATA + r"\u4e00-\u9fffA-Za-z0-9]")

_WS_RE = re.compile(r"[ \t\u3000]+")
_DUP_PUNCT_RE = re.compile(r"([、，,])\s*(?=[。！？!?])")
_LEADING_PUNCT_RE = re.compile(r"^[、，,。；;…\s]+")


def is_enabled() -> bool:
    """当前开关状态（给自证/日志用）。"""
    return ENABLED


def _strip_leading_fillers(text: str) -> str:
    """逐轮剥离句首填充词，直到句首不再是填充词（S7 真机实测翻译层会主动加）。"""
    out = text
    for _ in range(6):
        stripped = _LEADING_FILLER_RE.sub("", out).strip()
        if stripped == out:
            break
        out = stripped
    return out


def _collapse_stutter(text: str) -> str:
    """收敛重复假名结巴（``じゅ…じゅ`` / ``じゅじゅ`` → ``じゅ``）。幂等。"""
    out = text
    for _ in range(3):
        before = out
        out = _STUTTER_ELLIPSIS_RE.sub(r"\1", out)
        out = _STUTTER_KANA_RE.sub(r"\1", out)
        if out == before:
            break
    return out


def _normalize_ellipsis(text: str, limit: int = 1) -> str:
    """省略号收敛：统一写法 + 去多余 + **每句最多留 ``limit`` 个**。"""
    parts: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not sentence:
            continue
        sentence = _ELLIPSIS_LIKE_RE.sub("……", sentence)
        sentence = _ELLIPSIS_AFTER_PUNCT_RE.sub("", sentence)
        sentence = _ELLIPSIS_LEAD_RE.sub("", sentence)
        seen = 0

        def _repl(_match: "re.Match[str]") -> str:
            nonlocal seen
            seen += 1
            return "……" if seen <= limit else ""

        parts.append(_ELLIPSIS_TOKEN_RE.sub(_repl, sentence))
    return "".join(parts)


def _cap_kamo(text: str, limit: int = 1) -> str:
    """同一句里句尾式「かも」最多 ``limit`` 次（**不删光**，保留她的辨识度）。"""
    parts: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not sentence:
            continue
        seen = 0

        def _repl(_match: "re.Match[str]") -> str:
            nonlocal seen
            seen += 1
            return "かも" if seen <= limit else ""

        parts.append(_KAMO_TAIL_RE.sub(_repl, sentence))
    return "".join(parts)


def _tidy(text: str) -> str:
    """收尾：压空白、去规则掀出来的孤立标点。"""
    out = _WS_RE.sub(" ", text).strip()
    out = _LEADING_PUNCT_RE.sub("", out)
    out = _DUP_PUNCT_RE.sub("", out)
    out = re.sub(r"[、，,]{2,}", "、", out)
    return out.strip()


def _has_content(text: str) -> bool:
    return bool(_CONTENT_RE.search(text))


def _apply_rules(text: str) -> str:
    """朗读轨规则（只作用于喂 TTS 的日语文本，**不改聊天文字**）。"""
    out = _strip_leading_fillers(text)            # 先剥填充词，别让「あの…」占掉省略号名额
    out = _normalize_ellipsis(out)
    out = _strip_leading_fillers(out)             # 省略号掀到句首后可能再露出填充词
    out = _collapse_stutter(out)
    out = _normalize_ellipsis(out)
    out = _cap_kamo(out)
    out = _tidy(out)
    if not _has_content(out):                     # 空/只剩标点 → 兜底原文（绝不吞句）
        return text
    return out


def normalize_for_tts(text: str, *, enabled: bool | None = None) -> str:
    """朗读前归一化：只改「念出来」的形式，不动聊天文字/人设。

    参数
    ----
    text:
        待朗读文本（翻译后的日语或本来就是日语的台词）。
    enabled:
        覆盖全局开关（``None`` = 用 :data:`ENABLED`）；给单测/自证用，**不落盘**。
    """
    body = str(text or "").strip()
    if not body:
        return ""
    switch = ENABLED if enabled is None else bool(enabled)
    if not switch:
        return body
    return _apply_rules(body).strip()
