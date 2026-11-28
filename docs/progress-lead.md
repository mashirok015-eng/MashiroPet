# progress — 控制分支首脑（lead）

> 这是首脑的**工作记录 + 评审清单 + 待决事项**。它不是任务书：任务以 `TASKS.md` 为准，
> 我只写「相对 TASKS.md 的增量」（禁止清单、额外硬指标、依赖的契约字段）。
> 分支会话不用读本文档全文，只需要读我给它那一节。

---

## 0. 分工模型（先把「会话」讲清楚）

```
你 ── 每路开一个会话（S2 / S3a / S3b …），一个会话一个目录
 │
 ├─每个分支会话：读 ARCHITECTURE 对应节 → contracts.md → 写自己目录的代码 → 收工写 docs/progress-<会话>.md
 │
 └─我（首脑，本会话）：不写分支代码。只做四件事
     ① 冻结接口（contracts.py / contracts.md，改就 PROTOCOL_VERSION+1）
     ② 给每个分支一份「任务书增量」（见 §6）
     ③ 只读 docs/progress-<会话>.md 掌握全局
     ④ 裁决跨目录冲突、验收不通过、某路卡住要降级
```

**我什么时候必须出手**（其余时间我不进分支代码）：

| 触发 | 我的动作 |
|---|---|
| 两个分支要改同一个文件 | 当场裁决归属，写进 §3 |
| 分支要加/改总线字段 | 我改 `contracts.md` + `contracts.py`，版本号 +1，通知另外两路 |
| 分支验收不通过 | 我决定：返工 / 降级 / 砍掉这条验收 |
| 分支报告「卡住」 | 我决定：换方案 / 延后 / 你去补素材 |

> 你原话：「具体的问题我到具体的会话里研究，并让会话汇报给你」—— 完全对。我不该、也不会替分支做技术决策。

---

## 1. 现状：M0 已验证（2026-11-16）

| 检查 | 结果 |
|---|---|
| `python -m shared.contracts` | `PROTOCOL_VERSION = 2` / 20 types / `self_check: OK` ✅（v1→v2 后重跑通过） |
| `python tests/m0_smoke.py` | 6 项 PASS + `M0 smoke: ALL PASS`（真起两进程，`pet.ready` motions=37 exprs=11，`[smile]→smile02`，回执闭环）✅ |
| `python -m host.main --spawn-pet --demo --seconds 12` | 握手 / 视图 / 气泡 / 动作 / 优雅退出全通 ✅ |

**额外探到的事实**（都会影响派活，见 §5）：

| 项 | 实测 |
|---|---|
| 依赖安装情况 | 解释器 `Python 3.12.14` 里 **只有 numpy**；PySide6 / lupa / sounddevice / requests / faster-whisper / sherpa-onnx / onnxruntime / psutil / zstandard **全部缺失** |
| venv | `app/` 下**没有**任何 venv |
| pip | `pip 26.2.1` 可用 |
| GSV 服务 `127.0.0.1:9880` | **未启动**（S3b 联调时需自己起，启动命令在 ARCHITECTURE §8.1） |
| 移植源 `dig/app-320` | ✅ 98 个 .py（`live2d_widget_base.py` 53 KB 是最大头） |
| 引擎源 `dig/upstream` | ✅ 126 个 .lua，**0 个 .ljbc**（TASKS 要求"用 .lua 不用 .ljbc"，天然满足） |
| 模型库 `dig/models/mashiro` | ✅ 真白 58 套，`casual-2023` 已跑通 |

---

## 2. 架构评审：11 条，分三级

> 判据只有一个：**会不会在 M3 拼装时返工**。不会的我不提。

### 2.1 必须改（不改一定卡在拼装）

> **状态（2026-11，已落地）**：**A1 / A2 / A3 / A4 / A6 已随契约 v2 冻结**（`PROTOCOL_VERSION 1 → 2`，
> 三条回归全绿）。**A5（bus 读循环队列化）仍未做**，属纯实现、不阻塞派活，记在 §7 待办。
> 顺带被 v2 的校验抓到一处真实漂移：`hello` 的样例写 `role`，而 `bus.py` 实际发 `peer`。

| # | 问题 | 证据 | 改法 | 谁受影响 | 动版本号 |
|---|---|---|---|---|---|
| **A1** | **口型没有时间基准**，S2 与 S3b 会各自发明节奏 | `ARCHITECTURE.md` §5.3 内部类写的是 `LipFrame = {level, form, at}`；但 `contracts.md` §2.2 的 `pet.lip` 只有 `character/level/form`。**文档自相矛盾** | `pet.lip` 加 `at`（本句音频时基，秒）+ 可选 `seq`；同时写死两条语义：「落后 >120 ms 丢帧」、「静音 180 ms 归零」 | S2 + S3b（唯一强耦合点） | 是 |
| **A2** | 动作词表**只给扁平名**，S4 要的是组名 | `pet.ready.motion_names` = 37 个 `smile01/nf01…`；§10.4 的双源合并没定义怎么聚成 `smile/angry`，而 moc 与 moc3 两套命名（`smile01` vs `mtn_smile_C`）不同 | `pet.ready` 加 `motion_groups: {group: [names]}`。S2 本来就在解析模型，顺手；等 S4 自己剥数字，两处逻辑必然分叉 | S4（ADR-004 的真正落地） | 是 |
| **A6** | **契约没有牙齿** | `self_check()` 只做 roundtrip + key 集合相等；`Envelope.from_line()` 不校验 payload 必填字段/枚举/范围。某分支漏 `tag`、写错 `window_fx` 枚举 → 测试全绿，运行到一半才炸 | 加一张 `SCHEMA` 表（必填 + 枚举 + 数值范围）+ `validate()`，让 `tests/test_contracts_schema.py` 真正当守门员 | 全部（这是我"守契约"唯一的抓手） | 是（收紧） |
| **A5** | host **读循环会被业务回调阻塞** | `shared/bus.py` 的 `_on_client_message` 是 `await` 直接调用的。S4 一旦在回调里跑一轮 LLM（数百 ms），该 pet 连接的心跳、口型全部堵住，表现成"口型偶尔卡一下"，极难定位 | bus 改成「每 peer 队列 + 独立消费 task」，业务回调永不阻塞读循环 | S4 / S6 | 否（纯实现） |

### 2.2 应该现在改（晚改更贵，但不阻塞开工）

| # | 问题 | 证据 | 改法 | 动版本号 |
|---|---|---|---|---|
| **A3** | `trace_id` 是任务书硬要求，契约里没有 | `TASKS.md` §6.5 要求「所有跨进程消息都要有 trace_id」；信封只有 `id`，且语义已被占为请求/响应配对 | 信封加可选 `trace`（8 hex），bus 用 `contextvars` 自动注入，`pet.motion.finished` 等回执回填 | 是 |
| **A4** | **重连后状态不同步**（pet 崩一次 host 永久失明） | `pet/main.py` 只在启动发一次 `pet.ready`；`host/main.py` 的 `_on_lost` 会 `pop` 掉 `ready_peers` → host 再也不知道模型/动作词表 | 契约写死「每次 `welcome` 后 pet 无条件重发 `pet.ready`，host 收到后重放 `pet.view`」。不需要新消息类型 | 是（语义） |
| **A7** | **Qt↔asyncio 接缝没定**，S2 与 S6 会各写一套 | ADR-012 只说"由 S2/S6 在 M1 接入"，没规定 qasync / `call_soon_threadsafe` / 队列 | 我在 `shared/loopbridge.py` 给一个 ~40 行实现，两边共用（先给接口，实现随 S2 落地） | 否 |
| **A8** | **host 线程模型没有统一约定** | `ARCHITECTURE.md` §3.1 把线程列成表，但没说 asyncio loop（bus）、sounddevice 回调线程、阻塞 HTTP 线程、将来 Qt 主线程**怎么共存** | 补一段架构约定（纯文档，零代码）：asyncio loop 为主；阻塞活一律 `asyncio.to_thread`/专用 executor；跨线程只用 `call_soon_threadsafe`；Qt 只在 S6 包装 | 否 |

### 2.3 不用改（明确表态，避免反复讨论）

| 决定 | 我的判断 |
|---|---|
| 总线暂不换 WebSocket | ADR-002/011 对。`wscat` 的可调试性可以用 `--dump` 日志替代，不值得为此给 S2 上强度 |
| `LATEST_ONLY` 只合 `pet.lip` | 对。扩到 action/emotion/bubble 会真丢内容 |
| 双进程 / 文本 `[tag]` / pet 原生人设 / GSV 不流式短句 / 感知不截图 | 理由都成立，一条不碰 |
| 不引入全局 qasync 依赖 | 对，只在 pet 侧可选 |

### 2.4 两条「运营性」缺口（不是设计问题，但会卡开工）

| # | 问题 | 现状 | 建议 |
|---|---|---|---|
| **E1** | **环境是空的，且三路共用同一个解释器** | 实测只有 numpy。三路若各自 `pip install`，**并发写同一个 site-packages 会互相破坏**（这是并行开发最容易踩、又最难定位的坑） | 由我在派活前**一次性装齐** `requirements.txt` 全量（PySide6/PyOpenGL/lupa/sounddevice/soundfile/requests/faster-whisper/sherpa-onnx/onnxruntime/psutil/zstandard）。此后任何分支要新包，写 `progress` 申请，**不许自己装** |
| **E2** | **资源归位缺口**（见 §4） | HANDOFF 说 `prompt.json` "已就位"，实测**全盘没有**，只在 APK 里 | 我从 APK 抽出 3 个 json 放进 `resources/`；`app_map.json` / `rules.json` / `model_index.json` 需要新建（S5/S6 要） |

---

## 3. 归属裁决（跨目录冲突）

### 3.1 `host/voice/service.py` 双主冲突 —— 必须现在裁掉

`TASKS.md` 说 S3a/S3b「文件不重叠」，**但产出清单里 `voice/service.py` 同时含 `listen()`（S3a）和 `speak(text)/abort()`（S3b）** —— 一个文件两个 owner，并行时必然互相踩。

**裁决**：

| 文件 | owner | 内容 |
|---|---|---|
| `voice/service.py` | **谁都不许塞实现** | 只放 `AsrBackend` / `TtsBackend` 两个 Protocol + 内部事件（`on_wake/on_partial/on_final/on_speak_start/on_speak_end`） |
| `voice/service_listen.py` | S3a | `listen()` 状态机、唤醒窗、自听抑制 |
| `voice/service_speak.py` | S3b | `speak(text)`、分句队列、打断（`generation`） |
| 编排（谁调谁） | S4 | `brain/turn.py` 里把两半接起来 |

### 3.2 其它归属（重申，避免抢文件）

- `shared/` = 只有我写。分支要改，写 `progress` 申请。
- `host/main.py` = S6 的（M0 只是骨架）；S3/S4/S5 不许改它，只能加自己的模块入口。
- `pet/main.py` = S2 的（M0 骨架它要重写总线线程部分）。
- `resources/` = 我归位 + S5 加 `app_map/rules`；模型文件谁都不许动。

---

## 4. 资源归位缺口（实测）

| 资源 | 状态 | 谁需要 |
|---|---|---|
| `prompt.json`（56,044 B） | ✅ **已从 APK 抽出** → `app/resources/prompt.json` | S4 双源合并 |
| `outfit.json`（151,996 B）/ `band.json`（2,291 B） | ✅ 已抽出 → `app/resources/` | S2 换装/显示名、S6 设置页 |
| `motion_glossary.json` | ✅ **新建**：47 条（31 条来自 `dig/app-source/PROMPT.md` 的手写速查表，8 条由 `ACTION_EMOTION` 推，8 条标 `confidence: inferred`），每条带 `emotion` | S4 动作表释义 |
| moc3 样机 `mana/casual_spring_01` | ✅ 已复制进 `resources/models/mana/`（10.2 MB / 77 文件） | S2 的 moc3 冒烟 |
| `resources/senses/app_map.json` | ❌ 不存在 | S5（M4 前建） |
| `resources/proactive/rules.json` | ❌ 不存在 | S5（M4 前建） |
| `resources/index/` + `model_index.json` | ❌ **连目录都不存在**（S2 报告称"目录在但空"，实测没有） | S6（M5 前建） |
| `resources/models/mashiro` | ⚠️ junction → `dig/models`，**打包时必炸**（已知） | S2/S6 |

> **一个被发现的坑**：`prompt.json` 的 `tags` **只是组名数组、没有中文释义**；释义只以散文散在 `action_rules` 里，
> 且并集里混着 `<char>_xxx.exp` 表情名。所以 ① 释义必须另建表（已建）；② S4 求交前必须滤掉 `.exp`。

> APK 路径：`C:\Users\zhang\Downloads\Bandori Pet.apk.1`，三个 json 在 `assets/` 根下，可直接读压缩包取出。

---

## 5. 派活前的第 0 步（等你点头才做）

按代价排序，前两条不做，三路开工第一天就会撞墙：

1. **装环境**（E1）— 🟡 **进行中**：venv 建在 `D:\mashiro dsh\.venv`（首脑维护，分支只许用它）。
   分包安装，**lupa 优先**（一号风险：必须 `lupa.luajit21` 能 `require("ffi")`），PySide6 最后。
   - 体积：PySide6 + onnxruntime + faster-whisper 约 1–1.5 GB。
2. **归位资源**（E2）— ✅ **已完成**，详见 §4。
3. **契约 v2**（A1/A2/A3/A4/A6）— ✅ **已完成**：`PROTOCOL_VERSION = 2`，`self_check: OK`，
   `test_contracts_schema.py` 16 项、`test_bus_roundtrip.py` 5 项、`m0_smoke.py` 6 项**全绿**。
4. **A5/A7/A8** — ⬜ 未做（纯实现，不阻塞派活；A7 建议随 S2 落地时一起做）。

> 我的建议顺序：**1 → 2 → 3 → 4**。第 1 步就能提前暴露 lupa/PySide6 的坑，比 S2 开工后才发现便宜得多。

---

## 6. 派活时我会给你的「任务书增量」模板

> ⚠️ **本节已被 `docs/task-cards.md` 取代**（那里是完整的「任务类型 + 工作边界 + 8 张任务卡 + 自证命令」）。
> 本节保留作历史记录，不要再按这里的 5 行模板派活。

每路只给 5 行，**不复制 TASKS.md**（那边是权威）：

```
【S<X> 增量 · 基于契约 v<N>】
1. 依赖的契约字段：<只列它要用的，如 pet.ready.motion_groups>
2. 禁止清单：<比目标更有效，例：S2 不许碰引擎/不许重写解析器>
3. 我加测的硬指标：<TASKS 验收之外，我验收时会额外看什么>
4. 交付格式：代码 + docs/progress-S<X>.md（做了什么/接口变了什么/卡在哪/下一步）
5. 你可以先不管的：<明确划掉不属于它的事，防止越界>
```

**每路增量的草案**（等契约 v2 定稿后一起给你）：

- **S2**：禁止碰 `dig/upstream` 的引擎逻辑与 moc 解析；须报 `motion_groups`；须用 `shared/loopbridge.py`；要交 `port-notes.md` 写清「改了 BandoriPet 哪些行、为什么」；我只额外看两条 —— 连跑 30 min 内存回落 ±15%、`paintGL < 8 ms`。
- **S3a**：只写 `capture/kws/vad/asr/service_listen`；不许碰 `pet.*` 消息、不许管播放；须用共享解释器（不许自己 pip）；须自证「自听抑制」有效（播放时不进 ASR）。
- **S3b**：只写 `gsv/splitter/translate/player/viseme/policy/service_speak`；口型必须按 A1 的 `at` 发，不许自己造节奏；须自证「三道检查跳过发生在翻译之前」（日志证据）。

---

## 7. 待你点头清单

| # | 事项 | 状态 |
|---|---|---|
| 1 | **E1 装环境**（venv `D:\mashiro dsh\.venv`，禁止分支自己 pip） | 🟡 进行中（lupa 优先） |
| 2 | **E2 资源归位**（`prompt.json`/`outfit.json`/`band.json`/`motion_glossary.json`/moc3 样机） | ✅ 已完成 |
| 3 | **契约 v2**（`lip.at` + `motion_groups` + `trace` + 重连重同步 + payload 校验） | ✅ 已完成 |
| 4 | **A5 bus 队列化**（回调不阻塞读循环） | ⬜ 待做（不阻塞派活） |
| 5 | **A7/A8**（`loopbridge.py` + 线程模型文档） | ✅ A7 已完成（`shared/loopbridge.py` + 9 项测试全绿）；⬜ A8 线程模型文档待写 |
| 6 | **§3 归属裁决**（`voice/service.py` 拆三份） | ✅ 已写进 `task-cards.md` §2.3 |
| 7 | **默认值**（唤醒词「小真白/真白」、静默 00:30–08:00、日上限 8） | ⬜ 你未答，S3a/S5 先用默认值 |
| 8 | **深夜语气样例**（S5 才要，M4 前给） | ⬜ 等你 |

---

## 8. 现在的状态

- **契约已冻到 v2**，三条回归全绿；`task-cards.md` 里的 ⏳ 全部清除，分支可以一路干到底。
- **资源归位已完成**，`prompt.json` / `outfit.json` / `band.json` / `motion_glossary.json` / moc3 样机都在 `app/resources/`。
- **环境**：venv 已建，依赖按「lupa → 小包 → PySide6」顺序装；装完给 S2 一行验证命令。
- 给 S2 的裁决**全部在** [`directive-S2.md`](directive-S2.md)（D-001~D-006），本文档不再放裁决。
  > 早前这里写过「见本文件下方 §9」——那是我笔误，§9 从未存在；已改为文件制，S2 的阻塞项 B2 关闭。
- 汇报/指示的完整规矩见 [`BOARD.md`](BOARD.md)：与会话之间不再靠人复制粘贴。

> 我此后**不再进分支代码**；只做三件一次性的事：发卡、裁边界冲突、改契约。

---

## 9. 现任首脑接手记录 @ 2026-11-17 01:25–01:58（新会话）

> 旧首脑交接：`HANDOVER-LEAD.md`（写于 01:25，最后更新 01:35）。这一节只记**相对交接文件的增量**。
> 旧首脑现在是 **lead1 工程顾问**；S1 是**源码顾问**；两人不互相审阅（见 `HANDOVER-LEAD.md` §9）。

### 9.1 签收（@ 01:26–01:40）

| 项 | 结果 |
|---|---|
| HANDOVER §6 测试基线 11 项 | ✅ **全绿 @01:36**：contracts/schema/bus/loopbridge/pet_bridge/render 全过；voice_asr 18/18；voice_gsv 45/45；brain ALL PASS；ui 31/31；m0_smoke 6/6 |
| 附加自证 | `tests/test_window_s2.py`（S2 的 D-029/D-030/D-031 自证）→ **ALL PASS** @01:40，01:41 复跑一次也过 |
| 哨兵 | ✅ `tools/watch_progress.py --timeout 3600 --interval 5` 已挂（01:35:38，只一个） |
| 看板 | ✅ `tools/live_server.py --port 8788` 已起（01:35:37，`/api/state` 200） |
| GSV | ✅ 9880 已在跑（不用重启） |
| 交接纠错 ① | §3「D-029 未做」**已过时**：S2 `progress-S2.md` @01:25 显示 D-029 代码就位 + 自动化验；D-030 已修；C8 按 D-031 结案。已写进 `directive-S2.md` **D-032 §0** |
| 交接纠错 ② | §8「人设正文两段为空」也过时：`llm_custom_system_prompt` 已被 lead1 @01:2x 换成 S4 人设派生版（旧值备份 `docs/inputs/old-llm_custom_system_prompt.txt`）；`pov_custom_prompt` 一直有值 |
| 交接纠错 ③ | §3 P0-2「已重写」属实，但**真机还打不开聊天窗**（见 9.2）——交接当时没验到这一层 |

### 9.2 用户实机反馈与我的判断（@ 01:37–01:58）

1. 用户 01:37 双击 `run.cmd`：「只出现模型和 cmd 界面，没有对话框；双击模型没反应，托盘也找不到图标」。
2. 证据 `logs/run-20261117-013721.log`：`chat.visible=False`（D-006 故意隐藏）；运行 8 分钟**无一行 `pet.hit`**（点击没到 widget）。
3. 根因两条（我判断，待 S2/S1 验）：
   - **聊天窗被 D-006 隐藏**：用户不知道/做不到"用户动作开窗"；托盘图标 `tray_available=True` 但被 Win11 收进溢出区 → 实际无入口。
   - **pet 窗口 150% DPI 下整窗穿透**：`pet/window.py:415-433` 把 `WM_NCHITTEST` 的**物理像素** lParam 直接喂 `mapFromGlobal`（Qt 逻辑坐标空间），150% 下算错 → 判透明 → `HTTRANSPARENT` → 单击/双击/右键全到不了。
4. 用户裁决（01:46）：① 启动时**聊天窗默认可见**（不抢焦点）② S7 结巴/省略号 = **C 单轨**（就用现在这样）。
5. 已派：`directive-S2.md` **D-032**（DPI 修复 + D-029 收尾，只这两件）；S6b teammate（`task-1`）做启动可见 + `_composing` 第二判据 + `test_ui_s6` 沙箱化；`replies-S1.md` 第八轮已问三问。

### 9.3 环境坑：**DSH 沙箱内的三类红不代码回归**（我实测 @01:26–01:40）

| 现象 | 实测根因 | 处理 |
|---|---|---|
| `test_ui_s6` PermissionError 写临时 `config.json` | 本会话 venv python 建 `mode=0700` 目录后**连自己都访问不了**（`tempfile.mkdtemp` 就是 0700；同一进程建 mode=0777 则正常） | 已让 S6b 把测试临时目录改到 `app/_s6-tmp/` 用默认 mode |
| `test_voice_asr_s3a` PermissionError 读 `resources/asr/sherpa-onnx-.../tokens.txt` | 该目录 ACL 只有 `SYSTEM/Administrators/OWNER RIGHTS`，**没有 Users、没有继承**（疑似早前沙箱进程解压留下）→ DSH 受限进程读不到；owner 权限下正常 | **未修**（改 ACL 需用户授权；用户态程序不受影响）。单独跑该项请用一次性 `danger-full-access` |
| `m0_smoke` PermissionError CreateFile pipe | DSH 沙箱禁具名管道（子进程 PIPE 捕获输出） | 该项必须 `danger-full-access` 跑；测试本身 `--no-gui` 不弹窗 |
| （我的清理残留）`app/pyprobe2-dju_nhwq`、`app/_data/test-tmp` 下若干 mode=0700 子目录 | 同上 0700 现象，我删不掉 | 待有完全权限时清掉即可，无功能影响 |

### 9.4 我还没做 / 留给下一轮

- S2 的 D-032 回执（等用户转达 + S2 干活）；S6b 的 `progress-S6.md` 追加（等 teammate）。
- S1 三问的回答（等 `review-S1.md`）。
- 用户还没听口吻（S7=C 已记录，但"人耳验收"仍挂在 HANDOVER §8）。
- 真麦 `--mic 10` 仍等用户 9 点后。
- 我没动任何分支代码（只写 docs + 派 directive/teammate）。

### 9.5 S6b 交付记录（@ 01:47–01:57，我复核通过）

| 项 | 内容 |
|---|---|
| 任务 | task-1（D-006b）+ task-2（D-006c），teammate `s6b-ui`，均 completed（rev 3） |
| D-006b | **启动时聊天窗可见、不抢前台**：`host/ui/app.py::_show_chat_at_startup()` 只 `chat.show()+raise_()`，不调 `activateWindow`/`AttachThreadInput`；托盘/双击开窗路径不变。用户裁决 01:46 的落地 |
| D-006c | **我复核抓到的方向性 bug**：S6b 初版把 S1 建议的 `_composing or IME可见` 写成 `_composing and IME可见` +「残留即自愈复位」；Windows 原生 IME 的 `QInputMethod.isVisible()` 很可能恒 False → 会把拼音当消息发出去。已让其改成 S1 的 **OR 语义** + FocusOut 清态 + `inputMethodEvent` 看 commit/preedit 清态；补 3 条测试 |
| 测试 | `tests/test_ui_s6.py`：31 → **43 项**，我亲自复跑 **ALL PASS / EXIT=0**，连跑稳定；临时目录改仓库内 `app/_s6-tmp/` 自清理（DSH 沙箱 PermissionError 修复） |
| scope | 只动 `host/ui/{app,chat}.py` + `tests/test_ui_s6.py` + `progress-S6.md`；`shared/`、`pet/`、`host/main.py`、`run.cmd` 均未动（已核 mtime） |
| 待办 | **用户真机验收**（重开 run.cmd）：聊天窗出现且不抢前台、点输入框打中文、组合中 Enter 上屏、上屏后 Enter 发送、Shift+Enter、关窗收托盘。异常则带**输入法名称+现象**回 s6b（不猜方向） |
| 已知残留 | ① offscreen 下 `activeWindow` 判据不可靠，S6b 用同步断言+调用记录+结构断言三条替代；② 真机 IME 行为未验；③ 若某 IME 在同一焦点内静默结束组合且不发 InputMethod 事件，Enter 会先让给输入法一次（无可靠平台信号，故意不做猜测性自愈） |

**D-006d（@02:03–02:05，task-3）· host 收到 `pet.error{code:user_quit}` 要优雅退出**
- 我核链路时发现缺口：pet 右键「退出」只发了 `user_quit` 并自退，`host/integrate.py` 的 PET_ERROR 分支**只 log 不退出** → cmd/host 会留着，D-029 的"pet+host 都干净退出"验收必挂。
- 派 S6b 补：`_handle_pet_error(payload)` —— **仅** `user_quit and fatal` → `_request_stop()`（复用既有退出通道）；其它 pet.error 保持只 log（保留"无 pet 纯文字降级"）。
- 我复跑：`tests/test_integrate_quit.py` **6/6 全 PASS**、`tests/test_ui_s6.py` **43/43 回归 PASS**；scope 干净（只 integrate.py + 新测试 + progress）。
- **首脑裁决**（回答 S6b 的"pet 真崩溃要不要也退 host"）：**v1 保守，只有 user_quit 退 host**；`graphics_crash`/`model_load_failed` 等 fatal **保持 host 存活**（无 pet 纯文字仍可用）。理由：用户要的是"右键菜单能关掉程序"，不是"pet 崩了连聊天一起崩"。以后若要"崩溃即退"另开决策（记在 task-3 描述里）。
- 至此 P0 修复链全部就位：**启动聊天窗可见（S6b）+ IME OR 判据（S6b）+ 150% DPI 穿透修复（S2）+ host user_quit 退出（S6b）**，契约仍是 v2 未动。等用户一次重开 `run.cmd` 做端到端真机验收。

### 9.6 值守记录（@ 02:05 → 03:04，用户未回）

- @02:05 起全部修复就绪并通知用户；用户未回（可能在忙/休息）。
- 哨兵（`tools/watch_progress.py --timeout 3600`）挂到 03:04 超时无变化，已由我重新挂上（每 1h 续挂一次）。看板 8788、GSV 9880 全程在。
- **旧实例仍在**（用户 01:37 双击的那份，pet 已于 02:01 掉线，host 还活着并占总线端口 38480）：
  python pid `13648`（console/host，CPU 累计 1400s+）/ `26084` / `44688` / `18160`；`12316`/`24600` 是我的看板/哨兵解释器。
  → 用户回来时必须先关它（cmd 窗口 Ctrl+C 或关窗口）；若关不掉，按 **精确 PID** 清（先确认不是 DSH 子进程）。
- 若下一位接手：读 `LIVE-STATE.json` notes + 本节即可；S2 等真机回填（`directive-S2.md` D-034）、S6b 待命（`send_message` 可唤醒，task-1/2/3 completed）。

**@ 03:10–05:05 值守补充**
- 已把 D-006b/c/d 的验收与裁决正式写进 `directive-S6.md` **D-007**（此前只在 team 消息与任务板，文件通道补上，防会话丢失）。
- **独立验证了 DPI 修复的前提**（@ 05:07，只读、不弹窗）：本机 `GetCursorPos` 给**物理**像素 `(2227,1035)`，Qt `QCursor.pos()` 给**逻辑**像素 `(1485,690)`，主屏 `dpr=1.5` —— 两个坐标空间确实差 1.5 倍，佐证 S2 的「lParam 物理 → 除 dpr → mapFromGlobal」修法方向正确。
- 哨兵每 1h 超时续挂（02:04→03:04→04:04→05:04 均无变化）；用户仍未重开 `run.cmd`；旧实例 pid 13648（pet）+26084（host）仍活着。






