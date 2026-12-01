# 「说」（S3b）+ 语音卫生（S7）真机验收清单

> 用途：用户照着点/听就能验收「说」链路 + 语音卫生；自动部分已由 agent 跑过（§1），
> 本文件重点是**人耳听感**（agent 无法替你判断「还是不是她」）。
> 环境：`D:\mashiro dsh\app`｜HEAD `f837be8`（语音链路 `host/voice/**`、`host/brain/postprocess.py`、`translate.py` 工作树无未提交改动 = 干净现值）
> 前置：**TTS 9880 在跑**（`start-tts.cmd`，2026-11-28 agent 实测 `/` 活探针 OK）、应用已启动（`run.cmd`）；要顺带验「常听暂停」需带 `--voice`（`run-voice.cmd`）。
> 约束：验收期间**不要重启 TTS**；只需正常对话听感。

## 0. 一句话怎么验

复读下面 §3 的 10 项，每项按「操作 → 预期 → 失败 grep」做一遍；全过 = 「说」+ 语音卫生验收通过。
**重点三项**：② 句间空隙、⑤ 气泡时长≈语音、⑦ 打断（这三项是历史真机最常翻车的）。

## 1. 自动部分实测（2026-11-28 agent 跑过，供对照）

### 1.1 回归（串行、输出已重定向到 `_data/logs/accept-voice/`）

| 套件 | 结果 | 耗时 | 说明 |
|---|---|---|---|
| `tests/test_voice_gsv_s3b.py` | **68/68 ALL PASS** | 39.7s | S3b 说链路全量（gsv 客户端/splitter/translate/player/viseme/policy/hybrid 预取/打断） |
| `tests/test_tts_recovery.py` | **9/9 ALL PASS** | 6.2s | TTS 晚到自愈 / 不可用降级 / 不阻塞对话 |
| `tests/test_bubble_sync.py` | **8/8 ALL PASS** | 6.1s | 气泡与语音同步（D-006j/D-006n ④） |
| `tests/test_voice_accept_s3b.py`（本轮新增，只读） | **36/36 ALL PASS** | 0.1s | S7 朗读轨规则 + 单轨隔离 + 管线顺序 + 文本轨人设 + 翻译忠实 |
| 失败分类 | **0 失败、0 环境债** | — | 三条命令 exit=0；日志见 `_data/logs/accept-voice/` |

> 佐证：语音链路文件在本次运行时工作树干净（`git status -- host/voice host/brain/postprocess.py` 无改动），
> 因此结果反映当前 HEAD 现值，不是并行分支中间态。

### 1.2 TTS 真合成实测（2 句短文本，非压测；`_data/logs/accept-voice/tts_probe.log`）

| 指标 | 句 A（`おはよう。今日もいい天気だね。`） | 句 B（`浅倉さん、こんばんは。`） |
|---|---|---|
| 调用方式 | 原生 `POST /tts`（streaming 计时） | `GsvClient.tts()`（真实客户端路径） |
| HTTP/返回 | 200 `audio/wav` | wav bytes |
| 大小 | 162,604 B | 126,764 B |
| **首包** | **3267.1 ms** | n/a（非流式） |
| **总时长（合成）** | **3283.5 ms** | **2709.6 ms**（client 记录 2703.0ms） |
| **采样率/格式** | **32000 Hz / 单声道 / 16bit** | **32000 Hz / 单声道 / 16bit** |
| 音频时长 | 2540.0 ms | 1980.0 ms |
| 活探针（`GET /`） | kind=ok，5.6 ms | — |

读法：
- `voices.json` 的 `streaming_mode=false`（spec 默认，短句不需要流式）→ **首包≈总时长（差 16ms）**，
  即服务端**整段合成完才返回**，没有音频流式到达。真实「首音」= 首段合成 2.7–3.3s + 播放器启动，与历史
  单请求 p50 2672ms（D-003）同量级。你听到的「说完到出声」多出来的部分是 LLM 生成 + 翻译，不含在这里。
- 音色/采样率符合预期（GSV 32k）；两句共 2 次合成、约 6s，未压测、未重启服务。

### 1.3 G3 语音注册表审计（`prompt_text` ⇔ 参考音频；2026-12-01 新增可复跑证据）

> 背景（report P0-3）：`prompt_text` 写错/换音频忘改 = **静默走音**，服务不报错。
> 真白 8 条参考音频的约定是「文件名就是这句话」；本工具把它变成可复跑的 PASS/FAIL。

```powershell
cd D:\MashiroPet
# ① 默认：纯文件名模式（无第三方依赖，秒级）——断言 prompt_text == Path(ref_audio).stem
.venv\Scripts\python.exe -X utf8 tools\audit_voice_prompt.py

# ② 可选：本地 SenseVoice 回读（需 resources/asr/funasr-llamacpp；不联网、不起 GSV）
.venv\Scripts\python.exe -X utf8 tools\audit_voice_prompt.py --asr

# ③ 负向自证：改一条 prompt_text 必须非零退出并指出条目
#    改完再跑 ①，期望 exit=1、输出 FAIL mashiro · ref_audio 与两段文本差异
```

