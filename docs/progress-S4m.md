# progress-S4m · 记忆库（右键「记忆库…」）架构提案（task-5）

已读 task-5 + `HANDOVER-LEAD.md` §A + `progress-S4.md` + `directive-S4.md` + `TASKS.md`（P4/S4 卡）+ `contracts.md` v2 + `host/memory/**` + `host/ui/**` + `pet/window.py` / `pet/bridge.py` / `pet/main.py` @ 2026-11-20 12:44；执行 task-5（只写架构，不写码/不改 DB/不 commit）。
交付：`docs/design-memory-library.md`（本文件为过程记录，可选）。

## 做了什么

- **现状盘点**（证据在 `design-memory-library.md` §1 + 附录 A/B）：
  - 双进程/总线/Qt 全在 host/DB 唯一写入口 `host/memory/db.py`/线程模型（Qt↔asyncio 桥）/契约 v2 冻结（20 类型）——这些都写成「设计约束」。
  - memory 数据模型 8 表 + `character_memories` 条目/`__global__` scope/`manual` kind 预留、抽取器闸门与 `outdated`、注入函数 `relationship.build_memory_block()`、现有读写 API 清单与缺口（无 `get_memory`/分页/update）。
  - 真库**只读**快照（`file:...?mode=ro`，未写、未重启用户实例）：`journal_mode=wal`、`schema_version=1`、`messages=167`、**`character_memories=0`**、`relationship_states=1`（mashiro/__default__ 52/83/81 calm24）、`mood_events=81`、`turn_traces=86`（`memory_refs_json` 全空）。
  - pet 右键菜单 4 项实现 + D-050/D-051 合成 hit 链路；host 双击开窗判定；托盘/设置窗注入式入口先例；测试基线（tray 4 项、非模态、临时库、offscreen）。
- **UX 分期**：v1 只读（列表/搜索/筛选/详情/**注入预览**/关系心情卡/空态解释；右键「记忆库…」+ 托盘/聊天辅助入口）→ v2 可编辑（新增/编辑/删除/校验/审计/备份/撤销/（拍板后）pinned）→ v3（立即整理/热度/导出/多角色）。
- **入口链路 4 方案对比**（A 契约 v3 `pet.menu`；B D-051 合成 hit 标记 `button="menu:*"`；C host 侧托盘/聊天入口；D pet 进程自建只读窗）+ 对比表 + 推荐：**A 为目标、C 必做辅助、B 仅只读过渡、D 不推荐**。
- **后端 API 草案**：`host/memory/librarian.py` + `UiIntegration.memory_*()` 薄包装 + `MemoryWindow`；v1 只读 API/需补的 DB 只读方法；v2 写 API + 零 DB 迁移落点（UPDATE 现有表 + `memory-audit.jsonl` + `data/backups/` 的 `Connection.backup()`）。
- **并发/一致性**：指出**现状已存在并发写点**（`extractor.run_async` 走 `asyncio.to_thread`），建议 v2 写前给 `MemoryDB` 加 `threading.RLock`（或抽取回投 asyncio）；WAL 语义；**缓存结论：记忆每轮实时读库，编辑天然下一轮生效，无失效机制；LLM 前缀缓存不受影响**。
- **安全/权限/回滚**：写路径唯一（host asyncio 线程）、编辑不影响人设/system、注入正文长度+黑名单、备份 fail-closed、审计+撤销、冲突（写前重读/conflict）、隐私（日志不打正文）。
- **S4 衔接**：复用 kind=manual、注入函数同源、outdated 交互；发现并记录两条 S4 现状问题（抽取水位不持久→短会话永不提炼；`build_memory_block` 只按 user_key 过滤→多角色时会混入其它角色记忆），建议 S4 后续修。
- **测试/验收**：临时库/offscreen/不碰真库；6 组测试矩阵（数据服务/注入预览同源/写保护/并发/UI/入口链路）；回归清单；v1/v2/v3 三档验收标准。
- 待拍板 **Q1–Q14** 清单（含建议默认）。

## 接口变了什么

**零代码改动**（本任务纯文档）：`shared/**`、`host/**`、`pet/**`、`tests/**`、DB、config 全部未动；唯一写盘文件 = `docs/design-memory-library.md`（+ 本 progress）。

## 自证输出（原样）