---

## §10 真机第三轮需求落地（2026-11-18 00:40）

用户 2026-11-17 20:31–11-18 00:17 连续三轮口述需求，全部落地并自证：

### 10.1 拖动失灵（P0）
- 根因：D-030 把渲染 widget 改成子控件后，移植件鼠标事件仍用 scenePosition()（顶层窗口坐标）做命中判定 → 拖动/单击/双击全不启动（右键走另一路径所以正常）。
- 修复（S2 D-039）：7 处改 event.position()（widget 局部==canvas）；另修 _on_drag_start 返回 True 被误当"系统 move"导致吞单击。
- 自证：	est_window_s2 ALL PASS（含偏移回归）。

### 10.2 表情
- 根因：host 发候选表，pet 逐个应用最后一个 default 覆盖；且 5s 自动恢复 → 永远看不见。
- 修复：S2 改表情持久（hold=None 永久）、emotion 只取第一个有效非 default、动作前先清表情、常态 pet.idle_expression=smile01；首脑加 EXPRESSION_OVERRIDE（13 情绪→模型真实 11 表情，用户 A 方案）+ EXPRESSION_BANNED=(serious01,)。
- 用户 00:07 修正已吸收：excited→smile02、concerned→idle01、tired 不用 sad、serious01 禁用、kime01 低频特殊。

### 10.3 动作 + 表情组合（用户 v2 表，已确认）
- docs/design-motion-expression.md（v2）：动作 19 可用 / 14 禁用（nf01/02/04/05、nf_left/right、nnf01–05、nnf_left、serious01/02、全部不用）；表情覆盖关系与允许组合逐条记录。
- 代码：emotion.py 新增 MASHIRO_MOTIONS/MOTION_BANNED/MOTION_OVERRIDE/MOTION_EXPRESSION_PAIRS + 
efine_for_display()（动作随机轮换、动作自带表情不叠、bye01→smile01/nf03→smile01/uziuzi02→sad01|cry01/uziuzi03→smile02）；ctions.build_vocabulary(enabled_motions=...) 词表白名单（混合组改列具体名 nf03/nnf_right01）；turn.py 接线。
- 自证：brain 测试 ALL PASS（新增轮换/搭配/白名单断言）。

### 10.4 动作末帧保持 + idle 资产副本（S2 D-042，已验收）
- 动作播完保持末帧，host 在 SpeakEnd 发 pet.action(tag=idle01, source=system) 回 idle。
- 模型副本 pp/resources/models/mashiro-casual_winter-2023/（原包未动）；idle01.mtn 头/眼曲线改以 0 浮动；idle01.exp.json 被首脑还原为空表情（S2 误用 Cubism3 schema，2.1 解析器只认 params/id/val/calc）。
- 配置已切 models.model_path 到副本；--report/--profile 用副本 PASS。

### 10.5 动作/表情/气泡/语音同步（S6c task-9，已验收）
- 流式期有语音预期不发气泡、动作 delta 暂存；SpeakStart 同批发 action(system)→emotion→bubble(replace)；SpeakEnd 发 idle01（幂等）；无语音兜底旧行为。
- 自证 7/7；全回归绿。

### 10.6 首音 hybrid（S7 D-006k，已验收）
- oice.playback_mode=hybrid：首段就绪即开播、后续边播边续；真机 GSV 实测 hybrid 首音 4330ms vs all_ready 7285ms（−41%）；63/63 测试。

### 10.7 全量回归（首脑 00:28）
ui 60 / integrate 6 / bubble_sync 7 / brain ALL / voice 63 / act / window / bubble_s2 / scale_s2 = **9 套全绿**。

### 10.8 环境备注
- TTS(9880) 在 DSH 后台任务里起不来（api_v2 6 分钟不监听/无输出，已按 PID 清理）；**交给用户 run.cmd 正常流程自动拉起**（start-tts.cmd，等 ~40s）。
- 当前无运行实例（用户 20:35 已关）；等用户重启做全量真机验收。

---

## §11 2026-11-19 真机第三轮修复（模型路径/双播/气泡/待机表情/TTS 自愈/句间空隙）

用户 11-19 16:41 重启后反馈逐条处理：

### 11.1 TTS 哑巴（根因：一次性 prepare）
- 16:35 实例 [speak] prepare ConnectTimeout（run.cmd 只等 40s，GSV 加载更久）→ 整会话文字。
- 修复（S6d task-11/D-006n）：_tts_retry_loop 15s×20 次 + _speak_or_skip 按需重试（节流 10s）；以后 TTS 晚到自动恢复。

### 11.2 句间空隙（S7 task-12/D-006o）
- 真实 GSV 复现旧 hybrid 空隙 740ms×1（2句）/792ms×2（3句）。
- 修复：hybrid 预取 2 段（或 1.5s 超时）+ 翻译并行/合成串行；实测空隙 0，首音 4.58s/5.94s（比 all_ready 快 0.9/1.7s）。

### 11.3 气泡时长/待机表情（S6d task-11/D-006n ④⑤ + 首脑 pet 补丁）
- SpeakStart 气泡 ttl=30000，SpeakEnd 同文本 replace ttl=1200 → 气泡时长≈语音；
- 动作无附加表情 → 回待机后 pet.expression(smile01)；有附加表情 → 保持；
- pet/bridge _handle_action：source=system/idle01 不再 clear_expression（首脑改，D-044）。

### 11.4 「模型没有正视」根因（首脑失误，已修）
- models.model_path 配置键**未被加载链路使用**（只读 models_dir/character/costume）→ 之前一直加载原包，idle 补丁未生效；
- 首脑把副本误移进 dig 原包内部（
esources/models 是符号链接树）→ 已移到 pp/resources/models_patched/，原包恢复干净（idle01.mtn 原值核对），config models.models_dir 指向副本，--report PASS（33/11/14 组）。

### 11.5 动作双播（D-006p，真机日志 16:48:32）
- 同一轮动作发两次（pet.action source=system + emotion.motion_tags）→ integrate 发 emotion 前清 motion_tags；bubble_sync 新增回归用例 8/8。

### 11.6 全回归（@17:18）
tts_recovery 9 / bubble_sync 8 / integrate_quit 6 / ui 60 / voice 68 / brain ALL / act / window / bubble_s2 / scale_s2 = **10 套全绿**。

### 11.7 待用户
重启 run.cmd 全量验收：正视（副本）、动作只播一次、气泡与语音同长、待机 smile01、有附加表情保持、句间 0 空隙、TTS 晚到自愈。

---

## §12 2026-11-19 动作期间「脸部参数提前恢复」排查与修复（S2 D-046/D-047）

用户 17:27 反馈：待机正视 ✅，但动作播放期间脸部参数提前恢复（笑时眼睛提前变回平常大小）。

### 12.1 排查（S2 D-046，只排查不改）
- 新增只读探针 pet/selfcheck.py --face-probe（直接读 Lua 引擎当前参数，逐帧采样）。
- **根因 H2**：hold_last_frame 只冻 motion 状态没冻脸——smile02 的 EYE_L_OPEN=0.000 保持到 motion_finished(4.671s)，**finish 那一帧被引擎眨眼管理写回 1.000**（body 姿势仍保持）→ 用户视角"动作没结束眼睛先恢复"。
- H1 次要放大（clear_expression 使恢复变 0.5s 渐变）；H3（动作文件原生）排除；H4（idle 抢占）本 case 不成立但短语音有风险。

### 12.2 实现（S2 D-047，A′+C，已验收）
- **A′ hold 锁脸 + 微生命**：播放期间 33ms 滚动采样、finish 边沿取最后一帧快照；hold 期间每帧重放面部参数；眨眼补偿（末帧睁眼时每 2–4s 眨眼）、眼球微动（±0.03–0.05 正弦）；呼吸/身体/头部不锁；hold 上限 10s。
- **C idle 排队**：idle01 在动作未播完时排队，motion_finished 后执行（防短语音抢占）。
- 自证：--face-probe PASS（面部锁 差0.000 / 呼吸幅度 0.4562 / 对照 B 仍复现 H2）；--act PASS；**11 套测试全绿**。

### 12.3 模型库 Junction（首脑）
- 副本真实路径 pp/resources/models_patched/mashiro/casual_winter-2023/；其余服装/角色用 Windows 目录 Junction 补全 → 	est_render_s2 修复（之前因 models_dir 切换缺失）。
- 结构说明 
esources/models_patched/README.md；原包 dig/models 0 改动。

### 12.4 待用户
重启 run.cmd 验：动作期间脸不提前恢复 / 保持末帧时仍有眨眼呼吸 / 短语音长动作 idle 不抢占 / 其它不回归。

---

## §13 2026-11-19 17:56 用户真机三轮对话验收（A′/C/气泡/空隙/双播）

日志 logs/run-20261119-175104.log（17:51:04 启动）三轮对话复核：
- 首音：R1 4897ms（首段合成 3.6s 慢）/ R2 1825ms / R3 2037ms（hybrid 预取 2 段生效：等待 1249/555/462ms）；
- 3 段回复：第 3 段均在播放期间追加（hybrid 追加第 3 段），**无「等待下一段」空隙**；
- 动作：R1/R2 各只发一次 surprised01（D-006p 双播修复生效），R3 无动作；
- hold：锁定面部参数 20 项 + hold 微生命：眨眼=on 眼球微动=on hold上限=10000ms；
- 回待机：SpeakEnd 后 0.4s 发 idle01；无附加表情 → 400ms 后恢复 smile01；
- 气泡：SpeakStart ttl=30000 → SpeakEnd replace ttl=1200（时长≈语音）；
- 用户结论：**面部参数符合预期**。

---

## §14 2026-11-19 23:08 SenseVoice ASR 验收 + D-050/D-052（右键、口型上限）

### SenseVoice（S3a/D-051，teammate `s3a-asr`）
- 后端：`host/voice/asr_sensevoice.py::SenseVoiceAsr`（numpy PCM→16k mono s16 WAV→subprocess exe→stdout 文本；stderr 只进 debug；超时/非零/垃圾输出→AsrError）。
- 工厂：`asr.backend` ∈ {faster-whisper, sensevoice, stub}；失败按 `backend_fallback` 回退（拒绝 stub）；`prepare_asr_backend` 已自证"坏路径→faster-whisper 3.67s 真加载+warning"。
- 测试：`tests/test_voice_asr_s3a.py` **36/36 PASS**（原 18 + 新 18；KWS 权重 ACL 一条按设计 skip）。
- 真机直比（CPU，3 条 selftest wav）：SV 1.38/1.44/1.00s、whisper 1.16/1.19/1.14s；**SV 准确度更好**（「晚上好」vs whisper「万伤好」）、加载 1.23s vs 4.76s；端到端「说完→出字」SV 938–1125ms vs FW 1063–1157ms。
- **默认切换**：`shared/config.py` DEFAULTS `asr.backend="sensevoice"`（回滚一行）；运行时 config.json 同步改为 sensevoice；失败自动回退 whisper。
- 环境事实：CUDA 版 exe 即使 `--backend cpu` 也要求同目录 `cublas64_13.dll`/`cublasLt64_13.dll`（已归档，资源 761.5MB，gitignore）；RTX 5070 sm_120 与 arch86 包不匹配 → 默认 cpu；若用户给 vulkan 包再补对比。
- 待用户：真麦验收 `host/voice/selfcheck_s3a.py --mic 10 --device 1`（说「小真白，你好」）。

### D-050（S2）右键「打开聊天窗」修复
- 根因：`pet/main.py::_open_chat_via_double_hit` 取点=`canvas_w/2, canvas_h*0.3` → 落在模型上方空白区 → `hit_test` 空 → `request_hit` 直接 return（静默不发 pet.hit）→ host 端 450ms 双 hit 永不成立。
- 修复：取 `window.crop.bbox` 中心偏上 45%，45%→55%→35% 多候选回退；全 miss / request_hit 返回空都 log.warning；`tests/test_menu_s2.py` 4 条 PASS。
- 首脑复核：pet 回归全绿，已提交 `cca670a`。

### D-052（首脑）口型上限 A/B
- 用户要求"先只把上限改到 0.63"：新增 `voice.lip_max_open=0.63`，host `viseme.LipSyncState(max_open)` 电平/张嘴上限 + pet 渲染 `widget.set_lip_sync_max_open` **两侧同键**；单测 0.63 生效（level 0.63 / mouth_open 0.567），voice 回归 68 条绿。
- 探针补充：0.55→0.80 视觉嘴部像素几乎不变（模型嘴部几何不敏感）→ 0.63 效果可能有限，等用户实测；回滚=改回 0.55 或 `git revert 06d61c1`。

---

## §15 2026-11-19 23:26 第三任首脑接任（交接自检 + 用户优先级 + 真机值守 + 两条表情 bug 转 S2）

### 15.1 交接自检（A8 清单）
- 读齐 HANDOVER §A / BRIEF / LIVE-STATE / BOARD。旧首脑 23:21:51 又提交 `6a011d6`（右键 kime bug 根因规格 + HANDOVER §A3.3 交接同步），已作为交接输入接收。
- **基线 7/7 全绿**（委托验证代理串行跑、全 exit=0）：senses 21/21、proactive 25/25、brain ALL(39)、integrate_quit 6/6、tts_recovery 9/9、voice_gsv 68/68、voice_asr 36/36（含 1 条已知 KWS 权重 ACL skip）。
- git 干净 @`6a011d6`；哨兵重挂 1 个（job `pwsh-93`，14400s/10s）；看板 8788 旧会话终止→已重启（job `pwsh-97`）；TTS 9880 外部在跑（未动）。
- 用户当前实例 `logs/run-20261119-231455.log`（23:14:55 启动，含 D-050/D-053 最新代码）。

### 15.2 用户裁决（@23:22，多选，按此顺序）
① 值守真机验收 → ② 环境债/vulkan ASR 对比 → ③ 修日志管道（批次 C）→ ④ 并行派 S6d 做 M5 批次 A。M4 阶段3 本次未选（挂起）。

### 15.3 派工（3 个 teammate + 任务板，写作用域已声明；队友一律不 commit，首脑统一复核提交）
- `s6e-logpipe` → **task-1**：host 内 UTF-8 FileHandler 落盘 `_data/logs/`，去中文错码+120 字截断；写 `host/main.py`（仅 logging 接线）/`host/logging_setup.py`/`run.cmd`/`tests/test_logging_s6.py`/`progress-S6e.md`。
- `s6d-sync` → **task-2**：M5 批次 A（设置窗地基+角色/LLM/语音 3 页+托盘设置入口+`tests/test_settings_s6.py`）；禁改 `host/main.py`，接线待 task-1 完成后另派；6 个待拍板点不实现。
- `s3a-asr` → **task-3**：vulkan 后端对比（不切默认 `asr.backend=sensevoice`）+ ASR ACL 环境债（`diagnose-windows-sandbox-acl`）。

### 15.4 值守真机验收证据（`run-20261119-231455.log`，解码后原样）
- **右键「打开聊天窗」✅ 真机通过**（D-050 验收）：23:18:27 / 23:19:43 `右键菜单：打开聊天窗 → 命中 'body' @ (272, 694) → 连发两次 pet.hit`；host 两条 `<- pet.hit` 间隔 125ms → 打开/聚焦聊天窗，`activeWindow='BandoriPet · 仓田真白（聊天窗）'`。
- 双击桌宠开聊天窗 ✅ 23:16:46（`input.hasFocus=True`）；启动不抢前台 ✅；聊天窗启动可见 ✅。
- M4 值守 ✅：`[senses] #180 state=coding idle=1s probe=0.58ms`（首次冷启 37.22ms 超预算 warning 1 次）；`[proactive] 静默（conversation_active(60s<180s)）零 token` 闸门正常。
- 对话链 ✅ 23:17:08：hybrid 3 段播放 7.04s、句间无空隙、SpeakEnd→气泡 ttl=1200ms、lip ~33ms 帧。

### 15.5 表情 bug 两条（同源，均已进 directive-S2，待用户转告 S2）
- **D-051（旧首脑 @23:21 定位并提交 `6a011d6`）**：右键「打开聊天窗」用两次合成 `pet.hit` 实现，`Bridge.request_hit` 顺带触发本地点击反应（region=head → `kime01` hold 5s）把 `smile01` 盖掉，直到下一轮对话才恢复 → 用户 23:20 实拍「按完变生气/kime 脸」。修法：`request_hit(react=False)` + 回归测试。
- **D-054（新首脑 @23:26 值守发现）**：`play_expression(hold_ms=None)` 用 `float("inf")` 表永久，临时 hold 被 `max(inf, …)` 吸收 → `_restore_expression_if_current` 里 `int(inf)` 抛 `OverflowError`（每轮动作/真实点击必现，23:16:59 / 23:18:41 / 23:19:57 三次），hold 上限 10s 兜底强制回 idle。修法：非有限值短路 / 分离「永久保持」与「有限 hold」语义 + 回归测试。**与 D-051 共享 play_expression 语义，建议一起修。**
- 纪律：主线不动 `pet/`（交接要求交 S2）。

### 15.6 待用户
- 把 S2 会话叫起读 `directive-S2.md`（D-051 + D-054 一起修；真机复验「右键菜单后表情保持微笑」+「动作/点击后表情不 10s 跳变」）。
- 真麦 SenseVoice：`cd "D:\mashiro dsh\app"; D:\mashiro dsh\.venv\Scripts\python.exe host/voice/selfcheck_s3a.py --mic 10 --device 1`（说「小真白，你好」）。
- M4 挂到 ≥1h 后回看 `[senses]`/`[proactive]`；托盘 ^ 固定；口型 0.55 观感。
- 若旧首脑会话仍开着：请它只当顾问，别再写 directive / 提交（避免双写）。

### 15.7 纪律
- 用户在用机器：测试不弹窗/不出声/不重启运行中进程/不动 TTS；所有改动走 git 但首脑统一复核提交；契约 v2 不动。
- 日志管道修复前查看旧日志需「可逆解码」：UTF8 读入 → cp936 编码回 bytes → UTF8 解码（否则中文全错码、每行≤120 字）。

---

## §16 2026-11-19 23:27 S2 D-051 复核通过 + 下一项 D-054

- S2 报告（`progress-S2.md` 顶部 @23:25）：`PetBridge.request_hit(..., *, react=True)`，菜单两次合成 hit 用 `react=False`；修前 `pet.hit=2/on_click=2` → 修后 `pet.hit=2/on_click=0`；真点击仍 `on_click=1`；`tests/test_menu_s2.py` 扩到 7 条 ALL PASS。
- 首脑复核：独立复跑 `tests/test_menu_s2.py` → `menu self-check: ALL PASS`（exit=0）；diff review 无问题（契约 v2 未动、payload 未变、真点击行为保持）。**已提交 `f54acbe`**。
- 重新评估后派给 S2 的下一项：**D-054**（`play_expression(hold_ms=None)` 的 `inf` 永久语义被临时 hold 的 `max(inf, now+hold)` 吸收 → 恢复定时器 `int(inf)` OverflowError）。新增 insight：**D-051 只挡掉菜单合成 hit；真实单击桌宠仍会触发 `kime01 hold=5000ms` → 同一 OverflowError**，所以修 D-054 后「单击→约 5s 恢复微笑」才对。
- directive-S2 新增 **D-055**（复核回执 + D-054 交接 + 用户真机验收清单 4 条）。
- 重启时机：S6e 正在改 `run.cmd`/`host/main.py`（日志管道），**暂不让用户重启**；等 S6e 收工复核提交后再统一通知用户重启，一次验完 D-051 + 新日志。
- 队友状态 @23:27：`s6e-logpipe` 已产出 `host/logging_setup.py` + `run.cmd`/`host/main.py` 改动（在建）；`s6d-sync` 已产出 `host/ui/settings.py` + `tray.py` 改动（在建）；`s3a-asr` 仍在跑（未见文件产出）。

---

## §17 2026-11-19 23:32 三条并联收工 + ACL 债修复 + M5 接线

### 17.1 S3a task-17（已提交 `96f5ed1`）
- vulkan（RTX 5070 Laptop / driver 617.14 / Vulkan 1.4.341）与 CPU 同 gguf 同 wav：文本**逐字一致**、无 access violation；但推理 done 慢 **3.77×/3.56×/3.00×**、墙钟 2.70×/2.64×/2.07×、启动 +0.26s → **默认保持 CPU/sensevoice 不变**（未切），包归档 `resources/asr/funasr-llamacpp-vulkan/`（50MB，gitignore）。
- 结论：小模型 + 每次 subprocess 重载 254MB 模型，GPU 固定开销吃掉收益。

### 17.2 ACL 环境债修复（首脑，带批准 unconfined 跑 skill 脚本）
- `diagnose-windows-sandbox-acl`：`GRANTED=3`（`app\resources\asr`、`app\resources`、`app` 补 WRITE_OWNER）；target verdict `NOT_THIS_CLASS`；`nextAction=verify_original_confined_operation`。
- 受限复验通过：`tokens.txt` 可读、目录 18 项可列；`tests/test_voice_asr_s3a.py` **36/36 PASS**，KWS `test_kws_keyword_encoding_matches_real_vocab` 已真跑（**skip 消失**）。
- 恢复记录/撤销命令在 `D:\mashiro dsh\.acl-recovery\`（3 份 acl-backup-*.json + .ps1）。
- `_data/test-tmp\m700*`/app 根 `s6-ui-test-*` 残留：无测试引用，不阻塞，暂不清。

### 17.3 S2 D-054（已提交 `59a8bfd`）
- 修法：永久保持（hold_ms=None）`_expression_hold_until=inf` + `_persistent_expression`，**不排恢复定时器**；临时 hold 用**有限**截止时间（不再 `max(inf, now+X)`）+ `_expression_restore_to`；`_restore_expression_if_current` 加 `math.isfinite` 防御，到期优先恢复持久表情，无则回 default。
- 自证：修前 `int((inf-clock)*1000)` 抛 OverflowError；修后 `hold_until=7.000` → 到期无异常 → 恢复 `smile02`、pending timers=0；`tests/test_act_s2.py` 19 条（+4）ALL PASS；七个测试 + `--act`/`--face-probe` 全绿；口型未动。
- 首脑独立复跑 `test_act_s2.py` ALL PASS；diff review 通过 → 提交。

### 17.4 S6d M5 批次 A 切片 1（已提交 `994ca3a`；接线 `cec3e00`）
- `host/ui/settings.py`（新建）：非模态设置窗地基 + 3 页 32 字段（角色 8/LLM 12/语音 12），草稿模型（打开只读、保存只产 payload，不写 config.json），校验/恢复默认/api_key 掩码；6 拍板点集中 `PENDING_DECISIONS` 留接口。
- `host/ui/tray.py`：注入式 `settings_opener` + `set_settings_opener()/request_settings()` + `settings_requested`；默认菜单保持 4 项。
- `tests/test_settings_s6.py` **78 项 ALL PASS**；首脑独立复跑 PASS；`test_ui_s6.py` 60/60 PASS。
- **首脑接线** `host/ui/app.py`：`TrayController(..., settings_opener=self.open_settings)` + `UiBridge.open_settings()`（非模态，已可见则 raise/activate）+ `on_settings_saved()`（v1 只记日志+聊天窗提示，**不写 config**）；接线后 test_ui_s6 60 / test_settings_s6 78 双绿。

### 17.5 待办 / 重启时机
- **等 `s6e-logpipe`（task-1 日志管道）收工** → 首脑复核提交 → 统一通知用户**重启一次**，一次验：D-055③ 四条 + 新日志中文/长行 + 托盘「设置…」入口。
- 6 个拍板点已汇总待用户：即时生效边界 / 主题 / 热键 / 打包形态 / 崩溃恢复 / 清空历史（批次 B/C 前定）。
- 用户会话策略变化（非项目状态，记录）：23:30 起审批提示关闭、文件策略切 full access。

---

## §18 2026-11-19 23:35 日志管道复核提交 + 全部代码改动落库（可以重启）

### 18.1 s6e-logpipe / task-1 复核（已提交 `65dfcee`）
- 首脑独立复核：
  - `run.cmd` 字节检查：**6475 B、nonASCII=0、bareLF=0**（纯 ASCII+CRLF，坑#2 不复现）；无 `*>>`/Tee-Object。
  - 新日志证据文件 `_data/logs/run-20261119-232953.log`：**无 BOM**（首字节 `20 30`，即 `"20"`）、34 行、maxLine=**170**、>120 字行 **9 条完整**、中文 `你好` 正常。
  - `tests/test_logging_s6.py` **7 项 ALL PASS**（含 641 字长行 687 字不截断、`-m host.main --once ... --no-tts --port 0` 落盘 `run-*.log`、中文原样、幂等）；回归 `test_integrate_quit` 6/6、`test_tts_recovery` 9/9 全绿。
- 方案：`host/logging_setup.py`（FileHandler UTF-8 / 无 BOM / 不折行 / 幂等 / 目录不可写不拦启动；env `MASHIRO_LOG_DIR`、`MASHIRO_LOG_CONSOLE`）；`host/main.py` 仅换 `basicConfig → setup_logging(level, console=not args.ui)`；run.cmd 重写 137 行：`"%PY%" -m host.main %PSARGS% 2>> _data\logs\console-<ts>.log`（cmd 字节级捕获，只留启动/退出提示）。
- 已知边界（接受）：argparse 参数错误发生在 logging 初始化前 → 该情形无文件日志；`tests/m0_smoke.py` 的 DSH 沙箱管道 EPERM 属环境债（与本次无关）；旧 `app/logs/` 保留不删。

### 18.2 当前 git 状态（全部落库，工作区应干净）
`f54acbe` D-051 → `59a8bfd` D-054 → `994ca3a` 设置窗地基 → `cec3e00` 设置入口接线 → `96f5ed1` S3a task-17 → `65dfcee` 日志管道。
旧会话的 `run-20261119-231455.log` 仍可留作历史；**从下次重启起，日志在 `app/_data/logs/run-<ts>.log`（UTF-8，可直接读，无需解码）**。

### 18.3 已通知用户：可以重启验收（清单见 BOARD §3 优先级链）
重启后首脑值守项：① 右键菜单表情保持微笑 ② 单击约 5s 恢复微笑 ③ 无 OverflowError/无 10s 跳变 ④ 新日志生成且中文正常 ⑤ 托盘「设置…」可开设置窗（v1 保存只记日志）。用户重启后首脑直接读 `_data/logs/run-*.log` 复核，不再需要 cp936 可逆解码。

### 18.4 6 个待用户拍板点（批次 B/C 前；首脑建议默认，用户可改）
| # | 拍板点 | 首脑建议默认 |
|---|---|---|
| 1 | 设置「即时生效」边界 | v1：保存写 config；LLM/ASR/TTS/模型/热键标「需重启」，界面类即时生效 |
| 2 | 主题 | v1 固定浅色；深色留批次 B/D |
| 3 | 热键 | 批次 C 用 Win32 `RegisterHotKey`（沿用配置 `Ctrl+Shift+Space`），不引第三方库 |
| 4 | 打包形态/体积 | 暂缓（用户此前说暂不发布）；先处理 junction 债 |
| 5 | 崩溃恢复语义 | 轻量 `_data/host.lock` + 首启检测提示，不做自动恢复 |
| 6 | 「清空历史」语义 | 聊天窗「清空」=仅清当前显示不动 DB；设置内「清除全部记忆」二次确认 |

### 18.5 值守状态
- 哨兵已重挂（唯一）；看板 8788 在跑；TTS 9880 在跑；用户实例（旧代码，23:14:55 启动）未动，等用户自行重启。
- M4 观测数据已累积 `[senses]` ~#270（state=coding，probe 0.58–0.69ms）；proactive 闸门记录正常。

---

## §19 2026-11-19 23:39 收工快照（用户退出会话；下次接手先读本节）

### 19.1 保存点
- git HEAD：`2fd330a`（本节提交后为最新；**工作区干净，无未提交改动**）。
- 本日新增提交：`f54acbe` D-051 / `59a8bfd` D-054 / `994ca3a` M5 设置窗地基 / `cec3e00` 设置入口接线 / `96f5ed1` S3a task-17 / `65dfcee` 日志管道 / `2fd330a` 值守收官文档。
- 环境：**哨兵/看板是本会话后台任务，会话退出即终止** → 下次开工必须重挂哨兵（`watch_progress.py --timeout 14400 --interval 10`，只挂一个）+ 重启看板（`live_server.py --port 8788`）；TTS 9880 由外部提供（本次未动）。
- **用户已重启**：23:36:00 起运行新代码实例；新日志 `app/_data/logs/run-20261119-233600.log`（**UTF-8 可直接读**）；旧 `app/logs/` 保留为历史、不再写入。

### 19.2 重启后新日志实测证据（首脑已读 `run-20261119-233600.log` + `console-*.log`）
- ✅ **日志管道**：UTF-8 直读无错码、无 BOM，首行 `[host] 日志文件：…`；stderr 捕获 `console-*.log` 正常（不再有 120 字截断）。
- ✅ **托盘「设置…」入口**：启动即见 5 项菜单「显示宠物 / 打开聊天窗 / 静音 / 退出 / 设置…」。
- ✅ **D-051**：23:36:07 / 23:36:10 两次右键「打开聊天窗」→ console `连发两次 pet.hit（合成点击 react=False，不触发本地反应）`，**无 `click x=` / `expression 'kime'`**；聊天窗正常打开聚焦（input.hasFocus=True）。
- ✅ **D-054**：一轮对话（23:36:40 发送 → 9.76s 语音 3/3 句）后**无 OverflowError / Traceback**、无表情 10s 跳变迹象。
- ✅ 对话链/M4：气泡 ttl 正常、`[senses] #60 state=coding probe 0.89ms`、`[proactive]` 闸门正常；冷启 1 次 `采样超预算 13.47ms` warning（可接受）。
- ⚠️ 待观察：23:36:58 拖动后 `pet.hit 未发送：hit_test 在 (235,531) 没命中模型`（D-050 新增 warning；未确认是否点击空白处，属预期/下次观察）。
- ❌ 未验：单击桌宠「约 5s 恢复微笑」、设置窗实际打开、真麦（用户提前离开）。

