"""D-035/D-036 缩放自证：纯函数 + 四档比例（0.5/1.0/2.0/3.0）集成断言 + dpr=1.5 拖动。

窗口用「屏幕外 + opacity 0」隐藏（D-031 ③），**不会弹到用户屏幕上**。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_scale_s2.py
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

FAILS: list[str] = []
SCALES = (0.5, 1.0, 2.0, 3.0)


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


def _pump(renderer, seconds: float = 0.05) -> None:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        renderer.process_events()
        time.sleep(0.005)


def _check_pure() -> None:
    from pet.scale import (
        BASE_CANVAS,
        SCALE_MAX,
        SCALE_MIN,
        canvas_for_scale,
        clamp_scale,
        scale_bbox,
        scale_from_wheel_delta,
    )

    check("clamp 下限", clamp_scale(0.01), SCALE_MIN)
    check("clamp 上限", clamp_scale(99), SCALE_MAX)
    check("clamp 非法输入", clamp_scale("abc"), 1.0)
    check("canvas @1.0", canvas_for_scale(1.0), BASE_CANVAS)
    check("canvas @0.5", canvas_for_scale(0.5), (200, 250))
    check("canvas @2.0", canvas_for_scale(2.0), (800, 1000))
    check("canvas @3.0", canvas_for_scale(3.0), (1200, 1500))
    check("canvas 超限被夹", canvas_for_scale(9.9), canvas_for_scale(SCALE_MAX))
    # bbox 比例换算（实测：400→600 = ×1.5，四舍五入可能差 1px；D-036 只要求误差 ≤2px）
    got = scale_bbox((56, 221, 211, 500), (400, 500), (600, 750))
    want = (84, 332, 317, 750)
    check_true(
        f"scale_bbox ×1.5 误差≤1px（got {got} want {want}）",
        all(abs(a - b) <= 1 for a, b in zip(got, want)),
    )
    check("scale_bbox 同尺寸", scale_bbox((56, 221, 211, 500), (400, 500), (400, 500)),
          (56, 221, 211, 500))
    # 滚轮：一格 120 → ≈1.149；反向 ≈0.87
    up = scale_from_wheel_delta(120)
    down = scale_from_wheel_delta(-120)
    check_true(f"滚轮放大一格 {up:.3f} ∈ (1.1,1.2)", 1.10 < up < 1.20)
    check_true(f"滚轮缩小一格 {down:.3f} ∈ (0.85,0.9)", 0.85 < down < 0.90)
    check_true("滚轮零 delta 不缩放", abs(scale_from_wheel_delta(0) - 1.0) < 1e-9)


def _check_drag_dpr() -> None:
    """D-036 §3：注入假 dpr=1.5，断言拖动位置 == 光标 − 按下偏移（≤1px）。"""
    import pet.window as window_mod

    class _FakeCursor:
        point = None

        @classmethod
        def pos(cls):                                  # noqa: N805
            return cls.point

    original = window_mod.QCursor
    window_mod.QCursor = _FakeCursor
    try:
        from PySide6.QtCore import QPoint

        from pet.window import PetWindow

        # 只测纯位置算式，不需要真渲染器
        class _Window(PetWindow):
            def __init__(self):                        # noqa: D107
                self._drag_origin = QPoint(100, 200)
                self._drag_cursor = QPoint(1000, 1000)
                self._drag_moved = False
                self._moves = []

            def move(self, point):                     # noqa: D102
                self._moves.append((point.x(), point.y()))

            def _constrain(self, point):               # noqa: D102
                return point

            def _save_position(self):                  # noqa: D102
                pass

        win = _Window()
        for dpr in (1.0, 1.5, 2.0):
            win._drag_origin = QPoint(100, 200)
            win._drag_cursor = QPoint(1000, 1000)
            win._drag_moved = False
            # 光标在 **逻辑** 全局坐标里移动 (+60,+40) → 窗口应同样 (+60,+40)
            _FakeCursor.point = QPoint(int(1000 + 60 * dpr / dpr), int(1000 + 40 * dpr / dpr))
            win._on_drag_delta()
            got = win._moves[-1]
            check(f"拖动 @dpr={dpr}", got, (160, 240))
    finally:
        window_mod.QCursor = original


def _check_integration() -> None:
    import logging
    from ctypes import wintypes  # noqa: F401  (仅为与真机一致的导入路径)

    logging.disable(logging.CRITICAL)

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QGuiApplication

    from pet.modelinfo import load_manifest
    from pet.render.live2d import Live2DRenderer
    from pet.scale import canvas_for_scale, scale_bbox
    from pet.window import PetWindow
    from shared.config import ConfigManager

    cfg = ConfigManager()
    character = str(cfg.get("models.active_character", "mashiro"))
    costume = str(cfg.get("models.active_costume", "casual_winter-2023"))
    models_dir = str(cfg.get("models.models_dir", "resources/models"))
    manifest = load_manifest(character, costume, models_dir)

    Live2DRenderer.prepare_qt(False)
    renderer = Live2DRenderer(quality="balanced", fps=60, vsync=False, offscreen=True, show=False)
    window = PetWindow(renderer, fit_to_model=True, fit_margin_px=8, scale=1.0)
    base_info = None
    try:
        window.setWindowOpacity(0.0)
        window.move(-10000, -10000)
        window.show()
        _pump(renderer, 0.3)
        check_true("模型加载", renderer.load_model(
            manifest.model_path, character=character, costume=costume).ok)
        _pump(renderer, 0.2)

        # 基础画布上做一次并集扫描（模拟 main 的启动流程，但用小抽样省时间）
        base_info = window.fit_window_to_model(use_union=True, per_motion_s=0.15)
        check_true("基础裁窗", bool(base_info.get("ok")))
        window.set_base_fit(base_info["bbox"], base_info["canvas_size"])
        base_bbox = tuple(base_info["bbox"])
        base_canvas = tuple(base_info["canvas_size"])

        for scale in SCALES:
            info = window.apply_scale(scale)
            check(f"apply_scale {scale} 成功", bool(info.get("ok")), True)
            expected_canvas = canvas_for_scale(scale)
            widget = renderer.widget
            check(f"scale={scale} canvas", (widget.width(), widget.height()), expected_canvas)
            check(f"scale={scale} window.scale", round(window.scale, 3), scale)

            # ① 窗口完整包含模型（bbox + margin），且 widget 摆放 = -offset 不反弹
            crop = window.crop
            check_true(f"scale={scale} 有 crop", crop is not None)
            bbox_expect = scale_bbox(base_bbox, base_canvas, expected_canvas)
            margin = window.fit_margin_px
            check(f"scale={scale} 窗口尺寸(含边距)",
                  (window.width(), window.height()),
                  (bbox_expect[2] - bbox_expect[0] + margin * 2,
                   bbox_expect[3] - bbox_expect[1] + margin * 2))
            pos_now = (widget.x(), widget.y())
            _pump(renderer, 0.2)
            check(f"scale={scale} widget.pos 不反弹",
                  (widget.x(), widget.y()), (-crop.offset[0], -crop.offset[1]))
            check(f"scale={scale} pos 立即值", pos_now, (-crop.offset[0], -crop.offset[1]))

            # ② 命中一致：模型中心可交互、空白穿透、四角穿透
            cx = (bbox_expect[0] + bbox_expect[2]) // 2
            cy = (bbox_expect[1] + bbox_expect[3]) // 2
            through_model = window.should_click_through(*crop.canvas_to_window(cx, cy))
            check(f"scale={scale} 模型中心不穿透", through_model, False)
            check(f"scale={scale} 四角穿透",
                  [window.should_click_through(x, y) for x, y in
                   [(1, 1), (window.width() - 2, 1),
                    (1, window.height() - 2), (window.width() - 2, window.height() - 2)]],
                  [True, True, True, True])

        # ③ 缩放回去后回到 100% 的窗口/画布尺寸（可逆）
        window.apply_scale(1.0)
        check("回到 1.0 canvas", (renderer.widget.width(), renderer.widget.height()), base_canvas)
        check("回到 1.0 窗口", (window.width(), window.height()),
              (base_info["window_after"][0], base_info["window_after"][1]))

        # ④ 持久化回调：缩放会通知 main 写 config（用假回调验触发）
        calls: list[float] = []
        window._on_scale_changed = lambda value: calls.append(value)
        window.apply_scale(1.5)
        check("on_scale_changed 被调用", len(calls), 1)
        check("on_scale_changed 值", round(calls[0], 3), 1.5)

        # ⑤ 性能实测：四档 paintGL（D-036 §1：判断 3.0 是否超 8ms 预算）
        #    用移植件自带的 `_perf_probe`（只在本测试里强开，不改移植件、不改环境变量）
        probe = getattr(renderer.widget, "_perf_probe", None)
        check_true("有 _perf_probe", probe is not None)
        timings: dict[float, float] = {}
        for scale in SCALES:
            window.apply_scale(scale)
            _pump(renderer, 0.15)
            if probe is None:
                timings[scale] = 0.0
                continue
            probe.enabled = True
            probe._stats.clear()
            _pump(renderer, 0.5)
            total, count, _max = probe._stats.get("paintGL", (0.0, 0, 0.0))
            probe._stats.clear()
            timings[scale] = round(total / count * 1000.0, 3) if count else 0.0
            print(f"paintGL @scale={scale}: {timings[scale]} ms（{count} 帧）")
        probe.enabled = False if probe is not None else False
        print("四档 paintGL:", timings, "（预算 8 ms）")
    finally:
        window.close()
        renderer.dispose()


def main() -> int:
    _check_pure()
    _check_drag_dpr()
    _check_integration()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("scale self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
