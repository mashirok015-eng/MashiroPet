# -*- coding: utf-8 -*-
"""S6 UI 第一批（task-5）单测：聊天窗 / 托盘 / 静音运行时覆盖 / Qt↔asyncio 桥。

不依赖真实桌面、不联网、不启 GSV：Qt 用 **offscreen** 平台跑；
播放在静音开关下走 S3b 的 null sink（真实 ``host.voice.player.Player`` 代码路径）。

跑法::

    .venv\\Scripts\\python.exe tests/test_ui_s6.py
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import sys
import time
import uuid
import wave
from pathlib import Path
from types import SimpleNamespace

# Qt 必须在无桌面/CI 环境用 offscreen 平台；必须在 import PySide6 之前设置
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

_RESULTS: list[tuple[bool, str, str]] = []

#: 测试临时目录根（D-006b）：**必须放在仓库内**——DSH workspace-write 沙箱下
#: ``tempfile.mkdtemp()`` 建在系统 %TEMP% 里的目录**不可写**（``PermissionError: [Errno 13]``），
#: 与项目无关。用 ``app/_s6-tmp/<uuid>``，测试结束自清理。
_S6_TMP_ROOT = APP_ROOT / "_s6-tmp"


def _make_repo_tmp_dir() -> Path:
    """仓库内临时目录（``Path.mkdir()`` 默认 mode；调用方负责清理）。"""
    _S6_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _S6_TMP_ROOT / uuid.uuid4().hex[:12]
    path.mkdir()
    return path


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _make_wav(duration_s: float = 0.20, rate: int = 22050) -> bytes:
    """生成一小段静音 wav（测试播放器/口型路径用，不依赖文件与设备）。"""
    frames = b"\x00\x00" * int(duration_s * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 1. 聊天窗（chat.py）
# --------------------------------------------------------------------------- #
def test_chat_window() -> None:
    from PySide6.QtWidgets import QApplication

    from host.ui.chat import ChatWindow

    _ = QApplication.instance() or QApplication([])
    win = ChatWindow("仓田真白")
    got: list[str] = []
    interrupts: list[int] = []
    closed: list[int] = []
    win.message_submitted.connect(got.append)
    win.interrupt_requested.connect(lambda: interrupts.append(1))
    win.closed_to_tray.connect(lambda: closed.append(1))

    check("chat_window_min_width_ge_420", win.minimumWidth() >= 420,
          f"minimumWidth={win.minimumWidth()}")
    check("chat_empty_input_rejected", win.submit_text("   ") is False)
    check("chat_submit_emits_and_echoes",
          win.submit_text("今天好累") and got == ["今天好累"],
          f"signals={got}")
    text = win.history.toPlainText()
    check("chat_history_has_user_line", "你" in text and "今天好累" in text,
          f"history={text!r:.60}")

    win.begin_stream()
    win.append_stream_delta("嗯")
    win.append_stream_delta("……")
    win.end_stream()
    text = win.history.toPlainText()
    check("chat_stream_append_current_bubble",
          "仓田真白：" in text and "嗯……" in text and not win.streaming,
          f"history={text!r:.80}")

    win.interrupt_button.click()
    check("chat_interrupt_signal_from_button", len(interrupts) == 1)

    win.close()
    check("chat_close_hides_to_tray_not_quit",
          (not win.isVisible()) and len(closed) == 1,
          f"visible={win.isVisible()} closed={len(closed)}")
    win.deleteLater()


# --------------------------------------------------------------------------- #
# 2. 托盘 + 菜单（tray.py）
# --------------------------------------------------------------------------- #
def test_tray_controller() -> None:
    from PySide6.QtWidgets import QApplication

    from host.ui.tray import TrayController

    _ = QApplication.instance() or QApplication([])
    tray = TrayController(muted=False)
    labels = [a.text() for a in tray.menu.actions() if a.text()]
    check("tray_menu_has_four_items", len(labels) == 4, f"labels={labels}")
    check("tray_menu_items_exact",
          labels == ["显示宠物", "打开聊天窗", "静音（口型照发、不写声卡）", "退出"],
          f"labels={labels}")

    events: list[tuple] = []
    tray.pet_toggle_requested.connect(lambda v: events.append(("pet", v)))
    tray.open_chat_requested.connect(lambda: events.append(("open_chat",)))
    tray.mute_toggle_requested.connect(lambda v: events.append(("mute", v)))
    tray.quit_requested.connect(lambda: events.append(("quit",)))

    tray.pet_action.trigger()
    tray.pet_action.trigger()
    tray.mute_action.trigger()
    tray.mute_action.trigger()
    tray.chat_action.trigger()
    tray.quit_action.trigger()
    check("tray_actions_emit_expected_signals",
          events == [("pet", False), ("pet", True), ("mute", True), ("mute", False),
                     ("open_chat",), ("quit",)],
          f"events={events}")

    tray.set_pet_visible(False)
    tray.set_muted(True)
    check("tray_sync_state_no_spurious_signal",
          events[-1] == ("quit",) and tray.pet_action.isChecked() is False
          and tray.mute_action.isChecked() is True)


def test_tray_icon_multi_size_and_diagnostics() -> None:
    """D-006e：托盘图标**多尺寸**（16/24/32）+ 应用图标复用 + show() 诊断（offscreen 无真托盘）。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.tray import TrayController, make_tray_icon

    _ = QApplication.instance() or QApplication([])
    icon = make_tray_icon()
    sizes = [(s.width(), s.height()) for s in icon.availableSizes()]
    check("tray_icon_available_sizes_multiple",
          len(sizes) >= 3 and (16, 16) in sizes and (24, 24) in sizes and (32, 32) in sizes,
          f"availableSizes={sizes}")
    pix16 = icon.pixmap(16, 16)
    pix32 = icon.pixmap(32, 32)
    check("tray_icon_pixmap_16_not_null",
          (not pix16.isNull()) and pix16.width() >= 16 and pix16.height() >= 16,
          f"pixmap16={pix16.width()}x{pix16.height()}")
    check("tray_icon_pixmap_32_not_null",
          (not pix32.isNull()) and pix32.width() == 32 and pix32.height() == 32,
          f"pixmap32={pix32.width()}x{pix32.height()}")

    tray = TrayController(muted=False)
    tray_icon = tray.icon
    tray_sizes = [(s.width(), s.height()) for s in tray_icon.availableSizes()]
    check("tray_controller_exposes_same_icon",
          (not tray_icon.isNull()) and len(tray_sizes) >= 3,
          f"iconSizes={tray_sizes} tray_available={tray.tray_available}")

    # offscreen 无系统托盘 → show() 走降级分支（打 warning，不崩）
    try:
        tray.show()
        ok, detail = True, f"tray_available={tray.tray_available}（offscreen 无真托盘，降级分支）"
    except Exception as exc:                                     # noqa: BLE001
        ok, detail = False, f"show() 抛异常：{exc!r}"
    check("tray_show_offscreen_no_crash", ok, detail)