### 19.3 下次接手的待办（按优先级）
1. 重挂哨兵（唯一）+ 重启看板 8788；读 `HANDOVER-LEAD.md` §A（含增量）+ `LIVE-STATE.json` + 本文件 §18/§19。
2. 用户真机补验：① 单击桌宠 → 约 5s 恢复微笑（D-054）② 托盘「设置…」打开设置窗（v1 保存只记日志、不写 config）③ 真麦 `selfcheck_s3a.py --mic 10 --device 1` ④ M4 挂 ≥1h 回看 `[senses]`/`[proactive]`。
3. 6 个拍板点（§18.4 已给建议默认）等用户确认 → 批次 B（其余 3 页 + 托盘常听开关 + 聊天窗重发/清空）；批次 C（热键/自启/单实例/崩溃恢复；日志管道已完成）。
4. 可选清理：`resources/asr/funasr-llamacpp-vulkan/` 50MB（vulkan 负结果归档，可删）；`_data/test-tmp` ACL 残留不阻塞测试；旧 `app/logs/` 历史保留。
5. M4 阶段3（冷却持久化/设置项/误判 app_map）用户上次未选，等点头；S1 老首脑会话若仍开着只当顾问（别双写）。
6. 分支/队友状态：所有 teammate 已收工 inactive，任务板 task-1/2/3 全部 completed；下次需要时用 `spawn_teammate` 按 §A4/§11.1 重建（文件名即交接介质）。

---

## §20 2026-11-20 12:45 隔夜接手：S2 交接 + 双击 kime bug + 记忆库架构派工

### 20.1 开工状态
- 仓库基线 `c49dc32`；本轮首提交 `6cb5fc6`（S2 交接件入库）；哨兵/看板已重挂（jobs `pwsh-14`/`pwsh-15`）。
- 用户 **12:35:15 重启实例**（新代码，运行中）；日志 `_data/logs/run-20261120-123516.log` / `console-20261120-123515.log` **UTF-8 直读正常**。
- `config.json`：`pet.scale=1.0`（用户 12:38 右键菜单点了「缩放重置为 100%」）→ D-049 竞态风险暂时降低，但代码 bug 仍在。
- 隔夜无异常；旧 `logs/` 未再写入。

### 20.2 S2 旧会话交接（已收）
- 旧 S2 会话 33 轮收工，产出 `docs/HANDOVER-S2.md`（状态/待办/规则/代码地图/spawn 模板）→ 已提交 `6cb5fc6`；旧会话不再叫醒。
- 交接发现编号疑点：`HANDOVER/BOARD` 的「S2 D-049 交付」与代码不符——commit `ead5dbb` 的 D-049 其实是「口型 MOUTH_SCALE 移出 hold 锁」；**启动缩放≠1 的 fit 竞态（HANDOVER-S2 §4）代码无修复痕迹**。
- **首脑裁决：D-049 仍要修**（风险仍在：用户随时可能再放大后重启）。
- 新智能体 `s2-carrier` 已 spawn（fresh，task-4），接手 `pet/**`；@12:44 已写回执开工。

### 20.3 用户 12:42 反馈：双击面部 → kime → 无表情待机（P0）
- 真机证据（`console-20261120-123515.log`）：12:38:30 双击两击各自 `click → region=head motion='surprised' expression='kime'` → kime01 hold=5000；12:38:33 `surprised` hold_last_frame 锁脸（上限 10s）；12:38:35 表达式层恢复 smile01；12:38:43 hold 上限强制回 idle → 用户看到「无表情待机」。
- 期望：① 双击=开聊天窗手势，**不产生点击反应/表情变化**（pet.hit 仍发 2 条）；② 单击保留反应，结束后**视觉回 smile01**；③ hold 锁脸/微生命/末帧保持不回归。
- 已写 `directive-S2.md` **D-056**（修复方向 A：点击反应延迟 ~250–300ms、双击取消；并排查「hold 上限回 idle 后未重 apply idle expression」）→ 交 `s2-carrier`（task-4，先 P0 后 D-049）。

### 20.4 用户新需求：右键菜单「记忆库」查看/编辑（先架构，对齐 S4）
- 原话：「给右键选项中添加可查看和编辑的记忆库（这个先提出架构，根据我们S4的安排再看看）」。
- 已派 **`s4-memory`**（fresh，task-5）：只做架构提案 `docs/design-memory-library.md`——现状盘点（`host/memory/` 数据模型 + pet 右键菜单 + host UI 模式）、目标 UX（只读 v1 / 可编辑 v2 分期）、入口链路 3 方案对比（A 契约 v3 新消息；B 复用 D-051 合成 hit 扩展；C host 侧入口）、后端 API/并发/缓存失效、数据安全与回滚、与 S4 衔接、待拍板问题、测试策略。**不写码、不改 DB、不 commit**。
- 关键约束：契约 v2 冻结（新增消息类型需 `PROTOCOL_VERSION+1` + 用户同意）；右键菜单在 pet 进程、记忆库在 host 进程（双进程总线）。

### 20.5 拍板点 / 值守
- 用户 12:42 明确「**拍板点先不急**」→ §18.4 六个设置决策**挂起**，不阻塞。
- 用户真机补验「单击约 5s 恢复微笑」与双击 bug 同源，等 `s2-carrier` 修好后一起验。
- 待办：等 `s2-carrier`（task-4）、`s4-memory`（task-5）汇报 → 首脑复核/提交 → 向用户汇报架构方案与修复结果。

---

## §21 2026-11-20 12:52 记忆库架构提案交付（task-5 完成，待用户拍板）

- `s4-memory` 完成 **task-5**（只写文档：未写码/未碰真实 DB/未 commit，首脑复核后提交 `1ce19c9`）：`docs/design-memory-library.md`（586 行）+ `docs/progress-S4m.md`。
- 核心结论：
  1. **记忆窗只能在 host 进程**（SQLite 唯一写入口 `host/memory/db.py` + 全部 Qt 窗口都在 host；pet 只渲染）→ 唯一要决策的是「pet 右键 → host 开窗」的跨进程入口。
  2. 推荐 **A：契约 v3 新增 `pet.menu{action}` 消息**（顺手把「打开聊天窗」从 D-051 两次合成 hit 迁过来清债）；**C（托盘/聊天窗注入式入口）作辅助+降级必做**；若用户不愿升契约 → **B（`pet.hit` 的 `button="menu:*"` 标记）作只读 v1 过渡并留债**；D（pet 进程自建窗）不推荐。
  3. **v1 只读零 DB 迁移/零契约改动**（新增 `host/ui/memory.py` + `host/memory/librarian.py` + UiBridge 薄 async 包装，照抄现有 Qt↔asyncio 桥）；**v2 可编辑也可零 DB 迁移**（UPDATE 现有列 + `memory-audit.jsonl` + `data/backups/` 的 `Connection.backup()`），只有「手动条目 pinned 防淘汰」需一次小迁移。
  4. 缓存结论：**不需要失效机制**——记忆注入每轮实时读库，编辑天然下一轮生效；记忆块在最后一条 user 消息，不影响 LLM 前缀缓存。
- **重要现状发现（真库只读证据 @12:44）**：`character_memories = 0`、86 条 `turn_traces.memory_refs_json` 全空 → v1 若只展示条目会**空窗**。根因：`_turn_index` 是**进程内计数** + `extract_after_turns=20` → 短会话永远不提炼（`meta` 无持久化水位，`db.py` docstring 提过未实现）。→ v1 必须带「关系只读卡 + **注入预览**（复用 `relationship.build_memory_block` 同源）+ 空态解释」；建议把抽取水位修复纳入 S4 后续（Q12）。
  - 另发现 S4 现状差异：`build_memory_block` 用 `db.search_memories(user_key)`（`db.py:485-489` **只按 user_key 过滤**）→ 多角色时会混入其它角色记忆（建议改为 `character IN (?, '__global__')`，单角色暂不可见）。
- **14 个待拍板问题**（`design-memory-library.md` §6.3，均带建议默认）。最关键 6 个：
  - **Q1** 契约是否允许升 v3？（建议：允许 → A）
  - **Q2** v1 先只读，还是直接做可编辑？（建议：先只读验收 → v2 编辑）
  - **Q3** 展示范围是否含「注入预览 + 关系只读卡 + 他最近说过」？（建议：含，否则空窗）
  - **Q5** 手动条目是否 `pinned` 防淘汰（=一次小 DB 迁移）？（建议：加）
  - **Q12** 是否近期修 S4 抽取节流（否则记忆库长期空）？（建议：纳入 v1.5）
  - **Q13** 是否同时加托盘/聊天窗辅助入口？（建议：是，托盘默认 4 项基线不破）
- 排期建议：**v0（host 只读窗 + 辅助入口）不依赖契约决策，可先派**；入口 A/B 的 pet 侧必须**串行在 `s2-carrier`（task-4）收工之后**；契约文件由首脑主刀。建议 implementer 名 `s4m-impl`。
- 待用户拍板后：首脑派 implementer（v0→v1→v2 分批）。

---

## §22 2026-11-20 12:57 S2 D-056 两段交付并复核提交（task-4 completed）

- `s2-carrier` 完成 **task-4**（D-056 ①P0 ②P1，均未 commit）→ 首脑全量复核后提交 **`1d3df90`**（12 文件，+1779/−61）。
- **P0 根因确认**：双击 = 两次真点击各自播 `surprised`+`kime01(hold 5s)`；`surprised` 播完进 hold 末帧锁脸 20 项（上限 10s）→ 5s 表达式层恢复的 smile01 被锁脸盖住；10s 强回 idle 时 `_apply_default_expression` 只设 model default（空表情）→ 用户看到「无表情待机」。
- **P0 修法**：新增 `pet/click.py` 手势门（Qt-free；本地点击反应延迟 280ms，窗口期内双击 → 取消）；`window.py` 单击**立即** `request_hit(react=False)` 发 `pet.hit`（host 450ms 双击判定零改动）、双击回调取消本地反应；`bridge.react_hit` 延迟反应入口；`act.py` 点击反应**不 hold 末帧** + `_apply_default_expression` 恢复链（持久表情→idle_expression→default）→ 「5s 到期」与「hold 上限兜底」两条路径视觉都回 smile01。
- **P1 D-049 修法**：`bridge.begin_fit/end_fit` 门闩（fit 期间 `pet.view` 只暂存不改画布）；`main._fit_once()`（可单测）用**实测** widget.size 做 `set_base_fit`（不一致 warning+retry）；`fit_cache` 脏 bbox 校验丢弃重扫；fit 后按 host 比例 `apply_scale(force)` 再补 view 非画布字段。
- **首脑独立复核（全量）**：9 个测试 ALL PASS（原七 + `test_click_s2` 6 条 + `test_fit_race_s2` 5 条）；`--act` PASS（A′ 面部锁 1 次）；`--face-probe` A′ PASS（面部锁/呼吸/micro-life 未回归）；`--fit` 全 PASS；`--report` OK。diff review：契约 v2 未动、`host/**` 未动、口型行为未动。
- **剩余**：**用户重启 `run.cmd` 后按 `manual-checks.md` ⑪（双击/单击手势）⑫（重启缩放≠1）真机验收**；已知边界：双击取消窗口 280ms（正常双击 65ms 无感）。
- `s2-carrier` 已收工（task-4 completed，teammate inactive）；pet 分支待命；D-049 编号混淆已澄清（`ead5dbb` 那条其实是口型 MOUTH_SCALE）。

---

## §23 2026-11-20 13:10 用户裁决记忆窗 A+全默认；单击 kime 新问题 → S2 梳理 + S1 架构；三路派工

### 23.1 记忆窗：用户拍板（@13:07）
- **方案 A（契约 v3 新增 `pet.menu`）+ 14 问全按 `design-memory-library.md` §6.3 建议默认** → 已记录 `design-memory-library.md` **§9 用户裁决**。
- 派工：
  - `s4m-impl`（新 spawn）→ **task-7**：v0/v1 host 只读记忆窗 + 托盘/聊天辅助入口（不依赖契约；`host/memory/librarian.py` 新 + `host/ui/memory.py` 新 + `app/tray` 接线 + `tests/test_memory_ui_s4m.py`；注入预览复用 `build_memory_block` 同源）。
  - `s4-memory`（唤醒）→ **task-8**：Q12 抽取水位持久化（`meta` kv，跨会话累计）+ 跨角色注入过滤修复（`character IN (?, '__global__')`）+ 测试。
  - **task-9**（blocked_by task-6/7）：契约 v3 `pet.menu`（**首脑主刀** `shared/contracts.py` + `docs/contracts.md` + 契约测试 + `PROTOCOL_VERSION 2→3`）；pet 侧右键「记忆库…」（S2）；host 侧分发（s4m-impl）。
- 共享文件注意：`host/memory/db.py` 由 s4m-impl（只读方法）与 s4-memory（meta 写方法）并行小改 → 已叮嘱「改前重读、只追加各自小块、不重构」。

### 23.2 单击交互问题（用户 13:07：「单击模型只会出现 kime 表情，模型单击交互还存在问题」）
- 真机证据（`_data/logs/console-20261120-125826.log`，用户 12:58:26 重启新代码）：连续 8 次单击全部 `click … area='body' -> region=head motion='surprised' expression='kime'` → `kime01 hold=5000ms`（12:58:34/38/39/46/47/54/55、13:01:27）→ **region 恒 head、motion/expression 恒定**，比 BandoriPet 原版明显退化。
- 用户指示：**先 S2 梳理点击→动作/表情逻辑（不改码）→ 老首脑 S1 给 BandoriPet 点击交互架构 → 再实现**，不要重复造轮子。
- 已派 `s2-carrier` → **task-6 / directive-S2 D-058**（只分析）：产出 `docs/analysis-click-s2.md`（完整链路+为何恒 head/surprised/kime+对照 `dig/` 原版+给 S1 的 3–5 问），**本轮禁止改 pet/**。
- **S1 沟通渠道（用户问过＝指定）**：`docs/replies-S1.md` **第十二轮 @13:10 已写**（架构/区域划分/动作表情选择规则/移植清单/文件:行号，不改码）；S1 答到 `docs/review-S1.md`（哨兵盯）。**需用户把 S1 会话叫起** → 读 `replies-S1.md` 第十二轮 → 写 `review-S1.md`。
- 实现任务 **task-9** 已建（契约 v3 pet.menu + 右键盘入口），blocked_by task-6/task-7。

### 23.3 值守
- 用户 12:58:26 重启的新代码实例在跑（日志 `run-20261120-125826.log` 正常）。
- D-056 双击链路已生效（双击路径无 kime）；**单击反馈单一**为独立问题，正在梳理。
- 哨兵重挂；三路 teammate：`s4m-impl`/`s4-memory`/`s2-carrier` 均在跑。

---

## §24 2026-11-20 13:16 S1 架构答复到（只差 S2 分析 → 实现点击交互）

- **S1（老首脑/源码顾问）答复已到**（`review-S1.md` 顶部 @13:14，第十二轮回复，很快）：BandoriPet 原版点击交互 = **7 区域 + 三级回退 + 无冷却/无权重**：
  - 区域（`live2d_click_actions.py:92-138`）：`area∈{head,face}` 直接 head；否则用 `hit_area_bounds` 归一化 `x_ratio/y_ratio`；`y_ratio<0.38`→head，`<0.64`→upper_body 否则 lower_body；`x_ratio<0.38`→left、`>0.62`→right、否则 center（共 7 区域）。
  - 动作/表情（`pet_window.py:3308-3338` + `live2d_click_actions.py:21-50`）：三级回退 ① 配置 `click_motion_actions[region]`（`__none__`/`__random__`/具体名）→ ② `_AUTO_BUCKETS[region]` **两张 bucket 顺序试 + `random.choice`（优先预热）** → ③ 全量随机；**expression 只来自配置，原版点击不自动挑表情**；无冷却/无防重复/无权重；双击是独立回调，无长按；**原版无 hold**（我们的 D-047 hold 是新加的，点击动作已不 hold）。
  - 关键判断：我们「region 恒 head + motion 恒 surprised + expression 恒 kime」= **三级回退被短路成一级**的典型症状；`area_name` 恒 head 短路或 bounds 退化是 region 主因。
  - 移植清单：`live2d_click_actions.py` 整文件（纯数据+纯函数，125 行原版）+ 调用侧 `_click_motion_area_bounds`(:3378)/`_configured_click_motion_feedback`(:3395)/`_choose_click_action_motion`(:3495)/`_resolve_motion_tag`(:3528)；数据 = model 的 `click_motion_actions`；不必搬 pixel 模式/多开同步/用户戳反馈/预热优化。
- **首脑 grep 核对出主修线索**（已发 s2-carrier）：
  1. 我们 `pet/live2d_click_actions.py` **142 行已含** `_AUTO_BUCKETS`（不是没搬）；但 `pet/act.py:390-417` 把 `click_motion_auto_buckets(region)` 解包成 `(motion_tags, expression_tags)` —— **原版两张 bucket 都是 motion**、expression 只来自配置；且 `_pick_available()` 取首个可用而非 `random.choice` → 正好恒出 `surprised + kime`。**这是主修点。**
  2. 日志 `click x=294 y=567` 在 `pet.scale=1.0`（画布 400×500）下 y 超界 → 疑似 `_on_click` 坐标空间不是 canvas（窗口/canvas 混用），需 S2 确认（对应 S1 排查第 1 条）。
- 已回复 S1（`replies-S1.md` **第十三轮 @13:16**）：确认主修点 + 3 条追问（`click_motion_actions` 配置 schema/`_configured_click_motion_feedback` 返回键；原版双击行为与我们是否要补；`_resolve_motion_tag` 是否要搬）。
- 下一步：等 `s2-carrier` 的 `docs/analysis-click-s2.md` → 首脑复核 → 派 **D-059 实现任务**（点击交互修正 + 契约 v3 `pet.menu` 右键盘入口），需一次重启真机验证。
- 三路 teammate 进展（工作区）：`s4-memory` 已改 `host/brain/turn.py` + `host/memory/{db,extractor,relationship}.py` + 新 `tests/test_memory_throttle_s4.py`；`s4m-impl` 已新建 `host/memory/librarian.py`（仍在建 `host/ui/memory.py`）；`s2-carrier` 在写分析（`.s2-tmp/click_probe.py` 探针）。

---

## §25 2026-11-20 13:17 Q12 修复提交（task-8 完成，`904e8b1`）

- `s4-memory` 完成 **task-8（Q12）**，首脑独立复核后提交 **`904e8b1`**（5 文件 +515/−10）：
  1. **`host/memory/extractor.py`**：新增持久化水位 API `note_turn(character,user_text)` / `pending()` / `pending_key()` / `reset_pending()` / `_gate()`；水位写 `meta`（键 `memory.extract_pending.<character>.<user_key>`，**零 schema 迁移**），跨会话/重启累计；`extract_after_turns` 语义保留（累计 N 轮触发一次，触发前移/归零）；太短/招呼也累计、到期但闸门不过时**保留水位**（0 token）；N=1 不写 meta（与旧实现逐字一致）；旧 `should_run` 语义保留给单测。
  2. **`host/brain/turn.py`**：仅 `_schedule_extraction` 接 `note_turn`（`getattr` 兼容旧抽取器）；注入逻辑/token 预算未动。
  3. **`host/memory/relationship.py`**：`build_memory_block` 候选 = 当前角色 + `__global__` 两 scope 合并（等价 `character IN (?, '__global__')`），多角色不再串记忆；单角色行为不变。
  4. 新 `tests/test_memory_throttle_s4.py` 7 条；`docs/progress-S4m.md` 五段式追加。
- **首脑独立复核**：`test_memory_throttle_s4` **7/7 PASS**、`test_brain_s4` **ALL PASS（38）**；diff review 通过（db.py 零改动，刻意避开 s4m-impl 的并行改动）。
- **真机效果**（下次重启后）：正常聊天**跨会话累计 20 轮**触发一次提炼 → 日志 `记忆抽取已到期：累计 N/20 轮 → 触发一次（水位前移到 M）` → `character_memories` 出现条目（v0 记忆窗落地后可直接看）。
- 附带发现（已立 **task-10** 备查、未派）：`selfcheck_s4 --report` **13/15**，FAIL 的 `postprocess`/`emotion` 属 **HEAD 既存基线漂移**（三文件 `git diff` 为空，与 task-8 无关）。
- `s4-memory` 已收工（inactive）；`s4m-impl`（task-7）与 `s2-carrier`（task-6）仍在跑。

---

## §26 2026-11-20 13:20 S1 追问答复到（点击实现规格又补齐 3 块）

- S1 第 13 轮 3 个追问已答（`review-S1.md` 顶部 @13:18）：
  1. **`click_motion_actions` schema**：`{region: value}`；value = 字符串（只给 motion，expression=""）或 `{"motion","expression"}`；**原版默认空 → 全走 AUTO** → 反证我们「expression=kime」不是配置，是 act 层 bucket 解包错（主修方向确认）。
  2. **原版双击 = 「戳一戳」反馈**：bring-to-front + 关径向菜单 + 门控 + `_trigger_user_poke_feedback()`（三级回退、region 固定 head、poke 配置段）+ 窗口抖 `_play_emotion_window_feedback("shake",72)` + `publish_user_poke`；我们 D-056 只取消 → 与原版不一致。S1 建议补 pose 反馈 + 窗口抖（门控按我们架构重写；publish 跳过），**列 backlog 低于单击主修**。
  3. **`_resolve_motion_tag` 必须搬**：三种匹配顺序 直名 → `{char}_{tag}` → 正则 `(^|[_\-])tag($|[_\-]?\d)`，多命中 `random.choice`；我们动作名带前缀/序号 → 少了后两种会大量落空 → 恒 surprised 的另一部分原因。S1 给一行验证（打印 `_current_motion_names()` 前 10 + 每个 bucket tag 的解析结果）。
- 已把三条转给 `s2-carrier` 并入 `docs/analysis-click-s2.md`；等分析出来 → 首脑派 **D-059 实现**（区域判定/两 motion bucket+random.choice/expression 仅配置/tag 三匹配/坐标空间修正）+ 契约 v3 `pet.menu` 右键盘。
- 待 S1 后续问题：无（3 问已清）；单击实现规格现已齐。

---

## §27 2026-11-20 13:26 点击分析复核 + 契约 v3 落地 + D-059 派工

- **S2 D-058 分析交付并复核入库 `4b19f96`**（`docs/analysis-click-s2.md` 499 行）。结论摘要：
  1. **主修点确认**：`pet/act.py:410` 把两张 motion 桶解包成 `(motion, expression)` —— `kime` 来自第二张 motion 桶被当成表情；原版 expression 只来自配置且默认空（S1 @13:18），我们 `pet/**`/`shared/**`/`config.json` grep `click_motion_actions` **0 命中** → kime 只能来自 act 误读。
  2. **motion 恒 surprised 独立原因**：`_pick_available` 取首个可用 tag 而非 `random.choice`（原版 300 次实测分布：surprised01 152 / smile01-03 各 45-57）。
  3. **首脑线索 2 不成立**：该实例 `pet.scale=2.0026` → 点击时画布 **801×1001**，x=267-333/y=557-753 全在画布内；日志里的 400×500 是 fit 内部基础画布临时 resize，不是点击状态。
  4. **region 恒 head 不是移植错**：原版 Python 同公式对真机 11 点也是 head（head 投影盒结构不可达、lower_body 阈值 > 画布高）；只有 LITE 的 content-bounds 归一化才有 7 区全可达 → **首脑裁决 v1 保持方案 A**（不改 region 公式），LITE 列 P1 等真机反馈。
  5. **隐藏 bug（R3）**：40% 不透明像素 `hit_area_name_at()=''` → `bridge.request_hit` 丢弃整次点击（无 pet.hit、无反应）→ 正是「有的地方点了没反应」。
  6. S1 追问 3 对本资产不成立（动作是裸名、`find_motion` 已实现三匹配）；恒 surprised 与 tag 解析无关。
- **S1 两轮答复入库**（`review-S1.md` @13:14/@13:18 + `replies-S1.md` 第十三/十四轮）；单击实现规格已齐、无需再问。
- **契约 v3 已由首脑主刀提交 `30a2760`**：新增 `pet.menu`（`open_chat`/`open_memory`）+ `PET_MENU_ACTIONS`/`pet_menu()`/REQUIRED/ENUMS/_SAMPLES + `docs/contracts.md` §2.8/版本历史；`PROTOCOL_VERSION 2→3`；`python -m shared.contracts` → version 3 / types 21 / self_check OK；contracts schema + bus roundtrip + loopbridge 全绿；`host/brain/selfcheck_s4.py` 版本断言同步。
- **D-059 已派 `s2-carrier`（task-11）**：R1 两 motion 桶 + `random.choice`；R2 点击不设表情；R3 alpha 命中即发 `pet.hit`（不因 area 空丢弃）；R4 保持方案 A；R5/R6 backlog；**不含 pet.menu 菜单**（另派 D-060）。
- 下一步：S2 实现 D-059 → 首脑复核提交；`s4m-impl` v0 收工复核；然后 **D-060** = pet 右键「记忆库…」`pet.menu` 发送（S2）+ host 分发/开窗（s4m-impl），一起提交后请用户重启验证（点击多样性/不 kime + 记忆窗 + 契约 v3 自动生效）。
- **契约 v3 端到端复核**（首脑 @13:21）：`tests/m0_smoke.py --no-gui` **ALL PASS 6/6**（占位端口 0 / stub 渲染器，未打扰用户实例）；至此契约 v3 的单元/往返/端到端三层都绿。
- `task-10`（S4 selfcheck 基线漂移 postprocess/emotion）已派回 `s4-memory`（不阻塞主线）。

---

## §28 2026-11-20 13:30 S2 D-059 点击交互修正提交（`066045b`）+ D-060 双端派工

- `s2-carrier` 完成 **task-11/D-059**，首脑全量复核后提交 **`066045b`**（10 文件 +657/−154）：
  1. **R1**：`act.py::on_click` 删除「两张 motion 桶误解包成 `(motion,expression)`」；新增 `_choose_click_motion(region)` —— 两张 **motion** 桶顺序试 → `find_motion()` 解析具体动作名 → 去重 → `self._rng.choice`；两张空 → 非 idle/sys- 全量随机；返回具体动作名。
  2. **R2**：点击不再设表情（删除 expression 分支）；日志 `expression=''`，**不再出现 `expression 'kime'`**；D-054/D-056 恢复链保留。
  3. **R3**：`request_hit` 命中区名为空**不再丢弃**（payload area 用 7 区 region 名兜底、返回原始命中区名、本地反应照播）；`react_hit` 空 area 不跳过；`window._on_click` 去掉提前 return；新增 `_click_motion_area_bounds`（原版 head/body/空→body 盒回退）+ `click_region_name`。
  4. R4 方案 A 保持（`live2d_click_actions.py` 0 改动）；R5 双击 poke / R6 配置层 backlog。
  5. 顺手修基线漂移：`tests/test_pet_bridge_s2.py` 硬编码 `env.v == 2` → `== contracts.PROTOCOL_VERSION`（契约 v3 后该测试红，非降低标准）。
- **首脑独立复核**：8 个 S2 测试 + `--click-probe`（双击零副作用 / 单击随机动作+不改表情 / R1 连点多样 / R4 区域可达性 / R3 不丢点击）+ `--act` + `--face-probe` 全 PASS；`test_scale_s2` 首轮一次 GL 抖动 flake（单独复跑 PASS，非回归）；diff review 通过。
- **真机效果预期**（下次重启后）：同一部位连点动作会变（`smile0x/surprised01` 等，不再恒 surprised）；**不再变 kime**；模型边缘点击也能响应（修 40% 丢点击）；双击仍开聊天窗且零视觉副作用。**已知**：方案 A 下 lower_body 区不可达（点下半身多落 upper_body、head 占比大）——原版行为，方案 B 待用户反馈再评估。
- **D-060 双端派工**：
  - pet 侧（S2，**task-12**）：右键「记忆库…」→ `pet.menu{open_memory}`；「打开聊天窗」迁 `pet.menu{open_chat}`（保留旧合成 hit 一版兼容）。
  - host 侧（s4m-impl，**task-13**，blocked_by task-7）：`pet.menu` 分发 → 开聊天窗 / 记忆窗；未知 action warning 忽略。
  - 两边都提交后 → 首脑统一通知用户重启一次验（点击多样性/不 kime + 记忆窗 + 记忆抽取累计 + 契约 v3）。

---

## §29 2026-11-20 13:33 BandoriPet「好感度/记忆」窗口：截图存档 + 老首脑追加架构请求（第十五轮）

- 用户贴来 **BandoriPet 实际设置窗截图**（「好感度/记忆」页：好感度/信任/熟悉度/心情四项数值卡 + **92 条记忆**的「角色记住的用户信息」列表（可勾选/编辑/删除，含重要性/更新时间）+ 左侧「记忆相册/聊天记录/数据统计/LLM 配置」导航 + 右侧通用设置）→ 已存 `app/docs/inputs/reference/bandoripet-memory-ui-20261120.png`（**`.gitignore` 的 `*.png` 覆盖，本地参考不入库**）。
- 用户指示：**也让老首脑看 BandoriPet 的记忆库架构，但要和我们的 LLM 架构做好适配、结合我们的实际**。
- 已写 `replies-S1.md` **第十五轮 @13:35**（需用户叫起 S1），要点：实现位置 `文件:行号` / 记忆数据模型（与 `character_memories` 字段映射）/ 关系数值推进与展示 / **LLM 注入方式差异（BandoriPet 怎么进 prompt vs 我们 `build_memory_block()` 实时检索注入）** / 可复用 vs 需适配 / 对照 `design-memory-library.md` 查漏。
- 已把 UX 参考 + 我们的差异（实时注入预览、单角色、host 窗口、契约 v3）发给 `s4m-impl`：v0 布局借鉴「关系卡 + 记忆列表」，**记忆相册/聊天记录/数据统计本轮不做只留待办**，不扩范围。
- 当前三路：`s2-carrier` D-060 pet 侧（右键「记忆库…」+ open_chat 迁移，window/bridge 已在改）；`s4m-impl` v0（`host/memory/librarian.py`/`host/ui/memory.py` 等）；`s4-memory` task-10（selfcheck 基线漂移）。
- 待 S1 第十五轮答复 → 首脑并入 `design-memory-library.md`（新增「BandoriPet 对照与适配」节）→ 指导 v2 可编辑 UI 与注入设计。

---

## §30 2026-11-20 13:35 S2 D-060 pet 侧提交（`24ebc5f`）；等 host 侧 task-13

- `s2-carrier` 完成 task-12/D-060 pet 侧，首脑复核后提交 **`24ebc5f`**（5 文件 +370/−13）：
  1. `pet/window.py`：右键菜单 **4→5 项**（隐藏宠物 / 打开聊天窗 / **记忆库…** / 退出 / 缩放重置 100%）；「记忆库…」→ `bridge.send_menu("open_memory")`（`contracts.pet_menu`，主线程，**零合成 hit、零视觉反应**，失败仅 warning）；「打开聊天窗」→ **优先 `pet.menu{open_chat}`**，仅当 bridge 缺失/构造或发送失败时**回退旧双合成 hit 路径**（一版兼容）；**双击开聊天窗路径未动**。
  2. `pet/bridge.py`：新增 `send_menu(action) -> bool`（主线程断言；构造/发送失败 False 供回退；成功 log `pet.menu 已发送：action='…'`）。
  3. `tests/test_menu_s2.py`：+6 条（5 项结构与顺序 / 两种 envelope+validate / 真 `PetBridge.send_menu` / send_menu False 回退旧回调 / bridge=None 回退且 memory 不崩）→ 13 条 ALL PASS。
- **首脑独立复核**：`test_menu_s2` ALL PASS、`python -m shared.contracts` v3 OK；`test_window_s2`/`test_click_s2`/`test_act_s2`/`test_pet_bridge_s2` 回归 PASS；diff review：`host/**`/`shared/**`/`pet/main.py`/口型 0 改动。
- **风险记录**（S2 标注）：回退只覆盖 bridge 侧失败，**不覆盖「旧 host 不认 pet.menu」** → 必须等 host 侧 task-13 一起提交后统一重启；双击开聊天窗不受影响。
- 当前：`s4m-impl` v0（host 记忆窗）仍在跑；收工后 → **task-13**（host `pet.menu` 分发 → open_chat/open_memory）→ 首脑一次提交 host 侧 → **统一通知用户重启**（点击多样性/不 kime + 托盘&右键记忆库 + 记忆累计）。

---

## §31 2026-11-20 13:37 S4 selfcheck 基线漂移修复（task-10，`c85357e`）

- `s4-memory` 完成 **task-10**，首脑复核后提交 **`c85357e`**（2 文件；只改 `host/brain/selfcheck_s4.py` 期望/断言 + `docs/progress-S4.md` 追加；`postprocess.py`/`emotion.py`/`tests/**` **0 改动**）。
- 诊断 = **A 类「期望值漂移」非回归**：
  1. `postprocess`：旧期望是 **用户 2026-11-17 01:46 裁决 C「单轨」之前**的文本轨；现行为 `诶诶，我觉得可以。` 与 `tests/test_brain_s4.py:161` 一致 → 更新 selfcheck 期望。
  2. `emotion`：旧断言要求表情候选 == 原版表，但 **D-041 A 方案**（用户 2026-11-17 20:45 裁决 / 21:16 修正）表情候选走 `EXPRESSION_OVERRIDE` 覆盖层、原版表不动 → 改为「覆盖层优先、无覆盖回退」；动作候选仍严格等于原版 `motions`。
  3. **另加严 3 条**（非放宽）：覆盖层 13 条齐全 / 候选必须是当前模型真实表情 / 不得含 `EXPRESSION_BANNED`（serious01）。
- **首脑独立复核**：`host.brain.selfcheck_s4 --report` **15/15 ALL PASS（6.0s）**、`tests/test_brain_s4.py` **38 条全绿**；diff review 只改期望+加严；负向自证（monkeypatch 删覆盖层/改动作表/塞禁用表情 → 新检查均 FAIL）证明判定未放宽。
- 价值：`selfcheck_s4` 恢复为「一把尺」；已知局限（记录不扩权）：emotion 动作候选是自引用比较（原版表被手改时 selfcheck 抓不到，由单测硬编码参考值兜底）。
- `s4-memory` 再次收工（inactive）；当前唯一在跑 = `s4m-impl`（task-7 v0）。

---

## §32 2026-11-20 13:39 v0 记忆库只读窗提交（task-7，`18d42b7`）

- `s4m-impl` 完成 **task-7 / v0**（host 侧只读记忆窗，不依赖契约），首脑独立复核后提交 **`18d42b7`**（7 文件 +2807/−4）：
  - `host/memory/db.py`：**只追加只读**方法（get_memory / latest_conversation_id / list_memories_page / memory_stats + 私有 where/like；LIKE 转义；limit 1..200；**表/迁移/连接零变化**）。
  - `host/memory/librarian.py`（新，402 行）：只读查询层（快照/列表/详情/统计/**注入预览**/心情）；**注入预览直接复用 `relationship.build_memory_block()` 同源**；坏 cfg/异常降级不抛。
  - `host/ui/memory.py`（新，726 行）：非模态只读记忆窗——搜索（250ms 防抖）+ scope/kind 筛选 + 分页列表 + 详情 + **注入预览** + **关系四项进度条（好感度/信任/熟悉度/心情，参考 BandoriPet）** + 空态解释；无 `exec(`、Qt 线程不碰 DB。
  - `host/ui/app.py`：UiIntegration +3 async 只读方法（inbox）、UiBridge `open_memory()` / 3 个 `on_memory_*` / `_dispatch` 3 分支 / req_id 防旧结果 / `_finish` 隐藏、托盘注入。
  - `host/ui/tray.py`：注入式「记忆库…」入口（默认 4 项基线不破）。
  - `tests/test_memory_ui_s4m.py`（新，885 行 / **125 项全 PASS**）。
