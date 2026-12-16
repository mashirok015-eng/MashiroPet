"""D-049 回归：启动缩放≠1 的 fit 竞态（**不弹窗、不需要 GL**）。

真机 bug（HANDOVER-S2 §4）：`config pet.scale` ≠ 1 时启动，`pet/main.py` 的裁窗扫描
（并集 bbox 要播 14+ 个动作，3–7 s）期间 host 会下发 `pet.view(scale=…)`；
`renderer.set_view` 立刻 `widget.resize(801×1001)` 把扫描画布从 400×500 改大 →
扫描量到的 bbox 与 `canvas_size` 不同源 → `set_base_fit` 记录错比例 →
窗口只显示模型的 1/4。

修复（`pet/main.py::_fit_once` + `pet/bridge.py` 门闩）：
1. `bridge.begin_fit()/end_fit()`：fit 期间 `pet.view` 只暂存，**不许改画布**；
2. `set_base_fit` 用**实测** `renderer.widget.size()` 当画布；≠ 基础画布 → warning + retry；
3. `fit_cache` 读取时校验 bbox 落在基础画布内（脏数据 → 丢弃重扫并在成功后覆写）。

本文件用「模拟渲染器 + 模拟窗口 + **真 PetBridge**」把时序钉死：
- A. 启动 scale=1.7212 + 扫描期间 host 反复下发同 scale ViewParams →
  窗口 290×496 / offset(88,373) / bbox=scale_bbox(基础 bbox) / 画布 688×861；
- B. 启动 scale=1.0 → 窗口 175×295 / offset(48,213) 不变、不调 apply_scale；
- C. 脏 cache（2× bbox 挂在 400×500 key 下）→ 丢弃重扫并覆写正确值；
- D. 扫描期间画布被别的路径改掉（模拟 Ctrl+滚轮）→ 本次作废 retry（不写 base_fit）；
- E. 门闩单元：fit 期间 `pet.view` 不碰 renderer，end_fit 才应用。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_fit_race_s2.py
"""

from __future__ import annotations

import json
import sys
import uuid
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


#: 真机 `_data/fit_cache.json` 里的基础（1×）并集 bbox（casual_winter-2023）。
BASE_BBOX = (56, 221, 215, 500)
BASE_CANVAS = (400, 500)
FIT_MARGIN = 8


class _FakeWidget:
    """只提供 `width/height/model` 三个属性（fit 逻辑只读这些）。"""

    def __init__(self) -> None:
        self._w, self._h = BASE_CANVAS
        self.model = object()

    def width(self) -> int:
        return int(self._w)

    def height(self) -> int:
        return int(self._h)


class _FakeRenderer:
    """模拟真渲染器的相关语义：

    - `resize`：改画布尺寸；
    - `set_view(scale=…)`：**真实现会立刻 resize**（`int(400*scale)` 截断）→ 这就是竞态源；
    - `motion_union_bbox()`：在**当前画布**上量 bbox（真机实测与画布等比 ±1px）。
    """

    def __init__(self) -> None:
        self.widget = _FakeWidget()
        self.resize_calls: list[tuple[int, int]] = []
        self.view_calls: list = []
        #: 「扫描期间」回调（模拟 host 的 pet.view 在这几秒里到达 / 别的路径改画布）
        self.scan_pump = None

    def resize(self, width: int, height: int) -> None:
        self.resize_calls.append((int(width), int(height)))
        self.widget._w, self.widget._h = int(width), int(height)

    def process_events(self) -> None:
        pass

    def set_view(self, view) -> None:
        self.view_calls.append(view)
        if view.scale is not None:
            self.resize(int(400 * float(view.scale)), int(500 * float(view.scale)))

    def _bbox_now(self):
        width, height = self.widget.width(), self.widget.height()
        sx, sy = width / BASE_CANVAS[0], height / BASE_CANVAS[1]
        return (round(BASE_BBOX[0] * sx), round(BASE_BBOX[1] * sy),
                round(BASE_BBOX[2] * sx), round(BASE_BBOX[3] * sy))

    def motion_union_bbox(self, motion_names, *, per_motion_s: float = 0.5, idle_motion: str = ""):
        return {"bbox": self._bbox_now(), "sampled": len(list(motion_names)),
                "per_motion_s": per_motion_s}

    def model_bbox(self):
        return self._bbox_now()


