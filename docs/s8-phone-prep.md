# S8 手机真机联调准备指南（`com.bandori.pet` ↔ MashiroPet）

> 面向 Batch 2/3 真机联调：在不动桌面主流程、不占用显卡显存（TTS/Live2D 可先不启）的情况下，
> 用独立测试台 `tools/s8_probe.py` 与现有 Android APK（`com.bandori.pet`）跑通配对、WSS、聊天流式与 BPAT 语音出声。

---

## 1. 生态定位与职责对照（GitHub & 原版核对）

参照 `HELPMEEADICE/BANDORI-PET-REV`（桌面端）与 `HELPMEEADICE/BANDORI-PET-Android`（`com.bandori.pet`，Kotlin Compose + OpenGL ES + LuaJIT/Rust）以及 `docs/review-S1.md` 对 `companion_server.py` 的逐行核对：

| 端 | 本机/离线模式 | 桌面伴游模式（S8 连 PC） |
|---|---|---|
| **PC（MashiroPet host）** | 桌面桌宠 + 对话 + 记忆 + TTS | 仍是权威中心：模型/动作/表情/口型、历史 DB、记忆抽取、LLM 与 TTS 合成全部在 PC |
| **手机（`com.bandori.pet`）** | 手机自备模型与本地渲染 | **只作聊天窗 + 麦克风 + 喇叭**（桌面模式下手机不渲染 Live2D，PC 无需模型分发端点） |

---

## 2. 四项依赖与测试台自检

Batch 2 安装依赖后（`aiohttp`、`cryptography`、`zeroconf`、`qrcode`），先运行只读环境自检：

```powershell
cd D:\MashiroPet
.\.venv\Scripts\python.exe -X utf8 tools\s8_probe.py --check --qr-ascii
```

核对输出：
- `可选依赖状态` 中 `aiohttp`、`cryptography` 为 `True`（启动 WSS 必需）；`zeroconf`、`qrcode` 建议 `True`；
- `局域网 IPv4` 包含电脑与手机同一 Wi-Fi/局域网网段地址（如 `192.168.x.x`，非 `127.0.0.1`）；
- `端口检测` 显示 `TCP 0.0.0.0:38474 可绑定`。

---

## 3. Windows 网络与防火墙放行

手机与电脑必须处于**同一局域网**（关闭 AP 隔离 / 访客 Wi-Fi；Windows 网络配置设为「专用网络」）：

1. **放行 WSS 端口 TCP `38474`（必须）**（管理员 PowerShell）：
   ```powershell
   New-NetFirewallRule -DisplayName "MashiroPet Companion WSS 38474" -Direction Inbound -Protocol TCP -LocalPort 38474 -Action Allow -Profile Private
   ```
2. **放行 mDNS UDP `5353`（可选，尽力发现）**：
   Windows Defender 防火墙/企业策略常拦截 UDP `5353` 组播；**mDNS 仅作尽力发现，正式联调以扫码或手输为主**，mDNS 不通不阻塞配对。
3. **验证手机可达性**：在手机浏览器或工具（或另一台设备）确认局域网路由可达 `PC_IP:38474`。

---

## 4. 启动 `tools/s8_probe.py` 联调测试台

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\s8_probe.py --port 38474 --bpat-format stream26
```

启动后会打印：
- `WSS 地址` 与 `hosts` 列表；
- `pinSha256`（EC P-256 SPKI 指纹）；
- 完整配对字符串 `bandoripet://pair?data=...`（120s 有效、一次性、仅存 SHA-256）；
- 终端 ASCII 二维码（纠错 M、留白 4 模块、白底黑码不反色）。

**二维码与手输兜底规范**：
- 若终端字体行距导致手机 ML Kit 扫不出终端 ASCII 码，可直接启动 PySide6 配对窗（`host/ui/pairing.py`）展示高清 `QPixmap` 二维码，或把终端打印的完整 `bandoripet://pair?data=...` 发到手机粘贴；
- 若 token 超过 120 秒过期或 60 秒内输错超 5 次被限速，在测试台输入 `/qr` 刷新一次性配对码（限速 60s 后自动解除）。

**测试台交互指令**：
- `/qr`：刷新并打印新配对二维码与 URI；
- `/tts [文本]`：主动向已连手机推送一段 48 kHz 合成提示音（走 `tts.started` → `BPAT` → `tts.finished`）；
- `/stop`：下发 `tts.stopped` 并中断在途 BPAT 帧（测试打断清队列）；
- `/bpat stream26|len8`：运行时切换 BPAT 帧头格式（`stream26` 26B 原版头 vs `len8` 8B 简化头）；
- `/devices`：查看在线与已持久化设备列表；
- `/quit`：优雅停服。

