# BRIEF · 一页纸现状（任何会话开工先读这一页）

> 读者：新接手的首脑、回来复核的**老首脑（S1）**、以及任何被临时叫进来的会话。
> 维护者：首脑。每条都要带 `@ HH:MM`——今天已经因为时间对不上误判过一次。
> 写于 **2026-11-17 00:26**（⚠️ 早先本文件误写成 11-18，被老首脑抓出；系统时间就是 **11-17**）。

## 0+. 现任首脑接手快照 @ 2026-11-17 01:58（新会话；读这一节优先于下文过时处）

| 项 | 状态 |
|---|---|
| **测试基线** | ✅ 11/11 全绿 @01:36（附加 `tests/test_window_s2.py` ALL PASS @01:40）。**坑**：`voice_asr` / `ui_s6` / `m0_smoke` 三项在 DSH workspace-write 沙箱内会被误拦（临时目录 0700 ACL / 子进程管道 EPERM），要一次性 `danger-full-access` 跑；不是代码回归。详见 `progress-lead.md` §9.3 |
| **哨兵 / 看板 / GSV** | ✅ 哨兵已挂（01:35:38，唯一一个）；看板 8788 已起；GSV 9880 在跑 |
| **P0-1 半个头** | ✅ 已修（S2 删 `QVBoxLayout` 改 `setParent+setGeometry`，`widget.pos` 300ms 不反弹，PNG 全身完整） |
| **P0-2 打字/光标/IME** | 🟡 D-006 已重写（启动不抢前台 + 用户动作开窗 + `QTextEdit` 子类 + `viewport` eventFilter）；**但真机还打不开聊天窗**（用户 01:37 反馈：只有模型+cmd；双击模型/托盘都没入口）→ 两条修：S6b 启动可见（`task-1`）+ S2 修 150% DPI 整窗穿透（`directive-S2.md` D-032） |
| **P0-3 关不掉** | 🟡 D-029 右键菜单**代码已就位**（含自动化验，S2 `progress-S2.md` @01:25）；剩下"真机右键→退出"验收——但被上面的 DPI 穿透挡住，修好才能验 |
| **S7 口癖（P8）** | **用户 01:46 裁决 = C 单轨**（就用现在这样，文本轨也压）：已记 `TASKS.md` §8；6句×4指标量化挂起 |
| **交接文件过时处** | `HANDOVER-LEAD.md` §3 的「D-029 未做」、§8 的「人设两段为空」都已过时，以本节/`progress-lead.md` §9 为准 |
| **当前唯一优先级** | ① 让用户能打开聊天窗并打字（S6b + S2 DPI）② 用户真机验：打字/光标/IME + 右键→退出 + 口吻（人耳）③ 都过了再谈 M4/M5——**用户明确说不急加功能** |

---

## 0. 老首脑（S1）怎么参与

1. **读**：本文件（一页纸现状，§8 是我判断错的事，§9 是容易误判的点）。
2. **写**：把你的复核意见写到 [`review-S1.md`](review-S1.md)（**那里是你的写入口**，我只读不写）。
   标题必须带 `@ HH:MM`；只写判断与意见，不改代码、不改其它 `docs/*.md`。
3. **我会收到**：哨兵脚本现在同时盯 `progress-*.md` 与 `review-S1.md`，你写完我会被叫醒并逐条回话。

请重点复核三处（详表在 `review-S1.md` 顶部）：① 口型是否该移植 `tts_manager.py`（§7）；② C3「裁窗口不改 scale」（D-014）；③ `viseme.py` 改成移植件是否够，还是该整体重来。

## 1. 一句话

Windows 桌面 Live2D 电子伴侣（v1 = 仓田真白）：透明置顶、文本/语音对话、常听、桌面感知、主动开口；最终开源二创。
技术形态：Python 3.12 + PySide6 + **移植 BandoriPet 载体层**（LuaJIT Live2D）+ GPT-SoVITS + faster-whisper + 本地 JSON 总线（host/pet 双进程）。

## 2. 现在到哪（@ 2026-11-17 00:26）