class _FakeWindow:
    """模拟 `PetWindow` 里 fit 相关的那几个方法（窗口尺寸公式与真实一致：bbox + 2×margin）。"""

    def __init__(self, renderer: _FakeRenderer, *, scale: float) -> None:
        self.renderer = renderer
        self.base_canvas = BASE_CANVAS
        self.fit_to_model = True
        self.fit_margin_px = FIT_MARGIN
        self.scale = float(scale)
        self.base_fit: dict | None = None
        self.crop: dict | None = None
        self.fit_calls: list[dict] = []
        self.scale_calls: list[tuple[float, bool]] = []
        self._window = BASE_CANVAS

    def _crop_from_bbox(self, bbox, canvas_size) -> dict:
        left, upper, right, lower = (int(v) for v in bbox)
        width = max(1, (right - left) + self.fit_margin_px * 2)
        height = max(1, (lower - upper) + self.fit_margin_px * 2)
        return {"canvas_size": tuple(int(v) for v in canvas_size),
                "window_size": (width, height),
                "offset": (left - self.fit_margin_px, upper - self.fit_margin_px),
                "bbox": (left, upper, right, lower)}

    def fit_window_to_model(self, *, use_union: bool = True, per_motion_s: float = 0.3,
                            bbox_override=None) -> dict:
        # 真实现：**入口**就抓 canvas_size，然后扫描（扫描期间会泵事件）
        canvas_entry = (self.renderer.widget.width(), self.renderer.widget.height())
        self.fit_calls.append({"use_union": bool(use_union), "bbox_override": bbox_override})
        if self.renderer.scan_pump is not None:
            pump = self.renderer.scan_pump
            self.renderer.scan_pump = None
            pump()                                     # ← 扫描期间：host view / 滚轮改画布
        if bbox_override:
            bbox = tuple(int(v) for v in bbox_override)
        else:
            bbox = tuple(self.renderer.motion_union_bbox((), per_motion_s=per_motion_s)["bbox"])
        crop = self._crop_from_bbox(bbox, canvas_entry)
        self.crop = crop
        return {"ok": True, "bbox": bbox, "canvas_size": canvas_entry,
                "window_before": self._window, "window_after": crop["window_size"],
                "offset": crop["offset"],
                "model_height_screen": bbox[3] - bbox[1],
                "widget_moved_to": (-crop["offset"][0], -crop["offset"][1]),
                "union": {}}

    def set_base_fit(self, bbox, canvas_size) -> None:
        self.base_fit = {"bbox": tuple(int(v) for v in bbox),
                         "canvas": (int(canvas_size[0]), int(canvas_size[1]))}

    def apply_scale(self, scale, *, anchor_global=None, force: bool = False) -> dict:
        from pet.scale import canvas_for_scale, clamp_scale, scale_bbox

        if self.base_fit is None:
            return {"ok": False, "reason": "no base fit"}
        self.scale_calls.append((float(scale), bool(force)))
        new_canvas = canvas_for_scale(scale, base=self.base_canvas)
        self.renderer.resize(*new_canvas)
        scaled = scale_bbox(self.base_fit["bbox"], self.base_fit["canvas"], new_canvas)
        crop = self._crop_from_bbox(scaled, new_canvas)
        self.crop = crop
        self._window = crop["window_size"]
        self.scale = clamp_scale(scale)
        return {"ok": True, "scale": self.scale, "canvas_size": new_canvas,
                "window_size": crop["window_size"], "offset": crop["offset"],
                "bbox": scaled}


# --------------------------------------------------------------------------- #
# 公共脚手架：真 PetBridge（门闩/生命周期是真的）+ 临时 fit_cache（不碰用户文件）
# --------------------------------------------------------------------------- #
def _noop_loop():
    return type("_L", (), {"name": "noop", "start": lambda s: None,
                           "spawn": lambda s, c: None, "submit": lambda s, c: None,
                           "stop": lambda s: None})()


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


def _setup(*, scale: float):
    from pet.bridge import PetBridge

    manifest = _load_test_manifest()
    renderer = _FakeRenderer()
    window = _FakeWindow(renderer, scale=scale)
    bridge = PetBridge(
        client=type("_C", (), {"inbox": None, "connected": None})(),
        renderer=renderer,
        manifest=manifest,
        loop=_noop_loop(),
        act_schedule=lambda delay_ms, fn: None,
    )
    bridge._send = lambda env: None                    # 测试不发总线
    return window, renderer, bridge, manifest


