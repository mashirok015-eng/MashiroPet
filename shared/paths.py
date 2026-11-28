"""路径与资源解析：目录形式 / ``.zst::member`` 虚拟路径。

模型来源（v1 先这么用）
----------------------
``dig/models/mashiro/<costume>/model.json``（已解包的真白 58 套）
或 ``models/mashiro.zst::<costume>/model.json``（tar.zst + 首成员索引）。

只依赖标准库；读 ``.zst`` 时才需要 ``zstandard``（缺了给明确报错，不静默）。
"""

from __future__ import annotations

import json
import os
import sys
import tarfile
from pathlib import Path
from typing import Any

VIRTUAL_SEP = "::"
INDEX_MEMBER = ".bandori_zst_index.json"


# --------------------------------------------------------------------------- #
# 根目录
# --------------------------------------------------------------------------- #
def app_root() -> Path:
    """**外部资源根**（可写运行数据、``resources/``、``config.json`` 所在目录）。

    三种形态（PyInstaller 便携版见 ``docs/design-packaging.md`` §7）：
    * 环境变量 ``MASHIRO_APP_ROOT`` → 显式指定（测试/特殊部署）；
    * 冻结（``sys.frozen``）→ **exe 所在目录**（onedir 外壳；不是 ``_internal/``）；
    * 源码运行 → 仓库根（本文件在 ``<root>/shared/paths.py``）。
    """
    override = os.environ.get("MASHIRO_APP_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def bundle_root() -> Path:
    """**打包内置资源根**（PyInstaller ``_MEIPASS``；源码 = 仓库根）。

    仅用于随 exe 一起打包的只读数据（如 ``pet/third_party/live2d-v2-lua``）；
    不要拿它找模型/配置/日志（那些在 :func:`app_root`）。
    """
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[1]


def resources_dir() -> Path:
    return app_root() / "resources"


def docs_dir() -> Path:
    return app_root() / "docs"


def resolve(path_like: str | os.PathLike[str]) -> Path:
    """相对路径按 app 根解析；绝对路径原样返回。"""
    p = Path(path_like)
    return p if p.is_absolute() else (app_root() / p)


# --------------------------------------------------------------------------- #
# 虚拟路径
# --------------------------------------------------------------------------- #
def is_virtual_path(path: str | os.PathLike[str]) -> bool:
    return VIRTUAL_SEP in str(path)


def split_virtual_path(path: str | os.PathLike[str]) -> tuple[str, str]:
    archive, _, member = str(path).partition(VIRTUAL_SEP)
    return archive, member.strip("/")


def make_virtual_path(archive: str | os.PathLike[str], member: str) -> str:
    return f"{resolve(archive)}::{member.strip('/')}"


def load_virtual_bytes(path: str | os.PathLike[str]) -> bytes:
    """从 ``tar.zst`` 里取一个成员（顺序扫一遍；大包靠上层缓存）。"""
    archive, member = split_virtual_path(path)
    try:
        import zstandard as zstd
    except ImportError as exc:                       # pragma: no cover
        raise RuntimeError(
            "读取 .zst 需要 zstandard：pip install zstandard"
        ) from exc
    with open(resolve(archive), "rb") as fh, zstd.ZstdDecompressor().stream_reader(fh) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for entry in tar:
                if entry.name == member:
                    extracted = tar.extractfile(entry)
                    return b"" if extracted is None else extracted.read()
            if member == INDEX_MEMBER:
                raise FileNotFoundError(f"index member missing in {archive}")
    raise FileNotFoundError(f"{member} not found in {archive}")


def read_text(path: str | os.PathLike[str], encoding: str = "utf-8") -> str:
    data = load_virtual_bytes(path) if is_virtual_path(path) else resolve(path).read_bytes()
    return data.decode(encoding)


def read_json(path: str | os.PathLike[str]) -> dict[str, Any]:
    return json.loads(read_text(path))


# --------------------------------------------------------------------------- #
# 模型清单（给 M0 骨架用：不渲染也能报出 motion/expression 列表）
# --------------------------------------------------------------------------- #
def model_candidates(character: str, costume: str, models_dir: str | os.PathLike[str] = "models") -> list[str]:
    """按优先级给出候选模型清单路径（目录优先，其次归档）。"""
    base = resolve(models_dir)
    out: list[str] = []
    costume_dir = base / character / costume
    for name in ("model.json",):
        if (costume_dir / name).exists():
            out.append(str(costume_dir / name))
    if costume_dir.is_dir():
        out.extend(str(p) for p in sorted(costume_dir.glob("*.model3.json")))
    archive = base / f"{character}.zst"
    if archive.exists():
        out.append(make_virtual_path(archive, f"{costume}/model.json"))
    return out


def parse_model_manifest(path: str | os.PathLike[str]) -> dict[str, Any]:
    """读出 ``format / motion_names / expression_names / hit_areas``。

    兼容 Cubism 2.1（``model.json``：``motions`` 是 dict、``expressions`` 是 list of {name}）
    与 Cubism 3/5（``*.model3.json``：``FileReferences.Motions/Expressions``）。
    """
    data = read_json(path)
    is_moc3 = str(path).lower().endswith(".model3.json") or "FileReferences" in data

    if is_moc3:
        refs = data.get("FileReferences") or {}
        motions = refs.get("Motions") or {}
        expressions = refs.get("Expressions") or []
        fmt = "moc3"
        hit_areas = ["head", "body"]
    else:
        motions = data.get("motions") or {}
        expressions = data.get("expressions") or []
        fmt = "moc"
        # Cubism 2.1 的键是扁平的 head_x/head_y/body_x/body_y
        hit_areas = sorted({k.rsplit("_", 1)[0] for k in (data.get("hit_areas_custom") or {})
                            if k.endswith(("_x", "_y"))}) or []

    motion_names = sorted(motions) if isinstance(motions, dict) else []
    expr_names: list[str] = []
    for item in expressions:
        if isinstance(item, dict):
            name = item.get("name") or item.get("Name") or ""
        else:
            name = str(item)
        if name:
            expr_names.append(str(name))

    return {
        "format": fmt,
        "motion_names": motion_names,
        "expression_names": sorted(set(expr_names)),
        "hit_areas": hit_areas,
    }


if __name__ == "__main__":
    print("app_root:", app_root())
    cand = model_candidates("mashiro", "casual-2023")
    print("candidates:", cand[:3])
    if cand:
        print("manifest:", {k: (v if not isinstance(v, list) else f"{len(v)} items")
                            for k, v in parse_model_manifest(cand[0]).items()})
