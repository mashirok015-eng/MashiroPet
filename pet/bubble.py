"""头顶气泡（M1-5，**新增件**：BandoriPet 原版没有）。D-011 §1 的硬要求：

1. **跟随 pet 窗口**（不是屏幕坐标硬编码）——锚在窗口顶边中点上方，窗口移动时跟着动；
2. `ttl_ms` 到期**淡出**（不是硬消失）；
3. `mode="append"` 追加到现有内容后面（换行）；
4. **不抢焦点、不拦截点击**——`WA_ShowWithoutActivating` + `WindowDoesNotAcceptFocus`，
   点击落到气泡上应该穿到桌面/角色（D-037 后允许拖动，但仍在气泡矩形内才接收）。

UI 控制台改造（v1.1.0 → P0）在此文件内完成五件事：

* **隐私**：正文绝不进日志，只记 ``len(text)`` + ``sha256`` 前 8 位；
* **置顶跟随**：暴露 :meth:`BubbleWindow.set_always_on_top`；并在气泡出现/跟随时
  **只读**参照 pet 窗口的 ``always_on_top`` 属性（无需改 ``pet/window.py`` 或调用方）；
* **自适应皮肤**：:mod:`pet.bubble_contrast` 的环形采样 + 亮度中位数 + 滞回 + 800ms 节流；
  采样失败回退深色；
* **文字阴影 + 最多 6 行**：``paintEvent`` 先画 (0,1) 阴影再画正文；超行截断加省略号，
  宽度/高度再受屏幕可用区约束，长文不撑爆屏幕；
* **淡入**：120ms opacity 0→1 + 上移 4px；保留 220ms 淡出。

实现取向：单次绘制 + 跟随定时器 + 动画。不引入布局系统，尺寸自己算，
因为气泡要跟着窗口动，布局系统反而碍事。
"""

from __future__ import annotations

import hashlib
import logging
import time

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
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
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QWidget

from pet.bubble_contrast import DARK, BubblePalette, ContrastProbe

log = logging.getLogger("pet.bubble")

#: 气泡相对窗口顶边的间距（像素）。
ANCHOR_GAP = 10
#: 内容最大宽度（超过就自动换行；还会被屏幕可用宽度的 42% 再夹一次）。
MAX_WIDTH = 360
#: 内边距。
PADDING_X = 14
PADDING_Y = 10
#: 圆角半径。
RADIUS = 12
#: 淡出时长（毫秒）——ttl 到了先淡 220 ms 再隐藏。
FADE_MS = 220
#: 淡入时长（毫秒）——出现比消失快，方向相反。
FADE_IN_MS = 120
#: 淡入时从下方多远处滑上来（像素）。
FADE_IN_RISE_PX = 4
#: 正文最多显示行数；超过截断加省略号（长回复不撑成一面墙）。
MAX_LINES = 6
#: 截断省略号。
ELLIPSIS = "…"
#: 文字阴影相对正文的偏移（x, y）——只加 1px 下移，暗壁纸上立刻清楚一档。
TEXT_SHADOW_DX = 0
TEXT_SHADOW_DY = 1
#: 跟随窗口的轮询间隔（窗口被拖动时靠它跟上）。
FOLLOW_INTERVAL_MS = 60


