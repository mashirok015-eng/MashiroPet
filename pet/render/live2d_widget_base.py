import ctypes
import gc
import logging
import os
import sys
import time
from PySide6.QtCore import Qt, QPoint, QElapsedTimer, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from pet_compat import interaction_trace                  # [S2 seam] 原: from process_utils import interaction_trace
from qt_gl import gl

log = logging.getLogger("pet.render.live2d")


DEFAULT_HIT_ALPHA_THRESHOLD = 8
DEFAULT_LIP_SYNC_MAX_OPEN = 0.55
HIT_STABILITY_GRACE_MS = 120
HIT_STABILITY_DISTANCE = 12
MAX_CONSECUTIVE_DRAW_FAILURES = 3
DRAW_FAILURE_LOG_INTERVAL_SECONDS = 5.0
#: task-41：换模后「连续成功绘制 N 帧」才算画面稳定、才允许 main 解除遮罩（60fps×18≈0.3s）
DRAW_STABLE_FRAMES = 18
#: task-41：过渡期抑制的硬上限（秒）。超过后不再吞错（恢复日志/熔断），由 main 门闩超限回滚。
DRAW_TRANSITION_MAX_SECONDS = 30.0


def draw_failure_should_suppress(now: float, *, in_transition: bool,
                                 until_stable: bool, deadline: float) -> bool:
    """task-41：换模过渡期是否抑制一次 draw failed（**纯函数，便于单测**）。

    - 过渡帧 / 尚未连续稳定成功：抑制（画面此刻被 main 遮罩、用户不可见）；
    - 硬上限 `deadline` 之后：**不再抑制**（必须能看见/告警/触发熔断或回滚）。
    """
    if now >= float(deadline):
        return False
    return bool(in_transition or until_stable)



def _apply_windows_swap_interval(enabled: bool) -> bool:
    if os.name != "nt":
        return False
    try:
        from OpenGL.WGL.EXT.swap_control import wglSwapIntervalEXT

        return bool(wglSwapIntervalEXT(1 if enabled else 0))
    except Exception:
        return False


class DirectRenderPipeline:
    """Default framebuffer path shared by models without extra post-processing."""

    def prepare_model(self, model):
        del model

    def ssaa_scale(self, quality_profile: str) -> int:
        del quality_profile
        return 1

    def create_framebuffer(self):
        return None


DIRECT_RENDER_PIPELINE = DirectRenderPipeline()


