# -*- coding: utf-8 -*-
"""Windows 命名互斥量单实例守卫（PyInstaller 便携版用）。

背景
----
源码形态靠 ``run.cmd`` 里的 PowerShell 进程名匹配挡双开；但**双击 exe 会绕过它**，
两个实例会叠出两只桌宠。这里用 ``CreateMutexW`` 做进程级互斥：

* 默认只在**冻结形态**启用（源码/测试不受影响；``m0_smoke`` 等会照常起临时 host）；
* 环境变量 ``MASHIRO_SINGLE_INSTANCE``：``1`` 强制启用 / ``0`` 关闭（调试、多实例压测用）；
* 互斥量名带 ``app_root`` 哈希 → **不同目录的便携版互不干扰**，同一目录第二份被挡。

失败策略：拿不到互斥量句柄（极端权限问题）时**放行**（不因为守卫本身让应用起不来）。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from pathlib import Path

from shared.paths import app_root

__all__ = ["SingleInstance", "instance_name", "single_instance_enabled"]

_ERROR_ALREADY_EXISTS = 183


def _root_tag() -> str:
    digest = hashlib.sha1(str(app_root()).lower().encode("utf-8")).hexdigest()
    return digest[:12]


def instance_name() -> str:
    """本机 + 本目录唯一名；``Local\\`` 前缀 = 当前用户会话内。"""
    return f"Local\\MashiroPet.Host.{_root_tag()}"


def single_instance_enabled() -> bool:
    env = os.environ.get("MASHIRO_SINGLE_INSTANCE", "").strip().lower()
    if env in {"0", "false", "no", "off"}:
        return False
    if env in {"1", "true", "yes", "on"}:
        return True
    return bool(getattr(sys, "frozen", False))


class SingleInstance:
    """``with SingleInstance() as ok:`` 或手动 :meth:`acquire` / :meth:`release`。"""

    def __init__(self, name: str | None = None):
        self.name = name or instance_name()
        self._handle: int | None = None
        self._kernel32 = None

    def acquire(self) -> bool:
        """False = 已有实例在跑；True = 本进程拿到（或系统不允许创建时放行）。"""
        if os.name != "nt":                                  # pragma: no cover - 项目仅 Windows
            return True
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.CreateMutexW(None, False, self.name)
            if not handle:                                   # pragma: no cover - 极端权限
                return True
            already = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
        except OSError:                                      # pragma: no cover - 极端环境
            return True
        if already:
            kernel32.CloseHandle(handle)
            return False
        self._kernel32 = kernel32
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle and self._kernel32 is not None:
            try:
                self._kernel32.CloseHandle(self._handle)
            except OSError:                                  # pragma: no cover
                pass
        self._handle = None
        self._kernel32 = None

    def __enter__(self) -> "SingleInstance":
        if not self.acquire():
            raise RuntimeError("another instance is already running")
        return self

    def __exit__(self, *_exc) -> None:
        self.release()


def app_root_for_message() -> Path:                          # pragma: no cover - 便于调试
    return Path(str(app_root()))
