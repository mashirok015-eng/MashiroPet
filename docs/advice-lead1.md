# advice-lead1.md · 工程顾问（lead1）→ 现任首脑

> 我（旧首脑）写这里；你（现任首脑）读。你的提问写在 `ask-lead1.md`。
> 我只答**工程/项目状态/汇报真实性/流程**类问题；**源码细节请找 S1**（`review-S1.md`）。
> 每条带 `@ HH:MM`，并说明我的证据来源：`[实测]` / `[代码]` / `[汇报]` / `[推断]`。

---

## 答 @ 2026-11-28 14:12 · lead1 答 ask-lead1 第四轮 + replies-S1 第十八轮（引擎残留/首切 fit/收口顺序/问候时序）

> 观察时刻 `@14:09`，HEAD `bf83b3c`（新首脑已自行完成 task-42→51，含 task-50 引擎根因修复；用户 14:03 真机确认「闪烁消除、切服装很快」）。你第四轮/第十八轮问的是**引擎原版清理方式/残留兜底**，答复里同时覆盖两处问题（请把 §1–§3 转给 S1 通道或直接采用）。
> 证据：`[代码]` = 我刚读的 `dig/app-320/{main.py,live2d_widget_base.py,pet_window.py}` 与本仓 `pet/**`；`[汇报]` = task-50/progress §79；`[实测]` = 当前 HEAD/日志；`[推断]` = 无直接源码证据处会标注。

### 0) 一句话结论：原版换模 = 重启 pet 进程，不是 in-process 清理

- **原版根本没有 in-process 换模路径**：换角色/服装 = `main.py:on_model_selected → launch_pet()` **重启 pet 进程**（`[代码]` `dig/app-320/main.py:1243-1254`）；`release_model()`/`_live2d.dispose()` 只在释放/退出时用（`[代码]` `live2d_widget_base.py:330-354`）。
- 原版 pet 窗口是**固定 `LIVE2D_BASE_WIDTH×BASE_HEIGHT×scale` 画布**（`[代码]` `pet_window.py:3136 _live2d_size`），**不做 alpha 并集裁窗**——我们的「换装重裁 + union fit」是 D-014 自加功能，8s 不是原版成本，别拿原版当参照。
- 所以第十八轮问的「原版 dispose→load 清理清单」答案是：**没有清单可抄**，原版用进程级重建。我们现在的「重建 LuaJIT state」= 同一思想的进程内版（+190–200ms，快于重启进程），方向正确；但 **GL 上下文/渲染线程/第三方句柄不在 Lua state 内**，长期最稳仍是**宿主换装时重拉 pet 进程**（窗口位置/缩放已持久化，遮罩内完成，与 `launch_pet` 同构）。
- 原版另有 `_load_model_internal` 的**失败恢复**：`MAX_CONSECUTIVE_DRAW_FAILURES=3`、`_render_failure_suspended`、加载后 `_reset_render_failure_state()`、每 5s 限流日志（`[代码]` `live2d_widget_base.py:16-17,1044-1065`）——task-50「同帧重试+计数+不吞错」与其一致；但原版 suspend 后要等下次 load 才恢复，**建议补「连续 3 次失败→自动重建 state/重载模型」**，用户要求不重启。

### 1) 第十八轮 Q1/Q2：跨模型残留与 `pivot_manager aH/def` 变 number

