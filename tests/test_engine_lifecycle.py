"""task-42 引擎生命周期自检（不依赖 GL，可进常规回归）。

覆盖「换装后偶发 Live2D draw failed」这次修的三层根因/防御：

1. **motion patch 数据层**：Live2D .mtn 的 `$fps/$fadein/$fadeout/$fadein:PARAM=…`
   是指令行，不是参数曲线。原引擎只认大写 VISIBLE:/LAYOUT:/FADEIN:，会把 patch 后的
   idle01.mtn 误解析出 49 个幽灵参数（fps / fadein:PARAM_…），每次播动作都往
   modelContext 追加参数。这里用真引擎 parser 验「跳过 `$` 指令行」。
2. **引擎静态状态层**：`IDrawData.totalMinOrder/MaxOrder` 是模块级静态量，原版只增不减
   → 换模型后旧模型极值残留。验新加的 `resetDrawOrders()`。
3. **宿主生命周期层**：
   - `Live2DWidgetBase._recycle_live2d_runtime()` 换模时重建整个 LuaJIT state；
   - `_draw_model_with_single_retry()` 单帧引擎错误同帧重试（画面不闪、仍计数不吞错）；
   - `Live2DRenderer._lua_param_codec()` 的 renderer 表**每次现取**、reader 按 Lua state
     绑定 → 换装后 `get_param` 不再读到旧模型（hold 面部锁恢复）。

真 GL 的换装端到端在 `tests/test_engine_switch_gl.py`（缺渲染依赖时 SKIP）。
"""
from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
RENDER_DIR = APP_ROOT / "pet" / "render"
if str(RENDER_DIR) not in sys.path:
    sys.path.insert(0, str(RENDER_DIR))

ENGINE_ROOT = APP_ROOT / "pet" / "third_party" / "live2d-v2-lua"
MODEL_ROOT = APP_ROOT / "resources" / "models_patched" / "mashiro"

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


def _lua_runtime():
    from lupa.luajit21 import LuaRuntime

    lua = LuaRuntime(unpack_returned_tuples=True, encoding=None)
    root = ENGINE_ROOT.as_posix().encode("utf-8")
    lua.execute(
        b"local root = ...; "
        b"package.path = root .. '/?.lua;' .. root .. '/?/init.lua;' .. package.path",
        root,
    )
    return lua


# --------------------------------------------------------------------------- #
# 1. motion parser：`$` 指令行不是参数曲线（patch 数据污染根因）
# --------------------------------------------------------------------------- #
def test_motion_parser_skips_dollar_directives() -> None:
    lua = _lua_runtime()
    parser = lua.execute(b'return require("live2d.core.motion.live2d_motion")')
    loader = lua.eval(b"function(m, data) return m.loadMotion(data) end")

    def channels(mtn_bytes: bytes):
        motion = loader(parser, mtn_bytes)
        ids = [motion.motions[i].paramIdStr for i in range(1, len(motion.motions) + 1)]
        ids = [i.decode("utf-8", "replace") if isinstance(i, bytes) else str(i) for i in ids]
        return motion, ids

    print("\n[1] motion parser：$ 指令行跳过")
    sample = (
        b"# comment\n"
        b"$fps=30\n"
        b"$fadein=0\n"
        b"$fadeout=1000\n"
        b"$fadein:PARAM_EYE_L_OPEN=0\n"
        b"$fadeout:PARAM_EYE_L_OPEN=500\n"
        b"PARAM_ANGLE_X=0,1,2\n"
        b"PARAM_ANGLE_Y=3,4,5\n"
    )
    motion, ids = channels(sample)
    check("合成 mtn 解析出的曲线", ids, ["PARAM_ANGLE_X", "PARAM_ANGLE_Y"])
    check("合成 mtn maxLength", int(motion.maxLength), 3)

    real_path = MODEL_ROOT / "live_event_318_ur" / "data" / "motions" / "idle01.mtn"
    if not real_path.exists():                     # 模型资源缺失时用合成样本即可
        print("  [SKIP] 真 patch idle01.mtn 不存在（模型资源未放置）")
        return
    motion, ids = channels(real_path.read_bytes())
    bogus = [pid for pid in ids if pid in {"fps", "fadein", "fadeout"} or ":" in pid]
    check("真 patch idle01.mtn 无幽灵参数", bogus, [])
    check_true("真 patch idle01.mtn 曲线数 ≥ 60", len(ids) >= 60)
    check_true("真 patch idle01.mtn maxLength > 100", int(motion.maxLength) > 100)
    check_true("真 patch idle01.mtn 含 PARAM_ANGLE_X", "PARAM_ANGLE_X" in ids)


