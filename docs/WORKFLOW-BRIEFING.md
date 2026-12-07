# 九工作流接管简报（2026-12-07）

> 本文是九个逻辑工作流的「谁写哪里 + 现在什么状态 + 第一个切片」速查表，**不是 Git 分支说明**。
> 仓库只有 `main` 一个分支；所谓「分支工作区」是九个会话/工作流，见 `docs/HANDOFF-NEXT-SESSION.md` §3。
>
> 数据来源：8 个只读智能体各自实读本工作流文档与代码（2026-12-07，HEAD `b5d4d45`），
> 加上本 agent（S1）对 4 条关键结论的复核。**未验证的条目都标了「报告」**，标「已复核」的是我亲自跑过的。
>
> 纪律：接管者只读熟悉阶段**不改任何文件**；要改先按 §5 派活，交付走 `docs/task-cards.md` §5 的五段格式。

---

## 0. 一页速查

| # | 工作流 | 独占写入 | 一条验证命令 |
|---|---|---|---|
| S1 | 控制/架构（本 agent 兼） | `shared/**`、`docs/ARCHITECTURE.md`、`docs/TASKS.md`、`docs/contracts.md`、发布裁决 | `python -m shared.contracts` → `PROTOCOL_VERSION = 3` |
| S2 | 载体/pet | `pet/**` | `python pet/selfcheck.py --report` |
| S3a | 听 | `host/voice/{capture,kws,vad,asr,service_listen}.py` | `python tests/test_voice_asr_s3a.py` |
| S3b | 说 | `host/voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py` | `python tests/test_voice_gsv_s3b.py`（68 条） |
| S4 | 大脑/记忆 | `host/brain/**`、`host/memory/**` | `python tests/test_brain_s4.py`（55 条） |
| S5 | 感知/主动 | `host/senses/**`、`host/proactive/**`、`resources/senses/app_map.json`、`resources/proactive/rules.json` | `python tests/test_proactive_s5.py`（实跑 36/38，见 §3.5） |
| S6 | UI/集成（主战场） | `host/main.py`、`host/ui/**` | `python tests/test_ui_s6.py`（86 条） |
| S7 | 语音卫生（延后） | `host/voice/tts_text.py` + 人设末尾追加（**与 S3b 双归属，见 §2**） | 无独立验收，见 §3.7 |
| S8 | 双端/手机（未开工） | `host/companion/**`、`host/ui/pairing.py` | 需要补（零实现） |

解释器一律用 **`D:\MashiroPet\.venv\Scripts\python.exe`**；不要用 DSH 共享解释器（缺 PySide6/lupa）。

---

## 1. 文件所有权

### 1.1 谁独占写

按 `docs/task-cards.md` §2.1/§2.3，与本轮实读对齐：

- **S1**：`shared/**`、`docs/ARCHITECTURE.md`、`docs/TASKS.md`、`docs/contracts.md`、`docs/HANDOFF.md`、`docs/task-cards.md`、发布/版本裁决。
- **S2**：`pet/**`。注意卡面列的 `pet/lip.py`、`pet/pixel_fallback.py` **实际不存在**（口型在 `pet/bridge.py`，无渲染回退在 `pet/render/stub.py` + host 侧兜底）。
- **S3a**：`host/voice/{capture,kws,vad,asr,service_listen}.py` + `selfcheck_s3a.py` + `tests/test_voice_asr_s3a.py`。
- **S3b**：`host/voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py` + `selfcheck_s3b.py` + `tests/test_voice_gsv_s3b.py`。
- **S4**：`host/brain/**`、`host/memory/**`；`resources/characters/**` **只许末尾追加**。
- **S5**：`host/senses/**`、`host/proactive/**`、`resources/senses/app_map.json`、`resources/proactive/rules.json`。
- **S6**：`host/main.py`、`host/ui/**`；打包/更新（`packaging/**`、`host/update.py`）按交接追加给它。
- **S7**：`host/voice/tts_text.py`（与 S3b 冲突）+ 人设**末尾追加**。
- **S8**：`host/companion/**`、`host/ui/pairing.py`（与 S6 的 `host/ui/**` 冲突）。

