# -*- coding: utf-8 -*-
"""设置窗「角色与模型」页：``models.active_costume`` 服装下拉自证。

覆盖（**standalone / offscreen**：不弹真窗、不联网、临时 config + 临时模型目录，
绝不碰真实 ``config.json`` / ``resources/models_patched``）：

1. 下拉列出 ``<models_dir>/<active_character>/`` 下 3 个带 ``model.json`` 的服装，
   显示 ``outfit.json`` 中文名，当前值自动选中；
2. 改选后保存 payload：``changed`` 只含 ``models.active_costume``，值 = slug；
3. ``outfit.json`` 缺标签 → 回落显示 slug；
4. 模型目录不存在 / 扫描失败：不崩、下拉为空或保留当前值，打开不被阻塞；
5. 当前配置值不在本机列表（手改过）→ 保留原值并明确标注，保存不会静默改成第一套；
6. 切角色后重扫服装列表（旧值保留并标注），新列表可选。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_settings_costume_combo.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from pathlib import Path

# Qt 必须在 import PySide6 之前固定 offscreen（与 test_settings_s6 / test_ui_s6 同口径）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import QApplication, QComboBox                  # noqa: E402

from shared.config import ConfigManager                                # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 临时目录根必须放仓库内（与 test_settings_s6.py 同口径）。
_TMP_ROOT = APP_ROOT / "_s6-tmp"
_CREATED_TMP: list[Path] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_tmp_dir() -> Path:
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _TMP_ROOT / ("costume-combo-" + uuid.uuid4().hex[:10])
    path.mkdir()
    _CREATED_TMP.append(path)
    return path


def _cleanup_tmp(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    if path in _CREATED_TMP:
        _CREATED_TMP.remove(path)


def _make_models(tmp: Path, character: str, costumes: list[str]) -> Path:
    """造 ``tmp/models/<character>/<costume>/model.json``（model.json 只需存在）。"""
    models_dir = tmp / "models"
    for costume in costumes:
        costume_dir = models_dir / character / costume
        costume_dir.mkdir(parents=True, exist_ok=True)
        (costume_dir / "model.json").write_text("{}", encoding="utf-8")
    return models_dir


def _write_outfit(tmp: Path, costumes: dict[str, str]) -> Path:
    """造最小 ``outfit.json``（一个角色）。"""
    path = tmp / "outfit.json"
    path.write_text(json.dumps(
        {"characters": {"testchar": {"display": "测试角色", "costumes": costumes}}},
        ensure_ascii=False), encoding="utf-8")
    return path


def _make_cfg(tmp: Path, overrides: dict | None = None) -> ConfigManager:
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(overrides or {}, ensure_ascii=False), encoding="utf-8")
    return ConfigManager(cfg_path)


class _OutfitPath:
    """临时把模块常量 ``OUTFIT_LABELS_PATH`` 指向测试文件（不改真实 resources/outfit.json）。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.old = ""

    def __enter__(self) -> Path:
        from host.ui import settings as settings_mod
        self.old = settings_mod.OUTFIT_LABELS_PATH
        settings_mod.OUTFIT_LABELS_PATH = str(self.path)
        return self.path

    def __exit__(self, *_exc) -> None:                        # noqa: ANN002
        from host.ui import settings as settings_mod
        settings_mod.OUTFIT_LABELS_PATH = self.old


def _close(dlg) -> None:                                      # noqa: ANN001
    try:
        dlg.skip_discard_prompt = True
    except Exception:                                          # noqa: BLE001
        pass
    try:
        dlg.close()
    except Exception:                                          # noqa: BLE001
        pass
    dlg.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def _combo(dlg) -> QComboBox:                                 # noqa: ANN001
    widget = dlg.field_widget("models.active_costume")
    assert isinstance(widget, QComboBox), f"active_costume 控件类型={type(widget)!r}"
    return widget


def _items(combo: QComboBox) -> list[str]:
    return [combo.itemText(index) for index in range(combo.count())]


def _data(combo: QComboBox) -> list[str]:
    return [str(combo.itemData(index)) for index in range(combo.count())]