```text
# 真库只读快照（mode=ro；用户实例 12:35 起在跑，未重启/未写入）
journal: wal
meta: [{"key": "schema_version", "value": "1"}]
conversations {"c": 1}    messages {"c": 167}
character_memories {"c": 0}          ← 长期记忆为空
relationship_states {"c": 1}         ← mashiro/__default__ 52/83/81 calm(24)
mood_events {"c": 81}     turn_traces {"c": 86}
traces with memory_refs {"c": 0}     ← 从未注入过记忆条目
msgs_role: user 81 / assistant 86    msgs_src: text 81 / brain 81 / proactive 5
```

```text
# 工作区（写完后）
$ git status --short
?? docs/design-memory-library.md
?? docs/progress-S4m.md
（另 s2-carrier 的 pet/** 改动同时存在，与本任务无关）
```

## 卡在哪（无阻塞，但需要决策）

1. **Q1 契约是否升 v3** 是入口链路的开关（A 需用户同意 + Lead 主刀 `shared/contracts.py`）；B 零契约但语义 hack 且已有 D-050/D-051 三次代价。
2. **Q2 v1 只读 vs 直接可编辑**：用户原话要「可查看和编辑」，但建议先只读上线验收再编辑（降风险）。
3. **Q12 抽取节流**：真库记忆为 0 的根因是 `_turn_index` 进程内计数 + `extract_after_turns=20`（短会话永不提炼）；不修的话记忆库 v1 会长期「空窗」（UI 已设计空态解释，但建议 S4 后续修）。
4. **Q5 手动条目防淘汰**需要一次小 DB 迁移（`pinned` 列）；不拍板则 v2 零迁移但手动记忆可能被 300 上限淘汰。
5. **pet 侧改动与 `s2-carrier`（task-4）冲突**：`pet/**` 正在被改，入口方案 A/B 的 pet 侧必须排在其收工之后。

## 下一步

1. 首脑复核本提案 → 把 Q1/Q2/Q3/Q5/Q12/Q13 整理后向用户汇报拍板。
2. 拍板后按 **v0（host 只读窗+辅助入口）→ v1（右键入口）→ v2（可编辑）** 分批派工；v0 可先做（不依赖契约决策）。
3. 若走 A：Lead 主刀契约 v3（`pet.menu`）并顺手迁移「打开聊天窗」合成 hit；pet 侧串行在 s2-carrier 之后。
4. 若 Q12 通过：另派 S4 侧小任务修抽取水位持久化（`meta`）。

---

# 第二轮（2026-11-20 · task-8 / Q12）：抽取节流水位持久化 + 跨角色注入过滤修复

已读 task-8 描述 + `design-memory-library.md` §1.3/§6.1/§6.3(Q12) + `docs/HANDOVER-LEAD.md` §A @ 2026-11-20 13:09；执行 task-8（**不 commit，等首脑复核提交**）。
写作用域遵守：只改 `host/memory/{extractor,relationship}.py`、`host/brain/turn.py`、新建 `tests/test_memory_throttle_s4.py`、本文件；**没有改 `host/memory/db.py`**（见下「为什么 db.py 零改动」），未碰 host/ui、shared、config、pet、真实 DB。

## 做了什么（五段式①）

### A. 抽取水位持久化（不再只靠进程内 `_turn_index`）

问题（提案 §1.3 证据）：`TurnRunner._turn_index` 是进程内计数、每次启动归零；`extract_after_turns=20`
意味着**一次会话必须同一进程内满 20 轮**才提炼 → 用户短会话永远不提炼（真库 `character_memories=0`）。

落地（`host/memory/extractor.py`）：
- 新增 **`note_turn(character, user_text) -> (should, why)`**：回合收尾的 0-token 闸门。
  - 记忆开启时每轮把「累计待抽取轮数」+1 写进 **`meta`**（键 `memory.extract_pending.<character>.<user_key>`），**跨会话/重启累计**；
  - 累计 `>= memory.extract_after_turns` 且内容闸门通过 → 扣掉 N（前移/归零）返回 `("True","due")`，由回合调度起后台提炼；
  - 太短/纯招呼：**水位保留**（不饿死、也不花 token），等真正有内容的一轮再触发；
  - `extract_after_turns<=1`（旧默认「每轮都提炼」）：**不写 meta**，行为与旧实现逐字一致、零额外写；
  - 内容闸门抽成 `_gate()`（`too_short` / `greeting`），`should_run()` 保留原语义（旧进程内 turn_index 闸门，单测/自证在用）。
