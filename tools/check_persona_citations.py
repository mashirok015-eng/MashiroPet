"""按行回读校验人设引文 sidecar（``persona_citations.json``）。

用途（P1-1，可选守门）
----------------------
人设（``A_*.md`` / ``soul.md``）是既有资产，只能追加、不能重排。为了让「某个关键设定到底
出自哪一行」可追溯，真白目录里放了一份 sidecar：

``resources/characters/仓田真白/persona_citations.json``

每个 unit = ``{id, kind, file, lines: [start, end], quote, sha256}``（1-based 闭区间）。本工具：

1. 按 ``lines`` 从原始 md 回读文本（``splitlines`` 语义，不 strip）；
2. 断言 ``quote`` **逐字**出现在该行区间内；
3. 断言 ``sha256`` = ``quote`` 的 UTF-8 摘要（防止 quote 被悄悄改字）；
4. 断言 ``kind`` 为 ``fact`` / ``tendency`` / ``example`` 之一（D1 1.4 硬事实/倾向/语气例句三类分离）；
5. 额外检查 id 唯一、10–20 个单元、文件只能是该角色目录下的 md。

只读工具，不写文件、不联网。退出码 0 = 全过，1 = 有失败（方便 CI/自证挂）。

用法::

    .venv\\Scripts\\python.exe -X utf8 tools/check_persona_citations.py
    .venv\\Scripts\\python.exe -X utf8 tools/check_persona_citations.py --character 仓田真白
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

DEFAULT_CHARACTER = "仓田真白"
SIDECAR_NAME = "persona_citations.json"
MIN_UNITS = 10
MAX_UNITS = 20
VALID_KINDS = frozenset({"fact", "tendency", "example"})


def _fail(message: str) -> None:
    print("  FAIL  %s" % message)


def _check_unit(directory: Path, unit: Dict[str, Any], seen: set) -> List[str]:
    problems: List[str] = []
    unit_id = str(unit.get("id") or "").strip()
    if not unit_id:
        problems.append("缺少 id")
    elif unit_id in seen:
        problems.append("id 重复: %s" % unit_id)
    else:
        seen.add(unit_id)

    label = unit_id or "?"
    kind = str(unit.get("kind") or "").strip()
    if not kind:
        problems.append("%s: 缺少 kind（必须为 %s）" % (label, "/".join(sorted(VALID_KINDS))))
    elif kind not in VALID_KINDS:
        problems.append("%s: kind 非法 %r（必须为 %s）" % (label, kind, "/".join(sorted(VALID_KINDS))))

    filename = str(unit.get("file") or "").strip()
    path = (directory / filename).resolve()
    if directory.resolve() not in path.parents:
        problems.append("%s: file 越出角色目录: %r" % (unit_id, filename))
        return problems
    if path.suffix.lower() != ".md" or not path.is_file():
        problems.append("%s: 文件不存在或不是 md: %r" % (unit_id, filename))
        return problems

    lines = path.read_text(encoding="utf-8").splitlines()
    span = unit.get("lines") or []
    if not (isinstance(span, (list, tuple)) and len(span) == 2):
        problems.append("%s: lines 必须是 [start, end]" % unit_id)
        return problems
    try:
        start, end = int(span[0]), int(span[1])
    except (TypeError, ValueError):
        problems.append("%s: lines 不是整数: %r" % (unit_id, span))
        return problems
    if not (1 <= start <= end <= len(lines)):
        problems.append("%s: lines 越界 %r（文件 %d 行）" % (unit_id, span, len(lines)))
        return problems

    quote = str(unit.get("quote") or "")
    if not quote.strip():
        problems.append("%s: quote 为空" % unit_id)
        return problems
    digest = str(unit.get("sha256") or "").strip().lower()
    actual = hashlib.sha256(quote.encode("utf-8")).hexdigest()
    if digest != actual:
        problems.append("%s: sha256 不匹配（记录 %s，实算 %s）" % (unit_id, digest[:12], actual[:12]))
    block = "\n".join(lines[start - 1:end])
    if quote not in block:
        problems.append("%s: quote 不在 %s:%d-%d 内（文件被改动？）"
                        % (unit_id, filename, start, end))
    return problems


def check(character: str, sidecar: Path, quiet: bool = False) -> Tuple[bool, str]:
    directory = APP_ROOT / "resources" / "characters" / character
    problems: List[str] = []
    if not directory.is_dir():
        return False, "角色目录不存在：%s" % directory
    if not sidecar.is_file():
        return False, "sidecar 不存在：%s" % sidecar
    try:
        doc = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    except Exception as exc:                              # noqa: BLE001
        return False, "sidecar JSON 读不了：%s: %s" % (type(exc).__name__, exc)
    if not isinstance(doc, dict):
        return False, "sidecar 根必须是对象"
    if str(doc.get("character") or "") != character:
        problems.append("character 字段不是 %r：%r" % (character, doc.get("character")))
    units = doc.get("units")
    if not isinstance(units, list):
        return False, "units 必须是数组"
    if not (MIN_UNITS <= len(units) <= MAX_UNITS):
        problems.append("单元数 %d 不在 %d–%d 之间" % (len(units), MIN_UNITS, MAX_UNITS))

    seen: set = set()
    for unit in units:
        if not isinstance(unit, dict):
            problems.append("unit 不是对象: %r" % (unit,))
            continue
        unit_problems = _check_unit(directory, unit, seen)
        problems.extend(unit_problems)
        if not quiet:
            status = "PASS" if not unit_problems else "FAIL"
            print("  %s  %-4s %-8s %s:%s"
                  % (status, unit.get("id") or "?", unit.get("kind") or "?",
                     unit.get("file") or "?", unit.get("lines") or "?"))

    detail = "; ".join(problems) if problems else (
        "%d 个单元全部按行回读通过（%s）" % (len(units), sidecar.name))
    return (not problems), detail


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验真白 persona_citations.json（按行回读 + sha256）")
    parser.add_argument("--character", default=DEFAULT_CHARACTER, help="中文显示名")
    parser.add_argument("--sidecar", default="", help="sidecar 路径（默认角色目录下 persona_citations.json）")
    parser.add_argument("--quiet", action="store_true", help="只打印汇总")
    args = parser.parse_args(list(argv) if argv is not None else None)

    sidecar = (Path(args.sidecar) if args.sidecar
               else APP_ROOT / "resources" / "characters" / args.character / SIDECAR_NAME)
    ok, detail = check(args.character, sidecar, quiet=args.quiet)
    print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
