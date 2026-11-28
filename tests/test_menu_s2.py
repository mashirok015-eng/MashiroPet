"""S2 右键菜单回归：D-050 ① 取点/回退/告警 + D-051 合成 hit + D-059 R3 + **D-060 pet.menu（契约 v3）**。

- D-050/D-051/D-059 部分不需要 Qt 事件循环；
- **D-060 菜单结构/选中分支**需要 `QApplication` 造 `PetWindow`（**不 show、不 exec 菜单**，
  不弹真窗；`_build_context_menu` 是拆出来专门给自动化用的）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_menu_s2.py
"""

from __future__ import annotations

import logging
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


def _immediate(delay_ms: int, fn) -> None:             # 同步调度器：测试里不等 120ms
    fn()


class _FakeRenderer:
    """只有 hit_test 的假渲染器：命中逻辑由测试注入。"""

    def __init__(self, hit_fn) -> None:
        self._hit_fn = hit_fn
        self.hit_calls: list[tuple[float, float]] = []

    def hit_test(self, x: float, y: float) -> str:
        self.hit_calls.append((float(x), float(y)))
        return str(self._hit_fn(float(x), float(y)) or "")


class _FakeBridge:
    def __init__(self, renderer) -> None:
        self.renderer = renderer
        self.hits: list[tuple[float, float]] = []
        self.react_flags: list[bool] = []
        self.sent = True                              # 模拟 request_hit 的返回值

    def request_hit(self, x: float, y: float, button: str = "left", **kwargs) -> str:
        # 兼容 D-051 的 react=False（菜单合成点击）
        self.react_flags.append(bool(kwargs.get("react", True)))
        self.hits.append((float(x), float(y)))
        return "body" if self.sent else ""


class _FakeWindow:
    def __init__(self, crop, size=(175, 295)) -> None:
        self.crop = crop
        self._size = size

    def width(self) -> int:
        return int(self._size[0])

    def height(self) -> int:
        return int(self._size[1])


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _capture_logs():
    handler = _Capture()
    logger = logging.getLogger("pet")
    logger.addHandler(handler)
    return handler, logger


def test_points_inside_model_send_two_hits() -> None:
    """D-050 ①-1/2/4：取点落在模型可见区 → 两只 pet.hit（间隔由调度器控制）。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop

    canvas = (800, 1000)
    bbox = (112, 442, 430, 1001)                      # scale=2.0 实测 bbox
    crop = CanvasCrop(canvas_size=canvas, window_size=(290, 496),
                      offset=(104, 434), bbox=bbox)
    renderer = _FakeRenderer(lambda x, y: "body" if (bbox[0] <= x <= bbox[2]
                                                     and bbox[1] <= y <= bbox[3]) else "")
    bridge = _FakeBridge(renderer)
    window = _FakeWindow(crop)
    handler, logger = _capture_logs()
    try:
        _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    finally:
        logger.removeHandler(handler)

    check("发了两次 pet.hit", len(bridge.hits), 2)
    check("两次坐标一致", bridge.hits[0], bridge.hits[1])
    check("合成点击都带 react=False", bridge.react_flags, [False, False])
    x, y = bridge.hits[0]
    expected_x = (bbox[0] + bbox[2]) / 2.0
    expected_y = bbox[1] + (bbox[3] - bbox[1]) * 0.45
    check("x = 可见区中心", round(x, 1), round(expected_x, 1))
    check("y = 可见区 45% 偏上", round(y, 1), round(expected_y, 1))
    check_true("落在模型 bbox 内", bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3])
    check("第一次候选就命中（只探测一次）", len(renderer.hit_calls), 1)
    messages = [record.getMessage() for record in handler.records]
    check_true(f"日志记录命中点（{messages}）",
               any("命中" in message and "body" in message for message in messages))


def test_candidate_fallback() -> None:
    """D-050 ①-2：第一个候选点 miss 时按 45%→55%→35% 回退。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop

    canvas = (400, 500)
    bbox = (56, 221, 215, 500)
    crop = CanvasCrop(canvas_size=canvas, window_size=(175, 295),
                      offset=(48, 213), bbox=bbox)

    calls: list[tuple[float, float]] = []

    def hit_fn(x: float, y: float) -> str:
        calls.append((x, y))
        # 前两个候选 miss，第三个（35%）命中
        expected = bbox[1] + (bbox[3] - bbox[1]) * 0.35
        return "body" if abs(y - expected) < 1.0 else ""

    renderer = _FakeRenderer(hit_fn)
    bridge = _FakeBridge(renderer)
    window = _FakeWindow(crop)
    _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    check("回退探测了三次", len(calls), 3)
    check("最终用第三个候选发两次", len(bridge.hits), 2)
    check_true("第三个候选是 35%", abs(bridge.hits[0][1] - (bbox[1] + 279 * 0.35)) < 1.0)


