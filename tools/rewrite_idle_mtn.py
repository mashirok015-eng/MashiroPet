# -*- coding: utf-8 -*-
"""把 idle 动作 ``.mtn`` 的 5 条姿态参数曲线改写成「以 0 为中心的小幅正弦」。

背景
----
下载包里的 ``idle01.mtn`` 带大幅度的初始姿态（例如 ``PARAM_ANGLE_X`` 从 -8 起、
``PARAM_ANGLE_Y`` 从 -25 起），叠加到模型上会让人物歪头/低头。本工具只动 **5 条
参数曲线**，把它们改成围绕 0 的小幅正弦，帧数（值个数）与关键帧数量保持不变：

===============  ======
参数              振幅
===============  ======
PARAM_ANGLE_X     2.2
PARAM_ANGLE_Y     1.6
PARAM_ANGLE_Z     1.0
PARAM_EYE_BALL_X  0.16
PARAM_EYE_BALL_Y  0.1
===============  ======

第 i 个值（i 从 0 起，N=原值个数）::

    value_i = amp * sin(2*pi * i / N)

首值为 0；末值 = ``-amp*sin(2*pi/N)``，是离散采样下离 0 只有一个步长的点
（N=210 时 ANGLE_X 末值约 -0.066，眼睛参数约 -0.003）。格式化固定 3 位小数。

只处理文件名含 ``idle``（大小写不敏感）的 ``.mtn``。其他动作文件、
``$fadein:`` / ``$fadeout:`` 段、其他参数、行序、编码、换行风格都原样保留：
本工具按行只替换 ``PARAM=`` 后面的值串，其余字节不动。

安全边界
--------
* 没有这 5 个参数的文件 → 记为 skipped，不写；
* 内容其实是 HTML（下载失败/反爬页面）→ 记为 failed，避免“假装成功”；
* 参数值不是逗号分隔数字、或 N<2 → 整个文件记为 failed，**一个字都不写**
  （避免只改一半造成曲线混搭）；
* 写失败/备份失败 → 记为 failed，继续处理下一个文件；
* dry-run 完全不落盘（不写文件、不建 ``.bak``）；备份默认开，``.bak`` 已存在不覆盖；
* 退出码：0 = 没有 failed（skipped/unchanged 都算正常）；1 = 至少一个 failed；2 = 参数错误。

用法（仓库根目录）::

    .venv\\Scripts\\python.exe -X utf8 tools\\rewrite_idle_mtn.py ^
        --root "D:\\MashiroPet\\_data\\bestdori_download" --dry-run
    .venv\\Scripts\\python.exe -X utf8 tools\\rewrite_idle_mtn.py --root <目录> --no-backup
    .venv\\Scripts\\python.exe -X utf8 tools\\rewrite_idle_mtn.py --help

测试::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_rewrite_idle_mtn.py
"""

from __future__ import annotations

import argparse
import codecs
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:  # 允许 `python tools/rewrite_idle_mtn.py`
    sys.path.insert(0, str(APP_ROOT))

#: 参数名 → 振幅（精确匹配；顺序即报告顺序）
TARGET_AMPS: dict[str, float] = {
    "PARAM_ANGLE_X": 2.2,
    "PARAM_ANGLE_Y": 1.6,
    "PARAM_ANGLE_Z": 1.0,
    "PARAM_EYE_BALL_X": 0.16,
    "PARAM_EYE_BALL_Y": 0.1,
}

IDLE_TOKEN = "idle"

_TARGET_RE = re.compile(
    r"^(" + "|".join(re.escape(name) for name in TARGET_AMPS) + r")=(.*)$"
)
_EOL_RE = re.compile(r"[\r\n]+\Z")
_NUM_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")

#: 小于该数的绝对值格式化成 0.000（避免出现 "-0.000"）
_ZERO_EPS = 0.0005

#: 下载失败/反爬时 Bestdori 会返回 SPA HTML，别把 HTML 当 .mtn 静默跳过
_HTML_PREFIXES = ("<!doctype html", "<html")


class MtnRewriteError(ValueError):
    """单个文件不能安全重写（编码错误/参数值非法/N<2/写失败）。"""


@dataclass
class ParamRewrite:
    """一条被改写的参数曲线摘要（用于逐文件报告）。"""

    name: str
    count: int
    first: tuple[str, str, str]
    last: tuple[str, str, str]