# --------------------------------------------------------------------------- #
# 1. 列表 3 套 + 中文标签 + 当前值选中
# --------------------------------------------------------------------------- #
def test_combo_lists_three_costumes_and_selects_current() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp = _make_tmp_dir()
    try:
        models_dir = _make_models(tmp, "testchar", ["combo_alpha", "combo_beta", "combo_gamma"])
        outfit = _write_outfit(tmp, {"combo_alpha": "甲服装", "combo_beta": "乙服装"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "combo_alpha",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                combo = _combo(dlg)
                check("costume_widget_is_combobox", True, "field_widget(active_costume)=QComboBox")
                check("costume_combo_lists_three", combo.count() == 3, f"items={_items(combo)}")
                check("costume_combo_uses_outfit_labels",
                      _items(combo) == ["甲服装", "乙服装", "combo_gamma"],
                      f"items={_items(combo)}（gamma 缺标签回落 slug）")
                check("costume_combo_data_is_slug",
                      _data(combo) == ["combo_alpha", "combo_beta", "combo_gamma"],
                      f"data={_data(combo)}")
                check("costume_current_value_selected",
                      combo.currentData() == "combo_alpha"
                      and dlg.field_value("models.active_costume") == "combo_alpha",
                      f"currentData={combo.currentData()!r} field_value="
                      f"{dlg.field_value('models.active_costume')!r}")
                check("costume_open_has_no_unsaved_changes",
                      dlg._has_unsaved_changes() is False,
                      f"status={dlg._status.text()!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 2. 改选 → payload.changed 含 models.active_costume（只有这一项）
# --------------------------------------------------------------------------- #
def test_change_selection_goes_into_changed_payload() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp = _make_tmp_dir()
    payloads: list[dict] = []
    try:
        models_dir = _make_models(tmp, "testchar", ["combo_alpha", "combo_beta", "combo_gamma"])
        outfit = _write_outfit(tmp, {"combo_alpha": "甲服装", "combo_beta": "乙服装"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "combo_alpha",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg, on_save=payloads.append)
            try:
                dlg.show()
                app.processEvents()
                combo = _combo(dlg)
                combo.setCurrentIndex(combo.findData("combo_beta"))
                app.processEvents()
                check("costume_edit_marks_dirty", dlg._has_unsaved_changes() is True
                      and dlg._status.text() == "有未保存更改",
                      f"status={dlg._status.text()!r}")
                ok = dlg.save()
                app.processEvents()
                payload = payloads[-1] if payloads else {}
                check("costume_save_returns_true", ok is True and len(payloads) == 1,
                      f"ok={ok} payloads={len(payloads)}")
                check("costume_changed_contains_key_only",
                      payload.get("changed") == {"models.active_costume": "combo_beta"},
                      f"changed={payload.get('changed')!r}")
                check("costume_payload_values_has_slug",
                      payload.get("values", {}).get("models.active_costume") == "combo_beta",
                      f"values={payload.get('values', {}).get('models.active_costume')!r}")
                check("costume_applies_without_restart_mark",
                      payload.get("needs_restart") == [],
                      f"needs_restart={payload.get('needs_restart')!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 3. 缺中文标签回落 slug
# --------------------------------------------------------------------------- #
def test_missing_outfit_label_falls_back_to_slug() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp = _make_tmp_dir()
    try:
        models_dir = _make_models(tmp, "testchar", ["combo_alpha", "combo_beta"])
        outfit = _write_outfit(tmp, {"combo_alpha": "甲服装"})   # beta 没登记
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "combo_alpha",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                combo = _combo(dlg)
                check("missing_label_falls_back_to_slug",
                      combo.itemText(combo.findData("combo_beta")) == "combo_beta",
                      f"text={combo.itemText(combo.findData('combo_beta'))!r}")
                check("present_label_still_chinese",
                      combo.itemText(combo.findData("combo_alpha")) == "甲服装",
                      f"text={combo.itemText(combo.findData('combo_alpha'))!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 4. 目录不存在 / 扫描失败：不崩；当前值保留（空值 → 空下拉）
# --------------------------------------------------------------------------- #
def test_missing_models_dir_does_not_crash() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp = _make_tmp_dir()
    try:
        missing_dir = tmp / "no-such-models"
        # 4a. 当前值非空：下拉为空 + 保留原值（明确标注）
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "legacy_slug",
                       "models_dir": str(missing_dir)},
        })
        dlg = SettingsDialog(cfg)
        try:
            combo = _combo(dlg)
            check("missing_dir_dialog_opens", True, "目录不存在仍能构造设置窗")
            check("missing_dir_preserves_current_value",
                  combo.count() == 1 and combo.currentData() == "legacy_slug"
                  and dlg.field_value("models.active_costume") == "legacy_slug",
                  f"items={_items(combo)} current={combo.currentData()!r}")
            check("missing_dir_marks_current_as_not_found",
                  "本机未找到" in combo.itemText(0),
                  f"text={combo.itemText(0)!r}")
        finally:
            _close(dlg)

        # 4b. 当前值为空：下拉为空（不自动选第一套）
        cfg_empty = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "",
                       "models_dir": str(missing_dir)},
        })
        dlg_empty = SettingsDialog(cfg_empty)
        try:
            combo_empty = _combo(dlg_empty)
            check("missing_dir_empty_current_empty_combo",
                  combo_empty.count() == 0
                  and dlg_empty.field_value("models.active_costume") == "",
                  f"count={combo_empty.count()} current="
                  f"{dlg_empty.field_value('models.active_costume')!r}")
        finally:
            _close(dlg_empty)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 5. 配置值不在列表：保留原值，保存不静默改成第一套
