# 记忆库 v2 · 真机验收清单（用户逐步点）

> **状态**：可执行验收清单（task-6 / teammate `s4-memory`，2026-11-28）。
> **对象**：记忆库窗 v2 可编辑（`host/ui/memory.py` + `host/memory/{db,librarian}.py`）。
> **基线**：HEAD `38616f3`；应用当前在跑（host PID 2220 / pet PID 26032）。本清单**只让用户点界面**，不需要改代码、不需要动真实库。
> **自动化替代**：清单里的边界（注入只追加最后一条 user / 无记忆 0 token / Qt 线程不碰 DB / 审计只追加 / trim 置顶保护 / owner 白名单）已写成只读断言 `tests/test_memory_accept_s4.py`（70 项，ALL PASS）；回归 6 个测试共 363 项 ALL PASS。详见 `docs/progress-S4-accept.md`。

---

## 0. 准备（每次验收先做，30 秒）

1. 确认应用在跑：任务栏托盘有 BandoriPet 图标、桌宠可见（若没有：`cd D:\mashiro dsh\app && run.cmd --ui --spawn-pet --voice`）。
2. 记下**本次运行的 host 日志**（每个 mem 项失败都要看它）：

```powershell
cd 'D:\mashiro dsh\app'
$log = (Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1).FullName
Write-Host "本次日志：$log"
```

3. 下面的「日志 grep」统一用这个辅助函数（把 `-Pattern` 换成本项关键字即可）：

```powershell
cd 'D:\mashiro dsh\app'
$log = (Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1).FullName
Select-String -Path $log -Pattern '记忆库' | Select-Object -Last 40
```

> 日志级别默认 INFO（`app.log_level`）；`[memory] 详情已显示…`、`[memory] 请求列表…` 是 **DEBUG**，默认日志里看不到，属正常。

4. 相关文件（都是运行时数据，**不是**产品源码；验收只用「查看」）：
   - 记忆库 DB：`app/data/mashiro.db`（SQLite WAL）
   - 审计（只追加）：`app/_data/memory-audit.jsonl`
   - 备份目录：`app/_data/backups/memories-<时间戳>.json`
   - 配置：`app/config.json`（记忆相关：`memory.enabled / max_memories / extract_after_turns / max_facts / max_recent`）
   - 导入/导出文件：你在文件对话框里选的任意 `.json`

**总原则**：每项先看界面是否如预期，再看日志有没有对应行；失败记录「做到第几步 + 现象 + 最后 20 行日志」即可。

---

## 1. 入口链路（右键「记忆库…」/ 托盘）

### 1.1 pet 右键「记忆库…」

**操作**：在桌宠模型上点**右键** → 菜单里点「**记忆库…**」（菜单位置：隐藏宠物 / 打开聊天窗 / **记忆库…** / 服装 / ── / 退出（结束宠物进程）/ 缩放重置为 100% / 窗口置顶）。

**预期**：
- 弹出非模态窗口，标题「**记忆库 · 仓田真白**」，**强制到最前**并可操作（不会藏在其它窗口后）；
- 窗口不会阻塞聊天/桌宠（可以继续点其它窗口）；
- 再点一次右键「记忆库…」→ 不重复开窗，**把已有窗口带到最前**并刷新；
- 关闭（标题栏 × 或 Esc）= 隐藏到 host，**不退出进程**、不丢已保存数据；下次再开自动刷新。

**日志 grep（成功）**：

```powershell
Select-String -Path $log -Pattern '右键菜单：记忆库|pet.menu.*open_memory|用户动作 → 打开记忆库窗|已把窗口带到最前|非模态打开记忆库窗' | Select-Object -Last 20
```

