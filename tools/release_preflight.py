#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MashiroPet 发布包预检（D9）。

对 ``dist/release`` 做发布前自检，不下载、不改包、不重打 zip：

* ``SHA256SUMS.txt`` 与实际文件 hash 全对；
* git tag（默认 `v<version>`，当前即 ``v1.2.0``）指向 HEAD；
* 便携 zip 黑名单：``.moc/.moc3/.mtn/.mp3/.wav/.ckpt/.pth`` 为 0，
  ``resources/models`` / ``resources/audio_reference`` 无文件，
  无 ``config.json`` / ``API-KEY.txt``；
* 运行时 ``.onnx`` 白名单 + 体积上限（KWS int8 epoch-12 三个 + silero-vad 一个）；
* 便携 zip 根目录有 ``NOTICE`` / ``LICENSE`` / ``使用说明.md``；
* 资产包 manifest 的 ``license.name == personal-fan-use-only``；
* 发布文档口径一致（可选，默认开）：无旧启动器名 / 旧体积 / “不提供 exe” 等。

结果写到 ``dist/release/release_receipt.json``，有 FAIL 时 exit 1。

用法::

    .venv\\Scripts\\python.exe -X utf8 tools\\release_preflight.py
    .venv\\Scripts\\python.exe -X utf8 tools\\release_preflight.py --portable-only
    .venv\\Scripts\\python.exe -X utf8 tools\\release_preflight.py --docs
    .venv\\Scripts\\python.exe -X utf8 tools\\release_preflight.py --skip-assets

无第三方依赖，Python 3.12。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

APP_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RELEASE_DIR = APP_ROOT / "dist" / "release"
DEFAULT_TAG = "v1.2.0"
DEFAULT_VERSION = "1.2.0"
DEFAULT_MAX_ONNX_MB = 50.0
RECEIPT_NAME = "release_receipt.json"

#: 便携包（代码/运行时）里不允许出现的角色版权资产 / 媒体文件。
FORBIDDEN_SUFFIXES: dict[str, str] = {
    ".moc": "Live2D 模型",
    ".moc3": "Live2D 模型",
    ".mtn": "动作数据",
    ".mp3": "音频",
    ".wav": "音频",
    ".ckpt": "语音权重",
    ".pth": "语音权重",
}

#: 这两个目录只允许空目录（资源由用户导入），不得带任何文件。
CHARACTER_ASSET_DIRS: tuple[str, ...] = (
    "resources/models/",
    "resources/models_patched/",
    "resources/audio_reference/",
)

