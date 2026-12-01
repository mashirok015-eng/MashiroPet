# -*- coding: utf-8 -*-
"""语音包 V1：build / verify / install / audit 测试。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_pack_voice.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for candidate in (APP_ROOT, TESTS_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import pack_fixtures as fx  # noqa: E402
from tools import audit_voice_prompt as voice_audit  # noqa: E402
from tools.packaging import voices  # noqa: E402
from tools.packaging.archive import build_zip_from_paths  # noqa: E402
from tools.packaging.jsonio import PackageError, sha256_file  # noqa: E402

FAILS = 0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _build(tmp: Path, *, with_weights: bool = False, names: str = "app", **kwargs):
    app_root, _voices_path = fx.make_voice_app(tmp / names, with_weights=with_weights)
    result = voices.build_voice_package(
        "resources/tts/voices.json",
        tmp / names / "dist",
        voice_id="mashiro",
        app_root=app_root,
        source_date_epoch=1764000000,
        **kwargs,
    )
    return app_root, result


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def test_build_without_weights_and_verify() -> None:
    with fx.TempDir("voice-build") as tmp:
        _app, result = _build(tmp)
        manifest = result["manifest"]
        check(manifest["schema"] == "mashiropet.voice-package/v1", "schema")
        voice = manifest["voice"]
        check(voice["id"] == "mashiro" and voice["gpt_weights"] is None, "默认不带权重")
        check(voice["ref_audio"].startswith("audio/mashiro/"), f"ref_audio={voice['ref_audio']}")
        check(len(voice["ref_audio_candidates"]) == 1, "应带 1 条候选参考音频")
        package = Path(result["outputs"][0])
        check(package.name.endswith(".voicepkg.zip"), f"输出：{package}")
        report = voices.verify_voice_package(package)
        check(report.ok, f"verify 应通过：{report.errors}")
        check(report.stats["voice_id"] == "mashiro", "stats.voice_id")
        check(any("权重" in item for item in report.warnings), "应提示无权重")


def test_build_with_weights() -> None:
    with fx.TempDir("voice-weights") as tmp:
        _app, result = _build(tmp, with_weights=True, include_weights=True)
        voice = result["manifest"]["voice"]
        check(voice["gpt_weights"] == "weights/mashiro/voice.ckpt", voice["gpt_weights"])
        check(voice["sovits_weights"] == "weights/mashiro/voice.pth", voice["sovits_weights"])
        report = voices.verify_voice_package(Path(result["outputs"][0]))
        check(report.ok, f"带权重包 verify：{report.errors}")
        check(not any("不含 GPT" in item for item in report.warnings), "不应再提示无权重")


def test_build_include_weights_requires_files() -> None:
    with fx.TempDir("voice-weights-missing") as tmp:
        app_root, _voices_path = fx.make_voice_app(tmp / "app", with_weights=False)
        try:
            voices.build_voice_package(
                "resources/tts/voices.json",
                tmp / "dist",
                app_root=app_root,
                include_weights=True,
            )
        except PackageError as exc:
            check("--include-weights" in str(exc), f"错误消息：{exc}")
            return
        raise AssertionError("缺权重时应拒绝 --include-weights")


def test_build_rejects_missing_ref_audio() -> None:
    with fx.TempDir("voice-missing-ref") as tmp:
        app_root, voices_path = fx.make_voice_app(tmp / "app")
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        data["voices"]["mashiro"]["ref_audio"] = "resources/audio_reference/nope.mp3"
        voices_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        try:
            voices.build_voice_package(
                "resources/tts/voices.json", tmp / "dist", app_root=app_root
            )
        except PackageError as exc:
            check("参考音频不存在" in str(exc), f"错误消息：{exc}")
            return
        raise AssertionError("参考音频缺失时应失败")


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
def test_verify_detects_tampered_audio() -> None:
    with fx.TempDir("voice-tamper") as tmp:
        _app, result = _build(tmp)
        package = Path(result["outputs"][0])
        bad = fx.rewrite_zip_raw(
            package, tmp / "bad.zip", extra={"payload/audio/mashiro/ref1.mp3": b"ID3tampered"}
        )
        report = voices.verify_voice_package(bad)
        check(not report.ok, "篡改音频应失败")
        check(any("sha256" in item or "大小" in item for item in report.errors), f"错误：{report.errors}")


def test_verify_detects_unreferenced_declaration() -> None:
    """清单自洽但 voice.ref_audio 不在 files 里 → 语义校验失败。"""
    with fx.TempDir("voice-semantic") as tmp:
        audio = fx.make_mp3(tmp / "src" / "other.mp3")
        manifest = {
            "schema": "mashiropet.voice-package/v1",
            "id": "x-voice",
            "version": "1.0.0",
            "created_at": "2026-11-28T00:00:00Z",
            "generator": "test",
            "voice": {
                "id": "x",
                "label": "x",
                "character": "x",
                "api_base": "http://127.0.0.1:9880",
                "ref_audio": "audio/x/missing.mp3",
                "prompt_text": "x",
                "prompt_lang": "ja",
                "text_lang": "ja",
            },
            "files": [
                {"path": "audio/x/other.mp3", "size": audio.stat().st_size, "sha256": sha256_file(audio)}
            ],
        }
        package = build_zip_from_paths(
            tmp / "bad.voicepkg.zip",
            [("payload/audio/x/other.mp3", audio)],
            manifest_name="voice.json",
            manifest_bytes=(json.dumps(manifest, ensure_ascii=False) + "\n").encode("utf-8"),
        )
        report = voices.verify_voice_package(package)
        check(not report.ok and any("ref_audio" in item for item in report.errors), f"错误：{report.errors}")


def test_verify_rejects_extra_member() -> None:
    with fx.TempDir("voice-extra") as tmp:
        _app, result = _build(tmp)
        package = Path(result["outputs"][0])
        bad = fx.rewrite_zip_raw(package, tmp / "extra.zip", extra={"payload/audio/x/evil.mp3": b"x"})
        report = voices.verify_voice_package(bad)
        check(not report.ok and any("未声明" in item for item in report.errors), f"错误：{report.errors}")


# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #
def test_install_into_empty_project() -> None:
    with fx.TempDir("voice-install") as tmp:
        _app, result = _build(tmp)
        package = Path(result["outputs"][0])
        project = tmp / "project"
        install = voices.install_voice_package(package, app_root=project)
        check(install["voice_id"] == "mashiro", "voice_id")
        audio = project / "resources" / "audio_reference" / "mashiro" / "ref1.mp3"
        check(audio.is_file(), f"音频应落盘：{audio}")
        voices_path = project / "resources" / "tts" / "voices.json"
        check(voices_path.is_file(), "voices.json 应创建")
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        check(data["default_voice"] == "mashiro", "无默认音色时应设为该音色")
        entry = data["voices"]["mashiro"]
        check(entry["ref_audio"] == "resources/audio_reference/mashiro/ref1.mp3", entry["ref_audio"])
        check(entry["gpt_weights"] == "", "无权重应为空串")
        check(entry["prompt_text"] == "テスト用のリファレンス音声です。", "prompt_text 应保留")
        check(entry["params"]["top_k"] == 5, "params 应保留")
        audit = voices.audit_installed_voice(project, voice_id="mashiro")
        check(audit.ok, f"audit 应通过（权重缺失只是 warn）：{audit.errors}")
        # 幂等：同包再装一次不需要 --force
        voices.install_voice_package(package, app_root=project)
        check((project / "_data" / "backups").is_dir(), "应备份 voices.json")


def test_install_weights() -> None:
    with fx.TempDir("voice-install-weights") as tmp:
        _app, result = _build(tmp, with_weights=True, include_weights=True)
        package = Path(result["outputs"][0])
        project = tmp / "project"
        voices.install_voice_package(package, app_root=project)
        check((project / "resources" / "tts" / "models" / "mashiro" / "voice.ckpt").is_file(), "ckpt")
        check((project / "resources" / "tts" / "models" / "mashiro" / "voice.pth").is_file(), "pth")
        audit = voices.audit_installed_voice(project, voice_id="mashiro")
        check(not any("gpt_weights" in item for item in audit.warnings), f"不应缺权重：{audit.warnings}")


def test_install_refuses_conflicting_voice_without_force() -> None:
    with fx.TempDir("voice-conflict") as tmp:
        _app, result = _build(tmp, names="source")
        package = Path(result["outputs"][0])
        project, voices_path = fx.make_voice_app(tmp / "target")
        try:
            voices.install_voice_package(package, app_root=project)
        except PackageError as exc:
            check("--force" in str(exc), f"应提示 --force：{exc}")
        else:
            raise AssertionError("已有不同音色条目时应拒绝")
        backup_before = list((project / "_data").glob("backups/*"))
        check(backup_before == [], "拒绝时不应写备份/改文件")
        install = voices.install_voice_package(package, app_root=project, force=True)
        check(bool(install.get("backup")), "force 覆盖前应备份 voices.json")
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        check("other" in data["voices"], "不应删掉其它音色")
        check(data["voices"]["mashiro"]["ref_audio"].startswith("resources/audio_reference/mashiro/"), "路径应指向安装位置")


def test_install_set_default() -> None:
    with fx.TempDir("voice-default") as tmp:
        _app, result = _build(tmp)
        package = Path(result["outputs"][0])
        project, voices_path = fx.make_voice_app(tmp / "target")
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        data["default_voice"] = "other"
        voices_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        voices.install_voice_package(package, app_root=project, force=True, set_default=True)
        data = json.loads(voices_path.read_text(encoding="utf-8"))
        check(data["default_voice"] == "mashiro", f"default_voice={data['default_voice']}")


def test_install_dry_run_writes_nothing() -> None:
    with fx.TempDir("voice-dry") as tmp:
        _app, result = _build(tmp)
        project = tmp / "project"
        plan = voices.install_voice_package(result["outputs"][0], app_root=project, dry_run=True)
        check(plan.get("dry_run") is True and plan["plan"], "dry-run 计划")
        check(not project.exists(), "dry-run 不应创建目录")


def test_audit_detects_missing_audio() -> None:
    with fx.TempDir("voice-audit") as tmp:
        _app, result = _build(tmp)
        project = tmp / "project"
        voices.install_voice_package(result["outputs"][0], app_root=project)
        (project / "resources" / "audio_reference" / "mashiro" / "ref1.mp3").unlink()
        audit = voices.audit_installed_voice(project, voice_id="mashiro")
        check(not audit.ok and any("ref_audio" in item for item in audit.errors), f"错误：{audit.errors}")


def test_build_is_deterministic() -> None:
    with fx.TempDir("voice-determinism") as tmp:
        app_root, _voices_path = fx.make_voice_app(tmp / "app")
        kwargs = dict(voice_id="mashiro", app_root=app_root, source_date_epoch=1764000000)
        first = voices.build_voice_package("resources/tts/voices.json", tmp / "d1", **kwargs)
        second = voices.build_voice_package("resources/tts/voices.json", tmp / "d2", **kwargs)
        check(first["manifest"] == second["manifest"], "清单应一致")
        check(
            sha256_file(Path(first["outputs"][0])) == sha256_file(Path(second["outputs"][0])),
            "同输入应产出同字节包",
        )


# --------------------------------------------------------------------------- #
# G3：tools/audit_voice_prompt.py（prompt_text ⇔ 参考音频文件名）
# --------------------------------------------------------------------------- #
def _write_prompt_registry(
    tmp: Path,
    *,
    prompt_text: str = "今日はいい天気ですね。",
    candidates: tuple[str, ...] = ("明日も晴れるといいね。",),
) -> Path:
    """造一份最小音色注册表：默认参考音频 + 候选（文件名=该段文本）。"""
    audio_dir = tmp / "resources" / "audio_reference"
    audio_dir.mkdir(parents=True, exist_ok=True)
    ref = audio_dir / f"{prompt_text}.mp3"
    ref.write_bytes(b"ID3ref")
    candidate_paths: list[str] = []
    for stem in candidates:
        candidate = audio_dir / f"{stem}.mp3"
        candidate.write_bytes(b"ID3cand")
        candidate_paths.append(str(candidate))
    data = {
        "default_voice": "mashiro",
        "voices": {
            "mashiro": {
                "label": "test",
                "character": "mashiro",
                "api_base": "http://127.0.0.1:9880",
                "timeout_s": 120,
                "gpt_weights": "",
                "sovits_weights": "",
                "ref_audio": str(ref),
                "ref_audio_candidates": candidate_paths,
                "prompt_text": prompt_text,
                "prompt_lang": "ja",
                "text_lang": "ja",
                "params": {},
            }
        },
    }
    return fx.write_json(tmp / "voices.json", data)


def test_voice_prompt_audit_filename_mode_passes_and_writes_json() -> None:
    with fx.TempDir("voice-prompt-audit") as tmp:
        registry = _write_prompt_registry(tmp)
        report = voice_audit.audit_voices(registry)
        check(report.ok, f"文件名模式应 PASS：{report.as_dict()}")
        check(report.audio_total == 2, f"应枚举 1 + 1 条参考音频：{report.audio_total}")
        check(report.strict_passed == 1, "默认参考音频的 prompt_text 断言应 1/1")
        check(report.failures == [], report.failures)

        out = tmp / "voice-audit.json"
        code = voice_audit.main(["--voices", str(registry), "--json", str(out)])
        check(code == 0, f"CLI exit 应为 0，实际 {code}")
        payload = json.loads(out.read_text(encoding="utf-8"))
        check(payload["schema"] == "mashiropet.voice-audit/v1", payload["schema"])
        check(payload["ok"] is True and payload["summary"]["failures"] == 0, payload["summary"])
        check(payload["summary"]["strict_passed"] == 1, payload["summary"])
        check(len(payload["entries"]) == 2, payload["entries"])


def test_voice_prompt_audit_points_at_mutated_entry() -> None:
    """故意改一条 prompt_text → 非零退出并指出 voice/条目。"""
    with fx.TempDir("voice-prompt-mutated") as tmp:
        registry = _write_prompt_registry(tmp)
        data = json.loads(registry.read_text(encoding="utf-8"))
        data["voices"]["mashiro"]["prompt_text"] = "故意改错的一句话"
        registry.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        report = voice_audit.audit_voices(registry)
        check(not report.ok, "prompt_text 被改后审计必须 FAIL")
        check(len(report.failures) == 1, report.failures)
        failure = report.failures[0]
        check(failure.voice_id == "mashiro" and failure.role == "ref_audio", failure)
        check("prompt_text" in failure.detail and "不一致" in failure.detail, failure.detail)

        out = tmp / "audit-fail.json"
        code = voice_audit.main(["--voices", str(registry), "--json", str(out)])
        check(code == 1, f"不一致时 exit 应为 1，实际 {code}")
        payload = json.loads(out.read_text(encoding="utf-8"))
        check(payload["ok"] is False and payload["summary"]["failures"] == 1, payload["summary"])


def test_voice_prompt_audit_flags_missing_candidate() -> None:
    with fx.TempDir("voice-prompt-missing") as tmp:
        registry = _write_prompt_registry(tmp)
        data = json.loads(registry.read_text(encoding="utf-8"))
        missing = Path(data["voices"]["mashiro"]["ref_audio_candidates"][0])
        missing.unlink()
        report = voice_audit.audit_voices(registry)
        check(not report.ok, "候选参考音频缺失必须 FAIL")
        check(any(item.role == "ref_audio_candidates[0]" for item in report.failures),
              [item.role for item in report.failures])


def test_voice_prompt_audit_asr_gate_uses_injected_transcriber() -> None:
    with fx.TempDir("voice-prompt-asr") as tmp:
        registry = _write_prompt_registry(tmp)

        # 正常回读：文件名即文本 → 相似度 1.0，条目一致率 100%
        good = voice_audit.audit_voices(registry, asr_transcriber=lambda path: Path(path).stem)
        check(good.asr["available"] is True, good.asr)
        check(good.asr["agreement"] == 1.0, good.asr)
        check(good.asr["mean_similarity"] == 1.0, good.asr)
        check(good.ok is True, good.as_dict())

        # 回读完全对不上 → 条目一致率 0% < 95%，ASR 门禁必须 FAIL（文件名模式仍 PASS）
        bad = voice_audit.audit_voices(
            registry, asr_transcriber=lambda path: "全く関係のない別の文章です。",
        )
        check(bad.failures == [], "文件名模式不应被 ASR 噪声改判")
        check(bad.asr["passed"] == 0 and bad.asr["agreement"] == 0.0, bad.asr)
        check(bad.ok is False, "ASR 条目一致率 0% 必须整体 FAIL")


def test_voice_prompt_audit_real_registry_has_8_reference_entries() -> None:
    """真白注册表 G3 回归：8 条参考音频存在且 prompt_text 逐字等于默认 ref 的文件名。"""
    registry = APP_ROOT / "resources" / "tts" / "voices.json"
    if not registry.is_file():
        print("      (skip: resources/tts/voices.json 不在)")
        return
    report = voice_audit.audit_voices(registry)
    if not report.entries or not all(entry.audio_exists for entry in report.entries):
        print("      (skip: 参考音频未随仓库分发)")
        return
    check(report.ok, f"真白注册表 G3 应 PASS：{report.failures}")
    check(report.audio_total >= 8, f"真白应有 8 条参考音频（默认+候选）：{report.audio_total}")
    check(report.strict_passed == len(report.strict_entries),
          f"prompt_text 逐字断言应全过：{report.strict_passed}/{len(report.strict_entries)}")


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
    print("pack voice tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