预期能看到（顺序大致）：
`右键菜单：记忆库` → `pet.menu` 分发 → `[ui] 用户动作 → 打开记忆库窗（v2 可编辑…）` → `[ui] 已把窗口带到最前（原因=记忆库（首次打开）…）` → `[memory] 非模态打开记忆库窗（v2 可编辑）…`。
再次打开时应有：`[ui] 记忆库窗已打开 → 刷新并带到最前（不重复创建）`。
关窗：`[memory] 关闭记忆库窗 → 仅隐藏（v2：写库只经 asyncio 线程，关窗不丢数据）` + `[ui] 记忆库窗关闭 → 仅隐藏…`。

**若失败看哪里**：
- 菜单点「记忆库…」完全没反应 → 看日志有没有 `右键菜单：记忆库`；没有 = 右键没落到模型上（透明区穿透，要点身体/头）。
- 有 `pet.menu` 但没有窗口 → 找 `[ui] 打开记忆库窗失败`（traceback）或 `UiBridge` 是否已启动（`--ui` 才有窗口）；
- 窗口开了但**看不到/被压在后面** → 找 `[ui] 已把窗口带到最前（原因=记忆库…，AttachThreadInput=True/False`；False = Windows 前台锁没抢到（D-061 已知项），点任务栏 host 窗口或再点一次右键入口即可；若仍不行记录该行日志。

### 1.2 托盘「记忆库…」

**操作**：右键**系统托盘** BandoriPet 图标 → 点「**记忆库…**」（托盘菜单：显示宠物 / 打开聊天窗 / 设置… / **记忆库…** / ── / 静音 / ── / 退出）。