def test_all_candidates_miss_warns_and_sends_nothing() -> None:
    """D-050 ①-3：所有候选都 miss → 只 warning，不发 pet.hit。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop

    crop = CanvasCrop(canvas_size=(800, 1000), window_size=(290, 496),
                      offset=(104, 434), bbox=(112, 442, 430, 1001))
    renderer = _FakeRenderer(lambda x, y: "")
    bridge = _FakeBridge(renderer)
    window = _FakeWindow(crop)
    handler, logger = _capture_logs()
    try:
        _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    finally:
        logger.removeHandler(handler)
    check("没有发 pet.hit", len(bridge.hits), 0)
    check("探测了 3 个候选", len(renderer.hit_calls), 3)
    messages = [record.getMessage() for record in handler.records]
    check_true(f"有「所有候选点都没命中模型」告警（{messages}）",
               any("所有候选点都没命中模型" in m for m in messages))


def test_request_hit_returning_empty_sends_warning() -> None:
    """D-050 ①-3：request_hit 自己返回空时也要 warning（真实 bridge 路径）。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop

    crop = CanvasCrop(canvas_size=(400, 500), window_size=(175, 295),
                      offset=(48, 213), bbox=(56, 221, 215, 500))
    renderer = _FakeRenderer(lambda x, y: "body")
    bridge = _FakeBridge(renderer)
    bridge.sent = False                                # 让 request_hit 返回空
    window = _FakeWindow(crop)
    handler, logger = _capture_logs()
    try:
        _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    finally:
        logger.removeHandler(handler)
    check("仍然尝试发了两次", len(bridge.hits), 2)
    messages = [record.getMessage() for record in handler.records]
    check_true(f"空返回有告警（{messages}）", any("未送出" in m for m in messages))



def _real_bridge(hit_fn, *, sent=True):
    """最小真实 `PetBridge`：只装 request_hit 需要的字段（不建 bus / 不连线程）。

    这样测试走的是**真** `PetBridge.request_hit` 代码路径（含 `react` 分支），
    又不需要启动总线；`_send` 用实例属性覆盖成记录器。
    """
    import threading

    from pet.bridge import PetBridge

    class _RecordingExecutor:
        def __init__(self) -> None:
            self.on_click_calls: list[tuple[float, float, str]] = []
            self.region_calls: list[tuple[float, float, str]] = []

        def on_click(self, x: float, y: float, area: str = "") -> str:
            self.on_click_calls.append((float(x), float(y), str(area)))
            return str(area)

        def click_region_name(self, x: float, y: float, area: str = "") -> str:
            """D-059 R3：`pet.hit.area` 在命中区名为空时用它兜底。"""
            self.region_calls.append((float(x), float(y), str(area)))
            return "upper_body_center"

    bridge = PetBridge.__new__(PetBridge)
    bridge.renderer = _FakeRenderer(hit_fn)
    bridge.executor = _RecordingExecutor()
    class _Manifest:
        character = "mashiro"

    bridge.manifest = _Manifest()                     # character 是只读 property → 走 manifest
    bridge._main_thread_id = threading.get_ident()
    bridge.sent = []
    bridge._send = lambda env: bridge.sent.append(env)
    return bridge


