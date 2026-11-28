"""只读采样：前台窗口 / 进程 exe 名 / 空闲秒（M4 · D-049）。

红线
----
* **只读，不碰屏幕内容**：不截图、不读窗口文字内容（``GetWindowTextW`` 只取标题，
  默认 ``senses.collect_title=true`` 时本地落 jsonl、截断 80 字；
  ``senses.send_title_to_llm`` 恒为 false → title **永远不进 LLM**）。
* **零 token**：本模块不调用任何模型。
* **低开销**：单次 ``probe()`` 预算 ``senses.probe_budget_ms``（缺省 5ms）；
  超预算只记一条节流日志，不抛异常、不阻塞。
* **不改变系统状态**：只调 ``GetForegroundWindow`` / ``GetWindowThreadProcessId`` /
  ``GetWindowTextW`` / ``GetLastInputInfo`` / ``GetTickCount64`` + psutil 读进程名。

结构（便于测试）
----------------
``Win32`` 是 ctypes 薄封装（真实 Windows）；测试注入同接口的 ``FakeWin32``：

.. code-block:: python

    class FakeWin32:
        def get_foreground_window(self) -> int: ...
        def get_window_thread_process_id(self, hwnd: int) -> int: ...
        def get_window_title(self, hwnd: int) -> str: ...
        def get_idle_seconds(self) -> float: ...

``WindowsProbe(win32=FakeWin32(), process_name=lambda pid: "code.exe")`` 即可在
无窗口的 CI / 单测里跑完整采样路径。
"""

from __future__ import annotations

import ctypes
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

log = logging.getLogger("senses.probe")

__all__ = ["RawWindow", "Win32", "WindowsProbe", "TITLE_MAX_CHARS"]

#: title 截断长度（本地 jsonl / 调试日志用；私有信息只在本机，不进 LLM）
TITLE_MAX_CHARS = 80


class _LASTINPUTINFO(ctypes.Structure):
    """``GetLastInputInfo`` 的结构（UINT cbSize + DWORD dwTime）。"""

    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]


@dataclass(frozen=True, slots=True)
class RawWindow:
    """一次采样的原始结果（未分类）。"""

    hwnd: int = 0
    pid: int = 0
    exe: str = ""
    title: str = ""
    idle_s: float = 0.0
    ok: bool = True
    error: str = ""
    probe_ms: float = 0.0


class Win32:  # pragma: no cover —— 真实 Windows 调用，单测一律注入 FakeWin32
    """ctypes 薄封装：**只读**窗口/空闲信息。

    懒加载：``Win32()`` 在构造时拿到 ``user32``，在非 Windows / 受限环境会抛
    ``OSError``；调用方（``WindowsProbe``）负责降级成 ``ok=False`` 的采样。

    坑（已踩）：``LASTINPUTINFO.cbSize`` 必须**逐实例**写；如果把 ``cbSize`` 写成
    Structure **类属性**会覆盖字段描述符，底层字段仍是 0 → ``GetLastInputInfo`` 必然失败。
    """

    def __init__(self) -> None:  # pragma: no cover
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetForegroundWindow.argtypes = []
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [
            wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetLastInputInfo.restype = wintypes.BOOL
        self.user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
        self.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        self.kernel32.GetTickCount64.argtypes = []

    # -- 读 ---------------------------------------------------------------
    def get_foreground_window(self) -> int:  # pragma: no cover
        return int(self.user32.GetForegroundWindow() or 0)

    def get_window_thread_process_id(self, hwnd: int) -> int:  # pragma: no cover
        pid = self._wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, self._ctypes.byref(pid))
        return int(pid.value)

    def get_window_title(self, hwnd: int) -> str:  # pragma: no cover
        length = int(self.user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = self._ctypes.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, buf, length + 1)
        return str(buf.value or "")

    def get_idle_seconds(self) -> float:  # pragma: no cover
        info = _LASTINPUTINFO()
        info.cbSize = self._ctypes.sizeof(_LASTINPUTINFO)     # 必须逐实例写，别写类属性
        if not self.user32.GetLastInputInfo(self._ctypes.byref(info)):
            raise OSError("GetLastInputInfo failed")
        now_ms = int(self.kernel32.GetTickCount64())
        elapsed_ms = now_ms - int(info.dwTime)
        # GetTickCount64 是 64 位、dwTime 是 32 位 → 低 32 位回绕时补 2^32
        if elapsed_ms < 0:
            elapsed_ms += 1 << 32
        return max(0.0, elapsed_ms / 1000.0)


