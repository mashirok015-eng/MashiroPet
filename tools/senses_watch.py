#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S5 情景感知观察工具（M4 · task-8 验收专线）。

只读 `_data/senses/samples.jsonl`（2s 采样落盘）与 `_data/logs/*.log`（宿主日志），
对**指定时间窗**（默认最近 60 分钟）输出验收要看的全部指标：

1. 采样数 / 频率（中位间隔、p95、覆盖率）/ 空窗段；
2. bucket 数（本机 config `senses.bucket_minutes`，默认 20、当前用户 config=60）；
3. 状态分布（coding/work/gaming/media/browsing/chatting/idle/away/unknown，按采样时长归属）；
4. state_block 字数（用产品 `Aggregator` 在本地重放采样得到，≤400 字预算）+ scene_block 字数；
5. aux（主动 cue）触发次数与 chars/est_tokens（解析日志 `[proactive] cue 命中/生成上下文/开口/静默`）；
6. 可疑误判（app_map 未覆盖进程、unknown、标题兜底低置信、浏览器内视频等）；
7. 异常/空窗（采样间隔抖动、宿主未运行、probe 超预算、坏 JSON 行）；
8. 判定（采样频率 / bucket / state_block / aux 1 次·≤1200 字 / unknown 占比），`--strict` 时有 FAIL 则退出码 1。

**只读、零副作用**：不联网、不调 LLM、不碰用户窗口/进程（不调 Win32 采样）、不改任何文件。
采样重放用产品 `host.senses.aggregator.Aggregator`（写盘关闭），与真机 state_block 同源。

用法::

    # 最近 30 分钟（真机挂机观察最常用）
    .venv\\Scripts\\python.exe tools/senses_watch.py --minutes 30

    # 最近 60 分钟 + JSON（给脚本/记录用）
    .venv\\Scripts\\python.exe tools/senses_watch.py --minutes 60 --json

    # 指定历史窗口（复盘，例如 11-24 water 那晚；日志仍在就能看 aux）
    .venv\\Scripts\\python.exe tools/senses_watch.py --minutes 90 --end 2026-11-24T21:42

    # 严格模式（有 FAIL 退出码 1，可进 CI/验收脚本）
    .venv\\Scripts\\python.exe tools/senses_watch.py --minutes 30 --strict

选项：``--samples`` / ``--config`` / ``--log-glob`` / ``--show-titles``（默认不打印窗口标题原文，只打 hash）。
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import math
import re
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

#: 9 类状态（与 host/senses/classifier.py 一致；本地兜底副本，防止产品模块不可用）
STATES = ("gaming", "coding", "work", "media", "browsing", "chatting", "idle", "away", "unknown")
STATE_LABELS: Dict[str, str] = {
    "gaming": "游戏", "coding": "写代码", "work": "办公", "media": "看视频/听歌",
    "browsing": "浏览网页", "chatting": "聊天", "idle": "空闲", "away": "离开", "unknown": "未知",
}
ACTIVE_STATES = frozenset({"gaming", "coding", "work", "media", "browsing", "chatting"})
SCENE_STATE_TEXT = {
    "gaming": "正在玩游戏", "coding": "正在写代码", "work": "正在办公",
    "media": "正在看视频/听音频", "browsing": "正在浏览网页", "chatting": "正在聊天",
    "idle": "暂时空闲", "away": "暂时离开",
}

DEFAULT_SAMPLES = "_data/senses/samples.jsonl"
DEFAULT_CONFIG = "config.json"
DEFAULT_LOG_GLOB = "_data/logs/*.log"
DEFAULT_APP_MAP = "resources/senses/app_map.json"

#: 单个采样间隔最多计入多少秒（与 aggregator.MAX_SAMPLE_GAP_S 一致）
MAX_SAMPLE_GAP_S = 120.0
#: 记为一个「空窗」的最小间隔（秒）；正常 2s 采样，抖动不会超过它
MIN_GAP_S = 15.0

# --------------------------------------------------------------------------- #
# 日志正则（宿主日志格式：``2026-11-28 13:04:00,444 INFO  logger [tag] msg``）
# --------------------------------------------------------------------------- #
RE_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})")
RE_SENSES_START = re.compile(r"\[senses\] 采样循环启动")
RE_HB = re.compile(
    r"\[senses\] #(\d+) state=(\w+) idle=([\d.]+)s probe=([\d.]+)ms")
RE_BUCKET = re.compile(
    r"\[senses\] bucket #(\d+) t0=(\d{2}:\d{2}) dur=([\d.]+)s dominant=(\w+) "
    r"switches=(\d+) idle_ratio=([\d.]+) late_night=(\w+) absent=(\w+)")
RE_BLOCK_DONE = re.compile(
    r"\[senses\] bucket 完成 → state_block=(\d+) 字（est_tokens=(\d+)）")
RE_STATE_BLOCK = re.compile(r"\[senses\] state_block chars=(\d+) est_tokens=(\d+)")
RE_SCENE_BLOCK = re.compile(r"\[senses\] scene_block chars=(\d+)")
RE_PROBE_OVER = re.compile(r"\[senses\] 采样超预算")
RE_CUE = re.compile(r"\[proactive\] cue 命中 rule=(\w+)")
RE_CONTEXT = re.compile(
    r"\[proactive\] 生成上下文 chars=(\d+) est_tokens=(\d+)（预算 (\d+) 字；"
    r"state_block=(\d+) 字(?:，scene=(\d+) 字)?")
RE_SPOKE = re.compile(r"\[proactive\] 开口 rule=(\w+)")
RE_SILENT = re.compile(r"\[proactive\] 静默（原因：([^；]*)")
RE_NO_SPEAK = re.compile(r"\[proactive\] .*(NO_SPEAK|no_speak)")
RE_AUTONOMY = re.compile(r"\[autonomy\] 会话汇总")
RE_GREETING = re.compile(r"\[proactive\] (检测到回座|启动问候已触发|回座问候作废)")
RE_RULE_BLOCK = re.compile(r"(\w+):(?:when_time|duration|state|active_window|rule_|day)")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _resolve(path: Any) -> Path:
    p = Path(str(path))
    return p if p.is_absolute() else APP_ROOT / p