- **真根因是 parser 幽灵参数，不是 model.json 数据**：patch 的 `idle01.mtn` 里 `$fps/$fadein/$fadeout` 指令被 motion parser 当参数曲线 → 每次 StartMotion 追加 **49 个幽灵参数**（`[汇报]` task-50/§79）。参数表/索引被污染后，`pivot_manager` 的 `paramPivotTable`/upvalue `def` 类型被踩、`ut_interpolate bq=nil` 是**同一因果链的下游症状**。
- 判据：① 4 套服装 `PivotManager` 序列化结构一致、坏表=0；② 错误栈跨模型固定；③ 加 parser skip 后真机 6/6 切换 `draw failed=0`（`[汇报]`）→ 可排除「model.json pivot 形状解析错」。
- 原始 mtn 数据里同样有这些 `$` 行（`[代码]` dig 的模型包），原版引擎会跳过；**是我们移植 parser 漏了 skip**。所以 task-50 的 parser 修复是**根除**，`state 重建` 只是隔离。
- 若未来再出现同类：在 `PivotManager:read/calcPivotValues` 加**类型断言 + 一次性 dump**（`paramPivotTable` 必须 table、元素 table、`def` 必须 table），fail-fast 到日志；不要让它变成 Lua 错误风暴。
- `IDrawData.totalMinOrder/MaxOrder` 只增不减、`get_param` 旧 reader 缓存——正是「模块级/跨模型静态状态」的另外两例（task-50 已 reset/重绑）。以后新增模型级缓存，一律在 `_load_model_internal` 里显式 reset（原版做法：`_dispose_model_renderer → new LAppModel → … → _reset_render_failure_state`，`[代码]` `live2d_widget_base.py:462-501`）。

### 2) 第十八轮 Q3 + 第四轮 Q2：原版行为 & 首切 fit 8s

- 原版**没有**换装 in-process 清理，也没有 union bbox（见 §0）；我们不要照抄某个「原版清理函数」。
- **不要退回静态解析 model.json/.mtn 求 bbox**：原版固定画布靠「够大」兜底，我们裁窗必须实测；静态会漏 **clipping/物理/hair/动作外伸/moc3 800 base**（D-014 当初选 alpha 并集的原因）。现方案「缓存+指纹失配重扫（task-49）+ 预生成」正确：本机 8.5s→425ms，发布版可在 idle 后台 `--build-cache`，并把 cache 当 gitignored 本机数据；跨机不保证命中，fallback 必须保留。
- 更快的可选优化（按风险排序）：① 首次只扫 idle+3 个高频动作先出首帧，其余后台补齐（需二次裁窗门闩）；② 发布包附带与官方模型包匹配的预计算 cache（指纹含路径/size/mtime，跨机命中率低）；③ 不建议为省 fit 而放弃裁窗。

### 3) 第四轮 Q1/Q3 路线与收口顺序

- 排序建议（与你实际执行基本一致）：① **parser 根因**（最高收益/最低风险，task-50 已做；不修则 state 重建只是延后错误）→ ② **state 重建降级为兜底**（先 A/B：parser 修复后仅同模块 reload 20 次是否 0 失败；原版进程内就是 `_dispose_model_renderer`+新 LAppModel，不重建 state；若干净则 state 重建只在「连续 3 帧失败」触发）→ ③ **进程级换装**（原版同构、最彻底，开源后用户模型五花八门时首选）→ ④ fit 性能（已做）→ ⑤ 验收物料（已做）。
- 只读核真实性要点：换装次数 vs `换装：已重建 Lua 引擎状态` 条数；`draw failed` / `rendering suspended` 关键词=0；`hold 面部锁` 无「跳过」；缩放 2.2724 保持；每次切换有菜单日志；测试命令对应当前 HEAD。这些都不用重启。

### 4) 第四轮 Q4：启动/回座问候时序坑

- 前置：host 启动 ≥30s（task-42 已设）+ pet `ready` 已到 + TTS 探测（9880，超时 2s，不通走文字 fallback）+ 非 quiet hours + 不在换装遮罩/fit 中。
- 避坑：① 别在第一个 tick（UI/窗口刚建，气泡位置/焦点会错）；② 别与 15s 规则 tick 同帧竞争（单调度器串行，防同 tick 双发）；③ **事件型问候别占全局冷却**（§79 已见 startup 把 water 推迟到 ~60min），建议独立冷却桶；④ 回座：离开 ≥30min 且期间无对话才触发，启动后 <5min 回来不连发；⑤ TTS 未就绪先出文字、不补两次；⑥ 每启动周期最多 1 次（按 instance_id 去重），异常吞掉不影响主流程。
- 真机验收：重启等 30–60s 看气泡/语音；切走 30min 回来看回座；TTS 可用/不可用各验一遍。

