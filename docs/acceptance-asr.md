# ASR「听」验收报告（S3a / task-5）

> 状态：**最终版 @2026-11-28 13:31**（自动实测 + 回归全部完成；真麦 7 项为用户人肉项，待执行）。
> 分支：S3a「听」= `host/voice/` 的 capture / kws / vad / asr / service_listen。
> 可复跑工具：`tools/asr_ab.py`（本报告 §2 数据全部由它产生）；本报告所有命令在
> `D:\mashiro dsh\app` 下执行，Python 只用 `D:\mashiro dsh\.venv\Scripts\python.exe`。
> 实测时工作树 HEAD：`9e313d0`→`f837be8`（Lead 在并行分支提交中，**本次交付文件未提交**）；
> 同时段有其它分支（S4/S6/verifier/greeting 等）在跑重负载测试（见 §3.3）。

## 0. 一句话结论

- **A（SenseVoice CPU，当前默认）✅**：10/10 句转写成功，文本与历史参考一致；单次转写
  **1.14–2.03 s**（均值 1.50 s，含每次 ~0.6 s 进程/模型加载）；真实 ListenService+VAD 链路
  「说完→出字」**1313–1406 ms**、启动 1.6–1.9 s。**建议保持默认**。
- **B（SenseVoice Vulkan 归档包）✅ 可用但更慢**：转写文本与 A **9/10 逐字一致**（1 句差 1 字），
  但单次转写均值 **4.48 s ≈ A 的 2.98×**、load 2.34 s vs A 0.67 s。**不建议切默认**（与历史
  2026-11-19 结论一致：GPU 收益被「每次调用重载 254 MB 模型」吃掉）。
- **C（faster-whisper small/int8）✅ 可用但更慢且准确度更差**：文本与 A 仅 **2/10 一致**
  （8 句有漏字/错字，如「晚上好」→「万伤好」、「金融动荡」→「竞争动荡」、「蒋友柏」→
  「蒋友伯」）；本次环境均值 3.63 s（受并行重负载影响，历史空载 1.12 s）。
  **保留为 `backend_fallback` 兜底，不切默认**。
- **回退 ✅**：坏 sensevoice 目录 → 真加载 faster-whisper（ready=True，7.0 s）；
  `backend_fallback=stub` 被**拒绝**（抛 AsrError，禁止静默降级）。
- **回归 ✅**：`tests/test_voice_asr_s3a.py` 36/36 PASS（KWS 真跑、无 skip）、
  `tests/test_voice_gsv_s3b.py` 68/68 ALL PASS、`selfcheck_s3a.py report` ALL PASS；
  KWS ACL 环境债**本次未复发**（KWS: OK）。

## 1. 三档后端与配置（与 `docs/asr-status.md` §4.1 一致）

| 档 | 后端 | 位置 | 关键配置 |
|---|---|---|---|
| A | SenseVoice（llama.cpp GGUF，CPU） | `resources/asr/funasr-llamacpp/` | `asr.backend=sensevoice`、`sensevoice_dir=resources/asr/funasr-llamacpp`、`sensevoice_backend=cpu`、`backend_fallback=faster-whisper` |
| B | SenseVoice（Vulkan 归档包） | `resources/asr/funasr-llamacpp-vulkan/`（只有 exe；gguf/vad 复用 A 包） | `sensevoice_dir=resources/asr/funasr-llamacpp-vulkan`、`sensevoice_model=../funasr-llamacpp/sensevoice-small-q8.gguf`、`sensevoice_vad=../funasr-llamacpp/fsmn-vad.gguf`、`sensevoice_backend=vulkan` |
| C | faster-whisper（small / int8 / cpu） | `resources/asr/faster-whisper-small/` | `asr.backend=faster-whisper`、`whisper_model=small`、`whisper_compute=int8` |

> 当前 `config.json`：`asr.backend=sensevoice` + `sensevoice_backend=cpu`（**A 为默认**）。
> **B 档注意**：当前 CPU 包的 exe 不支持 vulkan，必须用 Vulkan 归档 exe + 上面 3 个路径/backend 键一起切。

## 2. 自动对比实测（`tools/asr_ab.py`，无真麦、仓库内 WAV 语料）

### 2.0 方法与口径
- 语料：`resources/asr/_selftest/*.wav`（3 条 SAPI 合成中文、带历史参考文本）+ 
  `resources/asr/sherpa-onnx-kws-.../test_wavs/*.wav`（7 条 AISHELL 真人中文）=
  **10 句 / 48.08 s**，覆盖 2.35–8.03 s 长短句；全程**不打开真麦克风**。
