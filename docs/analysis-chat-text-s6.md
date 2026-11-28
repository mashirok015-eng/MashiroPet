# 聊天窗「回复部分字缺失」根因分析（task-20 / S6d）· @ 2026-11-23 10:52

> 现象（用户 2026-11-23 10:37 真机）：**同一条回复，pet 气泡正常，host 聊天窗里文字缺失/显示不全**
> （用户补充：是「部分字缺失」，无 emoji/特殊字符；「日志那边也能看到」= 最终文本完整）。
> 用户截图典型样例：聊天窗该条最后只剩「**那、**」。
>
> 结论：**已定位并确定性复现（不是字体、不是 emoji/生僻字、不是 HTML 转义）**，已修。
> 修复：`host/ui/chat.py` + `host/ui/app.py` + `shared/config.py` + `tests/test_ui_s6.py`。
> 关联：本文件为分析存档；五段式回执与自证见 `docs/progress-S6.md` §8.17。

---

## 1. 证据链（真机日志 → 代码）

真机日志 `_data/logs/run-20261123-101607.log`（用户 10:16 启动的实例，10:17–10:36 共 6 轮）：

```text
10:17:29 [turn #1] 收尾 outcome=ok ... actions=['uziuzi']        # 回复正常展示
10:34:02 [turn #3] 收尾 outcome=ok ... out=29
10:34:04 [bubble] 与语音同步出气泡 40 字：'诶，圣诞节……现在是十一月下旬，…'   ← 气泡=最终文本，正常
10:34:13 [ui] 回合收尾：outcome=ok actions=['surprised'] 流式 delta=25 段（第 3 次）
```

- 每轮聊天窗确实收到 **20/25/25/9/2/2 段 delta**（`[ui] 回合收尾：… 流式 delta=N 段`），
  说明 asyncio→Qt 投递没有丢事件、`_dispatch` 没有异常（日志无 `事件分发失败`）；
- 气泡文本来自 `done["text"]`/`integrate._sync["text"]`（**后处理后的最终文本**），所以气泡正常；
- 聊天窗正文只来自流式 delta；**旧的 `end_stream()` 只补一个换行，不用最终文本校正**。

因此只要「流式内容」与「最终文本」有任何差异，聊天窗就永久缺字 —— 差异从哪来？

## 2. 根因（确定性机制，非猜测）

代码链路：

| 位置 | 行为 |
|---|---|
| `host/brain/turn.py:364-379` | 每收到一段原始 token：`preview = postprocess.stream_safe_clean(已收到原文)`；**只有 `preview.startswith(emitted)` 时**才发增量 `delta = preview[len(emitted):]` 并更新 `emitted` |
| `host/brain/turn.py:399` | 收尾：`final_text = postprocess.clean_reply(raw_text, names=…)` |
| `host/brain/turn.py:447-451` | 尾量补发：**同样要求 `final_text.startswith(emitted)`** 才补发 `final_text[len(emitted):]` |
| `host/ui/app.py::UiIntegration._echo` | 把每段 delta 投给 Qt |
| `host/ui/chat.py::append_stream_delta` | 只做追加（`_insert_plain`） |
| `host/ui/chat.py::end_stream`（旧） | 只补 `"\n"` —— **不对正文做任何校正** |

关键：`clean_reply` **不是针对前缀单调的**。最典型是「结巴收敛 + 句首填充词删除」这条链：

1. 原文先到 `"那、"` → `stream_safe_clean("那、")` = `"那、"` → 发出 delta `"那、"`，`emitted="那、"`；
2. 原文再到 `"那、那个……"` → `clean_reply` 先把 `"那、那个"` 收敛成 `"那个"`，句首填充词规则再把
   `"那个……"` 整段删掉 → preview 变成 `""`；
3. `"".startswith("那、")` 为 False → **此后所有 token 都不再产生 delta**（流式永久停发）；
4. 收尾 `final_text = "浅仓同学，晚上好。"`，`final.startswith("那、")` 也为 False → **尾量补发也不做**；
5. 聊天窗最终只剩 `"真白：那、"`；气泡/DB 用 final_text → 正常。**与用户截图完全一致**。

## 3. 确定性复现（用真实 postprocess 公开函数，2026-11-23 @10:47 @offscreen）

输入原始流式分块：`["那、", "那个", "……", "浅仓同学，", "晚上好。"]`