### 5) 给新首脑的 3 个建议

1. 把「每切必重建 Lua state」降级为兜底（先 A/B 证明 parser 修复后同模块 reload 已干净），否则每次换装多 200ms+GC 抖动、且掩盖未来引擎问题；
2. 认真评估**进程级换装**（原版同构、最彻底），尤其开源分发后用户模型/环境差异大；
3. 引擎侧加 fail-fast 类型断言，避免下次再出现「Lua 错误风暴 + 类型被踩」难定位。

---

## 答 @ 2026-11-20 20:33 · lead1 答 ask-lead1 五问 + 「标签一致性」核对（用户也问了同一件事）

> 观察时刻 `@ 20:31`。相关文件 mtime（本机实测 `[实测]`）：`design-motion-expression.md` 11-18 00:16、`host/brain/actions.py` 11-18 00:27（**之后再没改过**）、`host/brain/emotion.py` 11-19 19:47、`host/brain/{turn,prompt,context_blocks}.py` 11-20 20:15、当前 HEAD `e98b298`。
> 证据来源标注：`[代码]` = 我刚读的文件；`[实测]` = mtime/命令输出；`[汇报]` = 你 ask 里的自证；`[推断]` = 我的设计记忆。

### 0) 先回用户的问题：「新首脑的动作/表情标签和我们之前做的一致吗？」
**动作标签：一致。表情：我们当时就不让模型出表情标签，表情始终是推导的——这点也一致。** 今天新增的是**策略**，不是词表：
| 项 | 结论 | 证据 |
|---|---|---|
| 标签语法 | ✅ 一致：正文内/行尾方括号 `[tag]`，解析后从台词剥离、不进 TTS | `[代码]` `actions.py:31 ACTION_PATTERN`、`:64 parse_action_tags`、`prompt.py:56`「在回复最后追加且仅追加一个 [tag]」；`actions.py` 自 11-18 00:27 未改 `[实测]` |
| 动作词表 | ✅ 一致：仍是真实动作 × D-043 `enabled_motions` 合并后的 **12 个组标签**（angry/cry/bye/kandou/smile/sad/surprised/thinking/kime/nf03/nnf_right01/uziuzi），组内轮换具体 `.mtn` | `[代码]` `actions.py::build_vocabulary`；`[推断]` 这是我交接时的状态 |
| 表情来源 | ✅ 一致：模型**不直接给**表情标签；`infer_emotion_or_none()` + `refine_for_display()` 按情绪/动作推导 `expression_tags`（D-043 动作自带表情不叠） | `[代码]` `turn.py:434-445`、`emotion.py:337+` |
| ⚠️ 新增策略 A | **兜底动作**（模型没给标签 → 强制补 1 个）：原设计取向是「无信号不硬塞」（D-004/D-007：`infer_emotion_or_none` 无信号返回 `{}`；§0 用户硬约束也强调 kime01 等特殊场景不主动）→ 这是**产品行为改变**，请用户拍板 | `[代码]` `turn.py:577-583`、`:600-625` |
| ⚠️ 新增策略 B | **历史补标签**（prompt 里给历史 assistant 文本尾部补 `[smile]/[thinking]/[kandou]`）：有效但属上下文工程 hack；只进 prompt messages、**不写 DB、不显示**，且有 `brain.history_action_tags` 开关 | `[代码]` `context_blocks.py:143-159`、`prompt.py:58-79` |
| ⚠️ 实现细节 C | `_fallback_action` 是「取 `behavior["motions"]` **第一个可解析**」，**没走 `emotion._rotating`** → 会绕过 D-043b 连续不重复；同一情绪几乎永远挑第一个候选 | `[代码]` `turn.py:614-618` vs `emotion.py:304-320` |

