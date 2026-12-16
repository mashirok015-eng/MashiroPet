# MashiroPet 使用说明（便携版）

> 不需要安装 Python，不需要命令行。照着下面做一次；以后双击 **`1-启动与设置.cmd`**、点绿色按钮即可。
> 解压建议用 **7-Zip**（个别解压工具会误报 CRC，7-Zip 正常）。

## 文件是干什么的（先看这个）

**你只需要双击 `.cmd`，三个 `.exe` 是窗口/系统自动调用的程序，不用直接点。**

| 双击这个 | 作用 |
|---|---|
| `1-启动与设置.cmd` | 打开设置/启动窗口。第一次按 1→5 配置；**以后直接点绿色「启动桌宠」按钮**（会自动关旧实例再启动） |
| `3-启动语音.cmd` | 自动配套并启动 **Irodori-TTS v5（`127.0.0.1:8088`）** 语音服务（自动识别模型包与本机 Irodori 引擎，首次找不到可拖拽文件夹一次记住；窗口别关） |
| `4-换API.cmd` | 只换 API Key（不用重开设置窗口） |

> **默认 TTS 说明**：当前版本默认语音后端为 **Irodori-TTS v5（`irodori-v5`，端口 `127.0.0.1:8088`）**；若暂未部署语音服务，仍可先以**纯文字模式**启动和聊天。三套语音后端（Irodori v5 / Irodori v4 / GPT-SoVITS）的详细配置与切换方式见包内 **`TTS-BACKENDS.md`**（或仓库 `docs/TTS-BACKENDS.md`）。

| 不直接点的文件 | 实际作用 |
|---|---|
| `MashiroPet.exe` | 主程序（桌宠本体），由启动窗口拉起 |
| `MashiroPetPet.exe` | 渲染子进程（画人物），主程序自动拉起；不要单独点 |
| `MashiroPetSetup.exe` | 设置/启动窗口，由 `1-启动与设置.cmd` 打开 |

## 第一次：双击 `1-启动与设置.cmd`

窗口里从上到下 5 步，每步做完会显示 ✅（内容可滚动，绿色启动按钮固定在底部）：

1. **填 API Key**：打开 `platform.deepseek.com` → `API keys` → `创建` → 复制 `sk-…` 粘贴 → **保存并测试**，看到"连接成功"。
   分享文件夹/换电脑前，点旁边的 **「清空已保存的 key」**；发布 zip 本身不含 key。
2. **导入模型**：点 **选择模型包并导入…**，选 `mashiro-models-1.1.0.modelpkg.zip`。完成后显示"74 套服装"。
3. **导入语音包（仅改用 GPT-SoVITS 时需要；用默认 Irodori v5 可跳过）**：点 **选择语音包并导入…**，选 `mashiro-voice-1.0.0.voicepkg.zip`。
   导入后真白的语音权重和参考音频会自动放好，GPT-SoVITS 启动时自动加载，不用手动复制。
4. **语音输出（可选）**：
   - **方案 A：默认 Irodori-TTS v5（`127.0.0.1:8088`，推荐）**：
     无需导入 GSV 语音包。将 Release 的统一分卷包（`mashiro-irodori-v5-*.7z.001/.002/...`，含 `mashiro_v5_lora1500/`、`Semantic-DACVAE-Japanese-32dim/weights.pth` 与 `voices/`）用 7-Zip 解压到便携包内 `resources\tts\irodori-v5\`（或任意目录），并自备 Irodori-TTS / `Irodori-TTS-Server` 环境；之后直接双击 **`3-启动语音.cmd`**（自动探测模型包与本机 Irodori 目录，首次未扫到时拖入文件夹回车即可记住并自动对齐 `config.json`）。看到 `127.0.0.1:8088` 就绪后，可在设置 →「语音 → TTS 引擎」测试连接。
   - **方案 B：可选 GPT-SoVITS（`127.0.0.1:9880`）**：GPT-SoVITS 只是"发声引擎"，真白的声音来自第 3 步的语音包。
     > **TTS = GSV 服务 + 语音包，两者缺一不可。** 若切换到 `gsv` 后端但只启动了 9880、没做第 3 步导入语音包，
     > 她一样不会出声（设置窗口第 4 步会显示"⚠ 语音包未导入 → TTS 无法工作"）。
     - 整合包官方下载页（**GitHub Releases 里没有整合包，别去那里找**）：
       `https://huggingface.co/lj1995/GPT-SoVITS-windows-package`
       （国内访问不了 HuggingFace 时用镜像 `https://hf-mirror.com/lj1995/GPT-SoVITS-windows-package`）
     - 下载 `v2pro` 的 `.7z` 整合包 → 解压到任意文件夹（例如 `D:\GSV\GPT-SoVITS-v2pro-...`）；
     - **默认会自动找 `D:\GSV\*` 下的 GPT-SoVITS**；装到别处就点 **「我已安装，选择 GPT-SoVITS 文件夹…」** 选一次；
     - 点 **「检查语音服务是否已启动」**：提示"9880 在线"即可。
