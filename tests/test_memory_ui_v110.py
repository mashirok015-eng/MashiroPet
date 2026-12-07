# -*- coding: utf-8 -*-
"""记忆库 UI v1.1.0 控制台验收（P0/P1，功能不变）。

覆盖 ``docs/design-ui-console.md`` §2.1/§2.3 与 ui-memory 交付：

1. **尺寸 / 双栏**：1100×720、min 900×600；左列表卡 + 右详情/关系/预览卡；
2. **视觉 token 化**：``host/ui/memory.py`` 0 个裸 ``#rrggbb``、0 处页面级
   ``setStyleSheet``；全局 QSS 的 ``QFrame[role="card"]`` / ``QLabel[tone]`` /
   ``QPushButton[variant]`` 钩子可用；``tokens.LIGHT`` 是唯一色源；
3. **三态**：空记忆（原文案）、加载中、错误（状态栏 + 错误条 + 列表错误态，
   不吞错误）；详情区「无选中」空态；
4. **关系四项**：好感/信任/熟悉度/心情 4 条细进度条（0–100）+ 数字；
5. **保留 API**：``MemoryWindow`` 六个信号、``snapshot/query/detail/write/audit``
   注入方法、编辑/审计/资料对话框、危险操作二次确认都不变。

全部 offscreen（``QT_QPA_PLATFORM=offscreen``）；不碰真实 ``data/mashiro.db`` /
``config.json``（本测试只注入 plain dict，不建 DB）。

跑法::

    set PYTHONIOENCODING=utf-8
    .venv\\Scripts\\python.exe tests/test_memory_ui_v110.py
"""

from __future__ import annotations

import inspect
import os
import re
import sys
from pathlib import Path

# Qt 必须在 import PySide6 之前设 offscreen（与本仓其它 UI 测试同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import (                                       # noqa: E402
    QApplication,
    QFrame,
    QLabel,
    QProgressBar,
    QScrollArea,
)

from host.ui import memory as memory_mod                             # noqa: E402
from host.ui.memory import (                                          # noqa: E402
    EMPTY_TITLE,
    MemoryAuditDialog,
    MemoryEditDialog,
    MemoryWindow,
    UserProfileDialog,
)
from host.ui.tokens import LIGHT, build_qss                           # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 本测试只读源码，不改文件
_MEMORY_SRC = (APP_ROOT / "host" / "ui" / "memory.py").read_text(encoding="utf-8")

#: 三个新增/改造卡片的 objectName（布局钩子；颜色/圆角仍由全局 QSS 给）
_CARD_OBJECTS = ("MemoryLeftCard", "MemoryDetailCard", "MemoryRelationshipCard",
                 "MemoryPreviewCard", "MemoryToolbarCard")


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window() -> MemoryWindow:
    app = _app()
    win = MemoryWindow("仓田真白")
    win.show()
    app.processEvents()
    return win


def _snapshot_empty() -> dict:
    """最小 ok 快照（不建 DB；与 librarian.memory_snapshot 的 shape 对齐）。"""
    return {
        "status": "ok",
        "stats": {
            "total": 0,
            "by_scope": {"character": 0, "global": 0},
            "manual_count": 0,
            "pinned_count": 0,
            "last_created_text": "—",
            "extract_after_turns": 5,
            "trim_cap": 300,
            "memory_enabled": True,
        },
        "relationship": {
            "status": "ok", "affection": 50, "trust": 50, "familiarity": 0,
            "mood_intensity": 0, "mood_label": "平静", "affection_label": "普通",
            "updated_text": "—", "line": "关系：好感度 50/100（普通）",
        },
        "mood_events": [],
        "preview": {
            "status": "ok", "block_text": "", "refs": [], "est_chars": 0,
            "has_state": False, "has_memories": False, "has_recent": False,
        },
    }


def _query_rows(count: int = 2) -> dict:
    rows = [
        {
            "id": 100 + index,
            "content": f"测试记忆 {index}",
            "summary": f"测试记忆 {index}",
            "kind": "note",
            "kind_label": "记录",
            "importance": 80 - index,
            "created_text": "—",
            "pinned": 0,
        }
        for index in range(count)
    ]
    return {"status": "ok", "rows": rows, "total": count, "offset": 0, "limit": 50}


