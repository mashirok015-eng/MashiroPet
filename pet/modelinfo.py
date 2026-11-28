"""模型清单：把 `model.json` / `*.model3.json` 读成 bridge 能用的纯数据。

为什么单独一层：`pet/bridge.py` 要能在**没有文件系统**的测试里跑（喂假清单），
所以「读盘」与「组消息」分开。读盘复用 S1 的 `shared.paths`（目录与 ``.zst::member`` 两种都支持）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared import paths

from .naming import build_motion_groups

__all__ = ["ModelManifest", "load_manifest", "list_costumes", "costume_has_model"]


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

    - **以文件夹名作为服装名**（即右键菜单项名），按名字排序；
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
