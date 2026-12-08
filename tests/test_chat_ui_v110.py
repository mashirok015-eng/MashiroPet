# -*- coding: utf-8 -*-
"""v1.1.0 聊天窗 P0 验收（standalone，offscreen）。

覆盖 design-ui-console §2.3 / §5 的聊天窗硬约束：

1. 结构：980×700（min 760×560）、左栏 248px、头像「真」、版本号、状态占位；
2. 空态：历史为空显示「晚上好，我在。」+ 3 个快捷问题；用户消息后收起；
3. 状态机：``submit_text`` 后发送禁用（输入框仍可编辑）→ ``begin_stream`` 显示
   「正在输入…」→ ``end_stream`` 恢复；流式期重复提交被忽略；
4. 流式与终稿：增量可见；``end_stream(final)`` 整段替换（无残片/无重复/不缺字）；
5. 既有入口：``update_button`` / ``new_chat_button`` / 全部公开 API 与对象名保留；
6. token 硬约束：chat.py 无裸 ``#rrggbb``、无页面级 ``setStyleSheet``，
   头像/状态 pill 之外的控件全部用 role/variant/tone 属性选择器。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_chat_ui_v110.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# Qt 必须在 import PySide6 之前固定 offscreen（与 test_ui_s6 同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import QApplication, QTextEdit          # noqa: E402

from host.ui.chat import ChatComposer, ChatWindow              # noqa: E402
from host.ui.tokens import build_qss                           # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _app() -> QApplication:
    """创建 offscreen QApplication，并像 UiBridge 一样应用全局 token QSS。"""
    app = QApplication.instance() or QApplication([])
    if not getattr(app, "_chat_v110_theme_applied", False):
        app.setStyleSheet(build_qss("light"))
        setattr(app, "_chat_v110_theme_applied", True)
    return app


def _show(win: ChatWindow) -> None:
    win.show()
    _app().processEvents()


def _dispose(win: ChatWindow) -> None:
    win.hide()
    win.deleteLater()
    _app().processEvents()


# --------------------------------------------------------------------------- #
# 1. 结构 / token / 保留入口
# --------------------------------------------------------------------------- #
def test_window_structure_and_kept_entries() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        check("chat_window_size_980x700",
              win.width() == 980 and win.height() == 700,
              f"size={win.width()}×{win.height()}")
        check("chat_window_min_size_760x560",
              win.minimumWidth() == 760 and win.minimumHeight() == 560,
              f"min={win.minimumWidth()}×{win.minimumHeight()}")
        check("chat_sidebar_fixed_248",
              win.sidebar.width() == 248 and win.sidebar.minimumWidth() == 248,
              f"sidebar={win.sidebar.width()}px objectName={win.sidebar.objectName()}")

        check("chat_avatar_is_round_character",
              win.avatar.text() == "真" and win.avatar.width() == win.avatar.height() == 56,
              f"avatar={win.avatar.text()!r} {win.avatar.width()}×{win.avatar.height()}")
        check("chat_character_name_visible",
              win.name_label.text() == "仓田真白", win.name_label.text())
        status_text = " / ".join(label.text() for label in
                                 (win.status_model, win.status_voice, win.status_memory))
        check("chat_status_placeholders_static_text",
              all(keyword in status_text for keyword in ("模型", "语音", "记忆")),
              status_text)
        check("chat_version_footer",
              win.version_label.text() == "v1.1.0", win.version_label.text())

        check("chat_update_button_kept",
              win.update_button.text() == "检查更新"
              and win.update_button.objectName() == "ChatCheckUpdate",
              f"{win.update_button.text()!r} / {win.update_button.objectName()}")
        check("chat_new_chat_button_kept",
              win.new_chat_button.text() == "新聊天"
              and win.new_chat_button.objectName() == "ChatNewChat",
              f"{win.new_chat_button.text()!r} / {win.new_chat_button.objectName()}")

        # 组件契约：角色/变体走属性选择器（全局 QSS 负责最终样式）
        check("chat_uses_role_variant_properties",
              win.sidebar.property("role") == "card"
              and win.sidebar.property("tone") == "muted"
              and win.composer_card.property("role") == "card"
              and win.send_button.property("variant") == "primary"
              and win.interrupt_button.property("variant") == "ghost"
              and win.new_chat_button.property("variant") == "primary",
              "QFrame[role=card] / QPushButton[variant=primary|ghost]")

        source = (APP_ROOT / "host" / "ui" / "chat.py").read_text(encoding="utf-8")
        check("chat_source_no_bare_hex",
              not re.search(r"#[0-9a-fA-F]{6}\b", source),
              "chat.py 颜色全部来自 host/ui/tokens.py")
        check("chat_source_no_page_stylesheet",
              ".setStyleSheet(" not in source,
              "不使用页面级 setStyleSheet（global QSS + 属性选择器）")
        check("chat_source_imports_tokens",
              "host.ui.tokens" in source, "chat.py 引用 token 模块")

        _show(win)
        check("chat_update_button_visible_after_show", win.update_button.isVisible(),
              f"visible={win.update_button.isVisible()}")
        check("chat_public_api_kept",
              hasattr(win, "history") and isinstance(win.history, QTextEdit)
              and isinstance(win.input, ChatComposer)
              and callable(win.submit_text) and callable(win.append_user)
              and callable(win.append_system) and callable(win.begin_stream)
              and callable(win.append_stream_delta) and callable(win.replace_stream_body)
              and callable(win.end_stream) and callable(win.show_visible_without_focus),
              "ChatWindow / history / input / 流式 API 全部保留")
        check("chat_signals_kept",
              all(hasattr(win, name) for name in
                  ("message_submitted", "interrupt_requested", "closed_to_tray",
                   "new_chat_requested", "update_requested")),
              "五个公开信号保留")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 2. 空态 + 快捷问题
# --------------------------------------------------------------------------- #
def test_empty_state_and_quick_questions() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        _show(win)
        check("empty_state_visible_when_history_empty",
              win.empty_state.isVisible() and not win.history.isVisible(),
              f"empty={win.empty_state.isVisible()} history={win.history.isVisible()}")
        check("empty_state_greeting_text",
              win.empty_title.text() == "晚上好，我在。", win.empty_title.text())
        questions = [button.text() for button in win.quick_question_buttons]
        check("empty_state_has_three_quick_questions",
              len(questions) == 3 and all(questions), f"questions={questions}")

        # 系统提示不单独打断空态（否则 app.py 启动时的「启动中…」会让空态永远看不到）；
        # 它同时写进 history，空态下方给通知行。
        win.append_system("启动中…（等 pet / 大脑 / TTS 就绪）")
        check("empty_state_survives_system_notice",
              win.empty_state.isVisible() and "启动中" in win.empty_notice.text(),
              f"notice={win.empty_notice.text()!r}")
        check("system_notice_still_in_history",
              "启动中" in win.history.toPlainText(),
              f"history={win.history.toPlainText()!r:.60}")

        submitted: list[str] = []
        win.message_submitted.connect(submitted.append)
        win.quick_question_buttons[0].click()
        check("quick_question_submits_text",
              submitted == [questions[0]] and win.state == "sending",
              f"submitted={submitted} state={win.state}")
        check("empty_state_hidden_after_user_message",
              (not win.empty_state.isVisible()) and win.history.isVisible(),
              "用户消息后切到消息流")
        check("quick_question_user_line_in_history",
              f"你：{questions[0]}" in win.history.toPlainText(),
              f"history={win.history.toPlainText()!r:.80}")
        win.end_stream()

        win.clear_history()
        _app().processEvents()
        check("clear_history_restores_empty_state",
              win.empty_state.isVisible() and win.empty_notice.isHidden()
              and win.history.toPlainText() == "",
              f"empty={win.empty_state.isVisible()} notice={win.empty_notice.text()!r}")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 2b. 空态提示不截断（用户 2026-12-08 截图：只显示上半截）
# --------------------------------------------------------------------------- #
def test_empty_notice_never_clipped() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        _show(win)
        long_notice = (
            "已就绪。聊天窗已打开（可见、不抢前台）：点一下输入框即可打字"
            "（Enter 发送 / Shift+Enter 换行 / Esc 打断）；被别的窗口挡住时点托盘图标/"
            "双击桌宠把它叫到前面；关窗收进托盘，退出用托盘菜单。")
        samples: list[tuple[int, int, int, int, bool]] = []
        for width, height in ((980, 700), (760, 560)):
            win.resize(width, height)
            _app().processEvents()
            for index, message in enumerate(("启动中…（等 pet / 大脑 / TTS 就绪）",
                                             long_notice), start=1):
                win.append_system(message)
                _app().processEvents()
                label = win.empty_notice
                need = label.heightForWidth(label.width())
                samples.append((width, height, label.width(), label.height(), need))
                check(f"empty_notice_fully_visible_{width}x{height}_msg{index}",
                      label.isVisible() and need > 0 and label.height() >= need,
                      f"label={label.width()}×{label.height()} "
                      f"heightForWidth({label.width()})={need} "
                      f"text_len={len(label.text())}")
            # 文字必须完整落在空态卡片内（不被父布局裁掉）
            label = win.empty_notice
            page = win.empty_state
            bottom = label.mapTo(page, label.rect().bottomLeft()).y()
            check(f"empty_notice_inside_empty_state_{width}x{height}",
                  bottom <= page.contentsRect().bottom() and label.y() >= 0,
                  f"notice_bottom={bottom} page_bottom={page.contentsRect().bottom()}")
        check("empty_notice_has_height_for_width",
              all(height >= need for _w, _h, _lw, height, need in samples),
              f"samples={samples}")

        # 累积很多系统提示：显示文本按可用高度自适应（仍完整），全文留在 _empty_notice_full
        for index in range(1, 9):
            win.append_system(f"第{index}条系统提示：这段文字用来验证高度自适应裁剪。")
        _app().processEvents()
        label = win.empty_notice
        need = label.heightForWidth(label.width())
        check("empty_notice_accumulated_still_fully_visible",
              label.height() >= need and len(win._empty_notice_full) > len(label.text()),
              f"display_len={len(label.text())} full_len={len(win._empty_notice_full)} "
              f"label={label.width()}×{label.height()} need={need}")

        # 窗口变高 → 从全文恢复更多内容（不是永久丢字）；再变矮 → 仍完整
        shown_narrow = len(label.text())
        win.resize(980, 700)
        _app().processEvents()
        shown_wide = len(label.text())
        need_wide = label.heightForWidth(label.width())
        check("empty_notice_restores_text_when_window_grows",
              shown_wide >= shown_narrow and label.height() >= need_wide,
              f"narrow={shown_narrow} wide={shown_wide} "
              f"label={label.width()}×{label.height()} need={need_wide}")
        win.resize(760, 560)
        _app().processEvents()
        need_narrow = label.heightForWidth(label.width())
        check("empty_notice_refits_when_window_shrinks",
              label.height() >= need_narrow,
              f"label={label.width()}×{label.height()} need={need_narrow}")

        win.clear_history()
        _app().processEvents()
        check("empty_notice_cleared_on_new_chat",
              win.empty_notice.isHidden() and win._empty_notice_full == "",
              f"visible={win.empty_notice.isVisible()} full={win._empty_notice_full!r}")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 3. 状态机：发送禁用 / 正在输入 / 恢复
# --------------------------------------------------------------------------- #
def test_send_disabled_and_restored_by_state_machine() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        _show(win)
        check("state_idle_send_enabled",
              win.state == "idle" and win.send_button.isEnabled()
              and win.typing_label.isHidden(),
              f"state={win.state} send={win.send_button.isEnabled()}")

        submitted: list[str] = []
        win.message_submitted.connect(submitted.append)
        check("submit_text_idle_accepted", win.submit_text("在吗") is True)
        check("submit_disables_send_keeps_input_editable",
              win.state == "sending" and not win.send_button.isEnabled()
              and not win.input.isReadOnly(),
              f"state={win.state} send={win.send_button.isEnabled()}"
              f" readOnly={win.input.isReadOnly()}")
        win.input.setPlainText("还能继续打字")
        check("input_still_editable_while_sending",
              win.input.toPlainText() == "还能继续打字"
              and not win.send_button.isEnabled(),
              f"input={win.input.toPlainText()!r}")

        # 流式期重复提交（回车/程序调用）不能把第二条用户消息塞进去
        check("repeat_submit_ignored_while_busy",
              win.submit_text("重复发送") is False
              and submitted == ["在吗"]
              and "重复发送" not in win.history.toPlainText(),
              f"submitted={submitted}")

        win.begin_stream()
        check("begin_stream_shows_typing_indicator",
              win.state == "streaming" and not win.typing_label.isHidden()
              and win.typing_label.text() == "正在输入…"
              and not win.send_button.isEnabled(),
              f"state={win.state} typing={win.typing_label.text()!r}")

        win.append_stream_delta("嗯")
        win.append_stream_delta("……")
        win.end_stream("嗯……我在听。")
        check("end_stream_restores_idle_and_send",
              win.state == "idle" and win.send_button.isEnabled()
              and win.typing_label.isHidden(),
              f"state={win.state} send={win.send_button.isEnabled()}")
        check("final_text_exact_no_duplicate",
              win.history.toPlainText().rstrip("\n").endswith(
                  "仓田真白：嗯……我在听。")
              and win.history.toPlainText().count("嗯……我在听。") == 1,
              f"history={win.history.toPlainText()!r:.80}")

        interrupts: list[int] = []
        win.interrupt_requested.connect(lambda: interrupts.append(1))
        win.interrupt_button.click()
        check("interrupt_still_available", interrupts == [1],
              "打断按钮在 idle 仍可发信号（保留既有语义）")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 4. 流式增量 + 权威终稿整段替换（assistant_final 路径）
# --------------------------------------------------------------------------- #
def test_stream_replaced_by_authoritative_final_text() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        win.append_user("今天好累")
        win.append_stream_delta("那、")
        win.append_stream_delta("那个……")
        residue = "那、"
        final = "那个……你，已经快一点了。今天也辛苦你了。"
        win.end_stream(final)
        plain = win.history.toPlainText()
        check("assistant_final_path_exact_text",
              plain.rstrip("\n").endswith(f"仓田真白：{final}"),
              f"history={plain!r:.100}")
        check("assistant_final_path_removes_residue",
              residue not in plain, f"残片 {residue!r} 已被整段替换")
        check("assistant_final_path_no_duplicate",
              plain.count(final) == 1, f"final 出现 {plain.count(final)} 次")

        # 连续多轮：每轮流式残片都被各自终稿校正；不串行、不吞字
        turns = [("嗯、", "嗯……我在听。"),
                 ("正常前缀", "正常前缀，这一轮流式与最终一致。"),
                 ("我、", "我……今天有点累。")]
        for index, (prefix, final_text) in enumerate(turns):
            win.append_user(f"第 {index + 1} 轮")
            win.append_stream_delta(prefix)
            win.append_stream_delta(final_text[:2])
            win.end_stream(final_text)
        plain = win.history.toPlainText()
        missing = [final_text for _prefix, final_text in turns if final_text not in plain]
        stale = [prefix for prefix, final_text in turns
                 if prefix not in final_text and prefix in plain]
        check("multi_turn_no_char_loss_or_stale_residue",
              not missing and not stale and win.streaming is False,
              f"missing={missing} stale={stale}")

        # replace_stream_body 直接调用（公开 API）也必须整段替换并回到 idle
        win.append_user("直接替换")
        win.append_stream_delta("残片")
        replaced = win.replace_stream_body("终稿")
        check("replace_stream_body_public_api",
              replaced == len("残片") and "终稿" in win.history.toPlainText()
              and "残片" not in win.history.toPlainText()
              and win.state == "idle",
              f"replaced={replaced} state={win.state}")
        win.end_stream()
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 5. 更新 / 新聊天入口仍发信号（不新增 app.py 依赖）
# --------------------------------------------------------------------------- #
def test_entry_buttons_emit_existing_signals() -> None:
    _app()
    win = ChatWindow("仓田真白")
    try:
        updates: list[int] = []
        new_chats: list[int] = []
        win.update_requested.connect(lambda: updates.append(1))
        win.new_chat_requested.connect(lambda: new_chats.append(1))
        win.update_button.click()
        win.new_chat_button.click()
        check("update_button_emits_update_requested", updates == [1], f"updates={updates}")
        check("new_chat_button_emits_new_chat_requested", new_chats == [1],
              f"new_chats={new_chats}")

        # 记忆库/设置接 UiBridge 的既有窗口入口（信号）
        memories: list[int] = []
        settings: list[int] = []
        win.memory_requested.connect(lambda: memories.append(1))
        win.settings_requested.connect(lambda: settings.append(1))
        win.memory_button.click()
        win.settings_button.click()
        check("memory_button_emits_memory_requested", memories == [1], f"memories={memories}")
        check("settings_button_emits_settings_requested", settings == [1], f"settings={settings}")
    finally:
        _dispose(win)


def main() -> int:
    print("v1.1.0 聊天窗 P0 验收（offscreen）")
    print("=" * 64)
    test_window_structure_and_kept_entries()
    test_empty_state_and_quick_questions()
    test_empty_notice_never_clipped()
    test_send_disabled_and_restored_by_state_machine()
    test_stream_replaced_by_authoritative_final_text()
    test_entry_buttons_emit_existing_signals()
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 64)
    if passed == total:
        print(f"chat ui tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"chat ui tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
