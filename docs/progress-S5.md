已读 D-049（M4 设计）@ 21:47，执行 task-13

# S5 · M4 感知与主动（阶段 1+2 完成）

> 会话：teammate `s5-senses`（fresh）｜工作目录 `app/`｜解释器 `D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）
> 边界：只写 task-13 的写作用域；`shared/**`、`shared/contracts.py`、`contracts.md`、`pet/**`、
> `host/ui/**`、`host/brain/**`、`host/memory/db.py`、其它 docs **一个字节没动**；契约 **v2 不动**；
> 没有 `pip install`、没有起/停 GSV、没有截图/VLM、没有弹真窗口。

## 做了什么

一句话：**2s 只读采样（零 token）→ 20min 聚合成 ≤400 字 state_block → 15s 本地规则 tick（零 token）→
只有命中且过冷却才调 1 次 aux 模型（上下文 ≤1200 字）→ 主动台词复用现有「聊天窗+DB→气泡→TTS→动作/表情」
发送管线**。普通对话回合**不注入感知**；默认不刷屏。阶段 1+2 全部落地并自证。

### 新增/改动文件（只有这些）

| 文件 | 行数 | 内容 |
|---|---|---|
| `host/senses/probe.py` | 176 | 只读采样：`GetForegroundWindow`→`GetWindowThreadProcessId`→psutil exe 名 / `GetWindowTextW`（可选，截 80 字）/ `GetLastInputInfo` 空闲秒；单次预算 `senses.probe_budget_ms=5ms`（超预算只告警不打断）；Win32 失败分项降级。测试注入 `FakeWin32`。 |
| `host/senses/classifier.py` | 256 | exe/标题/idle → **9 类状态**（gaming/coding/work/media/browsing/chatting/idle/away/unknown）+ confidence；规则来自 `resources/senses/app_map.json`（6 类 / **157 个 exe** / **102 个标题关键词** / 可配 priority、idle 阈值、置信度）；idle 优先（≥300s idle、≥900s away）。 |
| `host/senses/aggregator.py` | 352 | 每 `bucket_minutes=20` 一个 bucket（时长分布/主导/切换次数/idle 比例/深夜/absent）；内存 `buckets_keep=12`；`state_block()` 固定格式 **≤400 字**（只含状态/时长/时段，**无进程名/标题**），日志打 `chars/est_tokens`；`_data/senses/samples.jsonl` append + 1 天滚动（title 只本地、截断 80 字）。 |
| `host/senses/__init__.py` | 131 | `SensesService`：probe→classify→aggregate 装配，宿主只调 `sample()` / `snapshot()` / `state_block()`。 |
| `host/proactive/rules.py` | 278 | `rules.json` 加载/校验（逐条坏规则跳过、坏文件兜底内置 5 条）；`in_time_window` 支持跨零点；字段：id/kind/when{states,time,days,min_duration_min}/active_window/interval_min/daily/cooldown_min/tone/urgency/late_night_exempt。 |
| `host/proactive/scheduler.py` | 370 | 15s tick，全程本地 0 token：enabled → 说话中 → 用户 3 分钟内有交互 → 静默时段（late_night 可豁免）→ 规则条件 → 全局冷却（coding/work ×2）→ 每日上限 8 → 规则 daily/interval/cooldown → `ProactiveCue`。NO_SPEAK 不耗冷却；连续 3 次 → 该规则冷却 30min；另加 **10min 本地重试闸门**防 token 反弹。 |
| `host/proactive/generator.py` | 402 | 拼 prompt（人设摘要 + 最近 4 轮对话 + 关系状态 + state_block + tone + NO_SPEAK 选项 + 隐私约束）→ **1 次** `brain.llm.complete`（aux 模型，非流式）→ 解析 1–2 句 + 0–1 个动作、去括号动作描写、**总上下文 ≤1200 字**；NO_SPEAK/失败/超时/隐私命中 → `proactive.fallback_lines` 预置文案。 |
| `host/proactive/__init__.py` | 41 | 对外导出。 |
| `resources/senses/app_map.json` | 113 行 | 进程/标题关键词映射（gaming 37 / coding 39 / work 27 / media 25 / browsing 14 / chatting 15 个 exe；含 `DeepSeek Harness`、`WindowsTerminal`、VS Code、原神/星铁/英雄联盟、PotPlayer、Chrome、微信/QQ…）。 |
| `resources/proactive/rules.json` | 74 行 | 内置 5 条：`morning`（工作日 08–10，daily 1）/`water`（coding·work·gaming 连续 45min，09–22，interval 90、daily 3）/`sedentary`（coding·work 连续 90min，interval 60、daily 2）/`late_night`（23:00–06:00 且 gaming·media·coding 连续 30min，urgency high、可豁免静默）/`bedtime`（00:00–01:30 且 gaming·media）。 |
| `host/integrate.py`（**只加挂载与输出**，不重构） | +~420 | 新增 `_start_autonomy` / `_senses_loop` / `_proactive_loop` / `_proactive_snapshot` / `_interaction_age_s` / `_is_busy` / `_handle_proactive_cue` / `_proactive_context` / `_run_proactive`；随 `run()` 生命周期启停；主动台词走**现有 helper**：`_echo`（聊天窗）+ `brain.db.insert_message/insert_trace`（写 DB）→ `_emit_sync_action`/`_emit_turn_bubble`/`_emit_turn_emotion`/`_speak_or_skip`/`_emit_turn_fallback`（气泡+TTS+动作/表情，含 D-006j SpeakStart 同步与 SpeakEnd 回 idle）。构造函数新增 3 个**可选**注入参数（向后兼容）。 |
| `tests/test_senses_s5.py` | 477 | 21 条单测 + `--real-probe N` 真实只读采样自证模式。 |
| `tests/test_proactive_s5.py` | 819 | 25 条单测 + `--e2e` 假端到端自证模式。 |

### 用户约束怎么落地的（token / 频率 / 切断）

| 约束 | 实现 | 证据 |
|---|---|---|
| 2s 采样零 token | probe/classifier/aggregator 源码无任何 LLM/HTTP 调用（结构断言） | `test_state_block_no_llm_tokens` |
| 几十分钟一轮、防 token 过大 | 每 20min 一个 bucket，只在**主动生成时**拼一次 `state_block ≤400 字`；上下文硬上限 **1200 字** | 真实采样 state_block=65 字；e2e 上下文 chars=591 / est_tokens=298 |
| 只有规则命中且过冷却才调 1 次模型 | 15s tick 全本地；全局冷却 30min、每日 ≤8、静默时段、3 分钟交互抑制、说话中抑制 | 调度器单测全绿 |
| 普通对话回合不注入感知 | `_run_turn` 源码不含 `senses`/`state_block`/`proactive_gen`（断言） | `test_normal_turn_does_not_inject_senses` |
| 隐私（进程名/标题不进台词、默认不进 LLM） | `send_title_to_llm` 恒 false；state_block 只含中文状态；生成台词命中 exe/标题黑名单 → 换预置文案；title 只落本地 jsonl、截断 80 字、日志用 title_hash | `test_generator_privacy_blacklist`、`test_banned_from_snapshot`、真实采样日志 |
| 不刷屏 | 默认不开口；深夜/喝水等 5 条规则 + 全套冷却/上限/静默/交互抑制 | 调度器单测；真机见「下一步」观察指南 |

**期间发现并修掉的两个真实 bug**（不修则真机感知永远 unknown）：
1. `GetLastInputInfo` 的 `LASTINPUTINFO.cbSize` 曾写成 **structure 类属性** → 覆盖字段描述符、底层 cbSize=0 → API 调用必失败；改为逐实例写 + `POINTER(_LASTINPUTINFO)` argtype，并把「空闲 API 失败」降级为 idle=0（不再丢掉整次采样）。
2. 单次采样耗时用 `time.monotonic()` 量——Windows 上粒度 ~15.6ms，读数非 0 即 16；改用 `time.perf_counter()`（QPC）后真实均值 **0.594ms**。

## 接口变了什么

**契约：零改动。** `shared/contracts.py` / `contracts.md` / `PROTOCOL_VERSION=2` / `pet/**` 一个字节没动；
主动台词**没有新增任何消息类型**，全部复用现有 `pet.bubble` / `pet.action` / `pet.emotion` 与现有 helper
（e2e 里 `contracts.validate()` 违规数=0，一次开口 5 条出站共用一个 trace）。

新增的 host 内部接口（都在本会话写作用域内）：

```python
# host/senses
SensesService.from_config(cfg) -> SensesService
SensesService.sample() -> SampleOutcome(sample, bucket|None, probe_ms, probe_ok, probe_error)
SensesService.snapshot() -> dict        # aggregator 快照 + 最近 exe/title（仅本地隐私黑名单用）
SensesService.state_block(extra="") -> str   # ≤400 字
Aggregator.add(sample) -> SenseBucket|None   # 每 20min 返回一个 bucket
Aggregator.state_block(extra="") -> str      # 固定格式、超长截断、日志 chars/est_tokens
AppClassifier.from_config(cfg) / classify(exe=, title=, idle_s=) -> SenseSample
WindowsProbe(collect_title=, budget_ms=, win32=, process_name=)  # 测试注入 fake

# host/proactive
load_rules(path) -> list[Rule]                       # 坏条目逐条跳过；坏文件兜底内置 5 条
Scheduler(rules, cfg, clock=).tick(snapshot, interaction_age_s=, speaking=) -> ProactiveCue|None
Scheduler.mark_result(cue, "spoke"|"fallback"|"no_speak"|"error") -> dict
Scheduler.status() / status_line()                   # 拼进 state_block
ProactiveGenerator(llm, cfg, ...).generate(cue, state_block, persona=, recent=, relationship=,
                                            allowed_actions=, banned=) -> ProactiveLine
ProactiveGenerator.generate_async(...)               # asyncio.to_thread 包装（宿主用）
build_recent_context(db, character) / build_relationship_context(db, character)   # 只读 MemoryDB
banned_from_snapshot(snapshot) -> list[str]          # 台词隐私黑名单

# host/integrate.py（只加不删）
Integration(..., senses_service=None, proactive_scheduler=None, proactive_generator=None)
Integration.senses / .proactive / .proactive_gen / ._last_proactive_meta
```

对 `host/brain/**` 的依赖全部是**只读**：`brain.llm.complete`（aux 模型）、`brain.system_prompt()` 前 160 字
（人设摘要）、`brain.vocabulary().tags`（动作白名单）、`brain.action_envelope/bubble_envelope/emotion_envelope`、
`brain.db.ensure_conversation/insert_message/insert_trace/recent_messages/get_relationship_state`、
`host.brain.emotion.infer_emotion_or_none/refine_for_display`（纯函数导入）。**没有改 brain 的任何代码。**

配置键：只用首脑已加好的 `senses.*` / `proactive.*`（没有新增键、没有改 `shared/config.py`）。
运行时数据：`_data/senses/samples.jsonl`（append、1 天滚动；title 只本地）。计数在内存（重启清零，MVP 取舍见「下一步」）。

## 自证输出（原样日志）

### ① 阶段 1 单测：`tests/test_senses_s5.py` — 21/21 PASS

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_senses_s5.py

S5 阶段 1 单测（感知：probe/classifier/aggregator/state_block/jsonl）
==============================================================================
  PASS  test_aggregator_bucket_20min
  PASS  test_aggregator_keep_12_buckets
  PASS  test_aggregator_late_night_and_absent
  PASS  test_aggregator_snapshot
  PASS  test_app_map_real_file_loaded
  PASS  test_classifier_exe_table
  PASS  test_classifier_idle_away
  PASS  test_classifier_priority
  PASS  test_classifier_title_fallback
  PASS  test_jsonl_append_and_private_fields
  PASS  test_jsonl_rolling_1day
        100 次 fake 采样均值 0.002ms（max 0.006ms）
  PASS  test_probe_budget_100_mean_under_5ms
  PASS  test_probe_collect_title_off
  PASS  test_probe_error_degrades
  PASS  test_probe_fake_window
  PASS  test_service_degrades_on_probe_failure
  PASS  test_service_from_config
  PASS  test_service_sample_and_bucket
  PASS  test_state_block_budget_and_privacy
  PASS  test_state_block_no_llm_tokens
  PASS  test_title_hash_and_truncation
------------------------------------------------------------------------------
senses tests: PASS 21/21
```

### ② 阶段 1 真实 60s 只读采样（只读前台窗口/进程/空闲；不截图、不碰屏幕内容）

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_senses_s5.py --real-probe 60

真实只读采样：60s，每 2.0s 一次（GetForegroundWindow/进程名/标题哈希/空闲秒）
时间     state     exe                        title_hash  idle_s  probe_ms
------------------------------------------------------------------------------------------
22:06:35 coding   deepseek harness.exe       12d631f8   0.3     0.163
22:06:37 coding   deepseek harness.exe       12d631f8   0.2     0.528
22:06:39 coding   deepseek harness.exe       12d631f8   0.0     0.582
22:06:41 coding   deepseek harness.exe       12d631f8   0.1     0.621
22:06:43 coding   deepseek harness.exe       12d631f8   0.4     0.569
22:06:45 coding   deepseek harness.exe       12d631f8   0.0     0.715
22:06:47 coding   deepseek harness.exe       12d631f8   0.2     0.540
22:06:49 coding   deepseek harness.exe       12d631f8   0.1     0.497
22:06:51 coding   deepseek harness.exe       12d631f8   0.0     0.527
22:06:53 coding   deepseek harness.exe       12d631f8   0.1     0.609
22:06:55 coding   deepseek harness.exe       12d631f8   0.9     0.601
22:06:57 coding   deepseek harness.exe       12d631f8   0.0     0.477
22:06:59 coding   deepseek harness.exe       12d631f8   0.3     0.224
22:07:01 coding   deepseek harness.exe       12d631f8   1.0     0.569
22:07:03 coding   deepseek harness.exe       12d631f8   0.5     0.792
22:07:05 coding   deepseek harness.exe       12d631f8   0.1     0.573
22:07:07 coding   deepseek harness.exe       12d631f8   0.1     0.710
22:07:09 coding   deepseek harness.exe       12d631f8   0.5     0.769
22:07:11 coding   deepseek harness.exe       12d631f8   0.1     0.778
22:07:13 coding   deepseek harness.exe       12d631f8   0.0     0.940
22:07:15 coding   deepseek harness.exe       12d631f8   0.5     0.599
22:07:17 coding   deepseek harness.exe       12d631f8   2.5     0.683
22:07:19 coding   deepseek harness.exe       12d631f8   0.0     0.447
22:07:21 coding   deepseek harness.exe       12d631f8   0.0     0.743
22:07:23 coding   deepseek harness.exe       12d631f8   0.2     0.996
22:07:25 coding   deepseek harness.exe       12d631f8   0.0     0.441
22:07:27 coding   deepseek harness.exe       12d631f8   0.1     0.524
22:07:29 coding   deepseek harness.exe       12d631f8   0.0     0.340
22:07:31 coding   deepseek harness.exe       12d631f8   0.1     0.495
22:07:33 coding   deepseek harness.exe       12d631f8   0.5     0.774
------------------------------------------------------------------------------------------
汇总：采样 30 次 / 均值 0.594ms / max 0.996ms / 预算 5.0ms / 超预算 0 次
状态分布：{"coding": 30}
本地 jsonl：D:\mashiro dsh\app\_data\senses\samples.jsonl（真实采样落盘 90 行；title 只本地、截断 ≤80 字）
state_block（65 字，≤400 预算；只含状态/时长，无进程名/标题）：
  当前：写代码｜连续活跃 1 分钟｜最近 20 分钟：写代码 58s，切换 0 次
  时段：22:07｜空闲 0 秒｜（真实采样自证）
隐私：本输出只有 title_hash（sha1 前 8 位），title 原文只落本地 jsonl、截断 80 字、不进 LLM
结论：PASS（真实单次采样均值 < 5ms；state_block ≤ 400 字）
```

同一会话另一次 60s 采样（证明**真的在跟着前台切**，不是只认一个窗口）：

```text
22:05:24 coding   deepseek harness.exe       12d631f8   1.0     0.000
22:05:38 unknown  python.exe                 42695f12   0.0     0.000
22:05:56 coding   windowsterminal.exe        70a0f7d9   0.3     0.000
22:06:08 coding   deepseek harness.exe       12d631f8   0.0     0.000
...
汇总：采样 30 次 / 均值 0.000ms / max 0.000ms / 预算 5.0ms / 超预算 0 次
状态分布：{"coding": 21, "unknown": 9}
（注：这次是改 perf_counter 之前的旧读数，列出来只作「窗口切换 → 分类变化」的证据；耗时以最新 0.594ms 为准）
```

本地 jsonl 实际行（隐私核对：title 只在本地、截断、带 hash；raw title 不在本 progress 里复述）：

```json
{"ts": 1763561313.9, "process": "deepseek harness.exe", "exe": "deepseek harness.exe",
 "idle_s": 0.3, "state": "coding", "confidence": 0.9,
 "matched": "exe:deepseek harness.exe", "title_hash": "12d631f8",
 "title": "（本地截断 ≤80 字；含窗口标题原文，不进 LLM）", "at": "2026-11-19T22:08:33"}
```

### ③ 阶段 2 单测：`tests/test_proactive_s5.py` — 25/25 PASS

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_proactive_s5.py

S5 阶段 2 单测（主动：rules/scheduler/generator/integrate 挂载 + fake e2e）
========================================================================================
  PASS  test_banned_from_snapshot
  PASS  test_generator_context_budget
  PASS  test_generator_fallback_on_error
  PASS  test_generator_no_speak
  PASS  test_generator_parse_reply
  PASS  test_generator_privacy_blacklist
  PASS  test_load_real_rules_file
  PASS  test_normal_turn_does_not_inject_senses
  PASS  test_proactive_loop_wiring
  PASS  test_proactive_pipeline_no_tts
  PASS  test_proactive_pipeline_with_null_sink_tts
  PASS  test_recent_and_relationship_context
  PASS  test_rule_validation_skips_bad_entries
  PASS  test_rules_fallback_builtin
  PASS  test_scheduler_daily_cap_and_rule_limits
  PASS  test_scheduler_disabled
  PASS  test_scheduler_global_cooldown_and_coding_multiplier
  PASS  test_scheduler_min_duration_and_state
  PASS  test_scheduler_no_speak_protocol
  PASS  test_scheduler_quiet_hours_late_night_exempt
  PASS  test_scheduler_speaking_and_conversation_active
  PASS  test_scheduler_status_line_and_pending
  PASS  test_senses_loop_wiring
  PASS  test_start_autonomy_respects_disabled
  PASS  test_time_window_wrap
----------------------------------------------------------------------------------------
proactive tests: PASS 25/25
```

### ④ 阶段 2 端到端（fake aux 模型 + null sink TTS；不联网/不出声/不弹窗）

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_proactive_s5.py --e2e

S5 阶段 2 端到端自证（fake aux 模型 + null sink TTS；不联网/不出声/不弹窗）
================================================================================================
① 感知快照（零 token）：state=coding active_min=33 late_night=True | state_block=61 字
② 规则 tick（零 token）命中：rule=late_night urgency=high state=写代码 reason=23:40 状态=写代码 连续活跃 33 分钟；深夜
   tone_hint='关心但不指责，明确劝睡；不说『你怎么又熬夜』这种话' | 生成上下文预算=1200 字
③ 只调 1 次 aux：source=llm chars=591 est_tokens=298 state_block=81 字 latency=0ms
   台词='……都这个点了，早点休息好不好？' 动作='thinking01'
④ 聊天窗回显：'……都这个点了，早点休息好不好？'
⑤ DB：role=assistant source=proactive actions=["thinking01"] content='……都这个点了，早点休息好不好？'
⑥ TTS（null sink，不出声）：1 句 → ['……都这个点了，早点休息好不好？']
⑦ pet 出站时间线（5 条，全部契约 v2）：
   pet.action thinking01     trace=eae8860d
   pet.bubble ……都这个点了，早点休息好不 ttl_ms=30000 trace=eae8860d
   pet.bubble ……都这个点了，早点休息好不 ttl_ms=5 trace=eae8860d
   pet.action idle01         trace=eae8860d
   pet.expression smile01        trace=eae8860d
   contracts.validate 违规数=0
⑧ NO_SPEAK：新增出站=0（应 0）；开口计数=0；NO_SPEAK=1（不耗冷却）
------------------------------------------------------------------------------------------------
结论：PASS（规则命中→1 次 aux→聊天窗/DB/气泡/TTS事件/动作；NO_SPEAK 静默且不耗冷却）
```

### ⑤ 回归（现有套件；不破坏现有管线）

```text
test_contracts_schema.py: contracts tests: ALL PASS
test_bus_roundtrip.py:    bus tests: ALL PASS
test_loopbridge.py:       loopbridge tests: ALL PASS
test_integrate_quit.py:   integrate quit tests: ALL PASS（6 项）
test_tts_recovery.py:     tts recovery tests: ALL PASS（9 项）
test_act_s2.py:           act executor self-check: ALL PASS
test_pet_bridge_s2.py:    pet bridge self-check: ALL PASS
test_bubble_sync.py:      bubble sync tests: ALL PASS（8 项）
test_brain_s4.py:         brain tests: ALL PASS
test_voice_gsv_s3b.py:    voice S3b tests: ALL PASS（68 条）
```

UI 子类构造兼容（不启动 Qt/总线，只验证 `UiIntegration(...)` 新参数不破坏 S6 接线）：

```text
new kwargs: ['senses_service', 'proactive_scheduler', 'proactive_generator']
UiIntegration construct ok; has _start_autonomy: True
disabled autonomy bg: []
```

## 卡在哪

**无阻塞（阶段 1+2 已完成、可运行、可自证）。** 三条需要 lead/用户知道的事：

1. **`test_voice_asr_s3a.py` 在本机跑不起来（与 M4 无关）**：`resources/asr/…/tokens.txt` 报
   `PermissionError: [WinError 5] 拒绝访问`。我全程没碰 `resources/asr/**`，这是既有的环境/ACL 问题；
   其余 10 套回归全绿。建议 lead 侧确认该目录 ACL（或用户重跑时确认没有杀软锁文件）。
2. **NO_SPEAK 与「LLM 调用 ≤1/30min」的口径**：设计 §6.8 写「LLM 调用 ≤1/30 分钟」，验收 5 又要求
   「NO_SPEAK 不消耗冷却」。我的取舍：**开口（真说话）**受全局冷却 30min × 状态乘子 + 每日 8 次约束；
   **NO_SPEAK 不耗全局冷却**，但加了一条 **10 分钟本地重试闸门**（零 token）+ 连续 3 次 → 该规则冷却 30min，
   避免 15s tick 反复打模型。如果 lead 想要更严的「NO_SPEAK 也全局限流」，改 `scheduler.NO_SPEAK_RETRY_MIN`
   一个常量即可。
3. **计数不持久**：冷却/每日计数在内存里，host 重启清零（M4 MVP 取舍，没动 `settings_kv` 之外的 DB 写；
   直接用现有 `db.kv_get/kv_set` 就能持久化，见下一步）。深夜措辞还缺用户给的 1–2 条样例
   （设计 §9 的待用户项）：目前用 rules.tone + `proactive.fallback_lines` 兜底。

## 下一步

1. **用户真机 30–60 分钟观察（验收 10；需要用户参与）**：`run.cmd` 正常启动宿主后挂机，预期在日志里看到：
   - `[senses] 采样循环启动：每 2.0s 一次…`、每分钟一条 `[senses] #N state=… idle=… probe=…ms`
   - 每 20 分钟一条 `[senses] 20min bucket 完成 #1 dominant=… switches=… late_night=…`
   - 每条静默原因变化时一条 `[proactive] 静默（原因：global_cooldown(12/30min) / conversation_active(…) / quiet_hours(00:30–08:00) / …；零 token）`
   - 合适的时机最多 1 条 `[proactive] cue 命中 …` → `[proactive] 生成上下文 chars=… est_tokens=…` →
     `[proactive] 开口 rule=… source=llm`，同刻聊天窗 + 气泡 + 语音 + 动作一起出现
   - 退出时 `[autonomy] 会话汇总：感知采样 N 次 / bucket M 个；主动命中 X 次 / 开口 Y 次 / NO_SPEAK Z 次`
   - 检查 `_data/senses/samples.jsonl` 只在本地、按天滚动。
2. 用户给 1–2 条「深夜你希望她怎么说」的样例 → 调 `rules.json` 的 tone / fallback_lines；确认
   `quiet_hours=00:30–08:00`、`late_night_exempt=true` 是否保持默认。
3. （阶段 3）冷却/每日计数用 `db.kv_set` 持久化（重启不丢）；设置页「感知与主动」接 `senses.enabled` /
   `proactive.enabled` / 静默时段；按真机误判补 app_map（如 `gameviewer.exe` 目前 unknown）。
4. 若用户要「主动只出气泡+聊天窗、不出声」：`_run_proactive` 里已有 voliceless 分支（`voice_expected=false`），
   加一个 `proactive.voice_enabled` 键即可，不用动管线。
