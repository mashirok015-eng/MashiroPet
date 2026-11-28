# -*- coding: utf-8 -*-
"""打包工具：manifest schema 与零依赖 JSON Schema 子集校验器测试。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_pack_schema.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from tools.packaging.schema import (  # noqa: E402
    SchemaValidationError,
    assert_valid,
    load_schema,
    validate,
)

FAILS = 0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _model_manifest() -> dict:
    return {
        "schema": "mashiropet.model-package/v1",
        "id": "mashiro-models",
        "version": "1.0.0",
        "character": "mashiro",
        "format": "cubism2",
        "created_at": "2026-11-28T00:00:00Z",
        "generator": "test",
        "costumes": [
            {
                "name": "casual",
                "entry": "model.json",
                "files": 1,
                "bytes": 4,
                "sha256": "0" * 64,
            }
        ],
        "files": [{"path": "casual/model.json", "size": 4, "sha256": "a" * 64}],
        "total_files": 1,
        "total_bytes": 4,
    }


def _voice_manifest() -> dict:
    return {
        "schema": "mashiropet.voice-package/v1",
        "id": "mashiro-voice",
        "version": "1.0.0",
        "created_at": "2026-11-28T00:00:00Z",
        "generator": "test",
        "voice": {
            "id": "mashiro",
            "label": "仓田真白",
            "character": "mashiro",
            "api_base": "http://127.0.0.1:9880",
            "ref_audio": "audio/mashiro/ref.mp3",
            "prompt_text": "テスト",
            "prompt_lang": "ja",
            "text_lang": "ja",
            "params": {"temperature": 1.0},
        },
        "files": [{"path": "audio/mashiro/ref.mp3", "size": 4, "sha256": "b" * 64}],
    }


# --------------------------------------------------------------------------- #
# schema 文件本身
# --------------------------------------------------------------------------- #
def test_schema_files_load_with_ids() -> None:
    model = load_schema("model-package")
    voice = load_schema("voice-package")
    check(model["$id"].endswith("model-package.schema.json"), "model schema $id")
    check(voice["$id"].endswith("voice-package.schema.json"), "voice schema $id")
    check("$defs" in model and "costume" in model["$defs"], "model schema $defs")
    check("$defs" in voice and "voice" in voice["$defs"], "voice schema $defs")


def test_valid_manifests_pass() -> None:
    check(validate(_model_manifest(), load_schema("model-package")) == [], "model manifest 应通过")
    check(validate(_voice_manifest(), load_schema("voice-package")) == [], "voice manifest 应通过")


def test_license_ref_resolves() -> None:
    manifest = _model_manifest()
    manifest["license"] = {"name": "personal-fan-use-only", "note": "版权自备"}
    check(validate(manifest, load_schema("model-package")) == [], "license $ref 应通过")
    manifest["license"] = {"name": "x", "unexpected": 1}
    errors = validate(manifest, load_schema("model-package"))
    check(any("unexpected" in item for item in errors), f"license 额外字段应报错：{errors}")


def test_missing_required_fields_reported() -> None:
    manifest = _model_manifest()
    del manifest["character"]
    del manifest["files"]
    errors = validate(manifest, load_schema("model-package"))
    check(any("character" in item for item in errors), f"缺 character：{errors}")
    check(any("files" in item for item in errors), f"缺 files：{errors}")


def test_extra_property_rejected() -> None:
    manifest = _voice_manifest()
    manifest["unknown_field"] = True
    errors = validate(manifest, load_schema("voice-package"))
    check(any("unknown_field" in item for item in errors), f"额外字段应报错：{errors}")


def test_bad_values_rejected() -> None:
    manifest = _model_manifest()
    manifest["version"] = "1.0"
    manifest["format"] = "cubism9"
    manifest["files"][0]["sha256"] = "abc"
    manifest["files"][0]["path"] = "casual\\model.json"
    errors = validate(manifest, load_schema("model-package"))
    check(any("version" in item for item in errors), f"版本：{errors}")
    check(any("format" in item for item in errors), f"format 枚举：{errors}")
    check(any("sha256" in item for item in errors), f"sha256：{errors}")
    check(any("path" in item for item in errors), f"反斜杠路径：{errors}")


def test_voice_nullable_weights() -> None:
    manifest = _voice_manifest()
    manifest["voice"]["gpt_weights"] = None
    manifest["voice"]["sovits_weights"] = None
    check(validate(manifest, load_schema("voice-package")) == [], "null 权重应通过")
    manifest["voice"]["gpt_weights"] = 123
    check(validate(manifest, load_schema("voice-package")) != [], "数字权重应报错")


def test_assert_valid_raises() -> None:
    manifest = _voice_manifest()
    del manifest["voice"]
    try:
        assert_valid(manifest, load_schema("voice-package"), what="测试清单")
    except SchemaValidationError as exc:
        check("测试清单" in str(exc), "异常消息应带 what")
        check(bool(exc.errors), "异常应保留逐条错误")
        return
    raise AssertionError("assert_valid 应抛 SchemaValidationError")


# --------------------------------------------------------------------------- #
# 校验器能力
# --------------------------------------------------------------------------- #
def test_validator_type_array_and_one_of() -> None:
    schema = {
        "type": "object",
        "properties": {
            "value": {"oneOf": [{"type": "string"}, {"type": "integer", "minimum": 3}]},
            "maybe": {"type": ["string", "null"]},
        },
        "required": ["value"],
    }
    check(validate({"value": "x", "maybe": None}, schema) == [], "合法 oneOf/type 数组")
    check(validate({"value": 1}, schema) != [], "oneOf 不满足")
    check(validate({"value": "a", "maybe": 3}, schema) != [], "type 数组不满足")


def test_validator_additional_properties_schema() -> None:
    schema = {
        "type": "object",
        "additionalProperties": {"type": "number"},
    }
    check(validate({"a": 1, "b": 2.5}, schema) == [], "数字额外字段通过")
    errors = validate({"a": "x"}, schema)
    check(any("期望类型 number" in item for item in errors), f"字符串应报错：{errors}")


def test_validator_detects_duplicate_enum_and_bool_int() -> None:
    schema = {"enum": [1, 2]}
    check(validate(1, schema) == [], "1 命中")
    check(validate(True, schema) != [], "True 不应等于 1")
    unique = {"type": "array", "uniqueItems": True}
    check(validate([1, 2], unique) == [], "数组去重通过")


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
    print("pack schema tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
