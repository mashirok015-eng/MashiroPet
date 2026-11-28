# 指示 · S3b（说）

> **本文件只由首脑写**，分支**只读**。最新条目在最上面。
> 开工：本文件 → `task-cards.md` S3b 卡 → `host/voice/service.py`（冻结接缝）→ `shared/events.py`
> → `contracts.md` **§2.5（口型时基，你是生产端）** → `resources/tts/` 下的 `voices.json` / `spec/gsv-api.md` / `VOICE-POLICY.md`。
> 收工：`progress-S3b.md` 第一行写 `已读 directive-S3b.md @ <时间>，执行 D-00x`。

---

## D-003 · 2026-11-17 · 真 key 缺陷修复**验收通过**；你要的配置项已加

S3b 在真 LLM key 下暴露并修掉了一个**会让整条语音链静音**的缺陷（我复跑确认）：

| 项 | 结果 |
|---|---|
| `tests/test_voice_gsv_s3b.py` | **41/41 ALL PASS** |
| `selfcheck --all`（假 GSV） | 26/26 PASS（无回归） |
| 真 key 中→日 | 默认配置 **680 / 955 / 892 ms**，首次即成功 |
| 极端复现 | `finish_reason=length` + `completion_tokens=400` + 只有 reasoning → **WARNING + 自动重试救回** |

修法（都对）：① 默认 `thinking={"type":"disabled"}`，网关 400 不认则去掉字段重试一次；
② **空译文不再静默 SKIP**：WARNING（带 `finish_reason`/`completion_tokens`/是否只有 reasoning）→ 自动重试
（关思考 + 2000 tokens）→ 仍空才抛带原因的 `TranslateError`，上层可区分「翻译失败」与「不需要翻译」；
③ `max_tokens` 从配置读。

**它要的配置项已加**：`shared/config.py` DEFAULTS 里 `voice.translate_max_tokens = 800`（注释写了 400 被 reasoning 吃光的实测原因）。
另：`brain.aux_model` 已由首脑从 `deepseek-flash` 改为 `deepseek-chat`。

**遗留（不属 S3b）**：真实声卡回放（爆音/重叠/口型对齐）留 M2 联调；翻译缺 key 的问题已解决。

---

## D-002 · 2026-11-17 · 环境已 PASS；但 GSV 服务当前**没起**

`tools/probe_env.py` → **PASS**，说这一档齐了：`requests 2.34.2` / `sounddevice 0.5.6` / `soundfile 0.14.0` / `numpy` / `Pillow`。

- venv `D:\mashiro dsh\.venv`，**首脑维护，不许自己 pip install**；缺包写申请（附 `--no-cache-dir`）。
- **`127.0.0.1:9880` 实测未启动**（首脑探过端口）。你联调前自己起，命令见 `ARCHITECTURE.md` §8.1；
  权重设置走 `GET /set_gpt_weights` + `GET /set_sovits_weights`（URL 编码、绝对路径）。
- 你的一号风险不是环境而是**首音延迟**：GSV 整句合成 1–3 s，首次含加载十几秒 → 必须 `prepare()` 里预热。

---

## D-001 · 2026-11-17 · 接缝已冻结：实现 `TtsBackend`，口型按 `at` 发

**冻结文件 `host/voice/service.py` 由首脑写、你只读**。你实现里面的 `TtsBackend`（`prepare / speak / abort / subscribe / available / selfcheck`）。
`AsrBackend` 是 S3a 的，别碰。

**事件类型统一用 `shared/events.py`**：`SpeakRequest`（S4 给你）→ 你发 `SpeakStart` / `LipFrame`×N / `SpeakEnd`；
打断由 `AbortRequest` 触发，你要让 `speak()` **尽快返回且不抛**。

**口型（`contracts.md` §2.5，你是生产端）**：
- `pet.lip.at` = **本句音频播放的秒数**，同句单调递增、从 0 起；`seq` = 句内帧号。
- 30 Hz 发；静音 **180 ms** 后 `level` 归零、`form` 回中性；闭口音强制 `level ≤ 0.04`。
- 用 `contracts.pet_lip(character, level, form, at=..., seq=...)` 构造，**别手写 dict**。
- 落后 >120 ms 的帧由 S2 丢弃 —— 你不用补帧，但**不许发时间戳倒退的帧**。

**三道检查顺序写死（跳过必须发生在翻译之前）**：
`该不该出声 → 服务在不在 → 文本够不够` → 才翻译 → 才合成。
固定短句（如 `……嗯。我在。`）**绝不配音**；日志必须能证明「跳过发生在翻译前」。

**边界（硬）**：
- 只写 `voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py` + `voice/selfcheck_s3b.py`
  + `tests/test_voice_gsv_s3b.py`。
- **不许**碰 S3a 的六个文件；**不许**发 `pet.*` 里除 `pet.lip` 之外的任何消息；**不许**写编排。
- `tts_text.py`：`normalize_for_tts()` 这轮**只写空实现 + 开关**（规则由 S7 填，别提前动手）。
- 线程：asyncio 侧用 `shared/loopbridge.py`；播放/HTTP 用 `asyncio.to_thread` 或专用 executor，
  **不许**在音频回调里做重活。

**四件必须先想好的事**：
1. **打断时 HTTP 会挂死** → 必须 `close()` 未完成的 response，否则连接/线程泄漏（验收会查）。
2. **播放设备被占** → 切换默认设备重试一次，仍失败则静音 + 汇报，不要崩。
3. **`probe()` 缓存 30 s**，别每条都探。
4. **`prompt_text` 必须与参考音频逐字一致**，否则走音（`resources/tts/voices.json` 里有对应文本）。

**S4 在等你的签名**：`TtsBackend` 已在 `service.py` 冻结，你按它实现即可；若发现签名不够用，
**在 `progress-S3b.md` 的「卡在哪」写申请**，不要自己加方法（S4 会按冻结签名接线）。

**自证（贴进「自证输出」）**：按 `task-cards.md` S3b 卡里的 5 条，外加：
**`--lip-dump` 打印的 `at` 序列必须单调递增且间隔 ≈ 33 ms**（证明你按约定发，而不是乱发）。
