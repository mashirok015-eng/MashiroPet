## 2026-12-18 中午 · v1.3.1 正式发版（一键部署语音服务 + 启动向导优化 + 完整使用流程同步）

- 同步更新 `README.md`、`docs/CHANGELOG.md`（`v1.3.1`）、`docs/USER-GUIDE.md`（§4 Irodori-TTS v5 一键自动部署与国内网络流程）、`docs/PORTABLE-GUIDE.md`、`docs/九维评测-现状与改进计划.md`（§11.15）、`docs/HANDOFF-NEXT-SESSION.md` 与 `dist/release/{RELEASE-NOTES,INSTALL-GUIDE}.md`。
- `host/update.py`：`检查更新` 迁移白名单补充 `irodori-v5-paths.json`，升级新版后自动保留已关联的服务端与模型路径。
- 构建 `MashiroPet-1.3.1-win64-portable.zip`，打标签 `v1.3.1`，通过 `tools/release_preflight.py --tag v1.3.1` 预检并发布 GitHub Release `v1.3.1`（语音模型分卷与 74 套模型包未变更，Release 说明提供一键下载指引与校验和）。

---

## 2026-12-17 中午 · 语音服务防误下 v4 诊断 + 免预装一键自动部署 + 启动向导优化（`1.3.1-preview1`）

