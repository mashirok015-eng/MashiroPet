"""S2 载体的自证脚本（task-cards.md S2 卡要求的那三条命令）。

用法::

    .venv\\Scripts\\python.exe pet/selfcheck.py --report
    .venv\\Scripts\\python.exe pet/selfcheck.py --report --character mana --costume casual_spring_01
    .venv\\Scripts\\python.exe pet/selfcheck.py --profile      # 需要 PySide6，当前未接
    .venv\\Scripts\\python.exe pet/selfcheck.py --soak 30min   # 需要 PySide6，当前未接

设计原则
--------
* **第一件事是校验解释器**：必须跑在项目自己的 venv 里（首脑裁决：系统 python 3.9 与
  DSH 共享解释器都不许用；三路并发写同一个 site-packages 会互相破坏）。
* ``--report`` **不需要** GUI 依赖：只读模型清单 + 归一化动作组 + 构造 ``pet.ready`` 并用
  ``contracts.validate()`` 验一遍。这样 GUI 依赖装齐之前也能有硬证据。
* ``--profile`` / ``--soak`` **需要** PySide6；未接之前它们**明确失败（exit 2）**，
  不许假装通过。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = APP_ROOT.parent
#: 兼容两种仓库布局：
#: * GitHub/README 布局 —— ``<repo>/.venv``（``setup.cmd`` 创建，本仓库默认）；
#: * 旧开发布局 —— ``<parent>/.venv`` + ``<parent>/app``（S2 时期）；
#: * 显式 ``MASHIRO_VENV`` 环境变量优先。
_VENV_CANDIDATES: list[Path] = []
_env_venv = os.environ.get("MASHIRO_VENV")
if _env_venv:
    _VENV_CANDIDATES.append(Path(_env_venv))
_VENV_CANDIDATES.extend([APP_ROOT / ".venv", PROJECT_ROOT / ".venv"])

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

log = logging.getLogger("pet.selfcheck")


# --------------------------------------------------------------------------- #
# 0. 解释器断言（必须在任何 import 之前失败，避免「用错解释器但看起来通过了」）
# --------------------------------------------------------------------------- #
def _force_utf8_stdio() -> None:
    """中文输出在 cp936 控制台/被管道捕获时会变乱码；统一按 UTF-8 写出。

    顺带开行缓冲：证据日志常被 `python ... *> file` 重定向，块缓冲会让「起始 RSS / t=.. rss=..」
    这类进度行**拖到进程退出才落盘**，中途去看日志会以为没在跑（踩过）。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)  # type: ignore[union-attr]
        except Exception:                                            # noqa: BLE001
            pass


def _assert_venv() -> None:
    exe = Path(sys.executable).resolve()
    tried: list[Path] = []
    for candidate in _VENV_CANDIDATES:
        try:
            venv = candidate.resolve()
        except OSError:                                  # pragma: no cover - 坏链接
            continue
        tried.append(venv)
        try:
            exe.relative_to(venv)
        except ValueError:
            continue
        return
    listing = " / ".join(f"{path}\\Scripts\\python.exe" for path in tried) or "(无候选)"
    sys.stderr.write(
        "[selfcheck] 解释器不对：\n"
        f"  当前   : {exe}\n"
        f"  必须是 : {listing}\n"
        "  重跑   : .venv\\Scripts\\python.exe pet/selfcheck.py --report\n"
    )
    raise SystemExit(2) from None


_force_utf8_stdio()
_assert_venv()

from pet.naming import build_motion_groups, is_idle_motion          # noqa: E402
from shared import paths                                            # noqa: E402
from shared.config import ConfigManager                             # noqa: E402
from shared.contracts import (                                      # noqa: E402
    PROTOCOL_VERSION,
    pet_ready,
    validate,
)


# --------------------------------------------------------------------------- #
# 1. --report：模型清单 / 动作组 / 表情 / 命中区 / pet.ready 构造与校验
# --------------------------------------------------------------------------- #
def _manifest_for(character: str, costume: str, models_dir: str,
                  model_path: str = "") -> tuple[str, dict]:
    """解析模型清单；``model_path`` 直接给 model.json 时优先用它（D-042 副本自证用）。"""
    if model_path:
        manifest = paths.parse_model_manifest(model_path)
        return str(model_path), manifest
    cands = paths.model_candidates(character, costume, models_dir)
    if not cands:
        raise SystemExit(
            f"[selfcheck] 找不到模型清单：{models_dir}/{character}/{costume}/model.json"
            f"（或 *.model3.json / {character}.zst::{costume}/model.json）"
        )
    last_error: Exception | None = None
    for cand in cands:
        try:
            return cand, paths.parse_model_manifest(cand)
        except Exception as exc:                       # noqa: BLE001
            last_error = exc
    raise SystemExit(f"[selfcheck] 模型清单都读不了：{cands}（最后一次错误：{last_error}）")