- 命令：`tools/asr_ab.py --rounds 1 --vulkan-rounds 1`（每档同一批语料、同一进程内串行）。
- 耗时口径：转写耗时 = 单次 `transcribe()` 墙钟（A/B 每次起一个新 exe 进程，含模型加载）；
  `load`/`warmup` 用后端自己的 `load()/warmup()`；回退走 `prepare_asr_backend()`
  （与 `ListenService.start()` 同一工厂/回退路径）。
- 一致率：三档文本**归一化（去标点/空白）后逐字比较**；转写失败的句子不进分母。
- ⚠️ 采样时段有其它分支并行重负载测试（CPU 争用），**绝对耗时偏保守**；A/B/C 在同一时段
  串行采样，**相对比较仍然有效**。

### 2.1 后端可用性 / 启动成本

| 档 | 后端 | 文件探针 | 可用 | load (s) | warmup (s) | 备注 |
|---|---|---|---|---|---|---|
| A | local-sensevoice-gguf（cpu） | 齐 | ✅ | 0.672 | 0.687 | — |
| B | local-sensevoice-gguf（vulkan） | 齐 | ✅ | 2.343 | 0.922 | Vulkan0 = RTX 5070 Laptop（历史枚举） |
| C | local-faster-whisper（int8） | 齐 | ✅ | 3.172 | 3.640 | 模型常驻 |

> B 档「先探测归档包是否存在/可用」：`probe_sensevoice` 文件探针 = 齐（exe 52.4 MB + 复用 A 包
> gguf/vad）；再 `load()` 真跑一次 exe 验证 Vulkan 可用 → 通过。归档不可用时工具会如实标 ❌ 并给原因。

### 2.2 逐句转写文本（10 句同批）

| # | 语料 | 音频 (s) | A 文本 | B 文本 | C 文本 | 参考文本* |
|---|---|---|---|---|---|---|
| 1 | `selftest/ask_zh.wav` | 4.86 | 真白，晚上好，最近过得怎么样？？ | 真白，晚上好，最近过得怎么样？？ | 真白,万伤好。最近过得怎么样? | 真白，晚上好，最近过得怎么样？？ |
| 2 | `selftest/hotkey_zh.wav` | 2.35 | 帮我放一首歌吧。 | 帮我放一首歌吧。 | 帮我放一首歌吧。 | 帮我放一首歌吧。 |
| 3 | `selftest/wake_zh.wav` | 5.26 | 小真白，你在吗？今天想听你唱歌。 | 小真白，你在吗？今天想听你唱歌。 | 小真白,你在吗?今天想听你唱歌。 | 小真白，你在吗？今天想听你唱歌。 |
| 4 | `kws/0.wav` | 5.61 | 对我做了介绍啊，那么我想说的是呢，大家如果对我的研究感兴趣呢。 | 同 A | 对我做了介绍。我想说的是,大家如果对我的研究感兴趣, | — |
| 5 | `kws/1.wav` | 5.15 | 重点呢想谈三个问题。首先呢就是这一轮全球金融动荡的表现。 | 同 A | 重点想谈三个问题。首先就是这一轮全球金融动荡的表现。 | — |
| 6 | `kws/2.wav` | 4.52 | 深度的分析这一次全球金融动荡背后的根源。 | 同 A | 深入的分析这一次全球竞争动荡背后的根源。 | — |
| 7 | `kws/3.wav` | 8.03 | 文森特卡索是全球知名的法国性格派演员。 | 同 A | 文森特卡索是全球知名的法国性隔派演员。 | — |
| 8 | `kws/4.wav` | 4.60 | 蒋友柏被拍到，带着女儿出游。 | 同 A | 蒋友伯被拍到带着女儿出游。 | — |
| 9 | `kws/5.wav` | 4.15 | 周望军就落实空物价。 | 周望军就落实控物价。 | 周望军就落实空无家。 | — |
| 10 | `kws/6.wav` | 3.55 | 朱丽男在上市见面会上表示。 | 同 A | 朱立南在上市见面会上表示。 | — |

\* 参考文本仅 3 条 selftest SAPI 合成语料有（历史转写文本，**非人工真值**，不冒充标准答案）；
AISHELL 7 条无参考文本。文本表用于「逐句可读性/三档差异」核对，不用于算准确率。

### 2.3 逐句转写耗时（ms，单次 `transcribe()` 墙钟）

