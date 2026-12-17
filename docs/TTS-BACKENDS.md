# TTS 后端与设置窗接入

MashiroPet 的「说」支持三种 TTS 后端，配置在 `config.json` 的 `tts` 段。
**公开包默认后端是 `irodori-v5`（Irodori-TTS v5 官方 OpenAI 兼容服务，默认 `http://127.0.0.1:8088`）**；
用户可在设置窗切回 Irodori v4 或 GPT-SoVITS。

## 三后端对照

| backend | 设置窗显示 | 默认地址 | 测试连接（只探活） | 说明 |
|---|---|---|---|---|
| `irodori-v5`（默认） | Irodori v5 · 8088 | `http://127.0.0.1:8088` | `GET /health`：`status == "ok"` 且 `runtime.loaded == true` | OpenAI 兼容服务；模型 `mashiro_v5_lora1500`（LoRA 已合并），bf16；**只支持日语**；默认整段合成；**不依赖 `voices.json`** |
| `irodori` | Irodori v4 · 9881 | `http://127.0.0.1:9881` | `GET /health`：`ok == true` | Irodori v4 本机工作副本（自定义协议 `POST /tts`），合并 LoRA 单文件模型；**不依赖 `voices.json`** |
| `gsv` | GPT-SoVITS · 9880 | `http://127.0.0.1:9880` | `GET /`：**任何 HTTP 响应都算在**（与 `GsvClient` 探针一致） | GPT-SoVITS `api_v2.py`；需要 `resources/tts/voices.json`（权重/参考音频） |

- v5 的 `style_caption` 默认 `落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう`
  （`tts.style_caption`，设置窗也可改；训练口径见 `D:\Irodori-TTS-5\USAGE_V5.md` §5）。
- v5 的 8088 与 v4 的 9881 **不要同时开**（8 GB 显存顶不住）。
- 后端在 host 启动时装配。改 `tts.backend` / `tts.endpoint` / `tts.style_caption` 后需**重启 MashiroPet**；
  设置窗会保存到 `config.json` 并标「需重启」。若手工改配置导致 backend 与 endpoint 明显不匹配
  （如 `irodori-v5` 却用 9880、`gsv` 却用 8088/9881），启动装配时会按该后端默认端口纠正并记 WARNING
  （**不修改** `config.json`）。

## 设置窗里切换与测试连接

1. 托盘菜单 / 聊天窗打开「设置」→ 左侧「语音」页。
2. 「TTS 引擎」下拉选择 `gsv` / `irodori` / `irodori-v5`；旁边是「TTS 服务地址」与「风格描述（style_caption）」。
3. 切换引擎时，若服务地址为空或仍是任一后端的默认地址（9880 / 9881 / 8088），会自动填成新后端默认地址；
   手工填写的自定义地址会保留，不会被覆盖。
4. 点 TTS 字段下方的「**测试连接**」：
   - 只做 **GET 探活**（v5/v4 请求 `/health`，GSV 请求 `/`），**不加载模型、不启动任何服务**；
   - 后台线程执行，连接/读取超时 2.5 秒，不阻塞界面；
   - 结果直接显示在按钮旁（成功/失败原因），**不弹窗**；
   - v5 服务在但模型没加载完时显示「服务在，但模型还没加载完」；
   - GSV 只要 HTTP 服务有响应（含 404）就认为在线。
5. 点「保存」写入 `config.json`（仍走设置窗事务保存路径）；重启后生效。

> 想用离线工具改配置（不加载模型、不占显存）仍可用 `tools/switch_tts.py`，见下文。
> 设置窗只提交本次改动的键（经 UiBridge 事务写盘），不会整段覆盖 `config.json`；
> 默认值只影响未写该键的新配置/回退。

## 用户自备 Irodori v5 服务（默认后端）

本仓库与便携包**不包含** Irodori v5 的模型/服务端代码；需要用户自备。`IrodoriV5Client` 与 `IrodoriClient` 已与 GSV 的 `resources/tts/voices.json` 彻底解耦，**公开包即使不含 `voices.json` 也可正常完成客户端装配、`prepare()` 与 `/health` 探活**（`voices.json` 仅 `gsv` 后端需要）。参考本机
`D:\Irodori-TTS-5\USAGE_V5.md`（要点如下，不复制全文）：

- **服务端**：Aratako/Irodori-TTS-Server（MIT，仅支持 Irodori-TTS v5），OpenAI 兼容，
  默认监听 `127.0.0.1:8088`，提供 `GET /health` 与 `POST /v1/audio/speech`。
- **模型**：`mashiro_v5_lora1500`（LoRA 1500 步已合并），`model.safetensors` 约 **4.75 GB**，
  分词器目录必须与它放在一起；编解码器 `Semantic-DACVAE-Japanese-32dim/weights.pth` 约 **410 MB**，
  必须给本地路径（默认值会联网下载）。参考音 `mashiro`（如 `voices/mashiro.wav` + `voices/voices.json`）。
