# -*- coding: utf-8 -*-
"""包容器读写：确定性 ZIP + 运行时兼容的 tar.zst。

两种容器
--------
* **ZIP**（``.modelpkg.zip`` / ``.voicepkg.zip``）：清单（``package.json`` / ``voice.json``）
  + ``payload/`` 载荷。可人工解压检查，适合归档/分发。
* **tar.zst**（``.modelpkg.zst``）：和 ``shared/paths.py`` / ``pet/render/zst_model_archive.py``
  的运行时格式一致 → 首成员 ``.bandori_zst_index.json``（``{"files":[...]}``）、
  第二成员 ``manifest.json``、其后是 ``<costume>/...`` 载荷。装到
  ``<models_dir>/<character>.zst`` 即被运行时直接识别。

安全
----
* 成员名一律过 :func:`jsonio.safe_member_name`；拒绝对称重名（大小写不敏感）、
  额外/缺失成员、ZIP 加密标志、目录条码；
* 读取时按清单里的 ``size`` / ``sha256`` 边读边校验，不符立刻失败；
* 解包只写到调用方给的显式目标（staging），绝不按包内路径另起根目录。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable

from .jsonio import (
    FILE_CHUNK,
    MAX_MANIFEST_BYTES,
    PackageError,
    check_name_collisions,
    is_link_like,
    safe_member_name,
)

__all__ = [
    "INDEX_MEMBER",
    "MANIFEST_MEMBER",
    "PACKAGE_JSON",
    "ZIP_FIXED_DATE",
    "detect_container",
    "build_zip_from_paths",
    "build_tar_zst_from_paths",
    "zip_member_names",
    "zip_read_bytes",
    "verify_zip_payload",
    "extract_zip_payload",
    "read_zst_header_members",
    "read_zst_member",
    "verify_zst_payload",
]

INDEX_MEMBER = ".bandori_zst_index.json"
MANIFEST_MEMBER = "manifest.json"
PACKAGE_JSON = "package.json"
PAYLOAD_DIR = "payload"
ZIP_FIXED_DATE = (1980, 1, 1, 0, 0, 0)

_STORED_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".mp3", ".wav", ".flac", ".ogg", ".m4a",
    ".ckpt", ".pth", ".onnx", ".gguf", ".moc", ".moc3", ".bin", ".zip", ".zst",
}


def _zip_info(name: str, *, stored: bool) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=ZIP_FIXED_DATE)
    info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    info.create_system = 3
    return info


def _prefer_stored(name: str) -> bool:
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return f".{suffix}" in _STORED_EXTENSIONS if suffix else False


def _check_source(path: Path) -> None:
    if is_link_like(path):
        raise PackageError(f"拒绝把链接/junction 打进包：{path}")
    if not path.is_file():
        raise PackageError(f"源文件不存在：{path}")


# --------------------------------------------------------------------------- #
# 容器识别
# --------------------------------------------------------------------------- #
def detect_container(package_path: str | os.PathLike[str]) -> str:
    """返回 ``"zip"`` 或 ``"zst"``；都不是则抛错。"""
    path = Path(package_path)
    if not path.is_file():
        raise PackageError(f"包文件不存在：{path}")
    if zipfile.is_zipfile(path):
        return "zip"
    with open(path, "rb") as fh:
        magic = fh.read(4)
    if magic == b"\x28\xb5\x2f\xfd":
        return "zst"
    raise PackageError(f"无法识别的包容器（不是 zip / tar.zst）：{path}")


# --------------------------------------------------------------------------- #
# ZIP 写入
# --------------------------------------------------------------------------- #
def build_zip_from_paths(
    out_path: str | os.PathLike[str],
    entries: Iterable[tuple[str, Path]],
    *,
    manifest_name: str,
    manifest_bytes: bytes,
    compresslevel: int = 6,
) -> Path:
    """写出确定性 ZIP。

    * 条目按名字排序、固定 1980-01-01 时间戳（同输入 → 同字节）；
    * 清单固定第一条；其余为 ``payload/<rel>`` 由调用方给出成员名（含 ``payload/``）；
    * 图片/音频/权重等已压缩格式走 STORED，避免无谓 CPU。
    """
    prepared: list[tuple[str, Path]] = []
    for name, src in entries:
        member = safe_member_name(name)
        prepared.append((member, Path(src)))
    prepared.sort(key=lambda item: item[0])
    members = [safe_member_name(manifest_name)] + [name for name, _ in prepared]
    check_name_collisions(members)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp-{os.getpid()}")
    try:
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as zf:
            info = _zip_info(manifest_name, stored=False)
            zf.writestr(info, manifest_bytes)
            for name, src in prepared:
                _check_source(src)
                info = _zip_info(name, stored=_prefer_stored(name))
                with zf.open(info, "w") as dst, open(src, "rb") as fh:
                    while True:
                        block = fh.read(FILE_CHUNK)
                        if not block:
                            break
                        dst.write(block)
        os.replace(tmp, out)
    except OSError as exc:
        _unlink_quiet(tmp)
        raise PackageError(f"写 ZIP 失败：{out}（{exc}）") from exc
    except Exception:
        _unlink_quiet(tmp)
        raise
    return out


# --------------------------------------------------------------------------- #
# ZIP 读取 / 校验 / 解包
# --------------------------------------------------------------------------- #
def zip_member_names(package_path: str | os.PathLike[str]) -> list[str]:
    try:
        with zipfile.ZipFile(package_path) as zf:
            names = []
            for info in zf.infolist():
                if info.is_dir():
                    raise PackageError(f"包里有目录条码（不允许）：{info.filename}")
                if info.flag_bits & 0x1:
                    raise PackageError(f"包里有加密成员（不支持）：{info.filename}")
                names.append(safe_member_name(info.filename))
            check_name_collisions(names)
            return names
    except zipfile.BadZipFile as exc:
        raise PackageError(f"ZIP 损坏：{package_path}（{exc}）") from exc


def zip_read_bytes(
    package_path: str | os.PathLike[str],
    member: str,
    *,
    max_bytes: int = MAX_MANIFEST_BYTES,
) -> bytes:
    name = safe_member_name(member)
    try:
        with zipfile.ZipFile(package_path) as zf:
            try:
                info = zf.getinfo(name)
            except KeyError as exc:
                raise PackageError(f"包里缺成员：{name}") from exc
            if info.file_size > max_bytes:
                raise PackageError(f"成员过大（>{max_bytes}）：{name}")
            with zf.open(info) as fh:
                data = fh.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise PackageError(f"成员过大（>{max_bytes}）：{name}")
            return data
    except zipfile.BadZipFile as exc:
        raise PackageError(f"ZIP 损坏：{package_path}（{exc}）") from exc


def _verify_member_stream(
    name: str,
    stream: Any,
    *,
    expected_size: int,
    expected_sha256: str,
    chunk: int = FILE_CHUNK,
) -> None:
    digest = hashlib.sha256()
    size = 0
    while True:
        block = stream.read(chunk)
        if not block:
            break
        size += len(block)
        digest.update(block)
        if size > expected_size:
            raise PackageError(f"成员实际大小超过清单：{name}")
    if size != expected_size:
        raise PackageError(f"成员大小不符：{name}（清单 {expected_size}，实际 {size}）")
    actual = digest.hexdigest()
    if actual != expected_sha256:
        raise PackageError(
            f"成员 sha256 不符：{name}（清单 {expected_sha256[:12]}…，实际 {actual[:12]}…）"
        )


def verify_zip_payload(
    package_path: str | os.PathLike[str],
    expected: dict[str, tuple[int, str]],
    *,
    allowed_extra: Iterable[str] = (),
) -> None:
    """校验 ZIP 的载荷成员：集合完全一致 + 逐个 size/sha256。"""
    actual = zip_member_names(package_path)
    expected_names = set(expected)
    allowed = set(allowed_extra)
    extra = [name for name in actual if name not in expected_names and name not in allowed]
    missing = [name for name in expected_names if name not in set(actual)]
    if extra:
        raise PackageError(f"包里有清单未声明的成员：{extra[:5]}（共 {len(extra)} 个）")
    if missing:
        raise PackageError(f"清单声明的成员在包里缺失：{missing[:5]}（共 {len(missing)} 个）")
    try:
        with zipfile.ZipFile(package_path) as zf:
            for name in sorted(expected_names):
                size, sha = expected[name]
                info = zf.getinfo(name)
                if info.file_size != size:
                    raise PackageError(f"成员大小不符：{name}（清单 {size}，实际 {info.file_size}）")
                with zf.open(info) as fh:
                    _verify_member_stream(
                        name, fh, expected_size=size, expected_sha256=sha
                    )
    except zipfile.BadZipFile as exc:
        raise PackageError(f"ZIP 损坏：{package_path}（{exc}）") from exc


def extract_zip_payload(
    package_path: str | os.PathLike[str],
    plan: list[tuple[str, Path, int, str]],
    *,
    dry_run: bool = False,
    progress: Callable[[str], None] | None = None,
) -> list[Path]:
    """按 ``(成员名, 目标路径, size, sha256)`` 解包到显式目标，边写边校验。

    目标路径由调用方用 :func:`jsonio.safe_join` 从受信根拼出，**不读包内路径当根**。
    """
    written: list[Path] = []
    if dry_run:
        return [dst for _, dst, _, _ in plan]
    names = [safe_member_name(member) for member, _, _, _ in plan]
    check_name_collisions(names)
    try:
        with zipfile.ZipFile(package_path) as zf:
            for member, dst, size, sha in plan:
                name = safe_member_name(member)
                info = zf.getinfo(name)
                if info.file_size != size:
                    raise PackageError(f"成员大小不符：{name}（清单 {size}，实际 {info.file_size}）")
                dst = Path(dst)
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(f".{dst.name}.tmp-{os.getpid()}")
                digest = hashlib.sha256()
                try:
                    with zf.open(info) as fin, open(tmp, "wb") as fout:
                        while True:
                            block = fin.read(FILE_CHUNK)
                            if not block:
                                break
                            digest.update(block)
                            fout.write(block)
                        fout.flush()
                        os.fsync(fout.fileno())
                    actual = digest.hexdigest()
                    if actual != sha:
                        raise PackageError(
                            f"成员 sha256 不符：{name}（清单 {sha[:12]}…，实际 {actual[:12]}…）"
                        )
                    os.replace(tmp, dst)
                except Exception:
                    _unlink_quiet(tmp)
                    raise
                written.append(dst)
                if progress is not None:
                    progress(name)
    except zipfile.BadZipFile as exc:
        raise PackageError(f"ZIP 损坏：{package_path}（{exc}）") from exc
    return written


# --------------------------------------------------------------------------- #
# tar.zst（运行时格式）
# --------------------------------------------------------------------------- #
def _tar_add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


def _tar_add_file(tar: tarfile.TarFile, name: str, src: Path) -> None:
    info = tarfile.TarInfo(name)
    info.size = src.stat().st_size
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = 0o644
    with open(src, "rb") as fh:
        tar.addfile(info, fh)


def build_tar_zst_from_paths(
    out_path: str | os.PathLike[str],
    entries: Iterable[tuple[str, Path]],
    *,
    manifest_bytes: bytes,
    compresslevel: int = 12,
) -> Path:
    """写出运行时可直接用的 ``<character>.zst``（tar.zst）。

    成员顺序：``.bandori_zst_index.json`` → ``manifest.json`` → ``<costume>/...``（排序）。
    索引里的 ``files`` 只列载荷成员（运行时 ``list_archive_files`` 依赖它）。
    """
    try:
        import zstandard  # noqa: PLC0415
    except ImportError as exc:                       # pragma: no cover - 环境问题
        raise PackageError(
            "写 .zst 需要 zstandard（.venv\\Scripts\\python.exe -m pip install zstandard）"
        ) from exc

    prepared: list[tuple[str, Path]] = []
    for name, src in entries:
        member = safe_member_name(name)
        prepared.append((member, Path(src)))
    prepared.sort(key=lambda item: item[0])
    payload_names = [name for name, _ in prepared]
    if INDEX_MEMBER in payload_names or MANIFEST_MEMBER in payload_names:
        raise PackageError("载荷不能占用索引/清单成员名")
    check_name_collisions(payload_names)
    index_bytes = json.dumps(
        {"files": payload_names}, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "wb") as raw:
            compressor = zstandard.ZstdCompressor(level=compresslevel).stream_writer(
                raw, closefd=False
            )
            with tarfile.open(fileobj=compressor, mode="w|") as tar:
                _tar_add_bytes(tar, INDEX_MEMBER, index_bytes)
                _tar_add_bytes(tar, MANIFEST_MEMBER, manifest_bytes)
                for name, src in prepared:
                    _check_source(src)
                    _tar_add_file(tar, name, src)
            compressor.close()
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, out)
    except OSError as exc:
        _unlink_quiet(tmp)
        raise PackageError(f"写 tar.zst 失败：{out}（{exc}）") from exc
    except Exception:
        _unlink_quiet(tmp)
        raise
    return out


def _open_zst(package_path: str | os.PathLike[str]):
    try:
        import zstandard  # noqa: PLC0415
    except ImportError as exc:                       # pragma: no cover - 环境问题
        raise PackageError(
            "读 .zst 需要 zstandard（.venv\\Scripts\\python.exe -m pip install zstandard）"
        ) from exc
    raw = open(package_path, "rb")
    reader = zstandard.ZstdDecompressor().stream_reader(raw)
    return raw, reader


def read_zst_header_members(
    package_path: str | os.PathLike[str],
) -> tuple[bytes | None, bytes | None]:
    """读前两个成员：``(index_bytes, manifest_bytes)``；顺序/名字不符视为非法包。"""
    raw = None
    reader = None
    tar = None
    try:
        raw, reader = _open_zst(package_path)
        tar = tarfile.open(fileobj=reader, mode="r|")
        first = tar.next()
        if first is None:
            raise PackageError(f".zst 包为空：{package_path}")
        if safe_member_name(first.name) != INDEX_MEMBER:
            raise PackageError(
                f".zst 首成员必须是 {INDEX_MEMBER}（运行时约定），实际 {first.name!r}"
            )
        index_bytes = _read_tar_member(tar, first, MAX_MANIFEST_BYTES)
        second = tar.next()
        if second is None:
            raise PackageError(f".zst 缺清单成员 {MANIFEST_MEMBER}：{package_path}")
        if safe_member_name(second.name) != MANIFEST_MEMBER:
            raise PackageError(
                f".zst 第二成员必须是 {MANIFEST_MEMBER}，实际 {second.name!r}"
            )
        manifest_bytes = _read_tar_member(tar, second, MAX_MANIFEST_BYTES)
        return index_bytes, manifest_bytes
    except tarfile.TarError as exc:
        raise PackageError(f"tar.zst 损坏：{package_path}（{exc}）") from exc
    finally:
        for resource in (tar, reader, raw):
            _close_quiet(resource)


def _read_tar_member(tar: tarfile.TarFile, member: tarfile.TarInfo, max_bytes: int) -> bytes:
    extracted = tar.extractfile(member)
    if extracted is None:
        raise PackageError(f"tar 成员不是普通文件：{member.name}")
    data = extracted.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise PackageError(f"tar 成员过大（>{max_bytes}）：{member.name}")
    return data


def read_zst_member(
    package_path: str | os.PathLike[str],
    member: str,
    *,
    max_bytes: int = MAX_MANIFEST_BYTES,
) -> bytes:
    """从 tar.zst 里单取一个成员（顺序扫；只用于清单/清单引用的入口文件等小文件）。"""
    target = safe_member_name(member)
    raw = None
    reader = None
    tar = None
    try:
        raw, reader = _open_zst(package_path)
        tar = tarfile.open(fileobj=reader, mode="r|")
        for entry in tar:
            if safe_member_name(entry.name) != target:
                continue
            return _read_tar_member(tar, entry, max_bytes)
    except tarfile.TarError as exc:
        raise PackageError(f"tar.zst 损坏：{package_path}（{exc}）") from exc
    finally:
        for resource in (tar, reader, raw):
            _close_quiet(resource)
    raise PackageError(f".zst 包里缺成员：{target}")


def verify_zst_payload(
    package_path: str | os.PathLike[str],
    expected: dict[str, tuple[int, str]],
    *,
    skip_members: Iterable[str] = (INDEX_MEMBER, MANIFEST_MEMBER),
) -> None:
    """完整扫一遍 tar.zst：载荷集合一致 + 逐个 size/sha256；跳过头部成员。"""
    skip = {safe_member_name(name) for name in skip_members}
    expected_names = set(expected)
    seen: set[str] = set()
    raw = None
    reader = None
    tar = None
    try:
        raw, reader = _open_zst(package_path)
        tar = tarfile.open(fileobj=reader, mode="r|")
        for member in tar:
            name = safe_member_name(member.name)
            if name in skip:
                if not member.isfile():
                    raise PackageError(f"头部成员必须是普通文件：{name}")
                continue
            if not member.isfile():
                raise PackageError(f"tar 里有非普通文件成员：{name}")
            if name not in expected_names:
                raise PackageError(f"包里有清单未声明的成员：{name}")
            if name in seen:
                raise PackageError(f"包里有重复成员：{name}")
            seen.add(name)
            size, sha = expected[name]
            if member.size != size:
                raise PackageError(f"成员大小不符：{name}（清单 {size}，实际 {member.size}）")
            extracted = tar.extractfile(member)
            if extracted is None:
                raise PackageError(f"无法读取成员：{name}")
            _verify_member_stream(name, extracted, expected_size=size, expected_sha256=sha)
    except tarfile.TarError as exc:
        raise PackageError(f"tar.zst 损坏：{package_path}（{exc}）") from exc
    finally:
        for resource in (tar, reader, raw):
            _close_quiet(resource)
    missing = expected_names - seen
    if missing:
        raise PackageError(f"清单声明的成员在包里缺失：{sorted(missing)[:5]}（共 {len(missing)} 个）")


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _close_quiet(resource: Any) -> None:
    if resource is None:
        return
    try:
        resource.close()
    except OSError:
        pass
