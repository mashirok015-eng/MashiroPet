# -*- coding: utf-8 -*-
"""项目操作审计日志：每次改代码/构建/发布/清理都留一条可追溯记录。

输出：``_data/ops/ops-YYYYMMDD.jsonl``（JSONL，append-only；默认保留 90 天）
用法::

    .venv\\Scripts\\python.exe tools\\ops_log.py --action ui.fix \\
        --target "host/ui/settings.py" --result ok --note "服装下拉弹层/同步修复"

  或作为模块：``from tools.ops_log import append; append(...)``

设计：
* 只记操作元数据，不记聊天正文/密钥；
* 每天一个文件；启动/追加时清理超过保留期的旧文件；
* 失败不阻塞主操作（返回 False 并只 warning）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
OPS_DIR = APP_ROOT / "_data" / "ops"
KEEP_DAYS = 90


def _prune(directory: Path = OPS_DIR, *, keep_days: int = KEEP_DAYS,
           now: datetime | None = None) -> int:
    if not directory.is_dir():
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=max(1, keep_days))
    removed = 0
    for path in directory.glob("ops-*.jsonl"):
        try:
            if datetime.fromtimestamp(path.stat().st_mtime) < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def append(
    action: str,
    target: str = "",
    *,
    result: str = "ok",
    note: str = "",
    actor: str = "lead",
    directory: Path | str | None = None,
) -> bool:
    """追加一条操作审计；返回是否写成功（失败只 warning，不抛）。"""
    out_dir = Path(directory) if directory is not None else OPS_DIR
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        path = out_dir / f"ops-{now.strftime('%Y%m%d')}.jsonl"
        record = {
            "ts": now.isoformat(timespec="seconds"),
            "actor": str(actor or "lead"),
            "action": str(action or "").strip(),
            "target": str(target or "").strip(),
            "result": str(result or "ok").strip(),
            "note": str(note or "").strip(),
            "pid": os.getpid(),
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        _prune(out_dir)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[ops] 写入失败（忽略）：{exc}", file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="记录一条项目操作审计")
    p.add_argument("--action", required=True, help="如 ui.fix / build / release / clean")
    p.add_argument("--target", default="", help="文件/包/范围")
    p.add_argument("--result", default="ok", choices=["ok", "fail", "partial", "skip"])
    p.add_argument("--note", default="")
    p.add_argument("--actor", default="lead")
    args = p.parse_args(argv)
    ok = append(args.action, args.target, result=args.result,
                note=args.note, actor=args.actor)
    print("ops logged" if ok else "ops log failed", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
