# HANDOFF · 下一任首脑交接（2026-12-07）

> 接手人先读这一份，再读文末「开工阅读顺序」。本文件写在 `D:\MashiroPet` 仓库内，
> 与 `docs/PROGRESS.md` 一起构成当前事实源。**旧交接 `docs/HANDOFF.md` / `docs/HANDOVER-LEAD.md`
> 是 2026-11 的历史资料，路径和状态都已过时，只能当背景，不要当现状。**

---

## 0. 一句话现状

MashiroPet 已是可日常运行的 PySide6 host + Qt/Live2D pet 双进程应用；**v1.2.0 已发 GitHub Release**（2026-12-08）。
当前仓库在 `main` 上，写此节时比 `origin/main` **领先 18 个本地 commit**（含本交接这次校正提交为 19；
以后每提交一次都 +1，以 `git rev-list --count origin/main..main` 为准；尚未 push），最新一轮是 UI P0/P1 +
设置换装 + 日志基础设施。最新本地预览包是 **`dist/eval/MashiroPet-1.2.0-ui-preview8`**（74 套服装），
**不是** GitHub 发布版；GitHub 最新 Release 为 `v1.2.0`（2026-12-08）。

---

## 1. 接手后先确认的硬事实（以命令输出为准）

```powershell
cd D:\MashiroPet
git status --short          # 应只有 friend_research_20261129_v2.zip 未跟踪
git log --oneline -8
git remote -v               # origin = https://github.com/mashirok015-eng/MashiroPet.git
.\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py --md _data\handoff-regression.md
```

- HEAD（写此节时）：`46c31f5`（docs: 交接说明 ahead 以命令为准）；每次提交都会变，以 `git log` 为准。
- 全量回归最近一次：**68/68 PASS**（`_data/round16-regression-budget.md`）。
- 环境：Windows，项目 venv：`D:\MashiroPet\.venv\Scripts\python.exe`（3.12）。
- **不要用 DSH 共享解释器**（缺 PySide6/lupa），只用项目 venv。
- 不要改 `D:\mashiro dsh`；本项目在 `D:\MashiroPet`。

---

## 2. 开工阅读顺序（按这个顺序，不要从几百 KB 的 progress 开始）

| 顺序 | 文件 | 读什么 |
|---|---|---|
| 1 | **`docs/PROGRESS.md`** | 最新在顶部；看 2026-12-07 的 UI/换装/日志几条，含“下一步/来源” |
| 2 | **本文件** | 交接、九工作流、排查、派活、GitHub 发布 |
| 3 | `docs/ARCHITECTURE.md` | §0 一页看懂、§3 进程/线程、§4 模块地图、§17 变更流程 |
| 4 | `docs/contracts.md` + `shared/contracts.py` | 总线消息、`PROTOCOL_VERSION=3`、字段/枚举/RANGES |
| 5 | `docs/TASKS.md` + `docs/task-cards.md` | 九工作流的目标、文件所有权、硬红线 |
| 6 | `docs/CHANGELOG.md` | 已发布版本历史；当前顶部有 `Unreleased` UI preview8 |
| 7 | `README.md` | 用户视角能力/安装/发布；有 PROGRESS/CHANGELOG 入口 |
| 8 | `docs/design-ui-console.md` + `docs/acceptance-ui.md` | UI 规格/验收；当前 UI 工作的直接依据 |
| 9 | `docs/BOARD.md` / `docs/HANDOFF.md` / `docs/HANDOVER-LEAD.md` | **历史流程/旧状态，只作背景**；BOARD 最后更新停在 2026-11-20，不能当现状 |
| 10 | `docs/九维评测-现状与改进计划.md` §11 | 版本级九维评分/改进方向；发版时更新 |

UI 相关的专项文档：`docs/design-ui-console.md` §2/§4/§6、`docs/acceptance-ui.md` §4。

---

## 3. 项目的“九个分支工作区”怎么划

