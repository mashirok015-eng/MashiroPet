"""task-43 换装崩溃守卫自证（S2）：

1. `_data/pet_costume_guard.json` 读写/损坏降级（**不写 config 公版默认**）；
2. `resolve_guard_costume`：崩过的服装重启时被跳过、回退到上次可用服装；
3. `_pet_watchdog`：崩溃 → 计数+1、写守卫、回退服装、给 UI 一条系统消息、真的重启；
4. `pet.ready`：可用服装登记 + 崩溃计数清零；
5. `PetBridge.switch_costume`：模型已换新但后处理炸了 → 清单/模型一起回滚（半换装不留）；
6. `main._switch_costume`：重裁窗收尾抛异常 → 画面必须恢复（不许停在 opacity=0）；
7. `main._arm_costume_cover_watchdog`：换装卡住超过硬超时 → 强制恢复显示。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_costume_guard_s2.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                                  # noqa: BLE001
        pass

from host import integrate as host_integrate          # noqa: E402
from pet import main as pet_main                      # noqa: E402
from pet.bridge import PetBridge                      # noqa: E402
from pet.render.protocol import ModelLoadResult        # noqa: E402

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(name)-12s %(message)s")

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


class _TempDir:
    """本机 DSH 沙箱下 `tempfile.mkdtemp` 建的目录对进程自身不可写 → 用 `.s2-tmp/<uuid>`。"""

    def __enter__(self) -> Path:
        import uuid

        base = Path(APP_ROOT) / ".s2-tmp"
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"guard-{uuid.uuid4().hex[:12]}"
        path.mkdir()
        self._path = path
        return path

    def __exit__(self, *_exc) -> None:
        import shutil

        shutil.rmtree(self._path, ignore_errors=True)
        return None


class _GuardPathPatch:
    """把 `pet_costume_guard_path()` 指到临时目录（不改 `_app_root`）。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._orig = host_integrate.pet_costume_guard_path

    def __enter__(self) -> Path:
        host_integrate.pet_costume_guard_path = lambda: self._path
        return self._path

    def __exit__(self, *_exc) -> None:
        host_integrate.pet_costume_guard_path = self._orig
        return None


# --------------------------------------------------------------------------- #
# 1) 守卫文件读写 + 损坏降级
# --------------------------------------------------------------------------- #
def test_guard_file_roundtrip() -> None:
    print("\n[1] 守卫文件读写（_data/pet_costume_guard.json）")
    with _TempDir() as tmp:
        path = tmp / "pet_costume_guard.json"
        with _GuardPathPatch(path):
            empty = host_integrate.load_pet_costume_guard()
            check("缺文件 → crash_count", empty["crash_count"], 0)
            check("缺文件 → last_good", empty["last_good_costume"], "")
            check_true("路径含 _data", path.name == "pet_costume_guard.json")

            saved = host_integrate.save_pet_costume_guard(
                crash_count=2, last_good_costume="casual",
                crashed_costume="live_event_242_ur")
            check("写入后 crash_count", saved["crash_count"], 2)
            check_true("文件已落盘", path.is_file())
            raw = json.loads(path.read_text(encoding="utf-8"))
            check("落盘 crashed_costume", raw["crashed_costume"], "live_event_242_ur")
            check_true("落盘有 updated_at", bool(raw.get("updated_at")))

            # 只改一个字段：其余字段沿用磁盘现值（多进程/多次重启不互相抹掉）
            host_integrate.save_pet_costume_guard(crash_count=0)
            again = host_integrate.load_pet_costume_guard()
            check("局部更新后 crash_count", again["crash_count"], 0)
            check("局部更新保留 last_good", again["last_good_costume"], "casual")
            check("局部更新保留 crashed", again["crashed_costume"], "live_event_242_ur")

            # 坏 JSON：按空守卫继续（绝不抛）
            path.write_text("{not json", encoding="utf-8")
            broken = host_integrate.load_pet_costume_guard()
            check("坏文件 → crash_count", broken["crash_count"], 0)
            check("坏文件 → last_good", broken["last_good_costume"], "")
            # 坏文件后还能正常写回来
            host_integrate.save_pet_costume_guard(crash_count=1, last_good_costume="casual",
                                                  crashed_costume="vocal_limited_ssr")
            check("坏文件后重写", host_integrate.load_pet_costume_guard()["crash_count"], 1)