# --------------------------------------------------------------------------- #
# 3. 静音运行时覆盖（voice.mute 内存变化 + 不写配置文件 + 播放 null sink）
# --------------------------------------------------------------------------- #
def test_mute_runtime_override() -> None:
    from shared.config import ConfigManager

    from host.ui.app import apply_mute_runtime

    # D-006b：临时目录必须在仓库内（系统 %TEMP% 在沙箱里不可写），测试结束自清理
    tmpdir = _make_repo_tmp_dir()
    try:
        cfg_path = tmpdir / "config.json"
        cfg_path.write_text(json.dumps({"voice": {"mute": False}}), encoding="utf-8")
        before_disk = cfg_path.read_text(encoding="utf-8")
        cfg = ConfigManager(cfg_path)

        class FakePlayer:
            mute = False

        class FakeTts:
            mute = False
            _player = FakePlayer()

        tts = FakeTts()
        ev = apply_mute_runtime(cfg, tts, True)
        after_disk = cfg_path.read_text(encoding="utf-8")
        check("mute_cfg_runtime_changed",
              ev["before"] is False and ev["after"] is True
              and cfg.get("voice.mute") is True,
              f"before={ev['before']} after={ev['after']}")
        check("mute_applied_to_backend_and_player",
              tts.mute is True and tts._player.mute is True, ev["detail"])
        check("mute_does_not_write_config_file",
              before_disk == after_disk, f"{cfg_path.name} 未变")
        ev2 = apply_mute_runtime(cfg, tts, False)
        check("mute_off_runtime_changed",
              ev2["after"] is False and tts.mute is False and tts._player.mute is False)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    check("mute_temp_dir_cleaned_after_test", not tmpdir.exists(),
          f"repo 内临时目录 {_S6_TMP_ROOT.name}/{tmpdir.name} 已自清理")


def test_player_null_sink_when_muted() -> None:
    from host.voice.player import Player

    player = Player(mute=True, realtime=False)
    try:
        result = player.play(_make_wav(0.20), "テスト", language="japanese")
        check("player_muted_null_sink",
              result.muted is True and result.silent is True
              and result.frames_emitted > 0 and player.mute is True,
              f"muted={result.muted} silent={result.silent} frames={result.frames_emitted}")
    finally:
        player.close()


