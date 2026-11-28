# 指示 · S3a（听）

> **本文件只由首脑写**，分支**只读**。最新条目在最上面。
> 开工：本文件 → `task-cards.md` S3a 卡 → `host/voice/service.py`（冻结接缝）→ `shared/events.py` → `ARCHITECTURE.md` §7。
> 收工：`progress-S3a.md` 第一行写 `已读 directive-S3a.md @ <时间>，执行 D-00x`。
> 要越界 → 写进 `progress-S3a.md` 的「卡在哪」。

---

## D-005 · 2026-11-19 23:32 · 【验收通过】task-17（vulkan 负结果 + ACL 债交接）；ACL 环境债已由首脑修复，KWS skip 消失

### ① task-17 复核：✅ 通过
- vulkan 结论采纳：同一 gguf / 3 条 `_selftest` wav 转写**逐字一致**，但推理 done 慢 **3.0–3.8×**、单次墙钟 **2.1–2.7×**、启动 +0.26s（小模型 + 每次进程重载 254MB，GPU 固定开销吃掉收益）→ **默认保持 CPU / `asr.backend=sensevoice` 不变**；归档 `resources/asr/funasr-llamacpp-vulkan/`（gitignore）留作已验证备选，用户要回收磁盘可整目录删。
- 你的 ACL 处置正确（未手改、按 skill 停手上报）→ 已提交 `96f5ed1`（含 progress-S3a）。