- **精度/显存**：服务端用 **bf16**（`IRODORI_MODEL_PRECISION=bf16`、`IRODORI_CODEC_PRECISION=bf16`），
  8 GB 显存约占用 2.7 GB；不要用 fp32，别同时跑其它 GPU 任务。首次加载模型约 30–70 秒。
- **语言**：v5 **只支持日语**；`style_caption` 用日文关键词串（训练口径见 USAGE §5）。
- **模型分发（统一分卷包）**：模型文件很大，**不进 git、不放进本仓库**；通过 GitHub Release 分卷压缩包（单卷 `<= 2 GB`）统一打包 `mashiro_v5_lora1500/`（含 `tokenizer/`）、`Semantic-DACVAE-Japanese-32dim/weights.pth` 与 `voices/`（`mashiro.wav` + `voices.json`）。下载全部 `.7z.001/.002/...` 校验 `SHA256SUMS.txt` 后，可在 `1-启动与设置.cmd` 向导第 3 步一键调用 7-Zip 解压导入，或手动用 7-Zip 解压到 `resources\tts\irodori-v5\`。
- **⚠ 严禁误下旧版 `Release v4`**：上游 `Aratako/Irodori-TTS` 仓库 Releases 页面挂的 `v4` 是旧架构源码归档（不含 v5 代码、不含 `8088` HTTP 服务端、也不含 `.venv` 虚拟环境），**无法加载真白 v5 模型**。若误拖入旧版 v4 目录或未装 `.venv` 的纯源码目录，脚本与向导均会精准拦截并提示：`检测到旧版 v4 / 未安装虚拟环境，v5 模型需要 Irodori-TTS-Server`。
- **一键全自动安装服务端 + 自动配套启动（强烈推荐，零命令行）**：
  在启动向导第 4 步点击 **「🚀 一键安装 / 启动语音服务」**，或直接双击根目录 **`3-启动语音.cmd`**（源码目录为 `start-tts.cmd`，底层调用 `start-irodori-v5.ps1`）：
  - **免预装 Python / Git 全自动代装**：当本机未检测到可用的 `Irodori-TTS-Server` 时，直接按 **回车** 确认即可由脚本自动从国内镜像下载便携版 `uv.exe` 与 `MinGit`，自动拉取官方 `Aratako/Irodori-TTS-Server`（自动附带最新版 v5 `Irodori-TTS`），自动根据显卡安装 `--extra cu128`（NVIDIA GPU，`bf16`）或 `--extra cpu` 独立虚拟环境；
  - **中国大陆网络优化（国内镜像 + 代理自动识别）**：PyTorch（约 2.8 GB）、Python 3.12 与 PyPI 依赖默认直连**南京大学镜像（`mirror.nju.edu.cn`）与清华 Tuna 镜像**（高速且不消耗代理流量，异常时自动回退官方源）；拉取 GitHub 服务端源码（约 15 MB）时自动识别 Windows 系统代理及常见本机代理端口（`7890` / `7897` / `10808` / `10809`），也支持手填代理地址或在无代理下自动尝试 GitHub 国内加速镜像（全程仅用进程级临时环境变量，不改动用户的全局 `.gitconfig`）；
  - **自动配对与记忆路径**：若已有现成服务端或模型目录，支持自动扫描或拖拽文件夹记住到 `irodori-v5-paths.json`（传 `--reconfigure` 可重新配置或重装）；启动前自动对齐 `config.json` 并探测 `8088/health` 防重复双开。
  - 也可继续使用 `D:\Irodori-TTS-5\启动TTS服务.bat` 手动启动；旧版 GPT-SoVITS 脚本保留为 `start-tts-gsv.cmd`。
- **请求示例**（最小）：
  ```python
  import requests
  r = requests.post("http://127.0.0.1:8088/v1/audio/speech", json={
      "model": "irodori-tts",
      "input": "こんにちは、ましろです。",
      "voice": "mashiro",
      "response_format": "wav",
      "irodori": {"style_caption": "落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう"},
  }, timeout=300)
  r.raise_for_status()
  open("out.wav", "wb").write(r.content)
  ```
- 已知限制：单次生成上限 60 秒；服务端长文本默认按 150 字分块；本机没装 ffmpeg 时只用
  `response_format: "wav"`；默认不鉴权，只监听本机，若对外暴露请按 USAGE §8 自己加鉴权。
- 该模型是个人同人用途素材，版权归原权利方，**不要再次分发/商用**。

其他后端（按需自备）：

- **Irodori v4 (9881)**：本机工作副本服务，`GET /health` 返回 `{"ok": true}`；显存约 5–6 GB，
  与 v5 二选一。启动入口见原来的 `_data\irodori-run` 目录（或自备 v4 服务）。
- **GPT-SoVITS (9880)**：安装 GPT-SoVITS v2/v2Pro 整合包，用 `start-tts.cmd` / `启动语音.cmd`
  拉起 `api_v2.py`；需要导入语音包（`resources/tts/voices.json` 与参考音频/权重）。

## 情绪 + 台词 → style_caption（v5）

brain 每轮给出 13 个情绪之一（`host/brain/emotion.py::EMOTIONS`），映射为 v5 的日文 `style_caption`
（词表严格取自 `USAGE_V5.md §5`），并**按本回合台词**补「语气 / 语流」；通过 `SpeakRequest.style_caption`
发到 `/v1/audio/speech`，日志 `[voice] 情绪 → style_caption：…`。映射与规则在
[host/voice/style_caption.py](<host/voice/style_caption.py>)，依据炼模型会话的审阅
`_data/tts-emotion-mapping-handoff/TRAINING-REVIEW.md`：

| 情绪 | 基础 caption |
|---|---|
| happy / excited | 嬉しそうな、やや早口、大きめの声、抑揚ゆたか |
| soft | 優しい、ゆっくりめ、控えめな音量、抑揚はふつう |
| shy | 照れた、ゆっくりめ、控えめな音量、抑揚ゆたか |
| angry | 怒った、やや早口、大きめの声、抑揚ゆたか |
| annoyed | 落ち着いた、ふつうの速さ、中くらいの音量、抑揚はひかえめ |
| sad | 悲しげな、ゆっくりめ、中くらいの音量、抑揚はひかえめ |
| hurt | 悲しげな、ゆっくりめ、控えめな音量、抑揚はひかえめ |
| concerned | 心配そうな、ふつうの速さ、中くらいの音量、抑揚はひかえめ |
| thoughtful | 落ち着いた、ゆっくりめ、控えめな音量、抑揚はふつう |
| surprised | 驚いた、ゆっくりめ、控えめな音量、抑揚ゆたか |
| tired | 疲れた様子、悲しげな、ゆっくりめ、控えめな音量 |
| calm（及未知/空） | 落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう |

按文本自动补（顺序固定：独白 → 情绪词 → 口吃 → 语速 → 音量 → 语调 → 疑问/感叹）：

- 整句被「」/（）包裹 → 句首加 `心の中のつぶやき`；
- 只有台词真的结巴（`えっと`、`か、…` 等）才加 `口ごもりがちな`（不再固定绑在 shy/hurt 上）；
- 句末是 `?` / `？` → 末尾 `語尾を上げて`；`!` / `！` → `感嘆を込めて`。

其他：`excited` 改用 `嬉しそうな`（`楽しげな` 在训练里是「笑」的用词）；`calm` 的「落ち着いた」保留；
`tts.style_caption`（设置窗文本框）是**回落值**（情绪未知/为空时）；v5 下 `speed` 固定 1.0，
语速主交给 caption（避免与 `emotion.tts_rate` 叠乘）。
## 离线切换工具（不加载模型、不占显存）

```powershell
# 看当前
.\.venv\Scripts\python.exe tools\switch_tts.py