| 里程碑 | 状态 | 证据 |
|---|---|---|
| M0 骨架 | ✅ | 契约 **v2**；`m0_smoke` 6/6；bus 6/6（含新加的唤醒回归）；loopbridge 9/9 |
| M1 载体 | 🟡 能渲染 | 真 Live2DRenderer 实测：**`casual_winter-2023` 33 动作 / 11 表情 / GL 4.6**（口径：组数取决于 `base_group_name()` 归一化，按"去尾号"算是 18 组；旧 `casual-2023` 是 **37 动作**——用户中途换过服装）；气泡与整窗动效已真实现；双穿透/拖拽 DPI/多屏已写（C3 裁窗待按 D-016 解耦） |
| M2 出声 | 🟡 能出声 | GSV 真机首音 **1012 ms 均值 / 1028 最差**（已就绪日文）；翻译真 key **680/955/892 ms**；**口型在重做** |
| M3 大脑 | ✅ | S4：15/15 自证 + 34 单测；真模型首字 **343–601 ms**，称呼「浅仓同学」，缓存命中 6912/7280 tok |
| 集成 | ✅ | **第一个"能对话的完整程序"已存在**：`python -m host.main --spawn-pet --chat`（文字链 + 气泡 + 动作/情绪 + 同 trace） |

环境：venv `D:\mashiro dsh\.venv`，探针 **12/12 PASS**。模型 `D:\mashiro dsh\dig\models\mashiro\casual_winter-2023`。

## 3. 谁在做什么（@ 00:20）

| 会话 | 通道 | 状态 |
|---|---|---|
| **S2** 载体 | 用户手动会话 | 🟡 已读到 D-020；在做 **D-016 裁窗（canvas/window/offset 换算，不动 paintGL）→ D-019 `window.py` 对照表 → soak 回填 → manual-checks.md** |
| **S3b** 说 | Agent Team（收工） | 🟢 口型已改成移植件（45/45）；`at` 首帧时序修好；静音开关可用 |
| **S6** 集成 | Agent Team（收工） | 🟢 `integrate.py` 1074 行 + `main.py` 108 行；三个上游缺陷全由它实测发现 |
| **S3a** 听 | Agent Team（收工） | 🟢 18/18；剩 1 条只有人能做：真麦 `--mic 10` |
| **S4** 大脑 | Agent Team（收工） | 🟢 9/9 验收全覆盖 |
| S5/S7/S8 | 未开工 | M4 / 等样本 / M6 |

## 4. 铁律（违反会返工）

1. **契约只读**：分支不许改 `shared/contracts.py` / `contracts.md`；要字段 → progress 里申请，首脑改 + 版本号 +1。
2. **环境只用一个解释器**：`D:\mashiro dsh\.venv\Scripts\python.exe`。系统 3.9 与 DSH 共享解释器都不许用。不许自己 `pip install`。
3. **只写自己目录**；`docs/` 下只写自己的 `progress-<会话>.md`。
4. **汇报与指示走文件**：`directive-<会话>.md`（首脑写、最新在上）/ `progress-<会话>.md`（分支写、五段式）。
5. **一切带时间戳 `@ HH:MM`**：回执、progress 每轮标题、directive 条目标题、给首脑的消息。
6. **「自证输出」必须贴原样日志**，不许只写"通过了"；不许为了过验收去改判定标准。

## 5. 现行硬决策（不要再讨论）

契约 v2（`pet.lip.at` / `pet.ready.motion_groups` / 信封 `trace` / 重连重发 ready / payload 校验）。
双进程 + 本地 TCP JSON 总线。人设 = pet 原生 `characters/<名>/{A_*.md,soul.md}`（`compiled.md` 禁用）。
感知只做前台窗口/进程/空闲，不截图。动作 = 文本标签 `[tag]`，不用 tool call。
模型 v1 只用自带 mashiro。GSV 非流式短句 + 分句队列。口型与动效参数**一律照抄 BandoriPet**，不自己调数值。

## 6. 已知缺陷 / 缺口清单（@ 00:20）

