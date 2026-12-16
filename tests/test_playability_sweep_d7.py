# -*- coding: utf-8 -*-
"""D7 7.3 批量可播性抽样工具自证（离线 / 不弹窗 / 不碰真实资源写入）。

覆盖：
1. `--mode manifest`：临时目录（Cubism2 + Cubism3）、10 动作确定性抽样、`--limit`/`--costumes` 过滤、JSON 报告落盘；
2. 异常检测：`.mtn` 缺失或为 HTML 错误页时，`ok=False`、记录 `failed_motions`、CLI 返回非零退出码；
3. 已知风险标注（`live_event_242_ur`）与 `--mode live` 不弹窗纪律（强制 `--hidden` / `--no-gui`）及 stub live runner 聚合；
4. 若本地存在 `resources/models_patched/mashiro`（74 套），只读验证全量 74 套 × 10 动作 = 740 动作清单全过。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_playability_sweep_d7.py
"""

from __future__ import annotations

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
    except Exception:  # noqa: BLE001
        pass

from tools import playability_sweep as sweep_tool  # noqa: E402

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
def _temp_dir(prefix: str = "playability-"):
    """仓库内临时目录（避免沙箱下 tempfile.mkdtemp 0o700 不可写问题）。"""
    base = APP_ROOT / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _make_cubism2_costume(
    models_dir: Path,
    character: str,
    slug: str,
    motion_names: list[str],
    *,
    include_idle: bool = True,
) -> Path:
    cdir = models_dir / character / slug
    (cdir / "data" / "textures").mkdir(parents=True, exist_ok=True)
    (cdir / "data" / "motions").mkdir(parents=True, exist_ok=True)
    (cdir / "data" / "expressions").mkdir(parents=True, exist_ok=True)

    (cdir / "data" / "model.moc").write_bytes(b"MOC\x00dummy")
    (cdir / "data" / "physics.json").write_text("{}", encoding="utf-8")
    (cdir / "data" / "textures" / "texture_00.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (cdir / "data" / "expressions" / "smile01.exp.json").write_text("{}", encoding="utf-8")

    motions: dict[str, list[dict[str, str]]] = {}
    all_names = list(motion_names)
    if include_idle and "idle01" not in all_names:
        all_names.append("idle01")
    for name in all_names:
        rel = f"data/motions/{name}.mtn"
        (cdir / rel).write_text(
            f"# Live2D Animator Motion Data\n$fps=30\nPARAM_ANGLE_X=0.000,0.100,0.000\n",
            encoding="utf-8",
        )
        motions[name] = [{"file": rel}]

    manifest = {
        "model": "data/model.moc",
        "textures": ["data/textures/texture_00.png"],
        "physics": "data/physics.json",
        "motions": motions,
        "expressions": [{"name": "smile01", "file": "data/expressions/smile01.exp.json"}],
    }
    (cdir / "model.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return cdir


def _make_cubism3_costume(models_dir: Path, character: str, slug: str, motion_names: list[str]) -> Path:
    cdir = models_dir / character / slug
    (cdir / "textures").mkdir(parents=True, exist_ok=True)
    (cdir / "motions").mkdir(parents=True, exist_ok=True)
    (cdir / "expressions").mkdir(parents=True, exist_ok=True)

    (cdir / f"{slug}.moc3").write_bytes(b"MOC3dummy")
    (cdir / "textures" / "texture_00.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (cdir / "expressions" / "exp_smile01.exp3.json").write_text("{}", encoding="utf-8")

    motions: dict[str, list[dict[str, str]]] = {}
    for name in motion_names:
        rel = f"motions/{name}.motion3.json"
        (cdir / rel).write_text('{"Version": 3, "Curves": []}', encoding="utf-8")
        motions[name] = [{"File": rel}]

    manifest = {
        "Version": 3,
        "FileReferences": {
            "Moc": f"{slug}.moc3",
            "Textures": ["textures/texture_00.png"],
            "Motions": motions,
            "Expressions": [{"Name": "exp_smile01", "File": "expressions/exp_smile01.exp3.json"}],
        },
    }
    (cdir / f"{slug}.model3.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return cdir


# --------------------------------------------------------------------------- #
# 1) manifest 模式：抽样 10 动作 + Cubism2/3 + 确定性 + 落盘 JSON
# --------------------------------------------------------------------------- #
def test_manifest_sweep_sampling_and_report() -> None:
    with _temp_dir("manifest-") as tmp:
        models_dir = tmp / "models"
        _make_cubism2_costume(
            models_dir, "testchar", "alpha",
            [f"act{i:02d}" for i in range(1, 15)],
        )
        _make_cubism2_costume(
            models_dir, "testchar", "beta",
            [f"smile{i:02d}" for i in range(1, 7)],
        )
        _make_cubism3_costume(
            models_dir, "testchar", "gamma_moc3",
            [f"mtn_happy{i:02d}_C" for i in range(1, 13)],
        )

        report = sweep_tool.sweep_playability(
            models_dir=models_dir,
            character="testchar",
            mode="manifest",
            motions_per_costume=10,
            seed=42,
        )
        check("schema", report.get("schema"), sweep_tool.SCHEMA)
        check("ok=True", report.get("ok"), True)
        check("mode=manifest", report.get("mode"), "manifest")
        check("live_ui_mode=none", report.get("live_ui_mode"), "none")
        check("total_costumes", report["summary"]["total_costumes"], 3)
        check("passed", report["summary"]["passed"], 3)
        check("failed", report["summary"]["failed"], 0)
        check("motions_sampled_total (10+7+10)", report["summary"]["motions_sampled_total"], 27)
        check("motions_passed_total", report["summary"]["motions_passed_total"], 27)

        by_slug = {c["slug"]: c for c in report["costumes"]}
        check("alpha 抽样 10 个非 idle 动作", len(by_slug["alpha"]["sampled_motions"]), 10)
        check_true("alpha 未抽进 idle01", "idle01" not in by_slug["alpha"]["sampled_motions"])
        check("alpha 覆盖率 10/15", by_slug["alpha"]["motion_coverage_ratio"], round(10 / 15, 4))
        check("beta 动作不足 10 时全抽含 idle01", len(by_slug["beta"]["sampled_motions"]), 7)
        check_true("beta 补充了 idle01", "idle01" in by_slug["beta"]["sampled_motions"])
        check("gamma_moc3 格式 moc3", by_slug["gamma_moc3"]["model_format"], "moc3")
        check("gamma_moc3 抽样 10 个", len(by_slug["gamma_moc3"]["sampled_motions"]), 10)

        # 确定性：同 seed 两次抽样完全一致
        report2 = sweep_tool.sweep_playability(
            models_dir=models_dir,
            character="testchar",
            mode="manifest",
            motions_per_costume=10,
            seed=42,
        )
        check(
            "同 seed 抽样确定性",
            [c["sampled_motions"] for c in report2["costumes"]],
            [c["sampled_motions"] for c in report["costumes"]],
        )

        # CLI 落盘校验
        out_json = tmp / "out" / "playability.json"
        code = sweep_tool.main([
            "--models-dir", str(models_dir),
            "--character", "testchar",
            "--mode", "manifest",
            "--motions", "10",
            "--out", str(out_json),
            "--quiet",
        ])
        check("CLI exit code 0", code, 0)
        check_true("报告文件已写入", out_json.is_file())
        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        check("落盘报告 total_costumes", loaded["summary"]["total_costumes"], 3)


# --------------------------------------------------------------------------- #
# 2) --limit / --costumes 过滤与未知服装报错
# --------------------------------------------------------------------------- #
def test_limit_and_costumes_filter() -> None:
    with _temp_dir("filter-") as tmp:
        models_dir = tmp / "models"
        for slug in ("c1", "c2", "c3"):
            _make_cubism2_costume(models_dir, "testchar", slug, ["smile01", "angry01"])

        r_lim = sweep_tool.sweep_playability(
            models_dir=models_dir, character="testchar", limit=2,
        )
        check("limit=2 数量", r_lim["summary"]["total_costumes"], 2)

        r_sel = sweep_tool.sweep_playability(
            models_dir=models_dir, character="testchar", costumes=["c3", "c1"],
        )
        check("costumes 指定顺序", [c["slug"] for c in r_sel["costumes"]], ["c3", "c1"])

        bad_code = sweep_tool.main([
            "--models-dir", str(models_dir),
            "--character", "testchar",
            "--costumes", "c1,no_such_costume",
            "--out", "-",
            "--quiet",
        ])
        check("未知服装 CLI 返回 2", bad_code, 2)


# --------------------------------------------------------------------------- #
# 3) 损坏检测：缺失 .mtn / HTML 错误页
# --------------------------------------------------------------------------- #
def test_detects_missing_and_html_motion() -> None:
    with _temp_dir("broken-") as tmp:
        models_dir = tmp / "models"
        c_html = _make_cubism2_costume(
            models_dir, "testchar", "bad_html", ["smile01"], include_idle=False,
        )
        (c_html / "data" / "motions" / "smile01.mtn").write_text(
            "<!doctype html><html><body>502</body></html>",
            encoding="utf-8",
        )
        c_miss = _make_cubism2_costume(
            models_dir, "testchar", "bad_missing", ["smile01"], include_idle=False,
        )
        (c_miss / "data" / "motions" / "smile01.mtn").unlink()

        out_json = tmp / "playability-bad.json"
        code = sweep_tool.main([
            "--models-dir", str(models_dir),
            "--character", "testchar",
            "--mode", "manifest",
            "--motions", "10",
            "--out", str(out_json),
            "--quiet",
        ])
        check("损坏模型 CLI 返回 1", code, 1)
        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        check("损坏报告 ok=False", loaded["ok"], False)
        check("损坏报告 failed=2", loaded["summary"]["failed"], 2)
        by_slug = {c["slug"]: c for c in loaded["costumes"]}
        check_true("bad_html 标 HTML 错误", any("HTML" in e for e in by_slug["bad_html"]["errors"]))
        check_true("bad_missing 记录 failed_motions", len(by_slug["bad_missing"]["failed_motions"]) == 1)


# --------------------------------------------------------------------------- #
# 4) 已知风险标注 + live 不弹窗命令纪律 + live_runner 聚合
# --------------------------------------------------------------------------- #
def test_known_risk_and_live_runner() -> None:
    with _temp_dir("live-") as tmp:
        models_dir = tmp / "models"
        _make_cubism2_costume(models_dir, "mashiro", "casual", [f"act{i:02d}" for i in range(1, 12)])
        _make_cubism2_costume(models_dir, "mashiro", "live_event_242_ur", [f"act{i:02d}" for i in range(1, 12)])

        cmd_hidden = sweep_tool._build_live_pet_command(
            port=39000, token="t", character="mashiro", slug="casual",
            models_dir=models_dir, max_seconds=30.0, no_gui=False,
        )
        check_true("live 默认带 --hidden（严禁弹窗）", "--hidden" in cmd_hidden)
        check_true("live 默认不带 --no-gui", "--no-gui" not in cmd_hidden)

        cmd_nogui = sweep_tool._build_live_pet_command(
            port=39000, token="t", character="mashiro", slug="casual",
            models_dir=models_dir, max_seconds=30.0, no_gui=True,
        )
        check_true("live --no-gui 带 --no-gui", "--no-gui" in cmd_nogui)

        def fake_live_runner(character, slug, mdir, sampled, **_kwargs):
            if slug == "live_event_242_ur":
                return {
                    "ok": False,
                    "exit_code": 3221225477,
                    "passed_motions": sampled[:2],
                    "failed_motions": [{"motion": sampled[2], "error": "子进程退出（exit=3221225477）"}],
                    "errors": ["pet 非零退出码：3221225477"],
                    "live_duration_ms": 120.5,
                }
            return {
                "ok": True,
                "exit_code": 0,
                "passed_motions": list(sampled),
                "failed_motions": [],
                "errors": [],
                "live_duration_ms": 88.0,
            }

        report = sweep_tool.sweep_playability(
            models_dir=models_dir,
            character="mashiro",
            mode="live",
            motions_per_costume=10,
            seed=42,
            live_runner=fake_live_runner,
        )
        check("live_ui_mode=hidden", report["live_ui_mode"], "hidden")
        check("live 整体 ok=False（242 崩溃）", report["ok"], False)
        check("live passed=1 / failed=1", (report["summary"]["passed"], report["summary"]["failed"]), (1, 1))
        check("known_risk_costumes 含 242", report["summary"]["known_risk_costumes"], ["live_event_242_ur"])
        by_slug = {c["slug"]: c for c in report["costumes"]}
        check("242 known_risk level", by_slug["live_event_242_ur"]["known_risk"]["level"], "native_crash_residual")
        check("casual live passed_motions=10", len(by_slug["casual"]["passed_motions"]), 10)


# --------------------------------------------------------------------------- #
# 5) 若仓库存在 74 套真模型，只读核验 74 套 × 10 动作清单全绿
# --------------------------------------------------------------------------- #
def test_real_74_costumes_manifest_if_present() -> None:
    real_dir = APP_ROOT / "resources" / "models_patched" / "mashiro"
    if not real_dir.is_dir():
        print("  [SKIP] 本地未安装 resources/models_patched/mashiro，跳过 74 套实盘 manifest 检查")
        return
    report = sweep_tool.sweep_playability(
        models_dir="resources/models_patched",
        character="mashiro",
        mode="manifest",
        motions_per_costume=10,
        seed=42,
    )
    check("74 套真模型 ok=True", report["ok"], True)
    check("74 套真模型 total_costumes", report["summary"]["total_costumes"], 74)
    check("74 套真模型 passed", report["summary"]["passed"], 74)
    check("74 套真模型 motions_sampled_total=740", report["summary"]["motions_sampled_total"], 740)
    check("74 套真模型 motions_passed_total=740", report["summary"]["motions_passed_total"], 740)
    check_true(
        "74 套真模型标注 live_event_242_ur 已知风险",
        "live_event_242_ur" in report["summary"]["known_risk_costumes"],
    )


def main() -> int:
    print("== D7 7.3 批量可播性抽样工具自证（离线 / 不弹窗）==")
    test_manifest_sweep_sampling_and_report()
    test_limit_and_costumes_filter()
    test_detects_missing_and_html_motion()
    test_known_risk_and_live_runner()
    test_real_74_costumes_manifest_if_present()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("playability sweep self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
