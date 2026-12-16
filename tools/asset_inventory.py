# -*- coding: utf-8 -*-
"""生成/核对「模型资产清单」``docs/asset-inventory.json``（只读资产，不改模型）。

为什么需要它
------------
换装菜单能列全量服装，不代表这些服装都「可显示、可动作、可换装」。本工具把每套的
**入口清单 / 主 MOC sha256+size / 贴图 / 物理 / 动作 & 表情计数 / 服装聚合 sha**
落成机器可读清单：

* 代际对照（59 vs 73、朋友独有 1 套、本地独有 14 个独立 MOC、同名异哈希 0）
  不再靠人工回忆，证据直接引用 ``docs/asset-inventory.json``；
* ``--check`` 与安装记录（``.mashiropet/<character>.json``，若存在）逐套对账，
  能发现「装完又被改/漏文件」的资产漂移；
* 聚合 sha 直接复用打包工具的 ``tools.packaging.models._entries_digest``
  （``rel\\0size\\0sha\\n`` 排序后再 sha256），与 ``build`` 写进安装记录的口径**同源**，
  所以清单能和安装记录逐项对上。

边界
----
* 只读 ``<models_dir>/<character>/*/``；不写模型目录、不复制资产、不跑渲染；
* 输出只有 ``docs/asset-inventory.json``（``--check`` 默认不写）；
* 缺文件不静默通过：该套记 ``missing_files``，顶层 ``ok=false``，进程退出码 1。

用法（在仓库根）::

    .venv\\Scripts\\python.exe -X utf8 tools\\asset_inventory.py
    .venv\\Scripts\\python.exe -X utf8 tools\\asset_inventory.py --check
    .venv\\Scripts\\python.exe -X utf8 tools\\asset_inventory.py --check \\
        --install-record resources\\models_patched\\.mashiropet\\mashiro.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:                      # 允许 `python tools/asset_inventory.py`
    sys.path.insert(0, str(APP_ROOT))

from tools.packaging.jsonio import (                   # noqa: E402 - 先补 sys.path 再导入
    PackageError,
    iter_source_files,
    sha256_file,
    write_json_atomic,
)
from tools.packaging.models import (                   # noqa: E402
    _entries_digest,
    _normalize_ref,
    _parse_model_entry,
)

SCHEMA = "mashiropet.asset-inventory/v1"
GENERATOR = "MashiroPet/tools/asset_inventory.py"
MOC3_SUFFIX = ".model3.json"
DEFAULT_MODELS_DIR = "resources/models_patched"
DEFAULT_OUT = "docs/asset-inventory.json"
DEFAULT_CHARACTER = "mashiro"


class InventoryError(RuntimeError):
    """无法扫描（目录不存在 / 入口清单读不了等）。"""


def _entry_name(costume_dir: Path) -> str:
    """服装入口清单文件名：``model.json`` 优先，否则顶层 ``*.model3.json``。"""
    if (costume_dir / "model.json").is_file():
        return "model.json"
    candidates = sorted(
        path.name
        for path in costume_dir.glob(f"*{MOC3_SUFFIX}")
        if path.is_file() and path.parent == costume_dir
    )
    return candidates[0] if candidates else ""


def _normalize_or_empty(ref: Any, *, what: str) -> str:
    if not ref:
        return ""
    try:
        return _normalize_ref(ref, what=what)
    except PackageError as exc:
        raise InventoryError(str(exc)) from exc


def _moc_ref(data: dict[str, Any], entry: str) -> str:
    if entry.endswith(MOC3_SUFFIX) or "FileReferences" in data:
        refs = data.get("FileReferences")
        if not isinstance(refs, dict):
            return ""
        return _normalize_or_empty(refs.get("Moc"), what=f"{entry} Moc")
    return _normalize_or_empty(data.get("model") or data.get("moc"), what=f"{entry} model")


def _texture_refs(data: dict[str, Any], entry: str) -> list[str]:
    if entry.endswith(MOC3_SUFFIX) or "FileReferences" in data:
        refs = data.get("FileReferences")
        textures = refs.get("Textures") if isinstance(refs, dict) else None
    else:
        textures = data.get("textures")
    if not isinstance(textures, list):
        return []
    out: list[str] = []
    for item in textures:
        ref = _normalize_or_empty(item, what=f"{entry} textures")
        if ref:
            out.append(ref)
    return out


def _physics_ref(data: dict[str, Any], entry: str) -> str:
    if entry.endswith(MOC3_SUFFIX) or "FileReferences" in data:
        refs = data.get("FileReferences")
        raw = refs.get("Physics") if isinstance(refs, dict) else None
        return _normalize_or_empty(raw, what=f"{entry} Physics")
    return _normalize_or_empty(data.get("physics"), what=f"{entry} physics")


def _motion_group_count(data: dict[str, Any], entry: str) -> int:
    if entry.endswith(MOC3_SUFFIX) or "FileReferences" in data:
        refs = data.get("FileReferences")
        motions = refs.get("Motions") if isinstance(refs, dict) else None
    else:
        motions = data.get("motions")
    return len(motions) if isinstance(motions, dict) else 0


def scan_costume(costume_dir: Path) -> dict[str, Any]:
    """扫描一套服装（只读）：返回清单里的一项；引用的文件缺失记 ``missing_files``。"""
    slug = costume_dir.name
    entry = _entry_name(costume_dir)
    if not entry:
        raise InventoryError(f"服装 {slug} 缺 model.json / *{MOC3_SUFFIX}")

    try:
        files = iter_source_files(
            costume_dir, skip_names=("__pycache__",), what=f"服装 {slug}"
        )
    except PackageError as exc:
        raise InventoryError(str(exc)) from exc
    if not files:
        raise InventoryError(f"服装 {slug} 是空目录")

    file_entries: list[dict[str, Any]] = []
    for rel, path in files:
        file_entries.append(
            {"path": rel, "size": path.stat().st_size, "sha256": sha256_file(path)}
        )
    rel_set = {item["path"] for item in file_entries}

    try:
        raw = json.loads((costume_dir / entry).read_text(encoding="utf-8"))
    except Exception as exc:                           # noqa: BLE001 - 报告式失败
        raise InventoryError(f"服装 {slug} 的 {entry} 读不了：{exc}") from exc
    if not isinstance(raw, dict):
        raise InventoryError(f"服装 {slug} 的 {entry} 不是 JSON 对象")
    try:
        parsed = _parse_model_entry(raw, entry)
    except PackageError as exc:
        raise InventoryError(str(exc)) from exc

    missing = [ref for ref in parsed["required"] if ref not in rel_set]
    moc_rel = _moc_ref(raw, entry)
    if not moc_rel:
        missing.append("<主 MOC 未声明>")
    texture_rels = _texture_refs(raw, entry)
    physics_rel = _physics_ref(raw, entry)

    moc_info = None
    if moc_rel and moc_rel in rel_set:
        moc_info = next(item for item in file_entries if item["path"] == moc_rel)
    textures = [
        next(item for item in file_entries if item["path"] == rel)
        for rel in texture_rels
        if rel in rel_set
    ]
    physics = (
        next(item for item in file_entries if item["path"] == physics_rel)
        if physics_rel and physics_rel in rel_set
        else None
    )

    return {
        "slug": slug,
        "entry": entry,
        "format": parsed["format"],
        "moc_format": parsed["moc_format"],
        "moc": moc_info,
        "textures": textures,
        "physics": physics,
        "motion_count": parsed["motion_count"],
        "motion_groups": _motion_group_count(raw, entry),
        "expression_count": parsed["expression_count"],
        "files": len(file_entries),
        "bytes": sum(item["size"] for item in file_entries),
        "aggregate_sha256": _entries_digest(file_entries),
        "missing_files": missing,
    }


def build_inventory(
    models_dir: str | Path = DEFAULT_MODELS_DIR,
    character: str = DEFAULT_CHARACTER,
) -> dict[str, Any]:
    """扫描 ``<models_dir>/<character>/*/`` 生成清单 dict（不写盘）。"""
    base = Path(models_dir)
    if not base.is_absolute():
        base = APP_ROOT / base
    character_dir = base / str(character)
    if not character_dir.is_dir():
        raise InventoryError(f"角色目录不存在：{character_dir}")

    costume_dirs = sorted(
        (entry for entry in character_dir.iterdir() if entry.is_dir()),
        key=lambda path: path.name.casefold(),
    )
    costumes: list[dict[str, Any]] = []
    for costume_dir in costume_dirs:
        if not _has_manifest(costume_dir):
            continue
        costumes.append(scan_costume(costume_dir))
    if not costumes:
        raise InventoryError(f"{character_dir} 下没有带清单的服装目录")

    missing_total = sum(len(item["missing_files"]) for item in costumes)
    return {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {
            "character": str(character),
            "models_dir": _display_path(base),
            "costume_glob": f"{character}/*/{'{model.json,*.model3.json}'}",
        },
        "counts": {
            "costumes": len(costumes),
            "files": sum(int(item["files"]) for item in costumes),
            "bytes": sum(int(item["bytes"]) for item in costumes),
            "texture_slots": sum(len(item["textures"]) for item in costumes),
            "physics": sum(1 for item in costumes if item["physics"]),
            "moc": sum(1 for item in costumes if item["moc"]),
            "missing_files": missing_total,
        },
        "ok": missing_total == 0,
        "costumes": costumes,
    }


