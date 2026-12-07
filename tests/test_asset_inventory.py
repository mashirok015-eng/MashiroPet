# -*- coding: utf-8 -*-
"""P1-8 资产清单自证：74 套、字段齐全、无缺失、与安装记录逐套对上。

覆盖::

1. ``tools/asset_inventory.py`` 扫 ``resources/models_patched/mashiro/*/model.json``
   得到 74 套；每套都有 entry / 主 MOC sha256+size / 贴图 / 物理 / 动作 & 表情计数 /
   服装聚合 sha（复用 ``tools.packaging.models._entries_digest``）；
2. 所有清单引用文件都存在（``missing_files == []``），主 MOC / 贴图 / 物理的
   size 与 sha256 现场复核；
3. 已提交的 ``docs/asset-inventory.json`` 与现扫描结果一致（防止文档过期）；
4. ``--check`` 与安装记录 ``resources/models_patched/.mashiropet/mashiro.json``
   74/74 一致（聚合 sha / 文件数 / 字节数 / 动作 / 表情），并能识别人为漂移；
5. 没有安装记录时按「跳过」处理（不把可选依赖当失败）。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_asset_inventory.py
"""

from __future__ import annotations

import copy
import json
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

from tools import asset_inventory as inventory_tool       # noqa: E402
from tools.packaging.jsonio import sha256_file             # noqa: E402

MODELS_DIR = APP_ROOT / "resources" / "models_patched"
CHARACTER = "mashiro"
DOC_PATH = APP_ROOT / "docs" / "asset-inventory.json"

_REQUIRED_FIELDS = {
    "slug", "entry", "format", "moc_format", "moc", "textures", "physics",
    "motion_count", "motion_groups", "expression_count", "files", "bytes",
    "aggregate_sha256", "missing_files",
}

FAILS: list[str] = []
_CACHE: dict | None = None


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
def _temp_dir(prefix: str = "asset-inv-"):
    base = APP_ROOT / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _inventory() -> dict:
    """扫描一次，多个用例共享（97 MB 模型树，避免重复 sha）。"""
    global _CACHE
    if _CACHE is None:
        _CACHE = inventory_tool.build_inventory(str(MODELS_DIR), CHARACTER)
    return _CACHE


# --------------------------------------------------------------------------- #
# 1) 顶层：74 套 / 字段 / 排序 / 唯一性 / 无缺失
# --------------------------------------------------------------------------- #
def test_inventory_counts_and_shape() -> None:
    inv = _inventory()
    check("schema", inv.get("schema"), inventory_tool.SCHEMA)
    check("角色", inv["source"]["character"], CHARACTER)
    check("ok=True", inv.get("ok"), True)
    check("counts.costumes", inv["counts"]["costumes"], 74)
    check("清单条目数", len(inv["costumes"]), 74)
    check("counts.missing_files", inv["counts"]["missing_files"], 0)
    slugs = [item["slug"] for item in inv["costumes"]]
    check("slug 唯一", len(set(slugs)), 74)
    check("slug 按目录名排序", slugs, sorted(slugs, key=str.casefold))
    check("counts.files 与逐套相加一致",
          inv["counts"]["files"], sum(item["files"] for item in inv["costumes"]))
    check("counts.bytes 与逐套相加一致",
          inv["counts"]["bytes"], sum(item["bytes"] for item in inv["costumes"]))
    check("texture_slots = 74×2", inv["counts"]["texture_slots"], 148)
    check("74 套都有物理", inv["counts"]["physics"], 74)
    check("74 套都有主 MOC", inv["counts"]["moc"], 74)


