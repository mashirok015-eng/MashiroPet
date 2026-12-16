# MashiroPet 新手安装 / 导入指南（源码版）

> 面向：从 GitHub 下载本项目的用户。目标：**装好应用 → 导入模型包 → 导入语音包 → 配好 TTS 与 ASR → 启动桌宠**。
> 本文只针对本仓库分发的**单角色（仓田真白）**资源；命令都在仓库根目录执行。
>
> **不想装 Python / 不想敲命令？** 用便携版 exe：`MashiroPet-1.1.0-win64-portable.zip`
> 解压后双击 **`1-启动与设置.cmd`**（向导 1→5 步：API key、模型/语音包、GSV、ASR）→
> 点「✅ 启动桌宠」；以后每次双击 **`1-启动与设置.cmd`** 再点绿色按钮，要语音先双击 **`3-启动语音.cmd`**。
> 详见包内 **`使用说明.md`** / [`PORTABLE-GUIDE.md`](PORTABLE-GUIDE.md)。本文余下是源码版流程。
>
> 项目背景/免责声明见 [`../README.md`](../README.md)；完整配置项见 [`SETUP.md`](SETUP.md)。

---

## 0. 你会拿到什么

| 文件 | 作用 | 大小（v1.0.0） |
|---|---|---|
| `mashiro-models-1.0.0.modelpkg.zip` | **模型包**：仓田真白 74 套服装（Cubism 2.1；早期 v1.0.0 为 59 套） | ≈ 69 MB |
| `mashiro-models-1.0.0.modelpkg.zst` | 模型包（运行时归档，省空间；换装菜单受限，见 §3.3） | ≈ 24 MB |
| `mashiro-voice-1.0.0.voicepkg.zip` | **语音包**：GPT-SoVITS v2ProPlus 权重 + 8 条参考音频 + 参数 | ≈ 314 MB |
| `SHA256SUMS.txt` | 上述文件的校验和（防下载损坏/被改） | 1 KB |
| 本指南 | 你正在看的文件 | — |

> 应用本体就是本仓库（`setup.cmd` 一键装依赖，`run.cmd` 启动）。模型/语音/语音权重**不提交进仓库**，
> 通过上面的 release 包分发；**这些素材版权归原权利方，仅限个人同人使用，请勿二次分发**。

**最短路径（熟悉命令的人）**

```powershell
# 1) 装应用
setup.cmd
# 2) 导入模型包（zip = 目录形式，换装菜单才可用）
.venv\Scripts\python.exe tools\pack.py model verify mashiro-models-1.0.0.modelpkg.zip
.venv\Scripts\python.exe tools\pack.py model install mashiro-models-1.0.0.modelpkg.zip --dest resources\models_patched
# 3) 导入语音包
.venv\Scripts\python.exe tools\pack.py voice install mashiro-voice-1.0.0.voicepkg.zip --set-default
# 4) 填 config.json 的 brain.api_key；按 §5 配 ASR；按 §4 启动 GPT-SoVITS
run.cmd --ui --spawn-pet --voice
```

---

## 1. 前置要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 / 11（64 位） |
| Python | **3.12（64 位）**；`setup.cmd` 会在仓库内建 `.venv` |
| 磁盘 | 应用依赖 ≈ 1 GB + 模型 ≈ 93 MB + 语音权重 ≈ 313 MB |
| 显卡 | 非必须；NVIDIA 可加速 GPT-SoVITS / SenseVoice（可选） |
| LLM | 任意 OpenAI 兼容接口（默认 DeepSeek），需要自己的 API key（对话/记忆/主动问候用） |
| 语音输出 | 安装 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) v2/v2Pro（§4） |
| 语音输入 | 一个麦克风（§5；默认 SenseVoice 本地离线，或 faster-whisper） |

> 没有模型/语音/API key 也能启动应用，只是没画面/没声音/不能对话；可以之后再补。

---

## 2. 安装应用

```powershell
cd <MashiroPet 所在目录>
setup.cmd
```

`setup.cmd` 会：创建 `.venv` → `pip install -r requirements.txt` → 环境探针 → 生成 `config.json`。

自检（应输出 `PASS: environment ready`）：

```powershell
.venv\Scripts\python.exe tools\probe_env.py
```

> 之后所有命令都用 **`.venv\Scripts\python.exe`**，不要用系统 Python。

---

## 3. 导入模型包（仓田真白，单角色）

### 3.1 校验下载的包

```powershell
.venv\Scripts\python.exe tools\pack.py model verify mashiro-models-1.0.0.modelpkg.zip
```

看到 `OK · 74 套服装`（早期 v1.0.0 为 `59 套服装 / 2816 个文件 / 92.7 MiB`）即正常；失败说明下载损坏，重新下载（或用 `SHA256SUMS.txt` 核对）。

