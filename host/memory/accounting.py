"""额外调用账本：``extra-usage.jsonl``（append-only，不动库结构）。

``turn_traces`` 只记「回合」（她说的每一句）。另外三类调用一样花钱，
在 S4 里目前只有记忆提炼（``extract``）：

* 翻译 / 识图 —— 归 S3b / 以后；
* **记忆提炼** —— 一次完整生成，实测比一轮对话贵数倍，必须单独看得见。

文件格式（约定死，别的模块可以直接 append）::

    {"t": 1793289600, "kind": "extract", "in": 380, "hit": 0, "out": 420}

``in`` = prompt_tokens，``hit`` = prompt_cache_hit_tokens，``out`` = completion_tokens。
记账坏了不许影响她说话 → 全部 ``try/except``，返回 False。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

JSONL_NAME = "extra-usage.jsonl"

KIND_LABELS = {
    "extract": "记忆提炼",
    "translate": "翻译",
    "caption": "识图",
    "route": "路由",
    "greet": "问候",
}


def usage_file(db_file: str | Path) -> Path:
    return Path(str(db_file)).parent / JSONL_NAME


def _field(usage: Optional[dict], *names: str) -> int:
    if not isinstance(usage, dict):
        return 0
    for name in names:
        value = usage.get(name)
        if isinstance(value, (int, float)):
            return int(value)
    return 0


def record(db_file: str | Path, kind: str, usage: Optional[dict], calls: int = 1) -> bool:
    if not usage:
        return False
    rec = {
        "t": int(time.time()),
        "kind": str(kind or "other"),
        "in": _field(usage, "prompt_tokens"),
        "hit": _field(usage, "prompt_cache_hit_tokens"),
        "out": _field(usage, "completion_tokens"),
    }
    if not (rec["in"] or rec["hit"] or rec["out"]):
        return False
    try:
        path = usage_file(db_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for _ in range(max(1, int(calls or 1))):
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:                                # noqa: BLE001
        return False


def load(db_file: str | Path, since: Optional[int] = None) -> List[Dict[str, Any]]:
    path = usage_file(db_file)
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            stamp = rec.get("t")
            if since is not None and isinstance(stamp, (int, float)) and int(stamp) < int(since):
                continue
            out.append(rec)
    except Exception:                                # noqa: BLE001
        return out
    return out


def day_start(ts: Optional[float] = None) -> int:
    t = time.localtime(time.time() if ts is None else ts)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def stats(db_file: str | Path, since: Optional[int] = None) -> Dict[str, Dict[str, int]]:
    """按 kind 汇总（默认今天）：调用次数 + token。"""
    since = day_start() if since is None else int(since)
    out: Dict[str, Dict[str, int]] = {}
    for rec in load(db_file, since=since):
        kind = str(rec.get("kind") or "other")
        cell = out.setdefault(kind, {"calls": 0, "inp": 0, "hit": 0, "out": 0})
        cell["calls"] += 1
        for src, dst in (("in", "inp"), ("hit", "hit"), ("out", "out")):
            value = rec.get(src)
            if isinstance(value, (int, float)):
                cell[dst] += int(value)
    return out
