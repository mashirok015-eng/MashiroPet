"""S5 感知包（M4 · D-049）：**只读进程/窗口/空闲**，零 token。

数据流（每层都可单独测）::

    probe.py      每 2s   GetForegroundWindow → pid → exe 名 / title(可选) / idle 秒   （零 token）
    classifier.py ——      exe/标题/idle → 9 类状态 + confidence（规则在 resources/senses/app_map.json）
    aggregator.py 每 20min 聚合成 bucket（时长分布/主导/切换/idle 比例/深夜）→ state_block ≤400 字
    __init__.py   SensesService：把三者接成一个 ``sample()``（宿主 ``_senses_loop`` 只调它）

**普通对话回合不注入感知**：state_block 只在「主动规则命中、真的要调 1 次模型」时拼一次。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from .aggregator import Aggregator, SenseBucket, estimate_tokens
from .classifier import (
    ACTIVE_STATES,
    STATE_LABELS,
    STATES,
    AppClassifier,
    SenseSample,
    state_label,
)
from .probe import RawWindow, Win32, WindowsProbe

log = logging.getLogger("senses")


# --------------------------------------------------------------------------- #
# 情景感知（S5；用户 2026-11-24 要求）
#   只在「主动规则命中、真的要调 1 次 LLM」时，把 **当前时段 + 正在运行的主要进程类别**
#   拼进那次 prompt，让台词更贴合情景（如「晚上还在玩游戏」→ 劝睡而不是问早安）。
#   **不进普通对话、不写 DB/记忆库、不改变 state_block 的持久统计**；隐私=只给类别标签，
#   不给 exe 名/窗口标题。
# --------------------------------------------------------------------------- #
def scene_period(hour: int) -> str:
    """小时 → 时段标签（用户口径：早上 / 中午 / 下午 / 晚上 / 半夜）。"""
    h = int(hour) % 24
    if 5 <= h < 11:
        return "早上"
    if 11 <= h < 13:
        return "中午"
    if 13 <= h < 18:
        return "下午"
    if 18 <= h < 23:
        return "晚上"
    return "半夜"


#: 状态类别 → 情景里给模型看的「正在做什么」（只给类别，不暴露进程名）
SCENE_STATE_TEXT: Dict[str, str] = {
    "gaming": "正在玩游戏",
    "coding": "正在写代码",
    "work": "正在办公",
    "media": "正在看视频/听音频",
    "browsing": "正在浏览网页",
    "chatting": "正在聊天",
    "idle": "暂时空闲",
    "away": "暂时离开",
}


__all__ = [
    "ACTIVE_STATES", "STATES", "STATE_LABELS", "state_label",
    "scene_period", "SCENE_STATE_TEXT",
    "Aggregator", "AppClassifier", "SenseBucket", "SenseSample", "SensesService",
    "RawWindow", "Win32", "WindowsProbe", "SampleOutcome", "estimate_tokens",
]


@dataclass(frozen=True, slots=True)
class SampleOutcome:
    """一次 ``SensesService.sample()`` 的产物。"""

    sample: SenseSample
    bucket: Optional[SenseBucket] = None       # 刚好完成一个 20min 桶时非 None
    probe_ms: float = 0.0
    probe_ok: bool = True
    probe_error: str = ""


class SensesService:
    """probe → classifier → aggregator 的装配体（宿主后台循环只认 ``sample()``）。"""

    def __init__(
        self,
        *,
        probe: Optional[WindowsProbe] = None,
        classifier: Optional[AppClassifier] = None,
        aggregator: Optional[Aggregator] = None,
        clock: Callable[[], float] = time.time,
        log_every_samples: int = 30,
    ) -> None:
        self.probe = probe or WindowsProbe()
        self.classifier = classifier or AppClassifier()
        self.aggregator = aggregator or Aggregator()
        self._clock = clock
        self.log_every_samples = max(1, int(log_every_samples))
        self.sample_count = 0
        self.error_count = 0
        #: 最近一次采样（本地只读；exe/title 只用于「台词隐私黑名单」，绝不进 state_block/LLM）
        self.last_sample: Optional[SenseSample] = None
        self.last_raw: Optional[RawWindow] = None

    @classmethod
    def from_config(cls, cfg: Any, **kwargs: Any) -> "SensesService":
        from pathlib import Path

        app_map = "resources/senses/app_map.json"
        if cfg is not None:
            app_map = str(cfg.get("senses.app_map", app_map) or app_map)
        probe = WindowsProbe(
            collect_title=bool(cfg.get("senses.collect_title", True)) if cfg is not None else True,
            budget_ms=float(cfg.get("senses.probe_budget_ms", 5) or 5) if cfg is not None else 5.0,
        )
        classifier = AppClassifier(
            Path(app_map),
            collect_title=bool(cfg.get("senses.collect_title", True)) if cfg is not None else True,
        )
        aggregator = Aggregator.from_config(cfg)
        return cls(probe=probe, classifier=classifier, aggregator=aggregator, **kwargs)

    # -- 一次采样（宿主每 senses.interval_s 调一次；<5ms 预算）---------------
    def sample(self) -> SampleOutcome:
        """采一次样并入桶；**任何异常都降级成 unknown 采样**，不向上抛。"""
        raw = RawWindow(ok=False, error="probe not called")
        try:
            raw = self.probe.probe()
        except Exception as exc:                                 # noqa: BLE001 —— 兜底：probe 自身不该抛
            self.error_count += 1
            log.warning("[senses] probe 异常（降级为 unknown 采样）：%s", exc)
        stamp = float(self._clock())
        try:
            sample = self.classifier.classify(
                exe=raw.exe, title=raw.title if raw.ok else "",
                idle_s=raw.idle_s, ts=stamp,
            )
        except Exception as exc:                                 # noqa: BLE001
            self.error_count += 1
            log.warning("[senses] classify 异常（降级为 unknown）：%s", exc)
            sample = SenseSample(ts=stamp, exe=raw.exe, process=raw.exe,
                                 idle_s=raw.idle_s, state="unknown", confidence=0.0,
                                 matched="classify_error")
        self.sample_count += 1
        self.last_sample = sample
        self.last_raw = raw
        bucket = None
        try:
            bucket = self.aggregator.add(sample, ts=stamp)
        except Exception as exc:                                 # noqa: BLE001
            self.error_count += 1
            log.warning("[senses] aggregator.add 异常（忽略本次）：%s", exc)
        if bucket is not None:
            block = self.state_block()
            log.info("[senses] bucket 完成 → state_block=%d 字（est_tokens=%d）",
                     len(block), estimate_tokens(block))
        return SampleOutcome(
            sample=sample, bucket=bucket, probe_ms=raw.probe_ms,
            probe_ok=raw.ok, probe_error=raw.error,
        )

    # -- 只读视图 -----------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        """聚合快照 + 最近采样标识（exe/title 只给本地隐私黑名单用，不进台词/LLM）。"""
        data = dict(self.aggregator.snapshot())
        sample = self.last_sample
        if sample is not None:
            data.setdefault("exe", sample.exe)
            data.setdefault("process", sample.process or sample.exe)
            data.setdefault("title", sample.title)
            data.setdefault("title_hash", sample.title_hash)
        return data

    def state_block(self, *, extra: str = "", snap: Optional[Dict[str, Any]] = None) -> str:
        return self.aggregator.state_block(extra=extra, snap=snap)

    def scene_block(self, *, now: Optional[float] = None, max_chars: int = 240) -> str:
        """主动生成专用的「此刻情境」片段（**ephemeral**）。

        用户 2026-11-24 要求：调主动 LLM 时带上「当前时间（早上/中午/下午/晚上/半夜）+
        正在运行的主要进程（游戏/写代码/办公…）」，让她的台词符合情景。
        * **只在主动生成那一次 prompt 里用**：不写 DB/记忆库、不进普通对话、不参与 state_block 统计；
        * 只给状态类别标签（SCENE_STATE_TEXT），**不含 exe/窗口标题**（隐私）。
        """
        stamp = time.time() if now is None else float(now)
        snap: Dict[str, Any] = {}
        try:
            snap = dict(self.aggregator.snapshot(now=stamp) or {})
        except Exception:                                      # noqa: BLE001 —— 感知失败不影响主动兜底
            snap = {}
        state = str(snap.get("state") or "unknown")
        label = state_label(state) or "未知"
        active_min = int(round(float(snap.get("active_min") or 0.0)))
        idle_s = float(snap.get("idle_s") or 0.0)
        recent = str(snap.get("recent_summary") or "")
        clock_text = time.strftime("%H:%M", time.localtime(stamp))
        period = scene_period(time.localtime(stamp).tm_hour)
        doing = SCENE_STATE_TEXT.get(state, label)
        lines = ["时段：%s（%s）" % (period, clock_text)]
        if state in ("idle", "away"):
            lines.append("现在：%s" % doing)
        elif idle_s >= 300:
            lines.append("现在：%s（已空闲 %d 分钟）" % (doing, int(idle_s // 60)))
        else:
            suffix = "（连续活跃 %d 分钟）" % active_min if active_min > 0 else ""
            lines.append("现在：%s%s" % (doing, suffix))
        if recent:
            lines.append("近况：最近 20 分钟 %s" % recent)
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[: max(0, int(max_chars) - 1)] + "…"
        log.info("[senses] scene_block chars=%d（仅主动生成 prompt；ephemeral，不进 DB/记忆）", len(text))
        return text

    def reset_exchange(self) -> None:
        bucket = self.aggregator.force_flush()
        if bucket is not None:
            log.info("[senses] 退出前定稿未满桶（%.0fs，%d 个采样）", bucket.dur, bucket.samples)

    def stats(self) -> Dict[str, Any]:
        return {
            "samples": self.sample_count,
            "buckets": self.aggregator.bucket_count,
            "errors": self.error_count,
            "last_state": self.aggregator.snapshot().get("state", "unknown"),
        }
