# S5 感知分支验收：实测统计 + water/sedentary 触发量化

> 会话：teammate `s5-senses`（task-8）｜2026-11-28｜起始 HEAD `38616f3`（任务期间其他分支提交到 `f837be8`；本任务 4 个文件**未提交**）
> 边界：**只读**产品源码；本文件与 `tools/senses_watch.py`、`docs/acceptance-s5.md` 是唯一新增；
> 未改 `host/**`/`shared/**`/`pet/**`、未改 `resources/proactive/rules.json`、未重启用户应用（PID 2220/26032）、未 commit。
> 解释器：`D:\mashiro dsh\.venv\Scripts\python.exe`

## 0. 结论摘要（给用户拍板用）

1. **现状 water/sedentary 不是坏了，是「触发条件苛刻 + 宿主重启清零 + 没有午间规则」**：
   真实 10 天日志里主动台词只开口过 **2 次**（water 1 次、late_night 1 次；sedentary / morning 各 0 次）。
   water 那 1 次精确命中「连续活跃 45 分钟」阈值（11-24 20:57），证明规则链路本身正常。
2. **上限**：忽略中断的理想连续写代码日，water 最多 3 次/天、sedentary 最多 2 次/天（两者合计 5 次/天，受各自 daily 上限约束）；
   现实里只要出现「≥5 分钟无输入（idle/away）」「宿主重启」「吃饭离开」，连续活跃计数就清零 → 实际 0–1 次/天。
3. **13 点不触发的直接原因**：规则表里**没有午间/下午问候规则**（morning 只在 08:00–10:00）；
   而当前实例 13:03:41 才启动，`active_min` 从 0 开始算 → water 最早 13:48、sedentary 最早 14:48（且期间不能有 5 分钟空闲/聊天抑制）。
4. 建议（不改代码、不影响已上线实例）：**优先补「启动问候 / 午间（11:30–14:00）问候」**；water/sedentary 不建议盲目放宽到 30min，
   否则在连续写代码日会很快撞 daily 上限（3+2 次/天）反而变吵。量化见 §4。

## 1. 数据与环境（只读实测）

* **当前实例**：host PID 2220 / pet PID 26032，`run-20261128-130341.log`，**13:04:00 感知循环启动**。
* **config 实际生效值**（`config.json`，覆盖默认）：
  * `senses.interval_s=2`、`senses.bucket_minutes=**60**`（默认是 20，用户 config 改了；
    所以「20min bucket」的验收口径在本机应为 **60min/桶**，30–60min 观察窗口内最多完成 **1 个桶**）、
    `buckets_keep=12`、`state_block_max_chars=400`、`collect_title=True`、`send_title_to_llm=False`、
    `log_path=_data/senses/samples.jsonl`、`log_retention_min=1440`（1 天滚动）。
  * `proactive.enabled=True`、`quiet_hours=00:30–08:00`、`global_cooldown_min=30`（coding/work ×2=60）、
    `per_day_cap=8`、`suppress_after_interaction_min=3`、`late_night_exempt=True`。
* **采样残留**（`_data/senses/samples.jsonl`，1 天滚动，共 1008 行）：2026-11-27 13:16 → 2026-11-28 13:18。
  * 状态分布：`coding 542 / browsing 315 / unknown 73 / work 45 / idle 33`。
  * unknown 73 条里：`python.exe 67`（我们自己的工具/测试进程）、`applicationframehost.exe 3`、空 exe 3
    → 属 **app_map 未覆盖**，不是感知失败（见 §3）。
  * 今天 00:03 有过 18 条采样、13:04 起 410 条；**12:47–13:03 是空窗**（宿主没运行），属于正常空窗不是异常。
