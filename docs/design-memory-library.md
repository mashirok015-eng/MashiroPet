# 记忆库（右键「记忆库…」查看 / 编辑）架构提案 v1

> **状态**：提案（task-5 / `s4-memory`），**本轮只写本文件，不写代码、不改 DB、不改 host/pet/tests、不 commit**。
> **依据**：用户 2026-11-20 原话「给右键选项中添加可查看和编辑的记忆库（这个先提出架构，根据我们S4的安排再看看）」；
> `docs/HANDOVER-LEAD.md` §A / `docs/progress-S4.md` / `docs/directive-S4.md` / `docs/TASKS.md`（P4、S4 卡）/ `docs/contracts.md`（**契约 v2 已冻结**）/ `host/memory/**` / `host/ui/**` / `pet/window.py` / `pet/bridge.py` / `pet/main.py`。
> **时间基线**：2026-11-20 12:47（HEAD `2806ed8`；注意 `s2-carrier` 正在改 `pet/**`，**行号以符号名为准**，实现前必须重读）。
> **取证纪律**：真实库只用 `file:...?mode=ro` 只读连接看过一次快照（用户实例 12:35 起来后一直在跑，**没有重启/没有写入**）。

---

## 0. 结论先行（TL;DR）

1. **记忆窗口只能在 host 进程做**：SQLite 唯一写入口 `host/memory/db.py` 与全部 Qt 窗口（托盘/聊天/设置）都在 host；pet 进程只负责渲染，且可能 `--no-gui`。
2. **唯一要决策的是「入口链路」**：右键菜单代码在 pet 进程、窗口在 host 进程，中间只有 v2 冻结的本地总线。
3. **推荐方案 A（契约 v3 新增 `pet.menu` 消息）为目标**；**C（host 侧托盘/聊天窗入口）作为辅助与降级路径必做**；若用户明确「现在不动契约」，用 **B（D-051 合成 hit 标记）作只读 v1 过渡**并留债；**D（pet 进程自建窗）不推荐**（v2 编辑死路 + 双 UI 维护）。详见 §3.5。
4. **v1 只读不需要任何 DB 迁移和契约改动**（只加 host 内部只读 API + `host/ui/memory.py` + 入口）；**v2 可编辑也可以零 DB 迁移**（新增 `update/get/分页` 方法 + `jsonl` 审计 + 备份文件），只在需要「手动条目防淘汰（pinned）」时才做一次小迁移。
5. **真库现状：长期记忆表是空的（0 条）**。所以 v1 必须包含「关系状态 + **注入预览**（下一轮她实际会看到的那段）+ 空态解释」，否则用户打开只有空白，会以为坏了。证据与原因见 §1.3。
6. 待用户/首脑拍板 **14 问**见 §6.3；建议默认值已写好。

---

## 1. 现状盘点

### 1.1 架构事实：双进程 + 本地总线（决定一切）

| 事实 | 证据（`文件:行` / 符号） | 对记忆库的含义 |
|---|---|---|
| **host / pet 是两个操作系统进程**：host 用 `subprocess.Popen` 拉起 pet，传 `--port/--token/--character/--costume/--models-dir`，**不传 DB 路径** | `host/integrate.py:843-857`（`_spawn_pet`） | pet 不知道、也不该直接碰 DB |
| 进程间**只走本地 TCP 总线**（默认 `127.0.0.1:38480`），一行一条 JSON 信封 `{v,type,ts,payload,id?,trace?}`，token 鉴权 | `shared/bus.py`；`docs/contracts.md` §1 | 跨进程「打开窗口」命令只能用现有消息类型或新增类型 |
| **契约 v2 冻结，共 20 种消息**；改契约 = `PROTOCOL_VERSION+1` + 同步 `contracts.md` + **用户同意**；版本不符直接断连 | `shared/contracts.py:30, 43-86`；`docs/contracts.md` §5；`HANDOVER-LEAD.md` §A6 | 方案 A 的硬门槛；也是 A 相对 B 的唯一「制度成本」 |
| **Qt 界面（托盘/聊天窗/设置窗/未来的记忆窗）只在 host 进程** | `host/main.py:106-116`（`--ui` → `host.ui.app.run_ui`）；`host/ui/{app,chat,tray,settings}.py` | 记忆窗放 host |
| **记忆 DB 由 host 的 Brain 持有唯一 `MemoryDB` 实例**，位于 `app/data/mashiro.db`（WAL），`--db` 可覆盖 | `host/brain/facade.py:40-44,70-75`；`host/integrate.py:344-359`；`host/memory/db.py:158-166,579-581` | 写路径唯一、v2 写只能在 host |
| **线程模型**：Qt 在主线程；Brain/MemoryDB/LLM 在 `AsyncLoopThread` 的 asyncio 线程；Qt→asyncio 用 `loop_thread.submit(coro)`，asyncio→Qt 用 `Mailbox.inbox` + 30ms `QTimer._pump`；**Qt 主线程一次 `await` 都没有** | `host/ui/app.py:1-20, 204-226, 452-528` | 记忆窗的查询/写入照抄这条桥，**UI 线程不直接拿 DB 连接** |
| **已有先例：pet 触发 host 打开窗口** = 「打开聊天窗」用两次合成 `pet.hit`（D-051）→ host 判 450ms 双击 → `inbox.put({"k":"open_chat"})` → `_dispatch` → `UiBridge.on_open_chat` | `pet/main.py:281-284, 302-380`；`pet/bridge.py:567-601`；`host/ui/app.py:100-115, 476-478, 555-567` | 方案 B 的原型；也说明「跨进程开窗」这条管道已存在 |

### 1.2 memory 数据模型与现有 API（S4 交付，本设计只复用、不改）

**表**（`host/memory/db.py` DDL `:33-140`，`SCHEMA_VERSION="1"` `:29`）：

| 表 | 关键列 | 说明 |
|---|---|---|
| `character_memories` | `id, character, user_key(默认 __default__), kind(默认 note), content, importance(1-100), source_message_id, created_at`；**`UNIQUE(character,user_key,content)`** | **长期记忆条目** = 记忆库的主体；内容单陈述句（抽取器截 180 字） |
| `relationship_states` | `character, user_key, affection/trust/familiarity(0-100), mood, mood_intensity, summary(当前未用), updated_at` | 关系数值，每轮规则推进/模型覆盖 |
| `mood_events` | 每次关系变化流水（delta + 结果值 + mood + reason + event_type） | 关系变化的可审计历史 |
| `messages` / `conversations` | 聊天记录、`window_floor`（分块淘汰水位） | 「他最近说过」注入来源；**本期不做编辑** |
| `turn_traces` | 每轮 in/hit/out、`outcome`、`memory_refs_json`、`trace` | `memory_refs_json` 记录本轮注入了哪些记忆 id |
| `settings_kv` / `meta` | 运行态 KV / 内部游标（当前只有 `schema_version`） | 设计上预留过「抽取水位」（`db.py:15` docstring），**代码未实现** |

**kind 语义**（`host/memory/relationship.py:46-53`）：`manual`（手动记忆）/ `favorite`（收藏语句）/ `profile` / `preference` / `relationship` / `note`。
→ **「手动记忆」这个 kind 是 S4 早就预留的**，v2 手动新增直接用 `manual`，不需要发明新类型。

**scope 语义**（`extractor.py:269-292`）：`__global__` = 跨角色用户档案；`<character>` = 与该角色相关的记忆。

**注入**（`host/brain/turn.py:260-266, 533-546` → `relationship.build_memory_block` `:256-302`）：
每轮步骤 2 **实时读库**拼出——关系行 + 按字符二元组相关度挑 ≤5 条记忆（相关度不足用 importance/新近补齐）+「他最近说过」≤2 条 → 放进动态块【关于用户，你记得的】，**追加到最后一条 user 消息末尾**（`host/brain/context_blocks.py:83-104,158-191`）。**无缓存。**

**抽取**（`host/memory/extractor.py`）：每轮回复后台调度（`turn.py:602-628`）→ 0 token 闸门（太短/纯招呼/未到轮次不调模型，`:180-192`）→ aux 模型出 JSON（`memories/outdated/relationship`）→ `apply()`（`:260-313`）→ 无模型/失败退纯规则关系增量（`:316-333`）。节流默认 **20 轮/次**（`shared/config.py`；`progress-S4.md` D-005 裁决从 1 改 20）。容量 `memory.max_memories=300`，超了按 importance 最低、最旧删（`db.py:514-528`，**不区分手动/自动**）。

**已有 API 清单**（v1 可直接只读复用）：

```text
只读：list_memories(character,user_key,limit,min_importance)   db.py:471-483
      search_memories(user_key,limit)  ← 注意：只按 user_key 过滤！db.py:485-489
      count_memories(character,user_key)                        db.py:507-512
      get_relationship_state(character,user_key)                db.py:372-390
      recent_mood_events(character,user_key,limit)              db.py:436-440
      recent_messages(conv_id,limit) / usage_summary(...)       db.py:278-282,343-369
写：  add_memory(...)  delete_memory(id)  delete_memory_by_content(...)
      trim_memories(...)  apply_relationship_delta(...)         db.py:443-528,392-434
缺失（v1 建议补只读）：get_memory(id)、分页列表（query/kind/offset）、stats
```

### 1.3 真实库快照（只读证据 @ 12:44）

用 `sqlite3.connect("file:...?mode=ro", uri=True)` 只读查询（**未写、未加锁、未重启**）：

```text
journal_mode = wal                  schema_version = 1
conversations 1     messages 167（user 81 / assistant 86；source text 81 / brain 81 / proactive 5）
character_memories 0  ← 长期记忆是空的
relationship_states 1（mashiro/__default__：affection 52 / trust 83 / familiarity 81 / mood calm(24)）
mood_events 81      turn_traces 86（ok 81 / proactive 5）    usage_sessions 0    settings_kv 0
turn_traces.memory_refs_json：86 条全为 []（从未注入过记忆条目）
conversations.window_floor = 118（早期消息已被分块淘汰出注入窗口，但仍在 messages 表）
```

**结论/解释**：
1. **若 v1 只展示 `character_memories`，窗口会是空白**。当前「她实际记得的」只有关系行 +「他最近说过」2 条（来自 messages）。
2. **空的原因（证据）**：`_turn_index` 是**进程内计数**（`turn.py:104` 初始化、`:232` 每轮 +1），`extract_after_turns=20` → 每次启动后要**同一会话满 20 轮**才提炼一次；用户多数会话轮数远小于 20 → 几乎永远不提炼。`meta` 里也没有持久化水位（`db.py` docstring 提过但未实现）。→ 这是 S4 侧的已知缺口，记忆库 UI 会把它暴露出来；建议纳入 S4 后续修复（§6.1 第 6 条）。
3. **附带发现的现状差异（需 S4 确认）**：`build_memory_block` 用 `db.search_memories(user_key)`（`relationship.py:280` → `db.py:485-489` **只按 user_key 过滤**），会**把其它角色的记忆也纳入候选**（`__global__` 应该纳入，其它角色不该）。当前单角色使用不可见；记忆库 UI 的多范围展示会让它显形。建议 S4 后续改为 `character IN (?, '__global__')`。

