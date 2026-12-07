# -*- coding: utf-8 -*-
"""用户操作日志（user action journal）：给用户反馈问题用的「他当时做了什么」。

定位
----
**这不是运行日志的替代品**（运行日志仍是 :mod:`host.logging_setup` →
``_data/logs/run-*.log``，含逐行调试细节）。本模块只记**用户动作的元数据**：
换装、保存设置、控制台预览、发消息、开关新会话……用户说「我点了这个就坏了」时，
把它 + 运行日志一起发过来，就能把自己在聊天窗/设置窗/控制台里做过什么按时间对出来。

**隐私红线**（硬约束）
----------------------
* 只记动作元数据：事件名 + 短字段（服装名、动作名、键名、字数……）；
* **绝不记聊天正文**：``chat.send`` 只记 ``{channel, chars}``，不记 ``text``；
* **绝不记 API key / token / password**：:func:`record` 的字段名命中敏感词时值一律
  写成 ``"<redacted>"``（见 :func:`is_secret_key`）；字符串值另做过长截断兜底；
* **绝不记窗口标题全文**（本模块不接前台窗口；感知层只把 title 的 hash 写运行日志）。

文件约定
--------
``<app_root>/_data/user-actions/user-actions-YYYYMMDD.jsonl``（按**本地日期**分文件，
``app_root`` 取 :func:`shared.paths.app_root`，便携版 = exe 同级目录）。每行一个
JSON 对象::

    {"ts":"2026-12-08T00:35:10+08:00","event":"costume.switch",
     "data":{"from":"casual","to":"dream_festival_5_ur","source":"settings"}}

* **追加写 + 行级 flush**（写完立即 ``flush()``；崩溃最多丢最后一行）；
* ``threading.RLock`` 串行化（Qt 主线程 / asyncio 线程 / 后台线程都可能写）；
* **写失败只记 ``debug``，绝不抛**——用户操作日志坏了不能影响主流程；
* 进程内**首次写之前**清理超过 :data:`KEEP_DAYS`（30）天的
  ``user-actions-*.jsonl``（写法参照
  :func:`host.logging_setup.prune_logs`：按 mtime/日期从旧到新删、失败跳过；
  但那个函数的 ``LOG_GLOBS`` 是运行日志专用，这里不能直接复用它的文件匹配）。

开关：**默认始终开启**（这些全是元数据，不新增 ``config`` 键）。
测试/多实例隔离用环境变量 ``MASHIRO_ACTION_LOG_DIR``（与
``MASHIRO_LOG_DIR`` 同一套思路，只影响落盘目录，不改产品行为）。

排查用法::

    from host import action_log
    for event in action_log.iter_events(since="2026-12-08T00:00:00+08:00"):
        print(event["ts"], event["event"], event["data"])
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

#: 外部资源根（源码=仓库根；便携版=exe 同级目录；冻结感知见 shared/paths.py）。
#: 注意：这里**每次调用**才解析（不缓存），测试可用 ``MASHIRO_APP_ROOT`` 隔离。
from shared.paths import app_root as _shared_app_root

log = logging.getLogger("host.action_log")

#: 相对 ``app_root`` 的日志目录
DEFAULT_SUBDIR = Path("_data") / "user-actions"

#: 落盘目录覆盖（测试隔离用；与 ``MASHIRO_LOG_DIR`` 同一套思路）
DIR_ENV = "MASHIRO_ACTION_LOG_DIR"

#: 文件名：``user-actions-YYYYMMDD.jsonl``
FILE_GLOB = "user-actions-*.jsonl"
FILE_PREFIX = "user-actions-"
FILE_SUFFIX = ".jsonl"

#: 保留天数：超过即删（启动/进程内首次写入前执行）
KEEP_DAYS = 30

#: 敏感值替换标记
REDACTED = "<redacted>"

#: 单条字符串值的长度上限（隐私兜底：就算调用方误塞了正文，也不会整段落盘）
MAX_STR_CHARS = 200

#: 敏感字段名（在**下划线/点/横线分段边界**上匹配，避免 ``translate_max_tokens`` 被误判）
_SECRET_PATTERN = re.compile(
    r"(^|_)(api_?key|access_?key|private_?key|secret|token|password|passwd|"
    r"authorization|cookie)($|_)"
)

#: 写文件锁（可重入：测试/排查在锁内再调用也不会死锁）
_lock = threading.RLock()

#: 进程内只做一次 30 天清理（首次写入前触发；失败也置位，避免每条事件重试）
_pruned = False


# --------------------------------------------------------------------------- #
# 测试 seam：时间/打开文件都走模块级函数，便于单测造「跨天」「写失败」场景
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    """当前本地时间（单测 monkeypatch 这里造跨天/旧文件场景）。"""
    return datetime.now()


def _open_journal(path: Path) -> Any:
    """以追加模式打开日志文件（单测 monkeypatch 这里模拟写失败）。"""
    return open(path, "a", encoding="utf-8", newline="\n")  # noqa: SIM115


# --------------------------------------------------------------------------- #
# 路径
# --------------------------------------------------------------------------- #
def journal_dir() -> Path:
    """返回日志目录：``MASHIRO_ACTION_LOG_DIR`` 覆盖优先，否则 ``app_root/_data/user-actions``。"""
    override = os.environ.get(DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _shared_app_root() / DEFAULT_SUBDIR


def journal_path(now: Optional[datetime] = None) -> Path:
    """返回 ``now``（默认当前本地时间）那天的日志路径；**不创建目录/文件**。"""
    moment = now if now is not None else _now()
    return journal_dir() / f"{FILE_PREFIX}{moment.strftime('%Y%m%d')}{FILE_SUFFIX}"


# --------------------------------------------------------------------------- #
# 敏感字段 / 值清洗
# --------------------------------------------------------------------------- #
def is_secret_key(key: Any) -> bool:
    """字段名是否属于「值绝不能落盘」的敏感类（api_key/token/password/…）。

    按分段边界匹配：``brain.api_key``、``bus.token``、``password`` 命中；
    ``voice.translate_max_tokens``、``tts.endpoint`` 不命中。
    """
    name = str(key or "").strip().lower()
    if not name:
        return False
    flat = name.replace(".", "_").replace("-", "_")
    return bool(_SECRET_PATTERN.search(flat))


def _clean_str(value: str) -> str:
    """字符串值兜底截断（防调用方误塞正文/超长数据）。"""
    text = str(value)
    if len(text) <= MAX_STR_CHARS:
        return text
    return text[:MAX_STR_CHARS] + "…(truncated)"


def _sanitize(value: Any) -> Any:
    """递归清洗：敏感键 → ``<redacted>``；字符串截断；不可 JSON 化的值转 ``str``。"""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            out[name] = REDACTED if is_secret_key(name) else _sanitize(item)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return _clean_str(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _clean_str(str(value))


# --------------------------------------------------------------------------- #
# 保留策略（30 天）
# --------------------------------------------------------------------------- #
def _date_from_name(name: str) -> Optional[date]:
    """从 ``user-actions-YYYYMMDD.jsonl`` 取日期；不合约定返回 ``None``（保留不删）。"""
    body = str(name or "")
    if not (body.startswith(FILE_PREFIX) and body.endswith(FILE_SUFFIX)):
        return None
    stamp = body[len(FILE_PREFIX):-len(FILE_SUFFIX)]
    if len(stamp) != 8 or not stamp.isdigit():
        return None
    try:
        return datetime.strptime(stamp, "%Y%m%d").date()
    except ValueError:
        return None


def prune(
    *,
    keep_days: int = KEEP_DAYS,
    now: Optional[datetime] = None,
    directory: Optional[Path] = None,
) -> dict[str, int]:
    """删掉超过 ``keep_days`` 天的 ``user-actions-*.jsonl``；失败文件跳过不抛。

    判定用**文件名里的日期**（不依赖 mtime：拷贝/解压会改 mtime，日期才是真相）。
    返回 ``{"removed": N, "kept": K}``。文件名不合约定的一律保留。
    """
    folder = Path(directory) if directory is not None else journal_dir()
    if not folder.is_dir():
        return {"removed": 0, "kept": 0}
    moment = now if now is not None else _now()
    cutoff = (moment - timedelta(days=max(1, int(keep_days)))).date()
    removed = 0
    kept = 0
    try:
        candidates = sorted(folder.glob(FILE_GLOB))
    except OSError:
        return {"removed": 0, "kept": 0}
    for path in candidates:
        try:
            if not path.is_file():
                continue
            stamp = _date_from_name(path.name)
            if stamp is not None and stamp < cutoff:
                path.unlink()
                removed += 1
                continue
        except OSError:
            # 被占用/没权限：保留，下次启动再试（不抛）
            kept += 1
            continue
        kept += 1
    return {"removed": removed, "kept": kept}


def _ensure_pruned_locked() -> None:
    """进程内首次写入前清一次旧文件（调用方已持锁）。"""
    global _pruned
    if _pruned:
        return
    _pruned = True
    try:
        stats = prune()
        if stats["removed"]:
            log.info("[action-log] 已清理 %d 个超过 %d 天的用户操作日志（保留 %d 个）",
                     stats["removed"], KEEP_DAYS, stats["kept"])
    except Exception:                                          # noqa: BLE001 —— 清理失败不许影响写入
        log.debug("[action-log] 清理旧用户操作日志失败（忽略）", exc_info=True)


# --------------------------------------------------------------------------- #
# 写入 / 读取
# --------------------------------------------------------------------------- #
def record(event: str, **data: Any) -> Optional[Path]:
    """追加一条用户动作事件，返回落盘路径；**任何失败都只记 debug，返回 ``None``**。

    参数：
        event: 事件名（点分，如 ``"costume.switch"`` / ``"chat.send"``）。
        **data: 动作元数据（**不含聊天正文/密钥**；敏感键会被替换成 ``<redacted>``）。

    线程安全；行级 flush；不抛异常（用户操作日志坏了不能影响主流程）。
    """
    name = str(event or "").strip()
    if not name:
        return None
    try:
        moment = _now()
        payload = {
            "ts": moment.astimezone().isoformat(timespec="seconds"),
            "event": name,
            "data": _sanitize(dict(data)),
        }
        line = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
        path = journal_path(moment)
        with _lock:
            _ensure_pruned_locked()
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = _open_journal(path)
            try:
                handle.write(line + "\n")
                handle.flush()                                  # 行级 flush：崩溃最多丢最后一行
            finally:
                handle.close()
        log.debug("[action-log] %s %s", name, payload["data"])
        return path
    except Exception:                                          # noqa: BLE001 —— 绝不因为日志影响主流程
        log.debug("[action-log] 写入失败（忽略，不影响主流程）：event=%s", event, exc_info=True)
        return None


def _parse_ts(value: Any) -> Optional[datetime]:
    """把事件里的 ``ts``（ISO8601 字符串）解析成 ``datetime``；坏值返回 ``None``。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _not_before(ts_dt: Optional[datetime], since_dt: Optional[datetime]) -> bool:
    """``ts_dt >= since_dt``；带/不带时区混用时退化为 naive 比较（不抛）。"""
    if since_dt is None:
        return True
    if ts_dt is None:
        return True                                            # 坏行不隐藏（排查时宁可多）
    try:
        return ts_dt >= since_dt
    except TypeError:
        return ts_dt.replace(tzinfo=None) >= since_dt.replace(tzinfo=None)