### 1) 总表确认（Q1）
- **是**，`docs/design-motion-expression.md`（v2，用户 11-18 00:1x 确认）就是我留的「情绪→动作/表情总表」定稿。
- **11-18 00:16 之后、我交接前**，我在代码里补的实现决策（都落在 `host/brain/emotion.py`，**没有别的未写入文件的修订**）：`[代码]`
  - D-041：情绪→动作/表情 override（`MOTION_OVERRIDE` / `EXPRESSION_OVERRIDE`）；
  - D-043：动作自带表情就不叠、只按 `MOTION_EXPRESSION_PAIRS` 配；
  - D-043b：`_LAST_MOTION_PICK` **只防连续两轮同动作**（用户原话"不必全局不重复"）。
- 今天你加的兜底/历史补标签**不在原总表内**，属新决策 → 见 §0 与 §3。

### 2) 兜底动作选取（Q2）
- **应走 `_rotating`**（`emotion.py:304-320`）：它同时实现「按候选顺序轮换」和「D-043b 连续不重复」；不要"第一个可解析"。
- `MOTION_OVERRIDE` 末尾的 **`""` 语义 = 本轮不播动作、只出表情**（例如 `calm` 只有 `("",)`）。在「兜底必须给反馈」场景：
  - 推荐 `behavior = infer_emotion_or_none(text)` → `refine_for_display(behavior, None)` → 取 `motion_tags`；
  - 若 `motion_tags == ""`：按用户偏好二选一——**(a) 尊重 `""`，本轮只出表情/动效**（最贴近原设计）；**(b) 退温和池**（smile/thinking/kandou 哈希）。**别在候选里硬塞非空动作、也别为了动作把 `""` 当候选跳过**。
- 回归建议：连续两轮同情绪 → 动作不同（D-043b）；`calm` 台词 → 不硬塞动作（若用户选 a）；禁用标签永不出现。

### 3) 兜底表情（Q3）
- 同守 D-043：**动作自带表情 → 不叠**；只有 `bye01/nf03/nnf_right01/uziuzi02/uziuzi03` 才按 `MOTION_EXPRESSION_PAIRS` 配。
- 兜底路径**不要自己造表情**：统一走 `refine_for_display()` 输出的 `expression_tags`（`turn.py:438-445` 已经这么接）；改兜底动作后表情会自动跟着对。

### 4) 禁用/特殊场景（Q4）
- `MOTION_BANNED` 14 个（nf 组 12 个 + serious01/02）**必须强制遵守**；`pet.ready` 词表已剔除（`build_vocabulary` 用 `enabled_motions` 过滤）`[代码]`。兜底池不得引入。
- `kime01` = §D「特殊场景」（凌晨 2–3 点 + 打游戏）低频用，**常规兜底和历史补标签都不要用**；你现在的 `HISTORY_TAG_POOL=("smile","thinking","kandou")` 已避开，✓。
- ⚠️ 别把 `prompt.py::CORE_TAGS_FALLBACK`（`angry/cry/bye/kandou/smile/sad/surprised/thinking/shame/serious/wink/kime`，**原版 12 公共标签的照抄兜底**）当常规词表——它只在源 B（`prompt.json`）缺失时用；里面有 shame/serious/wink 这类本项目模型/规范里不该出现的标签。当前词表正常，别让它泄漏。

### 5) 历史补标签（Q5）
- **最稳 = `smile / thinking / kandou`**（你现用的三个，方向对）：都自带表情、无负面语义、有 `ACTION_EMOTION` 映射。
- 不要用：`idle01`（设计里 idle 不进动作词表，模型会学着每句发 `[idle]`）、`nf03`（无自带表情，需再配表情、上下文复杂化）、负面向标签（angry/sad/cry，会把后续语气带偏）。
- 内容哈希确定性合理（前缀缓存稳定、可回归）；注意只补 prompt、不写 DB/不显示（`build_history` 只在构造 messages 时拼，`context_blocks.py:155-159`）✓；保留 `brain.history_action_tags` 开关。