> **重要：这里的“分支”是九个逻辑工作流/会话，不是九个 Git branch。**
> 当前仓库只有 `main` 一个 Git 分支；不要为了“对齐”去建九个 Git 分支或九个 worktree。
> 九工作流来自 `docs/TASKS.md` §2 与 `docs/task-cards.md` §2/§4；文件所有权是硬边界。

| # | 工作流 | 负责范围（独占写入） | 当前状态/备注 |
|---|---|---|---|
| 1 | **S1 控制/架构** | `shared/**`、`docs/ARCHITECTURE.md`、`docs/TASKS.md`、`docs/contracts.md`、`docs/HANDOFF.md`、发布/版本裁决 | 现任首脑；契约改动必须 `PROTOCOL_VERSION += 1` + 用户同意 |
| 2 | **S2 载体/pet** | `pet/**`（`pet/main.py`、`window.py`、`act.py`、`lip.py`、`bubble.py`、`render/**`、`third_party/**`） | 已交付；换装/重裁/崩溃回退、`model3` 扫描都在这条线 |
| 3 | **S3a 听** | `host/voice/{capture,kws,vad,asr,service_listen}.py`、`selfcheck_s3a.py` | 功能已验收；真麦人肉验收仍是遗留项 |
| 4 | **S3b 说** | `host/voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py`、`selfcheck_s3b.py` | 功能已验收；GSV 9880 外部服务 |
| 5 | **S4 大脑/记忆** | `host/brain/**`、`host/memory/**`；`resources/characters/**` 只许末尾追加 | 对话闭环、记忆库 v2 已交付 |
| 6 | **S5 感知/主动** | `host/senses/**`、`host/proactive/**`、`resources/senses/app_map.json`、`resources/proactive/rules.json` | M4 阶段 1+2 已交付；阶段 3 视用户 |
| 7 | **S6 UI/集成** | `host/main.py`、`host/ui/**`、`resources/index/model_index.json`、打包/更新 | 当前主战场：UI P0、控制台、设置换装、日志/审计 |
| 8 | **S7 语音卫生** | `host/voice/tts_text.py` + 人设**末尾追加** | 延后；只作用于朗读轨，不要重写人设 |
| 9 | **S8 双端/手机** | `host/companion/**` + `host/ui/pairing.py` | **未开工**；不要自己发明协议，按 `ARCHITECTURE.md` §18 |

**共享只读**：`shared/**`（只有 S1 写）、`resources/models/**`、`resources/audio_reference/**`、
`resources/characters/**`（S4 追加 / S7 末尾追加）、`tests/test_contracts_schema.py`、
`tests/test_bus_roundtrip.py`、`tests/m0_smoke.py`（回归基线，只有首脑改）。

**边界冲突处理**：
1. 先看 `docs/task-cards.md` §2 的 owner；
2. 要越界先在 `docs/progress-<会话>.md` 的「卡在哪」写申请，**不要直接改别人的文件**；
3. 契约要变：S1 拍板 → 改 `shared/contracts.py` + `docs/contracts.md` + 版本号 + 通知受影响工作流；
4. UI 的 `host/ui/app.py` 是集成汇合点，**同一时间只让一个 agent 改**。

> 如果你确实想用 Git 分支做长线隔离：只给**当前实际要并行开发**的工作流开分支/worktree，
> 不要一次开九个；`resources/models` 是 junction，worktree 里模型路径很容易坏。

---

## 4. 出了问题怎么排查（先证据，后改代码）

### 4.1 通用三步

1. **确认实际运行的版本/路径**：`Get-Content VERSION`（便携包）或 `git log -1`（源码）；
   不要拿旧预览包的日志解释新代码。
2. **看运行日志**：`_data/logs/run-*.log`（UTF-8，最新一个）；pet 异常看
   `pet-*.err.log`、`pet-crash-*.log`；控制台输出不是事实源，日志文件才是。
3. **看操作审计**：`_data/ops/ops-YYYYMMDD.jsonl`（最近改了什么/build/clean），配合 `git log`。

### 4.2 常见症状 → 先查哪里

