"""S2 执行器（M1-4）自证：**用假时钟**确定性验证 9 s / 3.2 s / 5 s 这些参数。

为什么要假时钟：D-011 要求「连发 5 次只有最后一轮生效」，真等 9 秒既慢又看不出时序；
这里把 `schedule(delay_ms, fn)` 换成优先队列 + 虚拟时间，于是每个定时器**什么时候**触发
都是可断言的。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_act_s2.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                              # noqa: BLE001
            pass


_force_utf8_stdio()

from pet.act import (                                 # noqa: E402
    DEFAULT_EXPRESSION_HOLD_MS,
    HARD_CLEAR_MS,
    HOLD_MAX_MS_DEFAULT,
    IDLE_AFTER_CLEAR_MS,
    POLL_INTERVAL_MS,
    POLL_START_MS,
    ActExecutor,
    find_expression,
    find_motion,
    HOLD_FACE_PARAMS,
    HOLD_BALL_PARAMS,
    HOLD_TICK_MS,
    FACE_TRACK_START_MS,
    HOLD_BLINK_HANDOFF_MS,
    HOLD_BLINK_MIN_GAP_MS,
    EYE_ASYMMETRY_SAMPLE_MS,
    EYE_ASYMMETRY_WARN_SAMPLES,
)
from pet.modelinfo import load_manifest                # noqa: E402
from pet.render.stub import StubRenderer               # noqa: E402

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


class FakeScheduler:
    """虚拟时间调度器：`advance(ms)` 按到期顺序执行回调。"""

    def __init__(self) -> None:
        self.now_ms = 0
        self._pending: list[tuple[int, int, object]] = []
        self._seq = 0
        self.fired = 0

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
            self.fired += 1
            fn()
        self.now_ms = target

    @property
    def pending(self) -> int:
        return len(self._pending)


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
            "nf01", "nf02", "nf03", "nf_left01", "nf_right01",
            "nnf01", "nnf_right01", "sad01", "sad02", "serious01",
            "smile01", "smile02", "smile03", "surprised01", "thinking01",
            "uziuzi01", "uziuzi02", "uziuzi03", "uziuzi04",
        ),
        expression_names=(
            "angry01", "cry01", "default", "idle01", "kime01", "sad01",
            "serious01", "smile01", "smile02", "smile03", "surprised01",
        ),
        hit_areas=("body", "head"),
    )


def _setup(*, motion_finished: bool = True, on_motion_finished=None,
           hold_last_frame: bool = True, idle_expression: str = "",
           hold_max_ms: int = HOLD_MAX_MS_DEFAULT, rng=None,
           eye_diag_enabled: bool = False):
    manifest = _load_test_manifest()
    renderer = StubRenderer()
    renderer.motion_finished = motion_finished
    # D-047：hold 快照读取用（未设置的参数会被当成 None → 不锁）
    renderer.param_values = {pid: 0.5 for pid in HOLD_FACE_PARAMS + HOLD_BALL_PARAMS}
    sched = FakeScheduler()
    executor = ActExecutor(
        renderer,
        motion_names=manifest.motion_names,
        expression_names=manifest.expression_names,
        character=manifest.character,
        default_expression="default",
        idle_expression=idle_expression,
        hold_max_ms=hold_max_ms,
        schedule=sched,
        clock=lambda: sched.now_ms / 1000.0,
        on_motion_finished=on_motion_finished,
        hold_last_frame=hold_last_frame,
        rng=rng,
        eye_diag_enabled=eye_diag_enabled,          # task-35：单测默认关诊断采样（避免 get_param 计数漂移）
    )
    return executor, renderer, sched, manifest


# --------------------------------------------------------------------------- #
# 名字解析
# --------------------------------------------------------------------------- #
def test_name_resolution() -> None:
    motions = ["smile01", "smile02", "smile03", "nf01", "nf_left01", "idle01", "surprised01"]
    check_true("smile 命中 smile0x", str(find_motion("smile", motions)).startswith("smile"))
    check_true("nf_left 能反查到", find_motion("nf_left", motions) in {"nf_left01", "nf01"})
    check("不存在返回 None", find_motion("nope", motions), None)
    check_true("thinking 别名命中 nf 组",
               find_motion("thinking", motions) in {"nf01", "nf_left01"})

    # 回归：显式点名不许被「同前缀变体」抢走（242 期：smile02 vs smile02_ingameV2 曾 50/50 随机）
    variant_motions = ["smile02", "smile02_ingameV2", "smile03"]
    check_true("exact_name_beats_prefix_variant",
               all(find_motion("smile02", variant_motions) == "smile02" for _ in range(20)))

    exprs = ["default", "smile01", "kime01", "exp_cry01"]
    check("表情精确", find_expression("smile01", exprs), "smile01")
    check("表情去 exp_ 装饰", find_expression("cry01", exprs), "exp_cry01")
    check("表情不存在", find_expression("angry01", exprs), None)


# --------------------------------------------------------------------------- #
# D-011 #2：连发 5 次，只有最后一轮生效
# --------------------------------------------------------------------------- #
def test_guard_token_five_actions() -> None:
    executor, renderer, sched, _manifest = _setup(motion_finished=False)   # 逼硬清生效
    for i in range(5):
        motion, started = executor.play_action(f"[smile]", source=f"burst{i}")
        check_true(f"第 {i + 1} 次动作启动", started)
        check_true(f"第 {i + 1} 次解析到动作名 {motion!r}", str(motion).startswith("smile"))

    check("5 次都真的起了动作（渲染器收到 5 次）", len(renderer.calls_named("start_motion")), 5)
    check("token 推到 5", executor._motion_token, 5)

    sched.advance(HARD_CLEAR_MS - 1)
    check("9 s 之前没有硬清", executor.hard_clears, 0)

    sched.advance(1 + IDLE_AFTER_CLEAR_MS + 1)
    check("硬清只发生 1 次（只有最后一轮）", executor.hard_clears, 1)
    check("clear_motions 只被调 1 次", len(renderer.calls_named("clear_motions")), 1)
    check_true("硬清后起了 idle", int(len(renderer.calls_named("start_motion"))) > 5)
    check_true("前 4 轮的定时器被判 stale", executor.stale_callbacks >= 4)

    idle_calls = [call for call in renderer.calls_named("start_motion") if call.args[1] is True]
    check_true(f"idle 是以 loop=True 起的（{len(idle_calls)} 次）", len(idle_calls) >= 1)


# --------------------------------------------------------------------------- #
# 3.2 s 起轮询 → 播完回 idle
# --------------------------------------------------------------------------- #
def test_hold_last_frame_after_finish() -> None:
    """D-042 ①：动作播完 → **保持末帧**（不回 idle、不硬清）；收到 idle01 才回 idle。"""
    finished: list[tuple[str, str]] = []
    executor, renderer, sched, _manifest = _setup(
        motion_finished=True,
        on_motion_finished=lambda name, reason: finished.append((name, reason)),
    )
    executor.play_action("smile", source="test")

    sched.advance(POLL_START_MS - 1)
    check("3.2 s 之前没有轮询", executor.holds, 0)

    sched.advance(1)
    check("播完 → 进入「保持末帧」", executor.holds, 1)
    check("**没有**回 idle", executor.idle_restores, 0)
    check("current_motion 仍是 smile 动作", str(executor.current_motion).startswith("smile"), True)
    check_true("pet.motion.finished 照发（回调被调）", len(finished) == 1)
    idle_loops = [call for call in renderer.calls_named("start_motion") if call.args[1] is True]
    check("保持期间**没有**起 idle 循环", len(idle_loops), 0)

    sched.advance(HARD_CLEAR_MS - POLL_START_MS + 1)
    check("保持期间不触发 9 s 硬清", executor.hard_clears, 0)

    # 下一动作 idle01（host 在 SpeakEnd 后发）→ 正常回 idle
    motion, started = executor.play_action("idle01", source="system")
    check("idle01 能解析", motion, "idle01")
    check("idle01 真的起了", started, True)
    sched.advance(POLL_START_MS)
    check("idle 动作播完 → 回 idle", executor.idle_restores, 1)


def test_poll_repeats_until_finished() -> None:
    executor, renderer, sched, _manifest = _setup(motion_finished=False)
    executor.play_action("smile", source="test")
    sched.advance(POLL_START_MS)
    polls_after_first = len(renderer.calls_named("is_motion_finished"))
    check("第一次轮询问了 finished", polls_after_first, 1)
    check("没播完 → 不回 idle", executor.idle_restores, 0)

    sched.advance(POLL_INTERVAL_MS)
    check("500 ms 后问了第二次", len(renderer.calls_named("is_motion_finished")), 2)

    renderer.motion_finished = True
    sched.advance(POLL_INTERVAL_MS)
    check("播完后保持末帧", executor.holds, 1)
    check("播完后不回 idle", executor.idle_restores, 0)


# --------------------------------------------------------------------------- #
# 表情保持 5 s
# --------------------------------------------------------------------------- #
def test_expression_persistent() -> None:
    """D-039 ②2：hold_ms=None → **永久保持**，不再 5s 后自动恢复。"""
    executor, renderer, sched, _manifest = _setup()
    check("设表情成功", executor.play_expression("smile01"), True)
    check("渲染器收到 smile01", renderer.calls_named("set_expression")[-1].args[0], "smile01")
    sched.advance(DEFAULT_EXPRESSION_HOLD_MS * 3)     # 远超旧的 5s
    restored = [call.args[0] for call in renderer.calls_named("set_expression")]
    check("永久保持（不自动回 default）", restored[-1], "smile01")
    check("current_expression 仍是 smile01", executor.current_expression, "smile01")


def test_expression_hold_custom() -> None:
    """显式 hold_ms 仍然定时恢复（点击反应这类临时表情）。"""
    executor, renderer, sched, _manifest = _setup()
    executor.play_expression("smile01", hold_ms=1200)
    sched.advance(1200)
    sched.advance(1)
    restored = [call.args[0] for call in renderer.calls_named("set_expression")]
    check("自定义 hold_ms 生效", restored[-1], "default")


def test_clear_expression_before_action() -> None:
    """D-039 ②4：动作前清表情 → 回 default，并作废在飞的恢复定时器。"""
    executor, renderer, sched, _manifest = _setup()
    executor.play_expression("smile02")
    sched.advance(1000)
    check("清表情返回 True", executor.clear_expression("test"), True)
    check("清完是 default", renderer.calls_named("set_expression")[-1].args[0], "default")
    check("current_expression 清空", executor.current_expression, "")
    sched.advance(60_000)                              # 旧定时器不该再动表情
    check("清完后不会被旧定时器改", renderer.calls_named("set_expression")[-1].args[0], "default")


def test_idle_expression() -> None:
    """D-039 ②1：常态表情 = pet.idle_expression（默认 smile02），不存在时回退。"""
    executor, renderer, _sched, manifest = _setup()
    chosen = executor.apply_idle_expression()
    check("常态表情 = smile02", chosen, "smile02")
    check("渲染器收到 smile02", renderer.calls_named("set_expression")[-1].args[0], "smile02")

    executor2, renderer2, _s2, _m2 = _setup()
    fallback = executor2.apply_idle_expression("no_such_expression")
    check("非法常态表情回退 smile02", fallback, "smile02")
    check("回退后渲染器收到 smile02", renderer2.calls_named("set_expression")[-1].args[0], "smile02")


def test_emotion_picks_first_valid() -> None:
    """D-039 ②3：候选表只取**第一个可解析且不为 default** 的；跳过 invalid/default。"""
    from pet.bridge import PetBridge
    from shared import contracts
    from shared.contracts import Msg

    executor, renderer, _sched, manifest = _setup()

    class _FakeBridge:
        def __init__(self) -> None:
            self.executor = executor

        def _expression_names(self):
            return list(manifest.expression_names)

        def _apply_window_fx(self, *args, **kwargs):
            pass

        def _send(self, *args, **kwargs):
            pass

    fake = _FakeBridge()
    env = contracts.make(
        Msg.PET_EMOTION,
        expression_tags=["definitely_not_an_expression", "sad", "default", "smile01"],
        motion_tags=[],
        intensity=60,
    )
    PetBridge._handle_emotion(fake, env)
    applied = [call.args[0] for call in renderer.calls_named("set_expression")]
    check("选定第一个有效且非 default 的表情", applied[-1], "sad01")
    check("current_expression = sad01（持久）", executor.current_expression, "sad01")
def test_hold_face_lock() -> None:
    """D-047 A′：hold 期间每帧写回面部快照；下一动作到达时解锁。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)                       # finish → 进 hold
    check("进入 hold", executor.holds, 1)
    check_true("抓到了面部快照", len(executor._hold_snapshot) >= 10)
    locked_sets = len(renderer.calls_named("set_param"))
    check_true("hold 起始就写回了一轮", locked_sets >= len(executor._hold_snapshot))

    sched.advance(HOLD_TICK_MS * 3)                    # 3 个 tick
    check_true("hold 期间持续每帧写回", len(renderer.calls_named("set_param")) > locked_sets)
    written = {call.args[0] for call in renderer.calls_named("set_param")}
    check_true("写回的正是白名单参数", set(HOLD_FACE_PARAMS) & written == set(HOLD_FACE_PARAMS))
    check_true("口型参数没有被 hold 锁", "PARAM_MOUTH_OPEN_Y" not in written)

    executor.play_action("smile01", source="chat")     # 下一动作 → 解锁
    check("下一动作后快照清空", executor._hold_snapshot, {})
    check_true("调用了 clear_params", len(renderer.calls_named("clear_params")) >= 1)