# --------------------------------------------------------------------------- #
def test_unknown_current_value_is_preserved_not_replaced() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp = _make_tmp_dir()
    payloads: list[dict] = []
    try:
        models_dir = _make_models(tmp, "testchar", ["combo_alpha", "combo_beta"])
        outfit = _write_outfit(tmp, {"combo_alpha": "甲服装", "combo_beta": "乙服装"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "hand_edited_slug",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg, on_save=payloads.append)
            try:
                combo = _combo(dlg)
                check("unknown_current_kept_in_list",
                      combo.currentData() == "hand_edited_slug"
                      and "hand_edited_slug" in " ".join(_items(combo)),
                      f"items={_items(combo)}")
                check("unknown_current_no_fake_change",
                      dlg._has_unsaved_changes() is False,
                      f"status={dlg._status.text()!r}")
                check("unknown_current_save_no_changed_payload",
                      dlg.save() is False and payloads == [],
                      f"payloads={payloads}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 6. 同角色两套服装中文名相同：仍可切换（按 index 跟踪，不靠文本）
# --------------------------------------------------------------------------- #
def test_duplicate_labels_still_switchable() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp = _make_tmp_dir()
    try:
        models_dir = _make_models(tmp, "testchar", ["combo_twin_a", "combo_twin_b"])
        outfit = _write_outfit(tmp, {"combo_twin_a": "联动", "combo_twin_b": "联动"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar", "active_costume": "combo_twin_a",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                combo = _combo(dlg)
                check("duplicate_labels_both_listed",
                      _data(combo) == ["combo_twin_a", "combo_twin_b"]
                      and _items(combo) == ["联动", "联动"],
                      f"items={_items(combo)} data={_data(combo)}")
                combo.setCurrentIndex(combo.findData("combo_twin_b"))
                check("duplicate_labels_switch_value",
                      dlg.field_value("models.active_costume") == "combo_twin_b",
                      f"value={dlg.field_value('models.active_costume')!r}")
                check("duplicate_labels_mark_dirty",
                      dlg._has_unsaved_changes() is True,
                      f"status={dlg._status.text()!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 7. 切角色后重扫；旧值保留，新列表可选
# --------------------------------------------------------------------------- #
def test_character_switch_rescans_costume_combo() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp = _make_tmp_dir()
    payloads: list[dict] = []
    try:
        models_dir = _make_models(tmp, "char_one", ["combo_alpha"])
        _make_models(tmp, "char_two", ["combo_delta"])
        outfit = _write_outfit(tmp, {"combo_alpha": "甲服装", "combo_delta": "丁服装"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "char_one", "active_costume": "combo_alpha",
                       "models_dir": str(models_dir)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg, on_save=payloads.append)
            try:
                dlg.show()
                app.processEvents()
                combo = _combo(dlg)
                check("character_one_initial_choice",
                      _data(combo) == ["combo_alpha"], f"data={_data(combo)}")
                dlg.set_field_value("models.active_character", "char_two")
                app.processEvents()
                check("character_switch_rescans",
                      _data(combo)[0] == "combo_delta" and "combo_alpha" in _data(combo),
                      f"data={_data(combo)}")
                check("character_switch_preserves_old_costume",
                      combo.currentData() == "combo_alpha"
                      and dlg.field_value("models.active_costume") == "combo_alpha",
                      f"current={combo.currentData()!r}")
                combo.setCurrentIndex(combo.findData("combo_delta"))
                app.processEvents()
                dlg.save()
                app.processEvents()
                changed = payloads[-1].get("changed", {}) if payloads else {}
                check("character_switch_save_changed",
                      changed.get("models.active_character") == "char_two"
                      and changed.get("models.active_costume") == "combo_delta",
                      f"changed={changed!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_external_costume_change_syncs_when_clean() -> None:
    """设置窗打开后，宠物右键换装写盘 → 设置窗自动同步（无草稿时）。"""
    from host.ui.settings import SettingsDialog
    tmp = _make_tmp_dir()
    try:
        models = _make_models(tmp, "testchar", ["casual", "winter"])
        outfit = _write_outfit(tmp, {"casual": "常服", "winter": "冬季"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar",
                       "active_costume": "casual",
                       "models_dir": str(models)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                dlg.show()
                _ensure_app().processEvents()
                check("external_sync_initial",
                      dlg._costume_combo.currentData() == "casual",
                      f"current={dlg._costume_combo.currentData()!r}")
                ext = ConfigManager(cfg.path)
                ext.set("models.active_costume", "winter")
                ext.save()
                dlg._sync_from_disk()
                _ensure_app().processEvents()
                check("external_sync_after_switch",
                      dlg._costume_combo.currentData() == "winter",
                      f"current={dlg._costume_combo.currentData()!r}")
                check("external_sync_status",
                      "已同步" in (dlg._status.text() if dlg._status else ""),
                      f"status={dlg._status.text() if dlg._status else ''!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_pet_ready_costume_syncs_without_disk_write() -> None:
    """pet.ready 报来的实际服装 → 设置窗即时刷新（不等 config.json 写盘）。

    真机场景（2026-12-08 用户反馈）：右键菜单换装走 pet 自己的 ``_switch_costume``，
    host 只收到新的 ``pet.ready``；若此时 pet 写 config 失败/滞后，只靠 1.5s 磁盘轮询
    设置窗不会变。这里模拟“只收到 pet.ready、磁盘仍是旧服装”，验证：
    1. 下拉/字段值/基线都按实际服装刷新，且不产生「有未保存更改」；
    2. 磁盘轮询不会把实际服装改回旧值；
    3. 宠物崩溃断线 → 成功态提示改成警告，并交回磁盘口径（旧服装）。
    """
    from host.ui.settings import SettingsDialog
    tmp = _make_tmp_dir()
    try:
        models = _make_models(tmp, "testchar", ["casual", "winter"])
        outfit = _write_outfit(tmp, {"casual": "常服", "winter": "冬季"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar",
                       "active_costume": "casual",
                       "models_dir": str(models)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                dlg.show()
                _ensure_app().processEvents()
                ok = dlg.note_runtime_costume("winter", source="pet_ready")
                _ensure_app().processEvents()
                check("pet_ready_costume_sync_returns_true", ok is True, f"ok={ok}")
                check("pet_ready_costume_updates_combo",
                      dlg._costume_combo.currentData() == "winter"
                      and dlg.field_value("models.active_costume") == "winter",
                      f"current={dlg._costume_combo.currentData()!r}")
                check("pet_ready_costume_updates_baseline",
                      dlg.initial_values().get("models.active_costume") == "winter"
                      and dlg._has_unsaved_changes() is False,
                      f"initial={dlg.initial_values().get('models.active_costume')!r} "
                      f"dirty={dlg._has_unsaved_changes()}")
                check("pet_ready_costume_status_success",
                      "已同步宠物当前服装" in dlg._status.text()
                      and dlg._status.property("tone") == "success",
                      f"status={dlg._status.text()!r}")
                # 模拟 pet 写盘还没落地/失败：磁盘仍是 casual
                disk = ConfigManager(cfg.path)
                check("pet_ready_costume_disk_still_old",
                      disk.get("models.active_costume") == "casual",
                      f"disk={disk.get('models.active_costume')!r}")
                # 1.5s 磁盘轮询不能把实际服装改回去
                dlg._sync_from_disk()
                _ensure_app().processEvents()
                check("disk_poll_keeps_runtime_costume",
                      dlg._costume_combo.currentData() == "winter",
                      f"current={dlg._costume_combo.currentData()!r}")
                # 宠物崩溃/进程死：成功态改成警告；交回磁盘口径
                dlg.note_pet_offline("pet process died")
                check("pet_offline_replaces_success_status",
                      "宠物进程已断开" in dlg._status.text()
                      and dlg._status.property("tone") == "warning",
                      f"status={dlg._status.text()!r}")
                dlg._sync_from_disk()
                _ensure_app().processEvents()
                check("pet_offline_falls_back_to_disk_costume",
                      dlg._costume_combo.currentData() == "casual",
                      f"current={dlg._costume_combo.currentData()!r}")
                # 宠物 watchdog 重启后重发 pet.ready（服装未变）→ 撤掉断线警告
                ok_back = dlg.note_runtime_costume("casual", source="pet_ready")
                check("pet_ready_after_offline_clears_warning",
                      ok_back is True
                      and "宠物已恢复" in dlg._status.text()
                      and dlg._status.property("tone") == "success",
                      f"ok={ok_back} status={dlg._status.text()!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_pet_ready_costume_does_not_overwrite_draft() -> None:
    """有未保存草稿时，pet.ready 的实际服装只警告、不覆盖用户编辑。"""
    from host.ui.settings import SettingsDialog
    tmp = _make_tmp_dir()
    try:
        models = _make_models(tmp, "testchar", ["casual", "winter"])
        outfit = _write_outfit(tmp, {"casual": "常服", "winter": "冬季"})
        cfg = _make_cfg(tmp, {
            "models": {"active_character": "testchar",
                       "active_costume": "casual",
                       "models_dir": str(models)},
        })
        with _OutfitPath(outfit):
            dlg = SettingsDialog(cfg)
            try:
                dlg.show()
                _ensure_app().processEvents()
                dlg.set_field_value("persona.user_name", "草稿用户")
                _ensure_app().processEvents()
                check("draft_marked_dirty", dlg._has_unsaved_changes() is True,
                      f"status={dlg._status.text()!r}")
                ok = dlg.note_runtime_costume("winter", source="pet_ready")
                check("draft_not_overwritten_by_pet_ready",
                      ok is False
                      and dlg._costume_combo.currentData() == "casual"
                      and dlg.field_value("persona.user_name") == "草稿用户",
                      f"ok={ok} costume={dlg._costume_combo.currentData()!r}")
                check("draft_warning_mentions_unsaved",
                      "有未保存草稿" in dlg._status.text(),
                      f"status={dlg._status.text()!r}")
            finally:
                _close(dlg)
    finally:
        _cleanup_tmp(tmp)


def test_model3_json_costume_is_listed() -> None:
    """设置下拉与右键同源：只有 *.model3.json 的服装也必须出现。"""
    from host.ui.settings import costume_options
    tmp = _make_tmp_dir()
    try:
        models = _make_models(tmp, "testchar", ["model_json"])
        model3 = models / "testchar" / "model3_only"
        model3.mkdir(parents=True)
        (model3 / "model3_only.model3.json").write_text("{}", encoding="utf-8")
        outfit = _write_outfit(tmp, {"model_json": "旧格式", "model3_only": "新格式"})
        with _OutfitPath(outfit):
            options = costume_options("testchar", str(models))
        slugs = [slug for slug, _label in options]
        check("model3_costume_included", slugs == ["model3_only", "model_json"],
              f"slugs={slugs!r}")
        check("model3_costume_label", dict(options).get("model3_only") == "新格式",
              f"options={options!r}")
    finally:
        _cleanup_tmp(tmp)


def main() -> int:
    print("设置窗服装下拉自证（offscreen Qt；临时 config + 临时模型目录，不碰真实资源）")
    print("=" * 78)
    try:
        test_combo_lists_three_costumes_and_selects_current()
        test_change_selection_goes_into_changed_payload()
        test_missing_outfit_label_falls_back_to_slug()
        test_missing_models_dir_does_not_crash()
        test_unknown_current_value_is_preserved_not_replaced()
        test_duplicate_labels_still_switchable()
        test_character_switch_rescans_costume_combo()
        test_external_costume_change_syncs_when_clean()
        test_pet_ready_costume_syncs_without_disk_write()
        test_pet_ready_costume_does_not_overwrite_draft()
        test_model3_json_costume_is_listed()
    finally:
        for leftover in list(_CREATED_TMP):
            shutil.rmtree(leftover, ignore_errors=True)
        _CREATED_TMP.clear()
    passed = sum(1 for ok, _name, _detail in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"settings costume combo tests: ALL PASS（{total} 项）")
        return 0
    failed = [_name for ok, _name, _detail in _RESULTS if not ok]
    print(f"settings costume combo tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
