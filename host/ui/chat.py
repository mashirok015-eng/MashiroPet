# -*- coding: utf-8 -*-
"""聊天窗（「打字框」）：历史区只读 + 输入框回车发送 + 流式追加 + 打断。

设计要点（task-5 / directive-S6 D-005）
--------------------------------------
* 纯 Qt 控件，**不认识 asyncio / Integration**：只发 :class:`ChatWindow` 的三个信号
  ``message_submitted(str)`` / ``interrupt_requested()`` / ``closed_to_tray()``，
  由 :mod:`host.ui.app` 负责把它们投递到 asyncio 侧（Qt 主线程不 await）。
* 流式语义：``begin_stream()`` 起一行「真白：」，``append_stream_delta(text)`` 逐 delta
  追加，``end_stream()`` 收尾换行。等价于 pet 头顶气泡的增量显示。
* 关主窗 = 隐藏到托盘（``closeEvent`` 里 ``event.ignore(); hide()``），进程不退出。
"""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QKeySequence,
    QPalette,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

__all__ = ["ChatComposer", "ChatWindow"]

log = logging.getLogger("host.ui.chat")

#: D-006f：IME 组合态**时间窗自愈**阈值（秒）。真实组合中 IME 事件很密（每次按键/N 次
#: preedit 更新，间隔远小于 1.5s）；若 ``_composing`` 还挂着但超过这么久没有任何 IME
#: 事件，判定为**陈旧组合态**（某些 IME 在同一焦点内结束组合却不发空 preedit/commit
#: 事件 → ``_composing`` 永久 True → Enter 一直变换行）。此时清状态、Enter 恢复发送。
#: OR 主判据方向不变（``_composing`` 或 ``isVisible()`` 任一成立就让 Enter 给输入法）。
IME_STALE_SECS = 1.5

#: D-006e：聊天窗**显式**浅底深字配色（不跟随系统深色主题）。
#: 用户 Windows 深色模式（``AppsUseLightTheme=0``）时，样式表只写白底、不写 ``color``
#: → 文字/光标沿用深色主题的浅色 = 白底白字看不见（真机 P0）。所以样式表 + QPalette
#: 双管齐下；光标颜色跟随 ``QPalette.Text``，显式设置后光标也可见。
TEXT_COLOR = QColor("#243b55")              # 正文/光标（深色主题下也强制深字）
BASE_COLOR = QColor("#ffffff")              # 输入区/历史区底色
PLACEHOLDER_COLOR = QColor("#9b7c8b")       # 占位提示（灰紫）
HIGHLIGHT_COLOR = QColor("#f4b8d3")         # 选中背景（樱花粉）
HIGHLIGHTED_TEXT_COLOR = QColor("#243b55")  # 选中文字

#: 与 pet/bubble.py 同一套观感（ASCII 字体 + 12px 圆角 + 樱花粉描边）
_WINDOW_STYLE = """
QWidget#ChatRoot { background: #fdf7fa; }
QTextEdit#ChatHistory {
    background: #ffffff;
    color: #243b55;
    border: 1px solid #f0cfe0;
    border-radius: 12px;
    padding: 8px;
    font-size: 14px;
    selection-background-color: #f4b8d3;
}
QTextEdit#ChatInput {
    background: #ffffff;
    color: #243b55;
    border: 1px solid #e9b9cf;
    border-radius: 10px;
    padding: 6px 8px;
    font-size: 14px;
}
QTextEdit#ChatInput:focus { border: 1px solid #d16d9e; }QPushButton#ChatSend {
    background: #e586b3; color: white; border: none;
    border-radius: 10px; padding: 8px 16px; font-size: 14px;
}
QPushButton#ChatSend:hover { background: #d16d9e; }
QPushButton#ChatSend:disabled { background: #e9c8d8; }
QPushButton#ChatInterrupt {
    background: #ffffff; color: #a8507e; border: 1px solid #e9b9cf;
    border-radius: 10px; padding: 8px 14px; font-size: 14px;
}
QPushButton#ChatInterrupt:hover { background: #fdeef5; }
QPushButton#ChatNewChat {
    background: #ffffff; color: #8a5a74; border: 1px solid #e9b9cf;
    border-radius: 9px; padding: 4px 12px; font-size: 12px;
}
QPushButton#ChatNewChat:hover { background: #fdeef5; color: #a8507e; }
QPushButton#ChatCheckUpdate {
    background: #ffffff; color: #8a5a74; border: 1px solid #e9b9cf;
    border-radius: 9px; padding: 4px 12px; font-size: 12px;
}
QPushButton#ChatCheckUpdate:hover { background: #fdeef5; color: #a8507e; }
"""


