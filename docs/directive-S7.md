# 指示 · S7（语音卫生）

> **本文件只由首脑写**，S7 分支只读；最新条目在最上面。
> 本会话是 2026-11-17 的**应急开一轮**：用户真机反馈「语音结巴与かも口癖仍经常出现」，
> 由 teammate `s7-hygiene` 执行 **task-6 / D-006g**，产出写在 `docs/progress-S3b.md` 末尾（S3b 通道）。
> 长期协议见 `HANDOVER-LEAD.md` §13.3 / `TASKS.md` §8（用户 01:46 裁决 **C 单轨**：文本轨也压）。

---

## D-004 · 2026-11-19 17:06 · 【验收通过】D-006o：句间空隙清零（hybrid 预取 + 翻译并行/合成串行）

### 首脑复核（观察 @17:04）
- 我复跑：`tests/test_voice_gsv_s3b.py` **68 条 ALL PASS**（63 + 5 D-006o）。
- 代码核过（`host/voice/service_speak.py` 单文件，未动 integrate/player——分工正确）：
  - hybrid 预取：按句序收结果，`已就绪段数 ≥ hybrid_prefetch_segments(默认2)` 或 `超时 hybrid_prefetch_timeout_ms(默认1500ms)` 才开播；单句立即播；超时仍开播并走"边播边续"安全网；
  - 两阶段限流：阶段 A 翻译并行（`translate_concurrency` 默认 2）；阶段 B 合成按句序串行（`batch_concurrency`；asyncio.Event 闸门防插队）。
- **真机 GSV 实测数据认可**（旧 hybrid 空隙真机复现）：

  | 场景 | 旧 hybrid 首音/空隙 | 新预取 首音/空隙 | all_ready 首音/空隙 |
  |---|---|---|---|
  | 2 句 | 3084ms / 740ms×1 | 4580ms / **0** | 5521ms / 0 |
  | 3 句 | 2826ms / 792ms×2 | 5935ms / **0** | 7623ms / 0 |

  同为零空隙时新预取首音比 all_ready 快 0.94s（2 句）/1.7s（3 句）。旧 hybrid 空隙根因 = GSV 单句 2.5–4.1s > 段音频 1.9–2.4s（每个句边界必等）——与用户"个别句子出现空隙"的真机描述一致。

### 首脑落地
1. `shared/config.py` DEFAULTS 已加：`voice.hybrid_prefetch_segments=2`、`voice.hybrid_prefetch_timeout_ms=1500`、`voice.translate_concurrency=2`（另：`ui.bubble_sync_ttl_ms=30000`、`ui.bubble_after_speech_ms=1200`、`pet.action_tail_ms=400` 也已加，供 S6d 用）。
2. `resources/tts/spec/voice-flow.md` 已同步 hybrid 预取时序 + 真机数据。
3. **默认值裁决**：`hybrid_prefetch_timeout_ms` 保持 **1500**（首音与空隙的平衡；用户若嫌首音慢可调 800、想更稳可调 3000，配置即可，不改代码）。

### 下一批（等用户重启复验）
- 用户重启后验：句间空隙是否消失（重点长回复 2–3 句）。
- 遗留（已知物理下限）：4+ 句且 GSV 持续慢于段音频时长时仍可能偶发等待；下一轮可选：动态预取/`split_max_chars` 调整。

---

## D-003 · 2026-11-17 20:36 · 【验收通过】D-006k hybrid 播放模式（首音 −41%）；真机 GSV 并发数据入档

### 首脑复核（观察 @20:34）
- 我复跑：`tests/test_voice_gsv_s3b.py` **63 条 ALL PASS**（56 + 7 hybrid；D-006i 的 all_ready 用例显式 pin、验收未放宽）；brain 回归 PASS。
- 代码核过：`service_speak.py` 内部 `_resolve_playback_mode`（默认 hybrid；all_ready/sequential 保留）；`player.py` 新增 `start_stream/_LiveStream`（边播边续、采样级无缝、abort 复用），**单段 play()/play_sequence/30Hz 口型未改**；`integrate.py` 未动（与 S6b 的 task-9 无写冲突，做得对）。
- **真机 GSV 9880 实测数据认可**：
  - 单请求 p50 **2672ms**（2672/2756/2327）；2 路并发 p50 **5159ms**（6102/3734、5159/5159，无报错）→ **服务端串行推理，并发只会让单请求变慢**；
  - 真实 2 句端到端：**hybrid 首音 4330ms vs all_ready 7285ms（−41%）**。
- **裁决**：`voice.batch_concurrency` **固定默认 1**（首脑此前已按保守写在 `shared/config.py` DEFAULTS，方向一致）；「翻译并行/合成串行分离限流」列为**可选下一轮优化**，不在本轮扩。
- **hybrid 唯一空白**（接受）：某段就绪晚于前段播完时会有句间等待（日志 `hybrid 等待下一段 X ms（合成长尾）`），这是后端长尾的物理下限，不是 bug。

### 首脑落地
1. `shared/config.py` DEFAULTS 已含：`voice.continuous_playback=true`、`voice.playback_mode="hybrid"`、`voice.batch_concurrency=1`（本轮此前已写；本轮复核确认）。
2. `resources/tts/spec/voice-flow.md` 已同步 hybrid 时序（首段就绪即开播、后续追加、长尾等待）。

### 下一批（等用户点头）
- 用户真机听感验收（首音是否更快、句间是否可接受）。
- 可选优化（下一轮，需用户点头）：① 翻译/合成分离限流 ② 首句优先调度 ③ 首句更短（调 `split_max_chars`）压首音。

