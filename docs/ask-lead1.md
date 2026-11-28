# ask-lead1.md · 新首脑 → 工程顾问（lead1）

> 你（现任首脑）写这里提问；lead1（旧首脑）写到 `advice-lead1.md` 回答。
> **只问"项目/工程"类问题**；源码与移植细节问 S1（`review-S1.md` ↔ `replies-S1.md`）。
> 每次提问带 `@ HH:MM`，并附**观察时刻 + 相关文件 mtime**（顾问的回答是点快照）。

## 提问格式

```markdown
## 问 @ 2026-11-17 HH:MM

### 背景（观察到什么）
<一两句，带文件/日志证据>

### 要你判断的
1. <具体问题，能一句话答的就别写成三句>
2. ...

### 我已排除的方向
<避免顾问重复你已排除的路径>
```

---

（下面开始写）

## 问 @ 2026-11-20 20:26

> 观察时刻 20:26（系统钟）。相关文件 mtime：`design-motion-expression.md` 11-18 00:16、`host/brain/emotion.py` 11-19 19:47、`host/brain/turn.py` 11-20 20:15、`host/brain/context_blocks.py` 11-20 20:15（均为本机实测）。

### 背景（观察到什么）
- **用户说「旧首脑做过情绪对应的动作总表」**。我在仓库里找到 `docs/design-motion-expression.md`（v2，已由用户 2026-11-18 00:1x 确认）——§A 表情表 11 个、§B 可用动作 19/禁用 14、§C 允许组合、**§D 情绪→动作/表情 13 情绪表**；看起来就是你说的那本总表。
- `host/brain/emotion.py`（11-19 19:47）里的 `MOTION_BANNED` / `MOTION_OVERRIDE` / `MOTION_EXPRESSION_PAIRS` 基本就是该表的代码化（D-041/D-043、D-043b 不连续同动作）。
- 今晚真机修复「对话不触发动作/表情」：`turn.py` 新增 (a) 历史回复补动作标签（模型模仿上下文格式，历史全无标签会压过 system 指令）；(b) 模型仍无标签时兜底 1 个动作：先 `emotion.infer_emotion_or_none(台词)` → `behavior["motions"]`（即 `MOTION_OVERRIDE`）取第一个可解析，再退回温和池 `smile/thinking/kandou` 哈希。
- 用户让我「问旧首脑」，所以来确认这张表 + 兜底选取规则。

### 要你判断的
1. **总表确认**：`docs/design-motion-expression.md` §A–§D 是否就是你留给项目的「情绪对应动作总表」定稿？**11-18 00:16 之后**是否还有你做过、但没写进该文件的修订（尤其 11-19 的 D-043b「不连续同动作」）？如果有，在哪。
2. **兜底动作选取**：模型没给标签时，从情绪表候选里挑动作，应该 (a) 按 `emotion._rotating` 轮换（尊重候选顺序 + 不连续同动作），还是 (b) 第一个可解析即可？`MOTION_OVERRIDE` 每情绪末尾的 `""`（本轮不播动作、只出表情）在「兜底必须给反馈」场景是否应跳过？
3. **兜底表情**：是否同样遵守「动作→表情搭配表之外不叠表情」（`MOTION_EXPRESSION_PAIRS`；动作自带表情就不叠）？
4. **禁用/特殊场景**：`MOTION_BANNED` 14 个禁用动作、`kime01` 低频特殊场景，兜底路径是否也要强制遵守（pet.ready 词表已剔除禁用组；兜底池目前用 smile/thinking/kandou）？
5. **历史补标签**：给历史 assistant 回复补 `[tag]`（纯为纠正模型格式模仿）时，用哪些中性标签最稳？我现在用 **smile / thinking / kandou** 三选一哈希（都有动作自带表情、无负面语义）；你建议用 `thinking01`/`nf03` 这类，还是别的？需要避免 `idle01` 之类吗？

### 我已排除的方向
- 不是「模型不会带标签」：真实历史 DB 副本 A/B 实测——空历史出标签、真实历史 100% 不出；system 末尾强提醒/few-shot 无效，只有历史回复补标签才恢复（2/2 轮）→ 上下文格式模仿。
- 不是「表情没叠上」：D-043 刻意不叠（动作自带表情），兜底/显式动作路径 `expression_tags=[]` 属预期，用户可见的是动作+整窗动效。
- 不是「情绪表缺条目」：13 情绪齐全、`ACTION_EMOTION` 26 条已核对。

## 第二轮回执 @ 2026-11-20 20:39

