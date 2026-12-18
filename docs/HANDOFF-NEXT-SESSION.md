# HANDOFF · 下一任首脑交接（2026-12-18 更新）

> 接手人先读这一份，再读文末「开工阅读顺序」。本文件写在 `D:\MashiroPet` 仓库内，与
> `docs/PROGRESS.md`、`docs/CHANGELOG.md`、`docs/九维评测-现状与改进计划.md` 一起构成事实源。
> 旧 `docs/HANDOFF.md` / `docs/HANDOVER-LEAD.md` 是 2026-11 的历史资料，只能当背景，不要当现状。

---

## 0. 一句话现状

MashiroPet 是 **PySide6 host + Qt/Live2D pet 双进程**桌面伴侣；最新 GitHub Release 为 **v1.3.1**
（2026-12-18，含新版 `MashiroPet-1.3.1-win64-portable.zip`、74 套模型包及沿用 `v1.3.0` 的 Irodori v5 统一分卷语音模型包 `mashiro-irodori-v5-1.0.0.7z.001..003`）。本地 `main` 与 `origin/main` 同步于 `v1.3.1`：

- 近期代码与九维收口：D1–D9/S6/S8 全量批准项、TTS 磁盘缓存与聊天框重播、**`3-启动语音.cmd` 精准防误下 v4 诊断 + 免 Git/Python 一键部署 `Irodori-TTS-Server`（含国内镜像与代理识别）+ `MashiroPetSetup.exe` 启动向导优化**、九维评测 §11.13–§11.15。
- 本轮 TTS 主线：接入 **Irodori-TTS v5**（OpenAI 兼容服务端 8088，模型 `mashiro_v5_lora1500`）为默认 TTS；
  不分句整段合成；设置窗 TTS 引擎选择/测试连接；情绪→`style_caption` 映射（含按台词的语气/语流）；
  **`data/tts_cache/` 本地缓存 + 7 天过期清理 + 聊天框 `▶` 重播（已真机验收）**；**`3-启动语音.cmd` 与启动向导支持一键自动下载部署 v5 服务端并配对统一分卷模型包**；GSV / Irodori v4 可回滚。
