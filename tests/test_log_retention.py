# -*- coding: utf-8 -*-
"""日志保留/操作审计自证：按天/体积清理，当前日志与非日志文件受保护。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.logging_setup import prune_logs
from tools import ops_log

TMP = APP_ROOT / "_s6-tmp"
FAILS: list[str] = []


def check(label: str, got, want) -> None:
    ok = got == want
    print(f"  [{'PASS' if ok else 'FAIL'}] {label} = {got!r} (want {want!r})")
    if not ok:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def _tmp() -> Path:
    TMP.mkdir(parents=True, exist_ok=True)
    path = TMP / f"log-retention-{uuid.uuid4().hex[:10]}"
    path.mkdir()
    return path


def _age(path: Path, days: int) -> None:
    ts = time.time() - days * 86400
    os.utime(path, (ts, ts))


def test_prune_by_age_and_protect_current() -> None:
    root = _tmp()
    try:
        old = root / "run-old.log"; old.write_text("old", encoding="utf-8"); _age(old, 30)
        recent = root / "run-recent.log"; recent.write_text("new", encoding="utf-8")
        crash = root / "pet-crash-old.log"; crash.write_text("crash", encoding="utf-8"); _age(crash, 30)
        current = root / "run-current.log"; current.write_text("current", encoding="utf-8"); _age(current, 60)
        other = root / "notes.txt"; other.write_text("keep", encoding="utf-8"); _age(other, 60)
        report = prune_logs(root, keep_days=7, max_total_mb=10, current=current)
        check("old run removed", old.exists(), False)
        check("old pet-crash removed", crash.exists(), False)
        check("recent kept", recent.exists(), True)
        check("current protected", current.exists(), True)
        check("non-log file kept", other.exists(), True)
        check("removed count", report["removed"], 2)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_prune_by_size_keeps_newest() -> None:
    root = _tmp()
    try:
        files = []
        for i in range(4):
            p = root / f"console-{i}.log"
            p.write_bytes(b"x" * (1024 * 1024))
            _age(p, 4 - i)                      # 0 最旧，3 最新
            files.append(p)
        report = prune_logs(root, keep_days=365, max_total_mb=2)
        check("size cap removed 2", report["removed"], 2)
        check("oldest removed", files[0].exists(), False)
        check("second oldest removed", files[1].exists(), False)
        check("newest kept", files[3].exists(), True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_ops_log_append_and_prune() -> None:
    root = _tmp()
    try:
        check("append ok", ops_log.append("ui.fix", "host/ui/settings.py", result="ok",
                                          note="test", directory=root), True)
        files = list(root.glob("ops-*.jsonl"))
        check("one ops file", len(files), 1)
        rows = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
        check("row action", rows[-1]["action"], "ui.fix")
        check("row target", rows[-1]["target"], "host/ui/settings.py")
        old = root / "ops-20000101.jsonl"; old.write_text("{}\n", encoding="utf-8")
        stamp = (datetime.now() - timedelta(days=120)).timestamp()
        os.utime(old, (stamp, stamp))
        ops_log._prune(root, keep_days=90)
        check("old ops pruned", old.exists(), False)
        check("today ops kept", files[0].exists(), True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    print("== 日志保留 / 操作审计自证 ==")
    test_prune_by_age_and_protect_current()
    test_prune_by_size_keeps_newest()
    test_ops_log_append_and_prune()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("log retention self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