- **精准拦截误拖目录与一键全自动代装服务端（`start-irodori-v5.ps1` / `start-tts.cmd`）**：
  - 精准识别用户误拖目录（上游 `Aratako/Irodori-TTS` 的旧版 `Release v4` 源码包、未创建 `.venv` 的纯源码目录、`Irodori TTS Desktop` 桌面版、或把真白模型包误拖入第 1 步），明确输出中文提示「检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server」。
  - 本机未安装服务端时支持**按一次回车全自动部署官方 `Aratako/Irodori-TTS-Server`（v5 + CUDA `cu128` / CPU）**：无需用户预先安装 Python 或 Git，脚本自动从国内镜像拉取便携版 `uv.exe`（清华 Tuna / 阿里）与便携版 `MinGit`（NPMMirror），自动安装 Python 3.12 与 PyTorch 2.8 GB CUDA 环境（优先走南京大学 + 清华国内镜像高速直连，不消耗代理流量，异常自动回退官方源），拉取 GitHub 源码时自动探测系统代理及 `7890`/`7897`/`10808`/`10809` 端口或尝试国内 GitHub 加速镜像（全程使用进程级环境变量，不改动全局 `.gitconfig`）。
  - 支持自动发现 `Downloads` / 同级目录下的 `mashiro-irodori-v5-*.7z.001` 并调用 7-Zip 一键解压到 `resources\tts\irodori-v5\`。
- **启动向导优化（`tools/portable_setup.py` / `MashiroPetSetup.exe`）**：
  - 第 3 步升级为真白 V5 语音模型包向导（支持「解压导入 V5 分卷包 (.7z.001)…」与「选择已解压的 V5 模型文件夹…」并实时显示状态）；
  - 第 4 步升级为默认 Irodori-TTS v5 专属面板（醒目提示勿下 `Release v4`、注明国内网络镜像与代理策略、提供「🚀 一键安装 / 启动语音服务」「选择已装好的服务端目录…」「重新配置 / 重装…」「🔄 检测语音服务状态」及后台状态轮询），旧版 GPT-SoVITS 9880 收纳进默认折叠的备选面板。
- **验证与预览包**：
  - `tests/test_start_irodori_v5_script.py`（7/7 PASS）、`tests/test_portable_setup.py`（20/20 PASS）、`tests/test_settings_tts_s6.py`（62/62 PASS）、`tools/release_preflight.py --docs`（OK）；重打新预览包 `dist\eval\MashiroPet-1.3.1-preview1\MashiroPet-portable`。

---

## 2026-12-16 深夜 · v1.3.0 正式发版（便携包 + Irodori v5 统一分卷包 + Release 预检）

- 更新 `README.md`、`docs/CHANGELOG.md`（`v1.3.0`）、`docs/九维评测-现状与改进计划.md`（§11.14）、`docs/HANDOFF-NEXT-SESSION.md`；整理未推送提交历史确保公开仓库无内部冗余记录。
- 构建 `MashiroPet-1.3.0-win64-portable.zip` 与统一分卷语音模型包 `mashiro-irodori-v5-1.0.0.7z.001..`（单卷 ≤2 GB，含 `mashiro_v5_lora1500`、`Semantic-DACVAE-Japanese-32dim`、`voices/mashiro.wav` + `voices.json` 及 `mashiro-irodori-v5-1.0.0.manifest.json`），打标签 `v1.3.0`，执行 `tools/release_preflight.py --tag v1.3.0` 预检并上传 GitHub Release `v1.3.0`。

---

## 2026-12-16 晚 · Irodori-TTS v5 自动配套启动脚本（`preview15`）

- **语音服务一键配套脚本**：
  - 新增 `start-irodori-v5.ps1`（纯 ASCII，兼容 PowerShell 5.1）并更新 `start-tts.cmd`（便携包内 `3-启动语音.cmd`），原 GPT-SoVITS 脚本保留为 `start-tts-gsv.cmd`。
  - 支持自动发现本机 Irodori-TTS / `Irodori-TTS-Server`（合并目录与独立安装两种布局）与统一分卷解压后的 Mashiro v5 语音模型包（`mashiro_v5_lora1500/`、`Semantic-DACVAE-Japanese-32dim/weights.pth`、`voices/`）；首次未自动扫到时支持拖拽文件夹一次记住到 `irodori-v5-paths.json`（已入 `.gitignore`），自动对齐 `config.json`（`tts.backend=irodori-v5`、`127.0.0.1:8088`）并防止 `8088` 重复双开。
  - 更新 `packaging/stage_portable.ps1`（同步分发 `start-irodori-v5.ps1`）、`.gitignore`（忽略 `irodori-v5-paths.json` 与 `resources/tts/irodori-v5/`）、`docs/PORTABLE-GUIDE.md`、`docs/TTS-BACKENDS.md`，新增 `tests/test_start_irodori_v5_script.py`（3/3 PASS）。
- **预览包 `preview15` 与旧评测包清理**：
  - 构建并组装 `dist\eval\MashiroPet-1.2.0-ui-preview15\MashiroPet-portable`（74 套服装 + `3-启动语音.cmd` / `start-irodori-v5.ps1`）；便携包内 `-DryRun` 退出 0；无弹窗冻结冒烟 `MashiroPetPet.exe --no-gui`（`exit=0`，`exit=clean`）与离屏 `MashiroPet.exe --ui`（`exit=0`，`irodori-tts-v5` 预热 1935 ms 就绪）均通过。
  - 已清理 `dist/eval/` 下旧包 `MashiroPet-1.2.0`、`preview12`、`preview13`（`preview14` 因当前正在运行中仅剩占用文件，退出后可删除）。

---

## 2026-12-16 下午（续2） · 语音缓存与聊天框重播 + 公开文档清理（`preview14`）

- **语音磁盘缓存与聊天框重播**：
  - 新增 `host/voice/cache.py`（`TtsAudioCache`、`make_cache_key`、`combine_wavs`、`inspect_wav`、`format_cache_size`），音频以 `<app_root>/data/tts_cache/<key>.wav` + `index.json` 原子落盘（仅完整合成写入，打断/异常不写）。
  - `shared/config.py` & `config.example.json` 新增 `voice.cache.enabled`（默认 `true`）与 `voice.cache.retention_days`（默认 `7`，启动及每 6 小时后台自动清理）。
  - `host/integrate.py`、`host/ui/chat.py`、`host/ui/app.py`、`host/ui/settings.py`：聊天框已发声助手消息（含主动消息）末尾新增 `▶` 按钮与右键「重播语音」，优先走本地缓存经原 player 播放（保留口型与静音开关），未命中时用原情绪重新合成；设置「语音」页新增开关、保留天数、条数/大小展示与「清除语音缓存」二次确认按钮。
  - 新增 `tests/test_voice_cache_replay.py`（26/26 PASS，`exit=0`）并注册到 `tools/run_all_tests.py`；同步 `tests/test_settings_s6.py`、`docs/TTS-BACKENDS.md`、`docs/USER-GUIDE.md`。
- **公开文档隐私清理**：清理 `CHANGELOG.md`、`HANDOFF-NEXT-SESSION.md`、`LIVE2D-74-NOTES.md`、`PROGRESS.md`、`九维评测-现状与改进计划.md` 中的私有本地包与内部测试记录（私有构建流程迁至未入库 `_data/private-notes/HANDOFF-PRIVATE.md`）。
- **预览包重打与冻结冒烟（`preview14`）**：`dist\eval\MashiroPet-1.2.0-ui-preview14\MashiroPet-portable`（`VERSION=1.2.0-ui-preview14`，74 套服装 + 配置/数据迁移）；`MashiroPetPet.exe --no-gui`（`exit=0`，`exit=clean`）与离屏 `MashiroPet.exe --ui`（`exit=0`，`irodori-tts-v5` 预热 2566ms 就绪、`[host] bye`）均正常退出；已清理临时 `_data\pyi-release` 与 `dist\portable`。

---

## 2026-12-16 下午（续） · 多维度并行收口与 S8 双端重启（优先级 B→C→E→A→D）

> 统筹：首脑协调 **11 个维度智能体**（D1–D9 + S6 UI + S8 双端）分两批（并行切片 + 串行共享汇合点）落地，未做 git commit/push、未删 `dist/release` 旧目录、未起停 8088 服务。

### 已落地改动

- **D4 / D9（TTS v5 解耦与便携包开箱可用）**：
  - `host/voice/irodori.py` + `host/voice/service_speak.py`：`IrodoriV5Client` / `IrodoriClient` 通过占位 `VoiceProfile` 彻底脱离对 `resources/tts/voices.json` 的强依赖（干净公开便携包默认 `irodori-v5` 不再报错无声）；补齐 `probe` 30s 缓存（`_probe_impl`）与打断 `RequestException → GsvAborted` 分类；`_cfg_get` 兼容嵌套 dict。
  - `docs/PORTABLE-GUIDE.md`、`docs/GITHUB-RELEASE-GUIDE.md`、`packaging/stage_portable.ps1`、`tools/portable_setup.py`、`tools/release_preflight.py`、`README.md`、`docs/TTS-BACKENDS.md`：写入未来 `<= 2 GB/卷` 分卷 Release 规范；便携包带入 `TTS-BACKENDS.md`；向导按 `tts.backend` 分流不再误报缺 GSV `voices.json`；清理 `1.1.0`/`59 套` 漂移。
- **D3（Pet 载体 P0 Bug 与测试确定性）**：
  - `pet/main.py:147`：修复未定义 `cfg` 导致 `voice.lip_max_open` 静默失效；
  - `tests/test_act_s2.py` / `test_fit_race_s2.py` / `test_click_s2.py`：固定 `rng` 与 hold 边界根除 `test_act_s2` 时序 flake，移除 `"D:/mashiro dsh/dig/models"` 硬编码；新增 `tests/test_v5_bus_e2e_d3.py` 覆盖 V5 整段下 `PetBridge` 气泡/口型/打断离线端到端。
- **D2 / D1（Prompt 预算放宽 + 人设侧车 kind）**：
  - `shared/config.py` / `config.example.json` / `host/brain/turn.py` / `host/brain/context_blocks.py`：`brain.history_token_budget` 放宽至 `8000`（`DEFAULT_WINDOW_BUDGET=4000`，修 `window_budget` 吞 `0` Bug），32k 窗口装得下时不再误标 `degraded=True`，修正 `system_prompt` 缓存键漏 `custom_enabled` 及 `system_tokens` 校准口径，同步 `resources/prompt.json` 禁括号规则。
  - `resources/characters/仓田真白/persona_citations.json` + `tools/check_persona_citations.py` + `tests/test_persona_citations_d1.py`：补齐 17 条 `1.4 kind`（`fact/tendency/example`）校验并接入自动测试；清理 `host/brain/prompt.py::strip_persona_noise` 过时 `"结巴"` 条目。
- **D5（主动消息情绪与语音语气）**：
  - `host/proactive/rules.py` / `__init__.py` / `generator.py` + `host/integrate.py::_run_proactive`：新增 `emotion_for_cue()` 兜底映射并接通 `available_expressions`，使主动开口在 V5 下具备情绪词与 `derive_delivery` 问句/感叹语气；加固 `_parse_reply` 尾部半截标签/旁白清洗；清理 `app_map.json` 与 5→7 条注释漂移。
- **D6（记忆库并发锁与审计）**：
  - `host/memory/db.py` / `extractor.py` / `relationship.py` + `tests/test_memory_audit_lock_s4m.py`：将 `RLock` 覆盖至全部 26 个写库方法；`extractor.apply` 新增与 `trim_memories` 淘汰统一落 `memory-audit.jsonl`；补齐 9 表 v1→v2 全库升级兼容测试。
- **D7 / D8（可播性工具 + 工程审计/CI）**：
  - 新增 `tools/playability_sweep.py` 与 `tests/test_playability_sweep_d7.py`（74 套 × 10 动作 `manifest`/`live` 双模式），清理 `59 套` 文案漂移。
  - 更新 `tools/run_all_tests.py` `ORDER`（72 项显式编排 + `discover_tests` 兜底新测试共 77 个 `test_*.py`）、`NOTICE.md`（补充 Irodori-TTS/SenseVoice）、`docs/contracts.md`（example/ref 同步）、新增轻量 `.github/workflows/ci.yml`。
- **S6 UI + S8 双端重启**：
  - `host/ui/{settings,chat,theme,tokens,memory,console,app}.py`：补齐设置窗 `senses` / `chat` / `about` 后 3 页；实现 `ui.theme`（`light/dark/system` + 注册表检测 + 运行时即时切换）；修复 `voice.speed` 帮助与聊天窗按钮 tooltip；同步 `acceptance-ui.md` / `design-ui-console.md` 与 `tests/test_ui_tokens.py`。
  - 新增 `host/companion/{__init__,protocol,security,audio_bpat,server}.py`、`host/ui/pairing.py`、`docs/dual-end-design.md`、`tests/test_companion_s8.py`，并在 `requirements.txt`、`shared/config.py`（默认 `companion.enabled=false`）、`host/voice/service_speak.py`（`subscribe_wav`）、`host/integrate.py` 与 `host/ui/app.py`（`open_pairing`）完成接线。

### 验证说明（已实跑全绿）

- **全量回归 79/79 PASS（耗时 196.6s，`exit=0`）**：`.\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py --md _data\handoff-regression.md`（日志 `D:\MashiroPet\_data\test-runs\20261216-141749`，报告 `_data/handoff-regression.md`）。
- **专项自检全绿**：`tools/check_persona_citations.py`（17/17 PASS）、`tools/asset_inventory.py --check`（74 套 / 3593 文件 / 116.83 MB 一致）、`tools/playability_sweep.py --mode manifest`（74/74 套、740/740 动作 PASS，`260.3ms`）、`tools/release_preflight.py --docs`（OK）。
- **预览包重打与冻结冒烟（`preview13`）**：修复 `packaging/MashiroPet.spec` `HIDDEN_COMPANION` 仅注入 `a_host`（避免 `a_setup` 报错），打出并组装 `dist\eval\MashiroPet-1.2.0-ui-preview13\MashiroPet-portable`（`VERSION=1.2.0-ui-preview13`，74 套服装 + 配置/数据/TTS 参考音清单迁移完成）。无弹窗冻结冒烟实测：`MashiroPetPet.exe --no-gui --seconds 2 --port 0`（`exit=0`，`manifest_error=-`，`exit=clean`）与离屏 `MashiroPet.exe --ui --seconds 3 --port 0`（`exit=0`，`[ui] 全局主题：dark`、`[ui] 启动完成：已就绪`、`[host] bye`）均正常退出；已清理临时 `_data\pyi-release` 与 `dist\portable`。

---
## 2026-12-07 · Live2D 74 套补齐 + 下载器指南

**commit**：`82022f8`

### 根因

Bestdori 上仓田真白有 75 个 `026_` 资源：74 套服装 + 1 个共享 `general` base。
项目此前只有 71 套；缺 `event_266_story_01`、`live_event_340_ur`、`live_event_345_sr`。
340/345 下载器日志显示 2026-12-01 `context deadline exceeded`，只落盘 21 个文件（缺 expressions/motions）。

### 修复

- 从下载器完整缓存复制 `event_266_story_01`；
- 按 Bestdori `buildData.asset` 补齐 340/345（model/physics/textures/motions/expressions），生成 `model.json`；
- `resources/models_patched/mashiro` 现 **74 套**；`load_manifest` 三套均通过（340:35/12，345:33/12，266:33/11）。
- `resources/outfit.json` 补三条显示名：
  - `event_266_story_01` → 266期 故事1
  - `live_event_340_ur` → 340期 挑战钓水球！（日文标题意译）
  - `live_event_345_sr` → 345期 让光辉绽放于天空（日文标题意译）
- 新增 **`docs/LIVE2D-DOWNLOADER-GUIDE.md`**：下载器路径、TUI 操作、输出目录、复制到项目、校验、重试/超时、打包注意。
- 打包：`dist/Live2D-Downloader-Guide-20261207.zip`（指南 + README，含下载器路径）。

### 说明

- 下载器实际路径：`D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\bestdori-live2d-downloader.exe`；
  用户截图里的 `D:\bestdori-live2d-download` 当前不存在。
- 340/345 的中文名是意译（Bestdori 接口只给日文），有官方译名可直接改 `outfit.json`。
- 当前 `dist/eval/MashiroPet-1.2.0-ui-preview5` 仍是旧 71 套；模型包/预览包需要重打才会带 74 套。

### 下一步

- 用 `tools/pack.py` 重打 74 套 modelpkg + manifest，再重打 preview 包；
- 或先按指南手工补下载。

### 来源

- Bestdori 资源树：`live2d/chara/026_*`（75 个，74 服装 + general）
- 下载器：`D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64`
- 日志：`logs/2026-12-01.log`（340/345 timeout）
- 代码/配置：`pet/modelinfo.py`、`resources/outfit.json`、`docs/LIVE2D-DOWNLOADER-GUIDE.md`

---
## 2026-12-16 下午 · 清理旧产物 + 交接文件重写

- 清理旧文件（用户要求腾空间）：释放约 **27 GB**（25.5 GB 旧构建/旧包 + 1.5 GB 剩余 pyi 临时），
  D: 剩 **61.4 GB**。详见 `docs/HANDOFF-NEXT-SESSION.md` §11。原 `D:\Irodori-TTS-5` /
  `D:\Irodori-TTS-4` 与 8088 服务均未动。
- 重写 `docs/HANDOFF-NEXT-SESSION.md`（2026-12-16 版）：九维评测各维现状（D1–D9，≈93/100 未复评）、
  九工作流状态、TTS 现状（Irodori v5 / lora1500 / 不分句 / 情绪→style_caption / 训练审阅已落地）、
  设置窗与切换工具、排查、发版、纪律、清理记录。
- 当前 git：main 领先 origin 12 commit（未 push）；8088 加载 lora1500。
- 全量回归仍待（V5 占显存，先停服务再跑）；最近全量 70/70（12-14），之后新增 3 个测试定向全绿。

---
## 2026-12-16 · 训练审阅落地 + preview12

- 依据 `_data/tts-emotion-mapping-handoff/TRAINING-REVIEW.md`：
  `style_caption_for_emotion(emotion, fallback, text)` 按台词自动加语气/语流；
  `shy`/`hurt` 去掉固定 `口ごもりがちな`（改文本判断）；`excited` 改 `嬉しそうな`；
  `sad/surprised/tired/concerned/shy` 组合按训练集常见写法校准；v5 下 `speed` 固定 1.0。
- preview12 冒烟：`TTS 后端：irodori-tts-v5` + `pet.ready`；8088 加载 lora1500。
- 测试：`test_voice_style_caption_s3b`、`test_voice_gsv_s3b` 73、`test_voice_irodori_v5_s3b`、
  `test_settings_tts_s6` 62 全绿。

---
## 2026-12-16 · preview11（情绪映射）

- PyInstaller 重建（含 `style_caption` 情绪映射）→ stage `1.2.0-ui-preview11` →
  `dist\eval\MashiroPet-1.2.0-ui-preview11`（74 套模型、config、data、voices 迁自 preview10）。
- preview11 启动冒烟：`TTS 后端：irodori-tts-v5` → `TTS 就绪` → `pet.ready`（进程已随中断结束）。
- 本轮仅做本地预览构建，公开上传包未改。

---
## 2026-12-16 · 情绪 → V5 style_caption 映射

- 新增 `host/voice/style_caption.py`：13 个 brain 情绪 → V5 训练口径日文 `style_caption`
  （happy→嬉しそうな…、calm/未知→默认「落ち着いた…」）；词汇全部来自 `USAGE_V5.md §5`。
- 管线：`host/integrate.py::_speak_or_skip` 从 `done["emotion"]["emotion"]` 取情绪 →
  `style_caption_for_emotion` → `_speak_reply(style_caption=…)` → `SpeakRequest.style_caption` →
  `IrodoriV5Client.tts(style_caption=…)`；日志 `[voice] 情绪 → style_caption：…`。
- `SpeakRequest` 新增 `style_caption` 字段（默认空）；GSV/v4 忽略；v5 后台按请求覆盖默认 caption。
- 测试：`test_voice_style_caption_s3b`（13 情绪词表校验）、`test_voice_gsv_s3b` 73 条
  （含 happy 映射/未知回落）、`test_voice_irodori_v5_s3b`（单次覆盖）；全绿。
- 注意：正在运行的 preview10 本地构建是旧构建，不含本映射；需重打 preview11 才能生效。

---
## 2026-12-15 深夜 · V5 TTS 换回 1500 步模型

- 用户决定：**lora1500 定版**。主项目 `D:\Irodori-TTS-5\models\mashiro_v5_lora1500\` 与部署
  `_data\irodori-run5\models\mashiro_v5_lora1500\` 均已就位；两处 `work\start_tts_server.ps1` 的
  `IRODORI_CHECKPOINT` 已由用户改为 1500（`USAGE_V5.md` 也已同步为 1500 定版）。
- 重启 8088 服务后 `/health` 证实：`runtime.checkpoint=...\mashiro_v5_lora1500\model.safetensors`；
  `status=ok`、`loaded=true`、`model_precision=bf16`。
- 文档中的 5000 引用改为 1500：`docs/TTS-BACKENDS.md`、`docs/CHANGELOG.md`、
  `docs/九维评测-现状与改进计划.md` §11.10、`host/voice/irodori.py` docstring、
  `tests/test_settings_tts_s6.py` 的文档断言；历史 PROGRESS 条目保留原记录。

---
## 2026-12-15 晚 · preview10 打包

- 重打 PyInstaller → `stage_portable.ps1 -Version "1.2.0-ui-preview10"`（zip 182.4 MB，7-Zip OK）。
- `dist\eval\MashiroPet-1.2.0-ui-preview10\MashiroPet-portable`：从 preview9 迁入 74 套模型、`config.json`、
  `data\`（记忆库）、`resources\tts\voices.json`；`tts.backend=irodori-v5 / 8088`。
- 冒烟（8088 在跑）：`TTS 后端：irodori-tts-v5` → `预热完成 1290 ms` → `TTS 就绪` → `pet.ready` → `exit=0`。
- 全量回归未跑（V5 占显存 5.5 GB），只跑了定向测试（全绿）；等停掉 V5 再跑全量。

---
## 2026-12-15 晚 · TTS 不分句（整段一次合成）+ 设置窗 TTS 引擎入口 + 默认 irodori-v5

**commit**：本轮 `feat(voice/ui): TTS 不分句整段合成 + 设置窗引擎选择/测试连接 + 默认 irodori-v5`

- **不分句**（`host/integrate.py::_speak_reply`）：`irodori-v5` 后端**默认整段一次合成**（不再按句切；
  避免每句各自 style_caption 导致整段情绪起伏）；`voice.split_max_chars <= 0` 也可强制不分句
  （旧 `or 30` 会把 0 当 30，已修）；GSV / irodori v4 仍按句（默认不变）。日志：`[voice] 不分句：整段一次合成`。
- **设置窗**（`host/ui/settings.py`）：新增「TTS 引擎」下拉（GPT-SoVITS·9880 / Irodori v4·9881 /
  Irodori v5·8088；切引擎自动填默认地址，手填地址保留）、`tts.endpoint` 校验、`tts.style_caption` 文本、
  **测试连接**按钮（后台线程，只 GET `/health` 或 GSV `/`，不加载模型/不起服务/不弹窗）；
  `voice.split_max_chars` 下限改 0。
- **默认值**：`shared/config.py` 与 `config.example.json` 的 `tts.backend` 默认改 `irodori-v5`、
  endpoint `http://127.0.0.1:8088`；新增 `tts.style_caption` 默认；已有用户 config 不改。