def test_synthetic_hits_do_not_trigger_click_reaction() -> None:
    """D-051：菜单两次合成 hit → 发 2 条 pet.hit，executor.on_click **0 次**。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop
    from shared.contracts import Msg

    bbox = (112, 442, 430, 1001)
    crop = CanvasCrop(canvas_size=(800, 1000), window_size=(290, 496),
                      offset=(104, 434), bbox=bbox)
    bridge = _real_bridge(lambda x, y: "body" if bbox[0] <= x <= bbox[2] else "")
    window = _FakeWindow(crop)
    handler, logger = _capture_logs()
    try:
        _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    finally:
        logger.removeHandler(handler)

    check("发了两条 pet.hit", len(bridge.sent), 2)
    check("executor.on_click 未被调用（不触发点击反应）", bridge.executor.on_click_calls, [])
    check("payload 类型正确", [env.type for env in bridge.sent], [Msg.PET_HIT, Msg.PET_HIT])
    check("payload 区域正确", [env.payload.get("area") for env in bridge.sent], ["body", "body"])
    check_true("两条坐标一致",
               (bridge.sent[0].payload.get("x"), bridge.sent[0].payload.get("y"))
               == (bridge.sent[1].payload.get("x"), bridge.sent[1].payload.get("y")))


def test_real_click_still_triggers_click_reaction() -> None:
    """D-051 + D-056：本地点击反应仍走真 on_click，只是**入口拆成两拍**了。

    D-056 起窗口真点击是「`request_hit(react=False)` 立即发 pet.hit → 280ms 后（确认不是
    双击）`react_hit` 播本地反应」；本测试同时锁住两段语义：
    - `request_hit` 默认 `react=True` 仍触发（旧 API 不回归）；
    - `request_hit(react=False)` 不触发，随后 `react_hit` 触发 1 次（窗口实际用的路径）。
    """
    bridge = _real_bridge(lambda x, y: "body")
    area = bridge.request_hit(272.0, 694.0)
    check("返回区名", area, "body")
    check("发了一条 pet.hit", len(bridge.sent), 1)
    check("on_click 被调用 1 次（原行为不退）", bridge.executor.on_click_calls,
          [(272.0, 694.0, "body")])

    # 显式 react=True 也应触发
    bridge2 = _real_bridge(lambda x, y: "body")
    bridge2.request_hit(10.0, 20.0, react=True)
    check("显式 react=True 也触发", len(bridge2.executor.on_click_calls), 1)

    # D-056 窗口真点击路径：立即发 hit（react=False）→ 延迟一拍 react_hit 播反应
    bridge3 = _real_bridge(lambda x, y: "body")
    bridge3.request_hit(272.0, 694.0, react=False)
    check("request_hit(react=False) 不播本地反应", bridge3.executor.on_click_calls, [])
    check("但 pet.hit 照发", len(bridge3.sent), 1)
    bridge3.react_hit(272.0, 694.0, "body")
    check("react_hit 播 1 次本地反应", bridge3.executor.on_click_calls,
          [(272.0, 694.0, "body")])
    check("react_hit 不会再发 pet.hit", len(bridge3.sent), 1)


def test_real_click_with_empty_hit_area_uses_region_fallback() -> None:
    """D-059（R3）：`hit_area_name_at()==""` 不再丢弃点击。

    真桥路径：`request_hit` 仍发 `pet.hit`（area 用 7 区 region 名兜底）、仍播本地反应
    （`on_click` 收到**原始**空 area）；`react_hit` 也不再要求 area 非空。
    修前：`bridge.request_hit` 里空 area 直接 return（不发消息、不播反应）→ 40% 像素点击没反应。
    """
    bridge = _real_bridge(lambda x, y: "")             # 命中区名拿不到
    hit_area = bridge.request_hit(150.0, 380.0)
    check("返回的是原始命中区名（空）", hit_area, "")
    check("仍然发了 pet.hit（不丢弃）", len(bridge.sent), 1)
    check("area 用 7 区 region 名兜底", bridge.sent[0].payload.get("area"), "upper_body_center")
    check("兜底走了 executor.click_region_name", bridge.executor.region_calls,
          [(150.0, 380.0, "")])
    check("本地反应照播（on_click 收到原始空 area）",
          bridge.executor.on_click_calls, [(150.0, 380.0, "")])

    # react_hit 的 area 为空也不跳过
    bridge2 = _real_bridge(lambda x, y: "")
    bridge2.react_hit(10.0, 20.0, "")
    check("react_hit(area='') 仍播动作",
          len(bridge2.executor.on_click_calls), 1)
    check("react_hit 不发 pet.hit", len(bridge2.sent), 0)


def test_synthetic_hit_miss_warns_and_sends_nothing() -> None:
    """D-051 沿用：合成命中也走 hit_test，全 miss → 0 发送 + 告警（真 bridge 路径）。"""
    from pet.main import _open_chat_via_double_hit
    from pet.window import CanvasCrop

    crop = CanvasCrop(canvas_size=(800, 1000), window_size=(290, 496),
                      offset=(104, 434), bbox=(112, 442, 430, 1001))
    bridge = _real_bridge(lambda x, y: "")
    window = _FakeWindow(crop)
    handler, logger = _capture_logs()
    try:
        _open_chat_via_double_hit(bridge, window, schedule=_immediate)
    finally:
        logger.removeHandler(handler)
    check("没有发 pet.hit", len(bridge.sent), 0)
    check("on_click 也没被调", bridge.executor.on_click_calls, [])
    messages = [record.getMessage() for record in handler.records]
    check_true("有全 miss 告警", any("所有候选点都没命中模型" in m for m in messages))


# --------------------------------------------------------------------------- #
# D-060（契约 v3 `pet.menu`）：右键菜单 5 项 + open_memory/open_chat 显式命令 + 旧路径回退
# --------------------------------------------------------------------------- #
class _MenuBridge:
    """右键菜单用最小 bridge：记录 `send_menu`；**禁止**再走合成 `request_hit`（契约 v3）。"""

    def __init__(self, *, send_ok: bool = True) -> None:
        from shared import contracts

        self._contracts = contracts
        self.send_ok = bool(send_ok)
        self.actions: list[str] = []
        self.sent: list = []
        self.hits: list = []

    def send_menu(self, action: str) -> bool:
        self.actions.append(str(action))
        if not self.send_ok:
            return False
        self.sent.append(self._contracts.pet_menu(action))
        return True

    def request_hit(self, *args, **kwargs) -> str:
        self.hits.append((args, kwargs))
        raise AssertionError("右键菜单不应再合成 pet.hit（契约 v3 改走 pet.menu）")


def _make_menu_window(bridge, *, on_open_chat=None):
    """造一个**永不 show** 的 PetWindow（StubRenderer 无渲染控件，不碰 GL）。"""
    from PySide6.QtWidgets import QApplication

    from pet.render.stub import StubRenderer
    from pet.window import PetWindow

    app = QApplication.instance() or QApplication([])
    renderer = StubRenderer()
    window = PetWindow(
        renderer,
        bridge=bridge,
        fit_to_model=False,
        on_open_chat=on_open_chat,
        click_schedule=lambda ms, fn: None,
    )
    return app, window, renderer


def test_context_menu_has_five_items() -> None:
    """D-060：菜单 4 项 → 5 项，「记忆库…」放在「打开聊天窗」之后；task-38 追加「窗口置顶」= 6 项。"""
    app, window, _renderer = _make_menu_window(_MenuBridge())
    try:
        menu, _actions = window._build_context_menu()
        labels = [action.text() for action in menu.actions() if not action.isSeparator()]
        check("右键菜单 6 项（D-060 5 项 + task-38 窗口置顶）", len(labels), 6)
        check("菜单顺序（记忆库… 紧跟打开聊天窗；窗口置顶在最后）", labels,
              ["隐藏宠物", "打开聊天窗", "记忆库…", "退出（结束宠物进程）",
               "缩放重置为 100%", "窗口置顶"])
    finally:
        window.deleteLater()
        app.processEvents()


def test_menu_memory_sends_pet_menu_open_memory() -> None:
    """D-060：选中「记忆库…」→ 只发 `pet.menu{open_memory}`，零视觉反应、无合成 hit。"""
    from shared.contracts import Msg, validate

    bridge = _MenuBridge()
    app, window, renderer = _make_menu_window(bridge)
    try:
        _menu, actions = window._build_context_menu()
        window._handle_menu_choice(actions["memory"], actions)

        check("发了 1 条 pet.menu", len(bridge.sent), 1)
        env = bridge.sent[0]
        check("type = pet.menu", env.type, Msg.PET_MENU)
        check("payload.action = open_memory", env.payload.get("action"), "open_memory")
        check("契约 validate 通过", validate(env), [])
        check("没有合成 pet.hit", bridge.hits, [])
        check("没有任何渲染器调用（无视觉反应）", renderer.calls, [])
    finally:
        window.deleteLater()
        app.processEvents()


def test_menu_chat_prefers_pet_menu_open_chat() -> None:
    """D-060：选中「打开聊天窗」→ 优先发 `pet.menu{open_chat}`；旧双 hit 路径不应被调用。"""
    from shared.contracts import Msg, validate

    bridge = _MenuBridge()
    legacy: list[int] = []
    app, window, renderer = _make_menu_window(bridge, on_open_chat=lambda: legacy.append(1))
    try:
        _menu, actions = window._build_context_menu()
        window._handle_menu_choice(actions["chat"], actions)

        check("发了 1 条 pet.menu", len(bridge.sent), 1)
        env = bridge.sent[0]
        check("type = pet.menu", env.type, Msg.PET_MENU)
        check("payload.action = open_chat", env.payload.get("action"), "open_chat")
        check("契约 validate 通过", validate(env), [])
        check("没有回退旧路径（回调 0 次）", legacy, [])
        check("没有合成 pet.hit", bridge.hits, [])
        check("没有任何渲染器调用（无点击反应/表情变化）", renderer.calls, [])
    finally:
        window.deleteLater()
        app.processEvents()


def test_menu_chat_falls_back_to_legacy_when_pet_menu_fails() -> None:
    """D-060：`pet.menu` 发送失败（bridge.send_menu→False）→ 回退旧双合成 hit 路径（一版兼容）。"""
    bridge = _MenuBridge(send_ok=False)
    legacy: list[int] = []
    app, window, _renderer = _make_menu_window(bridge, on_open_chat=lambda: legacy.append(1))
    try:
        _menu, actions = window._build_context_menu()
        window._handle_menu_choice(actions["chat"], actions)

        check("尝试发过 pet.menu(open_chat)", bridge.actions, ["open_chat"])
        check("没有 envelope 发出", bridge.sent, [])
        check("回退旧路径被调用 1 次", legacy, [1])
    finally:
        window.deleteLater()
        app.processEvents()


def test_menu_chat_without_bridge_falls_back_to_legacy() -> None:
    """D-060：bridge 缺失时同 fail 处理 → 回退旧路径（旧行为不回归）。"""
    legacy: list[int] = []
    app, window, _renderer = _make_menu_window(None, on_open_chat=lambda: legacy.append(1))
    try:
        _menu, actions = window._build_context_menu()
        window._handle_menu_choice(actions["chat"], actions)
        check("bridge 缺失时回退旧路径", legacy, [1])
        window._handle_menu_choice(actions["memory"], actions)
        check("bridge 缺失时「记忆库…」不崩（无回退路径）", True, True)
    finally:
        window.deleteLater()
        app.processEvents()


def test_pet_bridge_send_menu_envelope() -> None:
    """D-060：**真 PetBridge.send_menu()** 路径 —— envelope 类型/payload/validate；非法 action 返回 False。"""
    from shared import contracts
    from shared.contracts import Msg

    bridge = _real_bridge(lambda x, y: "body")
    check("send_menu(open_memory) 返回 True", bridge.send_menu("open_memory"), True)
    check("发了 1 条消息", len(bridge.sent), 1)
    env = bridge.sent[0]
    check("type = pet.menu", env.type, Msg.PET_MENU)
    check("payload.action", env.payload.get("action"), "open_memory")
    check("契约 validate 通过", contracts.validate(env), [])
    check("不触发点击反应", bridge.executor.on_click_calls, [])

    check("非法 action → False", bridge.send_menu("no_such_action"), False)
    check("非法 action 不发送", len(bridge.sent), 1)


def main() -> int:
    # 不要全局 disable（那会让 LogRecord 都不产生，_Capture 收不到）；
    # 只把 "pet" logger 放开到 INFO，其它 logger 压到 CRITICAL。
    logging.disable(logging.NOTSET)
    logging.getLogger().setLevel(logging.CRITICAL)
    logging.getLogger("pet").setLevel(logging.INFO)
    logging.getLogger("pet").disabled = False
    test_points_inside_model_send_two_hits()
    test_candidate_fallback()
    test_all_candidates_miss_warns_and_sends_nothing()
    test_request_hit_returning_empty_sends_warning()
    test_synthetic_hits_do_not_trigger_click_reaction()
    test_real_click_still_triggers_click_reaction()
    test_real_click_with_empty_hit_area_uses_region_fallback()
    test_synthetic_hit_miss_warns_and_sends_nothing()
    # D-060（契约 v3 pet.menu）：菜单 5 项 + 两种 action envelope + 回退
    test_context_menu_has_five_items()
    test_menu_memory_sends_pet_menu_open_memory()
    test_menu_chat_prefers_pet_menu_open_chat()
    test_menu_chat_falls_back_to_legacy_when_pet_menu_fails()
    test_menu_chat_without_bridge_falls_back_to_legacy()
    test_pet_bridge_send_menu_envelope()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("menu self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