def test_every_costume_fields_complete() -> None:
    inv = _inventory()
    for item in inv["costumes"]:
        slug = item["slug"]
        missing_fields = sorted(_REQUIRED_FIELDS - set(item))
        check(f"{slug} 字段齐全", missing_fields, [])
        check(f"{slug} 无缺失文件", item["missing_files"], [])
        check_true(f"{slug} entry=model.json", item["entry"] == "model.json")
        check_true(f"{slug} format=cubism2", item["format"] == "cubism2")
        check_true(f"{slug} moc_format=moc", item["moc_format"] == "moc")

        costume_dir = MODELS_DIR / CHARACTER / slug
        moc = item["moc"] or {}
        check_true(f"{slug} 主 MOC 有 path/size/sha256",
                   bool(moc.get("path")) and int(moc.get("size", 0)) > 0
                   and len(str(moc.get("sha256", ""))) == 64)
        moc_path = costume_dir / str(moc.get("path", ""))
        check_true(f"{slug} 主 MOC 文件存在", moc_path.is_file())
        if moc_path.is_file():
            check(f"{slug} 主 MOC size", moc.get("size"), moc_path.stat().st_size)
            check(f"{slug} 主 MOC sha256", moc.get("sha256"), sha256_file(moc_path))

        check_true(f"{slug} 有贴图", len(item["textures"]) >= 1)
        for texture in item["textures"]:
            tex_path = costume_dir / str(texture["path"])
            check_true(f"{slug}/{texture['path']} 存在", tex_path.is_file())
            if tex_path.is_file():
                check(f"{slug}/{texture['path']} size",
                      texture["size"], tex_path.stat().st_size)
                check(f"{slug}/{texture['path']} sha256",
                      texture["sha256"], sha256_file(tex_path))

        physics = item["physics"] or {}
        check_true(f"{slug} 有物理", bool(physics.get("path")))
        phys_path = costume_dir / str(physics.get("path", ""))
        check_true(f"{slug} 物理文件存在", phys_path.is_file())
        if phys_path.is_file():
            check(f"{slug} 物理 size", physics["size"], phys_path.stat().st_size)
            check(f"{slug} 物理 sha256", physics["sha256"], sha256_file(phys_path))

        check_true(f"{slug} 有动作（motion_count>0）", int(item["motion_count"]) > 0)
        check_true(f"{slug} 动作组计数 ≥ 动作文件数",
                   int(item["motion_groups"]) >= int(item["motion_count"]))
        check_true(f"{slug} 有表情（expression_count>0）", int(item["expression_count"]) > 0)
        check_true(f"{slug} 文件数>0", int(item["files"]) > 0)
        check_true(f"{slug} 字节数>0", int(item["bytes"]) > 0)
        check_true(f"{slug} 聚合 sha 是 64 位 hex",
                   len(str(item["aggregate_sha256"])) == 64
                   and all(c in "0123456789abcdef" for c in item["aggregate_sha256"]))


def test_friend_only_costume_evidence() -> None:
    """06_ASSET_COMPARE.md 的 dream_festival_5_ur 证据（810,880 B / dd585e3e…）在清单里可复核。"""
    by_slug = {item["slug"]: item for item in _inventory()["costumes"]}
    item = by_slug["dream_festival_5_ur"]
    check("dream_festival_5_ur 主 MOC size", item["moc"]["size"], 810880)
    check("dream_festival_5_ur 主 MOC sha256",
          item["moc"]["sha256"],
          "dd585e3e1f4f5f0b7f8c5853b01a43dba0e6bc5542bc8308e48408e931b0d995")
    check("dream_festival_5_ur 贴图 2 槽", len(item["textures"]), 2)
    check("dream_festival_5_ur 文件数 51（含 model.json）", item["files"], 51)
    check("dream_festival_5_ur 表情 12", item["expression_count"], 12)


