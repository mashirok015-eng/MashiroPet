"""动作执行器（M1-4）：标签 → 动作/表情，外加 guard token、硬清、回 idle、点击分桶。

参数全部来自源码（`pet_window.py`），逐条对照见 `docs/port-notes.md` §3：

| 机制 | 值 |
|---|---|
| 动作硬清（防卡死） | 9000 ms |
| 起轮询判完成 | 3200 ms，间隔 500 ms |
| 硬清后起 idle | 50 ms |
| 点击/动作后二次设表情 | 80 ms |
| 表情保持 | `hold_ms` 优先，缺省 5000 ms；恢复轮询上限 1000 ms |

**guard token** 是这套东西的核心：每起一个新动作就 `token += 1`，所有定时器回调先比对 token，
不等就直接返回 —— 连发 5 次动作时，前 4 轮排的定时器全部作废，只有最后一轮的硬清与回 idle
会真的执行（D-011 验收 #2 要的就是这个，且日志可证）。

不依赖 Qt：定时器通过 `schedule(delay_ms, fn)` 注入。Qt 里传 `QTimer.singleShot`；
自证/单测里传假时钟，于是 9 s / 3.2 s 这些参数能被**确定性**验证，而不是「等 9 秒看看」。
"""

from __future__ import annotations

import logging
import math
import random
import re
import threading
import time
from typing import Any, Callable

from .naming import is_idle_motion, normalize_motion_group

log = logging.getLogger("pet.act")

def _is_idle_motion_name(name: str) -> bool:
    """动作名是否是 idle 系列（`idle01` / `idle`）；D-042 ①：idle 动作不进入「保持末帧」。"""
    lowered = str(name or "").strip().lower()
    return lowered == "idle" or lowered.startswith("idle")


__all__ = [
    "ActExecutor",
    "DEFAULT_EXPRESSION_HOLD_MS",
    "EXPRESSION_REAPPLY_MS",
    "HARD_CLEAR_MS",
    "POLL_INTERVAL_MS",
    "POLL_START_MS",
    "find_expression",
    "find_motion",
    "strip_tag",
]

#: 硬清：动作播完不回调也要把状态收回来（源码 `pet_window.py:3459`）。
HARD_CLEAR_MS = 9000
#: 多久开始轮询「动作播完了吗」（`:3460`）。
POLL_START_MS = 3200
#: 轮询间隔（`:5037`）。
POLL_INTERVAL_MS = 500
#: `ClearMotions()` 之后隔多久起 idle（`:5020`）。
IDLE_AFTER_CLEAR_MS = 50
#: 动作起来后补设一次表情，等首帧把参数重置完（`:3458`）。
EXPRESSION_REAPPLY_MS = 80
#: 表情默认保持多久（`:3480`）。
DEFAULT_EXPRESSION_HOLD_MS = 5000
#: 表情恢复轮询的间隔上限（`:5087`）。
EXPRESSION_POLL_MAX_MS = 1000

#: D-047 A′：hold 期间锁定的**面部**参数（终版白名单）。
#: **不锁**：`PARAM_MOUTH_OPEN_Y`（语音口型要动）、呼吸/物理/身体/头部（保留自然微动）。
#: D-053（2026-11-19 23:10 用户要求「回滚为改上限之前那里」）：D-049 曾把
#: `PARAM_MOUTH_SCALE` / `PARAM_MOUTH_FORM_01` 移出白名单，现**回滚为锁定**（与 D-047 终版一致）；
#: 嘴部实验由用户用载体会话（S2）单独做，主线不再改口型行为。
HOLD_FACE_PARAMS = (
    "PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN",
    "PARAM_EYE_L_SMILE", "PARAM_EYE_R_SMILE",
    "PARAM_EYELID", "PARAM_EYE_FORM", "PARAM_EYE_SCALE", "PARAM_EYE_HIGHLIGHT",
    "PARAM_BROW_L_Y", "PARAM_BROW_R_Y", "PARAM_BROW_L_FORM", "PARAM_BROW_R_FORM",
    "PARAM_BROW_L_ANGLE", "PARAM_BROW_R_ANGLE",
    "PARAM_MOUTH_FORM_01", "PARAM_MOUTH_SCALE",
    "PARAM_CHEEK2", "PARAM_HAIR_FRONT",
)
#: 眼球：锁快照 + 叠加微动（D-047 A′ 第 3 条）
HOLD_BALL_PARAMS = ("PARAM_EYE_BALL_X", "PARAM_EYE_BALL_Y")
#: 明显睁眼才需要 blink 补偿（末帧闭眼就不眨）
HOLD_BLINK_THRESHOLD = 0.2
HOLD_BLINK_MIN_MS = 2000
HOLD_BLINK_MAX_MS = 4000
#: D-061/task-17（F0）：眨眼改成**时间连续插值**，不再 0/1 硬切。
#: 实现用「按写回节拍限速的线性渐变」：每次写回最多让眼睛参数变化
#: `HOLD_BLINK_MAX_FRAME_DELTA * (1000/60) / 1000` 折算的步长，
#: 保证 60 fps 下**相邻帧 Δeye ≤ HOLD_BLINK_MAX_FRAME_DELTA**（task-16 实测硬切 Δ=0.48）。
HOLD_BLINK_MAX_FRAME_DELTA = 0.15
#: 眨眼单方向渐变时长下限（ms）；实际时长会按末帧睁眼幅度放大以保证单帧 Δ 达标
HOLD_BLINK_FADE_MS = 80
#: 限速余量：单帧理论变化只用到上限的 66%（给帧抖动留余量）
HOLD_BLINK_FRAME_HEADROOM = 0.66
#: task-18：微生命眨眼不变量——相邻两次眨眼（按 closing 开始时刻）最小间隔。
#: 修前离屏 200 seed × 20s 验证本来满足；这里加防御（任何路径提前重置 next 也不会连眨）。
HOLD_BLINK_MIN_GAP_MS = 2000
#: task-18：hold 结束前的「刚眨过」判定窗口（ms）。若解锁时刚落过/正在眨，
#: 解锁后引擎自带眨眼会在 ~0.9s 出现，与我们的眨眼形成视觉连眨 → 需要交接抑制。
HOLD_BLINK_HANDOFF_RECENT_MS = 2000
#: task-18：「眨眼交接」窗口（ms）：hold→idle 解锁后若刚眨过，把眼睛平滑写到全开并保持这么久，
#: 盖住引擎自带的第一下眨眼，保证视觉上不出现 <1s 的双眨。
HOLD_BLINK_HANDOFF_MS = 1200
#: task-35：hold 双眼对称硬断言——末帧 L/R 睁眼差超过该值就对称化（取较大值=把闭的睁开）。
HOLD_EYE_SYMMETRY_EPS = 0.15
#: task-35 低频诊断：live 参数里 |EYE_L_OPEN - EYE_R_OPEN| 超过该值视为「疑单眼」。
EYE_ASYMMETRY_WARN_EPS = 0.3
#: task-35 低频诊断：连续这么多次采样都不对称才告警（防单帧过渡误报）。
EYE_ASYMMETRY_WARN_SAMPLES = 2
#: task-35 低频诊断：采样间隔（ms）。只采 2 个 live 参数（2 次 get_param），开销可忽略。
EYE_ASYMMETRY_SAMPLE_MS = 500
HOLD_BALL_AMP_MIN = 0.03
HOLD_BALL_AMP_MAX = 0.05
HOLD_BALL_PERIOD_MIN_MS = 2000
HOLD_BALL_PERIOD_MAX_MS = 4000
#: D-061/task-17（F0）：hold 微生命写回频率。16 ms ≈60 Hz 与渲染帧同步；眨眼/眼球都由
#: `_hold_apply()` 按时间连续算 + 限速，单帧不再出现 0↔1 硬切（task-16 实测）。
HOLD_TICK_MS = 16
#: D-061/task-17（F0b）：hold 快照滚动采样的节拍与启动延迟。
#: 只在「动作起播后可能进 hold 的窗口」采样（起播 3.0 s 后，够抓末段；点击/loop idle 不采）。
FACE_TRACK_TICK_MS = 33
FACE_TRACK_START_MS = 3000
#: S4/S2 交界（2026-12-08）：face-track 结束边沿的「可疑跳变」阈值。
#: 旧实现只在单帧跳变 >0.6 时猜「动作播完了」，但表情层会把末帧的 ``EYE_*_SMILE``
#: 拉到 1.0、把 ``EYE_*_OPEN`` 乘小（smile01 = ×0.75），真有 finish 时 delta 可能只有
#: 0.26 → 采样不停，引擎 finish 后恢复/眨眼的帧被当成「末帧」冻结进 hold
#: （真机 2026-12-08 20:10:30 的 hold 快照 = L 0.00 / R 0.25，冻结成细缝 4.5 s）。
#: 现在任何 ≥0.2 的跳变都问一次 ``is_motion_finished()`` 确认，确认后才停采样。
FACE_TRACK_JUMP_EPS = 0.2
HOLD_MAX_MS_DEFAULT = 10000
#: 没量到真实时长时的动作剩余估计（真机 smile02 约 4.7 s）
MOTION_DEFAULT_MS = 4700

