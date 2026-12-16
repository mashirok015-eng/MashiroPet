# -*- coding: utf-8 -*-
"""7.3 批量可播性抽样工具：校验 74 套模型清单并抽样 10 个真实动作（支持 manifest / live）。

背景与口径
----------
* 对应 `docs/九维评测-现状与改进计划.md` P2-2（7.3「每套抽 10 动作实跑」）与 D7 资产盘点；
* 复用 `pet.modelinfo`（`list_costumes` / `load_manifest`）、`pet.naming` 与
  `tools.packaging.models` 的清单引用解析，保证抽样口径与运行时完全一致；
* 严禁弹窗：``--mode live`` 默认向 `pet/main.py` 传入 ``--hidden``（移出屏幕 + opacity=0，
  保留真实 Qt/GL 渲染链路），或显式传 ``--no-gui`` 走无 Qt/GL 桩渲染；绝不弹出可见窗口；
* 结构化报告默认写到 ``_data/playability.json``，包含通过/失败、耗时、动作覆盖率，以及已知
  残余风险标注（如 ``live_event_242_ur`` 在个别显卡上的原生渲染层崩溃风险）。

用法（仓库根目录，使用项目 `.venv`）::

    .venv\\Scripts\\python.exe -X utf8 tools\\playability_sweep.py
    .venv\\Scripts\\python.exe -X utf8 tools\\playability_sweep.py --mode manifest --motions 10
    .venv\\Scripts\\python.exe -X utf8 tools\\playability_sweep.py --mode live --limit 3
    .venv\\Scripts\\python.exe -X utf8 tools\\playability_sweep.py --mode live --costumes casual,live_event_242_ur
"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import contextlib
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pet.modelinfo import ModelManifest, list_costumes, load_manifest  # noqa: E402
from pet.naming import is_expression_name, is_idle_motion            # noqa: E402
from shared import contracts                                         # noqa: E402
from shared.bus import BusServer, bus_token                          # noqa: E402
from shared.contracts import Envelope, Msg                           # noqa: E402
from tools.packaging.jsonio import PackageError, write_json_atomic   # noqa: E402
from tools.packaging.models import _normalize_ref, _parse_model_entry  # noqa: E402

SCHEMA = "mashiropet.playability-sweep/v1"
GENERATOR = "MashiroPet/tools/playability_sweep.py"
DEFAULT_MODELS_DIR = "resources/models_patched"
DEFAULT_CHARACTER = "mashiro"
DEFAULT_OUT = "_data/playability.json"
DEFAULT_MOTIONS = 10
DEFAULT_SEED = 42
MOC3_SUFFIX = ".model3.json"
_HTML_PREFIXES = ("<!doctype html", "<html")

#: 已知残余风险登记（不在本工具中跳过，而是显式标注以便复核与验收追踪）。
KNOWN_RISK_COSTUMES: dict[str, dict[str, str]] = {
    "live_event_242_ur": {
        "level": "native_crash_residual",
        "note": (
            "个别显卡上原生渲染层崩溃仍有残余风险；"
            "已由 host._pet_watchdog + _data/pet_costume_guard.json 回退兜底（HANDOFF §3/§9）"
        ),
    },
}


class SweepError(RuntimeError):
    """无法启动抽样扫描（模型根目录/角色目录不存在或参数非法）。"""


def _resolve_path(path_like: str | Path) -> Path:
    path = Path(path_like)
    return path if path.is_absolute() else (APP_ROOT / path)


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(APP_ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _entry_path(costume_dir: Path) -> Path | None:
    model_json = costume_dir / "model.json"
    if model_json.is_file():
        return model_json
    candidates = sorted(
        p for p in costume_dir.glob(f"*{MOC3_SUFFIX}")
        if p.is_file() and p.parent == costume_dir
    )
    return candidates[0] if candidates else None


def _looks_like_html(raw: bytes) -> bool:
    head = raw.lstrip(codecs.BOM_UTF8 + b" \t\r\n")[:64].decode("utf-8", errors="ignore").lower()
    return head.startswith(_HTML_PREFIXES)


def _motion_file_map(raw_manifest: dict[str, Any], entry_name: str) -> dict[str, list[str]]:
    """提取 ``{motion_name: [相对文件路径...]}``。"""
    is_moc3 = entry_name.endswith(MOC3_SUFFIX) or "FileReferences" in raw_manifest
    if is_moc3:
        refs = raw_manifest.get("FileReferences")
        motions = refs.get("Motions") if isinstance(refs, dict) else None
        file_key = "File"
    else:
        motions = raw_manifest.get("motions")
        file_key = "file"
    out: dict[str, list[str]] = {}
    if not isinstance(motions, dict):
        return out
    for group, items in motions.items():
        files: list[str] = []
        for item in items or []:
            if isinstance(item, dict) and item.get(file_key):
                files.append(_normalize_ref(item[file_key], what=f"{entry_name} {group}"))
        out[str(group)] = files
    return out


def sample_motions(
    motion_names: tuple[str, ...] | list[str],
    count: int = DEFAULT_MOTIONS,
    *,
    seed: int = DEFAULT_SEED,
    slug: str = "",
) -> list[str]:
    """从动作表里确定性抽样至多 ``count`` 个真实动作（优先非 idle，排除表情名）。"""
    playable = [
        str(name) for name in motion_names
        if str(name).strip() and not is_expression_name(str(name))
    ]
    non_idle = [name for name in playable if not is_idle_motion(name)]
    idle = [name for name in playable if is_idle_motion(name)]

    if count <= 0:
        return non_idle if non_idle else playable

    rng = random.Random(f"{seed}:{slug}")  # noqa: S311 - 非安全用途，用于可复现抽样
    chosen: list[str] = []
    if len(non_idle) <= count:
        chosen.extend(non_idle)
    else:
        chosen.extend(rng.sample(non_idle, count))

    remaining = count - len(chosen)
    if remaining > 0 and idle:
        if len(idle) <= remaining:
            chosen.extend(idle)
        else:
            chosen.extend(rng.sample(idle, remaining))
    return chosen


def _validate_motion_file(path: Path) -> str | None:
    """校验单个动作文件可读、非空、非 HTML 错误页；正常返回 ``None``。"""
    if not path.is_file():
        return f"动作文件不存在：{path.name}"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return f"动作文件读取失败（{path.name}）：{exc}"
    if not raw.strip():
        return f"动作文件为空：{path.name}"
    if _looks_like_html(raw):
        return f"动作文件疑似 HTML 错误页：{path.name}"
    suffix = path.suffix.lower()
    if suffix == ".mtn":
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            return f"动作 .mtn 非法 UTF-8（{path.name}）：{exc}"
        if not any(line.strip() for line in text.splitlines()):
            return f"动作 .mtn 无有效内容：{path.name}"
    elif suffix == ".json":
        try:
            obj = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            return f"动作 JSON 解析失败（{path.name}）：{exc}"
        if not isinstance(obj, dict):
            return f"动作 JSON 不是对象：{path.name}"
    return None


def check_costume_manifest(
    character: str,
    slug: str,
    models_dir: Path,
    *,
    motions_per_costume: int = DEFAULT_MOTIONS,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """静态校验单套模型的清单、引用文件完整性与抽样动作文件。"""
    t0 = time.perf_counter()
    errors: list[str] = []
    warnings: list[str] = []
    known_risk = KNOWN_RISK_COSTUMES.get(slug)

    manifest: ModelManifest | None = None
    try:
        manifest = load_manifest(character, slug, str(models_dir))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"load_manifest 失败：{type(exc).__name__}: {exc}")

    costume_dir = models_dir / character / slug
    entry_path = _entry_path(costume_dir) if costume_dir.is_dir() else None
    raw_manifest: dict[str, Any] = {}
    parsed_entry: dict[str, Any] = {}
    motion_files: dict[str, list[str]] = {}

    if entry_path is None:
        errors.append("缺入口清单（model.json / *.model3.json）")
    else:
        try:
            raw_obj = json.loads(entry_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw_obj, dict):
                raise PackageError(f"{entry_path.name} 不是 JSON 对象")
            raw_manifest = raw_obj
            parsed_entry = _parse_model_entry(raw_manifest, entry_path.name)
            motion_files = _motion_file_map(raw_manifest, entry_path.name)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"入口清单解析失败（{entry_path.name}）：{exc}")

    if parsed_entry and costume_dir.is_dir():
        for rel in parsed_entry.get("required") or ():
            target = costume_dir / rel
            if not target.is_file() or target.stat().st_size <= 0:
                errors.append(f"缺失或空 required 文件：{rel}")
        for rel in parsed_entry.get("optional") or ():
            target = costume_dir / rel
            if not target.is_file():
                warnings.append(f"缺可选文件：{rel}")

    motion_names = list(manifest.motion_names) if manifest else []
    playable = [m for m in motion_names if not is_expression_name(m)]
    sampled = sample_motions(playable, motions_per_costume, seed=seed, slug=slug)
    passed_motions: list[str] = []
    failed_motions: list[dict[str, str]] = []

    if not playable:
        errors.append("模型没有任何可播动作（motion_names 为空）")
    else:
        for motion_name in sampled:
            rels = motion_files.get(motion_name)
            if rels is None:
                # 兜底兼容大小写不敏感匹配
                rels = next(
                    (v for k, v in motion_files.items() if k.lower() == motion_name.lower()),
                    [],
                )
            if not rels:
                reason = "清单未绑定动作文件"
                failed_motions.append({"motion": motion_name, "error": reason})
                errors.append(f"抽样动作 {motion_name}: {reason}")
                continue
            bad_reason = None
            for rel in rels:
                bad_reason = _validate_motion_file(costume_dir / rel)
                if bad_reason:
                    break
            if bad_reason:
                failed_motions.append({"motion": motion_name, "error": bad_reason})
                errors.append(f"抽样动作 {motion_name}: {bad_reason}")
            else:
                passed_motions.append(motion_name)

    if known_risk:
        warnings.append(f"已知风险（{known_risk['level']}）：{known_risk['note']}")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    total_motions = len(motion_names)
    coverage = round(len(passed_motions) / float(len(playable)), 4) if playable else 0.0
    return {
        "slug": slug,
        "ok": len(errors) == 0,
        "mode": "manifest",
        "duration_ms": elapsed_ms,
        "model_path": manifest.model_path if manifest else (str(entry_path) if entry_path else ""),
        "model_format": manifest.model_format if manifest else "",
        "total_motions": total_motions,
        "playable_motions": len(playable),
        "expression_count": len(manifest.expression_names) if manifest else 0,
        "sampled_motions": sampled,
        "passed_motions": passed_motions,
        "failed_motions": failed_motions,
        "motion_coverage_ratio": coverage,
        "known_risk": known_risk,
        "errors": errors,
        "warnings": warnings,
    }


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=15,
            )
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            proc.kill()


def _build_live_pet_command(
    *,
    port: int,
    token: str,
    character: str,
    slug: str,
    models_dir: Path,
    max_seconds: float,
    no_gui: bool,
) -> list[str]:
    """构造严格不弹窗的 `pet/main.py` 启动命令（`--no-gui` 或 `--hidden`）。"""
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(APP_ROOT / "pet" / "main.py"),
        "--port",
        str(port),
        "--token",
        str(token),
        "--character",
        str(character),
        "--costume",
        str(slug),
        "--models-dir",
        str(models_dir),
        "--peer",
        f"pet-sweep-{slug}",
        "--seconds",
        f"{max_seconds:.1f}",
    ]
    if no_gui:
        cmd.append("--no-gui")
    else:
        # 硬纪律：live 模式严禁弹出可见窗口，必须带 --hidden（D-024）
        cmd.append("--hidden")
    return cmd


async def _run_live_costume_async(
    character: str,
    slug: str,
    models_dir: Path,
    sampled_motions: list[str],
    *,
    no_gui: bool,
    ready_timeout: float,
    motion_timeout: float,
    motion_interval: float,
) -> dict[str, Any]:
    """起临时总线 + 隔离 `pet/main.py` 子进程，对抽样动作逐一发送 `pet.action` 并收 `pet.motion.finished`。"""
    t0 = time.perf_counter()
    token = bus_token("playability-sweep")
    server = BusServer(token=token, host="127.0.0.1", port=0)

    ready_event = asyncio.Event()
    fatal_errors: list[str] = []
    ready_payload: dict[str, Any] = {}
    finished_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    peer_holder: list[str] = []

    def _on_connected(peer: str) -> None:
        peer_holder.append(peer)

    def _on_message(_peer: str, env: Envelope) -> None:
        if env.type == Msg.PET_READY:
            ready_payload.update(env.payload or {})
            ready_event.set()
        elif env.type == Msg.PET_ERROR:
            msg = str((env.payload or {}).get("message") or (env.payload or {}).get("code") or "pet.error")
            if (env.payload or {}).get("fatal"):
                fatal_errors.append(msg)
                ready_event.set()
        elif env.type == Msg.PET_MOTION_FINISHED:
            finished_queue.put_nowait(dict(env.payload or {}))

    server.on_client_connected = _on_connected
    server.on_client_message = _on_message
    port = await server.start()

    max_seconds = max(
        10.0,
        ready_timeout + len(sampled_motions) * (motion_timeout + motion_interval) + 5.0,
    )
    cmd = _build_live_pet_command(
        port=port,
        token=token,
        character=character,
        slug=slug,
        models_dir=models_dir,
        max_seconds=max_seconds,
        no_gui=no_gui,
    )
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUNBUFFERED", "1")

    proc: subprocess.Popen[str] | None = None
    errors: list[str] = []
    passed_motions: list[str] = []
    failed_motions: list[dict[str, str]] = []
    exit_code: int | None = None

    try:
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            cwd=str(APP_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

        # 等待 pet.ready（期间轮询进程是否提前崩溃）
        deadline = time.monotonic() + ready_timeout
        while not ready_event.is_set():
            if proc.poll() is not None:
                errors.append(f"pet 子进程在就绪前退出（exit={proc.returncode}）")
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                errors.append(f"等待 pet.ready 超时（>{ready_timeout:.1f}s）")
                break
            try:
                await asyncio.wait_for(ready_event.wait(), timeout=min(0.2, remaining))
            except asyncio.TimeoutError:
                pass

        if fatal_errors:
            errors.extend(f"pet fatal error: {msg}" for msg in fatal_errors)

        if not errors and sampled_motions:
            target_peer = peer_holder[0] if peer_holder else None
            for motion_name in sampled_motions:
                if proc.poll() is not None:
                    reason = f"子进程在播动作前退出（exit={proc.returncode}）"
                    failed_motions.append({"motion": motion_name, "error": reason})
                    errors.append(f"动作 {motion_name}: {reason}")
                    break
                trace = contracts.new_trace()
                await server.send(
                    contracts.pet_action(
                        character,
                        motion_name,
                        source="playability_sweep",
                        trace=trace,
                    ),
                    peer=target_peer,
                )
                matched = False
                m_deadline = time.monotonic() + motion_timeout
                while time.monotonic() < m_deadline:
                    if proc.poll() is not None:
                        break
                    try:
                        payload = await asyncio.wait_for(
                            finished_queue.get(),
                            timeout=max(0.05, min(0.2, m_deadline - time.monotonic())),
                        )
                    except asyncio.TimeoutError:
                        continue
                    if str(payload.get("tag") or "") == motion_name:
                        resolved = str(payload.get("resolved") or "")
                        if resolved:
                            passed_motions.append(motion_name)
                        else:
                            reason = "pet 未解析出动作（resolved 为空）"
                            failed_motions.append({"motion": motion_name, "error": reason})
                            errors.append(f"动作 {motion_name}: {reason}")
                        matched = True
                        break
                if not matched:
                    reason = (
                        f"子进程退出（exit={proc.returncode}）"
                        if proc.poll() is not None
                        else f"等待 pet.motion.finished 超时（>{motion_timeout:.1f}s）"
                    )
                    failed_motions.append({"motion": motion_name, "error": reason})
                    errors.append(f"动作 {motion_name}: {reason}")
                if motion_interval > 0:
                    await asyncio.sleep(motion_interval)

        # 请求优雅退出
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                await server.send(contracts.make(Msg.PET_SHUTDOWN, reason="playability_sweep"))
            loop = asyncio.get_running_loop()
            try:
                exit_code = await loop.run_in_executor(None, lambda: proc.wait(timeout=10.0))
            except subprocess.TimeoutExpired:
                _kill_process_tree(proc)
                exit_code = proc.poll()
                errors.append("pet 收到 shutdown 后 10s 未退出，已强制终止")
        else:
            exit_code = proc.returncode

        if exit_code not in (0, None):
            errors.append(f"pet 非零退出码：{exit_code}")
    finally:
        if proc is not None:
            if proc.poll() is None:
                _kill_process_tree(proc)
            with contextlib.suppress(Exception):
                _, stderr_tail = proc.communicate(timeout=2.0)
                if exit_code not in (0, None) and stderr_tail:
                    tail = " | ".join(stderr_tail.strip().splitlines()[-4:])
                    if tail:
                        errors.append(f"stderr 尾部：{tail[:300]}")
        await server.stop()

    return {
        "ok": len(errors) == 0,
        "exit_code": exit_code,
        "passed_motions": passed_motions,
        "failed_motions": failed_motions,
        "ready_motion_count": len(ready_payload.get("motion_names") or []),
        "errors": errors,
        "live_duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


LiveRunner = Callable[..., dict[str, Any]]


def _default_live_runner(
    character: str,
    slug: str,
    models_dir: Path,
    sampled_motions: list[str],
    *,
    no_gui: bool,
    ready_timeout: float,
    motion_timeout: float,
    motion_interval: float,
) -> dict[str, Any]:
    return asyncio.run(
        _run_live_costume_async(
            character,
            slug,
            models_dir,
            sampled_motions,
            no_gui=no_gui,
            ready_timeout=ready_timeout,
            motion_timeout=motion_timeout,
            motion_interval=motion_interval,
        )
    )


def sweep_playability(
    *,
    models_dir: str | Path = DEFAULT_MODELS_DIR,
    character: str = DEFAULT_CHARACTER,
    mode: str = "manifest",
    motions_per_costume: int = DEFAULT_MOTIONS,
    seed: int = DEFAULT_SEED,
    limit: int = 0,
    costumes: list[str] | tuple[str, ...] | None = None,
    no_gui: bool = False,
    ready_timeout: float = 20.0,
    motion_timeout: float = 5.0,
    motion_interval: float = 0.1,
    live_runner: LiveRunner | None = None,
    progress_cb: Callable[[int, int, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """遍历指定角色下服装，执行静态清单校验与（可选）live 实跑抽样，返回完整报告 dict。"""
    if mode not in ("manifest", "live"):
        raise SweepError(f"mode 只能是 manifest 或 live，实际：{mode!r}")

    base = _resolve_path(models_dir)
    char_dir = base / str(character)
    if not char_dir.is_dir():
        raise SweepError(f"角色模型目录不存在：{char_dir}")

    available = list_costumes(str(character), str(base))
    if not available:
        raise SweepError(f"{char_dir} 下没有带 model.json / *{MOC3_SUFFIX} 的服装目录")

    wanted = [str(item).strip() for item in (costumes or []) if str(item).strip()]
    if wanted:
        available_set = set(available)
        missing = [slug for slug in wanted if slug not in available_set]
        if missing:
            raise SweepError(f"--costumes 指定的服装不存在：{missing}")
        selected: list[str] = []
        seen: set[str] = set()
        for slug in wanted:
            if slug not in seen:
                seen.add(slug)
                selected.append(slug)
    else:
        selected = available

    if limit > 0:
        selected = selected[: int(limit)]

    t_all = time.perf_counter()
    results: list[dict[str, Any]] = []
    runner = live_runner or _default_live_runner

    for index, slug in enumerate(selected, 1):
        entry = check_costume_manifest(
            str(character),
            slug,
            base,
            motions_per_costume=int(motions_per_costume),
            seed=int(seed),
        )
        if mode == "live":
            entry["mode"] = "live"
            if entry["ok"] and entry["sampled_motions"]:
                live_res = runner(
                    str(character),
                    slug,
                    base,
                    list(entry["sampled_motions"]),
                    no_gui=bool(no_gui),
                    ready_timeout=float(ready_timeout),
                    motion_timeout=float(motion_timeout),
                    motion_interval=float(motion_interval),
                )
                entry["live"] = live_res
                entry["duration_ms"] = round(
                    float(entry["duration_ms"]) + float(live_res.get("live_duration_ms") or 0.0),
                    2,
                )
                if not live_res.get("ok"):
                    entry["ok"] = False
                    entry["passed_motions"] = list(live_res.get("passed_motions") or [])
                    entry["failed_motions"] = list(live_res.get("failed_motions") or [])
                    entry["errors"].extend(list(live_res.get("errors") or []))
                else:
                    entry["passed_motions"] = list(live_res.get("passed_motions") or [])
                    entry["failed_motions"] = []
                playable_n = int(entry.get("playable_motions") or 0)
                entry["motion_coverage_ratio"] = (
                    round(len(entry["passed_motions"]) / float(playable_n), 4)
                    if playable_n
                    else 0.0
                )
        results.append(entry)
        if progress_cb is not None:
            progress_cb(index, len(selected), entry)

    passed_count = sum(1 for item in results if item["ok"])
    failed_count = len(results) - passed_count
    known_risk_found = [item["slug"] for item in results if item.get("known_risk")]
    motions_sampled_total = sum(len(item["sampled_motions"]) for item in results)
    motions_passed_total = sum(len(item["passed_motions"]) for item in results)
    motions_failed_total = sum(len(item["failed_motions"]) for item in results)
    total_ms = round((time.perf_counter() - t_all) * 1000.0, 2)

    return {
        "schema": SCHEMA,
        "generator": GENERATOR,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "live_ui_mode": ("no-gui" if no_gui else "hidden") if mode == "live" else "none",
        "character": str(character),
        "models_dir": _display_path(base),
        "motions_per_costume": int(motions_per_costume),
        "seed": int(seed),
        "known_risks": KNOWN_RISK_COSTUMES,
        "summary": {
            "total_costumes": len(results),
            "passed": passed_count,
            "failed": failed_count,
            "known_risk_costumes": known_risk_found,
            "known_risk_count": len(known_risk_found),
            "motions_sampled_total": motions_sampled_total,
            "motions_passed_total": motions_passed_total,
            "motions_failed_total": motions_failed_total,
            "duration_ms": total_ms,
        },
        "ok": failed_count == 0,
        "costumes": results,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:  # noqa: BLE001
            pass

    parser = argparse.ArgumentParser(
        description="7.3 批量可播性抽样工具：遍历模型目录并每套抽样 10 个真实动作",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="默认 --mode manifest（静态全套校验）；--mode live 严格走 --hidden 或 --no-gui，绝不弹窗。",
    )
    parser.add_argument("--models-dir", default=DEFAULT_MODELS_DIR,
                        help=f"模型根目录（默认 {DEFAULT_MODELS_DIR}）")
    parser.add_argument("--character", default=DEFAULT_CHARACTER,
                        help=f"角色目录名（默认 {DEFAULT_CHARACTER}）")
    parser.add_argument("--mode", choices=("manifest", "live"), default="manifest",
                        help="manifest=静态清单+动作文件校验；live=起 pet 子进程实跑（不弹窗）")
    parser.add_argument("--motions", type=int, default=DEFAULT_MOTIONS,
                        help=f"每套抽样动作数（默认 {DEFAULT_MOTIONS}；<=0 表示全量可播动作）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help=f"确定性抽样随机种子（默认 {DEFAULT_SEED}）")
    parser.add_argument("--limit", type=int, default=0,
                        help="仅跑前 N 套（0=全量）")
    parser.add_argument("--costumes", default="",
                        help="逗号分隔指定服装 slug（例如 casual,live_event_242_ur）")
    parser.add_argument("--no-gui", action="store_true",
                        help="live 模式下传 --no-gui（无 Qt/无 GL 桩渲染）；默认传 --hidden（真渲染但不弹窗）")
    parser.add_argument("--ready-timeout", type=float, default=20.0,
                        help="live 模式等待 pet.ready 超时秒数（默认 20）")
    parser.add_argument("--motion-timeout", type=float, default=5.0,
                        help="live 模式等待单动作完成超时秒数（默认 5）")
    parser.add_argument("--motion-interval", type=float, default=0.1,
                        help="live 模式动作间隔秒数（默认 0.1）")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help=f"结构化报告输出路径（默认 {DEFAULT_OUT}；传 '-' 跳过写盘）")
    parser.add_argument("--quiet", action="store_true", help="减少逐套输出")
    args = parser.parse_args(argv)

    costumes = [item.strip() for item in str(args.costumes or "").split(",") if item.strip()]

    def _on_progress(idx: int, total: int, item: dict[str, Any]) -> None:
        if args.quiet:
            return
        tag = "PASS" if item["ok"] else "FAIL"
        risk = f" [KNOWN_RISK:{item['known_risk']['level']}]" if item.get("known_risk") else ""
        print(
            f"[{idx:>2}/{total}] {tag} {item['slug']:<26} "
            f"motions={len(item['passed_motions'])}/{len(item['sampled_motions'])} "
            f"(total={item['playable_motions']}) {item['duration_ms']:.1f}ms{risk}"
        )
        if not item["ok"]:
            for err in item["errors"]:
                print(f"    - {err}")

    try:
        report = sweep_playability(
            models_dir=args.models_dir,
            character=args.character,
            mode=args.mode,
            motions_per_costume=args.motions,
            seed=args.seed,
            limit=args.limit,
            costumes=costumes,
            no_gui=bool(args.no_gui),
            ready_timeout=args.ready_timeout,
            motion_timeout=args.motion_timeout,
            motion_interval=args.motion_interval,
            progress_cb=_on_progress,
        )
    except SweepError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2

    if args.out and str(args.out).strip() != "-":
        out_path = _resolve_path(args.out)
        write_json_atomic(out_path, report)
        if not args.quiet:
            print(f"报告已写：{out_path}")

    s = report["summary"]
    print(
        f"playability-sweep ({report['mode']}): "
        f"costumes={s['passed']}/{s['total_costumes']} PASS, "
        f"motions={s['motions_passed_total']}/{s['motions_sampled_total']}, "
        f"known_risks={s['known_risk_costumes']}, "
        f"duration={s['duration_ms']:.1f}ms"
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
