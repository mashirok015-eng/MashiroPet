# -*- coding: utf-8 -*-
"""语音包 V1：build / verify / install。

包形态（详见 ``docs/design-packaging.md``）
------------------------------------------
``.voicepkg.zip`` = ``voice.json`` 清单 + ``payload/audio/...`` + 可选 ``payload/weights/...``。

安装落点（与运行时 ``GsvClient`` 读法一致）
------------------------------------------
* 参考音频 → ``resources/audio_reference/<voice_id>/...``
* 权重（可选）→ ``resources/tts/models/<voice_id>/...``（.gitignore 已排除）
* 音色注册表 → 合并进 ``resources/tts/voices.json``（写前备份到 ``_data/backups/``）
* ``voices.json`` 里写**相对项目根**的路径（运行时 ``shared/paths.resolve`` 自动补全）

安全
----
* 覆盖已有音色条目默认拒绝（``--force`` 才覆盖），避免静默改掉用户调好的 prompt/params；
* 权重默认不打包（几百 MB + 版权），``--include-weights`` 显式加入；
* 音频/权重扩展名与文件头做基本校验（不想让"包能装但合成炸"）。
"""

from __future__ import annotations

import json
import os
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import GENERATOR, VOICE_PACKAGE_SCHEMA, __version__
from .archive import (
    PAYLOAD_DIR,
    build_zip_from_paths,
    detect_container,
    extract_zip_payload,
    verify_zip_payload,
    zip_read_bytes,
)
from .jsonio import (
    PackageError,
    human_bytes,
    looks_like_version,
    read_json,
    read_json_bytes,
    safe_member_name,
    sha256_file,
    utc_iso_from_epoch,
    utc_now_iso,
    write_json_atomic,
)
from .report import VerifyReport
from .schema import assert_valid, load_schema

__all__ = [
    "build_voice_package",
    "install_voice_package",
    "verify_voice_package",
    "audit_installed_voice",
]

MANIFEST_MEMBER = "voice.json"
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}
WEIGHT_EXTENSIONS = {".ckpt", ".pth", ".onnx"}
INSTALL_AUDIO_DIR = "resources/audio_reference"
INSTALL_WEIGHTS_DIR = "resources/tts/models"
DEFAULT_VOICES_FILE = "resources/tts/voices.json"
LogFn = Callable[[str], None] | None


def _resolve_under(app_root: Path, value: str) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else app_root / path


def _unique_name(used: set[str], name: str) -> str:
    """同包内同名音频/权重自动加后缀，避免安装时互相覆盖。"""
    candidate = name
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        stem, suffix = name, ""
    index = 2
    while candidate.casefold() in used:
        candidate = f"{stem}__{index}{('.' + suffix) if suffix else ''}"
        index += 1
    used.add(candidate.casefold())
    return candidate


