"""分类：exe / 窗口标题 → 9 类状态 + confidence（M4 · D-049）。

9 类状态（``ARCHITECTURE.md`` §9.2 + 设计 D-049 §3）::

    gaming / coding / work / media / browsing / chatting / idle / away / unknown

规则来自 ``resources/senses/app_map.json``（**可配置**，不把 exe 名单写死在代码里）：

.. code-block:: json

    {"idle": {"idle_after_s": 300, "away_after_s": 900},
     "priority": ["gaming", "media", "coding", "chatting", "work", "browsing"],
     "confidence": {"exe": 0.9, "title": 0.6, "idle": 0.95, "away": 0.98},
     "categories": {"gaming": {"exe": [...], "title_keywords": [...]}, ...}}

判定顺序（与 ARCHITECTURE §9.2 一致）：
1. ``idle_s`` 优先：≥ ``away_after_s`` → away；≥ ``idle_after_s`` → idle；
2. exe 精确匹配（**小写 basename**，不比对路径）；
3. 标题关键词兜底（包含匹配）；
4. 都不中 → unknown。

隐私
----
分类结果只输出 ``state`` / ``confidence`` / ``matched``（"exe:…" 或 "title:…"）；
``title`` 默认只在本地 jsonl（截断 80 字），``send_title_to_llm`` 恒 false →
**title 不进任何 LLM 上下文**。``title_hash`` 供日志去标识化显示。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

log = logging.getLogger("senses.classifier")

__all__ = [
    "STATES", "STATE_LABELS", "SenseSample", "AppClassifier",
    "load_app_map", "state_label",
]

#: 9 类状态（顺序即展示/统计顺序）
STATES: Tuple[str, ...] = (
    "gaming", "coding", "work", "media", "browsing", "chatting",
    "idle", "away", "unknown",
)

#: 给 state_block / 日志用的中文标签（**不含任何进程名/窗口标题**）
STATE_LABELS: Dict[str, str] = {
    "gaming": "游戏",
    "coding": "写代码",
    "work": "办公",
    "media": "看视频/听歌",
    "browsing": "浏览网页",
    "chatting": "聊天",
    "idle": "空闲",
    "away": "离开",
    "unknown": "未知",
}

#: 活跃状态（其余 idle/away/unknown 不算「连续活跃」）
ACTIVE_STATES = frozenset({"gaming", "coding", "work", "media", "browsing", "chatting"})

DEFAULT_APP_MAP = "resources/senses/app_map.json"
DEFAULT_IDLE_AFTER_S = 300.0
DEFAULT_AWAY_AFTER_S = 900.0
DEFAULT_CONFIDENCE = {"exe": 0.9, "title": 0.6, "idle": 0.95, "away": 0.98}


def state_label(state: str) -> str:
    """状态 → 中文标签（未知状态原样返回，方便排查）。"""
    return STATE_LABELS.get(str(state or ""), str(state or "unknown"))


@dataclass(frozen=True, slots=True)
class SenseSample:
    """一次「原始采样 + 分类」的结果（对齐 ``ARCHITECTURE.md`` 的 SenseSample）。"""

    ts: float
    exe: str = ""
    process: str = ""
    title: str = ""
    title_hash: str = ""
    idle_s: float = 0.0
    state: str = "unknown"
    confidence: float = 0.0
    matched: str = ""

    def to_dict(self, *, include_title: bool = False) -> Dict[str, Any]:
        """落 jsonl 用；``include_title=False`` 时只有 ``title_hash``（去标识化）。"""
        data: Dict[str, Any] = {
            "ts": round(float(self.ts), 3),
            "process": self.process or self.exe,
            "exe": self.exe,
            "idle_s": round(float(self.idle_s), 1),
            "state": self.state,
            "confidence": round(float(self.confidence), 2),
            "matched": self.matched,
            "title_hash": self.title_hash,
        }
        if include_title and self.title:
            data["title"] = self.title
        return data


def _hash_title(title: str) -> str:
    if not title:
        return ""
    return hashlib.sha1(title.encode("utf-8", "replace")).hexdigest()[:8]


def _basename_exe(value: str) -> str:
    """只取 exe 文件名并小写（psutil 给的是 name，正常只有文件名；这里兜底防路径）。"""
    text = str(value or "").strip().strip('"')
    if not text:
        return ""
    return os.path.basename(text.replace("\\", "/")).lower()


# --------------------------------------------------------------------------- #
# app_map 加载与校验
# --------------------------------------------------------------------------- #
def _app_root() -> Path:
    from shared.paths import app_root

    return app_root()


def _resolve_path(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else _app_root() / p


def _as_str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            out.append(text)
    return out


def load_app_map(path: str | Path) -> Dict[str, Any]:
    """加载并**宽松校验** app_map；坏文件不抛（返回空映射 → 全 unknown），只记 error。"""
    target = _resolve_path(path)
    empty: Dict[str, Any] = {
        "idle": {"idle_after_s": DEFAULT_IDLE_AFTER_S, "away_after_s": DEFAULT_AWAY_AFTER_S},
        "confidence": dict(DEFAULT_CONFIDENCE),
        "priority": [],
        "categories": {},
    }
    if not target.exists():
        log.error("[senses] app_map 不存在：%s → 分类一律 unknown（采样照常）", target)
        return empty
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:                                     # noqa: BLE001
        log.error("[senses] app_map 解析失败（%s）：%s → 分类一律 unknown", target, exc)
        return empty
    if not isinstance(raw, dict):
        log.error("[senses] app_map 根节点不是对象：%s → 分类一律 unknown", target)
        return empty

    idle_raw = raw.get("idle") if isinstance(raw.get("idle"), dict) else {}
    try:
        idle_after = float(idle_raw.get("idle_after_s", DEFAULT_IDLE_AFTER_S) or DEFAULT_IDLE_AFTER_S)
    except (TypeError, ValueError):
        idle_after = DEFAULT_IDLE_AFTER_S
    try:
        away_after = float(idle_raw.get("away_after_s", DEFAULT_AWAY_AFTER_S) or DEFAULT_AWAY_AFTER_S)
    except (TypeError, ValueError):
        away_after = DEFAULT_AWAY_AFTER_S
    if away_after <= idle_after:
        away_after = idle_after + 600.0

    conf_raw = raw.get("confidence") if isinstance(raw.get("confidence"), dict) else {}
    confidence: Dict[str, float] = {}
    for key in ("exe", "title", "idle", "away"):
        try:
            confidence[key] = float(conf_raw.get(key, DEFAULT_CONFIDENCE[key]))
        except (TypeError, ValueError):
            confidence[key] = DEFAULT_CONFIDENCE[key]

    categories: Dict[str, Dict[str, list[str]]] = {}
    raw_categories = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
    for state, spec in raw_categories.items():
        state_key = str(state or "").strip().lower()
        if state_key not in ACTIVE_STATES:
            log.warning("[senses] app_map 跳过未知分类 %r（只允许 %s）",
                        state, "/".join(sorted(ACTIVE_STATES)))
            continue
        spec = spec if isinstance(spec, dict) else {}
        exe = [_basename_exe(x) for x in _as_str_list(spec.get("exe"))]
        titles = _as_str_list(spec.get("title_keywords"))
        categories[state_key] = {
            "exe": [x for x in exe if x],
            "title_keywords": titles,
        }

    priority = [str(x).strip().lower() for x in _as_str_list(raw.get("priority"))
                if str(x).strip().lower() in categories]
    # 没配优先级的分类按 STATES 顺序补在后面（保证同分时顺序稳定）
    for state in STATES:
        if state in categories and state not in priority:
            priority.append(state)

    total_exe = sum(len(v["exe"]) for v in categories.values())
    total_title = sum(len(v["title_keywords"]) for v in categories.values())
    log.info("[senses] app_map 已加载：%d 类 / %d 个 exe / %d 个标题关键词 / 优先级=%s",
             len(categories), total_exe, total_title, ">".join(priority))
    return {
        "idle": {"idle_after_s": idle_after, "away_after_s": away_after},
        "confidence": confidence,
        "priority": priority,
        "categories": categories,
    }


# --------------------------------------------------------------------------- #
# 分类器
# --------------------------------------------------------------------------- #
class AppClassifier:
    """exe / title / idle → 9 类状态 + confidence。纯本地、零 token。"""

    def __init__(
        self,
        app_map_path: str | Path = DEFAULT_APP_MAP,
        *,
        collect_title: bool = True,
        app_map: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.app_map_path = str(app_map_path)
        self.collect_title = bool(collect_title)
        self.app_map: Dict[str, Any] = app_map if app_map is not None else load_app_map(app_map_path)
        self._rebuild_index()

    def _rebuild_index(self) -> None:
        self._exe_index: Dict[str, str] = {}
        self._title_index: list[tuple[str, str]] = []
        for state in self.app_map.get("priority") or []:
            spec = (self.app_map.get("categories") or {}).get(state) or {}
            for exe in spec.get("exe") or []:
                # priority 先到先得：高优先级分类占住同一个 exe
                self._exe_index.setdefault(str(exe).lower(), state)
            for keyword in spec.get("title_keywords") or []:
                self._title_index.append((str(keyword), state))

    @classmethod
    def from_config(cls, cfg: Any) -> "AppClassifier":
        if cfg is None:
            return cls()
        app_map = cfg.get("senses.app_map", DEFAULT_APP_MAP) or DEFAULT_APP_MAP
        return cls(app_map, collect_title=bool(cfg.get("senses.collect_title", True)))

    # -- 主判定 -------------------------------------------------------------
    def classify(
        self,
        *,
        exe: str = "",
        title: str = "",
        idle_s: float = 0.0,
        ts: Optional[float] = None,
    ) -> SenseSample:
        """一次分类（纯函数，不抛异常）。"""
        stamp = float(ts if ts is not None else time.time())
        idle = max(0.0, float(idle_s or 0.0))
        title = str(title or "")[:80] if self.collect_title else ""
        title_hash = _hash_title(str(title or ""))
        process = _basename_exe(exe)
        confidence_map = self.app_map.get("confidence") or DEFAULT_CONFIDENCE
        idle_cfg = self.app_map.get("idle") or {}
        idle_after = float(idle_cfg.get("idle_after_s", DEFAULT_IDLE_AFTER_S))
        away_after = float(idle_cfg.get("away_after_s", DEFAULT_AWAY_AFTER_S))

        # 1) 空闲优先（ARCHITECTURE §9.2：idle 优先）
        if idle >= away_after:
            return SenseSample(ts=stamp, exe=process, process=process, title=title,
                               title_hash=title_hash, idle_s=idle, state="away",
                               confidence=float(confidence_map.get("away", 0.98)),
                               matched="away:%.0fs" % idle)
        if idle >= idle_after:
            return SenseSample(ts=stamp, exe=process, process=process, title=title,
                               title_hash=title_hash, idle_s=idle, state="idle",
                               confidence=float(confidence_map.get("idle", 0.95)),
                               matched="idle:%.0fs" % idle)

        # 2) exe 精确匹配
        state = self._exe_index.get(process) if process else None
        if state:
            return SenseSample(ts=stamp, exe=process, process=process, title=title,
                               title_hash=title_hash, idle_s=idle, state=state,
                               confidence=float(confidence_map.get("exe", 0.9)),
                               matched="exe:%s" % process)

        # 3) 标题关键词兜底（多重命中按 priority 先到先得）
        if title:
            lowered = title.lower()
            for keyword, keyword_state in self._title_index:
                needle = keyword.lower()
                if needle and needle in lowered:
                    return SenseSample(ts=stamp, exe=process, process=process, title=title,
                                       title_hash=title_hash, idle_s=idle,
                                       state=keyword_state,
                                       confidence=float(confidence_map.get("title", 0.6)),
                                       matched="title:%s" % keyword)

        # 4) unknown
        return SenseSample(ts=stamp, exe=process, process=process, title=title,
                           title_hash=title_hash, idle_s=idle, state="unknown",
                           confidence=0.2, matched="")