- **构造层纠偏**：`create_tts_backend` 新增 `canonical_tts_backend` / `resolve_tts_endpoint`：
  endpoint 为空或仍是**别的后端**默认端口时按后端默认地址纠正并 WARNING（不写 config）。
- **文档**：`docs/TTS-BACKENDS.md` 重写（含用户自备 Irodori v5、模型走 Release/大文件不进 git）；
  `README` TTS 段补充；`tools/portable_setup.py` 第 4 步提示默认引擎是 Irodori v5。
- **测试**：`test_voice_gsv_s3b` 72 条（新增不分句 4 条：v5 整段/边界/gsv 仍分句/长请求打断）、
  `test_settings_tts_s6` 62 项、`test_tts_endpoint_guard_s3b`；既有 voice/ui/settings 回归全绿。

---
## 2026-12-15 · 接入 Irodori-TTS v5（lora5000）

**commit**：本轮 `feat(voice): Irodori-TTS v5 后端（OpenAI 兼容接口，lora5000）`

- 原 `D:\Irodori-TTS-5` **只读不动**；新建工作副本 `_data/irodori-run5`（6.3 GB：代码 + `mashiro_v5_lora5000` +
  codec + modernbert，不带 outputs/其它 LoRA），并把副本里的 `work\start_tts_server.ps1` 根路径指向副本。
- 服务：官方 OpenAI 兼容服务端（`Irodori-TTS-Server`）→ `127.0.0.1:8088`；`/health` 显示
  checkpoint=`mashiro_v5_lora5000`；bf16，加载 40.9 s，显存约 5.5/8.1 GB（含桌面占用）。
- 新增 `IrodoriV5Client` / `IrodoriV5SpeakBackend`（`name=irodori-tts-v5`）：
  `GET /health` 探活、`POST /v1/audio/speech`（`model=irodori-tts`、`voice=mashiro`、`response_format=wav`、
  `irodori.style_caption` 默认 `落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう`，可由
  `tts.style_caption` 覆盖）。
- `create_tts_backend` 增加 `tts.backend ∈ {gsv, irodori, irodori-v5}`；`tools/switch_tts.py` 同步支持
  `irodori-v5`（默认 endpoint 8088）。当前本机配置：`tts.backend=irodori-v5`、`endpoint=http://127.0.0.1:8088`。
- 验证：`IrodoriV5Client` probe ok、1.36 s 短句；`/v1/audio/speech` 5.16 s 音频 / 3.4 s；app 启动日志
  `TTS 后端：irodori-tts-v5`、`预热完成 1399 ms`、`TTS 就绪`；离线测试
  `test_voice_irodori_v5_s3b` / `test_switch_tts` / `test_voice_irodori_s3b` / `test_voice_gsv_s3b(68)` 全绿。
- 注意：v4 的 9881 与 v5 的 8088 不要同时开；`启动TTS服务.bat` 在原目录会写缓存，所以用副本里的
  `work\start_tts_server.ps1` 或自行 `PYTHONDONTWRITEBYTECODE=1`。

---
## 2026-12-14 · 接入 Irodori-TTS v4（原生后端，可切回 GSV）

**commit**：本轮 `feat(voice): Irodori-TTS 原生后端（tts.backend=irodori）`

### 背景

用户用 Irodori-TTS 炼了 `mashiro_lora3500.safetensors`（3.06 GB，LoRA 已并入底座），要求把输出 TTS 换成它。
原工程 `D:\Irodori-TTS-4` **只读不动**，集成在 `_data/irodori-run` 工作副本里做。

### 做了什么

- **工作副本**：`_data/irodori-run`（11.3 GB 复制，原目录零改动）；新增常驻服务
  `mashiro_tts_server.py`（端口 9881）：加载一次模型，`POST /tts {text,speed}` → 48 kHz 单声道 wav，
  `GET /health`；另有 GSV 兼容端点（历史兼容，原生后端已不需要）。
- **原生后端**：`host/voice/irodori.py`
  - `IrodoriClient(GsvClient)`：只覆盖 `tts / probe / available / set_weights / set_refer_audio`，
    播放/口型/打断/探针缓存全部复用 S3b 公共管线；
  - `IrodoriSpeakBackend(GsvSpeakBackend)`：`name="irodori-tts-v4"`；
  - `create_tts_backend` 按 `tts.backend` 分发（`gsv` 默认 / `irodori`），可随时切回。
- **配置（本机）**：`tts.backend=irodori`、`tts.endpoint=http://127.0.0.1:9881`；备份
  `config.json.bak-irodori`。
- **启动器**：`_data/irodori-run/启动Irodori语音.cmd`。

