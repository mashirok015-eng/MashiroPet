# MashiroPet 安装与配置指南

本文覆盖**所有功能**的配置方法：环境、模型、LLM、记忆、语音（TTS/ASR）、感知与主动问候、界面。
如果只想先跑起来，按 [1]→[2]→[3]→[10] 走即可，其余功能按需开启。

---

## 0. 组件总览：哪些必需、哪些可选

| 组件 | 是否必需 | 说明 |
|---|---|---|
| Python 3.12 + `.venv` | ✅ 必需 | `setup.cmd` 自动创建 |
| Live2D 模型素材 | ✅ 必需（显示桌宠） | 版权素材，自备；无模型时进程也能起但无画面 |
| LLM API（OpenAI 兼容） | 对话/记忆/主动问候需要 | 默认 DeepSeek；填 `brain.api_key` |
| GPT-SoVITS（TTS） | 可选 | 独立进程；不配置则纯文字 |
| 麦克风 + ASR | 可选 | 默认 faster-whisper 或自备 SenseVoice |
| 模型动作/表情数据 | 模型目录内 | Cubism 2.1 的 `motions/*.mtn`、`expressions/*.exp.json` |

---

## 1. 前置检查

1. **Windows 10/11 64 位**。
2. 安装 **Python 3.12 64 位**（官网安装包，勾选 “Add python.exe to PATH”）。
   ```powershell
   python --version   # 期望 Python 3.12.x
   ```
3. 确认没有被别的 Python 抢先：`where python` 应指向你刚装的 3.12。
4. （可选）NVIDIA 显卡 + 最新驱动：可让 SenseVoice 走 Vulkan（更快），也可加速 GPT-SoVITS。
5. 磁盘：项目代码约 10 MB；模型/语音权重由你自备（常为几百 MB～几 GB）。

---

## 2. 安装依赖

```powershell
cd <MashiroPet 所在目录>
setup.cmd
```

`setup.cmd` 会：
1. 创建 `.venv`（若不存在）；
2. `pip install -r requirements.txt`（PySide6 / PyOpenGL / Pillow / numpy / zstandard / lupa / sounddevice / soundfile / requests / faster-whisper / sherpa-onnx / onnxruntime）；
3. 运行 `tools\probe_env.py`（检查依赖、lupa 的 LuaJIT、Qt）；
4. 若没有 `config.json`，从 `config.example.json` 复制一份。