| 检查 | 判定口径 | 本轮实测 |
|---|---|---|
| 文件名模式（硬门禁） | 默认 `ref_audio` 的 `prompt_text` 必须逐字等于文件名 stem；同时枚举 8 条参考音频（默认 + 7 候选）校验文件存在/文件名非占位符/不重复 | **8/8 条通过；prompt_text 逐字断言 1/1；exit=0** |
| ASR 回读（可选） | 归一化后单条相似度 ≥0.80 记为一致；**条目一致率 = 一致条数/总条数 ≥95%**；平均字符相似度仅作参考（SenseVoice 日语固有误差约 5–8%） | **8/8 条一致 = 100% ≥95%；平均相似度 93.6% / 最低 82.8%；exit=0** |
| 负向自证 | 故意把 `prompt_text` 改成别的话 → `FAIL`，指出 `mashiro · ref_audio`，exit=1 | **成立**（`tests/test_pack_voice.py::test_voice_prompt_audit_points_at_mutated_entry`） |

- 证据文件：`_data/voice-audit.json`（默认）；本轮 `--asr` 另存 `_data/voice-audit-asr.json`（命令里加 `--json _data/voice-audit-asr.json`，避免覆盖纯文件名结果）。
- 复用口径：归一化与 `tools/asr_ab.py::normalize_text` 同语义（去标点/空白/全半角），但本工具默认模式**只依赖标准库**，不 import numpy/soundfile。
- 相关自动测试：`tests/test_voice_probe_matrix.py`（探针 5/5 + 分句 4/31/120 边界）、`tests/test_pack_voice.py`（审计工具 5 条，含真白 8 条回归）。

## 2. 验收前置检查（30 秒）

```powershell
cd "D:\mashiro dsh\app"
# ① TTS 在跑（应 True；且不要在验收期间重启它）
Test-NetConnection -ComputerName 127.0.0.1 -Port 9880 -InformationLevel Quiet
# ② 当前实例日志（最新 run-*.log）
$log = Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content $log -Encoding utf8 | Select-String "TTS 就绪|S3a|ListenService 已启动|hybrid|SpeakStart" | Select-Object -Last 8
```
期望至少看到 `[voice] TTS 就绪：gpt-sovits-api-v2…`；带 --voice 时另有 `ListenService 已启动`。

## 3. 真机听感验收清单（逐项：操作 → 预期 → 失败 grep）

> 判定口径：**全部满足**才算该项 PASS；有任何一条不满足记 FAIL 并把 grep 到的日志行贴给 Lead。

- [ ] **① 逐句播放完整**：连聊 3–5 轮（先短句，再让她回复 2–3 段的长回复）。
  - 预期：每句都念、不吞句、不重复、不串音；没有「念到一半断掉」。
  - 失败 grep：`[speak] SKIP stage=`、`[speak] 第 .* 句预合成异常`、`[speak] batch：.*全部跳过/失败`
- [ ] **② 句间空隙（重点）**：让她回复 2–3 句的长回复，听句与句之间。
  - 预期：句间**基本无「等她合成」的空档**（hybrid 预取 2 段/1500ms）；最多偶发 1 次短等待（合成长尾物理下限）。
  - 失败 grep：`[speak] hybrid 等待下一段 (\d+) ms（合成长尾）` —— 记录次数与毫秒；连续多次 >500ms 记 FAIL
  - 参考：D-006o 验收数据 2 句/3 句空隙 = 0。
- [ ] **③ 首音时延**：说一句后从「发送」到她出声。
  - 预期：体感与之前相当或更快；日志 `[speak] hybrid 首音 XXXX ms` 在 2.5–6s 量级（含 LLM+翻译；纯合成见 §1.2 = 2.7–3.3s）。
  - 嫌慢可调 `voice.hybrid_prefetch_timeout_ms`（800 更快 / 3000 更稳），不改代码。
  - 失败 grep：`[translate] 空译文`、`[speak] SKIP stage=translate`
- [ ] **④ 口型同步**：看着模型嘴部听。
  - 预期：嘴型跟着语音开合（`voice.lip_max_open=0.55` 上限），不抖、不滞后明显、说话时嘴不该一直闭。
  - 失败 grep：`[lip] .* frames=(\d+)`（frames=0 或远小于播放时长 → 记 FAIL）、`[voice] 本轮语音结束：speak N/N 句，pet.lip 共 M 帧`
- [ ] **⑤ 气泡时长 ≈ 语音（重点，D-006n ④）**：听长句时看气泡。
  - 预期：朗读期间气泡**一直在**（不等 6s 就消失）；说完约 1.2s 后淡出；气泡文字 = 朗读的同一句最终文本。
  - 失败 grep：`[bubble] 与语音同步出气泡（SpeakStart）`、`[bubble] 语音结束 → 气泡收尾 replace ttl=1200ms`