### 1.2 只读红线（谁都别写）

`shared/**`（只有 S1）、`resources/models/**`、`resources/audio_reference/**`、
`resources/characters/**`（S4 追加 / S7 末尾追加）、`docs/ARCHITECTURE.md`、`docs/TASKS.md`、
`docs/contracts.md`、`tests/test_contracts_schema.py`、`tests/test_bus_roundtrip.py`、`tests/m0_smoke.py`、
`config.json`、`_data/**`、`host/voice/service.py`（**冻结接缝**：只有两个 Protocol，谁都不许塞实现）。

### 1.3 所有权表漏登的文件（本轮实测，S1 临时裁定）

`docs/task-cards.md` §2.1 没写这些文件的 owner，但实际天天有人改。为避免打架，本轮先裁定，**用户可改**：

| 文件/目录 | 临时 owner | 理由 |
|---|---|---|
| `host/integrate.py`（约 2900 行） | **S6**，其他人只读 | host↔pet↔UI 编排汇合点；`app.py` 依赖它 20+ 钩子；S2/S3/S5 只读 |
| `host/update.py`、`host/logging_setup.py` | S6 | 更新器/日志属于集成与打包 |
| `resources/proactive/topics.json` | S5 | 已在 `0790c45` 入库，内容属主动话题 |
| `host/voice/asr_sensevoice.py` | S3a | 被 `service_listen` 直接 import，属「听」的实现 |
| `tools/**` | S1 | 验收/发布工具；`tools/senses_watch.py` 由 S5 维护内容但归 S1 |

> 裁定原则：**宁可按「集成」归 S6，也不留无主文件**。任何人要改这些文件，先在 `docs/progress-<会话>.md` 写申请。

---

## 2. 碰撞矩阵（谁会撞谁）

| 汇合点 | 谁在用 | 规则 |
|---|---|---|
| `host/ui/app.py`（1624 行） | S6 全部 UI 切片 + S8 配对页挂载 | **同一时间只许一个 agent 改**；UI 批次必须串行收口 |
| `shared/contracts.py` + `docs/contracts.md` | 全体 | 只有 S1 写；字段/消息变动必须 `PROTOCOL_VERSION += 1` + 用户同意 |
| `host/main.py` | S6；S8 的 companion server 启停也要挂这里 | S8 只能提申请，不能自己改 |
| `host/integrate.py` | S2/S3a/S3b/S4/S5/S6/S8 都依赖 | 按 §1.3 归 S6；其他人只读 |
| `host/voice/tts_text.py` | **S3b 与 S7 双归属** | 见下 |
| `resources/characters/**` | S4 末尾追加、S7 末尾追加 | 同一时间只许一人追加；改人设会改 system 首段指纹 |
| `pet/modelinfo.py` | S2 写，S6 设置下拉/右键菜单同源读 | 改枚举口径会同时影响两端（`002d388` 就是为此修的） |
| `tests/test_ui_s6.py` / `test_ui_accept_s6.py` / `test_chat_ui_v110.py` | S6 内部多个 P1 切片 | 谁先改谁定基线；`test_ui_accept_s6` 有边界断言（`protocol_version_is_3`、`ui_app_no_sqlite`） |
| `host/voice/service.py` | 冻结 | 谁都别动，改它=改契约 |

**`tts_text.py` 双归属的裁定**：`docs/task-cards.md` §2.3 把 `tts_text.py` 划给 S3b，§4 的 S7 卡又声明拥有它。
现状是 `tts_text.py` 的 `ENABLED=True` 且规则已填（S3b 已用）。因此：**日常归 S3b；S7 只能等 S3b 冻结朗读层后、由 S1 明确交棒再动**，且不得改人设正文，只许末尾追加。

**`host/ui/pairing.py` 双归属**：§2.1 把 `host/ui/**` 独占给 S6，S8 卡又允许 S8 写 `pairing.py`。
裁定：文件归 S8，但**在 S6 的 `app.py` 里挂载入口必须由 S6 做**。

---