def apply_explicit_text_palette(widget: QTextEdit) -> None:
    """给文本控件设**显式** QPalette（D-006e）：深色模式下文字/光标/占位色不被系统主题覆盖。

    至少落这 5 个角色：``Text``（正文 + 光标色）、``Base``（背景）、``PlaceholderText``、
    ``Highlight``、``HighlightedText``。样式表里同样写了显式 ``color`` 作双保险。
    """
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Text, TEXT_COLOR)
    palette.setColor(QPalette.ColorRole.Base, BASE_COLOR)
    palette.setColor(QPalette.ColorRole.PlaceholderText, PLACEHOLDER_COLOR)
    palette.setColor(QPalette.ColorRole.Highlight, HIGHLIGHT_COLOR)
    palette.setColor(QPalette.ColorRole.HighlightedText, HIGHLIGHTED_TEXT_COLOR)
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
    """聊天主窗（历史 + 输入 + 流式当前气泡 + 打断 + 新聊天）。"""

    message_submitted = Signal(str)
    interrupt_requested = Signal()
    closed_to_tray = Signal()
    #: task-22（用户 2026-11-23 需求「开启新聊天」）：点「新聊天」按钮 → 由 UiBridge 调后端
    #: ``Integration.start_new_conversation()``（新 conversation 行；旧会话保留；长期记忆不受影响），
    #: 后端完成后 ``_notify_new_chat`` → UI 清屏。
    new_chat_requested = Signal()
    #: 显式「检查更新」：不在后台轮询；由 UiBridge 转 asyncio 线程查 GitHub Release。
    update_requested = Signal()

    def __init__(self, display_name: str = "仓田真白", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.display_name = str(display_name or "仓田真白")
        self._streaming = False
        self._normal_fmt: QTextCharFormat | None = None
        #: task-20：当前流式正文的起点（文档字符位置，即「真白：」之后）——
        #: ``end_stream(final_text)`` 用它把流式正文**整段替换**成权威最终文本。
        self._stream_start_pos: int | None = None
        #: showEvent 里是否把焦点给输入框。用户动作路径 True（D-006）；
        #: 启动路径 False（D-006b：可见但不抢焦点）。
        self._focus_on_show = True
        self.setObjectName("ChatRoot")
        self.setWindowTitle(f"BandoriPet · {self.display_name}")
        self.setMinimumWidth(460)                      # D-005：聊天窗宽度 ≥ 420px
        self.resize(560, 640)
        self._build_ui()
        self.setStyleSheet(_WINDOW_STYLE)

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel(f"{self.display_name}  ·  聊天")
        title_font = QFont()
        title_font.setPointSizeF(13.5)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet("color: #a8507e;")
        # task-22：「新聊天」放标题栏右侧（清屏是破坏性操作，不放进发送按钮行，避免误点）
        self.new_chat_button = QPushButton("新聊天", self)
        self.new_chat_button.setObjectName("ChatNewChat")
        self.new_chat_button.setToolTip("开始新聊天：清空聊天窗显示；旧会话与长期记忆都保留，"
                                        "之后的对话照常回忆")
        title_row.addWidget(title)
        title_row.addStretch(1)
        self.update_button = QPushButton("检查更新", self)
        self.update_button.setObjectName("ChatCheckUpdate")
        self.update_button.setToolTip(
            "显式检查 GitHub 最新 Release；发现新版本后下载、校验并迁移旧数据"
            "（聊天/语音包/ASR/日志；不迁移旧模型包）")
        title_row.addWidget(self.update_button)
        title_row.addWidget(self.new_chat_button)
        root.addLayout(title_row)

        self.history = QTextEdit(self)
        self.history.setObjectName("ChatHistory")
        self.history.setReadOnly(True)
        self.history.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        apply_explicit_text_palette(self.history)     # D-006e：深色模式下历史区同样深字浅底
        root.addWidget(self.history, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.input = ChatComposer(self)                 # D-006：QTextEdit 子类（非 QLineEdit）
        self.send_button = QPushButton("发送", self)
        self.send_button.setObjectName("ChatSend")
        self.interrupt_button = QPushButton("打断", self)
        self.interrupt_button.setObjectName("ChatInterrupt")
        row.addWidget(self.input, 1)
        row.addWidget(self.send_button)
        row.addWidget(self.interrupt_button)
        root.addLayout(row)

        hint = QLabel("Enter 发送 · Shift+Enter 换行 · Esc 打断 · 新聊天（长期记忆保留）"
                      " · 关窗收进托盘（程序不退出）", self)
        hint.setStyleSheet("color: #9b7c8b; font-size: 12px;")
        root.addWidget(hint)

        self.input.submit_requested.connect(self.submit_from_input)
        self.send_button.clicked.connect(self.submit_from_input)
        self.interrupt_button.clicked.connect(self._on_interrupt)
        self.new_chat_button.clicked.connect(self._on_new_chat)
        self.update_button.clicked.connect(self.update_requested.emit)
        QShortcut(QKeySequence("Escape"), self, activated=self._on_interrupt)
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self._on_interrupt)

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

    def _insert_plain(self, text: str) -> None:
        """用字符格式插入纯文本（不用未闭合 HTML，避免流式插入把标签吃掉）。

        字符格式**显式带颜色 + 字体族**（task-20）：只带颜色的 QTextCharFormat 在
        系统字体替换/高 DPI 下可能渲染成异常字形（用户真机「回复字体缺失」的次要因素）。
        """
        if self._normal_fmt is None:
            self._normal_fmt = self._fmt("#2b2b2b")
        cursor = self.history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text, self._normal_fmt)
        self.history.setTextCursor(cursor)
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def append_user(self, text: str) -> None:
        """用户一行（蓝）。"""
        self._insert_rich(
            f'<div style="margin:6px 0;"><span style="color:#3a7bd5;font-weight:bold;">你：</span>'
            f'<span style="color:#243b55;">{_escape(str(text))}</span></div>'
        )

    def append_system(self, text: str) -> None:
        """系统提示一行（灰斜体）。"""
        self._insert_rich(
            f'<div style="margin:2px 0;color:#9b7c8b;font-style:italic;font-size:12px;">'
            f'{_escape(str(text))}</div>'
        )

    # -- 流式当前气泡 ------------------------------------------------------
    def begin_stream(self) -> None:
        """开始一条助手回复：插入「真白：」并记录**正文起点**（task-20）。"""
        if self._streaming:
            return
        self._streaming = True
        name_fmt = self._fmt("#a8507e", bold=True)
        cursor = self.history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(f"\n{self.display_name}：", name_fmt)
        self._stream_start_pos = int(cursor.position())        # 「真白：」之后的正文起点
        self.history.setTextCursor(cursor)

    def append_stream_delta(self, text: str) -> None:
        """流式追加（与 asyncio 侧 ``AssistantDelta.text`` 一一对应）。"""
        text = str(text or "")
        if not text:
            return
        if not self._streaming:
            self.begin_stream()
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
            return 0
        cursor = QTextCursor(self.history.document())
        cursor.setPosition(start)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        replaced = cursor.selectedText()
        cursor.removeSelectedText()
        if final_text:
            cursor.insertText(final_text, self._normal_fmt or self._fmt("#2b2b2b"))
        cursor.insertText("\n", self._normal_fmt or self._fmt("#2b2b2b"))
        self.history.setTextCursor(cursor)
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())
        return len(replaced.replace("\u2029", "\n"))

    def end_stream(self, final_text: str | None = None) -> None:
        """收尾当前流式回复。

        * ``final_text`` 给了 → 用**权威最终文本**整段替换流式正文（逐字一致；task-20 修复）；
        * ``final_text=None`` → 保持旧行为（只补一个换行），兼容旧调用/自证；
        * 没有进行中的流时：给了 ``final_text`` 就补一条**完整回复行**（避免整条回复缺失，
          不会插出空的「真白：」行）；没给则什么都不做。
        """
        if not self._streaming:
            if final_text:
                log.info("[ui.chat] 收尾时没有进行中的流 → 补一条完整回复（%d 字）",
                         len(str(final_text)))
                self.begin_stream()
                self._insert_plain(str(final_text))
                self._streaming = False
                self._stream_start_pos = None
                self._insert_plain("\n")
            return
        if final_text is None:
            self._streaming = False
            self._stream_start_pos = None
            self._insert_plain("\n")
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
        self.history.clear()
        bar = self.history.verticalScrollBar()
        bar.setValue(0)
        log.info("[ui.chat] 聊天窗已清屏（新聊天；流式状态已复位；DB/长期记忆未动）")

    def _on_new_chat(self) -> None:
        self.new_chat_requested.emit()

    # ------------------------------------------------------------------ #
    # 输入 → 信号（提交路径：回车 / 发送按钮 / 自证程序化调用 都走这里）
    # ------------------------------------------------------------------ #
    def submit_text(self, text: str | None = None) -> bool:
        """提交一条用户输入。``text=None`` 时取输入框内容（Enter/发送按钮/程序化自证同一条路径）。"""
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

    @property
    def input_has_focus(self) -> bool:
        return bool(self.input.hasFocus())

    def focus_input(self) -> None:
        """从「用户动作」路径（托盘点击/双击桌宠）打开后主动聚焦输入框。"""
        self.input.setFocus(Qt.FocusReason.OtherFocusReason)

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
