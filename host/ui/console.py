# -*- coding: utf-8 -*-
"""控制台窗（v1.1.0）：预览当前模型包的**单个** ``.mtn`` 动作 / 表情。

设计（docs/design-ui-console.md §2.3，P0 之后新增）
-------------------------------------------------
* **非模态** ``QDialog``（``setModal(False)`` + ``show()``，不用阻塞式 ``exec()``）；
* 720×600，token 风格：颜色/字号/间距全部来自 :mod:`host.ui.tokens`，
  只使用全局 QSS 的 ``role`` / ``variant`` / ``tone`` 属性选择器，本文件**不写裸 hex**、
  不调用页面级 ``setStyleSheet``；
* 两个标签页/列表：**动作**（``pet.ready.motion_names``，单个 ``.mtn`` 名，不是组名）
  与 **表情**（``pet.ready.expression_names``）；空时显示空态；
* **不显示运行日志/异常栈**：只有一行用户级状态（「已选择…，10 秒后恢复待机」）；
  会话日志仍走聊天窗；
* 纯 Qt：只发 ``preview_requested(kind, tag)`` / ``closed_to_host()``；
  真正发 ``pet.preview``、10s 计时、关闭立即恢复都在 host asyncio 线程
  （``host/integrate.py::Integration.preview / stop_preview``）。

数据流::

    ConsoleWindow.select()  --preview_requested-->  UiBridge.on_console_preview()
                                                         └─ _submit_coro(Integration.preview)
    关闭窗                --closed_to_host------->  UiBridge.on_console_hidden()
                                                         └─ _submit_coro(Integration.stop_preview)
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from host.ui.theme import current_palette, current_theme
from host.ui.tokens import LIGHT, SPACING

log = logging.getLogger("host.ui.console")

__all__ = ["ConsoleWindow", "KINDS", "open_console_window", "parse_assets"]

#: 契约 ``pet.preview`` 的两种 kind（shared/contracts.py 的 ENUMS 同口径）。
KIND_MOTION = "motion"
KIND_EXPRESSION = "expression"
KINDS: tuple[str, ...] = (KIND_MOTION, KIND_EXPRESSION)

#: kind → ``pet.ready`` payload 里的键
_ASSET_KEYS = {KIND_MOTION: "motion_names", KIND_EXPRESSION: "expression_names"}
_KIND_LABELS = {KIND_MOTION: "动作", KIND_EXPRESSION: "表情"}
_LIST_OBJECTS = {KIND_MOTION: "ConsoleMotionList", KIND_EXPRESSION: "ConsoleExpressionList"}
_TAB_OBJECTS = {KIND_MOTION: "ConsoleTabMotion", KIND_EXPRESSION: "ConsoleTabExpression"}
_EMPTY_TITLES = {
    KIND_MOTION: "当前模型包还没有可选动作",
    KIND_EXPRESSION: "当前模型包还没有可选表情",
}
_EMPTY_HINTS = {
    KIND_MOTION: "等她换好模型包后，重新打开控制台就能看到动作列表。",
    KIND_EXPRESSION: "等她换好模型包后，重新打开控制台就能看到表情列表。",
}


def parse_assets(assets: Any) -> dict[str, list[str]]:
    """把窗口收到的 assets 归一成 ``{"motion_names": [...], "expression_names": [...]}``。

    容忍 ``None`` / 缺键 / 非 list / 空串 / 重复项：控制台只关心「可展示的名字」，
    不把后端异常带到 UI（调用方异常时由 UiBridge 注入空 dict）。
    """
    result: dict[str, list[str]] = {}
    mapping = assets if isinstance(assets, dict) else {}
    for kind in KINDS:
        key = _ASSET_KEYS[kind]
        raw = mapping.get(key)
        if not isinstance(raw, (list, tuple)):
            raw = []
        names: list[str] = []
        for item in raw:
            name = str(item or "").strip()
            if name and name not in names:
                names.append(name)
        result[key] = names
    return result


def _token_color(name: str, *, theme: str | None = None) -> QColor:
    pal = current_palette(theme)
    return QColor(pal.get(str(name), LIGHT[str(name)]))


def _apply_light_palette(widget: QWidget, *, theme: str | None = None) -> None:
    """按当前生效主题设显式 QPalette（D-006e：防止系统主题覆盖导致低对比；颜色只从 tokens 来）。"""
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Window, _token_color("background", theme=theme))
    palette.setColor(QPalette.ColorRole.WindowText, _token_color("foreground", theme=theme))
    palette.setColor(QPalette.ColorRole.Base, _token_color("card", theme=theme))
    palette.setColor(QPalette.ColorRole.AlternateBase, _token_color("card-muted", theme=theme))
    palette.setColor(QPalette.ColorRole.Text, _token_color("foreground", theme=theme))
    palette.setColor(QPalette.ColorRole.Button, _token_color("card", theme=theme))
    palette.setColor(QPalette.ColorRole.ButtonText, _token_color("foreground", theme=theme))
    palette.setColor(QPalette.ColorRole.PlaceholderText, _token_color("muted-foreground", theme=theme))
    palette.setColor(QPalette.ColorRole.Highlight, _token_color("secondary", theme=theme))
    palette.setColor(QPalette.ColorRole.HighlightedText, _token_color("foreground", theme=theme))
    palette.setColor(QPalette.ColorRole.ToolTipBase, _token_color("card", theme=theme))
    palette.setColor(QPalette.ColorRole.ToolTipText, _token_color("foreground", theme=theme))
    widget.setPalette(palette)


apply_theme_palette = _apply_light_palette


def _repolish(widget: QWidget) -> None:
    """动态属性（variant）变化后重算 QSS（Qt 不自动重算动态属性）。"""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class ConsoleWindow(QDialog):
    """控制台窗（非模态单例；纯 Qt，数据经构造参数 / ``set_assets`` 注入）。"""

    #: 选中动作/表情 → ``(kind, tag)``；``kind`` ∈ {"motion", "expression"}
    preview_requested = Signal(str, str)
    #: 关闭窗（隐藏）→ 宿主取消 10s 计时并立即恢复待机
    closed_to_host = Signal()

    def __init__(
        self,
        assets: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._assets = parse_assets(assets)
        self._active_kind = KIND_MOTION
        self._last_preview: tuple[str, str] = ("", "")
        self._lists: dict[str, QListWidget] = {}
        self._pages: dict[str, QStackedWidget] = {}
        self._empty_views: dict[str, QWidget] = {}
        self._empty_titles: dict[str, QLabel] = {}
        self._tabs: dict[str, QPushButton] = {}

        self.setObjectName("ConsoleDialog")
        self.setWindowTitle("控制台")
        self.setModal(False)                         # 非模态：不用 exec()
        self.setProperty("role", "page")              # 全局 QSS 页面底色
        self.resize(720, 600)
        self.setMinimumSize(560, 460)
        self.setSizeGripEnabled(True)

        self._build_ui()
        _apply_light_palette(self)
        self.set_assets(self._assets)
        log.info("[console] 控制台窗已构造（非模态，不显示运行日志）：动作 %d / 表情 %d",
                 len(self._assets["motion_names"]),
                 len(self._assets["expression_names"]))

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING["lg"], SPACING["md"],
                                SPACING["lg"], SPACING["md"])
        root.setSpacing(SPACING["sm"])

        self.title_label = QLabel("控制台", self)
        self.title_label.setObjectName("ConsoleTitle")
        self.title_label.setProperty("role", "h2")
        root.addWidget(self.title_label)

        self.subtitle_label = QLabel(
            "选择一项，让真白立刻演示；10 秒后会自动回到待机。", self)
        self.subtitle_label.setObjectName("ConsoleSubtitle")
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setWordWrap(True)
        root.addWidget(self.subtitle_label)

        root.addWidget(self._build_tabs())
        root.addWidget(self._build_content(), 1)
        root.addLayout(self._build_footer())

    def _build_tabs(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("ConsoleTabs")
        card.setProperty("role", "card")
        card.setProperty("tone", "muted")
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACING["sm"], SPACING["xs"],
                               SPACING["sm"], SPACING["xs"])
        row.setSpacing(SPACING["xs"])
        for kind in KINDS:
            button = QPushButton(_KIND_LABELS[kind], card)
            button.setObjectName(_TAB_OBJECTS[kind])
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, k=kind: self.set_active_kind(k))
            self._tabs[kind] = button
            row.addWidget(button)
        row.addStretch(1)
        self.tab_hint = QLabel("单个动作 / 表情名", card)
        self.tab_hint.setObjectName("ConsoleTabHint")
        self.tab_hint.setProperty("role", "caption")
        row.addWidget(self.tab_hint)
        return card

    def _build_content(self) -> QStackedWidget:
        self.content = QStackedWidget(self)
        self.content.setObjectName("ConsoleContent")
        for kind in KINDS:
            self.content.addWidget(self._build_page(kind))
        return self.content

    def _build_page(self, kind: str) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])

        stack = QStackedWidget(page)
        stack.setObjectName(f"Console{_KIND_LABELS[kind]}Stack")

        names_list = QListWidget(page)
        names_list.setObjectName(_LIST_OBJECTS[kind])
        names_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        names_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        names_list.setUniformItemSizes(True)
        names_list.itemClicked.connect(
            lambda item, k=kind: self._on_item_clicked(k, item))
        names_list.itemActivated.connect(
            lambda item, k=kind: self._on_item_clicked(k, item))
        stack.addWidget(names_list)

        empty = QFrame(page)
        empty.setObjectName(f"Console{_KIND_LABELS[kind]}Empty")
        empty.setProperty("role", "card")
        empty.setProperty("tone", "muted")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(SPACING["lg"], SPACING["lg"],
                                        SPACING["lg"], SPACING["lg"])
        empty_layout.setSpacing(SPACING["sm"])
        empty_layout.addStretch(1)
        title = QLabel(_EMPTY_TITLES[kind], empty)
        title.setProperty("role", "empty-title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        hint = QLabel(_EMPTY_HINTS[kind], empty)
        hint.setProperty("role", "empty-body")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        empty_layout.addWidget(title)
        empty_layout.addWidget(hint)
        empty_layout.addStretch(1)
        stack.addWidget(empty)

        layout.addWidget(stack, 1)
        self._lists[kind] = names_list
        self._pages[kind] = stack
        self._empty_views[kind] = empty
        self._empty_titles[kind] = title
        return page

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING["sm"])
        self.status_label = QLabel("", self)
        self.status_label.setObjectName("ConsoleStatus")
        self.status_label.setProperty("role", "hint")
        self.status_label.setWordWrap(True)
        self.close_button = QPushButton("关闭", self)
        self.close_button.setObjectName("ConsoleClose")
        self.close_button.setProperty("variant", "ghost")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.close)
        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        return footer

    # ------------------------------------------------------------------ #
    # 对外：注入 assets / 选中预览
    # ------------------------------------------------------------------ #
    def set_assets(self, assets: Any) -> None:
        """注入当前模型包词表并刷新两个列表（空 → 空态）。"""
        self._assets = parse_assets(assets)
        for kind in KINDS:
            names = self._assets[_ASSET_KEYS[kind]]
            names_list = self._lists[kind]
            names_list.clear()
            for name in names:
                item = QListWidgetItem(name, names_list)
                item.setData(Qt.ItemDataRole.UserRole, name)
                item.setToolTip(f"预览{_KIND_LABELS[kind]} {name}")
                # 全局 QListWidget::item 的 margin/padding + 高 DPI 会把行撑到 50px+；
                # 控制台是“短名单”，固定 34px 行高，列表才像控制台而不是占位板。
                item.setSizeHint(QSize(0, 34))
            self._pages[kind].setCurrentWidget(
                names_list if names else self._empty_views[kind])
        self._update_status()
        log.info("[console] 控制台词表已刷新：动作 %d 个 / 表情 %d 个",
                 len(self._assets["motion_names"]),
                 len(self._assets["expression_names"]))

    def set_active_kind(self, kind: str) -> None:
        """切换「动作 / 表情」标签页（QSS variant 用动态属性表达选中态）。"""
        target = str(kind or "").strip().lower()
        if target not in KINDS:
            target = KIND_MOTION
        self._active_kind = target
        self.content.setCurrentIndex(KINDS.index(target))
        for name, button in self._tabs.items():
            active = name == target
            button.setChecked(active)
            button.setProperty("variant", "primary" if active else "ghost")
            _repolish(button)

    def select(self, kind: str, tag: str) -> bool:
        """选中一个动作/表情：发 ``preview_requested`` 并写一行用户级状态。

        程序化入口（列表点击也走这里）。**不发任何日志面板文本**；
        ``Closed`` 后由宿主取消计时并立即恢复待机。
        """
        target_kind = str(kind or "").strip().lower()
        target_tag = str(tag or "").strip()
        if target_kind not in KINDS or not target_tag:
            log.info("[console] 忽略非法选择：kind=%r tag=%r", kind, tag)
            return False
        self._last_preview = (target_kind, target_tag)
        self.set_active_kind(target_kind)
        self.set_status(
            f"已选择{_KIND_LABELS[target_kind]}「{target_tag}」，10 秒后恢复待机。")
        self.preview_requested.emit(target_kind, target_tag)
        log.info("[console] 用户选择预览：kind=%s tag=%r（10s 后由宿主恢复待机）",
                 target_kind, target_tag)
        return True

    def set_status(self, text: str) -> None:
        """一行用户级状态（不要放技术日志/异常栈）。"""
        self.status_label.setText(str(text or "").strip())

    def apply_theme(self, theme: str | None = None) -> None:
        """按当前生效主题刷新控制台窗口 QPalette。"""
        _apply_light_palette(self, theme=theme if theme is not None else current_theme())
        self.update()

    def current_status(self) -> str:
        return str(self.status_label.text() or "")

    def _update_status(self) -> None:
        motion_count = len(self._assets["motion_names"])
        expression_count = len(self._assets["expression_names"])
        if not motion_count and not expression_count:
            self.set_status("还没有拿到当前模型包的动作 / 表情；等她就绪后再打开控制台。")
            return
        self.set_status(
            f"当前模型包：动作 {motion_count} 个 · 表情 {expression_count} 个；"
            "选择后 10 秒恢复待机。")

    def _on_item_clicked(self, kind: str, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()
        if name:
            self.select(kind, name)

    # ------------------------------------------------------------------ #
    # 关闭：隐藏 + 通知宿主立即恢复（进程/聊天窗不受影响）
    # ------------------------------------------------------------------ #
    def closeEvent(self, event: Any) -> None:                     # noqa: N802 —— Qt 命名
        log.info("[console] 关闭控制台窗 → 仅隐藏；通知宿主取消 10s 计时并立即恢复待机")
        event.ignore()
        self.hide()
        self._last_preview = ("", "")
        self._update_status()
        self.closed_to_host.emit()

    def keyPressEvent(self, event: Any) -> None:                  # noqa: N802 —— Qt 命名
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


def open_console_window(
    assets: Any = None,
    *,
    parent: QWidget | None = None,
    activate: bool = True,
) -> ConsoleWindow:
    """**非模态**创建并显示控制台窗（``show()``，不要 ``exec()``）。

    ``activate=True``（用户动作路径）：show/raise/activate，避免 Windows 前台锁让窗口
    停在其它窗口后面；``activate=False`` 只 ``show/raise``（预留静默打开）。
    """
    window = ConsoleWindow(assets=assets, parent=parent)
    if activate:
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        window.show()
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.showNormal()
        window.raise_()
        window.activateWindow()
    else:
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        window.show()
        window.raise_()
    log.info("[console] 非模态打开控制台窗：动作 %d / 表情 %d activate=%s visible=%s",
             len(window._assets["motion_names"]),
             len(window._assets["expression_names"]),
             activate, window.isVisible())
    return window