手动等效命令：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe tools\probe_env.py
copy config.example.json config.json
```

> ⚠️ 所有命令都必须用 **`.venv\Scripts\python.exe`**。系统 Python / DSH 共享解释器没有装 PySide6/lupa。

---

## 3. 配置 LLM（对话 / 记忆 / 主动问候）

> **推荐用内置小工具**（key 隐藏输入、不回显、不进命令历史，自动写 `config.json` 并现场验证）：
>
> ```powershell
> .venv\Scripts\python.exe tools\set_llm.py          # 交互填写
> .venv\Scripts\python.exe tools\set_llm.py --check  # 只验证当前配置，不写文件
> ```
>
> `config.example.json` 里 `brain.api_key` 默认为空，仓库与发布包**不含任何 key**；也可以手动编辑下面的 `brain` 段。
>
> **只换 key 的快捷方式**：把 key 填进项目根目录的 `API-KEY.txt`（首次可复制 `API-KEY.example.txt`），双击 `换API.cmd`（便携版 `4-换API.cmd`）即写入 `config.json` 的 `brain.api_key`；改完**重启一次**应用生效。无需重跑首次配置向导。

编辑 `config.json` 的 `brain` 段：

```json
{
  "brain": {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "sk-你的key",
    "model": "deepseek-chat",
    "aux_model": "deepseek-chat",
    "api_mode": "chat_completions",
    "history_limit": 6,
    "action_tag_max_per_turn": 1,
    "timeout_s": 120,
    "history_action_tags": true,
    "action_fallback": false
  }
}
```

- `provider` / `base_url` / `model`：任何 OpenAI 兼容服务（DeepSeek、OpenAI、本地 vLLM 等）均可。
- `api_mode`：`chat_completions`（默认）或项目支持的其它模式，一般不用改。
- `aux_model`：辅助模型，用于**记忆抽取**和**主动问候生成**；可填和主模型同款。
- `action_fallback`：模型没返回动作标签时是否强制补一个动作。`false` = “无信号不硬塞”（默认）。
- `history_action_tags`：给历史 assistant 回复补动作标签（只进 prompt，不写库）——修复“模型模仿无标签历史”的问题。
- 人设：`persona.user_name`、`persona.llm_custom_system_prompt`（可自定义）、`persona.pov_mode` + `pov_custom_prompt`。

验证：

```powershell
.venv\Scripts\python.exe -m host.brain.selfcheck_s4 --report
```

---

## 4. 配置 Live2D 模型（桌宠显示 / 动作 / 换装）

### 4.1 目录结构

```
resources\models_patched\mashiro\
├─ casual\                     一套服装 = 一个完整模型目录
│  ├─ model.json               Cubism 2.1 模型定义
│  ├─ mashiro.moc              moc 模型
│  ├─ *.png                    纹理
│  ├─ motions\
│  │  └─ *.mtn                 动作
│  └─ expressions\
│     └─ *.exp.json            表情
└─ <其他服装>\                 要出现在换装菜单里，每套都要完整
```

- `config.json` 的 `models.models_dir` 指向**服装根目录的上一层**：
  - 默认示例：`"resources/models_patched"`（相对项目根，`run.cmd` 会先 `cd` 到项目根）；
  - 也可写绝对路径，如 `"D:/MashiroPet/resources/models_patched"`。
- `models.active_character`：子目录名（默认 `mashiro`）。
- `models.active_costume`：启动时加载的服装目录名（如 `casual`）。
- `models.model_path`：留空表示按目录加载；若用 `.zst` 归档，填 `mashiro.zst::casual/model.json`。

### 4.2 模型要求（Cubism 2.1）

- 需要 `model.json`、`.moc`、纹理、`motions`；表情可选。
- 动作/表情词表由 `resources/motion_glossary.json` 与模型实际文件共同决定；被禁用的动作（项目规范）不会出现在词表里。
- 无 `motions` 时也能显示，但没有动作/表情。

### 4.3 换装与 idle patch（可选）

- 换装菜单枚举 `models_dir/mashiro/*` 下每个目录；切换后持久化到 `config.json` 的 `models.active_costume`。
- 首次切到没缓存过的服装会做一次并集裁窗（较慢），之后走 `_data/fit_cache.json` 缓存（秒级）。
- 想给每套服装配专属 idle：把该服装的 `motions/idle01.mtn` 换成你的版本即可（不改也能正常跑）。

### 4.4 验证

```powershell
run.cmd --ui --spawn-pet
# 1) 桌宠应出现且缩放/置顶正常
# 2) 右键 → 服装 → 应列出目录名；切换后日志 _data\logs\console-*.log 无 Live2D draw failed
```

---

## 4.5 填写你的用户信息（可选，建议）

人设默认使用 BandoriPet 3.2.0 原版 `resources/characters/仓田真白/{A_仓田真白.md, soul.md}`，不带任何个人化内容。
要让模型知道「你是谁」，推荐用末尾追加的方式：

```powershell
copy resources\characters\用户信息.example.txt resources\characters\仓田真白\用户信息.md
notepad resources\characters\仓田真白\用户信息.md
```

- 模板内容参考：称呼 / 身份 / 偏好 / 相处习惯；填写后重启应用（运行中改也会 mtime 热加载）。
- 加载规则：`resources/characters/<显示名>/` 下所有 `*.md` 按文件名排序拼接为 system 第一段，
  `用户信息.md` 排在 `soul.md` 之后，属于「只在末尾追加」，不破坏原人设。
- `用户信息.md` 已在 `.gitignore` 中，不会被提交。
- 备选：`config.json` 的 `persona.user_name`（基础称呼，注入「用户是<名字>」）、
  `persona.llm_custom_system_prompt_enabled` + `persona.llm_custom_system_prompt`（最高优先级自定义指令，默认关闭）、
  `persona.pov_mode=custom` + `persona.pov_custom_prompt`（用户视角/偏好补全，默认为空）。

---

## 5. 配置 TTS（语音输出，可选）

### 5.1 安装 GPT-SoVITS

1. 按 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) 官方说明安装 v2/v2Pro（含模型权重）。
2. 准备目标角色的 **GPT 权重（.ckpt）+ SoVITS 权重（.pth）** 与一段**参考音频**（几秒～十几秒，版权自备）。
3. 让 `start-tts.cmd` 找到安装目录：编辑文件里的 `GSV_DIR`，或设置环境变量：
   ```powershell
   setx MASHIRO_GSV_DIR "D:\你的路径\GPT-SoVITS-v2pro"
   ```
   （脚本期望 `<GSV_DIR>\runtime\python.exe` 与 `<GSV_DIR>\api_v2.py`。）
4. 启动：
   ```powershell
   start-tts.cmd
   # 或让 run.cmd 自动拉起（检测 9880 未监听时）
   ```

### 5.2 配置 voices.json

```powershell
copy resources\tts\voices.example.json resources\tts\voices.json
```

编辑 `resources/tts/voices.json`：

- `default_voice`：默认音色名（对应 `voices` 里的键）。
- `voices.<name>.gpt_weights` / `sovits_weights`：GPT-SoVITS 权重路径。
- `voices.<name>.ref_audio`：参考音频路径（相对项目根或绝对路径）。
- `voices.<name>.prompt_text` / `prompt_lang`：参考音频的文本与语言。
- `api_base`：默认 `http://127.0.0.1:9880`。
- `params`：`temperature` / `speed_factor` / `text_split_method` 等；默认值可直接用。

> `resources/audio_reference/` 与 `resources/tts/voices.json` 都**不进仓库**（版权 + 本机路径）。

### 5.3 相关 config 键

```json
"tts": {
  "backend": "gsv",
  "endpoint": "http://127.0.0.1:9880",
  "voice_id": "mashiro",
  "voices_file": "resources/tts/voices.json",
  "timeout_s": 120,
  "min_chars": 4
},
"voice": {
  "enabled": true,
  "lang": "Japanese",
  "speed": 1.0,
  "playback_mode": "hybrid",
  "hybrid_prefetch_segments": 2,
  "lip_max_open": 0.55
}
```

- `voice.playback_mode`: `hybrid` = 边合成边播（默认）；`batch` = 全部合成后播。
- 不配置 TTS 也能用：9880 未监听时自动纯文字，日志会提示。

### 5.4 验证

- 启动后对她说话/聊天，应听到语音 + 口型 + 气泡时长≈语音。
- 日志 `_data\logs\run-*.log` 搜 `[speak]`。

---

## 6. 配置 ASR（语音输入 / 常听，可选）

### 6.1 默认：faster-whisper

- `config.json` 的 `asr.backend` 设为 `"faster-whisper"`（或删掉 `backend` 用默认）。
- 首次使用会联网下载 `whisper_model`（默认 `small`）；CPU int8 即可，延迟约 1–2s。
- 需要联网 + 磁盘（模型几百 MB）。

### 6.2 推荐：SenseVoice GGUF（本地、快）

1. 准备 `funasr-llamacpp` 运行时与以下文件（自备，版权/许可见各自仓库）：
   ```
   resources\asr\funasr-llamacpp\
   ├─ <可执行文件>            SenseVoice 推理程序
   ├─ sensevoice-small-q8.gguf
   └─ fsmn-vad.gguf
   ```
   具体文件名/口径见 `docs/asr-status.md`。
2. `config.json`：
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
   - `sensevoice_backend`: `cpu` 或 `vulkan`（需要 Vulkan 版程序 + 支持 GPU）。
   - `wake_word_enabled=false`：**不设唤醒词，开麦即听**（任何语音都可能触发回合，注意环境噪音）。
   - `device`：留空用系统默认输入；多麦克风时填设备号（见 6.4）。
   - 坏目录/模型缺失时会**自动回退** `faster-whisper`（日志 `[asr] fallback`）。
3. 常听与回合：
   - `asr.always_listening=true`：持续采集 + VAD 判停。
   - `asr.pause_while_replying=true`：她说话时暂停采集（避免自听）。
   - `asr.conversation_window_s`：启用唤醒词时的会话窗口（默认关闭唤醒词时不用管）。

### 6.3 KWS 唤醒词（可选）

- 需要 `sherpa-onnx`（requirements 已含）与 KWS 模型（自备，见 `docs/asr-status.md`）。
- 设置 `asr.wake_word_enabled=true` 并填 `asr.wake_words`（默认「小真白 / 真白」）。
- 默认关闭：多数用户更喜欢“开麦即听”。

### 6.4 查看麦克风设备

```powershell
.venv\Scripts\python.exe host\voice\selfcheck_s3a.py --devices
# 选好设备号后填 config.json 的 asr.device（如 1），或启动时 --device 1
```

### 6.5 验证

```powershell
.venv\Scripts\python.exe tests\test_voice_asr_s3a.py
.venv\Scripts\python.exe host\voice\selfcheck_s3a.py report
run.cmd --ui --spawn-pet --voice     # 对她说话，聊天窗应出现「你：…」
```

---

## 7. 情景感知与主动问候（S5）

无需额外依赖，纯本地规则（零 token；仅命中时调 1 次 aux LLM 生成一句）。

```json
"senses": {
  "enabled": true, "interval_s": 2, "collect_title": true,
  "send_title_to_llm": false, "app_map": "resources/senses/app_map.json",
  "bucket_minutes": 60, "state_block_max_chars": 400
},
"proactive": {
  "enabled": true,
  "quiet_hours": ["00:30", "08:00"],
  "global_cooldown_min": 30,
  "per_day_cap": 8,
  "rules_file": "resources/proactive/rules.json",
  "suppress_after_interaction_min": 3,
  "max_context_chars": 1200,
  "startup_greeting": { "enabled": true, "delay_s": 30 },
  "return_greeting":  { "enabled": true, "absence_min": 30 }
}
```

- 规则在 `resources/proactive/rules.json`（7 条：morning / water / sedentary / late_night / bedtime / startup / return）。
- `app_map`：把前台进程 exe 归类到 coding/gaming/media/work 等（`resources/senses/app_map.json`，可自行补充）。
- 静默时段内不开口；启动问候在静默时段启动则本次不触发、不补发。
- 想调整触发频率：改规则里的 `interval_min` / `when` / `daily` / `cooldown_min`。
- 观察工具：
  ```powershell
  .venv\Scripts\python.exe tools\senses_watch.py --minutes 30
  ```

---

## 8. 记忆库与关系（S4）

```json
"memory": {
  "enabled": true,
  "extract_after_turns": 5,
  "max_memories": 300,
  "session_end_idle_s": 600,
  "session_catchup_max_chars": 4000,
  "session_catchup_max_turns": 20
},
"relationship": {
  "preset": "generic",
  "affection": 0,
  "trust": 0,
  "familiarity": 0,
  "enforce_floor": false
}
```

- 记忆每 `extract_after_turns` 轮抽取一次（走 aux LLM），**有记忆时才注入**（追加到最后一条 user 消息末尾，不进 system，无记忆 0 token）。
- 记忆库入口：托盘「记忆库…」或桌宠右键「记忆库…」；支持新增/编辑/删除/置顶/导入（merge/replace）/导出/审计。
- 关系模式（2026-12-01 起默认 **generic 通用递增**）：
  - `generic`：好感/信任/熟悉度从低值开始，**每轮互动按规则/模型增量上升或回落**，不再锁死 100；`mood` 始终动态。上表 `affection/trust/familiarity=0` + `enforce_floor=false` 即此模式。
  - `lover`（可选，老行为）：三项拉到 100 并**只升不降**（下限保护）。想切回恋人就显式写：
    ```json
    "relationship": {
      "preset": "lover",
      "affection": 100,
      "trust": 100,
      "familiarity": 100,
      "enforce_floor": true
    }
    ```
    只写 `preset=lover` 而 `enforce_floor=false` 仍按通用递增处理；三项可单独改小（如 60）做灰度。
- **老配置迁移**：旧版 `config.json` 若已写入 `preset=lover` + 100 + `enforce_floor=true`，升级后它会**继续覆盖新默认**（仍锁 100）。删掉整个 `relationship` 块（回落到 generic 默认），或改成上面的 generic 块即可；旧数据库里持久化的 100 floor 会在下次启动时由通用模式自动清空，无需手工改库。
- 数据库：`data/mashiro.db`；审计：`_data/memory-audit.jsonl`；备份：`_data/backups/`。

---

## 9. 界面 / 托盘 / 快捷键

| 操作 | 效果 |
|---|---|
| 左键点击桌宠 | 随机播放一个点击动作（按命中区域） |
| 双击桌宠 | 打开聊天窗 |
| 右键桌宠 | 服装 / 窗口置顶 / 记忆库… / 打开聊天窗 / 退出 |
| Ctrl + 滚轮 | 缩放（持久化到 `config.json` 的 `pet.scale`） |
| 托盘图标 | 显示聊天窗 / 记忆库 / 设置 / 静音 / 退出 |
| 聊天窗 | Enter 发送；Shift+Enter 换行；Esc 打断当前回合 |
| `Ctrl+Shift+Space` | ASR 热键（如已启用；默认未接线） |

- `ui.bubble_ttl_ms`：气泡停留；`ui.bubble_sync_ttl_ms`：语音同步气泡；`ui.debug_turn_notes`：调试行（默认关）。
- 看板：`.venv\Scripts\python.exe tools\live_server.py --port 8788` → http://127.0.0.1:8788

---

## 10. 启动与验收清单

1. `setup.cmd` 成功、`tools\probe_env.py` 全 OK。
2. `config.json` 已填 `brain.api_key`；`models.models_dir` 下有模型。
3. `run.cmd --ui --spawn-pet --voice`：桌宠出现、托盘出现、聊天窗可输入。
4. 聊 2–3 轮：有回复、有动作/表情、气泡正常。
5. （可选）语音：`--voice` 下说话能出「你：…」；回复有语音 + 口型。
6. （可选）记忆：聊够 5 轮后托盘/右键打开记忆库，应出现条目。
7. （可选）主动问候：启动约 30s 后一句轻问候；挂机 45 分钟后喝水提醒。
8. 日志无报错：`_data\logs\run-*.log` / `console-*.log`。

---

## 11. 端口与进程

| 端口 | 用途 |
|---|---|
| 38480 | host ↔ pet（WebSocket/TCP，`config.json` → `bus.port`） |
| 9880 | GPT-SoVITS api_v2（HTTP，`tts.endpoint`） |
| 8788 | 日志看板（可选，`tools/live_server.py`） |

- 进程：`host`（Python）会拉起 `pet` 子进程；单实例守卫看 `pet.main.py`。
- 退出：托盘菜单「退出」或关闭启动窗口；异常退出日志仍在 `_data\logs\`。

---

## 12. 故障排查

| 现象 | 处理 |
|---|---|
| 启动闪退 | 用 `.venv\Scripts\python.exe` 跑 `run.cmd`；先 `tools\probe_env.py`；确认 Python 3.12 64 位 |
| 无桌宠画面 | `models.models_dir` / `active_costume` 是否正确；模型是否为 Cubism 2.1；看 `console-*.log` 的 `Live2D` 行 |
| 换装菜单为空 | `models_dir/mashiro/` 下没有子目录，或目录缺 `model.json` |
| 换装偶发闪一下 | 换装重建引擎 + 单帧重试已兜底；仍频繁时把 `console-*.log` 中 `draw failed` 行发 issue |
| 无语音 | 9880 未监听（`start-tts.cmd` 未配 GSV_DIR / 权重未就绪）；日志 `[speak]` |
| 语音但无口型 | 模型无口型参数（`PARAM_MOUTH_OPEN_Y`）；`voice.lip_max_open` 是否 0 |
| 无识别 | 麦克风设备号（`asr.device`）、权限、`selfcheck_s3a --devices`；first use 需联网下载 faster-whisper 模型 |
| 记忆不出现 | 聊够 `extract_after_turns` 轮；`brain.api_key` 可用；日志 `[memory]` |
| 主动问候不触发 | 静默时段、冷却、日上限、交互抑制都会挡；`tools/senses_watch.py` 看感知数据 |
| lupa `require("ffi")` 失败 | 重装 `lupa`（需要带 LuaJIT 的 wheel）或重建 venv；必须 64 位 Python |
| 端口占用 | `netstat -ano | findstr 38480`，结束占用进程，或改 `bus.port` |
| 中文乱码（启动窗口） | 不改 `.cmd` 里的中文（脚本本来就是 ASCII）；日志是 UTF-8 |
| 两个桌宠 | 关闭一个；`run.cmd` 已有单实例守卫 |

---

## 13. 隐私与安全

- `config.json`（含 API key）与 `_data/`、`data/`、`logs/` 都已被 `.gitignore` 排除，**不要提交**。
- 感知只读取前台窗口/进程名与本地日志（`send_title_to_llm=false` 时标题不外发）；记忆和 LLM 请求走你配置的 API。
- 语音合成/识别若使用云端模型，请自行确认隐私与合规。

---

## 14. 备份 / 迁移 / 卸载

- 备份：复制 `config.json`、`data/mashiro.db`、`resources/models_patched/`、`resources/tts/voices.json`、`resources/audio_reference/`。
- 迁移：在新机器安装 Python → 复制本目录 → `setup.cmd` → 恢复上述配置/数据 → 按需启动 TTS/ASR。
- 卸载：关闭进程 → 删除项目目录（`.venv`、`_data` 都在目录内）；GPT-SoVITS 独立安装需单独删除。

---

## 15. 打包与分发（模型包 / 语音包）

> **普通用户**：直接用 GitHub Release 的模型包/语音包 + **[`USER-GUIDE.md`](USER-GUIDE.md)** 的导入步骤，
> 不需要看本节。本节是打包者/维护者用的构建与校验命令。

> 素材不随仓库分发，但可以打成**带清单和 sha256 校验**的包在机器之间搬运。
> 完整设计/校验口径/待拍板事项见 [`design-packaging.md`](design-packaging.md)。

### 15.1 模型包

```powershell
# 1) 构建：源目录 = <models_dir>/<character>/（每套服装含 model.json / *.model3.json）
.venv\Scripts\python.exe tools\pack.py model build --src resources\models_patched\mashiro `
    --format both --out dist
#   → dist\mashiro-models-1.0.0.modelpkg.zip  （可解压检查）
#   → dist\mashiro-models-1.0.0.modelpkg.zst  （运行时格式，推荐分发）
#   → dist\mashiro-models-1.0.0.manifest.json （清单，便于人工核对）

# 2) 校验（结构 + 哈希 + 模型引用深检）
.venv\Scripts\python.exe tools\pack.py model verify dist\mashiro-models-1.0.0.modelpkg.zip

# 3) 安装到本机 models_dir
.venv\Scripts\python.exe tools\pack.py model install dist\mashiro-models-1.0.0.modelpkg.zip `
    --dest resources\models_patched
#   ZIP → resources\models_patched\<character>\<costume>\...
#   ZST → resources\models_patched\<character>.zst（目录存在时目录优先；安装 .zst 前先删目录）
```

- junction / symlink 服装会被拒绝打包（README 说的 junction 债必须换成真实目录）。
- `--only casual winter` 只打指定服装；`--source-date-epoch <秒>` 可复现同字节包。
- 覆盖已有安装需 `--force`（先 staging 自检再换名；旧目录可 `--keep-old` 保留）。
- 安装记录：`<models_dir>\.mashiropet\<character>.json`（运行时忽略）。

### 15.2 语音包

```powershell
# 1) 构建：从 voices.json 的一个音色（默认 default_voice）
.venv\Scripts\python.exe tools\pack.py voice build --voice-id mashiro --out dist
#   要连 GPT/SoVITS 权重一起打包（几百 MB、版权自备）才加 --include-weights

# 2) 校验
.venv\Scripts\python.exe tools\pack.py voice verify dist\mashiro-voice-1.0.0.voicepkg.zip

# 3) 安装：音频 → resources\audio_reference\<voice_id>\；合并 voices.json（写前备份 _data\backups\）
.venv\Scripts\python.exe tools\pack.py voice install dist\mashiro-voice-1.0.0.voicepkg.zip --set-default

# 4) 自检已安装音色
.venv\Scripts\python.exe tools\pack.py voice audit --voice-id mashiro
```

- 默认不打包 GPT/SoVITS 权重（清单里 `gpt_weights/sovits_weights=null`），安装后把权重放好并填回
  `voices.json` 即可（或构建时 `--include-weights`）。
- 已有同 id 音色且内容不同时默认拒绝，`--force` 才覆盖（避免静默改掉你调好的 prompt/params）。
- 写进 `voices.json` 的路径是**相对项目根**的，换机器不用改绝对路径。

### 15.3 测试

```powershell
.venv\Scripts\python.exe -X utf8 tests\test_pack_schema.py
.venv\Scripts\python.exe -X utf8 tests\test_pack_model.py
.venv\Scripts\python.exe -X utf8 tests\test_pack_voice.py
.venv\Scripts\python.exe -X utf8 tests\test_pack_cli.py
```

### 15.4 便携版（PyInstaller onedir，已实现）

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe tools\pack.py portable check       # 构建机预检
.venv\Scripts\python.exe tools\pack.py portable spec --out packaging\MashiroPet.spec --force
.venv\Scripts\pyinstaller.exe --noconfirm --clean --distpath dist\portable packaging\MashiroPet.spec
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\stage_portable.ps1 -Version 1.0.0
```

产物：`dist\release\MashiroPet-1.0.2-win64-portable.zip`（三个 exe + 外置资源骨架 + 启动器 +
指南；模型/语音/ASR 由 Release 资源包另行导入）。用户步骤见
[`PORTABLE-GUIDE.md`](PORTABLE-GUIDE.md)；上传 GitHub Release 见
[`GITHUB-RELEASE-GUIDE.md`](GITHUB-RELEASE-GUIDE.md)。

便携版首次配置向导 `MashiroPetSetup.exe` 由 `tools/portable_setup.py` 生成，支持：
填 API key（隐藏输入 + 测试连接）、导入模型包/语音包、导入 SenseVoice 目录、环境检查。