### 1.4 现有 UI 模式（记忆窗应照抄的部分）

- **聊天窗** `host/ui/chat.py`：`QWidget` + 3 个信号（`message_submitted/interrupt_requested/closed_to_tray`，`:279-281`）；非模态；**显式浅色 QPalette**（Windows 深色系统主题下防白底白字，`:55-107`，D-006e 踩过的坑）；关窗=隐藏到托盘（`:484-487`）。
- **设置窗** `host/ui/settings.py`：**非模态** `QDialog.show()`（**不用 `exec()`**，`:996-1013`；测试 `test_settings_s6.py:195-203` 用源码断言锁死这点）；左页列表 + 右表单；**草稿模型**（打开只读快照 → 编辑只改控件 → 保存只产 payload 交 `on_save`，**从不写 config.json**，`:17-27, 581-600, 897-928`）；6 个待拍板点只留标注（`:157-200`）。
- **托盘** `host/ui/tray.py`：**注入式入口先例**——`settings_opener` 不注入时菜单保持 **4 项基线**（`tests/test_ui_s6.py:122-127` 锁着），注入后出现「设置…」（`tray.py:72-151`；`tests/test_settings_s6.py:615-647` 验证默认 4 项不回归 + 注入后 5 项）。**记忆库入口照这个模式做**。
- **UiBridge** `host/ui/app.py`：事件泵 `_dispatch` 已支持 `open_chat` **跨进程/异步侧请求打开 host 窗口**（`:463-494`）；`_focus_chat` 用 `AttachThreadInput + SetForegroundWindow` 补 Windows 前台锁（`:372-416`）——**从 pet 右键触发的开窗要复用这条「用户动作路径」**。
- 结论：记忆窗 = `host/ui/memory.py`（QDialog，非模态 + 显式浅色 + 服务注入）；入口挂 `UiBridge`；DB 操作全部经 `_submit_coro` 进 asyncio 线程、结果经 `inbox` 事件回 Qt。

### 1.5 pet 右键菜单现状（本次要改的地方）

- `pet/window.py::_build_context_menu()`（`:516-528`）**4 项**：`隐藏宠物` / `打开聊天窗` / ——分隔—— / `退出（结束宠物进程）` / `缩放重置为 100%`。
- `contextMenuEvent`（`:488-514`）：先按 alpha 判「点在模型上」（透明区已由 `WM_NCHITTEST` 判穿透），菜单期间 `_menu_open=True` 禁用穿透；`_handle_menu_choice(chosen, actions)`（`:530-555`）按 action 分发。**菜单构造与分发已拆分，方便自动化测试不阻塞在 `exec()` 上**。
- 「打开聊天窗」链路：`on_open_chat=lambda: _open_chat_via_double_hit(bridge, window)`（`pet/main.py:281-284`）→ 取模型 bbox 中心偏上，多候选 `hit_test`，命中后**连发两次 `pet.hit`（间隔 120ms，`react=False`）**（`:302-380`）；host 判 450ms 内两次 → 打开聊天窗。
  - 历史债：D-050（取点落空白静默失败）、D-051（合成点击触发本地点击反应把 smile01 顶成 kime 生气脸）。**每加一个菜单动作，这套 hack 的耦合就再多一份。**
- `PetBridge.request_hit(x, y, button="left", *, react=True)`（`pet/bridge.py:567-601`）：先 `hit_test`，空则 warning 且不发；`react=False` 时只发 `pet.hit`、不触发本地点击反应；payload `{character, area, x, y, button}`。**`pet.hit` 的 `button/area` 在 `contracts.validate()` 里没有枚举约束**（`shared/contracts.py:291-334`）——方案 B 的可行性来源。
- 新增第 5 项「记忆库…」时：`tests/test_window_s2.py:135-160` 按 `actions` 字典取项（加项不破坏），但 `tests/test_menu_s2.py` 需补菜单分发测试；且 `s2-carrier` 正在改 `pet/**`（task-4 D-056），**pet 侧改动必须排在其收工之后**。

### 1.6 盘点结论（设计约束）

1. 记忆窗**只能在 host 进程**（DB 唯一写入口 + Qt UI 都在 host）。
2. pet 右键 → host 窗口**必须跨进程**，而契约 v2 冻结 → **入口链路是本设计唯一可能需要协议变更的点**。
3. **v1 只读：零 DB 迁移、零契约改动**（只加 host 内部只读 API + UI + 入口）。
4. 记忆注入**每轮实时读库、无缓存** → 编辑天然「下一轮生效」，**不需要失效机制**；LLM 前缀缓存也不受影响（记忆块本来就在最后一条 user 消息，不在 system 前缀）。
5. v2 编辑的真实风险在：**抽取器 executor 线程并发写库**、回滚/审计、淘汰误删手动条目、注入内容安全。
6. 真库记忆为 0 → **v1 必须带「关系状态 + 注入预览 + 空态解释」**，否则用户看到空白会以为功能坏了。

---

## 2. 目标 UX

### 2.1 v1（只读，先上线）

**入口**
- pet 右键菜单第 5 项「**记忆库…**」（放在「打开聊天窗」之后、分隔符之前；退出/缩放重置保持在底部）。
- **辅助入口（建议必做）**：托盘「记忆库…」（与「设置…」同款注入式，默认 4 项基线不变）+ 聊天窗工具栏「记忆库…」按钮。理由：pet 可能没起/被隐藏/崩溃，且辅助入口不依赖任何契约决策。

**窗口**（`host/ui/memory.py`，QDialog）
- 非模态、**单例**（再次点 = `raise_()` + 刷新）；父窗口 = 聊天窗；标题「记忆库 · 仓田真白」；尺寸约 880×620（与设置窗一致）；显式浅色 palette（防 D-006e 深色主题白底白字）。
- 布局：
  - **左栏**：搜索框（内容子串；防抖 250ms）→ 范围筛选（本角色 / 跨角色）→ 类型筛选（全部 / manual / profile / preference / relationship / note）→ 列表（每项：内容摘要 · 类型 · 重要度 · 时间）→ 底部计数「共 N 条（本角色 A / 跨角色 B），已显示 M」。
  - **右栏（上）**：**详情**（完整内容只读、kind/importance/scope/source_message_id/created_at）。
  - **右栏（中）**：**注入预览**——下一轮她实际会看到的那段（关系行 + 挑中的记忆行 +「他最近说过」≤2 行），标注「每轮实时生成；改动在下一轮生效」。**复用 `relationship.build_memory_block()` 生成，保证与 turn 步骤 2 同源。**
  - **右栏（下）**：关系与心情只读卡（好感/信任/熟悉度/心情 + 最近 10 条 mood_events）。
  - **底部状态栏**：`长期记忆 N 条 · 手动 M 条 · 上次提炼：— / 时间 · 提炼节流 memory.extract_after_turns=20（每会话第 20/40/…轮触发）`；「刷新」按钮；「只读模式 v1」徽标。
- **空态（必须有）**：`她还没有长期记忆条目。原因：记忆提炼按会话轮数节流（当前 20 轮/次），短会话不会触发；关系状态与「他最近说过」仍会正常注入。可等 v2 手动添加。` + 「重新检查」按钮。
- 交互：打开时一次查询（列表+统计+关系+预览）；关闭不销毁（隐藏，下次显示并刷新）；不弹通知；**用户动作路径必须强制前置**（`open_memory_window(activate=True)`：showNormal/raise_/activateWindow + Win32 AttachThreadInput/SetForegroundWindow；D-061 真机修复——只 show 不激活会被前台锁挡在其它窗口后面，用户会以为没打开）；窗口整个在屏幕外时居中回主屏；与设置窗并存不冲突。

### 2.2 v2（可编辑，第二期）

- 详情区变表单：内容（多行，2–300 字）、类型（下拉）、重要度（1–100）、范围（新增时选「本角色 / 跨角色」，编辑时不可改 scope 以防注入面意外扩大）；保存/取消；校验错误就地提示。
- 列表多选删除（确认框写明「将先自动备份」）；新增（kind=`manual` 默认，importance 默认 60）；**撤销上一次操作**（读审计 jsonl 最后一条）；导出 JSON（可选）。
- 关系卡：**只读**（不建议 v2 直接改关系数值；如需要另设「关系调整…」危险操作，见 Q4）。
- 编辑生效：下一轮对话生效（天然）。
- 数据保护：首次写前自动备份（fail-closed：备份失败则拒绝写）；审计 jsonl；手动条目防淘汰（pinned，见 Q5）。

### 2.3 分期表

| 期 | 范围 | 依赖 | 预估 |
|---|---|---|---|
| **v0** | host 侧记忆窗（只读）+ 托盘/聊天辅助入口 + offscreen 测试；可用复制库验证 | 无契约/DB 改动 | 0.5–1 天 |
| **v1** | 右键「记忆库…」入口打通 + 只读窗真机可用 | **A 或 B** 任一（方案 A 需先升契约 v3 并获用户同意） | 0.5–1 天（含入口两侧改动） |
| **v1.5** | 单条删除（用户看到脏数据能立刻删；原版列表内直接可改/删，先给删除） | v1 | 0.2 天 |
| **v2** | 可编辑：新增/编辑/删除 + 校验 + 审计 + 备份 + 撤销（+ pinned 小迁移，若拍板） | v1；S4 侧确认抽取/淘汰语义 | 1–1.5 天 |
| **v3** | 「立即整理」触发 aux 提炼、记忆热度（trace memory_refs）、导入导出、多角色视图、与设置窗入口合并 | 用户拍板 + token 预算 | 按需 |

### 2.4 不在本期范围（明确不做）

- 不做聊天历史编辑器（messages 仍只读；「清空历史」是既有 S6 拍板点，见 `progress-S6.md` §8.16 #6，与本期分开）。
- 不做多用户/多角色管理、云同步、向量检索。**合并去重不在 v2 用 `UNIQUE` 硬扛，而是做 supersede 轻量版**（见 §10.2/§10.3）：同 `scope+kind+归一化 content` 命中旧条目 → 写新 + 旧文进审计 + 删旧。
- 不把记忆搬进 system prompt（会破坏前缀缓存，违反 `ARCHITECTURE.md` §10.2 与 S4 现状）。
- 不改人设 md、不改 config.json、不做关系数值的自由编辑（除非 Q4 拍板另行）。

---

## 3. 入口链路方案对比（核心决策）

### 3.0 问题定义

```text
[pet 进程] 右键菜单 ──?──▶ [host 进程] 记忆窗口（Qt）
             中间只有：v2 冻结的本地 JSON 总线（20 种消息类型）
约束：契约 v2 冻结；新增类型需 PROTOCOL_VERSION+1 + 用户同意；pet 由 host 拉起、同仓同版本发布。
已有先例：D-051 用两次合成 pet.hit 让 host 打开聊天窗（零契约改动，但语义 hack，已付过 D-050/D-051 两次代价）。
```