# --------------------------------------------------------------------------- #
# 2. IDrawData 静态 draw order 跨模型残留 → resetDrawOrders
# --------------------------------------------------------------------------- #
def test_idrawdata_reset_draw_orders() -> None:
    lua = _lua_runtime()
    lua.execute(
        b"local m = require('live2d.core.draw.idraw_data'); "
        b"_G.__idraw = m"
    )
    set_orders = lua.eval(b"function(orders) __idraw.setDrawOrders(orders) end")
    reset = lua.eval(b"function() __idraw.resetDrawOrders() end")
    bounds = lua.eval(
        b"function() return __idraw.getTotalMinOrder(), __idraw.getTotalMaxOrder() end")

    print("\n[2] IDrawData draw order 静态量 reset")
    reset()
    check("reset 后默认值", tuple(int(v) for v in bounds()), (500, 500))
    set_orders(lua.table_from([300, 800]))
    check("载入 A 后的极值", tuple(int(v) for v in bounds()), (300, 800))
    set_orders(lua.table_from([290]))
    check("载入 B 后 min 只减（旧行为）", tuple(int(v) for v in bounds()), (290, 800))
    reset()
    check("reset 后回到默认（修复行为）", tuple(int(v) for v in bounds()), (500, 500))
    set_orders(lua.table_from([300, 800]))
    check("再载入 A 后不再被旧模型污染", tuple(int(v) for v in bounds()), (300, 800))


# --------------------------------------------------------------------------- #
# 3. Lua state 重建 + 单帧重试 + 参数 codec 重绑定
# --------------------------------------------------------------------------- #
class _FakeLuaState:
    def __init__(self):
        self.eval_calls = 0

    def eval(self, code):
        self.eval_calls += 1
        return ("reader", code)


class _FakeDelegate:
    def __init__(self, lua, renderer_table):
        self._module = type("_Mod", (), {"_lua": lua})()
        self._renderer = renderer_table


class _FakeWidget:
    def __init__(self, delegate):
        self.model = type("_Model", (), {"_delegate": delegate})()


def _new_renderer_for_codec_test(widget):
    from pet.render.live2d import Live2DRenderer

    renderer = Live2DRenderer.__new__(Live2DRenderer)
    renderer.widget = widget
    renderer._lua_param_codec_cache = None
    return renderer


def test_param_codec_rebinds_after_switch() -> None:
    from pet.render.live2d import Live2DRenderer  # noqa: F401

    print("\n[3a] get_param codec：换装后不读旧模型")
    lua = _FakeLuaState()
    delegate = _FakeDelegate(lua, "renderer_A")
    renderer = _new_renderer_for_codec_test(_FakeWidget(delegate))
    reader_a, _invalidator_a, table_a = renderer._lua_param_codec()
    check("首次绑定 renderer A", table_a, "renderer_A")
    check("reader 只创建一次", lua.eval_calls, 2)   # reader + invalidator 各一次
    check("同 state 再取复用 reader", renderer._lua_param_codec()[0] is reader_a, True)

    # 模拟换装：同一个 Lua state，新 delegate / 新 renderer 表（旧实现会返回旧表）
    delegate2 = _FakeDelegate(lua, "renderer_B")
    renderer.widget = _FakeWidget(delegate2)
    reader_b, _invalidator_b, table_b = renderer._lua_param_codec()
    check("换装后取到新 renderer 表", table_b, "renderer_B")
    check("同 state 复用 reader", reader_b is reader_a, True)

    # 模拟 Lua state 重建：reader 必须跟着重建
    lua2 = _FakeLuaState()
    renderer.widget = _FakeWidget(_FakeDelegate(lua2, "renderer_C"))
    reader_c, _invalidator_c, table_c = renderer._lua_param_codec()
    check("state 重建后取新表", table_c, "renderer_C")
    check("state 重建后重建 reader", reader_c is not reader_a, True)
    check("新 state 上只 eval 两次", lua2.eval_calls, 2)


