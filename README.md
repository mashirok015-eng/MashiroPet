# MashiroPet · 桌面 Live2D 电子伴侣

> 当前版本：**v1.3.1**（2026-12-18）

> **v1.3.1 更新**：**`3-启动语音.cmd` 与启动向导全面升级** —— 精准拦截误下 `Aratako/Irodori-TTS` 旧版 `Release v4` / 纯源码目录并给出中文引导 ·
> **免预装 Python / Git 一键全自动下载部署官方 `Irodori-TTS-Server`（v5 + CUDA/CPU）**（内置清华 Tuna / 南京大学 PyTorch 国内镜像 + 本机 Clash/v2ray 代理自动识别）·
> **`1-启动与设置.cmd` 向导升级**：第 3 步支持一键调用 7-Zip 解压 V5 语音分卷包（`.7z.001`），第 4 步支持一键安装/启动语音服务并实时轮询 `8088` 状态（旧版 GPT-SoVITS 收纳为折叠备选）· 检查更新自动迁移 `irodori-v5-paths.json`。

一个跑在 Windows 桌面上的 **Live2D 电子伴侣**：透明置顶、可拖可点、会说话、有记忆、能感知你在做什么，并主动开口。

> **二创同人项目，非商业用途，代码以 GPL-3.0 开源。**
> 角色设计 / Live2D 模型 / 贴图 / 动作 / 语音版权归 Bushiroad / Craft Egg / BanG Dream! Project 等原权利方所有，**本仓库与便携包不含任何角色模型与音频素材**，需使用者自备；公共 Release 另附**个人同人用途**的模型包/语音包（`personal-fan-use-only`），**请勿再分发、请勿商用**（见 [素材准备](#素材准备重要)、`docs/SETUP.md` 与 `NOTICE.md`）。
> 本项目与任何官方实体无关联、无授权、无背书。

> 版本历史：[docs/CHANGELOG.md](docs/CHANGELOG.md)（v1.0.0 → v1.3.1）。
> 每轮进展与下一步：[docs/PROGRESS.md](docs/PROGRESS.md)（含来源/commit/验证/后续方向）。
> 新会话交接：[docs/HANDOFF-NEXT-SESSION.md](docs/HANDOFF-NEXT-SESSION.md)（九工作流/排查/派活/GitHub 发布）。
> Live2D 下载器：[docs/LIVE2D-DOWNLOADER-GUIDE.md](docs/LIVE2D-DOWNLOADER-GUIDE.md)（74 套/路径/超时重试）。

---

## 功能一览

| 类别 | 能力 |
|---|---|
| 桌面宠物 | 透明 + 置顶窗口、拖拽移动、滚轮缩放、点击触发动作为/表情、双击打开聊天窗、右键菜单、托盘 |
| 服装 | 74 套服装右键切换、持久化、换装保持缩放/置顶、换装稳定（重建 Lua 引擎状态 + 单帧重试）、首次换装缓存加速 |
| 对话 | LLM 对话（OpenAI 兼容接口，默认 DeepSeek）、流式输出到气泡/聊天窗、动作标签解析、情绪→动作/表情映射、历史补标签 |
| 记忆库 v2 | 长期记忆抽取与注入、关系（好感/信任/熟悉度/心情）、可编辑记忆窗（新增/编辑/删除/置顶/导入导出/审计）、注入预览 |
| 语音·说 | TTS 合成（默认 Irodori v5 整段合成 + 13 情绪语气映射，可切 Irodori v4 / GPT-SoVITS）、`data/tts_cache/` 磁盘缓存（默认 7 天清理）与聊天框 `▶` 重播、口型同步、连续播放、打断、静音 |
| 语音·听 | 常听 ASR（SenseVoice CPU 默认 / faster-whisper 回退）、VAD 判停、可选 KWS 唤醒词、用户话术上屏、回合期间暂停采集 |
| 感知 / 主动 | 前台窗口/进程/空闲感知、情景段落、主动问候规则（morning / water / sedentary / late_night / bedtime / startup / return）、本地零 token 判定 |
| 界面 | 聊天窗（含语音重播）、记忆库窗、设置窗（全页 + 浅色/深色/跟随系统主题）、双端配对窗、日志看板（live_server） |
| 更新 | 聊天窗「检查更新」：GitHub Release 查询 → SHA256 校验 → 解压新目录 → 旧数据迁移（不含旧模型包）→ 迁移报告 |
| 工程 | host + pet 双进程、单实例守卫、跨进程契约 v3、完整测试与自检脚本、日志落盘 |

---

## 架构（一句话）

```
┌──────────── host 进程 ─────────────┐        ┌──────────── pet 进程 ────────────┐
│ 总线 · LLM 编排 · 记忆 · 语音 ASR/TTS │  WS/TCP │ Qt 透明窗 · Live2D 渲染 · 气泡 · 托盘 │
│ 感知 · 主动问候 · 聊天/记忆库窗口      │ 38480  │ 动作执行器 · 口型 · 点击/拖拽          │
└────────────────────────────────────┘◄──────►└──────────────────────────────────┘
        契约：shared/contracts.py（PROTOCOL_VERSION 3，改契约要同步 docs/contracts.md）
```

- `host` 拉起 `pet`：`run.cmd` → `python -m host.main --ui --spawn-pet`。
- 两个进程只通过 `shared/contracts.py` 定义的消息通信；端口默认 `127.0.0.1:38480`。
- 详细设计见 `docs/ARCHITECTURE.md`、`docs/contracts.md`、`docs/HANDOFF.md`。

---

## 环境要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11（64 位） |
| Python | **3.12**（64 位）；必须用项目 venv（`setup.cmd` 会创建） |
| 显卡 | 非必须。Live2D 用 OpenGL 渲染；NVIDIA GPU 可加速 SenseVoice Vulkan（可选） |
| LLM | 任意 OpenAI 兼容接口（默认 DeepSeek），需要自己的 API key |
| TTS（可选） | 默认自备 Irodori-TTS v5（OpenAI 兼容，`127.0.0.1:8088`）；也可切换 Irodori v4（9881）或独立安装 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) v2/v2Pro（9880）提供 HTTP 合成 |
| ASR（可选） | 默认 faster-whisper（首次联网自动下载模型）；推荐 SenseVoice GGUF（需自备模型文件） |

