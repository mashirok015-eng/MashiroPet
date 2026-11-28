"""整窗动效（M1-5）：`pet.window_fx` / `pet.emotion.window_fx` 的真实实现。

参数逐条照抄源码 `pet_window.py::_play_emotion_window_feedback`（`:4548-4617`），
曲线一律 `QVariantAnimation` + `OutCubic`：

| kind | 幅度 | 时长 | 关键帧 |
|---|---|---|---|
| `shake` | `max(8, min(26, 6+I*0.2))` | 360 ms | 0 / .18 / .36 / .55 / .74 / 1（后半衰减） |
| `hop` | `lift=max(10, min(34, 8+I*0.24))` | 420 ms | 0 / .38 / .72 / 1 |
| `wobble` | `max(5, min(16, 4+I*0.12))` | 420 ms | 0 / .25 / .50 / .75 / 1 |
| `settle` | `drop=max(3, min(10, 2+I*0.08))` | 340 ms | 0 / .45 / 1 |
| `forward` / `back` | `max(8, min(42, 10+I*0.32))` | 300 ms | 朝光标方向平移再回位 |

`forward`/`back` 的方向来自「窗口中心 → 光标」的单位向量（源码 `_emotion_cursor_direction`），
`back` 取反。所有目标点都会被夹到屏幕可用区内，避免把 pet 甩出屏幕。
"""

from __future__ import annotations

import logging
import math

from PySide6.QtCore import QEasingCurve, QPoint, QVariantAnimation
from PySide6.QtGui import QCursor, QGuiApplication

log = logging.getLogger("pet.window_fx")

VALID_KINDS = ("hop", "settle", "back", "forward", "shake", "wobble")


class WindowFxPlayer:
    """实现 `WindowFxSink`：对 pet 窗口做位移动画。"""

    def __init__(self, pet_window) -> None:
        self._window = pet_window
        self._anim: QVariantAnimation | None = None
        self._playing = ""
        self.plays = 0

    def attach_window(self, pet_window) -> None:
        """D-037：整窗动效必须作用在**顶层 PetWindow** 上。

        以前接的是渲染子控件 `widget`：`widget.move()` 改的是"画布在窗口里的位置"，
        会直接破坏 D-030 的负偏移摆放（等于每播一次动效就把裁窗搞歪）。
        顶层窗口的 `pos()/move()` 才是"窗口在屏幕上的位置"。
        """
        self._window = pet_window

    # ------------------------------------------------------------------ #
    def apply(self, kind: str, intensity: int = 60) -> bool:
        kind = str(kind or "")
        if kind not in VALID_KINDS:
            log.debug("未知 window_fx: %r", kind)
            return False
        window = self._window
        try:
            current = window.pos()
        except RuntimeError:
            self._window = None
            return False
        try:
            intensity = max(0, min(100, int(intensity)))
        except (TypeError, ValueError):
            intensity = 60

        self._stop()
        distance = max(8, min(42, int(10 + intensity * 0.32)))
        keyframes: list[tuple[float, QPoint]] = []
        duration = 360
        target = current

        if kind in {"forward", "back"}:
            dx, dy = self._cursor_direction()
            if kind == "back":
                dx, dy = -dx, -dy
            target = self._constrain(
                QPoint(current.x() + int(round(dx * distance)),
                       current.y() + int(round(dy * distance)))
            )
            duration = 300
        elif kind == "hop":
            lift = max(10, min(34, int(8 + intensity * 0.24)))
            keyframes = [
                (0.0, current),
                (0.38, self._constrain(QPoint(current.x(), current.y() - lift))),
                (0.72, self._constrain(QPoint(current.x(), current.y() + max(2, lift // 5)))),
                (1.0, current),
            ]
            duration = 420
        elif kind == "shake":
            amp = max(8, min(26, int(6 + intensity * 0.2)))
            keyframes = [
                (0.0, current),
                (0.18, self._constrain(QPoint(current.x() - amp, current.y()))),
                (0.36, self._constrain(QPoint(current.x() + amp, current.y()))),
                (0.55, self._constrain(QPoint(current.x() - amp // 2, current.y()))),
                (0.74, self._constrain(QPoint(current.x() + amp // 2, current.y()))),
                (1.0, current),
            ]
            duration = 360
        elif kind == "wobble":
            amp = max(5, min(16, int(4 + intensity * 0.12)))
            keyframes = [
                (0.0, current),
                (0.25, self._constrain(QPoint(current.x() + amp, current.y() + 2))),
                (0.50, self._constrain(QPoint(current.x() - amp, current.y() - 1))),
                (0.75, self._constrain(QPoint(current.x() + amp // 2, current.y()))),
                (1.0, current),
            ]
            duration = 420
        else:  # settle
            drop = max(3, min(10, int(2 + intensity * 0.08)))
            keyframes = [
                (0.0, current),
                (0.45, self._constrain(QPoint(current.x(), current.y() + drop))),
                (1.0, current),
            ]
            duration = 340

        anim = QVariantAnimation(window)
        anim.setDuration(int(duration))
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if keyframes:
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.valueChanged.connect(
                lambda value, frames=keyframes: self._apply_keyframes(frames, float(value))
            )
        else:
            anim.setStartValue(current)
            anim.setEndValue(target)
            anim.valueChanged.connect(lambda value: self._move(value))
        self._anim = anim
        self._playing = kind
        self.plays += 1
        anim.start()
        log.info("window_fx %s intensity=%d duration=%dms", kind, intensity, duration)
        return True

    # ------------------------------------------------------------------ #
    def stop(self) -> None:
        self._stop()

    def _stop(self) -> None:
        anim = self._anim
        self._anim = None
        self._playing = ""
        if anim is None:
            return
        try:
            anim.stop()
        except RuntimeError:
            pass

    @property
    def playing(self) -> str:
        return self._playing

    # ------------------------------------------------------------------ #
    def _apply_keyframes(self, frames: list[tuple[float, QPoint]], value: float) -> None:
        """按归一化时间在关键帧之间线性插值（外层 OutCubic 已平滑）。"""
        if not frames:
            return
        value = max(0.0, min(1.0, value))
        previous_t, previous_point = frames[0]
        for t, point in frames:
            if value <= t:
                span = (t - previous_t) or 1.0
                ratio = (value - previous_t) / span
                x = previous_point.x() + (point.x() - previous_point.x()) * ratio
                y = previous_point.y() + (point.y() - previous_point.y()) * ratio
                self._move(QPoint(int(round(x)), int(round(y))))
                return
            previous_t, previous_point = t, point
        self._move(frames[-1][1])

    def _move(self, point) -> None:
        window = self._window
        if window is None:
            return
        try:
            if isinstance(point, QPoint):
                window.move(point)
            else:
                window.move(point.toPoint())
        except RuntimeError:
            self._window = None

    def _cursor_direction(self) -> tuple[float, float]:
        window = self._window
        if window is None:
            return 0.0, -1.0
        cursor = QCursor.pos()
        center = window.frameGeometry().center()
        dx = float(cursor.x() - center.x())
        dy = float(cursor.y() - center.y())
        length = math.hypot(dx, dy)
        if length < 1.0:
            return 0.0, -1.0
        return dx / length, dy / length

    def _constrain(self, point: QPoint) -> QPoint:
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        if screen is None:
            return point
        bounds = screen.availableGeometry()
        x = max(bounds.left(), min(point.x(), bounds.right() - 64))
        y = max(bounds.top(), min(point.y(), bounds.bottom() - 64))
        return QPoint(int(x), int(y))