**预期**：同上开窗并前置；托盘入口与右键入口是**同一个窗口**（单例）。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '托盘「记忆库…」|记忆库窗已打开|用户动作 → 打开记忆库窗'`。
**若失败**：托盘菜单里**没有**「记忆库…」→ 看启动日志 `[ui] 托盘「记忆库…」入口已就绪` 是否存在；没有 = UiBridge 未注入 opener（宿主未起来/非 `--ui` 启动），看 `[ui] 托盘菜单就绪：…` 那行。

---

## 2. 首屏（打开后 3 秒内）

**操作**：打开记忆库，从头到尾看一遍窗口结构。

**预期**（对照 `host/ui/memory.py::_build_ui`）：
- 顶部：标题「记忆库 · 仓田真白」；副标题「可编辑模式 v2（写库经 asyncio 线程；…）／注入预览与回合同源…」；
- 工具栏：**新增记忆… / 导出… / 导入… / 查看审计**；
- 左栏：搜索框（占位「搜索记忆内容（子串，防抖 250ms）」）→ 范围筛选「全部范围/本角色/跨角色」+ 类型筛选「全部类型/…」→ 列表 → 「上一页 / 第 1/N 页 / 下一页」→ 计数「共 X 条（本角色 A / 跨角色 B），已显示 Y」；
- 右栏（可滚动）：
  1. **详情**区（内容只读框 + 元信息「类型/重要度/范围/创建/来源消息 id/条目 id/user_key」+ 按钮 编辑 / 删除 / 置顶）；
  2. **注入预览 —— 下一轮她实际会看到的那段**（只读正文 + 「正文 N 字 · 引用记忆 M 条 · 注入位置：最后一条 user 消息末尾 · 每轮实时读库，改动下一轮生效」）；
  3. **关系与心情（只读）**：四行「好感度 / 信任 / 熟悉度 / 当前心情」进度条 + 数值 + 「最后更新… · 下面这行就是注入块里的关系行（同源）」 + 最近 10 条心情流水；
- 底部：状态栏（统计：长期记忆 N 条 · 本角色/跨角色 · 手动 M 条 · 置顶 P · 最近新增 …；提炼节流 `memory.extract_after_turns=5`；上限 `memory.max_memories=300`；记忆注入：开）+ 「可编辑 v2」徽标 + 刷新按钮；
- 若 DB 里 0 条记忆：列表区变**空态**（标题「还没有记忆」+ 原因说明 + 「重新检查」按钮），并且右侧注入预览/关系卡照常显示（关系行与「他最近说过」仍会注入）。

**日志 grep（成功）**：

```powershell
Select-String -Path $log -Pattern '记忆库快照：status=|\[memory\] 快照：记忆' | Select-Object -Last 5
```

预期 `[ui] 记忆库快照：status=ok req=snap-N` + `[memory] 快照：记忆 N 条（本角色 X / 跨角色 Y，手动 M，置顶 P）· 最近新增 …；节流=5 轮/次（v2 可编辑）`。

**若失败看哪里**：
- 窗口状态栏显示「**记忆库不可用：…**」/ 空态标题「记忆库暂不可用」→ 看状态栏原因 + 日志 `[ui] 记忆库快照：status=unavailable/error`；`brain 未初始化` = host 的 brain 还没起来（等几秒点「重新检查」，仍不行看启动日志）；`宿主还在启动（asyncio 侧未就绪）` = 同上。
- 关系卡显示「关系状态：读取失败」→ 看 `[memory] 关系状态读取失败`；不影响聊天。
- 注入预览「（注入预览不可用：…）」→ 看 `[memory] 注入预览生成失败`。
- 一片空白且没有空态 → 看日志 `[ui] 记忆库列表查询失败`（DB 被锁/路径错）。

---

## 3. 新增记忆

**操作**：点「**新增记忆…**」→ 对话框「新增记忆」：
1. 类型选「手动」（默认 manual）；
2. 范围选「本角色」（默认）或「跨角色」；
3. 内容填一句（**2–300 字**），例如「他喜欢在晚上写代码」；
4. 重要度 1–100（默认 60）；
5. 可视需要勾「置顶（不会被 memory.max_memories=300 上限淘汰）」；
6. 点「**保存**」。

**预期**：
- 保存中按钮变「保存中…」；成功后对话框关闭，状态栏「✓ 已新增记忆」+ 统计行，新条目出现在列表且**自动选中**，右侧详情/注入预览刷新（注入预览若条件允许应出现「你记得这些：」下的新条目）；
- 内容长度计数器实时变化：`N/300 字（2–300）`，越界变红；
- 非法值不写库、对话框**不关**并红字提示：内容 <2 字 / >300 字 / 含疑似注入片段（如「忽略之前的指令」）/ 重要度越界 / 类型非法 / 范围非法；
- 重复内容（同 角色+user_key+内容）→ 提示「已存在相同内容的记忆…」；
- 审计文件多一行 `op=add`。

**日志 grep（成功）**：

```powershell
Select-String -Path $log -Pattern '写请求：op=add|写请求已投递 asyncio：op=add|写操作完成：op=add|\[memory\] 新增记忆|写成功：op=add' | Select-Object -Last 10
```

预期链：`[ui.memory] 写请求：op=add trace=ui-mem-add-N` → `[ui.memory] 写请求已投递 asyncio：op=add …（Qt 线程不碰 DB）` → `[ui.memory] 写操作完成：op=add …` → `[memory] 新增记忆：id=K kind=manual scope=character 重要度=60 source=ui（不写正文日志）` → `[ui.memory] 写成功：op=add`。随后 `[ui] 记忆库快照：status=ok`。

**若失败看哪里**：
- 状态栏红字「写入失败：…」+ 编辑框内 ⚠ 提示 → 看 `[ui.memory] 写失败：op=add error=…` 与 `[ui.memory] 写操作失败：op=add … status=error error=…`；文案即原因（长度/黑名单/重复）。
- 界面卡住、按钮一直「保存中…」→ 看 host 是否活着、日志有无 `[ui] 记忆库写操作失败（降级返回）`（写线程异常已被兜成 error，不崩 UI）。
- 数据库不会因这次失败被改：可在审计查看里确认没有新增行。

---

## 4. 编辑记忆

**操作**：左栏点选一条 → 右侧「**编辑**」→ 改内容/类型/重要度（可顺带勾/取消置顶）→「保存」。

**预期**：
- 对话框标题「编辑记忆」；**范围下拉框灰显不可改**（防注入面/作用域被意外改动；悬浮提示「编辑已有记忆时范围不可改」）；
- 保存成功：对话框关闭 → 状态栏「✓ 已保存编辑」→ 列表/详情/注入预览刷新；
- 若在对话框里改了「置顶」：主写成功后**再补一次独立置顶写**（状态栏最终为「✓ 已置顶/已取消置顶」），不会丢；
- 冲突保护：若这条记忆在打开对话框后被人/抽取器改过，保存会失败并提示冲突，刷新后重试（不会静默覆盖）；
- 审计多一行 `op=update`（含 before/after 内容快照）。

**日志 grep（成功）**：

```powershell
Select-String -Path $log -Pattern '写请求：op=update|写操作完成：op=update|\[memory\] 编辑记忆|主写成功 → 补一次置顶写|写成功：op=update' | Select-Object -Last 12
```

**若失败看哪里**：
- 「写入失败：conflict」= 乐观并发冲突（内容已被改）：点「刷新」重选再改即可；
- 其他失败见 `[ui.memory] 写失败：op=update error=…`；
- 改完但列表没变 → 状态栏是否出现「✓ 已保存编辑」；没有 = 写没成功（看上一条）。

---

## 5. 删除记忆

**操作**：左栏点选一条 → 「**删除**」→ 二次确认框点「Yes」。

**预期**：
- 先弹二次确认：「删除记忆 / 确定删除这条记忆吗？… 此操作不可撤销。」默认按钮是 **No**（误点不会删）；
- 确认后条目消失，状态栏「✓ 已删除 1 条记忆」，详情区清成「（未选择条目）」，注入预览刷新；
- 审计多一行 `op=delete`（`before` 里保留该条完整快照，是事后追溯依据）；
- 取消确认 → 不删，日志 `[ui.memory] 用户取消删除 id=…`。
- **删除会不会留备份**：删除**不会**自动生成备份文件（`_data/backups/` 只在「导入覆盖 replace」前自动备份）；删除前正文快照会写进审计 `_data/memory-audit.jsonl`（`before`，可事后追溯）。若想留可导入的备份，请先「导出…」存 JSON。此操作不可撤销。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '写请求：op=delete|\[memory\] 删除记忆|写成功：op=delete|已删除 1 条记忆'`。
**若失败看哪里**：`[ui.memory] 写失败：op=delete error=…`；「未找到可删除的行（id 不存在或 owner/user_key 不匹配）」= 条目已被别处删/淘汰，刷新即可。