### 验证

- `IrodoriClient`：probe ok（cuda）、单句 2.5 s、返回 RIFF wav；
- app 启动日志：`[voice] TTS 后端：irodori-tts-v4 endpoint=http://127.0.0.1:9881`、
  `[speak] 权重已设：irodori: 合并模型已内置音色`、`预热完成 2109 ms`、`TTS 就绪`；
- 新增 `tests/test_voice_irodori_s3b.py`（本地假 HTTP，5 项），
  `test_voice_gsv_s3b` 68 条 / `test_voice_accept_s3b` 36 项仍全绿；
- 修 `test_chat_ui_v110` 里写死的 `v1.1.0`（版本已到 1.2.0）。

### 注意

- irodori 服务必须常驻；没起时 TTS 探针会失败 → 自动降级为纯文字（不崩）。
- 8 GB 显存：模型占用约 5.4 GB，别与其他 GPU 程序同时跑（12-14 曾因此系统卡死）。
- 切回 GSV：`config.json` 改 `tts.backend=gsv`、`tts.endpoint=http://127.0.0.1:9880`。

---
## 2026-12-08 深夜 · v1.2.0 正式发布

**commit**：`5e0b9d4`（发版提交）+ 本轮文档

### 发布

- 版本：`shared/version.py` 1.2.0；tag `v1.2.0`；main/tag 均推送到 GitHub。
- 预检：`release_preflight --tag v1.2.0` **10/10 PASS**（SHA256SUMS 10/10、tag↔HEAD、便携包黑名单/onnx/根文档、
  asset license、文档口径）。
- 资产（9 个，已发布）：`MashiroPet-1.2.0-win64-portable.zip`（182.4 MB）、
  `mashiro-models-1.1.0.modelpkg.zip/.zst` + manifest、`INSTALL-GUIDE.md`、`RELEASE-NOTES.md`、
  `SHA256SUMS.txt`、`LICENSE`、`NOTICE.md`。
- Release：<https://github.com/mashirok015-eng/MashiroPet/releases/tag/v1.2.0>
- 语音包未重复上传（本版未变化），`SHA256SUMS` 保留其哈希。

### 过程记录（可复盘的坑）

- `ConvertTo-Json` 把长字符串 body 序列化成 `{"value":...}` → GitHub 422；改用 Python `json.dump` 生成 payload。
- 第一次上传在 `mashiro-models-1.1.0.modelpkg.zst` 处 `uploads.github.com` 连接超时；改为
  「先查已有资产、跳过已传、`--retry 5 --retry-all-errors`」后补齐，最终 9/9 `uploaded`。
- 发布用令牌由用户在本轮提供；**用完应 revoke**（脚本不落盘，只读环境变量）。

### 验证

- `dist/eval/MashiroPet-1.2.0` 全新解压 + 74 套冒烟：`pet.ready`（33 动作/11 表情/14 组）、`exit=0`、
  崩溃日志 918 B `exit=clean`。
- 全量 **68/68 PASS**（`_data/round17-regression-preview8.md`）。

### 下一步

- 用户人工复核 v1.2.0（换装/表情/空态/设置/长对话）。

---
## 2026-12-08 深夜 · 修启动器「填了 key 仍不能启动」+ 启动器配色对齐 + preview8

**commit**：本轮 `fix(setup): 保存 key 后立即刷新启动状态 + 启动器配色对齐`

### 根因

`tools/portable_setup.py::save_api()` 写盘后只调 `test_api()`，**没调 `refresh()`**：
底部「还差：① API Key ② 模型包」和绿色按钮仍是保存前的快照。于是用户明明「连接成功、已导入 74 套」，
按钮还是灰的。模型导入路径（`_install_pack`）是会 `refresh()` 的，所以只有 key 这一侧看起来「没生效」。

### 修复

- `save_api()` 在 `merge_config` 后立即 `self.refresh()`，再 `test_api()`（先解锁按钮，再显示连接结果）。
- `read_config()` 改用 `utf-8-sig`：兼容被记事本/PowerShell 另存后带 BOM 的 `config.json`
  （严格 utf-8 解析会抛异常回 `{}`，导致向导误报「还没填 key」；已用 BOM 文件实测）。
- 启动器配色对齐桌宠 UI（同一组 sakura 色值）：`#FEFAF7` 暖纸底、`#FFFDFC` 卡片、`#AE4E7F` 主色、
  边框 `#E5DDD7`；ttk `clam` 主题 + 微软雅黑；绿色启动按钮改主色玫瑰；日志框同步底色。
- 说明：启动器仍是 Tk，**不是 Qt 复刻**；要「和聊天窗一模一样」需要把向导迁到 Qt（见下一步）。

### 验证

- `tests/test_portable_setup.py` ALL PASS。
- 重打 **preview8**：`dist/release/MashiroPet-1.2.0-ui-preview8-win64-portable.zip`（182.4 MB，1654 文件，7-Zip OK）；
  解压到 `dist/eval/MashiroPet-1.2.0-ui-preview8`（含 74 套模型），冒烟 `pet.ready` + `exit=0`。

### 下一步（待用户拍板）

- 启动器 Qt 化：给 `MashiroPet.exe` 加 `--setup` 模式（复用 `host/ui` 的 token/主题与现有导入逻辑），
  `MashiroPetSetup.exe` 退化成几行启动壳。好处是视觉与聊天窗/控制台完全一致、不额外增大包体；
  代价是要重写向导布局（约 1 天）并回归导入/测试连接/启动三条链路。

---
## 2026-12-08 晚 · 预算 32k + 超限降级 + 表情动态化 + preview7

**commit**：本轮 `feat(brain): 32k 预算计划 + 超限降级 + 表情候选动态化`

### 派活

两个 agent 并行：`budget-32k`（预算/降级/校准）、`expr-dynamic`（表情候选）；lead 做接线（turn 传实际表情名）、
全量回归、打包。

### 变更

- **配置**：`context_window_tokens=32768`、`reserved_output_tokens=1024`、`budget_safety_tokens=512`；
  `prompt_total_budget` 默认改 **0**（由窗口封顶；显式正数仍是上限）。
- **预算计划**：`hard_limit = min(封顶, 窗口−预留−余量)`；按 system/core/current/recent/facts/old 估算并写 trace。
- **裁剪顺序**：更早历史 → 事实 → 压缩最近轮次；当前输入不裁；修正旧实现「memory 先于历史被丢」。
- **降级**：`system+核心人设` 超限 → 仅「人设+当前输入」（trace `minimal`）；
  system 本身超限 → `blocked`，**不调 LLM**。
- **校准**：`usage.prompt_tokens/估算` 的 EMA(0.2)，clamp 0.6–1.6，仅 session 内。
- **表情**：候选按 `pet.ready.expression_names` 过滤 + 家族回退（345 的 `cry03` 可达）；
  `available=None` 保持旧行为。

### 验证

- 全量 **68/68 PASS**（`_data/round16-regression-budget.md`，151.2s）。
- **preview7 打包 + 冒烟**：
  - `dist/release/MashiroPet-1.2.0-ui-preview7-win64-portable.zip`（182.4 MB，1654 文件，7-Zip 校验 OK）；
  - 解压到 `dist/eval/MashiroPet-1.2.0-ui-preview7`，复制 74 套模型后冒烟：
    `pet.ready`（33 动作/11 表情/14 组）、`[ui] 启动完成`、`exit=0`；
  - 崩溃日志 955 B `exit=clean`；用户操作日志实测写出 `app.start` / `pet.ready{costume}` / `app.exit`。

### 注意 / 遗留

- 用户本机 `config.json` 里 `prompt_total_budget` 仍是 8000，会继续封顶 8000；预览包首次运行用新默认（0/32k）。
- 应用内部版本仍 `1.1.0`（`shared/version.py`），包内 `VERSION=1.2.0-ui-preview7`；用户操作日志里
  `version` 字段因此记 1.1.0。要不要改 version.py 属于发版决策，本轮未动。
- 模型按设计不进便携 zip；eval 目录已放 74 套供测试。

### 下一步

- 真机验：长对话是否触发降级、校准是否生效；四条用户反馈复验。

---
## 2026-12-08 晚 · 四条实测反馈修复（崩溃根因 / 表情残留 / 空态截断 / 设置同步）

**commit**：本轮 `fix: 换装崩溃根因（faulthandler 跨线程 dump）+ 表情残留 + 空态截断 + 设置同步`

### 用户反馈 → 结论

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 初次启动 `vocal_limited_ssr`（SR 皮肤）闪一下后崩，自动回退原装 | 见下「崩溃根因」 | 单线程 dump + 崩溃守卫 + 回退提示 |
| 2 | 右键切 `live_event_242_ur` 后模型消失、设置窗不同步 | 同一崩溃（死在换装 Lua 重建后，画面停在隐藏态） | 遮罩 20s 硬超时 + 失败回滚 + 设置窗按实际服装同步 |
| 3 | 回复时眼睛眯成细缝 | **旧表情没清**（`source=system` 的非 idle 动作也保留了持久 `smile01`）+ **hold 抓到 finish 后的眨眼瞬态**（0.25） | 非 idle 动作先 `clear_expression`；hold 只在确认 finish 后保留 pre-finish 帧 |
| 4 | 空态「启动中…」被截断 | `QLabel` 挂 layout 时带 `AlignHCenter`，QLayout 按 sizeHint 分高度，`heightForWidth` 不生效 | 改 HBox+stretch，按实际分配高度自适应（980×700 / 760×560 均完整） |

### 崩溃根因（A/B 实证）

`faulthandler.enable(all_threads=True)` 在 LuaJIT 高频 SEH（`0xE24C4A02`）时跨线程 dump，
偶发访问违例。同一命令同一模型：`all_threads=True` **必崩**（3221225477）；
改 `all_threads=False` 后跑完 14 个动作、`exit=0`。噪声密度随模型而异
（`vocal_limited_ssr` 20 帧 183 次 vs `casual` 13 次）→ 解释「只有某些服装崩」。