### 3.2 安装（推荐 ZIP / 目录形式）

```powershell
.venv\Scripts\python.exe tools\pack.py model install mashiro-models-1.0.0.modelpkg.zip --dest resources\models_patched
```

安装结果：

```
resources\models_patched\mashiro\<74 套服装>\model.json …
resources\models_patched\.mashiropet\mashiro.json   ← 安装记录（运行时忽略）
```

### 3.3 `.zst` 与 ZIP 怎么选（重要）

| 形式 | 换装菜单（右键 → 服装） | 体积 | 适用 |
|---|---|---|---|
| **ZIP / 目录形式** | ✅ 74 套都能切 | 93 MB | **推荐**，完整功能 |
| `.zst` 归档 | ❌ 空（运行时枚举只扫目录） | 24 MB | 只要固定一套服装、省空间/省文件数 |

`.zst` 安装：

```powershell
.venv\Scripts\python.exe tools\pack.py model install mashiro-models-1.0.0.modelpkg.zst --dest resources\models_patched
# 注意：若同时存在目录形式，目录优先，.zst 不生效；装 .zst 前先删 resources\models_patched\mashiro\
```

### 3.4 验证

```powershell
.venv\Scripts\python.exe pet\selfcheck.py --report
# 期望：report: PASS，motion_names 35、expression_names 11
run.cmd --ui --spawn-pet     # 应出现桌宠；右键 → 服装 能看到 74 套
```

---

## 4. 配置 TTS（GPT-SoVITS 语音输出）

语音包里的权重需要在**独立安装的 GPT-SoVITS** 里加载；本项目只连它的 HTTP 服务（默认 `127.0.0.1:9880`）。

### 4.1 安装 GPT-SoVITS

1. 按官方说明安装 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) v2/v2Pro（含 `runtime\python.exe`、`api_v2.py`）。
2. 指向你的安装目录（二选一）：
   - 编辑 `start-tts.cmd` 里的 `GSV_DIR`；或
   - 设置环境变量：`setx MASHIRO_GSV_DIR "D:\你的路径\GPT-SoVITS-v2pro"`（重开终端生效）。

### 4.2 导入语音包（权重 + 参考音频 + voices.json）

```powershell
.venv\Scripts\python.exe tools\pack.py voice verify mashiro-voice-1.0.0.voicepkg.zip
.venv\Scripts\python.exe tools\pack.py voice install mashiro-voice-1.0.0.voicepkg.zip --set-default
```

安装结果：

```
resources\tts\models\mashiro\モニカ_倉田真白_v2pp.ckpt   ← GPT 权重
resources\tts\models\mashiro\モニカ_倉田真白_v2pp.pth    ← SoVITS 权重
resources\audio_reference\mashiro\*.mp3                  ← 参考音频（1 主 + 7 候选）
resources\tts\voices.json                                ← 音色注册表（自动合并；写前备份到 _data\backups\）
```

验证：

```powershell
.venv\Scripts\python.exe tools\pack.py voice audit --voice-id mashiro
# 期望：OK；若提示权重为空，说明你用的是不含权重的语音包，需要手动把 ckpt/pth 放进
# resources\tts\models\mashiro\ 并把 resources\tts\voices.json 的 gpt_weights/sovits_weights 改成相对路径
```

### 4.3 启动并验证 TTS

```powershell
start-tts.cmd
# 等日志出现 TTS api server listening on 127.0.0.1:9880（首次加载约 20–60s）
```

验证"服务 + 权重 + 参考音频真的能出声"：

```powershell
.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'.'); from host.voice.gsv import GsvClient; c=GsvClient(voice_id='mashiro'); print(c.set_weights()); print(len(c.tts('こんにちは、倉田真白です。')))"
# 期望打印 set_weights 两条 success 和一个正数字节数
```

> 9880 没起时应用会自动退化成**只发文字**，不会卡住/报错刷屏（`VOICE-POLICY` 语义）。

---

## 5. 配置 ASR（语音输入）

两种方案任选其一。**推荐 SenseVoice**：本地离线、启动快；faster-whisper 更省事但要首次联网下载模型。

### 5.1 方案 A：SenseVoice GGUF（推荐，离线）