def _default_process_name(pid: int) -> str:
    """psutil 读 exe 名（**只要 name，不取全路径**）；失败返回空串，不抛。"""
    if pid <= 0:
        return ""
    try:
        import psutil

        return str(psutil.Process(pid).name() or "")
    except Exception:                                            # noqa: BLE001 —— 权限/进程已退出都降级
        return ""


class WindowsProbe:
    """一次采样：前台 hwnd → pid → exe 名 + title（可选）+ idle 秒。"""

    def __init__(
        self,
        *,
        collect_title: bool = True,
        budget_ms: float = 5.0,
        win32: Optional[Any] = None,
        process_name: Optional[Callable[[int], str]] = None,
        # 注意：Windows 上 ``time.monotonic()`` 只有 ~15.6ms 粒度（GetTickCount64），
        # 量「单次采样 <5ms」必须用高精度计数器 ``time.perf_counter``（QPC）。
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.collect_title = bool(collect_title)
        self.budget_ms = max(0.1, float(budget_ms or 5.0))
        self._process_name = process_name or _default_process_name
        self._clock = clock
        self._win32 = win32
        self._win32_error = ""
        self._last_budget_warn = 0.0
        self.last_probe_ms = 0.0
        self.probe_count = 0
        self.budget_violations = 0

    # -- 懒加载真实 Win32（测试注入时不触发）--------------------------------
    def _window_api(self) -> Any:
        if self._win32 is not None:
            return self._win32
        try:
            self._win32 = Win32()
        except Exception as exc:                                # noqa: BLE001
            self._win32_error = "Win32 初始化失败：%s" % (exc,)
            self._win32 = None
            log.warning("[senses] %s → 采样降级为 unknown", self._win32_error)
        return self._win32

    # -- 采样 ---------------------------------------------------------------
    def probe(self) -> RawWindow:
        """采一次样；**任何异常都在内部消化**成 ``ok=False``（对话/UI 不受影响）。

        分项降级：hwnd/pid/exe/title 都失败 → 整次 ``ok=False``（unknown 采样）；
        **只有空闲秒失败** → idle 记 0（照常分类，别因为一个 API 丢掉整次感知）。
        """
        t0 = self._clock()
        api = self._window_api()
        if api is None:
            return self._finish(t0, RawWindow(ok=False, error=self._win32_error))
        try:
            hwnd = int(api.get_foreground_window() or 0)
            pid = int(api.get_window_thread_process_id(hwnd)) if hwnd else 0
            exe = str(self._process_name(pid) or "") if pid else ""
            title = ""
            if self.collect_title and hwnd:
                title = str(api.get_window_title(hwnd) or "")[:TITLE_MAX_CHARS]
        except Exception as exc:                                # noqa: BLE001
            return self._finish(t0, RawWindow(ok=False, error=str(exc)))
        try:
            idle_s = max(0.0, float(api.get_idle_seconds() or 0.0))
        except Exception:                                        # noqa: BLE001 —— 空闲 API 单点降级
            idle_s = 0.0
        return self._finish(t0, RawWindow(
            hwnd=hwnd, pid=pid, exe=exe, title=title,
            idle_s=idle_s, ok=bool(hwnd or exe),
        ))

    def _finish(self, t0: float, raw: RawWindow) -> RawWindow:
        """记耗时 + 预算告警（节流 60s 一条），返回带 ``probe_ms`` 的结果。"""
        elapsed_ms = (self._clock() - t0) * 1000.0
        self.last_probe_ms = elapsed_ms
        self.probe_count += 1
        if elapsed_ms > self.budget_ms:
            self.budget_violations += 1
            now = self._clock()
            if now - self._last_budget_warn >= 60.0:
                self._last_budget_warn = now
                log.warning(
                    "[senses] 采样超预算：%.2fms > %.1fms（累计 %d 次；只记日志不打断）",
                    elapsed_ms, self.budget_ms, self.budget_violations)
        return RawWindow(
            hwnd=raw.hwnd, pid=raw.pid, exe=raw.exe, title=raw.title,
            idle_s=raw.idle_s, ok=raw.ok, error=raw.error, probe_ms=elapsed_ms,
        )