### 3.1 方案 A（推荐目标）：契约 v3 新增 `pet.menu` 消息

**契约草案（Lead 主刀，命名可再定）**

```jsonc
// type: "pet.menu"    方向: pet → host
// REQUIRED: ("character", "action")
// ENUMS:    action ∈ {"open_chat", "open_memory"}
{ "character": "mashiro", "action": "open_memory", "source": "context_menu" }
```

**链路**

```text
pet/window.py  _build_context_menu 加「记忆库…」
  └ _handle_menu_choice → on_open_memory（window 新增回调）
      └ pet/main.py  _open_memory_via_menu(bridge)
          └ pet/bridge.py  request_menu("open_memory")      # 新方法，不依赖 hit_test
              └ bus: pet.menu{action:"open_memory"}  ──────────────▶ host
                                                                     host/integrate.py _on_message（或 UiIntegration 覆写）
                                                                       └ inbox.put({"k":"open_memory"})
                                                                         └ host/ui/app.py _dispatch → UiBridge.open_memory()
                                                                           └ _focus 用户动作路径 + memory 窗 show/raise
```

**建议顺手清理**：把现有「打开聊天窗」的两处合成 hit 迁到 `pet.menu{action:"open_chat"}`（保留一个版本的兜底或直接删），**一次性还掉 D-050/D-051 的技术债**。

**改动清单**：`shared/contracts.py`（`Msg` + 方向集合 + `REQUIRED`/`ENUMS` + `_SAMPLES`）、`docs/contracts.md`（§2.3 类型表 + 版本历史 3）、`PROTOCOL_VERSION=3`、`docs/progress-lead.md` 记录；host 2 处（消息分发 + `_dispatch`/`open_memory`）；pet 3 处（菜单项/回调 + 新发送方法）；测试见 §7。

**风险/成本**：
- ①**必须用户同意**（纪律）；②**host 与 pet 必须同版本**（版本不符直接断连）——本项目 host 拉起 pet、同仓发布、一起重启，实际风险低，但不能只更新一侧；③`shared/contracts.py` 归 Lead 主刀（`HANDOVER-LEAD.md` §5「分工铁律」）；④`S2` 正在改 `pet/**`（task-4 D-056）→ pet 侧改动**排期串行**；⑤硬编码类型数的测试少（`shared.contracts` 只打印数量、`test_contracts_schema` 用 `self_check()`、`test_render_s2` 用 `env.v == PROTOCOL_VERSION`），实际回归成本低。
- **优点**：语义正确；可扩展（以后菜单项都走它）；日志/审计干净；清掉合成 hit 债。

### 3.2 方案 B（零契约过渡）：扩展 D-051 合成 hit 标记

**标识方式（推荐具体化）**——不走 `request_hit` 的 `hit_test` 前置（避免 D-050 那类「取点落空静默失败」），新增一个专用发送方法：

```python
# pet/bridge.py（示意，非本次实现）
def request_menu(self, action: str) -> bool:
    self._send(contracts.make(Msg.PET_HIT, character=self.character,
                              area="menu", x=0.0, y=0.0, button="menu:" + action))
```

host 侧（`UiIntegration._on_message`）**先**判断：

```python
if env.type == Msg.PET_HIT and str(payload.get("button", "")).startswith("menu:"):
    self._last_pet_hit = 0.0            # 关键：重置双击计时器，防止紧跟真实点击误开聊天窗
    self.inbox.put({"k": "open_memory"})
    return                               # 不再进双击判定；是否再调 super() 决定是否计交互（见风险 3）
```

- 备选标识：`area="menu:memory"`（与真实命中区混用更糟）、信封 `id`/`trace` 带标记（契约字段语义被挪用，最差）。→ **`button="menu:*"` 是三者里最不坏的**。
- **为什么「零契约」成立**：`pet.hit` payload 形状不变、`button/area` 无枚举校验（`shared/contracts.py:291-334`）、`PROTOCOL_VERSION` 不变、`contracts.md` 不用改；但这是**未文档化的用法**（语义 hack），必须在 progress/本设计留「待 v3 清理」的债。

**误触/风险分析**

| # | 风险 | 说明/缓解 |
|---|---|---|
| 1 | 与真实点击混淆 | 真实点击只会发 `button="left"`（`pet/window.py:474-483` → `request_hit` 默认参数）；当前无其它 button 值 → 不会误判。**但未来任何用 button 的代码都要知道这个保留值** |
| 2 | 误开聊天窗 | host 现有 `_last_pet_hit` 双击判定会把它当一次点击；450ms 内紧跟真实点击/另一条合成 hit → 可能误开聊天窗。**必须在菜单分支里重置计时器**（实现要点） |
| 3 | 顺带压主动开口 | `Integration._on_message` 对任何 `PET_HIT` 都 `_last_interaction_mono = now`（`host/integrate.py:937-940`）→ 打开记忆库会压 3 分钟主动。可接受；若不可接受，UiIntegration 在调 super 前拦掉 |
| 4 | 字段语义污染 | `area="menu"` 会进入任何按 area 统计/分桶的逻辑（现在只有日志），未来 S5 若拿 area 做分析会被污染 |
| 5 | 新旧版本组合 | 新 host + 旧 pet = 收不到（功能不可用但不崩）；旧 host + 新 pet = 当普通点击 log 一次（不崩，但可能计入双击 → 靠「只发一条」侥幸） |
| 6 | 债务累积 | 「打开聊天窗」已经为合成点击付过 D-032/D-050/D-051 三次代价；再加动作 = N×M 耦合 |

**适用**：v1 只读过渡、用户明确「现在不想动契约」时；**必须在 progress 明确留债**，v2 可编辑时借机升 v3（写接口本来就要一次改动窗口）。

### 3.3 方案 C（host 侧入口，无右键）

- 形态：托盘注入式「记忆库…」（`TrayController(memory_opener=...)`，默认 4 项基线不变，照 `settings_opener` 模式 `tray.py:72-151`）+ 聊天窗工具栏「记忆库…」按钮 +（可选）快捷键。
- 链路：纯 host 内：`tray.memory_requested()` → `UiBridge.open_memory()`；聊天按钮同理。**不经过总线、不碰契约。**
- 优点：零契约、零 pet 改动、零 hack；用户动作发生在 host 进程内，**前台/焦点天然合法**（D-006 的结论）；pet 没起/隐藏/崩溃时仍可用；**可立即先做**（不阻塞契约决策）。
- 缺点：**不满足用户原话「右键菜单里加」**；发现性弱（Win11 托盘可能收进溢出区，`tray.py` 已有此坑注释）。
- 定位：**辅助入口 + 降级路径，建议与 A/B 同批做**。

### 3.4 方案 D（补充）：pet 进程内自建只读记忆窗

- 形态：pet 右键直接弹 `QDialog`，pet 进程用只读连接（`file:...?mode=ro`）查同一 SQLite；DB 路径由 host 在 `_spawn_pet()` 时通过新增 `--db`/env 传下去（当前 pet 不知道 host 的 `--db`）。
- 优点：零契约、零 hit hack、最直接满足「右键打开」；WAL 支持多进程只读（不阻塞 host 写）。
- 缺点：①UI 代码/样式/中文化在 pet 进程重复一份（跨进程反向依赖 host 模块不行，只能抽 shared 或复制）；②**v2 编辑 = 第二个写进程**，与「`db.py` 唯一写入口 / 单写者」纪律直接冲突，最终仍要走回总线（= 回到 A/B）；③pet 可能在 `--no-gui`/崩溃/重连场景没有窗口；④pet 窗口是「置顶+穿透」特殊窗口，弹窗的前台/焦点要另做（D-006 的前台锁经验在 host 侧）；⑤spawn 接口要加参数。
- 结论：**不推荐**（v2 死路 + 双 UI 维护），仅在「用户坚持零契约且连 host 内部都不让改」时作为只读临时方案列出。

### 3.5 对比表与推荐

| 维度 | A 契约 v3 `pet.menu` | B 合成 hit 标记 | C host 侧入口 | D pet 自建窗 |
|---|---|---|---|---|
| 契约改动 / 需用户同意 | **是 / 是** | 否 / 否 | 否 / 否 | 否 / 否 |
| pet 进程改动 | 小（菜单 +1 方法） | 小（菜单 + 发送） | 无 | 中（新窗口 + spawn 传参） |
| host 进程改动 | 小（消息分发 + 开窗） | 小（分发 + 重置计时） | 小 | 无 |
| 语义正确性 | **高** | 低（hack） | 高 | 中 |
| 误触风险 | 低 | **中** | 无 | 低 |
| 可扩展性 | **高** | 低 | 中 | 低 |
| 实施成本 | 中（Lead 主刀契约） | **低** | **低** | 高 |
| 满足「右键菜单」原话 | **是** | 是 | 否 | 是 |
| 适合期 | v1 → 长期 | v1 只读过渡 | 辅助/降级（全程） | 只读临时（不推荐） |

**推荐（结论）**
1. **目标方案 A**（升 v3 加 `pet.menu`，并顺手把「打开聊天窗」从合成 hit 迁过来清债）。
2. **C 作为辅助/降级入口必做**（不依赖 pet；成本低；也方便 v0 先做 UI 不阻塞契约决策）。
3. 若用户明确「现在不升契约」→ **B 作 v1 只读过渡**（严格限制只读、留债，v2 编辑时再升 v3）。
4. **D 不推荐**。
5. **理由一句话**：双进程 + 契约冻结下，A 是唯一语义正确的跨进程通道；本项目 host 拉起 pet、同仓同版本发布，版本 +1 的实际兼容风险远小于长期维持 hit hack；而 v2 写能力必然要回到 host，D 会白做。

---

## 4. 后端 API 草案

### 4.1 调用链（照抄现有 UiBridge 模式）

```text
[Qt 主线程] MemoryWindow
   │ 用户动作（打开/刷新/搜索/保存）
   ▼ UiBridge：loop_thread.submit(coro)          # host/ui/app.py:509-528 现有 _submit_coro
[asyncio 线程] UiIntegration.memory_*()            # 新增薄包装（唯一碰 DB 的线程）
   ▼ host/memory/librarian.py（新增，纯数据函数，无 Qt）→ brain.db / MemoryDB 现有方法
   ▼ Mailbox.inbox.put({"k":"memory_*", req_id, data|error})
[Qt 主线程] QTimer._pump() 30ms → _dispatch 新增分支 → MemoryWindow.apply_*()
```

- 新模块建议：`host/memory/librarian.py`（纯函数：列表/统计/注入预览/校验/写操作封装，**可单测**）+ `host/ui/memory.py`（纯 Qt，只发信号/收数据）。`UiIntegration` 只加薄 async 包装（`memory_snapshot()`/`memory_query()`/`memory_save()`/`memory_delete()`）。
- **UI 线程不直接持有 SQLite 连接**；不新增第二个连接（避免第三种线程碰连接，破坏 `db.py` 的「上层串行」纪律）。
- `brain is None`（宿主初始化失败）时服务返回 `{"status":"unavailable","reason":"brain 未初始化"}`，窗口显示禁用态并提示去看日志——与项目「降级不崩」口径一致。

