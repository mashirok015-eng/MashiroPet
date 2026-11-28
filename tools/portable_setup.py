# -*- coding: utf-8 -*-
"""MashiroPet 便携版·首次配置向导（Tkinter，无第三方依赖）。

双击 ``MashiroPetSetup.exe`` 打开。功能：

1. 填 **API key**（隐藏输入）+ provider/base_url/model，保存到 exe 同目录 ``config.json``；
   “测试连接”会向 base_url 发一次 ``GET /models`` 验证 key。
2. **导入资源包**：选择 ``*.modelpkg.zip`` / ``*.voicepkg.zip`` 一键安装；
   也可以选择 SenseVoice 的 ``funasr-llamacpp`` 目录复制到 ``resources/asr/``。
3. **状态检查**：模型服装数 / 语音权重 + 参考音频 / ASR 文件 / GPT-SoVITS 9880 是否在线。
4. 快捷入口：打开安装指南、GPT-SoVITS 下载页。

约束：只依赖标准库 + 同仓库的 ``tools.packaging``（打包时一并冻结），不 import 应用运行时，
避免向导被 Qt/OpenGL 依赖拖住。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception as exc:                                   # pragma: no cover
    raise SystemExit(f"Tkinter 不可用：{exc}")

APP_TITLE = "MashiroPet 首次配置"
GSV_RELEASES_URL = "https://github.com/RVC-Boss/GPT-SoVITS/releases"
GSV_GUIDE_URL = "https://github.com/RVC-Boss/GPT-SoVITS"
SETTINGS = (
    ("provider", "服务商", "deepseek", "例如 deepseek / openai / ollama"),
    ("base_url", "Base URL", "https://api.deepseek.com/v1", "OpenAI 兼容接口地址"),
    ("model", "模型", "deepseek-chat", "主对话模型"),
    ("aux_model", "辅助模型", "deepseek-chat", "记忆抽取 / 主动问候（可同主模型）"),
)


def app_root() -> Path:
    """便携版 = 本 exe 所在目录；源码调试 = 仓库根。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def config_path() -> Path:
    override = os.environ.get("BANDORIPET_CONFIG", "").strip()
    return Path(override) if override else app_root() / "config.json"


def read_config() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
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


def gsv_online(timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 9880), timeout=timeout):
            return True
    except OSError:
        return False


def count_costumes(resources: Path) -> int:
    root = resources / "models_patched" / "mashiro"
    if not root.is_dir():
        return 0
    count = 0
    for entry in root.iterdir():
        if entry.is_dir() and ((entry / "model.json").is_file()
                               or any(entry.glob("*.model3.json"))):
            count += 1
    return count


class SetupApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.base = app_root()
        self.resources = self.base / "resources"
        self._log_lines: list[str] = []
        root.title(f"{APP_TITLE} · {self.base}")
        root.geometry("760x680")
        root.minsize(680, 600)
        self._build()
        self.reload_config()
        self.refresh_status()

    # ------------------------------------------------------------------ UI --
    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        api = ttk.LabelFrame(outer, text="1) 填你自己的 LLM API key（本程序不附带 key）", padding=8)
        api.pack(fill="x")
        self.vars: dict[str, tk.StringVar] = {}
        for row, (key, label, default, hint) in enumerate(SETTINGS):
            ttk.Label(api, text=label, width=12).grid(row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=default)
            self.vars[key] = var
            ttk.Entry(api, textvariable=var, width=48).grid(row=row, column=1, sticky="we", pady=2)
            ttk.Label(api, text=hint, foreground="#666").grid(row=row, column=2, sticky="w", padx=6)

        row = len(SETTINGS)
        ttk.Label(api, text="API Key", width=12).grid(row=row, column=0, sticky="w", pady=2)
        self.key_var = tk.StringVar()
        self.key_entry = ttk.Entry(api, textvariable=self.key_var, width=48, show="*")
        self.key_entry.grid(row=row, column=1, sticky="we", pady=2)
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(api, text="显示", variable=self.show_var,
                        command=self._toggle_key).grid(row=row, column=2, sticky="w", padx=6)

        buttons = ttk.Frame(api)
        buttons.grid(row=row + 1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Button(buttons, text="保存配置", command=self.save).pack(side="left")
        ttk.Button(buttons, text="测试连接", command=self.test_api).pack(side="left", padx=6)
        ttk.Button(buttons, text="清空 key", command=lambda: self.key_var.set("")).pack(side="left")

        packs = ttk.LabelFrame(outer, text="2) 导入资源（模型包 / 语音包 / ASR）", padding=8)
        packs.pack(fill="x", pady=(8, 0))
        ttk.Button(packs, text="导入模型包(.zip)…", command=self.import_model).pack(side="left")
        ttk.Button(packs, text="导入语音包(.zip)…", command=self.import_voice).pack(side="left", padx=6)
        ttk.Button(packs, text="导入 SenseVoice 目录…", command=self.import_asr).pack(side="left")

        status = ttk.LabelFrame(outer, text="3) 环境检查", padding=8)
        status.pack(fill="x", pady=(8, 0))
        self.status_text = tk.Text(status, height=7, wrap="none", state="disabled",
                                   font=("Consolas", 9))
        self.status_text.pack(fill="x")
        bar = ttk.Frame(status)
        bar.pack(fill="x", pady=(4, 0))
        ttk.Button(bar, text="刷新检查", command=self.refresh_status).pack(side="left")
        ttk.Button(bar, text="打开安装指南", command=self.open_guide).pack(side="left", padx=6)
        ttk.Button(bar, text="GPT-SoVITS 下载页", command=self.open_gsv).pack(side="left")

        log_frame = ttk.LabelFrame(outer, text="日志", padding=6)
        log_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.log_text = tk.Text(log_frame, height=8, wrap="word", state="disabled",
                                font=("Consolas", 9))
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _toggle_key(self) -> None:
        self.key_entry.configure(show="" if self.show_var.get() else "*")

    # -------------------------------------------------------------- helpers --
    def log(self, message: str) -> None:
        self._log_lines.append(str(message))
        if len(self._log_lines) > 500:
            self._log_lines = self._log_lines[-500:]
        self.log_text.configure(state="normal")
        self.log_text.insert("end", str(message) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        self.root.update_idletasks()

    def set_status(self, lines: list[str]) -> None:
        self.status_text.configure(state="normal")
        self.status_text.delete("1.0", "end")
        self.status_text.insert("end", "\n".join(lines))
        self.status_text.configure(state="disabled")

    def run_bg(self, func) -> None:
        threading.Thread(target=self._bg_wrapper, args=(func,), daemon=True).start()

    def _bg_wrapper(self, func) -> None:
        try:
            func()
        except Exception as exc:                            # noqa: BLE001
            text = f"{type(exc).__name__}: {exc}"
            self.root.after(0, lambda msg=text: self.log(f"[错误] {msg}"))
            self.root.after(0, lambda msg=text: messagebox.showerror(APP_TITLE, msg))

    # --------------------------------------------------------------- config --
    def reload_config(self) -> None:
        data = read_config()
        brain = data.get("brain") if isinstance(data.get("brain"), dict) else {}
        for key, _label, default, _hint in SETTINGS:
            value = str(brain.get(key) or default)
            self.vars[key].set(value)
        self.key_var.set(str(brain.get("api_key") or ""))
        self.log(f"配置文件：{config_path()}")

    def save(self) -> None:
        data = read_config()
        brain = data.get("brain") if isinstance(data.get("brain"), dict) else {}
        for key, _label, _default, _hint in SETTINGS:
            brain[key] = self.vars[key].get().strip()
        brain["api_key"] = self.key_var.get().strip()
        data["brain"] = brain
        try:
            path = write_config(data)
        except Exception as exc:                            # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"保存失败：{exc}")
            return
        self.log(f"[OK] 已保存：{path}")
        if brain["api_key"]:
            self.log("[OK] API key 已写入（不会显示在日志里）")
        else:
            self.log("[!] API key 还是空的：对话/记忆/主动问候不可用")
        self.refresh_status()

    def test_api(self) -> None:
        base = self.vars["base_url"].get().strip().rstrip("/")
        key = self.key_var.get().strip()
        if not key:
            messagebox.showwarning(APP_TITLE, "请先填 API key")
            return
        if not base:
            messagebox.showwarning(APP_TITLE, "请先填 Base URL")
            return
        self.log(f"[..] 测试连接 {base}/models …")

        def worker() -> None:
            request = urllib.request.Request(
                f"{base}/models", headers={"Authorization": f"Bearer {key}"})
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    body = response.read(400).decode("utf-8", "replace")
                self.root.after(0, lambda: self.log(f"[OK] 连接成功：{body[:120]}"))
                self.root.after(0, lambda: messagebox.showinfo(APP_TITLE, "连接成功，API key 可用。"))
            except urllib.error.HTTPError as exc:
                hint = "（key 无效/无权限）" if exc.code in (401, 403) else ""
                message = f"HTTP {exc.code} {hint}"
                self.root.after(0, lambda msg=message: self.log(f"[FAIL] {msg}"))
                self.root.after(0, lambda msg=message: messagebox.showerror(
                    APP_TITLE, f"连接失败：{msg}"))
            except Exception as exc:                        # noqa: BLE001
                message = f"{type(exc).__name__}: {exc}"
                self.root.after(0, lambda msg=message: self.log(f"[FAIL] {msg}"))
                self.root.after(0, lambda msg=message: messagebox.showerror(
                    APP_TITLE, f"连接失败：{msg}"))

        self.run_bg(worker)

    # ---------------------------------------------------------------- packs --
    def _import_pack(self, kind: str, path: str) -> None:
        try:
            from tools.packaging import models, voices
        except Exception as exc:                            # noqa: BLE001
            self.log(f"[错误] 资源导入模块不可用：{exc}")
            return
        if not path:
            return
        self.log(f"[..] 校验并导入 {kind}：{Path(path).name}")
        if kind == "模型包":
            result = models.install_model_package(path, self.resources / "models_patched", log=self.log)
            self.log(f"[OK] 模型已安装：{result.get('target')}")
        else:
            result = voices.install_voice_package(path, app_root=self.base, log=self.log)
            self.log(f"[OK] 语音已安装：{result.get('voices_file')}")
        self.root.after(0, self.refresh_status)

    def import_model(self) -> None:
        path = filedialog.askopenfilename(
            title="选择模型包（*.modelpkg.zip / *.modelpkg.zst）",
            filetypes=[("模型包", "*.modelpkg.zip *.modelpkg.zst"), ("所有文件", "*.*")],
        )
        if path:
            self.run_bg(lambda: self._import_pack("模型包", path))

    def import_voice(self) -> None:
        path = filedialog.askopenfilename(
            title="选择语音包（*.voicepkg.zip）",
            filetypes=[("语音包", "*.voicepkg.zip"), ("所有文件", "*.*")],
        )
        if path:
            self.run_bg(lambda: self._import_pack("语音包", path))

    def import_asr(self) -> None:
        directory = filedialog.askdirectory(title="选择 SenseVoice 的 funasr-llamacpp 目录")
        if not directory:
            return
        src = Path(directory)

        def worker() -> None:
            needed = ["llama-funasr-sensevoice.exe", "sensevoice-small-q8.gguf"]
            missing = [name for name in needed
                       if not ((src / name).is_file() or (src.parent / name).is_file())]
            if missing:
                self.root.after(0, lambda: self.log(f"[FAIL] 目录里缺：{missing}"))
                self.root.after(0, lambda: messagebox.showerror(
                    APP_TITLE, f"目录里缺文件：{missing}\n需要 funasr-llamacpp 的 exe + sensevoice gguf。"))
                return
            source = src if (src / needed[0]).is_file() else src.parent
            target = self.resources / "asr" / "funasr-llamacpp"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
            self.root.after(0, lambda: self.log(f"[OK] ASR 已复制到：{target}"))
            self.root.after(0, self.refresh_status)

        self.run_bg(worker)

    # --------------------------------------------------------------- status --
    def refresh_status(self) -> None:
        brain = read_config().get("brain") or {}
        api_ok = bool(str(brain.get("api_key") or "").strip())
        costumes = count_costumes(self.resources)
        voices_json = self.resources / "tts" / "voices.json"
        voice_ok = voices_json.is_file()
        weights_dir = self.resources / "tts" / "models" / "mashiro"
        weights = len(list(weights_dir.glob("*"))) if weights_dir.is_dir() else 0
        audio_dir = self.resources / "audio_reference" / "mashiro"
        audio = len(list(audio_dir.glob("*"))) if audio_dir.is_dir() else 0
        asr_dir = self.resources / "asr" / "funasr-llamacpp"
        asr_ok = (asr_dir / "sensevoice-small-q8.gguf").is_file()
        lines = [
            f"程序目录      : {self.base}",
            f"API key       : {'已配置' if api_ok else '空 → 对话/记忆不可用（在上方填写后保存）'}",
            f"模型（服装数）: {costumes}" + ("" if costumes else "  ← 用“导入模型包”"),
            f"语音注册表    : {'OK' if voice_ok else '缺 → 用“导入语音包”'}，权重 {weights} 个，参考音频 {audio} 条",
            f"ASR（SenseVoice）: {'OK' if asr_ok else '缺 → 用“导入 SenseVoice 目录”（或改用 faster-whisper，见指南）'}",
            f"GPT-SoVITS 9880: {'在线' if gsv_online() else '未启动（语音输出会退化为纯文字；双击 3-start-tts.cmd 或按指南安装）'}",
        ]
        self.set_status(lines)

    # ---------------------------------------------------------------- links --
    def open_guide(self) -> None:
        candidates = [self.base / "INSTALL-GUIDE.md", self.base / "使用说明.txt",
                      self.base / "docs" / "USER-GUIDE.md"]
        for path in candidates:
            if path.is_file():
                try:
                    os.startfile(path)  # type: ignore[attr-defined]
                    return
                except Exception:                           # noqa: BLE001
                    continue
        messagebox.showinfo(APP_TITLE, "指南文件不在程序目录；可到 GitHub 仓库 docs/USER-GUIDE.md 查看。")

    def open_gsv(self) -> None:
        try:
            import webbrowser

            webbrowser.open(GSV_RELEASES_URL)
        except Exception:                                   # noqa: BLE001
            messagebox.showinfo(APP_TITLE, f"打开浏览器失败，请手动访问：\n{GSV_GUIDE_URL}")


def _parse_selfcheck_args(argv: list[str], flag: str) -> tuple[list[str], str]:
    rest = [item for item in argv[1:] if item != flag]
    out_path = ""
    if "--out" in rest:
        index = rest.index("--out")
        if index + 1 < len(rest):
            out_path = rest[index + 1]
            del rest[index:index + 2]
    return rest, out_path


def _emit(text: str) -> None:
    """windowed exe 下 ``sys.stdout`` 可能是 None；不能直接 print（否则弹错误框）。"""
    stream = sys.stdout
    if stream is None:
        return
    try:
        print(text, flush=True)
    except Exception:                                       # noqa: BLE001
        pass


def _write_result(lines: list[str], out_path: str) -> None:
    text = "\n".join(lines)
    if out_path:
        try:
            Path(out_path).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            _emit(f"[WARN] cannot write {out_path}: {exc}")
    _emit(text)


def run_selfcheck(argv: list[str]) -> int:
    """无 GUI 自检：校验资源包（按文件名自动区分模型包/语音包）。

    ``MashiroPetSetup.exe --selfcheck <package> [--out result.txt]``
    """
    rest, out_path = _parse_selfcheck_args(argv, "--selfcheck")
    if not rest:
        print("usage: --selfcheck <package> [--out result.txt]")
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
    """无 GUI 端到端导入自检（模拟向导按钮背后真正的安装逻辑）。

    ``MashiroPetSetup.exe --import-test <modelpkg|voicepkg> [...] [--out result.txt]``
    直接安装到本 exe 同级的 ``resources/``，用于构建回归（用户不用此参数）。
    """
    rest, out_path = _parse_selfcheck_args(argv, "--import-test")
    if not rest:
        print("usage: --import-test <package> [<package> ...] [--out result.txt]")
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
    root = tk.Tk()
    try:
        root.call("tk", "scaling", 1.2)
    except Exception:                                       # noqa: BLE001
        pass
    SetupApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        raise SystemExit(run_selfcheck(sys.argv))
    if "--import-test" in sys.argv:
        raise SystemExit(run_import_test(sys.argv))
    raise SystemExit(main())