| 症状 | 先查 | 判据/处理 |
|---|---|---|
| 起不来/闪退 | `_data/logs/run-*.log`、`pet-*.err.log`、`pet-crash-*.log` | LuaJIT `require("ffi")`、`lupa`、模型清单、PySide6 缺失；先跑 `python pet/selfcheck.py` |
| 模型消失/贴图错 | `[pet] 子进程异常退出 code=`、`pet-crash-*.log`、`active_costume` | 0xC0000005 多为 pet 原生崩溃；当前 watchdog 第二次崩溃会回退 `casual`；贴图错要区分“右键换装也错”还是仅设置路径错 |
| 设置保存不生效 | `[settings.saved]`、`pet.ready`、`pet.model.set` | 设置写 config 是事务写；服装保存现在会发 `pet.model.set(costume)` 并走 `_switch_costume`；看是否 `pet_not_ready` |
| 服装列表缺项 | `pet.modelinfo.list_costumes` vs 设置 `costume_options` | 只枚举含 `model.json` 或 `*.model3.json` 的目录；`.zst` 归档不在列表，需另开安装/枚举任务 |
| 聊天无回复 | `run-*.log` 的 `[brain]`/`[turn]`/LLM 错误 | 看 API key/网络/模型；LLM 失败不一定杀 UI |
| 语音不出声 | GSV `127.0.0.1:9880`、`voice.*` 日志 | 服务未起/权重未设/参考音频缺失；先 `--no-tts` 验证纯文字 |
| 记忆库空白/慢 | `run-*.log` 的 `[memory]`；`data/mashiro.db` | 记忆读取在 asyncio 线程，Qt 主线程不许 await；空态/加载态是正常 |
| 测试偶发失败 | 单跑该测试 | 已知 flake：`test_fit_race_s2`、`test_tts_recovery`、`test_act_s2`（高负载时序）；单独重跑通过即可，不要先改产品代码 |
| 日志太多/找不到 | `_data/logs`、`_data/ops` | 启动自动清 14 天/256MB；操作审计 90 天；`tools/ops_log.py` 查/写 |

### 4.3 日志/审计规则（用户明确要求）

