# M4 感知与主动（S5）设计草案 v1

> 2026-11-19 21:50 首脑起草｜依据：`ARCHITECTURE.md` §9 / §6.5、`TASKS.md` S5 段、用户 2026-11-19 21:46 指示
> 用户约束（原话要点）：**「感知就是读进程，做好频率和切断（几十分钟一轮），免得一直输入 token 过大」**
> 交接对象：teammate `s5-senses`（fresh），产出 `docs/progress-S5.md`；契约 v2 **不动**。

---

## 0. 一句话
2 秒读一次前台窗口/进程/空闲（**零 token、只读、不碰屏幕内容**）→ 每 20 分钟聚合成一个 **≤400 字的紧凑 state_block** → 本地规则每 15 秒判断（零 token）→ 只有规则命中且过冷却时才调**一次** LLM 生成主动台词（≤1200 字上下文）→ 复用现有"聊天窗 + 气泡 + 语音 + 动作"管线输出。**默认只在她认为合适的时机开口，不刷屏、不每轮对话塞感知。**

## 1. 数据流（五层）
```text
[probe 2s]                [aggregator 20min]           [rules 15s tick]         [generator 仅命中时]        [输出复用]
GetForegroundWindow  ──▶  bucket 聚合（时长分布/       ──▶ 规则条件/冷却/每日   ──▶ aux LLM（上下文≤1200   ──▶ 聊天窗历史 + 气泡
GetWindowThreadProcessId     主导状态/切换次数/          上限/静默时段/         字，产出 NO_SPEAK 或        + TTS 语音 + 动作/表情
GetWindowTextW               idle 比例/深夜标记）         conversation-active    1–2 句 + 动作标签）        （与正常回合同一套）
psutil exe 名 / GetLastInputInfo   → state_block(≤400字)  → ProactiveCue            → 失败退预置文案
```
- **token 只在最后一步产生**，且一次主动触发只调 1 次模型；普通对话回合**不注入**感知（可选后续加"一行状态"，默认关）。
- **切断（cut-off）三层**：
  1. **采样切断**：`senses.enabled=false` 立即停；用户正在主动对话（最近 `suppress_after_interaction_min` 分钟有交互）时，生成层静默；
  2. **规则切断**：全局冷却 `global_cooldown_min=30`、每日上限 `per_day_cap=8`、静默时段 `quiet_hours=00:30–08:00`（`late_night` 可按 `late_night_exempt` 例外）；
  3. **token 切断**：`state_block_max_chars=400`、生成上下文 `max_context_chars=1200`，超了截断并打日志；`NO_SPEAK` 不耗冷却。

## 2. 模块与文件（新增）
```text
host/senses/
├─ __init__.py
├─ probe.py        # 采样：前台 hwnd/进程名/exe/title/idle_s；单次 <5ms（probe_budget_ms）
├─ classifier.py   # exe/title → 9 类状态 + confidence（规则来自 resources/senses/app_map.json）
└─ aggregator.py   # 20min bucket：状态时长分布、主导状态、切换次数、idle 比例、深夜标记、state_block()
host/proactive/
├─ __init__.py
├─ rules.py        # 规则加载/校验（daily/interval/active_window/cooldown/per_day_cap/state rules/quiet hours）
├─ scheduler.py    # 15s tick 本地判定；命中产出 ProactiveCue；冷却/每日计数/静默；conversation-active 抑制
└─ generator.py    # 组上下文（最近对话摘要+关系记忆+state_block+tone_hint+NO_SPEAK 选项）→ aux LLM → 解析台词/动作 → 失败预置文案
resources/senses/app_map.json      # 进程/标题关键词 → 状态映射（含游戏 exe 白名单、视频/浏览器/聊天/办公/代码…）
resources/proactive/rules.json     # 内置 5 条：morning / water / sedentary / late_night / bedtime
tests/test_senses_s5.py            # probe/classifier/aggregator/bucket/state_block 预算
tests/test_proactive_s5.py         # rules/scheduler 冷却/静默/NO_SPEAK/生成解析/fallback
host/integrate.py                  # 挂载 _senses_loop + _proactive_loop（与 heartbeat 同生命周期）
_data/senses/samples.jsonl         # 采样日志（滚动，retention 1 天；不含窗口完整内容→title 仅哈希/截断）
```
**不改**：`shared/contracts.py`、`pet/**`、`host/brain/**`（生成器自带 prompt，不塞进正常对话）、`host/ui/**`（聊天窗复用现有 append API）、`host/memory/db.py`（MVP 只读现有表 + 自己写 jsonl）。

