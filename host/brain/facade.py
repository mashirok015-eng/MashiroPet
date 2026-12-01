"""对外唯一入口。

::

    brain = Brain.from_config()                      # 读 shared.config 的默认值
    brain.set_pet_ready(payload)                     # 收到 pet.ready 就同步动作词表
    async for delta in brain.handle_turn(UserTurn(text="今天好累")):
        if delta.kind == "text":   chat.append(delta.text)     # 干净增量
        if delta.kind == "action": ...                          # 表情/动作联调时用
        if delta.kind == "done":   turn = delta.data            # outcome/emotion/usage/trace
    # 出站（一轮各一条，共用 done["trace"]；**无情绪信号时不发**）：
    env = brain.emotion_envelope(turn["emotion"], trace=turn["trace"])  # pet.emotion（13 情绪表）
    if env is not None:
        bus.send(env)
    brain.action_envelope(turn["actions"][0], trace=turn["trace"]) # pet.action
    brain.bubble_envelope(turn["text"], trace=turn["trace"])       # pet.bubble
    brain.interrupt()                                # 打断：300 ms 内不再产出

S5（主动）与 S6（界面）只认这两个方法，不认 :class:`host.brain.turn.TurnRunner`。
语音（S3b）要的东西是「干净文本增量」：S4 直接把 ``delta.text`` 喂给它即可 ——
**分句归 S3b 的 splitter**，S4 不替它分句（否则首音延迟的责任会搅浑）。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from shared.config import ConfigManager

from .persona import PersonaLoader
from .turn import TurnRunner
from .types import AssistantDelta, AssistantTurn, UserTurn

log = logging.getLogger("brain")


def default_db_path() -> Path:
    env = os.environ.get("BANDORIPET_DB")
    if env:
        return Path(env)
    from shared.paths import app_root

    return app_root() / "data" / "mashiro.db"


class Brain:
    """把「配置 / 库 / 模型 / 人设 / 词表 / 记忆」绑成一个对象。"""

    def __init__(
        self,
        cfg: Optional[ConfigManager] = None,
        *,
        db: Any = None,
        db_path: Optional[str | Path] = None,
        llm: Any = None,
        extractor: Any = None,
        character: str = "",
        display_name: str = "",
        user_key: str = "__default__",
        persona_loader: Optional[PersonaLoader] = None,
        prompt_data: Optional[dict] = None,
    ) -> None:
        from .llm_client import LLMClient, LLMConfig

        self.cfg = cfg if cfg is not None else ConfigManager()
        self.character = character or str(self.cfg.get("models.active_character", "mashiro") or "mashiro")
        self.user_key = user_key

        self._own_db = db is None
        if db is None:
            from host.memory.db import MemoryDB

            db = MemoryDB(db_path or default_db_path())
        self.db = db

        self.llm = llm or LLMClient(LLMConfig.from_config(self.cfg))
        self.persona_loader = persona_loader or PersonaLoader(
            str(self.cfg.get("models.characters_dir", "resources/characters") or "resources/characters"),
            cfg=self.cfg,
        )
        self.extractor = extractor
        if self.extractor is None:
            try:
                from host.memory.extractor import MemoryExtractor

                self.extractor = MemoryExtractor(self.llm, self.db, self.cfg, user_key=self.user_key)
            except Exception as exc:                 # noqa: BLE001
                log.warning("记忆抽取器初始化失败（关闭）：%s", exc)

        self.runner = TurnRunner(
            cfg=self.cfg,
            db=self.db,
            llm=self.llm,
            persona_loader=self.persona_loader,
            extractor=self.extractor,
            character=self.character,
            display_name=display_name,
            user_key=self.user_key,
            prompt_data=prompt_data,
        )

    # -- 构造 ---------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: Optional[ConfigManager] = None, **kwargs: Any) -> "Brain":
        return cls(cfg if cfg is not None else ConfigManager(), **kwargs)

    # -- 唯一对外方法 -------------------------------------------------------
    def handle_turn(self, turn: UserTurn) -> AsyncIterator[AssistantDelta]:
        return self.runner.run(turn)

    def interrupt(self) -> None:
        self.runner.interrupt()

    # -- 词表 / 人设 / system ----------------------------------------------
    def set_pet_ready(self, payload: Optional[dict]) -> None:
        """``pet.ready`` 一进来就调它：动作表随模型自动同步。"""
        self.runner.set_pet_ready(payload)

    def system_prompt(self) -> str:
        return self.runner.system_prompt().text

    @property
    def display_name(self) -> str:
        return self.runner.display_name

    def vocabulary(self) -> Any:
        return self.runner.vocabulary()

    # -- 出站信封（S6 接线时直接用；契约 v2 要求带本轮 trace）----------------
    # D-005：契约 helper 已支持可选 ``trace=``，三个信封统一用 helper 组装，
    # 不再用 ``contracts.make(...)`` 的 workaround（自证里断言两者序列化后字节一致）。
    def action_envelope(self, tag: str, *, trace: str = "", source: str = "chat") -> Any:
        """``pet.action``。``trace`` 用 :class:`AssistantDelta` ``done.data["trace"]``。"""
        from shared import contracts

        if not tag:
            raise ValueError("action tag is empty")
        if not trace:
            trace = contracts.new_trace()
        return contracts.pet_action(self.character, tag, source=source, trace=trace)

    def bubble_envelope(self, text: str, *, trace: str = "", ttl_ms: int = 6000,
                        mode: str = "replace") -> Any:
        from shared import contracts

        if not trace:
            trace = contracts.new_trace()
        return contracts.pet_bubble(self.character, text, ttl_ms=int(ttl_ms),
                                    mode=mode, trace=trace)

    def emotion_envelope(
        self,
        emotion: Optional[Dict[str, Any]] = None,
        *,
        trace: str = "",
        motion_tags: Optional[list] = None,
        expression_tags: Optional[list] = None,
        intensity: Optional[int] = None,
        source_actions: Optional[list] = None,
        window_fx: Optional[str] = None,
    ) -> Optional[Any]:
        """``pet.emotion``：真组装（13 情绪表在 :mod:`host.brain.emotion`）。

        推荐用法（S6 接线）—— 直接吃收尾的 done 数据，有信号一轮发**一条**::

            done = ...            # handle_turn 的 done.data
            env = brain.emotion_envelope(done["emotion"], trace=done["trace"])
            if env is not None:   # 无信号轮返回 None → 跳过发送（D-007）
                bus.send(env)

        **无信号时返回 ``None``**：``emotion`` 为空/None 且没有显式给任何字段 = 本轮不表达
        情绪，调用方跳过发送。**不发空情绪包**、也不发明 ``calm`` 兜底 —— 否则每轮都会把
        表情复位，和 S2 的「表情保持 5 s」打架（D-007 / 原版 `infer_emotion_behavior` 返回
        ``{}`` 时宠物端什么都不做）。

        ``emotion`` 可以是 ``AssistantTurn.emotion`` / ``done.data["emotion"]`` 整个 dict：
        本库字段 ``emotion``（名字）/ ``intensity`` / ``window_fx`` / ``tts_rate`` 里，
        契约只取 ``intensity / motion_tags / expression_tags / source_actions / window_fx``；
        ``tts_rate`` **不进** payload（契约没有这个字段），S3b 用
        ``done["emotion"]["tts_rate"]`` 当 ``SpeakRequest.speed``。

        也允许逐字段显式传（显式参数覆盖 ``emotion`` 里的同名值，组装/调试用）。
        """
        from shared import contracts

        data = dict(emotion or {})
        has_explicit = (
            motion_tags is not None or expression_tags is not None
            or intensity is not None or source_actions is not None or window_fx is not None
        )
        if not data and not has_explicit:
            return None                              # 无信号：不发空包（D-007）
        if motion_tags is None:
            motion_tags = data.get("motion_tags") or []
        if expression_tags is None:
            expression_tags = data.get("expression_tags") or []
        if source_actions is None:
            source_actions = data.get("source_actions") or []
        if intensity is None:
            intensity = data.get("intensity", 60)
        if window_fx is None:
            window_fx = data.get("window_fx") or ""
        if not trace:
            trace = contracts.new_trace()
        return contracts.pet_emotion(
            self.character,
            motion_tags=list(motion_tags),
            expression_tags=list(expression_tags),
            intensity=int(intensity),
            source_actions=list(source_actions),
            window_fx=str(window_fx or ""),
            trace=trace,
        )

    # -- 观测 ---------------------------------------------------------------
    def usage_summary(self, since: Optional[int] = None) -> Dict[str, Any]:
        return self.db.usage_summary(since=since, character=self.character)

    def last_turn(self) -> AssistantTurn:
        """最近一轮的终态（给自证/调试看，不进运行路径）。"""
        row = self.db.conn.execute(
            "SELECT * FROM turn_traces WHERE character=? ORDER BY id DESC LIMIT 1", (self.character,)
        ).fetchone()
        if row is None:
            return AssistantTurn(outcome="skipped", error="no_turn")
        data = dict(row)
        return AssistantTurn(
            outcome=str(data.get("outcome") or ""),
            trace_id=data.get("id"),
            usage={k: data.get(k) for k in ("prompt_tokens", "cache_hit", "cache_miss", "output_tokens")},
            latency_ms=int(data.get("latency_ms") or 0),
            first_text_ms=int(data.get("first_token_ms") or 0),
        )

    # -- 生命周期 -----------------------------------------------------------
    async def drain(self) -> None:
        await self.runner.drain()

    def close(self) -> None:
        if self._own_db:
            self.db.close()


__all__ = ["Brain", "default_db_path"]