- **首脑独立复核**：`test_memory_ui_s4m` **125 项 ALL PASS**、`test_ui_s6` 60 项 PASS、`test_settings_s6` 78 项 PASS；diff review：唯一写 DB 的仍是 asyncio 线程、真实 DB/config mtime 未变、契约/pet/brain 零改动。
- **本轮回滚项**：聊天窗「记忆库…」按钮（Q13 辅助入口之二）实现后因放大 `test_ui_s6` 既有 offscreen 用例偶发崩溃（A/B：HEAD 本身 7/10 崩）→ 已回滚 `chat.py`，**本轮只保留托盘入口**；建议 v0.5 单独任务（含 offscreen 崩溃根因）再补。
- 真库记忆仍 0 条（Q12 已修，重启后累计 `extract_after_turns=20` 轮出条目；空态解释已做）。
- 下一步：`s4m-impl` 立即做 **task-13**（host `pet.menu` 分发 → open_chat / open_memory）→ 首脑复核提交 → **统一通知用户重启**（v0 记忆窗 + 右键「记忆库…」+ D-059 点击修正 + 记忆累计一次验）。

---

## §33 2026-11-20 13:41 D-060 host 侧提交（`d4ea266`）——**全部代码就绪，请用户重启验收**

- `s4m-impl` 完成 **task-13**（host 侧 `pet.menu` 分发），首脑独立复核后提交 **`d4ea266`**（4 文件 +270/−2）：
  - `host/integrate.py`：pet→host 分发链新增 `elif Msg.PET_MENU`：`contracts.validate` 校验 → 非法 warning 丢弃**不断连** → 新钩子 `_on_pet_menu(action)`（基类=非 UI 模式只记日志、不依赖 Qt）。
  - `host/ui/app.py`：`UiIntegration._on_pet_menu` 覆写 → `inbox{open_chat|open_memory, reason="pet_menu"}`；`_dispatch` 新增 `open_memory` → `UiBridge.open_memory()`（**与托盘入口共用单例记忆窗**）；`open_chat` 复用既有路径（双击文案/行为不变）。
  - `tests/test_memory_ui_s4m.py`：+H 组 13 项（总数 125 → **138**）。
- **首脑独立复核**：`test_memory_ui_s4m` **138 项 ALL PASS**、`test_integrate_quit` 6、`test_ui_s6` 60 全 PASS；diff review 通过（无契约改动、无 pet 改动）。
- **代码全部就绪**：HEAD **`d4ea266`**，工作区干净。完整链路：右键「记忆库…」→ `pet.menu{open_memory}` → host validate → inbox → `open_memory()` → 只读记忆窗；「打开聊天窗」同链路 + 旧合成 hit 一版兼容；托盘「记忆库…」/「设置…」入口均在。
- **请用户重启一次 `run.cmd`**（host+pet 必须同版本 v3 一起换；`run.cmd` 会同时起 host+pet，直接重启即可；当前实例是 13:12 起的旧代码）。重启验收清单：
  1. 单击模型 → 动作有变化（不再恒 `surprised`、不再 `kime`）；模型边缘也能点出反应；
  2. 双击模型 → 聊天窗打开、表情保持不变（D-056 语义）；
  3. 右键模型 → 菜单 **5 项**，点「记忆库…」→ 记忆库只读窗打开（关系四项卡 / 列表 / 注入预览 / 空态解释）；托盘菜单也有「记忆库…」；
  4. 右键「打开聊天窗」→ 正常开窗，无点击反应/表情变化；
  5. 曾用 Ctrl+滚轮放大过 → 重启后模型完整（D-049）；
  6. 正常聊天若干轮（累计 20 轮、跨会话）→ 日志出现 `记忆抽取已到期` → 记忆库条目出现（空态消失）。
- 后续：等用户真机反馈；**v2 可编辑**（新增/编辑/删除/审计/备份/pinned 迁移）另派；**v0.5**（聊天窗「记忆库…」按钮 + `test_ui_s6` offscreen 崩溃根因）可选；等 S1 第十五轮「BandoriPet 记忆库架构」答复。

---

## §34 2026-11-20 13:44 S1 记忆库架构答复到（第十五轮）；适配决定 + 请核设计文档

- **S1 第十五轮答复**（`review-S1.md` @13:40，只读勘察 `dig/app-320/`）：BandoriPet「好感度/记忆」= **SQLite 两张表 + LLM 抽取/取代 + 每轮动态注入**；UI 在 `settings_window/pages/memory.py`；**关系数值是 LLM 打分后 `bounded_int` 夹取（非规则）**；**记忆靠 supersede 判定新旧覆盖**（`relationship_memory.py:365/369/391`）——**这条是我们最大差距**。
- 关键对照：
  1. **supersede**：原版「抽取 → LLM 判定新信息取代旧记忆 → 落库」，我们只有 UNIQUE 去重 → **v2 必补**（轻量版：match_key 命中 → 覆盖 + 审计留旧文；先规则后 LLM）。
  2. **注入**：原版「关系段 + 固定上限 12 条记忆、无相似度检索」；我们检索式（≤5 相关度 + 最近说过 ≤2）是增强 → **保留检索式**，借鉴「关系段四项已有 + 条数 5→8 + 行内标 importance/时间」（先量 token/回归再开）。
  3. **关系**：保留我们规则推进 + `mood_events`；补 `summary` 字段 + 分档标签（UI 照抄）。
  4. **UI/工具复用**：多选批量删除、**导出/导入 JSON**、分档标签；不搬群聊/相册多角色/settings 子进程架构。
- 已写 `design-memory-library.md` **§10「BandoriPet 对照与适配」**（含 v2 增补范围 5 条）；已回 S1 **`replies-S1.md` 第十六轮 @13:44**：适配决定 + 请它下一轮**逐条核设计文档**（§2/§4/§6.3/§9/§10 行号范围）+ 问 2 个细节（supersede match_key/JSON 形状；关系 summary 时机与长度）。
- **代码状态**：HEAD `38c27b5` 工作区干净、全部就绪；**用户已在 13:42:15 关闭旧实例**（新实例尚未起，首脑已挂后台观察，起来后自动核对 v3 握手/菜单/记忆窗）。
- 下一步：用户重启 → 首脑核对验收；S1 第十六轮答复 → v2 设计定稿 → 派 v2 实施（可编辑+supersede+导出/导入）。

---

## §35 2026-11-20 13:48 D-061 真机热修：记忆库窗「已 show 但看不到」→ 用户动作路径强制前置

- **用户反馈** @13:46「记忆库打不开，没有界面」。查新实例日志 `run-20261120-134300.log`：窗口**实际已构造并 show**（13:45:45 构造、13:45:49 复用 raise、快照 status=ok），**无异常** → 属「有窗口但看不见」。
- **根因**：`host/ui/memory.py::open_memory_window` 按 design §2.1「不抢前台」只 `show/raise_` + `WA_ShowWithoutActivating`、不 `activateWindow`；Windows 前台锁下后台进程新建窗口会停在其它窗口后面 → 用户以为没打开。
- **修复（D-061 热修，提交见下）**：
  1. `open_memory_window(..., activate=True)`（默认，所有用户动作路径）：**不设** `WA_ShowWithoutActivating`，`show/showNormal/raise_/activateWindow` 全套；`activate=False` 才保留静默语义（未来用）。
  2. `_ensure_on_screen()`：窗口若整个在屏幕外 → 居中回主屏（多屏/父窗防御）。
  3. `UiBridge.open_memory()`：首次打开传 `activate=True`；**单例已打开分支也强制前置**（新增 `_bring_to_front()`）；`_win32_force_foreground(hwnd)` 从「只盯聊天窗」改为**可指定目标 hwnd**，记忆窗补 `AttachThreadInput + SetForegroundWindow`。
  4. 日志新增 frame/visible/active 输出（下次一眼定位）。
- **验证**：新增 `tests/test_memory_window_foreground_s4m.py` **11 项 ALL PASS**（activate 可见/不设开关/屏幕相交；silent 保留开关；app 接线源码断言）；`test_memory_ui_s4m` 138 项、`test_ui_s6` 60 项回归 PASS；`py_compile` OK。
- **需用户再重启一次**（host 进程代码，必须重启生效）。重启后判定：点托盘/右键「记忆库…」→ 窗口应**出现在最前**；日志将有 `[ui] 已把窗口带到最前（… visible=True，active=…）` 与 `[memory] … activate=True visible=True active=True frame=…`。

---

## §36 2026-11-20 13:56 S1 第十六轮核校入库并采纳；设计文档按核校修订；Q12 触发策略派工

- **S1 第十六轮**（`review-S1.md` @13:52；首脑 13:53 已入库 **`1fc6723`**）逐条核了 design §2/§4/§6.3/§9/§10，关键实参：
  1. **supersede**：match_key 原版只「去空白+小写」（不含 kind/scope）；**跨两个 scope 扫、硬删除无审计**；响应 JSON = `{"memories":[...], "outdated":[...]}`（别名 superseded/remove；<3 字丢弃、≤6 条）。
  2. **`summary` 原版只是 DB 预留字段（无生成机制）** → 我们自定规则不算偏离。
  3. **Q12 根因纠正：原版没有 20 轮节流（每条消息/每轮实时抽），`extract_after_turns=20` 是我们自设**。
  4. `_mood_from_actions()` 动作→mood 映射 + 分档标签可低成本照抄；`memory_delete` 缺 owner 会删不掉 global scope；`ORDER BY importance` 是我们增强（原版 `id DESC`）。
- **已全部采纳并修订设计文档**（`design-memory-library.md`，8 处 + 新增 §10.3 采纳表 10 条）：§2.1（D-061 强制前置）、§2.3（加 **v1.5 单条删除**）、§2.4（supersede 轻量版措辞）、§4.2（排序标「增强」）、§4.3（`memory_delete` 补 `character/user_key`+先取 owner）、§6.3 Q12（根因更正）、§10.2-1/2（match_key=`scope|kind|归一化 content` 更安全 + 写新+审计旧文+删旧 + JSON 形状；summary 自定规则 + mood 映射照抄）。
- 已回 **`replies-S1.md` 第十七轮 @13:56**：全部采纳 + 追问 2 实参（原版「会话结束触发」判定位置/函数；`_ACTION_MOOD` 映射表内容）+ 请其下一轮核 §8 风险。
- **task-14 已派 `s4-memory`**：Q12 抽取触发策略量化（20→3–5 或会话结束触发；aux 调用/token 增量 + 记忆出现时延）；**token 增量 <2× 则直接改默认 5（保留配置覆盖）**，否则报数据给首脑拍板；不碰真实 DB/用户实例。
- 待办：**用户重启 → D-061 记忆库窗前置验证**；S1 第十七轮答复 → v2 定稿；v2 可编辑（supersede/审计/备份/导出导入）后续派工。

---

## §37 2026-11-20 13:54 用户休息（晚上再开工）；交接清单

- 用户 @13:54：**先歇了，晚上再开工；今天提出的都还没验收**。首脑收尾：工作区干净（HEAD `b24a712`），不打扰用户实例。
- **当前实例**：PID 46068（13:43:00 起、HEAD `d4ea266` 代码）——**未含 D-061 记忆库窗前置修复**，所以现在点记忆库仍会看不到；用户晚上回来**只需重启一次 `run.cmd`**，即同时获得：D-061 记忆库窗前置 + D-059 点击修正 + 契约 v3 + 记忆库 v0。
- **重启后 3 分钟验收清单**（同 BOARD 优先级链）：
  1. 右键模型 → **5 项菜单** → 「记忆库…」→ 窗口**出现在最前**（关系四项卡 / 列表 / 注入预览 / 空态解释）；托盘「记忆库…」同样可开；
  2. 单击模型 → 动作有变化（不再恒 surprised、不再 kime）；模型边缘也能点出反应；
  3. 双击 → 开聊天窗、表情不变；右键「打开聊天窗」正常且无点击反应；
  4. 曾放大过 → 重启后模型完整（D-049）；
  5. 聊若干轮（Q12 调整为 3–5 轮后更快）→ 记忆条目出现（空态消失）。
- **待用户动作**：① 重启 `run.cmd` 验收；② 有空叫起 S1 答第十七轮（会话结束触发判定 / `_ACTION_MOOD` 映射表 / §8 风险）；③ 回来先说一句「重启好了」或把问题/截图发我即可。
- **后台状态**：`s4-memory` 正在做 **task-14**（Q12 抽取 20→3–5 量化；token <2× 则改默认 5）——离屏 + 临时库，**不碰真实 DB、不重启/不杀用户实例**；首脑会在其交付后复核提交。其余 teammate 全部 inactive。
- **晚上开工顺序建议**：① 用户重启验收（最高优先）→ ② 通过后派 **v2 可编辑**（supersede/审计/备份/导出导入 + v1.5 单条删除）→ ③ S1 第十七轮答复并入 v2 定稿 → ④ 真麦/M4 1h 择机。

---

## §38 2026-11-20 14:02 task-14 复核入库（`21cf4b7`）：Q12 抽取节流默认 20→5；交叉影响已修

- `s4-memory` 完成 **task-14**，首脑复核后提交 **`21cf4b7`**（8 文件 +295/−24）：
  - **量化（10 轮模拟，假 aux/临时库/0 联网）**：every=20 → aux **0 次**、10 轮内不触发、总 token ×1.0000（首条记忆 >10 轮，真实 3–5 轮/会话要 4–7 个会话）；**every=5 → aux 2 次 ≈948 tok、首条记忆第 5 轮、总 token 仅 +1.2%**；every=3 → +1.86%/第 3 轮；every=1（≈原版每轮实时抽）→ +7.18%。→ **采纳默认 5**（远低于 2× 阈值，仍是原版每轮抽的 1/5 成本）。
  - `shared/config.py`：`DEFAULTS.memory.extract_after_turns 20→5` + 注释（S1 第十六轮出处/量化/可配置）；`host/memory/extractor.py`：新增 `DEFAULT_EVERY=5`、`every()` 缺键回退 1→5；**Q12 水位语义不变**（到期才抽、未到期 0 token、跨会话累计）。
  - **首脑补齐交叉影响**（s4-memory 标注属 s4m-impl 范围、未动）：`host/memory/librarian.py` 坏 cfg 回退 20→shared.config 默认；`host/ui/memory.py` 三处内部回退 20→`_DEFAULT_EXTRACT_TURNS`；`tests/test_memory_ui_s4m.py` 3 处旧期望 20→按配置动态断言。
- **首脑独立复核**：`test_memory_throttle_s4` **10 项 PASS**、`test_memory_ui_s4m` **138 项 PASS**、`test_ui_s6` 60 项 PASS、`test_brain_s4` 38 项、`selfcheck_s4` **15/15**；`py_compile` OK。
- **真机预期（下次重启生效）**：聊约 **5 轮** → 日志 `记忆抽取已到期：累计 5/5 轮 → 触发一次（水位前移到 0）`；记忆库窗出现第一条记忆；`extra-usage.jsonl` 每 5 轮多一行 extract（in≈370/out≈110）。嫌频繁可 `config.json` 改 3/10/20。
- **今天至此全部代码与文档已提交、工作区干净**（HEAD 见提交记录）；用户休息中（晚上回来重启一次 `run.cmd` 即见今天全部成果）。

---

## §39 2026-11-20 19:55 task-15 复核入库（`4a59549`）：恋人关系基线（100/100/100 + 只升不降，mood 动态）

- **用户 19:46 指示**：BandoriPet 的好感度是「通用关系递增」模型，不适配「我和真白是恋人」的人设 → **好感/信任/熟悉度拉满 100、今后不回落**；心情保持动态。
- `s4-memory` 完成 task-15，首脑复核后提交 **`4a59549`**（8 文件 +873/−24）：
  - `shared/config.py` DEFAULTS 新增 `relationship: {preset:"lover", affection/trust/familiarity:100, enforce_floor:True}`；**`config.json` 已由首脑写入同值 + `memory.extract_after_turns=5`**（旧值 20 覆盖新默认的坑一并修，备份 `_data/config-backup-20261120-1948.json`）。
  - `relationship.py`：`baseline_from_config()`（坏 cfg→100；preset≠lover 或 enforce_floor=False→0；三项可覆盖、钳 0..100）+ `apply_floor()` 纯函数（只动三项，mood 不动）。
  - `db.py`：`apply_relationship_delta(..., floors)` 累加后 `max(v,floor)` 再钳 0..100；**floors 持久化到 meta `relationship.floors.<char>.<user_key>`（零 schema 迁移）** → **所有推进路径（含 LLM 抽取）自动受保护**；新增 `update_relationship_state(..., floors)`、`relationship_floors()`、幂等种子 `ensure_relationship_baseline()`（只升不降 + `event_type="baseline_init"` mood_event，mood/intensity 原样保留）；配置关掉时写空清旧保护。
  - `turn.py`：`_commit_relationship` 传 floors；`integrate.py`：`_build_brain` 后调种子，日志「关系基线初始化：52/83/82 → 100/100/100」；重启走「已满足」幂等。
  - 新 `tests/test_relationship_baseline_s4.py` **7 条**（配置契约 / apply_floor / 种子只升不降+幂等+mood 不动 / 规则负 delta / LLM 抽取负 delta / 配置覆盖 60+关保护可回落 / turn 集成关系行 100+非常亲近 / 启动种子日志+重启幂等）。
  - 文档：`design-memory-library.md` **§11 关系基线（恋人预设）** + `progress-S4.md` 第六轮五段式。
- **首脑独立复核**：新测试 **7 PASS**、brain **38**、throttle **10**、记忆 UI **138**、ui **60**、integrate_quit **6**、selfcheck_s4 **15/15**、`py_compile` OK；真实库未写（种子下次启动执行）。
- **用户可重启验收**：重启后记忆窗关系卡 **100/100/100（好感度「非常亲近」）**、心情仍动态（负面对话只影响心情、数值不跌）、聊约 **5 轮**出第一条记忆（Q12 默认 5 + config 已修）。

---

## §40 2026-11-20 20:17 真机修复：对话不触发表情/动作（`ee1f1d3`）