- 私有本地构建流程见本机 `_data/private-notes`（不入库）。
- 本地干净预览验收包（含 74 套 + 用户数据）：**`dist\eval\MashiroPet-1.3.1-preview1\MashiroPet-portable`**。
- 磁盘：**V5 发布走分卷（单卷 ≤2 GB，统一打包模型/codec/voices），保留 `dist\release\_archive\` 与 `dist\release\MashiroPet-portable\`**。
- 测试：最新全量 **79/79 PASS**（2026-12-16 14:21，`_data/handoff-regression.md`）；语音缓存/重播与启动脚本上线后跑定向验证（`test_voice_cache_replay` 26/26、`test_start_irodori_v5_script` 3/3 全绿）及 `release_preflight.py --tag v1.3.0` 全绿。

---

## 1. 接手后先确认的硬事实（以命令输出为准）

```powershell
cd D:\MashiroPet
git status --short            # 应只有 ?? friend_research_20261129_v2.zip
git log --oneline -12
git rev-list --count origin/main..main   # 0（v1.3.1 发版后已同步；平时不 push，除非用户明确要求）
git remote -v                 # origin = https://github.com/mashirok015-eng/MashiroPet.git
.\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py --md _data\handoff-regression.md
```

- 环境：Windows；项目 venv `D:\MashiroPet\.venv\Scripts\python.exe`（3.12）；**不要用 DSH 共享解释器**
  （缺 PySide6/lupa），不要让 agent 写 git；**不要改 `D:\mashiro dsh`**。
- 最新 GitHub Release：**v1.3.1**（<https://github.com/mashirok015-eng/MashiroPet/releases/tag/v1.3.1>），包含语音服务一键部署（国内镜像 + 代理识别）、防误下 v4 引导、升级版启动向导、TTS v5 全套与语音缓存重播（Irodori v5 分卷语音模型包在 `v1.3.0` Release，无需重复上传）。
- 令牌：此前旧令牌已失效/被撤销（上次 push 返回未授权）；本机不存 token，不要复用它。

---

## 2. 开工阅读顺序

| 顺序 | 文件 | 读什么 |
|---|---|---|
| 1 | **`docs/PROGRESS.md`** | 最新在顶部：2026-12-16 的 TTS v5 / 情绪映射 / preview12 记录 |
| 2 | **本文件** | 交接、九维现状、排查、发布、纪律 |
| 3 | `docs/TTS-BACKENDS.md` | 三套 TTS 后端、设置窗、`style_caption` 映射表 |
| 4 | `docs/ARCHITECTURE.md` | §0 一页看懂、§3 进程/线程、§4 模块地图、§17 变更流程 |
| 5 | `docs/contracts.md` + `shared/contracts.py` | 总线消息、`PROTOCOL_VERSION`、字段/枚举 |
| 6 | `docs/task-cards.md` + `docs/TASKS.md` | 九工作流目标、文件所有权、硬红线 |
| 7 | `docs/CHANGELOG.md` | v1.2.0 历史 + Unreleased preview10/11/12 |
| 8 | `docs/九维评测-现状与改进计划.md` §11 | 版本级九维评分/改进方向（§11.12 最新） |
| 9 | `docs/设计/验收`（`design-ui-console.md`、`acceptance-ui.md`） | UI 规格（若做 UI） |
| 10 | `docs/BOARD.md` / `HANDOFF.md` / `HANDOVER-LEAD.md` | 历史，只作背景 |

TTS 专项入口：

- 映射表与规则：`host/voice/style_caption.py`
- 训练会话审阅：`_data/tts-emotion-mapping-handoff/TRAINING-REVIEW.md`
- 交接包（patch + 源码 + 映射表）：`_data/tts-emotion-mapping-handoff.zip` / 同目录 `README.md`
- 后端：`host/voice/irodori.py`（v4/v5）、`host/voice/gsv.py`、`host/voice/service_speak.py`
- 切换工具：`tools/switch_tts.py`（离线改 `config.json`，写前备份 `.bak-switch`，历史
  `_data/tts-switch-history.jsonl`）

---

## 3. 九维评测现状（截至 2026-12-16；详细证据见 §11.12 及之前各节）

> 总分 **≈93/100**（与 v1.2.0 发布时同档，**未做全维复评**；preview10/11/12 只做了定向验证）。
> 评分口径见 `docs/九维评测-现状与改进计划.md` §11 顶部「维护规则」；**不因功能增加擅自上调**。

| 维度 | 分数 | 现状（本轮更新后） | 未做/风险 |
|---|---|---|---|
| D1 人设载体与编译 | 11/12 | 文件契约、首段逐字、17 单元侧车；公共 `soul.md` 不动；支持末尾追加机制 | 1.4 kind 标注未机器化；本地自定义覆盖**不进**评分/公开文档 |
| D2 Prompt 组装 | 11/12 | 32k 预算 + 硬上限 + minimal/blocked 降级 + EMA 校准；人设/动作词表按 pet.ready 同步 | 长上下文真实回归缺；预算改动后未做全维复评 |
| D3 动作与表现 | 12/12 | 表达可用性过滤、情绪表情/动作、空态文字、换装稳定；V5 整段合成下口型/气泡/打断仍正常（测试） | 人工视觉/真机听感项待用户与 PLAY |
| D4 语音注册表 | 12/12 | ASR 双后端 + 热键；TTS 三后端（gsv/irodori/irodori-v5）；**v5 默认**；不分句整段；`style_caption` 情绪映射 + 按台词语气/语流；`speed=1.0`（v5）；设置窗引擎下拉/地址/`style_caption`/测试连接 | 真实 V5 设置窗探活只测过假 HTTP；长回复/整段真机听感、训练审阅后的实际听感未验收；**v4 工作副本已删**（原 `D:\Irodori-TTS-4` 仍在，可重建） |
| D5 交互与主动 | 10/10 | 规则/去重/禁播报/topics；本轮未动 | 长期观感待真机 |
| D6 记忆与关系 | 12/12 | 记忆库 v2、supersede 审计、关系动态（支持 `generic` 默认递增与可选 `lover` 预设） | 跨版本数据兼容回归缺 |
| D7 资产与换装 | 9/10 | **74 套**完整（标签/清单齐全）；本地 eval 包带 74 套 | 7.3 每套 10 动作实跑未做；`live_event_242_ur` 原生崩溃只有 watchdog 回退兜底 |
| D8 工程与可审计 | 7/10 | 最新全量 **79/79 PASS**（`_data/handoff-regression.md`）；preflight 10/10（v1.2.0）；日志/审计/操作日志；新增轻量 CI | 已定位并修复 `faulthandler` 跨线程崩溃，`live_event_242_ur` 残余原生风险靠守卫兜底；CI 尚未在 GitHub 实跑触发 |
| D9 交付与运营 | 9/10 | v1.2.0 已发布且资产齐全；本地 main 领先 12 commit 未推；旧预览构建已清理；本地预览包可运行 | 新 TTS 版本尚未发正式 Release；用户要上传的 Irodori 模型/服务端（Release 大文件）未上传；公开包未要求重打 |

---

## 4. 项目工作流（不是 Git branch）

当前只有 `main` 一个 Git 分支；九条是逻辑工作流。文件所有权以 `docs/task-cards.md` §2 为准。

| # | 工作流 | 负责范围（独占写入） | 当前状态 |
|---|---|---|---|
| 1 | S1 控制/架构 | `shared/**`、`docs/HANDOFF*.md`、`docs/ARCHITECTURE/TASKS/contracts`、发布裁决、`tools/**` | 首脑；本轮改 `shared/events.py`（`SpeakRequest.style_caption`） |
| 2 | S2 载体/pet | `pet/**` | 已交付；本轮未动 |
| 3 | S3a 听 | `host/voice/{capture,kws,vad,asr,service_listen}.py` | 已验收；真麦验收为遗留项 |
| 4 | S3b 说 | `host/voice/**`（gsv/irodori/splitter/translate/player/viseme/policy/tts_text/service_speak/style_caption） | **本轮主战场**：v5 后端、不分句、情绪映射（见 §5/§6） |
| 5 | S4 大脑/记忆 | `host/brain/**`、`host/memory/**`、`resources/characters/**`（仅末尾追加） | 已交付；本轮 `style_caption` 用 `done["emotion"]`，未改 emotion 表 |
| 6 | S5 感知/主动 | `host/senses/**`、`host/proactive/**`、`resources/{senses,proactive}/**` | 已交付；未动 |
| 7 | S6 UI/集成 | `host/main.py`、`host/ui/**`、`packaging/**`、`tools/portable_setup.py`、`tools/switch_tts.py` | 本轮：设置窗 TTS 引擎/端点/测试连接；`create_tts_backend` 的 backend↔endpoint 纠偏；启动向导提示 |
| 8 | S7 语音卫生 | `host/voice/tts_text.py`、人设末尾追加 | 已实装默认开启（`tts_text.ENABLED=True`）；本轮未动 |
| 9 | S8 双端/手机 | `host/companion/**`、`host/ui/pairing.py` | 已按 `ARCHITECTURE.md §18` 重启实现并完成 `integrate`/`ui` 接线（默认 `companion.enabled=false`，待真机 APK 联调） |

**纪律**：一个 agent 只拿一个切片；先给文件所有权 + 禁改清单 + 验收命令；共享汇合点
（`host/ui/app.py`、`shared/contracts.py`、`host/main.py`、`host/integrate.py`、`service_speak.py`）
串行；agent 不 commit/push/打包；含糊先问。

---

## 5. TTS 当前状态（本轮重点，接手必看）

### 5.1 服务与模型

- **当前 8088 进程**：从主项目 `D:\Irodori-TTS-5` 启动（`work\start_tts_server.ps1`），加载
  `D:\Irodori-TTS-5\models\mashiro_v5_lora1500\model.safetensors`（`/health` 可证 `checkpoint`、
  `runtime.loaded=true`、bf16、48 kHz）。**模型是 1500 步定版**（5000 步已弃用）。
- 工作副本：`D:\MashiroPet\_data\irodori-run5`（6.4 GB，保留代码 + `mashiro_v5_lora1500` + codec +
  modernbert；**本轮的 lora5000 副本已清掉**；两个 `work\start_tts_server.ps1` 都指向 1500）。
  启动器：`_data\irodori-run5\启动V5语音.cmd`（GBK+CRLF）或原目录 `启动TTS服务.bat`（会写原目录缓存，
  推荐副本）。工作副本脚本已加 `PYTHONDONTWRITEBYTECODE=1`。
- **原目录 `D:\Irodori-TTS-5` / `D:\Irodori-TTS-4` 只读不动**（本轮清理也没删它们）。
- **不要同时开** v5(8088) 与 v4(9881) / GSV(9880)：8 GB 显卡会爆；V5 约占 5 GB 显存。启动 TTS/GSV
  必须先确认显存/用户许可（之前有把系统拖死的记录）。
- 当前 `config.json`（仓库根，gitignore）：`tts.backend=irodori-v5`、`tts.endpoint=http://127.0.0.1:8088`、
  `tts.voice_id=mashiro`、`tts.style_caption=落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう`。
  备份：`config.json.bak-irodori`、`config.json.bak-switch`。
- 切回：`tools/switch_tts.py --backend gsv|irodori|irodori-v5` / `--rollback`；设置窗「语音 → TTS 引擎」也能选。

### 5.2 后端与代码行为

- `host/voice/irodori.py`：`IrodoriClient`（v4，9881 自定义协议）/ `IrodoriV5Client`（OpenAI 兼容：
  `GET /health` + `POST /v1/audio/speech`，`model=irodori-tts`、`voice=mashiro`、`response_format=wav`、
  `irodori.style_caption`）；`IrodoriV5SpeakBackend` 的 `name="irodori-tts-v5"`。
- `host/voice/service_speak.py::create_tts_backend` 按 `tts.backend` 分发；`canonical_tts_backend` /
  `resolve_tts_endpoint`：endpoint 为空或仍是别的后端默认端口时按后端默认纠正并 WARNING（不改 config）。
- **不分句**：`host/integrate.py::_speak_reply` 对 v5（或 `voice.split_max_chars<=0`）整段一次合成
  （一次请求、一个 wav、同一 caption）；GSV / v4 仍按句。日志 `[voice] 不分句：整段一次合成`。
- **情绪→style_caption**（`host/voice/style_caption.py`）：
  - 13 回合情绪（`host/brain/emotion.py::EMOTIONS`）；`calm`→默认；未知→`tts.style_caption` 回落。
  - 按**本回合台词**补：整句括号/引号 → 句首 `心の中のつぶやき`；真结巴（`えっと`、`か、…` 等）→
    `口ごもりがちな`；句末 `?/？`→`語尾を上げて`，`! / ！`→`感嘆を込めて`；顺序：独白→情绪词→口吃→
    语速→音量→语调→疑问/感叹。
  - 训练审阅已落地：`excited` 用 `嬉しそうな`（`楽しげな`=笑）；`shy/hurt` 不固定口吃；
    `sad/surprised/tired/concerned/shy` 组合校准；**v5 下 `speed` 固定 1.0**（语速交给 caption）。
  - 日志：`[voice] 情绪 → style_caption：…`。
- **关系长期 mood（`host/memory/relationship.py::MOOD_LABELS`，calm=平静）不进 TTS**（训练会话明确说
  这是对的）；主动消息的 `tone`（`resources/proactive/rules.json`）也未映射。
- 审计链：`shared/events.py::SpeakRequest.style_caption` → `service_speak._synth`（非空才传 kw）→
  `IrodoriV5Client.tts(style_caption=…)`；GSV/v4 的 `tts` 接受同名参数并忽略。
- 当前没有「語態」独立字段（全仓库无此词）；`calm/平静` 是情绪词 `落ち着いた`；若训练会话再提新槽位，
  改 `host/voice/style_caption.py` 并同步测试/文档。

### 5.3 设置窗与切换

- 设置窗：新增「TTS 引擎」下拉（GPT-SoVITS·9880 / Irodori v4·9881 / Irodori v5·8088；切引擎自动填默认
  地址，手填地址保留）、`tts.endpoint` 校验、`tts.style_caption`、**测试连接**（后台线程，只 GET
  `/health` 或 GSV `/`；v5 未加载完提示「服务在，但模型还没加载完」；不弹窗、不加载模型）。
  字段 `needs_restart=True`（TTS 在启动装配）。
- `voice.split_max_chars` 下限改 0（0=不分句）。
- 默认值：`shared/config.py`、`config.example.json` 的 `tts.backend=irodori-v5`、endpoint 8088。
- 设置窗 TTS 测试连接尚未打真实 8088（只用假 HTTP 自证）。

---

## 6. GitHub 上传 / 发版

- remote：`https://github.com/mashirok015-eng/MashiroPet.git`；最新 Release **v1.2.0**（2026-12-08，
  9 个资产；语音包未重复上传，沿 1.0.0）。
- 本地 `main` 领先 origin **12 个 commit**（未 push）；**用户没明确说推就别 push**。
- 发版步骤（详见 `docs/release` 相关与旧本文件历史）：
  1. 定版本号（`CHANGELOG.md`、`RELEASE-NOTES.md`，`VERSION` 由 stage 脚本写）；
  2. PyInstaller 构建（`--distpath dist\portable --workpath _data\pyi-release\build packaging\MashiroPet.spec`；
     本轮清理已删 `_data\pyi-*`，会重建）；
  3. `packaging/stage_portable.ps1 -Version "<ver>"`；`dist\release` 里只留本次要发布的文件；
  4. **更新九维 §11 新小节 + CHANGELOG（用户强制）**；
  5. 解压到 **全新** `dist\eval\MashiroPet-<ver>` 冒烟（便携 zip 无 `config.json`；不复用旧 eval 目录）；
  6. 先打 tag 再 `tools/release_preflight.py --tag v<ver>`，必须 exit 0；
  7. 用户明确要求才 `git push origin main` / tag；用网页上传 Release 资产（无 gh，勿存 token）。
- 当前 `dist\release` 只剩 v1.2.0 发布资产（便携 zip、modelpkg zip/zst/manifest、voicepkg、INSTALL-GUIDE、
  RELEASE-NOTES、SHA256SUMS、LICENSE、NOTICE、release_receipt）；预览 zip 已清。
- `_data\upload_release.ps1` 有硬编码 1.0.0 / 全目录上传等坑，别默认用它；优先网页上传。
- 模型/音频/贴图版权素材 **不进 git**；Irodori 模型/服务端由用户上传 Release（尚未上传）；公开包默认
  irodori-v5 的代码与设置入口已备好，但本轮按用户要求**没打公开上传包**。

---

## 7. 本地私有构建

私有本地构建流程见本机 `_data/private-notes`（不入库）。

---

## 8. 出了问题怎么排查

1. **确认运行的是哪个包**（`Get-CimInstance Win32_Process -Filter "Name='MashiroPet.exe'"` 的
   `ExecutablePath`；不要用旧包日志解释新代码）。
2. 运行日志：`<app>\_data\logs\run-*.log`；pet 异常 `pet-crash-*.log`；audit `_data/ops/`；
   用户操作 `_data/user-actions/`。
3. 常见：
   - 起不来/闪退：日志 + `python pet/selfcheck.py`；模型清单/LuaJIT；
   - TTS 不出声：**先 `curl http://127.0.0.1:8088/health`**（`status=ok`、`runtime.loaded=true`、
     `checkpoint` 是 lora1500）；看日志 `TTS 后端：irodori-tts-v5` / `TTS 就绪` / `TTS 未就绪` /
     `[voice] 不分句` / `情绪 → style_caption`；不要盲目换后端；
   - 聊天回日文/怪语言：看 `A_`/`soul.md` 与 `_data/logs` 的翻译行；检查人设与翻译配置；
   - 显存不足：一次只跑一个 TTS 服务（8088 或 9881 或 GSV 9880）；8 GB 卡 V5 约 5 GB；
   - 设置保存不生效：`[settings.saved]`、`pet.ready`；TTS 配置需重启；
   - 测试偶发：`test_fit_race_s2`、`test_tts_recovery`、`test_act_s2` 已知时序 flake，单跑确认。
4. 日志/审计规则：运行日志只落文件不显示 UI；每轮写 `docs/PROGRESS.md` + `tools/ops_log.py`；
   日志自动清理 14 天/256MB；操作审计 90 天；用户操作日志 30 天（见 `docs/USER-ACTION-LOG.md`）。

---

## 9. 已知问题 / 下一步优先级

1. **TTS 真机验收**：设置窗「测试连接」对真实 8088；整段合成 + 气泡/口型/打断；听感对比
   （happy/shy/sad 等 caption；训练审阅后的组合）。
2. **全量回归**：**先停 V5（或确认显存）再跑** `tools/run_all_tests.py`；当前 73 项规模，上次全量
   70/70 是 12-14。
3. **S8 双端**：未开工，先让用户拍板依赖。
4. **公开发布**：本地 main 领先 12 commit 未推；新 TTS 版本发版需用户决定版本号/是否公开模型；
   Irodori 模型/服务端 Release 大文件由用户上传。
5. 旧的 P1 UI 项（聊天卡片/头像/时间戳、dark 主题、窗口几何持久化等）仍未做；Qt 设置向导被用户延后；
   `live_event_242_ur` 原生崩溃只有 guard 兜底。

---

## 10. 不能忘的用户偏好 / 纪律

- 中文回复；先排查、再改；**不夸大“已修好”**，贴日志/测试原样输出。
- 每轮写 `docs/PROGRESS.md`；项目操作写 `tools/ops_log.py`（`_data/ops/`）。
- UI 运行日志不显示给用户；运行日志只落文件；会话消息才给用户看。
- 不擅自动 `resources/models/**`、`resources/audio_reference/**`、`config.json`、用户数据、
  `D:\Irodori-TTS-5`、`D:\Irodori-TTS-4`、`D:\Irodori TTS Desktop`、`D:\mashiro dsh`。
- 不在用户机器上随便起停 GSV/TTS（8 GB 显存，起前问；停服务也先确认不是用户在用）。
- agent **不 git add/commit/push**（除非用户明确让某个 agent 打包，仍不碰 git）；首脑统一审 diff/提交。
- 不覆盖用户未保存改动；commit 前看 `git status`/diff；未明确要求不 push、不删旧 Release。
- **预览包节奏（2026-12-16 用户明确）**：**之后每次修复/更新都重打新的本地预览包**（`dist\eval\MashiroPet-<ver>`）便于本地验收；私有本地构建流程见本机 `_data/private-notes`（不入库）。
- 公开/本地分开：`dist\eval\MashiroPet-1.2.0-ui-preview12` 含本地配置/记忆库/74 套模型，
  **不可外传**；公开上传用 `dist\release` 的干净骨架（本轮已清预览 zip，只剩 v1.2.0 发布包）。

---

## 11. 本轮清理记录（2026-12-16）

- 释放 **25.5 GB + 1.5 GB（剩余 pyi 临时）≈ 27 GB**；D: 剩 **61.4 GB**。
- 删除：
  - `_data\irodori-run`（**v4 工作副本 11.3 GB**；原 `D:\Irodori-TTS-4` 仍在，可重建）
  - `_data\irodori-run5\models\mashiro_v5_lora5000`（4.5 GB；主项目与 1500 副本保留）
  - `_data\release-archive`（1.0.0–1.0.4 旧 zip 0.94 GB）
  - `_data\tts-capture`、`_data\smoke-preview6`、`_data\models-74-package`、`_data\tmp-*`、
    全部 `_data\pyi*`（含 pyi10–19）
  - `dist\eval\MashiroPet-1.2.0-ui-preview{8,9,10,11}`（保留 `MashiroPet-1.2.0` 与 `preview12`）
  - `dist\release\MashiroPet-1.2.0-ui-preview{9,10,11,12}-win64-portable.zip`（保留 v1.2.0 发布资产）
- **未动**：`D:\Irodori-TTS-5`、`D:\Irodori-TTS-4`、`D:\Irodori TTS Desktop`、
  8088 服务、`config.json`、`_data\logs`、`_data\test-runs`。
- 注意：删了 v4 工作副本后，`tts.backend=irodori`（9881）没有本地服务；要回 v4 需从原目录重建。
  删了 `_data\tts-capture` 的抓包副本（含一份本地 config/DB 拷贝）——旧实验产物，需要复现时重新抓包即可。

---

## 12. 接手第一个小时清单

1. `git status --short`、`git log --oneline -12`、`git rev-list --count origin/main..main`；
2. 读 `docs/PROGRESS.md` 顶部 5 条 + 本文件 §3/§5/§7/§9；
3. 看 `curl http://127.0.0.1:8088/health`（是否在跑、`checkpoint` 是否 lora1500；**不要随便起停**）；
4. 跑全量测试（**先确认显存/停 V5**；若不能停，先跑定向 `test_voice_*`、`test_settings_tts_s6`）；
5. 问用户当前优先级（TTS 听感验收 / 全量回归 / 公开发版 / S8），不要自己开新战线；
6. 开工前在 `docs/PROGRESS.md` 顶部追加本轮记录，操作写 `tools/ops_log.py`。