def _has_manifest(costume_dir: Path) -> bool:
    return bool(_entry_name(costume_dir))


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(APP_ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def find_install_record(
    models_dir: str | Path = DEFAULT_MODELS_DIR,
    character: str = DEFAULT_CHARACTER,
) -> Path | None:
    """找安装记录：``<models_dir>/.mashiropet/<character>.json``（及仓库根的同名位置）。"""
    base = Path(models_dir)
    if not base.is_absolute():
        base = APP_ROOT / base
    names = (f"{character}.json",)
    candidates = [
        base / ".mashiropet" / name for name in names
    ] + [
        base.parent / ".mashiropet" / name for name in names
    ] + [
        APP_ROOT / ".mashiropet" / name for name in names
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def compare_with_install_record(
    inventory: dict[str, Any],
    record_path: str | Path,
) -> dict[str, Any]:
    """清单 vs 安装记录（``.mashiropet/<character>.json``）逐套对账。

    对账字段与 ``tools.packaging.models.build_model_package`` 写进 manifest 的口径一致：
    ``entry / sha256 / files / bytes / motion_count / expression_count``。
    """
    path = Path(record_path)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:                           # noqa: BLE001 - 报告式失败
        return {"checked": True, "ok": False, "record": str(path),
                "error": f"安装记录读不了：{exc}", "mismatches": [],
                "missing_in_inventory": [], "missing_in_record": []}
    manifest = record.get("manifest") if isinstance(record, dict) else None
    if not isinstance(manifest, dict):
        return {"checked": True, "ok": False, "record": str(path),
                "error": "安装记录缺 manifest", "mismatches": [],
                "missing_in_inventory": [], "missing_in_record": []}

    expected = {
        str(item.get("name")): item
        for item in manifest.get("costumes") or []
        if isinstance(item, dict) and item.get("name")
    }
    actual = {str(item["slug"]): item for item in inventory.get("costumes") or []}
    missing_in_inventory = sorted(set(expected) - set(actual))
    missing_in_record = sorted(set(actual) - set(expected))

    #: 安装记录字段 → 清单字段（清单把服装聚合 sha 叫 aggregate_sha256，避免和主 MOC sha 混淆）
    fields = {
        "entry": "entry",
        "sha256": "aggregate_sha256",
        "files": "files",
        "bytes": "bytes",
        "motion_count": "motion_count",
        "expression_count": "expression_count",
    }
    mismatches: list[dict[str, Any]] = []
    for slug in sorted(set(expected) & set(actual)):
        want, got = expected[slug], actual[slug]
        for record_field, inventory_field in fields.items():
            if want.get(record_field) != got.get(inventory_field):
                mismatches.append({
                    "slug": slug,
                    "field": record_field,
                    "install_record": want.get(record_field),
                    "inventory": got.get(inventory_field),
                })

    total_mismatch: list[dict[str, Any]] = []
    counts = inventory.get("counts") or {}
    for field, inventory_key in (("total_files", "files"), ("total_bytes", "bytes")):
        if field in manifest and manifest.get(field) != counts.get(inventory_key):
            total_mismatch.append({
                "slug": "<total>",
                "field": field,
                "install_record": manifest.get(field),
                "inventory": counts.get(inventory_key),
            })

    ok = not (
        missing_in_inventory or missing_in_record or mismatches or total_mismatch
    )
    return {
        "checked": True,
        "ok": ok,
        "record": str(path),
        "install_character": record.get("character"),
        "install_container": record.get("container"),
        "install_target": record.get("target"),
        "install_package": record.get("package"),
        "expected_costumes": len(expected),
        "inventory_costumes": len(actual),
        "missing_in_inventory": missing_in_inventory,
        "missing_in_record": missing_in_record,
        "mismatches": mismatches + total_mismatch,
    }


def _print_summary(inventory: dict[str, Any]) -> None:
    counts = inventory["counts"]
    print(
        "资产清单：{costumes} 套 / {files} 文件 / {mib:.2f} MB / "
        "贴图 {texture_slots} 槽 / 物理 {physics} / 主 MOC {moc}".format(
            mib=counts["bytes"] / 1024 / 1024, **counts
        )
    )
    for item in inventory["costumes"]:
        moc = item["moc"] or {}
        print(
            "  {slug:28s} {entry:14s} moc={moc_size:>9d} {moc_sha:.12s} "
            "tex={tex} phys={phys} mot={mot:>3d}/{groups:<3d} exp={exp:>2d}".format(
                slug=item["slug"],
                entry=item["entry"],
                moc_size=int(moc.get("size") or 0),
                moc_sha=str(moc.get("sha256") or "-"),
                tex=len(item["textures"]),
                phys="Y" if item["physics"] else "-",
                mot=item["motion_count"],
                groups=item["motion_groups"],
                exp=item["expression_count"],
            )
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成/核对仓田真白模型资产清单（只读资产）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "默认生成 docs/asset-inventory.json；--check 与 .mashiropet/<character>.json "
            "安装记录逐套对账（不存在则跳过）。"
        ),
    )
    parser.add_argument("--models-dir", default=DEFAULT_MODELS_DIR,
                        help=f"模型根目录（默认 {DEFAULT_MODELS_DIR}）")
    parser.add_argument("--character", default=DEFAULT_CHARACTER,
                        help=f"角色目录名（默认 {DEFAULT_CHARACTER}）")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help=f"清单输出路径（默认 {DEFAULT_OUT}）")
    parser.add_argument("--check", action="store_true",
                        help="只核对安装记录，不写清单")
    parser.add_argument("--install-record", default="",
                        help="安装记录路径（默认自动找 <models_dir>/.mashiropet/<character>.json）")
    parser.add_argument("--quiet", action="store_true", help="不逐套打印")
    args = parser.parse_args(argv)

    try:
        inventory = build_inventory(args.models_dir, args.character)
    except InventoryError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if not args.quiet:
        _print_summary(inventory)
    if not inventory["ok"]:
        print("[FAIL] 有服装引用了缺失文件（见 missing_files）", file=sys.stderr)

    if args.check:
        record = Path(args.install_record) if args.install_record else find_install_record(
            args.models_dir, args.character
        )
        if record is None:
            print("[SKIP] 没有安装记录（.mashiropet/<character>.json），只做了扫描")
            return 0 if inventory["ok"] else 1
        report = compare_with_install_record(inventory, record)
        if report.get("error"):
            print(f"[FAIL] {report['error']}", file=sys.stderr)
            return 1
        print(
            f"对账安装记录：{record}（{report['install_package']} / "
            f"{report['install_container']} / {report['install_character']}）"
        )
        print(
            f"  服装：安装记录 {report['expected_costumes']} / 实际 {report['inventory_costumes']}"
        )
        if report["ok"]:
            print(
                f"  [PASS] {report['inventory_costumes']} 套聚合 sha / 文件数 / 字节数 / 动作 / 表情全部一致"
            )
        else:
            for slug in report["missing_in_inventory"]:
                print(f"  [FAIL] 安装记录有、实际没有：{slug}")
            for slug in report["missing_in_record"]:
                print(f"  [FAIL] 实际有、安装记录没有：{slug}")
            for item in report["mismatches"]:
                print(
                    "  [FAIL] {slug}.{field}: 记录={record} 实际={actual}".format(
                        slug=item["slug"], field=item["field"],
                        record=item["install_record"], actual=item["inventory"],
                    )
                )
        return 0 if (report["ok"] and inventory["ok"]) else 1

    out = Path(args.out)
    if not out.is_absolute():
        out = APP_ROOT / out
    write_json_atomic(out, inventory)
    print(f"清单已写：{out}")
    return 0 if inventory["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
