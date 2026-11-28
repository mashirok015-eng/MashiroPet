# 看板 · 分支会话 ↔ 首脑（文件制汇报）

> **这份文件解决一件事**：不用人来复制粘贴搬运消息。
> 分支干完活写文件，首脑读文件写指示，下一次启动分支会话时它读指示。
> **首脑于 2026-11-17 01:25 换人**（新会话接手；旧首脑转 lead1 工程顾问）。本文件由现任首脑维护，**@ 01:52 已按现实重写 §3**。

## 0. 四个文件，方向固定（不许混用）

| 文件 | 谁写 | 谁读 | 作用 |
|---|---|---|---|
| `docs/directive-<会话>.md` | **只有首脑** | 该分支 | 裁决 / 批准 / 禁止 / 环境状态。**最新条目在最上面** |
| `docs/progress-<会话>.md` | **只有该分支** | 首脑 | 汇报：做了什么 / 接口变了什么 / **自证输出** / 卡在哪 / 下一步 |
| `docs/BOARD.md`（本文件） | **只有首脑** | 所有人 | 一行一会话的全局状态 |
| `docs/task-cards.md` | 只有首脑 | 全体 | 任务卡与工作边界（派活依据） |

**append-only 原则**：指示文件与汇报文件都**只往上加不删改**，首脑不重写分支的汇报，分支不重写首脑的指示。
这样两个人不会互相覆盖，也留下完整时间线。

## 1. 分支会话怎么用（写进任务卡，分支照做）

**开工三步**：
1. 读 `docs/directive-<自己>.md`（从头往下，最新在最上面）；
2. 读 `docs/task-cards.md` 里自己的卡；
3. 读 `docs/contracts.md`。

**开工第一件事**：在 `progress-<自己>.md` **第一行**写回执，证明读到的最新指示是哪一版：

```
已读 directive-S2.md @ 2026-11-17 10:20，执行 D-005 / D-006
```

**收工**：按固定五段写 `progress-<自己>.md`（做了什么 / 接口变了什么 / 自证输出 / 卡在哪 / 下一步）。
「自证输出」不贴原样日志 = 活没干完。

**要越界或有新需求**：写在 `progress` 的「卡在哪」，**不要**去改 `directive`、`task-cards`、`contracts`。

## 2. 首脑怎么用

- 读 `progress-*.md` → 在 `directive-*.md` 顶部加一条（编号 `D-00x`，带日期/时间）→ 更新本看板一行。
- 契约要改 → `contracts.md` + `contracts.py` + `PROTOCOL_VERSION += 1` + **同时写进受影响会话的 directive**（否则它不知道）。
- 本看板只写**状态与你该看什么**，不写裁决细节（细节在 directive 里，避免两处漂移）。
- 顾问通道：S1 源码顾问（`review-S1.md` ↔ `replies-S1.md`）；lead1 工程顾问（`ask-lead1.md` ↔ `advice-lead1.md`）。**两人不互相审阅**。

## 3. 看板（@ 2026-11-20 13:10，第三任首脑）

