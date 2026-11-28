# -*- coding: utf-8 -*-
"""打包工具测试夹具（供 ``tests/test_pack_*.py`` 共用）。

为什么不用 ``tempfile``：DSH workspace-write 沙箱里系统临时目录（0o700）同进程也写不进，
仓库既有测试已记录这个环境债。这里把临时目录建在 ``_data/test-pack/``（已 gitignore）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = APP_ROOT / "_data" / "test-pack"
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

ZIP_FIXED_DATE = (1980, 1, 1, 0, 0, 0)


# --------------------------------------------------------------------------- #
# 临时目录 / 基础 IO
# --------------------------------------------------------------------------- #
class TempDir:
    def __init__(self, name: str = "case"):
        DATA_ROOT.mkdir(parents=True, exist_ok=True)
        self.path = DATA_ROOT / f"{name}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.path.mkdir(parents=True, exist_ok=False)

    def __enter__(self) -> Path:
        return self.path

    def __exit__(self, *_exc: Any) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


# --------------------------------------------------------------------------- #
# 模型夹具
# --------------------------------------------------------------------------- #
def _costume_files(costume_dir: Path, *, cubism3: bool) -> None:
    (costume_dir / "data" / "textures").mkdir(parents=True, exist_ok=True)
    (costume_dir / "motions").mkdir(exist_ok=True)
    (costume_dir / "expressions").mkdir(exist_ok=True)
    (costume_dir / "data" / "model.moc").write_bytes(b"MOC2" + bytes(range(64)))
    (costume_dir / "data" / "textures" / "tex.png").write_bytes(
        b"\x89PNG\r\n\x1a\n" + b"0" * 120
    )
    (costume_dir / "motions" / "idle01.mtn").write_text("$fps=30\nidle\n", encoding="utf-8")
    (costume_dir / "expressions" / "smile01.exp.json").write_text("{}", encoding="utf-8")
    if cubism3:
        entry = {
            "Version": 3,
            "FileReferences": {
                "Moc": "data/model.moc",
                "Textures": ["data/textures/tex.png"],
                "Motions": {"Idle": [{"File": "motions/idle01.mtn"}]},
                "Expressions": [{"Name": "smile01", "File": "expressions/smile01.exp.json"}],
            },
        }
        write_json(costume_dir / f"{costume_dir.name}.model3.json", entry)
    else:
        entry = {
            "model": "data/model.moc",
            "textures": ["data/textures/tex.png"],
            "motions": {"idle": [{"file": "motions/idle01.mtn"}]},
            "expressions": [{"name": "smile01", "file": "expressions/smile01.exp.json"}],
        }
        write_json(costume_dir / "model.json", entry)


def make_model_tree(
    root: Path,
    *,
    character: str = "mashiro",
    costumes: tuple[str, ...] = ("casual", "winter"),
    cubism3: bool = False,
) -> Path:
    """造 ``<root>/models_patched/<character>/<costume>/``，返回 models_dir。"""
    models_dir = root / "models_patched"
    for costume in costumes:
        _costume_files(models_dir / character / costume, cubism3=cubism3)
    return models_dir


def make_model_source_with_missing_ref(root: Path) -> Path:
    """故意引用不存在的 moc（用于测试"包内哈希自洽但深检失败"）。"""
    costume_dir = root / "models" / "mashiro" / "casual"
    costume_dir.mkdir(parents=True)
    write_json(
        costume_dir / "model.json",
        {"model": "data/does_not_exist.moc", "textures": []},
    )
    return root / "models" / "mashiro"


def _aggregate(entries: list[tuple[str, int, str]]) -> str:
    lines = sorted(f"{rel}\0{size}\0{sha}" for rel, size, sha in entries)
    return sha256_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def manifest_from_tree(
    character_dir: Path,
    *,
    character: str,
    package_id: str,
    version: str = "1.0.0",
    created_at: str = "2026-11-28T00:00:00Z",
) -> dict[str, Any]:
    """手工构造清单（不做引用校验；用于深检/篡改用例）。"""
    files: list[dict[str, Any]] = []
    costumes: list[dict[str, Any]] = []
    for costume_dir in sorted((p for p in character_dir.iterdir() if p.is_dir()), key=lambda p: p.name):
        rel_files = sorted(
            (path.relative_to(costume_dir).as_posix(), path)
            for path in costume_dir.rglob("*")
            if path.is_file()
        )
        if not rel_files:
            continue
        entry = "model.json" if (costume_dir / "model.json").is_file() else sorted(
            name for name, _ in rel_files if name.endswith(".model3.json")
        )[0]
        costume_files = []
        for rel, path in rel_files:
            data = path.read_bytes()
            files.append(
                {"path": f"{costume_dir.name}/{rel}", "size": len(data), "sha256": sha256_bytes(data)}
            )
            costume_files.append((rel, len(data), sha256_bytes(data)))
        costumes.append(
            {
                "name": costume_dir.name,
                "entry": entry,
                "files": len(costume_files),
                "bytes": sum(item[1] for item in costume_files),
                "sha256": _aggregate(costume_files),
            }
        )
    return {
        "schema": "mashiropet.model-package/v1",
        "id": package_id,
        "version": version,
        "character": character,
        "format": "cubism2",
        "created_at": created_at,
        "generator": "test-fixture",
        "costumes": costumes,
        "files": sorted(files, key=lambda item: item["path"]),
        "total_files": len(files),
        "total_bytes": sum(item["size"] for item in files),
    }


# --------------------------------------------------------------------------- #
# 语音夹具
# --------------------------------------------------------------------------- #
def make_mp3(path: Path, size: int = 400) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3" + b"\x00" * max(16, size))
    return path


def make_wav(path: Path, size: int = 400) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"RIFF" + (size - 8).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * max(16, size - 16)
    path.write_bytes(data)
    return path


def make_voice_app(
    root: Path,
    *,
    voice_id: str = "mashiro",
    with_weights: bool = False,
) -> tuple[Path, Path]:
    """造一个最小项目根：voices.json + 参考音频（+ 可选权重）。返回 (app_root, voices_path)。"""
    audio_dir = root / "resources" / "audio_reference"
    make_mp3(audio_dir / "ref1.mp3")
    make_mp3(audio_dir / "ref2.mp3", size=300)
    weights_dir = root / "weights"
    gpt = sovits = ""
    if with_weights:
        gpt = str(weights_dir / "voice.ckpt")
        sovits = str(weights_dir / "voice.pth")
        weights_dir.mkdir(parents=True)
        (weights_dir / "voice.ckpt").write_bytes(b"CKPT" + b"\x00" * 512)
        (weights_dir / "voice.pth").write_bytes(b"PTH" + b"\x00" * 512)
    voices = {
        "default_voice": voice_id,
        "voices": {
            voice_id: {
                "label": "仓田真白（测试）",
                "character": "mashiro",
                "api_base": "http://127.0.0.1:9880",
                "timeout_s": 120,
                "gpt_weights": gpt,
                "sovits_weights": sovits,
                "ref_audio": "resources/audio_reference/ref1.mp3",
                "ref_audio_candidates": ["resources/audio_reference/ref2.mp3"],
                "prompt_text": "テスト用のリファレンス音声です。",
                "prompt_lang": "ja",
                "text_lang": "ja",
                "params": {
                    "top_k": 5,
                    "top_p": 1.0,
                    "temperature": 1.0,
                    "text_split_method": "cut3",
                },
            },
            "other": {
                "label": "另一个音色（不应被改动）",
                "ref_audio": "resources/audio_reference/ref1.mp3",
                "prompt_text": "x",
                "prompt_lang": "ja",
                "text_lang": "ja",
            },
        },
    }
    voices_path = root / "resources" / "tts" / "voices.json"
    write_json(voices_path, voices)
    return root, voices_path


# --------------------------------------------------------------------------- #
# ZIP 篡改工具
# --------------------------------------------------------------------------- #
def _zip_members(package: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(package) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def _write_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=ZIP_FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, members[name])


def rewrite_zip_raw(
    package: Path,
    out: Path,
    *,
    extra: dict[str, bytes] | None = None,
    drop: tuple[str, ...] = (),
) -> Path:
    """原样改包（不更新清单哈希）：加额外成员 / 删成员。"""
    members = _zip_members(package)
    for name in drop:
        members.pop(name, None)
    for name, data in (extra or {}).items():
        members[name] = data
    _write_zip(out, members)
    return out


def repack_zip_edit_payload(
    package: Path,
    out: Path,
    *,
    replace: dict[str, bytes],
    work_dir: Path,
) -> Path:
    """替换 payload 成员并**正确重算清单**（用于深检用例：容器哈希自洽，但模型引用缺失）。"""
    from tools.packaging.archive import build_zip_from_paths

    members = _zip_members(package)
    manifest = json.loads(members["package.json"].decode("utf-8"))
    payload_dir = work_dir / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    for item in manifest["files"]:
        rel = item["path"]
        data = replace.get(rel, members[f"payload/{rel}"])
        target = payload_dir.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    # 重算 files / costumes / totals
    recalculated = []
    for item in manifest["files"]:
        target = payload_dir.joinpath(*item["path"].split("/"))
        data = target.read_bytes()
        recalculated.append(
            {"path": item["path"], "size": len(data), "sha256": sha256_bytes(data)}
        )
    manifest["files"] = recalculated
    for costume in manifest["costumes"]:
        prefix = costume["name"] + "/"
        rel_entries = [
            (item["path"][len(prefix):], item["size"], item["sha256"])
            for item in recalculated
            if item["path"].startswith(prefix)
        ]
        costume["files"] = len(rel_entries)
        costume["bytes"] = sum(item[1] for item in rel_entries)
        costume["sha256"] = _aggregate(rel_entries)
    manifest["total_files"] = len(recalculated)
    manifest["total_bytes"] = sum(item["size"] for item in recalculated)
    entries = [
        (f"payload/{item['path']}", payload_dir.joinpath(*item["path"].split("/")))
        for item in manifest["files"]
    ]
    return build_zip_from_paths(
        out,
        entries,
        manifest_name="package.json",
        manifest_bytes=(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
