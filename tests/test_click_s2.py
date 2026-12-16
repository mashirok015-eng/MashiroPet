"""D-056 回归：点击手势门 + 单击反应视觉恢复（**不弹窗、不需要真鼠标**）。

背景（用户 2026-11-20 12:42 真机反馈）：双击角色面部想开聊天窗 → 表情变「生气/kime」，
几秒后又变「无表情待机」。
- 双击 = 两次真实点击，以前两击各播一次 `surprised` + `kime01`（hold 5s），
  第二击再把 hold 续上 → 10s hold 上限期间脸被末帧锁住；
- 现在：`pet.hit` 仍**立即**发两条（host 450ms 双击判定/开聊天窗不变），
  本地点击反应延迟 `CLICK_REACTION_DELAY_MS`，双击直接取消 → 双击零视觉副作用；
- 单击：反应照播，5s 后**视觉**回到持久表情 `smile01`（点击反应不再 hold 末帧）。

测试里的 `FakeScheduler` 是虚拟时钟：窗口手势门和执行器定时器都挂在同一条时间线上，
所以「280ms 后播反应」「3.2s 后轮询」「5s 后恢复 smile01」全部可确定性断言。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_click_s2.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


class FakeScheduler:
    """虚拟时间调度器（窗口手势门 + ActExecutor 共用）。"""

    def __init__(self) -> None:
        self.now_ms = 0
        self._pending: list[tuple[int, int, object]] = []
        self._seq = 0

    def __call__(self, delay_ms: int, fn) -> None:
        self._pending.append((self.now_ms + max(0, int(delay_ms)), self._seq, fn))
        self._seq += 1

    def advance(self, ms: int) -> None:
        target = self.now_ms + int(ms)
        while True:
            due = [item for item in self._pending if item[0] <= target]
            if not due:
                break
            due.sort(key=lambda item: (item[0], item[1]))
            at, _seq, fn = due[0]
            self._pending.remove(due[0])
            self.now_ms = at
            fn()
        self.now_ms = target


class _Bridge:
    """最小 bridge 替身：记录 pet.hit（request_hit）与延迟本地反应（react_hit）。

    ``empty_area=True`` 模拟 D-059 R3：`hit_area_name_at()` 返回空（窗口层不能因此丢弃点击）。
    """

    def __init__(self, executor=None, *, empty_area: bool = False) -> None:
        self.executor = executor
        self.empty_area = bool(empty_area)
        self.hits: list[tuple[float, float]] = []
        self.react_flags: list[bool] = []
        self.reacts: list[tuple[float, float, str]] = []

    def request_hit(self, x: float, y: float, button: str = "left", **kwargs) -> str:
        self.react_flags.append(bool(kwargs.get("react", True)))
        self.hits.append((float(x), float(y)))
        return "" if self.empty_area else "head"

    def react_hit(self, x: float, y: float, area: str = "") -> None:
        self.reacts.append((float(x), float(y), str(area)))
        if self.executor is not None:
            self.executor.on_click(float(x), float(y), str(area))


def _make_window(bridge=None, schedule=None):
    """建一个**永不 show()** 的 PetWindow（StubRenderer 没有渲染控件，不碰 GL）。"""
    from PySide6.QtWidgets import QApplication

    from pet.render.stub import StubRenderer
    from pet.window import PetWindow

    app = QApplication.instance() or QApplication([])
    window = PetWindow(
        StubRenderer(),
        bridge=bridge,
        fit_to_model=False,
        click_schedule=schedule,
    )
    return app, window


# --------------------------------------------------------------------------- #
# 1. 手势门本身（不依赖 Qt）：双击取消、单击一拍
# --------------------------------------------------------------------------- #
def test_deferred_gate_double_click_cancels() -> None:
    from pet.click import CLICK_REACTION_DELAY_MS, DeferredClickReactor

    sched = FakeScheduler()
    fired: list[tuple[float, float, str]] = []
    gate = DeferredClickReactor(lambda x, y, area: fired.append((x, y, area)), schedule=sched)

    check("第一击登记", gate.click(100.0, 60.0, "head"), True)
    check("第二击（双击）取消", gate.double_click(), True)
    sched.advance(CLICK_REACTION_DELAY_MS * 2)
    check("双击后没有任何本地反应", fired, [])
    check("取消计数 = 1", gate.cancelled, 1)
    check("没有待决反应", gate.pending, None)


def test_deferred_gate_single_click_fires_once() -> None:
    from pet.click import CLICK_REACTION_DELAY_MS, DeferredClickReactor

    sched = FakeScheduler()
    fired: list[tuple[float, float, str]] = []
    gate = DeferredClickReactor(lambda x, y, area: fired.append((x, y, area)), schedule=sched)

    check("单击登记", gate.click(100.0, 60.0, "head"), True)
    sched.advance(CLICK_REACTION_DELAY_MS - 1)
    check("延迟窗口内不播（给双击留取消机会）", fired, [])
    sched.advance(1)
    check("窗口到期只播一次", fired, [(100.0, 60.0, "head")])
    check("计数 = 1", gate.fired, 1)
    sched.advance(CLICK_REACTION_DELAY_MS * 5)
    check("不会重复播", len(fired), 1)


# --------------------------------------------------------------------------- #
# 2. 窗口接线：双击发 2 条 pet.hit、0 次本地反应；单击 1 条 hit、延迟 1 次反应
# --------------------------------------------------------------------------- #
def test_window_double_click_no_reaction_but_two_hits() -> None:
    from pet.click import CLICK_REACTION_DELAY_MS

    sched = FakeScheduler()
    bridge = _Bridge()
    app, window = _make_window(bridge, sched)
    try:
        window._on_click(120.0, 60.0, "head")          # 第一击（release）
        window._on_double_click(120.0, 60.0, "head")   # 第二击（WM_LBUTTONDBLCLK）
        sched.advance(CLICK_REACTION_DELAY_MS * 4)

        check("双击仍发 2 条 pet.hit（host 靠它开聊天窗）", len(bridge.hits), 2)
        check("两次 hit 坐标相同", bridge.hits[0], bridge.hits[1])
        check("两次都走 react=False（本地反应由手势门接管）", bridge.react_flags, [False, False])
        check("双击不产生任何本地点击反应（不播 surprised/kime01）", bridge.reacts, [])
    finally:
        window.deleteLater()
        app.processEvents()


def test_window_single_click_reaction_once() -> None:
    from pet.click import CLICK_REACTION_DELAY_MS

    sched = FakeScheduler()
    bridge = _Bridge()
    app, window = _make_window(bridge, sched)
    try:
        window._on_click(120.0, 60.0, "head")
        check("鼠标释放立即发 pet.hit", len(bridge.hits), 1)
        sched.advance(CLICK_REACTION_DELAY_MS - 1)
        check("确认不是双击之前不播本地反应", bridge.reacts, [])
        sched.advance(1)
        check("单击播一次点击反应", bridge.reacts, [(120.0, 60.0, "head")])
        sched.advance(CLICK_REACTION_DELAY_MS * 4)
        check("仍然只有一次", len(bridge.reacts), 1)
    finally:
        window.deleteLater()
        app.processEvents()


# --------------------------------------------------------------------------- #
# 3. 端到端（窗口手势门 + 真 ActExecutor）：单击反应结束视觉回到 smile01
# --------------------------------------------------------------------------- #
def _load_test_manifest():
    from pet.modelinfo import ModelManifest, costume_has_model, load_manifest
    from shared.config import ConfigManager

    candidates: list[str] = ["resources/models_patched"]
    try:
        configured = str(ConfigManager().get("models.models_dir", "") or "").strip()
        if configured:
            candidates.append(configured)
    except Exception:                                  # noqa: BLE001
        pass
    candidates.append("resources/models")

    for models_dir in candidates:
        if costume_has_model("mashiro", "casual_winter-2023", models_dir):
            return load_manifest("mashiro", "casual_winter-2023", models_dir)

    return ModelManifest(
        character="mashiro",
        costume="casual_winter-2023",
        model_path="resources/models_patched/mashiro/casual_winter-2023/model.json",
        model_format="moc",
        motion_names=(
            "angry01", "bye01", "cry01", "idle01", "kandou01", "kime01",
            "nf01", "nf03", "sad01", "smile01", "smile02", "smile03",
            "surprised01", "thinking01", "uziuzi01",
        ),
        expression_names=(
            "angry01", "cry01", "default", "idle01", "kime01", "sad01",
            "serious01", "smile01", "smile02", "smile03", "surprised01",
        ),
        hit_areas=("body", "head"),
    )


def _make_executor(sched):
    from pet.act import ActExecutor
    from pet.render.stub import StubRenderer

    manifest = _load_test_manifest()
    renderer = StubRenderer()
    renderer.motion_finished = True
    executor = ActExecutor(
        renderer,
        motion_names=manifest.motion_names,
        expression_names=manifest.expression_names,
        character=manifest.character,
        default_expression="default",
        idle_expression="smile01",                     # 真机 config: pet.idle_expression=smile01
        schedule=sched,
        clock=lambda: sched.now_ms / 1000.0,
    )
    executor.apply_idle_expression()                   # 启动时的持久微笑
    return executor, renderer, manifest


def test_single_click_plays_motion_without_expression() -> None:
    """D-059（R1/R2）：单击 = 随机动作（D-056 不 hold），**不改表情**（不再 kime）。

    修前（12:58 真机）：每次单击都 `expression 'kime' -> 'kime01' hold=5000ms`。
    修后：点击只播动作；当前表情始终是持久 smile01。
    """
    from pet.act import POLL_START_MS
    from pet.click import CLICK_REACTION_DELAY_MS
    from pet.window import PetWindow

    from PySide6.QtWidgets import QApplication

    sched = FakeScheduler()
    executor, renderer, _manifest = _make_executor(sched)
    bridge = _Bridge(executor)
    app = QApplication.instance() or QApplication([])
    window = PetWindow(renderer, bridge=bridge, fit_to_model=False, click_schedule=sched)
    try:
        check("启动时持久微笑", executor.current_expression, "smile01")

        window._on_click(200.0, 60.0, "head")          # 单击（head 区）
        check("pet.hit 立即发 1 条", len(bridge.hits), 1)
        check("延迟期内还没反应", executor.current_expression, "smile01")

        sched.advance(CLICK_REACTION_DELAY_MS)         # 确认单击 → 播点击反应
        check("点击反应播一次", len(bridge.reacts), 1)
        check("点击**不改表情**（R2，仍是 smile01）", executor.current_expression, "smile01")
        check_true("点击反应动作已起", executor.current_motion != "")
        check("动作来自 head bucket 可解析集合",
              executor.current_motion in {"surprised01", "smile01", "smile02", "smile03"},
              True)
        check("没有 kime01 表情调用",
              [c.args[0] for c in renderer.calls_named("set_expression") if c.args[0] == "kime01"],
              [])

        sched.advance(POLL_START_MS)                   # 动作播完 → 回 idle（不 hold 末帧）
        check("点击反应**不** hold 末帧（D-056）", executor.holds, 0)
        check_true(f"播完回 idle（idle_restores={executor.idle_restores}）",
                   executor.idle_restores >= 1)
        check("面部锁快照为空（没锁脸）", executor._hold_snapshot, {})

        sched.advance(POLL_START_MS * 2)               # 远超 5s
        check("视觉始终 smile01", executor.current_expression, "smile01")
        check("渲染器当前表情 = smile01（视觉状态）", renderer._state.expression, "smile01")
    finally:
        window.deleteLater()
        app.processEvents()


def test_click_with_empty_hit_area_still_acts() -> None:
    """D-059（R3）：`hit_area_name_at()==""` 时窗口层**不能**丢弃点击 —— 仍发 pet.hit + 播动作。

    修前：`window._on_click` 里 `if not area: return`（+ `bridge.request_hit` 里空 area 直接
    return）→ 真机约 40% 不透明像素点了没反应。原版这些点击照样播动作（area_name 可为空）。
    """
    from pet.act import POLL_START_MS
    from pet.click import CLICK_REACTION_DELAY_MS
    from pet.window import PetWindow

    from PySide6.QtWidgets import QApplication

    sched = FakeScheduler()
    executor, _renderer, _manifest = _make_executor(sched)
    bridge = _Bridge(executor, empty_area=True)        # 模拟命中区名为空
    app = QApplication.instance() or QApplication([])
    window = PetWindow(_renderer, bridge=bridge, fit_to_model=False, click_schedule=sched)
    try:
        window._on_click(150.0, 380.0, "")             # 模型的非 body 盒像素（area=""）
        check("空 area 仍立即发 1 条 pet.hit", len(bridge.hits), 1)
        check("空 area 仍排本地反应（没被丢弃）", len(bridge.reacts), 0)
        sched.advance(CLICK_REACTION_DELAY_MS)
        check("空 area 的本地反应照播", len(bridge.reacts), 1)
        check_true(f"空 area 仍有动作（{executor.current_motion!r}）",
                   executor.current_motion != "")
        sched.advance(POLL_START_MS)
        check("空 area 点击动作也不 hold", executor.holds, 0)
        check("表情仍是 smile01", executor.current_expression, "smile01")
    finally:
        window.deleteLater()
        app.processEvents()


def test_double_click_keeps_smile01() -> None:
    """双击 = 开聊天窗手势：键盘/视觉上不产生 kime01、不播 surprised、不锁脸。"""
    from pet.act import POLL_START_MS
    from pet.click import CLICK_REACTION_DELAY_MS
    from pet.window import PetWindow

    from PySide6.QtWidgets import QApplication

    sched = FakeScheduler()
    executor, renderer, _manifest = _make_executor(sched)
    bridge = _Bridge(executor)
    app = QApplication.instance() or QApplication([])
    window = PetWindow(renderer, bridge=bridge, fit_to_model=False, click_schedule=sched)
    try:
        window._on_click(200.0, 60.0, "head")
        window._on_double_click(200.0, 60.0, "head")
        sched.advance(POLL_START_MS * 3)               # 跑过轮询/硬清窗口

        check("双击发 2 条 pet.hit", len(bridge.hits), 2)
        check("双击 0 次本地点击反应", bridge.reacts, [])
        check("表情始终是 smile01（没有 kime）", executor.current_expression, "smile01")
        check("渲染器表情始终 smile01", renderer._state.expression, "smile01")
        check("没有起 surprised 动作", executor.current_motion, "")
        check("没有 hold 锁脸", executor._hold_snapshot, {})
        check("done", len([c for c in renderer.calls_named("set_expression")
                           if c.args[0] == "kime01"]), 0)
    finally:
        window.deleteLater()
        app.processEvents()


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)
    # 逐条跑，某条异常不拖垮其余（异常 = FAIL）
    cases = [
        test_deferred_gate_double_click_cancels,
        test_deferred_gate_single_click_fires_once,
        test_window_double_click_no_reaction_but_two_hits,
        test_window_single_click_reaction_once,
        test_single_click_plays_motion_without_expression,
        test_click_with_empty_hit_area_still_acts,
        test_double_click_keeps_smile01,
    ]
    for case in cases:
        try:
            case()
        except Exception as exc:                       # noqa: BLE001
            import traceback

            traceback.print_exc()
            FAILS.append(f"{case.__name__} 抛异常: {type(exc).__name__}: {exc}")

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("click self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
