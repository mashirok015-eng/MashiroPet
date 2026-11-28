"""task-37 服装切换自证：costume 发现 / 运行时切换（manifest+renderer+executor+常态表情+pet.ready）/
失败回滚 / 持久化 / 右键服装子菜单 / main 换装后重裁窗接线。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_costume_s2.py
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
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

from pet.bridge import PetBridge                       # noqa: E402
from pet.modelinfo import costume_has_model, list_costumes, load_manifest  # noqa: E402
from pet.render.protocol import ModelLoadResult        # noqa: E402
from shared.contracts import Msg                       # noqa: E402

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


@contextmanager
def _safe_temp_dir(prefix: str = "costume-"):
    """临时目录：**不用 tempfile.mkdtemp/TemporaryDirectory** —— 本机 DSH 沙箱下
    mkdtemp 建的目录对进程自身不可写/不可列（WinError 5）；普通 `Path.mkdir()` 可用。"""
    import shutil
    import uuid

    base = Path(APP_ROOT) / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield str(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 临时模型库：最小 model.json（load_manifest 只解析 JSON，不校验 moc 本体）
# --------------------------------------------------------------------------- #
def _write_model_json(costume_dir: Path, motions: list[str], expressions: list[str]) -> None:
    costume_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "model": "mashiro.moc",
        "motions": {name: {"file": f"data/motions/{name}.mtn"} for name in motions},
        "expressions": [{"name": name, "file": f"data/expressions/{name}.exp.json"}
                        for name in expressions],
        "hit_areas_custom": {
            "head_x": [-0.2, 0.2], "head_y": [0.1, 0.4],
            "body_x": [-0.2, 0.2], "body_y": [0.1, 0.7],
        },
    }
    (costume_dir / "model.json").write_text(json.dumps(data), encoding="utf-8")


def _make_models_dir(root: Path, costumes: dict[str, tuple[list[str], list[str]]],
                     *, character: str = "mashiro") -> Path:
    models_dir = root / "models"
    for costume, (motions, expressions) in costumes.items():
        _write_model_json(models_dir / character / costume, motions, expressions)
    return models_dir


class _FakeRenderer:
    """只实现换装链路需要的渲染器接口（load_model / set_expression / 记录）。"""

    def __init__(self, *, fail_paths: set[str] | None = None) -> None:
        self.loaded: list[str] = []
        self.load_calls: list[tuple[str, str, str]] = []
        self.expressions: list[str] = []
        self.fail_paths = {str(p) for p in (fail_paths or set())}
        self.model_backup = ""

    def load_model(self, model_path: str, *, character: str = "", costume: str = ""):
        self.load_calls.append((str(model_path), str(character), str(costume)))
        if str(model_path) in self.fail_paths:
            return ModelLoadResult(ok=False, error="fake: 注入加载失败")
        self.loaded.append(str(model_path))
        return ModelLoadResult(ok=True, model_path=str(model_path),
                               model_format="moc")

    def set_expression(self, name: str) -> bool:
        self.expressions.append(str(name))
        return True


class _OldExecutor:
    def __init__(self) -> None:
        self.reset_calls: list[str] = []

    def reset(self, reason: str = "") -> None:
        self.reset_calls.append(str(reason))


def _make_bridge(renderer, manifest, models_dir: Path, *, persist=True):
    """最小真实 `PetBridge`：只装 switch_costume 需要的字段（不建 bus/线程）。"""
    bridge = PetBridge.__new__(PetBridge)
    bridge.renderer = renderer
    bridge.manifest = manifest
    bridge.models_dir = str(models_dir)
    bridge._loaded_model_path = manifest.model_path if manifest is not None else ""
    bridge._main_thread_id = threading.get_ident()
    bridge._clock = time.monotonic
    bridge._act_schedule = lambda _ms, fn: None
    bridge.executor = _OldExecutor()
    bridge.ready_sent = 0
    bridge.sent: list = []
    bridge._send = lambda env: bridge.sent.append(env)
    bridge.persisted: list[str] = []
    #: persist=True → 记录调用并成功；False → 记录并失败；None → 不覆盖（让真方法走 ConfigManager）
    if persist is True:
        bridge._persist_costume = lambda costume: (
            bridge.persisted.append(str(costume)), True)[1]
    elif persist is False:
        bridge._persist_costume = lambda costume: False
    return bridge


# --------------------------------------------------------------------------- #
# 1) costume 发现
# --------------------------------------------------------------------------- #
def test_list_costumes() -> None:
    with _safe_temp_dir("costume-list-") as tmp:
        root = Path(tmp)
        models_dir = _make_models_dir(root, {
            "casual_winter-2023": (["idle01", "smile01"], ["default", "smile01"]),
            "dream_festival_5_ur": (["idle01", "gacha01", "smile01", "cry03"],
                                    ["default", "smile01", "idle01"]),
        })
        (models_dir / "mashiro" / "broken_no_manifest").mkdir(parents=True)
        _write_model_json(models_dir / "other_char" / "someone_costume", ["idle01"], [])
        check("服装发现（只带清单的目录、按名字排序）",
              list_costumes("mashiro", str(models_dir)),
              ["casual_winter-2023", "dream_festival_5_ur"])
        check("别的角色不算进来", list_costumes("other_char", str(models_dir)),
              ["someone_costume"])
        check("目录不存在 → 空", list_costumes("nobody", str(models_dir)), [])
        check_true("costume_has_model 真", costume_has_model("mashiro", "dream_festival_5_ur",
                                                             str(models_dir)))
        check("costume_has_model 假（无清单目录）",
              costume_has_model("mashiro", "broken_no_manifest", str(models_dir)), False)

        # symlink / junction 服装（Windows 无权限时跳过，不判 FAIL）
        try:
            os.symlink(models_dir / "mashiro" / "casual_winter-2023",
                       models_dir / "mashiro" / "linked_costume",
                       target_is_directory=True)
        except OSError:
            print("  （本机无法建目录 symlink → 跳过 symlink 用例）")
        else:
            check_true("symlink 服装也被发现",
                       "linked_costume" in list_costumes("mashiro", str(models_dir)))


# --------------------------------------------------------------------------- #
# 2) 运行时换装成功：manifest/renderer/executor/常态表情/ready/持久化
# --------------------------------------------------------------------------- #
def test_switch_costume_success() -> None:
    with _safe_temp_dir("costume-switch-") as tmp:
        models_dir = _make_models_dir(Path(tmp), {
            "casual_winter-2023": (["idle01", "smile01", "uziuzi01"],
                                   ["default", "smile01"]),
            "dream_festival_5_ur": (["idle01", "smile01", "gacha01", "cry03", "uziuzi01"],
                                    ["default", "smile01", "idle01"]),
        })
        old_manifest = load_manifest("mashiro", "casual_winter-2023", str(models_dir))
        renderer = _FakeRenderer()
        bridge = _make_bridge(renderer, old_manifest, models_dir)
        old_executor = bridge.executor

        ok, message = bridge.switch_costume("dream_festival_5_ur", str(models_dir))
        check("换装成功", (ok, message), (True, ""))
        check("manifest 换成新服装", bridge.manifest.costume, "dream_festival_5_ur")
        check("manifest 动作表来自新包", len(bridge.manifest.motion_names), 5)
        check("renderer 加载了新模型路径", renderer.loaded[0], bridge.manifest.model_path)
        check("_loaded_model_path 已更新", bridge._loaded_model_path, bridge.manifest.model_path)
        check_true("旧执行器被 reset（作废在飞定时器）", bool(old_executor.reset_calls))
        check_true("换装后重建了执行器", bridge.executor is not old_executor)
        check("新执行器动作表来自新清单", len(bridge.executor._motions), 5)
        check("常态表情重新应用（config pet.idle_expression=smile01 持久）",
              renderer.expressions[-1:] or None, ["smile01"])
        check("持久化 active_costume 被调用", bridge.persisted, ["dream_festival_5_ur"])
        ready = [env for env in bridge.sent if env.type == Msg.PET_READY]
        check("重发了 1 条 pet.ready", len(ready), 1)
        payload = ready[0].payload
        check("ready 带新动作名数量", len(payload.get("motion_names") or []), 5)
        groups = payload.get("motion_groups") or {}
        check_true(f"ready 的 motion_groups 含新动作组（{sorted(groups)}）",
                   "gacha" in groups and "cry" in groups and "idle" in groups)
        check("ready_sent 计数 +1", bridge.ready_sent, 1)

        # 重复选当前服装 → 幂等、不重复加载
        ok2, _ = bridge.switch_costume("dream_festival_5_ur", str(models_dir))
        check("重复选当前服装返回成功", ok2, True)
        check("重复选当前服装不重复 load_model", len(renderer.load_calls), 1)

        # 换回去也正常
        ok3, _ = bridge.switch_costume("casual_winter-2023", str(models_dir))
        check("换回旧服装成功", ok3, True)
        check("换回后 manifest", bridge.manifest.costume, "casual_winter-2023")
        check("换回后动作表", len(bridge.executor._motions), 3)


# --------------------------------------------------------------------------- #
# 3) 失败路径：清单缺失 / 模型加载失败（回滚成功/失败）
# --------------------------------------------------------------------------- #
def test_switch_costume_manifest_missing_keeps_current() -> None:
    with _safe_temp_dir("costume-missing-") as tmp:
        models_dir = _make_models_dir(Path(tmp), {
            "casual_winter-2023": (["idle01", "smile01"], ["default", "smile01"]),
        })
        manifest = load_manifest("mashiro", "casual_winter-2023", str(models_dir))
        renderer = _FakeRenderer()
        bridge = _make_bridge(renderer, manifest, models_dir)

        ok, message = bridge.switch_costume("no_such_costume", str(models_dir))
        check("清单缺失 → 返回 False", ok, False)
        check_true("返回错误说明", bool(message))
        check("保留原 manifest", bridge.manifest.costume, "casual_winter-2023")
        check("没有碰渲染器 load_model", renderer.load_calls, [])
        errors = [env for env in bridge.sent if env.type == Msg.PET_ERROR]
        check("报了一条 pet.error", len(errors), 1)
        check("错误码", errors[0].payload.get("code"), "costume_switch_failed")
        check("非致命（没换成功但不坏进程）", errors[0].payload.get("fatal"), False)


def test_switch_costume_load_failure_rolls_back() -> None:
    with _safe_temp_dir("costume-rollback-") as tmp:
        models_dir = _make_models_dir(Path(tmp), {
            "casual_winter-2023": (["idle01", "smile01"], ["default", "smile01"]),
            "dream_festival_5_ur": (["idle01", "gacha01"], ["default", "smile01"]),
        })
        old_manifest = load_manifest("mashiro", "casual_winter-2023", str(models_dir))
        new_manifest = load_manifest("mashiro", "dream_festival_5_ur", str(models_dir))
        renderer = _FakeRenderer(fail_paths={new_manifest.model_path})
        bridge = _make_bridge(renderer, old_manifest, models_dir)

        ok, message = bridge.switch_costume("dream_festival_5_ur", str(models_dir))
        check("新模型加载失败 → False", ok, False)
        check_true("错误说明含失败原因", "注入加载失败" in message)
        check("保留原 manifest", bridge.manifest.costume, "casual_winter-2023")
        check("先试新模型、再回滚旧模型",
              [call[0] for call in renderer.load_calls],
              [new_manifest.model_path, old_manifest.model_path])
        check("回滚后 _loaded_model_path 指回旧模型",
              bridge._loaded_model_path, old_manifest.model_path)
        errors = [env for env in bridge.sent if env.type == Msg.PET_ERROR]
        check("回滚成功 → pet.error 非致命", errors[-1].payload.get("fatal"), False)
        check("没有重发 ready", [env for env in bridge.sent if env.type == Msg.PET_READY], [])

        # 回滚也失败 → fatal（bridge 已经没模型可用，必须让 host 知道）
        renderer2 = _FakeRenderer(fail_paths={new_manifest.model_path,
                                             old_manifest.model_path})
        bridge2 = _make_bridge(renderer2, old_manifest, models_dir)
        ok2, _ = bridge2.switch_costume("dream_festival_5_ur", str(models_dir))
        check("回滚也失败 → 仍返回 False", ok2, False)
        errors2 = [env for env in bridge2.sent if env.type == Msg.PET_ERROR]
        check("回滚也失败 → fatal=True", errors2[-1].payload.get("fatal"), True)


# --------------------------------------------------------------------------- #
# 4) 持久化：走 shared.config.ConfigManager（锁+原子写）
# --------------------------------------------------------------------------- #
def test_persist_costume_uses_config_manager() -> None:
    import shared.config as config_mod

    calls: list[tuple[str, object]] = []

    class _FakeConfigManager:
        def set(self, key, value):
            calls.append((str(key), value))

    original = config_mod.ConfigManager
    config_mod.ConfigManager = _FakeConfigManager  # type: ignore[assignment]
    try:
        bridge = _make_bridge(_FakeRenderer(), None, Path("unused"), persist=None)
        ok = bridge._persist_costume("dream_festival_5_ur")
        check("持久化成功", ok, True)
        check("写的是 config.models.active_costume",
              calls, [("models.active_costume", "dream_festival_5_ur")])
    finally:
        config_mod.ConfigManager = original  # type: ignore[assignment]

    class _BrokenConfigManager:
        def set(self, key, value):
            raise OSError("disk full")

    config_mod.ConfigManager = _BrokenConfigManager  # type: ignore[assignment]
    try:
        bridge2 = _make_bridge(_FakeRenderer(), None, Path("unused"), persist=None)
        check("持久化失败不抛、返回 False", bridge2._persist_costume("x"), False)
    finally:
        config_mod.ConfigManager = original  # type: ignore[assignment]


# --------------------------------------------------------------------------- #
# 5) 右键「服装」子菜单：文件夹名 + 当前打勾 + 选中回调
# --------------------------------------------------------------------------- #
def _qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _make_menu_window(*, costumes=(), active="", on_switch=None, provider_raises=False):
    from pet.render.stub import StubRenderer
    from pet.window import PetWindow

    app = _qt_app()

    def _provider():
        if provider_raises:
            raise RuntimeError("provider boom")
        return list(costumes), str(active)

    window = PetWindow(
        StubRenderer(),
        bridge=None,
        fit_to_model=False,
        costume_provider=_provider,
        on_switch_costume=on_switch,
        click_schedule=lambda _ms, fn: None,
    )
    return app, window


def test_costume_submenu() -> None:
    selected: list[str] = []
    app, window = _make_menu_window(
        costumes=["casual_winter-2023", "dream_festival_5_ur"],
        active="dream_festival_5_ur",
        on_switch=lambda name: selected.append(str(name)),
    )
    try:
        menu, actions = window._build_context_menu()
        top_labels = [action.text() for action in menu.actions() if not action.isSeparator()]
        check("菜单顶层含「服装」子菜单 + 窗口置顶", top_labels,
              ["隐藏宠物", "打开聊天窗", "记忆库…", "服装",
               "退出（结束宠物进程）", "缩放重置为 100%", "窗口置顶"])
        costume_menu = actions.get("costume_menu")
        check_true("actions 里有 costume_menu", costume_menu is not None)
        sub = costume_menu.actions()
        check("子菜单项名 = 文件夹名", [action.text() for action in sub],
              ["casual_winter-2023", "dream_festival_5_ur"])
        check("当前服装打勾", [action.isChecked() for action in sub], [False, True])
        check("子菜单项都是 checkable", [action.isCheckable() for action in sub],
              [True, True])
        # 选非当前项 → 回调一次
        window._handle_menu_choice(sub[0], actions)
        check("选中服装触发回调", selected, ["casual_winter-2023"])
        # 选当前项也会回调（幂等由 bridge 处理），不崩
        window._handle_menu_choice(sub[1], actions)
        check("选当前服装也回调一次", selected,
              ["casual_winter-2023", "dream_festival_5_ur"])
    finally:
        window.deleteLater()
        app.processEvents()

    # 没有回调 → 只 warning，不崩
    app2, window2 = _make_menu_window(costumes=["a"], active="a", on_switch=None)
    try:
        _menu2, actions2 = window2._build_context_menu()
        window2._handle_menu_choice(actions2["costume_actions"]["a"], actions2)
        check("没有回调时不崩", True, True)
    finally:
        window2.deleteLater()
        app2.processEvents()

    # provider 抛异常 → 菜单仍能构建（只是没有服装子菜单）
    app3, window3 = _make_menu_window(costumes=["a"], active="a", provider_raises=True)
    try:
        menu3, actions3 = window3._build_context_menu()
        labels3 = [action.text() for action in menu3.actions() if not action.isSeparator()]
        check("provider 异常时退回 6 项菜单（无服装子菜单）", labels3,
              ["隐藏宠物", "打开聊天窗", "记忆库…",
               "退出（结束宠物进程）", "缩放重置为 100%", "窗口置顶"])
        check("没有 costume_menu", "costume_menu" in actions3, False)
    finally:
        window3.deleteLater()
        app3.processEvents()


# --------------------------------------------------------------------------- #
# 6) main 接线（task-37/38）：换装后更新动作表 + 排队重裁窗 + 画面遮罩/失败不崩
# --------------------------------------------------------------------------- #
class _FakeBridge:
    def __init__(self, result, manifest_after=None, *, fit_in_progress=False,
                 raises=False):
        self.result = result
        self.manifest = manifest_after
        self.switched: list[tuple[str, str]] = []
        self.fit_in_progress = bool(fit_in_progress)
        self.raises = raises
        self.models_dir = "D:/tmp/models"
        self.bubble = None

    def switch_costume(self, costume, models_dir=""):
        self.switched.append((str(costume), str(models_dir)))
        if self.raises:
            raise RuntimeError("switch boom")
        return self.result


class _FakeWidget:
    """最小渲染控件：只给 `_restore_scale_after_costume` 读画布宽高。"""

    def __init__(self, window) -> None:
        self._window = window

    def width(self) -> int:
        return int(400 * float(self._window.scale))

    def height(self) -> int:
        return int(500 * float(self._window.scale))


class _FakeWindow:
    def __init__(self) -> None:
        self.motion_names = ["old_motion"]
        self.idle_motion = "old_idle"
        self.fit_to_model = True
        self.base_canvas = (400, 500)
        self._fitted = True
        self._base_fit = {"bbox": [1, 2, 3, 4]}
        self._opacity = 1.0
        self._visible = True
        self.style_calls = 0
        self.scale = 2.5
        self.scale_user_epoch = 0
        self.renderer = SimpleNamespace(widget=_FakeWidget(self))
        self.applied_scales: list[tuple[float, bool]] = []

    def windowOpacity(self):
        return self._opacity

    def setWindowOpacity(self, value):
        self._opacity = float(value)

    def isVisible(self):
        return self._visible

    def _apply_win32_window_style(self):
        self.style_calls += 1

    def apply_scale(self, scale, *, force: bool = False, anchor_global=None):
        self.applied_scales.append((float(scale), bool(force)))
        self.scale = float(scale)
        return {"ok": True, "scale": self.scale}


def test_main_switch_costume_helper() -> None:
    from pet import main as pet_main

    scheduled: list[int] = []
    schedule = lambda delay_ms, fn: scheduled.append(int(delay_ms))  # noqa: E731

    new_manifest = SimpleNamespace(
        character="mashiro", costume="dream_festival_5_ur", model_format="moc",
        motion_names=("idle01", "smile01", "gacha01"),
        motion_groups={"idle": ["idle01"], "smile": ["smile01"], "gacha": ["gacha01"]},
    )
    args = SimpleNamespace(models_dir="D:/tmp/models")
    pet_main._PENDING_COSTUME = None

    # 成功：更新窗口动作表 + 排队重裁窗 + 清旧 fit 状态 + 换装期间遮罩
    window = _FakeWindow()
    bridge = _FakeBridge((True, ""), manifest_after=new_manifest)
    pet_main._switch_costume(window, bridge, "dream_festival_5_ur", args,
                             refit_schedule=schedule)
    check("bridge.switch_costume 被调用", bridge.switched,
          [("dream_festival_5_ur", "D:/tmp/models")])
    check("窗口动作表换成新清单代表动作（按组名排序）", window.motion_names,
          ["gacha01", "idle01", "smile01"])
    check("窗口 idle_motion 更新", window.idle_motion, "idle01")
    check("清掉旧 _fitted", window._fitted, False)
    check("清掉旧 _base_fit", window._base_fit, None)
    check("按 moc 更新 base_canvas 高度", window.base_canvas, (400, 500))
    check("排队重裁窗（120ms）", scheduled, [120])
    check("重裁窗完成前画面被遮住（opacity=0）", window._opacity, 0.0)

    # 遮罩恢复（模拟 fit 结束回调）
    pet_main._end_costume_cover(window, {"opacity": 1.0, "covered": True, "was_visible": True})
    check("遮罩恢复 opacity=1", window._opacity, 1.0)
    check_true("恢复时重新断言窗口样式（置顶）", window.style_calls >= 1)

    # 失败：不碰窗口动作表、不排队、遮罩恢复、不崩
    window2 = _FakeWindow()
    bridge2 = _FakeBridge((False, "boom"))
    pet_main._switch_costume(window2, bridge2, "bad", args, refit_schedule=schedule)
    check("失败时窗口动作表不动", window2.motion_names, ["old_motion"])
    check("失败时不排队重裁窗", scheduled, [120])
    check("失败后画面恢复（不遮）", window2._opacity, 1.0)

    # 异常（fake renderer 抛错）也绝不能打死 pet
    window3 = _FakeWindow()
    bridge3 = _FakeBridge((False, ""), raises=True)
    pet_main._switch_costume(window3, bridge3, "boom", args, refit_schedule=schedule)
    check("换装异常被吞掉、窗口动作表不动", window3.motion_names, ["old_motion"])
    check("换装异常后画面恢复", window3._opacity, 1.0)

    # moc3 模型 → 基础画布高度 800
    window4 = _FakeWindow()
    moc3_manifest = SimpleNamespace(
        character="mashiro", costume="c", model_format="moc3",
        motion_names=("idle01",), motion_groups={"idle": ["idle01"]},
    )
    pet_main._refit_after_costume(window4, _FakeBridge((True, ""), manifest_after=moc3_manifest),
                                  schedule=schedule)
    check("moc3 → 基础画布高度 800", window4.base_canvas, (400, 800))


def test_switch_costume_deferred_while_fit_in_progress() -> None:
    """task-38：fit 扫描期间收到换装请求 → 排队（不交叉 load_model/fit），等 fit 结束再切。"""
    from pet import main as pet_main

    scheduled: list[int] = []
    schedule = lambda delay_ms, fn: scheduled.append(int(delay_ms))  # noqa: E731
    args = SimpleNamespace(models_dir="D:/tmp/models")
    pet_main._PENDING_COSTUME = None
    manifest = SimpleNamespace(character="mashiro", costume="new", model_format="moc",
                               motion_names=("idle01",), motion_groups={"idle": ["idle01"]})
    window = _FakeWindow()
    bridge = _FakeBridge((True, ""), manifest_after=manifest, fit_in_progress=True)
    pet_main._switch_costume(window, bridge, "new", args, refit_schedule=schedule)
    check("fit 期间不立即换装", bridge.switched, [])
    check("请求被排队", pet_main._PENDING_COSTUME[:1], ("new",))
    pet_main._PENDING_COSTUME = None

    # fit 结束后再点 → 立即执行
    bridge2 = _FakeBridge((True, ""), manifest_after=manifest)
    window2 = _FakeWindow()
    pet_main._switch_costume(window2, bridge2, "new", args, refit_schedule=schedule)
    check("fit 结束后立即换装", bridge2.switched, [("new", "D:/tmp/models")])
    pet_main._PENDING_COSTUME = None


def test_costume_cover_helpers() -> None:
    """task-38：换装/重裁期间的画面遮罩可正确开始与恢复。"""
    from pet import main as pet_main

    window = _FakeWindow()
    state = pet_main._begin_costume_cover(window)
    check("遮罩开始后 opacity=0", window._opacity, 0.0)
    check_true("遮罩状态记录了原 opacity", state.get("covered") is True)
    pet_main._end_costume_cover(window, state)
    check("遮罩恢复 opacity=1", window._opacity, 1.0)
    check_true("恢复时重新断言样式（置顶）", window.style_calls >= 1)


# --------------------------------------------------------------------------- #
# 7b) task-40：换装后保持用户缩放（host pet.view 旧快照不能把模型改小）
# --------------------------------------------------------------------------- #
def test_restore_scale_after_costume() -> None:
    """task-40：换装重裁窗结束后恢复换装前缩放；用户中途主动改则用户优先。"""
    from pet import main as pet_main

    bridge = _FakeBridge((True, ""))

    # ① 本来就一致 → 不重复 apply（避免多余重裁）
    w1 = _FakeWindow()
    w1.scale = 2.5
    pet_main._restore_scale_after_costume(w1, bridge, 2.5, 0)
    check("缩放本来就一致 → 不重复 apply", w1.applied_scales, [])

    # ② host 旧 pet.view(scale=1.0) 已把画布改小（真机 12:21：window.scale 还是 2.5 但 canvas 变小）
    w2 = _FakeWindow()
    w2.scale = 2.5
    w2.renderer = SimpleNamespace(
        widget=SimpleNamespace(width=lambda: 400, height=lambda: 500))   # 画布被 host 改小
    pet_main._restore_scale_after_costume(w2, bridge, 2.5, 0)
    check("scale 一致但画布被改小 → 仍 force 恢复",
          w2.applied_scales, [(2.5, True)])
    check("恢复后 scale", w2.scale, 2.5)

    # ③ window.scale 也被覆盖成 1.0（bridge apply_view 改画布）→ 恢复
    w3 = _FakeWindow()
    w3.scale = 1.0
    pet_main._restore_scale_after_costume(w3, bridge, 2.5, 0)
    check("window.scale 被覆盖 → force 恢复", w3.applied_scales, [(2.5, True)])

    # ④ 换装期间用户自己 Ctrl+滚轮改过（epoch 变化）→ 以用户为准，不覆盖
    w4 = _FakeWindow()
    w4.scale = 1.0
    w4.scale_user_epoch = 3
    pet_main._restore_scale_after_costume(w4, bridge, 2.5, 0)
    check("用户中途改缩放 → 不覆盖", w4.applied_scales, [])


def test_switch_costume_records_scale_before() -> None:
    """task-40：`_switch_costume` 把换装前 scale 传给重裁窗收尾逻辑。"""
    from pet import main as pet_main

    captured: dict = {}
    original = pet_main._refit_after_costume

    def _fake_refit(window, bridge, *, schedule=None, cover=None,
                    scale_before=None, scale_epoch_before=0, previous=None,
                    wait_stable=None):
        captured.update(scale_before=scale_before,
                        scale_epoch_before=scale_epoch_before, cover=cover,
                        previous=previous)

    pet_main._refit_after_costume = _fake_refit
    try:
        window = _FakeWindow()
        window.scale = 2.5
        manifest = SimpleNamespace(character="mashiro", costume="c", model_format="moc",
                                   motion_names=("idle01",),
                                   motion_groups={"idle": ["idle01"]})
        bridge = _FakeBridge((True, ""), manifest_after=manifest)
        args = SimpleNamespace(models_dir="D:/tmp/models")
        pet_main._PENDING_COSTUME = None
        pet_main._switch_costume(window, bridge, "c", args,
                                 refit_schedule=lambda _ms, _fn: None)
        check("换装记录 scale_before", captured.get("scale_before"), 2.5)
        check("换装记录 scale_user_epoch", captured.get("scale_epoch_before"), 0)
        check_true("换装记录 cover 状态", captured.get("cover") is not None)
    finally:
        pet_main._refit_after_costume = original
        pet_main._PENDING_COSTUME = None


def test_switch_three_times_scale_stable() -> None:
    """task-40：连续切 3 个服装（每次都模拟 host 旧 pet.view 把画布改小）→ 缩放始终 2.5。"""
    from pet import main as pet_main

    window = _FakeWindow()
    bridge = _FakeBridge((True, ""))
    for idx in range(3):
        window.scale = 1.0            # 模拟 host 每次 ready 回放旧 scale
        window.renderer = SimpleNamespace(
            widget=SimpleNamespace(width=lambda: 400, height=lambda: 500))
        pet_main._restore_scale_after_costume(window, bridge, 2.5, 0)
        check(f"第 {idx + 1} 次换装后缩放仍 2.5", window.scale, 2.5)
    check("连续 3 次都 force 恢复", len(window.applied_scales), 3)


def test_host_fresh_pet_scale() -> None:
    """task-40：host 发 pet.view 前从磁盘重读 pet.scale（不用启动快照）。"""
    import host.integrate as host_integrate

    class _StaleCfg:
        def get(self, key, default=None):
            return 1.0 if key == "pet.scale" else default

    class _FreshConfigManager:
        def get(self, key, default=None):
            return 3.0 if key == "pet.scale" else default

    class _BrokenConfigManager:
        def __init__(self):
            raise OSError("no config")

    fake_self = SimpleNamespace(cfg=_StaleCfg())
    original = host_integrate.ConfigManager
    host_integrate.ConfigManager = _FreshConfigManager       # type: ignore[assignment]
    try:
        check("host 用磁盘新值（不用启动快照 1.0）",
              host_integrate.Integration._fresh_pet_scale(fake_self), 3.0)
    finally:
        host_integrate.ConfigManager = original              # type: ignore[assignment]

    host_integrate.ConfigManager = _BrokenConfigManager      # type: ignore[assignment]
    try:
        check("读盘失败 → 退回内存快照",
              host_integrate.Integration._fresh_pet_scale(fake_self), 1.0)
    finally:
        host_integrate.ConfigManager = original              # type: ignore[assignment]


# --------------------------------------------------------------------------- #
# 7) junction 模型路径（task-38 根因修复）
# --------------------------------------------------------------------------- #
def test_junction_model_path_allowed() -> None:
    """junction 服装（真实目标在 models_dir 外）可通过路径校验；越权/父级逃逸仍拒绝。

    - `resources/models_patched` 下很多服装是 Windows junction，真实目标在 dig/models；
      `_safe_model_file_path` 以前只按 resolve() 比白名单 → 拒绝 → pet 崩溃；
    - 现在允许「词法路径在可信模型根内」，但绝对越权路径 / 不在白名单的 junction 仍拒绝。
    """
    import subprocess

    # 移植件用平铺 import（`from live2d_lua_source_patch import ...`），需要把 pet/render 加进 sys.path
    render_dir = str(APP_ROOT / "pet" / "render")
    if render_dir not in sys.path:
        sys.path.insert(0, render_dir)
    from pet.render import live2d_lua_adapter_base as adapter

    models_patched = APP_ROOT / "resources" / "models_patched"
    data_models = APP_ROOT / "_data" / "models"
    target = models_patched / "mashiro" / "casual_winter-2023"
    junction = data_models / "mashiro" / "_s2_test_junction"
    if not target.exists():
        check_true(f"跳过：目标模型不存在 {target}", True)
        return
    subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True, check=False)
    junction.parent.mkdir(parents=True, exist_ok=True)
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)],
                          capture_output=True, text=True, check=False)
    if made.returncode != 0 or not (junction / "model.json").exists():
        print("  （本机无法建 junction → 跳过 junction 用例）")
        return
    try:
        resolved = adapter._safe_model_file_path(junction / "model.json")
        check_true("junction 路径通过校验", resolved.is_file())
        check_true("junction 解析到真实目标",
                   str(resolved).lower().startswith(str(target.resolve()).lower()))
        # 越权路径仍拒绝
        rejected = False
        try:
            adapter._safe_model_file_path("C:/Windows/win.ini")
        except ValueError:
            rejected = True
        check("绝对越权路径仍拒绝", rejected, True)
        # 普通真实目录（配置的 models_dir 内）也允许
        check_true("普通真实目录仍通过",
                   adapter._safe_model_file_path(target / "model.json").is_file())
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True, check=False)
    check("临时 junction 已删除", junction.exists(), False)


# --------------------------------------------------------------------------- #
# 8) 常态置顶（task-38 ②）
# --------------------------------------------------------------------------- #
def test_always_on_top_flags_and_toggle() -> None:
    """窗口创建即置顶；resize/换装/fit 后 flag 保持；菜单「窗口置顶」可切换并回调持久化。"""
    from PySide6.QtCore import Qt

    from pet.render.stub import StubRenderer
    from pet.window import PetWindow

    app = _qt_app()
    saved: list[bool] = []
    window = PetWindow(
        StubRenderer(),
        bridge=None,
        fit_to_model=False,
        always_on_top=True,
        on_always_on_top_changed=lambda enabled: saved.append(bool(enabled)),
        click_schedule=lambda _ms, fn: None,
    )
    try:
        check_true("创建时带 WindowStaysOnTopHint",
                   bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        menu, actions = window._build_context_menu()
        item = actions.get("always_on_top")
        check_true("菜单有「窗口置顶」", item is not None)
        check("置顶菜单项可勾选", bool(item.isCheckable()), True)
        check("置顶菜单项当前打勾", bool(item.isChecked()), True)
        # 模拟 fit/缩放后的窗口尺寸变化 → flag 不能丢
        window.resize(300, 400)
        check_true("resize 后仍置顶",
                   bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        # 菜单切换 → 关闭置顶 + 回调持久化
        window._handle_menu_choice(item, actions)
        check("切换后 always_on_top=False", window.always_on_top, False)
        check_true("关闭后 flag 清掉",
                   not bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        check("持久化回调收到 False", saved, [False])
        # 再开回来
        window.set_always_on_top(True)
        check("恢复后 always_on_top=True", window.always_on_top, True)
        check_true("恢复后 flag 回来了",
                   bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        check("持久化回调收到 True", saved, [False, True])
        # 重裁窗后（换装路径）仍置顶
        window.resize(320, 420)
        window.setWindowOpacity(1.0)
        check_true("重裁窗尺寸变化后仍置顶",
                   bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
    finally:
        window.deleteLater()
        app.processEvents()


def test_always_on_top_persist_helper() -> None:
    """task-38 ②：菜单切换置顶 → 写回 config `pet.always_on_top`（重启后 main 读同一键）。"""
    from pet import main as pet_main

    class _FakeCfg:
        def __init__(self):
            self.sets: list[tuple[str, object]] = []

        def set(self, key, value):
            self.sets.append((str(key), value))

    cfg = _FakeCfg()
    pet_main._save_always_on_top(cfg, False)
    pet_main._save_always_on_top(cfg, True)
    check("置顶持久化写入 config.pet.always_on_top", cfg.sets,
          [("pet.always_on_top", False), ("pet.always_on_top", True)])

    class _BrokenCfg:
        def set(self, key, value):
            raise OSError("disk full")

    pet_main._save_always_on_top(_BrokenCfg(), True)   # 写失败不能抛
    check("置顶持久化失败不抛（进程存活）", True, True)


# --------------------------------------------------------------------------- #
# 10) task-41：换模闪烁 —— 连续成功帧门闩 / 过渡抑制上限 / 超限回滚
# --------------------------------------------------------------------------- #
def test_draw_failure_suppression_bounded() -> None:
    """task-41：过渡期抑制只限「换模未稳定」阶段，且有硬上限（超限必须恢复告警）。"""
    render_dir = str(APP_ROOT / "pet" / "render")
    if render_dir not in sys.path:
        sys.path.insert(0, render_dir)
    from pet.render.live2d_widget_base import draw_failure_should_suppress

    check("过渡中（未到上限）→ 抑制",
          draw_failure_should_suppress(100.0, in_transition=True, until_stable=True,
                                       deadline=200.0), True)
    check("稳定前（until_stable）→ 抑制",
          draw_failure_should_suppress(100.0, in_transition=False, until_stable=True,
                                       deadline=200.0), True)
    check("已稳定且不在过渡 → 不抑制（正常报错/熔断）",
          draw_failure_should_suppress(100.0, in_transition=False, until_stable=False,
                                       deadline=200.0), False)
    check("超过硬上限 → 不抑制（不能永久吞错）",
          draw_failure_should_suppress(250.0, in_transition=True, until_stable=True,
                                       deadline=200.0), False)


class _FakeGateWidget:
    """门闩用最小 widget：is_display_stable 由 successes/suppress 决定。"""

    def __init__(self, needed: int, fail_every: int = 0) -> None:
        self.needed = int(needed)
        self.fail_every = int(fail_every)
        self.calls = 0
        self.successes = 0
        self.suppress = True

    def is_display_stable(self, frames: int | None = None) -> bool:
        need = int(frames if frames is not None else self.needed)
        return (not self.suppress) and self.successes >= need


class _FakeGateRenderer:
    def __init__(self, widget: _FakeGateWidget) -> None:
        self.widget = widget

    def process_events(self) -> None:
        self.widget.calls += 1
        if self.widget.fail_every and self.widget.calls % self.widget.fail_every == 0:
            self.widget.successes = 0          # 周期性 draw failed 打断连续成功帧
            return
        self.widget.successes += 1
        if self.widget.successes >= self.widget.needed:
            self.widget.suppress = False


def test_wait_display_stable_gate() -> None:
    """task-41：连续成功帧门闩 —— 稳定返回 True；持续失败超时返回 False。"""
    from pet import main as pet_main

    widget = _FakeGateWidget(needed=5)
    renderer = _FakeGateRenderer(widget)
    window = SimpleNamespace(renderer=renderer)
    ok = pet_main._wait_display_stable(window, frames=5, timeout=1.0)
    check("连续成功 5 帧 → 稳定", ok, True)
    check_true("门闩确实等待了若干帧", widget.calls >= 5)

    # 每帧都失败（successes 反复清零）→ 超时不稳定
    widget2 = _FakeGateWidget(needed=5, fail_every=1)
    renderer2 = _FakeGateRenderer(widget2)
    window2 = SimpleNamespace(renderer=renderer2)
    ok2 = pet_main._wait_display_stable(window2, frames=5, timeout=0.15)
    check("持续 draw failed → 门闩超时不稳定", ok2, False)
    check_true("超时前尝试过多帧", widget2.calls >= 2)

    # 桩渲染器没有 widget → 视为稳定（兼容 headless/Stub）
    check("没有渲染控件 → 直接稳定", pet_main._wait_display_stable(
        SimpleNamespace(renderer=SimpleNamespace()), frames=5, timeout=0.05), True)


def test_finish_costume_refit_gate_and_rollback() -> None:
    """task-41：fit 收尾 —— 稳定才恢复显示；不稳定则回滚旧服装并提示。"""
    from pet import main as pet_main

    new_manifest = SimpleNamespace(character="mashiro", costume="newc",
                                   model_format="moc", motion_names=("idle01",),
                                   motion_groups={"idle": ["idle01"]})
    old_manifest = SimpleNamespace(character="mashiro", costume="oldc",
                                   model_format="moc", motion_names=("idle01",),
                                   motion_groups={"idle": ["idle01"]})
    args = SimpleNamespace(models_dir="D:/tmp/models")
    scheduled: list[int] = []
    schedule = lambda ms, fn: scheduled.append(int(ms))  # noqa: E731

    # ① 稳定 → 恢复显示，不回滚
    window = _FakeWindow()
    window._opacity = 0.0                                   # 遮罩中
    bridge = _FakeBridge((True, ""), manifest_after=new_manifest)
    pet_main._PENDING_COSTUME = None
    pet_main._finish_costume_refit(
        window, bridge, new_manifest, {"opacity": 1.0, "covered": True, "was_visible": True},
        2.5, 0, "ok", previous=("oldc", args, schedule),
        wait_stable=lambda _w: True)
    check("稳定 → 恢复显示 opacity=1", window._opacity, 1.0)
    check("稳定 → 不回滚（没有第二次 switch）", bridge.switched, [])

    # ② 不稳定 → 回滚旧服装（旧服装 switch 被调用）+ 恢复显示 + 气泡提示
    window2 = _FakeWindow()
    window2._opacity = 0.0
    bridge2 = _FakeBridge((True, ""), manifest_after=old_manifest)
    pet_main._PENDING_COSTUME = None
    pet_main._finish_costume_refit(
        window2, bridge2, new_manifest, {"opacity": 1.0, "covered": True, "was_visible": True},
        2.5, 0, "ok", previous=("oldc", args, schedule),
        wait_stable=lambda _w: False)
    check("不稳定 → 回滚到旧服装", [c for c, _ in bridge2.switched], ["oldc"])
    check("不稳定 → 回滚换装已接管遮罩（回滚完成前保持隐藏）", window2._opacity, 0.0)
    check("不稳定 → 回滚换装也排队了重裁窗", scheduled or None, [120])

    # ③ 没有旧服装可回滚 → 不崩，仅恢复显示
    window3 = _FakeWindow()
    window3._opacity = 0.0
    bridge3 = _FakeBridge((True, ""), manifest_after=new_manifest)
    pet_main._PENDING_COSTUME = None
    pet_main._finish_costume_refit(
        window3, bridge3, new_manifest, {"opacity": 1.0, "covered": True, "was_visible": True},
        2.5, 0, "ok", previous=None, wait_stable=lambda _w: False)
    check("无旧服装回滚 → 不崩、恢复显示", window3._opacity, 1.0)


def main() -> int:
    logging.disable(logging.NOTSET)
    logging.getLogger().setLevel(logging.CRITICAL)
    logging.getLogger("pet").setLevel(logging.INFO)
    logging.getLogger("pet").disabled = False
    test_list_costumes()
    test_switch_costume_success()
    test_switch_costume_manifest_missing_keeps_current()
    test_switch_costume_load_failure_rolls_back()
    test_persist_costume_uses_config_manager()
    test_costume_submenu()
    test_main_switch_costume_helper()
    test_switch_costume_deferred_while_fit_in_progress()
    test_costume_cover_helpers()
    test_restore_scale_after_costume()
    test_switch_costume_records_scale_before()
    test_switch_three_times_scale_stable()
    test_host_fresh_pet_scale()
    test_junction_model_path_allowed()
    test_always_on_top_flags_and_toggle()
    test_always_on_top_persist_helper()
    test_draw_failure_suppression_bounded()
    test_wait_display_stable_gate()
    test_finish_costume_refit_gate_and_rollback()
    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("costume switch self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
