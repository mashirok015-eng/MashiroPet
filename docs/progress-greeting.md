# 主动问候：启动问候 + 回座问候（task-4 + task-11）

> 会话：teammate `greeting-rules`（fresh）｜工作目录 `D:\mashiro dsh\app`｜解释器
> `D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）｜日期 2026-11-28｜基线 HEAD `38616f3`
>
> 边界：只写本任务作用域（`host/proactive/**`、`resources/proactive/rules.json`、
> `shared/config.py`、`tests/test_proactive_greeting.py`、本文件）。**未**改 `host/integrate.py`
> / `pet/**` / 契约；**未** git commit/checkout/stash/reset；**未**重启用户正在跑的应用
> （新实例 host/pet PID 13096/27956）；**未**在应用运行期间改 `config.json`（缺键时新默认值即生效）。
>
> 两轮：**task-4** = 新增两条问候（默认启用）；**task-11** = 按 old-lead（lead1）@14:12 §4③
> 把事件型问候的冷却**解耦出全局冷却桶**（真机新实例日志：startup 开口后「全局冷却 30 分钟」，
> coding/work ×2=60min 会把首次 water 提醒从 45min 推迟到约 60min，见 `docs/progress-S5-accept.md`）。

## 一句话

在现有 S5 主动框架内**只加「启动问候 + 回座问候」两条规则（默认启用）**：启动后延迟
`proactive.startup_greeting.delay_s`（默认 30s）说一句轻问候；用户离开
≥`proactive.return_greeting.absence_min`（默认 30min）后回来触发一次「你回来啦」。两条都
**走现有 generator + fallback 兜底**；**每日上限 / 静默时段 / 交互抑制照常生效**；而冷却用
**独立问候桶** `proactive.greeting_cooldown_min`（默认 0）——**不占也不吃**普通规则的
`global_cooldown_min`，所以 startup 不再把 water 推迟到 60min。午间/下午窗口、
water/sedentary 触发条件**一个字节没改**。

## 规则表（`resources/proactive/rules.json`，7 条）

| id | kind | 触发条件 | interval / daily | 冷却桶 | 备注 |
|---|---|---|---|---|---|
| morning | morning | 工作日 08:00–10:00 | 1440 / 1 | global | 原样不动 |
| water | water | coding/work/gaming 连续 45min，09:00–22:00 | 90 / 3 | global | 原样不动 |
| sedentary | sedentary | coding/work 连续 90min，09:00–22:00 | 60 / 2 | global | 原样不动 |
| late_night | late_night | 23:00–06:00 且 gaming/media/coding 连续 30min | 30 / 2 | global | 原样不动（可静默时段豁免） |
| bedtime | bedtime | 00:00–01:30 且 gaming/media | 1440 / 1 | global | 原样不动 |
| **startup** | **startup** | **host 启动后延迟 `delay_s` 秒；首 tick 不触发；quiet_hours 内启动 → 不触发、不补发；每进程一次** | 1440 / 1 | **greeting** | **新增**（事件型） |
| **return** | **return** | **离开 ≥`absence_min` 后首次回来；启动后 <`min_after_startup_min` 不触发；每次离开-回来一次** | 60 / 3 | **greeting** | **新增**（事件型） |

* 顺序：两条问候规则放在数组**末尾**——同一 tick 若既有规则（如 late_night）满足条件，
  仍由既有规则优先命中（有单测固定该行为）；单调度器串行，一个 tick 至多一个 cue。
* `host/proactive/rules.py` 的 `BUILTIN_RULES`/`BUILTIN_RULE_IDS` 同步为 7 条
  （规则文件缺失/损坏时兜底也包含问候），并新增唯一映射点
  `GREETING_KINDS = ("startup", "return")`、`greeting_kind(rule)`、`is_greeting_rule(rule)`：
  **kind 即条件名**——这两个 kind 由 scheduler 事件状态机判定，其余 kind 仍走规则 JSON 的
  `when`（states/time/days/min_duration/active_window）常规条件。

## 配置项（只加在 `shared/config.py` 的 `DEFAULTS`；不写 `config.json`）

```jsonc
"proactive": {
  // ……既有键不变（global_cooldown_min=30、per_day_cap=8、suppress_after_interaction_min=3、
  //      quiet_hours=00:30–08:00 等全部保持原语义）……
  "greeting_cooldown_min": 0,      // task-11：问候独立冷却桶（分钟）；0=不设。
                                   // 不占/不吃 global_cooldown_min；仍受日上限/交互抑制/静默/规则 interval
  "startup_greeting": {
    "enabled": true,
    "delay_s": 30,          // 启动后延迟多少秒问候（20–40s 区间；0 = 第二个 tick 起，首 tick 仍不触发）
    "window_min": 10,       // 到点后的有效窗口；窗口内被闸门挡住也不补发
    "fallback_lines": ["（她抬起头，朝你轻轻挥了挥手）……我在这儿呢。",
                       "（她看到你，眼睛亮了一下）……你来啦。"]
  },
  "return_greeting": {
    "enabled": true,
    "absence_min": 30,      // 连续离开 ≥30 分钟才问候（最小可行阈值）
    "window_min": 15,       // 回座事件有效窗口（覆盖 15s tick + 3min 交互抑制 + 抖动）
    "min_after_startup_min": 5,  // 启动后 5 分钟内不回座问候（lead1 §4④：防与启动问候连发）
    "away_idle_s": 900,     // idle_s ≥ 该值 → 判定离开（对齐 senses away 阈值）
    "present_idle_s": 120,  // idle_s < 该值且状态活跃 → 判定在场/回来
    "fallback_lines": ["（她看到你回来，肩膀放松了一点）……你回来啦。",
                       "（她抬起头看你，语气有点轻快）……回来啦，我一直在哦。"]
  }
}
```

* 宿主重启后 `ConfigManager` 用 `deep_merge(DEFAULTS, 磁盘 config)` → **缺键时新默认值直接生效**；
  用户以后主动改 `proactive.startup_greeting.*` / `proactive.return_greeting.*` /
  `proactive.greeting_cooldown_min` 可覆盖。
* 总开关仍是既有的 `proactive.enabled`（false → `build_scheduler` 返回 `None`，问候也完全安静）。

## 判定口径（关键：怎么算「启动」和「离开/回来」）

### startup（启动问候）

状态机在 scheduler 内存里，全部本地零 token：

1. **启动时刻** = 本进程 scheduler 的**第一次 `tick`**（宿主 `_proactive_loop` 在 `run()` 里
   启动后立即 tick，误差 ≤1 个 tick）；记录 `delay_s` 后的到点时间。
   **首 tick 只记录、永不开口**（`startup_first_tick`；lead1 §4①：UI/窗口刚建，气泡位置/焦点会错）。
2. **静默时段**：若「启动时刻」落在 `proactive.quiet_hours`（默认 00:30–08:00）内 →
   本次进程**永不触发**（`startup_greeting.cancelled=true, reason=quiet_hours`），
   **不补发**（08:00 后也不会补，单测固定）。
3. **到点后的有效窗口**：到点后 `window_min`（默认 10min）内、并且通过全局闸门才开口；
   若窗口内一直被闸门挡住（说话中/交互抑制/每日上限…）→ 过期作废，**不补发**。
   若启动时非静默、但到点已跨入静默（如 00:29:50 启动 + 30s 延迟）→ 静默结束后过期作废。
4. **每进程一次**：cue 产出即标记 `fired=True`；即使 NO_SPEAK/生成失败也不会二次触发。
   计数在内存，重启 = 新进程 = 可以再来一次（这就是「重启一次最多一次」）。
5. **照常受全局闸门**（只有冷却桶解耦，其它一个不少）：`proactive.enabled` → 说话中 →
   `suppress_after_interaction_min` 内交互 → `quiet_hours` → **问候冷却桶** →
   `per_day_cap` → 规则级 daily/cooldown/interval。启动时通常无交互/无 last_spoke，自然满足。

### return（回座问候）

**主口径（senses 在场信号；推荐路径）**——用现有 `host/senses` 快照的 `state`/`idle_s`：

* **离开**：`state == "away"` 或 `idle_s ≥ away_idle_s`（默认 900s，与 senses 的
  `away_after_s` 对齐，即约 15 分钟无键鼠输入）。进入离开后每 tick 记录
  `max(见过的 idle_s)` 与「自判定离开起累计时长」。
* **回来**：`state ∈ 活跃类`（gaming/coding/work/media/browsing/chatting）且
  `idle_s < present_idle_s`（默认 120s）→ 视为用户在场。
* **离开时长估算** = `max(从判定离开起累计的时长, 离开期间最后看到的 idle_s)`。
  后者（idle 秒 = 距上次输入的秒数）更接近真实离开时长，且能修正「away 阈值先吃掉 15min」
  的偏差。≥ `absence_min`（默认 30min）→ **latch 一个回座事件**；窗口 `window_min`
  （默认 15min）内首次通过全局闸门的 tick → 说出问候；**每个事件只问候一次**（cue 产出即消费）。
* 中性状态（`idle`=300–900s 无输入、`unknown`）**不开始也不结束**缺席判定，只累计时间。

**兜底口径（无可靠 senses 在场信号时）**：退化为「**距上次交互 ≥absence_min 后的首个新交互**」。
实现上每 tick 缓存 `interaction_age_s`（宿主已传），一旦观察到该值明显回落（= 用户新交互），
且回落前 ≥absence_min，就 latch 回座事件。因为此时人刚交互过，`suppress_after_interaction_min`
（默认 3min）会先挡一阵，所以问候会在抑制窗口结束后（约 3 分钟后）发出——**如实说明**。
交互不断（离开期间一直有对话）则永远不会满足「连续 ≥30min 无交互」，即 lead1 §4④ 的
「离开期间无对话」由定义保证（有单测）。

**其它边界**：

* 回座事件还挂着时用户又主动交互 → 视为「已经在互动」，**取消**这条迟到问候（不硬塞）。
* **启动后 <`min_after_startup_min`（默认 5min）回来** → 不连发第二次问候；事件保留到窗口内
  （≥5min 且 ≤15min 时补上，或窗口过期作废）——lead1 §4④。
* 回座规则与启动规则相互独立：静默时段内启动 → 启动问候取消，但 08:00 后用户回来仍可由
  **回座规则**问候（语义是「回来啦」，不是补发启动问候）。

### 冷却桶解耦（task-11 / lead1 §4③）

| 桶 | 谁用 | 默认 | 语义 |
|---|---|---|---|
| `global_cooldown_min` | morning / water / sedentary / late_night / bedtime（普通规则） | 30（coding/work ×2=60） | **原语义不变**：上一次**普通规则**开口后多久内不能再开口 |
| `greeting_cooldown_min` | startup / return（事件型问候） | 0（关闭） | 问候自己的冷却桶；只被**上一次问候**影响，不影响普通规则 |

实现要点（`host/proactive/scheduler.py`）：

* 每个 cue 结算时按 `kind ∈ GREETING_KINDS` 分开记录：普通规则写 `_last_non_greeting_spoke_at`，
  问候写 `_last_greeting_spoke_at`；`_last_spoke_at` 仍记录任意开口（仅 status 观测/`status_line`）。
* 冷却检查从「tick 前置全局闸门」下沉到 `_rule_can_fire`：普通规则查 global 桶（语义与原实现
  完全等价，`coding/work ×2` 不变），问候查 greeting 桶。
* **`per_day_cap` 仍是全局的**：问候开口也计入今日开口数（`spoke_today`），日上限到了两条问候
  也一起停；`suppress_after_interaction_min`/`quiet_hours` 同样前置生效。
* 结果：startup 在 13:00:31 开口后，water 仍在 13:45 准点（旧行为要 ~14:00）；真机日志会打
  `已开口（startup，问候）→ 今日 N/8 次；问候冷却桶 0 分钟（不占全局冷却 30 分钟）`。

## lead1 §4 避坑点核对（2026-11-28 @14:12）

| # | lead1 建议 | 落地 | 依据/测试 |
|---|---|---|---|
| ① | 别在第一个 tick 触发（UI/窗口刚建） | ✅ 首 tick 只记录启动时刻；`_can_startup` 硬保护 `now <= startup_at` → `startup_first_tick`（`delay_s=0` 也是第二个 tick 才可开口） | `test_startup_fires_after_delay`、`test_startup_delay_and_window_configurable` |
| ② | 别与 15s 规则 tick 同帧竞争/双发 | ✅ 单调度器串行：`tick` 至多产出一个 cue（命中即 `_pending`），生成未结算前后续 tick 返回 `pending`；问候消费后不会补发 | `test_greeting_no_double_send_same_tick`、s5 的 `test_scheduler_status_line_and_pending` |
| ③ | **事件型问候别占全局冷却**（独立冷却桶） | ✅ task-11：`greeting_cooldown_min` 独立桶；普通规则 global 桶不变 | `test_startup_does_not_delay_water`（核心）、`test_return_not_blocked_by_global_cooldown`、`test_non_greeting_still_respects_global_cooldown`、`test_greeting_cooldown_bucket_configurable` |
| ④ | 回座需离开 ≥30min 且期间无对话；启动后 <5min 回来不连发 | ✅ 离开/在场状态机 + `min_after_startup_min=5`；期间有对话（交互不断）→ 不满足连续无交互 | `test_return_presence_after_absence`、`test_return_below_threshold_no_greeting`、`test_return_requires_no_conversation_during_absence`、`test_return_min_after_startup_no_double_greeting` |
| ⑤ | TTS 未就绪先出文字、不补两次 | ✅ 复用既有发送管线：`_run_proactive` → `_voice_expected()` false / `_speak_or_skip` 未出声 → `_emit_turn_fallback` 只发一次文字/气泡（既有 helper，本任务未改 integrate.py） | `test_host_loop_passes_greeting_signals`（结构断言）；既有 `test_ui_s6`/`test_bubble_sync` 回归 |
| ⑥ | 每启动周期最多 1 次；异常吞掉不影响主流程 | ✅ `_startup_fired` 进程内标记（内存=每 instance 一次）；观察/条件函数全部本地且异常安全（坏配置/坏快照按默认），`_proactive_loop` 既有 try/except 兜底 | `test_startup_only_once_per_process`、s5 `test_proactive_loop_wiring` |

## 文案（复用现有 generator，不另起管线）

* 两条问候同样走 `host/proactive/generator.py` → **1 次** aux 模型 → 解析 1–2 句 + 0–1 动作；
  prompt 里带规则 `tone`（轻问候、不要求回应）、既有的人设/最近对话/关系/state_block/scene_block、
  `NO_SPEAK` 选项与隐私约束，上下文仍 ≤1200 字。
* **fallback 按 kind 专用**：`generator.fallback()` 对 startup/return 优先取
  `proactive.<kind>_greeting.fallback_lines`（其次 `DEFAULT_FALLBACKS` 里的问候句），
  **不会**落到通用兜底「还在忙呀 / 记得喝水哦」；其它规则的兜底行为保持不变（有单测）。
  aux 失败/超时/无模型/空回复/隐私命中 → 预置问候句；模型输出 `NO_SPEAK` → 静默且不耗冷却。

## 测试数据（全部本机、离屏；不联网/不出声/不弹窗/不碰真实 config.json）

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_proactive_greeting.py
  …… 31 项 ……
greeting tests: PASS 31/31        （task-4 的 25 项 + task-11 新增 6 项）

tests/test_proactive_s5.py      → proactive tests: PASS 25/25     （无回归）
tests/test_senses_s5.py         → senses tests: PASS 21/21        （无回归）
tests/test_settings_s6.py       → exit 0                          （配置默认值改动回归）
tests/test_ui_s6.py             → exit 0                          （主动台词 UI 回显回归）
tests/test_bubble_sync.py       → exit 0                          （气泡/TTS 兜底回归）
python -m py_compile host/proactive/*.py shared/config.py tests/test_proactive_greeting.py → exit 0
```

`tests/test_proactive_greeting.py` 覆盖清单：规则数据（7 条/唯一 id/原 5 条语义不变/内置兜底同步）、
kind→条件映射、既有规则优先级不被打乱；startup（首 tick 不触发、延迟到点、delay/window 可配、
quiet 不触发不补发、跨入静默过期不补发、窗口被闸门挡住不补发、每进程一次、disabled 开关）；
return（≥30min 触发、<30min 不触发、每事件一次、下次离开-回来可再触发、无 senses 交互兜底、
离开期间有对话不触发、启动后 <5min 不连发、quiet 内不触发、disabled 开关）；
**冷却桶解耦（task-11）**：startup 后 water 不被全局冷却延迟（含旧行为反向对照）、回座不被普通
全局冷却挡、普通规则 global 冷却（含 coding ×2）语义不变、问候自己的冷却桶可配、日上限仍计问候；
同 tick 不双发；文案（kind 专用 fallback、NO_SPEAK、prompt 带 tone）；host 接线结构断言
（含 TTS 未就绪走既有 `_emit_turn_fallback`）+ status 观测字段。

### 自证输出（脚本，原样；fake 时钟 + 真实 rules.json）

```text
=== A 冷却桶解耦：13:00 启动问候后，water 仍按 45min 准点（旧行为会被 60min 全局冷却拖到 ~60min）===
  t+0s 首 tick      -> tick | no_rule_matched[startup:startup_first_tick;water:duration=0<45min]
  t+31s 启动问候     -> CUE startup | fired
  status: spoke_today=1 greeting_ago=0.0 non_greeting_ago=None   ← 问候只进独立桶
  t+45min water     -> CUE water | fired                          ← 不再被 global_cooldown(60min) 挡

=== B 独立问候冷却桶 greeting_cooldown_min=60（回座被自己的桶挡，而非 global_cooldown）===
  t+31s 启动问候     -> CUE startup | fired
  t+46min 回来       -> tick | no_rule_matched[startup:greeting_cooldown(46/60min);return:greeting_cooldown(46/60min)]
  t+66min（>60min）  -> CUE return | fired
  status: greeting_cooldown_min=60.0 last_greeting_min_ago=0.0
```

### 状态机自证（task-4 原样保留；fake 时钟 + 真实 rules.json + fake LLM）

```text
=== A 启动问候（13:14:15 启动，15s tick，delay=30s，coding）===
  t+0s   -> tick | no_rule_matched[morning:when_time∉08:00–10:00;water:duration=30<45min;…]
  t+15s  -> tick | no_rule_matched[…]
  t+30s  -> CUE startup（13:14 启动问候（host 启动 30 秒后首次 tick；每进程一次）） | fired
  t+45s  -> tick | global_cooldown(0/60min ×2)     ← 只影响普通规则；问候不占这个桶

=== B 回座问候（回座规则单独演示；15:00 在场 → 离开 → 回来）===
  t+0min  present idle=5s    -> tick | no_rule_matched[return:no_return_event]
  t+5min  present idle=5s    -> tick | no_rule_matched[return:no_return_event]
  +5min   away    idle=1800s -> tick | no_rule_matched[return:no_return_event]
  +40min  away    idle=4200s -> tick | no_rule_matched[return:no_return_event]
  +1min   present idle=5s    -> CUE return（15:51 回座问候（离开约 70 分钟后回来；来源=presence））| fired
  status: {'enabled': True, 'absence_min': 30.0, 'pending': False, 'present': True,
           'absent': False, 'last_absence_min': 70.0}

=== C 静默时段启动（00:40）→ 不补发；08:10 用户回来 → 由回座规则问候 ===
  t+0（安静） -> tick | no_rule_matched[morning:quiet_hours(00:30–08:00);…]
  08:10 回来  -> CUE return（08:10 回座问候（离开约 450 分钟后回来；来源=presence））| fired
  status: startup_greeting={'enabled': True, 'delay_s': 30.0, 'fired': False,
          'cancelled': True, 'cancel_reason': 'quiet_hours'}

=== D 兜底文案（aux 失败 / 无模型）===
  startup  source=fallback text='（她看到你，眼睛亮了一下）……你来啦。'
  return   source=fallback text='（她看到你回来，肩膀放松了一点）……你回来啦。'
  startup  source=fallback text='（她抬起头，朝你轻轻挥了挥手）……我在这儿呢。'   ← 无模型时内置
  return   source=fallback text='（她看到你回来，肩膀放松了一点）……你回来啦。'
```

## 变更文件（工作树，未提交；task-4 + task-11 两轮）

| 文件 | 改动 |
|---|---|
| `resources/proactive/rules.json` | task-4：追加 `startup`（daily 1）与 `return`（daily 3、interval 60）；原 5 条字节级不变。task-11 未改 |
| `host/proactive/rules.py` | task-4：`BUILTIN_RULES`/`BUILTIN_RULE_IDS` 同步 7 条；新增 `GREETING_KINDS` / `greeting_kind()` / `is_greeting_rule()`（kind→事件条件唯一映射）。task-11 未改 |
| `host/proactive/scheduler.py` | task-4：问候配置读取、`_observe_greeting_signals`（启动计时/在场-离开状态机/交互兜底）、`_can_startup`/`_can_return`/`_latch_return_event`/`_consume_greeting_event`；**task-11**：冷却检查下沉 `_rule_can_fire` + 双桶（`_global_cooldown_reason` / `_greeting_cooldown_reason`）、`mark_result` 按 kind 分桶、首 tick 保护、启动后 5min 不回座、`status()` 增加桶观测字段 |
| `host/proactive/generator.py` | task-4：`DEFAULT_FALLBACKS` 增加 startup/return；`fallback()` 按 kind 优先专用文案；其它规则行为不变 |
| `host/proactive/__init__.py` | task-4：导出新符号；包文档更新 |
| `shared/config.py` | task-4：`DEFAULTS.proactive` 增加 `startup_greeting` / `return_greeting`；**task-11**：增加 `greeting_cooldown_min: 0` + `return_greeting.min_after_startup_min: 5`；未改任何既有键 |
| `tests/test_proactive_greeting.py` | task-4 25 项 → **task-11 扩到 31 项**（新增冷却桶解耦/water 不延迟/回座不被全局冷却挡/普通冷却不变/问候桶可配/首 tick/同 tick 不双发/离开期间有对话不触发/启动后 5min 不连发） |
| `docs/progress-greeting.md` | 本文件（含 task-11 冷却口径 / lead1 §4 核对表 / 测试数据 / 验收） |

**没有改 `host/integrate.py`**：`_proactive_loop` 已把 `_proactive_snapshot()`（含 state/idle_s）
与 `interaction_age_s` 传给 `scheduler.tick`；TTS 未就绪的文字兜底已在既有 `_run_proactive`
里（结构断言固定）。契约零改动、`pet/**` 零改动。

## 风险 / 权衡（给首脑与用户）

1. **问候不占全局冷却后，可能紧跟普通提醒**：例如 water 之后 1 分钟用户回来，回座问候仍会开口
   （旧行为会被 global 冷却挡掉）。这是 lead1 §4③ 的预期取舍。若嫌吵，可把
   `proactive.greeting_cooldown_min` 设成 10–15（只约束两次问候之间的最小间隔），
   或在 `proactive.suppress_after_interaction_min` 上收紧；`per_day_cap` 仍然统一封顶。
2. **普通规则的冷却基准**：现在 global 桶只看「上一次普通规则开口」，startup/return 不再刷新它；
   `coding/work ×2` 语义、`daily/interval/cooldown` 全部不变（单测对照）。
3. **senses 未识别的应用**：回来时前台是 app_map 里没有的 exe → `state=unknown` → 只移动鼠标
   不会判为「回来」（避免把探针失败误判成在场而说错话）。此时若用户与真白交互（打字/语音/
   点桌宠），走**交互兜底**（约 3 分钟后问候）；想覆盖该应用可把 exe 加进
   `resources/senses/app_map.json`。
4. **「离开」= 约 15 分钟无键鼠输入**（senses away 阈值），真实离开时长用 idle_s 估算
   （误差 ≤1 个 tick）。被动看视频/读长文 ≥30min 无输入再动鼠标，可能被问候一句「你回来啦」
   （可调大 `away_idle_s` / `absence_min` 降低误判）。
5. **回来即打字**：交互抑制 3min 会挡住回座问候；若这期间用户又交互一次，按「已在互动」
   取消该事件（不硬塞迟到的问候）。无 senses 的兜底口径固定会有这 ~3 分钟延迟。
6. **计数在内存**：与现有 S5 一致，host 重启清零；因此「启动问候」每重启一次可问候一次
   （规则 daily=1 也只在进程内计数，不跨重启累计）。
7. **静默时段内启动**：启动问候取消且不补发；但 08:00 后用户回来时，**回座规则**可能问候
   「回来啦」（语义正确，不是补发启动问候）——若用户不希望清晨被问候，把
   `proactive.quiet_hours` 拉长或 `return_greeting.enabled=false`。
8. 新增键只在 `DEFAULTS`；用户运行中的旧 host 不会写它们。重启新代码后首次 `save()` 才会
   把新默认值落进 `config.json`（缺键期间行为完全由默认值决定，无需手工改文件）。

## 重启后预期现象（用户验收；新实例 PID 13096/27956 当前仍是旧代码）

> 前提：用户重启 host（`run.cmd --ui --spawn-pet --voice`），非静默时段（08:00–00:30）。

1. **启动问候**：重启后约 30 秒（第 2–3 个 15s tick；首 tick 不触发）→ 聊天窗/气泡出现一句轻问候
   （有语音时同时朗读；TTS 未就绪则只出一次文字气泡）。日志关键字：
   `[proactive] 开口 rule=startup`、`[proactive] 已开口（startup，问候）→ 今日 N/8 次；
   问候冷却桶 0 分钟（不占全局冷却 30 分钟）`、`启动问候已触发（本进程仅一次）`。
2. **water 不再被启动问候推迟**：13:00 启动、13:00:31 问候后，若一直连续写代码，
   **13:45 准点出 water**（task-11 前要 ~14:00）。日志可在 13:45 看到 `[proactive] 开口 rule=water`
   而不是 `静默（原因：global_cooldown(44/60min ×2)）`。
3. **回座问候**：离开电脑 ≥30 分钟（约 15 分钟无输入后进入 away 判定）再回来（移动鼠标/回到
   键盘）→ 15s 内一句「回来啦」。日志关键字：
   `[proactive] 检测到离开（state=away …）→ 开始计缺席`、
   `[proactive] 检测到回座（离开约 N 分钟，来源=presence）→ 等待闸门放行`、
   `[proactive] 开口 rule=return`。
4. **不刷屏**：同一进程启动问候只一次、同一段离开回座只一次；静默时段（00:30–08:00）内两者都不开口；
   每日总上限（默认 8 次）仍把问候算在内。
5. **回退/调参**（改 `config.json` 后重启生效）：`proactive.startup_greeting.enabled=false` /
   `proactive.return_greeting.enabled=false` 分别关掉两项；`proactive.greeting_cooldown_min`
   控制两次问候最小间隔；`proactive.enabled=false` 全关。

## 常用命令

```powershell
cd 'D:\mashiro dsh\app'
& 'D:\mashiro dsh\.venv\Scripts\python.exe' -X utf8 tests/test_proactive_greeting.py
& 'D:\mashiro dsh\.venv\Scripts\python.exe' -X utf8 tests/test_proactive_s5.py
& 'D:\mashiro dsh\.venv\Scripts\python.exe' -X utf8 tests/test_senses_s5.py
```