def test_hold_face_micro_life() -> None:
    """D-047 A′：眨眼补偿 + 眼球微动 + 呼吸未被锁死。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)
    # 末帧 eye_open=0.5 > 0.2 → 应开启眨眼
    check("末帧睁眼 → 眨眼=on", executor._hold_blink_enabled, True)
    sched.advance(4100)                                # 跨过第一个眨眼窗口
    eye_values = [call.args[1] for call in renderer.calls_named("set_param")
                  if call.args[0] == "PARAM_EYE_L_OPEN"]
    check_true(f"眨眼看得到（EYE_L_OPEN 出现 0，样本 {len(eye_values)}）", 0.0 in eye_values)
    ball_values = [call.args[1] for call in renderer.calls_named("set_param")
                   if call.args[0] == "PARAM_EYE_BALL_X"]
    check_true("眼球微动有变化", len({round(v, 3) for v in ball_values}) >= 3)


def test_hold_blink_is_smooth() -> None:
    """D-061/task-17（F0）：hold 眨眼改为连续插值。

    验收：60 fps 抽样下 `EYE_L_OPEN` 相邻帧 Δmax ≤0.15（修前实测 0.48）、无 0↔1 硬切、
    确实眨眼（出现 0）、渐变有足够档位（≥5 个不同值）。
    """
    import random

    executor, renderer, sched, _manifest = _setup(
        motion_finished=True, rng=random.Random(42))
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)                       # 进 hold
    check("进入 hold 面部锁", executor.holds_face_locked, 1)

    frame_ms = 16                                      # ≈60 fps（HOLD_TICK_MS=16，每帧一次写回）
    eye_series: list[float] = []
    for _ in range(int(6000 / frame_ms)):
        sched.advance(frame_ms)
        values = [call.args[1] for call in renderer.calls_named("set_param")
                  if call.args[0] == "PARAM_EYE_L_OPEN"]
        if values:
            eye_series.append(values[-1])
    check_true(f"6s 内攒到足够样本（{len(eye_series)}）", len(eye_series) >= 300)
    steps = [abs(eye_series[i + 1] - eye_series[i]) for i in range(len(eye_series) - 1)]
    check_true(f"EYE_L_OPEN 相邻帧 Δmax={max(steps):.3f} ≤ 0.15", max(steps) <= 0.15)
    check_true("眨眼确实发生（出现 0.0）", 0.0 in eye_series)
    distinct = len({round(value, 3) for value in eye_series})
    check_true(f"连续渐变档位 ≥5（实际 {distinct}）", distinct >= 5)


def test_hold_blink_single_close_open_invariant() -> None:
    """task-18 不变量：12s hold 内每次眨眼 = 一次连续闭合+睁开；相邻两次间隔 ≥2s、无 <1s 双眨。

    固定随机种子并将 hold_max_ms 设到 20000ms，与 10s hold 上限边界解耦，
    防止 _end_hold 在第 10 秒强制解锁时截断正在闭合中的眨眼曲线。
    """
    import random

    executor, renderer, sched, _manifest = _setup(
        motion_finished=True, hold_max_ms=20000, rng=random.Random(42))
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)
    check("进入 hold", executor.holds_face_locked, 1)

    phases = []
    prev_phase = "idle"
    starts = []
    for _ in range(int(12000 / HOLD_TICK_MS)):
        sched.advance(HOLD_TICK_MS)
        phase = executor._hold_blink_phase
        if prev_phase != "closing" and phase == "closing":
            starts.append(sched.now_ms)
        phases.append((phase, executor._hold_blink_factor))
        prev_phase = phase

    check_true(f"12s 内眨眼 ≥2 次（实际 {len(starts)}）", len(starts) >= 2)
    gaps = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
    check_true(f"相邻眨眼间隔 ≥{HOLD_BLINK_MIN_GAP_MS}ms（实际 {gaps}）",
               all(gap >= HOLD_BLINK_MIN_GAP_MS for gap in gaps))
    check_true(f"无 <1s 双眨（实际 {gaps}）", all(gap >= 1000 for gap in gaps))

    # 每次 blink 的 factor 曲线：单调降到 0 再单调升回 1（不允许中途回弹再闭合）
    blink_curves = []
    cur = None
    for phase, factor in phases:
        if phase == "closing" and cur is None:
            cur = [factor]
        elif cur is not None:
            cur.append(factor)
            if phase == "idle" and len(cur) > 2:
                blink_curves.append(cur)
                cur = None
    check_true(f"完整眨眼段 ≥2（实际 {len(blink_curves)}）", len(blink_curves) >= 2)
    for curve in blink_curves:
        i_min = min(range(len(curve)), key=lambda i: curve[i])
        down_ok = all(curve[i] >= curve[i + 1] - 1e-9 for i in range(i_min))
        up_ok = all(curve[i] <= curve[i + 1] + 1e-9 for i in range(i_min, len(curve) - 1))
        check_true(f"闭合段单调不增（曲线 {len(curve)} 帧）", down_ok)
        check_true(f"睁开段单调不减（曲线 {len(curve)} 帧）", up_ok)
        check_true("确实完全闭合（factor 到 0）", min(curve) <= 1e-6)


def test_hold_blink_handoff_on_unlock() -> None:
    """task-18：hold→idle 解锁交接。

    真机实测：解锁后引擎自带眨眼固定在 ~+0.9s；若我们的微生命眨眼刚落过/正在眨，
    两者叠成视觉双眨。修法：刚眨过时解锁后 1.2s 内把眼睛写开（交接），盖住引擎那一拍。
    本测试锁：① 刚眨过 → 触发交接（写开眼→清 pending）；② 没刚眨过 → 不交接；
    ③ 新动作会取消交接。
    """
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)
    while sched.now_ms < POLL_START_MS + 12000 and executor._blink_last_end <= 0.0:
        sched.advance(HOLD_TICK_MS)
    check_true("先完成一次微生命眨眼", executor._blink_last_end > 0.0)

    executor.play_action("idle01", source="system")     # 解锁 → 起 idle
    check("起了 idle01", executor.current_motion, "idle01")
    check("刚眨过 → 触发眨眼交接", executor.blink_handoffs, 1)
    check("交接激活", executor._blink_handoff_active, True)

    eye_values = []
    for _ in range(int(400 / HOLD_TICK_MS)):
        sched.advance(HOLD_TICK_MS)
        written = [call.args[1] for call in renderer.calls_named("set_param")
                   if call.args[0] == "PARAM_EYE_L_OPEN"]
        if written:
            eye_values.append(written[-1])
    check_true(f"交接期间眼睛被写开（max={max(eye_values) if eye_values else None}）",
               bool(eye_values) and max(eye_values) >= 0.99)

    for _ in range(int((HOLD_BLINK_HANDOFF_MS + 400) / HOLD_TICK_MS)):
        sched.advance(HOLD_TICK_MS)
    check("交接过期后自动结束", executor._blink_handoff_active, False)
    handoff_clears = [call for call in renderer.calls_named("clear_params")
                      if "PARAM_EYE_L_OPEN" in call.args]
    check_true("交接结束会清掉眼睛 pending", len(handoff_clears) >= 1)

    # ② 没刚眨过 → 不交接（把 last_end 推远模拟「很久没眨」）
    executor2, renderer2, sched2, _manifest2 = _setup(motion_finished=True)
    executor2.play_action("smile02", source="test")
    sched2.advance(POLL_START_MS)
    executor2._hold_blink_phase = "idle"
    executor2._blink_last_end = sched2.now_ms / 1000.0 - 10.0
    executor2.play_action("idle01", source="system")
    check("很久没眨 → 不触发交接", executor2.blink_handoffs, 0)
    check("交接未激活", executor2._blink_handoff_active, False)

    # ③ 新动作 → 取消交接
    executor3, renderer3, sched3, _manifest3 = _setup(motion_finished=True)
    executor3.play_action("smile02", source="test")
    sched3.advance(POLL_START_MS)
    executor3._hold_blink_phase = "closing"             # 模拟「正在眨」被解锁
    executor3.play_action("idle01", source="system")
    check("正在眨 → 交接激活", executor3._blink_handoff_active, True)
    executor3.play_action("smile01", source="test")     # 新动作接管
    check("新动作取消交接", executor3._blink_handoff_active, False)
    cancelled = [call for call in renderer3.calls_named("clear_params")
                 if "PARAM_EYE_L_OPEN" in call.args]
    check_true("取消交接会清眼睛 pending", len(cancelled) >= 1)


def test_hold_eyes_symmetric() -> None:
    """task-35：hold 锁脸「双眼对称」硬断言（PC 真机单眼异常的防御修复）。

    喂一个「左眼闭、右眼睁」的假末帧（模拟单眼残留），要求：
    ① 进 hold 时快照被对称化为双眼同值（取较大值，把闭的那只睁开）；
    ② hold 期间每个 tick 写回的 EYE_L/R 都相等（|L-R| ≤ 1e-6），不会单边眨眼；
    ③ 本来对称的末帧不受影响（不记 fix、基准不变）。
    """
    executor, renderer, sched, _m = _setup(motion_finished=True)
    renderer.param_values["PARAM_EYE_L_OPEN"] = 0.0
    renderer.param_values["PARAM_EYE_R_OPEN"] = 0.9
    renderer.param_values["PARAM_EYE_L_SMILE"] = 0.0
    renderer.param_values["PARAM_EYE_R_SMILE"] = 1.0
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)
    check("进入 hold", executor.holds_face_locked, 1)
    check("检测到不对称并记 fix", executor.hold_eye_symmetry_fixes, 1)
    check("对称基准 = 较大值", round(executor._hold_eye_open_base, 3), 0.9)
    check("快照双眼已对称化",
          (round(executor._hold_snapshot["PARAM_EYE_L_OPEN"], 3),
           round(executor._hold_snapshot["PARAM_EYE_R_OPEN"], 3)),
          (0.9, 0.9))
    check("快照 EYE_SMILE 也对称化",
          (executor._hold_snapshot["PARAM_EYE_L_SMILE"],
           executor._hold_snapshot["PARAM_EYE_R_SMILE"]),
          (1.0, 1.0))

    sched.advance(5000)                                # 覆盖至少一次微生命眨眼（随机 2–4s 首次）
    eye_calls = [(call.args[0], float(call.args[1]))
                 for call in renderer.calls_named("set_param")
                 if call.args[0] in ("PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN")]
    check_true(f"hold 期间有双眼写回（{len(eye_calls)} 次）", len(eye_calls) >= 4)
    bad_pairs = []
    i = 0
    while i + 1 < len(eye_calls):
        (id1, v1), (id2, v2) = eye_calls[i], eye_calls[i + 1]
        if id1 == "PARAM_EYE_L_OPEN" and id2 == "PARAM_EYE_R_OPEN":
            if abs(v1 - v2) > 1e-6:
                bad_pairs.append((v1, v2))
            i += 2
        else:
            i += 1
    check("每个 tick 双眼同值写回（不允许单眼写）", bad_pairs, [])
    check_true("微生命眨眼确实在动（有 <0.85 的样本）",
               any(value < 0.85 for _pid, value in eye_calls))

    # 本来对称的末帧：不应记 fix、基准保持
    executor2, renderer2, sched2, _m2 = _setup(motion_finished=True)
    renderer2.param_values["PARAM_EYE_L_OPEN"] = 0.6
    renderer2.param_values["PARAM_EYE_R_OPEN"] = 0.6
    executor2.play_action("smile02", source="test")
    sched2.advance(POLL_START_MS)
    check("对称末帧不记 fix", executor2.hold_eye_symmetry_fixes, 0)
    check("对称末帧基准不变", round(executor2._hold_eye_open_base, 3), 0.6)


def test_eye_asymmetry_diagnostic_warns() -> None:
    """task-35 低频诊断：live 参数持续单眼 ≥N 次采样 → 告警一次；恢复对称后不再告警。"""
    executor, renderer, sched, _m = _setup(motion_finished=True, eye_diag_enabled=True)
    renderer.param_values["PARAM_EYE_L_OPEN"] = 0.0
    renderer.param_values["PARAM_EYE_R_OPEN"] = 1.0
    executor.play_action("smile02", source="test")
    sched.advance(EYE_ASYMMETRY_SAMPLE_MS * EYE_ASYMMETRY_WARN_SAMPLES + 10)
    check_true("持续单眼触发 warning", executor.eye_asymmetry_warnings >= 1)
    renderer.param_values["PARAM_EYE_L_OPEN"] = 1.0
    before = executor.eye_asymmetry_warnings
    sched.advance(2000)
    check("恢复对称后不再告警", executor.eye_asymmetry_warnings, before)

    # reset 后停止采样（token 作废），不会再产生告警
    executor.reset("test")
    renderer.param_values["PARAM_EYE_L_OPEN"] = 0.0
    before2 = executor.eye_asymmetry_warnings
    sched.advance(2000)
    check("reset 后诊断采样已停", executor.eye_asymmetry_warnings, before2)


def test_face_track_only_in_hold_window() -> None:
    """D-061/task-17（F0b）：face-track 只在「可能进 hold 的动作后段」采样。

    - 点击反应（`hold_last_frame=False`）完全不采样；
    - 普通动作起播 3.0s 内不采样，3.0s 后开始；
    - 进 hold 后立即停；
    - host `idle01`（loop）起播后不再采样（修前：从第一次动作起永久 30 Hz 采到 idle 段）。
    """
    # 1) 点击动作（不 hold）→ 0 次 get_param
    executor, renderer, sched, _manifest = _setup(motion_finished=False, hold_last_frame=False)
    executor.play_action("smile02", source="test")
    sched.advance(4500)
    check("点击动作（hold_last_frame=False）不采样", len(renderer.calls_named("get_param")), 0)

    # 2) 普通动作：3.0s 起采样 → 进 hold 停 → idle01(loop) 起播后不再采
    executor2, renderer2, sched2, _manifest2 = _setup(motion_finished=True)
    executor2.play_action("smile02", source="test")
    sched2.advance(FACE_TRACK_START_MS - 100)
    check("起播 3.0s 内不采样", len(renderer2.calls_named("get_param")), 0)
    sched2.advance(600)
    sampled = len(renderer2.calls_named("get_param"))
    check_true(f"3.0s 后开始采样（{sampled} 次 get_param）", sampled > 0)
    sched2.advance(POLL_START_MS)
    check("进入 hold", executor2.holds_face_locked, 1)
    after_hold = len(renderer2.calls_named("get_param"))
    sched2.advance(1500)
    check("hold 期间不再采样", len(renderer2.calls_named("get_param")), after_hold)

    executor2.play_action("idle01", source="system")
    idle_samples = len(renderer2.calls_named("get_param"))
    sched2.advance(3000)
    check("idle01(loop) 起播后不采样", len(renderer2.calls_named("get_param")), idle_samples)


def test_idle_queue_while_motion_playing() -> None:
    """D-047 C：动作没播完时 idle01 排队，finish 后执行。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=False)
    motion, started = executor.play_action("smile02", source="system")
    check_true("动作起来了", started)
    idle_motion, idle_started = executor.play_action("idle01", source="system")
    check("idle01 被排队（不立即起）", (idle_motion, idle_started), ("", False))
    check("排队记录", executor._pending_idle, "idle01")
    starts = [call.args[0] for call in renderer.calls_named("start_motion")]
    check("排队期间没有起 idle01", idle_motion not in starts, True)

    renderer.motion_finished = True
    sched.advance(POLL_START_MS)                       # finish → hold → 执行排队 idle01
    check("排队已消费", executor._pending_idle, "")
    check("当前动作变成 idle01", executor.current_motion, "idle01")