def test_recycle_live2d_runtime() -> None:
    from pet.render.live2d_widget_base import Live2DWidgetBase

    print("\n[3b] 换模重建 LuaJIT state")
    calls = {"dispose": 0}

    class _Mod:
        def dispose(self):
            calls["dispose"] += 1

    fake = type("_W", (), {})()
    fake._live2d = _Mod()
    fake._live2d_state_used = True
    ok = Live2DWidgetBase._recycle_live2d_runtime(fake)
    check("返回成功", ok, True)
    check("dispose 被调用", calls["dispose"], 1)
    check("标记已复位", fake._live2d_state_used, False)

    class _NoDispose:
        pass

    fake._live2d = _NoDispose()
    check("无 dispose 接口 → False", Live2DWidgetBase._recycle_live2d_runtime(fake), False)

    class _Boom:
        def dispose(self):
            raise RuntimeError("boom")

    fake._live2d = _Boom()
    check("dispose 抛错 → False（不崩）", Live2DWidgetBase._recycle_live2d_runtime(fake), False)


def test_draw_retry_recovers_single_frame() -> None:
    from pet.render.live2d_widget_base import Live2DWidgetBase

    print("\n[3c] 单帧 draw 失败同帧重试（画面不闪、不吞错）")
    clears = {"n": 0}

    class _FlakyOnce:
        def __init__(self):
            self.calls = 0

        def Draw(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("pivot_manager: attempt to index local 'aH' (a number value)")

    fake = type("_W", (), {})()
    fake._model = _FlakyOnce()
    ok = Live2DWidgetBase._draw_model_with_single_retry(
        fake, lambda: clears.__setitem__("n", clears["n"] + 1))
    check("重试恢复成功", ok, True)
    check("Draw 被调用 2 次", fake._model.calls, 2)
    check("失败后清屏 1 次", clears["n"], 1)
    check("retry_attempts=1", fake._draw_retry_attempts, 1)
    check("retry_recoveries=1", fake._draw_retry_recoveries, 1)

    class _AlwaysFail:
        def __init__(self):
            self.calls = 0

        def Draw(self):
            self.calls += 1
            raise RuntimeError("ut_interpolate: attempt to index local 'bq' (a nil value)")

    fake2 = type("_W", (), {})()
    fake2._model = _AlwaysFail()
    fake2._draw_retry_attempts = 0
    fake2._draw_retry_recoveries = 0
    thrown = None
    try:
        Live2DWidgetBase._draw_model_with_single_retry(fake2, lambda: clears.__setitem__("n", clears["n"] + 1))
    except RuntimeError as exc:
        thrown = exc
    check_true("重试仍失败 → 异常抛出（不吞错）", thrown is not None)
    check("失败不记为恢复", fake2._draw_retry_recoveries, 0)
    check("attempts 计入", fake2._draw_retry_attempts, 1)


def test_lua_files_syntax() -> None:
    """引擎 Lua 文件至少能被 LuaJIT 编译（防 patch 手滑写坏语法）。"""
    print("\n[4] 改动过的引擎 Lua 文件可编译")
    lua = _lua_runtime()
    loader = lua.eval(
        b"function(name, chunk) local fn, err = load(chunk, '@' .. name); "
        b"if not fn then error(err) end; return true end")
    files = [
        ENGINE_ROOT / "live2d" / "core" / "motion" / "live2d_motion.lua",
        ENGINE_ROOT / "live2d" / "core" / "draw" / "idraw_data.lua",
        ENGINE_ROOT / "live2d" / "core" / "alive2d_model.lua",
    ]
    for path in files:
        rel = path.relative_to(ENGINE_ROOT).as_posix()
        try:
            loader(rel.encode("utf-8"), path.read_bytes())
            check(f"编译 {rel}", True, True)
        except Exception as exc:                   # noqa: BLE001
            check(f"编译 {rel}", f"error: {exc}", True)


def main() -> int:
    test_motion_parser_skips_dollar_directives()
    test_idrawdata_reset_draw_orders()
    test_param_codec_rebinds_after_switch()
    test_recycle_live2d_runtime()
    test_draw_retry_recovers_single_frame()
    test_lua_files_syntax()

    print()
    if FAILS:
        print("engine lifecycle self-check: FAIL (%d)" % len(FAILS))
        for item in FAILS:
            print("  -", item)
        return 1
    print("engine lifecycle self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