| # | 问题 | 现状 |
|---|---|---|
| U1 | 真机 GSV：`aux_ref_audio_paths` 必须 `[]` 不能 `null`；`parallel_infer=false` 首音快 25% | ✅ spec 文档已更正；**运行期真正保证 `[]` 的是 `host/voice/gsv.py:189` 的硬编码**（`voices.json` 里根本没有这个键——别以为改 json 就生效） |
| U2 | `translate.py` 的 400 tokens 被推理模型 `reasoning_content` 吃光 → 空译文 → **整条语音链静音**且伪装成"不需要翻译" | ✅ 我改 `aux_model=deepseek-chat`；S3b 已加 `thinking=disabled` + 空译文重试 + 非静默失败（41/41 单测） |
| U3 | 口型级联丢弃：S3b `player` 首帧 `at=0` 提前发 → 200ms+ 空档；S2 `_handle_lip` 重锚死锁 → **96% 帧被丢** | ✅ **已修复并复验（@00:26，真 GSV 静音自证）**：`dropped_lip=0 / 877 帧 = 0.00%`（修复前 965/998=96.7%）；`reanchored=2` 均在换句边界=`合法重锚`；`no_at=0`、`zeroed=0` |
| U4 | 端到端首音 **2.0–4.2s**（预算 1.2s）= 翻译 1.2s + GSV 0.8–1.5s + 首句被 policy 跳过 | ⬜ 改进方向：**预合成 ack 池**（M2） |
| U5 | 口型生产端曾"重造轮子" | ✅ 已纠偏：`viseme.py` 现在是 `tts_manager.py` 的移植件（45/45 单测，系数逐值锁定）；见 §7 |
| U6 | **环境债**：`resources/models/mashiro` 是指向 `dig/models/mashiro` 的 junction（dev only） | ⬜ 打包（S6 的 `tools/pack.py`）会拿到悬空链接；M5 前必须换真实目录 |

## 7. 口型：**移植**，不许新造（@ 00:26 按老首脑复核修正）

原作在 `dig/app-320/tts_manager.py`。**S3b 已按此交付**（`viseme.py` 变成移植件，45/45 单测，系数逐值锁定）。

### 7.1 要搬的东西（比上一版多 1 正则 + 4 估计函数 + 5 使用点）

| 要移植的东西 | 行号 | 说明 |
|---|---|---|
| `_WORD_RE` | `:28` | 拉丁词切分正则 |
| `_VISEME_POSES` | `:257` | 7 个 viseme → `(PARAM_MOUTH_OPEN_Y, PARAM_MOUTH_FORM)` |
| `_estimate_viseme_units` | `:268` | 文本→viseme 总入口（按 token 分流） |
| `_estimate_latin_word_visemes` | `:291` | 英文双字母规则（`mb/mp→mbp`、`oo/uu/ew/you→uw`…） |
| `_estimate_kana_visemes` | `:330` | 假名按行分类（ま行→mbp、ふ→fv、い行→iy…） |
| `_estimate_units_per_second` | `:350` | 语速（en 10 / ja 8 / 其它 7 units/s） |
| `prepare_lip_sync_text` | `:767` | 整段文本 → viseme 队列（本体只有一行，干活的是上面那族） |
| `_allocate_chunk_visemes` | `:797` | 音频块 → 逐帧 viseme 分配 |
| `_audio_callback` 能量段 | `:865-867` | `level = max(level, min(max(rms*4.0, peak*0.35), 0.55))`（**只有抬升即时**） |
| `_update_mouth_pose_for_range` | `:880` | 当前块的 viseme → `(mouth_open_base, mouth_form_base)` |
| `_emit_level` | `:892` | 33ms 一发（见 7.2）；**收尾分支 `:903-918`** 是"嘴闭合"的唯一出口 |

### 7.2 三处容易写错的地方（我上一版转述错了，以此为准）

1. **闭口分支的判据是 `if self._mouth_open_base < 0.05:`（`:896`）** —— 代码**从不按 viseme 名判断**；
   命中时 `mouth_open = min(level*0.2, 0.04)`（**仍随音量微动，不是恒零**）。
2. **`activity = min(1.0, level/0.18) if level > 0.01 else 0.0`（`:900`）** —— 有 `level>0.01` 门；
   且 `activity == 0` 时 `mouth_form` 强制 0（`:902`），否则静音时 form 会乱跳。
3. **收尾**：`done and level < 0.01` → `emit(0,0)` + `playback_finished`（`:903-918`）。

### 7.3 顺序契约（漏了会静默退化）

**`prepare_lip_sync_text()` 必须在 `enqueue()` / `_allocate_chunk_visemes()` 之前调用。**
反过来的话 `_pending_visemes` 为空 → `_allocate` 用 `neutral` 补齐 → **全程嘴型中性且不报错**，
把 bug 伪装成"参数没调好"。我们的实现里也有同样的 neutral 兜底，所以这条必须写死。

### 7.4 只允许改接口壳

