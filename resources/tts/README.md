# TTS：GPTS—SoVITS 本地克隆音色

> 目标：把她说的中文台词，变成**她的声音**（日语声线）发出去。
> 现在用的是本地 GPT-SoVITS，「モニカ_倉田真白」这个音色（社区练的）。

## 1. 装在哪

| 项 | 路径（本机实测存在） |
|---|---|
| GSV 程序 | `D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50` |
| 另一份权重副本 | `D:\语音模型\GPT-SoVITS v2 pro plus\morfonica\倉田真白\` |
| GPT 权重（.ckpt） | `モニカ_倉田真白_v2pp.ckpt`（148.1 MB） |
| SoVITS 权重（.pth） | `モニカ_倉田真白_v2pp.pth`（164.8 MB） |
| 参考音频 | 本包 `ref-audio/*.mp3`（8 条，各 70~100 KB） |
| HTTP 服务 | `http://127.0.0.1:9880` |

同目录还有同系列音色（二葉筑紫 / 八潮瑠唯 / 廣町七深），换角色只要换 ckpt/pth + 参考音频。

## 2. 启动

```powershell
# 最小启动（API 模式，监听 9880）
D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880
```

或用包里的 `tools/start-gsv.cmd`（内容就是上面这条，路径写死成本机路径）。

启动成功的样子：日志出现 `TTS api server listening on 127.0.0.1:9880`。
**它没起的时候**：整条语音链路要能**安静降级成只发文字**（见 `VOICE-POLICY.md`），不要报错刷屏。

## 3. 调用顺序（很重要）

```
① POST /set_gpt_weights    {"weights_path": "...モニカ_倉田真白_v2pp.ckpt"}
② POST /set_sovits_weights {"weights_path": "...モニカ_倉田真白_v2pp.pth"}
③ POST /tts                （18 个参数，见 spec/gsv-api.md）
```

①② 每次进程启动后做一次即可；③ 每次合成都要带参考音频路径 + 参考文本。
**顺序错了会输出别人的声音**（实测踩过）。

## 4. 参考音频怎么选

- 用**日语**、**她本人的声线**、**5~10 秒**、情绪中性偏轻的句子；
- `ref_audio_path` 和 `prompt_text` 必须**逐字对应**（`prompt_text` 就是那条音频里说的话）；
- `prompt_lang` / `text_lang` 都是 `ja`；
- 当前默认那条（`gsv-provider.json` 里的）是：
  `なんだか、のど自慢大会のステージは、普段のライブで歌う時と会場の雰囲気が全然違ったっていうか……`

## 5. 18 个参数（本机在用的值）

| 参数 | 值 | 说明 |
|---|---|---|
| `text` | 台词（**日语**） | 中文要先翻译 |
| `text_lang` | `ja` | |
| `ref_audio_path` | 见上 | |
| `prompt_text` | 参考音频的原文 | 必须逐字对应 |
| `prompt_lang` | `ja` | |
| `top_k` | 5 | 越小越稳，越大越活 |
| `top_p` | 1.0 | |
| `temperature` | 1.0 | |
| `text_split_method` | `cut3` | 按标点切句（长句必切，否则吞字） |
| `batch_size` | 1 | |
| `batch_threshold` | 0.75 | |
| `split_bucket` | true | |
| `speed_factor` | 1.0 | 她说话偏慢，1.0 就够 |
| `fragment_interval` | 0.3 | 句间停顿 |
| `streaming_mode` | false | 先整段出，稳定 |
| `seed` | -1 | 每次不同 |
| `parallel_infer` | **false** | 真机实测：短句关掉并行推理首音快约 25%（我们分句 ≤30 字，所以关） |
| `repetition_penalty` | 1.35 | **低了会复读** |

`media_type` 用 `wav`。

## 6. 已知坑

1. **中文直接喂会串味**：她的人设是日本人，音色也是日语训练的 → 必须**先翻成日语**再合成。
   翻译是一次模型调用（约 ¥0.004/条），所以“哪些话要配音”必须先筛（见 `VOICE-POLICY.md`）。
2. **长句要切**：不切会漏字/吞尾音，`cut3` + `fragment_interval=0.3` 是调出来的。
3. **服务没起时不要重试**：直接跳过语音、只发文字，并记一条 skip 日志。
4. **不要每次请求都 load 权重**：①② 只在启动后做一次，否则每次合成多等好几秒。
