"""进度哨兵：监听 `docs/progress-*.md` 的变化，一有变化就**退出**——退出本身会叫醒首脑。

为什么这么写
------------
平级会话（用户手动开的 S2/S4）没有消息通道，文件不会主动通知任何人。
但「后台任务结束时会被通知」这条是现成的，于是：**让脚本在一有变化时结束**，
它的退出通知就变成了 push 通道。首脑收到通知后读输出、写 directive、再挂一个新的哨兵。

用法::

    python tools/watch_progress.py                # 监听全部 progress-*.md，默认 30 分钟超时
    python tools/watch_progress.py --sessions S2,S4
    python tools/watch_progress.py --timeout 60 --interval 2   # 自测用

退出码：``0`` = 有变化（输出里有摘要）；``3`` = 超时无变化；``2`` = 参数问题。

注意：它**不写任何文件**，只读取 mtime 与内容。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
DOCS = APP_ROOT / "docs"
TAIL_LINES = 20
HEAD_LINES = 12

#: 变化摘要同时写到这里（UTF-8）——控制台在 zh-CN Windows 上会把中文糊掉，
#: 首脑读这个文件比读 job 输出可靠。每次变化覆盖写。
DIGEST_FILE = DOCS / ".watch-last.md"


def _emit(lines: list[str]) -> None:
    """**先落 UTF-8 文件，再尽力打印**。

    教训（2026-11）：zh-CN Windows 的控制台是 GBK，progress 里只要出现 `↔`/`→` 这类字符，
    `print` 就会抛 `UnicodeEncodeError`。而如果先 print 后写文件，**整条变化摘要就丢了**。
    所以：文件写入无条件先做，控制台输出只当尽力而为，失败绝不影响退出码。
    """
    text = "\n".join(lines)
    try:
        DIGEST_FILE.write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
    except Exception:                                                # noqa: BLE001
        pass
    try:
        print(text, flush=True)
    except Exception:                                                # noqa: BLE001
        # 控制台连 UTF-8 都不吃：摘要已经在文件里了，直接放弃打印
        try:
            print(f"[摘要已写入 {DIGEST_FILE}（控制台编码不支持，未打印）]", flush=True)
        except Exception:                                            # noqa: BLE001
            pass


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else "—"


def _snapshot(docs: Path, only: set[str] | None) -> dict[str, float]:
    """监听两类文件：`progress-<会话>.md`（分支汇报）与 `review-S1.md`（老首脑复核）。

    返回的 key 带前缀（如 ``progress-S2`` / ``review-S1``），这样两类文件的 sid 不会撞。
    """
    out: dict[str, float] = {}
    for prefix in ("progress-", "review-"):
        for path in docs.glob(prefix + "*.md"):
            sid = path.name[len(prefix):-3]
            # 首脑自己的记录不算分支（但 review-S1 要听，那是老首脑的写入口）
            if prefix == "progress-" and sid in ("lead", "S1"):
                continue
            if only and sid not in only:
                continue
            try:
                out[prefix + sid] = path.stat().st_mtime
            except OSError:
                continue
    return out


def _tail(path: Path, lines: int = TAIL_LINES) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"(读不到: {exc})"
    rows = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(rows[-lines:])


def _latest_directive(sid: str) -> str:
    path = DOCS / f"directive-{sid}.md"
    if not path.exists():
        return "（没有指示文件）"
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("## D-"):
            return line.lstrip("# ").strip()[:100]
    return "（指示文件里没有 D-xxx）"


def _digest(changed: list[str], snapshot: dict[str, float]) -> list[str]:
    """给变化的文件生成摘要：头 12 行 + 尾 20 行 +（progress 才有的）最新指示编号。

    约定不统一：S2/S4 把新一轮**顶到最上面**，S3a/S3b/S6 **追加在末尾**。所以两头都给，别猜。
    key 带前缀：``progress-S2`` / ``review-S1``。
    """
    out: list[str] = []
    for key in changed:
        if key.startswith("progress-"):
            prefix, sid = "progress-", key[len("progress-"):]
        elif key.startswith("review-"):
            prefix, sid = "review-", key[len("review-"):]
        else:                                   # 兼容老格式（裸 sid）
            prefix, sid = "progress-", key
        path = DOCS / f"{prefix}{sid}.md"
        out.append(f"\n## {prefix}{sid}  (mtime {_stamp(snapshot.get(key, 0))})")
        if prefix == "progress-":
            out.append(f"最新指示: {_latest_directive(sid)}")
        else:
            out.append("（老首脑的复核意见 —— 首脑必须逐条回话）")
        if not path.exists():
            out.append("(文件不存在)")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rows = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
        out.append(f"--- 头 {HEAD_LINES} 行（把最新写在最上面的）---")
        out.append("\n".join(rows[:HEAD_LINES]))
        out.append(f"--- 尾 {TAIL_LINES} 行（把最新追加在末尾的分支）---")
        out.append("\n".join(rows[-TAIL_LINES:]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="progress 变化哨兵（有变化即退出）")
    ap.add_argument("--sessions", default="", help="只盯这些会话，逗号分隔；空 = 全部")
    ap.add_argument("--interval", type=float, default=5.0, help="轮询间隔秒")
    ap.add_argument("--timeout", type=float, default=1800.0, help="最长监听秒数")
    args = ap.parse_args(argv)

    only = {s.strip() for s in args.sessions.split(",") if s.strip()} or None
    base = _snapshot(DOCS, only)
    started = time.time()
    deadline = started + max(1.0, args.timeout)
    print(f"WATCH armed at {datetime.now():%H:%M:%S} · sessions={sorted(base) or '全部'}"
          f" · timeout={args.timeout:.0f}s", flush=True)

    while time.time() < deadline:
        time.sleep(max(0.2, args.interval))
        now = _snapshot(DOCS, only)
        changed = [sid for sid, mt in now.items() if base.get(sid) != mt]
        # 新出现的会话也算变化
        changed += [sid for sid in now if sid not in base]
        if not changed:
            continue

        changed = sorted(set(changed))
        out: list[str] = [f"=== CHANGE at {datetime.now():%H:%M:%S} : {', '.join(changed)} ==="]
        try:
            out += _digest(changed, now)
        except Exception as exc:                        # noqa: BLE001
            # 摘要生成自己出错时，**也要把错误交出去**（否则首脑只看到"任务挂了"却不知道为什么）
            import traceback
            out.append(f"[!] 生成摘要时出错：{type(exc).__name__}: {exc}")
            out.append(traceback.format_exc()[-1200:])
        out.append("\nNEXT: 首脑读上面内容 → 写 directive-<sid>.md → 重新挂哨兵")
        _emit(out)
        return 0

    print(f"\nTIMEOUT at {datetime.now():%H:%M:%S} · 监听 {args.timeout:.0f}s 无变化 · 快照={json.dumps(base)}",
          flush=True)
    return 3


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
