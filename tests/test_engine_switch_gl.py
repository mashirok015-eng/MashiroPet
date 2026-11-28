"""task-42 换装引擎端到端自检（真 GL、离屏窗口）。

验证真机上「换装后偶发 draw failed / 闪一下」的修复链路：

1. **换模重建 LuaJIT state**：换装前后 Lua state 对象必须不同（旧模型静态状态不残留）；
   换装后 `IDrawData.totalMinOrder/MaxOrder` 只反映当前模型（resetDrawOrders 生效）。
2. **换装后 `get_param` 可用**：hold 面部锁不再静默失效（旧实现读旧模型 renderer → None）。
3. **patch idle01.mtn 不再注入幽灵参数**：播 idle01 后 modelContext 参数数不变、
   没有 `fps/fadein/fadeout/fadein:…` 这类参数。
4. **单帧 draw 失败 → 同帧重试恢复**：注入一次引擎异常，帧仍完整（画面非空）、
   `retry_recoveries≥1` 且 `failures_total==0`（不吞错：重试仍失败会走常规失败处理）。
5. 换装 + 2s 播放期间 stderr 无 `Live2D draw failed`。

缺 PySide6/lupa/OpenGL 或拿不到 GL 上下文时打印 SKIP 并返回 0（保持回归可跑）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
RENDER_DIR = APP_ROOT / "pet" / "render"
if str(RENDER_DIR) not in sys.path:
    sys.path.insert(0, str(RENDER_DIR))

MODEL_ROOT = APP_ROOT / "resources" / "models_patched" / "mashiro"
COSTUMES = ["live_event_318_ur", "dream_festival_5_ur"]
FAILS: list[str] = []


def check(label: str, got, want) -> None:
    ok = got == want
    print("  [%s] %s = %r (want %r)" % ("PASS" if ok else "FAIL", label, got, want))
    if not ok:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    ok = bool(value)
    print("  [%s] %s = %r" % ("PASS" if ok else "FAIL", label, value))
    if not ok:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


class _Capture:
    def __init__(self, passthrough):
        self.passthrough = passthrough
        self.lines: list[str] = []
        self._buf = ""

    def write(self, text):
        self.passthrough.write(text)
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self.lines.append(line)

    def flush(self):
        self.passthrough.flush()

    def __getattr__(self, name):
        return getattr(self.passthrough, name)


def _pump(renderer, seconds: float) -> None:
    deadline = time.monotonic() + float(seconds)
    while time.monotonic() < deadline:
        renderer.process_events()
        time.sleep(0.002)


def _lua_state_id(renderer):
    runtime = getattr(getattr(renderer._live2d, "_moc_runtime", None), "_lua", None)
    return id(runtime) if runtime is not None else None


def _engine_snapshot(renderer) -> dict:
    runtime = renderer._live2d._moc_runtime._lua
    renderer_table = renderer.widget.model._delegate._renderer
    # reader 必须按 Lua state 缓存：换装会重建 state，旧 state 的函数不能拿来调用。
    cached = getattr(renderer, "_engine_snapshot_cache", None)
    if cached is None or cached[0] is not runtime:
        fn = runtime.execute(b"""
            return function(rend)
                local out = {}
                local ctx = rend.model.live2DModel:getModelContext()
                out.param_count = #ctx.paramIdList
                local bogus = {}
                for i = 1, #ctx.paramIdList do
                    local s = tostring(ctx.paramIdList[i])
                    if s == "fps" or s == "fadein" or s == "fadeout" or string.find(s, ":", 1, true) then
                        bogus[#bogus + 1] = s
                    end
                end
                out.bogus_count = #bogus
                local IDrawData = require("live2d.core.draw.idraw_data")
                out.total_min = IDrawData.getTotalMinOrder()
                out.total_max = IDrawData.getTotalMaxOrder()
                return out.param_count, out.bogus_count, out.total_min, out.total_max
            end
        """)
        renderer._engine_snapshot_cache = (runtime, fn)
        cached = renderer._engine_snapshot_cache
    fn = cached[1]
    count, bogus, tmin, tmax = fn(renderer_table)
    return {"param_count": int(count), "bogus_count": int(bogus),
            "total_min": int(tmin), "total_max": int(tmax)}


def _alpha_bbox(renderer):
    box = renderer.model_bbox()
    return box


def main() -> int:
    try:
        import lupa  # noqa: F401
        import OpenGL  # noqa: F401
        from PySide6.QtWidgets import QApplication  # noqa: F401
    except Exception as exc:                            # noqa: BLE001
        print(f"SKIP: 缺渲染依赖（{exc}）")
        return 0
    if not (MODEL_ROOT / COSTUMES[0]).exists() or not (MODEL_ROOT / COSTUMES[1]).exists():
        print("SKIP: 模型资源不在（resources/models_patched/mashiro）")
        return 0

    import pet.render.live2d as l2d

    real_stderr = sys.stderr
    capture = _Capture(real_stderr)
    sys.stderr = capture
    renderer = None
    try:
        l2d.Live2DRenderer.prepare_qt(False)
        renderer = l2d.Live2DRenderer(quality="balanced", fps=60, vsync=False,
                                      offscreen=True, show=True)
        _pump(renderer, 1.5)
        widget = renderer.widget
        if not renderer._gl_ready():
            print("SKIP: GL 上下文未就绪（该环境无离屏 GL）")
            return 0

        print("\n[1] 换装：LuaJIT state 重建 + get_param 生命周期")
        r1 = renderer.load_model(str(MODEL_ROOT / COSTUMES[0] / "model.json"))
        _pump(renderer, 0.6)
        check("载入 A 成功", r1.ok, True)
        state_a = _lua_state_id(renderer)
        eye_a = renderer.get_param("PARAM_EYE_L_OPEN")
        check_true("A 的 get_param 有值", eye_a is not None)
        snap_a = _engine_snapshot(renderer)

        r2 = renderer.load_model(str(MODEL_ROOT / COSTUMES[1] / "model.json"))
        _pump(renderer, 0.6)
        check("换装 B 成功", r2.ok, True)
        state_b = _lua_state_id(renderer)
        check_true("换装后 Lua state 已重建", state_b is not None and state_b != state_a)
        eye_b = renderer.get_param("PARAM_EYE_L_OPEN")
        mouth_b = renderer.get_param("PARAM_MOUTH_OPEN_Y")
        check_true("换装后 get_param 仍有值（hold 面部锁不失效）", eye_b is not None)
        check_true("换装后 get_param 第二项有值", mouth_b is not None)
        snap_b = _engine_snapshot(renderer)
        check_true("B 的 drawOrder 极值重新统计（不继承 A）", snap_b["total_min"] >= snap_a["total_min"])

        print("\n[2] patch idle01.mtn 不再注入幽灵参数")
        before = _engine_snapshot(renderer)
        renderer.start_motion("idle01", loop=True)
        renderer.start_motion("surprised01", loop=False)
        _pump(renderer, 1.0)
        renderer.clear_motions()
        renderer.start_motion("idle01", loop=True)
        _pump(renderer, 0.4)
        after = _engine_snapshot(renderer)
        check("播动作前后参数数不变", after["param_count"], before["param_count"])
        check("无 fps/fadein:/fadeout: 幽灵参数", after["bogus_count"], 0)

        print("\n[3] 单帧 draw 失败 → 同帧重试恢复（画面不闪）")
        delegate = widget.model._delegate
        real_draw = delegate.Draw
        calls = {"n": 0}

        def flaky_draw():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError(
                    "pivot_manager.lua:43: attempt to index local 'aH' (a number value)")
            return real_draw()

        delegate.Draw = flaky_draw
        try:
            bbox = None
            for _ in range(3):
                renderer.widget.grabFramebuffer()
                bbox = _alpha_bbox(renderer)
                if bbox:
                    break
            stats = widget.draw_transition_stats()
        finally:
            delegate.Draw = real_draw
        check_true("注入的失败确实发生了", calls["n"] >= 2)
        check_true("重试恢复计数 ≥ 1", stats["retry_recoveries"] >= 1)
        check("重试恢复后不算 draw failed", stats["failures_total"], 0)
        check_true("重试后画面非空（模型真的画出来了）", bbox is not None)
        print("  帧包围盒 =", bbox)

        print("\n[4] 换装 + 回归播放期间无可见 draw failed")
        capture.lines.clear()                       # 只看本段（上面注入的「重试恢复」日志不算失败）
        r3 = renderer.load_model(str(MODEL_ROOT / COSTUMES[0] / "model.json"))
        check("切回 A 成功", r3.ok, True)
        renderer.set_expression("smile01")
        renderer.start_motion("idle01", loop=True)
        for name in ("smile01", "surprised01", "kandou01"):
            renderer.start_motion(name, loop=False)
            _pump(renderer, 0.7)
            renderer.clear_motions()
            renderer.start_motion("idle01", loop=True)
        _pump(renderer, 2.0)
        draw_failed = [line for line in capture.lines
                       if "Live2D draw failed:" in line or "draw failed:" in line.lower()]
        for line in draw_failed:
            print("  stderr:", line)
        check("期间无 Live2D draw failed", draw_failed, [])
        check_true("换装后画面仍非空", _alpha_bbox(renderer) is not None)
    finally:
        try:
            if renderer is not None:
                renderer.dispose()
        except Exception:                               # noqa: BLE001
            pass
        sys.stderr = real_stderr

    print()
    if FAILS:
        print("engine switch GL self-check: FAIL (%d)" % len(FAILS))
        for item in FAILS:
            print("  -", item)
        return 1
    print("engine switch GL self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