* **历史日志证据**（`_data/logs/`，11-19 → 11-28，45 次宿主会话，累计宿主在跑 ≈ 773min / 12.9h）：
  * 宿主会话时长 ≥45min 的只有 4 次：11-20 159min、11-24 83min、11-24 91min、11-27 53min；≥90min 的 2 次。
  * **主动开口一共 2 条**（全部日志 grep: `[proactive] 开口`）：
    * `2026-11-24 20:57:32 rule=water state=写代码 连续活跃 45 分钟` → `chars=671 est_tokens=331`，语音+气泡成功；
    * `2026-11-24 23:00:13 rule=late_night state=写代码 连续活跃 36 分钟；深夜` → `chars=748 est_tokens=363`。
  * 11-24 20:12–21:12 的 bucket：`dominant=coding dist=[写代码 54m / …]` → 45min 阈值到点即触发，**模拟与日志逐分钟吻合**（见 §4 S1）。
  * 11-27 11:30 启动那次宿主跑了 53min，但 12:11 时 `active_min` 只有 **26 → 34 分钟**
    （日志 `water:duration=26<45min`，中间多次 `state=unknown` / `idle` 打断）→ **有宿主 uptime ≠ 有连续活跃**。
  * 11-20 13:43 那 159min 会话：bucket #1 `dominant=away dist=[离开 33m / 写代码 11m / 空闲 10m]` → 基本在挂机，water 也不会触发。
  * **morning 从未触发**：10 天日志里宿主最早 10:16 才启动，08:00–10:00 窗口内从没在跑（→ morning 0 次）。

## 2. aux（主动 cue）成本实测

| 项目 | water（11-24 20:57） | late_night（11-24 23:00） |
|---|---|---|
| 命中规则 | water / normal / 连续活跃 45min | late_night / high / 连续活跃 36min + 深夜 |
| 生成上下文 | chars=**671** est_tokens=**331** | chars=**748** est_tokens=**363** |
| state_block | 97 字 | 101 字（+scene 72 字，11-24 情景注入已生效） |
| 模型调用 | **1 次**（`source=llm`） | **1 次** |
| 延迟 | 827ms | 1313ms |
| 结果 | 气泡+聊天窗+DB+TTS+动作，5 条出站共用 1 trace | 同左 |

→ **每次命中只调 1 次 aux，上下文 671–748 字（远低于 1200 字硬上限）**；两次共 694 est_tokens，成本可忽略。
其余时间 15s tick 全本地零 token（日志 `[proactive] 静默（原因：…）；零 token`）。

## 3. 可疑误判（app_map 覆盖）

| 现象 | 数据 | 判定 |
|---|---|---|
| `python.exe` 未覆盖 | 67 条（占 unknown 92%） | **真缺口**：我们自己的脚本/工具窗口被算 unknown；不影响用户日常（正常用户很少把 python.exe 放前台），可选补一条 `coding` |
| `applicationframehost.exe` | 3 条 | Windows 壳进程，通常伴随 UWP，补进 `work` 或忽略均可 |
| 空 exe / probe 失败 | 3 条 | 启动瞬间 `GetForegroundWindow` 拿不到进程名，属预期降级 |
| `msedge.exe` + 标题含「哔哩哔哩」 | 315 条 browsing | 分类器**exe 优先于标题**，浏览器内看视频仍记为 browsing → 对 water（需 coding/work/gaming）无副作用，可接受 |
| `deepseek harness.exe` / `windowsterminal.exe` | 542+ 条 coding | 正确（用户主要工作窗口） |
| probe 超预算 | 每次启动仅 1 条（88–135ms，冷启动） | 只告警不打断，稳态 0.3–0.7ms，可接受 |

## 4. water / sedentary / morning 触发量化（只读模拟 + 真实数据校准）

方法：按 `rules.json`（HEAD 5 条规则，**不含** greeting-rules 并行分支的 startup/return）与
`config.json` 生效值，用 15s tick 复现调度器闸门（静默时段 / 状态 / 连续活跃时长 / active_window /
规则 daily·interval·cooldown / 全局冷却 coding×2=60min / 每日总上限 8 / 3 分钟交互抑制），
先对 11-24 真实日志校准（S1 模拟出 `water@20:57`，与实际日志**同分钟**），再跑典型日场景。