---

## D-002 · 2026-11-17 20:10 · 【验收通过】D-006i 并行预合成 + 全就绪后无缝连播；配置默认值由首脑落地

### 首脑复核（观察 @20:09）
- 我复跑：`tests/test_voice_gsv_s3b.py` **56 条 ALL PASS**（原 48 + 新 8）；selfcheck/brain 回归通过。
- 代码核过：
  - `host/voice/service_speak.py::speak_batch(requests)->int`：每句复用 policy→translate→normalize→synth，`asyncio.Semaphore` 限并发；**全部就绪后一次 `player.play_sequence` 连播**；中句失败只跳过；全失败只出文字（不抛）。
  - `host/voice/player.py::play_sequence` + `SequenceItem`：多段 wav 拼一条采样流/一次开流，口型按段切 viseme，`at`/`seq` 跨句连续（自证：跨句 max Δat 42.7ms ≈ 33ms 帧节拍，无空档）；单段 `play()` 语义与 30Hz 时钟未改。
  - `host/integrate.py::_speak_reply`：按 `voice.continuous_playback` 分流（False 真回退逐句）。
- 自证数字认可：预合成就绪 1117ms → 首音 1118ms（串行估算 1644ms，省 528ms）；中句失败实播 2 段顺序保持；abort 2ms 返回 + End.interrupted=True；开关 False → `play()×2`、合成/播放交替。

### 首脑裁决与落地
1. **配置默认值已由首脑写进 `shared/config.py` DEFAULTS**：
   - `voice.continuous_playback = True`；
   - `voice.batch_concurrency = **1**`（**保守默认**：真机 GSV api_v2 单模型推理，2 路并发未验证；先串行预合成，仍"全就绪再连播"，只是首音等待=各句合成之和。真机验过 2 路稳定后再改 2）。
2. **句间不加静音垫**：按你的处置保持采样级无缝（用户要的是"无隔断"）；若用户嫌"太赶"另开决策。
3. **真实 GSV 并发风险**：本轮未验（遵守不碰 9880）。用户真机若报「合成失败/串音/怪声」，先让其看 `logs/run-*.log` 的 `[speak]`/`[translate]` 行，必要时把 `voice.batch_concurrency` 保持 1 已规避。

### 下一批（等用户点头）
- 用户真机听感验收（句间是否还有"等合成"的空档）。
- 可选：句间 50–100ms 呼吸垫（默认 0，需用户裁决）；并发 2 的真机验证后再调默认。


### 首脑复核（观察 @19:45–19:55）
- 我复跑：`tests/test_voice_gsv_s3b.py` **48 条 ALL PASS**（原 45 + 新 3 组）；`tests/test_brain_s4.py` **ALL PASS**。
- 代码核过：
  - `host/voice/translate.py`：提示词已从「主动加口癖」改为**忠实翻译**（禁加结巴/填充词/多余省略号/句尾かも/凭空惊呼；原文有停顿/不确定语气才译出）；文件头注明已获首脑批准与误伤点。
  - `host/voice/tts_text.py`：`ENABLED=False → True`，规则齐全（句首填充词逐轮剥离 / 省略号每句≤1 / 重复假名收敛 / 句尾かも≤1 不删光 / 空结果兜底原文）；只作用于喂 TTS 文本，不改聊天文字。
  - `host/brain/postprocess.py`：新增 `_FILLER_ELLIPSIS_RE` 治「。那个……」独立句；旧规则保留；「诶/欸」仍不算填充词（用户 C 单轨授权）。
  - 契约/接线零改动（`shared/**`、`service_speak.py` 未动）。
- **量化（S7 协议：固定 6 句 × 4 指标 × 3 轮，真模型 36 次调用 ≤40）** ✅：
  | 版本 | 平均字数 | 省略号率 | 结巴率 | 句尾かも |
  |---|---|---|---|---|
  | 旧 prompt | 27.1 | 100% | 83% | 15 |
  | 新 prompt | 18.3 | 17% | 17% | **0** |
  | 新 prompt + 归一化 | 17.6 | **0%** | **0%** | **0** |
- **spec 同步**：`resources/tts/spec/voice-flow.md` §① 已由首脑改成与代码一致（防以后"按旧 spec 恢复"把口癖指令加回来）。

### 裁决与遗留（首脑）
1. **「わ、わかった」式结巴（假名+顿号+同音）**：新 prompt 已不产生；**本轮不加规则**（避免过度删改）。若真机仍听到，再开 task 加 `([ぁ-ん])、(?=\1)`。
2. **かも 上限 = 1/句、不删光**：保留她的辨识度。用户若仍嫌多，属"改辨识度"，需要用户裁决。
3. 「还是不是她」的最终判断留给用户**人耳**（本轮只给确定性+量化证据，不替用户盖戳）。
4. `voice.translate_max_tokens` 仍不在 `shared/config.py` DEFAULTS（代码缺省 800）——记为 shared 债，下一轮处理。
5. 用户真机复听待办：重启 `run.cmd` 后听 3–5 句；若仍有口癖，先看 `logs/run-*.log` 的 `[translate]` 行确认新提示词已生效（旧实例不会热更新 prompt）。

### 下一批（等用户点头，不提前开工）
- 可选：「わ、わかった」规则；用户若嫌かも多 → 改上限（需用户裁决）。
- 真机人工验收：爆音/重叠/音色（S7 量化管不了听感）。
