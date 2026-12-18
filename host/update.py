"""MashiroPet 显式检查更新 / 安全升级（便携版）。

设计原则
--------
* **显式**：只在用户点「检查更新」时访问 GitHub，不后台轮询、不静默替换；
* **可追溯**：下载/校验/解压/迁移每一步写 `_data/update/update-<ts>.json`，失败保留 staging；
* **不碰旧模型包**：迁移只搬配置/聊天数据/语音包/ASR/日志缓存，**不搬 resources/models_patched**；
* **不原地覆盖**：新版本解压到旧目录旁边的 `MashiroPet-<ver>-win64-portable/`，旧目录原样保留可回滚。

对外 API：
    check_update(app_root) -> dict
    apply_update(app_root, info, progress=None) -> dict
    launch_new_version(target) -> subprocess.Popen
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

REPO = "mashirok015-eng/MashiroPet"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET_PREFIX = "MashiroPet-"
ASSET_SUFFIX = "-win64-portable.zip"
SUMS_NAME = "SHA256SUMS.txt"
USER_AGENT = "MashiroPet-updater/1.0"
CHUNK = 1024 * 256

ProgressFn = Callable[[str, int, int], None] | None

#: 迁移白名单：只搬用户数据，**不含旧模型包**（旧版可能少素材，必须用新版模型包）。
MIGRATION_ITEMS: tuple[tuple[str, str], ...] = (
    ("config.json", "file"),
    ("API-KEY.txt", "file"),
    ("asr-enabled.txt", "file"),
    ("gsv-dir.txt", "file"),
    ("irodori-v5-paths.json", "file"),
    ("data", "dir"),
    ("_data", "dir"),
    ("resources/tts/voices.json", "file"),
    ("resources/tts/models", "dir"),
    ("resources/audio_reference", "dir"),
    ("resources/asr", "dir"),
)

#: `_data` 下不迁移的目录（避免把上一轮的 update staging 再搬进去）。
SKIP_DATA_NAMES = {"update"}


class UpdateError(RuntimeError):
    """可展示给用户的更新失败原因。"""


def parse_version(text: str) -> tuple[int, int, int, str]:
    raw = str(text or "").strip().lstrip("vV")
    core, _, suffix = raw.partition("-")
    nums: list[int] = []
    for part in core.split(".")[:3]:
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits or 0))
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2], suffix


def version_key(text: str) -> tuple[int, int, int]:
    a, b, c, _ = parse_version(text)
    return a, b, c


def is_newer(latest: str, current: str) -> bool:
    return version_key(latest) > version_key(current)


def current_version(app_root: Path | str) -> str:
    root = Path(app_root)
    vf = root / "VERSION"
    if vf.is_file():
        text = vf.read_text(encoding="utf-8-sig", errors="replace").strip()
        if text:
            return text.lstrip("vV")
    try:
        from shared.version import __version__ as ver       # noqa: PLC0415
        return str(ver).lstrip("vV")
    except Exception:                                       # noqa: BLE001
        return "0.0.0"


def _urlopen(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json, */*",
    })
    return urllib.request.urlopen(req, timeout=timeout)


def _fetch_json(url: str, timeout: float) -> dict[str, Any]:
    try:
        with _urlopen(url, timeout) as resp:
            raw = resp.read()
    except Exception as exc:                                # noqa: BLE001
        raise UpdateError(f"访问 GitHub 失败：{exc}") from exc
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:                                # noqa: BLE001
        raise UpdateError(f"GitHub 返回不是 JSON：{exc}") from exc


def _select_assets(release: dict[str, Any]) -> tuple[dict[str, Any], str]:
    assets = release.get("assets") or []
    portable = None
    sums_url = ""
    for asset in assets:
        name = str(asset.get("name") or "")
        if name.startswith(ASSET_PREFIX) and name.endswith(ASSET_SUFFIX):
            portable = asset
        elif name == SUMS_NAME:
            sums_url = str(asset.get("browser_download_url") or "")
    if portable is None:
        raise UpdateError("最新 Release 里没有便携版 zip（MashiroPet-*-win64-portable.zip）")
    if not sums_url:
        raise UpdateError(f"最新 Release 里没有 {SUMS_NAME}，无法校验下载完整性")
    return portable, sums_url


def check_update(app_root: Path | str | None = None, timeout: float = 20.0) -> dict[str, Any]:
    """查询 GitHub 最新 Release；不下载。返回 dict（ok/error/current/latest/is_newer/asset）。"""
    root = Path(app_root) if app_root is not None else Path.cwd()
    current = current_version(root)
    try:
        release = _fetch_json(API_LATEST, timeout)
        tag = str(release.get("tag_name") or "")
        latest = tag.lstrip("vV")
        portable, sums_url = _select_assets(release)
        try:
            digest = str((portable or {}).get("digest") or "")
        except Exception:                                  # noqa: BLE001
            digest = ""
        info = {
            "ok": True,
            "error": "",
            "current": current,
            "tag": tag,
            "latest": latest,
            "is_newer": is_newer(latest, current),
            "name": str(release.get("name") or tag),
            "notes": str(release.get("body") or ""),
            "published_at": str(release.get("published_at") or ""),
            "html_url": str(release.get("html_url") or ""),
            "portable": {
                "name": str(portable.get("name") or ""),
                "url": str(portable.get("browser_download_url") or ""),
                "size": int(portable.get("size") or 0),
                "digest": digest,
            },
            "sums_url": sums_url,
        }
        return info
    except UpdateError as exc:
        return {"ok": False, "error": str(exc), "current": current,
                "latest": "", "is_newer": False, "portable": {}, "sums_url": ""}
    except Exception as exc:                                # noqa: BLE001
        return {"ok": False, "error": f"检查更新异常：{exc}", "current": current,
                "latest": "", "is_newer": False, "portable": {}, "sums_url": ""}


def _download(url: str, dest: Path, progress: ProgressFn = None,
              timeout: float = 60.0) -> tuple[int, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        with _urlopen(url, timeout) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                fh.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress("download", done, total)
        part.replace(dest)
        return done, digest.hexdigest()
    except Exception as exc:                                # noqa: BLE001
        part.unlink(missing_ok=True)
        raise UpdateError(f"下载失败：{exc}") from exc


def _parse_sums(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 64:
            out[parts[-1].lstrip("*")] = parts[0].lower()
    return out


def _safe_extract(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            p = PurePosixPath(name)
            if not name or p.is_absolute() or ".." in p.parts:
                raise UpdateError(f"zip 含不安全路径：{name!r}")
            target = dest.joinpath(*p.parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _find_app_root(staging: Path) -> Path:
    if (staging / "MashiroPet.exe").is_file():
        return staging
    for child in sorted(staging.iterdir()):
        if child.is_dir() and (child / "MashiroPet.exe").is_file():
            return child
    raise UpdateError("解压后找不到 MashiroPet.exe（zip 结构异常）")


def _unique_target(parent: Path, latest: str) -> Path:
    base = parent / f"MashiroPet-{latest}-win64-portable"
    if not base.exists():
        return base
    for i in range(2, 100):
        cand = parent / f"MashiroPet-{latest}-win64-portable-{i}"
        if not cand.exists():
            return cand
    raise UpdateError("目标目录已存在过多，无法创建新版本目录")


def _count_tree(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    if path.is_file():
        return 1, path.stat().st_size
    for p in path.rglob("*"):
        if p.is_file():
            files += 1
            total += p.stat().st_size
    return files, total


def _merge_copy(src: Path, dst: Path, *, skip_names: Iterable[str] = ()) -> tuple[int, int]:
    """把 src 合并到 dst；返回 (文件数, 字节数)。不删 dst 已有文件。"""
    skip = set(skip_names)
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return 1, dst.stat().st_size
    if not src.is_dir():
        raise UpdateError(f"源不存在：{src}")
    files = 0
    total = 0
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.iterdir()):
        if item.name in skip:
            continue
        target = dst / item.name
        if item.is_dir():
            f, b = _merge_copy(item, target, skip_names=skip)
            files += f
            total += b
        else:
            shutil.copy2(item, target)
            files += 1
            total += target.stat().st_size
    return files, total


def _write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def migrate_data(old_root: Path, new_root: Path, report: dict[str, Any]) -> dict[str, Any]:
    """按白名单把旧数据合并进新目录；每项写进 report['steps']，失败可追溯。"""
    steps: list[dict[str, Any]] = []
    errors: list[str] = []
    for rel, kind in MIGRATION_ITEMS:
        src = old_root / rel
        dst = new_root / rel
        step: dict[str, Any] = {"item": rel, "kind": kind, "status": "skipped",
                                "files": 0, "bytes": 0, "error": ""}
        if not src.exists():
            steps.append(step)
            continue
        try:
            if kind == "file":
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                step.update(status="copied", files=1, bytes=dst.stat().st_size)
            else:
                skip = SKIP_DATA_NAMES if rel == "_data" else ()
                f, b = _merge_copy(src, dst, skip_names=skip)
                step.update(status="copied", files=f, bytes=b)
        except Exception as exc:                            # noqa: BLE001
            step.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            errors.append(f"{rel}: {step['error']}")
        steps.append(step)
    report["errors"] = errors
    report.setdefault("steps", []).extend(steps)
    report["skipped_items"] = ["resources/models_patched（按要求不迁移旧模型包）"]
    return report


def apply_update(app_root: Path | str, info: dict[str, Any],
                 progress: ProgressFn = None) -> dict[str, Any]:
    """下载/校验/解压/迁移；返回 {ok,target,report_path,error,steps}。"""
    old_root = Path(app_root).resolve()
    result: dict[str, Any] = {
        "ok": False, "target": "", "report_path": "", "error": "",
        "version": str(info.get("latest") or ""), "steps": [],
    }
    ts = time.strftime("%Y%m%d-%H%M%S")
    update_dir = old_root / "_data" / "update"
    update_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": "mashiropet.update/v1",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "old_root": str(old_root),
        "new_root": "",
        "current": str(info.get("current") or current_version(old_root)),
        "latest": str(info.get("latest") or ""),
        "tag": str(info.get("tag") or ""),
        "asset": str((info.get("portable") or {}).get("name") or ""),
        "asset_url": str((info.get("portable") or {}).get("url") or ""),
        "asset_sha256": "",
        "ok": False,
        "error": "",
        "steps": [],
        "errors": [],
    }
    staging = update_dir / f"staging-{ts}"
    try:
        if not info.get("ok"):
            raise UpdateError(str(info.get("error") or "检查更新没有成功"))
        if not info.get("is_newer"):
            raise UpdateError("当前已是最新版本")
        portable = info.get("portable") or {}
        url = str(portable.get("url") or "")
        name = str(portable.get("name") or "")
        if not url or not name:
            raise UpdateError("Release 资产信息不完整")
        if progress:
            progress("download_start", 0, int(portable.get("size") or 0))
        zip_path = update_dir / name
        n, actual = _download(url, zip_path, progress)
        report["downloaded_bytes"] = n
        report["steps"].append({"item": "download", "status": "ok", "bytes": n})
        # checksum：优先 SHA256SUMS.txt，其次 GitHub asset digest
        sums_text = ""
        try:
            with _urlopen(str(info.get("sums_url")), 30) as resp:
                sums_text = resp.read().decode("utf-8-sig", errors="replace")
            sums = _parse_sums(sums_text)
            want = sums.get(name, "")
        except Exception as exc:                            # noqa: BLE001
            want = ""
            report["sums_error"] = f"{type(exc).__name__}: {exc}"
        digest = str(portable.get("digest") or "")
        if digest.lower().startswith("sha256:"):
            want = digest.split(":", 1)[1].strip().lower() or want
        if not want:
            raise UpdateError("没有拿到 SHA256（Release 缺 SHA256SUMS.txt 或 digest）")
        if want.lower() != actual.lower():
            raise UpdateError(f"SHA256 校验失败：期望 {want}，实际 {actual}")
        report["asset_sha256"] = actual
        report["steps"].append({"item": "checksum", "status": "ok", "sha256": actual})
        if progress:
            progress("extract_start", 0, 0)
        if staging.exists():
            shutil.rmtree(staging)
        _safe_extract(zip_path, staging)
        app_dir = _find_app_root(staging)
        target = _unique_target(old_root.parent, str(info.get("latest") or "new"))
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(app_dir, target)
        report["new_root"] = str(target)
        report["steps"].append({"item": "extract", "status": "ok", "target": str(target)})
        # 以 Release 版本号为准（防止包内 VERSION 过期/本地测试包）
        (target / "VERSION").write_text(str(info.get("latest") or "") + "\n", encoding="utf-8")
        if progress:
            progress("migrate_start", 0, 0)
        migrate_data(old_root, target, report)
        if report.get("errors"):
            raise UpdateError("部分数据迁移失败，详见报告：" + "; ".join(report["errors"][:3]))
        report["ok"] = True
        report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        result.update(ok=True, target=str(target), version=str(info.get("latest") or ""),
                      steps=report.get("steps") or [])
        # 成功后清掉本次下载/解压临时文件（失败才保留现场）
        with suppress(Exception):
            shutil.rmtree(staging)
        with suppress(Exception):
            zip_path.unlink()
    except Exception as exc:                                # noqa: BLE001
        report["error"] = str(exc)
        result["error"] = str(exc)
    finally:
        report_path = update_dir / f"update-{ts}.json"
        _write_report(report_path, report)
        result["report_path"] = str(report_path)
        result["steps"] = report.get("steps") or []
        # 同时写到旧目录（已有 update_dir）与目标目录，便于回看
        target_s = report.get("new_root") or ""
        if target_s:
            try:
                _write_report(Path(target_s) / "_data" / "update" / f"update-{ts}.json", report)
            except Exception:                              # noqa: BLE001
                pass
    return result


def launch_new_version(target: Path | str) -> subprocess.Popen:
    """启动新目录的 MashiroPet.exe（不等待）。"""
    exe = Path(target) / "MashiroPet.exe"
    if not exe.is_file():
        raise UpdateError(f"新版本缺少 exe：{exe}")
    return subprocess.Popen([str(exe)], cwd=str(target), close_fds=True)


def launch_new_after_exit(target: Path | str, parent_pid: int) -> subprocess.Popen:
    """等当前进程退出后再启动新版本（避免单实例互斥把新版挡回去）。

    用 PowerShell 做「Wait-Process → Start-Process」；失败由 UI 提示手动打开。
    """
    target_p = Path(target).resolve()
    exe = target_p / "MashiroPet.exe"
    if not exe.is_file():
        raise UpdateError(f"新版本缺少 exe：{exe}")
    quote = str(target_p).replace("'", "''")
    exe_q = str(exe).replace("'", "''")
    script = (
        f"Wait-Process -Id {int(parent_pid)} -Timeout 40 -ErrorAction SilentlyContinue; "
        f"Start-Sleep -Milliseconds 600; "
        f"Start-Process -FilePath '{exe_q}' -WorkingDirectory '{quote}'"
    )
    return subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        close_fds=True,
    )