| # | 语料 | 音频 (s) | A ms | B ms | C ms |
|---|---|---|---|---|---|
| 1 | `selftest/ask_zh.wav` | 4.86 | 1532 | 4391 | 3016 |
| 2 | `selftest/hotkey_zh.wav` | 2.35 | **1140** | 2297 | 3281 |
| 3 | `selftest/wake_zh.wav` | 5.26 | 1594 | 3984 | 3610 |
| 4 | `kws/0.wav` | 5.61 | 1641 | 4125 | 3796 |
| 5 | `kws/1.wav` | 5.15 | 1562 | 4172 | 4063 |
| 6 | `kws/2.wav` | 4.52 | 1438 | 4625 | 2844 |
| 7 | `kws/3.wav` | 8.03 | **2031** | **9969** | 4109 |
| 8 | `kws/4.wav` | 4.60 | 1469 | 4281 | 3422 |
| 9 | `kws/5.wav` | 4.15 | 1343 | 4187 | 4125 |
| 10 | `kws/6.wav` | 3.55 | 1266 | 2719 | 4016 |

### 2.4 三档一致率（归一化后逐字比较）

| 比较 | 一致/可比 | 一致率 | 不一致句 |
|---|---|---|---|
| A/B | 9/10 | **90.0%** | `kws/5.wav`（A「空物价」vs B「控物价」，差 1 字） |
| A/C | 2/10 | **20.0%** | 除 `hotkey_zh`、`kws/6` 外 8 句（C 漏字/错字明显更多） |
| B/C | 2/10 | **20.0%** | 同上 8 句 |
| 三方 | 2/10 | **20.0%** | 同上 8 句 |

**解读**：A/B 同为 SenseVoice 同一份 GGUF，仅 backend 不同 → 10 句里 9 句逐字一致，
说明 Vulkan 数值路径几乎等价（1 句差 1 字属 GPU 浮点/整型路径的极小差异，不影响可用性）。
A/C 差异大且 C 以**漏字/替代**为主（「万伤好」「竞争动荡」「性隔派」「蒋友伯」「朱立南」），
与历史「SV 准确度优于 whisper」结论一致。**一致率 ≠ 准确率**；没有人工真值，不能据此
给绝对准确率打分，但差异方向明确。

### 2.5 耗时/成功率汇总

| 档 | 成功句/总数 | 空文本 | 文本不稳 | 转写失败 | 平均 ms | 最快 ms | 最慢 ms | 相对 A |
|---|---|---|---|---|---|---|---|---|
| A | 10/10 | 0 | 0 | 0 | **1502** | 1140 | 2031 | 1.00× |
| B | 10/10 | 0 | 0 | 0 | **4475** | 2297 | 9969 | **2.98×** |
| C | 10/10 | 0 | 0 | 0 | **3628** | 2844 | 4125 | 2.42× |

### 2.6 后端回退探测（真实工厂路径）

| 场景 | 结果 |
|---|---|
| `asr.backend=sensevoice` 指向不存在目录 + `backend_fallback=faster-whisper` | ✅ **触发回退**：真加载 `local-faster-whisper`（ready=True，7.016 s；含 warning 日志「按 asr.backend_fallback 回退到 faster-whisper」） |
| 同上但 `backend_fallback=stub` | ✅ **被拒绝**：抛 `AsrError: … asr.backend_fallback=stub 被拒绝：禁止静默降级成可控桩` |
| 运行中转写失败 | 不会切换后端（产品语义：回退只兜「加载失败」） |

### 2.7 端到端「说完→出字」（真实 ListenService + 真 silero-VAD，WAV 注入、非真麦）

同一状态机/同一 VAD，只换 ASR 后端（`_data/asr-tmp/e2e_sensevoice.py`，`wake_word_enabled=False`）：

| 文件 | 后端 | 启动 (s) | 说完→出字 (ms) | asr (ms) | 最终文本 |
|---|---|---|---|---|---|
| ask_zh.wav | C faster-whisper | 5.12 | 3235 | 3235 | 真白,晚上好。 |
| wake_zh.wav | C faster-whisper | 5.70 | 1969 | 1969 | 小真白,你在吗? |
| hotkey_zh.wav | C faster-whisper | 5.09 | 4407 | 4407 | 帮我放一首歌吧。 |
| ask_zh.wav | **A SenseVoice** | **1.89** | **1406** | 1406 | 真白，晚上好。 |
| wake_zh.wav | **A SenseVoice** | **1.64** | **1343** | 1343 | 小真白，你在吗？ |
| hotkey_zh.wav | **A SenseVoice** | **1.78** | **1313** | 1313 | 帮我放一首歌吧。 |

