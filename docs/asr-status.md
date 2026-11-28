# ASR（听）现状 + 真麦测试指南

> 文档用途：用户 2026-11-23 开始测 ASR，本文是**照着做就能测**的现状说明 + 测试矩阵 + 后端对比协议。
> 依据：当前工作区代码（`git d636ee3`）+ `shared/config.py` DEFAULTS + 当前 `config.json`（11:10 由 Lead 改 `wake_word_enabled=false`）+ 本机 11:09–11:15 实测。
> 全部命令在 `D:\mashiro dsh\app` 下执行，Python 只用 `D:\mashiro dsh\.venv\Scripts\python.exe`。

## 一句话现状

后端 **SenseVoice（本地 llama.cpp/GGUF，CPU）** 已验收但**真麦克风端到端从未测过**（唯一遗留人肉项）；当前 config 已临时关唤醒词 → **说话经 VAD 切段后直接转写、无需唤醒**。今天建议按 §4 跑：三档后端对比（A CPU / B Vulkan / C faster-whisper）+ 7 项真麦清单。

## 1. 链路与文件职责

```
麦克风 ─► capture.py ─► service_listen.py（pipeline 线程：热键 / KWS / VAD / ASR 调度 / 状态机）
        （回调只 copy+入队）        └─► shared/events.py 五事件 ─► host/integrate.py 接线
                                                                   FinalTranscript → _post_input("voice") → 回合（brain→气泡/动作→TTS）
```

| 文件（`host/voice/`） | 职责（按代码） |
|---|---|
| `capture.py` | 16 kHz / 单声道 / float32 采集；sounddevice 回调只 copy+入队，pipeline 消费；支持 WAV 注入源（自证/单测走同一链路）；TTS 播放期 `set_paused` 在源头丢块。 |
| `kws.py` | 唤醒词（sherpa-onnx zipformer，拼音 token）；默认权重目录 `resources/asr/sherpa-onnx-kws-.../`（2026-11-24 ACL 已修复，见 §5）。 |
| `vad.py` | silero-vad（onnxruntime）+ 切段器：min_speech 250ms / min_silence 600ms / pad 200ms / 单句最长 20s。 |
| `asr.py` | ASR 抽象（`AsrBackend` Protocol 在 `service.py`）+ faster-whisper 实现 + `StubAsr`（仅自证/单测）。 |
| `asr_sensevoice.py` | SenseVoice 后端：numpy PCM → 16k WAV → 起一次 `llama-funasr-sensevoice.exe` 子进程 → stdout 文本（默认 CPU；每次转写固定 ~0.6s 进程/模型加载，无流式 partial）。 |
| `service_listen.py` | 常听状态机 + 后端工厂/回退：`idle`（KWS 只在此时跑）→ `window`（唤醒后 8s，可续）→ VAD 说完 → ASR → `FinalTranscript`；`hotkey` 态独占录音（API 有、键盘未绑定）；`paused`（宿主 TTS 播放中）除热键外不产事件。 |
| `policy.py` / `service_speak.py` 等 S3b 文件 | **TTS 输出**链路（三道检查、翻译、合成、口型），与 ASR 输入无关，本文不展开。 |
| `host/integrate.py` | 接线：`_on_voice_event` 只投递队列；`WakeEvent`/`SpeechStart`/`SpeechEnd`/`PartialTranscript` 只记日志；**只有 `FinalTranscript` 触发回合**（`_post_input → _submit`）；TTS 前后 `listen.set_paused(True/False)` 防自听。文本输入/Esc/Ctrl+I 打断走 `host/ui/chat.py`。 |

## 2. 配置全表（默认 vs 当前 `config.json`，以及是否真正生效）

