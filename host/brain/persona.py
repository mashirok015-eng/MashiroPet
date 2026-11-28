"""人设加载：**pet 原生结构**（``resources/characters/<中文显示名>/{A_*.md, soul.md}``）。

规则（照 ``ARCHITECTURE.md`` §10.1 / ``persona-notes.md``，一条都不许改）
------------------------------------------------------------------------
1. ``sorted(glob("*.md"))`` → ``"\\n\\n".join``，``A_`` 天然排在 ``soul.md`` 前面；
2. 拼接结果**放在 system prompt 最前**（前缀缓存 + 人设保真）；
3. 缓存键含每个文件的 ``(path, mtime_ns, size)`` → **改 md 不重启也生效**；
4. 只做拼接，不重排、不合并、不删节 —— 人设是既有资产，加内容只能追加在末尾。

**不要**改成 ``docs/inputs/persona-astrbot/compiled.md``：那是 QQ bot 的另一套结构
（S0–S5 标记 + 运行时槽位），塞进来会顶掉 pet 的 ``A_*.md + soul.md``，是 S4 的硬红线。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

log = logging.getLogger("brain.persona")

DEFAULT_CHARACTERS_DIR = "resources/characters"

#: v1 固定只做真白（HANDOFF §3 决策 13）。``outfit.json`` 归位后这张表就用不到了，
#: 所以只放一条，**不抄 62 条**（抄了就是第二份人设映射，迟早分叉）。
V1_CHARACTER_ALIASES = {"mashiro": "仓田真白"}


class PersonaNotFound(FileNotFoundError):
    """人设目录/文件不存在。消息要能直接告诉人「该放哪」。"""


@dataclass(frozen=True)
class PersonaText:
    display: str
    text: str
    files: Tuple[str, ...] = ()
    chars: int = 0
    fingerprint: str = ""
    directory: str = ""

    def first_segment(self) -> str:
        """system 的第一段就是它（自证：逐字相等）。"""
        return self.text


def _app_root() -> Path:
    from shared.paths import app_root

    return app_root()


def _stat_token(directory: Path) -> Tuple[Tuple[str, int, int], ...]:
    token: List[Tuple[str, int, int]] = []
    for path in sorted(directory.glob("*.md")):
        try:
            stat = path.stat()
        except OSError:
            continue
        token.append((path.name, stat.st_mtime_ns, stat.st_size))
    return tuple(token)


class PersonaLoader:
    """按「中文显示名」加载人设；同一进程内按 mtime 自动失效。"""

    def __init__(self, characters_dir: Optional[str | Path] = None) -> None:
        base = Path(characters_dir) if characters_dir else _app_root() / DEFAULT_CHARACTERS_DIR
        self.characters_dir = base if base.is_absolute() else _app_root() / base
        self._cache: Dict[str, Tuple[Tuple[Tuple[str, int, int], ...], PersonaText]] = {}
        self._display_cache: Optional[Dict[str, str]] = None

    # -- 角色 id → 显示名 ---------------------------------------------------
    def display_for(self, character: str) -> str:
        """``mashiro`` → ``仓田真白``。

        映射源是 ``resources/outfit.json``（``characters.<id>.display``）。
        这份文件不在工作区时，退化为「把 id 当显示名试一次」——**不硬编码 62 条**。
        """
        key = str(character or "").strip()
        if not key:
            return ""
        mapping = self._display_map()
        if key in mapping:
            return mapping[key]
        if (self.characters_dir / key).is_dir():
            return key
        if key.lower() in V1_CHARACTER_ALIASES:
            return V1_CHARACTER_ALIASES[key.lower()]
        return key

    def _display_map(self) -> Dict[str, str]:
        if self._display_cache is not None:
            return self._display_cache
        mapping: Dict[str, str] = {}
        outfit = _app_root() / "resources" / "outfit.json"
        if outfit.exists():
            try:
                import json

                data = json.loads(outfit.read_text(encoding="utf-8"))
                chars = data.get("characters") or {}
                for cid, info in chars.items():
                    display = str((info or {}).get("display") or "").strip()
                    if display:
                        mapping[str(cid)] = display
            except Exception as exc:                 # noqa: BLE001
                log.warning("outfit.json 读取失败（忽略）：%s", exc)
        self._display_cache = mapping
        return mapping

    # -- 加载 ---------------------------------------------------------------
    def load(self, display: str) -> PersonaText:
        name = str(display or "").strip()
        if not name:
            raise PersonaNotFound("人设加载失败：没有指定显示名")
        directory = self.characters_dir / name
        if not directory.is_dir():
            raise PersonaNotFound(self._not_found_message(name, directory))
        token = _stat_token(directory)
        if not token:
            raise PersonaNotFound("人设目录里没有 .md 文件：%s" % directory)

        cached = self._cache.get(name)
        if cached is not None and cached[0] == token:
            return cached[1]

        parts: List[str] = []
        files: List[str] = []
        for filename, _mtime, _size in token:
            path = directory / filename
            parts.append(path.read_text(encoding="utf-8"))
            files.append(filename)
        text = "\n\n".join(parts)
        fingerprint = hashlib.sha256(
            "\x00".join("%s:%d:%d" % item for item in token).encode("utf-8")
        ).hexdigest()[:8]
        persona = PersonaText(
            display=name,
            text=text,
            files=tuple(files),
            chars=len(text),
            fingerprint=fingerprint,
            directory=str(directory),
        )
        self._cache[name] = (token, persona)
        log.info("已加载：人设 %d 字 / 指纹 %s / %d 个文件（%s）",
                 persona.chars, persona.fingerprint, len(files), "、".join(files))
        return persona

    def load_for(self, character: str) -> PersonaText:
        return self.load(self.display_for(character))

    def list_characters(self) -> List[str]:
        if not self.characters_dir.is_dir():
            return []
        return sorted(p.name for p in self.characters_dir.iterdir() if p.is_dir())

    def invalidate(self) -> None:
        self._cache.clear()
        self._display_cache = None

    # -- 报错信息 -----------------------------------------------------------
    def _not_found_message(self, name: str, directory: Path) -> str:
        available = self.list_characters()
        preview = "、".join(available[:6]) or "（空）"
        return (
            "找不到人设目录：%s\n"
            "  期望结构：resources/characters/<中文显示名>/{A_*.md, soul.md}\n"
            "  现有目录：%s%s"
            % (directory, preview, " …" if len(available) > 6 else "")
        )
