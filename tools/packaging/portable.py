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

#: V2 必须在应用代码里先解决的 blocker（冻结后的行为差异）
CODE_BLOCKERS: tuple[dict[str, str], ...] = (
    {
        "id": "app-root",
        "file": "shared/paths.py",
        "detail": "app_root() 用 Path(__file__).parents[1]；PyInstaller onedir 下会指到 _internal/。"
                  "需改为：sys.frozen 时用 exe 目录（或 MASHIRO_APP_ROOT 环境变量）。",
    },
    {
        "id": "spawn-pet",
        "file": "host/integrate.py",
        "detail": "_spawn_pet() 用 sys.executable + pet/main.py 拉起子进程。冻结后需改为"
                  " 同目录 pet 可执行文件（如 MashiroPetPet.exe），并保持参数/端口/token 不变。",
    },
    {
        "id": "single-instance",
        "file": "run.cmd",
        "detail": "单实例守卫是 run.cmd 里的 PowerShell 进程名匹配；便携版双击 exe 绕过它。"
                  "需改为 CreateMutexW named mutex（或 _data/host.lock + pid）。",
    },
    {
        "id": "external-assets",
        "file": "packaging/",
        "detail": "模型/语音/配置/_data 必须外置到 exe 同级目录（resources/、config.json、_data/）；"
                  "onedir 只带代码与依赖，模型素材几百 MB 不能进包。",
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
        "# V2 · PyInstaller 便携版构建计划（未实施）",
        "",
        f"仓库：`{repo}`",
        "",
        "## 1. 先补代码 blocker",
        "",
    ]
    for item in CODE_BLOCKERS:
        lines.append(f"- [ ] **{item['id']}**（`{item['file']}`）：{item['detail']}")
    lines += [
        "",
        "## 2. 冻结（onedir，双 exe）",
        "",
        "```powershell",
        ".venv\\Scripts\\python.exe -m pip install pyinstaller",
        ".venv\\Scripts\\python.exe tools\\pack.py portable spec --out packaging\\MashiroPet.spec",
        ".venv\\Scripts\\pyinstaller.exe --noconfirm --distpath dist\\portable packaging\\MashiroPet.spec",
        "```",
        "",
        "产出 `dist/portable/MashiroPet/`：`MashiroPet.exe`（host/UI）+ `MashiroPetPet.exe`（pet 子进程）"
        " + `_internal/` 依赖；同级放 `resources/`、`config.json`、`_data/`。",
        "",
        "## 3. 验收",
        "",
        "- [ ] 双击 `MashiroPet.exe`：无 console 窗口，托盘/桌宠/聊天窗出现；",
        "- [ ] `MashiroPetPet.exe` 由 host 拉起且端口/token 与源码模式一致；",
        "- [ ] 模型包/语音包分别 `model install` / `voice install` 后便携版能加载；",
        "- [ ] 双开被 named mutex 挡住；",
        "- [ ] `_data/logs/` 在便携目录内落盘，退出后无残留临时进程。",
        "",
        "## 4. 发布前（等用户拍板）",
        "",
        "- [ ] 体积/压缩包方案（模型由用户自备，便携包只含代码+依赖）；",
        "- [ ] 版权与 GPL 合规（NOTICE/LICENSE 随包）、杀软误报评估；",
        "- [ ] 发布/推送由用户决定，本仓库工具不自动发布。",
    ]
    return "\n".join(lines) + "\n"


def portable_spec_text(root: str | Path | None = None) -> str:
    """生成 PyInstaller onedir spec 草稿（两个入口：host / pet）。

    依赖上面的 blocker 修改；在未修改前 `portable check` 会继续报 fail，构建产物不可用。
    """
    repo = Path(root) if root is not None else REPO_ROOT
    return f'''# -*- mode: python ; coding: utf-8 -*-
"""MashiroPet 便携版（PyInstaller onedir，双 exe）。

由 `python tools/pack.py portable spec` 生成；**前置条件**见 docs/design-packaging.md §7。
仓库：{repo}
"""

from pathlib import Path

ROOT = Path(r"{repo}")
HIDDEN = ["lupa.luajit21", "zstandard", "sounddevice", "soundfile"]

a_host = Analysis(
    [str(ROOT / "host" / "main.py")],
    pathex=[str(ROOT)],
    hiddenimports=HIDDEN,
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)
a_pet = Analysis(
    [str(ROOT / "pet" / "main.py")],
    pathex=[str(ROOT)],
    hiddenimports=["lupa.luajit21", "zstandard"],
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)

pyz_host = PYZ(a_host.pure)
pyz_pet = PYZ(a_pet.pure)

exe_host = EXE(
    pyz_host,
    a_host.scripts,
    [],
    exclude_binaries=True,
    name="MashiroPet",
    console=False,
    disable_windowed_traceback=False,
)
exe_pet = EXE(
    pyz_pet,
    a_pet.scripts,
    [],
    exclude_binaries=True,
    name="MashiroPetPet",
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe_host,
    a_host.binaries,
    a_host.datas,
    exe_pet,
    a_pet.binaries,
    a_pet.datas,
    strip=False,
    upx=False,
    name="MashiroPet",
)

# 外置约定（构建后手动/脚本复制到 COLLECT 同级）：
#   resources/  config.json  _data/
'''
