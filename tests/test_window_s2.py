"""S2 窗口层自证（不需要人点）：交互判定 / 右键菜单入口 / 四角穿透 / 摆放不反弹。

对应 D-029（右键菜单入口）与 D-030/D-031（负偏移摆放、四角穿透）。
窗口用「屏幕外 + opacity 0」隐藏（D-031 ③ 的正确做法），跑完即关，**不会弹到用户屏幕上**。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_window_s2.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:                              # noqa: BLE001
            pass


_force_utf8_stdout()

FAILS: list[str] = []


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


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent

    from pet.modelinfo import load_manifest
    from pet.render.live2d import Live2DRenderer
    from pet.window import PetWindow
    from shared.config import ConfigManager

    cfg = ConfigManager()
    character = str(cfg.get("models.active_character", "mashiro"))
    costume = str(cfg.get("models.active_costume", "casual_winter-2023"))
    models_dir = str(cfg.get("models.models_dir", "resources/models"))
    manifest = load_manifest(character, costume, models_dir)

    Live2DRenderer.prepare_qt(False)
    renderer = Live2DRenderer(quality="balanced", fps=60, vsync=False, offscreen=True, show=False)
    window = None
    try:
        window = PetWindow(renderer, fit_to_model=True, fit_margin_px=8)
        window.setWindowOpacity(0.0)
        window.move(-10000, -10000)                    # D-031 ③：屏幕外，GL 可用、人看不见
        window.show()
        _pump(renderer, 0.3)
        result = renderer.load_model(manifest.model_path, character=character, costume=costume)
        check(f"模型加载（{manifest.model_path}）", result.ok, True)
        _pump(renderer, 0.2)

        info = window.fit_window_to_model(use_union=False)
        _pump(renderer, 0.1)
        check("裁窗成功", bool(info.get("ok")), True)
        crop = window.crop
        check_true("crop 已建立", crop is not None)
        bbox = info["bbox"]

        # ---- D-030：摆放不反弹（布局不再覆盖 setGeometry）----
        expect = (-int(info["offset"][0]), -int(info["offset"][1]))
        pos_now = (renderer.widget.x(), renderer.widget.y())
        _pump(renderer, 0.3)
        pos_later = (renderer.widget.x(), renderer.widget.y())
        check("widget.pos 立即值", pos_now, expect)
        check("widget.pos 300ms 后不反弹", pos_later, expect)

        # ---- 交互判定：模型像素可交互 / 空白穿透（D-031 ②.4）----
        cx = (bbox[0] + bbox[2]) // 2
        cy = (bbox[1] + bbox[3]) // 2
        canvas_pts = {"模型中心": (cx, cy), "左上空白": (2, 2), "右下空白": (399, 499)}
        for label, (canvas_x, canvas_y) in canvas_pts.items():
            wx, wy = crop.canvas_to_window(canvas_x, canvas_y) if crop else (canvas_x, canvas_y)
            through = window.should_click_through(wx, wy)
            opaque = renderer.is_opaque(canvas_x, canvas_y)
            check(f"{label}: through == (not opaque)", through, not opaque)
        model_through = window.should_click_through(*crop.canvas_to_window(cx, cy))
        check("模型中心不穿透（可交互）", model_through, False)

        # ---- 窗口四角必须穿透（D-031 ②.4）----
        corners = [(1, 1), (window.width() - 2, 1),
                   (1, window.height() - 2), (window.width() - 2, window.height() - 2)]
        check("四角全部穿透", [window.should_click_through(x, y) for x, y in corners],
              [True, True, True, True])

        # ---- D-029：菜单打开时临时关掉穿透 ----
        window._menu_open = True
        check("菜单打开时模型处不穿透", window.should_click_through(*crop.canvas_to_window(cx, cy)), False)
        check("菜单打开时空白处也不穿透（菜单要能点）",
              window.should_click_through(1, 1), False)
        window._menu_open = False
        check("菜单关闭后空白恢复穿透", window.should_click_through(1, 1), True)

        # ---- D-029：空白处右键 = 无菜单、不崩（菜单只在模型像素上弹）----
        blank = QPoint(1, 1)
        event_blank = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, blank,
                                        window.mapToGlobal(blank))
        window.contextMenuEvent(event_blank)           # 空白处直接 return，不应阻塞
        check("空白处右键不弹菜单（无异常返回）", True, True)

        # ---- D-029：模型上右键 → 菜单内容正确（不 exec，避免阻塞）----
        menu, actions = window._build_context_menu()
        labels = [a.text() for a in actions.values()]
        check_true(f"菜单有「隐藏宠物」（实际 {labels}）",
                   any("隐藏宠物" in t for t in labels))
        check_true(f"菜单有「打开聊天窗」（实际 {labels}）",
                   any("打开聊天窗" in t for t in labels))
        check_true(f"菜单有退出项（实际 {labels}）",
                   any("退出" in t for t in labels))

        # 「退出」这条真的会调 on_quit（把真退出换成计数器，测完还原）
        quit_calls: list[int] = []
        original_quit = window._on_quit
        window._on_quit = lambda: quit_calls.append(1)
        try:
            window._handle_menu_choice(actions["quit"], actions)
        finally:
            window._on_quit = original_quit
        check("菜单「退出」触发 on_quit", len(quit_calls), 1)

        # 「打开聊天窗」在当前没接 host 时只 warning，不崩
        chat_calls: list[int] = []
        original_chat = window._on_open_chat
        window._on_open_chat = lambda: chat_calls.append(1)
        try:
            window._handle_menu_choice(actions["chat"], actions)
        finally:
            window._on_open_chat = original_chat
        check("菜单「打开聊天窗」触发回调", len(chat_calls), 1)

        # ---- 窗口必须在屏幕可用区内（D-027：半个头根因之一）----
        from PySide6.QtGui import QGuiApplication

        window.move_to_saved(-1, -1)
        _pump(renderer, 0.05)
        screen = QGuiApplication.screenAt(window.frameGeometry().center()) \
            or QGuiApplication.primaryScreen()
        inside = screen.availableGeometry().contains(window.frameGeometry())
        check_true(f"窗口完整落在屏幕内（{window.frameGeometry()}）", inside)

        # ------------------------------------------------------------------ #
        # D-032 P0：WM_NCHITTEST 的 **物理像素** lParam 必须换算成逻辑像素
        # ------------------------------------------------------------------ #
        import ctypes
        from ctypes import wintypes

        from pet.window import (
            HTCLIENT,
            HTTRANSPARENT,
            WM_NCHITTEST,
            physical_to_logical,
            unpack_nchittest_lparam,
        )

        def pack_lparam(x: int, y: int) -> int:
            return ((int(x) & 0xFFFF) | ((int(y) & 0xFFFF) << 16)) & 0xFFFFFFFF

        # ① 纯函数：符号扩展（副屏负坐标）与物理→逻辑换算，**覆盖 dpr=1.5**
        check("lParam 解码(正坐标)", unpack_nchittest_lparam(pack_lparam(1500, 900)), (1500, 900))
        check("lParam 解码(负坐标，副屏在左)", unpack_nchittest_lparam(pack_lparam(-100, -50)),
              (-100, -50))
        check("物理→逻辑 dpr=1.5", physical_to_logical(1500, 900, 1.5), (1000.0, 600.0))
        check("物理→逻辑 dpr=1.0", physical_to_logical(1500, 900, 1.0), (1500.0, 900.0))
        check("物理→逻辑 dpr=1.25", physical_to_logical(1250, 1000, 1.25), (1000.0, 800.0))

        # ② 集成：构造真 MSG 调 nativeEvent，lParam 故意给**物理**坐标
        screen_now = window.screen() or QGuiApplication.primaryScreen()
        dpr = float(screen_now.devicePixelRatio())
        check_true(f"本机 dpr={dpr}（150% 缩放时 =1.5，必须覆盖）", dpr > 0)

        def nchittest(canvas_x: float, canvas_y: float):
            wx, wy = crop.canvas_to_window(canvas_x, canvas_y) if crop else (canvas_x, canvas_y)
            global_logical = window.mapToGlobal(QPoint(int(wx), int(wy)))
            phys_x = int(round(global_logical.x() * dpr))
            phys_y = int(round(global_logical.y() * dpr))
            msg = wintypes.MSG()
            msg.hwnd = int(window.winId())
            msg.message = WM_NCHITTEST
            msg.lParam = pack_lparam(phys_x, phys_y)
            return window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))

        handled, result = nchittest(cx, cy)
        check(f"模型中心 → 不穿透（dpr={dpr}）", (bool(handled), int(result)), (False, HTCLIENT))

        corners_canvas = [(bbox[0] + 2, bbox[1] - 40), (bbox[2] + 40, bbox[1] - 40)]
        for idx, (ccx, ccy) in enumerate(corners_canvas):
            handled, result = nchittest(ccx, ccy)
            check(f"模型外空白 #{idx + 1} → 穿透（dpr={dpr}）",
                  (bool(handled), int(result)), (True, HTTRANSPARENT))
        # ------------------------------------------------------------------ #
        # D-039：拖动/单击/双击（合成鼠标事件；widget 局部坐标 == canvas 坐标）
        # ------------------------------------------------------------------ #
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        widget = renderer.widget

        def _mouse(kind, local_x, local_y, global_x, global_y,
                   button_=Qt.MouseButton.LeftButton,
                   buttons_=Qt.MouseButton.LeftButton):
            return QMouseEvent(kind, QPointF(float(local_x), float(local_y)),
                               QPointF(float(global_x), float(global_y)),
                               button_, buttons_, Qt.KeyboardModifier.NoModifier)

        # 拖动位置用的是 `QCursor.pos()`（真机语义）→ 测试里注入假光标才能验窗口移动
        import pet.window as _window_mod

        class _FakeCursor:
            point = QPoint(0, 0)

            @classmethod
            def pos(cls):                              # noqa: N805
                return cls.point

        _original_cursor = _window_mod.QCursor
        _window_mod.QCursor = _FakeCursor
        try:
            for scale in (1.0, 2.0):
                window.apply_scale(scale, force=True)
                _pump(renderer, 0.08)
                crop_now = window.crop
                _cb = crop_now.bbox                    # 每档模型 bbox 不同 → 中心要重算
                canvas_cx = (_cb[0] + _cb[2]) // 2
                canvas_cy = (_cb[1] + _cb[3]) // 2
                wx, wy = crop_now.canvas_to_window(canvas_cx, canvas_cy)
                _global_pt = window.mapToGlobal(QPoint(int(round(wx)), int(round(wy))))
                gx, gy = _global_pt.x(), _global_pt.y()
                # ① 模型像素上 press → 命中（D-039 根因：以前用 scenePosition 判不到）
                _FakeCursor.point = QPoint(gx, gy)
                widget.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress,
                                              canvas_cx, canvas_cy, gx, gy))
                check(f"D-039 scale={scale} 模型上 press 命中", widget._pressed_on_model, True)
                widget.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease,
                                                canvas_cx, canvas_cy, gx, gy,
                                                Qt.MouseButton.LeftButton,
                                                Qt.MouseButton.NoButton))
                # ② 拖动：press → move ×3 → release，窗口应移动
                window.move(160, 120)                  # 先挪到屏幕中间，避免被 _constrain 夹住
                _pump(renderer, 0.03)
                pos_before = (window.x(), window.y())
                _FakeCursor.point = QPoint(gx, gy)
                widget.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress,
                                              canvas_cx, canvas_cy, gx, gy))
                for step in (20, 40, 60):
                    _FakeCursor.point = QPoint(gx + step, gy + step)
                    widget.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, canvas_cx + step,
                                                 canvas_cy + step, gx + step, gy + step,
                                                 Qt.MouseButton.NoButton))
                widget.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease,
                                                canvas_cx + 60, canvas_cy + 60,
                                                gx + 60, gy + 60,
                                                Qt.MouseButton.LeftButton,
                                                Qt.MouseButton.NoButton))
                moved = (window.x() - pos_before[0], window.y() - pos_before[1])
                check_true(f"D-039 scale={scale} 拖动窗口移动（{moved}）",
                           abs(moved[0]) + abs(moved[1]) >= 30)
                # ③ 单击（不移动）→ click 回调
                clicks: list[tuple] = []
                original_click = widget._click_callback
                widget._click_callback = lambda x, y, area="": clicks.append((x, y, area))
                try:
                    _FakeCursor.point = QPoint(gx, gy)
                    widget.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress,
                                                  canvas_cx, canvas_cy, gx, gy))
                    widget.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease,
                                                    canvas_cx, canvas_cy, gx, gy,
                                                    Qt.MouseButton.LeftButton,
                                                    Qt.MouseButton.NoButton))
                finally:
                    widget._click_callback = original_click
                check(f"D-039 scale={scale} 单击触发回调", len(clicks), 1)
                # ④ 双击 → double 回调
                doubles: list[int] = []
                original_double = widget._double_click_callback
                widget._double_click_callback = lambda x, y, area="": doubles.append(1)
                try:
                    widget.mouseDoubleClickEvent(_mouse(QEvent.Type.MouseButtonDblClick,
                                                        canvas_cx, canvas_cy, gx, gy))
                finally:
                    widget._double_click_callback = original_double
                check(f"D-039 scale={scale} 双击触发回调", len(doubles), 1)
        finally:
            _window_mod.QCursor = _original_cursor

        # ⑥ 回归防御：钉死这个坑 —— 命中判定不许再用 scenePosition（顶层窗口坐标）
        import inspect as _inspect

        from pet.render.live2d_widget_base import Live2DWidgetBase

        for method_name in ("mousePressEvent", "mouseReleaseEvent", "mouseDoubleClickEvent",
                            "mouseMoveEvent", "_event_global_position"):
            source = _inspect.getsource(getattr(Live2DWidgetBase, method_name))
            check(f"D-039 {method_name} 不再用 scenePosition",
                  "scenePosition" in source, False)

    finally:
        if window is not None:
            window.close()
        renderer.dispose()

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("window self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