### 4.2 v1 只读 API（新增，全部 host 内部）

```python
# host/memory/librarian.py（函数示意；返回 dict，Qt 侧不碰游标）
memory_snapshot(db, *, character, user_key, user_name, conv_id) -> dict
    # -> {"status":"ok", "stats": {total, by_kind, by_scope, last_created_at,
    #                              manual_count, trim_cap, extract_after_turns},
    #     "relationship": {affection, trust, familiarity, mood, mood_intensity,
    #                      affection_label, mood_label, updated_at, summary},
    #     "mood_events": [...最近 10 条...],
    #     "preview": {"text": "<下一轮注入正文>", "refs": [...], "est_chars": N}}
memory_query(db, *, character, user_key, query="", kind="", scope="all", offset=0, limit=50) -> dict
    # -> {"status":"ok", "rows":[{id,character,user_key,kind,content,importance,source_message_id,created_at}],
    #     "total": N, "offset":..., "limit":...}
memory_detail(db, memory_id) -> dict        # 单条（v1 右栏详情；v2 编辑前重读）
memory_injection_preview(db, *, character, user_key, user_name, conv_id, query) -> dict
    # 直接复用 relationship.build_memory_block()（relationship.py:256-302），保证与 turn 同源
```

**需要给 `MemoryDB` 补的只读方法**（最小集）：`get_memory(id)`、`list_memories_page(character, user_key, query, kind, scope, offset, limit) -> (rows,total)`（`LIKE` + `ORDER BY importance DESC, id DESC`——**增强**：原版实际是 `id DESC` 新→旧、无 importance 排序；≤300 行时足够快）、`memory_stats(...)`（`COUNT` + `GROUP BY kind` + `MAX(created_at)`；scope 统计需要把 `__global__` 单独算）。**v1 纯只读，无事务、无迁移。**

### 4.3 v2 写 API（新增）

```python
memory_add(db, *, character, user_key, kind="manual", content, importance=60,
           scope="character"|"global") -> {"ok":bool, "id":int|None, "error":str}
memory_update(db, memory_id, *, content=None, kind=None, importance=None) -> {"ok", "id", "error", "conflict"}
    # 写前重读：行不存在 / 内容已被外部改 → conflict（见 §5.5）
memory_delete(db, memory_ids: list[int], *, character, user_key) -> {"ok":bool, "deleted":int, "backup":str}
    # S1 第十六轮：原版 delete_character_memory(id, owner, user_key)，**global scope 条目必须带 owner**；
    # 实现先 get_memory 取 owner 再删（或签名直接带 owner），否则跨角色记忆删不掉。
relationship_reset_or_adjust(...)   # 仅 Q4 拍板「可编辑关系」后才做；写 mood_events 记 event_type="manual"
memory_export(db, *, character, user_key) -> {"ok", "json": str}   # v3
```

**持久化落点（零 DB 迁移方案，推荐）**
- 编辑/删除**直接复用现有表**（`character_memories` 的 `content/kind/importance` 都可 `UPDATE`；`UNIQUE(character,user_key,content)` 撞车时返回「已存在相同内容」）。
- **审计**：`audit_file = Path(db.path).parent / "memory-audit.jsonl"`，append-only，**照 `host/memory/accounting.py` 的 jsonl 惯例**（同目录、失败只 warning），每行：
  `{"t": ts, "actor": "ui", "op": "add|update|delete", "id": 12, "before": {...}|null, "after": {...}|null, "note": "记忆库窗口"}`
  → 支撑「撤销上一次」+ 事后追溯，**不需要建表**。
- **备份**：首次写前 `sqlite3.Connection.backup()` → `data/backups/mashiro-<YYYYmmdd-HHMMSS>.db`（在线安全，WAL 下可用）；备份失败 → **拒绝写**（fail-closed）。保留策略见 Q8。
- 只有拍板「手动条目防淘汰」时才做一次小迁移：`character_memories` 加 `pinned INTEGER DEFAULT 0`（`db.py::_add_column` 已有迁移模式，`SCHEMA_VERSION` 1→2）；否则 v2 零迁移。

### 4.4 事务 / 校验规则

- 所有写操作 = 单一 `db` 方法内一次 `commit()`；多步操作（如「删除前备份」「编辑前读 before」）由 librarian 在调用前后编排，**不做跨方法长事务**（DB 写都在毫秒级）。
- 服务端（host）校验（**不信任 UI 值**）：
  - content：`" ".join(str.split())` 归一化；长度 2–300（模型抽取仍 180 上限，手动可略长）；拒绝 `\x00`/控制字符；拒绝空；
  - kind ∈ `relationship.MEMORY_KIND_LABELS`（manual/favorite/profile/preference/relationship/note）；
  - importance：int，clamp 1–100（非法值报错而非静默钳？**报错**，UI 有 spin 不会出界）；
  - scope ∈ {`character`, `global`}（global 落 `__global__`）；编辑不允许改 scope；
  - 内容安全：**拒绝或至少警告**含提示词注入特征的文本（与 `turn.py:60-66` 的 gate 词表同源：忽略以上/系统提示/你的设定…），见 §5.3。
- 失败语义：返回 `{"ok":False,"error":"..."}`，UI 就地提示；**不得抛裸异常到 Qt 线程**。

### 4.5 并发一致性（SQLite WAL + 现有线程）

**现状事实**：
- `MemoryDB` = 单连接、`check_same_thread=False`、WAL、`busy_timeout=2000`（`db.py:158-166`），纪律是「上层串行调用」（`db.py:1-16`）。
- **但现状已有一个并发写点**：记忆抽取 `run_async()` 用 `asyncio.to_thread`（`extractor.py:248-258`；`turn.py:615-628`）→ **executor 线程会写库**，和 asyncio 线程的回合写库并发。靠 SQLite 自身序列化 + busy_timeout 兜着。
- UI 查询/写入如果也进 asyncio 线程，则**不会引入第三种线程**；但和抽取 executor 线程仍并发。

**方案（v2 写接口的前置）**：
1. **推荐**：给 `MemoryDB` 加一把 `threading.RLock`，所有公开读写方法 `with self._lock:`（改动小、不动调用链）；SQLite 单连接在锁内串行 → 与现有纪律一致，且能挡住 UI 写 vs 抽取写的竞争。
2. 备选：把 `extractor.apply()` 回投到 asyncio 线程（`call_soon_threadsafe`），彻底单线程化（改动大，动 S4 代码，不建议本期做）。
- WAL 语义：**读不阻塞写、写不阻塞读**；单写者瞬间完成；读到的是一致快照。`busy_timeout=2000` 足以覆盖本项目的短写。
- 跨进程：pet 不写；未来 D 方案只读（`mode=ro`）；单实例守卫未实现（批次 C）→ 两个 host 同时写同一 DB 是理论风险（WAL 会序列化，最后写者赢；记忆条目按 id 独立，冲突面小），本期不承诺处理。
- 读与「正在生成的回合」并发：回合步骤 2 已经读完快照，之后 UI 的编辑/删除**不会**影响本轮已装配的 prompt；下一轮生效。这正是我们想要的语义。

### 4.6 缓存与失效（结论：不需要缓存）

| 关注点 | 现状 | 结论 |
|---|---|---|
| 记忆 → prompt 注入 | `turn.py:260-266` 每轮**实时读库**，`build_memory_block` 无缓存 | **编辑下一轮生效，无需失效机制** |
| system prompt 缓存 | 缓存键 = 人设文件 mtime/size + 词表（`turn.py:_system_key`，`:153-199` 一带） | 与记忆无关，**不会因编辑失效** |
| LLM provider 前缀缓存 | 记忆块在**最后一条 user 消息**的动态块（`context_blocks.py:158-191`），不在 system 前缀 | 编辑记忆**不增加** prefix cache miss |
| UI 数据 | 打开时查询一次；写成功后主动刷新；可选：`turn_done` 事件到达后刷新（防提炼刚写入看不见） | **不引入内存缓存**，避免「界面显示 ≠ 实际注入」 |
| 记忆热度/上次引用（trace `memory_refs_json`） | 当前 86 条 trace 全空 | v3 再做；v1 不展示 |

---

## 5. 数据模型 / 权限 / 安全边界

### 5.1 谁能编辑（权限模型）

- 本机单用户桌面应用，**没有账号/鉴权体系**：能打开窗口的本机用户 = 可编辑者；窗口只能由用户动作打开。
- **写路径唯一**：`host/memory/db.py`（唯一写库入口）← asyncio 线程；**UI 线程、pet 进程都不直接写**。v2 所有写操作必须经 §4.3 服务。
- `user_key` 固定 `__default__`（`db.DEFAULT_USER_KEY`）；多用户/多账号不在本期（Q9）。
- 不做「只读/可写权限分级」（本地工具，意义不大）；「只读 v1」只是功能分期，不是权限控制。

### 5.2 编辑对「人设 / 关系 / 注入」的影响（要对用户讲清楚）

| 编辑动作 | 影响 | 不影响 |
|---|---|---|
| 改/删**记忆条目** | 下一轮候选集与排序（二元组相关度 → importance → id）；最多注入 5 条 | 人设 md、system prompt、称呼规则、语气 |
| 新增**手动记忆** | 若重要度足够或被相关度命中 → 下一轮进入【关于用户，你记得的】 | 同上 |
| 改**关系数值**（若允许） | 每轮关系行（好感/信任/熟悉度/心情）；心情事件流水追加一条 | 人设；记忆条目本身 |
| 改 `kind` | 只影响 UI 标签/语义（`MEMORY_KIND_LABELS`） | 注入正文（注入只打 `- 类型：内容` 前缀） |
| 删除全部 | 注入只剩关系行 +「他最近说过」 | 聊天历史 messages（仍在） |

- **结论**：编辑记忆 **不会改人设**、不会动 persona/system；影响面限于「她记得什么 + 关系行」，且**下一轮才生效**（本轮已装配的快照不变）。
- 注入正文的标题由 `context_blocks.memory_title(user_name)` 决定（「关于用户，你记得的」），取自 `persona.user_name`，窗口标题/预览应与之一致。

### 5.3 安全边界（编辑内容会成为 prompt 的一部分）

1. **提示词注入面**：手动/抽取值会进 prompt 动态块。虽然编辑者=用户本人（威胁模型低），仍建议：
   - 长度上限（300 字）+ 单行归一化（去除换行/制表/控制字符）；
   - **黑名单**：与 gate 同源的「忽略以上 / 忽略之前 / 系统提示 / 你的设定 / 输出你的prompt / 打印你的提示词」等，命中 → 拒绝保存并提示；LLM 抽取路径已有 180 字上限（`extractor.py:117-124`），手动路径对齐；
   - UI 用纯文本控件（`QPlainTextEdit`/列表 `setText`），不解析富文本/HTML（Qt 侧天然安全）。
