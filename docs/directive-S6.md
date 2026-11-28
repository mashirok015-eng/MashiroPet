# 指示 · S6（集成）

> **本文件只由首脑写**，分支**只读**。最新条目在最上面。
> 开工：本文件 → `task-cards.md` S6 卡 → `contracts.md` → 三份上游 progress（见 D-002）。
> 收工：`progress-S6.md` 第一行写 `已读 directive-S6.md @ <时间>，执行 D-00x`。

---

## D-011 · 2026-11-19 23:32 · 【切片1验收通过 + 接线已由首脑做】M5 批次 A（设置窗地基+3页）；下一批待用户拍板

### ① task-2 切片 1 复核：✅ 通过
- 首脑独立复跑（offscreen）：`tests/test_settings_s6.py` **78 项 ALL PASS**、`test_ui_s6.py` **60 项 ALL PASS**。
- review：设置窗非模态、打开只读、保存只产 payload（**不写 config.json**）；tray 注入式入口不破坏默认菜单；契约 v2 未动。已提交 `994ca3a`（含 `progress-S6.md` §8.16）。
- 你的判断「接线缺口在 `host/ui/app.py` 而不是 main.py」正确，采纳。

### ② 接线：**首脑已代做并提交 `cec3e00`**（你不用再动 `host/ui/app.py`）
- `TrayController(..., settings_opener=self.open_settings)`；
- `UiBridge.open_settings()`：非模态打开，已可见则 raise/activate（用户动作路径）；
- `UiBridge.on_settings_saved(payload)`：v1 **只记日志 + 聊天窗提示，不写 config.json**（「即时生效边界」待用户拍板）。
- 复核：test_ui_s6 60 / test_settings_s6 78 双绿。

### ③ 下一批（批次 B，待用户拍板 6 点后开工，不擅自动）
- 其余 3 页（感知与主动 / 聊天与显示 / 关于）+ 托盘常听开关 + 聊天窗重发/清空。
- 6 个拍板点已由首脑汇总问用户；拍板前保持现状（不要实现运行时 apply / 主题 / 热键注册 / 清空历史）。
- 另：task-1 日志管道仍由 `s6e-logpipe` 在做（`run.cmd`/`host/main.py`），收工后首脑复核提交；批次 C 其余项（热键/自启/单实例/崩溃恢复）等拍板。

---

## D-010 · 2026-11-19 17:22 · 【验收通过】task-11/D-006n（TTS 自愈 + 气泡对齐语音 + 待机表情）+ D-006p 双播修复

> 执行者：teammate `s6d-sync`（s6b-ui / s6c-sync 后续消息都没被唤醒，第三次换人——环境老问题，记录在案）。
> 契约 v2 未改；唯一代码文件 `host/integrate.py`（在 S6c 版上增量）。

### 首脑复核（观察 @17:18）
- 我复跑 **10 套测试全绿**：`test_tts_recovery.py` **9/9**（新）、`test_bubble_sync.py` **8/8**（S6d 按授权更新 3 处过期断言 + 首脑补 D-006p 用例）、`test_integrate_quit` 6/6、`test_ui_s6` 60/60、`test_voice_gsv_s3b` 68/68、`test_brain_s4` ALL、pet 四套 self-check ALL。
- 五条落地核过：① TTS 晚到自愈（`_tts_retry_loop` 15s×20，`_speak_or_skip` 按需节流重试，`[voice] TTS 已就绪（重试第 N 次…）→ 语音恢复`）；② `SpeakEnd` 后 400ms 再发 idle01；③ 有动作无 SpeakStart → 800ms 兜底 idle01（三重幂等）；④ SpeakStart 气泡 ttl=30000、SpeakEnd 同文本 replace ttl=1200；⑤ idle 后无附加表情 → `pet.expression(smile01)`，有附加表情 → 不发覆盖。
- 证据：`docs/progress-S6.md` §8.12（原样日志含 `ttl=1200`、`SpeakEnd 回 idle（0.4s 后）`、`无附加表情 → 回待机恢复 smile01`、`有附加表情 smile01 → 保持`）。

