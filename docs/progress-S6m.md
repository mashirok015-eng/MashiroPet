# progress-S6m · 记忆库 v0（host 只读记忆窗 + 托盘辅助入口）实施记录

> 执行者：`s4m-impl`（task-7）｜时间：2026-11-20 13:08–13:40｜依据：用户 13:07 拍板方案 A + 14 问全按 §6.3 默认；
> `docs/design-memory-library.md` §0/§1.3/§2.1/§4/§6.2/§6.3/§7/§8/§9。
> **本批 = v0 host 侧（不依赖契约 v3）**；契约 v3 `pet.menu` 由首脑主刀，pet 侧由 S2 并行；host 侧 `pet.menu` 分发 = 紧接着的 task-13。
> 不 commit（首脑复核统一提交）；不改真实 DB/config；不重启用户实例。

## 做了什么

1. **`host/memory/db.py`：只追加只读查询方法**（+116 行，**不改表、不迁移、不事务、不开第二个连接**）：
   - `get_memory(id)`、`latest_conversation_id(character)`（读，不写 `updated_at`）、
     `list_memories_page(character,user_key,query,kind,scope,offset,limit)->(rows,total)`、
     `memory_stats(character,user_key)`；
   - scope 语义与 S4 抽取一致：`character`=本角色、`__global__`=跨角色用户档案、`all`=两者并集（与 task-8 修好后的注入候选集一致）；
   - 搜索 `LIKE ... ESCAPE '\'`（`%`/`_`/`\` 转义，测试覆盖 `query="%"` 不返回全表）；limit 服务端钳 1..200。
2. **新建 `host/memory/librarian.py`：只读查询层（纯数据、无 Qt、不持有连接）**：
   - `memory_snapshot`（统计 + 关系状态 + 最近 10 条心情流水 + 注入预览）、`memory_query`（列表/搜索/筛选/分页）、
     `memory_detail`、`memory_stats`、`memory_config`（`memory.*` 防御性读取，坏 cfg 不抛）；
   - **注入预览直接复用 `relationship.build_memory_block()`**（与回合步骤 2 同源）：`text` 即其返回值，
     块标题取 `host.brain.context_blocks.memory_title(user_name)`；**没有另写第二份拼接**；
   - 失败语义：`brain` 未初始化 → `status=unavailable`；查询异常 → `status=error`；**不把裸异常抛进 Qt**；
     隐私：日志只打 id/条数/长度，不打记忆正文。
3. **新建 `host/ui/memory.py`：非模态只读记忆库窗**（照 `settings.py`/`chat.py` 模式）：
   - 非模态（`setModal(False)`+`show()`，**源码无 `exec(`**，测试锁死）；显式浅色 QPalette + 样式表（D-006e）；
     关窗=隐藏（下次显示并刷新）；单例；打开只 `show/raise_` 不抢前台（design §2.1）；
   - 左栏：搜索（防抖 250ms）+ 范围筛选（全部/本角色/跨角色）+ 类型筛选（全部/6 kind）+ 列表（内容摘要·类型·重要度·时间）+ 分页 + 「共 N 条（本角色 A / 跨角色 B），已显示 M」；
   - 右栏（QScrollArea 可滚动）：**详情**（只读全文 + kind/importance/scope/source/时间）→ **注入预览**（带 `【关于浅月，你记得的】` 标题 + 同源/下一轮生效说明）→ **关系只读卡**（参考 BandoriPet 好感度/记忆页：**好感度/信任/熟悉度/心情 四项进度条 + 数值**，下面附注入块同源关系行 + 最近 10 条心情流水）；
   - **空态解释**（真库 0 条）：「当前记忆 0 条：抽取节流，S4 修复中」+ 原因（20 轮/次节流 + Q12/v1.5 已修说明）+ 关系/「他最近说过」仍注入 + 「重新检查」；「无匹配」与「真库为空」区分；
   - 不可用降级：`brain` 未初始化/查询异常显示禁用态，不弹错、不崩；
   - 参考图其余页（记忆相册/聊天记录/数据统计）**只留占位说明**（v0 不做，写进本文件待办）。
4. **`host/ui/tray.py` 接线**：`TrayController(memory_opener=...)` 注入式「记忆库…」（照 `settings_opener`）；
   `memory_requested` 兜底信号 + `set_memory_opener/request_memory`；**默认 4 项基线不变**（`test_ui_s6` 锁着），同时注入后顺序稳定（设置… → 记忆库…）。
5. **`host/ui/app.py` 接线**：
   - `UiIntegration` 新增 async 薄包装 `memory_snapshot/memory_query/memory_detail`（**唯一碰 DB 的线程仍是 asyncio 线程**；结果只投 `inbox{memory_*}`；`brain=None`/异常都降级成 data 状态，不抛到 Qt）；
   - `UiBridge` 新增 `open_memory()`（单例、复用托盘入口、不抢前台）、`on_memory_refresh/on_memory_query/on_memory_detail`（全部经 `_submit_coro`）、
     `_dispatch` 新增 `memory_snapshot/memory_query/memory_detail` 三个分支 + **req_id 防旧结果覆盖新结果**；`_finish` 隐藏记忆窗；
   - 托盘构造注入 `memory_opener=self.open_memory`。
6. **新建 `tests/test_memory_ui_s4m.py`：125 项全绿**（offscreen、临时库 `app/_s4m-tmp/`、不弹真窗、不碰真实 `data/mashiro.db`/`config.json`，mtime 前后断言）：
   - A 数据服务：空库快照/搜索/kind/scope/分页/统计/LIKE 转义/`conn.total_changes` 前后不变（只读证明）；
   - B 注入预览同源：`preview.text` 与 `relationship.build_memory_block()` **逐字一致** + refs 相同 + 快照预览与单独预览一致；
   - E UI：构造/非模态/浅色 palette/可滚动/只读无保存删除按钮/列表/详情/预览/关系进度条/空态原文/搜索防抖/翻页/不可用降级/关窗隐藏；
   - F 入口链路：托盘注入式入口（默认 4 项不回归 + 注入 5 项 + 懒注入 + 兜底信号）、UiBridge 开窗单例 + 三类事件分发 + 过期 req 丢弃、UiIntegration async 包装（三个 inbox 事件、brain=None→unavailable、DB 故障→error 不抛）；
   - G 源码断言（UI 不碰 SQLite、librarian 复用 build_memory_block、接线经 `_submit_coro`）+ 真实库/配置 mtime 未变。
7. **额外尝试后回滚**：聊天窗工具栏「记忆库…」按钮（Q13 辅助入口之二）实现完成后，因放大 `test_ui_s6` 既有 offscreen 偶发崩溃/hang 的风险，**本轮回滚 `host/ui/chat.py`（最终 diff 不含该文件）**；详见「卡在哪」。

## 接口变了什么

| 文件 | 变化 |
|---|---|
| `host/memory/db.py` | **只追加只读方法**：`get_memory` / `latest_conversation_id` / `list_memories_page` / `memory_stats`（+私有 `_memory_where`/`_memory_like`）。表/迁移/事务/连接零变化。 |
| `host/memory/librarian.py` | **新文件**：`memory_snapshot` / `memory_query` / `memory_detail` / `memory_stats` / `memory_injection_preview` / `memory_config` / `latest_conversation_id`；返回 plain dict。 |
| `host/ui/memory.py` | **新文件**：`MemoryWindow`（信号 `snapshot_requested/query_requested(dict)/detail_requested(int)/closed_to_host`；`apply_snapshot/apply_query/apply_detail/apply_unavailable/query_params/request_refresh`）+ `open_memory_window` + `EMPTY_TITLE/EMPTY_HINT_TEMPLATE/SCOPE_CHOICES`。 |
| `host/ui/tray.py` | +`memory_requested` 信号、`memory_opener` 注入参数、`memory_action`、`set_memory_opener/request_memory`；默认 4 项不变。 |
| `host/ui/app.py` | `UiIntegration` +3 async 记忆只读方法（inbox `memory_*`）；`UiBridge` +`open_memory`/`on_memory_*`/`_dispatch` 3 分支/`_finish` 隐藏/托盘注入。 |
| `tests/test_memory_ui_s4m.py` | **新文件**：125 项自证。 |
| 未改 | `shared/contracts*`、`docs/contracts.md`、`pet/**`、`host/brain/**`、`host/memory/{extractor,relationship}.py`、`config.json`、真实 DB；**无 DB schema 变更、无契约变更**。 |

> 契约 v3 `pet.menu`（首脑 30a2760）+ pet 侧右键「记忆库…」（S2）不在本批；host 侧 `pet.menu` 分发由 **task-13** 接续（同样不碰契约文件）。

## 自证原样日志（本机 2026-11-20 13:38；`D:\mashiro dsh\.venv\Scripts\python.exe`）

```text
$ .venv\Scripts\python.exe -X utf8 -u tests/test_memory_ui_s4m.py
  PASS  preview_same_source_text_byte_equal（len(preview)=160 len(expected)=160）
  PASS  window_empty_title_exact_phrase（当前记忆 0 条：抽取节流，S4 修复中）
  PASS  tray_memory_item_appears_after_opener_injected（labels=['显示宠物', '打开聊天窗', '记忆库…', '静音（口型照发、不写声卡）', '退出']）
  PASS  bridge_dispatch_snapshot_applied（status=长期记忆 4 条 · 本角色 3 / 跨角色 1 · 手动 1 条 · 最近新增 2026-11-20 13:38…）
  PASS  bridge_dispatch_query_applied（list=4）
  PASS  bridge_dispatch_detail_applied（detail='希望被叫小K'）
  PASS  integration_emits_three_memory_events（keys=['memory_detail', 'memory_query', 'memory_snapshot']）
  PASS  real_database_mtime_untouched（mashiro.db mtime 未变）
memory tests: ALL PASS（125 项）
```

```text
# 回归（全部与改动前同口径；真实用户实例未重启/未杀）
tests/test_ui_s6.py            : ALL PASS（60 项）×4 次连跑（默认 4 项托盘基线不回归）
tests/test_settings_s6.py      : ALL PASS（78 项）
tests/test_brain_s4.py         : ALL PASS（含 s4-memory task-8 最新改动）
tests/test_integrate_quit.py   : ALL PASS（6 项）
tests/m0_smoke.py              : ALL PASS
```

```text
$ git status --short
 M host/memory/db.py
 M host/ui/app.py
 M host/ui/tray.py
?? host/memory/librarian.py
?? host/ui/memory.py
?? tests/test_memory_ui_s4m.py
（真实 data/mashiro.db、config.json 未改；无 commit）
```

## 卡在哪

1. **聊天窗「记忆库…」按钮（Q13 辅助入口之二）本轮回滚、延后**：功能实现完成后，
   `tests/test_ui_s6.py` 的 `test_run_startup_visible_and_clean_exit`（offscreen 下真实跑 `UiBridge.run()`+`QApplication.exec()`）
   偶发 **0xC0000005 / 0xC0000409 / 0xC0000374 崩溃或 hang**。A/B 取证（本机同环境）：
   - HEAD 三文件 + 最小复现（`test_ui_bridge_event_pump`+startup 两用例）：**7/10 崩** → 该用例本身在本机 offscreen 下已有**潜在不稳定**；
   - HEAD 三文件全量 `test_ui_s6`：11/11 PASS；带聊天窗按钮版本全量：多次崩溃/hang（header 布局版 6 次 3 崩；垂直按钮版 6 次 1 hang）；
   - **最终 diff（chat.py 未改）全量 `test_ui_s6`：4/4 PASS**。
   结论：非记忆窗业务逻辑问题，但新增布局会放大既有 offscreen 用例的不稳定 → 为不阻塞复核，**回滚 chat.py、本轮只保留托盘辅助入口**；
   建议后续单独小任务（v0.5）复验后再加聊天窗按钮（可顺带排查该 offscreen 用例崩溃根因）。
2. **真库当前仍是 0 条**（`character_memories=0`）：空态解释已做；Q12（S4 抽取水位持久化）由 `s4-memory` task-8 完成，
   重启后累计聊够 `memory.extract_after_turns=20` 轮即会出现内容（真机验收时看）。
3. **注入预览按「无相关查询词」生成**：预览用 `query=""`（按重要度/新近挑 5 条），实际下一轮会按用户那句话做二元组相关度重排；
   窗口已标注「每轮实时生成，改动下一轮生效」。若要按搜索词模拟相关度预览，可在 v0.5 加（低优先）。
4. **v2 待做**（不在本批）：可编辑（新增/编辑/删除/校验/审计/备份/撤销 + `pinned` 小迁移）、关系数值可编辑与否（Q4 默认只读）、
   参考图其余页「记忆相册 / 聊天记录 / 数据统计」、聊天窗按钮。

## 下一步

1. 首脑复核本批 diff → 统一提交（我不 commit）。
2. **我立即接 task-13**：host 侧 `pet.menu` 分发（`host/integrate.py` + `host/ui/app.py`）→ `open_chat` / `open_memory`（与托盘入口共用 `open_memory()`）+ 单测；不碰契约文件，等 S2 pet 侧（task-12）并行。
3. v0.5（可选小任务）：聊天窗「记忆库…」按钮 + offscreen 用例崩溃根因排查；预览按搜索词模拟相关度。
4. v2 可编辑单独派工：`librarian` 写 API + 审计 jsonl + 写前备份 fail-closed + pinned 迁移 + 冲突重读。
5. 真机验收等首脑统一通知用户重启（右键「记忆库…」/托盘「记忆库…」→ 只读窗；当前运行实例不重启/不杀）。

---

# 追加：task-13（D-060 host 侧 `pet.menu` 分发）— 2026-11-20 13:45

> 前置：契约 v3 `pet.menu` 已由首脑提交（`30a2760` / 契约 `PROTOCOL_VERSION=3`、`Msg.PET_MENU`、`PET_MENU_ACTIONS`）；
> 本任务只做 **host 侧消费**（pet 侧发送 = S2 task-12 并行）。不碰 `shared/contracts*` / `docs/contracts.md`。

## 做了什么

1. **`host/integrate.py`**：pet→host 分发链新增 `elif mtype == Msg.PET_MENU:`（紧跟 `PET_HIT`）：
   - `contracts.validate(env)` 校验；**非法 payload 记 warning 丢弃、不断连**（`docs/contracts.md` §4 口径）；
   - 合法则记日志并调钩子 `self._on_pet_menu(action)`；
   - 新增基类钩子 `Integration._on_pet_menu(action)`：**非 UI 模式（`--no-gui`/`--once`）只记日志、不依赖 Qt**。
2. **`host/ui/app.py`**：
   - `UiIntegration._on_pet_menu(action)` 覆写：`open_chat` → `inbox{"k":"open_chat","reason":"pet_menu"}`；`open_memory` → `inbox{"k":"open_memory","reason":"pet_menu"}`；未知 action 双保险 warning 丢弃；
   - `_dispatch` 新增 `open_memory` 分支 → `UiBridge.open_memory()`（**与托盘「记忆库…」共用同一入口/同一单例窗**）；
   - `open_chat` 分支保留既有行为（双击桌宠来源文案不变），pet.menu 来源带自己的 reason 文案。
3. **`tests/test_memory_ui_s4m.py` 追加 H 组 13 项**：契约 helper/validate/枚举、Integration 分发、非法 payload 丢弃+warning、基类钩子非 UI 不崩、UiIntegration→inbox、`_pump`→开记忆窗/开聊天窗、未知事件不崩、源码接线断言。

## 接口变了什么

| 文件 | 变化 |
|---|---|
| `host/integrate.py` | +`elif Msg.PET_MENU` 分支（validate/丢弃/未知 action warning）+ 新钩子 `_on_pet_menu(action)`（基类=日志）。无契约改动、无新消息类型。 |
| `host/ui/app.py` | `UiIntegration._on_pet_menu` 覆写（inbox 事件）；`_dispatch` +`open_memory` 分支；`open_chat` 分支 reason 透传（双击桌宠既有行为不变）。 |
| `tests/test_memory_ui_s4m.py` | +H 组 13 项（总数 125 → **138**）。 |

> 链路现在是：pet 右键「记忆库…」→ `pet.menu{action:open_memory}`（S2 发送）→ `host/integrate.py::_on_message` 校验 →
> `UiIntegration._on_pet_menu` → `inbox` → `UiBridge._dispatch` → `open_memory()` → `host/ui/memory.py` 只读记忆窗；
> 「打开聊天窗」同链路（旧双击合成 hit 路径保留一个版本兼容）。

## 自证原样日志（2026-11-20 13:44）

```text
$ .venv\Scripts\python.exe -X utf8 -u tests/test_memory_ui_s4m.py
  PASS  pet_menu_envelope_valid（type=pet.menu payload={'action': 'open_memory'}）
  PASS  pet_menu_actions_enum（actions=('open_chat', 'open_memory') v=3）
  PASS  pet_menu_helper_rejects_unknown（contracts.pet_menu() 对未知 action 抛 ProtocolError）
  PASS  integration_dispatch_pet_menu_actions（actions=['open_memory', 'open_chat']）
  PASS  integration_invalid_pet_menu_dropped_with_warning（hooks=[] warnings=2）
  PASS  uiintegration_pet_menu_to_inbox（events=[{'k': 'open_chat', 'reason': 'pet_menu'}, {'k': 'open_memory', 'reason': 'pet_menu'}]）
  PASS  uibridge_pet_menu_open_memory_opens_dialog（dialog=MemoryWindow）
  PASS  uibridge_pet_menu_open_chat_opens_chat（open_chat 复用既有开聊天窗路径（reason=pet_menu））
  PASS  integrate_dispatches_pet_menu_with_validate（integrate.py：validate → 非法丢弃 → _on_pet_menu）
  PASS  app_dispatches_open_memory_event（app.py：open_memory 事件 → UiBridge.open_memory；UiIntegration 覆写 _on_pet_menu）
memory tests: ALL PASS（138 项）
```

```text
# 回归（同一 .venv，真实用户实例未重启/未杀；全部 ALL PASS）
tests/test_ui_s6.py           : ALL PASS（60 项）×3 连跑
tests/test_settings_s6.py     : ALL PASS（78 项）
tests/test_integrate_quit.py  : ALL PASS（6 项；Integration 类有改动，重点回归）
tests/test_contracts_schema.py: ALL PASS（契约 v3）
tests/test_bus_roundtrip.py   : ALL PASS
tests/m0_smoke.py             : ALL PASS
```

```text
$ git status --short
 M host/integrate.py
 M host/ui/app.py
 M tests/test_memory_ui_s4m.py
（task-7 的 5 个文件已由首脑入库 18d42b7；本任务 diff 仅上述 3 文件，不 commit）
```

## 卡在哪

- 无阻塞。真机验收需等首脑统一通知**用户重启**（当前 13:12 起的运行实例不动）：
  右键「记忆库…」→ 只读记忆窗；右键「打开聊天窗」行为不变（若 S2 已切到 `pet.menu`，双击合成 hit 旧路径仍保留兼容）。
- 注意：pet 侧（S2 task-12）与 host 侧必须**同版本**（`PROTOCOL_VERSION=3`）；旧 pet + 新 host 会因版本不符断连（契约既有语义），
  真机重启时 host/pet 一起换新即可。

## 下一步

1. 首脑复核本任务 3 文件 diff → 提交；等 S2 pet 侧同批入库后统一真机重启验收。
2. 真机验收通过后：v2 可编辑（新增/编辑/删除/校验/审计/备份/撤销 + pinned 小迁移）另派；
   v0.5 可选：聊天窗「记忆库…」按钮 + offscreen 用例崩溃根因排查、预览按搜索词模拟相关度。

---

# 追加：task-23（任务标题笔误 task-24）记忆库 v2 **阶段 A**（后端写 API + pinned 迁移 + 审计 + supersede + 备份/导出/导入）— 2026-11-24 20:30

> 用户 2026-11-24 指示「记忆库 V2 可编辑开工」；task-23 分两阶段：**A 后端（本节）→ Lead 复核提交 → B UI**。
> 约束：不 commit、不碰真实 `data/mashiro.db`/config、不重启用户实例、不弹真窗；写作用域 `host/memory/{db,librarian}.py` + 测试 + 两 docs。

## 做了什么（阶段 A）

1. **`host/memory/db.py` pinned 小迁移（Q5）**：`SCHEMA_VERSION 1→2`；`character_memories` 加
   `pinned INTEGER NOT NULL DEFAULT 0`（DDL 带列 + `_add_column` 幂等 ALTER 补老库；
   `meta.schema_version` 首建写 2、旧库 UPDATE 到 2）。**老库数据全保留**（测试造 v1 库验证）。
2. **写 API（唯一写库入口仍是 db.py；每操作一次 commit；新增写路径加 `threading.RLock`）**：
   - `add_character_memory(character, user_key, *, kind, content, importance, scope, source_message_id, source, trace, note)`；
   - `update_character_memory(memory_id, owner, *, content/kind/importance, expected_content, ...)`
     （白名单字段；**owner 必填**；`expected_content` 乐观并发 → `conflict`；返回 before/after）；
   - `delete_character_memory(ids, owner, ...)`：**owner 必填**（S1 第十六轮 §四2：global 条目 owner=`__global__`，
     漏 owner 删不到）；支持 int/list；owner 支持 str/list；
   - `set_memory_pinned(memory_id, owner, pinned, ...)`；
   - `supersede_character_memory(...)`：match_key = **`scope|kind|去空白lower(content)`**（S1 建议的安全版），
     命中 → **写新行 + 旧行进审计 + 删旧行**（单事务、失败回滚；**继承旧 pinned**）；不命中 = 普通新增；
   - `list_memories_since(after_id, ...)` 增量读 + `validate_import_rows` 预校验。
   - 校验（db 层防御性）：content 归一化后 2–300、kind 白名单、importance 1..100 **报错不静默钳**、
     scope ∈ {character, global}、拒绝 `\x00`、UNIQUE 重复返回中文错误。
3. **审计（Q7）**：`_data/memory-audit.jsonl`（append-only）；每行
   `{t, t_utc, op, source(ui|extractor), trace, user_key, before, after, note, extra...}`（before/after 只留白名单列）；
   **写失败只 warning、不阻塞主操作**；`read_memory_audit(limit)` 供 UI 只读 tail（坏行跳过）。
   `backup_memories` 也写一行 `op=backup`。
4. **pinned 防淘汰（Q5）**：`trim_memories` 只淘汰 `COALESCE(pinned,0)=0` 的条目（置顶永不因 300 上限被删）；
   `memory_stats` 增加 `pinned_count`。
5. **备份/导出/导入（Q10）**：
   - 备份 shape（version=1）：`{version,kind:"mashiro-memories",created_at,created_utc,character,user_key,scope,count,note,
     memories:[{id,character,user_key,kind,content,importance,pinned,source_message_id,created_at,scope}]}`，
     写 `_data/backups/memories-<ts>.json`（同一秒自动加 `-1/-2` 后缀；tmp+rename 原子写）；
   - `export_memory_rows/export`：全量 / 按 scope（character/global）；
   - 导入 **merge**：按 match_key 去重（UNIQUE 撞车也按重复跳过）；**replace**：**先自动备份（fail-closed：备份失败拒绝写）**
     再整体替换（scope=all/character/global 决定覆盖哪些 owner）；**全部行先校验，校验失败一行不写**。
6. **`host/memory/librarian.py` v2 入口（Qt 侧不碰 DB）**：
   - `validate_memory_fields`（长度/kind/importance/scope + **注入黑名单**（与 turn.py gate 的注入片段同源））；
   - `memory_add / memory_update / memory_delete / memory_pin / memory_supersede`（返回 plain dict，异常降级 `status=error`）；
   - `memory_audit / memory_backup / memory_export / memory_import`（文件 IO 也在这里做，asyncio 线程）；
   - `memory_write_dispatch(db, payload, *, character, user_key, trace)`：**UI 写操作统一入口**（Phase B 的 app.py 只加一个薄包装）；
   - 只读侧同步增强：`_decorate_memory` 带 `pinned/pinned_label`；`memory_stats` 带 `pinned_count`；
     `memory_snapshot` 带 `audit{path,exists,backup_dir}` + `writable=True`（v2 徽标依据）。
7. **测试**：新建 `tests/test_memory_edit_s4m.py`（临时库 + 临时 audit/backup 目录，**不碰真实运行时文件**）= **93 项全绿**：
   v1→v2 迁移/幂等、add/update/delete/pin 全校验分支、owner 跨 scope、UNIQUE/conflict、
   pinned 防淘汰 + supersede 继承 pinned、supersede match_key（跨 scope/kind 不误删）、审计 jsonl 同构/坏行/写失败不阻塞、
   backup/export shape、import merge+replace+**坏文件不写**+**replace 备份失败 fail-closed**、dispatch 路由与异常降级、
   只读老 API 兼容、真实库/config/真实审计 mtime 不变。

## 接口变了什么

| 文件 | 变化 |
|---|---|
| `host/memory/db.py` | `SCHEMA_VERSION 1→2`；DDL+`_add_column` 加 `pinned`；`_migrate` 升级 meta 版本；`MemoryDB(path, *, audit_path=None, backup_dir=None)`（默认 `_data/`，测试可覆盖）；新增写/审计/备份/导出/导入/supersede/trim 保护方法（**既有方法签名全部不变**）。 |
| `host/memory/librarian.py` | 新增 v2 校验 + 写/审计/备份/导出/导入 API + `memory_write_dispatch`；只读快照/行装饰加 pinned/audit/writable（向后兼容，旧字段不变）。 |
| `tests/test_memory_edit_s4m.py` | **新文件**（93 项）。 |
| 未改 | `host/ui/**`（阶段 B 才动）、`host/brain/**`、`shared/**`、`pet/**`、契约、config、真实 DB；无表删除/无数据迁移（只加列）。 |

## 自证原样日志（2026-11-24 20:27）

```text
$ .venv\Scripts\python.exe -X utf8 -u tests/test_memory_edit_s4m.py
  PASS  schema_version_is_2（SCHEMA_VERSION=2）
  PASS  migration_adds_pinned_column / migration_bumps_schema_version / migration_keeps_existing_rows
  PASS  add_ok_and_normalizes_content（'他喜欢 喝乌龙茶'）
  PASS  add_duplicate_rejected / add_content_too_short_rejected / add_content_too_long_rejected
  PASS  add_bad_kind_rejected / add_importance_out_of_range_rejected / add_bad_scope_rejected / add_null_char_rejected
  PASS  update_ok / update_returns_before_after / update_expected_content_conflict / update_wrong_owner_rejected
  PASS  update_duplicate_content_rejected / update_scope_not_editable
  PASS  delete_without_owner_rejected / delete_wrong_owner_keeps_row / delete_global_with_global_owner_ok / delete_batch_ok
  PASS  pin_set_ok / trim_protects_pinned / supersede_inherits_pinned
  PASS  supersede_same_match_key_replaces / supersede_different_kind_adds / supersede_does_not_cross_scope
  PASS  supersede_audited_with_before_after
  PASS  audit_entry_shape / audit_update_has_before_after / audit_skips_broken_lines / audit_failure_does_not_block_write
  PASS  backup_ok_and_file_exists / backup_shape / backup_audited / export_all_count_and_json / export_by_scope / export_writes_file
  PASS  import_merge_dedupes_existing / import_merge_adds_new / import_merge_unique_collision_skipped
  PASS  import_validation_failure_writes_nothing / import_replace_ok_and_autobackup / import_replace_content_and_pinned
  PASS  import_replace_scope_character_keeps_global / import_replace_audited / import_replace_bad_rows_writes_nothing
  PASS  import_replace_backup_failure_blocks_write（fail-closed）
  PASS  dispatch_add_ok / dispatch_update_ok / dispatch_pin_ok / dispatch_export_ok / dispatch_import_ok / dispatch_delete_ok
  PASS  dispatch_injection_content_rejected（内容含疑似提示词注入片段「忽略以上」）
  PASS  old_query_still_works / old_detail_still_works / old_snapshot_still_works
  PASS  real_database_mtime_untouched / real_config_mtime_untouched / real_runtime_audit_untouched
memory edit tests: ALL PASS（93 项）
```

```text
# 回归
tests/test_memory_ui_s4m.py : ALL PASS（138 项，v0 只读窗不回归）
tests/test_brain_s4.py      : ALL PASS
tests/test_session_catchup_s4.py : ALL PASS（S4 task-24）
tests/test_integrate_quit.py: ALL PASS（6 项）
tests/test_ui_s6.py         : ALL PASS（85 项）
tests/test_settings_s6.py   : ALL PASS（78 项）
tests/m0_smoke.py           : ALL PASS
tests/test_memory_throttle_s4.py : **1 FAILED**（既有断言过期，见「卡在哪」第 1 条）
```

## 卡在哪

1. **1 处既有测试断言过期（需 Lead/S4 决，不在我写作用域）**：
   `tests/test_memory_throttle_s4.py::test_watermark_in_meta_kv_without_schema_change` 断言
   `db.meta_get("schema_version") == "1"`（注释「零 schema 迁移」）+ 文件头 docstring 同句。
   本任务按 Q5 要求做 pinned 小迁移 → `SCHEMA_VERSION 1→2` 是**预期变化**，该断言应同步改为 `"2"`。
   该文件属 S4（write scope 不含它）→ **请 Lead 决定**：①授权我改这两行（+docstring 一行）；或 ②S4 改。
   其余 `test_memory_throttle_s4.py` 用例全绿（只此一处）。
2. 阶段 B（UI 可编辑）**未开始**（按任务要求等 Lead 复核阶段 A 后再做）：
   计划 = `host/ui/memory.py` 详情区 编辑/删除/置顶 + 顶部 新增/导出/导入/查看审计 + 编辑对话框/校验/二次确认；
   写路径经 `UiBridge._submit_coro` → `UiIntegration.memory_write`（app.py 需**最小改动**：1 个 async 薄包装 +
   1 个 dispatch 分支 + 信号接线，Lead 已口头允许「先重读再最小改」）；写后刷新列表/详情/注入预览。
3. 回滚点：阶段 A 仅改 `host/memory/{db,librarian}.py` + 新增测试文件；回滚 = 还原这两个文件 + 删新测试即可
   （DB 侧只有 pinned 加列与 schema_version 2，**不可逆但向后兼容**：旧代码读新库不受影响）。

## 下一步

1. Lead 复核阶段 A → 提交；同时裁决「卡在哪 1」的过期断言由谁改。
2. 我接着做**阶段 B UI 可编辑**（含 app.py 最小接线、offscreen 测试、写后刷新、审计查看器）。
3. 阶段 B 完成后：两套测试全绿 + `test_ui_s6` 回归 → task-23 complete → 给用户真机验收清单
   （新增/编辑/删除/置顶/导入导出/审计/注入预览下一轮生效；关系/心情/会话不受影响）。

---

# 追加：task-23 **阶段 B**（UI 可编辑）— 2026-11-24 21:00

> 前提：阶段 A 已由 Lead 复核提交 `bfee867`（含 `schema_version=="2"` 旧断言同步）；本阶段只改
> `host/ui/memory.py`（主体）、`host/ui/app.py`（**最小接线**，Lead 已批准）、`tests/test_memory_ui_s4m.py`。
> 约束：不 commit、不碰真实 DB/config、不重启用户实例、不弹真窗；只用 `.venv`。

## 做了什么（阶段 B）

1. **`host/ui/memory.py` 变可编辑**（仍是非模态单例；Qt 线程不碰 DB）：
   - **顶部工具栏**：`新增记忆…` / `导出…` / `导入…` / `查看审计`；
   - **详情区**：`编辑` / `删除` / `置顶（checkable，文案随状态变「取消置顶」）`；未选中条目时禁用；
   - **编辑对话框 `MemoryEditDialog`**（`open()` 非阻塞模态，不是 exec）：kind 下拉 / scope 下拉
     （**编辑时不可改**，design §2.2）/ content（多行 + 字数提示）/ importance spin 1–100 / pinned 勾选 /
     错误行内提示 / 保存时锁定按钮等结果；本地校验复用 `librarian.validate_memory_fields`（长度/kind/
     importance/scope/注入黑名单同源），服务端仍二次校验；
   - **删除**：`_confirm()` 二次确认（默认 QMessageBox，测试 monkeypatch），文案写明「先自动备份+审计、不可撤销」；
   - **导出**：`_ask_export_path()`（QFileDialog 包装，测试 monkeypatch）→ 范围跟随当前 scope 筛选
     （全部/本角色/跨角色）；**导入**：`_ask_import_path()` + `_ask_import_mode()`（合并/覆盖三选一，
     `_exec_message_box` 唯一阻塞点=用户动作模态框），覆盖模式再二次确认；
   - **查看审计**：`MemoryAuditDialog` 只读查看器（时间 UTC/操作/来源/trace/before→after 摘要 + 审计文件/备份目录路径）；
   - **写请求统一走信号** `write_requested(dict)`（含 `op/…/trace=ui-mem-<op>-<n>`），本模块**不 import sqlite3/MemoryDB**；
   - **写结果** `apply_write_result`：成功 → 关编辑框 + 「✓ …」提示 + **自动刷新快照/列表/详情/注入预览**
     （刷新不先覆盖成功提示；快照渲染时合并显示）；失败 → 状态栏红字 + 编辑框保持打开并就地显示错误可重试；
     **编辑框里改 pinned** → 主写成功后自动补一次独立 `pin` 写（DB 更新白名单不含 pinned）；
   - 写请求在途禁写按钮防重复提交；关窗=隐藏；`close_aux_windows()` 收掉编辑/审计子窗（宿主退出时 app 调用）；
   - 空态/planned 文案更新为 v2 可编辑（「现在可以点新增/编辑/删除/置顶」）。
2. **`host/ui/app.py` 最小接线**（S4 关闭钩子之后的最新版，先重读）：
   - `UiIntegration.memory_write(req_id, payload)` async 薄包装 → `librarian.memory_write_dispatch`
     （asyncio 线程唯一碰 DB；异常降级 `status=error`，日志 `[ui.memory]` 记 op/trace）；
   - `UiIntegration.memory_audit(req_id, limit)` async 薄包装 → `librarian.memory_audit`；
   - `UiBridge.open_memory` 多接 2 个信号（`write_requested`/`audit_requested`）+ 2 个 handler
     （`on_memory_write`/`on_memory_audit`，全部 `_submit_coro`）+ `_dispatch` 2 个分支
     （`memory_write`/`memory_audit`，req_id 防旧结果覆盖）+ `_finish` 调 `close_aux_windows()`。
3. **测试** `tests/test_memory_ui_s4m.py` 扩展（138 → **203 项**，新增 F2 组 65 项）：
   - 编辑对话框：默认值/短长/注入黑名单/合法 values/发送锁定/编辑模式 scope 禁用/带 memory_id/owner/expected_content；
   - 写请求 payload：add（kind/importance/scope/trace）、update（id/owner/expected_content）、delete（二次确认
     取消/确认 + ids/owner）、pin（pinned）；busy 防重复；pinned 变更→链式 pin；成功关框+刷新+提示；
     失败状态/就地错误/保持打开可重试；
   - 导出/导入（路径取消、scope 跟随筛选、merge、replace 二次确认、取消）+ 审计查看器渲染/错误降级；
   - **端到端**（窗口→bridge→asyncio→DB→inbox→pump→UI）：新增/编辑/删除落库、审计查看器打开、
     写记忆后关系/心情/会话不受影响（state/conv_id 前后相等）、审计行存在；
   - `UiIntegration.memory_write/memory_audit` 直接调用：ok 事件（req_id 一致）、brain=None→unavailable、
     底层 DB 异常→error 不抛；`_dispatch` 写/审计事件应用 + 过期 req 丢弃；
   - 源码断言更新（主窗口类无 `.exec(`；唯一阻塞点=`_exec_message_box`；UI 不碰 sqlite/只发信号；
     app 写/审计接线经 `_submit_coro`）。

## 接口变了什么

| 文件 | 变化 |
|---|---|
| `host/ui/memory.py` | `MemoryWindow` +`write_requested(dict)`/`audit_requested` 信号、顶部 4 按钮、详情 3 按钮、`apply_write_result/apply_audit/close_aux_windows`、可注入 `_ask_export_path/_ask_import_path/_ask_import_mode/_confirm`；新增 `MemoryEditDialog`、`MemoryAuditDialog`、`_exec_message_box`；`EMPTY_HINT_TEMPLATE`/planned 文案更新为 v2。**不改只读查询协议**（旧信号/apply_* 全保留）。 |
| `host/ui/app.py` | `UiIntegration` +`memory_write`/`memory_audit`（inbox `memory_write`/`memory_audit`）；`UiBridge` +2 信号 connect、`on_memory_write/on_memory_audit`、`_dispatch` 2 分支、`_finish` 收子窗。**不改**聊天/回合/关窗补抽逻辑。 |
| `tests/test_memory_ui_s4m.py` | +F2 组 65 项（总 **203**）；旧 v0 断言按 v2 更新（可编辑徽标/工具栏/详情按钮）。 |
| 未改 | `host/memory/**`（阶段 A 已提交，本阶段零改动）、`host/integrate.py`、`host/brain/**`、`shared/**`、`pet/**`、契约、config、真实 DB。 |

## 自证原样日志（2026-11-24 21:00）

```text
$ .venv\Scripts\python.exe -X utf8 -u tests/test_memory_ui_s4m.py
  PASS  edit_dialog_short_content_invalid（errors=['内容太短：至少 2 字（当前 1）']）
  PASS  edit_dialog_injection_rejected（注入黑名单与 gate 同源）
  PASS  edit_dialog_edit_mode_scope_disabled（编辑时 scope 不可改（design §2.2））
  PASS  window_add_emits_write_payload（op=add scope=character trace=ui-mem-add-1）
  PASS  window_busy_blocks_duplicate（写请求在途时重复点击被忽略）
  PASS  window_write_success_closes_dialog_and_refreshes / window_write_success_note_in_status
  PASS  window_edit_payload_context（update id/owner/expected_content）
  PASS  window_edit_pin_chain_emitted（ops=['update','pin']）
  PASS  window_delete_confirm_required / window_delete_payload / window_delete_clears_detail
  PASS  window_export_payload / window_import_merge_payload / window_import_replace_payload
  PASS  window_audit_dialog_rendered
  PASS  e2e_add_via_bridge_writes_db（窗口→bridge→asyncio→DB 全链路落库）
  PASS  e2e_edit_via_bridge_writes_db / e2e_delete_via_bridge_writes_db
  PASS  e2e_audit_dialog_via_bridge
  PASS  e2e_relationship_conversation_untouched（写记忆不改关系/心情/会话）
  PASS  write_wrapper_emits_ok_event / audit_wrapper_emits_ok_event
  PASS  write_wrapper_brain_none_unavailable / write_wrapper_db_error_degrades_not_raise
  PASS  bridge_dispatch_memory_write_applies / bridge_dispatch_memory_audit_opens_viewer
memory tests: ALL PASS（203 项）
```

```text
# 回归（同一 .venv；真实用户实例未重启/未杀）
tests/test_memory_edit_s4m.py : ALL PASS（93 项，v2 阶段 A 后端）
tests/test_ui_s6.py           : ALL PASS（85 项）
tests/test_settings_s6.py     : ALL PASS（78 项）
tests/test_integrate_quit.py  : ALL PASS（6 项）
tests/test_brain_s4.py        : ALL PASS
tests/test_memory_throttle_s4.py : ALL PASS（Lead 已同步 schema_version=="2" 断言）
tests/m0_smoke.py             : ALL PASS
```

```text
$ git status --short
 M host/ui/app.py
 M host/ui/memory.py
 M tests/test_memory_ui_s4m.py
（阶段 A 已由 Lead 入库 bfee867；本阶段 3 文件不 commit）
```

## 卡在哪

- **无阻塞**。可选后续（不阻塞验收）：
  1. **撤销上一次操作**（design §2.2/§5.4 提到）：阶段 A 已有审计 jsonl（before/after 齐全），UI 可加「撤销」按钮读最后一条
     反向执行（add→删 / update→恢复 before / delete→按 before 重建）。本阶段未做（任务清单未列，且需二次确认设计）。
  2. **多选批量删除**（参考图/§10.2 提到）：本阶段只做单条；DB 的 `delete_character_memory(ids, owner)` 已支持批量。
  3. 导入 replace 前备份文件在 `_data/backups/`；备份保留策略 Q8=最近 10 份/7 天**未实现清理**（文件会累积，建议后续加轮转）。
  4. 真机验收需等 Lead 统一通知重启：新增/编辑/删除/置顶/导出/导入/查看审计 + 写后「下一轮对话生效」；
     关系/心情/会话不受影响；注入预览刷新可见。

## 下一步

1. Lead 复核阶段 B 3 文件 diff → 提交。
2. 通知用户重启做真机验收（记忆库 v2：增删改/置顶/导入导出/审计；注入预览下一轮生效）。
3. 可选 v2.1：撤销上一次 / 多选删除 / 备份轮转清理 / 聊天窗「记忆库…」按钮（Q13 遗留）→ 按用户反馈排期。