#: ``[thinking]`` 在原版里会同时尝试这几个近义动作（照抄 M0 / BandoriPet）。
THINKING_ALIASES: tuple[str, ...] = ("thinking", "nf", "nnf", "eeto", "odoodo")

Scheduler = Callable[[int, Callable[[], None]], Any]


# --------------------------------------------------------------------------- #
# 名字解析（M0 已验证的三级匹配 + moc3 组名兜底）
# --------------------------------------------------------------------------- #
def strip_tag(tag: str) -> str:
    """把 ``[smile]`` / `` smile `` / ``a\\b\\smile`` 统一成 ``smile``（小写）。"""
    text = str(tag or "").strip().lower()
    text = text.strip("[] \t\r\n")
    return text.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]


def find_motion(tag: str, motion_names, character: str = "") -> str | None:
    """标签 → 真实动作名；命中不了返回 ``None``。

    四级顺序（前三级是 M0 已验证的，第四级是 moc3 补的）：
    1. 完全相等 / 前缀相等；
    2. 带角色前缀（``mashiro_smile``）；
    3. 边界正则（``(^|[_\\-])smile($|[_\\-]?\\d)``）—— moc3 的 ``mtn_smile01_c`` 靠这条命中；
    4. 按归一化后的组名兜底（处理 ``nf_left`` 这类标签被反着用的情形）。
    """
    if not tag:
        return None
    names = [str(name) for name in (motion_names or [])]
    if not names:
        return None

    tag_low = strip_tag(tag)
    if not tag_low:
        return None
    candidates: tuple[str, ...] = THINKING_ALIASES if tag_low == "thinking" else (tag_low,)

    # 0) 精确名优先：用户/控制台显式点了 smile02，就只能是 smile02。
    #    否则下面的前缀匹配会把 smile02_ingameV2 也算命中，再 random.choice 二选一
    #    → 同一套服装的「正常 smile02」有一半概率被播成特殊变体（242 期实测 20/40）。
    for name in names:
        if str(name).lower() == tag_low:
            return name

    char_low = str(character or "").lower()
    matches: list[str] = []
    for cand in candidates:
        prefixed = f"{char_low}_{cand}" if char_low else ""
        boundary = re.compile(rf"(^|[_\-]){re.escape(cand)}($|[_\-]?\d)")
        for name in names:
            low = name.lower()
            if low == cand or low.startswith(cand):
                matches.append(name)
            elif prefixed and (low == prefixed or low.startswith(prefixed)):
                matches.append(name)
            elif boundary.search(low):
                matches.append(name)
    if matches:
        return random.choice(matches)                   # noqa: S311

    group = normalize_motion_group(tag_low)
    if group:
        grouped = [name for name in names if normalize_motion_group(name) == group]
        if grouped:
            return random.choice(grouped)               # noqa: S311

    return tag if tag in names else None


def find_expression(name: str, expression_names) -> str | None:
    """表情名解析：忽略大小写、忽略 ``.exp`` / ``exp_`` 装饰。

    moc 的表情叫 ``smile01``，moc3 的叫 ``exp_smile01``；标签侧只会给 ``smile`` 或 ``smile01``，
    所以这里做「去装饰后相等」，而不是模糊前缀（表情用错比动作用错更显眼）。
    """
    text = str(name or "").strip()
    if not text:
        return None
    names = [str(item) for item in (expression_names or [])]
    if not names:
        return None

    def bare(value: str) -> str:
        low = value.strip().lower()
        if low.endswith(".exp"):
            low = low[: -len(".exp")]
        if low.startswith("exp_"):
            low = low[len("exp_"):]
        return low

    target = bare(text)
    for candidate in names:
        if candidate.lower() == text.lower():
            return candidate
    for candidate in names:
        if bare(candidate) == target:
            return candidate
    for candidate in names:
        if target and bare(candidate).startswith(target):
            return candidate
    return None


# --------------------------------------------------------------------------- #
# 调度
# --------------------------------------------------------------------------- #
def _thread_timer_scheduler(delay_ms: int, fn: Callable[[], None]) -> threading.Timer:
    """没有 Qt 时的默认调度：daemon `threading.Timer`（不卡退出）。"""
    timer = threading.Timer(max(0.0, delay_ms / 1000.0), fn)
    timer.daemon = True
    timer.start()
    return timer