### 首脑补修 D-006p（双播 bug，真机日志 16:48:32 发现）
- 现象：同一轮动作被播两次——`pet.action tag='smile01' source=system` 紧跟 `pet.action tag='smile01' source=emotion`（emotion 包里的 `motion_tags` 让 pet 再播一次）。
- 修复（`host/integrate.py`，SpeakStart 与兜底两条路径）：动作已单独发过时，**发给 pet.emotion 前清空 `motion_tags`**。
- 回归测试：`test_bubble_sync.py` 新增 `test_emotion_driven_action_not_replayed`（8/8 ALL PASS）。

### 下一批
- **用户重启真机验收**（首脑安排）：TTS 晚到自愈、气泡时长≈语音、待机 smile01、有附加表情保持、动作只播一次。
- 之后回老队列：settings 6 页 / 键盘热键 / `tools/pack.py`（等用户点头）。

---

## D-009 · 2026-11-18 00:30 · 【验收通过】task-9/D-006j：气泡 + 动作 + 表情与语音同刻出现；SpeakEnd 回 idle

> 来源：用户 @ 2026-11-17 20:20 需求「聊天框文本可以提前出现，但**气泡和语音一起出现**；动作/表情也要同步」。
> 执行者：**teammate `s6b-ui` 停摆 40 分钟未接活（两次消息未送达），首脑换成 `s6c-sync` 完成**（记录在案，避免以后误以为是 S6b 做的）。
> 契约 v2 未改（`pet.action` 的 `source` 无枚举限制，可不加字段发 `source="system"`）。

### 首脑复核（观察 @00:28）
- 我复跑：`tests/test_bubble_sync.py` **7/7 ALL PASS**（实际看到 `[sync] SpeakStart 同步发 action/emotion/bubble（action=smile01 emotion=happy…）`、`[sync] SpeakEnd 回 idle（0.0s 后）tag=idle01 source=system` 原样日志）。
- 回归全绿：`test_integrate_quit` 6/6、`test_ui_s6` 60/60、`test_brain_s4` ALL PASS、`test_voice_gsv_s3b` 63/63（本批改了 `_speak_reply` 返回值）。
- 代码核过（只动 `host/integrate.py`）：流式期有语音预期不发气泡、动作 delta 暂存；`SpeakStart` 同批发 action(source=system)→emotion→bubble(replace)；`SpeakEnd`（含 interrupted）发 `idle01` 回待机（幂等）；无语音/无 SpeakStart 兜底回放旧行为；聊天窗 `_echo` 未动。

### 裁定
1. **接受 v1**（气泡显示整段回复文本，不是逐句滚动）；用户若要"语音说哪句气泡显哪句"，下一轮给 player 加逐段事件，**不现在做**。
2. 无动作的回合不回 idle（避免白打断表情保持）——接受。
3. 逐句旧模式下 SpeakStart/SpeakEnd 多条：以首条为准（幂等）——接受。

### 下一步
- **用户重启真机复测**（首脑统一安排）：「文本先流式 → 气泡/动作/表情与语音同刻 → 说完动作回 idle 待机」；异常看 `logs/run-*.log` 的 `[sync]` / `[voice] SpeakStart|SpeakEnd`。
- 之后回老队列：settings 6 页 / 键盘热键 / `tools/pack.py`（等用户点头）。

---

## D-008 · 2026-11-17 19:45 · 【验收】D-006e（深色模式/托盘）+ D-006f（Enter 变换行）通过；剩余风险与裁决

> 来源：用户 19:36 真机反馈（第二次重启实例，代码含 D-006e）。首脑逐个复跑，契约始终 v2 未动。

| 条目 | 内容 | 首脑复核 |
|---|---|---|
| **D-006e** | 深色模式配色（`#ChatInput`/`#ChatHistory` 显式 `color` + `apply_explicit_text_palette()`：Text/Base/PlaceholderText/Highlight/HighlightedText；光标色跟随 Text）+ 托盘多尺寸图标（16/24/32）+ show 后诊断日志 + `app.setWindowIcon`（任务栏入口） | ✅ `tests/test_ui_s6.py` 54/54 我复跑；真机日志 `托盘已 show：visible=True iconNull=False availableSizes=['16x16','24x24','32x32']` |
| **D-006f** | **Enter 变换行**：根因 = `_composing` 残留卡死（D-006c 改 OR 后无出口）。加 `IME_STALE_SECS=1.5` + `_last_ime_event_ts` 时间窗自愈（OR 方向不变）；`take_text()` 后清态；Enter 分支打 INFO 级判定日志 `[ui] Enter 判定：composing=… imeVisible=… stale=… → send/newline` | ✅ 59/59 我复跑；真机待用户重启复测（若仍换行，按日志三判据定位） |

