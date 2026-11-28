"""头顶气泡（M1-5，**新增件**：BandoriPet 原版没有）。D-011 §1 的硬要求：

1. **跟随 pet 窗口**（不是屏幕坐标硬编码）——锚在窗口顶边中点上方，窗口移动时跟着动；
2. `ttl_ms` 到期**淡出**（不是硬消失）；
3. `mode="append"` 追加到现有内容后面（换行）；
4. **不抢焦点、不拦截点击**——`WA_TransparentForMouseEvents` + `WindowDoesNotAcceptFocus`，
   点击落到气泡上应该穿到桌面/角色，而不是被气泡吃掉（穿透行为跟主窗口一致）。

实现取向：单次绘制 + 一个跟随定时器 + 一个淡出动画。不引入布局系统，尺寸自己算，
因为气泡要跟着窗口动，布局系统反而碍事。
"""

from __future__ import annotations

import logging

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

log = logging.getLogger("pet.bubble")

#: 气泡相对窗口顶边的间距（像素）。
ANCHOR_GAP = 10
#: 内容最大宽度（超过就自动换行）。
MAX_WIDTH = 360
#: 内边距。
PADDING_X = 14
PADDING_Y = 10
#: 圆角半径。
RADIUS = 12
#: 淡出时长（毫秒）——ttl 到了先淡 220 ms 再隐藏。
FADE_MS = 220
#: 跟随窗口的轮询间隔（窗口被拖动时靠它跟上）。
FOLLOW_INTERVAL_MS = 60


