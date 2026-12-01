"""pet 窗口外壳（M1-5）：透明 / 无边框 / 置顶 / 不吃焦点 + 双穿透 + 拖拽 + 多屏 + 裁窗。

为什么需要它（裸 `QOpenGLWidget` 不够）
--------------------------------------
1. **点击穿透**：Win32 上要让「点空白处」落到桌面图标，必须两套一起做——
   ① `WM_NCHITTEST` 返回 `HTTRANSPARENT`：对**同线程**窗口立即生效；
   ② `WS_EX_TRANSPARENT` 轮询：跨进程/跨窗口时才有效（源码注释与报告 §2.6 都强调"只做一套必翻车"）。
2. **不吃焦点**：`WS_EX_NOACTIVATE` + `Qt.WindowDoesNotAcceptFocus`，否则点角色会把用户正在打字的窗口顶掉。
3. **不进任务栏**：`WS_EX_TOOLWINDOW`；另去 Win11 圆角（DWM）。
4. **拖拽不漂**：拖拽增量全部在**全局屏幕坐标**里累计（子控件增量 → 宿主 move + DPI 重锚），
   否则 150% DPI 下每拖一次都会累积误差。
5. **裁窗（D-014/C3）**：保持源码 layout/scale **一字不改**，只把窗口裁到模型可见包围盒；
   模型在屏幕上的实际像素尺寸不变，看起来"够大"来自窗口变小。

线程纪律：本文件所有方法都只在 Qt 主线程被调用（与 `PetBridge.pump` 同一条线程）。
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QWidget

from .click import CLICK_REACTION_DELAY_MS, DeferredClickReactor
from .scale import (
    BASE_CANVAS,
    DEFAULT_SCALE,
    QUALITY_FALLBACK_ABOVE,
    anchor_origin_for_cursor,
    canvas_for_scale,
    clamp_scale,
    scale_bbox,
    scale_from_wheel_delta,
)

log = logging.getLogger("pet.window")


@dataclass(frozen=True, slots=True)
class CanvasCrop:
    """D-016 的三个量：**画布 / 窗口 / 裁剪偏移**必须分开，漏一处就是「点歪」。

    | 量 | 取值 | 谁用 |
    |---|---|---|
    | ``canvas_size`` | 固定 源码 400×500 × `pet.scale`（**不随窗口变**） | `Resize()` / `ResizeRenderer()` / 命中区投影 / alpha 采样 |
    | ``window_size`` | 可见包围盒 + ``margin`` | Qt 窗口 / 穿透区域 / 气泡锚点 |
    | ``offset`` | 包围盒左上角在画布中的坐标 | 窗口坐标 ↔ 画布坐标的换算 |

    本实现里「渲染进画布尺寸、只把窗口做小」是通过 **Qt 父子关系**完成的：控件保持 canvas 大小
    并钉死尺寸，窗口更小、控件按 ``-offset`` 平移，于是合成器只显示窗口那块——等价于
    「画布 FBO + blit 子矩形」，但**不需要改移植件的 paintGL**（T1 纪律：不重写已移植的绘制算法）。
    """

    canvas_size: tuple[int, int]
    window_size: tuple[int, int]
    offset: tuple[int, int]              # = 包围盒左上 - margin（窗口坐标 → 画布坐标要加它）
    bbox: tuple[int, int, int, int]      # 画布坐标下的可见包围盒（含动作并集）

    # -- 坐标换算（唯一的两个入口，别在别处手算） ------------------------
    def window_to_canvas(self, x: float, y: float) -> tuple[float, float]:
        return (float(x) + self.offset[0], float(y) + self.offset[1])

    def canvas_to_window(self, x: float, y: float) -> tuple[float, float]:
        return (float(x) - self.offset[0], float(y) - self.offset[1])

    def canvas_rect_in_window(self) -> tuple[int, int, int, int]:
        """窗口左上角在画布里的矩形 ``(x, y, w, h)`` —— 也就是「屏幕上真正看得见的那块画布」。"""
        return (self.offset[0], self.offset[1], self.window_size[0], self.window_size[1])

IS_WINDOWS = sys.platform == "win32"

# ---- Win32 常量（只用到这几个，别引入 pywin32） ----
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HTTRANSPARENT = -1
HTCLIENT = 1
WM_NCHITTEST = 0x0084
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DONOTROUND = 1

#: 穿透轮询间隔（源码用 16 ms）。
TRANSPARENT_POLL_MS = 16
#: 拖拽时给「点击」留的死区（像素）：小于它视为点击而不是拖拽。
DRAG_CLICK_SLOP = 3


def unpack_nchittest_lparam(lparam) -> tuple[int, int]:
    """`WM_NCHITTEST` 的 `lParam` → **物理像素**屏幕坐标。

    16 位有符号打包（副屏在左边时为负坐标），必须先符号扩展，否则「负坐标判不中」（source-traps 记过）。
    """
    value = int(lparam) & 0xFFFFFFFF
    x = value & 0xFFFF
    y = (value >> 16) & 0xFFFF
    if x & 0x8000:
        x -= 0x10000
    if y & 0x8000:
        y -= 0x10000
    return x, y


def physical_to_logical(x, y, dpr) -> tuple[float, float]:
    """物理像素 → 逻辑像素（Qt 的 global 坐标是逻辑像素）。

    D-032 的 P0：`WM_NCHITTEST` 给的是**物理**像素，150% 缩放下与 Qt 逻辑坐标差 1.5 倍；
    不换算就直接 `mapFromGlobal`，算出来的点落在窗口外 → 判「透明」→ **整窗穿透，双击/右键都到不了**。
    """
    scale = float(dpr or 1.0)
    if scale <= 0:
        scale = 1.0
    return float(x) / scale, float(y) / scale


def _qt_single_shot(delay_ms: int, fn) -> None:
    """默认调度器：Qt 主线程定时器（`pet.click` 不 import Qt，所以在这里注入）。"""
    QTimer.singleShot(int(delay_ms), fn)


def _normalize_costume_entries(items) -> list[tuple[str, str]]:
    """把 provider 返回的服装项统一成 ``[(slug, label)]``（**slug 是身份，label 只用于显示**）。

    兼容三种形状（旧测试/旧接线不需要改）::

        "casual"                          → ("casual", "casual")
        ("casual", "常服")                → ("casual", "常服")
        CostumeEntry(slug=..., label=...) → ("casual", "常服")

    - 空 slug / 重复 slug（Windows 大小写不敏感）跳过，保证菜单项唯一；
    - label 空 → 回落 slug（数据层已保证，这里再兜一层，菜单不许出现空项）。
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            slug, label = str(item[0]), str(item[1])
        else:
            slug = getattr(item, "slug", None)
            if slug is None:
                slug = label = str(item)
            else:
                label = getattr(item, "label", None) or slug
            slug, label = str(slug), str(label)
        slug, label = slug.strip(), label.strip()
        if not slug:
            continue
        key = slug.casefold()
        if key in seen:
            log.warning("换装菜单跳过重复服装 slug：%r", slug)
            continue
        seen.add(key)
        out.append((slug, label or slug))
    return out