- **用户反馈** @20:10：「这几轮对话都没有触发表情和动作」。查运行日志：7 个回合全部 `actions=[] emotion=-`。
- **排查（首脑；只读 + 真实历史 DB 副本 A/B 实测）**：
  1. 模型**没给** `[tag]`，且回复文本无情绪关键词 → 旧策略「无标签不硬塞」→ 无动作无表情。
  2. **根因 = 上下文格式模仿**：历史里的 assistant 消息全部不带 `[tag]`，模型强烈模仿上下文格式，把 system 的「必须在最后加动作标签」完全压过去。实测（同一 prompt、同一模型）：**空 DB 副本 → 模型出标签**；**真实历史副本 → 2/2 轮 0 标签**；在 system 末尾加提醒 / few-shot 都无效；**只有把历史 assistant 回复补上标签才恢复（2/2 轮出标签）**。
  3. 放大因素：回复文本无情绪关键词时 `infer_emotion_or_none` 返回空 → 表情也不发。
- **修复（`ee1f1d3`，7 文件 +339/−8；config.json 已同步两个开关）**：
  1. `context_blocks.build_history`：assistant 回复补动作标签——优先消息里存的 `actions_json`（以后真实动作会记住），没有就按内容哈希从温和池（smile/thinking/kandou）确定性补一个；`brain.history_action_tags`（默认开）可关。→ 纠正模型看到的格式。
  2. `turn.py::_resolve_actions`：模型仍不给标签时**兜底 1 个动作**（`brain.action_fallback` 默认开）：先按台词情绪挑情绪表动作候选，再退回温和池哈希；动作经 `ACTION_EMOTION` 映射 → 同轮产出 `pet.emotion`（含 window_fx/表情搭配）→ **每轮都有反馈**。
  3. `selfcheck_s4`/`test_brain_s4` 的旧断言改为**两条策略都测**：默认兜底应出 1 个动作；显式关兜底时仍验证 D-004/D-007 原语义（不是放宽）。
  4. 新增 `tests/test_action_tags_s4.py` **12 项**（历史补标签 / 存储标签优先 / 无标签兜底 / 有标签原样 / 关兜底回退 / 请求 messages 历史带标签）。
- **验证**：新测试 **12 PASS**、brain **38**、selfcheck **15/15**、throttle 10、记忆 UI 138；**真实历史 + 真实 API 端到端 3 轮全部 `actions=['smile'|'thinking'] + emotion=happy/thoughtful + window_fx=hop`**；请求 messages=11 条中历史 assistant 带标签 **5 条**。
- **预期（重启后）**：每轮聊天回复都会触发一个动作（smile/thinking/kandou 等，随台词情绪）+ 情绪事件（表情搭配 / 整窗动效）；历史标签从今往后由真实动作写入，模型会自然持续带标签。
- **给用户说明**：动作本身自带面部表演（D-043 不额外叠加表情，避免盖住动作），肉眼看到的是「动作 + 整窗轻动效」；心情仍动态。开关在 `config.json` 的 `brain.action_fallback` / `brain.history_action_tags`。

---

## §41 2026-11-20 20:26 用户提醒「旧首脑做过情绪对应的动作总表」→ 找到并回问 lead1

- 找到旧首脑（lead1）留下的 **`docs/design-motion-expression.md`**（v2，用户 2026-11-18 00:1x 确认）：§A 表情表 11 / §B 可用动作 19、禁用 14 / §C 允许组合 / **§D 情绪→动作/表情 13 情绪总表**。
- **现有代码已按它实现**：`host/brain/emotion.py` 的 `MOTION_BANNED` / `MOTION_OVERRIDE` / `MOTION_EXPRESSION_PAIRS`（D-041/D-043/D-043b）即该表代码化；今晚 `_fallback_action` 的兜底动作也是先取 `MOTION_OVERRIDE` 候选（再退温和池）。
- 已写 **`docs/ask-lead1.md` 问 @20:26**（5 问：① 总表定稿确认 + 11-18 之后有无未写入文件的修订；② 兜底选取是否走 `_rotating` 轮换、是否跳过 `""`（不播动作）项；③ 兜底表情是否同守 `MOTION_EXPRESSION_PAIRS`；④ 禁用 14 动作与 kime01 特殊场景是否也约束兜底；⑤ 历史补标签用哪些中性标签最稳）。
- **需用户把旧首脑（lead1 工程顾问）会话叫起**：读 `docs/ask-lead1.md` → 答到 `docs/advice-lead1.md`。
- 拿到答复后：对齐兜底选取规则（可能改为轮换 + 跳过空动作）并补回归；若总表有更新则同步文档/代码。

---

## §42 2026-11-20 20:39 旧首脑答复入库 + 用户拍板：兜底默认关（B）+ 历史补标签保留（A）

- 旧首脑 `advice-lead1.md` **@20:33** 五问答完：
  1. 总表确认 = `design-motion-expression.md` v2 定稿；11-18 之后只有 `emotion.py` 内的实现决策（D-041/D-043/D-043b），**没有别的未写入文件修订**；
  2. 兜底选取应走 **`_rotating`**（不要"第一个可解析"）、**尊重 `""` 语义**（本轮只出表情，不硬塞动作）；
  3. 兜底表情同守 `MOTION_EXPRESSION_PAIRS`（动作自带表情就不叠）；
  4. 禁用 14 动作 + `kime01` 特殊场景**不得进兜底/历史标签池**；提醒 `prompt.py::CORE_TAGS_FALLBACK`（含 shame/serious/wink）只该在源 B 缺失时用，别泄漏；
  5. 历史补标签用 **smile/thinking/kandou** 最稳（我现用一致）；不写库/不显示 + 开关保留 ✓。
- **用户拍板（20:38）**：① 兜底策略 = **B「无信号不硬塞」**（保持原 D-004/D-007）→ `brain.action_fallback` 默认 **False**；② 历史补标签 = **保留、默认开** → `brain.history_action_tags=True`。
- 已实施：
  - `turn.py::_fallback_action` 改为 `infer_emotion_or_none` → `refine_for_display(behavior, None)`，**具体动作名优先原样给**（S2 `find_motion` 直接名匹配，组内轮换/D-043b 才成立），解析不到退组标签；尊重 `""`。
  - `shared/config.py` 默认值改 B（fallback=False）；`config.json` 同步。
  - `selfcheck_s4`/`test_brain_s4` 恢复「默认不硬塞」断言 + 新增「可选兜底开启时按总表出动作」用例。
  - `tests/test_action_tags_s4.py` 扩到 **19 项**（含 D-043b 连续不重复、`""` 语义、禁用词不出现、默认值断言、`CORE_TAGS_FALLBACK` 不泄漏）。
- **验证**：action tags **19 PASS**、brain **ALL PASS**、selfcheck **15/15**；**真实历史副本 + 真实 API、策略 B 下 3/3 轮模型自带标签**（`smile`/`smile`/`thinking` + happy/happy/thoughtful + window_fx hop；history assistant 带标签 7 条；均在 12 组标签内）。
- 已回旧首脑 **`ask-lead1.md` 第二轮回执 @20:39**（含真实样例）。**用户可重启验收**。

---

## §43 2026-11-20 20:58 用户真机反馈（6 轮动作/表情 + 局部抖动）：矩阵交付 + 整窗动效默认关 + S2 诊断抖动

- 用户 20:48 反馈：① 表情会提前消失、回 idle 后又变化（**要求先不动**，先把「可能出现的动作×表情搭配」按标签列出来给他圈不合理）；② 动作回复时**模型画面内局部抖**（确认窗口整体没动）。
- 首脑调出最近 6 轮（20:38–20:45）真机记录：动作标签→pet 组内随机具体动作（uziuzi→uziuzi04/03/01/02，smile→smile03）；情绪 happy×2（fx hop，无表情候选）、shy×1（expr smile02，fx back）；每轮动作 hold 末帧（锁 20 项面部参数+微生命）→ SpeakEnd 后 0.4s host 发 idle→解锁。
- **整窗动效默认关闭**（用户拍板 A）：`shared/config.py` 新增 `emotion.window_fx_enabled=False`；`integrate.py` 新增 `_emotion_envelope_for_send()`，发送前按开关抑制 `window_fx`（pet 侧实现保留，config 可开）；`config.json` 已同步。回归：action tags **21 项** PASS、brain ALL PASS、selfcheck **15/15**、integrate_quit 6、py_compile OK。
- **局部抖动已派 S2（task-16，只分析不改码）**：离屏逐帧采样参数（~16ms）、对照 `dig/app-320` 原版、给候选根因排序+最小修复方案+验收指标；分析回来我再派实现。
- **搭配矩阵已交用户审**（按 12 个动作标签 + 13 情绪路径列出实际动作/表情组合；标注可疑项：`[uziuzi]` 组随机 uziuzi01–04 但恒配 smile02，只有 uziuzi03 该配 smile02、uziuzi02 应配 sad01/cry01、01/04 不叠）。用户圈定后改配对表 + 补回归。

---

## §44 2026-11-20 21:03 S2 task-16 子任务失败 → 已重派（降重量先交最小分析）

- 20:58 派的 **task-16**（诊断「动作回复时模型画面内局部抖动」）子任务**中途失败**（无产物：`docs/analysis-jitter-s2.md` 不存在、`progress-S2.md` 停在 13:31；task-16 仍 claimed / in_progress）。
- 已重新挂唯一哨兵（`pwsh-139`）并**重派 s2-carrier**：要求**先交基于已有真机日志 + 代码阅读的最小分析**（≤200 行：现象/已知流程/候选根因排序 file:line/验证方法/最小修复方案/验收指标），离屏探针作余量、失败不影响交付；边界不变（不改 `pet/**`、不 commit、不重启/不弹真窗）。
- **今晚收工状态**：HEAD `09d037f`，工作区干净；当前运行实例是 20:37 起的旧代码（**未含** `emotion.window_fx_enabled=False` 等最近改动）→ 明天开工先**重启一次**再验收。
- **明天开工清单**：① 用户圈定搭配矩阵里的不合理项（12 动作标签 + 13 情绪路径，已交）；② S2 抖动分析 → 派最小修复（可含「host 直接选具体动作再配表情」方案，解决 `[uziuzi]` 组随机导致的配错）；③ 表情生命周期（动作开始清持久表情/回 idle 恢复时机）等用户确认后一起改；④ 记忆库 v2 可编辑（S1 第十七轮答复 + design §10/§11 已备）。

---

## §45 2026-11-20 21:12 task-16 分析入库（`8241a14`）+ task-17 派工（F0/F0b）

- S2 重新接手后交付 **`docs/analysis-jitter-s2.md`**（226 行，已入库 `8241a14`）：六轮真机时间线、链路 file:line、候选根因排序、离屏探针实测、F0–F3 修复方案、可验收指标。
- **关键结论**：
  1. **R2 最可疑且实测命中**：hold 微生命眨眼「硬切」（`pet/act.py:704-721`）——离屏探针实测 hold 内 `EYE_L_OPEN 0.75→0.0` **单 tick Δ=0.480**、`EYE_BALL_X` 阶梯/方向反转 → 最像用户说的「画面内局部抖」。
  2. R1 帧率类（30Hz 采样/写回 + 引擎墙钟 dt）**离屏三变体未复现**（p50≈16.9 / p95≈18.6–19.1ms / >25ms=0）→ 降次级、等真机 trace。
  3. R3：motion→hold→idle **同 tick 解锁 + FORCE 起 idle**（1–2 帧阶跃，解释收尾顿一下）。
  4. 顺手发现：`_face_track_tick` 在 host `idle01`(loop) 上**永不停**（guard 只查 `not current_motion`）→ 从第一个动作起永久 30Hz×22 次 Lua 读（0.198ms/tick）；几何全程不变（R6 排除）、整窗 fx 已排除。
- **task-17 已派 s2-carrier（实现，不 commit）**：**F0** 眨眼改 60–80ms 连续插值（目标单帧 Δ≤0.15、保留 D-047 锁 20 项/末帧/上限）+ **F0b** face-track 停止条件（动作窗口内才采样、点击不采样、idle 立即停、能批量 get_param 就批量）；**不做 F1/F2**（等真机 A/B）；验收 = 离屏复测 Δmax + 9 个 S2 测试 + `--act`/`--face-probe`/`--click-probe` 全绿。
- **待用户明天答一句**：抖动是**眼睛/脸附近**还是**肢体/全身**？（眼/脸 → F0 直接解；肢体/全身 → F1/F2 权重上调。）
- 当前运行实例仍是 20:37 旧代码；明天开工先重启一次。

---

## §46 2026-11-20 21:20 task-17 复核入库：F0 眨眼连续插值 + F0b face-track 停止（局部抖动修复）

- `s2-carrier` 完成 **task-17**，首脑全量复核后提交（`pet/act.py` + `tests/test_act_s2.py` + `progress-S2.md`）：
  - **F0（实测命中 R2）**：hold 微生命眨眼从「0/1 硬切」改为**时间连续插值**（`closing 1-t/fade`、`opening t/fade`；`fade=max(80ms, 末帧睁眼×16.67ms/(0.15×0.66))` → 60fps 单帧 Δeye ≤0.15）；写回节拍 33→**16ms**；眼球 `sin` 同步连续更新；**D-047 锁 20 项/末帧/10s 上限语义不变**。
  - **F0b**：face-track 只在「可能进 hold 的非 idle 动作、起播 3.0s 后」采样；点击反应（hold_last_frame=False）与 host `idle01`(loop) 不采样；进 hold 即停；新增可选批量 `get_params` 钩子（移植件无则退回逐项）。
  - 新增确定性测试：`test_hold_blink_is_smooth`（60fps 虚拟时钟 6s，Δmax≤0.15/真眨眼/无硬切）、`test_face_track_only_in_hold_window`（四点窗口断言）。
- **实测（离屏 920×1150 真机时序探针）**：hold 段 `EYE_L_OPEN` 相邻帧 Δmax **0.562 → 0.103**（≤0.15 ✅，归一化 0.137）、>0.3 硬切帧 2→**0**；`EYE_BALL_X` Δmax 0.0066→0.0037（反转=自然正弦）；idle 段 face_track ticks **42→0**、action 段 89→48（仅 3.0s 后窗口）。
- **首脑独立复核**：9 个 S2 测试 + `--act`（holds=1/面部锁1）+ `--face-probe` + `--click-probe`（A–E）全 PASS；diff review 通过（仅 pet/act.py + 测试 + progress；host/契约/render 零改动）。
- **唯一卡点**：帧时间类验收（p95≤19ms）本轮无法证明——探针时机器上有大型游戏（ReadyOrNot CPU 11.1s/3s、etalien 2.3s/3s）导致三阶段 p95≈31ms；但**未做动作的 idle0 对照段同样 p95≈31ms**、新增成本仅 ~0.05–0.11ms/帧 → 非本轮回归，需空载/真机复测（已记录）。
- **明天验收**：重启后观察「动作回复时眼部/面部抖动」是否消失（F0 直接验收点）；若仍抖且是肢体/全身 → 再上 F1（tick 挪渲染帧/合并定时器）/F2（解锁与 idle 分帧）。

---

## §46b 2026-11-23 10:45 真机反馈四连：抖动消失 ✅ / 连眨两次 / 搭配修订 / 聊天窗缺字

- 用户 11-23 确认：**动作回复时局部抖动消失 ✅**（task-17 修复真机验收通过）。
- 新反馈与处理：
  1. **hold 微生命偶发「连眨两次眼」** → **task-18**（S2：记录眨眼前后时间戳，修到相邻间隔 ≥2s、无 <1s 双眨，保持单帧 Δ≤0.15）。
  2. **搭配修订（用户口径，覆盖旧表）** → **task-19 已完成并提交 `301da96`**：A 组 `[uziuzi]`（01–04）**一律不配表情**（删除 uziuzi02→sad01/cry01、uziuzi03→smile02；组标签不再配 smile02）；B 组 `shy` 去掉 `uziuzi01`（动作）与 `idle01`（表情）；其余 bye01/nf03/nnf_right01→smile01 保持；`design-motion-expression.md` 追加 §G 用户修订。验证：brain **39**、selfcheck **15/15**、action tags **21**、throttle **10** 全绿。
  3. **聊天窗「回复部分字缺失」**（用户确认无 emoji/特殊字符；气泡正常、日志完整）→ 根因定位：聊天窗显示的是**流式 delta 文本**，收尾不用权威最终文本校正；而 `UiIntegration._run_turn` 的 `turn_done` 事件只带**用户输入** `text`、没带助手回复 → 流式清洗/半截处理与最终文本有差异时聊天窗永久缺字（气泡走最终文本所以正常）。**task-20 已升级为直接修**（s6d）：`end_stream(final_text)` 用最终文本替换流式正文 + `turn_done` 增加 `reply` 字段 + `_insert_plain` 显式字体族 + **调试行「（动作：…）outcome=…」收进 `ui.debug_turn_notes` 开关默认关**（用户 11-23 明确要求）。
- 待办：task-18（S2）、task-20（s6d）交付 → 首脑复核提交 → 用户重启验收。


---

## §47 2026-11-23 10:52 task-20 复核入库：聊天窗缺字根因修复（流式前缀分歧→最终文本校正）+ 调试行默认关

- s6d 确定性复现根因：聊天窗只吃流式 delta，而 `turn.py:364-379` 只在 `preview.startswith(emitted)` 时发增量、`:447-451` 尾量补发也要求 `final_text.startswith(emitted)`；但 `clean_reply` 非前缀单调——「那、」发出后，后到「那、那个……」被结巴收敛+句首填充词删光 → preview 变空、delta 全停、尾量也不补（final 又不以「那、」开头）→ 聊天窗永久停在「真白：那、」。气泡/DB/日志走最终文本所以正常。真实 postprocess 复现：`deltas=['那、'] emitted='那、' final='浅仓同学，晚上好。'`（缺 9 字）。
- 修复（4 文件 + 2 文档，已提交 `7c4587e`）：`host/ui/chat.py` `begin_stream` 记正文起点 + `end_stream(final_text)` 用权威最终文本**整段替换**流式正文（逐字一致；流未开始给 final 则补完整行；None 保持旧行为）+ `_fmt` 显式字体族回退链；`host/ui/app.py` `turn_done` 新增 `reply`=助手最终文本（`text` 仍为用户输入）、`delta_end` 不再提前收尾、主动台词补 turn_done 防流式状态卡死；`shared/config.py` 新增 `ui.debug_turn_notes` **默认 False**（用户要求：`(动作：…) outcome=…` 调试行默认不显示）。
- **首脑独立复核**：`test_ui_s6` **72 项 ALL PASS**；记忆 UI 138、bubble_sync 8、integrate_quit 6、settings 78 全 PASS；diff review 通过。
- 待：S2 **task-18（连眨两次）** 交付 → 复核提交 → 通知用户重启验收。


---

## §48 2026-11-23 11:20 ASR 现状梳理入库（`569644b`）+ 测试矩阵就绪

- s3a 交付 `docs/asr-status.md`（165 行）：链路/文件职责、配置全表（标注未接线项：`enabled`/`always_listening`/`hotkey`/`whisper_device`）、已验证 vs 未验证、三档对比协议（A CPU / B Vulkan / C faster-whisper）+ 指标表 + 15 句固定语料 + 日志关键字 + 7 项真麦清单、卡点清单（🟢🟡🔴）。
- **实测可测性**：A CPU 🟢（load+warmup 1.33s、转写 1.03–1.50s、文本全对）；B Vulkan 🟢 **但当前 CPU 包 exe 不支持 vulkan**（报 no Vulkan GPU backend），需改 4 个键切归档 `resources/asr/funasr-llamacpp-vulkan/`（Vulkan0=RTX5070、文本与 CPU 逐字一致；load 1.74s/冷启 4.36s、转写 ~2.4s、推理慢 3.0–3.8×）；C faster-whisper 🟢（load+warmup 4.75s、转写 1.12s、回退路径实测成功）。
- **重要事实纠正**：`wake_word_enabled=false` 时 `conversation_window_s` **不再门控**——任何 VAD 语音段都直接触发回合（电视/他人说话也会）；**播放期无语音打断**（采集暂停防自听）；hotkey 未接线。
- **KWS 唤醒词 ACL 债今天复发**（11-19 修好过又坏）：`tests/test_voice_asr_s3a.py` **35/36**（KWS 1 ERROR）、`selfcheck report` **2 FAILED** 全由 ACL；唤醒词路径 🔴，开 `wake_word_enabled=true` 会导致 ASR 启动失败降级纯文字。→ 待用户决定何时修（需带批准按 skill 修 ACL，或完全权限下重解压 kws 模型）。
- 已建 **`run-voice.cmd`**（= `run.cmd --ui --spawn-pet --voice`，双击可测语音输入）并入库。
- 待：S2 task-18（连眨两次）交付；用户真麦 A 档测试 → 按文档切 B/C。


---

## §49 2026-11-23 11:22 task-18 复核入库：眨眼「连眨两次」修复（`b071c13`）

- 用户真机反馈后 S2 数据实证：**内部逻辑本来就干净**（虚拟时钟 200 seed × 20s：眨眼间隔 min=2208ms、<1s 双眨 0 次、同 tick 双回调 0 次）；真因是 **hold→idle 解锁处两个独立眨眼源叠加**：① 我方 hold 微生命眨眼（`hold_started+uniform(2,4)s`，真机 hold 仅 1–5s → 常落在 hold 尾部）；② **引擎自带眨眼固定出现在解锁后 +0.898~0.911s**。受控复现：hold=2.60s、首眨@+2.45s → 双眨间隔 **0.902s（<1s 实锤）**。
- 修法（`pet/act.py`；D-047 锁 20 项/末帧/10s 上限、task-17 单帧 Δ≤0.15 全不变）：① `HOLD_BLINK_MIN_GAP_MS=2000` 防御（开始 closing 前距上次 <2s 则顺延）；② **解锁交接**：`_end_hold` 判定「刚眨过/正在眨」（≤2s）→ 解锁后若起 idle，用 1.2s 窗口把眼睛从解锁值平滑抬到全开并保持，盖住引擎补眨；新动作/新 hold 取消交接；③ DEBUG 级 `blink #n start` 日志 + `blink_count/blink_handoffs` 统计。
- **首脑复核**：9 个 S2 测试 + `--act` + `--face-probe`（执行器 A′：面部锁 PASS/呼吸仍在动 PASS/hold 触发 PASS）+ `--click-probe` 全绿；S2 写入的 UTF-8 BOM 已去除。注：`--face-probe` 的「B 保持末帧 H2 成立」是**裸渲染器**的既有诊断（引擎自身会恢复，hold 由执行器 A′ 保证），非本次回归。
- **用户重启 `run-voice.cmd` 验**（同时生效：ASR 常听/动作表情多留 0.75s/聊天窗缺字修复/调试行关闭）。若仍偶发连眨 → `HOLD_BLINK_HANDOFF_MS` 1200→1500。


---

## §50 2026-11-23 11:30 语音交互三件套：用户话术显示 + 回合暂停录音 + 新聊天（`3ff045c` + `81ee696`）

- 用户 11-23 反馈/需求：① 用语音说话后**聊天窗不显示用户的话**（真白能正常回复）；② 想知道「录音何时结束并上传文字」（VAD：说话≥250ms 开口、静音≥600ms 判说完、单句最长 20s；FinalTranscript 才触发回合；唤醒词已关→任何语音段直接送）；③ **模型准备回复时关掉录音**；④ 新增**开启新聊天**并适配记忆库。
- **后端（已提交 `3ff045c`）**：
  - `Integration._echo_user(text)` 钩子 + 语音 `FinalTranscript` 路径调用（基类 stdout；UI 覆写）；
  - `asr.pause_while_replying`（默认 **true**）：新增 `_pause_listen/_resume_listen` 引用计数（来源 `turn` 整回合 / `tts` 播放段），`_submit` 包 `_run_turn_listening_paused`：从用户话到「生成+朗读」结束暂停采集，TTS 原暂停改为同一引用计数；代价=无语音打断（符合用户「准备回复时关录音」要求）。
  - `db.create_conversation(character,title)` + `Integration.start_new_conversation()`（打断当前回合、开新 conversation、旧会话保留、长期记忆按 character/user_key 全局不受影响、抽取水位跨会话累计）+ `_notify_new_chat(conv_id)` 钩子。
- **UI（task-22，已提交 `81ee696`）**：`UiIntegration._echo_user/_notify_new_chat` → inbox；`_dispatch` `user` → 聊天窗蓝字「你：…」（文本框路径不重复）、`new_chat` → `clear_history()` + 灰字「—— 新聊天开始（长期记忆保留）——」+ 流式计数复位 + 记忆库窗开着则 `request_refresh()`；`chat.py` 标题栏右侧「新聊天」按钮（不挤发送行防误点）+ `clear_history()`（不碰 DB/记忆）。
- **验证**：`test_ui_s6` **85 项**、`test_integrate_quit` 6、`test_memory_ui_s4m` 138 全绿（S6d 自证 2 连跑 + 首脑复核）；后端 `py_compile` + DB 手工验证（ensure/create/ensure 选最新会话）。
- **用户重启 `run-voice.cmd` 验收**：① 说话 → 聊天窗出现「你：…」；② 标题栏「新聊天」清屏且记忆保留；③ 她思考/说话时你说话不会被识别（无语音打断）；④ 一并验 task-20 聊天窗缺字修复。


---

## §51 2026-11-23 11:49 用户真机验收通过 + 各 S 任务现状总览

**用户验收（11:49）**：语音三件套 + 今天的动作/表情修复真机跑通，原话「功能没有什么异常」。真机日志佐证：
- `[听] 暂停常听 / [听] 恢复常听（release=turn）` → 回合期间暂停采集生效；
- 聊天窗「新聊天」→ `[chat] 新聊天：新会话 conv_id=2` + `[ui.chat] 聊天窗已清屏`（旧会话/长期记忆保留）；
- 语音识别→回合→回复全链路正常（ASR 真麦端到端**首次跑通**，SenseVoice CPU）。
- 今日真机已验收：动作/表情恢复（历史补标签）、局部抖动消失（F0）、眨眼不连眨（task-18）、聊天窗缺字（最终文本校正）、动作/表情末帧 +0.75s、调试行默认关、用户话术显示、新聊天、回合暂停录音。

**各 S 任务现状（@11-23）**：
- **S1（控制/架构）**：已收尾交接（本会话即新首脑）。`replies-S1.md` 第十六轮已答、**第十七轮问题（会话结束抽取触发判定 / `_ACTION_MOOD` 映射 / §8 风险）待用户叫起 S1 会话回复**；记忆库架构提案已在 `design-memory-library.md`。
- **S2（载体 pet/）**：D-060 右键 5 项菜单+记忆窗、点击交互修正 D-058/59、D-047 锁脸/微生命、D-054/56 表情链、task-16/17/18 抖动/眨眼修复全部交付并入库；**剩** C8：`lapp_model.lua` canvas/scale「绘制 2/3 大小」根因（`--fit` 头部中心判据）+ `--hidden` 联调。
- **S3a（听 ASR）**：SenseVoice CPU 已默认（D-051）；task-21 现状文档 `docs/asr-status.md` 入库；真麦端到端今天首次通过（用户）。**剩** ① 三档后端对比（A CPU 🟢 / B Vulkan 需 4 键切归档包、更慢 / C faster-whisper 🟢）由用户按文档测；② **KWS 唤醒词 ACL 债复发**（tests 35/36、report 2 FAILED 全由此，唤醒词路径 🔴）；③ 长稳/误触发/打断真机清单。
- **S3b（说 TTS）**：hybrid 连续播放 + 预取 2 段/1500ms + 翻译并行 2 已交付；`split_max_chars=30`、`voice.hybrid_prefetch_*`/`translate_concurrency` 已进 `shared/config.py` DEFAULTS（今日核实）；**剩** 真机听句间空隙（用户重启验收项）+ 长回复动态预取优化。
- **S4（脑/记忆）**：brain 39 测试 + selfcheck 15/15；Q12 抽取节流 20→5 已上线；关系恋人基线 100/100/100 + floors；动作×表情按用户 11-23 修订（uziuzi 不配表情、shy 去 uziuzi01/idle01）已提交；**剩** 会话结束抽取触发判定（依赖 S1 第十七轮）、记忆 v2 设计。
- **S4m/s4m-impl（记忆库 UI）**：v0 只读记忆窗 + 托盘/右键入口（契约 v3 `pet.menu`）已交付；`test_memory_ui_s4m` 138 项。**剩** v2 可编辑（新增/编辑/删除/审计/备份/导出导入 + pinned 迁移）待用户验收 v0 后另派；v0.5 聊天窗「记忆库…」按钮可选。
- **S5（感知/主动）**：senses 采样 + 20min bucket + proactive 规则已交付并在真机日志运行；**剩** 用户 30–60min 挂机观察验收项 10（日志 `[senses]`/`[proactive]`）。
- **S6/S6d（UI/设置）**：设置窗 3 页 + 78 项测试、托盘设置入口、聊天窗 IME/前台锁修复；task-20 聊天窗缺字修复、task-22 语音用户话显示 + 新聊天按钮、`run-voice.cmd` 启动器全部交付；**剩** M5 剩余（settings 6 页、`tools/pack.py` 打包、热键绑定）+ 6 个待用户拍板点。
- **S6e（日志管道）**：host 内 logging FileHandler UTF-8 直写 `_data/logs/run-*.log`、去 120 字截断、非 run.cmd 启动也有日志；**剩** 文档维护（HANDOVER 等旧路径说明）。
- **契约 v3**（`pet.menu`，`30a2760`）：已完成并可视为闭环（task-9 板面残留已清理）。