需要的文件（放到 `resources\asr\funasr-llamacpp\`）：

```
resources\asr\funasr-llamacpp\
├─ llama-funasr-sensevoice.exe     ← 推理程序（CPU 版即可；有 NVIDIA 可选 Vulkan/CUDA 版）
├─ sensevoice-small-q8.gguf        ← 语音识别模型（约 254 MB）
├─ fsmn-vad.gguf                   ← VAD 判停（约 1.7 MB）
└─ （可选）cublas64_13.dll / cublasLt64_13.dll（CUDA 加速时需要）
```

获取方式：见 [`asr-status.md`](asr-status.md)（funasr-llamacpp 的 release / ModelScope 模型页；文件较大，仓库不分发）。
把整个 `funasr-llamacpp` 文件夹放好即可，**不需要 Python 依赖**。

`config.json` 的 `asr` 段（默认已接近此值，确认即可）：

```json
"asr": {
  "enabled": true,
  "always_listening": true,
  "backend": "sensevoice",
  "backend_fallback": "faster-whisper",
  "sensevoice_dir": "resources/asr/funasr-llamacpp",
  "sensevoice_model": "sensevoice-small-q8.gguf",
  "sensevoice_vad": "fsmn-vad.gguf",
  "sensevoice_backend": "cpu",
  "wake_word_enabled": false,
  "language": "zh",
  "device": ""
}
```

验证：

```powershell
.venv\Scripts\python.exe host\voice\selfcheck_s3a.py --devices    # 记下输入设备号
.venv\Scripts\python.exe host\voice\selfcheck_s3a.py report       # ASR 自检（按提示）
```

> 说明：`wake_word_enabled=false` = 开麦即听（无唤醒词）；觉得容易误触发就改 `true` 并配 KWS 模型（可选，见 SETUP §6.3）。

### 5.2 方案 B：faster-whisper（简单，首次联网下载）

```json
"asr": {
  "enabled": true,
  "always_listening": true,
  "backend": "faster-whisper",
  "whisper_model": "small",
  "whisper_device": "cpu",
  "whisper_compute": "int8",
  "language": "zh",
  "device": ""
}
```

首次使用会联网下载模型（几百 MB）；CPU 即可，延迟约 1–2 秒。

### 5.3 多麦克风

`host\voice\selfcheck_s3a.py --devices` 列出设备号后，把 `config.json` 的 `asr.device` 设成想要的编号（如 `1`）。

---

## 6. 填 API key 并启动

### 6.1 填 API key（必做；仓库/发布包不含任何 key）

对话、记忆、主动问候需要一个 OpenAI 兼容接口的 API key（默认 DeepSeek）。
`setup.cmd` 生成的 `config.json` 里 **`brain.api_key` 是空字符串**，由你自己填。

**推荐：用内置小工具（key 隐藏输入、不回显、自动写入 config.json 并现场验证）**

```powershell
.venv\Scripts\python.exe tools\set_llm.py
# 依次按提示填写 provider / base_url / model / aux_model，最后粘贴 api_key（隐藏输入）

# 只检查当前配置是否可用（不写文件）：
.venv\Scripts\python.exe tools\set_llm.py --check
```

- 空 key 时 `--check` 输出 `[FAIL] brain.api_key 为空`；填好后通过即为 `[OK]`。
- 也支持非交互：`--base-url ... --model ... --aux-model ...`（key 仍会隐藏输入）。
- 若环境里设置过 `DEEPSEEK_API_KEY` / `BANDORIPET_LLM_*`，它们**优先级高于 config.json**，工具会提示。

**手动方式**：`notepad config.json` → 把 `"api_key": ""` 改成 `"api_key": "sk-..."`。

**DeepSeek key 怎么来**：登录 <https://platform.deepseek.com> →「API keys」→ 创建 → 复制 `sk-...`（只显示一次）。
**不用 DeepSeek 也行**：任何 OpenAI 兼容服务都行（OpenAI、本地 Ollama / vLLM 等），改 `provider` / `base_url` / `model` / `api_key`；
例如本地 Ollama：`base_url: http://127.0.0.1:11434/v1`、`model: qwen2.5:7b`、`api_key: ollama`。

> 🔐 `config.json` 已加入 `.gitignore`，**不会进 git / GitHub / Release**。不要把 key 贴到 issue、截图或聊天里；
> 万一泄露：去平台删除该 key 并重建。**本仓库与发布包中不含任何 API key。**

### 6.2 config.json 其它项（一般不用改）

`config.json` 由 `setup.cmd` 自动生成，其余默认值即可跑；需要时对照下面的片段改：

```json
{
  "brain": {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "在这里填你自己的 key（或运行 tools/set_llm.py）",
    "model": "deepseek-chat",
    "aux_model": "deepseek-chat"
  },
  "models": {
    "active_character": "mashiro",
    "active_costume": "casual",
    "models_dir": "resources/models_patched"
  },
  "voice": { "enabled": true, "lang": "Japanese" },
  "tts": { "backend": "gsv", "endpoint": "http://127.0.0.1:9880", "voices_file": "resources/tts/voices.json" },
  "asr": { "enabled": true, "always_listening": true, "backend": "sensevoice" }
}
```

### 6.3 启动

```powershell
run.cmd --ui --spawn-pet --voice     # 完整形态（语音输入 + 语音输出）
run.cmd --ui --spawn-pet             # 只有文字（不听/不说）
run.cmd --no-tts                     # 不使用 TTS
run.cmd --seconds 20                 # 冒烟 20 秒自动退出
```

