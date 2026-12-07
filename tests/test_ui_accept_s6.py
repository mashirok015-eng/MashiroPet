# -*- coding: utf-8 -*-
"""S6「界面/集成」验收边界测试（task-7）：**只读断言 + offscreen**，不改任何产品代码。

覆盖 task-7 的三条边界核查（对应 ``docs/acceptance-ui.md`` / ``docs/progress-S6-accept.md``）：

A. **host 分发 ``pet.menu``**：契约 v3 校验 → 非法丢弃不断连 → ``_on_pet_menu`` 钩子 →
   ``UiIntegration`` 投 ``inbox`` → ``UiBridge._dispatch`` 开窗（open_chat / open_memory）；
   「双击桌宠开窗」= 两次 ``pet.hit`` <450ms → ``inbox open_chat(reason=pet_double_click)``。
B. **UiBridge 线程模型**：Qt 主线程（chat/tray/memory/settings）**不 import sqlite3、不 ``await``**；
   记忆查询/写入/审计全部是 asyncio 侧 async 方法、Qt 线程只 ``_submit_coro`` + 收 inbox dict；
   ``_dispatch`` 的 memory_* 分支只把 dict 交给窗口 ``apply_*``（Qt 线程不碰 DB）。
C. **窗口前台语义**：启动路径只 ``show/raise_``（不 activateWindow / 不 AttachThreadInput）；
   **用户动作路径**（托盘「打开聊天窗」/双击桌宠/pet.menu）才 ``prepare_user_action_show`` +
   ``_focus_chat``；记忆库窗首次打开 ``activate=True`` + ``_bring_to_front``（已打开也强制前置）。
D. **聊天窗与气泡文本一致性**：同一回合的「权威最终文本」= 气泡终稿 replace = 聊天窗校正文本
   （结巴收敛残片不残留）；气泡 TTL 与语音同步（SpeakStart 30000ms / SpeakEnd 1200ms）默认值。
E. **入口/退出/单实例**：右键菜单 5 项（+ 服装子菜单 / 窗口置顶）、托盘 6 项（设置…/记忆库…）、
   run.cmd 单实例守卫、退出干净链路 ``_request_stop → run 结束 → Qt 退出``。
F. **设置窗当前口径**：v1 只产草稿 payload，**本窗不写 config.json**（缩放/置顶/语音的持久化
   不在设置窗，见 ``docs/acceptance-ui.md`` §设置）。

不启动总线 / pet 子进程 / GSV / TTS / 真麦；不碰真实 ``data/mashiro.db`` 与 ``config.json``；
Qt 全部 offscreen（不弹真窗）。跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_ui_accept_s6.py
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

# Qt 必须在 import PySide6 之前设 offscreen（与 test_ui_s6 / test_memory_ui_s4m 同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                                    # noqa: E402
from shared.contracts import Msg                                # noqa: E402
from shared.loopbridge import Mailbox                           # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class ConfigManagerLike:
    """UiBridge / Integration 单测只需要 ``get()``（不读真实 config.json）。"""

    def __init__(self, overrides: dict | None = None) -> None:
        self._overrides = dict(overrides or {})
        self.writes: list[tuple[str, object]] = []

    def get(self, key: str, default=None):
        return self._overrides.get(key, default)

    def set(self, key: str, value, **_kwargs) -> None:            # 只为断言「没有写盘」
        self.writes.append((key, value))


def _source(rel: str) -> str:
    return (APP_ROOT / rel).read_text(encoding="utf-8")


def _code_only(fn: Any) -> str:
    """取函数源码并剥掉 docstring（文档里会提到 activateWindow 等词，不能当实现证据）。"""
    return re.sub(r'\"\"\".*?\"\"\"', "", inspect.getsource(fn), flags=re.S)


def _make_bridge(integration: Any = None):
    from host.ui.app import UiBridge

    return UiBridge(
        ConfigManagerLike(), SimpleNamespace(ui_selfcheck=False),
        integration_factory=lambda _cfg, _inbox: integration if integration is not None else object(),
    )


# --------------------------------------------------------------------------- #
# A. host 分发 pet.menu（契约 v3）
# --------------------------------------------------------------------------- #
def test_pet_menu_contract() -> None:
    """契约 v3：``pet.menu`` 是显式命令，合法值只有 open_chat/open_memory。"""
    check("protocol_version_is_3", int(contracts.PROTOCOL_VERSION) == 3,
          f"PROTOCOL_VERSION={contracts.PROTOCOL_VERSION}")
    check("pet_menu_actions_enum", contracts.PET_MENU_ACTIONS == ("open_chat", "open_memory"),
          f"actions={contracts.PET_MENU_ACTIONS}")
    ok = True
    for action in contracts.PET_MENU_ACTIONS:
        env = contracts.pet_menu(action)
        ok = ok and env.type == Msg.PET_MENU and env.payload.get("action") == action
        ok = ok and contracts.validate(env) == []
    check("pet_menu_builder_and_validate_ok", ok, "两种合法 action 均通过 validate")
    try:
        contracts.pet_menu("reboot")
        rejected = False
    except Exception:                                              # noqa: BLE001
        rejected = True
    check("pet_menu_builder_rejects_unknown", rejected, "contracts.pet_menu('reboot') 抛错")

    bad_enum = contracts.make(Msg.PET_MENU, action="reboot")
    check("validate_rejects_unknown_action", bool(contracts.validate(bad_enum)),
          f"problems={contracts.validate(bad_enum)}")
    missing = contracts.make(Msg.PET_MENU)
    check("validate_rejects_missing_action", bool(contracts.validate(missing)),
          f"problems={contracts.validate(missing)}")


def test_integration_dispatches_pet_menu() -> None:
    """``Integration._on_message(PET_MENU)``：validate 过关 → ``_on_pet_menu(action)``；
    非法 payload **只丢弃不断连**（docs/contracts.md §4）。"""
    from host.integrate import Integration

    inst = Integration.__new__(Integration)
    seen: list[str] = []
    inst._on_pet_menu = seen.append                              # 实例属性覆盖钩子
    for action in ("open_chat", "open_memory"):
        asyncio.run(inst._on_message("pet-1", contracts.pet_menu(action)))
    check("integration_pet_menu_dispatched", seen == ["open_chat", "open_memory"],
          f"actions={seen}")

    inst2 = Integration.__new__(Integration)
    seen2: list[str] = []
    inst2._on_pet_menu = seen2.append
    asyncio.run(inst2._on_message("pet-1", contracts.make(Msg.PET_MENU, action="reboot")))
    asyncio.run(inst2._on_message("pet-1", contracts.make(Msg.PET_MENU)))
    check("integration_invalid_pet_menu_dropped", seen2 == [],
          "非法/缺 action 的 pet.menu 不调用钩子、不抛异常（不断连）")

    src = _source("host/integrate.py")
    check("integrate_pet_menu_source_wiring",
          "elif mtype == Msg.PET_MENU:" in src and "problems = contracts.validate(env)" in src
          and "self._on_pet_menu(action)" in src,
          "integrate.py：PET_MENU → validate → 非法 return → _on_pet_menu")


def test_uiintegration_pet_menu_to_inbox() -> None:
    """``UiIntegration._on_pet_menu`` → ``inbox`` dict（Qt 线程只收事件，不直接开窗）。"""
    from host.ui.app import UiIntegration

    ui = UiIntegration.__new__(UiIntegration)
    ui.inbox = Mailbox(64)
    ui._on_pet_menu("open_chat")
    ui._on_pet_menu("open_memory")
    ui._on_pet_menu("explode")                                  # 双保险：未知 action 丢弃
    events = ui.inbox.drain()
    check("uiintegration_pet_menu_to_inbox",
          events == [{"k": "open_chat", "reason": "pet_menu"},
                     {"k": "open_memory", "reason": "pet_menu"}],
          f"events={events}")
    src = _source("host/ui/app.py")
    check("uibridge_dispatch_open_memory_branch",
          'elif kind == "open_memory":' in src and "self.open_memory()" in src,
          "app.py：inbox open_memory → UiBridge.open_memory（与托盘入口同一单例）")
    check("uibridge_dispatch_open_chat_branch",
          'elif kind == "open_chat":' in src and "self.on_open_chat(" in src,
          "app.py：inbox open_chat → on_open_chat（用户动作路径）")


def test_pet_menu_dispatch_opens_windows_runtime() -> None:
    """行为级：``_dispatch(open_memory/open_chat)`` 分别走开窗/聚焦（离屏，不弹真窗）。"""
    _app()
    ui = _make_bridge()
    opened: list[int] = []
    chats: list[str] = []
    ui.open_memory = lambda: opened.append(1)                    # noqa: E731
    ui.on_open_chat = lambda reason="": chats.append(str(reason))  # noqa: E731
    try:
        ui._dispatch({"k": "open_memory", "reason": "pet_menu"})
        ui._dispatch({"k": "open_chat", "reason": "pet_menu"})
        ui._dispatch({"k": "open_chat", "reason": "pet_double_click"})
        check("dispatch_open_memory_calls_open_memory", opened == [1], f"opened={opened}")
        check("dispatch_open_chat_carries_reason", chats == ["pet_menu", "双击桌宠"],
              f"reasons={chats}")
    finally:
        ui.chat.hide()


def test_double_click_pet_opens_chat() -> None:
    """双击桌宠 = 两次 ``pet.hit`` < 450ms（旧路径保留一版兼容）→ inbox open_chat。"""
    from host.ui.app import UiIntegration

    def _hit() -> Any:
        return contracts.make(Msg.PET_HIT, character="mashiro", area="head", x=10, y=20,
                              button="left")

    ui = UiIntegration.__new__(UiIntegration)
    ui.inbox = Mailbox(64)
    ui._last_pet_hit = 0.0
    asyncio.run(ui._on_message("pet-1", _hit()))
    check("single_pet_hit_does_not_open_chat", ui.inbox.drain() == [],
          "单次 pet.hit 不开聊天窗（留给单击反应）")
    asyncio.run(ui._on_message("pet-1", _hit()))
    events = ui.inbox.drain()
    check("double_pet_hit_opens_chat",
          events == [{"k": "open_chat", "reason": "pet_double_click"}],
          f"events={events}")
    src = _source("host/ui/app.py")
    check("double_click_source_wiring",
          '{"k": "open_chat", "reason": "pet_double_click"}' in src and "(now - last) < 0.45" in src,
          "app.py：<450ms 两次 pet.hit → inbox open_chat(pet_double_click)")


# --------------------------------------------------------------------------- #
# B. UiBridge 线程模型（Qt 线程不碰 asyncio / DB）
# --------------------------------------------------------------------------- #
def test_qt_modules_do_not_touch_db_or_await() -> None:
    """Qt 控件模块（chat/tray/memory/settings）不 import sqlite3、不写 ``await``。"""
    for rel in ("host/ui/chat.py", "host/ui/tray.py", "host/ui/memory.py",
                "host/ui/settings.py"):
        src = _source(rel)
        no_db = ("import sqlite3" not in src) and ("sqlite3.connect" not in src)
        check(f"{Path(rel).name}_no_sqlite", no_db, "Qt 控件模块不接触 SQLite")
        has_await_stmt = any(line.lstrip().startswith("await ")
                             for line in src.splitlines())
        check(f"{Path(rel).name}_no_await_stmt", not has_await_stmt,
              "Qt 主线程模块没有 await 语句（不跑协程）")
    check("ui_app_no_sqlite", "import sqlite3" not in _source("host/ui/app.py"),
          "app.py 不直接 import sqlite3")


def test_memory_queries_go_through_asyncio() -> None:
    """记忆查询/写入/审计：UiIntegration 是 async 方法，UiBridge 只 ``_submit_coro``。"""
    from host.ui.app import UiBridge, UiIntegration

    for name in ("memory_snapshot", "memory_query", "memory_detail", "memory_write",
                 "memory_audit"):
        fn = getattr(UiIntegration, name, None)
        check(f"uiintegration_{name}_is_async",
              fn is not None and inspect.iscoroutinefunction(fn),
              "asyncio 线程上的 async 包装（唯一碰 DB 的线程）")
    app = inspect.getsource(UiBridge)
    submits = [
        "_submit_coro(\n            self.integration.memory_snapshot",
        "_submit_coro(\n            self.integration.memory_query",
        "_submit_coro(\n            self.integration.memory_detail",
        "_submit_coro(\n            self.integration.memory_write",
        "_submit_coro(\n            self.integration.memory_audit",
    ]
    check("uibridge_memory_calls_via_submit_coro", all(item in app for item in submits),
          "五类记忆请求全部 _submit_coro（Qt 线程不阻塞）")
    check("uibridge_memory_write_comment_no_db",
          "Qt 线程只投递" in app or "Qt 线程不碰 DB" in app,
          "app.py 注释/语义：Qt 线程只投递，不碰 DB")


def test_dispatch_memory_events_no_db() -> None:
    """``_dispatch`` 的 memory_* 分支只把 dict 交给窗口 apply_*（无 DB、无 asyncio）。"""
    _app()
    ui = _make_bridge()

    class FakeDialog:
        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []

        def apply_snapshot(self, data): self.calls.append(("snapshot", data))
        def apply_query(self, data): self.calls.append(("query", data))
        def apply_detail(self, data): self.calls.append(("detail", data))
        def apply_write_result(self, data): self.calls.append(("write", data))
        def apply_audit(self, data): self.calls.append(("audit", data))

    dlg = FakeDialog()
    ui._memory_dialog = dlg
    ui._memory_last_snapshot_req = "snap-9"
    ui._memory_last_query_req = "query-9"
    ui._memory_last_detail_req = "detail-9"
    ui._memory_last_write_req = "write-9"
    ui._memory_last_audit_req = "audit-9"
    try:
        ui._dispatch({"k": "memory_snapshot", "req_id": "snap-8", "data": {"status": "stale"}})
        ui._dispatch({"k": "memory_snapshot", "req_id": "snap-9", "data": {"status": "ok"}})
        ui._dispatch({"k": "memory_query", "req_id": "query-9", "data": {"status": "ok"}})
        ui._dispatch({"k": "memory_detail", "req_id": "detail-9", "data": {"status": "ok"}})
        ui._dispatch({"k": "memory_write", "req_id": "write-9", "data": {"status": "ok"}})
        ui._dispatch({"k": "memory_audit", "req_id": "audit-9", "data": {"status": "ok"}})
        kinds = [k for k, _ in dlg.calls]
        check("dispatch_memory_events_applied", kinds == ["snapshot", "query", "detail",
                                                          "write", "audit"],
              f"applied={kinds}（过期 req 丢弃）")
        check("dispatch_stale_result_dropped", dlg.calls[0][1] == {"status": "ok"},
              "req_id 不匹配的旧结果不覆盖新结果")
    finally:
        print("  ·   (memory 查询/写入全部经 asyncio 线程，Qt 只收 dict；本测试不碰真库)")


def test_qt_thread_only_submits_coros() -> None:
    """聊天窗回车 / 新聊天按钮：Qt 侧只 ``_submit_coro``，不直接调 asyncio 业务。"""
    _app()
    ui = _make_bridge()
    submitted: list[str] = []

    class FakeIntegration:
        @property
        def is_ui_ready(self) -> bool:
            return True

        async def _submit(self, *_a, **_k):
            return ""

        async def start_new_conversation(self):
            return {"conv_id": 1}

    ui.integration = FakeIntegration()
    ui.loop_thread = SimpleNamespace(running=True)              # 模拟 asyncio 线程已运行
    original = ui._submit_coro

    def _fake_submit(coro, what):                                # 只记录 + 关协程
        submitted.append(str(what))
        coro.close()

    ui._submit_coro = _fake_submit
    try:
        ui.on_user_text("你好")
        ui.on_new_chat()
    finally:
        ui._submit_coro = original
    check("qt_thread_submits_without_await",
          submitted == ["submit_user_text", "new_conversation"],
          f"submitted={submitted}（Qt 线程 0 await）")


# --------------------------------------------------------------------------- #
# C. 窗口前台语义：启动不抢、用户动作前置
# --------------------------------------------------------------------------- #
def test_startup_visible_but_does_not_steal_foreground() -> None:
    _app()
    ui = _make_bridge()
    steal: list[str] = []
    ui.chat.activateWindow = lambda: steal.append("activateWindow")
    ui._win32_force_foreground = lambda *_a, **_k: (steal.append("AttachThreadInput"), False)[1]
    ui._log_chat_exstyle = lambda: None
    try:
        ui._show_chat_at_startup()
        check("startup_chat_visible", ui.chat.isVisible() is True,
              f"visible={ui.chat.isVisible()}")
        check("startup_no_foreground_steal", steal == [] and ui.chat.input_has_focus is False,
              f"抢前台调用={steal} inputFocus={ui.chat.input_has_focus}")
    finally:
        ui.chat.hide()
    src = _code_only(ui._show_chat_at_startup)
    show_src = _code_only(type(ui.chat).show_visible_without_focus)
    check("startup_path_source_clean",
          "show_visible_without_focus" in src
          and "activateWindow" not in show_src
          and "SetForegroundWindow" not in show_src
          and "_win32_force_foreground" not in show_src,
          "启动路径只 show/raise_，不会调 activateWindow/AttachThreadInput")


def test_user_action_path_brings_chat_to_front() -> None:
    _app()
    ui = _make_bridge()
    steal: list[str] = []
    ui.chat.activateWindow = lambda: steal.append("activateWindow")
    ui._win32_force_foreground = lambda *_a, **_k: (steal.append("AttachThreadInput"), False)[1]
    ui._log_chat_exstyle = lambda: None
    try:
        ui.tray.chat_action.trigger()                             # = 用户点托盘「打开聊天窗」
        _app().processEvents()
        check("user_action_focuses_chat",
              ui.chat.isVisible() is True and "activateWindow" in steal,
              f"visible={ui.chat.isVisible()} steal={steal}")
    finally:
        ui.chat.hide()
    app_src = _source("host/ui/app.py")
    check("user_action_path_source",
          "self.chat.prepare_user_action_show()" in app_src
          and "self._focus_chat(reason)" in app_src,
          "on_open_chat：用户动作 → prepare_user_action_show + _focus_chat")


def test_memory_window_user_action_bring_to_front() -> None:
    """记忆库窗：首次打开 activate=True + _bring_to_front；已打开 → 刷新并强制前置（不重复创建）。"""
    _app()
    ui = _make_bridge()
    brought: list[str] = []
    ui._bring_to_front = lambda win, reason: brought.append(str(reason))  # noqa: E731
    try:
        ui.open_memory()
        first = ui._memory_dialog
        check("memory_window_opened_on_user_action", first is not None,
              f"dialog={type(first).__name__ if first is not None else None}")
        ui.open_memory()
        check("memory_window_singleton", ui._memory_dialog is first,
              "第二次打开复用同一窗口（不重复创建）")
        check("memory_window_bring_to_front_both_times",
              len(brought) == 2 and "记忆库（首次打开）" in brought[0]
              and "记忆库（已打开）" in brought[1],
              f"reasons={brought}")
    finally:
        if ui._memory_dialog is not None:
            ui._memory_dialog.hide()
    app_src = _source("host/ui/app.py")
    check("memory_window_activate_true_source",
          "activate=True)" in app_src and "def _win32_force_foreground(self, hwnd: int | None = None)"
          in app_src,
          "open_memory_window(activate=True) + win32 前台补偿可指定记忆窗 hwnd")


# --------------------------------------------------------------------------- #
# D. 聊天窗 ↔ 气泡文本一致性 + 气泡 TTL 同步
# --------------------------------------------------------------------------- #
class _FakeBrain:
    """最小假 brain：流式发结巴残片，最终给权威文本（覆盖 task-20 缺字场景）。"""

    def __init__(self, chunks: list[str], final: str) -> None:
        self._chunks = list(chunks)
        self._final = final

    async def handle_turn(self, _turn):
        from host.brain.types import AssistantDelta

        for chunk in self._chunks:
            yield AssistantDelta(kind="text", text=chunk)
        yield AssistantDelta(kind="done", data={
            "outcome": "ok", "text": self._final, "actions": [], "emotion": {},
            "usage": {}, "first_text_ms": 1, "latency_ms": 2,
        })

    def bubble_envelope(self, text, *, trace="", ttl_ms=6000, mode="replace"):
        return contracts.pet_bubble("mashiro", str(text), ttl_ms=int(ttl_ms),
                                    mode=str(mode), trace=trace)

    def emotion_envelope(self, *_a, **_k):
        return None


class _TurnCaptureUI:
    """UiIntegration 的最小可控实例：捕获 pet.* 出站，其他同步逻辑用真实现。"""

    @staticmethod
    def build(chunks: list[str], final: str):
        from host.ui.app import UiIntegration

        class _UI(UiIntegration):
            def __init__(self) -> None:
                self.inbox = Mailbox(256)
                self._echo_buf = []
                self._in_run_turn = False
                self._turn_seq = 0
                self._active_trace = ""
                self._abort_requested = False
                self._speak_end_interrupted = False
                self.character = "mashiro"
                self.cfg = ConfigManagerLike({"ui.bubble_ttl_ms": 6000})
                self.brain = _FakeBrain(chunks, final)
                self.sent: list[Any] = []

            async def _send_pet(self, env, *, quiet: bool = False) -> int:   # noqa: ARG002
                self.sent.append(env)
                return 1

            def _voice_expected(self) -> bool:
                return False

            async def _speak_or_skip(self, *_a, **_k) -> int:
                return 0

            def _schedule_voiceless_idle(self, _n: int) -> None:
                return None

        return _UI()


def test_chat_and_bubble_share_authoritative_text() -> None:
    """同一回合：气泡终稿 replace 文本 == turn_done.reply == 聊天窗最终显示（残片被校正）。"""
    _app()
    from host.ui.chat import ChatWindow

    residue = "那、"                                           # 结巴收敛后会被后处理删掉的残片
    final = "那个……你，已经快一点了。今天也辛苦你了。"
    ui = _TurnCaptureUI.build([residue], final)
    result = asyncio.run(ui._run_turn("今天好累"))
    events = ui.inbox.drain()
    turn_done = [e for e in events if e.get("k") == "turn_done"]
    bubbles = [e for e in ui.sent if e.type == Msg.PET_BUBBLE]
    replace_bubbles = [e for e in bubbles if (e.payload or {}).get("mode") == "replace"]
    append_bubbles = [e for e in bubbles if (e.payload or {}).get("mode") == "append"]
    check("run_turn_returns_final", str(result.get("text") or "") == final,
          f"result.text={str(result.get('text'))[:20]!r}")
    check("turn_done_carries_reply",
          len(turn_done) == 1 and turn_done[0].get("reply") == final,
          f"turn_done.reply={str(turn_done[0].get('reply'))[:20]!r}"
          if turn_done else "无 turn_done")
    check("bubble_final_is_authoritative",
          len(replace_bubbles) == 1
          and (replace_bubbles[0].payload or {}).get("text") == final,
          f"replace={len(replace_bubbles)} append={len(append_bubbles)}"
          f"（无语音回合：流式 append + 收尾 replace 各一条）")

    win = ChatWindow("仓田真白")
    try:
        win.submit_text("今天好累")                            # 用户行（蓝字）
        for event in events:                                   # 按 UiBridge._dispatch 顺序喂
            if event.get("k") == "delta":
                win.append_stream_delta(str(event.get("text") or ""))
            elif event.get("k") == "turn_done":
                win.end_stream(str(event.get("reply") or ""))
        text = win.history.toPlainText()
        check("chat_window_shows_authoritative_text", final in text,
              f"history={text!r:.60}")
        check("chat_window_residue_corrected", residue not in text,
              f"残片 {residue!r} 已被最终文本整段替换")
        check("chat_and_bubble_text_identical",
              final in text
              and (replace_bubbles[0].payload or {}).get("text") == final,
              "聊天窗文本 == 气泡终稿文本（同源 done['text']）")
    finally:
        win.deleteLater()
        _app().processEvents()


def test_bubble_ttl_sync_defaults() -> None:
    """气泡 TTL 与语音同步：默认 6000ms（无语音）/ 30000ms（朗读中）/ 1200ms（说完淡出）。"""
    from shared.config import DEFAULTS

    ui_cfg = DEFAULTS.get("ui") or {}
    check("default_bubble_ttl", int(ui_cfg.get("bubble_ttl_ms", 0)) == 6000,
          f"ui.bubble_ttl_ms={ui_cfg.get('bubble_ttl_ms')}")
    check("default_bubble_sync_ttl", int(ui_cfg.get("bubble_sync_ttl_ms", 0)) == 30000,
          f"ui.bubble_sync_ttl_ms={ui_cfg.get('bubble_sync_ttl_ms')}")

    from host.ui.app import UiIntegration

    ui = UiIntegration.__new__(UiIntegration)
    ui.cfg = ConfigManagerLike({})
    check("helper_sync_ttl_default", ui._bubble_sync_ttl() == 30000,
          f"_bubble_sync_ttl()={ui._bubble_sync_ttl()}")
    check("helper_after_speech_ttl_default", ui._bubble_after_speech_ms() == 1200,
          f"_bubble_after_speech_ms()={ui._bubble_after_speech_ms()}")
    check("helper_bubble_ttl_default", ui._bubble_ttl() == 6000,
          f"_bubble_ttl()={ui._bubble_ttl()}")

    src = _source("host/integrate.py")
    check("bubble_sync_source_wiring",
          "bubble_ttl = self._bubble_sync_ttl()" in src
          and "self._bubble_after_speech_ms()" in src
          and "[bubble] 与语音同步出气泡（SpeakStart）" in src
          and "[bubble] 语音结束 → 气泡收尾 replace" in src,
          "integrate.py：SpeakStart 同步 30000ms / SpeakEnd 同文本 1200ms 收尾")
    check("bubble_no_focus_take_source",
          "WindowDoesNotAcceptFocus" in _source("pet/bubble.py")
          and "WA_ShowWithoutActivating" in _source("pet/bubble.py"),
          "pet/bubble.py：气泡不抢焦点；拖动/双击复位在 pet 侧实现")


# --------------------------------------------------------------------------- #
# E. 入口 / 退出 / 单实例
# --------------------------------------------------------------------------- #
def test_pet_context_menu_items() -> None:
    """右键菜单：D-060 的 5 项 + task-37 服装子菜单 + task-38 窗口置顶（源码口径）。"""
    src = _source("pet/window.py")
    required = ["隐藏宠物", "打开聊天窗", "记忆库…", "退出（结束宠物进程）",
                "缩放重置为 100%", "窗口置顶"]
    missing = [item for item in required if item not in src]
    check("pet_context_menu_5_core_items", not missing, f"缺失={missing}")
    check("pet_context_menu_costume_submenu", 'menu.addMenu("服装")' in src,
          "服装子菜单（有服装目录时才出现）")
    check("pet_menu_memory_explicit_command",
          'self._send_menu_command("open_memory")' in src
          and 'self._send_menu_command("open_chat")' in src,
          "右键两项走契约 v3 pet.menu 显式命令（不合成 hit）")


def test_tray_entries() -> None:
    """托盘入口：打开聊天窗 / 设置… / 记忆库… / 静音 / 显示宠物 / 退出（opener 注入式）。"""
    _app()
    from host.ui.tray import TrayController

    calls: list[str] = []
    tray = TrayController(
        muted=False,
        settings_opener=lambda: calls.append("settings"),
        memory_opener=lambda: calls.append("memory"),
    )
    labels = [a.text() for a in tray.menu.actions() if a.text()]
    check("tray_entries_exact",
          labels == ["显示宠物", "打开聊天窗", "设置…", "记忆库…",
                     "静音（口型照发、不写声卡）", "退出"],
          f"labels={labels}")
    tray.settings_action.trigger()
    tray.memory_action.trigger()
    check("tray_openers_called", calls == ["settings", "memory"], f"calls={calls}")
    app_src = _source("host/ui/app.py")
    check("uibridge_wires_tray_entries",
          "memory_opener=self.open_memory" in app_src
          and "settings_opener=self.open_settings" in app_src,
          "UiBridge 注入设置窗/记忆库窗 opener（UiBridge 单例）")


def test_single_instance_guard_and_clean_quit() -> None:
    """run.cmd 单实例守卫 + 退出干净链路（pet.user_quit → host 同步退出 → Qt 退出）。"""
    run_cmd = _source("run.cmd")
    check("run_cmd_single_instance_guard",
          "single instance guard" in run_cmd
          and "'pet.main.py'" in run_cmd
          and "another MashiroPet instance is ALREADY running" in run_cmd
          and "exit /b 2" in run_cmd,
          "run.cmd：检测到已运行的 pet.main.py → 提示并退出（不叠两个桌宠窗口）")

    integrate_src = _source("host/integrate.py")
    check("pet_user_quit_sync_exit_source",
          'code == "user_quit" and fatal' in integrate_src
          and "_request_stop(" in integrate_src,
          "集成层：pet 右键「退出」（user_quit+fatal）→ host 同步优雅退出")
    app_src = _source("host/ui/app.py")
    check("ui_quit_path_source",
          'self.loop_thread.call_threadsafe(self.integration._request_stop, "UI 托盘退出")' in app_src
          and "QUIT_TIMEOUT_S" in app_src and "loop_thread.stop(timeout=5.0)" in app_src,
          "托盘「退出」→ _request_stop → 等 run_future → 停 asyncio 线程（有超时）")
    check("integrate_quit_regression_exists",
          (APP_ROOT / "tests" / "test_integrate_quit.py").exists(),
          "test_integrate_quit.py 覆盖 user_quit 分支（回归见 progress-S6-accept.md）")


# --------------------------------------------------------------------------- #
# F. 设置窗口径（v1.1.0 P0：设置窗产 payload，UiBridge 事务落盘）
# --------------------------------------------------------------------------- #
def test_settings_persisted_via_bridge() -> None:
    """设置窗自身不写盘；``UiBridge.on_settings_saved`` 用 ConfigManager 事务落盘。"""
    settings_src = _source("host/ui/settings.py")
    check("settings_module_still_draft_only",
          "本模块从不写 config.json" in settings_src
          and "def save(self) -> bool" in settings_src,
          "settings.py：保存只调 on_save 回调（模块自身不写配置文件）")
    from host.ui.app import UiBridge

    saved_src = inspect.getsource(UiBridge.on_settings_saved)
    check("settings_saved_persists_via_config_manager",
          "persist_changed_settings" in saved_src
          and "changed" in saved_src and "needs_restart" in saved_src,
          "UiBridge.on_settings_saved 事务写盘 + needs_restart 提示（不再只记 payload）")
    check("settings_saved_chat_feedback",
          "设置已保存（" in saved_src and "settings.saved" in saved_src,
          "写入成功 → 聊天窗「设置已保存（N 项）」+ settings.saved 日志")
    pages = _source("host/ui/settings.py")
    check("settings_pages_current_scope",
          '"角色与模型"' in pages and '"LLM"' in pages and '"语音"' in pages
          and "pet.scale/opacity/always_on_top" in pages,
          "已实现 3 页（角色与模型/LLM/语音）；缩放/置顶页属批次 B 未实现")


def main() -> int:
    print("S6 界面/集成验收边界（offscreen Qt + 无 bus/pet/DB/网络）")
    print("=" * 78)
    for fn in (
        test_pet_menu_contract,
        test_integration_dispatches_pet_menu,
        test_uiintegration_pet_menu_to_inbox,
        test_pet_menu_dispatch_opens_windows_runtime,
        test_double_click_pet_opens_chat,
        test_qt_modules_do_not_touch_db_or_await,
        test_memory_queries_go_through_asyncio,
        test_dispatch_memory_events_no_db,
        test_qt_thread_only_submits_coros,
        test_startup_visible_but_does_not_steal_foreground,
        test_user_action_path_brings_chat_to_front,
        test_memory_window_user_action_bring_to_front,
        test_chat_and_bubble_share_authoritative_text,
        test_bubble_ttl_sync_defaults,
        test_pet_context_menu_items,
        test_tray_entries,
        test_single_instance_guard_and_clean_quit,
        test_settings_persisted_via_bridge,
    ):
        fn()
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"S6 UI accept tests: ALL PASS（{total} 项）")
        return 0
    failed = [n for ok, n, _d in _RESULTS if not ok]
    print(f"S6 UI accept tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
