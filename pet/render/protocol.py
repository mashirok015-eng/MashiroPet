"""``Renderer`` 协议 —— 载体层唯一对外接口（task-cards S2「接口化」）。

为什么要有它
------------
移植件（`live2d_widget_base` + `live2d_lua_adapter*`）是**唯一实现**，但其它模块
（`pet/bridge.py`、`pet/act.py`、`pet/main.py`、自证脚本）**只准通过本协议**说话。

这样做的两个实际收益：
1. **线程纪律可测**：协议里每个方法都只在主线程被调用，测试可以拿 thread id 断言（D-005 要求）；
2. **将来换引擎只改一层**：换 live2d-py / 原生插件时，新增一个实现类即可，上层零改动。

方法清单来自 `TASKS.md` S2「接口化」：
``load_model / resize / draw / set_param / start_motion / set_expression / hit_test / dispose``
外加三件移植件实际需要的事：`set_view`（视图参数）、`set_lip`（口型，两条参数的语义糖）、`state`（观测）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "ModelLoadResult",
    "Renderer",
    "RendererState",
    "ViewParams",
]


# --------------------------------------------------------------------------- #
# 轻量值对象（都是 frozen，跨模块传不会互相改）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class ViewParams:
    """``pet.view`` 的载荷；``None`` 表示「这条消息没带该字段，别动它」。"""

    scale: float | None = None
    quality: str | None = None
    opacity: float | None = None
    fps: int | None = None
    vsync: bool | None = None
    click_through: bool | None = None
    show_bubble: bool | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ViewParams":
        def _f(key: str) -> float | None:
            value = payload.get(key)
            return None if value is None else float(value)

        def _b(key: str) -> bool | None:
            value = payload.get(key)
            return None if value is None else bool(value)

        fps = payload.get("fps")
        return cls(
            scale=_f("scale"),
            quality=(str(payload["quality"]) if payload.get("quality") is not None else None),
            opacity=_f("opacity"),
            fps=(None if fps is None else int(fps)),
            vsync=_b("vsync"),
            click_through=_b("click_through"),
            show_bubble=_b("show_bubble"),
        )


@dataclass(frozen=True, slots=True)
class ModelLoadResult:
    """``load_model`` 的返回值；失败必须带 ``error``，由 bridge 上报 ``pet.error{fatal}``。"""

    ok: bool
    model_format: str = ""
    model_path: str = ""
    error: str = ""


@dataclass(frozen=True, slots=True)
class RendererState:
    """``pet.state`` 的载荷来源（观测用，不参与控制）。"""

    motion: str = ""
    expression: str = ""
    fps: float = 0.0
    draw_ms: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 协议
# --------------------------------------------------------------------------- #
@runtime_checkable
class Renderer(Protocol):
    """渲染器协议。**所有方法只在 Qt 主线程调用**（ARCHITECTURE §3.2 的硬规则）。

    ``StubRenderer``（`pet/render/stub.py`）是骨架期的实现；真实现是
    `pet/render/bandori.py` 对移植件的封装（M1-2 落地）。
    """

    # -- 模型生命周期 -----------------------------------------------------
    def load_model(self, model_path: str, *, character: str = "", costume: str = "") -> ModelLoadResult:
        """加载一个模型（目录 ``model.json`` 或 ``*.model3.json``，或 ``.zst::member``）。"""

    def dispose(self) -> None:
        """释放模型与 Lua 运行时（幂等）。"""

    # -- 帧 ---------------------------------------------------------------
    def resize(self, width: int, height: int) -> None:
        """逻辑尺寸变化（真要渲染时实现类自己乘 devicePixelRatio）。"""

    def draw(self) -> None:
        """推进并绘制一帧。**这是唯一允许改 GL 状态的方法。**"""

    # -- 参数与动作 -------------------------------------------------------
    def set_param(self, param_id: str, value: float, weight: float = 1.0) -> None:
        """设置一个模型参数（延迟生效：移植件会在下一次 ``draw()`` 时提交）。"""

    def get_param(self, param_id: str) -> float | None:
        """读**引擎当前**参数值（D-047：hold 时抓「末帧面部参数快照」用）。

        注意不是 bridge 的 lip 目标值，而是 motion/expression/physics 结算后的真实值。
        """

    def clear_params(self, param_ids: list[str]) -> None:
        """把一批参数从「每帧强制写回」里移除（D-047：hold 结束解锁）。

        实现上等价于清掉渲染器里排队的 pending 参数；口型参数不在此列。
        """

    def set_lip(self, level: float, form: float) -> None:
        """口型：等价于 ``set_param("PARAM_MOUTH_OPEN_Y", level)`` + ``PARAM_MOUTH_FORM``。

        低通与 180 ms 归零的**声音侧**实现留在移植件（`live2d_widget_base._apply_lip_sync`），
        bridge 只负责「按 ``pet.lip.at`` 排程 + 丢迟到帧」。
        """

    def start_motion(self, motion: str, *, loop: bool = False) -> bool:
        """播放一个**已解析好的真实动作名**；返回是否真的开始播。"""

    def clear_motions(self) -> None:
        """清空所有正在播的动作（硬清用；对应移植件的 `ClearMotions()`）。"""

    def is_motion_finished(self) -> bool:
        """当前动作播完了吗（轮询回 idle 用；对应 `IsMotionFinished()`）。"""

    def set_expression(self, name: str) -> bool:
        """设置表情；返回模型是否认得这个名字。"""

    def reset_expression(self) -> None:
        """回到默认表情。"""

    # -- 交互 -------------------------------------------------------------
    def hit_test(self, x: float, y: float) -> str:
        """命中区名（``head`` / ``upper_body_center`` …）；空串表示没命中。"""

    def is_opaque(self, x: float, y: float) -> bool:
        """该画布坐标处模型是否不透明（alpha > 阈值）。

        用途：**交互判定**。命中区（head/body）只覆盖模型的一部分，裙摆/手这些
        「不透明但没有命中区」的像素如果判穿透，用户会觉得「点在角色身上却点到桌面」，
        右键菜单也弹不出来。
        """

    def hit_area_bounds(self, area: str) -> tuple[float, float, float, float] | None:
        """命中区包围盒 ``(min_x, max_x, min_y, max_y)``；未知返回 ``None``。

        点击分桶要用它算「点在头的哪个位置」；没有就退回按整个窗口比例分桶。
        """

    def viewport_size(self) -> tuple[int, int]:
        """渲染区逻辑尺寸（点击分桶的比例基准）。"""

    # -- 视图与观测 -------------------------------------------------------
    def set_view(self, view: ViewParams) -> None:
        """应用 ``pet.view`` 参数（只应用非 None 的字段）。"""

    def state(self) -> RendererState:
        """当前观测值（给 ``pet.state`` 用）。"""