- **A 档 e2e 说完→出字 1313–1406 ms（达标 <1500 ms）**，启动 1.6–1.9 s；文本正确。
- C 档本次 1969–4407 ms（受并行重负载影响；历史空载 1063–1157 ms）。
- 历史对照（D-051，空载）：A 938–1125 ms / C 1063–1157 ms / SV 启动 0.67–1.30 s。

## 3. 回归结果（串行，逐项跑；原样日志在 `_data/logs/acc_*`）

### 3.1 汇总

| 套件 | 结果 | 耗时 | 说明 / 失败分类 |
|---|---|---|---|
| `tests/test_voice_asr_s3a.py` | **36/36 PASS** | 2.1 s | KWS 真跑（无 skip）、VAD/常听状态机/ASR 工厂全绿 |
| `tests/test_voice_gsv_s3b.py` | **68/68 ALL PASS** | 39.6 s | S3b「说」旁路未受影响 |
| `host/voice/selfcheck_s3a.py report` | **ALL PASS（8/8）** | 0.9 s | 含 KWS 权重文件齐（ACL 债**未复发**） |
| `selfcheck_s3a.py --mic 10 --inject wake_zh.wav` | 6 PASS / **1 FAILED** | 19.3 s | 文本/KWS/VAD/语言全 PASS；**唯「说完→出字<1500ms」FAIL=3625ms**（默认 faster-whisper 在并行重负载下 asr≈3.3 s；历史同文件 1047 ms）→ 归**环境/并行负载**，非本分支回归 |
| `tests/test_asr_ab.py`（新增） | **16/16 PASS** | 0.02 s | `tools/asr_ab.py` 指标/一致率/报告纯逻辑，mock 后端不加载权重 |

### 3.2 KWS ACL 环境债：本次未复发（证据）
- `selfcheck_s3a.py report` → `[report] 6) 权重自查（文件级）  KWS: OK` + `PASS KWS 权重文件齐：[]`。
- `tests/test_voice_asr_s3a.py` → 36/36 PASS，KWS 用例**真跑无 skip**（对比 2026-11-24 前曾 35/36 + skip）。
- 结论：task-28 的「从官方归档重解压」修法仍有效；**本次没有任何 ACL 失败需要归环境债**。
  若将来再出现 `PermissionError [WinError 5]`（`resources/asr/sherpa-onnx-kws-.../`），
  按 `docs/asr-status.md` §5 #1 的证据/修复流程处理，不要手改 ACL。

### 3.3 并行中间态说明
- 采样/回归时段（13:25–13:30）其它分支正在提交并跑重负载测试：工作树有 `host/proactive/**`、
  `shared/config.py`、`docs/*` 等并行改动，HEAD 从 `9e313d0` 前移到 `f837be8`。
- 本次回归套件（voice asr / voice gsv / selfcheck）与上述改动无交集，**全部通过，无「并行中间态失败」**。
- 唯一 ⚠️：e2e `说完→出字` 阈值项因 CPU 争用 FAIL（见 §3.1），复跑应在其它分支收工/空载时做。

## 4. 真麦 7 项验收清单（用户执行；自动部分不能替代）

### 4.0 启动与确认
```cmd
cd /d "D:\mashiro dsh\app"
run-voice.cmd
```
等价于 `run.cmd --ui --spawn-pet --voice`（**必须带 `--voice`**，否则无语音输入）。
另开 PowerShell 确认后端/唤醒词状态：

```powershell
cd "D:\mashiro dsh\app"
$log = Get-ChildItem _data\logs\run-*.log | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content $log -Encoding utf8 | Select-String "S3a 已启动|ASR 已就绪|SenseVoice 已就绪|ListenService 已启动|唤醒词关闭|faster-whisper 已加载|KWS 已就绪"
```
期望（A 档默认）：`唤醒词关闭：VAD 切出语音就直接转写`、`ListenService 已启动 (... wake=False ...)`、
`SenseVoice 已就绪: ... backend=cpu`、`ASR 已就绪: local-sensevoice-gguf`、`[voice] S3a 已启动`；
**不应**出现 `KWS 已就绪`。