| 场景 | 触发 | 明细 |
|---|---|---|
| **S1 真实 11-24 晚：20:12 起连续写代码 63min** | **1** | water@20:57（连续活跃 45min）＝日志实测 |
| **S2 理想工作日 09:00–18:00 连续写代码（零中断）** | **6** | morning@09:00、water@10:00/12:00/14:00、sedentary@11:00/13:00 → water **3**（daily 上限）、sedentary **2**（daily 上限） |
| **S3 典型 4h 连续写代码 14:00–18:00** | **4** | water@14:45/16:45、sedentary@15:45/17:45 → water 2、sedentary 2 |
| **S4 现实工作日（09–12 + 13–18 写代码，每小时切 2min 浏览，午休 1h idle）** | **6** | morning@09:00、water@10:00/13:45/15:45、sedentary@11:00/14:45 → water 3、sedentary 2 |
| **S5 频繁离开型（写 6min 离开 5min ×30）** | **1** | 只有 morning@09:00；water/sedentary **0**（连续活跃每次清零） |
| **S6 今天模式：13:00 启动连续写代码 5h** | **5** | water@13:45/15:45/17:45、sedentary@14:45/16:45 |
| **S7 13:03 启动、连续写代码 30min（=当前挂机长度）** | **0** | 45min 还没到 |
| **S8 13:03 启动连续写代码 2h（解释 13 点不触发）** | **2** | water@**13:48**、sedentary@**14:48**（最早触发时刻） |
| **S9 08:00 启动连续写代码 2h（morning 窗口内）** | **2** | morning@08:00、water@09:00（morning 先占全局冷却 60min，把 water 从 45min 推到 60min） |
| **S10 10:16 启动连续写代码 2h（=真实历史最早会话）** | **2** | water@11:01、sedentary@12:01；morning **0**（10:00 窗口已过） |

**结论**
* **预期触发次数（现状规则）**
  * 理想连续 coding 日：water 3 + sedentary 2（=daily 上限，被各自规则限死，不会更多）；morning 0–1（取决于 08–10 是否在跑）。
  * 现实中断日（本用户典型）：**water 0–2 / sedentary 0–1**；实测 10 天只有 water 1 次、sedentary 0 次。
  * morning：本用户 **0**（10 天内最早 10:16 才启动，08–10 从未在线）；若某天 08–10 在跑则 +1。
* **「13 点不触发」拆解**（按重要性）：
  1. **结构性**：规则表没有午间/下午规则，morning 窗口 08:00–10:00 早已过去 → 13:00 没有任何规则在条件上成立；
  2. **计数器从启动起算**：当前实例 13:03:41 启动，`active_min` 从 0 计 → water 最早 **13:48**、sedentary 最早 **14:48**；
  3. **静默闸门**：若期间聊过天，`conversation_active(180s)` 会再压 3 分钟；说话中也会静默；
  4. **零点/静默时段无关**：quiet_hours 00:30–08:00，不影响 13 点。
* **若放宽的代价（供拍板）**：water 45→30min 只能把 S8 的 13:48 提前到 13:33，且连续 coding 日会更早撞 daily 3 上限；
  sedentary 90→60min 会让 S2/S4 类日子在下午更早出现第 2 次（总量仍被 daily 2 限死）。**收益有限、变吵风险更高**。
  更划算的是「事件型问候」：greeting-rules 并行分支正在加的 `startup`（启动 ~30s 后问候）能在 13:04 这种场景直接给一句，
  不需要放宽 water/sedentary。