def _audio_magic(name: str, head: bytes) -> tuple[bool, str]:
    suffix = Path(name).suffix.lower()
    if suffix == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE", "RIFF/WAVE"
    if suffix == ".mp3":
        return head[:3] == b"ID3" or (head[:1] == b"\xff" and head[1:2] and (head[1] & 0xE0) == 0xE0), "MP3"
    if suffix == ".flac":
        return head[:4] == b"fLaC", "FLAC"
    if suffix == ".ogg":
        return head[:4] == b"OggS", "OGG"
    if suffix in (".m4a", ".aac"):
        return True, "AAC/M4A（只查扩展名）"
    return True, "未知容器（只查扩展名）"


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def build_voice_package(
    from_voices: str | Path = DEFAULT_VOICES_FILE,
    out_dir: str | Path = "dist",
    *,
    voice_id: str | None = None,
    package_id: str | None = None,
    version: str = "1.0.0",
    app_root: str | Path | None = None,
    include_weights: bool = False,
    include_candidates: bool = True,
    license_name: str = "personal-fan-use-only",
    license_note: str | None = None,
    license_url: str = "",
    notes: str | None = None,
    created_at: str | None = None,
    source_date_epoch: int | None = None,
    label: str | None = None,
    self_check: bool = True,
    log: LogFn = None,
) -> dict[str, Any]:
    """从现有 ``voices.json`` 的一个音色构建语音包。"""
    say = log or (lambda _msg: None)
    root = Path(app_root) if app_root is not None else _default_app_root()
    voices_path = _resolve_under(root, str(from_voices))
    if not voices_path.is_file():
        raise PackageError(
            f"音色注册表不存在：{voices_path}\n"
            "  先复制 resources/tts/voices.example.json 为 voices.json 并按 SETUP §5.2 填写"
        )
    data = read_json(voices_path, what="voices.json")
    if not isinstance(data, dict) or not isinstance(data.get("voices"), dict):
        raise PackageError(f"{voices_path} 缺 voices 段")
    voices = data["voices"]
    chosen = str(voice_id or data.get("default_voice") or "")
    if not chosen:
        if len(voices) != 1:
            raise PackageError("voices.json 有多个音色，请用 --voice-id 指定要打包的音色")
        chosen = str(next(iter(voices)))
    if chosen not in voices:
        raise PackageError(f"voices.json 里没有 voice_id={chosen!r}（有：{sorted(voices)}）")
    raw = voices[chosen]
    if not isinstance(raw, dict):
        raise PackageError(f"voices.json[{chosen}] 不是对象")
    if not looks_like_version(version):
        raise PackageError(f"版本号不合法（需 semver）：{version!r}")
    pkg_id = str(package_id or f"{chosen}-voice")
    created = (
        utc_iso_from_epoch(int(source_date_epoch))
        if source_date_epoch is not None
        else (created_at or utc_now_iso())
    )

    prompt_text = str(raw.get("prompt_text") or "")
    if not prompt_text.strip():
        raise PackageError(f"voices.json[{chosen}].prompt_text 为空（参考音频必须逐字对应）")
    ref_audio = _resolve_under(root, str(raw.get("ref_audio") or ""))
    if not ref_audio.is_file():
        raise PackageError(f"参考音频不存在：{ref_audio}（voices.json[{chosen}].ref_audio）")

    files: list[dict[str, Any]] = []
    archive_entries: list[tuple[str, Path]] = []
    warnings: list[str] = []
    used_names: set[str] = set()

    def add_file(payload_rel: str, source: Path) -> dict[str, Any]:
        size = source.stat().st_size
        if size <= 0:
            raise PackageError(f"空文件不能打进语音包：{source}")
        sha = sha256_file(source)
        entry = {"path": payload_rel, "size": size, "sha256": sha}
        files.append(entry)
        archive_entries.append((f"{PAYLOAD_DIR}/{payload_rel}", source))
        return entry

    def safe_source(path: Path, *, what: str) -> Path:
        if path.is_symlink():
            raise PackageError(f"{what}是符号链接，拒绝打包：{path}")
        return path

    audio_name = _unique_name(used_names, ref_audio.name)
    ref_payload = f"audio/{chosen}/{audio_name}"
    add_file(ref_payload, safe_source(ref_audio, what="参考音频"))
    say(f"[build] 参考音频 {ref_audio.name} → {ref_payload}")

    candidate_payloads: list[str] = []
    if include_candidates:
        for candidate in raw.get("ref_audio_candidates") or []:
            candidate_path = _resolve_under(root, str(candidate))
            if not candidate_path.is_file():
                warnings.append(f"跳过不存在的候选参考音频：{candidate_path}")
                continue
            if candidate_path.resolve() == ref_audio.resolve():
                continue
            payload = f"audio/{chosen}/{_unique_name(used_names, candidate_path.name)}"
            add_file(payload, safe_source(candidate_path, what="候选参考音频"))
            candidate_payloads.append(payload)
    if not candidate_payloads:
        warnings.append("包内没有候选参考音频（只有 ref_audio；不影响合成）")

    gpt_rel: str | None = None
    sovits_rel: str | None = None
    if include_weights:
        weight_dir_used: set[str] = set()
        for key, suffix in (("gpt_weights", ".ckpt"), ("sovits_weights", ".pth")):
            raw_path = str(raw.get(key) or "")
            path = _resolve_under(root, raw_path)
            if not raw_path or not path.is_file():
                raise PackageError(
                    f"--include-weights 需要 voices.json[{chosen}].{key} 指向真实文件，实际：{path}"
                )
            payload = f"weights/{chosen}/{_unique_name(weight_dir_used, path.name)}"
            add_file(payload, safe_source(path, what=key))
            if key == "gpt_weights":
                gpt_rel = payload
            else:
                sovits_rel = payload
    else:
        warnings.append(
            "包内不含 GPT/SoVITS 权重（默认）；安装后需把权重放好并填回 voices.json，"
            "或构建时加 --include-weights"
        )

    files.sort(key=lambda item: item["path"])
    total_bytes = sum(item["size"] for item in files)
    if total_bytes > 16 * 1024 ** 3:
        raise PackageError(f"语音包体积超过上限：{human_bytes(total_bytes)}")
    voice = {
        "id": chosen,
        "label": str(label or raw.get("label") or chosen),
        "character": str(raw.get("character") or chosen),
        "api_base": str(raw.get("api_base") or "http://127.0.0.1:9880"),
        "timeout_s": float(raw.get("timeout_s") or 120),
        "ref_audio": ref_payload,
        "ref_audio_candidates": candidate_payloads,
        "gpt_weights": gpt_rel,
        "sovits_weights": sovits_rel,
        "prompt_text": prompt_text,
        "prompt_lang": str(raw.get("prompt_lang") or "ja"),
        "text_lang": str(raw.get("text_lang") or "ja"),
        "params": dict(raw.get("params") or {}),
    }
    manifest: dict[str, Any] = {
        "schema": VOICE_PACKAGE_SCHEMA,
        "id": pkg_id,
        "version": version,
        "created_at": created,
        "generator": f"{GENERATOR} ({__version__})",
        "license": {
            "name": license_name,
            "url": license_url or "",
            "note": license_note
            or "音色权重/参考音频为版权素材，仅供个人同人使用；再分发前请自行确认授权。",
        },
        "voice": voice,
        "files": files,
    }
    if notes:
        manifest["notes"] = str(notes)
    assert_valid(manifest, load_schema("voice-package"), what="生成的语音包清单")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base = f"{pkg_id}-{version}"
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    sidecar = write_json_atomic(out / f"{base}.manifest.json", manifest)
    say(f"[build] 写 ZIP（{len(files)} 个文件 / {human_bytes(total_bytes)}）…")
    package = build_zip_from_paths(
        out / f"{base}.voicepkg.zip",
        archive_entries,
        manifest_name=MANIFEST_MEMBER,
        manifest_bytes=manifest_bytes,
    )
    result: dict[str, Any] = {
        "manifest": manifest,
        "outputs": [str(package)],
        "sidecar": str(sidecar),
        "warnings": warnings,
        "stats": {
            "voice_id": chosen,
            "files": len(files),
            "bytes": total_bytes,
            "bytes_human": human_bytes(total_bytes),
            "has_weights": gpt_rel is not None and sovits_rel is not None,
        },
    }
    if self_check:
        report = verify_voice_package(package)
        report.raise_if_bad(what=f"构建后自检失败（{package.name}）")
        seen = set(warnings)
        for warning in report.warnings:
            if warning not in seen:
                seen.add(warning)
                warnings.append(warning)
    return result


