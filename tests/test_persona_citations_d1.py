"""D1 人设载体与引文侧车测试（不依赖 pytest；``python tests/test_persona_citations_d1.py`` 可直接跑）。

覆盖：
1. ``resources/characters/仓田真白/persona_citations.json`` 通过 ``tools/check_persona_citations.py`` 全项校验，
   且 17 个单元全部带合法 ``kind``（``fact`` / ``tendency`` / ``example``）并三类齐全。
2. ``check_persona_citations.check()`` 对缺失 ``kind``、非法 ``kind``、引文/sha256 篡改能准确拦截。
3. ``PersonaLoader`` 与 ``build_system_prompt`` 的首段逐字契约及 ``strip_persona_noise`` 不误伤原生人设。
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.brain import prompt as prompt_mod  # noqa: E402
from host.brain.actions import build_vocabulary  # noqa: E402
from host.brain.persona import PersonaLoader  # noqa: E402
from tools import check_persona_citations  # noqa: E402

_SCRATCH = APP_ROOT / ".d1-tests"
_MASHIRO = "仓田真白"
_SIDECAR = APP_ROOT / "resources" / "characters" / _MASHIRO / "persona_citations.json"


def _scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_mashiro_persona_citations_sidecar_pass() -> None:
    """真白 17 条引文侧车全项通过，且 kind 覆盖 fact / tendency / example 三类。"""
    ok, detail = check_persona_citations.check(_MASHIRO, _SIDECAR, quiet=True)
    assert ok, detail

    doc = json.loads(_SIDECAR.read_text(encoding="utf-8-sig"))
    units = doc.get("units") or []
    assert len(units) == 17, len(units)
    kinds = {u.get("kind") for u in units}
    assert kinds == set(check_persona_citations.VALID_KINDS), kinds


def test_check_persona_citations_rejects_missing_and_invalid_kind() -> None:
    """缺少 kind 或 kind 不在合法枚举内时，校验必须失败并给出明确提示。"""
    tmp = _scratch("kind-check")
    try:
        base = json.loads(_SIDECAR.read_text(encoding="utf-8-sig"))

        missing_doc = json.loads(json.dumps(base, ensure_ascii=False))
        missing_doc["units"][0].pop("kind", None)
        missing_path = tmp / "missing_kind.json"
        missing_path.write_text(json.dumps(missing_doc, ensure_ascii=False), encoding="utf-8")
        ok_missing, detail_missing = check_persona_citations.check(
            _MASHIRO, missing_path, quiet=True
        )
        assert not ok_missing, "缺少 kind 应判失败"
        assert "缺少 kind" in detail_missing, detail_missing

        bad_doc = json.loads(json.dumps(base, ensure_ascii=False))
        bad_doc["units"][0]["kind"] = "opinion"
        bad_path = tmp / "bad_kind.json"
        bad_path.write_text(json.dumps(bad_doc, ensure_ascii=False), encoding="utf-8")
        ok_bad, detail_bad = check_persona_citations.check(
            _MASHIRO, bad_path, quiet=True
        )
        assert not ok_bad, "非法 kind 应判失败"
        assert "kind 非法" in detail_bad, detail_bad
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_check_persona_citations_rejects_tampered_quote_and_sha() -> None:
    """篡改引文或 sha256 时，按行回读校验必须失败。"""
    tmp = _scratch("tamper-check")
    try:
        base = json.loads(_SIDECAR.read_text(encoding="utf-8-sig"))

        bad_quote_doc = json.loads(json.dumps(base, ensure_ascii=False))
        bad_quote_doc["units"][0]["quote"] = "不存在的引文内容"
        bad_quote_path = tmp / "bad_quote.json"
        bad_quote_path.write_text(json.dumps(bad_quote_doc, ensure_ascii=False), encoding="utf-8")
        ok_quote, detail_quote = check_persona_citations.check(
            _MASHIRO, bad_quote_path, quiet=True
        )
        assert not ok_quote, "篡改引文应判失败"
        assert "sha256 不匹配" in detail_quote and "不在" in detail_quote, detail_quote

        bad_sha_doc = json.loads(json.dumps(base, ensure_ascii=False))
        bad_sha_doc["units"][0]["sha256"] = "0" * 64
        bad_sha_path = tmp / "bad_sha.json"
        bad_sha_path.write_text(json.dumps(bad_sha_doc, ensure_ascii=False), encoding="utf-8")
        ok_sha, detail_sha = check_persona_citations.check(
            _MASHIRO, bad_sha_path, quiet=True
        )
        assert not ok_sha, "篡改 sha256 应判失败"
        assert "sha256 不匹配" in detail_sha, detail_sha
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_persona_loader_verbatim_and_noise_filter() -> None:
    """PersonaLoader 契约（A_+soul 原样拼接不 strip）与 strip_persona_noise 不误伤真白原生人设。"""
    loader = PersonaLoader(str(APP_ROOT / "resources" / "characters"))
    persona = loader.load_for("mashiro")
    assert persona.display == _MASHIRO, persona.display
    assert persona.files == ("A_仓田真白.md", "soul.md"), persona.files
    assert persona.warnings == (), persona.warnings
    assert persona.first_segment() == persona.text
    assert persona.chars == 9053, persona.chars

    vocab = build_vocabulary(
        character_id="mashiro",
        ready_payload={
            "character": "mashiro",
            "model_format": "moc",
            "motion_names": ["smile01", "idle01"],
            "expression_names": ["default", "smile01"],
        },
        prompt_data=None,
    )
    built = prompt_mod.build_system_prompt(
        character="mashiro",
        persona_text=persona.text,
        vocab=vocab,
        display_name=_MASHIRO,
    )
    assert built.sections[0].text == persona.text
    assert built.text.startswith(persona.text)

    assert prompt_mod.strip_persona_noise(persona.text) == ""
    assert prompt_mod.strip_persona_noise("她容易慌，语速变快") == "容易慌\n语速变快"


def main() -> int:
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("  PASS  %s" % name)
            except AssertionError as exc:
                failed += 1
                print("  FAIL  %s: %s" % (name, exc))
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("  FAIL  %s: %s: %s" % (name, type(exc).__name__, exc))
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    print("persona citations d1 tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