def _close(win: MemoryWindow) -> None:
    try:
        win.close_aux_windows()
        win.hide()
        win.deleteLater()
    except Exception:                                                  # noqa: BLE001
        pass
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# --------------------------------------------------------------------------- #
# 1. 尺寸 / 双栏控制台
# --------------------------------------------------------------------------- #
def test_console_geometry_and_columns() -> None:
    app = _app()
    win = MemoryWindow("仓田真白")
    try:
        check("window_size_1100x720",
              win.width() == 1100 and win.height() == 720,
              f"{win.width()}x{win.height()}")
        check("window_min_size_900x600",
              win.minimumWidth() == 900 and win.minimumHeight() == 600,
              f"min={win.minimumWidth()}x{win.minimumHeight()}")
        check("window_console_cards_exist",
              all(win.findChild(QFrame, name) is not None for name in _CARD_OBJECTS),
              f"cards={[name for name in _CARD_OBJECTS if win.findChild(QFrame, name) is None]} 缺失")
        check("window_card_qss_role",
              all(win.findChild(QFrame, name).property("role") == "card"
                  for name in _CARD_OBJECTS),
              "所有卡片用 QFrame[role=card] 全局 QSS 钩子，不写局部样式")
        check("window_has_right_scroll",
              isinstance(win.findChild(QScrollArea, "MemoryRightScroll"), QScrollArea),
              "右栏可滚动（详情/关系/注入预览）")

        win.show()
        app.processEvents()
        left = win.left_card.geometry()
        right = win.right_scroll.geometry()
        check("window_two_columns_side_by_side",
              left.right() < right.left() and right.width() > left.width(),
              f"left={left.width()}x{left.height()} right={right.width()}x{right.height()}")
        check("left_column_has_title_count_search_filter_list",
              win.findChild(QLabel, "MemoryTitle") is not None
              and win.count_label is not None and win.search.isVisible()
              and win.scope_combo.isVisible() and win.kind_combo.isVisible()
              and win.list is not None,
              "左栏 = 标题/计数/搜索/范围+类型筛选/列表")
        check("right_column_has_detail_and_relationship",
              win.findChild(QFrame, "MemoryDetailCard") is not None
              and win.findChild(QFrame, "MemoryRelationshipCard") is not None,
              "右栏 = 详情卡 + 关系卡（+ 注入预览卡）")
    finally:
        _close(win)


def test_toolbar_grouped_and_actions() -> None:
    win = _window()
    try:
        texts = [win.add_button.text(), win.export_button.text(),
                 win.import_button.text(), win.audit_button.text()]
        check("toolbar_actions_preserved",
              texts == ["新增记忆…", "导出…", "导入…", "查看审计"],
              f"texts={texts}")
        check("toolbar_grouped_in_card",
              win.findChild(QFrame, "MemoryToolbarCard") is not None
              and '_group_label("记忆")' in _MEMORY_SRC
              and '_group_label("数据")' in _MEMORY_SRC
              and '_group_label("审计")' in _MEMORY_SRC,
              "工具栏卡片内按 记忆/数据/审计 分组")
        check("toolbar_variants_via_qss",
              win.add_button.property("variant") == "primary"
              and win.export_button.property("variant") == "ghost",
              "主/次按钮用 QPushButton[variant] 区分")
        check("danger_confirm_preserved",
              "self._confirm(" in inspect.getsource(MemoryWindow._on_delete_clicked)
              and "self._confirm(" in inspect.getsource(MemoryWindow._on_import_clicked),
              "删除 / 导入覆盖仍走二次确认（危险操作不绕过）")
    finally:
        _close(win)


# --------------------------------------------------------------------------- #
# 2. 三态 + 详情空态
# --------------------------------------------------------------------------- #
def test_loading_state() -> None:
    win = _window()
    try:
        win.request_refresh()                   # 没有 UiBridge 接收 → 停在加载态
        _app().processEvents()
        check("loading_state_visible",
              win.loading_panel.isVisible() and not win.list.isVisible()
              and not win.empty_panel.isVisible(),
              f"loading={win.loading_panel.isVisible()} list={win.list.isVisible()}")
        check("loading_state_status",
              "正在读取记忆库" in win.status_label.text(),
              f"status={win.status_label.text()[:40]}")
        win.apply_query(_query_rows(2))
        check("loading_state_clears_on_data",
              not win.loading_panel.isVisible() and win.list.isVisible(),
              f"loading={win.loading_panel.isVisible()} list={win.list.isVisible()}")
    finally:
        _close(win)


