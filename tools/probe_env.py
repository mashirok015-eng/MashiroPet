r"""Environment probe: one command to answer "can this interpreter run the renderer?".

Usage (MUST use the project venv interpreter)::

    .venv\Scripts\python.exe tools/probe_env.py

Prints OK / MISSING per package, then the checks that only fail on a real machine:

* whether ``lupa``'s ``luajit21`` runtime can ``require("ffi")`` -- if not, the
  BandoriPet render layer cannot start at all (risk #1 for S2).
* that ``lupa.LuaRuntime()`` (the default runtime) has NO ffi -- so code must
  import ``luajit21`` explicitly.
* ``PySide6`` Qt version / shiboken availability.

Exit code: 0 = ready for M1; 1 = something missing or a critical check failed.

NOTE: output is intentionally ASCII-only -- PowerShell on zh-CN uses the OEM
codepage and mangles UTF-8, which makes diagnosing harder than it should be.
"""

from __future__ import annotations

import importlib
import sys
import traceback
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]

#: (module, label, critical-for-M1)
CHECKS: list[tuple[str, str, bool]] = [
    ("numpy", "numpy", True),
    ("lupa", "lupa (LuaJIT runtime)", True),
    ("PySide6", "PySide6 (Qt)", True),
    ("OpenGL", "PyOpenGL", True),
    ("PIL", "Pillow", False),
    ("zstandard", "zstandard (.zst models)", False),
    # M2 (voice) -- missing does not fail the M1 check
    ("sounddevice", "sounddevice (audio I/O)", False),
    ("requests", "requests (GSV client)", False),
    ("faster_whisper", "faster-whisper (ASR)", False),
    ("sherpa_onnx", "sherpa-onnx (KWS)", False),
    ("onnxruntime", "onnxruntime (VAD/KWS)", False),
    ("psutil", "psutil (senses)", False),
]


def _header() -> None:
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    print(f"python      : {sys.version.split()[0]}")
    print(f"executable  : {sys.executable}")
    print(f"in-venv     : {'YES' if in_venv else 'NO  <-- wrong interpreter'}")
    print(f"project root: {APP_ROOT}")
    if not in_venv:
        print("!! use the project venv interpreter: .venv\\Scripts\\python.exe")
    print("-" * 64)


def _modules() -> list[str]:
    problems: list[str] = []
    for module, label, critical in CHECKS:
        try:
            mod = importlib.import_module(module)
        except Exception as exc:                                  # noqa: BLE001
            tag = "MISSING" if critical else "missing (optional)"
            print(f"{tag:<18}{label:<32}{type(exc).__name__}")
            if critical:
                problems.append(f"{label} missing")
            continue
        version = getattr(mod, "__version__", "") or getattr(mod, "VERSION", "") or ""
        print(f"{'OK':<18}{label:<32}{version}")
    return problems


def _lupa() -> list[str]:
    """The make-or-break check for the render layer port."""
    problems: list[str] = []
    try:
        from lupa import luajit21                       # noqa: PLC0415
    except Exception as exc:                            # noqa: BLE001
        print(f"\n!! lupa.luajit21 unavailable: {type(exc).__name__}: {exc}")
        print('   -> require("ffi") will fail and the window cannot start.')
        return ["lupa.luajit21 unavailable"]
    try:
        rt = luajit21.LuaRuntime()
        ffi_kind = rt.eval('type(require("ffi"))')
        jit = rt.eval('jit and jit.version or "no jit"')
        print(f"\nluajit21 ffi: {ffi_kind}    jit: {jit}")
        if ffi_kind != "table":
            problems.append(f"ffi returned {ffi_kind!r}, expected 'table'")
    except Exception as exc:                            # noqa: BLE001
        print(f"\n!! luajit21 runtime failed: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        problems.append("luajit21 runtime unusable")

    try:
        import lupa                                    # noqa: PLC0415
        lupa.LuaRuntime().eval('require("ffi")')
        print("note        : default runtime HAS ffi (unexpected; check lupa version)")
    except Exception:                                  # noqa: BLE001
        print("note        : default runtime has no ffi (expected) -> always import luajit21")
    return problems


def _qt() -> list[str]:
    try:
        from PySide6 import QtCore                      # noqa: PLC0415
    except Exception as exc:                            # noqa: BLE001
        print(f"\n!! PySide6 import failed: {type(exc).__name__}: {exc}")
        return ["PySide6 unusable"]
    print(f"\nQt version  : {QtCore.qVersion()}    PySide6: {QtCore.__version__}")
    return []


def main() -> int:
    _header()
    problems = _modules()
    problems += _lupa()
    problems += _qt()
    print("-" * 64)
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1
    print("PASS: environment ready for M1 (renderer)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
