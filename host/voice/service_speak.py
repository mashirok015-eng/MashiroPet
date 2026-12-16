# -*- coding: utf-8 -*-
"""「说」的串线：**实现冻结的 ``TtsBackend``**（`host/voice/service.py`，6 个成员原样，不新增）。

批量接口（D-006i，非冻结协议方法）
-----------------------------------
:meth:`GsvSpeakBackend.speak_batch`：一段话的**多句并行预合成 + 全就绪后无缝连播**。
每句独立走同一套 policy→translate→normalize→synth（并发上限 2–3），全部就绪后一次
``player.play_sequence`` 按序连播：句间没有「等下一句合成」的空档，口型 ``at`` 跨句连续；
某句失败只跳过该句，全失败只出文字（不抛）；打断沿用 abort/generation 语义。
逐句旧行为由调用方开关 ``voice.continuous_playback=False`` 回退（见 ``host/integrate.py``）。

一次 ``speak`` 的流水（顺序 = D-001 的硬约束）
-----------------------------------------------
::

    ① 三道检查（policy.evaluate，顺序写死）
         该不该出声 → 服务在不在 → 文本够不够
         ✗ 任一不过 → 日志记 skip，**在翻译之前 return**（不翻译、不合成、不重试）
    ② 翻译（仅当中文待翻：含汉字且无假名；已是日语直接过）
    ③ 朗读归一化 tts_text.normalize_for_tts（S7 已实装：只收敛朗读轨）
    ④ GSV 合成（POST /tts，20 参数，to_thread；打断时提前返回并 close 响应）
    ⑤ 播放 + 30 Hz 口型：player 发 (level, form, at=实际播放位置)，这里包成
       ``SpeakStart`` / ``LipFrame``×N / ``SpeakEnd`` 推进事件回调

打断
----
:meth:`abort` 只做三件快事：``generation += 1`` → ``gsv.close_active()``（close 未完成的
HTTP 响应）→ ``player.abort()``（abort 输出流 + 清队列）。``speak`` 的下一次轮询就会
尽快返回且**不抛**；``SpeakEnd.interrupted = True`` 由 ``speak`` 自己发。

事件
----
只发 ``shared.events`` 的 ``SpeakStart`` / ``LipFrame`` / ``SpeakEnd``（进程内 dataclass）。
跨进程的 ``pet.lip`` 信封用 :func:`lip_envelope` 构造（内部走 ``contracts.pet_lip``，
**不手写 dict**；S6 接线时一行就够）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping

from shared import contracts
from shared.contracts import Envelope
from shared.events import (
    AbortRequest,          # noqa: F401 —— 对外 re-export（S4/S6 少 import 一处）
    LipFrame,
    SpeakEnd,
    SpeakRequest,
    SpeakStart,
)
from host.voice.service import EventListener    # noqa: F401 —— 权威签名在冻结文件里
from host.voice.splitter import has_kana
from host.voice import gsv as gsv_mod
from host.voice import player as player_mod
from host.voice import translate as translate_mod
from host.voice import tts_text
from host.voice.policy import PolicyDecision, VoicePolicy

__all__ = [
    "GsvSpeakBackend",
    "create_tts_backend",
    "lip_envelope",
]

log = logging.getLogger("voice.speak")

#: 播放期间合成/播放轮询间隔（秒）：打断响应要 < 300 ms，20 ms 足够细。
_POLL_S = 0.02

#: 批量预合成并发上限（D-006i）：2 = 首音等待≈「最慢一句」，又不把 GSV/翻译 API 打爆。
#: 可用 ``voice.batch_concurrency`` 覆盖（钳 1–4；1 = 预合成串行、但仍「全就绪再连播」）。
BATCH_CONCURRENCY = 2


def _clamp_batch_concurrency(value: Any) -> int:
    """批量预合成并发：钳在 1–4（坏值回落到缺省 2）。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = BATCH_CONCURRENCY
    return max(1, min(4, number))


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    """通用整数钳制（配置坏值回落 default）。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


#: hybrid 预取（D-006o）：首段就绪后再等几段就绪再开播，把「句间空隙」提前吃掉。
#: 配置 ``voice.hybrid_prefetch_segments``（缺省 2；1 = 旧「首段就绪即开播」行为）。
DEFAULT_HYBRID_PREFETCH_SEGMENTS = 2
#: 预取等待上限（毫秒）：等不到也开播，不让长尾把首音卡死。配置 ``voice.hybrid_prefetch_timeout_ms``。
DEFAULT_HYBRID_PREFETCH_TIMEOUT_MS = 1500
#: 翻译并发（D-006o）：翻译是 API 可并行；**合成仍串行**（GSV 单模型，实测 1 路最优）。
#: 配置 ``voice.translate_concurrency``（缺省 2）。
DEFAULT_TRANSLATE_CONCURRENCY = 2


#: 播放模式（D-006k，配置 ``voice.playback_mode``；选择在 service 内部，integrate 不用知道）：
#: * ``hybrid``（默认）：① 各句并行预合成 → ② **首段就绪立刻开播** → ③ 后续段合成完就追加到
#:   同一条连续播放流（采样级无缝、口型 at/seq 跨段连续）；某段在前段播完时还没就绪 → 播放器等它
#:   （唯一可能的句间空隙；日志 ``hybrid 等待下一段 X ms（合成长尾）``）。首音不再被长尾拖住；
#: * ``all_ready``：全部预合成完才一次连播（D-006i 旧行为，A/B 对比用）；
#: * ``sequential``：旧逐句 ``speak()``（等价 integrate 的 ``voice.continuous_playback=False``）。
PLAYBACK_MODES = ("hybrid", "all_ready", "sequential")
DEFAULT_PLAYBACK_MODE = "hybrid"


def _resolve_playback_mode(value: Any) -> str:
    """配置值 → 三档模式之一（坏值/缺省 = ``hybrid``）。"""
    mode = str(value or "").strip().lower()
    return mode if mode in PLAYBACK_MODES else DEFAULT_PLAYBACK_MODE


def lip_envelope(character: str, frame: LipFrame) -> Envelope:
    """``LipFrame`` → ``pet.lip`` 信封。**唯一构造点**（内部走 contracts.pet_lip）。

    S6 把事件回调里的 ``LipFrame`` 转成总线消息时只用这一行，避免各处手写 payload。
    """
    return contracts.pet_lip(
        character,
        frame.level,
        frame.form,
        at=frame.at,
        seq=frame.seq,
    )


class GsvSpeakBackend:
    """GPT-SoVITS 逐句合成 + 播放 + 口型的 ``TtsBackend`` 实现。"""

    # -- TtsBackend：属性 ---------------------------------------------------
    @property
    def name(self) -> str:
        """后端名（日志用）。"""
        return "gpt-sovits-api-v2"

    def __init__(
        self,
        cfg: Any = None,
        *,
        character: str | None = None,
        client: gsv_mod.GsvClient | None = None,
        translator: translate_mod.Translator | None = None,
        player: player_mod.Player | None = None,
        policy: VoicePolicy | None = None,
        voices_file: str | None = None,
        endpoint: str | None = None,
        device: Any = None,
        warmup: bool = True,
        batch_concurrency: int | None = None,
    ) -> None:
        self.cfg = cfg if cfg is not None else _default_config()
        self.character = str(
            character
            or _cfg_get(self.cfg, "models.active_character", "mashiro")
            or "mashiro"
        )
        self._client = client or gsv_mod.GsvClient(
            voice_id=str(_cfg_get(self.cfg, "tts.voice_id", "") or "") or None,
            voices_file=voices_file or str(_cfg_get(self.cfg, "tts.voices_file", "") or "") or None,
            endpoint=endpoint or str(_cfg_get(self.cfg, "tts.endpoint", "") or "") or None,
            probe_cache_s=float(_cfg_get(self.cfg, "tts.probe_cache_s", 30) or 30),
        )
        self._translator = translator if translator is not None else translate_mod.AuxLlmTranslator(self.cfg)
        self.mute = _resolve_mute(self.cfg)
        self._player = player or player_mod.Player(
            device=device if device is not None else _cfg_get(self.cfg, "voice.device", ""),
            mute=self.mute,
            # D-052：口型上限与 pet 渲染侧同键（voice.lip_max_open）；None 时用源码 0.55。
            max_open=float(_cfg_get(self.cfg, "voice.lip_max_open", 0.55) or 0.55),
        )
        self._policy = policy or VoicePolicy(
            min_chars=int(_cfg_get(self.cfg, "tts.min_chars", 4) or 4),
        )
        self._warmup_enabled = bool(warmup)
        #: 批量预合成并发上限（D-006i；配置 ``voice.batch_concurrency`` 可覆盖，钳 1–4）。
        self._batch_concurrency = _clamp_batch_concurrency(
            batch_concurrency
            if batch_concurrency is not None
            else _cfg_get(self.cfg, "voice.batch_concurrency", BATCH_CONCURRENCY)
        )
        #: 播放模式（D-006k；``voice.playback_mode`` ∈ hybrid/all_ready/sequential，缺省 hybrid）。
        self._playback_mode = _resolve_playback_mode(
            _cfg_get(self.cfg, "voice.playback_mode", DEFAULT_PLAYBACK_MODE)
        )
        #: hybrid 预取（D-006o）：开播前至少等到几段就绪（缺省 2；1=旧行为）。
        self._hybrid_prefetch_segments = _clamp_int(
            _cfg_get(self.cfg, "voice.hybrid_prefetch_segments", DEFAULT_HYBRID_PREFETCH_SEGMENTS),
            DEFAULT_HYBRID_PREFETCH_SEGMENTS, 1, 4,
        )
        #: hybrid 预取等待上限（毫秒；0=不额外等；缺省 1500）。
        self._hybrid_prefetch_timeout_ms = _clamp_int(
            _cfg_get(self.cfg, "voice.hybrid_prefetch_timeout_ms", DEFAULT_HYBRID_PREFETCH_TIMEOUT_MS),
            DEFAULT_HYBRID_PREFETCH_TIMEOUT_MS, 0, 10000,
        )
        #: 翻译阶段并发（D-006o；缺省 2。合成并发仍走 ``_batch_concurrency``，真机建议 1）。
        self._translate_concurrency = _clamp_int(
            _cfg_get(self.cfg, "voice.translate_concurrency", DEFAULT_TRANSLATE_CONCURRENCY),
            DEFAULT_TRANSLATE_CONCURRENCY, 1, 4,
        )
        if self.mute:
            log.info("[speak] 静音开关命中（voice.mute / BANDORIPET_NO_AUDIO）→ "
                     "null sink：口型照发、不写音频设备")

        self._listeners: list[EventListener] = []
        self._wav_listeners: list[Callable[[bytes, str, SpeakRequest], Any]] = []
        self._generation = 0
        self._speak_lock: asyncio.Lock | None = None
        self._pending_synth: set[asyncio.Future[Any]] = set()
        self._prepared = False
        self._prepare_issues: list[str] = []
        self._warmup_ms = 0.0
        self._last_at = -1.0
        self._speak_started = 0.0
        self._closed = False
        #: 自证/日志用的计数器（协议外只读属性，不是新方法）。
        self.stats: dict[str, Any] = {
            "speak_calls": 0,
            "batch_calls": 0,
            "batch_segments": 0,
            "skips": 0,
            "translate_calls": 0,
            "synth_attempts": 0,
            "synth_ok": 0,
            "speak_starts": 0,
            "speak_ends": 0,
            "aborts": 0,
            "lip_frames": 0,
            "last_skip_reason": "",
            "last_decision": {},
            "last_first_audio_ms": 0.0,
            "last_translate_ms": 0.0,
            "last_synth_ms": 0.0,
        }

    # -- TtsBackend：属性 ---------------------------------------------------
    @property
    def available(self) -> bool:
        """服务在不在（活探针，30 s 缓存；不含「权重是否已设」，那是 prepare 的职责）。"""
        try:
            return bool(self._client.available)
        except Exception as exc:                             # noqa: BLE001 —— 探针坏了=不可用
            log.warning("[speak] available 探针异常：%s", exc)
            return False

    # -- TtsBackend：事件 ---------------------------------------------------
    def subscribe(self, on_event: EventListener) -> None:
        """注册事件回调（可多次注册）。"""
        self._listeners.append(on_event)

    def subscribe_wav(self, on_wav: Callable[[bytes, str, SpeakRequest], Any]) -> None:
        """注册合成 WAV 回调（如 S8 双端音频转发）。"""
        self._wav_listeners.append(on_wav)

    def _emit_wav(self, wav: bytes, text: str, req: SpeakRequest) -> None:
        for listener in list(self._wav_listeners):
            try:
                listener(wav, text, req)
            except Exception:                                # noqa: BLE001 —— 回调问题不拖垮播放
                log.exception("[speak] WAV 回调失败（忽略）")

    def _emit(self, event: Any) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:                                # noqa: BLE001 —— 回调问题不拖垮播放
                log.exception("[speak] 事件回调失败（忽略）：%r", type(event).__name__)

    # -- TtsBackend：生命周期 -------------------------------------------------
    async def prepare(self) -> list[str]:
        """启动时调一次：探服务 → 设权重 → 设默认参考音频 → 预热合成 → 报问题列表。

        返回问题列表（空 = 就绪）。**能分别报出**「服务未起 / 权重未设 / 参考音频缺失」，
        以及「翻译不可用（无 LLM key）」。
        """
        issues: list[str] = []
        profile = self._client.profile
        log.info("[speak] prepare：voice=%s character=%s endpoint=%s", profile.voice_id,
                 self.character, self._client.endpoint)

        quick = await asyncio.to_thread(self._client.probe, deep=False, force=True)
        if not quick.ok:
            issues.append(quick.message)
            if quick.detail:
                issues.append(f"  ↳ {quick.detail}")
            log.warning("[speak] prepare：%s", quick.message)
        else:
            try:
                messages = await asyncio.to_thread(self._client.set_weights)
                log.info("[speak] 权重已设：%s", "；".join(messages))
            except gsv_mod.GsvWeightsNotSet as exc:
                issues.append(f"权重未设：{exc}")
            except gsv_mod.GsvError as exc:
                issues.append(f"权重未设：{exc}")
            try:
                await asyncio.to_thread(self._client.set_refer_audio)
            except gsv_mod.GsvRefAudioMissing as exc:
                issues.append(f"参考音频缺失：{exc}")
            except gsv_mod.GsvError as exc:
                # set_refer_audio 是可选优化（请求里仍显式传 ref_audio_path），失败不阻塞
                log.warning("[speak] set_refer_audio 失败（可忽略，合成时仍显式传参考音频）：%s", exc)
            if self._warmup_enabled and not issues:
                try:
                    self._warmup_ms = await asyncio.to_thread(self._warmup_synth)
                    log.info("[speak] 预热完成：%.0f ms（首句不再含模型加载）", self._warmup_ms)
                except gsv_mod.GsvWeightsNotSet as exc:
                    issues.append(f"权重未设：{exc}")
                except gsv_mod.GsvRefAudioMissing as exc:
                    issues.append(f"参考音频缺失：{exc}")
                except gsv_mod.GsvServiceDown as exc:
                    issues.append(f"服务未起：{exc}")
                except gsv_mod.GsvError as exc:
                    issues.append(f"预热合成失败：{exc}")

        if not self._translator.available:
            issues.append(
                "翻译不可用：" + getattr(
                    self._translator, "status_text",
                    lambda: "未配置 LLM（中文台词只会出文字）",
                )()
            )
        self._prepare_issues = issues
        self._prepared = not issues
        return issues

    def _warmup_synth(self) -> float:
        """预热一次合成（固定日语小句；只为把模型加载/首次推理挪到启动阶段）。"""
        started = time.perf_counter()
        self._client.tts("あ、あの…", speed=1.0)
        return (time.perf_counter() - started) * 1000.0

    # -- TtsBackend：说 -----------------------------------------------------
    async def speak(self, req: SpeakRequest) -> None:
        """合成并播完一句；被 abort 时尽快返回（不抛）。"""
        self.stats["speak_calls"] += 1
        self._speak_started = time.perf_counter()
        async with self._lock():
            generation = self._generation
            text = str(getattr(req, "text", "") or "")
            log.info("[speak] utterance=%s lang=%s speed=%.2f text=%r",
                     req.utterance_id, req.lang, req.speed, text)

            # ---- ① 三道检查（顺序写死；全部在翻译之前）-------------------
            decision = self._evaluate_policy(text)
            if not decision.should_speak:
                self._skip(decision.stage, decision.reason)
                return

            # ---- ② 翻译（仅中文；已是日语直接过）-------------------------
            japanese = await self._translate_step(decision.text)
            if japanese is None:
                return
            if self._generation != generation:
                log.info("[speak] 翻译后已被打断 → 直接返回")
                return

            # ---- ③ 朗读归一化（S7：tts_text 只收敛朗读轨）----------------
            normalized = self._normalize_step(japanese)
            if normalized is None:
                return
            japanese = normalized

            # ---- ④ 合成 -------------------------------------------------
            try:
                wav = await self._synth(japanese, req, generation)
            except gsv_mod.GsvAborted:
                log.info("[speak] 合成阶段被打断 → 返回（不抛）")
                return
            except gsv_mod.GsvError as exc:
                self._skip("synth", f"合成失败（{exc.kind}）：{exc}")
                return
            if wav is None:
                return
            if self._generation != generation:
                log.info("[speak] 合成完但已打断 → 丢掉音频返回")
                return

            # ---- ⑤ 播放 + 口型 ------------------------------------------
            await self._play(wav, japanese, req, generation)

    # -- 单句步骤（speak / speak_batch 共用，D-006i 拆出来并行跑） ----------
    def _evaluate_policy(
        self, text: str, *, service_ok: bool | None = None,
    ) -> PolicyDecision:
        """① 三道检查。批量预合成时传一次探针结果，避免并发探针/重复 HTTP。"""
        probe = (
            (lambda: bool(service_ok))
            if service_ok is not None
            else (lambda: self._client.available)
        )
        decision = self._policy.evaluate(text, probe=probe)
        self.stats["last_decision"] = decision.as_dict()
        return decision

    async def _translate_step(self, text: str) -> str | None:
        """② 翻译（仅中文；已是日语直接过）。失败 → SKIP 并返回 ``None``（只出文字）。"""
        japanese = str(text or "")
        if not translate_mod.needs_translation(japanese):
            return japanese
        if not self._translator.available:
            self._skip(
                "translate",
                f"翻译不可用（{getattr(self._translator, 'status_text', lambda: '未配置')()}）",
            )
            return None
        try:
            started = time.perf_counter()
            out = await asyncio.to_thread(
                translate_mod.translate_text, self._translator, japanese
            )
            self.stats["translate_calls"] += 1
            self.stats["last_translate_ms"] = (time.perf_counter() - started) * 1000.0
            return out
        except Exception as exc:                     # noqa: BLE001 —— 翻译失败只出文字
            self._skip("translate", f"翻译失败（不重试，只出文字）：{exc}")
            return None

    def _normalize_step(self, japanese: str) -> str | None:
        """③ 朗读归一化（S7 已实装）。归一化后为空 → SKIP 并返回 ``None``。"""
        out = tts_text.normalize_for_tts(japanese)
        if not out:
            self._skip("normalize", "归一化后为空")
            return None
        return out

    # -- 批量：三种播放模式（D-006i / D-006k） ------------------------------
    async def speak_batch(self, requests: list[SpeakRequest]) -> int:
        """一段话多句：按 ``voice.playback_mode`` 分三种编排（单句步骤完全相同）。

        * ``hybrid``（默认，D-006k）：各句并行预合成（并发上限 ``batch_concurrency``）；
          **首段就绪立刻开播**，后续段合成完再 ``append`` 到**同一条连续播放流**（采样级无缝、
          口型 ``at``/``seq`` 跨段连续）。某段在前段播完时还没就绪 → 播放器等它（唯一可能的空隙，
          打 ``[speak] hybrid 等待下一段 X ms（合成长尾）``）。**首音 ≈ 首段合成时间**，不再被长尾拖住。
        * ``all_ready``（D-006i 旧行为）：全部预合成完才一次 ``play_sequence`` 连播（A/B 对比用）。
        * ``sequential``：旧逐句 ``speak()``（等价 integrate 的 ``continuous_playback=False``）。

        三模式共同语义：某句失败/被 policy 跳过 → 只跳过该句；全失败 → 只出文字（不抛）；
        打断 → 停止合成/播放并尽快返回，正在播则 ``SpeakEnd(interrupted=True)``（开播前被打断不补发事件）；
        事件 ``SpeakStart`` = 首段开播前、``SpeakEnd`` = 整段播完/打断（``utterance_id`` 用首句的）。
        返回：送入播放的段数（0 = 本批没有可播内容）。
        """
        text_requests = [req for req in requests if str(getattr(req, "text", "") or "")]
        self.stats["batch_calls"] += 1
        mode = self._playback_mode
        if mode == "sequential":
            log.info("[speak] batch mode=sequential（旧逐句行为）：%d 句", len(text_requests))
            played = 0
            for req in text_requests:
                await self.speak(req)
                played += 1
            return played
        self.stats["speak_calls"] += len(text_requests)
        self._speak_started = time.perf_counter()
        async with self._lock():
            generation = self._generation
            if not text_requests:
                return 0
            log.info("[speak] batch 开始：%d 句，mode=%s，并发上限 %d",
                     len(text_requests), mode, self._batch_concurrency)
            tasks = self._create_prepare_tasks(text_requests, generation)
            try:
                if mode == "all_ready":
                    prepared = await asyncio.gather(*tasks)
                    if self._generation != generation:
                        log.info("[speak] batch 预合成阶段被打断 → 丢弃音频，不播放（不补发事件）")
                        return 0
                    segments = [item for item in prepared if item is not None]
                    self.stats["batch_segments"] += len(segments)
                    if not segments:
                        log.info("[speak] batch：%d 句全部跳过/失败 → 只出文字（不抛）",
                                 len(text_requests))
                        return 0
                    log.info(
                        "[speak] batch 预合成完成：%d/%d 句就绪（等待 %.0f ms）→ "
                        "打开播放器连续播放（队列 %d 段）",
                        len(segments), len(text_requests),
                        (time.perf_counter() - self._speak_started) * 1000.0, len(segments),
                    )
                    return await self._play_sequence(segments, generation)
                return await self._speak_hybrid(text_requests, tasks, generation)
            finally:
                pending = [task for task in tasks if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

    def _create_prepare_tasks(
        self, reqs: list[SpeakRequest], generation: int,
    ) -> list[asyncio.Task]:
        """为每句建一个预合成 task：**阶段 A 翻译并行 / 阶段 B 合成按句序串行**（D-006o）。

        * 阶段 A：policy → translate → normalize，用 ``translate_concurrency`` 限并发（翻译 API 可并行）；
        * 阶段 B：合成用 ``batch_concurrency`` 限并发（真机 GSV 1 路最优），且**按句序排队**——
          第 i 句等前一句合成结束才开始，这样 hybrid 预取/追加都严格按句序，不会出现
          「第 2 句先合成完、第 1 句还在翻译」把首段拖后。

        每个 task 返回 ``(req, japanese, wav)`` 或 ``None``（跳过/失败，不抛）。
        """
        translate_sem = asyncio.Semaphore(self._translate_concurrency)
        synth_sem = asyncio.Semaphore(self._batch_concurrency)
        service_ok = bool(self.available)            # 一次探针（语义：仍在翻译前检查服务）
        #: 句序合成闸门：gates[0] 一开始就开；第 i 句结束（成功/失败）就放行第 i+1 句。
        synth_gates = [asyncio.Event() for _ in reqs]
        synth_gates[0].set()

        async def prepare_one(
            index: int, req: SpeakRequest,
        ) -> tuple[SpeakRequest, str, bytes] | None:
            try:
                if self._generation != generation:
                    return None
                started = time.perf_counter()
                decision = self._evaluate_policy(
                    str(getattr(req, "text", "") or ""), service_ok=service_ok,
                )
                if not decision.should_speak:
                    self._skip(decision.stage, decision.reason)
                    return None
                async with translate_sem:                # 阶段 A：翻译并行（不同句可同时翻）
                    japanese = await self._translate_step(decision.text)
                if japanese is None:
                    return None
                if self._generation != generation:
                    log.info("[speak] batch 第 %d 句翻译后已被打断 → 丢弃", index + 1)
                    return None
                normalized = self._normalize_step(japanese)
                if normalized is None:
                    return None
                japanese = normalized
                await synth_gates[index].wait()          # 阶段 B：按句序等前一句合成结束
                try:
                    async with synth_sem:
                        wav = await self._synth(japanese, req, generation)
                except gsv_mod.GsvAborted:
                    log.info("[speak] batch 第 %d 句合成阶段被打断 → 丢弃", index + 1)
                    return None
                except gsv_mod.GsvError as exc:
                    self._skip("synth", f"合成失败（{exc.kind}）：{exc}")
                    return None
                if wav is None or self._generation != generation:
                    return None
                log.debug("[speak] batch 第 %d/%d 句预合成完成（翻译+合成 %.0f ms，"
                          "阶段A 并行/阶段B 串行）",
                          index + 1, len(reqs), (time.perf_counter() - started) * 1000.0)
                return (req, japanese, wav)
            finally:
                if index + 1 < len(synth_gates):
                    synth_gates[index + 1].set()

        return [
            asyncio.create_task(prepare_one(index, req), name=f"tts-prep-{index}")
            for index, req in enumerate(reqs)
        ]

    @staticmethod
    def _prepare_result(
        task: asyncio.Task, index: int,
    ) -> tuple[SpeakRequest, str, bytes] | None:
        """取预合成 task 结果：异常按「跳过该句」处理，``CancelledError`` 向上传播。"""
        try:
            return task.result()
        except asyncio.CancelledError:
            raise
        except Exception as exc:                         # noqa: BLE001 —— 单句异常不拖垮整段
            log.warning("[speak] hybrid 第 %d 句预合成异常（跳过）：%s", index + 1, exc)
            return None

    # -- hybrid：预取 N 段 → 开播 → 后续边播边续（D-006k / D-006o） --------
    async def _speak_hybrid(
        self,
        reqs: list[SpeakRequest],
        tasks: list[asyncio.Task],
        generation: int,
    ) -> int:
        """**预取** ``hybrid_prefetch_segments`` 段（或超时 ``hybrid_prefetch_timeout_ms``）后开播，
        后续段合成完即 append 到同一条连续播放流（采样级无缝、at/seq 跨段连续）。

        预取目的（D-006o，修用户「个别句子出现空隙」）：首段就播时，第 2 段若没赶上第 1 段播完，
        播放器只能写静音等 → 听到句间空隙。先等 2 段就绪再开播：2 句回复零空隙；3+ 句时第 3 段在
        第 1/2 段播放期间合成（播放 3–5 s/段 > GSV 合成 ≈3 s/段）→ 基本无空隙。超时仍开播（不卡死），
        之后没赶上的段是后端物理下限，日志如实记录。
        """
        first_req = reqs[0]
        batch_started = self._speak_started
        self._last_at = -1.0
        stream: Any = None
        appended = 0
        gaps_logged = 0
        first_text = ""
        finished = False
        prefetch = self._hybrid_prefetch_segments if len(reqs) > 1 else 1
        timeout_s = float(self._hybrid_prefetch_timeout_ms) / 1000.0

        def on_start() -> None:
            self.stats["speak_starts"] += 1
            self.stats["last_first_audio_ms"] = (time.perf_counter() - batch_started) * 1000.0
            log.info("[speak] hybrid 首音 %.0f ms（预取 %d 段后开播；utterance=%s）",
                     self.stats["last_first_audio_ms"], prefetch, first_req.utterance_id)
            self._emit(SpeakStart(utterance_id=first_req.utterance_id, text=first_text))

        def on_frame(seq: int, level: float, form: float, at: float) -> None:
            # 防御：时间戳必须跨段单调递增（D-001：不许发倒退帧；S2 会丢落后 >120 ms 的帧）
            if at <= self._last_at:
                log.error("[speak] 口型 at 倒退（%.4f <= %.4f），丢弃该帧", at, self._last_at)
                return
            self._last_at = at
            self.stats["lip_frames"] += 1
            self._emit(LipFrame(level=level, form=form, at=at, seq=seq))

        def start_stream_with(
            ready_items: list[tuple[SpeakRequest, str, bytes]],
            prefetch_wait_ms: float,
            timed_out: bool,
            exhausted: bool,
        ) -> None:
            nonlocal stream, appended, first_text
            first_text = ready_items[0][1]
            for req_item, jp_item, wav_item in ready_items:
                self._emit_wav(wav_item, jp_item, req_item)
            stream = self._player.start_stream(
                ready_items[0][2], ready_items[0][1],
                language=_lip_language(ready_items[0][1]),
                on_frame=on_frame,
                on_start=on_start,
            )
            appended = 1
            for _req, japanese, wav in ready_items[1:]:
                stream.append(wav, japanese, language=_lip_language(japanese))
                appended += 1
            first_segment_ms = (time.perf_counter() - batch_started) * 1000.0
            self.stats["batch_first_segment_ms"] = first_segment_ms
            self.stats["batch_prefetch_ms"] = prefetch_wait_ms
            if timed_out:
                log.info(
                    "[speak] hybrid 预取超时（等待 %.0f ms，只就绪 %d/%d 段）→ 先开播，后续段边播边续",
                    prefetch_wait_ms, len(ready_items), prefetch,
                )
            elif exhausted and len(ready_items) < prefetch:
                log.info("[speak] hybrid 可播段不足（%d/%d 段）→ 直接开播（等 %.0f ms）",
                         len(ready_items), prefetch, prefetch_wait_ms)
            else:
                log.info(
                    "[speak] hybrid 预取 %d 段就绪（首段 %.0f ms + 预取等待 %.0f ms = %.0f ms，"
                    "阈值 %d 段/%.0f ms）→ 开播",
                    len(ready_items), first_segment_ms - prefetch_wait_ms, prefetch_wait_ms,
                    first_segment_ms, prefetch, self._hybrid_prefetch_timeout_ms,
                )

        try:
            # ---- 阶段 1：预取（按句序收 task，直到段数达标或超时；全失败/打断则不出声）----
            ready: list[tuple[SpeakRequest, str, bytes]] = []
            next_index = 0
            first_ready_at = 0.0
            timed_out = False
            while next_index < len(tasks) and len(ready) < prefetch:
                task = tasks[next_index]
                wait_timeout = None
                if ready:                              # 首段就绪后才开始计预取超时
                    remaining = (first_ready_at + timeout_s) - time.perf_counter()
                    if remaining <= 0.0:
                        timed_out = True
                        break
                    wait_timeout = remaining
                done, _pending = await asyncio.wait({task}, timeout=wait_timeout)
                if not done:
                    timed_out = True
                    break
                item = self._prepare_result(task, next_index)
                next_index += 1
                if self._generation != generation:
                    break
                if item is None:
                    continue
                ready.append(item)
                if not first_ready_at:
                    first_ready_at = time.perf_counter()
            if self._generation != generation:
                log.info("[speak] hybrid 预取阶段被打断 → 不播放（不补发事件）")
                return 0
            if not ready:
                log.info("[speak] hybrid：%d 句全部跳过/失败 → 只出文字（不抛）", len(reqs))
                return 0
            exhausted = next_index >= len(tasks)
            prefetch_wait_ms = (
                (time.perf_counter() - first_ready_at) * 1000.0 if first_ready_at else 0.0
            )
            start_stream_with(ready, prefetch_wait_ms, timed_out, exhausted)

            # ---- 阶段 2：剩余段合成完就追加（边播边续，采样级无缝）----
            for index in range(next_index, len(tasks)):
                try:
                    item = await tasks[index]
                except asyncio.CancelledError:
                    raise
                except Exception as exc:                     # noqa: BLE001 —— 单句异常不拖垮整段
                    log.warning("[speak] hybrid 第 %d 句预合成异常（跳过）：%s", index + 1, exc)
                    item = None
                if self._generation != generation:
                    break
                if item is None:
                    continue
                gaps_logged = self._log_hybrid_gaps(stream, gaps_logged)
                req_item, japanese, wav = item
                self._emit_wav(wav, japanese, req_item)
                stream.append(wav, japanese, language=_lip_language(japanese))
                appended += 1
                log.info("[speak] hybrid 追加第 %d 段（已播 %.2fs，累计 %d 段）",
                         appended, stream.played_seconds, appended)
                if self._generation != generation:
                    break
            gaps_logged = self._log_hybrid_gaps(stream, gaps_logged)
            stream.finish()
            try:
                result = await asyncio.to_thread(stream.wait)
            except player_mod.PlayerError as exc:
                self._skip("play", f"播放失败：{exc}")
                return 0
            finished = True
            gaps_logged = self._log_hybrid_gaps(stream, gaps_logged)
            interrupted = bool(result.interrupted or self._generation != generation)
            if result.muted:
                log.info("[speak] null sink（静音开关 hit；口型照发、未写设备）：%s", result.device)
            elif result.silent:
                if "virtual" in result.device or "forced" in result.device:
                    log.info("[speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：%s",
                             result.device)
                else:
                    log.warning("[speak] 播放降级为静音（%s）：设备被占/不可用，不崩",
                                result.device)
            self.stats["batch_segments"] += appended
            self.stats["speak_ends"] += 1
            self._emit(SpeakEnd(
                utterance_id=first_req.utterance_id,
                interrupted=interrupted,
                played_s=float(result.played_s),
            ))
            gaps = stream.gaps_ms
            log.info(
                "[speak] hybrid 播完 segments=%d interrupted=%s played=%.2fs frames=%d "
                "长尾等待=%d 次/%.0f ms silent=%s muted=%s",
                appended, interrupted, result.played_s, result.frames_emitted,
                len(gaps), sum(gaps), result.silent, result.muted,
            )
            return appended
        finally:
            if stream is not None and not finished:
                try:
                    stream.abort()
                except Exception:                            # noqa: BLE001 —— 收尾路径不抛
                    log.exception("[speak] hybrid 收尾 abort 异常（忽略）")

    def _log_hybrid_gaps(self, stream: Any, logged: int) -> int:
        """把播放器记录的新「合成长尾空档」按任务要求打成 ``[speak] hybrid 等待下一段``。"""
        try:
            gaps = list(stream.gaps_ms)
        except Exception:                                    # noqa: BLE001
            return logged
        for gap_ms in gaps[logged:]:
            log.info("[speak] hybrid 等待下一段 %.0f ms（合成长尾）", gap_ms)
        return len(gaps)

    async def _play_sequence(
        self, segments: list[tuple[SpeakRequest, str, bytes]], generation: int,
    ) -> int:
        """全部就绪后按序连续播放（一次 ``player.play_sequence``；Start/End 各一条）。"""
        first_req = segments[0][0]
        for req_item, japanese, wav in segments:
            self._emit_wav(wav, japanese, req_item)
        items = [
            player_mod.SequenceItem(wav=wav, text=japanese, language=_lip_language(japanese))
            for _, japanese, wav in segments
        ]
        self._last_at = -1.0
        batch_started = self._speak_started

        def on_start() -> None:
            self.stats["speak_starts"] += 1
            self.stats["last_first_audio_ms"] = (time.perf_counter() - batch_started) * 1000.0
            log.info("[speak] batch 首音 %.0f ms（%d 段预合成后一次连播，utterance=%s）",
                     self.stats["last_first_audio_ms"], len(items), first_req.utterance_id)
            self._emit(SpeakStart(
                utterance_id=first_req.utterance_id,
                text="".join(item.text for item in items),
            ))

        def on_frame(seq: int, level: float, form: float, at: float) -> None:
            # 防御：时间戳必须跨句单调递增（D-001：不许发倒退帧；S2 会丢落后 >120 ms 的帧）
            if at <= self._last_at:
                log.error("[speak] 口型 at 倒退（%.4f <= %.4f），丢弃该帧", at, self._last_at)
                return
            self._last_at = at
            self.stats["lip_frames"] += 1
            self._emit(LipFrame(level=level, form=form, at=at, seq=seq))

        try:
            result = await asyncio.to_thread(
                self._player.play_sequence, items,
                on_frame=on_frame,
                on_start=on_start,
            )
        except player_mod.PlayerError as exc:
            self._skip("play", f"播放失败：{exc}")
            return 0
        interrupted = bool(result.interrupted or self._generation != generation)
        if result.muted:
            log.info("[speak] null sink（静音开关 hit；口型照发、未写设备）：%s", result.device)
        elif result.silent:
            if "virtual" in result.device or "forced" in result.device:
                log.info("[speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：%s",
                         result.device)
            else:
                log.warning("[speak] 播放降级为静音（%s）：设备被占/不可用，不崩", result.device)
        self.stats["speak_ends"] += 1
        self._emit(SpeakEnd(
            utterance_id=first_req.utterance_id,
            interrupted=interrupted,
            played_s=float(result.played_s),
        ))
        log.info("[speak] batch 播完 segments=%d interrupted=%s played=%.2fs frames=%d "
                 "silent=%s muted=%s",
                 len(items), interrupted, result.played_s, result.frames_emitted,
                 result.silent, result.muted)
        return len(items)

    async def _synth(self, japanese: str, req: SpeakRequest, generation: int) -> bytes | None:
        """在 to_thread 里合成；**每 20 ms 检查一次 generation**，打断即提前返回。"""
        self.stats["synth_attempts"] += 1
        started = time.perf_counter()
        synth_kwargs: dict[str, Any] = {"speed": req.speed}
        caption = str(getattr(req, "style_caption", "") or "").strip()
        if caption:
            synth_kwargs["style_caption"] = caption
        future = asyncio.ensure_future(
            asyncio.to_thread(self._client.tts, japanese, **synth_kwargs)
        )
        self._pending_synth.add(future)
        future.add_done_callback(self._pending_synth.discard)
        try:
            while True:
                done, _ = await asyncio.wait({future}, timeout=_POLL_S)
                if done:
                    break
                if self._generation != generation:
                    self._client.close_active()
                    future.add_done_callback(_consume_future)
                    raise gsv_mod.GsvAborted("speak 在合成阶段被打断（不再等 HTTP 线程）")
            wav = future.result()
            self.stats["synth_ok"] += 1
            self.stats["last_synth_ms"] = (time.perf_counter() - started) * 1000.0
            return wav
        except asyncio.CancelledError:                       # noqa: TRY302 —— 向上传播
            raise
        except gsv_mod.GsvAborted:
            raise
        except gsv_mod.GsvError:
            raise
        except Exception as exc:                             # noqa: BLE001
            raise gsv_mod.GsvError(f"合成线程异常：{exc}") from exc

    async def _play(self, wav: bytes, text: str, req: SpeakRequest, generation: int) -> None:
        """交给 player 播放并发口型；返回后发 SpeakEnd。"""
        self._last_at = -1.0
        speak_started = self._speak_started

        def on_start() -> None:
            self.stats["speak_starts"] += 1
            self.stats["last_first_audio_ms"] = (time.perf_counter() - speak_started) * 1000.0
            log.info("[speak] 首音 %.0f ms（utterance=%s）",
                     self.stats["last_first_audio_ms"], req.utterance_id)
            self._emit(SpeakStart(utterance_id=req.utterance_id, text=text))

        def on_frame(seq: int, level: float, form: float, at: float) -> None:
            # 防御：时间戳必须同句单调递增（D-001：不许发倒退帧；S2 会丢落后 >120 ms 的帧）
            if at <= self._last_at:
                log.error("[speak] 口型 at 倒退（%.4f <= %.4f），丢弃该帧", at, self._last_at)
                return
            self._last_at = at
            self.stats["lip_frames"] += 1
            self._emit(LipFrame(level=level, form=form, at=at, seq=seq))

        try:
            self._emit_wav(wav, text, req)
            result = await asyncio.to_thread(
                self._player.play, wav, text,
                language=_lip_language(text),
                on_frame=on_frame,
                on_start=on_start,
            )
        except player_mod.PlayerError as exc:
            self._skip("play", f"播放失败：{exc}")
            return
        interrupted = bool(result.interrupted or self._generation != generation)
        if result.muted:
            log.info("[speak] null sink（静音开关 hit；口型照发、未写设备）：%s", result.device)
        elif result.silent:
            if "virtual" in result.device or "forced" in result.device:
                log.info("[speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：%s",
                         result.device)
            else:
                log.warning("[speak] 播放降级为静音（%s）：设备被占/不可用，不崩", result.device)
        self.stats["speak_ends"] += 1
        self._emit(SpeakEnd(
            utterance_id=req.utterance_id,
            interrupted=interrupted,
            played_s=float(result.played_s),
        ))
        log.info("[speak] 播完 utterance=%s interrupted=%s played=%.2fs frames=%d silent=%s muted=%s",
                 req.utterance_id, interrupted, result.played_s, result.frames_emitted,
                 result.silent, result.muted)

    # -- TtsBackend：打断 ---------------------------------------------------
    async def abort(self, utterance_id: str = "", reason: str = "") -> None:
        """打断：停播 + 清队列 + close 未完成的 HTTP 响应。**幂等、不抛**。"""
        self._generation += 1
        self.stats["aborts"] += 1
        closed = False
        try:
            closed = self._client.close_active()
        except Exception:                                    # noqa: BLE001 —— 打断路径绝不抛
            log.exception("[speak] close_active 异常（忽略）")
        try:
            self._player.abort()
        except Exception:                                    # noqa: BLE001
            log.exception("[speak] player.abort 异常（忽略）")
        log.info("[speak] abort utterance=%r reason=%r → generation=%d http_closed=%s",
                 utterance_id, reason, self._generation, closed)

    # -- TtsBackend：自证 ---------------------------------------------------
    async def selfcheck(self) -> list[str]:
        """自证：返回问题列表（空 = 正常）。"""
        problems: list[str] = []
        if not self._prepared:
            problems.extend(self._prepare_issues or ["还没调 prepare()（权重/预热未做）"])
        try:
            probe = await asyncio.to_thread(self._client.probe, deep=False, force=True)
            if not probe.ok:
                problems.append(probe.message)
        except Exception as exc:                             # noqa: BLE001
            problems.append(f"探针异常：{exc}")
        if not self._translator.available:
            problems.append(
                getattr(self._translator, "status_text", lambda: "翻译不可用")()
            )
        return problems

    # -- 内部 ---------------------------------------------------------------
    def _lock(self) -> asyncio.Lock:
        if self._speak_lock is None:
            self._speak_lock = asyncio.Lock()
        return self._speak_lock

    def _skip(self, stage: str, reason: str) -> None:
        self.stats["skips"] += 1
        self.stats["last_skip_reason"] = f"{stage}: {reason}"
        log.info(
            "[speak] SKIP stage=%s reason=%s → 不翻译、不合成（translator_calls=%d gsv_tts_calls=%d）",
            stage, reason, self.stats["translate_calls"], self.stats["synth_attempts"],
        )

    def _shutdown(self) -> None:
        """内部收尾（协议没有 stop()，自证脚本/进程退出时清设备用；幂等）。"""
        if self._closed:
            return
        self._closed = True
        try:
            self._player.close()
        except Exception:                                    # noqa: BLE001
            log.debug("[speak] player.close 异常（忽略）", exc_info=True)
        try:
            self._client.close()
        except Exception:                                    # noqa: BLE001
            log.debug("[speak] client.close 异常（忽略）", exc_info=True)


def _consume_future(future: asyncio.Future[Any]) -> None:
    """消费被打断后仍会完成的合成 Future（避免 "exception was never retrieved"）。"""
    try:
        exc = future.exception()
    except asyncio.CancelledError:
        log.info("[speak] 被打断的后台合成已取消")
        return
    except Exception:                                        # noqa: BLE001
        return
    if exc is not None:
        log.info("[speak] 被打断的后台合成结束：%s", exc)


def _cfg_get(cfg: Any, dotted: str, default: Any = None) -> Any:
    if cfg is None:
        return default
    if isinstance(cfg, Mapping):
        if dotted in cfg:
            return cfg[dotted]
        if "." in dotted:
            cur: Any = cfg
            for part in dotted.split("."):
                if not isinstance(cur, Mapping) or part not in cur:
                    return default
                cur = cur[part]
            return cur
        return default
    try:
        return cfg.get(dotted, default)
    except Exception:                                        # noqa: BLE001
        return default


def _lip_language(text: str) -> str:
    """口型 viseme 单元速率用语言：TTS 文本是日语（有假名）→ ``japanese``（8 单元/秒）。

    BandoriPet 原实现用 ``language`` 参数决定 ``_estimate_units_per_second``：
    english=10 / japanese=8 / 其它=7。我们喂给 TTS 的已经是日语，所以按假名判断。
    """
    return "japanese" if has_kana(str(text or "")) else ""


def _resolve_mute(cfg: Any) -> bool:
    """静音开关：配置 ``voice.mute`` 或环境 ``BANDORIPET_NO_AUDIO=1``（命中任一 → null sink）。

    键名由首脑加进 ``shared/config.py``（``voice.mute``，缺省 false）；这里用 ``cfg.get`` 读，
    无论 DEFAULTS 里有没有这个键都能工作。
    """
    if player_mod.no_audio_requested():
        return True
    return bool(_cfg_get(cfg, "voice.mute", False))


def _default_config() -> Any:
    """没传配置时读 ``shared/config.py``（缺文件=默认值；不写盘）。"""
    try:
        from shared.config import ConfigManager
        return ConfigManager()
    except Exception:                                        # noqa: BLE001
        return None


#: 各 TTS 后端的规范名（别名 → 规范名）。默认后端与 ``shared/config.py`` 的 ``tts.backend`` 一致。
_TTS_BACKEND_ALIASES = {
    "gsv": "gsv",
    "irodori": "irodori", "irodori-tts": "irodori", "irodori-tts-v4": "irodori",
    "irodori-v5": "irodori-v5", "irodori5": "irodori-v5", "irodori-tts-v5": "irodori-v5",
}
TTS_BACKEND_DEFAULT_ENDPOINTS = {
    "gsv": "http://127.0.0.1:9880",
    "irodori": "http://127.0.0.1:9881",
    "irodori-v5": "http://127.0.0.1:8088",
}


def canonical_tts_backend(value: Any) -> str:
    """把 ``tts.backend`` 的别名规整成 ``gsv`` / ``irodori`` / ``irodori-v5``（未知值落回默认）。"""
    raw = str(value or "").strip().lower()
    return _TTS_BACKEND_ALIASES.get(raw, "irodori-v5")


def resolve_tts_endpoint(backend: str, endpoint: Any) -> str:
    """按后端纠偏 endpoint（只用于本次构造，不写 config）。

    * 空 → 该后端默认地址；
    * 仍是**别的后端**的默认地址（例如 irodori-v5 却配了 9880）→ 换成该后端默认地址并记 WARNING；
    * 其它自定义地址原样保留。
    """
    name = canonical_tts_backend(backend)
    want = TTS_BACKEND_DEFAULT_ENDPOINTS[name]
    text = str(endpoint or "").strip().rstrip("/")
    if not text:
        return want
    known = set(TTS_BACKEND_DEFAULT_ENDPOINTS.values())
    if text in known and text != want:
        log.warning("[voice] TTS 后端 %s 与 endpoint %s 不匹配 → 本次改用该后端默认地址 %s（未改 config 文件）",
                    name, text, want)
        return want
    return text


def create_tts_backend(cfg: Any = None, **kwargs: Any) -> GsvSpeakBackend:
    """S6 接线用的构造入口：``tts = create_tts_backend(cfg)``；``await tts.prepare()``。

    ``tts.backend`` 选择实现：``"gsv"``（GPT-SoVITS）/ ``"irodori"``（Irodori-TTS v4）/
    ``"irodori-v5"``（Irodori-TTS v5，默认）。签名就是冻结的 ``TtsBackend``；
    额外 kwargs 只给自证/单测注入假实现用。
    """
    backend = canonical_tts_backend(_cfg_get(cfg, "tts.backend", "irodori-v5") or "irodori-v5")
    endpoint = kwargs.get("endpoint")
    if not endpoint:
        endpoint = _cfg_get(cfg, "tts.endpoint", "") or ""
    kwargs["endpoint"] = resolve_tts_endpoint(backend, endpoint)
    if backend == "irodori-v5":
        from .irodori import IrodoriV5SpeakBackend

        return IrodoriV5SpeakBackend(cfg, **kwargs)  # type: ignore[return-value]
    if backend == "irodori":
        from .irodori import IrodoriSpeakBackend

        return IrodoriSpeakBackend(cfg, **kwargs)  # type: ignore[return-value]
    return GsvSpeakBackend(cfg, **kwargs)