## 3. 各工作流简报

### 3.1 S1 · 控制/架构（本 agent 兼）

- **现状**：HEAD `b5d4d45`，领先 `origin/main` 19 个提交（未 push）；最近一次全量回归 63/63（`_data/preview5-regression.md`，HEAD `d45c847`，之后只动了 docs）；GitHub 最新 Release `v1.1.0`。
- **独占**：`shared/**` + 架构/契约/任务文档 + 发布裁决。
- **第一个切片**：无（等用户拍板优先级：P1 UI / 换装复验 / v1.2.0 发布 / S8）。
- **撞车**：所有契约变动、所有跨工作流 owner 争议。
- **文档出入**：`docs/task-cards.md` 仍写「契约 v2 冻结」，实际 `PROTOCOL_VERSION = 3`；`ARCHITECTURE.md` 多处仍是 WebSocket 时代描述与 `D:\mashiro dsh\app` 旧路径。

### 3.2 S2 · 载体/pet

- **现状**（报告）：双模式可跑（GUI / `--no-gui`），契约面齐全（`pet/bridge.py:483` 分派 11 类消息，`welcome` 后重发 ready）。实跑证据：`pet.ready format=moc 37 动作/11 表情/15 组`，`pet.action(smile)` 有 `pet.motion.finished` 回执。
- **独占**：`pet/**`，移植件改 `docs/port-notes.md`。
- **第一个切片**：给 `pet/main.py` 的 `_enable_crash_log` 先写身份头（时间/argv/character/costume/model_path/渲染器）再注册 `sys.excepthook`——当前 `pet-crash-*.log` **全是 0 字节**，崩了也查不出是哪套服装。
- **撞车**：`_switch_costume` 与 S6 设置保存共用；`pet/modelinfo.py` 与设置下拉同源；`window.py` 几何/置顶与 S6 交叉。
- **文档出入**：卡面的 `pet/lip.py`、`pet/pixel_fallback.py` 不存在；`selfcheck.py` docstring 说 `--profile/--soak` 未接，实际已实现；`pet/main.py` docstring 还写「没有真窗口、渲染器是 Stub」。
- **值得注意**：13 个近期 run 日志都在 `pet.ready` 后约 5.6 秒以 `WinError 64` 断连，crash 日志为空 → **无法判断是否 0xC0000005**。

### 3.3 S3a · 听

- **现状**（报告）：capture（16k/mono/float32、512 块=32ms）+ KWS（sherpa-onnx）+ VAD（silero）+ ASR（faster-whisper 常驻，另有 `asr_sensevoice.py` 走 GGUF 子进程）+ `service_listen` 状态机，链路自洽；历史 `tests/test_voice_asr_s3a.py` 36/36。
- **第一个切片**：给 `selfcheck_s3a.py --mic` 加 `--backend {faster-whisper,sensevoice,stub}`。原因：脚本只用代码默认的 faster-whisper，但 `resources/asr/` **没有 faster-whisper-small**，现在 `--mic` 启动即抛 `AsrError`，**SenseVoice 真麦验收用现有脚本做不了**。
- **撞车**：`service.py` 冻结；`config.json` 的 `asr.*` 键与 S6 的设置映射。
- **文档出入**：卡面还写「faster-whisper 转写」，实际 `config.json` 默认 `sensevoice`；卡面命令路径写 `python voice/selfcheck_s3a.py`，真实路径是 `host/voice/...`，且脚本第 55 行强制项目 venv。
- **风险**：`--mic` 真麦模式在 finals 为空时不加 1500 ms 检查（`wake_max_ms` 缺省 0.0），**一句不说也能 ALL PASS**——这个自证门是软的。

### 3.4 S3b · 说