# --------------------------------------------------------------------------- #
# 2) 回退决策（纯函数）
# --------------------------------------------------------------------------- #
def test_resolve_guard_costume() -> None:
    print("\n[2] resolve_guard_costume：崩过的服装不再复用")
    guard = {"crash_count": 1, "last_good_costume": "casual",
             "crashed_costume": "live_event_242_ur"}
    check("崩过的服装 → 换回上次可用",
          host_integrate.resolve_guard_costume("live_event_242_ur", guard),
          ("casual", "live_event_242_ur"))
    check("没崩过的服装 → 原样",
          host_integrate.resolve_guard_costume("live_event_340_ur", guard),
          ("live_event_340_ur", ""))
    check("crash_count=0 → 不拦（用户重试/别的崩溃）",
          host_integrate.resolve_guard_costume(
              "live_event_242_ur", {**guard, "crash_count": 0}),
          ("live_event_242_ur", ""))
    check("没有 last_good → 不拦（无处可退）",
          host_integrate.resolve_guard_costume(
              "live_event_242_ur", {**guard, "last_good_costume": ""}),
          ("live_event_242_ur", ""))
    check("last_good 就是同一套 → 不拦",
          host_integrate.resolve_guard_costume(
              "casual", {**guard, "last_good_costume": "casual",
                         "crashed_costume": "casual"}),
          ("casual", ""))
    check("空服装名 → 原样", host_integrate.resolve_guard_costume("", guard), ("", ""))


def test_costume_from_argv() -> None:
    print("\n[3] 从崩溃进程 argv 里取服装")
    check("--costume 空格形式",
          host_integrate._costume_from_argv(
              ["python", "pet/main.py", "--costume", "vocal_limited_ssr"]),
          "vocal_limited_ssr")
    check("--costume= 形式",
          host_integrate._costume_from_argv(["pet.exe", "--costume=casual"]), "casual")
    check("没有 → 空", host_integrate._costume_from_argv(["pet.exe", "--port", "1"]), "")
    check("None → 空", host_integrate._costume_from_argv(None), "")


# --------------------------------------------------------------------------- #
# 4) watchdog：崩溃 → 计数 / 守卫 / 回退 / UI 消息 / 重启
# --------------------------------------------------------------------------- #
class _DeadProc:
    """`poll()` 立刻返回退出码的假子进程。"""

    def __init__(self, code: int = 3221225477,
                 args: list[str] | None = None) -> None:
        self.returncode = int(code)
        self.args = list(args or ["pet.exe", "--costume", "live_event_242_ur"])

    def poll(self):
        return self.returncode


class _LiveProc:
    """重启后的假子进程：`poll()` 返回 None（还在跑）。"""

    def __init__(self) -> None:
        self.returncode = None
        self.args = ["pet.exe", "--costume", "casual"]

    def poll(self):
        return None


class _FakeInbox:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def put(self, item) -> None:
        self.items.append(dict(item))


class _FakeConfig:
    """替身 ConfigManager：内存字典 + 记录写操作（`set` 自带 autosave 语义）。"""

    store: dict[str, object] = {}

    def __init__(self, *_a, **_kw) -> None:
        pass

    def get(self, dotted: str, default=None):
        return self.store.get(dotted, default)

    def set(self, dotted: str, value, **_kw) -> None:
        self.store[dotted] = value


