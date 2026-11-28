# progress-S4-accept · 记忆库 v2 真机验收物料 + S4 回归复核（task-6）

> **身份**：teammate `s4-memory`（S4「大脑/记忆」专线）。**时间**：2026-11-28 13:30 左右。
> **基线**：HEAD `38616f3`（工作树含其它分支并行改动：`pet/main.py` 等，非本任务）。
> **边界（已遵守）**：初版任务**没有改 `host/**`、`shared/**`、`pet/**` 产品代码**；没有重启用户实例（host PID 2220 / pet PID 26032 全程存活）；没有 git commit/checkout/stash/reset；没有打开/写入真实 `data/mashiro.db`（只做 mtime 断言）。本任务只新增 3 个文件：
> `docs/acceptance-memory-v2.md`（交付 A）、`tests/test_memory_accept_s4.py`（边界只读断言）、本文件（交付 B/C 记录）。
>
> **跟进修订（2026-11-28，Lead 裁决 R1/R3）**：按 Lead 授权**只改文案/期望字符串**——`host/ui/memory.py` 4 处文案（副标题 / 删除确认 / 编辑提示 / 空态标题）+ `tests/test_memory_ui_s4m.py` 1 处期望字符串；**写路径逻辑、DB、契约零改动**；未重启、未 commit。

## 一、做了什么（交付物）

| 交付 | 文件 | 内容 |
|---|---|---|
| A | `docs/acceptance-memory-v2.md` | **可执行真机验收清单**：入口（右键/托盘/单例/关窗隐藏）→ 首屏 → 新增/编辑/删除/置顶 → 导入 merge/replace（replace 先自动备份）→ 导出 → 审计 → 重启持久 → 下一轮生效（注入预览）→ 关系四项卡/心情只读 → 搜索/筛选/分页/空态 → 失败排查速查（日志 grep + 文件位置）+ 通过标准 checklist |
| B | 本文件 | 回归条数/耗时/失败分类 + 边界核查结论 + 风险 + 遗留真机项 |
| C | `tests/test_memory_accept_s4.py` | **只读边界断言 70 项**（临时库/offscreen，不碰真实数据）：注入边界/0 token/预览同源/线程边界/审计只追加/trim 置顶/白名单 owner/重启持久/真实数据 mtime |

**产品代码/接口变化：零逻辑改动**（契约零改动、DB schema 未动、config 未动）。**跟进修订只改文案**：`host/ui/memory.py` 4 处字符串（R1/R3）+ `tests/test_memory_ui_s4m.py` 1 处期望字符串同步。

## 二、回归数据（串行；offscreen；临时库；日志落 `_data/logs/s4accept-*.log`）

命令模板（本文件全部结果即用此口径）：

```powershell
cd 'D:\mashiro dsh\app'
$env:QT_QPA_PLATFORM='offscreen'
& 'D:\mashiro dsh\.venv\Scripts\python.exe' -X utf8 tests\<文件> *> _data\logs\s4accept-<文件>.log
```

| # | 测试文件 | 条数 | 耗时 | 退出码 | 结论 | 日志 |
|---|---|---|---|---|---|---|
| 1 | `test_memory_ui_s4m.py` | **203** | 2.3s | 0 | ALL PASS | `_data/logs/s4accept-test_memory_ui_s4m.py.log` |
| 2 | `test_memory_edit_s4m.py` | **93** | 1.3s | 0 | ALL PASS | `…s4accept-test_memory_edit_s4m.py.log` |
| 3 | `test_memory_throttle_s4.py` | **10** | 1.3s | 0 | ALL PASS | `…s4accept-test_memory_throttle_s4.py.log` |
| 4 | `test_session_catchup_s4.py` | **10** | 4.0s | 0 | ALL PASS | `…s4accept-test_session_catchup_s4.py.log` |
| 5 | `test_relationship_baseline_s4.py` | **7** | 0.7s | 0 | ALL PASS | `…s4accept-test_relationship_baseline_s4.py.log` |
| 6 | `test_brain_s4.py` | **40** | 3.2s | 0 | ALL PASS | `…s4accept-test_brain_s4.py.log` |
| 7 | **新增** `test_memory_accept_s4.py` | **70** | 1.2s | 0 | ALL PASS | `…s4accept-test_memory_accept_s4.py.log` |
| — | **合计** | **433** | ≈14s | — | **0 失败** | 另见下 |

自检（同一 host 进程外跑，不影响用户实例）：