class _TempCache:
    """把 `pet.main._fit_cache_path()` 临时指向一个空文件（不碰真机 fit_cache.json）。"""

    def __enter__(self):
        import pet.main as mainmod

        self.mainmod = mainmod
        self.old = mainmod._fit_cache_path
        # ⚠️ 本机的 `tempfile.gettempdir()` 落库到 cwd（app/），会污染 git status；
        # 显式放 `app/.s2-tmp/`（本地临时目录），退出时删掉。
        # ⚠️ 也不能用 `tempfile.mkdtemp`：本机 DSH 沙箱下 mkdtemp 建的目录对进程自身
        # 不可写/不可列（WinError 5）；普通 `Path.mkdir()` 可用。
        base = Path(APP_ROOT) / ".s2-tmp"
        base.mkdir(parents=True, exist_ok=True)
        self.dir = base / f"fit-cache-{uuid.uuid4().hex[:12]}"
        self.dir.mkdir()
        self.path = self.dir / "fit_cache.json"
        mainmod._fit_cache_path = lambda: self.path
        return self

    def __exit__(self, *exc):
        import shutil

        self.mainmod._fit_cache_path = self.old
        shutil.rmtree(self.dir, ignore_errors=True)
        return False

    def read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))


def _cache_key(manifest) -> str:
    """**旧格式** key（无指纹）：用于「脏缓存」注入用例。"""
    return f"{manifest.model_path}|{BASE_CANVAS[0]}x{BASE_CANVAS[1]}"


def _cache_lookup(cache, manifest):
    """读 cache 里这套模型当前生效的 bbox（task-2 起 key 带模型内容指纹；兼容旧 key）。"""
    import pet.main as mainmod

    data = cache.read()
    fingerprint = mainmod._model_fingerprint(manifest)
    key = mainmod._fit_cache_key(manifest, BASE_CANVAS, fingerprint)
    if key in data:
        return data[key]
    return data.get(_cache_key(manifest))


def _host_view_during_scan(bridge, *, scale: float, times: int = 3):
    """构造「扫描期间 host 反复下发同 scale ViewParams」的注入器（走真 bridge.pump）。"""
    from shared import contracts

    def _inject() -> None:
        for _ in range(times):
            bridge.mailbox.put(contracts.pet_view(scale=scale, fps=60, click_through=True))
        bridge.pump()

    return _inject


# --------------------------------------------------------------------------- #
# A. 启动 scale=1.7212 + host 在 fit 期间反复下发同 scale 的 ViewParams
# --------------------------------------------------------------------------- #
def test_fit_race_with_host_views() -> None:
    from pet.main import _fit_once
    from pet.scale import canvas_for_scale, scale_bbox

    with _TempCache() as cache:
        window, renderer, bridge, manifest = _setup(scale=1.7212)
        renderer.scan_pump = _host_view_during_scan(bridge, scale=1.7212)

        status = _fit_once(window, bridge, per_motion_s=0.5)

        check("裁窗成功", status, "ok")
        check_true(f"fit 期间 host view 被门闩暂存（{bridge.views_deferred} 条）",
                   bridge.views_deferred >= 1)
        check("扫描期间画布没被 set_view 改掉（仍在 1×）", window.base_fit["canvas"], BASE_CANVAS)
        check("base_fit bbox = 基础并集 bbox", window.base_fit["bbox"], BASE_BBOX)
        target_canvas = canvas_for_scale(1.7212, base=BASE_CANVAS)
        check("最终画布 = 目标比例画布（688×861）",
              (renderer.widget.width(), renderer.widget.height()), target_canvas)
        check("窗口 = 290×496", window.crop["window_size"], (290, 496))
        check("offset = (88,373)", window.crop["offset"], (88, 373))
        check("bbox = scale_bbox(基础 bbox)",
              window.crop["bbox"], scale_bbox(BASE_BBOX, BASE_CANVAS, target_canvas))
        check_true("暂存 view 在 fit 结束后才应用（scale 字段被 apply_scale 接管）",
                   any(view.scale is None for view in renderer.view_calls))
        check("缓存里写的是 1× bbox", _cache_lookup(cache, manifest), list(BASE_BBOX))

        print(f"  A. scale=1.7212 + fit 期间 {bridge.views_deferred} 条 host view：")
        print(f"     canvas={target_canvas} window={window.crop['window_size']} "
              f"offset={window.crop['offset']} bbox={window.crop['bbox']}")


# --------------------------------------------------------------------------- #
# B. 启动 scale=1.0：窗口/裁剪保持不变，且不做任何 scale 操作
# --------------------------------------------------------------------------- #
def test_fit_scale_one_unchanged() -> None:
    from pet.main import _fit_once

    with _TempCache() as cache:
        window, renderer, bridge, manifest = _setup(scale=1.0)
        status = _fit_once(window, bridge)

        check("裁窗成功", status, "ok")
        check("base_fit 画布 = 400×500", window.base_fit["canvas"], BASE_CANVAS)
        check("base_fit bbox = 基础并集 bbox", window.base_fit["bbox"], BASE_BBOX)
        check("窗口 = 175×295（真机 scale=1 实测）", window.crop["window_size"], (175, 295))
        check("offset = (48,213)", window.crop["offset"], (48, 213))
        check("scale=1 不调用 apply_scale", window.scale_calls, [])
        check("画布保持 400×500",
              (renderer.widget.width(), renderer.widget.height()), BASE_CANVAS)
        check("缓存写的是 1× bbox", _cache_lookup(cache, manifest), list(BASE_BBOX))
        print(f"  B. scale=1.0：window={window.crop['window_size']} "
              f"offset={window.crop['offset']} canvas={BASE_CANVAS}")


