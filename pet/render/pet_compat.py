"""移植接缝：替代 BandoriPet 的 ``process_utils``（本项目只需要 3 个函数）。

为什么单独一个模块而不是搬 `process_utils.py`：
    原文件 632 行，绝大部分是「打包成 exe 后的运行时路径修正 / DLL 目录 /
    stderr tee / 单实例锁」，与我们无关；我们需要的是它里面的 3 个小工具。
    把这 3 个抽出来，**移植件的 diff 就只剩 import 的那两行**，
    比搬整个文件更容易在将来换引擎时对照（见 `docs/port-notes.md` §4.2）。

对应关系（源码 → 本文件）：
    process_utils.app_base_dir()   → app_base_dir()     语义改为「pet 包根目录」
    process_utils.app_data_dir()   → app_data_dir()     同上（我们不区分 data 目录）
    process_utils.interaction_trace() → interaction_trace()   行为完全一致（同一个环境变量开关）
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

#: 与 BandoriPet 同名，方便直接用它的调试习惯：设成 1 就开始打交互 trace。
INTERACTION_TRACE_ENV = "BANDORI_PET_INTERACTION_TRACE"

from shared.paths import app_root as _shared_app_root, bundle_root as _shared_bundle_root

#: 随 exe 打包的 pet 包根（源码=仓库/pet；冻结=_MEIPASS/pet）——Lua 引擎等只读数据
PET_ROOT = _shared_bundle_root() / "pet"
#: 外部资源根（resources/、_data/、config.json；源码=仓库根；冻结=exe 同级目录）
APP_ROOT = _shared_app_root()


def app_base_dir() -> Path:
    """``app/pet`` —— 移植件把它当作「资源根」的基准。

    源码里它是 exe 所在目录；我们固定为包根，避免受 cwd / 打包形态影响。
    """
    return PET_ROOT


def app_data_dir() -> Path:
    """可写的运行期数据目录（v1 用 ``app/_data``，不存在就建）。"""
    path = APP_ROOT / "_data"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return path
    return path


def interaction_trace(component: str, event: str, **fields) -> None:
    """与源码逐字一致：默认静默，仅当环境变量打开时往 stderr 打一行 JSON。"""
    if os.environ.get(INTERACTION_TRACE_ENV, "").strip().lower() not in {
        "1", "true", "yes", "on",
    }:
        return
    payload = {
        "t": round(time.monotonic(), 6),
        "pid": os.getpid(),
        "component": str(component),
        "event": str(event),
        **fields,
    }
    print(
        "[interaction] " + json.dumps(payload, ensure_ascii=False, default=str),
        file=sys.stderr,
        flush=True,
    )


def model_roots() -> set[Path]:
    """允许被渲染器读取的模型目录（白名单）。
    BandoriPet 的 `_safe_model_file_path()` 只认 ``MODELS_DIR`` / ``MODELS_DIR_USER``，
    而我们的模型目录来自配置（D-009：``models_dir = D:/mashiro dsh/dig/models``，
    在 ``app/resources`` 之外），两者一开始对不上 → 真渲染器一加载就会抛
    ``ValueError: outside models directories``。

    这里把「配置里的 models_dir」+「app/resources/models」+「app/_data/models」
    一起作为白名单返回；`_safe_model_file_path()` 拿它求并集，仍然拒绝其它路径
    （白名单语义没被放宽成「任意路径」）。
    """
    roots: set[Path] = {APP_ROOT / "resources" / "models", APP_ROOT / "_data" / "models"}
    try:                                                # 惰性 import：避免循环依赖
        from shared.config import ConfigManager

        configured = str(ConfigManager().get("models.models_dir", "") or "").strip()
    except Exception:                                   # noqa: BLE001
        configured = ""
    if configured:
        from shared.paths import resolve

        roots.add(Path(resolve(configured)))
    resolved: set[Path] = set()
    for root in roots:
        try:
            resolved.add(root.resolve())
        except OSError:
            continue
    return resolved


def model_roots_raw() -> set[Path]:
    """未解析 symlink/junction 的模型根（task-38）。

    背景（用户 2026-11-27 真机）：`resources/models_patched/mashiro/` 下多数服装是 Windows
    **junction**，真实目标在 `dig/models/...`（不在 models_dir 内）。渲染器的
    ``_safe_model_file_path()`` 若只按 ``Path.resolve()`` 后的真实路径比白名单，junction 服装会被
    「outside models directories」拒绝 → pet 崩溃。

    这里返回**词法**（``os.path.abspath``，不解析链接）的模型根集合：调用方用它做第二重放行
    （词法路径在可信模型根内 → 允许；``..`` 在 abspath 时已规整，真正越权路径仍被拒绝）。
    """
    roots: set[Path] = {APP_ROOT / "resources" / "models", APP_ROOT / "_data" / "models"}
    try:                                                # 惰性 import：避免循环依赖
        from shared.config import ConfigManager

        configured = str(ConfigManager().get("models.models_dir", "") or "").strip()
    except Exception:                                   # noqa: BLE001
        configured = ""
    if configured:
        from shared.paths import resolve

        roots.add(Path(resolve(configured)))
    return {Path(os.path.abspath(root)) for root in roots}
