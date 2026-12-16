"""进程内事件契约（host 内部各模块之间用，**不走 JSON**）。

三层通信，别混
--------------
+ 跨进程 ``host <-> pet``：**JSON**，唯一真相源是 ``docs/contracts.md``（可执行版 ``shared/contracts.py``）。
+ 进程内模块之间：**本文件**（Python dataclass）+ ``host/voice/service.py`` 里的两个 Protocol。
+ 会话与首脑之间：**Markdown 文件**（``task-cards.md`` / ``progress-*.md`` / ``port-notes.md`` / ``adr/``）。

为什么进程内不用 JSON
--------------------
1. 同进程 JSON 化是纯损耗：序列化开销 + 字段名手抄 + 一个版本号管两套东西。
2. 音频回调（sounddevice）里做 JSON 会拖垮实时性；那里只能 copy + 入队。
3. dataclass 有类型、IDE 能跳转、`mypy`/单测能查；JSON dict 只能靠运行时才发现拼错。

**所以：JSON 只出现在进程边界。** 谁想在本文件里加 ``to_json``，先想清楚是不是放错层了。

谁生产 / 谁消费（这就是 S3a 与 S3b 的接缝）
-----------------------------------------
::

    S3a(听)  ──WakeEvent / SpeechStart / SpeechEnd / PartialTranscript / FinalTranscript──▶  S4(编排)
    S4(编排) ──SpeakRequest──▶ S3b(说) ──SpeakStart / SpeechEnd──▶ S4
    S3b(说)  ──LipFrame──▶ (转成 pet.lip JSON) ──▶ S2(渲染)
    S4/S3a   ──AbortRequest──▶ S3b(说)    打断：立刻停播 + close HTTP

注意 ``LipFrame`` 出现在跨进程契约里（``pet.lip``），但它的**权威字段定义在本文件**：
``at`` / ``seq`` 的语义见 ``contracts.md`` §2.5，字段名必须与这里一致。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Union

__all__ = [
    "LipFrame",
    "SpeechSegment",
    "WakeEvent",
    "SpeechStart",
    "SpeechEnd",
    "PartialTranscript",
    "FinalTranscript",
    "SpeakRequest",
    "SpeakStart",
    "SpeakEnd",
    "AbortRequest",
    "VoiceEvent",
    "new_utterance_id",
]


def new_utterance_id() -> str:
    """一句话（utterance）的 id；``SpeakStart`` / ``SpeakEnd`` / ``AbortRequest`` 用它配对。"""
    return uuid.uuid4().hex[:8]


# --------------------------------------------------------------------------- #
# 音频 / 口型（S3b 产，S2 消费；S2 只认字段名，不认类）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class LipFrame:
    """一帧口型。``at`` 是**本句音频播放的秒数**（同句单调递增，从 0 起）。

    ``at=None`` 表示没有时基（M0 自发口型、离线调试）；此时消费端按「收到即应用」处理。
    """

    level: float                 # 0..1
    form: float = 0.0            # -1..1（-1 圆唇 / +1 咧唇 / 0 中性）
    at: float | None = None      # 秒
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class SpeechSegment:
    """分句器吐出的一句（已切好、待合成/合成完）。"""

    index: int
    text: str
    lang: str = "ja"
    speed: float = 1.0
    audio: bytes | None = None   # wav 字节；None = 还没合成


# --------------------------------------------------------------------------- #
# 听（S3a 产，S4 消费）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class WakeEvent:
    """KWS 命中唤醒词。"""

    keyword: str
    score: float = 0.0
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class SpeechStart:
    """VAD 判定「开始说话」。"""

    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class SpeechEnd:
    """VAD 判定「说完了」；``duration_s`` 是这段语音的时长。"""

    duration_s: float
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class PartialTranscript:
    """流式中间结果（用于 UI 显示；**不可**直接当作用户输入去发起对话）。"""

    text: str
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class FinalTranscript:
    """最终转写结果 —— 这条才允许触发一轮对话。"""

    text: str
    lang: str = "zh"
    duration_s: float = 0.0
    from_hotkey: bool = False    # True = 热键按住说的（压过常听）
    ts: float = field(default_factory=time.time)


# --------------------------------------------------------------------------- #
# 说（S4 请求，S3b 执行并回报）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SpeakRequest:
    """S4 让 S3b 说一段文本。``text`` 是**已清洗、已去动作标签**的朗读文本。"""

    text: str
    lang: str = "ja"
    speed: float = 1.0
    utterance_id: str = field(default_factory=new_utterance_id)
    #: Irodori v5 的朗读风格（「情緒、速さ、音量、抑揚」的日文串）。空 = 用后端配置的默认值；
    #: 由 brain 的情绪映射而来（见 host/voice/style_caption.py）。其它后端忽略。
    style_caption: str = ""


@dataclass(frozen=True, slots=True)
class SpeakStart:
    """第一帧音频真正送进 OutputStream 的时刻（首音延迟从这里算）。"""

    utterance_id: str
    text: str = ""
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class SpeakEnd:
    """一句播完（或被中断）。"""

    utterance_id: str
    interrupted: bool = False
    played_s: float = 0.0
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class AbortRequest:
    """打断：停播 + 清队列 + close 未完成的 HTTP。``utterance_id`` 为空表示「全部」。"""

    utterance_id: str = ""
    reason: str = ""
    ts: float = field(default_factory=time.time)


#: 语音链路里会流动的所有事件（给类型标注用）。
VoiceEvent = Union[
    LipFrame, SpeechSegment,
    WakeEvent, SpeechStart, SpeechEnd, PartialTranscript, FinalTranscript,
    SpeakRequest, SpeakStart, SpeakEnd, AbortRequest,
]
