"""pet 进程入口：Qt 主线程 + 后台总线（结构照 D-005 批准的样子写）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe pet/main.py                    # Qt 定时器泵（默认）
    ..\\.venv\\Scripts\\python.exe pet/main.py --no-gui           # 无 Qt，用 Ticker 泵（自证/CI）
    ..\\.venv\\Scripts\\python.exe pet/main.py --seconds 5         # 跑 5 秒自己退（联调用）

现在**还没有真窗口**：渲染器是 `StubRenderer`，真实现（`live2d_widget_base` 的封装）
在 M1-2 接。这样先把线程边界与契约四条硬语义钉死，接真窗口时只需换一个 `Renderer` 实现。

一条硬规则：**QApplication 之外不许出现任何窗口/GL 调用**；渲染器方法只在主线程被调，
由 `PetBridge.pump()` 保证（它带线程断言）。
"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

def _bootstrap_root() -> Path:
    """源码=仓库根；PyInstaller onedir=exe 所在目录（外部资源/配置/_data 都在这里）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


APP_ROOT = _bootstrap_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import bus as busmod                      # noqa: E402
from shared import contracts                          # noqa: E402
from shared import paths as pathsmod                  # noqa: E402
from shared.config import ConfigManager                # noqa: E402

from pet.bridge import PetBridge                       # noqa: E402
from pet.modelinfo import list_costume_entries, load_manifest  # noqa: E402
from pet.render.protocol import ViewParams             # noqa: E402
from pet.render.stub import StubRenderer               # noqa: E402
from pet.scale import canvas_for_scale, clamp_scale    # noqa: E402

log = logging.getLogger("pet")

#: Qt 定时器间隔（≈60 Hz）。渲染器自己的帧定时器由移植件管理，这里只负责「排空指令队列」。
PUMP_INTERVAL_MS = 16

#: task-38：fit 扫描期间收到的换装请求排队（值为 `(costume, args, refit_schedule)`），
#: 等本轮 fit 结束（成功/失败/放弃）后再执行，避免「新旧模型 + 双重 fit」交叉导致花屏/draw failed。
_PENDING_COSTUME = None

#: task-41：换模「显示稳定」门闩 —— 连续成功绘制 N 帧（60fps×18≈0.3s）才解除遮罩/恢复显示；
#: 若期间仍 draw failed 则继续隐藏重试，最多等 `_DRAW_STABLE_TIMEOUT_S` 秒后回滚旧模型。
_DRAW_STABLE_FRAMES = 18
_DRAW_STABLE_TIMEOUT_S = 15.0
#: task-41：回滚防递归（回滚后的换装若再次不稳定，就不再无限回滚，记 fatal 级日志但保持存活）
_COSTUME_ROLLBACK_DEPTH = 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    cfg = ConfigManager()
    p = argparse.ArgumentParser(description="BandoriPet-like pet process (S2 载体)")
    p.add_argument("--port", type=int, default=int(cfg.get("bus.port", 38480)))
    p.add_argument("--token", default=str(cfg.get("bus.token", busmod.DEFAULT_TOKEN)))
    p.add_argument("--character", default=str(cfg.get("models.active_character", "mashiro")))
    p.add_argument("--costume", default=str(cfg.get("models.active_costume", "casual_winter-2023")))
    p.add_argument("--models-dir", default=str(cfg.get("models.models_dir", "resources/models")))
    p.add_argument("--peer", default="pet-1")
    p.add_argument("--no-gui", action="store_true",
                   help="无 Qt、无渲染（纯总线+桩渲染器），自证/CI 用")
    p.add_argument("--hidden", action="store_true",
                   help="有 Qt、有真渲染，但窗口不显示（联调/自动化用）；与 --no-gui 不同")
    p.add_argument("--renderer", choices=("live2d", "stub"), default="live2d",
                   help="live2d=真渲染（默认）；stub=只记录调用（CI/排障用）")
    p.add_argument("--scale", type=lambda v: clamp_scale(v), default=clamp_scale(cfg.get("pet.scale", 1.0)),
                   help="缩放倍率 0.25–3.0（默认取 config 的 pet.scale；支持 Ctrl+滚轮实时调）")
    p.add_argument("--quality", default=str(cfg.get("pet.quality", "balanced")),
                   help="纹理质量 performance/balanced（默认取 config）")
    p.add_argument("--fps", type=int, default=int(cfg.get("pet.fps", 60)),
                   help="渲染帧率（默认取 config 的 pet.fps）")
    p.add_argument("--seconds", type=float, default=0.0, help="跑这么多秒后自动退出（0=一直跑）")
    p.add_argument("--log-level", default="INFO")
    return p.parse_args(argv)


def _build_renderer(args: argparse.Namespace):
    """建渲染器。``--renderer live2d`` 需要 Qt；失败时退回 Stub 并把原因带回。"""
    if args.renderer == "stub" or args.no_gui:
        # headless 模式没有 Qt 事件循环，GL 画不了 → 一律用桩，别假装在渲染
        return StubRenderer(), ""

    try:
        from pet.render.live2d import Live2DRenderer

        # 必须在 QApplication 之前改 QSurfaceFormat（alpha 8 / stencil 8 / GL2.1 compat）
        Live2DRenderer.prepare_qt(bool(ConfigManager().get("pet.vsync", True)))

        height = 500
        try:
            manifest = load_manifest(args.character, args.costume, args.models_dir)
            height = 800 if manifest.model_format == "moc3" else 500
        except Exception:                              # noqa: BLE001
            pass
        renderer = Live2DRenderer(
            width=canvas_for_scale(args.scale, base=(400, height))[0],
            height=canvas_for_scale(args.scale, base=(400, height))[1],            quality=str(args.quality),
            fps=int(args.fps),
            # 不进任务栏/不吃焦点的宿主窗口由 `pet/window.py` 提供；控件不要自己 show，
            # 否则 Qt 会为它建一次上下文、setParent 后重建 → GL 状态全失效（踩过）。
            show=False,
        )
        log.info("renderer: Live2DRenderer %dx%d", renderer.widget.width(), renderer.widget.height())
        return renderer, ""
    except Exception as exc:                           # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        log.error("真渲染器起不来，退回 StubRenderer：%s", reason)
        return StubRenderer(), reason


def build_bridge(args: argparse.Namespace) -> tuple[PetBridge, str]:
    """按参数装好 bridge；返回 (bridge, 模型清单错误说明)。"""
    failure = ""
    manifest = None
    try:
        manifest = load_manifest(args.character, args.costume, args.models_dir)
        log.info("manifest: %s format=%s motions=%d expressions=%d groups=%d",
                 manifest.model_path, manifest.model_format, len(manifest.motion_names),
                 len(manifest.expression_names), len(manifest.motion_groups))
    except Exception as exc:                           # noqa: BLE001
        failure = f"{type(exc).__name__}: {exc}"
        log.error("模型清单读取失败，进程继续但会向 host 上报 pet.error：%s", failure)

    renderer, renderer_failure = _build_renderer(args)
    if not failure and renderer_failure:
        failure = renderer_failure
    # D-052：口型开合上限要与 host 同值（voice.lip_max_open，源码默认 0.55，用户实验 0.63）。
    widget = getattr(renderer, "widget", None)
    if widget is not None and hasattr(widget, "set_lip_sync_max_open"):
        try:
            raw_max_open = ConfigManager().get("voice.lip_max_open", 0.55)
            lip_max_open = float(0.55 if raw_max_open is None or raw_max_open == "" else raw_max_open)
            widget.set_lip_sync_max_open(lip_max_open)
            log.info("口型上限 lip_max_open=%.2f（voice.lip_max_open）", lip_max_open)
        except Exception:                              # noqa: BLE001
            log.debug("设置口型上限失败（用渲染器默认 0.55）", exc_info=True)

    bubble, window_fx, act_schedule = _build_sinks(renderer)

    client = busmod.BusClient(token=args.token, port=args.port, peer=args.peer)
    bridge = PetBridge(
        client=client,
        renderer=renderer,
        manifest=manifest,
        bubble=bubble,
        window_fx=window_fx,
        act_schedule=act_schedule,
    )
    # task-37：运行时换装需要 models_dir（main 从 CLI/config 拿到，bridge 不读盘配置）
    bridge.models_dir = str(args.models_dir or "")
    return bridge, failure


