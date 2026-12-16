# -*- coding: utf-8 -*-
"""聊天窗（「打字框」）：语境栏 + 对话区 + 输入区。

设计（design-ui-console §2.3 / v1.1.0 P0）
-----------------------------------------
* 980×700（最小 760×560）：「左侧 248px 语境栏 + 右侧对话区」；
* 左栏：圆形头像「真」、角色名、模型/语音/记忆**静态文字**状态、导航入口、版本号；
* 右栏：顶栏「对话」+ 状态 pill、消息区（保留 ``QTextEdit`` 文本流）、空态、
  圆角输入容器 + 发送/打断 + 提示行；
* 样式一律走 :mod:`host.ui.tokens` 的全局 QSS + 属性选择器
  （``QLabel[role=...]`` / ``QPushButton[variant=...]`` / ``QFrame[role=card]``），
  本文件不写裸 ``#rrggbb``，也不对窗口做页面级样式表；
* 头像 / 状态 pill 这类全局 QSS 未覆盖的原子用 ``QPainter`` + token 取色。

必须保留的语义（历史回归，见 tests/test_ui_s6.py / test_ui_accept_s6.py）
-----------------------------------------------------------------------
* 纯 Qt 控件，**不认识 asyncio / Integration**：只发 ``message_submitted`` /
  ``interrupt_requested`` / ``closed_to_tray`` / ``new_chat_requested`` /
  ``update_requested`` / ``memory_requested`` / ``settings_requested`` /
  ``console_requested`` 这些公开信号（左栏「控制台」为 v1.1.0 新增）；
* ``history`` 仍是 ``QTextEdit`` 文本流，``toPlainText()`` 里始终有
  「你：…」「仓田真白：…」；流式增量追加到最后一条助手正文；
* 收尾仍用权威 ``final_text`` **整段替换**流式正文（task-20：修「部分字缺失」），
  ``assistant_final`` 先于 TTS 的路径不变（``end_stream(reply)``）；
* 关主窗 = 隐藏到托盘（``closeEvent`` 里 ``event.ignore(); hide()``），进程不退出。

状态机（P0）
------------
``idle → sending → streaming → idle``：

* ``submit_text`` / 语音 ``append_user`` → ``sending``：发送按钮禁用，输入框仍可编辑；
* ``begin_stream`` → ``streaming``：顶栏显示「正在输入…」，发送继续禁用；
* ``end_stream``（含权威终稿替换）→ ``idle``：发送恢复、提示隐藏；
* 正常 ``turn_done`` 的最终校正仍由 ``host/ui/app.py::_finish_stream`` 调
  ``end_stream(reply)``，本文件不改这段语义。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtCore import QEvent, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPalette,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from host.ui.theme import current_palette, current_theme
from host.ui.tokens import FONT_SIZES, LIGHT, SPACING

__all__ = ["ChatComposer", "ChatWindow"]

log = logging.getLogger("host.ui.chat")

try:                                                               # 版本号只用于左栏页脚
    from shared.version import __version__ as APP_VERSION
except Exception:                                                  # noqa: BLE001
    APP_VERSION = "1.1.0"

#: D-006f：IME 组合态**时间窗自愈**阈值（秒）。真实组合中 IME 事件很密（每次按键/N 次
#: preedit 更新，间隔远小于 1.5s）；若 ``_composing`` 还挂着但超过这么久没有任何 IME
#: 事件，判定为**陈旧组合态**（某些 IME 在同一焦点内结束组合却不发空 preedit/commit
#: 事件 → ``_composing`` 永久 True → Enter 一直变换行）。此时清状态、Enter 恢复发送。
#: OR 主判据方向不变（``_composing`` 或 ``isVisible()`` 任一成立就让 Enter 给输入法）。
IME_STALE_SECS = 1.5

#: 空态通知行的**文本上限**（字符）：提示累积过多时只保留最近一段（前面加 ``…``），
#: 避免无限刷屏。历史区仍保留完整系统行（``append_system`` 走 history）。
#: 真正“显示多少”还会按空态可用高度自适应（见 ``_fit_empty_notice``）。
EMPTY_NOTICE_MAX_CHARS = 600

#: 状态机（P0）：idle 可发送；sending 等首个 delta；streaming 正在收流。
STATE_IDLE = "idle"
STATE_SENDING = "sending"
STATE_STREAMING = "streaming"
STATES = (STATE_IDLE, STATE_SENDING, STATE_STREAMING)

#: 「sending」看门狗：``submit_text`` 之后如果后端连首个 delta / turn_done 都没来
#: （例如 ``UiBridge.on_user_text`` 在启动未就绪时提前 return），发送按钮不会永久禁用。
#: 正常回合首个 delta 通常远快于此；触发时只恢复 idle 并记日志，不伪造回复。
SENDING_WATCHDOG_MS = 90_000

#: 兼容保留的默认浅色常量（运行期按当前生效主题动态取色，不再死绑 LIGHT）。
TEXT_COLOR = QColor(LIGHT["foreground"])
BASE_COLOR = QColor(LIGHT["card"])
PLACEHOLDER_COLOR = QColor(LIGHT["muted-foreground"])
HIGHLIGHT_COLOR = QColor(LIGHT["secondary"])
HIGHLIGHTED_TEXT_COLOR = QColor(LIGHT["foreground"])


def apply_explicit_text_palette(widget: QTextEdit, *, theme: str | None = None) -> None:
    """给文本控件设**显式** QPalette（D-006e）：防止系统深色主题覆盖文字/光标/占位色。

    至少落这 5 个角色：``Text``（正文 + 光标色）、``Base``（背景）、``PlaceholderText``、
    ``Highlight``、``HighlightedText``。颜色按当前生效主题（``light`` / ``dark``）
    动态取自 :mod:`host.ui.tokens`。
    """
    pal = current_palette(theme)
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Text, QColor(pal["foreground"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(pal["card"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(pal["muted-foreground"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(pal["secondary"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(pal["foreground"]))
    widget.setPalette(palette)


#: task-20（用户 2026-11-23「聊天框里回复字体缺失/部分字缺失」）：
#: 流式纯文本原先用**不带字体族**的 ``QTextCharFormat``（只有颜色/粗细），
#: 高 DPI / 系统字体替换（Windows 深色主题、不同中文字体）时字形可能与富文本行不一致
#: 甚至落到缺字形的回退字体上。这里显式给「系统 UI 字体 + 常见 CJK 字体」的**回退链**。
_BODY_FONT_FAMILIES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "Segoe UI",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Noto Sans SC",
)


def _body_font_families() -> list[str]:
    """正文兜底字体族链（系统 UI 字体优先；取不到也不抛，交给 Qt 默认）。"""
    families: list[str] = []
    try:
        app = QApplication.instance()
        family = str(app.font().family() if app is not None else "").strip()
    except Exception:                                          # noqa: BLE001
        family = ""
    if family:
        families.append(family)
    for name in _BODY_FONT_FAMILIES:
        if name not in families:
            families.append(name)
    return families


class _AvatarBadge(QWidget):
    """圆形头像「真」：全局 QSS 没有 avatar 组件，这里用 QPainter + token 取色。"""

    def __init__(self, text: str = "真", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = str(text or "真")
        self._theme: str | None = None
        self.setObjectName("ChatAvatar")
        self.setFixedSize(56, 56)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip("真白（角色头像）")

    def set_theme(self, theme: str | None = None) -> None:
        self._theme = theme
        self.update()

    def text(self) -> str:
        return self._text

    def paintEvent(self, event) -> None:                       # noqa: N802 —— Qt 命名
        pal = current_palette(self._theme)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["accent"]))
            painter.drawEllipse(rect)
            font = QFont(self.font())
            font.setPixelSize(int(FONT_SIZES["xl"]))
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(pal["primary-foreground"]))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)
        finally:
            painter.end()


class _StatusPill(QWidget):
    """顶栏状态胶囊（在线/等待/正在输入）；token 取色，圆角由绘制半径决定。"""

    def __init__(self, text: str = "在线", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = str(text or "在线")
        self._theme: str | None = None
        self.setObjectName("ChatStatusPill")
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        font = QFont(self.font())
        font.setPixelSize(int(FONT_SIZES["sm"]))
        self.setFont(font)

    def set_theme(self, theme: str | None = None) -> None:
        self._theme = theme
        self.update()

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:                     # noqa: N802 —— Qt 命名
        self._text = str(text or "")
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:                               # noqa: N802 —— Qt 命名
        width = self.fontMetrics().horizontalAdvance(self._text) + 34
        return QSize(max(64, width), 26)

    def paintEvent(self, event) -> None:                       # noqa: N802 —— Qt 命名
        pal = current_palette(self._theme)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = rect.height() / 2.0
            painter.setPen(QColor(pal["success"]))
            painter.setBrush(QColor(pal["success-background"]))
            painter.drawRoundedRect(rect, radius, radius)

            # 小圆点 + 文本，颜色 use token（success）
            dot = 6.0
            center_y = rect.center().y()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["success"]))
            painter.drawEllipse(QRectF(rect.left() + 12.0, center_y - dot / 2.0, dot, dot))
            painter.setPen(QColor(pal["success"]))
            painter.drawText(rect.adjusted(22.0, 0.0, -10.0, 0.0),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             self._text)
        finally:
            painter.end()


class ChatComposer(QTextEdit):
    """聊天输入框（D-006：**不是 QLineEdit**，照移植源码 ``ChatComposerTextEdit`` 做）。

    为什么必须是 ``QTextEdit`` 子类（directive D-006 / S1 查证）：
    * frameless / 无激活窗口组合下 ``QLineEdit`` 的 IME 候选窗问题最多；``QTextEdit`` 更稳；
    * 输入框要支持 **Shift+Enter 换行**（多行输入），``QLineEdit`` 做不到；
    * 源码在 **控件本体 + ``viewport()`` 各装一次 eventFilter**——只装本体时
      ``QAbstractScrollArea`` 的 viewport 会先吃掉 IME 组合/鼠标事件，行为会飘。

    发送规则（与源码一致）：**Enter 发送 / Ctrl+Enter 也发送 / Shift+Enter 换行**；
    IME 组合中不拦 Enter，交给输入法上屏。

    IME 组合态判定（D-006h，**真机证据后定稿**）：**Enter 拦截只认 ``_composing``**
    （preedit/commit 事件直连）+ **1.5s 时间窗自愈**（D-006f）。``QInputMethod.isVisible()``
    **只写诊断日志、不参与决策** —— 真机日志实测它长期为 True（用户没在组合时也是 True），
    若拿它拦 Enter 会**永久换行**（证据：``logs/run-20261117-194752.log`` @19:50:07
    ``[ui] Enter 判定：composing=False imeVisible=True stale=False → newline``）。
    Qt 文档：``isVisible()`` 主要给虚拟键盘路径用，Windows 原生 IME 不可靠。
    组合结束由 ``inputMethodEvent`` 的 ``preeditString``/``commitString`` + ``take_text()``/``FocusOut``
    负责清 ``_composing``；每次 Enter 判定打一行 ``[ui] Enter 判定：… → send/newline`` 日志（含 imeVisible 诊断字段）。
    """

    submit_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ChatInput")
        self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setPlaceholderText("打字给真白…（Enter 发送 / Shift+Enter 换行 / Esc 打断）")
        self.setFixedHeight(64)
        apply_explicit_text_palette(self)      # D-006e：深色模式下也强制深字浅底 + 可见光标
        self._composing = False
        #: 最近一次 IME 事件的时间（monotonic；D-006f 时间窗自愈用，0.0 = 从未收到）
        self._last_ime_event_ts = 0.0
        # 源码 chat_window.py:2251/2253 同款：**两处各装一次**
        self.installEventFilter(self)
        self.viewport().installEventFilter(self)

    # -- IME 组合态：主判据 _composing + 时间窗自愈（D-006f）+ 诊断（D-006h）-----
    def _ime_visible(self) -> bool:
        """``QInputMethod.isVisible()`` —— **只作 Enter 判定日志的诊断字段，不参与决策**（D-006h）。

        真机证据：它长期为 True（``logs/run-20261117-194752.log`` @19:50:07「composing=False
        imeVisible=True … → newline」把用户 Enter 变成了永久换行）。Qt 文档也说明该属性主要给
        虚拟键盘路径用，Windows 原生 IME 不可靠。取不到平台信息时返回 False。
        """
        try:
            im = QGuiApplication.inputMethod()
            if im is None:
                return False
            return bool(im.isVisible())
        except Exception:                                          # noqa: BLE001
            return False

    def _ime_state(self) -> tuple[bool, bool, bool]:
        """返回 ``(composing, ime_visible, stale)``：Enter 决策 + 诊断日志共用。

        ``composing`` 是**时间窗自愈后**的有效组合态：``_composing`` 为 True 但
        ``_last_ime_event_ts`` 距今超过 ``IME_STALE_SECS`` → 判陈旧（清 ``_composing``、
        返回 composing=False、stale=True），Enter 恢复发送。
        ``ime_visible`` **仅供日志**（D-006h：不参与 Enter 决策）。
        """
        composing = bool(self._composing)
        ime_visible = bool(self._ime_visible())
        stale = False
        if composing:
            silent = time.monotonic() - float(self._last_ime_event_ts)
            if silent > IME_STALE_SECS:
                # D-006f：组合中 IME 事件很密；静默超过阈值 = 组合其实已结束但状态残留
                self._composing = False
                composing = False
                stale = True
                log.debug("[ui] IME 组合态已 %.1fs 无事件（>%.1fs）→ 判陈旧并清状态，Enter 恢复发送",
                          silent, IME_STALE_SECS)
        return composing, ime_visible, stale

    def ime_composing(self) -> bool:
        """当前是否仍在 IME 组合中（Enter 要不要让给输入法）—— **只看 ``_composing``**（D-006h）。

        * **唯一判据**：``_composing``（preedit/commit 事件直连）为 True，且带**时间窗自愈**
          （D-006f：超过 ``IME_STALE_SECS`` 无任何 IME 事件 → 判陈旧、清状态、放行 Enter）；
        * ``QInputMethod.isVisible()`` **不再参与**（D-006h：真机实测长期 True，用它拦 Enter
          会让用户 Enter 永久换行；真实组合已由 preedit/commit 事件覆盖）。
        """
        composing, _ime_visible, _stale = self._ime_state()
        return bool(composing)

    def focusOutEvent(self, event) -> None:                       # noqa: N802 —— Qt 命名
        """失焦即清组合态（D-006c 安全出口）：IME 组合不会跨焦点存活。

        这是「陈旧 ``_composing`` 卡死」的唯一兜底出口：失焦后 Enter 一定能发送，
        同时不需要拿平台相关的 ``isVisible()`` 去否定主判据。
        """
        self._composing = False
        super().focusOutEvent(event)

    def inputMethodEvent(self, event) -> None:                    # noqa: N802 —— Qt 命名
        """IME 事件直连（比 eventFilter 更准）：``commitString`` 上屏 = 组合结束。

        同时刷新 ``_last_ime_event_ts``（D-006f 时间窗自愈的基础：组合中事件很密）。

        事件语义：
        * ``preeditString`` 非空 → 组合进行中；
        * ``preeditString`` 为空（无论是否带 ``commitString``）→ 组合结束 / 本就没组合；
        * 两者都非空（提交后紧接新一轮组合）→ 仍算组合中。
        """
        self._last_ime_event_ts = time.monotonic()
        preedit = str(event.preeditString() or "")
        commit = str(event.commitString() or "")
        if commit and not preedit:
            self._composing = False                               # 上屏事件：组合已结束
        else:
            self._composing = bool(preedit)
        super().inputMethodEvent(event)

    # -- eventFilter：Enter 发送 / Shift+Enter 换行 / IME 组合放行 -------------
    def eventFilter(self, obj, event) -> bool:                    # noqa: N802 —— Qt 命名
        etype = event.type()
        if etype == QEvent.Type.InputMethod:                      # IME 组合态跟踪
            self._last_ime_event_ts = time.monotonic()            # D-006f：记录事件时间
            preedit = str(getattr(event, "preeditString", lambda: "")() or "")
            self._composing = bool(preedit)
            return False                                          # 绝不吞 IME 事件
        if etype == QEvent.Type.FocusOut:                         # D-006c 安全出口
            self._composing = False                               # 失焦即清组合态（不吞事件）
            return False
        if etype == QEvent.Type.KeyPress:
            key = int(event.key())
            mods = event.modifiers()
            if key in (int(Qt.Key.Key_Return), int(Qt.Key.Key_Enter)):
                composing, ime_visible, stale = self._ime_state()  # D-006f：带时间窗自愈
                # D-006h：**只认 composing**。imeVisible 仅进日志 —— 真机证据
                # logs/run-20261117-194752.log@19:50:07「composing=False imeVisible=True → newline」
                # 说明 Qt 在 Windows 原生 IME 下会长期报 visible=True，拿它拦 Enter = 永久换行。
                if composing:
                    # D-006f 可诊断日志：用户再复现时 logs/run-*.log 能直接看到判定原因
                    log.info("[ui] Enter 判定：composing=%s imeVisible=%s stale=%s → newline"
                             "（IME 组合中，让给输入法）", composing, ime_visible, stale)
                    return False                                  # 真实组合中：让输入法上屏
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    log.info("[ui] Enter 判定：composing=%s imeVisible=%s stale=%s → newline"
                             "（Shift+Enter）", composing, ime_visible, stale)
                    return False                                  # Shift+Enter → 换行
                log.info("[ui] Enter 判定：composing=%s imeVisible=%s stale=%s → send",
                         composing, ime_visible, stale)
                self.submit_requested.emit()                      # Enter / Ctrl+Enter → 发送
                return True
        return super().eventFilter(obj, event)

    # -- 给 ChatWindow 用 ---------------------------------------------------
    def take_text(self) -> str:
        """取走输入框文本（发送路径）：顺带清 IME 组合态（D-006f：发送成功即组合终结）。"""
        text = self.toPlainText().strip()
        self.clear()
        self._composing = False
        return text

    def focus_in(self) -> None:
        """showEvent 后下一轮事件循环再抢焦点（D-006 第 3 条：singleShot(0)）。"""
        QTimer.singleShot(0, self._do_focus)

    def _do_focus(self) -> None:
        self.setFocus(Qt.FocusReason.OtherFocusReason)


class ChatWindow(QWidget):
    """聊天主窗（语境栏 + 对话区 + 输入 + 流式状态机 + 打断 + 新聊天）。"""

    message_submitted = Signal(str)
    interrupt_requested = Signal()
    closed_to_tray = Signal()
    #: task-22（用户 2026-11-23 需求「开启新聊天」）：点「新聊天」按钮 → 由 UiBridge 调后端
    #: ``Integration.start_new_conversation()``（新 conversation 行；旧会话保留；长期记忆不受影响），
    #: 后端完成后 ``_notify_new_chat`` → UI 清屏。
    new_chat_requested = Signal()
    #: 显式「检查更新」：不在后台轮询；由 UiBridge 转 asyncio 线程查 GitHub Release。
    update_requested = Signal()
    #: 左栏「记忆库 / 设置」：接到 UiBridge 的既有窗口入口。
    memory_requested = Signal()
    settings_requested = Signal()
    #: 左栏「控制台」（v1.1.0）：打开独立非模态控制台窗（预览当前模型包动作/表情）。
    console_requested = Signal()
    #: 重播某条已发声助手消息的语音（payload: dict，含 text/cache_key/style_caption/speed）。
    replay_requested = Signal(object)

    def __init__(self, display_name: str = "仓田真白", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.display_name = str(display_name or "仓田真白")
        self._state = STATE_IDLE
        #: 是否已有真正的会话内容（用户/助手消息）。系统提示不算，否则启动时
        #: ``app.py`` 的「启动中…」会立刻把空态盖掉（空态在真机就永远看不到）。
        self._has_conversation = False
        #: 空态通知的**完整文本**（最近 EMPTY_NOTICE_MAX_CHARS 字）；控件上显示的可能是
        #: 按可用高度裁过开头的副本，窗口变大时再从这里恢复（见 ``_fit_empty_notice``）。
        self._empty_notice_full = ""
        self._streaming = False
        self._theme: str | None = None
        self._normal_fmt: QTextCharFormat | None = None
        #: task-20：当前流式正文的起点（文档字符位置，即「真白：」之后）——
        #: ``end_stream(final_text)`` 用它把流式正文**整段替换**成权威最终文本。
        self._stream_start_pos: int | None = None
        #: showEvent 里是否把焦点给输入框。用户动作路径 True（D-006）；
        #: 启动路径 False（D-006b：可见但不抢焦点）。
        self._focus_on_show = True
        #: sending 状态看门狗（异常/未就绪时避免发送按钮永久禁用）
        self._sending_watchdog = QTimer(self)
        self._sending_watchdog.setSingleShot(True)
        self._sending_watchdog.timeout.connect(self._on_sending_timeout)
        #: 重播语音条目与状态提示（2026-12-16）
        self._replay_entries: dict[str, dict[str, Any]] = {}
        self._replay_seq: int = 0
        self._assistant_records: list[dict[str, Any]] = []
        self._replay_status_timer = QTimer(self)
        self._replay_status_timer.setSingleShot(True)
        self._replay_status_timer.timeout.connect(self._clear_replay_status)

        self.setObjectName("ChatRoot")
        self.setProperty("role", "page")
        self.setWindowTitle(f"BandoriPet · {self.display_name}")
        self.setMinimumSize(760, 560)                  # P0：980×700 / min 760×560
        self.resize(980, 700)
        self._build_ui()
        self._set_state(STATE_IDLE)

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        root.setSpacing(SPACING["lg"])

        self.sidebar = self._build_sidebar()
        root.addWidget(self.sidebar)

        main = QWidget(self)
        main.setObjectName("ChatMain")
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(SPACING["md"])
        main_layout.addLayout(self._build_header())
        main_layout.addWidget(self._build_body(), 1)
        main_layout.addWidget(self._build_composer())
        root.addWidget(main, 1)

        # 信号接线（对象名 / 属性名均对外保持）
        self.input.submit_requested.connect(self.submit_from_input)
        self.input.textChanged.connect(self._on_input_changed)
        self.send_button.clicked.connect(self.submit_from_input)
        self.interrupt_button.clicked.connect(self._on_interrupt)
        self.new_chat_button.clicked.connect(self._on_new_chat)
        self.update_button.clicked.connect(self.update_requested.emit)
        self.memory_button.clicked.connect(self.memory_requested.emit)
        self.console_button.clicked.connect(self.console_requested.emit)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        for button in self.quick_question_buttons:
            question = button.text()
            button.clicked.connect(
                lambda _checked=False, q=question: self.submit_text(q))
        QShortcut(QKeySequence("Escape"), self, activated=self._on_interrupt)
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self._on_interrupt)

    def _build_sidebar(self) -> QFrame:
        side = QFrame(self)
        side.setObjectName("ChatSidebar")
        side.setProperty("role", "card")
        side.setProperty("tone", "muted")
        side.setFixedWidth(248)                        # P0：左栏 248px

        layout = QVBoxLayout(side)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"],
                                  SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["sm"])

        top = QHBoxLayout()
        top.setSpacing(SPACING["md"])
        self.avatar = _AvatarBadge("真", side)
        name_col = QVBoxLayout()
        name_col.setContentsMargins(0, 0, 0, 0)
        name_col.setSpacing(SPACING["xs"])
        self.name_label = QLabel(self.display_name, side)
        self.name_label.setObjectName("ChatName")
        self.name_label.setProperty("role", "h2")
        self.subtitle_label = QLabel("Mashiro · 灰蓝角色", side)
        self.subtitle_label.setProperty("role", "hint")
        name_col.addWidget(self.name_label)
        name_col.addWidget(self.subtitle_label)
        top.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(name_col, 1)
        layout.addLayout(top)

        layout.addSpacing(SPACING["sm"])
        section = QLabel("状态", side)
        section.setProperty("role", "caption")
        layout.addWidget(section)
        # P0：模型/语音/记忆只做文字静态占位，不新增任何后端调用。
        self.status_model = QLabel("模型 · 已接入", side)
        self.status_model.setObjectName("ChatStatusModel")
        self.status_model.setProperty("role", "hint")
        self.status_voice = QLabel("语音 · 可用", side)
        self.status_voice.setObjectName("ChatStatusVoice")
        self.status_voice.setProperty("role", "hint")
        self.status_memory = QLabel("记忆 · 已开启", side)
        self.status_memory.setObjectName("ChatStatusMemory")
        self.status_memory.setProperty("role", "hint")
        for label in (self.status_model, self.status_voice, self.status_memory):
            layout.addWidget(label)

        layout.addSpacing(SPACING["sm"])
        nav = QLabel("导航", side)
        nav.setProperty("role", "caption")
        layout.addWidget(nav)
        self.dialogue_nav = QLabel("● 对话", side)
        self.dialogue_nav.setObjectName("ChatNavDialogue")
        self.dialogue_nav.setProperty("role", "h3")
        self.dialogue_nav.setProperty("tone", "accent")
        self.dialogue_nav.setAlignment(Qt.AlignmentFlag.AlignLeft
                                       | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.dialogue_nav)

        self.memory_button = QPushButton("记忆库", side)
        self.memory_button.setObjectName("ChatMemoryNav")
        self.memory_button.setProperty("variant", "ghost")
        self.memory_button.setToolTip("打开记忆库（查看与管理长期记忆、关系状态与注入预览）")
        self.memory_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.memory_button, 0, Qt.AlignmentFlag.AlignLeft)

        # 控制台（v1.1.0）：独立非模态窗，预览当前模型包单个动作/表情；10 秒后恢复待机。
        self.console_button = QPushButton("控制台", side)
        self.console_button.setObjectName("ChatConsoleNav")
        self.console_button.setProperty("variant", "ghost")
        self.console_button.setToolTip(
            "控制台：预览当前模型包的动作 / 表情（10 秒后自动恢复待机；不显示运行日志）")
        self.console_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.console_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.settings_button = QPushButton("设置", side)
        self.settings_button.setObjectName("ChatSettingsNav")
        self.settings_button.setProperty("variant", "ghost")
        self.settings_button.setToolTip("打开设置窗（角色模型、LLM、语音、感知主动与显示设置）")
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignLeft)

        layout.addStretch(1)

        # 既要保留既有入口（真机回归要求「检查更新」不能丢），也要保留 objectName。
        self.update_button = QPushButton("检查更新", side)
        self.update_button.setObjectName("ChatCheckUpdate")
        self.update_button.setProperty("variant", "ghost")
        self.update_button.setToolTip(
            "显式检查 GitHub 最新 Release；发现新版本后下载、校验并迁移旧数据"
            "（聊天/语音包/ASR/日志；不迁移旧模型包）")
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.update_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.new_chat_button = QPushButton("新聊天", side)
        self.new_chat_button.setObjectName("ChatNewChat")
        self.new_chat_button.setProperty("variant", "primary")
        self.new_chat_button.setToolTip(
            "开始新聊天：清空聊天窗显示；旧会话与长期记忆都保留，之后的对话照常回忆")
        self.new_chat_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.new_chat_button)

        self.version_label = QLabel(f"v{APP_VERSION}", side)
        self.version_label.setObjectName("ChatVersion")
        self.version_label.setProperty("role", "caption")
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.version_label)
        return side

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(SPACING["md"])
        title = QLabel("对话", self)
        title.setObjectName("ChatHeaderTitle")
        title.setProperty("role", "h2")
        # 「正在输入…」状态在 begin_stream 时显示（P0 状态机可见反馈）。
        self.typing_label = QLabel("正在输入…", self)
        self.typing_label.setObjectName("ChatTyping")
        self.typing_label.setProperty("role", "caption")
        self.typing_label.setProperty("tone", "accent")
        self.typing_label.setVisible(False)
        self.status_pill = _StatusPill("在线", self)
        header.addWidget(title)
        header.addWidget(self.typing_label)
        header.addStretch(1)
        header.addWidget(self.status_pill)
        return header

    def _build_body(self) -> QStackedWidget:
        self.body_stack = QStackedWidget(self)
        self.body_stack.setObjectName("ChatBody")
        self.empty_state = self._build_empty_state()
        self.history = QTextEdit(self)
        self.history.setObjectName("ChatHistory")
        self.history.setReadOnly(True)
        self.history.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.history.viewport().setMouseTracking(True)
        self.history.viewport().installEventFilter(self)
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._on_history_context_menu)
        apply_explicit_text_palette(self.history)     # D-006e：深色模式下历史区同样深字浅底
        self.body_stack.addWidget(self.empty_state)
        self.body_stack.addWidget(self.history)
        self.body_stack.setCurrentWidget(self.empty_state)
        return self.body_stack

    def _build_empty_state(self) -> QWidget:
        page = QFrame(self)
        page.setObjectName("ChatEmptyState")
        page.setProperty("role", "card")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"],
                                  SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["md"])
        layout.addStretch(1)

        self.empty_title = QLabel("晚上好，我在。", page)
        self.empty_title.setObjectName("ChatEmptyTitle")
        self.empty_title.setProperty("role", "h1")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_body = QLabel("挑一句开始，或者直接在下面输入。", page)
        self.empty_body.setProperty("role", "empty-body")
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_title)
        layout.addWidget(self.empty_body)

        chips = QHBoxLayout()
        chips.setSpacing(SPACING["sm"])
        chips.addStretch(1)
        self.quick_question_buttons: list[QPushButton] = []
        for index, question in enumerate((
                "今天还好吗？", "陪我聊一会儿", "讲个笑话")):
            button = QPushButton(question, page)
            button.setObjectName(f"ChatQuickQuestion{index}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            chips.addWidget(button)
            self.quick_question_buttons.append(button)
        chips.addStretch(1)
        layout.addLayout(chips)

        # 系统提示（启动中/更新进度/新聊天）在空态下也可见：以通知行显示在快捷问题下方，
        # 不单独收起空态；真正的用户/助手消息才切到消息流。
        #
        # 布局坑（用户 2026-12-08 截图：只显示上半截）：QLabel 开了 wordWrap 后，
        # 若用 ``layout.addWidget(label, 0, Qt.AlignmentFlag.AlignHCenter)`` 直接挂到
        # QVBoxLayout，QLayout 会按「对齐项的 sizeHint」而不是「实际可用宽度」分配高度；
        # wordWrap 的 sizeHint 宽度在 maxWidth 约束下会算成一个很窄的值（实测 455 宽的文字
        # 只拿到 88px 高，而 heightForWidth(455)=133px）→ 下半截被裁。
        # 修法：左右加 stretch 的 QHBoxLayout + **不带 alignment** 挂 QLabel：
        # 宽度 = min(460, 可用宽度)，高度由 heightForWidth 正常参与布局。
        notice_row = QHBoxLayout()
        notice_row.setContentsMargins(0, 0, 0, 0)
        notice_row.setSpacing(0)
        notice_row.addStretch(1)
        self.empty_notice = QLabel("", page)
        self.empty_notice.setObjectName("ChatEmptyNotice")
        self.empty_notice.setProperty("role", "hint")
        self.empty_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.empty_notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_notice.setWordWrap(True)
        self.empty_notice.setMaximumWidth(460)
        # 纵向 Minimum：布局可以按 heightForWidth 给足高度，但不把它压到半行。
        self.empty_notice.setSizePolicy(QSizePolicy.Policy.Preferred,
                                        QSizePolicy.Policy.Minimum)
        self.empty_notice.setVisible(False)
        notice_row.addWidget(self.empty_notice, 0)
        notice_row.addStretch(1)
        layout.addLayout(notice_row)

        layout.addStretch(1)
        return page

    def _build_composer(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("ChatComposerCard")
        card.setProperty("role", "card")
        self.composer_card = card
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACING["sm"], SPACING["sm"],
                               SPACING["sm"], SPACING["sm"])
        row.setSpacing(SPACING["sm"])

        self.input = ChatComposer(card)                 # D-006：QTextEdit 子类（非 QLineEdit）
        self.send_button = QPushButton("发送", card)
        self.send_button.setObjectName("ChatSend")
        self.send_button.setProperty("variant", "primary")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.setMinimumHeight(40)
        self.interrupt_button = QPushButton("打断", card)
        self.interrupt_button.setObjectName("ChatInterrupt")
        self.interrupt_button.setProperty("variant", "ghost")
        self.interrupt_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.interrupt_button.setMinimumHeight(40)
        row.addWidget(self.input, 1)
        row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.interrupt_button, 0, Qt.AlignmentFlag.AlignVCenter)

        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(SPACING["xs"], 0, SPACING["xs"], 0)
        self.hint_label = QLabel("Enter 发送 · Shift+Enter 换行 · Esc 打断", self)
        self.hint_label.setObjectName("ChatHint")
        self.hint_label.setProperty("role", "caption")
        self.hint_label.setToolTip(
            "Enter 发送 / Ctrl+Enter 发送 / Shift+Enter 换行 / Esc 打断；"
            "关窗只是收进托盘，程序不退出")
        self.char_count_label = QLabel("", self)
        self.char_count_label.setObjectName("ChatCharCount")
        self.char_count_label.setProperty("role", "caption")
        hint_row.addWidget(self.hint_label)
        hint_row.addStretch(1)
        hint_row.addWidget(self.char_count_label)

        # 输入卡片 + 提示行放进同一个 wrapper，主布局只加这一块。
        wrapper = QFrame(self)
        wrapper.setObjectName("ChatComposerWrap")
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 0, 0, 0)
        wrapper_layout.setSpacing(SPACING["xs"])
        wrapper_layout.addWidget(card)
        wrapper_layout.addLayout(hint_row)
        return wrapper

    # ------------------------------------------------------------------ #
    # 状态机（P0）
    # ------------------------------------------------------------------ #
    @property
    def state(self) -> str:
        """当前状态：``idle`` / ``sending`` / ``streaming``（只读）。"""
        return self._state

    def _set_state(self, state: str) -> None:
        """切换状态并同步可见反馈；输入框始终可编辑，只有发送按钮随 busy 禁用。"""
        target = state if state in STATES else STATE_IDLE
        previous = self._state
        self._state = target
        busy = target != STATE_IDLE
        try:
            self.send_button.setEnabled(not busy)
            if self.input.isReadOnly():
                self.input.setReadOnly(False)          # 输入框可继续编辑（P0）
            if target == STATE_STREAMING:
                self.typing_label.setText("正在输入…")
                self.typing_label.setVisible(True)
                self.status_pill.setText("正在输入…")
            elif target == STATE_SENDING:
                self.typing_label.setText("等待真白回应…")
                self.typing_label.setVisible(True)
                self.status_pill.setText("等待回复")
            else:
                self.typing_label.setVisible(False)
                self.status_pill.setText("在线")
        except RuntimeError:                           # 控件已销毁（测试 deleteLater 后）
            return
        if target != STATE_SENDING:
            self._sending_watchdog.stop()
        if previous != target:
            log.debug("[ui.chat] 状态机：%s → %s", previous, target)

    def _on_sending_timeout(self) -> None:
        """sending 看门狗：没有 delta / turn_done 时恢复可发送（不伪造回复）。"""
        if self._state != STATE_SENDING:
            return
        log.warning("[ui.chat] 等待回复超时（%dms）仍无流式/终稿 → 恢复 idle（可重试发送）",
                    SENDING_WATCHDOG_MS)
        self._set_state(STATE_IDLE)

    def _show_history_page(self) -> None:
        if self.body_stack.currentWidget() is not self.history:
            self.body_stack.setCurrentWidget(self.history)

    def _show_empty_page(self) -> None:
        if self.body_stack.currentWidget() is not self.empty_state:
            self.body_stack.setCurrentWidget(self.empty_state)

    def _hide_empty_state(self) -> None:
        self._has_conversation = True
        self._show_history_page()

    def _append_empty_notice(self, text: str) -> None:
        """空态下的系统通知（启动/更新/新聊天），不打断空态。"""
        notice = str(text or "").strip()
        if not notice:
            return
        current = self._empty_notice_full.strip()
        combined = f"{current}\n{notice}" if current else notice
        if len(combined) > EMPTY_NOTICE_MAX_CHARS:     # 只保留最近一段，避免通知刷屏
            combined = "…" + combined[-(EMPTY_NOTICE_MAX_CHARS - 1):]
        self._empty_notice_full = combined
        self.empty_notice.setText(combined)
        # 文本变长后重新参与布局：QLabel(wordWrap) 的高度由 heightForWidth 决定，
        # 不主动 updateGeometry 的话在部分平台要等下一次 resize 才把新行算进高度。
        self.empty_notice.updateGeometry()
        self.empty_notice.setVisible(True)
        self._fit_empty_notice()

    def _fit_empty_notice(self) -> None:
        """按空态**实际可用高度**裁掉提示开头，保证整段文字完整显示（不被拦腰裁断）。

        为什么需要：``wordWrap`` 的 ``heightForWidth`` 只有在“宽度×高度都够”时才成立。
        窗口最小 760×560、系统大字号或空态通知累积时，页内竖直空间可能不足，布局会把
        QLabel 压到 heightForWidth 以下 → 下半截被裁（用户 2026-12-08 截图）。
        这里用布局的真实分配高度反推：不够就从**开头**删（保留最近一段并加 ``…``），
        直到 ``label.height() >= heightForWidth(label.width())``。历史区仍保留全文。
        窗口变大时会从 :attr:`_empty_notice_full` 恢复更多内容。
        """
        try:
            self._fit_empty_notice_inner()
        except RuntimeError:                           # 控件已销毁（showEvent 的 singleShot 迟到）
            log.debug("[ui.chat] 空态提示适配时控件已销毁（忽略）")

    def _fit_empty_notice_inner(self) -> None:
        label = self.empty_notice
        full = str(self._empty_notice_full or "")
        if not full:
            return
        layout = self.empty_state.layout()
        if layout is None or label.width() <= 0:
            return                                   # 还没显示/布局过，等 show/resize 再算
        if not self.empty_state.isVisible():
            return                                   # 切到消息流/窗口收起：等回到空态再算
        text = full
        for _ in range(32):
            label.setText(text)
            label.updateGeometry()
            layout.activate()
            width = label.width()
            if width <= 0:
                return
            need = label.heightForWidth(width)
            if need <= 0 or label.height() >= need:
                return
            if len(text) <= 1:
                return                               # 一个字都放不下（窗口极窄）：不再裁
            keep = len(text) - max(1, len(text) // 8)
            text = "…" + text[-keep:]
        log.debug("[ui.chat] 空态提示裁剪到 %d 字仍未完全适配（窗口过窄/字体过大）", len(text))

    def _on_input_changed(self) -> None:
        try:
            count = len(self.input.toPlainText().strip())
        except RuntimeError:
            return
        self.char_count_label.setText(f"{count} 字" if count else "")

    def _on_unwired_entry(self, name: str) -> None:
        """记忆库/设置：本轮是视觉入口，不新增 app.py 依赖，只给可解释反馈。"""
        self.append_system(f"{name}入口将在后续版本接线（本轮为视觉入口）。")

    # ------------------------------------------------------------------ #
    # 历史区：追加各类行
    # ------------------------------------------------------------------ #
    def _move_to_end(self) -> None:
        cursor = self.history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.history.setTextCursor(cursor)

    def _insert_rich(self, html: str) -> None:
        self._move_to_end()
        self.history.insertHtml(html)
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _fmt(self, color: str, *, bold: bool = False, italic: bool = False) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        # task-20：显式字体族（含 CJK 回退链），避免流式正文落到缺字形的默认字体上
        fmt.setFontFamilies(_body_font_families())
        if bold:
            fmt.setFontWeight(QFont.Weight.DemiBold)
        if italic:
            fmt.setFontItalic(True)
        return fmt

    def _palette(self) -> dict[str, str]:
        return current_palette(self._theme)

    def apply_theme(self, theme: str | None = None) -> None:
        """按当前生效主题刷新聊天窗局部 QPalette 与绘制原子（浅/深色切换用）。"""
        self._theme = theme if theme is not None else current_theme()
        self._normal_fmt = None
        apply_explicit_text_palette(self.input, theme=self._theme)
        apply_explicit_text_palette(self.history, theme=self._theme)
        self.avatar.set_theme(self._theme)
        self.status_pill.set_theme(self._theme)
        self.update()

    def _insert_plain(self, text: str) -> None:
        """用字符格式插入纯文本（不用未闭合 HTML，避免流式插入把标签吃掉）。

        字符格式**显式带颜色 + 字体族**（task-20）：只带颜色的 QTextCharFormat 在
        系统字体替换/高 DPI 下可能渲染成异常字形（用户真机「回复字体缺失」的次要因素）。
        """
        if self._normal_fmt is None:
            self._normal_fmt = self._fmt(self._palette()["foreground"])
        cursor = self.history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text, self._normal_fmt)
        self.history.setTextCursor(cursor)
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def append_user(self, text: str) -> None:
        """用户一行（蓝）→ 空态收起、进入 sending（语音路径也走这里）。"""
        text = str(text)
        pal = self._palette()
        self._hide_empty_state()
        self._insert_rich(
            f'<div style="margin:6px 0;"><span style="color:{pal["accent"]};font-weight:bold;">你：</span>'
            f'<span style="color:{pal["foreground"]};">{_escape(text)}</span></div>'
        )
        if not self._streaming:
            self._set_state(STATE_SENDING)
            self._sending_watchdog.start(SENDING_WATCHDOG_MS)

    def append_system(self, text: str) -> None:
        """系统提示一行（灰斜体）；空态下同时作为通知行显示，不打断空态。"""
        text = str(text)
        pal = self._palette()
        self._insert_rich(
            f'<div style="margin:2px 0;color:{pal["muted-foreground"]};font-style:italic;'
            f'font-size:{int(FONT_SIZES["sm"])}px;">{_escape(text)}</div>'
        )
        if not self._has_conversation:
            self._append_empty_notice(text)

    # -- 流式当前气泡 ------------------------------------------------------
    def begin_stream(self) -> None:
        """开始一条助手回复：插入「真白：」并记录**正文起点**（task-20）。"""
        if self._streaming:
            self._set_state(STATE_STREAMING)
            return
        self._streaming = True
        self._hide_empty_state()
        name_fmt = self._fmt(self._palette()["primary"], bold=True)
        cursor = self.history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(f"\n{self.display_name}：", name_fmt)
        self._stream_start_pos = int(cursor.position())        # 「真白：」之后的正文起点
        self.history.setTextCursor(cursor)
        self._set_state(STATE_STREAMING)

    def append_stream_delta(self, text: str) -> None:
        """流式追加（与 asyncio 侧 ``AssistantDelta.text`` 一一对应）。"""
        text = str(text or "")
        if not text:
            return
        if not self._streaming:
            self.begin_stream()
        elif self._state != STATE_STREAMING:
            self._set_state(STATE_STREAMING)
        self._insert_plain(text)

    def replace_stream_body(self, final_text: str) -> int:
        """把「当前流式正文」整段替换成 ``final_text``，返回被替换掉的流式字数（task-20）。

        根因（2026-11-23 真机）：聊天窗正文只来自流式 delta；而流式文本是
        ``postprocess.stream_safe_clean(已收到的原文)`` 的**前缀增量**，一旦后到的原文让
        clean 结果**改写了前面已发的字**（典型：结巴收敛 ``那、那个`` → ``那个`` 且句首填充词
        再被去掉 → 已发的「那、」变成空），``preview.startswith(emitted)`` 永远为 False，
        后续 delta 全停发；收尾的 final_text 也不再以已发文本开头 → 尾量不补。
        表现就是：气泡（用权威 final_text）正常，聊天窗该条回复永久缺字（用户截图只剩「那、」）。

        所以收尾必须用**权威最终文本**校正，而不是信任流式内容。只改正文，不动「真白：」前缀。
        """
        if not self._streaming:
            return 0
        self._streaming = False
        start = self._stream_start_pos
        self._stream_start_pos = None
        final_text = str(final_text)
        if start is None:                                      # 兜底：没有记录起点
            self._insert_plain(final_text + "\n")
            self._set_state(STATE_IDLE)
            return 0
        cursor = QTextCursor(self.history.document())
        cursor.setPosition(start)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        replaced = cursor.selectedText()
        cursor.removeSelectedText()
        if final_text:
            cursor.insertText(final_text, self._normal_fmt or self._fmt(self._palette()["foreground"]))
        anchor_cursor = QTextCursor(cursor)
        self._assistant_records.append({
            "text": final_text,
            "cursor": anchor_cursor,
            "block_number": anchor_cursor.blockNumber(),
            "entry_id": None,
        })
        cursor.insertText("\n", self._normal_fmt or self._fmt(self._palette()["foreground"]))
        self.history.setTextCursor(cursor)
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._set_state(STATE_IDLE)
        return len(replaced.replace("\u2029", "\n"))

    def end_stream(self, final_text: str | None = None) -> None:
        """收尾当前流式回复。

        * ``final_text`` 给了 → 用**权威最终文本**整段替换流式正文（逐字一致；task-20 修复）；
        * ``final_text=None`` → 保持旧行为（只补一个换行），兼容旧调用/自证；
        * 没有进行中的流时：给了 ``final_text`` 就补一条**完整回复行**（避免整条回复缺失，
          不会插出空的「真白：」行）；没给则什么都不做。
        * 无论哪条路径，收尾后状态回到 ``idle``（发送按钮恢复）。
        """
        if not self._streaming:
            if final_text:
                log.info("[ui.chat] 收尾时没有进行中的流 → 补一条完整回复（%d 字）",
                         len(str(final_text)))
                self.begin_stream()
                self._insert_plain(str(final_text))
                anchor_cursor = self.history.textCursor()
                self._assistant_records.append({
                    "text": str(final_text),
                    "cursor": anchor_cursor,
                    "block_number": anchor_cursor.blockNumber(),
                    "entry_id": None,
                })
                self._streaming = False
                self._stream_start_pos = None
                self._insert_plain("\n")
            self._set_state(STATE_IDLE)
            return
        if final_text is None:
            self._streaming = False
            self._stream_start_pos = None
            self._insert_plain("\n")
            self._set_state(STATE_IDLE)
            return
        replaced = self.replace_stream_body(str(final_text))
        log.info("[ui.chat] 流式收尾：聊天窗正文按最终文本校正（流式 %d 字 → 最终 %d 字）",
                 replaced, len(str(final_text)))

    @property
    def streaming(self) -> bool:
        return self._streaming

    # -- 新聊天（task-22）---------------------------------------------------
    def clear_history(self) -> None:
        """清空聊天窗历史显示 + 复位流式状态（**不碰 DB/记忆/会话**；长期记忆照常保留）。

        由 UiBridge 在收到后端 ``new_chat`` 事件（``Integration._notify_new_chat``）时调用；
        用户点「新聊天」按钮只发 ``new_chat_requested`` 信号，真正开新会话在 asyncio 线程。
        """
        self._streaming = False
        self._stream_start_pos = None
        self._has_conversation = False
        self._replay_entries.clear()
        self._assistant_records.clear()
        self._replay_seq = 0
        self.history.clear()
        self._empty_notice_full = ""
        self.empty_notice.clear()
        self.empty_notice.setVisible(False)
        self._show_empty_page()
        self._set_state(STATE_IDLE)
        bar = self.history.verticalScrollBar()
        bar.setValue(0)
        log.info("[ui.chat] 聊天窗已清屏（新聊天；流式状态已复位；DB/长期记忆未动）")

    def _on_new_chat(self) -> None:
        self.new_chat_requested.emit()

    # ------------------------------------------------------------------ #
    # 输入 → 信号（提交路径：回车 / 发送按钮 / 自证程序化调用 都走这里）
    # ------------------------------------------------------------------ #
    def submit_text(self, text: str | None = None) -> bool:
        """提交一条用户输入。``text=None`` 时取输入框内容（Enter/发送按钮/程序化自证同一条路径）。

        P0 状态机：``idle`` 才能提交；提交后进入 ``sending``（发送按钮禁用、输入框仍可编辑），
        直到 ``end_stream`` 收尾才恢复。重复提交（含流式期回车）直接忽略。
        """
        if self._state != STATE_IDLE:
            log.info("[ui.chat] 当前状态 %s，忽略重复提交（发送按钮已禁用）", self._state)
            return False
        body = self.input.take_text() if text is None else str(text).strip()
        if text is not None:
            self.input.clear()
        if not body:
            return False
        self.append_user(body)
        self.message_submitted.emit(body)
        return True

    def submit_from_input(self) -> None:
        self.submit_text(None)

    def _on_interrupt(self) -> None:
        self.interrupt_requested.emit()

    # ------------------------------------------------------------------ #
    # 焦点：D-006 —— 只有「用户动作打开窗口」才指望拿到前台/焦点
    # ------------------------------------------------------------------ #
    def show_visible_without_focus(self) -> None:
        """D-006b 启动路径：把聊天窗**显示出来**，但**绝不抢前台/焦点**。

        * 只 ``show()/raise_()``；**不调** ``activateWindow()``、**不调**
          ``AttachThreadInput/SetForegroundWindow``（D-006 结论不变：后台进程抢前台
          会被 Windows 静默拒绝，还会打扰用户当前窗口）；
        * ``WA_ShowWithoutActivating``：连 Qt 层的「显示即激活」尝试也关掉；
        * ``_focus_on_show=False``：``showEvent`` 不再把焦点塞给输入框。
        焦点只在**用户动作**路径里拿（用户自己点窗口/托盘打开，见
        :meth:`prepare_user_action_show`）；点一下已经可见的窗口本来就满足 Windows
        「最近有用户输入动作」条件，这是本修复的关键。
        """
        self._focus_on_show = False
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.show()
        self.raise_()

    def prepare_user_action_show(self) -> None:
        """用户动作路径（托盘点击/菜单、双击桌宠）：恢复 D-006 的「显示即聚焦」语义。"""
        self._focus_on_show = True
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

    def showEvent(self, event) -> None:                     # noqa: N802 —— Qt 命名
        super().showEvent(event)
        # 源码做法：showEvent 里 singleShot(0) 再 setFocus（窗口刚显示时焦点还没就绪）。
        # D-006b：启动路径（可见但不抢焦点）不走这里，避免把用户当前窗口的焦点抢走。
        if self._focus_on_show:
            self.input.focus_in()
        # 显示前几何还没定稿：下一轮事件循环再按真实可用高度适配一次空态提示。
        QTimer.singleShot(0, self._fit_empty_notice)

    def resizeEvent(self, event) -> None:                   # noqa: N802 —— Qt 命名
        super().resizeEvent(event)
        # 窗口变窄/变矮时提示可能被压到 heightForWidth 以下；变大时恢复更多文字。
        # 构造期 resize(980,700) 早于 _build_ui（empty_notice 还不存在）→ 跳过。
        if getattr(self, "empty_notice", None) is not None:
            self._fit_empty_notice()

    @property
    def input_has_focus(self) -> bool:
        return bool(self.input.hasFocus())

    def focus_input(self) -> None:
        """从「用户动作」路径（托盘点击/双击桌宠）打开后主动聚焦输入框。"""
        self.input.setFocus(Qt.FocusReason.OtherFocusReason)

    def attach_replay_meta(
        self,
        text: str,
        *,
        cache_key: str = "",
        style_caption: str = "",
        speed: float = 1.0,
        spoken: bool = True,
    ) -> str | None:
        """为最近一条匹配的助手消息挂上「▶」重播按钮与右键菜单元数据。"""
        if not spoken:
            return None
        target_text = str(text or "")
        rec: dict[str, Any] | None = None
        for item in reversed(self._assistant_records):
            if item.get("entry_id") is None and item.get("text") == target_text:
                rec = item
                break
        if rec is None:
            for item in reversed(self._assistant_records):
                if item.get("entry_id") is None and item.get("text"):
                    rec = item
                    break
        if rec is None:
            return None

        self._replay_seq += 1
        entry_id = f"msg-{self._replay_seq}"
        meta: dict[str, Any] = {
            "entry_id": entry_id,
            "text": target_text or str(rec.get("text") or ""),
            "cache_key": str(cache_key or ""),
            "style_caption": str(style_caption or ""),
            "speed": float(speed or 1.0),
        }
        self._replay_entries[entry_id] = meta
        rec["entry_id"] = entry_id

        cursor = rec.get("cursor")
        if isinstance(cursor, QTextCursor):
            pal = self._palette()
            rec["block_number"] = cursor.blockNumber()
            cursor.insertHtml(
                f' <a href="replay://{entry_id}" '
                f'style="color:{pal["primary"]};text-decoration:none;font-weight:bold;">'
                f'▶</a>'
            )
            if self._normal_fmt is not None:
                cursor.setCharFormat(self._normal_fmt)
        return entry_id

    def append_assistant(
        self,
        text: str,
        *,
        cache_key: str = "",
        style_caption: str = "",
        speed: float = 1.0,
        spoken: bool = False,
    ) -> str | None:
        """直接追加一条助手消息（供历史重载或测试使用），可选带重播按钮。"""
        body = str(text or "")
        if not body:
            return None
        self.begin_stream()
        self.end_stream(body)
        if spoken:
            return self.attach_replay_meta(
                body,
                cache_key=cache_key,
                style_caption=style_caption,
                speed=speed,
                spoken=True,
            )
        return None

    def set_replay_status(self, text: str, *, ok: bool = True) -> None:
        """非阻塞重播状态提示（成功/合成中用顶栏提示自动消隐；不可用时追加系统提示）。"""
        msg = str(text or "").strip()
        if not msg:
            return
        if not ok:
            self.append_system(msg)
            return
        self.typing_label.setText(msg)
        self.typing_label.setVisible(True)
        self._replay_status_timer.start(3000)

    def _clear_replay_status(self) -> None:
        self.typing_label.setText("正在输入…")
        if self._state != STATE_STREAMING:
            self.typing_label.setVisible(False)

    def replay_entry_count(self) -> int:
        """已挂载重播按钮的助手消息数量（自测/诊断用）。"""
        return len(self._replay_entries)

    def trigger_replay(self, entry_id: str) -> bool:
        """按 entry_id 触发重播信号（供点击 ▶ / 右键菜单 / 自测共用）。"""
        meta = self._replay_entries.get(str(entry_id or ""))
        if not meta:
            return False
        self.replay_requested.emit(dict(meta))
        return True

    def _entry_id_for_pos(self, pos) -> str:
        anchor = self.history.anchorAt(pos)
        if anchor.startswith("replay://"):
            return anchor[len("replay://"):]
        cursor = self.history.cursorForPosition(pos)
        block_num = cursor.blockNumber()
        for rec in reversed(self._assistant_records):
            eid = rec.get("entry_id")
            if eid and rec.get("block_number") == block_num:
                return str(eid)
        return ""

    def _on_history_context_menu(self, pos) -> None:
        menu = self.history.createStandardContextMenu(pos)
        entry_id = self._entry_id_for_pos(pos)
        if entry_id and entry_id in self._replay_entries:
            replay_act = QAction("重播语音", menu)
            replay_act.triggered.connect(lambda _checked=False, eid=entry_id: self.trigger_replay(eid))
            actions = menu.actions()
            if actions:
                menu.insertAction(actions[0], replay_act)
                menu.insertSeparator(actions[0])
            else:
                menu.addAction(replay_act)
        menu.exec(self.history.viewport().mapToGlobal(pos))

    def eventFilter(self, obj, event) -> bool:                    # noqa: N802 —— Qt 命名
        if obj is self.history.viewport():
            etype = event.type()
            if etype == QEvent.Type.MouseMove:
                anchor = self.history.anchorAt(event.pos())
                cursor_shape = (
                    Qt.CursorShape.PointingHandCursor
                    if anchor.startswith("replay://")
                    else Qt.CursorShape.IBeamCursor
                )
                self.history.viewport().setCursor(cursor_shape)
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                anchor = self.history.anchorAt(event.pos())
                if anchor.startswith("replay://"):
                    self.trigger_replay(anchor[len("replay://"):])
                    return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # 关主窗 = 最小化到托盘
    # ------------------------------------------------------------------ #
    def closeEvent(self, event) -> None:                     # noqa: N802 —— Qt 命名
        event.ignore()
        self.hide()
        self.closed_to_tray.emit()


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )
