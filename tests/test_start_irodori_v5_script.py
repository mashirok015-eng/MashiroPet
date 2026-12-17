# -*- coding: utf-8 -*-
"""Verify start-irodori-v5.ps1 & portable_setup v5 diagnosis, auto-pairing, and auto-deploy dry-run."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import portable_setup as ps  # noqa: E402

SCRIPT = ROOT / "start-irodori-v5.ps1"


def _run_ps(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    merged_env.pop("MASHIRO_IRODORI_DIR", None)
    merged_env.pop("MASHIRO_V5_MODEL_DIR", None)
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        timeout=30,
    )


class StartIrodoriV5ScriptTest(unittest.TestCase):
    def test_script_is_ascii_only(self) -> None:
        raw = SCRIPT.read_bytes()
        non_ascii = [b for b in raw if b >= 128]
        self.assertEqual(non_ascii, [], "start-irodori-v5.ps1 must stay ASCII-only for PowerShell 5.1")

    def test_auto_discovers_unified_pack_and_standalone_server(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_pair_") as td:
            base = Path(td)
            pet_root = base / "MashiroPet-portable"
            engine = base / "Irodori-TTS-Server"
            (engine / ".venv" / "Scripts").mkdir(parents=True)
            (engine / ".venv" / "Scripts" / "python.exe").write_bytes(b"stub")
            (engine / "src" / "irodori_openai_tts").mkdir(parents=True)

            pack = pet_root / "resources" / "tts" / "irodori-v5"
            (pack / "mashiro_v5_lora1500").mkdir(parents=True)
            (pack / "mashiro_v5_lora1500" / "model.safetensors").write_bytes(b"ckpt")
            (pack / "Semantic-DACVAE-Japanese-32dim").mkdir(parents=True)
            (pack / "Semantic-DACVAE-Japanese-32dim" / "weights.pth").write_bytes(b"codec")
            (pack / "voices").mkdir(parents=True)
            (pack / "voices" / "mashiro.wav").write_bytes(b"RIFF")
            (pack / "voices" / "voices.json").write_text('{"mashiro": "mashiro.wav"}', encoding="utf-8")

            cfg_path = pet_root / "config.json"
            cfg_path.write_text(
                json.dumps({"tts": {"backend": "gsv", "endpoint": "http://127.0.0.1:9880"}}, ensure_ascii=False),
                encoding="utf-8",
            )

            proc = _run_ps(["-Root", str(pet_root), "-DryRun", "-NonInteractive"])
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            out = proc.stdout
            self.assertIn(str(engine), out)
            self.assertIn(str(pack / "mashiro_v5_lora1500" / "model.safetensors"), out)
            self.assertIn(str(pack / "Semantic-DACVAE-Japanese-32dim" / "weights.pth"), out)
            self.assertIn(str(pack / "voices"), out)
            self.assertIn("updated (tts.backend=irodori-v5, tts.endpoint=http://127.0.0.1:8088)", out)

            ok, kind, _ = ps.diagnose_irodori_engine_dir(str(engine))
            self.assertTrue(ok)
            self.assertEqual(kind, "valid")

    def test_diagnoses_legacy_v4_release_zip_accurately(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_v4_") as td:
            v4_dir = Path(td) / "Irodori-TTS-4"
            (v4_dir / "irodori_tts").mkdir(parents=True)
            (v4_dir / "irodori_tts" / "__init__.py").write_text("# v4 release code\n", encoding="utf-8")
            (v4_dir / "gradio_app_voicedesign.py").write_text("# v4 voice design\n", encoding="utf-8")

            proc = _run_ps(["-DiagnosePath", str(v4_dir)])
            self.assertEqual(proc.returncode, 2)
            self.assertIn("DIAG_KIND=legacy_v4", proc.stdout)
            self.assertIn("检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server", proc.stdout)

            ok, kind, msg = ps.diagnose_irodori_engine_dir(str(v4_dir))
            self.assertFalse(ok)
            self.assertEqual(kind, "legacy_v4")
            self.assertIn("检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server", msg)

    def test_diagnoses_bare_server_source_without_venv(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_novenv_") as td:
            srv_dir = Path(td) / "Irodori-TTS-Server-main"
            (srv_dir / "src" / "irodori_openai_tts").mkdir(parents=True)

            proc = _run_ps(["-DiagnosePath", str(srv_dir)])
            self.assertEqual(proc.returncode, 2)
            self.assertIn("DIAG_KIND=server_no_venv", proc.stdout)
            self.assertIn("检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server", proc.stdout)

            ok, kind, msg = ps.diagnose_irodori_engine_dir(str(srv_dir))
            self.assertFalse(ok)
            self.assertEqual(kind, "server_no_venv")
            self.assertIn("检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server", msg)

    def test_diagnoses_desktop_and_model_pack_mistake(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_misc_") as td:
            base = Path(td)
            desk = base / "Irodori TTS Desktop"
            desk.mkdir()
            (desk / "Irodori-TTS-Desktop.exe").write_bytes(b"MZ")
            p1 = _run_ps(["-DiagnosePath", str(desk)])
            self.assertEqual(p1.returncode, 2)
            self.assertIn("DIAG_KIND=desktop_app", p1.stdout)
            self.assertEqual(ps.diagnose_irodori_engine_dir(str(desk))[1], "desktop_app")

            mpack = base / "mashiro-v5-pack"
            (mpack / "mashiro_v5_lora1500").mkdir(parents=True)
            (mpack / "mashiro_v5_lora1500" / "model.safetensors").write_bytes(b"ckpt")
            p2 = _run_ps(["-DiagnosePath", str(mpack)])
            self.assertEqual(p2.returncode, 2)
            self.assertIn("DIAG_KIND=model_pack", p2.stdout)
            self.assertEqual(ps.diagnose_irodori_engine_dir(str(mpack))[1], "model_pack")

    def test_auto_install_dry_run_plan(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_autoinst_") as td:
            base = Path(td)
            pet_root = base / "MashiroPet-portable"
            pet_root.mkdir()
            target = base / "Auto-Irodori-TTS-Server"
            proc = _run_ps([
                "-Root", str(pet_root),
                "-AutoInstall",
                "-InstallDir", str(target),
                "-Proxy", "http://127.0.0.1:7890",
                "-DryRun",
                "-NonInteractive",
                "-SkipConfigSync",
            ])
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertIn("[DRY-RUN] Auto-install plan:", proc.stdout)
            self.assertIn(str(target), proc.stdout)
            self.assertIn("proxy=http://127.0.0.1:7890", proc.stdout)
            self.assertIn("cnMirrors=True", proc.stdout)

    def test_explicit_missing_model_fails_cleanly_noninteractive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="irodori_miss_") as td:
            base = Path(td)
            pet_root = base / "pet"
            pet_root.mkdir()
            engine = base / "Irodori-TTS-Server"
            (engine / ".venv" / "Scripts").mkdir(parents=True)
            (engine / ".venv" / "Scripts" / "python.exe").write_bytes(b"stub")
            (engine / "src" / "irodori_openai_tts").mkdir(parents=True)
            empty_model = base / "empty_model"
            empty_model.mkdir()

            proc = _run_ps([
                "-Root", str(pet_root),
                "-IrodoriDir", str(engine),
                "-ModelDir", str(empty_model),
                "-DryRun", "-NonInteractive", "-SkipConfigSync",
            ])
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("model.safetensors", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
