# -*- coding: utf-8 -*-
"""``tools/release_preflight.py`` 的离线测试。

用临时目录构造“合法”与若干“非法”发布目录 / 便携 zip，不依赖真实发布包。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_release_preflight.py
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from tools import release_preflight as rp  # noqa: E402

FAILS = 0
ZIP_NAME = "MashiroPet-1.0.0-win64-portable.zip"
ROOT = "MashiroPet-portable/"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _legal_members() -> dict[str, bytes]:
    """一个结构合法的便携包：3 exe + 3 cmd + 4 个运行时 onnx + 根说明文件。"""
    onnx = b"onnx" * 100
    return {
        ROOT + "MashiroPet.exe": b"MZ" + b"x" * 64,
        ROOT + "MashiroPetPet.exe": b"MZ" + b"x" * 64,
        ROOT + "MashiroPetSetup.exe": b"MZ" + b"x" * 64,
        ROOT + "1-启动与设置.cmd": b"@echo off\r\n",
        ROOT + "3-启动语音.cmd": b"@echo off\r\n",
        ROOT + "4-换API.cmd": b"@echo off\r\n",
        ROOT + "NOTICE.md": "许可与版权".encode("utf-8"),
        ROOT + "LICENSE": b"GNU GPL v3\n",
        ROOT + "使用说明.md": "便携版使用说明".encode("utf-8"),
        ROOT + "resources/asr/sherpa-onnx-kws-test/configuration.json": b"{}",
        ROOT + "resources/asr/sherpa-onnx-kws-test/keywords.txt": "zhen bai @真白 :2.0 #0.25\n".encode(
            "utf-8"
        ),
        ROOT + "resources/asr/sherpa-onnx-kws-test/tokens.txt": b"a 0\n",
        ROOT
        + "resources/asr/sherpa-onnx-kws-test/encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": onnx,
        ROOT
        + "resources/asr/sherpa-onnx-kws-test/decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": onnx,
        ROOT
        + "resources/asr/sherpa-onnx-kws-test/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx": onnx,
        ROOT + "resources/asr/silero-vad/onnx/model.onnx": onnx,
    }


def _write_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)


def _manifest(package_id: str, license_name: str) -> dict:
    return {
        "schema": f"mashiropet.{package_id}/v1",
        "id": package_id,
        "version": "1.0.0",
        "license": {"name": license_name, "note": "test fixture"},
    }


def _make_release(
    directory: Path,
    *,
    members: dict[str, bytes] | None = None,
    license_name: str = "personal-fan-use-only",
    sums_mutator=None,
) -> Path:
    """构造一个发布目录；返回 zip 路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    zip_path = directory / ZIP_NAME
    _write_zip(zip_path, members if members is not None else _legal_members())

    (directory / "mashiro-models-1.0.0.modelpkg.zip").write_bytes(b"model-pkg")
    (directory / "mashiro-voice-1.0.0.voicepkg.zip").write_bytes(b"voice-pkg")
    (directory / "mashiro-models-1.0.0.manifest.json").write_text(
        json.dumps(_manifest("model-package", license_name), ensure_ascii=False),
        encoding="utf-8",
    )
    (directory / "mashiro-voice-1.0.0.manifest.json").write_text(
        json.dumps(_manifest("voice-package", license_name), ensure_ascii=False),
        encoding="utf-8",
    )
    (directory / "RELEASE-NOTES.md").write_text("release notes fixture\n", encoding="utf-8")

    lines = []
    for path in sorted(p for p in directory.iterdir() if p.is_file()):
        lines.append(f"{_sha256(path.read_bytes())}  {path.name}")
    if sums_mutator is not None:
        lines = sums_mutator(lines)
    (directory / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return zip_path


def _run(directory: Path, **overrides):
    kwargs = dict(
        repo_root=directory,
        receipt_path=directory / "release_receipt.json",
        check_git=False,
        check_docs=False,
        quiet=True,
    )
    kwargs.update(overrides)
    return rp.run_preflight(directory, **kwargs)


def _check_status(receipt: dict, check_id: str) -> str:
    for item in receipt["checks"]:
        if item["id"] == check_id:
            return item["status"]
    raise AssertionError(f"receipt 里没有检查项 {check_id}")


def _items(receipt: dict, check_id: str) -> list[str]:
    for item in receipt["checks"]:
        if item["id"] == check_id:
            return item["items"]
    raise AssertionError(f"receipt 里没有检查项 {check_id}")


# --------------------------------------------------------------------------- #
# 用例
# --------------------------------------------------------------------------- #
def test_legal_release_passes() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        _make_release(directory)
        receipt = _run(directory)
        check(receipt["ok"] is True, f"合法包应通过：{receipt['summary']['failed_checks']}")
        check(receipt["summary"]["failed"] == 0, "不应有 fail")
        check(receipt["version"] == "1.0.0", "版本应来自 zip 文件名")
        check(receipt["summary"]["files"] == 6, "应校验 6 个文件")
        check(receipt["summary"]["files_ok"] == 6, "6 个文件 hash 应全对")
        check(receipt["artifacts"]["portable_zip"]["sha256"], "receipt 应记录 zip sha256")
        check((directory / "release_receipt.json").is_file(), "应写出 release_receipt.json")
        for check_id in (
            "sha256sums",
            "portable_zip",
            "portable_root_docs",
            "portable_forbidden_files",
            "portable_character_assets",
            "portable_runtime_onnx",
            "asset_packages",
        ):
            check(_check_status(receipt, check_id) == "pass", f"{check_id} 应为 pass")


def test_character_assets_are_rejected() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        members = _legal_members()
        members[ROOT + "resources/models/mashiro/casual/model.moc"] = b"MOC"
        members[ROOT + "resources/models/mashiro/casual/idle.mtn"] = b"MTN"
        members[ROOT + "resources/audio_reference/ref.wav"] = b"RIFF"
        _make_release(directory, members=members)
        receipt = _run(directory)
        check(receipt["ok"] is False, "含角色资产应失败")
        check(_check_status(receipt, "portable_character_assets") == "fail", "应报角色资产")
        check(_check_status(receipt, "portable_forbidden_files") == "fail", "应报黑名单")
        text = "\n".join(_items(receipt, "portable_character_assets"))
        check("model.moc" in text and "ref.wav" in text, f"应列出具体文件：{text}")


def test_kws_test_wavs_are_rejected() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        members = _legal_members()
        members[
            ROOT + "resources/asr/sherpa-onnx-kws-test/test_wavs/0.wav"
        ] = b"RIFF" + b"\x00" * 32
        _make_release(directory, members=members)
        receipt = _run(directory)
        check(receipt["ok"] is False, "KWS test_wavs 应失败")
        check(_check_status(receipt, "portable_forbidden_files") == "fail", "wav 应触发黑名单")
        text = "\n".join(_items(receipt, "portable_forbidden_files"))
        check("test_wavs/0.wav" in text, f"应指出 test_wavs：{text}")


def test_config_and_api_key_are_rejected() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        members = _legal_members()
        members[ROOT + "config.json"] = b'{"brain": {"api_key": "sk-test"}}'
        members[ROOT + "API-KEY.txt"] = b"sk-test"
        _make_release(directory, members=members)
        receipt = _run(directory)
        check(receipt["ok"] is False, "含 config/key 应失败")
        text = "\n".join(_items(receipt, "portable_forbidden_files"))
        check("config.json" in text and "API-KEY.txt" in text, f"应列出 config/key：{text}")


def test_sha256_mismatch_is_rejected() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)

        def corrupt(lines: list[str]) -> list[str]:
            first = lines[0]
            name = first.split("  ", 1)[1]
            return ["0" * 64 + "  " + name] + lines[1:]

        _make_release(directory, sums_mutator=corrupt)
        receipt = _run(directory)
        check(receipt["ok"] is False, "hash 不符应失败")
        check(_check_status(receipt, "sha256sums") == "fail", "应报 SHA256 不一致")
        check(receipt["summary"]["files_ok"] < receipt["summary"]["files"], "files_ok 应减少")
        check((directory / "release_receipt.json").is_file(), "失败时也应写 receipt")


