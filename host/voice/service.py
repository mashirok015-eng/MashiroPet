"""语音链路的**冻结接缝**：两个 Protocol + 事件类型，**不含任何实现**。

谁能写这个文件
--------------
只有首脑。S3a（听）与 S3b（说）**都不许塞实现**——实现放各自的文件里：

+ 听：``voice/{capture,kws,vad,asr,service_listen}.py``  → 实现 :class:`AsrBackend`
+ 说：``voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py`` → 实现 :class:`TtsBackend`
+ 编排（谁调谁）：S4 的 ``brain/turn.py``

为什么单独抽出来
----------------
`host/voice/` 是两个会话共用的目录。如果两个人都往一个 ``service.py`` 里塞东西，
一定会互相踩；而 ``TtsBackend`` 的签名又是 S4 开工的前置。所以：**签名留在这里，实现各回各家。**

事件类型**不在本文件定义**，直接用 :mod:`shared.events`（那是权威）：
:class:`~shared.events.FinalTranscript`、:class:`~shared.events.PartialTranscript`、
:class:`~shared.events.SpeakRequest`、:class:`~shared.events.SpeakStart`、
:class:`~shared.events.SpeakEnd`、:class:`~shared.events.AbortRequest`、
:class:`~shared.events.WakeEvent`、:class:`~shared.events.SpeechStart`、:class:`~shared.events.SpeechEnd`。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from shared.events import SpeakRequest, VoiceEvent

__all__ = ["AsrBackend", "TtsBackend", "EventListener"]

#: 事件回调。**必须在「事件发生的那条线程」上被尽快返回**——回调里只许投递（如 `Mailbox.put`），
#: 不许做重活（TTS 合成、写库、碰 QWidget）。这条与 `ARCHITECTURE.md` §3.1 的线程表一致。
EventListener = Callable[[VoiceEvent], None]


@runtime_checkable
class AsrBackend(Protocol):
    """「听」的后端（S3a 实现）。

    生命周期：``start()`` → 持续推事件 → ``stop()``。
    事件流：``WakeEvent``（若开唤醒词）→ ``SpeechStart`` →（可选 ``PartialTranscript``，可多条）
    → ``SpeechEnd`` → ``FinalTranscript``。
    **只有 FinalTranscript 允许触发一轮对话**；Partial 只给 UI 看。
    """

    @property
    def name(self) -> str:
        """后端名（日志用，如 ``"local-faster-whisper"``）。"""
        ...

    def subscribe(self, on_event: EventListener) -> None:
        """注册事件回调（可多次注册）。"""
        ...

    async def start(self) -> None:
        """打开麦克风并开始识别。失败要抛异常，**不许静默降级成「听不到」**。"""
        ...

    async def stop(self) -> None:
        """释放设备与模型。必须幂等。"""
        ...

    async def set_paused(self, paused: bool) -> None:
        """播放期间暂停采集（防自听）。宿主在 TTS 开始/结束时调用。"""
        ...

    async def selfcheck(self) -> list[str]:
        """自证：返回问题列表（空 = 正常）。至少要报三种态：无麦 / 模型缺失 / 权重未就绪。"""
        ...


@runtime_checkable
class TtsBackend(Protocol):
    """「说」的后端（S3b 实现）。

    调用约定：
    * :meth:`speak` 是**一次说一句**：把 ``req.text`` 合成并播完才返回；
      播到一半被 :meth:`abort` 打断时，**尽快返回**（不抛异常），由调用方看 ``SpeakEnd.interrupted``。
    * 一次 ``speak`` 期间要把 ``SpeakStart`` / ``LipFrame``×N / ``SpeakEnd`` 推进事件回调。
    * **三道检查必须在合成之前**：该不该出声 → 服务在不在 → 文本够不够；
      跳过时**不调用翻译、不调用 GSV**（这条最省钱，TASKS 验收会查日志）。

    这些方法保证是 asyncio 友好的；内部用线程池跑阻塞 HTTP 或播放。
    """

    @property
    def name(self) -> str:
        """后端名（如 ``"gpt-sovits-api-v2"``）。"""
        ...

    @property
    def available(self) -> bool:
        """服务当前是否可用（探针结果缓存 30 s，别每条都探）。"""
        ...

    def subscribe(self, on_event: EventListener) -> None:
        """注册事件回调（``SpeakStart`` / ``LipFrame`` / ``SpeakEnd``）。"""
        ...

    async def prepare(self) -> list[str]:
        """启动时调一次：设 GPT/SoVITS 权重、设默认参考音频、预热一次合成。

        返回问题列表（空 = 就绪）。**必须能分别报出**：服务未起 / 权重未设 / 参考音频缺失。
        """
        ...

    async def speak(self, req: SpeakRequest) -> None:
        """合成并播完一句。被 abort 时尽快返回。"""
        ...

    async def abort(self, utterance_id: str = "", reason: str = "") -> None:
        """打断：停播 + 清待播队列 + ``close()`` 未完成的 HTTP 响应。

        ``utterance_id`` 为空表示「打断全部」。**幂等**；没有正在播的东西时也不能抛。
        """
        ...

    async def selfcheck(self) -> list[str]:
        """自证：返回问题列表（空 = 正常）。"""
        ...
