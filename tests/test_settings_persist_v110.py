# -*- coding: utf-8 -*-
"""v1.1.0 P0 设置落盘自证：SettingsDialog payload → UiBridge 事务写盘。

覆盖（全部 offscreen + 仓库内临时 config，绝不碰真实 config.json）：

1. ``UiBridge.on_settings_saved`` 用 ``ConfigManager`` 把 ``payload["changed"]`` 写入磁盘，
   其余键保持原值；``payload["values"]`` 在 changed 缺失时作为回退写入集；
2. 写失败：**不部分写**（磁盘字节不变）+ 内存回滚到原值 + 聊天窗错误提示 + 设置窗保持打开；
3. payload 在保存前后**不被修改**（调用方可以安全重试/审计）；
4. 成功反馈：聊天窗「设置已保存（N 项）」、``settings.saved`` 日志、needs_restart 提示；
5. 视觉契约：980×700 / min 760×560、左 208 导航卡片、右卡片、QLabel[role] /
   QPushButton[variant]；settings.py 无裸 hex / 无页级样式表；
6. 脏状态：编辑后「有未保存更改」、保存成功后清除；取消/关闭时确认丢弃（注入确认框替身，
   不弹真模态）。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_settings_persist_v110.py
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import sys
import types
import uuid
from pathlib import Path
from typing import Any, Optional

# Qt 必须在 import PySide6 之前设置 offscreen（不弹真窗）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMessageBox  # noqa: E402

from shared.config import ConfigManager                                  # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 临时目录必须放仓库内（与 test_settings_s6.py 同口径）；测试结束自清理。
_TMP_ROOT = APP_ROOT / "_s6-tmp"
_CREATED_TMP: list[Path] = []

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_cfg(overrides: Optional[dict] = None) -> tuple[Path, Path, ConfigManager]:
    """仓库内临时 config.json → ConfigManager（**绝不碰真实 config.json**）。"""
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _TMP_ROOT / ("settings-persist-" + uuid.uuid4().hex[:10])
    tmp.mkdir()
    _CREATED_TMP.append(tmp)
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(overrides or {}, ensure_ascii=False), encoding="utf-8")
    return tmp, cfg_path, ConfigManager(cfg_path)


def _cleanup(tmp: Path) -> None:
    shutil.rmtree(tmp, ignore_errors=True)
    if tmp in _CREATED_TMP:
        _CREATED_TMP.remove(tmp)


class FakeChat:
    """只记录 append_system 的聊天窗替身（不建 Qt 窗口）。"""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def append_system(self, text: str) -> None:
        self.messages.append(str(text))


def _bridge(cfg: Any, chat: FakeChat) -> Any:
    """UiBridge 替身：on_settings_saved 只依赖 self.cfg / self.chat。"""
    return types.SimpleNamespace(cfg=cfg, chat=chat)


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record.getMessage())


class _LogCtx:
    def __init__(self, logger_name: str) -> None:
        self.capture = _LogCapture()
        self.logger = logging.getLogger(logger_name)
        self.old_level = self.logger.level

    def __enter__(self) -> _LogCapture:
        self.logger.addHandler(self.capture)
        self.logger.setLevel(logging.INFO)
        return self.capture

    def __exit__(self, *exc) -> None:                            # noqa: ANN002
        self.logger.removeHandler(self.capture)
        self.logger.setLevel(self.old_level)


def _close_dialog(dlg: Any) -> None:
    try:
        dlg.skip_discard_prompt = True
        dlg.close()
    except Exception:                                            # noqa: BLE001
        pass
    try:
        dlg.deleteLater()
    except Exception:                                            # noqa: BLE001
        pass
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# --------------------------------------------------------------------------- #
# 1. 成功落盘 + 反馈 + payload 不变
# --------------------------------------------------------------------------- #
def test_bridge_writes_changed_and_reports() -> None:
    from host.ui.app import UiBridge

    tmp, cfg_path, cfg = _make_cfg({
        "persona": {"user_name": "测试月"},
        "brain": {"model": "old-model", "api_key": ""},
        "voice": {"speed": 1.0},
    })
    chat = FakeChat()
    bridge = _bridge(cfg, chat)
    payload = {
        "k": "settings_save",
        "version": 1,
        "source": "host.ui.settings",
        "draft_only": True,
        "changed": {"brain.model": "deepseek-chat", "voice.speed": 1.25},
        "values": {"brain.model": "deepseek-chat", "voice.speed": 1.25},
        "needs_restart": ["brain.model", "voice.speed"],
        "pages": ["character", "llm", "voice"],
    }
    before = copy.deepcopy(payload)
    try:
        with _LogCtx("host.ui") as logs:
            UiBridge.on_settings_saved(bridge, payload)
        disk = ConfigManager(cfg_path)
        check("persist_changed_written_to_disk",
              disk.get("brain.model") == "deepseek-chat"
              and disk.get("voice.speed") == 1.25,
              f"disk brain.model={disk.get('brain.model')!r} "
              f"voice.speed={disk.get('voice.speed')!r}")
        check("persist_untouched_keys_keep_values",
              disk.get("persona.user_name") == "测试月",
              f"persona.user_name={disk.get('persona.user_name')!r}（未被覆盖）")
        check("persist_payload_not_mutated", payload == before,
              "payload 保存前后完全一致（调用方可重试/审计）")
        check("persist_memory_updated",
              cfg.get("brain.model") == "deepseek-chat" and cfg.get("voice.speed") == 1.25,
              f"cfg.memory={cfg.get('brain.model')!r}/{cfg.get('voice.speed')!r}")
        joined = "\n".join(chat.messages)
        check("persist_chat_feedback_saved",
              "设置已保存（2 项）" in joined, f"chat={chat.messages!r}")
        check("persist_chat_feedback_restart",
              "需重启后生效" in joined and "brain.model" in joined
              and "voice.speed" in joined,
              "needs_restart 明确提示，不伪造运行时 apply")
        check("persist_logs_settings_saved_event",
              any("event=settings.saved" in line for line in logs.records),
              f"logs={[line for line in logs.records if 'settings.saved' in line][-1:]}")
    finally:
        _cleanup(tmp)


def test_values_fallback_when_changed_missing() -> None:
    """payload 没有 changed 时用 values 兜底（防御旧 payload/直接调用）。"""
    from host.ui.app import UiBridge

    tmp, cfg_path, cfg = _make_cfg({"brain": {"model": "old-model"}})
    chat = FakeChat()
    payload = {
        "k": "settings_save", "version": 1, "source": "host.ui.settings",
        "changed": {}, "values": {"brain.model": "from-values"},
        "needs_restart": ["brain.model"], "pages": ["character", "llm", "voice"],
    }
    try:
        UiBridge.on_settings_saved(_bridge(cfg, chat), payload)
        disk = ConfigManager(cfg_path)
        check("persist_values_fallback",
              disk.get("brain.model") == "from-values",
              f"disk brain.model={disk.get('brain.model')!r}")
    finally:
        _cleanup(tmp)


# --------------------------------------------------------------------------- #
# 2. 失败：磁盘不变 + 内存回滚 + 聊天窗错误 + 抛出（设置窗保持打开）
# --------------------------------------------------------------------------- #
def test_write_failure_rolls_back_no_partial_write() -> None:
    from host.ui.app import UiBridge

    tmp, cfg_path, cfg = _make_cfg({
        "persona": {"user_name": "测试月"},
        "brain": {"model": "old-model"},
        "voice": {"speed": 1.0},
    })
    disk_before = cfg_path.read_text(encoding="utf-8")
    chat = FakeChat()
    payload = {
        "k": "settings_save", "version": 1, "source": "host.ui.settings",
        "changed": {"brain.model": "new-model", "voice.speed": 1.75},
        "values": {"brain.model": "new-model", "voice.speed": 1.75},
        "needs_restart": ["brain.model", "voice.speed"],
        "pages": ["character", "llm", "voice"],
    }
    before = copy.deepcopy(payload)
    cfg.save = lambda *a, **k: (_ for _ in ()).throw(OSError("模拟磁盘满"))  # type: ignore[assignment]
    result = None
    with _LogCtx("host.ui"):
        result = UiBridge.on_settings_saved(_bridge(cfg, chat), payload)
    try:
        check("failure_returns_false_to_keep_dialog_open",
              result is False, f"on_settings_saved={result!r}（False = 失败、不 accept）")
        check("failure_disk_bytes_unchanged",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              f"{cfg_path.name} 字节不变（没有部分写入）")
        disk = ConfigManager(cfg_path)
        check("failure_disk_values_original",
              disk.get("brain.model") == "old-model" and disk.get("voice.speed") == 1.0,
              f"disk={disk.get('brain.model')!r}/{disk.get('voice.speed')!r}")
        check("failure_memory_rolled_back",
              cfg.get("brain.model") == "old-model" and cfg.get("voice.speed") == 1.0,
              f"memory={cfg.get('brain.model')!r}/{cfg.get('voice.speed')!r}")
        check("failure_payload_not_mutated", payload == before,
              "失败后 payload 仍与调用前一致")
        joined = "\n".join(chat.messages)
        check("failure_chat_reports_rollback",
              "设置保存失败" in joined and "已回滚" in joined and "原值" in joined,
              f"chat={chat.messages!r}")
    finally:
        _cleanup(tmp)


def test_dialog_stays_open_on_callback_failure() -> None:
    """端到端：写盘失败 → save() 返回 False、设置窗不关、页脚有错误与原值保留提示。"""
    from host.ui.app import UiBridge
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, cfg_path, cfg = _make_cfg({"brain": {"model": "old-model"}, "voice": {"speed": 1.0}})
    disk_before = cfg_path.read_text(encoding="utf-8")
    chat = FakeChat()
    bridge = _bridge(cfg, chat)
    cfg.save = lambda *a, **k: (_ for _ in ()).throw(OSError("模拟磁盘满"))  # type: ignore[assignment]
    try:
        dlg = SettingsDialog(cfg, on_save=lambda p: UiBridge.on_settings_saved(bridge, p))
        dlg.show()
        app.processEvents()
        dlg.set_field_value("brain.model", "new-model")
        dlg.set_field_value("voice.speed", 1.75)
        ok = dlg.save()
        app.processEvents()
        check("dialog_failure_not_accepted",
              ok is False and dlg.isVisible() is True,
              f"save={ok} visible={dlg.isVisible()}")
        check("dialog_failure_status_error",
              "保存失败" in dlg._status.text() and "原值保留" in dlg._status.text(),
              f"status={dlg._status.text()!r}")
        check("dialog_failure_disk_unchanged",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              "写失败后磁盘字节不变")
        check("dialog_failure_memory_original",
              cfg.get("brain.model") == "old-model" and cfg.get("voice.speed") == 1.0,
              f"memory={cfg.get('brain.model')!r}/{cfg.get('voice.speed')!r}")
        check("dialog_failure_keeps_dirty",
              dlg._has_unsaved_changes() is True, "未保存更改仍在（用户可改后重试）")
        _close_dialog(dlg)
    finally:
        _cleanup(tmp)


# --------------------------------------------------------------------------- #
# 3. set_many 优先（未来 ConfigManager 原子批量接口）
# --------------------------------------------------------------------------- #
def test_set_many_preferred_when_available() -> None:
    from host.ui.app import persist_changed_settings

    class _SetManyCfg:
        path = "<set-many-spy>"

        def __init__(self) -> None:
            self.data: dict[str, Any] = {"brain": {"model": "old"}}
            self.many_calls: list[dict[str, Any]] = []
            self.set_calls: list[tuple[str, Any]] = []

        def get(self, dotted: str, default: Any = None) -> Any:
            node: Any = self.data
            for part in dotted.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return node

        def set(self, dotted: str, value: Any, *, save: bool = True) -> None:
            self.set_calls.append((dotted, value))
            self._assign(dotted, value)

        def set_many(self, updates: dict[str, Any]) -> None:
            self.many_calls.append(dict(updates))
            for key, value in updates.items():
                self._assign(key, value)

        def _assign(self, dotted: str, value: Any) -> None:
            parts = dotted.split(".")
            node = self.data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value

    cfg = _SetManyCfg()
    evidence = persist_changed_settings(cfg, {"brain.model": "from-set-many"})
    check("set_many_preferred_once",
          cfg.many_calls == [{"brain.model": "from-set-many"}] and cfg.set_calls == [],
          f"set_many={cfg.many_calls} set={cfg.set_calls}")
    check("set_many_evidence_count", evidence.get("count") == 1,
          f"evidence={evidence}")


# --------------------------------------------------------------------------- #
# 4. 视觉契约 + 脏状态 + 取消确认
# --------------------------------------------------------------------------- #
def test_visual_and_dirty_contract() -> None:
    from host.ui import settings as settings_mod
    from host.ui.settings import (DIRTY_TEXT, MINIMUM_SIZE, NAV_WIDTH, WINDOW_SIZE,
                                  SettingsDialog)

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({"brain": {"model": "old-model"}})
    try:
        dlg = SettingsDialog(cfg)
        dlg.show()
        app.processEvents()
        check("window_980x700",
              (dlg.width(), dlg.height()) == WINDOW_SIZE == (980, 700),
              f"size={dlg.width()}x{dlg.height()}")
        check("window_minimum_760x560",
              (dlg.minimumWidth(), dlg.minimumHeight()) == MINIMUM_SIZE == (760, 560),
              f"min={dlg.minimumWidth()}x{dlg.minimumHeight()}")
        nav = dlg.findChild(QFrame, "SettingsNavCard")
        check("nav_card_208", nav is not None and nav.width() == NAV_WIDTH == 208,
              f"nav_width={None if nav is None else nav.width()}")
        cards = [frame for frame in dlg.findChildren(QFrame)
                 if frame.property("role") == "card"]
        check("right_pages_are_cards", len(cards) >= 4,
              f"role=card frames={len(cards)}（导航 + 每页卡片）")
        check("title_uses_role_h1",
              any(label.property("role") == "h1" for label in dlg.findChildren(QLabel)),
              "QLabel[role=h1]")
        check("save_button_variant_primary",
              dlg.save_button.property("variant") == "primary",
              f"variant={dlg.save_button.property('variant')!r}")
        check("status_starts_clean", DIRTY_TEXT not in dlg._status.text(),
              f"status={dlg._status.text()!r}")

        dlg.set_field_value("brain.model", "new-model")
        app.processEvents()
        check("status_dirty_after_edit", DIRTY_TEXT in dlg._status.text(),
              f"status={dlg._status.text()!r}")

        # 保存成功（on_save 用默认只记日志）→ 脏状态清除 + 关窗
        ok = dlg.save()
        app.processEvents()
        check("status_cleared_after_success",
              ok is True and dlg._has_unsaved_changes() is False and not dlg.isVisible(),
              f"save={ok} dirty={dlg._has_unsaved_changes()} visible={dlg.isVisible()}")
        _close_dialog(dlg)

        # 取消/关闭确认：注入 QMessageBox 替身（不弹真模态）
        dlg2 = SettingsDialog(cfg)
        dlg2.show()
        app.processEvents()
        dlg2.set_field_value("brain.model", "dirty-model")
        app.processEvents()
        original_box = settings_mod.QMessageBox
        answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Discard]

        class _FakeBox:
            StandardButton = QMessageBox.StandardButton

            @staticmethod
            def question(*_args, **_kwargs):
                return answers.pop(0)

        settings_mod.QMessageBox = _FakeBox
        try:
            dlg2.close()
            app.processEvents()
            check("close_dirty_cancel_keeps_open",
                  dlg2.isVisible() is True and DIRTY_TEXT in dlg2._status.text(),
                  f"visible={dlg2.isVisible()} status={dlg2._status.text()!r}")
            dlg2.close()
            app.processEvents()
            check("close_dirty_discard_closes", dlg2.isVisible() is False,
                  f"visible={dlg2.isVisible()}")
        finally:
            settings_mod.QMessageBox = original_box
            _close_dialog(dlg2)

        settings_src = (APP_ROOT / "host" / "ui" / "settings.py").read_text(encoding="utf-8")
        check("settings_no_bare_hex", _HEX.findall(settings_src) == [],
              f"hex={_HEX.findall(settings_src)}")
        check("settings_no_inline_stylesheet", "setStyleSheet" not in settings_src,
              "settings.py 不写页级样式表（统一走 tokens 全局 QSS）")
    finally:
        _cleanup(tmp)


def main() -> int:
    print("v1.1.0 设置落盘自证（offscreen Qt；临时配置在 app/_s6-tmp；不碰真实 config.json）")
    print("=" * 78)
    try:
        test_bridge_writes_changed_and_reports()
        test_values_fallback_when_changed_missing()
        test_write_failure_rolls_back_no_partial_write()
        test_dialog_stays_open_on_callback_failure()
        test_set_many_preferred_when_available()
        test_visual_and_dirty_contract()
    finally:
        for leftover in list(_CREATED_TMP):
            shutil.rmtree(leftover, ignore_errors=True)
        _CREATED_TMP.clear()
    passed = sum(1 for ok, _name, _detail in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"settings persist tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"settings persist tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
