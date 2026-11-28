# ASR 升级方案：FunASR nano / SenseVoice（含说话人区分）— 待用户提供包

> 2026-11-19 21:58 首脑起草。用户 2026-11-19 21:46：「语音趁你干活的时候我去给你找 funasr nano（可以区分说话人）」。
> 现状：**未开始**（等用户给包/模型目录）；本文档只定方案，不动代码。

## 1. 现状（已验证）
- `host/voice/asr.py`：`FasterWhisperAsr`（faster-whisper `small`、CPU int8、常驻、启动预热、语言固定 zh、防繁体提示词）；`StubAsr` 测试用。
- 接口是**可替换后端**：`host/voice/service.py` 冻结的 `AsrBackend` 协议（`load/warmup/transcribe/pcm 输入 → AsrResult`）；`service_listen.py` 的四条链路（KWS→VAD→ASR、热键独占、打断、超时）**不需要重写**，只换"音频→文本"这一步。
- 自证：`host/voice/selfcheck_s3a.py` 18/18；`tests/test_voice_asr_s3a.py`。
- **缺口**：用户真麦克风实机验收（`--mic 10`）一直未做。

## 2. 目标
1. 换 **FunASR nano / SenseVoice** 转写后端（更快更准的中文短句，CPU 友好）；
2. **说话人区分（speaker diarization）**：至少能区分"当前说话人是不是用户本人"、最好能区分多说话人（用于 M4：用户在跟别人说话时她**不主动打扰**）；
3. 保持 `AsrBackend` 协议不变、faster-whisper 作为**回退后端**可切回（配置项，不删旧实现）。

## 3. 集成设计（预估）
- 新文件/类：`host/voice/asr_funasr.py::FunAsrAsr`（或 `SenseVoiceAsr`），实现 `load()/warmup()/transcribe(pcm, partial=False) -> AsrResult`；模型目录 `resources/asr/funasr-nano/`（用户提供后按实际布局填）。
- 配置（首脑加 DEFAULTS，分支只读）：
  ```text
  asr.backend = "faster-whisper" | "funasr" | "stub"     # 默认先保持 faster-whisper，验收通过后切
  asr.funasr_model_dir = "resources/asr/funasr-nano"
  asr.speaker_diarization = true/false
  asr.diarization_model_dir = "resources/asr/funasr-diar"
  asr.backend_fallback = "faster-whisper"                # 加载失败自动回退并打 warning
  ```
- 数据结构（host 内部，非契约）：`AsrResult` 增加可选 `speaker: str = ""`、`speakers: list[str] = []`；`service_listen` 的 `FinalTranscript` 透传 `speaker`（仅 host 内部；**不动 shared/contracts**）。
- M4 联动（S5 已开工的接口留法）：
  - 若 `speaker` 显示**不是用户本人**（或检测到多说话人交谈），`proactive` 抑制条件加一条 `user_speaking_with_others → 不主动`；
  - 若用户正在说话（哪怕未唤醒），现有"最近交互抑制"已覆盖一部分。

## 4. 实施步骤（用户给包后）
1. 落模型：把 funasr/sensevoice 权重与 tokenizer/配置文件放进 `resources/asr/...`；`probe_*()` 检查缺失文件并给出可读错误；
2. 写后端类 + 单测（`tests/test_voice_asr_s3a.py` 增补：fake PCM 走 transcribe、输出 speaker 字段、加载失败回退 faster-whisper）；
3. 性能基准：10 条 2–5s 中文短句，whisper vs funasr 的 p50/p95 延迟、CPU、RAM、首字延迟；
4. **真麦验收（需要用户）**：`--mic 10` 实机 10 句 + 双人对话场景，确认（a）识别准（b）能区分说话人（c）延迟更好；
5. 通过后把默认 `asr.backend` 切 funasr（保留回退），更新 `HANDOVER`/配置说明/进度文档；
6. 打包时注意 funasr 依赖体积（torch 等）—— 若过大，可保持"faster-whisper 打底 + funasr 作为可选目录"。

## 5. 风险
| 风险 | 对策 |
|---|---|
| torch/funasr 依赖大、打包体积涨 | 可选后端；不默认捆绑，或分目录 |
| 模型下载/离线 | 全部资源外置 `resources/asr/`，不联网 |
| 说话人区分误判 | 只在"明显多说话人"时抑制主动，误判代价低（最多少说一句） |
| 与 KWS/VAD 时序耦合 | 后端只替换转写步骤；VAD/KWS 不动 |
| 旧后端回退 | 配置 `backend_fallback` + warning，不回退到 Stub |

## 6. 状态
- **等待用户提供 FunASR nano 包/模型目录**；拿到后我开 task（S3a 分支）实施，先跑自证+基准，再请你真麦验收。
- 在拿到之前 ASR 不动，S3a 真麦验收仍可先用 faster-whisper 做（两件事互不阻塞）。