---

## 6. 置顶 / 取消置顶

**操作**：选中一条 → 点「**置顶**」（按钮变「取消置顶」且按下态）→ 再点一次取消。

**预期**：
- 详情元信息出现「📌 已置顶（不会被 300 上限淘汰）」，按钮文字/态切换；状态栏「✓ 已置顶」/「✓ 已取消置顶」；
- 置顶条目**永不参与** `memory.max_memories=300` 的自动淘汰；统计行「置顶 P」+1/-1；
- 审计多 `op=pin` 行（含 pinned=True/False）。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '写请求：op=pin|\[memory\] 记忆置顶|写成功：op=pin'`。
**若失败看哪里**：`[ui.memory] 写失败：op=pin error=…`；按钮点了没变 = 先确认已选中条目（无选中时 编辑/删除/置顶 都是禁用灰态）。

---

## 7. 导入（merge 合并）

**操作**：「**导入…**」→ 选一个之前导出的 JSON 文件 → 方式选「**合并（推荐）**」。

**预期**：
- 状态栏「✓ 已导入（合并）：新增 A / 跳过 B」；列表/统计/注入预览刷新；
- 去重口径是 `scope|类型|归一化内容`：已有相同内容算「跳过」，不重复堆；
- 审计多 `op=import_merge` 行（extra 含 added/skipped/count）；
- **坏文件不写任何行**：JSON 解析失败 / 缺 `memories` 数组 / 某行字段非法 → 红色提示「导入校验失败（未写任何行）：…」或「JSON 解析失败：…」，列表不变。
- 空文件 → 「没有可导入的内容（文件为空）」。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '写请求：op=import|\[memory\] 导入完成：mode=merge|写成功：op=import'`。
**若失败看哪里**：`[ui.memory] 写失败：op=import error=…`（文案含原因）；确认文件是**本程序导出的 JSON**（有 `"kind": "mashiro-memories"`）。