def text_log_fingerprint(text: str) -> tuple[int, str]:
    """日志用的正文指纹：**只**返回长度与 sha256 前 8 位，绝不返回正文。"""
    raw = str(text or "")
    return len(raw), hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _paragraph_line_ranges(
    paragraph: str,
    font: QFont,
    width: float,
    limit: int,
) -> list[tuple[int, int]]:
    """一个段落按 ``width`` 换行后的 ``(start, end)`` 列表（最多 ``limit`` 行）。

    只用一个 ``QTextLayout`` 处理**单段文本**：``QTextLayout`` 不把 ``\\n`` 当强制换行，
    所以调用方必须先按段落切开（否则多行文本会被排成一行，6 行上限就失效了）。
    ``WrapAtWordBoundaryOrAnywhere`` 与 ``Qt.TextWordWrap`` 语义一致：
    超长英文/URL 没有空格时也按字符断开，不会横向撑出气泡。
    """
    if limit <= 0:
        return []
    layout = QTextLayout(paragraph, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    ranges: list[tuple[int, int]] = []
    try:
        while len(ranges) < limit:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(float(width))
            start = line.textStart()
            ranges.append((start, start + line.textLength()))
    finally:
        layout.endLayout()
    return ranges


def limit_text_lines(
    text: str,
    font: QFont,
    width: float,
    max_lines: int = MAX_LINES,
) -> tuple[str, bool]:
    """按 ``font``/``width`` 的自动换行结果，把 ``text`` 限制在 ``max_lines`` 行内。

    返回 ``(display_text, truncated)``：

    * 未超行：原样返回，``truncated=False``；
    * 超行：保留前 ``max_lines-1`` 行 + 第 ``max_lines`` 行（用 ``…`` 右截断），
      ``truncated=True``。末尾的省略号保证「还有内容」可被用户看见。

    显式换行（``\\n``）按段落处理；``\\r\\n`` / ``\\r`` 统一成 ``\\n``。
    纯函数（只依赖 Qt 文本引擎，不碰窗口），方便在 offscreen 下直接单测。
    """
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw or max_lines <= 0 or width <= 0:
        return raw, False

    paragraphs = raw.split("\n")
    lines: list[tuple[int, int, int]] = []      # (paragraph_index, start, end)
    for index, paragraph in enumerate(paragraphs):
        if not paragraph:
            lines.append((index, 0, 0))         # 空段落 = 一个空行
        else:
            need = max_lines + 1 - len(lines)
            for start, end in _paragraph_line_ranges(
                    paragraph, font, width, max(1, need)):
                lines.append((index, start, end))
        if len(lines) > max_lines:
            break

    if len(lines) <= max_lines:
        return raw, False

    pieces = [paragraphs[index][start:end]
              for index, start, end in lines[:max_lines]]
    # 第 max_lines 行末尾加省略号（行本身可能已占满宽度 → 先右截断再补）。
    pieces[-1] = QFontMetrics(font).elidedText(
        pieces[-1] + ELLIPSIS,
        Qt.TextElideMode.ElideRight,
        max(1, int(width)),
    )
    return "\n".join(pieces), True


class BubbleWindow(QWidget):
    """一个只显示文字的气泡窗口。`show_text()` 就是 `BubbleSink.show()` 的实现。"""

    def __init__(
        self,
        pet_window=None,
        *,
        parent=None,
        always_on_top: bool = True,
    ) -> None:
        super().__init__(parent)
        self._text = ""
        self._display_text = ""
        self._truncated = False
        self._pet_window = pet_window
        self._hiding = False
        #: 相对默认锚点的偏移（D-037：用户可拖动气泡，双击复位）
        self._offset = [0, 0]
        self._drag_origin: QPoint | None = None
        self._drag_cursor: QPoint | None = None
        self._dragging = False
        self._on_offset_changed = None

        #: 当前皮肤（自适应深/浅）；采样失败时回退 DARK。
        self._palette: BubblePalette = DARK
        self._scheme = DARK.name
        self._probe = ContrastProbe()
        self._last_palette_rect: tuple[int, int, int, int] | None = None
        #: 淡入时的「上移」量（4 → 0），由 QVariantAnimation 驱动；跟随/重定位会带上它。
        self._slide_dy = 0.0
        #: 置顶状态（与 PetWindow.always_on_top 同步；bubble 自己也能改）。
        self._always_on_top = bool(always_on_top)

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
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

        #: 淡出 220ms（保留原行为）。
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE_MS)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._after_fade)

        #: 淡入 120ms（opacity 0→1）。
        self._fade_in = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_in.setDuration(FADE_IN_MS)
        self._fade_in.setStartValue(0.0)
        self._fade_in.setEndValue(1.0)
        self._fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_in.finished.connect(self._after_fade_in)

        #: 淡入的「上移 4px」（与透明度同一时长，OutCubic）。
        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(FADE_IN_MS)
        self._slide_anim.setStartValue(float(FADE_IN_RISE_PX))
        self._slide_anim.setEndValue(0.0)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide_anim.valueChanged.connect(self._on_slide_changed)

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

        # 置顶跟随：只读 pet 窗口的 always_on_top，无需改 pet/window.py 或 main 接线。
        self._sync_always_on_top()

        # 若正在淡出，先取消；可见时更新内容不重新淡入（避免流式追加闪一下）。
        self._fade.stop()
        was_visible = self.isVisible()
        if not was_visible:
            self._fade_in.stop()
            self._slide_anim.stop()
            self.setWindowOpacity(0.0)
            self._slide_dy = float(FADE_IN_RISE_PX)

        self._resize_to_text()
        self._reposition()
        # 刚出现时强制重采样一次；流式 append/replace 走 800ms 节流（不跟每帧抓屏）。
        self._maybe_refresh_palette(force=not was_visible)

        self.show()
        self.raise_()
        self._follow_timer.start()
        self._ttl_timer.start(max(1, int(ttl_ms)))

        if not was_visible:
            self._slide_anim.start()
            self._fade_in.start()
        else:
            # 可见时更新（流式 append / replace）：取消未完成的淡入，保持全不透明。
            self._fade_in.stop()
            self._slide_anim.stop()
            self.setWindowOpacity(1.0)
            self._slide_dy = 0.0
            self._reposition()

        # 隐私：正文绝不进日志；只记 len(text) + sha256 前 8 位。
        text_len, digest = text_log_fingerprint(text)
        log.info("bubble show ttl=%dms mode=%s len=%d sha256=%s",
                 ttl_ms, mode, text_len, digest)

    def hide_text(self) -> None:
        self._ttl_timer.stop()
        self._follow_timer.stop()
        self._fade.stop()
        self._fade_in.stop()
        self._slide_anim.stop()
        self._hiding = False
        self._slide_dy = 0.0
        self.setWindowOpacity(1.0)
        self._text = ""
        self._display_text = ""
        self._truncated = False
        self._last_palette_rect = None
        self.hide()

    @property
    def text(self) -> str:
        return self._text

    @property
    def display_text(self) -> str:
        """``paintEvent`` 实际绘制的文本（可能已按 6 行截断加省略号）。"""
        return self._display_text

    @property
    def truncated(self) -> bool:
        """当前文本是否被 6 行上限截断。"""
        return self._truncated

    @property
    def palette(self) -> BubblePalette:
        """当前自适应皮肤（深/浅）。"""
        return self._palette

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    def set_always_on_top(self, enabled: bool) -> bool:
        """切换气泡窗口置顶（``WindowStaysOnTopHint``）并立即生效。

        这是 bubble 端公开 API：``pet/window.py`` 不在本轮写范围，调用方暂未接线；
        但 :meth:`show_text` / :meth:`_follow` 会**只读** ``pet_window.always_on_top``
        自动跟随（见 :meth:`_sync_always_on_top`），所以现有运行路径也能生效。
        """
        enabled = bool(enabled)
        changed = enabled != self._always_on_top
        self._always_on_top = enabled
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        if flags != self.windowFlags():
            was_visible = self.isVisible()
            self.setWindowFlags(flags)
            if was_visible:
                self.show()                     # setWindowFlags 后需要重新 show 才应用
                self.raise_()
        if changed:
            log.info("气泡置顶 → %s", "开" if enabled else "关")
        return self._always_on_top

    def toggle_always_on_top(self) -> bool:
        return self.set_always_on_top(not self._always_on_top)

    def _sync_always_on_top(self) -> None:
        """置顶跟随：若 pet 窗口暴露 ``always_on_top``，把气泡的 flag 对齐。

        只读属性、不回调写回，避免与 PetWindow 的持久化互相触发。``pet/window.py``
        的 ``set_always_on_top()`` 不发光信号，所以这里用「气泡出现 + 跟随轮询」采样。
        """
        anchor = self._pet_window
        if anchor is None or self._hiding:
            return
        try:
            desired = getattr(anchor, "always_on_top", None)
        except RuntimeError:                   # 窗口已销毁
            self._pet_window = None
            return
        if isinstance(desired, bool) and desired != self._always_on_top:
            self.set_always_on_top(desired)

    def attach_pet_window(self, pet_window) -> None:
        self._pet_window = pet_window
        self._sync_always_on_top()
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

    def _screen(self):
        frame = self._anchor_frame()
        if frame is not None:
            return QGuiApplication.screenAt(frame.center()) or QGuiApplication.primaryScreen()
        return QGuiApplication.primaryScreen()

    def _max_bubble_width(self) -> int:
        """气泡总宽上限：``min(MAX_WIDTH, 屏幕可用宽度的 42%)``（小屏不顶边）。"""
        limit = MAX_WIDTH
        screen = self._screen()
        if screen is not None:
            available = screen.availableGeometry()
            limit = min(limit, max(160, int(available.width() * 0.42)))
        return max(100, int(limit))

    def _resize_to_text(self) -> None:
        screen = self._screen()
        max_bubble_width = self._max_bubble_width()
        max_text_width = max(40, max_bubble_width - 2 * PADDING_X)
        max_height = 10_000
        if screen is not None:
            # 再兜一层高度：即使字体/DPI 异常，也不让气泡长到屏幕外。
            max_height = max(28, int(screen.availableGeometry().height() * 0.5))

        display, truncated = limit_text_lines(
            self._text, self._font(), max_text_width, MAX_LINES)
        self._display_text = display
        self._truncated = truncated

        metrics = QFontMetrics(self._font())
        flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
        rect = metrics.boundingRect(
            QRectF(0, 0, max_text_width, 10_000).toRect(),
            flags,
            display,
        )
        if truncated:
            # 截断文本必须按「排版宽度」定宽，否则缩窄后会再次换行，破坏 6 行上限。
            width = max_bubble_width
        else:
            width = max(60, min(max_bubble_width, rect.width() + 2 * PADDING_X))
        height = max(28, min(max_height, rect.height() + 2 * PADDING_Y))
        self.setFixedSize(QSize(width, height))

    def paintEvent(self, event) -> None:                 # noqa: N802 (Qt 命名)
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        palette = self._palette
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS, RADIUS)

        painter.setPen(QPen(QColor(*palette.border), 1.0))
        painter.setBrush(QColor(*palette.fill))
        painter.drawPath(path)

        # 小尾巴：指向窗口的那一侧
        tail = QPainterPath()
        center_x = self.width() / 2.0
        tail.moveTo(center_x - 7, self.height() - 2)
        tail.lineTo(center_x, self.height() + 7)
        tail.lineTo(center_x + 7, self.height() - 2)
        tail.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(*palette.fill))
        painter.drawPath(tail)

        text_flags = (
            int(Qt.TextFlag.TextWordWrap)
            | int(Qt.AlignmentFlag.AlignLeft)
            | int(Qt.AlignmentFlag.AlignVCenter)
        )
        text_rect = QRectF(self.rect()).adjusted(
            PADDING_X, PADDING_Y, -PADDING_X, -PADDING_Y)
        display = self._display_text or self._text
        painter.setFont(self._font())

        # 可读性三件套第 3 层：先画偏移 (0,1) 的阴影，再画正文。
        painter.setPen(QColor(*palette.shadow))
        painter.drawText(
            text_rect.translated(TEXT_SHADOW_DX, TEXT_SHADOW_DY),
            text_flags,
            display,
        )
        painter.setPen(QColor(*palette.text))
        painter.drawText(text_rect, text_flags, display)

    # ------------------------------------------------------------------ #
    # 自适应皮肤
    # ------------------------------------------------------------------ #
    def _apply_palette(self, palette: BubblePalette) -> None:
        self._scheme = palette.name
        if palette != self._palette:
            self._palette = palette
            self.update()

    def _maybe_refresh_palette(self, *, force: bool = False) -> None:
        """按 800ms 节流重采样气泡外围亮度；位置没变时不重复抓屏。"""
        rect = self.frameGeometry()
        # 采样屏按**气泡自身**位置选（气泡可能被拖到副屏），不能只看 pet 窗口。
        screen = (QGuiApplication.screenAt(rect.center())
                  or self._screen())
        if screen is None:
            self._apply_palette(DARK)
            return
        key = (rect.x(), rect.y(), rect.width(), rect.height())
        if not force and key == self._last_palette_rect:
            return
        before = self._probe.samples
        palette = self._probe.update(
            screen, key,
            now_ms=int(time.monotonic() * 1000),
            current=self._scheme,
            force=force,
        )
        if self._probe.samples == before:
            # 被 800ms 节流挡下：保留旧 key，下一轮跟随再试。
            return
        self._last_palette_rect = key
        self._apply_palette(palette)

    # ------------------------------------------------------------------ #
    # 跟随 / 淡入 / 淡出
    # ------------------------------------------------------------------ #
    def _reposition(self) -> None:
        default = self._default_anchor_pos()
        slide = int(round(self._slide_dy))
        if default is not None:
            x = default[0] + int(self._offset[0])
            y = default[1] + int(self._offset[1]) + slide
        else:
            screen = QGuiApplication.primaryScreen()
            available = screen.availableGeometry() if screen else None
            x = (available.center().x() - self.width() // 2) if available else 100
            y = (available.center().y() - self.height() // 2 + slide) if available else 100

        screen = QGuiApplication.screenAt(QPoint(x, y)) or QGuiApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            x = max(bounds.left() + 4, min(x, bounds.right() - self.width() - 4))
            y = max(bounds.top() + 4, min(y, bounds.bottom() - self.height() - 4))
        self.move(int(x), int(y))

    def _on_slide_changed(self, value) -> None:
        self._slide_dy = float(value)
        if self.isVisible():
            self._reposition()

    def _follow(self) -> None:
        if not self.isVisible():
            self._follow_timer.stop()
            return
        self._sync_always_on_top()
        self._reposition()
        self._maybe_refresh_palette()

    def _after_fade_in(self) -> None:
        if self._hiding:
            return
        self._slide_dy = 0.0
        self.setWindowOpacity(1.0)
        self._reposition()

    def _fade_out(self) -> None:
        if not self.isVisible():
            return
        self._hiding = True
        self._fade_in.stop()
        self._slide_anim.stop()
        self._slide_dy = 0.0
        self._reposition()
        self._fade.stop()
        self._fade.setEasingCurve(QEasingCurve.Type.InQuad)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.start()

    def _after_fade(self) -> None:
        if not self._hiding:
            return
        self._hiding = False
        self.hide()
        self._follow_timer.stop()
        self.setWindowOpacity(1.0)
        self._text = ""
        self._display_text = ""
        self._truncated = False
        self._last_palette_rect = None


def create_bubble(pet_window=None, *, always_on_top: bool = True) -> BubbleWindow:
    """给 `pet/main.py` 用的工厂（延迟 import Qt 的好处：headless 模式不碰这里）。"""
    return BubbleWindow(pet_window, always_on_top=always_on_top)
