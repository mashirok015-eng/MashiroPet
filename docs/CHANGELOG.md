# 版本日志（CHANGELOG）

本文件是**仓库内**的版本历史；`dist/release/RELEASE-NOTES.md` 是随 Release 上传的发布说明（不进 git）。
版本号与 git tag 对应：`v1.0.0` → `v1.3.1`。

> 每轮开发进展与下一步统一记在 [`docs/PROGRESS.md`](PROGRESS.md)；本文件只写“已发版”的版本历史。

---

## v1.3.1（2026-12-18）

**语音服务一键全自动部署（国内镜像 + 代理识别）+ 防误下 v4 精准引导 + 启动向导优化（正式发版）**

- **精准拦截误下旧版 v4 / 纯源码目录**：`3-启动语音.cmd`（`start-irodori-v5.ps1`）与启动向导新增目录结构诊断；当用户误拖入 `Aratako/Irodori-TTS` 的 `Release v4` 旧版源码包、未创建 `.venv` 的纯源码目录、`Irodori TTS Desktop` 客户端或误把模型包拖入服务端步骤时，均输出明确中文原因并引导一键自动部署（模型包误拖入还会自动记忆模型路径）。
- **免预装 Python / Git 一键全自动部署 `Irodori-TTS-Server`（v5 + CUDA/CPU）**：本机未安装服务端时按一次回车即可从国内镜像自动下载便携版 `uv.exe` 与 `MinGit`、拉取官方 `Aratako/Irodori-TTS-Server` 并根据显卡自动安装 `cu128`（`bf16`）或 `cpu` 环境；支持自动发现 `.7z.001` 分卷并调用 7-Zip 解压到 `resources\tts\irodori-v5\`。
- **中国大陆网络友好策略**：Python 3.12、PyPI 依赖与 PyTorch 2.8 GB CUDA 大包默认走南京大学 + 清华 Tuna 国内镜像直连（不消耗代理流量，异常自动回退官方源）；拉取 GitHub 约 15 MB 源码时自动识别系统代理及 Clash `7890`/`7897`、v2ray `10808`/`10809` 端口，无代理时自动尝试加速镜像（仅用进程级临时环境变量，不修改全局 `.gitconfig`）。
- **`1-启动与设置.cmd` 启动向导优化与更新迁移**：第 3 步升级为真白 V5 分卷包一键 7-Zip 解压/目录关联；第 4 步升级为默认 Irodori-TTS v5 一键安装/启动面板并后台自动轮询 `8088` 就绪状态（旧版 GPT-SoVITS 收纳进默认折叠的备选面板）；`检查更新` 新增自动迁移 `irodori-v5-paths.json`；全套使用文档同步更新具体操作流程。

---

## v1.3.0（2026-12-16）

**Irodori-TTS v5 默认后端 + 语音磁盘缓存/重播 + 一键配套脚本 + 全页设置/主题与 S8 双端（正式发版）**

- **Irodori-TTS v5 默认引擎**：默认切换至 `irodori-v5`（OpenAI 兼容 `127.0.0.1:8088`，`mashiro_v5_lora1500`），整段一次合成；13 情绪 + 台词标点/括号/口吃自动派生 `style_caption`；与 GSV `voices.json` 彻底解耦，补探活 30s 缓存与打断异常分类；保留 Irodori v4（9881）与 GPT-SoVITS（9880）随时切换/回滚。
- **语音磁盘缓存与聊天框重播**：合成音频原子缓存至 `data/tts_cache/`，聊天框已发声消息（含主动消息）支持 `▶` 按钮与右键「重播语音」（保留 Live2D 口型与静音开关，缓存缺失时按原情绪重新合成）；支持设置窗一键清除缓存与默认 7 天自动过期清理。
- **一键语音配套脚本**：新增 `start-irodori-v5.ps1` 与新版 `3-启动语音.cmd`（`start-tts.cmd`），自动扫描并配对 Release 统一分卷模型包（`mashiro_v5_lora1500` + `Semantic-DACVAE` + `voices`）与用户本机 Irodori 引擎，首次未扫到支持拖拽目录记住路径并自动对齐 `config.json`。
- **对话、主动、记忆与桌宠修复**：`brain.history_token_budget` 放宽至 `8000` 并修正 32k 窗口内降级标记；主动消息接入 `emotion_for_cue()` 情绪语气；`MemoryDB` 全量 26 个写方法加 `RLock` 与新增/淘汰审计；修复 `pet/main.py` 中 `voice.lip_max_open` 配置读取与人设侧车 17 条 `kind` 校验。
- **UI 全页设置、主题切换与 S8 双端**：设置窗补齐 `senses` / `chat` / `about` 页与 TTS「测试连接」，新增 `light` / `dark` / `system` 运行时主题切换；新增 S8 局域网双端伴游服务（`host/companion/*` + 二维码配对窗 + `tools/s8_probe.py` 测试台，默认关闭）。
- **工具与工程门禁**：新增 74 套 Live2D 可播性扫描 `tools/playability_sweep.py`、轻量 GitHub Actions CI，`release_preflight.py` 支持分卷包连续性与校验和检查。

---

## v1.2.0（2026-12-08）

**74 套模型 + 稳定性 / 预算升级（正式发版）**

- 模型 74 套（新增 266 期、340 期、345 期），`outfit.json` 74 条中文名，安装记录与 asset-inventory 同步；
- 修复换装/启动原生崩溃根因（`faulthandler` 跨线程 dump），新增崩溃服装守卫与自动回退；
- 表情残留修复、表情候选按当前模型动态化；空态提示截断修复、设置窗跟随实际服装；
- 预算升级：32k 窗口 + 输出预留 + 分类预算 + 超限降级为「人设+当前输入」+ usage 校准；
- 新增用户操作日志（仅元数据，保留 30 天）；启动器保存 key 后立即刷新状态、配色对齐桌宠 UI；
- 验证：全量 **68/68 PASS**；`release_preflight --tag v1.2.0` 通过。

---
## Unreleased（UI 预览 `1.2.0-ui-preview12`，2026-12-16）
- **按训练审阅补语气/语流**：`style_caption_for_emotion(emotion, fallback, text)` 按台词自动加 `語尾を上げて`（？）/`感嘆を込めて`（！）/`心の中のつぶやき`（整句括号）/`口ごもりがちな`（真结巴才加）；`shy`/`hurt` 不再固定口吃；`excited` 改用 `嬉しそうな`（`楽しげな`=笑）；组合校准到训练集常见写法；v5 下 `speed` 固定 1.0。
- 冒烟：`irodori-tts-v5` + `pet.ready`。

---
## Unreleased（UI 预览 `1.2.0-ui-preview11`，2026-12-16）
- **情绪 → V5 style_caption**：brain 13 情绪映射为训练口径日文风格串（happy→「嬉しそうな、やや早口、大きめの声、抑揚ゆたか」等），未知/calm 回落 `tts.style_caption`；日志 `[voice] 情绪 → style_caption：…`。
- preview11 冒烟：`TTS 后端：irodori-tts-v5` → `TTS 就绪` → `pet.ready`。
- 备注：本轮仅做本地预览构建，公开上传包未改。

---
## Unreleased（UI 预览 `1.2.0-ui-preview10`，2026-12-15 晚）
- **TTS 默认改为 Irodori-TTS v5**（`mashiro_v5_lora1500`，OpenAI 兼容服务 8088）；GSV / Irodori v4 仍可切回。
- **不分句**：v5 回复整段一次合成（避免逐句 style_caption 造成情绪起伏）；`voice.split_max_chars<=0`
  也可强制不分句；GSV 仍按句。
- **设置窗**：新增「TTS 引擎」下拉（GPT-SoVITS·9880 / Irodori v4·9881 / Irodori v5·8088）、
  地址自动填、「测试连接」探活（不加载模型）、`tts.style_caption`。
- **默认/纠偏**：`config.example.json` 默认 v5；backend 与 endpoint 明显不匹配时按后端默认端口纠正并 WARNING。
- 文档：`docs/TTS-BACKENDS.md` 重写；README TTS 段更新；启动向导第 4 步提示默认引擎。
- 验证：定向测试全绿；preview10 冒烟 `TTS 就绪：irodori-tts-v5`、`exit=0`。

---
## Unreleased（UI 预览 `1.2.0-ui-preview8`，2026-12-08 深夜）
- **修复**：启动器（设置与启动）填好 API Key 并提示「连接成功」后，底部仍显示
  「还差：① API Key ② 模型包」且启动按钮不可用——`save_api()` 保存后没有刷新状态。
- **视觉**：启动器配色对齐桌宠 UI（暖纸底/玫瑰主色/同一字体族），启动按钮由绿色改主色。
- 验证：全量 68/68；preview8 便携包冒烟 `pet.ready` + `exit=0`。
- 说明：启动器仍是 Tk；完整 Qt 化（与聊天窗同一套组件/主题）需要把向导迁到
  `MashiroPet.exe --setup`，列为下一步。

---

## Unreleased（UI 预览 `1.2.0-ui-preview7`，2026-12-08 晚）
- **预算升级**：模型窗口 32k、输出预留 1024、安全余量 512；预算按
  `system/核心人设/当前输入/最近轮次/事实/更早历史` 分类，`prompt_total_budget` 默认改为 0（由窗口封顶）。
- **超限降级**：人设+核心超限时只发「人设 + 当前输入」；system 本身超限则明确拒绝、不调 LLM。
- **估算校准**：用 provider 的 `usage.prompt_tokens` 做 session 内 EMA 校准（0.6–1.6）。
- **表情候选动态化**：按当前模型实际表情过滤并做家族回退（如 345 的 `cry03`），缺省保持旧行为。
- **修复**：换装/启动原生崩溃根因（`faulthandler` 跨线程 dump）、旧表情残留导致眼睛过小、
  空态提示截断、右键换装后设置窗不同步；新增换装崩溃守卫与用户操作日志。
- **资产**：74 套 Live2D（+3 套：266期/340期/345期），安装记录与 `asset-inventory` 同步。
- 验证：全量 **68/68 PASS**；preview7 便携包冒烟 `pet.ready` + `exit=0`。
- 未发版；GitHub 最新 Release 仍为 v1.1.0。

---

## Unreleased（UI 预览 `1.2.0-ui-preview5`，2026-12-07）

- 暖纸控制台 P0：token/全局 QSS（sakura 品牌色，`theme_forge` 生成）、聊天窗 980×700、
  设置事务落盘 + 服装下拉、记忆库双栏卡片、气泡自适应/6 行/置顶/隐私、控制台动作/表情预览
  （单个 `.mtn`，10 秒后恢复 `idle01 + smile01`）。
- 验证：全量 63/63；预览包 `dist/eval/MashiroPet-1.2.0-ui-preview5`。
- 修复：设置服装列表与右键同源（复用 pet.modelinfo，支持 *.model3.json）。
- 修复：设置保存服装后**立即**走右键同款换装流程（隐藏/重载/重裁/稳定性回滚）。
- 修复：服装下拉弹层浅色可读、设置同步右键换装、pet 连续崩溃第二次回退常服。
- 详细进展/下一步/来源：见 [`docs/PROGRESS.md`](PROGRESS.md) 2026-12-07 条；UI 规格见
  [`docs/design-ui-console.md`](design-ui-console.md)。
- 日志：启动时按 14 天/256MB 清理运行日志；新增 `tools/ops_log.py` 项目操作审计（90 天）。
- 未发版；v1.1.0 仍为 GitHub 最新 Release。

---

## v1.1.0（2026-12-02）

**显式检查更新 + 旧数据迁移**

- 聊天窗新增 **「检查更新」** 按钮（不后台轮询）：查 GitHub `releases/latest`，发现新版本后提示版本号/更新说明；
- 用户确认后：下载便携 zip → 校验 `SHA256SUMS.txt` → 解压到**旧目录旁边的新目录**
  （`MashiroPet-<ver>-win64-portable/`，旧目录保留可回滚）→ 迁移旧数据；
- 迁移白名单：`config.json`、`API-KEY.txt`、`data/`（聊天/关系库）、`_data/`（日志/缓存，排除 update）、
  `resources/tts/voices.json` + `resources/tts/models/`、`resources/audio_reference/`、
  `resources/asr/`、`asr-enabled.txt`、`gsv-dir.txt`；
- **不迁移** `resources/models_patched/`（旧版少素材的模型包不带走，需用新版模型包）；
- 每一步写 `_data/update/update-<ts>.json`（下载量/SHA256/解压/逐项迁移/错误）；失败保留 staging 与报告；
- 更新完成后可一键「打开新版本并退出当前版本」（PowerShell 等旧进程退出后再启动，避开单实例互斥）。

便携包：`MashiroPet-1.1.0-win64-portable.zip`（大小以 Release 为准）。

## v1.0.4（2026-12-02）

**聊天文字 / 服装 / idle**

- **聊天文字**：权威终稿在 TTS 开始前推给聊天窗（`assistant_final`），不再等语音播完才补全；
- **服装补齐 71 套**：新增 12 套
  `2021af`、`2022_furisode`、`2024_furisode`、`arbeit_2023`、
  `event_119_story_01`、`event_132_story_01`、`event_194_story_01`、
  `event_203_story_01`、`event_272_story_01`、`event_340_story_01`、
  `special_5th`、`swim_swit`；
- **新服装 idle**：12 套新包的 `idle01.mtn` 五条曲线改为以 0 为中心的小幅正弦，**210 帧不变**：
  `ANGLE_X ±2.2`、`ANGLE_Y ±1.6`、`ANGLE_Z ±1.0`、`EYE_BALL_X ±0.16`、`EYE_BALL_Y ±0.1`；
- **模型包**：`mashiro-models-1.0.0.modelpkg` 更新为 71 套 / 109.2 MiB（zip 80.0 MB / zst 27.2 MB）；
- 工具：新增 `tools/bestdori_live2d_fetch.py`（按 Bestdori `buildData.asset` 补包，校验反爬 HTML）、
  `tools/rewrite_idle_mtn.py`（idle 正弦重写，保留帧数/备份）。

便携包：`MashiroPet-1.0.4-win64-portable.zip`，182.2 MB。

## v1.0.3（2026-12-01 深夜）

**崩溃取证 + 自愈**

- host 拉起 pet 时把 stdout/stderr 落 `_data/logs/pet-*.err.log`；
- pet 内启用 `faulthandler`，原生崩溃落 `pet-crash-*.log`；
- host 运行期检测 pet 异常退出，自动重启最多 3 次并记录 exit code，避免一次 GL 崩溃就“宠物消失”；
- 本版不改变表情/动作架构。

便携包：`MashiroPet-1.0.3-win64-portable.zip`，182.2 MB。

## v1.0.2（2026-12-01 晚）

**实测反馈修复**

- **表情**：负面/强情绪（angry / annoyed / sad / hurt / surprised）在动作无固定搭配时也下发对应表情，
  不再一直保持 `smile01`；
- **主动人设**：主动问候/提醒的人设片段从 160 字扩到约 500 字（含性格标签与 soul 核心驱动力），
  prompt 增加“第一人称、内向温柔、易紧张、不客服式安慰、不自称 AI”约束；
- **关系动态**：默认关系模式改为 `generic` 通用递增（好感/信任/熟悉度从 0 起、可升可降）；
  `preset=lover + enforce_floor=true` 仍可显式开启恋人拉满模式；
- **向导高清**：Setup 增加 Windows DPI awareness + 按真实 DPI 设置 Tk 缩放 + 自适应窗口；
  语音包未导入时明确提示“TTS 无法工作（先做第 3 步）”，GSV 在线也不再误报就绪；
- **TTS 说明**：TTS 需要 GSV 服务（9880）与语音包（voices.json/权重/参考音频）两者同时具备。

便携包：`MashiroPet-1.0.2-win64-portable.zip`，182.2 MB。

## v1.0.1（2026-12-01）

**九维评测 P0/P1 批量修复**

- **动作/表现**：修复流式尾部半截动作标签泄漏（G2）；修复表情保持期间眼睛被提前恢复（H2）；
- **Prompt/预算**：人设首段逐字恢复；总预算（超限先裁动态再裁历史）；人设/用户信息预算上限；
- **记忆**：supersede 改为全库匹配并写删除审计；抽取来源改为用户触发消息 id；复用记忆黑名单校验；
- **主动**：规则 `max_per_session`、同类去重、禁止状态播报、fallback 去括号神态、`topics.json` 内容轴；
- **语音**：新增 `tools/audit_voice_prompt.py`（文件名断言 + ASR 回读 8/8=100%）；探针覆盖 5 类含 `tts_failed`；
- **资产**：换装菜单显示服装中文名；新增 `docs/asset-inventory.json` 与代际差异文档；
- **发布**：便携包剔除 KWS `test_wavs/` 与 fp32/epoch-99 非运行时 onnx（209.2 → 182.2 MB）；
  新增 `tools/release_preflight.py`、`docs/ROLLBACK.md`。

便携包：`MashiroPet-1.0.1-win64-portable.zip`，182.2 MB。

## v1.0.0（2026-11-28）

**首个公开版本**

- host + pet 双进程、透明置顶桌宠、聊天窗、记忆库 v2、关系/心情、主动问候、GPT-SoVITS 语音输出、
  ASR 常听/唤醒词、感知与主动规则；
- 发布模型包 `mashiro-models-1.0.0.modelpkg`（59 套 / 2816 文件 / 92.7 MiB）与
  `mashiro-voice-1.0.0.voicepkg`（`personal-fan-use-only`）；
- 便携版 `MashiroPet-1.0.0-win64-portable.zip`，209.2 MB。

---

## 发布资产约定

- 便携包/代码包**不含角色版权资产**；模型包/语音包作为公共 Release 的**个人同人用途**附件，
  manifest 标记 `license.name = personal-fan-use-only`，详见 `NOTICE.md` 与 `docs/GITHUB-RELEASE-GUIDE.md`；
- 每次发版前运行 `python tools/release_preflight.py`，生成 `dist/release/release_receipt.json`；
- 回滚步骤见 `docs/ROLLBACK.md`。