> 即使什么都不配置，`run.cmd --ui --spawn-pet` 也能启动；只是没有模型/对话/语音。

---

## 快速开始

> **从 GitHub 下载的用户**：有两种用法
> 1. **便携版（推荐，免装 Python / Git，全程图形向导 + 一键脚本）**：
>    - **① 下载文件**：下载本版 `MashiroPet-1.3.1-win64-portable.zip` 与 `mashiro-models-1.1.0.modelpkg.zip`；若需要真白语音，再下载 `mashiro-irodori-v5-1.0.0.7z.001`、`.002`、`.003` 三个分卷放在同一文件夹（**⚠ 切勿去下载 `Aratako/Irodori-TTS` 的 `Release v4` 旧版源码包，架构不兼容**）。
>    - **② 首次配置（双击 `1-启动与设置.cmd`）**：
>      1. **第 1 步**：填入你的 LLM API Key（如 DeepSeek `sk-...`）→ 点「保存并测试」；
>      2. **第 2 步**：点「选择模型包并导入…」选 `mashiro-models-1.1.0.modelpkg.zip`（74 套服装）；
>      3. **第 3 步（语音模型，可选）**：点「解压导入 V5 分卷包 (.7z.001)…」选中 `.7z.001`（自动调用 7-Zip 解压到 `resources\tts\irodori-v5\`），或选择已解压的模型目录；
>      4. **第 4 步（语音服务端，可选）**：点 **「🚀 一键安装 / 启动语音服务 (3-启动语音.cmd)」** → 在弹出的黑框里**按一次回车**，脚本会自动从国内镜像下载便携版 `uv` 与 `MinGit`、拉取官方 `Aratako/Irodori-TTS-Server` (v5) 并安装 CUDA (`cu128`) 或 CPU 环境（PyTorch 2.8 GB 大包走南大/清华国内镜像直连免耗代理流量；拉取 GitHub 15 MB 源码自动识别本机 `7890`/`7897`/`10808`/`10809` 代理或尝试加速镜像），装完自动配对真白模型并拉起 `http://127.0.0.1:8088`；
>      5. **第 5 步（语音输入，可选）**：按需下载 `faster-whisper` 或选「暂时不用」，最后点底部 **「✅ 启动桌宠」**。
>    - **③ 日常每次使用**：要用语音先双击 **`3-启动语音.cmd`**（保持窗口开启，等 `8088` 就绪），再双击 **`1-启动与设置.cmd`** 点底部「✅ 启动桌宠」（不开语音也可直接启动纯文字聊天；只换 Key 双击 **`4-换API.cmd`**）。聊天框每条已发声消息末尾点 **`▶`**（或右键「重播语音」）即可重播，缓存默认保留 7 天。
>    - 详见包内 **`使用说明.md`**（[`docs/PORTABLE-GUIDE.md`](docs/PORTABLE-GUIDE.md)）及 [`docs/TTS-BACKENDS.md`](docs/TTS-BACKENDS.md)。
> 2. **源码版**：按下面步骤安装，或看 **[`docs/USER-GUIDE.md`](docs/USER-GUIDE.md)**。
>
> 发布者上传流程见 [`docs/GITHUB-RELEASE-GUIDE.md`](docs/GITHUB-RELEASE-GUIDE.md)。

