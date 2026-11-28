"""缩放（D-035/D-036）：纯函数，不依赖 Qt，方便单测。

方案 A（批准）：**改画布尺寸** —— canvas = BASE × scale，模型随画布重绘；
窗口再按「比例换算后的包围盒」重新裁剪（`CanvasCrop` 三量同源，不会回到"半个头"）。

实测依据（`--canvas-probe`）：模型占画布高恒 55.7%，bbox 与 canvas 严格成比例
（400→600 时 `(56,221,211,500) → (85,332,317,750)` 全部 ×1.5 ±1px），
所以缩放时**不需要重跑 7 秒的动作并集扫描**，按比例换算 bbox 即可。
"""

from __future__ import annotations

BASE_CANVAS = (400, 500)
SCALE_MIN = 0.25
SCALE_MAX = 3.0
DEFAULT_SCALE = 1.0
#: 超过这个比例自动降一档画质（D-036 §1：防 3.0 时掉帧；先降档，别静默卡帧）
QUALITY_FALLBACK_ABOVE = 2.0

__all__ = [
    "BASE_CANVAS",
    "DEFAULT_SCALE",
    "QUALITY_FALLBACK_ABOVE",
    "SCALE_MAX",
    "SCALE_MIN",
    "anchor_origin_for_cursor",
    "canvas_for_scale",
    "clamp_scale",
    "scale_bbox",
    "scale_from_wheel_delta",
]


def clamp_scale(value, *, lo: float = SCALE_MIN, hi: float = SCALE_MAX) -> float:
    """把任意输入夹到合法比例区间（D-036：0.25–3.0）。"""
    try:
        scale = float(value)
    except (TypeError, ValueError):
        return DEFAULT_SCALE
    if scale != scale:                                  # NaN
        return DEFAULT_SCALE
    return max(float(lo), min(float(hi), scale))


def canvas_for_scale(scale, *, base=BASE_CANVAS) -> tuple[int, int]:
    """比例 → 画布逻辑尺寸（A 方案：改画布）。"""
    factor = clamp_scale(scale)
    return (max(1, int(round(base[0] * factor))), max(1, int(round(base[1] * factor))))


def scale_bbox(bbox, base_canvas, new_canvas) -> tuple[int, int, int, int]:
    """按画布比例换算可见包围盒（实测线性 ±1px，免掉并集扫描）。

    ``bbox`` 是在 ``base_canvas`` 下量到的 ``(left, upper, right, lower)``。
    """
    left, upper, right, lower = (float(v) for v in bbox)
    sx = float(new_canvas[0]) / float(base_canvas[0] or 1)
    sy = float(new_canvas[1]) / float(base_canvas[1] or 1)
    return (
        int(round(left * sx)),
        int(round(upper * sy)),
        int(round(right * sx)),
        int(round(lower * sy)),
    )


def scale_from_wheel_delta(delta: int, *, per_notch: float = 1.149) -> float:
    """滚轮 delta → 缩放因子（一格 120 → ×1.149，连续无级）。

    ``2 ** (delta/600)``：delta=120 → 1.1487；delta=60 → 1.0718；负值反向。
    """
    try:
        value = float(delta)
    except (TypeError, ValueError):
        return 1.0
    return per_notch ** (value / 120.0)


def anchor_origin_for_cursor(cursor_global, canvas_point_in_window) -> tuple[int, int]:
    """让「光标下那个 canvas 点」在缩放后仍停在光标下。

    ``cursor_global``：逻辑全局坐标；``canvas_point_in_window``：该点在新窗口里的
    **窗口坐标**（已按新 crop 换算）。窗口新原点 = 光标 − 窗口内偏移。
    """
    return (
        int(round(float(cursor_global[0]) - float(canvas_point_in_window[0]))),
        int(round(float(cursor_global[1]) - float(canvas_point_in_window[1]))),
    )
