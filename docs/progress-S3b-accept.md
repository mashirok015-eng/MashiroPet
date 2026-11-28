# S3b 说 + S7 语音卫生 · 验收专线交付（2026-11-28）

> 会话：teammate `verifier`（task-9）｜工作目录 `D:\mashiro dsh\app`
> HEAD `f837be8`（task-9 期间）；语音链路 `host/voice/**`、`host/brain/postprocess.py`、`host/voice/translate.py`
> **工作树无未提交改动**（= 本轮测的就是当前 HEAD 现值，不是并行分支中间态）。
> 运行实例：**未重启**（用户 host/pet PID 2220/26032 全程存活）；**TTS 9880 未重启**（实测期间一直在跑）。
> 边界：只新增 `docs/acceptance-voice.md`、`docs/progress-S3b-accept.md`、`tests/test_voice_accept_s3b.py`
> （+ 运行时探针 `_data/voice-accept/tts_probe.py`，`_data/` 已 gitignore，不入库）；
> **不改** `host/**`、`shared/**`、`pet/**`；不做 git commit。

## 1. 做了什么（对照 task-9 五项）

1. **回归**：串行跑 `test_voice_gsv_s3b`（68）/`test_tts_recovery`（9）/`test_bubble_sync`（8），
   输出重定向到 `_data/logs/accept-voice/`，终端只留摘要 —— **全 3 套 ALL PASS、0 失败、0 环境债**。
2. **TTS 实测**：先只读确认安全探针（`GsvClient.probe(deep=False)` = `GET /` 活探针 + 本地权重/参考音频存在性；
   不碰 `/control`/`/set_*_weights`），再对 9880 做 **2 句短文本真实合成**计时（首包/总时长/采样率），
   不压测、不重启服务。
3. **S7 只读核查**：确认「朗读轨 `normalize_for_tts` 收敛 / 文本轨保人设 / 翻译层忠实翻译」三件事**当前仍成立**
   （代码 + 测试证据），**不改**任何产品文件。
4. **`docs/acceptance-voice.md`**：用户真机听感 12 项清单（逐句/句间空隙/口型/气泡≈语音/打断/常听暂停/静音/
   连续播放/语音卫生/降级），每项含操作、判定标准、失败 grep 关键字、复跑命令。
5. **本文件**：回归数据 / TTS 实测 / S7 结论 / 已知限制。

## 2. 回归数据（串行，2026-11-28）

| 套件 | 结果 | 条数 | 耗时 | exit | 日志 |
|---|---|---|---|---|---|
| `tests/test_voice_gsv_s3b.py` | **ALL PASS** | 68 | 39.7s | 0 | `_data/logs/accept-voice/test_voice_gsv_s3b.py.log` |
| `tests/test_tts_recovery.py` | **ALL PASS** | 9 | 6.2s | 0 | `_data/logs/accept-voice/test_tts_recovery.py.log` |
| `tests/test_bubble_sync.py` | **ALL PASS** | 8 | 6.1s | 0 | `_data/logs/accept-voice/test_bubble_sync.py.log` |
| `tests/test_voice_accept_s3b.py`（**本轮新增**只读） | **ALL PASS** | 36 | 0.1s | 0 | `_data/logs/accept-voice/test_voice_accept_s3b.log` |
| 失败分类 | **真回归 0 / 环境债 0 / 中间态 0** | — | 合计 ~52s | — | 工作树语音链路干净 |

68 项里与本分支直接相关的覆盖（原样摘）：hybrid 预取/追加/打断（`test_hybrid_*` 8 条）、
batch 连续播放（`test_batch_*` 6 条）、GSV 客户端 20 参数/探针/打断（`test_gsv_*` 7 条）、
播放器时基/静音/降级（`test_player_*` 5 条）、集成默认 hybrid（`test_integrate_uses_hybrid_by_default`）、
S7 朗读归一化三组（`test_tts_text_switch_and_leading_fillers` / `_ellipsis_and_stutter` / `_kamo_cap_and_fallback`）。

新增 `tests/test_voice_accept_s3b.py`（36 条只读断言，不联网/不出声/不碰 9880/DB/config）：
- A 朗读轨规则 18 条：ENABLED=True、填充词剥离、正文「あの子/あの日」不误伤、省略号每句≤1、
  结巴收敛（`じゅ…じゅ`/`じゅじゅ`）、かも≤1 不删光、`かもしれない` 不算口癖、空结果兜底原文、幂等；