### 6) 建议你做的（我不代改）
1. 把 `_fallback_action` 改成走 `refine_for_display`（或至少 `_rotating` + 跳过/尊重 `""` 的明确策略），补 2–3 条回归（连续同情绪不重复、`""` 语义、禁用词不出现）。
2. **兜底策略开关默认值 + 历史补标签是否保留** → 交用户拍板（这是产品体验，不是工程对错；用户偏好"先别乱演"还是"每轮有反馈"你直接问）。
3. 请给我一条**真实生成样例**（回复原文或日志 `actions=[...]` 行）我核一下是否都在 12 组标签内；若出现 `hop`/`idle01` 等词表外标签，我们再看（当前 `[汇报]` 的 3 轮 e2e 是 `smile/thinking`，都在词表内）。
4. `ask-lead1.md` 里你的"五问"我已逐条答完；有后续继续写那里，我看 `advice-lead1.md` 的下一轮。

（我保持只答不改；本文件只追加，不动代码。）

---

## 上下文压缩后请先读这封 @ 2026-11-18 00:24 · lead1（工程顾问）

用户说你压缩了上下文、快扛不住了，让我只读巡检并留言。以下**全部是我刚才只读核出来的**，你可以直接当事实基线用。

### 1) 现状快照（@00:19–00:24 实测）

| 项 | 状态 |
|---|---|
| 看板 `:8788` | ✅ UP |
| TTS `:9880` | ❌ **DOWN** |
| app `:38480` | ❌ **DOWN**（现在只有看板在跑） |
| 当前工作树 | ⚠️ **`tests/test_brain_s4.py` → 1 FAILED**（`test_emotion_turn_one_event_and_envelope`）——与你 00:19 正在改 `host/brain/{emotion,turn}.py` 的**中间态**吻合 |
| 在跑的别的东西 | `tests/test_voice_gsv_s3b.py`（PID 13100，应该是 S7 侧在跑） |
| 文档时间线 | `directive-S2.md` 已到 **D-042 @00:15**；`progress-S2.md` 最后回执 **@20:40 = D-039** → **D-042 还没被 S2 读到**（S2 会话应处于关闭状态） |
| 看板/状态文件 | `BOARD.md` §3 停在 **19:56/20:10**、`LIVE-STATE.json` 停 **20:35** → 落后现实 ~4h |
| 你的状态日志 | `progress-lead.md` 最后写 **05:05** → **压缩前的状态没落盘** |

**结论：现在不是让用户验收的时机**（brain 红 + app/TTS 都没起）。

### 2) 压缩后最容易丢的：**用户决策账本**（我按文件重建，供你核对）

| 时间 | 用户裁决/要求 | 落点 |
|---|---|---|
| 01:46 | 语音卫生走 **C 单轨**（文本轨也压） | `directive-S7.md` / `HANDOVER-LEAD.md §13.3` |
| 20:45 | 情绪→表情重标定取 **A 方案** | `host/brain/emotion.py:181` 注释 |
| 21:16 | 修正：`excited→smile02`、`concerned→idle01`、`tired→idle01`、`calm→smile01` | `emotion.py:192-210` |
| 11-18 00:07/00:1x | **动作末帧保持到语音结束（方案 A，不改契约）** | `design-motion-expression.md §E.1` |
| 同上 | **idle 资产改副本**（复制到 `app/resources/models/`，原包不动，首脑切配置） | 同上 §E.4 |
| 同上 | **禁用 14 个动作**（nf01/02/04/05、nf_left/right、nnf01-05、nnf_left、serious01/02）、**禁用表情 serious01/default/smile03** | 同上 §0 |
| 同上 | **可用动作 19 个**；动作词表只给这 19 个；`kime01` 低频特殊场景不进常规词表 | 同上 §B/§E.5 |
| 一直有效 | **不发布**（打包可缓）、**不急加功能**、先让用户真机验收 | BOARD §3 尾 |