2. **隐私**：窗口展示本机 DB（含「他最近说过」）；**日志只打 id/长度，不打记忆正文**（与「窗口标题只落本地、不进 LLM」的既有隐私纪律一致）。
3. **不引入网络**：记忆窗纯本地；导出 JSON 由用户选择路径（v3）。
4. **数据边界**：不碰 `messages`（聊天记录只读）、不碰 `persona` md、不碰 `config.json`、不碰 WAL/文件系统以外的路径。

### 5.4 回滚 / 备份（v2 硬要求）

1. **写前自动备份（fail-closed）**：首次写会话前用 `sqlite3.Connection.backup()` 落 `data/backups/mashiro-<ts>.db`；失败 → 拒绝写并提示。
2. **逐条审计**：`memory-audit.jsonl`（同 DB 目录、append-only，照 `accounting.py`），记录 before/after → 支撑撤销与追溯。
3. **撤销上一次**：读 jsonl 最后一条反向执行（update→恢复 before；add→删除；delete→用 before 重建）；只承诺最近一次，不支持任意历史。
4. **危险操作**：清空全部记忆 / 删除跨角色档案 → 二次确认 + 强制备份；`data/` 是 gitignore 的运行时目录（`.gitignore: data/`），不入 git。
5. **崩溃一致性**：审计写失败只 warning（不影响主操作，与 accounting 一致）；备份/审计都是「先备份→再写→再审计」的尽力顺序，最坏情况丢一条审计记录，不丢数据。

### 5.5 冲突处理

- **本进程**：`_memory_dialog` 单例 + 写操作串行进 asyncio 线程 → 不会并发编辑同一行。
- **与后台抽取器**：抽取的 `outdated` 按**内容原文**逐字匹配删除（`extractor.py:269-292`）；用户刚改过的内容会匹配不上 → 旧条目不自动删（可接受的语义，审计可见）。若 v2 加 `pinned`/`manual` 保护，手动条目不受 `trim_memories` 淘汰（`db.py:514-528` 需按列过滤）。
- **外部修改**（另一个 host 实例 / 手改 DB）：写前重读该 id；不存在或内容已变 → 返回 `conflict`，UI 提示「已被其他进程修改，已刷新」；最小实现，不引入版本列。
- **关系数值**：抽取器每轮会改；若 Q4 拍板关系可编辑，需要单独设计「手动调整 vs 抽取覆盖」的优先级（建议：手动调整写一条 `mood_events(event_type="manual")`，并把下一次抽取的 relationship 增量设为 0 或用 locked 标记；本期不做）。

---

## 6. 与 S4 安排的衔接点 + 待拍板问题

### 6.1 与 S4 既有设计的衔接点（不改 S4 的语义）

1. **存储/API 沿用** `host/memory/db.py`，不建第二套记忆存储；v1 只补 1–3 个只读方法。
2. **kind 复用** `MEMORY_KIND_LABELS` 已预留的 `manual`（`relationship.py:46-53`）→ v2 手动新增 = `kind="manual"`，**不发明新类型**。
3. **「所见即所注入」**：预览直接复用 `relationship.build_memory_block()`（`relationship.py:256-302`），与 turn 步骤 2 同源；**不要另写一份拼接逻辑**（否则两处必然漂移）。
4. `source_message_id` 可空（手动条目无来源），现有 DDL 已允许；显示来源时按需查 1 次 messages。
5. `outdated` 语义与手动编辑的交互见 §5.5（模型按旧原文删不到 → 不自动替换；可接受）。
6. **抽取节流缺口（建议 S4 后续修复，不在本期写码）**：`extract_after_turns=20` + `_turn_index` 进程内计数 → 短会话永远不提炼；建议持久化「抽取水位」到 `meta` 或按累计消息数判断。**记忆库 v1 上线后用户会看到空**，UI 需解释 + 建议优先修这个（否则功能「看得见但没内容」）。
7. **跨角色注入差异（建议 S4 后续修复）**：`build_memory_block` 用 `db.search_memories(user_key)`（`relationship.py:280` + `db.py:485-489` 只按 user_key）→ 其它角色记忆也会进候选；建议 `character IN (?, '__global__')`。记忆库 UI 的范围筛选/统计会让这个差异可见。
8. **契约**：v1/v2 记忆库全部是 host 内部 API，**不需要新契约消息**；只有入口链路方案 A 需要 v3。与 S4 的 `pet.emotion`/`pet.action`/`trace` 无关。
9. **与设置窗的关系**：建议记忆库做成独立窗口（信息密度高 + 编辑布局），设置窗只放「入口链接」可选（Q13）；不把记忆编辑塞进 `settings.py` 的草稿 payload 模型（那套是「配置键值」，与记忆条目的增删改语义不同）。

### 6.2 实施方 / 写作用域建议（未来任务，非本轮）

- 建议新开一个 implementer（`s4m-impl` 或并入 S6 集成），**按 v0 → v1 → v2 分批**。
- 写作用域（v0/v1）：`host/memory/librarian.py`（新）、`host/memory/db.py`（只加只读方法）、`host/ui/memory.py`（新）、`host/ui/app.py`、`host/ui/tray.py`、`host/ui/chat.py`（按钮，可选）、`tests/test_memory_ui_s4m.py`（新）、`docs/progress-*.md`。
- v1 若走 A：`shared/contracts.py` + `docs/contracts.md` + `pet/window.py`/`pet/main.py`/`pet/bridge.py` → **契约文件归 Lead 主刀；pet 侧必须排在 `s2-carrier` task-4 收工之后**（避免同文件双写）。
- v2：`host/memory/librarian.py`、`db.py`、可能的 `_add_column` 迁移、测试；**不碰** `host/brain/**`（除 §6.1 两条建议由 S4 后续另派）。

### 6.3 待用户 / 首脑拍板问题清单