@dataclass
class FileResult:
    """单个文件的处理结果。"""

    path: Path
    status: str  # written | would-write | unchanged | skipped | failed
    params: list[ParamRewrite] = field(default_factory=list)
    backup: Path | None = None
    backup_created: bool = False
    error: str = ""


def _fmt(value: float) -> str:
    """按需求固定 3 位小数；极小值归零，避免 "-0.000"。"""
    if abs(value) < _ZERO_EPS:
        value = 0.0
    text = f"{value:.3f}"
    return "0.000" if text == "-0.000" else text


def _parse_value_list(raw: str, param: str) -> list[float]:
    """解析 ``0.000,0.083,...``；允许空格/负号/科学计数，拒绝空项/NaN/Inf。"""
    parts = raw.split(",")
    if not parts:
        raise MtnRewriteError(f"{param}: empty value list")
    values: list[float] = []
    for index, part in enumerate(parts):
        token = part.strip()
        if not token:
            raise MtnRewriteError(f"{param}: empty value at index {index}")
        if not _NUM_RE.match(token):
            raise MtnRewriteError(
                f"{param}: value[{index}]={token!r} is not a decimal number"
            )
        value = float(token)
        if not math.isfinite(value):
            raise MtnRewriteError(f"{param}: value[{index}]={token!r} is not finite")
        values.append(value)
    return values


def rewrite_mtn_text(
    text: str, amps: dict[str, float] | None = None
) -> tuple[str, list[ParamRewrite], bool]:
    """改写文本里的 5 条目标曲线。

    返回 ``(新文本, 参数摘要, 是否有变化)``；遇到非法目标行抛
    :class:`MtnRewriteError`（调用方据此整文件放弃，不写盘）。

    只按 ``\\r\\n`` / ``\\r`` / ``\\n`` 切行并原样带回行尾，因此 CRLF、LF、混合
    换行都不会被归一化。目标行必须是行首的精确参数名 + ``=``，所以
    ``$fadein:PARAM_ANGLE_X=0``、``PARAM_ANGLE_X_EXTRA=...`` 不会被误改。
    """
    table = dict(TARGET_AMPS if amps is None else amps)
    out_lines: list[str] = []
    params: list[ParamRewrite] = []
    changed = False

    for line in text.splitlines(keepends=True):
        eol_match = _EOL_RE.search(line)
        if eol_match:
            content = line[: eol_match.start()]
            eol = line[eol_match.start() :]
        else:
            content, eol = line, ""

        match = _TARGET_RE.match(content)
        if not match:
            out_lines.append(line)
            continue

        name = match.group(1)
        old_values = _parse_value_list(match.group(2), name)
        count = len(old_values)
        if count < 2:
            raise MtnRewriteError(f"{name}: N={count} < 2, cannot build a sine period")

        amp = table[name]
        new_values = [
            _fmt(amp * math.sin(2.0 * math.pi * index / count))
            for index in range(count)
        ]
        new_content = f"{name}={','.join(new_values)}"
        if new_content != content:
            changed = True
        out_lines.append(new_content + eol)
        params.append(
            ParamRewrite(
                name=name,
                count=count,
                first=tuple(new_values[:3]),  # type: ignore[arg-type]
                last=tuple(new_values[-3:]),  # type: ignore[arg-type]
            )
        )

    return "".join(out_lines), params, changed


def iter_idle_mtn(root: Path) -> list[Path]:
    """递归找文件名含 ``idle``（大小写不敏感）的 ``.mtn``，按路径排序。"""
    found = [
        path
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix.lower() == ".mtn"
        and IDLE_TOKEN in path.name.lower()
    ]
    return sorted(found)


def _looks_like_html(text: str) -> bool:
    head = text.lstrip("\ufeff \t\r\n")[:64].lower()
    return head.startswith(_HTML_PREFIXES)


