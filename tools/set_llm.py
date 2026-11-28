"""填 LLM 配置并**现场验证**：key 走终端隐藏输入，不进聊天记录、不进命令历史。

用法::

    # 交互式（推荐）：逐项问，key 不回显
    .venv\\Scripts\\python.exe tools/set_llm.py

    # 只验证当前配置能不能跑通（不写文件）
    .venv\\Scripts\\python.exe tools/set_llm.py --check

    # 非交互（base/model 可以写在命令里，key 仍然问你要）
    ... tools/set_llm.py --base-url https://api.deepseek.com/v1 --model deepseek-chat --aux-model deepseek-chat

写入位置：`app/config.json` 的 `brain.*`（经 `ConfigManager`，原子写 + 文件锁）。
优先级提醒：环境变量 `BANDORIPET_LLM_{BASE_URL,API_KEY,MODEL}` / `DEEPSEEK_API_KEY`
**高于** config.json —— 如果你 shell 里已经设了旧值，会盖掉这里写的，本工具会提示。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                      # noqa: E402

ENV_KEYS = ("BANDORIPET_LLM_BASE_URL", "BANDORIPET_LLM_API_KEY",
            "BANDORIPET_LLM_MODEL", "DEEPSEEK_API_KEY")


def _setup_console() -> None:
    """zh-CN Windows 的控制台是 GBK：非 ASCII 符号会直接抛 UnicodeEncodeError。

    两道保险：① 尽量把 stdout 切到 UTF-8；② 本脚本的标记一律用 ASCII（[OK]/[FAIL]/[!]）。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
        except Exception:                                            # noqa: BLE001
            pass