def _build_sinks(renderer):
    """给真渲染器接上气泡与整窗动效（**D-011 §1：不许再只打日志**）。

    stub 渲染器没有窗口，返回空 sink —— 此时 bridge 会打 warning 而不是静默。
    """
    widget = getattr(renderer, "widget", None)
    if widget is None:
        return None, None, None
    try:
        from PySide6.QtCore import QTimer

        from pet.bubble import BubbleWindow
        from pet.window_fx import WindowFxPlayer

        bubble = BubbleWindow()                        # D-037：锚到顶层窗口，建好窗口后再 attach
        window_fx = WindowFxPlayer(widget)             # 建好窗口后会 attach_window(顶层)

        def act_schedule(delay_ms: int, fn) -> None:
            # 执行器的定时器走 Qt 主线程（和自己实现 threading.Timer 相比不会跨线程碰渲染器）
            QTimer.singleShot(int(delay_ms), fn)

        log.info("sinks: BubbleWindow + WindowFxPlayer 已接到 pet 窗口")
        return bubble, window_fx, act_schedule
    except Exception as exc:                           # noqa: BLE001
        log.error("气泡/动效接不上（会退化成只打日志）：%s: %s", type(exc).__name__, exc)
        return None, None, None


def _wgui_available() -> bool:
    try:
        import PySide6  # noqa: F401
    except Exception:                                  # noqa: BLE001
        return False
    return True