- [ ] **⑥ 动作/表情与语音同刻（D-006j）**：看动作/表情与开口的时序。
  - 预期：动作/表情/气泡与语音开播**同一刻**出现；说完动作末帧比语音略长（约 1.15s）再回 idle01，不突然定格。
  - 失败 grep：`[sync] SpeakStart 同步发 action/emotion/bubble`、`[sync] SpeakEnd 回 idle`、`[sync] 有语音预期但没有 SpeakStart`
- [ ] **⑦ 打断（重点）**：她正在说话时按聊天窗 Esc（或打字发送）。
  - 预期：语音**立刻停**（<0.5s），气泡收尾、动作回待机；不卡死、不继续念后面句子。
  - 失败 grep：`[interrupt] .* → brain.interrupt() + tts.abort()`、`[speak] abort .* http_closed=(true|True)`、`[voice] SpeakEnd .* interrupted=True`、`[player] 打断：丢弃未播`
- [ ] **⑧ 常听暂停（需 `--voice`）**：她说话时对着麦说话/制造声音。
  - 预期：朗读期间常听暂停（不自听、不打断）；说完自动恢复常听。
  - 失败 grep：`[听] 暂停常听（reason=tts）`、`[听] 恢复常听`、`[voice] SpeakStart .*（开始出声 → 已暂停常听防自听）`
- [ ] **⑨ 静音开关**：右键托盘「静音」/ 配置 `voice.mute=true`（或环境 `BANDORIPET_NO_AUDIO=1`）。
  - 预期：**不出声**但气泡/动作/口型照常，对话不卡（null sink 虚拟输出）。
  - 失败 grep：`[speak] 静音开关命中`、`[player] 静音开关命中（voice.mute .* null sink`
- [ ] **⑩ 连续播放/多句不重叠**：连续聊 5 轮、每轮 2–3 句。
  - 预期：句子按顺序连续播、不重叠、不丢末句；打断后下一轮仍正常。
  - 失败 grep：`[speak] hybrid 追加第 \d+ 段`、`[voice] 本轮语音结束：speak (\d+)/(\d+) 句`
- [ ] **⑪ 语音卫生听感（S7，人耳）**：听 3–5 句，关注结巴「あ、あの…」/句尾「…かも」/多余省略号。
  - 预期：**明显减少**（本轮自动侧已确认：朗读轨规则生效 + 翻译提示词=忠实翻译；每句最多 1 个省略号/1 个句尾かも，保留辨识度）。
  - 失败 grep：`[translate] zh=.* → ja=.*`（看日语是否还带 `あ、あの`/`かも`；若大量出现=旧实例未重启或提示词回退）
  - 「还是不是她」由你人耳判断（S7 只收敛朗读轨，不改文本轨人设）。
- [ ] **⑫ 故障降级不崩**：TTS 未就绪时（例如刚启动还没 warmup 完）发一句。
  - 预期：只出文字/气泡，对话不崩、不卡；TTS 就绪后下轮自动有声。
  - 失败 grep：`[voice] TTS 未就绪`、`[voice] TTS 自愈重试`、`[voice] speak 异常（本轮降级为只出文字`

## 4. 快速排障（日志 grep 一条命令）

```powershell
$log = Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content $log -Encoding utf8 | Select-String "\[speak\]|\[bubble\]|\[sync\]|\[lip\]|\[translate\]|\[voice\]|\[interrupt\]|\[听\]" | Select-Object -Last 40
```
要点：`[speak] SKIP` = 被 policy/翻译/归一化跳过；`hybrid 等待下一段` = 句间空隙；`SpeakEnd interrupted=True` = 打断生效；
`[bubble] 与语音同步出气泡` 出现 = 气泡在等语音（D-006j 生效）；`[lip] frames=` 是口型帧数证据。

## 5. 复跑自动部分

```powershell
cd "D:\mashiro dsh\app"
..\.venv\Scripts\python.exe -X utf8 tests\test_voice_gsv_s3b.py
..\.venv\Scripts\python.exe -X utf8 tests\test_tts_recovery.py
..\.venv\Scripts\python.exe -X utf8 tests\test_bubble_sync.py
..\.venv\Scripts\python.exe -X utf8 tests\test_voice_accept_s3b.py   # S7 只读验收（不联网）
```
> 想再测一次真实合成（会占用 TTS 约 6s，请先确认不在对话中）：
> `..\.venv\Scripts\python.exe -X utf8 _data\voice-accept\tts_probe.py`（只 2 句、不重启服务；脚本不入库）。

## 6. 判定与留证

- **通过**：§3 的 ①–⑫ 全满足；② 空隙 ≤1 次/回复且 <500ms；⑤ 气泡在朗读期间不消失；⑦ 打断 <0.5s 且不卡死。
- **失败**：记录「项目 + 时间点 + 日志原文行」贴给 Lead；同时保留 `_data/logs/run-*.log`。
- 已知限制（不算失败，见 `docs/progress-S3b-accept.md` §5）：hybrid 长尾偶发等待、首音 2.7–3.3s（纯合成）、
  短句无流式、连续合成串行、`わ、わかった` 结巴规则未加（新提示词已不产生）、文本轨 C 单轨会把句首
  「那个孩子」的「那个」当填充词删掉。
