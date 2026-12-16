# -*- coding: utf-8 -*-
"""M5 批次 A（task-16）自证：设置窗地基 + 角色/LLM/语音 3 页 + 托盘「设置…」入口。

**全部 offscreen**（``QT_QPA_PLATFORM=offscreen``）：不弹真窗口、不出声、不联网、
不碰运行中的 app（用户正在用）、**不写真实 ``config.json``**（配置只用 ``app/_s6-tmp/`` 下的
临时文件；关键用例用 spy cfg 证明设置窗从不调 ``cfg.set()/cfg.save()``）。

覆盖：
1. 框架：6 页导航 / 3 页实现 + 3 页占位；``open_settings()`` 非模态
2. schema：所有字段键都存在于 ``shared.config.DEFAULTS``、kind 合法、需重启标记
3. 打开只读：从 temp config 读进控件；磁盘文件字节不变
4. 保存：changed/values/needs_restart payload、``on_save`` 回调 + ``saved`` 信号；
   **设置窗自身不写 cfg/磁盘**（落盘由 UiBridge 事务写，见 test_settings_persist_v110.py），
   页脚脏状态「有未保存更改」在编辑后出现、保存成功后清除
5. 校验拦截：URL / DeepSeek key 格式 / 热键格式 / 必填 / 数值范围 clamp
6. 取消 / 无改动 / 恢复默认 / 密钥掩码 / LLM 连通性注入接口（不联网）
7. 托盘「设置…」：默认保持 4 项基线；注入 ``settings_opener`` 后出现第 5 项并生效
8. 6 个待用户拍板点：只留接口（``PENDING_DECISIONS``），未擅自实现主题/热键/清空历史等

跑法::

    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_settings_s6.py
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import shutil
import sys
import uuid
from pathlib import Path

# Qt 必须在 import PySide6 之前设置 offscreen（不弹真窗）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtCore import Qt                                          # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton  # noqa: E402

from shared.config import DEFAULTS, ConfigManager                      # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 测试临时目录根：必须放仓库内（DSH workspace-write 沙箱下系统 %TEMP% 不可写，
#: 与 test_ui_s6.py 同口径），测试结束自清理。
_S6_TMP_ROOT = APP_ROOT / "_s6-tmp"
_CREATED_TMP: list[Path] = []


def _make_repo_tmp_dir() -> Path:
    _S6_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _S6_TMP_ROOT / ("settings-" + uuid.uuid4().hex[:10])
    path.mkdir()
    _CREATED_TMP.append(path)
    return path


def _cleanup_tmp(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    if path in _CREATED_TMP:
        _CREATED_TMP.remove(path)


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_cfg(overrides: dict | None = None) -> tuple[Path, Path, ConfigManager]:
    """仓库内临时 config.json → ConfigManager（**绝不碰真实 config.json**）。"""
    tmp = _make_repo_tmp_dir()
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(overrides or {}, ensure_ascii=False), encoding="utf-8")
    return tmp, cfg_path, ConfigManager(cfg_path)


def _close(dlg) -> None:
    # v1.1.0 P0：有未保存更改时关闭会弹确认框；测试里显式跳过（真实用户路径仍会提示）
    try:
        dlg.skip_discard_prompt = True
    except Exception:                                              # noqa: BLE001
        pass
    try:
        dlg.close()
    except Exception:                                              # noqa: BLE001
        pass
    dlg.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


class _SpyCfg:
    """只读 spy：记录 get；set/save 一旦被调即断言失败（证明设置窗不写配置）。"""

    path = "<spy-config.json>"

    def __init__(self, source: dict) -> None:
        self._source = source
        self.get_calls: list[str] = []
        self.write_calls: list[str] = []

    def get(self, key: str, default=None):                       # noqa: ANN001
        self.get_calls.append(key)
        node = self._source
        for part in str(key).split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, *args, **kwargs):                              # noqa: ANN002, ANN003
        self.write_calls.append(f"set{args!r}")
        raise AssertionError("设置窗不得调用 cfg.set()（草稿模型：持久化留给接线任务）")

    def save(self, *args, **kwargs):                             # noqa: ANN002, ANN003
        self.write_calls.append("save")
        raise AssertionError("设置窗不得调用 cfg.save()（草稿模型：持久化留给接线任务）")


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record.getMessage())


class _LogCtx:
    def __init__(self) -> None:
        self.capture = _LogCapture()
        self.logger = logging.getLogger("host.ui.settings")
        self.old_level = self.logger.level

    def __enter__(self) -> _LogCapture:
        self.logger.addHandler(self.capture)
        self.logger.setLevel(logging.INFO)
        return self.capture

    def __exit__(self, *exc) -> None:                            # noqa: ANN002
        self.logger.removeHandler(self.capture)
        self.logger.setLevel(self.old_level)


def _labels(tray) -> list[str]:                                  # noqa: ANN001
    return [action.text() for action in tray.menu.actions() if action.text()]


# --------------------------------------------------------------------------- #
# 1. 框架：6 页导航 / 3 页实现 / 非模态
# --------------------------------------------------------------------------- #
def test_framework_and_pages() -> None:
    from host.ui.settings import PAGES, SettingsDialog

    app = _ensure_app()
    check("offscreen_platform", QApplication.platformName() == "offscreen",
          f"platformName={QApplication.platformName()}（不弹真窗）")
    tmp, cfg_path, cfg = _make_cfg({"persona": {"user_name": "测试月"}})
    try:
        dlg = SettingsDialog(cfg)
        check("dialog_not_visible_before_show", dlg.isVisible() is False,
              f"visible={dlg.isVisible()}（构造不 show、不 exec）")
        titles = [dlg.pages.item(i).text() for i in range(dlg.pages.count())]
        check("settings_nav_has_six_pages", dlg.pages.count() == 6, f"titles={titles}")
        check("settings_page_order_and_titles",
              [page.title for page in PAGES] == ["角色与模型", "LLM", "语音", "感知与主动",
                                                 "聊天与显示", "关于"],
              f"titles={[page.title for page in PAGES]}")
        enabled = [bool(dlg.pages.item(i).flags() & Qt.ItemFlag.ItemIsEnabled)
                   for i in range(6)]
        check("all_six_pages_implemented_and_enabled",
              enabled == [True, True, True, True, True, True], f"enabled={enabled}")
        check("stack_has_one_widget_per_page", dlg.stack.count() == 6,
              f"stack={dlg.stack.count()}")
        check("default_page_is_character", dlg.current_page_key() == "character",
              f"current={dlg.current_page_key()}")
        check("impl_page_keys", SettingsDialog.implemented_page_keys() ==
              ["character", "llm", "voice", "senses", "chat", "about"],
              f"impl={SettingsDialog.implemented_page_keys()}")
        check("open_reads_user_name_from_config", dlg.field_value("persona.user_name") == "测试月",
              f"user_name={dlg.field_value('persona.user_name')!r}")
        check("unknown_page_cannot_be_selected", dlg.select_page("nonexistent") is False,
              "select_page('nonexistent')=False")
        check("select_page_works_for_all_pages",
              all(dlg.select_page(key) is True and dlg.current_page_key() == key
                  for key in ("voice", "senses", "chat", "about")),
              f"current={dlg.current_page_key()}")
        _close(dlg)

        # open_settings 非模态：show() 后立刻返回，不跑 exec
        from host.ui.settings import open_settings
        opened = open_settings(cfg)
        app.processEvents()
        check("open_settings_returns_nonmodal_dialog",
              isinstance(opened, SettingsDialog) and opened.isVisible() is True,
              f"type={type(opened).__name__} visible={opened.isVisible()}")
        source = inspect.getsource(open_settings)
        check("open_settings_never_calls_exec", ".show()" in source and ".exec(" not in source,
              "源码：show() ✓ / exec( ✗（不阻塞事件循环）")
        _close(opened)
    finally:
        _cleanup_tmp(tmp)
        check("framework_tmp_dir_cleaned", not tmp.exists(), f"{tmp.name} 已清理")


# --------------------------------------------------------------------------- #
# 2. schema：覆盖 DEFAULTS / 类型 / 需重启标记
# --------------------------------------------------------------------------- #
def test_schema_covers_defaults() -> None:
    from host.ui.settings import FIELD_KINDS, PAGES, SettingsDialog, dotted_get

    check("schema_has_62_fields", len(SettingsDialog.schema_keys()) == 62,
          f"fields={len(SettingsDialog.schema_keys())}")
    check("schema_keys_unique",
          len(set(SettingsDialog.schema_keys())) == len(SettingsDialog.schema_keys()),
          "无重复键")
    missing = [key for key in SettingsDialog.schema_keys()
               if dotted_get(DEFAULTS, key, "__MISSING__") == "__MISSING__"]
    check("schema_every_key_in_shared_defaults", missing == [], f"missing={missing}")
    bad_kind = [field.key for page in PAGES if page.implemented for field in page.fields
                if field.kind not in FIELD_KINDS]
    check("schema_kinds_valid", bad_kind == [], f"bad={bad_kind}")
    type_mismatch = []
    for page in PAGES:
        if not page.implemented:
            continue
        for field in page.fields:
            default = dotted_get(DEFAULTS, field.key)
            expected = {"int": int, "float": (int, float), "bool": bool,
                        "str": str, "secret": str, "choice": str, "costume": str,
                        "multiline": str, "str_list": (list, tuple)}[field.kind]
            if not isinstance(default, expected):
                type_mismatch.append((field.key, type(default).__name__, field.kind))
    check("schema_default_types_match_kinds", type_mismatch == [], f"mismatch={type_mismatch}")
    restart_only = [field.key for page in PAGES if page.implemented for field in page.fields
                    if not field.needs_restart]
    check("runtime_path_fields_exact",
          restart_only == [
              "models.active_costume", "voice.mute",
              "voice.cache.enabled", "voice.cache.retention_days",
              "ui.theme", "ui.debug_turn_notes",
              "ui.bubble_ttl_ms", "ui.bubble_sync_ttl_ms", "ui.bubble_after_speech_ms",
          ],
          f"needs_restart=False 的字段={restart_only}")
    api_key = next(field for page in PAGES if page.implemented for field in page.fields
                   if field.key == "brain.api_key")
    check("api_key_is_secret_field", api_key.kind == "secret",
          f"kind={api_key.kind}（掩码输入）")
    hotkey = next(field for page in PAGES if page.implemented for field in page.fields
                  if field.key == "asr.hotkey")
    check("hotkey_field_only_config_string_with_pending_note",
          hotkey.kind == "str" and "热键监听尚未实现" in hotkey.pending,
          f"kind={hotkey.kind} pending={hotkey.pending[:36]}…")
    check("theme_exposed_in_chat_schema", "ui.theme" in SettingsDialog.schema_keys(),
          "ui.theme 已在「聊天与显示」页暴露")
    voice_speed = next(field for page in PAGES if page.implemented for field in page.fields
                       if field.key == "voice.speed")
    check("voice_speed_help_mentions_v5_fixed",
          "irodori-v5" in voice_speed.help and "1.0" in voice_speed.help
          and "style_caption" in voice_speed.help,
          f"help={voice_speed.help!r}")


# --------------------------------------------------------------------------- #
# 3. 打开只读：临时 config → 控件；磁盘不变
# --------------------------------------------------------------------------- #
def test_open_reads_config_readonly() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    overrides = {
        "persona": {"user_name": "用户"},
        "brain": {"provider": "deepseek", "model": "deepseek-chat",
                  "api_key": "sk-" + "a" * 32, "timeout_s": 90},
        "voice": {"speed": 1.25, "playback_mode": "all_ready", "mute": True},
        "asr": {"backend": "sensevoice", "hotkey": "Ctrl+Shift+Space"},
        "tts": {"endpoint": "http://127.0.0.1:9880"},
    }
    tmp, cfg_path, cfg = _make_cfg(overrides)
    disk_before = cfg_path.read_text(encoding="utf-8")
    try:
        dlg = SettingsDialog(cfg)
        checks = {
            "brain.model": ("deepseek-chat", dlg.field_value("brain.model")),
            "brain.timeout_s": (90, dlg.field_value("brain.timeout_s")),
            "voice.speed": (1.25, dlg.field_value("voice.speed")),
            "voice.playback_mode": ("all_ready", dlg.field_value("voice.playback_mode")),
            "voice.mute": (True, dlg.field_value("voice.mute")),
            "asr.backend": ("sensevoice", dlg.field_value("asr.backend")),
            "asr.hotkey": ("Ctrl+Shift+Space", dlg.field_value("asr.hotkey")),
            "tts.endpoint": ("http://127.0.0.1:9880", dlg.field_value("tts.endpoint")),
        }
        bad = {key: (want, got) for key, (want, got) in checks.items() if want != got}
        check("dialog_reads_disk_values_into_widgets", bad == {}, f"bad={bad}")
        check("api_key_loaded_into_masked_field",
              dlg.field_value("brain.api_key") == "sk-" + "a" * 32
              and dlg.field_widget("brain.api_key").edit.echoMode() == QLineEdit.EchoMode.Password,
              "值读进控件、echoMode=Password")
        _close(dlg)
        check("open_does_not_write_config_file",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              f"{cfg_path.name} 打开前后字节相同")
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 4. 保存草稿：payload + 回调 + 信号 + 不落盘（spy）
# --------------------------------------------------------------------------- #
def test_save_draft_payload_and_no_disk_write() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    overrides = {"brain": {"provider": "deepseek", "model": "",
                           "api_key": "", "timeout_s": 120},
                 "voice": {"speed": 1.0}}
    tmp, cfg_path, cfg = _make_cfg(overrides)
    disk_before = cfg_path.read_text(encoding="utf-8")
    payloads: list[dict] = []
    signals: list[dict] = []
    try:
        with _LogCtx() as logs:
            dlg = SettingsDialog(cfg, on_save=payloads.append)
            dlg.saved.connect(signals.append)
            dlg.show()
            app.processEvents()
            dlg.set_field_value("brain.model", "deepseek-chat")
            dlg.set_field_value("brain.api_key", "sk-" + "b" * 32)
            dlg.set_field_value("voice.speed", 1.25)
            app.processEvents()
            check("dirty_status_after_edit",
                  "有未保存更改" in dlg._status.text(), f"status={dlg._status.text()!r}")
            dlg.save_button.click()
            app.processEvents()
        check("on_save_called_once", len(payloads) == 1, f"payloads={len(payloads)}")
        check("saved_signal_emitted_once", len(signals) == 1, f"signals={len(signals)}")
        payload = payloads[0] if payloads else {}
        check("payload_shape",
              payload.get("k") == "settings_save" and payload.get("version") == 1
              and payload.get("source") == "host.ui.settings"
              and payload.get("draft_only") is True,
              f"k={payload.get('k')} v={payload.get('version')} "
              f"source={payload.get('source')} draft_only={payload.get('draft_only')}")
        check("payload_changed_only_diff",
              set(payload.get("changed") or {}) ==
              {"brain.model", "brain.api_key", "voice.speed"},
              f"changed={sorted(payload.get('changed') or {})}")
        check("payload_values_typed",
              payload["changed"]["brain.model"] == "deepseek-chat"
              and payload["changed"]["brain.api_key"] == "sk-" + "b" * 32
              and payload["changed"]["voice.speed"] == 1.25,
              f"changed={payload.get('changed')}")
        check("payload_values_contains_all_implemented_fields",
              len(payload.get("values") or {}) == 62, f"values={len(payload.get('values') or {})}")
        check("payload_needs_restart_marks",
              set(payload.get("needs_restart") or []) ==
              {"brain.model", "brain.api_key", "voice.speed"},
              f"needs_restart={payload.get('needs_restart')}")
        check("payload_pages",
              payload.get("pages") == ["character", "llm", "voice", "senses", "chat", "about"],
              f"pages={payload.get('pages')}")
        check("dialog_accepted_and_closed",
              dlg.result() == int(QDialog.DialogCode.Accepted) and dlg.isVisible() is False,
              f"result={dlg.result()} visible={dlg.isVisible()}")
        check("save_log_says_bridge_persists",
              any("落盘由 on_save 接线侧事务完成" in line for line in logs.records),
              f"log={[line for line in logs.records if '保存：' in line][-1:]}")
        _close(dlg)
        check("save_does_not_write_config_file",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              f"{cfg_path.name} 保存前后字节相同")
        check("save_does_not_change_cfg_memory",
              cfg.get("brain.model") == "" and cfg.get("voice.speed") == 1.0,
              f"cfg.brain.model={cfg.get('brain.model')!r} cfg.voice.speed={cfg.get('voice.speed')}")
    finally:
        _cleanup_tmp(tmp)


def test_spy_cfg_proves_no_set_or_save() -> None:
    """关键证据：设置窗**从不**调 cfg.set()/cfg.save()（草稿模型，持久化留接线任务）。"""
    from host.ui.settings import SettingsDialog

    _ensure_app()
    spy = _SpyCfg(json.loads(json.dumps(DEFAULTS)))
    payloads: list[dict] = []
    dlg = SettingsDialog(spy, on_save=payloads.append)
    dlg.set_field_value("brain.model", "deepseek-chat")
    ok = dlg.save()
    check("spy_cfg_no_set_no_save_calls", spy.write_calls == [] and ok is True,
          f"write_calls={spy.write_calls} save_ok={ok}")
    check("spy_cfg_callback_got_payload",
          len(payloads) == 1 and payloads[0]["changed"] == {"brain.model": "deepseek-chat"},
          f"payloads={len(payloads)}")
    check("spy_cfg_used_readonly_get",
          set(SettingsDialog.schema_keys()).issubset(set(spy.get_calls)),
          f"get_calls={len(spy.get_calls)}（只读覆盖全部 {len(SettingsDialog.schema_keys())} 个 schema 键）")
    _close(dlg)


# --------------------------------------------------------------------------- #
# 5. 校验拦截
# --------------------------------------------------------------------------- #
def test_validation_blocks_bad_values() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    payloads: list[dict] = []
    try:
        dlg = SettingsDialog(cfg, on_save=payloads.append)
        dlg.show()
        app.processEvents()

        # ① URL 校验
        dlg.set_field_value("brain.base_url", "ftp://bad")
        ok = dlg.save()
        check("validation_blocks_bad_url",
              ok is False and payloads == []
              and any("brain.base_url" in error for error in dlg.last_errors),
              f"save={ok} errors={dlg.last_errors}")
        check("validation_keeps_dialog_open",
              dlg.isVisible() is True and dlg.result() != int(QDialog.DialogCode.Accepted),
              f"visible={dlg.isVisible()} result={dlg.result()}")

        # ② DeepSeek key 格式（真事故：多贴一段/贴错字段）
        dlg.set_field_value("brain.base_url", "https://api.deepseek.com/v1")
        dlg.set_field_value("brain.api_key", "abc-not-a-key")
        ok = dlg.save()
        check("validation_blocks_bad_deepseek_key",
              ok is False and payloads == []
              and any("brain.api_key" in error for error in dlg.last_errors),
              f"errors={dlg.last_errors}")

        # ③ 热键格式（本批只校验字符串，不注册）
        dlg.set_field_value("brain.api_key", "sk-" + "c" * 32)
        dlg.set_field_value("asr.hotkey", "Ctrl+")
        ok = dlg.save()
        check("validation_blocks_bad_hotkey",
              ok is False and payloads == []
              and any("asr.hotkey" in error for error in dlg.last_errors),
              f"errors={dlg.last_errors}")

        # ④ 必填
        dlg.set_field_value("asr.hotkey", "Ctrl+Shift+Space")
        dlg.set_field_value("persona.user_name", "   ")
        ok = dlg.save()
        check("validation_blocks_empty_required_field",
              ok is False and payloads == []
              and any("persona.user_name" in error for error in dlg.last_errors),
              f"errors={dlg.last_errors}")

        # ⑤ 数值范围由 spin 控件 clamp（不会把越界值带进 payload）
        dlg.set_field_value("brain.timeout_s", 99999)
        clamped = dlg.field_value("brain.timeout_s")
        check("spin_range_clamped", clamped == 600, f"timeout_s(99999)→{clamped}")

        # ⑥ 全部修正 → 保存通过
        dlg.set_field_value("persona.user_name", "用户")
        ok = dlg.save()
        check("validation_passes_after_fix", ok is True and len(payloads) == 1,
              f"save={ok} payloads={len(payloads)}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 6. 取消 / 无改动 / 恢复默认 / 密钥掩码 / probe 接口
# --------------------------------------------------------------------------- #
def test_cancel_and_no_change() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    payloads: list[dict] = []
    try:
        dlg = SettingsDialog(cfg, on_save=payloads.append)
        dlg.show()
        app.processEvents()
        ok = dlg.save()
        check("save_without_changes_no_callback",
              ok is False and payloads == [] and dlg.last_errors == []
              and "没有改动" in dlg._status.text(),
              f"save={ok} status={dlg._status.text()!r}")
        dlg.set_field_value("brain.model", "deepseek-chat")
        check("cancel_dirty_status",
              "有未保存更改" in dlg._status.text(), f"status={dlg._status.text()!r}")
        dlg.skip_discard_prompt = True          # 测试跳过确认框；真实路径会提示
        dlg.cancel_button.click()
        app.processEvents()
        check("cancel_discards_draft",
              payloads == [] and dlg.result() == int(QDialog.DialogCode.Rejected),
              f"payloads={len(payloads)} result={dlg.result()}")
        check("cancel_keeps_cfg_unchanged", cfg.get("brain.model") == "",
              f"cfg.brain.model={cfg.get('brain.model')!r}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_reset_current_page_defaults() -> None:
    from host.ui.settings import SettingsDialog, PAGES, dotted_get

    _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    payloads: list[dict] = []
    defaults = {key: dotted_get(DEFAULTS, key) for page in PAGES if page.implemented
                for key in (field.key for field in page.fields)}
    try:
        dlg = SettingsDialog(cfg, on_save=payloads.append)
        dlg.select_page("voice")
        dlg.set_field_value("voice.speed", 1.6)
        dlg.set_field_value("voice.mute", True)
        dlg.select_page("llm")
        dlg.set_field_value("brain.model", "draft-model")
        dlg.select_page("voice")
        dlg.reset_current_page()
        page_keys = [field.key for field in next(p for p in PAGES if p.key == "voice").fields]
        reset_bad = {key: (defaults[key], dlg.field_value(key)) for key in page_keys
                     if dlg.field_value(key) != defaults[key]}
        check("reset_restores_current_page_defaults", reset_bad == {}, f"bad={reset_bad}")
        check("reset_keeps_other_page_draft",
              dlg.field_value("brain.model") == "draft-model",
              f"brain.model={dlg.field_value('brain.model')!r}（LLM 页草稿未被重置）")
        check("reset_does_not_emit_payload", payloads == [], f"payloads={len(payloads)}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_secret_masking_and_reveal() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    try:
        dlg = SettingsDialog(cfg)
        row = dlg.field_widget("brain.api_key")
        check("secret_field_starts_masked",
              row.edit.echoMode() == QLineEdit.EchoMode.Password,
              f"echoMode={row.edit.echoMode()}")
        dlg.set_field_value("brain.api_key", "sk-" + "d" * 32)
        check("secret_value_roundtrip",
              dlg.field_value("brain.api_key") == "sk-" + "d" * 32)
        row.reveal_button.click()
        revealed = row.edit.echoMode() == QLineEdit.EchoMode.Normal
        row.reveal_button.click()
        remasked = row.edit.echoMode() == QLineEdit.EchoMode.Password
        check("secret_reveal_toggle", revealed and remasked,
              f"reveal={revealed} remask={remasked}")
        # 保存时密钥做清洗（去引号/空白），不把粘贴脏字符带进 payload
        payloads: list[dict] = []
        dlg2 = SettingsDialog(cfg, on_save=payloads.append)
        dlg2.set_field_value("brain.api_key", ' "sk-' + "d" * 32 + '" ')
        dlg2.save()
        cleaned = payloads[0]["changed"].get("brain.api_key") if payloads else None
        check("secret_cleaned_on_save", cleaned == "sk-" + "d" * 32, f"cleaned={cleaned!r}")
        _close(dlg)
        _close(dlg2)
    finally:
        _cleanup_tmp(tmp)


def test_llm_probe_interface_not_wired_by_default() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    calls: list[tuple] = []

    def fake_probe(base_url: str, api_key: str, model: str):
        calls.append((base_url, api_key, model))
        return True, "HTTP 200 首字节 5 ms（注入件，未联网）"

    try:
        dlg_default = SettingsDialog(cfg)
        check("probe_button_disabled_by_default",
              dlg_default._probe_button.isEnabled() is False
              and "tools/set_llm.py" in dlg_default._probe_button.toolTip(),
              f"enabled={dlg_default._probe_button.isEnabled()} "
              f"tooltip含tools/set_llm.py={('tools/set_llm.py' in dlg_default._probe_button.toolTip())}")
        _close(dlg_default)

        dlg = SettingsDialog(cfg, llm_probe=fake_probe)
        dlg.set_field_value("brain.base_url", "https://api.deepseek.com/v1")
        dlg.set_field_value("brain.model", "deepseek-chat")
        dlg.set_field_value("brain.api_key", "sk-" + "e" * 32)
        dlg._probe_button.click()
        app = _ensure_app()
        app.processEvents()
        check("probe_injected_called_with_connection_fields",
              calls == [("https://api.deepseek.com/v1", "sk-" + "e" * 32, "deepseek-chat")],
              f"calls={calls}")
        check("probe_result_rendered",
              "PASS" in dlg._probe_result.text() and "未联网" in dlg._probe_result.text(),
              f"result={dlg._probe_result.text()!r}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_on_save_exception_keeps_dialog_open() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})

    def boom(_payload):
        raise RuntimeError("模拟接线回调失败")

    try:
        dlg = SettingsDialog(cfg, on_save=boom)
        dlg.show()
        _ensure_app().processEvents()
        dlg.set_field_value("brain.model", "deepseek-chat")
        ok = dlg.save()
        check("callback_exception_blocks_accept",
              ok is False and dlg.isVisible() is True
              and "保存失败" in dlg._status.text()
              and "原值保留" in dlg._status.text(),
              f"save={ok} status={dlg._status.text()!r}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 7. 托盘「设置…」入口
# --------------------------------------------------------------------------- #
def test_tray_settings_entry() -> None:
    from host.ui.tray import TrayController

    _ensure_app()
    # 基线回归契约：默认仍是 4 项（test_ui_s6 的 tray_menu_items_exact 锁着）
    base = TrayController(muted=False)
    check("tray_default_stays_four_items_without_opener",
          _labels(base) == ["显示宠物", "打开聊天窗", "静音（口型照发、不写声卡）", "退出"]
          and base.settings_action is None,
          f"labels={_labels(base)}")
    signals: list[int] = []
    base.settings_requested.connect(lambda: signals.append(1))
    base.request_settings()
    check("tray_settings_signal_when_no_opener",
          signals == [1], f"signals={len(signals)}（仅发信号，不擅自实现）")

    opened: list[int] = []
    tray = TrayController(muted=False, settings_opener=lambda: opened.append(1))
    labels = _labels(tray)
    check("tray_settings_item_appears_after_opener_injected",
          labels == ["显示宠物", "打开聊天窗", "设置…", "静音（口型照发、不写声卡）", "退出"],
          f"labels={labels}")
    tray.settings_action.trigger()
    check("tray_settings_action_calls_opener", opened == [1], f"opened={len(opened)}")

    injected: list[int] = []
    tray2 = TrayController(muted=False)
    tray2.set_settings_opener(lambda: injected.append(1))
    check("tray_set_settings_opener_adds_item_lazily",
          tray2.settings_action is not None and "设置…" in _labels(tray2),
          f"labels={_labels(tray2)}")
    tray2.settings_action.trigger()
    check("tray_lazy_opener_called", injected == [1], f"injected={len(injected)}")


# --------------------------------------------------------------------------- #
# 8. 6 个待用户拍板点：只留接口，未擅自实现
# --------------------------------------------------------------------------- #
def test_pending_decisions_interface_only() -> None:
    import host.ui.settings as settings_mod
    import host.ui.tray as tray_mod
    from host.ui.settings import PENDING_DECISIONS, SettingsDialog

    _ensure_app()
    keys = [item["key"] for item in PENDING_DECISIONS]
    check("pending_decisions_all_six_listed",
          keys == ["theme", "hotkey", "apply_boundary", "pack", "crash_recovery", "clear_history"],
          f"keys={keys}")
    remaining_pending = [item for item in PENDING_DECISIONS if item["key"] != "theme"]
    check("pending_decisions_remaining_five_not_decided",
          all(item["status"] == "待用户拍板" for item in remaining_pending)
          and all(item["note"].strip() for item in PENDING_DECISIONS),
          "除 theme 已支持外，其余 5 项仍为 status=待用户拍板")
    check("theme_in_schema", "ui.theme" in SettingsDialog.schema_keys(),
          "ui.theme 已在设置窗暴露")
    tray_src = inspect.getsource(tray_mod)
    settings_src = inspect.getsource(settings_mod)
    check("no_global_hotkey_listener_implemented",
          "RegisterHotKey" not in tray_src and "import keyboard" not in settings_src
          and "pynput" not in settings_src,
          "无 RegisterHotKey / 键盘库（热键监听留批次 C）")
    check("no_autostart_registry_implemented",
          "import winreg" not in settings_src and "winreg" not in tray_src,
          "无注册表自启实现")
    tmp, _cfg_path, cfg = _make_cfg({})
    try:
        dlg = SettingsDialog(cfg)
        button_texts = [button.text() for button in dlg.findChildren(QPushButton)]
        check("no_clear_history_button_implemented",
              not any("清空" in text for text in button_texts),
              f"buttons={button_texts}")
        check("no_pack_or_crash_recovery_code_paths",
              "PyInstaller" not in settings_src and "subprocess" not in settings_src
              and "msvcrt" not in settings_src
              and "PyInstaller" not in tray_src,
              "本批无打包/崩溃恢复代码路径（notes 里只列待拍板说明）")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 9. 真实 config.json 不被触碰（结构 + 环境）
# --------------------------------------------------------------------------- #
def test_real_config_not_touched_and_offscreen() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    real_cfg = APP_ROOT / "config.json"
    mtime_before = real_cfg.stat().st_mtime_ns if real_cfg.exists() else None
    tmp, _cfg_path, cfg = _make_cfg({})
    try:
        dlg = SettingsDialog(cfg)
        dlg.set_field_value("brain.model", "deepseek-chat")
        dlg.save()
        _close(dlg)
        mtime_after = real_cfg.stat().st_mtime_ns if real_cfg.exists() else None
        check("real_config_json_untouched",
              mtime_before == mtime_after,
              f"真实 config.json mtime 未变（{real_cfg.name}；测试只用 _s6-tmp 临时配置）")
        check("no_exec_blocks_event_loop",
              ".exec(" not in inspect.getsource(SettingsDialog),
              "SettingsDialog 源码无 exec(（offscreen 测试不阻塞）")
        check("dialog_has_no_network_imports",
              "urllib" not in inspect.getsource(SettingsDialog)
              and "requests" not in inspect.getsource(SettingsDialog),
              "设置窗不联网（probe 走注入接口）")
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 10. 设置窗 ↔ pet.ready 服装同步的接线口径（用户 2026-12-08 反馈）
# --------------------------------------------------------------------------- #
def test_pet_ready_costume_wiring() -> None:
    """右键换装只重发 pet.ready：host 必须以 ready 的实际服装刷新设置窗。"""
    from host.ui.settings import SettingsDialog

    app_src = (APP_ROOT / "host" / "ui" / "app.py").read_text(encoding="utf-8")
    settings_src = inspect.getsource(SettingsDialog)
    check("settings_exposes_runtime_costume_api",
          callable(getattr(SettingsDialog, "note_runtime_costume", None))
          and callable(getattr(SettingsDialog, "note_pet_offline", None)),
          "SettingsDialog.note_runtime_costume / note_pet_offline")
    check("app_forwards_pet_ready_costume",
          'self.inbox.put({"k": "pet_assets"})' in app_src
          and "last_pet_costume" in app_src
          and "note_runtime_costume" in app_src,
          "pet_assets 仍是纯 ping；实际服装走 last_pet_costume() → 设置窗")
    check("app_reports_pet_offline_to_settings",
          'kind == "pet_offline"' in app_src
          and "async def _on_lost" in app_src
          and "note_pet_offline" in app_src,
          "pet 断线/进程死 → pet_offline → 设置窗撤掉成功态")
    check("app_syncs_settings_on_open",
          "_sync_from_disk" in app_src and 'source="open_settings"' in app_src,
          "打开设置窗先对齐磁盘最新值 + pet 实际服装（不等 1.5s）")
    check("disk_poll_respects_runtime_costume",
          "_runtime_costume" in settings_src
          and 'external.pop("models.active_costume"' in settings_src,
          "宠物在线时磁盘轮询不会把实际服装改回旧值")


def test_senses_chat_about_pages() -> None:
    """校验新补齐的后 3 页：感知与主动 / 聊天与显示 / 关于。"""
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({
        "senses": {"enabled": False, "interval_s": 5},
        "proactive": {"quiet_hours": ["23:30", "07:30"], "per_day_cap": 4},
        "ui": {"theme": "dark", "bubble_ttl_ms": 8000},
        "pet": {"scale": 1.5, "always_on_top": False, "fps": 90},
        "app": {"language": "ja_JP"},
    })
    opened_paths: list[Path] = []
    payloads: list[dict] = []
    try:
        dlg = SettingsDialog(cfg, on_save=payloads.append, path_opener=opened_paths.append)
        check("senses_values_loaded",
              dlg.field_value("senses.enabled") is False
              and dlg.field_value("senses.interval_s") == 5
              and dlg.field_value("proactive.quiet_hours") == ["23:30", "07:30"]
              and dlg.field_value("proactive.per_day_cap") == 4,
              f"quiet_hours={dlg.field_value('proactive.quiet_hours')!r}")
        check("chat_display_values_loaded",
              dlg.field_value("ui.theme") == "dark"
              and dlg.field_value("ui.bubble_ttl_ms") == 8000
              and dlg.field_value("pet.scale") == 1.5
              and dlg.field_value("pet.always_on_top") is False
              and dlg.field_value("pet.fps") == 90
              and dlg.field_value("app.language") == "ja_JP",
              f"theme={dlg.field_value('ui.theme')!r} scale={dlg.field_value('pet.scale')}")

        # quiet_hours 格式校验拦截
        dlg.set_field_value("proactive.quiet_hours", ["25:99", "08:00"])
        ok_bad = dlg.save()
        check("quiet_hours_invalid_blocked",
              ok_bad is False and any("proactive.quiet_hours" in err for err in dlg.last_errors),
              f"errors={dlg.last_errors}")
        dlg.set_field_value("proactive.quiet_hours", "01:00, 07:00")
        dlg.set_field_value("ui.theme", "system")
        ok_good = dlg.save()
        payload = payloads[-1] if payloads else {}
        check("senses_and_theme_save_payload",
              ok_good is True
              and payload.get("changed", {}).get("proactive.quiet_hours") == ["01:00", "07:00"]
              and payload.get("changed", {}).get("ui.theme") == "system"
              and "ui.theme" not in (payload.get("needs_restart") or [])
              and "proactive.quiet_hours" in (payload.get("needs_restart") or []),
              f"changed={payload.get('changed')} restart={payload.get('needs_restart')}")
        _close(dlg)

        # 关于页：只读展示 + 打开目录注入 + 恢复默认不报错
        dlg_about = SettingsDialog(cfg, path_opener=opened_paths.append)
        check("about_page_selectable", dlg_about.select_page("about") is True,
              f"current={dlg_about.current_page_key()}")
        dlg_about.about_open_config_button.click()
        dlg_about.about_open_logs_button.click()
        app.processEvents()
        check("about_path_opener_called", len(opened_paths) == 2,
              f"paths={[p.name for p in opened_paths]}")
        dlg_about.reset_current_page()
        check("about_reset_current_page_is_noop_hint",
              "只读信息" in dlg_about._status.text()
              and dlg_about._status.property("tone") != "error",
              f"status={dlg_about._status.text()!r}")
        _close(dlg_about)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
def main() -> int:
    print("M5 批次 A 设置窗自证（offscreen Qt；临时配置在 app/_s6-tmp；不弹真窗/不出声/不联网）")
    print("=" * 78)
    try:
        test_framework_and_pages()
        test_schema_covers_defaults()
        test_open_reads_config_readonly()
        test_save_draft_payload_and_no_disk_write()
        test_spy_cfg_proves_no_set_or_save()
        test_validation_blocks_bad_values()
        test_cancel_and_no_change()
        test_reset_current_page_defaults()
        test_secret_masking_and_reveal()
        test_llm_probe_interface_not_wired_by_default()
        test_on_save_exception_keeps_dialog_open()
        test_tray_settings_entry()
        test_pending_decisions_interface_only()
        test_real_config_not_touched_and_offscreen()
        test_pet_ready_costume_wiring()
        test_senses_chat_about_pages()
    finally:
        for leftover in list(_CREATED_TMP):
            shutil.rmtree(leftover, ignore_errors=True)
        _CREATED_TMP.clear()
    passed = sum(1 for ok, _name, _detail in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"settings tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"settings tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
