# -*- coding: utf-8 -*-
"""模型包 V1：build / verify / install。

包形态（详见 ``docs/design-packaging.md``）
------------------------------------------
* ``.modelpkg.zip``：``package.json`` + ``payload/<costume>/...``（可人工检查）；
* ``.modelpkg.zst``：运行时格式 tar.zst ——
  ``.bandori_zst_index.json``（首成员）→ ``manifest.json`` → ``<costume>/...``；
  安装 = 复制到 ``<models_dir>/<character>.zst``，被 ``shared/paths.py`` 直接识别。

校验口径
--------
1. **清单 schema**（``schemas/model-package.schema.json``）；
2. **语义**：costume/file 索引自洽、聚合 sha、大小上限、入口文件名；
3. **容器**：成员集合与清单完全一致 + 每个成员 size/sha256（防篡改/防缺文件）；
4. **深检**：读 ``model.json`` / ``*.model3.json``，逐个核对其引用的
   moc / 纹理 / 动作 / 表情文件是否都在包内（可显示、可动、可换装的前提）。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from . import GENERATOR, MODEL_PACKAGE_SCHEMA, __version__
from .archive import (
    MANIFEST_MEMBER,
    PACKAGE_JSON,
    PAYLOAD_DIR,
    build_tar_zst_from_paths,
    build_zip_from_paths,
    detect_container,
    extract_zip_payload,
    read_zst_header_members,
    read_zst_member,
    verify_zst_payload,
    verify_zip_payload,
    zip_read_bytes,
)
from .jsonio import (
    MAX_MEMBER_BYTES,
    MAX_TOTAL_BYTES,
    PackageError,
    check_name_collisions,
    human_bytes,
    iter_source_files,
    looks_like_version,
    read_json,
    read_json_bytes,
    rmtree_quiet,
    safe_join,
    safe_member_name,
    sha256_bytes,
    sha256_file,
    utc_iso_from_epoch,
    utc_now_iso,
    write_json_atomic,
)
from .report import VerifyReport
from .schema import assert_valid, load_schema

__all__ = [
    "build_model_package",
    "install_model_package",
    "verify_model_package",
    "verify_model_tree",
]

MOC3_SUFFIX = ".model3.json"
INSTALL_RECORD_DIR = ".mashiropet"
LogFn = Callable[[str], None] | None


# --------------------------------------------------------------------------- #
# 模型清单解析（只读 model.json / *.model3.json）
# --------------------------------------------------------------------------- #
def _normalize_ref(ref: Any, *, what: str) -> str:
    text = str(ref or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text:
        raise PackageError(f"{what}引用为空")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise PackageError(f"{what}引用不能是绝对路径：{ref!r}")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PackageError(f"{what}引用非法（含空段/. /..）：{ref!r}")
    return text


def _parse_model_entry(data: Any, entry_name: str) -> dict[str, Any]:
    """解析模型清单，返回 ``{format, moc_format, required, optional, motion_count, expression_count}``。

    * ``required``：缺了就无法正常显示/动作的文件（moc、纹理、被引用的动作/表情文件）；
    * ``optional``：physics / pose（缺了能跑，只是没物理/姿势）。
    """
    if not isinstance(data, dict):
        raise PackageError(f"模型清单不是 JSON 对象：{entry_name}")
    is_moc3 = entry_name.endswith(MOC3_SUFFIX) or "FileReferences" in data
    required: list[str] = []
    optional: list[str] = []
    motion_count = 0
    expression_count = 0

    if is_moc3:
        refs = data.get("FileReferences")
        if not isinstance(refs, dict):
            raise PackageError(f"{entry_name} 是 moc3 清单但缺 FileReferences")
        moc = refs.get("Moc")
        if moc:
            required.append(_normalize_ref(moc, what=f"{entry_name} Moc"))
        textures = refs.get("Textures") or []
        if isinstance(textures, list):
            required.extend(_normalize_ref(item, what=f"{entry_name} Textures") for item in textures)
        for key in ("Physics", "Pose"):
            value = refs.get(key)
            if value:
                optional.append(_normalize_ref(value, what=f"{entry_name} {key}"))
        motions = refs.get("Motions") or {}
        if isinstance(motions, dict):
            for _group, items in motions.items():
                for item in items or []:
                    if isinstance(item, dict) and item.get("File"):
                        required.append(_normalize_ref(item["File"], what=f"{entry_name} Motions"))
                        motion_count += 1
        expressions = refs.get("Expressions") or []
        for item in expressions:
            if isinstance(item, dict) and item.get("File"):
                required.append(_normalize_ref(item["File"], what=f"{entry_name} Expressions"))
                expression_count += 1
    else:
        moc = data.get("model") or data.get("moc")
        if moc:
            required.append(_normalize_ref(moc, what=f"{entry_name} model"))
        textures = data.get("textures") or []
        if isinstance(textures, list):
            required.extend(_normalize_ref(item, what=f"{entry_name} textures") for item in textures)
        for key in ("physics", "pose"):
            value = data.get(key)
            if value:
                optional.append(_normalize_ref(value, what=f"{entry_name} {key}"))
        motions = data.get("motions") or {}
        if isinstance(motions, dict):
            for _group, items in motions.items():
                for item in items or []:
                    if isinstance(item, dict) and item.get("file"):
                        required.append(_normalize_ref(item["file"], what=f"{entry_name} motions"))
                        motion_count += 1
        expressions = data.get("expressions") or []
        for item in expressions:
            if isinstance(item, dict) and item.get("file"):
                required.append(_normalize_ref(item["file"], what=f"{entry_name} expressions"))
                expression_count += 1

    # 去重但保序
    seen: set[str] = set()
    unique_required = []
    for ref in required:
        if ref not in seen:
            seen.add(ref)
            unique_required.append(ref)
    return {
        "format": "cubism3" if is_moc3 else "cubism2",
        "moc_format": "moc3" if is_moc3 else "moc",
        "required": unique_required,
        "optional": optional,
        "motion_count": motion_count,
        "expression_count": expression_count,
    }


def _aggregate_sha(entries: Iterable[tuple[str, int, str]]) -> str:
    """服装聚合哈希：按 rel 字典序的 ``rel\\0size\\0sha\\n`` 再 sha256（设计文档 §4.3）。"""
    lines = [f"{rel}\0{size}\0{sha}" for rel, size, sha in entries]
    return sha256_bytes(("\n".join(sorted(lines)) + "\n").encode("utf-8"))


def _entries_digest(entries: Iterable[dict[str, Any]]) -> str:
    return _aggregate_sha(
        (str(item["path"]), int(item["size"]), str(item["sha256"])) for item in entries
    )


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def build_model_package(
    src: str | Path,
    out_dir: str | Path = "dist",
    *,
    character: str | None = None,
    package_id: str | None = None,
    version: str = "1.0.0",
    display_name: str | None = None,
    only: Iterable[str] | None = None,
    formats: str = "zip",
    license_name: str = "personal-fan-use-only",
    license_note: str | None = None,
    license_url: str = "",
    notes: str | None = None,
    min_app_version: str | None = None,
    created_at: str | None = None,
    source_date_epoch: int | None = None,
    compresslevel: int = 6,
    self_check: bool = True,
    log: LogFn = None,
) -> dict[str, Any]:
    """从 ``<models_dir>/<character>/`` 目录构建模型包；返回 manifest / 输出文件。"""
    say = log or (lambda _msg: None)
    source = Path(src)
    if not source.is_dir():
        raise PackageError(f"模型源目录不存在：{source}")
    char = str(character or source.name)
    pkg_id = str(package_id or f"{char}-models")
    if not looks_like_version(version):
        raise PackageError(f"版本号不合法（需 semver，例如 1.0.0）：{version!r}")
    mode = str(formats).lower()
    if mode not in ("zip", "zst", "both"):
        raise PackageError(f"formats 只能是 zip / zst / both，实际 {formats!r}")
    if source_date_epoch is not None:
        created = utc_iso_from_epoch(int(source_date_epoch))
    else:
        created = created_at or utc_now_iso()

    wanted = [str(item).strip() for item in (only or []) if str(item).strip()]
    costume_dirs: list[Path] = []
    for entry in sorted(source.iterdir(), key=lambda p: p.name.casefold()):
        if not entry.is_dir():
            continue
        has_entry = (entry / "model.json").is_file() or any(entry.glob(f"*{MOC3_SUFFIX}"))
        if not has_entry:
            continue
        if wanted and entry.name.casefold() not in {item.casefold() for item in wanted}:
            continue
        costume_dirs.append(entry)
    if not costume_dirs:
        hint = f"（--only {wanted}）" if wanted else ""
        raise PackageError(
            f"{source} 下没有带 model.json / *{MOC3_SUFFIX} 的服装目录{hint}；"
            "模型素材不随仓库分发，请先按 docs/SETUP.md §4 准备"
        )
    if wanted:
        found = {item.name.casefold() for item in costume_dirs}
        unknown = [item for item in wanted if item.casefold() not in found]
        if unknown:
            raise PackageError(f"--only 指定的服装不存在：{unknown}")

    files: list[dict[str, Any]] = []
    archive_entries: list[tuple[str, Path]] = []
    costumes: list[dict[str, Any]] = []
    warnings: list[str] = []
    formats_seen: set[str] = set()

    for costume_dir in sorted(costume_dirs, key=lambda p: p.name.casefold()):
        name = costume_dir.name
        say(f"[build] 扫描服装 {name} …")
        raw_files = iter_source_files(
            costume_dir, skip_names=("__pycache__",), what=f"服装 {name}"
        )
        if not raw_files:
            raise PackageError(f"服装 {name} 是空目录")
        rel_paths = [rel for rel, _ in raw_files]
        if "model.json" in rel_paths:
            entry_name = "model.json"
        else:
            candidates = sorted(
                rel for rel in rel_paths if rel.endswith(MOC3_SUFFIX) and "/" not in rel
            )
            if not candidates:
                raise PackageError(f"服装 {name} 缺 model.json / *{MOC3_SUFFIX}")
            entry_name = candidates[0]
        try:
            parsed = _parse_model_entry(read_json(costume_dir / entry_name), entry_name)
        except PackageError:
            raise
        formats_seen.add(parsed["format"])

        rel_set = set(rel_paths)
        missing = [ref for ref in parsed["required"] if ref not in rel_set]
        if missing:
            raise PackageError(
                f"服装 {name} 的 {entry_name} 引用了包内不存在的文件：{missing[:6]}"
                f"（共 {len(missing)} 个）"
            )
        missing_optional = [ref for ref in parsed["optional"] if ref not in rel_set]
        if missing_optional:
            warnings.append(f"服装 {name} 缺可选文件（physics/pose）：{missing_optional}")

        file_entries: list[dict[str, Any]] = []
        costume_bytes = 0
        for rel, path in raw_files:
            size = path.stat().st_size
            if size > MAX_MEMBER_BYTES:
                raise PackageError(f"单文件超过上限（{human_bytes(MAX_MEMBER_BYTES)}）：{path}")
            sha = sha256_file(path)
            file_entries.append({"path": f"{name}/{rel}", "size": size, "sha256": sha})
            archive_entries.append((f"{name}/{rel}", path))
            costume_bytes += size
        costume_sha = _entries_digest(
            {"path": item["path"][len(name) + 1:], "size": item["size"], "sha256": item["sha256"]}
            for item in file_entries
        )
        costumes.append(
            {
                "name": name,
                "entry": entry_name,
                "moc_format": parsed["moc_format"],
                "files": len(file_entries),
                "bytes": costume_bytes,
                "sha256": costume_sha,
                "motion_count": parsed["motion_count"],
                "expression_count": parsed["expression_count"],
            }
        )
        if parsed["motion_count"] == 0:
            warnings.append(f"服装 {name} 没有动作（motions）——可显示但不能做动作")
        if parsed["expression_count"] == 0:
            warnings.append(f"服装 {name} 没有表情（expressions）")
        files.extend(file_entries)

    files.sort(key=lambda item: item["path"])
    costumes.sort(key=lambda item: item["name"])
    check_name_collisions([item["path"] for item in files], what="模型包文件")
    total_bytes = sum(item["size"] for item in files)
    if total_bytes > MAX_TOTAL_BYTES:
        raise PackageError(
            f"包体积超过上限（{human_bytes(MAX_TOTAL_BYTES)}）：{human_bytes(total_bytes)}"
        )
    overall_format = next(iter(formats_seen)) if len(formats_seen) == 1 else "mixed"

    manifest: dict[str, Any] = {
        "schema": MODEL_PACKAGE_SCHEMA,
        "id": pkg_id,
        "version": version,
        "character": char,
        "format": overall_format,
        "created_at": created,
        "generator": f"{GENERATOR} ({__version__})",
        "costumes": costumes,
        "files": files,
        "total_files": len(files),
        "total_bytes": total_bytes,
    }
    if display_name:
        manifest["display_name"] = str(display_name)
    if min_app_version:
        manifest["min_app_version"] = str(min_app_version)
    manifest["license"] = {
        "name": license_name,
        "url": license_url or "",
        "note": license_note
        or "版权素材（角色/模型/贴图/动作/表情）不随仓库分发，仅供个人同人使用；再分发前请自行确认授权。",
    }
    if notes:
        manifest["notes"] = str(notes)
    assert_valid(manifest, load_schema("model-package"), what="生成的模型包清单")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base = f"{pkg_id}-{version}"
    outputs: list[Path] = []
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    sidecar = write_json_atomic(out / f"{base}.manifest.json", manifest)

    zip_entries = [(f"{PAYLOAD_DIR}/{name}", path) for name, path in archive_entries]
    zst_entries = [(name, path) for name, path in archive_entries]

    if mode in ("zip", "both"):
        say(f"[build] 写 ZIP（{len(files)} 个文件 / {human_bytes(total_bytes)}）…")
        outputs.append(
            build_zip_from_paths(
                out / f"{base}.modelpkg.zip",
                zip_entries,
                manifest_name=PACKAGE_JSON,
                manifest_bytes=manifest_bytes,
                compresslevel=compresslevel,
            )
        )
    if mode in ("zst", "both"):
        say(f"[build] 写 tar.zst（运行时格式，{len(files)} 个文件）…")
        outputs.append(
            build_tar_zst_from_paths(
                out / f"{base}.modelpkg.zst",
                zst_entries,
                manifest_bytes=manifest_bytes,
                compresslevel=max(3, compresslevel + 6),
            )
        )

    result: dict[str, Any] = {
        "manifest": manifest,
        "outputs": [str(path) for path in outputs],
        "sidecar": str(sidecar),
        "warnings": warnings,
        "stats": {
            "costumes": len(costumes),
            "files": len(files),
            "bytes": total_bytes,
            "bytes_human": human_bytes(total_bytes),
        },
    }
    if self_check:
        seen = set(warnings)
        for output in outputs:
            report = verify_model_package(output)
            if not report.ok:
                raise PackageError(
                    f"构建后自检失败（{output.name}）：\n  - " + "\n  - ".join(report.errors)
                )
            for warning in report.warnings:
                if warning not in seen:
                    seen.add(warning)
                    warnings.append(warning)
    return result


# --------------------------------------------------------------------------- #
# 清单加载与语义校验
# --------------------------------------------------------------------------- #
def _load_manifest(package: Path, container: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    if container == "zip":
        raw = zip_read_bytes(package, PACKAGE_JSON)
        return read_json_bytes(raw, what="package.json"), None
    index_raw, manifest_raw = read_zst_header_members(package)
    assert index_raw is not None and manifest_raw is not None
    index = read_json_bytes(index_raw, what=INDEX_MEMBER_NAME)
    if not isinstance(index, dict):
        raise PackageError("tar.zst 首成员索引不是 JSON 对象")
    manifest = read_json_bytes(manifest_raw, what=MANIFEST_MEMBER)
    return manifest, index


INDEX_MEMBER_NAME = ".bandori_zst_index.json"


def _check_manifest_semantics(manifest: dict[str, Any], report: VerifyReport) -> None:
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        report.add_error("清单 files 为空")
        return
    paths: list[str] = []
    seen: dict[str, str] = {}
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            report.add_error(f"files[{index}] 不是对象")
            continue
        try:
            path = safe_member_name(str(item.get("path", "")), what="清单文件路径")
        except PackageError as exc:
            report.add_error(str(exc))
            continue
        key = path.casefold()
        if key in seen:
            report.add_error(f"清单文件路径重复/大小写冲突：{seen[key]!r} vs {path!r}")
        seen[key] = path
        paths.append(path)
        size = item.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            report.add_error(f"{path}: size 不合法")
        elif size > MAX_MEMBER_BYTES:
            report.add_error(f"{path}: 单文件超过上限 {human_bytes(MAX_MEMBER_BYTES)}")
        sha = item.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            report.add_error(f"{path}: sha256 不合法")

    costumes = manifest.get("costumes")
    if not isinstance(costumes, list) or not costumes:
        report.add_error("清单 costumes 为空")
        return
    names = [str(item.get("name", "")) for item in costumes if isinstance(item, dict)]
    check = set()
    for name in names:
        if name in check:
            report.add_error(f"服装名重复：{name!r}")
        check.add(name)
    declared_paths = set(paths)
    for costume in costumes:
        if not isinstance(costume, dict):
            report.add_error("costumes 里有非对象项")
            continue
        name = str(costume.get("name", ""))
        entry = str(costume.get("entry", ""))
        prefix = f"{name}/"
        members = [path for path in paths if path.startswith(prefix)]
        if not members:
            report.add_error(f"服装 {name} 在 files 里没有任何文件")
            continue
        if f"{prefix}{entry}" not in declared_paths:
            report.add_error(f"服装 {name} 的 entry 文件不在 files 里：{prefix}{entry}")
        costume_files = []
        for path in members:
            rel = path[len(prefix):]
            info = next(item for item in files if isinstance(item, dict) and item.get("path") == path)
            costume_files.append(
                {"path": rel, "size": int(info.get("size", 0)), "sha256": str(info.get("sha256", ""))}
            )
        expected_sha = _entries_digest(costume_files)
        if str(costume.get("sha256", "")) != expected_sha:
            report.add_error(f"服装 {name} 聚合 sha256 与 files 不一致")
        if int(costume.get("files", -1)) != len(costume_files):
            report.add_error(f"服装 {name} 声明文件数 {costume.get('files')} ≠ 实际 {len(costume_files)}")
        actual_bytes = sum(item["size"] for item in costume_files)
        if int(costume.get("bytes", -1)) != actual_bytes:
            report.add_error(f"服装 {name} 声明字节数 {costume.get('bytes')} ≠ 实际 {actual_bytes}")
        entry_suffix = MOC3_SUFFIX if str(costume.get("entry", "")).endswith(MOC3_SUFFIX) else ""
        if entry == "model.json":
            if manifest.get("format") == "cubism3":
                report.add_warning(f"服装 {name} 用 model.json，但整包 format=cubism3")
        elif entry_suffix:
            if manifest.get("format") == "cubism2":
                report.add_warning(f"服装 {name} 用 {MOC3_SUFFIX}，但整包 format=cubism2")

    if int(manifest.get("total_files", -1)) != len(paths):
        report.add_error(f"total_files={manifest.get('total_files')} ≠ 实际 {len(paths)}")
    total_bytes = sum(int(item.get("size", 0)) for item in files if isinstance(item, dict))
    if int(manifest.get("total_bytes", -1)) != total_bytes:
        report.add_error(f"total_bytes={manifest.get('total_bytes')} ≠ 实际 {total_bytes}")
    if total_bytes > MAX_TOTAL_BYTES:
        report.add_error(f"包体积超过上限：{human_bytes(total_bytes)}")
    if not manifest.get("license"):
        report.add_warning("清单未声明 license（建议写明素材授权范围）")


def _check_container_payload(
    package: Path,
    container: str,
    manifest: dict[str, Any],
    index: dict[str, Any] | None,
    report: VerifyReport,
) -> None:
    expected = {
        str(item["path"]): (int(item["size"]), str(item["sha256"]))
        for item in manifest.get("files", [])
        if isinstance(item, dict)
    }
    if container == "zip":
        verify_zip_payload(
            package,
            {f"{PAYLOAD_DIR}/{path}": value for path, value in expected.items()},
            allowed_extra=(PACKAGE_JSON,),
        )
        report.container = "modelpkg.zip"
    else:
        files = index.get("files") if isinstance(index, dict) else None
        if not isinstance(files, list):
            report.add_error("tar.zst 索引成员缺 files 列表")
        else:
            normalized = []
            for name in files:
                try:
                    normalized.append(safe_member_name(str(name)))
                except PackageError as exc:
                    report.add_error(str(exc))
            if set(normalized) != set(expected):
                report.add_error("tar.zst 索引 files 与清单 files 不一致（运行时找不到模型）")
        verify_zst_payload(package, expected)
        report.container = "modelpkg.zst"


def _deep_check_package(
    package: Path,
    container: str,
    manifest: dict[str, Any],
    report: VerifyReport,
) -> None:
    declared = {
        str(item["path"]): item for item in manifest.get("files", []) if isinstance(item, dict)
    }

    def read_payload(path: str) -> bytes:
        member = f"{PAYLOAD_DIR}/{path}" if container == "zip" else path
        if container == "zip":
            return zip_read_bytes(package, member, max_bytes=4 * 1024 ** 2)
        return read_zst_member(package, member, max_bytes=4 * 1024 ** 2)

    for costume in manifest.get("costumes", []):
        if not isinstance(costume, dict):
            continue
        name = str(costume.get("name", ""))
        entry = str(costume.get("entry", ""))
        entry_path = f"{name}/{entry}"
        if entry_path not in declared:
            continue
        prefix = f"{name}/"
        rels = {path[len(prefix):] for path in declared if path.startswith(prefix)}
        try:
            data = read_json_bytes(read_payload(entry_path), what=entry_path)
            parsed = _parse_model_entry(data, entry)
        except PackageError as exc:
            report.add_error(str(exc))
            continue
        missing = [ref for ref in parsed["required"] if ref not in rels]
        if missing:
            report.add_error(f"服装 {name} 的 {entry} 引用了包内不存在的文件：{missing[:6]}")
        missing_optional = [ref for ref in parsed["optional"] if ref not in rels]
        if missing_optional:
            report.add_warning(f"服装 {name} 缺可选文件（physics/pose）：{missing_optional}")
        if "motion_count" in costume and int(costume["motion_count"]) != parsed["motion_count"]:
            report.add_error(
                f"服装 {name} 声明 motion_count={costume['motion_count']} ≠ 实际 {parsed['motion_count']}"
            )
        if (
            "expression_count" in costume
            and int(costume["expression_count"]) != parsed["expression_count"]
        ):
            report.add_error(
                f"服装 {name} 声明 expression_count={costume['expression_count']}"
                f" ≠ 实际 {parsed['expression_count']}"
            )
        if parsed["motion_count"] == 0:
            report.add_warning(f"服装 {name} 没有动作（motions）")
        if parsed["expression_count"] == 0:
            report.add_warning(f"服装 {name} 没有表情（expressions）")


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
def verify_model_package(
    package: str | Path,
    *,
    deep: bool = True,
) -> VerifyReport:
    """校验一个模型包（ZIP / tar.zst）：结构 + 哈希 + 模型引用。"""
    path = Path(package)
    report = VerifyReport(kind="model-package", target=str(path))
    try:
        container = detect_container(path)
        report.container = container
        manifest, index = _load_manifest(path, container)
        report.manifest = manifest
        assert_valid(manifest, load_schema("model-package"), what=f"{path.name} 的清单")
        if str(manifest.get("schema")) != MODEL_PACKAGE_SCHEMA:
            report.add_error(f"清单 schema 应为 {MODEL_PACKAGE_SCHEMA}")
        _check_manifest_semantics(manifest, report)
        _check_container_payload(path, container, manifest, index, report)
        if deep:
            _deep_check_package(path, container, manifest, report)
        report.stats = {
            "costumes": len(manifest.get("costumes") or []),
            "files": len(manifest.get("files") or []),
            "bytes": int(manifest.get("total_bytes", 0)),
            "bytes_human": human_bytes(int(manifest.get("total_bytes", 0))),
            "format": manifest.get("format", ""),
            "package_sha256": sha256_file(path),
            "package_bytes": path.stat().st_size,
        }
    except PackageError as exc:
        report.add_error(str(exc))
    except Exception as exc:                            # noqa: BLE001 - 报告式失败
        report.add_error(f"未预期错误：{type(exc).__name__}: {exc}")
    return report


def verify_model_tree(
    root: str | Path,
    *,
    manifest: dict[str, Any] | None = None,
    character: str | None = None,
) -> VerifyReport:
    """校验已安装目录 ``<models_dir>/<character>/``（无清单时做结构检查）。"""
    root_path = Path(root)
    char = character or (str(manifest.get("character")) if manifest else root_path.name)
    report = VerifyReport(kind="model-installed", target=str(root_path))
    if not root_path.is_dir():
        report.add_error(f"目录不存在：{root_path}")
        return report
    declared = {
        str(item["path"]): item
        for item in (manifest or {}).get("files", [])
        if isinstance(item, dict)
    }
    declared_by_costume: dict[str, set[str]] = {}
    for path in declared:
        costume_name = path.split("/", 1)[0]
        declared_by_costume.setdefault(costume_name, set()).add(path)
    seen_files: set[str] = set()
    costume_dirs = sorted(
        (entry for entry in root_path.iterdir() if entry.is_dir()),
        key=lambda p: p.name.casefold(),
    )
    if not costume_dirs:
        report.add_error(f"{root_path} 下没有服装目录")
    for costume_dir in costume_dirs:
        if costume_dir.name.startswith("."):
            continue
        name = costume_dir.name
        try:
            raw_files = iter_source_files(costume_dir, skip_names=("__pycache__",), what=f"服装 {name}")
        except PackageError as exc:
            report.add_error(str(exc))
            continue
        rel_paths = [rel for rel, _ in raw_files]
        if not rel_paths:
            report.add_error(f"服装 {name} 是空目录")
            continue
        entry_name = "model.json" if "model.json" in rel_paths else next(
            (rel for rel in rel_paths if rel.endswith(MOC3_SUFFIX) and "/" not in rel), ""
        )
        if not entry_name:
            report.add_error(f"服装 {name} 缺 model.json / *{MOC3_SUFFIX}")
            continue
        rel_set = set(rel_paths)
        try:
            parsed = _parse_model_entry(read_json(costume_dir / entry_name), entry_name)
            missing = [ref for ref in parsed["required"] if ref not in rel_set]
            if missing:
                report.add_error(f"服装 {name} 的 {entry_name} 引用了缺失文件：{missing[:6]}")
        except PackageError as exc:
            report.add_error(str(exc))
        if manifest is not None:
            expected = declared_by_costume.get(name)
            if expected is None:
                report.add_warning(f"安装目录里有清单外的服装：{name}")
                continue
            actual_paths = {f"{name}/{rel}" for rel in rel_paths}
            missing = expected - actual_paths
            extra = actual_paths - expected
            if missing:
                report.add_error(f"服装 {name} 缺少清单文件：{sorted(missing)[:6]}")
            if extra:
                report.add_warning(f"服装 {name} 有清单外文件：{sorted(extra)[:6]}")
            for rel, src in raw_files:
                full = f"{name}/{rel}"
                seen_files.add(full)
                item = declared.get(full)
                if item is None:
                    continue
                if src.stat().st_size != int(item.get("size", -1)):
                    report.add_error(f"文件大小不符：{full}")
                elif sha256_file(src) != str(item.get("sha256", "")):
                    report.add_error(f"文件 sha256 不符：{full}")
    if manifest is not None:
        declared_costumes = {
            str(item.get("name")) for item in manifest.get("costumes", []) if isinstance(item, dict)
        }
        installed_costumes = {entry.name for entry in costume_dirs if not entry.name.startswith(".")}
        for name in sorted(declared_costumes - installed_costumes):
            report.add_error(f"清单里的服装未安装：{name}")
    report.stats = {
        "costumes": len([entry for entry in costume_dirs if not entry.name.startswith(".")]),
        "files": len(seen_files),
    }
    report.stats["bytes"] = sum(
        src.stat().st_size
        for costume_dir in costume_dirs
        if not costume_dir.name.startswith(".")
        for _, src in iter_source_files(costume_dir, skip_names=("__pycache__",), what="统计")
    )
    report.stats["bytes_human"] = human_bytes(int(report.stats["bytes"]))
    return report


# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #
def _timestamp_tag() -> str:
    return f"{int(time.time())}-{os.getpid()}"


def _swap_directory(staging: Path, target: Path, *, force: bool, keep_old: bool) -> None:
    if target.exists():
        if not force:
            rmtree_quiet(staging)
            raise PackageError(
                f"目标已存在：{target}\n  覆盖请加 --force（旧目录会先改名再删除；--keep-old 可保留）"
            )
        old = target.with_name(f".{target.name}.old-{_timestamp_tag()}")
        os.replace(target, old)
        try:
            os.replace(staging, target)
        except OSError:
            os.replace(old, target)
            raise
        if not keep_old:
            rmtree_quiet(old)
    else:
        os.replace(staging, target)


def install_model_package(
    package: str | Path,
    dest: str | Path,
    *,
    force: bool = False,
    dry_run: bool = False,
    verify: bool = True,
    keep_old: bool = False,
    log: LogFn = None,
) -> dict[str, Any]:
    """把模型包装到 ``<models_dir>/``：ZIP → 目录形式；tar.zst → ``<character>.zst``。"""
    say = log or (lambda _msg: None)
    path = Path(package)
    if verify:
        report = verify_model_package(path)
        report.raise_if_bad(what=f"模型包 {path.name}")
        manifest = report.manifest or {}
        warnings = list(report.warnings)
    else:
        container = detect_container(path)
        manifest, _index = _load_manifest(path, container)
        assert_valid(manifest, load_schema("model-package"), what=f"{path.name} 的清单")
        warnings = []
    container = detect_container(path)
    char = str(manifest.get("character", ""))
    if not char:
        raise PackageError("清单缺 character 字段")
    destination = Path(dest)
    base = f"{char}-{manifest.get('version')}"
    installed: list[str] = []
    target: Path
    plan: list[str] = []

    if container == "zip":
        target = destination / char
        if dry_run:
            plan = [
                f"解包 {item['path']} → {target / item['path']}"
                for item in manifest.get("files", [])
            ]
            return {
                "character": char,
                "container": "modelpkg.zip",
                "target": str(target),
                "dry_run": True,
                "plan": plan,
                "warnings": warnings,
            }
        destination.mkdir(parents=True, exist_ok=True)
        staging = destination / f".{char}.staging-{_timestamp_tag()}"
        staging.mkdir(parents=True, exist_ok=False)
        try:
            plan_entries = [
                (
                    f"{PAYLOAD_DIR}/{item['path']}",
                    safe_join(staging, str(item["path"])),
                    int(item["size"]),
                    str(item["sha256"]),
                )
                for item in manifest.get("files", [])
            ]
            extract_zip_payload(path, plan_entries, progress=None)
            tree = verify_model_tree(staging, manifest=manifest, character=char)
            tree.raise_if_bad(what=f"解包后的模型目录（{base}）")
            installed = [str(entry[1]) for entry in plan_entries]
            _swap_directory(staging, target, force=force, keep_old=keep_old)
        except Exception:
            rmtree_quiet(staging)
            raise
    elif container == "zst":
        target = destination / f"{char}.zst"
        shadow = destination / char
        if shadow.exists():
            message = (
                f"目录形式已存在：{shadow}；运行时会**优先使用目录**，.zst 不会被加载"
            )
            if not force:
                raise PackageError(message + "（先删除目录，或加 --force 强制安装）")
            warnings.append(message)
        if target.exists() and not force:
            raise PackageError(f"目标已存在：{target}（覆盖请加 --force）")
        if dry_run:
            return {
                "character": char,
                "container": "modelpkg.zst",
                "target": str(target),
                "dry_run": True,
                "plan": [f"复制 {path} → {target}"],
                "warnings": warnings,
            }
        destination.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.tmp-{_timestamp_tag()}")
        expected_sha = sha256_file(path)
        try:
            with open(path, "rb") as fin, open(tmp, "wb") as fout:
                while True:
                    block = fin.read(1 << 20)
                    if not block:
                        break
                    fout.write(block)
                fout.flush()
                os.fsync(fout.fileno())
            if sha256_file(tmp) != expected_sha:
                raise PackageError("复制后的 .zst sha256 与源包不一致")
            if target.exists() and keep_old:
                backup = target.with_name(f"{target.name}.bak-{_timestamp_tag()}")
                os.replace(target, backup)
                say(f"[install] 旧 .zst 保留：{backup}")
            os.replace(tmp, target)
            installed = [str(target)]
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
    else:                                                # pragma: no cover
        raise PackageError(f"未知容器：{container}")

    record_dir = destination / INSTALL_RECORD_DIR
    record = {
        "character": char,
        "container": f"modelpkg.{container}",
        "package": path.name,
        "package_sha256": sha256_file(path),
        "installed_at": utc_now_iso(),
        "target": target.name,
        "manifest": manifest,
    }
    write_json_atomic(record_dir / f"{char}.json", record)
    say(f"[install] 已安装 {char} → {target}")

    runtime_candidates: dict[str, list[str]] = {}
    try:
        from shared import paths as shared_paths  # noqa: PLC0415 - 只在安装后探测一次

        for costume in manifest.get("costumes", []):
            name = str(costume.get("name"))
            runtime_candidates[name] = [
                str(item) for item in shared_paths.model_candidates(char, name, str(destination))
            ]
    except Exception:                                    # noqa: BLE001 - 探测失败不影响安装
        runtime_candidates = {}
    if runtime_candidates and not all(runtime_candidates.values()):
        warnings.append("安装后运行时路径探测未找到模型清单（请检查 models.models_dir）")

    return {
        "character": char,
        "container": f"modelpkg.{container}",
        "target": str(target),
        "installed_files": installed,
        "warnings": warnings,
        "record": str(record_dir / f"{char}.json"),
        "runtime_candidates": runtime_candidates,
    }
