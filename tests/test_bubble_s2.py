"""D-037 气泡自证：锚到顶层窗口、可拖动偏移、双击复位（**不弹真窗口**）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_bubble_s2.py
"""

from __future__ import annotations

import os
import sys
import time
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


def _wrapped_line_count(text, font, width: float) -> int:
    """按段落 + 自动换行数出真实绘制行数（与 `limit_text_lines` 同一套排版规则）。"""
    from PySide6.QtGui import QTextLayout, QTextOption

    total = 0
    for paragraph in str(text or "").split("\n"):
        if not paragraph:
            total += 1
            continue
        layout = QTextLayout(paragraph, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        try:
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(float(width))
                total += 1
        finally:
            layout.endLayout()
    return total


def main() -> int:
    import logging

    # 断言/隐私测试要看日志记录，先不全局关闭 logging；offscreen 下跑，不弹真窗口。
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtWidgets import QApplication, QWidget

    from pet.bubble import (
        ANCHOR_GAP,
        FADE_IN_MS,
        FADE_IN_RISE_PX,
        FADE_MS,
        MAX_LINES,
        MAX_WIDTH,
        PADDING_X,
        BubbleWindow,
        limit_text_lines,
        text_log_fingerprint,
    )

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

    # ---- ⑥ 隐私：日志只记 len + sha256 前 8 位，绝不出现正文 ----
    logger = logging.getLogger("pet.bubble")
    logger.setLevel(logging.INFO)
    records: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record) -> None:                # noqa: ANN001
            try:
                records.append(record.getMessage())
            except Exception:                          # noqa: BLE001
                pass

    handler = _Capture()
    logger.addHandler(handler)
    privacy_bubble = BubbleWindow()
    secret = "隐私台词-不要进日志-ABC123-真白"
    try:
        privacy_bubble.show_text(secret, ttl_ms=60000)
    finally:
        logger.removeHandler(handler)
    joined = " | ".join(records)
    expected_len, expected_hash = text_log_fingerprint(secret)
    check_true("隐私日志有记录", bool(records))
    check_true("隐私日志不含正文", secret not in joined)
    check_true("隐私日志不含正文切片", secret[:8] not in joined)
    check_true("隐私日志含 len(text)", f"len={expected_len}" in joined)
    check_true("隐私日志含 sha256 前 8 位", f"sha256={expected_hash}" in joined)
    print(f"⑥隐私: records={records!r}（正文不可见；len={expected_len} sha256={expected_hash}）")

    # ---- ⑦ 置顶跟随：bubble 端 API + 只读 pet.always_on_top 自动同步 ----
    topmost = Qt.WindowType.WindowStaysOnTopHint
    top_bubble = BubbleWindow()
    check_true("默认置顶 flag", bool(top_bubble.windowFlags() & topmost))
    top_bubble.set_always_on_top(False)
    check("set_always_on_top(False)", top_bubble.always_on_top, False)
    check_true("关闭后 flag 不含置顶", not (top_bubble.windowFlags() & topmost))
    top_bubble.set_always_on_top(True)
    check("set_always_on_top(True)", top_bubble.always_on_top, True)
    check_true("开启后 flag 含置顶", bool(top_bubble.windowFlags() & topmost))
    no_top = BubbleWindow(always_on_top=False)
    check_true("构造时可关闭置顶", not (no_top.windowFlags() & topmost))

    sync_anchor = QWidget()
    sync_anchor.setGeometry(300, 300, 120, 240)
    sync_anchor.show()
    sync_anchor.always_on_top = False
    auto_bubble = BubbleWindow(sync_anchor)
    check_true("自动同步前默认置顶", bool(auto_bubble.windowFlags() & topmost))
    auto_bubble.show_text("跟随置顶", ttl_ms=60000)
    check("show_text 跟随 pet 关闭置顶", auto_bubble.always_on_top, False)
    check_true("跟随关闭后 flag 不含置顶", not (auto_bubble.windowFlags() & topmost))
    sync_anchor.always_on_top = True
    auto_bubble._follow()
    check("跟随 pet 重新开启置顶", auto_bubble.always_on_top, True)
    check_true("跟随开启后 flag 含置顶", bool(auto_bubble.windowFlags() & topmost))
    print("⑦置顶跟随: API 切换 + show_text/_follow 只读同步 pet.always_on_top")

    # ---- ⑧ 最多 6 行：截断 + 省略号 + 不撑爆屏幕 ----
    line_bubble = BubbleWindow()
    long_text = "这是一个很长的回复。" * 80
    line_bubble._text = long_text
    line_bubble._resize_to_text()
    text_width = line_bubble.width() - 2 * PADDING_X
    check("长文被截断", line_bubble.truncated, True)
    check_true("截断以省略号结尾", line_bubble.display_text.endswith("…"))
    check("截断后行数 ≤ MAX_LINES", _wrapped_line_count(
        line_bubble.display_text, line_bubble._font(), text_width) <= MAX_LINES, True)
    check_true("截断文本短于原文", len(line_bubble.display_text) < len(long_text))

    direct, direct_truncated = limit_text_lines(
        long_text, line_bubble._font(), text_width, MAX_LINES)
    check("纯函数同样截断", direct_truncated, True)
    check_true("纯函数省略号", direct.endswith("…"))

    line_bubble._text = "\n".join(f"第{i}行" for i in range(20))
    line_bubble._resize_to_text()
    check("显式 20 行被截断", line_bubble.truncated, True)
    check("显式 20 行绘制 ≤6 行", _wrapped_line_count(
        line_bubble.display_text, line_bubble._font(),
        line_bubble.width() - 2 * PADDING_X) <= MAX_LINES, True)

    line_bubble._text = "x" * 2000                       # 无空格长单词也不能横向撑爆
    line_bubble._resize_to_text()
    check("超长单词被截断", line_bubble.truncated, True)

    screen = app.primaryScreen()
    available = screen.availableGeometry() if screen else QRect(0, 0, 800, 600)
    max_width = min(MAX_WIDTH, max(160, int(available.width() * 0.42)))
    check_true("气泡宽度不超屏幕 42%", line_bubble.width() <= max_width)
    check_true("气泡高度不超可用高一半",
               line_bubble.height() <= max(28, int(available.height() * 0.5)))
    long_size = (line_bubble.width(), line_bubble.height())
    long_truncated = line_bubble.truncated

    line_bubble._text = "你好"
    line_bubble._resize_to_text()
    check("短文本不截断", line_bubble.truncated, False)
    check("短文本原样绘制", line_bubble.display_text, "你好")
    print(f"⑧6行截断: 长文→{long_size[0]}×{long_size[1]}；"
          f"截断={long_truncated}；短文本原样")

    # 流式 append 不逐帧抓屏：只有首次出现 force=True，可见时更新走节流。
    from pet.bubble_contrast import DARK

    class _CountingProbe:
        def __init__(self) -> None:
            self.samples = 0
            self.force_values: list[bool] = []

        def update(self, screen, rect, *, now_ms, current=None, force=False):
            self.samples += 1
            self.force_values.append(bool(force))
            return DARK

    sampling_bubble = BubbleWindow()
    counting = _CountingProbe()
    sampling_bubble._probe = counting
    sampling_bubble.show_text("短句", ttl_ms=60000)
    sampling_bubble.show_text("第二句更长一些，让气泡矩形发生变化。", ttl_ms=60000)
    check("首次出现 force 重采样", counting.force_values[:1], [True])
    check("可见时更新不 force", counting.force_values[1:], [False])
    print(f"⑧b节流: show_text 采样 force={counting.force_values}（首次 True，更新 False）")

    # ---- ⑨ 淡入：120ms opacity 0→1 + 上移 4px；淡出仍 220ms ----
    fade_bubble = BubbleWindow()
    check("淡入时长 120ms", fade_bubble._fade_in.duration(), FADE_IN_MS)
    check("淡出时长仍 220ms", fade_bubble._fade.duration(), FADE_MS)
    fade_bubble.show_text("淡入测试", ttl_ms=60000)
    check("淡入起始 opacity=0", fade_bubble.windowOpacity(), 0.0)
    check("淡入起始上移 4px", fade_bubble._slide_dy, float(FADE_IN_RISE_PX))
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and fade_bubble.windowOpacity() < 0.999:
        app.processEvents()
        time.sleep(0.01)
    check_true("淡入完成 opacity→1", fade_bubble.windowOpacity() >= 0.999)
    check("淡入完成上移归零", fade_bubble._slide_dy, 0.0)
    check_true("淡入后窗口仍可见", fade_bubble.isVisible())

    fade_bubble.show_text("可见时更新", ttl_ms=60000)
    check("可见时更新不重新淡入", fade_bubble.windowOpacity(), 1.0)
    check("可见时更新无残余上移", fade_bubble._slide_dy, 0.0)
    print(f"⑨淡入: {FADE_IN_MS}ms opacity 0→1 + 上移 {FADE_IN_RISE_PX}px；"
          f"淡出 {FADE_MS}ms 保留")

    privacy_bubble.close()
    top_bubble.close()
    no_top.close()
    auto_bubble.close()
    line_bubble.close()
    sampling_bubble.close()
    fade_bubble.close()
    sync_anchor.close()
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