class BubbleWindow(QWidget):
    """一个只显示文字的气泡窗口。`show_text()` 就是 `BubbleSink.show()` 的实现。"""

    def __init__(self, pet_window=None, *, parent=None) -> None:
        super().__init__(parent)
        self._text = ""
        self._pet_window = pet_window
        self._hiding = False
        #: 相对默认锚点的偏移（D-037：用户可拖动气泡，双击复位）
        self._offset = [0, 0]
        self._drag_origin: QPoint | None = None
        self._drag_cursor: QPoint | None = None
        self._dragging = False
        self._on_offset_changed = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        # D-037：用户要能**拖动气泡** → 不能再整窗透明鼠标事件（只在气泡矩形内接收，仍然不抢焦点）
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.timeout.connect(self._fade_out)

        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(FOLLOW_INTERVAL_MS)
        self._follow_timer.timeout.connect(self._follow)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE_MS)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._after_fade)

    # ------------------------------------------------------------------ #
    # BubbleSink 协议
    # ------------------------------------------------------------------ #
    # 注意：**不能**把它命名成 `show` —— 那会覆盖 QWidget.show()，Qt 内部一调就变成清空气泡。
    def show_text(self, text: str, ttl_ms: int = 6000, mode: str = "replace") -> None:
        text = str(text or "")
        if not text:
            self.hide_text()
            return
        if mode == "append" and self._text:
            text = f"{self._text}\n{text}"
        self._text = text
        self._hiding = False

        self._resize_to_text()
        self._reposition()
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self._follow_timer.start()
        self._ttl_timer.start(max(1, int(ttl_ms)))
        log.info("bubble show ttl=%dms mode=%s text=%r", ttl_ms, mode, text[:40])

    def hide_text(self) -> None:
        self._ttl_timer.stop()
        self._follow_timer.stop()
        self._fade.stop()
        self._text = ""
        self.hide()

    @property
    def text(self) -> str:
        return self._text

    def attach_pet_window(self, pet_window) -> None:
        self._pet_window = pet_window
        self._reposition()

    # ---- D-037：偏移 + 拖动 -------------------------------------------------
    @property
    def offset(self) -> list[int]:
        return list(self._offset)

    def set_offset(self, dx, dy, *, notify: bool = True) -> None:
        self._offset = [int(dx), int(dy)]
        self._reposition()
        if notify and self._on_offset_changed is not None:
            try:
                self._on_offset_changed(self._offset[0], self._offset[1])
            except Exception:                          # noqa: BLE001
                log.debug("气泡偏移保存回调失败", exc_info=True)

    def reset_offset(self) -> None:
        """双击气泡 → 偏移复位 [0,0]（用户"找回原位"）。"""
        log.info("气泡偏移复位 (0,0)（原 %s）", self._offset)
        self.set_offset(0, 0)

    def _anchor_frame(self):
        """锚的**屏幕全局矩形**。

        顶层 `PetWindow`：`frameGeometry()` 本身就是全局坐标 ✓
        旧用法（渲染子控件）：`frameGeometry()` 是**父窗口内坐标**（D-030 后 widget 被摆在
        `(-48,-213)`）→ 必须用 `mapToGlobal` 转全局，否则气泡会跑到屏幕左上角（D-037 ①）。
        """
        anchor = self._pet_window
        if anchor is None:
            return None
        try:
            if anchor.isWindow():
                return anchor.frameGeometry()
            top_left = anchor.mapToGlobal(QPoint(0, 0))
            return QRect(top_left, anchor.size())
        except RuntimeError:                           # 窗口已销毁
            self._pet_window = None
            return None

    def mousePressEvent(self, event) -> None:          # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_origin = self.pos()
            self._drag_cursor = QCursor.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:           # noqa: N802
        if self._dragging and self._drag_origin is not None and self._drag_cursor is not None:
            # 只用**全局坐标**算增量（DPI 安全，与 pet/window.py 拖拽同法）
            delta = QCursor.pos() - self._drag_cursor
            self.move(self._drag_origin + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:        # noqa: N802
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            new_origin = self.pos()
            # 拖动结果换算成「相对默认锚点的偏移」
            default = self._default_anchor_pos()
            if default is not None:
                dx = new_origin.x() - default[0]
                dy = new_origin.y() - default[1]
                log.info("气泡已拖动：offset=(%d,%d)", dx, dy)
                self.set_offset(dx, dy)
            self._drag_origin = None
            self._drag_cursor = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:    # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_offset()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _default_anchor_pos(self):
        """默认锚点（宠物窗口顶边中点上方 + ANCHOR_GAP）的屏幕坐标；无锚返回 None。"""
        geo = self._anchor_frame()
        if geo is None:
            return None
        return (geo.center().x() - self.width() // 2,
                geo.top() - self.height() - ANCHOR_GAP)

    # ------------------------------------------------------------------ #
    # 绘制
    # ------------------------------------------------------------------ #
    def _font(self) -> QFont:
        font = QFont()
        font.setPointSizeF(10.5)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return font

    def _resize_to_text(self) -> None:
        metrics = QFontMetrics(self._font())
        max_text_width = MAX_WIDTH - 2 * PADDING_X
        flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
        rect = metrics.boundingRect(
            QRectF(0, 0, max_text_width, 10_000).toRect(),
            flags,
            self._text,
        )
        width = max(60, min(MAX_WIDTH, rect.width() + 2 * PADDING_X))
        height = max(28, rect.height() + 2 * PADDING_Y)
        self.setFixedSize(QSize(width, height))

    def paintEvent(self, event) -> None:                 # noqa: N802 (Qt 命名)
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS, RADIUS)

        painter.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
        painter.setBrush(QColor(24, 26, 34, 216))
        painter.drawPath(path)

        # 小尾巴：指向窗口的那一侧
        tail = QPainterPath()
        center_x = self.width() / 2.0
        tail.moveTo(center_x - 7, self.height() - 2)
        tail.lineTo(center_x, self.height() + 7)
        tail.lineTo(center_x + 7, self.height() - 2)
        tail.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(24, 26, 34, 216))
        painter.drawPath(tail)

        painter.setPen(QColor(240, 242, 248))
        painter.setFont(self._font())
        text_flags = (
            int(Qt.TextFlag.TextWordWrap)
            | int(Qt.AlignmentFlag.AlignLeft)
            | int(Qt.AlignmentFlag.AlignVCenter)
        )
        painter.drawText(
            QRectF(self.rect()).adjusted(PADDING_X, PADDING_Y, -PADDING_X, -PADDING_Y),
            text_flags,
            self._text,
        )

    # ------------------------------------------------------------------ #
    # 跟随 / 淡出
    # ------------------------------------------------------------------ #
    def _reposition(self) -> None:
        default = self._default_anchor_pos()
        if default is not None:
            x = default[0] + int(self._offset[0])
            y = default[1] + int(self._offset[1])
        else:
            screen = QGuiApplication.primaryScreen()
            available = screen.availableGeometry() if screen else None
            x = (available.center().x() - self.width() // 2) if available else 100
            y = (available.center().y() - self.height() // 2) if available else 100

        screen = QGuiApplication.screenAt(QPoint(x, y)) or QGuiApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            x = max(bounds.left() + 4, min(x, bounds.right() - self.width() - 4))
            y = max(bounds.top() + 4, min(y, bounds.bottom() - self.height() - 4))
        self.move(int(x), int(y))

    def _follow(self) -> None:
        if not self.isVisible():
            self._follow_timer.stop()
            return
        self._reposition()

    def _fade_out(self) -> None:
        if not self.isVisible():
            return
        self._hiding = True
        self._fade.stop()
        self._fade.setEasingCurve(QEasingCurve.Type.InQuad)
        self._fade.start()

    def _after_fade(self) -> None:
        if not self._hiding:
            return
        self._hiding = False
        self.hide()
        self._follow_timer.stop()
        self._text = ""


def create_bubble(pet_window=None) -> BubbleWindow:
    """给 `pet/main.py` 用的工厂（延迟 import Qt 的好处：headless 模式不碰这里）。"""
    return BubbleWindow(pet_window)