### 4.1 用户侧真麦直接测链路（不启动整个应用；任何一档都能用）
```cmd
cd /d "D:\mashiro dsh\app"
rem 先看设备号（默认输入 = 1 麦克风 (2- Star Y360)；也可选 2/3/4 等）
D:\mashiro dsh\.venv\Scripts\python.exe host\voice\selfcheck_s3a.py --devices
rem 真麦采集 10 秒 + 注入同链路自证：可选 --device N 指定输入设备（默认用 Windows 默认输入）
D:\mashiro dsh\.venv\Scripts\python.exe host\voice\selfcheck_s3a.py --mic 10 --device 1
```
> 用法：`--mic N` = 采集 N 秒（真人对着麦说「小真白，你好」或任意中文）；`--device M` = 指定
> 输入设备序号（`--devices` 打印；省略 = Windows 默认输入设备）。**注意**：`selfcheck_s3a.py`
> 内部的默认 ListenConfig 用 faster-whisper，不等同产品当前 A 档——产品端到端以 `run-voice.cmd` 为准。
> 判定：`--mic 10` 的结论行 `PASS 真麦克风已打开并采集：N 块`；若 `唤醒→在听 < 200 ms` 与
> `VAD说完→出字` 有值即链路通（历史真麦/注入 PASS 记录见 `docs/asr-status.md`）。

### 4.2 七项清单（同一环境；每项记时间点/现象/失败次数）

| # | 项目 | 操作 | 预期/观察点 | 判定 |
|---|---|---|---|---|
| ① | 触发（关唤醒词） | 安静 / 有空调底噪 各随便说 3 次 | 日志 `[听] 开口` → `[听] 说完：x.xxs` → `[听] 最终转写：'…'`；聊天窗蓝字「你：…」 | 6 次 ≥5 次正确出字 |
| ② | 说完→出字时延 | 短句/长句各 3 次 | 日志 `[听] 说完` → `[听] 最终转写` 毫秒差（自动实测 A=1313–1406 ms） | 短句 ≤1500 ms；长句 ≤2500 ms（长句含 ~0.6 s 固定进程加载） |
| ③ | 打断 | 她说话时聊天框 Esc / 直接打字；语音插话 | 打字/Esc 能打断；语音插话**当前不支持**；播放期日志 `常听已挂起（播放中）` → `常听已恢复（播放结束）` | 打字/Esc 打断成功；播放期无自听转写 |
| ④ | 静音不误触发 | 安静 2 分钟 + 敲键盘/挪椅子 | 不应出现 `[听] 最终转写`（VAD min_speech 250 ms） | 0 次误触发 |
| ⑤ | 8 s 会话窗 | 关唤醒词模式下不参与门控（代码事实） | 要验「8 s 内追问免唤醒」需改 `wake_word_enabled=true` 重启 | 本次 🟡 不测（默认关唤醒词） |
| ⑥ | 长时间 10–30 min | 连续挂机 + 每隔几分钟说一句 | host 进程 RSS/CPU 增长、无卡死/崩溃/`ASR 失败` | ≥10 min 无崩溃、RSS 无明显增长 |
| ⑦ | 关闭路径 | 当前=无唤醒词路径；hotkey 未接线 | 按 Ctrl+Shift+Space 不期待反应（键盘绑定未做） | 确认「不期待反应」，不算通过 |

### 4.3 三档真麦对比（可选，按 `docs/asr-status.md` §4.1）
每档改 `config.json`（**先退出实例**）→ 重启 `run-voice.cmd` → 用 `asr-status.md` §4.3 的 15 句
固定语料 → 填 §4.2 指标表。**测完务必恢复 A 基线 6 个键**（`backend=sensevoice`、
`sensevoice_dir=resources/asr/funasr-llamacpp`、`sensevoice_model=sensevoice-small-q8.gguf`、
`sensevoice_vad=fsmn-vad.gguf`、`sensevoice_backend=cpu`、`backend_fallback=faster-whisper`）。

### 4.4 判定标准汇总
| 项 | 通过标准 | 本次自动实测参考 |
|---|---|---|
| 转写时延 | 短句 ASR 段 ≤1500 ms；长句 ≤2500 ms | A e2e 1313–1406 ms ✅；C 1969–4407 ms（受负载影响）❌ |
| 准确率 | 固定语料「错/漏/多字」各算 1（标点不计） | A 优于 C（C 漏字/替代明显更多） |
| 后端回退 | 仅加载失败回退一次 + warning；`stub` 必拒；运行中失败不切换 | ✅ 触发回退 7.0 s；✅ stub 被拒 |
| 常听/暂停时序 | 说话→回合；播放期 `常听已挂起`→`常听已恢复`，暂停期 0 FinalTranscript | 单测 36/36 覆盖；历史 self-hearing 全 PASS |
| 静音误触发 | 安静 2 min + 环境噪声 0 次 FinalTranscript | 待用户实测 |
| 稳定性 | 10–30 min 无崩溃/RSS 无明显增长 | 待用户实测 |

