# -*- coding: utf-8 -*-
"""MashiroPet 首次配置向导（Tkinter，无第三方依赖）。

设计目标（面向 GitHub 下载用户，零命令行）：
* 编号步骤从上到下，每步一个大按钮，完成后显示"✅ 已完成"；
* 第 4 步：语音输出（GPT-SoVITS）—— 选择程序目录、写 ``gsv-dir.txt``、检测 9880；
* 第 5 步：语音识别（ASR）—— 选 SenseVoice 本地 / faster-whisper 联网 / 先跳过；
* 底部大按钮「完成，启动桌宠」= 真正开始用（用户不用猜下一步）。

也保留无 GUI 自检入口（构建回归用）：
``MashiroPetSetup.exe --selfcheck <pkg>`` / ``--import-test <pkg>...``（见文件末尾）。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception as exc:                                   # pragma: no cover
    raise SystemExit(f"Tkinter 不可用：{exc}")

APP_TITLE = "MashiroPet 设置"
#: 96 DPI = 100% 缩放；Tk 的缩放单位是“每点像素数”（1 点 = 1/72 英寸）
DPI_BASELINE = 96.0
MIN_WINDOW_WIDTH = 740
MIN_WINDOW_HEIGHT = 650
#: 语音包缺失时的口径（第 3 步没做 = TTS 一定不出声，GSV 在线也没用）
TTS_NEED_VOICEPACK = (
    "⚠ 语音包未导入 → TTS 无法工作（先完成第 3 步）；GSV 服务在线也没用")
#: 第 4 步说明：复现公开包默认后端，避免老向导把“GSV 9880”误当成唯一方案。
TTS_DEFAULT_HINT = (
    "说明：公开包默认 TTS 引擎是 Irodori v5（127.0.0.1:8088）；本步是旧的可选 "
    "GPT-SoVITS 方案。用 Irodori v5 时无需做本步，在设置窗「语音 → TTS 引擎」"
    "选 irodori-v5（自备服务见包内 TTS-BACKENDS.md / docs/TTS-BACKENDS.md）。")

_TTS_ALIASES = {
    "gsv": "gsv",
    "irodori": "irodori",
    "irodori-tts": "irodori",
    "irodori-tts-v4": "irodori",
    "irodori-v5": "irodori-v5",
    "irodori5": "irodori-v5",
    "irodori-tts-v5": "irodori-v5",
}
_TTS_ENDPOINTS = {
    "gsv": "http://127.0.0.1:9880",
    "irodori": "http://127.0.0.1:9881",
    "irodori-v5": "http://127.0.0.1:8088",
}
# GPT-SoVITS 整合包官方发布在 HuggingFace（GitHub Releases 里没有整合包）
GSV_DOWNLOAD_URL = "https://huggingface.co/lj1995/GPT-SoVITS-windows-package"
GSV_MIRROR_URL = "https://hf-mirror.com/lj1995/GPT-SoVITS-windows-package"

#: 第一步必须写全的默认 LLM 配置（只写 api_key 会导致日志里 "模型未配置，缺 base_url/model"）
BRAIN_DEFAULTS = {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "aux_model": "deepseek-chat",
}

# --- SenseVoice 下载页（运行时 + GGUF 权重；VAD 权重也在这里） -----------------
SENSEVOICE_RUNTIME_URL = "https://github.com/modelscope/FunASR/releases/tag/runtime-llamacpp-v0.2.6"
SENSEVOICE_WEIGHTS_URL = "https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF"
SENSEVOICE_VAD_URL = "https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF"

# --- faster-whisper-small 本地权重（向导里一键下载，约 460 MB） ----------------
FASTER_WHISPER_DIRNAME = "faster-whisper-small"
FASTER_WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
FASTER_WHISPER_BASES = (
    "https://huggingface.co/Systran/faster-whisper-small/resolve/main",
    "https://hf-mirror.com/Systran/faster-whisper-small/resolve/main",
)


# --------------------------------------------------------------------------- #
# 路径 / 配置
# --------------------------------------------------------------------------- #
def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def config_path() -> Path:
    override = os.environ.get("BANDORIPET_CONFIG", "").strip()
    return Path(override) if override else app_root() / "config.json"


def gsv_dir_file() -> Path:
    return app_root() / "gsv-dir.txt"


def read_config() -> dict:
    # utf-8-sig：兼容被记事本/PowerShell 另存后带 BOM 的 config.json。
    # 带 BOM 时用严格 utf-8 解析会抛异常 → 这里回 {} → 向导会误报「还没填 key」。
    try:
        data = json.loads(config_path().read_text(encoding="utf-8-sig"))
    except Exception:                                      # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def write_config(data: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def merge_config(section: str, values: dict) -> Path:
    data = read_config()
    current = data.get(section) if isinstance(data.get(section), dict) else {}
    current.update(values)
    data[section] = current
    return write_config(data)


def content_paths() -> dict:
    resources = app_root() / "resources"
    return {
        "resources": resources,
        "models": resources / "models_patched" / "mashiro",
        "voices": resources / "tts" / "voices.json",
        "weights": resources / "tts" / "models" / "mashiro",
        "asr": resources / "asr" / "funasr-llamacpp",
    }


def count_costumes() -> int:
    root = content_paths()["models"]
    if not root.is_dir():
        return 0
    total = 0
    for entry in root.iterdir():
        if entry.is_dir() and ((entry / "model.json").is_file()
                               or any(entry.glob("*.model3.json"))):
            total += 1
    return total


def read_example_config() -> dict:
    try:
        data = json.loads((app_root() / "config.example.json").read_text(encoding="utf-8-sig"))
    except Exception:                                      # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def tts_backend_and_endpoint() -> tuple[str, str]:
    """读 config.json（缺省回落 config.example.json）里的 tts.backend 与 endpoint。"""
    cfg = read_config()
    example = read_example_config()
    tts = cfg.get("tts") if isinstance(cfg.get("tts"), dict) else {}
    ex_tts = example.get("tts") if isinstance(example.get("tts"), dict) else {}
    raw_backend = tts.get("backend") or ex_tts.get("backend") or "irodori-v5"
    backend = _TTS_ALIASES.get(str(raw_backend).strip().lower(), "irodori-v5")
    default_ep = _TTS_ENDPOINTS[backend]
    raw_ep = str(tts.get("endpoint") or ex_tts.get("endpoint") or "").strip().rstrip("/")
    if not raw_ep or (raw_ep in _TTS_ENDPOINTS.values() and raw_ep != default_ep):
        return backend, default_ep
    return backend, raw_ep


def gsv_voicepack_status() -> tuple[bool, int, int]:
    paths = content_paths()
    ok = paths["voices"].is_file()
    weights = len(list(paths["weights"].glob("*"))) if paths["weights"].is_dir() else 0
    audio_dir = paths["resources"] / "audio_reference" / "mashiro"
    audio = len(list(audio_dir.glob("*"))) if audio_dir.is_dir() else 0
    return ok, weights, audio


def voice_status() -> tuple[bool, int, int]:
    """按当前 tts.backend 返回语音就绪状态（irodori-v5/irodori 不依赖 GSV voices.json）。"""
    ok, weights, audio = gsv_voicepack_status()
    backend, _ = tts_backend_and_endpoint()
    if backend in ("irodori-v5", "irodori"):
        return True, weights, audio
    return ok, weights, audio


def tts_health_probe(
    backend: str | None = None,
    endpoint: str | None = None,
    timeout_s: float = 0.8,
) -> tuple[bool, str]:
    """轻量探活当前 TTS 服务（只做 GET /health 或 9880 探测，不加载模型、不弹窗）。"""
    cur_backend, cur_endpoint = tts_backend_and_endpoint()
    use_backend = _TTS_ALIASES.get(str(backend or cur_backend).strip().lower(), cur_backend)
    use_endpoint = str(endpoint or cur_endpoint).strip().rstrip("/") or _TTS_ENDPOINTS[use_backend]
    if use_backend == "gsv":
        if gsv_online():
            return True, f"GPT-SoVITS 在线（{use_endpoint}）"
        return False, f"未检测到 GPT-SoVITS 服务（{use_endpoint}）"
    url = f"{use_endpoint}/health"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "MashiroPet-setup"})
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            code = getattr(response, "status", 200)
            raw = response.read(4096).decode("utf-8", errors="replace")
    except Exception:                                      # noqa: BLE001
        label = "Irodori v5" if use_backend == "irodori-v5" else "Irodori v4"
        return False, f"未检测到 {label} 服务（{use_endpoint}）"
    if code != 200:
        return False, f"{use_backend} /health 返回 HTTP {code}（{use_endpoint}）"
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if use_backend == "irodori-v5":
        if data.get("status") != "ok":
            return False, f"Irodori v5 服务状态异常（{use_endpoint}）"
        runtime = data.get("runtime") if isinstance(data.get("runtime"), dict) else {}
        if not runtime.get("loaded"):
            return False, f"Irodori v5 服务在，但模型尚未加载完成（{use_endpoint}）"
        return True, f"Irodori v5 服务在线且模型已就绪（{use_endpoint}）"
    if data.get("ok"):
        return True, f"Irodori v4 服务在线（{use_endpoint}）"
    return False, f"Irodori v4 服务未就绪（{use_endpoint}）"


def asr_status() -> bool:
    return (content_paths()["asr"] / "sensevoice-small-q8.gguf").is_file()


def gsv_online() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 9880), timeout=0.5):
            return True
    except OSError:
        return False


def saved_gsv_dir() -> str:
    try:
        text = gsv_dir_file().read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    if text:
        return text
    candidates = gsv_candidates()
    return str(candidates[0]) if candidates else ""


def gsv_candidates() -> list[Path]:
    """自动找 GPT-SoVITS：优先 D:\\GSV\\*，其次用户目录\\GSV\\*。"""
    roots = [Path("D:/GSV"), Path.home() / "GSV"]
    found: list[Path] = []
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if child.is_dir() and gsv_dir_ok(str(child)):
                    found.append(child)
        except OSError:
            continue
    return found


def gsv_dir_ok(path_text: str) -> bool:
    if not path_text:
        return False
    root = Path(path_text)
    return (root / "runtime" / "python.exe").is_file() and (root / "api_v2.py").is_file()


def api_key_configured() -> bool:
    brain = read_config().get("brain") or {}
    return bool(str(brain.get("api_key") or "").strip())


def asr_backend() -> str:
    asr = read_config().get("asr") or {}
    return str(asr.get("backend") or "sensevoice")


def faster_whisper_dir() -> Path:
    return content_paths()["resources"] / "asr" / FASTER_WHISPER_DIRNAME


def faster_whisper_ready() -> bool:
    target = faster_whisper_dir()
    if not (target / "config.json").is_file():
        return False
    bin_path = target / "model.bin"
    if not bin_path.is_file() or bin_path.stat().st_size < 1024 * 1024:
        return False
    return ((target / "tokenizer.json").is_file()
            or (target / "vocabulary.txt").is_file())


def silero_ready() -> bool:
    return (content_paths()["asr"].parent / "silero-vad" / "onnx" / "model.onnx").is_file()


def asr_marker() -> Path:
    """向导保存"启用语音输入"时写这个标记；启动脚本据此决定要不要带 --voice。"""
    return app_root() / "asr-enabled.txt"


def asr_enabled() -> bool:
    return asr_marker().is_file()


def _emit(text: str) -> None:
    if sys.stdout is None:
        return
    try:
        print(text, flush=True)
    except Exception:                                      # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# 高分屏清晰化 / TTS 状态（纯函数，便于无界面测试）
# --------------------------------------------------------------------------- #
def enable_dpi_awareness(ctypes_module=None) -> bool:
    """创建 ``tk.Tk()`` **之前**声明 Windows DPI 感知。

    不声明时 Windows 会把 1100×950 的窗口按 100% 位图拉伸到 150%/200%，
    整个界面和字体都会发糊。优先 per-monitor（``shcore.SetProcessDpiAwareness(2)``，
    Windows 8.1+），失败退回 ``user32.SetProcessDPIAware()``（Vista+）。
    非 Windows、缺少 API 或已被设置过都静默处理（返回是否确认成功）。
    """
    if os.name != "nt":
        return False
    ctypes = ctypes_module
    if ctypes is None:
        try:
            import ctypes as ctypes_module_inner
        except Exception:                                  # noqa: BLE001
            return False
        ctypes = ctypes_module_inner
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return False
    try:
        # 2 = PROCESS_PER_MONITOR_DPI_AWARE；返回 HRESULT，0 = S_OK
        result = windll.shcore.SetProcessDpiAwareness(2)
        if result == 0:
            return True
        # 已经被清单/其他方式设置过（E_ACCESSDENIED）也算达成目标
        if result == -2147024891:
            return True
    except Exception:                                      # noqa: BLE001
        pass
    try:
        return bool(windll.user32.SetProcessDPIAware())
    except Exception:                                      # noqa: BLE001
        return False


def dpi_to_tk_scaling(dpi: float) -> float:
    """DPI → Tk 的 ``tk scaling`` 值（像素/点 = dpi/72），不再写死固定倍数。"""
    return float(dpi) / 72.0


def probe_dpi(root) -> float:
    """读真实 DPI（每英寸像素）；异常/离谱值回退 96。"""
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except Exception:                                      # noqa: BLE001
        return DPI_BASELINE
    if not 48.0 <= dpi <= 480.0:
        return DPI_BASELINE
    return dpi


def apply_tk_scaling(root) -> float:
    """按实际 DPI 设置 Tk 缩放（1 点 = 1/72 英寸），返回探测到的 DPI。"""
    dpi = probe_dpi(root)
    try:
        root.tk.call("tk", "scaling", dpi_to_tk_scaling(dpi))
    except Exception:                                      # noqa: BLE001
        pass
    return dpi


def compute_window_size(screen_width: int, screen_height: int) -> tuple[int, int]:
    """按屏幕可用区域算初始窗口尺寸（2560×1600 不铺满、1366×768 也用得上）。"""
    try:
        width = int(screen_width)
        height = int(screen_height)
    except (TypeError, ValueError):
        width, height = 1920, 1080
    if width <= 0 or height <= 0:
        width, height = 1920, 1080
    return (max(MIN_WINDOW_WIDTH, min(1100, int(width * 0.8))),
            max(MIN_WINDOW_HEIGHT, min(950, int(height * 0.85))))


def tts_status_text(voicepack_ready: bool, gsv_online_now: bool,
                    gsv_dir: str, gsv_dir_valid: bool,
                    *,
                    backend: str = "gsv",
                    endpoint: str = "",
                    service_online: bool = False,
                    service_detail: str = "") -> str:
    """第 4 步状态文案：按 tts.backend 分流，GSV 需语音包 + 9880，irodori-v5/irodori 只探对应端点。"""
    if backend in ("irodori-v5", "irodori"):
        if service_online:
            return f"✅ {service_detail or (backend + ' 服务在线')}"
        label = "V5" if backend == "irodori-v5" else "V4"
        detail = service_detail or f"未检测到 {backend} 服务（{endpoint or _TTS_ENDPOINTS[backend]}）"
        return f"ℹ {detail}（文字模式仍可启动，要语音请先启动本机 {label} 服务）"
    if not voicepack_ready:
        return TTS_NEED_VOICEPACK
    if gsv_online_now:
        return "✅ 语音服务已启动（9880 在线，语音包已导入）"
    if gsv_dir_valid:
        return f"✅ 已找到 GPT-SoVITS：{gsv_dir}（下一步双击“启动语音.cmd”）"
    if gsv_dir:
        return f"⚠ 这个目录不像 GPT-SoVITS：{gsv_dir}（需要 runtime\\python.exe 和 api_v2.py）"
    return "尚未选择 GPT-SoVITS 文件夹"


# --------------------------------------------------------------------------- #
# UI
# --------------------------------------------------------------------------- #
class SetupApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.base = app_root()
        self._log: list[str] = []
        self._voicepack_hint_shown = False
        root.title(f"{APP_TITLE}（设置与启动）")
        self._apply_theme()
        self._apply_window_geometry()
        self._build()
        self.refresh()
        self._log_line("设置窗口已打开：第一次按 1→5 配置；以后直接点最下面的绿色按钮启动。")
        dpi = probe_dpi(root)
        self._log_line(f"界面缩放：{dpi:.0f} DPI（tk scaling {dpi_to_tk_scaling(dpi):.2f}）")

    # ---------------------------------------------------------------- helpers --
    def _apply_theme(self) -> None:
        """把启动器配色对齐桌宠 UI（sakura 暖纸底 + 玫瑰主色）。

        启动器是 Tk（不是 Qt），无法直接套 `host/ui` 的 QSS；这里用同一组色值近似，
        至少让「设置/启动」和聊天窗、控制台是同一套视觉，不再像另一个软件。
        """
        theme = {
            "bg": "#FEFAF7", "card": "#FFFDFC", "fg": "#3D332B",
            "muted": "#766D65", "border": "#E5DDD7",
            "primary": "#AE4E7F", "primary_active": "#8F3F68",
        }
        try:
            self.root.configure(bg=theme["bg"])
            style = ttk.Style(self.root)
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
            base_font = ("Microsoft YaHei", 10)
            style.configure(".", background=theme["bg"], foreground=theme["fg"], font=base_font)
            style.configure("TFrame", background=theme["bg"])
            style.configure("TLabelframe", background=theme["bg"],
                            bordercolor=theme["border"], relief="solid", borderwidth=1)
            style.configure("TLabelframe.Label", background=theme["bg"],
                            foreground=theme["fg"], font=("Microsoft YaHei", 10, "bold"))
            style.configure("TLabel", background=theme["bg"], foreground=theme["fg"])
            style.configure("Muted.TLabel", background=theme["bg"], foreground=theme["muted"])
            style.configure("TButton", background=theme["card"], foreground=theme["fg"],
                            bordercolor=theme["border"], focuscolor=theme["bg"],
                            padding=(10, 4), relief="flat")
            style.map("TButton",
                      background=[("active", "#F6EDEA"), ("disabled", theme["card"])],
                      foreground=[("disabled", theme["muted"])])
            style.configure("TCheckbutton", background=theme["bg"], foreground=theme["fg"])
            style.map("TCheckbutton", background=[("active", theme["bg"])])
            style.configure("TEntry", fieldbackground=theme["card"], foreground=theme["fg"],
                            bordercolor=theme["border"])
            style.configure("TCombobox", fieldbackground=theme["card"], foreground=theme["fg"])
        except tk.TclError:
            pass                       # 主题失败不影响功能，退回系统默认

    def _apply_window_geometry(self) -> None:
        """初始尺寸按屏幕可用区域自适应；小屏靠中间滚动区，绿色按钮固定底部。"""
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width, height = compute_window_size(screen_width, screen_height)
        # 水平居中、垂直略偏上（避免压住任务栏/托盘）
        left = max(0, (screen_width - width) // 2)
        top = max(0, (screen_height - height) // 3)
        self.root.geometry(f"{width}x{height}+{left}+{top}")
        self.root.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

    def _log_line(self, text: str) -> None:
        self._log.append(str(text))
        if len(self._log) > 300:
            self._log = self._log[-300:]
        if hasattr(self, "log_text"):
            self.log_text.configure(state="normal")
            self.log_text.insert("end", str(text) + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

    def _bg(self, func) -> None:
        threading.Thread(target=self._bg_wrap, args=(func,), daemon=True).start()

    def _bg_wrap(self, func) -> None:
        try:
            func()
        except Exception as exc:                          # noqa: BLE001
            text = f"{type(exc).__name__}: {exc}"
            self.root.after(0, lambda msg=text: self._log_line(f"❌ {msg}"))
            self.root.after(0, lambda msg=text: messagebox.showerror(APP_TITLE, msg))

    # --------------------------------------------------------------- sections --
    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        tk.Label(outer, text="MashiroPet 设置与启动（第一次照 1→5 配置；以后直接点绿色按钮）",
                 font=("Microsoft YaHei", 13, "bold")).pack(fill="x", pady=(0, 2))
        tk.Label(outer, text="平时只双击“1-启动与设置.cmd”打开本窗口，再点绿色按钮启动。"
                             "三个 exe 由本窗口/系统调用，不用直接双击。",
                 foreground="#666", wraplength=760, justify="left").pack(fill="x", pady=(0, 4))

        # 中间内容可滚动（小屏/低分辨率也能看到全部步骤），底部绿色按钮固定常驻
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self._canvas)
        window_id = self._canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind(
            "<Configure>",
            lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
        self._canvas.bind(
            "<Configure>",
            lambda e: self._canvas.itemconfigure(window_id, width=e.width))
        self._canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        self._build_api(self.content)
        self._build_model(self.content)
        self._build_voice_pack(self.content)
        self._build_gsv(self.content)
        self._build_asr(self.content)
        self._build_log(self.content)
        self._build_finish(outer)

    def _on_mousewheel(self, event) -> None:
        try:
            self._canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:                                   # noqa: BLE001
            pass

    def _labelframe(self, parent, text: str) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text=text, padding=8)
        frame.pack(fill="x", pady=5)
        return frame

    def _build_api(self, parent) -> None:
        box = self._labelframe(parent, "1. 填你自己的 API Key（必做；本程序不附带 key）")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="API Key：").pack(side="left")
        self.key_var = tk.StringVar()
        self.key_entry = ttk.Entry(row, textvariable=self.key_var, width=52, show="*")
        self.key_entry.pack(side="left", padx=4)
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="显示", variable=self.show_var,
                        command=lambda: self.key_entry.configure(
                            show="" if self.show_var.get() else "*")).pack(side="left")
        ttk.Label(box, text="申请：platform.deepseek.com → API keys → 创建，复制 sk-… 粘贴到这里",
                  foreground="#555").pack(anchor="w", pady=(2, 0))
        buttons = ttk.Frame(box)
        buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(buttons, text="保存并测试", command=self.save_api).pack(side="left")
        ttk.Button(buttons, text="清空已保存的 key",
                   command=self.clear_api).pack(side="left", padx=6)
        self.api_state = tk.StringVar()
        ttk.Label(buttons, textvariable=self.api_state).pack(side="left", padx=8)

    def _build_model(self, parent) -> None:
        box = self._labelframe(parent, "2. 导入模型（必做；下载 mashiro-models-…zip 后选它）")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Button(row, text="选择模型包并导入…", command=self.import_model).pack(side="left")
        self.model_state = tk.StringVar()
        ttk.Label(row, textvariable=self.model_state).pack(side="left", padx=8)

    def _build_voice_pack(self, parent) -> None:
        box = self._labelframe(parent, "3. 导入语音包（想要她出声就导入；下载 mashiro-voice-…zip）")
        ttk.Label(box, text="导入后：真白的语音权重和参考音频会自动放好，GPT-SoVITS 启动时自动加载，"
                            "不用手动复制任何文件。",
                  foreground="#555").pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Button(row, text="选择语音包并导入…", command=self.import_voice).pack(side="left")
        self.voicepack_state = tk.StringVar()
        ttk.Label(row, textvariable=self.voicepack_state).pack(side="left", padx=8)

    def _build_gsv(self, parent) -> None:
        box = self._labelframe(parent, "4. 语音输出（可选；需要先安装 GPT-SoVITS）")
        ttk.Label(box, text="GPT-SoVITS 只是“发声引擎”；真白的声音来自第 3 步导入的语音包。",
                  foreground="#555").pack(anchor="w")
        ttk.Label(box, text="TTS = GSV 服务 + 语音包，两者缺一不可：只启动 9880、没导入语音包，"
                            "她一样不会出声。",
                  foreground="#b26a00", wraplength=720, justify="left").pack(anchor="w")
        ttk.Label(box, text=TTS_DEFAULT_HINT,
                  foreground="#555", wraplength=720, justify="left").pack(anchor="w")
        ttk.Label(box, text="① 从官网下载安装 GPT-SoVITS（v2Pro 整合包）→ 解压到一个文件夹").pack(anchor="w")
        link_row = ttk.Frame(box)
        link_row.pack(fill="x", pady=3)
        ttk.Label(link_row, text="整合包（官方）：").pack(side="left")
        url_entry = ttk.Entry(link_row, width=52)
        url_entry.insert(0, GSV_DOWNLOAD_URL)
        url_entry.configure(state="readonly")
        url_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(link_row, text="复制链接", command=self.open_gsv_page).pack(side="left", padx=4)
        mirror_row = ttk.Frame(box)
        mirror_row.pack(fill="x")
        ttk.Label(mirror_row, text="国内镜像：").pack(side="left")
        mirror_entry = ttk.Entry(mirror_row, width=52)
        mirror_entry.insert(0, GSV_MIRROR_URL)
        mirror_entry.configure(state="readonly")
        mirror_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(mirror_row, text="复制镜像",
                   command=lambda: self.copy_text(GSV_MIRROR_URL)).pack(side="left", padx=4)
        ttk.Label(box, text="提示：GitHub Releases 里没有整合包；打开页面后进 Files 下载 v2Pro 的 .7z。",
                  foreground="#777").pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=3)
        ttk.Button(row, text="我已安装，选择 GPT-SoVITS 文件夹…",
                   command=self.choose_gsv_dir).pack(side="left")
        self.gsv_state = tk.StringVar()
        ttk.Label(box, textvariable=self.gsv_state, foreground="#555").pack(anchor="w")
        ttk.Label(box, text="② 选好后：双击“启动语音.cmd”，等窗口出现 9880 后，再启动桌宠",
                  foreground="#555").pack(anchor="w")
        ttk.Button(box, text="检查语音服务是否已启动", command=self.check_gsv).pack(anchor="w", pady=(4, 0))

    def _build_asr(self, parent) -> None:
        box = self._labelframe(parent, "5. 语音识别（可选；想对她说话才需要，二选一）")
        self.asr_choice = tk.StringVar(value="none")
        self._asr_downloading = False

        # ---- 方式一：SenseVoice（本地离线；运行时 + 权重需自行下载） ----------
        ttk.Radiobutton(
            box, text="SenseVoice 本地离线（推荐；需按下面链接下载运行时和模型）",
            variable=self.asr_choice, value="sensevoice",
            command=self._asr_choice_changed).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", padx=20)
        ttk.Button(row, text="导入 SenseVoice 文件夹…", command=self.import_asr).pack(side="left")
        self.asr_state = tk.StringVar()
        ttk.Label(row, textvariable=self.asr_state).pack(side="left", padx=8)
        self.silero_state = tk.StringVar()
        ttk.Label(row, textvariable=self.silero_state, foreground="#777").pack(side="left", padx=8)
        link1 = ttk.Frame(box)
        link1.pack(fill="x", padx=20, pady=(2, 0))
        ttk.Label(link1, text="运行时下载页：").pack(side="left")
        runtime_entry = ttk.Entry(link1, width=58)
        runtime_entry.insert(0, SENSEVOICE_RUNTIME_URL)
        runtime_entry.configure(state="readonly")
        runtime_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(link1, text="复制", command=lambda: self.copy_text(
            SENSEVOICE_RUNTIME_URL)).pack(side="left", padx=4)
        link2 = ttk.Frame(box)
        link2.pack(fill="x", padx=20)
        ttk.Label(link2, text="模型权重：").pack(side="left")
        weights_entry = ttk.Entry(link2, width=58)
        weights_entry.insert(0, f"权重 {SENSEVOICE_WEIGHTS_URL}  ·  VAD {SENSEVOICE_VAD_URL}")
        weights_entry.configure(state="readonly")
        weights_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(link2, text="复制", command=lambda: self.copy_text(
            f"{SENSEVOICE_WEIGHTS_URL}\n{SENSEVOICE_VAD_URL}")).pack(side="left", padx=4)

        # ---- 方式二：faster-whisper（本地识别；向导一键下载权重） --------------
        ttk.Radiobutton(
            box, text="faster-whisper（本地识别；点下面按钮下载一次，约 460 MB，有进度）",
            variable=self.asr_choice, value="faster-whisper",
            command=self._asr_choice_changed).pack(anchor="w", pady=(8, 0))
        row2 = ttk.Frame(box)
        row2.pack(fill="x", padx=20)
        self.asr_download_button = ttk.Button(
            row2, text="下载 faster-whisper 模型…", command=self.download_faster_whisper)
        self.asr_download_button.pack(side="left")
        self.asr_download_state = tk.StringVar()
        ttk.Label(row2, textvariable=self.asr_download_state).pack(side="left", padx=8)
        self.asr_progress = ttk.Progressbar(box, mode="determinate", maximum=100, length=420)
        self.asr_progress.pack(anchor="w", padx=20, pady=(2, 0))

        # ---- 方式三：不用 -------------------------------------------------------
        ttk.Radiobutton(box, text="暂时不用语音输入", variable=self.asr_choice, value="none",
                        command=self._asr_choice_changed).pack(anchor="w", pady=(8, 0))
        ttk.Label(box, text="说明：faster-whisper 模型只需下载一次；下载失败会提示，可重试。"
                            "SenseVoice 需要自己下载运行时 exe 和两个 .gguf 权重。",
                  foreground="#777").pack(anchor="w")
        ttk.Button(box, text="保存识别方式", command=self.save_asr).pack(anchor="w", pady=(4, 0))

    def copy_text(self, text: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
        except Exception:                                   # noqa: BLE001
            pass
        self._log_line("📋 已复制到剪贴板：" + text.replace("\n", " | "))

    def _build_finish(self, parent) -> None:
        box = ttk.Frame(parent)
        box.pack(fill="x", pady=10)
        self.finish_state = tk.StringVar()
        ttk.Label(box, textvariable=self.finish_state, font=("Microsoft YaHei", 10)).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=4)
        self.launch_button = tk.Button(
            row, text="✅ 启动桌宠", font=("Microsoft YaHei", 12, "bold"),
            bg="#AE4E7F", fg="white", activebackground="#8F3F68", activeforeground="white",
            disabledforeground="#D8C9C2", relief="flat", padx=18, pady=8,
            command=self.finish_and_launch)
        self.launch_button.pack(side="left")
        ttk.Button(row, text="保存后先关闭", command=self.root.destroy).pack(side="left", padx=10)

    def _build_log(self, parent) -> None:
        box = self._labelframe(parent, "日志（出问题时把这里的内容发给开发者）")
        self.log_text = tk.Text(box, height=6, wrap="word", state="disabled",
                                font=("Consolas", 8), bg="#FFFDFC", fg="#3D332B",
                                insertbackground="#3D332B", relief="flat",
                                highlightthickness=1, highlightbackground="#E5DDD7")
        scroll = ttk.Scrollbar(box, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    # ----------------------------------------------------------------- steps --
    def refresh(self) -> None:
        brain = read_config().get("brain") or {}
        key = brain.get("api_key")
        if key:
            self.key_var.set(str(key))
        self.api_state.set("✅ 已配置" if key else "尚未填写")
        model_count = count_costumes()
        self.model_state.set(f"✅ 已导入（{model_count} 套服装）" if model_count
                             else "尚未导入")
        backend, endpoint = tts_backend_and_endpoint()
        gsv_ok, weights, audio = gsv_voicepack_status()
        ok, _, _ = voice_status()
        if backend in ("irodori-v5", "irodori"):
            self.voicepack_state.set(
                f"✅ 已导入（权重 {weights}、参考音频 {audio}；当前使用 {backend}）"
                if gsv_ok else f"无需导入（当前默认 {backend}；仅切回 GPT-SoVITS 时需要）"
            )
        else:
            self.voicepack_state.set(
                f"✅ 已导入（权重 {weights}、参考音频 {audio}）"
                if gsv_ok else "尚未导入（没有语音也能用，只是不出声）"
            )
        gsv = saved_gsv_dir()
        if gsv and not gsv_dir_file().is_file():
            try:
                gsv_dir_file().write_text(gsv, encoding="utf-8")
                self._log_line(f"✅ 已自动找到 GPT-SoVITS：{gsv}")
            except OSError:
                pass
        online = gsv_online()
        svc_online = online
        svc_detail = ""
        if backend in ("irodori-v5", "irodori"):
            svc_online, svc_detail = tts_health_probe(backend, endpoint)
        self.gsv_state.set(tts_status_text(ok, online, gsv, gsv_dir_ok(gsv),
                                           backend=backend, endpoint=endpoint,
                                           service_online=svc_online,
                                           service_detail=svc_detail))
        asr_kind = asr_backend()
        if asr_enabled():
            self.asr_choice.set(asr_kind if asr_kind in ("sensevoice", "faster-whisper")
                                else "sensevoice")
        else:
            self.asr_choice.set("none")
        self.asr_state.set("✅ SenseVoice 文件已导入" if asr_status() else "未导入 SenseVoice 文件")
        self.silero_state.set("VAD ✅" if silero_ready() else "VAD ❌ 缺失")
        if not self._asr_downloading:
            self.asr_download_state.set("✅ 模型已下载" if faster_whisper_ready()
                                        else "未下载（点左边按钮，约 460MB）")
        ready = bool(key) and model_count > 0
        if ready and backend in ("irodori-v5", "irodori"):
            if svc_online:
                self.finish_state.set("都准备好了，点下面绿色按钮启动（会自动关掉旧实例再启动）↓")
            else:
                label = "V5" if backend == "irodori-v5" else "V4"
                self.finish_state.set(
                    f"文字模式仍可启动，要语音请先启动本机 {label} 服务（{endpoint}）↓"
                )
        elif ready and gsv_ok:
            self.finish_state.set("都准备好了，点下面绿色按钮启动（会自动关掉旧实例再启动）↓")
        elif ready:
            self.finish_state.set("点下面绿色按钮即可启动（没有语音包则只有文字，可之后再导入）↓")
        else:
            self.finish_state.set("还差：① API Key ② 模型包（导入后才能启动）")
        self.launch_button.configure(state="normal" if ready else "disabled")

    def save_api(self) -> None:
        key = self.key_var.get().strip()
        if not key:
            messagebox.showwarning(APP_TITLE, "请先粘贴 API Key")
            return        # 关键：base_url/model 必须一起写，否则主程序会报 "模型未配置"
        values = dict(BRAIN_DEFAULTS)
        values["api_key"] = key
        brain = read_config().get("brain") or {}
        for name in BRAIN_DEFAULTS:
            if str(brain.get(name) or "").strip():
                values[name] = str(brain[name])
        merge_config("brain", values)
        self._log_line("✅ API Key 与接口地址/模型已保存（不会显示/上传）")
        # 关键：保存后必须立刻重算「能不能启动」。旧实现只 test_api()，
        # 底部状态和绿色按钮还停在保存前的快照 → 用户明明填了 key 仍显示「还差 API Key」。
        self.refresh()
        self.test_api()

    def clear_api(self) -> None:
        """把已保存的 API Key 从 config.json 删除（分享文件夹/换电脑前用）。"""
        data = read_config()
        brain = data.get("brain") if isinstance(data.get("brain"), dict) else {}
        had = bool(str(brain.get("api_key") or "").strip())
        if had:
            brain["api_key"] = ""
            data["brain"] = brain
            try:
                write_config(data)
            except OSError as exc:
                messagebox.showerror(APP_TITLE, f"写入失败：{exc}")
                return
        self.key_var.set("")
        self.api_state.set("已清空" if had else "本来就没有保存 key")
        self._log_line("🧹 已清除本机保存的 API Key" if had else "本机没有保存 API Key")
        self.refresh()

    def test_api(self) -> None:
        brain = read_config().get("brain") or {}
        key = brain.get("api_key") or self.key_var.get().strip()
        base = str(brain.get("base_url") or "https://api.deepseek.com/v1")
        if not key:
            self.api_state.set("❌ 还没填 key")
            return
        self._log_line(f"正在测试连接：{base} …")
        self.api_state.set("测试中…")

        def worker() -> None:
            request = urllib.request.Request(f"{base.rstrip('/')}/models",
                                             headers={"Authorization": f"Bearer {key}"})
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    response.read(200)
                self.root.after(0, lambda: self.api_state.set("✅ 连接成功，key 可用"))
                self.root.after(0, lambda: self._log_line("✅ API 连接成功"))
            except urllib.error.HTTPError as exc:
                hint = "（key 无效/无权限）" if exc.code in (401, 403) else ""
                msg = f"HTTP {exc.code} {hint}"
                self.root.after(0, lambda m=msg: self.api_state.set(f"❌ {m}"))
                self.root.after(0, lambda m=msg: self._log_line(f"❌ 连接失败：{m}"))
            except Exception as exc:                        # noqa: BLE001
                msg = f"{type(exc).__name__}: {exc}"
                self.root.after(0, lambda m=msg: self.api_state.set(f"❌ {m}"))
                self.root.after(0, lambda m=msg: self._log_line(f"❌ 连接失败：{m}"))

        self._bg(worker)

    def _install_pack(self, kind: str, path: str) -> None:
        try:
            from tools.packaging import models, voices
        except Exception as exc:                            # noqa: BLE001
            self.root.after(0, lambda m=str(exc): self._log_line(f"❌ 导入模块不可用：{m}"))
            return
        self.root.after(0, lambda: self._log_line(f"正在导入{kind}：{Path(path).name} …"))
        if kind == "模型包":
            result = models.install_model_package(
                path, content_paths()["resources"] / "models_patched", log=None)
            self.root.after(0, lambda r=result: self._log_line(f"✅ 模型已安装：{r.get('target')}"))
        else:
            result = voices.install_voice_package(path, app_root=self.base, log=None)
            self.root.after(0, lambda r=result: self._log_line(f"✅ 语音已安装：{r.get('voices_file')}"))
        self.root.after(0, self.refresh)

    def import_model(self) -> None:
        path = filedialog.askopenfilename(
            title="选择模型包（mashiro-models-xxx.modelpkg.zip）",
            filetypes=[("模型包", "*.modelpkg.zip *.modelpkg.zst"), ("所有文件", "*.*")])
        if path:
            self.model_state.set("导入中…")
            self._bg(lambda: self._install_pack("模型包", path))

    def import_voice(self) -> None:
        path = filedialog.askopenfilename(
            title="选择语音包（mashiro-voice-xxx.voicepkg.zip）",
            filetypes=[("语音包", "*.voicepkg.zip"), ("所有文件", "*.*")])
        if path:
            self.voicepack_state.set("导入中…")
            self._bg(lambda: self._install_pack("语音包", path))

    def choose_gsv_dir(self) -> None:
        directory = filedialog.askdirectory(title="选择 GPT-SoVITS 解压出来的文件夹")
        if not directory:
            return
        if not gsv_dir_ok(directory):
            messagebox.showwarning(
                APP_TITLE,
                "这个文件夹里没找到 runtime\\python.exe 和 api_v2.py。\n"
                "请选择 GPT-SoVITS 的解压根目录（不是子文件夹）。")
            return
        gsv_dir_file().write_text(str(Path(directory)), encoding="utf-8")
        self._log_line(f"✅ 已记住 GPT-SoVITS 路径：{directory}")
        self.refresh()

    def check_gsv(self) -> None:
        self.refresh()
        backend, endpoint = tts_backend_and_endpoint()
        if backend in ("irodori-v5", "irodori"):
            svc_online, svc_detail = tts_health_probe(backend, endpoint)
            if svc_online:
                messagebox.showinfo(APP_TITLE, f"✅ {svc_detail}，可以直接启动桌宠了。")
            else:
                label = "V5" if backend == "irodori-v5" else "V4"
                messagebox.showinfo(
                    APP_TITLE,
                    f"{svc_detail}。\n\n文字模式仍可启动，要语音请先启动本机 {label} 服务（{endpoint}）。",
                )
            return
        online = gsv_online()
        voicepack_ready = voice_status()[0]
        if online and not voicepack_ready:
            messagebox.showwarning(
                APP_TITLE,
                "9880 端口在线，但语音包还没导入（第 3 步）→ TTS 仍然不会出声。\n"
                "请先到第 3 步点“选择语音包并导入…”，再启动桌宠。")
            return
        if online:
            messagebox.showinfo(
                APP_TITLE, "语音服务已启动（9880 在线）且语音包已导入，可以直接启动桌宠了。")
        else:
            messagebox.showinfo(
                APP_TITLE,
                "语音服务还没启动。\n请双击程序目录里的“启动语音.cmd”，等窗口显示\n"
                "TTS api server listening on 127.0.0.1:9880\n然后再启动桌宠。")

    def open_gsv_page(self) -> None:
        """复制下载链接到剪贴板（不尝试拉起浏览器，避免无默认浏览器时没反应）。"""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(GSV_DOWNLOAD_URL)
            self.root.update_idletasks()
        except Exception:                               # noqa: BLE001
            pass
        messagebox.showinfo(
            APP_TITLE,
            f"下载链接已复制到剪贴板：\n{GSV_DOWNLOAD_URL}\n\n"
            "请粘贴到浏览器地址栏打开（选 v2Pro 整合包）。")

    def import_asr(self) -> None:
        directory = filedialog.askdirectory(title="选择 SenseVoice 的 funasr-llamacpp 文件夹")
        if not directory:
            return
        src = Path(directory)

        def worker() -> None:
            if not (src / "llama-funasr-sensevoice.exe").is_file():
                self.root.after(0, lambda: messagebox.showerror(
                    APP_TITLE, "文件夹里没有 llama-funasr-sensevoice.exe。\n"
                               "请选择下载解压后的 funasr-llamacpp 文件夹。"))
                return
            target = content_paths()["asr"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, target, dirs_exist_ok=True)
            self.root.after(0, lambda: self._log_line(f"✅ SenseVoice 已导入：{target}"))
            self.asr_choice.set("sensevoice")
            self.save_asr()
            self.root.after(0, self.refresh)

        self._bg(worker)

    def _asr_choice_changed(self) -> None:
        choice = self.asr_choice.get()
        if choice == "sensevoice" and not asr_status():
            self.asr_state.set("还需导入 SenseVoice 文件")
        elif choice == "faster-whisper" and not faster_whisper_ready():
            self.asr_download_state.set("还没下载，点“下载 faster-whisper 模型…”")

    def download_faster_whisper(self) -> None:
        if self._asr_downloading:
            return
        if faster_whisper_ready():
            self.asr_choice.set("faster-whisper")
            self.save_asr()
            return
        self._asr_downloading = True
        self.asr_download_button.configure(state="disabled")
        self.asr_progress["value"] = 0
        self.asr_download_state.set("准备下载…")
        self._log_line("开始下载 faster-whisper 模型（约 460MB；HuggingFace，失败自动换镜像）…")
        self._bg(self._download_faster_whisper_worker)

    def _set_download_progress(self, name: str, index: int, pct: int) -> None:
        self.asr_progress["value"] = pct
        self.asr_download_state.set(
            f"下载 {name}（{index}/{len(FASTER_WHISPER_FILES)}）：{pct}%")

    def _download_failed(self) -> None:
        self._asr_downloading = False
        self.asr_download_button.configure(state="normal")
        self.asr_download_state.set("❌ 下载失败，可点按钮重试（或检查网络）")

    def _download_finished(self) -> None:
        self._asr_downloading = False
        self.asr_download_button.configure(state="normal")
        self.asr_progress["value"] = 100
        self.asr_download_state.set("✅ faster-whisper 模型已就绪")
        self.asr_choice.set("faster-whisper")
        self.save_asr()

    def _download_faster_whisper_worker(self) -> None:
        try:
            target = faster_whisper_dir()
            target.mkdir(parents=True, exist_ok=True)
            for index, name in enumerate(FASTER_WHISPER_FILES, 1):
                dest = target / name
                if name == "model.bin":
                    if dest.is_file() and dest.stat().st_size > 1024 * 1024:
                        continue
                elif dest.is_file() and dest.stat().st_size > 0:
                    continue
                last_error = ""
                ok = False
                for base in FASTER_WHISPER_BASES:
                    try:
                        request = urllib.request.Request(
                            f"{base}/{name}", headers={"User-Agent": "MashiroPet-setup"})
                        with urllib.request.urlopen(request, timeout=60) as response:
                            total = int(response.headers.get("Content-Length") or 0)
                            received = 0
                            tmp = dest.with_name(name + ".part")
                            with open(tmp, "wb") as handle:
                                while True:
                                    block = response.read(1 << 20)
                                    if not block:
                                        break
                                    handle.write(block)
                                    received += len(block)
                                    pct = int(received * 100 / total) if total else 0
                                    self.root.after(
                                        0, lambda n=name, i=index, p=pct:
                                        self._set_download_progress(n, i, p))
                            os.replace(tmp, dest)
                        ok = True
                        break
                    except Exception as exc:                # noqa: BLE001
                        last_error = f"{type(exc).__name__}: {exc}"
                if not ok:
                    raise RuntimeError(f"下载 {name} 失败：{last_error}")
                self.root.after(0, lambda n=name, i=index: self._log_line(
                    f"✅ 已下载 {n}（{i}/{len(FASTER_WHISPER_FILES)}）"))
            if not faster_whisper_ready():
                raise RuntimeError("下载完成但校验失败（model.bin 可能不完整），请重试")
            self.root.after(0, self._download_finished)
        except Exception:
            self.root.after(0, self._download_failed)
            raise

    def save_asr(self) -> None:
        choice = self.asr_choice.get()
        # 默认「直接说话」：关闭唤醒词，VAD 切出语音就直接转写（用户不用喊“真白”）
        common = {"enabled": True, "always_listening": True, "wake_word_enabled": False}
        if choice == "sensevoice":
            if not asr_status():
                messagebox.showwarning(APP_TITLE, "先点“导入 SenseVoice 文件夹…”导入文件。")
                return
            merge_config("asr", {**common, "backend": "sensevoice"})
            asr_marker().write_text("sensevoice", encoding="utf-8")
            self._log_line("✅ 已设置为：SenseVoice 本地识别（直接说话，不用喊唤醒词）")
        elif choice == "faster-whisper":
            if not faster_whisper_ready():
                messagebox.showwarning(
                    APP_TITLE, "先点“下载 faster-whisper 模型…”把模型下载完。")
                return
            merge_config("asr", {**common, "backend": "faster-whisper"})
            asr_marker().write_text("faster-whisper", encoding="utf-8")
            self._log_line("✅ 已设置为：faster-whisper 本地识别（直接说话，不用喊唤醒词）")
        else:
            merge_config("asr", {"enabled": False})
            if asr_marker().is_file():
                asr_marker().unlink()
            self._log_line("已关闭语音识别（启动时不会占用麦克风）")
        self.refresh()

    def _kill_running(self) -> None:
        """点“启动”= 重启：先结束旧实例，否则单实例守卫会挡住新进程。"""
        flags = 0x08000000 if os.name == "nt" else 0        # CREATE_NO_WINDOW
        for name in ("MashiroPetPet.exe", "MashiroPet.exe"):
            try:
                subprocess.run(["taskkill", "/F", "/IM", name],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=flags, timeout=15, check=False)
            except Exception:                               # noqa: BLE001
                pass

    def _voicepack_missing_hint(self) -> None:
        """点启动时若语音包缺失，只提示一次（不阻止启动：可以先用文字聊天）。"""
        if self._voicepack_hint_shown:
            return
        if voice_status()[0]:
            backend, endpoint = tts_backend_and_endpoint()
            if backend in ("irodori-v5", "irodori"):
                svc_online, svc_detail = tts_health_probe(backend, endpoint)
                if not svc_online:
                    self._voicepack_hint_shown = True
                    label = "V5" if backend == "irodori-v5" else "V4"
                    self._log_line(
                        f"ℹ {svc_detail}：文字模式仍可启动，要语音请先启动本机 {label} 服务"
                    )
            return
        self._voicepack_hint_shown = True
        self._log_line("⚠ 语音包未导入：本次启动只有文字、不会出声（第 3 步导入后可出声）")
        messagebox.showinfo(
            APP_TITLE,
            "提示：语音包还没导入（第 3 步），所以这次启动只有文字、不会出声。\n\n"
            "想让她说话：先到第 3 步导入语音包，再启动 GPT-SoVITS（第 4 步）。\n\n"
            "（此提示只弹一次，启动照常继续。）")

    def finish_and_launch(self) -> None:
        if not api_key_configured():
            messagebox.showwarning(APP_TITLE, "还没填 API Key。")
            return
        if count_costumes() <= 0:
            messagebox.showwarning(APP_TITLE, "还没导入模型包，先完成第 2 步。")
            return
        exe = self.base / "MashiroPet.exe"
        if not exe.is_file():
            messagebox.showerror(APP_TITLE, f"找不到 {exe}")
            return
        self._voicepack_missing_hint()
        # 兼容旧配置：曾把 wake_word_enabled 写成 true 的用户，启动前改回“直接说话”
        if asr_enabled():
            merge_config("asr", {"enabled": True, "wake_word_enabled": False})
        # 只有向导里保存过 ASR 配置才带 --voice；否则不抢麦克风
        use_voice = asr_enabled()
        args = ["--ui", "--spawn-pet"] + (["--voice"] if use_voice else [])
        self._log_line("正在关闭旧实例并启动桌宠…")
        self._kill_running()
        time.sleep(1.5)
        try:
            subprocess.Popen([str(exe), *args], cwd=str(self.base))  # noqa: S603
        except Exception as exc:                            # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"启动失败：{exc}")
            return
        self._log_line("✅ 已启动桌宠，本窗口可以关闭了。")
        self.root.after(600, self.root.destroy)


# --------------------------------------------------------------------------- #
# 无 GUI 自检（构建/回归用）
# --------------------------------------------------------------------------- #
def _parse_args(argv: list[str], flag: str) -> tuple[list[str], str]:
    rest = [item for item in argv[1:] if item != flag]
    out_path = ""
    if "--out" in rest:
        index = rest.index("--out")
        if index + 1 < len(rest):
            out_path = rest[index + 1]
            del rest[index:index + 2]
    return rest, out_path


def _write_result(lines: list[str], out_path: str) -> None:
    text = "\n".join(lines)
    if out_path:
        try:
            Path(out_path).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            _emit(f"[WARN] cannot write {out_path}: {exc}")
    _emit(text)


def run_selfcheck(argv: list[str]) -> int:
    rest, out_path = _parse_args(argv, "--selfcheck")
    if not rest:
        _emit("usage: --selfcheck <package> [--out result.txt]")
        return 2
    lines: list[str] = []
    ok = False
    try:
        from tools.packaging import models, voices

        package = rest[0]
        if "voicepkg" in Path(package).name.lower():
            report = voices.verify_voice_package(package)
        else:
            report = models.verify_model_package(package)
        lines.append(report.summary())
        lines.extend(f"[error] {item}" for item in report.errors)
        lines.extend(f"[warn] {item}" for item in report.warnings)
        ok = bool(report.ok)
    except Exception as exc:                                # noqa: BLE001
        lines.append(f"[EXC] {type(exc).__name__}: {exc}")
    _write_result(lines, out_path)
    return 0 if ok else 1


def run_import_test(argv: list[str]) -> int:
    rest, out_path = _parse_args(argv, "--import-test")
    if not rest:
        _emit("usage: --import-test <package> [...] [--out result.txt]")
        return 2
    lines: list[str] = []
    ok = True
    try:
        from tools.packaging import models, voices

        for package in rest:
            name = Path(package).name
            lines.append(f"[..] import {name}")
            if "voicepkg" in name.lower():
                result = voices.install_voice_package(package, app_root=app_root())
                lines.append(f"[OK] voice -> {result.get('voices_file')}")
            else:
                result = models.install_model_package(
                    package, app_root() / "resources" / "models_patched")
                lines.append(f"[OK] model -> {result.get('target')}")
            lines.extend(f"[warn] {item}" for item in result.get("warnings") or [])
    except Exception as exc:                                # noqa: BLE001
        ok = False
        lines.append(f"[EXC] {type(exc).__name__}: {exc}")
    _write_result(lines, out_path)
    return 0 if ok else 1


def main() -> int:
    # 必须在创建 Tk() 之前声明 DPI 感知：否则 Windows 按 100% 位图拉伸窗口，
    # 2560×1600 / 150% 缩放下字体和图标都会发糊。
    enable_dpi_awareness()
    root = tk.Tk()
    # 按真实 DPI 算 tk scaling（1 点 = 1/72 英寸），不再写死固定倍数。
    # 正文字号是“点”，Tk 会按此缩放自动换算像素，所以不再另外放大命名字体
    # （叠加会二次放大，ttk 正文反而超过显式 13pt 的标题）。
    apply_tk_scaling(root)
    SetupApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        raise SystemExit(run_selfcheck(sys.argv))
    if "--import-test" in sys.argv:
        raise SystemExit(run_import_test(sys.argv))
    raise SystemExit(main())