> `run.cmd` 启动时会检查 `brain.api_key`：为空会打印一行提示（不阻止启动，只是对话/记忆不可用）。

### 6.4 验收清单

- [ ] 桌宠出现、可拖动/缩放，右键 → 服装 有 74 套且能切换；
- [ ] 聊天窗能输入、有回复、有动作/表情、气泡正常；
- [ ] 说话后聊天窗出现「你：…」（ASR）；
- [ ] 回复有声音 + 口型（TTS；9880 在线时）；
- [ ] 已发声的回复末尾有 `▶` 重播按钮，点击或右键「重播语音」可重播（并同步口型）；
- [ ] 设置 →「语音」页可查看语音缓存条数/大小、调整保留天数（默认 7 天）或点「清除语音缓存」；
- [ ] 日志 `_data\logs\run-*.log` / `console-*.log` 无报错。

---

## 7. 故障排查

| 现象 | 处理 |
|---|---|
| `setup.cmd` 装依赖失败 | 确认 Python 3.12 64 位；网络/代理；`lupa` 必须是带 LuaJIT 的 wheel（`tools\probe_env.py` 会报） |
| 启动一闪就退 | 用 `.venv\Scripts\python.exe` 手动跑 `-m host.main --ui --spawn-pet` 看 traceback；`tools\probe_env.py` |
| 对话没反应 / 401 / `brain.api_key 为空` | 运行 `tools\set_llm.py` 填自己的 key；`tools\set_llm.py --check` 验证；确认平台余额与 `base_url` |
| 没有桌宠画面 | `models.models_dir` 是否 `resources/models_patched`；模型包是否装成**目录形式**；`pet\selfcheck.py --report` |
| 换装菜单为空 | 装的是 `.zst`（见 §3.3），改装 ZIP；或目录里没有 `model.json` |
| 没有声音 | 9880 未监听（`start-tts.cmd` 是否指向正确 `GSV_DIR`）；日志搜 `[speak]`；`voice audit` |
| 有语音无口型 | 模型没有 `PARAM_MOUTH_OPEN_Y`；或 `voice.lip_max_open=0` |
| 生硬/走音 | `resources\tts\voices.json` 的 `prompt_text` 必须与参考音频逐字一致；权重是否被覆盖成别的角色 |
| 没有识别 | 麦克风设备号 `asr.device`；Windows 隐私-麦克风权限；`selfcheck_s3a.py --devices`；SenseVoice 文件是否齐全 |
| 应用与 TTS 同时占 GPU 卡顿 | 先 `start-tts.cmd` 再启动应用；或 `start-tts.cmd` 里改 CPU（GPT-SoVITS 侧配置） |
| 双开 | 关闭已有实例（`run.cmd` 有单实例守卫） |

更多：`docs/SETUP.md` §12「故障排查」。

---

## 8. 附录 A：自己制作/更新包（打包者用）

```powershell
# 模型包（源目录 = resources\models_patched\mashiro\，74 套）
.venv\Scripts\python.exe tools\pack.py model build --src resources\models_patched\mashiro `
    --format both --id mashiro-models --version 1.0.0 --source-date-epoch 1764000000

# 语音包（从 voices.json 的 mashiro 音色；权重默认不打包，加 --include-weights 才带）
.venv\Scripts\python.exe tools\pack.py voice build --voice-id mashiro --include-weights `
    --id mashiro-voice --version 1.0.0

# 校验 / 卸载/覆盖
.venv\Scripts\python.exe tools\pack.py model verify dist\mashiro-models-1.0.0.modelpkg.zip
.venv\Scripts\python.exe tools\pack.py model install dist\... --dest resources\models_patched --force
.venv\Scripts\python.exe tools\pack.py voice install dist\... --app-root . --force
```

- `--source-date-epoch` 固定后同输入 → 同字节包（可复现）；
- 清单字段与校验口径见 [`design-packaging.md`](design-packaging.md)；
- `SHA256SUMS.txt` 用 PowerShell 核对：`Get-FileHash -Algorithm SHA256 <文件>`。

## 9. 附录 B：版权与许可

- 代码：GNU GPL-3.0（见仓库 `LICENSE` / `NOTICE.md`）；
- 角色模型/贴图/动作、GPT-SoVITS 音色权重、参考音频：版权归 Bushiroad / Craft Egg / BanG Dream! Project 等原权利方，
  **本仓库不分发、不授权**；release 里的资源包仅供个人同人使用，请勿二次分发或商用；
- GPT-SoVITS / faster-whisper / SenseVoice 等第三方组件遵循各自许可证（见 `NOTICE.md`、`resources/asr/.../SOURCE.md`）。
