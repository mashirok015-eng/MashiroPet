# progress-S6-accept — S6 界面/集成验收专线（task-7）

> 执行：teammate `s6-ui`｜2026-11-28 13:16–13:35｜基线 HEAD `38616f3`（工作树含**其它 teammate 的并行改动**，见 §5）
> 解释器：`D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）｜未重启用户应用（host PID 2220 / pet PID 26032 全程存活）
> **边界**：只新增 `docs/acceptance-ui.md`、`docs/progress-S6-accept.md`、`tests/test_ui_accept_s6.py`；
> **未改** `host/**`、`shared/**`、`pet/**`、`resources/**`、`config.json`、真实 DB；未 git commit/checkout/reset。
> 测试输出全部重定向到 `_data/logs/`（gitignored），终端只看摘要。

## 1. 交付物

| 文件 | 内容 |
|---|---|
| `docs/acceptance-ui.md` | 用户逐步验收清单（操作 → 预期 → 日志 grep 关键字），覆盖聊天窗/气泡/右键菜单/托盘/设置窗/记忆库窗/双击/单实例/退出 + 日志速查表 + 已知缺口 |
| `tests/test_ui_accept_s6.py` | **新增 71 项**只读边界断言（offscreen、无 bus/pet/DB/网络、不弹真窗）：pet.menu 分发、UiBridge 线程模型、前台语义、聊天窗↔气泡文本一致性、TTL 同步、入口/退出/单实例、设置窗草稿口径 |
| `docs/progress-S6-accept.md` | 本文件：回归数据、边界核查结论（file:line 证据）、风险与遗留真机项 |

## 2. 回归数据（10 个脚本，串行、全部 EXIT=0）

命令：`foreach ($t in @(...)) { & $py -X utf8 $t *> "_data\logs\s6-accept-<name>.log" }`
汇总：`_data/logs/s6-accept-regression-summary.log`；每脚本完整输出 `_data/logs/s6-accept-*.log`。

| # | 脚本 | 条数 | 耗时 | 结果 |
|---|---|---|---|---|
| 1 | `tests/test_ui_s6.py` | 85 | 1.6s | `ui tests: ALL PASS（85 项）` |
| 2 | `tests/test_settings_s6.py` | 78 | 1.2s | `settings tests: ALL PASS（78 项）` |
| 3 | `tests/test_bubble_sync.py` | 8 | 6.1s | `bubble sync tests: ALL PASS（8 项）` |
| 4 | `tests/test_menu_s2.py` | 67（脚本静默计分，按 `check/check_true` 调用数） | 0.6s | `menu self-check: ALL PASS` |
| 5 | `tests/test_integrate_quit.py` | 6 | 0.4s | `integrate quit tests: ALL PASS（6 项）` |
| 6 | `tests/test_bus_roundtrip.py` | 6 | 1.4s | `bus tests: ALL PASS` |
| 7 | `tests/test_contracts_schema.py` | 20 | 0.2s | `contracts tests: ALL PASS` |
| 8 | `tests/test_memory_window_foreground_s4m.py` | 11 | 0.5s | `memory foreground tests: ALL PASS（11 项）` |
| 9 | `tests/test_logging_s6.py` | 7 | 2.7s | `logging tests: ALL PASS（7 项）` |
| 10 | `tests/test_ui_accept_s6.py`（新） | 71 | 0.7s | `S6 UI accept tests: ALL PASS（71 项）` |
| | **合计** | **359** | **≈15.4s** | **0 FAIL** |

**失败分类**：真回归 **0**；环境/ACL **0**；并行中间态 **0**。
- `test_menu_s2` 输出里有一段**预期内**的 `ProtocolError: unknown menu action: 'no_such_action'`（负向用例），退出码 0、`ALL PASS`。
- 代码体量/热负载控制：全部离屏/无网络/无总线段（`test_bus_roundtrip` 用本地临时端口），总耗时 15.4s；未与用户桌宠抢 GPU（S2 换装/引擎重负载测试是其它 teammate 的活）。
- flake 复检：`test_ui_s6` 单独再跑 **2 次**（+回归 1 次 = **3/3 EXIT=0**，≈1.5s）。历史上该用例 offscreen 下偶发 0xC0000005/hang（见 `docs/progress-S6m.md`「卡在哪」），本轮未复现，仍按**环境不稳定风险**列入 §4。

## 3. 边界核查结论（只读断言 + 行为级，全部有测试名可复跑）

### A. host 分发 `pet.menu`：validate → inbox → 开窗 ✅

链路（file:line）：
1. **契约 v3**：`shared/contracts.py:296-304` `PET_MENU_ACTIONS=("open_chat","open_memory")` + `pet_menu()` 构造即校验；`:329/:346` 必填键 + 枚举校验；`:359-385` `validate()` 不抛异常返回问题列表。
2. **pet 发送**：`pet/window.py:647-663` `_send_menu_command()` → `pet/bridge.py:send_menu()`（主线程限定；`contracts.pet_menu` 构造失败返 False → `open_chat` 回退旧双合成 hit，`open_memory` 无回退）。
3. **host 分发**：`host/integrate.py:1029-1039` `elif Msg.PET_MENU:` → `contracts.validate(env)` → 非法**只 warning 丢弃、不断连** → `self._on_pet_menu(action)`；钩子基类 `:1070-1077`（非 UI 模式只记日志不崩）。
4. **UI 侧**：`host/ui/app.py:122-137` `UiIntegration._on_pet_menu` → `inbox{open_chat/open_memory, reason="pet_menu"}`（未知 action 双保险丢弃）；`:924-932` `_dispatch` → `on_open_chat` / `open_memory`。
5. **双击桌宠（旧路径保留）**：`host/ui/app.py:104-119` 两次 `pet.hit` <450ms → `inbox{open_chat, reason="pet_double_click"}`。

断言：`test_integration_dispatches_pet_menu`（合法两种 action 进钩子 / 非法与缺 action 丢弃）、
`test_uiintegration_pet_menu_to_inbox`、`test_pet_menu_dispatch_opens_windows_runtime`（`_dispatch` 开窗/带 reason）、
`test_double_click_pet_opens_chat`（单次不开、双击开、reason 正确）、`test_pet_menu_contract`。
交叉参考：已入库的 `tests/test_memory_ui_s4m.py` H 组 13 项也覆盖同一链路（未改）。

### B. UiBridge 线程模型：Qt 线程不碰 asyncio / DB ✅

- `host/ui/{chat,tray,memory,settings}.py` 均**无 `import sqlite3`、无顶层 `await` 语句**（`test_qt_modules_do_not_touch_db_or_await`）。
- 记忆读/写/审计全部是 `UiIntegration` 的 **async 方法**（`host/ui/app.py:275-413`），在 `AsyncLoopThread` 的 asyncio 线程执行，唯一碰 DB 的仍是 asyncio 线程；Qt 侧五类请求全部经 `_submit_coro`（`app.py:603-676`，`test_memory_queries_go_through_asyncio`）。
- 结果只投 `inbox{dict}`，`_dispatch` 的 `memory_*` 分支只调窗口 `apply_*`，**带 req_id 防旧结果覆盖**（`app.py:958-997`）；行为级验证 `test_dispatch_memory_events_no_db`（过期 req 被丢弃、无 DB 调用）。
- 聊天窗回车 / 新聊天按钮：Qt 侧只 `_submit_coro`（`test_qt_thread_only_submits_coros`）。
- 静音：`apply_mute_runtime()`（`app.py:60-83`）只改内存 `voice.mute`（`save=False`），不写 `config.json`（`tests/test_ui_s6.py::test_mute_runtime_override` 已锁）。

### C. 打开窗口不抢前台；用户动作路径前置 ✅

- **启动路径**：`host/ui/app.py:746-761` `_show_chat_at_startup()` 只调 `ChatWindow.show_visible_without_focus()`（`host/ui/chat.py:578-593`：只 `show()/raise_()` + `WA_ShowWithoutActivating`，**不调** `activateWindow` / `AttachThreadInput` / `SetForegroundWindow`）。
- **用户动作路径**：托盘「打开聊天窗」/双击桌宠/pet.menu → `app.py:1066-1078` `on_open_chat()`：`prepare_user_action_show()`（恢复「显示即聚焦」）→ `_focus_chat()`（Qt raise/activate + Win32 前台补偿）。
- **记忆库窗**：`app.py:542-577` 首次 `open_memory_window(..., activate=True)`（`host/ui/memory.py` 不设 `WA_ShowWithoutActivating`、`showNormal/raise_/activateWindow` 全套 + `_ensure_on_screen()` 屏幕外兜底），并且**已打开时也 `_bring_to_front`**（`app.py:579-597`，Win32 补偿可指定记忆窗 hwnd）；`memory_window_foreground_s4m` 11 项 + 本轮 `test_memory_window_user_action_bring_to_front`（单例 + 两次前置 + activate=True 接线）。
- 断言：`test_startup_visible_but_does_not_steal_foreground`（启动可见、无抢前台调用、输入框无焦点；源码级确认 show 方法无 activateWindow）、`test_user_action_path_brings_chat_to_front`（托盘触发后 activeWindow + 聚焦）。

### D. 聊天窗与气泡文本一致性（回合结束权威文本）✅

同源证据：
- `host/integrate.py:1608` `final = str(done.get("text"))`——回合**权威最终文本**；
- 无语音/兜底路径 `:1644-1655` `_emit_turn_bubble(final)` → `:1817-1829` 发 `pet.bubble(mode=replace, text=final)`；
- 有语音路径 `:1634-1639` `_sync["text"] = final`，`SpeakStart` 时 `_sync_on_speak_start` 用同一 `text` 出气泡；
- `host/ui/app.py:208-228` `turn_done.reply = result["text"]`（= 同一 `final`）→ `:868-882` `_finish_stream` → `chat.end_stream(reply)` → `host/ui/chat.py:473-532` 用最终文本**整段替换**流式残片（task-20 缺字修复）。

行为级断言（`test_chat_and_bubble_share_authoritative_text`）：用假 brain 流式发残片「那、」、done.text 给完整权威句 →
`turn_done.reply == 气泡终稿 replace 文本 == 最终句`，聊天窗残片被替换（「那、」不残留），三处**逐字一致**。
无语音回合按设计=「流式 append 气泡 + 收尾 replace 终稿」各一条（append 是旧行为，replace 才是权威终稿）。

### E. 入口 / 退出 / 单实例 ✅

- **右键菜单**（`pet/window.py:599-645`）：D-060 5 项（隐藏宠物 / 打开聊天窗 / 记忆库… / 退出（结束宠物进程）/ 缩放重置为 100%）+ task-37「**服装**」子菜单 + task-38「**窗口置顶**」；两项显式命令走 `pet.menu`，不再合成 hit（`test_pet_context_menu_items`；运行级由 `tests/test_menu_s2.py` 67 断言覆盖）。
- **托盘**（`host/ui/tray.py:91-196`）：opener 注入式 6 项 = 显示宠物 / 打开聊天窗 / 设置… / 记忆库… / 静音（口型照发、不写声卡）/ 退出；`UiBridge` 注入 `settings_opener=self.open_settings`、`memory_opener=self.open_memory`（`test_tray_entries`）。
- **退出**：托盘退出 → `app.py:1114-1136` `_request_stop` → 等 `run_future`（25s 上限）→ `_stop_async_loop()` 停线程（`test_single_instance_guard_and_clean_quit` 源码断言）；pet 右键退出 → `pet.error{user_quit,fatal}` → `host/integrate.py:1051-1068` host 同步 `_request_stop`（`tests/test_integrate_quit.py` 6 项锁分支）。
- **单实例**：`run.cmd:48-67` 用 `Get-CimInstance Win32_Process` 过滤 `pet.main.py`，命中则打印 `[X] another mashiro instance is ALREADY running.` 并 `exit /b 2`（`test_single_instance_guard_and_clean_quit`）。

### F. 「设置窗持久化」现状口径（与任务卡描述不同，重要）⚠️

任务卡写「设置窗：缩放/置顶/语音开关持久化」，但**当前代码没有这个能力**：
- `host/ui/settings.py:1-15` 明确「**本模块从不写 config.json，也不调 cfg.set()/cfg.save()**；持久化 + 运行时 apply 属下一批接线任务」；
- `SettingsDialog.save()`（`settings.py:897-928`）只校验 → 产 payload → 调 `on_save`；`UiBridge.on_settings_saved()`（`app.py:522-531`）只记日志 + 聊天窗提示「v1 尚未接持久化/生效」；
- 已实现 3 页（角色与模型 / LLM / 语音·ASR）；**缩放/置顶在「聊天与显示」页，标注「批次 B」未实现**；感知/主动、聊天与显示、关于 3 页是占位说明。
- 缩放/置顶的**真实持久化路径已实现且被测试锁着**：Ctrl+滚轮 → `pet/main.py:_save_scale()` `缩放已保存: pet.scale=`；右键「窗口置顶」→ `pet/main.py:_save_always_on_top()` `置顶已保存: pet.always_on_top=`。
- 语音开关：托盘「静音」是**运行时覆盖不落盘**（设计如此）；持久化只能改 `config.json` 后重启。

→ 结论：验收清单已按**真实现状**写（`docs/acceptance-ui.md` §4/§11：设置窗草稿态 + 真实持久化路径分开验；并把「设置窗内改缩放/置顶并落盘」列为**未实现功能**）。**需 Lead/用户拍板**：接受「持久化走 pet 路径」口径，还是把 M5 批次 B（设置窗写盘 + 运行时 apply + 缩放/置顶页）排进后续任务（本任务边界不允许改产品代码，故只记录不实现）。

## 4. 风险 / 遗留需真机项

1. **真机点击链未端到端自动化**：本轮把「pet 发送 → 契约校验 → host 分发 → inbox → 开窗」分段全覆盖，但 `pet 真鼠标右键 → 真 Qt 菜单 exec → 真总线 → 真窗口前置` 仍需真人点一次（清单 §3.1/§3.2/§5.1/§6.1 已给逐步判据 + grep）。
2. **设置窗持久化缺口**（§3.F）：任务卡要求项与代码现状不符；不是回归，是**未实现功能**，需拍板。
3. **`test_ui_s6` offscreen 偶发不稳定（历史债）**：本轮 3/3 通过，但 `progress-S6m` 记录过 0xC0000005/hang；若后续在重负载/CI 下偶发，归环境/用例不稳，不视为 S6 回归。规避：串行、开跑前无其它 Qt 重活。
4. **托盘「静音」不落盘**（设计口径，验收清单已注明，别当 bug 提）。
5. **聊天窗「记忆库…」按钮缺**：历史上因 offscreen 用例偶发崩溃已回滚，当前入口只有托盘/右键（清单 §11.3）。
6. **气泡拖动/双击复位**：离屏只能验证窗口 flags（`WindowDoesNotAcceptFocus`/`WA_ShowWithoutActivating`）、锚定/持久化接口；「跟手不跟手」必须真人拖（清单 §2.3，`docs/manual-checks.md ⑦` 有历史进程）。
7. **单实例守卫只在 `run.cmd` 启动器层**：直接 `python -m host.main --ui` 不受保护（设计如此，清单 §7 按启动器写）。
8. 换装 fit≈8s / 偶发 draw failed 属 S2/引擎分支（§78 待办），不在 S6 范围。

## 5. 与并行分支的边界 & 用户环境影响

- 本轮 `git status`（开跑时）：`host/proactive/rules.py`、`resources/proactive/rules.json`、`shared/config.py` 为 **greeting-rules** 分支修改中；另有 s2 临时目录、verifier 的 `tools/asr_ab.py`、`tests/test_memory_accept_s4.py` 等未跟踪文件。
  本任务测试**不 import `host/proactive`**；`shared/config.py` 只读 `DEFAULTS["ui"]`（与 greeting 默认值无关），10/10 全绿 → 未受并行中间态影响。
- 用户应用全程未重启：host PID 2220 / pet PID 26032 存活（13:03 启动），38480 未被本任务占用/干扰（测试用临时端口或纯离屏）。
- 未写用户数据：`config.json`（13:25:38.077）与 `data/mashiro.db`（11-27 13:35:44.357）在「本任务测试前后 mtime 完全一致」（复验：跑 `test_ui_accept_s6` + `test_settings_s6` 前后对比）；本任务没有任何实例化真实 `ConfigManager` 的写盘路径。`config.json` 的 mtime 变化发生在并行活动窗口，来源不是本任务测试。

## 6. 复跑

```powershell
cd "D:\mashiro dsh\app"
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"
# 新边界测试（71 项，~1s）
& $py -X utf8 tests\test_ui_accept_s6.py *> "_data\logs\s6-accept-test_ui_accept_s6.log"; "EXIT=$LASTEXITCODE"
# 全量 10 脚本串行（~15.4s；见本文件 §2 表格）
```
验收清单：`docs/acceptance-ui.md`（用户逐步点选用；§0 有日志 grep 速查、§10 有一行关键字表、§11 有已知缺口）。