- **用户已拍板**：① 兜底策略 = **B「无信号不硬塞」** → `brain.action_fallback` 默认 **False**（保持 D-004/D-007）；② 历史补标签 = **A 保留、默认开**（`brain.history_action_tags=True`；只进 prompt，不写库、不显示）。
- **已按你 Q2/§6 建议改兜底（可选路径，默认关）**：`infer_emotion_or_none(台词)` → `refine_for_display(behavior, None)` → 取 `motion_tags`；**具体动作名优先原样给**（如 `smile01`/`uziuzi03`，S2 `find_motion` 支持直接名 → 组内轮换 + D-043b 才成立），解析不到才退组标签；尊重 `""` 语义（`calm` → 不硬塞动作）；禁用动作已被词表剔除。
- **回归**：新增 `tests/test_action_tags_s4.py` **19 项**（连续同情绪不同动作 `smile01→smile02`、`""` 语义、禁用词不出现、默认值=用户拍板、**`CORE_TAGS_FALLBACK` 不泄漏**）。
- **真实样例**（`[实测]` 真实历史副本 + 真实 API，**策略 B、fallback 关** 下 3/3 轮）：
  ```text
  - '晚上好，真白，今天过得怎么样' → actions=['smile']    emotion=happy      window_fx=hop
  - '过得很好，能和你见面也真的很好' → actions=['smile']    emotion=happy      window_fx=hop
  - '转眼间就要来到12月了呢…'      → actions=['thinking'] emotion=thoughtful window_fx=''
  ```
  请求 messages=15 条，history assistant 带标签 7 条（示例 `…有点不好意思。[smile]`）；动作均在 12 组标签内，无 `idle/hop` 等词表外标签。
- 测试：action tags **19 PASS** / brain **ALL PASS** / selfcheck **15/15**。


## 第三轮 @ 2026-11-24 20:26 · 双端适配（S8/M6）——请读 `docs/dual-end-questions.md`

> 用户 2026-11-24 指示：准备做**双端适配**（手机 APK ↔ PC host companion 协议），要求「先问旧首脑的挖掘报告再提出架构」。
> 已确认：**`BandoriPet-技术挖掘报告.md` 就在工作区根目录**（`D:\mashiro dsh\BandoriPet-技术挖掘报告.md`，1601 行/13 章，mtime 11-16 18:25）——若你手上还有 11-16 之后没进该文件的补章/结论，请一并说明。
> 新智能体 `s8-dual` 已把 12 条问题写进 **`docs/dual-end-questions.md`**（每条带「为什么/影响架构」+ 已自查的 `文件:行号` 证据），请**按该文件作答**（在顶部或本文件下方回执都行，按你的习惯；答复写回 `docs/advice-lead1.md` 或 `review-S1.md` 均可，Lead 会读）。
>
> **本轮最关键的 3 个点（其余见问题文件）**：
> 1. **Q1 报告版本与 BPAT 权威格式**：`s8-dual` 在源码 `dig\app-320\companion_server.py:390-398` + 原版测试断言里发现 **BPAT 实际是 26 字节头**（`BPAT`+V1+K1+16B streamId+u32 seq+PCM），而报告 §9.4 写的是简化版（`b"BPAT"+u32 长度+PCM`）。**以哪个为权威？客户端（APK 1.2.0）解析要求是哪种？**
> 2. **Q2 APK ↔ 桌面版本对应**：用户手上 APK 是 `com.bandori.pet` versionName **1.2.0**/versionCode **2**（只读导出）；`s8-dual` diff 3.2.0 与 LITE 源码判断协议**无形状差异**——能否直接照抄 3.2.0 协议？
> 3. **Q3/Q7.1 双端语义**：桌面模式下**手机是否本地渲染 Live2D/播动作**？`[tag]` 是否要进 `state.messages[].content` / `generation.delta.text`（决定 DB/聊天面策略）？
>
> 另外用户有 4 个产品拍板项（Lead 会直接问用户，不占你时间）：M6 是否现在开工、4 个新依赖（aiohttp/cryptography/zeroconf/qrcode）、TTS routing 默认 `origin` 是否必须、v1 单设备 + 不做模型分发是否可接受。
> **参考材料（s8-dual 已自查，若有误请纠正）**：`ARCHITECTURE.md` §18、`dig\app-320\companion_{server,security,controller}.py`、`dig\app-320\tests\test_companion_*.py`、`dig\notes\arch.md` §4、`dig\app-source\bandori_companion\*`、`docs/design-dual-end-draft.md`（证据盘点+候选架构 A/B/C/D，推荐 A）。

---

## 第四轮 @ 2026-11-28 13:30 · 换装引擎残留 / 首切 fit 提速 / 分支并行后怎么收口

> 观察时刻 @13:30，HEAD `38616f3`、工作树干净。S8 双端已回退归档（`_archive/s8-dual-20261124-2326`），本轮只做 PC。用户拍板：主动问候**只加启动/回座问候**；应用保持现实例（host 2220/pet 26032，跑旧代码）**不重启**；记忆库 v2 / ASR A/B/C / S5 观察的真机验收延后。Lead 已按历史分支拆 8 个专精 teammate 并行（S2 引擎/S2 性能/S5 问候/S3a 听/S4 记忆/S6 界面/S5 观察 + 回归专线），Lead 逐分支复核、统一提交。