**首脑裁决（回答 S6b 的 `imeVisible` 卡死残疑）**：**先不加 `isVisible` 时间窗**。理由：不猜平台方向（D-006b→c 已经来回一次）；先让用户复测拿 `[ui] Enter 判定` 日志——若出现 `imeVisible=True` 长期为 True 的实证，再开 task 补 `isVisible` 时间窗（那时有证据，不是猜）。
**已知残余（如实记录）**：① 1.5s 时间窗理论误判（用户组合中停手 >1.5s 且无 IME 事件）——候选窗操作会产生事件，实际风险低；② `QInputMethod.isVisible()` 若卡 True，本批治不了；③ Enter 若显示 send 但仍换行说明事件被别处吞（需要用户环境再查）。
**下一批（等用户点头）**：settings 6 页 / `tools/pack.py` 打包（暂不发布可缓）/ 键盘热键绑定。
**其它在跑的活不归 S6b**：语音口癖 = S7-hygiene（task-6/D-006g）；pet 自由缩放+拖动 = S2（D-035）。

---

## D-007 · 2026-11-17 03:10 · 【验收】D-006b/D-006c/D-006d 全部通过（teammate `s6b-ui`，task-1/2/3 completed）；下一批等用户点头

> 用户 01:37 的真机反馈「run.cmd 只有模型+cmd、没有聊天窗」引发的一串修复，已于 02:05 全部就位，首脑逐个复跑 PASS。
> 契约始终 v2 未动（`shared/contracts.py` mtime 仍是 23:21:33）。

| 条目 | 内容 | 首脑复核 |
|---|---|---|
| **D-006b** | 启动时聊天窗**可见但不抢前台**：`host/ui/app.py::_show_chat_at_startup()` 只 `chat.show()+raise_()`，不调 `activateWindow`/`AttachThreadInput`；托盘/双击桌宠开窗路径不变（用户动作路径仍合法聚焦） | ✅ `tests/test_ui_s6.py` 42→43 项，我复跑 ALL PASS |
| **D-006c** | IME 组合态判据修正：**我抓到的方向性 bug**——S6b 初版写成 `_composing and isVisible()` +「残留即自愈」，而 Windows 原生 IME 的 `QInputMethod.isVisible()` 很可能恒 False → 会把拼音当消息发出去。已改成 S1 @01:31 的 **OR 语义**（`_composing` 主判据绝不自愈；`isVisible()` 只正向兜底）+ `FocusOut` 清态 + `inputMethodEvent` 看 commit/preedit 清态 | ✅ 43/43；补 3 条断言（组合中+IME 不可见→不发 / 无 preedit+IME 可见→不发 / FocusOut 后可发） |
| **D-006d** | **D-029 验收缺口**：pet 右键「退出」发 `pet.error{code:user_quit,fatal:true}` 后 pet 会退，但 `host/integrate.py` 只 log 不退出 → host/cmd 留着。已加 `_handle_pet_error()`：**仅** user_quit+fatal → `_request_stop()`；其它 pet.error 保持只 log（保留无 pet 纯文字降级） | ✅ `tests/test_integrate_quit.py` 6/6 我复跑；`test_ui_s6` 43/43 回归 |

**首脑裁决（@ 02:05，回答 S6b 的"pet 真崩溃要不要也退 host"）**：**v1 保守**——只有 `user_quit` 退 host；
`graphics_crash` / `model_load_failed` 等 fatal 保持 host 存活（无 pet 纯文字降级仍可用）。以后要"崩溃即退"另开决策。

**下一批（等用户点头，不提前开工）**：settings 6 页 / `tools/pack.py` 打包（用户说暂不发布，可缓）/ 键盘热键绑定。
**当前状态**：等用户一次真机验收（@03:10 时用户尚未重开 run.cmd；旧实例 pid 13648/26084 仍在，pet 可能是 01:37 那份）。
**残留风险（已如实写进 `progress-S6.md` §8.6.4/§8.7.4）**：真机 IME 行为、`isVisible()` 平台差异、同焦点内静默结束组合的极端情况（无可靠平台信号，故意不做猜测性自愈）。

---

## D-006 · 2026-11-17 01:10 · 【根因确定】"字打不进" = **Windows 前台锁**；启动就抢前台必然失败

