# -*- coding: utf-8 -*-
"""tools/switch_tts.py 自证：切换 / 回滚 / 非法输入（全部离线，不碰 TTS 服务）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "switch_tts.py"
PY = sys.executable


def run(*args: str, config: Path, history: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["MASHIRO_TTS_SWITCH_HISTORY"] = str(history)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [PY, "-X", "utf8", str(TOOL), "--config", str(config), *args],
        capture_output=True, text=True, encoding="utf-8", env=env,
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="switch-tts-"))
    try:
        config = tmp / "config.json"
        history = tmp / "history.jsonl"
        config.write_text(json.dumps({"tts": {"backend": "gsv", "endpoint": "http://127.0.0.1:9880"}}),
                          encoding="utf-8")

        r = run(config=config, history=history)
        assert r.returncode == 0 and "backend=gsv" in r.stdout, r.stdout + r.stderr

        r = run("--backend", "irodori", "--endpoint", "http://127.0.0.1:9881",
                config=config, history=history)
        assert r.returncode == 0 and "backend=irodori" in r.stdout, r.stdout + r.stderr
        data = json.loads(config.read_text(encoding="utf-8"))
        assert data["tts"]["backend"] == "irodori"
        assert data["tts"]["endpoint"] == "http://127.0.0.1:9881"
        assert (tmp / "config.json.bak-switch").is_file()

        r = run("--backend", "irodori-v5", config=config, history=history)  # 默认 endpoint 8088
        assert r.returncode == 0, r.stdout + r.stderr
        data = json.loads(config.read_text(encoding="utf-8"))
        assert data["tts"]["backend"] == "irodori-v5"
        assert data["tts"]["endpoint"] == "http://127.0.0.1:8088"

        r = run("--backend", "gsv", config=config, history=history)   # endpoint 用默认 9880
        assert r.returncode == 0
        data = json.loads(config.read_text(encoding="utf-8"))
        assert data["tts"]["backend"] == "gsv" and data["tts"]["endpoint"] == "http://127.0.0.1:9880"

        r = run("--rollback", config=config, history=history)
        assert r.returncode == 0 and "已回滚" in r.stdout, r.stdout + r.stderr
        data = json.loads(config.read_text(encoding="utf-8"))
        assert data["tts"]["backend"] == "irodori-v5", data

        r = run("--history", config=config, history=history)
        assert r.returncode == 0 and r.stdout.count("\n") >= 2, r.stdout

        r = run("--backend", "irodori", "--endpoint", "ftp://x", config=config, history=history)
        assert r.returncode != 0 and "http" in (r.stdout + r.stderr)

        r = run("--backend", "nope", config=config, history=history)
        assert r.returncode != 0

        r = run("--config", str(tmp / "missing.json"), config=config, history=history)
        assert r.returncode != 0

        print("switch-tts tests: ALL PASS")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
