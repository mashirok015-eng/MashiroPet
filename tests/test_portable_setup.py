# -*- coding: utf-8 -*-
"""``tools/portable_setup.py`` 的无 GUI 源码级测试（不弹窗、不创建 Tk 窗口）。

覆盖 2026-12-01 用户实测的两个问题：

* 高分屏发糊：创建 Tk 前声明 Windows DPI 感知、按 ``winfo_fpixels('1i')``
  算 ``tk scaling``、窗口尺寸按屏幕自适应（不再写死 1.15 / 800x800）；
* TTS 假就绪：语音包（``resources/tts/voices.json``）缺失时，第 4 步必须说
  “TTS 无法工作”，而不是只看 9880 在线就报“语音服务已启动”。

跑法（不需要 pytest，也可被 pytest 收集）::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_portable_setup.py
"""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from tools import portable_setup as ps  # noqa: E402

FAILS = 0
SOURCE = Path(ps.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _source_of(func_name: str) -> str:
    for node in ast.walk(TREE):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            segment = ast.get_source_segment(SOURCE, node)
            if segment:
                return segment
    raise AssertionError(f"源码里找不到函数 {func_name}")


def _string_constants() -> list[str]:
    return [node.value for node in ast.walk(TREE)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)]


# --------------------------------------------------------------------------- #
# fake ctypes / fake Tk（只测纯逻辑，不碰真窗口）
# --------------------------------------------------------------------------- #
class _FakeShcore:
    def __init__(self, result: int = 0, raises: bool = False):
        self.result = result
        self.raises = raises
        self.levels: list[int] = []

    def SetProcessDpiAwareness(self, level: int) -> int:
        self.levels.append(level)
        if self.raises:
            raise OSError("shcore 不可用")
        return self.result


class _FakeUser32:
    def __init__(self, result: int = 1):
        self.result = result
        self.calls = 0

    def SetProcessDPIAware(self) -> int:
        self.calls += 1
        return self.result


def _fake_ctypes(shcore=None, user32=None):
    return types.SimpleNamespace(
        windll=types.SimpleNamespace(shcore=shcore, user32=user32))


def _enable(fake, os_name: str = "nt") -> bool:
    """调用 enable_dpi_awareness，临时把模块级 os 换成打桩对象（不改真实 os）。"""
    saved = ps.os
    try:
        ps.os = types.SimpleNamespace(name=os_name)
        return ps.enable_dpi_awareness(fake)
    finally:
        ps.os = saved


class _FakeRoot:
    def __init__(self, dpi: float = 144.0, probe_raises: bool = False):
        self.dpi = dpi
        self.probe_raises = probe_raises
        self.scaling_calls: list[tuple] = []
        self.tk = self

    def winfo_fpixels(self, spec: str) -> float:
        if self.probe_raises:
            raise RuntimeError("no display")
        check(spec == "1i", f"应探测 1 英寸 DPI，实际 {spec!r}")
        return self.dpi

    def call(self, *args) -> str:
        self.scaling_calls.append(args)
        return ""


class _FakeWindowRoot:
    def __init__(self, screen_width: int, screen_height: int):
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.geometry_spec = ""
        self.min_size = (0, 0)

    def winfo_screenwidth(self) -> int:
        return self.screen_width

    def winfo_screenheight(self) -> int:
        return self.screen_height

    def geometry(self, spec: str) -> None:
        self.geometry_spec = spec

    def minsize(self, width: int, height: int) -> None:
        self.min_size = (width, height)


# --------------------------------------------------------------------------- #
# A. 高分屏：DPI 感知在 Tk() 之前 / 按真实 DPI 缩放 / 窗口自适应
# --------------------------------------------------------------------------- #
def test_main_enables_dpi_awareness_before_tk_creation() -> None:
    main_src = _source_of("main")
    enable_at = main_src.find("enable_dpi_awareness()")
    tk_at = main_src.find("tk.Tk()")
    check(enable_at != -1, "main() 必须调用 enable_dpi_awareness()")
    check(tk_at != -1, "main() 必须创建 tk.Tk()")
    check(enable_at < tk_at,
          "enable_dpi_awareness() 必须在 tk.Tk() 之前（之后声明无效，窗口会被位图拉伸）")