| `asr.*` | 代码默认 | 当前 config | 生效方式 / 说明 |
|---|---|---|---|
| `enabled` | true | true | **未接线**：是否启动 ASR 只由启动参数 `--voice` 决定。 |
| `always_listening` | true | true | **未接线**（历史遗留键，改它无效果）。 |
| `wake_word_enabled` | true | **false** | false = 不加载 KWS，VAD 切出任意语音段**直接转写**；true = 必须先命中唤醒词。 |
| `wake_words` | ["小真白","真白"] | 同默认 | 仅唤醒词开启时使用（当前不生效）。 |
| `conversation_window_s` | 8 | 8 | **只在 `wake_word_enabled=true` 时门控**：唤醒后 8s 内追问不用再唤醒、每段语音顺延。关唤醒词后它不再是门控条件（代码：`_on_vad_event` 用 `wake_word_enabled` 判断）。 |
| `hotkey` | Ctrl+Shift+Space | 同默认 | **未接线**：`hotkey_down/up()` 服务 API 已有，但键盘绑定在 S6 批次 C、尚未实现；按它不会有反应。 |
| `language` | zh | zh | 固定语言，绝不自动检测（日语/中文混说时也按中文转）。 |
| `backend` | sensevoice | sensevoice | 后端选择：faster-whisper / sensevoice / stub。 |
| `backend_fallback` | faster-whisper | faster-whisper | **仅在后端加载失败**时回退一次（会打 warning）；禁止回退成 stub。 |
| `whisper_model` | small | small | 映射到 `resources/asr/faster-whisper-<name>`；目录存在才生效。 |
| `whisper_device` | cpu | cpu | **未接线**（faster-whisper 固定 cpu）。 |
| `whisper_compute` | int8 | int8 | 映射到 faster-whisper `compute_type`。 |
| `sensevoice_dir` | `resources/asr/funasr-llamacpp` | 同默认 | exe + 模型目录；B 档改这里（见 §4.1）。 |
| `sensevoice_exe` | ""（= `<dir>/llama-funasr-sensevoice.exe`） | "" | 空串用默认 exe。 |
| `sensevoice_model` / `sensevoice_vad` | `sensevoice-small-q8.gguf` / `fsmn-vad.gguf` | 同默认 | 相对名 = 相对 `sensevoice_dir`；B 档用 `../funasr-llamacpp/...`。 |
| `sensevoice_backend` | cpu | cpu | 传给 exe 的 `--backend`（cpu|cuda|vulkan）；当前 CPU 包的 exe **不支持 vulkan**（见 §4.1 B）。 |
| `sensevoice_timeout_s` | 60 | 60 | 单次子进程超时。 |
| `vad_min_speech_ms` / `vad_min_silence_ms` | 250 / 600 | 同默认 | 判「开口」/「说完」的门限；调大更抗噪但更迟钝。 |
| `max_utterance_s` | 20 | 20 | 一句话最长 20s，到点强制切段。 |

**互相影响（必读）**：① `--voice` 是总开关，`asr.enabled` 不生效；② 关唤醒词后 `conversation_window_s` 不参与门控，且**任何 VAD 语音段都会触发一轮对话**（含电视/他人说话，见 §5 风险）；③ TTS 播放期间自动暂停常听（`voice.pause_while_speaking=true`）→ 防自听、但也**没有语音打断**；④ 产品用 **Windows 默认输入设备**（当前=设备 1「麦克风 (2- Star Y360)」），config 无麦克风选择键，`device` 未接线；若插了虚拟声卡/改默认设备会跟着变；⑤ `backend_fallback` 只兜「加载失败」，运行中出错不切换。

## 3. 已验证 / 未验证（老实清单）

**已验证（本机 11:09–11:15 实测 + 历史验收）**
- **A CPU 基线**：`local-sensevoice-gguf` load 0.67s + warmup 0.66s（合计 1.33s）；3 条 `_selftest/*.wav` 转写 **1.03–1.50s**，文本全对（`真白，晚上好，最近过得怎么样？？` / `小真白，你在吗？今天想听你唱歌。` / `帮我放一首歌吧。`）。
- **B Vulkan**：归档 exe（`resources/asr/funasr-llamacpp-vulkan/`）可跑：枚举 2 个 Vulkan 设备、选中 **Vulkan0=NVIDIA RTX 5070 Laptop**，转写文本与 CPU **逐字一致**；但 load+warmup 1.74s（冷启动首跑 4.36s）、单次转写 ~2.4s（11-19 系统对比：推理慢 3.0–3.8×、墙钟慢 2.1–2.7×）。
- **C faster-whisper**：`local-faster-whisper` load+warmup 4.75s、转写 1.12s、文本正确；坏路径 + `backend_fallback` 实测回退成功（2.91s 真加载 whisper，有 warning 日志）。
- **关唤醒词端到端（注入 WAV，非真麦）**：`SpeechStart(2.39s) → SpeechEnd(4.34s) → FinalTranscript(5.31s)`，**无 WakeEvent、KWS 0 块**；`speech_end→final = 969 ms`（与 D-051 的 938–1125ms 同量级）。
- **D-051 历史验收**：启动 1.23s vs whisper 4.76s；端到端说完→出字 938–1125ms vs 1063–1157ms（SV 略快）；真机直比 SV 准确度更好（whisper 把「晚上好」听成「万伤好」）。
- **2026-11-24 task-28 后基线**：`tests/test_voice_asr_s3a.py` = **36/36 PASS（KWS 真跑、skip=0）**、`selfcheck_s3a.py report` = **ALL PASS（0 FAILED）**（旧 35/36 与 2 FAILED 均因 KWS ACL，已修复） —— 两条都只与 **KWS 唤醒词权重 ACL 不可读**有关（§5），**ASR 后端本身全部通过**；11-19 ACL 修好后测试曾是 36/36（KWS skip 消失），今天新会话又不可读（复发）。

