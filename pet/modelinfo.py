"""模型清单：把 `model.json` / `*.model3.json` 读成 bridge 能用的纯数据。

为什么单独一层：`pet/bridge.py` 要能在**没有文件系统**的测试里跑（喂假清单），
所以「读盘」与「组消息」分开。读盘复用 S1 的 `shared.paths`（目录与 ``.zst::member`` 两种都支持）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared import paths

from .naming import build_motion_groups

log = logging.getLogger("pet.modelinfo")

#: 服装 slug → 中文显示名（按角色分组；缺失时回落 slug，见 :func:`list_costume_entries`）
OUTFIT_PATH = "resources/outfit.json"

__all__ = [
    "CostumeEntry",
    "ModelManifest",
    "OUTFIT_PATH",
    "load_manifest",
    "load_outfit_labels",
    "list_costumes",
    "list_costume_entries",
    "costume_has_model",
]


@dataclass(frozen=True, slots=True)
class ModelManifest:
    """一个模型的静态信息（加载成功后不再变）。"""

    character: str
    costume: str
    model_path: str
    model_format: str
    motion_names: tuple[str, ...]
    expression_names: tuple[str, ...]
    hit_areas: tuple[str, ...]

    @property
    def motion_groups(self) -> dict[str, list[str]]:
        """契约 §2.6 的 ``pet.ready.motion_groups``（每次算一次，模型静态所以很便宜）。"""
        return build_motion_groups(self.motion_names)

    def ready_payload(self) -> dict[str, Any]:
        """喂给 ``contracts.pet_ready(...)`` 的关键字参数。"""
        return {
            "character": self.character,
            "model_path": self.model_path,
            "model_format": self.model_format,
            "motion_names": list(self.motion_names),
            "expression_names": list(self.expression_names),
            "hit_areas": list(self.hit_areas),
            "motion_groups": self.motion_groups,
        }


@dataclass(frozen=True, slots=True)
class CostumeEntry:
    """换装菜单的一项：**slug 是身份、label 是显示名**。

    ``fallback=True`` 表示 ``outfit.json`` 里没有可用中文名（缺失 / 空串 / 与 slug 相同），
    此时 ``label == slug``，并已由 :func:`list_costume_entries` 记录 warning。
    """

    slug: str
    label: str
    fallback: bool = False


def load_outfit_labels(
    character: str,
    outfit_path: str = OUTFIT_PATH,
) -> dict[str, str]:
    """读 ``resources/outfit.json`` 里某个角色的 ``slug → 中文名``。

    只读、容错：文件缺失 / JSON 坏了 / 没有该角色 / 字段类型不对 → 返回空 dict
    （换装菜单仍可用，显示回落 slug；不抛异常）。本函数不负责回落与告警，
    回落逻辑在 :func:`list_costume_entries`，这样「显示名」与「缺失诊断」只有一处。
    """
    path = paths.resolve(outfit_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("服装标签文件不存在：%s（菜单将回落显示 slug）", path)
        return {}
    except Exception:                                  # noqa: BLE001 - 坏文件不能拖垮换装菜单
        log.exception("读取服装标签文件失败：%s（菜单将回落显示 slug）", path)
        return {}
    characters = raw.get("characters") if isinstance(raw, dict) else None
    node = characters.get(str(character)) if isinstance(characters, dict) else None
    costumes = node.get("costumes") if isinstance(node, dict) else None
    if not isinstance(costumes, dict):
        return {}
    return {
        str(slug): str(label)
        for slug, label in costumes.items()
        if isinstance(slug, str) and isinstance(label, str)
    }


def load_manifest(
    character: str,
    costume: str,
    models_dir: str = "resources/models",
) -> ModelManifest:
    """按 ``<models_dir>/<character>/<costume>/`` 找清单并解析。

    找不到 / 读不了都抛 :class:`SystemExit` 里的信息改成普通异常（由 pet 进程转成
    ``pet.error{model_load_failed, fatal:true}``，D-001 第 3 条要求不许静默退出）。
    """
    candidates = paths.model_candidates(character, costume, models_dir)
    if not candidates:
        raise FileNotFoundError(
            f"找不到模型清单：{models_dir}/{character}/{costume}/model.json"
            f"（或 *.model3.json / {character}.zst::{costume}/model.json）"
        )
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            raw = paths.parse_model_manifest(candidate)
        except Exception as exc:                      # noqa: BLE001
            last_error = exc
            continue
        return ModelManifest(
            character=character,
            costume=costume,
            model_path=str(candidate),
            model_format=str(raw["format"]),
            motion_names=tuple(raw["motion_names"]),
            expression_names=tuple(raw["expression_names"]),
            hit_areas=tuple(raw["hit_areas"]),
        )
    raise FileNotFoundError(f"模型清单都读不了：{candidates}（最后一次错误：{last_error}）")


def costume_has_model(
    character: str,
    costume: str,
    models_dir: str = "resources/models",
) -> bool:
    """``<models_dir>/<character>/<costume>/`` 下是否有可解析的清单（目录或 .zst 归档都算）。"""
    try:
        return bool(paths.model_candidates(character, costume, models_dir))
    except Exception:                                  # noqa: BLE001
        return False


def list_costumes(
    character: str,
    models_dir: str = "resources/models",
) -> list[str]:
    """列出 ``<models_dir>/<character>/`` 下**带 model.json（或 *.model3.json）的服装文件夹名**。

    - **以文件夹名为 slug**（即换装身份；菜单显示名走 :func:`list_costume_entries`），按名字排序；
    - 跟随 symlink / Windows junction（本仓库大量服装是指向 `dig/models` 的联接）；
    - 目录不存在 / 读不了 → 返回空列表（不抛：换装菜单要能降级显示）。
    """
    try:
        base = Path(paths.resolve(models_dir))
    except Exception:                                  # noqa: BLE001
        return []
    character_dir = base / str(character)
    if not character_dir.is_dir():
        return []
    out: list[str] = []
    try:
        entries = sorted(character_dir.iterdir(), key=lambda p: p.name.lower())
    except Exception:                                  # noqa: BLE001
        return []
    for entry in entries:
        try:
            if not entry.is_dir():
                continue
            if (entry / "model.json").is_file() or any(entry.glob("*.model3.json")):
                out.append(entry.name)
        except Exception:                              # noqa: BLE001
            continue
    return out


def list_costume_entries(
    character: str,
    models_dir: str = "resources/models",
    outfit_path: str = OUTFIT_PATH,
) -> list[CostumeEntry]:
    """换装菜单条目：顺序与 :func:`list_costumes` 完全一致，``label`` 取 ``outfit.json``。

    显示名规则（平台无关、只在这里实现一次）::

        label = outfit_labels.get(slug) 且非空且 != slug
        → 显示中文名
        否则 → label = slug（**不把 slug 当中文名**），并 warning 一次

    这样「目录改名 / 新模型没登记 / 标签误填成 slug」都不会让菜单空白或显示 ``None``；
    warning 会带上 character/slug，便于补 ``resources/outfit.json``。
    ``list_costumes`` 保持只返回 slug，供换装回调 / 安装/打包等非显示路径使用。
    """
    labels = load_outfit_labels(character, outfit_path)
    entries: list[CostumeEntry] = []
    missing: list[str] = []
    for slug in list_costumes(character, models_dir):
        raw = labels.get(slug)
        label = raw.strip() if isinstance(raw, str) else ""
        if not label or label == slug:
            missing.append(slug)
            entries.append(CostumeEntry(slug=slug, label=slug, fallback=True))
        else:
            entries.append(CostumeEntry(slug=slug, label=label))
    if missing:
        log.warning(
            "服装缺中文标签（回落显示 slug）：character=%s，共 %d 套：%s；请补 %s",
            character,
            len(missing),
            ", ".join(missing),
            outfit_path,
        )
    return entries
