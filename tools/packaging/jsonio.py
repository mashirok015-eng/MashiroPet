# -*- coding: utf-8 -*-
"""打包工具公共件：异常、哈希、JSON 原子写、路径安全、文件扫描。

设计约束（详见 ``docs/design-packaging.md``）
--------------------------------------------
* **只用标准库**（``.zst`` 另需 ``zstandard``，运行时 requirements 已含）；
* 所有成员路径统一 **posix 斜杠**、禁止 ``..``/绝对路径/盘符/Windows 设备名；
* 拒绝 symlink / junction 进入包内（README 里说的 `resources/models/mashiro` junction 债
  必须在这里被挡掉，而不是被打进包）；
* 写入一律 tmp + ``os.replace``，失败不留半成品。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "PackageError",
    "REPO_ROOT",
    "SCHEMAS_DIR",
    "FILE_CHUNK",
    "MAX_MEMBER_BYTES",
    "MAX_TOTAL_BYTES",
    "sha256_file",
    "sha256_bytes",
    "utc_now_iso",
    "utc_iso_from_epoch",
    "read_json",
    "read_json_bytes",
    "write_json_atomic",
    "write_bytes_atomic",
    "human_bytes",
    "is_link_like",
    "iter_source_files",
    "relative_posix",
    "safe_member_name",
    "safe_join",
    "check_name_collisions",
    "looks_like_version",
    "version_key",
    "normalize_slashes",
]


class PackageError(Exception):
    """打包 / 校验 / 安装失败（消息直接面向用户）。"""


#: 打包资源的根：源码=仓库根；PyInstaller=``_MEIPASS``（随 exe 一起打进去的
#: ``schemas/`` 等只读资源）。冻结时必须用 _MEIPASS，否则去找 ``_internal`` 下的上一级。
def _bundle_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


REPO_ROOT = _bundle_root()
SCHEMAS_DIR = REPO_ROOT / "schemas"

FILE_CHUNK = 1 << 20                       # 1 MiB
MAX_MEMBER_BYTES = 2 * 1024 ** 3           # 单成员 2 GiB（ZIP64 之上的自设上限）
MAX_TOTAL_BYTES = 16 * 1024 ** 3           # 单包 16 GiB
MAX_MANIFEST_BYTES = 8 * 1024 ** 2         # 清单 8 MiB

#: Windows 保留设备名（任一路径段命中都拒绝，含带扩展名形式）
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

#: 禁止出现在成员路径里的字符（Windows 文件系统 + ZIP 语义）
_FORBIDDEN_CHARS = set('<>:"|?*')

_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")


# --------------------------------------------------------------------------- #
# 哈希 / 时间
# --------------------------------------------------------------------------- #
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str], *, chunk: int = FILE_CHUNK) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_iso_from_epoch(epoch: int | float) -> str:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# JSON 读写
# --------------------------------------------------------------------------- #
def read_json_bytes(data: bytes, *, what: str = "JSON") -> Any:
    try:
        return json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise PackageError(f"{what} 不是 UTF-8 文本：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise PackageError(f"{what} 不是合法 JSON：{exc}") from exc


def read_json(path: str | os.PathLike[str], *, what: str | None = None) -> Any:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except FileNotFoundError as exc:
        raise PackageError(f"文件不存在：{p}") from exc
    except OSError as exc:
        raise PackageError(f"读文件失败：{p}（{exc}）") from exc
    return read_json_bytes(raw, what=what or f"{p.name}")


def write_bytes_atomic(path: str | os.PathLike[str], data: bytes) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except OSError as exc:
        _silent_unlink(tmp)
        raise PackageError(f"写入失败：{p}（{exc}）") from exc
    return p


def write_json_atomic(path: str | os.PathLike[str], data: Any) -> Path:
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    return write_bytes_atomic(path, text.encode("utf-8"))


def _silent_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 显示
# --------------------------------------------------------------------------- #
def human_bytes(num: int) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{num} B"                                   # pragma: no cover


# --------------------------------------------------------------------------- #
# 路径安全
# --------------------------------------------------------------------------- #
def is_link_like(path: Path) -> bool:
    """symlink 或 Windows junction（``Path.is_junction`` 需要 Python 3.12+）。"""
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    predicate = getattr(path, "is_junction", None)
    if predicate is None:                                # pragma: no cover - Python < 3.12
        return False
    try:
        return bool(predicate())
    except OSError:
        return True


def normalize_slashes(rel: str) -> str:
    return str(rel).replace("\\", "/")


def safe_member_name(name: str, *, what: str = "包内路径") -> str:
    """校验并返回 posix 相对成员名；不合法抛 :class:`PackageError`。"""
    raw = str(name)
    if raw != raw.strip():
        raise PackageError(f"{what}含首尾空白：{raw!r}")
    if raw.startswith(("/", "\\")):
        raise PackageError(f"{what}是绝对路径：{raw!r}")
    if "\x00" in raw:
        raise PackageError(f"{what}含 NUL：{raw!r}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise PackageError(f"{what}含控制字符：{raw!r}")
    if "\\" in raw:
        raise PackageError(f"{what}必须用 posix 斜杠：{raw!r}")
    if ":" in raw:
        raise PackageError(f"{what}含冒号（盘符 / NTFS 数据流）：{raw!r}")
    normalized = normalize_slashes(raw)
    if normalized.endswith("/"):
        raise PackageError(f"{what}是目录而不是文件：{raw!r}")
    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PackageError(f"{what}含空段/. /..：{raw!r}")
    if len(normalized) > 240:
        raise PackageError(f"{what}过长（>240）：{raw!r}")
    for part in parts:
        if any(ch in _FORBIDDEN_CHARS for ch in part):
            raise PackageError(f"{what}含 Windows 非法字符：{raw!r}")
        if part.endswith((".", " ")):
            raise PackageError(f"{what}的段以点/空格结尾：{raw!r}")
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED:
            raise PackageError(f"{what}命中 Windows 设备名 {stem}：{raw!r}")
        if not unicodedata.normalize("NFC", part):
            raise PackageError(f"{what}含空段：{raw!r}")
    return normalized


def safe_join(root: str | os.PathLike[str], rel: str) -> Path:
    """把已校验的 posix 相对路径拼到 root 下（不做 resolve，避免大小写/短名歧义）。"""
    normalized = safe_member_name(rel)
    return Path(root).joinpath(*normalized.split("/"))


def check_name_collisions(names: Iterable[str], *, what: str = "包内路径") -> None:
    """大小写不敏感重名检测（Windows 上 ``A.png`` / ``a.png`` 会互相覆盖）。"""
    seen: dict[str, str] = {}
    for raw in names:
        name = str(raw)
        key = name.casefold()
        old = seen.get(key)
        if old is not None:
            if old == name:
                raise PackageError(f"{what}有重复项：{name!r}")
            raise PackageError(f"{what}大小写冲突：{old!r} vs {name!r}")
        seen[key] = name


# --------------------------------------------------------------------------- #
# 版本
# --------------------------------------------------------------------------- #
def looks_like_version(text: str) -> bool:
    return bool(_VERSION_RE.match(str(text)))


def version_key(version: str) -> tuple[int, int, int, str]:
    match = _VERSION_RE.match(str(version))
    if not match:
        raise PackageError(f"版本号不合法（需 semver）：{version!r}")
    core, _, suffix = str(version).partition("-")
    major, minor, patch = (int(x) for x in core.split(".")[:3])
    return (major, minor, patch, suffix)


# --------------------------------------------------------------------------- #
# 源目录扫描
# --------------------------------------------------------------------------- #
def iter_source_files(
    root: str | os.PathLike[str],
    *,
    skip_names: Iterable[str] = (),
    what: str = "源目录",
) -> list[tuple[str, Path]]:
    """递归列出 ``root`` 下的普通文件，返回 ``[(posix 相对路径, 绝对 Path)]``（按名字排序）。

    * 拒绝 symlink / junction（README 的 junction 债不能进包）；
    * 跳过 ``skip_names`` 命中的文件/目录名（默认无；打包工具会传 ``__pycache__`` 等）；
    * 空目录不产生条目；
    * 失败直接抛 :class:`PackageError`（不静默跳过，否则会打出缺文件的包）。
    """
    base = Path(root)
    if not base.is_dir():
        raise PackageError(f"{what}不是目录：{base}")
    if is_link_like(base):
        raise PackageError(f"{what}本身是链接/junction：{base}（请换成真实目录）")
    skip = {str(item) for item in skip_names}
    out: list[tuple[str, Path]] = []

    def _walk(path: Path) -> None:
        try:
            entries = sorted(path.iterdir(), key=lambda p: p.name.casefold())
        except OSError as exc:
            raise PackageError(f"读目录失败：{path}（{exc}）") from exc
        for entry in entries:
            if entry.name in skip:
                continue
            if is_link_like(entry):
                raise PackageError(
                    f"{what}里有链接/junction：{entry}（README 的 junction 债不能进包；请换真实目录）"
                )
            try:
                if entry.is_dir():
                    _walk(entry)
                    continue
                if not entry.is_file():
                    continue
                rel = relative_posix(entry, base)
                safe_member_name(rel, what=f"{what}内路径")
                out.append((rel, entry))
            except OSError as exc:
                raise PackageError(f"访问失败：{entry}（{exc}）") from exc

    _walk(base)
    out.sort(key=lambda item: item[0])
    return out


def relative_posix(path: Path, root: Path) -> str:
    try:
        rel = path.relative_to(root)
    except ValueError as exc:
        raise PackageError(f"{path} 不在 {root} 之下") from exc
    return normalize_slashes(rel.as_posix())


def copy_file_verified(
    src: Path,
    dst: Path,
    *,
    expected_sha256: str | None = None,
    expected_size: int | None = None,
) -> dict[str, Any]:
    """流式复制并顺带校验（包 → 安装目录用）。返回 ``{path,size,sha256}``。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp-{os.getpid()}")
    digest = hashlib.sha256()
    size = 0
    try:
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            while True:
                block = fin.read(FILE_CHUNK)
                if not block:
                    break
                digest.update(block)
                size += len(block)
                fout.write(block)
            fout.flush()
            os.fsync(fout.fileno())
        if expected_size is not None and size != expected_size:
            raise PackageError(f"大小不符：{dst}（期望 {expected_size}，实际 {size}）")
        actual = digest.hexdigest()
        if expected_sha256 is not None and actual != expected_sha256:
            raise PackageError(f"sha256 不符：{dst}")
        os.replace(tmp, dst)
    except OSError as exc:
        _silent_unlink(tmp)
        raise PackageError(f"复制失败：{src} → {dst}（{exc}）") from exc
    except Exception:
        _silent_unlink(tmp)
        raise
    return {"path": normalize_slashes(str(dst)), "size": size, "sha256": digest.hexdigest()}


def rmtree_quiet(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