```powershell
# 1) 克隆或解压仓库，进入目录
cd <MashiroPet 所在目录>

# 2) 一次性安装依赖（创建 .venv、pip install、环境探针、生成 config.json）
setup.cmd

# 3) 准备素材（模型/可选 TTS 参考音频，见下文；本仓库不分发）
#    把 Live2D 模型放到 resources\models_patched\mashiro\<costume>\

# 4) 填你自己的 LLM API key（仓库/发布包不含任何 key；config.json 已 gitignore）
.venv\Scripts\python.exe tools\set_llm.py
#    交互式：key 隐藏输入、自动写入 config.json 并现场验证
#    也可手动：notepad config.json → "brain": { "api_key": "sk-..." }
#    最简（便携版同款）：把 key 填进 API-KEY.txt，再双击 换API.cmd
#    （便携版里是「4-换API.cmd」；只换 key、不重跑首次配置）

# 5) 启动
run.cmd --ui --spawn-pet --voice
```

启动后：托盘出现真白图标；右键桌宠有菜单（服装 / 窗口置顶 / 记忆库… / 打开聊天窗 / 退出）。
日志在 `_data\logs\run-*.log`（host）与 `_data\logs\console-*.log`（pet stderr）。

---

## 配置说明

完整键说明与逐功能配置见 **[`docs/SETUP.md`](docs/SETUP.md)**。常用分区：

| 配置段 | 作用 | 关键键 |
|---|---|---|
| `app` | 语言、单实例、日志等级 | `language`、`single_instance` |
| `ui` | 气泡/聊天窗/托盘/主题 | `bubble_ttl_ms`、`bubble_sync_ttl_ms`、`debug_turn_notes` |
| `pet` | 桌宠窗口 | `scale`、`fps`、`always_on_top`、`click_through`、`fit_to_model`、`idle_expression`、`window_x/y` |
| `models` | 模型与服装 | `active_character`、`active_costume`、`models_dir`、`characters_dir` |
| `persona` | 人设与 POV | `user_name`、`llm_custom_system_prompt`、`pov_mode` |
| `brain` | LLM | `provider`、`base_url`、`api_key`、`model`、`aux_model`、`history_limit`、`action_fallback` |
| `emotion` | 整窗动效 | `window_fx_enabled` |
| `voice` | TTS 播放/口型 | `enabled`、`lang`、`speed`、`lip_max_open`、`playback_mode` |
| `asr` | 听 | `enabled`、`always_listening`、`backend`（sensevoice / faster-whisper）、`wake_word_enabled`、`device` |
| `tts` | 合成服务 | `backend`、`endpoint`、`voice_id`、`voices_file` |
| `senses` | 情景感知 | `enabled`、`interval_s`、`app_map`、`bucket_minutes` |
| `proactive` | 主动问候 | `enabled`、`quiet_hours`、`global_cooldown_min`、`per_day_cap`、`rules_file`、`startup_greeting`、`return_greeting` |
| `memory` | 记忆 | `enabled`、`extract_after_turns`、`max_memories` |
| `relationship` | 关系基线 | `preset`、`affection/trust/familiarity`、`enforce_floor` |
| `bus` | 进程间通信 | `host`、`port`、`token` |