# --------------------------------------------------------------------------- #
# 2) 已提交的 docs/asset-inventory.json 与现扫描一致（防文档过期）
# --------------------------------------------------------------------------- #
def test_committed_doc_is_fresh() -> None:
    check_true(f"{DOC_PATH} 存在", DOC_PATH.is_file())
    if not DOC_PATH.is_file():
        return
    committed = json.loads(DOC_PATH.read_text(encoding="utf-8"))
    fresh = copy.deepcopy(_inventory())
    committed.pop("generated_at", None)
    fresh.pop("generated_at", None)
    if committed == fresh:
        check("docs/asset-inventory.json 与现扫描完全一致", True, True)
        return
    # 失败时只列差异，不把 65 KB 的 dict 整个打印出来
    diffs: list[str] = []
    for key in ("schema", "generator", "source", "counts", "ok"):
        if committed.get(key) != fresh.get(key):
            diffs.append(key)
    old = {item["slug"]: item for item in committed.get("costumes") or []}
    new = {item["slug"]: item for item in fresh.get("costumes") or []}
    diffs.extend(f"costume:{slug}" for slug in sorted(set(old) ^ set(new)))
    diffs.extend(
        f"costume:{slug}" for slug in sorted(set(old) & set(new)) if old[slug] != new[slug]
    )
    check("docs/asset-inventory.json 与现扫描差异", diffs, [])


# --------------------------------------------------------------------------- #
# 3) --check 与安装记录逐套对账
# --------------------------------------------------------------------------- #
def test_install_record_matches() -> None:
    record = inventory_tool.find_install_record(str(MODELS_DIR), CHARACTER)
    check_true("找到安装记录 .mashiropet/mashiro.json", record is not None)
    if record is None:
        return
    report = inventory_tool.compare_with_install_record(_inventory(), record)
    check("安装记录对账 ok", report["ok"], True)
    check("安装记录 74 套", report["expected_costumes"], 74)
    check("实际 74 套", report["inventory_costumes"], 74)
    check("没有安装记录独有项", report["missing_in_inventory"], [])
    check("没有清单独有项", report["missing_in_record"], [])
    check("没有逐套字段漂移", report["mismatches"], [])
    check_true("记录里带安装包名/容器",
               bool(report.get("install_package")) and bool(report.get("install_container")))


def test_check_detects_drift() -> None:
    record = inventory_tool.find_install_record(str(MODELS_DIR), CHARACTER)
    if record is None:
        print("  （没有安装记录 → 跳过漂移检测）")
        return
    damaged = copy.deepcopy(_inventory())
    first = damaged["costumes"][0]
    first["aggregate_sha256"] = "0" * 64
    first["motion_count"] = int(first["motion_count"]) + 1
    dropped = damaged["costumes"].pop()
    report = inventory_tool.compare_with_install_record(damaged, record)
    check("漂移 → ok=False", report["ok"], False)
    check("漏掉 1 套被点名", report["missing_in_inventory"], [dropped["slug"]])
    fields = {(item["slug"], item["field"]) for item in report["mismatches"]}
    check_true("聚合 sha 漂移被点名", (first["slug"], "sha256") in fields)
    check_true("动作计数漂移被点名", (first["slug"], "motion_count") in fields)


def test_missing_record_is_skipped() -> None:
    with _temp_dir("no-record-") as tmp:
        models_dir = tmp / "models"
        (models_dir / CHARACTER / "casual").mkdir(parents=True)
        (models_dir / CHARACTER / "casual" / "model.json").write_text("{}", encoding="utf-8")
        check("临时目录没有安装记录",
              inventory_tool.find_install_record(str(models_dir), CHARACTER), None)


def test_cli_check_exit_zero() -> None:
    """CLI `--check` 在安装记录一致时退出码 0（文档里的命令可直接复制）。"""
    code = inventory_tool.main(["--check", "--quiet"])
    check("tools/asset_inventory.py --check 退出码", code, 0)


def main() -> int:
    print("== P1-8 资产清单：74 套 / 字段齐全 / 无缺失 / 安装记录对账 ==")
    test_inventory_counts_and_shape()
    test_every_costume_fields_complete()
    test_friend_only_costume_evidence()
    test_committed_doc_is_fresh()
    test_install_record_matches()
    test_check_detects_drift()
    test_missing_record_is_skipped()
    test_cli_check_exit_zero()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("asset inventory self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