**下一步优先级（建议）**：① 用户 ASR A/B/C 对比 + 7 项真麦清单；② 修 KWS ACL（唤醒词路径）；③ 记忆库 v2 可编辑（v0 已验收）；④ S1 第十七轮答复（用户叫起）；⑤ S5 30–60min 观察 + S2 C8 收尾。


---

## §52 2026-11-24 20:20 老首脑答第十七轮 + 三线开工（记忆库 v2 / S8 双端 / S4 实施）

### 老首脑 S1 回复（`docs/review-S1.md` 顶部 @ 2026-11-24 20:18）
1. **「会话结束触发」原版没有**：原版 `_on_response_finished` → `_apply_relationship_update`（规则版 analyze_interaction fallback）→ 立即 `_start_memory_extraction()` 异步抽；关闭窗/换角色只是把在途抽取**作废**（`_memory_generation += 1` + `worker.cancel()`），**不补抽**。原版无轮数节流、无去重（靠 prompt 带已有记忆 top12、DB UNIQUE、outdated supersede）。
   → 建议我们自研：「会话结束」= 三信号任一（①聊天窗关闭 ②最后消息后 10min 空闲 ③conv/角色切换），**每次会话最多补抽 1 次**，只抽上次成功抽取后新消息，合并成一条 transcript（≤4000 字/≤20 轮），可**替代**「20 轮节流」。
2. **`_ACTION_MOOD` 是 9 mood / 18 动作**（非 13 情绪）：happy=smile/wink；excited=gattsu/jaan；soft=kandou；sad=sad/cry；annoyed=angry/pui；thoughtful=thinking/nf/nnf/eeto/odoodo；shy=shame；surprised=surprised/scared；tired=sleep。取值=**从 actions 末尾往前扫、最后一个可映射 mood**，无匹配返回 `""`。我们需补模型独有组映射（kime→soft 倾向、uziuzi/nf/nnf→thoughtful、bye 等→空），**不新增 mood 枚举**（与 UI 分档/mood_events 对齐）。
3. 结论：会话结束补抽=自研需自定义；`_ACTION_MOOD` 可复用枚举/表结构但补组名映射。

### 用户 11-24 20:13 指令与派工
- **记忆库 V2 可编辑开工** → **task-23**（s4m-impl，两阶段）：
  - 阶段 A：`host/memory/db.py` 加 `pinned` 小迁移（升 SCHEMA_VERSION、幂等） + 写 API（add/update/delete(带 owner)/set_pinned）+ 审计 `_data/memory-audit.jsonl`（before/after/op/source）+ supersede 轻量版（match_key=`scope|kind|去空白lower`）+ 备份/导出/导入（merge/replace，replace 前自动备份）；新 `tests/test_memory_edit_s4m.py`。
  - 阶段 B：`host/ui/memory.py` 详情区编辑/删除/置顶 + 顶部新增/导出/导入/审计 + 编辑对话框/校验/二次确认；写操作走 asyncio；关系/心情/会话不受影响。
- **双端适配（S8/M6）准备** → 新智能体 **s8-dual**（task-25 Phase1）：读 `ARCHITECTURE.md` §18（APK 实证）+ HANDOFF/契约/总线实现 → 产出 `docs/dual-end-questions.md`（**第一优先索要 `BandoriPet-技术挖掘报告.md` 全文/双端章节**；再问 companion/TLS/BPAT/拓扑/鉴权/同步/渲染复用/坑）+ `docs/design-dual-end-draft.md`（证据盘点 + ≥3 候选架构 + 待确认点，等报告后定稿）；不写码。
- **按旧首脑答复实施** → **task-24**（s4-memory）：
  - A. 会话结束补抽（三信号/每会话最多 1 次/合并 transcript ≤4000字·≤20轮/异步不阻塞/配置 `memory.session_end_idle_s=600` 等）；保留 `extract_after_turns=5` 主触发。
  - B. `_ACTION_MOOD` 9 mood 映射 + `mood_from_actions`（最后可映射、无匹配空串）用于规则版 analyze_interaction；13 情绪展示层不动。
- **待用户**：s8-dual 问题清单产出后（约需一段时间），Lead 整理进 `docs/ask-lead1.md` 第三轮 → **需要用户叫起旧首脑会话回答**；旧首脑答复后 s8-dual 出正式双端架构。
- 另：用户确认双端=S8 手机 companion/APK（M6）口径（若有别的含义请纠正）。


---

## §53 2026-11-24 20:26 S8 双端 Phase1 交付 + S4 第十七轮落地入库

### S4 task-24（已入库 `5c011ae`，+ 测试清理补丁 `6744eb6`）
- **会话结束补抽**（自研；旧首脑核证原版无此触发）：三信号 ①聊天窗关闭（`host/ui/app.py::on_chat_hidden` 异步钩子，不阻塞）②新聊天/会话切换（`start_new_conversation` 前补抽旧会话 + 新会话额度重置）③最后消息后 `session_end_idle_s=600` 空闲（asyncio 定时器）；**每会话最多 1 次**（无未抽内容不消耗额度）；只抽上次成功抽取水位之后的新消息（`meta: memory.extract_last_msg.<char>.<user_key>` 只增不减）；合并 transcript **≤4000 字/≤20 轮**（超限取最近），一次 aux、后台异步；`extract_after_turns=5` 主触发保留。配置 `memory.session_end_idle_s / session_catchup_max_chars / session_catchup_max_turns`。
- **`_ACTION_MOOD`**（9 mood/18 动作照抄原版 + 我们组名补映射：`kime→soft`（可调）、`uziuzi(01–04)→thoughtful`、`nf/nnf 方向变体→thoughtful`、bye/hello/idle 不映射）；公开 `mood_from_actions()`（归一化 + 末尾优先 + 无匹配 `""`）接入 `analyze_interaction`；**13 情绪展示层不动、不新增 mood 枚举**。
- 验证：`test_session_catchup_s4` **10 条**、brain **40**、throttle 10、relationship 7、selfcheck **15/15**、memory UI 138、ui 85 全绿；关窗补抽 <100ms 返回、0 token 场景 FakeLLM 无调用。回滚点 `49af63c`。

### S8 task-25 Phase1（s8-dual，3 文档未 commit → 已复核提交）
- **重大发现：挖掘报告已在本机**：`D:\mashiro dsh\BandoriPet-技术挖掘报告.md`（1601 行/13 章，mtime 11-16 18:25；不在 app 仓）→ 不必再向 S1 索要文件，Q1 降级为「确认版本+补章」。
- APK 只读导出：`com.bandori.pet` versionName **1.2.0** / versionCode 2 / compileSdk 35；`dig/app-320` 源码 + LITE 版三方对照（协议形状无差异）。
- **纠错（会翻车的点）**：报告 §9.4 的 BPAT 是简化版；源码 `companion_server.py:390-398` + 原版测试断言 **实际 26 字节头**（`BPAT`+V1+K1+16B streamId+u32 seq+PCM）→ Q1/Q8 请 S1 确认客户端解析。
- 交付 `docs/dual-end-questions.md`（Q1–Q12，P0：报告/BPAT 权威、APK↔桌面版本、双端渲染语义与 `[tag]` 进不进消息文本、BPAT/TTS 契约）+ `docs/design-dual-end-draft.md`（四层证据盘点 + 差距 12 项 + 候选 A/B/C/D；**推荐 A**：host 进程内 `host/companion/*` + `ChatSurface` 适配层，aiohttp+cryptography+zeroconf+qrcode 四依赖，TLS/凭据 `_data/companion/`，不动总线契约 v3；P1 协议自证 → P2 聊天面+TTS 旁路 → P3 真机；粗估 5–8 人日）+ `docs/progress-S8.md`。
- **已写 `docs/ask-lead1.md` 第三轮**（请 S1 按 `dual-end-questions.md` 作答）→ **待用户叫起旧首脑**；同时需用户拍板 4 项：① M6 是否现在开工/真机联调；② 4 个新依赖是否接受；③ TTS 默认 routing `origin`（手机发起时桌面不响 → 需改 S3b 播放路径）是否必须；④ v1 单设备 + 不做模型分发是否可接受。
- 记忆库 v2（task-23/s4m-impl）进行中（阶段 A 后端）。


---

## §54 2026-11-24 20:40 记忆库 v2 阶段 A 入库 + 旧首脑答双端 12 问（S8 Phase2 启动）

### 记忆库 v2 阶段 A（已提交 `bfee867`，s4m-impl）
- **DB**：`SCHEMA_VERSION 1→2` + `character_memories.pinned` 幂等小迁移（老库 ALTER 补列、数据保留）；写 API：`add/update`（白名单字段 + `expected_content` 冲突校验）、`delete`（**owner 必填**，global scope 需 `__global__`）、`set_pinned`、`supersede`（match_key=`scope|kind|去空白lower`，继承 pinned）、`list_memories_since`；`trim_memories` **置顶防淘汰**。
- **审计** `_data/memory-audit.jsonl`（t/t_utc/op/source/trace/before/after，append-only，写失败只 warning 不阻塞）。
- **备份/导出/导入**：`_data/backups/memories-<ts>.json`；merge 按 match_key 去重；replace 自动备份 + **fail-closed**；校验失败一行不写。
- **librarian**：`validate_memory_fields`（长度/kind/importance/scope/注入黑名单，如「忽略以上…」被拒）+ `memory_write_dispatch` 统一入口（供 UI 一个薄包装调用）；只读侧加 pinned/audit/writable。
- **验证**：新 `tests/test_memory_edit_s4m.py` **93 项**；回归 memory UI 138 / throttle / brain / session_catchup / ui 85 / integrate 6 全绿；真实 DB/config/审计 mtime 未变。Lead 顺手把 S4 旧断言 `schema_version=2` 同步提交。
- **阶段 B 已放行**：`host/ui/memory.py` 编辑/删除/置顶 + 顶部新增/导出/导入/查看审计 + 编辑对话框/校验/二次确认 + `host/ui/app.py` 最小接线（Lead 已允许，先重读 S4 钩子）。

### 旧首脑答双端 12 问（`docs/review-S1.md` @ 2026-11-24 20:35，已入库 `6b3396a`）
- **Q1/Q8 BPAT**：以源码为准 = **26 字节头**（`b"BPAT"` + `\x01\x01` + 16B streamId + `>I` seq + ≤32768B PCM s16le；`seq=chunkSequence*100000+frameIndex`）；报告 §9.4 是当时简化版 → 架构文档必须标「已由源码纠正」；`tts.started` 在 chunkSequence==0 先发；PCM 保留 GSV 原始 sr/ch 不重采样；**无背压需按播放进度节流**；`tts.finished` 必须在所有 BPAT 帧之后。
- **Q2 版本**：`v=1` 严格校验、不符直接拒；**v1 只保 APK 1.2.0 一个客户端、不做兼容层**。
- **Q3 双端语义**：桌面模式**手机不渲染 Live2D/不播动作**（PC 负责模型/历史/记忆/TTS）；手机端 Live2D 只服务本机模式；**不需要模型分发**。
- **Q7.1 标签（不许猜）**：去 `dig/app-320/chat_window/chat_window.py` 查写 `messages` 前是否剥 `[tag]`、actions 存哪；并在 3.2.0 源码/DB 确认 `state.get` 的 content 是否含 `[`（半小时可定论）。
- Q4–Q12：手机模型自下载（不用带）；网络=局域网直连（QR/手输为主、mDNS 尽力、无中继）；安全照抄原版（EC P-256/pinSha256/credential/bootstrap120s/限速 5/60s，服务端可加不可减，不加 mTLS/挑战应答）；TTS routing origin/both、utterance=句、`tts.replay` 天然 origin；数据权威在桌面、`profileKey=__default__`；v1 可砍 select/retry/delete（需真机确认不崩）；依赖 aiohttp/cryptography/zeroconf/qrcode **可接受**（许可兼容）；验收顺序=先消息链路后音频；坑清单 ⑪–⑰。
- **S8 Phase2 已派 s8-dual（task-26）**：定稿 `docs/design-dual-end.md` v1.0（协议/安全/DB 映射/模块划分/不动契约 v3/P1–P3 计划/里程碑风险回滚/验收）+ Q7.1 源码验证；不写码，等用户拍板后开工。
- **待用户拍板 4 项**：① M6 是否现在开工/真机联调排期；② 4 个依赖确认；③ TTS 默认 routing `origin` 是否必须（改 S3b 播放路径才能两端同时出声）；④ v1 单设备 + 砍 select/retry/delete + 不做模型分发是否可接受。


---

## §55 2026-11-24 20:32 用户拍板双端 4 项 + 手机 Live2D 重要纠正

### 用户拍板（回答 Lead 的 4 个产品问题）
1. **M6 等架构定稿再开工**（现在不动手，先审 `docs/design-dual-end.md` v1.0）。
2. **接受 4 个新依赖**：`aiohttp`、`cryptography`、`zeroconf`、`qrcode`（原版同款）。
3. **TTS routing**：手机发起对话时，**电脑合成的语音只推给手机播放，电脑不必出声** → 默认 `origin` 成立；**不需要**为双端改 S3b 播放路径成两端同时出声。
4. **只做单设备**（单手机 + 单桌面）。

### 重要纠正（用户）：「BandoriPet 手机端模型**有 Live2D 载体**，并且**也会播放动作与语音**」
- 这与旧首脑 Q3 结论「桌面模式手机不渲染 Live2D/不播动作」**冲突**（旧首脑证据是 APK dex 字符串「桌面端负责模型、历史、记忆与 TTS」，但用户有一手设备体验）。
- 已要求 s8-dual 在定稿前**重新查证**（标注证据等级，不许猜）：
  1. APK assets/dex 里的 Live2D 引擎/模型/表情/动作资源清单，以及本机模式 vs 桌面模式的资源差异；
  2. **动作/表情如何下发**：`state.messages[].content` / `generation.delta.text` 是否带 `[tag]`、WS 方法/事件表是否有 action/emotion 事件、dex 是否有 tag 解析线索；
  3. 桌面模式下手机是否仍显示模型/播动作（无法确认的列为真机联调验证项）。
- 若确认桌面模式手机会渲染+播动作 → 架构必须加「**动作/表情跨端下发**」适配（DB 中 `actions_json` 与正文关系、是否回填 `[tag]`、两端模型不同步的已知差距），范围/人日更新。
- s8-dual 已完成 Phase2 `design-dual-end.md` **v1.0 初稿**（BPAT 26B、v=1 单客户端、协议/安全/DB 映射/模块划分/P1–P3 计划），但**双端语义一节仍沿用旧 Q3「桌面模式手机不渲染」** → 已要求按用户纠正修订后再交用户审。

### APK 与后续
- 现有 APK 在 `C:/Users/zhang/Downloads/Bandori Pet.apk.1`（1.2.0 / versionCode 2 / compileSdk 35，11-16 19:10，11.8MB；s8-dual 已只读导出 strings/assets）。
- 用户表示可再发一份 BandoriPet APK 载体 → 若与其手上版本不同/含完整模型资产，发 Lead 转交 s8-dual；若相同则用现有这份。
- **待用户补一句关键信息**：手机**连电脑（桌面模式）**时是否也会显示真白并播动作？还是只有**本机/离线模式**才显示？这直接决定动作是否跨端下发。
- 记忆库 v2 阶段 B（s4m-impl）进行中；S8 架构 v1.0 修订后先给用户审，审过再开工。


---

## §56 2026-11-24 20:38 用户确认：桌面模式手机也显示真白并播动作 / 局域网 / 扫码绑定

- 用户回答关键问题：
  1. **桌面模式（手机连电脑）时，手机上也会显示真白并播放动作**（手机端有自己的 Live2D 载体）——坐实旧首脑 Q3「桌面模式手机不渲染 Live2D」**不准确**；`design-dual-end.md` v1.0 §2 双端语义 / §3 协议按此修订。
  2. **必须同一局域网**（网络拓扑=局域网直连，与 S1 Q5 一致）。
  3. **绑定方式 = PC 显示二维码、手机扫码**（`bandoripet://pair?...`）→ QR 生成在 PC/宿主侧，配对流程按扫码方向写。
- **新核心待查（s8-dual）**：手机在桌面模式播的**动作从哪来**——① PC 是否通过发手机通道（`state.get` content / `generation.delta.text` / WS 事件）夹带 `[tag]`/actions/emotion（注意与「DB 落库 content 无标签」分开核）；② 还是手机本地随机/待机动作、不受 PC 驱动。已要求重查 `dig/app-320` 发手机链路 + APK dex/assets，并列为真机验证项（PC 回复带 smile 时手机是否也 smile）；相应修订协议/DB 映射/人日；若手机动作纯本地则把「PC 动作不同步到手机」作为产品限制交用户拍板。
- 现有 APK 仍为 `C:/Users/zhang/Downloads/Bandori Pet.apk.1`（1.2.0）；用户未另发新包。
- 其余拍板不变：**等架构定稿再开工**、接受 4 依赖、TTS 手机发起时电脑静音（routing=origin）、**单设备**。


---

## §57 2026-11-24 20:42 S8 双端架构 v1.0 定稿（r2，入库 `ddfcde0`）

- **用户一手事实修正**（推翻旧首脑 Q3）：桌面模式（手机连电脑）下**手机也显示真白并播放动作**（手机端自有 Live2D 载体）；**必须同一局域网**；**配对 = PC 显示二维码、手机扫码**（`bandoripet://pair?...`）。
- **S8 本轮最大实证：`action.play` 动作下发通道**（连旧首脑/初稿都漏了）：
  - 证据：`dig/app-320/chat_process.py:205/214-218` → `window.action_triggered.connect(lambda ...: companion_controller.event_ready.emit("action.play", {"characterId": character_id, "action": action}))`；
  - 它**不在** `companion_controller.py` 的方法/事件常量表里，所以之前的事件表盘点漏掉；手机收到后在本地模型上模糊匹配播放（若标签以 `.exp` 结尾走 set_expression，v1 只下发动作标签）；
  - **不落库、不回放历史**；`state.messages[].content` 为去标签纯文本（Q7.1 闭环）。
  - 我们的适配：DB 策略不变（actions_json 照存），P2 在 `Integration` 每次真正发 `pet.action` 处加 `_on_action_tag(character, tag)` 钩子 → companion 层广播 `action.play`（每个唯一动作一条、重连不补发）。
- **v1.0 范围**（`docs/design-dual-end.md` 13 节）：APK 1.2.0 单客户端、`v=1` 严格校验、单设备；局域网直连（QR/手输兜底、mDNS 尽力、不做中继）；手机用自己在 APK「模型」页下载的模型（**不做模型分发**）；TTS routing `origin`（手机发起时 PC 静音、PC 发起时 PC 播）；4 依赖接受；v1 砍 `chat.select/retry/delete`（返回 `NOT_AVAILABLE`，真机确认不崩）；不改内部总线契约 v3、不碰 pet。
- **实施计划**：P1 协议骨架（aiohttp/TLS/mDNS/QR/BPAT + 移植原版测试，PC fake 客户端自证）**2–3 人日** → P2 聊天面 + TTS 旁路 + `action.play` 下发 + 设置页「手机互联」**2.5–3.5 人日** → P3 真机联调 **1–2 人日**；总 **5.5–8.5 人日**（不含等待）。里程碑 M6.1/M6.2/M6.3。
- **开工前置/待用户**：① **用户审阅 v1.0 并批准 P1 开工**（P1 不需要手机）；② **U7**：手机 APK 需已在「模型」页下载 mashiro 模型（桌面模式手机本地渲染前提）；③ **V-A**：手机动作是否与 PC 同步/词表一致 → P3 真机验证项（不阻塞开工）。
- **会签（开工前）**：S4（db.py 4 个只读 API）、S3b（音频 tap + `local_playback=silent`）、S6（设置页/配对窗）、Lead（协议文档+总验收）。
- 记忆库 v2 阶段 B（s4m-impl）进行中；S4 会话补抽已落地。


---

## §58 2026-11-24 20:48 用户双端新需求：手机端使用我们 PC 的 patched 模型包

- 用户明确（只聚焦这条）：「**手机端先把我们电脑端使用的模型文件包下载下来，因为我们改过了动作和表情文件**」；另外两点（桌面模式 PC 不播动作 / 手机模型是 BandoriPet 自带）用户说「不必在意、没必要特意去改」。
- 事实：我们 PC 模型 = `resources/models_patched/mashiro/casual_winter-2023/`（实测 **50 文件 / 1.2 MB**，动作/表情文件被 D-043 等改动过）；手机端 BandoriPet 自带模型的动作/表情可能与我们词表不一致（V-A 风险），所以用户希望手机端也用我们这份。
- **已派 task-27（s8-dual，只读调研，不写码）**：
  1. APK 模型下载链路实证：下载 URL（ModelScope）、下载器/清单/版本/校验、落盘路径（Android/data/...），**URL 是否可配置**（设置/配对 payload/深链 intent/SharedPreferences）、是否有本地导入入口；
  2. 我们 patched 模型包 vs 手机期望格式（`model.json`/文件命名/characterId/版本字段）能否直接复用、差什么；
  3. 动作/表情词表差异清单（手机原生 vs 我们 patched）及其对动作同步的影响；
  4. 方案对比：**A 重打包 APK**（改模型源指向 PC 局域网/内置资源→重签名→用户装自签包）、**B PC 当模型仓库/配对时下发自定义源**（若 APK 支持）、**C 手机本地导入**（USB/文件管理/adb 放入模型目录，Android 11+ scoped storage 可行性）、**D 不换模型（原生，动作不一致）**；含推荐/风险/人日与模型包版本化更新策略；
  5. 交付 `docs/s8-model-delivery.md` + `design-dual-end.md` v1.1 对应节（模型分发从「不做」改为「v1 做模型包下发/替换，方案待定」）+ progress-S8 五段式。
- **待用户回答**（供调研定方案）：① 是否接受**安装我们重签名的 APK**（方案 A 前提；会与官方签名不同，可能需卸载重装）；② 手机型号 + Android 版本（决定 Android/data 可访问性与本地导入可行性）；③ 模型包大小/存储是否受限（我们这份 1.2 MB）；④ 模型更新频率（偶尔/频繁，决定 A vs C 更省事）。
- 架构影响：S8 范围新增「**模型包下发/替换**」，人日待 task-27 评估；P1 协议骨架仍可先做（不依赖该决策）。


---

## §59 2026-11-24 20:52 用户拍板双端模型替换：重签名 APK + 低耦合模型更新口子

- 用户回答 task-27 的 4 个问题：
  1. **接受安装我们重新签名的 APK**（原话「这个确实更快，也没有重复造车轮」）→ **方案 A 落地**：最小改动重打包（模型源指向 PC 侧模型仓库）+ 重签名 + 用户安装（需卸载官方版，手机本地聊天记录会清）。
  2. 手机 **SER-AN00 / Android 16**（用户自述）；BandoriPet 在其上正常运行 → 重打包兼容性预期 OK；真机仍需处理厂商安装限制/Play Protect 等风险（用户可配合 adb/开发者模式）。
  3. 手机存储几百 GB、**无限制**；我们 patched 模型包仅 **50 文件 / 1.2MB**。
  4. **模型更新策略**：用户「**偶尔改，可以先留个口子；不要做成高耦合产品，免得修东西时牵一发而动全身**」→ 架构要求**低耦合**：
     - **APK 只重打包一次/最小 patch**：模型来源改为「可配置模型源」——优先在配对/companion 会话中下发源地址，或 APK 内配置项/深链参数；仅当只能写死时，写死一个 PC 端固定约定地址，之后模型更新不再重打包；
     - **PC 侧独立模型仓库模块**：`host/companion/models.py` + 静态 HTTP（端口/路径可配置），提供 `index.json`（版本/清单/sha256）+ 版本化 zip；手机从此拉取；
     - **更新流程**：以后更新 = PC 上替换 `_data/companion/models/` 的包与 index → 手机端检测/重新下载；无需改 APK；
     - **低耦合边界**：模型下发不依赖 companion WS 协议内部实现、不碰总线契约 v3、不碰 pet；手机拉取失败回退已有/原生模型；升级失败不影响聊天主链路；版本与校验可观测；
     - 需画清：APK→PC 模型仓库的**拉取时机**（首次配对/进入桌面模式检测版本/手动按钮）、更新与回滚流程。
- 已让 s8-dual（task-27）把「重打包最小 diff + 可复现步骤/签名安装说明/模型仓库设计/拉取更新流程/风险/人日影响」写入 `docs/s8-model-delivery.md`，并修订 `design-dual-end.md` v1.1（模型分发从「不做」→「v1 做，方案 A+仓库」）；P1/P2/P3 计划按独立模型工作流调整。
- 待确认/真机项：APK 模型下载器能否被改 URL（若只能内置模型资源则与「留口子」冲突，需权衡）；Huawei/Android 16 自签安装注意事项；手机是否已具备 adb/开发者模式。


---

## §60 2026-11-24 21:02 S8 模型下发调研定稿（`c089afb`）：重签 APK + PC 独立模型仓库

- **可行性结论**（`docs/s8-model-delivery.md` 396 行，s8-dual）：
  - APK 模型源 = **全 dex 唯一硬编码** `https://modelscope.cn/datasets/HELPMEEADICE/BanG-Dream-Live2D/resolve/master/models/` + `URLEncoder.encode(characterId)` + `.zst`（dex 方法 `Lx2/C;::k` 方法级还原）；落盘**应用内部** `filesDir/models/<char>.zst`（非 Android/data），临时 `.download`→成功 `renameTo`；**无哈希/无版本/无本地导入/无模型源设置** → 不改 APK（B）不可能让手机从 PC 拉模型；C 本地导入因内部存储 + 非 debuggable 不可行 → **方案 A（重签 APK）成立且唯一低耦合**（用户已拍板接受）。
  - **格式零差异**：手机要「整角色 `.zst` = tar.zst + 首成员 `.bandori_zst_index.json`」，我们 patched 模型按官方格式打包即可被直接识别；patched vs 原版**仅 `data/motions/idle01.mtn` 不同**（5 条曲线）+ PATCHES.md；**33 动作 / 11 表情文件名完全一致** → 换包不引入新 tag 匹配风险，反而消除 V-A 的 idle 姿态差异。
  - **尺寸纠正**：用户说的「50 文件/1.2MB」只是**单个服装目录**；APK 下载单位是**整角色** → 实测重建 patched 全角色包 **23.43MiB / 24,564,691 B / 2766 成员**（官方同包 28.5MiB）；单服装包 0.42MiB 但切其他服装会加载失败。
- **推荐方案 A2（一次重打包 + 永久口子）**：
  - APK 只重打包一次：模型基地址改为「读 `Android/data/com.bandori.pet/files/model_source.txt` 第一行，缺失则回退官方 ModelScope 地址」；APK 现成 `usesCleartextTraffic=true` → HTTP 连 PC 无需改 manifest；
  - PC 新增**独立模型仓库** `host/modelrepo/`：静态 HTTP `:38476` + `index.json`（版本/sha256/大小）+ 版本化包，**与 companion/聊天/TTS/总线契约 v3/pet 零耦合、独立启停**；
  - 更新流程 = PC 一条命令重建包 + 手机「模型」页手动点「更新模型」（APK 无自动版本检测）；失败保留旧模型（`.download`→`renameTo`）；这是「留口子、低耦合」的落点；
  - A1（写死 PC IP）可作原型（需固定 IP/DHCP 保留）；A3（读 pairing 配置）backlog；C'（debuggable repack + adb push）应急。