def iter_events(since: Any = None) -> Iterator[dict[str, Any]]:
    """按时间顺序读回事件（给排查用）。

    ``since`` 可以是 ``datetime`` 或 ISO8601 字符串；``None`` = 全部。
    跳过错行/坏文件（不抛）；返回的每一项就是原样的
    ``{"ts", "event", "data"}`` dict。
    """
    since_dt = _parse_ts(since) if not isinstance(since, datetime) else since
    folder = journal_dir()
    try:
        paths = sorted(folder.glob(FILE_GLOB))
    except OSError:
        log.debug("[action-log] 读取目录失败：%s", folder, exc_info=True)
        return
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        item = json.loads(text)
                    except ValueError:
                        continue                               # 半行/坏行：跳过
                    if not isinstance(item, dict):
                        continue
                    if _not_before(_parse_ts(item.get("ts")), since_dt):
                        yield item
        except OSError:
            log.debug("[action-log] 读取失败（跳过）：%s", path, exc_info=True)
            continue


__all__ = [
    "DEFAULT_SUBDIR",
    "DIR_ENV",
    "FILE_GLOB",
    "KEEP_DAYS",
    "MAX_STR_CHARS",
    "REDACTED",
    "is_secret_key",
    "iter_events",
    "journal_dir",
    "journal_path",
    "prune",
    "record",
]
