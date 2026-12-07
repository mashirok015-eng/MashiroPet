# -*- coding: utf-8 -*-
"""系统托盘 + 菜单（显示/隐藏宠物、打开聊天窗、**设置…**、**记忆库…**、静音、退出）。

* 只发 Qt 信号，具体动作由 :mod:`host.ui.app` 接（先信号、后执行——便于单测）。
* **设置入口（M5 批次 A / task-16）**：用 ``settings_opener`` 注入式接线——
  ``TrayController(muted=..., settings_opener=lambda: open_settings(cfg, ...))`` 才出现
  「设置…」项（默认不出现，保证 test_ui_s6 基线 4 项不回归）；未注入时点它只发
  ``settings_requested`` 信号并记日志。UiBridge 的接线串法见 ``docs/progress-S6.md`` §8.16。
* **记忆库入口（记忆库 v0 / task-7）**：同款 ``memory_opener`` 注入式——注入才出现
  「记忆库…」（默认 4 项基线不变）；未注入时只发 ``memory_requested`` 信号。
  UiBridge 注入 ``self.open_memory``（只读 v0，不依赖契约 v3 / pet 右键）。
* 托盘不可用（无桌面/offscreen）时**不崩**：菜单对象仍保留、`show()` 变 no-op，
  聊天窗照常可用（自证/CI 环境就是这么跑的）。
* 关主窗=最小化到托盘的行为在 :class:`host.ui.chat.ChatWindow` 里；这里只提供「打开聊天窗」。
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from host.ui.tokens import LIGHT

__all__ = ["TrayController", "make_tray_icon"]

log = logging.getLogger("host.ui.tray")

#: 托盘图标尺寸（D-006e）：Windows 托盘会按 DPI/位置取 16/20/24/32 等尺寸，
#: **多尺寸各画一张**，避免「只有 32、缩放到 16 变糊/取不到」导致图标看不见。
_ICON_SIZES = (16, 24, 32)


def _draw_icon_pixmap(size: int) -> QPixmap:
    """按指定边长画一张「樱花粉圆 + 白色『真』」图标（不依赖 resources/**）。"""
    size = max(8, int(size))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(LIGHT["primary"]))
        painter.setPen(QColor(LIGHT["primary-hover"]))
        margin = max(1, size // 16)
        painter.drawEllipse(margin, margin, size - 2 * margin, size - 2 * margin)
        font = QFont()
        font.setPointSizeF(max(6.0, size * 0.40))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(LIGHT["primary-foreground"]))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "真")
    finally:
        painter.end()
    return pixmap


def make_tray_icon() -> QIcon:
    """画一个樱花粉圆 + 白色「真」当图标（**多尺寸** 16/24/32，托盘/任务栏都清晰）。"""
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(_draw_icon_pixmap(size))
    return icon


class TrayController(QObject):
    """托盘与菜单。信号语义：``pet_toggle_requested(visible)`` / ``settings_requested()`` 等。"""

    pet_toggle_requested = Signal(bool)     # 勾选=显示、取消=隐藏
    open_chat_requested = Signal()
    settings_requested = Signal()           # 未注入 settings_opener 时的兜底信号（接线任务可连）
    memory_requested = Signal()             # 未注入 memory_opener 时的兜底信号（task-7 / 记忆库 v0）
    mute_toggle_requested = Signal(bool)    # True=静音开
    quit_requested = Signal()

    def __init__(self, *, muted: bool = False,
                 settings_opener: Callable[[], None] | None = None,
                 memory_opener: Callable[[], None] | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._icon = make_tray_icon()
        #: 设置窗打开方式（M5 批次 A）：注入才出现「设置…」菜单项；
        #: None = 本批未接线（UiBridge 尚未传；见 progress-S6 §8.16 待接线清单）。
        self._settings_opener: Callable[[], None] | None = settings_opener
        self.settings_action: QAction | None = None
        #: 记忆库打开方式（记忆库 v0 / task-7）：**注入才出现**「记忆库…」菜单项；
        #: 默认 4 项基线不变（tests/test_ui_s6.py 锁着），照 settings_opener 同款模式。
        self._memory_opener: Callable[[], None] | None = memory_opener
        self.memory_action: QAction | None = None

        self.menu = QMenu()
        self.menu.setTitle("BandoriPet")

        self.pet_action = QAction("显示宠物", self.menu)
        self.pet_action.setCheckable(True)
        self.pet_action.setChecked(True)
        self.chat_action = QAction("打开聊天窗", self.menu)
        self.mute_action = QAction("静音（口型照发、不写声卡）", self.menu)
        self.mute_action.setCheckable(True)
        self.mute_action.setChecked(bool(muted))
        self.quit_action = QAction("退出", self.menu)

        self.menu.addAction(self.pet_action)
        self.menu.addAction(self.chat_action)
        #: 「设置… / 记忆库…」的插入锚点：有 opener 时插在本分隔符之前（保持菜单分组稳定）
        self._settings_sep = self.menu.addSeparator()
        self.menu.addAction(self.mute_action)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self._ensure_settings_action()
        self._ensure_memory_action()

        self.pet_action.toggled.connect(self.pet_toggle_requested)
        self.chat_action.triggered.connect(self._emit_open_chat)
        self.mute_action.toggled.connect(self.mute_toggle_requested)
        self.quit_action.triggered.connect(self._emit_quit)

        self._tray: QSystemTrayIcon | None = None
        available = QSystemTrayIcon.isSystemTrayAvailable()
        if available:
            self._tray = QSystemTrayIcon(self._icon, self)
            self._tray.setToolTip("BandoriPet · 仓田真白")
            self._tray.setContextMenu(self.menu)
            self._tray.activated.connect(self._on_activated)
        else:
            log.warning("[ui] 系统托盘不可用（无桌面/offscreen）→ 菜单保留、托盘不显示；聊天窗照常可用")
        log.info("[ui] 托盘菜单就绪：显示宠物 / 打开聊天窗 / 静音 / 退出%s%s（tray_available=%s）",
                 " / 设置…" if self.settings_action is not None
                 else "（设置入口未接线：未注入 settings_opener）",
                 " / 记忆库…" if self.memory_action is not None
                 else "（记忆库入口未接线：未注入 memory_opener）",
                 available)

    # ------------------------------------------------------------------ #
    # 设置入口（M5 批次 A / task-16）
    # ------------------------------------------------------------------ #
    def set_settings_opener(self, opener: Callable[[], None] | None) -> None:
        """注入/替换「设置…」的打开方式；注入后菜单里才出现该项（幂等）。"""
        self._settings_opener = opener
        self._ensure_settings_action()

    def _ensure_settings_action(self) -> None:
        if self._settings_opener is None or self.settings_action is not None:
            return
        action = QAction("设置…", self.menu)
        action.setToolTip("打开设置窗（草稿模式：保存产出 payload 交给回调，本批不写 config.json）")
        action.triggered.connect(self.request_settings)
        self.menu.insertAction(self._settings_sep, action)
        self.settings_action = action
        log.info("[ui] 托盘「设置…」入口已就绪（settings_opener 已注入）")

    def request_settings(self) -> None:
        """托盘「设置…」被触发：有 opener 调 opener；否则只发 ``settings_requested``。"""
        opener = self._settings_opener
        if callable(opener):
            try:
                opener()
            except Exception:                                    # noqa: BLE001
                log.exception("[ui] 托盘「设置」opener 执行失败（忽略）")
            return
        log.info("[ui] 托盘「设置」→ settings_requested 信号（未注入 opener；"
                 "接线任务见 docs/progress-S6.md §8.16「待接线」）")
        self.settings_requested.emit()

    # ------------------------------------------------------------------ #
    # 记忆库入口（记忆库 v0 / task-7）——与设置入口同款注入式
    # ------------------------------------------------------------------ #
    def set_memory_opener(self, opener: Callable[[], None] | None) -> None:
        """注入/替换「记忆库…」的打开方式；注入后菜单里才出现该项（幂等）。"""
        self._memory_opener = opener
        self._ensure_memory_action()

    def _ensure_memory_action(self) -> None:
        if self._memory_opener is None or self.memory_action is not None:
            return
        action = QAction("记忆库…", self.menu)
        action.setToolTip("打开记忆库窗（只读 v0：查看长期记忆/关系/注入预览；不写 DB）")
        action.triggered.connect(self.request_memory)
        self.menu.insertAction(self._settings_sep, action)
        self.memory_action = action
        log.info("[ui] 托盘「记忆库…」入口已就绪（memory_opener 已注入；只读 v0）")

    def request_memory(self) -> None:
        """托盘「记忆库…」被触发：有 opener 调 opener；否则只发 ``memory_requested``。"""
        opener = self._memory_opener
        if callable(opener):
            try:
                opener()
            except Exception:                                    # noqa: BLE001
                log.exception("[ui] 托盘「记忆库」opener 执行失败（忽略）")
            return
        log.info("[ui] 托盘「记忆库」→ memory_requested 信号（未注入 memory_opener）")
        self.memory_requested.emit()

    # ------------------------------------------------------------------ #
    # 显隐 / 状态同步（app 侧调用，不触发 toggle 信号）
    # ------------------------------------------------------------------ #
    def show(self) -> None:
        """显示托盘图标 + 打一行诊断（D-006e：用户看不到图标时要能区分是没 show 还是被系统收走）。"""
        if self._tray is None:
            log.warning("[ui] 托盘不可用（无 QSystemTrayIcon）→ 跳过 show；请用聊天窗任务栏图标/任务栏入口")
            return
        self._tray.show()
        self._log_tray_state()

    def _log_tray_state(self) -> None:
        """D-006e 证据日志：visible / iconNull / availableSizes；不可见时提示 ^ 溢出区。"""
        tray = self._tray
        if tray is None:
            return
        icon = tray.icon()
        sizes = [f"{s.width()}x{s.height()}" for s in icon.availableSizes()]
        visible = bool(tray.isVisible())
        log.info("[ui] 托盘已 show：visible=%s iconNull=%s availableSizes=%s",
                 visible, icon.isNull(), sizes)
        if not visible:
            log.warning("[ui] 托盘 isVisible()=False：Win11 可能把图标收进了任务栏 ^ 溢出区"
                        "（点 ^ 查看，或把它拖到任务栏固定）；聊天窗任务栏图标仍可用")

    def hide(self) -> None:
        if self._tray is not None:
            self._tray.hide()

    def show_message(self, title: str, message: str, *, ms: int = 3000) -> None:
        if self._tray is not None:
            self._tray.showMessage(str(title), str(message),
                                   QSystemTrayIcon.MessageIcon.Information, int(ms))

    def set_pet_visible(self, visible: bool) -> None:
        self._block(self.pet_action)
        self.pet_action.setChecked(bool(visible))
        self._unblock(self.pet_action)

    def set_muted(self, muted: bool) -> None:
        self._block(self.mute_action)
        self.mute_action.setChecked(bool(muted))
        self._unblock(self.mute_action)

    @property
    def icon(self) -> QIcon:
        """应用/窗口图标复用同一个（D-006e：托盘找不到时任务栏/Alt+Tab 至少有入口）。"""
        return self._icon

    @property
    def tray_available(self) -> bool:
        return self._tray is not None

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_chat_requested.emit()

    def _emit_open_chat(self, *_args) -> None:
        self.open_chat_requested.emit()

    def _emit_quit(self, *_args) -> None:
        self.quit_requested.emit()

    @staticmethod
    def _block(action: QAction) -> None:
        action.blockSignals(True)

    @staticmethod
    def _unblock(action: QAction) -> None:
        action.blockSignals(False)