- **现状**（报告）：`GsvSpeakBackend` 完整实现冻结的 `TtsBackend`（`service_speak.py:136-1018`），68 条单测全绿；`9880` 当前 TCP 可连；`voices.json` 三个权重路径都在。
- **第一个切片**：把三道检查的第②道探针移出 asyncio 事件循环（`await asyncio.to_thread(self._evaluate_policy, text)` + `_create_prepare_tasks` 里的 `bool(self.available)` 同样处理）。原因：`gsv.py` 自己声明「同步阻塞，调用方用 `to_thread`」，而现在它在事件循环线程里跑，GSV 半死时 `probe` 的 `timeout=(2,3)` 可把总线卡约 5 秒。
- **撞车**：`host/integrate.py` 的 `_speak_reply`（有 2 条单测直接 import `Integration`）；`host/ui/chat.py` 的打断按钮；S4 的 `brain/turn.py` 决定是否逐句 `speak()`（会打穿 hybrid 预取）。
- **文档出入（重要）**：「首音 2.7–3.3 秒」只是单句纯合成；默认 hybrid 预取 2 段后真机首音 **4580 ms（2 句）/ 5935 ms（3 句）**，而 `ARCHITECTURE` G4 要求 < 1.2 s → **实际不达标**，交接原文容易让人误判。
- **另一处**：「不支持打断」与现状相反——UI 有 Esc/Ctrl+I/按钮打断，真正不支持的是**合成阶段**（GSV 非流式，只能 close HTTP + 停播）。
- **真问题**：翻译可用性判定只看 `base_url+model`，不看 `api_key`（`translate.py:305`）；本机没有 key，会「报可用→实际 401→静默跳过翻译」，用户只看到没声音。

### 3.5 S5 · 感知/主动

- **现状**：阶段 1+2 已交付；2s 采样 / 15s tick / 7 条规则；最近一次真正启动是 2026-11-28（`run-20261128-153548.log`），2026-12-07 的预览包运行是**纯总线模式，S5 根本没启动**。
- **第一个切片（已复核，强烈建议先做）**：把 4 个「僵死用例」移到 `if __name__ == "__main__"` 之前——`tests/test_senses_s5.py:576` 之后有 2 个，`tests/test_proactive_s5.py:1235` 之后有 2 个。
  - **已复核**：两文件顶层 `def test_` 分别是 23、38 条，但 guard 之后各占 2 条 → 实际只跑 21/36。`_data/preview5-regression.md` 记的 21/21、36/36 就是少跑了这 4 条。
  - 这 4 条恰好覆盖「情景感知只进本次主动 prompt、不写 DB/记忆」——**目前零回归保护**。
- **撞车**：`host/integrate.py`（全部挂载点，无 owner）；`host/ui/settings.py` 的「感知与主动」页仍是占位（S6）。
- **文档出入**：`ARCHITECTURE` §9.2/§9.3 与代码不一致（状态枚举缺 away/browsing/work、idle 180 vs 300、5 条 vs 7 条规则、Qt 定时器 vs asyncio 后台任务）；窗口文案写死「最近 20 分钟」，本机实际 `bucket_minutes=60`。

### 3.6 S6 · UI/集成（当前主战场）

- **现状**：托盘 6 项 + 聊天窗 + asyncio 桥 + brain + GSV + senses 都能起（`run-20261207-220204.log` 有 `[ui] 启动完成`、`exit=0`）；UI 定向测试全绿（`test_ui_s6` 86、`test_settings_s6` 80、`test_ui_accept_s6` 72）。
- **P1 一项都没做**：聊天仍是单个 `QTextEdit` 文本流、左栏状态是静态占位、dark 三种机制都没通、几何/滚动零持久化、Toast/Ctrl+K/诊断面板无实现。
- **第一个切片**：左栏「模型」状态实时化——在 `host/ui/app.py` 的 `UiIntegration` 覆写 `_remember_pet_assets()` 往 inbox 投一条 `pet_assets`，`UiBridge._dispatch` 加分支调 `chat.set_model_status()`；顺手修 `chat.py:553/569` 的「视觉占位」过期 tooltip。
- **撞车**：`app.py` 是九工作流唯一汇合点；`host/integrate.py` 无 owner；`shared/config.py` 要加 `ui.*` 几何键才能做持久化。
- **文档出入**：`resources/index/model_index.json` **根本不存在**（Test-Path False），服装枚举实际走 `pet.modelinfo.list_costume_entries`；`acceptance-ui.md` 同时写「设置持久化未实现」和「v1.1.0 起真正落盘」自相矛盾。
- **发版阻塞**：预览包 `config.json:39` 是 `live_event_242_ur`（已知崩溃那套），仓库是 `casual`——**用户装 preview5 一开就可能崩**。