- 新增辅助 API：`pending_key(character)`（meta 键）、`pending(character)`（读水位，坏值按 0）、`reset_pending(character)`、`_set_pending()`（写失败只 warning，不影响对话）。
- **每轮最多一次 meta commit**：先读旧值 +1，再按分支一次写回（未到期/闸门不过→写回累计值；到期通过→写回 累计−N）。

接线（`host/brain/turn.py`，仅 `_schedule_extraction`）：
- 闸门从 `extractor.should_run(user_text, self._turn_index)` 改为 `extractor.note_turn(character, user_text)`；
  保留 `getattr` 兼容分支（注入的旧抽取器只有 `should_run` 时走老路）。
- **未改**每轮注入逻辑 / token 预算 / 0-token 闸门性质：`note_turn` 纯本地，模型调用仍只在 `run_async()`；`_turn_index` 的递增保留（现为普通轮次计数，不再参与闸门）。

### B. 跨角色注入过滤修复

问题（提案 §1.3 附带发现）：`relationship.build_memory_block` 用 `db.search_memories(user_key)`（`db.py` 只按 `user_key` 过滤）
→ 多角色时会把**其它角色的记忆**纳入候选、串进当前角色注入块。

落地（`host/memory/relationship.py`）：
- 候选改为 **「当前角色 + `__global__`」两个 scope 各取一次再合并**：
  `db.list_memories(character, key, limit=MEMORY_CANDIDATE_LIMIT) + db.list_memories(GLOBAL_CHARACTER, key, limit=...)`；
  结果集等价于 `WHERE user_key=? AND character IN (?, '__global__')`，但**不必改 `db.py`**（该文件另有 `s4m-impl` 并行追加只读方法，避免交叉改动）。
- 新增常量 `GLOBAL_CHARACTER="__global__"`、`MEMORY_CANDIDATE_LIMIT=600`（默认 `max_memories=300`/scope，600 覆盖两 scope 全量）。
- **注入条数/预算不变**：仍最多注入 `max_facts=5` 条 + 关系行 + 他最近说过 ≤2 条（`pick_memories` 打分逻辑未动）。

**为什么 db.py 零改动**：`meta_get`/`meta_set` 在 `db.py:543-553` 已存在（S4 当初就留了通用 KV），A 不需要新方法；
B 用现有 `list_memories` 拼装即可。这样既满足「零 schema 迁移」，也避免和 `s4m-impl`（task-7）并行改同一文件——
`git diff host/memory/db.py` 里那 +116 行**全是 s4m-impl 的记忆库只读方法，不是本次改动**。

## 接口变了什么（五段式②）