def _default_app_root() -> Path:
    from .jsonio import REPO_ROOT

    return REPO_ROOT


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
def _check_voice_semantics(manifest: dict[str, Any], report: VerifyReport) -> dict[str, dict[str, Any]]:
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        report.add_error("清单 files 为空")
        return {}
    declared: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            report.add_error(f"files[{index}] 不是对象")
            continue
        try:
            path = safe_member_name(str(item.get("path", "")), what="清单文件路径")
        except PackageError as exc:
            report.add_error(str(exc))
            continue
        if path in declared:
            report.add_error(f"清单文件路径重复：{path!r}")
        declared[path] = item
        if not (path.startswith("audio/") or path.startswith("weights/")):
            report.add_error(f"载荷路径必须是 audio/ 或 weights/ 开头：{path!r}")
        size = item.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            report.add_error(f"{path}: size 必须 > 0")
        sha = item.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64:
            report.add_error(f"{path}: sha256 不合法")
    voice = manifest.get("voice")
    if not isinstance(voice, dict):
        report.add_error("清单 voice 不是对象")
        return declared
    ref = str(voice.get("ref_audio") or "")
    if ref not in declared:
        report.add_error(f"voice.ref_audio 不在 files 里：{ref!r}")
    for key in ("gpt_weights", "sovits_weights"):
        value = voice.get(key)
        if value and str(value) not in declared:
            report.add_error(f"voice.{key} 不在 files 里：{value!r}")
    for candidate in voice.get("ref_audio_candidates") or []:
        if str(candidate) not in declared:
            report.add_error(f"voice.ref_audio_candidates 不在 files 里：{candidate!r}")
    if not str(voice.get("prompt_text") or "").strip():
        report.add_error("voice.prompt_text 为空")
    if not (voice.get("gpt_weights") and voice.get("sovits_weights")):
        report.add_warning("包内不含 GPT/SoVITS 权重（安装后需自备并填回 voices.json）")
    return declared