### 3.7 S7 · 语音卫生（延后）

- **现状**：`tts_text.py` 的 `ENABLED = True`，五类规则（句首填充词 / 省略号每句≤1 / 假名结巴收敛 / 句尾「かも」每句≤1 / 规则后为空回原文兜底）**已全部实装**，不是「空实现起步」。唯一调用点是 `service_speak.py:416` 的 `_normalize_step()`（管线 ③：policy → 翻译 → 归一化 → 合成 → 播放）。
- **一个容易被忽略的副作用**：归一化文本同时用作 `SpeakStart.text`、播放与口型文本，所以**气泡显示的是收敛后的朗读版，不是聊天原文**。
- **独占**：`tts_text.py` 里只有 `_apply_rules()` + 四张规则表 + `ENABLED` 可动；真正把规则接进管线的 `_normalize_step()` 属 S3b，S7 一行都不能改。人设「末尾追加一处」的落点未定（60+ 角色各有人设库）。
- **第一个切片**：把 `_normalize_ellipsis(limit=1)`、`_cap_kamo(limit=1)` 的魔数提成模块级具名常量（默认值不变、行为逐字相同），同时把 6 句固定输入跑一遍写进 `docs/progress-S7.md` 作改前基线。
- **撞车（结构性）**：`tests/test_voice_gsv_s3b.py:129-170` 把归一化输出**逐条硬断言**（如「あ、あの…」→「用户さん、こんばんは……」），S7 改任一规则必红，而那个文件不许 S7 改 → 每次调参都要 S3b/lead 同步改期望值。`test_voice_accept_s3b.py` 还断言「全仓唯一调用点 = `service_speak.py`」，堵死绕开 S3b 的做法。
- **文档出入**：`task-cards.md:199` 仍写「空实现起步，S7 才填」，与代码相反；`selfcheck_s3b.py:1005` 仍打印「空实现，S7 才填规则」，会误导验收；`docs/progress-S7.md` 不存在，S7 的量化对照表散落在 `progress-S3b.md:691-851`。
- **配置债**：`ENABLED` 是模块常量，没有配置键；线上要关只能改代码再回滚。

### 3.8 S8 · 双端/手机（未开工）

- **现状**：**零实现**——`host/companion/`、`host/ui/pairing.py` 都不存在，`git log` 为空；协议只有 `ARCHITECTURE.md` §18 的文字，无 schema、无 wire 样例、无测试；移植基线 `dig/app-320` 本机不存在；`aiohttp/cryptography/zeroconf/qrcode` 一个都没装。
- **第一个切片**：只落纯协议层（无 socket/TLS）——`host/companion/protocol.py` 做 §18.2 二维码 payload 的 b64url 编解码 + 请求校验（`v`、`id≤128`、`method≤80`、带 `Origin` → 403），配 `tests/test_companion_protocol_s8.py`。
- **撞车**：`host/ui/pairing.py` 的挂载入口在 S6 的 `app.py`；`shared/config.py` 要加 `companion` 段（S1）。
- **状态分叉**：`docs/progress-lead.md` §63/§65/§67 声称 M6.1/M6.2 已提交（`e00a150`/`d29a290`/`91a9067`），但**本仓 `git cat-file` 三个 hash 全部不存在**，对应 `docs/dual-end-*.md` 也缺失。接手前必须先确认：是重做，还是历史在另一条树。

---

## 4. 并行排班

**可以同时开（各自目录，互不写同一文件）**：

- 第一批：**S2**（`pet/**`）+ **S3a**（`host/voice/` 听）+ **S4**（`host/brain|memory`）+ **S5**（`host/senses|proactive`）。四个目录不相交。
- 第二批：**S3b** 单开（它与 S4 在 `_speak_reply` 有耦合，建议 S4 稳定后再动）。
- **S8** 的纯协议层可随时并行（不碰 shared、不碰 `host/main.py`）。