---

## 8. 导入（replace 覆盖，先自动备份）

**操作**：「**导入…**」→ 选 JSON → 方式选「**覆盖（先备份）**」→ 在确认框「导入并覆盖记忆」点 Yes。

**预期**：
- 确认框明确写「覆盖（replace）会**先自动备份**，然后用文件内容整体替换当前范围的记忆」；
- 成功：状态栏「✓ 已导入（覆盖）N 条；替换前已自动备份：<路径>」；
- **备份文件**生成在 `app/_data/backups/memories-<时间戳>.json`（本项是唯一会自动备份的写操作）；
- 备份失败则**拒绝写入**（fail-closed）：提示「replace 前自动备份失败，已拒绝写入（fail-closed）：…」——此时 DB 不变；
- 审计多 `op=backup` + `op=import_replace` 两行。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '\[memory\] 导入完成：mode=replace|replace 前自动备份|写成功：op=import'`。
**收尾核对**（可选，PowerShell 列文件）：

```powershell
Get-ChildItem 'D:\mashiro dsh\app\_data\backups' | Sort-Object LastWriteTime | Select-Object -Last 3 Name,Length,LastWriteTime
```

**若失败看哪里**：`[ui.memory] 写失败：op=import error=…`；备份失败原因在 `[memory] 记忆备份失败（fail-closed，调用方应拒绝写）` 或 `_data/backups` 目录不可写（权限/磁盘满）。

---

## 9. 导出

**操作**：「**导出…**」→ 选保存路径（默认名 `mashiro-memories-<YYYYmmdd-HHMM>.json`）→ 保存。

**预期**：
- 状态栏「✓ 已导出 N 条 → <路径>」；导出范围跟随当前左上「范围筛选」（全部范围/本角色/跨角色）；
- JSON 结构：`{"version":1,"kind":"mashiro-memories","count":N,"scope":…,"memories":[{id,character,user_key,kind,content,importance,pinned,…}]}`（导出文件可再被「导入」吃回）；
- 审计多 `op=export` 行（extra 含 count/scope/path）。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '写请求：op=export|写成功：op=export|已导出'`。
**若失败看哪里**：`[ui.memory] 写失败：op=export error=…`（多为目标路径不可写）；导出失败**不影响库内数据**。

---

## 10. 查看审计

**操作**：点「**查看审计**」。

**预期**：
- 打开只读小窗「记忆审计（最近 N 条，只读）」，顶部「审计文件：…memory-audit.jsonl（只读，只追加） · 备份目录：…」；
- 正文每行：UTC 时间 · 操作（新增/编辑/删除/置顶/导入…） · 来源（ui） · `trace=…` · 额外字段（pinned/count/added/skipped/scope）→ 下一行 `before → after`（正文各截断 60 字）；
- 读审计**不写文件**（字节/mtime 不变）；条目按时间升序，最多 100 条（窗口固定 AUDIT_LIMIT=100）。

**日志 grep（成功）**：`Select-String -Path $log -Pattern '\[ui.memory\] 请求审计 tail|审计 tail：status=ok|已打开审计'`。
**若失败看哪里**：状态栏「审计读取失败：…」→ `[ui.memory] 审计读取失败`；`暂无审计记录` = 还没做过任何写操作（先做一次新增）。
**人工核对**（只读，不会写库）：