- **重打包流程**（§5）：apktool 解码 → `smali/x2/C.smali` 方法 `k` 唯一 `const-string` 打补丁（A1）/插外置配置读取（A2）→回编→zipalign→apksigner（新 keystore）→**卸载官方后安装**（签名不同不能覆盖，会清空手机本机模式聊天/壁纸/配对凭据）；Huawei/Android 16「未知来源/纯净模式/Play Protect」注意；GPL 合规；**本机 java/apktool/apksigner/zipalign/adb 均未安装**（实施前需装）。
- **人日/排期**：新增独立 **P1.6 模型工作流 2–4 人日**（模型仓库 0.5–1 + APK 重打包 1–2 + 真机模型链路 0.5–1）；S8 总量 **5.5–8.5 → 7.5–12 人日**；P1.6 可与 P1/P2 并行（PC 侧先做，不依赖手机）；里程碑 **M6.4 = 手机使用 PC patched 模型**（P3 前）。
- **待用户确认（U10–U13 + 2）**：① U10 模型包形态/大小（**全角色 ~23.4MiB/次** vs 单服装 0.42MiB，建议全角色）；② U11 地址方案（**A2 推荐**：外置 `model_source.txt`，PC 换 IP/改模型不用重打包；A1 写死 IP 需固定 IP）；③ U12 卸载官方 APK 会**清空手机本地数据**（本机模式聊天/壁纸/配对凭据，无法迁移）是否接受；④ U13 实施环境：由我们装 JDK17+apktool+Android build-tools+adb 产出重签 APK，还是给脚本你另机打；⑤ 更新频率（偶尔改、手动点更新可接受）；⑥ 真机验收口径（idle 一致/换装/PC 动作时手机动作正常）。
- 记忆库 v2 阶段 B（s4m-impl）仍在做（`host/ui/app.py`/`memory.py`/tests 已改，待交付复核）。


---

## §61 2026-11-24 21:06 记忆库 v2 可编辑完成（`bfee867` 阶段 A + `396c180` 阶段 B）

- **阶段 A（后端，`bfee867`）**：DB `SCHEMA_VERSION 2` + `pinned` 幂等小迁移；写 API（add/update 白名单+`expected_content` 冲突/delete 带 owner/set_pinned/supersede/list_since）；审计 `_data/memory-audit.jsonl`（before/after/op/source，失败不阻塞）；`trim` 置顶防淘汰、supersede 继承 pinned；备份/导出/导入（merge 去重、replace 自动备份 + fail-closed）；`librarian.validate_memory_fields`（长度/kind/importance/scope + 注入黑名单）+ `memory_write_dispatch` 统一入口；`tests/test_memory_edit_s4m.py` **93 项**。
- **阶段 B（UI，`396c180`）**：
  - `host/ui/memory.py`：详情区「编辑 / 删除 / 置顶」；顶部「新增记忆… / 导出… / 导入… / 查看审计」；`MemoryEditDialog`（kind/scope/content/importance/pinned + 校验提示，编辑时 scope 不可改）；删除与覆盖导入**二次确认**；导出/导入走可注入 QFileDialog 包装（offscreen 可测）；写后自动刷新列表/详情/注入预览；写操作全部经 `write_requested` → UiBridge `_submit_coro` → `UiIntegration.memory_write` → `librarian.memory_write_dispatch`（**Qt 线程不碰 DB**）；审计 tail 经 `memory_audit` 只读返回。
  - `host/ui/app.py`：仅新增 v2 薄包装 + inbox 事件（`memory_write`/`memory_audit`）+ 信号接线，**未动 S4 的聊天窗关闭钩子/其它逻辑**。
  - **关系/心情/会话只读**（v2 只改记忆条目，design §5.2）；写入后**下一轮对话生效**（注入预览可见）。
- **验证**：memory UI **203 项**（原 138 + v2 65）、memory edit 93、ui_s6 85、integrate_quit 6、brain 全绿；真实 DB/config 未碰（临时库）。
- **真机验收（重启后）**：记忆库窗 → 新增/编辑/删除/置顶/导出/导入/查看审计；删改后列表与注入预览刷新；聊一轮看新记忆是否注入；关系卡/心情/会话不受影响。
- **可选 v2.1（未做，待用户排期）**：撤销上一次操作（审计 jsonl before/after 可反向执行）、多选批量删除、备份轮转清理（当前备份文件累积，Q8=最近 10 份/7 天未实现）、聊天窗「记忆库…」按钮（Q13 遗留）。
- 双端 S8：模型下发方案已定稿（`c089afb`），**待用户确认 U10–U13**（整角色包 ~23.4MiB/次、A2 地址方案、卸载官方 APK 清数据、工具与产物交付）。


---

## §62 2026-11-24 21:08 双端产品项全部拍板 + 实施环境答复

- 用户拍板（回答 task-27 §8 的 4+2 项）：
  - **U11 = A2**：「APK 读 `Android/data/com.bandori.pet/files/model_source.txt` 首行、缺失回退官方 ModelScope」；Lead 在回复中会补 A2 vs A1 的详细差异说明（A1=写死 PC IP，需固定 IP、IP 变要重打包；A2=外置文件，换 IP/换模型都不用重打包，符合「留口子」）。
  - **U10 = 接受整角色包**（patched 全角色 `.zst` ~23.4MiB/次；官方同包 28.5MiB；解决单服装包无法换装的问题）。
  - **U12 = 卸载官方 APK 可接受**（签名不同不能覆盖；会清空手机本机模式聊天/壁纸/配对凭据）。
  - **U5 = 更新方式手动可接受**（PC 重建 + 手机「更新模型」；无自动版本检测）。
  - **实施环境**：用户问「MuMu 模拟器如何 / 还是 root / adb？我可以根据需要配置」。Lead 建议：**不需要 root**（adb 足够安装重签 APK、`adb push` 写 `model_source.txt`）；**MuMu 等 Android 模拟器只建议做快速冒烟/协议联调**（x86/arm 转译 + Live2D GPU 兼容性不确定；且要能访问 PC 局域网 IP），**最终验收用真机 SER-AN00 / Android 16**；开发机需装 **JDK17 + apktool + Android build-tools(zipalign/apksigner) + adb** 才能产出重签 APK（待用户确认由我们装 or 给脚本自打）。
- 待用户下一步：确认工具安装方式（我们装 / 脚本自打）、准备手机开发者选项+USB 调试。
- 该拍板使 S8 全部产品决策闭环；P1 已开工完成（§63），P1.6 进行中。

## §63 2026-11-24 21:08 S8 P1 协议骨架入库（`e00a150`，M6.1）+ KWS ACL 债处理 + tts 回归修复

### S8 P1 协议骨架（M6.1 完成）
- 新增 `host/companion/{__init__,protocol,security,audio,mdns,server,service}.py`：WS 信封/方法表/事件表/错误码/`v=1` 严格校验；自签 EC P-256/pinSha256(TOFU)/credential/bootstrap token/限速/revoke；mDNS 尽力广告（fake 自证）；**BPAT 26 字节头**编帧（``/16B streamId/`>I seq=chunkSequence*100000+i`）；aiohttp WSS+TLS（端口默认 38474）；服务生命周期/单实例/状态观测。
- `shared/config.py` 新增 `companion` 组（**默认 `enabled=False` = 零监听/零暴露**；bind/port/device_name/mdns/pairing_ttl/max_devices=1/identity_dir/tts_routing=origin/prebuffer_s/state_poll_ms/state_max_messages/model_source_url）。
- `requirements.txt` +4 依赖（aiohttp/cryptography/zeroconf/qrcode；已装入 venv：aiohttp 3.14.5 / cryptography 50.0.2 / zeroconf 0.154.0 / qrcode 8.2 / zstandard 0.25.0）。
- 测试（首脑独立复跑）：`test_companion_audio` **10 项**、`test_companion_security` **9 项**、`test_companion_protocol` **9 项全 PASS**；覆盖配对一次性 token→credential 重连、v=2 拒绝、Origin 403、revoke 4003、限速、端口占用、BPAT 头/seq/顺序、QR PNG、mDNS fake；随机高位端口+临时目录、不碰用户实例/真实 DB/config。
- 回滚点：删 `host/companion/`+3 测试+requirements 4 行+config companion 组（运行期默认关）。
- 未做（按计划）：与 host.integrate 启停接线/真实 ChatSurface/TTS tap/`local_playback=silent`/`action.play` 广播/设置窗配对页（P2）；mDNS 真实网络未实测（P2/真机兜底走二维码）。
- **下一步**：s8-dual 已开始 **P1.6 模型仓库（task-30）**（`host/modelrepo/` 构建整角色 `.zst` + index + 静态 HTTP :38476 + 测试）。

### KWS 唤醒词 ACL 环境债处理（s3a task-28 进行中）
- skill（`diagnose-windows-sandbox-acl`）在 full-access 会话复跑：`VERDICT=NOT_THIS_CLASS`、`FIXED=0`（无 package ACE、WRITE_DAC/WRITE_OWNER 都有 → 脚本按设计不改 target；与 11-19 复发原因一致）。
- 按 fallback 执行「从完好归档重解压到原路径」：坏目录 → `D:\mashiro dsh\.acl-recovery\broken-kws-20261124-210500`；`resources/asr/_kws-restore/<name>` → 原路径；校验 18 条目（test_wavs + 17 文件：全部 onnx/keywords/configuration/tokens）、`tokens.txt` 可读（`<blk> 0`/`<sos/eos> 1`）。**等 s3a 受限会话复验**：tests 目标 36/36（KWS skip 消失）、selfcheck report 全 PASS、唤醒词加载/注入启动。
- **回归修复 `ad074a6`**：`test_tts_recovery` 的 `'Integration' object has no attribute '_listen_pauses'`（task-24 引入的兼容回归）→ `_pause_listen/_resume_listen` 改惰性初始化 + getattr 防御；tts_recovery **9/9 恢复**，`m0_smoke` ALL PASS（full-access），integrate_quit/session_catchup 全绿。


---

## §64 2026-11-24 21:12 KWS 唤醒词 ACL 债根治（task-28，s3a）+ asr-status 更新

- **根因（s3a 诊断）**：`resources/asr/sherpa-onnx-kws-.../` 的 DACL 仅 `S-1-3-4(OWNER RIGHTS)`/`S-1-5-18(SYSTEM)`/`S-1-5-32-544(Admins)` 三条显式 ACE，**无继承、无 Authenticated Users 数据访问 ACE**；`diagnose-windows-sandbox-acl` skill 两次 `NOT_THIS_CLASS`（它只修祖先缺 WRITE_DAC/WRITE_OWNER 与 AppContainer 包 ACE），11-19 给祖先补权无法穿透无继承 target → 复发原因；文件本身完好（32.6MB tar 完整）。
- **修复（Lead 在 danger-full-access 执行 s3a 预置的两步）**：① skill 命令（`FIXED=0 GRANTED=0`，report 留档 `.acl-recovery/acl-report-*.jsonl`）；② 从官方归档**重解压到原路径**（旧坏目录移出留档 `.acl-recovery/broken-kws-20261124-210500`，35.6MB 已清理；新目录 18 条目、tokens 227、继承父目录标准 ACL）。
- **受限侧复验（s3a 原样 + Lead 复核）**：`tests/test_voice_asr_s3a.py` → **36/36 PASS（KWS 真跑、skip=0、无 ERROR）**；`selfcheck_s3a.py report` → **ALL PASS（8 PASS / 0 FAIL）**；唤醒词链路（WAV 注入，非真麦）：`KeywordSpotter load 0.55s ready=True`、`ListenService(wake=True) 启动 1.88s`、`WakeEvent[小真白]→SpeechStart→SpeechEnd→FinalTranscript`、说完→出字 828ms。
- **回归**：tts_recovery 9（`ad074a6` 生效）、integrate_quit 6；m0_smoke 受限会话 named-pipe EPERM 属已知环境债（full-access ALL PASS）。
- **文档**：`docs/asr-status.md` 中「KWS ACL 坏/唤醒词不可测/35.6 基线」等过时条目已更新为「已修复」，并追加修复记录；**唤醒词路径现已可测**——默认仍 `asr.wake_word_enabled=false`（用户测试态），要测时改 `true` 重启 `run-voice.cmd`，日志见 `KWS 已就绪`/`[听] 唤醒词命中`。
- 待用户拍板：是否把默认切回 `wake_word_enabled=true`（或继续无唤醒词测试态）。


---

## §65 2026-11-24 21:12 S8 P1.6 PC 模型仓库入库（`91a9067`，M6.4 PC 侧完成）

- 交付 `host/modelrepo/{archive,builder,server,service,__main__,__init__}.py` + `tests/test_modelrepo.py`（6 项全绿，首脑独立复跑）。
- **构建**：`cd app; python -m host.modelrepo build --character mashiro`；输入 = `dig/models/mashiro`（原版完整树，不改原包）+ `resources/models_patched/mashiro`（overlay，只取**内容确实不同**的文件，junction 跳过）；输出 `_data/companion/models/`（gitignored）。
- **产物实测**：`mashiro.zst`（稳定别名供 APK 路径 `/models/mashiro.zst`）+ `mashiro/mashiro-521972ccde44.zst`（版本化）+ `index.json`；**24,564,691B / 23.43MiB / 2765 成员 / sha256=521972ccde44… / format=bandori-zst-v1**；`patchFiles=["casual_winter-2023/data/motions/idle01.mtn"]`（诚实 1 个）；构建 ≈1.4s、可复现（同输入同 sha）。
- **index.json**：schema/generatedAt/packages[{characterId,version,sha256,size,uncompressedSize,members,format,builtAt,file,source{baseTree,overlay},patchFiles}]；`verify` 回读首成员 `.bandori_zst_index.json`、成员 2765=indexMembers、sha/size 一致 → ok=true。
- **服务**：独立静态 HTTP :38476（`/models/<c>.zst`、`/models/index.json`、`/health`），404/目录穿越防护；真实产物 in-process 自证 health/index/model 200、下载 sha 一致、404→404；CLI `build|verify|index|serve --port`。
- **设计边界**：零耦合（不 import companion/总线/pet，不改 config/DB）；静态服务无鉴权（局域网模型包无隐私，用户已确认）；APK 无哈希/版本校验 → 用 index.sha256 + PC 日志 + verify 观测；回滚=删目录即净。
- **里程碑进度**：S8 M6.1（协议骨架）✅、**M6.4 PC 侧（模型仓库）✅**；**M6.4 手机侧（APK 重打包 + A2 外置配置 + 真机下载）待工具与用户排期**；**P2 后端核心（M6.2）已派 s8-dual：task-31 = ChatSurface + Integration 钩子 + TTS 旁路（local_playback=silent）+ `action.play` 下发 + DB 只读 API + 自证**（不做手机/APK/设置页 UI）。
- 待用户：① APK 重打包工具（JDK17+apktool+Android build-tools+adb）由**我们装**还是给脚本自打；② 唤醒词默认是否切回 `wake_word_enabled=true`。


---

## §66 2026-11-24 21:15 用户决策：工具我们装（进行中）+ 继续无唤醒词