---

## 5. BPAT 双格式说明（26B 默认 vs 8B 兼容）

| 格式键 (`bpat_format`) | 帧头结构 | 来源依据 |
|---|---|---|
| `stream26`（**默认**） | `b"BPAT\x01\x01" + 16B streamId + >I seq + <=32768B PCM s16le`（26 字节头） | 原版 `companion_server.py:390-398`（`review-S1.md` Q1/Q8 核对） |
| `len8` | `b"BPAT" + >I len + PCM s16le`（8 字节头） | `ARCHITECTURE.md` §18.2 简化规格 |

发送保障：
- 多帧推流默认启用轻量帧间节流（`bpat_pace_s=0.012`s），防止短音频突发把手机 WS 接收缓冲塞满；
- 打断时先终止后续 BPAT 帧并补发 `tts.finished(interrupted=True)`，再发 `tts.stopped`，确保 `tts.finished` 永远落在全部 BPAT 帧之后。
- 若 `stream26` 下手机端有日志提示帧头长度 mismatch，立即在测试台执行 `/bpat len8` 即可秒级切换验证。

---

## 6. 手机端日志抓取与排障（`adb logcat`）

手机开启「开发者选项 → USB 调试」连电脑后：

```powershell
adb logcat -c
adb logcat | findstr -i bandori
```

常见定位顺序：
1. **扫完没反应 / 连不上**：先查同一 Wi-Fi、Windows 专用网络防火墙 38474、再看 `adb logcat` 是否有 TLS `pinSha256` 校验失败或连接超时；
2. **401 / 配对失败**：token 120s 过期或同 IP 60s 内尝试超 5 次（`/qr` 刷新并等 60s）；
3. **WS 连上但没聊天**：看测试台控制台是否收到 `state.get` / `chat.send`；
4. **收到 `tts.started` 但手机不出声**：检查手机媒体音量、确认 `tts.started` 的 `sampleRate=48000` / `channels=1` / `encoding=pcm_s16le`，并尝试 `/bpat len8` 与 `/bpat stream26` 对比；
5. **重连失败**：确认手机重连请求带了 `X-Bandori-Device` + `Authorization: Bearer <credential>`（且设备未被吊销）。

---

## 7. 12 步分阶段真机验收表

| 阶段 | 验收项 | 期望结果 | 实测记录 |
|---|---|---|---|
| 1 | 离线自检 | `tools/s8_probe.py --check` 输出合法 LAN IP、`pinSha256`、端口可绑定 | ☐ |
| 2 | 网络/防火墙 | PC 启动 `s8_probe.py`，手机局域网可达 `PC_IP:38474` | ☐ |
| 3 | 二维码/手输配对 | 手机扫码（或粘贴 `bandoripet://pair?data=...`）通过 `pinSha256` TLS 钉扎，换回 `credential` | ☐ |
| 4 | 握手与首屏 | WS 建连收到 `session.hello`；手机发 `state.get` 拿到会话与消息列表 | ☐ |
| 5 | 历史列表 | 手机拉取 `history.list` / `history.messages` 正常显示 | ☐ |
| 6 | 流式对话 | 手机发 `chat.send` → 收到流式 `generation.delta` 与最终 `state.changed` | ☐ |
| 7 | 语音推流 (`stream26`) | 收到 `tts.started` → 多帧 `BPAT` → `tts.finished`，手机清晰播完 48 kHz 提示音 | ☐ |
| 8 | 打断停播 | 推流中手机点停止 / 发 `chat.stop` → 手机停声并清队列（`tts.finished` 后接 `tts.stopped`） | ☐ |
| 9 | 语音重播 | 手机触发 `tts.replay` → 仅手机端重新播出一遍音频 | ☐ |
| 10 | 断线重连 | 杀掉/切后台手机 App 再重开 → 携带 `X-Bandori-Device` + `Bearer` 自动重连并补 `state.get`，无需重扫码 | ☐ |
| 11 | Origin 403 | 用浏览器/脚本带 `Origin` 头请求 `/v1/ws` → 返回 HTTP 403 | ☐ |
| 12 | 凭证吊销 | 服务端吊销设备 → 活跃 WS 以 4003 断开，原 `credential` 重连返回 401 | ☐ |