# 切到 irodori v4
.\.venv\Scripts\python.exe tools\switch_tts.py --backend irodori --endpoint http://127.0.0.1:9881

# 切回 GSV
.\.venv\Scripts\python.exe tools\switch_tts.py --backend gsv --endpoint http://127.0.0.1:9880

# 回到上一次设置 / 看历史
.\.venv\Scripts\python.exe tools\switch_tts.py --rollback
.\.venv\Scripts\python.exe tools\switch_tts.py --history
```

- 每次写盘前备份为 `config.json.bak-switch`；
- 历史追加到 `_data/tts-switch-history.jsonl`（含 before/after）；
- **切换后需要重启 MashiroPet**（TTS 后端在启动时装配）。

## 后续（未实现）

- `irodori` 服务不可用时自动回退到 GSV（现在只是降级为纯文字）；
- 把台词里的情绪 emoji（`😊😭⏸️`）透传给 irodori；
- 设置窗里的 TTS 连接测试不包含鉴权键（当前仅本机无鉴权服务）；
- 用设置窗直接管理/启动 TTS 服务（本窗只探活，不启动任何服务）。

---

## 语音磁盘缓存与聊天窗重播

- **缓存路径**：`<app_root>/data/tts_cache/`（`<key>.wav` + `index.json`），键由 `(backend, voice, style_caption, speed, text)` 的 SHA-256 摘要生成；只在整段合成未被中途打断时原子写入。
- **聊天窗重播**：每条已发声的助手消息（含主动对话）末尾会显示 `▶` 按钮，也可在消息上右键选择「重播语音」。重播时会先打断当前正在播放的语音，命中缓存则直接通过现有播放器播放（保留桌宠口型帧与静音开关），未命中且 TTS 服务在线时自动重新合成并缓存。
- **清理策略**：
  - 自动过期：`voice.cache.enabled`（默认 `true`）、`voice.cache.retention_days`（默认 `7` 天，`0` 表示不自动过期）；启动时及每隔 6 小时在后台线程清理过期条目。
  - 手动清理：设置窗 →「语音」页显示当前缓存条数与占用大小，点击「清除语音缓存」并确认即可清空。