## 5. 复跑方式

```cmd
cd /d "D:\mashiro dsh\app"
rem 全量（10 句 × A/B/C + 回退探测；约 1–2 分钟，串行，输出重定向到日志）
D:\mashiro dsh\.venv\Scripts\python.exe tools\asr_ab.py --json-out _data\asr-tmp\asr_ab_last.json --md-out _data\asr-tmp\asr_ab_report.md > _data\logs\asr_ab_stdout.md 2> _data\logs\asr_ab_stderr.log

rem 快速（3 句自证语料；跳 Vulkan/回退）
D:\mashiro dsh\.venv\Scripts\python.exe tools\asr_ab.py --corpus selftest --skip-vulkan --skip-fallback

rem 指标/报告纯逻辑单测（秒级，不加载权重）
D:\mashiro dsh\.venv\Scripts\python.exe tests\test_asr_ab.py
```
`tools/asr_ab.py` 只读产品代码、只复用 `host.voice` 后端与工厂；不写 `config.json`、
不启停用户实例、不做 `git commit`；B 档不可用时如实标 ❌（不会静默跳过）。

## 6. 已知环境债 / 限制

| # | 状态 | 事项 | 说明 |
|---|---|---|---|
| 1 | 🟢 | KWS 权重目录 ACL（历史债） | 2026-11-24 task-28 从官方归档重解压修好；**本次复验未复发**（report KWS: OK、tests 无 skip）。若再出现 PermissionError，按 `asr-status.md` §5 #1 处理，不手改 ACL |
| 2 | 🟡 | 并行分支重负载 → whisper/长句耗时偏高 | 本次 e2e 阈值项 FAIL 即此因（同文件历史 1047 ms vs 本次 3625 ms）；复跑应空载 |
| 3 | 🟡 | SenseVoice 每次调用固定 ~0.6 s 进程/模型加载 | 设计取舍（exe 一次性 CLI，无常驻模式）；长句 e2e 偏高属预期，不是 bug |
| 4 | 🟡 | 关唤醒词后任何 VAD 语音段都会触发回合 | 电视/他人说话会触发 LLM+TTS；当前产品语义（用户接受「开麦即听」） |
| 5 | 🟡 | 无语音打断 | TTS 播放期采集暂停（防自听）；打断只能聊天框 Esc/打字；hotkey 未接线 |
| 6 | 🟡 | 真麦/长稳/回声从未验证 | 本报告 §4 即补这条的人肉清单 |
| 7 | 🟢 | A 默认；B/C 仅备选 | B 更慢 2.98×、C 更慢且更差；默认保持 A（回滚一行） |
| 8 | 🟡 | `m0_smoke` 等受限会话 named-pipe EPERM | 已知环境债（沙箱限制），与本分支无关 |

## 7. 证据文件（本地 `_data/logs/`，gitignore；复跑会生成新时间戳）

| 内容 | 文件 |
|---|---|
| A/B/C 全量实测 Markdown | `_data/logs/asr_ab_stdout_20261128-132557.md`（另存 `_data/asr-tmp/asr_ab_report.md` + JSON `asr_ab_last.json`） |
| A/B/C 实测 stderr（进度/后端日志） | `_data/logs/asr_ab_stderr_20261128-132557.log` |
| S3a 单测 | `_data/logs/acc_s3a_tests_20261128-132806.log`（36/36 PASS） |
| S3b 单测 | `_data/logs/acc_s3b_tests_20261128-132806.log`（68/68 ALL PASS） |
| selfcheck report（KWS ACL 证据） | `_data/logs/acc_s3a_report_20261128-132806.log`（ALL PASS / KWS: OK） |
| selfcheck 注入端到端（默认 whisper） | `_data/logs/acc_s3a_e2e_inject_20261128-132857.log`（6 PASS / 1 FAILED=并行负载） |
| A vs C 端到端「说完→出字」 | `_data/logs/acc_s3a_e2e_ab_20261128-132927.log`（A 1313–1406 ms / C 1969–4407 ms） |
| 工具纯逻辑单测 | `tests/test_asr_ab.py` → 16/16 PASS |