def run_gui(bridge: PetBridge, args: argparse.Namespace, manifest_failure: str) -> int:
    """Qt 主线程泵：`QTimer(16ms)` 调 `bridge.pump()`，渲染器全部调用都在这条定时器里。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])
    # host 发 pet.shutdown 时要把 Qt 收掉，否则 pet 进程会赖着不走（上一轮 e2e 就卡在这）
    bridge._on_shutdown = lambda reason: app.quit()
    timer = QTimer()
    timer.setInterval(PUMP_INTERVAL_MS)
    timer.timeout.connect(bridge.pump)
    timer.start()

    bridge.start()
    if manifest_failure and bridge.manifest is None:
        # 有总线但没模型：先告诉 host 我们坏了，再继续挂着（不许静默退出，D-001 ③）
        bridge._send(contracts.pet_error("model_load_failed", manifest_failure, fatal=True))

    # ---- M1-5 窗口：透明/无边框/置顶/不吃焦点 + 双穿透 + 拖拽 + 裁窗（D-016） ----
    window = _build_window(bridge, args)
    if window is not None:
        _attach_sinks_to_window(bridge, window)
        # task-43：首轮裁窗结束后要处理「裁窗期间排队」的换装请求（以前只有换装引发的重裁窗
        # 才会消费 `_PENDING_COSTUME`，启动后 8 秒内右键选的服装会被静默丢弃）。
        _schedule_fit(window, bridge,
                      on_finished=lambda _status: _drain_pending_costume(window, bridge, args))

    if args.seconds > 0:
        QTimer.singleShot(int(args.seconds * 1000), app.quit)
    log.info("pet up (gui mode, pump=%dms, renderer=%s, window=%s)", PUMP_INTERVAL_MS,
             type(bridge.renderer).__name__, "有" if window is not None else "无")
    code = int(app.exec())
    timer.stop()
    if window is not None:
        window.close()
    bridge.shutdown("qt quit")
    return code


def _attach_sinks_to_window(bridge, window) -> None:
    """D-037：气泡/整窗动效改锚**顶层 PetWindow**（此前锚渲染子控件 → 气泡跑到屏幕左上角）。

    - 气泡：`frameGeometry()` 对顶层窗口才是屏幕全局坐标；子控件的 `frameGeometry()` 是父窗口内
      坐标（D-030 后被摆在 `(-48,-213)`）→ 必须换成顶层，否则又被夹到屏幕左上角。
    - 整窗动效：动的是窗口在屏幕上的位置，接子控件会把"画布在窗口里的位置"挪歪。
    同时把 `pet.bubble_offset` 持久化接上（与 `_save_position` 同法）。
    """
    cfg = ConfigManager()
    bubble = getattr(bridge, "bubble", None)
    if bubble is not None:
        try:
            offset = cfg.get("pet.bubble_offset", [0, 0]) or [0, 0]
            bubble.attach_pet_window(window)
            bubble.set_offset(int(offset[0]), int(offset[1]), notify=False)
            bubble._on_offset_changed = _save_bubble_offset
            log.info("气泡已锚到顶层窗口，offset=%s", bubble.offset)
        except Exception:                              # noqa: BLE001
            log.debug("气泡锚定顶层窗口失败", exc_info=True)
    window_fx = getattr(bridge, "window_fx", None)
    if window_fx is not None and hasattr(window_fx, "attach_window"):
        window_fx.attach_window(window)


def _save_bubble_offset(dx: int, dy: int) -> None:
    """D-037：气泡相对偏移持久化（`pet.bubble_offset = [dx, dy]`）。"""
    try:
        cfg = ConfigManager()
        cfg.set("pet.bubble_offset", [int(dx), int(dy)])
        log.info("气泡偏移已保存: pet.bubble_offset=[%d,%d]", int(dx), int(dy))
    except Exception:                                  # noqa: BLE001
        log.debug("保存气泡偏移失败", exc_info=True)


def _build_window(bridge: PetBridge, args: argparse.Namespace):
    """把渲染控件装进 `PetWindow`（stub 渲染器没有控件 → 返回 None）。"""
    if getattr(bridge.renderer, "widget", None) is None:
        return None

    from pet.window import PetWindow

    cfg = ConfigManager()

    def _save_position(x: int, y: int) -> None:
        try:
            cfg.set("pet.window_x", int(x))
            cfg.set("pet.window_y", int(y))
            log.debug("窗口位置已保存: %s,%s", x, y)
        except Exception:                              # noqa: BLE001
            log.debug("保存窗口位置失败", exc_info=True)

    def _save_scale(scale: float) -> None:
        """D-036 §2：`pet.scale` 持久化（与 `_save_position` 同法，不改 shared/）。"""
        try:
            cfg.set("pet.scale", round(float(scale), 4))
            log.info("缩放已保存: pet.scale=%.4f", float(scale))
        except Exception:                              # noqa: BLE001
            log.debug("保存缩放失败", exc_info=True)

    # task-37（用户 2026-11-27）：右键「服装」子菜单 —— 扫 models_dir 下带 model.json 的服装目录，
    # 当前服装打勾；选中后由 main 调 bridge.switch_costume（主线程、失败保留当前模型）。
    # P1-8：菜单项显示 outfit.json 的中文名（缺失回落 slug + warning），回调仍用 slug。
    def _costume_provider() -> tuple[list, str]:
        character = str(getattr(bridge.manifest, "character", "") or args.character)
        active = str(getattr(bridge.manifest, "costume", "") or args.costume)
        try:
            return list_costume_entries(character, str(args.models_dir)), active
        except Exception:                              # noqa: BLE001
            log.exception("扫描服装目录失败（菜单将不显示服装项）")
            return [], active

    def _on_switch_costume(name: str) -> None:
        _switch_costume(window, bridge, name, args)

    def _save_always_on_top_cb(enabled: bool) -> None:
        _save_always_on_top(cfg, enabled)

    window = PetWindow(
        bridge.renderer,
        bridge=bridge,
        fit_to_model=bool(cfg.get("pet.fit_to_model", True)),
        fit_margin_px=int(cfg.get("pet.fit_margin_px", 8)),
        click_through=bool(cfg.get("pet.click_through", True)),
        always_on_top=bool(cfg.get("pet.always_on_top", True)),
        on_position_saved=_save_position,
        # D-032 §2：聊天窗在 host 进程 → 连发两次 pet.hit（间隔 <450ms）走 host 既有的
        # 「两次 hit 开聊天窗」逻辑（host/ui/app.py:97-113），不需要新消息类型
        on_open_chat=lambda: _open_chat_via_double_hit(bridge, window),
        on_quit=lambda: _quit_from_menu(bridge),
        # task-37：右键菜单「服装」子菜单（文件夹名 + 当前打勾）+ 切换回调
        costume_provider=_costume_provider,
        on_switch_costume=_on_switch_costume,
        # task-38 ②：窗口置顶切换 + 持久化
        on_always_on_top_changed=_save_always_on_top_cb,
        # D-035/D-036：Ctrl+滚轮缩放（0.25–3.0）+ 持久化
        scale=float(args.scale),
        on_scale_changed=_save_scale,
        # D-016：包围盒要按「全部动作的并集」算 → 每组挑一个代表动作（+ idle）
        motion_names=_representative_motions(bridge.manifest),
        idle_motion=_idle_motion(bridge.manifest),
    )
    window.move_to_saved(int(cfg.get("pet.window_x", -1)), int(cfg.get("pet.window_y", -1)))
    # 设置窗保存换装：走与右键菜单完全相同的 _switch_costume（cover/refit/稳定性回滚）。
    bridge.set_costume_switch_callback(
        lambda name: _switch_costume(window, bridge, str(name), args))
    if getattr(args, "hidden", False):
        mode = _show_hidden(window)
        log.info("hidden-mode: %s —— 有 Qt/有真渲染，但窗口不可见（--hidden；与 --no-gui 不同）",
                 mode)
    else:
        window.show()
    return window


def _save_always_on_top(cfg, enabled: bool) -> None:
    """task-38 ②：右键「窗口置顶」切换后持久化到 config（下次启动沿用）。

    抽成模块级函数，便于单测覆盖 `config pet.always_on_top` 写入（真机重启后由
    `_build_window` 读同一键传给 PetWindow）。
    """
    try:
        cfg.set("pet.always_on_top", bool(enabled))
        log.info("置顶已保存: pet.always_on_top=%s", bool(enabled))
    except Exception:                                  # noqa: BLE001
        log.debug("保存置顶失败", exc_info=True)


def _begin_costume_cover(window):
    """换装/重裁窗期间**暂时隐藏画面**（task-38）：真机切服装时「一角贴图」是因为
    画布 resize（1× 扫描）时窗口还显示着上一帧。返回可还原的状态给 `_end_costume_cover`。"""
    state = {"opacity": 1.0, "was_visible": False, "covered": False}
    try:
        state["opacity"] = float(window.windowOpacity())
        state["was_visible"] = bool(window.isVisible())
        window.setWindowOpacity(0.0)
        state["covered"] = True
        log.info("换装：暂时隐藏画面（opacity %.2f → 0），重裁窗完成后恢复", state["opacity"])
    except Exception:                                  # noqa: BLE001
        log.debug("换装隐藏画面失败（继续）", exc_info=True)
    return state


def _end_costume_cover(window, state) -> None:
    if not state or not state.get("covered"):
        return
    state["covered"] = False
    try:
        window.setWindowOpacity(float(state.get("opacity") or 1.0))
    except Exception:                                  # noqa: BLE001
        log.debug("恢复窗口不透明度失败", exc_info=True)
    try:
        window._apply_win32_window_style()             # 置顶/样式重新断言（task-38 ②）
    except Exception:                                  # noqa: BLE001
        log.debug("恢复窗口样式失败", exc_info=True)
    log.info("换装：画面恢复显示")


def _costume_bubble(bridge, text: str, ttl_ms: int) -> None:
    """换装提示（气泡）；没有 bubble sink 时只记日志。"""
    bubble = getattr(bridge, "bubble", None)
    if bubble is None:
        return
    try:
        bubble.show_text(str(text), int(ttl_ms), "replace")
    except Exception:                                  # noqa: BLE001
        log.debug("换装提示气泡失败", exc_info=True)


#: 换装遮罩的**硬超时**（毫秒）：到点还没恢复显示就强制恢复。
#: 真机教训（2026-12-08）：换装第 2 步以后任何一处抛异常/卡住，`_end_costume_cover` 就没人调，
#: 窗口永远停在 opacity=0（用户看到「模型消失」，还以为崩溃了）。这条兜底不依赖换装流程走完。
COSTUME_COVER_WATCHDOG_MS = 20000


def _arm_costume_cover_watchdog(window, cover, delay_ms: int = COSTUME_COVER_WATCHDOG_MS, *,
                                schedule=None) -> None:
    """给「暂时隐藏画面」挂一条硬超时兜底：到点仍处于遮罩状态 → 无条件恢复显示。

    `cover` 是 `_begin_costume_cover` 返回的可变 dict，`_end_costume_cover` 幂等（covered 置 False），
    所以正常流程先恢复时这里就是空操作。任何异常都不抛。
    ``schedule(delay_ms, fn)`` 可注入（测试用同步调度，不依赖 Qt 事件循环）。
    """
    if not cover or not cover.get("covered"):
        return
    try:
        if schedule is None:
            from PySide6.QtCore import QTimer

            def schedule(delay_ms: int, fn) -> None:   # noqa: F811
                QTimer.singleShot(int(delay_ms), fn)

        def _force_restore() -> None:
            if not cover.get("covered"):
                return
            log.error("换装遮罩超过 %d ms 仍未恢复 → 强制恢复画面（换装流程可能卡住/抛异常）",
                      int(delay_ms))
            try:
                _costume_bubble(getattr(window, "bridge", None),
                                "换装超时，已恢复画面", 5000)
            except Exception:                          # noqa: BLE001
                pass
            _end_costume_cover(window, cover)

        schedule(max(1000, int(delay_ms)), _force_restore)
    except Exception:                                  # noqa: BLE001
        log.debug("换装遮罩超时兜底注册失败（忽略）", exc_info=True)


def _switch_costume(window, bridge, costume: str, args: argparse.Namespace, *,
                    refit_schedule=None) -> None:
    """右键菜单选服装（task-37/38）：bridge 换模型/清单/执行器/常态表情/ready，再重裁窗。

    - 换装/重裁期间**暂时隐藏画面**（避免一角贴图/花屏）；
    - 若当前正在 fit 扫描（主线程可被事件泵打断），把选择**排队**，等本轮 fit 结束再切，
      避免新旧模型 + 双重 fit 交叉（真机 10:52 draw failed 的根因之一）；
    - 失败**保留当前模型**并给气泡/日志提示，不崩。
    """
    global _PENDING_COSTUME
    name = str(costume or "").strip()
    if not name:
        return
    if getattr(bridge, "fit_in_progress", False):
        _PENDING_COSTUME = (name, args, refit_schedule)
        log.info("[pet.menu] 换装请求 %r 排队：当前正在裁窗，完成后自动切换", name)
        return
    _PENDING_COSTUME = ""
    # task-41：记录旧服装 —— 换装后若画面一直不稳定（draw failed 停不下来）要能回滚。
    old_manifest = getattr(bridge, "manifest", None)
    previous = None
    if old_manifest is not None and str(getattr(old_manifest, "costume", "")):
        previous = (str(getattr(old_manifest, "costume", "")), args, refit_schedule)
    # task-40：记录换装前用户缩放（host 收到换装后 pet.ready 会回放 pet.view，其 scale 可能
    # 是 host 启动时的旧快照，会把 pet 刚恢复的缩放覆盖小；这里以换装前值为准恢复）。
    scale_before = float(getattr(window, "scale", 1.0) or 1.0)
    scale_epoch_before = int(getattr(window, "scale_user_epoch", 0))
    cover = _begin_costume_cover(window)
    _arm_costume_cover_watchdog(window, cover)
    try:
        _costume_bubble(bridge, f"正在换装：{name} …", 15000)
        ok, message = bridge.switch_costume(name, str(getattr(args, "models_dir", "") or ""))
    except Exception:                                  # noqa: BLE001
        # 保险：任何异常都不许把 pet 打死（失败=保留旧模型）
        log.exception("[pet.menu] 换装异常（保留当前模型）")
        ok, message = False, "换装异常"
    if not ok:
        log.warning("[pet.menu] 换装失败（保留当前模型 %r）：%s",
                    getattr(getattr(bridge, "manifest", None), "costume", "-"), message)
        _costume_bubble(bridge, f"换装失败，已保留当前服装", 5000)
        _end_costume_cover(window, cover)
        return
    # task-43：换装成功后的收尾（动作表/重裁窗排队）也必须异常安全 —— 以前这里一抛异常，
    # 遮罩就永远收不回来（opacity=0 → 用户看到「模型消失」）。失败只记录并恢复画面。
    try:
        manifest = getattr(bridge, "manifest", None)
        try:
            window.motion_names = _representative_motions(manifest)
            window.idle_motion = _idle_motion(manifest)
        except Exception:                              # noqa: BLE001
            log.exception("换装后更新窗口动作表失败（裁窗并集可能不全）")
        _refit_after_costume(window, bridge, schedule=refit_schedule, cover=cover,
                             scale_before=scale_before, scale_epoch_before=scale_epoch_before,
                             previous=previous)
    except Exception:                                  # noqa: BLE001
        log.exception("[pet.menu] 换装后收尾异常（立即恢复画面，不再等重裁窗）")
        _costume_bubble(bridge, "换装完成（画面已恢复，裁窗跳过）", 4000)
        _end_costume_cover(window, cover)


def _restore_scale_after_costume(window, bridge, scale_before, scale_epoch_before=0) -> None:
    """task-40：换装重裁窗完成后把缩放恢复成**换装前用户值**。

    host 收到换装后的 `pet.ready` 会回放 `pet.view(scale=host 启动快照)`（可能是 1.0 旧值），
    bridge 会先 `apply_view` 改画布、fit 也会按它算，最终模型变小；这里在**画面恢复显示前**
    把 scale 盖回换装前用户值（`apply_scale(force=True)` 会走 `on_scale_changed` 持久化
    `pet.scale`，重启沿用）。若换装期间用户自己 Ctrl+滚轮/菜单改过缩放（epoch 变化）→ 以用户为准。
    """
    if scale_before is None:
        return
    try:
        epoch_now = int(getattr(window, "scale_user_epoch", 0))
        if epoch_now != int(scale_epoch_before):
            log.info("换装后缩放：检测到用户在换装期间主动调整（epoch %s→%s，当前 %.4f），以用户为准",
                     scale_epoch_before, epoch_now, float(getattr(window, "scale", 1.0)))
            return
        current = float(getattr(window, "scale", 1.0) or 1.0)
        # 注意：host 旧 `pet.view(scale)` 可能只把**画布**改小、而 `window.scale` 仍是旧值
        # （真机 12:21 就是这样：window.scale=3.0 但 canvas 400x500 → 模型变小）。
        # 所以除比较 scale 外，再比较实际画布与目标画布；不一致就 force 重应用一次。
        mismatch = abs(current - float(scale_before)) > 1e-4
        actual_canvas = None
        expected_canvas = None
        if not mismatch:
            try:
                widget = window.renderer.widget
                actual_canvas = (int(widget.width()), int(widget.height()))
                expected_canvas = tuple(
                    int(v) for v in canvas_for_scale(float(scale_before), base=window.base_canvas))
                mismatch = actual_canvas != expected_canvas
            except Exception:                          # noqa: BLE001
                log.debug("换装后缩放检查：读画布失败（只按 scale 判断）", exc_info=True)
        if not mismatch:
            log.info("换装后缩放保持：%.4f（canvas=%s）", current, actual_canvas)
            return
        log.info("换装后恢复缩放：%.4f → %.4f（canvas %s → 目标 %s；host 的 pet.view 可能是旧快照）",
                 current, float(scale_before), actual_canvas, expected_canvas)
        window.apply_scale(float(scale_before), force=True)
    except Exception:                                  # noqa: BLE001
        log.exception("换装后恢复缩放失败（保持当前值）")


def _wait_display_stable(window, *, frames: int = _DRAW_STABLE_FRAMES,
                         timeout: float = _DRAW_STABLE_TIMEOUT_S) -> bool:
    """task-41：在遮罩下等「连续成功绘制 N 帧」再允许恢复显示。

    引擎在换模型后可能间歇 draw failed（旧 model_context/interpolate 残留），此时画面
    若已显示就会「一闪一闪」。这里在主线程 pump 事件/渲染帧，直到 widget 连续成功
    `frames` 帧（60fps×18≈0.3s）或超时；期间失败帧由 widget 过渡抑制（有硬上限）。
    """
    renderer = getattr(window, "renderer", None)
    widget = getattr(renderer, "widget", None)
    process_events = getattr(renderer, "process_events", None)
    if widget is None or not callable(process_events):
        return True
    checker = getattr(widget, "is_display_stable", None)
    deadline = time.monotonic() + max(0.05, float(timeout))
    while time.monotonic() < deadline:
        try:
            process_events()
        except Exception:                              # noqa: BLE001
            log.debug("等待画面稳定时 process_events 异常", exc_info=True)
        try:
            if callable(checker):
                if checker(int(frames)):
                    return True
            else:                                      # 兼容无新接口的桩
                if int(getattr(widget, "_consecutive_draw_successes", 0)) >= int(frames):
                    return True
        except Exception:                              # noqa: BLE001
            log.debug("等待画面稳定时检查状态异常", exc_info=True)
        time.sleep(0.005)
    return False


def _rollback_costume(window, bridge, previous) -> None:
    """task-41：换装后画面一直不稳定（draw failed 停不下来）→ 回滚旧服装并提示。

    ``previous`` = `(costume, args, refit_schedule)`；回滚本身也是一次换装（会隐藏画面、
    重裁窗、发 ready、持久化旧服装）。回滚再次不稳定时不无限递归（depth 上限 1），
    只恢复显示并告警（保持 pet 存活）。
    """
    global _COSTUME_ROLLBACK_DEPTH
    if not previous or not previous[0]:
        log.error("[pet.menu] 换装后画面不稳定，但没有可回滚的旧服装 → 保持当前模型并告警")
        return
    if _COSTUME_ROLLBACK_DEPTH >= 1:
        log.error("[pet.menu] 回滚后画面仍不稳定（depth=%d）→ 停止再回滚，保持进程存活",
                  _COSTUME_ROLLBACK_DEPTH)
        return
    costume, args, refit_schedule = previous
    _COSTUME_ROLLBACK_DEPTH += 1
    try:
        log.warning("[pet.menu] 换装后画面连续 draw failed 未稳定 → 回滚旧服装 %r", costume)
        _costume_bubble(bridge, f"换装后画面异常，已回滚到：{costume}", 6000)
        _switch_costume(window, bridge, str(costume), args, refit_schedule=refit_schedule)
    finally:
        _COSTUME_ROLLBACK_DEPTH = max(0, _COSTUME_ROLLBACK_DEPTH - 1)


def _finish_costume_refit(window, bridge, manifest, cover, scale_before,
                          scale_epoch_before, status, *, previous=None,
                          wait_stable=None) -> None:
    """task-38/40/41：换装重裁窗收尾（**可单测，不依赖 Qt 事件循环**）。

    顺序：① fit 成功则先等「连续成功绘制 N 帧」→ 不稳定则回滚旧服装；
    ② 恢复用户缩放（task-40）；③ 恢复画面遮罩；④ 气泡提示；⑤ 处理排队换装。
    ``wait_stable(window) -> bool`` 可注入（测试用 lambda，避免真事件循环）。
    """
    stable = True
    if status == "ok":
        waiter = wait_stable or _wait_display_stable
        try:
            stable = bool(waiter(window))
        except Exception:                              # noqa: BLE001
            log.exception("等待画面稳定失败（按稳定处理，避免误回滚）")
            stable = True
    if not stable:
        log.error("[pet.menu] 换装后画面连续成功帧不足（draw failed 未停）→ 回滚旧服装")
        _restore_scale_after_costume(window, bridge, scale_before, scale_epoch_before)
        _end_costume_cover(window, cover)
        _rollback_costume(window, bridge, previous)
        return
    # task-40：先恢复缩放（host pet.view 可能已把画布改小），再恢复显示，用户看不到跳变
    _restore_scale_after_costume(window, bridge, scale_before, scale_epoch_before)
    _end_costume_cover(window, cover)
    if status == "ok":
        _costume_bubble(bridge, f"换装完成：{getattr(manifest, 'costume', '')}", 2500)
    else:
        log.warning("换装后裁窗未完成（%s）——窗口可能沿用旧包围盒", status)
        _costume_bubble(bridge, "换装完成（窗口裁剪稍后重试）", 3000)
    # 排队中的换装请求：本轮 fit 已结束，接着切
    pending = _PENDING_COSTUME
    if pending:
        log.info("[pet.menu] 处理排队换装：%r", pending[0])
        _switch_costume(window, bridge, pending[0], pending[1],
                        refit_schedule=pending[2])


def _drain_pending_costume(window, bridge, args, *, schedule=None) -> None:
    """首轮裁窗结束后处理「裁窗期间排队」的换装请求（task-43）。

    `_finish_costume_refit` 只在**换装引发的重裁窗**里消费 `_PENDING_COSTUME`；启动首轮裁窗
    （`run_gui` 里的 `_schedule_fit(window, bridge)`）没有 on_finished → 用户在这 8 秒内从右键
    菜单/设置窗选的服装会被静默丢弃（2026-12-08 实测：请求排进去后一直不执行，用户以为没反应）。
    这里补一条收尾：首轮 fit 结束（成功/失败/放弃都算）→ 有排队就接着切。
    """
    global _PENDING_COSTUME
    pending = _PENDING_COSTUME
    if not pending:
        return
    name, pending_args, refit_schedule = pending
    log.info("[pet.menu] 首轮裁窗结束 → 处理排队换装：%r", name)
    _switch_costume(window, bridge, name, pending_args or args,
                    refit_schedule=refit_schedule or schedule)


def _refit_after_costume(window, bridge, *, schedule=None, cover=None,
                         scale_before=None, scale_epoch_before=0,
                         previous=None, wait_stable=None) -> None:
    """换装后重裁窗：新模型可见 bbox/格式可能不同，沿用同一条 fit 流程（按新模型路径走缓存）。

    清掉旧 `_base_fit`/`_fitted`，避免缩放换算用到上一个模型的包围盒；
    moc→moc3 时基础画布高度不同，一并更新 `window.base_canvas`。
    ``schedule(delay_ms, fn)`` 可注入（测试用同步调度，不依赖 Qt 事件循环）。
    ``cover`` 是 `_begin_costume_cover` 的返回值：fit 结束（成功/失败/放弃）后恢复画面。
    ``scale_before``：换装前缩放，fit 结束后先恢复再恢复画面（task-40）。
    ``previous``：旧服装 `(costume, args, refit_schedule)`，画面不稳定时回滚用（task-41）。
    """
    manifest = getattr(bridge, "manifest", None)
    try:
        fmt = str(getattr(manifest, "model_format", "") or "")
        if fmt == "moc3":
            window.base_canvas = (int(window.base_canvas[0]), 800)
        elif fmt == "moc":
            window.base_canvas = (int(window.base_canvas[0]), 500)
    except Exception:                                  # noqa: BLE001
        log.debug("更新 base_canvas 失败", exc_info=True)
    window._fitted = False
    window._base_fit = None
    if not getattr(window, "fit_to_model", False):
        log.info("换装完成（fit_to_model=False，未重裁窗）")
        _finish_costume_refit(window, bridge, manifest, cover, scale_before,
                              scale_epoch_before, "ok", previous=previous,
                              wait_stable=lambda _w: True)
        return
    if schedule is None:
        from PySide6.QtCore import QTimer

        def schedule(delay_ms: int, fn) -> None:       # noqa: E306
            QTimer.singleShot(int(delay_ms), fn)

    def _finished(status: str) -> None:
        # task-43：收尾函数本身抛异常时也必须把遮罩收回来（否则窗口永远隐藏），
        # 所以这里再包一层：记录异常 + 强制恢复显示（`_end_costume_cover` 幂等）。
        try:
            _finish_costume_refit(window, bridge, manifest, cover, scale_before,
                                  scale_epoch_before, status, previous=previous,
                                  wait_stable=wait_stable)
        except Exception:                              # noqa: BLE001
            log.exception("[pet.menu] 换装收尾异常（强制恢复画面）")
            _end_costume_cover(window, cover)

    schedule(120, lambda: _schedule_fit(window, bridge, on_finished=_finished))
    log.info("换装后重新裁窗已排队（新模型 bbox 可能不同）")


def _open_chat_via_double_hit(bridge, window, *, schedule=None) -> None:
    """菜单「打开聊天窗」：连发两次 `pet.hit`（间隔 120ms < host 的 450ms 窗口）。

    D-050 ①：以前取点是 `(canvas_w/2, canvas_h*0.3)` —— 这个位置在**模型上方空白区**，
    `bridge.request_hit` 里 `hit_test` 返回空就直接 return、**不发消息**，所以 host 永远收不到两次 hit
    （用户点「打开聊天窗」没反应）。现在改成：

    1. 取**模型可见包围盒**（`window.crop.bbox`）中心偏上 45%；
    2. 多候选回退：45% → 55% → 35%，依次 `hit_test`，取第一个命中；
    3. 全 miss → `log.warning`（不再静默）；
    4. 命中点连发两次（间隔 120ms），契约 v2 不动；
    5. **D-051**：两次都用 `react=False` —— 合成 hit 只供 host「450ms 两次→开聊天窗」判定，
       不触发 `executor.on_click`，否则会把持久 `smile01` 顶成 `kime01`（生气脸）。

    ``schedule`` 可注入（测试用 `lambda ms, fn: fn()` 同步执行）。
    """
    if schedule is None:
        from PySide6.QtCore import QTimer

        schedule = lambda delay_ms, fn: QTimer.singleShot(int(delay_ms), fn)  # noqa: E731

    crop = getattr(window, "crop", None)
    canvas_w = int(getattr(crop, "canvas_size", (window.width(), window.height()))[0]) \
        if crop is not None else int(window.width())
    canvas_h = int(getattr(crop, "canvas_size", (window.width(), window.height()))[1]) \
        if crop is not None else int(window.height())
    bbox = getattr(crop, "bbox", None) if crop is not None else None

    candidates: list[tuple[float, float]] = []
    if bbox and len(bbox) == 4:
        left, upper, right, lower = (float(v) for v in bbox)
        centre_x = (left + right) / 2.0
        span = max(1.0, lower - upper)
        candidates = [
            (centre_x, upper + span * 0.45),           # 胸部偏上：稳命中 body/head
            (centre_x, upper + span * 0.55),
            (centre_x, upper + span * 0.35),
        ]
    if not candidates:
        candidates = [(canvas_w / 2.0, canvas_h * 0.5), (canvas_w / 2.0, canvas_h * 0.4)]

    renderer = getattr(bridge, "renderer", None)
    hit_test = getattr(renderer, "hit_test", None)
    chosen: tuple[float, float, str] | None = None
    if callable(hit_test):
        for cx, cy in candidates:
            try:
                area = str(hit_test(float(cx), float(cy)) or "")
            except Exception:                          # noqa: BLE001
                area = ""
            if area:
                chosen = (float(cx), float(cy), area)
                break
    else:                                              # 没有 hit_test（桩）→ 取第一个候选
        chosen = (candidates[0][0], candidates[0][1], "")

    if chosen is None:
        log.warning("[pet.menu] 打开聊天窗：所有候选点都没命中模型（bbox=%s canvas=%sx%s 候选=%s）",
                    bbox, canvas_w, canvas_h,
                    [(round(cx, 1), round(cy, 1)) for cx, cy in candidates])
        return

    x, y, area = chosen
    log.info("右键菜单：打开聊天窗 → 命中 %r @ (%.0f, %.0f) → 连发两次 pet.hit"
             "（合成点击 react=False，不触发本地反应）", area, x, y)

    def _fire(label: str) -> None:
        try:
            # D-051：合成点击必须 react=False —— 只给 host 判双击，不触发本地点击反应
            sent = bridge.request_hit(float(x), float(y), react=False)
        except Exception:                              # noqa: BLE001
            log.exception("%s pet.hit 发送异常", label)
            return
        if not sent:
            # D-050 ①-3：request_hit 返回空必须告警（以前静默吞掉，是本次难查的主因）
            log.warning("[pet.menu] %s pet.hit 未送出：hit_test 在 (%.0f, %.0f) 返回空", label, x, y)

    schedule(0, lambda: _fire("第一次"))
    schedule(120, lambda: _fire("第二次"))


def _quit_from_menu(bridge) -> None:
    """右键菜单「退出」：先礼后兵——通知 host、停桥、退 Qt（不留孤儿进程）。"""
    from PySide6.QtWidgets import QApplication

    log.info("用户从右键菜单退出：shutdown bridge + quit Qt")
    try:
        bridge._send(contracts.pet_error("user_quit", "用户从右键菜单退出（预期行为）", fatal=True))
    except Exception:                                  # noqa: BLE001
        pass
    try:
        bridge.shutdown("right-click menu")
    except Exception:                                  # noqa: BLE001
        log.debug("bridge shutdown 失败", exc_info=True)
    app = QApplication.instance()
    if app is not None:
        app.quit()


def _show_hidden(window) -> str:
    """`--hidden`：有 Qt 有真渲染，但窗口不可见。

    按 D-031 ③：`WA_DontShowOnScreen` 在 Windows+QOpenGLWidget 上不可靠、`offscreen` 平台没 GL，
    所以用「**移出屏幕 + 透明度 0 + 不抢焦点**」，`show()` 后 GL 正常、人眼看不到。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    widget = getattr(window.renderer, "widget", None)
    window.setWindowOpacity(0.0)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.move(-10000, -10000)
    window.show()
    for _ in range(60):
        QApplication.processEvents()
    if bool(getattr(widget, "_initialized_gl", False)):
        return "offscreen(-10000,-10000)+opacity0"
    return "offscreen-degraded(no GL)"