### ① APK 构建工具：我们装（后台进行中）
- 用户批准「你们装」→ Lead 已在后台启动便携工具链安装（脚本 `app/.lead-tmp/install_tools.ps1`，日志 `.tools/install.log`）：
  - **JDK17**（Adoptium Temurin 17 便携 zip，`api.adoptium.net`）；
  - **Android commandline-tools**（sdkmanager）→ 安装 `platform-tools`（adb）+ **build-tools 35.0.0**（zipalign/apksigner）；
  - **apktool 2.11.1 jar**（`iBotPeaches/Apktool`）；
  - 全部解压到 **`D:\mashiro dsh\.tools\`**，不写注册表、不需管理员；生成 `tools-env.cmd`（JAVA_HOME/ANDROID_HOME/APKTOOL_JAR/PATH）。
- 校验项（装完贴）：`java -version`、`adb version`、`zipalign`/`apksigner` 存在、`apktool --version`。
- 后续：P1.6 已完成；P2（M6.2）完成后进入 **APK 重打包工作流**（A2 外置配置 + 重签名 + 真机安装 + 模型下载）。

### ② 唤醒词：继续不用（用户决策）
- 用户原话：「**只要我开麦就相当于说了唤醒词，所以没必要唤醒词**」→ `asr.wake_word_enabled` **保持 false**（当前测试态即最终态）；`always_listening=true` + VAD 直接切句听写 = 「开麦即听」，符合用户预期。
- KWS 组件与已修好的 ACL 保留在仓库（不删代码），但**不默认启用**，S3a 不再推进唤醒词命中率/误触发测试项；副作用=任何语音段直接触发回合（用户已知并接受）。
- `docs/asr-status.md` 中「唤醒词路径可测」保留为可选路径说明，默认配置不变。


---

## §67 2026-11-24 21:20 S8 P2 后端核心入库（`d29a290`，M6.2）+ bubble_sync 测试漂移修复

### S8 P2（M6.2 = PC 模拟手机端到端）已提交
- `host/companion/chat_surface.py`（新）：`ChatSurface`（state.get 映射/裁剪、history、`chat.send` → host 回合管线、流式 `generation.delta`/`state.changed`、BUSY/INVALID、**`action.play` 每回合去重**、TTS 仅 origin 推流）+ `IntegrationCompanionHandler`。
- `host/integrate.py`：+120 行**纯增量**钩子（`set_companion_surface`、回合各出口/流式/动作/打断/SpeakEnd 钩子、origin 静音判定；`surface=None` 时零行为变化）。
- `host/voice/service_speak.py`：最小 TTS 旁路（`TtsAudioChunk` + `set_audio_listener`，hybrid/sequence/play 三路径推 PCM；`set_local_playback("silent")` 走 null sink，口型/事件/时基照旧；**冻结的 `speak(req)` 签名不变**）。
- `host/memory/db.py`：仅追加 5 个只读查询（S4 会签点）。
- `tests/test_companion_p2.py`（4 用例，真 TLS/WSS + 真 surface/server + 临时 SQLite + Fake 回合管线）：配对→hello→state.get→history→chat.send 流式顺序→action.play 去重→tts.started/BPAT 26B→tts.finished→BUSY→chat.stop→tts.stopped；TTS tap PCM/sr/ch/seq 与 silent 还原实测。
- **回归全绿**：P2 4、tts_recovery 9、voice S3b 68（含冻结签名断言）、action_tags 21、integrate_quit 6、companion P1 10/9/9、modelrepo 6、contracts self_check OK。
- 未做（留 P3/设置页）：真实 `Integration.run()`+真 GSV 端到端、CompanionService 自动启停、设置页「手机互联」/配对页、`tts.replay`、`chat.select/retry/delete`（v1 返回 NOT_AVAILABLE）。
- 会签点：S4=db 只读 API；S3b=最小 tap/静音（签名未变、68+9 全绿）；integrate 钩子纯增量。回滚=删 `chat_surface.py`+`test_companion_p2.py`，其余按 diff 逆向。
- **里程碑进度**：M6.1 ✅、M6.2 ✅、M6.4 PC 侧 ✅；M6.3（真机联调）+ M6.4 手机侧（APK 重打包/A2/真机下载）待工具安装完成与用户手机。

### bubble_sync 测试漂移修复（同一提交）
- 3 个用例（voice 路径/重复 SpeakEnd/打断）断言「SpeakEnd 后 1 条 idle01」，但用户 11-23 把 `pet.action_tail_ms` 400→**1150ms**，且 idle 是在 TTS 事件循环里 `await asyncio.sleep(1.15s)` 后才发；测试只等 0.05s、事件循环超时 1.0s 会**取消**事件循环任务 → idle 永远没发。
- 修复：`_drive_turn` 事件循环等待 1.0→**3.0s**；3 个用例加 `_wait_for_idle()` 轮询 idle 落地（上限 3s）；`test_bubble_sync` **8/8 ALL PASS**。属测试等待与缺省参数漂移，非产品 bug。

### 工具安装（进行中）
- 后台安装 JDK17 + Android cmdline-tools/platform-tools/build-tools + apktool 到 `D:/mashiro dsh/.tools`（便携、无管理员）；JDK17 zip 下载较慢（21:12 起，21:20 已 ~74MB，预计还要十几分钟），完成后自动装 Android 组件并做版本校验。


---

## §68 2026-11-24 21:35 S5 情景感知：主动生成带「时段 + 当前在做什么」（ephemeral，仅此一处）

- **用户需求（原话）**：「这个调用 llm 时，可以把当前时间（早上？中午？下午？晚上？半夜？）＋正在运行的主要进程（游戏？vibe coding）发送给它，让她根据这些具体的东西来给出相应符合情景的回答，**注意不要存到记忆库**」；后续澄清「只有情景感知这部分这样做」（只要 S5 主动生成这一处）。
- **实现（`a40aecb`）**：
  - `host/senses/__init__.py`：新增 `scene_period(hour)`（5–11 早上 / 11–13 中午 / 13–18 下午 / 18–23 晚上 / 其余半夜）、`SCENE_STATE_TEXT`（gaming→正在玩游戏、coding→正在写代码、work→正在办公、media→看视频/听音频、browsing→浏览网页、chatting→聊天、idle/away 空闲）、`SensesService.scene_block()`：拼「时段：晚上（21:27）｜现在：正在写代码（连续活跃 54 分钟）｜近况：最近 20 分钟 写代码 54m / 浏览网页 1m」；**只给类别标签，不含 exe/窗口标题**；≤240 字；日志标明「ephemeral，不进 DB/记忆」。
  - `host/proactive/generator.py`：`build_messages/generate` 新增 `scene_block` 参数，prompt user 段新增 **【情境】**（≤220 字，计入 1200 预算，弹性可缩），并写明「【情境】只用于判断场景与语气，不要复述；不要提到具体程序/窗口/文件名」。
  - `host/integrate.py::_handle_proactive_cue`：**只有这里**在规则命中、拼这次 prompt 时调用 `self.senses.scene_block()` 并 `kwargs["scene_block"]`；`_last_proactive_meta` 记录 `scene_block_chars`。普通对话（`_run_turn`）**不注入**、`state_block` 的持久统计不变、**不写 DB/记忆库**。
- **验证**：`tests/test_senses_s5.py` **21/21**（新增 scene_period 边界、scene_block 内容/隐私/长度/空闲分支）；`tests/test_proactive_s5.py` **25/25**（新增 generator prompt 含【情境】且 ≤1200、host 级「scene 传给本次生成器、**不写记忆库**、scene 文本不进 messages」）；integrate_quit 6/9、tts_recovery 9、brain 回归全绿。
- **生效方式**：当前用户实例 20:12 旧代码 → 下次重启后主动生成即带情景；可观察日志 `[senses] scene_block chars=…` 与 `[proactive] 拼上下文（state_block=…，scene=…）`。
- **可进一步讨论（用户说再讨论）**：是否区分更细的「vibe coding 工具」（Cursor/Claude Code 等）与「游戏具体类型」——需要扩展 app_map/SCENE_STATE_TEXT；也可把场景写进规则 tone 选择。


---

## §69 2026-11-24 22:05 APK 工具链就绪 + 记忆注入 token 结论（回退 system 段）+ A2 重打包派单

### APK 构建工具链（全部就绪，已校验）
- `D:\mashiro dsh\.tools\jdk17`：Temurin JDK **17.0.21.1**（便携 zip，无管理员）。
- `D:\mashiro dsh\.tools\apktool.jar`：**apktool 2.11.1**（`java -jar --version` 通过；此前 GitHub 直连下载损坏，用户开代理 `127.0.0.1:7890` 后 4s 完成）。
- `D:\AndroidSdk`：**platform-tools**（adb 1.0.41，含 `adb.exe`）、**build-tools 35.0.0**（`zipalign.exe`、`apksigner.bat` 0.9）；手工下载 build-tools 官方 zip（`build-tools_r35_windows.zip`，sdkmanager 因网络无法取仓库清单故走直链）。
- `D:\mashiro dsh\.tools\tools-env.cmd`：JAVA_HOME/ANDROID_HOME/APKTOOL_JAR/PATH + 代理注释。
- 原始 APK：`C:\Users\zhang\Downloads\Bandori Pet.apk.1`（11.3MB，com.bandori.pet 1.2.0/vc2）。

### A2 重打包已派 s8-dual（task-32）
- 目标：重签名 APK + 模型基地址改「读 `Android/data/com.bandori.pet/files/model_source.txt` 首行，无则回退官方 ModelScope URL」；其余功能不变。
- 流程：apktool 解包 → 定位 `smali*/x2/C.smali` 方法 `k` → 加 `readModelSource()`（FileInputStream 读首行，异常 null）+ URL 构造回退逻辑 → `apktool b` → `zipalign` → `apksigner`（新 keystore，别名 bandoripet）→ `apksigner verify` 自证；产物 `_data/companion/apk/`（gitignored），脚本 `tools/apk_a2_patch.py` + `model_source.txt` 模板 + progress-S8 五段式。无需真机；真机安装属 P3。
- 若 A2 smali 风险大：先用 A1（固定 PC URL）验证重签全链路再升级，progress 说明。

### 记忆注入 vs LLM 架构（用户关心，已复核）
- 用户原则：「LLM 架构优势在于省 token；只检查记忆注入会不会打架，要改也不要注入一堆上下文」。
- **结论：不打架**。记忆是**动态块**，只在「有记忆时」追加到**最后一条 user 消息末尾**（`【关于浅仓月，你记得的】`），不进 system、不破坏前缀缓存；无记忆时 0 token。人设/用户身份/用户视角在 system 固定段，天然权威。
- 「用户是月之森的学生」与 `resources/characters/仓田真白/A_仓田真白.md` 末尾「与浅仓月」节（月之森女子学园高二A组学生）**一致**，重复但不冲突；嫌重复可在记忆窗删该条（v2 可编辑），或后续做「抽取端与人设去重」的零注入优化。
- Lead 曾加 system【长期记忆说明】稳定段 → 按用户省 token 原则**已回退**（`5dcf2fd`）；正常对话注入结构/长度恢复原样，brain 测试全绿。


---

## §72 2026-11-24 23:28 S8 双端完整回退与清理

### 用户决定
- 「算了，双端适配停下，先切断与电脑的链接；问题很大，把影响到电脑端的先切断吧」→ 后续「回退双端，清理吧」。

### 已回退（git revert，历史可查）
- `e00a150` P1 协议骨架（`host/companion/**`、companion 配置组、requirements 4 依赖、3 个测试）
- `91a9067` P1.6 模型仓库（`host/modelrepo/**`、`tests/test_modelrepo.py`）
- `d29a290` P2 后端核心（`chat_surface.py`、Integration 钩子、TTS 旁路、db 只读 API、P2 测试；并恢复其内与双端无关的 `test_bubble_sync` 等待修复）
- `627c1be` task-32（`tools/apk_a2_patch.py`、`tests/test_apk_a2_patch.py`）
- `cfe2705`（A1 文档/mode 修复 + modelrepo catch-all）
- `878cf9b` task-34（Integration companion 启停、`tools/companion_pair.py`、security 私有 IP、P3 测试）
- `eba0f52` task-33（`tools/apk_p3_install.py`、27 项测试、P3 checklist）
- `baa4f61` task-36 之前已由 `61346d6` 回退（手机表情同步钩子）
- 删除文档：`docs/design-dual-end.md`、`design-dual-end-draft.md`、`s8-model-delivery.md`、`dual-end-questions.md`、`progress-S8.md`、`directive-S8.md`、`p3-apk-device-checklist.md`（已归档）

### 归档位置（恢复双端时用）
- `D:\mashiro dsh\_archive\s8-dual-20261124-2326\`
  - `docs\`：S8 全部文档 + `ask-lead1.md`/`review-S1.md` 副本
  - `_data-companion\`：`_data/companion` 全量（keystore.jks、A1/A2 APK、模型仓库、identity 等）
  - 规模：30441 文件 / 538.6 MB

### 运行时状态
- companion 已完全移除（config.json 与 DEFAULTS 均无 companion 键）；端口仅 **38480**（host↔pet），**38474/38476 关闭**。
- venv 里 aiohttp/cryptography/zeroconf/qrcode 包仍安装（无代码引用、无行为影响；要卸载可再执行）。
- 手机端：A1 重签名 APK 仍在手机上（本机模式可用），本地 APK/keystore 已归档。

### PC 回归（回退后）
- `integrate_quit 6`、`tts_recovery 9`、`brain`、`action_tags 21`、`session_catchup`、`bubble_sync 8` 全绿。
- 用户实例已重启（run.cmd --ui --spawn-pet --voice，PID 21028），PC 端保持干净。

### 保留/未动
- **PC 端单眼问题**（task-35，s2 继续排查修复）——与双端无关，属 pet 渲染/眨眼层；其 WIP（`pet/act.py`、`pet/selfcheck.py`、`tests/test_act_s2.py`）未提交，继续。
- S5 情景感知、记忆库 v2、KWS ACL 修复、S4 会话补抽等 11-24 成果均不受影响（与 S8 无耦合）。
- 恢复步骤（若未来重启）：从归档取回 docs/_data → `git revert` 回退这些 revert commit（或 cherry-pick 原提交）→ 重装/确认依赖 → 按归档文档执行。


---

## §73 2026-11-24 23:36 PC 「单眼」排查 + 防御性修复/诊断（task-35，`ae3005d`）

### 排查结论（根因未定位，如实）
- **模型数据**：33 个 `.mtn` 逐帧解析 L/R 最大差 0.03（smile03 末帧 0.91/0.89，中段双眼同闭笑）；11 个 `.exp.json` 全对称 → 无单眼/wink。
- **引擎渲染**：真渲染器离屏逐帧采样（33 动作 + 代表动作 5s + 全部表情 + hold 锁脸段）：`|EYE_L-R|` 最大 0.02，>0.3 帧数=0。
- **代码**：全仓仅 `pet/act.py` 写 EYE，每 tick L/R 同值；引擎 `l2d_eye_blink` 双眼同值；无单眼写路径。
- **日志/现场**：23:12 轮 `smile03` 起播 → idle01 排队，该轮 hold≈0ms，异常更可能在动作播放中；pet console 0 字节无现场。
- 用户手机端同模型正常，佐证模型数据无问题。→ 离屏无法复现持续单眼。

### 已落地（`ae3005d`）
1. **hold 双眼对称硬断言**：末帧 `|L-R|>0.15` → 双眼取较大值并写回快照（EYE_SMILE 同），每 tick 同值写回、交接起点也对称；INFO 日志 + `hold_eye_symmetry_fixes` 计数（PC 写入层从此不可能产生持续单眼）。
2. **低频现场诊断**：每 500ms 采样 2 个 live 参数（仅动作/表情/hold 期间；idle 自动停）；`|EYE_L-R|>0.3` 连续 ≥2 次 → `[pet.act] 单眼告警`（带 motion/holding/expression/hold_blink_phase）。
3. `--face-probe` A′ 增加**双眼对称判定**（去掉渡帧、中位差 ≤0.05，抗瞬时采样偏差）。
4. 新增 2 测试：`test_hold_eyes_symmetric`、`test_eye_asymmetry_diagnostic_warns`。

### 自证
- `--face-probe` 连跑 4 次全 PASS（配对样本 80，max 0.069/中位差 0.000；面部锁/呼吸/hold/双眼对称 PASS）；
- 9 个 S2 测试 + `--act` + `--click-probe` 全绿（log `_data/logs/task35-proof-232919.log`）；
- 宿主已重启（PID 37256，仅监听 38480），修复与诊断生效。

### 副发现/下一步
- 宿主重负载时曾采到**单帧** max=0.46 但中位差=0（瞬时），若用户看到的是「闪一下」单眼，更可能是渲染帧瞬时而非参数持续不对称；告警诊断会记录。
- 根因待用户截图或重启后 `单眼告警` 日志：有告警=pet 参数层可精确位；无告警=渲染层，下一步加 framebuffer 双眼像素检测。
- 未改模型/动作词表；与双端无关（S8 已回退）。


---

## §75 2026-11-27 11:31 换装稳定性修复入库（task-38+39，`391b1cb`）

### 根因与修复
1. **junction 换装崩溃（P0）**：`_safe_model_file_path` 只按 `resolve()` 真实路径比白名单；`models_patched/*` 多数是 junction（真实目标在 `dig/models`）→ 被拒 → pet 崩溃。修：`pet_compat.model_roots_raw()` + **双条件放行**（resolve 白名单 **或** abspath 词法在词法模型根内）；`C:/Windows`/`..` 越权仍拒绝；路径校验移到**卸载旧模型之前**（坏路径失败不丢当前模型）。
2. **换装失败不崩（P0）**：真机 10:41 卡死诱因 = `_load_model_internal` 吞异常 + `load_model` 空等 30s → 用户 Ctrl+C。修：`_last_model_load_error` + 错误**立即返回**（30s→0ms）；bridge 回滚旧模型 + 非致命 `pet.error`；main 全 catch + 气泡「换装失败，已保留当前服装」，进程存活。
3. **首切新模型花屏/draw 错误（P0）**：安全模型交换（停渲染定时器 → dispose → 强制 Lua GC → load → 等过渡帧）+ **8s 自愈抑制窗口**（不刷 draw failed/不熔断，内部计数 `_suppressed_draw_failures` 可查）+ 换装到 fit 完成期间**画面遮罩 opacity=0**（气泡「正在换装：xxx」）+ **fit 期间换装请求排队**（避免双重 fit 交叉）。
4. **常态置顶（用户要求）**：ctor 读 `config pet.always_on_top`；Qt `WindowStaysOnTopHint` + Win32 `SetWindowPos(HWND_TOPMOST)` 双保险；创建/resize/换装/fit 后保持；右键菜单「窗口置顶」checkable，切换写回 config；重启沿用。

### 自证（原样）
- 多模型轮换真离屏 A→B→A→C→D：切换 94–125ms，**可见 `Live2D draw failed` = 0**（内部抑制 1 次，已披露）；越权路径 0ms 拒绝且模型存活 → ALL PASS
- 临时 junction load 成功 172ms、draw failed=0；A→B→A→B draw failed=0
- `dream_festival_4_ur`：`--report`（34 动作/15 组/idle01）PASS、`--act` PASS、`--click-probe` PASS、`--face-probe` PASS
- 置顶单测：创建带 flag / resize 后仍置顶 / 菜单切换 / config 写回 / 写失败不抛 全 PASS
- **最终全量**：10 个 S2 测试全部 ALL PASS + `m0_smoke --no-gui ALL PASS`（`test_render_s2` 改为不依赖用户运行期改写的 `config.active_costume`）

### 变更文件（10 个，+754/−61）
`pet/main.py`、`pet/window.py`、`pet/render/{live2d.py,live2d_widget_base.py,live2d_lua_adapter_base.py,pet_compat.py}`、`tests/{test_costume_s2.py,test_menu_s2.py,test_render_s2.py}`、`docs/progress-S2.md`

### 风险/未做
1. 引擎内部 `pivot/interpolate` 偶发错误是**抑制+隐藏**而非根除（实测 1 次/4 次切换，自愈）；若用户真机仍花屏，需再深挖 `third_party/live2d-v2-lua` 引擎状态清理（风险较大）。
2. 首次切新服装仍要并集 fit ≈7.5s（期间画面隐藏 + 气泡提示），之后缓存秒级。
3. 未 patched 包（如 `live_event_242_ur`）离屏 `--face-probe` 偶发 FAIL（hold 采样双眼不对称/样本 0，重跑 PASS）；patched 包稳定 PASS——疑与 patch 数据/负载有关，非本轮改动引入，待真机观察（可能关联 task-35 单眼）。
4. 置顶为真机待验项（未弹窗自证）。

### 应用重启 & 用户验收步骤
- 已重启：`run-20261127-113037.log`，当前 `live_event_242_ur` 加载正常、console 无 draw failed、38480/TTS 9880 正常。
- 验收：① 右键→服装→切以前会崩的 junction 服装：pet 不退出；② 首次切新服装：气泡「正在换装」→ 隐藏数秒（首次 fit）→ 正常模型 + idle01 + smile01，console 无 draw failed/无花屏；③ 再切回秒级；④ 坏目录：气泡「换装失败，已保留当前服装」不崩；⑤ 菜单「窗口置顶」默认勾选、切换后重启记住；⑥ 重启后服装选择也记住。


---

## §76 2026-11-27 12:45 换装后模型变小修复入库（task-40，`192e2c2`）

### 根因（两层）
1. **host**：换装后 pet 发 `pet.ready`，host 回放 `pet.view(scale=...)` 时用的是 **host 进程启动时的 config 内存快照**（用户运行期 Ctrl+滚轮改的缩放没进 host 内存）→ 旧 scale 覆盖 pet → 画布回 400×500、模型变小。
2. **pet**：换装重裁窗后没有恢复「换装前用户缩放」；真机上 `window.scale` 属性没变但实际画布已被旧 view 改小。

### 修复
- **pet 侧（首选）**：`_switch_costume` 记录 `scale_before`；`PetWindow.scale_user_epoch`（用户滚轮/菜单重置自增）；fit 收尾**恢复画面前**调 `_restore_scale_after_costume()`——scale 或实际画布与换装前不一致 → `apply_scale(force=True)` 恢复并持久化 `pet.scale`；若用户换装期间自己改过缩放（epoch 变化）→ **以用户为准**不覆盖。
- **host 侧（第二层）**：`Integration._fresh_pet_scale()`——PET_READY 回放 `pet.view` 前**从磁盘重读** `pet.scale`，读失败才回退内存快照。

### 自证（原样）
- 真窗口离屏 probe：scale 2.5 → 模拟 host 旧 `view(scale=1.0)` 把画布改小 → 恢复后 scale=2.5/画布 1000×1250/持久化 [2.5]；用户中途改 epoch → 不覆盖 → ALL PASS（12 项）
- 端到端：真实 `_switch_costume` + 真实 PetWindow/渲染器/fit，换装期间模拟 host 回放旧 `pet.view(1.0)` → 换装后服装正确、scale 仍 2.5、画布 1000×1250、`pet.scale` 持久化、ready 重发 → ALL PASS（14 项）
- 最终全量：10 个 S2 测试全 PASS + `m0_smoke ALL PASS` + `contracts v3 self_check: OK`

### 变更（4 文件 +342/−4）
`pet/main.py`、`pet/window.py`、`host/integrate.py`、`tests/test_costume_s2.py` + `docs/progress-S2.md`

### 应用重启 & 用户验收
- 已重启：`run-20261127-124517.log`，`active_costume=live_event_242_ur`、`pet.scale=2.2724`、置顶 True；38480/TTS 9880 正常。
- 验收：① Ctrl+滚轮调大（如 2.5×）→ 右键换装任意服装 → 换装完成后大小不变；② 连续切 3 个服装都保持；③ 换装期间自己滚轮改缩放 → 以最后操作为准；④ 完全退出重开 → 缩放与服装沿用；⑤ 回归：换装不崩/无花屏/置顶正常。
- 风险：恢复缩放会多一次 `apply_scale(force=True)`（走 `_base_fit` 缓存、几百 ms、画面遮罩内，可接受）；未真机验证（等用户）。


---

## §77 2026-11-27 14:03 换模后「一闪一闪」修复入库（task-41，`eb96b05`）

### 根因（日志实锤）
旧「固定 8s 抑制窗口」从**加载完成**起算，而首次 fit 并集扫描就花了 **8.2s**（13:20:52.4→13:21:00.6），窗口在恢复显示前已过期；遮罩又只按「fit 完成」解除、没等绘制稳定 → 恢复后引擎残留 `pivot_manager/ut_interpolate` 失败帧直接可见 = 闪烁。

### 修复
1. **连续成功帧门闩**（`pet/render/live2d_widget_base.py`）：`begin_model_transition()` 新模型加载即开启——draw failed 只计数+抑制（遮罩下不可见），直到**连续成功绘制 18 帧（≈0.3s）**才解锁；任何失败帧清零重计；抑制有**硬上限 30s**，超限恢复常规日志/熔断（绝不永久吞错），并输出摘要+计数（`_suppressed_draw_failures`/`draw_transition_stats()`）。
2. **恢复显示门闩 + 超限回滚**（`pet/main.py`）：`_wait_display_stable(frames=18, timeout=15s)` 在遮罩下 pump 帧等稳定；抽出 `_finish_costume_refit()`——fit 后先等稳定 → 稳定才恢复缩放/解除遮罩/气泡；**15s 不稳定 → 回滚旧服装**（`_rollback_costume` + 气泡「换装后画面异常，已回滚到：xxx」，深度上限 1 防递归）；无旧服装可回滚时只告警、进程存活。
3. **更彻底清 Lua 状态**：换模 dispose 旧模型后连续两次 full Lua GC（`Renderer:dispose_model → clear_streams → gccollect`）再建新模型。
4. 去掉旧固定 8s 抑制窗口（由门闩管理）。

### 自证（原样）
- 真模型离屏多模型连续切换（`live_event_326_r`→`242_ur`→`dream_festival_5_ur`→`326_r`，模拟 host 旧 `pet.view` + fit 隐藏阶段）：每次 `load≈141/110/109ms`、门闩 `stable=True, consecutive_successes≈50`；**恢复后 2s 内 draw failed=0、失败帧=0**；全程可见 draw failed=0 → ALL PASS
- 端到端（真实 `_switch_costume` + 真实窗口/fit + 模拟 host 旧 view）：门闩 stable、服装正确、缩放保持 2.5/画布 1000×1250、恢复后 2s 零失败 → ALL PASS
- 新增 3 组单测：抑制上限策略、门闩等待/超时/无控件兼容、`_finish_costume_refit`（稳定不回滚；不稳定回滚旧服装；无旧服装不崩）
- 最终全量：10 个 S2 测试 ALL PASS + `m0_smoke ALL PASS`

### 变更（4 文件 +471/−49）
`pet/main.py`、`pet/render/live2d.py`、`pet/render/live2d_widget_base.py`、`tests/test_costume_s2.py` + `docs/progress-S2.md`

### 应用重启 & 用户验收
- 已重启：`run-20261127-132955.log`，`active_costume=live_event_326_r`、`pet.scale=1.9777`、置顶 True；38480/TTS 9880 正常。
- 验收：① 连切此前会闪的服装（`live_event_326_r`/`live_event_242_ur`/`dream_festival_*`）→ 恢复显示后不再闪烁（换装期短暂隐藏，fit 后 ≤0.3s 稳定即显示）；② 连切 3–4 个正常、无 draw failed 日志；③ 缩放保持不回归；④ 若仍偶发闪烁发 console 日志继续深挖引擎。

### 风险/未做
- 引擎内部 `pivot_manager/ut_interpolate` 残留**未根除**（由稳定帧门闩+抑制上限+超限回滚兜住；若真机仍闪需深挖移植件 `model_context/interpolate` 生命周期，风险较大）。
- 首次切新服装 fit 仍 ~8s（隐藏+气泡提示，之后缓存秒级）。

### 待用户拍板（主动问候）
主动问候未触发属规则未满足，已向用户提供选项：① 加「启动/回座问候」；② 加「午间/下午问候窗口」；③ 放宽 water/sedentary 触发状态或时长。等用户选择后再派任务。


---

## §78 2026-11-28 13:07 会话收尾交接（给下一个会话）

### 当前状态
- **HEAD `e2111e3`，工作树干净**；应用在跑：host/pet（PID 2220/26032）、38480、TTS 9880；进程参数 `live_event_318_ur`，config `active_costume=dream_festival_5_ur`、`pet.scale=1.9777`、`always_on_top=True`。
- 下个会话先读：`docs/LIVE-STATE.json` + `docs/progress-lead.md` §72–§78 + `git log -10`；重点 §75/§76/§77。

### 本会话已完成（入库）
- 模型服装切换全链路（task-37→41）：59 套服装全部真实目录 + idle patch（idle01.mtn 5 曲线 + idle01.exp 5 条 Add0）、右键「服装」子菜单（文件夹名/打勾/持久化 config）、运行时换装（reload manifest/renderer/executor + 常态 smile01 + pet.ready 重同步词表）。
- 稳定性修复：junction 路径双校验、失败不崩（快速返回+回滚+气泡）、安全模型交换、换装 fit 期间遮罩、fit 期间换装排队、**常态化置顶**（菜单可切换+持久化）、**换装保持用户缩放**（pet 侧重应用 + host 读磁盘 scale）、**换装后闪烁门闩**（连续成功 18 帧才恢复显示 + 30s 抑制上限 + 15s 超限回滚旧服装 + dispose 后两次 full Lua GC）。
- S8 双端已完整回退归档：`D:\mashiro dsh\_archive\s8-dual-20261124-2326`（538MB，含 keystore/APK/模型仓库/文档）。
- 记忆库 v2（增删改/置顶/导入导出/审计）、S5 情景感知、KWS 修复等均保留且未回退。

### 待办/待验收（下个会话）
1. **换装后仍偶发 `Live2D draw failed`**（`pivot_manager.lua:43/80`）：2026-11-28 13:03:58 切到 `dream_festival_5_ur` 后仍出现 2 条（门闩已兜底，但引擎 `third_party/live2d-v2-lua` 的 `model_context/interpolate` 残留未根除）；若用户仍见闪烁，继续深挖该移植件生命周期（风险较大）。
2. **主动问候**：当前规则下 13 点不触发（morning 08–10 已过；water/sedentary 需连续 coding/work/gaming 45/90min；conversation_active 180s 静默；无启动问候规则）。已向用户提供选项：①加「启动/回座问候」②加「午间/下午问候窗口」③放宽 water/sedentary 触发——用户「先不急」，待拍板。
3. 记忆库 v2 真机验收（增删改/置顶/导入导出/审计）仍待用户。
4. ASR A/B/C 对比 + S5 情景感知 30–60min 观察仍待用户。
5. 首次切新服装 fit≈8s（隐藏+气泡提示，之后缓存秒级）；未 patched 包离屏 `--face-probe` 偶发 flake（patched 包稳定）。

### 常用命令
- 启动：`cd D:\mashiro dsh\app && run.cmd --ui --spawn-pet --voice`（TTS 单独：`start-tts.cmd`，9880）
- 测试：`.venv\Scripts\python.exe tests/test_costume_s2.py`、`tests/m0_smoke.py --no-gui`、`pet/selfcheck.py --report/--act/--face-probe/--click-probe`
- 模型目录：`resources/models_patched/mashiro/<costume>`（59 套，全部真实目录+patched idle）；改模型包前勿动其他服装。

---

## §79 2026-11-28 14:00 本轮收束：8 分支并行交付 + 真机重启验证（task-42→50）

### 会话/状态
- 起点 HEAD `38616f3`；本轮终 HEAD `e336879`（工作树仅余 Lead 文档改动）；**10 个 commit**：`9e313d0`(42)、`c720a8e`(43)、`ef49ef6`(44)、`f837be8`(45)、`612340b`(45b)、`54e5cdb`(46)、`d3ce326`(47)、`fcd6885`(48)、`bb92fab`(49)、`e336879`(50)。
- 用户拍板：主动问候**只加启动/回座**（午间窗口、放宽 water/sedentary 暂不改）；应用保持现实例观察→**但真机报告「一闪一闪」后用户授权立即重启**；本机 `_data/fit_cache.json` 已预生成 59 套。
- 执行方式：按历史分支拆 8 个专精 Agent Team teammate（engine-deep/fit-perf/greeting-rules/verifier/s3a-asr/s4-memory/s6-ui/s5-senses；S3b/S7 由 verifier 接 task-9），Lead 逐分支复核+提交；teammate 全程不 commit、不重启用户实例。

### 交付（按分支）
1. **S2 引擎（task-50，`e336879`，engine-deep）——「换装后一闪一闪」根因修复**
   - 根因证据链：跨模型固定出现的错误栈（`pivot_manager.lua:43/80/48`、`ut_interpolate.lua:237`、`clipping_manager`、`math.floor` 变 table…）说明是 **LuaJIT state 跨模型残留 + 内存/GC 层面类型被踩**，不是某套模型数据错（4 套服装坏表=0、结构一致）。已实锤静态残留：`IDrawData.totalMinOrder/MaxOrder` 只增不减（318:300→dream4:290 切回仍 290）、`Id.instances` 只增、PlatformManager 旧资源流、**换装从不重建 LuaJIT state**。
   - 另一实锤：换装后 `get_param` 用旧 renderer 缓存 → **hold 面部锁静默失效**（旧实例日志 `hold 面部锁跳过`，新实例 0 条）。
   - 项目自伤数据：patch 的 `idle01.mtn` 里 `$fps/$fadein/$fadeout` 指令被引擎 motion parser 误当参数曲线 → 每次 StartMotion 追加 **49 个幽灵参数**。
   - 修复：换模时**重建整个 LuaJIT state**（dispose→`_live2d.dispose()`→gc→惰性重建，实测换装 +190–200ms，在遮罩内）；`paintGL` 单帧 draw 失败**同帧清屏重试一次**（失败仍计数/日志/熔断，不吞错）；`IDrawData.resetDrawOrders()` 每次载入 moc 复位；motion parser 跳过 `$` 指令行；`get_param` 的 reader 按 Lua state 重绑、renderer 表现取。
   - 自证：`tests/test_engine_lifecycle.py` 42 项 + `test_engine_switch_gl.py` 真 GL 端到端 ALL PASS；故障注入 3min/7 次单帧错误 → 同帧重试 7/7、可见 draw failed=0；S2 10/10、m0 ALL PASS、selfcheck PASS。
   - **真机新实例（13:55 启动）：连切 6 套服装 → 每次 `换装：已重建 Lua 引擎状态` 6/6、`draw failed` 0 条、无 rendering suspended、无 traceback；hold 面部锁正常；缩放 2.2724 保持**。
2. **S2 fit 性能（task-49，`bb92fab`，fit-perf）**：profile 证明 8.2s 中 ~7s(85%) 是「14 代表动作 ×0.5s 墙钟等待」。方案：缓存 key 升级为 `model_path|WxH|模型内容指纹`（相对路径+size+mtime sha1，4.2ms/次），失配自动重扫、旧条目兼容迁移、原子写；预生成 59/59 套。**首切 8.5s→425–476ms（17.9×）、单 fit 8.2s→13ms**；与旧并集算法 15 套 bbox 逐边 diff=0；S2 10/10；顺带修 2 个 S2 测试的沙箱 tempfile 环境债。
3. **S5 问候（task-42，`9e313d0`）**：rules.json 新增 startup/return（原 5 条字节级不动）+ kind 事件状态机 + 专用 fallback + config 默认值；25/25 新测试。**真机新实例 13:55:53 启动问候已触发**：「我就在旁边坐一会儿，你按自己的节奏来就好。」（action=smile，带语音/气泡）。
4. **回归与验收物料**：基线（task-43：33 项 PASS30/环境债3/**真回归0**）+ `tools/run_all_tests.py`；S6 UI 清单+71 项断言（task-44）；记忆库 v2 清单+70 项（task-45）并修 R1/R3 文案误导（task-45b）；S3b/S7 听感清单+36 项+TTS 实测（task-47）；S3a ASR A/B/C（task-48）；S5 观察工具+量化（task-46）。

### 关键结论（给用户/后续）
- **ASR**：A SenseVoice CPU 保持默认（均值 1502ms，e2e 说完→出字 1313–1406ms）；B Vulkan 慢 2.98×、C faster-whisper 仅 fallback；KWS ACL 本轮未复发。
- **S5/主动问候**：water/sedentary 10 天实测仅开口 2 次，13 点不触发根因=无午间规则+实例启动后 active_min 从 0 计（water 最早 +45min）；**不建议放宽阈值**，事件型问候（startup/return）已生效。注意 startup 先开口会占全局冷却（coding/work ×2=60min），首次 water 顺延到 ~60min。
- **已知限制**：① 引擎单帧错误离屏无法自然复现，现靠「重建 state+同帧重试」兜底；若真机仍频繁成串，下一步「连续 3 帧失败→自动重建 state+重载模型」；② fit 缓存是 gitignored 本机数据（`_data/fit_cache.json`），换机/清 `_data` 后首切回退 ~8s，预热：`tests/test_costume_fit_cache.py --build-cache`；③ 设置窗缩放/置顶/语音持久化仍属批次 B 未实现（真实持久化在滚轮/右键菜单路径）；④ 聊天窗「记忆库…」按钮历史回滚仍缺，入口仅托盘/右键；⑤ m0_smoke 原版在沙箱禁命名管道，verifier 用等价方式取证（完整权限会话可补跑）。

### 真机重启 & 验收（已做/待做）
- 已重启（用户授权）：旧实例 2220/26032 结束，新实例 13:55:00 起（当前由 Lead 后台任务托管；若退出可双击 `app\run.cmd`）。日志：`_data/logs/run-20261128-135500.log` / `console-20261128-135500.log`。
- 待用户验收：✅ **① 连切服装后「一闪一闪」已消除、② 切服装速度很快（缓存命中）——用户 2026-11-28 14:03 真机确认「都没有问题」**；待做：③ 启动问候/回座问候观察；④ 记忆库 v2 全流程（docs/acceptance-memory-v2.md）；⑤ 真麦 ASR（docs/acceptance-asr.md §4）；⑥ S5 挂机 30–60min（docs/acceptance-s5.md）；⑦ 听感 12 项（docs/acceptance-voice.md）；⑧ UI 清单（docs/acceptance-ui.md）。
- 待办：**最终全量复跑已完成（verifier，HEAD `e336879`）**：42 项 → PASS 41 / FAIL 1（唯一失败=`m0_smoke` 沙箱命名管道环境债，非回归）/ **真回归 0**，总耗时 114.4s；新增分支测试 9 个全部 PASS（engine_lifecycle/engine_switch_gl/fit_cache/asr_ab/voice_accept/memory_accept/proactive_greeting/senses_watch/ui_accept），早期 2 项 tempfile 环境债同沙箱已 PASS。证据 `_data/logs/accept-final/` 与 `docs/acceptance-baseline.md` §7。`ask-lead1.md` 第四轮 + `replies-S1.md` 第十八轮已写好等旧首脑/S1 被叫起答复（引擎残留/原版清理方式）。

### 收尾 @ 2026-11-28 14:35（用户：「目前模型不影响使用，先收尾吧」）
- 用户 14:03 真机验收通过后，old-lead（`advice-lead1.md` @14:12，他自己提交 `a13a9e3`）给了 3 条后续建议；本轮**只落地了低风险的一条**：
  - **已入库 task-52（`9c1f301`）**：问候冷却解耦——startup/return 独立冷却桶（`proactive.greeting_cooldown_min` 默认 0，不占全局冷却），普通规则仍走 `global_cooldown_min`（coding/work ×2 不变）；补首 tick 硬保护/启动后 5min 不回座/同 tick 不双发/离开期间有对话不触发；31/31 测试 + s5 25/25。**默认值下次重启生效**（startup 后 water 恢复 45min 准点，不再被推到 ~60min）。
  - **已回执 lead1（`3bbc859`）**：`ask-lead1.md` 新「回执 @14:25」；`replies-S1.md` 补「第十八轮 Q1–Q3 已由 lead1 代答，只剩 2 个可选补充（dispose 后 GL/纹理句柄清理、suspend 恢复是否含重载模型）」。
- **顺延 backlog（未开始，均无代码改动；恢复入口=团队任务板 task-10/task-12 + `docs/progress-engine.md §8`）**：
  1. task-10：A/B 验证「parser 修复后只 reload 不重建 state 是否已干净」→ 若干净把「每切重建 state」降级为「连续 3 次 draw 失败才重建+重载」兜底；`PivotManager` fail-fast 类型断言。
  2. task-12：进程级换装（host 重启 pet 进程，原版 `launch_pet` 同构）可行性评估文档。
- 收尾状态：应用 **14:31:10 已正常退出**（host 日志 `bye（exit=0）`，用户收尾后关闭；TTS 9880 仍在；再启动=双击 `app\run.cmd`）；退出前 S5 bucket #1: 36min coding/1076 采样/主动问候 1 次、ASR 常听 1 次 final；工作树 docs 提交后干净；team 全部 inactive（greeting-rules 已交付 task-52 后停）。
- 下一会话接手顺序：`docs/LIVE-STATE.json` → `progress-lead.md §79 §80` → `git log -12` → `docs/advice-lead1.md @14:12` → 任务板 task-10/task-12。

