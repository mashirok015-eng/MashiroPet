# -*- coding: utf-8 -*-
"""V2（可选）PyInstaller 便携版：预检 / 计划 / spec 生成。

**V2 当前只交付"可检可计划"，未实际构建**。原因（设计文档 §7）：

* 打包机需要完整运行依赖（PySide6 / lupa / PyOpenGL / …），本仓库不含模型素材；
* 冻结后有两处**必须改的应用代码**（``shared/paths.app_root``、``host/integrate._spawn_pet``）；
* 单实例守卫目前在 ``run.cmd``（PowerShell 查进程名），冻结后要换 named mutex。

``portable check`` 会明确输出这些 blocker；``portable spec`` 生成 onedir 双 exe 的
spec 草稿（补完代码修改后再用）。所有检查都可注入 ``module_probe``，便于离线单测。
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from pathlib import Path
from typing import Any, Callable

from .jsonio import REPO_ROOT

__all__ = [
    "portable_check",
    "portable_plan",
    "portable_spec_text",
]

#: 便携版需要的模块（名称, 用途, 是否必须有）
REQUIRED_MODULES: tuple[tuple[str, str, bool], ...] = (
    ("PySide6", "Qt 界面（托盘/聊天窗）", True),
    ("OpenGL", "Live2D OpenGL 渲染", True),
    ("lupa", "Live2D LuaJIT 运行时", True),
    ("lupa.luajit21", "LuaJIT 21 ABI（require('ffi') 依赖）", True),
    ("numpy", "图像/数值", True),
    ("PIL", "贴图预处理", True),
    ("zstandard", ".zst 模型归档", True),
    ("sounddevice", "音频输出（语音）", True),
    ("soundfile", "音频读写（语音）", True),
    ("requests", "LLM / HTTP（含 TTS 探针）", True),
    ("faster_whisper", "ASR 回退后端（可选）", False),
    ("sherpa_onnx", "KWS 唤醒词（可选）", False),
    ("onnxruntime", "silero-VAD / KWS（可选）", False),
    ("PyInstaller", "冻结打包（构建机）", False),
)

#: V2 探索期识别出的 4 个冻结差异；2026-11-28 **已全部实现**（保留 id 便于自检/追溯）。
CODE_BLOCKERS: tuple[dict[str, str], ...] = (
    {
        "id": "app-root",
        "file": "shared/paths.py",
        "detail": "已实现：app_root() 冻结感知（sys.frozen → exe 目录；MASHIRO_APP_ROOT 覆盖）；"
                  "bundle_root() 指向 _MEIPASS 供随包 Lua 数据使用。",
    },
    {
        "id": "spawn-pet",
        "file": "host/integrate.py",
        "detail": "已实现：Integration.pet_command() 冻结时拉起同目录 MashiroPetPet.exe；"
                  "源码模式仍用 venv python + pet/main.py。",
    },
    {
        "id": "single-instance",
        "file": "shared/single_instance.py",
        "detail": "已实现：CreateMutexW 命名互斥量（默认仅冻结形态启用；MASHIRO_SINGLE_INSTANCE 可强制/关闭），"
                  "双开弹窗提示并退出。",
    },
    {
        "id": "external-assets",
        "file": "packaging/",
        "detail": "已实现：onedir 只带代码/依赖/Lua 数据；resources/、config.json、_data/ 全部外置到 exe 同级；"
                  "首次配置向导负责 API key 与资源包导入。",
    },
)

ModuleProbe = Callable[[str], bool]


def _default_probe(name: str) -> bool:
    try:
        if name == "lupa.luajit21":
            return importlib.util.find_spec("lupa.luajit21") is not None
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _add(checks: list[dict[str, str]], name: str, status: str, detail: str = "") -> None:
    checks.append({"name": name, "status": status, "detail": detail})


def portable_check(
    root: str | Path | None = None,
    *,
    module_probe: ModuleProbe | None = None,
    python_executable: str | Path | None = None,
) -> dict[str, Any]:
    """便携版构建预检。status: ok / warn / fail；``ok`` = 没有 fail。"""
    repo = Path(root) if root is not None else REPO_ROOT
    probe = module_probe or _default_probe
    exe = Path(python_executable) if python_executable is not None else Path(sys.executable)
    checks: list[dict[str, str]] = []

    version = sys.version_info
    _add(
        checks,
        "python",
        "ok" if version[:2] == (3, 12) else "fail",
        f"{version.major}.{version.minor}.{version.micro}（要求 3.12）",
    )
    _add(
        checks,
        "windows",
        "ok" if platform.system() == "Windows" else "fail",
        platform.platform(),
    )
    venv_cfg = exe.parent.parent / "pyvenv.cfg"
    _add(
        checks,
        "venv",
        "ok" if venv_cfg.is_file() else "warn",
        f"{exe}（{venv_cfg if venv_cfg.is_file() else '不是 venv 解释器'}）",
    )
    for name, purpose, required in REQUIRED_MODULES:
        present = bool(probe(name))
        status = "ok" if present else ("fail" if required else "warn")
        _add(checks, f"module:{name}", status, ("已安装" if present else "缺失") + f" · {purpose}")

    for relative, status_if_missing in (
        ("run.cmd", "fail"),
        ("config.example.json", "fail"),
        ("schemas/model-package.schema.json", "fail"),
        ("config.json", "warn"),
        ("resources/models_patched", "warn"),
        ("resources/tts/voices.json", "warn"),
    ):
        path = repo / relative
        _add(
            checks,
            f"repo:{relative}",
            "ok" if path.exists() else status_if_missing,
            str(path),
        )

    blockers = [dict(item) for item in CODE_BLOCKERS]
    failures = [item for item in checks if item["status"] == "fail"]
    return {
        "ok": not failures,
        "root": str(repo),
        "checks": checks,
        "blockers": blockers,
        "notes": [
            "V2 未实际构建：需先补完 blockers 里的 4 处代码/约定修改。",
            "构建机需先装全 requirements + PyInstaller（本工具不联网、不代装）。",
            "模型素材/权重不进 onedir，随便携目录外置分发。",
        ],
        "failures": failures,
    }


def portable_plan(root: str | Path | None = None) -> str:
    repo = Path(root) if root is not None else REPO_ROOT
    lines = [
        "# PyInstaller 便携版构建计划（代码侧已实现，2026-11-28）",
        "",
        f"仓库：`{repo}`",
        "",
        "## 1. 代码侧冻结支持（已完成）",
        "",
    ]
    for item in CODE_BLOCKERS:
        lines.append(f"- [x] **{item['id']}**（`{item['file']}`）：{item['detail']}")
    lines += [
        "",
        "## 2. 冻结（onedir，三个 exe）",
        "",
        "```powershell",
        ".venv\\Scripts\\python.exe -m pip install pyinstaller",
        ".venv\\Scripts\\python.exe tools\\pack.py portable spec --out packaging\\MashiroPet.spec --force",
        ".venv\\Scripts\\pyinstaller.exe --noconfirm --clean --distpath dist\\portable packaging\\MashiroPet.spec",
        "powershell -NoProfile -ExecutionPolicy Bypass -File .\\packaging\\stage_portable.ps1 -Version 1.0.0",
        "```",
        "",
        "产出 `dist/portable/MashiroPet/`：`MashiroPet.exe`（host/UI）+ `MashiroPetPet.exe`（pet）"
        "+ `MashiroPetSetup.exe`（首次配置向导）+ `_internal/`；"
        "`stage_portable.ps1` 再组装 `resources/` 骨架、启动器、指南并打成 "
        "`dist/release/MashiroPet-<version>-win64-portable.zip`。",
        "",
        "## 3. 验收",
        "",
        "- [ ] 双击 `MashiroPet.exe`：无 console 窗口，托盘/桌宠/聊天窗出现；",
        "- [ ] `MashiroPetPet.exe` 由 host 拉起且端口/token 与源码模式一致；",
        "- [ ] `MashiroPetSetup.exe`：填 key 能测通、能导入模型包/语音包/ASR；",
        "- [ ] 双开被 named mutex 挡住；",
        "- [ ] `_data/logs/` 在便携目录内落盘，退出后无残留临时进程。",
        "",
        "## 4. 发布前",
        "",
        "- [ ] 体积/压缩包方案（模型/语音由 Release 资源包另发，便携包只含代码+依赖）；",
        "- [ ] 版权与 GPL 合规（NOTICE/LICENSE 随包）、杀软误报评估；",
        "- [ ] 发布/推送由用户决定（见 docs/GITHUB-RELEASE-GUIDE.md）。",
    ]
    return "\n".join(lines) + "\n"


def portable_spec_text(root: str | Path | None = None) -> str:
    """生成 PyInstaller onedir spec：3 个 exe（MashiroPet / MashiroPetPet / MashiroPetSetup）。

    代码侧 blocker 已实现（见 ``docs/progress-packaging.md`` §9）；
    资源/配置/``_data`` 外置到 COLLECT 同级目录。
    """
    repo = Path(root) if root is not None else REPO_ROOT
    return f'''# -*- mode: python ; coding: utf-8 -*-
"""MashiroPet 便携版（PyInstaller onedir，三个 exe）。

