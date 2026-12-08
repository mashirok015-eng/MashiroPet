"""pet 侧总线接线：**后台 asyncio 跑总线，主线程碰渲染器**。

结构（D-005 批准的骨架，`shared/loopbridge.py` 是唯一接缝）：

```
后台 loop 线程                     主线程（Qt QTimer / 自证 Ticker）
─────────────                     ────────────────────────────
BusClient.run()  ──读到消息──▶ Mailbox.put(env)
                                    │
                     PetBridge.pump() ──drain──▶ renderer.*（只在主线程）
                                                  └── 需要回发时 ──▶ loop.spawn(client.send(env))
```

三条铁律（违反任何一条都会在自证里红）：
1. **渲染器只在主线程被调用**——`pump()` 断言当前线程 == 构造时的线程；
2. **async 侧只准 `Mailbox.put`**——读循环里不做任何渲染/IO/序列化；
3. **主线程一个 `await` 都没有**——所有回发都是 `loop.spawn(...)` 发出去不等。

契约 v2 的四条硬语义也都在这里落地：
* ``pet.ready`` 带 ``motion_groups``（D-003）；
* **每次 ``welcome`` 都重发 ``pet.ready``**（§2.7）——靠后台边沿检测 + `_Welcome` 哨兵；
* ``pet.lip.at`` 排程，**落后 >120 ms 丢帧**、静音 180 ms 归零（§2.5）；
* ``pet.motion.finished`` 原样回填 ``trace``（§1）。
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from shared import contracts
from shared.contracts import Envelope, Msg
from shared.loopbridge import AsyncLoopThread, Mailbox

from .act import ActExecutor, find_expression, find_motion
from .modelinfo import ModelManifest, load_manifest
from .naming import is_idle_motion
from .render.protocol import Renderer, ViewParams

log = logging.getLogger("pet.bridge")


def _text_fingerprint(text: str) -> tuple[int, str]:
    """日志用正文指纹：**只**返回长度与 sha256 前 8 位，绝不返回正文。

    气泡正文属于用户隐私（可能包含聊天内容）；bridge 与 ``pet.bubble`` 的日志都只记指纹。
    这里不 import ``pet.bubble``（那会把 PySide6 拉进 headless 路径）。
    """
    raw = str(text or "")
    return len(raw), hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def _default_expression(manifest: ModelManifest | None) -> str:
    """默认表情：优先模型自带的 ``default``，其次第一个表情（源码 `_find_default_expression`）。"""
    if manifest is None:
        return ""
    names = list(manifest.expression_names)
    if "default" in names:
        return "default"
    return names[0] if names else ""


def _hold_max_ms_from_config() -> int:
    """D-047 A′ 安全上限：hold 最长多久（默认 10000ms），超时强制回 idle。

    只读 config（`ConfigManager` 公开接口），不改 `shared/`。
    """
    try:
        from shared.config import ConfigManager

        return int(ConfigManager().get("pet.hold_max_ms", 10000))
    except Exception:                                  # noqa: BLE001
        return 10000


def _idle_expression_from_config() -> str:
    """D-039 ②1：常态表情配置 `pet.idle_expression`（默认 smile02，空=让执行器走回退链）。

    只**读** config（`ConfigManager` 公开接口），不改 `shared/`。
    """
    try:
        from shared.config import ConfigManager

        return str(ConfigManager().get("pet.idle_expression", "smile02") or "")
    except Exception:                                  # noqa: BLE001
        return "smile02"

#: 契约 §2.5：落后超过这个秒数的口型帧直接丢，不补播。
LIP_DROP_LATE_S = 0.120
#: 契约 §2.5：静音 180 ms 后 level 归零、form 回中性。
LIP_ZERO_AFTER_S = 0.180
#: ``at`` 往回跳超过这个量，认为换了一句话（新句子从 0 起算）。
LIP_NEW_SENTENCE_BACK_S = 0.25
#: ``at`` 超前基准超过这个量 → 说明基准已冻结（D-013 修法 ①c）。
LIP_JUMP_AHEAD_S = 0.5
#: 连续丢这么多帧就强制重锚一次（D-013 修法 ②）。
LIP_MAX_CONSECUTIVE_DROPS = 10
#: 后台线程检测「新连接」的轮询间隔（`BusClient` 不暴露 welcome 回调，只能边沿检测）。
WELCOME_POLL_S = 0.02

__all__ = ["BubbleSink", "PetBridge", "WindowFxSink"]


class WindowFxSink(Protocol):
    """整窗动效（``pet.window_fx`` / ``pet.emotion.window_fx``）。M1-5 由 `pet/window.py` 实现。"""

    def apply(self, kind: str, intensity: int) -> None: ...


class BubbleSink(Protocol):
    """头顶气泡（``pet.bubble``）。M1-5 由 `pet/bubble.py` 实现。

    方法名是 ``show_text`` 而不是 ``show``：后者会被 QWidget.show() 占用。
    """

    def show_text(self, text: str, ttl_ms: int, mode: str) -> None: ...


@dataclass(frozen=True, slots=True)
class _Welcome:
    """哨兵：后台线程发现「连上了一个新会话」，让**主线程**去构造并发送 ``pet.ready``。

    为什么不在后台线程直接发：发 ready 要读模型清单（`ModelManifest`），
    清单的所有者是主线程；跨线程读同一个对象是后续 30 min soak 最容易出的错。
    """


class PetBridge:
    """把总线消息变成渲染器调用，把渲染器状态变回总线消息。"""

    def __init__(
        self,
        *,
        client: Any,
        renderer: Renderer,
        manifest: ModelManifest | None = None,
        loop: AsyncLoopThread | None = None,
        mailbox: Mailbox | None = None,
        window_fx: WindowFxSink | None = None,
        bubble: BubbleSink | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_shutdown: Callable[[str], None] | None = None,
        act_schedule: Callable[[int, Callable[[], None]], Any] | None = None,
    ) -> None:
        self.client = client
        self.renderer = renderer
        self.manifest = manifest
        self.mailbox = mailbox or Mailbox()
        self.loop = loop or AsyncLoopThread(name="pet-bus")
        self.window_fx = window_fx
        self.bubble = bubble
        self._clock = clock
        self._on_shutdown = on_shutdown
        #: 执行器定时器入口（构造 + 换装重建执行器共用；测试里传假调度器）
        self._act_schedule = act_schedule
        # 执行器：M1-4 的 guard token / 硬清 / 回 idle / 表情保持都在里面。
        # Qt 里传 `QTimer.singleShot`，自证里传假时钟（确定性验证 9 s / 3.2 s）。
        self.executor = self._build_executor(manifest)
        #: 换装用：最近一次模型清单/fit 扫描时用过的 models_dir（main 传入；空=未提供时换装不可用）
        self.models_dir = ""
        #: 设置窗运行期换装：main 注册完整 _switch_costume 流程（隐藏画面/重裁/稳定性回滚）
        self._costume_switch_callback: Callable[[str], None] | None = None

        self._main_thread_id = threading.get_ident()
        self._stop = threading.Event()
        self._started = False
        self._consumer_task: Any = None
        #: welcome 哨兵去重（重连风暴护栏，见 `_watch_welcome` 的说明）。
        self._welcome_pending = False
        #: 渲染器里当前装着的模型（幂等判断用；换模型后要清）。
        self._loaded_model_path = ""
        # ---- D-049：fit（裁窗）期间禁止 host 的 pet.view 改画布 ----
        # 并集扫描要 3–7 s；这期间若 `set_view` 把画布从 base_canvas 改回用户比例，
        # 扫描量到的 bbox 与 canvas 不同源 → 窗口只显示模型 1/4（D-049 真机 bug）。
        self.fit_in_progress = False
        self._deferred_view: ViewParams | None = None
        #: 最近一次真正应用过的 pet.view（D-049：fit 结束后用来确认 host 期望的比例）
        self._last_view: ViewParams | None = None
        #: 统计：fit 期间被门闩暂存的 pet.view 条数（自证/日志可查）
        self.views_deferred = 0

        # 统计（自证与 soak 都看这些）
        self.received = 0
        self.dispatched = 0
        self.send_failures = 0
        self.dispatch_errors = 0
        self.lip_frames = 0
        self.lip_accepted = 0
        self.lip_dropped_late = 0
        self.lip_reanchored = 0
        self.lip_dropped_no_at = 0
        self.lip_zeroed = 0
        self.ready_sent = 0
        self.welcomes = 0

        # 口型时基（只在主线程读写）
        self._lip_ref_at: float | None = None
        self._lip_ref_wall = 0.0
        self._lip_consecutive_drops = 0
        self._lip_level = 0.0
        self._lip_form = 0.0
        self._lip_last_apply = 0.0

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """启后台 loop：跑总线、跑消费者、跑 welcome 边沿检测。**可在任意线程调用。**"""
        if self._started:
            return
        self.loop.start()
        self.loop.spawn(self._run_client())
        self.loop.spawn(self._consume_inbox())
        self.loop.spawn(self._watch_welcome())
        self._started = True
        log.info("bridge started (loop=%s)", self.loop.name)

    def shutdown(self, reason: str = "bridge shutdown") -> None:
        """主线程调用；不抛异常（退出路径要绝对干净）。"""
        self._stop.set()
        self.mailbox.close()
        # 关连接要有界地等：直接 spawn 再立刻 stop 会让协程「never awaited」（Python 会警告）。
        try:
            self.loop.submit(self.client.close()).result(0.5)
        except Exception:                                  # noqa: BLE001
            log.debug("client close failed/degraded", exc_info=True)
        try:
            self.loop.stop()
        except Exception:                                  # noqa: BLE001
            log.debug("loop stop failed", exc_info=True)
        log.info("bridge stopped (%s) received=%d dispatched=%d dropped_lip=%d reanchored=%d "
                 "no_at=%d zeroed=%d frames=%d ready=%d",
                 reason, self.received, self.dispatched, self.lip_dropped_late,
                 self.lip_reanchored, self.lip_dropped_no_at, self.lip_zeroed,
                 self.lip_frames, self.ready_sent)

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    # ------------------------------------------------------------------ #
    # 后台协程（只准 Mailbox.put / 发消息，不做渲染）
    # ------------------------------------------------------------------ #
    async def _run_client(self) -> None:
        try:
            await self.client.run()
        except Exception:                                  # noqa: BLE001
            log.exception("bus client crashed")

    async def _consume_inbox(self) -> None:
        """总线读到的消息 → Mailbox（唯一的跨线程通道）。"""
        while not self._stop.is_set():
            try:
                env = await self.client.inbox.get()
            except Exception:                              # noqa: BLE001
                log.debug("inbox get failed", exc_info=True)
                await _sleep(0.05)
                continue
            self.mailbox.put(env)

    async def _watch_welcome(self) -> None:
        """``BusClient`` 收到 welcome 只置 ``connected``，不回调 —— 这里做边沿检测。

        契约 §2.7 要求「每次 welcome 之后无条件重发 pet.ready」，所以每检测到
        一次「未连接 → 已连接」的跳变，就投一个 `_Welcome` 哨兵给主线程。

        **重连风暴护栏**（D-008 的问询）：哨兵有 ``_welcome_pending`` 去重 ——
        主线程没来得及消费时，最多只留一个待处理哨兵。因此连续 N 次重连**不会**
        在主线程排队出 N 条 ready（ready 是幂等的状态快照，多一条无益、还会刷屏）。
        """
        was_connected = False
        while not self._stop.is_set():
            try:
                connected = bool(self.client.connected.is_set())
            except Exception:                              # noqa: BLE001
                connected = False
            if connected and not was_connected:
                self._signal_welcome()
            was_connected = connected
            await _sleep(WELCOME_POLL_S)

    def _signal_welcome(self) -> bool:
        """投递一个 welcome 哨兵；已有待处理哨兵则忽略。返回是否真的投递。"""
        if self._welcome_pending:
            return False
        self._welcome_pending = True
        return self.mailbox.put(_Welcome())

    async def _do_send(self, env: Envelope) -> None:
        try:
            ok = await self.client.send(env)
        except Exception:                                  # noqa: BLE001
            log.debug("send raised", exc_info=True)
            ok = False
        if not ok:
            self.send_failures += 1
            log.warning("send failed: %s", env.type)

    def _send(self, env: Envelope) -> None:
        """主线程调用：发出去，**不等结果**。"""
        problems = contracts.validate(env)
        if problems:                                       # 生产端错了要修（contracts.md §4）
            log.warning("outbound %s 不合规: %s", env.type, problems)
        try:
            self.loop.spawn(self._do_send(env))
        except RuntimeError:
            self.send_failures += 1
            log.warning("loop 未运行，丢弃出站消息: %s", env.type)

    # ------------------------------------------------------------------ #
    # 运行时换装（用户 2026-11-27 需求）：右键菜单选服装 → 重载模型/清单/执行器 → pet.ready
    # ------------------------------------------------------------------ #
    def _build_executor(self, manifest: ModelManifest | None) -> ActExecutor:
        """按某个清单装执行器（**构造时 + 换装后重建共用**，保证动作/表情表跟随新清单）。"""
        return ActExecutor(
            self.renderer,
            motion_names=list(manifest.motion_names) if manifest else (),
            expression_names=list(manifest.expression_names) if manifest else (),
            character=manifest.character if manifest else "",
            default_expression=_default_expression(manifest),
            idle_expression=_idle_expression_from_config(),
            hold_max_ms=_hold_max_ms_from_config(),
            schedule=self._act_schedule,
            clock=self._clock,
        )

    def set_costume_switch_callback(self, callback: Callable[[str], None] | None) -> None:
        """main 注册完整换装流程（含隐藏画面/重裁窗/稳定性回滚）。

        设置窗保存只写 config，不能只 reload 渲染器；必须回调 main 的
        ``_switch_costume``，否则换装后不重裁窗，会出现一角贴图/花屏。
        """
        self._costume_switch_callback = callback

    def switch_costume(
        self,
        costume: str,
        models_dir: str = "",
        *,
        persist: bool = True,
    ) -> tuple[bool, str]:
        """运行时换装（**主线程调用**）：load_manifest → load_model → 重建执行器 → 常态表情 → pet.ready。

        失败语义：**保留当前模型、不崩**——清单读不出直接返回 False；
        渲染器加载新模型失败则尽力回滚旧模型（回滚也失败才发 fatal pet.error）。
        成功后 `pet.ready` 重发让 host 按新 `motion_groups` 重同步动作词表（D-043/配对语义不变）。
        返回 ``(ok, 错误说明)``，不抛异常。
        """
        if threading.get_ident() != self._main_thread_id:
            raise RuntimeError("PetBridge.switch_costume() 必须在主线程调用")
        costume = str(costume or "").strip()
        models_dir = str(models_dir or self.models_dir or "")
        if models_dir:
            self.models_dir = models_dir
        old_manifest = self.manifest
        if not costume:
            return False, "服装名为空"
        if not models_dir:
            return False, "没有 models_dir（无法扫描服装）"
        if old_manifest is not None and costume == old_manifest.costume:
            log.info("换装：已经是当前服装 %r，跳过", costume)
            return True, ""
        character = self.character or (old_manifest.character if old_manifest else "")
        if not character:
            return False, "没有 character（无法定位服装目录）"

        # 1) 清单：读不出就保持现状（菜单项可能是坏目录）
        try:
            new_manifest = load_manifest(character, costume, models_dir)
        except Exception as exc:                       # noqa: BLE001
            message = f"服装清单读取失败：{type(exc).__name__}: {exc}"
            log.error("换装失败（保留当前模型 %r）：%s",
                      old_manifest.costume if old_manifest else "-", message)
            self._send(contracts.pet_error("costume_switch_failed", message, fatal=False))
            return False, message

        # 2) 旧执行器在飞定时器先作废（否则换模型瞬间旧回调可能写参数/表情）
        try:
            self.executor.reset("换装前收尾")
        except Exception:                              # noqa: BLE001
            log.debug("换装前 executor.reset 失败", exc_info=True)

        # 3) 加载新模型；失败则回滚旧模型
        load_error = ""
        try:
            result = self.renderer.load_model(
                new_manifest.model_path,
                character=new_manifest.character,
                costume=new_manifest.costume,
            )
            if not result.ok:
                load_error = result.error or f"无法加载模型：{new_manifest.model_path}"
        except Exception as exc:                       # noqa: BLE001
            result = None
            load_error = f"{type(exc).__name__}: {exc}"
        if result is None or not result.ok:
            log.error("换装：新模型加载失败（保留旧模型 %r）：%s",
                      old_manifest.costume if old_manifest else "-", load_error)
            restored = self._restore_model(old_manifest, reason="新模型加载失败")
            if old_manifest is None:
                self._loaded_model_path = ""
            self._send(contracts.pet_error(
                "costume_switch_failed", load_error, fatal=not restored))
            return False, load_error

        # 4) 成功：清单/执行器/常态表情/ready（+ 持久化）
        old_costume = old_manifest.costume if old_manifest else "-"
        # task-43：**模型换成了新的、但后处理炸了**（执行器/常态表情）不许留「半换装」状态 ——
        # 以前这里直接抛出去，内存里 manifest=旧、渲染器=新，用户看到的和 pet.ready/菜单全对不上。
        # 现在清单回滚旧服装 + 模型尽量切回旧模型，再把失败如实返回（main 恢复画面/气泡）。
        try:
            self.manifest = new_manifest
            self._loaded_model_path = result.model_path or new_manifest.model_path
            self.executor = self._build_executor(new_manifest)
        except Exception as exc:                       # noqa: BLE001
            load_error = f"换装后处理失败：{type(exc).__name__}: {exc}"
            log.exception("换装：新模型已加载但后处理失败 → 回滚旧服装 %r", old_costume)
            self.manifest = old_manifest
            try:
                self.executor = self._build_executor(old_manifest) if old_manifest else self.executor
            except Exception:                          # noqa: BLE001
                log.exception("换装失败后重建旧执行器也失败（保留原执行器）")
            restored = self._restore_model(old_manifest, reason="后处理失败")
            self._send(contracts.pet_error(
                "costume_switch_failed", load_error, fatal=not restored))
            return False, load_error
        try:
            self.executor.apply_idle_expression()      # 用户要求：换装后常态表情仍是 smile01 持久
        except Exception:                              # noqa: BLE001
            log.debug("换装后应用常态表情失败（不影响换装本身）", exc_info=True)

        ready_ok = self._send_ready("costume")
        persisted = self._persist_costume(costume) if persist else False
        log.info("换装完成：%r → %r（motions=%d expressions=%d groups=%d），pet.ready=%s，持久化=%s",
                 old_costume, costume, len(new_manifest.motion_names),
                 len(new_manifest.expression_names), len(new_manifest.motion_groups),
                 "sent" if ready_ok else "FAILED", "config" if persisted else "-")
        return True, ""

    def _restore_model(self, manifest, *, reason: str = "") -> bool:
        """换装失败/半途失败时把渲染器切回 ``manifest`` 的旧模型（尽力而为，不抛）。

        返回是否成功切回；``manifest is None``（本来就没有旧模型）→ False 且清空记录路径。
        """
        if manifest is None:
            self._loaded_model_path = ""
            return False
        try:
            back = self.renderer.load_model(
                manifest.model_path,
                character=manifest.character,
                costume=manifest.costume,
            )
        except Exception:                              # noqa: BLE001
            log.exception("换装失败后回滚原模型也失败（%s）", reason or "-")
            return False
        if not bool(back.ok):
            log.error("换装失败后回滚原模型也失败（%s）：%s", reason or "-", back.error)
            return False
        self._loaded_model_path = back.model_path or manifest.model_path
        log.info("换装失败 → 已回滚到原模型 %r（%s）", manifest.costume, reason or "-")
        return True

    def _persist_costume(self, costume: str) -> bool:
        """把服装选择写回 ``config.models.active_costume``（下次启动沿用）。

        用 `shared.config.ConfigManager`：它自带**文件锁 + 原子写 + 三方合并**，
        本来就是为 host/pet 双进程并发改配置设计的（pet 侧 `pet.scale`/窗口位置也走它）。
        """
        try:
            from shared.config import ConfigManager

            ConfigManager().set("models.active_costume", str(costume))
            log.info("服装已持久化：models.active_costume=%r（下次启动沿用）", costume)
            return True
        except Exception:                              # noqa: BLE001
            log.exception("持久化 active_costume 失败（本次运行内仍生效）")
            return False

    # ------------------------------------------------------------------ #
    # 主线程：泵
    # ------------------------------------------------------------------ #
    def pump(self, max_items: int = 64) -> int:
        """主线程定时器调用：排空 Mailbox → 调渲染器。返回本次处理条数。"""
        if threading.get_ident() != self._main_thread_id:
            raise RuntimeError("PetBridge.pump() 必须在主线程调用（渲染器不可跨线程）")
        count = 0
        for item in self.mailbox.drain(max_items):
            self.received += 1
            try:
                if isinstance(item, _Welcome):
                    self._welcome_pending = False
                    self.welcomes += 1
                    self._send_ready("welcome")
                else:
                    self._dispatch(item)
                count += 1
            except Exception:                              # noqa: BLE001
                self.dispatch_errors += 1
                log.exception("dispatch failed for %r", getattr(item, "type", item))
        self.dispatched += count
        self._tick_lip()
        return count

    # ------------------------------------------------------------------ #
    # 主线程：消息分派
    # ------------------------------------------------------------------ #
    def _dispatch(self, env: Envelope) -> None:
        mtype = env.type
        payload = env.payload or {}

        if mtype == Msg.PING:
            self._send(contracts.make(Msg.PONG, seq=int(payload.get("seq") or 0)))
        elif mtype == Msg.PET_SHUTDOWN:
            reason = str(payload.get("reason") or "host requested")
            log.info("shutdown requested: %s", reason)
            self._stop.set()
            if self._on_shutdown is not None:
                self._on_shutdown(reason)
        elif mtype == Msg.PET_VIEW:
            view = ViewParams.from_payload(payload)
            if self.fit_in_progress:
                # D-049：裁窗扫描期间只暂存，不碰画布；等 fit 结束后由 main 应用
                self._deferred_view = view
                self.views_deferred += 1
                log.info("fit 期间收到 pet.view（scale=%s）→ 暂存，不改画布（D-049 门闩，第 %d 条）",
                         view.scale, self.views_deferred)
            else:
                self.apply_view(view)
        elif mtype == Msg.PET_ACTION:
            self._handle_action(env)
        elif mtype == Msg.PET_EXPRESSION:
            self._handle_expression(payload)
        elif mtype == Msg.PET_EMOTION:
            self._handle_emotion(env)
        elif mtype == Msg.PET_LIP:
            self._handle_lip(payload)
        elif mtype == Msg.PET_WINDOW_FX:
            self._apply_window_fx(str(payload.get("kind") or ""),
                                  int(payload.get("intensity") or 0))
        elif mtype == Msg.PET_BUBBLE:
            text = str(payload.get("text") or "")
            ttl_ms = int(payload.get("ttl_ms") or 6000)
            mode = str(payload.get("mode") or "replace")
            # 隐私：正文绝不进日志；只记 len(text) + sha256 前 8 位。
            text_len, digest = _text_fingerprint(text)
            if self.bubble is not None:
                self.bubble.show_text(text, ttl_ms, mode)
                log.info("bubble ttl=%dms mode=%s len=%d sha256=%s",
                         ttl_ms, mode, text_len, digest)
            else:
                log.warning("收到 pet.bubble 但没有 bubble sink —— 用户会看不到气泡"
                            "（len=%d sha256=%s）", text_len, digest)
        elif mtype == Msg.PET_PREVIEW:
            self._handle_preview(payload)
        elif mtype == Msg.PET_STATE_QUERY:
            self._send_state()
        elif mtype == Msg.PET_MODEL_SET:
            self._handle_model_set(payload)
        else:
            log.debug("ignored type: %s", mtype)

    # ------------------------------------------------------------------ #
    # D-049：fit（裁窗）期间的 pet.view 门闩
    # ------------------------------------------------------------------ #
    def apply_view(self, view: ViewParams) -> None:
        """主线程应用一条 `pet.view`，并记住它（D-049：fit 结束后确认 host 期望比例）。"""
        self.renderer.set_view(view)
        self._last_view = view
        log.info("view applied: %s", view)

    @property
    def last_view_scale(self) -> float | None:
        """最近一次 host 下发的缩放（没下发过/没带 scale → None）。"""
        view = self._last_view
        if view is None or view.scale is None:
            return None
        try:
            return float(view.scale)
        except (TypeError, ValueError):
            return None

    def begin_fit(self) -> None:
        """进入裁窗扫描：期间到的 `pet.view` 只暂存，**不许**改画布（D-049）。"""
        self.fit_in_progress = True
        self._deferred_view = None
        log.debug("fit 门闩：ON（期间 pet.view 只暂存）")

    def end_fit(self) -> ViewParams | None:
        """退出裁窗扫描，返回期间被暂存的最新的 `pet.view`（没有则 None）。

        调用方（`pet/main.py::_fit_once`）要在**基础 bbox 落定之后**再应用它，
        否则又会把画布改回用户比例、复现 D-049。
        """
        self.fit_in_progress = False
        view = self._deferred_view
        self._deferred_view = None
        log.debug("fit 门闩：OFF（暂存视图 %s）", "有" if view is not None else "无")
        return view

    def _handle_model_set(self, payload: dict[str, Any]) -> None:
        path = str(payload.get("path") or "")
        costume = str(payload.get("costume") or "").strip()
        if costume and not path:
            # 设置窗「换服装」：复用右键菜单完整流程（cover → switch → refit → 稳定性回滚）。
            callback = self._costume_switch_callback
            if callback is None:
                message = "运行期换装回调未注册（设置窗换装不可用）"
                log.error("[settings] %s", message)
                self._send(contracts.pet_error(
                    "costume_switch_failed", message, fatal=False))
                return
            try:
                callback(costume)
            except Exception as exc:                       # noqa: BLE001
                log.exception("[settings] 设置窗换装回调异常：%s", costume)
                self._send(contracts.pet_error(
                    "costume_switch_failed", f"{type(exc).__name__}: {exc}", fatal=False))
            return
        if not path:
            self._send(contracts.pet_error(
                "model_load_failed", "pet.model.set 缺 path 字段", fatal=True))
            return
        result = self.renderer.load_model(
            path,
            character=str(payload.get("character") or ""),
            costume=str(payload.get("costume") or ""),
        )
        if not result.ok:
            message = result.error or f"无法加载模型：{path}"
            log.error("model load failed: %s", message)
            self._send(contracts.pet_error("model_load_failed", message, fatal=True))
            return
        log.info("model loaded: %s (format=%s)", result.model_path, result.model_format)
        self._loaded_model_path = result.model_path or path
        # 换模型后动作词表会变；清单归 main.py 所有，清单没跟着换之前不发 ready（免得报错词表）。
        if self.manifest is not None and self.manifest.model_path == self._loaded_model_path:
            self._send_ready("model.set")
        else:
            log.info("模型已切到 %s，但清单仍指向 %s —— 等上层重新 load_manifest 后再发 ready",
                     self._loaded_model_path, self.manifest.model_path if self.manifest else "-")

    def _handle_action(self, env: Envelope) -> None:
        payload = env.payload or {}
        tag = str(payload.get("tag") or "")
        source = str(payload.get("source") or "chat")
        resolved = find_motion(tag, self._motion_names(), self.character) if tag else None
        # D-039 ②4：动作前先清表情，避免上一轮的表情挂在新动作上（随后同轮的 pet.emotion 会设新表情）。
        # D-006n ⑤（用户 2026-11-19）：host 用 **idle01 收待机**时**不许清表情** ——
        # 否则"动作有附加表情 → 一直保持"会被回 idle 这一步清掉。
        # S4/S2 交界（2026-12-08 真机「回晚上好时眼睛眯得过小」）：判据必须是「动作名是不是
        # idle」，**不能是 source=="system"** —— host 在 SpeakStart 发**表演动作**也带
        # `source="system"`（`host/integrate.py::_sync_on_speak_start`），旧条件会让上一轮
        # 的持久表情（smile01，EYE_OPEN ×0.75）叠在新动作自带的眼开度上：
        # 真机 uziuzi04 末帧 0.65 × 0.75 = 0.4875，hold 再抓到 0.25 冻结 → 细缝。
        # 设计口径（docs/design-motion-expression.md §E.3）是「动作自带的就不叠」，
        # 只有 idle 收待机才保留表情。
        keep_expression = is_idle_motion(resolved or "") or is_idle_motion(tag)
        if keep_expression:
            log.info("动作 %r（source=%s，解析=%r）→ 保留当前表情（idle 不清）",
                     tag, source, resolved or "")
        else:
            self.executor.clear_expression(f"pet.action tag={tag or '-'}")
        # 日志格式是 m0_smoke.py 的断言依赖（grep `action tag='smile'`）；
        # 执行器内部那条也带这个前缀，所以这里不重复打。
        motion, started = self.executor.play_action(tag, source=source)
        if motion and not started:
            log.warning("动作没起来：%s", motion)
        self._send(contracts.make(
            Msg.PET_MOTION_FINISHED,
            trace=env.trace,
            character=self.character,
            tag=tag,
            resolved=motion or "",
        ))

    def _handle_expression(self, payload: dict[str, Any]) -> None:
        name = str(payload.get("name") or "")
        hold_ms = payload.get("hold_ms")
        ok = self.executor.play_expression(
            name, hold_ms=(None if hold_ms is None else int(hold_ms)))
        if not ok:
            log.info("表情没设上：%r（模型只有 %d 个）", name, len(self._expression_names()))

    def _handle_emotion(self, env: Envelope) -> None:
        """情绪 → 动作 + 表情（D-039 ②2/②3）。

        表情从 `expression_tags` 候选表里**只取第一个「可解析且不为 default」的**：
        以前是逐个 `play_expression` 往下盖，最后一个 `default` 直接把表情清掉、再叠加 5s 自动恢复，
        所以用户「永远看不见表情」。现在选定一个、持久保持，并把跳过项写日志。
        """
        payload = env.payload or {}
        intensity = int(payload.get("intensity") or 60)
        expression_tags = [str(tag) for tag in (payload.get("expression_tags") or [])]
        motion_tags = [str(tag) for tag in (payload.get("motion_tags") or [])]

        self.executor.clear_expression("pet.emotion")
        chosen = ""
        skipped: list[str] = []
        for tag in expression_tags:
            resolved = find_expression(tag, self._expression_names())
            if resolved is None or resolved == self.executor.default_expression:
                skipped.append(tag)
                continue
            chosen = resolved
            break
        log.info("emotion -> expression 选定 %r（候选 %s，跳过 %s）",
                 chosen or "（无）", expression_tags, skipped or "[]")

        for tag in motion_tags:                        # 一轮最多一个动作（TASKS 验收 #2）
            motion, started = self.executor.play_action(tag, source="emotion")
            if motion and started:
                break
        if chosen:
            self.executor.play_expression(chosen)      # hold_ms=None → 持久
        fx = str(payload.get("window_fx") or "")
        if fx:
            self._apply_window_fx(fx, intensity)
        log.info("emotion intensity=%s motions=%s exprs=%s fx=%s", intensity,
                 motion_tags, expression_tags, fx or "-")

    def _handle_preview(self, payload: dict[str, Any]) -> None:
        kind = str(payload.get("kind") or "")
        tag = str(payload.get("tag") or "")
        if kind == "motion":
            motion, started = self.executor.play_action(tag, source="preview")
            if not motion or not started:
                log.info("preview 动作失败：%r", tag)
            return
        if not self.executor.play_expression(tag):
            log.info("preview 表情失败：%r", tag)

    def _apply_window_fx(self, kind: str, intensity: int) -> None:
        if not kind:
            return
        if self.window_fx is None:
            log.warning("window_fx %s@%s 没有 sink —— 这会漏掉整窗动效", kind, intensity)
            return
        self.window_fx.apply(kind, intensity)

    def _send_state(self) -> None:
        state = self.renderer.state()
        self._send(contracts.make(
            Msg.PET_STATE,
            character=self.character,
            motion=state.motion,
            expression=state.expression,
            fps=float(state.fps),
            draw_ms=float(state.draw_ms),
        ))

    # ------------------------------------------------------------------ #
    # 口型：按 at 排程 + 丢迟到帧 + 静音归零（契约 §2.5）
    # ------------------------------------------------------------------ #
    def _handle_lip(self, payload: dict[str, Any]) -> None:
        self.lip_frames += 1
        level = float(payload.get("level") or 0.0)
        form = float(payload.get("form") or 0.0)
        at_raw = payload.get("at")

        if at_raw is None:
            # 兼容 M0：没有时基就「收到即应用」（这类帧无法排程，单独计数，D-013 要求可区分）
            self.lip_dropped_no_at += 1
            self._lip_consecutive_drops = 0
            self._apply_lip(level, form)
            return

        now = self._clock()
        at = float(at_raw)
        if self._lip_ref_at is not None:
            expected = self._lip_ref_at + (now - self._lip_ref_wall)
            # ---- D-013 修法 ①：三条任一成立即视为新句 → 清空基准重锚 ----
            new_sentence = (
                at < self._lip_ref_at - LIP_NEW_SENTENCE_BACK_S    # 明显倒退
                or (at <= 0.0 and self._lip_ref_at > 0.0)          # 新句从 0 起（死锁主因）
                or at > expected + LIP_JUMP_AHEAD_S                # 超前太多 → 基准冻结了
            )
            if new_sentence:
                self.lip_reanchored += 1
                self._lip_consecutive_drops = 0
                log.info("lip 重锚（新句/跳变）: at=%.3f ref=%.3f expected=%.3f",
                         at, self._lip_ref_at, expected)
            elif at < expected - LIP_DROP_LATE_S:
                # ---- D-013 修法 ②：连续丢满 10 帧后，**下一帧**强制重锚接受 ----
                if self._lip_consecutive_drops >= LIP_MAX_CONSECUTIVE_DROPS:
                    self.lip_reanchored += 1
                    self._lip_consecutive_drops = 0
                    log.warning(
                        "lip 已连续丢 %d 帧，强制重锚接受当前帧（at=%.3f expected=%.3f）",
                        LIP_MAX_CONSECUTIVE_DROPS, at, expected)
                else:
                    self.lip_dropped_late += 1
                    self._lip_consecutive_drops += 1
                    return
        self._lip_ref_at = at
        self._lip_ref_wall = now
        self._lip_consecutive_drops = 0
        self._apply_lip(level, form)

    def _apply_lip(self, level: float, form: float) -> None:
        self.lip_accepted += 1
        self._lip_level = level
        self._lip_form = form
        self._lip_last_apply = self._clock()
        self.renderer.set_lip(level, form)

    def _tick_lip(self) -> None:
        """静音 180 ms 后归零（移植件自己也有这条；这里再兜一次，保证协议责任在 bridge）。"""
        if not self._lip_last_apply:
            return
        if not (self._lip_level or self._lip_form):
            return
        if (self._clock() - self._lip_last_apply) <= LIP_ZERO_AFTER_S:
            return
        self._lip_level = 0.0
        self._lip_form = 0.0
        self._lip_last_apply = 0.0
        self.lip_zeroed += 1
        self.renderer.set_lip(0.0, 0.0)

    # ------------------------------------------------------------------ #
    # 主线程：命中上报（窗口回调打进来）
    # ------------------------------------------------------------------ #
    def request_hit(self, x: float, y: float, button: str = "left", *,
                    react: bool = True) -> str:
        """窗口点击 → 上报 ``pet.hit`` +（可选）本地播点击反应。返回**原始命中区名**（可能为空）。

        历史沿革：
        * D-050 ①-3：以前这里静默 return，菜单「打开聊天窗」失效时完全查不到原因；
        * D-051：``react=False`` = **合成点击**专用（只发 `pet.hit`，不触发本地反应）；
        * **D-059（R3）：alpha 命中即算点击** —— `hit_area_name_at()` 返回空**不再丢弃**：
          - `pet.hit.area`：拿到命中区名就填原名；拿不到填 **7 区 region 名**（host 不消费
            area，只做日志/双击判定；这是契约 v3 前的兼容填充）；
          - `react=True` 时本地反应照播（`executor.on_click` 收到**原始** area，可能为空；
            region 归一化会按原版回退 body 盒，不会崩）。
        """
        if threading.get_ident() != self._main_thread_id:
            raise RuntimeError("PetBridge.request_hit() 必须在主线程调用")
        hit_area = str(self.renderer.hit_test(x, y) or "")
        payload_area = hit_area
        if not payload_area:
            # R3：命中区名拿不到 → 用 7 区 region 名兜底（原版这里照样会播动作，不能丢弃点击）
            region_fn = getattr(self.executor, "click_region_name", None)
            try:
                payload_area = str(region_fn(float(x), float(y), "") or "") \
                    if callable(region_fn) else ""
            except Exception:                          # noqa: BLE001
                payload_area = ""
            if payload_area:
                log.debug("pet.hit 命中区名为空 → area 用 region 名 %r 兜底 (%.0f, %.0f)",
                          payload_area, float(x), float(y))
            else:
                log.debug("pet.hit 命中区名与 region 都拿不到 → area 上报空串 (%.0f, %.0f)",
                          float(x), float(y))
        self._send(contracts.make(
            Msg.PET_HIT,
            character=self.character,
            area=payload_area,
            x=float(x),
            y=float(y),
            button=str(button or "left"),
        ))
        if react:
            try:
                self.executor.on_click(x, y, hit_area)
            except Exception:                            # noqa: BLE001
                log.exception("点击分桶失败")
        else:
            # 合成点击：零视觉副作用（不清表情、不重播 idle、不动渲染器）
            log.debug("pet.hit 已发送（合成点击，不触发本地反应）：area=%r (%.0f, %.0f)",
                      payload_area, float(x), float(y))
        return hit_area

    def react_hit(self, x: float, y: float, area: str = "") -> None:
        """D-056：**延迟**播本地点击反应（单击确认后由窗口层调用）。

        为什么拆出来：双击 = 两次真实点击，以前 `request_hit` 每击立刻播一次本地反应，
        第二击再续 5s → 用户看到「双击面部就变生气脸卡住」。现在窗口层先
        `request_hit(react=False)` **立即发 pet.hit**（host 双击判定不变），再延迟 ~280ms
        调本方法；双击会取消这一拍，于是双击**零视觉副作用**。

        **D-059（R3）**：``area`` 为空不再跳过（原版点击 area_name 允许为空，region 会回退
        body 盒）；只有渲染器/执行器异常才记日志。

        线程纪律与 `request_hit` 相同：只允许在主线程调用。
        """
        if threading.get_ident() != self._main_thread_id:
            raise RuntimeError("PetBridge.react_hit() 必须在主线程调用")
        hit_area = str(area or "")
        if not hit_area:
            try:
                hit_area = str(self.renderer.hit_test(float(x), float(y)) or "")
            except Exception:                          # noqa: BLE001
                hit_area = ""
        try:
            self.executor.on_click(float(x), float(y), hit_area)
        except Exception:                              # noqa: BLE001
            log.exception("点击分桶失败")

    # ------------------------------------------------------------------ #
    # 主线程：右键菜单显式命令（契约 v3 `pet.menu`；D-060）
    # ------------------------------------------------------------------ #
    def send_menu(self, action: str) -> bool:
        """右键菜单 → 发一条 `pet.menu{action}`（**主线程**；不做合成 hit、无视觉反应）。

        ``action`` 由 `contracts.PET_MENU_ACTIONS` 限定（``open_chat`` / ``open_memory``）。
        返回 True = 已交给总线发送；False = 构造/发送失败 —— 调用方（`window._handle_menu_choice`）
        据此回退旧路径（如 `open_chat` 的「两次合成 pet.hit」一版兼容）。

        说明：``_send()`` 自己会 `contracts.validate()` 并在 loop 未运行时记 warning（不抛），
        所以这里只把 **构造失败/发送抛异常** 当失败。
        """
        if threading.get_ident() != self._main_thread_id:
            raise RuntimeError("PetBridge.send_menu() 必须在主线程调用")
        try:
            env = contracts.pet_menu(str(action or ""))
        except Exception:                              # noqa: BLE001
            log.exception("构造 pet.menu 失败（action=%r）", action)
            return False
        try:
            self._send(env)
        except Exception:                              # noqa: BLE001
            log.exception("发送 pet.menu 失败（action=%r）", action)
            return False
        log.info("pet.menu 已发送：action=%r", env.payload.get("action"))
        return True

    # ------------------------------------------------------------------ #
    # 内部小工具
    # ------------------------------------------------------------------ #
    @property
    def character(self) -> str:
        return self.manifest.character if self.manifest is not None else ""

    def _motion_names(self) -> list[str]:
        return list(self.manifest.motion_names) if self.manifest is not None else []

    def _expression_names(self) -> list[str]:
        return list(self.manifest.expression_names) if self.manifest is not None else []

    def _send_ready(self, reason: str) -> bool:
        if self.manifest is None:
            log.warning("收到 welcome(%s) 但还没有模型清单，暂时发不了 pet.ready", reason)
            return False
        # 先真把模型加载进渲染器，再报 ready —— 否则 host 会以为一个空窗口已经「就绪」。
        if not self._ensure_model_loaded():
            return False
        env = contracts.pet_ready(**self.manifest.ready_payload())
        self._send(env)
        self.ready_sent += 1
        groups = self.manifest.motion_groups
        log.info("pet.ready sent (%s) motions=%d groups=%d expressions=%d",
                 reason, len(self.manifest.motion_names), len(groups),
                 len(self.manifest.expression_names))
        return True

    def _ensure_model_loaded(self) -> bool:
        """确保渲染器里装的就是 manifest 描述的那个模型（幂等）。

        首次（以及每次重连）都走这里；失败按 D-001 ③ 上报
        ``pet.error{model_load_failed, fatal:true}``，**不静默**。
        """
        if self.manifest is None:
            return False
        if self._loaded_model_path and self._loaded_model_path == self.manifest.model_path:
            return True
        result = self.renderer.load_model(
            self.manifest.model_path,
            character=self.manifest.character,
            costume=self.manifest.costume,
        )
        if not result.ok:
            message = result.error or f"无法加载模型：{self.manifest.model_path}"
            log.error("model load failed: %s", message)
            self._send(contracts.pet_error("model_load_failed", message, fatal=True))
            return False
        self._loaded_model_path = result.model_path or self.manifest.model_path
        log.info("model loaded into renderer: %s (format=%s)",
                 self._loaded_model_path, result.model_format)
        # D-039 ②1：模型就绪即应用「常态表情」（pet.idle_expression，默认 smile02）并持久
        try:
            self.executor.apply_idle_expression()
        except Exception:                              # noqa: BLE001
            log.debug("应用常态表情失败", exc_info=True)
        return True


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
