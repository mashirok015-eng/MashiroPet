# -*- coding: utf-8 -*-
"""``tools/pack.py`` CLI 端到端测试（模型包 / 语音包 / portable 预检）。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_pack_cli.py
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for candidate in (APP_ROOT, TESTS_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import pack_fixtures as fx  # noqa: E402
from tools.packaging import cli  # noqa: E402

FAILS = 0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def _json_from(text: str):
    return json.loads(text)


# --------------------------------------------------------------------------- #
# argparse 行为
# --------------------------------------------------------------------------- #
def test_version_and_usage_exit() -> None:
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--version"])
    except SystemExit as exc:
        check(exc.code == 0, f"--version 退出码：{exc.code}")
    else:
        raise AssertionError("--version 应 SystemExit")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            cli.main(["model"])
    except SystemExit as exc:
        check(exc.code == 2, f"缺子命令退出码：{exc.code}")
        return
    raise AssertionError("缺子命令应 SystemExit 2")


# --------------------------------------------------------------------------- #
# 模型包 CLI
# --------------------------------------------------------------------------- #
def test_model_cli_build_verify_install() -> None:
    with fx.TempDir("cli-model") as tmp:
        models_dir = fx.make_model_tree(tmp)
        code, out, err = run_cli(
            [
                "model",
                "build",
                "--src",
                str(models_dir / "mashiro"),
                "--out",
                str(tmp / "dist"),
                "--format",
                "both",
                "--source-date-epoch",
                "1764000000",
                "--json",
            ]
        )
        check(code == 0, f"build 退出码 {code}：{err}")
        built = _json_from(out)
        outputs = [Path(item) for item in built["outputs"]]
        check(len(outputs) == 2, f"应产出 zip+zst：{outputs}")
        zip_path = next(item for item in outputs if item.suffix == ".zip")
        zst_path = next(item for item in outputs if item.suffix == ".zst")

        code, out, err = run_cli(["model", "verify", str(zip_path), "--json"])
        check(code == 0, f"verify 退出码 {code}：{err}")
        report = _json_from(out)
        check(report["ok"] is True and report["stats"]["costumes"] == 2, f"报告：{report}")

        dest = tmp / "installed"
        code, out, err = run_cli(
            ["model", "install", str(zst_path), "--dest", str(dest), "--json"]
        )
        check(code == 0, f"install 退出码 {code}：{err}")
        installed = _json_from(out)
        check(Path(installed["target"]).is_file(), f"目标：{installed['target']}")
        check(bool(installed["runtime_candidates"]), "安装后应探测到运行时路径")


def test_model_cli_verify_failure_exit_code() -> None:
    with fx.TempDir("cli-model-bad") as tmp:
        models_dir = fx.make_model_tree(tmp)
        code, out, err = run_cli(
            [
                "model",
                "build",
                "--src",
                str(models_dir / "mashiro"),
                "--out",
                str(tmp / "dist"),
                "--json",
            ]
        )
        check(code == 0, f"build 失败：{err}")
        package = Path(_json_from(out)["outputs"][0])
        bad = fx.rewrite_zip_raw(package, tmp / "bad.zip", drop=("payload/casual/model.json",))
        code, out, _err = run_cli(["model", "verify", str(bad)])
        check(code == 1, f"坏包应返回 1，实际 {code}")
        check("FAILED" in out, f"应打印失败：{out}")
        code, out, _err = run_cli(["model", "verify", str(bad), "--json"])
        check(code == 1 and _json_from(out)["ok"] is False, "json 失败报告")


def test_cli_package_error_returns_2() -> None:
    code, _out, err = run_cli(["model", "verify", str(APP_ROOT / "_data" / "no-such-pack.zip")])
    check(code == 2, f"坏路径应返回 2，实际 {code}")
    check("[pack] ERROR" in err, f"stderr：{err}")


# --------------------------------------------------------------------------- #
# 语音包 CLI
# --------------------------------------------------------------------------- #
def test_voice_cli_build_verify_install_audit() -> None:
    with fx.TempDir("cli-voice") as tmp:
        app_root, _voices = fx.make_voice_app(tmp / "source")
        code, out, err = run_cli(
            [
                "voice",
                "build",
                "--from-voices",
                "resources/tts/voices.json",
                "--app-root",
                str(app_root),
                "--voice-id",
                "mashiro",
                "--out",
                str(tmp / "dist"),
                "--source-date-epoch",
                "1764000000",
                "--json",
            ]
        )
        check(code == 0, f"voice build 退出码 {code}：{err}")
        package = Path(_json_from(out)["outputs"][0])

        code, out, err = run_cli(["voice", "verify", str(package), "--json"])
        check(code == 0 and _json_from(out)["ok"] is True, f"verify：{err}{out}")

        project = tmp / "project"
        code, out, err = run_cli(
            ["voice", "install", str(package), "--app-root", str(project), "--json"]
        )
        check(code == 0, f"voice install 退出码 {code}：{err}")
        result = _json_from(out)
        check(result["voice_id"] == "mashiro", f"结果：{result}")
        check((project / "resources" / "audio_reference" / "mashiro" / "ref1.mp3").is_file(), "音频")

        code, out, err = run_cli(
            ["voice", "audit", "--app-root", str(project), "--voice-id", "mashiro", "--json"]
        )
        check(code == 0 and _json_from(out)["ok"] is True, f"audit：{err}{out}")


# --------------------------------------------------------------------------- #
# portable（V2 预检）
# --------------------------------------------------------------------------- #
def test_portable_check_with_injected_probe() -> None:
    """V2 预检支持注入 module_probe（离线单测）：依赖齐全时 ok=True。"""
    from tools.packaging import portable

    report = portable.portable_check(module_probe=lambda name: True)
    check(report["ok"] is True, f"依赖齐全时预检应通过：{report['failures']}")
    check(report["failures"] == [], "不应有 failures")
    check(len(report["blockers"]) == 4, "应列出 4 个代码 blocker")


def test_portable_check_plan_spec() -> None:
    code, out, err = run_cli(["portable", "check", "--json"])
    check(code == 0, f"portable check 退出码 {code}：{err}")
    report = _json_from(out)
    check(isinstance(report["checks"], list) and report["checks"], "检查项")
    ids = {item["id"] for item in report["blockers"]}
    check({"app-root", "spawn-pet", "single-instance", "external-assets"} <= ids, f"blockers：{ids}")
    check(report["notes"], "notes")
    # 与具体机器无关：这里只要求检查项有名字和状态（本机缺 GUI 依赖会 fail，装全则 ok）
    check(all(item.get("name") and item.get("status") for item in report["checks"]), "检查项格式")

    code, out, _err = run_cli(["portable", "plan"])
    check(code == 0 and "PyInstaller" in out and "spawn-pet" in out, "plan 内容")

    with fx.TempDir("portable-spec") as tmp:
        spec = tmp / "packaging" / "MashiroPet.spec"
        code, out, err = run_cli(["portable", "spec", "--out", str(spec)])
        check(code == 0 and spec.is_file(), f"spec 生成失败：{err}")
        text = spec.read_text(encoding="utf-8")
        check("MashiroPetPet" in text and "MashiroPetSetup" in text and "COLLECT" in text,
              "spec 应含三个 exe + COLLECT")
        code, _out, err = run_cli(["portable", "spec", "--out", str(spec)])
        check(code == 2 and "--force" in err, f"重复生成应提示 --force：{err}")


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
    print("pack cli tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
