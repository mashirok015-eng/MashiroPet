# -*- coding: utf-8 -*-
"""全局主题应用：读取 ``ui.theme`` → 设置应用字体 + 一份全局 QSS + 动态调色板。

职责边界
--------
* **只**在 ``QApplication`` 创建之后调用（见 ``host/ui/app.py::UiBridge.__init__``）；
* 颜色来自 :mod:`host.ui.tokens`（本文件不出现裸色值）；
* ``ui.theme`` 合法值 ``light`` / ``dark`` / ``system``：
  ``system`` 在 Windows 上读取注册表 ``AppsUseLightTheme``（0 → ``dark``、1 → ``light``），
  异常或非 Windows 平台安全回落 ``light``；
* 未知值 / 读取配置异常 → 回退 ``light``，**绝不抛到 Qt 主循环**；
* 幂等：同一 app 上主题未变化时跳过重复 ``setStyleSheet``，重复调用安全；
* 切换主题时自动通知已有顶层窗口（实现了 ``apply_theme(theme)`` 的窗口）刷新局部 palette；
* 返回**实际生效**的主题名，供调用方打日志。

用法::

    from host.ui.theme import apply_theme
    theme = apply_theme(app, cfg)       # "light" / "dark"
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from host.ui.tokens import FONT_FAMILIES, FONT_SIZES, LIGHT, TOKENS, build_qss

__all__ = [
    "apply_theme",
    "current_palette",
    "current_theme",
    "detect_system_theme",
    "resolve_theme",
]

log = logging.getLogger("host.ui.theme")

#: 记录在 app 上的主题状态（幂等用；属性名带前缀避免和 Qt 属性冲突）
_STATE_ATTR = "_mashiropet_ui_theme_state"
#: 最近一次生效主题（app=None 或未挂载 _STATE_ATTR 时的模块级兜底）
_ACTIVE_THEME = "light"
_PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def detect_system_theme() -> str:
    """检测系统浅/深色偏好：Windows 读 ``AppsUseLightTheme``，异常/非 Windows 回落 ``light``。"""
    if sys.platform != "win32":
        return "light"
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "dark" if int(value) == 0 else "light"
    except FileNotFoundError:
        log.debug("[ui.theme] 注册表未找到 AppsUseLightTheme → 回落 light")
        return "light"
    except Exception:                                              # noqa: BLE001
        log.debug("[ui.theme] 检测系统主题失败 → 回落 light", exc_info=True)
        return "light"


def resolve_theme(cfg: Any = None) -> str:
    """把 ``ui.theme`` 解析成 ``light`` / ``dark``（``system`` 按系统偏好判定）。"""
    raw: Any = "light"
    if cfg is not None:
        try:
            raw = cfg.get("ui.theme", "light")
        except Exception:                                          # noqa: BLE001
            log.warning("[ui.theme] 读取 ui.theme 失败 → 回退 light", exc_info=True)
            raw = "light"
    name = str(raw or "light").strip().lower()
    if name == "system":
        return detect_system_theme()
    if name in TOKENS:
        return name
    log.warning("[ui.theme] 未知 ui.theme=%r → 回退 light（合法值：light/dark/system）", raw)
    return "light"


def current_theme(app: Any = None) -> str:
    """返回当前实际生效的主题名（``"light"`` / ``"dark"``）。"""
    target = app
    if target is None:
        try:
            from PySide6.QtWidgets import QApplication

            target = QApplication.instance()
        except Exception:                                          # noqa: BLE001
            target = None
    if target is not None:
        try:
            state = getattr(target, _STATE_ATTR, None)
            if isinstance(state, dict):
                theme = str(state.get("theme") or "").strip().lower()
                if theme in TOKENS:
                    return theme
        except Exception:                                          # noqa: BLE001
            pass
    return _ACTIVE_THEME if _ACTIVE_THEME in TOKENS else "light"


def current_palette(theme: str | None = None, app: Any = None) -> dict[str, str]:
    """返回指定或当前生效主题的语义色表（默认取 ``current_theme(app)``）。"""
    if theme is None or not str(theme).strip():
        resolved = current_theme(app)
    else:
        key = str(theme).strip().lower()
        if key == "system":
            resolved = detect_system_theme()
        elif key in TOKENS:
            resolved = key
        else:
            resolved = current_theme(app)
    return TOKENS.get(resolved, LIGHT)


def _refresh_open_windows(app: Any, theme: str) -> int:
    """通知已创建的顶层窗口刷新内部调色板（兼容无 topLevelWidgets 的测试替身）。"""
    getter = getattr(app, "topLevelWidgets", None)
    if not callable(getter):
        return 0
    refreshed = 0
    try:
        widgets = list(getter() or ())
    except Exception:                                              # noqa: BLE001
        return 0
    for widget in widgets:
        hook = getattr(widget, "apply_theme", None)
        if not callable(hook):
            continue
        try:
            hook(theme)
            refreshed += 1
        except Exception:                                          # noqa: BLE001
            log.debug("[ui.theme] 窗口 %r 刷新主题失败（忽略）", widget, exc_info=True)
    return refreshed


def apply_theme(app: Any, cfg: Any = None) -> str:
    """给 ``app`` 应用全局字体 + QSS；返回实际主题名（异常不抛出）。"""
    global _ACTIVE_THEME
    theme = resolve_theme(cfg)
    _ACTIVE_THEME = theme
    if app is None:
        return theme

    try:
        qss = build_qss(theme)
    except Exception:                                              # noqa: BLE001
        log.exception("[ui.theme] 生成 QSS 失败 → 保持 Qt 默认样式")
        return theme

    try:
        state = getattr(app, _STATE_ATTR, None)
    except Exception:                                              # noqa: BLE001
        state = None
    if (isinstance(state, dict) and state.get("theme") == theme
            and state.get("qss") == qss):
        log.debug("[ui.theme] 主题未变化，跳过重复 setStyleSheet（theme=%s）", theme)
        return theme

    try:
        app.setStyleSheet(qss)
    except Exception:                                              # noqa: BLE001
        log.exception("[ui.theme] setStyleSheet 失败（继续用当前样式；不影响业务）")
        return theme

    _apply_font(app)
    try:
        setattr(app, _STATE_ATTR, {"theme": theme, "qss": qss})
    except Exception:                                              # noqa: BLE001
        log.debug("[ui.theme] 无法记录主题状态（app 不支持属性；样式已生效）", exc_info=True)
    refreshed = _refresh_open_windows(app, theme)
    log.debug("[ui.theme] 已应用全局主题：theme=%s（QSS %d 字符；刷新窗口=%d）",
              theme, len(qss), refreshed)
    return theme


def _apply_font(app: Any) -> None:
    """应用字体：Microsoft YaHei UI → Microsoft YaHei → PingFang SC → Noto Sans SC。"""
    setter = getattr(app, "setFont", None)
    if not callable(setter):
        return
    try:
        from PySide6.QtGui import QFont

        font = QFont()
        if hasattr(font, "setFamilies"):
            font.setFamilies(list(FONT_FAMILIES))
        else:                                                      # 老 Qt 兜底
            font.setFamily(FONT_FAMILIES[0])
        font.setPixelSize(int(FONT_SIZES["md"]))
        font.setStyleHint(QFont.StyleHint.SansSerif)
        setter(font)
    except Exception:                                              # noqa: BLE001
        log.warning("[ui.theme] 设置应用字体失败（沿用 Qt 默认字体）", exc_info=True)
