"""实时进度看板（只读）：把磁盘上的证据变成一个会自动刷新的网页。

为什么要有它
------------
用户要求「一个地方实时更新你们的进度」。但 Agent Teams 的队友对我来说是消息，
对用户来说是不可见的——他们能看见的只有**磁盘**。所以这里只做一件事：
**每一轮扫描磁盘（progress / directive / BOARD / 代码 mtime），拼成 JSON 给网页轮询。**

它不产生任何状态，也**绝不写** `docs/` 下的任何文件——纯读取。唯一可写的输入是我手工维护的
`docs/LIVE-STATE.json`（首脑写的当前动作，可缺省）。

跑法::

    .venv\\Scripts\\python.exe tools/live_server.py --port 8788

浏览器开 http://127.0.0.1:8788/ ，页面每 2 秒自己拉 /api/state。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

DOCS = APP_ROOT / "docs"
STATE_FILE = DOCS / "LIVE-STATE.json"

#: 每个会话只看这几个文件（不做递归扫描，避免把模型目录拖进来）
WATCHED_GLOBS = ("progress-*.md", "directive-*.md", "BOARD.md", "LIVE-STATE.json")

EXCERPT_LINES = 18

#: 这些不是「分支会话」，是首脑自己的记录文件，不列进看板
IGNORED_SESSIONS = {"lead", "S1"}


# --------------------------------------------------------------------------- #
# 采集
# --------------------------------------------------------------------------- #
def _read_text(path: Path, limit: int = 200_000) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit)
    except OSError:
        return ""


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _ago(ts: float) -> str:
    if ts <= 0:
        return "—"
    delta = max(0.0, time.time() - ts)
    if delta < 60:
        return f"{int(delta)} 秒前"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return f"{delta / 3600:.1f} 小时前"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _latest_directive(text: str) -> tuple[str, str]:
    """取 directive 文件里最新的一条（文件是最新在最上面）。"""
    for line in text.splitlines():
        if line.startswith("## D-"):
            head = line.lstrip("# ").strip()
            # 取标题前半段，避免太长
            m = re.match(r"(D-\d+)\s*·\s*([0-9-]+)\s*·\s*(.+)", head)
            if m:
                return m.group(1), f"{m.group(2)}  {m.group(3)[:80]}"
            return head[:90], ""
    return "", ""


def _tail_excerpt(text: str, lines: int = EXCERPT_LINES) -> str:
    """progress 文件最新内容在**末尾**（分支是往下追加的），取最后 N 行。"""
    all_lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(all_lines[-lines:])


def _progress_summary(text: str) -> dict[str, str]:
    """从五段式里抽「做了什么/卡在哪/下一步」的最近一次小节标题。"""
    out: dict[str, str] = {}
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        title = re.match(r"^#+\s*(.+)$", line)
        if title and section:
            out.setdefault(section, line.lstrip("# ").strip()[:70])
    return out


def _file_ages() -> list[dict[str, Any]]:
    """代码目录里最近被改的 12 个文件（证明队友真的在动）。"""
    rows: list[dict[str, Any]] = []
    for sub in ("host", "pet", "shared", "tests", "tools"):
        base = APP_ROOT / sub
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            rows.append({
                "path": str(path.relative_to(APP_ROOT)).replace("\\", "/"),
                "mtime": _mtime(path),
                "kb": round(path.stat().st_size / 1024, 1),
            })
    rows.sort(key=lambda r: r["mtime"], reverse=True)
    return rows[:12]


def _config_view() -> dict[str, Any]:
    try:
        from shared.config import ConfigManager          # noqa: PLC0415
        cfg = ConfigManager()
        return {
            "character": cfg.get("models.active_character"),
            "costume": cfg.get("models.active_costume"),
            "models_dir": cfg.get("models.models_dir"),
            "user_name": cfg.get("persona.user_name"),
            "llm_model": cfg.get("brain.model") or "(未配置)",
            "gsv": cfg.get("tts.endpoint"),
        }
    except Exception as exc:                             # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def collect() -> dict[str, Any]:
    files = []
    for pattern in WATCHED_GLOBS:
        files.extend(sorted(DOCS.glob(pattern)))

    sessions: dict[str, dict[str, Any]] = {}
    board = _read_text(DOCS / "BOARD.md")

    for path in files:
        name = path.name
        text = _read_text(path)
        mt = _mtime(path)
        if name.startswith("progress-"):
            sid = name[len("progress-"):-3]
            if sid in IGNORED_SESSIONS:
                continue
            entry = sessions.setdefault(sid, {"id": sid})
            entry.update({
                "progress_at": mt,
                "progress_ago": _ago(mt),
                "excerpt": _tail_excerpt(text),
                "sections": _progress_summary(text),
                "first_line": (text.splitlines() or [""])[0][:120],
            })
        elif name.startswith("directive-"):
            sid = name[len("directive-"):-3]
            code, title = _latest_directive(text)
            entry = sessions.setdefault(sid, {"id": sid})
            entry.update({
                "directive_at": mt,
                "directive_ago": _ago(mt),
                "directive_latest": code,
                "directive_title": title,
            })

    state = {}
    if STATE_FILE.exists():
        try:
            state = json.loads(_read_text(STATE_FILE) or "{}")
        except json.JSONDecodeError as exc:
            state = {"_error": f"LIVE-STATE.json 解析失败: {exc}"}

    members = state.get("members", {})
    for sid, entry in sessions.items():
        info = members.get(sid, {})
        entry["status"] = info.get("status", "—")
        entry["doing"] = info.get("doing", "")
        entry["channel"] = info.get("channel", "")

    order = state.get("order") or list(sessions)
    ordered = [sessions[s] for s in order if s in sessions]
    ordered += [v for k, v in sessions.items() if k not in order]
    # 还没写过 progress 的队友也要显示——否则用户仍然「看不到帮手在做什么」
    for sid, info in members.items():
        if sid not in sessions:
            ordered.append({
                "id": sid,
                "status": info.get("status", "—"),
                "doing": info.get("doing", ""),
                "channel": info.get("channel", ""),
                "progress_ago": "（还没写过 progress）",
            })

    return {
        "ts": time.time(),
        "now": datetime.now().strftime("%H:%M:%S"),
        "lead": state.get("lead", {}),
        "notes": state.get("notes", []),
        "sessions": ordered,
        "config": _config_view(),
        "files": _file_ages(),
        "board": [ln for ln in board.splitlines() if ln.startswith("| **")][:12],
    }


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>mashiro · 分支进度</title>
<style>
  :root{--bg:#0f1115;--card:#171a21;--line:#262b35;--fg:#e6e8ee;--dim:#8b93a7;
        --ok:#3ddc97;--warn:#ffcc66;--bad:#ff6b6b;--accent:#6aa9ff;}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--fg);
       font:14px/1.55 "Segoe UI",-apple-system,"Microsoft YaHei",sans-serif}
  header{padding:14px 20px;border-bottom:1px solid var(--line);display:flex;
         gap:16px;align-items:baseline;flex-wrap:wrap;position:sticky;top:0;
         background:var(--bg);z-index:5}
  h1{font-size:16px;margin:0;font-weight:600}
  .muted{color:var(--dim);font-size:12px}
  #clock{color:var(--accent);font-variant-numeric:tabular-nums}
  main{padding:16px 20px 60px;max-width:1180px}
  .grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(430px,1fr))}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
  .card h2{margin:0 0 8px;font-size:15px;display:flex;gap:8px;align-items:baseline;
           flex-wrap:wrap}
  .tag{font-size:11px;padding:1px 7px;border-radius:99px;border:1px solid var(--line);
       color:var(--dim)}
  .ok{color:var(--ok)} .warn{color:var(--warn)} .bad{color:var(--bad)}
  pre{white-space:pre-wrap;word-break:break-word;background:#0c0e13;border:1px solid var(--line);
      border-radius:8px;padding:10px;margin:8px 0 0;font:12px/1.5 ui-monospace,Consolas,monospace;
      color:#c9d2e3;max-height:260px;overflow:auto}
  table{border-collapse:collapse;width:100%;font-size:12.5px}
  td,th{padding:4px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
  th{color:var(--dim);font-weight:500}
  li{margin:2px 0}
  .pill{display:inline-block;min-width:8px;height:8px;border-radius:99px;margin-right:6px}
</style></head>
<body>
<header>
  <h1>mashiro · 分支进度</h1>
  <span class="muted">每 2 秒自动刷新 · <span id="clock">--:--:--</span></span>
  <span class="muted" id="lead"></span>
</header>
<main>
  <div class="grid" id="sessions"></div>
  <div class="card" style="margin-top:14px">
    <h2>最近被修改的代码 <span class="muted" id="files-note"></span></h2>
    <table id="files"></table>
  </div>
  <div class="card" style="margin-top:14px">
    <h2>配置</h2><div id="config"></div>
  </div>
</main>
<script>
const esc = s => (s??"").replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const cls = s => /完成|通过|验收|done|ok/i.test(s) ? 'ok'
             : /卡|阻塞|blocked|缺|等/i.test(s) ? 'bad'
             : /进行|运行|跑/i.test(s) ? 'warn' : '';

async function tick(){
  try{
    const r = await fetch('/api/state', {cache:'no-store'});
    const d = await r.json();
    document.getElementById('clock').textContent = d.now;
    const lead = d.lead || {};
    document.getElementById('lead').textContent =
      lead.status ? `首脑：${lead.status}${lead.doing ? ' · ' + lead.doing : ''}` : '';

    document.getElementById('sessions').innerHTML = (d.sessions||[]).map(s => {
      const st = s.status || '—';
      const sections = s.sections || {};
      const secRows = Object.entries(sections).map(([k,v]) =>
        `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join('');
      return `<div class="card">
        <h2><span class="pill" style="background:${
          /🟢|完成|通过/.test(st) ? 'var(--ok)' :
          /🟡|进行/.test(st) ? 'var(--warn)' : 'var(--dim)'}"></span>
          ${esc(s.id)} <span class="tag ${cls(st)}">${esc(st)}</span>
          ${s.channel ? `<span class="tag">${esc(s.channel)}</span>` : ''}
        </h2>
        ${s.doing ? `<div style="color:var(--accent)">${esc(s.doing)}</div>` : ''}
        <div class="muted">progress 更新：${esc(s.progress_ago||'—')}
          ${s.directive_ago ? ` · 指示更新：${esc(s.directive_ago)}` : ''}
          ${s.directive_latest ? ` · 最新 ${esc(s.directive_latest)}` : ''}</div>
        ${s.directive_title ? `<div class="muted">${esc(s.directive_title)}</div>` : ''}
        ${secRows ? `<table style="margin-top:8px">${secRows}</table>` : ''}
        ${s.excerpt ? `<pre>${esc(s.excerpt)}</pre>` : '<div class="muted">（还没有 progress 文件）</div>'}
      </div>`;
    }).join('') || '<div class="card muted">没有会话文件</div>';

    document.getElementById('files').innerHTML =
      '<tr><th>文件</th><th>改于</th><th>KB</th></tr>' +
      (d.files||[]).map(f => `<tr><td>${esc(f.path)}</td>
        <td class="muted">${new Date(f.mtime*1000).toLocaleTimeString()}</td>
        <td class="muted">${f.kb}</td></tr>`).join('');

    const c = d.config||{};
    document.getElementById('config').innerHTML = c.error
      ? `<span class="bad">${esc(c.error)}</span>`
      : `<table>
          <tr><th>角色 / 服装</th><td>${esc(c.character)} / ${esc(c.costume)}</td></tr>
          <tr><th>模型目录</th><td>${esc(c.models_dir)}</td></tr>
          <tr><th>用户身份</th><td>${esc(c.user_name)}</td></tr>
          <tr><th>LLM</th><td>${esc(c.llm_model)}</td></tr>
          <tr><th>GSV</th><td>${esc(c.gsv)}</td></tr>
        </table>`;
  }catch(e){
    document.getElementById('clock').textContent = '连接断开：' + e.message;
  }
}
tick(); setInterval(tick, 2000);
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "MashiroLive/1.0"

    def do_GET(self) -> None:                                   # noqa: N802
        if self.path.startswith("/api/state"):
            payload = json.dumps(collect(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path in ("/", "/index.html"):
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, fmt: str, *args: Any) -> None:         # 静音访问日志
        return


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="mashiro 实时进度看板（只读）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8788)
    args = ap.parse_args(argv)

    mimetypes.add_type("application/json", ".json")
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"LIVE URL http://{args.host}:{args.port}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