def test_empty_state_keeps_copy() -> None:
    win = _window()
    try:
        win.apply_snapshot(_snapshot_empty())
        win.apply_query({"status": "ok", "rows": [], "total": 0,
                         "offset": 0, "limit": 50})
        _app().processEvents()
        hint = win.empty_hint.text()
        check("empty_state_visible",
              win.empty_panel.isVisible() and not win.list.isVisible()
              and not win.loading_panel.isVisible(),
              f"empty={win.empty_panel.isVisible()} list={win.list.isVisible()}")
        check("empty_state_title_exact", win.empty_title.text() == EMPTY_TITLE,
              f"title={win.empty_title.text()}")
        check("empty_state_explains_throttle",
              "节流" in hint and "关系状态" in hint and "注入预览" in hint,
              f"hint={hint[:48]!r}…")
        win.recheck_button.click()
        check("empty_state_recheck_requests_refresh",
              win.loading_panel.isVisible() or win._search_timer.isActive(),
              "重新检查 → request_refresh（回到加载态）")
    finally:
        _close(win)


def test_error_state_not_swallowed() -> None:
    win = _window()
    try:
        win.apply_query({"status": "error", "error": "模拟列表故障"})
        _app().processEvents()
        check("error_state_status_bar",
              "记忆列表读取失败" in win.status_label.text()
              and "模拟列表故障" in win.status_label.text(),
              f"status={win.status_label.text()[:60]}")
        check("error_banner_visible",
              win.error_banner.isVisible()
              and "模拟列表故障" in win.error_banner_label.text(),
              f"banner={win.error_banner_label.text()[:40]}")
        check("error_state_list_panel",
              win.error_panel.isVisible() and not win.loading_panel.isVisible()
              and "模拟列表故障" in win.list_error_label.text(),
              "列表区错误态（不静默停在加载中）")
        win.apply_snapshot(_snapshot_empty())
        win.apply_query({"status": "ok", "rows": [], "total": 0,
                         "offset": 0, "limit": 50})
        check("error_banner_clears_on_success",
              not win.error_banner.isVisible(),
              "成功快照/列表后错误条自动收起（错误已呈现过）")
        win.apply_unavailable("brain 未初始化（v110 测试）")
        check("unavailable_state_keeps_empty_panel",
              win.empty_panel.isVisible()
              and win.empty_title.text() == "记忆库暂不可用"
              and "记忆库不可用" in win.status_label.text(),
              f"title={win.empty_title.text()}")
    finally:
        _close(win)


def test_detail_empty_state() -> None:
    win = _window()
    try:
        check("detail_empty_when_no_selection",
              win.detail_empty_panel.isVisible() and not win.detail_body.isVisible(),
              "未选中 → 详情卡显示空态，而不是空表单")
        win.apply_detail({"status": "ok", "row": {
            "id": 7, "content": "测试详情内容", "kind": "note", "kind_label": "记录",
            "importance": 66, "scope": "character", "scope_label": "本角色",
            "created_text": "—", "user_key": "__default__", "pinned": 0,
        }})
        _app().processEvents()
        check("detail_body_shown_after_selection",
              win.detail_body.isVisible() and not win.detail_empty_panel.isVisible()
              and win.detail_content.toPlainText() == "测试详情内容",
              f"content={win.detail_content.toPlainText()!r}")
        win._clear_detail()
        check("detail_empty_restored_after_clear",
              win.detail_empty_panel.isVisible() and not win.detail_body.isVisible(),
              "清空选择后回到详情空态")
    finally:
        _close(win)


# --------------------------------------------------------------------------- #
# 3. 关系四项（细进度条 + 数字）
# --------------------------------------------------------------------------- #
def test_relationship_four_metrics() -> None:
    win = _window()
    try:
        bars = win.findChildren(QProgressBar)
        check("relationship_four_progress_bars",
              len(bars) == 4 and all(bar.maximum() == 100 for bar in bars),
              f"count={len(bars)}")
        check("relationship_bars_are_thin",
              all(bar.height() <= 8 for bar in bars),
              f"heights={[bar.height() for bar in bars]}")
        win._render_relationship({
            "status": "ok", "affection": 66, "trust": 44, "familiarity": 22,
            "mood_intensity": 77, "mood_label": "开心", "affection_label": "亲近",
            "updated_text": "今天", "line": "关系：好感度 66/100（亲近）",
        })
        check("relationship_values_and_numbers",
              win.affection_bar.value() == 66 and win.trust_bar.value() == 44
              and win.familiarity_bar.value() == 22 and win.mood_bar.value() == 77
              and "66/100" in win.affection_value.text()
              and "开心" in win.mood_value.text(),
              f"aff={win.affection_value.text()} mood={win.mood_value.text()}")
        check("relationship_area_in_card",
              win.findChild(QFrame, "MemoryRelationshipCard") is not None,
              "关系区在 MemoryRelationshipCard 卡片内")
    finally:
        _close(win)