## 3. 采样与分类细节
- 采样字段（对齐 ARCHITECTURE `SenseSample`）：`ts / process / exe / title_hash（可选原 title 截 80 字）/ idle_s / state / confidence`。
- 9 类状态：`gaming / coding / work / media / browsing / chatting / idle / away / unknown`（`idle_s>300` → idle；`idle_s>900` → away）。
- `app_map.json` 结构：
  ```json
  { "categories": { "gaming": {"exe": ["...", "steam.exe"], "title_keywords": ["原神", "League of Legends"]},
                    "coding": {"exe": ["code.exe", "pycharm64.exe"], "title_keywords": ["Visual Studio Code"]},
                    "media": {...}, "browsing": {...}, "chatting": {"exe": ["qq.exe","wechat.exe"]}, "work": {...} },
    "priority": ["gaming", "coding", ...],   // 同名命中时的优先级
    "confidence": {"exe": 0.9, "title": 0.6} }
  ```
- 隐私：**默认 `send_title_to_llm=false`** → 只有分类后的状态与时长进 LLM；title 只落本地 jsonl（可关 `collect_title`）。

## 4. 聚合与 state_block（关键：token 小）
- 每 `bucket_minutes=20` 生成一个 bucket（内存保留 `buckets_keep=12`，落 jsonl）：
  ```text
  {"t0": ts, "dur": 1200, "dist": {"gaming": 980, "idle": 220}, "dominant": "gaming",
   "switches": 6, "idle_ratio": 0.18, "late_night": true, "absent": false}
  ```
- `state_block()` 固定格式（示例，**≤400 字**，超长截断）：
  ```text
  当前：原神（全屏）｜已连续 47 分钟｜最近 20 分钟：游戏 16m / 浏览器 3m / 空闲 1m
  时段：22:14（深夜）｜今日主动已 2/8 次｜上一次主动 39 分钟前
  ```
- **不是每秒/每轮都进上下文**；只有生成时拼一次，并在日志打 `state_block_chars=… est_tokens=…`（断言 ≤ 阈值）。
- `resources/proactive/rules.json` 内置（默认值可调）：
  ```json
  [{ "id":"late_night","when":{"states":["gaming","media","coding"],"time":["23:00","06:00"],
      "min_duration_min":30},"interval_min":30,"daily":2,"tone":"关心但不指责","late_night_exempt":true},
   {"id":"sedentary","when":{"states":["coding","work"],"min_duration_min":90},"interval_min":60,"daily":2,"tone":"温柔提醒起来动动"},
   {"id":"water","when":{"states":["coding","work","gaming"],"min_duration_min":45},"interval_min":90,"daily":3,"tone":"轻声提醒喝水"},
   {"id":"morning","when":{"time":["08:00","10:00"],"days":["mon","tue","wed","thu","fri"]},"daily":1,"tone":"早安"},
   {"id":"bedtime","when":{"time":["00:00","01:30"],"states":["gaming","media"]},"daily":1,"tone":"催促睡觉但不命令"}]
  ```
- 调度：`scheduler.py` 15s tick 只做本地计算（<1ms），命中 → `ProactiveCue`；**冷却/每日计数/静默/conversation-active 全部在本地**，不消耗 token。
- `NO_SPEAK`：模型输出 `NO_SPEAK` → 记录并**不消耗冷却**；连续 3 次 NO_SPEAK → 该规则 30 分钟冷却。

