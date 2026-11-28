# S5 情景感知 · 30–60min 真机观察验收说明

> 分支：S5「感知」（host/senses）｜HEAD `38616f3`｜2026-11-28
> 目标：把「挂机 30–60 分钟看感知是否正常」变成**一条命令 + 一张表**，不用翻日志。
> 工具：`tools/senses_watch.py`（只读：不联网、不调 LLM、不碰窗口/进程、不改文件）。
> 边界：本文档与工具不改 `host/**`、`shared/**`、`pet/**`；不重启应用；不做 git commit。

## 1. 怎么看（工具用法）

```bat
cd D:\mashiro dsh\app

:: 最近 30 分钟（挂机观察最常用）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 30

:: 最近 60 分钟（跨一个 bucket 周期）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 60

:: JSON（存证/给脚本用）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 60 --json

:: 严格模式：有 FAIL 判定时退出码 1（可用于验收脚本）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 30 --strict

:: 复盘历史窗口（samples.jsonl 只保留 1 天；更早的 aux/bucket 仍可从日志看）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 90 --end 2026-11-24T21:42

:: 看误判清单里的窗口标题原文（默认只显示 hash，保护隐私）
.venv\Scripts\python.exe tools/senses_watch.py --minutes 30 --show-titles
```

其它参数：`--samples <path>`（默认取 config `senses.log_path`）、`--config <path>`、
`--log-glob <glob>`（默认 `_data/logs/*.log`，传 `none` 只看采样）、`--top N`（清单条数）。

**输出 8 段**：`[1] 采样`（条数/期望/中位间隔/覆盖率/空窗）、`[2] bucket`、
`[3] 状态分布`、`[4] state_block 字数`、`[5] aux 主动 cue`（调用次数/chars/est_tokens/静默原因）、
`[6] 可疑误判`（app_map 未覆盖进程 / unknown / 标题兜底 / 浏览器内视频 / 启动器被算游戏）、
`[7] 异常/空窗`、`[8] 判定`（PASS/WARN/FAIL）。

> 工具默认读 `config.json` 的**实际生效值**。本机 `senses.bucket_minutes=**60**`（默认是 20，
> config 里被改成 60）→ 挂机 30 分钟只能看到「半个桶」，**60 分钟窗口才会完成第 1 个桶**。

## 2. 判定标准（验收口径）

| # | 项目 | 判定标准 | 本机实测参考（2026-11-28 13:04 实例） |
|---|---|---|---|
| 1 | 采样频率 | 中位间隔 ≈2s（1.5–3s 内）、窗口覆盖率 ≥60%（宿主整窗在跑时） | 中位 **2.0s**、p95 2.0s；覆盖率取决于窗口是否包含宿主重启前的空窗 |
| 2 | 采样预算 | 单次 probe 均值 <5ms，超预算只告警不打断 | 日志 `probe=0.3–0.7ms`，冷启动首条 88–135ms 告警 1 次 |
| 3 | bucket | 每 **60min**（本机 config）完成 1 个，日志 `bucket #N ... dur≈3600s`；重启会重开桶 | 13:04 启动 → 第 1 个桶 14:04 才完成 |
| 4 | state_block | ≤**400 字**（实测 71–77 字 / est_tokens≈29），只含状态/时长，**无进程名/标题** | `chars=74 est_tokens=29` |
| 5 | 本地规则 | 15s tick 全本地零 token；日志每 15s 一条 `[proactive] 静默（原因：…）；零 token` | 静默原因 `conversation_active / no_rule_matched / speaking` |
| 6 | aux 成本 | **规则命中才调 1 次** aux；上下文 ≤1200 字；全局冷却 30min（coding/work ×2=60min） | 实测两次开口 chars=**671 / 748**、est_tokens=**331 / 363** |
| 7 | 误判 | `unknown` 占比 <10%；app_map 未覆盖进程清单可解释 | 正常使用时应 <10%；**并行跑开发/测试脚本时会升高**（python.exe 等占前台） |
| 8 | 空窗 | 宿主未运行/休眠造成的空窗要能解释；采样中位间隔不应 >4s | 13:04 前无采样 = 宿主未启动，正常 |

> `FAIL` 只在「窗口内 0 采样 / state_block 超预算 / 上下文超 1200 字 / unknown>25%」等硬问题出现；
> 宿主中途重启导致的覆盖率低、bucket 未完成会给出 `WARN` 或 `n/a`，并在 `[7]` 说明原因。

## 3. 30/60min 报告模板（复制填写）

```markdown
### S5 感知观察报告 · <日期/时间> · 窗口 <30/60> 分钟
- 实例：host PID ____ / pet PID ____；bucket_minutes=____（本机 60）
- 窗口：__:__ → __:__（宿主启动 __:__）

[采样] 采样 __ 条 / 期望 __（__%）｜中位间隔 __s｜覆盖率 __%｜空窗 __ 段（最长 __ 分钟）
[状态] coding __%(__分钟) / work __% / media __% / browsing __% / unknown __%（主要进程：____）
[bucket] 日志实测 __ 个；桶长 __ 分钟；dominant=____；switches=__
[state_block] chars=____ est_tokens=____（≤400 字：PASS/FAIL）；scene_block chars=____
[aux] 模型调用 __ 次｜命中 __｜开口 __｜chars __–__｜est_tokens __–__｜静默 top：____
[误判] unknown __ 条（__%）；app_map 未覆盖进程：____；浏览器内视频 __ 条
[异常] 空窗/超预算/坏行：____
[判定] PASS / WARN / FAIL（FAIL 项：____）
[结论] 感知是否正常：____；要不要补 app_map：____；主动台词是否出现：____（规则/时刻）
```