def _deep_check_voice_package(package: Path, manifest: dict[str, Any], report: VerifyReport) -> None:
    voice = manifest.get("voice") or {}
    ref = str(voice.get("ref_audio") or "")
    for item in manifest.get("files", []):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", ""))
        suffix = Path(path).suffix.lower()
        if path.startswith("audio/"):
            if suffix not in AUDIO_EXTENSIONS:
                report.add_error(f"参考音频扩展名不支持：{path}（可用 {sorted(AUDIO_EXTENSIONS)}）")
                continue
            try:
                with zipfile.ZipFile(package) as zf:
                    with zf.open(f"{PAYLOAD_DIR}/{path}") as fh:
                        head = fh.read(16)
            except Exception as exc:                   # noqa: BLE001 - 交给报告
                report.add_error(f"读音频失败：{path}（{exc}）")
                continue
            ok, kind = _audio_magic(path, head)
            if not ok:
                report.add_error(f"参考音频文件头不像 {kind}：{path}")
            elif path == ref:
                report.add_warning(f"参考音频格式 {kind}（安装后请用 GSV 试听验证）")
        elif path.startswith("weights/"):
            if suffix not in WEIGHT_EXTENSIONS:
                report.add_error(f"权重扩展名不支持：{path}（可用 {sorted(WEIGHT_EXTENSIONS)}）")


def verify_voice_package(package: str | Path, *, deep: bool = True) -> VerifyReport:
    """校验语音包：schema + 哈希 + 载荷引用 + 音频扩展名/文件头。"""
    path = Path(package)
    report = VerifyReport(kind="voice-package", target=str(path))
    try:
        container = detect_container(path)
        if container != "zip":
            raise PackageError("语音包 V1 只支持 .voicepkg.zip（不支持 .zst）")
        report.container = "voicepkg.zip"
        raw = zip_read_bytes(path, MANIFEST_MEMBER)
        manifest = read_json_bytes(raw, what=MANIFEST_MEMBER)
        report.manifest = manifest
        assert_valid(manifest, load_schema("voice-package"), what=f"{path.name} 的清单")
        if str(manifest.get("schema")) != VOICE_PACKAGE_SCHEMA:
            report.add_error(f"清单 schema 应为 {VOICE_PACKAGE_SCHEMA}")
        declared = _check_voice_semantics(manifest, report)
        verify_zip_payload(
            path,
            {
                f"{PAYLOAD_DIR}/{name}": (int(item["size"]), str(item["sha256"]))
                for name, item in declared.items()
            },
            allowed_extra=(MANIFEST_MEMBER,),
        )
        if deep:
            _deep_check_voice_package(path, manifest, report)
        report.stats = {
            "voice_id": str((manifest.get("voice") or {}).get("id", "")),
            "files": len(manifest.get("files") or []),
            "bytes": sum(int(item.get("size", 0)) for item in manifest.get("files", []) if isinstance(item, dict)),
            "package_bytes": path.stat().st_size,
            "package_sha256": sha256_file(path),
        }
        report.stats["bytes_human"] = human_bytes(int(report.stats["bytes"]))
    except PackageError as exc:
        report.add_error(str(exc))
    except Exception as exc:                            # noqa: BLE001 - 报告式失败
        report.add_error(f"未预期错误：{type(exc).__name__}: {exc}")
    return report


# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #
def _installed_audio_rel(voice_id: str, payload_path: str) -> str:
    return f"{INSTALL_AUDIO_DIR}/{voice_id}/{Path(payload_path).name}"


def _installed_weight_rel(voice_id: str, payload_path: str) -> str:
    return f"{INSTALL_WEIGHTS_DIR}/{voice_id}/{Path(payload_path).name}"


def install_voice_package(
    package: str | Path,
    *,
    app_root: str | Path | None = None,
    voices_file: str | Path | None = None,
    force: bool = False,
    set_default: bool = False,
    dry_run: bool = False,
    verify: bool = True,
    log: LogFn = None,
) -> dict[str, Any]:
    """把语音包装进项目：音频/权重落盘 + 合并 voices.json（写前备份）。"""
    say = log or (lambda _msg: None)
    path = Path(package)
    root = Path(app_root) if app_root is not None else _default_app_root()
    if verify:
        report = verify_voice_package(path)
        report.raise_if_bad(what=f"语音包 {path.name}")
        manifest = report.manifest or {}
        warnings = list(report.warnings)
    else:
        raw = zip_read_bytes(path, MANIFEST_MEMBER)
        manifest = read_json_bytes(raw, what=MANIFEST_MEMBER)
        assert_valid(manifest, load_schema("voice-package"), what=f"{path.name} 的清单")
        warnings = []
    voice = manifest.get("voice") or {}
    voice_id = str(voice.get("id") or "")
    if not voice_id:
        raise PackageError("清单 voice.id 为空")
    voices_path = _resolve_under(root, str(voices_file or DEFAULT_VOICES_FILE))

    plan: list[tuple[str, Path, int, str]] = []
    targets: dict[str, Path] = {}
    for item in manifest.get("files", []):
        payload = str(item["path"])
        if payload.startswith("audio/"):
            target = root / _installed_audio_rel(voice_id, payload)
        elif payload.startswith("weights/"):
            target = root / _installed_weight_rel(voice_id, payload)
        else:                                          # pragma: no cover - verify 已挡
            raise PackageError(f"载荷路径非法：{payload!r}")
        plan.append((f"{PAYLOAD_DIR}/{payload}", target, int(item["size"]), str(item["sha256"])))
        targets[payload] = target

    def installed_rel(payload: str | None) -> str:
        if not payload:
            return ""
        return targets[payload].relative_to(root).as_posix()

    entry: dict[str, Any] = {
        "label": str(voice.get("label") or voice_id),
        "character": str(voice.get("character") or voice_id),
        "api_base": str(voice.get("api_base") or "http://127.0.0.1:9880"),
        "timeout_s": float(voice.get("timeout_s") or 120),
        "gpt_weights": installed_rel(voice.get("gpt_weights")),
        "sovits_weights": installed_rel(voice.get("sovits_weights")),
        "ref_audio": installed_rel(voice.get("ref_audio")),
        "ref_audio_candidates": [
            installed_rel(candidate) for candidate in voice.get("ref_audio_candidates") or []
        ],
        "prompt_text": str(voice.get("prompt_text") or ""),
        "prompt_lang": str(voice.get("prompt_lang") or "ja"),
        "text_lang": str(voice.get("text_lang") or "ja"),
        "params": dict(voice.get("params") or {}),
    }
    if not entry["gpt_weights"] or not entry["sovits_weights"]:
        warnings.append("包内没有权重：gpt_weights/sovits_weights 留空，安装后需自行补齐")

    existing: dict[str, Any] = {}
    existing_entry: dict[str, Any] | None = None
    if voices_path.is_file():
        try:
            existing = read_json(voices_path, what="voices.json")
        except PackageError:
            raise
        if not isinstance(existing, dict):
            raise PackageError(f"{voices_path} 不是 JSON 对象")
        voices = existing.get("voices")
        if not isinstance(voices, dict):
            raise PackageError(f"{voices_path} 缺 voices 段")
        existing_entry = voices.get(voice_id)
        if isinstance(existing_entry, dict) and not force and existing_entry != entry:
            diff_keys = sorted(
                key
                for key in set(existing_entry) | set(entry)
                if existing_entry.get(key) != entry.get(key)
            )
            raise PackageError(
                f"voices.json 里已有音色 {voice_id!r} 且内容不同（字段：{diff_keys}）。\n"
                "  确认要覆盖请加 --force（会先备份 voices.json）"
            )

    actions = [f"复制 {payload} → {target}" for payload, target, _size, _sha in plan]
    actions.append(("覆盖" if existing_entry else "写入") + f" {voices_path} 的音色 {voice_id!r}")
    if set_default or not isinstance(existing.get("default_voice"), str) or not existing.get("default_voice"):
        actions.append(f"default_voice = {voice_id!r}")
    result: dict[str, Any] = {
        "voice_id": voice_id,
        "app_root": str(root),
        "voices_file": str(voices_path),
        "plan": actions,
        "warnings": warnings,
    }
    if dry_run:
        result["dry_run"] = True
        return result

    for payload, target, size, sha in plan:
        target.parent.mkdir(parents=True, exist_ok=True)
    extract_zip_payload(path, plan)

    new_data: dict[str, Any] = dict(existing) if existing else {}
    new_voices = dict(new_data.get("voices") or {})
    new_voices[voice_id] = entry
    new_data["voices"] = new_voices
    if set_default or not new_data.get("default_voice"):
        new_data["default_voice"] = voice_id
    new_data.setdefault("_说明", "TTS 音色注册表（由 tools/pack.py voice install 维护；含本机路径，已 gitignore）")

    backup = None
    if voices_path.is_file():
        backup_dir = root / "_data" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = utc_now_iso().replace(":", "")
        backup = backup_dir / f"voices-{stamp}-{os.getpid()}-{time.time_ns() % 1_000_000}.json"
        shutil.copy2(voices_path, backup)
        say(f"[install] 已备份 voices.json → {backup}")
    write_json_atomic(voices_path, new_data)
    say(f"[install] 已安装音色 {voice_id!r} → {voices_path}")

    audit = audit_installed_voice(
        root, voices_file=voices_path.resolve(), voice_id=voice_id
    )
    warnings.extend(audit.warnings)
    if not audit.ok:
        result["audit_errors"] = list(audit.errors)
    result.update(
        {
            "installed": [str(target) for _p, target, _s, _sh in plan],
            "voices_file": str(voices_path),
            "backup": str(backup) if backup else "",
            "entry": entry,
            "audit_errors": list(audit.errors),
        }
    )
    return result