def test_main_uses_real_dpi_not_hardcoded_scaling() -> None:
    main_src = _source_of("main")
    check("1.15" not in SOURCE, "不能再写死 tk scaling 1.15")
    check("winfo_fpixels" in SOURCE, "应通过 winfo_fpixels('1i') 读真实 DPI")
    check("apply_tk_scaling(root)" in main_src, "main() 应按真实 DPI 设置 Tk 缩放")
    scaling_src = _source_of("apply_tk_scaling")
    check('root.tk.call("tk", "scaling"' in scaling_src,
          "必须用 root.tk.call('tk','scaling', ...) 设置缩放")


def test_dpi_awareness_skipped_on_non_windows() -> None:
    shcore = _FakeShcore()
    user32 = _FakeUser32()
    check(_enable(_fake_ctypes(shcore, user32), os_name="posix") is False,
          "非 Windows 应静默返回 False")
    check(shcore.levels == [] and user32.calls == 0,
          "非 Windows 不应调用任何 DPI API")


def test_dpi_awareness_prefers_per_monitor() -> None:
    shcore = _FakeShcore(result=0)
    user32 = _FakeUser32()
    check(_enable(_fake_ctypes(shcore, user32)) is True, "shcore 成功时应返回 True")
    check(shcore.levels == [2], f"应调用 SetProcessDpiAwareness(2)，实际 {shcore.levels}")
    check(user32.calls == 0, "shcore 成功后不应再调用 user32")


def test_dpi_awareness_falls_back_to_user32_when_shcore_missing() -> None:
    user32 = _FakeUser32()
    check(_enable(_fake_ctypes(None, user32)) is True, "shcore 缺失时应回退成功")
    check(user32.calls == 1, "应回退调用 user32.SetProcessDPIAware()")


def test_dpi_awareness_falls_back_when_shcore_returns_failure() -> None:
    shcore = _FakeShcore(result=-2147467259)                 # E_FAIL
    user32 = _FakeUser32()
    check(_enable(_fake_ctypes(shcore, user32)) is True, "shcore 失败时应回退 user32")
    check(user32.calls == 1, "shcore 返回失败后应调用 user32")


def test_dpi_awareness_accepts_already_set() -> None:
    # 0x80070005 E_ACCESSDENIED：进程已经是 DPI aware，不能误报失败
    shcore = _FakeShcore(result=-2147024891)
    user32 = _FakeUser32()
    check(_enable(_fake_ctypes(shcore, user32)) is True, "已设置过应视为成功")
    check(user32.calls == 0, "已设置过不应再回退 user32")


def test_dpi_awareness_swallows_all_errors() -> None:
    class _Boom:
        class shcore:                                     # noqa: N801
            @staticmethod
            def SetProcessDpiAwareness(level):
                raise OSError("boom")

        class user32:                                     # noqa: N801
            @staticmethod
            def SetProcessDPIAware():
                raise OSError("boom")

    check(_enable(types.SimpleNamespace(windll=_Boom())) is False,
          "API 全部异常时应吞掉错误返回 False")


def test_dpi_to_tk_scaling() -> None:
    check(abs(ps.dpi_to_tk_scaling(96) - 96 / 72.0) < 1e-9, "96 DPI 应 = 96/72")
    check(abs(ps.dpi_to_tk_scaling(144) - 2.0) < 1e-9, "144 DPI 应 = 2.0（150%）")
    check(abs(ps.dpi_to_tk_scaling(192) - 192 / 72.0) < 1e-9, "192 DPI 应 = 192/72（200%）")
    check("1.15" not in _source_of("dpi_to_tk_scaling"), "缩放不能写死")


