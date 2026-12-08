"""S4/S2 交界（表情/情绪 → pet 表情）回归：**同一时刻只能有一个表情生效**。

真机现象（2026-12-08 20:10，用户「晚上好」那轮）：真白回复时眼睛眯得过小 / 成细缝。
排查结论（两段都实测复现过，见交付报告）：

1. host 在 ``SpeakStart`` 用 ``source="system"`` 发**表演动作**，旧 ``bridge._handle_action``
   把「system」当成「idle 收待机」→ 不 clear 表情 → 上一轮持久 ``smile01``
   （``PARAM_EYE_*_OPEN`` ×0.75）叠在动作自带的眼开度上：``uziuzi04`` 末帧 0.65 ×
   0.75 = **0.4875**（真 moc 引擎离屏实测），比动作本身小一大截。
2. moc3 表达式管理器 ``ExpressionManager:play`` 让旧 player fade_out 期间**两条表达式
   同时生效**，``mult`` 参数相乘（smile01 ×0.75 × smile03 ×0.93 = 0.6975）；
   执行器从不 reset → 换表情时眼睛被额外压小（moc 引擎自己 stopAllMotions，所以
   ``casual`` 这类 moc 模型没暴露，但执行器不能依赖引擎实现）。

本文件锁三件事：

* 连续应用两个表情 → 最终眼开度 = **最后一个**表达式应有的值（不是两者相乘）；
* 非 idle 动作（含 ``source="system"``）前先清旧表情 → 动作期眼开度 = 动作本身；
  idle 收待机仍保留表情（D-006n ⑤ 不回归）；
* hold 结束后 pending 参数清掉、视觉回到常态表情基线；hold 快照不冻结
  「动作 finish 之后引擎恢复/眨眼」的瞬态帧（真机 hold 快照 L=0.00/R=0.25 的根因）。

跑法::

    cd D:\\MashiroPet
    .\\.venv\\Scripts\\python.exe tests\\test_expression_stack_s2.py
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

from pet.act import (                                  # noqa: E402
    FACE_TRACK_START_MS,
    FACE_TRACK_TICK_MS,
    HOLD_BALL_PARAMS,
    HOLD_FACE_PARAMS,
    POLL_START_MS,
    ActExecutor,
    FACE_TRACK_JUMP_EPS,
)
from pet.bridge import PetBridge                       # noqa: E402
from pet.render.stub import StubRenderer               # noqa: E402
from shared import contracts                           # noqa: E402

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


def check_close(label: str, got, want, eps: float = 1e-6) -> None:
    ok = abs(float(got) - float(want)) <= eps
    print("  [%s] %s = %.4f (want %.4f)" % ("PASS" if ok else "FAIL", label,
                                            float(got), float(want)))
    if not ok:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


class FakeScheduler:
    """虚拟时间调度器（与 ``tests/test_act_s2.py`` 同一套语义）。"""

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

    @property
    def pending(self) -> int:
        return len(self._pending)


# --------------------------------------------------------------------------- #
# 假渲染器：照 moc3 ExpressionManager 的语义（set_expression **追加**、reset 才清）
# --------------------------------------------------------------------------- #
#: 真实 ``casual`` 模型 exp json 里的眼睛参数（只抄测试用到的 3 个表情）。
EXPRESSION_PARAMS: dict[str, dict[str, tuple[str, float]]] = {
    "default": {},
    "smile01": {
        "PARAM_EYE_L_OPEN": ("mult", 0.75),
        "PARAM_EYE_R_OPEN": ("mult", 0.75),
        "PARAM_EYE_L_SMILE": ("set", 1.0),
        "PARAM_EYE_R_SMILE": ("set", 1.0),
    },
    "smile03": {
        "PARAM_EYE_L_OPEN": ("mult", 0.93),
        "PARAM_EYE_R_OPEN": ("mult", 0.92),
        "PARAM_EYE_L_SMILE": ("set", 1.0),
        "PARAM_EYE_R_SMILE": ("set", 1.0),
    },
}

#: 动作末帧眼开度（真 ``uziuzi04.mtn`` 末段 = 0.65；``idle01`` 末段 = 1.0）。
MOTION_END_EYE = {"uziuzi04": 0.65, "idle01": 1.0, "smile01": 0.75}


class _ParamRenderer:
    """把表情/动作折算到参数上的假渲染器（能算出「叠加后」的眼开度）。

    语义刻意照抄真引擎的**最坏情况**：
    * ``set_expression`` 只追加、不替换（= moc3 ``ExpressionManager:play`` 的 fade 重叠）；
    * 只有 ``reset_expression`` 会清空（= moc3 ``clear_expressions`` / moc ``ResetExpression``）。
    """

    def __init__(self) -> None:
        self.base: dict[str, float] = {"PARAM_EYE_L_OPEN": 1.0, "PARAM_EYE_R_OPEN": 1.0}
        self.active: list[str] = []
        self.calls: list[tuple[str, str]] = []
        self.set_expression_calls: list[str] = []
        self.reset_calls = 0
        self.pending: dict[str, float] = {}
        self.clear_params_calls: list[list[str]] = []
        self.motion = ""
        self.motion_finished = True

    # -- 参数结算 ---------------------------------------------------------
    def get_param(self, param_id: str):
        name = str(param_id)
        if name in self.pending:                  # hold 期间 pending 覆盖（真引擎同语义）
            return self.pending[name]
        value = float(self.base.get(name, 1.0))
        for expression in self.active:
            rule = EXPRESSION_PARAMS.get(expression, {}).get(name)
            if not rule:
                continue
            calc, raw = rule
            value = value * raw if calc == "mult" else float(raw)
        return value

    def get_params(self, param_ids):
        return {str(pid): self.get_param(pid) for pid in param_ids}

    def eye(self) -> float:
        return float(self.get_param("PARAM_EYE_L_OPEN"))

    # -- Renderer 协议（执行器用到的部分） -------------------------------
    def set_expression(self, name: str) -> bool:
        name = str(name)
        self.calls.append(("set_expression", name))
        self.set_expression_calls.append(name)
        if name not in EXPRESSION_PARAMS:
            return False
        self.active.append(name)                  # 不替换旧表情 → 会叠加（要 clamps 的就是这个）
        return True

    def reset_expression(self) -> None:
        self.reset_calls += 1
        self.active.clear()

    def set_param(self, param_id: str, value: float, weight: float = 1.0) -> None:
        self.pending[str(param_id)] = float(value)

    def clear_params(self, param_ids) -> None:
        ids = [str(pid) for pid in param_ids]
        self.clear_params_calls.append(ids)
        for pid in ids:
            self.pending.pop(pid, None)

    def start_motion(self, motion: str, *, loop: bool = False) -> bool:
        self.calls.append(("start_motion", str(motion)))
        self.motion = str(motion)
        self.base["PARAM_EYE_L_OPEN"] = float(MOTION_END_EYE.get(self.motion, 1.0))
        self.base["PARAM_EYE_R_OPEN"] = float(MOTION_END_EYE.get(self.motion, 1.0))
        return True

    def is_motion_finished(self) -> bool:
        return bool(self.motion_finished)

    def clear_motions(self) -> None:
        self.motion = ""

    def viewport_size(self):
        return (400, 500)


def _make_executor(renderer, sched, *, idle_expression: str = "smile01") -> ActExecutor:
    return ActExecutor(
        renderer,
        motion_names=["idle01", "smile01", "smile03", "uziuzi04", "bye01"],
        expression_names=list(EXPRESSION_PARAMS),
        character="mashiro",
        default_expression="default",
        idle_expression=idle_expression,
        hold_max_ms=6000,
        schedule=sched,
        clock=lambda: sched.now_ms / 1000.0,
        eye_diag_enabled=False,
    )


# --------------------------------------------------------------------------- #
# 1) 连续两个表情：只有最后一个生效
# --------------------------------------------------------------------------- #
def test_engine_overlap_is_real_but_executor_never_leaves_two() -> None:
    """先证明假渲染器确实是「会叠加」的严格模型，再证明执行器不踩。"""
    print("\n[1] 连续应用两个表情 → 最终眼开度 = 最后一个表达式")
    renderer = _ParamRenderer()

    # 1a) 直接连发两条（= 修前执行器的行为）：moc3 fade 重叠期间 MULT 相乘
    renderer.set_expression("smile01")
    y_first = renderer.eye()
    renderer.set_expression("smile03")
    y_overlap = renderer.eye()
    check_close("修前语义：smile01 单独 = 0.75", y_first, 0.75)
    check_close("修前语义：两条叠加 = 0.75×0.93 = 0.6975", y_overlap, 0.6975)
    check("修前语义：两条同时在生效（fake 自证）", len(renderer.active), 2)

    # 1b) 走执行器：第二条必须先 reset 再 set → 只剩最后一个
    renderer = _ParamRenderer()
    sched = FakeScheduler()
    executor = _make_executor(renderer, sched)
    check("设第一个表情成功", executor.play_expression("smile01"), True)
    check_close("只表情 smile01 时眼开度 = 0.75", renderer.eye(), 0.75)
    check("设第二个表情成功", executor.play_expression("smile03"), True)
    check_close("连续两个表情后眼开度 = 最后一个 smile03 的 0.93",
                renderer.eye(), 0.93)
    check("同一时刻只有一个表情生效", len(renderer.active), 1)
    check("active 里就是最后一个表情", renderer.active, ["smile03"])
    check("换表情时执行器调用了 reset_expression（两次应用各一次）",
          renderer.reset_calls, 2)
    check("current_expression 跟随最后一个", executor.current_expression, "smile03")

    # 1c) 同一个表情重复设置：不 reset、不重复叠加（否则会在某个 tick 闪成 0.93×0.93）
    check("重复设同一表情仍返回 True", executor.play_expression("smile03"), True)
    check("重复同一表情不额外 reset（避免眼睛闪回 1.0 再淡入）",
          renderer.reset_calls, 2)
    check("重复同一表情不重复叠加", len(renderer.active), 1)
    check_close("重复同一表情眼开度不变", renderer.eye(), 0.93)


# --------------------------------------------------------------------------- #
# 2) bridge：动作前清旧表情（system 也要清），idle 保留
# --------------------------------------------------------------------------- #
class _FakeBridge:
    """只给 ``PetBridge._handle_action`` / ``_handle_expression`` 用的最小宿主。"""

    character = "mashiro"

    def __init__(self, executor: ActExecutor) -> None:
        self.executor = executor
        self.sent: list[object] = []

    def _motion_names(self):
        return ["idle01", "smile01", "smile03", "uziuzi04", "bye01"]

    def _expression_names(self):
        return list(EXPRESSION_PARAMS)

    def _send(self, env, *args, **kwargs):
        self.sent.append(env)

    def _apply_window_fx(self, *args, **kwargs):
        pass


def test_action_clears_stale_expression_even_when_source_system() -> None:
    """host 在 SpeakStart 用 ``source="system"`` 发表演动作；旧表情必须清掉。

    这才是真机「眼睛眯得过小」的第一段：``smile01``（×0.75）叠在 ``uziuzi04`` 末帧
    0.65 上 = 0.4875（真引擎离屏实测），而动作本身应是 0.65。
    """
    print("\n[2] 非 idle 动作前清旧表情（source=system 也要清）；idle 保留")
    renderer = _ParamRenderer()
    sched = FakeScheduler()
    executor = _make_executor(renderer, sched)
    fake = _FakeBridge(executor)

    # 启动常态：持久 smile01（0.75）
    executor.apply_idle_expression("smile01")
    check_close("启动常态表情 = 0.75", renderer.eye(), 0.75)

    env = contracts.pet_action("mashiro", "uziuzi04", source="system")
    PetBridge._handle_action(fake, env)
    check("解析到动作 uziuzi04", executor.current_motion, "uziuzi04")
    check("动作前旧表情已清（current_expression 空）", executor.current_expression, "")
    check_true("动作前收到 default（reset 生效）",
               renderer.set_expression_calls[-1] == "default")
    check_close("动作期眼开度 = 动作自带的 0.65（不是 0.65×0.75=0.4875）",
                renderer.eye(), 0.65)

    # 动作后 host 发 pet.emotion/expression（smile01）→ 再回 idle01 必须**保留**
    # （假渲染器里 base 还停在动作末帧 0.65；真引擎 finish 会把 base 释放回 1.0）
    renderer.base["PARAM_EYE_L_OPEN"] = 1.0
    renderer.base["PARAM_EYE_R_OPEN"] = 1.0
    executor.play_expression("smile01")
    check_close("情绪表情 smile01 = 0.75", renderer.eye(), 0.75)
    before = len(renderer.set_expression_calls)
    idle_env = contracts.pet_action("mashiro", "idle01", source="system")
    PetBridge._handle_action(fake, idle_env)
    check("idle01 不额外改表情（D-006n ⑤）",
          len(renderer.set_expression_calls), before)
    check("idle01 后表情仍是 smile01", executor.current_expression, "smile01")

    # 对照：chat 动作本来就清（旧行为不回归）
    renderer2 = _ParamRenderer()
    sched2 = FakeScheduler()
    executor2 = _make_executor(renderer2, sched2)
    fake2 = _FakeBridge(executor2)
    executor2.apply_idle_expression("smile01")
    PetBridge._handle_action(fake2, contracts.pet_action(
        "mashiro", "smile03", source="chat"))
    check("chat 动作前也清旧表情", executor2.current_expression, "")


def test_expression_dispatch_two_messages_ends_with_last() -> None:
    """走 ``PetBridge._handle_expression`` 两条消息（任务卡建议的最小复现）。"""
    print("\n[3] pet.expression 连发两条 → 执行器只剩最后一条")
    renderer = _ParamRenderer()
    sched = FakeScheduler()
    executor = _make_executor(renderer, sched)
    fake = _FakeBridge(executor)

    PetBridge._handle_expression(fake, {"name": "smile01"})
    check_close("第一条 smile01 → 0.75", renderer.eye(), 0.75)
    PetBridge._handle_expression(fake, {"name": "smile03"})
    check_close("第二条 smile03 → 0.93（不是 0.6975）", renderer.eye(), 0.93)
    check("只剩最后一个表情", renderer.active, ["smile03"])
    check("两条消息各 reset 一次（第二条切换时清掉第一条）", renderer.reset_calls, 2)


# --------------------------------------------------------------------------- #
# 4) hold 结束 → 回基线；新动作前解锁 pending
# --------------------------------------------------------------------------- #
def test_hold_releases_params_and_restores_baseline() -> None:
    print("\n[4] hold 结束 / 新一轮动作 → 清 pending、回常态表情基线")
    renderer = _ParamRenderer()
    sched = FakeScheduler()
    executor = _make_executor(renderer, sched)

    executor.apply_idle_expression("smile01")
    check_close("基线 = smile01 的 0.75", renderer.eye(), 0.75)

    # 产品路径：动作前清表情 → 播 uziuzi04 → 3.2s 后 hold 锁末帧 0.65
    executor.clear_expression("test action")
    executor.play_action("uziuzi04", source="system")
    check_close("动作期 = 0.65", renderer.eye(), 0.65)
    sched.advance(POLL_START_MS)
    check("进入 hold", executor.holds_face_locked, 1)
    check_close("hold 快照眼开度 = 末帧 0.65",
                float(executor._hold_snapshot["PARAM_EYE_L_OPEN"]), 0.65)
    check_close("hold 期间 pending 写回 0.65", renderer.eye(), 0.65)

    # 新一轮动作（host SpeakEnd 后的 idle01）→ 解锁 + 恢复常态表情
    idle_motion, started = executor.play_action("idle01", source="system")
    check("idle01 起来", (idle_motion, started), ("idle01", True))
    check("hold 快照已清空", executor._hold_snapshot, {})
    check_true("解锁时调用了 clear_params", len(renderer.clear_params_calls) >= 1)
    check("pending 已清（没有残留 0.65 覆盖表情）", renderer.pending, {})
    sched.advance(POLL_START_MS)                     # idle 播完 → 回 idle + 常态表情
    check_close("hold 结束后视觉回到基线 smile01 = 0.75", renderer.eye(), 0.75)
    check("current_expression = smile01", executor.current_expression, "smile01")


# --------------------------------------------------------------------------- #
# 5) hold 快照不能冻结「finish 之后」的眨眼/恢复瞬态帧
# --------------------------------------------------------------------------- #
def test_hold_snapshot_ignores_post_finish_blink() -> None:
    """真机 2026-12-08 20:10:30 的 hold 快照 L=0.00/R=0.25：动作末帧本来是 0.65，
    但引擎 finish 后眼睛恢复/眨眼被 face-track 当成末帧冻结 → 细缝 4.5 s。

    修法：face-track 出现 ≥0.2 的可疑跳变时问一次 ``is_motion_finished()``，确认
    finish 才停采样并保留**上一帧**（= 真正的 pre-finish 末帧）。
    """
    print("\n[5] hold 快照取 pre-finish 末帧，不抓 finish 后的眨眼")
    renderer = StubRenderer()
    renderer.motion_finished = False
    # 全部面部参数先给「动作末帧」0.65
    renderer.param_values = {pid: 0.65 for pid in HOLD_FACE_PARAMS + HOLD_BALL_PARAMS}
    sched = FakeScheduler()
    executor = ActExecutor(
        renderer,
        motion_names=["idle01", "uziuzi04", "smile01"],
        expression_names=["default", "smile01", "smile03"],
        character="mashiro",
        default_expression="default",
        idle_expression="smile01",
        hold_max_ms=6000,
        schedule=sched,
        clock=lambda: sched.now_ms / 1000.0,
        eye_diag_enabled=False,
    )
    executor.play_action("uziuzi04", source="system")

    sched.advance(FACE_TRACK_START_MS)                # 第一次采样：0.65（末帧）
    sched.advance(FACE_TRACK_TICK_MS)                 # 第二次采样：仍是 0.65
    check("face-track 已有样本", executor._motion_face_track != {}, True)

    # 动作真的播完了：引擎把眼睛写回（1.0）→ 眨眼中间帧 0.25
    renderer.motion_finished = True
    for pid in ("PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"):
        renderer.param_values[pid] = 0.25
    sched.advance(FACE_TRACK_TICK_MS)                 # 跳变 0.4 ≥ eps → 确认 finish → 停
    check_close("face-track 保留的是 pre-finish 末帧 0.65",
                float(executor._motion_face_track["PARAM_EYE_L_OPEN"]), 0.65)

    sched.advance(POLL_START_MS)                      # poll → 进 hold
    check("进入 hold", executor.holds_face_locked, 1)
    check_close("hold 快照眼开度 = 0.65（不是眨眼的 0.25）",
                float(executor._hold_snapshot["PARAM_EYE_L_OPEN"]), 0.65)
    check_close("hold 快照右眼同理",
                float(executor._hold_snapshot["PARAM_EYE_R_OPEN"]), 0.65)
    check_true(f"跳变阈值 {FACE_TRACK_JUMP_EPS} ≤ 0.4（确实走可疑跳变分支）",
               FACE_TRACK_JUMP_EPS <= 0.4)


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)
    test_engine_overlap_is_real_but_executor_never_leaves_two()
    test_action_clears_stale_expression_even_when_source_system()
    test_expression_dispatch_two_messages_ends_with_last()
    test_hold_releases_params_and_restores_baseline()
    test_hold_snapshot_ignores_post_finish_blink()
    if FAILS:
        print(f"\nFAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("\nexpression-stack self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