# --------------------------------------------------------------------------- #
# 4. token 化（只检查 host/ui/memory.py 本文件）
# --------------------------------------------------------------------------- #
def test_visual_tokens_no_bare_hex() -> None:
    hexes = re.findall(r"#[0-9a-fA-F]{6}\b", _MEMORY_SRC)
    check("memory_ui_no_bare_hex", not hexes, f"hex={hexes[:5]}")
    check("memory_ui_no_page_stylesheet",
          "setStyleSheet(" not in _MEMORY_SRC,
          "页内 setStyleSheet 已删除（外观只来自 app 级 build_qss）")
    check("memory_ui_does_not_use_groupbox",
          "QGroupBox" not in _MEMORY_SRC,
          "表单堆叠的 QGroupBox 已换成 QFrame[role=card]")
    check("memory_ui_imports_token_source",
          "from host.ui.tokens import" in _MEMORY_SRC
          and "LIGHT" in _MEMORY_SRC and "SPACING" in _MEMORY_SRC,
          "颜色/尺度只从 tokens 取")
    properties = ('setProperty("role"', 'setProperty("tone"', 'setProperty("variant"')
    check("memory_ui_uses_qss_properties",
          all(item in _MEMORY_SRC for item in properties),
          "role / tone / variant 属性钩子齐全")
    qss = build_qss("light")
    check("global_qss_selectors_available",
          'QFrame[role="card"]' in qss
          and 'QLabel[tone="error"]' in qss
          and 'QPushButton[variant="primary"]' in qss,
          "全局 QSS 提供卡片/语气/按钮变体选择器")
    check("light_tokens_are_warm_paper",
          LIGHT["background"].upper() == "#FEFAF7"
          and LIGHT["card"].upper() == "#FFFDFC",
          f"background={LIGHT['background']} card={LIGHT['card']}")


# --------------------------------------------------------------------------- #
# 5. 保留 API（信号 / apply_* / 三个对话框）
# --------------------------------------------------------------------------- #
def test_preserved_api() -> None:
    for name in ("snapshot_requested", "query_requested", "detail_requested",
                 "write_requested", "audit_requested", "closed_to_host"):
        check(f"signal_preserved_{name}", hasattr(MemoryWindow, name),
              "保留现有信号（UiBridge 接线不变）")
    for name in ("query_params", "request_refresh", "apply_snapshot", "apply_query",
                 "apply_detail", "apply_write_result", "apply_audit", "apply_unavailable"):
        check(f"method_preserved_{name}", callable(getattr(MemoryWindow, name, None)),
              "保留现有注入/查询 API")
    check("dialogs_preserved",
          all(cls is not None for cls in (MemoryEditDialog, MemoryAuditDialog,
                                          UserProfileDialog)),
          "编辑/审计/资料对话框保留")
    check("row_text_two_line_card",
          "\n" in inspect.getsource(MemoryWindow._row_text)
          and "重要度" in inspect.getsource(MemoryWindow._row_text),
          "列表行两行卡片文本（类型/重要度/时间不丢）")
    check("memory_ui_source_no_await",
          not any(line.lstrip().startswith("await ")
                  for line in _MEMORY_SRC.splitlines()),
          "Qt 主线程模块仍无 await（线程模型不变）")
    check("memory_ui_still_offscreen_safe",
          memory_mod.EMPTY_TITLE == "还没有记忆",
          "空态文案常量未变")


def main() -> int:
    print("记忆库 UI v1.1.0 控制台验收（双栏 / token / 三态 / 关系细进度条 / API 保留）")
    print("=" * 86)
    print(f"源码：{APP_ROOT / 'host' / 'ui' / 'memory.py'}（只读检查，不改真实库/config）")
    for fn in (
        test_console_geometry_and_columns,
        test_toolbar_grouped_and_actions,
        test_loading_state,
        test_empty_state_keeps_copy,
        test_error_state_not_swallowed,
        test_detail_empty_state,
        test_relationship_four_metrics,
        test_visual_tokens_no_bare_hex,
        test_preserved_api,
    ):
        fn()
    passed = sum(1 for ok, _name, _detail in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 86)
    if passed == total:
        print(f"memory UI v110 tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"memory UI v110 tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
