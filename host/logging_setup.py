# -*- coding: utf-8 -*-
"""host 进程内日志管道（S6e / task-1 / HANDOVER §A5 批次 C）。

背景（真机证据：2026-11-19 23:05:30 实例 ``logs/run-20261119-230530.log``）：

旧方案是 ``run.cmd`` 里 PowerShell ``& python ... *>> $log`` 重定向，有三个硬伤：

1. **中文全错码**：Python 按 ``PYTHONIOENCODING=utf-8`` 输出 UTF-8 字节，PowerShell 5.1
   按 CP936（GBK）解码然后再存成 UTF-16LE（文件头 ``FF FE``）→ 中文全变成
   ``鎵樼洏鑿滃崟`` 之类；个别字节序列不可逆，还原后仍有 ``?``。
2. **每行被折成 119/120 字符**：PowerShell 按控制台宽度硬折行，``[turn #] 收尾`` /
   ``[sync]`` / ``[bubble]`` 这些长行的尾部字段（``hit=`` / ``out=`` / ``actions=`` /
   ``trace=``）被折到下一行甚至像"尾部丢失"，证据只能取前段。
3. **非 run.cmd 启动无落盘日志**：``python -m host.main --once/--chat``（自证、调试最常用
   的入口）完全没有文件日志。

本模块把日志改到 **host 进程内**：``logging.FileHandler`` 直写 UTF-8（无 BOM、不折行）：

    _data/logs/run-YYYYMMDD-HHMMSS.log

``run.cmd`` 只保留纯 ASCII 的启动/退出提示，不再回显逐行日志
（控制台选取模式会阻塞 stdout → 冻结 Qt，见 ``docs/HANDOVER-LEAD.md`` §7 坑 #3）。

控制台镜像策略（由 :mod:`host.main` 决定）：

* ``--ui``（产品形态）：**不镜像**到控制台，日志只落盘；stderr 由 ``run.cmd`` 原始
  追加到 ``_data/logs/console-<ts>.log``（只含 pet 子进程日志/未捕获 traceback）；
* ``--once`` / ``--chat`` / 纯总线（调试形态）：镜像到 stderr（与旧 ``basicConfig`` 一致，
  ``tests/m0_smoke.py`` 依赖 stderr 里的日志行做断言）。

环境变量（测试/多实例用）：

* ``MASHIRO_LOG_DIR``：覆盖日志目录（``tests/test_logging_s6.py`` 用它隔离，
  避免测试污染真机日志目录）；
* ``MASHIRO_LOG_CONSOLE``：``1/true/yes/on`` 强制把日志镜像到 stderr
  （``--ui`` 下排查问题时的逃生门）。

跑法::

    python -m host.main --once "你好" --no-tts --port 0   # 也会生成 run-*.log
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

#: 外部资源根（源码=仓库根；便携版=exe 同级目录；冻结感知见 shared/paths.py）
from shared.paths import app_root as _shared_app_root  # noqa: E402

APP_ROOT = _shared_app_root()

#: 默认日志目录（真机：``app/_data/logs``；gitignore 已排除 ``_data/``）
DEFAULT_LOG_SUBDIR = Path("_data") / "logs"

#: 日志目录覆盖（测试隔离用）
LOG_DIR_ENV = "MASHIRO_LOG_DIR"

#: 控制台镜像开关（``--ui`` 下的逃生门）
CONSOLE_ENV = "MASHIRO_LOG_CONSOLE"

#: 与旧 ``logging.basicConfig(format=...)`` 完全一致的格式（历史日志可比对）
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)-12s %(message)s"

#: 标记属性：只清理本模块装过的 handler，不动别人的（pytest/第三方）
_MARK = "_mashiro_logging"

#: 日志保留：默认 14 天 / 256 MB；可用环境变量覆盖。
LOG_KEEP_DAYS_ENV = "MASHIRO_LOG_KEEP_DAYS"
LOG_MAX_MB_ENV = "MASHIRO_LOG_MAX_MB"
DEFAULT_LOG_KEEP_DAYS = 14
DEFAULT_LOG_MAX_MB = 256

#: 只会清理这些运行日志模式；不碰会话/审计等其它文件。
LOG_GLOBS: tuple[str, ...] = (
    "run-*.log",
    "pet-*.err.log",
    "pet-crash-*.log",
    "console-*.log",
)


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default


def prune_logs(
    log_dir: Optional[Path] = None,
    *,
    keep_days: Optional[int] = None,
    max_total_mb: Optional[int] = None,
    current: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """清理过期/超量的运行日志；绝不删除当前正在写的日志。

    规则：
    1. 先删超过 ``keep_days`` 的 ``run/pet/console`` 日志；
    2. 若剩余总量仍超过 ``max_total_mb``，从最旧开始删，直到达标；
    3. ``current`` 指向的日志永远保留；只处理 :data:`LOG_GLOBS` 匹配的文件。
    返回 ``{"removed": N, "bytes": B, "kept": K}``，失败文件跳过不抛。
    """
    directory = Path(log_dir) if log_dir is not None else default_log_dir()
    days = int(keep_days if keep_days is not None else _env_int(
        LOG_KEEP_DAYS_ENV, DEFAULT_LOG_KEEP_DAYS))
    max_mb = int(max_total_mb if max_total_mb is not None else _env_int(
        LOG_MAX_MB_ENV, DEFAULT_LOG_MAX_MB))
    if not directory.is_dir():
        return {"removed": 0, "bytes": 0, "kept": 0}

    protected = Path(current).resolve() if current is not None else None
    candidates: list[Path] = []
    for pattern in LOG_GLOBS:
        candidates.extend(p for p in directory.glob(pattern) if p.is_file())
    # 去重（pattern 可能交叉匹配）并按 mtime 从旧到新
    seen: set[Path] = set()
    files: list[tuple[float, int, Path]] = []
    for path in candidates:
        try:
            resolved = path.resolve()
            if resolved in seen or (protected is not None and resolved == protected):
                continue
            seen.add(resolved)
            stat = path.stat()
            files.append((stat.st_mtime, stat.st_size, path))
        except OSError:
            continue
    files.sort(key=lambda item: item[0])

    cutoff = (now or datetime.now()) - timedelta(days=days)
    cutoff_ts = cutoff.timestamp()
    removed = 0
    removed_bytes = 0
    kept: list[tuple[float, int, Path]] = []
    for mtime, size, path in files:
        if mtime < cutoff_ts:
            try:
                path.unlink()
                removed += 1
                removed_bytes += size
                continue
            except OSError:
                pass
        kept.append((mtime, size, path))

    total = sum(size for _mtime, size, _path in kept)
    limit = max(1, max_mb) * 1024 * 1024
    for _mtime, size, path in list(kept):
        if total <= limit:
            break
        try:
            path.unlink()
            kept.remove((_mtime, size, path))
            total -= size
            removed += 1
            removed_bytes += size
        except OSError:
            continue
    return {"removed": removed, "bytes": removed_bytes, "kept": len(kept)}


def default_log_dir() -> Path:
    """返回日志目录：``MASHIRO_LOG_DIR`` 覆盖优先，否则 ``app/_data/logs``。"""
    override = os.environ.get(LOG_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return APP_ROOT / DEFAULT_LOG_SUBDIR


def new_log_path(log_dir: Optional[Path] = None, now: Optional[datetime] = None) -> Path:
    """生成 ``run-YYYYMMDD-HHMMSS.log`` 路径并确保目录存在（不创建文件）。"""
    directory = Path(log_dir) if log_dir is not None else default_log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return directory / f"run-{stamp}.log"


def _console_enabled(console: Optional[bool]) -> bool:
    if console is not None:
        return bool(console)
    return os.environ.get(CONSOLE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _resolve_level(level: object) -> int:
    if isinstance(level, int):
        return level
    return getattr(logging, str(level).upper(), logging.INFO)


def _drop_own_handlers() -> None:
    """移除本模块上一次装的 handler（重复调用/测试用），并关闭文件句柄。"""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            with contextlib.suppress(Exception):
                handler.close()


def setup_logging(
    level: object = "INFO",
    log_dir: Optional[Path] = None,
    console: Optional[bool] = None,
) -> Optional[Path]:
    """装好 host 日志：UTF-8 FileHandler 落盘，可选控制台镜像。

    参数：
        level:   日志级别（int 或 ``"INFO"``/``"DEBUG"`` 这类字符串）。
        log_dir: 日志目录（默认 :func:`default_log_dir`）。
        console: 是否镜像到 stderr；``None`` 时读 ``MASHIRO_LOG_CONSOLE``。

    返回：
        日志文件 :class:`Path`；目录不可写（极端环境）时返回 ``None``
        并退回仅控制台输出——**不因为日志装不上就让 host 起不来**。
    """
    log_level = _resolve_level(level)
    mirror = _console_enabled(console)

    _drop_own_handlers()
    root = logging.getLogger()
    root.setLevel(log_level)

    formatter = logging.Formatter(LOG_FORMAT)
    log_path: Optional[Path]
    try:
        log_path = new_log_path(log_dir)
        file_handler = logging.FileHandler(
            log_path, mode="w", encoding="utf-8", errors="backslashreplace", delay=False
        )
    except OSError:
        # 目录不可写：不能静默丢日志，也不能拦启动 → 退回控制台并明确标记。
        log_path = None
        if not mirror:
            mirror = True
        file_handler = None
    else:
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.NOTSET)
        setattr(file_handler, _MARK, True)
        setattr(file_handler, "_mashiro_kind", "file")
        root.addHandler(file_handler)
        # 每次启动按天/体积清理旧运行日志；当前文件受保护。
        with contextlib.suppress(Exception):
            prune_logs(log_dir, current=log_path)

    if mirror:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(formatter)
        stream_handler.setLevel(logging.NOTSET)
        setattr(stream_handler, _MARK, True)
        setattr(stream_handler, "_mashiro_kind", "console")
        root.addHandler(stream_handler)

    return log_path


def current_log_path() -> Optional[Path]:
    """返回当前已安装的文件 handler 的路径（没装/装失败返回 ``None``）。"""
    for handler in logging.getLogger().handlers:
        if getattr(handler, _MARK, False) and getattr(handler, "_mashiro_kind", "") == "file":
            base = getattr(handler, "baseFilename", None)
            if base:
                return Path(base)
    return None


def teardown_logging() -> None:
    """卸掉本模块装的 handler（测试/热重装载用；不会动第三方 handler）。"""
    _drop_own_handlers()


__all__ = [
    "APP_ROOT",
    "CONSOLE_ENV",
    "DEFAULT_LOG_SUBDIR",
    "LOG_DIR_ENV",
    "LOG_FORMAT",
    "current_log_path",
    "default_log_dir",
    "new_log_path",
    "prune_logs",
    "setup_logging",
    "teardown_logging",
]