Qt `Signal`/`QTimer`/`QThread` → 我们的 `LipFrame` 事件 + 30Hz 调度 + `voice.mute` null sink；
**系数、分支、表一行不改**。**不要整体回滚 `viseme.py`**（错的只是"文本规则族"与"推进时机"两处内部实现，
外壳——`at` 媒体时基、`played_seconds`、事件、null sink——已经写对，回滚等于把对的壳重写一遍）。
移植清单（搬了什么/改了哪几行/为什么）见 `progress-S3b.md` 第三轮。
**有意偏差与已知风险**见 [`port-notes-voice.md`](port-notes-voice.md)（含 `begin_chunk` 每句归零、`LipSyncState` 跨线程无锁）。

## 8. 我（现任首脑）判断错过的四件事（给后任的警示）

1. **把 S3b 定成 T2 新建** → 口型重造轮子（应为 T1 移植 `tts_manager.py`）。教训：**凡 `dig/` 里有现成实现的，一律先查再定任务类型**。
2. **`LatestQueue` 不唤醒消费者** → 纯口型流被饿死（797 帧 → 收到 0 帧），从 M0 潜伏。教训：**测试没覆盖的那条路径就是 bug 的藏身处**（我原来只测"发完再取"）。
3. **`m0_smoke` 断言耦合日志字面量**（`"bubble:"`/`"view:"`）→ S2 改日志措辞就误报。教训：**测试断言"消息类型/行为"，不绑日志文案**。
4. **哨兵脚本一天写挂三次**（GBK 编码 / 未定义常量 / 先 print 后落盘）→ 通知丢失。教训：**先落盘、再打印；摘要生成包 try/except；工具自己要有自测**。

## 9. 容易误判的点（新读者必看）

- **"模块自证绿 ≠ 链路绿"**：三个上游缺陷（U1/U2/U3）全部是 S6 跑「真机 + 12 秒 + 端到端」发现的，我的单元测试一个都没抓到。
- **S2 与 S6 的 progress 风格不同**：S2/S4 把新一轮**顶到最上面**，S3a/S3b/S6 **追加在末尾**——读的时候两头都看。
- **时间对不上就是版本对不上**：S2 曾按 D-011 干活，而 D-013/D-014 已写好却没被读到 → 所以现在一切都带 `@ HH:MM`。
- **不要相信未实测的数字**：今天已发生两次「文档说 A、真机是 B」（`aux_ref_audio_paths`、`parallel_infer`）。
- **GSV 服务不自启**：`127.0.0.1:9880` 需要人/脚本起；不在就跑「只出文字」降级路径，不许崩。
- **请老首脑复核时，必须给他「观察时刻 + 相关文件 mtime」**：他的读是**点快照**，而分支在持续改文件。
  今天他差点据一个**已经不存在的符号**（`build_track`）报"树断了"——查的是移植前的旧版。
  同理我们自己引用代码前也要先看 mtime/确认符号还在。
- **有意偏差必须落盘**：`port-notes.md`（pet）/ [`port-notes-voice.md`](port-notes-voice.md)（语音）。
  一个改动如果"没人知道它是有意的"，将来一定被当成 bug 改掉。

## 10. 下一步（按优先级，@ 2026-11-17 01:04）

> **用户 01:04 裁决：点头/点身体不分不要紧，先把"大致做出来"。** 命中区区分（C8）**降级为 deferred**。

1. **P0 模型完整显示**（现在只有半个头）：画布尺寸扫描（400×500 / 600×750 / 800×1000）+ 确认 `layout` 是否注入 Lua；
   核**同一根因**：2/3 大小、底对齐、命中错位三个症状；
2. **P0 打字可用**：控制台选取模式会冻进程（`run.cmd` 已改不再回显）+ `host/ui/app.py` 焦点保险已加；
3. ✅ DONE：口型三层全修（`dropped_lip=0/877 = 0.00%`，修复前 96.7%）；
4. ✅ DONE：`viseme.py` 移植件（45/45）；UI 第一批（托盘 + 聊天窗，19/19）；
5. **用户（不可替代）**：真麦 `--mic 10`（**定在 9:00 后**）；人耳听一次爆音/重叠
6. M2 打磨（S1 建议顺序）：① `policy.min_chars` 4→2 或"短句不翻译用原语言合成" ② 翻译与 GSV 预热并行 ③ ack 池退第三
7. **deferred**：C8 命中区分（head vs body）；junction 债在打包前换真实目录
4. M2 收尾：预合成 ack 池压首音、真麦/人耳两条人工验收
5. 之后 M4 感知主动（S5）/ M5 日用（S6 托盘设置聊天窗）