> `config.json` 已加入 `.gitignore`：它含 API key 与本机绝对路径，**不要提交**。
> 仓库随附 `config.example.json`；键缺省时会回退到 `shared/config.py` 的 DEFAULTS。

### 功能 → 依赖对照

| 功能 | 必须准备 |
|---|---|
| 显示桌宠/动作/表情/口型 | Live2D 模型目录（Cubism 2.1：`model.json` + `moc` + 纹理 + `motions/*.mtn` + `expressions/*.exp.json`） |
| 对话 | `brain.api_key`（+ `brain.base_url/model`） |
| 记忆库 | 无额外依赖；记忆抽取走 `brain.aux_model` |
| 主动问候/情景感知 | 无额外依赖（纯本地）；主动开口时调 1 次 aux LLM |
| 语音输出 | 默认 Irodori-TTS v5 服务（`irodori-v5`，8088，自备或按 Release 分卷指引下载，见 [docs/TTS-BACKENDS.md](docs/TTS-BACKENDS.md)）；可选 GPT-SoVITS（9880）需要 `api_v2` + `resources/tts/voices.json`（权重/参考音频） |
| 语音输入 | 麦克风；默认 faster-whisper（联网下载）或自备 SenseVoice GGUF |
| 换装 74 套 | 每套一套完整模型目录（见 SETUP） |

> **TTS 默认后端为 `irodori-v5`（Irodori-TTS v5，默认 `http://127.0.0.1:8088`）**。可在设置窗「语音」页的「TTS 引擎」切换为 `irodori`（v4，9881）或 `gsv`（GPT-SoVITS，9880），并用「测试连接」探活；切换后需重启。自备 Irodori v5 服务与模型下载方式见 [docs/TTS-BACKENDS.md](docs/TTS-BACKENDS.md)（模型很大，走 Release/大文件，不进 git）。

---

## 检查更新（v1.1.0+）

聊天窗右上角 **「检查更新」** 是**显式**入口（不后台轮询）：

1. 查 GitHub 最新 Release；无新版会直接提示当前版本；
2. 有新版 → 显示版本号/更新说明 → 确认后下载便携 zip；
3. 下载后按 `SHA256SUMS.txt` 校验，再解压到**旧目录旁边的新目录**
   （`MashiroPet-<版本>-win64-portable/`，旧目录保留可回滚）；
4. 自动迁移旧数据：`config.json`、`API-KEY.txt`、`irodori-v5-paths.json`、`data/`（聊天/关系库/TTS 缓存）、
   `_data/`（日志/缓存，排除 update staging）、语音包（`voices.json`/`models`/`audio_reference`）、
   ASR（SenseVoice / faster-whisper / silero-vad）、`asr-enabled.txt`、`gsv-dir.txt`；
5. **不迁移** `resources/models_patched/`：旧版少素材的模型包不带走，新版模型包请按第 3 步重新导入；
6. 每一步写 `_data/update/update-<ts>.json`（下载量、SHA256、解压、逐项迁移、错误）；
   失败保留 staging 和报告，旧目录不改动；
7. 完成后可一键“退出旧版并启动新版”（等旧进程退出后再启动，避免单实例互斥）。

> 需要能访问 GitHub；若网络/代理拦截，失败原因会写进 `_data/update/update-*.json`。

## 素材准备（重要）

本仓库与便携包 **不含** 模型、贴图、动作、语音、参考音频；人设文件使用 BandoriPet 3.2.0 原版（见下节「填写你的用户信息」）。公共 Release 另附**个人同人用途**的模型包/语音包（`personal-fan-use-only`，请勿再分发/商用）；其余素材需自己准备（版权原因，请仅用于个人同人用途）：

