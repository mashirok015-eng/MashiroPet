# -*- coding: utf-8 -*-
"""模型包 V1：build / verify / install（ZIP + 运行时 tar.zst）与运行时兼容性测试。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_pack_model.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for candidate in (APP_ROOT, TESTS_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import pack_fixtures as fx  # noqa: E402
from tools.packaging import models  # noqa: E402
from tools.packaging.jsonio import PackageError, sha256_file  # noqa: E402

FAILS = 0
ZST_OK = importlib.util.find_spec("zstandard") is not None


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _build(tmp: Path, **kwargs):
    tree_kwargs = {key: kwargs.pop(key) for key in list(kwargs) if key in ("cubism3", "costumes")}
    models_dir = fx.make_model_tree(tmp, **tree_kwargs)
    result = models.build_model_package(
        models_dir / "mashiro",
        tmp / "dist",
        source_date_epoch=1764000000,
        log=None,
        **kwargs,
    )
    return models_dir, result


def _runtime_candidates(models_dir: Path, character: str, costume: str) -> list[str]:
    from shared import paths as shared_paths

    return [str(item) for item in shared_paths.model_candidates(character, costume, str(models_dir))]


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def test_build_zip_and_verify() -> None:
    with fx.TempDir("model-build") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        outputs = [Path(item) for item in result["outputs"]]
        check(len(outputs) == 1 and outputs[0].name.endswith(".modelpkg.zip"), f"输出：{outputs}")
        check(Path(result["sidecar"]).is_file(), "应写清单旁注")
        manifest = result["manifest"]
        check(manifest["schema"] == "mashiropet.model-package/v1", "schema")
        check(manifest["character"] == "mashiro" and manifest["format"] == "cubism2", "character/format")
        check(manifest["total_files"] == len(manifest["files"]) == 10, "文件数")
        report = models.verify_model_package(outputs[0])
        check(report.ok and not report.errors, f"verify 应通过：{report.errors}")
        check(report.stats["costumes"] == 2, "2 套服装")


def test_build_both_is_deterministic() -> None:
    with fx.TempDir("model-determinism") as tmp:
        models_dir = fx.make_model_tree(tmp)
        first = models.build_model_package(
            models_dir / "mashiro", tmp / "d1", formats="both", source_date_epoch=1764000000
        )
        second = models.build_model_package(
            models_dir / "mashiro", tmp / "d2", formats="both", source_date_epoch=1764000000
        )
        check(first["manifest"] == second["manifest"], "同一 SOURCE_DATE_EPOCH 清单应一致")
        for left, right in zip(first["outputs"], second["outputs"]):
            check(sha256_file(Path(left)) == sha256_file(Path(right)), f"应可复现：{Path(left).name}")


def test_build_cubism3_format() -> None:
    with fx.TempDir("model-moc3") as tmp:
        _models_dir, result = _build(tmp, formats="zip", cubism3=True)
        check(result["manifest"]["format"] == "cubism3", f"format={result['manifest']['format']}")
        check(
            all(item.get("moc_format") == "moc3" for item in result["manifest"]["costumes"]),
            "moc_format 应为 moc3",
        )
        report = models.verify_model_package(result["outputs"][0])
        check(report.ok, f"moc3 包 verify 应通过：{report.errors}")


def test_build_only_filter() -> None:
    with fx.TempDir("model-only") as tmp:
        _models_dir, result = _build(tmp, formats="zip", only=["winter"])
        check(len(result["manifest"]["costumes"]) == 1, "只应打包 1 套")
        check(result["manifest"]["costumes"][0]["name"] == "winter", "only 过滤错误")


def test_build_rejects_missing_ref() -> None:
    with fx.TempDir("model-missing-ref") as tmp:
        source = fx.make_model_source_with_missing_ref(tmp)
        try:
            models.build_model_package(source, tmp / "dist")
        except PackageError as exc:
            check("引用了包内不存在的文件" in str(exc), f"错误消息：{exc}")
            return
        raise AssertionError("引用缺失文件时 build 应失败")


def test_build_rejects_empty_source() -> None:
    with fx.TempDir("model-empty") as tmp:
        empty = tmp / "models_patched" / "mashiro"
        empty.mkdir(parents=True)
        try:
            models.build_model_package(empty, tmp / "dist")
        except PackageError as exc:
            check("没有带 model.json" in str(exc), f"错误消息：{exc}")
            return
        raise AssertionError("空源目录应失败")


def test_build_rejects_junction() -> None:
    with fx.TempDir("model-junction") as tmp:
        models_dir = fx.make_model_tree(tmp)
        target = models_dir / "mashiro" / "casual"
        link = models_dir / "mashiro" / "linked"
        code = os.system(f'mklink /J "{link}" "{target}" >nul 2>&1')
        if code != 0:
            print("  （本机无法建 junction → 跳过该用例）")
            return
        try:
            models.build_model_package(models_dir / "mashiro", tmp / "dist")
        except PackageError as exc:
            check("junction" in str(exc).lower() or "链接" in str(exc), f"错误消息：{exc}")
            return
        finally:
            os.system(f'rmdir "{link}" >nul 2>&1')
        raise AssertionError("junction 服装应被拒绝打包")


# --------------------------------------------------------------------------- #
# verify（容器层）
# --------------------------------------------------------------------------- #
def test_verify_detects_tampered_member() -> None:
    with fx.TempDir("model-tamper") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        members = {"payload/casual/model.json": b'{"model":"data/model.moc","tampered":true}'}
        bad = fx.rewrite_zip_raw(package, tmp / "tampered.zip", extra=members)
        report = models.verify_model_package(bad)
        check(not report.ok, "被篡改的包应失败")
        check(any("sha256" in item or "大小" in item for item in report.errors), f"错误：{report.errors}")


def test_verify_detects_missing_member() -> None:
    with fx.TempDir("model-missing") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        bad = fx.rewrite_zip_raw(package, tmp / "missing.zip", drop=("payload/casual/model.json",))
        report = models.verify_model_package(bad)
        check(not report.ok, "缺成员的包应失败")
        check(any("缺少" in item or "缺失" in item for item in report.errors), f"错误：{report.errors}")


def test_verify_rejects_extra_and_unsafe_members() -> None:
    with fx.TempDir("model-extra") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        extra = fx.rewrite_zip_raw(package, tmp / "extra.zip", extra={"payload/casual/evil.bin": b"x"})
        report = models.verify_model_package(extra)
        check(not report.ok and any("未声明" in item for item in report.errors), f"额外成员：{report.errors}")
        unsafe = fx.rewrite_zip_raw(package, tmp / "unsafe.zip", extra={"../evil.txt": b"x"})
        report = models.verify_model_package(unsafe)
        check(not report.ok, f"路径穿越应失败：{report.errors}")


def test_verify_deep_check_detects_broken_ref() -> None:
    with fx.TempDir("model-deep") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        broken = json.dumps({"model": "data/not_there.moc", "textures": []}).encode("utf-8")
        repacked = fx.repack_zip_edit_payload(
            package,
            tmp / "broken-ref.zip",
            replace={"casual/model.json": broken},
            work_dir=tmp / "work",
        )
        report = models.verify_model_package(repacked)
        check(not report.ok, "深检应发现引用的 moc 缺失")
        check(any("引用了包内不存在的文件" in item for item in report.errors), f"错误：{report.errors}")


def test_verify_nonexistent_file() -> None:
    report = models.verify_model_package(APP_ROOT / "_data" / "definitely-not-a-package.zzz")
    check(not report.ok and report.errors, "不存在的包应报错")


# --------------------------------------------------------------------------- #
# install + 运行时兼容
# --------------------------------------------------------------------------- #
def test_install_zip_and_runtime_discovery() -> None:
    with fx.TempDir("model-install-zip") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        dest = tmp / "installed"
        install = models.install_model_package(package, dest)
        check(install["container"] == "modelpkg.zip", "container")
        target = dest / "mashiro"
        check((target / "casual" / "model.json").is_file(), "应解包出 model.json")
        check((dest / ".mashiropet" / "mashiro.json").is_file(), "应写安装记录")
        tree = models.verify_model_tree(target, manifest=result["manifest"], character="mashiro")
        check(tree.ok, f"安装目录自检应通过：{tree.errors}")
        candidates = _runtime_candidates(dest, "mashiro", "casual")
        check(candidates and Path(candidates[0]).is_file(), f"运行时找不到模型：{candidates}")
        from shared import paths as shared_paths

        parsed = shared_paths.parse_model_manifest(candidates[0])
        check(parsed["motion_names"] == ["idle"], f"动作解析：{parsed}")
        # 再装一次：无 --force 拒绝
        try:
            models.install_model_package(package, dest)
        except PackageError as exc:
            check("--force" in str(exc), f"应提示 --force：{exc}")
        else:
            raise AssertionError("重复安装应拒绝")
        again = models.install_model_package(package, dest, force=True)
        check(Path(again["target"]).is_dir(), "force 覆盖后目标应存在")


def test_install_zst_and_runtime_discovery() -> None:
    if not ZST_OK:
        print("  （未安装 zstandard → 跳过 .zst 用例）")
        return
    with fx.TempDir("model-install-zst") as tmp:
        _models_dir, result = _build(tmp, formats="zst")
        package = Path(result["outputs"][0])
        check(package.name.endswith(".modelpkg.zst"), "应产出 .zst")
        dest = tmp / "installed"
        install = models.install_model_package(package, dest)
        check((dest / "mashiro.zst").is_file(), "应安装为 <character>.zst")
        candidates = _runtime_candidates(dest, "mashiro", "casual")
        check(candidates and "::casual/model.json" in candidates[0], f"运行时 zst 候选：{candidates}")
        from shared import paths as shared_paths

        parsed = shared_paths.parse_model_manifest(candidates[0])
        check(parsed["format"] == "moc", f"zst 清单格式：{parsed}")
        payload = shared_paths.load_virtual_bytes(candidates[0])
        check(payload.startswith(b"{"), "zst 成员应是 model.json 内容")
        # 重复安装（目标 .zst 已存在且 force=False）→ 拒绝
        try:
            models.install_model_package(package, dest)
        except PackageError as exc:
            check("--force" in str(exc), f"应提示 --force：{exc}")
        else:
            raise AssertionError("重复 zst 安装应拒绝")


def test_install_dry_run_writes_nothing() -> None:
    with fx.TempDir("model-dry") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        dest = tmp / "installed"
        plan = models.install_model_package(result["outputs"][0], dest, dry_run=True)
        check(plan.get("dry_run") is True, "dry_run 标记")
        check(not dest.exists(), "dry-run 不应创建目录")
        check(bool(plan["plan"]), "dry-run 应给计划")


def test_install_zst_shadowed_by_directory_rejected() -> None:
    if not ZST_OK:
        print("  （未安装 zstandard → 跳过 .zst 用例）")
        return
    with fx.TempDir("model-shadow") as tmp:
        _models_dir, result = _build(tmp, formats="both")
        zip_path, zst_path = (Path(item) for item in result["outputs"])
        dest = tmp / "installed"
        models.install_model_package(zip_path, dest)
        try:
            models.install_model_package(zst_path, dest)
        except PackageError as exc:
            check("目录形式已存在" in str(exc), f"错误消息：{exc}")
            return
        raise AssertionError("目录已存在时应拒绝安装 .zst")


def test_install_zip_keep_old() -> None:
    with fx.TempDir("model-keep-old") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        package = Path(result["outputs"][0])
        dest = tmp / "installed"
        models.install_model_package(package, dest)
        models.install_model_package(package, dest, force=True, keep_old=True)
        olds = list(dest.glob(".mashiro.old-*"))
        check(len(olds) == 1, f"应保留旧目录：{olds}")


# --------------------------------------------------------------------------- #
# verify_model_tree
# --------------------------------------------------------------------------- #
def test_verify_model_tree_without_manifest() -> None:
    with fx.TempDir("model-tree") as tmp:
        _models_dir, result = _build(tmp, formats="zip")
        dest = tmp / "installed"
        models.install_model_package(result["outputs"][0], dest)
        report = models.verify_model_tree(dest / "mashiro")
        check(report.ok and not report.errors, f"结构自检：{report.errors}")
        # 删掉一个文件 → 结构自检失败（模型引用缺失）
        (dest / "mashiro" / "winter" / "data" / "model.moc").unlink()
        report = models.verify_model_tree(dest / "mashiro")
        check(not report.ok, "缺 moc 应被结构自检发现")


# --------------------------------------------------------------------------- #
# runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global FAILS
    for name, func in sorted(globals().items()):
        if not name.startswith("test_") or not callable(func):
            continue
        try:
            func()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            FAILS += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:                       # noqa: BLE001
            FAILS += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print("pack model tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
