# -*- coding: utf-8 -*-
"""Verify start-irodori-v5.ps1 auto-pairing (unified V5 model pack + Irodori engine)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
            # 1) Standalone Irodori-TTS-Server sibling dir
            engine = base / "Irodori-TTS-Server"
            (engine / ".venv" / "Scripts").mkdir(parents=True)
            (engine / ".venv" / "Scripts" / "python.exe").write_bytes(b"stub")
            (engine / "src" / "irodori_openai_tts").mkdir(parents=True)

            # 2) Unified Mashiro v5 model pack extracted under resources\tts\irodori-v5\
            pack = pet_root / "resources" / "tts" / "irodori-v5"
            (pack / "mashiro_v5_lora1500").mkdir(parents=True)
            (pack / "mashiro_v5_lora1500" / "model.safetensors").write_bytes(b"ckpt")
            (pack / "Semantic-DACVAE-Japanese-32dim").mkdir(parents=True)
            (pack / "Semantic-DACVAE-Japanese-32dim" / "weights.pth").write_bytes(b"codec")
            (pack / "voices").mkdir(parents=True)
            (pack / "voices" / "mashiro.wav").write_bytes(b"RIFF")
            (pack / "voices" / "voices.json").write_text('{"mashiro": {}}', encoding="utf-8")

            # 3) Legacy config.json pointing to GSV 9880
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
