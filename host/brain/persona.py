"""人设加载：**pet 原生结构**（``resources/characters/<中文显示名>/``）。

规则（照 ``ARCHITECTURE.md`` §10.1 / ``persona-notes.md``，一条都不许改）
-----------------------------------------------------------------------
1. 拼接顺序固定：``A_*.md``（文件名排序）→ ``soul.md`` → 其它 md（告警后追加）
   → ``用户信息.md``（**永远最后**，用户个人化只追加、不改原人设）；
2. 拼接结果**放在 system prompt 最前**（前缀缓存 + 人设保真），不 strip；
3. 缓存键含每个文件的 ``(path, mtime_ns, size)`` → **改 md 不重启也生效**；
4. 只做拼接，不重排、不合并、不删节 —— 人设是既有资产，加内容只能追加在末尾。

P1-2 预算（2026-12-01）
-----------------------
* ``persona.max_chars``（默认 12,000）：``A_*.md + soul.md`` 拼接后的上限。
  超限**只告警、绝不裁剪 A/soul**；此时直接拒绝 ``用户信息.md``（否则只会更大）。
* ``persona.user_info_max_chars``（默认 2,000）：``用户信息.md`` 单文件上限，
  超限只截断这个用户文件，A/soul 一字不动。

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

#: 人设文件约定（selfcheck 也按这一套验收）。
A_PREFIX = "A_"
SOUL_FILENAME = "soul.md"
USER_INFO_FILENAME = "用户信息.md"

#: ``A_*.md + soul.md`` 拼接后的字符上限（P1-2）。真白当前 9,053 字，默认 12,000 留余量。
DEFAULT_PERSONA_MAX_CHARS = 12000
#: ``用户信息.md`` 单文件上限（P1-2）。超限截断用户文件，A/soul 不动。
DEFAULT_USER_INFO_MAX_CHARS = 2000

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
    #: P1-2/P1-3：可读告警（缺 A_/多个 A_/多余 md/用户信息超限），空 = 一切正常。
    warnings: Tuple[str, ...] = ()
    #: ``用户信息.md`` 实际进入 system 的字符数（0 = 没放/被拒绝）。
    user_info_chars: int = 0
    #: ``用户信息.md`` 是否被截断（``user_info_chars`` 会等于上限）。
    truncated_user_info: bool = False

    def first_segment(self) -> str:
        """system 的第一段就是它（自证：逐字相等，不 strip）。"""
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


def _ordered_files(directory: Path) -> Tuple[List[str], List[str]]:
    """返回 ``(拼接顺序, 多余的 md)``：A_* → soul.md → 多余 md → 用户信息.md。"""
    names = sorted(p.name for p in directory.glob("*.md"))
    a_files = [n for n in names if n.startswith(A_PREFIX) and n.endswith(".md")]
    soul = [n for n in names if n == SOUL_FILENAME]
    user_info = [n for n in names if n == USER_INFO_FILENAME]
    known = set(a_files) | set(soul) | set(user_info)
    extras = [n for n in names if n not in known]
    return a_files + soul + extras + user_info, extras


class PersonaLoader:
    """按「中文显示名」加载人设；同一进程内按 mtime 自动失效。"""

    def __init__(
        self,
        characters_dir: Optional[str | Path] = None,
        *,
        cfg: object = None,
        max_chars: Optional[int] = None,
        user_info_max_chars: Optional[int] = None,
    ) -> None:
        base = Path(characters_dir) if characters_dir else _app_root() / DEFAULT_CHARACTERS_DIR
        self.characters_dir = base if base.is_absolute() else _app_root() / base
        self._cache: Dict[str, Tuple[Tuple[Tuple[str, int, int], ...], PersonaText]] = {}
        self._display_cache: Optional[Dict[str, str]] = None
        #: 可选的 ConfigManager（只读 persona.max_chars / persona.user_info_max_chars）。
        #: 不传就用模块默认值 —— 默认行为与旧版一致，且上限一定生效。
        self._cfg = cfg
        self._max_chars_override = max_chars
        self._user_info_max_chars_override = user_info_max_chars

    # -- 预算 ---------------------------------------------------------------
    def _limit(self, key: str, default: int, override: Optional[int]) -> int:
        if override is not None:
            try:
                value = int(override)
            except (TypeError, ValueError):
                value = default
        elif self._cfg is not None:
            try:
                value = int(self._cfg.get(key, default) or default)      # type: ignore[attr-defined]
            except Exception:                                                 # noqa: BLE001
                value = default
        else:
            value = default
        return value if value > 0 else default

    @property
    def max_chars(self) -> int:
        return self._limit("persona.max_chars", DEFAULT_PERSONA_MAX_CHARS, self._max_chars_override)

    @property
    def user_info_max_chars(self) -> int:
        return self._limit("persona.user_info_max_chars", DEFAULT_USER_INFO_MAX_CHARS,
                           self._user_info_max_chars_override)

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

        ordered, extras = _ordered_files(directory)
        a_files = [n for n in ordered if n.startswith(A_PREFIX) and n.endswith(".md")]
        texts: Dict[str, str] = {}
        for filename in ordered:
            texts[filename] = (directory / filename).read_text(encoding="utf-8")

        warnings: List[str] = []
        if not a_files:
            warnings.append("缺少 A_*.md：%s 只有 %s；system 第一段将没有客观档案"
                            % (directory, "、".join(ordered) or "（空）"))
        elif len(a_files) > 1:
            warnings.append("有多个 A_*.md（按文件名顺序全部拼接）：%s" % "、".join(a_files))
        if SOUL_FILENAME not in texts:
            warnings.append("缺少 soul.md：%s（只有 %s）" % (directory, "、".join(ordered)))
        if extras:
            warnings.append("多余的人设 md（已按顺序追加，请确认）：%s" % "、".join(extras))
        for message in warnings:
            log.warning("人设加载告警：%s", message)

        base_files = [n for n in ordered if n != USER_INFO_FILENAME]
        base_text = "\n\n".join(texts[n] for n in base_files)
        base_chars = len(base_text)
        max_chars = self.max_chars
        user_info_max_chars = self.user_info_max_chars

        files: List[str] = list(base_files)
        user_info_chars = 0
        truncated_user_info = False
        text = base_text
        raw_user_info = texts.get(USER_INFO_FILENAME, "")

        if raw_user_info.strip():
            if base_chars > max_chars:
                message = (
                    "人设 A+soul 拼接后 %d 字，超过 persona.max_chars=%d："
                    "**不裁剪人设**，拒绝用户文件 %s（%d 字）"
                    % (base_chars, max_chars, USER_INFO_FILENAME, len(raw_user_info))
                )
                warnings.append(message)
                log.warning("人设预算：%s", message)
            else:
                if len(raw_user_info) > user_info_max_chars:
                    kept = raw_user_info[:user_info_max_chars]
                    message = (
                        "用户文件 %s %d 字，超过 persona.user_info_max_chars=%d："
                        "已截断到 %d 字（A/soul 一字未动）"
                        % (USER_INFO_FILENAME, len(raw_user_info), user_info_max_chars, len(kept))
                    )
                    warnings.append(message)
                    log.warning("人设预算：%s", message)
                    raw_user_info = kept
                    truncated_user_info = True
                user_info_chars = len(raw_user_info)
                files.append(USER_INFO_FILENAME)
                text = base_text + "\n\n" + raw_user_info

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
            warnings=tuple(warnings),
            user_info_chars=user_info_chars,
            truncated_user_info=truncated_user_info,
        )
        self._cache[name] = (token, persona)
        log.info("已加载：人设 %d 字（A/soul %d + 用户 %d）/ 指纹 %s / %d 个文件（%s）",
                 persona.chars, base_chars, user_info_chars, persona.fingerprint,
                 len(files), "、".join(files))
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
            "  期望结构：resources/characters/<中文显示名>/{A_*.md, soul.md, 可选 用户信息.md}\n"
            "  现有目录：%s%s"
            % (directory, preview, " …" if len(available) > 6 else "")
        )
