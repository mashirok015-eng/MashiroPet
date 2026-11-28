"""S4 内部数据结构（纯数据，不带行为）。

字段名对齐 ``ARCHITECTURE.md`` §5.3：``UserTurn`` / ``AssistantTurn`` 不改名，
方便 S6（界面）与 S3（语音）直接消费。

``AssistantDelta`` 是流式增量，是 :meth:`host.brain.facade.Brain.handle_turn`
唯一的产出形状：

============  ==================================================
``text``      可直接上气泡/聊天窗的**干净**文本增量（不含标签/括号/emoji）
``thinking``  思考内容（默认不显示，只进日志）
``action``    动作标签（已解析，不是台词；表情/动作联调后由 S2 消费）
``done``      收尾，``data`` 里带 outcome / trace_id / usage / interrupted
``error``     可读错误（技术故障 ≠ 她不想说话，照常记账）
============  ==================================================

``segments``（分句）属于 S3b 的 ``voice/splitter.py``，S4 只给整段干净文本，
不在这里分句——那样会把「谁负责首音延迟」搅浑。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------- #
# 输入
# --------------------------------------------------------------------------- #
SOURCE_TEXT = "text"
SOURCE_VOICE = "voice"
SOURCE_HOTKEY = "hotkey"
SOURCE_PROACTIVE = "proactive"
SOURCES = (SOURCE_TEXT, SOURCE_VOICE, SOURCE_HOTKEY, SOURCE_PROACTIVE)


@dataclass
class UserTurn:
    """一次用户输入。适配层（S6 聊天窗 / S3a 语音 / S5 主动）负责填好。"""

    text: str
    source: str = SOURCE_TEXT
    at: float = field(default_factory=time.time)
    lang: str = ""
    character: str = ""
    #: TASKS §6.5 要求所有跨进程消息带 trace_id；契约 v2 冻结前先只在 host 内部串日志。
    trace: str = ""
    display_name: str = ""


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
OUTCOME_OK = "ok"
OUTCOME_EMPTY = "empty"          # 生成成功但她是空的（合法：可以不说）
OUTCOME_BLOCKED = "blocked"      # 输出被护栏挡下（提示词泄漏/markdown 等）
OUTCOME_ERROR = "error"          # 技术故障
OUTCOME_SKIPPED = "skipped"      # 0 token 闸门挡掉，整轮没进模型
OUTCOME_INTERRUPTED = "interrupted"

DELTA_TEXT = "text"
DELTA_THINKING = "thinking"
DELTA_ACTION = "action"
DELTA_DONE = "done"
DELTA_ERROR = "error"


@dataclass
class AssistantDelta:
    kind: str
    text: str = ""
    tag: str = ""
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AssistantTurn:
    """一次回合的终态。``outcome`` 与「发没发出去」是两件事，分开记。"""

    text: Optional[str] = None
    outcome: str = OUTCOME_OK
    actions: List[str] = field(default_factory=list)
    #: 情绪包（13 情绪表 + 强度 + 窗口动效 + 语速）。由 ``brain/emotion.py::infer_emotion_or_none`` 产出；
    #: **无信号时为空**（不发明 `calm`，否则每轮都会把表情复位，和 S2 的「表情保持 5 s」打架）。
    #: 消费方：S6 用 ``facade.emotion_envelope()`` 转成 ``pet.emotion``（空则不发），S2 执行。
    emotion: Dict[str, Any] = field(default_factory=dict)
    segments: List[str] = field(default_factory=list)
    interrupted: bool = False
    #: 契约 v2 的 trace（8 位 hex）：本轮所有出站消息都要带它，回执原样带回。
    trace: str = ""
    trace_id: Optional[int] = None
    error: Optional[str] = None
    usage: Dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    first_text_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.outcome == OUTCOME_OK

    @property
    def send(self) -> bool:
        return bool(self.text) and self.outcome in (OUTCOME_OK, OUTCOME_INTERRUPTED)


# --------------------------------------------------------------------------- #
# 装配（可追溯：每段进 prompt 的内容都带来源）
# --------------------------------------------------------------------------- #
@dataclass
class Segment:
    name: str
    text: str
    source: str = ""
    dynamic: bool = False

    @property
    def chars(self) -> int:
        return len(self.text)

    def to_trace(self) -> Dict[str, Any]:
        return {"name": self.name, "source": self.source, "chars": self.chars}


@dataclass
class PromptBuild:
    messages: List[Dict[str, str]]
    segments: List[Segment]
    est_input_tokens: int = 0
    degraded: bool = False

    def trace_segments(self) -> List[Dict[str, Any]]:
        return [s.to_trace() for s in self.segments]


@dataclass
class LLMResult:
    text: str = ""
    model: str = ""
    latency_ms: int = 0
    usage: Dict[str, Any] = field(default_factory=dict)
    reasoning: str = ""