- `MemoryExtractor` 新增（host 内部，语义见上）：`note_turn(character, user_text)`, `pending(character)`, `pending_key(character)`, `reset_pending(character)`, `_gate(user_text)`；`should_run(user_text, turn_index)` **签名/语义未变**（保留）。
- `TurnRunner._schedule_extraction` 内部改调用 `note_turn`（对外行为：短会话也会在累计 20 轮后提炼）。
- `host.memory.relationship` 新增模块常量 `GLOBAL_CHARACTER` / `MEMORY_CANDIDATE_LIMIT`；`build_memory_block` 结果**只少了别的角色的记忆**（单角色行为不变），返回的 `refs` 现在只含 `本角色 + __global__` 的 id。
- **契约零改动**（`shared/**` 未动、`PROTOCOL_VERSION` 仍 2）；**配置零改动**（`extract_after_turns` 语义保留）；**DB schema 零改动**（水位走已有 `meta` KV，`schema_version` 仍 1）；**host/ui/** 未动。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_throttle_s4.py
  PASS  test_cross_character_memories_do_not_leak
  PASS  test_gate_keeps_watermark_and_stays_zero_token
  PASS  test_global_still_visible_for_each_character
  PASS  test_memory_disabled_does_not_touch_watermark
  PASS  test_turn_scheduler_uses_persistent_watermark
  PASS  test_watermark_accumulates_across_sessions
  PASS  test_watermark_in_meta_kv_without_schema_change
memory throttle tests: ALL PASS
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  ...（38 条）
  PASS  test_memory_db_window_and_memories
  PASS  test_memory_extractor_parse_and_apply
  PASS  test_memory_gate_is_zero_token
  ...
brain tests: ALL PASS
```

```text
# 跨会话累计/水位持久化的关键断言（新测试内部，原样摘录）
第 20 轮（跨会话累计）触发 → pending("mashiro") == 0
重开库文件后 pending("mashiro") == 7 → 再 13 轮触发
招呼/短句：pending 20 → 21（水位保留），有内容一轮 → 触发且 pending == 2
N=1 旧配置：不写 meta（pending_key 的值前后不变）
schema_version 仍 == "1"（零 schema 迁移）
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 -c "...from host.brain.selfcheck_s4 import check_memory..."
(True, '隔天引用 ✓ / outdated 删除 ✓ / 规则兜底 ✓ / 闸门 ✓')

PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_integrate_quit.py
integrate quit tests: ALL PASS（6 项）
```

**回归说明（首脑复核请留意）**：`python -m host.brain.selfcheck_s4 --report` 本轮 **13/15**，FAIL 是
`postprocess`（期望 `那个，诶诶，我、我觉得可以。`，实际 `诶诶，我觉得可以。`）与 `emotion`（13 情绪「候选表被改动」）。
**这两条与本任务无关且不是本次引入**：`host/brain/postprocess.py`、`host/brain/emotion.py`、`host/brain/selfcheck_s4.py`
三文件 `git diff` 均为空（与 HEAD `f432182` 字节一致），而 selfcheck 的期望值是硬编码的纯函数对比 → HEAD 上既存；
`memory` 项 PASS。可能是基线漂移（例如 postprocess/emotion 后续改动未同步 selfcheck 期望），建议首脑另立小任务复核，**不在 task-8 里改**。

## 卡在哪（五段式④）

1. **真实用户实例不会立刻受益**：用户当前实例（13:12 起）跑的是旧代码，本次改动**下次重启生效**；且真库
   `character_memories` 仍是 0 —— 重启后需要用户正常聊到「累计 20 轮」（跨会话累计，不必一次会话满 20）才会出现第一条记忆，
   可用 `grep "记忆抽取已到期" _data/logs/run-*.log` 观察触发（INFO 级，每次触发一行）。
2. **自证未在真实 DB 上跑**：遵守「不碰真实 DB」，全部用临时库；真机只需观察日志/记忆库窗口（等 `s4m-impl` 的 v0 窗落地后可看）。
3. **水位语义选择（已写在 docstring，供复核）**：太短/招呼**也累计**、到期但闸门不过时**保留水位**（不消耗）。
   理由：本次要修的就是「短会话攒不够」，若把闸门失败也当触发，会回到「长期空窗」；代价是最坏情况下一轮突然触发一次提炼（token 一次，符合 `extract_after_turns` 本意）。
4. **`should_run` 旧路径保留**：现有单测/selfcheck 仍用它（进程内语义），未删；正式回合已不再调用。
5. **和 `s4m-impl` 并行**：TA 在 `host/memory/db.py` 追加只读方法（未提交），我刻意不动该文件；若首脑复核提交顺序不同，注意两边工作区都应保留。
6. **selfcheck 2 个既存 FAIL** 见上，非本任务范围。

## 下一步（五段式⑤）

1. **首脑复核提交**（建议把本任务 3 个改文件 + 1 个新测试与 `s4m-impl` 的 db.py/librarian 一起分批 commit；我的改动不含 commit）。
2. 如需真机验证：用户方便时重启 → 正常聊几轮，日志出现 `记忆抽取已到期：累计 N/N 轮 → 触发一次（水位前移到 M）`，随后 `character_memories` 出现条目（只读查询可验）。
3. 可选后续（不在 task-8）：`host.brain.selfcheck_s4` 的 postprocess/emotion 期望漂移另立任务；记忆库 v0 窗口把「累计水位 pending」展示到状态栏（`s4m-impl` 可消费 `extractor.pending(character)`，只读）。
4. 可选后续：切换角色时的水位策略（现按 character×user_key 分开计数，默认无需重置）；如果以后加「立即整理」手动按钮，可复用 `reset_pending`。

**回滚点**：本任务只改 3 个已跟踪文件 + 1 个新文件；复核前若要单独回滚本任务（**勿动 `host/memory/db.py`，那是 s4m-impl 的并行改动**）：

```powershell
cd "D:\mashiro dsh\app"
git checkout -- host/memory/extractor.py host/memory/relationship.py host/brain/turn.py
Remove-Item tests\test_memory_throttle_s4.py
# 另有本文件（docs/progress-S4m.md）的追加段，按需保留
```