class ActExecutor:
    """把 `pet.action` / `pet.expression` / 点击，变成渲染器调用 + 定时收尾。"""

    def __init__(
        self,
        renderer,
        *,
        motion_names: list[str] | tuple[str, ...] = (),
        expression_names: list[str] | tuple[str, ...] = (),
        character: str = "",
        default_expression: str = "default",
        idle_expression: str = "",
        schedule: Scheduler | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        on_motion_finished: Callable[[str, str], None] | None = None,
        hold_last_frame: bool = True,
        hold_max_ms: int = HOLD_MAX_MS_DEFAULT,
        eye_diag_enabled: bool = True,
    ) -> None:
        self.renderer = renderer
        self.character = character
        self._motions = [str(name) for name in motion_names]
        self._expressions = [str(name) for name in expression_names]
        self._default_expression = str(default_expression or "")
        self._idle_expression = str(idle_expression or "")
        self._schedule = schedule or _thread_timer_scheduler
        self._clock = clock
        self._rng = rng or random.Random()
        self._on_motion_finished = on_motion_finished
        #: task-35：是否开启「低频单眼诊断采样」（真机默认开；单测默认关，避免干扰 get_param 计数断言）
        self._eye_diag_enabled = bool(eye_diag_enabled)
        #: D-042 ①：动作播完**保持末帧**等下一动作（host 会在 SpeakEnd 后发 idle01）
        self._hold_last_frame = bool(hold_last_frame)
        #: 当前这个动作播完要不要保持末帧（D-056：点击反应这类**本地临时动作不要 hold**，
        #: 否则末帧+kime 表情会把脸锁住，反应结束视觉回不到 smile01）
        self._motion_hold_ok = True
        self._holding = ""

        self._motion_token = 0
        self._expression_token = 0
        self._expression_hold_until = 0.0
        self.current_motion = ""
        self.current_expression = ""
        #: D-054：当前「永久保持」的表情（临时 hold 到期后要恢复回它）
        self._persistent_expression = ""
        self._expression_restore_to = ""

        # 统计（自证看这些）
        self.stale_callbacks = 0
        self.holds = 0
        # ---- D-047 A′：hold 面部锁 + 微生命 ----
        self._hold_max_ms = max(500, int(hold_max_ms))
        self._hold_snapshot: dict[str, float] = {}
        self._hold_motion = ""
        self._hold_started = 0.0
        self._hold_tick_token = 0
        self._hold_blink_next = 0.0
        #: F0（task-17）：眨眼相位：idle / closing / opening；`_hold_blink_factor` 为上次写回值
        self._hold_blink_phase = "idle"
        self._hold_blink_phase_started = 0.0
        self._hold_blink_factor = 1.0
        self._hold_blink_fade = HOLD_BLINK_FADE_MS / 1000.0
        self._hold_blink_enabled = False
        self._hold_ball_amp = (0.0, 0.0)
        self._hold_ball_period = (1.0, 1.0)
        self.holds_face_locked = 0
        #: task-18：眨眼不变量 + 解锁交接（防止「微生命眨眼 + 引擎自带眨眼」视觉连眨）
        self._blink_last_start = 0.0
        self._blink_last_end = 0.0
        self.blink_count = 0
        self._blink_handoff_pending = False
        self._blink_handoff_token = 0
        self._blink_handoff_active = False
        self._blink_handoff_until = 0.0
        self._blink_handoff_started = 0.0
        self._blink_handoff_start_eye = (0.0, 0.0)
        self._blink_handoff_fade = HOLD_BLINK_FADE_MS / 1000.0
        self.blink_handoffs = 0
        #: task-35：hold 锁脸用的「双眼对称」基准（睁眼量/弯笑量都取较大值，双眼同值写回）
        self._hold_eye_open_base = 1.0
        self._hold_eye_smile_base = 0.0
        self.hold_eye_symmetry_fixes = 0
        #: task-35 低频诊断：live 参数里出现持续单眼时告警（抓真机现场用）
        self._eye_diag_token = 0
        self._eye_diag_active = False
        self._eye_diag_asym_samples = 0
        self.eye_asymmetry_warnings = 0
        # ---- D-047 C：idle01 排队 ----
        self._pending_idle = ""
        self._motion_started_at = 0.0
        self._motion_durations: dict[str, int] = {}
        #: D-047 A′：播放期间滚动采样（每 ~33ms 一次）；finish 后引擎会把眼睛弹回 1.0，
        #: 所以 hold 快照必须取「finish 之前最后一次采样」，不能等 poll 检测到 finish 再读。
        self._motion_face_track: dict[str, float] = {}
        self._face_track_token = 0
        self.hard_clears = 0
        self.idle_restores = 0
        self.actions_started = 0

    # ------------------------------------------------------------------ #
    # 对外：动作 / 表情
    # ------------------------------------------------------------------ #
    def play_action(self, tag: str, source: str = "chat") -> tuple[str, bool]:
        """播一个动作；返回 ``(真实动作名, 是否真的开始)``。

        D-047 C：host 的 `idle01`（`source=="system"`）如果来得比动作结束早，**排队不抢占**；
        当前动作已 finish（hold 中）时立即执行（保留 D-042 末帧保持语义）。
        """
        if self._should_queue_idle(tag, source):
            self._pending_idle = tag
            remaining = self._estimate_remaining_ms()
            log.info("[pet.act] idle01 排队：当前动作 %s 还没播完（剩余 ~%dms）→ finish 后执行",
                     self.current_motion, remaining)
            return "", False
        motion = find_motion(tag, self._motions, self.character)
        if motion is None:
            self._motion_token += 1                      # 仍作废旧定时器
            log.info("没有匹配的动作：tag=%r（可用 %d 个）", tag, len(self._motions))
            return "", False
        started = self._start_motion_with_guard(motion, loop=False)
        log.info("action tag=%r source=%s -> motion=%r started=%s token=%d",
                 tag, source, motion, started, self._motion_token)
        return motion, started

    @property
    def default_expression(self) -> str:
        """模型默认表情名（`default`）；D-039 ②3 选表情时跳过它。"""
        return self._default_expression

    @property
    def idle_expression(self) -> str:
        """常态表情配置（`pet.idle_expression`，空=走 smile02 回退链）。"""
        return self._idle_expression

    def play_expression(self, name: str, hold_ms: int | None = None) -> bool:
        """设表情。

        ``hold_ms=None`` → **永久保持**（D-039 ②2：不再 5s 后自动恢复，直到下一次新表情）；
        只有显式传 ``hold_ms`` 才排恢复定时器（点击反应这类临时表情仍用它）。
        """
        resolved = find_expression(name, self._expressions)
        if resolved is None:
            log.info("没有匹配的表情：%r（可用 %d 个）", name, len(self._expressions))
            return False
        self._expression_token += 1
        token = self._expression_token
        ok = self._apply_expression(resolved)
        if not ok:
            return False
        self._ensure_eye_diag()                        # task-35：表情变化前后也采样双眼
        if hold_ms is None:
            # 永久保持：不排恢复定时器；记住它作为「临时表情到期后的恢复目标」
            self._expression_hold_until = float("inf")
            self._persistent_expression = resolved
            self._expression_restore_to = ""
            log.info("expression %r -> %r hold=永久 token=%d", name, resolved, token)
            return True
        hold = max(0, int(hold_ms))
        # D-054：临时 hold 必须是**有限**截止时间（以前 max(inf, now+hold) 仍是 inf，
        # 到期后 int(inf-now) 抛 OverflowError，且临时表情被永久语义吞掉）。
        # 到期恢复目标 = 之前的持久表情（即使同名也恢复，避免同名临时表情到期后掉成 default）
        self._expression_restore_to = self._persistent_expression or ""
        self._expression_hold_until = self._clock() + hold / 1000.0
        log.info("expression %r -> %r hold=%dms token=%d（到期恢复 %r）",
                 name, resolved, hold, token, self._expression_restore_to or "default")
        self._schedule(int(hold), lambda t=token: self._restore_expression_if_current(t))
        return True

    def _apply_expression(self, resolved: str) -> bool:
        """应用一个**已解析**的表情，并保证表达式层同一时刻只有一个表情。

        为什么要先 ``reset_expression``：moc3 的表达式管理器
        （``pet/third_party/live2d-v2-lua/live2d/cubism3/expression.lua``
        ``ExpressionManager:play``）不会移除旧 player，而是给它排一个 fade_out、
        同时把新 player 加进列表 —— fade_out（资源里是 500 ms）期间**两条表达式同时
        生效**，``calc:"mult"`` 参数相乘（smile01 ×0.75 × smile03 ×0.93 = 0.6975）
        → 眼睛被压得比最后一个表情应有的更小。moc 引擎（``LAppModel:SetExpression``）
        自己会 ``stopAllMotions``，所以以前没暴露；在切换时统一 reset 一次，
        任何渲染器都只有一个表情生效。

        同一表情重复设置时**不动**（不 reset、不重复 set）：moc3 重复 play 同一个
        表情同样会叠加，而 reset 会让眼睛先闪回 1.0 再淡入；持久表情每轮被
        host 重发一次（``pet.expression``）时必须是无感的。
        """
        if not resolved:
            return False
        if resolved == self.current_expression:
            return True
        resetter = getattr(self.renderer, "reset_expression", None)
        if callable(resetter):
            try:
                resetter()
            except Exception:                          # noqa: BLE001
                log.debug("reset_expression 失败（继续 set）：%r", resolved, exc_info=True)
        try:
            ok = bool(self.renderer.set_expression(resolved))
        except Exception:                              # noqa: BLE001
            log.exception("set_expression 抛异常：%r", resolved)
            return False
        if ok:
            self.current_expression = resolved
        return ok

    def clear_expression(self, reason: str = "") -> bool:
        """清表情（回 default/idle）。D-039 ②4：**动作前先清**，避免旧表情挂在新动作上。"""
        self._expression_token += 1                       # 作废在飞的恢复定时器
        self._expression_hold_until = 0.0
        self._persistent_expression = ""
        self._expression_restore_to = ""
        previous = self.current_expression
        target = self._default_expression
        ok = False
        if target:
            try:
                ok = self._apply_expression(target)
            except Exception:                          # noqa: BLE001
                log.debug("清表情时 set_expression 失败", exc_info=True)
        self.current_expression = ""
        log.info("clear expression before action（reason=%s，原 %r -> %r ok=%s）",
                 reason or "-", previous, target, ok)
        return ok

    def apply_idle_expression(self, name: str | None = None) -> str:
        """常态表情（D-039 ②1）：`pet.idle_expression`（默认 smile02）→ 回退 smile01 → 第一个 smile*。"""
        wanted = str(name if name is not None else self._idle_expression or "").strip()
        resolved = find_expression(wanted, self._expressions) if wanted else None
        if resolved is None and wanted:
            log.info("常态表情 %r 不在模型里，回退 smile02/smile01/smile*", wanted)
        if resolved is None:
            for candidate in ("smile02", "smile01"):
                resolved = find_expression(candidate, self._expressions)
                if resolved:
                    break
        if resolved is None:
            smiles = [item for item in self._expressions if "smile" in item.lower()]
            resolved = smiles[0] if smiles else None
        if resolved is None:
            log.info("常态表情没设上（wanted=%r，可用 %d 个）", wanted, len(self._expressions))
            return ""
        if not self.play_expression(resolved):
            return ""
        log.info("常态表情: %s（wanted=%r，持久）", resolved, wanted or "-")
        return resolved

    # ------------------------------------------------------------------ #
    # 对外：点击分桶（D-059 按 BandoriPet 原版语义修正）
    # ------------------------------------------------------------------ #
    def on_click(self, x: float, y: float, area: str = "") -> str:
        """按点击位置选**动作**并播放；返回具体动作名（空 = 没有可用动作）。

        D-059（依据 S1 架构 + `docs/analysis-click-s2.md`，修正 D-058 查出的两个 bug）：

        1. **R1 动作选择**：`click_motion_auto_buckets(region)` 的两张 tuple **都是 motion 桶**
           （原版 `_AUTO_BUCKETS`；此前被误当 `(motion_tags, expression_tags)` 解包）——
           按两张桶顺序试：桶内对每个 tag `find_motion()` 解析成**具体动作名**、去重后
           `random.choice`；两张都空 → 全部非 idle/sys- 动作 `random.choice`。
        2. **R2 表情**：点击**默认不设表情**（原版 expression 只来自配置 `click_motion_actions`；
           v1 无配置层 → 点击不改变当前表情，日志不再出现 `expression 'kime'`）。
        3. **R3/R4**：`area` 为空也照常播（region 归一化按方案 A：`hit_area_bounds`，
           空 area 回退 body 盒——见 `_click_motion_area_bounds`）。

        点击动作仍不 hold 末帧（D-056：否则末帧面部锁会盖住恢复的微笑）。
        """
        region = self._click_region(x, y, area)
        motion = self._choose_click_motion(region)
        log.info("click x=%.0f y=%.0f area=%r -> region=%s motion=%r expression=%r",
                 x, y, area, region, motion, "")
        if motion:
            self._start_motion_with_guard(motion, loop=False, hold_last_frame=False)
        return motion or ""

    def click_region_name(self, x: float, y: float, area: str = "") -> str:
        """**只算 region、不播动作**（D-059 R3：`pet.hit.area` 拿不到命中区名时用它兜底）。"""
        return self._click_region(float(x), float(y), area)

    def _click_region(self, x: float, y: float, area: str = "") -> str:
        """点击点 → 7 区域之一（原版 `click_motion_region_for_point`，D-059 R4 方案 A 不改公式）。"""
        from .live2d_click_actions import click_motion_region_for_point

        try:
            width, height = self.renderer.viewport_size()
        except Exception:                                # noqa: BLE001
            width, height = 400, 500
        bounds = self._click_motion_area_bounds(area)
        return click_motion_region_for_point(x, y, width, height, area, bounds)

    def _click_motion_area_bounds(self, area_name: str):
        """原版 `_click_motion_area_bounds`（`pet_window.py:3378-3393`）：区域盒 + 回退。

        - `head`/`face` → head 盒（再退 union）
        - `body`/`hit`/**空串** → body 盒（再退 union）  ← R3 放宽 area 后空 area 也走这里
        - 其它名字 → 该名盒（再退 union）

        为什么空 area 也要 body 盒：原版点击拿不到命中区名时，region 归一化仍以 body 盒为基准
        （不是整窗比例）；保持一致才不会让 area="" 的点击算出不同 region。
        """
        area = str(area_name or "").strip().lower()
        getter = getattr(self.renderer, "hit_area_bounds", None)
        union_getter = getattr(self.renderer, "hit_area_union_bounds", None)

        def _bounds(name: str):
            if not callable(getter):
                return None
            try:
                return getter(name)
            except Exception:                            # noqa: BLE001
                log.debug("hit_area_bounds(%r) 失败", name, exc_info=True)
                return None

        def _union():
            if not callable(union_getter):
                return None
            try:
                return union_getter()
            except Exception:                            # noqa: BLE001
                log.debug("hit_area_union_bounds 失败", exc_info=True)
                return None

        if area in {"head", "face"}:
            return _bounds(area) or _bounds("head") or _union()
        if area in {"body", "hit", ""}:
            return _bounds("body") or _union()
        return _bounds(area) or _union()

    def _choose_click_motion(self, region: str) -> str:
        """原版 `_choose_click_action_motion`（`pet_window.py:3495-3515`；LITE `matching.rs:218-253`）。

        两张 motion 桶顺序试；桶内 tag 用 `find_motion()` 解析成具体动作名、去重后
        `self._rng.choice`；两张都空 → 全部非 idle/sys- 动作随机（原版兜底）。
        """
        from .live2d_click_actions import click_motion_auto_buckets

        motion_names = list(self._motions)
        if not motion_names:
            return ""
        for bucket in click_motion_auto_buckets(region):
            available: list[str] = []
            for tag in bucket:
                clean = strip_tag(tag)
                if not clean:
                    continue
                resolved = find_motion(clean, motion_names, self.character)
                if resolved and resolved not in available:
                    available.append(resolved)
            if available:
                return self._rng.choice(available)
        non_idle = [name for name in motion_names
                    if not _is_idle_motion_name(name) and not str(name).lower().startswith("sys-")]
        pool = non_idle or motion_names
        return self._rng.choice(pool) if pool else ""

    # ------------------------------------------------------------------ #
    # 对外：外部动过渲染器之后作废在飞状态
    # ------------------------------------------------------------------ #
    def reset(self, reason: str = "") -> None:
        """有人直接动过渲染器（例如裁窗的「动作并集扫描」）→ 作废在飞的动作/表情定时器。

        不这么做的话：扫描把当前动作顶掉 → `is_motion_finished()` 一直 False →
        3.2 s 轮询白转、最后靠 9 s 硬清收场（日志里会看到「hard clear」，那是兜底不是正常路径）。
        """
        self._cancel_blink_handoff()                    # task-18：结束上一轮交接
        self._cancel_eye_diag()                         # task-35：reset 时停掉双眼诊断采样
        self._end_hold("executor reset")
        self._blink_handoff_pending = False
        self._pending_idle = ""
        self._motion_token += 1
        self._expression_token += 1
        self.current_motion = ""
        self._holding = ""
        log.info("executor reset（%s）", reason or "外部改动了渲染器")

    # ------------------------------------------------------------------ #
    # 内部：动作生命周期
    # ------------------------------------------------------------------ #
    def _start_motion_with_guard(self, motion: str, *, loop: bool,
                                 reapply_expression: str = "",
                                 hold_last_frame: bool | None = None) -> bool:
        """起动作（带 guard token）。``hold_last_frame`` 覆盖本动作的末帧保持策略：

        - ``None``（默认）= 跟执行器全局设置（host 动作照旧 hold，D-042）；
        - ``False`` = 本动作**不**做 hold 末帧（D-056 点击反应用：播完自然回 idle，
          让 5s 后恢复的 smile01 真的看得见）。
        """
        self._cancel_blink_handoff()                    # task-18：新动作 → 结束上一轮交接
        self._end_hold("新动作")                        # D-047 A′：解锁面部参数
        self._pending_idle = ""                        # D-047 C：新动作来了，排队作废
        self._motion_hold_ok = (self._hold_last_frame if hold_last_frame is None
                                else bool(hold_last_frame))
        self._motion_token += 1
        token = self._motion_token
        self._holding = ""                             # 新动作 → 结束「保持末帧」
        try:
            started = bool(self.renderer.start_motion(motion, loop=loop))
        except Exception:                                # noqa: BLE001
            log.exception("start_motion 抛异常：%s", motion)
            started = False
        if not started:
            self._blink_handoff_pending = False
            if reapply_expression:
                self._schedule(DEFAULT_EXPRESSION_HOLD_MS,
                               lambda: self._restore_expression_if_current(self._expression_token))
            return False

        self.actions_started += 1
        self.current_motion = motion
        self._ensure_eye_diag()                        # task-35：动作期间低频双眼诊断采样
        # task-18：hold→idle 交接：若刚眨过/正在眨，解锁后引擎会在 ~0.9s 补一下眨眼，
        # 与我们的微生命眨眼叠成视觉双眨 → 起 idle 时把眼睛平滑写到全开并保持一小段（盖住那一秒）。
        if self._blink_handoff_pending and _is_idle_motion_name(motion):
            self._start_blink_handoff()
        self._blink_handoff_pending = False
        if reapply_expression:
            self._schedule(EXPRESSION_REAPPLY_MS,
                           lambda: self._reapply_expression(reapply_expression))
        self._motion_started_at = self._clock()
        # D-047 A′：开始滚动采样面部参数（见 _face_track_tick 注释）。
        # D-061/task-17（F0b）：只在「可能进 hold 的动作」后段采样：
        # - 点击反应（hold_last_frame=False）不采样；
        # - idle/loop 动作（host idle01）不采样（之前会永久 30 Hz 采样到 idle 段）；
        # - 动作起播 FACE_TRACK_START_MS 后才开始（够抓末段，少打扰播放前段）。
        self._motion_face_track = {}
        self._face_track_token += 1
        track_token = self._face_track_token
        if self._motion_hold_ok and not _is_idle_motion_name(motion):
            self._schedule(FACE_TRACK_START_MS, lambda tk=track_token: self._face_track_tick(tk))
        self._schedule(HARD_CLEAR_MS, lambda t=token: self._hard_clear_if_current(t))
        self._schedule(POLL_START_MS, lambda t=token: self._restore_idle_if_finished(t))
        return True

    def _guard(self, token: int, what: str) -> bool:
        if token != self._motion_token:
            self.stale_callbacks += 1
            log.debug("stale %s ignored: token=%d current=%d", what, token, self._motion_token)
            return False
        return True

    def _hard_clear_if_current(self, token: int) -> None:
        if not self._guard(token, "hard_clear"):
            return
        self._motion_token += 1
        self.hard_clears += 1
        log.info("hard clear (9000 ms) token=%d -> 清动作并回 idle", token)
        new_token = self._motion_token
        self._schedule(0, lambda t=new_token: self._restore_default_motion(t, force_clear=True))

    def _restore_idle_if_finished(self, token: int) -> None:
        if not self._guard(token, "poll_finished"):
            return
        try:
            finished = bool(self.renderer.is_motion_finished())
        except Exception:                                # noqa: BLE001
            finished = True
        if not finished:
            self._schedule(POLL_INTERVAL_MS, lambda t=token: self._restore_idle_if_finished(t))
            return
        # D-042 ①：动作播完 **保持最后一帧**，不自动回 idle、不硬清（host 会在 SpeakEnd 后发 idle01）
        motion_name = self.current_motion
        self._record_motion_duration(motion_name)
        if (self._motion_hold_ok and self._hold_last_frame
                and motion_name and not _is_idle_motion_name(motion_name)):
            self._motion_token += 1                    # 作废 9 s 硬清与后续轮询；但 current_motion 保留
            self.holds += 1
            self._holding = motion_name
            log.info("[pet.act] 动作 %s 播完，保持末帧等下一动作（hold_last_frame）", motion_name)
            self._notify_motion_finished(motion_name)
            # D-047 A′：锁面部参数 + 微生命；然后执行排队的 idle01（D-047 C）
            self._begin_hold(motion_name)
            self._run_pending_idle()
            return
        self._motion_token += 1
        self.idle_restores += 1
        log.info("motion finished token=%d -> 回 idle", token)
        self._restore_default_motion(self._motion_token, force_clear=False)

    # ------------------------------------------------------------------ #
    # D-047 A′：hold 期间锁面部参数 + 微生命（眨眼/眼球微动）
    # ------------------------------------------------------------------ #
    def _begin_hold(self, motion_name: str) -> None:
        """进入 hold：抓末帧面部快照，之后每帧写回（引擎 update 之后、draw 之前生效）。

        写回通道是渲染器的 pending 参数：Lua `Renderer:draw` 的顺序是
        `model:Update()` → 应用 pending parameters → `model:Draw()`，
        所以 `set_param` 排队的值**一定**在引擎结算之后、绘制之前生效（不会被动效/眨眼覆盖）。
        """
        self._cancel_blink_handoff()                    # task-18：新 hold 前结束上一轮交接
        self._blink_handoff_pending = False
        getter = getattr(self.renderer, "get_param", None)
        # 优先用「finish 前最后一次滚动采样」——这时候引擎还没把眼睛写回 1.0
        snapshot: dict[str, float] = dict(self._motion_face_track)
        self._motion_face_track = {}
        if len(snapshot) < 4 and callable(getter):
            snapshot.update(self._read_face_params())
        if not snapshot:
            log.info("[pet.act] hold 面部锁跳过（渲染器不支持读参数）motion=%s", motion_name)
            return

        # task-35（用户 2026-11-24 真机「一只眼闭一只眼」）：**双眼对称硬断言**。
        # 若末帧抓到不对称双眼（动作自带 wink / 引擎眨眼单侧残留 / 任何上游来源），
        # hold 会把「一眼闭一眼睁」冻结数秒 → 看起来像 bug。这里统一取较大值（把闭的那只睁开），
        # 并把对称基准写回快照；之后每 tick 的微生命眨眼也只用这个基准（L/R 必然同值）。
        self._symmetrize_hold_eyes(snapshot)
        self._ensure_eye_diag()                    # task-35：hold 期间也采样双眼
        # P1-13/H2（2026-12-01）：锁脸前清掉这些参数名的引擎索引缓存。引擎的
        # `paramIndexById` 一旦把名字缓存成 dummy/旧位置，hold 每帧写回都会落空
        # （真机：EYE_L_OPEN 停在 1.000，像没锁脸）。清一次后 draw 会按真实参数表解析。
        invalidator = getattr(self.renderer, "invalidate_param_cache", None)
        if callable(invalidator):
            try:
                invalidator(list(snapshot))
            except Exception:                      # noqa: BLE001
                log.debug("hold 前清参数索引缓存失败", exc_info=True)

        self._hold_snapshot = snapshot
        self._hold_motion = motion_name
        self._hold_started = self._clock()
        self._hold_tick_token += 1
        eye_open = max(snapshot.get("PARAM_EYE_L_OPEN", 1.0),
                       snapshot.get("PARAM_EYE_R_OPEN", 1.0))
        self._hold_blink_enabled = eye_open > HOLD_BLINK_THRESHOLD
        self._hold_blink_next = self._hold_started + self._rng.uniform(
            HOLD_BLINK_MIN_MS, HOLD_BLINK_MAX_MS) / 1000.0
        # F0（task-17）：眨眼按时间连续插值。渐变时长取「至少 80 ms」且保证
        # 「60 fps 单帧眼睛参数变化 ≤ HOLD_BLINK_MAX_FRAME_DELTA·headroom」——
        # 末帧睁得越大、渐变越缓（不会为了 80 ms 硬凑出 >0.15 的单帧跳变）。
        frame_s = 1000.0 / 60.0
        self._hold_blink_fade = max(
            HOLD_BLINK_FADE_MS,
            eye_open * frame_s / (HOLD_BLINK_MAX_FRAME_DELTA * HOLD_BLINK_FRAME_HEADROOM),
        ) / 1000.0
        self._hold_blink_phase = "idle"
        self._hold_blink_phase_started = 0.0
        self._hold_blink_factor = 1.0
        self._hold_ball_amp = (
            self._rng.uniform(HOLD_BALL_AMP_MIN, HOLD_BALL_AMP_MAX),
            self._rng.uniform(HOLD_BALL_AMP_MIN, HOLD_BALL_AMP_MAX),
        )
        self._hold_ball_period = (
            self._rng.uniform(HOLD_BALL_PERIOD_MIN_MS, HOLD_BALL_PERIOD_MAX_MS) / 1000.0,
            self._rng.uniform(HOLD_BALL_PERIOD_MIN_MS, HOLD_BALL_PERIOD_MAX_MS) / 1000.0,
        )
        self.holds_face_locked += 1
        log.info("[pet.act] hold 期间锁定面部参数 %d 项（motion=%s）", len(snapshot), motion_name)
        log.info("[pet.act] hold 微生命：眨眼=%s（渐变≥%dms）眼球微动=on hold上限=%dms",
                 "on" if self._hold_blink_enabled else "off", HOLD_BLINK_FADE_MS, self._hold_max_ms)
        self._hold_apply()
        token = self._hold_tick_token
        self._schedule(HOLD_TICK_MS, lambda t=token: self._hold_tick(t))

    def _symmetrize_hold_eyes(self, snapshot: dict[str, float]) -> None:
        """task-35：hold 锁脸前把双眼参数对称化（硬断言，双眼必然同值）。

        用户 2026-11-24 真机反馈「一只眼闭一只眼」：不管来源是动作末帧自带 wink、
        引擎眨眼单侧残留还是上游其它状态，只要末帧 L/R 睁眼差 > ``HOLD_EYE_SYMMETRY_EPS``，
        就统一取**较大值**（把闭的那只睁开）并写回快照；`PARAM_EYE_L/R_SMILE` 同样对称化。
        这样后续每 tick 的微生命眨眼都从同一个基准出发，任何时刻 L/R 都相等。
        """
        eye_l = snapshot.get("PARAM_EYE_L_OPEN")
        eye_r = snapshot.get("PARAM_EYE_R_OPEN")
        if eye_l is not None or eye_r is not None:
            values = [float(value) for value in (eye_l, eye_r) if value is not None]
            eye_l = None if eye_l is None else float(eye_l)
            eye_r = None if eye_r is None else float(eye_r)
            self._hold_eye_open_base = max(values)
            # P1-13/H2：若末帧采样只拿到一只眼（另一只读取失败/暂时不在参数表），
            # 也必须把**双眼都**写进快照并锁成同值；否则漏掉的那只眼不写回、
            # hold 期间会跟引擎回到 1.000（真机 H2 的另一条路径）。
            if ((eye_l is None) != (eye_r is None)
                    or (eye_l is not None and eye_r is not None
                        and abs(eye_l - eye_r) > HOLD_EYE_SYMMETRY_EPS)):
                self.hold_eye_symmetry_fixes += 1
                log.info("[pet.act] hold 末帧双眼 L=%s R=%s → 对称化为 %.2f（task-35/P1-13）",
                         "n/a" if eye_l is None else "%.2f" % eye_l,
                         "n/a" if eye_r is None else "%.2f" % eye_r,
                         self._hold_eye_open_base)
            snapshot["PARAM_EYE_L_OPEN"] = self._hold_eye_open_base
            snapshot["PARAM_EYE_R_OPEN"] = self._hold_eye_open_base
        smile_l = snapshot.get("PARAM_EYE_L_SMILE")
        smile_r = snapshot.get("PARAM_EYE_R_SMILE")
        if smile_l is not None or smile_r is not None:
            values = [float(value) for value in (smile_l, smile_r) if value is not None]
            self._hold_eye_smile_base = max(values)
            snapshot["PARAM_EYE_L_SMILE"] = self._hold_eye_smile_base
            snapshot["PARAM_EYE_R_SMILE"] = self._hold_eye_smile_base

    def _read_face_params(self) -> dict[str, float]:
        """读 hold 白名单的 20+2 项面部参数（快照用）。

        D-061/task-17（F0b）：若渲染器提供批量接口 ``get_params(ids)``（一次 Lua 调用返回
        多项），优先用它，减少跨语言次数；当前移植件只有逐项 ``get_param``，则退回逐项读。
        """
        param_ids = HOLD_FACE_PARAMS + HOLD_BALL_PARAMS
        batch = getattr(self.renderer, "get_params", None)
        if callable(batch):
            try:
                values = batch(list(param_ids))
                if isinstance(values, dict) and values:
                    return {str(key): float(value) for key, value in values.items()
                            if value is not None}
            except Exception:                          # noqa: BLE001
                log.debug("批量 get_params 失败，退回逐项读", exc_info=True)
        getter = getattr(self.renderer, "get_param", None)
        if not callable(getter):
            return {}
        sample: dict[str, float] = {}
        for param_id in param_ids:
            try:
                value = getter(param_id)
            except Exception:                          # noqa: BLE001
                value = None
            if value is not None:
                sample[param_id] = float(value)
        return sample

    def _face_track_tick(self, token: int) -> None:
        """动作后段每 ~33ms 采一次面部参数（用于 hold 快照）。

        为什么不用 poll 时现读：motion 一结束引擎就 release 权重、眨眼管理立刻把
        `PARAM_EYE_*_OPEN` 写回 1.0（D-046 实测 finish 后 <10ms），poll 间隔 500ms →
        现读只能读到「已经恢复」的脸。滚动采样能拿到 finish 前最后一帧（闭眼）。

        D-061/task-17（F0b）停止条件（此前 loop idle 上会**永不停**）：
        - 动作已进 hold / 切走 / 结束 → 停；
        - 当前动作是 idle/loop（host `idle01`） → 立即停；
        - 本动作不会 hold（点击反应 `hold_last_frame=False`） → 不采（本来也不会启动）。
        """
        if (token != self._face_track_token or self._holding or not self.current_motion
                or _is_idle_motion_name(self.current_motion)
                or not self._motion_hold_ok):
            return
        sample = self._read_face_params()
        if not sample:
            return
        previous = self._motion_face_track
        # 结束边沿检测：motion 一结束引擎会立刻 release 权重，眼睛/笑容在一帧内跳回
        # 默认值（幅度 ≈1.0）。S4/S2 交界（2026-12-08）：旧实现只在单帧 delta >0.6 时猜
        # 「播完了」，但表情层会把末帧 SMILE 拉到 1.0、把 EYE_OPEN 乘小（smile01 ×0.75），
        # 真有 finish 时 delta 可能只有 0.26 → 采样不停，**引擎 finish 后恢复/眨眼的帧
        # 被当成「末帧」冻结进 hold**（真机日志：hold 快照 L=0.00 R=0.25 → 眼睛细缝 4.5s）。
        # 现在只要出现 ≥0.2 的可疑跳变就问一次 is_motion_finished 确认：确认 finish 才
        # 停采样并保留 previous（= 最后一个 pre-finish 帧）；没播完就继续跟（动作内部的
        # 快速眼部动画不会再被误判成 finish）。
        if previous:
            jump = 0.0
            for param_id in ("PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN",
                             "PARAM_EYE_L_SMILE", "PARAM_EYE_R_SMILE"):
                if param_id in previous and param_id in sample:
                    jump = max(jump, abs(sample[param_id] - previous[param_id]))
            if jump > FACE_TRACK_JUMP_EPS:
                finished = self._motion_finished_checked()
                if finished is None:                   # 渲染器没有该接口 → 退回旧的 0.6 启发式
                    finished = jump > 0.6
                if finished:
                    self._face_track_token += 1        # 停：保留 previous 作为末帧快照
                    return
        self._motion_face_track = sample
        self._schedule(FACE_TRACK_TICK_MS, lambda tk=token: self._face_track_tick(tk))

    def _motion_finished_checked(self) -> bool | None:
        """只读问一次「动作播完了吗」；渲染器不支持时返回 None。

        只在 face-track 采到可疑跳变时调用（每个动作至多几次），不会污染常规 poll 的
        500 ms 节拍；``LAppModel:IsMotionFinished`` 只查队列、不推进动画。
        """
        checker = getattr(self.renderer, "is_motion_finished", None)
        if not callable(checker):
            return None
        try:
            return bool(checker())
        except Exception:                              # noqa: BLE001
            log.debug("is_motion_finished 失败（face-track 结束边沿）", exc_info=True)
            return None

    def _hold_tick(self, token: int) -> None:
        if token != self._hold_tick_token or not self._hold_snapshot:
            return
        elapsed_ms = (self._clock() - self._hold_started) * 1000.0
        if elapsed_ms >= self._hold_max_ms:
            log.warning("[pet.act] hold 超过上限 %dms → 强制回 idle（防 host 异常永久定格）",
                        self._hold_max_ms)
            self._end_hold("hold 上限")
            self._motion_token += 1
            self.idle_restores += 1
            self._restore_default_motion(self._motion_token, force_clear=False)
            return
        self._hold_apply()
        self._schedule(HOLD_TICK_MS, lambda t=token: self._hold_tick(t))

    def _hold_apply(self) -> None:
        """把「末帧快照 + 眨眼相位 + 眼球微动」写进渲染器 pending 参数。

        D-061/task-17（F0）：眨眼由「0/1 硬切」改为**时间连续插值**——`closing` 阶段按
        `1-(now-start)/fade` 线性闭眼、`opening` 阶段按 `(now-start)/fade` 线性睁眼；
        `fade` 在 `_begin_hold` 按末帧睁眼幅度算（≥80 ms 且保证 60 fps 单帧 Δeye ≤
        `HOLD_BLINK_MAX_FRAME_DELTA`×余量）。写回节拍 16 ms，但帧与帧之间的像素差
        由**时间**决定，因此不会因「一帧里落了两次写回」而翻倍。
        眼球微动同样在 16 ms 节拍上按 `sin(2π·elapsed/period)` 连续更新（消除 33 ms 阶梯）。
        """
        if not self._hold_snapshot:
            return
        setter = getattr(self.renderer, "set_param", None)
        if not callable(setter):
            return
        now = self._clock()
        elapsed = max(0.0, now - self._hold_started)
        # 眨眼：末帧眼睛明显睁开才眨；闭眼笑（smile02）保持闭眼
        blink_factor = self._hold_blink_factor
        if self._hold_blink_enabled:
            fade = max(1e-3, self._hold_blink_fade)
            if self._hold_blink_phase == "idle" and now >= self._hold_blink_next:
                # task-18 不变量（防御）：相邻两次眨眼的最小间隔——任何提前重置 next 的路径都不会连眨；
                # 过近就顺延，不开始新的 closing。
                if (self._blink_last_start > 0.0
                        and now - self._blink_last_start < HOLD_BLINK_MIN_GAP_MS / 1000.0):
                    self._hold_blink_next = (self._blink_last_start
                                             + HOLD_BLINK_MIN_GAP_MS / 1000.0)
                else:
                    self._hold_blink_phase = "closing"
                    self._hold_blink_phase_started = now
                    self._blink_last_start = now
                    self.blink_count += 1
                    log.debug("[pet.act] blink #%d start（hold 内 +%.0fms，fade=%.0fms）",
                              self.blink_count, elapsed * 1000.0, fade * 1000.0)
            if self._hold_blink_phase == "closing":
                blink_factor = max(0.0, 1.0 - (now - self._hold_blink_phase_started) / fade)
                if blink_factor <= 0.0:
                    self._hold_blink_phase = "opening"
                    self._hold_blink_phase_started = now
            elif self._hold_blink_phase == "opening":
                blink_factor = min(1.0, (now - self._hold_blink_phase_started) / fade)
                if blink_factor >= 1.0:
                    blink_factor = 1.0
                    self._hold_blink_phase = "idle"
                    self._blink_last_end = now
                    self._hold_blink_next = now + self._rng.uniform(
                        HOLD_BLINK_MIN_MS, HOLD_BLINK_MAX_MS) / 1000.0
            self._hold_blink_factor = blink_factor
        import math

        for param_id, value in self._hold_snapshot.items():
            target = value
            # task-35：双眼参数不再取各自快照值，统一用对称基准写回（L/R 必然同值）。
            if param_id in ("PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"):
                target = self._hold_eye_open_base * blink_factor
            elif param_id in ("PARAM_EYE_L_SMILE", "PARAM_EYE_R_SMILE"):
                target = self._hold_eye_smile_base
            elif param_id in HOLD_BALL_PARAMS:
                index = HOLD_BALL_PARAMS.index(param_id)
                amplitude = self._hold_ball_amp[index]
                period = max(0.5, self._hold_ball_period[index])
                target = value + amplitude * math.sin(2.0 * math.pi * elapsed / period)
            try:
                setter(param_id, float(target), 1.0)
            except Exception:                          # noqa: BLE001
                log.debug("hold 写回参数失败：%s", param_id, exc_info=True)

    def _end_hold(self, reason: str) -> None:
        if not self._hold_snapshot:
            return
        # task-18：解锁前判断「刚眨过/正在眨」→ 记下交接信息（解锁后掩盖引擎自带的第一下眨眼）。
        now = self._clock()
        recent_blink = False
        if self._hold_blink_enabled:
            if self._hold_blink_phase != "idle":
                recent_blink = True
            elif (self._blink_last_end > 0.0
                  and now - self._blink_last_end < HOLD_BLINK_HANDOFF_RECENT_MS / 1000.0):
                recent_blink = True
        open_l = float(self._hold_snapshot.get("PARAM_EYE_L_OPEN", 1.0))
        open_r = float(self._hold_snapshot.get("PARAM_EYE_R_OPEN", 1.0))
        eye_base = max(open_l, open_r, self._hold_eye_open_base)
        factor = float(self._hold_blink_factor)
        self._blink_handoff_pending = bool(recent_blink)
        # task-35：交接起点也用对称基准（L/R 同值），不会留单眼残留
        self._blink_handoff_start_eye = (eye_base * factor, eye_base * factor)
        self._blink_handoff_fade = max(1e-3, self._hold_blink_fade)
        param_ids = list(self._hold_snapshot)
        clearer = getattr(self.renderer, "clear_params", None)
        if callable(clearer):
            try:
                clearer(param_ids)
            except Exception:                          # noqa: BLE001
                log.debug("clear_params 失败", exc_info=True)
        locked = len(self._hold_snapshot)
        self._face_track_token += 1                    # 停滚动采样
        self._motion_face_track = {}
        self._hold_snapshot = {}
        self._hold_motion = ""
        self._hold_tick_token += 1                     # 作废 tick
        self._hold_blink_phase = "idle"
        self._hold_blink_factor = 1.0
        log.info("[pet.act] hold 结束（%s）：解锁面部参数 %d 项", reason, locked)

    # ------------------------------------------------------------------ #
    # task-18：眨眼交接（hold→idle 解锁后掩盖引擎自带的第一下眨眼）
    # ------------------------------------------------------------------ #
    def _cancel_blink_handoff(self) -> None:
        if not self._blink_handoff_active:
            return
        self._blink_handoff_active = False
        self._blink_handoff_token += 1
        self._blink_handoff_until = 0.0
        clearer = getattr(self.renderer, "clear_params", None)
        if callable(clearer):
            try:
                clearer(["PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"])
            except Exception:                          # noqa: BLE001
                log.debug("交接 clear_params 失败", exc_info=True)

    def _start_blink_handoff(self) -> None:
        """解锁后把眼睛从当前值平滑抬到全开并保持 ``HOLD_BLINK_HANDOFF_MS``。

        真机实测（task-18 探针）：解锁后引擎自带的下一拍眨眼固定在 **+0.9s** 左右出现；
        而我们的微生命眨眼常在 hold 尾部，两者叠加视觉上像「连着眨两次」。
        这 1.2s 窗口用 pending 参数把眼睛写开，盖住引擎那一拍，保证视觉上不出现 <1s 双眨。
        """
        setter = getattr(self.renderer, "set_param", None)
        if not callable(setter):
            return
        self._cancel_blink_handoff()
        self._blink_handoff_active = True
        self._blink_handoff_token += 1
        token = self._blink_handoff_token
        now = self._clock()
        self._blink_handoff_started = now
        self._blink_handoff_until = now + HOLD_BLINK_HANDOFF_MS / 1000.0
        self.blink_handoffs += 1
        log.debug("[pet.act] blink 交接：解锁后写开眼 %.0fms（盖住引擎补眨）",
                  HOLD_BLINK_HANDOFF_MS)
        self._schedule(HOLD_TICK_MS, lambda: self._blink_handoff_tick(token))

    def _blink_handoff_tick(self, token: int) -> None:
        if token != self._blink_handoff_token or not self._blink_handoff_active:
            return
        now = self._clock()
        if now >= self._blink_handoff_until:
            self._cancel_blink_handoff()
            return
        setter = getattr(self.renderer, "set_param", None)
        if callable(setter):
            fade = max(1e-3, self._blink_handoff_fade)
            progress = min(1.0, (now - self._blink_handoff_started) / fade)
            start_l, start_r = self._blink_handoff_start_eye
            for param_id, value in (("PARAM_EYE_L_OPEN", start_l + (1.0 - start_l) * progress),
                                    ("PARAM_EYE_R_OPEN", start_r + (1.0 - start_r) * progress)):
                try:
                    setter(param_id, float(value), 1.0)
                except Exception:                      # noqa: BLE001
                    log.debug("交接写回失败：%s", param_id, exc_info=True)
        self._schedule(HOLD_TICK_MS, lambda: self._blink_handoff_tick(token))

    # ------------------------------------------------------------------ #
    # task-35：低频「单眼」诊断（真机抓现场用；2 次 get_param / 500ms，开销可忽略）
    # ------------------------------------------------------------------ #
    def _ensure_eye_diag(self) -> None:
        """在「有动作/保持末帧/表情」期间启动低频双眼对称采样（已启动则复用）。"""
        if not self._eye_diag_enabled:
            return
        if self._eye_diag_active:
            return
        if not callable(getattr(self.renderer, "get_param", None)):
            return
        self._eye_diag_active = True
        self._eye_diag_token += 1
        token = self._eye_diag_token
        self._schedule(EYE_ASYMMETRY_SAMPLE_MS, lambda: self._eye_diag_tick(token))

    def _cancel_eye_diag(self) -> None:
        self._eye_diag_active = False
        self._eye_diag_token += 1
        self._eye_diag_asym_samples = 0

    def _eye_diag_tick(self, token: int) -> None:
        if token != self._eye_diag_token or not self._eye_diag_active:
            return
        getter = getattr(self.renderer, "get_param", None)
        eye_l = eye_r = None
        if callable(getter):
            try:
                eye_l = getter("PARAM_EYE_L_OPEN")
                eye_r = getter("PARAM_EYE_R_OPEN")
            except Exception:                          # noqa: BLE001
                eye_l = eye_r = None
        if eye_l is not None and eye_r is not None:
            if abs(float(eye_l) - float(eye_r)) > EYE_ASYMMETRY_WARN_EPS:
                self._eye_diag_asym_samples += 1
                if self._eye_diag_asym_samples >= EYE_ASYMMETRY_WARN_SAMPLES:
                    # 连续 2 次采样（≥500ms）都不对称 → 打 warning，带上现场状态
                    self.eye_asymmetry_warnings += 1
                    self._eye_diag_asym_samples = 0
                    log.warning(
                        "[pet.act] 单眼告警：|EYE_L_OPEN-EYE_R_OPEN|>%.1f 持续 ≥%d 次采样"
                        "（L=%.2f R=%.2f；motion=%r holding=%r expression=%r，"
                        "hold_blink_phase=%r）——请截图并反馈",
                        EYE_ASYMMETRY_WARN_EPS, EYE_ASYMMETRY_WARN_SAMPLES,
                        float(eye_l), float(eye_r), self.current_motion,
                        self._holding, self.current_expression, self._hold_blink_phase)
            else:
                self._eye_diag_asym_samples = 0
        # 继续条件：还在动作（非 idle）/保持末帧/有表情；都结束就停（不常驻采样）
        busy = bool(self._holding) or bool(self.current_motion) or bool(self.current_expression)
        if busy and not _is_idle_motion_name(self.current_motion or ""):
            self._schedule(EYE_ASYMMETRY_SAMPLE_MS, lambda: self._eye_diag_tick(token))
        elif bool(self._holding):
            self._schedule(EYE_ASYMMETRY_SAMPLE_MS, lambda: self._eye_diag_tick(token))
        else:
            self._eye_diag_active = False

    # ------------------------------------------------------------------ #
    # D-047 C：idle01 排队（不抢占未完成动作）
    # ------------------------------------------------------------------ #
    def _should_queue_idle(self, tag: str, source: str) -> bool:
        if source != "system":
            return False
        motion = find_motion(tag, self._motions, self.character)
        if motion is None or not _is_idle_motion_name(str(motion)):
            return False
        if not self.current_motion or self._holding:
            return False
        if _is_idle_motion_name(self.current_motion):
            return False
        return True

    def _record_motion_duration(self, motion_name: str) -> None:
        if not motion_name or self._motion_started_at <= 0:
            return
        elapsed_ms = int((self._clock() - self._motion_started_at) * 1000.0)
        if 100 <= elapsed_ms <= 60000:
            self._motion_durations[motion_name] = elapsed_ms

    def _estimate_remaining_ms(self) -> int:
        duration = self._motion_durations.get(self.current_motion, MOTION_DEFAULT_MS)
        elapsed_ms = int((self._clock() - self._motion_started_at) * 1000.0)
        return max(0, duration - elapsed_ms)

    def _run_pending_idle(self) -> None:
        if not self._pending_idle:
            return
        tag = self._pending_idle
        self._pending_idle = ""
        log.info("[pet.act] 排队中的 %s 现在执行（当前动作已 finish）", tag)
        self.play_action(tag, source="system")

    def _notify_motion_finished(self, motion_name: str) -> None:
        if self._on_motion_finished is not None and motion_name:
            try:
                self._on_motion_finished(motion_name, "finished")
            except Exception:                            # noqa: BLE001
                log.debug("on_motion_finished 回调失败", exc_info=True)

    def _restore_default_motion(self, token: int, *, force_clear: bool) -> None:
        if token != self._motion_token:
            self.stale_callbacks += 1
            return
        if force_clear:
            try:
                self.renderer.clear_motions()
            except Exception:                            # noqa: BLE001
                log.debug("clear_motions 失败", exc_info=True)
            self._schedule(IDLE_AFTER_CLEAR_MS, lambda t=token: self._start_idle_if_current(t))
        else:
            self._start_idle_if_current(token)

    def _start_idle_if_current(self, token: int) -> None:
        if token != self._motion_token:
            self.stale_callbacks += 1
            return
        motion_name = self.current_motion
        self.current_motion = ""
        if self._on_motion_finished is not None and motion_name:
            try:
                self._on_motion_finished(motion_name, "finished")
            except Exception:                            # noqa: BLE001
                log.debug("on_motion_finished 回调失败", exc_info=True)

        idle_names = [name for name in self._motions if is_idle_motion(name)]
        if not idle_names:
            try:
                self.renderer.clear_motions()
            except Exception:                            # noqa: BLE001
                pass
            return
        idle = self._rng.choice(idle_names)
        try:
            self.renderer.start_motion(idle, loop=True)
            log.info("idle motion: %r", idle)
        except Exception:                                # noqa: BLE001
            log.exception("起 idle 失败：%s", idle)
        self._apply_default_expression()

    # ------------------------------------------------------------------ #
    # 内部：表情收尾
    # ------------------------------------------------------------------ #
    def _reapply_expression(self, name: str) -> None:
        resolved = find_expression(name, self._expressions)
        if resolved:
            self.renderer.set_expression(resolved)

    def _restore_expression_if_current(self, token: int) -> None:
        if token != self._expression_token:
            self.stale_callbacks += 1
            return
        until = self._expression_hold_until
        if not math.isfinite(until):
            # D-054 防御：永久表情不该有恢复定时器；万一来到了，直接返回（别 int(inf) 崩）
            log.debug("_restore_expression_if_current: hold_until 非有限，忽略（token=%d）", token)
            return
        remaining_ms = int((until - self._clock()) * 1000)
        if remaining_ms > 0:
            self._schedule(min(remaining_ms, EXPRESSION_POLL_MAX_MS),
                           lambda t=token: self._restore_expression_if_current(t))
            return
        # 临时表情到期：优先恢复「之前的持久表情」（用户期望：点击反应约 5s 后恢复微笑），
        # 没有持久表情才回 default（D-055 ②2 / D-054 回归测试）。
        restore_to = self._expression_restore_to
        self._expression_restore_to = ""
        self._expression_hold_until = 0.0
        if restore_to:
            try:
                if self._apply_expression(restore_to):
                    log.info("临时表情结束 → 恢复持久表情 %r（token=%d）", restore_to, token)
                    return
            except Exception:                          # noqa: BLE001
                log.debug("恢复持久表情失败：%r", restore_to, exc_info=True)
        self._apply_default_expression()

    def _apply_default_expression(self) -> None:
        """收尾时把「视觉常态表情」设回去（D-056：不再一律掉成空表情）。

        以前这里只设 model 的 ``default``（空表情）→ hold 上限强制回 idle 时，用户看到
        「表情没了/无表情待机」。正确顺序是：

        1. **持久表情**（启动时 `apply_idle_expression` → 真机是 `smile01`）；
        2. 配了 `pet.idle_expression` 也兜一层（动作前 `clear_expression` 会清掉持久表情）；
        3. 都没有才回 model ``default``。

        这样「单击反应 5s 到期」与「hold 上限强兜」两条路径**都会视觉回到 smile01**。
        """
        if self._clock() < self._expression_hold_until:
            return
        for candidate in (self._persistent_expression, self._idle_expression):
            if not candidate:
                continue
            resolved = find_expression(candidate, self._expressions)
            if not resolved:
                continue
            try:
                if not self._apply_expression(resolved):
                    continue
            except Exception:                          # noqa: BLE001
                log.debug("恢复常态表情失败：%r", resolved, exc_info=True)
                continue
            if not self._persistent_expression:
                # 兜底套用常态表情后它就是新的持久表情（临时表情到期仍会回到它）
                self._persistent_expression = resolved
            log.info("[pet.act] 常态表情恢复: %r（wanted=%r）", resolved, candidate)
            return
        if not self._default_expression:
            self.current_expression = ""
            return
        try:
            if self._apply_expression(self._default_expression):
                log.debug("默认表情: %s", self._default_expression)
        except Exception:                              # noqa: BLE001
            log.debug("默认表情失败", exc_info=True)