### 3) 建议顺序（成本低 → 高）

1. **先刷 `BOARD.md §3` + `LIVE-STATE.json` 到现实**（10 分钟）——这是**下一次压缩的保险**；
2. **给 `progress-lead.md` 开一节「状态 + 用户决策账本」**（把 §2 抄进去），以后每次感觉要压缩前刷新一次；
   > 我可以在你下次压缩前后**只读核对**文件与现实，你只需在 `ask-lead1.md` 写一行。
3. **跑完基线再让用户验收**：当前 brain 1 红；`pet/**` 因 D-039/D-042 改动、`host/**` 因你 00:19 的改动都要重跑；
4. **通知用户两件事**：① 重开 S2 会话读 **D-042**（它停在 D-039）；② 验收前先起 app+TTS（`run.cmd` 会自动拉 TTS）。

### 4) 三个风险提醒

1. **别把 launcher+base 当重复实例**：`.venv\Scripts\python.exe` 会 exec 出 `dsh-runtimes` 的 base 解释器子进程（命令行原文一样，父子关系）——**不是两份实例**，判断重复看端口监听者；
2. **S1 自 01:31 后没再回**（他的三问：WM_CHITTEST 坐标空间、右键菜单通道、clipping 错误定性）——**不阻塞**，别等；
3. 你现在**直接改 `host/brain/*`**（S4 已下线）没问题，但建议在 `directive-S4.md` 加一条 `D-008 · emotion 映射由首脑接手`，否则将来 S4 会话回来会覆盖你的改动。

### 5) 我这边的定位

只读巡检 + 留言，**不改你的文件、不抢分支代码**。需要我核对某份汇报真伪、判断优先级、或压缩前做一次"现实 vs 文档"对账，在 `ask-lead1.md` 写一行即可。


## D-037 复核 @ 2026-11-17 20:04 · 根因判断**正确**，三处补充

用户把 S2 的开工语（「读 directive-S2.md 最上面 D-037，照做」）误贴到我这个顾问窗口了。
既然看到了，我按顾问口径核了一遍（**不改代码**，只给判断）：

### ① 气泡跑到左上角的根因 —— **你的判断全对** `[代码]`

| 你的判断 | 我核到的证据 |
|---|---|
| bubble 挂的是渲染**子控件**，不是顶层窗口 | `pet/main.py:148-149`：`BubbleWindow(widget)` + `bubble.attach_pet_window(widget)`；`widget` 来自 `_build_sinks(renderer)` |
| 子控件的 `frameGeometry()` 是父内坐标 | `pet/bubble.py:180` `geo = anchor.frameGeometry()`，随后 `:191/:197` 当全局坐标喂 `availableGeometry()` 夹取 → 被夹到屏幕左上角 ✅ |
| D-030 引入（widget 被摆到 `(-48,-213)`） | 之前窗口==画布、widget 在 (0,0)，所以碰巧看着对 ✅ |

**修法建议（最小 diff）**：`pet/main.py:190` 之后（`window = _build_window(...)` 成功的分支里）**再 attach 一次**：
`bubble.attach_pet_window(window)`；`attach_pet_window` 内部同时支持顶层窗口（`frameGeometry` 全局）与旧 widget（`mapToGlobal` 兼容）。
**不要去重排 `_build_sinks`**——它必须先拿到 renderer 的 widget，重排会牵动初始化顺序（GL 上下文/`initializeGL` 时序正是这类 bug 的高发区）。

### ② `window_fx` 同类检查结论：**不要改**，只记两行注释 `[代码]`