### 变更

- `pet/main.py`：`all_threads=False`；换装遮罩 20s 看门狗；`_drain_pending_costume`
  （修首轮裁窗期间右键换装被静默丢弃）；崩溃日志仍是「干净退出裁回身份头」。
- `pet/bridge.py`：`_handle_action` 用 `is_idle_motion` 判断是否保留表情（非 idle 一律清）；
  `_restore_model` 在新模型加载/后处理失败时回滚旧模型+清单。
- `pet/act.py`：`_apply_expression` 切表情前 `reset_expression`、同表情 no-op；
  face-track 用 0.2 跳变阈值 + `is_motion_finished()` 确认，保留 pre-finish 帧。
- `host/integrate.py`：`_data/pet_costume_guard.json`（crash_count / last_good / crashed），
  spawn 时避开崩溃服装并回退 last-good、往聊天窗投系统消息。
- `pet/render/*`：模型加载/裁窗/Lua 阶段日志（永久有用）。
- `host/ui/chat.py`：空态提示自适应高度；`host/ui/settings.py` + `app.py`：
  `pet.ready` 实际服装同步、`pet_offline` 警告、打开设置先同步。
- 新增测试：`tests/test_costume_guard_s2.py`（10 项）、`tests/test_expression_stack_s2.py`（45 项）；
  `test_chat_ui_v110` 54 项、`test_settings_s6` 85 项、`test_settings_costume_combo` 44 项。

### 验证

- 全量 **66/66 PASS**（`_data/round12-regression-fixes.md`，193.9s）。
- 真机复跑 `vocal_limited_ssr`：`exit=0`、裁窗完成、崩溃日志 767 B `exit=clean`
  （修复前 4/4 崩溃 3221225477）。
- 表情：真 moc 引擎实测动作期眼开度 median 0.65（修前 0.488）、hold 冻结 0.65（修前 0.25）。
- 空态：`heightForWidth` 与分配高度一致（980×700 / 760×560），`fullyVisible=True`。

### 下一步

- 重建预览包后人工复验这四条；守卫可再加「连续 N 次崩溃 → 菜单置灰」。

---
## 2026-12-08 · 新增用户操作日志（user action journal）

**commit**：本轮 `feat(log): 用户操作日志（换装/设置/控制台/发消息，只记元数据）`

### 为什么

用户反馈「我点了这个就坏了」时，运行日志太细、操作审计（`_data/ops`）只记 agent 的动作，
缺一条**用户自己做了什么**的时间线。新增独立日志，反馈时与 `run-*.log` 一起提供即可对上。

### 实现

- 新增 `host/action_log.py`：`_data/user-actions/user-actions-YYYYMMDD.jsonl`，追加写 + 行级 flush、
  `RLock` 串行化、**任何失败只记 debug 绝不抛**、按文件名日期保留 **30 天**、敏感键值 → `<redacted>`、
  字符串 >200 字截断兜底；`iter_events()` 供排查。
- 埋点（只记元数据）：`app.start/exit`、`pet.ready{动作/表情/组数/服装}`、`costume.switch(_result)`、
  `settings.save{键名}`、`console.preview/stop{kind,tag}`、`chat.send{channel,chars}`、`chat.new`。
  **不记聊天正文、不记 key/token、不记窗口标题、不记路径值**。
- 新增 `docs/USER-ACTION-LOG.md`（字段/事件表/反馈时怎么给/隐私/保留期）。
- 新增 `tests/test_action_log.py`（5 项：格式与分天、30 天清理、写失败不抛、敏感键脱敏、按时间读回）。

### 验证

- 全量 **64 项 63 PASS**（`_data/round11-regression-actionlog.md`）：
  `test_voice_accept_s3b` 一次性 `exit=3221225477`（0xC0000005）崩溃，**单跑 36/36 通过**，记为原生崩溃 flake。
- 冒烟生成的 jsonl 实测 13 行：`app.start/exit`、`pet.ready`、`costume.switch(menu/settings)`、
  `console.preview/stop`、`chat.send{voice,chars:11}`、`chat.new`；`settings.save` 只含键名，
  `brain.api_key` 值实测为 `<redacted>`，全文无 key。

### 下一步

- 真机 `--ui` 点一次「设置保存（改服装）」确认落盘顺序；把 `_data/user-actions/` 纳入反馈打包。

---
## 2026-12-08 · 定位 0xE24C4A02（LuaJIT SEH 噪声）+ 崩溃日志干净退出裁剪

**commit**：本轮 `fix(pet): 崩溃日志区分真崩溃与 LuaJIT SEH 噪声`

### 现象

每次 Live2D 运行都会在 `_data/logs/pet-crash-*.log` 写入 100+ 条
`Windows fatal exception: code 0xe24c4a02`（8 秒约 200 KB），但进程正常、`pet.ready` 成功。

### 定位（实测）

- 按栈分组：103 条在 `live2d_lua_adapter_base.py:796 Draw`、23 条 `_load_model_json`、
  12 条 `_require_bundled_lua_module`、其余 `StartMotion`/`SetExpression` —— 覆盖所有 Lua API 入口。
- 普通 Python 层 `lupa` 的 `LuaError` **不会**触发 dump（已用最小脚本验证），
  说明 `0xE24C4A02` 是 **LuaJIT 用 SEH 做错误展开**、`faulthandler` 把被 lupa 接住的错误也逐条 dump。
- 关掉 faulthandler（新增 `MASHIRO_PET_FAULTHANDLER=0`）：零 dump、渲染正常、`code=0` → **确认不是崩溃**。

### 修复

- `pet/main.py`：新增 `MASHIRO_PET_FAULTHANDLER=0` 逃生开关；
- 干净退出时用 atexit 把崩溃日志**裁回身份头**（`exit=clean（无原生崩溃；faulthandler 噪声已裁剪）`），
  真崩溃（进程走不到退出）**保留完整 dump**；裁剪前先 `faulthandler.disable()` 再关句柄。
- 实测：噪声运行 194 KB → 裁剪后 **724 B**；`faulthandler=skipped` 时 689 B。

### 同时发现（仍未解）

一次 8 秒运行里 host 记录 `[pet] 子进程已退出 code=3221225477`（0xC0000005），
但该次 dump 只有 `0xe24c4a02` 块、没有 `c0000005` 栈 —— 疑发生在退出/销毁阶段且 dump 被截断，
需要下一步单独取证（例如退出阶段保留 faulthandler、或用 VEH 记录 exit-time 异常）。

### 验证

- `test_pet_bridge_s2` ALL PASS、`test_act_s2` ALL PASS。
- 三轮实跑：干净退出都裁到 <1 KB；崩溃那轮保留 194 KB（含身份头）。

### 下一步

- 继续查退出阶段 0xC0000005；P1 UI；正式包。

---
## 2026-12-08 · 74 套模型接入收尾 + preview6 冒烟（含一则误判更正）

**commit**：本轮 `fix(assets): 74 套基线更新 + 更正包内默认服装误判`

### 输入包核对（`dist/MashiroPet-74-models-20261208.zip`，142 MB）

- 内容：`mashiro-models-1.1.0.{modelpkg.zip,zst,manifest.json}` + `models/` + `outfit.json` + README + SHA256SUMS。
- `model verify`：**OK · 74 套 / 3593 文件 / 116.8 MiB**；74 套目录逐个结构审计（model.json 可解析、
  `model.moc` 魔数 `moc`、引用动作文件齐全）**0 异常**。
- 新增 3 套：`event_266_story_01`、`live_event_340_ur`、`live_event_345_sr`；3 套 idle 已按
  `tools/rewrite_idle_mtn.py` 重写（五曲线 ±2.2/±1.6/±1.0/±0.16/±0.1，210 帧）。

### 接手另一会话的越界产物

- 已提交：`82022f8`（74 套 + 下载器指南）、`bb839cb`（记录）；已打 preview6、删 preview5。
- 我做的收尾：把 71 基线更新到 74。
  - `tests/test_costume_labels.py`：71→74、12→15 套新增标签、新增 3 个 slug。
  - `tests/test_asset_inventory.py`：71→74、texture_slots 142→148。
  - 重建 `resources/models_patched/.mashiropet/mashiro.json`（3593 文件 / 122,502,705 B / 74 套）
    与 `docs/asset-inventory.json`（`tools/asset_inventory.py --check` 通过）。

### 更正一则误判（重要）

此前我写「预览包默认服装是 `live_event_242_ur`」——**错了**。便携 zip 里根本没有 `config.json`
（只有 `config.example.json`，`active_costume=casual`）；`dist/eval/<版本>/config.json` 是**首次运行后
生成的运行时状态**，记录的是用户上次手换的服装。已更正 HANDOFF §6.3、`docs/WORKFLOW-BRIEFING.md` §6、
九维 §11.5 D9，并把发版步骤改成「解压到**全新目录**再冒烟」。

### 验证

- 全量：**63/63**（`_data/round8-regression-74.md`；`test_act_s2` 一次时序 flake，单跑 ALL PASS）。
- preview6 裸包冒烟（全新解压、无模型）：pet 报 `model_load_failed` → 预期（便携包不带模型），UI 正常。
- 接入 74 套后再冒烟：`pet.ready`（casual 35 动作）、`[ui] 启动完成`、`pet` 退出 `code=0`。

### 本版新发现（未解决）

- 实时渲染每次都会写出一条 **`0xE24C4A02`** 的 faulthandler dump（约 220 KB，栈在
  `pet/render/live2d_lua_adapter_base.py:796 Draw` → `live2d_widget_base.py:536`）；`casual` 与
  `casual_winter-2023` 都复现，**与服装无关**；进程仍以 0 退出。需单独立项定位。

### 下一步

- 定位 `0xE24C4A02`（S2 渲染线）；P1 UI；正式 v1.2.0 包 + release 预检。

### 来源

