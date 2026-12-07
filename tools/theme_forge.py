"""主题锻造器：从一个品牌色生成整套 token（含深色），让"换色调"变成改一个参数。

原理：所有中性色（纸底、卡片、描边、次要文字）都在 OKLCH 空间里由「品牌色相 + 中性冷暖」
     推导，而不是手写 24 个 hex。这样换色只动色相，明度/对比关系保持不变——
     界面不会因为换色而变脏或变糊。

用法：
    python theme_forge.py --list
    python theme_forge.py --preset sakura --patch          # 打印可直接粘贴的 LIGHT/DARK
    python theme_forge.py --brand "#5b7fa6" --neutral cool --out palette_ocean.py
    python theme_forge.py --shift-hue -30 --from host_ui_tokens.py   # 整体旋转色相

只依赖标准库。
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

# ------------------------------------------------------------------ 色彩空间


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def hex_to_oklch(value: str) -> tuple[float, float, float]:
    value = value.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    r, g, b = _srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)

    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))

    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    b_ = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    C = math.hypot(a, b_)
    h = math.degrees(math.atan2(b_, a)) % 360
    return L, C, h


def oklch_to_rgb(L: float, C: float, h: float) -> tuple[float, float, float]:
    a = C * math.cos(math.radians(h))
    b_ = C * math.sin(math.radians(h))

    l_ = L + 0.3963377774 * a + 0.2158037573 * b_
    m_ = L - 0.1055613458 * a - 0.0638541728 * b_
    s_ = L - 0.0894841775 * a - 1.2914855480 * b_
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3

    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return tuple(_linear_to_srgb(max(0.0, min(1.0, v))) for v in (r, g, b))


def _in_gamut(L: float, C: float, h: float, eps: float = 1e-4) -> bool:
    a = C * math.cos(math.radians(h))
    b_ = C * math.sin(math.radians(h))
    l_ = L + 0.3963377774 * a + 0.2158037573 * b_
    m_ = L - 0.1055613458 * a - 0.0638541728 * b_
    s_ = L - 0.0894841775 * a - 1.2914855480 * b_
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return all(-eps <= v <= 1 + eps for v in (r, g, b))


def oklch_to_hex(L: float, C: float, h: float) -> str:
    """超出 sRGB 时保色相降彩度，而不是硬裁剪（硬裁剪会偏色发脏）。"""
    L = max(0.0, min(1.0, L))
    if not _in_gamut(L, C, h):
        lo, hi = 0.0, C
        for _ in range(22):
            mid = (lo + hi) / 2
            if _in_gamut(L, mid, h):
                lo = mid
            else:
                hi = mid
        C = lo
    r, g, b = oklch_to_rgb(L, C, h)
    return "#{:02x}{:02x}{:02x}".format(*(round(v * 255) for v in (r, g, b)))


# ------------------------------------------------------------------ 对比度


def _luminance(hex_color: str) -> float:
    v = hex_color.lstrip("#")
    r, g, b = (_srgb_to_linear(int(v[i:i + 2], 16) / 255) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------------------------------------------------ 主题生成

NEUTRAL_HUE = {"warm": 62.0, "cool": 248.0, "tinted": None}  # None = 跟品牌色


def build(brand: str, *, neutral: str = "warm", mode: str = "light") -> dict[str, str]:
    _, brand_c, brand_h = hex_to_oklch(brand)
    nh = brand_h if neutral == "tinted" else NEUTRAL_HUE.get(neutral, 62.0)

    def n(dl: float, dc: float, hue: float | None = None) -> str:
        return oklch_to_hex(dl, dc, nh if hue is None else hue)

    def b(l: float, c_scale: float = 1.0, hue: float | None = None) -> str:
        return oklch_to_hex(l, brand_c * c_scale, brand_h if hue is None else hue)

    if mode == "light":
        background = n(0.988, 0.006)
        card = n(0.962, 0.008)
        card_raised = n(0.996, 0.004)
        muted = n(0.962, 0.008)
        border = n(0.902, 0.012)
        border_strong = n(0.845, 0.014)
        foreground = n(0.330, 0.020)
        muted_foreground = n(0.540, 0.016)
        input_bg = "#ffffff"
        primary = _fit_primary(brand_h, brand_c, mode)
        primary_hover = oklch_to_hex(*_shift_lightness(primary, -0.045))
        secondary = b(0.905, 0.22)
        secondary_fg = b(0.420, 0.55)
        selection = b(0.935, 0.14)
        primary_fg = n(0.995, 0.004)
    else:
        background = n(0.185, 0.010)
        card = n(0.225, 0.012)
        card_raised = n(0.255, 0.012)
        muted = n(0.225, 0.012)
        border = n(0.310, 0.014)
        border_strong = n(0.380, 0.016)
        foreground = n(0.930, 0.010)
        muted_foreground = n(0.700, 0.012)
        input_bg = n(0.205, 0.012)
        primary = _fit_primary(brand_h, brand_c, mode)
        primary_hover = oklch_to_hex(*_shift_lightness(primary, 0.05))
        secondary = b(0.320, 0.25)
        secondary_fg = b(0.870, 0.40)
        selection = b(0.300, 0.18)
        primary_fg = n(0.180, 0.020)

    return {
        "background": background,
        "foreground": foreground,
        "card": card,
        "card-raised": card_raised,
        "muted": muted,
        "muted-foreground": muted_foreground,
        "border": border,
        "border-strong": border_strong,
        "input": input_bg,
        "selection": selection,
        "primary": primary,
        "primary-hover": primary_hover,
        "primary-foreground": primary_fg,
        "secondary": secondary,
        "secondary-foreground": secondary_fg,
        "ring": primary,
        "danger": "#bb394b" if mode == "light" else "#e2687a",
        "danger-background": "#fbe9ec" if mode == "light" else "#3a2429",
        "success": "#4a7859" if mode == "light" else "#7fb08d",
        "success-background": "#e7efe8" if mode == "light" else "#24312a",
        "warning": "#9a6732" if mode == "light" else "#d0a06a",
        "warning-background": "#f5ece0" if mode == "light" else "#33291f",
    }


def _shift_lightness(hex_color: str, delta: float) -> tuple[float, float, float]:
    L, C, h = hex_to_oklch(hex_color)
    return max(0.0, min(1.0, L + delta)), C, h


def _fit_primary(hue: float, chroma: float, mode: str) -> str:
    """在主色上找到一个"按钮填充够深/够亮、白字对比度过关"的明度。"""
    c = min(chroma, 0.15 if mode == "light" else 0.11)
    if mode == "light":
        L = 0.560
        while L > 0.380:
            color = oklch_to_hex(L, c, hue)
            if contrast(color, "#fffdfa") >= 4.6:
                return color
            L -= 0.012
        return oklch_to_hex(0.380, c, hue)
    L = 0.700
    while L < 0.860:
        color = oklch_to_hex(L, c, hue)
        if contrast(color, "#241c20") >= 4.6:
            return color
        L += 0.012
    return oklch_to_hex(0.860, c, hue)


# ------------------------------------------------------------------ 预设

PRESETS = {
    "sakura": ("#d16d9e", "warm", "樱粉 · MashiroPet 原生品牌色"),
    "ocean": ("#5b7fa6", "cool", "海蓝 · 冷静、夜间友好"),
    "amber": ("#b5793a", "warm", "琥珀 · 暖秋、亲和"),
    "ink": ("#4a7a63", "tinted", "松绿 · 安静、低存在感"),
    "lavender": ("#8b7bb8", "tinted", "薰衣草 · 梦幻、偏紫"),
    "graphite": ("#6e6a66", "warm", "石墨 · 几乎无彩，最不抢戏"),
}


def _fmt_python(palette_light: dict, palette_dark: dict, brand: str, label: str) -> str:
    def block(name: str, data: dict) -> str:
        rows = "\n".join(f'    "{k}": "{v}",' for k, v in data.items())
        return f"{name}.update({{\n{rows}\n}})\n"

    return (
        f'"""由 theme_forge.py 生成：{label}（品牌色 {brand}）。\n\n'
        f"把下面两段粘到 host/ui/tokens.py 的 LIGHT / DARK 定义之后即可。\n"
        f"用 update 而不是整体替换：只改配色，保留 radius / duration / font-* 等非颜色键。\n"
        f'"""\n\n'
        + block("LIGHT", palette_light)
        + "\n"
        + block("DARK", palette_dark)
    )