```
resources/
├─ models_patched/
│  └─ mashiro/
│     ├─ casual/                 ── 一套服装 = 完整 Cubism 2.1 模型目录
│     │   ├─ model.json
│     │   ├─ mashiro.moc
│     │   ├─ *.png              (纹理)
│     │   ├─ motions/*.mtn
│     │   └─ expressions/*.exp.json
│     └─ <其他服装>/
├─ audio_reference/              ── TTS 参考音频（wav/mp3，自备）
└─ tts/
    └─ voices.json               ── 由 voices.example.json 复制并填写路径
```

- 换装功能会枚举 `resources\models_patched\mashiro\` 下的每个子目录，所以**要换装的服装都要放完整目录**。
- 若希望待机动作（idle01）与服装匹配，可自行 patch 每套的 `motions/idle01.mtn`（非必须；不 patch 也能运行）。
- 可选：把 `resources/audio_reference` 的参考音频换成自己的（`voices.json` 的 `ref_audio` / `ref_audio_candidates` 指向它）。

---

## 填写你的用户信息（可选，建议）

本仓库的人设使用 **BandoriPet 3.2.0 原版**的 `resources/characters/仓田真白/{A_仓田真白.md, soul.md}`（不做任何个人化）。
想让真白认识「你」，请用「末尾追加」的方式补充自己的信息：

```powershell
# 1) 复制模板到角色目录
copy resources\characters\用户信息.example.txt resources\characters\仓田真白\用户信息.md
# 2) 用记事本填你自己的称呼/身份/偏好/相处习惯
notepad resources\characters\仓田真白\用户信息.md
# 3) 重启（或直接对话，人设热加载会自动生效）
```

- 应用会把该目录下所有 `*.md` 按文件名排序拼接成人设（`A_…` → `soul.md` → `用户信息.md`），**只追加、不改原人设**。
- `用户信息.md` 已加入 `.gitignore`，不会被提交。
- 也可在 `config.json` 里改 `persona.user_name`（基础称呼）或填写可选的 `persona.llm_custom_system_prompt` / `persona.pov_custom_prompt`（默认关闭/为空，填好后再启用）。

## 目录与文件说明

| 路径 | 说明 |
|---|---|
| `host/` | host 进程：`main.py` 入口、`integrate.py` 集成层、`brain/`（LLM/动作/情绪/人设）、`memory/`（DB/抽取/关系）、`voice/`（ASR/TTS/口型）、`senses/`（感知）、`proactive/`（主动问候）、`ui/`（托盘/聊天/记忆/设置窗） |
| `pet/` | pet 进程：`main.py` 入口、`window.py`（透明置顶窗口/裁窗/缩放）、`bridge.py`（总线桥）、`act.py`（动作执行器）、`render/`（Live2D 渲染与窗口基类）、`third_party/live2d-v2-lua/`（纯 LuaJIT 的 Live2D 运行时，LGPL-3.0） |
| `shared/` | 跨进程共享：`contracts.py`（契约 v3）、`bus.py`（WS/TCP 总线）、`config.py`（默认配置）、`paths.py` |
| `resources/` | 人设档（`characters/`）、动作词表（`motion_glossary.json`、`outfit.json`）、主动问候规则（`proactive/rules.json`）、感知进程映射（`senses/app_map.json`）、TTS 配置模板（`tts/`） |
| `tests/` | 单元/集成测试（契约、总线、渲染、动作、记忆、语音、UI…），`m0_smoke.py` 端到端冒烟 |
| `tools/` | 辅助脚本：`probe_env.py`（环境探针）、`pack.py`（模型包/语音包 build-install-verify）、`live_server.py`（日志看板）、`run_all_tests.py`（一键回归）、`asr_ab.py`（ASR 对比）、`senses_watch.py`（感知观察）、`inventory_model_assets.py`（模型清单）、`set_llm.py` |
| `schemas/` | 清单契约：`model-package.schema.json` / `voice-package.schema.json`（打包工具校验用） |
| `docs/` | 架构/契约/任务/交接/验收文档；`docs/SETUP.md` 是完整配置指南 |
| `run.cmd` / `run-voice.cmd` | 启动器（`run-voice.cmd` = 带语音输入）；首次运行会从 example 生成 config.json |
| `start-tts.cmd` / `start-irodori-v5.ps1` | 自动配套统一分卷模型包与本机 Irodori 引擎并启动 Irodori-TTS v5（端口 8088；便携版里是 `3-启动语音.cmd`，旧 GPT-SoVITS 保留为 `start-tts-gsv.cmd`） |
| `setup.cmd` | 一次性安装：创建 `.venv` + 安装依赖 + 环境探针 + 生成 config.json |
| `换API.cmd` / `set-api.ps1` / `API-KEY.example.txt` | **换 LLM API Key**：把 key 填进 `API-KEY.txt`（模板复制）→ 双击 `换API.cmd` 写入 `config.json` 的 `brain.api_key`，重启生效；不重跑首次配置。便携版里是 `4-换API.cmd` |
| `requirements.txt` | Python 依赖 |
| `NOTICE.md` / `LICENSE` | 版权与许可说明 |
| `config.example.json` | 配置模板（复制为 `config.json` 使用） |
| `_data/` / `data/` / `logs/` | 运行时数据（日志、SQLite、缓存），已 gitignore |

---

## 打包与分发（模型包 / 语音包）

> **普通用户不需要构建包**：GitHub Release 已提供本仓库单角色（仓田真白）的模型包/语音包，
> 按 **[`docs/USER-GUIDE.md`](docs/USER-GUIDE.md)** 导入即可。下面命令是给打包者的。

素材不随仓库分发，但可以用 `tools/pack.py` 打成**可校验的包**在机器之间搬运
（设计见 [`docs/design-packaging.md`](docs/design-packaging.md)）：

```powershell
# 模型包：<models_dir>/mashiro/* → dist/*.modelpkg.zip|.zst
.venv\Scripts\python.exe tools\pack.py model build --src resources\models_patched\mashiro --format both
.venv\Scripts\python.exe tools\pack.py model verify  dist\mashiro-models-1.1.0.modelpkg.zip
.venv\Scripts\python.exe tools\pack.py model install dist\mashiro-models-1.1.0.modelpkg.zst --dest resources\models_patched