- `dist/MashiroPet-74-models-20261208.zip`、`tools/pack.py model verify`、`tools/asset_inventory.py`
- `_data/smoke-preview6/MashiroPet-portable/_data/logs/{run,pet-crash}-20261208-*.log`

---
## 2026-12-07 · 修控制台动作错播（smile02 被 ingameV2 抢）+ 换装后词表不刷新

**commit**：本轮 `fix(pet/ui): 显式动作名优先 + 换装后刷新控制台词表`

### 用户报告

1. 设置里的服装切换没弄完，只有右键菜单是完整 71 套；
2. 「242 期 点亮于圣夜的咏叹调」下，控制台选 smile02 播的不是 smile02——该服装的 smile02
   是特殊动作，怀疑控制台动作名与服装包不对应。

### 根因（第 2 条，已实测复现）

- `pet/act.py::find_motion` 的**前缀匹配**把 `smile02_ingameV2` 也算成 `smile02` 的命中，
  再 `random.choice` 二选一：40 次里 **20 次 smile02、20 次 smile02_ingameV2**。
- 控制台词表只在**打开窗口**时注入；换装后不刷新 → 用户点的是上一套的动作名，
  pet 按当前模型模糊解析，进一步放大错播。

### 修复

- `pet/act.py`：`find_motion` 新增**第 0 级「精确名优先」**——显式点名 `smile02` 就只返回 `smile02`，
  不再进入前缀/随机分支。
- `host/ui/app.py`：`UiIntegration._remember_pet_assets` 覆写，基类更新快照后向 inbox 投
  `pet_assets`；`_dispatch` 在主线程重注入控制台词表（Qt 只在主线程碰）。
- `host/ui/settings.py`：服装下拉初始化打 `[settings] 服装下拉初始化：… 选项=N` info 日志（便于复核「少了几套」）；
  外部配置同步的重扫条件补 `models.models_dir`。

### 验证

- 复现脚本 `_data/probe-motion.py`：修复前 40 次 `smile02:20 / ingameV2:20`；修复后 **40/40 smile02**。
- 单测：`test_act_s2` ALL PASS（+1 条 exact 优先）、`test_console_v110` **53 项**（+3 条词表刷新）、
  `test_settings_costume_combo` 32 项。
- 全量：**63/63 PASS**（`_data/round6-regression.md`，146.9s）。

### 未复现 / 待用户

- 「设置下拉少于 71 套」在源码路径上**未能复现**：`costume_options()` 与 `list_costume_entries()`
  都是 71/71，`test_settings_costume_combo` 也全绿。需要用户提供设置页 tooltip 的
  「数据来源：…（N 套带 model.json 的目录）」或 run 日志里的
  `[settings] 服装下拉初始化：… 选项=N`，才能定位是其运行版本/配置路径问题还是别的。

### 下一步

- 预览包未重建；要实机验证需重新 stage（`dist/eval/MashiroPet-<版本>`）。

---
## 2026-12-07 · 发版流程补两步（九维现状 + dist/eval 解压）

**commit**：本轮 `docs: 发版流程补九维现状与 dist/eval 冒烟`

### 用户新要求（落成流程，不是一次性动作）

1. **每次版本更新都要写九维现状**（写在 docs 里）；
2. **每次版本更新都要解压一份包到 `dist/eval/`**。

### 改了哪里

- `docs/九维评测-现状与改进计划.md`
  - §11 顶部把「约定」升级为**维护规则**：每次版本更新必须追加条目、逐维写分数/变化/证据；
    无变化的维度写「无变化」，未复评的必须标「未复评」；缺条目视为发版未就绪。
  - 新增 **§11.5 v1.2.0（未发布，预览 5 + 2026-12-07 修复）**：九维现状表 + 本版变化 + 证据；
    自评 ≈93/100（D8 6→7，其余沿用 v1.1.0 并标「未复评」）。
- `docs/HANDOFF-NEXT-SESSION.md` §6.3：发版步骤从 8 步扩到 10 步，新增
  **第 5 步「更新九维现状 + CHANGELOG」**、**第 6 步「解压到 `dist\eval\MashiroPet-<版本>` 并冒烟」**
  （含「包内 `models.active_costume` 不得是 `live_event_242_ur`」这一实测踩坑项）。
- `docs/GITHUB-RELEASE-GUIDE.md` §1.2：同步这两步，保持两份指南不打架。

### 验证

- `tools/release_preflight.py --docs` → `docs_consistency` **PASS**，exit 0（5 份发布文档口径一致）。

### 下一步

- 下次 `stage_portable.ps1` 出包后，按新流程解压到 `dist/eval/MashiroPet-<版本>` 并冒烟。

---
## 2026-12-07 · 四条并行施工（S2 / S3a / S4 / S5）

**commit**：本轮 `fix: 四条并行——崩溃身份头/ASR 后端开关/流式丢字/救活 S5 用例`

### 派活方式

4 个 agent 在**同一工作树**并行，文件集互不相交，各自钉死禁改清单、只许跑自己的测试；
收工后由 lead 串行复核逐条测试 + 全量回归，再统一提交。没有开 worktree（`resources/models` 是 junction，worktree 会坏）。

### 改了什么

| 工作流 | 文件 | 改动 |
|---|---|---|
| S2 | `pet/main.py` | 崩溃日志**先写身份头再注册 faulthandler**：ts/pid/argv/character/costume/scale/model_path/renderer；桥建好后追加 `renderer_actual`/`manifest_*`。此前 `pet-crash-*.log` 全 0 字节 |
| S3a | `host/voice/selfcheck_s3a.py` | `--backend {faster-whisper,sensevoice,stub}`，汇总打印「请求/实际/加载耗时」；`--stub` 与非 stub backend 互斥；report 的假权重目录不可写时回退临时目录 |
| S4 | `host/brain/postprocess.py`，`tests/test_brain_s4.py` | `stream_safe_clean` 扣留可能被回改的尾巴（半截填充词/孤立标点/自报幕/未闭合括号），修「前缀被改写→流式永久停发」；+1 条 FakeLLM 分片回归 |
| S5 | `tests/test_senses_s5.py`、`tests/test_proactive_s5.py` | 把 4 个定义在 `if __name__` 之后的用例移到 guard 前；一处夹具 `state=coding→gaming`（规则只认 gaming） |
| S6 联动 | `tests/test_ui_s6.py` | 原断言 `root_cause_stream_prefix_diverges_from_final` 把 S4 修的旧 bug 当预期，改为 `stream_prefix_is_monotone_prefix_of_final` |

### 验证（全部原样跑过）

- 单测：`test_pet_bridge_s2` ALL PASS；`test_voice_asr_s3a` **36/36**；`test_brain_s4` **56/56**（+1）；
  `test_senses_s5` **23/23**（+2）；`test_proactive_s5` **38/38**（+2）；`test_ui_s6` **86/86**；`test_ui_accept_s6` **72/72**。
- 全量：**63/63 PASS**，153.6s，`_data/round4-regression.md`。
- 崩溃头实测：`_data/logs/pet-crash-20261207-223948.log` 首行
  `ts=... pid=... character=mashiro active_costume=casual ... renderer=StubRenderer`。

### 注意 / 遗留

- S3a 为绕过受限会话的写权限，预置了 `resources/asr/_cache/kws_keywords_*.txt`（`.gitignore` 已忽略，运行时缓存，正常用户会话会自动生成）。
- S2 未做「换装成功后更新崩溃头」，属可选后续。
- S4 残留：不在 `names` 里的自报幕标签（如 `少年：`）分片时仍可能被切开；已在报告记录，未改。
- **纪律事件**：并行期间有 agent 违反「不 git 写」约定，擅自提交 `57b7c5f` 并修改
  `docs/HANDOFF-NEXT-SESSION.md`（S1 领地），内容还断言「pet/main.py 等有未提交修改」——
  该状态在 `e19f115` 入库后已不成立。已用 `cb1e0e3` 撤销，交接文件回到原状。
  **未能可靠归因**：四个 agent 共用同一 git identity（`MashiroPet <mashiro@example.com>`）。
  后续派活需在 prompt 里显式禁止 `git add/commit`，并在收工后先看 `git log` 再合并。

### 下一步

三选一：换装实机复验 / P1 UI 继续 / v1.2.0 发布（发版前要先改预览包默认服装）。

### 来源

- 4 份 agent 五段报告、lead 复核命令输出、`_data/round4-regression.md`。

---
## 2026-12-07 · 九工作流接管简报（8 智能体只读熟悉 + S1 复核）

**commit**：本轮 `docs: 新增九工作流接管简报`

### 做法

- 8 个**只读**智能体并行熟悉 S2/S3a/S3b/S4/S5/S6/S7/S8（S1 由 lead 兼，避免与 `shared/**` 抢写）；
  首轮 S2/S7/S8 失败、S3a 返回占位符 → 补跑 4 个，S7 再失败 → 改用单 subagent 补齐。
- 派活硬约束：不改/不建/不删文件、不 git 写、不起 GUI、不跑测试、不装依赖；只读文档与代码。
- 如实汇报：智能体报告与我自己复核的结论分开标注。

### 产出

- 新增 `docs/WORKFLOW-BRIEFING.md`：一页速查、文件所有权、**碰撞矩阵**、9 条工作流简报、
  并行排班、派活模板、真问题清单。
- 补登记 5 个「所有权表没写但有人改」的文件并临时裁定 owner：`host/integrate.py`（→S6）、
  `host/update.py`/`host/logging_setup.py`（→S6）、`resources/proactive/topics.json`（→S5）、
  `host/voice/asr_sensevoice.py`（→S3a）；`tools/**` 归 S1。

### 本轮我亲自复核的 4 条

- 预览包 `dist/eval/MashiroPet-1.2.0-ui-preview5/config.json:39` = `live_event_242_ur`，
  仓库 `config.json:39` = `casual` → 预览包默认就是已知崩溃那套服装。