**未验证（测试重点）**
- **真麦克风整机端到端**（从未做过；本文 §4 就是补这条）；**10–30min 长稳**（SenseVoice 每句话起一个进程，长稳未测；历史 1h soak 是 faster-whisper 时代的旧链路）。
- 唤醒词命中率/误触发（ACL 已修复，可测；默认仍关 `wake_word_enabled=false`）；**语音打断/回声/自听**（语音打断不支持；防自听靠播放期暂停采集，真机未验）；多说话人/电视背景声；Vulkan 与桌宠渲染争 GPU；faster-whisper 长句表现。

## 4. 测试矩阵 + 后端对比协议

### 4.0 测前准备（一次性，先做）
1. **退出当前实例**：托盘图标右键 → 退出（当前 11:03 起的实例**没有开 ASR**：日志无 `S3a 已启动`）。`run.cmd` 有单实例守卫，旧实例不退会拒绝启动。
2. **启动必须带 `--voice`**（不带=纯聊天窗、无语音输入）。Lead 已加好 `run-voice.cmd`，**双击它即可**（等价于 `run.cmd --ui --spawn-pet --voice`）：
   ```cmd
   cd /d "D:\mashiro dsh\app"
   run-voice.cmd
   ```
3. **确认 ASR 已起 / 后端正确 / 唤醒词已关**（新开 PowerShell；日志是 UTF-8 无 BOM）：
   ```powershell
   cd "D:\mashiro dsh\app"
   $log = Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1
   Get-Content $log -Encoding utf8 | Select-String "S3a|ASR 已就绪|SenseVoice 已就绪|faster-whisper 已加载|唤醒词关闭|ListenService 已启动|KWS 已就绪"
   ```
   期望（A 档）：有 `唤醒词关闭：VAD 切出语音就直接转写（§6.3 模式）`、`ListenService 已启动 (... wake=False lang=zh)`、`SenseVoice 已就绪: ... backend=cpu`、`ASR 已就绪: local-sensevoice-gguf（asr.backend=sensevoice...）`、`[voice] S3a 已启动：local-sensevoice-gguf`；**不应**有 `KWS 已就绪`。
4. 先随口说一句验证链路（看到 `[听] 开口` → `[听] 说完：x.xxs` → `[听] 最终转写：'…'` → 聊天窗出现她的回复即通）。

### 4.1 三档后端对比（每档：改 config.json → 重启 → 跑同一批语料 → 填 §4.2 表）
> 改 `config.json` 时**先退出实例**（应用运行中可能覆盖配置）；只改下列键，其余不动；改完保存再启动。
> **A 基线（当前值）**：`backend=sensevoice`、`backend_fallback=faster-whisper`、`sensevoice_dir=resources/asr/funasr-llamacpp`、`sensevoice_model=sensevoice-small-q8.gguf`、`sensevoice_vad=fsmn-vad.gguf`、`sensevoice_backend=cpu`。
> **B Vulkan**：把 `sensevoice_dir` 改 `resources/asr/funasr-llamacpp-vulkan`、`sensevoice_model` 改 `../funasr-llamacpp/sensevoice-small-q8.gguf`、`sensevoice_vad` 改 `../funasr-llamacpp/fsmn-vad.gguf`、`sensevoice_backend` 改 `vulkan`（其余同 A）。先决条件：归档包存在（已实测可跑，文本与 CPU 逐字一致）。**注意**：当前 CPU 包的 exe 不支持 vulkan（实测报 `Vulkan backend requested, but no Vulkan GPU backend is available`），所以**必须用上面 4 个键一起切**；GPU 会与桌宠渲染争用，预期更慢。
> **C faster-whisper**：`backend` 改 `faster-whisper`、`backend_fallback` 改 `faster-whisper`、`whisper_model=small`、`whisper_compute=int8`（`whisper_device` 未接线，保持 cpu）。
> **恢复基线（测完务必做）**：A 的 6 个键改回；`wake_word_enabled` 保持测试期的 `false`（要恢复唤醒词需先修 ACL，见 §5）。

