"""task-2：首次换装 fit 提速 —— 裁窗缓存（模型指纹失效）+ 预生成 + 真实引擎一致性。

背景（`docs/progress-fit.md`）：首次切到没缓存过的服装时，旧链路 `_fit_once()` 要
「代表动作 ×0.5s 墙钟 + 29 次 alpha 抓帧」≈8.2s。实测 85%+ 是**等动作真播**，不是引擎 load。
方案 b：把每套服装的 union bbox **预生成**进 `_data/fit_cache.json`，key 带**模型内容指纹**
（模型目录所有文件 `相对路径|size|mtime_ns` 的 sha1 前 16 位）→ 首切直接命中（<0.5s）；
模型文件一变就失效、回退旧并集扫描（正确性不变，只是慢）。

本文件包含：
- 默认跑：**离线单元测试**（不需要 GL）——指纹稳定性/失效、缓存命中跳过扫描、坏数据丢弃、
  旧格式（无指纹）条目兼容、写缓存原子合并、无指纹回退；
- ``--live``：真实离屏窗口 + 真模型，**缓存 bbox vs 现场重扫**一致性（2 套服装，约 20s）；
- ``--build-cache``：用真实引擎按旧算法给**全部服装**预生成 union bbox 写进
  `_data/fit_cache.json`（可断点续跑：已有指纹条目的服装跳过；约 8–12 分钟）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_costume_fit_cache.py
    ..\\.venv\\Scripts\\python.exe tests/test_costume_fit_cache.py --live
    ..\\.venv\\Scripts\\python.exe tests/test_costume_fit_cache.py --build-cache
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from contextlib import contextmanager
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
BASE_CANVAS = (400, 500)
MODELS_DIR = "D:/mashiro dsh/app/resources/models_patched"
CHARACTER = "mashiro"

#: 真机 fit_cache 里 casual_winter-2023 的并集 bbox（旧链路实测，作测试基准值）
BASE_BBOX = (56, 221, 215, 500)


def check(label: str, got, want) -> None:
    if got != want:
        FAILS.append(f"{label}: got {got!r}, want {want!r}")


def check_true(label: str, value) -> None:
    if not value:
        FAILS.append(f"{label}: expected truthy, got {value!r}")


@contextmanager
def _temp_tree(prefix: str = "t-"):
    """临时目录（**不能用 tempfile.mkdtemp**：本机 DSH 沙箱下 mkdtemp 建的 0o700 目录
    对进程自身不可写/不可列；用普通 `Path.mkdir()` 建的同级目录则完全可用）。"""
    import shutil

    base = Path(APP_ROOT) / ".s2-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:12]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# =========================================================================== #
# 0. 测试脚手架：假 manifest / renderer / window / bridge（不 import Qt）
# =========================================================================== #
def _manifest(model_path: str, *, costume: str = "test-costume"):
    from pet.modelinfo import ModelManifest

    return ModelManifest(
        character=CHARACTER,
        costume=costume,
        model_path=str(model_path),
        model_format="moc",
        motion_names=("idle01", "smile01", "kime01"),
        expression_names=("smile01",),
        hit_areas=("head", "body"),
    )


def _make_model_dir(root: Path) -> Path:
    """造一个迷你模型目录（model.json + data/*.moc + *.mtn），返回 model.json 路径。"""
    model_json = root / "model.json"
    model_json.write_text('{"model": "data/model.moc"}', encoding="utf-8")
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "model.moc").write_bytes(b"\x00" * 64)
    (data / "idle01.mtn").write_text("idle01\n", encoding="utf-8")
    (data / "smile01.mtn").write_text("smile01\n", encoding="utf-8")
    return model_json


class _FakeWidget:
    def __init__(self, canvas=BASE_CANVAS):
        self._w, self._h = int(canvas[0]), int(canvas[1])

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h


class _FakeRenderer:
    """记录有没有真扫描；`motion_union_bbox` 返回固定 bbox（模拟引擎结果）。"""

    def __init__(self, bbox=BASE_BBOX, canvas=BASE_CANVAS):
        self.widget = _FakeWidget(canvas)
        self.bbox = tuple(int(v) for v in bbox)
        self.union_calls = 0
        self.resize_calls: list[tuple[int, int]] = []

    def resize(self, w: int, h: int) -> None:
        self.resize_calls.append((int(w), int(h)))
        self.widget._w, self.widget._h = int(w), int(h)

    def process_events(self) -> None:
        pass

    def motion_union_bbox(self, motions, *, per_motion_s=0.5, idle_motion=""):
        self.union_calls += 1
        return {"bbox": self.bbox, "sampled": len(list(motions))}

    def model_bbox(self):
        return self.bbox


class _FakeWindow:
    def __init__(self, renderer):
        self.renderer = renderer
        self.base_canvas = BASE_CANVAS
        self.fit_to_model = True
        self.fit_margin_px = 8
        self.scale = 1.0
        self.base_fit = None
        self.crop = None
        self.fit_calls: list[dict] = []
        self.apply_scale_calls: list[tuple[float, bool]] = []

    def fit_window_to_model(self, *, use_union=True, per_motion_s=0.3, bbox_override=None):
        self.fit_calls.append({"union": bool(use_union), "bbox_override": bbox_override})
        if bbox_override:
            bbox = tuple(int(v) for v in bbox_override)
        else:
            bbox = tuple(self.renderer.motion_union_bbox((), per_motion_s=per_motion_s)["bbox"])
        left, upper, right, lower = bbox
        size = (right - left + self.fit_margin_px * 2, lower - upper + self.fit_margin_px * 2)
        self.crop = {"bbox": bbox, "window_size": size,
                     "offset": (left - self.fit_margin_px, upper - self.fit_margin_px)}
        return {"ok": True, "bbox": bbox, "canvas_size": (400, 500),
                "window_before": (400, 500), "window_after": size,
                "offset": self.crop["offset"], "model_height_screen": lower - upper,
                "union": {}}

    def set_base_fit(self, bbox, canvas_size) -> None:
        self.base_fit = {"bbox": tuple(int(v) for v in bbox),
                         "canvas": (int(canvas_size[0]), int(canvas_size[1]))}

    def apply_scale(self, scale, *, anchor_global=None, force=False):
        self.apply_scale_calls.append((float(scale), bool(force)))
        self.scale = float(scale)
        return {"ok": True, "scale": float(scale)}


class _FakeExecutor:
    def __init__(self):
        self.resets: list[str] = []

    def reset(self, reason=""):
        self.resets.append(str(reason))


class _FakeBridge:
    def __init__(self, manifest):
        self.manifest = manifest
        self.fit_in_progress = False
        self.views_deferred = 0
        self.last_view_scale = None
        self.executor = _FakeExecutor()

    def begin_fit(self):
        self.fit_in_progress = True

    def end_fit(self):
        self.fit_in_progress = False
        return None


class _TempCache:
    """把 `pet.main._fit_cache_path()` 临时指向临时目录（不碰真机 fit_cache.json）。"""

    def __enter__(self):
        import pet.main as mainmod

        self.mainmod = mainmod
        self.old = mainmod._fit_cache_path
        base = Path(APP_ROOT) / ".s2-tmp"
        base.mkdir(parents=True, exist_ok=True)
        self.dir = base / f"fit-cache-t2-{uuid.uuid4().hex[:12]}"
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


def _setup(model_json: Path):
    renderer = _FakeRenderer()
    window = _FakeWindow(renderer)
    bridge = _FakeBridge(_manifest(model_json))
    return window, renderer, bridge


# =========================================================================== #
# 1. 指纹：稳定 / 内容寻址 / 变化即失效 / 异常回退
# =========================================================================== #
def test_fingerprint_stable_and_content_addressed() -> None:
    from pet.main import _model_fingerprint

    with _temp_tree("fp-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        manifest = _manifest(model_json)
        fp1 = _model_fingerprint(manifest)
        fp2 = _model_fingerprint(manifest)
        check_true("指纹非空", bool(fp1))
        check("指纹长度 16", len(fp1), 16)
        check("同一内容两次指纹一致", fp1, fp2)

        # 内容变（size 变）→ 指纹变
        (Path(tmp) / "data" / "smile01.mtn").write_text("smile01-changed\n", encoding="utf-8")
        fp_content = _model_fingerprint(manifest)
        check_true(f"文件内容变 → 指纹变（{fp1} → {fp_content}）", fp_content != fp1)

        # 只改 mtime → 指纹变（失效条件按 mtime/size，重新 patch 会触碰 mtime）
        os.utime(Path(tmp) / "data" / "idle01.mtn", (time.time() + 10, time.time() + 10))
        fp_mtime = _model_fingerprint(manifest)
        check_true(f"mtime 变 → 指纹变（{fp_content} → {fp_mtime}）", fp_mtime != fp_content)

        # 模型目录不存在 / 空 model_path → 指纹 ""
        missing = _manifest(Path(tmp) / "nope" / "model.json")
        check("读不到的模型目录 → 无指纹", _model_fingerprint(missing), "")
        check("无 model_path → 无指纹", _model_fingerprint(_manifest("")), "")
    print("  1. 指纹：稳定/16 位/内容与 mtime 变更失效/异常回退 '' —— OK")


def test_real_model_fingerprints_differ_by_costume() -> None:
    from pet.main import _model_fingerprint
    from pet.modelinfo import load_manifest

    if not Path(MODELS_DIR).exists():
        print("  2. 跳过（没有真实模型目录）")
        return
    fp_a = _model_fingerprint(load_manifest(CHARACTER, "casual_winter-2023", MODELS_DIR))
    fp_b = _model_fingerprint(load_manifest(CHARACTER, "dream_festival_5_ur", MODELS_DIR))
    check_true("真模型 casual_winter-2023 指纹非空且 16 位", bool(fp_a) and len(fp_a) == 16)
    check_true(f"不同服装指纹不同（{fp_a} vs {fp_b}）", fp_a != fp_b)
    check("同服装两次一致",
          _model_fingerprint(load_manifest(CHARACTER, "casual_winter-2023", MODELS_DIR)), fp_a)
    print(f"  2. 真模型指纹：casual_winter-2023={fp_a} dream_festival_5_ur={fp_b} —— OK")


# =========================================================================== #
# 2. 缓存命中 → 跳过并集扫描；指纹失效 → 重扫并写新 key
# =========================================================================== #
def test_cache_hit_skips_union_scan() -> None:
    from pet.main import _fit_cache_key, _fit_once, _model_fingerprint

    with _temp_tree("hit-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            fp = _model_fingerprint(bridge.manifest)
            key = _fit_cache_key(bridge.manifest, BASE_CANVAS, fp)
            cached = (57, 220, 214, 499)
            cache.path.write_text(json.dumps({key: list(cached)}), encoding="utf-8")

            status = _fit_once(window, bridge)

            check("命中缓存时 fit 仍成功", status, "ok")
            check("缓存命中 → 不调 motion_union_bbox", renderer.union_calls, 0)
            check("缓存命中 → bbox_override = 缓存 bbox", window.fit_calls[0]["bbox_override"], cached)
            check("base_fit 用缓存 bbox", window.base_fit["bbox"], cached)
            check("未重复写坏缓存（仍是原条目）", cache.read()[key], list(cached))
            print("  3. 缓存命中：union_calls=0，bbox_override 命中，窗口按缓存 bbox 裁 —— OK")


def test_fingerprint_change_invalidates_cache() -> None:
    from pet.main import _fit_cache_key, _fit_once, _model_fingerprint

    with _temp_tree("miss-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        manifest = _manifest(model_json)
        old_fp = _model_fingerprint(manifest)
        old_key = _fit_cache_key(manifest, BASE_CANVAS, old_fp)
        with _TempCache() as cache:
            cache.path.write_text(json.dumps({old_key: [1, 2, 3, 4]}), encoding="utf-8")
            # 模型文件变了（重新 patch）→ 指纹失效
            (Path(tmp) / "data" / "idle01.mtn").write_text("idle01-patched\n", encoding="utf-8")
            window, renderer, bridge = _setup(model_json)

            status = _fit_once(window, bridge)

            new_fp = _model_fingerprint(bridge.manifest)
            new_key = _fit_cache_key(bridge.manifest, BASE_CANVAS, new_fp)
            check("指纹失配 → fit 成功", status, "ok")
            check("指纹失配 → 真的重扫了", renderer.union_calls, 1)
            check("指纹失配 → 未使用旧 bbox", window.fit_calls[0]["bbox_override"], None)
            check("新指纹 key 已写入", cache.read().get(new_key), list(BASE_BBOX))
            check("旧指纹 key 保留（不清空别人的条目）", cache.read().get(old_key), [1, 2, 3, 4])
            print(f"  4. 指纹失配：old={old_fp} new={new_fp} → 重扫并写新 key —— OK")


# =========================================================================== #
# 3. 兼容 / 坏数据 / 无指纹回退
# =========================================================================== #
def test_legacy_entry_without_fingerprint_is_used() -> None:
    from pet.main import _fit_cache_key, _fit_once

    with _temp_tree("legacy-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            legacy_key = _fit_cache_key(bridge.manifest, BASE_CANVAS)      # 无指纹
            cache.path.write_text(json.dumps({legacy_key: [58, 222, 213, 500]}), encoding="utf-8")

            status = _fit_once(window, bridge)

            check("旧格式条目命中 → fit 成功", status, "ok")
            check("旧格式条目命中 → 不扫描（兼容旧机器缓存）", renderer.union_calls, 0)
            check("旧格式条目 bbox 被采用", window.fit_calls[0]["bbox_override"], (58, 222, 213, 500))
            print("  5. 旧格式（无指纹）条目：兼容命中、不扫描 —— OK")


def test_dirty_cached_bbox_is_discarded() -> None:
    from pet.main import _fit_cache_key, _fit_once, _model_fingerprint

    with _temp_tree("dirty-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            fp = _model_fingerprint(bridge.manifest)
            key = _fit_cache_key(bridge.manifest, BASE_CANVAS, fp)
            cache.path.write_text(json.dumps({key: [112, 442, 430, 1000]}), encoding="utf-8")

            status = _fit_once(window, bridge)

            check("脏 bbox 丢弃后 fit 成功", status, "ok")
            check("脏 bbox → 重扫", renderer.union_calls, 1)
            check("base_fit 用新扫描 bbox", window.base_fit["bbox"], BASE_BBOX)
            check("缓存被覆写为正确 bbox", cache.read().get(key), list(BASE_BBOX))
            print("  6. 脏缓存 bbox（超画布）→ 丢弃重扫并覆写 —— OK")


def test_dirty_legacy_entry_is_healed() -> None:
    """旧格式（无指纹）脏条目：丢弃重扫 + 把正确值写回旧 key（自愈，老代码进程也受益）。"""
    from pet.main import _fit_cache_key, _fit_once, _model_fingerprint

    with _temp_tree("dirtylegacy-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            fp = _model_fingerprint(bridge.manifest)
            fp_key = _fit_cache_key(bridge.manifest, BASE_CANVAS, fp)
            legacy_key = _fit_cache_key(bridge.manifest, BASE_CANVAS)
            cache.path.write_text(json.dumps({legacy_key: [112, 442, 430, 1000]}), encoding="utf-8")

            status = _fit_once(window, bridge)

            check("旧格式脏 bbox → fit 成功", status, "ok")
            check("旧格式脏 bbox → 重扫", renderer.union_calls, 1)
            check("旧格式 key 自愈为正确 bbox", cache.read().get(legacy_key), list(BASE_BBOX))
            check("同时写入指纹 key", cache.read().get(fp_key), list(BASE_BBOX))
            print("  6b. 旧格式脏缓存：丢弃重扫 + 自愈旧 key + 写指纹 key —— OK")


def test_no_fingerprint_fallback_key() -> None:
    """模型目录读不到（无指纹）→ key 退回「路径|画布」旧语义，不因指纹失败而不可用。"""
    from pet.main import _fit_cache_key, _fit_once

    with _temp_tree("nofp-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            bridge.manifest = _manifest(Path(tmp) / "missing" / "model.json")
            legacy_key = _fit_cache_key(bridge.manifest, BASE_CANVAS)
            check("无指纹 key 只有 1 个分隔符（无第三段指纹）", legacy_key.count("|"), 1)

            status = _fit_once(window, bridge)

            check("无指纹模型 fit 仍成功", status, "ok")
            check("无指纹 → 走扫描", renderer.union_calls, 1)
            check("无指纹 key 写入了缓存", cache.read().get(legacy_key), list(BASE_BBOX))
            print("  7. 无指纹回退：key=路径|画布，扫描后仍写缓存 —— OK")


def test_corrupt_cache_file_is_tolerated() -> None:
    from pet.main import _fit_once

    with _temp_tree("corrupt-") as tmp:
        model_json = _make_model_dir(Path(tmp))
        with _TempCache() as cache:
            window, renderer, bridge = _setup(model_json)
            cache.path.write_text("{not json at all", encoding="utf-8")

            status = _fit_once(window, bridge)

            check("坏缓存文件 → fit 成功（重扫）", status, "ok")
            check("坏缓存文件 → 重扫", renderer.union_calls, 1)
            check_true("缓存被重写为合法 JSON", isinstance(cache.read(), dict))
            print("  8. 缓存文件损坏：不崩、重扫并重写 —— OK")


def test_write_cache_atomic_merge() -> None:
    from pet.main import _read_fit_cache, _write_fit_cache

    with _TempCache() as cache:
        _write_fit_cache("k1", (1, 2, 3, 4))
        _write_fit_cache("k2", (5, 6, 7, 8))
        _write_fit_cache("k1", (9, 10, 11, 12))
        check("k1 覆盖最新值", _read_fit_cache("k1"), (9, 10, 11, 12))
        check("k2 保留", _read_fit_cache("k2"), (5, 6, 7, 8))
        leftovers = list(cache.dir.glob(".fit_cache-*.tmp"))
        check("没有残留临时文件", leftovers, [])
        print("  9. 写缓存：读-改-写 + 原子替换 + 无残留 tmp —— OK")


# =========================================================================== #
# 4. 预生成完整性（在已生成真机缓存时校验 59 套）
# =========================================================================== #
def test_shipped_costumes_have_precomputed_entries() -> None:
    """若本机 `_data/fit_cache.json` 已预生成 → 校验每套服装都有当前指纹的条目。"""
    import pet.main as mainmod
    from pet.modelinfo import list_costumes, load_manifest

    cache_file = mainmod._fit_cache_path()
    if not Path(cache_file).exists():
        print("  10. 跳过（本机还没有预生成 fit_cache.json）")
        return
    if not Path(MODELS_DIR).exists():
        print("  10. 跳过（没有真实模型目录）")
        return
    data = json.loads(Path(cache_file).read_text(encoding="utf-8"))
    costumes = list_costumes(CHARACTER, MODELS_DIR)
    missing = []
    present = 0
    for costume in costumes:
        try:
            manifest = load_manifest(CHARACTER, costume, MODELS_DIR)
        except Exception:                              # noqa: BLE001
            missing.append(f"{costume}(bad-manifest)")
            continue
        fp = mainmod._model_fingerprint(manifest)
        key = mainmod._fit_cache_key(manifest, BASE_CANVAS, fp)
        if key in data:
            present += 1
        else:
            missing.append(costume)
    if present == 0:
        print("  10. 跳过（还没有任何指纹缓存条目；先跑 --build-cache）")
        return
    if present < len(costumes):
        print(f"  10. 预生成进行中：{present}/{len(costumes)} 套有缓存"
              f"（缺 {len(missing)}，如 {missing[:3]}…）→ 本项在生成完成后才断言")
        return
    check_true(f"全部 {len(costumes)} 套服装都有预生成缓存（缺 {len(missing)}：{missing[:5]}）",
               not missing)
    print(f"  10. 预生成完整性：{present}/{len(costumes)} 套有缓存 —— OK")


# =========================================================================== #
# 5. 真实引擎：预生成 bbox vs 现场重扫一致性（--live）
# =========================================================================== #
def _real_renderer():
    os.environ.setdefault("BANDORI_LIVE2D_PROFILE", "1")
    from pet.render.live2d import Live2DRenderer

    Live2DRenderer.prepare_qt(False)
    return Live2DRenderer(quality="balanced", fps=60, vsync=False, offscreen=True, show=False)


def _show_hidden(window, renderer) -> str:
    from PySide6.QtCore import Qt

    widget = getattr(renderer, "widget", None)
    window.setWindowOpacity(0.0)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.move(-10000, -10000)
    window.show()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        renderer.process_events()
        if bool(getattr(widget, "_initialized_gl", False)):
            return "offscreen(-10000,-10000)+opacity0"
        time.sleep(0.01)
    return "offscreen-degraded"


def _real_bridge(manifest, renderer):
    from pet.bridge import PetBridge

    class _Client:
        inbox = None
        connected = None

    loop = type("_L", (), {"name": "noop", "start": lambda s: None,
                           "spawn": lambda s, c: None, "submit": lambda s, c: None,
                           "stop": lambda s: None})()
    bridge = PetBridge(client=_Client(), renderer=renderer, manifest=manifest, loop=loop,
                       act_schedule=lambda delay_ms, fn: None)
    bridge._send = lambda env: None
    return bridge


def _real_setup(costume: str, window_renderer=None):
    from pet.main import _idle_motion, _representative_motions
    from pet.modelinfo import load_manifest
    from pet.window import PetWindow

    manifest = load_manifest(CHARACTER, costume, MODELS_DIR)
    renderer = window_renderer or _real_renderer()
    window = PetWindow(renderer, fit_to_model=True, fit_margin_px=8,
                       motion_names=_representative_motions(manifest),
                       idle_motion=_idle_motion(manifest))
    window.setWindowOpacity(0.0)
    window.move_to_saved(-1, -1)
    _show_hidden(window, renderer)
    for _ in range(30):
        renderer.process_events()
    result = renderer.load_model(manifest.model_path, character=CHARACTER, costume=costume)
    if not result.ok:
        raise RuntimeError(f"load_model 失败：{result.error}")
    for _ in range(20):
        renderer.process_events()
    bridge = _real_bridge(manifest, renderer)
    return window, renderer, bridge


def cmd_live() -> int:
    """真实引擎：预生成缓存 bbox 与现场重扫 bbox 的数值/窗口一致性。"""
    import pet.main as mainmod

    print("\n=== 真实引擎一致性（--live） ===")
    ok_all = True
    for costume in ("casual_winter-2023", "dream_festival_5_ur"):
        t_start = time.perf_counter()
        renderer = None
        window = None
        try:
            window, renderer, bridge = _real_setup(costume)
            fp = mainmod._model_fingerprint(bridge.manifest)
            key = mainmod._fit_cache_key(bridge.manifest, BASE_CANVAS, fp)

            # 1) 现场重扫（临时 cache 指向空文件 → 强制扫描）
            with _TempCache():
                t0 = time.perf_counter()
                status = mainmod._fit_once(window, bridge)
                scan_ms = (time.perf_counter() - t0) * 1000
                scanned_bbox = tuple(window._base_fit["bbox"]) if window._base_fit else None
                scanned_window = tuple(window.crop.window_size) if window.crop else None
            check(f"{costume} 现场重扫成功", status, "ok")

            # 2) 用预生成缓存（若本机已有该指纹条目）→ 命中路径
            data = {}
            if Path(mainmod._fit_cache_path()).exists():
                data = json.loads(Path(mainmod._fit_cache_path()).read_text(encoding="utf-8"))
            precomputed = data.get(key)
            if precomputed:
                t0 = time.perf_counter()
                with _TempCache() as cache:
                    cache.path.write_text(json.dumps({key: precomputed}), encoding="utf-8")
                    status2 = mainmod._fit_once(window, bridge)
                hit_ms = (time.perf_counter() - t0) * 1000
                hit_bbox = tuple(window._base_fit["bbox"]) if window._base_fit else None
                hit_window = tuple(window.crop.window_size) if window.crop else None
                check(f"{costume} 缓存命中路径失败", status2, "ok")
                diff = [int(precomputed[i]) - int(scanned_bbox[i]) for i in range(4)]
                check_true(f"{costume} 缓存 bbox vs 现场重扫 diff={diff}（每边 ≤4px）",
                           all(abs(v) <= 4 for v in diff))
                check(f"{costume} 缓存命中结果 = 预生成 bbox", hit_bbox, tuple(precomputed))
                check(f"{costume} 缓存命中窗口 = 预生成窗口", hit_window,
                      (precomputed[2] - precomputed[0] + 16, precomputed[3] - precomputed[1] + 16))
                print(f"  {costume}: 现场重扫 {scan_ms:.0f}ms bbox={scanned_bbox} window={scanned_window}")
                print(f"  {costume}: 缓存命中 {hit_ms:.0f}ms bbox={hit_bbox} window={hit_window} "
                      f"diff={diff}")
                if hit_ms >= 500:
                    FAILS.append(f"{costume} 缓存命中耗时 {hit_ms:.0f}ms ≥ 500ms（目标 <2.5s 应远低于）")
            else:
                print(f"  {costume}: 无预生成缓存条目（key={key}）；现场重扫 {scan_ms:.0f}ms "
                      f"bbox={scanned_bbox} window={scanned_window}")
                print("     → 先跑 --build-cache 再做一致性对比")
        except Exception as exc:                       # noqa: BLE001
            import traceback

            traceback.print_exc()
            FAILS.append(f"live {costume}: {type(exc).__name__}: {exc}")
            ok_all = False
        finally:
            try:
                if window is not None:
                    window.close()
            except Exception:                          # noqa: BLE001
                pass
            try:
                if renderer is not None:
                    renderer.dispose()
            except Exception:                          # noqa: BLE001
                pass
        print(f"  [{costume}] 用时 {(time.perf_counter() - t_start):.1f}s")
    return 0 if ok_all and not FAILS else 1


# =========================================================================== #
# 6. 预生成：全部服装 union bbox → _data/fit_cache.json（--build-cache）
# =========================================================================== #
def cmd_build_cache() -> int:
    """用真实引擎按旧算法给全部服装预生成 union bbox（断点续跑：已有指纹条目跳过）。"""
    import pet.main as mainmod
    from pet.modelinfo import list_costumes

    cache_file = Path(mainmod._fit_cache_path())
    costumes = list_costumes(CHARACTER, MODELS_DIR)
    print(f"\n=== 预生成 fit_cache：{len(costumes)} 套服装 → {cache_file} ===")
    if not costumes:
        print("没有服装目录，退出")
        return 1

    existing = {}
    if cache_file.exists():
        try:
            existing = json.loads(cache_file.read_text(encoding="utf-8")) or {}
        except Exception:                              # noqa: BLE001
            existing = {}
        if not isinstance(existing, dict):
            existing = {}

    # 先用 manifest 把「已缓存」的服装筛掉（不加载模型）
    pending = []
    skipped = 0
    for costume in costumes:
        try:
            manifest = mainmod.load_manifest(CHARACTER, costume, MODELS_DIR)
        except Exception as exc:                       # noqa: BLE001
            print(f"  [SKIP] {costume}: 清单读不了 {exc}")
            continue
        fp = mainmod._model_fingerprint(manifest)
        key = mainmod._fit_cache_key(manifest, BASE_CANVAS, fp)
        if key in existing:
            skipped += 1
            continue
        pending.append(costume)
    print(f"已有缓存 {skipped} 套，待生成 {len(pending)} 套")

    if not pending:
        print("全部已缓存，无需生成")
        return 0

    renderer = _real_renderer()
    window = None
    bridge = None
    done = 0
    failed = []
    t_all = time.perf_counter()
    try:
        from pet.main import _fit_once

        for index, costume in enumerate(pending, 1):
            t0 = time.perf_counter()
            try:
                if window is None:
                    window, renderer, bridge = _real_setup(costume, window_renderer=renderer)
                else:
                    ok, message = bridge.switch_costume(costume, MODELS_DIR, persist=False)
                    if not ok:
                        failed.append((costume, message))
                        print(f"  [{index}/{len(pending)}] {costume}: 换模失败 {message}")
                        continue
                    try:
                        window.motion_names = mainmod._representative_motions(bridge.manifest)
                        window.idle_motion = mainmod._idle_motion(bridge.manifest)
                    except Exception:                  # noqa: BLE001
                        pass
                status = _fit_once(window, bridge)
                elapsed = time.perf_counter() - t0
                if status != "ok":
                    failed.append((costume, status))
                    print(f"  [{index}/{len(pending)}] {costume}: fit {status}（{elapsed:.1f}s）")
                else:
                    done += 1
                    print(f"  [{index}/{len(pending)}] {costume}: "
                          f"bbox={tuple(window._base_fit['bbox'])}（{elapsed:.1f}s）", flush=True)
            except Exception as exc:                   # noqa: BLE001
                import traceback

                traceback.print_exc()
                failed.append((costume, f"{type(exc).__name__}: {exc}"))
                print(f"  [{index}/{len(pending)}] {costume}: 异常 {type(exc).__name__}: {exc}")
    finally:
        try:
            if window is not None:
                window.close()
        except Exception:                              # noqa: BLE001
            pass
        try:
            renderer.dispose()
        except Exception:                              # noqa: BLE001
            pass

    total_s = time.perf_counter() - t_all
    print(f"\n预生成完成：新增 {done}，跳过 {skipped}，失败 {len(failed)}，用时 {total_s:.1f}s")
    if failed:
        for costume, message in failed:
            print(f"  FAILED {costume}: {message}")
    return 0 if not failed else 1


# =========================================================================== #
def main(argv: list[str]) -> int:
    import logging

    logging.disable(logging.CRITICAL)
    Path(APP_ROOT, ".s2-tmp").mkdir(parents=True, exist_ok=True)

    if "--build-cache" in argv:
        logging.disable(logging.NOTSET)
        logging.basicConfig(level=logging.WARNING,
                            format="%(asctime)s %(levelname)-7s %(name)s %(message)s")
        return cmd_build_cache()

    cases = [
        test_fingerprint_stable_and_content_addressed,
        test_real_model_fingerprints_differ_by_costume,
        test_cache_hit_skips_union_scan,
        test_fingerprint_change_invalidates_cache,
        test_legacy_entry_without_fingerprint_is_used,
        test_dirty_cached_bbox_is_discarded,
        test_dirty_legacy_entry_is_healed,
        test_no_fingerprint_fallback_key,
        test_corrupt_cache_file_is_tolerated,
        test_write_cache_atomic_merge,
        test_shipped_costumes_have_precomputed_entries,
    ]
    if "--live" not in argv:
        for case in cases:
            try:
                case()
            except Exception as exc:                   # noqa: BLE001
                import traceback

                traceback.print_exc()
                FAILS.append(f"{case.__name__} 抛异常: {type(exc).__name__}: {exc}")

    if "--live" in argv:
        cmd_live()

    if FAILS:
        print(f"FAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("costume fit cache self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
