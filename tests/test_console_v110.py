# -*- coding: utf-8 -*-
"""v1.1.0 控制台验收（standalone，offscreen）。

覆盖用户确认的 6 条目标：

1. 聊天窗左栏「控制台」入口 + 独立非模态窗（720×600，token 风格，不显示运行日志）；
2. 读取**当前模型包**的 ``pet.ready.motion_names``（单个 ``.mtn`` 名）/ ``expression_names``；
3. 选中动作/表情 → 走既有 ``pet.preview`` 契约；
4. 10 秒后固定恢复 ``idle01`` + ``smile01``（缺失则后台日志 + 尽量回退）；
5. 10 秒计时在 host asyncio 线程；连续选择取消上一个计时；关闭立即恢复；
6. 不显示运行日志/异常栈，只保留一行用户级状态。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_console_v110.py
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

# Qt 必须在 import PySide6 之前固定 offscreen（与 test_chat_ui_v110 / test_ui_s6 同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import (                              # noqa: E402
    QApplication,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

import host.integrate as integrate_mod                       # noqa: E402
from host.ui.console import ConsoleWindow, parse_assets      # noqa: E402
from host.ui.tokens import build_qss                        # noqa: E402
from shared import contracts                                # noqa: E402
from shared.contracts import Msg                            # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 代表「当前约 33 个动作」的模型包词表（动作名是单个 .mtn 名，不是组名）。
MOTIONS = ["idle01"] + [f"motion{i:02d}" for i in range(1, 33)]
EXPRESSIONS = ["smile01"] + [f"expr{i:02d}" for i in range(1, 32)]


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    if not getattr(app, "_console_v110_theme_applied", False):
        app.setStyleSheet(build_qss("light"))
        setattr(app, "_console_v110_theme_applied", True)
    return app


def _assets(motions=None, expressions=None) -> dict[str, list[str]]:
    return {"motion_names": list(motions if motions is not None else MOTIONS),
            "expression_names": list(expressions if expressions is not None else EXPRESSIONS)}


def _dispose(widget) -> None:
    try:
        widget.hide()
        widget.deleteLater()
    except Exception:                                          # noqa: BLE001
        pass
    _app().processEvents()


# --------------------------------------------------------------------------- #
# 1. 窗口结构 / token / 空态 / 无日志面板
# --------------------------------------------------------------------------- #
def test_console_window_structure() -> None:
    _app()
    win = ConsoleWindow(_assets())
    try:
        check("console_size_720x600",
              win.width() == 720 and win.height() == 600,
              f"size={win.width()}×{win.height()}")
        check("console_min_size_560x460",
              win.minimumWidth() == 560 and win.minimumHeight() == 460,
              f"min={win.minimumWidth()}×{win.minimumHeight()}")
        check("console_non_modal", win.isModal() is False,
              "setModal(False)；show() 而不是 exec()")
        check("console_title", win.windowTitle() == "控制台", win.windowTitle())

        check("console_motion_list_all_current_model_motions",
              win._lists["motion"].count() == len(MOTIONS) == 33,
              f"motions={win._lists['motion'].count()}")
        check("console_expression_list_all_current_model_expressions",
              win._lists["expression"].count() == len(EXPRESSIONS) == 32,
              f"expressions={win._lists['expression'].count()}")
        first_motion = win._lists["motion"].item(0).text()
        check("console_lists_show_single_names_not_groups",
              first_motion == "idle01" and all(":" not in win._lists["motion"].item(i).text()
                                               for i in range(win._lists["motion"].count())),
              f"first={first_motion!r}（不出现组名/组映射）")

        check("console_tabs_exist",
              win._tabs["motion"].text() == "动作"
              and win._tabs["expression"].text() == "表情"
              and win._tabs["motion"].objectName() == "ConsoleTabMotion"
              and win._tabs["expression"].objectName() == "ConsoleTabExpression",
              f"{win._tabs['motion'].text()}/{win._tabs['expression'].text()}")
        win.set_active_kind("expression")
        check("console_tab_switch_shows_expression_list",
              win.content.currentIndex() == 1
              and win._tabs["expression"].property("variant") == "primary"
              and win._tabs["motion"].property("variant") == "ghost",
              "动态 variant=primary/ghost（全局 QSS 属性选择器）")

        # 不显示运行日志：没有 QTextEdit/QPlainTextEdit 日志面板，状态只有一行用户文案。
        log_widgets = win.findChildren(QTextEdit) + win.findChildren(QPlainTextEdit)
        object_names = [str(widget.objectName()) for widget in win.findChildren(QWidget)]
        check("console_has_no_log_text_widget",
              not log_widgets and not any("log" in name.lower() for name in object_names),
              f"log_widgets={len(log_widgets)}")
        status = win.current_status()
        check("console_status_is_user_level_only",
              "日志" not in status and "Traceback" not in status and "Error" not in status,
              f"status={status!r}")

        # 源码硬约束：无裸 hex、无页面级 setStyleSheet、无日志控件 import。
        source = (APP_ROOT / "host" / "ui" / "console.py").read_text(encoding="utf-8")
        check("console_source_no_bare_hex",
              not re.search(r"#[0-9a-fA-F]{6}\b", source),
              "颜色全部来自 host/ui/tokens.py")
        check("console_source_no_page_stylesheet",
              ".setStyleSheet(" not in source,
              "不使用页面级 setStyleSheet")
        check("console_source_no_log_panel_widgets",
              "QTextEdit" not in source and "QPlainTextEdit" not in source
              and "QTextBrowser" not in source,
              "控制台不引入任何日志/文本流面板")

        _app().processEvents()
        check("console_signal_surface",
              hasattr(win, "preview_requested") and hasattr(win, "closed_to_host"),
              "只发 preview_requested / closed_to_host")
    finally:
        _dispose(win)


def test_console_empty_state_and_asset_parsing() -> None:
    app = _app()
    win = ConsoleWindow({})
    try:
        _app().processEvents()
        check("console_empty_state_motion",
              win._lists["motion"].count() == 0
              and win._pages["motion"].currentWidget() is win._empty_views["motion"],
              "空动作 → 空态卡片")
        check("console_empty_state_expression",
              win._lists["expression"].count() == 0
              and win._pages["expression"].currentWidget() is win._empty_views["expression"],
              "空表情 → 空态卡片")
        check("console_empty_status_explains",
              "还没有拿到" in win.current_status(), win.current_status())

        win.set_assets(_assets())
        app.processEvents()
        check("console_set_assets_switches_back_to_list",
              win._pages["motion"].currentWidget() is win._lists["motion"]
              and win._lists["motion"].count() == 33,
              f"count={win._lists['motion'].count()}")

        parsed = parse_assets({"motion_names": ["a", "a", "", 3, None],
                               "expression_names": "not-a-list"})
        check("parse_assets_normalizes_and_dedupes",
              parsed == {"motion_names": ["a", "3"], "expression_names": []},
              f"parsed={parsed}")
        check("parse_assets_tolerates_none",
              parse_assets(None) == {"motion_names": [], "expression_names": []},
              "None → 两个空列表")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 2. 选择动作/表情 → 发 preview_requested
# --------------------------------------------------------------------------- #
def test_console_selection_emits_preview() -> None:
    _app()
    win = ConsoleWindow(_assets())
    seen: list[tuple[str, str]] = []
    win.preview_requested.connect(lambda kind, tag: seen.append((kind, tag)))
    try:
        win.set_active_kind("motion")
        check("console_select_motion_emits_preview",
              win.select("motion", "smile01") is True
              and seen == [("motion", "smile01")],
              f"seen={seen}")
        check("console_selection_status_mentions_restore",
              "smile01" in win.current_status() and "10 秒" in win.current_status(),
              f"status={win.current_status()!r}")

        # 列表点击（真实路径：itemClicked → _on_item_clicked → select）
        win.set_active_kind("expression")
        item = win._lists["expression"].item(0)
        win._on_item_clicked("expression", item)
        check("console_click_expression_emits_preview",
              seen[-1] == ("expression", item.text()),
              f"seen={seen}")
        check("console_invalid_selection_rejected",
              win.select("group", "smile") is False
              and win.select("motion", "") is False,
              "非法 kind/空 tag 不发信号（列表里也没有组名）")
    finally:
        _dispose(win)


# --------------------------------------------------------------------------- #
# 3. Integration：assets 快照 / pet.preview / 10s 恢复 / 取消 / 关闭恢复
# --------------------------------------------------------------------------- #
def _make_integration(assets: dict[str, list[str]], *, ready: bool = True):
    """最小 Integration 实例：只装控制台需要的那几个属性（不启 bus/pet/Qt）。"""
    inst = integrate_mod.Integration.__new__(integrate_mod.Integration)
    inst._pet_ready = asyncio.Event()
    if ready:
        inst._pet_ready.set()
    inst._pet_peer = "pet-1" if ready else ""
    inst._pet_assets = parse_assets(assets)
    inst._preview_task = None
    inst._preview_token = 0
    inst._preview_kind = ""
    inst._preview_tag = ""
    inst.sent: list = []

    async def _send_pet(env, *, quiet: bool = False):          # noqa: ARG001
        inst.sent.append(env)
        return len(env.to_line())

    inst._send_pet = _send_pet
    return inst


async def _preview_restore_case() -> None:
    inst = _make_integration(_assets())
    result = await inst.preview("motion", "smile01")
    first = inst.sent[-1] if inst.sent else None
    check("integration_preview_uses_pet_preview_contract",
          result.get("ok") is True and first is not None
          and first.type == Msg.PET_PREVIEW
          and first.payload.get("kind") == "motion"
          and first.payload.get("tag") == "smile01"
          and contracts.validate(first) == [],
          f"type={getattr(first, 'type', None)} payload={getattr(first, 'payload', None)}")

    await asyncio.sleep(0.16)                                   # > 0.06s 的模拟 10s
    restores = [env for env in inst.sent if env.type == Msg.PET_PREVIEW][1:]
    tags = [(env.payload.get("kind"), env.payload.get("tag")) for env in restores]
    check("integration_restore_after_timer_idle_and_smile",
          tags == [("motion", "idle01"), ("expression", "smile01")],
          f"restore={tags}")
    check("integration_restore_clears_preview_state",
          inst._preview_kind == "" and inst._preview_tag == ""
          and (inst._preview_task is None or inst._preview_task.done()),
          "10s 到点后不残留「进行中预览」状态")


async def _consecutive_selection_case() -> None:
    inst = _make_integration(_assets())
    await inst.preview("motion", "smile01")
    await asyncio.sleep(0.04)                                   # 第一个计时还没到
    await inst.preview("expression", "expr01")
    await asyncio.sleep(0.24)                                   # > 第二个 0.12s 计时
    press = [env for env in inst.sent if env.type == Msg.PET_PREVIEW]
    restores = [(env.payload.get("kind"), env.payload.get("tag"))
                for env in press[2:]]
    check("integration_consecutive_selection_cancels_previous_timer",
          len(press) == 4 and restores == [("motion", "idle01"),
                                           ("expression", "smile01")],
          f"press={len(press)} restore={restores}")
    check("integration_consecutive_keeps_last_selection_until_restore",
          inst._preview_kind == "" and inst._preview_tag == "",
          "只有最后一次选择的计时生效，恢复后状态清空")


async def _stop_preview_case() -> None:
    inst = _make_integration(_assets())
    await inst.preview("motion", "smile01")
    before = len(inst.sent)
    stopped = await inst.stop_preview()
    immediate = [(env.payload.get("kind"), env.payload.get("tag"))
                 for env in inst.sent[before:]]
    check("integration_stop_preview_restores_immediately",
          stopped.get("restored") is True
          and immediate == [("motion", "idle01"), ("expression", "smile01")],
          f"restored={stopped.get('restored')} sent={immediate}")
    await asyncio.sleep(0.05)
    check("integration_stop_preview_cancels_timer_no_duplicate",
          len(inst.sent) == before + 2,
          f"sent_total={len(inst.sent)}（没有第二个恢复）")

    idle = _make_integration(_assets())
    before_idle = len(idle.sent)
    result = await idle.stop_preview()
    check("integration_stop_preview_without_active_is_noop",
          result.get("restored") is False and len(idle.sent) == before_idle,
          f"result={result}（不会误把聊天动作恢复成 idle01）")

    not_ready = _make_integration(_assets(), ready=False)
    preview_result = await not_ready.preview("motion", "smile01")
    check("integration_preview_no_pet_no_crash",
          preview_result.get("ok") is False and not not_ready.sent,
          f"result={preview_result}（宠物未就绪只记日志、不抛异常）")


async def _fallback_case() -> None:
    inst = _make_integration(_assets(motions=["idle02", "wave01"],
                                     expressions=["exp_smile03", "default"]))
    await inst.preview("motion", "idle02")
    result = await inst.stop_preview()
    check("integration_restore_falls_back_when_idle01_smile01_missing",
          result.get("motion") == "idle02"
          and result.get("expression") == "exp_smile03",
          f"fallback motion={result.get('motion')!r} expression={result.get('expression')!r}")

    empty = _make_integration(_assets(motions=["wave01"], expressions=["default"]))
    await empty.preview("motion", "wave01")
    before = len(empty.sent)
    empty_result = await empty.stop_preview()
    check("integration_restore_skips_when_no_fallback",
          empty_result.get("motion") == "" and empty_result.get("expression") == ""
          and len(empty.sent) == before,
          f"result={empty_result}（只记后台日志，不向 UI 报错）")

    check("pick_restore_helpers",
          integrate_mod._pick_restore_motion(["mtn_idle01_c"]) == "mtn_idle01_c"
          and integrate_mod._pick_restore_motion(["idle02"]) == "idle02"
          and integrate_mod._pick_restore_expression(["exp_smile01"]) == "exp_smile01"
          and integrate_mod._pick_restore_expression(["angry01"]) == ""
          and integrate_mod._pick_restore_motion([]) == "",
          "纯函数：idle 系列 / exp_ 装饰 / 无候选")


def test_integration_preview_and_restore() -> None:
    old_seconds = integrate_mod.PREVIEW_RESTORE_SECONDS
    try:
        # 模拟时钟：把模块常量换短（生产是 10.0s，计时本身仍在 asyncio 线程）。
        integrate_mod.PREVIEW_RESTORE_SECONDS = 0.12
        asyncio.run(_preview_restore_case())
        integrate_mod.PREVIEW_RESTORE_SECONDS = 0.12
        asyncio.run(_consecutive_selection_case())
        integrate_mod.PREVIEW_RESTORE_SECONDS = 10.0
        asyncio.run(_stop_preview_case())
        asyncio.run(_fallback_case())
    finally:
        integrate_mod.PREVIEW_RESTORE_SECONDS = old_seconds

    check("preview_constants_10s_and_targets",
          old_seconds == 10.0
          and integrate_mod.PREVIEW_RESTORE_MOTION == "idle01"
          and integrate_mod.PREVIEW_RESTORE_EXPRESSION == "smile01",
          f"delay={old_seconds}s motion={integrate_mod.PREVIEW_RESTORE_MOTION}"
          f" expression={integrate_mod.PREVIEW_RESTORE_EXPRESSION}")


def test_pet_ready_assets_snapshot() -> None:
    inst = _make_integration(_assets())
    inst._remember_pet_assets({
        "motion_names": MOTIONS + ["idle01", ""],
        "expression_names": EXPRESSIONS + [None, "smile01"],
        "motion_groups": {"smile": ["smile01"]},             # 组名不进控制台动作列表
    })
    assets = inst.pet_assets()
    check("integration_assets_shape_is_two_name_lists",
          set(assets) == {"motion_names", "expression_names"}
          and isinstance(assets["motion_names"], list)
          and len(assets["motion_names"]) == len(MOTIONS)
          and all(isinstance(name, str) for name in assets["motion_names"])
          and len(assets["expression_names"]) == len(EXPRESSIONS),
          f"motions={len(assets['motion_names'])} expressions={len(assets['expression_names'])}")
    check("integration_assets_exclude_motion_groups",
          "smile" not in assets["motion_names"]
          and assets["motion_names"][0] == "idle01",
          "列表只放单个动作名，不展开/不混入组名")
    copy = inst.pet_assets()
    copy["motion_names"].append("mutated")
    check("integration_pet_assets_returns_copy",
          "mutated" not in inst.pet_assets()["motion_names"],
          "Qt 线程拿到的是副本，改不到内部快照")

    # 走真实 `_on_message(PET_READY)` 分支：只做快照，其余发送失败被 suppress。
    ready_inst = _make_integration({})
    ready_inst.brain = None
    ready_inst.demo = False
    ready_inst.server = None
    ready_inst.cfg = SimpleNamespace(get=lambda _key, default=None: default)

    async def _run() -> None:
        await ready_inst._on_message("pet-1", contracts.pet_ready(
            "mashiro", motion_names=MOTIONS, expression_names=EXPRESSIONS))

    asyncio.run(_run())
    check("integration_pet_ready_message_caches_assets",
          ready_inst.pet_assets()["motion_names"] == MOTIONS
          and ready_inst.pet_assets()["expression_names"] == EXPRESSIONS,
          "收到 pet.ready 即保存当前模型包词表快照")


# --------------------------------------------------------------------------- #
# 4. UiBridge：单例打开 / 信号接线 / 关闭恢复 / assets 注入
# --------------------------------------------------------------------------- #
class ConfigManagerLike:
    def __init__(self, overrides: dict | None = None) -> None:
        self._overrides = dict(overrides or {})

    def get(self, key: str, default=None):
        return self._overrides.get(key, default)


class FakeConsoleIntegration:
    def __init__(self, assets: dict[str, list[str]]) -> None:
        self._assets = assets
        self.preview_calls: list[tuple[str, str]] = []
        self.stop_calls = 0

    def pet_assets(self) -> dict[str, list[str]]:
        return {"motion_names": list(self._assets["motion_names"]),
                "expression_names": list(self._assets["expression_names"])}

    async def preview(self, kind: str, tag: str) -> dict:
        self.preview_calls.append((str(kind), str(tag)))
        return {"ok": True}

    async def stop_preview(self) -> dict:
        self.stop_calls += 1
        return {"restored": True}


def test_ui_bridge_console_wiring() -> None:
    _app()
    from host.ui.app import UiBridge

    fake = FakeConsoleIntegration(_assets())
    ui = UiBridge(
        ConfigManagerLike(), SimpleNamespace(ui_selfcheck=False),
        integration_factory=lambda _cfg, _inbox: fake,
    )
    submitted: list[str] = []

    def _fake_submit(coro, what):                              # 只记录 + 关协程（Qt 线程 0 await）
        submitted.append(str(what))
        coro.close()

    ui.integration = fake
    ui.loop_thread = SimpleNamespace(running=True)
    ui._submit_coro = _fake_submit
    ui._bring_to_front = lambda win, reason: win.show()        # noqa: E731
    dlg = None
    try:
        check("chat_has_console_entry",
              ui.chat.console_button.text() == "控制台"
              and ui.chat.console_button.objectName() == "ChatConsoleNav"
              and ui.chat.console_button.property("variant") == "ghost",
              f"{ui.chat.console_button.text()!r} / "
              f"{ui.chat.console_button.objectName()}")
        check("chat_console_entry_emits_signal",
              _click_chat_console(ui.chat) and ui._console_dialog is not None,
              "「控制台」按钮已接到 UiBridge.open_console")

        dlg = ui._console_dialog
        check("console_open_injects_current_assets",
              dlg is not None and dlg._lists["motion"].count() == len(MOTIONS)
              and dlg._lists["expression"].count() == len(EXPRESSIONS),
              f"motions={dlg._lists['motion'].count() if dlg else None}"
              f" expressions={dlg._lists['expression'].count() if dlg else None}")

        same = ui._console_dialog
        ui.chat.console_button.click()
        check("console_open_is_singleton",
              ui._console_dialog is same and same.isVisible(),
              "再次点击复用同一窗口（不重复创建）")

        dlg.select("motion", "smile01")
        check("console_selection_submits_preview_to_asyncio",
              "console_preview" in submitted and fake.preview_calls == []
              and ui.loop_thread.running,
              f"submitted={submitted}（Qt 线程只 _submit_coro，不直接跑协程）")

        dlg.close()
        _app().processEvents()
        check("console_close_submits_immediate_restore",
              "console_stop_preview" in submitted and not dlg.isVisible(),
              f"submitted={submitted} visible={dlg.isVisible()}")

        reopened = ui._console_dialog
        ui.chat.console_button.click()
        check("console_reopen_reuses_hidden_window",
              ui._console_dialog is reopened and reopened.isVisible(),
              "关闭只是隐藏；再次打开复用并重新注入 assets")

        source = (APP_ROOT / "host" / "ui" / "app.py").read_text(encoding="utf-8")
        check("app_console_wiring_source",
              "self.chat.console_requested.connect(self.open_console)" in source
              and "dlg.preview_requested.connect(self.on_console_preview)" in source
              and "dlg.closed_to_host.connect(self.on_console_hidden)" in source
              and "self.integration.stop_preview()" in source,
              "app.py：入口/预览/关闭恢复三条接线齐全")
    finally:
        if ui._console_dialog is not None:
            _dispose(ui._console_dialog)
        _dispose(ui.chat)


def _click_chat_console(chat) -> bool:
    """点击聊天窗「控制台」按钮，返回是否打开了控制台窗。"""
    chat.console_button.click()
    _app().processEvents()
    return True


def test_pet_assets_event_refreshes_console() -> None:
    """换装/重连后 ``pet.ready`` 重发 → UI 侧必须投递 ``pet_assets`` 事件。

    旧实现只在打开控制台时注入词表：换装后控制台仍显示上一套的动作名，
    用户点 ``smile02`` 发的是旧模型的标签，pet 按当前模型模糊解析就可能播成
    ``smile02_ingameV2``（242 期实测 20/40）。
    """
    from shared.loopbridge import Mailbox
    from host.ui.app import UiIntegration

    box = Mailbox()
    inst = UiIntegration.__new__(UiIntegration)
    inst.inbox = box
    inst._pet_assets = {"motion_names": [], "expression_names": []}
    inst._remember_pet_assets({
        "motion_names": ["smile01", "smile02"],
        "expression_names": ["smile01"],
    })

    events = [e for e in box.drain() if isinstance(e, dict)]
    kinds = [str(e.get("k") or "") for e in events]
    check("pet_assets_event_posted_on_ready", "pet_assets" in kinds, f"events={kinds}")
    check("pet_assets_event_is_ping_only",
          all(set(e) == {"k"} for e in events),
          "只通知刷新，数据由主线程从 pet_assets() 重读（不在 asyncio 线程碰 Qt）")
    check("pet_assets_snapshot_updated_before_ping",
          inst.pet_assets()["motion_names"] == ["smile01", "smile02"],
          f"motions={inst.pet_assets()['motion_names']}")


def main() -> int:
    print("v1.1.0 控制台验收（offscreen）")
    print("=" * 66)
    test_console_window_structure()
    test_console_empty_state_and_asset_parsing()
    test_console_selection_emits_preview()
    test_integration_preview_and_restore()
    test_pet_ready_assets_snapshot()
    test_pet_assets_event_refreshes_console()
    test_ui_bridge_console_wiring()
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 66)
    if passed == total:
        print(f"console ui tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"console ui tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
