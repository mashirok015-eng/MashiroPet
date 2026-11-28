# 指示 · S5（感知与主动）

> **本文件只由首脑写**，分支会话（teammate `s5-senses`）只读。最新条目在最上面。
> 分支开工：先读 `docs/design-M4-senses-proactive.md` + 本文件 + `task-13` 任务描述。
> 分支收工：`docs/progress-S5.md` 第一行写 `已读 D-049（M4 设计）@ <时间>，执行 task-13`。

---

## D-002 · 2026-11-19 22:14 · 【验收通过】task-13（M4 阶段 1+2）；两条口径裁决

### 首脑复核（观察 @22:08）
- 我复跑：`tests/test_senses_s5.py` **21/21 PASS**、`tests/test_proactive_s5.py` **25/25 PASS**；`--real-probe 60` 与 `--e2e` 我未重跑但进度里原样贴了（均值 0.594ms / 1 次 aux / chars=591 est_tokens=298 / 契约违规 0）。
- 代码核过：`host/senses/{probe,classifier,aggregator}.py`、`host/proactive/{rules,scheduler,generator}.py`、两份 JSON 资源都按设计文档落地；`host/integrate.py` 只加挂载+输出（构造函数 3 个可选注入参数），**契约 v2 零改动**；`shared/**`、`host/brain/**`、`host/ui/**`、`pet/**` 未动（符合边界）。
- 两个真机 bug 修复认可：`LASTINPUTINFO.cbSize` 类属性坑、Windows `time.monotonic` 15.6ms 粒度 → `perf_counter`。
- `test_voice_asr_s3a` 未跑属**既有 ACLL 环境债**（resources/asr/tokens.txt WinError 5），与 M4 无关，不阻塞。

### 两条口径裁决
1. **NO_SPEAK 10min 本地重试闸门 + 连续 3 次规则冷却 30min**：**接受**（防 token 反弹合理；常量可调，后续看真机数据再定）。
2. **冷却/每日计数内存不持久（host 重启清零）**：**MVP 接受**；阶段 3 用 `db.kv_set` 持久化（下一轮派，不在本轮扩）。

### 下一步（阶段 3，等用户点头）
1. **用户真机挂 30–60 min 验收**：重启 run.cmd 后 grep `[senses] 采样循环启动` / `[senses] 20min bucket 完成` / `[proactive] 静默（原因…）` / `[proactive] cue 命中` / `[proactive] 生成上下文 chars=…` / `[proactive] 开口 rule=…` / `[autonomy] 会话汇总`；
2. 用户给 1–2 条「深夜希望她怎么说」样例 → 调 `rules.json` tone / `fallback_lines`；
3. 确认 `quiet_hours=00:30–08:00`、`late_night_exempt=true` 默认是否保持；
4. 阶段 3 待办：冷却持久化、设置页接 `senses.enabled`/`proactive.enabled`/静默时段、误判补 `app_map`（如 `gameviewer.exe` unknown）、可选 `proactive.voice_enabled`（主动只气泡+聊天窗不出声）。

---

## D-001 · 2026-11-19 21:50 · 【任务下达】M4 感知与主动 MVP（task-13）

### 背景
用户 2026-11-19 21:46 明确：**先做 M4**。原话要点：
> 「M4 的架构的话，感知就是读进程，做好频率和切断（几十分钟一轮），免得一直输入 token 过大。」

即：
- 感知 = **只读前台窗口/进程/空闲**（不截图、不碰屏幕内容、不读用户输入）；
- **2 秒采样零 token**；
- **每 20 分钟聚合成一个 ≤400 字的 `state_block`**（几十分钟一轮）；
- 本地规则 15 秒 tick（零 token），**只有命中且过冷却才调 1 次 LLM**（上下文 ≤1200 字）；
- 普通对话回合**不注入**感知，避免 token 反弹；
- 默认不刷屏：全局冷却 30min / 每日 8 次 / 静默时段 00:30–08:00（late_night 可例外）/ 用户 3 分钟内有过交互则静默 / 说话中静默；
- 隐私：进程名/窗口标题**不得出现在台词**；title 默认只落本地 jsonl。

### 方案与交付
见 `docs/design-M4-senses-proactive.md`（数据流五层 / 模块清单 / 采样分类与 app_map / 聚合与 state_block / rules.json 内置 5 条 / 生成与切断 / 验收 10 条 / 风险）。
完整交付清单与边界见 `team_task_get task-13`（唯一权威）。

### 首脑已做的事（你不用碰）
- `shared/config.py` 已加 `senses.*`（bucket_minutes=20 / buckets_keep=12 / state_block_max_chars=400 / probe_budget_ms=5 / log_path / log_retention_min）与 `proactive.*`（scheduler_tick_s=15 / suppress_after_interaction_min=3 / late_night_exempt / max_context_chars=1200 / fallback_lines）；
- 契约 v2 不动（主动台词复用现有发送管线，不新增消息类型）。

### 验收要点（用户重点）
1. **频率**：bucket 20 分钟一个；LLM 调用 ≤1/30min、≤8/天（fake 时钟断言）；采样单次 <5ms。
2. **token 预算**：state_block ≤400 字；主动生成上下文 ≤1200 字；普通对话回合 payload 不新增感知文本（断言）。
3. **不刷屏**：冷却/静默/每日上限/conversation-active 抑制/NO_SPEAK 不耗冷却（连续 3 次冷却 30min）。
4. **隐私**：台词不含进程名/窗口标题（黑名单断言）。
5. **真机**（阶段 3，用户参与）：挂 30–60 分钟观察日志 `[senses] bucket` / `[proactive] 触发/静默原因`，最多一次合适主动、不重复。

### 待用户提供（不阻塞实现；拿到后我再派）
- 深夜提醒 1–2 条「希望她怎么说」样例（用于调 tone/prompt）；
- 主动开口是否先只气泡+聊天窗、语音暂缓（默认按全套做）；
- quiet_hours 默认值是否保持 00:30–08:00、late_night 例外是否默认开。