def process_file(
    path: Path, *, dry_run: bool = False, backup: bool = True
) -> FileResult:
    """处理单个文件；失败抛 :class:`MtnRewriteError`，由调用方记录并继续。"""
    raw = path.read_bytes()
    had_bom = raw.startswith(codecs.BOM_UTF8)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MtnRewriteError(f"not valid UTF-8: {exc}") from exc
    if _looks_like_html(text):
        raise MtnRewriteError(
            "content looks like an HTML page, not a .mtn "
            "(download/anti-bot error? file left untouched)"
        )

    new_text, params, changed = rewrite_mtn_text(text)
    if not params:
        return FileResult(path=path, status="skipped")
    if not changed:
        return FileResult(path=path, status="unchanged", params=params)

    if dry_run:
        return FileResult(path=path, status="would-write", params=params)

    backup_path: Path | None = None
    backup_created = False
    if backup:
        candidate = path.with_name(path.name + ".bak")
        if not candidate.exists():
            try:
                shutil.copy2(path, candidate)
            except OSError as exc:
                raise MtnRewriteError(f"backup failed ({candidate}): {exc}") from exc
            backup_created = True
        backup_path = candidate

    data = new_text.encode("utf-8")
    if had_bom:
        data = codecs.BOM_UTF8 + data

    tmp_path = path.with_name(path.name + ".rewrite-tmp")
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, path)
    except OSError as exc:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise MtnRewriteError(f"write failed ({path}): {exc}") from exc

    return FileResult(
        path=path,
        status="written",
        params=params,
        backup=backup_path,
        backup_created=backup_created,
    )


def _describe(result: FileResult) -> list[str]:
    """逐文件明细（路径由调用方先打印）。"""
    if result.status == "skipped":
        return ["    status=skipped (no target params)"]
    if result.status == "failed":
        return [f"    status=failed ({result.error})"]

    missing = [name for name in TARGET_AMPS if name not in {p.name for p in result.params}]
    counts = ",".join(str(p.count) for p in result.params)
    head = (
        f"    status={result.status} hits={len(result.params)}/{len(TARGET_AMPS)} "
        f"N=[{counts}]"
    )
    if missing:
        head += f" missing={','.join(missing)}"
    if result.backup is not None:
        note = "created" if result.backup_created else "exists(not overwritten)"
        head += f" backup={result.backup.name}({note})"
    lines = [head]
    for param in result.params:
        lines.append(
            f"      {param.name:<17} N={param.count:<4} "
            f"first={','.join(param.first)}  last={','.join(param.last)}"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把 idle *.mtn 的 5 条姿态参数曲线改写成以 0 为中心的小幅正弦",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "只处理文件名含 idle 的 .mtn；不改其他动作/参数/fade 段/换行风格。\n"
            "没有目标参数的文件记为 skipped；参数非法/N<2 的文件整文件跳过并记 failed。"
        ),
    )
    parser.add_argument("--root", required=True, help="递归扫描根目录（必填）")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不写文件、不建备份")
    parser.add_argument(
        "--backup",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="首次写前在同目录生成 <文件名>.bak（默认开；已存在不覆盖）",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser()
    if not root.is_dir():
        print(f"ERROR: --root is not a directory: {root}", file=sys.stderr)
        return 2

    files = iter_idle_mtn(root)
    mode = "DRY-RUN" if args.dry_run else "WRITE"
    backup_mode = "off" if not args.backup else ("off (dry-run)" if args.dry_run else "on")
    print(f"== rewrite_idle_mtn: root={root}")
    print(f"== mode={mode} backup={backup_mode} idle_files={len(files)} ==")

    changed_files = 0
    written_files = 0
    unchanged_files = 0
    skipped_files = 0
    failed_files = 0
    with_target_files = 0
    total_params = 0

    for index, path in enumerate(files, 1):
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        print(f"[{index:>2}/{len(files)}] {rel}")
        try:
            result = process_file(path, dry_run=args.dry_run, backup=args.backup)
        except MtnRewriteError as exc:
            failed_files += 1
            print(f"    status=failed ({exc})")
            continue
        except OSError as exc:  # 读文件失败也不崩
            failed_files += 1
            print(f"    status=failed (read error: {exc})")
            continue

        total_params += len(result.params)
        if result.params:
            with_target_files += 1
        if result.status == "skipped":
            skipped_files += 1
        elif result.status == "unchanged":
            unchanged_files += 1
        elif result.status == "written" or result.status == "would-write":
            changed_files += 1
            if result.status == "written":
                written_files += 1
        else:
            failed_files += 1
        for line in _describe(result):
            print(line)

    print(
        "summary: "
        f"idle_files={len(files)} with_target={with_target_files} "
        f"changed={changed_files} written={written_files} "
        f"unchanged={unchanged_files} skipped={skipped_files} failed={failed_files} "
        f"param_lines={total_params}"
    )
    if failed_files:
        print(
            f"NOTE: {failed_files} file(s) failed and were left untouched; "
            "see status=failed lines above"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