def test_probe_dpi_falls_back_to_baseline() -> None:
    check(ps.probe_dpi(_FakeRoot(dpi=144.0)) == 144.0, "应返回 winfo_fpixels 的值")
    check(ps.probe_dpi(_FakeRoot(probe_raises=True)) == ps.DPI_BASELINE,
          "探测异常应回退 96 DPI")
    check(ps.probe_dpi(_FakeRoot(dpi=0.0)) == ps.DPI_BASELINE, "0 DPI 应回退 96")
    check(ps.probe_dpi(_FakeRoot(dpi=9999.0)) == ps.DPI_BASELINE, "离谱 DPI 应回退 96")


def test_apply_tk_scaling_sets_dpi_over_72() -> None:
    root = _FakeRoot(dpi=144.0)
    dpi = ps.apply_tk_scaling(root)
    check(dpi == 144.0, f"应返回探测到的 DPI，实际 {dpi}")
    check(root.scaling_calls == [("tk", "scaling", 2.0)],
          f"应调用 tk scaling 2.0，实际 {root.scaling_calls}")


def test_compute_window_size_adapts_to_screen() -> None:
    check(ps.compute_window_size(2560, 1600) == (1100, 950),
          f"2560×1600 应为 1100×950，实际 {ps.compute_window_size(2560, 1600)}")
    check(ps.compute_window_size(1920, 1040) == (1100, 884),
          f"1920×1040 应为 1100×884，实际 {ps.compute_window_size(1920, 1040)}")
    check(ps.compute_window_size(1280, 720) == (1024, 650),
          f"1280×720 高度应不低于 minsize 650，实际 {ps.compute_window_size(1280, 720)}")
    width, height = ps.compute_window_size(0, 0)
    check((width, height) == (1100, 918), f"无效屏幕尺寸应回退 1920×1080，实际 {width}×{height}")
    for screen_w, screen_h in ((2560, 1600), (1920, 1080), (1366, 768), (800, 600)):
        width, height = ps.compute_window_size(screen_w, screen_h)
        check(ps.MIN_WINDOW_WIDTH <= width <= 1100, f"{screen_w} 宽越界：{width}")
        check(ps.MIN_WINDOW_HEIGHT <= height <= 950, f"{screen_h} 高越界：{height}")


def test_geometry_uses_screen_and_minsize() -> None:
    app = object.__new__(ps.SetupApp)                      # 不跑 __init__，不创建 Tk
    app.root = _FakeWindowRoot(2560, 1600)
    app._apply_window_geometry()
    check(app.root.geometry_spec == "1100x950+730+216",
          f"2560×1600 的窗口应 1100×950 居中，实际 {app.root.geometry_spec}")
    check(app.root.min_size == (ps.MIN_WINDOW_WIDTH, ps.MIN_WINDOW_HEIGHT),
          f"应设置 minsize，实际 {app.root.min_size}")
    app.root = _FakeWindowRoot(1366, 768)
    app._apply_window_geometry()
    width, height = ps.compute_window_size(1366, 768)
    expected = f"{width}x{height}+{(1366 - width) // 2}+{(768 - height) // 3}"
    check(app.root.geometry_spec == expected,
          f"1366×768 应 1092×652 且不越界，实际 {app.root.geometry_spec}")


def test_init_geometry_runs_before_build() -> None:
    init_src = _source_of("__init__")
    check("_apply_window_geometry()" in init_src, "SetupApp 初始化时应调用窗口尺寸自适应")
    check(init_src.find("_apply_window_geometry()") < init_src.find("self._build()"),
          "应先确定窗口尺寸再构建控件")


