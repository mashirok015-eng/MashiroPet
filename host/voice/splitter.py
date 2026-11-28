# -*- coding: utf-8 -*-
"""分句器：把一整段台词切成「可以逐句合成」的句子。

为什么要分句
------------
GSV 是**整句非流式**合成（一句 1–3 s），长句不切会漏字/吞尾音（`spec/gsv-api.md` §4）。
靠「短句 + 播放队列」压首音，而不是流式合成（D-001 明确不做流式）。

规则（ARCHITECTURE §8.3 / task-cards S3b）
------------------------------------------
1. 在句末标点 ``。！？!?…；;`` 或换行处断开，**标点留在句尾**（TTS 需要它做停顿）；
2. 短句（< ``min_chars`` 字）与相邻句合并，避免「嗯。」单独合成一次；
3. 单句上限：中文 **30 字**、日语 **25 字**（含假名即按日语算）；
   超长句先按 ``，、,`` 等次级标点切，仍超长才硬切。

与 S4 的接口
------------
S4 的 ``brain/ports.py`` 里有一份临时同名实现，签名是
``split_sentences(text, *, max_chars=30, min_chars=4) -> list[str]``；
本文件**保持同签名**（多一个可选 ``max_chars_ja``），S4 落地后改 re-export 不用改调用点。

本文件只做纯文本处理：不读文件、不碰网络、不起线程，可单测。
"""

from __future__ import annotations

import re
from typing import Iterable

from shared.events import SpeechSegment

__all__ = [
    "MAX_SENTENCE_CHARS",
    "MAX_SENTENCE_CHARS_JA",
    "MIN_SENTENCE_CHARS",
    "split_sentences",
    "split_segments",
    "has_kana",
]

#: 单句上限（字）。中日分别上限：SS3b 卡要求「单句 ≤30 字，日语 ≤25 字」。
MAX_SENTENCE_CHARS = 30
MAX_SENTENCE_CHARS_JA = 25

#: 短句合并阈值（字）：清洗后短于此值的碎片并到相邻句。
MIN_SENTENCE_CHARS = 4

#: 句末终止符（切句后保留在句尾）。
_TERMINATORS = "。！？!?…；;～〜\n"

#: 跟随在终止符后的闭合符号（切句时应带上）。
_CLOSERS = "」』）)】》〉”’\"'】〕］｝}"

#: 次级切分点（超长句再切用）。
_SOFT_CUTS = "，、,；;：: "

#: 假名区间（平假名 + 片假名 + 半角片假名 + 假名扩展）。有假名 → 按日语上限。
_KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f\u30fc]")

#: 行内连续空白（保留单个空格，去掉多余）。
_SPACE_RE = re.compile(r"[ \t\u3000]+")


def has_kana(text: str) -> bool:
    """文本里是否含假名（用来判断「已经是日语」还是「中文待翻译」）。"""
    return bool(_KANA_RE.search(str(text or "")))


# --------------------------------------------------------------------------- #
# 1) 按句末标点切
# --------------------------------------------------------------------------- #
def _raw_pieces(text: str) -> list[str]:
    """按句末标点/换行切成碎片，标点与紧跟的闭合符号留在句尾。"""
    pieces: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _TERMINATORS:
            buf.append(ch)
            i += 1
            # 连续终止符（如 …… / ！？）全部并入本句
            while i < n and text[i] in _TERMINATORS and text[i] != "\n":
                buf.append(text[i])
                i += 1
            # 闭合符号跟在本句后面
            while i < n and text[i] in _CLOSERS:
                buf.append(text[i])
                i += 1
            piece = "".join(buf).strip()
            if piece:
                pieces.append(piece)
            buf = []
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        pieces.append(tail)
    return pieces


# --------------------------------------------------------------------------- #
# 2) 短句合并
# --------------------------------------------------------------------------- #
def _compact_len(text: str) -> int:
    """「可读字数」：去空白后的字符数（标点也算，用于合并判断）。"""
    return len(_SPACE_RE.sub("", text))


def _merge_short(pieces: Iterable[str], min_chars: int) -> list[str]:
    merged: list[str] = []
    for raw in pieces:
        piece = _SPACE_RE.sub(" ", str(raw or "")).strip()
        if not piece:
            continue
        if merged and (_compact_len(piece) < min_chars or _compact_len(merged[-1]) < min_chars):
            merged[-1] = (merged[-1] + piece).strip()
        else:
            merged.append(piece)
    return merged


# --------------------------------------------------------------------------- #
# 3) 超长再切
# --------------------------------------------------------------------------- #
def _chunk(text: str, limit: int) -> list[str]:
    """把一句切到 ≤ ``limit`` 字：先找次级标点，找不到才硬切。"""
    if limit <= 0:
        raise ValueError(f"limit must be positive: {limit}")
    body = text.strip()
    out: list[str] = []
    while _compact_len(body) > limit:
        window = body[:limit]
        cut = -1
        for mark in _SOFT_CUTS:
            pos = window.rfind(mark)
            if pos + 1 > cut:
                cut = pos + 1
        # 次级标点太靠前（切出来是碎片）就别用，直接按上限硬切
        if cut < max(2, limit // 3):
            cut = limit
        head = body[:cut].strip()
        body = body[cut:].strip()
        if head:
            out.append(head)
    if body:
        out.append(body)
    return out


def _limit_for(text: str, max_chars: int, max_chars_ja: int) -> int:
    return max_chars_ja if has_kana(text) else max_chars


# --------------------------------------------------------------------------- #
# 对外
# --------------------------------------------------------------------------- #
def split_sentences(
    text: str,
    *,
    max_chars: int = MAX_SENTENCE_CHARS,
    min_chars: int = MIN_SENTENCE_CHARS,
    max_chars_ja: int = MAX_SENTENCE_CHARS_JA,
) -> list[str]:
    """把一段台词切成按顺序逐句合成的字符串列表（空输入 → ``[]``）。

    签名与 S4 ``brain/ports.py::split_sentences`` 兼容（多一个可选 ``max_chars_ja``），
    S4 可以直接 ``from host.voice.splitter import split_sentences`` 换掉临时实现。
    """
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        return []
    merged = _merge_short(_raw_pieces(body), min_chars)
    out: list[str] = []
    for sentence in merged:
        out.extend(_chunk(sentence, _limit_for(sentence, max_chars, max_chars_ja)))
    return [s for s in out if s.strip()]


def split_segments(
    text: str,
    *,
    lang: str = "ja",
    speed: float = 1.0,
    max_chars: int = MAX_SENTENCE_CHARS,
    min_chars: int = MIN_SENTENCE_CHARS,
    max_chars_ja: int = MAX_SENTENCE_CHARS_JA,
) -> list[SpeechSegment]:
    """同 :func:`split_sentences`，但吐出 ``shared.events.SpeechSegment``（带 index/lang/speed）。"""
    sentences = split_sentences(
        text, max_chars=max_chars, min_chars=min_chars, max_chars_ja=max_chars_ja
    )
    return [
        SpeechSegment(index=index, text=sentence, lang=lang, speed=float(speed))
        for index, sentence in enumerate(sentences)
    ]
