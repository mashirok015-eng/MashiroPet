# -*- coding: utf-8 -*-
"""三道检查（VOICE-POLICY）：**顺序写死，跳过必须发生在翻译之前**。

为什么顺序不能换
----------------
翻译的唯一用途是喂 TTS，一次翻译都是真金白银（≈¥0.004）。所以：

    ① 该不该出声（策略 / 固定短句 / 纯标点）
    ② 服务在不在（GSV 探针，结果 30 s 缓存，见 gsv.py）
    ③ 文本够不够（清洗后 < 4 字 → 不合成）
    ——以上都过了，才允许 翻译 → 合成

任何一道不过 → **不翻译、不合成、不重试**，只记一条 skip 日志（VOICE-POLICY §2/§3）。
:meth:`VoicePolicy.evaluate` 是唯一的判定入口，日志会逐条打出 ``check1/2/3``，
自证脚本靠日志顺序 + 翻译器调用计数证明「跳过发生在翻译前」。

本模块不读文件、不碰网络：② 的探针由调用方注入（``probe: () -> bool``），
缓存由 :mod:`host.voice.gsv` 负责 —— policy 只做「顺序」，不做「怎么探」。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable

__all__ = [
    "DEFAULT_MIN_CHARS",
    "FALLBACK_PHRASES",
    "FIXED_SHORT_PHRASES",
    "SCENES",
    "THREE_CHECKS",
    "PolicyDecision",
    "VoicePolicy",
    "speakable_chars",
]

log = logging.getLogger("voice.policy")

#: 清洗后可读字数下限（ARCHITECTURE §8.4：< 4 字不合成）。
DEFAULT_MIN_CHARS = 4

#: 固定短句：**绝不配音**（VOICE-POLICY §1：拍一下就连回 5 句，每句都白跑翻译）。
#: 比较时先 :func:`speakable_chars` 归一化（去标点/空白/省略号），所以「……嗯。我在。」→「嗯我在」。
FIXED_SHORT_PHRASES: frozenset[str] = frozenset({
    "嗯",
    "嗯嗯",
    "嗯我在",
    "嗯我在的",
    "嗯我在这",
    "嗯我在这里",
    "嗯我在呢",
    "我在",
    "我在的",
    "我在呢",
    "我在哦",
    "嗯好",
    "嗯嗯好",
})

#: 报错兜底句：别把系统故障做成语音发出去（VOICE-POLICY：报错兜底句不配音）。
FALLBACK_PHRASES: frozenset[str] = frozenset({
    "出错了",
    "抱歉出错了",
    "系统错误",
    "网络异常",
    "语音不可用",
    "我这边出了点问题",
})

#: 策略场景（VOICE-POLICY §1 的 ``private_owner`` / ``private`` / ``all``）。
#: v1 是桌面/私聊场景（`ARCHITECTURE §8.4`：几乎都出声），后端对三种场景都放行；
#: 「群里对群友不出声」是 S4 的判定（它决定要不要调 ``speak``），这里只保留开关。
SCENES: frozenset[str] = frozenset({"private_owner", "private", "all"})

#: 三道检查的固定顺序（自证/单测按这个断言）。
THREE_CHECKS: tuple[str, str, str] = ("should_speak", "service_available", "text_enough")

_SPEAKABLE_RE = re.compile(r"[\w\u3040-\u30ff\u4e00-\u9fff\uff66-\uff9f]")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE00-\uFE0F\u200B-\u200D\uFFFD]"
)
_WS_RE = re.compile(r"[\s\u3000]+")


def speakable_chars(text: str) -> str:
    """只留「能读出来的字符」（字母/数字/假名/汉字），去掉标点、省略号、表情、空白。

    例：``"……嗯。我在。"`` → ``"嗯我在"``；``"えっ…！？"`` → ``"えっ"``。
    """
    body = _EMOJI_RE.sub("", str(text or ""))
    return "".join(_SPEAKABLE_RE.findall(body))


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """三道检查的结果。``stage`` = 第一个拦下它的检查（``ok`` 表示全过）。"""

    should_speak: bool
    stage: str
    reason: str
    text: str = ""
    speakable_chars: int = 0
    #: 每道检查的通过情况（诊断用，顺序同 THREE_CHECKS）。
    trace: tuple[tuple[str, bool, str], ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "should_speak": self.should_speak,
            "stage": self.stage,
            "reason": self.reason,
            "speakable_chars": self.speakable_chars,
        }


class VoicePolicy:
    """三道检查的执行者。默认 ``min_chars=4``、场景 ``private_owner``（桌面）。"""

    name = "voice-policy"

    def __init__(
        self,
        *,
        min_chars: int = DEFAULT_MIN_CHARS,
        scene: str = "private_owner",
        fixed_phrases: frozenset[str] | set[str] | None = None,
        fallback_phrases: frozenset[str] | set[str] | None = None,
        extra_skip_phrases: tuple[str, ...] | list[str] = (),
    ) -> None:
        if scene not in SCENES:
            raise ValueError(f"unknown scene: {scene!r}（可选 {sorted(SCENES)}）")
        self.min_chars = max(1, int(min_chars))
        self.scene = scene
        self._fixed = frozenset(fixed_phrases) if fixed_phrases is not None else FIXED_SHORT_PHRASES
        self._fallback = frozenset(fallback_phrases) if fallback_phrases is not None else FALLBACK_PHRASES
        self._extra_skip = frozenset(
            speakable_chars(p) for p in extra_skip_phrases if speakable_chars(p)
        )

    # -- ① 该不该出声 -----------------------------------------------------
    def should_speak(self, text: str) -> tuple[bool, str]:
        """① 该不该出声。返回 ``(是否通过, 不通过原因)``。"""
        body = str(text or "").strip()
        if not body:
            return False, "空文本"
        chars = speakable_chars(body)
        if not chars:
            return False, "只有标点/省略号/表情，没有可读字符"
        normalized = _WS_RE.sub("", chars)
        if normalized in self._fixed:
            return False, "固定短句绝不配音"
        if normalized in self._fallback:
            return False, "报错兜底句不配音"
        if normalized in self._extra_skip:
            return False, "调用方标记为不配音（skip 短语）"
        if self.scene not in SCENES:                       # 防御：构造时已校验
            return False, f"未知场景 {self.scene!r}"
        return True, ""

    # -- ② 服务在不在（判定本身由调用方注入探针） -------------------------
    def service_available(self, probe: Callable[[], bool] | None) -> tuple[bool, str]:
        """② 服务在不在。``probe`` 应已带缓存（gsv.py 30 s），这里只调用一次。"""
        if probe is None:
            return True, ""
        try:
            alive = bool(probe())
        except Exception as exc:                            # noqa: BLE001 —— 探针坏了=服务不可用
            log.warning("[policy] check2 探针异常：%s", exc)
            return False, f"GSV 探针异常：{exc}"
        if not alive:
            return False, "GSV 服务不在（不重试，只出文字）"
        return True, ""

    # -- ③ 文本够不够 -----------------------------------------------------
    def text_enough(self, text: str) -> tuple[bool, str, int]:
        """③ 文本够不够。返回 ``(是否通过, 不通过原因, 可读字数)``。"""
        count = len(speakable_chars(str(text or "")))
        if count < self.min_chars:
            return False, f"清洗后可读 {count} 字 < {self.min_chars} 字", count
        return True, "", count

    # -- 三道合一（顺序写死） ---------------------------------------------
    def evaluate(
        self,
        text: str,
        *,
        probe: Callable[[], bool] | None = None,
    ) -> PolicyDecision:
        """按固定顺序跑三道检查，任一不过立即返回（**绝不先翻译**）。

        :param text: S4 给的朗读文本（已去动作标签）。
        :param probe: ``() -> bool`` 探活；通常传 ``gsv_client.available``（30 s 缓存）。
        """
        body = str(text or "").strip()
        trace: list[tuple[str, bool, str]] = []

        ok, reason = self.should_speak(body)
        trace.append(("should_speak", ok, reason))
        log.info("[policy] check1 该不该出声 text=%r scene=%s -> %s", body, self.scene,
                 "PASS" if ok else f"SKIP（{reason}）")
        if not ok:
            decision = PolicyDecision(False, "check1", reason, body, len(speakable_chars(body)),
                                      tuple(trace))
            self._log_skip(decision)
            return decision

        ok, reason = self.service_available(probe)
        trace.append(("service_available", ok, reason))
        log.info("[policy] check2 服务在不在 -> %s", "PASS" if ok else f"SKIP（{reason}）")
        if not ok:
            decision = PolicyDecision(False, "check2", reason, body, len(speakable_chars(body)),
                                      tuple(trace))
            self._log_skip(decision)
            return decision

        ok, reason, count = self.text_enough(body)
        trace.append(("text_enough", ok, reason))
        log.info("[policy] check3 文本够不够 可读 %d 字（下限 %d）-> %s", count, self.min_chars,
                 "PASS" if ok else f"SKIP（{reason}）")
        if not ok:
            decision = PolicyDecision(False, "check3", reason, body, count, tuple(trace))
            self._log_skip(decision)
            return decision

        log.info("[policy] 三道全过 → 才允许翻译 → 才允许合成")
        return PolicyDecision(True, "ok", "", body, count, tuple(trace))

    @staticmethod
    def _log_skip(decision: PolicyDecision) -> None:
        log.info("[policy] SKIP at %s：%s → 不翻译、不合成（就在翻译之前返回）",
                 decision.stage, decision.reason)
