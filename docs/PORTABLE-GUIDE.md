# MashiroPet 便携版使用指南（免装 Python）

> 适用：`MashiroPet-1.0.0-win64-portable.zip`（Windows 10/11 64 位）。
> 不需要装 Python、不需要命令行：解压 → 双击 `1-setup.cmd` 照着点 → 双击 `2-start.cmd`。
> 详细功能配置见 [`USER-GUIDE.md`](USER-GUIDE.md)；本页只讲便携版。

---

## 0. 解压与目录

把 `MashiroPet-1.0.0-win64-portable.zip` 解压到一个**普通目录**，例如：

```
D:\MashiroPet\
├─ MashiroPet.exe          ← 主程序（桌宠 + 聊天窗 + 托盘）
├─ MashiroPetPet.exe       ← 渲染子进程（由主程序自动拉起，不用双击）
├─ MashiroPetSetup.exe     ← 首次配置向导
├─ 1-setup.cmd             ← 第一次用：双击它
├─ 2-start.cmd             ← 以后每次启动：双击它
├─ 3-start-tts.cmd         ← 需要语音输出时先双击它（可选）
├─ 使用说明.txt
├─ INSTALL-GUIDE.md / USER-GUIDE.md
├─ resources\              ← 资源（初始为空壳，用向导导入模型/语音/ASR）
├─ config.example.json
└─ _internal\              ← 程序依赖，勿动
```

> 建议路径**不含空格/中文更稳**（`D:\MashiroPet` 这种最省事）；不要放在 `Program Files`（无写权限）。

---

## 1. 首次配置（双击 `1-setup.cmd`）

会打开 **MashiroPet 首次配置** 窗口，按顺序做三件事：

### 1.1 填 API key（必做）

1. 打开 <https://platform.deepseek.com> 注册/登录 →「API keys」→「创建 API key」→ 复制 `sk-...`（只显示一次）；
2. 在向导里粘贴到 **API Key**（输入框隐藏，不会显示在屏幕/日志）；
3. Base URL 默认 `https://api.deepseek.com/v1`，模型默认 `deepseek-chat`，不用改；
4. 点 **保存配置** → 再点 **测试连接**，出现“连接成功”即可。

> 不用 DeepSeek 也行：任何 OpenAI 兼容服务都能填（OpenAI / 本地 Ollama 等）。
> 本地 Ollama 例子：Base URL `http://127.0.0.1:11434/v1`，模型 `qwen2.5:7b`，key 随便填 `ollama`。

### 1.2 导入模型包（必做）

下载 `mashiro-models-1.0.0.modelpkg.zip`（GitHub Release 里）→ 向导点 **导入模型包(.zip)…** → 选中它。
成功后状态区显示「模型（服装数）: 59」。

### 1.3 导入语音包（想要语音就做）

下载 `mashiro-voice-1.0.0.voicepkg.zip` → 向导点 **导入语音包(.zip)…** → 选中它。
成功后显示「语音注册表: OK，权重 2 个，参考音频 8 条」。

### 1.4 导入 ASR（想要语音输入就做；二选一）

- **方案 A（推荐，离线）**：先按 §2.3 下载 SenseVoice 的 `funasr-llamacpp` 文件夹，然后在向导点
  **导入 SenseVoice 目录…** → 选中该文件夹。
- **方案 B（省事，联网）**：不导入 ASR；打开 `config.json` 把 `"asr": {"backend": "faster-whisper"}`
  改好即可（首次使用自动联网下载模型）。向导不做这个开关，改文件或看 USER-GUIDE §5.2。

### 1.5 检查

状态区全绿（API key 已配置 / 模型 59 / 语音 OK / ASR OK）就可以关掉向导。

---

## 2. 语音相关准备（可选）

### 2.1 下载 GPT-SoVITS（语音输出后端）