- **运行日志只给机器判读**，UI 不显示；会话消息才给用户看。
- 每轮开发进展写 `docs/PROGRESS.md`（日期/版本或预览号/commit/验证/下一步/来源）。
- 每次项目操作（改代码/构建/发布/清理）用：
  ```powershell
  .\.venv\Scripts\python.exe tools\ops_log.py --action ui.fix `
    --target "host/ui/settings.py" --result ok --note "..."
  ```
- 运行日志清理：`host/logging_setup.py::prune_logs`，默认 **14 天 / 256MB**；
  环境变量 `MASHIRO_LOG_KEEP_DAYS` / `MASHIRO_LOG_MAX_MB` 可覆盖；当前日志永不删。
- 操作审计：`_data/ops/ops-YYYYMMDD.jsonl`，默认 **90 天**。
- 用户操作日志：`_data/user-actions/user-actions-YYYYMMDD.jsonl`（换装/设置保存/控制台预览/发消息等
  **元数据**，不含正文/密钥，保留 30 天）。用户反馈问题时让他把当天这份 + `run-*.log` 一起给你，
  见 `docs/USER-ACTION-LOG.md`。

---

## 5. 如何开智能体分管九条工作流

### 5.1 原则

1. **一个 agent 只拿一条工作流的一个明确切片**，不要“你负责整个 UI”。
2. 先给 **文件所有权 + 禁改清单 + 验收命令**；不给边界就会互相覆盖。
3. 独立工作流可并行；共享汇合点（`host/ui/app.py`、`shared/contracts.py`、`host/main.py`）串行。
4. Agent **不 commit、不打包、不 push**；由首脑审 diff、跑全量、统一提交。
5. 需求含糊（例如控制台 10 秒恢复目标）先问用户，不要猜。

### 5.2 可直接复制的派活模板

```text
你是 <工作流，如 S6-ui-settings>。仓库 D:\MashiroPet。
先读：docs/PROGRESS.md（最新在顶部）→ docs/task-cards.md 你的卡 →
docs/contracts.md 相关节 → 目标文件。
只改：<精确文件/目录>。禁改：shared/**、host/** 其它目录、resources/**、tests 别人的文件。
不要 git commit / 打包 / push；不要改 D:\mashiro dsh。
任务：<一句话目标 + 具体行为 + 验收标准>。
必须：跑 <测试命令>，报告「改了什么/测试原样输出/风险/未做」。
含糊点先问，不要猜。
```

### 5.3 建议的并行组合

- **UI 批次**：`ui-settings`（settings.py）、`ui-console`（console.py + chat 导航）、`ui-memory`（memory.py）可并行；
  `ui-integration` 负责 `app.py` 接线，必须最后串行。
- **pet/换装**：`pet-costume` 独占 `pet/**`；UI 不要同时改 `app.py` 的换装接线。
- **语音**：S3a/S3b 严格按 `host/voice/` 文件表拆；不要互相碰 `service.py`。
- **S5/S4**：各自目录独立，可并行；涉及 `resources/*.json` 时先确认 owner。
- **S8**：未开工，先让用户拍板 M6/4 项依赖，再派。

---

## 6. GitHub 上传 / 发版（这部分必须谨慎）

### 6.1 当前远端与版本（2026-12-07 核实）

- remote：`https://github.com/mashirok015-eng/MashiroPet.git`（与 `git remote -v` 一致）
- 最新 GitHub Release：**v1.2.0**（<https://github.com/mashirok015-eng/MashiroPet/releases/tag/v1.2.0>，
  2026-12-08 发布，9 个资产：便携 1.2.0、模型包 1.1.0（zip/zst/manifest）、INSTALL-GUIDE、RELEASE-NOTES、SHA256SUMS、LICENSE、NOTICE）。
  语音包未变化、未重复上传（沿用 v1.0.0）；SHA256SUMS 仍保留其哈希。
- 本地 `main` 比 `origin/main` 领先，**不要默认 push**；先 `git log --oneline origin/main..main` 看内容，问用户是否推。
- 本地预览包 `1.2.0-ui-preview8` 只是评测包，**没有 tag、没有 Release**。
- ⚠️ `docs/GITHUB-RELEASE-GUIDE.md` 是 v1.0.0 时代写的（建仓/首次发布教程），其中 `v1.0.0` 和
  一键脚本默认参数**已过时**；只作首次建仓参考，现状以本节为准。它仍被 `release_preflight.py`
  的文档口径检查引用，改它要保留 `tag 递增`/`同版本不替换`/`旧版保留`/`docs/ROLLBACK.md`/`release_preflight.py` 这些词。

### 6.2 只推代码（不发布）

```powershell
cd D:\MashiroPet
git status --short
git log --oneline origin/main..main
# 全量测试通过后
git push origin main
```

- 不要 `git add -f config.json`、`_data/`、`resources/models_patched/`、`resources/tts/models/`、`.venv/`。
- 当前唯一的未跟踪文件应是 `friend_research_20261129_v2.zip`（不要提交）。
- 如果用户没明确说“推”，**只本地 commit，不 push**。

### 6.3 发新版本（v1.2.0 或更高）

正确顺序：**提交 → 构建/stage → 更新校验和与说明 → 更新九维现状 → 解压到 dist\eval\ 冒烟 →
打 tag → 预检 exit 0 → 推 main+tag → 上传 → 核对**。（顺序反了预检必 FAIL，见第 7 步。）

1. 定版本号：**不要手写 `VERSION`**——它是 `packaging/stage_portable.ps1` 写进便携包根目录的
   marker（该脚本写 `VERSION` 那一步），由 `-Version` 参数决定。要改的是 `CHANGELOG.md`、
   `dist/release/RELEASE-NOTES.md`，必要时 README/文档。
2. 构建 PyInstaller：
   ```powershell
   .\.venv\Scripts\pyinstaller.exe --noconfirm --clean `
     --distpath dist\portable --workpath _data\pyi-release\build packaging\MashiroPet.spec
   ```
   （若 PyInstaller 报 AST/缓存错误：清 `__pycache__` 和 `%LOCALAPPDATA%\pyinstaller` 再跑；这是本项目踩过的坑。）
3. 打包（`-Version` 同时决定 zip 名和包内 `VERSION`）：
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\stage_portable.ps1 -Version "1.2.0"
   ```
4. 更新 `dist\release\SHA256SUMS.txt` 与 `RELEASE-NOTES.md`。注意 `dist\release` 现在同时躺着
   `MashiroPet-1.1.0-win64-portable.zip`、`MashiroPet-1.2.0-ui-preview8-win64-portable.zip` 和
   `release_receipt.json`；**SHA256SUMS 只列本次要发布的文件，别把旧包/预览包混进去**。
5. **更新九维现状（用户明确要求，每次版本更新必做）**：在 `docs/九维评测-现状与改进计划.md`
   §11 追加 `### 11.x v<版本>（日期）`，逐维写：分数、现状、本版变化、证据、未复评项。
   规则见该文件 §11 顶部的「维护规则」；同时在 `docs/CHANGELOG.md` 补本版条目。
6. **解压一份到 `dist/eval/`（用户明确要求）**：把刚构建的便携包解压成**新目录**
   `dist\eval\MashiroPet-<版本>`，跑一次冒烟：
   ```powershell
   .\dist\eval\MashiroPet-<版本>\MashiroPet.exe --ui --spawn-pet --seconds 10
   ```
   看该包 `_data\logs\run-*.log` 有 `[ui] 启动完成`，且 `[pet] 子进程已退出 code=` 不是 0xC0000005。
   **注意**：便携 zip 里**没有 `config.json`**（只有 `config.example.json`，默认 `models.active_costume=casual`）。
   `dist/eval/<版本>/config.json` 是**首次运行时生成的运行时状态**，会记住上次手动换的服装；
   所以冒烟必须解压到**全新目录**，不要复用已有 eval 目录——否则测的是别人的游玩现场，不是包本身。
7. **先打 tag，再跑预检**（预检会校验 `git tag <tag>` 指向 HEAD；先跑后打必 FAIL）：
   ```powershell
   git tag v1.2.0
   .\.venv\Scripts\python.exe -X utf8 tools\release_preflight.py --tag v1.2.0
   ```
   版本号也可用 `--version 1.2.0` 显式给（默认从便携 zip 文件名推断）。
   当前 `dist\release` 是 v1.1.0 的产物、HEAD 已领先它很多提交，**不重新 tag 直接跑会因 `git_tag` FAIL**——
   这是预期行为，不要用 `--skip-git` 掩盖；`--skip-git` 只用于纯打包自检。
   预检必须 **exit 0**，并确认 `release_receipt.json` 里 `"ok": true`。它会校验 SHA256、tag/HEAD、
   zip 是否含版权模型/音频/密钥、manifest/license、发布文档口径。
8. 推代码和 tag（**用户明确说要推才推**）：
   ```powershell
   git push origin main
   git push origin v1.2.0
   ```
9. 上传 Release（**推荐网页**，原因见 6.4）：便携 zip、模型包 `.modelpkg.zip`/`.zst` + manifest、
   语音包 + manifest（**仅本版语音有变化时才传**；v1.1.0 的先例是不传）、`INSTALL-GUIDE.md`、
   `RELEASE-NOTES.md`、`SHA256SUMS.txt`、LICENSE、NOTICE。
10. 发布后核对：Release 页资产与本版实际一致、`SHA256SUMS.txt` 对得上、更新器能查到 latest。

**为什么默认不用 `_data\upload_release.ps1`**（读源码核实，2026-12-07）：
- 默认 `-Tag v1.0.0`、Release 名写死 "v1.0.0"；不显式传 `-Tag` 会发错版本；
- 预检**硬编码**要求 `mashiro-models-1.0.0.modelpkg.zip`、`mashiro-voice-1.0.0.voicepkg.zip`、`SHA256SUMS.txt` 存在；
- **会把 `dist\release` 下所有文件都当资产上传**（含 1.1.0 旧 zip、preview8 zip、`release_receipt.json`）；
- 默认还会 `git push -u origin main`、push tag，并改写 origin URL——等于自动 push，没有二次确认。
→ 真要用：先 `-DryRun` 看计划，显式传 `-Tag v1.2.0`，把旧包/预览包移出 `dist\release`；否则走网页上传。

### 6.4 认证/安全

- `gh` **未安装**（已核实）。本机当前**没有存任何 token**（`git config` 无 `http.extraheader`，环境无 `GITHUB_TOKEN`）。
- **优先网页上传，全程不需要 token**——最省事、最不容易泄露。
- 必须用脚本时：
  - 用环境变量而不是命令行参数：脚本默认读 `$env:GITHUB_TOKEN`；`-Token "..."` 会留在 PowerShell 历史和进程列表里；
  - 细粒度 PAT，只勾目标仓库 **Contents: Read and write**；只有 `-CreateRepo` 才需要 Administration；
  - 用完立即 `Remove-Item Env:GITHUB_TOKEN`，并在 GitHub **revoke**；**不要复用任何旧 token**，
    也不要把它写进对话/文件/截图/命令历史。
- 不要移动/覆盖已发布 tag；同版本不替换资产（会破坏已分发的 SHA256SUMS）；发现问题升版本，旧 Release 保留。
- 模型/音频/贴图是版权素材，**不要进 git**；公开 Release 是否上传素材由用户决定。

---

## 7. 当前已知问题 / 下一步优先级

1. **P1 UI**（S6）：聊天消息卡片/头像/时间戳/hover 复制；左栏状态实时化；dark 主题跟随；
   窗口几何/滚动位置持久化；Toast/Ctrl+K/诊断面板；设置只对服装/静音做了运行期 apply，
   LLM/TTS 仍提示重启。
2. **设置换装**：已改为右键同款 `_switch_costume`，但需用户实机切 2–3 套验证；
   若某套仍贴图错/崩，记录 slug + `pet-crash-*.log`，不要先改渲染器。
3. **`live_event_242_ur` 等原生崩溃**：watchdog 第二次崩溃回退 `casual` 只是兜底，根因未彻底修；
   需要单套模型复检/黑名单。
4. **S3a 真麦**：SenseVoice 真麦验收仍是唯一遗留人肉项。
5. **S8 双端**：未开工；先让用户拍板 M6。
6. **v1.2.0 发布**：UI preview5 已可用；是否发正式版、是否公开模型包，问用户。

---

## 8. 不能忘的用户偏好/纪律

- 中文回复；先排查、再改；不夸大“已修好”，贴日志/测试原样输出。
- 每轮写 `docs/PROGRESS.md` + `tools/ops_log.py`；来源要能复核（文件/commit/日志/截图）。
- UI 操作日志不显示给用户；运行日志只落文件；会话日志才是用户看的。
- 不擅自动 `resources/models/**`、`resources/audio_reference/**`、`config.json`、用户数据。
- 不在用户机器上随便起停 GSV；测试优先 offscreen，避免弹窗。
- 不覆盖用户未保存的改动；commit 前看 `git status`/diff。
- 不在没被要求时 push GitHub 或删除旧 Release。

---

## 9. 接手第一个小时清单

1. `git status --short`、`git log --oneline -8`、`git remote -v`；
2. 读 `docs/PROGRESS.md` 顶部 3 条 + 本文件 §3/§6；
3. 跑全量测试；失败先单跑，区分 flake；
4. 启动最新预览包做一次冒烟：
   ```powershell
   cd D:\MashiroPet\dist\eval\MashiroPet-1.2.0-ui-preview5
   .\MashiroPet.exe --ui --spawn-pet --seconds 10
   ```
   看 `_data/logs/run-*.log` 是否有 `pet.ready`/`启动完成`；
5. 问用户当前优先级（P1 UI / 换装复验 / v1.2.0 发布 / S8），不要自己开新战线；
6. 开工前在 `docs/PROGRESS.md` 顶部追加本轮记录，操作写 `tools/ops_log.py`。