class PetWindow(QWidget):
    """装 `Live2DRenderer.widget` 的宿主窗口。"""

    def __init__(
        self,
        renderer,
        *,
        bridge=None,
        fit_to_model: bool = True,
        fit_margin_px: int = 8,
        click_through: bool = True,
        always_on_top: bool = True,
        on_position_saved=None,
        motion_names=(),
        idle_motion: str = "",
        on_open_chat=None,
        on_quit=None,
        costume_provider=None,
        on_switch_costume=None,
        on_always_on_top_changed=None,
        scale: float = DEFAULT_SCALE,
        on_scale_changed=None,
        base_canvas=BASE_CANVAS,
        click_schedule=None,
        click_react_delay_ms: int = CLICK_REACTION_DELAY_MS,
    ) -> None:
        super().__init__(None)
        self.renderer = renderer
        self.bridge = bridge
        self.fit_to_model = bool(fit_to_model)
        self.fit_margin_px = max(0, int(fit_margin_px))
        self.click_through = bool(click_through)
        self._on_position_saved = on_position_saved
        #: 求「动作并集包围盒」时抽样的动作名（每组一个代表，由 main 从 manifest 传入）
        self.motion_names = [str(name) for name in motion_names]
        self.idle_motion = str(idle_motion or "")
        self._on_open_chat = on_open_chat
        self._on_quit = on_quit
        #: 换装（用户 2026-11-27）：`costume_provider()` → `(服装名列表, 当前服装名)`；
        #: `on_switch_costume(name)` 由 main 接到 bridge.switch_costume（主线程、失败不崩）。
        self._costume_provider = costume_provider
        self._on_switch_costume = on_switch_costume
        #: task-38 ②：用户要求「常态保持在屏幕最前」——flag 由 main 按 config 传入，
        #: 右键菜单可切换并写回 config；fit/换装后不重建窗口，只重新断言一次顶层置顶。
        self.always_on_top = bool(always_on_top)
        self._on_always_on_top_changed = on_always_on_top_changed
        #: 当前缩放倍率（D-035/D-036）；`:attr:` 故意公开，方便自证与 main 读
        self.scale = clamp_scale(scale)
        #: task-40：用户主动改缩放的「代」，main 换装期间用它判断「用户中途改过缩放没有」，
        #: 换装重裁窗结束后若 epoch 未变 → 恢复换装前缩放（host 的 pet.view 可能是旧快照）。
        self.scale_user_epoch = 0
        self.base_canvas = (int(base_canvas[0]), int(base_canvas[1]))
        self._on_scale_changed = on_scale_changed
        #: base_canvas 下量到的并集包围盒（缩放时按比例换算，免重扫）
        self._base_fit: dict | None = None
        self._pending_scale: float | None = None
        self._scale_anchor: QPoint | None = None
        self._hwnd = 0
        self._transparent_now = False
        self._drag_origin: QPoint | None = None
        self._drag_cursor: QPoint | None = None
        self._drag_moved = False
        self._model_bbox: tuple[int, int, int, int] | None = None
        self._fitted = False
        self.crop: CanvasCrop | None = None
        #: 右键菜单打开时临时关掉穿透（D-029），菜单自己的 popup 才收得到点击
        self._menu_open = False

        # D-056：单击本地点击反应延迟执行、双击取消 —— 双击=开聊天窗手势，不许闪 kime 脸。
        # pet.hit 仍**立即**发（host 450ms 双击判定不变）；延迟只作用于本地视觉反应。
        self._click_schedule = click_schedule or _qt_single_shot
        self.click_reactor = DeferredClickReactor(
            self._fire_click_reaction,
            schedule=self._click_schedule,
            delay_ms=click_react_delay_ms,
        )

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAutoFillBackground(False)

        layout = None
        widget = getattr(renderer, "widget", None)
        if widget is not None:
            # ⚠️ D-030：**不要用布局**。QVBoxLayout 独占子控件几何，show/resize 任一触发就会把
            # widget 摆回 (0,0)，把「窗口显示画布哪个子矩形」的负偏移无声覆盖掉 ——
            # 那正是用户看到「半个头」的根因。无布局时 child 位置完全由 setGeometry 决定。
            want_w = max(1, int(widget.width()))
            want_h = max(1, int(widget.height()))
            widget.setParent(self)
            widget.setGeometry(0, 0, want_w, want_h)
            self.resize(want_w, want_h)
            self._connect_widget(widget)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(TRANSPARENT_POLL_MS)
        self._poll_timer.timeout.connect(self._poll_transparent)

        # D-035：Ctrl+滚轮缩放 —— 30ms 合并（一次滚轮会来多帧，别每帧都 refit）
        self._scale_timer = QTimer(self)
        self._scale_timer.setSingleShot(True)
        self._scale_timer.setInterval(30)
        self._scale_timer.timeout.connect(self._apply_pending_scale)

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def showEvent(self, event) -> None:                   # noqa: N802
        super().showEvent(event)
        self._apply_win32_window_style()
        if self.click_through and IS_WINDOWS:
            self._poll_timer.start()

    def closeEvent(self, event) -> None:                  # noqa: N802
        self._poll_timer.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------------ #
    # 裁窗（D-014 / C3）
    # ------------------------------------------------------------------ #
    def fit_window_to_model(self, *, use_union: bool = True, per_motion_s: float = 0.3,
                            bbox_override=None) -> dict:
        """把窗口裁到模型可见包围盒（四周留 `fit_margin_px`），**不动画布/模型尺寸**。

        ``use_union=True`` 时包围盒取**全部动作的并集**（D-016：`jaan`/`kime` 这类张开动作
        会伸出 idle 的包围盒，只按 idle 裁窗口会在播放时被切掉）。

        返回可贴进自证的测量数据（画布 / 窗口 / 偏移 / 并集包围盒 / 各动作是否撑破 idle bbox）。
        """
        widget = getattr(self.renderer, "widget", None)
        if widget is None:
            return {"ok": False, "reason": "没有渲染控件"}

        canvas_size = (max(1, int(widget.width())), max(1, int(widget.height())))
        before_window = (self.width(), self.height())
        before_global = widget.mapToGlobal(QPoint(0, 0))

        bbox = None
        union_info: dict = {}
        getter = getattr(self.renderer, "motion_union_bbox", None)
        if bbox_override:
            # 上次已经扫过并缓存了（同一模型/同一 scale）→ 不用再让角色跳一遍舞
            bbox = tuple(bbox_override)
            union_info = {"cached": True, "bbox": bbox}
        elif use_union and callable(getter):
            try:
                union_info = getter(
                    list(self.motion_names),
                    per_motion_s=per_motion_s,
                    idle_motion=self.idle_motion,
                ) or {}
                bbox = union_info.get("bbox")
            except Exception:                          # noqa: BLE001
                log.debug("motion_union_bbox 抛异常，退回单帧 bbox", exc_info=True)
        if not bbox:
            single = getattr(self.renderer, "model_bbox", None)
            if callable(single):
                try:
                    bbox = single()
                except Exception:                      # noqa: BLE001
                    log.debug("model_bbox 抛异常", exc_info=True)
        if not bbox:
            return {"ok": False, "reason": "量不到模型包围盒（模型可能还没加载/没画出来）"}

        self._model_bbox = tuple(bbox)                 # type: ignore[assignment]
        left, upper, right, lower = bbox
        margin = self.fit_margin_px
        width = max(1, (right - left) + margin * 2)
        height = max(1, (lower - upper) + margin * 2)
        offset = (left - margin, upper - margin)

        # 画布（控件）尺寸**钉死不变**；用 setGeometry 一次给位置+尺寸（D-030：不能用布局）
        widget.setGeometry(-offset[0], -offset[1], canvas_size[0], canvas_size[1])
        self.setFixedSize(width, height)

        # 让模型在屏幕上的位置尽量不变（窗口被屏幕边缘夹住时会移位，不影响「不缩放」）
        target = before_global + QPoint(offset[0], offset[1])
        self.move(self._constrain(target))

        self.crop = CanvasCrop(
            canvas_size=canvas_size,
            window_size=(width, height),
            offset=offset,
            bbox=tuple(bbox),                          # type: ignore[arg-type]
        )
        self._fitted = True

        model_height = (lower - upper)
        log.info("fit_to_model(union=%s): canvas %sx%s（不变）/ 窗口 %sx%s → %sx%s / offset=%s / "
                 "模型 %d px 高",
                 bool(union_info), canvas_size[0], canvas_size[1],
                 before_window[0], before_window[1], width, height, offset, model_height)
        return {
            "ok": True,
            "bbox": tuple(bbox),
            "canvas_size": canvas_size,
            "window_before": before_window,
            "window_after": (width, height),
            "offset": offset,
            "widget_moved_to": (widget.x(), widget.y()),
            "model_height_screen": model_height,
            "union": union_info,
        }

    # ------------------------------------------------------------------ #
    # 点击 / 拖拽
    # ------------------------------------------------------------------ #
    def _connect_widget(self, widget) -> None:
        widget.set_window_drag_callback(self._on_drag_delta)
        if hasattr(widget, "set_window_drag_lifecycle_callbacks"):
            widget.set_window_drag_lifecycle_callbacks(self._on_drag_start, self._on_drag_end)
        widget.set_click_callback(self._on_click)
        # D-056：双击是「开聊天窗」手势，单独回调 —— 用来取消第一击的延迟点击反应。
        widget.set_double_click_callback(self._on_double_click)
        # Ctrl+滚轮：事件先到子控件，用事件过滤器截（移植件不改）
        widget.installEventFilter(self)

    # ------------------------------------------------------------------ #
    # 缩放（D-035 / D-036）
    # ------------------------------------------------------------------ #
    def set_base_fit(self, bbox, canvas_size) -> None:
        """记录 base_canvas 下的并集包围盒（由 main 在「基础画布」上扫描后注入）。"""
        self._base_fit = {
            "bbox": tuple(int(v) for v in bbox),
            "canvas": (int(canvas_size[0]), int(canvas_size[1])),
        }

    def eventFilter(self, watched, event):                # noqa: N802
        if watched is getattr(self.renderer, "widget", None):
            if event.type() == QEvent.Type.Wheel:
                if self._handle_wheel(event):
                    return True
        return super().eventFilter(watched, event)

    def _handle_wheel(self, event) -> bool:
        """Ctrl+滚轮 → 连续缩放；**普通滚轮必须透传**（D-036 §2）。"""
        if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            return False                              # 不劫持桌面滚动
        delta = int(event.angleDelta().y())
        if not delta:
            return False
        base = self._pending_scale or self.scale
        self._pending_scale = clamp_scale(base * scale_from_wheel_delta(delta))
        self._scale_anchor = QCursor.pos()
        self._scale_timer.start()                     # 30ms 合并
        return True

    def _apply_pending_scale(self) -> None:
        target = self._pending_scale
        self._pending_scale = None
        if target is None:
            return
        self.scale_user_epoch += 1                     # task-40：用户主动缩放
        self.apply_scale(target, anchor_global=self._scale_anchor)
        self._scale_anchor = None

    def apply_scale(self, scale, *, anchor_global: QPoint | None = None,
                    force: bool = False) -> dict:
        """应用缩放：**改画布 → 按比例换算 bbox → 重裁窗 → 锚定光标 → 夹进屏幕**。

        ``force=True``：即使 `self.scale` 已是目标值也重做一次（用于「host 的 ViewParams
        把画布改回 400×500」之后把用户比例重新盖回去）。
        """
        widget = getattr(self.renderer, "widget", None)
        if widget is None:
            return {"ok": False, "reason": "没有渲染控件"}
        target = clamp_scale(scale)
        if abs(target - self.scale) < 1e-4 and not force:
            return {"ok": True, "unchanged": True, "scale": self.scale}

        # 光标下的 canvas 点（缩放前后要钉住它）
        anchor_canvas = None
        if anchor_global is not None and self.crop is not None:
            local = self.mapFromGlobal(anchor_global)
            anchor_canvas = self.crop.window_to_canvas(local.x(), local.y())

        old_canvas = (max(1, widget.width()), max(1, widget.height()))
        new_canvas = canvas_for_scale(target, base=self.base_canvas)
        self.renderer.resize(*new_canvas)
        for _ in range(6):
            self.renderer.process_events()

        bbox_override = None
        if self._base_fit:
            bbox_override = scale_bbox(
                self._base_fit["bbox"], self._base_fit["canvas"], new_canvas)
        info = self.fit_window_to_model(use_union=False, bbox_override=bbox_override)
        if not info.get("ok"):
            log.warning("缩放后重裁窗失败：%s", info.get("reason"))
            return {"ok": False, "reason": info.get("reason")}

        self.scale = target
        # 锚点：缩放后把「光标下那个 canvas 点」的窗口坐标反算出来，窗口原点 = 光标 − 它
        if anchor_canvas is not None and self.crop is not None:
            wx, wy = self.crop.canvas_to_window(
                int(round(anchor_canvas[0])), int(round(anchor_canvas[1])))
            origin = anchor_origin_for_cursor(
                (anchor_global.x(), anchor_global.y()), (wx, wy))
            self.move(self._constrain(QPoint(*origin)))
        else:
            self.move(self._constrain(self.pos()))

        # D-036 §1：>2.0 自动降一档画质，别静默掉帧
        if target > QUALITY_FALLBACK_ABOVE:
            self._maybe_lower_quality()

        if self._on_scale_changed is not None:
            try:
                self._on_scale_changed(target)
            except Exception:                          # noqa: BLE001
                log.debug("on_scale_changed 回调失败", exc_info=True)

        log.info("scale=%.3f canvas=%sx%s（%sx%s）/ 窗口 %sx%s / offset=%s / bbox=%s",
                 target, new_canvas[0], new_canvas[1], old_canvas[0], old_canvas[1],
                 info["window_after"][0], info["window_after"][1],
                 info["offset"], tuple(info["bbox"]))
        return {"ok": True, "scale": target, "canvas_size": new_canvas,
                "window_size": info["window_after"], "offset": info["offset"],
                "bbox": tuple(info["bbox"]), "widget_moved_to": info["widget_moved_to"]}

    def _maybe_lower_quality(self) -> None:
        """>2.0 时尝试降一档画质（渲染器没这接口就只记日志，不算错）。"""
        for name in ("set_quality_profile", "set_quality"):
            setter = getattr(self.renderer, name, None)
            if callable(setter):
                try:
                    setter("performance")
                    log.info("scale > %.1f → 画质降一档（performance）", QUALITY_FALLBACK_ABOVE)
                    return
                except Exception:                      # noqa: BLE001
                    log.debug("降画质失败", exc_info=True)
        log.info("scale > %.1f，渲染器无画质接口，靠性能实测判断", QUALITY_FALLBACK_ABOVE)

    def _on_drag_start(self) -> bool:
        """拖拽开始。**返回值语义**：True = 「已交给系统 move 接管」，移植件会因此取消自己的拖动。

        D-039 修的一个隐藏坑：我们走的是 Qt 侧窗口 move（`_on_drag_delta`），不是系统 move，
        所以这里必须返回 **False**；以前返回 True 会让移植件立刻 `_pressed_on_model=False`、
        `_drag_moved=True` → 单击被吞、拖动也不接管 → 真机「拖不动/点不灵」。
        """
        if getattr(self.renderer.widget, "_drag_locked", False):
            return False
        self._drag_origin = self.pos()
        self._drag_cursor = QCursor.pos()
        self._drag_moved = False
        log.info("[pet.window] drag start（全局 %s，窗口 %s）", self._drag_cursor, self._drag_origin)
        return False

    def _on_drag_delta(self, _dx: int = 0, _dy: int = 0) -> None:
        """拖拽：**只用全局坐标**算目标位置（DPI 重锚），不用子控件给的局部增量。"""
        if self._drag_origin is None or self._drag_cursor is None:
            return
        cursor = QCursor.pos()
        delta = cursor - self._drag_cursor
        if not self._drag_moved and delta.manhattanLength() >= DRAG_CLICK_SLOP:
            self._drag_moved = True
        target = self._drag_origin + delta
        self.move(self._constrain(target))

    def _on_drag_end(self) -> None:
        self._drag_origin = None
        self._drag_cursor = None
        if self._drag_moved:
            self._save_position()

    def _on_click(self, x: float, y: float, area: str = "") -> None:
        """单击（第一次 release）：**立刻发 pet.hit**，本地点击反应延后到手势确认（D-056）。

        为什么不能像以前那样立刻播反应：双击 = 两次真实点击，两击各播一次，用户看到
        「双击面部 → 生气脸卡 10s」。现在：
        1. `pet.hit` 立即发（host 450ms 双击判定/开聊天窗不受影响）；
        2. 本地反应交给 `click_reactor` 延迟 ~280ms；
        3. 期间若来了双击回调 → `_on_double_click` 取消 → 双击零视觉副作用。

        D-059（R3）：`hit_area_name_at()` 为空**不再提前 return**（alpha 命中即算点击；
        原版这些点击照样播动作）——`request_hit` 返回的是**原始**命中区名（可能空），
        本地反应照原样排进手势门。
        """
        if self._drag_moved:
            return
        if self.bridge is None:
            log.info("click on pet: x=%.0f y=%.0f area=%r（没有 bridge，未上报）", x, y, area)
            return
        try:
            area = self.bridge.request_hit(float(x), float(y), react=False)
        except Exception:                              # noqa: BLE001
            log.exception("上报 pet.hit 失败")
            return
        self.click_reactor.click(float(x), float(y), str(area or ""))

    def _on_double_click(self, x: float, y: float, area: str = "") -> None:
        """双击（第二次 press）：取消第一击的延迟点击反应，**pet.hit 仍立即发**。

        host 端靠「450ms 内两次 pet.hit」打开聊天窗（`host/ui/app.py`），所以第二击
        必须照发；取消的只是**本地视觉反应**（surprised 动作 + kime01 表情）。
        """
        if self._drag_moved:
            return
        cancelled = self.click_reactor.double_click()
        if self.bridge is None:
            log.info("double-click on pet: x=%.0f y=%.0f（没有 bridge，未上报）", x, y)
            return
        try:
            area = self.bridge.request_hit(float(x), float(y), react=False)
        except Exception:                              # noqa: BLE001
            log.exception("上报 pet.hit 失败（双击第二击）")
            return
        log.info("[pet.window] 双击手势：取消点击反应=%s（pet.hit 照发 area=%r @ (%.0f, %.0f)）",
                 cancelled, area, x, y)

    def _fire_click_reaction(self, x: float, y: float, area: str) -> None:
        """延迟窗口到期 = 确认是单击 → 播本地点击反应（`PetBridge.react_hit`）。"""
        bridge = self.bridge
        if bridge is None:
            return
        react = getattr(bridge, "react_hit", None)
        try:
            if callable(react):
                react(float(x), float(y), str(area))
                return
            executor = getattr(bridge, "executor", None)   # 兼容测试替身/旧 bridge
            if executor is not None:
                executor.on_click(float(x), float(y), str(area))
        except Exception:                              # noqa: BLE001
            log.exception("延迟点击反应失败")

    # ------------------------------------------------------------------ #
    # 右键菜单（D-029 P0：窗口不可点、用户关不掉）
    # ------------------------------------------------------------------ #
    def contextMenuEvent(self, event) -> None:            # noqa: N802
        """模型上右键 → 隐藏 / 打开聊天窗 / 退出。

        用 alpha 判定「点在角色上」——`WM_NCHITTEST` 已经把空白区判成穿透，
        所以能落到这里的右键本来就在模型上；这里再兜一层，避免边缘误触。
        """
        local = event.pos()
        if self.crop is not None:
            canvas_x, canvas_y = self.crop.window_to_canvas(local.x(), local.y())
        else:
            canvas_x, canvas_y = float(local.x()), float(local.y())
        try:
            on_model = bool(self.renderer.is_opaque(canvas_x, canvas_y))
        except Exception:                              # noqa: BLE001
            on_model = True
        if not on_model:
            return

        menu, actions = self._build_context_menu()
        self._menu_open = True                         # 菜单期间不许穿透
        try:
            chosen = menu.exec(event.globalPos())
            self._handle_menu_choice(chosen, actions)
        finally:
            self._menu_open = False
            if self.click_through and IS_WINDOWS:
                self._poll_timer.start()

    def _build_context_menu(self):
        """构造右键菜单（单独拆出来，自动化测试才能不阻塞在 `exec()` 上）。

        D-060（契约 v3）：4 项 → **5 项**，在「打开聊天窗」之后加「**记忆库…**」；
        两项都走 `pet.menu{action}` 显式命令（不再靠两次合成 pet.hit 让 host 猜双击）。
        task-37（用户 2026-11-27）：在「记忆库…」之后加「**服装**」子菜单 ——
        列出 `models_dir/<character>/` 下所有带 model.json 的服装目录；**菜单显示中文名**
        （`outfit.json` 的 slug→中文名，缺失/误填时回落 slug），当前服装
        `setCheckable(True)+setChecked(True)` 打勾。菜单身份仍是 slug（`action.setData(slug)`），
        回调拿 slug，目录改名不会串味。
        """
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        actions = {
            "hide": menu.addAction("隐藏宠物"),
            "chat": menu.addAction("打开聊天窗"),
            "memory": menu.addAction("记忆库…"),
        }
        # task-37：服装子菜单（provider 失败/没有服装时整项不出现，不影响其它菜单项）
        costumes, active = [], ""
        provider = self._costume_provider
        if callable(provider):
            try:
                costumes, active = provider()
            except Exception:                          # noqa: BLE001
                log.exception("读取服装列表失败")
                costumes, active = [], ""
        entries = _normalize_costume_entries(costumes)
        if entries:
            costume_menu = menu.addMenu("服装")
            costume_actions: dict[str, object] = {}
            active_text = str(active)
            for slug, label in entries:
                action = costume_menu.addAction(label)
                action.setCheckable(True)
                # 身份匹配：正常是 slug；兼容旧调用方把显示名当 active 传进来
                action.setChecked(slug == active_text or label == active_text)
                action.setData(slug)
                costume_actions[slug] = action
            actions["costume_menu"] = costume_menu
            actions["costume_actions"] = costume_actions
            actions["costume_active"] = active_text
        menu.addSeparator()
        actions["quit"] = menu.addAction("退出（结束宠物进程）")
        actions["reset_scale"] = menu.addAction("缩放重置为 100%")
        # task-38 ②：常态置顶（用户要求保持最前）；菜单可切换并持久化到 config
        actions["always_on_top"] = menu.addAction("窗口置顶")
        actions["always_on_top"].setCheckable(True)
        actions["always_on_top"].setChecked(bool(self.always_on_top))
        return menu, actions

    def _send_menu_command(self, action: str) -> bool:
        """右键菜单显式命令（D-060 / 契约 v3）：主线程发 `pet.menu{action}`。

        返回 True = 已发出；False = bridge 缺失 / 构造或发送失败（供调用方回退旧路径）。
        **不产生任何视觉反应**（不合成 hit、不播动作/表情、不重播 idle）。
        """
        bridge = self.bridge
        sender = getattr(bridge, "send_menu", None)
        if not callable(sender):
            log.warning("没有 bridge.send_menu（bridge=%r），pet.menu(%r) 无法发送", bridge, action)
            return False
        try:
            return bool(sender(str(action)))
        except Exception:                              # noqa: BLE001
            log.exception("发送 pet.menu(%r) 失败", action)
            return False

    def _handle_menu_choice(self, chosen, actions) -> None:
        if chosen is None:
            return
        # task-37：服装子菜单（先匹配，避免和其它菜单项混在一起）
        costume_actions = actions.get("costume_actions") or {}
        for name, action in costume_actions.items():
            if chosen is action:
                log.info("右键菜单：切换服装 → %r（当前 %r）",
                         name, actions.get("costume_active") or "-")
                if self._on_switch_costume is None:
                    log.warning("没有接「切换服装」的回调（main 未接线）")
                    return
                try:
                    self._on_switch_costume(str(name))
                except Exception:                      # noqa: BLE001
                    log.exception("切换服装失败（保留当前模型）")
                return
        if chosen is actions.get("hide"):
            log.info("右键菜单：隐藏宠物")
            self.hide()
            self._poll_timer.stop()
        elif chosen is actions.get("chat"):
            log.info("右键菜单：打开聊天窗")
            # D-060：优先走契约 v3 `pet.menu{open_chat}`（显式命令，host 直接开窗）
            if self._send_menu_command("open_chat"):
                return
            # 一版兼容回退：旧「两次合成 pet.hit」让 host 450ms 双击判定（D-050~D-056 路径）
            log.info("pet.menu(open_chat) 不可用 → 回退旧双合成 hit 路径（一版兼容）")
            if self._on_open_chat is not None:
                self._on_open_chat()
            else:
                log.warning("没有接「打开聊天窗」的回调（host UI 未就绪）")
        elif chosen is actions.get("memory"):
            log.info("右键菜单：记忆库")
            # D-060：只发 `pet.menu{open_memory}`，由 host 负责开窗；本版无旧路径可回退
            if not self._send_menu_command("open_memory"):
                log.warning("pet.menu(open_memory) 发送失败（bridge 缺失/发送异常），本版无回退路径")
        elif chosen is actions.get("reset_scale"):
            log.info("右键菜单：缩放重置为 100%%（当前 %.3f）", self.scale)
            self.scale_user_epoch += 1                 # task-40：用户主动缩放
            self.apply_scale(DEFAULT_SCALE)
        elif chosen is actions.get("always_on_top"):
            enabled = self.toggle_always_on_top()
            log.info("右键菜单：窗口置顶 → %s", "开" if enabled else "关")
            return
        elif chosen is actions.get("quit"):
            log.info("右键菜单：退出 —— 开始干净退出")
            if self._on_quit is not None:
                self._on_quit()
            else:
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None:
                    app.quit()

    # ------------------------------------------------------------------ #
    # 穿透（两套机制）
    # ------------------------------------------------------------------ #
    def should_click_through(self, window_x: float, window_y: float) -> bool:
        """这个**窗口坐标**点是不是应该穿透到桌面？

        判据只用 **alpha 不透明度**（`is_opaque`），不用命中区名：
        - 命中区（head/body）的 box 是原作者的**粗略分桶输入**（body 的 y 甚至到 725，超出 500 画布，
          见 D-031 ①），拿它判"能不能点/要不要穿透"会让**窗口四角也判不穿透**（验收要求四角必穿）；
        - 交互语义应该是「点到角色像素 → 可交互；点到透明像素 → 穿透」。区域名只用于事后分桶。
        """
        if not self.click_through or self._menu_open:
            return False
        widget = getattr(self.renderer, "widget", None)
        if widget is None:
            return True
        if self.crop is not None:
            canvas_x, canvas_y = self.crop.window_to_canvas(window_x, window_y)
        else:
            local = widget.mapFrom(self, QPoint(int(window_x), int(window_y)))
            canvas_x, canvas_y = float(local.x()), float(local.y())
        try:
            return not self.renderer.is_opaque(canvas_x, canvas_y)
        except Exception:                              # noqa: BLE001
            log.debug("alpha 判定失败，按穿透处理", exc_info=True)
            return True

    def hit_area_at(self, window_x: float, window_y: float) -> str:
        """窗口坐标 → 画布坐标 → 命中区名（自证里 5 点一致性就用它）。"""
        if self.crop is not None:
            canvas_x, canvas_y = self.crop.window_to_canvas(window_x, window_y)
        else:
            widget = getattr(self.renderer, "widget", None)
            if widget is None:
                return ""
            local = widget.mapFrom(self, QPoint(int(window_x), int(window_y)))
            canvas_x, canvas_y = float(local.x()), float(local.y())
        try:
            return str(self.renderer.hit_test(canvas_x, canvas_y) or "")
        except Exception:                              # noqa: BLE001
            return ""

    def nativeEvent(self, event_type, message):           # noqa: N802
        """`WM_NCHITTEST` → `HTTRANSPARENT`（同线程窗口立刻生效的那一套）。"""
        if IS_WINDOWS and self.click_through and event_type == b"windows_generic_MSG":
            try:
                msg = wintypes.MSG.from_address(int(message))
            except Exception:                          # noqa: BLE001
                msg = None
            if msg is not None and msg.message == WM_NCHITTEST:
                # D-032：lParam 是**物理像素**，先换算成逻辑像素再 mapFromGlobal。
                physical_x, physical_y = unpack_nchittest_lparam(msg.lParam)
                screen = self.screen() or QGuiApplication.primaryScreen()
                dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
                logical_x, logical_y = physical_to_logical(physical_x, physical_y, dpr)
                local = self.mapFromGlobal(QPoint(round(logical_x), round(logical_y)))
                if self.should_click_through(local.x(), local.y()):
                    return True, HTTRANSPARENT
                # 明确回 HTCLIENT（handled=False 让 Qt 继续默认流程，结果同默认）
                return False, HTCLIENT
        return super().nativeEvent(event_type, message)

    def _poll_transparent(self) -> None:
        """`WS_EX_TRANSPARENT` 轮询（跨进程窗口之间传点击的那一套）。"""
        if not IS_WINDOWS:
            return
        cursor = QCursor.pos()
        inside = self.frameGeometry().contains(cursor)
        want = False
        if inside:
            local = self.mapFromGlobal(cursor)
            want = self.should_click_through(local.x(), local.y())
        if want != self._transparent_now:
            self._set_ex_transparent(want)
            self._transparent_now = want

    # ------------------------------------------------------------------ #
    # Win32 样式
    # ------------------------------------------------------------------ #
    def _hwnd_value(self) -> int:
        if self._hwnd:
            return self._hwnd
        try:
            self._hwnd = int(self.winId())
        except Exception:                              # noqa: BLE001
            return 0
        return self._hwnd

    def _apply_win32_window_style(self) -> None:
        if not IS_WINDOWS:
            return
        hwnd = self._hwnd_value()
        if not hwnd:
            return
        try:
            user32 = ctypes.windll.user32
            user32.GetWindowLongPtrW.restype = ctypes.c_longlong
            style = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
            style |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ctypes.c_longlong(style))
            # 去 Win11 圆角（失败无所谓，老系统没有这个属性）
            try:
                dwm = ctypes.windll.dwmapi
                value = ctypes.c_int(DWMWCP_DONOTROUND)
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), ctypes.c_int(DWMWA_WINDOW_CORNER_PREFERENCE),
                    ctypes.byref(value), ctypes.sizeof(value))
            except Exception:                          # noqa: BLE001
                pass
            user32.SetWindowPos(
                ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
            # task-38 ②：常态置顶。Qt 的 WindowStaysOnTopHint 在重建 flag/缩放后不一定
            # 重新压到最上层；这里显式再断言一次 HWND_TOPMOST（-1）/ HWND_NOTOPMOST（-2）。
            try:
                topmost = ctypes.c_void_p(-1) if self.always_on_top else ctypes.c_void_p(-2)
                user32.SetWindowPos(
                    ctypes.c_void_p(hwnd), topmost, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            except Exception:                          # noqa: BLE001
                log.debug("设置置顶失败", exc_info=True)
            log.info("win32 style applied: NOACTIVATE | TOOLWINDOW | 去圆角 | 置顶=%s",
                     "on" if self.always_on_top else "off")
        except Exception:                              # noqa: BLE001
            log.debug("设置 Win32 样式失败", exc_info=True)

    def set_always_on_top(self, enabled: bool) -> bool:
        """task-38 ②：切换「窗口置顶」并立即生效；返回当前状态。

        用户要求「常态保持在屏幕最前」：这里改 Qt flag（让后续 show/resize 保持 topmost）
        + 显式 Win32 SetWindowPos(HWND_TOPMOST) 兜底；若窗口可见，`show()` 一次让 flag 生效。
        持久化由 main 的 `on_always_on_top_changed` 回调写 config。
        """
        enabled = bool(enabled)
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        changed = enabled != self.always_on_top
        self.always_on_top = enabled
        changed_flags = flags != self.windowFlags()
        if changed_flags:
            self.setWindowFlags(flags)
            if self.isVisible():
                self.show()                            # setWindowFlags 后需要重新 show 才应用
        self._apply_win32_window_style()
        if changed and self._on_always_on_top_changed is not None:
            try:
                self._on_always_on_top_changed(enabled)
            except Exception:                          # noqa: BLE001
                log.debug("置顶状态持久化回调失败", exc_info=True)
        log.info("窗口置顶 → %s（生效）", "开" if enabled else "关")
        return self.always_on_top

    def toggle_always_on_top(self) -> bool:
        return self.set_always_on_top(not self.always_on_top)

    def _set_ex_transparent(self, enabled: bool) -> None:
        if not IS_WINDOWS:
            return
        hwnd = self._hwnd_value()
        if not hwnd:
            return
        try:
            user32 = ctypes.windll.user32
            user32.GetWindowLongPtrW.restype = ctypes.c_longlong
            style = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
            if enabled:
                style |= WS_EX_TRANSPARENT
            else:
                style &= ~WS_EX_TRANSPARENT
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ctypes.c_longlong(style))
        except Exception:                              # noqa: BLE001
            log.debug("切换 WS_EX_TRANSPARENT 失败", exc_info=True)

    # ------------------------------------------------------------------ #
    # 位置
    # ------------------------------------------------------------------ #
    def _save_position(self) -> None:
        if self._on_position_saved is None:
            return
        try:
            self._on_position_saved(self.x(), self.y())
        except Exception:                              # noqa: BLE001
            log.debug("保存窗口位置失败", exc_info=True)

    def _constrain(self, point: QPoint) -> QPoint:
        """夹到屏幕可用区，且**整窗可见**。

        早先允许「露 32 px」是照源码的 allow_partial，但对**底对齐**的模型是致命的：
        窗口一低，模型下半身就在屏幕外 → 用户看到的就是「半个头」，而且拖不回来。
        D-027 的「只有半个头」就是这么来的，所以这里改成整窗夹住。
        """
        screen = QGuiApplication.screenAt(point)
        if screen is None:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return point
        bounds = screen.availableGeometry()
        x = max(bounds.left(), min(point.x(), bounds.right() - self.width()))
        y = max(bounds.top(), min(point.y(), bounds.bottom() - self.height()))
        return QPoint(int(x), int(y))

    def move_to_saved(self, x: int, y: int) -> None:
        """恢复上次位置；给了 -1（首启）就落在光标所在屏的右下角附近。"""
        if int(x) < 0 or int(y) < 0:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is None:
                return
            bounds = screen.availableGeometry()
            self.move(bounds.right() - self.width() - 40, bounds.bottom() - self.height() - 40)
            return
        self.move(self._constrain(QPoint(int(x), int(y))))
