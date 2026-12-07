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
import ctypes
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def _bootstrap_root() -> Path:
    """源码=仓库根；PyInstaller onedir=exe 所在目录（外部资源/配置/_data 都在这里）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


APP_ROOT = _bootstrap_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import bus as busmod                              # noqa: E402
from shared.config import ConfigManager                       # noqa: E402
from shared.single_instance import SingleInstance, single_instance_enabled  # noqa: E402
from host import action_log                                   # noqa: E402
from host.logging_setup import setup_logging                  # noqa: E402

log = logging.getLogger("host")

#: 便携版首次配置向导（由 PyInstaller 一起打包，和 host exe 同级）
SETUP_EXE_NAME = "MashiroPetSetup.exe"


def _show_message(text: str, title: str = "MashiroPet") -> None:
    """无控制台（windowed exe）时也能让用户看到提示。"""
    if os.name != "nt":                                      # pragma: no cover
        print(f"[{title}] {text}", file=sys.stderr)
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, str(text), str(title), 0x40)
    except Exception:                                        # noqa: BLE001 - 提示失败不影响退出
        print(f"[{title}] {text}", file=sys.stderr)


def _maybe_start_first_run_setup(cfg: ConfigManager) -> None:
    """便携版首次启动且没有 API key → 拉起配置向导（用户填完重启应用即可）。"""
    if not getattr(sys, "frozen", False):
        return
    try:
        if str(cfg.get("brain.api_key", "") or "").strip():
            return
    except Exception:                                        # noqa: BLE001
        return
    setup = APP_ROOT / SETUP_EXE_NAME
    if not setup.is_file():
        return
    try:
        subprocess.Popen([str(setup)], cwd=str(APP_ROOT))    # noqa: S603
        log.info("[host] 首次运行：已拉起配置向导 %s", setup)
    except Exception:                                        # noqa: BLE001
        log.warning("[host] 配置向导启动失败：%s", setup)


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
    guard: SingleInstance | None = None
    if single_instance_enabled():
        guard = SingleInstance()
        if not guard.acquire():
            _show_message(
                "MashiroPet 已经在运行了。\n\n"
                "请先退出已有实例（托盘图标右键 → 退出，或桌宠右键 → 退出），再启动本程序。",
                "MashiroPet",
            )
            return 3
    try:
        return _main_after_guard(args)
    finally:
        if guard is not None:
            guard.release()


def _app_version() -> str:
    """应用版本号（``shared/version.py``；读不到返回空串，绝不因为版本号拦启动）。"""
    try:
        from shared.version import __version__

        return str(__version__)
    except Exception:                                        # noqa: BLE001
        return ""


#: argv 里「长得像长选项」的 token（``--port`` / ``--no-tts``）。
#: 只收 ASCII 名字：聊天正文（``"-你好"`` / ``"--随便说说"``）不会命中。
_FLAG_RE = re.compile(r"^--[A-Za-z][A-Za-z0-9-]*$")


def _journal_flags(argv: list[str] | None = None) -> list[str]:
    """argv 里**非敏感**的部分：只保留 ``--flag`` 名字，**值一律不落盘**。

    ``--once`` 的值是用户输入的一句话（聊天正文）、``--token`` 是密钥，
    两者都不能进用户操作日志；``--port`` / ``--db`` 之类的本机路径值也一并省掉。
    只认 ASCII 长选项，避免把「以 - 开头的聊天正文」误当开关。
    """
    values = list(sys.argv[1:] if argv is None else argv)
    return [str(item) for item in values if _FLAG_RE.match(str(item))]


def _main_after_guard(args: argparse.Namespace) -> int:
    # S6e / task-1：日志由 host 进程内 FileHandler 直写 UTF-8 到
    # ``_data/logs/run-YYYYMMDD-HHMMSS.log``（run.cmd 不再做 PowerShell 重定向：
    # 那套会把中文错码成 UTF-16LE/CP936 并把长行折到 119/120 字符）。
    # ``--ui`` 产品形态不镜像到控制台：控制台拖选会阻塞写 → 冻结 Qt。
    log_path = setup_logging(args.log_level, console=not args.ui)
    log.info("[host] 日志文件：%s", log_path if log_path else "（目录不可写，仅控制台）")
    if args.ui:
        _maybe_start_first_run_setup(ConfigManager())

    # 用户操作日志（host/action_log.py）：只记 pid/版本/模式/开关名，**不记参数值**
    # （``--once`` 的正文、``--token`` 的密钥、本机路径都不进日志）。
    mode = "ui" if args.ui else "headless"
    version = _app_version()
    started = time.monotonic()
    action_log.record("app.start", pid=os.getpid(), version=version, mode=mode,
                      argc=max(0, len(sys.argv) - 1), flags=_journal_flags())
    code = 0
    try:
        if args.ui:
            try:
                code = _run_ui(args)
            except KeyboardInterrupt:
                code = 130
        else:
            try:
                app = _make_app(args)
            except Exception:                                # noqa: BLE001
                log.exception("装配层初始化失败")
                code = 1
            else:
                try:
                    code = int(asyncio.run(app.run()))       # type: ignore[attr-defined]
                except KeyboardInterrupt:
                    code = 130
    finally:
        # 退出也要留痕（用户反馈「它自己关了」时能对出退出码/运行时长）。
        action_log.record("app.exit", pid=os.getpid(), version=version, mode=mode,
                          exit_code=int(code),
                          duration_s=round(time.monotonic() - started, 1))
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