def test_idle_no_queue_when_finished() -> None:
    """D-047 C：动作已 finish（hold 中）→ idle01 立即执行，不排队。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_action("smile02", source="test")
    sched.advance(POLL_START_MS)
    check("已在 hold", executor.holds, 1)
    motion, started = executor.play_action("idle01", source="system")
    check("idle01 立即执行", (motion, started), ("idle01", True))
    check("没有排队", executor._pending_idle, "")


def test_temp_expression_restores_after_permanent() -> None:
    """D-054：永久表情（inf）之后来一个临时 hold → 定时器到期**不抛异常**且恢复持久表情。

    修前：`max(inf, now+5)` 保留 inf → 到期 `int((inf-now)*1000)` 抛
    `OverflowError: cannot convert float infinity to integer`（真机每轮点一次就有）。
    """
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_expression("smile02")                        # 永久（常态微笑）
    check("永久表情生效", executor.current_expression, "smile02")
    check("永久 hold_until 是 inf", math.isinf(executor._expression_hold_until), True)
    sched.advance(2000)                                        # 2s 后仍保持
    check("永久表情不被任何定时器改", executor.current_expression, "smile02")

    executor.play_expression("kime01", hold_ms=5000)           # 点击反应（临时）
    check("临时表情立即生效", executor.current_expression, "kime01")
    check("临时 hold 是有限值（不再被 inf 吸收）",
          math.isfinite(executor._expression_hold_until), True)
    check("临时 hold 截止 = now+5s",
          round(executor._expression_hold_until, 3), round(sched.now_ms / 1000.0 + 5.0, 3))

    raised: Exception | None = None
    try:
        sched.advance(5001)                                    # 到期：修前这里抛 OverflowError
    except Exception as exc:                                   # noqa: BLE001
        raised = exc
    check_true(f"到期恢复不抛异常（raised={raised!r}）", raised is None)
    check("约 5s 后恢复持久微笑", executor.current_expression, "smile02")
    check("渲染器最后设的是 smile02",
          renderer.calls_named("set_expression")[-1].args[0], "smile02")
    check("hold_until 归零", executor._expression_hold_until, 0.0)


def test_temp_expression_without_permanent_returns_default() -> None:
    """D-054：没有持久表情时，临时 hold 到期回 default（原语义保持）。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_expression("kime01", hold_ms=1200)
    raised: Exception | None = None
    try:
        sched.advance(1201)
    except Exception as exc:                                   # noqa: BLE001
        raised = exc
    check_true("到期不抛异常", raised is None)
    check("回 default", executor.current_expression, "default")
    check("渲染器收到 default", renderer.calls_named("set_expression")[-1].args[0], "default")