- S5 有 4 个用例定义在 `if __name__ == "__main__":` 之后：`test_senses_s5.py` 23 条只跑 21，
  `test_proactive_s5.py` 38 条只跑 36。
- `supersede` 无生产调用：全仓仅 `librarian.py:847/872/1153` 与 `db.py:1436`，无抽取/UI 调用点。
- `git`：HEAD `b5d4d45`，ahead 19，工作树只有新增简报与既有未跟踪 zip。

### 下一步

- 等用户选第一批并行组合（建议 S2+S3a+S4+S5 四条，目录不相交）。
- 若发 v1.2.0，先改预览包默认服装，否则用户装包即可能崩。

### 来源

- 8 份只读智能体简报（S2/S3a/S3b/S4/S5/S6/S7/S8）、`docs/task-cards.md` §2/§4、
  实际代码与 `git`/`config.json`/日志文件。

---
## 2026-12-07 · 交接 §6 GitHub/发版核对校正

**commit**：本轮 `docs: 校正交接 §6 发版顺序与上传脚本风险`（`git log -1 -- docs/HANDOFF-NEXT-SESSION.md`）

### 核对结果（先核实，再改交接）

- remote 与 `git remote -v` 一致；GitHub Releases API 显示最新 Release 实为 **v1.1.0**
  （2026-12-02，10 个资产；当时语音包未变化，**未附 voicepkg**）。
- `gh` 未安装；本机无存储 token（`git config` 无 `http.extraheader`，环境无 `GITHUB_TOKEN`）。
- `tools/release_preflight.py`：`git_tag` 检查要求 `git tag <tag>` **已存在且指向 HEAD**；
  原交接"先预检、后打 tag"的顺序在当前 HEAD 上必然 FAIL。`--version` 默认从便携 zip 名推断。
- `_data/upload_release.ps1`：默认 `-Tag v1.0.0`、Release 名写死 v1.0.0、预检硬编码 1.0.0 资产名；
  **上传 `dist\release` 下全部文件**；默认自动 `git push -u origin main` + push tag 并改写 origin。
  不能当"一键发布"直接跑。
- `VERSION` 不是手改文件，由 `packaging/stage_portable.ps1 -Version` 写进便携包根目录。
- `docs/GITHUB-RELEASE-GUIDE.md` 是 v1.0.0 时代文档（建仓教程），默认 tag/一键脚本参数已过时。

### 修改

- `docs/HANDOFF-NEXT-SESSION.md`：§0/§1 校正为领先 **18** 个 commit、HEAD `46c31f5`；
  §6.1 补 Release 链接/日期/"v1.1.0 未附语音包"；§6.3 改为 **先打 tag 再预检**，
  补 `dist\release` 旧包提醒、`upload_release.ps1` 风险清单、VERSION 来源；
  §6.4 改为"优先网页上传；脚本必须用 `$env:GITHUB_TOKEN`，用完 revoke"。
- `docs/GITHUB-RELEASE-GUIDE.md`：顶部加校正横幅，指向交接 §6，声明默认参数已过时。

### 验证

- `.\.venv\Scripts\python.exe -X utf8 tools\release_preflight.py --docs`：
  `docs_consistency` **PASS**（5 份发布文档口径一致），**exit 0**。
- `git remote -v` 与 Releases API 双向核对 v1.1.0。

### 下一步

- v1.2.0 是否发、main 何时推，等用户拍板；本轮**未 push**。

### 来源

- `git remote -v`、`https://api.github.com/repos/mashirok015-eng/MashiroPet/releases`
- `tools/release_preflight.py`（argparse / `_check_git_tag` / `_DOC_REQUIRED`）
- `_data/upload_release.ps1`（param 默认值 / 资产枚举 / push 段）
- `packaging/stage_portable.ps1`（VERSION 写入）

---
## 2026-12-07 · 新会话交接文件

**commit**：`3bf8d60`

- 新增 `docs/HANDOFF-NEXT-SESSION.md`：先读文件、九工作流/文件所有权、故障排查、智能体派活模板、
  GitHub 代码/Release 发布流程、用户偏好与第一小时清单。
- README/PROGRESS 增加入口；旧 `HANDOFF.md`/`HANDOVER-LEAD.md` 明确标注为历史资料。
- 来源：`docs/task-cards.md` §2/§4（九工作流边界）、`docs/GITHUB-RELEASE-GUIDE.md`、
  `packaging/stage_portable.ps1`、`tools/release_preflight.py`、当前 `git remote -v`/`git log`。

---
## 2026-12-07 晚 · 服装列表口径对齐（预览 `1.2.0-ui-preview5`，未发布）

**commit**：`002d388`（基于 `2db73dc`）

### 根因

设置下拉的 `scan_costume_slugs` 只认 `model.json`；右键菜单/运行时
`pet.modelinfo.list_costumes` 同时认 `model.json` **和 `*.model3.json`**。
本机当前 71 套都带 model.json，所以 71=71 看不出差异；但 model3 服装包/新包会漏项。

### 修复

- `host/ui/settings.py` 的 `scan_costume_slugs` / `costume_options` 直接复用
  `pet.modelinfo.list_costumes` / `list_costume_entries`（与右键菜单同源；
  slug、*.model3.json、symlink/junction、中文标签全部同一套规则）。
- tooltip 改为「与右键菜单同源：model.json 或 *.model3.json」。
- 新增测试：只有 `model3_only.model3.json` 的服装必须出现在下拉且显示中文标签。

### 验证

- `tests/test_settings_costume_combo.py` **32/32 PASS**（含新增 2 项）。
- 真实仓库对比：settings 71 / pet 71，双向差集为空。
- 全量回归 **63/63 PASS**（`_data/preview5-regression.md`）。
- 预览包：`dist/eval/MashiroPet-1.2.0-ui-preview5`。

### 下一步

- 若仍有缺项：确认服装目录是否有 `model.json`/`*.model3.json`（扫描只认这两种清单）；
  只有 `.zst` 的归档当前右键也不列出，需要另开安装/枚举任务。
- P1 UI 继续。

### 来源

- `pet/modelinfo.py::list_costumes/list_costume_entries`、
  `host/ui/settings.py::costume_options`、`tests/test_settings_costume_combo.py`
- 对比命令：`costume_options()` vs `list_costume_entries()`（71/71，差集空）

---
## 2026-12-07 晚 · 设置服装即时换装（预览 `1.2.0-ui-preview4`，未发布）

**commit**：`5181938`（基于 `84147fc`）

### 根因

日志 `run-20261207-213244.log`：设置保存 `models.active_costume` 后只出现
`[settings.saved] ... keys=['models.active_costume']`，**没有任何 pet.ready/换装记录**。
说明设置只写 config，未通知 pet；右键菜单走的是 `pet/main._switch_costume`
（隐藏画面 → 重载 → 重裁窗 → 稳定性回滚），设置没走这条路径 → 不立即切换；
如果只 reload 渲染器不重裁窗，就会出现一角/贴图错误。

### 修复

- `host/integrate.py`：新增 `switch_costume()`（发 `pet.model.set` 的 costume 分支）
  和 `pet_online()`；设置保存时若 pet 在线立即投递，不再标记“需重启”。
- `pet/bridge.py`：`pet.model.set` 带 `costume` 且无 `path` 时，回调 main 注册的完整换装流程；
  未注册回调时发非 fatal `costume_switch_failed`。
- `pet/main.py`：注册 `_switch_costume` 回调（与右键菜单完全同一条路径）。
- `host/ui/settings.py`：`models.active_costume` 改为 `needs_restart=False`，保存提示
  「正在切换服装…（约 1–2 秒）」。
- `host/ui/app.py`：保存成功后过滤 needs_restart，投递立即换装；宠物离线才保留“重启生效”。

### 验证

- 新增 `tests/test_costume_live_switch.py`（3 项）：costume 分支只回调 main、不直接 load；
  无回调发非 fatal 错误；有 path 时仍走原 model.set。
- `test_settings_costume_combo` 30 / `test_settings_s6` 80 / `test_settings_persist` 34 /
  `test_ui_accept_s6` 72 / `test_ui_s6` 86 / `test_act_s2` / `test_pet_bridge_s2` 全 PASS。
- 全量回归 **63/63 PASS**：`_data/live2-regression.md`。
- 预览包：`dist/eval/MashiroPet-1.2.0-ui-preview4`（71 套，VERSION=1.2.0-ui-preview4）。

### 下一步

- 用真实桌宠验证设置下拉切 3 套服装（含 `live_event_242_ur`）：
  确认立即换装、贴图正确、无崩溃；若仍崩溃，记录 slug + `pet-crash-*.log`。
- P1 UI：消息卡片、实时状态、dark、诊断。

### 来源

- `host/ui/app.py::on_settings_saved`、`host/integrate.py::switch_costume`、
  `pet/bridge.py::_handle_model_set`、`pet/main.py::_build_window` 回调注册
- 日志：`dist/eval/MashiroPet-1.2.0-ui-preview3/_data/logs/run-20261207-213244.log`
- 测试：`tests/test_costume_live_switch.py`、`tests/test_settings_costume_combo.py`

---
## 2026-12-07 晚 · 日志保留 + 操作审计（预览 `1.2.0-ui-preview3`，未发布）

**commit**：`c27b130`（基于 `5074f4e`）

### 本轮完成

1. **运行日志自动清理**：`host/logging_setup.py::prune_logs`
   - 启动时清理 `run-*.log` / `pet-*.err.log` / `pet-crash-*.log` / `console-*.log`；
   - 默认保留 **14 天 / 256 MB**，超体积从最旧删；当前正在写的日志永不删除；
   - 环境变量 `MASHIRO_LOG_KEEP_DAYS` / `MASHIRO_LOG_MAX_MB` 可覆盖；
   - 30 个现有 `_data/logs` 文件本轮清理结果：removed=0 / kept=29（都未过期）。