* **并行分支交互提醒（不属于本任务改动，报告 Lead/greeting-rules 参考）**：
  已由 greeting-rules 分支提交（`9e313d0` / task-42）的 `rules.json` 含 `startup`/`return`。模拟显示
  **startup 若先命中会消耗全局冷却（coding 下 60min），把当天第一次 water 从 45min 推到 ~60min**；
  且在 08:00–10:00 启动时 `morning` 排在 `startup` 前面，morning 先命中会让 startup 的 10min 有效窗口过期（startup 静默）。
  建议 greeting-rules 侧确认这两处优先级/冷却交互。

## 5. 阈值/体验建议（不改 rules.json，仅建议）

1. 保持 water 45min / sedentary 90min 现状；**先补午间问候规则**（如 11:30–14:00、daily 1、文案「中午了，吃了吗」）比放宽有效。
2. 若要提高 water 命中率：把 **idle 重置阈值**从 300s 调大（如 600s）比降 duration 更自然——
   用户看视频/思考时 5 分钟不动不该清零「连续活跃」；但这是 `app_map.idle.idle_after_s` 配置，属阶段 3 设置项。
3. morning 若希望稳定出现：把窗口放宽到 08:00–11:00 或允许「当天第一次启动 + 非 quiet_hours」触发一次（事件型，greeting-rules 已在做）。
4. unknown 进程补 `python.exe`（可选，避免我们自己工具污染统计）。

## 6. 待用户真机做的观察

1. 重启后挂机 30–60min（正常 coding / 中间看 5–10min 视频 / 离开 5–10min），用 `tools/senses_watch.py --minutes 30|60` 出报告；
2. 重点核对：采样频率≈2s、bucket（本机 60min/桶）完成 1 个、state_block ≤400 字、无异常空窗、unknown 占比 <10%；
3. 若想看到主动台词：连续 coding ≥45min 且中途不离开 5min（water 最早 45min）、≥90min（sedentary 最早 90min）；
4. 深夜样例 & 午间问候是否要加，见 §5 与 Lead 汇总。

---
## 7. 工具 `tools/senses_watch.py` 首跑实测（2026-11-28 13:28，当前运行实例）

命令与产物（全部只读）：
```
.venv\Scripts\python.exe tools/senses_watch.py --minutes 30   → _data/logs/s5-watch-30min.txt
.venv\Scripts\python.exe tools/senses_watch.py --minutes 60   → _data/logs/s5-watch-60min.txt
.venv\Scripts\python.exe tools/senses_watch.py --minutes 90 --end 2026-11-24T21:42 → _data/logs/s5-watch-hist1124.txt
.venv\Scripts\python.exe tools/senses_watch.py --minutes 30 --json → _data/logs/s5-watch-30min.json
```
三个窗口 exit=0；`--json` 16 个顶层字段、可被 `json.load` 解析；`--strict` 在出现 FAIL 时退出码 1。

### ① 真机 30min 窗口（13:04 启动 → 13:28，覆盖当前实例）
| 指标 | 实测 |
|---|---|
| 采样 | **746 条 / 期望 900（82.9%）**，中位间隔 **2.0s**、p95 2.0s，覆盖率 **82.3%（24.7min）** |
| 空窗 | 0 段（窗口起点 12:58 早于宿主启动 13:04，工具在 `[7]` 明确标注「属正常空窗，不是异常」） |
| bucket | 生效桶长 **60min** → 本窗口 n/a；工具提示「预计 35 分钟后完成第 1 个桶」 |
| 状态分布 | coding 12.1min(48.8%) / unknown 9.9min(40.2%) / work 2.2min(9.1%) / gaming 0.5min(1.9%) |
| state_block | **chars=74 / est_tokens=29（≤400 PASS）**；重放起点=宿主 `[senses] 采样循环启动` 13:04:00 |
| scene_block 估算 | chars=67（≤240） |
| aux | 模型调用 **0 次**（窗口内无规则命中 → 零 token，符合设计）；静默 top：conversation_active×53、no_rule_matched×18、speaking×5 |
| 判定 | 采样 PASS / state_block PASS / aux PASS；**unknown FAIL（40.2%）** ← 见下方说明 |