由 `python tools/pack.py portable spec` 生成。
* MashiroPet.exe       —— host：托盘 + 聊天窗 + 总线（拉起 pet）
* MashiroPetPet.exe    —— pet：Live2D 渲染子进程
* MashiroPetSetup.exe  —— 首次配置向导（API key / 导入资源包 / 状态检查）

外置约定（构建后放到 COLLECT 同级）：resources/  config.json  _data/
仓库：{repo}
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(r"{repo}")
sys.path.insert(0, str(ROOT))
RENDER = ROOT / "pet" / "render"

# Lua 引擎（只读随包数据）必须进 _MEIPASS；schemas 供配置向导校验资源包；
# 模型/语音/配置不打包（外置）
datas = [
    (str(ROOT / "pet" / "third_party" / "live2d-v2-lua"), "pet/third_party/live2d-v2-lua"),
    (str(ROOT / "pet" / "render" / "custom_hit_area_state.lua"), "pet/render"),
    (str(ROOT / "schemas"), "schemas"),
]
try:
    datas += collect_data_files("sounddevice")   # PortAudio DLL
except Exception:
    pass
try:
    datas += collect_data_files("lupa")
except Exception:
    pass

HIDDEN = [
    "lupa.luajit21", "zstandard", "sounddevice", "soundfile",
    "PIL", "numpy", "OpenGL", "requests",
    "shared.single_instance", "shared.paths",
    "live2d_lua_adapter_base", "live2d_lua_source_patch",
    "live2d_quality", "platform_patch", "zst_model_archive",
    "tools.packaging.models", "tools.packaging.voices",
    "tools.packaging.archive", "tools.packaging.jsonio",
    "tools.packaging.schema", "tools.packaging.report",
]
try:
    HIDDEN += collect_submodules("lupa")
