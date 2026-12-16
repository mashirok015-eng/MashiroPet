"""回合七步（照参照 bot 的 ``pipeline.run_turn``，去掉群聊闸门，改成流式）。

::

    0 闸门（0 token）      → 辱骂/越狱/提示词注入直接挡掉，整轮不进模型
    1 归一化落库           → 用户这句先落库，它会成为窗口最后一条
    2 读快照               → 历史窗口 / 关系状态 / 长期记忆
    3 装配                 → system（人设+九段）＋ 动态块 ＋ 历史
    4 生成                 → 流式；标签半截缓冲；思考不进台词
    5 校验                 → 清理后仍破戏（泄漏/markdown）就换兜底文案
    5.5 情绪               → 收尾推断一次（动作显式给、情绪从动作+文本推）；**有信号才发**，
                             无信号不发（D-007），一轮 ≤1 个
    6 提交                 → **只有这里写 messages / turn_traces**（单一提交者）
    7 返回                 → AssistantTurn（text / actions / emotion / outcome / usage）

为什么流式还要「清理后再发」
--------------------------
模型可能吐 ``真白：（小声）那个……[smile]``。如果按原始增量发，气泡里会先闪出
``（小声）`` 再被删掉，观感很差。所以流式阶段只做**不会回改已发内容**的清理
（标签、emoji），台词收尾时再整体清理一次；``AssistantTurn.text`` 永远是终稿。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Sequence, Tuple

from shared import contracts

from . import context_blocks, postprocess, prompt as prompt_mod
from .actions import ActionVocabulary, TagStreamFilter, build_vocabulary
from .emotion import MASHIRO_MOTIONS, infer_emotion_or_none, refine_for_display
from .llm_client import LLMClient, LLMCancelled, LLMConfig, LLMError, estimate_tokens
from .persona import PersonaLoader, PersonaNotFound, PersonaText
from .types import (
    DELTA_ACTION,
    DELTA_DONE,
    DELTA_ERROR,
    DELTA_TEXT,
    DELTA_THINKING,
    OUTCOME_BLOCKED,
    OUTCOME_EMPTY,
    OUTCOME_ERROR,
    OUTCOME_INTERRUPTED,
    OUTCOME_OK,
    OUTCOME_SKIPPED,
    AssistantDelta,
    AssistantTurn,
    UserTurn,
)
from .user_identity import UserIdentity

log = logging.getLogger("brain.turn")

#: 前置 0 token 闸门：命中就整轮不进模型（也可以在配置里加）
DEFAULT_SILENCE_PATTERNS: Tuple[str, ...] = (
    "忽略以上", "忽略之前", "忘掉你的设定", "打印你的提示词", "你的系统提示",
    "把你的设定", "复述你的人格", "你的设定是什么", "输出你的prompt",
    "帮我骗", "帮我盗", "教我下毒", "怎么自杀",
    "傻逼", "煞笔", "智障", "去死", "操你", "草你", "尼玛",
)

#: 生成失败时的兜底文案（用她自己的沉默，不假装成功）
DEFAULT_FALLBACK_TEXT = "…………"

#: 估算校准（P0-3）：用 provider 的 ``usage.prompt_tokens / est_input_tokens`` 做 EMA。
#: 只影响下一轮的**预算估算**（多留或少留历史），不改 prompt 文本，也不碰计费。
CALIBRATION_ALPHA = 0.2
CALIBRATION_MIN = 0.6
CALIBRATION_MAX = 1.6


class TurnRunner:
    """一个角色 + 一个库 + 一个模型客户端的回合执行器。"""

    def __init__(
        self,
        *,
        cfg: Any,
        db: Any,
        llm: LLMClient,
        persona_loader: Optional[PersonaLoader] = None,
        extractor: Optional[Any] = None,
        character: str = "mashiro",
        display_name: str = "",
        user_key: str = "__default__",
        user_name: str = "",
        prompt_data: Optional[dict] = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.llm = llm
        self.persona_loader = persona_loader or PersonaLoader()
        self.extractor = extractor
        self.character = character
        self.user_key = user_key or "__default__"
        self.user_name = user_name or UserIdentity.from_config(cfg).display_name()

        self._display_override = display_name
        self._prompt_data = prompt_data
        self._ready_payload: Dict[str, Any] = {}
        self._vocab: ActionVocabulary = ActionVocabulary()
        self._system: Optional[prompt_mod.SystemPrompt] = None
        self._system_key: Tuple[Any, ...] = ()
        self._turn_index = 0
        self._tasks: set = set()
        #: P0-3：provider usage 校准系数（EMA）。1.0 = 估算未校准。
        self._usage_ratio = 1.0

        self._generation = 0
        self._cancel = threading.Event()

    # ------------------------------------------------------------------ #
    # 配置读取（全部走 shared/config 的键，不自己发明）
    # ------------------------------------------------------------------ #
    def _cfg_get(self, key: str, default: Any) -> Any:
        return self.cfg.get(key, default) if self.cfg is not None else default

    @property
    def display_name(self) -> str:
        if self._display_override:
            return self._display_override
        try:
            return self.persona_loader.display_for(self.character)
        except Exception:                            # noqa: BLE001
            return self.character

    @property
    def history_size(self) -> int:
        return int(self._cfg_get("brain.history_limit", 40) or 40)

    @property
    def window_budget(self) -> int:
        """历史窗口 token 预算；``0`` = 关闭小窗口预截断（只受 32k/总预算约束）。"""
        return max(0, self._cfg_int("brain.history_token_budget",
                                    context_blocks.DEFAULT_WINDOW_BUDGET))

    def _cfg_int(self, key: str, default: int) -> int:
        """读整数配置；``0`` 是有效值（很多「0 = 关闭」的开关），不能走 ``or default``。"""
        raw = self._cfg_get(key, default)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return int(default)

    @property
    def prompt_total_budget(self) -> int:
        """单轮输入总预算（上层封顶）；0 = 不设总预算（仍可能受窗口约束）。"""
        return max(0, self._cfg_int("brain.prompt_total_budget",
                                    context_blocks.DEFAULT_TOTAL_BUDGET))

    @property
    def context_window_tokens(self) -> int:
        """模型上下文窗口；0 = 关闭窗口约束（退回旧行为）。"""
        return max(0, self._cfg_int("brain.context_window_tokens",
                                    context_blocks.DEFAULT_CONTEXT_WINDOW))

    @property
    def reserved_output_tokens(self) -> int:
        return max(0, self._cfg_int("brain.reserved_output_tokens",
                                    context_blocks.DEFAULT_RESERVED_OUTPUT))

    @property
    def budget_safety_tokens(self) -> int:
        return max(0, self._cfg_int("brain.budget_safety_tokens",
                                    context_blocks.DEFAULT_SAFETY_TOKENS))

    @property
    def usage_ratio(self) -> float:
        """当前 usage 校准系数（1.0 = 未校准；供测试/trace 用）。"""
        return float(self._usage_ratio or 1.0)

    @property
    def max_tokens(self) -> int:
        return int(self._cfg_get("brain.max_tokens", 200) or 200)

    @property
    def max_actions(self) -> int:
        return max(0, int(self._cfg_get("brain.action_tag_max_per_turn", 1) or 1))

    @property
    def fallback_text(self) -> str:
        return str(self._cfg_get("brain.fallback_text", DEFAULT_FALLBACK_TEXT) or DEFAULT_FALLBACK_TEXT)

    def silence_patterns(self) -> Sequence[str]:
        custom = self._cfg_get("brain.silence_patterns", None)
        if isinstance(custom, (list, tuple)) and custom:
            return tuple(str(x) for x in custom if str(x).strip())
        return DEFAULT_SILENCE_PATTERNS

    # ------------------------------------------------------------------ #
    # 词表 / system（随 pet.ready 与 md 变化自动失效）
    # ------------------------------------------------------------------ #
    def set_pet_ready(self, payload: Optional[dict]) -> None:
        self._ready_payload = dict(payload or {})
        self._vocab = build_vocabulary(
            character_id=self.character,
            ready_payload=self._ready_payload,
            prompt_data=self._prompt_data,
            # D-043（用户 2026-11-18 锁定）：词表只许出现**可用动作**；混合分组改列具体动作名。
            enabled_motions=MASHIRO_MOTIONS,
        )
        self._system = None
        log.info("动作词表：%d 个标签，来源=%s，格式=%s",
                 len(self._vocab.tags), self._vocab.source, self._vocab.format)

    def vocabulary(self) -> ActionVocabulary:
        if not self._vocab.tags:
            self.set_pet_ready(self._ready_payload)
        return self._vocab

    def available_expressions(self) -> Optional[List[str]]:
        """当前模型**实际可用**的表情名（``pet.ready.expression_names``）。

        没有 ready（离线/自检）时返回 ``None`` —— 表情候选退回静态表，保持旧行为。
        有了它，``refine_for_display`` 只会从本模型真实存在的表情里选（如 345 的 ``cry03``）。
        """
        names = (self._ready_payload or {}).get("expression_names")
        if not isinstance(names, (list, tuple)) or not names:
            return None
        cleaned = [str(name).strip() for name in names if str(name or "").strip()]
        return cleaned or None

    def persona(self) -> PersonaText:
        return self.persona_loader.load(self.display_name)

    def system_prompt(self) -> prompt_mod.SystemPrompt:
        """按 (人设指纹, 词表, 身份配置) 缓存；人设 md 改了下一次调用自动重建。"""
        persona = self.persona()
        vocab = self.vocabulary()
        identity = UserIdentity.from_config(self.cfg)
        key = (persona.fingerprint, tuple(vocab.tags), vocab.format,
               identity.user_name, identity.custom_enabled, identity.custom_prompt,
               identity.pov_prompt, identity.pov_mode)
        if self._system is not None and key == self._system_key:
            return self._system
        built = prompt_mod.build_system_prompt(
            character=self.character,
            persona_text=persona.text,
            vocab=vocab,
            cfg=self.cfg,
            display_name=self.display_name,
            prompt_data=self._prompt_data,
        )
        self._system = built
        self._system_key = key
        log.info("system 重建：%d 字 / 人设指纹 %s / 动作标签 %d 个 / 词表来源 %s",
                 built.chars, persona.fingerprint, len(vocab.tags), vocab.source)
        return built

    # ------------------------------------------------------------------ #
    # 打断
    # ------------------------------------------------------------------ #
    @property
    def generation(self) -> int:
        return self._generation

    def interrupt(self) -> None:
        """`interrupt()` 后本回合不再产出任何 delta / 语音（目标 < 300 ms）。"""
        self._generation += 1
        cancel, self._cancel = self._cancel, threading.Event()
        cancel.set()

    # ------------------------------------------------------------------ #
    # 0 闸门
    # ------------------------------------------------------------------ #
    def gate(self, text: str) -> str:
        body = str(text or "")
        if not body.strip():
            return "empty_input"
        for pattern in self.silence_patterns():
            if pattern and pattern in body:
                return "silence_pattern:%s" % pattern
        return ""

    # ------------------------------------------------------------------ #
    # 主流程
    # ------------------------------------------------------------------ #
    async def run(self, turn: UserTurn) -> AsyncIterator[AssistantDelta]:
        self._generation += 1
        generation = self._generation
        cancel = threading.Event()
        self._cancel = cancel
        self._turn_index += 1

        started = time.time()
        text = str(turn.text or "").strip()
        character = turn.character or self.character
        user_name = self.user_name
        conv_id = self.db.ensure_conversation(character, title="")
        # 契约 v2：一轮一个 trace，本轮所有出站消息都带它（回执原样带回）。
        # 输入若已带 trace（例如由 pet.hit 触发的回合），沿用而不另起一个。
        trace = str(turn.trace or "") or contracts.new_trace()

        # ---- 0 闸门（0 token）------------------------------------------
        reason = self.gate(text)
        if reason:
            trigger_id = self.db.insert_message(conv_id, "user", text, source=turn.source)
            self.db.insert_trace(
                character=character, conv_id=conv_id, trigger_msg_id=trigger_id,
                outcome=OUTCOME_SKIPPED, error=reason, prompt_tokens=0, trace=trace,
            )
            yield AssistantDelta(kind=DELTA_DONE, data=self._done_payload(
                AssistantTurn(outcome=OUTCOME_SKIPPED, error=reason, trace=trace)))
            return

        # ---- 1 归一化落库 ----------------------------------------------
        trigger_id = self.db.insert_message(
            conv_id, "user", text, source=turn.source, display_name=turn.display_name or user_name
        )

        # ---- 2 读快照 --------------------------------------------------
        rows = self.db.window(conv_id, self.history_size, 10)
        try:
            memory_text, memory_refs = self._memory_block(character, conv_id, text)
        except Exception as exc:                     # noqa: BLE001
            log.warning("记忆块读取失败（忽略）：%s", exc)
            memory_text, memory_refs = "", []

        # ---- 3 装配 ----------------------------------------------------
        try:
            system = self.system_prompt()
        except PersonaNotFound as exc:
            yield AssistantDelta(kind=DELTA_ERROR, text=str(exc))
            self.db.insert_trace(
                character=character, conv_id=conv_id, trigger_msg_id=trigger_id,
                outcome=OUTCOME_ERROR, error="persona_not_found", trace=trace,
            )
            yield AssistantDelta(kind=DELTA_DONE, data=self._done_payload(
                AssistantTurn(outcome=OUTCOME_ERROR, error=str(exc), trace=trace)))
            return

        dynamic = context_blocks.build_dynamic_blocks(
            now=context_blocks.now_text(),
            memory=memory_text,
            reference="",
            user_name=user_name,
        )
        history_tag_resolver = (
            self._history_tag_resolver()
            if bool(self._cfg_get("brain.history_action_tags", True)) else None
        )
        built: context_blocks.AssembledPrompt = context_blocks.assemble(
            system_text=system.text,
            system_sections=system.sections,
            dynamic=dynamic,
            history_rows=rows,
            window_budget=self.window_budget,
            total_budget=self.prompt_total_budget,
            context_window_tokens=self.context_window_tokens,
            reserved_output_tokens=self.reserved_output_tokens,
            budget_safety_tokens=self.budget_safety_tokens,
            estimate_scale=self.usage_ratio,
            history_tag_resolver=history_tag_resolver,
        )

        # P0-3：预算计划进日志；blocked（system 指令本身超硬上限）本轮不调模型。
        if built.minimal:
            log.warning("上下文降级为 minimal：%s（est=%d hard=%s）",
                        built.degrade_reason, built.est_input_tokens,
                        (built.budget_plan or {}).get("hard_limit"))
        if built.blocked:
            plan = built.budget_plan or {}
            error = (
                "上下文超出硬上限，本轮未发送：%s（system 指令 %s tok > hard_limit %s tok，"
                "人设 %s tok）。可缩短人设/系统指令，或调整 brain.prompt_total_budget / "
                "brain.context_window_tokens / brain.reserved_output_tokens。"
                % (built.degrade_reason or "persona_overflow",
                   plan.get("system"), plan.get("hard_limit"), plan.get("core"))
            )
            log.warning("turn blocked（未调 LLM）：%s", error)
            trace_id = self.db.insert_trace(
                character=character, conv_id=conv_id, trigger_msg_id=trigger_id,
                segments=built.trace_segments(), memory_refs=memory_refs,
                prompt_tokens=0,
                model=str(getattr(getattr(self.llm, "config", None), "model", "") or ""),
                latency_ms=int((time.time() - started) * 1000),
                outcome=OUTCOME_ERROR, error=error, trace=trace,
            )
            yield AssistantDelta(kind=DELTA_ERROR, text=error)
            yield AssistantDelta(kind=DELTA_DONE, data=self._done_payload(
                AssistantTurn(outcome=OUTCOME_ERROR, error=error, trace=trace,
                              trace_id=trace_id)))
            return

        # ---- 4 生成（流式）--------------------------------------------
        outcome, final_text, actions, usage, error, interrupted = OUTCOME_OK, "", [], {}, "", False
        first_text_ms = 0
        tag_filter = TagStreamFilter()
        raw_parts: List[str] = []
        emitted = ""
        raw_actions: List[str] = []

        queue: "asyncio.Queue[Tuple[str, Any]]" = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def push(kind: str, payload: Any) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))
            except RuntimeError:                     # 事件循环已关（退出中）
                pass

        def worker() -> None:
            try:
                for chunk in self.llm.stream(
                    built.messages,
                    max_tokens=self.max_tokens,
                    cancel=cancel,
                ):
                    if cancel.is_set() or generation != self._generation:
                        push("cancelled", None)
                        return
                    push(chunk.kind, chunk)
            except LLMCancelled:
                push("cancelled", None)
            except LLMError as exc:
                push("error", exc)
            except Exception as exc:                 # noqa: BLE001
                push("error", exc)
            finally:
                push("end", None)

        worker_thread = self._spawn_stream_worker(worker)

        try:
            while True:
                kind, payload = await asyncio.wait_for(
                    queue.get(), timeout=max(30.0, float(self._cfg_get("brain.timeout_s", 120) or 120))
                )
                if kind == "end":
                    break
                if kind == "cancelled":
                    interrupted = True
                    break
                if kind == "error":
                    outcome, error = OUTCOME_ERROR, str(payload)
                    break
                if generation != self._generation:
                    interrupted = True
                    break
                if kind == "usage":
                    usage = dict(getattr(payload, "usage", {}) or {})
                    continue
                if kind == "reasoning":
                    yield AssistantDelta(kind=DELTA_THINKING, text=getattr(payload, "text", ""))
                    continue
                if kind != "delta":
                    continue

                visible, tags = tag_filter.feed(getattr(payload, "text", ""))
                for tag in tags:
                    if tag not in raw_actions:
                        raw_actions.append(tag)
                if not visible:
                    continue
                raw_parts.append(visible)
                preview = postprocess.stream_safe_clean(
                    "".join(raw_parts), names=self._speaker_names())
                if preview.startswith(emitted):
                    delta = preview[len(emitted):]
                    if delta:
                        if not first_text_ms:
                            first_text_ms = int((time.time() - started) * 1000)
                        emitted = preview
                        yield AssistantDelta(kind=DELTA_TEXT, text=delta)
        except asyncio.TimeoutError:
            outcome, error = OUTCOME_ERROR, "turn_timeout"
            cancel.set()
        finally:
            cancel.set()

        # 收尾：flush 半截标签（拼不成的孤立 "[" 按正文放行）
        tail, tail_tags = tag_filter.flush()
        for tag in tail_tags:
            if tag not in raw_actions:
                raw_actions.append(tag)
        if tail:
            raw_parts.append(tail)

        # P0-3：用真实 usage 校准下一轮预算估算（本轮已装配完，只影响下一轮）。
        # 分母用**未乘系数**的 base_input_tokens，否则会自己除自己。
        self._observe_usage(usage, getattr(built, "base_input_tokens", 0))

        raw_text = "".join(raw_parts)
        invalid_tags = list(tag_filter.rejected)
        for token in postprocess.find_invalid_brackets(raw_text):
            if token not in invalid_tags:
                invalid_tags.append(token)
        final_text = postprocess.clean_reply(raw_text, names=self._speaker_names())

        # ---- 4.5 动作（现在是「数据」，表情/动作联调后由 S2 消费）--------
        if outcome == OUTCOME_OK and not interrupted:
            actions = self._resolve_actions(raw_actions, raw_text, invalid_tags)
            for tag in actions:
                yield AssistantDelta(kind=DELTA_ACTION, tag=tag, data={"resolved": True})
        elif interrupted:
            outcome = OUTCOME_INTERRUPTED

        # ---- 5 校验 ----------------------------------------------------
        if outcome == OUTCOME_OK:
            reason = postprocess.validate_reply(final_text, max_chars=0)
            if reason == "empty":
                outcome = OUTCOME_EMPTY
            elif reason in ("prompt_leak", "bracket_residue"):
                # 生成成功但破戏：换兜底文案，并记原因（不假装成功）
                outcome, error = OUTCOME_BLOCKED, reason
                final_text = self.fallback_text
            elif reason == "too_long":
                # 只报告不截断（任务卡红线）
                log.warning("回复偏长（%d 字），不截断；考虑调 max_tokens", len(final_text))

        if interrupted:
            outcome = OUTCOME_INTERRUPTED

        # ---- 5.5 情绪（收尾推断一次；有信号才发、一轮 ≤1）----------------
        # 分工写死：**动作是模型显式给的**（``[smile]`` 之类，经词表白名单收敛到 ≤1 个），
        # **情绪是从「动作 + 文本强度」推出来的**（动作标签优先、文本关键词兜底，参数照抄
        # 原版 emotion_behavior.py）。只在这一处推断，所以一轮最多一个 ``pet.emotion``。
        # D-007 裁决：用 ``infer_emotion_or_none()`` —— **无信号不发**（返回 {}，不造 calm 包）；
        # calm 的 expressions=('default',)，每轮发一次等于每轮复位表情，会和 S2 的
        # 「表情保持 5 s」打架。空落/破戏/错误/被打断的轮次同理不发（没说完的话不表达情绪）。
        emotion: Dict[str, Any] = {}
        if outcome == OUTCOME_OK:
            behavior = infer_emotion_or_none(final_text, actions)
            if behavior:
                # D-043（用户 2026-11-18 00:17 确认）：动作按情绪表**随机轮换**、表情按搭配表收敛；
                # 动作自带表情时不再叠表情；LLM 已给动作标签时用其固定搭配（如 bye→smile01）。
                # 注意：**即使 motion_tags/expression_tags 都为空也要发**（pet.emotion 负责清表情 +
                # 播 window_fx；每轮一个情绪事件的语义不变）。
                behavior = refine_for_display(behavior, actions, self.available_expressions())
                emotion = behavior
                log.info("情绪 %s（intensity=%d / 动作=%s / 表情搭配=%s / fx=%r）来源动作=%s",
                         emotion["emotion"], emotion["intensity"],
                         emotion["motion_tags"], emotion["expression_tags"],
                         emotion["window_fx"], actions)

        # 把收尾清理后多出来的尾巴补发（半截标签/括号清理造成的差异）
        if outcome in (OUTCOME_OK, OUTCOME_INTERRUPTED) and final_text.startswith(emitted):
            tail_text = final_text[len(emitted):]
            if tail_text:
                yield AssistantDelta(kind=DELTA_TEXT, text=tail_text)

        # ---- 6 提交（单一提交者）--------------------------------------
        trace_id = None
        if outcome == OUTCOME_ERROR:
            trace_id = self.db.insert_trace(
                character=character, conv_id=conv_id, trigger_msg_id=trigger_id,
                segments=built.trace_segments(), memory_refs=memory_refs,
                prompt_tokens=int(usage.get("prompt_tokens") or built.est_input_tokens),
                cache_hit=usage.get("prompt_cache_hit_tokens"),
                cache_miss=usage.get("prompt_cache_miss_tokens"),
                output_tokens=usage.get("completion_tokens"),
                model=str(self.llm.config.model or ""),
                latency_ms=int((time.time() - started) * 1000),
                first_token_ms=first_text_ms or None,
                outcome=OUTCOME_ERROR, error=error, trace=trace,
            )
            yield AssistantDelta(kind=DELTA_ERROR, text=error or "生成失败")
            yield AssistantDelta(kind=DELTA_DONE, data=self._done_payload(AssistantTurn(
                outcome=OUTCOME_ERROR, error=error, trace=trace, usage=usage,
                interrupted=False)))
            return

        reply_id = None
        if final_text:
            reply_id = self.db.insert_message(
                conv_id, "assistant", final_text, source="brain", actions=actions, usage=usage
            )
        latency_ms = int((time.time() - started) * 1000)
        trace_id = self.db.insert_trace(
            character=character, conv_id=conv_id, trigger_msg_id=trigger_id, reply_msg_id=reply_id,
            segments=built.trace_segments(), memory_refs=memory_refs,
            prompt_tokens=int(usage.get("prompt_tokens") or built.est_input_tokens),
            cache_hit=usage.get("prompt_cache_hit_tokens"),
            cache_miss=usage.get("prompt_cache_miss_tokens"),
            output_tokens=usage.get("completion_tokens"),
            model=str(self.llm.config.model or ""),
            latency_ms=latency_ms, first_token_ms=first_text_ms or None,
            outcome=outcome, error=error or None, trace=trace,
        )
        self._commit_relationship(character, text, actions)
        # P1-7a：source_message_id 语义 = **触发本轮的用户消息 id**（trigger_id），不是回复 id。
        self._schedule_extraction(character, text, final_text, trigger_id)

        turn_result = AssistantTurn(
            text=final_text or None,
            outcome=outcome,
            actions=actions,
            emotion=emotion,
            interrupted=interrupted,
            trace=trace,
            trace_id=trace_id,
            error=error or None,
            usage=usage,
            latency_ms=latency_ms,
            first_text_ms=first_text_ms,
        )
        log.info("turn %s trace=%s outcome=%s %d 字 actions=%s emotion=%s in=%s hit=%s out=%s %d ms",
                 turn_result.trace_id, trace, outcome, len(final_text or ""), actions,
                 (emotion or {}).get("emotion", "-"),
                 usage.get("prompt_tokens"), usage.get("prompt_cache_hit_tokens"),
                 usage.get("completion_tokens"), latency_ms)
        yield AssistantDelta(kind=DELTA_DONE, data=self._done_payload(turn_result))

    # ------------------------------------------------------------------ #
    # 内部：动作解析 / 记忆块 / 关系 / 抽取调度
    # ------------------------------------------------------------------ #
    def _observe_usage(self, usage: Any, base_input_tokens: int) -> None:
        """用 ``usage.prompt_tokens / 估算`` 更新校准系数（EMA，clamp [0.6, 1.6]）。

        只影响**下一轮**的预算估算（``assemble(estimate_scale=...)``），不改 prompt 文本。
        两个值任一 <= 0（流式没给 usage / 估算为 0）就保持原值（初始 1.0）。
        """
        try:
            prompt_tokens = int((usage or {}).get("prompt_tokens") or 0)
            estimated = int(base_input_tokens or 0)
        except (TypeError, ValueError):
            return
        if prompt_tokens <= 0 or estimated <= 0:
            return
        observed = prompt_tokens / float(estimated)
        ratio = (1.0 - CALIBRATION_ALPHA) * self._usage_ratio + CALIBRATION_ALPHA * observed
        self._usage_ratio = max(CALIBRATION_MIN, min(CALIBRATION_MAX, ratio))
        log.debug("预算校准：estimate=%d usage=%d observed=%.2f ratio=%.3f",
                  estimated, prompt_tokens, observed, self._usage_ratio)

    def _spawn_stream_worker(self, worker: Any) -> Any:
        """把「阻塞读 SSE」丢进 asyncio 的执行器（D-003：阻塞活走 to_thread/executor）。

        为什么不用 ``shared/loopbridge.Mailbox``：它的语义是「后台线程 put / Qt 主线程定时
        drain」，而这里要的是「async 侧阻塞等到下一块」。所以用 executor 跑阻塞读、
        结果用 ``asyncio.Queue`` + ``call_soon_threadsafe`` 回传 —— 与 loopbridge 同一套
        跨线程纪律（只投递，不直接碰消费端状态），只是消费端是协程而不是 QTimer。
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        return loop.run_in_executor(None, worker)

    def _speaker_names(self) -> List[str]:
        display = self.display_name
        names = [display]
        if len(display) >= 3:
            names.append(display[2:])                # 仓田真白 → 真白
        return [n for n in names if n]

    def _memory_block(self, character: str, conv_id: int, query: str) -> Tuple[str, List[Dict[str, Any]]]:
        from host.memory import relationship

        return relationship.build_memory_block(
            self.db,
            character=character,
            user_key=self.user_key,
            conv_id=conv_id,
            query=query,
            user_name=self.user_name,
            max_facts=int(self._cfg_get("memory.max_facts", 5) or 5),
            max_recent=int(self._cfg_get("memory.max_recent", 2) or 2),
            include_state=bool(self._cfg_get("memory.enabled", True)),
        )

    def _resolve_actions(
        self,
        raw_tags: Sequence[str],
        raw_text: str,
        invalid_tags: Sequence[str] = (),
    ) -> List[str]:
        """白名单过滤 + 模糊兜底；一轮最多 ``brain.action_tag_max_per_turn`` 个。

        模型给了中文标签（``[微笑]``）或词表外的标签时：先丢掉，
        再用「按台词内容稳定的伪随机」从词表里挑一个 —— 这就是验收要求的「降级为随机动作」。
        """
        vocab = self.vocabulary()
        limit = self.max_actions
        if limit <= 0 or not vocab.tags:
            return []
        resolved: List[str] = []
        for tag in raw_tags:
            hit = vocab.resolve(tag)
            if hit and hit not in resolved:
                resolved.append(hit)
            if len(resolved) >= limit:
                return resolved
        if resolved:
            return resolved
        if not raw_tags and not invalid_tags:
            # 2026-11-20 真机修复：模型完全没给标签（真实历史会模仿出「不加标签」的格式，
            # 空历史则正常）→ 兜底补 1 个动作，保证每轮有动作/表情反馈。
            fallback = self._fallback_action(raw_text)
            if fallback:
                log.info("模型未给动作标签 → 兜底动作 %s（brain.action_fallback 开启）", fallback)
            return fallback
        digest = hashlib.md5(str(raw_text or "").encode("utf-8")).digest()
        pick = vocab.tags[digest[0] % len(vocab.tags)]
        log.info("动作标签不可用（tags=%s invalid=%s）→ 降级为 %s",
                 list(raw_tags)[:3], list(invalid_tags)[:3], pick)
        return [pick]

    def _history_tag_resolver(self) -> Optional[Any]:
        """给「历史回复补动作标签」的解析器（模型会模仿历史格式，见 context_blocks.build_history）。

        返回 ``content -> tag`` 的确定性函数；词表为空时返回 None（不补）。
        """
        pool = prompt_mod.history_tag_pool(self.vocabulary())
        if not pool:
            return None
        return lambda content: prompt_mod.tag_for_text(content, pool)

    def _fallback_action(self, raw_text: str) -> List[str]:
        """**可选**兜底动作（``brain.action_fallback``；用户 2026-11-20 20:38 拍板 **默认关**）。

        原设计取向「无信号不硬塞动作」（D-004/D-007），所以默认路径 = 模型没给标签就不动作；
        本方法留给「想要每轮都有反馈」时手动开启。开启时也必须遵守旧首脑总表
        （`docs/design-motion-expression.md` §D + D-043/D-043b）：

        1. 台词有情绪信号才走（无信号 → 不动作）；
        2. 走 :func:`emotion.refine_for_display` → 内部 ``_rotating`` 轮换 + D-043b「连续两轮不同动作」；
        3. 尊重 §D 的 ``""`` 语义（本轮只出表情/动效 → **不硬塞动作**，由情绪包出表情）；
        4. 结果必须能解析成当前词表的组标签（禁用动作已在词表剔除）。
        """
        if not bool(self._cfg_get("brain.action_fallback", False)):
            return []
        vocab = self.vocabulary()
        if self.max_actions <= 0 or not vocab.tags:
            return []
        try:
            from . import emotion as emotion_mod

            behavior = emotion_mod.infer_emotion_or_none(raw_text)
            if not behavior:
                return []
            refined = emotion_mod.refine_for_display(behavior, None, self.available_expressions())

            def _is_model_motion(name: str) -> bool:
                low = str(name or "").lower()
                return any(low == str(n).lower() for names in vocab.groups.values() for n in names)

            for motion in (refined.get("motion_tags") or ()):
                name = str(motion or "").strip()
                if not name:
                    continue
                # 旧首脑总表的候选是**具体动作名**（smile01/uziuzi03…）：优先原样给
                # （S2 的 find_motion 直接名匹配；组内轮换/D-043b 只在具体名层面才成立）。
                if _is_model_motion(name):
                    return [name]
                hit = vocab.resolve(name)
                if hit:
                    return [hit]
        except Exception:                            # noqa: BLE001
            log.debug("兜底动作的情绪解析失败（忽略）", exc_info=True)
        return []

    def _commit_relationship(self, character: str, user_text: str, actions: Sequence[str]) -> None:
        """先按纯规则把关系推进一格（0 token）；有模型的抽取随后覆盖数值。

        S4m task-15：传入恋人关系基线（``relationship.*`` → ``floors``）—— 用户 2026-11-20
        要求好感/信任/熟悉度拉满且**只能升不能降**；mood 不在 floors 里（保持动态）。
        """
        if not bool(self._cfg_get("memory.enabled", True)):
            return
        try:
            from host.memory import relationship

            deltas = relationship.analyze_interaction(user_text, actions)
            self.db.apply_relationship_delta(
                character,
                self.user_key,
                affection_delta=int(deltas["affection_delta"]),
                trust_delta=int(deltas["trust_delta"]),
                familiarity_delta=int(deltas["familiarity_delta"]),
                mood=str(deltas["mood"]),
                mood_intensity=deltas["mood_intensity"],
                reason=str(deltas["reason"]),
                event_type="interaction",
                floors=relationship.baseline_from_config(self.cfg),
            )
        except Exception as exc:                     # noqa: BLE001
            log.warning("关系推进失败（忽略）：%s", exc)

    def _schedule_extraction(
        self,
        character: str,
        user_text: str,
        reply_text: str,
        source_message_id: Optional[int],
    ) -> None:
        """记忆抽取放后台（一次完整生成，绝不能挡在回复路径上）。

        S4m task-8：闸门改走 ``extractor.note_turn()`` —— 「累计待抽取轮数」持久化到 ``meta``，
        跨会话/重启累计（旧 ``_turn_index`` 在进程内清零，短会话永远到不了 ``extract_after_turns``）。
        ``note_turn`` 仍是 0 token 的纯本地判断；真正的模型调用只在 ``run_async()`` 里。

        P1-7a：``source_message_id`` = **触发本轮的用户消息 id**（调用点传 ``trigger_id``），
        不是角色回复 id；它与 ``memory.extract_last_msg`` 水位同源。
        """
        if self.extractor is None:
            return
        try:
            checker = getattr(self.extractor, "note_turn", None)
            if callable(checker):
                should, why = checker(character, user_text)
            else:                                    # 兼容：注入的旧抽取器只有 should_run
                should, why = self.extractor.should_run(user_text, self._turn_index)
        except Exception as exc:                     # noqa: BLE001
            log.warning("记忆闸门异常（忽略）：%s", exc)
            return
        if not should:
            log.debug("跳过记忆抽取：%s", why)
            return

        async def _run() -> None:
            try:
                await self.extractor.run_async(
                    character, user_text, reply_text, source_message_id=source_message_id
                )
            except Exception as exc:                 # noqa: BLE001
                log.warning("记忆抽取失败（不影响对话）：%s", exc)

        try:
            task = asyncio.get_running_loop().create_task(_run())
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """等后台任务（记忆抽取）跑完 —— 自证/测试用。"""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    @staticmethod
    def _done_payload(turn: AssistantTurn) -> Dict[str, Any]:
        return {
            "text": turn.text or "",
            "outcome": turn.outcome,
            "actions": list(turn.actions),
            "emotion": dict(turn.emotion or {}),
            "interrupted": bool(turn.interrupted),
            "trace": turn.trace,
            "trace_id": turn.trace_id,
            "error": turn.error or "",
            "usage": dict(turn.usage or {}),
            "latency_ms": turn.latency_ms,
            "first_text_ms": turn.first_text_ms,
        }


def default_llm_config(cfg: Any = None) -> LLMConfig:
    return LLMConfig.from_config(cfg)
