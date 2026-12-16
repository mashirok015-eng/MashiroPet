# -*- coding: utf-8 -*-
"""UI token / 主题基础契约测试（standalone，不需要真窗口）。

覆盖 P0 的 4 条硬约束（design-ui-console §2.1 / §4）：

1. :func:`host.ui.tokens.build_qss`：无未替换占位符、包含关键选择器、light/dark 背景不同；
2. ``#rrggbb`` 只在 ``host/ui/tokens.py`` 出现（theme.py 与生成结果都不新增裸色值）；
3. 语义 token / 尺度 token 齐全（字号 11/12/13/14/18、圆角 8/12/16、
   间距 4/8/12/16/24、动效 120/140/220ms）；
4. :func:`host.ui.theme.apply_theme`：light/dark/system 不崩、system 先按 light、
   未知值/坏配置回退 light、幂等（同一 app 不重复 setStyleSheet）。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_ui_tokens.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# 与 test_ui_accept_s6 / test_ui_s6 同口径：Qt 全部 offscreen（本测试理论不建窗口，
# 但 theme.apply_theme 会 import QFont，仍先固定平台避免任何真窗口/驱动依赖）。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.ui import theme as ui_theme                                  # noqa: E402
from host.ui import tokens as ui_tokens                                # noqa: E402

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
_PLACEHOLDER = re.compile(r"\{[a-zA-Z][a-zA-Z0-9_-]*\}")

#: design-ui-console §2.1 规定的语义 token（新增颜色必须先加进 tokens.py）
SEMANTIC_TOKENS = (
    "background", "card", "card-muted", "foreground", "muted-foreground",
    "border", "primary", "primary-hover", "primary-foreground", "secondary",
    "accent", "success", "warning", "danger", "danger-background",
    "success-background", "warning-background", "ring", "selection",
)

#: QSS 必须覆盖的选择器（P0 组件契约）
QSS_SELECTORS = (
    "QWidget {",
    "QDialog,",
    "QMainWindow {",
    "QPushButton {",
    'QPushButton[variant="primary"] {',
    'QPushButton[variant="ghost"] {',
    'QPushButton[variant="danger"] {',
    "QPushButton:disabled {",
    "QLineEdit,",
    "QTextEdit,",
    "QPlainTextEdit {",
    "QListWidget {",
    "QScrollBar:vertical",
    "QScrollBar::handle:vertical",
    'QLabel[role="h1"] {',
    'QLabel[role="hint"]',
    'QLabel[tone="error"]',
    'QFrame[role="card"] {',
    "QToolTip {",
)

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


# --------------------------------------------------------------------------- #
# 测试替身：不建 QApplication，只记录调用
# --------------------------------------------------------------------------- #
class FakeApp:
    """最小 QApplication 替身：记录 setStyleSheet / setFont。"""

    def __init__(self) -> None:
        self.stylesheets: list[str] = []
        self.fonts: list[object] = []

    def setStyleSheet(self, qss: str) -> None:                         # noqa: N802
        self.stylesheets.append(str(qss))

    def setFont(self, font: object) -> None:                           # noqa: N802
        self.fonts.append(font)


class StyleOnlyApp:
    """故意没有 setFont：apply_theme 必须不崩。"""

    def __init__(self) -> None:
        self.stylesheets: list[str] = []

    def setStyleSheet(self, qss: str) -> None:                         # noqa: N802
        self.stylesheets.append(str(qss))


class FakeCfg:
    """ConfigManagerLike：只实现 get(dotted, default)。"""

    def __init__(self, theme: str = "light") -> None:
        self.theme = theme

    def get(self, key: str, default=None):
        return self.theme if key == "ui.theme" else default


class BrokenCfg:
    def get(self, *_a, **_k):
        raise RuntimeError("boom")


def _token_colors() -> set[str]:
    return {str(value).lower() for palette in ui_tokens.TOKENS.values()
            for value in palette.values()}


# --------------------------------------------------------------------------- #
# 1. token 完整性 + 尺度
# --------------------------------------------------------------------------- #
def test_semantic_tokens_complete() -> None:
    for name in ("light", "dark"):
        palette = ui_tokens.TOKENS.get(name) or {}
        missing = [key for key in SEMANTIC_TOKENS if key not in palette]
        check(f"{name}_semantic_tokens_complete", not missing, f"缺失={missing}")
        bad = [key for key, value in palette.items()
               if not (isinstance(value, str) and _HEX.fullmatch(value))]
        check(f"{name}_token_values_are_hex", not bad, f"非法值={bad}")

    check("light_dark_are_distinct",
          ui_tokens.TOKENS["light"]["background"] != ui_tokens.TOKENS["dark"]["background"],
          f"light={ui_tokens.TOKENS['light']['background']}"
          f" dark={ui_tokens.TOKENS['dark']['background']}")


def test_scale_tokens() -> None:
    check("font_sizes_11_12_13_14_18",
          sorted(ui_tokens.FONT_SIZES.values()) == [11, 12, 13, 14, 18],
          f"FONT_SIZES={ui_tokens.FONT_SIZES}")
    check("radii_8_12_16",
          sorted(ui_tokens.RADII.values()) == [8, 12, 16],
          f"RADII={ui_tokens.RADII}")
    check("spacing_4_8_12_16_24",
          sorted(ui_tokens.SPACING.values()) == [4, 8, 12, 16, 24],
          f"SPACING={ui_tokens.SPACING}")
    check("durations_120_140_220",
          sorted(ui_tokens.DURATIONS.values()) == [120, 140, 220],
          f"DURATIONS={ui_tokens.DURATIONS}")
    check("font_fallback_chain",
          ui_tokens.FONT_FAMILIES[:2] == ("Microsoft YaHei UI", "Microsoft YaHei")
          and "PingFang SC" in ui_tokens.FONT_FAMILIES
          and "Noto Sans SC" in ui_tokens.FONT_FAMILIES
          and ui_tokens.FONT_FAMILY_QSS.endswith(", sans-serif"),
          f"FONT_FAMILIES={ui_tokens.FONT_FAMILIES}")


# --------------------------------------------------------------------------- #
# 2. build_qss 生成结果
# --------------------------------------------------------------------------- #
def test_build_qss_light_dark() -> None:
    light = ui_tokens.build_qss("light")
    dark = ui_tokens.build_qss("dark")

    check("build_qss_returns_nonempty", len(light) > 1000 and len(dark) > 1000,
          f"light={len(light)} 字符 dark={len(dark)} 字符")
    for name, qss in (("light", light), ("dark", dark)):
        leftovers = _PLACEHOLDER.findall(qss)
        check(f"{name}_qss_no_unreplaced_placeholder", not leftovers,
              f"残留={sorted(set(leftovers))[:5]}")
        missing = [selector for selector in QSS_SELECTORS if selector not in qss]
        check(f"{name}_qss_has_key_selectors", not missing, f"缺失={missing}")

    light_bg = ui_tokens.TOKENS["light"]["background"]
    dark_bg = ui_tokens.TOKENS["dark"]["background"]
    check("qss_light_dark_backgrounds_differ",
          f"background-color: {light_bg};" in light
          and f"background-color: {dark_bg};" in dark
          and f"background-color: {dark_bg};" not in light,
          f"light {light_bg} / dark {dark_bg}")

    check("build_qss_unknown_theme_falls_back_light",
          ui_tokens.build_qss("solarized") == light,
          "未知主题回退 light（与 build_qss('light') 一致）")
    check("build_qss_dark_reuses_scale_tokens",
          "border-radius: 12px;" in dark and "font-size: 13px;" in dark,
          "尺度 token 由 tokens.py 注入（dark 也带 12px / 13px）")


# --------------------------------------------------------------------------- #
# 3. 裸色值只允许在 tokens.py
# --------------------------------------------------------------------------- #
def test_hex_colors_only_in_tokens() -> None:
    token_colors = _token_colors()
    tokens_src = (APP_ROOT / "host" / "ui" / "tokens.py").read_text(encoding="utf-8")
    theme_src = (APP_ROOT / "host" / "ui" / "theme.py").read_text(encoding="utf-8")

    declared = {value.lower() for value in _HEX.findall(tokens_src)}
    check("tokens_file_declares_all_colors", declared == token_colors,
          f"文件={len(declared)} 个 / token={len(token_colors)} 个")
    check("theme_file_has_no_bare_hex", not _HEX.findall(theme_src),
          "theme.py 只引用语义 token，不写裸色值")

    for name in ("light", "dark"):
        qss = ui_tokens.build_qss(name)
        used = {value.lower() for value in _HEX.findall(qss)}
        theme_colors = {value.lower() for value in ui_tokens.TOKENS[name].values()}
        extra = sorted(used - token_colors)
        check(f"{name}_qss_colors_all_from_tokens", not extra, f"额外色值={extra}")
        check(f"{name}_qss_uses_every_token",
              used == theme_colors,
              f"未使用={sorted(theme_colors - used)}")


# --------------------------------------------------------------------------- #
# 4. apply_theme：light/dark/system、异常兜底、幂等、字体
# --------------------------------------------------------------------------- #
def test_apply_theme_themes() -> None:
    system_expected = ui_theme.detect_system_theme()
    cases = (("light", "light"), ("dark", "dark"), ("system", system_expected),
             ("solarized", "light"), ("", "light"))
    for configured, expected in cases:
        app = FakeApp()
        actual = ui_theme.apply_theme(app, FakeCfg(configured))
        check(f"apply_theme_{configured or 'empty'}_to_{expected}", actual == expected,
              f"ui.theme={configured!r} → {actual}")
        check(f"apply_theme_{configured or 'empty'}_qss_applied",
              len(app.stylesheets) == 1
              and app.stylesheets[0] == ui_tokens.build_qss(expected),
              f"setStyleSheet 次数={len(app.stylesheets)}")
        check(f"apply_theme_{configured or 'empty'}_font_applied",
              len(app.fonts) == 1, f"setFont 次数={len(app.fonts)}")

    check("apply_theme_none_app_returns_theme", ui_theme.apply_theme(None, FakeCfg("dark")) == "dark",
          "没有 app 时不崩，仍返回解析后的主题（调用方可记录日志）")
    check("apply_theme_none_cfg_defaults_light", ui_theme.apply_theme(FakeApp(), None) == "light",
          "cfg=None → light")

    broken_app = FakeApp()
    actual = ui_theme.apply_theme(broken_app, BrokenCfg())
    check("apply_theme_broken_cfg_falls_back_light",
          actual == "light" and len(broken_app.stylesheets) == 1,
          "cfg.get 抛异常 → 回退 light，不抛到 Qt")

    no_font_app = StyleOnlyApp()
    actual = ui_theme.apply_theme(no_font_app, FakeCfg("light"))
    check("apply_theme_without_set_font_survives",
          actual == "light" and len(no_font_app.stylesheets) == 1,
          "app 没有 setFont 时只跳字体，不影响 QSS")


def test_apply_theme_idempotent() -> None:
    app = FakeApp()
    cfg = FakeCfg("dark")
    first = ui_theme.apply_theme(app, cfg)
    second = ui_theme.apply_theme(app, cfg)
    check("apply_theme_same_input_same_result", first == second == "dark",
          f"{first} / {second}")
    check("apply_theme_idempotent_single_setstylesheet", len(app.stylesheets) == 1,
          f"重复调用只应用一次（实际 {len(app.stylesheets)} 次）")
    check("apply_theme_idempotent_single_font", len(app.fonts) == 1,
          f"重复调用只设一次字体（实际 {len(app.fonts)} 次）")

    switched = ui_theme.apply_theme(app, FakeCfg("light"))
    check("apply_theme_switches_on_change",
          switched == "light" and len(app.stylesheets) == 2
          and app.stylesheets[1] == ui_tokens.build_qss("light"),
          f"light/dark 切换会重新 setStyleSheet（{len(app.stylesheets)} 次）")


def test_application_font_fallback() -> None:
    app = FakeApp()
    ui_theme.apply_theme(app, FakeCfg("light"))
    try:
        font = app.fonts[0]
        families = [str(name) for name in font.families()]
        check("app_font_has_fallback_chain",
              families[:2] == ["Microsoft YaHei UI", "Microsoft YaHei"],
              f"families={families}")
        check("app_font_uses_token_size", int(font.pixelSize()) == ui_tokens.FONT_SIZES["md"],
              f"pixelSize={font.pixelSize()}（token={ui_tokens.FONT_SIZES['md']}）")
    except Exception as exc:                                            # noqa: BLE001
        check("app_font_inspectable", False, f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# 5. app.py 接线 + 死链（只读文本断言）
# --------------------------------------------------------------------------- #
def test_app_wiring_and_dead_link() -> None:
    app_src = (APP_ROOT / "host" / "ui" / "app.py").read_text(encoding="utf-8")
    check("app_applies_theme_after_qapplication",
          "apply_theme(self.app, cfg)" in app_src,
          "UiBridge 在 QApplication 创建后调用 apply_theme(app, cfg)")
    check("app_logs_actual_theme", "self.theme = apply_theme(self.app, cfg)" in app_src
          and "全局主题：%s" in app_src,
          "实际主题名写入日志（便于排查 ui.theme）")
    check("app_dead_link_fixed",
          "1-首次配置.cmd" not in app_src and "1-启动与设置.cmd" in app_src,
          "死链 1-首次配置.cmd → 1-启动与设置.cmd")


def main() -> int:
    print("UI token / theme 基础契约（standalone，offscreen，无真窗口）")
    print("=" * 78)
    for fn in (
        test_semantic_tokens_complete,
        test_scale_tokens,
        test_build_qss_light_dark,
        test_hex_colors_only_in_tokens,
        test_apply_theme_themes,
        test_apply_theme_idempotent,
        test_application_font_fallback,
        test_app_wiring_and_dead_link,
    ):
        fn()
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"UI token/theme tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _d in _RESULTS if not ok]
    print(f"UI token/theme tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
