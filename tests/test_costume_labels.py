# -*- coding: utf-8 -*-
"""P1-8 服装标签自证：74 套菜单显示中文名 / 缺标签回落 slug + warning / 菜单顺序唯一性。

基线（commit 865acb0）::

    resources/outfit.json 里 mashiro 有 59 条 slug→中文名，模型目录 74 套；
    缺标签的 4 套 = dream_festival_5_ur / live_event_318_ur / live_event_326_r /
    live_event_334_ur；event_203_story_02 的标签被错填成 slug。

本测试覆盖两件事（都必须是「菜单显示」而不是「JSON 里写了」）::

1. 生产数据：74/74 有中文名（59 套基线标签 + P1-8 补的 12 套 + 74 套包新增 3 套），event_203_story_02
   不再是 slug；菜单文本/顺序/唯一性/当前打勾/回调 slug 全对；
2. 回落分支：把 59 条基线标签喂给 74 套目录（模拟 4 套缺失）→ 4 套 label==slug、
   fallback=True 且 warning 点名 15 套；目录改名 → 同样回落 + warning。
   这样「以后又有人加模型没登记」也不会出现空菜单项或把 slug 当中文名。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_costume_labels.py
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

from pet.modelinfo import (                          # noqa: E402
    CostumeEntry,
    list_costume_entries,
    list_costumes,
    load_outfit_labels,
)

MODELS_DIR = APP_ROOT / "resources" / "models_patched"
OUTFIT = APP_ROOT / "resources" / "outfit.json"
CHARACTER = "mashiro"

#: 基线 59 条标签之外、后续补齐的 15 套（12 套 P1-8 + 74 套包新增 3 套；名称待官方标题核对）
NEW_LABELS = (
    "2021af", "2022_furisode", "2024_furisode", "arbeit_2023",
    "event_119_story_01", "event_132_story_01", "event_194_story_01",
    "event_203_story_01", "event_272_story_01", "event_340_story_01",
    "special_5th", "swim_swit",
    "event_266_story_01", "live_event_340_ur", "live_event_345_sr",
)

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    ok = got == want
    print("  [%s] %s = %r (want %r)" % ("PASS" if ok else "FAIL", label, got, want))
    if not ok:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    ok = bool(value)
    print("  [%s] %s = %r" % ("PASS" if ok else "FAIL", label, value))
    if not ok:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


@contextmanager
def _temp_dir(prefix: str = "costume-labels-"):
    """仓库内临时目录（不用 tempfile：DSH 沙箱下 mkdtemp 目录可能同进程不可写）。"""
    base = APP_ROOT / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def _capture_warnings(logger_name: str = "pet.modelinfo"):
    """捕获指定 logger 的 WARNING 记录（不动全局 logging 配置）。"""
    records: list[logging.LogRecord] = []

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger(logger_name)
    handler = _Handler(level=logging.WARNING)
    old_level, old_disabled = logger.level, logger.disabled
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    logger.disabled = False
    try:
        yield records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.disabled = old_disabled


def _warning_texts(records: list[logging.LogRecord]) -> list[str]:
    return [record.getMessage() for record in records]


def _write_outfit(path: Path, labels: dict[str, str], character: str = CHARACTER) -> Path:
    path.write_text(
        json.dumps(
            {"characters": {character: {"display": "仓田真白", "costumes": labels}}},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _write_min_model(costume_dir: Path) -> None:
    costume_dir.mkdir(parents=True, exist_ok=True)
    (costume_dir / "model.json").write_text(
        json.dumps(
            {
                "model": "data/model.moc",
                "textures": ["data/textures/texture_00.png"],
                "motions": {},
                "expressions": [],
            }
        ),
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- #
# 1) 生产数据：74 套都有中文名（59 基线 + 补的 15 套）
# --------------------------------------------------------------------------- #
def test_production_74_labels() -> None:
    labels = load_outfit_labels(CHARACTER)
    slugs = list_costumes(CHARACTER, str(MODELS_DIR))
    check("模型目录 74 套", len(slugs), 74)
    check("outfit.json 74 条标签", len(labels), 74)
    check("目录与标签同集合", sorted(labels) == sorted(slugs), True)

    baseline = [slug for slug in slugs if slug not in NEW_LABELS]
    check("基线 59 套（74 - 15 套新增标签）", len(baseline), 59)
    baseline_ok = [
        slug for slug in baseline
        if labels.get(slug, "").strip() and labels[slug].strip() != slug
    ]
    check("基线 59/74 显示中文名（非 slug）", len(baseline_ok), 59)

    entries = list_costume_entries(CHARACTER, str(MODELS_DIR))
    check("菜单条目 74 项", len(entries), 74)
    check("74 项全部非回落", sum(1 for item in entries if not item.fallback), 74)
    check("74 项 label 都不是 slug", [item.slug for item in entries if item.label == item.slug], [])
    check("label 唯一（不会出现两个同名菜单项）",
          len({item.label for item in entries}), 74)

    with _capture_warnings() as records:
        list_costume_entries(CHARACTER, str(MODELS_DIR))
    check("生产标签完整时不打 warning", _warning_texts(records), [])


def test_four_new_labels_present() -> None:
    labels = load_outfit_labels(CHARACTER)
    for slug in NEW_LABELS:
        check_true(f"{slug} 已补标签", bool(labels.get(slug, "").strip()))
        check_true(f"{slug} 标签不是 slug", labels.get(slug) != slug)


def test_event_203_story_02_label_fixed() -> None:
    labels = load_outfit_labels(CHARACTER)
    label = labels.get("event_203_story_02", "")
    check("event_203_story_02 有标签", bool(label), True)
    check_true("event_203_story_02 标签 ≠ slug", label != "event_203_story_02")
    entries = {item.slug: item for item in list_costume_entries(CHARACTER, str(MODELS_DIR))}
    check("event_203_story_02 不回落到 slug", entries["event_203_story_02"].fallback, False)


# --------------------------------------------------------------------------- #
# 2) 回落分支：15 套缺标签 → slug + warning（模拟 P1-8 之前的状态）
# --------------------------------------------------------------------------- #
def test_four_missing_labels_fall_back_with_warning() -> None:
    labels = load_outfit_labels(CHARACTER)
    baseline = {slug: label for slug, label in labels.items() if slug not in NEW_LABELS}
    check("临时 outfit 只保留 59 条基线标签", len(baseline), 59)

    with _temp_dir("outfit-59-") as tmp:
        outfit = _write_outfit(tmp / "outfit.json", baseline)
        with _capture_warnings() as records:
            entries = list_costume_entries(
                CHARACTER, str(MODELS_DIR), outfit_path=str(outfit)
            )
        by_slug = {item.slug: item for item in entries}
        check("仍有 74 个菜单项（缺标签不丢项）", len(entries), 74)
        for slug in NEW_LABELS:
            check(f"{slug} 回落 label=slug", by_slug[slug].label, slug)
            check(f"{slug} fallback=True", by_slug[slug].fallback, True)
        check("59 套基线仍显示中文名",
              sum(1 for item in entries if not item.fallback and item.label != item.slug), 59)

        texts = _warning_texts(records)
        check("恰好 1 条聚合 warning（点名 15 套）", len(texts), 1)
        check_true("warning 是 warning 级别", bool(records) and records[0].levelno == logging.WARNING)
        for slug in NEW_LABELS:
            check_true(f"warning 点名 {slug}", slug in texts[0] if texts else False)
        check("warning 含「回落显示 slug」",
              "回落显示 slug" in texts[0] if texts else False, True)


def test_renamed_dir_falls_back_to_slug_with_warning() -> None:
    """目录改名/新增模型没登记 → 菜单显示 slug（不空白、不显示 None）+ warning。"""
    with _temp_dir("renamed-") as tmp:
        models_dir = tmp / "models"
        renamed = "mashiro_live_event_999_ur"
        _write_min_model(models_dir / CHARACTER / renamed)
        labels = load_outfit_labels(CHARACTER)
        # 用生产 outfit 当标签源：新 slug 不在映射里
        with _capture_warnings() as records:
            entries = list_costume_entries(
                CHARACTER, str(models_dir), outfit_path=str(OUTFIT)
            )
        check("改名目录仍出现 1 项", len(entries), 1)
        check("显示名回落 slug", entries[0].label, renamed)
        check("fallback=True", entries[0].fallback, True)
        check_true("slug 不变（回调/换装身份仍是目录名）", entries[0].slug == renamed)
        check("1 条 warning", len(_warning_texts(records)), 1)
        check_true("warning 点名改名后的 slug",
                   renamed in _warning_texts(records)[0])
        check_true("改名 slug 不在原标签表里", renamed not in labels)


# --------------------------------------------------------------------------- #
# 3) 菜单：中文名 + 顺序 + 唯一性 + 当前打勾 + 回调拿到 slug
# --------------------------------------------------------------------------- #
def test_menu_shows_labels_with_order_and_uniqueness() -> None:
    try:
        from PySide6.QtWidgets import QApplication
    except Exception as exc:                            # noqa: BLE001 - 无 Qt 环境跳过 GUI 部分
        print(f"  （无 PySide6/Qt：跳过菜单 GUI 用例：{exc}）")
        return

    from pet.render.stub import StubRenderer
    from pet.window import PetWindow

    app = QApplication.instance() or QApplication([])
    entries = list_costume_entries(CHARACTER, str(MODELS_DIR))
    active = entries[10].slug
    selected: list[str] = []

    def _provider():
        return list(entries), active

    window = PetWindow(
        StubRenderer(),
        bridge=None,
        fit_to_model=False,
        costume_provider=_provider,
        on_switch_costume=lambda name: selected.append(str(name)),
        click_schedule=lambda _ms, _fn: None,
    )
    try:
        menu, actions = window._build_context_menu()
        top_labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        check_true("顶层菜单含「服装」", "服装" in top_labels)
        costume_menu = actions.get("costume_menu")
        check_true("actions 里有 costume_menu", costume_menu is not None)
        actions_list = costume_menu.actions()

        check("菜单项数 = 74", len(actions_list), 74)
        check("菜单文本 = 中文名（按 slug 排序）",
              [a.text() for a in actions_list], [item.label for item in entries])
        check("菜单顺序 = 目录 slug 排序",
              [a.data() for a in actions_list], [item.slug for item in entries])
        texts = [a.text() for a in actions_list]
        check("菜单文本唯一", len(set(texts)), len(texts))
        check("菜单 data（slug）唯一", len({a.data() for a in actions_list}), 74)
        check("当前服装只打勾 1 项",
              [a.isChecked() for a in actions_list].count(True), 1)
        checked = [a for a in actions_list if a.isChecked()][0]
        check("打勾项 = 当前 slug", checked.data(), active)
        check_true("菜单项都 checkable", all(a.isCheckable() for a in actions_list))

        # 选中非当前项 → 回调必须拿到 slug（不是中文名）
        target = actions_list[3]
        window._handle_menu_choice(target, actions)
        check("回调拿 slug（不是 label）", selected, [entries[3].slug])
    finally:
        window.deleteLater()
        app.processEvents()


def test_window_normalizes_legacy_and_entry_forms() -> None:
    """旧 provider（纯字符串）/新 provider（tuple/CostumeEntry）都应工作，且按 slug 去重。"""
    from pet.window import _normalize_costume_entries

    with _capture_warnings("pet.window") as records:
        got = _normalize_costume_entries(
            [
                "casual",
                ("dream_festival_5_ur", "梦限5"),
                CostumeEntry("live_default", "队服"),
                ("dream_festival_5_ur", "重复"),
                "",
                ("", "空 slug"),
            ]
        )
    check("统一成 (slug,label) 且去重", got, [
        ("casual", "casual"),
        ("dream_festival_5_ur", "梦限5"),
        ("live_default", "队服"),
    ])
    check("重复 slug 有 warning", len(_warning_texts(records)), 1)
    check_true("warning 点名重复 slug",
               "dream_festival_5_ur" in _warning_texts(records)[0])


def main() -> int:
    print("== P1-8 服装标签：74 套中文名 / 回落 warning / 菜单顺序唯一性 ==")
    test_production_74_labels()
    test_four_new_labels_present()
    test_event_203_story_02_label_fixed()
    test_four_missing_labels_fall_back_with_warning()
    test_renamed_dir_falls_back_to_slug_with_warning()
    test_menu_shows_labels_with_order_and_uniqueness()
    test_window_normalizes_legacy_and_entry_forms()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("costume labels self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
