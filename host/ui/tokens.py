# -*- coding: utf-8 -*-
"""UI 设计 token —— 全仓唯一颜色真相源（design-ui-console §2.1）。

规则（团队约定，与 ``docs/design-ui-console.md`` 一致）：

1. ``#rrggbb`` 只允许出现在**本文件**；其它模块一律引用语义 token / QSS。
2. 页面不再写局部 ``setStyleSheet("color: ...")``；局部差异用 QSS 属性选择器，
   例如 ``QLabel[tone="error"]`` / ``QFrame[role="card"][tone="muted"]``。
3. 新增颜色先加进 ``LIGHT`` / ``DARK``，再在 ``_QSS`` 里引用；QSS 里不允许裸色值。
4. 字号 / 圆角 / 间距 / 动效只从 ``FONT_SIZES`` / ``RADII`` / ``SPACING`` / ``DURATIONS`` 取。

主题现状（P0）：**light 实装**；dark token 先给全（P2 切）；``system`` 由
:func:`host.ui.theme.apply_theme` 先映射成 light，待 P2 接系统跟随。

用法::

    from host.ui.tokens import build_qss
    app.setStyleSheet(build_qss("light"))       # 换主题只改这一个参数
"""

from __future__ import annotations

__all__ = [
    "DARK",
    "DURATIONS",
    "FONT_FAMILIES",
    "FONT_FAMILY_QSS",
    "FONT_SIZES",
    "LIGHT",
    "RADII",
    "SCALE",
    "SPACING",
    "TOKENS",
    "build_qss",
]

# --------------------------------------------------------------------------- #
# 语义 token（只放「语义」，不放「某个控件用的颜色」）
# 暖纸控制台 + 灰蓝角色：背景/卡片/正文/主色/语义状态。
# --------------------------------------------------------------------------- #
LIGHT: dict[str, str] = {
    # 面（由 theme_forge --preset sakura 生成：品牌樱粉 / 中性 warm）
    "background": "#FEFAF7",          # 窗口底（暖纸）
    "card": "#FFFDFC",                # 抬升卡片 / 输入底
    "card-muted": "#F7F1ED",          # 次级块 / 禁用底
    "foreground": "#3D332B",          # 正文
    "muted-foreground": "#766D65",    # 说明 / 时间 / 占位
    "border": "#E5DDD7",              # 1px 边
    "border-strong": "#D3CAC3",       # hover / 强边
    "input": "#FFFFFF",               # 输入/下拉底
    "selection": "#F4E5EB",           # hover / 选中底
    # 品牌
    "primary": "#AE4E7F",             # 主按钮 / 选中
    "primary-hover": "#9F4172",       # 主按钮 hover
    "primary-foreground": "#FFFDFB",  # 主按钮文字
    "secondary": "#F1D8E2",           # 次级选中底
    "ring": "#AE4E7F",                # 焦点环
    # 角色色
    "accent": "#6677CC",              # 真白角色蓝（头像 / 状态）
    # 语义状态
    "success": "#4A7859",
    "success-background": "#E7EFE8",
    "warning": "#9A6732",
    "warning-background": "#F5ECE0",
    "danger": "#BB394B",
    "danger-background": "#FBE9EC",
}

DARK: dict[str, str] = {
    **LIGHT,
    # 面（暖黑，避免纯黑刺眼）
    "background": "#16120E",
    "card": "#27221D",
    "card-muted": "#201B16",
    "foreground": "#EDE6E1",
    "muted-foreground": "#A49D97",
    "border": "#362F29",
    "border-strong": "#49413A",
    "input": "#1B1612",
    "selection": "#38292F",
    # 品牌
    "primary": "#D281A7",
    "primary-hover": "#E390B7",
    "primary-foreground": "#181008",
    "secondary": "#412C35",
    "ring": "#D281A7",
    # 角色色
    "accent": "#8E9BE0",
    # 语义状态
    "success": "#7FB08D",
    "success-background": "#24312A",
    "warning": "#D0A06A",
    "warning-background": "#33291F",
    "danger": "#E2687A",
    "danger-background": "#3A2429",
}