def test_restore_with_infinite_hold_is_defensive() -> None:
    """D-054 防御：万一带着 inf 的 token 走到恢复回调，也不准 int(inf) 崩。"""
    executor, _renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_expression("smile01")                        # 永久
    token = executor._expression_token
    executor._expression_hold_until = float("inf")
    raised: Exception | None = None
    try:
        executor._restore_expression_if_current(token)         # 直接调：修前这里抛 OverflowError
    except Exception as exc:                                   # noqa: BLE001
        raised = exc
    check_true(f"防御路径不抛异常（raised={raised!r}）", raised is None)
    check("永久表情不被清掉", executor.current_expression, "smile01")
    check("没有多排恢复定时器", sched.pending, 0)


def test_clear_expression_cancels_pending_restore() -> None:
    """D-054：临时表情期间 clear_expression → 旧定时器作废，不再改表情。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.play_expression("smile02")                        # 永久
    executor.play_expression("kime01", hold_ms=5000)           # 临时
    executor.clear_expression("test")                          # 动作前清表情
    sched.advance(6000)                                        # 旧定时器早已作废
    check("clear 后保持 default（不被旧定时器改回 kime）",
          renderer.calls_named("set_expression")[-1].args[0], "default")
    check("current_expression 为空", executor.current_expression, "")


def test_click_buckets_by_region() -> None:
    """D-059：点击=按 region 从**两张 motion 桶**随机选动作；**默认不设表情**（R1/R2）。"""
    executor, renderer, sched, _manifest = _setup()
    head = executor.on_click(200, 60, "head")
    check_true(f"头部命中动作（{head!r}）", head != "")
    check("点击**不再**调用 set_expression（R2）",
          renderer.calls_named("set_expression"), [])
    check("点击不改 current_expression（初始为空）", executor.current_expression, "")

    # 原版 `_AUTO_BUCKETS` 两张都是 motion 桶（别再当表情桶解包）
    from pet.live2d_click_actions import click_motion_auto_buckets
    first, second = click_motion_auto_buckets("head")
    check_true("head bucket1 是 motion tag 元组", isinstance(first, tuple) and bool(first))
    check_true("head bucket2 也是 motion tag 元组（不是表情表）",
               isinstance(second, tuple) and "kime" in second and "smile" not in second)


def test_click_area_bounds_used() -> None:
    """给了命中区包围盒时，分桶按**盒内**比例算，不是整窗比例。"""
    from pet.live2d_click_actions import click_motion_region_for_point

    bounds = (0.0, 100.0, 0.0, 200.0)
    # 同一点 (5, 190)：整窗比例 190/500 = 0.38 → 还是 upper；盒内比例 190/200 = 0.95 → lower
    without = click_motion_region_for_point(5, 190, 400, 500, "", None)
    with_bounds = click_motion_region_for_point(5, 190, 400, 500, "", bounds)
    check("无 bounds → upper_body_left", without, "upper_body_left")
    check("有 bounds → lower_body_left", with_bounds, "lower_body_left")


# --------------------------------------------------------------------------- #
# D-059（R1/R2/R3/R4）：点击交互修正
# --------------------------------------------------------------------------- #
def test_click_motion_random_per_region() -> None:
    """R1：同一 region 连点 N 次（固定 seed）必须出现 ≥2 种动作（原版 random.choice）。"""
    import random

    executor, _renderer, sched, _manifest = _setup(rng=random.Random(7))
    seen: set[str] = set()
    for _ in range(16):
        motion = executor.on_click(200, 60, "head")        # head → bucket1: surprised/smile0x
        check_true(f"每次点击都有动作（{motion!r}）", motion != "")
        seen.add(motion)
        sched.advance(HOLD_MAX_MS_DEFAULT + 200)           # 清掉上一轮定时器，避免互相干扰
    check_true(f"head 连点 16 次出现 ≥2 种动作（{sorted(seen)}）", len(seen) >= 2)
    check_true("head 动作应来自 bucket1 可解析集合",
               seen <= {"surprised01", "smile01", "smile02", "smile03"})

    # 另一 region（upper_body_left bucket1 = nf_left/nnf_left）也应随机
    executor2, _renderer2, sched2, _manifest2 = _setup(rng=random.Random(11))
    left: set[str] = set()
    for _ in range(12):
        left.add(executor2.on_click(260, 700, "body"))     # body 盒内 y 偏下 → upper/lower body
        sched2.advance(HOLD_MAX_MS_DEFAULT + 200)
    left.discard("")
    check_true(f"body 侧连点出现动作（{sorted(left)}）", bool(left))


def test_click_region_reachability_scheme_a() -> None:
    """R4 方案 A：原版 `hit_area_bounds` 归一化下 —— head/upper_body_* 可达，lower_body 不可达（已知）。

    用真机实测的 400×500 body 盒 `(min_x=125, max_x=250, min_y=175, max_y=725)`：
    head 阈值 y = 175 + 0.38*550 = 384；lower_body 阈值 y = 175 + 0.64*550 = 527 > 画布高 500。
    """
    from pet.live2d_click_actions import click_motion_region_for_point

    body_box = (125.0, 250.0, 175.0, 725.0)
    regions: set[str] = set()
    for y in (250, 300, 380):                              # 上半身
        for x in (130, 180, 240):
            regions.add(click_motion_region_for_point(x, y, 400, 500, "body", body_box))
    for y in (430, 470, 500):                              # 下半身（画布内）
        for x in (130, 180, 240):
            regions.add(click_motion_region_for_point(x, y, 400, 500, "body", body_box))
    check_true("head 可达", "head" in regions)
    check_true("upper_body_left 可达", "upper_body_left" in regions)
    check_true("upper_body_center 可达", "upper_body_center" in regions)
    check_true("upper_body_right 可达", "upper_body_right" in regions)
    lower = sorted(r for r in regions if r.startswith("lower_body"))
    check("方案 A 下 lower_body 不可达（已知，R4 裁决保持）", lower, [])


def test_click_empty_area_regions_body_fallback() -> None:
    """R3/R4：`hit_area_name_at()` 为空时 —— 不丢弃、region 用 body 盒回退（不崩、不落整窗比例）。

    对应原版 `_click_motion_area_bounds("")` → `hit_area_bounds("body") or union_bounds`。
    """
    from pet.live2d_click_actions import click_motion_region_for_point

    executor, renderer, _sched, _manifest = _setup()
    renderer.hit_bounds["body"] = (125.0, 250.0, 175.0, 725.0)
    bounds = executor._click_motion_area_bounds("")
    check("空 area 的 bounds 回退到 body 盒", bounds, (125.0, 250.0, 175.0, 725.0))
    # 与显式传 body 完全一致（不是整窗比例：整窗 y=300/500=0.6→upper；body 盒 y=300→0.227→head）
    empty_region = executor.click_region_name(200, 300, "")
    check("空 area 的 region 与 body 盒一致", empty_region,
          click_motion_region_for_point(200, 300, 400, 500, "body", bounds))
    check("空 area 命中 head（body 盒归一化）", empty_region, "head")
    # 空 area 也照常播动作（R3 不丢弃）
    motion = executor.on_click(200, 300, "")
    check_true(f"空 area 仍有动作（{motion!r}）", motion != "")


def test_click_no_expression_and_no_hold_keeps_smile01() -> None:
    """R2 + D-056：点击**不设表情**、不 hold 末帧 → 视觉始终是持久表情 smile01。

    修前（12:58 真机日志）：每次点击都 `expression 'kime' -> 'kime01' hold=5000ms`
    并进入 hold 末帧锁脸 → 用户看到「只会出 kime」。
    """
    executor, renderer, sched, _manifest = _setup(motion_finished=True,
                                                  idle_expression="smile01")
    executor.apply_idle_expression()                   # 启动常态微笑（持久）
    check("启动持久微笑", executor.current_expression, "smile01")
    inf_until = executor._expression_hold_until
    check("持久表情 hold=inf", math.isinf(inf_until), True)

    motion = executor.on_click(200, 60, "head")
    check_true(f"点击反应动作（{motion!r}）", motion != "")
    check("点击**不改表情**（R2：不再 kime）", executor.current_expression, "smile01")
    check("仍保持持久语义（hold_until 仍是 inf）", executor._expression_hold_until, inf_until)
    check("点击没有调用 set_expression",
          [call.args[0] for call in renderer.calls_named("set_expression")], ["smile01"])

    sched.advance(POLL_START_MS)                       # 动作播完 → 回 idle（不 hold）
    check("点击反应**不**进入 hold 末帧（D-056）", executor.holds, 0)
    check("面部锁快照为空", executor._hold_snapshot, {})
    check_true(f"回 idle（idle_restores={executor.idle_restores}）", executor.idle_restores >= 1)

    sched.advance(DEFAULT_EXPRESSION_HOLD_MS * 3)      # 远超 5s
    check("视觉始终 smile01", executor.current_expression, "smile01")
    check("渲染器视觉状态 = smile01", renderer.state().expression, "smile01")


def test_hold_max_restores_persistent_expression() -> None:
    """D-056 ②：hold 上限强制回 idle 后必须**视觉**恢复常态表情，不是空表情待机。

    用户真机观感「表情结束又变无表情待机」的根因：`_apply_default_expression` 只设 model
    `default`（空表情）。修复后：持久表情 → `pet.idle_expression` 的回退链。
    """
    executor, renderer, sched, _manifest = _setup(motion_finished=True,
                                                  idle_expression="smile01",
                                                  hold_max_ms=HOLD_MAX_MS_DEFAULT)
    executor.apply_idle_expression()
    check("启动持久微笑", executor.current_expression, "smile01")

    # 模拟 host 动作：动作前 clear_expression（D-039 ②4）→ 播动作 → 播完 hold 锁脸
    executor.clear_expression("host action")
    check("动作前清表情回 default", executor.current_expression, "")
    executor.play_action("[smile]", source="chat")
    sched.advance(POLL_START_MS)                       # 播完 → hold 锁脸
    check("进入 hold 末帧", executor.holds, 1)
    check_true("锁了面部参数", len(executor._hold_snapshot) >= 10)
    check("hold 期间表达式层没有表情", executor.current_expression, "")

    sched.advance(HOLD_MAX_MS_DEFAULT + 100)           # 超 hold 上限 → 强制回 idle（留一个 tick 余量）
    check("hold 已解锁", executor._hold_snapshot, {})
    check_true("调用了 clear_params", len(renderer.calls_named("clear_params")) >= 1)
    check_true(f"强制回 idle（idle_restores={executor.idle_restores}）",
               executor.idle_restores >= 1)
    check("**视觉回到 smile01**（不是空表情）", executor.current_expression, "smile01")
    check("渲染器最后设的表达式 = smile01（这就是用户能看到的表情）",
          renderer.calls_named("set_expression")[-1].args[0], "smile01")


def test_hold_max_after_temp_expression_restores_smile01() -> None:
    """D-056 ②：复现真机 12:38 日志链路 —— 临时 kime01 到期恢复 smile01（被 hold 盖住），
    10s hold 上限强制回 idle 后视觉必须真的回到 smile01。"""
    executor, renderer, sched, _manifest = _setup(motion_finished=True)
    executor.apply_idle_expression("smile01")          # 持久 smile01（启动）
    executor.play_expression("kime01", hold_ms=DEFAULT_EXPRESSION_HOLD_MS)   # 点击反应表情
    executor.play_action("surprised", source="click")  # 动作 → hold 锁脸（真机链路）
    sched.advance(POLL_START_MS)
    check("进入 hold 末帧", executor.holds, 1)

    sched.advance(DEFAULT_EXPRESSION_HOLD_MS - POLL_START_MS)   # 5s：表达式层恢复 smile01
    check("表达式层已恢复 smile01（但被 hold 锁脸盖住）", executor.current_expression, "smile01")

    # 10s 上限（hold 从 3.2s 起算 → 13200ms）→ 强制回 idle
    sched.advance(HOLD_MAX_MS_DEFAULT - (DEFAULT_EXPRESSION_HOLD_MS - POLL_START_MS) + 100)
    check("hold 已解锁", executor._hold_snapshot, {})
    check("视觉仍是 smile01（不再掉成空表情）", executor.current_expression, "smile01")
    check("渲染器最后设的表达式 = smile01",
          renderer.calls_named("set_expression")[-1].args[0], "smile01")


def test_hold_max_timeout_forces_clean_end_mid_blink() -> None:
    """hold_max_ms 到期即使正处于眨眼闭合中，也必须干净解锁并重置眨眼相位与常态表情。"""
    import random

    executor, renderer, sched, _manifest = _setup(
        motion_finished=True,
        idle_expression="smile01",
        hold_max_ms=3000,
        rng=random.Random(42),
    )
    executor.apply_idle_expression()
    executor.clear_expression("host action")
    executor.play_action("[smile]", source="chat")
    sched.advance(POLL_START_MS)
    check("进入 hold", executor.holds, 1)

    # 强制模拟 hold 末期正处于 closing 眨眼半途
    executor._hold_blink_phase = "closing"
    executor._hold_blink_factor = 0.42
    sched.advance(3000 + HOLD_TICK_MS)

    check("hold 超时已解锁快照", executor._hold_snapshot, {})
    check("眨眼相位重置为 idle", executor._hold_blink_phase, "idle")
    check("眨眼系数重置为 1.0", executor._hold_blink_factor, 1.0)
    check_true("触发强制回 idle", executor.idle_restores >= 1)
    check("恢复常态表情 smile01", executor.current_expression, "smile01")


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)
    test_name_resolution()
    test_guard_token_five_actions()
    test_hold_last_frame_after_finish()
    test_hold_face_lock()
    test_hold_face_micro_life()
    test_hold_blink_is_smooth()
    test_hold_blink_single_close_open_invariant()
    test_hold_blink_handoff_on_unlock()
    test_hold_eyes_symmetric()
    test_eye_asymmetry_diagnostic_warns()
    test_face_track_only_in_hold_window()
    test_idle_queue_while_motion_playing()
    test_idle_no_queue_when_finished()
    test_poll_repeats_until_finished()
    test_expression_persistent()
    test_temp_expression_restores_after_permanent()
    test_temp_expression_without_permanent_returns_default()
    test_restore_with_infinite_hold_is_defensive()
    test_clear_expression_cancels_pending_restore()
    test_clear_expression_before_action()
    test_idle_expression()
    test_emotion_picks_first_valid()
    test_expression_hold_custom()
    test_click_buckets_by_region()
    test_click_area_bounds_used()
    test_click_motion_random_per_region()
    test_click_region_reachability_scheme_a()
    test_click_empty_area_regions_body_fallback()
    test_click_no_expression_and_no_hold_keeps_smile01()
    test_hold_max_restores_persistent_expression()
    test_hold_max_after_temp_expression_restores_smile01()
    test_hold_max_timeout_forces_clean_end_mid_blink()

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("act executor self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