**必须串行（同一文件/汇合点）**：

- 所有要改 `host/ui/app.py` 的 S6 切片（消息卡片 / 实时状态 / dark / 几何 / Toast 一批一批来）。
- 所有 `shared/**` 与契约变动（S1）。
- `host/integrate.py`（S6 裁定）。
- `tts_text.py`（S3b 优先，S7 等交棒）。
- `resources/characters/**` 的追加（S4 与 S7 不能同时）。

**不要做的事**：一次开 9 个 Git worktree；让两个 agent 同时改 `app.py`；让 agent 自己 commit/push/打包。

---

## 5. 派活模板（复制即用）

```text
你是 <工作流，如 S6-ui-settings>。仓库 D:\MashiroPet，用 .venv\Scripts\python.exe。
先读：docs/PROGRESS.md（最新在顶部）→ docs/WORKFLOW-BRIEFING.md §3 你那一节 →
docs/task-cards.md 你的卡 → 目标文件。
只改：<精确文件>。禁改：shared/**、host/** 其它目录、resources/**、tests 基线三件套、config.json。
不要 git commit / push / 打包；不要起 GUI（除非这一片明确要）。
任务：<一句话目标 + 具体行为 + 验收标准>。
必须：跑 <测试命令>，按 task-cards §5 的五段格式回复（做了什么 / 接口变了什么 / 自证输出 / 卡在哪 / 下一步），
自证要贴原样输出，不许只说“通过了”。
含糊点先问，不要猜。
```

---

## 6. 本轮发现的真问题（按优先级）

1. **便携包不带 config，eval 目录会带上次的换装**：`dist/eval/<版本>/config.json` 是运行时生成的，
   会记住手动换过的服装（preview5 记的是 `live_event_242_ur`、preview6 是 `vocal_limited_ssr`）。
   包本身只有 `config.example.json`（默认 `casual`）。**已复核**：zip 内无 `config.json`。
   发版冒烟要用全新解压目录，否则测的是游玩现场不是包。
2. **S5 有 4 个测试从未执行**：`if __name__` 之后定义，`63/63` 里 senses/proactive 实际是 21/36 而非 23/38。**已复核**（23→21、38→36）。
3. **S4**：`supersede` 有 DB 与 librarian 两层实现但生产路径零调用（**已复核**：全仓只有 `librarian.py:847/872/1153` 与 `db.py:1436`），抽取仍走「outdated 删除 + add_memory」；另外流式增量在 `turn.py:375` 只处理 `startswith`，清理规则改写已发前缀时会**永久丢增量**（报告，未实测）。
4. **S3b 首音不达标**：默认 hybrid 后真机 4.6–5.9 s，G4 要求 < 1.2 s；交接的「2.7–3.3 s」是单句口径（报告，引 `progress-S3b.md:1268-1273`）。
5. **文档系统性过时**：契约 v2→实际 v3；`ARCHITECTURE` 仍写 WebSocket（实际 TCP 换行 JSON）；多处 `D:\mashiro dsh\app` 旧路径；`model_index.json`、`pet/lip.py`、`pet/pixel_fallback.py` 不存在；`pet-crash-*.log` 全 0 字节。
6. **S8 状态分叉**：`progress-lead` 声称的 M6 提交在本仓不存在（报告）。
7. **S2 断连**：13 次 run 日志在 ready 后约 5.6 s `WinError 64`；crash 日志为空，无法归因（报告）。

---

## 7. 纪律

- 只读熟悉阶段**不改任何文件**；改代码前先按 §5 派活并确认边界。
- 每轮写 `docs/PROGRESS.md` + `tools/ops_log.py`；agent **不 commit、不 push、不打包**。
- 自证必须贴命令原样输出；不夸大「已修好」。
- 不碰 `D:\mashiro dsh`、`resources/models/**`、`config.json`、用户数据。
- 发版流程见 `docs/HANDOFF-NEXT-SESSION.md` §6（本轮已校正）。
