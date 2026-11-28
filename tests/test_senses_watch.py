# -*- coding: utf-8 -*-
"""`tools/senses_watch.py` 单测（S5 验收工具，纯假数据、不联网、不碰用户窗口/进程）。

跑法::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_senses_watch.py

覆盖：config 生效值 / jsonl 坏行容错 / 时间窗与采样统计 / 状态归属 /
产品 Aggregator 重放 state_block 预算 / 日志 aux 解析 / 可疑误判 / CLI JSON 输出。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

_TOOL_PATH = APP_ROOT / "tools" / "senses_watch.py"
_spec = importlib.util.spec_from_file_location("senses_watch", _TOOL_PATH)
assert _spec is not None and _spec.loader is not None
sw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sw)


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def make_rows(start: float, minutes: float, *, state: str = "coding",
              interval: float = 2.0, exe: str = "code.exe",
              title: str = "", matched: str = "exe:code.exe",
              confidence: float = 0.9) -> list:
    rows = []
    count = int(minutes * 60 / interval)
    for i in range(count):
        rows.append({
            "ts": start + i * interval,
            "exe": exe, "state": state, "idle_s": 0.0,
            "confidence": confidence, "matched": matched,
            "title_hash": "abcd1234", "title": title,
        })
    return rows


def write_jsonl(rows: list, path: Path, *, bad: bool = True) -> Path:
    lines = [json.dumps(r, ensure_ascii=False) for r in rows]
    if bad:
        lines.insert(0, "{ not json }")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def scratch_dir(name: str) -> Path:
    """工作区内的临时目录（系统 temp 在 DSH 沙箱下不可写）。"""
    import uuid
    path = APP_ROOT / "_data" / "senses" / (
        "test-senses-watch-%s-%s" % (name, uuid.uuid4().hex[:8]))
    path.mkdir(parents=True, exist_ok=True)
    return path


# --------------------------------------------------------------------------- #
# 1. config / 时间
# --------------------------------------------------------------------------- #
def test_load_config_defaults_and_override() -> None:
    """config.json 缺文件→默认 20min；有 senses.bucket_minutes=60→生效 60。"""
    tmp = scratch_dir("cfg")
    cfg = sw.load_config(tmp / "missing.json")
    assert cfg["config_found"] is False
    assert cfg["senses"]["bucket_minutes"] == 20
    assert cfg["senses"]["interval_s"] == 2.0
    assert cfg["senses"]["state_block_max_chars"] == 400
    assert cfg["proactive"]["global_cooldown_min"] == 30.0
    assert cfg["proactive"]["max_context_chars"] == 1200

    path = tmp / "config.json"
    path.write_text(json.dumps({
        "senses": {"bucket_minutes": 60, "interval_s": 2, "log_path": "_x.jsonl"},
        "proactive": {"quiet_hours": ["00:30", "08:00"], "per_day_cap": 5},
    }), encoding="utf-8")
    cfg = sw.load_config(path)
    assert cfg["config_found"] is True
    assert cfg["senses"]["bucket_minutes"] == 60
    assert cfg["senses"]["log_path"] == "_x.jsonl"
    assert cfg["proactive"]["per_day_cap"] == 5


def test_parse_end_forms() -> None:
    """--end 支持 ISO / HH:MM / epoch。"""
    iso = sw.parse_end("2026-11-24T21:42")
    assert time.localtime(iso).tm_hour == 21 and time.localtime(iso).tm_min == 42
    now_hhmm = sw.parse_end("13:05")
    assert time.localtime(now_hhmm).tm_hour == 13
    epoch = sw.parse_end("1700000000")
    assert abs(epoch - 1700000000.0) < 1e-6


# --------------------------------------------------------------------------- #
# 2. jsonl 读取 / 采样统计
# --------------------------------------------------------------------------- #
def test_load_samples_tolerates_bad_lines() -> None:
    """坏 JSON 行跳过，正常行保留并按 ts 排序。"""
    tmp = scratch_dir("jsonl")
    rows = make_rows(1_700_000_000.0, minutes=1)
    path = write_jsonl(rows, tmp / "samples.jsonl", bad=True)
    loaded, info = sw.load_samples(path)
    assert info["found"] is True and info["bad"] == 1
    assert len(loaded) == len(rows)
    assert [r["ts"] for r in loaded] == sorted(r["ts"] for r in loaded)
    assert loaded[0]["exe"] == "code.exe" and loaded[0]["state"] == "coding"


def test_sampling_window_and_gaps() -> None:
    """2s 采样 + 中间 5 分钟空窗：条数/中位间隔/覆盖率/空窗段都要对。"""
    start = 1_700_000_000.0
    rows = make_rows(start, minutes=5) + make_rows(start + 5 * 60 + 300, minutes=5)
    end = rows[-1]["ts"]
    sampling = sw.analyze_sampling(rows, start, end, 2.0)
    assert sampling["samples"] == len(rows)
    assert abs(sampling["interval"]["p50"] - 2.0) < 0.01
    assert len(sampling["gaps"]) == 1
    assert abs(sampling["gaps"][0]["seconds"] - 302.0) < 1.0
    assert 0.75 <= sampling["coverage_ratio"] <= 0.82   # ~15min 窗里空窗被 cap 120s
    assert sampling["first_sample"] and sampling["last_sample"]


def test_attribute_states() -> None:
    """状态时长按上一采样归属；idle 单独成类。"""
    start = 1_700_000_000.0
    rows = make_rows(start, minutes=2, state="coding")
    rows += make_rows(start + 120, minutes=1, state="idle", exe="", matched="idle:300s")
    end = rows[-1]["ts"]
    states = sw.attribute_states(rows, start, end)
    by_state = {d["state"]: d for d in states["dist"]}
    assert by_state["coding"]["samples"] == 60
    assert by_state["idle"]["samples"] == 30
    assert by_state["coding"]["seconds"] > by_state["idle"]["seconds"]
    assert states["total_seconds"] > 0


# --------------------------------------------------------------------------- #
# 3. 产品 Aggregator 重放
# --------------------------------------------------------------------------- #
def test_replay_state_block_budget() -> None:
    """重放 25min coding：至少 1 个 20min bucket，state_block ≤400 字且非空。"""
    start = 1_700_000_000.0
    rows = make_rows(start, minutes=25)
    end = rows[-1]["ts"]
    replay = sw.replay_with_aggregator(
        rows, session_start=start, end=end, bucket_minutes=20, max_chars=400)
    assert replay["available"] is True, replay.get("error")
    assert len(replay["buckets"]) >= 1
    assert replay["buckets"][0]["dominant"] == "coding"
    assert 0 < replay["state_block_chars"] <= 400
    assert replay["state_block_est_tokens"] > 0
    assert "写代码" in replay["state_block"]
    assert "code.exe" not in replay["state_block"]          # 隐私：无进程名


def test_replay_no_samples_returns_empty() -> None:
    """窗口内没采样 → estimated 空，不能伪造 state_block（analyze 里会标 no_samples）。"""
    replay = sw.replay_with_aggregator([], session_start=1_700_000_000.0,
                                       end=1_700_000_300.0, bucket_minutes=20, max_chars=400)
    assert replay["fed_samples"] == 0
    assert replay["buckets"] == []


# --------------------------------------------------------------------------- #
# 4. 日志解析（aux / bucket）
# --------------------------------------------------------------------------- #
LOG_SAMPLE = """\
2026-11-24 20:57:32,126 INFO    proactive.scheduler [proactive] cue 命中 rule=water urgency=normal state=写代码 reason=20:57 状态=写代码 连续活跃 45 分钟（本次生成会调 1 次 aux 模型，上下文≤1200 字）
2026-11-24 20:57:32,131 INFO    proactive.generator [proactive] 生成上下文 chars=671 est_tokens=331（预算 1200 字；state_block=97 字）
2026-11-24 20:57:32,951 INFO    host.integrate [proactive] 开口 rule=water source=llm speak=True chars=671 est_tokens=331
2026-11-24 20:57:45,000 INFO    host.integrate [proactive] 静默（原因：conversation_active(12s<180s)；零 token）
2026-11-24 21:12:31,892 INFO    senses.aggregator [senses] bucket #1 t0=20:12 dur=3601s dominant=coding switches=15 idle_ratio=0.00 late_night=False absent=False
2026-11-24 21:12:31,892 INFO    senses.aggregator [senses] bucket 完成 → state_block=76 字（est_tokens=30）
2026-11-24 21:12:31,895 INFO    host.integrate [senses] 采样循环启动：每 2.0s 一次
"""


def test_parse_logs_aux_and_bucket(tmp_path: Path = None) -> None:
    """日志解析：cue/context/spoke/silent/bucket/start 都能提取。"""
    tmp = scratch_dir("logs")
    log = tmp / "run-test.log"
    log.write_text(LOG_SAMPLE, encoding="utf-8")
    start = time.mktime(time.strptime("2026-11-24 20:00:00", "%Y-%m-%d %H:%M:%S"))
    end = start + 2 * 3600
    info = sw.parse_logs(str(tmp / "*.log"), start, end)
    kinds = [e["kind"] for e in info["events"]]
    assert "cue" in kinds and "context" in kinds and "spoke" in kinds
    assert "silent" in kinds and "bucket" in kinds and "senses_start" in kinds
    assert info["files"][0]["events"] == len(info["events"])

    config = {"senses": {"bucket_minutes": 60}, "proactive": {"max_context_chars": 1200}}
    aux = sw.analyze_aux(info["events"], start, end)
    assert aux["aux_calls"] == 1 and aux["cues"] == 1 and aux["spokes"] == 1
    assert aux["contexts"][0]["chars"] == 671
    assert aux["est_tokens"]["max"] == 331
    assert aux["silence_reasons"].get("conversation_active") == 1
    assert aux["senses_starts"]
    buckets = sw.analyze_buckets(info["events"], config, start, end)
    assert buckets["effective_bucket_minutes"] == 60
    assert buckets["actual_count"] == 1
    assert buckets["actual_buckets"][0]["dominant"] == "coding"


# --------------------------------------------------------------------------- #
# 5. 可疑误判 / 判定
# --------------------------------------------------------------------------- #
def test_suspicious_detection() -> None:
    """未知进程 + app_map 未覆盖 + 浏览器内视频 + idle 不一致都要被抓到。"""
    start = 1_700_000_000.0
    rows = [
        {"ts": start + 0, "exe": "python.exe", "state": "unknown", "idle_s": 0.0,
         "confidence": 0.2, "matched": "", "title_hash": "", "title": ""},
        {"ts": start + 2, "exe": "chrome.exe", "state": "browsing", "idle_s": 0.0,
         "confidence": 0.9, "matched": "exe:chrome.exe", "title_hash": "h1",
         "title": "哔哩哔哩 视频"},
        {"ts": start + 4, "exe": "weird.exe", "state": "work", "idle_s": 0.0,
         "confidence": 0.6, "matched": "title:Excel", "title_hash": "h2",
         "title": "报表.xlsx - Excel"},
        {"ts": start + 6, "exe": "code.exe", "state": "coding", "idle_s": 950.0,
         "confidence": 0.9, "matched": "exe:code.exe", "title_hash": "", "title": ""},
    ]
    app_map = {
        "categories": {
            "browsing": {"exe": ["chrome.exe"],
                         "title_keywords": ["Google Chrome"]},
            "media": {"exe": ["vlc.exe"],
                      "title_keywords": ["哔哩哔哩", "bilibili"]},
            "work": {"exe": ["excel.exe"], "title_keywords": ["Excel"]},
            "coding": {"exe": ["code.exe"], "title_keywords": ["VS Code"]},
        },
        "idle": {"idle_after_s": 300.0, "away_after_s": 900.0},
    }
    found = sw.detect_suspicious(rows, start, start + 10, app_map)
    assert found["unknown"]["samples"] == 1
    assert "python.exe" in found["unknown"]["top_exe"]
    assert "python.exe" in found["app_map_uncovered"]["top_exe"]
    assert "weird.exe" in found["app_map_uncovered"]["top_exe"]
    assert found["title_fallback_match"]["samples"] == 1
    assert found["browser_with_media_title"]["samples"] == 1
    assert found["idle_inconsistent"]["samples"] == 1


def test_checks_and_verdict() -> None:
    """判定：全 pass → PASS；unknown 高 → FAIL；有 warn → WARN。"""
    clean = {
        "sampling": {"samples": 300, "interval": {"p50": 2.0}, "coverage_ratio": 1.0,
                     "gaps": []},
        "config": {"senses": {"interval_s": 2.0, "state_block_max_chars": 400},
                   "proactive": {"max_context_chars": 1200}},
        "buckets": {"effective_bucket_minutes": 20, "window_minutes": 20,
                    "actual_count": 1},
        "replay": {"state_block_chars": 80, "state_block_est_tokens": 30,
                   "buckets": [{}],
                   "replay_origin": "2026-11-28T00:00:00"},
        "window": {"start": "2026-11-28T00:00:00", "end": "2026-11-28T00:20:00"},
        "aux": {"aux_calls": 0},
        "suspicious": {"unknown": {"ratio": 0.0, "samples": 0}},
    }
    checks = sw.build_checks(clean)
    assert sw.overall_verdict(checks) == "PASS"
    assert [c["id"] for c in checks] == ["sampling", "bucket", "state_block", "aux", "unknown"]

    bad = json.loads(json.dumps(clean))
    bad["suspicious"]["unknown"] = {"ratio": 0.5, "samples": 150}
    checks = sw.build_checks(bad)
    assert sw.overall_verdict(checks) == "FAIL"
    assert any(c["id"] == "unknown" and c["status"] == "fail" for c in checks)

    warn = json.loads(json.dumps(clean))
    warn["suspicious"]["unknown"] = {"ratio": 0.15, "samples": 45}
    checks = sw.build_checks(warn)
    assert sw.overall_verdict(checks) == "WARN"


# --------------------------------------------------------------------------- #
# 6. CLI 端到端
# --------------------------------------------------------------------------- #
def test_main_json_end_to_end() -> None:
    """analyze()/main() 端到端：临时 samples + 关闭日志 → JSON 可解析、字段齐全。"""
    tmp = scratch_dir("cli")
    start = time.time() - 600
    rows = make_rows(start, minutes=10)
    write_jsonl(rows, tmp / "samples.jsonl", bad=False)
    cfg = tmp / "config.json"
    cfg.write_text(json.dumps({"senses": {"bucket_minutes": 20}}), encoding="utf-8")

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = sw.main([
            "--minutes", "10", "--json", "--samples", str(tmp / "samples.jsonl"),
            "--config", str(cfg), "--log-glob", "none", "--end", repr(float(rows[-1]["ts"])),
        ])
    assert code == 0
    data = json.loads(buffer.getvalue())
    for key in ("window", "config", "sampling", "states", "buckets", "replay",
                "aux", "suspicious", "anomalies", "checks", "verdict"):
        assert key in data, key
    assert data["sampling"]["samples"] == len(rows)
    assert data["buckets"]["effective_bucket_minutes"] == 20
    assert data["verdict"] in ("PASS", "WARN", "FAIL")
    assert 0 < data["replay"]["state_block_chars"] <= 400
    assert data["config"]["senses"]["bucket_minutes"] == 20


# --------------------------------------------------------------------------- #
# runner
# --------------------------------------------------------------------------- #
def main() -> int:
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    print("S5 观察工具单测（tools/senses_watch.py；纯假数据）")
    print("=" * 78)
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("  PASS  %s" % name)
        except Exception as exc:                              # noqa: BLE001
            failed += 1
            print("  FAIL  %s: %s: %s" % (name, type(exc).__name__, exc))
    print("-" * 78)
    print("senses_watch tests: %s %d/%d" % ("PASS" if failed == 0 else "FAIL",
                                            len(tests) - failed, len(tests)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