def _representative_motions(manifest) -> list[str]:
    """每个动作组挑一个代表动作（求并集包围盒用；最坏情况 14 个）。"""
    if manifest is None:
        return []
    groups = manifest.motion_groups
    out: list[str] = []
    for group in sorted(groups):
        names = groups[group]
        if names:
            # 优先不带方向后缀的（更典型），否则第一个
            plain = [n for n in names if not n.lower().endswith(("_l", "_r", "_left", "_right"))]
            out.append((plain or names)[0])
    return out


def _idle_motion(manifest) -> str:
    if manifest is None:
        return ""
    from pet.naming import is_idle_motion

    for name in manifest.motion_names:
        if is_idle_motion(name):
            return str(name)
    return ""


def _fit_cache_path():
    return APP_ROOT / "_data" / "fit_cache.json"


def _model_fingerprint(manifest) -> str:
    """模型**内容指纹**（task-2）：裁窗缓存按它失效，模型文件被替换/重新 patch 后自动重扫。

    口径：模型目录下所有文件的 ``相对路径|size|mtime_ns``（含 model.json / moc / mtn / 纹理），
    sha1 取前 16 位。``.zst::member`` 归档模型退化为「归档路径|size|mtime」。
    任何异常（目录读不了、归档不存在）→ ``""``，调用方退回「无指纹」旧语义（只按路径+画布做 key）。
    """
    import hashlib
    from pathlib import Path

    model_path = str(getattr(manifest, "model_path", "") or "")
    if not model_path:
        return ""
    try:
        if "::" in model_path:                         # `<char>.zst::<costume>/model.json`
            archive = Path(model_path.split("::", 1)[0])
            stat = archive.stat()
            seed = f"archive|{archive.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
            return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
        root = Path(model_path).parent
        rows: list[str] = []
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            stat = item.stat()
            rows.append(f"{item.relative_to(root).as_posix()}|{stat.st_size}|{stat.st_mtime_ns}")
        if not rows:                                   # 空目录（异常）→ 不指纹
            return ""
        seed = f"dir|{root.resolve()}|" + "|".join(rows)
        return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
    except Exception:                                  # noqa: BLE001
        log.debug("模型指纹计算失败（退回无指纹缓存 key）", exc_info=True)
        return ""