### 4.2 对比指标表模板（用户填；每档至少 10 分钟/同一批语料）

| 指标 | A: sensevoice+CPU | B: sensevoice+Vulkan | C: faster-whisper | 怎么取 |
|---|---|---|---|---|
| 启动到「ASR 已就绪」 | ___ s | ___ s | ___ s | 日志 `SenseVoice 已就绪 …load=.xxs` + warmup（或 `faster-whisper 已加载 …耗时 .xxs`） |
| 说完→聊天窗首字（体感） | ___ ms | ___ ms | ___ ms | 秒表/录屏；或用 `[听] 说完` → `[听] 最终转写` 时间戳差（纯 ASR 段） |
| ASR 段延迟（日志） | ___ ms | ___ ms | ___ ms | 同上；A 档参考 969–1125ms |
| 识别准确度（固定语料） | 错 __ 字 / 共 __ 字 | 同 | 同 | §4.3 语料逐句对照，只数错/漏/多 |
| CPU 平均（空闲+说话） | ___ % | ___ % | ___ % | 任务管理器；或 `selfcheck_s3a.py soak 10min`（ACL 已修复） |
| 内存 RSS | ___ MB | ___ MB | ___ MB | 任务管理器（host 进程） |
| 10min 稳定性/异常 | ___ | ___ | ___ | 有无卡顿/崩溃/`ASR 失败`/`voice-listen 循环内未捕获异常` |
| 主观备注 | | | | 听感、噪声、误触发 |

### 4.3 固定测试语料（10–20 句，用户照读；三档**同一批**、同一麦克风、同一环境、同一语速）
1. 短句：`今天天气不错。` 2. `我回来了。` 3. `帮我放一首歌吧。`
4. 长句：`今天下午三点要开会，你提醒我一下别忘了带电脑。` 5. `我刚才在楼下那家新开的店买了点吃的。` 6. `如果明天不下雨，我们就去江边走走，顺便拍几张照片。`
7. 人名地名：`仓田真白，浅仓同学。` 8. `东京、神户、上海、北京。` 9. `我想听 Aimer 唱的残响散歌。`
10. 数字：`明天是十一月二十三日，下午两点半。` 11. `这首歌的 BPM 是一百二十八，播放十分钟。`
12. 中英混说：`这个 bug 我下午 fix 一下。` 13. `帮我把 volume 调小一点，OK？` 14. `把今天 meeting 的 notes 发给我。`
15. 易混/语气词：`真白，你在吗？嗯……我有点困了。`
> 说明：语料本身只是建议，关键三档用**完全相同的句子顺序**，才能比「错字数」。
> 输出准确性判据：错字/漏字/多字各算 1 处，标点不计。

### 4.4 日志关键字（先在代码确认过的实际文案）
| 关键字 | 含义 |
|---|---|
| `[voice] S3a 已启动` / `ListenService 已启动` | 常听已起（`wake=False` = 唤醒词关） |
| `SenseVoice 已就绪 … backend=cpu|vulkan` / `faster-whisper 已加载` / `ASR 已就绪: local-…` | **当前后端确认** |
| `唤醒词关闭：VAD 切出语音就直接转写` /（关了就不该有）`KWS 已就绪` | 唤醒词状态确认 |
| `[听] 开口` / `[听] 说完：x.xxs` / `[听] 最终转写：'…' lang=zh dur=…` | 一次说话的事件与延迟 |
| `[听] 唤醒词命中：'小真白'` | 唤醒词命中（当前正常测试不会出现） |
| `常听已挂起（播放中）` / `常听已恢复（播放结束）` | TTS 播放期防自听暂停生效 |
| `[turn #N] 开始 source=voice … user='…'` | 语音转写已进大脑回合（source=voice） |
| `ASR 失败` / `voice-listen 循环内未捕获异常` / `S3a 启动失败` | 出问题时的关键字 |

