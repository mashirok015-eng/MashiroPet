"""S4 的命令行聊天入口（开发期用；界面归 S6 的 ``host/ui/``）。

::

    cd app
    # 1) 先填配置（或给环境变量）
    #    brain.base_url = https://api.deepseek.com/v1
    #    brain.model    = deepseek-flash
    #    brain.api_key  = sk-…
    python -m host.brain.cli --once "今天好累"
    python -m host.brain.cli                       # 交互式

配置优先级：环境变量 ``BANDORIPET_LLM_{BASE_URL,API_KEY,MODEL}`` > ``config.json`` 的 ``brain.*``。
每轮会打印一行统计（首字 / 总耗时 / in-hit-out / 动作 / outcome），
看着这行就能判断「前缀缓存有没有吃到、人设有没有崩、动作标签有没有乱来」。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any, Optional

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                            # noqa: E402

from host.brain.facade import Brain                                # noqa: E402
from host.brain.types import UserTurn                              # noqa: E402

log = logging.getLogger("brain.cli")

EXIT_WORDS = {"exit", "quit", "/exit", "/quit", "再见"}


def _stats_line(done: dict) -> str:
    usage = done.get("usage") or {}
    return "[首字 %sms 总 %sms | in=%s hit=%s out=%s | 动作 %s | %s]" % (
        done.get("first_text_ms") or "-",
        done.get("latency_ms") or "-",
        usage.get("prompt_tokens") or "-",
        usage.get("prompt_cache_hit_tokens") or "-",
        usage.get("completion_tokens") or "-",
        done.get("actions") or "[]",
        done.get("outcome"),
    )


async def run_once(brain: Brain, text: str, *, show_thinking: bool = False) -> int:
    done: Optional[dict] = None
    wrote = False
    async for delta in brain.handle_turn(UserTurn(text=text, source="text")):
        if delta.kind == "text":
            sys.stdout.write(delta.text)
            sys.stdout.flush()
            wrote = True
        elif delta.kind == "thinking" and show_thinking:
            sys.stderr.write("\n[思考] %s" % delta.text)
        elif delta.kind == "action":
            sys.stderr.write("\n[动作] %s" % delta.tag)
        elif delta.kind == "error":
            sys.stderr.write("\n[错误] %s" % delta.text)
        elif delta.kind == "done":
            done = delta.data
    if wrote:
        sys.stdout.write("\n")
    if done:
        print(_stats_line(done))
        if done.get("error"):
            print("[问题] %s" % done["error"])
    return 0


async def repl(brain: Brain, *, show_thinking: bool = False) -> int:
    name = brain.display_name
    print("%s 已就绪（人设 %d 字）。输入 /exit 退出。" % (
        name, len(brain.system_prompt())))
    while True:
        try:
            line = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in EXIT_WORDS:
            return 0
        if line == "/system":
            print(brain.system_prompt())
            continue
        if line == "/vocab":
            vocab = brain.vocabulary()
            print("动作标签 %d 个（%s）：%s" % (len(vocab.tags), vocab.source, "、".join(vocab.tags)))
            continue
        if line == "/usage":
            print(brain.usage_summary())
            continue
        sys.stdout.write("%s> " % name)
        await run_once(brain, line, show_thinking=show_thinking)


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="S4 大脑命令行聊天（开发期）")
    parser.add_argument("--once", default="", help="只跑一句就退出")
    parser.add_argument("--character", default="", help="角色 id（默认取配置 models.active_character）")
    parser.add_argument("--db", default="", help="SQLite 路径（默认 app/data/mashiro.db）")
    parser.add_argument("--show-thinking", action="store_true", help="把思考内容打到 stderr")
    parser.add_argument("--log-level", default="WARNING")
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.WARNING),
        format="%(levelname)-7s %(name)-14s %(message)s",
    )
    cfg = ConfigManager()
    brain = Brain.from_config(
        cfg,
        character=args.character or None,
        db_path=args.db or None,
    )
    try:
        if args.once:
            return asyncio.run(run_once(brain, args.once, show_thinking=args.show_thinking))
        return asyncio.run(repl(brain, show_thinking=args.show_thinking))
    finally:
        brain.close()


if __name__ == "__main__":
    raise SystemExit(main())