def test_asset_license_must_be_personal_fan_use_only() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        _make_release(directory, license_name="MIT")
        receipt = _run(directory)
        check(receipt["ok"] is False, "license 不对应失败")
        check(_check_status(receipt, "asset_packages") == "fail", "应报资产包 license")
        text = "\n".join(_items(receipt, "asset_packages"))
        check("personal-fan-use-only" in text, f"应说明期望 license：{text}")


def test_extra_non_runtime_onnx_is_rejected() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        members = _legal_members()
        members[
            ROOT
            + "resources/asr/sherpa-onnx-kws-test/encoder-epoch-99-avg-1-chunk-16-left-64.onnx"
        ] = b"onnx" * 100
        _make_release(directory, members=members)
        receipt = _run(directory)
        check(receipt["ok"] is False, "非白名单 onnx 应失败")
        check(_check_status(receipt, "portable_runtime_onnx") == "fail", "应报 onnx 白名单")
        text = "\n".join(_items(receipt, "portable_runtime_onnx"))
        check("epoch-99" in text, f"应指出多余 onnx：{text}")


def test_onnx_size_cap_is_enforced() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        _make_release(directory)
        receipt = _run(directory, max_onnx_mb=0.0001)
        check(receipt["ok"] is False, "超体积上限应失败")
        check(_check_status(receipt, "portable_runtime_onnx") == "fail", "应报体积上限")


def test_root_docs_are_required() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        members = _legal_members()
        del members[ROOT + "使用说明.md"]
        _make_release(directory, members=members)
        receipt = _run(directory)
        check(receipt["ok"] is False, "缺使用说明应失败")
        check(_check_status(receipt, "portable_root_docs") == "fail", "应报根说明文件")
        check(any("使用说明.md" in item for item in _items(receipt, "portable_root_docs")), "应指出使用说明.md")


def test_portable_only_skips_other_checks() -> None:
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        _make_release(directory)
        (directory / "SHA256SUMS.txt").unlink()
        (directory / "mashiro-models-1.0.0.manifest.json").unlink()
        receipt = _run(directory, portable_only=True)
        check(receipt["ok"] is True, f"portable-only 只查 zip：{receipt['summary']['failed_checks']}")
        check(receipt["mode"] == "portable-only", "mode 应为 portable-only")
        check(_check_status(receipt, "sha256sums") == "skip", "应跳过 SHA256SUMS")


def test_docs_gate_flags_legacy_names() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        release = root / "release"
        release.mkdir()
        (release / "RELEASE-NOTES.md").write_text("1-启动与设置.cmd 209.2 MB\n", encoding="utf-8")
        (root / "docs").mkdir()
        (root / "README.md").write_text("旧教程：1-setup.cmd\n", encoding="utf-8")
        (root / "NOTICE.md").write_text("personal-fan-use-only 再分发 商用\n", encoding="utf-8")
        receipt = _run(release, repo_root=root, docs_only=True)
        check(receipt["ok"] is False, "旧 cmd 名应失败")
        check(_check_status(receipt, "docs_consistency") == "fail", "应报文档口径")
        text = "\n".join(_items(receipt, "docs_consistency"))
        check("1-setup.cmd" in text, f"应指出旧口径：{text}")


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
        except Exception as exc:  # noqa: BLE001
            FAILS += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print("release preflight tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
