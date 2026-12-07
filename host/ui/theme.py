# -*- coding: utf-8 -*-
"""全局主题应用：读取 ``ui.theme`` → 设置应用字体 + 一份全局 QSS。

职责边界（P0）：

* **只**在 ``QApplication`` 创建之后调用（见 ``host/ui/app.py::UiBridge.__init__``）；
* 颜色来自 :mod:`host.ui.tokens`（本文件不出现裸色值）；
* ``ui.theme`` 合法值 ``light`` / ``dark`` / ``system``；``system`` 当前**先按 light**，
  系统跟随留到 P2（``QStyleHints.colorSchemeChanged``）；
* 未知值 / 读取配置异常 → 回退 light，**绝不抛到 Qt 主循环**；
* 幂等：同一 app 上主题未变化时跳过重复 ``setStyleSheet``，重复调用安全；
* 返回**实际生效**的主题名，供调用方打日志。

用法::

    from host.ui.theme import apply_theme
    theme = apply_theme(app, cfg)       # "light" / "dark"
"""

from __future__ import annotations

import logging
from typing import Any

from host.ui.tokens import FONT_FAMILIES, FONT_SIZES, TOKENS, build_qss

__all__ = ["apply_theme", "resolve_theme"]

log = logging.getLogger("host.ui.theme")

#: 记录在 app 上的主题状态（幂等用；属性名带前缀避免和 Qt 属性冲突）
_STATE_ATTR = "_mashiropet_ui_theme_state"


def resolve_theme(cfg: Any = None) -> str:
    """把 ``ui.theme`` 解析成 ``light`` / ``dark``（system 暂映射 light）。"""
    raw: Any = "light"
    if cfg is not None:
        try:
            raw = cfg.get("ui.theme", "light")
        except Exception:                                          # noqa: BLE001
            log.warning("[ui.theme] 读取 ui.theme 失败 → 回退 light", exc_info=True)
            raw = "light"
    name = str(raw or "light").strip().lower()
    if name == "system":
        # P0：先按 light；P2 再接系统跟随（dark token 已就绪）。
        return "light"
    if name in TOKENS:
        return name
    log.warning("[ui.theme] 未知 ui.theme=%r → 回退 light（合法值：light/dark/system）", raw)
    return "light"


def apply_theme(app: Any, cfg: Any = None) -> str:
    """给 ``app`` 应用全局字体 + QSS；返回实际主题名（异常不抛出）。"""
    theme = resolve_theme(cfg)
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
    log.debug("[ui.theme] 已应用全局主题：theme=%s（QSS %d 字符）", theme, len(qss))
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