def audit_installed_voice(
    app_root: str | Path | None = None,
    *,
    voices_file: str | Path | None = None,
    voice_id: str | None = None,
) -> VerifyReport:
    """安装后自检：voices.json 可解析、音色条目路径文件真实存在。"""
    root = Path(app_root) if app_root is not None else _default_app_root()
    path = _resolve_under(root, str(voices_file or DEFAULT_VOICES_FILE))
    report = VerifyReport(kind="voice-installed", target=str(path))
    try:
        data = read_json(path, what="voices.json")
    except PackageError as exc:
        report.add_error(str(exc))
        return report
    if not isinstance(data, dict) or not isinstance(data.get("voices"), dict):
        report.add_error("voices.json 缺 voices 段")
        return report
    voices = data["voices"]
    chosen = str(voice_id or data.get("default_voice") or "")
    if chosen not in voices:
        report.add_error(f"voices.json 里没有音色 {chosen!r}")
        return report
    raw = voices[chosen]
    if not isinstance(raw, dict):
        report.add_error(f"voices.json[{chosen}] 不是对象")
        return report
    for key in ("ref_audio", "gpt_weights", "sovits_weights"):
        value = raw.get(key)
        if not value:
            if key != "ref_audio":
                report.add_warning(f"音色 {chosen!r} 的 {key} 为空（语音服务会报权重未设）")
            else:
                report.add_error(f"音色 {chosen!r} 的 ref_audio 为空")
            continue
        resolved = _resolve_under(root, str(value))
        if not resolved.is_file():
            report.add_error(f"音色 {chosen!r} 的 {key} 文件不存在：{resolved}")
    for candidate in raw.get("ref_audio_candidates") or []:
        if not _resolve_under(root, str(candidate)).is_file():
            report.add_warning(f"候选参考音频不存在：{candidate}")
    report.stats = {"voice_id": chosen, "voices": len(voices)}
    return report