def _fit_cache_key(manifest, base_canvas, fingerprint: str = "") -> str:
    """裁窗缓存 key = ``model_path|WxH[|指纹]``。

    指纹进 key（而不是进 entry）→ **完全不改缓存文件格式**：旧的 flat ``key -> [bbox]``
    条目照旧可读（无指纹条目走兼容路径），也不会和正在跑的旧版本进程互相写坏。
    """
    model_path = str(getattr(manifest, "model_path", "") or "")
    key = f"{model_path}|{int(base_canvas[0])}x{int(base_canvas[1])}"
    if fingerprint:
        key += f"|{fingerprint}"
    return key


def _read_fit_cache(key: str):
    """读裁窗缓存（命中就跳过代表动作的并集扫描）。"""
    import json
    from pathlib import Path

    path = Path(_fit_cache_path())
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                  # noqa: BLE001
        return None
    box = data.get(key) if isinstance(data, dict) else None
    if isinstance(box, list) and len(box) == 4:
        try:
            return tuple(int(v) for v in box)
        except (TypeError, ValueError):
            return None
    return None


def _write_fit_cache(key: str, bbox) -> None:
    """写裁窗缓存：读-改-写 + 原子替换（写坏/半截文件不会让下次读崩）。"""
    import json
    import os
    import tempfile

    path = _fit_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8")) or {}
            except Exception:                          # noqa: BLE001
                data = {}
        if not isinstance(data, dict):
            data = {}
        data[key] = [int(v) for v in bbox]
        fd, tmp_name = tempfile.mkstemp(prefix=".fit_cache-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_name, path)
        except Exception:                              # noqa: BLE001
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except Exception:                                  # noqa: BLE001
        log.debug("写裁窗缓存失败", exc_info=True)


def _measured_canvas(renderer) -> tuple[int, int] | None:
    """D-049：**实测**渲染控件画布尺寸（不用请求值；widget 不在就 None）。"""
    widget = getattr(renderer, "widget", None)
    if widget is None:
        return None
    try:
        return (max(1, int(widget.width())), max(1, int(widget.height())))
    except Exception:                                  # noqa: BLE001
        return None


def _bbox_fits_canvas(bbox, canvas, *, slack: int = 2) -> bool:
    """D-049 ③：缓存 bbox 必须落在**基础画布**里，否则是脏数据 → 强制重扫。

    老 bug 会在扫描期间把画布改大（2×/4×），于是 bbox 也被写成 2×/4×，
    却仍挂在 ``model|400x500`` 这个 key 下；这种条目读出来会直接复现「只显示模型 1/4」。
    """
    try:
        left, upper, right, lower = (int(v) for v in bbox)
        width, height = int(canvas[0]), int(canvas[1])
    except (TypeError, ValueError, IndexError):
        return False
    if not (left < right and upper < lower):
        return False
    return (-slack <= left and -slack <= upper
            and right <= width + slack and lower <= height + slack)


def _apply_deferred_view(window, bridge, view) -> None:
    """D-049：应用 fit 期间被门闩暂存的 `pet.view`（此时 base_fit 已落定）。

    顺序：先按 host 比例重裁（用 base_fit 比例换算，不重扫），再补 fps/quality/opacity 等；
    **不让 set_view 再改画布** —— `set_view` 的 `int()` 截断与 `canvas_for_scale` 的 `round()`
    可能差 1px，会把刚裁好的 crop 弄失配（1px 也是「点歪」）。
    """
    host_scale = None
    if view.scale is not None:
        try:
            host_scale = clamp_scale(view.scale)
        except (TypeError, ValueError):
            host_scale = None
    log.info("fit 结束 → 应用 fit 期间暂存的 pet.view: %s", view)
    if host_scale is not None and abs(host_scale - float(window.scale)) > 1e-4:
        log.warning("D-049：host pet.view 比例 %.4f ≠ 本地 %.4f → 按 host 重裁一次",
                    host_scale, float(window.scale))
        window.apply_scale(host_scale, force=True)
    patch = replace(view, scale=None)
    apply_view = getattr(bridge, "apply_view", None)
    try:
        if callable(apply_view):
            apply_view(patch)
        else:
            window.renderer.set_view(patch)
    except Exception:                                  # noqa: BLE001
        log.exception("应用暂存的 pet.view 失败")


def _fit_once(window, bridge, *, per_motion_s: float = 0.5) -> str:
    """跑一次「基础画布扫描 + 裁窗」，返回 ``"ok"`` / ``"retry"`` / ``"failed:<原因>"``。

    D-049 三条加固（对应 HANDOVER-S2 §4 的修法方向）：
    1. fit 前 `bridge.begin_fit()` 开门闩：期间 host 的 `pet.view` 只暂存，**不许改画布**；
    2. `set_base_fit` 用**实测** `renderer.widget.size()` 作画布；与基础画布不一致 → warning + 重试；
    3. 读 `fit_cache` 时校验 bbox 落在基础画布内，脏数据 → 丢弃重扫（并在成功后覆写）。
    """
    renderer = window.renderer
    widget = getattr(renderer, "widget", None)
    if widget is None:
        return "failed:没有渲染控件"
    base_canvas = canvas_for_scale(1.0, base=window.base_canvas)
    current_scale = float(window.scale)
    manifest = getattr(bridge, "manifest", None)
    # task-2：缓存 key 带**模型内容指纹**（模型目录 路径+size+mtime）→ 模型被重新 patch 后自动失效重扫。
    fingerprint = _model_fingerprint(manifest)
    key = _fit_cache_key(manifest, base_canvas, fingerprint)
    legacy_key = _fit_cache_key(manifest, base_canvas)
    cached = _read_fit_cache(key)
    cache_source = "指纹缓存" if cached is not None else ""
    if cached is not None and not _bbox_fits_canvas(cached, base_canvas):
        log.warning("[D-049] fit_cache 与基础画布 %dx%d 不符（bbox=%s）→ 丢弃并强制重扫",
                    base_canvas[0], base_canvas[1], cached)
        cached = None
        cache_source = ""
    dirty_legacy = False
    if cached is None and legacy_key != key:
        # 兼容旧格式条目（key 里没有指纹，老版本/跑着旧代码的进程写的）：命中仍可用，但没有失效校验。
        legacy = _read_fit_cache(legacy_key)
        if legacy is not None:
            if _bbox_fits_canvas(legacy, base_canvas):
                cached = legacy
                cache_source = "旧格式缓存（无指纹，兼容命中）"
                log.info("[fit-cache] 命中旧格式条目（无指纹，无法校验模型是否变更）：%s", legacy_key)
            else:
                log.warning("[D-049] fit_cache（旧格式）与基础画布 %dx%d 不符（bbox=%s）"
                            "→ 丢弃并强制重扫", base_canvas[0], base_canvas[1], legacy)
                dirty_legacy = True

    begin_fit = getattr(bridge, "begin_fit", None)
    end_fit = getattr(bridge, "end_fit", None)
    if callable(begin_fit):
        begin_fit()
    deferred = None
    status = "retry"
    fit_started = time.perf_counter()
    try:
        # ① 扫描画布钉在 1×（无条件 resize：即便 scale=1，也防 host 已把画布改过）
        renderer.resize(*base_canvas)
        for _ in range(6):
            renderer.process_events()
        info = window.fit_window_to_model(
            use_union=True, per_motion_s=per_motion_s, bbox_override=cached)
        if not info.get("ok"):
            log.warning("[D-049] 裁窗未成功：%s", info.get("reason"))
            status = "retry"
        else:
            # ② 实测画布 == 基础画布，否则说明扫描期间画布被别的路径改过 → 本次作废
            measured = tuple(_measured_canvas(renderer) or base_canvas)
            requested = tuple(int(v) for v in (info.get("canvas_size") or base_canvas)[:2])
            if measured != tuple(base_canvas) or requested != tuple(base_canvas):
                log.warning("[D-049] 裁窗画布不一致（请求 %s / 入口 %s / 实测 %s）→ 作废重试",
                            base_canvas, requested, measured)
            else:
                window.set_base_fit(info["bbox"], measured)
                if not cached:
                    _write_fit_cache(key, info["bbox"])
                    if dirty_legacy:
                        # 旧格式脏条目已证明是错的：顺手用重扫结果自愈（老代码进程也会读它）。
                        _write_fit_cache(legacy_key, info["bbox"])
                    # 扫描期间我们直接动过渲染器（播了 14 个动作）→ 让执行器作废在飞状态，
                    # 否则它会一直等 IsMotionFinished，最后靠 9 s 硬清收场。
                    executor = getattr(bridge, "executor", None)
                    if executor is not None:
                        try:
                            executor.reset("fit union scan")
                        except Exception:                          # noqa: BLE001
                            log.debug("executor reset 失败", exc_info=True)
                elif cache_source.startswith("旧格式"):
                    # 兼容命中的旧条目顺手迁移成「带指纹」条目：下次起就有失效校验（不重扫）。
                    _write_fit_cache(key, info["bbox"])
                    log.info("[fit-cache] 旧格式条目已升级为指纹条目：%s", key)
                log.info("fit_to_model 完成: 窗口 %s → %s，画布 %s（实测 %s），offset=%s，"
                         "模型 %s px 高（%s，耗时 %.0f ms）",
                         info["window_before"], info["window_after"], info["canvas_size"],
                         measured, info["offset"], info["model_height_screen"],
                         ("走缓存：" + cache_source) if cached else "并集扫描",
                         (time.perf_counter() - fit_started) * 1000.0)
                status = "ok"
    except Exception:                                      # noqa: BLE001
        log.exception("[D-049] 裁窗失败")
        status = "retry"
    finally:
        if callable(end_fit):
            deferred = end_fit()

    # ③ 门闩已关：回到「host 期望比例 / 本地比例」（按 base_fit 比例换算，秒级、不重扫）。
    # host 期望比例来源：fit 期间暂存的 view > 之前已应用的 view > 启动参数。
    host_scale = None
    if deferred is not None and deferred.scale is not None:
        host_scale = float(deferred.scale)
    else:
        last_scale = getattr(bridge, "last_view_scale", None)
        if last_scale is not None:
            host_scale = float(last_scale)
    if status == "ok":
        final_scale = clamp_scale(host_scale) if host_scale is not None else current_scale
        if abs(final_scale - 1.0) > 1e-4:
            # force=True：host 的 ViewParams 可能已经把画布改过，window.scale 会 no-op
            window.apply_scale(final_scale, force=True)
    if deferred is not None:
        _apply_deferred_view(window, bridge, deferred)
    return status


def _schedule_fit(window, bridge, attempt: int = 0, on_finished=None) -> None:
    """模型加载 + 首帧绘制完成后才能量包围盒 → 轮询重试。

    **必须在 `pet.ready` 之后裁窗**：并集扫描要逐个播 14+ 个动作（约 3–5 s），
    如果在 `load_model()` 里被事件循环带起来，会把这个耗时算进「host 等 ready」的时间
    （上一版实测 ready 被拖了 5 s）。所以门条件加上 `ready_sent > 0`。

    扫描结果按「模型路径 + 画布尺寸」缓存到 `app/_data/fit_cache.json`：
    第二次启动直接读缓存，不再让角色先跳一遍 14 个动作。
    具体一次裁窗的 D-049 竞态加固在 `_fit_once()` 里（可单测，不依赖 Qt）。
    ``on_finished(status)``：本流程**最终**结束（"ok" / "failed:*" / "giveup"）时回调一次；
    换装后的重裁窗用它恢复画面/处理排队请求（task-38）。
    """
    from PySide6.QtCore import QTimer

    if not window.fit_to_model:
        if on_finished is not None:
            on_finished("ok")
        return

    def _finish(status: str) -> None:
        if on_finished is not None:
            on_finished(status)

    def _try() -> None:
        renderer = window.renderer
        ready_model = getattr(getattr(renderer, "widget", None), "model", None) is not None
        ready_sent = int(getattr(bridge, "ready_sent", 0)) > 0
        if not (ready_model and ready_sent):
            if attempt < 60:
                _schedule_fit(window, bridge, attempt + 1, on_finished=on_finished)
            else:
                log.warning("裁窗放弃：模型/ready 一直未就绪")
                _finish("giveup")
            return

        status = _fit_once(window, bridge)
        if status == "retry":
            if attempt < 60:
                log.info("裁窗重试（第 %d 次）", attempt + 1)
                _schedule_fit(window, bridge, attempt + 1, on_finished=on_finished)
            else:
                log.warning("裁窗放弃：重试次数用尽（最后一次：%s）", status)
                _finish("giveup")
        elif status.startswith("failed:"):
            log.warning("裁窗放弃：%s", status.split(":", 1)[-1])
            _finish(status)
        else:
            _finish("ok")

    QTimer.singleShot(200, _try)


def run_headless(bridge: PetBridge, args: argparse.Namespace) -> int:
    """无 Qt：本线程按 60 Hz 调 ``pump()``（``pump`` 有线程断言，所以**不能**放到 Ticker 线程里）。

    Ticker 在这里只用来做「到点」的替代品，见 `--no-gui` 的自证场景；真正跑长时优先用 GUI 模式。
    """
    import time

    bridge.start()
    if bridge.manifest is None:
        bridge._send(contracts.pet_error("model_load_failed", "无模型清单（headless）", fatal=True))
    log.info("pet up (headless mode, renderer=%s)", type(bridge.renderer).__name__)
    deadline = time.monotonic() + args.seconds if args.seconds > 0 else None
    try:
        while not bridge.stopping:
            bridge.pump()
            if deadline is not None and time.monotonic() >= deadline:
                break
            time.sleep(1 / 60)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.shutdown("headless exit")
    return 0


def _force_utf8_stdio() -> None:
    """被 `*> 文件` 重定向时 Python 默认按 cp936 写日志 → 证据贴出来全是乱码。

    统一按 UTF-8 且行缓冲（否则进度会拖到退出才落盘）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:                              # noqa: BLE001
            pass


#: 崩溃日志句柄由 faulthandler 持有；文件在正常退出时也保留（下次崩溃能对上现场）。
_CRASH_LOG_HANDLE = None
_CRASH_LOG_PATH: Path | None = None
#: 我们自己写进崩溃日志的行（身份头/桥信息）。C 层 faulthandler 的 dump 不在这里，
#: 干净退出时据此裁剪，把 LuaJIT 的 SEH 噪声丢掉、只留身份。
_CRASH_OWN_LINES: list[str] = []


def _compact_crash_log_on_clean_exit() -> None:
    """正常退出时把崩溃日志裁回「身份头」——LuaJIT 用 SEH 做错误展开，faulthandler 会把
    被 lupa 接住的 Lua 错误也逐条 dump（实测每次 100+ 条、约 200 KB），纯噪声。

    只有进程走到正常退出才会执行到这里；真崩溃（0xC0000005 等）不会走 atexit，
    完整 dump 保留。"""
    if _CRASH_LOG_PATH is None or not _CRASH_OWN_LINES:
        return
    try:
        if _CRASH_LOG_HANDLE is not None:
            try:
                import faulthandler as _fh

                _fh.disable()                                  # 先摘掉，别让它在 close 后再写
            except Exception:                                  # noqa: BLE001
                pass
            _CRASH_LOG_HANDLE.flush()
            _CRASH_LOG_HANDLE.close()
        body = "\n".join(_CRASH_OWN_LINES) + "\nexit=clean（无原生崩溃；faulthandler 噪声已裁剪）\n"
        _CRASH_LOG_PATH.write_text(body, encoding="utf-8")
    except Exception:                                          # noqa: BLE001
        logging.getLogger("pet").debug("裁剪崩溃日志失败（忽略）", exc_info=True)


def _crash_log_write(*lines: str) -> bool:
    """向当前崩溃日志追加若干行并 **立刻 flush**。没有句柄 / 写失败都只记 debug，不抛。"""
    handle = _CRASH_LOG_HANDLE
    if handle is None or not lines:
        return False
    try:
        handle.write("\n".join(str(line) for line in lines) + "\n")
        handle.flush()
        _CRASH_OWN_LINES.extend(str(line) for line in lines)
        return True
    except Exception:                                          # noqa: BLE001
        logging.getLogger("pet").debug("崩溃日志追加失败（忽略）", exc_info=True)
        return False


def _expected_renderer_name(args: argparse.Namespace) -> str:
    """不建渲染器也能判定的类型；与 `_build_renderer` 的入口分支保持一致。"""
    return "StubRenderer" if (args.renderer == "stub" or args.no_gui) else "Live2DRenderer"


def _model_path_hint(args: argparse.Namespace) -> str:
    """崩溃头里先报候选模型路径（只查目录，不做完整 manifest 解析，避免拖慢启动）。"""
    try:
        candidates = pathsmod.model_candidates(args.character, args.costume, args.models_dir)
        return candidates[0] if candidates else "<not found>"
    except Exception as exc:                                   # noqa: BLE001
        return f"<resolve failed: {type(exc).__name__}: {exc}>"


def _crash_identity_lines(args: argparse.Namespace) -> list[str]:
    """身份头：时间戳 / argv / 角色服装缩放 / 模型路径 / 渲染器类型（不含 faulthandler 状态）。"""
    return [
        # 第一行保持「一个字段一行」中最关键的身份字段，崩溃后 eye-ball 即可定位。
        f"ts={time.strftime('%Y-%m-%dT%H:%M:%S%z')} pid={os.getpid()} "
        f"character={args.character} active_costume={args.costume} "
        f"scale={args.scale} renderer={_expected_renderer_name(args)}",
        f"model_path={_model_path_hint(args)}",
        f"argv={sys.argv!r}",
        f"models_dir={args.models_dir} renderer_requested={args.renderer} "
        f"no_gui={bool(args.no_gui)} quality={args.quality} fps={args.fps}",
    ]


def _enable_crash_log(args: argparse.Namespace | None = None) -> None:
    """原生崩溃（段错误/abort/GPU 驱动）也留证据：faulthandler 写 _data/logs/pet-crash-*.log。

    顺序要求：**先建文件写身份头并 flush，再注册 faulthandler** —— 头部不会因为
    faulthandler 注册失败而丢失；注册结果再追加到同一文件并 flush。
    """
    global _CRASH_LOG_HANDLE, _CRASH_LOG_PATH
    try:
        import faulthandler

        log_dir = APP_ROOT / "_data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"pet-crash-{time.strftime('%Y%m%d-%H%M%S')}.log"
        handle = open(path, "a", encoding="utf-8")            # noqa: SIM115
        _CRASH_LOG_HANDLE = handle
        _CRASH_LOG_PATH = path

        identity = _crash_identity_lines(args) if args is not None else [
            f"ts={time.strftime('%Y-%m-%dT%H:%M:%S%z')} pid={os.getpid()}",
        ]
        handle.write("\n".join(identity) + "\n")
        handle.flush()                                         # 身份头先落盘
        _CRASH_OWN_LINES.extend(identity)
        atexit.register(_compact_crash_log_on_clean_exit)

        # 逃生开关：LuaJIT 用 SEH（0xE24C4A02）做错误展开，faulthandler 会把**被 lupa 接住**的
        # Lua 错误也逐条 dump（实测每次运行 100+ 条，纯噪声，会淹没真正的 0xC0000005）。
        # 设 MASHIRO_PET_FAULTHANDLER=0 可只留身份头、不注册 faulthandler。
        _fh_flag = str(os.environ.get("MASHIRO_PET_FAULTHANDLER", "1")).strip().lower()
        if _fh_flag in ("0", "false", "no", "off"):
            _crash_log_write("faulthandler=skipped (MASHIRO_PET_FAULTHANDLER=0)")
            return

        try:
            # 3.12 实测：all_threads=True 时，LuaJIT 高频 SEH（0xE24C4A02）+ 跨线程 dump 会偶发
            # 在「dump 另一个线程的栈」时踩到访问违例（0xC0000005，崩溃日志最后一帧是 asyncio 线程
            # 且行号=0）。渲染崩溃只关心**当前线程**（Qt/渲染全在主线程），所以只 dump 当前线程。
            faulthandler.enable(file=handle, all_threads=False)
            enabled = bool(faulthandler.is_enabled())
            _crash_log_write(f"faulthandler={'enabled' if enabled else 'disabled'}")
        except Exception as exc:                               # noqa: BLE001
            _crash_log_write(f"faulthandler=disabled ({type(exc).__name__}: {exc})")
            logging.getLogger("pet").debug("faulthandler 启用失败（忽略）", exc_info=True)
    except Exception:                                          # noqa: BLE001
        logging.getLogger("pet").debug("faulthandler 启用失败（忽略）", exc_info=True)


def _crash_log_bridge_identity(bridge, manifest_failure: str = "") -> None:
    """桥建好后补记「实际」渲染器与模型清单路径（身份头里的是启动时推断值）。"""
    manifest = getattr(bridge, "manifest", None)
    actual_renderer = type(getattr(bridge, "renderer", None)).__name__
    _crash_log_write(
        f"renderer_actual={actual_renderer}",
        f"manifest_model_path={getattr(manifest, 'model_path', '-') if manifest is not None else '-'}",
        f"manifest_model_format={getattr(manifest, 'model_format', '-') if manifest is not None else '-'}",
        f"manifest_error={manifest_failure or '-'}",
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _enable_crash_log(args)
    _force_utf8_stdio()
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)-12s %(message)s",
    )

    bridge, manifest_failure = build_bridge(args)
    _crash_log_bridge_identity(bridge, manifest_failure)
    if args.no_gui or not _wgui_available():
        if not args.no_gui:
            log.warning("PySide6 不可用，退回 headless 模式")
        return run_headless(bridge, args)
    return run_gui(bridge, args, manifest_failure)


if __name__ == "__main__":
    raise SystemExit(main())
