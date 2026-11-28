# -*- coding: utf-8 -*-
"""D-061 回归：记忆库窗「用户动作路径必须前置/可见」与静默路径属性。

背景（真机 2026-11-20 13:45）：右键「记忆库…」→ host 日志显示窗口**已构造并 show**，
但用户看不到界面 —— 旧实现按 design §2.1「不抢前台」只 ``show/raise_`` +
``WA_ShowWithoutActivating``，Windows 前台锁下窗口停在其它窗口后面/下面。

修复：
* ``open_memory_window(..., activate=True)``（默认）→ 不设 WA_ShowWithoutActivating，
  ``show/showNormal/raise_/activateWindow`` 全套；app 层再补 AttachThreadInput+SetForegroundWindow；
* ``activate=False`` → 保留静默语义（WA_ShowWithoutActivating）；
* ``_ensure_on_screen()``：窗口若整个在屏幕外则居中回主屏。

全部 offscreen，不弹真窗；不需要 DB。
跑法::

    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_memory_window_foreground_s4m.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Qt 必须先设 offscreen（与 test_memory_ui_s4m / test_ui_s6 同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtCore import Qt                                          # noqa: E402
from PySide6.QtWidgets import QApplication                             # noqa: E402

RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_activate_path_visible_and_switchable() -> None:
    from host.ui.memory import open_memory_window

    _app()
    win = None
    try:
        win = open_memory_window("仓田真白", activate=True)
        attr = bool(win.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        check("activate_窗口可见", win.isVisible(), f"visible={win.isVisible()}")
        check("activate_不设_ShowWithoutActivating", attr is False,
              f"WA_ShowWithoutActivating={attr}")
        frame = win.frameGeometry()
        check("activate_frame_非空", frame.width() > 0 and frame.height() > 0, f"frame={frame}")
        screens = QApplication.screens()
        inside = any(s.availableGeometry().intersects(frame) for s in screens)
        check("activate_窗口与屏幕相交（不会整个在屏幕外）", inside,
              f"frame={frame} screens={[s.availableGeometry() for s in screens]}")
    finally:
        if win is not None:
            win.hide()


def test_silent_path_keeps_switch() -> None:
    from host.ui.memory import open_memory_window

    _app()
    win = None
    try:
        win = open_memory_window("仓田真白", activate=False)
        attr = bool(win.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        check("silent_保留_ShowWithoutActivating", attr is True,
              f"WA_ShowWithoutActivating={attr}")
        check("silent_仍可见", win.isVisible(), f"visible={win.isVisible()}")
    finally:
        if win is not None:
            win.hide()


def test_app_wiring_prefers_activate() -> None:
    app_src = (APP_ROOT / "host" / "ui" / "app.py").read_text(encoding="utf-8")
    check("app_open_memory_activate_True",
          "open_memory_window(self._memory_display_name(), parent=self.chat," in app_src
          and "activate=True)" in app_src, "首次打开用 activate=True（显式传参）")
    check("app_已打开_也强制前置",
          "_bring_to_front(dlg" in app_src and "记忆库（已打开）" in app_src,
          "单例已打开分支也调用 _bring_to_front")
    check("app_win32_force_foreground_支持指定_hwnd",
          "def _win32_force_foreground(self, hwnd: int | None = None)" in app_src,
          "前台补偿可指定记忆窗 hwnd（不再只盯聊天窗）")
    mem_src = (APP_ROOT / "host" / "ui" / "memory.py").read_text(encoding="utf-8")
    check("memory_open_window_有_activate_参数",
          "activate: bool = True" in mem_src and "activateWindow()" in mem_src,
          "open_memory_window 默认激活并 activateWindow")
    check("memory_有_on_screen_兜底",
          "def _ensure_on_screen" in mem_src and "availableGeometry()" in mem_src,
          "窗口在屏幕外会居中回主屏")


def main() -> int:
    print("D-061 记忆库窗前置/可见回归（offscreen）")
    print("=" * 78)
    for fn in (
        test_activate_path_visible_and_switchable,
        test_silent_path_keeps_switch,
        test_app_wiring_prefers_activate,
    ):
        fn()
    passed = sum(1 for ok, _n, _d in RESULTS if ok)
    total = len(RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"memory foreground tests: ALL PASS（{total} 项）")
        return 0
    failed = [n for ok, n, _d in RESULTS if not ok]
    print(f"memory foreground tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