#: 允许随便携包分发的运行时 onnx（相对 zip 根目录）。
KWS_RUNTIME_ONNX: frozenset[str] = frozenset(
    {
        "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    }
)
VAD_RUNTIME_ONNX = "model.onnx"

#: 发布文档里不允许再出现的旧口径（文档自检用）。
LEGACY_DOC_PATTERNS: tuple[str, ...] = (
    "1-setup.cmd",
    "2-start.cmd",
    "3-start-tts.cmd",
    "1-首次配置.cmd",
    "2-启动桌宠.cmd",
    "MashiroPet-1.1.0-win64-portable.zip",
    "59 套",
    "59套",
    "不提供 exe",
    "不提供exe",
    "177 MB",
    "177MB",
    "dcf80d5",
)

RISK_TOKENS: tuple[str, ...] = ("personal-fan-use-only", "再分发", "商用")

_SHA_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
_ZIP_NAME_RE = re.compile(r"^MashiroPet-(?P<version>.+)-win64-portable\.zip$")
_MODEL_PKG_RE = re.compile(r"^mashiro-models-(?P<version>.+)\.modelpkg\.(?:zip|zst)$", re.I)
_VOICE_PKG_RE = re.compile(r"^mashiro-voice-(?P<version>.+)\.voicepkg\.zip$", re.I)
_SPLIT_VOLUME_RE = re.compile(r"^(?P<base>.+\.(?:7z|zip))\.(?P<part>\d{3})$", re.I)


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _mb(size: int) -> float:
    return round(size / (1024 * 1024), 2)


def _display(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _check(
    checks: list[dict[str, Any]],
    check_id: str,
    title: str,
    status: str,
    detail: str,
    items: Iterable[str] | None = None,
) -> None:
    checks.append(
        {
            "id": check_id,
            "title": title,
            "status": status,
            "detail": detail,
            "items": list(items or []),
        }
    )


def _git(repo_root: Path, *args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - 环境相关
        return 127, f"{type(exc).__name__}: {exc}"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    return proc.returncode, out or err


# --------------------------------------------------------------------------- #
# SHA256SUMS
# --------------------------------------------------------------------------- #
def _parse_sums(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    entries: list[tuple[str, str]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = _SHA_LINE_RE.match(line)
        if not match:
            errors.append(f"第 {lineno} 行格式无法解析: {line[:100]}")
            continue
        digest, name = match.group(1).lower(), match.group(2)
        pure = PurePosixPath(name)
        if pure.is_absolute() or ".." in pure.parts:
            errors.append(f"第 {lineno} 行路径不安全: {name}")
            continue
        if name in seen:
            errors.append(f"第 {lineno} 行重复登记: {name}")
            continue
        seen.add(name)
        entries.append((name, digest))
    return entries, errors


def _check_sums(
    checks: list[dict[str, Any]],
    release_dir: Path,
    *,
    warn: list[str],
) -> list[dict[str, Any]]:
    sums_path = release_dir / "SHA256SUMS.txt"
    files: list[dict[str, Any]] = []
    if not sums_path.is_file():
        _check(checks, "sha256sums", "SHA256SUMS 校验", "fail", "缺少 SHA256SUMS.txt")
        return files

    entries, errors = _parse_sums(sums_path.read_text(encoding="utf-8-sig", errors="replace"))
    items = list(errors)
    if not entries:
        items.append("SHA256SUMS.txt 里没有可校验的条目")

    root = release_dir.resolve()
    ok_count = 0
    for name, expected in entries:
        target = release_dir.joinpath(*PurePosixPath(name).parts)
        record: dict[str, Any] = {
            "name": name,
            "expected_sha256": expected,
            "sha256": None,
            "size": None,
            "ok": False,
        }
        if not target.is_file():
            items.append(f"文件缺失: {name}")
            files.append(record)
            continue
        try:
            target.resolve().relative_to(root)
        except ValueError:
            items.append(f"路径越界: {name}")
            files.append(record)
            continue
        record["size"] = target.stat().st_size
        record["sha256"] = _sha256(target)
        if record["sha256"] == expected:
            record["ok"] = True
            ok_count += 1
        else:
            items.append(f"hash 不符: {name}（期望 {expected[:12]}…，实际 {record['sha256'][:12]}…）")
        files.append(record)

    total = len(entries)
    if ok_count == total and not items:
        _check(
            checks,
            "sha256sums",
            "SHA256SUMS 校验",
            "pass",
            f"{ok_count}/{total} 个文件 SHA256 一致",
        )
    else:
        _check(
            checks,
            "sha256sums",
            "SHA256SUMS 校验",
            "fail",
            f"{ok_count}/{total} 个文件 SHA256 一致",
            items,
        )

    listed = {name for name, _ in entries}
    known = {
        sums_path.name,
        RECEIPT_NAME,
    }
    extras = sorted(
        p.name
        for p in release_dir.iterdir()
        if p.is_file() and p.name not in listed and p.name not in known
    )
    if extras:
        warn.append("Release 目录有未登记进 SHA256SUMS.txt 的文件: " + ", ".join(extras))
    return files


# --------------------------------------------------------------------------- #
# git tag ↔ HEAD
# --------------------------------------------------------------------------- #
def _check_git(
    checks: list[dict[str, Any]],
    repo_root: Path,
    tag: str,
    warn: list[str],
) -> dict[str, Any]:
    info: dict[str, Any] = {
        "commit": None,
        "tag_commit": None,
        "tag_matches_head": None,
        "worktree_dirty": None,
    }
    code, head = _git(repo_root, "rev-parse", "HEAD")
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", head):
        _check(checks, "git_tag", "git tag ↔ HEAD", "fail", f"无法读取 HEAD: {head}")
        return info
    info["commit"] = head

    code, tag_commit = _git(repo_root, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", tag_commit):
        _check(
            checks,
            "git_tag",
            "git tag ↔ HEAD",
            "fail",
            f"tag {tag} 不存在或无法解析: {tag_commit}",
        )
        return info
    info["tag_commit"] = tag_commit
    info["tag_matches_head"] = tag_commit == head

    code, dirty = _git(repo_root, "status", "--porcelain")
    if code == 0:
        dirty_lines = [line for line in dirty.splitlines() if line.strip()]
        info["worktree_dirty"] = bool(dirty_lines)
        if dirty_lines:
            warn.append(f"工作区有 {len(dirty_lines)} 个未提交改动；发布前应先提交并确认 tag 与新 commit 一致")

    if info["tag_matches_head"]:
        _check(
            checks,
            "git_tag",
            "git tag ↔ HEAD",
            "pass",
            f"tag {tag} = HEAD = {head[:12]}",
        )
    else:
        _check(
            checks,
            "git_tag",
            "git tag ↔ HEAD",
            "fail",
            f"tag {tag} -> {tag_commit[:12]}，HEAD -> {head[:12]}",
            [f"tag 必须指向当前 HEAD；或把 HEAD 回退/把 tag 移到发布 commit（已发布 tag 不应移动，见 docs/ROLLBACK.md）"],
        )
    return info


# --------------------------------------------------------------------------- #
# 便携 zip
# --------------------------------------------------------------------------- #
def _discover_zip(
    release_dir: Path,
    zip_arg: str | None,
) -> tuple[Path | None, list[str]]:
    if zip_arg:
        candidate = Path(zip_arg)
        if not candidate.is_absolute():
            candidate = release_dir / candidate
        if not candidate.is_file():
            return None, [f"指定的 zip 不存在: {candidate}"]
        return candidate, []
    candidates = sorted(p for p in release_dir.glob("MashiroPet-*-win64-portable.zip") if p.is_file())
    if not candidates:
        return None, ["未找到 MashiroPet-*-win64-portable.zip"]
    if len(candidates) > 1:
        return None, ["找到多个便携 zip，请用 --zip 指定: " + ", ".join(p.name for p in candidates)]
    return candidates[0], []


def _version_from_zip_name(name: str) -> str | None:
    match = _ZIP_NAME_RE.match(name)
    return match.group("version") if match else None


def _zip_entries(zip_path: Path) -> tuple[str | None, list[tuple[str, int, bool]]]:
    """返回 (单一根目录名或 None, [(相对路径, 解压后大小, 是否目录)])。"""
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        names = [info.filename.replace("\\", "/") for info in infos]

    tops = {name.split("/", 1)[0] for name in names if name}
    root: str | None = None
    if len(tops) == 1:
        candidate = next(iter(tops))
        if all(name == candidate or name.startswith(candidate + "/") for name in names):
            root = candidate

    entries: list[tuple[str, int, bool]] = []
    for info, name in zip(infos, names):
        if root and name.startswith(root + "/"):
            rel = name[len(root) + 1 :]
        elif name == root:
            rel = ""
        else:
            rel = name
        if not rel:
            continue
        entries.append((rel, info.file_size, name.endswith("/")))
    return root, entries


def _is_allowed_onnx(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if (
        len(parts) == 5
        and parts[:4] == ["resources", "asr", "silero-vad", "onnx"]
        and name == VAD_RUNTIME_ONNX
    ):
        return True
    if (
        len(parts) == 4
        and parts[:2] == ["resources", "asr"]
        and "kws" in parts[2].lower()
        and name in KWS_RUNTIME_ONNX
    ):
        return True
    return False


def _check_portable_zip(
    checks: list[dict[str, Any]],
    zip_path: Path | None,
    zip_error: list[str],
    max_onnx_mb: float,
) -> dict[str, Any]:
    info: dict[str, Any] = {"path": None, "size": None, "sha256": None, "root": None, "members": 0}
    if zip_path is None:
        _check(checks, "portable_zip", "便携 zip", "fail", "没有可检查的便携 zip", zip_error)
        for check_id, title in (
            ("portable_root_docs", "便携包根说明文件"),
            ("portable_forbidden_files", "便携包黑名单"),
            ("portable_character_assets", "便携包角色资产"),
            ("portable_runtime_onnx", "便携包运行时 onnx"),
        ):
            _check(checks, check_id, title, "skip", "便携 zip 不可用")
        return info

    info["path"] = zip_path.name
    info["size"] = zip_path.stat().st_size
    try:
        root, entries = _zip_entries(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        _check(checks, "portable_zip", "便携 zip", "fail", f"无法读取 zip: {exc}")
        for check_id, title in (
            ("portable_root_docs", "便携包根说明文件"),
            ("portable_forbidden_files", "便携包黑名单"),
            ("portable_character_assets", "便携包角色资产"),
            ("portable_runtime_onnx", "便携包运行时 onnx"),
        ):
            _check(checks, check_id, title, "skip", "便携 zip 不可用")
        return info

    info["root"] = root
    info["members"] = len(entries)
    _check(
        checks,
        "portable_zip",
        "便携 zip",
        "pass",
        f"{zip_path.name}（{_mb(info['size'])} MB，{len(entries)} 个成员，根目录 {root or '（无单一根）'}）",
    )

    # ---- 根说明文件 ----
    root_files = {rel for rel, _size, is_dir in entries if not is_dir and "/" not in rel}
    missing: list[str] = []
    if "LICENSE" not in root_files and "LICENSE.txt" not in root_files:
        missing.append("LICENSE")
    if "NOTICE.md" not in root_files and "NOTICE" not in root_files:
        missing.append("NOTICE / NOTICE.md")
    if "使用说明.md" not in root_files:
        missing.append("使用说明.md")
    if missing:
        _check(
            checks,
            "portable_root_docs",
            "便携包根说明文件",
            "fail",
            "缺少: " + ", ".join(missing),
            [f"缺少根目录文件: {name}" for name in missing],
        )
    else:
        _check(
            checks,
            "portable_root_docs",
            "便携包根说明文件",
            "pass",
            "NOTICE / LICENSE / 使用说明.md 均在 zip 根目录",
        )

    # ---- 黑名单 ----
    forbidden_items: list[str] = []
    for rel, size, is_dir in entries:
        if is_dir:
            continue
        base = PurePosixPath(rel).name
        suffix = PurePosixPath(base.lower()).suffix
        reason = FORBIDDEN_SUFFIXES.get(suffix)
        if reason:
            forbidden_items.append(f"{reason}: {rel}（{size} B）")
        elif base.lower() in {"config.json", "api-key.txt"}:
            forbidden_items.append(f"密钥/本机配置: {rel}")
    if forbidden_items:
        _check(
            checks,
            "portable_forbidden_files",
            "便携包黑名单",
            "fail",
            f"发现 {len(forbidden_items)} 个禁止文件",
            forbidden_items,
        )
    else:
        _check(
            checks,
            "portable_forbidden_files",
            "便携包黑名单",
            "pass",
            "无 .moc/.moc3/.mtn/.mp3/.wav/.ckpt/.pth，无 config.json / API-KEY.txt",
        )

    # ---- 角色资产目录 ----
    asset_items = [
        f"{rel}（{size} B）"
        for rel, size, is_dir in entries
        if not is_dir and any(rel.startswith(prefix) for prefix in CHARACTER_ASSET_DIRS)
    ]
    if asset_items:
        _check(
            checks,
            "portable_character_assets",
            "便携包角色资产",
            "fail",
            f"角色资产目录下仍有 {len(asset_items)} 个文件",
            asset_items,
        )
    else:
        _check(
            checks,
            "portable_character_assets",
            "便携包角色资产",
            "pass",
            "resources/models、resources/models_patched、resources/audio_reference 无文件",
        )

    # ---- 运行时 onnx ----
    onnx_items = [(rel, size) for rel, size, is_dir in entries if not is_dir and rel.lower().endswith(".onnx")]
    cap_bytes = int(max_onnx_mb * 1024 * 1024)
    onnx_problems: list[str] = []
    total_onnx = 0
    for rel, size in onnx_items:
        total_onnx += size
        if not _is_allowed_onnx(rel):
            onnx_problems.append(f"不在白名单: {rel}（{_mb(size)} MB）")
        elif size > cap_bytes:
            onnx_problems.append(f"超过单文件上限 {max_onnx_mb:g} MB: {rel}（{_mb(size)} MB）")

    kws_dirs: dict[str, set[str]] = {}
    vad_found = False
    for rel, _size in onnx_items:
        parts = rel.split("/")
        if len(parts) == 4 and parts[:2] == ["resources", "asr"] and "kws" in parts[2].lower():
            kws_dirs.setdefault(parts[2], set()).add(parts[3])
        if (
            len(parts) == 5
            and parts[:4] == ["resources", "asr", "silero-vad", "onnx"]
            and parts[4] == VAD_RUNTIME_ONNX
        ):
            vad_found = True

    complete_kws = [d for d, names in kws_dirs.items() if KWS_RUNTIME_ONNX <= names]
    if not complete_kws:
        onnx_problems.append("缺少 KWS 运行时三件套（encoder/decoder/joiner epoch-12 int8）")
    if not vad_found:
        onnx_problems.append("缺少 silero-vad 运行时 model.onnx")
    if total_onnx > cap_bytes:
        onnx_problems.append(f"onnx 总量 {_mb(total_onnx)} MB 超过上限 {max_onnx_mb:g} MB")

    if onnx_problems:
        _check(
            checks,
            "portable_runtime_onnx",
            "便携包运行时 onnx",
            "fail",
            f"{len(onnx_items)} 个 onnx，共 {_mb(total_onnx)} MB",
            onnx_problems,
        )
    else:
        _check(
            checks,
            "portable_runtime_onnx",
            "便携包运行时 onnx",
            "pass",
            f"{len(onnx_items)} 个 onnx（KWS {len(KWS_RUNTIME_ONNX)} + VAD 1），共 {_mb(total_onnx)} MB，均 ≤ {max_onnx_mb:g} MB",
        )
    return info


# --------------------------------------------------------------------------- #
# 资产包 manifest
# --------------------------------------------------------------------------- #
def _manifest_license(path: Path) -> tuple[str | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"读取/解析失败: {type(exc).__name__}: {exc}"
    raw = data.get("license")
    if isinstance(raw, dict):
        name = raw.get("name")
    elif isinstance(raw, str):
        name = raw
    else:
        name = None
    return str(name) if name is not None else None, None


def _check_assets(checks: list[dict[str, Any]], release_dir: Path) -> None:
    if not release_dir.is_dir():
        _check(checks, "asset_packages", "资产包 license", "skip", "发布目录不存在")
        return
    files = sorted(p for p in release_dir.iterdir() if p.is_file())
    model_pkgs = [p for p in files if _MODEL_PKG_RE.match(p.name)]
    voice_pkgs = [p for p in files if _VOICE_PKG_RE.match(p.name)]
    split_groups: dict[str, list[tuple[int, Path]]] = {}
    for p in files:
        m = _SPLIT_VOLUME_RE.match(p.name)
        if m:
            split_groups.setdefault(m.group("base"), []).append((int(m.group("part")), p))
    items: list[str] = []
    if not model_pkgs:
        items.append("缺少 mashiro-models-<version>.modelpkg.zip / .zst")
    if not voice_pkgs:
        items.append("缺少 mashiro-voice-<version>.voicepkg.zip")

    checked: list[str] = []
    for pkg in model_pkgs + voice_pkgs:
        base = re.sub(
            r"\.(?:modelpkg\.(?:zip|zst)|voicepkg\.zip)$",
            "",
            pkg.name,
            flags=re.I,
        )
        manifest = release_dir / f"{base}.manifest.json"
        if not manifest.is_file():
            items.append(f"缺少 manifest: {manifest.name}（对应 {pkg.name}）")
            continue
        license_name, error = _manifest_license(manifest)
        checked.append(f"{pkg.name} -> {manifest.name}")
        if error:
            items.append(f"{manifest.name}: {error}")
        elif license_name != "personal-fan-use-only":
            items.append(
                f"{manifest.name}: license={license_name!r}，应为 'personal-fan-use-only'"
            )

    for base_name, raw_parts in sorted(split_groups.items()):
        ordered = sorted(raw_parts, key=lambda pair: pair[0])
        part_nums = [num for num, _ in ordered]
        expected_nums = list(range(1, len(ordered) + 1))
        if part_nums != expected_nums:
            items.append(
                f"分卷包 {base_name} 编号不连续（期望 001..{len(ordered):03d}，实际 {[f'{n:03d}' for n in part_nums]}）"
            )
            continue
        stem = re.sub(r"\.(?:7z|zip)$", "", base_name, flags=re.I)
        manifest = release_dir / f"{stem}.manifest.json"
        if manifest.is_file():
            license_name, error = _manifest_license(manifest)
            if error:
                items.append(f"{manifest.name}: {error}")
            elif license_name != "personal-fan-use-only":
                items.append(
                    f"{manifest.name}: license={license_name!r}，应为 'personal-fan-use-only'"
                )
            checked.append(f"{base_name}.001..{len(ordered):03d} -> {manifest.name}")
        else:
            checked.append(f"{base_name}.001..{len(ordered):03d}（{len(ordered)} 卷）")

    split_suffix = f" / 分卷包 {len(split_groups)} 组" if split_groups else ""
    if items:
        _check(
            checks,
            "asset_packages",
            "资产包 license",
            "fail",
            f"模型包 {len(model_pkgs)} 个 / 语音包 {len(voice_pkgs)} 个{split_suffix}",
            items,
        )
    else:
        _check(
            checks,
            "asset_packages",
            "资产包 license",
            "pass",
            f"模型包 {len(model_pkgs)} 个 / 语音包 {len(voice_pkgs)} 个{split_suffix}，校验通过（personal-fan-use-only）",
            checked,
        )


# --------------------------------------------------------------------------- #
# 发布文档口径
# --------------------------------------------------------------------------- #
_DOC_REQUIRED: dict[str, tuple[str, ...]] = {
    "README.md": (
        "1-启动与设置.cmd",
        "3-启动语音.cmd",
        "4-换API.cmd",
        "irodori-v5",
        "TTS-BACKENDS.md",
        *RISK_TOKENS,
    ),
    "NOTICE.md": RISK_TOKENS,
    "docs/PORTABLE-GUIDE.md": (
        "1-启动与设置.cmd",
        "3-启动语音.cmd",
        "4-换API.cmd",
        "irodori-v5",
        "TTS-BACKENDS.md",
        "74 套",
    ),
    "docs/GITHUB-RELEASE-GUIDE.md": (
        "tag 递增",
        "同版本不替换",
        "旧版保留",
        "docs/ROLLBACK.md",
        "release_preflight.py",
        "irodori-v5",
        "分卷",
    ),
    "docs/ROLLBACK.md": (
        "SHA256",
        "回滚",
        "旧 Release",
        *RISK_TOKENS,
    ),
}
_RELEASE_NOTES_REQUIRED: tuple[str, ...] = (
    "MashiroPet.exe",
    "MashiroPetPet.exe",
    "MashiroPetSetup.exe",
    "1-启动与设置.cmd",
    "3-启动语音.cmd",
    "4-换API.cmd",
    "使用说明.md",
    *RISK_TOKENS,
)


def _check_docs(
    checks: list[dict[str, Any]],
    repo_root: Path,
    release_dir: Path,
) -> None:
    docs: list[tuple[str, Path, tuple[str, ...]]] = []
    for rel, tokens in _DOC_REQUIRED.items():
        docs.append((rel, repo_root / rel, tokens))
    docs.append(("RELEASE-NOTES.md", release_dir / "RELEASE-NOTES.md", _RELEASE_NOTES_REQUIRED))

    items: list[str] = []
    for label, path, required in docs:
        if not path.is_file():
            items.append(f"缺少发布文档: {label}")
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for token in required:
            if token not in text:
                items.append(f"{label}: 缺少口径 {token!r}")
        for legacy in LEGACY_DOC_PATTERNS:
            if legacy in text:
                items.append(f"{label}: 仍含旧口径 {legacy!r}")

    # 动态口径：RELEASE-NOTES 必须写当前 zip 的真实版本号与体积（避免 v1.0.1 仍写 209.2 MB）
    zip_candidates = sorted(p for p in release_dir.glob("MashiroPet-*-win64-portable.zip") if p.is_file())
    version_text = ""
    size_text = ""
    if len(zip_candidates) == 1:
        match = _ZIP_NAME_RE.match(zip_candidates[0].name)
        if match:
            version = match.group("version")
            version_text = version
            size_text = f"{zip_candidates[0].stat().st_size / 1024 / 1024:.1f} MB"
        notes = release_dir / "RELEASE-NOTES.md"
        if notes.is_file():
            notes_text = notes.read_text(encoding="utf-8-sig", errors="replace")
            if version_text and version_text not in notes_text:
                items.append(f"RELEASE-NOTES.md: 缺少当前版本号 {version_text!r}")
            if size_text and size_text not in notes_text:
                items.append(f"RELEASE-NOTES.md: 缺少当前体积 {size_text!r}")

    if items:
        _check(
            checks,
            "docs_consistency",
            "发布文档口径",
            "fail",
            f"检查 {len(docs)} 份发布文档",
            items,
        )
    else:
        _check(
            checks,
            "docs_consistency",
            "发布文档口径",
            "pass",
            f"{len(docs)} 份发布文档口径一致（当前 cmd / {version_text or '?'} / {size_text or '?'} / 风险声明 / 更新约定）",
        )


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def run_preflight(
    release_dir: str | Path = DEFAULT_RELEASE_DIR,
    *,
    repo_root: str | Path = APP_ROOT,
    version: str | None = None,
    tag: str | None = None,
    zip_path: str | Path | None = None,
    receipt_path: str | Path | None = None,
    max_onnx_mb: float = DEFAULT_MAX_ONNX_MB,
    check_sums: bool = True,
    check_git: bool = True,
    check_assets: bool = True,
    check_docs: bool = True,
    portable_only: bool = False,
    docs_only: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """执行预检并写 receipt；返回 receipt dict。"""
    if portable_only and docs_only:
        raise ValueError("--portable-only 与 --docs 不能同时使用")

    release_dir = Path(release_dir).resolve()
    repo_root = Path(repo_root).resolve()

    if portable_only:
        check_sums = check_git = check_assets = check_docs = False
    if docs_only:
        check_sums = check_git = check_assets = False
        check_docs = True

    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    files: list[dict[str, Any]] = []
    git_info: dict[str, Any] = {
        "commit": None,
        "tag_commit": None,
        "tag_matches_head": None,
        "worktree_dirty": None,
    }

    if not release_dir.is_dir():
        _check(checks, "release_dir", "发布目录", "fail", f"目录不存在: {release_dir}")
        zip_path_obj: Path | None = None
        zip_errors = ["发布目录不存在"]
    else:
        _check(checks, "release_dir", "发布目录", "pass", str(release_dir))
        zip_path_obj, zip_errors = _discover_zip(
            release_dir, str(zip_path) if zip_path is not None else None
        )

    resolved_version = version or (version_from_zip(zip_path_obj) if zip_path_obj else None)
    if not resolved_version:
        resolved_version = DEFAULT_VERSION
    resolved_tag = tag or f"v{resolved_version}"

    if check_sums:
        files = _check_sums(checks, release_dir, warn=warnings)
    else:
        _check(checks, "sha256sums", "SHA256SUMS 校验", "skip", "按开关跳过")

    if check_git:
        git_info = _check_git(checks, repo_root, resolved_tag, warnings)
    else:
        _check(checks, "git_tag", "git tag ↔ HEAD", "skip", "按开关跳过")

    zip_info: dict[str, Any] = {"path": None, "size": None, "sha256": None, "root": None, "members": 0}
    if docs_only:
        for check_id, title in (
            ("portable_zip", "便携 zip"),
            ("portable_root_docs", "便携包根说明文件"),
            ("portable_forbidden_files", "便携包黑名单"),
            ("portable_character_assets", "便携包角色资产"),
            ("portable_runtime_onnx", "便携包运行时 onnx"),
        ):
            _check(checks, check_id, title, "skip", "--docs 只检查文档")
    else:
        zip_info = _check_portable_zip(checks, zip_path_obj, zip_errors, max_onnx_mb)

    if check_assets:
        _check_assets(checks, release_dir)
    else:
        _check(checks, "asset_packages", "资产包 license", "skip", "按开关跳过")

    if check_docs:
        _check_docs(checks, repo_root, release_dir)
    else:
        _check(checks, "docs_consistency", "发布文档口径", "skip", "按开关跳过")

    # 便携 zip 的 sha256：优先复用 SHA256SUMS 的结果，避免重复读 200+ MB。
    if zip_info["path"] and zip_path_obj is not None and zip_info["sha256"] is None:
        for record in files:
            if record.get("name") == zip_path_obj.name and record.get("sha256"):
                zip_info["sha256"] = record["sha256"]
                break
        if zip_info["sha256"] is None:
            zip_info["sha256"] = _sha256(zip_path_obj)

    failed = [check["id"] for check in checks if check["status"] == "fail"]
    skipped = [check["id"] for check in checks if check["status"] == "skip"]
    passed = [check["id"] for check in checks if check["status"] == "pass"]
    receipt: dict[str, Any] = {
        "schema": "mashiropet.release-receipt/v1",
        "tool": "tools/release_preflight.py",
        "generated_at": _now(),
        "release_dir": _display(release_dir, repo_root),
        "version": resolved_version,
        "tag": resolved_tag,
        "commit": git_info["commit"],
        "tag_commit": git_info["tag_commit"],
        "tag_matches_head": git_info["tag_matches_head"],
        "ok": not failed,
        "summary": {
            "total": len(checks),
            "passed": len(passed),
            "failed": len(failed),
            "skipped": len(skipped),
            "failed_checks": failed,
            "skipped_checks": skipped,
            "files": len(files),
            "files_ok": sum(1 for record in files if record["ok"]),
            "warnings": len(warnings),
        },
        "artifacts": {
            "portable_zip": zip_info,
            "sha256sums": "SHA256SUMS.txt"
            if (release_dir / "SHA256SUMS.txt").is_file()
            else None,
        },
        "warnings": warnings,
        "checks": checks,
        "files": files,
    }

    if portable_only:
        receipt["mode"] = "portable-only"
    elif docs_only:
        receipt["mode"] = "docs-only"
    elif not (check_sums and check_git and check_assets and check_docs):
        receipt["mode"] = "partial"
    else:
        receipt["mode"] = "full"

    target_receipt = Path(receipt_path) if receipt_path is not None else release_dir / RECEIPT_NAME
    if not target_receipt.is_absolute():
        target_receipt = release_dir / target_receipt
    try:
        target_receipt.parent.mkdir(parents=True, exist_ok=True)
        target_receipt.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        receipt.setdefault("warnings", []).append(f"写 receipt 失败: {exc}")
        receipt["summary"]["warnings"] = len(receipt["warnings"])
        receipt["ok"] = False

    receipt["receipt_path"] = _display(target_receipt, repo_root)

    if not quiet:
        _print_report(receipt, target_receipt)
    return receipt


def version_from_zip(path: Path | None) -> str | None:
    if path is None:
        return None
    return _version_from_zip_name(path.name)


def _print_report(receipt: dict[str, Any], receipt_path: Path) -> None:
    print("== MashiroPet release preflight ==")
    print(f"release : {receipt['release_dir']}")
    print(f"tag     : {receipt['tag']}  commit: {(receipt['commit'] or '?')[:12]}")
    print()
    for check in receipt["checks"]:
        label = {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}[check["status"]]
        print(f"[{label}] {check['id']}: {check['detail']}")
        for item in check["items"]:
            print(f"       - {item}")
    for warning in receipt["warnings"]:
        print(f"[WARN] {warning}")
    summary = receipt["summary"]
    print()
    print(
        "RESULT: "
        + ("OK" if receipt["ok"] else "FAILED")
        + f"  ({summary['passed']} passed, {summary['failed']} failed, {summary['skipped']} skipped)"
    )
    print(f"receipt: {receipt_path}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="release_preflight.py",
        description="MashiroPet 发布包预检（校验 SHA256/tag/便携 zip/资产包/发布文档）。",
    )
    parser.add_argument(
        "--release-dir",
        default=str(DEFAULT_RELEASE_DIR),
        help="发布目录（默认 dist/release）",
    )
    parser.add_argument(
        "--repo-root",
        default=str(APP_ROOT),
        help="仓库根目录（默认本脚本上一级）",
    )
    parser.add_argument("--version", default=None, help="版本号（默认从便携 zip 文件名推断）")
    parser.add_argument(
        "--tag",
        default=None,
        help=f"git tag（默认 v<version>，当前即 {DEFAULT_TAG}）",
    )
    parser.add_argument("--zip", default=None, help="显式指定便携 zip（默认自动发现）")
    parser.add_argument("--receipt", default=None, help="receipt 输出路径（默认 <release-dir>/release_receipt.json）")
    parser.add_argument(
        "--max-onnx-mb",
        type=float,
        default=DEFAULT_MAX_ONNX_MB,
        help=f"单个/合计 onnx 体积上限，MB（默认 {DEFAULT_MAX_ONNX_MB:g}）",
    )
    parser.add_argument("--skip-assets", action="store_true", help="跳过资产包 manifest license 检查")
    parser.add_argument("--skip-git", action="store_true", help="跳过 git tag ↔ HEAD 检查")
    parser.add_argument("--skip-docs", action="store_true", help="跳过发布文档口径检查")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--portable-only",
        action="store_true",
        help="只检查便携 zip（跳过 SHA256SUMS/tag/资产包/文档）",
    )
    mode.add_argument(
        "--docs",
        "--docs-only",
        dest="docs_only",
        action="store_true",
        help="只检查发布文档口径（快速门禁）",
    )
    parser.add_argument("--quiet", action="store_true", help="不打印逐项报告")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    receipt = run_preflight(
        args.release_dir,
        repo_root=args.repo_root,
        version=args.version,
        tag=args.tag,
        zip_path=args.zip,
        receipt_path=args.receipt,
        max_onnx_mb=args.max_onnx_mb,
        check_sums=not args.portable_only and not args.docs_only,
        check_git=not args.portable_only and not args.docs_only and not args.skip_git,
        check_assets=not args.portable_only and not args.docs_only and not args.skip_assets,
        check_docs=not args.portable_only and not args.skip_docs,
        portable_only=args.portable_only,
        docs_only=args.docs_only,
        quiet=args.quiet,
    )
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