def _make_integration(*, inbox=None, models_dir: Path | None = None) -> host_integrate.Integration:
    """装一个只跑 `_pet_watchdog` 所需的 Integration（不建 bus/brain/网络）。"""
    inst = host_integrate.Integration.__new__(host_integrate.Integration)
    inst._stop = asyncio.Event()
    inst._pet_proc = _DeadProc()
    inst._pet_restarts = 0
    inst._pending_costume = "live_event_242_ur"
    inst._known_costume = "casual"
    inst.costume = "casual"
    inst.character = "mashiro"
    inst.models_dir = str(models_dir or (Path(APP_ROOT) / "resources" / "models_patched"))
    inst._pet_ready = asyncio.Event()
    inst._pet_streams = []
    inst.inbox = inbox
    inst._costume_fallback_notified = set()
    inst.spawned: list[list[str]] = []

    def _fake_spawn() -> None:
        inst.spawned.append(("costume", inst.costume))
        inst._pet_proc = _LiveProc()                # 重启后进程活着 → 不再算崩溃
        inst._stop.set()                            # 只验证「会重启」，别真的循环

    inst._spawn_pet = _fake_spawn
    return inst


def test_watchdog_records_and_falls_back() -> None:
    print("\n[4] watchdog：崩溃 → 守卫 + 回退 + UI 系统消息 + 重启")
    with _TempDir() as tmp:
        inbox = _FakeInbox()
        _FakeConfig.store = {"models.active_costume": "live_event_242_ur"}
        orig_cfg = host_integrate.ConfigManager
        try:
            host_integrate.ConfigManager = _FakeConfig
            with _GuardPathPatch(tmp / "pet_costume_guard.json"):
                # 上一轮已经成功跑过 casual（守卫里记着「上次可用服装」）
                host_integrate.save_pet_costume_guard(crash_count=0, last_good_costume="casual")
                inst = _make_integration(inbox=inbox)

                async def _run() -> None:
                    task = asyncio.ensure_future(
                        inst._pet_watchdog(interval_s=0.001, restart_delay_s=0.001))
                    for _ in range(500):
                        await asyncio.sleep(0.001)
                        if inst.spawned or task.done():
                            break
                    if not task.done():
                        task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

                asyncio.run(_run())
                guard = host_integrate.load_pet_costume_guard()
                check("崩溃计数写入守卫", guard["crash_count"], 1)
                check("崩溃服装写入守卫", guard["crashed_costume"], "live_event_242_ur")
                check("上次可用服装仍是 casual", guard["last_good_costume"], "casual")
                check("内存服装已回退", inst.costume, "casual")
                check_true("真的重启了 pet", len(inst.spawned) == 1)
                check("重启用的是回退服装", inst.spawned[0][1] if inst.spawned else "", "casual")
                # config 只改用户可见的 active_costume（守卫计数不进去）
                check("config active_costume 回退",
                      _FakeConfig.store.get("models.active_costume"), "casual")
                check_true("config 里没有守卫计数", "pet_costume_guard" not in str(_FakeConfig.store))
                check_true("UI 收到一条系统消息",
                           any("回退" in str(item.get("text") or "") for item in inbox.items))
                check_true("系统消息 kind=system",
                           all(item.get("k") == "system" for item in inbox.items))
        finally:
            host_integrate.ConfigManager = orig_cfg


def test_pet_ready_clears_guard() -> None:
    print("\n[5] pet.ready：登记可用服装 + 崩溃计数清零")
    with _TempDir() as tmp:
        with _GuardPathPatch(tmp / "pet_costume_guard.json"):
            host_integrate.save_pet_costume_guard(crash_count=2, last_good_costume="",
                                                  crashed_costume="live_event_242_ur")
            inst = _make_integration()
            inst._pending_costume = ""
            inst._known_costume = "live_event_242_ur"
            payload = {
                "character": "mashiro",
                "model_path": str(Path(APP_ROOT) / "resources" / "models_patched"
                                  / "mashiro" / "casual" / "model.json"),
                "motion_names": ["idle01"], "expression_names": ["default"],
                "motion_groups": {"idle": ["idle01"]},
            }
            inst._journal_pet_ready(payload, first=False)
            guard = host_integrate.load_pet_costume_guard()
            check("上次可用服装已登记", guard["last_good_costume"], "casual")
            check("崩溃计数清零", guard["crash_count"], 0)
            check("崩过的记录保留（等用户重试成功再清）", guard["crashed_costume"],
                  "live_event_242_ur")

            # 用户重试那套崩过的服装且成功 → 记录彻底清掉
            payload["model_path"] = str(Path(APP_ROOT) / "resources" / "models_patched"
                                        / "mashiro" / "live_event_242_ur" / "model.json")
            inst._journal_pet_ready(payload, first=False)
            guard = host_integrate.load_pet_costume_guard()
            check("重试成功 → crashed_costume 清空", guard["crashed_costume"], "")
            check("重试成功 → last_good 更新", guard["last_good_costume"], "live_event_242_ur")