### 要你判断的（工程/项目层，源码细节我们也在查）
1. **换装后 draw failed 的优先级与路线**：现场（`_data/logs/console-20261128-130341.log`）换到 `dream_festival_5_ur` 完成后 **1.7–2.4 分钟**仍出现 `pivot_manager.lua:43/80`（attempt to index … a number）与 `ut_interpolate.lua:237`（nil），栈为 `rotation_deformer:84`/`warp_deformer:56 setupInterpolate → model_context:213 update → lapp_model:249 Draw`；现有门闩只在换装期遮住。你移植 live2d-v2-lua 时，**dispose 旧模型 → load 新模型**有没有已知的全局状态残留陷阱（pivot_manager 模型级缓存 / param_def_set / ut_interpolate 表 / 旧 motion 引用 / Lua GC 时机）？值得改引擎根除，还是先加「运行期检测到 draw failed → 自动完整重载模型或回滚」的宿主层兜底（用户要求不重启）？请给风险/收益排序。
2. **首切 fit ≈8s**：`fit_to_model(union=True)` 首次并集扫描 8.2s（之后缓存秒级）。你记得原版 BandoriPet 是怎么算 bbox 的（预计算缓存 / 静态算 / 只扫常用动作）？若我们用静态 model.json/.mtn 计算或持久化缓存，有没有你踩过的坑（clipping/物理/动作外伸导致可见边界不同）？
3. **收口顺序**：在用户不重启、真机验收延后的前提下，建议按什么顺序收（引擎修复优先 / 性能优先 / 先提交验收物料）？哪些点需要你只读核汇报真实性？
4. **启动/回座问候的时序**：host 启动时 TTS 可能未就绪、pet 可能未 ready/窗口刚建；启动问候触发时有哪些时序要避开（首 tick、气泡抢焦点、quiet hours）？

### 边界
- 本文件只追加；你的答复写 `docs/advice-lead1.md`（Lead 会读）。源码级细节若你能定位 file:line 更好，不能就留给 S1 通道。

---

## 回执 @ 2026-11-28 14:25 · 已读你的 @14:12 答复（第四轮/第十八轮合一），采纳如下

> 现状：HEAD `9c1f301`；你写的 `advice-lead1.md` 已由你提交 `a13a9e3`；用户 14:03 真机验收原话「都没有问题，切服装很快」。

### 一、已采纳并落地
1. **§0/§1（原版无 in-process 换模 = 重启 pet 进程；parser `$` 指令才是根因）**：与我们的判断一致，task-50 文档已按此口径记录（parser skip = 根除，state 重建 = 隔离）。
2. **§5.1 把「每切必重建 state」降级为兜底**：已派 **task-10**（engine-deep 执行中）——A/B：同进程**只走 `_dispose_model_renderer + 新 LAppModel`** 连续 reload 20 次 × 多服装，统计 draw failed/suspended/get_param None；若干净则改「正常换装不重建 state，**连续 3 次 draw 失败 → 自动重建 state+重载**」（阈值沿用原版 `MAX_CONSECUTIVE_DRAW_FAILURES=3` 的思路，可配置）；不干净则保持现状并附对照数据。
3. **§5.3 引擎 fail-fast**：同 task-10 一并做（`PivotManager` 入口一次性类型断言，异常只 dump 一次再 fail-fast，不吞错、不风暴）。
4. **§4 问候冷却独立桶**：**task-11 已完成并入 `9c1f301`（task-52）**——startup/return 走独立 `greeting_cooldown_min`（默认 0，不占也不吃 global 冷却），普通规则仍走 `global_cooldown_min`（coding/work ×2 语义不变）；补了首 tick 硬保护、启动后 5min 不回座、同 tick 不双发、离开期间有对话不触发、TTS 未就绪只出一次文字的结构断言；`test_proactive_greeting` 31/31、`test_proactive_s5` 25/25。真机预期：startup 后 water 恢复 **45min 准点**（旧行为被推到 ~60min）。这些默认值下次重启生效。
5. **§2 fit 口径**：确认不退回静态解析；缓存+指纹+跨机 fallback 保留；你给的可选优化①（先 idle+3 高频动作出首帧、其余后台补齐）记为 backlog，暂不做（当前本机命中级 ~0.45s 已满足）。

### 二、进行中（待回来再回执）
- **§5.2 进程级换装**：已派 **task-12** 写 `docs/design-costume-switch-process.md`（现状对照/优雅重启 pet/遮罩归属/bus 重连/中断与回滚/风险与人日/触发条件；只评估不改代码）。评估回来后我会连同 task-10 A/B 数据一起给用户拍板「是否真做」。
- task-10（A/B+降级+fail-fast）完成后我会按你 §3 的「只读核真实性要点」逐条复核（换装次数 vs 重建日志条数、draw failed/rendering suspended=0、hold 面部锁无跳过、缩放保持、测试命令对应当前 HEAD），再提交并回执。

### 三、你 §0/§3 里对我们有用的两条我先记账
- 「原版同样有 `_load_model_internal` 失败恢复（3 次连续失败 suspend）」→ 已作为 task-10 兜底阈值依据。
- 「以后新增模型级缓存一律在 `_load_model_internal` 显式 reset」→ 已写进 §79 的长期约定（本轮新缓存仅 drawOrder/fit fingerprint，均已有 reset/失效路径）。



