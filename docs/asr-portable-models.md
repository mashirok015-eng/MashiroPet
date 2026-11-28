# 便携版 ASR 依赖文件（VAD + KWS）来源

便携包内置这两个小模型（`resources/asr/` 在 git 里忽略，打包时由
`packaging/stage_portable.ps1` 从开发机 `resources/asr/` 复制）：

| 目录 | 用途 | 大小 | 来源/许可 |
|---|---|---:|---|
| `resources/asr/silero-vad/onnx/model.onnx` | 判断用户是否在说话（VAD） | 2.2 MB | [snakers4/silero-vad](https://github.com/snakers4/silero-vad)，MIT |
| `resources/asr/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01/` | 唤醒词（KWS，可选） | 35.6 MB | [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 的 KWS 模型，Apache-2.0 |

**为什么必须带**：ASR 常听服务启动时会先加载 VAD；缺文件时日志报
`S3a 启动失败 → silero-vad 权重缺失`，表现为"说话没反应"。KWS 则用于唤醒词模式，
缺它会在 `wake_word_enabled=true` 时报 `KWS 权重缺失: encoder-*.onnx`。

**默认行为**：设置向导保存 ASR 时写入 `asr.wake_word_enabled=false`，即
**直接说话、不需要喊"真白"**（VAD 切出语音就转写）。

## faster-whisper 权重（不随包，向导内下载）

默认路径 `resources/asr/faster-whisper-small/`，文件来自
`Systran/faster-whisper-small`（HuggingFace；向导会自动尝试 `hf-mirror.com` 镜像）：
`config.json`、`model.bin`（约 483 MB）、`tokenizer.json`、`vocabulary.txt`。

## SenseVoice 方案

- 运行时：<https://github.com/modelscope/FunASR/releases/tag/runtime-llamacpp-v0.2.6>
- 权重：<https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF>、
  <https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF>
- 下载后导入到 `resources/asr/funasr-llamacpp/`（含 `llama-funasr-sensevoice.exe`），
  再在向导第 5 步选 SenseVoice 并保存。