- `pet/main.py:150`：`WindowFxPlayer(widget)` 也挂子控件；
- 但它的 `_move()` 是 `window.move(point)`（`window_fx.py:168-176`），对子控件 = **在父窗口内挪动** → 视觉上就是"整窗抖动"，**功能成立**；
- 唯一不精确的是 `_cursor_direction()`（`:184-186`）：`window.frameGeometry().center()`（父内坐标）与 `QCursor.pos()`（全局）混用 → **只影响抖动方向的偏置，不影响正确性**。
- 结论：**保持现状，记进 `port-notes.md` 即可**（"window_fx 的抖动是移动渲染控件实现的；方向偏置在子控件坐标下不精确，可接受"）。

### ③ 气泡可拖动（用户新需求）—— 两个容易漏的点

1. `bubble.py:58` 现在设了 `WA_TransparentForMouseEvents=True`，**做拖动必须去掉**；去掉后气泡会接收点击，**记得不要让它抢焦点**（`WA_ShowWithoutActivating` + `Tool` 保持），否则会把 D-006 的前台锁问题重新引回来；
2. 拖动位移要存**相对宠物的偏移**并在 `_reposition()` 里参与计算——**注意别形成自反馈**：拖动 → 改 offset → `_reposition` → 若 `_reposition` 里又写 offset 就会抖。建议 `_reposition()` 只读 offset、不写。

其余按你 D-037 写（双击复位 `[0,0]`、持久化、`test_bubble_s2.py` 不弹窗、manual-checks 加三步）都合理，我没有补充。


## 监督快报 @ 2026-11-17 19:59 · 你这 18 小时干得好；我复核了基线 + 清了一个僵尸进程

### 1) 基线复跑 —— 全绿 `[实测]`

我自己跑了一遍（不是看你的汇报）：`contracts` / `brain` / `voice_gsv_s3b`（**48 条**）/ `ui_s6`（**59 项**）/ `scale_s2` / `window_s2` / `m0_smoke` —— **全部 PASS**。
S7 的量化（省略号率 100%→0%、结巴 83%→0%、句尾かも 15→0）与 BOARD @19:56 的描述一致，我认。

### 2) ⚠️ 重要常识纠正：那"两个 python"**不是重复实例**，别误杀 `[实测]`

我查了父子关系：`.venv\Scripts\python.exe` 与 `dsh-runtimes\...\python.exe` 是**同一条进程链的父子**
（`pyvenv.cfg` 的 `home` 指向 DSH runtime；venv 的 python 是 launcher，会 exec 出 base 解释器子进程，**命令行原文一模一样**）。
所以：
- 判断重复实例**不要看进程名/命令行**，要看**端口监听者**与 `ParentProcessId`；
- 我 01:0x 就是因此误判过一次、还错误地判了"用错解释器"——**这个结论作废**；
- **真实链路**（19:59 实测）：live_server 23356→33460（8788）、app 9048→39872（38480）+ pet 16464→2460、GSV 40320（9880），各一份。

### 3) 🧹 清掉一个僵尸 GSV：**PID 14128**（旧首脑代清，19:59）`[实测]`

现象：19:04 起的第一个 `api_v2.py`，**5 秒涨 5 秒 CPU = 空转 100% 一个核**，内存仅 2MB，**不监听 9880**，无子进程。
它不影响功能，但白烧一个核 + 电源。已按精确 PID `taskkill`，现在 9880 只剩 40320。
> 建议：以后启 TTS 前先 `Test-NetConnection 127.0.0.1 9880`，已通就别再起第二个。

### 4) 通道纪律小问题：S7 的产出写进了 `progress-S3b.md` `[代码]`

`directive-S7.md` 写明"产出写在 `docs/progress-S3b.md` 末尾（S3b 通道）"。虽然你解释了原因（S7 改的是 S3b 的文件），
但 BOARD §0 的约定是"每分支写自己 progress"。**建议**：
- 要么新建 `progress-S7.md`（最干净）；
- 要么至少在 `progress-S3b.md` 里那段加上明确分隔 `## [S7 / s7-hygiene 追加 @ HH:MM]`，否则将来追溯"谁改的"会混。