# --------------------------------------------------------------------------- #
# C. 脏 fit_cache（2× bbox 挂在 400×500 key 下）→ 丢弃重扫并覆写
# --------------------------------------------------------------------------- #
def test_dirty_fit_cache_is_discarded() -> None:
    import logging

    from pet.main import _fit_once

    class _Capture(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.messages: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(record.getMessage())

    with _TempCache() as cache:
        window, renderer, bridge, manifest = _setup(scale=1.0)
        dirty = [v * 2 for v in BASE_BBOX]              # (112,442,430,1000)：老 bug 写进去的 2× 值
        cache.path.write_text(json.dumps({_cache_key(manifest): dirty}), encoding="utf-8")

        handler = _Capture()
        logger = logging.getLogger("pet")
        old_level = logger.level
        old_disable = logging.root.manager.disable     # main() 里 disable(CRITICAL)：本条要看日志
        logging.disable(logging.NOTSET)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            status = _fit_once(window, bridge)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
            logging.disable(old_disable)

        check("裁窗成功", status, "ok")
        check("脏缓存被丢弃（本次真的重扫）", window.fit_calls[0]["bbox_override"], None)
        check("base_fit bbox 正确", window.base_fit["bbox"], BASE_BBOX)
        check("缓存被覆写为 1× bbox", _cache_lookup(cache, manifest), list(BASE_BBOX))
        check_true("有 D-049 缓存告警",
                   any("D-049" in message and "fit_cache" in message for message in handler.messages))
        print("  C. 脏 cache=(112,442,430,1000) → 丢弃重扫，缓存覆写为", list(BASE_BBOX))


# --------------------------------------------------------------------------- #
# D. 扫描期间画布被别的路径改掉 → 本次作废 retry（不写 base_fit / 不写缓存）
# --------------------------------------------------------------------------- #
def test_canvas_changed_mid_scan_retries() -> None:
    from pet.main import _fit_once

    with _TempCache() as cache:
        window, renderer, bridge, manifest = _setup(scale=1.7212)

        def _wheel_like_resize() -> None:
            renderer.resize(600, 750)                   # 模拟 Ctrl+滚轮等路径在扫描中改画布

        renderer.scan_pump = _wheel_like_resize
        status = _fit_once(window, bridge)

        check("画布被改 → 本次作废重试", status, "retry")
        check("没有记录 base_fit", window.base_fit, None)
        check("没有写缓存", _cache_lookup(cache, manifest), None)
        print("  D. 扫描期间画布被改成 600×750 → retry（未污染 base_fit/缓存）")


# --------------------------------------------------------------------------- #
# E. 门闩单元：fit 期间 pet.view 不碰 renderer，end_fit 才应用
# --------------------------------------------------------------------------- #
def test_view_gate_defers_until_end_fit() -> None:
    from shared import contracts

    _window, renderer, bridge, _manifest = _setup(scale=1.7212)
    bridge.begin_fit()
    for fps in (60, 30):
        bridge.mailbox.put(contracts.pet_view(scale=1.7212, fps=fps))
        bridge.pump()
    check("fit 期间 set_view 一次都没被调", renderer.view_calls, [])
    check("两次 view 都暂存", bridge.views_deferred, 2)
    check("fit_in_progress=True", bridge.fit_in_progress, True)

    view = bridge.end_fit()
    check("end_fit 返回最新一条暂存 view", int(view.fps), 30)
    check("门闩已关", bridge.fit_in_progress, False)

    bridge.apply_view(view)                             # main 在 base_fit 落定后做的就是这一步
    check("门闩关后 set_view 生效", len(renderer.view_calls), 1)
    check("last_view_scale 可用于 fit 后对齐 host 比例", bridge.last_view_scale, 1.7212)
    print("  E. 门闩：fit 期间 2 条 pet.view 被暂存（set_view 0 次），end_fit 后应用 1 次")


def main() -> int:
    import logging

    logging.disable(logging.CRITICAL)
    cases = [
        test_fit_race_with_host_views,
        test_fit_scale_one_unchanged,
        test_dirty_fit_cache_is_discarded,
        test_canvas_changed_mid_scan_retries,
        test_view_gate_defers_until_end_fit,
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
    print("fit race self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
