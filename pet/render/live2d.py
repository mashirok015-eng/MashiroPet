"""真实渲染器：把移植件（`Live2DWidgetBase` + Lua 桥）包成 `Renderer`（M1-2）。

线程与顺序纪律（写错任何一条都会白屏或崩）：

1. `Live2DRenderer.prepare_qt()` 必须在 **QApplication 之前** 调用 —— 它在改
   `QSurfaceFormat` 默认值（alpha 8 / stencil 8 / GL 2.1 compat）；设晚了窗口不透明、裁剪蒙版破面。
2. `Live2DRenderer(...)` 只能在 **主线程** 构造，`QApplication` 不存在时由它创建。
3. `load_model()` 会泵 Qt 事件直到 `initializeGL` 完成、模型真正加载完 —— **不泵事件模型永远不加载**
   （`set_model_path` 在 GL 未初始化时只是挂起 `_pending_model`）。
4. 所有 `Renderer` 方法都假定在主线程被调（`PetBridge.pump()` 已经保证了这一点）。

对外只暴露 `Renderer` 协议的形状；移植件的私有属性（`_initialized_gl` 等）只在本文件的
两个地方被读，且都带注释 —— 将来换引擎时这两个点是唯一的耦合面。
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

_RENDER_DIR = Path(__file__).resolve().parent
if str(_RENDER_DIR) not in sys.path:
    # 移植件之间用扁平 import（`from qt_gl import gl`），保持与源码一致 → 目录必须在 sys.path 上
    sys.path.insert(0, str(_RENDER_DIR))

from .protocol import ModelLoadResult, RendererState, ViewParams   # noqa: E402

log = logging.getLogger("pet.render.live2d")

#: 默认窗口尺寸（BandoriPet 是 400×500 或 400×800；真白这系列用 500 够）。
DEFAULT_WIDTH = 400
DEFAULT_HEIGHT = 500


def _union_box(a, b):
    """两个 ``(l, u, r, lo)`` 包围盒的并集；任一为 None 就返回另一个。"""
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


class Live2DRenderer:
    """`Renderer` 的移植件实现（唯一真实实现）。"""

    # ------------------------------------------------------------------ #
    # 静态准备（必须在 QApplication 之前）
    # ------------------------------------------------------------------ #
    @staticmethod
    def prepare_qt(vsync: bool | None = None) -> None:
        """设置全局 QSurfaceFormat。**必须在创建 QApplication 之前调**。"""
        from live2d_surface_format import configure_live2d_surface_format

        configure_live2d_surface_format(vsync)

    # ------------------------------------------------------------------ #
    def __init__(
        self,
        *,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        quality: str = "balanced",
        fps: int = 60,
        vsync: bool = True,
        head_tracking: bool = False,
        show: bool = True,
        offscreen: bool = False,
    ) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from live2d_lua_adapter import live2d_for_format
        from live2d_widget import Live2DWidget

        self._app = QApplication.instance() or QApplication(sys.argv[:1])
        self._live2d = live2d_for_format("")          # 格式由 model.json / *.model3.json 自己判
        self._quality = str(quality)
        self._fps = int(fps)

        self.widget = Live2DWidget()
        self.widget.set_live2d_module(self._live2d)
        self.widget.set_fps(int(fps))
        self.widget.set_vsync(bool(vsync))
        self.widget.set_render_quality(self._quality)
        self.widget.set_head_tracking_enabled(bool(head_tracking))
        self.widget.resize(int(width), int(height))

        self._motion = ""
        self._expression = ""
        self._disposed = False
        # task-42：Lua 参数读取器缓存 `(lua_state, reader)`；换模型/重建 Lua state 后必须失效，
        # 否则读的是**旧模型的 Lua renderer 表**（换装后 get_param 恒 None → hold 面部锁静默失效）。
        self._lua_param_codec_cache = None
        self._show = bool(show)
        if self._show:
            if offscreen:
                # GL 仍然要真正初始化，但不要弹到用户屏幕上（自证脚本用）。
                self.widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            self.widget.show()

    # ------------------------------------------------------------------ #
    # Renderer 协议
    # ------------------------------------------------------------------ #
    def load_model(self, model_path: str, *, character: str = "", costume: str = "") -> ModelLoadResult:
        # task-42：换模型前先丢掉 Python 侧持有的 Lua 句柄 —— 旧模型 renderer 表会被 dispose
        # （甚至整个 Lua state 可能被重建），继续使用会读到 nil 或悬空引用。
        self._lua_param_codec_cache = None
        self._pump_until(lambda: self._gl_ready(), timeout=15.0)
        if not self._gl_ready():
            return ModelLoadResult(ok=False, model_path=model_path,
                                   error="OpenGL 初始化超时（initializeGL 没跑起来）")

        already = self.widget.model_path == model_path and self.widget.model is not None
        if not already:
            # task-38：安全交换 —— 换模型前先停绘制定时器 + 强制 Lua GC，把旧模型引用真正释放；
            # 否则新旧 model_context 交叉会让首帧 draw 失败（真机「一角贴图/花屏」）。
            try:
                self.widget._render_timer.stop()
            except Exception:                          # noqa: BLE001
                log.debug("load_model: 暂停渲染定时器失败", exc_info=True)
            try:
                self.widget._compact_live2d_memory()
            except Exception:                          # noqa: BLE001
                log.debug("load_model: 换模型前 compact 失败", exc_info=True)
            self.widget.set_model_path(str(model_path))
        # task-38：`_load_model_internal` **内部吞掉异常**并写 `_last_model_load_error`；
        # 以前这里只等 model 非 None → 失败要空等 30s（真机切 junction 服装时 pet 像卡死，
        # 用户 Ctrl+C 把进程杀掉）。现在错误一出现就立刻返回失败，由 bridge 走回滚。
        ok = self._pump_until(
            lambda: self.widget.model is not None
            or bool(getattr(self.widget, "_last_model_load_error", "")),
            timeout=30.0,
        )
        load_error = str(getattr(self.widget, "_last_model_load_error", "") or "")
        if load_error:
            return ModelLoadResult(ok=False, model_path=model_path, error=load_error)
        if not ok or self.widget.model is None:
            return ModelLoadResult(
                ok=False, model_path=model_path,
                error=f"模型加载失败（30 s 内 model 仍为 None）：{model_path}",
            )
        model = self.widget.model
        fmt = str(getattr(model, "renderer_format", "") or "")
        self._motion = ""
        self._expression = ""
        # task-38：等「换模型过渡帧」结束（连续成功帧）再返回 —— 调用方拿到成功后就会播动作/
        # 设表情；引擎内部状态没稳住时立刻播会偶发 draw failed（真机首切新模型花屏诱因之一）。
        # task-41：过渡抑制/稳定门闩由 `widget.begin_model_transition()` 管理（有硬上限），
        # 真正的「解除遮罩」由 main 按 `is_display_stable()` 判断。
        self._pump_until(lambda: not getattr(self.widget, "_model_transition", False), timeout=2.0)
        log.info("live2d model ready: %s format=%s expressions=%d",
                 model_path, fmt or "?", len(getattr(model, "expressions", {}) or {}))
        return ModelLoadResult(ok=True, model_format=fmt or "moc", model_path=str(model_path))

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        try:
            self.widget.dispose()
        except Exception:                              # noqa: BLE001
            log.debug("widget dispose failed", exc_info=True)
        try:
            self.widget.close()
        except Exception:                              # noqa: BLE001
            pass

    def resize(self, width: int, height: int) -> None:
        self.widget.resize(max(1, int(width)), max(1, int(height)))

    def draw(self) -> None:
        self.widget.update()

    def set_lip(self, level: float, form: float) -> None:
        # 低通（0.55/0.45）与 180 ms 归零都在移植件里；这里只投递目标值。
        self.widget.set_lip_sync_pose(float(level), float(form))

    def start_motion(self, motion: str, *, loop: bool = False) -> bool:
        model = self.widget.model
        if model is None or not motion:
            return False
        try:
            model.StartMotion(str(motion), 0, self._live2d.MotionPriority.FORCE, bool(loop))
        except Exception:                              # noqa: BLE001
            log.info("StartMotion 失败: %s", motion, exc_info=True)
            return False
        self._motion = str(motion)
        return True

    # ------------------------------------------------------------------ #
    # D-047：参数读取 / 解锁（hold 面部锁）
    # ------------------------------------------------------------------ #
    def _lua_param_codec(self):
        """惰性创建「Lua 引擎参数只读解析器」：``(reader, invalidator, renderer_table)`` 或 None。

        移植件的 Python shim **没有**读参数接口；引擎 modelContext 里的参数值
        是 motion/expression/physics 结算后的真实值，正是 hold 快照要抓的东西。

        P1-13/H2（2026-12-01）：**按名字扫描 ``paramIdList``，不再直接调
        ``live2DModel:getParamFloat(name)``**。原因：`ModelContext:getParamIndex` 查不到
        名字时会 `extendAndAddParam` **追加一个同名 dummy 参数**，并把
        ``paramIndexById[name]`` 缓存成 ``nextParamPos``；一旦参数表尚未完整/映射错位，
        后续读写都会落到 dummy（或别的参数）上 —— 真机表现为 hold 期间
        ``PARAM_EYE_L_OPEN`` 写不进去、眼睛回到 1.000（H2）。只读扫描既返回真实值，
        也绝不污染参数表；`set_param` 走 pending 前再用 :meth:`invalidate_param_cache`
        清掉旧索引缓存，让引擎重新按真实表解析。

        task-42：**renderer 表每次现取**（不随 reader 缓存），且缓存以「Lua state 对象」为键——
        换模型/重建 LuaJIT state 后自动重建 reader，绝不会拿旧模型的 Lua 表去读参数。
        """
        try:
            delegate = getattr(self.widget.model, "_delegate", None)
            module = getattr(delegate, "_module", None)
            lua = getattr(module, "_lua", None)
            renderer_table = getattr(delegate, "_renderer", None)
            if lua is None or renderer_table is None:
                return None
            cached = getattr(self, "_lua_param_codec_cache", None)
            if cached is not None and cached[0] is lua:
                return cached[1], cached[2], renderer_table
            reader = lua.eval(
                "function(rend, id) "
                "local lm = rend.model.live2DModel "
                "local mc = lm ~= nil and lm.modelContext or nil "
                "if mc == nil then return nil end "
                "local target = tostring(id) "
                "for i = 1, #mc.paramIdList do "
                "  if tostring(mc.paramIdList[i]) == target then return mc:getParamFloat(i - 1) end "
                "end "
                "return nil end"
            )
            invalidator = lua.eval(
                "function(rend, id) "
                "local lm = rend.model.live2DModel "
                "local mc = lm ~= nil and lm.modelContext or nil "
                "if mc ~= nil then mc.paramIndexById[tostring(id)] = nil end "
                "return true end"
            )
        except Exception:                              # noqa: BLE001
            log.debug("Lua 参数读取器创建失败", exc_info=True)
            return None
        self._lua_param_codec_cache = (lua, reader, invalidator)
        return reader, invalidator, renderer_table

    def get_param(self, param_id: str) -> float | None:
        codec = self._lua_param_codec()
        if codec is None:
            return None
        reader, _invalidator, renderer_table = codec
        try:
            value = reader(renderer_table, str(param_id))
            return None if value is None else float(value)
        except Exception:                              # noqa: BLE001
            log.debug("get_param 失败：%s", param_id, exc_info=True)
            return None

    def set_param(self, param_id: str, value: float, weight: float = 1.0) -> None:
        """排队一个 host 参数覆盖（hold 面部锁用；draw 时在引擎 update 之后生效）。

        P1-13/H2：先清掉该名字的 ``paramIndexById`` 缓存，再走引擎的 pending 通道。
        这样即使之前某次查找把索引缓存成了 dummy/旧表位置，draw 时也会按**当前**
        ``paramIdList`` 重新解析到真实参数（否则 ``EYE_L_OPEN`` 会写不进去）。
        """
        model = self.widget.model
        if model is None:
            return
        codec = self._lua_param_codec()
        if codec is not None:
            _reader, invalidator, renderer_table = codec
            try:
                invalidator(renderer_table, str(param_id))
            except Exception:                          # noqa: BLE001
                log.debug("参数索引缓存清理失败：%s", param_id, exc_info=True)
        model.SetParameterValue(str(param_id), float(value), float(weight))

    def invalidate_param_cache(self, param_ids: list[str]) -> None:
        """清掉一批参数名的索引缓存（hold 开始时调一次；draw 时重新按真实表解析）。"""
        codec = self._lua_param_codec()
        if codec is None:
            return
        _reader, invalidator, renderer_table = codec
        for param_id in param_ids:
            try:
                invalidator(renderer_table, str(param_id))
            except Exception:                          # noqa: BLE001
                log.debug("参数索引缓存清理失败：%s", param_id, exc_info=True)

    def clear_params(self, param_ids: list[str]) -> None:
        """清掉 pending 参数（hold 结束解锁）；口型等其它参数不动。"""
        try:
            delegate = getattr(self.widget.model, "_delegate", None)
            pending = getattr(delegate, "_pending_parameters", None)
            if isinstance(pending, dict):
                for pid in param_ids:
                    pending.pop(str(pid), None)
        except Exception:                              # noqa: BLE001
            log.debug("clear_params 失败", exc_info=True)

    def set_expression(self, name: str) -> bool:
        model = self.widget.model
        if model is None or not name:
            return False
        available = getattr(model, "expressions", {}) or {}
        if name not in available:
            return False
        try:
            model.SetExpression(str(name))
        except Exception:                              # noqa: BLE001
            log.info("SetExpression 失败: %s", name, exc_info=True)
            return False
        self._expression = str(name)
        return True

    def reset_expression(self) -> None:
        model = self.widget.model
        if model is None:
            return
        for method in ("ResetExpression", "SetExpression"):
            fn = getattr(model, method, None)
            if fn is None:
                continue
            try:
                fn() if method == "ResetExpression" else fn("default")
            except Exception:                          # noqa: BLE001
                log.debug("%s 不可用", method, exc_info=True)
        self._expression = ""

    def hit_test(self, x: float, y: float) -> str:
        try:
            return str(self.widget.hit_area_name_at(float(x), float(y)) or "")
        except Exception:                              # noqa: BLE001
            log.debug("hit_test failed", exc_info=True)
            return ""

    def clear_motions(self) -> None:
        model = self.widget.model
        if model is None:
            return
        try:
            model.ClearMotions()
        except Exception:                              # noqa: BLE001
            log.debug("ClearMotions 失败", exc_info=True)
        self._motion = ""

    def is_motion_finished(self) -> bool:
        model = self.widget.model
        if model is None:
            return True
        try:
            return bool(model.IsMotionFinished())
        except Exception:                              # noqa: BLE001
            log.debug("IsMotionFinished 失败", exc_info=True)
            return True

    def hit_area_bounds(self, area: str):
        if not area:
            return None
        try:
            bounds = self.widget.hit_area_bounds(str(area))
        except Exception:                              # noqa: BLE001
            log.debug("hit_area_bounds 失败", exc_info=True)
            return None
        if not bounds:
            return None
        try:
            values = [float(v) for v in bounds]
        except (TypeError, ValueError):
            return None
        if len(values) < 4:
            return None
        return (values[0], values[1], values[2], values[3])

    def viewport_size(self) -> tuple[int, int]:
        return (max(1, int(self.widget.width())), max(1, int(self.widget.height())))

    def is_opaque(self, x: float, y: float) -> bool:
        try:
            return bool(self.widget.is_model_opaque_at_local(float(x), float(y)))
        except Exception:                              # noqa: BLE001
            log.debug("is_opaque 失败", exc_info=True)
            return False

    def model_bbox(self, *, alpha_threshold: int = 8) -> tuple[int, int, int, int] | None:
        """模型在当前画面里的**可见包围盒**（逻辑坐标，相对 widget 左上）。

        给 D-014 的「裁窗口到模型可见范围」用：抓一帧 → 取 alpha > 阈值的 bbox →
        除以 devicePixelRatio 换回逻辑坐标。**不改任何 scale/layout**，只量尺寸。
        """
        return self._alpha_bbox_in_canvas()

    def motion_union_bbox(
        self,
        motions: list[str] | tuple[str, ...] = (),
        *,
        per_motion_s: float = 0.3,
        samples: int = 2,
        idle_motion: str = "",
        alpha_threshold: int = 8,
    ) -> dict:
        """**全部动作的并集**包围盒（D-016）。

        为什么不能只按 idle 首帧裁：`jaan`（张开双臂）、`kime` 这类动作会伸出 idle 的包围盒，
        只按 idle 裁窗口 → 播放时被窗口切掉一截，而且**自证看不出来**。

        做法：idle 首帧 + 每个动作各播一次，在 ``per_motion_s`` 的时间窗里均匀抓 ``samples`` 帧，
        每帧读回 alpha 求 bbox 再取并集。代价：约 ``len(motions) * per_motion_s`` 秒（一次性，
        启动时跑，或者干脆只在 `selfcheck --fit` 里跑）。
        """
        idle_bbox = self._alpha_bbox_in_canvas(alpha_threshold=alpha_threshold)
        union = idle_bbox
        per_motion: dict[str, tuple[int, int, int, int] | None] = {}
        wider: list[str] = []
        names = [str(name) for name in motions if str(name)]
        # 阶段日志（永久）：fit 并集扫描要逐个动作「起动作 + 抽帧」，真机换装崩溃就发生在这一步
        # （原生 0xC0000005，无 Python traceback）。逐动作一条 DEBUG，崩溃后最后一行就是嫌疑动作。
        log.info("[pet.render] fit stage=union-scan begin（%d 个动作，%.2fs/动作）",
                 len(names), float(per_motion_s))
        scan_started = time.perf_counter()
        for name in names:
            log.debug("[pet.render] fit stage=motion begin name=%s", name)
            try:
                started = self.start_motion(name, loop=False)
            except Exception:                          # noqa: BLE001
                started = False
            if not started:
                per_motion[name] = None
                continue
            frame_union = None
            step = max(0.02, float(per_motion_s) / max(1, int(samples)))
            for _ in range(max(1, int(samples))):
                self._pump_for(step)
                box = self._alpha_bbox_in_canvas(alpha_threshold=alpha_threshold)
                if box:
                    frame_union = _union_box(frame_union, box)
            per_motion[name] = frame_union
            if frame_union and idle_bbox and (
                frame_union[0] < idle_bbox[0] or frame_union[1] < idle_bbox[1]
                or frame_union[2] > idle_bbox[2] or frame_union[3] > idle_bbox[3]
            ):
                wider.append(name)
            union = _union_box(union, frame_union)
            log.debug("[pet.render] fit stage=motion done name=%s bbox=%s", name, frame_union)

        log.info("[pet.render] fit stage=union-scan done（%d/%d 个动作，%.0f ms，撑破 idle 的=%s）",
                 len([n for n, b in per_motion.items() if b]), len(names),
                 (time.perf_counter() - scan_started) * 1000.0, wider)

        if idle_motion:
            try:
                self.start_motion(idle_motion, loop=True)
                self._pump_for(0.05)
            except Exception:                          # noqa: BLE001
                log.debug("恢复 idle 失败", exc_info=True)

        return {
            "bbox": union,
            "idle_bbox": idle_bbox,
            "motions_sampled": len([n for n, b in per_motion.items() if b]),
            "motions_total": len(names),
            "wider_than_idle": wider,
            "per_motion": per_motion,
        }

    # -- 内部 -----------------------------------------------------------
    def _pump_for(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.004)

    def _alpha_bbox_in_canvas(self, *, alpha_threshold: int = 8):
        image = self.widget.grabFramebuffer()
        if image is None or image.isNull():
            return None
        try:
            import io

            from PIL import Image
            from PySide6.QtCore import QBuffer, QIODevice

            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not image.save(buffer, "PNG"):
                return None
            raw = bytes(buffer.data())
            with Image.open(io.BytesIO(raw)) as img:
                alpha = img.convert("RGBA").getchannel("A")
                box = alpha.getbbox()
        except Exception:                              # noqa: BLE001
            log.debug("alpha bbox 失败", exc_info=True)
            return None
        if not box:
            return None
        try:
            ratio = float(self.widget.devicePixelRatioF() or 1.0)
        except Exception:                              # noqa: BLE001
            ratio = 1.0
        left, upper, right, lower = (int(round(v / ratio)) for v in box)
        width = max(1, int(self.widget.width()))
        height = max(1, int(self.widget.height()))
        left = max(0, min(left, width - 1))
        upper = max(0, min(upper, height - 1))
        right = max(left + 1, min(right, width))
        lower = max(upper + 1, min(lower, height))
        return (left, upper, right, lower)

    def set_view(self, view: ViewParams) -> None:
        if view.fps is not None:
            self._fps = int(view.fps)
            self.widget.set_fps(self._fps)
        if view.vsync is not None:
            self.widget.set_vsync(bool(view.vsync))
        if view.quality is not None:
            self._quality = str(view.quality)
            self.widget.set_render_quality(self._quality)
        if view.scale is not None:
            base_w = int(DEFAULT_WIDTH * float(view.scale))
            base_h = int(DEFAULT_HEIGHT * float(view.scale))
            self.widget.resize(max(1, base_w), max(1, base_h))
        if view.opacity is not None:
            try:
                self.widget.window().setWindowOpacity(float(view.opacity))
            except Exception:                          # noqa: BLE001
                pass

    def state(self) -> RendererState:
        try:
            fps = float(self.widget._effective_fps())
        except Exception:                              # noqa: BLE001
            fps = float(self._fps)
        return RendererState(motion=self._motion, expression=self._expression, fps=fps, draw_ms=0.0)

    # ------------------------------------------------------------------ #
    # 给自证脚本用的额外能力（不在 Renderer 协议里）
    # ------------------------------------------------------------------ #
    def snapshot(self, path: str | Path) -> Path:
        """抓一帧存 PNG（给 `selfcheck --profile` 做「真的画出来了」的硬证据）。"""
        self._pump_until(lambda: self._gl_ready(), timeout=15.0)
        image = self.widget.grabFramebuffer()
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        image.save(str(out), "PNG")
        return out

    def frames(self, count: int) -> float:
        """连续抓 ``count`` 帧，返回平均单帧耗时（毫秒）。用于 `--profile`。"""
        self._pump_until(lambda: self._gl_ready(), timeout=15.0)
        start = time.perf_counter()
        for _ in range(max(1, int(count))):
            self.widget.grabFramebuffer()
        return (time.perf_counter() - start) * 1000.0 / max(1, int(count))

    def process_events(self) -> None:
        self._app.processEvents()

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _gl_ready(self) -> bool:
        # 私有属性，唯一耦合点之一：`initializeGL()` 完成后置 True（见移植件 `initializeGL`）。
        return bool(getattr(self.widget, "_initialized_gl", False))

    def _pump_until(self, predicate, *, timeout: float) -> bool:
        deadline = time.monotonic() + float(timeout)
        while True:
            try:
                self._app.processEvents()
            except Exception:                          # noqa: BLE001
                pass
            if predicate():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
