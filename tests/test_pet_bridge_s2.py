"""S2 总线接线的自证（**不需要 Qt、不需要真总线**）。

覆盖 D-005 的两条硬要求 + 契约的四条硬语义（协议版本随 `shared/contracts.PROTOCOL_VERSION`
走；**契约 v3 只新增 `pet.menu`，这四条语义不变**，D-059 起断言不再硬编码 v2）：

| 用例 | 证明什么 |
|---|---|
| `test_mailbox_order_1000` | ① 1000 条消息跨线程顺序不乱 |
| `test_renderer_single_thread` | ② 渲染器调用全部发生在同一线程（与后台 loop 线程不同） |
| `test_welcome_resend_ready` | §2.7 每次 welcome 都重发 `pet.ready`，且带 `motion_groups` |
| `test_lip_at_scheduling` | §2.5 按 `at` 排程 / 落后 >120 ms 丢帧 / 缺 `at` 立即应用 / 静音 180 ms 归零 |
| `test_action_finished_trace` | §1 `pet.motion.finished` 原样回填 `trace` |
| `test_model_load_failed_reports_error` | D-001 ③ 加载失败必须 `pet.error{fatal:true}`，不静默 |
| `test_all_outbound_valid` | 所有出站消息过 `contracts.validate()` |

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_pet_bridge_s2.py
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import sys
import threading
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pet.bridge import PetBridge                             # noqa: E402
from pet.modelinfo import load_manifest                      # noqa: E402
from pet.render.stub import StubRenderer                     # noqa: E402
from shared import contracts                                 # noqa: E402
from shared.contracts import Envelope, Msg                   # noqa: E402
from shared.loopbridge import AsyncLoopThread                # noqa: E402

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


# --------------------------------------------------------------------------- #
# 测试替身
# --------------------------------------------------------------------------- #
class FakeInbox:
    """替代 `BusClient.inbox`（真实现会把 pet.lip 合并成最新值；这里保持原样顺序）。"""

    def __init__(self) -> None:
        self._q: asyncio.Queue[Envelope] = asyncio.Queue()

    async def get(self) -> Envelope:
        return await self._q.get()

    def put(self, env: Envelope) -> None:
        self._q.put_nowait(env)


class FakeClient:
    def __init__(self) -> None:
        self.inbox = FakeInbox()
        self.connected = asyncio.Event()
        self.sent: list[Envelope] = []
        self.closed = False

    async def run(self) -> None:
        return

    async def send(self, env: Envelope) -> bool:
        self.sent.append(env)
        return True

    async def close(self) -> None:
        self.closed = True


class SyncLoop:
    """没有真事件循环时的循环替身：`spawn` 同步把协程跑完，断言才能立刻看到结果。"""

    name = "sync-loop"

    def __init__(self) -> None:
        self.spawned = 0

    def start(self) -> None:
        return

    def spawn(self, coro) -> None:
        self.spawned += 1
        asyncio.run(coro)

    def submit(self, coro):
        self.spawned += 1
        future: concurrent.futures.Future = concurrent.futures.Future()
        try:
            future.set_result(asyncio.run(coro))
        except BaseException as exc:                        # noqa: BLE001
            future.set_exception(exc)
        return future

    def stop(self) -> None:
        return


def _models_dir() -> str:
    """模型目录以 config.json 为准（打包后默认 models_patched，不再硬编码 resources/models）。"""
    cfg_path = APP_ROOT / "config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            value = (cfg.get("models") or {}).get("models_dir")
            if value:
                return str(value)
        except Exception:                                   # noqa: BLE001
            pass
    return "resources/models_patched"


def _manifest():
    return load_manifest("mashiro", "casual-2023", _models_dir())


def _bridge(**kwargs) -> tuple[PetBridge, FakeClient, StubRenderer, SyncLoop]:
    client = FakeClient()
    renderer = kwargs.pop("renderer", None) or StubRenderer()
    loop = SyncLoop()
    bridge = PetBridge(
        client=client,
        renderer=renderer,
        loop=loop,
        manifest=kwargs.pop("manifest", _manifest()),
        # 测试里不排真的 9 s/3.2 s 定时器：执行器的时序另有 test_act_s2.py 用假时钟确定性验证。
        act_schedule=kwargs.pop("act_schedule", lambda delay_ms, fn: None),
        **kwargs,
    )
    return bridge, client, renderer, loop


class FakeBubble:
    def __init__(self) -> None:
        self.shown: list[tuple[str, int, str]] = []

    def show_text(self, text: str, ttl_ms: int, mode: str) -> None:
        self.shown.append((text, int(ttl_ms), str(mode)))


class FakeWindowFx:
    def __init__(self) -> None:
        self.applied: list[tuple[str, int]] = []

    def apply(self, kind: str, intensity: int) -> None:
        self.applied.append((str(kind), int(intensity)))


# --------------------------------------------------------------------------- #
# D-005 ① 顺序
# --------------------------------------------------------------------------- #
def test_mailbox_order_1000() -> None:
    bridge, client, renderer, _loop = _bridge()
    total = 1000

    def producer() -> None:
        for i in range(total):
            bridge.mailbox.put(contracts.pet_view(scale=1.0 + i))

    thread = threading.Thread(target=producer, name="producer")
    thread.start()
    thread.join()

    pumped = 0
    for _ in range(200):
        pumped += bridge.pump()
        if bridge.received >= total:
            break
    check("1000 条全部收到", bridge.received, total)
    check("mailbox 没丢包", bridge.mailbox.dropped, 0)
    check("pump 全部分派", pumped, total)
    check("dispatch 无异常", bridge.dispatch_errors, 0)
    scales = [call.args[0].scale for call in renderer.calls_named("set_view")]
    check("调用次数", len(scales), total)
    check("顺序不乱", scales, [float(1.0 + i) for i in range(total)])


# --------------------------------------------------------------------------- #
# D-005 ② 线程纪律
# --------------------------------------------------------------------------- #
def test_renderer_single_thread() -> None:
    client = FakeClient()
    renderer = StubRenderer()
    loop = AsyncLoopThread(name="test-bus")
    bridge = PetBridge(client=client, renderer=renderer, loop=loop, manifest=_manifest())
    bridge.start()
    loop_thread_id = None
    try:
        loop_thread_id = threading.get_ident()

        async def _produce() -> None:
            nonlocal loop_thread_id
            loop_thread_id = threading.get_ident()
            for i in range(200):
                bridge.mailbox.put(contracts.pet_view(scale=1.0 + i))
                if i % 20 == 0:
                    await asyncio.sleep(0)
                await asyncio.sleep(0)

        future = loop.submit(_produce())
        future.result(timeout=10)

        main_thread_id = threading.get_ident()
        deadline = time.monotonic() + 10.0
        while bridge.received < 200 and time.monotonic() < deadline:
            bridge.pump()
            time.sleep(0.001)
    finally:
        bridge.shutdown("test")

    check("200 条全部收到", bridge.received, 200)
    check_true("loop 线程 != 主线程", loop_thread_id is not None and loop_thread_id != main_thread_id)
    check("渲染器只被一个线程碰过", len(renderer.call_threads()), 1)
    check("碰渲染器的就是主线程", renderer.call_threads(), {main_thread_id})
    names = {call.thread_name for call in renderer.calls}
    check_true(f"调用都在主线程（实际线程名 {names}）", "MainThread" in names)


# --------------------------------------------------------------------------- #
# §2.7 每次 welcome 都重发 pet.ready
# --------------------------------------------------------------------------- #
def test_welcome_resend_ready() -> None:
    client = FakeClient()
    renderer = StubRenderer()
    loop = AsyncLoopThread(name="test-bus")
    bridge = PetBridge(client=client, renderer=renderer, loop=loop, manifest=_manifest())
    bridge.start()

    async def _connect() -> None:
        client.connected.set()

    async def _disconnect() -> None:
        client.connected.clear()

    def _pump_until(predicate, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            bridge.pump()
            if predicate():
                return True
            time.sleep(0.005)
        return False

    try:
        loop.submit(_connect()).result(timeout=5)
        ok = _pump_until(lambda: bridge.ready_sent >= 1)
        check_true("第一次 welcome 后发了 ready", ok)

        loop.submit(_disconnect()).result(timeout=5)
        _pump_until(lambda: not client.connected.is_set(), timeout=1.0)
        time.sleep(0.1)                                     # 让边沿检测看到断开
        bridge.pump()

        loop.submit(_connect()).result(timeout=5)            # 重连
        ok2 = _pump_until(lambda: bridge.ready_sent >= 2)
        check_true("重连后又发了一次 ready", ok2)
        check("welcome 计数", bridge.welcomes, 2)
    finally:
        bridge.shutdown("test")

    readies = [env for env in client.sent if env.type == Msg.PET_READY]
    check("两次都是 pet.ready", len(readies), 2)
    for env in readies:
        check(f"ready validate ({env.payload.get('character')})", contracts.validate(env), [])
        groups = env.payload.get("motion_groups") or {}
        check_true("ready 带非空 motion_groups", bool(groups))
        check_true("smile 组存在", "smile" in groups)
        check_true("ready 版本号与契约一致", env.v == contracts.PROTOCOL_VERSION)


# --------------------------------------------------------------------------- #
# §2.5 口型排程
# --------------------------------------------------------------------------- #
def test_lip_at_scheduling() -> None:
    fake_now = [100.0]
    bridge, client, renderer, _loop = _bridge(clock=lambda: fake_now[0])

    def feed(level: float, form: float, **payload) -> None:
        bridge.mailbox.put(contracts.pet_lip("mashiro", level, form, **payload))
        bridge.pump()

    def drawn() -> list[tuple[float, float]]:
        return list(renderer.lip_history)

    # ① 首帧（at=0）生效
    feed(0.5, 0.0, at=0.0)
    check("首帧生效", len(drawn()), 1)
    check("首帧值", drawn()[-1], (0.5, 0.0))

    # ② 时钟走了 0.5 s，却收到 at=0.05 的帧 → 落后 0.45 s > 120 ms，丢；
    #    丢完这一帧后「最后一次应用」已经过去 0.5 s > 180 ms，所以同一轮 pump 会补一次归零。
    fake_now[0] += 0.5
    feed(0.9, 0.2, at=0.05)
    check("迟到帧被丢", bridge.lip_dropped_late, 1)
    check("迟到帧的值没进渲染器", (0.9, 0.2) not in drawn(), True)
    check("静音超 180 ms → 归零", drawn()[-1], (0.0, 0.0))
    check("归零累计 1 次", bridge.lip_zeroed, 1)

    # ③ 下一帧 at 追上真实播放位置（0.55 ≈ 0.5 + 0.05）→ 生效
    fake_now[0] += 0.05
    feed(0.7, -0.3, at=0.55)
    check("按时到达的帧生效", drawn()[-1], (0.7, -0.3))
    check("迟到计数没变", bridge.lip_dropped_late, 1)

    # ④ 再静音 250 ms（没有新帧）→ 第二次归零，且不重复刷
    fake_now[0] += 0.25
    bridge.pump()
    check("第二次归零", bridge.lip_zeroed, 2)
    check("归零值", drawn()[-1], (0.0, 0.0))
    bridge.pump()
    check("归零不重复刷", bridge.lip_zeroed, 2)

    # ⑤ 缺 at 时按「收到即应用」（兼容 M0）
    before = len(drawn())
    bridge.mailbox.put(contracts.pet_lip("mashiro", 0.4, 0.1))
    bridge.pump()
    check("缺 at 立即应用", len(drawn()), before + 1)
    check("缺 at 的值", drawn()[-1], (0.4, 0.1))

    # ⑥ 新句子（at 往回跳 > 0.25 s）不能被当成迟到帧丢掉
    fake_now[0] += 1.0
    dropped_before = bridge.lip_dropped_late
    feed(0.6, 0.0, at=0.0)
    check("新句子不被丢", bridge.lip_dropped_late, dropped_before)
    check("新句子生效", drawn()[-1], (0.6, 0.0))


# --------------------------------------------------------------------------- #
# 动作回执 + trace 回填
# --------------------------------------------------------------------------- #
def test_action_finished_trace() -> None:
    bridge, client, renderer, _loop = _bridge()
    env = contracts.pet_action("mashiro", "[smile]", source="chat")
    env.trace = "9f3a1c07"
    bridge.mailbox.put(env)
    bridge.pump()

    motions = renderer.calls_named("start_motion")
    check("启动了动作", len(motions), 1)
    resolved = motions[0].args[0]
    check_true(f"解析成 smile0x（实际 {resolved!r}）", str(resolved).startswith("smile"))

    finished = [e for e in client.sent if e.type == Msg.PET_MOTION_FINISHED]
    check("回了一条回执", len(finished), 1)
    payload = finished[0].payload
    check("tag 原样带回", payload.get("tag"), "[smile]")
    check("resolved = 真实动作名", payload.get("resolved"), resolved)
    check("trace 原样回填", finished[0].trace, "9f3a1c07")
    check("回执合规", contracts.validate(finished[0]), [])


# --------------------------------------------------------------------------- #
# 模型加载失败 → pet.error{fatal}
# --------------------------------------------------------------------------- #
def test_model_load_failed_reports_error() -> None:
    bridge, client, _renderer, _loop = _bridge(renderer=StubRenderer(fail_load=True))
    bridge.mailbox.put(contracts.make(
        Msg.PET_MODEL_SET, character="mashiro", path="resources/models/broken/model.json", format="moc"))
    bridge.pump()
    errors = [env for env in client.sent if env.type == Msg.PET_ERROR]
    check("报了一条 pet.error", len(errors), 1)
    check("code", errors[0].payload.get("code"), "model_load_failed")
    check("fatal", errors[0].payload.get("fatal"), True)
    check("合规", contracts.validate(errors[0]), [])


# --------------------------------------------------------------------------- #
# 出站消息全合规
# --------------------------------------------------------------------------- #
def test_all_outbound_valid() -> None:
    bridge, client, _renderer, _loop = _bridge()
    bridge.mailbox.put(contracts.make(Msg.PING, seq=7))
    bridge.mailbox.put(contracts.pet_view(fps=60, quality="balanced", vsync=True))
    bridge.mailbox.put(contracts.pet_action("mashiro", "nod"))
    bridge.mailbox.put(contracts.make(
        Msg.PET_EXPRESSION, character="mashiro", name="smile01", hold_ms=3000))
    bridge.mailbox.put(contracts.pet_emotion("mashiro", motion_tags=["angry"],
                                            expression_tags=["smile01"], intensity=70,
                                            window_fx="shake"))
    bridge.mailbox.put(contracts.pet_bubble("mashiro", "测试气泡", ttl_ms=2000))
    bridge.mailbox.put(contracts.pet_lip("mashiro", 0.3, 0.2, at=1.2, seq=3))
    bridge.mailbox.put(contracts.make(Msg.PET_WINDOW_FX, kind="hop", intensity=50))
    bridge.mailbox.put(contracts.make(Msg.PET_STATE_QUERY))
    bridge.mailbox.put(contracts.make(Msg.PET_PREVIEW, kind="motion", tag="smile"))
    bridge.mailbox.put(contracts.make(Msg.PET_SHUTDOWN, reason="test"))
    bridge.pump()

    check("分派无异常", bridge.dispatch_errors, 0)
    check_true(f"管道畅通（出站 {len(client.sent)} 条）", len(client.sent) >= 3)
    for env in client.sent:
        check(f"出站 {env.type} 合规", contracts.validate(env), [])
    types = {env.type for env in client.sent}
    check_true("回了 pong", Msg.PONG in types)
    check_true("回了 state", Msg.PET_STATE in types)
    check_true("发了 motion.finished", Msg.PET_MOTION_FINISHED in types)
    check_true("shutdown 后 stopping", bridge.stopping)


def test_welcome_storm_guard() -> None:
    """D-008 问询：重连风暴下不许连着发 ready。

    做法：主线程**不 pump**，模拟后台连检测到 5 次重连 → 哨兵去重后只应留 1 个。
    """
    bridge, client, _renderer, _loop = _bridge()
    accepted = [bridge._signal_welcome() for _ in range(5)]
    check("风暴里只接受第一个哨兵", accepted, [True, False, False, False, False])
    check("待处理哨兵标记为真", bridge._welcome_pending, True)

    bridge.pump()
    readies = [env for env in client.sent if env.type == Msg.PET_READY]
    check("5 次重连只产生 1 条 ready", len(readies), 1)
    check("哨兵消费后清标记", bridge._welcome_pending, False)
    check("ready 合规", contracts.validate(readies[0]), [])

    # 消费之后再重连一次 → 应该再发一条（说明去重是「去重复」不是「只发一次」）
    check("下一次重连被接受", bridge._signal_welcome(), True)
    bridge.pump()
    readies = [env for env in client.sent if env.type == Msg.PET_READY]
    check("第二次重连再发一条", len(readies), 2)


# --------------------------------------------------------------------------- #
# D-011 §1：气泡与整窗动效必须真的到达 sink（不许只打日志）
# --------------------------------------------------------------------------- #
def test_bubble_and_window_fx_reach_sinks() -> None:
    bubble = FakeBubble()
    fx = FakeWindowFx()
    bridge, client, _renderer, _loop = _bridge(bubble=bubble, window_fx=fx)

    bridge.mailbox.put(contracts.pet_bubble("mashiro", "测试气泡", ttl_ms=2000, mode="append"))
    bridge.mailbox.put(contracts.make(Msg.PET_WINDOW_FX, kind="shake", intensity=70))
    bridge.mailbox.put(contracts.pet_emotion(
        "mashiro", motion_tags=["smile"], expression_tags=["smile01"],
        intensity=70, window_fx="hop"))
    bridge.pump()

    check("bubble sink 收到内容", bubble.shown, [("测试气泡", 2000, "append")])
    check("window_fx 收到 shake + hop", [kind for kind, _ in fx.applied], ["shake", "hop"])
    check_true("emotion 的 intensity 传给了 fx", all(i == 70 for _, i in fx.applied))


def test_bubble_logs_do_not_contain_text() -> None:
    """隐私：bridge 的气泡日志（info + 无 sink 的 warning）只记 len + sha256 前 8 位。

    覆盖两条路径：正常到 bubble sink 的 info、没有 sink 的 warning。
    """
    import logging

    from pet import bridge as bridge_mod

    records: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record) -> None:                    # noqa: ANN001
            try:
                records.append(record.getMessage())
            except Exception:                              # noqa: BLE001
                pass

    logger = logging.getLogger("pet.bridge")
    handler = _Capture()
    previous_disable = logging.root.manager.disable
    previous_level = logger.level
    secret = "桥接隐私台词-不要进日志-ABC123"
    try:
        logging.disable(logging.NOTSET)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)

        with_sink, _client, _renderer, _loop = _bridge(bubble=FakeBubble())
        with_sink.mailbox.put(contracts.pet_bubble(
            "mashiro", secret, ttl_ms=2000, mode="append"))
        with_sink.pump()

        no_sink, _client2, _renderer2, _loop2 = _bridge()   # bubble=None → warning 路径
        no_sink.mailbox.put(contracts.pet_bubble("mashiro", secret, ttl_ms=2000))
        no_sink.pump()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        logging.disable(previous_disable)

    joined = "\n".join(records)
    expected_len, expected_digest = bridge_mod._text_fingerprint(secret)
    check_true("bridge 气泡日志有记录", bool(records))
    check_true("info 与 warning 两条路径都记了",
               sum("bubble" in line for line in records) >= 2)
    check_true("bridge 日志不含正文", secret not in joined)
    check_true("bridge 日志不含正文切片", secret[:8] not in joined)
    check_true("bridge 日志含 len(text)", f"len={expected_len}" in joined)
    check_true("bridge 日志含 sha256 前 8 位", f"sha256={expected_digest}" in joined)


def test_five_rapid_actions_go_through_executor() -> None:
    """连发 5 次 pet.action：渲染器都收到，回执 5 条，token 推到 5（只有最后一轮会收尾）。"""
    bridge, client, renderer, _loop = _bridge()
    for i in range(5):
        bridge.mailbox.put(contracts.pet_action("mashiro", "[smile]", source=f"burst{i}"))
    bridge.pump()

    check("渲染器起了 5 次动作", len(renderer.calls_named("start_motion")), 5)
    finished = [env for env in client.sent if env.type == Msg.PET_MOTION_FINISHED]
    check("回执 5 条", len(finished), 5)
    check("执行器 token 推到 5（后 4 轮会作废前 4 轮的收尾）", bridge.executor._motion_token, 5)
    check("回执 resolved 全是 smile0x",
          all(str(env.payload.get("resolved", "")).startswith("smile") for env in finished), True)
    check("回执合规", [contracts.validate(env) for env in finished], [[]] * 5)


# --------------------------------------------------------------------------- #
# D-013：口型重锚（死锁回归）
# --------------------------------------------------------------------------- #
def _lip_bridge():
    fake_now = [100.0]
    bridge, client, renderer, _loop = _bridge(clock=lambda: fake_now[0])
    return bridge, client, renderer, fake_now


def _feed_lip(bridge, level: float, at: float | None) -> None:
    if at is None:
        bridge.mailbox.put(contracts.pet_lip("mashiro", level, 0.0))
    else:
        bridge.mailbox.put(contracts.pet_lip("mashiro", level, 0.0, at=at))
    bridge.pump()


def test_lip_reanchor_new_sentence() -> None:
    """0.5 s 空档后新句从 at=0 起 —— 旧实现会把整轮永久丢掉（D-013 主因）。"""
    bridge, _client, renderer, now = _lip_bridge()
    for i in range(7):                                     # at = 0, .033 … .2
        _feed_lip(bridge, 0.4, round(i * 0.033, 3))
        now[0] += 0.033
    accepted_before = len(renderer.lip_history)
    check("旧句 7 帧全接受", accepted_before, 7)

    now[0] += 0.5                                          # 一句之间的空档
    _feed_lip(bridge, 0.5, 0.0)                            # 新句第一帧

    check("新句第一帧被接受（重锚）", len(renderer.lip_history), accepted_before + 1)
    check("没有把它当迟到帧丢掉", bridge.lip_dropped_late, 0)
    check_true("记了 reanchored", bridge.lip_reanchored >= 1)

    _feed_lip(bridge, 0.45, 0.033)                         # 新句继续
    check("新句第二帧也在", len(renderer.lip_history), accepted_before + 2)
    check("仍然没有丢帧", bridge.lip_dropped_late, 0)


def test_lip_reanchor_jump_ahead() -> None:
    """at 突然超前 5 s（基准冻结的特征）→ 接受并重锚，而不是判迟到。"""
    bridge, _client, renderer, now = _lip_bridge()
    _feed_lip(bridge, 0.3, 0.0)
    check("首帧接受", len(renderer.lip_history), 1)

    now[0] += 0.1                                          # 真实时间只走了 0.1 s
    _feed_lip(bridge, 0.5, 5.0)                            # 但 at 跳到 5.0

    check("超前帧被接受", len(renderer.lip_history), 2)
    check("不算迟到", bridge.lip_dropped_late, 0)
    check_true("记了 reanchored", bridge.lip_reanchored >= 1)


def test_lip_consecutive_drop_fallback() -> None:
    """连续丢满 10 帧 → 第 11 帧强制重锚接受（D-013 修法 ②，保险不是救命手段）。"""
    bridge, _client, _renderer, now = _lip_bridge()
    _feed_lip(bridge, 0.3, 0.2)                            # 先锚在 at=0.2
    check("锚定帧接受", bridge.lip_accepted, 1)

    for i in range(11):
        now[0] += 1.0                                      # 时间越走越远 → 后续全迟到
        _feed_lip(bridge, 0.4, round(0.21 + i * 0.001, 4))

    check("前 10 帧被丢", bridge.lip_dropped_late, 10)
    check("第 11 帧强制重锚", bridge.lip_reanchored, 1)
    check("重锚那一帧被接受（累计 2）", bridge.lip_accepted, 2)
    check("连续计数已复位", bridge._lip_consecutive_drops, 0)


def test_lip_no_at_counted_separately() -> None:
    """缺 at 的帧不算 dropped_late，单独记 dropped_no_at（D-013 计数要求）。"""
    bridge, _client, renderer, _now = _lip_bridge()
    _feed_lip(bridge, 0.3, None)
    _feed_lip(bridge, 0.2, None)
    check("两帧都立即应用", len(renderer.lip_history), 2)
    check("dropped_no_at = 2", bridge.lip_dropped_no_at, 2)
    check("dropped_late 仍为 0", bridge.lip_dropped_late, 0)


def main() -> int:
    # 断言才是信号；用例里会故意触发 "model load failed" 之类的日志，静音掉免得干扰阅读。
    import logging

    logging.disable(logging.CRITICAL)
    test_mailbox_order_1000()
    test_renderer_single_thread()
    test_welcome_resend_ready()
    test_welcome_storm_guard()
    test_lip_at_scheduling()
    test_lip_reanchor_new_sentence()
    test_lip_reanchor_jump_ahead()
    test_lip_consecutive_drop_fallback()
    test_lip_no_at_counted_separately()
    test_bubble_and_window_fx_reach_sinks()
    test_bubble_logs_do_not_contain_text()
    test_five_rapid_actions_go_through_executor()
    test_action_finished_trace()
    test_model_load_failed_reports_error()
    test_all_outbound_valid()

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("pet bridge self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
