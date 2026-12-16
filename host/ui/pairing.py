# -*- coding: utf-8 -*-
"""手机端配对二维码面板 / 非模态弹窗（S8，PySide6 + ``qrcode`` 可选降级）。

设计约束（与 ``host/ui/console.py`` / ``host/ui/tokens.py`` 一致）：
* 非模态 ``QDialog``（``setModal(False)`` + ``show()``，不用阻塞式 ``exec()``）；
* 颜色/间距全部来自 :mod:`host.ui.tokens` 与全局 QSS 的 ``role`` / ``variant`` / ``tone``
  动态属性，本文件**不写裸 ``#rrggbb`` 色值**、**不写页面级 ``setStyleSheet``**；
* ``qrcode`` 延迟/可选导入：已安装时用 ``QPainter``/``QImage`` 渲染黑白清晰二维码
  （不强依赖 Pillow）；未安装时自动降级为可复制的 ``bandoripet://pair?data=...`` 文本 URI 展示。
"""

from __future__ import annotations

import importlib.util
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPalette, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from host.ui.tokens import LIGHT, SPACING

log = logging.getLogger("host.ui.pairing")

__all__ = [
    "PairingDialog",
    "has_qrcode",
    "open_pairing_dialog",
    "render_qr_matrix",
    "render_qr_pixmap",
]

QR_DISPLAY_PX = 228


def has_qrcode() -> bool:
    """检查 ``qrcode`` 是否已安装（无导入副作用）。"""
    return importlib.util.find_spec("qrcode") is not None


def render_qr_matrix(uri: str, *, border: int = 4) -> list[list[bool]] | None:
    """用 ``qrcode`` 生成布尔矩阵（纠错 M、白底黑块、留白 4 模块）。未安装则返回 ``None``。"""
    text = str(uri or "").strip()
    if not text:
        return None
    try:
        import qrcode  # noqa: PLC0415
        from qrcode.constants import ERROR_CORRECT_M  # noqa: PLC0415
    except ImportError:
        return None

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=1,
        border=max(1, int(border)),
    )
    qr.add_data(text)
    qr.make(fit=True)
    return [[bool(cell) for cell in row] for row in qr.get_matrix()]