**unknown 40.2% 的真相（重要，不是感知回归）**：这半小时**并行有 8 个开发 teammate 在跑测试/脚本**，
前台被 `python.exe×218`、`exstudio.exe×64`、`lw.exe×5`、`applicationframehost.exe×3` 占据，
这些都不在 app_map 里 → 全被算 `unknown`。用户自己挂机（没有并行开发进程）时应 <10%。
工具已把该明细列在 `[6] 可疑误判`（含「app_map 未覆盖进程」清单）。

### ② 真机 60min 窗口（12:28 → 13:28）
采样 723 条 / 期望 1800（40.2%）——**覆盖率低是因为窗口前 36 分钟宿主没启动**（13:04 才起），
工具 `[7]` 解释为正常空窗；bucket 仍 n/a（宿主启动不足 60min）。其余指标同上；`state_block=74 字`。

### ③ 历史窗口复盘（2026-11-24 20:12 → 21:42，water 那晚）
* 采样：**0 条**（`samples.jsonl` 只保留 1 天，11-24 的采样已被滚动掉——工具如实显示「无采样可重放」，**不伪造 state_block**）；
* bucket：**日志实测 1 个** `#1 t0=20:12 dur=3601s dominant=coding switches=15`；
* aux：**模型调用 1 次 / 命中 1 / 开口 1**，`chars=671 est_tokens=331（state_block=97 字）` → 与真实日志逐字一致；
* 静默原因：no_rule_matched×55、global_cooldown×39、conversation_active×11、speaking×1。

→ **工具三种用法（真机 30/60min + 历史复盘 + JSON）都跑通**；验收时用 `docs/acceptance-s5.md` 的模板抄表即可。

## 8. 回归结果（串行，2026-11-28）

| 测试 | 条数 | 耗时 | 结果 | 备注 |
|---|---|---|---|---|
| `tests/test_senses_watch.py`（**新增**） | 11 | 0.5s | **PASS 11/11** | 工具单测：config 生效值 / jsonl 坏行容错 / 采样统计 / 状态归属 / Aggregator 重放 state_block 预算 / 日志 aux 解析 / 可疑误判 / 判定 / CLI JSON 端到端（纯假数据，不碰用户窗口） |
| `tests/test_senses_s5.py` | 21 | 0.4s | **PASS 21/21** | 感知 probe/classifier/aggregator/state_block/jsonl 全绿；真实采样均值 <5ms 断言通过 |
| `tests/test_proactive_s5.py` | 25 | 3.0s | **PASS 25/25** | 含 `test_load_real_rules_file`（当前工作区 rules.json 已是 7 条＝greeting-rules 并行分支新增 startup/return，**测试与规则同步、未出现中间态失败**） |

* 环境：`D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）；输出落 `_data/logs/s5-accept-test_senses_s5.py.log` / `s5-accept-test_proactive_s5.py.log`。
* 仅跑这两套 S5 相关测试 + 工具单测（重负载测试串行、控制时长，未做全量基线——全量由 verifier 分支负责）。
* 并行分支状态（2026-11-28 13:35 `git status`）：greeting-rules 已提交 startup/return（`9e313d0` / task-42），
  S4/S6/verifier/engine/fit 等分支也陆续提交到 `f837be8`；工作区剩余改动属其它分支的进行中交付。
  **本次回归在三套测试与当前规则同步的状态下跑，25/25 + 21/21 + 11/11 全 PASS，没有并行中间态失败。**
  我方只新增 `tools/senses_watch.py`、`docs/acceptance-s5.md`、`docs/progress-S5-accept.md`、`tests/test_senses_watch.py`，
  未触碰 `host/**`/`shared/**`/`pet/**` 与 `resources/proactive/rules.json`。
* 两套测试均为纯 fake/内存用例（不联网、不弹窗、不截图），对用户桌宠无负载影响。

