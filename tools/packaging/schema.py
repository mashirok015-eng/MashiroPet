# -*- coding: utf-8 -*-
"""极简 JSON Schema（draft 2020-12 子集）校验器 —— 零第三方依赖。

支持的关键字（manifest schema 只用到这些）::

    $ref（仅本地 #/$defs/... 或 #/definitions/... 指针）
    type（可为类型数组）、const、enum
    required、properties、additionalProperties（bool 或子 schema）
    minProperties / maxProperties
    items、minItems、maxItems、uniqueItems
    pattern、minLength、maxLength
    minimum、maximum、exclusiveMinimum、exclusiveMaximum
    allOf、anyOf、oneOf、not
    title / description / $schema / $id / $defs 忽略（非校验关键字）

**没实现**（manifest 不用）：if/then/else、patternProperties、propertyNames、format 断言、
dependentRequired、unevaluated*、contains、prefixItems。遇到这些关键字的 schema 会**忽略**
而不是假装通过 —— 需要时再加（设计文档 §4.2 有清单）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from .jsonio import SCHEMAS_DIR, PackageError, read_json

__all__ = [
    "SchemaValidationError",
    "load_schema",
    "validate",
    "assert_valid",
    "validate_file",
]

#: 各包类型 → schema 文件名
SCHEMA_FILES = {
    "model-package": "model-package.schema.json",
    "voice-package": "voice-package.schema.json",
}


class SchemaValidationError(PackageError):
    """清单不符合 schema（``errors`` 保留逐条原因）。"""

    def __init__(self, what: str, errors: Iterable[str]):
        self.errors = list(errors)
        joined = "；".join(self.errors[:8])
        more = "" if len(self.errors) <= 8 else f"（另有 {len(self.errors) - 8} 条）"
        super().__init__(f"{what} 不符合 schema：{joined}{more}")


def load_schema(kind_or_path: str | Path, *, schemas_dir: Path = SCHEMAS_DIR) -> dict[str, Any]:
    """``kind``（model-package / voice-package）或 schema 文件路径 → schema dict。"""
    name = str(kind_or_path)
    path = Path(name) if name.endswith(".json") else Path(schemas_dir) / SCHEMA_FILES.get(name, name)
    data = read_json(path, what=f"schema {path.name}")
    if not isinstance(data, dict):
        raise PackageError(f"schema 不是 JSON 对象：{path}")
    return data


def validate(instance: Any, schema: Any, *, path: str = "$") -> list[str]:
    """返回错误列表；空列表 = 通过。*不* 抛异常（便于聚合全部问题）。"""
    errors: list[str] = []
    _validate(instance, schema, schema, path, errors)
    return errors


def assert_valid(instance: Any, schema: Any, *, what: str = "清单", path: str = "$") -> None:
    errors = validate(instance, schema, path=path)
    if errors:
        raise SchemaValidationError(what, errors)


def validate_file(data_path: str | Path, kind: str, *, what: str | None = None) -> None:
    schema = load_schema(kind)
    assert_valid(read_json(data_path, what=str(data_path)), schema, what=what or str(data_path))


# --------------------------------------------------------------------------- #
# 实现
# --------------------------------------------------------------------------- #
def _validate(instance: Any, schema: Any, root: Any, path: str, errors: list[str]) -> None:
    if schema is True:
        return
    if schema is False:
        errors.append(f"{path}: 不允许任何值（schema=false）")
        return
    if not isinstance(schema, dict):
        errors.append(f"{path}: schema 节点不是对象/布尔（{type(schema).__name__}）")
        return

    if "$ref" in schema:
        target = _resolve_ref(root, str(schema["$ref"]))
        if target is None:
            errors.append(f"{path}: 无法解析 $ref {schema['$ref']!r}")
            return
        _validate(instance, target, root, path, errors)

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_matches_type(instance, name) for name in types):
            errors.append(f"{path}: 期望类型 {expected}，实际 {_type_name(instance)}")
            return

    if "const" in schema and not _json_equal(instance, schema["const"]):
        errors.append(f"{path}: 必须是 {schema['const']!r}，实际 {_short(instance)}")
    if "enum" in schema and not any(_json_equal(instance, item) for item in schema["enum"]):
        errors.append(f"{path}: 必须是 {schema['enum']} 之一，实际 {_short(instance)}")

    if isinstance(instance, dict):
        _validate_object(instance, schema, root, path, errors)
    elif isinstance(instance, str):
        _validate_string(instance, schema, path, errors)
    elif isinstance(instance, list):
        _validate_array(instance, schema, root, path, errors)
    elif _is_number(instance):
        _validate_number(instance, schema, path, errors)

    for sub in schema.get("allOf") or []:
        _validate(instance, sub, root, path, errors)

    any_of = schema.get("anyOf")
    if isinstance(any_of, list) and any_of:
        results = [validate(instance, sub, path=path) for sub in any_of]
        if all(results):
            errors.append(f"{path}: 不满足 anyOf 中任何一项")

    one_of = schema.get("oneOf")
    if isinstance(one_of, list) and one_of:
        passed = sum(1 for sub in one_of if not validate(instance, sub, path=path))
        if passed != 1:
            errors.append(f"{path}: 必须恰好满足 oneOf 一项（实际命中 {passed} 项）")

    if "not" in schema and not validate(instance, schema["not"], path=path):
        errors.append(f"{path}: 命中了 not 禁止的 schema")


def _validate_object(
    instance: dict, schema: dict, root: Any, path: str, errors: list[str]
) -> None:
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    for key in required:
        if key not in instance:
            errors.append(f"{path}: 缺少必填字段 {key!r}")
    min_props = schema.get("minProperties")
    if isinstance(min_props, int) and not isinstance(min_props, bool) and len(instance) < min_props:
        errors.append(f"{path}: 字段数 {len(instance)} 少于 {min_props}")
    max_props = schema.get("maxProperties")
    if isinstance(max_props, int) and not isinstance(max_props, bool) and len(instance) > max_props:
        errors.append(f"{path}: 字段数 {len(instance)} 多于 {max_props}")

    additional = schema.get("additionalProperties", True)
    for key, value in instance.items():
        child_path = _join_path(path, str(key))
        if key in properties:
            _validate(value, properties[key], root, child_path, errors)
        elif additional is False:
            errors.append(f"{path}: 出现未声明字段 {key!r}")
        elif isinstance(additional, dict):
            _validate(value, additional, root, child_path, errors)


def _validate_string(instance: str, schema: dict, path: str, errors: list[str]) -> None:
    min_len = schema.get("minLength")
    if isinstance(min_len, int) and len(instance) < min_len:
        errors.append(f"{path}: 长度 {len(instance)} 少于 {min_len}")
    max_len = schema.get("maxLength")
    if isinstance(max_len, int) and len(instance) > max_len:
        errors.append(f"{path}: 长度 {len(instance)} 多于 {max_len}")
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        try:
            matched = re.search(pattern, instance) is not None
        except re.error as exc:                        # pragma: no cover - schema bug
            errors.append(f"{path}: schema pattern 非法（{exc}）")
            return
        if not matched:
            errors.append(f"{path}: 不匹配 pattern {pattern!r}（实际 {_short(instance)}）")


def _validate_array(
    instance: list, schema: dict, root: Any, path: str, errors: list[str]
) -> None:
    min_items = schema.get("minItems")
    if isinstance(min_items, int) and len(instance) < min_items:
        errors.append(f"{path}: 元素数 {len(instance)} 少于 {min_items}")
    max_items = schema.get("maxItems")
    if isinstance(max_items, int) and len(instance) > max_items:
        errors.append(f"{path}: 元素数 {len(instance)} 多于 {max_items}")
    items = schema.get("items")
    if isinstance(items, dict) or isinstance(items, bool):
        for index, value in enumerate(instance):
            _validate(value, items, root, f"{path}[{index}]", errors)
    if schema.get("uniqueItems") is True:
        seen: list[Any] = []
        for index, value in enumerate(instance):
            if any(_json_equal(value, old) for old in seen):
                errors.append(f"{path}[{index}]: 与前面元素重复（uniqueItems）")
            seen.append(value)


def _validate_number(instance: int | float, schema: dict, path: str, errors: list[str]) -> None:
    minimum = schema.get("minimum")
    if _is_number(minimum) and instance < minimum:
        errors.append(f"{path}: {instance} 小于最小值 {minimum}")
    maximum = schema.get("maximum")
    if _is_number(maximum) and instance > maximum:
        errors.append(f"{path}: {instance} 大于最大值 {maximum}")
    exclusive_min = schema.get("exclusiveMinimum")
    if _is_number(exclusive_min) and instance <= exclusive_min:
        errors.append(f"{path}: {instance} 必须大于 {exclusive_min}")
    exclusive_max = schema.get("exclusiveMaximum")
    if _is_number(exclusive_max) and instance >= exclusive_max:
        errors.append(f"{path}: {instance} 必须小于 {exclusive_max}")


# --------------------------------------------------------------------------- #
# 基础判定
# --------------------------------------------------------------------------- #
def _resolve_ref(root: Any, ref: str) -> Any:
    if not ref.startswith("#/"):
        return None
    node = root
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return node


def _matches_type(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return _is_number(value)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    return False


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return type(value).__name__


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) or _is_number(right):
        return _is_number(left) and _is_number(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(_json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return False
        return all(_json_equal(a, b) for a, b in zip(left, right))
    if left is None or right is None:
        return left is None and right is None
    return left == right


def _join_path(path: str, key: str) -> str:
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
        return f"{path}.{key}"
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _short(value: Any, limit: int = 80) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):                    # pragma: no cover
        text = repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"