def _report(palette_light: dict, palette_dark: dict) -> str:
    lines = []
    for mode, p in (("light", palette_light), ("dark", palette_dark)):
        fg = contrast(p["foreground"], p["background"])
        muted = contrast(p["muted-foreground"], p["background"])
        btn = contrast(p["primary-foreground"], p["primary"])
        ok = fg >= 7 and muted >= 4.5 and btn >= 4.5
        lines.append(
            f"  {mode:5s} 正文 {fg:5.2f}:1  次要 {muted:4.2f}:1  按钮 {btn:4.2f}:1  "
            f"{'OK' if ok else 'LOW <- 对比度不足'}"
        )
    return "\n".join(lines)


def main() -> None:
    try:  # Windows 控制台默认 GBK，避免中文/符号直接崩掉
        import sys
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    ap = argparse.ArgumentParser(description="从品牌色生成整套 UI token")
    ap.add_argument("--brand", help="品牌色 hex，如 #d16d9e")
    ap.add_argument("--preset", choices=sorted(PRESETS), help="使用预设")
    ap.add_argument("--neutral", choices=["warm", "cool", "tinted"], default="warm",
                    help="中性色冷暖：warm/cool/tinted（tinted=跟随品牌色相，最协调）")
    ap.add_argument("--out", help="输出 Python 文件")
    ap.add_argument("--json", help="输出 JSON 文件")
    ap.add_argument("--patch", action="store_true", help="打印可直接粘贴的 LIGHT/DARK 代码块")
    ap.add_argument("--list", action="store_true", help="列出预设")
    args = ap.parse_args()

    if args.list:
        for name, (hex_value, neutral, desc) in PRESETS.items():
            print(f"{name:9s} {hex_value}  neutral={neutral:6s} {desc}")
        return

    if args.preset:
        brand, neutral, label = PRESETS[args.preset]
        neutral = args.neutral if args.neutral != "warm" or neutral == "warm" else neutral
        label = f"{label} / {args.preset}"
    elif args.brand:
        brand, neutral, label = args.brand, args.neutral, "自定义"
    else:
        ap.error("需要 --brand 或 --preset")

    light = build(brand, neutral=neutral, mode="light")
    dark = build(brand, neutral=neutral, mode="dark")
    print(f"品牌 {brand} · 中性 {neutral} · {label}")
    print(_report(light, dark))

    if args.patch:
        print()
        print(_fmt_python(light, dark, brand, label))
    if args.out:
        Path(args.out).write_text(_fmt_python(light, dark, brand, label), encoding="utf-8")
        print(f"已写入 {args.out}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"brand": brand, "neutral": neutral, "light": light, "dark": dark},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"已写入 {args.json}")


if __name__ == "__main__":
    main()
