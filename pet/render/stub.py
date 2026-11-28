"""``StubRenderer`` —— 骨架期的 ``Renderer`` 实现（只记录调用，不画东西）。

它的**唯一**用途是满足 D-005 的两条自证：
1. 1000 条消息跨线程顺序不乱；
2. 渲染调用全部发生在同一线程（打印 thread id 对比）。

它刻意做三件事，让测试能一眼看出问题：
* 记录 ``(方法名, 参数, 线程名, 线程 id, 单调时钟)``；
* ``call_threads()`` 直接给出「谁碰过渲染器」的集合；
* 参数越界（level > 1、fps <= 0…）**立刻抛**，把错误挡在骨架阶段而不是上线后。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from .protocol import ModelLoadResult, RendererState, ViewParams

__all__ = ["Call", "StubRenderer"]


@dataclass(frozen=True, slots=True)
class Call:
    """一次渲染器调用。"""

    name: str
    args: tuple[Any, ...]
    thread_name: str
    thread_id: int
    at: float


class StubRenderer:
    """实现 ``Renderer`` 协议但不做任何图形工作。"""

    def __init__(self, *, fail_load: bool = False) -> None:
        self.calls: list[Call] = []
        self.loaded_path = ""
        self.model_format = ""
        self.fail_load = fail_load
        self.disposed = False
        self.lip_history: list[tuple[float, float]] = []
        self.view_history: list[ViewParams] = []
        self._state = RendererState()
        #: 供执行器自证：`is_motion_finished()` 的返回值（测试里可随时改）
        self.motion_finished = True
        #: 供点击分桶：逻辑尺寸
        self.viewport = (400, 500)
        #: D-047：假参数表（hold 快照读取用）；测试里直接改这个 dict
        self.param_values: dict[str, float] = {}
        #: 供点击分桶：命中区包围盒（默认没有）
        self.hit_bounds: dict[str, tuple[float, float, float, float]] = {}

    # -- 记录 -------------------------------------------------------------
    def _record(self, name: str, *args: Any) -> None:
        self.calls.append(Call(
            name=name,
            args=args,
            thread_name=threading.current_thread().name,
            thread_id=threading.get_ident(),
            at=time.monotonic(),
        ))

    def calls_named(self, name: str) -> list[Call]:
        return [call for call in self.calls if call.name == name]

    def call_threads(self) -> set[int]:
        """所有调用过的线程 id —— D-005 ② 的断言对象。"""
        return {call.thread_id for call in self.calls}

    # -- Renderer 协议 ----------------------------------------------------
    def load_model(self, model_path: str, *, character: str = "", costume: str = "") -> ModelLoadResult:
        self._record("load_model", model_path, character, costume)
        if self.fail_load:
            return ModelLoadResult(ok=False, model_path=model_path, error="stub: load failure injected")
        self.loaded_path = model_path
        self.model_format = "moc3" if str(model_path).lower().endswith(".model3.json") else "moc"
        self._state = RendererState()
        return ModelLoadResult(ok=True, model_format=self.model_format, model_path=model_path)

    def dispose(self) -> None:
        self._record("dispose")
        self.disposed = True

    def resize(self, width: int, height: int) -> None:
        if int(width) <= 0 or int(height) <= 0:
            raise ValueError(f"resize 参数非法: {width}x{height}")
        self._record("resize", int(width), int(height))

    def draw(self) -> None:
        self._record("draw")

    def set_param(self, param_id: str, value: float, weight: float = 1.0) -> None:
        self._record("set_param", param_id, float(value), float(weight))

    def get_param(self, param_id: str) -> float | None:
        self._record("get_param", str(param_id))
        return self.param_values.get(str(param_id))

    def clear_params(self, param_ids: list[str]) -> None:
        self._record("clear_params", *[str(pid) for pid in param_ids])
        for pid in param_ids:
            self.param_values.pop(str(pid), None)

    def set_lip(self, level: float, form: float) -> None:
        level, form = float(level), float(form)
        if not (0.0 <= level <= 1.0):
            raise ValueError(f"lip level 越界: {level}")
        if not (-1.0 <= form <= 1.0):
            raise ValueError(f"lip form 越界: {form}")
        self.lip_history.append((level, form))
        self._record("set_lip", level, form)

    def start_motion(self, motion: str, *, loop: bool = False) -> bool:
        self._record("start_motion", motion, loop)
        if not motion:
            return False
        self._state = RendererState(motion=motion, expression=self._state.expression,
                                    fps=self._state.fps, draw_ms=self._state.draw_ms)
        return True

    def set_expression(self, name: str) -> bool:
        self._record("set_expression", name)
        if not name:
            return False
        self._state = RendererState(motion=self._state.motion, expression=name,
                                    fps=self._state.fps, draw_ms=self._state.draw_ms)
        return True

    def reset_expression(self) -> None:
        self._record("reset_expression")

    def clear_motions(self) -> None:
        self._record("clear_motions")
        self._state = RendererState(expression=self._state.expression,
                                    fps=self._state.fps, draw_ms=self._state.draw_ms)

    def is_motion_finished(self) -> bool:
        self._record("is_motion_finished")
        return bool(self.motion_finished)

    def hit_test(self, x: float, y: float) -> str:
        self._record("hit_test", float(x), float(y))
        return "head"

    def hit_area_bounds(self, area: str):
        self._record("hit_area_bounds", area)
        return self.hit_bounds.get(str(area))

    def is_opaque(self, x: float, y: float) -> bool:
        self._record("is_opaque", float(x), float(y))
        return True

    def viewport_size(self) -> tuple[int, int]:
        return self.viewport

    def set_view(self, view: ViewParams) -> None:
        if view.fps is not None and int(view.fps) <= 0:
            raise ValueError(f"fps 非法: {view.fps}")
        if view.scale is not None and float(view.scale) <= 0:
            raise ValueError(f"scale 非法: {view.scale}")
        self.view_history.append(view)
        self._record("set_view", view)

    def state(self) -> RendererState:
        self._record("state")
        return self._state