# --------------------------------------------------------------------------- #
# B. TTS 状态诚实提示：语音包 + GSV 服务缺一不可
# --------------------------------------------------------------------------- #
def test_tts_status_missing_voicepack_is_loud() -> None:
    text = ps.tts_status_text(False, True, "D:/GSV/GPT-SoVITS", True)
    check("语音包未导入" in text, f"应提示语音包未导入：{text}")
    check("TTS 无法工作" in text, f"应说明 TTS 无法工作：{text}")
    check("第 3 步" in text, f"应指向第 3 步：{text}")
    check("GSV 服务在线也没用" in text, f"应说明 GSV 在线也没用：{text}")
    check("✅ 语音服务已启动" not in text, "语音包缺失时绝不能显示已启动")
    for online in (True, False):
        check(ps.tts_status_text(False, online, "", False) == ps.TTS_NEED_VOICEPACK,
              "语音包缺失时无论 9880 是否在线都应给出同一警告")


def test_tts_status_online_needs_voicepack() -> None:
    text = ps.tts_status_text(True, True, "D:/GSV/GPT-SoVITS", True)
    check(text.startswith("✅ 语音服务已启动"), f"语音包 + 9880 在线才算就绪：{text}")
    check("9880" in text, f"应写明 9880 在线：{text}")


def test_tts_status_offline_with_dir() -> None:
    text = ps.tts_status_text(True, False, "D:/GSV/GPT-SoVITS", True)
    check("✅ 已找到 GPT-SoVITS" in text, f"语音包已导入且目录有效时提示启动语音：{text}")
    check("启动语音.cmd" in text, f"应提示双击启动语音：{text}")
    bad = ps.tts_status_text(True, False, "C:/不是GSV", False)
    check("不像 GPT-SoVITS" in bad, f"目录无效时应提示选错目录：{bad}")
    empty = ps.tts_status_text(True, False, "", False)
    check("尚未选择" in empty, f"未选目录时应提示：{empty}")


def test_step4_static_note_present() -> None:
    constants = _string_constants()
    check(any("TTS = GSV 服务 + 语音包，两者缺一不可" in text for text in constants),
          "第 4 步应有静态说明：TTS = GSV 服务 + 语音包，两者缺一不可")


def test_refresh_uses_honest_tts_status() -> None:
    refresh_src = _source_of("refresh")
    check("tts_status_text(ok, online" in refresh_src,
          "refresh() 应使用 tts_status_text(...) 生成第 4 步状态")
    check("gsv_online()" in refresh_src, "refresh() 只探测一次 9880")
    check('"✅ 语音服务已启动（9880 在线）"' not in refresh_src,
          "refresh() 不能只看 9880 在线就报“语音服务已启动”")


def test_launch_hint_is_one_shot_and_non_blocking() -> None:
    launch_src = _source_of("finish_and_launch")
    check("_voicepack_missing_hint()" in launch_src,
          "点绿色启动时应检查语音包并提示一次")
    hint_src = _source_of("_voicepack_missing_hint")
    check("_voicepack_hint_shown" in hint_src, "提示必须只弹一次（有已提示标记）")
    check("return" in hint_src, "语音包已导入时不应弹窗")
    check("voice_status()[0]" in hint_src, "应基于 voices.json 是否导入判断")
    # 提示只是信息，不能阻断启动：finish_and_launch 在提示后仍要 Popen
    check("subprocess.Popen" in launch_src, "提示后仍应继续启动桌宠")
    check("messagebox.showerror" not in hint_src, "语音包缺失只提示，不该当错误处理")


def test_guide_mentions_tts_dependency() -> None:
    guide = APP_ROOT / "docs" / "PORTABLE-GUIDE.md"
    text = guide.read_text(encoding="utf-8")
    check("两者缺一不可" in text, "便携版说明应补充 TTS = GSV + 语音包")


# --------------------------------------------------------------------------- #
# runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global FAILS
    for name, func in sorted(globals().items()):
        if not name.startswith("test_") or not callable(func):
            continue
        try:
            func()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            FAILS += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            FAILS += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print("portable setup tests:", "ALL PASS" if not FAILS else f"{FAILS} FAILED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