## 4. 真机操作步骤（用户按顺序做，约 60 分钟）

前置：`cd D:\mashiro dsh\app` 后正常启动 `run.cmd`（或用户自己的启动方式）；确认日志出现
`[senses] 采样循环启动：每 2.0s 一次` 与 `[proactive] 调度启动：每 15s tick`。**先记下宿主启动时刻**（工具会显示）。

| 阶段 | 时长 | 怎么做 | 预期（用工具看） |
|---|---|---|---|
| A. 正常写代码 | 15–20min | 正常 coding，键鼠持续有操作 | `coding` 占比最高；中位间隔 2.0s；state_block ≤400 字 |
| B. 看视频 | 5–10min | 打开 B 站/播放器看一段（别最小化到后台） | 状态出现 `media`/`browsing`；water/sedentary 不应被浏览器干扰 |
| C. 离开 | 5–10min | 离开键鼠（但别关应用） | 约 5min 后 `idle`、15min 后 `away`；此段不应有主动台词 |
| D. 连续 coding | ≥45min（想验 water 就做满 45min，中途不要离开 5min） | 连续工作，**不要有 ≥5 分钟无输入** | 到 45min 应命中 water：日志 `cue 命中 rule=water … 连续活跃 45 分钟` → `生成上下文 chars=…` → `开口`；工具 `[5]` 模型调用 = 1 次 |
| E. 挂满 60min | — | 继续挂着到宿主启动满 60min | 第 1 个 bucket 完成：日志 `bucket #1 … dur≈3600s dominant=…`；工具 `[2]` 日志实测 1 个 |

**观测结束**：跑 `--minutes 60` 出报告；想确认退出汇总可看日志 `[autonomy] 会话汇总：感知采样 N 次 / bucket M 个；主动命中 X 次 / 开口 Y 次 / NO_SPEAK Z 次`。

> ⚠ 观察期间**尽量别同时跑我们这些开发脚本/测试**（它们会把 `python.exe`、`exstudio.exe` 顶到前台，
> 导致 `[6]` 的 unknown 占比偏高、`[8]` 出现 unknown FAIL——那是「工具输出被并行开发污染」，不是感知坏了）。
> 2026-11-28 13:16 那次首跑就因此 unknown=37.7%；用户自己挂机时应 <10%。

## 5. 后台到底记了什么（解释给用户）

| 落盘 | 频率 / 大小 | 内容与隐私 |
|---|---|---|
| `_data/senses/samples.jsonl` | 每 2s 一条 ≈ 4.3 万条/天、**1 天滚动** | `ts / exe 名 / idle_s / state / confidence / matched / title_hash`；`title` 原文**只在本地**截断 80 字，`send_title_to_llm=False` 永不进 LLM |
| `_data/logs/run-*.log` | 持续 | `[senses] #N state=… idle=… probe=…ms`（每 60s 一条）；`bucket #N …`（每 60min）；`[proactive] 静默（原因…）；零 token`（每 15s）；命中时 `cue 命中` → `生成上下文 chars=… est_tokens=…` → `开口` |
| 内存计数 | 重启清零 | 冷却/每日次数/连续活跃从进程启动重新计——**这也是 water/sedentary 在频繁重启的开发期很少触发的原因**（详见 `docs/progress-S5-accept.md` §1/§4） |

**隐私底线**：进程名/窗口标题只在本地文件里；`state_block`/`scene_block`/LLM prompt 只含中文状态类别，不含 exe/标题；
主动台词生成后还会做一次黑名单校验，命中 exe/标题 → 换预置文案。

## 6. 常见问题（看到这些先别慌）

| 现象 | 原因 | 处理 |
|---|---|---|
| `[1] 窗口内 0 条采样` | 宿主窗口外启动/没运行/`--end` 选错 | 确认应用在跑；`--minutes` 覆盖到宿主启动之后 |
| `[2] bucket 0 个` | 本机桶长 60min，挂机不足 60min | 挂满 60min 或看 `--minutes 90` 窗口 |
| `[6] unknown 很高` | 并行开发脚本（python.exe/exstudio.exe）占前台 | 用户独立挂机复测；或把 `python.exe` 补进 app_map coding（阶段 3 可选） |
| `[5] aux 0 次` | 规则未命中（最常见，属正常零 token） | 看 `[5] 静默原因`/`未命中规则挡回`；想触发 water 见 §4 阶段 D |
| `state_block` 每 60min 才更新 | 桶长 60min | 正常；不影响 15s 规则判定 |

---
配套量化与回归数据：`docs/progress-S5-accept.md`。