5. **语音识别（可选，想对她说话才需要）**：
   - **faster-whisper（推荐）**：点 **「下载 faster-whisper 模型…」**（约 480 MB，进度条）→ 选这一项 → **保存识别方式**。
     保存后**直接说话**即可，不需要先喊"真白"。
   - **SenseVoice（高级）**：运行时 `https://github.com/modelscope/FunASR/releases/tag/runtime-llamacpp-v0.2.6`，
     权重 `https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF`、`https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF`；
     下载后点 **导入 SenseVoice 文件夹…**。VAD 模型已随包内置。

最后点底部绿色大按钮 **✅ 启动桌宠**。

## 以后每次使用

1. 要语音输出：
   - **默认 Irodori v5**：先双击 **`3-启动语音.cmd`**（窗口别关，等它显示 `127.0.0.1:8088` 在线）；
   - **若改用 GPT-SoVITS**：运行仓库内 `start-tts-gsv.cmd`（等它显示 `127.0.0.1:9880`）；
   - 没开语音服务也可直接启动，程序会自动降级为纯文字。
2. 双击 **`1-启动与设置.cmd`** → 点绿色 **「✅ 启动桌宠」**（会自动关掉旧实例再启动）。

## 桌面操作

- 左键点她：随机动作；拖动移动；Ctrl+滚轮缩放
- 双击她：打开聊天窗
- 右键她：服装（74 套）/ 置顶 / 记忆库 / 聊天窗 / 退出
- 托盘图标右键：显示聊天窗 / 静音 / 退出（Windows 11 的图标在任务栏右下角 `^` 里）

## 让她记住你（推荐做一次）

右键桌宠 → **记忆库** → 右上角 **「我的信息…」**，写下关于你的信息（称呼、身份、喜好、相处习惯）→ **「保存（让她记住）」**。

- 保存后下一轮对话立即生效，不需要重启；
- 会进入全局人设，每次对话都带上，不受记忆条数上限影响；
- 也可以直接编辑 `resources\characters\仓田真白\用户信息.md`。

## 检查更新（v1.1.0+）

聊天窗右上角点 **「检查更新」**：

1. 查 GitHub 最新 Release；没有新版本会直接提示；
2. 有新版本会显示版本号/说明，确认后下载；
3. 下载完先按 `SHA256SUMS.txt` 校验，再解压到**旧目录旁边的新目录**（旧目录保留）；
4. 自动迁移：`config.json`、聊天/关系库 `data/`、语音包、ASR/SenseVoice/faster-whisper、日志缓存；
5. **不迁移**旧模型包（`resources/models_patched/`）——新版模型包请按第 3 步重新导入；
6. 迁移报告在 `_data\update\update-*.json`；失败会保留现场并提示原因，旧版本目录不会被改动；
7. 完成后可点「是」自动退出旧版并启动新版；也可稍后手动打开新目录。

> 需要联网访问 GitHub；如果公司/代理网络拦截，失败原因会写在报告里。

## 出问题看这里

- 聊天没反应：双击 `1-启动与设置.cmd` 第 1 步重新"保存并测试"（必须看到"连接成功"）
- 说话没反应：第 5 步是否**下载/导入完模型并保存**；确认 `config.json` 里 `wake_word_enabled` 是 `false`
- 点绿色按钮没反应：先看任务栏/托盘是否有旧实例；新版会先自动关旧实例；仍失败把 `_data\logs` 最新的 `run-*.log` 发给开发者
- 设置窗口字发糊：Windows 显示缩放 150%/200% 时，旧版设置窗口会被系统位图拉伸；新版启动时已声明 DPI 感知并按实际 DPI 缩放，请使用重打包后的 `MashiroPetSetup.exe`
- 没有声音：确认设置窗「语音 → TTS 引擎」与正在运行的本机服务一致：
  - **Irodori v5（默认 8088）**：确认 `http://127.0.0.1:8088/health` 返回 `status=ok` 且 `runtime.loaded=true`（详见 `TTS-BACKENDS.md`）；
  - **GPT-SoVITS（9880）**：确认 `3-启动语音.cmd` 窗口开着、第 3 步已导入语音包（第 4 步显示"⚠ 语音包未导入"就先去第 3 步导入）、且 GSV 在 `D:\GSV` 或已手动选择；
  - 语音服务未启动时会自动降级为纯文字对话。
- 日志：`_data\logs\` 里最新的 `run-*.log`

> 模型、语音权重、参考音频都来自 GitHub Release，版权归原权利方，仅限个人同人使用，请勿二次分发。