```text
deltas = ['那、']  | emitted = '那、' | final = '浅仓同学，晚上好。'
final.startswith(emitted) = False → 旧代码尾量不补，聊天窗永久停在 '那、'   （缺 9 字）
```

同类（结巴开头都会中招；真机是随机哪轮模型「那、那个/嗯、嗯/我、我」开头，所以是「偶尔出现」）：

```text
raw='嗯、嗯……我在听。'      → 发出 '嗯、'，final='嗯……我在听。'   （缺 7 字）
raw='我、我……今天有点累。'  → 发出 '我、'，final='我……今天有点累。' （缺 9 字）
```

这正是「为什么气泡正常、聊天窗缺字、日志完整」——**三方来源不同**：
气泡/DB = `clean_reply` 最终文本；日志 = 最终文本（`out=` 来自 brain done）；
聊天窗 = 停掉的流式前缀。

## 4. 排除的候选（不作为根因）

- **字体族/字形 fallback**：`append_stream_delta` 的 `QTextCharFormat` 之前确实没设字体族（只有颜色），
  是**次要观感风险**，但不会让文字整段消失（`toPlainText()` 里字符仍在）——本轮一并显式补字体族兜底（见 §5-④）。
- **emoji/生僻字/稀有字符**：用户已明确「没有 emoji/特殊字符」；且本复现只用「那、」这种常用字。
- **HTML 转义（`_escape`）**：聊天窗回复正文走 `insertText` 纯文本，不经过 HTML；`_escape` 只用于
  用户行/系统行，漏 `'` 也只影响显示样式而非吞字。
- **`delta_end`/`turn_done` 丢失**：真机日志每轮都打「流式 delta=N 段（第 N 次）」，无分发异常。

## 5. 修复（最小改动，4 个文件）

| # | 文件 | 改动 |
|---|---|---|
| ① | `host/ui/chat.py` | `begin_stream()` 记录正文起点 `_stream_start_pos`；`end_stream(final_text: str | None = None)`：给最终文本则**整段替换**该条流式正文（「真白：」前缀不动）→ 聊天窗逐字等于权威最终文本；流没开始却给了 final → 补一条完整回复行（不插空「真白：」）；`None` 保持旧行为。`_fmt()` 显式 `setFontFamilies([系统 UI 字体, Microsoft YaHei UI, …])`。 |
| ② | `host/ui/app.py` | `UiIntegration._run_turn` 的 `turn_done` 事件新增 `"reply": result["text"]`（助手最终文本；`"text"` 仍是用户输入）；`_dispatch` 的 `delta_end` **不再提前收尾**，`turn_done` 时 `chat.end_stream(reply)` 校正。主动台词（`_run_proactive` 复用 `_echo/_echo_end`，无 turn_done）由 `_echo_end` 补一条 `turn_done` 收尾，避免流式状态永不闭合。 |
| ③ | `shared/config.py` | 新增 `ui.debug_turn_notes`（默认 **False**）：`turn_done` 的「（动作：…）outcome=…」调试系统行只在开关为 true 时追加（用户 11-23 明确要求默认不显示）。 |
| ④ | `tests/test_ui_s6.py` | 事件泵断言更新；新增 3 组回归：根因确定性复现 + 逐字一致 + 多轮无吞字 + 无未闭合流 + 字体族；`turn_done.reply` 字段契约；主动台词补 turn_done。**72/72 ALL PASS**。 |

## 6. 验证边界 / 需要用户补

1. 用户当前实例（10:16 启动）**跑的是旧代码**，修复需**重启 `run.cmd`** 才生效（本轮不重启/不杀用户实例）。
2. 重启后若仍见缺字：请截「聊天窗该条 + 同一时刻的气泡」图，并贴该轮 `_data/logs/run-*.log` 里
   `[turn #N] 收尾` / `[ui] 回合收尾` 两行（带 trace）——据 `trace` 可定位是流式停发还是别的显示问题。
3. `config.json` **未改**（`ui.debug_turn_notes` 由 `shared/config.py` DEFAULTS 兜底 False；
   需要调试行时在 config.json 加 `"ui": {"debug_turn_notes": true}` 再重启即可）。
4. 同批观察（不在本任务范围）：聊天窗每轮的系统行已默认隐藏；若用户还想要「回合完成」提示，
   可后续单独给开关/精简文案。
