# -*- mode: python ; coding: utf-8 -*-
"""MashiroPet 便携版（PyInstaller onedir，三个 exe）。

由 `python tools/pack.py portable spec` 生成。
* MashiroPet.exe       —— host：托盘 + 聊天窗 + 总线（拉起 pet）
* MashiroPetPet.exe    —— pet：Live2D 渲染子进程
* MashiroPetSetup.exe  —— 首次配置向导（API key / 导入资源包 / 状态检查）

外置约定（构建后放到 COLLECT 同级）：resources/  config.json  _data/
仓库：D:\MashiroPet
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(r"D:\MashiroPet")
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
HIDDEN_COMPANION = [
    "host.companion", "host.companion.protocol", "host.companion.security",
    "host.companion.audio_bpat", "host.companion.server", "host.ui.pairing",
    "aiohttp", "cryptography", "zeroconf", "qrcode",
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
    pathex=PATCH, datas=DATAS, hiddenimports=HIDDEN + HIDDEN_COMPANION, excludes=EXCLUDES,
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