| 自检 | 结果 | 日志 |
|---|---|---|
| `python -m host.brain.selfcheck_s4 --report` | **ALL PASS（15/15，6.8s）** | `_data/logs/s4accept-brain-selfcheck.log` |
| `python pet/selfcheck.py --report` | **report: PASS** | `_data/logs/s4accept-pet-selfcheck.log` |

**失败分类**：**真回归 0 / 环境问题 0 / 并行中间态 0**。日志中出现的 `FAIL`/`Error` 关键字均为用例**故意构造的反例**（`PermissionError` 模拟审计写失败、`RuntimeError('模拟 DB 故障')` 降级、`未找到` 等），对应用例本身 PASS；200+ 条 PASS 逐条核对过无隐藏 FAIL。
**说明**：跑法是**串行**（逐文件，避免多 Qt/多临时库并发干扰）；每次跑完临时库由测试自清（根 `_s4m-tmp/`，.gitignore 覆盖）。

## 三、边界核查结论（任务 C；全部成立，证据 = 新增测试 70 项 + 源码只读核对）

| 要核查的边界 | 结论 | 关键证据（断言名 / 源码） |
|---|---|---|
| 记忆注入**只**追加到**最后一条 user 消息末尾**的动态块 | ✅ 成立 | 新增测试 `memory_block_at_tail_verbatim`（末尾 = 原文 + `\n\n` + 动态块，逐字比对）、`memory_block_appears_exactly_once`；`context_blocks.assemble()` 是唯一装配入口 |
| 记忆**不进 system**（保护前缀缓存） | ✅ 成立 | `memory_never_enters_system`（记忆标题/正文都不在 system，system 逐字不变）、`messages_start_with_system` |
| **无记忆 0 token** | ✅ 成立 | `empty_db_block_is_empty_string`（`build_memory_block(...include_state=False)` → `""`）、`empty_memory_makes_no_segment`（不产 `dyn:memory`）、`zero_memory_zero_token`（messages/est_input_tokens 全等）；`memory.enabled` 关闭时连关系行也不注入（`turn_memory_block_include_state_follows_config`） |
| 注入预览与回合**同源** | ✅ 成立 | `preview_text_same_source` / `preview_refs_same_source`：`librarian.memory_injection_preview` 与 `relationship.build_memory_block` 逐字一致（窗口预览 = 下一轮真注入） |
| **Qt 线程不碰 DB**（Qt→UiBridge→asyncio→librarian→MemoryDB） | ✅ 成立 | `memory_window_source_no_db_access`（无 `sqlite3`/`MemoryDB(`/任何 DB 写方法调用）、`memory_window_is_signal_driven`、`uibridge_all_memory_entries_submit_coro`（5 个入口全走 `_submit_coro`）、`uiintegration_memory_wrappers_are_coroutines`、`uiintegration_only_uses_brain_db`（单实例同一 asyncio 线程） |
| 审计 jsonl **只追加** | ✅ 成立 | `audit_append_only_*`（add/update/pin/export/delete 每步旧字节都是新字节前缀）、`audit_one_line_per_write`（op 序列齐全）、`audit_lines_have_required_keys`、`audit_read_does_not_modify_file`（读 tail 字节+mtime 不变） |
| **trim 置顶保护** | ✅ 成立 | `trim_removes_unpinned_only`（22 条 keep=5 → 只删未置顶 17 条）、`trim_keeps_pinned_rows`（importance=1 的置顶也不淘汰）、`trim_never_deletes_pinned_even_over_cap`（置顶数 > keep 时只少删、绝不删置顶） |
| **读写路径白名单 / owner 校验** | ✅ 成立 | `update_cannot_change_scope` / `update_cannot_change_pinned`（payload 里的 scope/pinned/未知键被忽略，只吃 content/kind/importance）、`update_wrong_owner_rejected` / `update_missing_owner_rejected`、`delete_missing_owner_rejected` / `delete_wrong_owner_rejected`、注入片段/长度/重要度/kind/scope 非法全拒 |
| 关系/心情/会话**只读**，不受记忆编辑影响 | ✅ 成立 | `memory_write_does_not_touch_relationship`（好感/信任/熟悉度/心情不变）、`memory_write_does_not_touch_mood_events`、`memory_window_does_not_write_relationship` |
| **重启后持久** | ✅ 成立（库层等价） | `reopen_keeps_memories` / `reopen_keeps_pinned` / `reopen_keeps_audit` / `reopen_keeps_backup_file` / `backup_file_shape`（关库重开：条目/置顶/审计/备份都在） |
| 不碰真实数据 | ✅ 成立 | `real_database_mtime_untouched`、`real_config_mtime_untouched`、`real_runtime_audit_untouched`、`real_env_db_override_absent`（未设 `BANDORIPET_DB`）、`temp_used_only_in_repo_tmp` |