- B 单轨隔离 7 条：全仓 `normalize_for_tts` **唯一调用点 = `host/voice/service_speak.py`**；
  `host/brain/**`、`host/ui/**`、`pet/**` 零引用；speak 管线顺序 ①检查→②翻译→③归一化→④合成→⑤播放；
- C 文本轨人设 6 条：句首「那个……」独立句去掉、句中「。那个，」去掉、「诶/欸」保留、省略号不被删光、
  `_FILLER_ELLIPSIS_RE` 防回退；
- D 翻译层 5 条：`TRANSLATE_PROMPT` 含「忠实翻译/不得添加结巴/不得添加句尾かも」，旧「用真白的口吻」已移除。

## 3. TTS 实测（9880 真实合成，2 句，非压测）

安全探针确认：`host/voice/gsv.py::GsvClient.probe(deep=False)` 只做 `GET /`（404 也算服务在）+ 本地文件检查；
真合成走 `POST /tts`（与产品同一 payload / `voices.json` 同一音色 `mashiro` / `text_lang=ja`）。
**没有**调用 `/control?command=restart`、`/set_gpt_weights`、`/set_sovits_weights`；没重启服务。

实测原文（`_data/logs/accept-voice/tts_probe.log`，结果 JSON `_data/voice-accept/tts_probe_result.json`）：

| 指标 | 句 A | 句 B |
|---|---|---|
| 文本（朗读轨归一化后） | `おはよう。今日もいい天気だね。`（未变） | `浅倉さん、こんばんは。`（未变） |
| 方式 | 原生 `POST /tts`（streaming 计时） | `GsvClient.tts()`（真实客户端路径） |
| HTTP/类型 | 200 `audio/wav` | wav bytes |
| 字节数 | 162,604 B | 126,764 B |
| **首包** | **3267.1 ms** | n/a（非流式） |
| **总时长** | **3283.5 ms** | **2709.6 ms**（client 记录 2703.0 ms） |
| **采样率/格式** | **32000 Hz / 单声道 / 16bit** | **32000 Hz / 单声道 / 16bit** |
| 音频时长 | 2540.0 ms | 1980.0 ms |
| 活探针 `GET /` | kind=ok，5.6 ms | — |

读法与结论：
- `voices.json` 的 `streaming_mode=false`（`resources/tts/spec/gsv-api.md` 明确「短句不需要流式」）→
  **首包 ≈ 总时长（3267 vs 3284，差 16ms）**，服务端整段合成完才返回；不存在音频流式首包。
  真机「首音」= 首段合成 2.7–3.3s + 播放器启动（另加 LLM 生成 + 翻译时间，不在 TTS 侧）。
- 单句合成 2.7–3.3s 与历史真机单请求 p50 **2672ms**（S7 D-003 记录）同量级，**未退化**。
- 采样率 32k / mono / 16bit 与产品播放器预期一致；2 句合计约 6s、2 次 POST，未压测。
- 注：spec `parallel_infer=false`「短句 0.85–0.95s」是**纯推理**口径；本机实测含 HTTP+服务端排队/加载，
  以 p50 2672ms 为准（本次 2.5–2.7s 同量级）。

## 4. S7 语音卫生只读核查结论：**当前仍成立**

| 检查项 | 证据（代码/测试） | 结论 |
|---|---|---|
| 朗读轨收敛开关 | `host/voice/tts_text.py:34 ENABLED=True`；规则 5 组（填充词/省略号/结巴/かも/兜底）在 `_apply_rules()`；新测试 A 组 18 条 + 68 套件 3 条 `test_tts_text_*` 全 PASS | ✅ 成立 |
| 只收敛朗读轨（单轨隔离） | 全仓唯一调用点 `service_speak.py:416` `_normalize_step()`；`host/brain/**`、`host/ui/**`、`pet/**` 零引用（新测试静态断言 3 条） | ✅ 聊天文字/气泡/DB 不经过朗读归一化 |
| 管线位置正确 | `service_speak.speak()`：① policy → ② translate → **③ normalize** → ④ synth → ⑤ play（新测试按源码位置校验） | ✅ 在合成前、翻译后 |
| 文本轨保人设（C 单轨温和收敛） | `host/brain/postprocess.py:_FILLER_ELLIPSIS_RE`（D-006g 加）；实测 `clean_reply("那个……我今天有点累。")` → `"我今天有点累。"`；`"诶/欸"` 保留；省略号保留 | ✅ 只删「那个…/呃…」类填充，不删语气/停顿 |
| 翻译层忠实（主修复） | `translate.TRANSLATE_PROMPT` 现含「忠实翻译 / 不得添加结巴 / 不得添加句尾…かも / 原文有停顿才用省略号」；旧「用真白的口吻：结巴『あ、あの…』…」已移除（新测试 D 组 5 条断言） | ✅ 翻译层不再主动制造口癖 |
| 量化效果（历史，本轮未重跑） | task-6 原样数据（真模型 36 次调用）：旧 prompt 省略号率 100%/结巴 83%/句尾かも 15 条 → 新 prompt 17%/17%/0 → 再叠加朗读归一化 **0%/0%/0**；平均字数 27.1→17.6 | ✅ 证据在 `docs/progress-S3b.md`（task-6 §自证①）；本轮 prompt/规则未变，未重复烧 36 次 LLM 调用 |