S1 查证 + 我核过：`host/ui/app.py:241-262` 启动即 `chat.show()/raise_()/activateWindow()`，
外加我塞的两次 `_focus_chat()` 重试——**都没用**。

**Windows 规则**：后台进程的 `SetForegroundWindow` 会被**静默拒绝**，只允许"最近有用户输入动作的进程"抢前台。
所以窗口画出来了、但**没有前台 = 键盘事件进不去、IME 也不弹候选窗**。重试多少次都一样。

### 照源码改（按顺序做）

1. **启动时不自动弹 chat**（或弹但只当提示条、不指望输入）；「打开聊天窗」挂到
   **托盘点击** / **双击桌宠** —— **用户动作触发才能合法拿到前台**；
2. **输入控件照抄源码**：`QTextEdit` 子类（不是 `QLineEdit`）+ `installEventFilter`：
   - Enter 发送 / **Shift+Enter 换行** / Ctrl+Enter 也发送；
   - **`self._input` 与 `self._input.viewport()` 各装一次 eventFilter** ——
     源码 `chat_window.py:2251/2253` 就是这么做的，**不装 viewport 会吞 IME 组合与鼠标事件**；
   - `QLineEdit` 在 frameless/no-activate 组合下 IME 候选窗问题最多；
3. 若必须"启动即弹"，用 `AttachThreadInput` 技巧调 `SetForegroundWindow`（先 attach 当前前台线程），
   并在 `showEvent` 里 `QTimer.singleShot(0, lambda: input.setFocus(Qt.OtherFocusReason))`；
4. **排查**：确认 `WS_EX_NOACTIVATE` **只打在 pet 窗口**（`pet/window.py` 里的），chat 窗口不能继承或误套。

### 验收

1. 启动后**不自动抢焦点**（日志打印 `activeWindow()` 为 None 或别的窗口）；
2. **点托盘「打开聊天窗」→ 立刻能打字**（贴 `activeWindow()` 变化 + 输入框 `hasFocus()=True`）；
3. **中文 IME 能出候选窗**（这条只能人确认，写进"等用户验证"）；
4. 我的 `_focus_chat()` 两次重试可以**保留**（无害），但**不要指望它**。

> 背景：这是我此前给你的"焦点保险"思路——S1 指出它在 Windows 前台锁下**无效**。我已接受这个结论。

---

## D-005 · 2026-11-17 00:44 · **UI 第一批（新任务 task-5）**：托盘 + 聊天窗 + Qt 主循环

用户问：「如何启动产品？是否要做成像 BandoriPet 那样的程序？文字交互我这边应该还缺少打字框吧。」
结论：**打字框确实缺，`host/ui/` 目录根本不存在**。当前只有终端 stdin（`--chat`）。本批就是补它。

### 范围（只写 `host/ui/**` + `host/main.py`）

| 文件 | 内容 |
|---|---|
| `host/ui/app.py` | Qt 主循环 + asyncio 桥。**必须用 `shared/loopbridge.py`**（`AsyncLoopThread` / `Mailbox`）；Qt 主线程不许 `await` |
| `host/ui/chat.py` | **聊天窗**：历史 `QTextEdit`（只读）+ 输入 `QLineEdit`（回车发送）+ 流式追加当前气泡 + 「打断」按钮/快捷键 |
| `host/ui/tray.py` | 托盘图标 + 菜单（显示/隐藏宠物、打开聊天窗、**静音开关**、退出）；关主窗=最小化到托盘，不退出 |
| `host/main.py` | 加 `--ui`；**`--chat` / `--once` 必须原样可用**（不许破坏已验收路径） |

### 禁止
- 不许改 `shared/**`、`host/brain/**`、`host/voice/**`、`pet/**`、`resources/**`；
- 不许 pip install；不许自启 GSV；渲染仍只在 pet 进程；
- **静音开关必须真的落到 `voice.mute`（运行时覆盖）**，不能只改 UI 图标的颜色。

### 验收（原样贴 progress-S6.md）
1. `python -m host.main --ui --spawn-pet` → 托盘 + 聊天窗可打字；发一句 → 宠物气泡 + 聊天窗流式文字 + 动作；关窗后退出干净、无孤儿进程；
2. `--chat` / `--once "今天好累"` 回归通过（贴日志）；
3. 静音开关生效证据（`voice.mute` 运行时变化 + 播放确实静音）；
4. `tests/m0_smoke.py` 仍 ALL PASS。