# --------------------------------------------------------------------------- #
# 6) PetBridge：半换装（模型新、后处理爆）→ 清单/模型回滚
# --------------------------------------------------------------------------- #
class _FakeRenderer:
    def __init__(self, *, fail_paths: set[str] | None = None) -> None:
        self.loaded: list[str] = []
        self.fail_paths = {str(p) for p in (fail_paths or set())}

    def load_model(self, model_path: str, *, character: str = "", costume: str = ""):
        if str(model_path) in self.fail_paths:
            return ModelLoadResult(ok=False, error="fake: 注入加载失败")
        self.loaded.append(str(model_path))
        return ModelLoadResult(ok=True, model_path=str(model_path), model_format="moc")


class _Exec:
    def reset(self, reason: str = "") -> None:
        pass

    def apply_idle_expression(self) -> None:
        pass


def _write_model_json(costume_dir: Path) -> None:
    costume_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "model": "mashiro.moc",
        "motions": {name: {"file": f"data/motions/{name}.mtn"} for name in ("idle01", "smile01")},
        "expressions": [{"name": "default", "file": "data/expressions/default.exp.json"}],
    }
    (costume_dir / "model.json").write_text(json.dumps(data), encoding="utf-8")


def _make_bridge(renderer, manifest, models_dir: Path) -> PetBridge:
    bridge = PetBridge.__new__(PetBridge)
    bridge.renderer = renderer
    bridge.manifest = manifest
    bridge.models_dir = str(models_dir)
    bridge._loaded_model_path = manifest.model_path if manifest is not None else ""
    bridge._main_thread_id = threading.get_ident()
    bridge._clock = time.monotonic
    bridge._act_schedule = lambda _ms, fn: None
    bridge.executor = _Exec()
    bridge.ready_sent = 0
    bridge.sent = []
    bridge._send = lambda env: bridge.sent.append(env)
    bridge.persisted = []

    def _persist(costume: str) -> bool:
        bridge.persisted.append(str(costume))
        return True

    bridge._persist_costume = _persist
    return bridge


def test_switch_costume_post_load_failure_rolls_back() -> None:
    print("\n[6] switch_costume：新模型已加载但后处理爆 → 半换装回滚")
    from pet.modelinfo import load_manifest

    with _TempDir() as tmp:
        root = Path(tmp) / "models"
        _write_model_json(root / "mashiro" / "casual")
        _write_model_json(root / "mashiro" / "new_ur")
        old = load_manifest("mashiro", "casual", str(root))
        bridge = _make_bridge(_FakeRenderer(), old, root)
        boom = RuntimeError("fake: _build_executor 爆了")

        real_build = PetBridge._build_executor

        def _build(self, manifest):
            if str(getattr(manifest, "costume", "")) == "new_ur":
                raise boom
            return real_build(self, manifest)

        bridge._build_executor = _build.__get__(bridge, PetBridge)  # type: ignore[method-assign]
        bridge.sent.clear()
        ok, message = bridge.switch_costume("new_ur", str(root), persist=False)
        check("返回失败", ok, False)
        check_true("失败原因带『后处理』", "后处理" in message)
        check("清单回滚到旧服装", getattr(bridge.manifest, "costume", ""), "casual")
        check("记录的模型路径是旧模型", bridge._loaded_model_path, old.model_path)
        check_true("渲染器最后确实切回旧模型",
                   bridge.renderer.loaded and bridge.renderer.loaded[-1] == old.model_path)
        check_true("发了 pet.error（costume_switch_failed）",
                   any("costume_switch_failed" in str(getattr(env, "payload", {}))
                       for env in bridge.sent))
        check("没有持久化半成品服装", bridge.persisted, [])