### 4.5 真麦 7 项勾选清单（同一环境、每项记录时间点/现象）
- [ ] ① **唤醒/触发**：关唤醒词模式下随便说话都应触发；安静 + 有底噪（空调/风扇）各试 3 次，记录失败次数。（ACL 已修复；开 `wake_word_enabled=true` 后可测唤醒词命中率。）
- [ ] ② **说完→出字时延**：短句/长句各 3 次，记录日志 `[听] 说完` → `[听] 最终转写` 的毫秒差，以及眼睛看到的聊天窗首字时延（同时含 LLM 首字，会更大）。
- [ ] ③ **打断**：她正在说话时，你打字/聊天框按 Esc 应打断；**语音插话打断当前不支持**（播放期采集暂停），不要期待语音打断。
- [ ] ④ **静音不误触发**：安静 2 分钟 + 键盘/椅子声，看是否出现 `[听] 最终转写`（VAD 250ms 门限应能滤掉短噪声）。
- [ ] ⑤ **8s 会话窗行为**：当前测试模式（关唤醒词）下 8s 窗不参与门控（见 §2）；要验「8s 内追问不用再唤醒」需先开唤醒词（ACL 已修复），标 🟡 本次不测。
- [ ] ⑥ **长时间 10–30min**：连续挂机 + 每隔几分钟说一句，记录 RSS/CPU 增长、有无卡死/崩溃（A 档建议至少 10min）。
- [ ] ⑦ **关闭路径**：关唤醒词/hotkey 相关路径：当前配置即「无唤醒词路径」；hotkey 未接线（无键盘绑定）→ 该项只能确认「不期待反应」，不算通过。

### 4.6 测试期可调开关（改 `config.json` 后重启）
| 开关 | 什么场景调 | 风险 |
|---|---|---|
| `asr.backend` | 三档对比（§4.1） | 选错名字会启动失败；`stub` 禁止用于正式测试 |
| `asr.sensevoice_backend` | A/B 对比（仅配合 B 的 4 个键） | 当前 CPU 包 exe 不支持 vulkan（会明确报错退出） |
| `asr.wake_word_enabled` | true 测唤醒词命中率 | ACL 已修复（2026-11-24）；开 true 后需先命中唤醒词（可测） |
| `asr.vad_min_speech_ms` / `vad_min_silence_ms` | 环境吵→调大更抗噪；说话慢→调小 silence 更快出字 | 调大延迟更大、可能漏短句 |
| `asr.conversation_window_s` | 测多轮追问（需唤醒词开启） | 关唤醒词时无效果 |
| `asr.backend_fallback` | 验证回退 | 只在加载失败时触发 |
| `voice.pause_while_speaking` | 关掉可测自听/回声（**危险**，会听见自己） | 默认 true；关掉只用于实验，测完恢复 |

## 5. 待决策 / 已知卡点清单