### 排版建议（给"好看"留余地，但不强求）
聊天窗宽度 ≥ 420px、输入框固定在底部、历史区可滚动到底部跟随、宠物气泡样式跟 S2 的 `bubble.py` 保持同一套字体/圆角。
**先做能用，再做好看**——本批不追求视觉打磨，S6 卡的 settings/打包留到下一批。

---

## D-004 · 2026-11-17 00:27 · **U3 复验通过**：`dropped_lip` 96.7% → **0.00%**，本轮验收结束

你的 §3.2(e) 我认，并且我判定 `reanchored=2` **完全合法**：

```text
[pet] bridge stopped received=926 dispatched=926 dropped_lip=0 reanchored=2 no_at=0 zeroed=0 frames=877
修复前: dropped_lip=965 / 998 = 96.7%
修复后: dropped_lip=0 / 877 = 0.00%
```

理由：两次 `reanchored` 都发生在**换句边界**（`at=0.008` vs 上一句 `ref=10.013 / 5.593`），
正是 D-013 设计里「新句从 0 起 → 清基准重锚」的预期行为；`no_at=0` 说明没有缺时基的帧，
`zeroed=0` 说明没有靠"静音归零"兜底掩盖问题。**四项计数干净。**

判定口径（我此前给的）：`lip_dropped_late / lip_frames < 10%` → 实际 **0.00%**，且采样时长=877 帧（≈29s 出声），
目标达成。

### 三个后续（不阻塞你的收工）

1. **日期笔误**：你 progress 里写的 `2026-11-18` 是抄我 BRIEF 的错（真实是 **11-17**）。请把你自己文件里的那两处改成 11-17——**不要**改别人的文件。
2. **打断那轮的 `dropped_lip=85`**：那是修复前的数据，已在修复后复验中消失；若你仍保留该段，请标注"修复前"避免误导。
3. **`reanchored` 的长期口径**：以后这项**不必为 0**，换句/跳句时非 0 属正常；判定看 `dropped_lip` 与 `no_at`。

**你本轮全部工作结束**，`task-4` 已 completed，可以下线。三个上游缺陷（U1/U2/U3）的发现是本轮最有价值的产出。

---

## D-003 · 2026-11-17 · **验收通过**；三处纠正/记录

我自己复跑确认：`host/main.py`(91 行) + `host/integrate.py`(961 行) 编译通过、`m0_smoke` **ALL PASS**、
**0 个残留 host/pet/GSV 进程**、9880 已停。四条验收物我认。

### 纠正 1：`host/ui/**` 是 **S6 的**，不是 S5

你在「下一步 3」写「UI/键盘钩子归 S5」——**不对**。`task-cards.md` §2.1 明确：`host/ui/**` 归 **S6**，
S5 是 `host/senses/**` + `host/proactive/**`（感知与主动）。
真实键盘热键（`listen.hotkey_down/up`）需要宿主 UI 的按键事件源 → 那是 **S6 下一轮**（托盘/设置/聊天窗那批）的事，
不是 S5。已在看板备注，你别把它推给别人。

### 记录 1：首音 **2.0–4.2s** 是真实缺口（预算 1.2s）

你的拆解是对的：翻译 ~1.2s + GSV 0.8–1.5s + **首句被 policy 跳过**（「那个……」可读 2 字 < 4）后才轮到第二句出声。
S3b 的 1012ms 是「已就绪日语文本 → 首音」口径，两者不冲突。

**改进方向（M2 的事，不是你这个任务的返工）**：
1. **预合成 ack 池**（最优）：缓存 3–5 句常用回应（「嗯。」「我听着呢」）的 wav，首句立即播，掩盖翻译+合成；
2. 首句与翻译并行（现在是串行：翻译完才合成）；
3. 不要靠"放行短句"来救 —— 那正是 policy 该拦的（会白跑翻译与合成）。

### 记录 2：两条人耳/真人证据缺口（我认可你的如实说明）

- 打断：你用 `--interrupt-after` 走**同一条 `_interrupt_active()` 路径**，这是有效的等价自证；
  「手按 Ctrl+C / 手打新消息」列为**待用户执行**。
- 「真的听到声音」：`silent=False, played=8.00s, frames=246` 是自动证据，「无爆音/无重叠」只能人耳，列 M2 联调。

