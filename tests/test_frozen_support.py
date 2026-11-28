# -*- coding: utf-8 -*-
"""便携版（PyInstaller）冻结支持测试：根目录、单实例、pet 子进程命令。

不依赖真 exe：用 monkeypatch 模拟 ``sys.frozen`` / ``sys.executable`` / ``sys._MEIPASS``。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_frozen_support.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import paths, single_instance  # noqa: E402

FAILS = 0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class _Frozen:
    """临时伪造冻结环境（exit 时恢复）。"""

    def __init__(self, exe: Path, meipass: Path | None = None):
        self.exe = exe
        self.meipass = meipass
        self._saved: dict[str, object] = {}

    def __enter__(self):
        self._saved["frozen"] = getattr(sys, "frozen", None)
        self._saved["executable"] = sys.executable
        self._saved["meipass"] = getattr(sys, "_MEIPASS", None)
        sys.frozen = True  # type: ignore[attr-defined]
        sys.executable = str(self.exe)
        if self.meipass is not None:
            sys._MEIPASS = str(self.meipass)  # type: ignore[attr-defined]
        return self

    def __exit__(self, *_exc):
        for key, value in self._saved.items():
            attr = {"frozen": "frozen", "executable": "executable", "meipass": "_MEIPASS"}[key]
            if value is None:
                if hasattr(sys, attr):
                    try:
                        delattr(sys, attr)
                    except AttributeError:
                        pass
            else:
                setattr(sys, attr, value)


# --------------------------------------------------------------------------- #
# app_root / bundle_root
# --------------------------------------------------------------------------- #
def test_app_root_source_mode() -> None:
    check(paths.app_root().resolve() == APP_ROOT.resolve(),
          f"源码模式 app_root 应为仓库根：{paths.app_root()}")


def test_app_root_env_override() -> None:
    old = os.environ.get("MASHIRO_APP_ROOT")
    os.environ["MASHIRO_APP_ROOT"] = str(APP_ROOT / "_data")
    try:
        check(paths.app_root().resolve() == (APP_ROOT / "_data").resolve(),
              f"MASHIRO_APP_ROOT 应生效：{paths.app_root()}")
    finally:
        if old is None:
            os.environ.pop("MASHIRO_APP_ROOT", None)
        else:
            os.environ["MASHIRO_APP_ROOT"] = old


def test_app_root_frozen_points_to_exe_dir() -> None:
    fake_exe = APP_ROOT / "_data" / "fake-portable" / "MashiroPet.exe"
    with _Frozen(fake_exe, meipass=APP_ROOT / "_data" / "fake-portable" / "_internal"):
        check(paths.app_root().resolve() == fake_exe.parent.resolve(),
              f"冻结模式 app_root 应为 exe 目录：{paths.app_root()}")
        check(paths.bundle_root().resolve() == (fake_exe.parent / "_internal").resolve(),
              f"bundle_root 应为 _MEIPASS：{paths.bundle_root()}")


def test_bundle_root_source_mode() -> None:
    check(paths.bundle_root().resolve() == APP_ROOT.resolve(),
          f"源码模式 bundle_root 应为仓库根：{paths.bundle_root()}")


# --------------------------------------------------------------------------- #
# single instance
# --------------------------------------------------------------------------- #
def test_single_instance_default_off_in_source() -> None:
    old = os.environ.pop("MASHIRO_SINGLE_INSTANCE", None)
    try:
        check(single_instance.single_instance_enabled() is False, "源码模式默认不启用互斥量")
    finally:
        if old is not None:
            os.environ["MASHIRO_SINGLE_INSTANCE"] = old


def test_single_instance_env_override() -> None:
    for value, expected in (("1", True), ("true", True), ("0", False), ("off", False)):
        os.environ["MASHIRO_SINGLE_INSTANCE"] = value
        try:
            check(single_instance.single_instance_enabled() is expected,
                  f"MASHIRO_SINGLE_INSTANCE={value} → {expected}")
        finally:
            os.environ.pop("MASHIRO_SINGLE_INSTANCE", None)


def test_single_instance_mutex_roundtrip() -> None:
    if os.name != "nt":
        print("  （非 Windows → 跳过互斥量用例）")
        return
    name = f"Local\\MashiroPet.Test.{os.getpid()}"
    first = single_instance.SingleInstance(name)
    second = single_instance.SingleInstance(name)
    try:
        check(first.acquire() is True, "第一个实例应拿到互斥量")
        check(second.acquire() is False, "第二个实例应被挡住")
    finally:
        first.release()
        second.release()
    again = single_instance.SingleInstance(name)
    try:
        check(again.acquire() is True, "释放后应能重新拿到")
    finally:
        again.release()


def test_instance_name_contains_dir_tag() -> None:
    name = single_instance.instance_name()
    check(name.startswith("Local\\MashiroPet.Host."), f"互斥量名：{name}")


# --------------------------------------------------------------------------- #
# pet 子进程命令
# --------------------------------------------------------------------------- #
class _FakeServer:
    port = 38480


def _fake_integration():
    from host.integrate import Integration

    inst = object.__new__(Integration)
    inst.server = _FakeServer()
    inst.token = "t0ken"
    inst.character = "mashiro"
    inst.costume = "casual"
    inst.models_dir = "resources/models_patched"
    return inst


def test_pet_command_source_mode() -> None:
    inst = _fake_integration()
    cmd = inst.pet_command()
    check(cmd[0].endswith("python.exe"), f"源码模式命令：{cmd}")
    check(cmd[1].endswith(os.path.join("pet", "main.py")), f"源码模式命令：{cmd}")
    check("--port" in cmd and "38480" in cmd, f"端口参数：{cmd}")


def test_pet_command_frozen_mode() -> None:
    fake_exe = APP_ROOT / "_data" / "fake-portable" / "MashiroPet.exe"
    with _Frozen(fake_exe):
        inst = _fake_integration()
        cmd = inst.pet_command()
        check(cmd[0].endswith("MashiroPetPet.exe"), f"冻结模式应拉起兄弟 pet exe：{cmd}")
        check("--port" in cmd and "--token" in cmd, f"参数应保留：{cmd}")


def test_default_config_path_follows_app_root() -> None:
    old = os.environ.get("BANDORIPET_CONFIG")
    os.environ.pop("BANDORIPET_CONFIG", None)
    try:
        from shared.config import default_config_path

        check(default_config_path() == APP_ROOT / "config.json",
              f"默认 config 路径：{default_config_path()}")
        fake_exe = APP_ROOT / "_data" / "fake-portable" / "MashiroPet.exe"
        with _Frozen(fake_exe):
            check(default_config_path() == fake_exe.parent / "config.json",
                  f"冻结后 config 应在 exe 目录：{default_config_path()}")
    finally:
        if old is not None:
            os.environ["BANDORIPET_CONFIG"] = old


def test_frozen_lua_hit_area_path_uses_meipass() -> None:
    """pet 的 custom_hit_area_state.lua 在冻结时应从 _MEIPASS/pet/render 读取。"""
    import importlib.util
    import shutil

    if importlib.util.find_spec("lupa.luajit21") is None:
        print("  （无 lupa.luajit21 → 跳过 lua 路径用例）")
        return
    from pet.render import lua_hit_area_projection as projection

    fake = APP_ROOT / "_data" / f"fake-portable-{os.getpid()}"
    render = fake / "_internal" / "pet" / "render"
    render.mkdir(parents=True, exist_ok=True)
    lua = render / "custom_hit_area_state.lua"
    lua.write_text("return function() return {} end\n", encoding="utf-8")
    try:
        with _Frozen(fake / "MashiroPet.exe", meipass=fake / "_internal"):
            resolved = projection._lua_source_path()
        check(resolved.resolve() == lua.resolve(), f"冻结 lua 路径应指向 _MEIPASS：{resolved}")
    finally:
        shutil.rmtree(fake, ignore_errors=True)


# --------------------------------------------------------------------------- #
# runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global FAILS
    for name, func in sorted(globals().items()):
        if not name.startswith("test_") or not callable(func):
            continue
        try:
            func()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            FAILS += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:                       # noqa: BLE001
            FAILS += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print("frozen support tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