# --------------------------------------------------------------------------- #
# 7) main._switch_costume：收尾异常也必须恢复画面
# --------------------------------------------------------------------------- #
class _FakeWindow:
    def __init__(self) -> None:
        self._opacity = 1.0
        self.cover_calls: list[float] = []
        self.renderer = SimpleNamespace(widget=None, process_events=lambda: None)
        self.bridge = None
        self.motion_names = []
        self.idle_motion = ""
        self.scale = 1.0
        self.scale_user_epoch = 0
        self.fit_to_model = False
        self.base_canvas = (400, 500)
        self._fitted = False
        self._base_fit = None
        self._visible = True

    def windowOpacity(self) -> float:
        return self._opacity

    def setWindowOpacity(self, value: float) -> None:
        self._opacity = float(value)
        self.cover_calls.append(float(value))

    def isVisible(self) -> bool:
        return self._visible

    def _apply_win32_window_style(self) -> None:
        pass


class _FakeBridge2:
    def __init__(self, ok: bool = True) -> None:
        self.manifest = SimpleNamespace(costume="casual", model_format="moc")
        self.fit_in_progress = False
        self.bubble = None
        self.ok = ok
        self.switched: list[str] = []

    def switch_costume(self, name: str, models_dir: str = "", **_kw):
        self.switched.append(str(name))
        if self.ok:
            self.manifest = SimpleNamespace(costume=str(name), model_format="moc")
        return (True, "") if self.ok else (False, "fake: 失败")


def test_switch_costume_restores_cover_on_refit_exception() -> None:
    print("\n[7] _switch_costume：重裁窗收尾抛异常 → 画面必须恢复可见")
    window = _FakeWindow()
    bridge = _FakeBridge2(ok=True)
    args = SimpleNamespace(models_dir="unused")
    orig_refit = pet_main._refit_after_costume
    orig_arm = pet_main._arm_costume_cover_watchdog

    def _boom(*_a, **_kw):
        raise RuntimeError("fake: 重裁窗排队炸了")

    pet_main._refit_after_costume = _boom
    pet_main._arm_costume_cover_watchdog = lambda *_a, **_kw: None
    try:
        pet_main._switch_costume(window, bridge, "new_ur", args,
                                 refit_schedule=lambda _ms, fn: None)
    finally:
        pet_main._refit_after_costume = orig_refit
        pet_main._arm_costume_cover_watchdog = orig_arm
    check("失败后不透明度恢复 1.0", window.windowOpacity(), 1.0)
    check_true("确实先遮后恢复", window.cover_calls[:2] == [0.0, 1.0])


def test_cover_watchdog_force_restores() -> None:
    print("\n[8] 遮罩硬超时兜底：换装卡住 → 强制恢复显示")
    window = _FakeWindow()
    window.setWindowOpacity(0.0)
    cover = {"opacity": 1.0, "was_visible": True, "covered": True}
    fired: list[int] = []

    def _schedule(delay_ms, fn):
        fired.append(int(delay_ms))
        fn()

    pet_main._arm_costume_cover_watchdog(window, cover, delay_ms=5000, schedule=_schedule)
    check("超时毫秒数（下限 1000）", fired, [5000])
    check("超时后强制恢复不透明度", window.windowOpacity(), 1.0)
    check("cover 标记已清", cover["covered"], False)
    # 幂等：恢复过的遮罩再触发一次也不重复改透明度
    before = len(window.cover_calls)
    pet_main._arm_costume_cover_watchdog(window, cover, delay_ms=5000, schedule=_schedule)
    check("已恢复 → 不再注册", len(fired), 1)
    check("已恢复 → 不再改透明度", len(window.cover_calls), before)


