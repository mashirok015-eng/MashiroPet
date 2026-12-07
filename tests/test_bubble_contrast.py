# -*- coding: utf-8 -*-
"""气泡自适应对比度纯函数自证（`pet/bubble_contrast.py`）。

覆盖：

* WCAG 亮度 / 对比度 / 中位数；
* 深/浅两套皮肤在纯白、纯黑壁纸上的近似对比度 ≥ 4.5:1；
* 滞回带宽 0.08（``0.26 ~ 0.34`` 维持现状，明暗交界不闪）；
* 800ms 节流与 ``force`` 放行；
* 采样失败（null 图 / 抛异常）回退深色；
* 环形采样确实跳过气泡内部（用假 QScreen/QPixmap，不抓真实桌面）。

不弹真窗口、不联网；纯函数测试连 QApplication 都不需要。

跑法::

    cd D:\\MashiroPet
    .venv\\Scripts\\python.exe tests/test_bubble_contrast.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

from pet import bubble_contrast as bc                       # noqa: E402


# --------------------------------------------------------------------------- #
# 假 QScreen / QPixmap：只实现 sample_ring 用到的接口
# --------------------------------------------------------------------------- #
class _FakeColor:
    def __init__(self, r: int, g: int, b: int) -> None:
        self._r, self._g, self._b = r, g, b

    def red(self) -> int:
        return self._r

    def green(self) -> int:
        return self._g

    def blue(self) -> int:
        return self._b


class _FakeImage:
    """内存小图：内部矩形刷白，环带刷黑，用于验证「跳过内部」。"""

    def __init__(self, width: int, height: int, *, inner=None, dpr: float = 1.0) -> None:
        self._w, self._h = int(width), int(height)
        self._inner = inner
        self._dpr = dpr
        self.sampled: list[tuple[int, int]] = []

    def isNull(self) -> bool:
        return False

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h

    def devicePixelRatio(self) -> float:
        return self._dpr

    def pixelColor(self, x: int, y: int) -> _FakeColor:
        self.sampled.append((int(x), int(y)))
        if self._inner is not None:
            x0, y0, x1, y1 = self._inner
            if x0 <= x < x1 and y0 <= y < y1:
                return _FakeColor(255, 255, 255)
        return _FakeColor(0, 0, 0)


class _FakeScreen:
    def __init__(self, image) -> None:
        self.image = image
        self.calls: list[tuple[int, int, int, int]] = []

    def grabWindow(self, wid, x, y, w, h):              # noqa: N802 (Qt 命名)
        self.calls.append((int(wid), int(x), int(y), int(w), int(h)))
        return self.image


class _NullScreen(_FakeScreen):
    class _NullImage:
        def isNull(self) -> bool:
            return True

    def __init__(self) -> None:
        super().__init__(self._NullImage())


# --------------------------------------------------------------------------- #
# ① 基础纯函数
# --------------------------------------------------------------------------- #
def test_relative_luminance_extremes() -> None:
    assert bc.relative_luminance(0, 0, 0) == 0.0
    assert bc.relative_luminance(255, 255, 255) == 1.0
    mid = bc.relative_luminance(128, 128, 128)
    assert 0.0 < mid < 1.0


def test_median_luminance_ignores_outliers() -> None:
    pixels = [(0, 0, 0)] * 9 + [(255, 255, 255)]
    # 均值会是 0.1，但中位数为 0 —— 一块白发不会把结论带跑。
    assert bc.median_luminance(pixels) == 0.0
    assert bc.median_luminance([]) == 0.5


def test_contrast_ratio_wcag() -> None:
    assert abs(bc.contrast_ratio(0.0, 1.0) - 21.0) < 1e-9
    assert bc.contrast_ratio(0.4, 0.4) == 1.0


# --------------------------------------------------------------------------- #
# ② 两套皮肤：纯白/纯黑壁纸都可读（≥ 4.5:1）
# --------------------------------------------------------------------------- #
def test_dark_palette_readable_on_white_wallpaper() -> None:
    result = bc.assess(1.0, bc.DARK)
    assert result["palette"] == "dark"
    assert result["wcag_aa"] is True, result
    assert result["approx_contrast"] >= 4.5, result


def test_light_palette_readable_on_black_wallpaper() -> None:
    result = bc.assess(0.0, bc.LIGHT)
    assert result["palette"] == "light"
    assert result["wcag_aa"] is True, result
    assert result["approx_contrast"] >= 4.5, result


def test_both_palettes_readable_on_both_extremes() -> None:
    """两套卡都是高不透明度实底：纯白/纯黑壁纸下都能达到 AA（≥4.5:1）。"""
    for luminance in (0.0, 1.0):
        for palette in (bc.DARK, bc.LIGHT):
            result = bc.assess(luminance, palette)
            assert result["wcag_aa"] is True, (luminance, palette.name, result)
            assert result["approx_contrast"] >= 4.5, (luminance, palette.name, result)


def test_palette_selection_matches_backdrop() -> None:
    assert bc.palette_for(0.95).name == "dark"          # 亮底 → 深色卡
    assert bc.palette_for(0.03).name == "light"         # 暗底 → 浅色卡
    assert bc.palette_for(0.95, current="light").name == "dark"
    assert bc.palette_for(0.03, current="light").name == "light"


# --------------------------------------------------------------------------- #
# ③ 滞回 0.08
# --------------------------------------------------------------------------- #
def test_hysteresis_band_width_is_008() -> None:
    assert abs((bc.DARK_CARD_ABOVE - bc.DARK_CARD_BELOW) - 0.08) < 1e-9


def test_hysteresis_holds_current_inside_band() -> None:
    # 深色卡：>0.26 维持深色，<=0.26 才切浅色
    assert bc.choose_scheme(0.34, "dark") == "dark"
    assert bc.choose_scheme(0.30, "dark") == "dark"
    assert bc.choose_scheme(0.27, "dark") == "dark"
    assert bc.choose_scheme(0.26, "dark") == "light"
    assert bc.choose_scheme(0.20, "dark") == "light"
    # 浅色卡：<0.34 维持浅色，>=0.34 才切深色
    assert bc.choose_scheme(0.26, "light") == "light"
    assert bc.choose_scheme(0.30, "light") == "light"
    assert bc.choose_scheme(0.33, "light") == "light"
    assert bc.choose_scheme(0.34, "light") == "dark"
    assert bc.choose_scheme(0.40, "light") == "dark"


def test_hysteresis_prevents_flapping_at_boundary() -> None:
    """壁纸明暗交界处来回跳：带内亮度不改变皮肤，所以不会闪。"""
    scheme = "dark"
    for luminance in (0.35, 0.30, 0.28, 0.32, 0.30, 0.27):
        scheme = bc.choose_scheme(luminance, scheme)
        assert scheme == "dark", f"亮度 {luminance} 在滞回带内不应切皮肤"
    assert bc.choose_scheme(0.25, scheme) == "light"
    assert bc.choose_scheme(0.33, "light") == "light"


# --------------------------------------------------------------------------- #
# ④ 800ms 节流
# --------------------------------------------------------------------------- #
def test_throttle_800ms() -> None:
    calls: list[int] = []

    def sampler(screen, rect):                          # noqa: ANN001
        calls.append(1)
        return 0.95

    probe = bc.ContrastProbe(sampler=sampler)
    assert probe.update(None, (0, 0, 100, 40), now_ms=1000).name == "dark"
    assert len(calls) == 1
    probe.update(None, (0, 0, 100, 40), now_ms=1200)    # 节流内
    probe.update(None, (0, 0, 100, 40), now_ms=1799)    # 仍节流
    assert len(calls) == 1, "800ms 内不应重复抓屏"
    probe.update(None, (0, 0, 100, 40), now_ms=1800)    # 恰好 800ms → 放行
    assert len(calls) == 2
    probe.update(None, (0, 0, 100, 40), now_ms=1900)
    assert len(calls) == 2


def test_force_bypasses_throttle() -> None:
    calls: list[int] = []

    def sampler(screen, rect):                          # noqa: ANN001
        calls.append(1)
        return 0.95

    probe = bc.ContrastProbe(sampler=sampler)
    probe.update(None, (0, 0, 10, 10), now_ms=100)
    probe.update(None, (0, 0, 10, 10), now_ms=110, force=True)
    assert len(calls) == 2, "气泡刚出现时 force 必须重新采样"


def test_throttle_keeps_current_palette() -> None:
    probe = bc.ContrastProbe(sampler=lambda screen, rect: 0.95)
    assert probe.update(None, (0, 0, 10, 10), now_ms=0, current="light").name == "dark"
    # 节流期间直接返回当前皮肤，不重新抓屏
    assert probe.update(None, (0, 0, 10, 10), now_ms=100, current=None).name == "dark"


# --------------------------------------------------------------------------- #
# ⑤ 采样失败 → 深色回退
# --------------------------------------------------------------------------- #
def test_sample_failure_falls_back_to_dark() -> None:
    probe = bc.ContrastProbe(sampler=lambda screen, rect: None)
    palette = probe.update(None, (0, 0, 10, 10), now_ms=0, current="light")
    assert palette is bc.DARK
    assert probe.scheme == "dark"
    assert probe.last_luminance is None


def test_sampler_exception_falls_back_to_dark() -> None:
    def boom(screen, rect):                             # noqa: ANN001
        raise OSError("screen grab denied")

    probe = bc.ContrastProbe(sampler=boom)
    assert probe.update(None, (0, 0, 10, 10), now_ms=0) is bc.DARK


def test_sample_ring_null_image_returns_none() -> None:
    screen = _NullScreen()
    assert bc.sample_ring(screen, (10, 10, 20, 20)) is None
    assert screen.calls and screen.calls[0][0] == 0


def test_sample_ring_skips_bubble_interior() -> None:
    band = 4
    w = h = 20
    # 外扩 4px 后图像 28×28；内矩形 [4,24) 刷白，环带刷黑。
    image = _FakeImage(w + 2 * band, h + 2 * band, inner=(band, band, band + w, band + h))
    screen = _FakeScreen(image)
    luminance = bc.sample_ring(screen, (100, 100, w, h), band=band, step=1)
    assert screen.calls[0] == (0, 96, 96, 28, 28), screen.calls[0]
    assert luminance == 0.0, "环形采样不应把气泡内部的白像素算进去"
    assert image.sampled, "采样器没有取到任何像素"
    for x, y in image.sampled:
        assert not (band <= x < band + w and band <= y < band + h), (
            f"取到了气泡内部像素 ({x},{y})")


def test_sample_ring_handles_device_pixel_ratio() -> None:
    band = 4
    w = h = 10
    image = _FakeImage((w + 2 * band) * 2, (h + 2 * band) * 2, inner=None, dpr=2.0)
    screen = _FakeScreen(image)
    bc.sample_ring(screen, (0, 0, w, h), band=band, step=2)
    assert screen.calls[0] == (0, -band, -band, w + 2 * band, h + 2 * band)


def test_sample_ring_uses_screen_local_coordinates() -> None:
    """Windows/X11 的 grabWindow(0, x, y, ...) 坐标相对屏幕原点；副屏全局坐标要换算。"""
    from PySide6.QtCore import QRect

    band = 4
    w = h = 20
    image = _FakeImage(w + 2 * band, h + 2 * band, inner=(band, band, band + w, band + h))
    screen = _FakeScreen(image)
    screen.geometry = lambda: QRect(1920, 0, 800, 600)     # type: ignore[attr-defined]
    luminance = bc.sample_ring(screen, (1924, 4, w, h), band=band, step=1)
    assert screen.calls[0] == (0, 0, 0, w + 2 * band, h + 2 * band), screen.calls[0]
    assert luminance == 0.0


# --------------------------------------------------------------------------- #
# main（与 tests/test_bubble_s2.py 同风格：不依赖 pytest）
# --------------------------------------------------------------------------- #
def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
            except Exception as exc:                    # noqa: BLE001
                failed += 1
                print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    if failed:
        print(f"bubble contrast tests: FAIL {failed}/{total}")
        return 1
    print(f"bubble contrast tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    print("气泡自适应对比度：纯函数 + 假 QScreen（不弹窗、不抓真实桌面）")
    print("=" * 64)
    raise SystemExit(main())