def cmd_report(args: argparse.Namespace) -> int:
    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    motions = manifest["motion_names"]
    groups = build_motion_groups(motions)
    idle_names = [name for name in motions if is_idle_motion(name)]

    placed = {name for names in groups.values() for name in names}
    lost = [name for name in motions if name not in placed]
    empty_groups = [group for group, names in groups.items() if not names]

    env = pet_ready(
        character=args.character,
        model_path=model_path,
        model_format=manifest["format"],
        motion_names=motions,
        expression_names=manifest["expression_names"],
        hit_areas=manifest["hit_areas"],
        motion_groups=groups,
    )
    problems = validate(env)

    print(f"PROTOCOL_VERSION  : {PROTOCOL_VERSION}")
    print(f"解释器            : {sys.executable}")
    print(f"模型清单          : {model_path}")
    print(f"model_format      : {manifest['format']}")
    print(f"motion_names      : {len(motions)}")
    print(f"motion_groups     : {len(groups)} 组")
    for group in sorted(groups):
        members = groups[group]
        print(f"  - {group:<14} {len(members):>2}  {', '.join(members)}")
    print(f"expression_names  : {len(manifest['expression_names'])}  "
          f"{', '.join(manifest['expression_names'])}")
    print(f"hit_areas         : {', '.join(manifest['hit_areas']) or '（无）'}")
    print(f"idle 动作         : {', '.join(idle_names) or '（无 → 播完动作回不到 idle，需注意）'}")
    print(f"pet.ready         : type={env.type} v={env.v} payload_keys={sorted(env.payload)}")
    ignored = [name for name in motions if not name in placed]
    if ignored:
        print(f"未入组（会被当表情/忽略）: {', '.join(ignored)}")
    print(f"validate          : {problems or 'OK'}")

    ok = not lost and not empty_groups and not problems
    print(f"\nreport: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


# --------------------------------------------------------------------------- #
# 2. --profile：真渲染（真开 GL、真加载模型、真抓帧）
# --------------------------------------------------------------------------- #
def _require_gui(what: str) -> int:
    details = []
    for mod in ("PySide6", "OpenGL", "lupa"):
        try:
            __import__(mod)
        except Exception:                              # noqa: BLE001
            details.append(mod)
    sys.stderr.write(
        f"[selfcheck] {what} 需要渲染链路，但缺依赖：{', '.join(details)}\n"
    )
    return 2


def _pump_until(renderer, predicate, *, timeout: float = 1.5) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while True:
        renderer.process_events()
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def _show_window_hidden(window, renderer) -> str:
    """**自证默认不许弹窗**（D-024 + D-031 ③ 的正确做法）。

    `WA_DontShowOnScreen` 在 Windows + QOpenGLWidget 上不可靠（窗口不被 Map →
    `initializeGL` 可能永不触发），`QT_QPA_PLATFORM=offscreen` 在 Windows 上没有 GL。
    所以用：**移出屏幕 + 透明度 0 + 不吃焦点**，`show()` 后 GL 正常，人眼看不到。
    """
    from PySide6.QtCore import Qt

    widget = getattr(renderer, "widget", None)
    window.setWindowOpacity(0.0)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.move(-10000, -10000)
    window.show()
    if _pump_until(renderer, lambda: bool(getattr(widget, "_initialized_gl", False)), timeout=2.0):
        return "offscreen(-10000,-10000)+opacity0"
    log.error("hidden-mode: 屏幕外 show 也拿不到 GL 上下文")
    return "offscreen-degraded"


def _visible_on_screen_windows() -> list[str]:
    """真正**在屏幕上看得见**的顶层窗口（D-031 ③：屏幕外 show 后 isVisible 仍为 True，不能只看它）。

    判据：窗口几何与任一屏幕可用区**相交**，且 opacity > 0.01。
    """
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    screens = [s.availableGeometry() for s in QGuiApplication.screens()]
    out: list[str] = []
    for widget in QApplication.topLevelWidgets():
        try:
            if not widget.isVisible():
                continue
            if float(widget.windowOpacity()) <= 0.01:
                continue
            geo = widget.frameGeometry()
            if any(geo.intersects(rect) for rect in screens):
                out.append(type(widget).__name__)
        except RuntimeError:
            continue
    return out


def _visible_top_level_windows() -> list[str]:
    """兼容旧名（--all 里用）；语义已是「屏幕上看得见」。"""
    return _visible_on_screen_windows()


def _make_renderer(*, offscreen: bool = True, show: bool = True):
    """按 D-009 的配置建一个真渲染器（**只在主线程**、且 QApplication 由它创建）。

    ``show=False`` 用于「之后会被装进 `PetWindow`」的场景：**GL 上下文必须只在最终的父窗口里
    初始化一次**，先 show 再 setParent 会让 Qt 重建上下文、缓存全失效（踩过：Lua 直接 draw 失败）。
    """
    import os

    # 移植件的 paintGL 探针：必须在 QWidget 构造前设好环境变量。
    os.environ.setdefault("BANDORI_LIVE2D_PROFILE", "1")

    from pet.render.live2d import Live2DRenderer

    Live2DRenderer.prepare_qt(False)                   # 必须在 QApplication 之前
    renderer = Live2DRenderer(quality="balanced", fps=60, vsync=False,
                              offscreen=offscreen, show=show)
    return renderer


def _probe_paint_stats(renderer) -> dict[str, float]:
    """从移植件的 `_perf_probe` 里取 paintGL 统计（单位：秒 → 毫秒）。"""
    probe = getattr(renderer.widget, "_perf_probe", None)
    stats = getattr(probe, "_stats", {}) or {}
    out: dict[str, float] = {}
    for key in ("paintGL", "draw_py", "lua_update_draw", "lua_gc", "qt_gl_overhead_est"):
        total, count, worst = stats.get(key, (0.0, 0, 0.0))
        if count:
            out[key] = total / count * 1000.0
            out[f"{key}_max"] = worst * 1000.0
            out[f"{key}_n"] = float(count)
    return out


def _image_stats(path) -> dict[str, object]:
    """统计 PNG：尺寸 / 不透明像素占比 / 内容包围盒（用 Pillow，已是依赖）。"""
    from PIL import Image

    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        width, height = rgba.size
        alpha = rgba.getchannel("A")
        pixels = list(alpha.getdata())
    opaque = sum(1 for value in pixels if value > 8)
    bbox = alpha.getbbox()
    return {
        "width": width,
        "height": height,
        "opaque_pixels": opaque,
        "opaque_ratio": (opaque / float(width * height)) if width and height else 0.0,
        "bbox": bbox,
    }


def cmd_profile(args: argparse.Namespace) -> int:
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--profile（paintGL 耗时探针）")

    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    frames = max(1, int(args.frames))
    out_png = Path(args.snapshot).resolve() if args.snapshot else (APP_ROOT / "_data" / "render_probe.png")

    renderer = _make_renderer(offscreen=not args.window)
    try:
        result = renderer.load_model(model_path,
                                     character=args.character, costume=args.costume)
        print(f"模型清单          : {model_path}")
        print(f"model_format      : {manifest['format']}（渲染器报告 {result.model_format or '-'}）")
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1

        # 抓一帧存图（硬证据：真的画出来了）
        saved = renderer.snapshot(out_png)
        stats = _image_stats(saved)
        print(f"抓帧              : {saved}")
        print(f"  尺寸            : {stats['width']}×{stats['height']}")
        print(f"  不透明像素      : {stats['opaque_pixels']} （{stats['opaque_ratio'] * 100:.1f}%）")
        print(f"  内容包围盒      : {stats['bbox']}")

        # 连续抓帧，让 paintGL 探针有样本
        for _ in range(frames):
            renderer.widget.grabFramebuffer()
        paint = _probe_paint_stats(renderer)
        print(f"paintGL 均值      : {paint.get('paintGL', float('nan')):.2f} ms"
              f"（最差 {paint.get('paintGL_max', float('nan')):.2f} ms，样本 {int(paint.get('paintGL_n', 0))}）")
        print(f"  其中 Lua 更新绘制: {paint.get('lua_update_draw', 0.0):.2f} ms"
              f" / lua_gc {paint.get('lua_gc', 0.0):.2f} ms"
              f" / Qt 开销估计 {paint.get('qt_gl_overhead_est', 0.0):.2f} ms")

        budget_ms = float(args.budget_ms)
        avg = paint.get("paintGL", 999.0)
        has_content = int(stats["opaque_pixels"]) > 1000
        ok = has_content and avg <= budget_ms
        print(f"预算              : paintGL ≤ {budget_ms:.1f} ms，且画面非空（不透明像素 > 1000）")
        print(f"\nprofile: {'PASS' if ok else 'FAIL'}")
        if not has_content:
            print("  ↑ 画面几乎是空的：GL 起来了但模型没画出来（查 stderr 的 Failed to load model）")
        return 0 if ok else 1
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3. --bubble：气泡（M1-5 / D-011 §1）
# --------------------------------------------------------------------------- #
def cmd_bubble(args: argparse.Namespace) -> int:
    """验证气泡：真建出来、真的画得出字、`mode=append` 真的追加、ttl 到期真的淡出并隐藏。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--bubble")

    import time

    from pet.bubble import BubbleWindow

    model_path, _manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    out_png = Path(args.snapshot).resolve() if args.snapshot else (APP_ROOT / "_data" / "bubble_probe.png")
    renderer = _make_renderer(offscreen=True)
    try:
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1

        bubble = BubbleWindow(renderer.widget)
        bubble.attach_pet_window(renderer.widget)

        text = "你，今天也一起加油吧。"
        bubble.show_text(text, ttl_ms=1200, mode="replace")
        for _ in range(20):
            renderer.process_events()
            time.sleep(0.01)

        image = bubble.grab()
        out_png.parent.mkdir(parents=True, exist_ok=True)
        image.save(str(out_png), "PNG")
        stats = _image_stats(out_png)
        print(f"气泡文本          : {bubble.text!r}")
        print(f"气泡尺寸          : {bubble.width()}×{bubble.height()}   可见: {bubble.isVisible()}")
        print(f"抓图              : {out_png}")
        print(f"  不透明像素      : {stats['opaque_pixels']} （{stats['opaque_ratio'] * 100:.1f}%）")

        bubble.show_text("追加一句。", ttl_ms=1200, mode="append")
        renderer.process_events()
        appended = bubble.text
        print(f"append 后文本     : {appended!r}")

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and bubble.isVisible():
            renderer.process_events()
            time.sleep(0.02)
        print(f"ttl 到期后可见    : {bubble.isVisible()}（opacity={bubble.windowOpacity():.2f}）")

        has_text = int(stats["opaque_pixels"]) > 500
        appended_ok = "追加一句" in appended and "你" in appended
        hidden_ok = not bubble.isVisible()
        ok = has_text and appended_ok and hidden_ok
        print("预算              : 有字（不透明像素 > 500）、append 生效、ttl 后隐藏")
        print(f"bubble: {'PASS' if ok else 'FAIL'}")
        if not has_text:
            print("  ↑ 气泡几乎是空的：查 WA_TranslucentBackground / 字体 / 尺寸计算")
        return 0 if ok else 1
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3.5 --act：执行器用**真 Qt 定时器**跑（D-011 #2 的日志证据）
# --------------------------------------------------------------------------- #
def cmd_act(args: argparse.Namespace) -> int:
    """连发 5 次动作，跑真 Qt 事件循环，看 guard token / 3.2 s / 9 s 是否按源码节奏发生。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--act")

    import time

    from PySide6.QtCore import QTimer

    from pet.act import ActExecutor

    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    renderer = _make_renderer(offscreen=True)
    try:
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1

        executor = ActExecutor(
            renderer,
            motion_names=manifest["motion_names"],
            expression_names=manifest["expression_names"],
            character=args.character,
            schedule=lambda delay_ms, fn: QTimer.singleShot(int(delay_ms), fn),
        )

        print(f"模型              : {model_path}（{len(manifest['motion_names'])} 个动作）")
        print("连发 5 次 [smile] ...")
        fired = []
        for i in range(5):
            motion, _started = executor.play_action("[smile]", source=f"burst{i}")
            fired.append(motion)
            renderer.process_events()
            time.sleep(0.05)                          # 50 ms 内连发 5 次，模拟「串味」场景
        print(f"  解析到的动作    : {fired}")
        print(f"  token           : {executor._motion_token}（=5 → 5 次都起了，前 4 轮收尾会被作废）")

        run_seconds = float(args.act_seconds)
        print(f"跑真事件循环 {run_seconds:.1f} s，观察 3.2 s 轮询与 9 s 硬清 ...")
        deadline = time.monotonic() + run_seconds
        while time.monotonic() < deadline:
            renderer.process_events()
            time.sleep(0.01)

        print(f"actions_started   : {executor.actions_started}")
        print(f"idle_restores     : {executor.idle_restores}")
        print(f"hard_clears       : {executor.hard_clears}")
        print(f"stale_callbacks   : {executor.stale_callbacks}")
        # D-042/D-047：动作播完会进入「保持末帧（hold）」——hold 也算完成收尾，
        # 不再强制"必须回 idle 或硬清"（那是 hold_last_frame 之前的语义）。
        print(f"holds             : {executor.holds}（末帧保持，D-042）")
        print(f"hold 面部锁       : {executor.holds_face_locked} 次（D-047 A′）")
        print(f"排队中的 idle     : {executor._pending_idle or '（无）'}")
        ok = (executor.actions_started == 5
              and (executor.idle_restores + executor.hard_clears + executor.holds) == 1)
        print("预算              : 5 次都起动作，且只有最后一轮完成收尾"
              "（回 idle / 硬清 / 保持末帧 hold，合计 1 次）")
        print(f"act: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3.55 --click-probe：D-056/D-059 点击交互探针（双击零副作用 / 单击随机动作不改表情 / R3 不丢点击）
# --------------------------------------------------------------------------- #
def cmd_click_probe(args: argparse.Namespace) -> int:
    """点击交互探针：**真 PetWindow + 真 PetBridge + 真 ActExecutor**（StubRenderer，无真窗）。

    D-056 语义（双击=开聊天窗手势）+ **D-059 修正**（R1/R2/R3），覆盖：

    A. 双击：`pet.hit` 仍发 **2 条**（host 450ms 判定不变），本地点击反应 **0 次**；
       日志无 `click x=…`、无 `expression 'kime'`，表情保持 smile01；
    B. 单击：`pet.hit` 1 条；~280ms 后播 **1 次**点击反应；**不改表情**（R2）；
       动作播完**不 hold 末帧**；动作来自 head bucket 可解析集合；
    C. R1 随机：同一 region 连点 N 次出现 **≥2 种动作**（原版两张 motion 桶 + `random.choice`）；
    D. R4 方案 A 区域可达性：`hit_area_bounds` 归一化下 head/upper_body_* 可达、lower_body 不可达（已知）；
    E. R3：`hit_area_name_at()==""` 时 `pet.hit` **不再丢弃**，area 用 7 区 region 名兜底。
    """
    if not _module_ok("PySide6"):
        return _require_gui("--click-probe")

    import logging as _logging
    from collections import Counter

    from PySide6.QtWidgets import QApplication

    from pet.act import POLL_START_MS
    from pet.bridge import PetBridge
    from pet.click import CLICK_REACTION_DELAY_MS
    from pet.live2d_click_actions import (
        CLICK_MOTION_REGIONS,
        click_motion_region_for_point,
    )
    from pet.modelinfo import load_manifest
    from pet.render.stub import StubRenderer
    from pet.window import PetWindow
    from shared.contracts import Msg

    class _VirtualScheduler:
        """虚拟时钟：手势门 280ms / 执行器 3.2s / 5s 全部确定性推进。"""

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

    class _Capture(_logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.records: list[_logging.LogRecord] = []

        def emit(self, record: _logging.LogRecord) -> None:
            self.records.append(record)

    manifest = load_manifest(args.character, args.costume, args.models_dir)
    renderer = StubRenderer()
    sched = _VirtualScheduler()
    noop_loop = type("_L", (), {"name": "noop", "start": lambda s: None,
                                "spawn": lambda s, c: None, "submit": lambda s, c: None,
                                "stop": lambda s: None})()
    bridge = PetBridge(
        client=type("_C", (), {"inbox": None, "connected": None})(),
        renderer=renderer,
        manifest=manifest,
        loop=noop_loop,
        clock=lambda: sched.now_ms / 1000.0,
        act_schedule=sched,
    )
    sent: list = []
    bridge._send = lambda env: sent.append(env)        # 总线替身：只记录发出消息
    idle_expression = bridge.executor.apply_idle_expression()

    pet_logger = _logging.getLogger("pet")
    old_level, old_propagate = pet_logger.level, pet_logger.propagate
    capture = _Capture()
    pet_logger.setLevel(_logging.INFO)
    pet_logger.propagate = False
    pet_logger.addHandler(capture)

    def _messages() -> list[str]:
        return [record.getMessage() for record in capture.records]

    def _click_lines() -> list[str]:
        return [message for message in _messages() if "click x=" in message]

    def _kime_lines() -> list[str]:
        return [message for message in _messages() if "expression 'kime'" in message]

    #: R1：head region 的 bucket1 在 mashiro 上可解析出的动作集合（D-058 实测）
    head_bucket_motions = {"surprised01", "smile01", "smile02", "smile03"}

    app = QApplication.instance() or QApplication([])
    window = PetWindow(renderer, bridge=bridge, fit_to_model=False, click_schedule=sched)
    failures: list[str] = []
    try:
        print(f"模型              : {manifest.model_path}（{len(manifest.motion_names)} 动作 / "
              f"{len(manifest.expression_names)} 表情）")
        print(f"启动常态表情      : {idle_expression or '（无）'}（持久）")
        print(f"单击反应延迟      : {CLICK_REACTION_DELAY_MS}ms（D-056 手势门）")
        print("")

        # ---- A. 双击 = 开聊天窗手势（零视觉副作用，D-056） ----
        capture.records.clear()
        sent.clear()
        window._on_click(200.0, 60.0, "head")          # 第一击（release）
        window._on_double_click(200.0, 60.0, "head")   # 第二击（WM_LBUTTONDBLCLK）
        sched.advance(CLICK_REACTION_DELAY_MS + 1000)  # 跑过延迟窗口 + 1s
        double_hits = len([env for env in sent if env.type == Msg.PET_HIT])
        double_click_lines = len(_click_lines())
        double_kime_lines = len(_kime_lines())
        double_expression = bridge.executor.current_expression
        print("A. 双击（两次真点击）")
        print(f"  pet.hit 发送        : {double_hits} 条（host 450ms 双击判定/开聊天窗）")
        print(f"  click x=… 日志      : {double_click_lines} 条（期望 0）")
        print(f"  expression 'kime'   : {double_kime_lines} 条（期望 0）")
        print(f"  当前表情            : {double_expression!r}（期望 {idle_expression!r}）")
        if double_hits != 2:
            failures.append(f"双击应发 2 条 pet.hit，实发 {double_hits}")
        if double_click_lines != 0:
            failures.append(f"双击不应有 click x= 日志，实有 {double_click_lines} 条")
        if double_kime_lines != 0:
            failures.append(f"双击不应出现 expression 'kime'，实有 {double_kime_lines} 条")
        if double_expression != idle_expression:
            failures.append(f"双击后表情应保持 {idle_expression!r}，实为 {double_expression!r}")

        # ---- B. 单击：随机动作、**不改表情**（R1/R2）、不 hold（D-056） ----
        capture.records.clear()
        sent.clear()
        window._on_click(200.0, 60.0, "head")
        single_hits = len([env for env in sent if env.type == Msg.PET_HIT])
        sched.advance(CLICK_REACTION_DELAY_MS - 1)
        clicks_before = len(_click_lines())
        sched.advance(1)
        clicks_after = len(_click_lines())
        motion_after_reaction = str(renderer._state.motion)
        expression_after_reaction = bridge.executor.current_expression
        kime_after_click = len(_kime_lines())
        sched.advance(POLL_START_MS)                   # 动作播完（3.2s 轮询）→ 不应 hold
        holds = bridge.executor.holds
        held_params = len(bridge.executor._hold_snapshot)
        sched.advance(POLL_START_MS * 2)               # 远超 5s
        expression_5s = bridge.executor.current_expression
        visual_expression = renderer._state.expression
        print("")
        print("B. 单击（点击反应）")
        print(f"  pet.hit 发送        : {single_hits} 条")
        print(f"  延迟窗口内 click 日志: {clicks_before} 条（期望 0，留给双击取消）")
        print(f"  延迟到期后 click 日志: {clicks_after} 条（期望 1）")
        print(f"  反应动作            : {motion_after_reaction!r}（期望 ∈ {sorted(head_bucket_motions)}）")
        print(f"  反应后表情          : {expression_after_reaction!r}（期望 {idle_expression!r}，R2 不改表情）")
        print(f"  expression 'kime'   : {kime_after_click} 条（期望 0）")
        print(f"  动作播完 hold 次数  : {holds} 次（期望 0，D-056 点击反应不锁末帧）")
        print(f"  hold 锁脸参数       : {held_params} 项（期望 0）")
        print(f"  5s+ 后 current/视觉 : {expression_5s!r} / {visual_expression!r}"
              f"（期望都是 {idle_expression!r}）")
        if single_hits != 1:
            failures.append(f"单击应发 1 条 pet.hit，实发 {single_hits}")
        if clicks_before != 0:
            failures.append(f"单击延迟窗口内不应播反应，实有 {clicks_before} 条 click 日志")
        if clicks_after != 1:
            failures.append(f"单击延迟到期后应播 1 次反应，实有 {clicks_after} 条 click 日志")
        if motion_after_reaction not in head_bucket_motions:
            failures.append(f"head 点击动作应来自 bucket1 可解析集合，实为 {motion_after_reaction!r}")
        if expression_after_reaction != idle_expression:
            failures.append(f"点击后表情应保持 {idle_expression!r}（R2），实为 {expression_after_reaction!r}")
        if kime_after_click != 0:
            failures.append(f"点击不应出现 expression 'kime'，实有 {kime_after_click} 条")
        if holds != 0 or held_params != 0:
            failures.append(f"点击反应不应 hold 末帧/锁脸（holds={holds} 参数={held_params}）")
        if expression_5s != idle_expression or visual_expression != idle_expression:
            failures.append(f"5s+ 后表情应仍为 {idle_expression!r}，实为 {expression_5s!r}/{visual_expression!r}")

        # ---- C. R1 随机：同一 head 点连点 10 次，动作应 ≥2 种（原版 random.choice） ----
        motions_seen: list[str] = []
        capture.records.clear()
        for _ in range(10):
            window._on_click(200.0, 60.0, "head")
            sched.advance(CLICK_REACTION_DELAY_MS)     # 只推进到反应播放
            motions_seen.append(str(renderer._state.motion))
            sched.advance(POLL_START_MS + 100)         # 播完回 idle，清定时器
        distinct_motions = sorted(set(motions_seen))
        after_click_logs = _click_lines()
        print("")
        print(f"C. R1 随机（同一 head 点连点 {len(motions_seen)} 次）")
        print(f"  动作序列            : {motions_seen}")
        print(f"  去重              : {distinct_motions}（期望 ≥2 种）")
        print(f"  修后 click 日志样例 : {after_click_logs[:3]}")
        if len(distinct_motions) < 2:
            failures.append(f"同一点连点动作应有 ≥2 种，实为 {distinct_motions}")
        if not set(distinct_motions) <= head_bucket_motions:
            failures.append(f"动作应来自 head bucket 可解析集合，实为 {distinct_motions}")
        if not any("expression=''" in message for message in after_click_logs):
            failures.append("修后 click 日志应带 expression=''（点击不设表情），实际没有")

        # ---- D. R4 方案 A（保持原版 hit-area bounds 归一化）区域可达性 ----
        # 400×500 下真机实测 body 盒 = (min_x=125, max_x=250, min_y=175, max_y=725)
        body_box = (125.0, 250.0, 175.0, 725.0)
        reachable: set[str] = set()
        for y in (250, 300, 380, 430, 470, 500):
            for x in (130, 180, 240):
                reachable.add(click_motion_region_for_point(x, y, 400, 500, "body", body_box))
        reachable_sorted = sorted(reachable)
        expected_regions = {"head", "upper_body_left", "upper_body_center", "upper_body_right"}
        lower_regions = sorted(r for r in reachable if r.startswith("lower_body"))
        print("")
        print("D. R4 方案 A 区域可达性（body 盒归一化；lower_body 不可达为已知）")
        print(f"  可达 region         : {reachable_sorted}")
        print(f"  head/upper_body_*   : {'PASS' if expected_regions <= reachable else 'FAIL'}")
        print(f"  lower_body_*（已知不可达）: {lower_regions or '（无）'}")
        if not expected_regions <= reachable:
            failures.append(f"head/upper_body_* 应可达，实际可达 {reachable_sorted}")
        if lower_regions:
            failures.append(f"方案 A 下 lower_body 不应可达（已知），实际 {lower_regions}")

        # ---- E. R3：hit_area_name_at()=="" 不丢弃点击，area 用 7 区 region 名兜底 ----
        original_hit_test = renderer.hit_test
        try:
            renderer.hit_test = lambda x, y: ""        # 模拟命中区名拿不到
            sent.clear()
            capture.records.clear()
            raw_area = bridge.request_hit(150.0, 380.0, react=False)
            r3_hits = len([env for env in sent if env.type == Msg.PET_HIT])
            r3_payload_area = sent[0].payload.get("area") if r3_hits else None
        finally:
            renderer.hit_test = original_hit_test
        print("")
        print("E. R3 area='' 不丢弃（原版 area_name 可为空，照样播动作）")
        print(f"  request_hit 返回    : {raw_area!r}（原始命中区名，期望 ''）")
        print(f"  pet.hit 发送        : {r3_hits} 条（期望 1，修前 0）")
        print(f"  payload area 兜底   : {r3_payload_area!r}（期望 7 区 region 名）")
        if raw_area != "":
            failures.append(f"request_hit 应返回原始空命中区名，实为 {raw_area!r}")
        if r3_hits != 1:
            failures.append(f"area='' 时仍应发 1 条 pet.hit（R3），实发 {r3_hits}")
        if r3_payload_area not in CLICK_MOTION_REGIONS:
            failures.append(f"area='' 时 payload area 应用 7 区 region 名，实为 {r3_payload_area!r}")
    finally:
        pet_logger.removeHandler(capture)
        pet_logger.setLevel(old_level)
        pet_logger.propagate = old_propagate
        window.deleteLater()
        app.processEvents()

    print("")
    if failures:
        for item in failures:
            print(f"  - {item}")
        print(f"click-probe: FAIL（{len(failures)} 条）")
        return 1
    print("click-probe: PASS（双击零视觉副作用 / 单击随机动作不改表情 / R3 不丢点击 / R4 区域可达性）")
    return 0


# --------------------------------------------------------------------------- #
# 3.6 --lip：口型重锚（D-013）+ 无双重平滑（D-012）
# --------------------------------------------------------------------------- #
def cmd_lip(args: argparse.Namespace) -> int:
    """两件事：

    A. **D-013 死锁回归**：模拟「一句 → 0.5 s 空档 → 下一句从 at=0 起」的 30 Hz 流，
       贴 `accepted / dropped_late / reanchored`，目标丢帧率 <10%（死锁版是 96%）。
    B. **D-012 无双重平滑**：喂 `0.5 → 0.0` 阶跃，采样移植件低通后的
       `PARAM_MOUTH_OPEN_Y`（即 `widget._lip_sync_level`），应是一条**一阶**指数曲线；
       再喂 `level=1.0` 验证被 `max_open` 压到 0.55。
    """
    import time

    ok = True

    # ---- A. D-013：用 StubRenderer 跑调度逻辑（不需要 GPU） ----
    from pet.bridge import PetBridge
    from pet.modelinfo import load_manifest
    from pet.render.stub import StubRenderer
    from shared import contracts

    manifest = load_manifest(args.character, args.costume, args.models_dir)
    now = [0.0]
    bridge = PetBridge(
        client=type("C", (), {"inbox": None, "connected": None})  # 只用 mailbox/pump，不跑总线
        ,
        renderer=StubRenderer(),
        loop=type("L", (), {"name": "noop", "start": lambda s: None, "spawn": lambda s, c: None,
                            "submit": lambda s, c: None, "stop": lambda s: None})(),
        manifest=manifest,
        clock=lambda: now[0],
        act_schedule=lambda ms, fn: None,
    )

    def feed(at):
        bridge.mailbox.put(contracts.pet_lip(args.character, 0.4, 0.0, at=round(at, 3)))
        bridge.pump()

    total = 0
    for i in range(300):                     # 第一句 10 s @30Hz
        feed(i / 30.0)
        now[0] += 1 / 30.0
        total += 1
    now[0] += 0.5                            # 句间空档 0.5 s（旧实现的死锁触发点）
    for i in range(300):                     # 第二句又从 at=0 起
        feed(i / 30.0)
        now[0] += 1 / 30.0
        total += 1

    drop_ratio = bridge.lip_dropped_late / max(1, total)
    print("D-013 口型重锚（模拟 2 句 / 600 帧 @30Hz，中间 0.5 s 空档）")
    print(f"  收到帧          : {bridge.lip_frames}")
    print(f"  accepted        : {bridge.lip_accepted}")
    print(f"  dropped_late    : {bridge.lip_dropped_late}（{drop_ratio * 100:.2f}%）")
    print(f"  reanchored      : {bridge.lip_reanchored}")
    ok = ok and bridge.lip_accepted == total and drop_ratio < 0.10
    print(f"  判定            : 丢帧率 <10% 且全部接收 → {'PASS' if ok else 'FAIL'}")

    # ---- B. D-012：真渲染器上的低通曲线 ----
    if all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        model_path, _m = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
        renderer = _make_renderer(offscreen=True)
        try:
            result = renderer.load_model(model_path, character=args.character, costume=args.costume)
            if not result.ok:
                print(f"\nD-012 采不到样：{result.error}")
                return 1
            widget = renderer.widget

            def step(target: float, frames: int = 12) -> list[float]:
                renderer.set_lip(target, 0.0)
                samples = []
                for _ in range(frames):
                    widget.grabFramebuffer()
                    samples.append(round(float(widget._lip_sync_level), 4))
                return samples

            widget.set_lip_sync_pose(0.0, 0.0)
            for _ in range(8):
                widget.grabFramebuffer()
            rising = step(0.5, 8)
            falling = step(0.0, 10)

            print("\nD-012 无双重平滑（采样 PARAM_MOUTH_OPEN_Y 的低通输出）")
            print(f"  0 → 0.5 上升   : {rising}")
            print(f"  0.5 → 0 下降   : {falling}")

            # 只取「两边都还没被 <0.01 归零截断」的相邻对，否则最后一步比值是 0 会误判
            ratios = [
                round(falling[i + 1] / falling[i], 3)
                for i in range(len(falling) - 1)
                if falling[i] > 1e-6 and falling[i + 1] > 1e-6
            ]
            first_order = len(ratios) >= 3 and all(0.40 <= r <= 0.50 for r in ratios)
            print(f"  相邻比值        : {ratios[:6]}（一阶低通应≈0.45 恒定；二阶会是变比 S 形）")
            print(f"  一阶判定        : {'PASS' if first_order else 'FAIL'}")

            capped = step(1.0, 20)
            print(f"  喂 level=1.0    : 峰值 {max(capped):.4f}（max_open 应为 0.55）")
            cap_ok = max(capped) <= 0.551
            print(f"  max_open 判定   : {'PASS' if cap_ok else 'FAIL'}")
            ok = ok and first_order and cap_ok
        finally:
            renderer.dispose()
    else:
        print("\nD-012 跳过：缺 PySide6/OpenGL/lupa")

    print(f"\nlip: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


# --------------------------------------------------------------------------- #
# 3.7 --fit：裁窗（D-014 / C3）+ 命中一致性
# --------------------------------------------------------------------------- #
def cmd_fit(args: argparse.Namespace) -> int:
    """量「裁窗前后的窗口尺寸」与「模型屏幕像素高度」——后者必须**不变**（没偷偷缩放）。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--fit")

    from PySide6.QtCore import QPoint, Qt

    from pet.window import PetWindow

    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    # 关键顺序：先建 window（不 show 控件）→ window.show() 里初始化 GL → 再 load_model
    renderer = _make_renderer(offscreen=True, show=False)
    window = None
    try:
        from pet.naming import is_idle_motion

        idle = next((n for n in manifest["motion_names"] if is_idle_motion(n)), "")
        reps = []
        for name in manifest["motion_names"]:
            if name == idle:
                continue
            if name.endswith(("_L", "_R", "_left", "_right")) or "_left" in name or "_right" in name:
                continue          # 方向变体不重复抽样，省一半时间
            reps.append(name)
        window = PetWindow(
            renderer, fit_to_model=True, fit_margin_px=args.fit_margin,
            motion_names=reps, idle_motion=idle,
        )
        # D-024：自证**默认不弹窗**。先离屏拿 GL，拿不到才「show 一次立刻 hide」。
        window.move_to_saved(-1, -1)
        hidden_mode = _show_window_hidden(window, renderer)
        for _ in range(30):
            renderer.process_events()

        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        for _ in range(20):
            renderer.process_events()
        widget = renderer.widget
        canvas_before = (widget.width(), widget.height())

        # ---- 裁窗前的基线（此时 window == canvas，offset=0，窗口坐标 == 画布坐标）----
        base_points = None
        base_rows = _visible_model_rows(renderer, rect=None)
        base_alpha = _framebuffer_alpha(renderer)

        info = window.fit_window_to_model(
            use_union=not args.fit_no_union,
            per_motion_s=args.fit_per_motion,
        )
        for _ in range(20):
            renderer.process_events()

        print(f"模型              : {model_path}（{len(manifest['motion_names'])} 个动作）")
        if not info.get("ok"):
            print(f"fit               : FAIL — {info.get('reason')}")
            return 1

        union = info.get("union") or {}
        print(f"显示模式          : {hidden_mode}（自证默认不弹窗，D-024）")
        print(f"idle 首帧包围盒   : {union.get('idle_bbox')}")
        print(f"动作并集包围盒    : {info['bbox']}"
              f"（抽样 {union.get('motions_sampled')}/{union.get('motions_total')} 个动作）")
        if union.get("wider_than_idle"):
            print(f"撑破 idle 的动作  : {', '.join(union['wider_than_idle'])}"
                  f"（这就是「只按 idle 裁会切掉」的证据）")
        else:
            print("撑破 idle 的动作  : 无（这套模型的待机已是最大范围）")

        canvas_after = (widget.width(), widget.height())
        print(f"画布 canvas_size  : {canvas_before[0]}×{canvas_before[1]}"
              f" → {canvas_after[0]}×{canvas_after[1]}（**必须不变**）")
        print(f"窗口 window_size  : {info['window_before'][0]}×{info['window_before'][1]}"
              f" → {info['window_after'][0]}×{info['window_after'][1]}（边距 {args.fit_margin}px）")
        print(f"裁剪 crop_offset  : {info['offset']}")

        # ---- 验收 1：5 点命中一致性（画布坐标固定，裁剪前后结果必须一致）----
        bbox = info["bbox"]
        bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        points = {
            "头部中心": (bbox[0] + bw // 2, bbox[1] + int(bh * 0.18)),
            "左手": (bbox[0] + int(bw * 0.06), bbox[1] + int(bh * 0.72)),
            "发梢": (bbox[0] + bw // 2, bbox[1] + 3),
            # 空白点用**画布角**：这套模型的 bbox 底边正好压在画布底边（y=500），
            # 下方没有空白可取，所以「右下空白」取画布右下角（x=397 在 bbox 之外，必空白）。
            "右下空白": (canvas_before[0] - 3, canvas_before[1] - 3),
            "左上空白": (2, 2),
        }
        crop = window.crop
        mismatch = []
        skipped: list[str] = []
        matched = 0
        #: 这几个点是「应该在模型实心处」；空白点是**故意**透明的，不参与动画相位跳过
        solid_labels = {"头部中心", "左手", "发梢"}
        print("\n5 点命中一致性（画布坐标 → 裁剪前的窗口坐标 / 裁剪后的窗口坐标 → 反算）")
        for label, (cx, cy) in points.items():
            before_area = renderer.hit_test(float(cx), float(cy))
            before_through = not bool(before_area)
            wx, wy = crop.canvas_to_window(cx, cy) if crop else (cx, cy)
            after_area = window.hit_area_at(wx, wy)
            after_through = window.should_click_through(wx, wy)
            solid_before = bool(renderer.is_opaque(float(cx), float(cy)))
            solid_after = bool(renderer.is_opaque(
                *crop.window_to_canvas(wx, wy)) if crop else renderer.is_opaque(float(wx), float(wy)))
            if label in solid_labels and not solid_before and not solid_after:
                skipped.append(label)
                print(f"  {label:<6} canvas=({cx},{cy}) 两次都非实心（动画相位）→ 跳过")
                continue
            same = (str(before_area or "") == str(after_area or "")) and (before_through == after_through)
            if same:
                matched += 1
            else:
                mismatch.append(label)
            print(f"  {label:<6} canvas=({cx},{cy}) 裁前 area={before_area or '（穿透）':<18}"
                  f" 裁后 window=({wx:.0f},{wy:.0f}) area={after_area or '（穿透）':<18} "
                  f"{'一致' if same else '不一致'}")
        if skipped:
            print(f"  （跳过 {len(skipped)} 个动画相位点：{', '.join(skipped)}；可比 {matched} 个）")

        # ---- 验收 2：屏幕上真正可见的模型像素高度（**同一帧**上对比，避免动画相位漂移）----
        rect = crop.canvas_rect_in_window() if crop else None
        same_frame = _framebuffer_alpha(renderer)      # 只抓一帧，两种矩形都从它算
        ratio = float(widget.devicePixelRatioF() or 1.0)
        rows_full = _rows_from_alpha(same_frame, rect=None, ratio=ratio)
        rows_window = _rows_from_alpha(same_frame, rect=rect, ratio=ratio)
        print(f"\n可见模型行数      : 整张画布 {rows_full} 行 → 窗口矩形内 {rows_window} 行（同一帧上量）")
        print("（按窗口矩形裁画布再数 alpha>8 的行；窗口 = 包围盒 + 边距，模型应完整可见）")
        if rows_window < rows_full:
            print(f"  ↑ 少了 {rows_full - rows_window} 行 —— 包围盒算小了，模型被窗口切掉")

        # ---- D-030 验收：摆放不能被布局/后续事件覆盖（300 ms 后位置必须还在）----
        import time as _time

        from PySide6.QtCore import QRect

        expect_pos = (-int(info["offset"][0]), -int(info["offset"][1]))
        pos_now = (widget.x(), widget.y())
        deadline = _time.monotonic() + 0.3
        while _time.monotonic() < deadline:
            renderer.process_events()
            _time.sleep(0.01)
        pos_later = (widget.x(), widget.y())
        pos_ok = pos_now == expect_pos == pos_later
        print(f"\nwidget.pos        : 现在 {pos_now} → 300 ms 后 {pos_later}"
              f"（必须都 == {expect_pos}）{'PASS' if pos_ok else 'FAIL'}")

        # 窗口 PNG：把画布按窗口矩形裁下来存图 = 用户实际看到的画面
        png = APP_ROOT / ".s2-tmp" / "window_fit.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        try:
            image = widget.grabFramebuffer()
            ratio = float(widget.devicePixelRatioF() or 1.0)
            rect = crop.canvas_rect_in_window() if crop else (0, 0, canvas_before[0], canvas_before[1])
            phys = QRect(int(round(rect[0] * ratio)), int(round(rect[1] * ratio)),
                         int(round(rect[2] * ratio)), int(round(rect[3] * ratio)))
            image.copy(phys).save(str(png), "PNG")
            print(f"窗口 PNG          : {png}（{phys.width()}×{phys.height()}，肉眼确认完整身体）")
        except Exception:                              # noqa: BLE001
            print(f"窗口 PNG          : 保存失败（{type(__import__('sys')).__name__}）")

        # ---- D-031 ②.4：窗口四角（窗口坐标）必须穿透到桌面 ----
        cw, ch = window.width(), window.height()
        corners = [(1, 1), (cw - 2, 1), (1, ch - 2), (cw - 2, ch - 2)]
        corner_through = [window.should_click_through(cx, cy) for cx, cy in corners]
        corners_ok = all(corner_through)
        print(f"窗口四角穿透      : {corner_through} {'PASS' if corners_ok else 'FAIL'}")

        canvas_same = canvas_before == canvas_after
        rows_same = rows_full == rows_window
        hit_same = not mismatch
        ok = canvas_same and rows_same and hit_same and pos_ok and corners_ok and bool(rows_full)
        print(f"\n画布尺寸不变      : {'PASS' if canvas_same else 'FAIL'}")
        print(f"可见像素高度不变  : {'PASS' if rows_same else 'FAIL'}")
        print(f"widget 摆放不反弹 : {'PASS' if pos_ok else 'FAIL'}（D-030）")
        print(f"四角穿透          : {'PASS' if corners_ok else 'FAIL'}（D-031）")
        print(f"5 点命中一致      : {'PASS' if hit_same else 'FAIL'}"
              + ("" if hit_same else f"（不一致：{', '.join(mismatch)}）"))
        print(f"fit: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    finally:
        if window is not None:
            window.close()
        renderer.dispose()


def _framebuffer_alpha(renderer):
    """抓一帧画布 framebuffer → PIL 的 alpha 通道。"""
    import io

    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice

    image = renderer.widget.grabFramebuffer()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    with Image.open(io.BytesIO(bytes(buffer.data()))) as img:
        return img.convert("RGBA").getchannel("A")


def _visible_model_rows(renderer, rect=None, *, alpha_threshold: int = 8) -> int:
    """屏幕上看得见的模型行数（便捷版：自己抓帧）。"""
    alpha = _framebuffer_alpha(renderer)
    try:
        ratio = float(renderer.widget.devicePixelRatioF() or 1.0)
    except Exception:                                  # noqa: BLE001
        ratio = 1.0
    return _rows_from_alpha(alpha, rect=rect, ratio=ratio, alpha_threshold=alpha_threshold)


def _rows_from_alpha(alpha, rect=None, *, ratio: float = 1.0, alpha_threshold: int = 8) -> int:
    """在给定 alpha 图上数「有内容的行数」；``rect`` 是画布里的逻辑矩形（窗口范围）。"""
    import numpy as np

    if rect is not None:
        x, y, w, h = rect
        box = (int(round(x * ratio)), int(round(y * ratio)),
               int(round((x + w) * ratio)), int(round((y + h) * ratio)))
        box = (max(0, box[0]), max(0, box[1]),
               min(alpha.width, box[2]), min(alpha.height, box[3]))
        if box[2] > box[0] and box[3] > box[1]:
            alpha = alpha.crop(box)
    arr = np.frombuffer(alpha.tobytes(), dtype=np.uint8).reshape(alpha.height, alpha.width)
    return int(((arr > alpha_threshold).any(axis=1)).sum())


# --------------------------------------------------------------------------- #
# 3.8 --hitpoints：规则选点 + 夹具（D-021 Q2）
# --------------------------------------------------------------------------- #
FIXTURE_PATH = "tests/fixtures/hit_points.json"


def _alpha_probe(renderer):
    """返回 ``alpha_at(x, y) -> int``（canvas 逻辑坐标）与 dpr。"""
    import numpy as np

    alpha = _framebuffer_alpha(renderer)
    arr = np.frombuffer(alpha.tobytes(), dtype=np.uint8).reshape(alpha.height, alpha.width)
    try:
        ratio = float(renderer.widget.devicePixelRatioF() or 1.0)
    except Exception:                                  # noqa: BLE001
        ratio = 1.0
    height, width = arr.shape

    def alpha_at(x, y) -> int:
        px = int((float(x) + 0.5) * ratio)
        py = int((float(y) + 0.5) * ratio)
        if 0 <= px < width and 0 <= py < height:
            return int(arr[py, px])
        return 0

    return alpha_at, ratio


def cmd_hitpoints(args: argparse.Namespace) -> int:
    """冻结一帧 → 用规则选 5 个点 → 固化夹具 → 复核对（含 AA 边带反例保护）。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--hitpoints")

    from pet.hitpoints import (
        build_fixture,
        load_fixture,
        pick_points,
        save_fixture,
        verify_points,
    )

    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    # 顺序同 --fit：先建 window（控件不 show）→ 窗口 show 里建 GL → 再 load_model。
    # 反过来会：setParent 触发上下文重建 → 抓帧全空 / 裁窗量不到 bbox（踩过）。
    renderer = _make_renderer(offscreen=True, show=False)
    window = None
    try:
        from pet.window import PetWindow as _PetWindow

        window = _PetWindow(renderer, fit_to_model=True, fit_margin_px=args.fit_margin)
        window.move_to_saved(-1, -1)
        hidden_mode = _show_window_hidden(window, renderer)      # D-024：默认不弹窗
        for _ in range(20):
            renderer.process_events()

        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        widget = renderer.widget

        # ---- 冻结一帧（D-021 Q2 第 1 步）：停帧 + 清动作 + 播 idle 抽一帧 ----
        idle = ""
        for name in manifest["motion_names"]:
            if name.lower().startswith("idle"):
                idle = name
                break
        try:
            widget.set_static_render(True)
            widget.model.ClearMotions()
            if idle:
                widget.model.StartMotion(idle, 0, renderer._live2d.MotionPriority.FORCE, True)
        except Exception:                              # noqa: BLE001
            log.debug("冻结失败", exc_info=True)
        for _ in range(10):
            renderer.process_events()
        widget.grabFramebuffer()

        canvas_size = (widget.width(), widget.height())
        bbox = renderer.model_bbox()
        if not bbox:
            print("hitpoints         : FAIL — 量不到包围盒")
            return 1
        alpha_at, ratio = _alpha_probe(renderer)
        print(f"显示模式          : {hidden_mode}（自证默认不弹窗，D-024）")

        fixture_path = Path(FIXTURE_PATH)
        if not fixture_path.is_absolute():
            fixture_path = APP_ROOT / fixture_path
        fixture = None if args.hitpoints_regen else load_fixture(fixture_path)
        generated = False
        if fixture is None:
            points = pick_points(
                bbox=tuple(bbox),
                alpha_at=alpha_at,
                hit_area_name_at=renderer.hit_test,
                canvas_size=canvas_size,
            )
            fixture = build_fixture(model=model_path, costume=args.costume,
                                    canvas_size=canvas_size, points=points)
            save_fixture(fixture_path, fixture)
            generated = True

        print(f"模型              : {model_path}")
        print(f"画布 canvas_size  : {canvas_size[0]}×{canvas_size[1]}（dpr={ratio:.2f}，bbox={tuple(bbox)}）")
        print(f"夹具              : {fixture_path}{'（本轮生成）' if generated else '（复用）'}")
        print("点                : id / canvas / alpha / opaque / area")
        for point in fixture["points"]:
            x, y = int(point["x"]), int(point["y"])
            alpha = alpha_at(x, y)
            print(f"  {point['id']:<12} ({x:>3},{y:>3})  alpha={alpha:>3}  "
                  f"opaque={str(point['expect_opaque']):<5} area={point['expect_area'] or '（穿透）'}"
                  f"{'  [degraded]' if point.get('degraded') else ''}")

        problems = verify_points(
            fixture=fixture,
            alpha_at=alpha_at,
            hit_area_name_at=renderer.hit_test,
        )
        # ---- 裁剪前后一致性：同一 canvas 点 → 窗口坐标 → 再算一次 ----
        info = window.fit_window_to_model(use_union=False)
        for _ in range(10):
            renderer.process_events()

        mismatch = 0
        if info.get("ok") and window.crop is not None:
            crop = window.crop
            for point in fixture["points"]:
                cx, cy = int(point["x"]), int(point["y"])
                before = str(renderer.hit_test(float(cx), float(cy)) or "")
                wx, wy = crop.canvas_to_window(cx, cy)
                after = window.hit_area_at(wx, wy)
                back = crop.window_to_canvas(wx, wy)
                roundtrip = abs(back[0] - cx) + abs(back[1] - cy)
                same = before == after and roundtrip <= 1
                if not same:
                    mismatch += 1
                    print(f"  [{point['id']}] 裁前 {before!r} / 裁后 {after!r} / 回算误差 {roundtrip}px → 不一致")
        else:
            print("（裁窗失败，跳过裁剪前后一致性）")

        if window is not None:
            window.close()

        ok = not problems and mismatch == 0
        print(f"\n夹具复核          : {'PASS' if not problems else 'FAIL'}")
        for item in problems:
            print("  -", item)
        print(f"裁剪前后一致      : {'PASS' if mismatch == 0 else 'FAIL'}")
        print(f"hitpoints: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    finally:
        try:
            renderer.widget.set_static_render(False)
        except Exception:                              # noqa: BLE001
            pass
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3.9 --canvas-probe：画布尺寸扫描（D-027，P0「只看到半个头」）
# --------------------------------------------------------------------------- #
def cmd_canvas_probe(args: argparse.Namespace) -> int:
    """同一模型跑三组画布尺寸，各存一张 PNG，并把三个缩放源打出来（D-026/D-027）。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--canvas-probe")

    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    out_dir = APP_ROOT / ".s2-tmp"
    out_dir.mkdir(parents=True, exist_ok=True)
    renderer = _make_renderer(offscreen=True)          # 无窗口，D-024
    try:
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        widget = renderer.widget
        print(f"模型              : {model_path}")
        print(f"dpr={widget.devicePixelRatioF():.2f}  _system_scale={widget._system_scale}")
        print(f"PNG 输出          : {out_dir}")

        sizes = [(400, 500), (600, 750), (800, 1000)]
        rows = []
        for width, height in sizes:
            renderer.resize(width, height)
            for _ in range(30):
                renderer.process_events()
            widget.grabFramebuffer()
            bbox = renderer.model_bbox()
            png = out_dir / f"canvas_{width}x{height}.png"
            image = widget.grabFramebuffer()
            image.save(str(png), "PNG")
            model_px = (bbox[3] - bbox[1]) if bbox else 0

            # ---- D-026：三个缩放源 ----
            adapter_w = getattr(widget.model, "_width", None)
            adapter_h = getattr(widget.model, "_height", None)
            delegate = getattr(widget.model, "_delegate", None)
            if delegate is not None:
                adapter_w = getattr(delegate, "_width", adapter_w)
                adapter_h = getattr(delegate, "_height", adapter_h)
            layout = "N/A"
            setting = getattr(widget.model, "modelSetting", None)
            getter = getattr(setting, "getLayout", None) if setting is not None else None
            if callable(getter):
                try:
                    layout = getter()
                except Exception:                      # noqa: BLE001
                    layout = "getLayout() 抛异常"
            matrix = getattr(widget.model, "matrixManager", None)
            matrix_info = "N/A"
            if matrix is not None:
                try:
                    matrix_info = (f"screenToScene(0,0)={matrix.screenToScene(0.0, 0.0)} "
                                   f"(w,0)={matrix.screenToScene(float(width), 0.0)} "
                                   f"(0,h)={matrix.screenToScene(0.0, float(height))}")
                except Exception:                      # noqa: BLE001
                    matrix_info = "screenToScene 失败"

            print(f"\n=== canvas {width}×{height} ===")
            print(f"  widget 逻辑尺寸 : {widget.width()}×{widget.height()}")
            print(f"  adapter _width/_height : {adapter_w} / {adapter_h}")
            print(f"  modelSetting.getLayout(): {layout}")
            print(f"  matrix          : {matrix_info}")
            print(f"  alpha bbox      : {bbox}")
            print(f"  模型像素高      : {model_px}")
            print(f"  PNG             : {png}")
            rows.append((width, height, adapter_w, adapter_h, bbox, model_px, str(png)))

        print("\n=== 汇总（canvas / adapter / bbox / 模型像素高）===")
        for width, height, adapter_w, adapter_h, bbox, model_px, png in rows:
            print(f"  {width:>4}×{height:<4}  adapter={adapter_w}×{adapter_h}  "
                  f"bbox={bbox}  模型高={model_px}px")
        print("\n判据：哪一组「整个模型都落在画布内、不贴边」，那组就是正确画布。")
        return 0
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3.95 --face-probe：动作播放/保持期间的面部参数采样（D-046 排查）
# --------------------------------------------------------------------------- #
FACE_PARAMS = [
    "PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN", "PARAM_EYE_L_SMILE", "PARAM_EYE_R_SMILE",
    "PARAM_EYE_BALL_Y", "PARAM_ANGLE_Y", "PARAM_MOUTH_FORM_01", "PARAM_BREATH",
]


def _lua_param_reader(renderer):
    """返回 ``read(param_id) -> float``：直接读 Lua 引擎里模型的当前参数值。

    为什么不用 Python 侧：移植件的 shim **没有** getParameter 接口，而 Lua 的
    modelContext 参数值才是 motion/expression/physics 结算后的真实值。

    P1-13/H2（2026-12-01）：改为走 ``renderer.get_param`` 的**只读扫描**版本。
    旧实现直接 ``live2DModel:getParamFloat(name)``，名字查不到时引擎会追加一个同名
    dummy 参数并缓存错误索引（hold 写回会落空，表现为眼睛从末帧恢复 1.000）。
    ``renderer.get_param`` 现在按 ``paramIdList`` 扫描、绝不污染参数表。
    """
    getter = getattr(renderer, "get_param", None)
    if callable(getter):
        def read(param_id: str) -> float:
            try:
                value = getter(str(param_id))
            except Exception:                          # noqa: BLE001
                return -1.0
            return -1.0 if value is None else float(value)

        return read
    # 兜底：旧渲染器没有 get_param 时才直接用 Lua（只会在自证旧件上走到）
    module = renderer.widget.model._delegate._module
    lua = module._lua
    rend = renderer.widget.model._delegate._renderer
    reader = lua.eval(
        "function(rend, id) "
        "local lm = rend.model.live2DModel "
        "local mc = lm ~= nil and lm.modelContext or nil "
        "if mc == nil then return -1 end "
        "local target = tostring(id) "
        "for i = 1, #mc.paramIdList do "
        "  if tostring(mc.paramIdList[i]) == target then return mc:getParamFloat(i - 1) end "
        "end "
        "return -1 end"
    )

    def read(param_id: str) -> float:
        try:
            return float(reader(rend, str(param_id)))
        except Exception:                              # noqa: BLE001
            return -1.0

    return read


def _face_trial(renderer, read, *, label: str, motion: str,
                expression: str = "", clear_before: bool = False,
                hold_s: float = 1.0) -> dict:
    widget = renderer.widget
    print(f"\n=== TRIAL {label}：motion={motion} expression={expression or '-'} "
          f"clear_before={clear_before} ===")
    if expression:
        renderer.set_expression(expression)
        for _ in range(20):
            widget.grabFramebuffer()
    if clear_before:
        renderer.set_expression("default")
        for _ in range(20):
            widget.grabFramebuffer()
    print("  动作前：" + " ".join(f"{p.replace('PARAM_', '')}={read(p):.3f}" for p in FACE_PARAMS[:2]))

    import time as _time

    started_at = _time.monotonic()
    renderer.start_motion(motion, loop=False)
    rows: list[tuple[float, bool, dict]] = []
    finished_at = None
    while True:
        widget.grabFramebuffer()
        elapsed = _time.monotonic() - started_at
        finished = bool(renderer.is_motion_finished())
        if finished and finished_at is None:
            finished_at = elapsed
        rows.append((elapsed, finished, {p: read(p) for p in FACE_PARAMS}))
        if finished_at is not None and elapsed - finished_at > hold_s:
            break
        if elapsed > 12:
            break

    closed_windows: list[tuple[float, float | str]] = []
    window_start = None
    for elapsed, _finished, values in rows:
        if values["PARAM_EYE_L_OPEN"] < 0.8 and window_start is None:
            window_start = elapsed
        elif values["PARAM_EYE_L_OPEN"] >= 0.95 and window_start is not None:
            closed_windows.append((round(window_start, 3), round(elapsed, 3)))
            window_start = None
    if window_start is not None:
        closed_windows.append((round(window_start, 3), "未恢复"))

    print(f"  motion_finished_at = {finished_at and round(finished_at, 3)} s / 采样 {len(rows)} 帧")
    print(f"  EYE_L_OPEN < 0.8 的窗口: {closed_windows[:6]}")
    print("  t     fin  EYE_L_OPEN EYE_L_SMILE BALL_Y  ANGLE_Y MOUTH_01 BREATH")
    for target in (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0,
                   (finished_at or 4.67) - 0.05, (finished_at or 4.67) + 0.01,
                   (finished_at or 4.67) + 0.1, (finished_at or 4.67) + 0.5):
        near = min(rows, key=lambda row: abs(row[0] - float(target)))
        if abs(near[0] - float(target)) > 0.04:
            continue
        v = near[2]
        print("  %5.2f  %d  %9.3f %10.3f %7.3f %8.3f %7.3f %6.3f" % (
            near[0], int(near[1]), v["PARAM_EYE_L_OPEN"], v["PARAM_EYE_L_SMILE"],
            v["PARAM_EYE_BALL_Y"], v["PARAM_ANGLE_Y"], v["PARAM_MOUTH_FORM_01"],
            v["PARAM_BREATH"]))
    return {"finished_at": finished_at, "closed_windows": closed_windows, "rows": rows}


def _hold_face_trial(renderer, read, executor, *, label: str, motion: str,
                     expression: str = "", clear_before: bool = False,
                     hold_s: float = 1.0) -> dict:
    """B 真机流程：持久表情 → 动作前 clear → ActExecutor 播动作 → **hold 锁脸**期间采样。

    P1-13/H2：旧 ``_face_trial`` 只是 ``renderer.start_motion()``，动作结束后引擎立刻把
    眼睛写回 1.000（根本没有 hold），所以它打印的「保持末帧」不是产品行为。这里走
    真实执行器（与 ``pet.window`` 同一条 ``ActExecutor`` 路径），保持期间的
    ``EYE_L_OPEN`` 才代表用户看到的脸。
    """
    import time as _time

    widget = renderer.widget
    print(f"\n=== TRIAL {label}：motion={motion} expression={expression or '-'} "
          f"clear_before={clear_before}（ActExecutor hold）===")
    if expression:
        applied = executor.apply_idle_expression(expression)
        print(f"  持久表情：{applied or '（无）'}")
    if clear_before:
        executor.clear_expression("face-probe B 真机流程")
    print("  动作前：" + " ".join(f"{p.replace('PARAM_', '')}={read(p):.3f}"
                                for p in FACE_PARAMS[:2]))

    baseline = executor.holds_face_locked
    executor.play_action(motion, source="probe")
    rows: list[tuple[float, bool, dict]] = []
    started_at = _time.monotonic()
    hold_at = None
    while True:
        renderer.process_events()
        widget.grabFramebuffer()
        now = _time.monotonic()
        elapsed = now - started_at
        locked = executor.holds_face_locked > baseline
        if locked and hold_at is None:
            hold_at = now
        rows.append((elapsed, locked, {p: read(p) for p in FACE_PARAMS}))
        if hold_at is not None and now - hold_at > hold_s:
            break
        if elapsed > 14.0:
            break
        _time.sleep(0.005)

    snapshot = dict(executor._hold_snapshot)
    eye_reference = float(snapshot.get("PARAM_EYE_L_OPEN",
                                       snapshot.get("PARAM_EYE_R_OPEN", float("nan"))))
    hold_rows = [row for row in rows if row[1]]
    transition = hold_rows[:2]                       # 进 hold 的头两帧是过渡
    steady_rows = (hold_rows[2:] or hold_rows)
    left_values = [row[2]["PARAM_EYE_L_OPEN"] for row in steady_rows
                   if row[2]["PARAM_EYE_L_OPEN"] == row[2]["PARAM_EYE_L_OPEN"]]
    right_values = [row[2]["PARAM_EYE_R_OPEN"] for row in steady_rows
                    if row[2]["PARAM_EYE_R_OPEN"] == row[2]["PARAM_EYE_R_OPEN"]]
    # 微生命眨眼会把双眼一起压低；取 hold 期间**峰值**代表锁住的脸（眨眼是瞬态）。
    eye_max_l = max(left_values) if left_values else float("nan")
    eye_max_r = max(right_values) if right_values else float("nan")
    held_level = max([value for value in (eye_max_l, eye_max_r) if value == value],
                     default=float("nan"))
    breath_values = [row[2]["PARAM_BREATH"] for row in steady_rows
                     if row[2]["PARAM_BREATH"] == row[2]["PARAM_BREATH"]]
    breath_span = (max(breath_values) - min(breath_values)) if breath_values else 0.0
    eye_pair_rows = [(row[2]["PARAM_EYE_L_OPEN"], row[2]["PARAM_EYE_R_OPEN"])
                     for row in steady_rows]
    eye_pair_rows = [(left, right) for left, right in eye_pair_rows
                     if left == left and right == right]
    hold_triggered = bool(hold_rows)
    face_ok = hold_triggered and abs(held_level - eye_reference) <= 0.05
    # H2 的严格判据：末帧眼睛不是睁开的（笑/闭眼），保持期间却回到 >=0.95 → 恢复失败。
    restored_to_open = (eye_reference == eye_reference and eye_reference < 0.8
                        and held_level == held_level and held_level >= 0.95)
    sym_ok = (eye_max_l == eye_max_l and eye_max_r == eye_max_r
              and abs(eye_max_l - eye_max_r) <= 0.05)
    motion_finished_at = next((row[0] for row in rows if row[1]), None)

    print(f"  hold 触发              : {executor.holds_face_locked - baseline} 次"
          f"（进入 hold @ {hold_at - started_at if hold_at else float('nan'):.3f}s）")
    print(f"  末帧快照 EYE           : L={snapshot.get('PARAM_EYE_L_OPEN')} "
          f"R={snapshot.get('PARAM_EYE_R_OPEN')}（快照 {len(snapshot)} 项）")
    print(f"  hold 期间 EYE 峰值      : L={eye_max_l:.3f} R={eye_max_r:.3f}"
          f"（与末帧差={abs(held_level - eye_reference):.3f}，判据 ≤0.05）")
    print(f"  hold 期间 PARAM_BREATH  : 幅度 {breath_span:.4f}（判据 >0.01 → 没锁死全身）")
    print(f"  hold 期间双眼对称       : 峰值差 {abs(eye_max_l - eye_max_r):.3f}（判据 ≤0.05）")
    if not (hold_triggered and face_ok and not restored_to_open and sym_ok):
        print("  [hold 前 10 帧 L/R]    :",
              [(round(row[0], 3), round(row[2]["PARAM_EYE_L_OPEN"], 3),
                round(row[2]["PARAM_EYE_R_OPEN"], 3)) for row in hold_rows[:10]])
    print("  B 判定                  : hold=%s 眼睛不被恢复=%s 呼吸仍在动=%s 双眼对称=%s → %s"
          % ("PASS" if hold_triggered else "FAIL",
             "FAIL" if restored_to_open else ("PASS" if face_ok else "FAIL"),
             "PASS" if breath_span > 0.01 else "FAIL",
             "PASS" if sym_ok else "FAIL",
             "PASS" if (hold_triggered and face_ok and not restored_to_open
                        and breath_span > 0.01 and sym_ok) else "FAIL"))
    return {
        "label": label,
        "rows": rows,
        "hold_rows": hold_rows,
        "transition_rows": len(transition),
        "eye_reference": eye_reference,
        "eye_max_l": eye_max_l,
        "eye_max_r": eye_max_r,
        "held_level": held_level,
        "breath_span": breath_span,
        "eye_med_diff": abs(eye_max_l - eye_max_r),
        "hold_triggered": hold_triggered,
        "face_ok": face_ok,
        "restored_to_open": restored_to_open,
        "sym_ok": sym_ok,
        "motion_finished_at": motion_finished_at,
    }


def cmd_face_probe(args: argparse.Namespace) -> int:
    """D-046 排查：动作播放中/保持期间，脸部参数逐帧采样（定位"提前恢复"发生在哪一帧）。"""
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--face-probe")
    model_path, _manifest = _manifest_for(args.character, args.costume, args.models_dir,
                                          getattr(args, "model_path", ""))
    renderer = _make_renderer(offscreen=True)
    try:
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        read = _lua_param_reader(renderer)
        renderer.widget.grabFramebuffer()
        print("模型              :", model_path)
        print("动作前参数        :", " ".join(f"{p.replace('PARAM_', '')}={read(p):.3f}"
                                              for p in FACE_PARAMS))
        # ---- A′（D-047）：走 ActExecutor，验证 hold 期间面部锁 + 微生命 ----
        import time as _time

        from PySide6.QtCore import QTimer

        from pet.act import HOLD_FACE_PARAMS, ActExecutor

        executor = ActExecutor(
            renderer,
            motion_names=list(_manifest["motion_names"]),
            expression_names=list(_manifest["expression_names"]),
            character=str(args.character),
            default_expression="default",
            idle_expression=str(args.idle_expression or "smile02"),
            schedule=lambda delay_ms, fn: QTimer.singleShot(int(delay_ms), fn),
            clock=_time.monotonic,
            hold_max_ms=int(args.hold_max_ms),
        )
        failures: list[str] = []
        print("\n=== TRIAL A′（D-047：执行器 + hold 面部锁）motion=%s ===" % args.face_motion)
        executor.play_action(args.face_motion, source="probe")
        last_frame_eye = read("PARAM_EYE_L_OPEN")
        samples = []                                   # (t, locked, EYE_L_OPEN, BREATH, EYE_R_OPEN)
        started = _time.monotonic()
        lock_wait_deadline = started + 12.0
        while True:
            renderer.process_events()
            renderer.widget.grabFramebuffer()
            now = _time.monotonic()
            locked = executor.holds_face_locked > 0
            eye = read("PARAM_EYE_L_OPEN")
            eye_r = read("PARAM_EYE_R_OPEN")
            breath = read("PARAM_BREATH")
            if not locked:
                last_frame_eye = eye
            samples.append((now, locked, eye, breath, eye_r))
            if locked and samples[-1][0] > 0:
                # hold 开始后继续采 0.6 s 再收尾
                hold_started_at = next((row[0] for row in samples if row[1]), now)
                if now - hold_started_at > 0.6:
                    break
            if now > lock_wait_deadline:
                break
            _time.sleep(0.005)

        hold_rows = [row for row in samples if row[1]]
        eye_reference = float(executor._hold_snapshot.get("PARAM_EYE_L_OPEN", float("nan")))
        eye_after = [row[2] for row in hold_rows]
        if eye_after:
            # 眨眼帧（明显低于末帧）剔除，用中位数判定（D-047 A′ 第 6 条）
            threshold = max(0.2, eye_reference * 0.5)
            steady = [value for value in eye_after if abs(value - eye_reference) <= max(0.2, abs(eye_reference) * 0.5)
                      ] or eye_after
            steady.sort()
            median_eye = steady[len(steady) // 2]
        else:
            steady, median_eye = [], float("nan")
        breath_values = [row[3] for row in hold_rows if row[3] == row[3]]
        breath_span = (max(breath_values) - min(breath_values)) if breath_values else 0.0
        # task-35：hold 期间双眼对称校验（真机「一只眼闭一只眼」的回归项）
        sym_rows = hold_rows[2:]                    # 去掉 hold 起始过渡帧（引擎 release 残留）
        eye_pair_rows = [(row[2], row[4]) for row in sym_rows
                         if row[2] == row[2] and row[4] == row[4]]
        eye_sym_max = max((abs(left - right) for left, right in eye_pair_rows), default=0.0)
        import statistics as _stats
        eye_med_l = _stats.median([p[0] for p in eye_pair_rows]) if eye_pair_rows else float("nan")
        eye_med_r = _stats.median([p[1] for p in eye_pair_rows]) if eye_pair_rows else float("nan")
        eye_med_diff = abs(eye_med_l - eye_med_r)
        worst_pair = max(eye_pair_rows, key=lambda pair: abs(pair[0] - pair[1]),
                         default=None)
        print("  holds_face_locked      : %d" % executor.holds_face_locked)
        print("  hold 对称基准          : L=R=%.3f（末帧不对称修正 %d 次）"
              % (executor._hold_eye_open_base, executor.hold_eye_symmetry_fixes))
        print("  末帧快照 EYE_L_OPEN    : %.3f" % eye_reference)
        print("  finish 后引擎写回       : %.3f（不锁就是这个值 → trial A 的 1.000）" % last_frame_eye)
        print("  hold 期间 EYE_L_OPEN    : 样本 %d，稳态中位数 %.3f（与末帧差=%.3f，判据 ≤0.02）"
              % (len(eye_after), median_eye, abs(median_eye - eye_reference)))
        print("  hold 期间 PARAM_BREATH  : 样本 %d，幅度 %.4f（判据 >0.01 → 没锁死全身）"
              % (len(breath_values), breath_span))
        print("  hold 期间双眼对称       : 配对样本 %d，|EYE_L-EYE_R| max=%.3f / 中位差=%.3f（判据 中位差≤0.05→双眼同值）"
              % (len(eye_pair_rows), eye_sym_max, eye_med_diff))
        if worst_pair is not None and eye_sym_max > 0.05:
            print("  [双眼不对称样例]      : L=%.3f R=%.3f（hold 采样中出现，判据 ≤0.05）"
                  % (worst_pair[0], worst_pair[1]))
        face_ok = bool(eye_after) and abs(median_eye - eye_reference) <= 0.02
        breath_ok = breath_span > 0.01
        locked_ok = executor.holds_face_locked >= 1
        sym_ok = bool(eye_pair_rows) and eye_med_diff <= 0.05
        a_prime_ok = face_ok and breath_ok and locked_ok and sym_ok
        print("  A′ 判定                : 面部锁=%s 呼吸仍在动=%s hold 触发=%s 双眼对称=%s → %s"
              % ("PASS" if face_ok else "FAIL", "PASS" if breath_ok else "FAIL",
                 "PASS" if locked_ok else "FAIL", "PASS" if sym_ok else "FAIL",
                 "PASS" if a_prime_ok else "FAIL"))
        if not a_prime_ok:
            failures.append("A′ hold 面部锁/微生命断言失败")
        executor.reset("face-probe A′ 收尾")
        renderer.widget.grabFramebuffer()

        # A：纯动作（判断动作文件本身是否中途把脸恢复；**没有 hold**，只看动作轨迹）
        trial_a = _face_trial(renderer, read, label="A 纯动作（无表情）", motion=args.face_motion)
        # B：真机流程（先有持久表情 → 动作前清成 default，与 pet/_handle_action 一致）+
        #    ActExecutor hold 面部锁。P1-13：这里必须走执行器，否则引擎在 finish 后
        #    立刻把眼睛写回 1.000，打印出来的「保持末帧」不是产品行为。
        trial_b = _hold_face_trial(
            renderer, read, executor,
            label="B 真机流程（持久 smile01 → 动作前清 default）",
            motion=args.face_motion, expression="smile01", clear_before=True)
        # 结论行（给 progress 直接贴）
        print("\n结论线索：")
        if trial_a["finished_at"]:
            print(f"  A 纯动作：eyes 闭合窗口 {trial_a['closed_windows']}，"
                  f"motion_finished_at={trial_a['finished_at']:.3f}s（无 hold，仅动作轨迹）")
        print(f"  B 真机流程：motion_finished_at={trial_b['motion_finished_at']}，"
              f"末帧 EYE={trial_b['eye_reference']:.3f} → hold 峰值 L={trial_b['eye_max_l']:.3f} "
              f"R={trial_b['eye_max_r']:.3f}")
        if trial_b["restored_to_open"]:
            print("  B 保持末帧：**H2 成立——动作结束进 hold 后眼睛被恢复成全开（不符合 manual-checks ⑨）**")
            failures.append("B hold 期间 EYE 被恢复（H2）")
        elif not trial_b["hold_triggered"]:
            print("  B 保持末帧：**FAIL——根本没有进入 hold**")
            failures.append("B 未进入 hold（face-probe 没覆盖到产品路径）")
        elif not trial_b["face_ok"]:
            print("  B 保持末帧：**FAIL——hold 稳态与末帧快照不一致**")
            failures.append("B hold 稳态与末帧快照不一致")
        elif not trial_b["sym_ok"]:
            print("  B 保持末帧：**FAIL——hold 期间双眼不对称**")
            failures.append("B hold 期间双眼不对称")
        else:
            print("  B 保持末帧：hold 期间眼睛保持末帧（H2 已修，符合 manual-checks ⑨）")
        executor.reset("face-probe 收尾")
        if failures:
            print("")
            for item in failures:
                print(f"  - {item}")
            print(f"face-probe: FAIL（{len(failures)} 条）")
            return 1
        print("face-probe: PASS（A′ 面部锁/微生命 + B 真机流程 hold 眼睛不被恢复）")
        return 0
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 3.97 --mouth-probe：口型只读探针（D-050 ②，方案 A）
# --------------------------------------------------------------------------- #
MOUTH_PARAMS = [
    "PARAM_MOUTH_OPEN_Y", "PARAM_MOUTH_SCALE", "PARAM_MOUTH_FORM_01",
    "PARAM_MOUTH_FORM_Y", "PARAM_MOUTH_FORM",
]
MOUTH_LEVELS = (0.1, 0.3, 0.55, 0.63, 0.8)   # 首脑扩：0.55→0.63（D-052 上限 A/B）→0.8 看饱和


def _framebuffer_rgb(renderer):
    """抓一帧并返回 numpy RGB 数组（物理像素，HxWx3）。"""
    import io

    import numpy as np
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice

    image = renderer.widget.grabFramebuffer()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    with Image.open(io.BytesIO(bytes(buffer.data()))) as img:
        return np.asarray(img.convert("RGB"))


def _mouth_visual_metric(renderer, bbox) -> tuple[int, int, int]:
    """嘴部区域「视觉张开幅度」客观值：暗色像素数（张嘴会露出暗色口腔）。

    区域取模型 bbox 下 1/3、中心 ±40px（逻辑坐标），按 dpr 换算到物理像素。
    """
    import numpy as np

    try:
        rgb = _framebuffer_rgb(renderer)
    except Exception:                                  # noqa: BLE001
        return (0, 0, 0)
    try:
        ratio = float(renderer.widget.devicePixelRatioF() or 1.0)
    except Exception:                                  # noqa: BLE001
        ratio = 1.0
    if not bbox:
        return (0, 0, 0)
    left, upper, right, lower = bbox
    centre_x = (left + right) / 2.0
    span = max(1.0, lower - upper)
    # 嘴部区域：**头部下缘**（bbox 顶往下 26%–42%）。D-050 原文写"bbox 下 1/3"，
    # 但那实测落在裙摆/手上（bbox 覆盖全身），所以按语义取头部的嘴/下巴带。
    region_top = upper + span * 0.26
    region_bottom = upper + span * 0.42
    x0 = int(max(0, (centre_x - 40) * ratio))
    x1 = int(min(rgb.shape[1], (centre_x + 40) * ratio))
    y0 = int(max(0, region_top * ratio))
    y1 = int(min(rgb.shape[0], region_bottom * ratio))
    if x1 <= x0 or y1 <= y0:
        return (0, 0, 0)
    patch = rgb[y0:y1, x0:x1].astype(np.int16)
    luminance = patch[:, :, 0] * 0.299 + patch[:, :, 1] * 0.587 + patch[:, :, 2] * 0.114
    dark = luminance < 80
    reddish = (patch[:, :, 0] - patch[:, :, 1]) > 25
    mouth = dark | reddish
    dark_rows = int((dark.any(axis=1)).sum())
    return (int(dark.sum()), int(mouth.sum()), dark_rows)


def _mouth_levels(renderer, read, label: str, bbox, *, level_s: float = 0.5,
                  extra: dict[str, float] | None = None) -> list[dict]:
    """对 0.1 / 0.3 / 0.55 / 0.63 / 0.8 各档 lip level 稳定 0.5 s，读引擎参数 + 视觉指标。

    ``extra``：每帧额外写入的引擎参数（D-052 实验：如 ``{"PARAM_MOUTH_SCALE": 0.35}``）。
    """
    import time as _time

    widget = renderer.widget
    rows: list[dict] = []
    print(f"\n--- {label} ---")
    print("  level   " + " ".join(f"{p.replace('PARAM_MOUTH_', ''):>10}" for p in MOUTH_PARAMS)
          + "   暗像素  嘴部像素  暗行数")
    for level in MOUTH_LEVELS:
        samples: list[dict[str, float]] = []
        deadline = _time.monotonic() + level_s
        while _time.monotonic() < deadline:
            # 180 ms 超时会归零，所以每帧都重申目标值
            widget.set_lip_sync_pose(float(level), 0.0)
            for param_id, value in (extra or {}).items():
                try:
                    renderer.set_param(str(param_id), float(value))
                except Exception:                      # noqa: BLE001
                    pass
            widget.grabFramebuffer()
            renderer.process_events()
            values = {}
            for param_id in MOUTH_PARAMS:
                try:
                    values[param_id] = read(param_id)
                except Exception:                      # noqa: BLE001
                    values[param_id] = None
            samples.append(values)
            _time.sleep(0.004)
        # 取后 1/3 样本的中位数（前段是低通爬升）
        tail = samples[max(1, int(len(samples) * 2 / 3)):] or samples
        medians = {}
        for param_id in MOUTH_PARAMS:
            raw = [row[param_id] for row in tail if row.get(param_id) is not None]
            medians[param_id] = sorted(raw)[len(raw) // 2] if raw else None
        dark, mouth, dark_rows = _mouth_visual_metric(renderer, bbox)
        row = {"level": float(level), "params": medians, "dark": dark, "mouth": mouth,
               "dark_rows": dark_rows}
        rows.append(row)
        pretty = []
        for param_id in MOUTH_PARAMS:
            value = medians[param_id]
            pretty.append("     n/a" if value is None else f"{value:10.3f}")
        print(f"  {level:5.2f}   " + " ".join(pretty) + f"  {dark:7d} {mouth:8d} {dark_rows:9d}")
    widget.set_lip_sync_pose(0.0, 0.0)
    for _ in range(10):
        widget.grabFramebuffer()
        renderer.process_events()
    return rows


def cmd_mouth_probe(args: argparse.Namespace) -> int:
    """D-050 ②：口型只读探针（off-screen、不改行为）。

    三组上下文 × 三档 level，读引擎参数 + 嘴部暗像素数（视觉张开幅度代理）。
    """
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--mouth-probe")
    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                                         getattr(args, "model_path", ""))
    renderer = _make_renderer(offscreen=True)
    # D-052：探针要能测 >0.55 的候选上限 → 把渲染 clamp 放宽到最高档（只影响本进程）。
    try:
        renderer.widget.set_lip_sync_max_open(max(MOUTH_LEVELS))
    except Exception:                                  # noqa: BLE001
        pass
    try:
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        read = _lua_param_reader(renderer)
        renderer.widget.grabFramebuffer()
        bbox = renderer.model_bbox()
        print("模型              :", model_path)
        print("可见 bbox         :", bbox)
        print("lip levels        :", MOUTH_LEVELS, "（每档稳定 %.1fs）" % 0.5)

        # A. 纯模型
        rows_a = _mouth_levels(renderer, read, "A 纯模型（无表情、无动作）", bbox)

        # D-052 实验：嘴部缩放叠加（MOUTH_SCALE=+0.35）能否把"张嘴"视觉放大
        rows_d = _mouth_levels(renderer, read, "D 嘴部缩放 +0.35（视觉放大实验）", bbox,
                               extra={"PARAM_MOUTH_SCALE": 0.35})

        # B. 持久 smile01 表情（D-039 的持久表情路径）
        try:
            renderer.set_expression("smile01")
            for _ in range(12):
                renderer.widget.grabFramebuffer()
                renderer.process_events()
            rows_b = _mouth_levels(renderer, read, "B 持久 smile01 表情", bbox)
            renderer.set_expression("default")
        except Exception as exc:                       # noqa: BLE001
            print(f"\n--- B 持久 smile01 表情 --- 跳过：{type(exc).__name__}: {exc}")
            rows_b = []

        # C. 动作 hold 中（D-047 A′ 的锁脸状态）
        import time as _time

        from PySide6.QtCore import QTimer

        from pet.act import ActExecutor

        executor = ActExecutor(
            renderer,
            motion_names=list(manifest["motion_names"]),
            expression_names=list(manifest["expression_names"]),
            character=str(args.character),
            default_expression="default",
            idle_expression=str(args.idle_expression or "smile02"),
            schedule=lambda delay_ms, fn: QTimer.singleShot(int(delay_ms), fn),
            clock=_time.monotonic,
            hold_max_ms=int(args.hold_max_ms),
        )
        executor.play_action(str(args.face_motion), source="probe")
        deadline = _time.monotonic() + 12.0
        while _time.monotonic() < deadline and executor.holds_face_locked <= 0:
            renderer.process_events()
            renderer.widget.grabFramebuffer()
            _time.sleep(0.004)
        if executor.holds_face_locked > 0:
            rows_c = _mouth_levels(renderer, read, "C 动作 hold 中（A′ 面部锁）", bbox)
        else:
            print("\n--- C 动作 hold 中 --- 跳过：hold 未触发")
            rows_c = []
        executor.reset("mouth-probe 收尾")

        # 汇总：level → 各上下文的 OPEN_Y（看是否被上下文压制）
        print("\n=== 汇总：PARAM_MOUTH_OPEN_Y / 暗像素 ===")
        for label, rows in (("A 纯模型", rows_a), ("B smile01", rows_b), ("C hold", rows_c),
                            ("D 缩放+0.35", rows_d)):
            if not rows:
                continue
            parts = []
            for row in rows:
                value = row["params"].get("PARAM_MOUTH_OPEN_Y")
                parts.append(f"lip={row['level']:.2f}→"
                             + ("n/a" if value is None else f"{value:.3f}")
                             + f"（暗{row['dark']}）")
            print(f"  {label:<12}: " + "  ".join(parts))
        return 0
    finally:
        renderer.dispose()


# --------------------------------------------------------------------------- #
# 4. --soak：内存回归（真渲染 + 反复换装/动作/口型）
# --------------------------------------------------------------------------- #
def _parse_duration(text: str) -> float:
    raw = str(text or "").strip().lower()
    if not raw:
        raise SystemExit("[selfcheck] --soak 需要时长，例如 30min / 90s")
    if raw.endswith("min"):
        return float(raw[:-3]) * 60.0
    if raw.endswith("h"):
        return float(raw[:-1]) * 3600.0
    if raw.endswith("s"):
        return float(raw[:-1])
    return float(raw)


def _rss_mb() -> float:
    import psutil

    return psutil.Process().memory_info().rss / (1024.0 * 1024.0)


def cmd_soak(args: argparse.Namespace) -> int:
    if not all(_module_ok(name) for name in ("PySide6", "OpenGL", "lupa")):
        return _require_gui("--soak（内存回归）")

    import random
    import time

    duration = _parse_duration(args.soak)
    model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
    motions = list(manifest["motion_names"])
    expressions = [name for name in manifest["expression_names"] if name != "default"]

    renderer = _make_renderer(offscreen=not args.window)
    try:
        started = time.monotonic()
        result = renderer.load_model(model_path, character=args.character, costume=args.costume)
        if not result.ok:
            print(f"load_model        : FAIL — {result.error}")
            return 1
        renderer.widget.grabFramebuffer()
        base_rss = _rss_mb()
        print(f"模型              : {model_path}")
        print(f"时长              : {duration:.0f} s")
        print(f"起始 RSS          : {base_rss:.1f} MB")

        applied = 0
        last_report = started
        while time.monotonic() - started < duration:
            if motions:
                renderer.start_motion(random.choice(motions))       # noqa: S311
            if expressions and random.random() < 0.5:               # noqa: S311
                renderer.set_expression(random.choice(expressions))  # noqa: S311
            for _ in range(6):
                renderer.set_lip(random.uniform(0.0, 0.5), random.uniform(-0.5, 0.5))  # noqa: S311
                renderer.widget.grabFramebuffer()
            applied += 1
            renderer.process_events()
            now = time.monotonic()
            if now - last_report >= 10.0:
                last_report = now
                print(f"  t={now - started:5.1f}s  rss={_rss_mb():7.1f} MB  轮次={applied}")
            time.sleep(0.05)

        # 强制一次 Lua GC + 释放再回读（模拟「切服装后回落基线」）
        try:
            renderer._live2d.compact_memory()
        except Exception:                              # noqa: BLE001
            pass
        renderer.process_events()
        end_rss = _rss_mb()
        paint = _probe_paint_stats(renderer)
        delta_pct = (end_rss - base_rss) / base_rss * 100.0 if base_rss else 0.0
        tolerance = float(args.tolerance_pct)
        print(f"结束 RSS          : {end_rss:.1f} MB（变化 {delta_pct:+.1f}%，阈值 ±{tolerance:.0f}%）")
        print(f"paintGL 均值      : {paint.get('paintGL', float('nan')):.2f} ms")
        print(f"轮次              : {applied}")
        ok = abs(delta_pct) <= tolerance
        print(f"\nsoak: {'PASS' if ok else 'FAIL'}")

        if duration < 60.0:
            print("  注意：< 60 s 的 soak 只能证明「不崩」，不能证明「不涨」。")
        return 0 if ok else 1
    finally:
        renderer.dispose()


def _module_ok(name: str) -> bool:
    try:
        __import__(name)
    except Exception:                                  # noqa: BLE001
        return False
    return True


# --------------------------------------------------------------------------- #
# 5. --all：把六条自证串起来（给 CI / 收工用；不含 30 min soak）
# --------------------------------------------------------------------------- #
def cmd_all(args: argparse.Namespace) -> int:
    """顺序跑 report / profile / act / lip / bubble / fit，逐条打印 PASS/FAIL 汇总。"""
    import time

    modes: list[tuple[str, object, dict]] = [
        ("--report", cmd_report, {}),
        ("--profile", cmd_profile, {"frames": int(args.frames)}),
        ("--act", cmd_act, {"act_seconds": float(args.act_seconds)}),
        ("--lip", cmd_lip, {}),
        ("--bubble", cmd_bubble, {"snapshot": ""}),
        ("--fit", cmd_fit, {"fit_per_motion": float(args.fit_per_motion)}),
    ]
    results: list[tuple[str, int, float]] = []
    for name, fn, overrides in modes:
        print("=" * 70)
        print(f"  {name}")
        print("=" * 70)
        started = time.monotonic()
        sub = argparse.Namespace(**{**vars(args), **overrides})
        try:
            code = int(fn(sub))
        except SystemExit as exc:                      # 子命令可能直接 exit
            code = int(exc.code or 0)
        except Exception:                              # noqa: BLE001
            import traceback

            traceback.print_exc()
            code = 1
        results.append((name, code, time.monotonic() - started))
        visible = _visible_top_level_windows()
        if visible:
            print(f"  !! D-024 违规：跑 {name} 期间有可见窗口 {visible}")
            results[-1] = (name, code or 90, results[-1][2])

    print("=" * 70)
    failed = 0
    for name, code, elapsed in results:
        status = "PASS" if code == 0 else f"FAIL({code})"
        failed += 0 if code == 0 else 1
        print(f"  {status:<10} {name:<12} {elapsed:5.1f}s")
    print("=" * 70)
    print(f"selfcheck --all: {'ALL PASS' if failed == 0 else f'{failed} FAILED'}")
    return 0 if failed == 0 else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="S2 载体自证（不渲染也能跑 --report）")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", action="store_true", help="模型清单 + 动作组 + pet.ready 校验")
    mode.add_argument("--profile", action="store_true", help="paintGL 探针（需 PySide6）")
    mode.add_argument("--bubble", action="store_true", help="气泡自证：真画字 / append / ttl 淡出")
    mode.add_argument("--act", action="store_true", help="执行器自证：真 Qt 定时器 + guard token")
    mode.add_argument("--click-probe", action="store_true",
                      help="D-056 点击手势探针：双击零视觉副作用 / 单击 5s 视觉回 smile01")
    mode.add_argument("--lip", action="store_true", help="口型自证：D-013 重锚 + D-012 无双重平滑")
    mode.add_argument("--fit", action="store_true", help="裁窗自证：窗口缩小但模型像素不变")
    mode.add_argument("--all", action="store_true", help="串起 report/profile/act/lip/bubble/fit")
    mode.add_argument("--mouth-probe", action="store_true",
                      help="D-050 ②：口型只读探针（三组上下文 × 0.1/0.3/0.55）")
    p.add_argument("--hold-max-ms", type=int, default=10000,
                   help="--face-probe 的 hold 安全上限（ms）")
    p.add_argument("--idle-expression", default="smile02",
                   help="--face-probe 用的常态表情名")
    p.add_argument("--face-motion", default="smile02",
                   help="--face-probe 用哪个动作（默认 smile02）")
    mode.add_argument("--face-probe", action="store_true",
                      help="D-046 排查：动作播放/保持期间逐帧采样脸部参数")
    mode.add_argument("--hitpoints", action="store_true",
                      help="规则选点 + 夹具复核（D-021 Q2）")
    mode.add_argument("--canvas-probe", action="store_true",
                      help="画布尺寸扫描：400×500 / 600×750 / 800×1000 各存 PNG（D-027）")
    p.add_argument("--hitpoints-regen", action="store_true", help="--hitpoints 强制重新生成夹具")
    mode.add_argument("--soak", metavar="DURATION", help="内存回归，如 30min（需 PySide6）")
    # 默认值一律从 config.json 读（D-009：换模型只该改配置，不该改代码/命令）。
    cfg = ConfigManager()
    p.add_argument("--character", default=str(cfg.get("models.active_character", "mashiro")))
    p.add_argument("--costume", default=str(cfg.get("models.active_costume", "casual_winter-2023")))
    p.add_argument("--models-dir", default=str(cfg.get("models.models_dir", "resources/models")))
    p.add_argument("--model-path", default="",
                   help="直接指定 model.json（例如 idle 副本），优先于 character/costume")
    p.add_argument("--json", action="store_true", help="--report 同时输出机读 JSON")
    p.add_argument("--frames", type=int, default=60, help="--profile 抓多少帧做统计")
    p.add_argument("--budget-ms", type=float, default=8.0, help="--profile 的 paintGL 预算（毫秒）")
    p.add_argument("--snapshot", default="", help="--profile 抓帧保存路径（默认 app/_data/render_probe.png）")
    p.add_argument("--tolerance-pct", type=float, default=15.0, help="--soak 的 RSS 容忍度（%）")
    p.add_argument("--act-seconds", type=float, default=10.5,
                   help="--act 跑多久（默认 10.5 s：跨过 3.2 s 轮询与 9 s 硬清）")
    p.add_argument("--fit-margin", type=int, default=8, help="--fit 的裁窗边距（像素）")
    p.add_argument("--fit-per-motion", type=float, default=0.3,
                   help="--fit 求动作并集时每个动作采样多长（秒）")
    p.add_argument("--fit-no-union", action="store_true",
                   help="--fit 只按 idle 单帧算包围盒（用于复现「动作被裁」）")
    p.add_argument("--window", action="store_true", help="自证时真的弹窗（默认离屏，不打扰用户）")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.report:
        code = cmd_report(args)
        if args.json:
            _model_path, manifest = _manifest_for(args.character, args.costume, args.models_dir,
                             getattr(args, "model_path", ""))
            print(json.dumps(
                {
                    "protocol_version": PROTOCOL_VERSION,
                    "character": args.character,
                    "costume": args.costume,
                    "format": manifest["format"],
                    "motion_groups": build_motion_groups(manifest["motion_names"]),
                    "expression_names": manifest["expression_names"],
                    "hit_areas": manifest["hit_areas"],
                },
                ensure_ascii=False,
                indent=2,
            ))
        return code
    if args.profile:
        return cmd_profile(args)
    if args.bubble:
        return cmd_bubble(args)
    if args.act:
        return cmd_act(args)
    if args.click_probe:
        return cmd_click_probe(args)
    if args.lip:
        return cmd_lip(args)
    if args.fit:
        return cmd_fit(args)
    if args.canvas_probe:
        return cmd_canvas_probe(args)
    if args.mouth_probe:
        return cmd_mouth_probe(args)
    if args.face_probe:
        return cmd_face_probe(args)
    if args.hitpoints:
        return cmd_hitpoints(args)
    if args.all:
        return cmd_all(args)
    return cmd_soak(args)


if __name__ == "__main__":
    raise SystemExit(main())