# 语音包（仅 GPT-SoVITS 方案使用）：voices.json 的一个音色（+ 参考音频，可选权重）→ dist/*.voicepkg.zip
.venv\Scripts\python.exe tools\pack.py voice build   --voice-id mashiro
.venv\Scripts\python.exe tools\pack.py voice verify  dist\mashiro-voice-1.0.0.voicepkg.zip
.venv\Scripts\python.exe tools\pack.py voice install dist\mashiro-voice-1.0.0.voicepkg.zip --set-default
```

- 包内含**你自备的版权素材**，只适合个人同人使用；**请勿再分发、请勿商用**；`dist/` 已 gitignore，不会提交。
- `.zst` 模型包与运行时同构，安装后 `models.models_dir` 直接识别，无需解包。
- 语音包默认不含 GPT/SoVITS 权重（`--include-weights` 才带）；安装会合并 `voices.json` 并备份到 `_data/backups/`。
- 详细命令/校验口径/待拍板事项见 [`docs/design-packaging.md`](docs/design-packaging.md)。

---

## 运行与验证

```powershell
# 启动（UI + 桌宠 + 语音；不加 --voice 则只文字）
run.cmd --ui --spawn-pet --voice
# 冒烟：跑 20 秒自动退出
run.cmd --seconds 20
# 终端聊天模式（无 Qt UI）
run.cmd --chat
# 仅文字（不启动/不使用 TTS）
run.cmd --no-tts
```

自检与测试（务必使用 `.venv\Scripts\python.exe`）：

```powershell
.venv\Scripts\python.exe tools\probe_env.py                 # 环境探针
.venv\Scripts\python.exe tools\run_all_tests.py             # 一键全量回归（串行）
.venv\Scripts\python.exe tests\m0_smoke.py --no-gui         # 端到端冒烟
.venv\Scripts\python.exe -m host.brain.selfcheck_s4 --report  # 大脑/人设自检
.venv\Scripts\python.exe host\voice\selfcheck_s3a.py --devices # 声卡设备
.venv\Scripts\python.exe tools\live_server.py --port 8788   # 浏览器看日志看板 http://127.0.0.1:8788
```

---

## 常见问题

- **启动一闪就退**：用 `setup.cmd` 创建 venv，并确认 `python --version` 是 3.12；`run.cmd` 会先做 `import PySide6, OpenGL, lupa.luajit21` 自检。
- **模型不显示 / 换装菜单为空**：检查 `config.json` 的 `models.models_dir`；目录下每套服装要有 `model.json`。
- **没有声音**：默认需要自备 Irodori v5 服务（8088，见 [docs/TTS-BACKENDS.md](docs/TTS-BACKENDS.md)）；若要改用 GSV，在设置窗「语音 → TTS 引擎」切到 `gsv`，并让 `start-tts.cmd` 指向你自己的 GPT-SoVITS 安装（`GSV_DIR` 或环境变量 `MASHIRO_GSV_DIR`，9880）。TTS 服务未就绪时会自动退化成纯文字。
- **没有识别/麦克风**：`host\voice\selfcheck_s3a.py --devices` 看设备；首次 faster-whisper 需要联网下载模型。
- **lupa 报 `require("ffi")` 失败**：说明 venv 里装的是普通 lupa 而不是带 LuaJIT 的 wheel；重跑 `setup.cmd`，或用 Python 3.12 64 位重建 venv。
- **双实例**：`run.cmd` 有单实例守卫，第二份会提示已有实例在运行。
- 更多排查：`docs/SETUP.md`「故障排查」与 `docs/HANDOFF.md`。

---

## 已知限制

- 仅支持 Windows（窗口透明/置顶/点击穿透均基于 Win32）。
- 设置窗的「缩放/置顶/语音持久化」属后续批次；当前缩放/置顶持久化走滚轮与右键菜单路径。
- 聊天窗内暂没有「记忆库…」按钮（入口在托盘与右键菜单）。
- 首次换装到未缓存过的服装需要一次较慢的并集裁窗（本机缓存后秒级）；换装缓存保存在 `_data/fit_cache.json`。
- TTS 首音有 2.7–3.3s 合成延迟（非流式）；长句会有少量句间空隙。
- 常听模式在回合播放期间暂停采集（避免自听），因此不支持语音打断。

---

## 许可与版权

- 代码：**GNU GPL-3.0**（见 [`LICENSE`](LICENSE) 与 [`NOTICE.md`](NOTICE.md)）。
- 第三方：`pet/third_party/live2d-v2-lua`（LGPL-3.0）、PySide6（LGPL）、GPT-SoVITS（MIT）、faster-whisper（MIT）、sherpa-onnx（Apache-2.0）等，详见 `NOTICE.md`。
- **仓库与便携包不含角色模型/音频**：`resources/models/`、`resources/audio_reference/` 需使用者自备。
- **公共 Release 附个人同人用途资源包**（模型包/语音包，manifest `license.name = personal-fan-use-only`），版权归原权利方，**请勿再分发、请勿商用**。
- 本项目是 BanG Dream! 同人二创，与官方无关联。

## 更多文档

> 说明：`docs/` 中部分历史文档（`progress-*/HANDOFF/directive-*` 等）记录的是开发过程，里面的 `D:\mashiro dsh` 是开发机旧路径；**安装与配置请以本 README 和 `docs/SETUP.md` 为准**。

- [`docs/USER-GUIDE.md`](docs/USER-GUIDE.md) — **GitHub 下载用户安装/导入指南（先看这个）**
- [`docs/SETUP.md`](docs/SETUP.md) — 完整安装与逐功能配置指南
- [`docs/design-packaging.md`](docs/design-packaging.md) — 打包 / 模型包 / 语音包设计（V1 工具 + V2 便携版预研）
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — 架构设计
- [`docs/contracts.md`](docs/contracts.md) — 进程间契约 v3
- [`docs/HANDOFF.md`](docs/HANDOFF.md) — 开发历史与交接
- [`docs/design-motion-expression.md`](docs/design-motion-expression.md) — 情绪→动作/表情总表
- [`docs/acceptance-*.md`](docs/) — 各功能真机验收清单
