# -*- coding: utf-8 -*-
"""host 进程入口（S6：真能对话 + Qt 界面）。

本文件刻意保持很薄：解析参数 → 装日志 → 二选一把控制权交出去：

* **无 ``--ui``**（默认）：:class:`host.integrate.Integration`（终端 / 总线 / 自证模式）
* **``--ui``**：:func:`host.ui.app.run_ui`（Qt 托盘 + 聊天窗 + asyncio 桥）

跑法::

    python -m host.main                                     # 总线模式（只起 bus + 喂 pet，M0 兼容）
    python -m host.main --ui --spawn-pet                     # ★ 产品形态：托盘 + 聊天窗（打字框）
    python -m host.main --ui --spawn-pet --voice             # ★ 产品形态 + 语音输入（「小真白」唤醒）
    python -m host.main --spawn-pet --chat                   # 命令行对话（文字；输入新消息会打断）
    python -m host.main --spawn-pet --chat --once "今天好累"  # 跑一轮就退出（自证用）
    python -m host.main --spawn-pet --demo --seconds 6       # M0 冒烟：pet 上线自动发气泡+动作

三条降级路径（都不崩、不阻塞对话）：

* **GSV / TTS 没起** → 自动「只出文字」；
* **pet 没上来 / 中途掉线** → 气泡等出站消息丢弃计数，对话照常；
* **系统托盘不可用** → 聊天窗照常可用（菜单保留，只少了托盘图标）。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import bus as busmod                              # noqa: E402
from shared.config import ConfigManager                       # noqa: E402
from host.logging_setup import setup_logging                  # noqa: E402

log = logging.getLogger("host")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    cfg = ConfigManager()
    p = argparse.ArgumentParser(
        description="BandoriPet host（S6 集成：pet + brain + voice + Qt 界面）")
    # -- 总线 ---------------------------------------------------------------
    p.add_argument("--port", type=int, default=int(cfg.get("bus.port", 38480)))
    p.add_argument("--token", default=str(cfg.get("bus.token", busmod.DEFAULT_TOKEN)))
    # -- pet ----------------------------------------------------------------
    p.add_argument("--spawn-pet", action="store_true", help="顺便拉起一个 pet 子进程")
    p.add_argument("--demo", action="store_true", help="pet 上线后自动发一条气泡+动作（M0 冒烟）")
    p.add_argument("--character", default=str(cfg.get("models.active_character", "mashiro")))
    p.add_argument("--costume", default=str(cfg.get("models.active_costume", "")))
    p.add_argument("--models-dir", default=str(cfg.get("models.models_dir", "")))
    p.add_argument("--pet-timeout", type=float, default=25.0,
                   help="等 pet.ready 的超时秒数（超时后按「无宠物/纯文字」继续）")
    # -- 界面（task-5 / D-005）----------------------------------------------
    p.add_argument("--ui", action="store_true",
                   help="启动 Qt 界面：托盘 + 聊天窗（打字框）；与 --chat/--once 互斥")
    p.add_argument("--ui-selfcheck", action="store_true",
                   help="自证用（隐含 --ui）：自动走一遍托盘静音/宠物隐显/聊天提交/关窗/托盘退出")
    # -- 对话（无 --ui 时）---------------------------------------------------
    p.add_argument("--chat", action="store_true",
                   help="命令行交互（stdin）；说话时输入新消息会打断当前回合")
    p.add_argument("--once", default="", metavar="TEXT",
                   help="只跑一轮就退出（自证用）；与 --chat 同时给时 --once 优先")
    p.add_argument("--voice", action="store_true",
                   help="接入 S3a 常听（只有 FinalTranscript 触发对话）")
    p.add_argument("--no-tts", action="store_true",
                   help="不出声（只出文字）；GSV 没起时会自动走这条降级路径")
    p.add_argument("--interrupt-after", type=float, default=0.0, metavar="SEC",
                   help="自证用：出声后 N 秒模拟「新输入」打断，贴 300ms 静音证据")
    p.add_argument("--db", default="", help="SQLite 路径（默认 app/data/mashiro.db）")
    # -- 其它 ----------------------------------------------------------------
    p.add_argument("--seconds", type=float, default=0.0,
                   help="跑 N 秒后自动退出（冒烟测试用；--ui 下到点后 Qt 也会自己关）")
    p.add_argument("--log-level", default=str(cfg.get("app.log_level", "INFO")))
    return p.parse_args(argv)


def _make_app(args: argparse.Namespace) -> object:
    from host.integrate import Integration

    return Integration(
        ConfigManager(),
        character=args.character,
        costume=args.costume,
        models_dir=args.models_dir,
        port=args.port,
        token=args.token,
        spawn_pet=args.spawn_pet,
        demo=args.demo,
        chat=args.chat,
        voice=args.voice,
        once=args.once,
        seconds=args.seconds,
        interrupt_after=args.interrupt_after,
        pet_timeout=args.pet_timeout,
        no_tts=args.no_tts,
        db_path=args.db,
    )


def _run_ui(args: argparse.Namespace) -> int:
    if args.chat or args.once:
        log.error("--ui 与 --chat/--once 互斥：界面模式直接用聊天窗输入；"
                  "要跑自证单轮请去掉 --ui。")
        return 2
    try:
        from host.ui.app import run_ui
    except Exception:                                          # noqa: BLE001
        log.exception("Qt 界面启动失败（PySide6 不可用？）→ 可去掉 --ui 用 --chat 继续")
        return 1
    return int(run_ui(ConfigManager(), args))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.ui_selfcheck:
        args.ui = True
    # S6e / task-1：日志由 host 进程内 FileHandler 直写 UTF-8 到
    # ``_data/logs/run-YYYYMMDD-HHMMSS.log``（run.cmd 不再做 PowerShell 重定向：
    # 那套会把中文错码成 UTF-16LE/CP936 并把长行折到 119/120 字符）。
    # ``--ui`` 产品形态不镜像到控制台：控制台拖选会阻塞写 → 冻结 Qt。
    log_path = setup_logging(args.log_level, console=not args.ui)
    log.info("[host] 日志文件：%s", log_path if log_path else "（目录不可写，仅控制台）")
    if args.ui:
        try:
            return _run_ui(args)
        except KeyboardInterrupt:
            return 130
    try:
        app = _make_app(args)
    except Exception:                                          # noqa: BLE001
        log.exception("装配层初始化失败")
        return 1
    try:
        return int(asyncio.run(app.run()))                     # type: ignore[attr-defined]
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