1. 打开 <https://github.com/RVC-Boss/GPT-SoVITS/releases>，下载 **v2Pro / v2ProPlus 整合包**（Windows 版，体积较大）；
2. 解压到例如 `D:\GSV\GPT-SoVITS-v2pro`，确认里面有 `runtime\python.exe` 和 `api_v2.py`；
3. 如果你的路径不是默认的 `D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50`：
   - 用记事本打开 `3-start-tts.cmd`，把 `set "GSV_DIR=..."` 改成你的路径；或
   - 设置环境变量：`setx MASHIRO_GSV_DIR "D:\你的路径\GPT-SoVITS-v2pro"`（重开窗口生效）。

### 2.2 启动语音服务

双击 `3-start-tts.cmd`，等它出现 `TTS api server listening on 127.0.0.1:9880`（首次 20–60 秒）。
**这个窗口要一直开着**；关掉就只剩文字。

> 语音包里的权重已经在 `resources\tts\models\mashiro\`，参考音频在 `resources\audio_reference\mashiro\`，
> 启动应用后会自动加载；不需要你手动配置 GPT-SoVITS 的模型。

### 2.3 下载 SenseVoice（离线语音识别，可选）

- 打开 <https://github.com/modelscope/FunASR> 或 funasr-llamacpp 的 Release 页（见仓库 `docs/asr-status.md`）；
- 需要 3 个文件（放在同一个文件夹里）：
  - `llama-funasr-sensevoice.exe`（CPU 版即可）
  - `sensevoice-small-q8.gguf`
  - `fsmn-vad.gguf`
- 用向导 **导入 SenseVoice 目录…** 选中该文件夹。

---

## 3. 启动应用（双击 `2-start.cmd`）

- 首次桌宠出现前会有一次约 8 秒的尺寸扫描，属正常；
- 出现托盘图标 + 桌面透明桌宠即成功；
- 语音输入/输出默认开启（`--voice`）。

| 操作 | 效果 |
|---|---|
| 左键点击桌宠 | 随机动作 |
| 拖动 / Ctrl+滚轮 | 移动 / 缩放 |
| 双击桌宠 | 打开聊天窗 |
| 右键桌宠 | 服装（59 套）/ 置顶 / 记忆库 / 聊天窗 / 退出 |
| 托盘图标右键 | 显示聊天窗 / 静音 / 退出 |
| 说话 | 聊天窗出现「你：…」（ASR；需 §1.4） |
| 退出 | 托盘或右键 → 退出 |

---

## 4. 常见问题

| 现象 | 处理 |
|---|---|
| 双击 exe 提示“已在运行” | 已有实例：托盘/桌宠右键退出后再启动 |
| 双击 exe 没反应/闪退 | 看 `_data\logs\run-*.log`；把最后几十行发给开发者 |
| 没有画面 | 向导里模型是否为 59；`resources\models_patched\mashiro\casual\model.json` 是否存在 |
| 没有声音 | `3-start-tts.cmd` 是否在跑（9880）；GSV 路径是否配对 |
| 说话没反应 | 向导 ASR 是否 OK；`config.json` 的 `asr.device` 麦克风编号；Windows 麦克风权限 |
| 对话报错/401 | 向导里重新填 key 并“测试连接”；平台余额 |
| 杀软报警 | PyInstaller 打包的未签名 exe 常见误报；可加入信任，或改用源码版 |
| 想换电脑 | 整个目录复制走即可（`_data` 是聊天/记忆数据；`config.json` 含你的 key，别外发） |

---

## 5. 版权与许可

- 程序代码：GNU GPL-3.0（见 `LICENSE` / `NOTICE.md`）；
- 模型/贴图/动作、GPT-SoVITS 音色权重、参考音频：版权归原权利方，本便携包**不内置**，
  需要你从 Release 下载后自行导入，仅限个人同人使用，请勿二次分发；
- GPT-SoVITS、SenseVoice、faster-whisper 等第三方组件遵循各自许可证。