def test_pending_costume_drained_after_first_fit() -> None:
    print("\n[9] 首轮裁窗期间排队的换装请求：裁窗结束后必须被执行")
    window = _FakeWindow()
    bridge = _FakeBridge2(ok=True)
    args = SimpleNamespace(models_dir="unused")
    pet_main._PENDING_COSTUME = ("live_event_242_ur", args, None)
    try:
        pet_main._drain_pending_costume(window, bridge, args)
    finally:
        pending_after = pet_main._PENDING_COSTUME
        pet_main._PENDING_COSTUME = ""
    check("排队请求被执行", bridge.switched, ["live_event_242_ur"])
    check("队列已清空", pending_after, "")
    # 没有排队时是空操作
    bridge2 = _FakeBridge2(ok=True)
    pet_main._PENDING_COSTUME = ""
    pet_main._drain_pending_costume(window, bridge2, args)
    check("无排队 → 不换装", bridge2.switched, [])


def _make_spawn_integration(*, inbox=None, models_dir: Path | None = None):
    """装一个只跑 `_spawn_pet` 所需的 Integration（Popen 打成假实现）。"""
    inst = host_integrate.Integration.__new__(host_integrate.Integration)
    inst._stop = asyncio.Event()
    inst.character = "mashiro"
    inst.token = "fake-token"
    inst.costume = ""
    inst.models_dir = str(models_dir or (Path(APP_ROOT) / "resources" / "models_patched"))
    inst._pet_streams = []
    inst.inbox = inbox
    inst._costume_fallback_notified = set()
    inst.pet_command = lambda: ["fake-pet", "--costume", str(inst.costume)]
    return inst


class _FakePopen:
    calls: list[list[str]] = []

    def __init__(self, cmd, **_kw) -> None:
        _FakePopen.calls.append([str(item) for item in cmd])
        self.args = list(cmd)
        self.returncode = None

    def poll(self):
        return None


def test_spawn_skips_crashed_costume() -> None:
    print("\n[10] host 启动/重启 spawn：崩过的服装不再用（守卫在 _data/）")
    with _TempDir() as tmp:
        inbox = _FakeInbox()
        _FakeConfig.store = {"models.active_costume": "live_event_242_ur"}
        orig_cfg = host_integrate.ConfigManager
        orig_popen = host_integrate.subprocess.Popen
        _FakePopen.calls = []
        try:
            host_integrate.ConfigManager = _FakeConfig
            host_integrate.subprocess.Popen = _FakePopen
            with _GuardPathPatch(tmp / "pet_costume_guard.json"):
                host_integrate.save_pet_costume_guard(
                    crash_count=1, last_good_costume="casual",
                    crashed_costume="live_event_242_ur")
                inst = _make_spawn_integration(inbox=inbox)
                inst._spawn_pet()
                check("启动服装回退到上次可用", inst.costume, "casual")
                check_true("Popen 用的是回退服装",
                           _FakePopen.calls and _FakePopen.calls[-1][-1] == "casual")
                check("config active_costume 同步回退",
                      _FakeConfig.store.get("models.active_costume"), "casual")
                check_true("UI 收到系统消息",
                           any("回退" in str(item.get("text") or "") for item in inbox.items))

                # 没有崩溃记录（crash_count=0）→ 保持用户选的服装
                host_integrate.save_pet_costume_guard(crash_count=0, last_good_costume="casual",
                                                      crashed_costume="live_event_242_ur")
                _FakeConfig.store = {"models.active_costume": "live_event_242_ur"}
                inst2 = _make_spawn_integration(inbox=None)
                inst2._spawn_pet()
                check("无崩溃记录 → 保持用户选择", inst2.costume, "live_event_242_ur")
        finally:
            host_integrate.ConfigManager = orig_cfg
            host_integrate.subprocess.Popen = orig_popen


def main() -> int:
    test_guard_file_roundtrip()
    test_resolve_guard_costume()
    test_costume_from_argv()
    test_watchdog_records_and_falls_back()
    test_pet_ready_clears_guard()
    test_spawn_skips_crashed_costume()
    test_switch_costume_post_load_failure_rolls_back()
    test_switch_costume_restores_cover_on_refit_exception()
    test_cover_watchdog_force_restores()
    test_pending_costume_drained_after_first_fit()
    print()
    if FAILS:
        print(f"FAILED {len(FAILS)} 项：")
        for item in FAILS:
            print("  -", item)
        return 1
    print("ALL PASS（task-43 换装崩溃守卫 10/10）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
