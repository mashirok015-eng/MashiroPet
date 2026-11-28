"""S4 消费的语音端口（按首脑 D-001 的约束落地）。

权威在哪
--------
* **签名**：``host/voice/service.py`` 的 :class:`TtsBackend`（冻结文件，只有首脑写）；
* **进程内事件**：``shared/events.py`` 的 ``SpeakRequest`` / ``SpeakStart`` / ``SpeakEnd`` /
  ``AbortRequest``（权威 dataclass，S4 **不另造一套**）；
* 本文件只做两件 S4 需要的事：**给一个离线的 NullTts**（自证/没起 GSV 时用）、
  **把一坨文本切成句子逐句交给 ``TtsBackend.speak``**（分句器归 S3b，
  这里只是「S3b 还没落地」时的临时实现，标了 TODO）。

S3b 落地后怎么办
----------------
``voice/splitter.py`` 一出现，就把 :func:`split_sentences` 改成
``from host.voice.splitter import split_sentences`` 的 re-export，
本文件除了 ``NullTts`` 不再留任何实现 —— 不许存在两套同义协议。
"""

from __future__ import annotations

import logging
import re
from typing import Iterable, List, Optional, Sequence

from shared.events import AbortRequest, SpeakEnd, SpeakRequest, SpeakStart  # noqa: F401（对外 re-export）
from host.voice.service import EventListener, TtsBackend                    # noqa: F401（权威签名）

log = logging.getLogger("brain.ports")

__all__ = [
    "AbortRequest",
    "EventListener",
    "NullTts",
    "SpeakEnd",
    "SpeakRequest",
    "SpeakStart",
    "TtsBackend",
    "split_sentences",
    "speak_text",
]

#: 分句上限：TASKS 里写的是「单句 ≤30 字」（中日文），超过就再切
MAX_SENTENCE_CHARS = 30
MIN_SENTENCE_CHARS = 4

_SPLIT_RE = re.compile(r"(?<=[。！？!?…；;])|(?<=\n)")


class NullTts:
    """不出声的 ``TtsBackend``：只记录请求，用于自证 / GSV 没起时的降级。

    ``available=False`` 让调用方知道「现在真的没在说话」（TASKS 验收要求：
    GSV 不在线时只出文字、不翻译、不重试）。
    """

    def __init__(self) -> None:
        self.requests: List[SpeakRequest] = []
        self.aborts: List[AbortRequest] = []
        self._listeners: List[EventListener] = []

    @property
    def name(self) -> str:
        return "null-tts"

    @property
    def available(self) -> bool:
        return False

    def subscribe(self, on_event: EventListener) -> None:
        self._listeners.append(on_event)

    def _emit(self, event: object) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)                       # type: ignore[arg-type]
            except Exception:                         # noqa: BLE001
                log.exception("NullTts 事件回调失败")

    async def prepare(self) -> List[str]:
        return ["null-tts：未接 TTS 后端（S3b 尚未落地）"]

    async def speak(self, req: SpeakRequest) -> None:
        self.requests.append(req)
        self._emit(SpeakStart(utterance_id=req.utterance_id, text=req.text))
        self._emit(SpeakEnd(utterance_id=req.utterance_id, interrupted=False, played_s=0.0))

    async def abort(self, utterance_id: str = "", reason: str = "") -> None:
        self.aborts.append(AbortRequest(utterance_id=utterance_id, reason=reason))

    async def selfcheck(self) -> List[str]:
        return [] if self.requests else ["还没有说过任何一句（NullTts）"]


def _chunk(text: str, limit: int) -> List[str]:
    """超长句按逗号/顿号再切，仍然超长就硬切（TTS 侧不做超长合成）。"""
    pieces: List[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = max(window.rfind("，"), window.rfind("、"), window.rfind(","), window.rfind(" "))
        cut = cut + 1 if cut >= MIN_SENTENCE_CHARS else limit
        pieces.append(rest[:cut].strip())
        rest = rest[cut:]
    if rest.strip():
        pieces.append(rest.strip())
    return pieces


def split_sentences(
    text: str,
    *,
    max_chars: int = MAX_SENTENCE_CHARS,
    min_chars: int = MIN_SENTENCE_CHARS,
) -> List[str]:
    """把一整段台词切成「可以逐句合成」的句子（**临时实现**，见模块 docstring 的 TODO）。

    * 标点（``。！？!?…；;``）或换行处断开，标点留在句尾（TTS 需要它做停顿）；
    * 太短的碎片并到前一句（避免「嗯。」单独一次合成）；
    * 超过 ``max_chars`` 再按逗号切。
    """
    body = str(text or "").strip()
    if not body:
        return []
    raw = [piece for piece in _SPLIT_RE.split(body) if piece and piece.strip()]
    merged: List[str] = []
    for piece in raw:
        piece = piece.strip()
        if merged and (len(piece) < min_chars or len(merged[-1]) < min_chars):
            merged[-1] = (merged[-1] + piece).strip()
        else:
            merged.append(piece)
    out: List[str] = []
    for sentence in merged:
        out.extend(_chunk(sentence, max_chars))
    return [s for s in out if s]


async def speak_text(
    tts: TtsBackend,
    text: str,
    *,
    lang: str = "ja",
    speed: float = 1.0,
    utterance_ids: Optional[Sequence[str]] = None,
) -> int:
    """逐句 ``await tts.speak(...)``；返回说了几句。

    串行是刻意的：``TtsBackend.speak`` 的语义是「这一句播完才返回」，
    合成并发与播放队列都在 S3b 里（S4 不再造一个队列）。
    打断走 :meth:`TtsBackend.abort`，由 ``turn.py`` 在 ``interrupt()`` 时调用。
    """
    sentences = split_sentences(text)
    if not sentences:
        return 0
    ids = list(utterance_ids or [])
    for index, sentence in enumerate(sentences):
        req = SpeakRequest(
            text=sentence,
            lang=lang,
            speed=float(speed),
            **({"utterance_id": ids[index]} if index < len(ids) else {}),
        )
        await tts.speak(req)
    return len(sentences)


def sentences_as_text(sentences: Iterable[str]) -> str:
    return "".join(sentences)