**核查结论：任务 C 列出的 7 类边界（注入/0 token/线程/审计/trim/白名单 owner/只读）全部成立，未发现实现性 bug。**

## 四、发现的风险 / 问题（R1/R3 已按 Lead 裁决改文案；其余只记录，未改实现）

### R1（**已修：改文案** / Lead 裁决 2026-11-28）——「自动备份」文案与实现不符
- **证据（源码只读）**：`db.backup_memories()` 的调用点只有 2 处——`librarian.memory_backup()`（UI 未暴露按钮）与 `librarian.memory_import(mode="replace")`（导入覆盖前）。**add / update / delete / pin 都不会生成备份文件**。
- **修复前 UI 文案在 3 处宣称「写前自动备份」**：
  1. 记忆库窗副标题：`可编辑模式 v2（写库经 asyncio 线程；写前自动备份/审计；关系/心情/会话只读）`（`host/ui/memory.py` 旧 :327）
  2. 删除二次确认：`删除前会自动备份（_data/backups/），并写入审计。此操作不可撤销。`（旧 :799）
  3. 编辑对话框提示：`写前自动备份并记入审计；保存后**下一轮对话**才会用新记忆…`（旧 :1404）
- **影响**：数据本身不丢（`_data/memory-audit.jsonl` 的 `before` 快照含被删/被改条目完整内容，可人工追溯）；但用户会误以为 `_data/backups/` 有删前备份。属**文案/实现不一致**，非数据层 bug。
- **裁决与修复（2026-11-28）**：Lead 裁决走「**改文案**」路线（不碰 v2 写链路、不新增备份逻辑）。已在 `host/ui/memory.py` 改为如实描述：
  1. 副标题 → `可编辑模式 v2（写库经 asyncio 线程；写操作记入审计 jsonl（含修改前正文快照，可追溯）；仅「导入覆盖」会先自动备份到 _data/backups/；关系/心情/会话只读）`（现 :327-331）
  2. 删除确认 → `删除会记入审计 jsonl（含删除前正文快照，可事后追溯），但不会自动生成备份文件（如需留档请先「导出…」）。此操作不可撤销。`（现 :799-803）
  3. 编辑提示 → `保存会记入审计 jsonl（含修改前正文快照，可事后追溯）；保存后**下一轮对话**才会用新记忆…`（现 :1406-1408）
- **回归**：`test_memory_ui_s4m.py` / `test_memory_edit_s4m.py` / `test_memory_accept_s4.py` 全绿（见「七、修订后复跑」）；**真实备份行为不变**（仍只有导入 replace 会写 `_data/backups/memories-*.json`）。

### R2（已知未做，非本轮引入）
- v2.1：撤销操作（审计 before/after 反向执行）、多选批量删除、**备份文件轮转清理**（Q8 约定「最近 10 份/7 天」未实现，`_data/backups/` 会累积）——均属 `design-memory-library.md §13.3` 未做项，真机验收不必试。

### R3（**已修：改文案** / Lead 裁决 2026-11-28）
- **修复前**：空态标题 `当前记忆 0 条：抽取节流，S4 修复中`（旧 `memory.py:188`），但同一空态说明正文已写「S4 已按 Q12 修复（v1.5 抽取水位持久化）」→ 自相矛盾、让用户以为还在修。
- **修复**：`EMPTY_TITLE` 改为 **`还没有记忆`**（现 `host/ui/memory.py:189`），说明正文（原因/节流轮数/「重新检查」/如何手动新增）原样保留；`tests/test_memory_ui_s4m.py` 期望字符串同步为 `还没有记忆`。

### R4（信息截断，属设计）
- 审计查看器里 `before → after` 正文各截断 60 字（`librarian._clip(...,60)`，UI 空间考虑）；**原始 `_data/memory-audit.jsonl` 里是完整快照**——恢复/核对请看 jsonl 原文（验收清单第 10 项已给命令）。

### R5（行为说明，非 bug）
- `build_memory_block(include_state=True)` 在「0 条长期记忆」时仍返回**关系行**（不是空串）——这是设计（关系状态每轮注入），所以「无记忆 0 token」的准确口径是：**无记忆条目时事实段不出现、不虚构**；`memory.enabled=False` 时连关系行也不注入（断言已覆盖两种口径）。

