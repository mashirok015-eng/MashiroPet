"""自适应气泡配色：桌宠没有舞台底板，可读性必须自己兜底。

问题：气泡压在用户的壁纸上，可能是纯白、纯黑，也可能是高对比花纹；
      同一个固定深色气泡，在暗壁纸上会糊成一块。

做法（来自 `_data/ui-kit-20261207/.../starter/pet_bubble_contrast.py` 并适配本仓库）：

1. **环形采样**：只取气泡外扩 ``band`` 像素的环带，跳过气泡内部，避免
   "自己的像素污染自己"；
2. **亮度中位数**：`statistics.median` 比均值抗局部极值（壁纸里的白发/白墙）；
3. **滞回带 0.08**：``0.26 ~ 0.34`` 之间维持当前皮肤，明暗交界处不闪；
4. **节流 800ms**：只在气泡出现/移动时重算，不跟帧；
5. **失败回退深色**：采样拿不到像素（远程桌面、权限、offscreen）→ 深色卡。

依赖：只用标准库；Qt 只在 :func:`sample_ring` 里延迟导入，所以纯函数部分
可以在没有 QApplication 的测试里直接 import。
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Callable, Iterable, Sequence

# ---------------------------------------------------------------- 亮度计算


def _linear(channel: float) -> float:
    """sRGB 通道 → 线性光（WCAG 2.1）。"""
    channel /= 255.0
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def relative_luminance(r: int, g: int, b: int) -> float:
    """0（黑）..1（白）。"""
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def median_luminance(pixels: Iterable[Sequence[int]]) -> float:
    """对一批 (r,g,b) 取亮度中位数——中位数比均值抗局部极值（比如角色白发）。"""
    values = [relative_luminance(p[0], p[1], p[2]) for p in pixels]
    return median(values) if values else 0.5


def contrast_ratio(l1: float, l2: float) -> float:
    """WCAG 对比度，(亮+0.05)/(暗+0.05)。正文建议 ≥ 4.5。"""
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------- 皮肤定义


@dataclass(frozen=True)
class BubblePalette:
    name: str
    fill: tuple[int, int, int, int]      # QColor(r,g,b,a)
    border: tuple[int, int, int, int]
    text: tuple[int, int, int, int]
    shadow: tuple[int, int, int, int]    # 文字阴影色（paintEvent 先画 (0,1) 偏移）
    tail_overlap: bool = True            # 尾巴是否与主体同色

    def text_luminance(self) -> float:
        return relative_luminance(*self.text[:3])

    def fill_luminance(self) -> float:
        # 半透明填充与底色的近似合成由调用方保证：这里只算填充自身
        return relative_luminance(*self.fill[:3])


#: 深色卡：底亮时用（接近原 MashiroPet 的默认皮肤，稍微提亮一点）。
DARK = BubblePalette(
    name="dark",
    fill=(26, 28, 36, 226),
    border=(255, 255, 255, 78),
    text=(242, 244, 250, 255),
    shadow=(0, 0, 0, 150),
)

#: 浅色卡：底暗时用。暖白底 + 深墨字，和设置窗是同一套色。
LIGHT = BubblePalette(
    name="light",
    fill=(255, 253, 250, 236),
    border=(64, 59, 54, 46),
    text=(40, 36, 33, 255),
    shadow=(255, 255, 255, 110),
)

PALETTES = {"dark": DARK, "light": LIGHT}
DEFAULT_SCHEME = "dark"

#: 滞回阈值：底亮 > 0.34 用深色卡；底暗 < 0.26 用浅色卡；带内维持现状。
DARK_CARD_ABOVE = 0.34
DARK_CARD_BELOW = 0.26


def choose_scheme(
    luminance: float,
    current: str = DEFAULT_SCHEME,
    *,
    dark_card_above: float = DARK_CARD_ABOVE,
    dark_card_below: float = DARK_CARD_BELOW,
) -> str:
    """带滞回的皮肤选择。

    底亮 → 深色卡；底暗 → 浅色卡。
    两个阈值的差（0.08）就是滞回带：落在带内维持现状，避免壁纸明暗交界处闪烁。
    """
    if current == "dark":
        return "dark" if luminance > dark_card_below else "light"
    return "light" if luminance < dark_card_above else "dark"


def palette_for(luminance: float, current: str = DEFAULT_SCHEME) -> BubblePalette:
    return PALETTES[choose_scheme(luminance, current)]


def assess(luminance: float, palette: BubblePalette) -> dict:
    """给诊断面板/日志用的一行结论。

    近似：卡片填充 alpha 越高，底色影响越小；正文压在卡片上（不是直接压壁纸）。
    """
    alpha = palette.fill[3] / 255.0
    backdrop = luminance * (1 - alpha) + palette.fill_luminance() * alpha
    ratio = contrast_ratio(palette.text_luminance(), backdrop)
    return {
        "backdrop_luminance": round(luminance, 3),
        "palette": palette.name,
        "approx_contrast": round(ratio, 2),
        "wcag_aa": ratio >= 4.5,
    }


# ---------------------------------------------------------------- Qt 采样（可选）


def sample_ring(screen, rect, *, band: int = 24, step: int = 6) -> float | None:
    """采样 ``rect`` 外扩 ``band`` 像素的环带（跳过 rect 内部），返回亮度中位数。

    - 环带避开气泡/角色本体，减少"自己的像素污染自己"；
    - ``step`` 控制采样密度，6 px 在 1440p 上约 2~3 千点，耗时 < 3 ms；
    - 拿不到图（``grabWindow`` 返回 null / 平台不支持 / 权限拒绝）→ 返回 ``None``，
      由调用方回退深色，绝不因为一次采样失败把气泡弄没。

    参数 ``rect`` 用 ``(x, y, w, h)`` 的屏幕全局坐标（Qt 逻辑像素）。
    """
    from PySide6.QtCore import QRect  # 延迟导入：无 Qt 环境也能 import 本模块

    try:
        x, y, w, h = (int(v) for v in rect)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None

    # Windows/X11 的 QScreen::grabWindow(0, x, y, ...) 的 x/y 是**相对该屏幕原点**的；
    # 气泡 rect 是全局坐标 → 副屏上必须先减掉屏幕原点（Qt 文档明确平台相关）。
    offset_x = offset_y = 0
    try:
        geometry = screen.geometry()
        offset_x, offset_y = int(geometry.x()), int(geometry.y())
    except Exception:                                  # noqa: BLE001
        pass

    outer = QRect(x - offset_x - band, y - offset_y - band,
                  w + 2 * band, h + 2 * band)
    try:
        grabbed = screen.grabWindow(0, outer.x(), outer.y(), outer.width(), outer.height())
    except Exception:                                  # noqa: BLE001
        return None
    if grabbed is None or grabbed.isNull():
        return None

    # QScreen.grabWindow() 在 Qt 6 返回 QPixmap；QImage 才有 pixelColor()。
    # 两者都兼容（也方便测试注入假图）。
    if hasattr(grabbed, "pixelColor"):
        image = grabbed
    else:
        to_image = getattr(grabbed, "toImage", None)
        image = to_image() if callable(to_image) else None
        if image is None or image.isNull():
            return None

    dpr = float(image.devicePixelRatio() or 1.0)
    # grabWindow 的入参是逻辑像素，pixmap 是物理像素；内矩形换算到物理坐标再跳过。
    inner_x0, inner_y0 = band * dpr, band * dpr
    inner_x1, inner_y1 = (band + w) * dpr, (band + h) * dpr
    samples = []
    for py in range(0, image.height(), step):
        for px in range(0, image.width(), step):
            if inner_x0 <= px < inner_x1 and inner_y0 <= py < inner_y1:
                continue
            color = image.pixelColor(px, py)
            samples.append((color.red(), color.green(), color.blue()))
    return median_luminance(samples)


Sampler = Callable[[object, Sequence[int]], "float | None"]


class ContrastProbe:
    """节流 + 滞回 + 失败回退的气泡皮肤探针。

    用法::

        probe = ContrastProbe()
        palette = probe.update(screen, bubble_rect, now_ms=monotonic_ms)
        palette = probe.update(screen, bubble_rect, now_ms=..., force=True)  # 气泡刚出现

    ``sampler`` 可注入（测试用假采样器，不碰真实屏幕）。
    """

    def __init__(self, *, min_interval_ms: int = 800, sampler: Sampler | None = None) -> None:
        self.min_interval_ms = max(0, int(min_interval_ms))
        self._sampler: Sampler = sampler or sample_ring
        self._last_ts: int | None = None
        self.last_luminance: float | None = None
        self.samples = 0                    # 真正调用采样器的次数（节流期间不涨）
        self._scheme = DEFAULT_SCHEME

    @property
    def scheme(self) -> str:
        return self._scheme

    @property
    def palette(self) -> BubblePalette:
        return PALETTES[self._scheme]

    def update(
        self,
        screen,
        rect,
        *,
        now_ms: int,
        current: str | None = None,
        force: bool = False,
    ) -> BubblePalette:
        """返回当前应使用的皮肤；``force=True`` 忽略节流（气泡刚出现时用）。"""
        if current in PALETTES:
            self._scheme = current
        if (
            not force
            and self._last_ts is not None
            and int(now_ms) - self._last_ts < self.min_interval_ms
        ):
            return PALETTES[self._scheme]

        self._last_ts = int(now_ms)
        self.samples += 1
        try:
            luminance = self._sampler(screen, rect)
        except Exception:                              # noqa: BLE001
            luminance = None
        if luminance is None:
            # 采样失败 → 默认深色（与基线皮肤一致，保证可见）。
            self.last_luminance = None
            self._scheme = DEFAULT_SCHEME
            return DARK

        self.last_luminance = float(luminance)
        self._scheme = choose_scheme(self.last_luminance, self._scheme)
        return PALETTES[self._scheme]
