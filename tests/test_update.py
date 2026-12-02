# -*- coding: utf-8 -*-
"""显式更新器自证：版本比较 / SHA 清单 / 安全解压 / 数据迁移白名单 / 失败可追溯。"""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host import update as updater

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    ok = got == want
    print("  [%s] %s = %r (want %r)" % ("PASS" if ok else "FAIL", label, got, want))
    if not ok:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def test_version_compare() -> None:
    check("1.1.0 > 1.0.4", updater.is_newer("1.1.0", "1.0.4"), True)
    check("v1.0.4 == 1.0.4", updater.is_newer("v1.0.4", "1.0.4"), False)
    check("1.0.10 > 1.0.9", updater.is_newer("1.0.10", "1.0.9"), True)
    check("parse suffix", updater.parse_version("v1.2.3-beta"), (1, 2, 3, "beta"))


def test_sums_parse() -> None:
    text = "a" * 64 + "  MashiroPet-1.1.0-win64-portable.zip\n" + \
           "b" * 64 + " *SHA256SUMS.txt\n"
    sums = updater._parse_sums(text)
    check("zip hash", sums.get("MashiroPet-1.1.0-win64-portable.zip"), "a" * 64)
    check("star stripped", sums.get("SHA256SUMS.txt"), "b" * 64)


def test_safe_extract() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        good = root / "good.zip"
        with zipfile.ZipFile(good, "w") as zf:
            zf.writestr("MashiroPet-portable/MashiroPet.exe", b"MZ")
            zf.writestr("MashiroPet-portable/resources/a.txt", b"x")
        updater._safe_extract(good, root / "out")
        check("normal extract", (root / "out/MashiroPet-portable/MashiroPet.exe").is_file(), True)

        bad = root / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("../evil.txt", b"x")
        try:
            updater._safe_extract(bad, root / "bad-out")
            check("path traversal rejected", True, False)
        except updater.UpdateError as exc:
            check("path traversal rejected", "不安全路径" in str(exc), True)


def test_migrate_whitelist_and_model_exclusion() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        old = root / "old"
        new = root / "new"
        (old / "data").mkdir(parents=True)
        (old / "data/mashiro.db").write_bytes(b"db")
        (old / "_data/logs").mkdir(parents=True)
        (old / "_data/logs/run.log").write_text("log", encoding="utf-8")
        (old / "_data/update").mkdir(parents=True)
        (old / "_data/update/old.zip").write_bytes(b"old")
        (old / "resources/tts/models/mashiro").mkdir(parents=True)
        (old / "resources/tts/models/mashiro/a.ckpt").write_bytes(b"ckpt")
        (old / "resources/tts/voices.json").write_text("{}", encoding="utf-8")
        (old / "resources/asr/sensevoice").mkdir(parents=True)
        (old / "resources/asr/sensevoice/a.gguf").write_bytes(b"gguf")
        (old / "resources/models_patched/mashiro/casual").mkdir(parents=True)
        (old / "resources/models_patched/mashiro/casual/model.json").write_text("{}", encoding="utf-8")
        (old / "config.json").write_text('{"a":1}', encoding="utf-8")
        new.mkdir()
        report = {"steps": [], "errors": []}
        updater.migrate_data(old, new, report)
        check("config copied", (new / "config.json").is_file(), True)
        check("db copied", (new / "data/mashiro.db").is_file(), True)
        check("logs copied", (new / "_data/logs/run.log").is_file(), True)
        check("old update staging skipped", (new / "_data/update/old.zip").exists(), False)
        check("voice models copied", (new / "resources/tts/models/mashiro/a.ckpt").is_file(), True)
        check("asr copied", (new / "resources/asr/sensevoice/a.gguf").is_file(), True)
        check("old model pack NOT copied", (new / "resources/models_patched").exists(), False)
        check("no migration errors", report["errors"], [])
        check("model exclusion recorded", any("models_patched" in x for x in report["skipped_items"]), True)


def test_failure_report_is_written() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "MashiroPet.exe").write_bytes(b"MZ")
        (root / "VERSION").write_text("1.0.4\n", encoding="utf-8")
        info = {"ok": True, "is_newer": True, "current": "1.0.4", "latest": "1.1.0",
                "tag": "v1.1.0", "portable": {}, "sums_url": ""}
        res = updater.apply_update(root, info)
        check("invalid asset -> not ok", res["ok"], False)
        check("error mentions asset", "资产" in res["error"] or "信息不完整" in res["error"], True)
        report = Path(res["report_path"])
        check("report exists", report.is_file(), True)
        data = json.loads(report.read_text(encoding="utf-8"))
        check("report has error", bool(data.get("error")), True)
        check("old dir untouched", (root / "VERSION").read_text(encoding="utf-8").strip(), "1.0.4")


def main() -> int:
    print("== 显式更新器自证 ==")
    test_version_compare()
    test_sums_parse()
    test_safe_extract()
    test_migrate_whitelist_and_model_exclusion()
    test_failure_report_is_written()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("update self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