#: ``theme -> 语义 token``；未知主题由 :func:`build_qss` 回退 light。
TOKENS: dict[str, dict[str, str]] = {"light": LIGHT, "dark": DARK}

# --------------------------------------------------------------------------- #
# 尺度 token
# --------------------------------------------------------------------------- #
#: 字号（px）：11 说明 / 12 次要 / 13 正文 / 14 小标题 / 18 大标题
FONT_SIZES: dict[str, int] = {"xs": 11, "sm": 12, "md": 13, "lg": 14, "xl": 18}
#: 圆角（px）：8 控件 / 12 卡片 / 16 浮层
RADII: dict[str, int] = {"sm": 8, "md": 12, "lg": 16}
#: 间距（px）：4 / 8 / 12 / 16 / 24
SPACING: dict[str, int] = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}
#: 动效（ms）：出现 120 / 常规 140 / 消失 220（Qt Widgets 暂由组件动画读取）
DURATIONS: dict[str, int] = {"appear": 120, "normal": 140, "disappear": 220}

#: 字体回退链（Microsoft YaHei UI → Microsoft YaHei → PingFang SC → Noto Sans SC → sans-serif）
FONT_FAMILIES: tuple[str, ...] = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans SC",
)
#: QSS 用的 font-family 串（带引号 + 通用回退）
FONT_FAMILY_QSS: str = ", ".join(f'"{name}"' for name in FONT_FAMILIES) + ", sans-serif"

#: 扁平尺度表（QSS 占位符名 -> 带单位的值）
SCALE: dict[str, str] = {
    "font-size-xs": f"{FONT_SIZES['xs']}px",
    "font-size-sm": f"{FONT_SIZES['sm']}px",
    "font-size-md": f"{FONT_SIZES['md']}px",
    "font-size-lg": f"{FONT_SIZES['lg']}px",
    "font-size-xl": f"{FONT_SIZES['xl']}px",
    "radius-sm": f"{RADII['sm']}px",
    "radius-md": f"{RADII['md']}px",
    "radius-lg": f"{RADII['lg']}px",
    "space-xs": f"{SPACING['xs']}px",
    "space-sm": f"{SPACING['sm']}px",
    "space-md": f"{SPACING['md']}px",
    "space-lg": f"{SPACING['lg']}px",
    "space-xl": f"{SPACING['xl']}px",
    "duration-appear": f"{DURATIONS['appear']}ms",
    "duration-normal": f"{DURATIONS['normal']}ms",
    "duration-disappear": f"{DURATIONS['disappear']}ms",
}