# --------------------------------------------------------------------------- #
# 4. Qt ↔ asyncio 桥：事件泵（delta → 聊天窗；turn_done 用最终文本校正）+ loopbridge
# --------------------------------------------------------------------------- #
def test_ui_bridge_event_pump() -> None:
    """task-20：delta 流式进聊天窗；turn_done 用**权威最终文本**校正；调试行默认关。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge

    _ = QApplication.instance() or QApplication([])
    args = SimpleNamespace(ui_selfcheck=False)
    ui = UiBridge(ConfigManagerLike(), args, integration_factory=lambda c, i: object())

    ui._dispatch({"k": "delta", "text": "那、"})
    ui._dispatch({"k": "delta_end"})
    streaming = ui.chat.history.toPlainText()
    check("ui_bridge_delta_to_chat_window_streaming",
          "仓田真白：" in streaming and "那、" in streaming,
          f"streaming history={streaming!r:.80}")
    # task-20 根因：流式残片（那、）与最终文本（你，晚上好。）不一致 →
    # turn_done 带 reply 时必须整段替换，聊天窗不能再停在流式残片上。
    ui._dispatch({"k": "turn_done", "outcome": "ok", "actions": ["smile"],
                  "interrupted": False, "reply": "你，晚上好。"})
    text = ui.chat.history.toPlainText()
    check("ui_bridge_turn_done_replaces_stream_with_final_text",
          "你，晚上好。" in text and "那、" not in text and not ui.chat.streaming,
          f"history={text!r:.120}")
    check("ui_bridge_debug_notes_hidden_by_default",
          "动作：" not in text and "outcome=" not in text,
          f"history={text!r:.120}（ui.debug_turn_notes=False）")

    # 开关打开（ui.debug_turn_notes=True）→ 调试系统行才出现（用户 11-23 要求默认关）
    ui_on = UiBridge(ConfigManagerLike({"ui.debug_turn_notes": True}), args,
                     integration_factory=lambda c, i: object())
    ui_on._dispatch({"k": "delta", "text": "嗯"})
    ui_on._dispatch({"k": "delta", "text": "……"})
    ui_on._dispatch({"k": "delta_end"})
    ui_on._dispatch({"k": "turn_done", "outcome": "ok", "actions": ["smile"],
                     "interrupted": False, "reply": "嗯……"})
    text_on = ui_on.chat.history.toPlainText()
    check("ui_bridge_debug_notes_shown_when_enabled",
          "动作：smile" in text_on and "outcome=ok" in text_on,
          f"history={text_on!r:.120}")


class ConfigManagerLike:
    """UiBridge 单测只需要 get()（支持少量 override；不读真实 config.json）。"""

    def __init__(self, overrides: dict | None = None) -> None:
        self._overrides = dict(overrides or {})

    def get(self, key: str, default=None):
        return self._overrides.get(key, default)


# --------------------------------------------------------------------------- #
# D-006：Windows 前台锁修复的回归 —— 输入框形态/tab 键行为/启动不弹窗/打开后焦点
# --------------------------------------------------------------------------- #
def test_composer_is_textedit_with_key_rules() -> None:
    """D-006 第 2 条：输入框必须是 QTextEdit 子类 + Enter/Ctrl+Enter 发送、Shift+Enter 换行。"""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit

    from host.ui.chat import ChatComposer, ChatWindow

    _ = QApplication.instance() or QApplication([])
    composer = ChatComposer()
    check("composer_is_textedit_not_lineedit",
          isinstance(composer, QTextEdit) and not isinstance(composer, QLineEdit),
          f"type={type(composer).__name__}")

    sent: list[int] = []
    composer.submit_requested.connect(lambda: sent.append(1))
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    consumed = composer.eventFilter(composer, enter)
    check("composer_enter_sends", consumed is True and len(sent) == 1)

    shift_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                            Qt.KeyboardModifier.ShiftModifier)
    consumed = composer.eventFilter(composer, shift_enter)
    check("composer_shift_enter_is_newline_not_send",
          consumed is False and len(sent) == 1)

    ctrl_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                           Qt.KeyboardModifier.ControlModifier)
    consumed = composer.eventFilter(composer, ctrl_enter)
    check("composer_ctrl_enter_sends", consumed is True and len(sent) == 2)

    # viewport 也要装 eventFilter（D-006：不装会吞 IME 组合与鼠标事件）
    viewport_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                               Qt.KeyboardModifier.NoModifier)
    consumed = composer.eventFilter(composer.viewport(), viewport_enter)
    check("composer_viewport_eventfilter_also_handles_enter",
          consumed is True and len(sent) == 3,
          f"signals={len(sent)}")

    # IME 组合中（preedit 非空）不拦 Enter：模拟一个 InputMethod 事件后按 Enter
    # （D-006c：主判据单独成立即可拦，不需要 isVisible() 配合；
    #   D-006f：真实组合中 IME 事件是密集的，这里把时间戳设成"刚发生"避免被时间窗判陈旧）
    ime_event = QEvent(QEvent.Type.InputMethod)
    composer._composing = True
    consumed = composer.eventFilter(composer, ime_event)
    check("composer_ime_inputmethod_event_not_swallowed", consumed is False)
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic()          # D-006f：组合事件刚发生
    consumed = composer.eventFilter(composer, enter)
    check("composer_enter_during_ime_composition_not_sent",
          consumed is False and len(sent) == 3)

    win = ChatWindow("仓田真白")
    check("chat_window_input_is_composer", isinstance(win.input, ChatComposer))
    win.deleteLater()


def test_composer_ime_second_judgment() -> None:
    """D-006c/D-006h：Enter 拦截**只看 `_composing`**；`QInputMethod.isVisible()` 只做诊断。

    * 组合中（preedit 事件刚发生）→ Enter 一定不发送（真实组合让给输入法）；
    * **D-006h 真机回放**：`_composing=False` 但 `isVisible()` 卡成 True → Enter **发送**
      （真机 `logs/run-20261117-194752.log`@19:50:07：`composing=False imeVisible=True → newline`）；
    * 「陈旧 ``_composing`` 卡死」的安全出口 = **FocusOut**（失焦清状态）→ 失焦后 Enter 一定能发送。
    """
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent, QInputMethodEvent, QKeyEvent
    from PySide6.QtWidgets import QApplication

    from host.ui.chat import ChatComposer

    _ = QApplication.instance() or QApplication([])
    composer = ChatComposer()
    sent: list[int] = []
    composer.submit_requested.connect(lambda: sent.append(1))
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)

    # ① inputMethodEvent 直连：preedit 事件 → 组合中；commit（上屏）事件 → 组合结束
    preedit_ev = QInputMethodEvent("ni", [])
    QApplication.sendEvent(composer, preedit_ev)
    check("composer_preedit_event_marks_composing", composer._composing is True,
          f"preedit={preedit_ev.preeditString()!r}")
    commit_ev = QInputMethodEvent()
    commit_ev.setCommitString("你")
    QApplication.sendEvent(composer, commit_ev)
    check("composer_commit_event_clears_composing", composer._composing is False,
          f"commitString={commit_ev.commitString()!r}")

    # ② 组合中（IME 事件刚发生，不触发 D-006f 时间窗自愈）→ Enter 不发送（唯一有效判据）
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic()
    composer._ime_visible = lambda: False
    consumed = composer.eventFilter(composer, enter)
    check("composer_composing_blocks_enter_even_if_ime_invisible",
          consumed is False and sent == [] and composer._composing is True,
          f"consumed={consumed} signals={len(sent)} composing={composer._composing}")

    # ③ **D-006h 真机回放**：`_composing=False` 但 `QInputMethod.isVisible()` 卡成 True
    #    （真机 logs/run-20261117-194752.log@19:50:07 就是这样）→ 必须**发送**而非换行；
    #    isVisible 只进诊断日志、不参与决策（旧「IME 可见就不发送」语义已废弃）。
    composer._composing = False
    composer._ime_visible = lambda: True
    composing_now = composer.ime_composing()
    consumed = composer.eventFilter(composer, enter)
    check("composer_ime_visible_stuck_still_sends",
          composing_now is False and consumed is True and len(sent) == 1,
          f"ime_composing={composing_now} consumed={consumed} signals={len(sent)}"
          "（回放真机：composing=False imeVisible=True → 旧代码 newline）")

    # ④ 安全出口之一：FocusOut 清组合态 → 失焦后 Enter 一定能发送（不会永久卡死）
    composer._ime_visible = lambda: False
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic()
    focus_out = QFocusEvent(QEvent.Type.FocusOut)
    QApplication.sendEvent(composer, focus_out)
    cleared = composer._composing is False
    consumed = composer.eventFilter(composer, enter)
    check("composer_focusout_clears_composing_then_enter_sends",
          cleared and consumed is True and len(sent) == 2,
          f"focusOut 清组合态={cleared} consumed={consumed} signals={len(sent)}")

    # ⑤ `_ime_visible()` 保留为诊断字段实现（offscreen 下 IME 不可见 → 返回 bool False）
    fresh = ChatComposer()
    visible = fresh._ime_visible()
    check("composer_ime_visible_default_returns_bool",
          isinstance(visible, bool) and visible is False,
          f"offscreen inputMethod.isVisible()={visible}（仅诊断，不参与 Enter 决策）")
    fresh.deleteLater()


def test_ime_stale_time_window() -> None:
    """D-006f/D-006h：IME 组合态**时间窗自愈** + take_text 清态 + 判定日志（Enter 只认 `_composing`）。

    复现路径：某个 IME 在同一焦点内结束组合却不发空 preedit/commit 事件 → ``_composing`` 永久 True
    → 之后每次 Enter 都被判「组合中，让给输入法」→ 插入换行。修复：超过 ``IME_STALE_SECS``
    没有任何 IME 事件即判陈旧并清状态；发送成功（``take_text``）也清态；``QInputMethod.isVisible()``
    只进诊断日志、不参与决策（D-006h 真机证据）；每次 Enter 判定打一行可诊断日志。
    """
    import logging

    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from host.ui.chat import IME_STALE_SECS, ChatComposer

    _ = QApplication.instance() or QApplication([])

    # ① _composing=True 但 IME 事件很旧（>1.5s）→ ime_composing() False 且清状态（时间窗自愈）
    composer = ChatComposer()
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic() - (IME_STALE_SECS + 5.0)
    composer._ime_visible = lambda: False
    healed = composer.ime_composing() is False and composer._composing is False
    check("composer_stale_ime_composing_healed_by_time_window", healed,
          f"staleSecs={IME_STALE_SECS} composing={composer._composing}")

    # ② 组合中且 IME 事件刚发生（0.1s 前）→ 仍判组合中（真实组合不放行）
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic() - 0.1
    composing = composer.ime_composing()
    check("composer_fresh_ime_composing_not_stale",
          composing is True and composer._composing is True,
          f"composing={composing}（事件 0.1s 前）")

    # ③ take_text()（发送路径）→ 清组合态（发送成功即组合终结）
    composer._ime_visible = lambda: False
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic()
    composer.setPlainText("今天好累")
    text = composer.take_text()
    check("composer_take_text_clears_composing",
          text == "今天好累" and composer._composing is False,
          f"text={text!r} composing={composer._composing}")

    # ④ Enter 在**陈旧**组合态下会 emit submit_requested（不再换行）
    sent: list[int] = []
    composer.submit_requested.connect(lambda: sent.append(1))
    composer._composing = True
    composer._last_ime_event_ts = time.monotonic() - (IME_STALE_SECS + 5.0)
    composer._ime_visible = lambda: False
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    consumed = composer.eventFilter(composer, enter)
    check("composer_enter_after_stale_composing_sends",
          consumed is True and len(sent) == 1, f"consumed={consumed} signals={len(sent)}")

    # ⑤ 可诊断日志：Enter 判定打 composing/imeVisible/stale → send/newline（用户复现可查日志）
    records: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger("host.ui.chat")
    handler = _Capture()
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        composer._composing = True                              # 陈旧组合态 → send
        composer._last_ime_event_ts = time.monotonic() - (IME_STALE_SECS + 5.0)
        composer._ime_visible = lambda: False
        composer.eventFilter(composer, enter)
        composer._composing = True                              # 新鲜组合态 → newline
        composer._last_ime_event_ts = time.monotonic()
        composer.eventFilter(composer, enter)
        # D-006h 真机卡死场景：composing=False + imeVisible=True → send（isVisible 仅诊断）
        composer._composing = False
        composer._ime_visible = lambda: True
        composer.eventFilter(composer, enter)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    has_send = any("Enter 判定" in r and "stale=True" in r and "→ send" in r for r in records)
    has_newline = any("Enter 判定" in r and "stale=False" in r and "→ newline" in r for r in records)
    check("enter_verdict_logged_send_and_newline", has_send and has_newline,
          f"records={records[-3:]}")
    # D-006h：imeVisible=True 时日志仍保留该诊断字段，但判定是 send（不参与决策）
    stuck_visible_logged = any(
        "Enter 判定" in r and "imeVisible=True" in r and "→ send" in r for r in records)
    check("enter_verdict_logs_ime_visible_but_sends", stuck_visible_logged,
          f"records={records[-3:]}")
    composer.deleteLater()


def test_dark_mode_chat_colors() -> None:
    """D-006e（真机 P0）+ token 迁移：Windows 深色模式下聊天窗文字/光标必须可见。

    做法：全局 QSS（token）显式 ``color`` + 控件显式 QPalette（Text/Base/PlaceholderText/
    Highlight/HighlightedText）；并**模拟深色平台**（先给 QApplication 设深色 palette 再构造），
    断言我们的显式值不被系统主题覆盖。光标颜色跟随 ``QPalette.Text``，因此一并可见。
    v1.1.0：颜色只来自 ``host/ui/tokens.py``，chat.py 不再有裸色值/页面级样式表。
    """
    import re

    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication

    import host.ui.chat as chat_mod
    from host.ui.chat import ChatComposer, ChatWindow
    from host.ui.tokens import LIGHT

    app = QApplication.instance() or QApplication([])
    #: 期望的显式浅底深字（与 host/ui/chat.py 的 token 取值一致）
    expected = {
        "Text": LIGHT["foreground"],
        "Base": LIGHT["card"],
        "PlaceholderText": LIGHT["muted-foreground"],
        "Highlight": LIGHT["secondary"],
        "HighlightedText": LIGHT["foreground"],
    }

    def _palette_bad(palette: QPalette) -> list[str]:
        return [name for name, want in expected.items()
                if palette.color(getattr(QPalette.ColorRole, name)).name().lower()
                != str(want).lower()]

    src = Path(chat_mod.__file__).read_text(encoding="utf-8")
    check("chat_py_has_no_bare_hex",
          not re.search(r"#[0-9a-fA-F]{6}\b", src),
          "chat.py 不写裸 #rrggbb（颜色只来自 host/ui/tokens.py）")
    check("chat_py_no_page_stylesheet",
          ".setStyleSheet(" not in src,
          "不使用页面级 setStyleSheet（全局 QSS + 属性选择器）")

    composer = ChatComposer()
    pal = composer.palette()
    bad = _palette_bad(pal)
    check("composer_palette_explicit_light_theme", not bad,
          f"Text={pal.color(QPalette.ColorRole.Text).name()}"
          f" Base={pal.color(QPalette.ColorRole.Base).name()}"
          f" Placeholder={pal.color(QPalette.ColorRole.PlaceholderText).name()}"
          f"（不符={bad}）")

    window = ChatWindow("仓田真白")
    hist = window.history.palette()
    hist_bad = _palette_bad(hist)
    check("history_palette_explicit_light_theme", not hist_bad,
          f"history Text={hist.color(QPalette.ColorRole.Text).name()}"
          f" Base={hist.color(QPalette.ColorRole.Base).name()}（不符={hist_bad}）")

    # 模拟深色平台：QApplication 先设深色 palette，再构造控件 → 显式值不得被覆盖
    saved = app.palette()
    dark = QPalette()
    dark.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
    dark.setColor(QPalette.ColorRole.WindowText, QColor("#e8e8e8"))
    dark.setColor(QPalette.ColorRole.Base, QColor("#1e1e1e"))
    dark.setColor(QPalette.ColorRole.Text, QColor("#e8e8e8"))
    dark.setColor(QPalette.ColorRole.PlaceholderText, QColor("#a0a0a0"))
    dark.setColor(QPalette.ColorRole.Highlight, QColor("#264f78"))
    dark.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    try:
        app.setPalette(dark)
        dark_composer = ChatComposer()
        dark_pal = dark_composer.palette()
        dark_bad = _palette_bad(dark_pal)
        theme_leaked = dark_pal.color(QPalette.ColorRole.Text).name().lower() == "#e8e8e8"
        check("composer_palette_survives_dark_platform",
              not dark_bad and not theme_leaked,
              f"深色平台下 Text={dark_pal.color(QPalette.ColorRole.Text).name()}"
              f" Base={dark_pal.color(QPalette.ColorRole.Base).name()}（不符={dark_bad}）")
        dark_window = ChatWindow("仓田真白")
        dark_hist = dark_window.history.palette()
        dark_hist_bad = _palette_bad(dark_hist)
        check("history_palette_survives_dark_platform",
              not dark_hist_bad,
              f"深色平台下 history Text={dark_hist.color(QPalette.ColorRole.Text).name()}"
              f" Base={dark_hist.color(QPalette.ColorRole.Base).name()}（不符={dark_hist_bad}）")
        dark_window.deleteLater()
        dark_composer.deleteLater()
    finally:
        app.setPalette(saved)                    # 还原，避免影响后续测试

    composer.deleteLater()
    window.deleteLater()


def test_run_startup_visible_and_clean_exit() -> None:
    """D-006b：完整 ``UiBridge.run()`` 启动路径 → 聊天窗**可见**、**不调抢前台 API**、干净退出。

    用 **offscreen** 跑（不弹真窗口到用户屏幕）；`Integration` 换成假件，
    退出走模拟托盘「退出」→ 与真人点托盘同一路径。
    """
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge

    app = QApplication.instance() or QApplication([])

    class FakeIntegration:
        def __init__(self) -> None:
            self._stop = asyncio.Event()
            self.ui_ready = True
            self.stop_requests: list[str] = []

        @property
        def is_ui_ready(self) -> bool:
            return True

        async def run(self) -> int:
            await self._stop.wait()
            return 0

        def _request_stop(self, reason: str = "") -> None:
            self.stop_requests.append(reason)
            self._stop.set()

    args = SimpleNamespace(ui_selfcheck=False)
    fake = FakeIntegration()
    ui = UiBridge(ConfigManagerLike(), args, integration_factory=lambda c, i: fake)

    steal: list[str] = []
    ui.chat.activateWindow = lambda: steal.append("activateWindow")
    ui._win32_force_foreground = lambda: (steal.append("AttachThreadInput"), False)[1]
    observed: dict[str, object] = {}

    def snapshot() -> None:
        observed["visible"] = ui.chat.isVisible()
        observed["input_focus"] = ui.chat.input_has_focus
        observed["steal"] = list(steal)
        observed["app_icon_null"] = app.windowIcon().isNull()   # D-006e：应用/窗口图标

    QTimer.singleShot(300, snapshot)                 # run() 启动后（已进 Qt 主循环）
    QTimer.singleShot(400, ui.on_quit)               # 模拟托盘「退出」
    QTimer.singleShot(8000, app.quit)                # 安全阀：绝不让测试无限挂
    code = ui.run()

    check("ui_bridge_run_starts_with_chat_visible",
          observed.get("visible") is True,
          f"run() 后 chat.isVisible={observed.get('visible')}（启动即显示）")
    check("ui_bridge_startup_does_not_steal_foreground",
          observed.get("steal") == [] and observed.get("input_focus") is False,
          f"抢前台调用={observed.get('steal')}；input.hasFocus={observed.get('input_focus')}"
          "（只 show/raise_，未调 activateWindow/AttachThreadInput）")
    check("ui_bridge_run_sets_app_window_icon",
          observed.get("app_icon_null") is False,
          f"app.windowIcon().isNull()={observed.get('app_icon_null')}"
          "（D-006e：托盘同一图标 → 任务栏/Alt+Tab 入口）")
    check("ui_bridge_run_shutdown_clean",
          code == 0 and ui._finished is True and bool(fake.stop_requests),
          f"exit={code} finished={ui._finished} stop_requests={fake.stop_requests}")


def test_startup_show_path_only_show_and_raise() -> None:
    """D-006b：启动显示步骤 = 只 ``show()/raise_()``；用户动作路径仍能合法聚焦。

    offscreen QPA 会在事件循环里把新窗口标成 activeWindow，所以「不抢前台」的
    activeWindow 断言在 **show 的同一时刻**（同步）做：此刻 activeWindow 仍是
    先前的用户窗口，聊天窗可见但输入框无焦点，且没有 activateWindow/AttachThreadInput 调用。
    """
    import inspect

    from PySide6.QtWidgets import QApplication, QWidget

    from host.ui.app import UiBridge
    from host.ui.chat import ChatWindow

    app = QApplication.instance() or QApplication([])
    sentinel = QWidget()                                  # 模拟用户当前前台窗口
    sentinel.setWindowTitle("用户当前窗口")
    sentinel.show()
    app.processEvents()

    ui = UiBridge(ConfigManagerLike(), SimpleNamespace(ui_selfcheck=False),
                  integration_factory=lambda c, i: object())
    steal: list[str] = []
    orig_activate = ui.chat.activateWindow

    def spy_activate() -> None:
        steal.append("activateWindow")
        orig_activate()

    ui.chat.activateWindow = spy_activate
    ui._win32_force_foreground = lambda: (steal.append("AttachThreadInput"), False)[1]
    ui._log_chat_exstyle = lambda: None                   # 不碰真 Win32（offscreen 下无意义）

    ui._show_chat_at_startup()                            # run() 里的启动步骤
    active = app.activeWindow()                           # 同步断言（见 docstring）
    check("ui_bridge_chat_visible_at_startup",
          ui.chat.isVisible() is True, f"visible={ui.chat.isVisible()}")
    check("ui_bridge_startup_does_not_take_active_window",
          active is not ui.chat and ui.chat.input_has_focus is False and steal == [],
          f"activeWindow={'聊天窗' if active is ui.chat else (None if active is None else active.windowTitle())}；"
          f"input.hasFocus={ui.chat.input_has_focus}；抢前台调用={steal}")

    # 结构自证（D-006b 硬约束）：启动显示方法里没有 activateWindow / AttachThreadInput
    show_src = inspect.getsource(ChatWindow.show_visible_without_focus)
    check("ui_bridge_startup_show_source_only_show_raise",
          ".show()" in show_src and ".raise_()" in show_src
          and ".activateWindow(" not in show_src
          and "_win32_force_foreground" not in show_src
          and "SetForegroundWindow(" not in show_src,
          "show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台）")

    # 用户动作路径（托盘「打开聊天窗」= QAction.trigger，同一条信号链）→ 合法聚焦
    ui.tray.chat_action.trigger()
    app.processEvents()
    check("ui_bridge_open_chat_shows_and_focuses",
          ui.chat.isVisible() is True and ui.chat.input_has_focus is True,
          f"visible={ui.chat.isVisible()} inputFocus={ui.chat.input_has_focus}；抢前台调用={steal}")

    sentinel.hide()
    sentinel.deleteLater()


def test_pet_double_click_opens_chat() -> None:
    """D-006：双击桌宠（两次 pet.hit < 450ms）→ 通过总线事件请求打开聊天窗（不改 pet/**）。"""
    from shared import contracts
    from shared.config import ConfigManager
    from shared.loopbridge import Mailbox

    from host.ui.app import UiIntegration

    cfg = ConfigManager()
    box = Mailbox()
    ui = UiIntegration(cfg, box)
    hit = contracts.make("pet.hit", character="mashiro", area="head", x=1.0, y=2.0,
                         button="left")
    asyncio.run(ui._on_message("pet-1", hit))
    first = [e for e in box.drain() if e.get("k") == "open_chat"]
    asyncio.run(ui._on_message("pet-1", hit))            # 第二次命中（间隔远小于 450ms）
    events = [e for e in box.drain() if e.get("k") == "open_chat"]
    check("pet_single_hit_does_not_open_chat", first == [])
    check("pet_double_click_opens_chat",
          len(events) == 1 and events[0].get("reason") == "pet_double_click",
          f"events={events}")


def test_loopbridge_roundtrip() -> None:
    from shared.loopbridge import AsyncLoopThread, Mailbox

    box = Mailbox()
    thread = AsyncLoopThread("ui-test-async")
    thread.start()

    async def produce() -> int:
        box.put({"k": "delta", "text": "流式"})
        await asyncio.sleep(0.01)
        return 7

    try:
        future = thread.submit(produce())
        value = future.result(timeout=5.0)
        drained = box.drain()
        check("loopbridge_async_thread_and_mailbox",
              value == 7 and drained == [{"k": "delta", "text": "流式"}],
              f"value={value} drained={drained}")
    finally:
        thread.stop(timeout=5.0)


# --------------------------------------------------------------------------- #
# task-20（用户 2026-11-23）：聊天窗「部分字缺失」修复 —— 收尾用权威最终文本校正
# --------------------------------------------------------------------------- #
def test_stream_final_text_reconciliation() -> None:
    """流式文本与后处理最终文本不一致时，聊天窗必须逐字等于最终文本（task-20 根因回归）。

    根因（确定性复现，不依赖真机）：brain 流式发的是
    ``postprocess.stream_safe_clean(已收到原文)`` 的**前缀增量**；一旦后到的原文让 clean
    结果**改写已发前缀**（结巴收敛「那、那个」→「那个」，句首填充词「那个……」再被删），
    ``preview.startswith(emitted)`` 恒为 False → 后续 delta 全停发；收尾
    ``final_text.startswith(emitted)`` 也不成立 → 尾量不补。旧行为下聊天窗永久停在
    「那、」；气泡/DB 走 final_text 所以正常 —— 与用户「气泡正常、聊天窗缺字」完全一致。
    修复：``ChatWindow.end_stream(final_text)`` 把该条流式正文整段替换成 final_text。
    """
    from PySide6.QtWidgets import QApplication

    from host.brain import postprocess
    from host.ui.chat import ChatWindow

    _ = QApplication.instance() or QApplication([])
    names = ["仓田真白", "真白"]

    # ① 确定性证据：用真实 postprocess 公开函数复现「流式前缀」≠「最终文本」
    raw_chunks = ["那、", "那个", "……", "你，", "晚上好。"]
    raw = ""
    emitted = ""
    deltas: list[str] = []
    for chunk in raw_chunks:
        raw += chunk
        preview = postprocess.stream_safe_clean(raw, names=names)
        if preview.startswith(emitted):
            delta = preview[len(emitted):]
            if delta:
                deltas.append(delta)
                emitted = preview
    final_text = postprocess.clean_reply(raw, names=names)
    check("stream_prefix_is_monotone_prefix_of_final",
          final_text == "你，晚上好。" and final_text.startswith(emitted)
          and "".join(deltas) == emitted,
          f"deltas={deltas} emitted={emitted!r} final={final_text!r}"
          "（2026-12-07 起 stream_safe_clean 会扣留可能被改写的尾巴："
          "已发内容只增不改，流式前缀必须是终稿前缀）")

    # ② 修复后：同样 deltas + end_stream(final) → 聊天窗逐字等于最终文本、无残片
    win = ChatWindow("仓田真白")
    win.append_user("在吗")
    for delta in deltas:
        win.append_stream_delta(delta)
    win.end_stream(final_text)
    plain = win.history.toPlainText()
    check("chat_stream_reconciled_to_final_text_exact",
          plain.rstrip("\n").endswith("仓田真白：" + final_text) and "那、" not in plain,
          f"history={plain!r:.120}")
    check("chat_user_line_kept_before_reconciled_reply",
          plain.index("你：在吗") < plain.index(f"仓田真白：{final_text}"),
          f"history={plain!r:.120}")

    # ③ 连续多轮（每轮流式残片/最终文本组合不同）→ 无吞字、无旧残片、不留未闭合流
    turns = [
        ("那、", "你，晚上好。"),
        ("嗯、", "嗯……我在听。"),
        ("正常前缀", "正常前缀，这一轮流式与最终一致。"),
        ("我、", "我……今天有点累。"),
    ]
    for index, (stream_prefix, final) in enumerate(turns):
        win.append_user(f"第 {index + 1} 轮用户消息")
        win.append_stream_delta(stream_prefix)          # 只发出残片（复现真机停发场景）
        for i in range(0, max(1, len(final) // 3), 3):
            win.append_stream_delta(final[i:i + 2])
        win.end_stream(final)
    plain = win.history.toPlainText()
    missing = [final for _user, final in turns if final not in plain]
    stale = [prefix for prefix, final in turns if prefix not in final and prefix in plain]
    check("chat_multi_turn_no_char_loss", missing == [] and stale == [],
          f"missing={missing} stale={stale}")
    check("chat_no_stream_left_open", win.streaming is False)

    # ④ 流没开始却给了最终文本 → 补一条完整回复行（不插空「真白：」行）
    win_no_stream = ChatWindow("仓田真白")
    win_no_stream.end_stream("补发的完整回复")
    no_stream_plain = win_no_stream.history.toPlainText()
    check("end_stream_without_active_stream_appends_full_reply",
          "仓田真白：补发的完整回复" in no_stream_plain and not win_no_stream.streaming,
          f"history={no_stream_plain!r:.80}")
    win_no_stream.end_stream()
    check("end_stream_without_stream_and_no_final_is_noop",
          win_no_stream.history.toPlainText() == no_stream_plain)

    # ⑤ 流式纯文本显式字体族（task-20 次要项：原来 QTextCharFormat 只有颜色没字体族）
    fmt = win._fmt("#2b2b2b")
    families = [str(name) for name in (fmt.fontFamilies() or [])]
    check("chat_plain_format_has_explicit_font_family",
          bool(families) and "Microsoft YaHei UI" in families,
          f"fontFamilies={families}")
    win.deleteLater()
    win_no_stream.deleteLater()


def test_turn_done_event_carries_reply() -> None:
    """task-20：turn_done 新增 ``reply`` = 助手权威最终文本；``text`` 仍是用户输入（勿混淆）。"""
    from shared.loopbridge import Mailbox

    from host.integrate import Integration
    from host.ui.app import UiIntegration

    box = Mailbox()
    ui = UiIntegration(ConfigManagerLike(), box)

    async def fake_run_turn(self, text, source="text"):       # noqa: ANN001
        return {"outcome": "ok", "text": "嗯……我在听。", "actions": ["smile"],
                "interrupted": False}

    original = Integration._run_turn
    Integration._run_turn = fake_run_turn
    try:
        asyncio.run(ui._run_turn("你好", "text"))
    finally:
        Integration._run_turn = original
    events = [event for event in box.drain() if event.get("k") == "turn_done"]
    check("turn_done_has_reply_field", len(events) == 1
          and events[0].get("reply") == "嗯……我在听。"
          and events[0].get("text") == "你好",
          f"events={events}")


def test_proactive_echo_emits_turn_done() -> None:
    """task-20：主动台词复用 ``_echo/_echo_end`` 但没有 ``_run_turn`` → 必须补 turn_done 收尾。"""
    from shared.loopbridge import Mailbox

    from host.ui.app import UiIntegration

    box = Mailbox()
    ui = UiIntegration(ConfigManagerLike(), box)
    ui._echo("主动说一句")
    ui._echo_end()
    events = box.drain()
    kinds = [event.get("k") for event in events]
    turn_done = [event for event in events if event.get("k") == "turn_done"]
    check("proactive_echo_emits_turn_done_for_stream_close",
          kinds == ["delta", "delta_end", "turn_done"]
          and bool(turn_done) and turn_done[0].get("reply") == "主动说一句",
          f"events={events}")


# --------------------------------------------------------------------------- #
# task-22（用户 2026-11-23）：语音用户话术显示到聊天窗 + 「新聊天」按钮/清屏
# --------------------------------------------------------------------------- #
def test_voice_user_echo_to_chat_window() -> None:
    """语音 FinalTranscript 的用户话术：后端钩子 ``_echo_user`` → inbox ``user`` → 聊天窗「你：…」。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge, UiIntegration
    from shared.loopbridge import Mailbox

    _ = QApplication.instance() or QApplication([])
    args = SimpleNamespace(ui_selfcheck=False)
    box = Mailbox()
    ui_int = UiIntegration(ConfigManagerLike(), box)
    ui_int._echo_user("小真白，今天好累")
    ui_int._echo_user("   ")                       # 空文本不产生事件
    events = box.drain()
    check("voice_echo_user_puts_inbox_event",
          events == [{"k": "user", "text": "小真白，今天好累"}],
          f"events={events}")
    ui = UiBridge(ConfigManagerLike(), args, integration_factory=lambda c, i: ui_int)
    for event in events:
        ui._dispatch(event)
    text = ui.chat.history.toPlainText()
    check("voice_user_text_visible_in_chat",
          "你：小真白，今天好累" in text, f"history={text!r:.80}")


def test_new_chat_event_clears_history_and_stream_state() -> None:
    """``new_chat`` 事件：清屏 + 「—— 新聊天开始（长期记忆保留）——」+ 流式状态复位。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge, UiIntegration
    from shared.loopbridge import Mailbox

    _ = QApplication.instance() or QApplication([])
    args = SimpleNamespace(ui_selfcheck=False)
    box = Mailbox()
    ui_int = UiIntegration(ConfigManagerLike(), box)
    ui_int._notify_new_chat(42)
    events = box.drain()
    check("notify_new_chat_puts_inbox_event",
          events == [{"k": "new_chat", "conv_id": 42}], f"events={events}")

    ui = UiBridge(ConfigManagerLike(), args, integration_factory=lambda c, i: ui_int)
    ui.chat.append_user("旧消息")
    ui.chat.begin_stream()
    ui.chat.append_stream_delta("旧回复")
    check("new_chat_precondition_streaming", ui.chat.streaming is True)
    for event in events:
        ui._dispatch(event)
    text = ui.chat.history.toPlainText()
    check("new_chat_clears_history", "旧消息" not in text and "旧回复" not in text,
          f"history={text!r:.80}")
    check("new_chat_system_line", "—— 新聊天开始（长期记忆保留）——" in text,
          f"history={text!r:.80}")
    check("new_chat_resets_stream_state", ui.chat.streaming is False,
          f"streaming={ui.chat.streaming}")
    # 清屏后新流式正常开始（不会拼到旧行/旧正文校正区）
    ui._dispatch({"k": "delta", "text": "新一轮回复"})
    ui._dispatch({"k": "turn_done", "outcome": "ok", "actions": [],
                  "interrupted": False, "reply": "新一轮回复"})
    text2 = ui.chat.history.toPlainText()
    check("new_chat_stream_after_clear_ok",
          "仓田真白：新一轮回复" in text2
          and text2.index("新聊天开始") < text2.index("仓田真白：新一轮回复"),
          f"history={text2!r:.120}")


def test_new_chat_button_signal_and_bridge_wiring() -> None:
    """「新聊天」按钮 → ``new_chat_requested`` → ``UiBridge.on_new_chat`` → 提交后端开新会话。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge
    from host.ui.chat import ChatWindow

    _ = QApplication.instance() or QApplication([])

    win = ChatWindow("仓田真白")
    clicks: list[int] = []
    win.new_chat_requested.connect(lambda: clicks.append(1))
    win.new_chat_button.click()
    check("new_chat_button_emits_signal", clicks == [1],
          f"signals={len(clicks)} button={win.new_chat_button.text()!r}")
    check("new_chat_button_label_and_object_name",
          win.new_chat_button.text() == "新聊天"
          and win.new_chat_button.objectName() == "ChatNewChat")
    win.deleteLater()

    class FakeIntegration:
        async def start_new_conversation(self):           # noqa: ANN201
            return {"conv_id": 7}

    fake = FakeIntegration()
    ui = UiBridge(ConfigManagerLike(), SimpleNamespace(ui_selfcheck=False),
                  integration_factory=lambda c, i: fake)
    ui.integration = fake
    ui.loop_thread = SimpleNamespace(running=True)        # 模拟 asyncio 线程已运行
    submitted: list[str] = []
    original = ui._submit_coro

    def _fake_submit(coro, what):                         # 不真跑 asyncio，只记录 + 关协程
        submitted.append(str(what))
        coro.close()

    ui._submit_coro = _fake_submit
    try:
        ui.chat.new_chat_button.click()
    finally:
        ui._submit_coro = original
    check("new_chat_button_submits_backend_call",
          submitted == ["new_conversation"], f"submitted={submitted}")


def test_text_input_not_duplicated_by_voice_branch() -> None:
    """文本框输入自己 ``append_user``；新增的 ``user`` 事件只服务语音路径，不能重复显示。"""
    from PySide6.QtWidgets import QApplication

    from host.ui.app import UiBridge

    _ = QApplication.instance() or QApplication([])
    ui = UiBridge(ConfigManagerLike(), SimpleNamespace(ui_selfcheck=False),
                  integration_factory=lambda c, i: object())
    ui.chat.submit_text("键盘消息")
    text = ui.chat.history.toPlainText()
    check("text_input_user_line_once", text.count("你：键盘消息") == 1,
          f"history={text!r:.80}")
    ui._dispatch({"k": "user", "text": "语音消息"})
    text2 = ui.chat.history.toPlainText()
    check("voice_event_adds_its_own_user_line",
          text2.count("你：键盘消息") == 1 and text2.count("你：语音消息") == 1,
          f"history={text2!r:.120}")


def test_theme_switching_and_tooltips() -> None:
    """E 类主题切换（dark/system）与聊天窗按钮 tooltip 清理自证（offscreen，自动恢复 light）。"""
    import types

    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication

    import host.ui.theme as theme_mod
    from host.ui.chat import ChatWindow
    from host.ui.console import ConsoleWindow
    from host.ui.memory import MemoryWindow
    from host.ui.tokens import DARK, LIGHT

    app = QApplication.instance() or QApplication([])

    class _FakeCfg:
        def __init__(self, theme: str) -> None:
            self.theme = theme

        def get(self, key: str, default=None):
            return self.theme if key == "ui.theme" else default

    chat = ChatWindow("仓田真白")
    memory = MemoryWindow("仓田真白")
    console = ConsoleWindow({})
    try:
        check("chat_nav_tooltips_not_placeholder",
              "视觉占位" not in chat.memory_button.toolTip()
              and "视觉占位" not in chat.settings_button.toolTip(),
              f"memory={chat.memory_button.toolTip()!r} settings={chat.settings_button.toolTip()!r}")

        # 1. system 主题检测：Windows AppsUseLightTheme 0→dark / 1→light / 缺失→light
        old_platform = theme_mod.sys.platform
        old_winreg = sys.modules.get("winreg")
        try:
            theme_mod.sys.platform = "win32"

            def _fake_winreg(val: int | None):
                class _Key:
                    def __enter__(self):
                        return self

                    def __exit__(self, *_a):
                        return False

                mod = types.ModuleType("winreg")
                mod.HKEY_CURRENT_USER = object()

                def _open(_root, _subkey):
                    if val is None:
                        raise FileNotFoundError("missing")
                    return _Key()

                def _query(_k, _name):
                    return (val, 4)

                mod.OpenKey = _open
                mod.QueryValueEx = _query
                return mod

            sys.modules["winreg"] = _fake_winreg(0)
            check("system_theme_registry_0_is_dark",
                  theme_mod.detect_system_theme() == "dark"
                  and theme_mod.resolve_theme(_FakeCfg("system")) == "dark",
                  "AppsUseLightTheme=0 → dark")

            sys.modules["winreg"] = _fake_winreg(1)
            check("system_theme_registry_1_is_light",
                  theme_mod.detect_system_theme() == "light"
                  and theme_mod.resolve_theme(_FakeCfg("system")) == "light",
                  "AppsUseLightTheme=1 → light")

            sys.modules["winreg"] = _fake_winreg(None)
            check("system_theme_missing_key_falls_back_light",
                  theme_mod.detect_system_theme() == "light",
                  "缺失键安全回落 light")

            # 2. 切到 dark（经 system + AppsUseLightTheme=0）：三窗口调色板动态跟随 DARK
            sys.modules["winreg"] = _fake_winreg(0)
            actual = theme_mod.apply_theme(app, _FakeCfg("system"))
            app.processEvents()
            check("apply_theme_system_dark_refreshes_windows",
                  actual == "dark"
                  and chat.history.palette().color(QPalette.ColorRole.Base).name().lower()
                  == DARK["card"].lower()
                  and chat.input.palette().color(QPalette.ColorRole.Text).name().lower()
                  == DARK["foreground"].lower()
                  and memory.palette().color(QPalette.ColorRole.Window).name().lower()
                  == DARK["background"].lower()
                  and memory.affection_bar.palette().color(QPalette.ColorRole.Highlight).name().lower()
                  == DARK["primary"].lower()
                  and console.palette().color(QPalette.ColorRole.Window).name().lower()
                  == DARK["background"].lower(),
                  "Chat / Memory / Console 动态切到 DARK")

            # 3. 切回 light：三窗口恢复 LIGHT
            back = theme_mod.apply_theme(app, _FakeCfg("light"))
            app.processEvents()
            check("apply_theme_back_to_light_restores_windows",
                  back == "light"
                  and chat.history.palette().color(QPalette.ColorRole.Base).name().lower()
                  == LIGHT["card"].lower()
                  and memory.palette().color(QPalette.ColorRole.Window).name().lower()
                  == LIGHT["background"].lower()
                  and console.palette().color(QPalette.ColorRole.Window).name().lower()
                  == LIGHT["background"].lower(),
                  "切回 light 后三窗口恢复 LIGHT")
        finally:
            theme_mod.sys.platform = old_platform
            if old_winreg is None:
                sys.modules.pop("winreg", None)
            else:
                sys.modules["winreg"] = old_winreg
            theme_mod.apply_theme(app, _FakeCfg("light"))
    finally:
        chat.deleteLater()
        memory.deleteLater()
        console.deleteLater()
        app.processEvents()


def main() -> int:
    print("S6 UI self-check（offscreen Qt + 无网络）")
    print("=" * 64)
    test_chat_window()
    test_tray_controller()
    test_tray_icon_multi_size_and_diagnostics()
    test_mute_runtime_override()
    test_player_null_sink_when_muted()
    test_ui_bridge_event_pump()
    test_composer_is_textedit_with_key_rules()
    test_composer_ime_second_judgment()
    test_ime_stale_time_window()
    test_dark_mode_chat_colors()
    test_theme_switching_and_tooltips()
    test_run_startup_visible_and_clean_exit()
    test_startup_show_path_only_show_and_raise()
    test_pet_double_click_opens_chat()
    test_loopbridge_roundtrip()
    test_stream_final_text_reconciliation()
    test_turn_done_event_carries_reply()
    test_proactive_echo_emits_turn_done()
    test_voice_user_echo_to_chat_window()
    test_new_chat_event_clears_history_and_stream_state()
    test_new_chat_button_signal_and_bridge_wiring()
    test_text_input_not_duplicated_by_voice_branch()
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 64)
    if passed == total:
        print(f"ui tests: ALL PASS（{total} 项）")
        return 0
    failed = [n for ok, n, _d in _RESULTS if not ok]
    print(f"ui tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