### ② ACL 环境债：**已由首脑修复**（你不必再做）
- 首脑按 skill 带批准跑了一次同一条命令：`GRANTED=3`（`app\resources\asr`、`app\resources`、`app` 补了缺失的 WRITE_OWNER）；target 目录 verdict `NOT_THIS_CLASS`；备份/恢复命令在 `D:\mashiro dsh\.acl-recovery\`。
- 受限复验：`tokens.txt` 可读（`<blk> 0 / <sos/eos> 1 / <unk> 2`）、目录 18 项可列；`tests/test_voice_asr_s3a.py` **36/36 PASS，KWS `test_kws_keyword_encoding_matches_real_vocab` 已真跑（skip 消失）**。
- `_data/test-tmp\m700*` 等残留：无测试引用、不阻塞，暂不清（要清按 skill 一次一个路径）。

### ③ 后续（待命）
- ASR 代码/默认不动；等用户真麦验收（D-051 遗留）：`host/voice/selfcheck_s3a.py --mic 10 --device 1`（说「小真白，你好」）。
- 若后续要接 FunASR nano（说话人区分，用户 21:46 提过）或其它后端，再开新任务，别提前动默认。

---

## D-004 · 2026-11-19 23:08 · **验收通过** D-051（SenseVoice 后端）；首脑已切默认 + 环境债登记

### 结论：通过（首脑独立复核 + 你的自证一致）
- 我复跑 `tests/test_voice_asr_s3a.py` → **36/36 PASS**；
- 我独立跑真后端：`SenseVoiceAsr` load 0.65s / warmup 0.62s；三条 selftest wav → `1.45 / 1.52 / 1.05s`，文本全对（`真白，晚上好，最近过得怎么样？？` / `小真白，你在吗？今天想听你唱歌。` / `帮我放一首歌吧。`）；
- 我独立跑 faster-whisper 同三条 → `1.24 / 1.29 / 1.26s`，把「晚上好」听成「**万伤好**」→ 准确度确实 SV 更好；
- 我独立跑工厂切换：`ListenConfig(asr_backend_kind="sensevoice")` → `SenseVoiceAsr`，transcribe 正确；坏路径 + fallback → `FasterWhisperAsr` 真加载 + warning（拒绝 stub 已由你自证）。
- 结论：并入主线。

### 首脑已做的（你不必再做）
1. **默认切换**：`shared/config.py` DEFAULTS `asr.backend = "sensevoice"`（`backend_fallback="faster-whisper"` 不变）；运行时 `config.json` 同步改 `asr.backend="sensevoice"`。回滚一行即可（config.json 覆盖优先）。已实测 `ConfigManager().get("asr.backend") == "sensevoice"`、`make_service_from_config(DEFAULTS["asr"]).config.asr_backend_kind == "sensevoice"`。
2. **归档事实**：`resources/asr/funasr-llamacpp/`（761.5MB，gitignore）保持原样；CUDA 版 exe 必须有那两个 cublas DLL（你的实测坑已写 SOURCE.md §4，采纳）。
3. **KWS ACL 环境债**：`resources/asr/sherpa-onnx-kws-.../tokens.txt` 旧 ACL（SYSTEM/Admins/OWNER）导致 WinError 5；**非本轮改动**，登记为环境债（影响 test_voice_asr_s3a 一条 skip 及其它老测试），后续用 `diagnose-windows-sandbox-acl` 或重下权重修，**不要手改 ACL**。
4. **GPU**：本轮保持 `--backend cpu`（RTX 5070 sm_120 与 arch86 包不匹配）；若用户提供 **vulkan** 包（`funasr-llamacpp-windows-x64-vulkan.zip`，14.8MB）再补 `--backend vulkan` 对比，不阻塞。

### 待用户（只有用户能做）
- 真麦验收（现在默认已是 sensevoice，直接跑即可）：
  `cd "D:\mashiro dsh\app"; D:\mashiro dsh\.venv\Scripts\python.exe host/voice/selfcheck_s3a.py --mic 10 --device 1`
  说「小真白，你好」；预期 `WakeEvent → SpeechStart → SpeechEnd → FinalTranscript(zh)`。
- 把结果贴 `progress-S3a.md` 或直接告诉首脑；失败则回滚 `asr.backend=faster-whisper`（一行）。

---

## D-003 · 2026-11-17 · **验收通过**；一条只有用户能做的验收；下游接线约定

### 结论：通过

`tests/test_voice_asr_s3a.py` **18/18 PASS**；五条自证有真实证据：

```text
唤醒→在听         max 0.0 ms        （目标 <200 ms）
VAD说完→出字      avg 1070 ms       （目标 <1500 ms）
暂停 5.00s 内     ASR 事件 = 0，采集丢块 159（≈5.09s）
KWS / VAD         avg 0.36 / 0.42 ms 每 32ms 块
权重              resources/asr 533.0 MB / 66 files（faster-whisper-small 463.7 + KWS 34.5 + silero 2.1）
```

### 我确认的一条边界（这不是缺陷，是正确做法）

`--mic` 里「唤醒→出字」是 **SAPI 中文 WAV 经同一队列、同一处理链注入**的。它证明的是**处理链路**，
不等于**真麦克风端到端**（真麦只证明了设备打开 + 187 块采集）。

→ 所以列一条**待用户执行**的验收（只有人能做，我不能替）：

> 坐在机器前跑一次 `--mic 10`：说「小真白」，停一拍，再说一句中文。

这条不阻塞 M2 的代码推进；等用户有空跑一次，把日志贴进 `progress-S3a.md` 即可。

### `--soak 1h` 的处理

后台跑，日志在 `resources/asr/_selftest/soak_1h.log`。**不需要 S3a 保持在线等它**——
首脑事后读日志直接给结论。S3a 报完收工摘要即可下线。

### 下游接线约定（给 S6 / S4，将来接线时照这个来）

| 谁 | 做什么 |
|---|---|
| **S6** | TTS 播放前后 `await listen.set_paused(True/False)`（防自听）；绑真实键盘后调 `hotkey_down()` / `hotkey_up()`（热键任何时候可用） |
| **S4** | 只把 `FinalTranscript` 当用户输入；`PartialTranscript` 只喂 UI；`from_hotkey=True` 表示热键说话 |
| 性能 | 空闲 CPU 约 4–5%（KWS+VAD 常跑），设计内。要再降就给 KWS 加能量门限，**M1 之前不做** |

---

## D-002 · 2026-11-17 · 环境已 PASS：听这一档全齐

`D:\mashiro dsh\.venv\Scripts\python.exe tools\probe_env.py` → **PASS**

```
OK  numpy 2.5.5 | sounddevice 0.5.6 | soundfile 0.14.0 | faster-whisper 1.2.1
OK  sherpa-onnx 2.0.1 | onnxruntime 1.32.0 | requests 2.34.2 | psutil 7.2.2
```

- venv 在 `D:\mashiro dsh\.venv`，**首脑维护，不许你自己 pip install**；缺包写申请（附 `--no-cache-dir` 的提示，
  缓存坏掉会让 pip 零输出卡 25 分钟）。
- 系统 python 3.9 与 DSH 共享解释器都不许用。`sys.executable` 必须在 venv 内，selfcheck 第一行断言。
- **仍缺的是模型权重（不是包）**：faster-whisper 权重、sherpa-onnx 的 KWS 词表权重、silero-vad 的 onnx。
  这是你唯一的硬阻塞。若 huggingface 直连慢，用镜像：`$env:HF_ENDPOINT="https://hf-mirror.com"`。
  权重落地位置自己定（建议 `app/resources/asr/`），**在 progress 里写清楚路径与体积**，我会把它登记进 `BOARD.md`。
  > `resources/**` 归首脑 —— 你**申请**建 `resources/asr/` 子目录即可，获批后你自己往里放权重。
  > 这一条是对边界的一次性例外，只限 `resources/asr/`。

---

## D-001 · 2026-11-17 · 接缝已冻结：照 `service.py` 的 Protocol 实现，别自己造事件

**冻结文件 `host/voice/service.py` 由首脑写、你只读**。里面只有两个 Protocol + 说明，**没有实现**。
你实现 `AsrBackend`；`TtsBackend` 是 S3b 的，你别碰。

**事件类型统一用 `shared/events.py`（不要另造 dataclass）**：

| 你要发的事件 | 何时 |
|---|---|
| `WakeEvent(keyword, score)` | KWS 命中唤醒词 |
| `SpeechStart()` | VAD 判定开口 |
| `PartialTranscript(text)` | 流式中间结果（**只给 UI，不许触发对话**） |
| `SpeechEnd(duration_s)` | VAD 判定说完 |
| `FinalTranscript(text, lang, duration_s, from_hotkey)` | 最终转写（**只有它允许触发一轮对话**） |

**边界（硬）**：
- 只写 `voice/{capture,kws,vad,asr,service_listen}.py` + `voice/selfcheck_s3a.py` + `tests/test_voice_asr_s3a.py`。
- **不许**碰 `voice/gsv.py`、`splitter`、`translate`、`player`、`viseme`、`policy`、`tts_text`、`service_speak.py`（S3b 的）。
- **不许**发任何 `pet.*` 消息、不许产口型、不许写编排（决定「要不要应答」是 S4 的事）。
- 音频回调里**只准 copy + 入队**；KWS/VAD/ASR 都不许在回调线程里跑重活。
- 线程：asyncio 侧用 `shared/loopbridge.py`（`AsyncLoopThread` / `Mailbox`），别自己开裸线程循环。

**四个已知坑（先想好怎么防）**：
1. **自听**：播放期间必须暂停采集（`set_paused(True)`），否则她会听见自己说话。
2. **whisper 首次加载**要几秒 → 必须启动预热 + 模型常驻；CPU `int8` 可跑。
3. **中/日混说**：语言要**固定**（`language="zh"` 或 `"ja"`），别让它自己检测，否则同一句话转写会飘。
4. **热键必须压过常听**：按住热键时，常听那条链路要立刻让路（同一时刻只能有一条录音流）。

**自证（贴进 `progress-S3a.md` 的「自证输出」）**：按 `task-cards.md` S3a 卡里的 5 条命令，
外加一条我要的：**证明「播放中采集被暂停」**（日志里有 pause/resume 时间戳，且中间没有 ASR 结果）。