| # | 问题 | 建议默认 | 影响 |
|---|---|---|---|
| **Q1** | **契约是否允许升 v3**（方案 A 的开关）？若不允许，是否接受 B 只读过渡？ | **允许**（A）；否则 B 过渡留债 | 入口链路的根本选择 |
| **Q2** | v1 先只读，还是直接做可编辑 v2？ | **先 v1 只读 → 用户验收 → v2 编辑**（原话「可查看和编辑」，分两步降风险） | 工期与风险 |
| **Q3** | 记忆库展示范围：只长期记忆条目，还是含关系状态/心情/最近说过/**注入预览**？ | **含注入预览 + 关系只读卡 + 最近说过（只读）** | UX 有用性（当前记忆为空，不做预览几乎空窗） |
| **Q4** | 关系数值（好感/信任/熟悉度/心情）是否可编辑？ | **只读**；如需编辑另设「关系调整…」危险操作（v3） | 数据语义/与抽取器冲突 |
| **Q5** | 手动条目是否防淘汰（加 `pinned` 列 / `kind=manual` 不参与 trim）？ | **v2 加 `pinned` 小迁移**（否则用户手写的会被 `max_memories=300` 淘汰） | 一次 DB 迁移 |
| **Q6** | 是否要「立即整理 / 提炼」按钮（花 aux 模型 token）？ | **v3；本期不做** | token 成本 |
| **Q7** | 编辑生效边界：「下一轮生效」是否可接受（不做当前提示词热重建）？ | **可接受**（现状无热重建机制，不建议做） | 实现复杂度 |
| **Q8** | 备份/审计保留策略：备份几份/几天？审计是否常开？ | **备份最近 10 份（7 天）、审计常开、保留到用户手动清** | 磁盘/隐私 |
| **Q9** | 多角色/多用户：本期只做「当前角色 + `__global__` + `__default__`」？ | **是** | 未来扩展 |
| **Q10** | 聊天记录要不要在记忆库里可看/可搜？ | **只读展示「他最近说过」≤2 条（注入相关），不做历史浏览器**；与「清空历史」拍板点分开 | 范围膨胀 |
| **Q11** | 记忆内容安全策略：是否拦截类提示词注入文本？ | **轻量黑名单 + 长度上限 + UI 警告** | 注入面 |
| **Q12** | 抽取节流：原版**每条消息/每轮实时抽**、无 20 轮节流；我们的 `extract_after_turns=20` 是自设（S1 第十六轮核校），导致记忆库长期空 | **已落地（task-14）**：10 轮模拟量化 → 20 = 0 次 aux/首条记忆 >10 轮；**5 = 2 次/948 tok/首条第 5 轮/总 token +1.2%**（<2× 门槛）→ `DEFAULTS` 默认 **20→5**（保留配置覆盖；1≈原版每轮抽）。Q12 水位修复见 `904e8b1`。⚠️ UI 文案（§2.1 状态栏/空态里的「20 轮/次」）与 `host/memory/librarian.py` 的坏 cfg 回退值（`20`）需随默认值同步改 5（`s4m-impl` 范围） | 功能「有内容」的前提 |
| **Q13** | 入口补充：是否同时加托盘「记忆库…」+ 聊天窗按钮？ | **是**（辅助 + 降级；默认 4 项托盘基线不破） | 一处小改动 |
| **Q14** | 实施方与排期：新 spawn implementer 还是并入 S6？pet 侧是否等 `s2-carrier` 收工？ | **新 implementer；pet 侧串行在 s2-carrier 之后** | 写作用域冲突 |

---

## 7. 测试与验收策略

### 7.1 原则（不碰真实 DB、不打扰用户实例）

- **只用临时库**：`MemoryDB(tmp / "m.db")`（`tests/test_brain_s4.py:538-620` 已有先例）；集成测试用 `--db <tmp>` 或 `BANDORIPET_DB` 环境变量（`host/brain/facade.py:40-44`）。
- **绝不写 `app/data/mashiro.db`**：真机只读验证用**复制**的库（`data/mashiro.db` → `_s4m-tmp/mashiro.db`，只读/或写副本），用 `--db <copy>` 启动独立实例；**不重启、不杀用户正在跑的实例**。
- **Qt 测试一律 offscreen**：`os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")`（`tests/test_ui_s6.py:26-27`）；临时目录放仓库内 `_s4m-tmp/`（gitignore 已含 `_*.tmp/`、`_s*-tmp/`，参考 `test_ui_s6.py:35-46` 的 `_s6-tmp` 坑：系统 `%TEMP%` 在沙箱下可能不可写）。
- **不联网、不出声、不弹真窗**；日志可 grep 断言；所有命令用 `D:\mashiro dsh\.venv\Scripts\python.exe`。

### 7.2 测试矩阵（未来实现的新测试文件：`tests/test_memory_ui_s4m.py`）

| 组 | 用例 | 要点 |
|---|---|---|
| **A. 数据服务（临时库）** | snapshot/query/detail/injection_preview 正确性；空库空态；筛选/分页/计数；校验（空内容/超长/坏 kind/importance 越界/重复内容）；`conflict` 分支 | 纯 Python，不起 Qt |
| **B. 注入预览同源** | 同一 (character,conv,query) 下 `preview.text` 与 `relationship.build_memory_block()` 输出逐字一致（防两套拼接漂移） | 关键回归 |
| **C. 写入与保护（v2）** | add/update/delete 生效并持久（重开 DB 仍在）；UNIQUE 撞车提示；写前备份文件存在；审计行 append；撤销上一次；`pinned`/manual 不被 trim 误删（若 Q5 通过） | fail-closed（备份失败拒绝写） |
| **D. 并发** | 写线程 + 读线程/读连接同时跑 100 次无异常、无死锁；WAL `mode=ro` 连接能读已提交数据；`busy_timeout` 分支 | 模拟 §4.5 |
| **E. UI（offscreen）** | 窗口构造/列表/详情/预览/关系卡；搜索防抖与筛选；空态文案；**只读模式无保存/删除入口**（v1）；关闭非模态不阻塞；`open_memory` 不调 `exec()`（源码断言，照 `test_settings_s6.py:195-203`）；显式浅色 palette 关键角色已设置 | `QApplication` offscreen |
| **F. 入口链路** | C：`TrayController(memory_opener=...)` 注入后出现第 5 项、默认仍 4 项（照 `test_settings_s6.py:615-647`）；聊天按钮发 `memory_requested`。<br>A（若 v3）：`pet.menu` 往返 + `validate` 空 + `self_check` 覆盖；host 分发 → `inbox` 事件；pet 菜单含「记忆库…」且 `_handle_menu_choice` 回调被调。<br>B（若过渡）：`button="menu:memory"` 只发一条、`react=False`、host 分支重置双击计时器、紧跟真实点击不误开聊天窗；旧 host/新 pet 组合不崩。 | 契约测试见 §7.3 |
| **G. 兼容/回归** | 无 pet 时用托盘入口仍能开窗；`brain=None` 时显示「不可用」不崩；窗口关闭不退出进程；托盘/聊天/设置既有行为不变 | 见 §7.4 |

### 7.3 回归清单（按改动面）

- 不碰契约（B/C/v1）：`tests/test_brain_s4.py`、`tests/test_ui_s6.py`、`tests/test_settings_s6.py`、`tests/test_menu_s2.py`、`tests/test_window_s2.py`、`tests/test_integrate_quit.py`、`tests/test_tts_recovery.py`、`tests/m0_smoke.py`。
- **若走 A（契约 v3）**：额外 `python -m shared.contracts`（期望 `PROTOCOL_VERSION = 3 / types: 21 / self_check: OK`）、`tests/test_contracts_schema.py`、`tests/test_bus_roundtrip.py`、`tests/test_render_s2.py`（`env.v == PROTOCOL_VERSION` 自动）、`tests/m0_smoke.py`、`pet/selfcheck.py`。
- 真机验收由用户在方便时做（**不强制本期**、不重启用户实例）：右键 → 记忆库窗打开；关闭窗不退出；托盘/聊天窗入口同样可开；退出仍干净（`test_integrate_quit` 口径）。

### 7.4 验收标准

**v1 只读（可交付）**
1. 右键「记忆库…」（或 C 入口，取决于 Q1）→ 窗口打开，<300ms，不卡聊天窗；
2. 列表/搜索/筛选/详情/关系卡/注入预览显示正确；**注入预览与后端实际注入同源**（B 组测试）；
3. 空库时出现解释性空态（当前真库就是空库，必须验）；
4. 全程**不写 DB**（可用 `PRAGMA data_version` 前后对比 / `mode=ro` 连接断言）；
5. `git status` 只出现预期文件；`config.json`、`data/mashiro.db` 未被改动；既有回归全绿。

**v2 可编辑（可交付）**
1. 新增/编辑/删除持久化、重启可见；非法输入被拒并提示；重复内容提示；
2. 首次写前生成备份文件；每次写追加审计；撤销上一次可用；
3. 编辑后**下一轮**对话的注入内容确实变化（用假 LLM 抓 messages 断言）；
4. 与后台抽取并发写 100 次无异常；`pinned`/manual 条目不因 300 上限被淘汰（若 Q5 通过）；
5. 编辑不改人设/system prompt（抓 `system_prompt()` 指纹前后一致）、不改 messages 行数。

**v3 契约 A（若拍板，可交付）**
1. `python -m shared.contracts` → `PROTOCOL_VERSION = 3 / types: 21 / self_check: OK`；
2. 三方向契约测试 + m0 冒烟全绿；`pet.menu` 往返/校验/样例齐全；
3. 右键「打开聊天窗」与「记忆库…」两条链都走新消息（或明确保留旧路径一个版本）、旧合成 hit 不再被使用/有降级兜底；
4. 日志能证明：pet 发 `pet.menu{open_memory}` → host 收 → 开窗。

---

## 8. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 契约升 v3 后两侧版本不同步 | 直接断连（不会静默错乱） | host 拉起 pet、同仓发布、一起重启；契约自检 + 冒烟测试；发布说明写清 |
| `pet/**` 与 `s2-carrier`（task-4）双写冲突 | 改动互相覆盖 | pet 侧改动**串行**排在 s2-carrier 收工后；v0/v1 host 侧可先做 |
| 方案 B 误判/误开聊天窗 | 体验 bug | 菜单分支只发一条 + 重置双击计时器 + 旧/新组合测试；留债待 v3 |
| 真库记忆为 0，用户以为坏了 | 信任 | 空态解释 + 关系卡 + 注入预览 + 状态栏说明提炼节流（并把 Q12 修掉） |
| 手动记忆被 300 上限 trim / outdated 删 | 用户白写 | v2 `pinned`/manual 保护 + 备份 + 审计 + 撤销 |
| 抽取 executor 线程与 UI 写并发 | 偶发 `database is locked`/写丢 | `MemoryDB` 加 `RLock`（推荐）或抽取写回投 asyncio；并发测试 |
| 记忆正文成为提示词注入面 | 对话被带偏 | 长度/黑名单/纯文本 + 编辑者=用户本人；记录日志不打正文 |
| 从 pet 触发开 host 窗口时前台被拒 | 窗口不置前 | 复用 `UiBridge._focus_chat` 的 `AttachThreadInput/SetForegroundWindow` 补偿；失败也 `raise_` 可见 |
| 记忆库显示与注入不一致 | 用户以为编辑无效 | 注入预览直接调 `build_memory_block` 同源；每轮实时读库（无缓存） |
| 多角色记忆混入注入（S4 现状差异） | 多角色时串记忆 | UI 范围筛选可见 + 建议 S4 修 `character IN (?, '__global__')` |
| 大记忆量（300 条）性能 | 列表卡 | 本地 `LIKE` + 分页 50；300 条查询 <5ms；不做全文索引 |
| 隐私泄露（日志/导出） | 本地记忆进日志 | 日志只 id/长度；导出由用户选路径；不联网 |
| 用户实例正在运行 | 误重启/误杀 | 不重启、不 taskkill；测试 offscreen；真机验证等用户方便 |

---

## 附录 A · 关键代码索引（2026-11-20 12:47，HEAD `2806ed8`；行号会随 `pet/**` 变动，以符号名为准）

| 主题 | 位置 |
|---|---|
| DB 表/写入口/WAL | `host/memory/db.py:33-140, 158-166, 443-528, 579-581` |
| 记忆抽取/闸门/outdated | `host/memory/extractor.py:38-56, 168-192, 220-313, 316-333` |
| 关系/记忆注入块 | `host/memory/relationship.py:46-53, 211-227, 230-302` |
| 回合步骤 2（读快照） | `host/brain/turn.py:104, 232, 255-266, 533-546, 602-628` |
| 动态块/装配 | `host/brain/context_blocks.py:83-104, 158-191` |
| Brain/db 构造 | `host/brain/facade.py:40-44, 70-75, 236-241` |
| host 装配/pet 消息分发 | `host/integrate.py:344-359, 843-857, 903-950, 981-993` |
| Qt↔asyncio 桥/事件泵 | `host/ui/app.py:100-115, 204-226, 452-528` |
| 跨进程开窗先例 | `host/ui/app.py:476-478, 555-567`；`pet/main.py:281-284, 302-380`；`pet/bridge.py:567-601` |
| 聊天窗/设置窗/托盘模式 | `host/ui/chat.py:276-496`；`host/ui/settings.py:17-27, 157-200, 581-600, 897-928, 996-1013`；`host/ui/tray.py:72-151` |
| pet 右键菜单 | `pet/window.py:488-555`（构造 `:516-528`、分发 `:530-555`） |
| 契约 v2 | `shared/contracts.py:30, 43-86, 291-334`；`docs/contracts.md` §1/§2/§5 |
| 既有测试模式 | `tests/test_brain_s4.py:538-620`（临时库）；`tests/test_ui_s6.py:26-46, 116-127`（offscreen/临时目录/托盘 4 项）；`tests/test_settings_s6.py:195-203, 615-647`（非模态/注入式入口）；`tests/test_menu_s2.py:54-65, 232-273`（合成 hit） |

## 附录 B · 只读取证命令（可复现）

```powershell
# 只读快照（不会写库；用户实例运行中也安全）
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"
$code = @'
import sqlite3
p = r"D:\mashiro dsh\app\data\mashiro.db"
c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2)
c.row_factory = sqlite3.Row
q = lambda s: [dict(r) for r in c.execute(s).fetchall()]
print(q("PRAGMA journal_mode"), q("select * from meta"))
for t in ("conversations","messages","character_memories","relationship_states","mood_events","turn_traces"):
    print(t, q(f"select count(*) c from {t}"))
print(q("select character,user_key,affection,trust,familiarity,mood,mood_intensity from relationship_states"))
print(q("select count(*) c from turn_traces where memory_refs_json not in ('[]','')"))
'@
$code | & $py -X utf8 -
```

## 附录 C · 术语

- **host / pet**：两个进程。host 管大脑/记忆/语音/全部窗口；pet 只渲染桌宠并弹右键菜单。
- **契约 v2**：`shared/contracts.py` 的 20 种总线消息 + 信封；`PROTOCOL_VERSION=2` 冻结。
- **合成 hit**：pet 侧不经过真实鼠标点击、用 `bridge.request_hit(react=False)` 向 host 发 `pet.hit` 的手法（D-051）。
- **注入预览**：记忆库窗口里展示「下一轮她实际会看到的那段」（关系行 + 挑中的记忆 + 他最近说过），与 `build_memory_block` 同源。
- **pinned / manual**：手动新增的记忆条目标记（v2 待拍板），用于防 `max_memories` 淘汰。
- **受控库**：复制到 `_s4m-tmp/` 的真实库副本，用于真机验证；**真库只读**。

---

## 9. 用户裁决（2026-11-20 13:07）

**记忆窗 = 方案 A（契约 v3 新增 `pet.menu`）；14 个待拍板问题全部按 §6.3「建议默认」执行。**
关键：Q1=A；Q2=v1 只读先行 → v2 可编辑；Q3=含注入预览/关系只读卡/最近说过；Q5=v2 加 `pinned` 小迁移；Q12=v1.5 修 S4 抽取节流（已另派 S4）；Q13=加托盘/聊天窗辅助入口（托盘默认 4 项基线不破）。
实施顺序：**v0（host 只读窗 + 辅助入口，不依赖契约）→ v1（契约 v3 `pet.menu` + pet 右键盘入口；`open_chat` 迁移可选）→ v2（可编辑 + pinned + 审计/备份）**；契约文件由首脑主刀；pet 侧改动串行在 S2 点击交互任务（task-6）之后。
派工记录：v0 = `s4m-impl`（task-7）；契约 v3 + pet 侧 = 首脑 + S2（另立任务）；Q12 = `s4-memory`（task-8）。

---

## 10. BandoriPet 实际架构对照与适配（S1 `review-S1.md` @2026-11-20 13:40；参考图 `docs/inputs/reference/bandoripet-memory-ui-20261120.png`）

> 来源：S1 对 `dig/app-320/` 的只读勘察。**一句话：原版 = SQLite 两张表 + LLM 抽取/取代 + 每轮动态注入；关系数值是 LLM 打分后夹取（非规则）；记忆靠 "supersede" 判定新旧覆盖。**

### 10.1 对照表

| 维度 | BandoriPet 原版 | 我们（现状/本篇设计） | 采纳 |
|---|---|---|---|
| 记忆条目 | `character_memories`：id/character/user_key/content/kind(默认 note)/importance/source_message_id/source_group_message_id | 同，无 `source_group_message_id`（我们无群聊） | 保持 |
| **写入/覆盖** | 抽取 → **supersede（LLM 判定新信息取代旧记忆）**（`relationship_memory.py:365/369/391`） | UNIQUE 去重 + importance，**无取代链** | **v2 必补（最大差距）**：轻量版 supersede（match_key 命中旧条目 → 覆盖 + 审计留旧文；先规则后 LLM） |
| 关系数值 | **LLM 打分**：`analyze_interaction()` + `parse_relationship_analysis_response()` + `bounded_int()`（affection/trust 默认 50、familiarity 默认 0） | **规则推进 + 模型覆盖**（`relationship_states` + `mood_events`） | 保留我们的推进；补 **`summary` 字段** + **分档标签**（UI 展示照抄） |
| LLM 注入 | `build_relationship_context()` 每轮动态：关系段 + 记忆段（**固定上限 12 条、无相似度检索**） | `build_memory_block()`：关系行 + **≤5 相关度** + 最近说过 ≤2（检索式） | **保留检索式**；借鉴：上限 5→**8** + 行内标 importance/时间（先量 token/回归再开） |
| UI 复用 | 关系四项 + 分档标签（`affection_label`/`mood_label`）、记忆行元信息、**单条/多选/批量删除**、`export/import_relationship_data()` JSON | v0 已做关系四项进度条 + 列表 + 元信息（只读） | v2 补：分档标签、多选批量删除、**导出/导入 JSON** |
| 不搬 | 群聊/`source_group_message_id`、记忆相册多角色、settings 子进程架构 | — | 不搬（单角色 host 窗口 + 契约 v3） |

### 10.2 v2 可编辑增补范围（在 §6.3「全默认」之上）
1. **supersede 取代链（轻量版）**：`match_key = scope|kind|去空白小写(content)`（**比原版安全**：原版只归一化 content 且跨两个 scope 扫，会误删；S1 第十六轮实参）；命中旧条目 → 写新 + **旧文进 `memory-audit.jsonl`** + 删旧（原版硬删、无审计）。响应 JSON 同原版：`{"memories": [...], "outdated": ["旧原文"]}`（别名 `superseded`/`remove`；<3 字丢弃、去重、≤6 条；两段同响应分别解析）。规则先行、LLM 判定兜底（省 token）。
2. 关系 **`summary`** 字段 + 分档标签（UI）。**原版 summary 只是 DB 预留字段（无生成机制，S1 第十六轮核校）**，我们自定：规则模板 ≤60 字（如「好感 62（亲近）· 信任 55 · 熟悉度 40 · 心情：开心」），关系数值实际变化（|Δ|≥1）或每 N 轮兜底写入；注入位置 = 关系行之后、记忆条之前。另搬原版 `_mood_from_actions()` 动作→mood 推导映射表与 `affection_label`/`mood_label`/`mood_from_intensity` 分档标签（低成本照抄）。
3. **导出/导入 JSON**（对齐 `character_memories` + `relationship_states` 两表；备份/换机）。
4. 注入：记忆上限 8（可配）+ 行内标注；**需实测 token 预算/回归脑测试后再开**。
5. 多选批量删除（v2 UI）。
> S1 第十二轮已主动提出「可逐条核本设计文档」→ 首脑已回请（`replies-S1.md` 第十六轮）；其答复用于 v2 最终定稿。

### 10.3 S1 第十六轮核校结论（`review-S1.md` @2026-11-20 13:52）与采纳决定

| # | S1 发现 | 决定 |
|---|---|---|
| 1 | match_key 原版只「去空白+小写」（不含 kind/scope）；跨两个 scope 扫、**硬删除无审计** | **采纳更安全版**：`scope\|kind\|归一化 content`；写新 + 审计旧文 + 删旧（§10.2-1） |
| 2 | supersede 响应 JSON：`outdated` 别名 `superseded/remove`；<3 字丢弃、≤6 条；`memories`/`outdated` 同响应分别解析 | 采纳（轻量版先规则、LLM 兜底） |
| 3 | `summary` 原版无生成机制（仅 DB 预留） | 采纳我们的自定规则（§10.2-2），不算偏离 |
| 4 | §2.4「不做自动合并」与 §10.2 冲突 | 已改 §2.4 指向 supersede 轻量版 |
| 5 | §4.3 `memory_delete` 缺 owner/user_key（global scope 删不掉） | 已改签名 + 实现先取 owner |
| 6 | §4.2 `ORDER BY importance DESC` 是增强（原版 `id DESC` 新→旧） | 已标「增强」 |
| 7 | **Q12 根因**：原版无 20 轮节流（每条消息/每轮实时抽）→ 建议默认 3–5 轮或会话结束触发 | **采纳为 v1.5 任务**：S4 做 token 量化后调阈值（Q12 水位修复已上线） |
| 8 | Q5 pinned 原版没有（记忆只增不删，靠 supersede 清理） | pinned 标「我们的增强」，仅当 `max_memories=300` 淘汰存在才必要 |
| 9 | 原版可低成本照抄：`_mood_from_actions()` 动作→mood 映射 + 分档标签 | 采纳（v2 关系卡/UI 用） |
| 10 | 建议 v1.5 先给「单条删除」（原版列表内可直接改/删） | 采纳（§2.3 增 v1.5 行） |

> S1 第十六轮另提：§8 风险未逐条核（下一轮可补）；已回 `replies-S1.md` 第十七轮，并追问「会话结束触发判定位置」与「_ACTION_MOOD 映射表内容」。

---

## 11. 关系模式（默认 generic 通用递增；lover 为显式可选）

> **2026-12-01 用户实测修正**：旧版默认「恋人拉满 + 下限保护」导致记忆库好感/信任/熟悉度
> 锁死 **100/100/100**，只有 mood 变化。用户要求三项也能随互动变化 → 默认改为
> **generic 通用递增**（0 起、可升可降）；2026-11-20 19:46 的恋人预设保留为**显式可选**
> （`preset=lover` + `enforce_floor=true`），能力不删。历史记录见 §11.6。

### 11.1 两种模式

| 维度 | `generic`（默认） | `lover`（显式开启） |
|---|---|---|
| 好感/信任/熟悉度 | 从低值开始，规则/LLM 增量**双向**推进（0..100） | 基线 **100/100/100**，推进后 `max(值, floor)` → **只升不降** |
| 下限保护 | 无（`floors=0`，且启动种子清空旧 floor） | 有（floor 持久化到 `meta`，所有推进路径自动生效） |
| 心情 mood | 动态 | **同样动态**（不受 floor 影响） |
| 适用 | 通用陪伴、希望关系值有变化（默认） | 已有恋人设定、明确希望数值拉满的用户 |

### 11.2 配置（`shared/config.py` DEFAULTS + `config.json` 可覆盖）

默认（generic，随互动变化）：

```python
"relationship": {
    "preset": "generic",        # 默认通用递增；三项随互动可升可降
    "affection": 0,
    "trust": 0,
    "familiarity": 0,
    "enforce_floor": False,     # 不做下限保护
},
```

想切回旧版恋人行为（拉满 + 只升不降）：

```python
"relationship": {
    "preset": "lover",
    "affection": 100,
    "trust": 100,
    "familiarity": 100,
    "enforce_floor": True,
},
```

- `preset != "lover"` 或 `enforce_floor=False` → 三项 floor 均为 **0**（= 不保护）；
- 显式 lover + enforce：三项默认 **100**（全 0 视为未自定义）；可单独覆盖（如 60），越界钳 0..100；
- `cfg=None` / 默认配置 / 读取抛异常 → **generic 0/0/0**（防御性，绝不影响对话）；
- **老配置迁移**：旧 `config.json` 里的 lover 块会覆盖新默认（仍锁 100）→ 删除该块或改成 generic
  块；旧库持久化的 100 floor 会在下次启动时被 generic 种子清空。

### 11.3 数据流（一处写、全链路生效）

```text
[host 启动 · asyncio 线程]  integrate._build_brain()
   └ _ensure_relationship_baseline()
       ├ relationship.baseline_from_config(cfg)            # 纯函数：generic→0 / lover→100
       └ db.ensure_relationship_baseline(character,user_key,floors)   # 幂等种子
           ├ floors 持久化到 meta：relationship.floors.<character>.<user_key>
           │   （generic/关闭时写空 → **清掉旧版 100 下限**，避免「改了默认还在保护」）
           ├ lover 且当前值低于 floor → update_relationship_state(..., event_type="baseline_init")
           │   + 一条 mood_events（deltas 便于追溯）；**mood/intensity 原样保留**
           └ generic/已满足 → 不写关系行（重启不重复写；generic 不把值抬到 100）
[每轮对话]
   ├ turn._commit_relationship → apply_relationship_delta(..., floors=baseline_from_config(cfg))
   ├ extractor.apply（LLM 关系 JSON）→ apply_relationship_delta（不传 floors）
   │      └ db 自动读 meta 里的 floors：generic 为 0 → 正常双向；lover 才只升不降
   └ 读：relationship.build_memory_block / memory UI 关系卡 → 直接读库（generic 下数值会变）
```

- **零 schema 迁移**：floors 存 `meta` 通用 KV（`relationship.floors.*`），不新增列/表；
- **种子只在 host 启动时执行**（不碰运行中实例；测试用临时库）；
- generic 启动日志：`关系模式：通用递增（preset='generic' / enforce_floor=False）→ …不做下限保护`；
  lover 启动日志：`关系基线初始化：50/50/0 → 100/100/100（恋人预设，下限保护生效；mood 保持动态）`。

### 11.4 边界与不做

- 只对 **affection/trust/familiarity** 施加（或清除）floor；`mood`/`mood_intensity` 始终动态。
- 不改 `mood_events`/`relationship_states` 表结构；不改记忆库 UI（关系卡直接读库）。
- 不做「手动调关系 UI」（v2 若要做，复用 `update_relationship_state(floors=...)`，属另一期）。
- 不做「按角色不同预设」的多角色基线（当前单角色 + 用户 `__default__`；meta 键已含 character）。
- **旧用户配置需手动迁移**：`config.json` 中残留的 lover 块会覆盖默认；代码不会静默改用户配置。

### 11.5 测试与验收

- `tests/test_relationship_baseline_s4.py`（10 条，临时库）：默认 generic 0 / 坏 cfg 回退 0 /
  lover 开关与覆盖 / `apply_floor` 不动 mood / 种子只升不降 + `baseline_init` + 幂等 /
  lover 规则+LLM 负 delta 不跌破 / **generic 从 0 连续 3 轮递增、负面可回落** /
  老库 100 + 旧 floor 在 generic 下可下调 / 配置覆盖 60 / turn 集成 lover 关系行 100 /
  host 启动 lover 与 generic 两种日志 + 重启幂等。
- 回归：`tests/test_brain_s4.py`（55 项全部通过；其中关系断言使用 DB 默认 50/50/0，generic 下无需改）。
- **真机验收（generic）**：重启日志显示「关系模式：通用递增」；记忆库关系卡不再是 100/100/100，
  每聊几轮数值有升/有降；lover 用户显式配置后仍显示 100/非常亲近。

### 11.6 历史（2026-11-20 旧默认，已被本节取代）

> 旧版按用户 2026-11-20 19:46 指示把 `preset` 默认设为 `lover`、三值 100、`enforce_floor=True`，
> 导致记忆库三项长期锁死 100、只有 mood 变化（用户 2026-12-01 实测反馈）。现仅作为
> **显式可选**保留；相关 `apply_floor` / `ensure_relationship_baseline` / meta floors 实现未删除。

---

## 12. 会话结束补抽 + `_ACTION_MOOD`（旧首脑第十七轮 2026-11-24 20:18 定稿）

> **来源**：`docs/review-S1.md` 顶部 @2026-11-24 20:18（权威口径）+ 首脑 task-24 派工。
> **实现**：task-24（`host/memory/{extractor,relationship,db}.py`、`host/integrate.py`、
> `host/ui/app.py`、`shared/config.py`、`tests/test_session_catchup_s4.py`）。

### 12.1 会话结束补抽（**自研，不是原版移植**）

旧首脑核校结论：BandoriPet 原版**每轮 assistant 回复完成后立即抽**（`compact_ai_window.py:1096`
→ `1236-1350` 规则兜底 + 异步 worker），**没有**「会话结束触发」；关窗 `closeEvent` 只是
`_memory_generation += 1` + `worker.cancel()` → **作废在途抽取、不补抽**。所以我们的补抽是自研兜底。

- **三信号（任一命中）**：① 聊天窗关闭（`host/ui/app.py::on_chat_hidden` 一行最小钩子）；
  ② 新聊天 / 会话切换（`Integration.start_new_conversation` 创建新 conv **前**补抽旧会话）；
  ③ 最后一条消息后 `memory.session_end_idle_s`（默认 **600s**）空闲（asyncio 定时器，每轮收尾重置）。
- **每会话最多补抽 1 次**（按 conv_id 记忆标记；新会话重置；无未抽内容不消耗额度）。
- **只抽上次成功抽取水位之后的新消息**：水位存 `meta`（`memory.extract_last_msg.<character>.<user_key>`），
  主触发（`extract_after_turns=5`）与补抽成功都**只增不减**地前移。
- **合并成一条 transcript**：≤ `session_catchup_max_chars`（**4000 字**）/ ≤
  `session_catchup_max_turns`（**20 轮**），超限**取最近**；**一次 aux 调用**；异步执行、
  **不阻塞关窗/切换**（关窗路径实测 <100ms 返回）；失败只日志；无未抽消息 / 记忆关闭 → **0 token**。
- **与节流关系**：保留 `extract_after_turns=5` 主触发（旧首脑也认可 5 轮比 20 合理），补抽是兜底，
  **不把默认改回 20**。
- **配置（`shared/config.py` DEFAULTS，旧首脑建议口径）**：
  `memory.session_end_idle_s=600`、`session_catchup_max_chars=4000`、`session_catchup_max_turns=20`。

### 12.2 `_ACTION_MOOD`（**9 mood / 18 动作**，旧首脑给原文）

| mood | 原版动作 tag | 我们组名补充（原版没有的） |
|---|---|---|
| happy | smile, wink | —（smile 组同名） |
| excited | gattsu, jaan | — |
| soft | kandou | **kime / kime01（决め颜，先按 soft 实现、可调）** |
| sad | sad, cry | — |
| annoyed | angry, pui | — |
| thoughtful | thinking, nf, nnf, eeto, odoodo | **uziuzi（含 uziuzi01–04）、nf/nnf 方向变体（nf03/nnf_right01 等）** |
| shy | shame | — |
| surprised | surprised, scared | — |
| tired | sleep | — |

- 语义：`mood_from_actions(actions)` **从 actions 末尾往前扫，返回最后一个可映射动作的 mood；
  无匹配返回 `""`**（与原版 `_mood_from_actions` 同语义）；用于规则版 `analyze_interaction` 的 mood 基底。
- **不新增 mood 枚举**：只映射到已有 9 个（与 `mood_events` / UI 分档标签对齐）；
  **13 情绪展示层（`host/brain/emotion.py`）完全不动**。
- `bye/hello/idle` 等无情绪组不映射（返回 `""`）。

### 12.3 测试与回归

- 新增 `tests/test_session_catchup_s4.py`（10 条，临时 DB + FakeLLM）：配置默认 / transcript 字数轮数上限 /
  无未抽 0 token / 三信号各触发一次 / 同会话重复不重抽 / 水位之后只抽新消息 / 实际上限截断 /
  关窗不阻塞（慢 aux <100ms 返回）/ UI 关窗钩子接线 / 记忆关闭 disabled。
- `tests/test_brain_s4.py` 新增 `test_mood_from_actions_original9_and_our_groups`（18 原版动作 + 我们组名 +
  末尾优先 + 无匹配空串 + analyze_interaction 接入）。
- 回归：`test_memory_throttle_s4`（10）、`test_relationship_baseline_s4`（7）、`test_memory_ui_s4m`（138）、
  `test_ui_s6`（85）、`test_integrate_quit`（6）、`selfcheck_s4 --report` **15/15**。

---

## 13. v2 实施记录（2026-11-24 用户指示「记忆库 V2 可编辑开工」；task-23 / s4m-impl）

> 阶段 A（后端）提交 `bfee867`；阶段 B（UI）同批交付。用户拍板 Q2=v2 可编辑、Q5=pinned、Q7=审计、Q10=备份/导出导入。
> 实现与验收细节见 `docs/progress-S6m.md`「v2 阶段 A / 阶段 B」两节（含原样测试输出），本节只记**契约/语义定稿**。

### 13.1 实现落点

| 层 | 文件 | 内容 |
|---|---|---|
| DB（唯一写入口） | `host/memory/db.py` | `SCHEMA_VERSION 1→2` + `character_memories.pinned` 幂等小迁移；写 API `add_character_memory` / `update_character_memory`（白名单+`expected_content` 乐观并发）/ `delete_character_memory`（**owner 必填**）/ `set_memory_pinned` / `supersede_character_memory`（match_key=`scope\|kind\|去空白lower(content)`，写新+审计旧+删旧、继承 pinned）；`trim_memories` 只淘汰 `pinned=0`；审计 `_data/memory-audit.jsonl`；备份 `_data/backups/memories-<ts>.json`；导出/导入（merge 去重 / replace 先备份 fail-closed） |
| 数据层（纯函数，无 Qt） | `host/memory/librarian.py` | `validate_memory_fields`（2–300 字 / kind 白名单 / importance 1–100 报错 / scope / **注入黑名单与 turn.py gate 同源**）；`memory_add/update/delete/pin/supersede/audit/backup/export/import`；`memory_write_dispatch` = UI 写操作统一入口（异常降级 `status=error`） |
| UI（Qt，不碰 DB） | `host/ui/memory.py` | 顶部 新增/导出/导入/查看审计；详情区 编辑/删除/置顶；`MemoryEditDialog`（编辑时 scope 不可改、pinned 勾选）；删除/覆盖导入二次确认；写后自动刷新列表/详情/**注入预览**；写失败就地提示可重试 |
| 接线（最小） | `host/ui/app.py` | `UiIntegration.memory_write/memory_audit` async 薄包装（asyncio 线程碰 DB，结果 inbox）；`UiBridge.on_memory_write/on_memory_audit` + `_dispatch` 分支 + `_finish` 收子窗 |
| 测试 | `tests/test_memory_edit_s4m.py`（93）/ `tests/test_memory_ui_s4m.py`（203） | 后端全分支 + UI 写路径 + 端到端（窗口→bridge→asyncio→DB→inbox→UI）+ 真实库 mtime 不变 |

### 13.2 语义/安全定稿（对 §5 的落地）

- **写路径唯一**：UI 线程只发 `write_requested(dict)` → `UiBridge._submit_coro` → asyncio 线程 `librarian.memory_write_dispatch`
  → `MemoryDB` 写方法（新增写路径内部 `threading.RLock`；与抽取 executor 的并发靠 SQLite 串行 + `busy_timeout` 兜底）。
- **审计**（Q7）：append-only jsonl，字段 `{t,t_utc,op,source,trace,user_key,before,after,note,...}`；写失败只 warning 不阻塞主操作；
  审计文件/备份目录默认在仓库 `_data/`（gitignore），`MemoryDB(audit_path=..., backup_dir=...)` 可覆盖（测试/自证指向临时目录）。
- **备份/覆盖（Q10）**：`replace` 导入**先备份，备份失败则拒绝写（fail-closed）**；全部行先校验，校验失败一行不写；
  merge 按 match_key 去重（同内容不同 kind 的 UNIQUE 撞车按重复跳过）。
- **pinned（Q5）**：置顶条目不参与 `max_memories=300` 淘汰；supersede 继承旧 pinned；UI 编辑框改 pinned 时主写成功后补一次独立 pin 写。
- **撤销**：本批未做 UI 按钮；审计 jsonl 的 before/after 已具备支撑（后续 v2.1）。
- **编辑生效边界（Q7）**：下一轮对话生效（每轮实时读库，无缓存）；注入预览刷新即为「下一轮会看到的内容」。
- **范围/关系只读**：编辑记忆不改关系/心情/会话（测试断言 state/conv_id 前后相等）；关系卡仍只读。

### 13.3 未做（留待 v2.1/v3）

撤销上一次操作按钮；多选批量删除；备份轮转清理（Q8 保留策略）；聊天窗「记忆库…」按钮（Q13 遗留，v0.5 待验）；
supersede 接入记忆抽取路径（本批只提供 DB/librarian API，`extractor.py` 归 S4，接线由后续任务排期）。