def mask(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return "(空)"
    if len(v) <= 12:
        return v[:3] + "…"
    return f"{v[:6]}…{v[-4:]}  (len={len(v)})"


def _ask(label: str, current: str, secret: bool = False) -> str:
    shown = mask(current) if secret else (current or "(空)")
    prompt = f"{label} [{shown}]: "
    while True:
        raw = getpass.getpass(prompt) if secret else input(prompt)
        if not raw.strip() and not secret:
            return current
        value = _clean_key(raw) if secret else raw.strip()
        # 防呆 1：非密钥字段里出现密钥形态 → 拒收（真发生过把 key 填进 provider 的事故）
        if not secret and _looks_like_secret(value):
            print(f"  [!] 这个字段（{label}）不该填 key —— 你贴的像密钥。")
            print("      key 请填在最后一项 api_key（隐藏输入）。重新输入本项：")
            continue
        # 防呆 2：密钥字段做格式体检（长度/前缀）——真发生过"多贴一段"导致 144 字符 → 401
        if secret:
            why = _key_sanity(value)
            if why:
                print(f"  [!] {why}")
                print("      重新粘贴一次（只粘 sk- 开头那一整串，别带引号/换行）。Ctrl+C 可放弃。")
                continue
        return value


def _looks_like_secret(value: str) -> bool:
    v = (value or "").strip()
    if not v:
        return False
    if v.startswith(("sk-", "sk_", "Bearer ")):
        return True
    # 长且无空格 / 无 URL 形态 = 可疑
    return len(v) >= 24 and " " not in v and "://" not in v and "/" not in v


def _clean_key(raw: str) -> str:
    """去掉粘贴时常见的脏东西：引号、空白、换行。"""
    return raw.strip().strip('"').strip("'").replace("\r", "").replace("\n", "").replace(" ", "")


def _key_sanity(key: str) -> str:
    """返回空串 = 看起来正常；否则返回给用户看的原因。

    2026-11 真实事故两起：① key 被贴进 ``provider`` 字段；② 多贴一段 → 144 字符 → HTTP 401。
    DeepSeek 的 key 形如 ``sk-`` + 32 位（共 35 字符）。
    """
    if not key:
        return "没有输入"
    if not key.startswith("sk-"):
        return "DeepSeek 的 key 以 sk- 开头；你贴的这段不像 key"
    if len(key) < 20:
        return f"太短（{len(key)} 字符），可能没贴全"
    if len(key) > 80:
        return (f"太长（{len(key)} 字符）——DeepSeek 一般是 35 字符（sk- + 32 位）。"
                "你可能多贴了一段别的内容")
    return ""


def _warn_env() -> None:
    hits = [(k, os.environ[k]) for k in ENV_KEYS if os.environ.get(k)]
    if not hits:
        return
    print("\n[!] 检测到环境变量（它们**优先于** config.json，会覆盖你刚填的值）：")
    for k, v in hits:
        print(f"    {k} = {mask(v) if 'KEY' in k else v}")
    print("    要么在本工具里填成一样的，要么先清掉这些变量。")


def _probe(base_url: str, api_key: str, model: str, timeout: float = 30.0) -> int:
    """最小代价验证：请求 1 个 token。返回 0 = 通。"""
    base = (base_url or "").rstrip("/")
    if not base:
        print("[FAIL] brain.base_url 为空")
        return 2
    if not api_key:
        print("[FAIL] brain.api_key 为空")
        return 2
    if not model:
        print("[FAIL] brain.model 为空")
        return 2
    url = base + ("/chat/completions" if not base.endswith(("chat/completions", "responses")) else "")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })
    print(f"\n→ POST {url}\n  model={model}  key={mask(api_key)}")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read(4000).decode("utf-8", "replace")
            ms = (time.monotonic() - started) * 1000
            print(f"[OK] HTTP {resp.status}  首字节 {ms:.0f} ms")
            try:
                data = json.loads(payload)
                usage = data.get("usage") or {}
                choice = (data.get("choices") or [{}])[0]
                text = (choice.get("message") or {}).get("content", "")
                print(f"  model 回显: {data.get('model')}")
                print(f"  usage: {usage or '（无）'}")
                print(f"  回复: {text!r}")
            except json.JSONDecodeError:
                print(f"  原始响应前 200 字: {payload[:200]}")
            return 0
    except urllib.error.HTTPError as exc:
        ms = (time.monotonic() - started) * 1000
        detail = exc.read(600).decode("utf-8", "replace") if hasattr(exc, "read") else ""
        print(f"[FAIL] HTTP {exc.code} ({ms:.0f} ms): {detail[:400]}")
        if exc.code in (401, 403):
            print("  → key 无效或没权限")
        elif exc.code == 404:
            print("  → 路径不对：base_url 一般要带 /v1，或模型名不存在")
        elif exc.code == 402:
            print("  → 余额不足")
        return 1
    except Exception as exc:                                  # noqa: BLE001
        ms = (time.monotonic() - started) * 1000
        print(f"[FAIL] 连不上 ({ms:.0f} ms): {type(exc).__name__}: {exc}")
        print("  → 检查 base_url / 代理 / 网络")
        return 1


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    ap = argparse.ArgumentParser(description="填并验证 LLM 配置（key 隐藏输入）")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--aux-model", default="")
    ap.add_argument("--provider", default="")
    ap.add_argument("--check", action="store_true", help="只验证，不写配置")
    args = ap.parse_args(argv)

    cfg = ConfigManager()
    cur = {
        "provider": str(cfg.get("brain.provider", "") or ""),
        "base_url": str(cfg.get("brain.base_url", "") or ""),
        "api_key": str(cfg.get("brain.api_key", "") or ""),
        "model": str(cfg.get("brain.model", "") or ""),
        "aux_model": str(cfg.get("brain.aux_model", "") or ""),
    }

    if not args.check:
        print(f"配置文件: {getattr(cfg, 'path', 'config.json')}")
        print("直接回车 = 保留当前值；输入 - = 清空。\n")
        _warn_env()
        print()
        values = {
            "provider": args.provider or _ask("provider（deepseek/openai/custom）", cur["provider"]),
            "base_url": args.base_url or _ask("base_url（例 https://api.deepseek.com/v1）", cur["base_url"]),
            "model": args.model or _ask("model（对话模型）", cur["model"]),
            "aux_model": args.aux_model or _ask("aux_model（提炼/翻译用小模型，空=同 model）", cur["aux_model"]),
            "api_key": _ask("api_key（不回显，不回写命令历史）", cur["api_key"], secret=True),
        }
        values = {k: ("" if v == "-" else v) for k, v in values.items()}
        if not values["aux_model"]:
            values["aux_model"] = values["model"]

        for key, value in values.items():
            cfg.set(f"brain.{key}", value)
        print("\n[OK] 已写入 config.json（原子写）")
        for key, value in values.items():
            print(f"  brain.{key:10} = {mask(value) if key == 'api_key' else value!r}")
        cur = values
    else:
        _warn_env()
        # --check 必须按**运行期真实优先级**取值（环境变量 > config.json），
        # 否则会误报「brain.base_url 为空」——而实际跑的客户端是读环境变量的。
        cur = {
            "provider": cur["provider"],
            "base_url": os.environ.get("BANDORIPET_LLM_BASE_URL") or cur["base_url"],
            "api_key": (os.environ.get("BANDORIPET_LLM_API_KEY")
                        or os.environ.get("DEEPSEEK_API_KEY")
                        or cur["api_key"]),
            "model": os.environ.get("BANDORIPET_LLM_MODEL") or cur["model"],
            "aux_model": cur["aux_model"],
        }

    return _probe(cur["base_url"], cur["api_key"], cur["model"])


if __name__ == "__main__":
    raise SystemExit(main())