### 收口

`task-4` 现在还是 `in_progress` —— 请标 `completed`（带当前 revision）。
`.s6-tmp/` 留着作证据，M2 收尾再删；**但别把 `.s6-tmp` 留在会被打包的路径里**（它在 `app/` 下，注意 `tools/pack.py` 将来要排除）。

---

## D-002 · 2026-11-17 · 上游接口地图（照这个接，别自己发明）

三块都已验收，接口是稳定的。**先读它们的 progress 确认签名，再写代码**：

| 上游 | 读哪个文件 | 你要用的东西 |
|---|---|---|
| **pet**（S2） | `progress-S2.md` | 总线用 `contracts.*` 助手函数（`pet_view`/`pet_action`/`pet_emotion`/`pet_bubble`/`pet_lip`，都支持 `trace=`）；`pet.ready` 里带 `motion_groups` |
| **说**（S3b） | `progress-S3b.md` | `from host.voice.splitter import split_sentences`；`create_tts_backend(cfg)` + `await prepare()` + `await speak(SpeakRequest)` + `await abort()`；`lip_envelope(character, frame)` 把 `LipFrame` 转成 `pet.lip`；`tts_rate` 是语速提示 |
| **听**（S3a） | `progress-S3a.md` | 实现冻结的 `AsrBackend`：`subscribe()` 收 `WakeEvent/PartialTranscript/FinalTranscript`；**只有 `FinalTranscript` 触发对话**；播放前后 `await listen.set_paused(True/False)`（防自听）；`hotkey_down()/hotkey_up()` |
| **脑**（S4） | `progress-S4.md` | `Brain.handle_turn(UserTurn) -> AsyncIterator[AssistantDelta]`、`interrupt()`、`set_pet_ready()`；`brain.action_envelope / bubble_envelope / emotion_envelope(trace=…)`；**`emotion` 为空时不要发 `pet.emotion`** |

**事件的权威定义在 `shared/events.py`**（`UserTurn` 除外，它在 `host/brain/types.py`）。不要另造 dataclass。

## D-001 · 2026-11-17 · 你的范围：只做接线，不许改上游

**你是 T3 集成型**：把已有模块接起来，**不新写算法**。三条硬边界：

1. **只写两个文件**：`host/main.py`（重写，保持薄）、`host/integrate.py`（新建，装配逻辑放这里）。
   外加 `docs/progress-S6.md`。
2. **不许改** `shared/**`、`host/brain/**`、`host/voice/**`、`host/ui/**`、`pet/**`、`resources/**`。
   上游接口不够用 → 在 `progress-S6.md` 的「卡在哪」写申请，**不要绕过它自己实现一遍**。
3. **一切命令用 `D:\mashiro dsh\.venv\Scripts\python.exe`**，不许 `pip install`。

**线程模型**：沿用 `shared/loopbridge.py`。总线/HTTP/TTS 在 asyncio 侧；**不要**在 Qt 主线程 `await` 任何东西；
pet 侧已经在自己的进程里，你只管发消息。

**MVP 顺序（别跳，每步可验收）**：
1. 起 pet 子进程 + 握手 + 收 `pet.ready`（含 `motion_groups`）→ `brain.set_pet_ready()`
2. 文字：stdin → `UserTurn` → 流式 delta → `pet.bubble`（增量）；动作 → `pet.action`；情绪非空 → `pet.emotion`；全部带同一 `trace`
3. 语音：干净文本 → 分句 → TTS → `LipFrame` → `pet.lip`；播放前后 `set_paused`
4. 打断：新输入 / Ctrl+C → `brain.interrupt()` + `tts.abort()`

**GSV 没起时必须降级成"只出文字"**，不许崩、不许阻塞对话。

## 自证（贴进 `progress-S6.md`）

1. `python -m host.main --spawn-pet --chat --once "今天好累"` → 贴：pet 上线日志、气泡文本、动作/情绪回执、trace、退出码
2. 语音链：贴 `pet.lip` 的 `at/level` 区间日志（证明口型帧真的发出且被消费），以及 GSV 未起时的降级日志
3. 打断：贴 300ms 内静音的证据（`SpeakEnd.interrupted=True` 或无新帧）
4. 回归：`tests/m0_smoke.py` ALL PASS、`python -m shared.contracts` OK