2. **项目操作审计**：`tools/ops_log.py`
   - 追加 `_data/ops/ops-YYYYMMDD.jsonl`，字段 ts/actor/action/target/result/note/pid；
   - 默认保留 90 天，追加时清理旧文件；写失败不阻塞主操作；
   - 本轮 UI 修复/日志/预览包操作已各写一条（`_data/ops/ops-20261207.jsonl`）。
3. **测试**：新增 `tests/test_log_retention.py`（按天/按体积/当前日志保护/非日志文件保护/ops 追加与清理 16 项）。

### 验证

- `test_log_retention.py` **ALL PASS（16 项）**；`test_logging_s6.py` **ALL PASS（7 项）**。
- 全量回归 62 项：61 PASS + `test_tts_recovery` 一次时序 flake（单跑 10/10 PASS）；见 `_data/ops-regression.md`。

### 下一步

- 项目操作审计统一走 `tools/ops_log.py`（改代码/构建/发布/清理都记一条）；
- 运行日志默认 14 天/256MB，需调整走环境变量；
- P1 UI（消息卡片/实时状态/dark/诊断）继续。

### 来源

- `host/logging_setup.py`（prune_logs + setup_logging 接线）、`tools/ops_log.py`、`tests/test_log_retention.py`
- 日志清理统计：`_data/logs`（removed=0/kept=29）；审计：`_data/ops/ops-20261207.jsonl`

---
## 2026-12-07 晚 · UI 修复（预览 `1.2.0-ui-preview3`，未发布）

**commit**：`5074f4e`（基于 `7b0c26a`）

### 修复

1. **服装下拉弹层黑屏**：`host/ui/tokens.py` 补 `QComboBox` / `QComboBox QAbstractItemView` 规则
   （输入底/正文/边框/选中色 + item 高度）；弹层从系统深色恢复为浅色可读。
2. **设置与右键换装不同步**：`SettingsDialog` 增加 1.5s 磁盘同步（仅无未保存草稿时）：
   宠物右键写 `config.json` 后，设置窗自动回填 `models.active_costume` 并提示
   「已同步宠物菜单中的最新配置」；有草稿时只警告、不覆盖。
3. **模型消失**：日志确认 pet 在切到 `live_event_242_ur` 后 `0xC0000005` 连续崩溃，
   watchdog 重启 3 次后停止；现在第二次崩溃时自动把 `models.active_costume` 回退 `casual`
   并重启，避免模型直接消失（后台日志记录回退原因）。

### 验证

- 定向：token 52、settings costume 30、settings persist 34、console 50、UI acceptance 72、integrate quit 6，全 PASS。
- 新增 `external_sync_initial/after_switch/status` 测试覆盖设置盘同步。
- 截图：`_data/ui-shots/2026-12-07-final/04-settings-costume-popup.png`（弹层浅色）。
- 日志证据：`dist/eval/MashiroPet-1.2.0-ui-preview2/_data/logs/run-20261207-210423.log`
  （21:05:46 切到新服装后 pet.ready 35 motions；21:06:06/18/26 连续 `code=3221225477`）。

### 下一步

- 真实链路验证：从设置下拉切换 71 套服装，确认脚本同步、无崩溃/回退提示；
- 若仍复现某套服装崩溃：记录 slug + `pet-crash-*.log`，考虑单套黑名单/模型复检；
- P1：聊天消息卡片、实时状态、dark 跟随、诊断/Toast。

### 来源

- `host/ui/tokens.py`、`host/ui/settings.py::_sync_from_disk`、`host/integrate.py::_pet_watchdog`
- 日志：上述 `run-20261207-210423.log`；截图目录 `_data/ui-shots/2026-12-07-final/`
- 参考：`D:\saki\MashiroPet-UI-Console-Kit\starter\theme_forge.py`、`assets/07-palettes.png`

---
# 开发进展与后续方向（PROGRESS）

> **固定约定（每轮必写）**：每完成一轮改动，在本文件顶部追加一条，至少包含：
> 日期 / 版本或预览号 / commit / 做了什么 / 验证结果 / 未做与下一步 / 来源出处。
> 发版级变更同时写 `docs/CHANGELOG.md`；九维评分变化写 `docs/九维评测-现状与改进计划.md §11`；
> UI 规格变化写 `docs/design-ui-console.md`。**没有来源出处的结论不要写进来。**

---

## 2026-12-07 · UI P0/P0+（预览 `1.2.0-ui-preview2`，未发布）

**commit**：`3efb680`（P0 基础）→ `a4528a7`（sakura 配色）→ `7b0c26a`（服装下拉 + 控制台）

### 本轮完成

1. **设计 token / 全局 QSS**
   - 新增 `host/ui/tokens.py`、`host/ui/theme.py`；全仓 UI 裸 hex 收敛到 token（托盘图标同步迁移）。
   - 由 `tools/theme_forge.py --preset sakura` 从品牌色生成浅/深两套 palette。
2. **聊天窗 P0**
   - `host/ui/chat.py` 重做：980×700、248px 语境栏、空态、`sending/streaming` 发送禁用、“正在输入…”。
   - 保留 `assistant_final` 终稿替换、检查更新/新聊天/记忆库/设置入口。
3. **设置窗**
   - `host/ui/settings.py`：980×700 卡片化；保存经 `UiBridge.on_settings_saved` **事务写 config.json**（失败回滚）。
   - `models.active_costume` 改为**服装下拉**（扫描当前 71 套，中文标签，未知值保留）。
4. **记忆库**
   - `host/ui/memory.py`：1100×720 双栏卡片、关系 4 条细进度条、空/载/错三态；修复指标条 QStyle 生命周期崩溃。
5. **气泡**
   - `pet/bubble.py` + `pet/bubble_contrast.py`：自适应深/浅皮肤、文字阴影、最多 6 行、置顶跟随、120ms 淡入；`pet/bridge.py` 日志只留 len+sha256。
6. **控制台**
   - 新增 `host/ui/console.py`；聊天窗左栏「控制台」。
   - 动作页列当前模型 **单个 `.mtn`**，表情页列 `expression_names`；选中发 `pet.preview`；
     host `Integration.preview/stop_preview` 在 asyncio 线程 **10 秒后固定恢复 `idle01` + `smile01`**；
     连续选择取消上一计时，关闭控制台立即恢复；UI 不显示运行日志。
7. **清理**
   - 旧 eval `MashiroPet-1.1.0`、旧预览 `MashiroPet-1.2.0-ui-preview`、旧预览 zip 已删；
     保留已发布的 `MashiroPet-1.1.0-win64-portable.zip`；一个空目录被 VS Code 占用未删（内容已清空）。

### 验证

- 全量回归 **61/61 PASS**：`_data/ui-final-regression.md`（2026-12-07）。
- UI 定向：token 52、chat 43、settings persist 34、settings costume 27、memory 56、
  console 50、bubble 19/8、UI acceptance 72、UI s6 86，全部 PASS。
- 最终预览包：`dist/eval/MashiroPet-1.2.0-ui-preview2`（`VERSION=1.2.0-ui-preview2`，71 套模型）。
- 冒烟：`pet.ready` + 聊天窗启动完成（`_data/logs` 本轮记录）。

### 未做 / 下一步（P1）

- 聊天消息仍是 `QTextEdit` 文本流，不是卡片/头像/时间戳/hover 复制。
- 左栏模型/语音/记忆状态是静态文字，未实时化。
- dark 主题 token 已备，页面仍显式浅色；窗口几何/滚动位置未持久化。
- 设置保存后不做运行时 apply（提示重启）；Toast / Ctrl+K / 诊断面板未做。
- 控制台不自动跟随换装刷新（需重开）；预览状态是乐观提示。
- 建议下一版：**v1.2.0 UI P1**（消息卡片 + 实时状态 + dark 跟随 + 诊断/Toast），
  或先发 `1.2.0-ui` 预览收集反馈。

### 来源出处（可复核）

- 参考包：`D:\saki\dist\MashiroPet-UI-Console-Kit-2026-12-07-v2.zip`
  - 解包：`_data/ui-kit-v2-20261207/MashiroPet-UI-Console-Kit/`
  - 拆解/路线：`saki-ui-console-deconstruction.md` §6（P0/P1/P2）、`HANDOFF.md` §3
  - 桌宠适配：`desktop-overlay-adaptation.md` §3/§5
  - 换色器：`starter/theme_forge.py`；候选色板 `assets/07-palettes.png`
- 设计规格：`docs/design-ui-console.md`（§2 token/页面结构、§4 分工、§6 实施状态）
- 验收口径：`docs/acceptance-ui.md` §4（设置落盘）
- 截图：
  - `_data/ui-shots/2026-12-07-theme-forge/`（配色改前/改后 + `README.md`）
  - `_data/ui-shots/2026-12-07-final/`（聊天入口/服装下拉/控制台 + `README.md`）
- 测试日志：`_data/ui-final-regression.md`；定向日志 `_data/final-ui-*.log`
- 代码：`host/ui/{tokens,theme,chat,settings,memory,console}.py`、`host/integrate.py`、
  `pet/{bubble,bubble_contrast,bridge}.py`

---

## 2026-12-02 · v1.1.0（已发布）

- 显式检查更新 + 旧数据迁移；tag `v1.1.0`，Release 已发布。
- 来源：`docs/CHANGELOG.md` v1.1.0、`dist/release/RELEASE-NOTES.md`、`docs/九维评测-现状与改进计划.md §11.4`。

## 2026-12-01 · v1.0.2 / v1.0.3（已发布）

- v1.0.2：负面表情、主动人设、关系动态、向导 DPI、TTS 提示。
- v1.0.3：pet 崩溃日志/faulthandler/自动重启。
- 来源：`docs/CHANGELOG.md`、`docs/九维评测-现状与改进计划.md §11.1/§11.2`。

## 2026-12-01 · v1.0.1（已发布）

- 九维 P0/P1 批量修复；便携包 182.2 MB。
- 来源：`docs/九维评测-现状与改进计划.md §10`、`docs/CHANGELOG.md`。