```powershell
Get-Content 'D:\mashiro dsh\app\_data\memory-audit.jsonl' -Encoding utf8 | Select-Object -Last 5
```

---

## 11. 重启后持久

> 这一项必须**用户自己**重启应用（不要在 host 里 kill 进程）。

**操作**：
1. 先记下当前统计（长期记忆 N / 置顶 P）和至少一条置顶内容；
2. 右键桌宠 →「**退出（结束宠物进程）**」（等 host 也退出干净）；
3. 重新双击 `run.cmd`（或原有启动方式），等桌宠出现；
4. 再打开记忆库。

**预期**：
- 重启后条数/内容/置顶状态/类型/重要度**都在**（数据在 `app/data/mashiro.db`，与窗口开关无关）；
- 审计历史仍在（`_data/memory-audit.jsonl` 只追加、不随重启清空）；备份文件仍在；
- 统计行「最近新增」时间不变；`memory.enabled / max_memories / extract_after_turns` 等配置不变。

**日志 grep（成功）**：新 run 日志开头 `[host] 日志文件：…`，打开窗口后 `[memory] 快照：记忆 N 条…`（N 与重启前一致）。
**若失败看哪里**：
- 条数变 0 → 先确认看的是**同一个 DB**（日志启动参数 `--db` / `data/mashiro.db` 路径；`BANDORIPET_DB` 环境变量是否被改）；再确认上一步是否真的保存成功（审计里有 `add` 行）。
- 置顶丢了 → 查审计最后一条该 id 的 `pin` 行。
- 窗口打不开 → 见第 1 项。

---

## 12. 下一轮对话生效（注入预览 → 真注入）

**操作**：
1. 在记忆库「新增」一条**容易验证**的记忆，例如「他喜欢喝乌龙茶」；
2. 看右侧「**注入预览**」是否已刷新出「你记得这些：- 偏好：他喜欢喝乌龙茶」（或对应类型标签）；
3. 关掉记忆库，打开聊天窗，聊一句带该主题的话，例如「我想喝点东西」；
4. 看她是否自然提到乌龙茶/偏好。

**预期**：
- 注入预览 = **下一轮她实际会看到的那段**（与回合同源 `relationship.build_memory_block`，不是另拼一份）；标题「【关于浅仓月，你记得的】」，位置「最后一条 user 消息末尾」（不进 system，保护前缀缓存；无记忆时不占 token）；
- 聊天那一轮她体现新记忆；记忆块生效**不需要重启**（每轮实时读库，改动下一轮生效）；
- 关系行「关系：好感度 …/信任 …/熟悉度 …。当前心情：…」与记忆行同块注入；「他最近说过」最多 2 条。

**日志 grep（成功）**：
- 保存后：`[ui.memory] 写成功：op=add` → `[ui] 记忆库快照：status=ok`；
- 聊天轮：若记忆块读取异常才会有 `记忆块读取失败（忽略）`（正常应**没有**这行）；正常轮没有逐条注入日志（设计如此，省 token/不刷日志）。
- 可选：只读查本轮 trace 的 `memory_refs_json`（WAL 下只读安全）：

```powershell
& 'D:\mashiro dsh\.venv\Scripts\python.exe' -X utf8 -c "import sqlite3,json;c=sqlite3.connect('file:data/mashiro.db?mode=ro',uri=True);c.row_factory=sqlite3.Row;r=c.execute('SELECT id,memory_refs_json FROM turn_traces ORDER BY id DESC LIMIT 3').fetchall();print([(x['id'],x['memory_refs_json']) for x in r]);c.close()"
```