| 会话 | 类型 | 状态 | 最后汇报 | 最新指示 | 现在等谁 |
|---|---|---|---|---|---|
| **S2** 载体 | T1 移植·**Agent Team（`s2-carrier`）** | 🟢 **D-059 `066045b` + D-060 pet 侧 `24ebc5f` 均已提交**：点击交互修正（motion 随机/不设表情/alpha 不丢点击）；右键菜单 4→5 项（新增「记忆库…」→ `pet.menu{open_memory}`）、「打开聊天窗」迁 `pet.menu{open_chat}`（旧双 hit 回退）；13 项菜单测试 + 9 测试全绿 | `progress-S2.md` @13:31 | —（待命） | host 侧 task-13 完成后统一重启验收 |
| **S4m-impl** 记忆库实施 | T4·**Agent Team（`s4m-impl`，已收工）** | 🟢 **task-7 v0 `18d42b7`**（只读记忆窗+托盘入口，125 项测试）+ **task-13 `d4ea266`**（host `pet.menu` 分发 → open_chat/open_memory，138 项测试）；回归 ui60/integrate6/契约全绿 | `progress-S6m.md` @13:40 | — | ✅ 已完成 |
| **S4m** 架构/记忆修复 | T4·**Agent Team（`s4-memory`，已收工）** | 🟢 **task-8/Q12 `904e8b1`** + **task-10 `c85357e`**（selfcheck 15/15）+ **task-14 `21cf4b7`**（抽取节流 20→5）+ **task-15 `4a59549`**（**恋人关系基线：好感/信任/熟悉度=100 + meta floors 只升不降，mood 动态**；7 项新测试；记忆窗关系卡重启后自动 100） | `progress-S4.md` @19:51 | — | ✅ 已完成 |
| **S6e** 日志管道 | T3·Agent Team（`s6e-logpipe`，已收工） | 🟢 task-1 完成并复核提交 `65dfcee`：UTF-8 FileHandler → `_data/logs/`；run.cmd 纯 ASCII；7 项测试+回归绿 | `progress-S6e.md` @23:33 | — | ✅ 已完成 |
| **S6d** UI/集成 | T3·Agent Team（`s6d-sync`，已收工） | 🟢 M5 批次 A 切片 1（设置窗地基+3页+托盘「设置…」入口，78 项 PASS）→ `994ca3a`；接线 `cec3e00` | `progress-S6.md` §8.16 @23:29 | `directive-S6.md` D-011 | 6 设置拍板点暂缓 |
| **S7** 语音卫生 | T4·Agent Team | 🟢 D-006o 已验收；待命 | `progress-S3b.md` 末尾 @17:03 | — | 按需 |
| **S1** 源码顾问 | 用户手动会话 | 🟢 第十五轮（记忆库架构）+ **第十六轮（逐条核 design §2/§4/§6.3/§9/§10）均已答并入库采纳**：supersede match_key/JSON 形状、summary 原版无生成机制、Q12 20 轮节流是我们自设、memory_delete 缺 owner、mood 映射可搬；🟡 第十七轮已追问（会话结束触发判定、`_ACTION_MOOD` 表、§8 风险） | `review-S1.md` @13:52 | `replies-S1.md` 第十七轮 | **用户叫起 S1** 答到 `review-S1.md` |
| **lead1** 工程顾问 | 旧首脑 | 🟢 交接完成；按需 | `advice-lead1.md` @01:36 | — | 无 |
| **S3a** 听 | T2·Agent Team（`s3a-asr`，已收工） | 🟢 task-17：vulkan 负结果（默认保持 CPU）+ ACL 债已修（KWS skip 消失，36/36 真跑）→ `96f5ed1` | `progress-S3a.md` @23:28 | `directive-S3a.md` D-005 | 用户真麦 `--mic 10 --device 1`（待做） |
| **S3b** 说 | 用户手动会话 | 🟢 D-006o 已验收；本轮无新任务 | `progress-S3b.md` | — | 待命 |
| **S4** 大脑 | 已下线 | 🟢 验收 9/9；Q12 抽取/过滤修复已提交 `904e8b1` | `progress-S4.md` | — | 无 |
| **S5** 感知/主动 | T2·Agent Team（待命） | 🟢 M4 阶段1+2 交付；值守日志正常；阶段3 待用户点头 | `progress-S5.md` @22:08 | — | 用户 1h 观察 |
| S8 双端 | T3 | ⬜ 未开工（M6） | — | — | — |

**当前优先级链（@ 2026-11-24 20:26）**：
1. **S8 双端 Phase1 已交付**：报告已找到（工作区根 1601 行）+ 12 问 + 架构草案（推荐 A：host 内置 CompanionService+ChatSurface）；**待用户叫起旧首脑答 `docs/dual-end-questions.md`（`ask-lead1.md` 第三轮已写）** + 用户拍板 4 项（M6 开工/4 依赖/TTS routing/v1 范围）；
2. **记忆库 v2 可编辑**（task-23 / s4m-impl；阶段 A 后端交付 → Lead 复核提交 → 阶段 B UI）；
3. **S4 第十七轮落地已入库 `5c011ae`**（会话补抽 + _ACTION_MOOD；用户重启后验：关聊天窗/新聊天/挂机 10min 触发补抽，日志 `[memory] 会话结束补抽`）；
4. **ASR 后端对比 + 真麦清单**（用户按 `docs/asr-status.md` §4；KWS 唤醒词 ACL 债待修）；
5. S5 30–60min 观察；S2 C8 收尾；S6 设置 6 页/打包/热键（待拍板）。

**给我一句触发语就行**，不用贴内容：

- 「S2 汇报了」/「看下进度」→ 我扫 `progress-*.md`，写 directive，更新本看板。
- 「环境装完了吗」→ 我看安装日志与探针。

> **通道有两种，别混**：
> * **S3a / S3b / S4 / S6b 是 Agent Teams 的 teammate**（会话内，可 `send_message` 唤醒/打断，有共享任务板）。
> * **S2 / S1 是你手动开的平级会话**：没有程序通道，只能靠文件 + 你这句触发语（首脑换人后照旧）。

## 5. 会话启动速查（你开会话时贴这一段就够）

```text
你是 <S2 / S3a / S3b / …>。
开工：读 docs/directive-<你>.md（最新在最上面）→ docs/task-cards.md 里你那张卡 → docs/contracts.md。
第一件事：在 docs/progress-<你>.md 第一行写「已读 directive-<你>.md @ <时间>，执行 D-00x」。
收工：按五段写 docs/progress-<你>.md，且「自证输出」必须贴原样日志。
边界：只写你卡里的目录；不许改 shared/、contracts、task-cards、resources；不许自己 pip install。
越界或新需求：写在 progress 的「卡在哪」，不要去改别人的文件。
```
