"""D-037 气泡自证：锚到顶层窗口、可拖动偏移、双击复位（**不弹真窗口**）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_bubble_s2.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


class _Event:
    """最小假事件（只要 accept/ignore + button/pos）。"""

    def __init__(self, button=None) -> None:
        self._button = button
        self.accepted = False

    def button(self):
        from PySide6.QtCore import Qt

        return self._button if self._button is not None else Qt.MouseButton.LeftButton

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)

    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication, QWidget

    from pet.bubble import ANCHOR_GAP, BubbleWindow

    app = QApplication.instance() or QApplication([])

    # ---- ① 锚到**顶层窗口**：frameGeometry 是全局坐标 ----
    anchor = QWidget()
    anchor.setWindowFlags(anchor.windowFlags() | 0x00000800)  # Window（顶层）
    anchor.setGeometry(600, 700, 120, 240)
    anchor.show()
    bubble = BubbleWindow(anchor)
    bubble._text = "测试气泡"
    bubble._resize_to_text()
    bubble._reposition()
    geo = anchor.frameGeometry()
    width, height = bubble.width(), bubble.height()
    default_x = geo.center().x() - width // 2
    default_y = geo.top() - height - ANCHOR_GAP
    check("顶层锚点 x", bubble.x(), default_x)
    check("顶层锚点 y", bubble.y(), default_y)
    print(f"①顶层锚点: bubble=({bubble.x()},{bubble.y()}) 期望=({default_x},{default_y}) 窗口={geo}")

    # ---- ② 带偏移：默认 + offset ----
    bubble.set_offset(30, -20, notify=False)
    check("带偏移 x", bubble.x(), default_x + 30)
    check("带偏移 y", bubble.y(), default_y - 20)
    print(f"②带偏移: bubble=({bubble.x()},{bubble.y()}) offset={bubble.offset}")

    # ---- ③ 双击复位 [0,0] ----
    bubble.mouseDoubleClickEvent(_Event())
    check("双击复位 offset", bubble.offset, [0, 0])
    check("双击复位后位置", (bubble.x(), bubble.y()), (default_x, default_y))
    print("③双击复位: offset=[0,0] 位置回到默认锚点")

    # ---- ④ 拖动：全局坐标累计（注入假 dpr，验证不含物理像素换算）----
    import pet.bubble as bubble_mod

    class _FakeCursor:
        point = QPoint(1000, 1000)

        @classmethod
        def pos(cls):                                  # noqa: N805
            return cls.point

    original_cursor = bubble_mod.QCursor
    bubble_mod.QCursor = _FakeCursor
    try:
        import pet.window as window_mod

        original_window_cursor = window_mod.QCursor
        window_mod.QCursor = _FakeCursor
        try:
            bubble.set_offset(0, 0, notify=False)
            start = QPoint(bubble.x(), bubble.y())
            bubble.mousePressEvent(_Event())
            # 光标在**逻辑**全局坐标里移动 +60/+40（150% 缩放也是这个逻辑量）
            _FakeCursor.point = QPoint(1060, 1040)
            bubble.mouseMoveEvent(_Event())
            check("拖动位移", (bubble.x() - start.x(), bubble.y() - start.y()), (60, 40))
            print(f"④拖动: 光标 +60/+40 → 窗口 +{bubble.x() - start.x()}/+{bubble.y() - start.y()}")

            # 松手 → 偏移 = 当前位置 − 默认锚点
            bubble.mouseReleaseEvent(_Event())
            default2 = bubble._default_anchor_pos()
            check("松手后 offset", bubble.offset,
                  [bubble.x() - default2[0], bubble.y() - default2[1]])
            print(f"   松手后 offset={bubble.offset}（默认锚点 {default2}）")
        finally:
            window_mod.QCursor = original_window_cursor
    finally:
        bubble_mod.QCursor = original_cursor

    # ---- ⑤ 兼容旧用法：锚是渲染子控件 → 必须用 mapToGlobal（D-037 ① 的根因）----
    parent = QWidget()
    parent.setGeometry(1000, 800, 400, 500)
    parent.show()
    child = QWidget(parent)
    child.setGeometry(-48, -213, 400, 500)             # D-030 之后画布在窗口里的负偏移
    child_bubble = BubbleWindow(child)
    child_bubble._text = "兼容"
    child_bubble._resize_to_text()
    child_bubble._reposition()
    expected_frame = QRect(child.mapToGlobal(QPoint(0, 0)), child.size())
    check("子控件锚点映射", child_bubble._anchor_frame(), expected_frame)
    expected_y = expected_frame.top() - child_bubble.height() - ANCHOR_GAP
    check("子控件锚点不会跑到屏幕左上角", child_bubble.y(), max(4, expected_y))
    print(f"⑤子控件兼容: anchor_frame={expected_frame} bubble.y={child_bubble.y()}"
          f"（修复前会是负坐标→被夹到 4）")

    child_bubble.close()
    bubble.close()
    child.close()
    parent.close()
    anchor.close()
    app.processEvents()
    del app

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("bubble self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