# --------------------------------------------------------------------------- #
# 全局 QSS（唯一一份；页面只允许用 role / variant / tone 这类属性选择器微调）
# --------------------------------------------------------------------------- #
_QSS = """
/* ===== 基础：全局字体 / 正文色（背景只画在顶层容器，避免卡片内"打洞"） ===== */
QWidget {{
    font-family: {font-family};
    font-size: {font-size-md};
    color: {foreground};
}}

/* ===== 顶层窗口底色 ===== */
QWidget#Root,
QWidget[role="page"],
QDialog,
QMainWindow {{
    background-color: {background};
}}

QScrollArea,
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}

/* ===== 卡片（Card 原子：圆角 12 / 内边距 16 / 1px 边） ===== */
QFrame[role="card"] {{
    background-color: {card};
    border: 1px solid {border};
    border-radius: {radius-md};
    padding: {space-lg};
}}
QFrame[role="card"][tone="muted"] {{
    background-color: {card-muted};
    padding: {space-md};
}}
QFrame[role="card"][tone="danger"] {{
    background-color: {danger-background};
    border-color: {danger};
}}
QFrame[role="card"][tone="success"] {{
    background-color: {success-background};
    border-color: {success};
}}
QFrame[role="card"][tone="warning"] {{
    background-color: {warning-background};
    border-color: {warning};
}}

/* ===== 标题 / 说明 / 语义语气 ===== */
QLabel[role="h1"] {{
    font-size: {font-size-xl};
    font-weight: 700;
    padding-bottom: {space-xs};
}}
QLabel[role="h2"] {{
    font-size: {font-size-lg};
    font-weight: 600;
    padding-bottom: {space-xs};
}}
QLabel[role="h3"] {{ font-size: {font-size-lg}; font-weight: 600; }}
QLabel[role="hint"] {{ color: {muted-foreground}; font-size: {font-size-sm}; }}
QLabel[role="caption"] {{ color: {muted-foreground}; font-size: {font-size-xs}; }}
QLabel[role="empty-title"] {{ font-size: {font-size-lg}; font-weight: 600; }}
QLabel[role="empty-body"] {{ color: {muted-foreground}; font-size: {font-size-sm}; }}
QLabel[tone="muted"] {{ color: {muted-foreground}; }}
QLabel[tone="error"], QLabel[tone="danger"] {{ color: {danger}; }}
QLabel[tone="warning"] {{ color: {warning}; }}
QLabel[tone="success"] {{ color: {success}; }}
QLabel[tone="accent"] {{ color: {accent}; }}

/* ===== 按钮：基础 / primary / ghost / danger / disabled ===== */
QPushButton {{
    min-height: 30px;
    padding: 0 {space-md};
    border: 1px solid {border};
    border-radius: {radius-sm};
    background-color: {card};
    color: {foreground};
}}
QPushButton:hover {{ background-color: {selection}; }}
QPushButton:pressed {{ background-color: {secondary}; }}
QPushButton:focus {{ border-color: {ring}; outline: none; }}
QPushButton:disabled {{
    color: {muted-foreground};
    background-color: {card-muted};
    border-color: {border};
}}

QPushButton[variant="primary"] {{
    background-color: {primary};
    border-color: {primary};
    color: {primary-foreground};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover,
QPushButton[variant="primary"]:pressed {{
    background-color: {primary-hover};
    border-color: {primary-hover};
}}
QPushButton[variant="primary"]:disabled {{
    background-color: {secondary};
    color: {muted-foreground};
    border-color: {border};
}}

QPushButton[variant="ghost"] {{
    background-color: transparent;
    border-color: transparent;
}}
QPushButton[variant="ghost"]:hover {{ background-color: {selection}; }}
QPushButton[variant="ghost"]:pressed {{ background-color: {secondary}; }}
QPushButton[variant="ghost"]:disabled {{
    background-color: transparent;
    border-color: transparent;
    color: {muted-foreground};
}}

QPushButton[variant="danger"] {{
    background-color: transparent;
    border-color: {danger};
    color: {danger};
}}
QPushButton[variant="danger"]:hover {{ background-color: {danger-background}; }}
QPushButton[variant="danger"]:disabled {{
    border-color: {border};
    color: {muted-foreground};
    background-color: transparent;
}}

/* ===== 输入：QLineEdit / QTextEdit / QPlainTextEdit ===== */
QLineEdit,
QTextEdit,
QPlainTextEdit {{
    background-color: {card};
    color: {foreground};
    border: 1px solid {border};
    border-radius: {radius-sm};
    padding: {space-sm} {space-md};
    selection-background-color: {selection};
    selection-color: {foreground};
}}
QLineEdit:focus,
QTextEdit:focus,
QPlainTextEdit:focus {{ border-color: {ring}; }}
QLineEdit:disabled,
QTextEdit:disabled,
QPlainTextEdit:disabled {{
    color: {muted-foreground};
    background-color: {card-muted};
}}
QSpinBox,
QDoubleSpinBox {{
    background-color: {input};
    color: {foreground};
    border: 1px solid {border};
    border-radius: {radius-sm};
    padding: 4px {space-sm};
    min-height: 28px;
}}
QSpinBox:focus,
QDoubleSpinBox:focus {{ border-color: {ring}; }}
QSpinBox:disabled,
QDoubleSpinBox:disabled {{
    color: {muted-foreground};
    background-color: {card-muted};
}}
QCheckBox {{
    color: {foreground};
    spacing: {space-sm};
}}
QCheckBox:disabled {{ color: {muted-foreground}; }}
QProgressBar {{
    background-color: {card-muted};
    border: 1px solid {border};
    border-radius: {radius-sm};
    text-align: center;
    color: {foreground};
}}
QProgressBar::chunk {{
    background-color: {accent};
    border-radius: {radius-sm};
}}

/* ===== 列表 / 导航 ===== */
QListWidget {{
    background-color: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    padding: {space-sm} {space-md};
    margin: {space-xs} 0;
    border-radius: {radius-sm};
    color: {foreground};
}}
QListWidget::item:hover {{ background-color: {selection}; }}
QListWidget::item:selected {{
    background-color: {secondary};
    color: {primary};
    font-weight: 600;
}}

QComboBox {{
    background-color: {input};
    color: {foreground};
    border: 1px solid {border};
    border-radius: {radius-sm};
    padding: 4px {space-sm};
    min-height: 28px;
}}
QComboBox:hover {{ border-color: {border-strong}; }}
QComboBox:focus {{ border-color: {ring}; }}
QComboBox:disabled {{ color: {muted-foreground}; background-color: {card-muted}; }}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background-color: {card};
    color: {foreground};
    border: 1px solid {border};
    padding: {space-xs};
    outline: none;
    selection-background-color: {secondary};
    selection-color: {primary};
}}
QComboBox QAbstractItemView::item {{
    min-height: 26px;
    padding: 4px {space-sm};
}}

/* ===== 菜单（托盘/右键）：避免全局正文色落在系统深色菜单上不可读 ===== */
QMenu {{
    background-color: {card};
    color: {foreground};
    border: 1px solid {border};
    padding: {space-xs};
}}
QMenu::item {{
    padding: {space-xs} {space-md};
    border-radius: {radius-sm};
}}
QMenu::item:selected {{
    background-color: {secondary};
    color: {primary};
}}
QMenu::item:disabled {{ color: {muted-foreground}; }}
QMenu::separator {{
    height: 1px;
    background-color: {border};
    margin: {space-xs} {space-sm};
}}

/* ===== 滚动条（细，悬停加深） ===== */
QScrollBar:vertical {{
    background: transparent;
    width: {space-md};
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background-color: {border};
    border-radius: {radius-sm};
    min-height: {space-xl};
}}
QScrollBar::handle:vertical:hover {{ background-color: {muted-foreground}; }}
QScrollBar:horizontal {{
    background: transparent;
    height: {space-md};
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background-color: {border};
    border-radius: {radius-sm};
    min-width: {space-xl};
}}
QScrollBar::handle:horizontal:hover {{ background-color: {muted-foreground}; }}
QScrollBar::add-line,
QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page,
QScrollBar::sub-page {{ background: transparent; }}

/* ===== 提示气泡 ===== */
QToolTip {{
    background-color: {foreground};
    color: {background};
    border: 1px solid {border};
    border-radius: {radius-sm};
    padding: {space-xs} {space-sm};
}}
"""


def build_qss(theme: str = "light") -> str:
    """返回整份应用样式表；``theme`` 取 ``"light"`` / ``"dark"``（未知回退 light）。"""
    key = str(theme or "light").strip().lower()
    palette = TOKENS.get(key) or LIGHT
    values: dict[str, str] = dict(palette)
    values.update(SCALE)
    values["font-family"] = FONT_FAMILY_QSS
    return _QSS.format(**values)