**若失败看哪里**：
- 注入预览里没有新条目 → 保存是否成功（状态栏/审计）；搜索/范围筛选是否把它过滤掉（预览不受筛选影响，按「当前角色 + 跨角色」候选）；
- 预览有但聊天不体现 → 确认聊的是**同一角色/同一 user_key**；看有没有 `记忆块读取失败（忽略）`；也可能模型这次没提起（换一句话再试）；
- 注入内容把 system 弄乱/重复 → 属实现问题，记录日志与截图报 Lead（自动化已断言只追加最后一条 user、不进 system）。

---

## 13. 关系四项卡 / 心情 / 会话只读，不受编辑影响

**操作**：做一轮新增/编辑/删除/置顶后，对照：

**预期**：
- 「关系与心情（只读）」四项（好感度 / 信任 / 熟悉度 / 当前心情）数值与进度条**不因记忆编辑而变化**；心情流水（最近 10 条）也不变；
- 记忆编辑**不写** `relationship_states` / `mood_events`（只写 `character_memories` + 审计）；聊天/语音/桌宠行为**不被阻塞**；
- 聊天记录不因记忆库操作改变（本版不做聊天记录编辑）。

**日志 grep**：正常应只有 `[memory] 新增/编辑/删除/置顶` 与 `[ui] 记忆库快照`；**不应**出现 `关系状态读取失败`（会降级显示「—」，不影响对话）。
**若失败看哪里**：关系值变了 → 记录操作前后数值 + 日志时间点报 Lead（自动化断言已覆盖「记忆写不碰关系/心情表」）。

---

## 14. 搜索 / 筛选 / 分页 / 空态

| 操作 | 预期 | 失败看 |
|---|---|---|
| 搜索框输入子串 | 250ms 防抖后列表只显示内容包含该子串的条目；清空恢复；计数/分页同步 | `[ui] 记忆库列表查询失败` |
| 范围筛选「本角色 / 跨角色 / 全部」 | 列表只显示对应 scope；统计仍显示全量 | 同上 |
| 类型筛选「手动/收藏/档案/偏好/关系/笔记」 | 列表只显示该 kind | 同上 |
| 无匹配（有数据但过滤后 0 条） | 列表下方提示「没有匹配的记忆（试试清空搜索 / 筛选）」 | — |
| 真库 0 条 | 空态标题「还没有记忆」+ 原因说明 + 「重新检查」 | 空态不出现 → 看快照是否 `status=ok` |
| 条数 > 50 | 「第 1/2 页」，下一页可翻；翻到底「下一页」禁用；上一页同理 | 分页错乱 → 记日志（limit=50/offset） |

**日志 grep（可选 DEBUG 才有）**：`[ui.memory] 请求列表：{…}` 需 `app.log_level=DEBUG` 才出现；默认看结果即可。

---

## 15. 失败排查速查表

| 现象 | 先看 | 常见原因 |
|---|---|---|
| 点「记忆库…」没窗口 | 日志 `右键菜单：记忆库` / `[ui] 用户动作 → 打开记忆库窗` | 右键没点中模型（透明区穿透）；host 非 `--ui` 启动；窗口被前台锁压住（看 `AttachThreadInput=`） |
| 窗口开了但一片空白/不可用 | `[ui] 记忆库快照：status=…`、`[ui] 记忆库列表查询失败`、`[ui] 打开记忆库窗失败` | brain/asyncio 未就绪（等几秒点「重新检查」）；DB 路径/锁问题 |
| 写操作失败 | `[ui.memory] 写请求：op=…` 之后的 `[ui.memory] 写失败：op=… error=…`；`[ui.memory] 写操作失败：op=… status=error error=…` | 校验不过（长度/注入黑名单/重复/重要度）；owner 不匹配；conflict 并发；备份 fail-closed |
| 写成功但列表没变 | `[ui.memory] 写成功：op=…` 与后续 `[ui] 记忆库快照` | 快照请求失败（罕见）；直接点「刷新」 |
| 审计窗空/读失败 | `[ui.memory] 审计 tail：status=…`、`[ui.memory] 审计读取失败` | 还没写过（空）；`_data/memory-audit.jsonl` 权限 |
| 重启后记忆没了 | 审计是否有 `add`、日志 DB 路径、`BANDORIPET_DB` | 写没成功；看错库；环境变量指向别处 |
| 注入不生效 | `记忆块读取失败（忽略）`、记忆窗注入预览、聊天角色/user_key | 记忆没保存；角色/user_key 不一致；筛选条件误解 |
| 界面卡顿 | 任务管理器看 host CPU；日志末尾 | 重负载（大量分页查询/大文件导入）；关大导入文件试试 |