| # | 状态 | 事项 | 说明 / 最小修复建议 |
|---|---|---|---|
| 1 | 🔴 | ~~KWS 唤醒词权重目录 ACL 不可读~~ → **2026-11-24 task-28 已修复**（根因：target DACL 无继承、只有 OWNER/SYSTEM/Admins 三条显式 ACE；处理：skill `NOT_THIS_CLASS` 不改 → 从官方 tar **重解压到原路径**，继承父目录正常 ACL；tests 36/36、report ALL PASS、唤醒词链路 WAV 注入可命中） | 影响：唤醒词路径完全不可用；`tests/test_voice_asr_s3a.py` 35/36（KWS 1 ERROR）、`selfcheck report` 2 FAILED；开启 `wake_word_enabled=true` 时 ASR 启动会抛 KwsError → integrate 降级为纯文字。11-19 首脑已修过一次（36/36），今天新会话又复现 → **修法不持久**。最小修复（不写码）：① Lead/用户用 `diagnose-windows-sandbox-acl` skill 带批准再跑一次（`-Path` 指该目录、`-AllowRoot "D:\mashiro dsh"`、`-Out "D:\mashiro dsh\.acl-recovery"`）；② 或完全权限会话里删旧目录、从可读的 `resources/asr/kws-wenetspeech.tar.bz2`（32.6MB/27 条，已验证完整）重解压同名目录。**今天测试不受阻**（保持唤醒词关即可）。 |
| 2 | 🟡 | **关唤醒词后任何 VAD 语音段都会触发一轮对话** | 电视/他人说话/手机外放都会触发 LLM+TTS（会出声）；测试时注意隐私与误触发。要彻底避免只能开唤醒词（但受 #1 阻塞）。 |
| 3 | 🟡 | **无语音打断** | TTS 播放期间采集暂停（防自听），hotkey 又未接线 → 打断只能用聊天窗 Esc/打字；这是现状不是 bug。 |
| 4 | 🟡 | **真麦/长稳/回声从未验证** | 本次测试要补的核心；扬声器外放时若听到自己回声，查日志 `常听已挂起` 是否出现（应出现）。 |
| 5 | 🟡 | **当前实例没开 ASR**；ASR 必须带 `--voice` 启动 | 别忘了 §4.0 的启动命令；`run.cmd` 默认参数（`--ui --spawn-pet`）**不含** `--voice`。 |
| 6 | 🟡 | Vulkan 档要先决+预期更慢 | 需按 §4.1 改 4 个键；当前 CPU 包 exe 不支持 vulkan；GPU 与桌宠渲染争用；数据预期慢 2–2.7×。 |
| 7 | 🟢 | **A CPU 基线可用**（默认、已验收） | 今天实测 load+warmup 1.33s、转写 1.03–1.50s、文本全对。 |
| 8 | 🟢 | **C faster-whisper 回退可用** | 今天实测可加载、可转写、回退路径真加载成功；个别词准确度差于 SV（历史：「万伤好」）。 |
| 9 | 🟡 | selfcheck report / tests 今天非全绿 | 2 FAILED / 35/36 **只怪 KWS ACL**，不是 ASR 后端；ACL 修好后预期恢复 tests 36/36（report 中 KWS 两项随之转 PASS）。 |
| 10 | 🟡 | 环境债残留（不影响测试） | `_data/test-tmp/m700*` 等 11 个 + app 根 `s6-ui-test-*` 13 个目录不可读（无测试引用，只是清不掉）；`asr.enabled`/`always_listening`/`hotkey`/`whisper_device` 未接线（别改它们期待效果）。 |

**结论（给用户）**：今天先按 §4.0 启动，跑 **A 档（默认 CPU）** 的 7 项真麦清单 + 三档对比（B/C 按 §4.1 切）；唤醒词与 hotkey 这两项**本次测不了**（ACL / 未接线），唤醒词 ACL 已修复，可开 `wake_word_enabled=true` 测。测试完把 §4.2 表填好贴给 Lead 即可。


---

## 附：2026-11-24 KWS 唤醒词 ACL 债已修复（task-28）

- **根因**：`resources/asr/sherpa-onnx-kws-.../` 的 DACL 只有 OWNER RIGHTS / SYSTEM / Admins 三条显式 ACE，**无继承、无 Authenticated Users 数据访问 ACE**；`diagnose-windows-sandbox-acl` skill 两次均判 `NOT_THIS_CLASS`（它只修祖先缺 WRITE_DAC/WRITE_OWNER 与 AppContainer 包 ACE），11-19 补祖先权限无法穿透无继承 target → 复发。
- **修复**：从官方完好归档 `resources/asr/kws-wenetspeech.tar.bz2` 重解压到原路径（旧坏目录移出到 `.acl-recovery/` 留档）；新目录继承父目录标准 ACL，跨会话可读。
- **复验（原样）**：`tests/test_voice_asr_s3a.py` → **36/36 PASS**（KWS 真跑、skip=0、无 ERROR）；`selfcheck_s3a.py report` → **ALL PASS（8 PASS / 0 FAIL）**；唤醒词链路（真实加载 + WAV 注入）：`KeywordSpotter load 0.55s ready=True`、`ListenService(wake=True) 启动 1.88s`、`WakeEvent[小真白]` → `FinalTranscript`、说完→出字 828ms。
- **当前默认仍关唤醒词**（`asr.wake_word_enabled=false`，用户测试态）；要测唤醒词时改 `true` 后重启 `run-voice.cmd`，日志见 `KWS 已就绪` / `[听] 唤醒词命中`。
