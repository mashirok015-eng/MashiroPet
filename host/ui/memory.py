# -*- coding: utf-8 -*-
"""记忆库窗（**v2 可编辑** / task-23 阶段 B；v0 只读版的 git 历史见 task-7）。

设计（照 ``host/ui/settings.py`` 与 ``host/ui/chat.py`` 的既有模式）
------------------------------------------------------------------
* **非模态** ``QDialog``（``setModal(False)`` + ``show()``，**不用阻塞式 exec() 弹窗**；
  编辑对话框用 ``open()``（非阻塞模态）——Qt 线程一个 await 都没有）。
* **显式浅色 QPalette + 样式表**（D-006e：用户 Windows 深色主题下防白底白字）。
* **纯 Qt、Qt 线程不碰 SQLite**：本模块只发信号、收 plain dict：
    - ``snapshot_requested()``：打开/刷新 → UiBridge 查统计+关系+心情+注入预览（并顺带首屏列表）
    - ``query_requested(dict)``：搜索防抖/筛选/翻页 → 只查列表
    - ``detail_requested(int)``：选中某条 → 查详情
    - ``write_requested(dict)``：**v2 写操作**（add/update/delete/pin/import/export/backup）→
      UiBridge ``_submit_coro`` 进 asyncio 线程（librarian.memory_write_dispatch → MemoryDB）
    - ``audit_requested()``：查审计 tail（只读）
    - ``closed_to_host()``：关窗 = 隐藏（不销毁；下次显示并刷新）
* 数据/结果经 ``apply_snapshot / apply_query / apply_detail / apply_write_result / apply_audit /
  apply_unavailable`` 注入。
* **写后刷新**：窗口在写成功回调里再发 ``snapshot_requested``（列表/详情/注入预览都重新查）。
* 编辑对话框 = :class:`MemoryEditDialog`（kind/scope/content/importance/pinned + 校验提示；
  编辑时 scope 不可改）；删除/覆盖导入都走可注入的二次确认（测试可 monkeypatch）；
  导出/导入文件路径走可注入的 ``QFileDialog`` 包装（offscreen 测试直接换方法）。
* 关系/心情/会话**只读**（v2 只改记忆条目；design §5.2）。
* **空态必须解释原因**（design §2.1 / 真库记忆=0 的现状）：
  「还没有记忆」+ 关系/「他最近说过」仍会注入的说明。

本模块**不写 DB、不写 config.json**——所有写库经 ``host/memory/librarian.py`` 在 asyncio 线程完成。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyleFactory,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

#: kind 标签与注入块同源（relationship 是纯数据模块，不碰 DB/Qt）。
from host.memory.relationship import MEMORY_KIND_LABELS
#: 视觉 token 唯一真相源（design-ui-console §2.1）：本文件不出现裸色值，
#: 只引用语义 token + 全局 QSS 属性选择器（role / tone / variant）。
from host.ui.theme import current_palette, current_theme
from host.ui.tokens import FONT_SIZES, LIGHT, SPACING
from shared.config import DEFAULTS

log = logging.getLogger("host.ui.memory")

#: 抽取节流默认值（与 shared.config 同源；task-14：20→5；生产以快照值为准）。
_DEFAULT_EXTRACT_TURNS = int(DEFAULTS["memory"]["extract_after_turns"])

__all__ = [
    "AUDIT_LIMIT",
    "EMPTY_HINT_TEMPLATE",
    "EMPTY_TITLE",
    "MemoryAuditDialog",
    "MemoryEditDialog",
    "MemoryWindow",
    "SCOPE_CHOICES",
    "open_memory_window",
]

#: 「查看审计」一次读多少条 tail
AUDIT_LIMIT = 100


def _exec_message_box(box: QMessageBox) -> None:
    """唯一的阻塞点：**用户动作**触发的 QMessageBox 选择框（导入方式三选一）。

    主窗口/编辑对话框路径一律非阻塞（``show()``/``open()``）；这里的 ``exec()`` 只在用户
    点「导入…」后弹出选择框时阻塞 Qt 事件循环（跟系统文件对话框同一性质），
    offscreen 测试直接 monkeypatch ``MemoryWindow._ask_import_mode`` 绕过。
    """
    box.exec()

#: 写操作 → 成功提示文案（UI 状态栏用；op 与 librarian.memory_write_dispatch 对齐）
_WRITE_OK_LABELS = {
    "add": "已新增记忆",
    "update": "已保存编辑",
    "delete": "已删除记忆",
    "pin": "已更新置顶",
    "import": "导入完成",
    "export": "已导出记忆 JSON",
    "backup": "已备份记忆",
}

#: 空态标题：**真库当前就是 0 条**（design §1.3），必须解释原因，否则用户以为坏了。
#: 2026-11-28 R3：不再写「S4 修复中」（Q12 已修），改成正常空态文案。
EMPTY_TITLE = "还没有记忆"

#: 空态解释（``{turns}`` 由快照里的 ``memory.extract_after_turns`` 填充）。
EMPTY_HINT_TEMPLATE = (
    "她还没有长期记忆条目。\n\n"
    "原因：记忆提炼按会话轮数节流（当前 {turns} 轮/次）。旧实现用进程内计数，"
    "每次启动后要同一会话满 {turns} 轮才提炼一次，短会话几乎不触发；"
    "S4 已按 Q12 修复（v1.5 抽取水位持久化，task-8）：累计聊够 {turns} 轮就会出现条目。\n\n"
    "关系状态与「他最近说过」仍会正常注入 —— 右侧「注入预览」就是下一轮她实际会看到的内容。\n"
    "现在可以点顶部「新增记忆…」手动添加，或选中条目后编辑 / 删除 / 置顶。"
)

#: 范围筛选（value 与 librarian 的 scope 参数一致）
SCOPE_CHOICES: tuple[tuple[str, str], ...] = (
    ("all", "全部范围"),
    ("character", "本角色"),
    ("global", "跨角色"),
)

#: 类型筛选顺序（"全部类型" 在 UI 里另外加，value=""）
KIND_ORDER: tuple[str, ...] = (
    "manual", "favorite", "profile", "preference", "relationship", "note",
)

#: 搜索防抖（ms）：design §2.1 要求 250ms
SEARCH_DEBOUNCE_MS = 250

DEFAULT_LIMIT = 50


def _token_color(name: str, *, theme: str | None = None) -> QColor:
    """语义 token → ``QColor``（按当前主题动态取色；本文件不写裸色值）。"""
    pal = current_palette(theme)
    return QColor(pal.get(str(name), LIGHT[str(name)]))


def _apply_light_palette(widget: QWidget, *, theme: str | None = None) -> None:
    """按当前生效主题设显式 QPalette（D-006e 同类问题：防止系统主题覆盖导致低对比）。

    值全部来自 :mod:`host.ui.tokens`；QSS 负责卡片/控件外观，
    palette 负责 QSS 没覆盖到的原生控件（下拉框、微调框、消息框）文字对比度。
    """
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
    palette.setColor(QPalette.ColorRole.Link, _token_color("accent", theme=theme))
    palette.setColor(QPalette.ColorRole.BrightText, _token_color("danger", theme=theme))
    widget.setPalette(palette)


apply_theme_palette = _apply_light_palette


def _repolish(widget: QWidget) -> None:
    """动态属性（tone / variant）变化后重算 QSS（Qt 不自动重算动态属性）。"""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


#: 关系指标条专用 QStyle 由每个指标条自己持有（不能模块级缓存：
#: 前一个窗口销毁时 QApplication 会回收 QStyle，第二个窗口再 setStyle 会触发
#: “Internal C++ object already deleted”）。
def _metric_bar_style() -> Any:
    try:
        return QStyleFactory.create("Fusion")
    except Exception:                                          # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
# 记忆库窗
# --------------------------------------------------------------------------- #
class UserProfileDialog(QDialog):
    """让她记住你：编辑 ``resources/characters/<角色>/用户信息.md``。

    保存后由 persona 加载器按 mtime 热加载（下一轮对话生效），属于**全局人设**，
    不占记忆库、不受 5 轮抽取节流影响。
    """

    def __init__(
        self,
        profile_path: Path,
        template_path: Optional[Path] = None,
        *,
        display_name: str = "仓田真白",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.profile_path = Path(profile_path)
        self.setObjectName("MemoryProfileDialog")
        self.setWindowTitle(f"让她记住你 · {display_name}")
        self.setModal(True)
        self.resize(600, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        layout.setSpacing(SPACING["sm"])
        title = QLabel("我的信息（全局人设）")
        title.setObjectName("MemoryProfileTitle")
        title.setProperty("role", "h2")
        layout.addWidget(title)
        tip = QLabel(
            "在这里写关于你的信息（称呼/身份/喜好/相处习惯）。\n"
            "保存后会自动追加到人设末尾，**每次对话都会带上**（下一轮生效，无需重启）。"
        )
        tip.setObjectName("MemoryProfileHint")
        tip.setProperty("role", "hint")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.editor = QTextEdit()
        self.editor.setObjectName("MemoryProfileEditor")
        self.editor.setPlaceholderText("例如：\n叫我小张。我是上班族，晚上写代码时容易忘记喝水。")
        text = ""
        if self.profile_path.is_file():
            try:
                text = self.profile_path.read_text(encoding="utf-8")
            except OSError:
                text = ""
        elif template_path is not None and Path(template_path).is_file():
            try:
                text = Path(template_path).read_text(encoding="utf-8")
            except OSError:
                text = ""
        self.editor.setPlainText(text)
        layout.addWidget(self.editor, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING["sm"])
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("MemoryProfileCancel")
        cancel.setProperty("variant", "ghost")
        save = QPushButton("保存（让她记住）")
        save.setObjectName("MemoryPrimary")
        save.setProperty("variant", "primary")
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save)
        _apply_light_palette(self)

    def apply_theme(self, theme: str | None = None) -> None:
        _apply_light_palette(self, theme=theme if theme is not None else current_theme())
        self.update()

    def _save(self) -> None:
        text = self.editor.toPlainText().strip()
        try:
            if text:
                self.profile_path.parent.mkdir(parents=True, exist_ok=True)
                self.profile_path.write_text(text + "\n", encoding="utf-8")
            elif self.profile_path.exists():
                self.profile_path.unlink()
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", f"{self.profile_path}\n{exc}")
            return
        self.accept()


class MemoryWindow(QDialog):
    """记忆库窗（**v2 可编辑** 非模态单例）。用法::

        win = MemoryWindow("仓田真白")
        win.snapshot_requested.connect(bridge.on_memory_refresh)   # UiBridge 接线
        win.query_requested.connect(bridge.on_memory_query)
        win.detail_requested.connect(bridge.on_memory_detail)
        win.write_requested.connect(bridge.on_memory_write)
        win.audit_requested.connect(bridge.on_memory_audit)
        win.show()        # 非模态；不要用 exec()

    数据/写结果由 ``apply_*`` 注入（Qt 线程，plain dict）；**本类不碰 DB**。
    """

    snapshot_requested = Signal()
    query_requested = Signal(dict)
    detail_requested = Signal(int)
    write_requested = Signal(dict)
    audit_requested = Signal()
    closed_to_host = Signal()

    def __init__(
        self,
        display_name: str = "仓田真白",
        *,
        user_name: str = "用户",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.display_name = str(display_name or "仓田真白")
        self.user_name = str(user_name or "用户")

        self._snapshot: Dict[str, Any] = {}
        self._rows: List[Dict[str, Any]] = []
        self._total = 0
        self._offset = 0
        self._limit = DEFAULT_LIMIT
        self._db_total: Optional[int] = None
        self._scope_counts: Dict[str, int] = {}
        #: 列表首次查询是否已回来（决定「加载中」与「无匹配」的边界）
        self._query_loaded = False
        self._selected_id = 0
        #: 最近一次 apply_detail 的完整行（编辑/删除/置顶要 owner、expected_content、pinned）
        self._detail_row: Dict[str, Any] = {}
        self._extract_after_turns = _DEFAULT_EXTRACT_TURNS
        #: 写操作状态：pending_op = ""/"add"/"update"/...；busy 时禁写按钮防重复提交
        self._pending_op = ""
        self._write_busy = False
        self._trace_seq = 0
        #: 编辑对话框 pinned 的「后续 pin」（主写成功后作为独立一次 pin 写入；白名单不放 pinned）
        self._queued_pin: Optional[Dict[str, Any]] = None
        #: 写成功后置一次提示；下次快照渲染时并到状态栏（随后清空）
        self._pending_status_note = ""
        #: 写成功后希望选中的条目 id（新增/编辑后刷新列表时保持定位）
        self._preferred_selected_id = 0
        #: 错误条来源（snapshot/query/write/audit）：并发返回时不让快照成功吞掉列表错误
        self._error_scope = ""
        #: 子窗口（非阻塞模态）：编辑对话框 / 审计查看器
        self._edit_dialog: Optional["MemoryEditDialog"] = None
        self._audit_dialog: Optional["MemoryAuditDialog"] = None
        self._profile_dialog: Optional["UserProfileDialog"] = None

        # 搜索防抖定时器（daemon 式 QTimer：控件就绪后才连 timeout）
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._on_debounce_timeout)

        self.setObjectName("MemoryDialog")
        self.setWindowTitle(f"记忆库 · {self.display_name}")
        self.setModal(False)                         # 非模态（测试锁死：别用 exec()）
        self.setProperty("role", "page")              # 全局 QSS 页面底色
        self.resize(1100, 720)                       # 双栏控制台（design §2.3）
        self.setMinimumSize(900, 600)
        self.setSizeGripEnabled(True)

        self._build_ui()
        _apply_light_palette(self)
        # 不调用 setStyleSheet：外观全部来自 app 级 ``build_qss``（tokens.py 唯一色源）。
        log.info(
            "[memory] 记忆库窗已构造（双栏控制台，非模态）：display=%s user=%s；"
            "本窗不写 DB/config（Qt 线程不碰 SQLite，数据经 UiBridge 注入）",
            self.display_name, self.user_name,
        )

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(
            SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        root.setSpacing(SPACING["sm"])

        # 顶部工具栏分组（新增 / 导出·导入 / 审计 + 个人信息）
        root.addWidget(self._build_toolbar_card())

        # 错误条：错误不被吞；成功快照/列表后自动收起
        self.error_banner = QFrame()
        self.error_banner.setObjectName("MemoryErrorBanner")
        self.error_banner.setProperty("role", "card")
        self.error_banner.setProperty("tone", "danger")
        banner_row = QHBoxLayout(self.error_banner)
        banner_row.setContentsMargins(
            SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])
        banner_row.setSpacing(SPACING["sm"])
        self.error_banner_label = QLabel("")
        self.error_banner_label.setObjectName("MemoryErrorBannerText")
        self.error_banner_label.setProperty("tone", "error")
        self.error_banner_label.setWordWrap(True)
        banner_row.addWidget(self.error_banner_label, 1)
        self.error_banner.setVisible(False)
        root.addWidget(self.error_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING["md"])
        body.addWidget(self._build_left_column(), 0)
        body.addWidget(self._build_right_column(), 1)
        root.addLayout(body, 1)
        root.addWidget(self._build_footer())

    @staticmethod
    def _group_label(text: str) -> QLabel:
        """工具栏分组小标题（role=caption；只是视觉分组，不参与业务）。"""
        label = QLabel(str(text))
        label.setProperty("role", "caption")
        return label

    def _build_toolbar_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("MemoryToolbarCard")
        card.setProperty("role", "card")
        card.setProperty("tone", "muted")
        row = QHBoxLayout(card)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        row.addLayout(self._build_toolbar(), 1)
        return card

    # -- 顶部工具栏：新增 / 导出 / 导入 / 查看审计 -------------------------
    def _build_toolbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(SPACING["sm"])
        self.add_button = QPushButton("新增记忆…")
        self.add_button.setObjectName("MemoryPrimary")
        self.add_button.setProperty("variant", "primary")
        self.add_button.setToolTip("手动新增一条长期记忆（默认 kind=manual、重要度 60）")
        self.export_button = QPushButton("导出…")
        self.export_button.setObjectName("MemoryToolbar")
        self.export_button.setProperty("variant", "ghost")
        self.export_button.setToolTip("把长期记忆导出为 JSON（当前范围筛选：全部/本角色/跨角色）")
        self.import_button = QPushButton("导入…")
        self.import_button.setObjectName("MemoryToolbar")
        self.import_button.setProperty("variant", "ghost")
        self.import_button.setToolTip("从 JSON 导入记忆：merge（按内容去重合并）/ replace（先自动备份再整体替换）")
        self.audit_button = QPushButton("查看审计")
        self.audit_button.setObjectName("MemoryToolbar")
        self.audit_button.setProperty("variant", "ghost")
        self.audit_button.setToolTip("查看最近写操作审计（_data/memory-audit.jsonl，只读）")
        self.profile_button = QPushButton("我的信息…")
        self.profile_button.setObjectName("MemoryToolbar")
        self.profile_button.setProperty("variant", "ghost")
        self.profile_button.setToolTip(
            "填写关于你的信息（称呼/喜好/习惯）：追加到人设末尾，每次对话全局生效，"
            "不受记忆条数上限影响")
        bar.addWidget(self._group_label("记忆"))
        bar.addWidget(self.add_button)
        bar.addSpacing(SPACING["md"])
        bar.addWidget(self._group_label("数据"))
        bar.addWidget(self.export_button)
        bar.addWidget(self.import_button)
        bar.addSpacing(SPACING["md"])
        bar.addWidget(self._group_label("审计"))
        bar.addWidget(self.audit_button)
        bar.addStretch(1)
        bar.addWidget(self.profile_button)
        self.add_button.clicked.connect(self._on_add_clicked)
        self.export_button.clicked.connect(self._on_export_clicked)
        self.import_button.clicked.connect(self._on_import_clicked)
        self.audit_button.clicked.connect(self._on_audit_clicked)
        self.profile_button.clicked.connect(self._on_profile_clicked)
        return bar

    def _on_profile_clicked(self) -> None:
        from shared import paths as shared_paths

        base = shared_paths.resources_dir() / "characters"
        profile = base / self.display_name / "用户信息.md"
        template = base / "用户信息.example.txt"
        dialog = UserProfileDialog(profile, template if template.is_file() else None,
                                   display_name=self.display_name, parent=self)
        # 非模态：不在主路径 exec()（与记忆库/编辑窗同一约定），保存后回调刷新状态
        self._profile_dialog = dialog
        dialog.accepted.connect(lambda p=profile: self._on_profile_saved(p))
        dialog.open()

    def _on_profile_saved(self, profile) -> None:
        log.info("[memory] 用户信息已保存：%s（下一轮对话人设热加载生效）", profile)
        self._set_status("已保存「我的信息」：下一轮对话即生效（全局人设，不受记忆上限影响）")


    # -- 左栏卡片：标题 / 计数 / 搜索 / 筛选 / 列表 / 三态 / 分页 ---------
    def _build_left_column(self) -> QWidget:
        card = QFrame()
        self.left_card = card
        card.setObjectName("MemoryLeftCard")
        card.setProperty("role", "card")
        card.setFixedWidth(352)
        col = QVBoxLayout(card)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACING["sm"])

        header = QHBoxLayout()
        header.setSpacing(SPACING["sm"])
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel(f"记忆库 · {self.display_name}")
        title.setObjectName("MemoryTitle")
        title.setProperty("role", "h1")
        subtitle = QLabel("可编辑 v2 · 写库经 asyncio 线程 · 写操作记入审计")
        subtitle.setObjectName("MemorySubtitle")
        subtitle.setProperty("role", "hint")
        subtitle.setWordWrap(True)
        subtitle.setToolTip(
            "可编辑模式 v2（写库经 asyncio 线程；写操作记入审计 jsonl（含修改前正文快照，可追溯）；"
            "仅「导入覆盖」会先自动备份到 _data/backups/；关系/心情/会话只读）"
            "· 注入预览与回合同源（relationship.build_memory_block）· 关窗=隐藏，下次打开自动刷新"
        )
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)
        self.count_label = QLabel("共 0 条，已显示 0")
        self.count_label.setObjectName("MemoryCount")
        self.count_label.setProperty("role", "hint")
        self.count_label.setWordWrap(True)
        header.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignTop
                         | Qt.AlignmentFlag.AlignRight)
        col.addLayout(header)

        self.search = QLineEdit()
        self.search.setObjectName("MemorySearch")
        self.search.setPlaceholderText("搜索记忆内容（子串，防抖 250ms）")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search_text_changed)
        self.search.returnPressed.connect(self._on_search_submitted)
        col.addWidget(self.search)

        filters = QHBoxLayout()
        filters.setSpacing(SPACING["sm"])
        self.scope_combo = QComboBox()
        self.scope_combo.setObjectName("MemoryScopeFilter")
        for value, label in SCOPE_CHOICES:
            self.scope_combo.addItem(label, value)
        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("MemoryKindFilter")
        self.kind_combo.addItem("全部类型", "")
        for kind in KIND_ORDER:
            self.kind_combo.addItem(str(MEMORY_KIND_LABELS.get(kind, kind)), kind)
        self.scope_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.kind_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.scope_combo, 1)
        filters.addWidget(self.kind_combo, 1)
        col.addLayout(filters)

        # 列表行卡片感：两行文本 + 行高 + item margin/圆角（全局 QSS 的 QListWidget::item）
        self.list = QListWidget()
        self.list.setObjectName("MemoryList")
        self.list.setProperty("role", "memory-list")
        self.list.setWordWrap(True)
        self.list.setSpacing(SPACING["xs"])
        self.list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.currentRowChanged.connect(self._on_row_changed)
        col.addWidget(self.list, 1)

        # 三态之一：真库记忆=0（解释原因，不能只留一片空白）
        self.empty_panel = self._build_empty_panel()
        col.addWidget(self.empty_panel, 1)

        # 三态之二：加载中（快照/列表在 asyncio 线程读取）
        self.loading_panel = self._build_loading_panel()
        col.addWidget(self.loading_panel, 1)

        # 三态之三：错误（错误条 + 列表区错误态；不吞错误）
        self.error_panel = self._build_error_panel()
        col.addWidget(self.error_panel, 1)

        self.no_match_label = QLabel("没有匹配的记忆（试试清空搜索 / 筛选）")
        self.no_match_label.setObjectName("MemoryNoMatch")
        self.no_match_label.setProperty("role", "hint")
        self.no_match_label.setWordWrap(True)
        self.no_match_label.setVisible(False)
        col.addWidget(self.no_match_label)

        pager = QHBoxLayout()
        pager.setSpacing(SPACING["sm"])
        self.prev_button = QPushButton("上一页")
        self.prev_button.setObjectName("MemoryPrevPage")
        self.prev_button.setProperty("variant", "ghost")
        self.next_button = QPushButton("下一页")
        self.next_button.setObjectName("MemoryNextPage")
        self.next_button.setProperty("variant", "ghost")
        self.page_label = QLabel("第 1/1 页")
        self.page_label.setObjectName("MemoryPage")
        self.page_label.setProperty("role", "hint")
        self.prev_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.prev_button.clicked.connect(self._on_prev_page)
        self.next_button.clicked.connect(self._on_next_page)
        pager.addWidget(self.prev_button)
        pager.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        pager.addWidget(self.next_button)
        col.addLayout(pager)

        # 参考图其余页 v2 仍不做：只留占位说明，别让用户以为漏了
        self.planned_hint = QLabel(
            "规划中（v2 不做）：记忆相册 / 聊天记录 / 数据统计 —— 见 docs/progress-S6m.md 待办"
        )
        self.planned_hint.setObjectName("MemoryPlanned")
        self.planned_hint.setProperty("role", "caption")
        self.planned_hint.setWordWrap(True)
        col.addWidget(self.planned_hint)

        self._set_list_state("loading")
        return card

    def _build_empty_panel(self) -> QWidget:
        """空记忆态：解释「为什么没有」+ 关系/最近说过仍会注入（design §1.3）。"""
        panel = QWidget()
        panel.setObjectName("MemoryEmptyPanel")
        empty = QVBoxLayout(panel)
        empty.setContentsMargins(
            SPACING["xs"], SPACING["sm"], SPACING["xs"], SPACING["sm"])
        empty.setSpacing(SPACING["sm"])
        self.empty_title = QLabel(EMPTY_TITLE)
        self.empty_title.setObjectName("MemoryEmptyTitle")
        self.empty_title.setProperty("role", "empty-title")
        self.empty_title.setWordWrap(True)
        self.empty_hint = QLabel(self._empty_hint_text())
        self.empty_hint.setObjectName("MemoryHint")
        self.empty_hint.setProperty("role", "empty-body")
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        # 最小窗口 900×600 下文案较长：放进透明滚动区，宁可滚动也不裁字
        self.empty_hint_scroll = QScrollArea()
        self.empty_hint_scroll.setObjectName("MemoryEmptyHintScroll")
        self.empty_hint_scroll.setWidgetResizable(True)
        self.empty_hint_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.empty_hint_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.empty_hint_scroll.setWidget(self.empty_hint)
        self.recheck_button = QPushButton("重新检查")
        self.recheck_button.setObjectName("MemoryRecheck")
        self.recheck_button.setProperty("variant", "ghost")
        self.recheck_button.clicked.connect(self._on_recheck_clicked)
        empty.addWidget(self.empty_title)
        empty.addWidget(self.empty_hint_scroll, 1)
        empty.addWidget(self.recheck_button, 0, Qt.AlignmentFlag.AlignLeft)
        panel.setVisible(False)
        return panel

    def _build_loading_panel(self) -> QWidget:
        """加载中态（不新增 QProgressBar：关系区固定 4 条细条）。"""
        panel = QWidget()
        panel.setObjectName("MemoryLoadingPanel")
        loading = QVBoxLayout(panel)
        loading.setContentsMargins(
            SPACING["xs"], SPACING["lg"], SPACING["xs"], SPACING["lg"])
        loading.setSpacing(SPACING["sm"])
        loading.addStretch(1)
        title = QLabel("正在读取记忆库…")
        title.setObjectName("MemoryLoadingTitle")
        title.setProperty("role", "empty-title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body = QLabel("统计 / 关系 / 列表在 asyncio 线程读取，Qt 主线程不阻塞。")
        body.setObjectName("MemoryLoadingBody")
        body.setProperty("role", "empty-body")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading.addWidget(title)
        loading.addWidget(body)
        loading.addStretch(1)
        panel.setVisible(False)
        return panel

    def _build_error_panel(self) -> QWidget:
        """列表读取错误态（错误条之外的列表区兜底；保留状态栏红字与原因）。"""
        panel = QWidget()
        panel.setObjectName("MemoryErrorPanel")
        error = QVBoxLayout(panel)
        error.setContentsMargins(
            SPACING["xs"], SPACING["lg"], SPACING["xs"], SPACING["lg"])
        error.setSpacing(SPACING["sm"])
        error.addStretch(1)
        title = QLabel("记忆列表读取失败")
        title.setObjectName("MemoryErrorTitle")
        title.setProperty("role", "empty-title")
        title.setProperty("tone", "error")
        self.list_error_label = QLabel("")
        self.list_error_label.setObjectName("MemoryErrorDetail")
        self.list_error_label.setProperty("role", "empty-body")
        self.list_error_label.setWordWrap(True)
        self.error_retry_button = QPushButton("重新检查")
        self.error_retry_button.setObjectName("MemoryErrorRetry")
        self.error_retry_button.setProperty("variant", "ghost")
        self.error_retry_button.clicked.connect(self._on_recheck_clicked)
        error.addWidget(title)
        error.addWidget(self.list_error_label)
        error.addWidget(self.error_retry_button, 0, Qt.AlignmentFlag.AlignLeft)
        error.addStretch(1)
        panel.setVisible(False)
        return panel

    # -- 右栏（可滚动）：详情 / 关系 / 注入预览 ---------------------------
    def _build_right_column(self) -> QWidget:
        scroll = QScrollArea()
        self.right_scroll = scroll
        scroll.setObjectName("MemoryRightScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("MemoryRightHolder")
        col = QVBoxLayout(holder)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACING["md"])

        col.addWidget(self._build_detail_card())
        col.addWidget(self._build_relationship_card())
        col.addWidget(self._build_preview_card(), 1)

        scroll.setWidget(holder)
        return scroll

    def _build_detail_card(self) -> QFrame:
        """详情卡片 + 写操作；无选中时显示空态（不显示空白表单）。"""
        card = QFrame()
        card.setObjectName("MemoryDetailCard")
        card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])

        header = QHBoxLayout()
        header.setSpacing(SPACING["sm"])
        title = QLabel("详情")
        title.setObjectName("MemoryDetailTitle")
        title.setProperty("role", "h3")
        hint = QLabel("可编辑：新增/编辑/删除/置顶只影响记忆条目")
        hint.setObjectName("MemoryDetailHint")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        header.addWidget(title)
        header.addWidget(hint, 1)
        layout.addLayout(header)

        self.detail_empty_panel = QWidget()
        self.detail_empty_panel.setObjectName("MemoryDetailEmpty")
        empty = QVBoxLayout(self.detail_empty_panel)
        empty.setContentsMargins(0, SPACING["sm"], 0, SPACING["sm"])
        empty.setSpacing(SPACING["xs"])
        empty_title = QLabel("未选择记忆")
        empty_title.setObjectName("MemoryDetailEmptyTitle")
        empty_title.setProperty("role", "empty-title")
        empty_body = QLabel("在左侧列表选择一条记忆，这里会显示完整内容、类型/范围/重要度，"
                            "以及编辑 / 删除 / 置顶操作。")
        empty_body.setObjectName("MemoryDetailEmptyBody")
        empty_body.setProperty("role", "empty-body")
        empty_body.setWordWrap(True)
        empty.addWidget(empty_title)
        empty.addWidget(empty_body)
        layout.addWidget(self.detail_empty_panel)

        self.detail_body = QWidget()
        self.detail_body.setObjectName("MemoryDetailBody")
        body = QVBoxLayout(self.detail_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING["sm"])
        self.detail_content = QPlainTextEdit()
        self.detail_content.setObjectName("MemoryDetailContent")
        self.detail_content.setReadOnly(True)
        self.detail_content.setPlaceholderText("在左侧列表选一条记忆，这里显示完整内容")
        self.detail_content.setFixedHeight(92)
        self.detail_meta = QLabel("—")
        self.detail_meta.setObjectName("MemoryDetailMeta")
        self.detail_meta.setProperty("role", "hint")
        self.detail_meta.setWordWrap(True)
        detail_actions = QHBoxLayout()
        detail_actions.setSpacing(SPACING["sm"])
        self.edit_button = QPushButton("编辑")
        self.edit_button.setObjectName("MemoryEditAction")
        self.edit_button.setProperty("variant", "primary")
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("MemoryDanger")
        self.delete_button.setProperty("variant", "danger")
        self.pin_button = QPushButton("置顶")
        self.pin_button.setObjectName("MemoryPinAction")
        self.pin_button.setProperty("variant", "ghost")
        self.pin_button.setCheckable(True)
        self.edit_button.setToolTip("编辑选中记忆的 内容/类型/重要度/置顶（范围不可改）")
        self.delete_button.setToolTip("删除选中记忆（会先自动备份 + 二次确认）")
        self.pin_button.setToolTip("置顶：不会被 memory.max_memories=300 上限淘汰")
        for button in (self.edit_button, self.delete_button, self.pin_button):
            button.setEnabled(False)
            detail_actions.addWidget(button)
        detail_actions.addStretch(1)
        self.edit_button.clicked.connect(self._on_edit_clicked)
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.pin_button.clicked.connect(self._on_pin_clicked)
        body.addWidget(self.detail_content)
        body.addWidget(self.detail_meta)
        body.addLayout(detail_actions)
        self.detail_body.setVisible(False)
        layout.addWidget(self.detail_body)
        return card

    def _build_relationship_card(self) -> QFrame:
        """关系与心情（只读）：好感/信任/熟悉度/心情 四项「细进度条 + 数字」。"""
        card = QFrame()
        card.setObjectName("MemoryRelationshipCard")
        card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["xs"])

        header = QHBoxLayout()
        header.setSpacing(SPACING["sm"])
        title = QLabel("关系与心情")
        title.setObjectName("MemoryRelationshipTitle")
        title.setProperty("role", "h3")
        hint = QLabel("只读 · 0–100")
        hint.setObjectName("MemoryRelationshipHint")
        hint.setProperty("role", "hint")
        header.addWidget(title)
        header.addWidget(hint)
        header.addStretch(1)
        layout.addLayout(header)

        self.affection_row, self.affection_bar, self.affection_value = \
            self._build_metric_row("好感度")
        self.trust_row, self.trust_bar, self.trust_value = self._build_metric_row("信任")
        self.familiarity_row, self.familiarity_bar, self.familiarity_value = \
            self._build_metric_row("熟悉度")
        self.mood_row, self.mood_bar, self.mood_value = self._build_metric_row("当前心情")
        for row_widget in (self.affection_row, self.trust_row,
                           self.familiarity_row, self.mood_row):
            layout.addWidget(row_widget)
        self.relationship_label = QLabel("—")
        self.relationship_label.setObjectName("MemoryRelationship")
        self.relationship_label.setProperty("role", "hint")
        self.relationship_label.setWordWrap(True)
        layout.addWidget(self.relationship_label)
        mood_hint = QLabel("最近 10 条心情/关系流水（mood_events，只读）")
        mood_hint.setObjectName("MemoryMoodHint")
        mood_hint.setProperty("role", "hint")
        layout.addWidget(mood_hint)
        self.mood_list = QListWidget()
        self.mood_list.setObjectName("MemoryMoodList")
        self.mood_list.setProperty("role", "mood-list")
        self.mood_list.setWordWrap(True)
        self.mood_list.setSpacing(2)
        self.mood_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.mood_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mood_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.mood_list.setMaximumHeight(96)
        layout.addWidget(self.mood_list)
        return card

    def _build_preview_card(self) -> QFrame:
        """注入预览（与回合步骤 2 同源；原有功能保留）。"""
        card = QFrame()
        card.setObjectName("MemoryPreviewCard")
        card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["xs"])

        header = QHBoxLayout()
        header.setSpacing(SPACING["sm"])
        title = QLabel("注入预览")
        title.setObjectName("MemoryPreviewTitle")
        title.setProperty("role", "h3")
        hint = QLabel("下一轮她实际会看到的那段")
        hint.setObjectName("MemoryPreviewHint")
        hint.setProperty("role", "hint")
        header.addWidget(title)
        header.addWidget(hint)
        header.addStretch(1)
        layout.addLayout(header)

        self.preview_note = QLabel(
            "每轮实时生成，改动在下一轮生效；标题/正文与 host.brain.context_blocks 注入同源。"
        )
        self.preview_note.setObjectName("MemoryPreviewNote")
        self.preview_note.setProperty("role", "hint")
        self.preview_note.setWordWrap(True)
        self.preview_text = QPlainTextEdit()
        self.preview_text.setObjectName("MemoryPreviewContent")
        self.preview_text.setReadOnly(True)
        self.preview_text.setPlaceholderText("（等待快照…）")
        self.preview_text.setMinimumHeight(140)
        self.preview_meta = QLabel("—")
        self.preview_meta.setObjectName("MemoryPreviewMeta")
        self.preview_meta.setProperty("role", "hint")
        self.preview_meta.setWordWrap(True)
        layout.addWidget(self.preview_note)
        layout.addWidget(self.preview_text, 1)
        layout.addWidget(self.preview_meta)
        return card

    @staticmethod
    def _build_metric_row(title: str) -> tuple[QWidget, QProgressBar, QLabel]:
        """关系数值一行：名称 + 细进度条(0-100) + 「N/100（标签）」。"""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        name = QLabel(f"{title}")
        name.setObjectName("MemoryMetricName")
        name.setProperty("role", "hint")
        name.setFixedWidth(56)
        bar = QProgressBar(holder)
        bar.setObjectName("MemoryMetricBar")
        bar.setProperty("role", "metric")
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)                       # 细进度条（design §2.3）
        # 原生 Windows 样式会忽略 palette（画出系统绿条）；这里只对指标条用 Fusion，
        # 保证颜色仍来自 token（不写局部样式表、不出现裸色值）。
        metric_style = _metric_bar_style()
        if metric_style is not None:
            bar.setStyle(metric_style)
            # QStyle 没有 QObject 父对象；挂在 bar 上保证生命周期覆盖整个窗口。
            bar._metric_style = metric_style
        # 全局 QSS 没有 QProgressBar 规则：用 token 色写进 palette（不写局部样式表）
        bar_palette = bar.palette()
        bar_palette.setColor(QPalette.ColorRole.Highlight, _token_color("primary"))
        bar_palette.setColor(QPalette.ColorRole.Base, _token_color("card-muted"))
        bar.setPalette(bar_palette)
        value = QLabel("—")
        value.setObjectName("MemoryMetricValue")
        value.setMinimumWidth(150)
        value_font = value.font()
        value_font.setPixelSize(int(FONT_SIZES["md"]))
        value_font.setBold(True)
        value.setFont(value_font)
        row.addWidget(name)
        row.addWidget(bar, 1)
        row.addWidget(value)
        return holder, bar, value

    def apply_theme(self, theme: str | None = None) -> None:
        """按当前生效主题刷新主窗、关系进度条与已打开子窗口的 QPalette。"""
        resolved = theme if theme is not None else current_theme()
        _apply_light_palette(self, theme=resolved)
        for bar in (
            getattr(self, "affection_bar", None),
            getattr(self, "trust_bar", None),
            getattr(self, "familiarity_bar", None),
            getattr(self, "mood_bar", None),
        ):
            if bar is None:
                continue
            bar_palette = bar.palette()
            bar_palette.setColor(QPalette.ColorRole.Highlight, _token_color("primary", theme=resolved))
            bar_palette.setColor(QPalette.ColorRole.Base, _token_color("card-muted", theme=resolved))
            bar.setPalette(bar_palette)
        for dlg in (self._edit_dialog, self._audit_dialog, self._profile_dialog):
            if dlg is not None and hasattr(dlg, "apply_theme"):
                dlg.apply_theme(resolved)
        self.update()

    # -- 底栏：状态栏 + 刷新 + 可编辑徽标 ---------------------------------
    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("MemoryFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        self.status_label = QLabel("正在读取记忆库…（v2 可编辑）")
        self.status_label.setObjectName("MemoryStatus")
        self.status_label.setProperty("role", "hint")
        self.status_label.setProperty("tone", "muted")
        self.status_label.setWordWrap(True)
        row.addWidget(self.status_label, 1)
        self.readonly_badge = QLabel("可编辑 v2 · 写库经 asyncio 线程")
        self.readonly_badge.setObjectName("MemoryBadge")
        self.readonly_badge.setProperty("role", "caption")
        self.readonly_badge.setProperty("tone", "accent")
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.setObjectName("MemoryRefresh")
        self.refresh_button.setProperty("variant", "primary")
        self.refresh_button.clicked.connect(self._on_refresh_clicked)
        row.addWidget(self.readonly_badge)
        row.addWidget(self.refresh_button)
        return footer

    # ------------------------------------------------------------------ #
    # 用户动作 → 信号（UiBridge 负责查 DB）
    # ------------------------------------------------------------------ #
    def query_params(self) -> Dict[str, Any]:
        """当前搜索/筛选/分页条件（UiBridge 原样转给 librarian.memory_query）。"""
        return {
            "query": str(self.search.text()).strip(),
            "kind": str(self.kind_combo.currentData() or ""),
            "scope": str(self.scope_combo.currentData() or "all"),
            "offset": int(self._offset),
            "limit": int(self._limit),
        }

    def request_refresh(self) -> None:
        """打开/刷新：请求完整快照（UiBridge 收到后查 snapshot + 首屏列表）。"""
        self.set_loading()
        self.snapshot_requested.emit()

    def _on_refresh_clicked(self) -> None:
        self.request_refresh()

    def _on_recheck_clicked(self) -> None:
        """空态「重新检查」（真库为 0 条时用户唯一的动作）：清筛选 + 重新抓快照。"""
        self._offset = 0
        self.request_refresh()

    def _on_search_text_changed(self, _text: str) -> None:
        # 防抖：250ms 内的连续输入只发一次 query（design §2.1）
        self._search_timer.start(SEARCH_DEBOUNCE_MS)

    def _on_search_submitted(self) -> None:
        self._search_timer.stop()
        self._offset = 0
        self._emit_query()

    def _on_filter_changed(self, _index: int) -> None:
        self._offset = 0
        self._emit_query()

    def _on_prev_page(self) -> None:
        self._offset = max(0, self._offset - self._limit)
        self._emit_query()

    def _on_next_page(self) -> None:
        self._offset = self._offset + self._limit
        self._emit_query()

    def _on_debounce_timeout(self) -> None:
        self._offset = 0
        self._emit_query()

    def _emit_query(self) -> None:
        self.query_requested.emit(self.query_params())
        log.debug("[memory] 请求列表：%s", self.query_params())

    def _on_row_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.list.item(row)
        if item is None:
            return
        memory_id = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        if memory_id:
            self.detail_requested.emit(memory_id)

    # ------------------------------------------------------------------ #
    # v2 写操作（用户动作 → write_requested；真正写库在 asyncio 线程）
    # ------------------------------------------------------------------ #
    def _next_trace(self, op: str) -> str:
        self._trace_seq += 1
        return "ui-mem-%s-%d" % (str(op or "op"), self._trace_seq)

    def _set_busy(self, busy: bool) -> None:
        """写请求在途：禁写按钮防重复提交（刷新/浏览不禁）。"""
        self._write_busy = bool(busy)
        for button in (self.add_button, self.edit_button, self.delete_button,
                       self.pin_button, self.import_button, self.export_button):
            try:
                button.setEnabled(not busy)
            except Exception:                                    # noqa: BLE001
                pass
        # 详情操作在无选中时保持禁用（写完成后由 apply_detail 重新启用）
        if not busy:
            self._sync_detail_buttons()

    def _selected_detail(self) -> Dict[str, Any]:
        row = self._detail_row if isinstance(self._detail_row, dict) else {}
        if not row or int(row.get("id") or 0) <= 0:
            return {}
        return dict(row)

    def _sync_detail_buttons(self) -> None:
        row = self._selected_detail()
        has_row = bool(row)
        self.edit_button.setEnabled(has_row and not self._write_busy)
        self.delete_button.setEnabled(has_row and not self._write_busy)
        self.pin_button.setEnabled(has_row and not self._write_busy)
        if has_row:
            pinned = bool(row.get("pinned"))
            self.pin_button.setChecked(pinned)
            self.pin_button.setText("取消置顶" if pinned else "置顶")
        else:
            self.pin_button.setChecked(False)
            self.pin_button.setText("置顶")

    def _emit_write(self, payload: Dict[str, Any]) -> None:
        """统一出口：置 busy → 发 write_requested（UiBridge 提交 asyncio，Qt 不碰 DB）。"""
        if not isinstance(payload, dict):
            return
        if self._write_busy:
            log.info("[ui.memory] 已有写在途，忽略重复点击：op=%s", payload.get("op"))
            return
        payload = dict(payload)
        payload["trace"] = str(payload.get("trace") or self._next_trace(payload.get("op", "")))
        self._pending_op = str(payload.get("op") or "")
        self._set_busy(True)
        log.info("[ui.memory] 写请求：op=%s trace=%s", payload.get("op"), payload["trace"])
        self.write_requested.emit(payload)

    def _on_add_clicked(self) -> None:
        if self._write_busy:
            return
        self._open_edit_dialog(mode="add", data={})

    def _on_edit_clicked(self) -> None:
        row = self._selected_detail()
        if not row:
            return
        self._open_edit_dialog(mode="edit", data=row)

    def _open_edit_dialog(self, *, mode: str, data: Dict[str, Any]) -> None:
        dialog = self._edit_dialog
        if dialog is not None:
            try:
                dialog.raise_()
                dialog.activateWindow()
                return
            except Exception:                                    # noqa: BLE001
                self._edit_dialog = None
        try:
            dialog = MemoryEditDialog(self, mode=mode, data=data)
        except Exception:                                        # noqa: BLE001
            log.exception("[ui.memory] 打开编辑对话框失败（忽略）")
            self._set_status("打开编辑对话框失败（详见日志）", error=True)
            return
        dialog.saved.connect(lambda values: self._on_edit_saved(mode, dialog, values))
        dialog.finished.connect(lambda _code: self._on_edit_dialog_closed(dialog))
        self._edit_dialog = dialog
        dialog.open()                                            # 非阻塞模态（不是 exec）

    def _on_edit_dialog_closed(self, dialog: Any) -> None:
        if self._edit_dialog is dialog:
            self._edit_dialog = None

    def _on_edit_saved(self, mode: str, dialog: Any, values: Dict[str, Any]) -> None:
        """编辑对话框「保存」→ 组织写请求（新增或更新）；pinned 变更作为后续一次 pin。"""
        row = self._selected_detail()
        payload: Dict[str, Any] = {
            "op": "add" if mode == "add" else "update",
            "kind": values.get("kind", "manual"),
            "content": values.get("content", ""),
            "importance": values.get("importance", 60),
            "trace": self._next_trace("add" if mode == "add" else "update"),
        }
        if mode == "add":
            payload["scope"] = values.get("scope", "character")
            followup_owner = "__global__" if payload["scope"] == "global" else ""
        else:
            payload["memory_id"] = int(row.get("id") or 0)
            payload["owner"] = str(row.get("character") or "")
            payload["expected_content"] = str(row.get("content") or "")
            followup_owner = payload["owner"]
        # 置顶变更：主写入成功后作为一次独立 pin（写库 API 白名单不放 pinned，语义清晰）
        self._queued_pin = {
            "wanted": bool(values.get("pinned")),
            "current": bool(row.get("pinned")) if mode == "edit" else False,
            "owner": followup_owner,
            "memory_id": payload.get("memory_id") or 0,
            "close_dialog": True,
        }
        self._edit_dialog_busy(dialog, True)
        self._emit_write(payload)

    @staticmethod
    def _edit_dialog_busy(dialog: Any, busy: bool) -> None:
        try:
            dialog.set_sending(bool(busy))
        except Exception:                                        # noqa: BLE001
            pass

    def _on_delete_clicked(self) -> None:
        row = self._selected_detail()
        if not row:
            return
        content = str(row.get("content") or "")
        snippet = content if len(content) <= 40 else content[:40] + "…"
        if not self._confirm("删除记忆", "确定删除这条记忆吗？\n\n「%s」\n\n"
                             "删除会记入审计 jsonl（含删除前正文快照，可事后追溯），"
                             "但不会自动生成备份文件（如需留档请先「导出…」）。此操作不可撤销。"
                             % snippet):
            log.info("[ui.memory] 用户取消删除 id=%s", row.get("id"))
            return
        self._emit_write({
            "op": "delete",
            "ids": [int(row.get("id") or 0)],
            "owner": str(row.get("character") or ""),
            "trace": self._next_trace("delete"),
        })

    def _on_pin_clicked(self) -> None:
        row = self._selected_detail()
        if not row:
            return
        target = not bool(row.get("pinned"))
        self._emit_write({
            "op": "pin",
            "memory_id": int(row.get("id") or 0),
            "owner": str(row.get("character") or ""),
            "pinned": target,
            "trace": self._next_trace("pin"),
        })

    def _on_export_clicked(self) -> None:
        if self._write_busy:
            return
        path = self._ask_export_path()
        if not path:
            return
        scope = str(self.scope_combo.currentData() or "all")
        if scope not in ("all", "character", "global"):
            scope = "all"
        self._emit_write({"op": "export", "path": path, "scope": scope,
                          "trace": self._next_trace("export")})

    def _on_import_clicked(self) -> None:
        if self._write_busy:
            return
        path = self._ask_import_path()
        if not path:
            return
        mode = self._ask_import_mode()
        if mode not in ("merge", "replace"):
            log.info("[ui.memory] 用户取消导入（mode=%r）", mode)
            return
        if mode == "replace" and not self._confirm(
                "导入并覆盖记忆",
                "覆盖（replace）会**先自动备份**，然后用文件内容整体替换当前范围的记忆。\n\n"
                "文件：%s\n\n确定继续？" % path):
            log.info("[ui.memory] 用户取消 replace 导入")
            return
        self._emit_write({"op": "import", "path": path, "mode": mode,
                          "trace": self._next_trace("import")})

    def _on_audit_clicked(self) -> None:
        log.info("[ui.memory] 请求审计 tail（只读）")
        self.audit_requested.emit()

    # -- 可注入的对话框包装（offscreen 测试直接换方法；生产走 Qt 原生对话框）--
    def _ask_export_path(self) -> str:
        default_name = "mashiro-memories-%s.json" % time.strftime("%Y%m%d-%H%M")
        try:
            path, _filter = QFileDialog.getSaveFileName(
                self, "导出记忆 JSON", default_name, "JSON 文件 (*.json)")
        except Exception:                                        # noqa: BLE001
            log.exception("[ui.memory] 导出文件对话框失败")
            return ""
        return str(path or "")

    def _ask_import_path(self) -> str:
        try:
            path, _filter = QFileDialog.getOpenFileName(
                self, "选择要导入的记忆 JSON", "", "JSON 文件 (*.json)")
        except Exception:                                        # noqa: BLE001
            log.exception("[ui.memory] 导入文件对话框失败")
            return ""
        return str(path or "")

    def _ask_import_mode(self) -> str:
        """导入方式：合并（推荐）/ 覆盖 / 取消。返回 ``"merge"|"replace"|""``。"""
        try:
            box = QMessageBox(self)
            box.setWindowTitle("导入记忆")
            box.setText("选择导入方式：\n\n"
                        "· 合并（merge）：按 scope|类型|内容去重，追加新条目（推荐）\n"
                        "· 覆盖（replace）：先自动备份，再用文件内容整体替换当前范围")
            merge_button = box.addButton("合并（推荐）", QMessageBox.ButtonRole.AcceptRole)
            replace_button = box.addButton("覆盖（先备份）", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            _exec_message_box(box)
            clicked = box.clickedButton()
            if clicked is merge_button:
                return "merge"
            if clicked is replace_button:
                return "replace"
            return ""
        except Exception:                                        # noqa: BLE001
            log.exception("[ui.memory] 导入方式对话框失败（按取消处理）")
            return ""

    def _confirm(self, title: str, text: str) -> bool:
        """二次确认（危险操作）；测试可 monkeypatch 本方法。"""
        try:
            answer = QMessageBox.question(
                self, title, text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        except Exception:                                        # noqa: BLE001
            log.exception("[ui.memory] 二次确认对话框失败（按取消处理）")
            return False
        return answer == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ #
    # 数据注入（Qt 线程；全部 plain dict，异常不抛进 Qt）
    # ------------------------------------------------------------------ #
    def apply_snapshot(self, data: Any) -> None:
        """统计 + 关系 + 心情 + 注入预览（``librarian.memory_snapshot`` 的产物）。"""
        snapshot = dict(data or {}) if isinstance(data, dict) else {}
        self._snapshot = snapshot
        status = str(snapshot.get("status") or "")
        if status != "ok":
            self.apply_unavailable(str(snapshot.get("reason") or snapshot.get("error")
                                       or "记忆库快照不可用"))
            return
        stats = dict(snapshot.get("stats") or {})
        self._extract_after_turns = int(
            stats.get("extract_after_turns") or _DEFAULT_EXTRACT_TURNS)
        self._db_total = int(stats.get("total") or 0)
        self._scope_counts = dict(stats.get("by_scope") or {})
        if self._error_scope != "query":
            # 列表错误由 apply_query 的成功结果负责收起（并发时快照成功不能吞列表错误）
            self._clear_error()
        if self.empty_title.text() != EMPTY_TITLE:
            self.empty_title.setText(EMPTY_TITLE)
        self._render_stats(stats)
        self._render_relationship(dict(snapshot.get("relationship") or {}))
        self._render_mood_events(list(snapshot.get("mood_events") or []))
        self._render_preview(dict(snapshot.get("preview") or {}))
        self.empty_hint.setText(self._empty_hint_text())
        self._refresh_empty_state()

    def apply_query(self, data: Any) -> None:
        """列表分页结果（``librarian.memory_query`` 的产物）。"""
        result = dict(data or {}) if isinstance(data, dict) else {}
        status = str(result.get("status") or "")
        if status != "ok":
            reason = str(result.get("reason") or result.get("error") or "未知错误")
            self._set_status("记忆列表读取失败：%s" % reason, error=True)
            self._show_error("记忆列表读取失败：%s" % reason, scope="query")
            if self._rows:
                # 刷新失败：保留上次列表，避免把已有数据吞成空白
                self._set_list_state("list")
            else:
                self.list_error_label.setText(reason)
                self._set_list_state("error")
            return
        rows = [dict(row) for row in (result.get("rows") or []) if isinstance(row, dict)]
        self._rows = rows
        self._total = int(result.get("total") or 0)
        self._offset = int(result.get("offset") or 0)
        self._limit = max(1, int(result.get("limit") or DEFAULT_LIMIT))
        self._query_loaded = True
        self._clear_error()
        self._populate(rows)
        self._refresh_empty_state()
        self._update_count()
        self._update_pager()

    def apply_detail(self, data: Any) -> None:
        """单条详情（``librarian.memory_detail`` 的产物）。"""
        result = dict(data or {}) if isinstance(data, dict) else {}
        status = str(result.get("status") or "")
        if status != "ok":
            self._selected_id = 0
            self._detail_row = {}
            text = ("（该记忆已不存在——可能刚被删除/淘汰，点「刷新」重看列表）"
                    if status == "not_found" else "（详情读取失败；详见日志）")
            self.detail_empty_panel.setVisible(False)
            self.detail_body.setVisible(True)
            self.detail_content.setPlainText(text)
            self.detail_meta.setText("—")
            self._sync_detail_buttons()
            return
        row = dict(result.get("row") or {})
        if not row or int(row.get("id") or 0) <= 0:
            self._clear_detail()
            return
        self._selected_id = int(row.get("id") or 0)
        self._detail_row = row
        self.detail_empty_panel.setVisible(False)
        self.detail_body.setVisible(True)
        self.detail_content.setPlainText(str(row.get("content") or ""))
        source = row.get("source_message_id")
        pinned_text = " · 📌 已置顶（不会被 300 上限淘汰）" if row.get("pinned") else ""
        self.detail_meta.setText(
            "类型：%s（%s） · 重要度：%s/100 · 范围：%s（%s） · 创建：%s%s\n"
            "触发用户消息 id：%s · 条目 id：%s · user_key：%s"
            % (
                row.get("kind_label") or row.get("kind") or "—",
                row.get("kind") or "—",
                row.get("importance", "—"),
                row.get("scope_label") or "—",
                row.get("scope") or "—",
                row.get("created_text") or "—",
                pinned_text,
                "—" if source in (None, "", 0) else source,
                row.get("id", "—"),
                row.get("user_key") or "—",
            )
        )
        self._sync_detail_buttons()
        log.debug("[memory] 详情已显示：id=%s pinned=%s", self._selected_id, row.get("pinned"))

    # ------------------------------------------------------------------ #
    # v2 写结果 / 审计结果（Qt 线程；写成功后自动刷新列表+详情+注入预览）
    # ------------------------------------------------------------------ #
    def apply_write_result(self, data: Any) -> None:
        """写操作结果（``librarian.memory_write_dispatch`` 的产物 via inbox）。

        * 成功：关编辑框（若来自编辑/新增）→ 状态栏提示 → **重新拉快照+列表**（详情/注入预览同刷）；
        * 失败：状态栏红字 + 编辑框内就地提示（不关框，用户可改后重试）。
        * 编辑对话框里改过 pinned → 主写成功后自动补一次独立 ``pin`` 写。
        """
        result = dict(data or {}) if isinstance(data, dict) else {}
        op = str(self._pending_op or "")
        ok = bool(result.get("ok")) and str(result.get("status") or "ok") == "ok"
        if not ok:
            self._reset_write_state()
            error = str(result.get("error") or result.get("reason") or "写入失败")
            self._set_status("写入失败：%s" % error, error=True)
            self._show_error("写入失败：%s" % error, scope="write")
            dialog = self._edit_dialog
            if dialog is not None:
                try:
                    dialog.set_error(error)
                    dialog.set_sending(False)
                except Exception:                                # noqa: BLE001
                    pass
            log.warning("[ui.memory] 写失败：op=%s error=%s", op or "-", error)
            return

        # 主写成功：处理「编辑框里改了 pinned」的后续 pin（等它结果再收尾，保证刷新顺序）
        if op in ("add", "update"):
            queued = self._queued_pin or {}
            row = dict(result.get("row") or result.get("after") or {})
            memory_id = int(result.get("id") or row.get("id") or queued.get("memory_id") or 0)
            current_pinned = int(row.get("pinned") or 0)
            wanted_pinned = 1 if queued.get("wanted") else 0
            if queued and memory_id > 0 and current_pinned != wanted_pinned:
                owner = str(queued.get("owner") or row.get("character") or "")
                payload = {
                    "op": "pin",
                    "memory_id": memory_id,
                    "owner": owner,
                    "pinned": bool(queued.get("wanted")),
                    "trace": self._next_trace("pin"),
                }
                self._pending_op = "pin"
                self._set_busy(False)                            # 允许提交这次后续写
                log.info("[ui.memory] 主写成功 → 补一次置顶写：id=%s pinned=%s",
                         memory_id, payload["pinned"])
                self._emit_write(payload)
                return
        self._finalize_write(op, result)

    def _finalize_write(self, op: str, result: Dict[str, Any]) -> None:
        """写成功收尾：关编辑框（如需）→ 成功提示 → 请求刷新列表/详情/注入预览。"""
        close_dialog = self._close_edit_after_write or op in ("add", "update")
        selected_id = int(result.get("id") or 0)
        self._reset_write_state()
        if close_dialog:
            self._close_edit_dialog()
        message = _WRITE_OK_LABELS.get(op, "已保存")
        if op == "export":
            count = int(result.get("count") or 0)
            path = str(result.get("path") or "")
            message = "已导出 %d 条%s" % (count, (" → " + path) if path else "")
        elif op == "import":
            mode = str(result.get("mode") or "")
            if mode == "replace":
                message = "已导入（覆盖）%d 条；替换前已自动备份%s" % (
                    int(result.get("count") or 0),
                    ("：" + str(result.get("backup") or "")) if result.get("backup") else "")
            else:
                message = "已导入（合并）：新增 %d / 跳过 %d" % (
                    int(result.get("added") or 0), int(result.get("skipped") or 0))
        elif op == "pin":
            message = "已置顶" if result.get("pinned") else "已取消置顶"
        elif op == "delete":
            message = "已删除 %d 条记忆" % int(result.get("deleted") or 0)
            self._clear_detail()
        elif op == "backup":
            message = "已备份 %d 条 → %s" % (int(result.get("count") or 0),
                                            str(result.get("path") or ""))
        self._set_status("✓ " + message, error=False)
        log.info("[ui.memory] 写成功：op=%s %s", op, message)
        if op in ("add", "update") and selected_id > 0:
            self._preferred_selected_id = selected_id
        # 写后刷新：直接发 snapshot_requested（不先置「正在读取…」，把成功提示留给快照渲染带出）
        self._pending_status_note = "✓ " + message
        self.snapshot_requested.emit()                           # 列表/详情/注入预览全部重查

    def _reset_write_state(self) -> None:
        self._pending_op = ""
        self._queued_pin = None
        self._set_busy(False)

    @property
    def _close_edit_after_write(self) -> bool:
        return bool(self._queued_pin and self._queued_pin.get("close_dialog"))

    def _clear_detail(self) -> None:
        self._selected_id = 0
        self._detail_row = {}
        self.detail_content.setPlainText("（未选择条目）")
        self.detail_meta.setText("—")
        self.detail_empty_panel.setVisible(True)
        self.detail_body.setVisible(False)
        self._sync_detail_buttons()

    def _close_edit_dialog(self) -> None:
        dialog = self._edit_dialog
        self._edit_dialog = None
        if dialog is None:
            return
        try:
            dialog.close()
        except Exception:                                        # noqa: BLE001
            pass

    def apply_audit(self, data: Any) -> None:
        """审计 tail 结果 → 打开/更新只读审计查看器（非模态）。"""
        result = dict(data or {}) if isinstance(data, dict) else {}
        if str(result.get("status") or "") != "ok":
            error = str(result.get("reason") or result.get("error") or "审计读取失败")
            self._set_status("审计读取失败：%s" % error, error=True)
            self._show_error("审计读取失败：%s" % error, scope="audit")
            log.warning("[ui.memory] 审计读取失败：%s", error)
            return
        dialog = self._audit_dialog
        if dialog is None:
            dialog = MemoryAuditDialog(self)
            self._audit_dialog = dialog
        dialog.apply(result)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if self._error_scope == "audit":
            self._clear_error()
        self._set_status("已打开审计（最近 %d 条，只读）" % int(result.get("total") or 0))

    def apply_unavailable(self, reason: str) -> None:
        """宿主降级（brain 未初始化 / asyncio 未就绪）：显示不可用态，**不崩**。"""
        text = str(reason or "记忆库不可用")
        self._set_status("记忆库不可用：%s" % text, error=True)
        self._show_error("记忆库不可用：%s" % text, scope="snapshot")
        self.empty_title.setText("记忆库暂不可用")
        self.empty_hint.setText(
            "原因：%s\n\n宿主降级或 asyncio 线程未就绪时会出现这种状态（聊天/语音不受影响）；"
            "先看日志，再点「重新检查」。" % text
        )
        self._set_list_state("empty")
        log.warning("[memory] 记忆库不可用：%s", text)

    def set_loading(self) -> None:
        """刷新中：状态栏 + 列表区加载态（三态之一）。

        写成功后的第一次刷新**不覆盖**「✓ 已保存…」提示（由快照渲染时合并显示）；
        且保留已渲染列表，避免写后刷新闪成空白。
        """
        if self._pending_status_note:
            return
        self._set_status("正在读取记忆库…（v2 可编辑，写库经 asyncio 线程）")
        self._clear_error()
        self._set_list_state("loading")

    # ------------------------------------------------------------------ #
    # 渲染（纯显示）
    # ------------------------------------------------------------------ #
    def _empty_hint_text(self) -> str:
        return EMPTY_HINT_TEMPLATE.format(
            turns=int(self._extract_after_turns or _DEFAULT_EXTRACT_TURNS))

    def _set_status(self, text: str, *, error: bool = False) -> None:
        """状态栏文字 + ``tone`` 属性（颜色由全局 QSS 的 QLabel[tone=...] 决定）。"""
        self.status_label.setText(str(text))
        self.status_label.setProperty("tone", "error" if error else "muted")
        _repolish(self.status_label)

    def _show_error(self, text: str, *, scope: str = "") -> None:
        """错误条：错误不被吞（同时保留状态栏红字与各 apply_* 的降级文案）。"""
        self.error_banner_label.setText(str(text or "未知错误"))
        self.error_banner.setVisible(True)
        self._error_scope = str(scope or "")
        _repolish(self.error_banner_label)

    def _clear_error(self) -> None:
        self.error_banner.setVisible(False)
        self.error_banner_label.setText("")
        self._error_scope = ""

    def _render_stats(self, stats: Dict[str, Any]) -> None:
        by_scope = dict(stats.get("by_scope") or {})
        enabled = "开" if stats.get("memory_enabled", True) else "关"
        last_text = str(stats.get("last_created_text") or "—")
        status_text = (
            "长期记忆 %s 条 · 本角色 %s / 跨角色 %s · 手动 %s 条 · 置顶 %s · 最近新增 %s\n"
            "提炼节流 memory.extract_after_turns=%s（每会话第 %s/%s/…轮触发） · "
            "上限 memory.max_memories=%s · 记忆注入：%s"
            % (
                stats.get("total", 0),
                by_scope.get("character", 0),
                by_scope.get("global", 0),
                stats.get("manual_count", 0),
                stats.get("pinned_count", 0),
                last_text,
                stats.get("extract_after_turns", _DEFAULT_EXTRACT_TURNS),
                stats.get("extract_after_turns", _DEFAULT_EXTRACT_TURNS),
                int(stats.get("extract_after_turns", _DEFAULT_EXTRACT_TURNS)
                    or _DEFAULT_EXTRACT_TURNS) * 2,
                stats.get("trim_cap", 300),
                enabled,
            )
        )
        note = str(self._pending_status_note or "").strip()
        self._pending_status_note = ""
        self._set_status((note + "\n" + status_text) if note else status_text)
        log.info(
            "[memory] 快照：记忆 %s 条（本角色 %s / 跨角色 %s，手动 %s，置顶 %s）· 最近新增 %s；"
            "节流=%s 轮/次（v2 可编辑）",
            stats.get("total", 0), by_scope.get("character", 0), by_scope.get("global", 0),
            stats.get("manual_count", 0), stats.get("pinned_count", 0), last_text,
            stats.get("extract_after_turns", _DEFAULT_EXTRACT_TURNS),
        )

    def _render_relationship(self, rel: Dict[str, Any]) -> None:
        """关系只读卡：四项进度条（好感度/信任/熟悉度/心情强度）+ 最后更新 + 注入同源行。"""
        metrics = (
            (self.affection_bar, self.affection_value, "affection", "affection_label"),
            (self.trust_bar, self.trust_value, "trust", ""),
            (self.familiarity_bar, self.familiarity_value, "familiarity", ""),
            (self.mood_bar, self.mood_value, "mood_intensity", "mood_label"),
        )
        if str(rel.get("status") or "") != "ok":
            for bar, value, _key, _label_key in metrics:
                bar.setValue(0)
                value.setText("—")
            self.relationship_label.setText("关系状态：读取失败（详见日志；不影响对话）")
            return
        affection = int(rel.get("affection") or 0)
        trust = int(rel.get("trust") or 0)
        familiarity = int(rel.get("familiarity") or 0)
        intensity = int(rel.get("mood_intensity") or 0)
        self.affection_bar.setValue(max(0, min(100, affection)))
        self.trust_bar.setValue(max(0, min(100, trust)))
        self.familiarity_bar.setValue(max(0, min(100, familiarity)))
        self.mood_bar.setValue(max(0, min(100, intensity)))
        self.affection_value.setText("%d/100（%s）" % (affection, rel.get("affection_label") or "—"))
        self.trust_value.setText("%d/100" % trust)
        self.familiarity_value.setText("%d/100" % familiarity)
        self.mood_value.setText("%s（强度 %d/100）" % (rel.get("mood_label") or "—", intensity))
        # 注入块里那一行 **同源**（relationship.relationship_line）；状态栏说明下一轮生效
        self.relationship_label.setText(
            "最后更新：%s · 下面这行就是注入块里的关系行（同源）：\n%s"
            % (rel.get("updated_text") or "—", rel.get("line") or "—")
        )

    def _render_mood_events(self, events: List[Dict[str, Any]]) -> None:
        self.mood_list.clear()
        if not events:
            self.mood_list.addItem("（暂无心情流水）")
            return
        for event in events:
            reason = str(event.get("reason") or "").strip()
            text = "%s · %s · %s · 心情 %s(%s)" % (
                event.get("created_text") or "—",
                event.get("event_type_label") or event.get("event_type") or "—",
                event.get("delta_text") or "无变化",
                event.get("mood_label") or "—",
                event.get("mood_intensity", "—"),
            )
            if reason:
                text += " · " + reason[:40]
            self.mood_list.addItem(text)

    def _render_preview(self, preview: Dict[str, Any]) -> None:
        status = str(preview.get("status") or "")
        if status != "ok":
            self.preview_text.setPlainText(
                "（注入预览不可用：%s）" % (preview.get("reason") or preview.get("error") or "未知错误"))
            self.preview_meta.setText("—")
            return
        block_text = str(preview.get("block_text") or "")
        if block_text:
            self.preview_text.setPlainText(block_text)
        else:
            self.preview_text.setPlainText(
                "（本回合不注入记忆块：memory.enabled 关闭，或关系/记忆/最近说过都为空）")
        refs = list(preview.get("refs") or [])
        self.preview_meta.setText(
            "同源 relationship.build_memory_block() · 正文 %s 字 · 引用记忆 %s 条 · "
            "注入位置：最后一条 user 消息末尾 · 每轮实时读库，改动下一轮生效"
            % (preview.get("est_chars", 0), len(refs))
        )

    def _populate(self, rows: List[Dict[str, Any]]) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        target = 0
        preferred = int(self._preferred_selected_id or self._selected_id or 0)
        for index, row in enumerate(rows):
            item = QListWidgetItem(self._row_text(row))
            item.setData(Qt.ItemDataRole.UserRole, int(row.get("id") or 0))
            item.setToolTip(str(row.get("content") or ""))
            item.setSizeHint(QSize(0, 58))           # 卡片感行高（全局 QSS 给圆角/margin）
            self.list.addItem(item)
            if int(row.get("id") or 0) == preferred:
                target = index
        self.list.blockSignals(False)
        self._preferred_selected_id = 0
        if rows:
            self.list.setCurrentRow(target)          # 触发一次 detail_requested

    @staticmethod
    def _row_text(row: Dict[str, Any]) -> str:
        """两行卡片文本：首行内容摘要，次行类型/重要度/时间（信息密度不变）。"""
        prefix = "📌 " if row.get("pinned") else ""
        return "%s%s\n%s · 重要度 %s · %s" % (
            prefix,
            row.get("summary") or row.get("content") or "（空）",
            row.get("kind_label") or row.get("kind") or "—",
            row.get("importance", "—"),
            row.get("created_text") or "—",
        )

    def _update_count(self) -> None:
        counts = ""
        if self._scope_counts:
            counts = "本角色 %s / 跨角色 %s" % (
                self._scope_counts.get("character", 0), self._scope_counts.get("global", 0))
        self.count_label.setText(
            "共 %d 条%s，已显示 %d" % (self._total, "（" + counts + "）" if counts else "",
                                     len(self._rows)))

    def _update_pager(self) -> None:
        total = max(0, int(self._total))
        pages = max(1, (total + self._limit - 1) // self._limit) if total else 1
        page = min(pages, self._offset // self._limit + 1)
        self.page_label.setText("第 %d/%d 页" % (page, pages))
        self.prev_button.setEnabled(self._offset > 0)
        self.next_button.setEnabled(self._offset + self._limit < total)

    def _filters_active(self) -> bool:
        return bool(str(self.search.text()).strip()
                    or str(self.kind_combo.currentData() or "")
                    or str(self.scope_combo.currentData() or "all") != "all")

    def _refresh_empty_state(self) -> None:
        """在「列表 / 空记忆 / 加载中 / 无匹配 / 错误」之间切换（三态的唯一出口）。"""
        if self._db_total == 0:
            self._set_list_state("empty")
            return
        if not self._query_loaded:
            self._set_list_state("loading")
            return
        if self._total == 0:
            self._set_list_state("no_match")
            return
        self._set_list_state("list")

    def _set_list_state(self, state: str) -> None:
        """列表区五态互斥显示；错误条/状态栏与这里解耦。"""
        state = str(state or "loading")
        self.list.setVisible(state == "list")
        self.empty_panel.setVisible(state == "empty")
        self.loading_panel.setVisible(state == "loading")
        self.error_panel.setVisible(state == "error")
        self.no_match_label.setVisible(state == "no_match")

    def _show_empty_panel(self, visible: bool) -> None:
        """兼容旧调用：True=空记忆态，False=回到列表态。"""
        self._set_list_state("empty" if visible else "list")

    # ------------------------------------------------------------------ #
    # 生命周期：关窗 = 隐藏（不销毁、不退出进程；下次显示并刷新）
    # ------------------------------------------------------------------ #
    def close_aux_windows(self) -> None:
        """关掉子窗口（编辑/审计）——宿主退出时调用，避免残留窗口。"""
        for dialog in (self._edit_dialog, self._audit_dialog):
            if dialog is not None:
                try:
                    dialog.close()
                except Exception:                                # noqa: BLE001
                    pass
        self._edit_dialog = None
        self._audit_dialog = None

    def closeEvent(self, event: Any) -> None:                    # noqa: N802 —— Qt 命名
        log.info("[memory] 关闭记忆库窗 → 仅隐藏（v2：写库只经 asyncio 线程，关窗不丢数据）")
        event.ignore()
        self.close_aux_windows()
        self.hide()
        self.closed_to_host.emit()

    def keyPressEvent(self, event: Any) -> None:                 # noqa: N802 —— Qt 命名
        if event.key() == Qt.Key.Key_Escape:
            self.close()                                         # Esc = 隐藏到宿主
            return
        super().keyPressEvent(event)


# --------------------------------------------------------------------------- #
# 编辑对话框（新增/编辑共用；**open() 非阻塞模态**，不做 exec）
# --------------------------------------------------------------------------- #
#: 内容长度限制的展示用副本（服务端权威值 = host/memory/db.py::MEMORY_CONTENT_MIN/MAX；
#: 这里只用于对话框字数提示，最终校验在 librarian.validate_memory_fields）。
_CONTENT_MIN = 2
_CONTENT_MAX = 300


class MemoryEditDialog(QDialog):
    """记忆编辑对话框（v2）：kind/scope/content/importance/pinned + 就地校验错误提示。

    * 新增（mode="add"）：scope 可选（本角色/跨角色），默认 kind=manual、重要度 60；
    * 编辑（mode="edit"）：scope **不可改**（design §2.2：防注入面意外扩大）；
    * pinned 变更：主窗口在主写成功后补一次独立 ``pin`` 写（DB 更新白名单不含 pinned）；
    * 只发 ``saved(dict)``；真正写库由 MemoryWindow → UiBridge → asyncio 线程完成。
    """

    saved = Signal(dict)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mode: str = "add",
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(parent)
        self.mode = "edit" if str(mode) == "edit" else "add"
        self._data = dict(data or {})
        self.setObjectName("MemoryEditDialog")
        self.setWindowTitle("编辑记忆" if self.mode == "edit" else "新增记忆")
        self.setModal(True)                     # open() = 模态但不阻塞事件循环
        self.resize(520, 430)
        self._build_ui()
        _apply_light_palette(self)
        self._load()
        log.info("[ui.memory] 编辑对话框已构造：mode=%s id=%s（只发 saved，写库在 asyncio 线程）",
                 self.mode, self._data.get("id") or "-")

    def apply_theme(self, theme: str | None = None) -> None:
        _apply_light_palette(self, theme=theme if theme is not None else current_theme())
        self.update()

    # -- 构建 ----------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(
            SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        root.setSpacing(SPACING["sm"])
        title = QLabel("编辑记忆" if self.mode == "edit" else "新增记忆")
        title.setObjectName("MemoryEditTitle")
        title.setProperty("role", "h2")
        root.addWidget(title)
        hint = QLabel("保存会记入审计 jsonl（含修改前正文快照，可事后追溯）；"
                      "保存后**下一轮对话**才会用新记忆（本轮 prompt 已装配）。")
        hint.setObjectName("MemoryEditHint")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        form = QFormLayout()
        form.setVerticalSpacing(SPACING["sm"])
        form.setHorizontalSpacing(SPACING["md"])
        self.kind_combo = QComboBox()
        for kind in KIND_ORDER:
            self.kind_combo.addItem(str(MEMORY_KIND_LABELS.get(kind, kind)), kind)
        form.addRow("类型", self.kind_combo)
        self.scope_combo = QComboBox()
        for value, label in SCOPE_CHOICES:
            if value == "all":
                continue
            self.scope_combo.addItem(label, value)
        form.addRow("范围", self.scope_combo)

        content_holder = QWidget()
        content_col = QVBoxLayout(content_holder)
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(2)
        self.content_edit = QPlainTextEdit()
        self.content_edit.setPlaceholderText("她应该长期记住的内容（2–300 字，纯文本）")
        self.content_edit.setFixedHeight(110)
        self.content_edit.textChanged.connect(self._update_counter)
        self.counter_label = QLabel("0/%d 字（%d–%d）" % (_CONTENT_MAX, _CONTENT_MIN, _CONTENT_MAX))
        self.counter_label.setObjectName("MemoryEditCounter")
        self.counter_label.setProperty("role", "caption")
        self.counter_label.setProperty("tone", "muted")
        content_col.addWidget(self.content_edit)
        content_col.addWidget(self.counter_label)
        form.addRow("内容", content_holder)
        self.importance_spin = QSpinBox()
        self.importance_spin.setRange(1, 100)
        self.importance_spin.setValue(60)
        form.addRow("重要度", self.importance_spin)
        self.pinned_check = QCheckBox("置顶（不会被 memory.max_memories=300 上限淘汰）")
        form.addRow("", self.pinned_check)
        root.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setObjectName("MemoryEditError")
        self.error_label.setProperty("tone", "error")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)
        root.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING["sm"])
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("MemoryEditCancel")
        self.cancel_button.setProperty("variant", "ghost")
        self.save_button = QPushButton("保存")
        self.save_button.setObjectName("MemoryPrimary")
        self.save_button.setProperty("variant", "primary")
        self.save_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.submit)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)
        root.addLayout(buttons)

    # -- 数据 ----------------------------------------------------------
    def _load(self) -> None:
        data = self._data
        if data:
            kind_index = self.kind_combo.findData(str(data.get("kind") or "manual"))
            if kind_index >= 0:
                self.kind_combo.setCurrentIndex(kind_index)
            scope_index = self.scope_combo.findData(str(data.get("scope") or "character"))
            if scope_index >= 0:
                self.scope_combo.setCurrentIndex(scope_index)
            self.content_edit.setPlainText(str(data.get("content") or ""))
            self.importance_spin.setValue(int(data.get("importance") or 60))
            self.pinned_check.setChecked(bool(data.get("pinned")))
        if self.mode == "edit":
            self.scope_combo.setEnabled(False)   # 编辑不允许改 scope（design §2.2）
            self.scope_combo.setToolTip("编辑已有记忆时范围不可改（防止注入面意外扩大）")
        self._update_counter()

    def values(self) -> Dict[str, Any]:
        """表单值（提交给 MemoryWindow；服务端还会二次校验）。"""
        return {
            "kind": str(self.kind_combo.currentData() or "manual"),
            "scope": str(self.scope_combo.currentData() or "character"),
            "content": str(self.content_edit.toPlainText()),
            "importance": int(self.importance_spin.value()),
            "pinned": bool(self.pinned_check.isChecked()),
            "memory_id": int(self._data.get("id") or 0),
            "owner": str(self._data.get("character") or ""),
            "expected_content": str(self._data.get("content") or ""),
        }

    def validate(self) -> List[str]:
        """本地校验（与 librarian 同源规则；服务端仍会再校验一次）。"""
        try:
            from host.memory.librarian import validate_memory_fields
        except Exception:                                        # noqa: BLE001
            return []                                            # 导入失败交给服务端校验
        checked = validate_memory_fields(
            kind=self.kind_combo.currentData(),
            content=self.content_edit.toPlainText(),
            importance=self.importance_spin.value(),
            scope=self.scope_combo.currentData(),
        )
        return list(checked.get("errors") or [])

    # -- 动作 ----------------------------------------------------------
    def submit(self) -> bool:
        errors = self.validate()
        if errors:
            self.set_error(errors[0])
            log.info("[ui.memory] 编辑对话框本地校验未通过：%s", errors[0])
            return False
        self.set_error("")
        self.set_sending(True)
        self.saved.emit(self.values())
        return True

    def set_error(self, text: str) -> None:
        body = str(text or "").strip()
        self.error_label.setText(("⚠ " + body) if body else "")
        self.error_label.setVisible(bool(body))

    def set_sending(self, busy: bool) -> None:
        self.save_button.setEnabled(not busy)
        self.save_button.setText("保存中…" if busy else "保存")
        self.cancel_button.setEnabled(not busy)

    def _update_counter(self) -> None:
        length = len(str(self.content_edit.toPlainText()).strip())
        invalid = bool(length) and (length < _CONTENT_MIN or length > _CONTENT_MAX)
        self.counter_label.setText("%d/%d 字（%d–%d）" % (length, _CONTENT_MAX, _CONTENT_MIN, _CONTENT_MAX))
        # 局部差异只打属性，颜色由全局 QSS 的 QLabel[tone="error"/"muted"] 决定
        self.counter_label.setProperty("tone", "error" if invalid else "muted")
        _repolish(self.counter_label)


# --------------------------------------------------------------------------- #
# 审计查看器（只读；非模态）
# --------------------------------------------------------------------------- #
class MemoryAuditDialog(QDialog):
    """审计 tail 查看器（只读）：把 ``_data/memory-audit.jsonl`` 最近 N 条渲染成纯文本。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MemoryAuditDialog")
        self.setWindowTitle("记忆审计（只读）")
        self.setModal(False)
        self.resize(780, 540)
        root = QVBoxLayout(self)
        root.setContentsMargins(
            SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        root.setSpacing(SPACING["sm"])
        title = QLabel("记忆审计（最近写操作，只读）")
        title.setObjectName("MemoryAuditTitle")
        title.setProperty("role", "h2")
        root.addWidget(title)
        self.path_label = QLabel("—")
        self.path_label.setObjectName("MemoryAuditPath")
        self.path_label.setProperty("role", "hint")
        self.path_label.setWordWrap(True)
        root.addWidget(self.path_label)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setObjectName("MemoryAuditContent")
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlaceholderText("（暂无审计记录）")
        root.addWidget(self.text_edit, 1)
        footer = QHBoxLayout()
        hint = QLabel("每行：UTC 时间 · 操作 · 来源 · trace · 内容 before → after（正文已截断）")
        hint.setObjectName("MemoryAuditHint")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        self.close_button = QPushButton("关闭")
        self.close_button.setObjectName("MemoryAuditClose")
        self.close_button.setProperty("variant", "ghost")
        self.close_button.clicked.connect(self.close)
        footer.addWidget(self.close_button)
        root.addLayout(footer)
        _apply_light_palette(self)

    def apply_theme(self, theme: str | None = None) -> None:
        _apply_light_palette(self, theme=theme if theme is not None else current_theme())
        self.update()

    def apply(self, data: Dict[str, Any]) -> None:
        entries = list((data or {}).get("entries") or [])
        lines: List[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            bits = [
                str(entry.get("t_utc") or entry.get("time_text") or "—"),
                str(entry.get("op_label") or entry.get("op") or "—"),
                str(entry.get("source_label") or entry.get("source") or "—"),
            ]
            trace = str(entry.get("trace") or "")
            if trace:
                bits.append("trace=" + trace)
            extra = entry.get("extra") or {}
            for key in ("pinned", "count", "added", "skipped", "superseded_id", "scope"):
                if key in extra and extra.get(key) is not None:
                    bits.append("%s=%s" % (key, extra.get(key)))
            line = " · ".join(bits)
            before_text = str(entry.get("before_text") or "")
            after_text = str(entry.get("after_text") or "")
            if before_text or after_text:
                line += "\n    %s → %s" % (before_text or "（新建）", after_text or "（删除）")
            note = str(entry.get("note") or "")
            if note:
                line += "\n    备注：" + note
            lines.append(line)
        self.text_edit.setPlainText("\n".join(lines) if lines else "（暂无审计记录）")
        path = str((data or {}).get("path") or "")
        backup_dir = str((data or {}).get("backup_dir") or "")
        self.path_label.setText("审计文件：%s（只读，只追加） · 备份目录：%s"
                                % (path or "—", backup_dir or "—"))
        self.setWindowTitle("记忆审计（最近 %d 条，只读）" % len(entries))


def _ensure_on_screen(window: QWidget) -> None:
    """把窗口拉回屏幕内（防「有窗口但看不见」：父窗/多屏/焦点锁导致窗口跑到可见区外）。

    判定：窗口 frameGeometry 与任一屏幕 availableGeometry 相交即可；否则居中到主屏。
    """
    try:
        from PySide6.QtGui import QGuiApplication

        screens = list(QGuiApplication.screens())
        frame = window.frameGeometry()
        if any(s.availableGeometry().intersects(frame) for s in screens):
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        window.move(geo.center() - window.rect().center())
        log.warning("[memory] 记忆库窗原本在屏幕外，已居中到主屏：frame=%s screen=%s",
                    frame, geo)
    except Exception:                                              # noqa: BLE001
        log.debug("[memory] 屏幕内校正失败（忽略）", exc_info=True)


def open_memory_window(
    display_name: str = "仓田真白",
    *,
    user_name: str = "用户",
    parent: QWidget | None = None,
    activate: bool = True,
) -> MemoryWindow:
    """**非模态**创建并显示记忆库窗（``show()``，不要 ``exec()``，不阻塞事件循环）。

    ``activate=True``（默认，**所有用户动作路径**：托盘/右键菜单/聊天入口）：
    必须把窗口带到最前并请求焦点 —— Windows 前台锁会让「只 show 不抢前台」的窗口
    停在其它窗口后面，用户会认为「没打开」（2026-11-20 真机 D-061 反馈）。
    因此这里**不设** ``WA_ShowWithoutActivating``，``show/showNormal/raise_/activateWindow``
    全套；app 层还会补 ``AttachThreadInput + SetForegroundWindow`` 兜底。

    ``activate=False``：仅未来「静默打开」场景（不打扰用户）；只 ``show/raise_``。
    """
    window = MemoryWindow(display_name=display_name, user_name=user_name, parent=parent)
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
    _ensure_on_screen(window)
    log.info("[memory] 非模态打开记忆库窗（v2 可编辑）：display=%s activate=%s "
             "visible=%s active=%s frame=%s（写库经 asyncio 线程）",
             display_name, activate, window.isVisible(), window.isActiveWindow(),
             window.frameGeometry())
    return window