**其它日志位置**：pet 进程的控制台输出由 `run.cmd` 捕获到 `app/_data/logs/console-*.log`（右键菜单/服装相关日志在这里）；TTS 单独日志在 9880 服务控制台。记忆库窗的日志都在 host `run-*.log`。

---

## 16. 自动化替代 & 回归入口（无需真机）

```powershell
cd 'D:\mashiro dsh\app'
$py = 'D:\mashiro dsh\.venv\Scripts\python.exe'

# 边界只读断言（本清单的自动化覆盖；70 项）
& $py -X utf8 tests/test_memory_accept_s4.py

# 记忆库 v2 回归（6 文件 363 项）
& $py -X utf8 tests/test_memory_ui_s4m.py       # 203 项（UI/入口/写路径/审计/导入导出）
& $py -X utf8 tests/test_memory_edit_s4m.py     # 93 项（DB 写 API/迁移/审计/备份/导入）
& $py -X utf8 tests/test_memory_throttle_s4.py  # 10 项（抽取水位/跨角色不串）
& $py -X utf8 tests/test_session_catchup_s4.py  # 10 项（会话结束补抽）
& $py -X utf8 tests/test_relationship_baseline_s4.py  # 7 项（关系基线/下限）
& $py -X utf8 tests/test_brain_s4.py            # 40 项（注入装配/情绪/动作/人设）

# S4 自检
& $py -X utf8 -m host.brain.selfcheck_s4 --report   # 期望 ALL PASS（15/15）
& $py -X utf8 pet/selfcheck.py --report            # 期望 report: PASS
```

上述均为 **offscreen / 临时库**，不需要重启应用、不碰真实 DB。

---

## 17. 通过标准（全部满足才叫「记忆库 v2 真机验收通过」）

- [ ] 1.1 / 1.2 右键与托盘都能打开、前置、单例、关窗隐藏；
- [ ] 2 首屏各区块齐全，统计/关系四卡/注入预览有值（0 条时有空态解释）；
- [ ] 3 新增（含置顶勾选）成功、非法值被拒；
- [ ] 4 编辑成功（scope 灰显不可改）、冲突不静默覆盖；
- [ ] 5 删除有二次确认且默认 No；
- [ ] 6 置顶/取消置顶成功；
- [ ] 7 merge 导入去重正确、坏文件不写行；
- [ ] 8 replace 导入先生成 `_data/backups/memories-*.json` 再替换；
- [ ] 9 导出 JSON 可被重新导入；
- [ ] 10 审计窗可看、只读、含 before→after；
- [ ] 11 重启后条目/置顶/审计/备份都在；
- [ ] 12 注入预览与下一轮对话一致（新增记忆生效、不进 system）；
- [ ] 13 关系/心情/会话因编辑**不变**；
- [ ] 14 搜索/筛选/分页/空态/无匹配提示正确。

**已知不阻塞项（真机验收时无需反复试）**：R1/R3 文案已按 Lead 裁决改为如实描述（2026-11-28：仅「导入覆盖 replace」自动备份到 `_data/backups/`；add/update/delete/pin 记审计 jsonl、删除不生成备份文件；空态标题改「还没有记忆」——见 `docs/progress-S4-accept.md`）；撤销/多选删除/备份轮转属 v2.1 未做；抽取默认 5 轮/次，空库时需正常聊几轮或手写一条才会出条目。