except Exception:
    pass
EXCLUDES = ["matplotlib", "pytest", "IPython"]
PATCH = [str(ROOT), str(RENDER)]
DATAS = datas

a_host = Analysis(
    [str(ROOT / "host" / "main.py")],
    pathex=PATCH, datas=DATAS, hiddenimports=HIDDEN, excludes=EXCLUDES,
    noarchive=False,
)
a_pet = Analysis(
    [str(ROOT / "pet" / "main.py")],
    pathex=PATCH, datas=DATAS, hiddenimports=HIDDEN, excludes=EXCLUDES,
    noarchive=False,
)
a_setup = Analysis(
    [str(ROOT / "tools" / "portable_setup.py")],
    pathex=PATCH, datas=[], hiddenimports=HIDDEN, excludes=EXCLUDES,
    noarchive=False,
)

pyz_host = PYZ(a_host.pure)
pyz_pet = PYZ(a_pet.pure)
pyz_setup = PYZ(a_setup.pure)

exe_host = EXE(
    pyz_host, a_host.scripts, [],
    exclude_binaries=True, name="MashiroPet", console=False,
    disable_windowed_traceback=False,
)
exe_pet = EXE(
    pyz_pet, a_pet.scripts, [],
    exclude_binaries=True, name="MashiroPetPet", console=False,
    disable_windowed_traceback=False,
)
exe_setup = EXE(
    pyz_setup, a_setup.scripts, [],
    exclude_binaries=True, name="MashiroPetSetup", console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe_host, a_host.binaries, a_host.datas,
    exe_pet, a_pet.binaries, a_pet.datas,
    exe_setup, a_setup.binaries, a_setup.datas,
    strip=False, upx=False, name="MashiroPet",
)
'''

