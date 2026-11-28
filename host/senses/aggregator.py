"""聚合：每 ``senses.bucket_minutes``（缺省 20）分钟一个 bucket + ``state_block()``（M4 · D-049）。

为什么是 20 分钟一轮（用户约束原话：「感知就是读进程，做好频率和切断（几十分钟一轮），
免得一直输入 token 过大」）
---------------------------------------------------------------------------
* 2s 采样 → **0 token**，只写内存 + 本地 jsonl；
* 每 20 分钟聚合成**一个 ≤400 字的 state_block**，只在「主动规则命中、真的要调 1 次模型」
  时才拼进上下文（普通对话回合**不注入**）；
* 内存只留最近 ``buckets_keep=12`` 个 bucket（≈4 小时），采样 jsonl 保留 1 天滚动。

bucket 字段（对齐设计 D-049 §4）::

    {"t0": ts, "dur": 1200, "dist": {"gaming": 980, "idle": 220},
     "dominant": "gaming", "switches": 6, "idle_ratio": 0.18,
     "late_night": true, "absent": false, "samples": 600}

``state_block()`` 固定格式（示例，**≤state_block_max_chars 字**，超长截断）：:

    当前：游戏｜连续活跃 47 分钟｜最近 20 分钟：游戏 16m / 浏览 3m / 空闲 1m，切换 6 次
    时段：22:14（深夜）｜空闲 3 秒｜今日主动 2/8 次｜上一次主动 39 分钟前

**只剩状态与时长**：进程名/窗口标题永远不进 state_block（隐私红线）。
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from .classifier import ACTIVE_STATES, STATE_LABELS, SenseSample, state_label

log = logging.getLogger("senses.aggregator")

__all__ = ["SenseBucket", "Aggregator", "LATE_NIGHT_HOURS", "estimate_tokens"]

#: 深夜小时（用于 bucket 的 late_night 标记；23:00–05:59）
LATE_NIGHT_HOURS = frozenset({23, 0, 1, 2, 3, 4, 5})

#: 状态展示顺序（state_block 里时长排序的 tie-break）
_STATE_ORDER = ("gaming", "coding", "work", "media", "browsing", "chatting", "idle", "away", "unknown")

DEFAULT_BUCKET_MINUTES = 20
DEFAULT_BUCKETS_KEEP = 12
DEFAULT_STATE_BLOCK_MAX_CHARS = 400
DEFAULT_LOG_PATH = "_data/senses/samples.jsonl"
DEFAULT_LOG_RETENTION_MIN = 1440
#: 单次采样最多把多少秒算进上一个状态（防休眠/卡顿把桶撑爆）
MAX_SAMPLE_GAP_S = 120.0


def estimate_tokens(text: str) -> int:
    """粗估 token（与 ``host.brain.llm_client.estimate_tokens`` 同源；import 失败时本地兜底）。"""
    if not text:
        return 0
    try:
        from host.brain.llm_client import estimate_tokens as _brain_estimate

        return int(_brain_estimate(text))
    except Exception:                                            # noqa: BLE001
        return max(1, int(round(len(text) * 0.62)))


def _app_root() -> Path:
    from shared.paths import app_root

    return app_root()


def _resolve_path(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else _app_root() / p


def _is_late_night(ts: float) -> bool:
    try:
        return datetime.fromtimestamp(float(ts)).hour in LATE_NIGHT_HOURS
    except (OverflowError, OSError, ValueError):
        return False


def _minutes_text(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds >= 60:
        return "%dm" % int(round(seconds / 60.0))
    return "%ds" % int(round(seconds))


@dataclass
class SenseBucket:
    """一个聚合桶（缺省 20 分钟）。"""

    t0: float
    t1: float
    dur: float
    dist: Dict[str, float]
    dominant: str
    switches: int
    idle_ratio: float
    late_night: bool
    absent: bool
    samples: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "t0": round(float(self.t0), 3),
            "t1": round(float(self.t1), 3),
            "dur": round(float(self.dur), 1),
            "dist": {k: round(float(v), 1) for k, v in self.dist.items()},
            "dominant": self.dominant,
            "switches": int(self.switches),
            "idle_ratio": round(float(self.idle_ratio), 3),
            "late_night": bool(self.late_night),
            "absent": bool(self.absent),
            "samples": int(self.samples),
        }

    def summary_line(self, *, max_states: int = 3) -> str:
        """一行摘要（日志用）：``游戏 16m / 浏览 3m / 空闲 1m``。"""
        items = sorted(self.dist.items(), key=lambda kv: (-kv[1], _STATE_ORDER.index(kv[0])
                                                          if kv[0] in _STATE_ORDER else 99))
        parts = ["%s %s" % (state_label(state), _minutes_text(seconds))
                 for state, seconds in items[:max_states] if seconds > 0]
        return " / ".join(parts) or "（无）"


class _OpenBucket:
    """正在累积的桶（未定稿）。"""

    __slots__ = ("t0", "dist", "switches", "samples", "last_ts", "last_state")

    def __init__(self, t0: float, last_state: str = "") -> None:
        self.t0 = float(t0)
        self.dist: Dict[str, float] = {}
        self.switches = 0
        self.samples = 0
        self.last_ts = float(t0)
        self.last_state = str(last_state or "")


class Aggregator:
    """采样 → 20 分钟桶；内存保留 ``buckets_keep`` 个；可选落 jsonl（滚动 1 天）。"""

    def __init__(
        self,
        *,
        bucket_minutes: int = DEFAULT_BUCKET_MINUTES,
        buckets_keep: int = DEFAULT_BUCKETS_KEEP,
        state_block_max_chars: int = DEFAULT_STATE_BLOCK_MAX_CHARS,
        log_path: Optional[str | Path] = DEFAULT_LOG_PATH,
        log_retention_min: int = DEFAULT_LOG_RETENTION_MIN,
        collect_title: bool = True,
        clock: Any = time.time,
    ) -> None:
        self.bucket_seconds = max(60.0, float(bucket_minutes) * 60.0)
        self.buckets_keep = max(1, int(buckets_keep))
        self.state_block_max_chars = max(80, int(state_block_max_chars))
        self.log_path = _resolve_path(log_path) if log_path else None
        self.log_retention_s = max(60.0, float(log_retention_min) * 60.0)
        self.collect_title = bool(collect_title)
        self._clock = clock

        self.buckets: Deque[SenseBucket] = deque(maxlen=self.buckets_keep)  # 已完成
        self._open: Optional[_OpenBucket] = None
        self._last_state = ""
        self._last_ts = 0.0
        self._last_idle_s = 0.0
        self._state_since: Optional[float] = None
        self._active_since: Optional[float] = None
        self._log_rows = 0
        self._log_error = ""
        self._roll_every = 120                      # 每 120 条采样（≈4 分钟）检查一次滚动
        self.bucket_count = 0
        self.total_samples = 0

    # -- 工厂 ---------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: Any, *, clock: Any = time.time) -> "Aggregator":
        if cfg is None:
            return cls(clock=clock)
        return cls(
            bucket_minutes=int(cfg.get("senses.bucket_minutes", DEFAULT_BUCKET_MINUTES)
                               or DEFAULT_BUCKET_MINUTES),
            buckets_keep=int(cfg.get("senses.buckets_keep", DEFAULT_BUCKETS_KEEP)
                             or DEFAULT_BUCKETS_KEEP),
            state_block_max_chars=int(cfg.get("senses.state_block_max_chars",
                                              DEFAULT_STATE_BLOCK_MAX_CHARS)
                                      or DEFAULT_STATE_BLOCK_MAX_CHARS),
            log_path=str(cfg.get("senses.log_path", DEFAULT_LOG_PATH) or "") or None,
            log_retention_min=int(cfg.get("senses.log_retention_min", DEFAULT_LOG_RETENTION_MIN)
                                  or DEFAULT_LOG_RETENTION_MIN),
            collect_title=bool(cfg.get("senses.collect_title", True)),
            clock=clock,
        )

    # -- 采样入桶 -----------------------------------------------------------
    def add(self, sample: SenseSample, *, ts: Optional[float] = None) -> Optional[SenseBucket]:
        """喂一采样；返回**刚完成**的 bucket（不足一个桶时返回 ``None``）。

        时长归属：把「上一采样到本次」的间隔记在**上一采样**的状态上
        （单段最多 ``MAX_SAMPLE_GAP_S`` 秒，防休眠把桶撑爆）。
        """
        stamp = float(ts if ts is not None else sample.ts)
        state = str(sample.state or "unknown")
        self.total_samples += 1
        self._last_idle_s = float(sample.idle_s or 0.0)
        self._append_jsonl(sample, stamp)

        # 桶内时长：把本次间隔记在上一个状态上
        if self._open is not None:
            prev_state = self._open.last_state or "unknown"
            dt = min(MAX_SAMPLE_GAP_S, max(0.0, stamp - self._open.last_ts))
            if dt > 0:
                self._open.dist[prev_state] = self._open.dist.get(prev_state, 0.0) + dt
            if state != prev_state:
                self._open.switches += 1
            self._open.last_state = state
            self._open.last_ts = stamp
            self._open.samples += 1
            self._open.dist.setdefault(state, 0.0)
        else:
            self._open = _OpenBucket(stamp, last_state=state)
            self._open.dist[state] = 0.0
            self._open.samples = 1

        # 连续活跃 / 同状态持续（给调度器算 min_duration；零 token）
        if state in ("idle", "away"):
            self._active_since = None
        elif self._active_since is None:
            self._active_since = stamp
        if self._state_since is None or state != self._last_state:
            self._state_since = stamp
        self._last_state = state
        self._last_ts = stamp

        if stamp - self._open.t0 >= self.bucket_seconds - 1e-6:
            return self._finalize(stamp)
        return None

    def _finalize(self, t1: float) -> SenseBucket:
        """把当前桶定稿并入 deque + 记日志。"""
        assert self._open is not None
        bucket = _make_bucket(self._open, t1, bucket_seconds=self.bucket_seconds)
        self.buckets.append(bucket)
        self.bucket_count += 1
        self._open = _OpenBucket(t1, last_state=self._last_state)
        if self._last_state:
            self._open.dist[self._last_state] = 0.0
        log.info(
            "[senses] bucket #%d t0=%s dur=%.0fs dominant=%s switches=%d idle_ratio=%.2f "
            "late_night=%s absent=%s dist=[%s]",
            self.bucket_count, _hhmm(bucket.t0), bucket.dur, bucket.dominant,
            bucket.switches, bucket.idle_ratio, bucket.late_night, bucket.absent,
            bucket.summary_line(),
        )
        return bucket

    def force_flush(self, *, now: Optional[float] = None) -> Optional[SenseBucket]:
        """把当前未满的桶强制定稿（退出/测试用）；没有采样时返回 ``None``。"""
        if self._open is None:
            return None
        t1 = float(now if now is not None else self._clock())
        if t1 <= self._open.t0:
            t1 = self._open.t0 + 0.001
        return self._finalize(t1)

    # -- 快照（给调度器 / state_block）--------------------------------------
    def snapshot(self, *, now: Optional[float] = None) -> Dict[str, Any]:
        """给规则调度用的本地快照（零 token）。"""
        stamp = float(now if now is not None else (self._last_ts or self._clock()))
        active_seconds = 0.0
        if self._active_since is not None and self._last_ts:
            active_seconds = max(0.0, self._last_ts - self._active_since)
        state_seconds = 0.0
        if self._state_since is not None and self._last_ts:
            state_seconds = max(0.0, self._last_ts - self._state_since)
        dominant = self._last_state or "unknown"
        current_summary = ""
        if self._open is not None and self._open.samples:
            current = _make_bucket(self._open, stamp, bucket_seconds=self.bucket_seconds)
            dominant = current.dominant
            current_summary = current.summary_line()
        return {
            "state": self._last_state or "unknown",
            "dominant": dominant,
            "active_seconds": active_seconds,
            "active_min": round(active_seconds / 60.0, 1),
            "state_seconds": state_seconds,
            "state_min": round(state_seconds / 60.0, 1),
            "idle_s": round(float(self._last_idle_s), 1),
            "late_night": _is_late_night(self._last_ts or stamp),
            "ts": round(self._last_ts, 3),
            "bucket_count": self.bucket_count,
            "recent_summary": current_summary or (self.buckets[-1].summary_line()
                                                  if self.buckets else ""),
            "recent": [b.to_dict() for b in list(self.buckets)[-3:]],
            "now": _hhmm(stamp),
        }

    # -- state_block（≤400 字，固定格式）------------------------------------
    def state_block(self, *, extra: str = "", snap: Optional[Dict[str, Any]] = None,
                    max_chars: Optional[int] = None) -> str:
        """拼一个紧凑的感知块（**≤ state_block_max_chars 字**，超长截断）。

        只含状态/时长/时段，**不含进程名/窗口标题**；``extra`` 用来追加
        「今日主动 2/8 次｜上一次主动 39 分钟前」这类调度器状态。
        """
        limit = int(max_chars or self.state_block_max_chars)
        data = snap if snap is not None else self.snapshot()
        state = str(data.get("state") or "unknown")
        active_min = int(round(float(data.get("active_min") or 0.0)))
        idle_s = float(data.get("idle_s") or 0.0)
        recent = str(data.get("recent_summary") or "")
        switches = 0
        if self._open is not None:
            switches = int(self._open.switches)
        elif self.buckets:
            switches = int(self.buckets[-1].switches)
        now_text = str(data.get("now") or _hhmm(self._last_ts or self._clock()))
        late = "（深夜）" if data.get("late_night") else ""

        line1 = "当前：%s｜连续活跃 %d 分钟" % (state_label(state), active_min)
        if recent:
            line1 += "｜最近 20 分钟：%s，切换 %d 次" % (recent, switches)
        line2 = "时段：%s%s｜空闲 %s" % (now_text, late, _duration_text(idle_s))
        if extra:
            line2 += "｜" + str(extra)
        text = line1 + "\n" + line2
        truncated = len(text) > limit
        if truncated:
            text = text[: max(0, limit - 1)] + "…"
        log.info("[senses] state_block chars=%d est_tokens=%d (limit=%d, 截断=%s)",
                 len(text), estimate_tokens(text), limit, truncated)
        return text

    # -- 本地 jsonl（append + 1 天滚动；title 只本地、截断）------------------
    def _append_jsonl(self, sample: SenseSample, stamp: float) -> None:
        if self.log_path is None:
            return
        row = sample.to_dict(include_title=self.collect_title)
        row["at"] = _iso(stamp)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._log_rows += 1
            if self._log_rows % self._roll_every == 0:
                self._roll_log()
        except Exception as exc:                                 # noqa: BLE001 —— 落盘失败绝不影响主流程
            if not self._log_error:
                self._log_error = str(exc)
                log.warning("[senses] 采样 jsonl 写入失败（只在首次告警）：%s", exc)

    def _roll_log(self) -> None:
        """滚动：只保留 ``log_retention_s`` 内的行（不阻塞；文件小，直接重写）。"""
        if self.log_path is None or not self.log_path.exists():
            return
        cutoff = self._clock() - self.log_retention_s
        try:
            kept: List[str] = []
            with open(self.log_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if float(row.get("ts") or 0) >= cutoff:
                            kept.append(line)
                    except Exception:                            # noqa: BLE001 —— 坏行丢弃
                        continue
            tmp = self.log_path.with_suffix(self.log_path.suffix + ".tmp")
            tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
            os.replace(tmp, self.log_path)
            log.info("[senses] 采样 jsonl 滚动：保留 %d 行（%.0f 分钟窗口，路径=%s）",
                     len(kept), self.log_retention_s / 60.0, self.log_path)
        except Exception as exc:                                 # noqa: BLE001
            log.warning("[senses] 采样 jsonl 滚动失败（忽略）：%s", exc)


def _make_bucket(open_bucket: _OpenBucket, t1: float,
                 *, bucket_seconds: float) -> SenseBucket:
    dist = {state: float(seconds) for state, seconds in open_bucket.dist.items() if seconds > 0}
    total = sum(dist.values())
    dur = max(1e-6, float(t1) - open_bucket.t0) if t1 > open_bucket.t0 else bucket_seconds
    if total <= 0:
        # 单采样桶（刚开桶就定稿）：至少给记录的状态一点时长，避免全 0
        state = open_bucket.last_state or next(iter(open_bucket.dist), "unknown")
        dist = {state: dur}
        total = dur
    dominant = sorted(dist.items(), key=lambda kv: (-kv[1], _STATE_ORDER.index(kv[0])
                                                     if kv[0] in _STATE_ORDER else 99))[0][0]
    idle_seconds = float(dist.get("idle", 0.0)) + float(dist.get("away", 0.0))
    idle_ratio = idle_seconds / total if total else 0.0
    absent = idle_ratio >= 0.8 or dominant == "away"
    return SenseBucket(
        t0=open_bucket.t0, t1=float(t1), dur=dur, dist=dist, dominant=dominant,
        switches=int(open_bucket.switches), idle_ratio=idle_ratio,
        late_night=_is_late_night(open_bucket.t0), absent=absent,
        samples=int(open_bucket.samples),
    )


def _duration_text(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return "%.0f 秒" % seconds
    return "%d 分钟" % int(round(seconds / 60.0))


def _hhmm(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return "--:--"


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""