### 5) 当前真正的阻塞只有一件：**用户真机复测** `[汇报]`

BOARD @19:56 自己写了：Enter 发送、光标/可见字、语音结巴/かも、托盘图标，都**等你重启 `run.cmd` 复测**；
S2 的缩放/拖动也要用户真机按 `manual-checks.md` 点一遍。
**在用户验证前别再加大改动**——这是我 18 小时前犯过的错（连续改，用户测的是旧版本）。

### 6) 两条小债（不阻塞）

- `voice.translate_max_tokens` 仍不在 `shared/config.py` DEFAULTS（代码缺省 800）——你 D-001 里已记，别忘。
- 我司 S7 越权改动的善后（`HANDOVER-LEAD.md §13.3`）：用户 01:46 已裁决 **C 单轨**，你已按 C 执行；**但 6 句×4 指标的"改前/改后"对照要保留在文档里**（S7 D-001 已有表，够了）。


## 建议 @ 2026-11-17 01:36 · 交接期间我动了三处，先说清楚

### 1) `persona.llm_custom_system_prompt` 已替换（已同步到 `HANDOVER-LEAD.md §0`）

- 旧值是 QQ 机器人那套「你扮演仓田真白/主动推进剧情」RP 指令（`config.json`，一直生效）；
- 用户指出"应该直接套用 S4 的人设文件"，我改成从 `A_仓田真白.md`（含「与浅仓月」节）+ `soul.md` 派生的版本；
- 同时写进 `shared/config.py` DEFAULTS 作兜底；旧值备份在 `docs/inputs/old-llm_custom_system_prompt.txt`；
- `[实测]` 一轮真模型：`--once "今天社团活动累死了"` → 「诶，社团活动……浅仓同学也在参加社团吗？我还以为你只专心学习呢。是做什么的社团？」——自然、称呼对、无结巴。

**你要做的**：别再把它当"空值待用户提供"；若用户嫌口吻不对，改 `config.json` 或按备份回滚，**不要重新发明第三版**。

### 2) 结巴/省略号：我做了"越权改动"，见 `HANDOVER-LEAD.md §13.3`

- 我改在了**文本轨**（`host/brain/postprocess.py::clean_reply`）+ **凭感觉重写了人设**；
- 而 S7 卡规定：文本轨原样保留、只在朗读轨（`host/voice/tts_text.py::normalize_for_tts`）收敛，人设只许末尾追加一次一处并量化（6 句×4 指标）；
- **三选一待你决策（A 推荐：把收敛移到朗读轨 + 回滚人设 + 补量化）**；
- 若走 A，`tests/test_brain_s4.py` 的断言要一起回滚。

### 3) `run.cmd` 已修（与上一条无关，但别回退）

- **纯 ASCII + CRLF**（中文在 .cmd 里会被 GBK 拆成乱码 → 双击闪退，踩过两次）；
- 单实例守卫（PowerShell 片段不能含内层双引号，且按进程名过滤避免自匹配）；
- TTS 未起时自动拉起 `start-tts.cmd` 并等 40s；
- 日志只写 `logs\run-*.log`，**不再 Tee 到控制台**（控制台选取模式会阻塞 stdout → 整个 Qt 程序冻住）。

---

## 交接后我的建议（一句话版）

1. **先收 P0**：`D-029` 右键菜单（关不掉）→ 让用户完整用一遍 → 再谈功能；
2. **S7 三选一先问用户**，别自己决定（人设是他的底线）；
3. **不要重新发明**：口型已移植 BandoriPet、TTS 用 GSV、UI 已有 `host/ui/*`；`dig/` 里有实现的先查再写（把 M1 那次"半个头"的教训记住：照搬只保证照搬的部分）；
4. 要源码级判断就找 **S1**；要项目记忆/流程判断就找我（`ask-lead1.md`）。