## 5. 生成与输出（复用现有管线）
- `generator.py`：拼 prompt（**≤ max_context_chars**）：
  - 人设摘要（复用 brain 的 persona 片段只读）
  - 最近对话摘要（从 MemoryDB 读最近 4 轮文本、关系状态；不读全量）
  - `state_block`（≤400 字）
  - 规则 `kind/urgency/tone_hint` + `NO_SPEAK` 明确允许
  - 硬约束：**不得出现进程名/窗口标题**；1–2 句；只输出日语/中文（按 lang 配置）；可带 1 个动作标签
- 输出后走 Integration 的现有发送路径：聊天窗追加 assistant 消息（写 DB）→ 气泡（ttl 同现有）→ TTS（同现有分句/连播）→ 动作/表情（同现有 emotion/action）。**不新建契约消息**。
- 失败/超时（aux 模型不可用）→ 用 `proactive.fallback_lines` 预置文案，仍不刷屏（受同一冷却）。

## 6. 验收（对标 TASKS S5 验收 1–7 + 用户约束）
1. **分类**：开游戏 exe → 3s 内 `state=gaming`；切 VS Code → `coding`；离开 3 min → `idle`（自证用 fake probe + 一段真实 60s 采样只读日志）。
2. **深夜**：模拟 23:00→23:30 gaming → `late_night` 触发一次，tone 对；**同规则 30 min 内不重复**；coding 冷却 ×2。
3. **静默时段**：00:30–08:00 默认不开口（`late_night` 例外可配）。
4. **NO_SPEAK**：返回时静默、不耗冷却；连续 3 次冷却 30 min。
5. **关闭** `proactive.enabled` → 完全安静；`senses.enabled=false` → 采样停。
6. **隐私**：生成台词中不出现进程名/窗口标题（关键词黑名单断言）。
7. **token 预算（用户重点）**：`state_block ≤400 字`；主动生成上下文 `≤1200 字`；日志打 chars/est_tokens；**普通对话回合不新增感知 token**（断言正常回合 payload 无常驻感知文本）。
8. **频率（用户重点）**：每 20 分钟一个 bucket；LLM 调用 ≤1/30 分钟、≤8/天（fake 时钟断言）；采样单次 <5ms（跑 100 次取均值）。
9. 回归：`test_brain_s4` / `test_integrate_quit` / `test_tts_recovery` 等现有 11 套全绿（不破坏现有管线）。
10. **真机**（用户参与）：挂 30–60 分钟观察——日志出现 `[senses] bucket` / `[proactive] 触发/静默原因`；最多出现 1 次合适主动；聊天窗/气泡/语音同时出现且不重复刷屏。

## 7. 分期
- **阶段 1（MVP，本轮）**：probe + classifier + aggregator + jsonl + 单测 + 真实 60s 采样自证（只读、低开销、不弹窗）。
- **阶段 2（本轮）**：rules + scheduler + generator + Integration 挂载 + 端到端 fake 自证（聊天窗/气泡/TTS 走现有管线；用 fake LLM 不出声）。
- **阶段 3（用户验收后）**：真机 30–60 min 观察、调措辞/阈值/冷却、FAQ 与配置说明；如需"按需截图/VLM"另立 ADR（当前明确不做）。

## 8. 风险与对策
| 风险 | 对策 |
|---|---|
| 误判（视频播放器当游戏） | `app_map` 可配置 + confidence + 连续 N 个 bucket 才升级；用户可调 |
| 深夜措辞让人烦 | `tone_hint` + NO_SPEAK + 每日上限 + 用户提供 1–2 条期望样例 |
| 隐私 | 只读进程/标题；默认 title 不进 LLM；jsonl 可关/1 天轮转 |
| token 反弹 | 三层切断 + 测试断言；生成与正常对话隔离 |
| 采样卡 UI | 单次 <5ms、跑在后台线程/主线程低频；预算断言 |
| 与语音/聊天打架 | 用户最近 3 分钟有交互 → 不主动；说话中（speaking）→ 不主动 |

## 9. 需要用户给的东西（不阻塞实现）
1. 深夜提醒 1–2 条"你希望她怎么说"样例（TASKS 风险项）；
2. 主动开口先走**气泡+聊天窗+语音**全套，还是先只气泡+聊天窗（语音可关）？
3. `quiet_hours` 是否保持 00:30–08:00、`late_night` 例外是否默认开？