def _hhmm(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "--:--:--"


def _iso(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""


def _minutes_text(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds >= 60:
        return "%dm" % int(round(seconds / 60.0))
    return "%ds" % int(round(seconds))


def _pct(value: float, digits: int = 1) -> str:
    return ("%." + str(digits) + "f%%") % (float(value) * 100.0)


def _len_desc(values: Iterable[float]) -> Dict[str, Any]:
    vals = [float(v) for v in values]
    if not vals:
        return {"count": 0, "mean": 0.0, "max": 0.0, "min": 0.0, "p50": 0.0, "p95": 0.0}
    ordered = sorted(vals)
    p95 = ordered[min(len(ordered) - 1, int(math.ceil(0.95 * len(ordered))) - 1)]
    return {
        "count": len(vals),
        "mean": round(statistics.fmean(vals), 1),
        "max": round(max(vals), 1),
        "min": round(min(vals), 1),
        "p50": round(statistics.median(vals), 1),
        "p95": round(float(p95), 1),
    }


# --------------------------------------------------------------------------- #
# 配置（只读 config.json，拿本机真正生效值）
# --------------------------------------------------------------------------- #
def load_config(path: Any = DEFAULT_CONFIG) -> Dict[str, Any]:
    """读 config.json 的 senses/proactive 生效值（缺文件/坏文件一律用默认，不抛）。"""
    raw: Dict[str, Any] = {}
    target = _resolve(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data
    except Exception:                                            # noqa: BLE001
        raw = {}

    def group(name: str) -> Dict[str, Any]:
        value = raw.get(name)
        return value if isinstance(value, dict) else {}

    senses = group("senses")
    proactive = group("proactive")

    def num(value: Any, default: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    bucket = max(1, int(num(senses.get("bucket_minutes"), 20)))
    interval = max(0.5, num(senses.get("interval_s"), 2.0))
    return {
        "config_path": str(target),
        "config_found": target.exists(),
        "senses": {
            "enabled": bool(senses.get("enabled", True)),
            "interval_s": interval,
            "bucket_minutes": bucket,
            "buckets_keep": int(num(senses.get("buckets_keep"), 12)),
            "state_block_max_chars": int(num(senses.get("state_block_max_chars"), 400)),
            "collect_title": bool(senses.get("collect_title", True)),
            "send_title_to_llm": bool(senses.get("send_title_to_llm", False)),
            "log_path": str(senses.get("log_path") or DEFAULT_SAMPLES),
            "log_retention_min": int(num(senses.get("log_retention_min"), 1440)),
            "app_map": str(senses.get("app_map") or DEFAULT_APP_MAP),
        },
        "proactive": {
            "enabled": bool(proactive.get("enabled", True)),
            "quiet_hours": proactive.get("quiet_hours") or ["00:30", "08:00"],
            "global_cooldown_min": num(proactive.get("global_cooldown_min"), 30.0),
            "per_day_cap": int(num(proactive.get("per_day_cap"), 8)),
            "suppress_after_interaction_min": num(
                proactive.get("suppress_after_interaction_min"), 3.0),
            "max_context_chars": int(num(proactive.get("max_context_chars"), 1200)),
            "scheduler_tick_s": num(proactive.get("scheduler_tick_s"), 15.0),
            "rules_file": str(proactive.get("rules_file")
                              or "resources/proactive/rules.json"),
        },
    }


def load_app_map(path: Any = DEFAULT_APP_MAP) -> Dict[str, Any]:
    """读取 app_map（优先用产品加载器；失败时本地解析）；只取 exe/标题关键词做覆盖统计。"""
    try:
        from host.senses.classifier import load_app_map as _load  # noqa: PLC0415
        data = _load(path)
        if data.get("categories"):
            return data
    except Exception:                                            # noqa: BLE001
        pass
    empty = {"categories": {}, "priority": [], "idle": {"idle_after_s": 300.0,
                                                        "away_after_s": 900.0}}
    try:
        raw = json.loads(_resolve(path).read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return empty
    cats: Dict[str, Dict[str, List[str]]] = {}
    for state, spec in (raw.get("categories") or {}).items():
        if state not in ACTIVE_STATES or not isinstance(spec, dict):
            continue
        cats[state] = {
            "exe": [str(x).strip().lower() for x in (spec.get("exe") or []) if str(x).strip()],
            "title_keywords": [str(x) for x in (spec.get("title_keywords") or []) if str(x)],
        }
    idle = raw.get("idle") if isinstance(raw.get("idle"), dict) else {}
    return {"categories": cats, "priority": raw.get("priority") or [],
            "idle": {"idle_after_s": float(idle.get("idle_after_s", 300) or 300),
                     "away_after_s": float(idle.get("away_after_s", 900) or 900)}}


# --------------------------------------------------------------------------- #
# 采样读取 / 时间窗
# --------------------------------------------------------------------------- #
def load_samples(path: Any = DEFAULT_SAMPLES) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """读 samples.jsonl（坏行逐行跳过、不抛）。返回 (按 ts 排序的采样, 读取统计)。"""
    target = _resolve(path)
    rows: List[Dict[str, Any]] = []
    bad = 0
    total = 0
    if not target.exists():
        return rows, {"path": str(target), "found": False, "total": 0, "bad": 0}
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                total += 1
                try:
                    row = json.loads(text)
                    ts = float(row.get("ts"))
                except Exception:                                # noqa: BLE001 —— 坏行跳过
                    bad += 1
                    continue
                if not math.isfinite(ts) or ts <= 0:
                    bad += 1
                    continue
                rows.append({
                    "ts": ts,
                    "exe": str(row.get("exe") or row.get("process") or "").strip().lower(),
                    "state": str(row.get("state") or "unknown").strip().lower(),
                    "idle_s": float(row.get("idle_s") or 0.0),
                    "confidence": float(row.get("confidence") or 0.0),
                    "matched": str(row.get("matched") or ""),
                    "title_hash": str(row.get("title_hash") or ""),
                    "title": str(row.get("title") or ""),
                })
    except OSError as exc:                                       # noqa: BLE001
        return rows, {"path": str(target), "found": True, "total": total, "bad": bad,
                      "error": str(exc)}
    rows.sort(key=lambda r: r["ts"])
    return rows, {"path": str(target), "found": True, "total": total, "bad": bad,
                  "kept": len(rows)}


def parse_end(value: Optional[str]) -> float:
    """``--end``：now（默认）/ HH:MM（今天）/ YYYY-MM-DDTHH:MM[:SS] / epoch 秒。"""
    if not value or str(value).strip().lower() in ("now", ""):
        return time.time()
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        pass
    try:
        hh, mm = text.split(":")[:2]
        now = datetime.now()
        return now.replace(hour=int(hh), minute=int(mm), second=0,
                           microsecond=0).timestamp()
    except (ValueError, TypeError):
        raise SystemExit("无法解析 --end=%r（支持 now / HH:MM / ISO / epoch）" % value)


# --------------------------------------------------------------------------- #
# 采样统计
# --------------------------------------------------------------------------- #
def analyze_sampling(rows: List[Dict[str, Any]], start: float, end: float,
                     interval_s: float) -> Dict[str, Any]:
    window = max(0.0, end - start)
    in_win = [r for r in rows if start <= r["ts"] <= end]
    intervals: List[float] = []
    gaps: List[Dict[str, Any]] = []
    covered = 0.0
    for prev, cur in zip(in_win, in_win[1:]):
        dt = cur["ts"] - prev["ts"]
        intervals.append(dt)
        if dt > MAX_SAMPLE_GAP_S:
            covered += MAX_SAMPLE_GAP_S
        else:
            covered += dt
        if dt >= MIN_GAP_S:
            gaps.append({
                "from": _hhmm(prev["ts"]), "to": _hhmm(cur["ts"]),
                "seconds": round(dt, 1),
            })
    expected = window / interval_s if interval_s > 0 else 0.0
    return {
        "window_seconds": round(window, 1),
        "samples": len(in_win),
        "expected_samples": int(round(expected)),
        "sample_ratio": round(len(in_win) / expected, 3) if expected else 0.0,
        "coverage_seconds": round(covered, 1),
        "coverage_ratio": round(covered / window, 3) if window else 0.0,
        "interval": _len_desc(intervals),
        "gaps": gaps,
        "max_gap_s": round(max(intervals), 1) if intervals else 0.0,
        "first_sample": _iso(in_win[0]["ts"]) if in_win else "",
        "last_sample": _iso(in_win[-1]["ts"]) if in_win else "",
        "file_total_rows": len(rows),
        "file_first": _iso(rows[0]["ts"]) if rows else "",
        "file_last": _iso(rows[-1]["ts"]) if rows else "",
    }


def attribute_states(rows: List[Dict[str, Any]], start: float, end: float) -> Dict[str, Any]:
    """按「上一采样时长」归属到状态（与 aggregator 同语义，单段 ≤ MAX_SAMPLE_GAP_S）。"""
    in_win = [r for r in rows if start <= r["ts"] <= end]
    seconds: Dict[str, float] = {}
    counts: Dict[str, int] = {}
    for r in in_win:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    for prev, cur in zip(in_win, in_win[1:]):
        dt = min(MAX_SAMPLE_GAP_S, max(0.0, cur["ts"] - prev["ts"]))
        if dt > 0:
            seconds[prev["state"]] = seconds.get(prev["state"], 0.0) + dt
    total = sum(seconds.values())
    dist = []
    for state in STATES:
        if seconds.get(state) or counts.get(state):
            dist.append({
                "state": state,
                "label": STATE_LABELS.get(state, state),
                "seconds": round(seconds.get(state, 0.0), 1),
                "ratio": round(seconds.get(state, 0.0) / total, 3) if total else 0.0,
                "samples": counts.get(state, 0),
                "sample_ratio": round(counts.get(state, 0) / len(in_win), 3) if in_win else 0.0,
            })
    dist.sort(key=lambda x: (-x["seconds"], -x["samples"]))
    active_seconds = sum(s for st, s in seconds.items() if st in ACTIVE_STATES)
    return {
        "total_seconds": round(total, 1),
        "active_ratio": round(active_seconds / total, 3) if total else 0.0,
        "dist": dist,
        "dominant": dist[0]["state"] if dist else "unknown",
    }


def find_senses_start(events: List[Dict[str, Any]], end: float) -> Optional[float]:
    starts = [e["ts"] for e in events if e.get("kind") == "senses_start" and e["ts"] <= end]
    return max(starts) if starts else None


# --------------------------------------------------------------------------- #
# 产品 Aggregator 重放（state_block / bucket 与真机同源）
# --------------------------------------------------------------------------- #
def replay_with_aggregator(rows: List[Dict[str, Any]], *, session_start: float, end: float,
                           bucket_minutes: int, max_chars: int) -> Dict[str, Any]:
    """把窗口内采样喂给产品 Aggregator（写盘关闭），得到 bucket 与 state_block。

    返回 ``available=False`` 时调用方降级为本地估算（不影响其它指标）。
    """
    try:
        import logging as _logging
        from host.senses.aggregator import Aggregator, estimate_tokens  # noqa: PLC0415
        from host.senses.classifier import SenseSample                 # noqa: PLC0415
    except Exception as exc:                                     # noqa: BLE001
        return {"available": False, "error": str(exc), "buckets": [],
                "state_block": "", "state_block_chars": 0, "state_block_est_tokens": 0}
    _logging.disable(_logging.INFO)                              # 重放不刷产品日志
    agg = Aggregator(bucket_minutes=bucket_minutes, buckets_keep=64,
                     state_block_max_chars=max_chars, log_path=None,
                     collect_title=False, clock=lambda: end)
    buckets: List[Dict[str, Any]] = []
    fed = 0
    for row in rows:
        if row["ts"] < session_start or row["ts"] > end:
            continue
        sample = SenseSample(
            ts=row["ts"], exe=row["exe"], process=row["exe"], idle_s=row["idle_s"],
            state=row["state"], confidence=row["confidence"],
            matched=row["matched"], title_hash=row["title_hash"],
        )
        try:
            bucket = agg.add(sample, ts=row["ts"])
        except Exception:                                        # noqa: BLE001
            continue
        fed += 1
        if bucket is not None:
            data = bucket.to_dict()
            data["summary"] = bucket.summary_line()
            data["t0_at"] = _hhmm(bucket.t0)
            data["t1_at"] = _hhmm(bucket.t1)
            buckets.append(data)
    snap = {}
    try:
        snap = agg.snapshot()
        block = agg.state_block(snap=snap)
        chars = len(block)
        est = int(estimate_tokens(block))
    except Exception:                                            # noqa: BLE001
        block, chars, est = "", 0, 0
    return {
        "available": True,
        "fed_samples": fed,
        "session_start": _iso(session_start),
        "buckets": buckets,
        "bucket_minutes": bucket_minutes,
        "state_block": block,
        "state_block_chars": chars,
        "state_block_est_tokens": est,
        "snapshot": {
            "state": snap.get("state", "unknown"),
            "dominant": snap.get("dominant", "unknown"),
            "active_min": snap.get("active_min", 0.0),
            "idle_s": snap.get("idle_s", 0.0),
            "late_night": bool(snap.get("late_night")),
            "recent_summary": snap.get("recent_summary", ""),
            "now": snap.get("now", ""),
        },
    }


def fallback_state_block(rows: List[Dict[str, Any]], *, session_start: float, end: float,
                         bucket_minutes: int, max_chars: int) -> Dict[str, Any]:
    """产品模块不可用时的最小估算（只保证 chars / ≤400 预算有意义）。"""
    in_win = [r for r in rows if session_start <= r["ts"] <= end]
    if not in_win:
        return {"available": False, "state_block": "", "state_block_chars": 0}
    state = in_win[-1]["state"]
    active_since = None
    for row in in_win:
        if row["state"] in ("idle", "away"):
            active_since = None
        elif active_since is None:
            active_since = row["ts"]
    active_min = int(round((in_win[-1]["ts"] - active_since) / 60.0)) if active_since else 0
    recent_from = max(session_start, end - bucket_minutes * 60.0)
    recent_rows = [r for r in in_win if r["ts"] >= recent_from]
    seconds: Dict[str, float] = {}
    switches = 0
    for prev, cur in zip(recent_rows, recent_rows[1:]):
        dt = min(MAX_SAMPLE_GAP_S, cur["ts"] - prev["ts"])
        seconds[prev["state"]] = seconds.get(prev["state"], 0.0) + dt
        if prev["state"] != cur["state"]:
            switches += 1
    parts = ["%s %s" % (STATE_LABELS.get(st, st), _minutes_text(s))
             for st, s in sorted(seconds.items(), key=lambda kv: -kv[1])[:3] if s > 0]
    line1 = "当前：%s｜连续活跃 %d 分钟" % (
        STATE_LABELS.get(state, state), active_min)
    if parts:
        line1 += "｜最近 %d 分钟：%s，切换 %d 次" % (bucket_minutes, " / ".join(parts), switches)
    idle_s = in_win[-1]["idle_s"]
    idle_text = ("%.0f 秒" % idle_s) if idle_s < 60 else ("%d 分钟" % int(round(idle_s / 60)))
    line2 = "时段：%s｜空闲 %s" % (_hhmm(in_win[-1]["ts"])[:5], idle_text)
    text = line1 + "\n" + line2
    if len(text) > max_chars:
        text = text[: max(0, max_chars - 1)] + "…"
    return {"available": False, "state_block": text,
            "state_block_chars": len(text), "state_block_est_tokens": int(len(text) * 0.62)}


def expected_scene_block(block: Dict[str, Any]) -> Dict[str, Any]:
    """按 SensesService.scene_block 的格式估算 chars（只读、不调产品实例）。"""
    snap = block.get("snapshot") if block.get("available") else None
    if not snap:
        return {"chars": 0, "text": ""}
    state = str(snap.get("state") or "unknown")
    label = STATE_LABELS.get(state, state)
    active_min = int(round(float(snap.get("active_min") or 0.0)))
    idle_s = float(snap.get("idle_s") or 0.0)
    recent = str(snap.get("recent_summary") or "")
    clock_text = str(snap.get("now") or "") or _hhmm(time.time())[:5]
    try:
        hour = int(clock_text.split(":")[0])
    except (ValueError, TypeError):
        hour = datetime.now().hour
    if 5 <= hour < 11:
        period = "早上"
    elif 11 <= hour < 13:
        period = "中午"
    elif 13 <= hour < 18:
        period = "下午"
    elif 18 <= hour < 23:
        period = "晚上"
    else:
        period = "半夜"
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
    if len(text) > 240:
        text = text[:239] + "…"
    return {"chars": len(text), "text": text}


# --------------------------------------------------------------------------- #
# 日志解析（senses / proactive 事件）
# --------------------------------------------------------------------------- #
def _silence_key(reason: str) -> str:
    text = str(reason or "").strip()
    for key in ("no_rule_matched", "global_cooldown", "conversation_active", "quiet_hours",
                "speaking", "daily_cap", "pending", "disabled", "init"):
        if text.startswith(key):
            return key
    return re.split(r"[\[(（]", text, maxsplit=1)[0] or "unknown"


def parse_logs(log_glob: Optional[str], start: float, end: float) -> Dict[str, Any]:
    """解析日志事件；返回事件列表 + 日志文件信息（只读）。"""
    events: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []
    if not log_glob or str(log_glob).strip().lower() in ("none", "off", "0"):
        return {"events": events, "files": files}
    pattern = str(_resolve(log_glob))
    paths = sorted(glob.glob(pattern))
    start_dt = datetime.fromtimestamp(start)
    for path in paths:
        try:
            stat = Path(path).stat()
        except OSError:
            continue
        # 只解析文件最后修改时间在窗口结束之后、或窗口范围内的（避免读几天前的大日志）
        if stat.st_mtime + 3600 < start:
            continue
        count_before = len(events)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    match = RE_TS.match(line)
                    if not match:
                        continue
                    try:
                        stamp = datetime.strptime(
                            match.group(1), "%Y-%m-%d %H:%M:%S").timestamp() + int(match.group(2)) / 1000.0
                    except ValueError:
                        continue
                    if stamp < start or stamp > end:
                        continue
                    _parse_log_line(line, stamp, events)
        except OSError:
            continue
        if len(events) > count_before:                          # 只保留本窗口真有事件的日志
            files.append({"path": path, "events": len(events) - count_before})
    events.sort(key=lambda e: e["ts"])
    del start_dt
    return {"events": events, "files": files}


def _parse_log_line(line: str, stamp: float, events: List[Dict[str, Any]]) -> None:
    """从一行日志提取我们关心的 S5 事件。"""
    if RE_SENSES_START.search(line):
        events.append({"ts": stamp, "kind": "senses_start"})
        return
    match = RE_HB.search(line)
    if match:
        events.append({"ts": stamp, "kind": "heartbeat", "index": int(match.group(1)),
                       "state": match.group(2), "idle_s": float(match.group(3)),
                       "probe_ms": float(match.group(4))})
        return
    match = RE_BUCKET.search(line)
    if match:
        events.append({"ts": stamp, "kind": "bucket", "index": int(match.group(1)),
                       "t0": match.group(2), "dur": float(match.group(3)),
                       "dominant": match.group(4), "switches": int(match.group(5)),
                       "idle_ratio": float(match.group(6)),
                       "late_night": match.group(7) == "True",
                       "absent": match.group(8) == "True"})
        return
    match = RE_BLOCK_DONE.search(line)
    if match:
        events.append({"ts": stamp, "kind": "block_done", "chars": int(match.group(1)),
                       "est_tokens": int(match.group(2))})
        return
    match = RE_STATE_BLOCK.search(line)
    if match:
        events.append({"ts": stamp, "kind": "state_block", "chars": int(match.group(1)),
                       "est_tokens": int(match.group(2))})
        return
    match = RE_SCENE_BLOCK.search(line)
    if match:
        events.append({"ts": stamp, "kind": "scene_block", "chars": int(match.group(1))})
        return
    if RE_PROBE_OVER.search(line):
        events.append({"ts": stamp, "kind": "probe_over"})
        return
    match = RE_CUE.search(line)
    if match:
        events.append({"ts": stamp, "kind": "cue", "rule": match.group(1)})
        return
    match = RE_CONTEXT.search(line)
    if match:
        events.append({"ts": stamp, "kind": "context", "chars": int(match.group(1)),
                       "est_tokens": int(match.group(2)), "budget": int(match.group(3)),
                       "state_block": int(match.group(4)),
                       "scene": int(match.group(5)) if match.group(5) else 0})
        return
    match = RE_SPOKE.search(line)
    if match:
        events.append({"ts": stamp, "kind": "spoke", "rule": match.group(1)})
        return
    match = RE_SILENT.search(line)
    if match:
        reason = match.group(1)
        events.append({"ts": stamp, "kind": "silent", "reason": reason,
                       "key": _silence_key(reason)})
        return
    if RE_NO_SPEAK.search(line):
        events.append({"ts": stamp, "kind": "no_speak"})
        return
    if RE_AUTONOMY.search(line):
        events.append({"ts": stamp, "kind": "autonomy"})
        return
    match = RE_GREETING.search(line)
    if match:
        events.append({"ts": stamp, "kind": "greeting", "what": match.group(1)})
        return


def analyze_aux(events: List[Dict[str, Any]], start: float, end: float) -> Dict[str, Any]:
    """窗口内主动 cue 统计（每个 `生成上下文` = 1 次 aux 模型调用）。"""
    cues = [e for e in events if e["kind"] == "cue"]
    contexts = [e for e in events if e["kind"] == "context"]
    spokes = [e for e in events if e["kind"] == "spoke"]
    no_speak = [e for e in events if e["kind"] == "no_speak"]
    silences = [e for e in events if e["kind"] == "silent"]
    silence_reasons: Dict[str, int] = {}
    rule_blocked: Dict[str, int] = {}
    for event in silences:
        key = event.get("key") or "unknown"
        silence_reasons[key] = silence_reasons.get(key, 0) + 1
        if key == "no_rule_matched":
            for rule_id in RE_RULE_BLOCK.findall(event.get("reason") or ""):
                rule_blocked[rule_id] = rule_blocked.get(rule_id, 0) + 1
    return {
        "aux_calls": len(contexts),
        "cues": len(cues),
        "cue_rules": _counter(e.get("rule") for e in cues),
        "spokes": len(spokes),
        "spoke_rules": _counter(e.get("rule") for e in spokes),
        "no_speak": len(no_speak),
        "contexts": [{"at": _hhmm(e["ts"]), "chars": e["chars"],
                      "est_tokens": e["est_tokens"], "state_block": e["state_block"],
                      "scene": e["scene"]} for e in contexts],
        "chars": _len_desc(e["chars"] for e in contexts),
        "est_tokens": _len_desc(e["est_tokens"] for e in contexts),
        "silence_total": len(silences),
        "silence_reasons": dict(sorted(silence_reasons.items(), key=lambda kv: -kv[1])),
        "silence_rule_blocked": dict(sorted(rule_blocked.items(), key=lambda kv: -kv[1])),
        "state_blocks_logged": [{"at": _hhmm(e["ts"]), "chars": e["chars"],
                                 "est_tokens": e["est_tokens"]}
                                for e in events if e["kind"] == "block_done"],
        "scene_blocks_logged": [{"at": _hhmm(e["ts"]), "chars": e["chars"]}
                                for e in events if e["kind"] == "scene_block"],
        "senses_starts": [{"at": _iso(e["ts"])} for e in events
                          if e["kind"] == "senses_start"],
        "probe_over_budget": sum(1 for e in events if e["kind"] == "probe_over"),
        "heartbeats": sum(1 for e in events if e["kind"] == "heartbeat"),
        "heartbeat_states": _counter(e.get("state") for e in events
                                     if e["kind"] == "heartbeat"),
        "greetings": [{"at": _hhmm(e["ts"]), "what": e.get("what")}
                      for e in events if e["kind"] == "greeting"],
        "autonomy_summary": sum(1 for e in events if e["kind"] == "autonomy"),
        "window": {"start": _iso(start), "end": _iso(end)},
    }


def analyze_buckets(events: List[Dict[str, Any]], config: Dict[str, Any],
                    start: float, end: float) -> Dict[str, Any]:
    """实际完成的 bucket（日志）+ 估算 bucket（重放结果在 analyze 里合并）。"""
    actual = [{"at": _hhmm(e["ts"]), "index": e["index"], "t0": e["t0"],
               "dur_s": e["dur"], "dominant": e["dominant"],
               "switches": e["switches"], "idle_ratio": e["idle_ratio"],
               "late_night": e["late_night"], "absent": e["absent"]}
              for e in events if e["kind"] == "bucket"]
    bucket_minutes = config["senses"]["bucket_minutes"]
    window_min = (end - start) / 60.0
    return {
        "effective_bucket_minutes": bucket_minutes,
        "window_minutes": round(window_min, 1),
        "expected_buckets_in_window": int(window_min // bucket_minutes) if bucket_minutes else 0,
        "actual_buckets": actual,
        "actual_count": len(actual),
        "note": ("本机 config 生效 bucket_minutes=%d；窗口 %d 分钟内最多完成 %d 个桶"
                 % (bucket_minutes, int(round(window_min)),
                    int(window_min // bucket_minutes))),
    }


def _counter(values: Iterable[Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for value in values:
        if value is None or value == "":
            continue
        key = str(value)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


# --------------------------------------------------------------------------- #
# 可疑误判 / 异常
# --------------------------------------------------------------------------- #
def detect_suspicious(rows: List[Dict[str, Any]], start: float, end: float,
                      app_map: Dict[str, Any], *, top: int = 5) -> Dict[str, Any]:
    """误判分类：app_map 未覆盖、unknown、标题兜底低置信、浏览器内视频等。"""
    in_win = [r for r in rows if start <= r["ts"] <= end]
    categories = app_map.get("categories") or {}
    known_exes = set()
    for spec in categories.values():
        for exe in spec.get("exe") or []:
            known_exes.add(str(exe).lower())
    media_titles = [str(x).lower() for x in (categories.get("media") or {}).get("title_keywords") or []]
    launcher_exes = {"steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe",
                     "battle.net.exe", "ubisoftconnect.exe"}

    unknown = [r for r in in_win if r["state"] == "unknown"]
    unknown_exe = _counter(r["exe"] or "(空 exe)" for r in unknown)
    uncovered = _counter(r["exe"] for r in in_win if r["exe"] and r["exe"] not in known_exes)
    title_matched = [r for r in in_win if r["matched"].lower().startswith("title:")]
    title_by_state = _counter(r["state"] for r in title_matched)
    low_conf = [r for r in in_win
                if r["state"] in ACTIVE_STATES and r["confidence"] < 0.65]
    browser_video = []
    launcher_gaming = []
    for row in in_win:
        if row["state"] == "browsing" and row["title"]:
            lowered = row["title"].lower()
            hit = next((kw for kw in media_titles if kw and kw in lowered), "")
            if hit:
                browser_video.append({"exe": row["exe"], "keyword": hit,
                                      "title_hash": row["title_hash"],
                                      "title": row["title"][:40] if row["title"] else ""})
        if row["state"] == "gaming" and row["exe"] in launcher_exes:
            launcher_gaming.append({"exe": row["exe"], "title_hash": row["title_hash"]})
    empty_exe = [r for r in in_win if not r["exe"]]
    idle_inconsistent = []
    idle_after = float((app_map.get("idle") or {}).get("idle_after_s") or 300.0)
    away_after = float((app_map.get("idle") or {}).get("away_after_s") or 900.0)
    for row in in_win:
        state, idle = row["state"], row["idle_s"]
        if state in ("idle", "away") and idle + 1.0 < idle_after:
            idle_inconsistent.append({"state": state, "idle_s": idle})
        elif state in ACTIVE_STATES and idle >= away_after:
            idle_inconsistent.append({"state": state, "idle_s": idle})
    total = len(in_win)
    return {
        "total_samples": total,
        "unknown": {
            "samples": len(unknown),
            "ratio": round(len(unknown) / total, 3) if total else 0.0,
            "top_exe": dict(list(unknown_exe.items())[:top]),
        },
        "app_map_uncovered": {
            "samples": sum(uncovered.values()),
            "top_exe": dict(list(uncovered.items())[:top]),
        },
        "title_fallback_match": {
            "samples": len(title_matched),
            "by_state": dict(list(title_by_state.items())[:top]),
            "note": "标题兜底置信度 0.6，低于 exe 精确匹配 0.9；多为浏览器/文档标题命中",
        },
        "low_confidence_active": {"samples": len(low_conf)},
        "browser_with_media_title": {
            "samples": len(browser_video),
            "top": browser_video[:top],
            "note": "分类器 exe 优先于标题 → 浏览器内看视频仍记为 browsing（对 water/sedentary 无副作用）",
        },
        "gaming_launcher": {"samples": len(launcher_gaming),
                            "top": launcher_gaming[:top]},
        "empty_exe": {"samples": len(empty_exe)},
        "idle_inconsistent": {"samples": len(idle_inconsistent),
                              "top": idle_inconsistent[:top]},
    }


def detect_anomalies(sampling: Dict[str, Any], log_info: Dict[str, Any],
                     samples_info: Dict[str, Any], config: Dict[str, Any],
                     start: float, end: float) -> Dict[str, Any]:
    issues: List[str] = []
    if not samples_info.get("found"):
        issues.append("采样文件不存在：%s（宿主可能未运行过 / 路径被改）" % samples_info.get("path"))
    elif sampling["samples"] == 0:
        issues.append("时间窗内 0 条采样（宿主未运行 / 窗口选得不对）")
    if samples_info.get("bad"):
        issues.append("samples.jsonl 有 %d 行坏 JSON（已跳过）" % samples_info["bad"])
    if sampling["samples"]:
        first_ts = float(datetime.fromisoformat(sampling["first_sample"]).timestamp()) \
            if sampling["first_sample"] else end
        lead = first_ts - start
        if lead >= MIN_GAP_S:
            issues.append("窗口内首条采样晚于窗口起点 %.1f 分钟（窗口起点在宿主启动/上次采样之前，"
                          "属正常空窗，不是异常）" % (lead / 60.0))
    if sampling["gaps"]:
        total = sum(g["seconds"] for g in sampling["gaps"])
        issues.append("空窗 %d 段 / 合计 %.1f 分钟（最长 %.1f 分钟）；常见原因：宿主未运行/休眠"
                      % (len(sampling["gaps"]), total / 60.0, sampling["max_gap_s"] / 60.0))
    if sampling["samples"] and sampling["interval"]["p95"] > config["senses"]["interval_s"] * 3:
        issues.append("采样间隔 p95=%.1fs > 3×配置间隔（%ss），可能有卡顿"
                      % (sampling["interval"]["p95"], config["senses"]["interval_s"]))
    if sampling["samples"] and sampling["interval"]["p50"] > config["senses"]["interval_s"] * 2:
        issues.append("采样中位间隔 %.1fs 明显大于配置 %ss"
                      % (sampling["interval"]["p50"], config["senses"]["interval_s"]))
    probe_over = sum(1 for e in log_info["events"] if e["kind"] == "probe_over")
    if probe_over:
        issues.append("probe 超预算 %d 次（只告警不打断；冷启动首次常见）" % probe_over)
    if not log_info["files"]:
        issues.append("窗口内没有可解析的宿主日志（aux 指标缺失；日志目录/时区不对？）")
    events = log_info["events"]
    if sampling["samples"] and not any(e["kind"] == "heartbeat" for e in events):
        issues.append("日志无 [senses] #N 心跳（采样可能是旧进程写的，或日志被滚动）")
    if not config["config_found"]:
        issues.append("config.json 未找到 → 按默认 bucket_minutes=20 计算")
    return {"issues": issues, "probe_over_budget": probe_over,
            "log_files": log_info["files"],
            "samples_file": samples_info}


# --------------------------------------------------------------------------- #
# 判定（验收标准）
# --------------------------------------------------------------------------- #
def build_checks(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    def add(cid: str, label: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "label": label, "status": status, "detail": detail})

    sampling = result["sampling"]
    interval = result["config"]["senses"]["interval_s"]
    samples = sampling["samples"]
    if samples == 0:
        add("sampling", "采样频率≈2s 且窗口有数据", "fail",
            "窗口内 0 条采样（宿主未运行 / 时间窗不对）")
    else:
        median = sampling["interval"]["p50"]
        coverage = sampling["coverage_ratio"]
        if interval * 0.75 <= median <= interval * 1.5 and coverage >= 0.6:
            status, detail = "pass", "中位间隔 %.1fs（配置 %ss）；覆盖率 %s" % (
                median, interval, _pct(coverage))
        elif interval * 0.5 <= median <= interval * 2.0 and coverage >= 0.35:
            status, detail = "warn", "中位间隔 %.1fs；覆盖率仅 %s（空窗 %d 段）" % (
                median, _pct(coverage), len(sampling["gaps"]))
        else:
            status, detail = "fail", "中位间隔 %.1fs / 覆盖率 %s 明显异常" % (
                median, _pct(coverage))
        add("sampling", "采样频率≈2s 且窗口有数据", status, detail)

    buckets = result["buckets"]
    bucket_minutes = buckets["effective_bucket_minutes"]
    window_min = buckets["window_minutes"]
    origin_text = str(result["replay"].get("replay_origin") or "")
    try:
        origin_ts = datetime.fromisoformat(origin_text).timestamp()
        end_ts = datetime.fromisoformat(result["window"]["end"]).timestamp()
        start_ts = datetime.fromisoformat(result["window"]["start"]).timestamp()
        uptime_min = max(0.0, (end_ts - max(start_ts, origin_ts)) / 60.0)
    except (ValueError, TypeError):
        uptime_min = window_min
    expected_by_uptime = int(uptime_min // bucket_minutes)
    if window_min + 1e-6 < bucket_minutes or expected_by_uptime == 0:
        add("bucket", "20/60min bucket 完成数", "n/a",
            "宿主在本窗口内才启动/剩余时长 %.0fmin < 桶长 %dmin → 预计 %.0f 分钟后才完成第 1 个桶"
            % (uptime_min, bucket_minutes,
               bucket_minutes - (uptime_min % bucket_minutes)))
    elif buckets["actual_count"] >= 1 or result["replay"].get("buckets"):
        add("bucket", "20/60min bucket 完成数", "pass",
            "日志实测 %d 个，估算 %d 个（生效桶长 %dmin）"
            % (buckets["actual_count"], len(result["replay"].get("buckets") or []),
               bucket_minutes))
    else:
        add("bucket", "20/60min bucket 完成数", "warn",
            "窗口 %.0fmin 应完成 ≥1 个桶，但日志/重放都没看到（宿主中途重启会重置）"
            % window_min)

    block = result["replay"]
    max_chars = result["config"]["senses"]["state_block_max_chars"]
    chars = block.get("state_block_chars") or 0
    if block.get("no_samples") or samples == 0:
        add("state_block", "state_block ≤400 字", "n/a",
            "窗口内无采样可重放（历史窗口的 samples.jsonl 只保留 1 天 / 宿主未运行）")
    elif chars == 0:
        add("state_block", "state_block ≤400 字", "fail", "拿不到 state_block（产品模块不可用？）")
    elif chars <= max_chars:
        add("state_block", "state_block ≤400 字", "pass",
            "chars=%d（预算 %d）est_tokens=%d" % (
                chars, max_chars, block.get("state_block_est_tokens") or 0))
    else:
        add("state_block", "state_block ≤400 字", "fail",
            "chars=%d > 预算 %d" % (chars, max_chars))

    aux = result["aux"]
    budget = result["config"]["proactive"]["max_context_chars"]
    if aux["aux_calls"] == 0:
        add("aux", "命中只调 1 次 aux 且 ≤1200 字", "pass",
            "窗口内无主动开口（正常：规则未命中时零 token）")
    else:
        max_chars_ctx = int(aux["chars"]["max"])
        calls = aux["aux_calls"]
        if max_chars_ctx > budget:
            add("aux", "命中只调 1 次 aux 且 ≤1200 字", "fail",
                "上下文 chars=%d > 预算 %d" % (max_chars_ctx, budget))
        elif calls <= max(1, int(math.ceil(buckets["window_minutes"] / 30.0))):
            add("aux", "命中只调 1 次 aux 且 ≤1200 字", "pass",
                "%d 次模型调用 / chars 最大 %d / est_tokens 最大 %d"
                % (calls, max_chars_ctx, int(aux["est_tokens"]["max"])))
        else:
            add("aux", "命中只调 1 次 aux 且 ≤1200 字", "warn",
                "窗口内 %d 次模型调用（>30min 一次的经验上限；确认冷却是否生效）" % calls)

    unknown_ratio = result["suspicious"]["unknown"]["ratio"]
    unknown_n = result["suspicious"]["unknown"]["samples"]
    if samples == 0:
        add("unknown", "unknown 占比 <10%", "n/a", "窗口内无采样")
    elif unknown_ratio <= 0.10:
        add("unknown", "unknown 占比 <10%", "pass",
            "unknown %d 条（%s）" % (unknown_n, _pct(unknown_ratio)))
    elif unknown_ratio <= 0.25:
        add("unknown", "unknown 占比 <10%", "warn",
            "unknown %d 条（%s），检查 app_map 未覆盖进程清单" % (unknown_n, _pct(unknown_ratio)))
    else:
        add("unknown", "unknown 占比 <10%", "fail",
            "unknown %d 条（%s）明显偏高" % (unknown_n, _pct(unknown_ratio)))
    return checks


def overall_verdict(checks: List[Dict[str, Any]]) -> str:
    statuses = {c["status"] for c in checks}
    if "fail" in statuses:
        return "FAIL"
    if "warn" in statuses:
        return "WARN"
    return "PASS"


# --------------------------------------------------------------------------- #
# 汇总分析
# --------------------------------------------------------------------------- #
def analyze(*, minutes: float = 60.0, end: Optional[float] = None,
            config_path: Any = DEFAULT_CONFIG, samples_path: Optional[Any] = None,
            log_glob: Optional[str] = DEFAULT_LOG_GLOB,
            show_titles: bool = False, top: int = 5) -> Dict[str, Any]:
    end_ts = float(end if end is not None else time.time())
    start_ts = end_ts - max(1.0, float(minutes)) * 60.0
    config = load_config(config_path)
    samples_path = samples_path or config["senses"]["log_path"] or DEFAULT_SAMPLES
    rows, samples_info = load_samples(samples_path)
    app_map = load_app_map(config["senses"]["app_map"])

    log_info = parse_logs(log_glob, start_ts, end_ts) if log_glob else {"events": [], "files": []}
    events = log_info["events"]
    session_start = find_senses_start(events, end_ts)
    replay_origin = session_start if session_start is not None else start_ts
    replay_origin = max(start_ts, replay_origin) if session_start is None else session_start

    sampling = analyze_sampling(rows, start_ts, end_ts, config["senses"]["interval_s"])
    states = attribute_states(rows, start_ts, end_ts)
    buckets = analyze_buckets(events, config, start_ts, end_ts)
    replay = replay_with_aggregator(
        rows, session_start=replay_origin, end=end_ts,
        bucket_minutes=config["senses"]["bucket_minutes"],
        max_chars=config["senses"]["state_block_max_chars"])
    if not replay.get("available") or not replay.get("state_block"):
        replay = fallback_state_block(
            rows, session_start=replay_origin, end=end_ts,
            bucket_minutes=config["senses"]["bucket_minutes"],
            max_chars=config["senses"]["state_block_max_chars"])
    if sampling["samples"] == 0 or int(replay.get("fed_samples") or 0) == 0:
        # 历史窗口：jsonl 只保留 1 天 → 没有采样可重放；不能拿空 Aggregator 冒充 state_block
        replay.update({"state_block": "", "state_block_chars": 0,
                       "state_block_est_tokens": 0, "no_samples": True,
                       "buckets": replay.get("buckets") or []})
    else:
        replay["no_samples"] = False
    replay["replay_origin"] = _iso(replay_origin)
    replay["replay_origin_note"] = (
        "宿主感知循环启动时刻（日志 [senses] 采样循环启动）" if session_start is not None
        else "窗口起点（窗口内没找到宿主启动日志）")
    buckets["estimated_count"] = len(replay.get("buckets") or [])
    aux = analyze_aux(events, start_ts, end_ts)
    suspicious = detect_suspicious(rows, start_ts, end_ts, app_map, top=top)
    anomalies = detect_anomalies(sampling, log_info, samples_info, config, start_ts, end_ts)
    scene = expected_scene_block(replay)

    if not show_titles:                                       # 隐私：默认去掉标题原文
        for item in suspicious["browser_with_media_title"]["top"]:
            item.pop("title", None)

    result: Dict[str, Any] = {
        "tool": "tools/senses_watch.py",
        "generated_at": _iso(time.time()),
        "window": {
            "minutes": round(float(minutes), 1),
            "start": _iso(start_ts), "end": _iso(end_ts),
            "start_hhmm": _hhmm(start_ts), "end_hhmm": _hhmm(end_ts),
        },
        "config": config,
        "samples_file": samples_info,
        "log_files": log_info["files"],
        "sampling": sampling,
        "states": states,
        "buckets": buckets,
        "replay": {k: v for k, v in replay.items() if k != "snapshot"} | {
            "snapshot": replay.get("snapshot") or {},
        },
        "scene_block": scene,
        "aux": aux,
        "suspicious": suspicious,
        "anomalies": anomalies,
    }
    checks = build_checks(result)
    result["checks"] = checks
    result["verdict"] = overall_verdict(checks)
    return result


# --------------------------------------------------------------------------- #
# 文本输出
# --------------------------------------------------------------------------- #
def render_text(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    window = result["window"]
    config = result["config"]
    lines.append("S5 情景感知观察 · %s → %s（最近 %s 分钟）"
                 % (window["start_hhmm"], window["end_hhmm"],
                    ("%g" % window["minutes"])))
    lines.append("生效配置：采样间隔 %ss ｜ bucket %dmin ｜ state_block ≤%d 字 ｜ "
                 "静默 %s–%s ｜ 全局冷却 %gmin ｜ aux 上下文 ≤%d 字"
                 % (config["senses"]["interval_s"], config["senses"]["bucket_minutes"],
                    config["senses"]["state_block_max_chars"],
                    config["proactive"]["quiet_hours"][0],
                    config["proactive"]["quiet_hours"][1],
                    config["proactive"]["global_cooldown_min"],
                    config["proactive"]["max_context_chars"]))
    lines.append("=" * 88)

    # [1] 采样
    sampling = result["sampling"]
    lines.append("[1] 采样（jsonl=%s）" % result["samples_file"].get("path", ""))
    if sampling["samples"]:
        lines.append("    采样 %d 条 / 期望 %d（%s）｜中位间隔 %.1fs ｜p95 %.1fs ｜覆盖率 %s（%.1f 分钟）"
                     % (sampling["samples"], sampling["expected_samples"],
                        _pct(sampling["sample_ratio"]), sampling["interval"]["p50"],
                        sampling["interval"]["p95"], _pct(sampling["coverage_ratio"]),
                        sampling["coverage_seconds"] / 60.0))
        lines.append("    首条 %s ｜ 末条 %s ｜ 空窗 %d 段（最长 %.1f 分钟）"
                     % (sampling["first_sample"], sampling["last_sample"],
                        len(sampling["gaps"]), sampling["max_gap_s"] / 60.0))
        for gap in sampling["gaps"][:5]:
            lines.append("      · 空窗 %s → %s（%.1f 分钟）"
                         % (gap["from"], gap["to"], gap["seconds"] / 60.0))
    else:
        lines.append("    ⚠ 窗口内 0 条采样（宿主没运行 / --minutes 或 --end 选错？）")
    lines.append("    文件共 %d 行，覆盖 %s → %s"
                 % (sampling["file_total_rows"], sampling["file_first"], sampling["file_last"]))

    # [2] bucket
    buckets = result["buckets"]
    lines.append("")
    lines.append("[2] bucket（生效 %dmin/桶）" % buckets["effective_bucket_minutes"])
    lines.append("    窗口 %.0f 分钟 → 预期完成 %d 个桶；日志实测 %d 个；重放估算 %d 个"
                 % (buckets["window_minutes"], buckets["expected_buckets_in_window"],
                    buckets["actual_count"], buckets["estimated_count"]))
    for bucket in buckets["actual_buckets"][:6]:
        lines.append("      · 日志 bucket #%d t0=%s dur=%.0fs dominant=%s switches=%d"
                     % (bucket["index"], bucket["t0"], bucket["dur_s"],
                        bucket["dominant"], bucket["switches"]))
    for bucket in (result["replay"].get("buckets") or [])[:6]:
        lines.append("      · 估算 bucket t0=%s dur=%.0fs dominant=%s switches=%d dist=[%s]"
                     % (bucket.get("t0_at", ""), bucket.get("dur", 0),
                        bucket.get("dominant", ""), bucket.get("switches", 0),
                        bucket.get("summary", "")))

    # [3] 状态分布
    states = result["states"]
    lines.append("")
    lines.append("[3] 状态分布（按采样时长归属，共 %.1f 分钟；活跃占比 %s）"
                 % (states["total_seconds"] / 60.0, _pct(states["active_ratio"])))
    if states["dist"]:
        for item in states["dist"]:
            lines.append("    %-10s %-8s %6.1f 分钟  %6s  (%d 条, %s)"
                         % (item["state"], item["label"], item["seconds"] / 60.0,
                            _pct(item["ratio"]), item["samples"],
                            _pct(item["sample_ratio"])))
    else:
        lines.append("    （无）")

    # [4] state_block
    replay = result["replay"]
    lines.append("")
    lines.append("[4] state_block（重放自产品 Aggregator；≤%d 字）"
                 % config["senses"]["state_block_max_chars"])
    if replay.get("no_samples"):
        lines.append("    ⚠ 窗口内无采样可重放（历史窗口的 samples.jsonl 只保留 1 天）")
    elif replay.get("state_block"):
        lines.append("    chars=%d ｜ est_tokens=%d ｜ 起点=%s（%s）"
                     % (replay.get("state_block_chars", 0),
                        replay.get("state_block_est_tokens", 0),
                        replay.get("replay_origin", ""),
                        replay.get("replay_origin_note", "")))
        for line in replay["state_block"].splitlines():
            lines.append("      " + line)
        if result["scene_block"].get("chars"):
            lines.append("    scene_block 估算 chars=%d（仅主动生成 prompt 用，≤240 字）"
                         % result["scene_block"]["chars"])
    else:
        lines.append("    ⚠ 无可用 state_block（产品模块不可用或无采样）")

    # [5] aux
    aux = result["aux"]
    lines.append("")
    lines.append("[5] aux 主动 cue（窗口内，日志解析）")
    lines.append("    模型调用 %d 次 ｜ 命中 %d ｜ 开口 %d ｜ NO_SPEAK %d"
                 % (aux["aux_calls"], aux["cues"], aux["spokes"], aux["no_speak"]))
    if aux["contexts"]:
        lines.append("    chars：%s ｜ est_tokens：%s"
                     % (_len_summary(aux["chars"]), _len_summary(aux["est_tokens"])))
        for ctx in aux["contexts"][:5]:
            lines.append("      · %s chars=%d est_tokens=%d（state_block=%d 字%s）"
                         % (ctx["at"], ctx["chars"], ctx["est_tokens"],
                            ctx["state_block"],
                            "，scene=%d 字" % ctx["scene"] if ctx["scene"] else ""))
    lines.append("    静默原因：%s" % (_fmt_counter(aux["silence_reasons"]) or "（无）"))
    if aux["silence_rule_blocked"]:
        lines.append("    未命中规则挡回：%s" % _fmt_counter(aux["silence_rule_blocked"]))
    lines.append("    日志证据：%s"
                 % ("，".join("%s(%d 条)" % (Path(f["path"]).name, f["events"])
                              for f in result["log_files"]) or "（窗口内无日志）"))

    # [6] 可疑误判
    suspicious = result["suspicious"]
    lines.append("")
    lines.append("[6] 可疑误判")
    lines.append("    unknown %d 条（%s）：%s"
                 % (suspicious["unknown"]["samples"],
                    _pct(suspicious["unknown"]["ratio"]),
                    _fmt_counter(suspicious["unknown"]["top_exe"]) or "（无）"))
    lines.append("    app_map 未覆盖进程：%s"
                 % (_fmt_counter(suspicious["app_map_uncovered"]["top_exe"]) or "（无）"))
    lines.append("    标题兜底命中 %d 条（置信度 0.6）"
                 % suspicious["title_fallback_match"]["samples"])
    if suspicious["browser_with_media_title"]["samples"]:
        lines.append("    浏览器内视频标题 %d 条（仍记 browsing，对 water 无副作用）"
                     % suspicious["browser_with_media_title"]["samples"])
    if suspicious["gaming_launcher"]["samples"]:
        lines.append("    启动器被算游戏 %d 条" % suspicious["gaming_launcher"]["samples"])
    if suspicious["idle_inconsistent"]["samples"]:
        lines.append("    idle 状态不一致 %d 条（异常）"
                     % suspicious["idle_inconsistent"]["samples"])

    # [7] 异常
    anomalies = result["anomalies"]
    lines.append("")
    lines.append("[7] 异常 / 空窗")
    if anomalies["issues"]:
        for issue in anomalies["issues"]:
            lines.append("    · " + issue)
    else:
        lines.append("    （无）")

    # [8] 判定
    lines.append("")
    lines.append("[8] 判定（%s）" % result["verdict"])
    icon = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "n/a": "n/a "}
    for check in result["checks"]:
        lines.append("    %s  %s：%s" % (icon.get(check["status"], "????"),
                                        check["label"], check["detail"]))
    lines.append("=" * 88)
    return "\n".join(lines)


def _len_summary(data: Dict[str, Any]) -> str:
    if not data or not data.get("count"):
        return "-"
    return "mean %.0f / max %d / min %d" % (data.get("mean", 0),
                                            data.get("max", 0), data.get("min", 0))


def _fmt_counter(data: Dict[str, int]) -> str:
    if not data:
        return ""
    return "，".join("%s×%d" % (key, value) for key, value in list(data.items())[:6])


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="senses_watch.py",
        description="S5 情景感知观察：读 _data/senses/samples.jsonl + 宿主日志，"
                    "对时间窗输出采样/bucket/状态/state_block/aux/误判/异常/判定。只读。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：python tools/senses_watch.py --minutes 30\n"
               "      python tools/senses_watch.py --minutes 60 --json\n"
               "      python tools/senses_watch.py --minutes 90 --end 2026-11-24T21:42")
    parser.add_argument("--minutes", type=float, default=60.0,
                        help="观察窗口长度（分钟，默认 60；挂机验收常用 30/60）")
    parser.add_argument("--end", default="now",
                        help="窗口结束时刻：now（默认）/ HH:MM / ISO（如 2026-11-24T21:42）/ epoch")
    parser.add_argument("--samples", default=None,
                        help="samples.jsonl 路径（默认取 config senses.log_path）")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="config.json 路径")
    parser.add_argument("--log-glob", default=DEFAULT_LOG_GLOB,
                        help="宿主日志 glob（默认 _data/logs/*.log；传 none 关闭日志解析）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（给脚本/记录用）")
    parser.add_argument("--strict", action="store_true", help="有 FAIL 判定时退出码 1")
    parser.add_argument("--show-titles", action="store_true",
                        help="在误判清单里显示窗口标题原文（默认只显示 hash，保护隐私）")
    parser.add_argument("--top", type=int, default=5, help="各清单最多显示条数（默认 5）")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    end_ts = parse_end(args.end)
    result = analyze(
        minutes=args.minutes, end=end_ts, config_path=args.config,
        samples_path=args.samples, log_glob=args.log_glob,
        show_titles=args.show_titles, top=max(1, int(args.top)),
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_text(result))
    if args.strict and result["verdict"] == "FAIL":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
