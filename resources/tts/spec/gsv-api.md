# GPT-SoVITS HTTP 契约（api_v2.py，端口 9880）

服务端：`D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\api_v2.py`
启动：`runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880`（只接受 `-a` / `-p` / `-c`）

## 1. 加载权重（**每次起服务后必做**）

```http
GET /set_gpt_weights?weights_path=<GPT 权重 .ckpt 的绝对路径>
GET /set_sovits_weights?weights_path=<SoVITS 权重 .pth 的绝对路径>
```

参数就是文件系统路径，返回 JSON `{"message": "..."}`。路径里带中文没问题，但**要 URL 编码**。

真白的两份权重（本机已存在，任选一处，都在同一台机器上）：

```
D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\SoVITS_weights_v2ProPlus\モニカ_倉田真白_v2pp.pth   (164.8 MB)
D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\GPT_weights_v2ProPlus\モニカ_倉田真白_v2pp.ckpt    (148.1 MB)
```
（`D:\语音模型\...\倉田真白\` 下还有一份同名副本，是 QQ bot 侧用的，等价。）

## 2. 合成：`POST /tts`（推荐）或 `GET /tts`

Body 是 JSON，字段与默认值如下（`text` / `text_lang` / `ref_audio_path` / `prompt_lang` 必填）：

| 字段 | 默认 | 真白实际用 | 说明 |
|---|---|---|---|
| `text` | — | 日语台词 | 要合成的文本 |
| `text_lang` | — | `ja` | 文本语言 |
| `ref_audio_path` | — | 见 `config/gsv-provider.json` | 参考音频**绝对路径**（每次请求都传） |
| `aux_ref_audio_paths` | `null` | **`[]`** | 额外参考音频（多段融合用）。⚠️ **必须传 `[]`，传 `null` 会被 api_v2 拒绝**（2026-11 · S3b 真机验证） |
| `prompt_text` | `""` | 参考音频对应文本 | 必须与参考音频逐字一致 |
| `prompt_lang` | — | `ja` | 参考文本语言 |
| `top_k` | 15 | **5** | |
| `top_p` | 1 | **1.0** | |
| `temperature` | 1 | **1.0** | |
| `text_split_method` | `cut5` | **`cut3`** | 中文/日文短句用 `cut3` 更自然 |
| `batch_size` | 1 | 1 | |
| `batch_threshold` | 0.75 | 0.75 | |
| `split_bucket` | true | true | |
| `speed_factor` | 1.0 | 1.0 | 语速 |
| `fragment_interval` | 0.3 | 0.3 | 句间停顿 |
| `seed` | -1 | -1 | -1 = 随机 |
| `media_type` | `wav` | `wav` | 也支持 `ogg`/`aac`/`raw` |
| `streaming_mode` | false | **false** | 短句不需要流式 |
| `parallel_infer` | true | **false** | 真机实测（2026-11 · S3b）：短句关掉并行推理**首音快约 25%**（25 字 0.85–0.95s vs 1.11–1.26s；30 字 0.92–1.03s）。我们分句上限 30 字，所以关；长文本合成才需要它 |
| `repetition_penalty` | 1.35 | **1.35** | 低了会复读 |
| `sample_steps` | 32 | 32 | v2ProPlus 才有意义 |
| `super_sampling` | false | false | 4k→48k 超分，慢，不用 |

**返回**：二进制音频（`media_type=wav` 时就是 wav 字节流）。失败返回 JSON。

`GET /tts?...` 用同样的参数名做 query，适合 curl 手测：

```bash
curl -G "http://127.0.0.1:9880/tts" --data-urlencode "text=あ、あの…" \
  --data-urlencode "text_lang=ja" \
  --data-urlencode "ref_audio_path=<参考音频路径>" \
  --data-urlencode "prompt_text=<参考文本>" \
  --data-urlencode "prompt_lang=ja" \
  --data-urlencode "text_split_method=cut3" -o test.wav
```

## 3. 其它端点

| 端点 | 用途 |
|---|---|
| `GET /control?command=restart` | 重启推理进程 |
| `GET /set_refer_audio?refer_audio_path=<路径>` | 设默认参考音频（一次性，之后请求可省略 `ref_audio_path`） |

## 4. 调用要点

- **超时给 120 秒**（首次合成含模型加载，实测十几秒）。
- 短句（<4 字）合成没有意义，调用方先过滤（`host/voice/policy.py` 的 `DEFAULT_MIN_CHARS=4`）。
- 参考音频要求：**5~10 秒、干净人声、和 `prompt_text` 逐字一致**。本包 `ref-audio/` 里 8 段都合格，
  默认用最长那段（`なんだか、のど自慢大会のステージは…mp3`），它在 QQ bot 那边验证过最稳。