### R6（环境残留，不影响验收/产品）
- 我在前期 ad-hoc 探针里创建过 `app/_s4accept-tmp/` 下 3 个**空目录**，之后其 Windows 文件权限被拒（子目录 ACL 拒绝访问，`rd`/`shutil.rmtree` 均 `Access is denied`；子代理会话无审批权限、不能跑需审批的 ACL 修脚本）。已把整个目录改名为 **`app/_s4accept-stale-tmp/`（命中 `.gitignore` 的 `_s*-tmp/`，`git status` 干净）**；后续无需使用。**新测试已改用 `_s4m-tmp/` 根**（同其它记忆测试），复跑 70/70 PASS 验证无影响。如用户愿意，可全权限会话下删除该 stale 目录。

## 五、遗留需真机项（只能用户点）

1. `docs/acceptance-memory-v2.md` **第 1–14 项全流程**（入口单例/新增编辑删除置顶/导入 merge+replace（确认 `_data/backups/` 真出现备份文件）/导出/审计/搜索筛选分页空态）。
2. **重启后持久**（第 11 项）：用户自己退出 → `run.cmd` 重开 → 条目/置顶/审计/备份仍在。
3. **下一轮对话生效**（第 12 项）：新增一条易验证记忆 → 注入预览出现 → 聊一句看是否自然体现（不重启）。
4. 第 13 项：编辑前后关系四项卡/心情流水不变、聊天/语音不受影响。
5. ~~R1 的文案/实现裁决~~ → **已裁决并修复（改文案，2026-11-28）**；真机按新文案验收即可（删除不生成备份文件，如需留档先「导出…」）。

## 六、修订后复跑（2026-11-28 R1/R3 文案修复后；串行；日志 `_data/logs/s4accept-copyfix-*.log`）

| # | 测试文件 | 条数 | 耗时 | 结论 |
|---|---|---|---|---|
| 1 | `test_memory_ui_s4m.py`（含空态标题期望同步为「还没有记忆」） | 203 | 2.3s | ALL PASS |
| 2 | `test_memory_edit_s4m.py` | 93 | 1.4s | ALL PASS |
| 3 | `test_memory_accept_s4.py`（边界断言） | 70 | 1.2s | ALL PASS |
| 4 | `test_memory_window_foreground_s4m.py`（顺带回归） | 11 | 0.4s | ALL PASS |
| 5 | `test_memory_throttle_s4.py` / `test_session_catchup_s4.py` / `test_relationship_baseline_s4.py` / `test_brain_s4.py` | 10/10/7/40 | 1.3/4.5/0.8/3.4s | ALL PASS |
| — | **合计** | **444** | ≈15s | **0 失败** |
| 自检 | `host.brain.selfcheck_s4 --report` / `pet/selfcheck.py --report` | 15/15 / PASS | 7.0s / — | 全 PASS |

**本次改动清单（仅文案/期望字符串，零逻辑）**：
- `host/ui/memory.py`：
  - 空态标题 `EMPTY_TITLE`：`当前记忆 0 条：抽取节流，S4 修复中` → **`还没有记忆`**（+ 模块 docstring 同步）；
  - 窗口副标题：去掉「写前自动备份」→「写操作记入审计 jsonl（含修改前正文快照，可追溯）；仅「导入覆盖」会先自动备份到 `_data/backups/`」；
  - 删除二次确认：去掉「删除前会自动备份（_data/backups/）」→「删除会记入审计 jsonl（含删除前正文快照，可事后追溯），但不会自动生成备份文件（如需留档请先「导出…」）」；
  - 编辑对话框提示：去掉「写前自动备份」→「保存会记入审计 jsonl（含修改前正文快照，可事后追溯）」。
- `tests/test_memory_ui_s4m.py`：空态标题期望字符串同步为 `还没有记忆`（仅期望值，无逻辑）。

## 七、复跑入口

```powershell
cd 'D:\mashiro dsh\app'
$env:QT_QPA_PLATFORM='offscreen'
$py = 'D:\mashiro dsh\.venv\Scripts\python.exe'

# 本任务新增（70 项只读边界断言）
& $py -X utf8 tests/test_memory_accept_s4.py

# S4 回归 6 文件（363 项；命令同「二」表）
& $py -X utf8 -m host.brain.selfcheck_s4 --report
& $py -X utf8 pet/selfcheck.py --report
```

**回滚点**：
- 本任务新增的 3 个文件：`Remove-Item docs\acceptance-memory-v2.md, docs\progress-S4-accept.md, tests\test_memory_accept_s4.py`；
- R1/R3 文案修复（跟进修订）：`git checkout -- host/ui/memory.py tests/test_memory_ui_s4m.py`（host/ui/memory.py 改动全部为文案；test 改动只有 1 处期望字符串；无其它并行改动碰这两个文件）。