## 5. 已知限制（真机验收时不算失败，别误判）

1. **hybrid 长尾偶发空隙**：某段合成就绪晚于前段播完时会出现等待（日志 `[speak] hybrid 等待下一段 X ms（合成长尾）`），
   这是 GSV 单句 2.5–4.1s > 段音频时长的物理下限；D-006o 已把常见 2–3 句场景压到 0 空隙，4+ 句仍可能偶发。
2. **首音 2.7–3.3s（纯 TTS 段）**：`streaming_mode=false`，无流式音频；用户体验上的「说完到出声」还要加 LLM+翻译。
   可调 `voice.hybrid_prefetch_timeout_ms`（800 更快 / 3000 更稳），不改代码。
3. **连续播放串行合成**：`voice.batch_concurrency=1`（服务端串行推理，并发只会让单请求更慢，D-003 实测）；
   多句长回复首音 = 预取 2 段或 1500ms 超时。
4. **「わ、わかった」式结巴规则未加**：task-6 按边界未扩 `([ぁ-ん])、(?=\1)`；新 prompt 已不产生，
   真机若仍听到再开 task 加（确定性规则，零误伤）。
5. **归一化是上限收敛不是删光**：每句最多 1 个省略号 / 1 个句尾かも（保留辨识度）；`雪かも` 被删后可能留下
   「雪、どうしよう」这类轻微不自然（规则语义，已知）。
6. **文本轨 C 单轨的已知误伤**：句首「那个孩子…」的「那个」会被当填充词删掉（实测
   `clean_reply("那个孩子今天没来。")` → `"孩子今天没来。"`）——用户 01:46 已授权 C 单轨，属已知取舍，不是本轮回归。
7. **`voice.translate_max_tokens` 仍不在 `shared/config.py` DEFAULTS**（shared 债，代码缺省 800）；本轮不改 shared。
8. 静音路径（`voice.mute`/`BANDORIPET_NO_AUDIO`）走 null sink：**不出声但口型照发**（`[player] 静音开关命中`），
   真机验收「静音」时别把「嘴还会动」当 bug。

## 6. 下一步

1. **用户真机听感验收**：按 `docs/acceptance-voice.md` §3 的 12 项做（重点 ②句间空隙 / ⑤气泡≈语音 / ⑦打断），
   失败贴「项目+时间点+日志原文行」。人耳判「还是不是她」。
2. **Lead 分支全部 commit 后**：用 `tools/run_all_tests.py` 做最终全量复跑（本分支已交付 `test_voice_accept_s3b.py`
   会自动被全量 runner 发现）。
3. 若真机仍听到结巴/かも：先看 `[translate] zh=… → ja=…` 行确认新提示词已生效（旧实例不热更新），
   再决定是否加 `わ、わかった` 规则 / 收紧かも上限（需用户裁决）。

## 7. 本分支交付物

| 文件 | 类型 | 说明 |
|---|---|---|
| `docs/acceptance-voice.md` | 新增文档 | 真机听感 12 项清单 + 自动实测表 + 失败 grep + 复跑命令 |
| `docs/progress-S3b-accept.md` | 新增文档 | 本文件（回归/TTS/S7/限制/下一步） |
| `tests/test_voice_accept_s3b.py` | 新增只读测试 | S7 朗读轨规则 + 单轨隔离 + 管线顺序 + 文本轨人设 + 翻译忠实（36 条 ALL PASS） |
| `_data/voice-accept/tts_probe.py` | 运行时探针（**不入库**） | 2 句真实合成计时；日志/结果在 `_data/logs/accept-voice/`、`_data/voice-accept/tts_probe_result.json` |