class _Live2DPerfProbe:
    def __init__(self):
        self.enabled = os.environ.get("BANDORI_LIVE2D_PROFILE", "").strip().lower() in {"1", "true", "yes", "on"}
        self.interval = max(1.0, self._float_env("BANDORI_LIVE2D_PROFILE_INTERVAL", 5.0))
        self._last_report = time.perf_counter()
        self._stats = {}
        self._frames = 0

    @staticmethod
    def _float_env(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    def now(self) -> float:
        return time.perf_counter() if self.enabled else 0.0

    def add(self, name: str, elapsed: float):
        if not self.enabled:
            return
        total, count, max_elapsed = self._stats.get(name, (0.0, 0, 0.0))
        self._stats[name] = (total + elapsed, count + 1, max(max_elapsed, elapsed))

    def frame(self):
        if not self.enabled:
            return
        self._frames += 1
        now = time.perf_counter()
        elapsed = now - self._last_report
        if elapsed < self.interval:
            return
        fps = self._frames / elapsed if elapsed > 0 else 0.0
        parts = [f"fps={fps:.1f}"]
        for name in sorted(self._stats):
            total, count, max_elapsed = self._stats[name]
            avg_ms = (total / count * 1000.0) if count else 0.0
            max_ms = max_elapsed * 1000.0
            parts.append(f"{name}=avg:{avg_ms:.2f}ms max:{max_ms:.2f}ms n:{count}")
        print("[Live2DPerf] " + " | ".join(parts), file=sys.stderr, flush=True)
        self._stats.clear()
        self._frames = 0
        self._last_report = now


class Live2DWidgetBase(QOpenGLWidget):
    model_loaded = Signal()
    input_region_ready = Signal(object)

    @staticmethod
    def configure_default_surface_format(vsync: bool | None = None):
        from live2d_surface_format import configure_live2d_surface_format

        configure_live2d_surface_format(vsync)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = None
        self._live2d = None
        self._model_path = ""
        self._pending_model = ""
        self._quality_profile = "balanced"
        self._ssaa_fbo = None
        self._render_pipeline = DIRECT_RENDER_PIPELINE
        self._renderer_target_size = None
        self._model_logical_size = None
        self._system_scale = 1.0
        
        self._dragging = False
        self._system_move_active = False
        self._drag_moved = False
        self._pressed_on_model = False
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._drag_origin_x = 0
        self._drag_origin_y = 0
        self._pointer_position_provider = None
        self._surface_origin_provider = None
        self._window_drag_callback = None
        self._window_drag_start_callback = None
        self._window_drag_end_callback = None
        self._click_callback = None
        self._double_click_callback = None
        self._right_click_callback = None
        self._right_press_handled = False
        self._suppress_next_context_menu = False
        self._drag_locked = False
        self._initialized_gl = False
        self._head_tracking_enabled = True
        self._gaze_target = None
        self._external_pointer_sample = None
        self._last_local_pointer = None
        self._last_local_pointer_at = 0.0
        self._last_head_global = None
        self._neutral_head_started_at = 0.0
        self._neutral_head_origin = None
        
        self._fps = 120
        self._vsync = True
        self._static_render = False
        self._static_render_done = False
        self._consecutive_draw_failures = 0
        self._render_failure_suspended = False
        self._last_draw_failure_log_at = 0.0
        #: task-41：换模后的「显示稳定」门闩状态 ——
        #: 连续成功绘制 DRAW_STABLE_FRAMES 帧才算稳定（main 用 `is_display_stable()` 决定解除遮罩）；
        #: 稳定前 draw failed 只计数+抑制（画面不可见），并有 DRAW_TRANSITION_MAX_SECONDS 硬上限。
        self._model_transition = False
        self._model_transition_frames = 0
        self._consecutive_draw_successes = 0
        self._draw_failures_total = 0
        self._suppress_draw_failures_until_stable = False
        self._draw_failure_suppress_deadline = 0.0
        self._suppressed_draw_failures = 0
        #: task-38 兼容字段（旧探针/日志读取）；新逻辑用 `_draw_failure_suppress_deadline`
        self._draw_failure_suppress_until = 0.0
        self._compact_memory_after_frame = False
        self._clear_color = (0.0, 0.0, 0.0, 0.0)
        self._lip_sync_level = 0.0
        self._lip_sync_target = 0.0
        self._lip_sync_form = 0.0
        self._lip_sync_form_target = 0.0
        self._lip_sync_last_ms = -1000
        self._hit_alpha_threshold = DEFAULT_HIT_ALPHA_THRESHOLD
        self._lip_sync_max_open = DEFAULT_LIP_SYNC_MAX_OPEN
        self._last_confirmed_hit_ms = -1000
        self._last_confirmed_hit_pos = None
        #: task-38：最近一次模型加载失败原因（`_load_model_internal` 内部捕获后写在这里）。
        #: `Live2DRenderer.load_model()` 靠它**立即**返回失败，而不是空等 30s（真机换装崩溃诱因）。
        self._last_model_load_error = ""
        
        self._hit_clock = QElapsedTimer()
        self._hit_clock.start()
        self._custom_hit_areas = None
        self._perf_probe = _Live2DPerfProbe()
        
        self._render_timer = QTimer(self)
        self._render_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._render_timer.timeout.connect(self.update)
        
        self._cache_w = 1
        self._cache_h = 1
        self._cache_w_half = 0.5
        self._cache_h_half = 0.5
        self._cache_global_x = 0
        self._cache_global_y = 0
        self._last_cursor_x = -1
        self._last_cursor_y = -1
        self._head_track_min_delta_sq = 16
        self._input_region_sampling_enabled = False
        self._input_region_pbos = []
        self._input_region_fences = []
        self._input_region_pbo_index = 0
        self._input_region_pbo_ready = 0
        self._input_region_pbo_size = 0
        self._input_region_last_sample_at = 0.0
        self._input_region_last_hash = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAutoFillBackground(False)
        self.setMouseTracking(True)

    # --------------------------------------------------------------------------
    # Subclass hook for model-format-specific rendering
    # --------------------------------------------------------------------------

    def _render_pipeline_for_model(self, model):
        del model
        return DIRECT_RENDER_PIPELINE

    def _render_ssaa_scale(self) -> int:
        if not self._model:
            return 1
        return self._render_pipeline.ssaa_scale(self._quality_profile)

    def _sync_renderer_target_size(self, *, force: bool = False):
        model = self._model
        if not model or self._render_pipeline is DIRECT_RENDER_PIPELINE:
            self._renderer_target_size = None
            return
        scale = self._render_ssaa_scale()
        target_size = (
            max(1, int(self._cache_w * self._system_scale) * scale),
            max(1, int(self._cache_h * self._system_scale) * scale),
        )
        if force or target_size != self._renderer_target_size:
            model.ResizeRenderer(*target_size)
            self._renderer_target_size = target_size

    def _sync_model_logical_size(self, *, force: bool = False) -> bool:
        model = self._model
        if not model:
            self._model_logical_size = None
            return False
        logical_size = (max(1, int(self._cache_w)), max(1, int(self._cache_h)))
        if not force and logical_size == self._model_logical_size:
            return False
        model.Resize(*logical_size)
        self._model_logical_size = logical_size
        self._update_custom_hit_area_projection()
        return True

    # --------------------------------------------------------------------------
    # Base and public interface
    # --------------------------------------------------------------------------

    @property
    def model(self):
        return self._model

    @property
    def model_path(self):
        return self._model_path

    def _safe_make_current(self):
        from PySide6.QtGui import QOpenGLContext

        if QOpenGLContext.currentContext() != self.context():
            self.makeCurrent()

    def set_fps(self, fps: int):
        self._fps = max(10, min(fps, 240))
        self._update_render_timer()

    def set_vsync(self, enabled: bool):
        self._vsync = bool(enabled)
        if not self._initialized_gl:
            return
        if os.name == "nt":
            self._safe_make_current()
            _apply_windows_swap_interval(self._vsync)
        self._update_render_timer()
        if not self._static_render:
            self.update()

    def set_render_quality(self, profile: str):
        from live2d_quality import normalize_live2d_quality
        from platform_patch import set_live2d_texture_quality
        profile = normalize_live2d_quality(profile)
        if profile == self._quality_profile:
            return
        self._quality_profile = profile
        set_live2d_texture_quality(profile)
        if self._model:
            self._safe_make_current()
            self._model.ApplyTextureQuality(profile)
            if self._render_ssaa_scale() <= 1 and self._ssaa_fbo is not None:
                self._ssaa_fbo.dispose()
            self._sync_renderer_target_size(force=True)
            self._reset_render_failure_state()
            self._update_render_timer()
            self.update()

    def set_static_render(self, enabled: bool):
        self._static_render = enabled
        self._static_render_done = False
        self._update_render_timer()
        self.update()

    def set_clear_color(self, r: float, g: float, b: float, a: float):
        self._clear_color = (r, g, b, a)
        self._static_render_done = False
        self.update()

    def set_lip_sync_pose(self, level: float, form: float = 0.0):
        self._lip_sync_target = max(0.0, min(float(level), self._lip_sync_max_open))
        self._lip_sync_form_target = max(-1.0, min(float(form), 1.0))
        self._lip_sync_last_ms = self._hit_clock.elapsed() if self._hit_clock.isValid() else 0
        self._update_render_timer()
        self.update()

    def set_hit_alpha_threshold(self, threshold: int):
        self._hit_alpha_threshold = max(0, min(int(threshold), 255))
        self._reset_hit_stability()

    def set_lip_sync_max_open(self, value: float):
        self._lip_sync_max_open = max(0.0, min(float(value), 1.0))
        self._lip_sync_target = max(0.0, min(self._lip_sync_target, self._lip_sync_max_open))

    def set_live2d_module(self, module):
        self._live2d = module

    def dispose(self):
        self._compact_memory_after_frame = False
        if self._initialized_gl:
            self._initialized_gl = False
            self._safe_make_current()
            self._dispose_input_region_sampler()
            if self._ssaa_fbo is not None:
                self._ssaa_fbo.dispose()
            self._dispose_model_renderer()
        if self._custom_hit_areas is not None:
            self._custom_hit_areas.dispose()
            self._custom_hit_areas = None

    def release_model(self):
        """Release model CPU/GPU state while keeping the widget reusable."""

        self._render_timer.stop()
        self._compact_memory_after_frame = False
        if self._initialized_gl:
            self._safe_make_current()
        self._dispose_model_renderer()
        self._input_region_last_hash = None
        if self._live2d is not None:
            try:
                self._live2d.dispose()
            except Exception:
                pass
        self._model_path = ""
        self._pending_model = ""
        if self._custom_hit_areas is not None:
            self._custom_hit_areas.clear()
        try:
            from zst_model_archive import clear_virtual_byte_cache

            clear_virtual_byte_cache()
        except Exception:
            pass
        self._reset_render_failure_state()

    def _dispose_model_renderer(self):
        model = self._model
        self._model = None
        self._render_pipeline = DIRECT_RENDER_PIPELINE
        self._renderer_target_size = None
        self._model_logical_size = None
        self._compact_memory_after_frame = False
        if self._ssaa_fbo is not None:
            self._ssaa_fbo.dispose()
            self._ssaa_fbo = None
        if model is None:
            return
        dispose = getattr(model, "_dispose_renderer", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass

    def closeEvent(self, event):
        self.dispose()
        super().closeEvent(event)

    def set_window_drag_callback(self, cb):
        self._window_drag_callback = cb

    def set_pointer_position_provider(self, cb):
        self._pointer_position_provider = cb

    def set_surface_origin_provider(self, cb):
        self._surface_origin_provider = cb

    def set_input_region_sampling_enabled(self, enabled: bool):
        self._input_region_sampling_enabled = bool(enabled)
        if not enabled and self._initialized_gl:
            self._safe_make_current()
            self._dispose_input_region_sampler()

    def set_pointer_sample(self, sample):
        self._external_pointer_sample = sample
        self._neutral_head_started_at = 0.0
        self._neutral_head_origin = None
        self._sync_timer_type()

    def set_window_drag_lifecycle_callbacks(self, start_cb, end_cb):
        self._window_drag_start_callback = start_cb
        self._window_drag_end_callback = end_cb

    def set_click_callback(self, cb):
        self._click_callback = cb

    def set_double_click_callback(self, cb):
        self._double_click_callback = cb

    def set_right_click_callback(self, cb):
        self._right_click_callback = cb

    def set_drag_locked(self, locked: bool):
        self._finish_window_drag()
        self._drag_locked = locked
        self._drag_moved = False
        self._pressed_on_model = False

    def _finish_window_drag(self):
        was_dragging = self._dragging or self._system_move_active
        self._dragging = False
        self._system_move_active = False
        if was_dragging and self._window_drag_end_callback:
            self._window_drag_end_callback()

    def _event_global_position(self, event):
        provider = self._pointer_position_provider
        if provider is not None:
            try:
                return provider(event.position().toPoint())
            except Exception:
                pass
        return event.globalPosition()

    def set_head_tracking_enabled(self, enabled: bool):
        self._head_tracking_enabled = bool(enabled)
        if not self._head_tracking_enabled:
            self._last_cursor_x = -1
            self._last_cursor_y = -1
        self._sync_timer_type()

    def set_gaze_target(self, global_x: float, global_y: float):
        self._gaze_target = (global_x, global_y)
        self._sync_timer_type()

    def clear_gaze_target(self):
        self._gaze_target = None
        self._sync_timer_type()

    def set_model_path(self, model_json_path: str):
        self._pending_model = model_json_path
        self._static_render_done = False
        self._reset_hit_stability()
        if self._initialized_gl:
            self._load_model_internal(model_json_path)
            self.update()

    # --------------------------------------------------------------------------
    # Model loading
    # --------------------------------------------------------------------------

    def _recycle_live2d_runtime(self) -> bool:
        """task-42：换模时**重建整个 LuaJIT state**，隔离旧模型的全部引擎残留。

        为什么必须重建：`live2d-v2-lua` 是「一个进程一个 Lua state」的移植件，大量状态是
        模块级/全局的——`IDrawData.totalMinOrder/totalMaxOrder`（只合并不 reset，实测
        300→290 后切回 318 仍 290）、PlatformManager 单例里的旧资源流、`Id.instances`
        （本 App 从不调 `Live2D.dispose`）、各模块 upvalue 与静态缓存。换模只 dispose
        renderer 时，这些状态会跨模型存活；真机表现为换装后数分钟内**偶发 1 帧**
        `pivot_manager`/`ut_interpolate` 类型混乱错误（frame 级自愈 = 用户看到的「闪一下」）。

        重建顺序安全前提：调用方必须先 `_dispose_model_renderer()`（丢掉所有 Lua 模型/
        draw opts 表），且 `Live2DRenderer.load_model()` 已清掉 `_lua_param_codec_cache`
        （Python 侧持有的 Lua 函数/表句柄），否则会 use-after-free。
        """
        dispose = getattr(self._live2d, "dispose", None)
        if not callable(dispose):
            return False
        try:
            dispose()
        except Exception:                              # noqa: BLE001
            log.warning("重建 Lua 引擎状态失败（继续复用旧 state）", exc_info=True)
            return False
        # 立即回收旧 LuaRuntime（CPython 引用计数到 0 才会真正释放 lua_State），
        # 避免新旧两个 state 同时持有 GL/内存资源。
        gc.collect()
        self._live2d_state_used = False
        log.info("换装：已重建 Lua 引擎状态（隔离旧模型残留：静态 draw order/资源流/Id 缓存/upvalue）")
        return True

    def _draw_model_with_single_retry(self, clear_fn) -> bool:
        """task-42：单帧 draw 失败 → 清屏后**同帧重试一次**；返回是否靠重试恢复。

        背景：引擎偶发**单帧**类型混乱错误（`pivot_manager`/`ut_interpolate` 等，下一帧
        立即自愈）。这一帧画布已 clear、模型画到一半，若直接放弃就是用户看到的「闪一下」。
        重试成功 → 画面完整（仍计数+限频日志，**不吞错**）；重试再失败 → 异常原样抛给
        `paintGL` 的常规失败处理（计数/抑制/熔断）。
        """
        try:
            self._model.Draw()
            return False
        except Exception as first_exc:                 # noqa: BLE001
            self._draw_retry_attempts = int(getattr(self, "_draw_retry_attempts", 0)) + 1
            clear_fn()
            self._model.Draw()
            self._draw_retry_recoveries = int(
                getattr(self, "_draw_retry_recoveries", 0)) + 1
            now = time.monotonic()
            if now - float(getattr(self, "_draw_retry_last_log_at", 0.0)) >= DRAW_FAILURE_LOG_INTERVAL_SECONDS:
                self._draw_retry_last_log_at = now
                print(
                    "Live2D draw failed 已同帧重试恢复（引擎单帧错误，画面不闪）：%s"
                    % (first_exc,),
                    file=sys.stderr,
                )
            return True

    def _load_model_internal(self, model_json_path: str):
        from lua_hit_area_projection import LuaCustomHitAreaState
        from platform_patch import set_live2d_texture_quality
        from zst_model_archive import clear_virtual_byte_cache, is_virtual_path, prefetch_virtual_model_resources
        if not model_json_path or not self._live2d:
            return
        # 阶段日志（永久）：换装原生崩溃（0xC0000005）没有 Python traceback，只能靠 stage 定位
        # 崩在「路径校验 / 卸旧模型 / 重建 LuaJIT state / LAppModel / model.json 解析 / 管线」哪一段。
        load_started = time.perf_counter()
        log.info("[pet.render] load stage=begin path=%s", model_json_path)

        def _stage(name: str) -> None:
            log.info("[pet.render] load stage=%s（+%.0f ms）", name,
                     (time.perf_counter() - load_started) * 1000.0)

        self._safe_make_current()
        self._last_model_load_error = ""
        # task-38：**先校验路径再卸载旧模型** —— junction/越权/不存在路径在旧模型还在时就被
        # 拒绝，换装失败不丢当前画面（bridge 仍会做回滚，这里是双保险，真机不闪黑/不花屏）。
        try:
            try:
                from live2d_lua_adapter_base import _safe_model_file_path
            except ImportError:                        # 正常包路径（自证/非引擎 sys.path）
                from pet.render.live2d_lua_adapter_base import _safe_model_file_path
            _safe_model_file_path(model_json_path)
        except Exception as exc:                        # noqa: BLE001
            self._last_model_load_error = str(exc) or type(exc).__name__
            log.warning("[pet.render] load stage=path-check failed：%s", exc)
            print(f"Failed to load model: {exc}", file=sys.stderr)
            return
        _stage("path-ok")
        # task-38：换模型期间**暂停绘制定时器**。旧模型已 dispose、新模型还没 load 完时若有帧插进来，
        # 会画出「一角贴图」甚至让 Lua 的 model_context/pivot 缓存半初始化（真机 10:52 花屏）。
        try:
            self._render_timer.stop()
        except Exception:                              # noqa: BLE001
            pass
        try:
            if self._custom_hit_areas is None:
                self._custom_hit_areas = LuaCustomHitAreaState()
            if is_virtual_path(model_json_path):
                clear_virtual_byte_cache()
                prefetch_virtual_model_resources(model_json_path)
                
            set_live2d_texture_quality(self._quality_profile)
            
            had_model = self._model is not None
            self._dispose_model_renderer()
            _stage("old-model-disposed")
            # task-42：换模（曾经载入过模型）时重建整个 LuaJIT state，彻底隔离旧模型残留。
            # 首次加载不需要（state 本来就是新的），避免多付一次重建开销。
            if had_model or bool(getattr(self, "_live2d_state_used", False)):
                self._recycle_live2d_runtime()
                _stage("lua-state-recycled")
            # task-41：更彻底清理 Lua 引擎状态 —— 旧 LAppModel/model_context/interpolate/
            # drawable/paramPivotTable 的 Lua 引用必须真正回收，连续两次 full GC 再建新模型。
            self._compact_live2d_memory()
            self._compact_live2d_memory()
            _stage("lua-gc")
            self._model = self._live2d.LAppModel()
            _stage("lapp-model")
            self._live2d_state_used = True
            if is_virtual_path(model_json_path):
                try:
                    self._model.LoadModelJson(model_json_path)
                finally:
                    clear_virtual_byte_cache()
            else:
                self._model.LoadModelJson(model_json_path)
            _stage("model-json")
            self._render_pipeline = self._render_pipeline_for_model(self._model)
            self._render_pipeline.prepare_model(self._model)
            _stage("pipeline")
            if self._render_ssaa_scale() <= 1 and self._ssaa_fbo is not None:
                self._ssaa_fbo.dispose()
            self._custom_hit_areas.set_scene_areas(self._prepare_custom_hit_areas(self._model))
            self._sync_model_logical_size(force=True)
            self._sync_renderer_target_size(force=True)
            self._apply_physical_viewport(self._cache_w, self._cache_h)
            
            self._model_path = model_json_path
            # MOC3 uploads textures lazily on the first draw. Run one full Lua
            # collection immediately afterwards so decoded texture buffers and
            # the previous renderer do not linger until an arbitrary GC cycle.
            self._compact_memory_after_frame = True
            self._reset_render_failure_state()
            # task-41：进入「换模稳定门闩」——连续成功绘制 DRAW_STABLE_FRAMES 帧才解除遮罩。
            self.begin_model_transition()
            self.model_loaded.emit()
            _stage("done")
        except Exception as e:
            # task-38：把失败原因留给 `Live2DRenderer.load_model()` 立刻上报（不再空等 30s）。
            self._last_model_load_error = str(e) or type(e).__name__
            self._model_transition = False
            log.warning("[pet.render] load stage=failed（%s）：%s", type(e).__name__, e)
            print(f"Failed to load model: {e}", file=sys.stderr)
            self._dispose_model_renderer()
            self._compact_live2d_memory()
            self._model_path = ""
            self._compact_memory_after_frame = False
            if self._custom_hit_areas is not None:
                self._custom_hit_areas.clear()
        finally:
            self._update_render_timer()
            if self._pending_model == model_json_path:
                self._pending_model = ""

    def _prepare_custom_hit_areas(self, model):
        areas = model.modelSetting.getCustomHitAreas()
        if not isinstance(areas, dict):
            return ()

        prepared = []
        for name, x_range in areas.items():
            if not name.endswith("_x") or not isinstance(x_range, list) or len(x_range) != 2:
                continue
            y_range = areas.get(f"{name[:-2]}_y")
            if not isinstance(y_range, list) or len(y_range) != 2:
                continue
            x0, x1, y0, y1 = float(x_range[0]), float(x_range[1]), float(y_range[0]), float(y_range[1])
            area_name = name[:-2].strip().lower()
            prepared.append((area_name, min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)))

        priority = {"head": 0, "face": 0, "body": 10}
        prepared.sort(key=lambda item: (priority.get(item[0], 5), item[0]))
        return tuple(prepared)

    def _update_custom_hit_area_projection(self):
        model = self._model
        if not model or self._custom_hit_areas is None or not self._custom_hit_areas.has_scene_areas():
            if self._custom_hit_areas is not None:
                self._custom_hit_areas.clear_projected()
            return
        matrix = model.matrixManager
        if not self._custom_hit_areas.project(
            matrix.screenToScene(0.0, 0.0),
            matrix.screenToScene(float(self._cache_w), 0.0),
            matrix.screenToScene(0.0, float(self._cache_h)),
            self._cache_w,
            self._cache_h,
        ):
            self._custom_hit_areas.clear_projected()

    # --------------------------------------------------------------------------
    # Render timer
    # --------------------------------------------------------------------------

    def _effective_fps(self) -> int:
        fps = max(10, min(int(self._fps), 240))
        if not self._vsync:
            return fps
        try:
            screen = self.screen()
            refresh_rate = float(screen.refreshRate()) if screen is not None else 0.0
        except (AttributeError, RuntimeError, TypeError, ValueError):
            refresh_rate = 0.0
        # A timer faster than the display cannot produce additional visible
        # frames when VSync is active; it only adds event-loop and GL work.
        if 24.0 <= refresh_rate <= 360.0:
            fps = min(fps, max(24, round(refresh_rate)))
        return fps

    def _frame_interval_ms(self) -> int:
        return max(1, round(1000 / self._effective_fps()))

    def _sync_timer_type(self):
        timer_type = (
            Qt.TimerType.PreciseTimer
            if (
                self._fps > 75
                or self._lip_sync_level > 0.01
                or self._lip_sync_target > 0.01
                or self._head_tracking_enabled
                or self._gaze_target is not None
            )
            else Qt.TimerType.CoarseTimer
        )
        if self._render_timer.timerType() != timer_type:
            self._render_timer.setTimerType(timer_type)

    def _update_render_timer(self):
        if (
            not self._initialized_gl
            or self._static_render
            or not self._model
            or not self.isVisible()
            or self._render_failure_suspended
        ):
            self._render_timer.stop()
            return
        self._sync_timer_type()
        self._render_timer.start(self._frame_interval_ms())

    def _reset_render_failure_state(self):
        self._consecutive_draw_failures = 0
        self._render_failure_suspended = False

    # ------------------------------------------------------------------ #
    # task-41：换模「显示稳定」门闩（main 用连续成功帧决定解除遮罩）
    # ------------------------------------------------------------------ #
    def begin_model_transition(self) -> None:
        """新模型加载成功/换模开始时调用：重置「稳定门闩」并开启**有上限**的过渡抑制。

        - 从这一刻起，draw failed 只计数+抑制（画面被 main 遮罩），直到连续成功
          `DRAW_STABLE_FRAMES` 帧后才解除抑制；
        - 抑制有硬上限 `DRAW_TRANSITION_MAX_SECONDS`：超时后不再吞错（日志/熔断恢复），
          main 门闩同样超时会回滚旧模型。
        """
        self._model_transition = True
        self._model_transition_frames = 0
        self._consecutive_draw_successes = 0
        self._draw_failures_total = 0
        self._suppressed_draw_failures = 0
        self._suppress_draw_failures_until_stable = True
        self._draw_failure_suppress_deadline = time.monotonic() + DRAW_TRANSITION_MAX_SECONDS
        self._draw_failure_suppress_until = self._draw_failure_suppress_deadline
        self._consecutive_draw_failures = 0
        self._render_failure_suspended = False

    def is_display_stable(self, frames: int | None = None) -> bool:
        """task-41：是否已连续成功绘制足够帧（main 据此解除遮罩/恢复显示）。"""
        need = int(frames if frames is not None else DRAW_STABLE_FRAMES)
        return (not self._suppress_draw_failures_until_stable) and \
            int(getattr(self, "_consecutive_draw_successes", 0)) >= need

    def draw_transition_stats(self) -> dict[str, int | bool]:
        """诊断用：过渡期抑制 + 单帧重试统计（自证/日志）。"""
        return {
            "stable": bool(not self._suppress_draw_failures_until_stable),
            "consecutive_successes": int(self._consecutive_draw_successes),
            "failures_total": int(self._draw_failures_total),
            "suppressed": int(self._suppressed_draw_failures),
            "retry_attempts": int(getattr(self, "_draw_retry_attempts", 0)),
            "retry_recoveries": int(getattr(self, "_draw_retry_recoveries", 0)),
        }

    def showEvent(self, event):
        super().showEvent(event)
        self._reset_render_failure_state()
        self._update_render_timer()

    def hideEvent(self, event):
        self._render_timer.stop()
        super().hideEvent(event)

    # --------------------------------------------------------------------------
    # Events
    # --------------------------------------------------------------------------

    def moveEvent(self, event):
        self._update_global_pos_cache()
        super().moveEvent(event)

    def resizeEvent(self, event):
        size = event.size()
        self._cache_w, self._cache_h = size.width(), size.height()
        self._cache_w_half = self._cache_w * 0.5
        self._cache_h_half = self._cache_h * 0.5
        super().resizeEvent(event)

    def _update_global_pos_cache(self) -> bool:
        global_pos = None
        if self._surface_origin_provider is not None:
            try:
                global_pos = self._surface_origin_provider()
            except Exception:
                global_pos = None
        if global_pos is None:
            global_pos = self.mapToGlobal(QPoint(0, 0))
        x, y = global_pos.x(), global_pos.y()
        moved = x != self._cache_global_x or y != self._cache_global_y
        self._cache_global_x, self._cache_global_y = x, y
        return moved

    # D-039：命中判定一律用 event.position()（**widget 局部坐标 == canvas 坐标**）。
    # 原移植件用 event.scenePosition()（相对**顶层窗口**）——源码里 widget==window 时才等价；
    # D-030 把 widget 变成子控件并做负偏移摆放后不再等价 → 拖动/单击/双击全部失灵。
    # 拖动增量仍然用 global 坐标（_event_global_position），不受影响。
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            pos = event.position()
            gpos = self._event_global_position(event)
            interaction_trace(
                "live2d",
                "right_press",
                x=round(pos.x(), 2),
                y=round(pos.y(), 2),
                gx=round(gpos.x(), 2),
                gy=round(gpos.y(), 2),
            )
            self._right_press_handled = self._emit_right_click(pos.x(), pos.y(), gpos.x(), gpos.y())
            interaction_trace(
                "live2d",
                "right_press_result",
                handled=self._right_press_handled,
            )
            if self._right_press_handled:
                self._suppress_next_context_menu = True
                event.accept()
                return
            return super().mousePressEvent(event)

        if (
            sys.platform == "darwin"
            and event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            pos = event.position()
            gpos = self._event_global_position(event)
            if self._emit_right_click(pos.x(), pos.y(), gpos.x(), gpos.y()):
                self._suppress_next_context_menu = True
                event.accept()
                return

        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
            
        pos = event.position()
        self._pressed_on_model = self._is_model_hit_at(pos.x(), pos.y())
        if self._pressed_on_model:
            event.accept()
        if self._drag_locked:
            return
            
        if self._pressed_on_model:
            self._dragging = True
            self._drag_moved = False
            gpos = self._event_global_position(event)
            self._drag_start_x = self._drag_origin_x = gpos.x()
            self._drag_start_y = self._drag_origin_y = gpos.y()
            if self._window_drag_start_callback:
                if self._window_drag_start_callback():
                    self._dragging = False
                    self._system_move_active = True
                    self._drag_moved = True
                    self._pressed_on_model = False

    def mouseReleaseEvent(self, event):
        pos = event.position()
        x, y = pos.x(), pos.y()

        if event.button() == Qt.MouseButton.RightButton:
            if self._right_press_handled:
                self._right_press_handled = False
                event.accept()
                return
            if self._right_click_callback and self._is_model_hit_at(x, y):
                gpos = self._event_global_position(event)
                self._right_click_callback(int(gpos.x()), int(gpos.y()))
                event.accept()
            return

        should_click = False
        if event.button() == Qt.MouseButton.LeftButton:
            should_click = (
                self._pressed_on_model
                and not self._drag_moved
                and self._click_callback
            )
            self._pressed_on_model = False

        self._finish_window_drag()
        if should_click:
            self._click_callback(x, y, self.hit_area_name_at(x, y))
            event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        pos = event.position()
        x, y = pos.x(), pos.y()
        if self._double_click_callback and self._is_model_hit_at(x, y):
            self._pressed_on_model = False
            self._finish_window_drag()
            self._drag_moved = False
            self._double_click_callback(x, y, self.hit_area_name_at(x, y))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if self._suppress_next_context_menu:
            self._suppress_next_context_menu = False
            interaction_trace("live2d", "context_suppressed")
            event.accept()
            return
        pos = event.pos()
        if self._pointer_position_provider is not None:
            try:
                gpos = self._pointer_position_provider(pos)
            except Exception:
                gpos = event.globalPos()
        else:
            gpos = event.globalPos()
        handled = self._emit_right_click(pos.x(), pos.y(), gpos.x(), gpos.y())
        interaction_trace(
            "live2d",
            "context_menu",
            handled=handled,
            x=pos.x(),
            y=pos.y(),
            gx=gpos.x(),
            gy=gpos.y(),
        )
        if handled:
            event.accept()
            return
        super().contextMenuEvent(event)

    def mouseMoveEvent(self, event):
        local_pos = event.position()
        self._last_local_pointer = (float(local_pos.x()), float(local_pos.y()))
        self._last_local_pointer_at = time.monotonic()
        if self._drag_locked or not (self._dragging and self._window_drag_callback):
            return
            
        gpos = self._event_global_position(event)
        if not self._drag_moved:
            total_dx = gpos.x() - self._drag_origin_x
            total_dy = gpos.y() - self._drag_origin_y
            if total_dx * total_dx + total_dy * total_dy < 16:
                return
            self._drag_moved = True
            
        dx = round(gpos.x() - self._drag_start_x)
        dy = round(gpos.y() - self._drag_start_y)
        self._drag_start_x = gpos.x()
        self._drag_start_y = gpos.y()
        if dx != 0 or dy != 0:
            self._window_drag_callback(dx, dy)

    def _track_head_at_global(self, gx: float, gy: float):
        t0 = self._perf_probe.now()
        if self._dragging or not self._model:
            return
            
        widget_moved = self._update_global_pos_cache()
        cursor_dx = gx - self._last_cursor_x
        cursor_dy = gy - self._last_cursor_y
        
        if not widget_moved and (cursor_dx * cursor_dx + cursor_dy * cursor_dy < self._head_track_min_delta_sq):
            return
            
        self._last_cursor_x, self._last_cursor_y = gx, gy
        self._last_head_global = (float(gx), float(gy))
        self._neutral_head_started_at = 0.0
        self._neutral_head_origin = None

        cx = self._cache_global_x + self._cache_w_half
        cy = self._cache_global_y + self._cache_h_half
        dx, dy = gx - cx, gy - cy
        dist_sq = dx * dx + dy * dy
        if dist_sq <= 0:
            return

        max_dist = 600.0
        max_dist_sq = max_dist * max_dist
        if dist_sq <= max_dist_sq:
            local_x, local_y = gx - self._cache_global_x, gy - self._cache_global_y
        else:
            factor = max_dist / (dist_sq ** 0.5)
            local_x = self._cache_w_half + dx * factor
            local_y = self._cache_h_half + dy * factor
            
        self._model.Drag(local_x, local_y)
        self._perf_probe.add("head_track", self._perf_probe.now() - t0)

    def _track_current_head_target(self):
        if self._gaze_target is not None:
            self._track_head_at_global(*self._gaze_target)
            return
        if not self._head_tracking_enabled:
            return
        if str(QGuiApplication.platformName() or "").lower().startswith("wayland"):
            now_us = time.monotonic_ns() // 1000
            sample = self._external_pointer_sample
            if sample is not None:
                age_us = now_us - int(getattr(sample, "monotonic_us", 0) or 0)
                if age_us < 0 or age_us <= 250_000:
                    self._track_head_at_global(float(sample.x), float(sample.y))
                    return
            if (
                self._last_local_pointer is not None
                and time.monotonic() - self._last_local_pointer_at <= 0.25
            ):
                self._update_global_pos_cache()
                self._track_head_at_global(
                    self._cache_global_x + self._last_local_pointer[0],
                    self._cache_global_y + self._last_local_pointer[1],
                )
                return
            self._track_head_to_neutral()
            return
        pos = QCursor.pos()
        self._track_head_at_global(pos.x(), pos.y())

    def _track_head_to_neutral(self):
        if not self._model:
            return
        self._update_global_pos_cache()
        target = (
            self._cache_global_x + self._cache_w_half,
            self._cache_global_y + self._cache_h_half,
        )
        now = time.monotonic()
        if self._neutral_head_started_at <= 0.0:
            self._neutral_head_started_at = now
            self._neutral_head_origin = self._last_head_global or target
        factor = max(0.0, min(1.0, (now - self._neutral_head_started_at) / 0.3))
        origin = self._neutral_head_origin or target
        gx = origin[0] + (target[0] - origin[0]) * factor
        gy = origin[1] + (target[1] - origin[1]) * factor
        started_at = self._neutral_head_started_at
        neutral_origin = self._neutral_head_origin
        self._last_cursor_x = -1
        self._last_cursor_y = -1
        self._track_head_at_global(gx, gy)
        if factor < 1.0:
            self._neutral_head_started_at = started_at
            self._neutral_head_origin = neutral_origin

    # --------------------------------------------------------------------------
    # OpenGL
    # --------------------------------------------------------------------------

    def initializeGL(self):
        from gpu_acceleration import log_opengl_renderer_once

        try:
            if self._live2d:
                self._live2d.glInit()
            gl.glDisable(gl.GL_DEPTH_TEST)
            gl.glDisable(gl.GL_DITHER)
            log_opengl_renderer_once(gl)

            self._system_scale = self._current_device_pixel_ratio()
            self._initialized_gl = True
            self._reset_render_failure_state()
            self._cache_w, self._cache_h = self.width(), self.height()
            self._cache_w_half, self._cache_h_half = self._cache_w * 0.5, self._cache_h * 0.5
            self._update_global_pos_cache()

            if self._pending_model:
                self._load_model_internal(self._pending_model)

            self._update_render_timer()
            self.update()
        except Exception as exc:
            import traceback

            print(f"Live2D OpenGL initialization failed: {exc}", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            self._initialized_gl = False
            self._update_render_timer()

    def resizeGL(self, w: int, h: int):
        self._system_scale = self._current_device_pixel_ratio()
        self._cache_w, self._cache_h = w, h
        self._cache_w_half, self._cache_h_half = w * 0.5, h * 0.5
        self._reset_hit_stability()
        if self._model:
            self._sync_model_logical_size()
            self._sync_renderer_target_size()
        self._apply_physical_viewport(w, h)

    def refresh_screen_scale(self):
        scale = self._current_device_pixel_ratio()
        if abs(scale - (self._system_scale or 1.0)) < 0.001:
            # The new screen may have the same DPR but a different refresh
            # rate, which still changes the optimal VSync render interval.
            update_render_timer = getattr(self, "_update_render_timer", None)
            if update_render_timer is not None:
                update_render_timer()
            return
        self._system_scale = scale
        self._reset_hit_stability()
        if not self._initialized_gl:
            return
        self._safe_make_current()
        if self._model:
            # Moving between screens changes only the physical render target.
            # Reapplying the unchanged logical size can accumulate transforms in
            # some Live2D runtimes when Qt reports several DPI transitions.
            self._sync_renderer_target_size()
        self._apply_physical_viewport(self._cache_w, self._cache_h)
        update_render_timer = getattr(self, "_update_render_timer", None)
        if update_render_timer is not None:
            update_render_timer()
        self.update()

    def _apply_physical_viewport(self, w: int, h: int):
        gl.glViewport(0, 0, int(w * self._system_scale), int(h * self._system_scale))

    def _current_device_pixel_ratio(self) -> float:
        # This is the DPR of the actual QOpenGLWidget backing store. During a
        # cross-screen transition it is more authoritative than looking up a
        # screen from the window geometry.
        try:
            widget_scale = float(self.devicePixelRatioF())
            if widget_scale > 0:
                return max(1.0, widget_scale)
        except Exception:
            pass
        screen = None
        try:
            handle = self.window().windowHandle() if self.window() is not None else None
            screen = handle.screen() if handle is not None else None
        except Exception:
            screen = None
        if screen is None:
            try:
                screen = QGuiApplication.screenAt(self.mapToGlobal(self.rect().center()))
            except Exception:
                screen = None
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        try:
            return max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0
        except Exception:
            return 1.0

    def paintGL(self):
        if (
            self._render_failure_suspended
            or (self._static_render and self._static_render_done)
            or not self._live2d
            or not self._model
        ):
            return

        self._track_current_head_target()

        t0 = self._perf_probe.now()
        draw_start = 0.0
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.defaultFramebufferObject())
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendEquationSeparate(gl.GL_FUNC_ADD, gl.GL_FUNC_ADD)

        target_w = max(1, int(self._cache_w * self._system_scale))
        target_h = max(1, int(self._cache_h * self._system_scale))
        gl.glViewport(0, 0, target_w, target_h)
        ssaa_scale = self._render_ssaa_scale()
        using_ssaa = False
        if ssaa_scale > 1:
            if self._ssaa_fbo is None:
                self._ssaa_fbo = self._render_pipeline.create_framebuffer()
            if self._ssaa_fbo is not None:
                using_ssaa = self._ssaa_fbo.bind(target_w * ssaa_scale, target_h * ssaa_scale)

        if using_ssaa:
            gl.glViewport(0, 0, target_w * ssaa_scale, target_h * ssaa_scale)
        gl.glClearColor(*self._clear_color)
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_STENCIL_BUFFER_BIT)

        try:
            self._apply_lip_sync()
            draw_start = self._perf_probe.now()
            # task-42：引擎偶发**单帧**类型混乱错误（下一帧即自愈）→ 清屏后同帧重试一次；
            # 重试再失败则异常继续走下面的常规处理（计数/日志/熔断，绝不吞掉）。
            self._draw_model_with_single_retry(
                lambda: (gl.glClearColor(*self._clear_color),
                         gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_STENCIL_BUFFER_BIT))
            )
            if using_ssaa:
                self._ssaa_fbo.release()
                if not self._ssaa_fbo.blit_to_default(self.defaultFramebufferObject(), target_w, target_h, self._clear_color):
                    self._ssaa_fbo.draw_direct_to_default(
                        self._model,
                        self.defaultFramebufferObject(),
                        target_w,
                        target_h,
                        self._clear_color,
                    )
            if getattr(self, "_compact_memory_after_frame", False):
                Live2DWidgetBase._compact_live2d_memory(self)
                self._compact_memory_after_frame = False
            self._sample_input_region(target_w, target_h)
            # task-41：连续成功帧计数（main 门闩据此解除遮罩）。连续成功达到
            # DRAW_STABLE_FRAMES 后才解除过渡抑制并允许恢复显示。
            self._consecutive_draw_successes = int(
                getattr(self, "_consecutive_draw_successes", 0)) + 1
            if self._model_transition:
                self._model_transition_frames += 1
                if self._model_transition_frames >= 2:
                    self._model_transition = False
            if (self._suppress_draw_failures_until_stable
                    and self._consecutive_draw_successes >= DRAW_STABLE_FRAMES):
                self._suppress_draw_failures_until_stable = False
                if self._suppressed_draw_failures:
                    print(
                        "Live2D 换模过渡完成：连续 %d 帧成功绘制（期间抑制内部 draw failed %d 次，画面未显示）"
                        % (self._consecutive_draw_successes, self._suppressed_draw_failures),
                        file=sys.stderr,
                    )
        except Exception as exc:
            if using_ssaa:
                try:
                    self._ssaa_fbo.release()
                except Exception:
                    pass
            now = time.monotonic()
            # task-41：过渡期抑制（有硬上限），且每一帧失败都会打断「连续成功帧」，
            # main 门闩会继续隐藏画面直到重新连续成功 DRAW_STABLE_FRAMES 帧。
            self._consecutive_draw_successes = 0
            self._draw_failures_total = int(getattr(self, "_draw_failures_total", 0)) + 1
            if draw_failure_should_suppress(
                now,
                in_transition=bool(self._model_transition),
                until_stable=bool(self._suppress_draw_failures_until_stable),
                deadline=float(getattr(self, "_draw_failure_suppress_deadline", 0.0)),
            ):
                # 换模型过渡/画面遮罩期间：不刷日志、不熔断（引擎内部 pivot/interpolate
                # 残留会偶发错误并自愈；抑制有 DRAW_TRANSITION_MAX_SECONDS 硬上限）。
                self._suppressed_draw_failures += 1
                self._consecutive_draw_failures = 0
                gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.defaultFramebufferObject())
                gl.glDisable(gl.GL_DEPTH_TEST)
                gl.glEnable(gl.GL_BLEND)
                gl.glBlendEquationSeparate(gl.GL_FUNC_ADD, gl.GL_FUNC_ADD)
                return
            # 超限：不再吞错（恢复常规日志/熔断；main 门闩会按超时回滚旧模型）
            if self._suppress_draw_failures_until_stable or self._model_transition:
                self._suppress_draw_failures_until_stable = False
                self._model_transition = False
                print(
                    "Live2D 换模过渡超时（超过 %.0fs）：恢复常规 draw 错误处理（抑制 %d 次后）"
                    % (DRAW_TRANSITION_MAX_SECONDS, self._suppressed_draw_failures),
                    file=sys.stderr,
                )
            self._consecutive_draw_failures += 1
            if (
                self._consecutive_draw_failures == 1
                and now - self._last_draw_failure_log_at >= DRAW_FAILURE_LOG_INTERVAL_SECONDS
            ):
                self._last_draw_failure_log_at = now
                print(f"Live2D draw failed: {exc}", file=sys.stderr)
            if self._consecutive_draw_failures >= MAX_CONSECUTIVE_DRAW_FAILURES:
                self._render_failure_suspended = True
                self._render_timer.stop()
                print(
                    "Live2D rendering suspended after "
                    f"{self._consecutive_draw_failures} consecutive draw failures",
                    file=sys.stderr,
                )
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.defaultFramebufferObject())
            gl.glDisable(gl.GL_DEPTH_TEST)
            gl.glEnable(gl.GL_BLEND)
            gl.glBlendEquationSeparate(gl.GL_FUNC_ADD, gl.GL_FUNC_ADD)
            return
        self._consecutive_draw_failures = 0
        if self._perf_probe.enabled:
            draw_elapsed = self._perf_probe.now() - draw_start
            self._perf_probe.add("draw_py", draw_elapsed)
            self._perf_probe.add("lua_update_draw", self._model.last_lua_update_draw_seconds)
            self._perf_probe.add("lua_gc", self._model.last_lua_gc_seconds)
        if self._static_render:
            self._static_render_done = True
        if self._perf_probe.enabled:
            paint_elapsed = self._perf_probe.now() - t0
            self._perf_probe.add("paintGL", paint_elapsed)
            self._perf_probe.add("qt_gl_overhead_est", max(0.0, paint_elapsed - draw_elapsed))
            self._perf_probe.frame()

    def _normalize_gl_buffer_ids(self, value) -> list[int]:
        if isinstance(value, int):
            return [int(value)]
        try:
            return [int(item) for item in value]
        except TypeError:
            return [int(value)]

    def _ensure_input_region_sampler(self, byte_count: int):
        if (
            len(self._input_region_pbos) == 3
            and self._input_region_pbo_size == byte_count
        ):
            return
        self._dispose_input_region_sampler()
        ids = self._normalize_gl_buffer_ids(gl.glGenBuffers(3))
        if len(ids) != 3:
            raise RuntimeError("OpenGL did not create the three input-region PBOs")
        for buffer_id in ids:
            gl.glBindBuffer(gl.GL_PIXEL_PACK_BUFFER, buffer_id)
            gl.glBufferData(
                gl.GL_PIXEL_PACK_BUFFER,
                byte_count,
                None,
                gl.GL_STREAM_READ,
            )
        gl.glBindBuffer(gl.GL_PIXEL_PACK_BUFFER, 0)
        self._input_region_pbos = ids
        self._input_region_fences = [None, None, None]
        self._input_region_pbo_size = byte_count
        self._input_region_pbo_index = 0
        self._input_region_pbo_ready = 0

    def _dispose_input_region_sampler(self):
        buffers = self._input_region_pbos
        fences = self._input_region_fences
        self._input_region_pbos = []
        self._input_region_fences = []
        self._input_region_pbo_size = 0
        self._input_region_pbo_ready = 0
        self._input_region_pbo_index = 0
        for fence in fences:
            if fence is not None:
                try:
                    gl.glDeleteSync(fence)
                except Exception:
                    pass
        if buffers:
            try:
                gl.glDeleteBuffers(len(buffers), buffers)
            except Exception:
                pass
        try:
            gl.glBindBuffer(gl.GL_PIXEL_PACK_BUFFER, 0)
        except Exception:
            pass

    def _input_region_fence_ready(self, index: int, *, consume: bool) -> bool:
        fence = self._input_region_fences[index]
        if fence is None:
            return False
        result = gl.glClientWaitSync(fence, 0, 0)
        ready = result in (
            gl.GL_ALREADY_SIGNALED,
            gl.GL_CONDITION_SATISFIED,
        )
        if ready and consume:
            gl.glDeleteSync(fence)
            self._input_region_fences[index] = None
        return ready

    def _sample_input_region(self, physical_width: int, physical_height: int):
        if not self._input_region_sampling_enabled:
            return
        now = time.monotonic()
        if now - self._input_region_last_sample_at < 1.0 / 30.0:
            return
        self._input_region_last_sample_at = now
        byte_count = max(1, int(physical_width) * int(physical_height) * 4)
        try:
            self._ensure_input_region_sampler(byte_count)
            write_index = self._input_region_pbo_index
            read_index = (write_index + 1) % 3
            if self._input_region_fences[write_index] is not None:
                if not self._input_region_fence_ready(write_index, consume=True):
                    return
            gl.glBindBuffer(gl.GL_PIXEL_PACK_BUFFER, self._input_region_pbos[write_index])
            gl.glReadPixels(
                0,
                0,
                int(physical_width),
                int(physical_height),
                gl.GL_RGBA,
                gl.GL_UNSIGNED_BYTE,
                ctypes.c_void_p(0),
            )
            self._input_region_fences[write_index] = gl.glFenceSync(
                gl.GL_SYNC_GPU_COMMANDS_COMPLETE,
                0,
            )
            if self._input_region_pbo_ready >= 2:
                if self._input_region_fence_ready(read_index, consume=True):
                    gl.glBindBuffer(
                        gl.GL_PIXEL_PACK_BUFFER,
                        self._input_region_pbos[read_index],
                    )
                    rgba = gl.glGetBufferSubData(
                        gl.GL_PIXEL_PACK_BUFFER,
                        0,
                        byte_count,
                    )
                    from wayland.input_region import rgba_bytes_to_region

                    region, mask_hash = rgba_bytes_to_region(
                        rgba,
                        physical_width,
                        physical_height,
                        self._cache_w,
                        self._cache_h,
                        self._hit_alpha_threshold,
                        flip_y=True,
                        dilation=1,
                    )
                    if mask_hash != self._input_region_last_hash:
                        self._input_region_last_hash = mask_hash
                        self.input_region_ready.emit(region)
            self._input_region_pbo_ready += 1
            self._input_region_pbo_index = (write_index + 1) % 3
        except Exception as exc:
            if self._input_region_pbos:
                print(f"Wayland input-region sampling disabled: {exc}", file=sys.stderr)
            self._input_region_sampling_enabled = False
            self._dispose_input_region_sampler()
        finally:
            try:
                gl.glBindBuffer(gl.GL_PIXEL_PACK_BUFFER, 0)
            except Exception:
                pass

    def _compact_live2d_memory(self):
        compact = getattr(self._live2d, "compact_memory", None)
        if not callable(compact):
            return
        try:
            compact()
        except Exception:
            pass

    def _apply_lip_sync(self):
        now = self._hit_clock.elapsed() if self._hit_clock.isValid() else 0
        target = self._lip_sync_target if now - self._lip_sync_last_ms <= 180 else 0.0
        form_target = self._lip_sync_form_target if now - self._lip_sync_last_ms <= 180 else 0.0
        self._lip_sync_level += (target - self._lip_sync_level) * 0.55
        self._lip_sync_form += (form_target - self._lip_sync_form) * 0.45
        if self._lip_sync_level < 0.01:
            self._lip_sync_level = 0.0
        if abs(self._lip_sync_form) < 0.01:
            self._lip_sync_form = 0.0
        self._model.SetParameterValue("PARAM_MOUTH_OPEN_Y", self._lip_sync_level, 1.0)
        self._model.SetParameterValue("PARAM_MOUTH_FORM", self._lip_sync_form, 1.0)

    # --------------------------------------------------------------------------
    # Hit testing
    # --------------------------------------------------------------------------

    def _get_valid_local_pos(self, global_pos: QPoint):
        local = self.mapFromGlobal(global_pos)
        return local if self.rect().contains(local) else None

    def is_model_hit_at_global(self, global_pos: QPoint) -> bool:
        local = self._get_valid_local_pos(global_pos)
        return self._is_model_hit_at(local.x(), local.y()) if local else False

    def is_model_opaque_at_global(self, global_pos: QPoint) -> bool:
        local = self._get_valid_local_pos(global_pos)
        return self.is_model_opaque_at_local(local.x(), local.y()) if local else False

    def is_model_opaque_at_local(self, x: float, y: float) -> bool:
        if not self._model:
            return False
        alpha = self._read_alpha_at(x, y)
        return bool(alpha is not None and alpha > self._hit_alpha_threshold)

    def hit_area_name_at(self, x: float, y: float) -> str:
        if not self._model: return ""
        return self._custom_hit_area_name_at(x, y) or self._sdk_hit_area_name_at(x, y)

    def hit_area_bounds(self, area_name: str):
        area_name = (area_name or "").strip().lower()
        if not area_name or self._custom_hit_areas is None: return None
        return self._custom_hit_areas.bounds_for(area_name)

    def hit_area_union_bounds(self):
        if self._custom_hit_areas is None: return None
        return self._custom_hit_areas.union_bounds()

    def _is_model_hit_at(self, x: float, y: float) -> bool:
        if not self._model: return False
        t0 = self._perf_probe.now()
        try:
            state = self._hit_state_at(x, y)
            now = self._hit_clock.elapsed()
            if state is True:
                self._last_confirmed_hit_ms = now
                self._last_confirmed_hit_pos = (float(x), float(y))
                return True
            last_pos = self._last_confirmed_hit_pos
            if (
                last_pos is not None
                and now - self._last_confirmed_hit_ms < HIT_STABILITY_GRACE_MS
            ):
                dx = float(x) - last_pos[0]
                dy = float(y) - last_pos[1]
                if dx * dx + dy * dy <= HIT_STABILITY_DISTANCE ** 2:
                    return True
            return False
        finally:
            self._perf_probe.add("hit_test", self._perf_probe.now() - t0)

    def _emit_right_click(self, x: float, y: float, gx: float, gy: float) -> bool:
        hit = bool(self._right_click_callback) and self._is_model_hit_at(x, y)
        interaction_trace(
            "live2d",
            "right_hit_test",
            hit=hit,
            x=round(x, 2),
            y=round(y, 2),
        )
        if hit:
            self._right_click_callback(int(gx), int(gy))
            return True
        return False

    def _hit_state_at(self, x: float, y: float) -> bool:
        alpha = self._read_alpha_at(x, y)
        return bool(alpha is not None and alpha > self._hit_alpha_threshold)

    def _has_sdk_hit_areas(self) -> bool:
        return self._model and self._model.modelSetting.getHitAreaNum() > 0

    def _sdk_hit_area_name_at(self, x: float, y: float) -> str:
        if not self._has_sdk_hit_areas(): return ""
        return (self._model.HitTest("", x, y) or "").strip().lower()

    def _custom_hit_area_name_at(self, x: float, y: float) -> str:
        if self._custom_hit_areas is None: return ""
        return self._custom_hit_areas.hit_test_name(x, y).strip().lower()

    def _reset_hit_stability(self):
        self._last_confirmed_hit_ms = -1000
        self._last_confirmed_hit_pos = None

    def _read_alpha_at(self, x: float, y: float):
        if not self._initialized_gl or not self._model:
            return None
        if not (0 <= x < self._cache_w and 0 <= y < self._cache_h):
            return None

        t0 = self._perf_probe.now()
        self._safe_make_current()
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self.defaultFramebufferObject())
        scale = self._system_scale or 1.0
        sx = int(x * scale)
        sy = int((self._cache_h - 1 - y) * scale)
        pixel = (ctypes.c_ubyte * 4)()
        gl.glReadPixels(sx, sy, 1, 1, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, pixel)
        self._perf_probe.add("alpha_point_sync", self._perf_probe.now() - t0)
        return int(pixel[3])