def render_qr_pixmap(
    uri: str,
    *,
    size_px: int = QR_DISPLAY_PX,
    border: int = 4,
) -> QPixmap | None:
    """把配对 URI 渲染成清晰 ``QPixmap``；缺 ``qrcode`` 时返回 ``None`` 走文本降级。"""
    matrix = render_qr_matrix(uri, border=border)
    if not matrix:
        return None
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    if rows <= 0 or cols <= 0:
        return None

    image = QImage(cols, rows, QImage.Format.Format_RGB32)
    white = QColor(Qt.GlobalColor.white).rgb()
    black = QColor(Qt.GlobalColor.black).rgb()
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            image.setPixel(x, y, black if dark else white)

    target = max(cols, int(size_px))
    scale = max(1, target // cols)
    scaled = image.scaled(
        cols * scale,
        rows * scale,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    return QPixmap.fromImage(scaled)


def _token_color(name: str) -> QColor:
    return QColor(LIGHT[str(name)])


def _apply_light_palette(widget: QWidget) -> None:
    """显式浅色 QPalette（防止系统深色主题下文字与卡片底色冲突）。"""
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Window, _token_color("background"))
    palette.setColor(QPalette.ColorRole.WindowText, _token_color("foreground"))
    palette.setColor(QPalette.ColorRole.Base, _token_color("card"))
    palette.setColor(QPalette.ColorRole.AlternateBase, _token_color("card-muted"))
    palette.setColor(QPalette.ColorRole.Text, _token_color("foreground"))
    palette.setColor(QPalette.ColorRole.Button, _token_color("card"))
    palette.setColor(QPalette.ColorRole.ButtonText, _token_color("foreground"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, _token_color("muted-foreground"))
    palette.setColor(QPalette.ColorRole.Highlight, _token_color("secondary"))
    palette.setColor(QPalette.ColorRole.HighlightedText, _token_color("foreground"))
    widget.setPalette(palette)


class PairingDialog(QDialog):
    """手机端扫码配对面板（非模态；支持无 ``qrcode`` 文本 URI 降级）。"""

    refresh_requested = Signal()
    revoke_requested = Signal()
    closed_to_host = Signal()

    def __init__(
        self,
        bundle: Mapping[str, Any] | None = None,
        *,
        on_refresh: Callable[[], Mapping[str, Any] | None] | None = None,
        on_revoke: Callable[[], None] | None = None,
        qr_renderer: Callable[[str], QPixmap | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_refresh = on_refresh
        self._on_revoke = on_revoke
        self._qr_renderer = qr_renderer or render_qr_pixmap
        self._bundle: dict[str, Any] = {}
        self._expires_at: float = 0.0
        self._qr_mode: str = "empty"  # "qr" | "text_fallback" | "empty"

        self.setObjectName("CompanionPairingDialog")
        self.setWindowTitle("手机伴游配对")
        self.setModal(False)
        self.setProperty("role", "page")
        self.resize(480, 620)
        self.setMinimumSize(400, 500)
        self.setSizeGripEnabled(True)

        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._update_expiry_label)

        self._build_ui()
        _apply_light_palette(self)
        self.set_bundle(bundle)

    # ------------------------------------------------------------------ #
    # 构建界面
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        root.setSpacing(SPACING["sm"])

        self.title_label = QLabel("连接手机端（BandoriPet）", self)
        self.title_label.setObjectName("PairingTitle")
        self.title_label.setProperty("role", "h2")
        root.addWidget(self.title_label)

        self.subtitle_label = QLabel(
            "请确保手机与电脑在同一局域网内，使用手机端扫码或粘贴下方配对链接（一次性，120 秒有效）。",
            self,
        )
        self.subtitle_label.setObjectName("PairingSubtitle")
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setWordWrap(True)
        root.addWidget(self.subtitle_label)

        # 二维码 / 文本降级 / 空态展示卡片
        qr_card = QFrame(self)
        qr_card.setObjectName("PairingQrCard")
        qr_card.setProperty("role", "card")
        qr_layout = QVBoxLayout(qr_card)
        qr_layout.setContentsMargins(SPACING["md"], SPACING["md"], SPACING["md"], SPACING["md"])
        qr_layout.setSpacing(SPACING["sm"])

        self.qr_stack = QStackedWidget(qr_card)
        self.qr_stack.setObjectName("PairingQrStack")

        # 0: 图形二维码页
        qr_page = QWidget(qr_card)
        qr_page_layout = QVBoxLayout(qr_page)
        qr_page_layout.setContentsMargins(0, 0, 0, 0)
        qr_page_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label = QLabel(qr_page)
        self.qr_label.setObjectName("PairingQrPixmap")
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setMinimumSize(QR_DISPLAY_PX, QR_DISPLAY_PX)
        qr_page_layout.addWidget(self.qr_label)
        self.qr_stack.addWidget(qr_page)

        # 1: 缺 qrcode 文本降级页
        fallback_page = QFrame(qr_card)
        fallback_page.setObjectName("PairingTextFallback")
        fallback_page.setProperty("role", "card")
        fallback_page.setProperty("tone", "muted")
        fb_layout = QVBoxLayout(fallback_page)
        fb_layout.addStretch(1)
        self.fallback_title = QLabel("未安装 qrcode，已切换为文本配对链接", fallback_page)
        self.fallback_title.setProperty("role", "empty-title")
        self.fallback_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fallback_title.setWordWrap(True)
        self.fallback_hint = QLabel(
            "可安装 pip install qrcode 显示二维码，或直接复制下方 bandoripet://pair 链接到手机端手动导入。",
            fallback_page,
        )
        self.fallback_hint.setProperty("role", "empty-body")
        self.fallback_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fallback_hint.setWordWrap(True)
        fb_layout.addWidget(self.fallback_title)
        fb_layout.addWidget(self.fallback_hint)
        fb_layout.addStretch(1)
        self.qr_stack.addWidget(fallback_page)

        # 2: 空态页
        empty_page = QFrame(qr_card)
        empty_page.setObjectName("PairingEmptyView")
        empty_page.setProperty("role", "card")
        empty_page.setProperty("tone", "muted")
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.addStretch(1)
        empty_title = QLabel("暂无可用配对码", empty_page)
        empty_title.setProperty("role", "empty-title")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_body = QLabel("请点击「刷新配对码」生成新的一次性配对令牌。", empty_page)
        empty_body.setProperty("role", "empty-body")
        empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_body.setWordWrap(True)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_body)
        empty_layout.addStretch(1)
        self.qr_stack.addWidget(empty_page)

        self._qr_page = qr_page
        self._fallback_page = fallback_page
        self._empty_page = empty_page

        qr_layout.addWidget(self.qr_stack)

        self.expiry_label = QLabel("", qr_card)
        self.expiry_label.setObjectName("PairingExpiry")
        self.expiry_label.setProperty("role", "caption")
        self.expiry_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_layout.addWidget(self.expiry_label)

        root.addWidget(qr_card, 1)

        # 连接信息与 URI 拷贝卡片
        info_card = QFrame(self)
        info_card.setObjectName("PairingInfoCard")
        info_card.setProperty("role", "card")
        info_card.setProperty("tone", "muted")
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])
        info_layout.setSpacing(SPACING["xs"])

        self.endpoint_label = QLabel("地址：-", info_card)
        self.endpoint_label.setObjectName("PairingEndpoint")
        self.endpoint_label.setProperty("role", "hint")
        self.endpoint_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(self.endpoint_label)

        self.pin_label = QLabel("TLS 指纹（pinSha256）：-", info_card)
        self.pin_label.setObjectName("PairingPin")
        self.pin_label.setProperty("role", "caption")
        self.pin_label.setWordWrap(True)
        self.pin_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(self.pin_label)

        uri_row = QHBoxLayout()
        uri_row.setSpacing(SPACING["xs"])
        self.uri_edit = QLineEdit(info_card)
        self.uri_edit.setObjectName("PairingUriEdit")
        self.uri_edit.setReadOnly(True)
        self.uri_edit.setPlaceholderText("bandoripet://pair?data=...")
        self.copy_button = QPushButton("复制链接", info_card)
        self.copy_button.setObjectName("PairingCopyButton")
        self.copy_button.clicked.connect(self.copy_uri)
        uri_row.addWidget(self.uri_edit, 1)
        uri_row.addWidget(self.copy_button)
        info_layout.addLayout(uri_row)

        root.addWidget(info_card)

        # 底部操作栏
        footer = QHBoxLayout()
        footer.setSpacing(SPACING["sm"])
        self.device_status_label = QLabel("当前已连接设备：0", self)
        self.device_status_label.setObjectName("PairingDeviceStatus")
        self.device_status_label.setProperty("role", "hint")

        self.refresh_button = QPushButton("刷新配对码", self)
        self.refresh_button.setObjectName("PairingRefreshButton")
        self.refresh_button.setProperty("variant", "primary")
        self.refresh_button.clicked.connect(self.request_refresh)

        self.revoke_button = QPushButton("断开设备", self)
        self.revoke_button.setObjectName("PairingRevokeButton")
        self.revoke_button.setProperty("variant", "ghost")
        self.revoke_button.clicked.connect(self.request_revoke)

        self.close_button = QPushButton("关闭", self)
        self.close_button.setObjectName("PairingCloseButton")
        self.close_button.setProperty("variant", "ghost")
        self.close_button.clicked.connect(self.close)

        footer.addWidget(self.device_status_label, 1)
        footer.addWidget(self.refresh_button)
        footer.addWidget(self.revoke_button)
        footer.addWidget(self.close_button)
        root.addLayout(footer)

    # ------------------------------------------------------------------ #
    # 对外状态更新
    # ------------------------------------------------------------------ #
    @property
    def qr_mode(self) -> str:
        """当前展示模式：``"qr"`` / ``"text_fallback"`` / ``"empty"``。"""
        return self._qr_mode

    def set_bundle(self, bundle: Mapping[str, Any] | None) -> None:
        """注入配对数据（``uri/hosts/port/pinSha256/expiresAt``）并刷新画面。"""
        self._bundle = dict(bundle or {})
        uri = str(self._bundle.get("uri") or "").strip()
        payload = self._bundle.get("payload")
        if not isinstance(payload, Mapping):
            payload = {}

        hosts = self._bundle.get("hosts") or payload.get("hosts") or []
        port = self._bundle.get("port") or payload.get("port") or ""
        pin = str(self._bundle.get("pinSha256") or payload.get("pinSha256") or "").strip()
        try:
            self._expires_at = float(
                self._bundle.get("expiresAt") or payload.get("expiresAt") or 0.0
            )
        except (TypeError, ValueError):
            self._expires_at = 0.0

        self.uri_edit.setText(uri)
        self.copy_button.setEnabled(bool(uri))
        host_text = ", ".join(str(h) for h in hosts) if isinstance(hosts, (list, tuple)) else str(hosts)
        self.endpoint_label.setText(
            f"地址：{host_text or '-'} : {port or '-'}"
        )
        self.pin_label.setText(f"TLS 指纹（pinSha256）：{pin or '-'}")

        if not uri:
            self.qr_label.clear()
            self.qr_stack.setCurrentWidget(self._empty_page)
            self._qr_mode = "empty"
            self._countdown_timer.stop()
            self.expiry_label.setText("")
            return

        pixmap = None
        try:
            pixmap = self._qr_renderer(uri)
        except Exception as exc:  # noqa: BLE001
            log.warning("[pairing] 二维码渲染失败，切换文本降级：%s", exc)
            pixmap = None

        if pixmap is not None and not pixmap.isNull():
            self.qr_label.setPixmap(pixmap)
            self.qr_stack.setCurrentWidget(self._qr_page)
            self._qr_mode = "qr"
        else:
            self.qr_label.clear()
            self.qr_stack.setCurrentWidget(self._fallback_page)
            self._qr_mode = "text_fallback"

        self._update_expiry_label()
        if self._expires_at > 0 and self.isVisible():
            self._countdown_timer.start()

    def set_connected_devices(self, devices: list[Any] | tuple[Any, ...]) -> None:
        items = list(devices or ())
        self.device_status_label.setText(f"当前已连接设备：{len(items)}")
        self.revoke_button.setEnabled(bool(items))

    def copy_uri(self) -> bool:
        uri = self.uri_edit.text().strip()
        if not uri:
            return False
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(uri)
        self.expiry_label.setText("已复制配对链接到剪贴板")
        return True

    def request_refresh(self) -> None:
        self.refresh_requested.emit()
        if callable(self._on_refresh):
            try:
                bundle = self._on_refresh()
            except Exception:  # noqa: BLE001
                log.exception("[pairing] 刷新配对码回调异常")
                return
            if bundle is not None:
                self.set_bundle(bundle)

    def request_revoke(self) -> None:
        self.revoke_requested.emit()
        if callable(self._on_revoke):
            try:
                self._on_revoke()
            except Exception:  # noqa: BLE001
                log.exception("[pairing] 断开设备回调异常")

    def _update_expiry_label(self) -> None:
        if self._expires_at <= 0:
            self.expiry_label.setText("")
            return
        remaining = int(self._expires_at - time.time())
        if remaining <= 0:
            self.expiry_label.setText("配对码已过期，请点击「刷新配对码」")
            self._countdown_timer.stop()
        else:
            self.expiry_label.setText(f"配对码剩余有效时间：{remaining} 秒")

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if self._expires_at > time.time():
            self._countdown_timer.start()
            self._update_expiry_label()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._countdown_timer.stop()
        event.ignore()
        self.hide()
        self.closed_to_host.emit()

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


def open_pairing_dialog(
    bundle: Mapping[str, Any] | None = None,
    *,
    on_refresh: Callable[[], Mapping[str, Any] | None] | None = None,
    on_revoke: Callable[[], None] | None = None,
    parent: QWidget | None = None,
    activate: bool = True,
) -> PairingDialog:
    """**非模态**打开手机配对二维码面板（``show()``，不阻塞主循环）。"""
    dialog = PairingDialog(
        bundle=bundle,
        on_refresh=on_refresh,
        on_revoke=on_revoke,
        parent=parent,
    )
    if activate:
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        dialog.show()
        dialog.setWindowState(dialog.windowState() & ~Qt.WindowState.WindowMinimized)
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()
    else:
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        dialog.show()
        dialog.raise_()
    return dialog
