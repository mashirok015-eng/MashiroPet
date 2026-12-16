# S8 双端 / 手机伴游（Companion）设计说明

> 对应架构基线：`docs/ARCHITECTURE.md` §18（Android APK `com.bandori.pet` 实证协议）。
> 本轮为 Batch 1（独立后端模块 + 配对 UI + 离线自证）；`shared/config.py`、`requirements.txt`、
> `host/integrate.py`、`host/ui/app.py` 的接线留待 Batch 2 由首脑统一合入。

---

## 1. 模块布局与依赖守卫

| 文件 | 职责 | 外部依赖 |
|---|---|---|
| `host/companion/__init__.py` | 公开符号导出与 `dependency_status()` 探测 | 无（纯标准库） |
| `host/companion/protocol.py` | `bandoripet://pair` URI、mDNS TXT、JSON 请求/响应/事件编解码、Origin 403 判定 | 无（纯标准库） |
| `host/companion/security.py` | EC P-256 自签证书持久化、`pinSha256`、120s 一次性配对 token（仅存 sha256 + 5 次/60s 限速）、设备凭证管理 | `cryptography`（延迟导入） |
| `host/companion/audio_bpat.py` | `BPAT` 帧封包/解包、WAV→`PCM s16le` 提取与帧对齐分片、`tts_routing` 路由判定 | 无（纯标准库） |
| `host/companion/server.py` | `CompanionService`（`aiohttp` WSS 服务 + `zeroconf` mDNS 广播 + 回调桥接） | `aiohttp` / `cryptography` / `zeroconf`（延迟/可选导入） |
| `host/ui/pairing.py` | PySide6 非模态配对二维码弹窗（遵循 `tokens.py`） | `PySide6`、`qrcode`（可选导入，缺省降级文本 URI） |
| `tools/s8_probe.py` | 独立真机联调测试台 CLI（支持 `--check` 自检、打印配对二维码/URI、10 方法内存模拟、48 kHz 提示音 BPAT 试推、`stream26`/`len8` 运行时切换） | 无强制新增（WSS 启动需 `aiohttp`+`cryptography`） |
| `docs/s8-phone-prep.md` | S8 手机真机联调准备指南（防火墙、扫码/手输、`adb logcat`、12 步验收表） | — |
| `tests/test_companion_s8.py` | 纯离线自证测试（无可选依赖时全量跑通纯协议/安全/BPAT/UI 降级；已装时顺带覆测 TLS/WSS） | 无强制新增 |

**守卫约定**：4 个新增可选依赖（`aiohttp`、`cryptography`、`zeroconf`、`qrcode`）均只在具体方法被调用时导入；未安装时：
- `import host` / `import host.companion` 永不报错；
- `security.ensure_tls_identity()` / `server.start()` 抛出带明确 `pip install` 提示的 `CompanionDependencyError`；
- `zeroconf` 缺失或系统禁用组播时 `MdnsAdvertiser.start()` 记 warning 后优雅跳过，不影响二维码扫码配对；
- `qrcode` 缺失时 `PairingDialog` 自动切到文本 URI 降级卡片并保留一键复制链接功能。

---

## 2. 协议实现细节（对齐 `ARCHITECTURE.md` §18）

### 2.1 发现与配对

1. **mDNS 发现**：
   - 类型：`_bandoripet._tcp.local.`
   - TXT：`{"instance": instanceId, "name": deviceName, "v": "1"}`
   - `zeroconf` 注册/注销在 `asyncio.to_thread()` 中执行，避免阻塞事件循环。
2. **二维码配对 URI**：
   - 格式：`bandoripet://pair?data=<b64url_nopad(json)>`
   - JSON 字段：`v`（1）、`instanceId`、`name`、`hosts[]`、`port`（默认 38474）、`pinSha256`、`token`、`expiresAt`
3. **一次性 Token 与限速**：
   - `PairingTokenManager.issue()` 生成随机 token 并**仅在内存中保留 `sha256(token)`**，TTL 默认 `120s`；
   - `verify_and_consume()` 对同一来源 IP 实行滑动窗口 **5 次 / 60 秒** 限速，使用 `hmac.compare_digest` 常量时间比对，命中即置 `used=True`。

### 2.2 TLS、鉴权与 WS 信封

- **TLS 证书**：EC P-256（`SECP256R1`）自签 10 年证书，持久化于 `<identity_dir>/{cert.pem,key.pem}`，最低 TLS 1.2；`pinSha256 = base64(sha256(SPKI DER))`。
- **Origin 防护**：任何带非空 `Origin` 头的 HTTP `/v1/pair`、`/health` 或 WS `/v1/ws` 请求直接返回 **403 Forbidden**（拦截浏览器跨站 WebSocket 劫持）。
- **设备凭证**：配对成功通过 `POST /v1/pair`（或带一次性 token 建连 `/v1/ws`）签发 `deviceId` 与 `credential`；服务端仅持久化 `sha256(credential)` 于 `devices.json`。后续重连携带 `X-Bandori-Device` + `Authorization: Bearer <credential>`。支持单设备淘汰（`max_devices=1`）与主动吊销（`4003` 关闭活跃连接）。
- **JSON 信封**：
  - 请求：`{v: 1, id: str(<=128), method: str(<=80), params: dict}`
  - 响应：`{v: 1, id, ok: true, result}` / `{v: 1, id, ok: false, error: {code, message}}`
  - 事件：`{v: 1, seq, event, data}`
- **支持方法（10 个）**：`state.get`、`history.list`、`history.messages`、`chat.select`、`chat.new`、`chat.send`、`chat.stop`、`chat.retry`、`history.delete_conversation`、`tts.replay`。

---

## 3. BPAT 音频帧与 V5 整段 TTS 分流对接

### 3.1 BPAT 帧封包与 WAV 提取

- **权威默认格式（`bpat_format="stream26"`）**：对照 `docs/review-S1.md`（原版 `companion_server.py:390-398`），默认使用 26 字节头：
  ```text
  b"BPAT\x01\x01" (6B) + streamId (16B) + struct.pack(">I", seq) (4B) + PCM s16le (<=32768B)
  ```
  其中 `seq = chunkSequence * 100000 + frameIndex`；`chunkSequence == 0` 前先发 `tts.started`。
- **简化兼容格式（`bpat_format="len8"`）**：对应 `docs/ARCHITECTURE.md` §18.2 的 8 字节头：
  ```text
  b"BPAT" (4B) + struct.pack(">I", len(pcm_s16le)) (4B) + PCM s16le
  ```
  可通过 `CompanionConfig.bpat_format` 或联调测试台 `/bpat stream26|len8` 动态切换。
- **轻节流与打断时序**：`emit_tts_wav()` 支持帧间轻节流（默认 `bpat_pace_s=0.012`s，防止 WS 发送缓冲积压），并在单设备 `asyncio.Lock` 内确保 `tts.started` → `BPAT`×N → `tts.finished` 连续发送；调用 `emit_tts_stopped()` 时递增代际立即终止在途 BPAT 帧，先补发 `tts.finished(interrupted=True)` 后再发 `tts.stopped`。
- **V5 48 kHz WAV 处理**：Irodori-TTS v5 不分句整段返回 WAV（通常为 48 kHz）。`extract_pcm_s16le_from_wav()` 纯标准库解析 RIFF/WAVE 分块，兼容 PCM 8/16/24/32-bit、IEEE float 32/64-bit 及 `WAVE_FORMAT_EXTENSIBLE`，并按 `2 * channels` 样本帧边界分片（默认每帧上限 32 KiB，约 341 ms @ 48 kHz mono）。

### 3.2 与 `host/voice/service_speak.py` + `host/integrate.py` 的音频分流

按 `companion.tts_routing`（`resolve_tts_routing`）决定桌面端与手机端行为：

| `tts_routing` | 对话发起端 (`origin`) | 手机已连接 | 桌面播放器 (`Player`) | 手机端 (`CompanionService`) |
|---|---|---|---|---|
| `origin`（默认） | `desktop` | 否 / 是 | 正常出声 + 口型 | 不推音频 |
| `origin` | `companion` | 是 | **静音运行（null sink）**：口型 `LipFrame` / `SpeakStart` / `SpeakEnd` 照发桌面 Live2D | 推 `tts.started` + `BPAT` + `tts.finished` |
| `both` | 任意 | 是 | 正常出声 + 口型 | 同步推 `tts.started` + `BPAT` + `tts.finished` |
| `both` | 任意 | 否 | 正常出声 + 口型 | 不推音频 |
| 任意 | `tts.replay` | 是 | 不播放 | 仅推请求端手机（恒为 `origin`） |

**与 V5 整段合成的配合**：
V5 后端（`IrodoriV5SpeakBackend`）在 `host/integrate.py::_speak_reply` 中走整段单 `SpeakRequest`（`speak_batch([req])`）。Batch 2 接线时建议在 `service_speak` 合成完 `wav` 字节后通过轻量回调（如 `on_wav_ready(utterance_id, text, wav_bytes)`）把原始 WAV 字节交给 `Integration`，再由 `Integration` 根据当前回合的 `origin` 与 `companion.tts_routing`：
1. 若 `decision.play_desktop == False`（手机发起 + `origin`），在本次播放前临时让本地 `player.mute = True`（播完恢复），保证桌面 Live2D 仍收到精准时基的 `LipFrame` 而扬声器不重复出声；
2. 若 `decision.send_companion == True`，异步调度 `companion.emit_tts_wav(wav_bytes, utterance_id=..., text=...)`。

---

## 4. Batch 2 接线说明（供首脑合入受控文件）

> 以下改动**不在本轮写入范围**，由首脑在 Batch 2 统一编辑并提交。

### 4.1 `requirements.txt`

追加双端可选/标准依赖分组：

```text
# ---- M6 双端伴游（S8） ----
aiohttp>=3.9
cryptography>=42
zeroconf>=0.131
qrcode>=7.4
```

### 4.2 `shared/config.py`

在 `DEFAULTS` 字典中增加 `companion` 组（**默认 `enabled=False`，保证未启用时零端口监听**）：

```python
"companion": {
    "enabled": False,
    "host": "0.0.0.0",
    "port": 38474,
    "device_name": "MashiroPet Desktop",
    "mdns": True,
    "pairing_ttl_s": 120,
    "max_devices": 1,
    "tts_routing": "origin",       # "origin" | "both"
    "bpat_format": "stream26",     # "stream26" (26B 原版头) | "len8" (8B 简化头)
    "bpat_chunk_bytes": 32768,
    "bpat_pace_s": 0.012,
    "identity_dir": "_data/companion",
},
```

### 4.3 `host/integrate.py`

1. **初始化与启停**：
   - 在 `Integration.__init__` 初始化 `self.companion: CompanionService | None = None` 与当前回合来源追踪 `self._turn_origin = "desktop"`；
   - 在 `Integration.run()` 中（`_build_brain()` 之后），若 `cfg.get("companion.enabled", False)` 为真：构造 `CompanionConfig.from_config(self.cfg)` 与 `CompanionCallbacks(...)`，调用 `await self.companion.start()`（缺失依赖或端口冲突仅记 warning 降级，不阻断桌面端）；
   - 在 `Integration._shutdown()` 中增加 `if self.companion is not None: await self.companion.stop()`。
2. **回调桥接（`CompanionCallbacks`）**：
   - `state_get` / `history_list` / `history_messages` / `history_delete_conversation`：委派 `self.brain.db` 只读/会话管理查询；
   - `chat.new`：调用 `await self.start_new_conversation()`；
   - `chat.select`：切换当前 `conv_id`（需后续配合 `Brain` 会话选择或返回当前默认会话）；
   - `chat.send`：投递用户输入并标记本轮 `origin="companion"`，流式期间向 `companion.emit_generation_delta(...)` 推增量；
   - `chat.stop`：调用 `await self._interrupt_active("companion chat.stop")`；
   - `chat.retry` / `tts.replay`：重跑末轮或按最近一次缓存 WAV 调 `companion.emit_tts_wav(...)`。

### 4.4 `host/ui/app.py` / `host/ui/tray.py`（可选 UI 接线）

- 参考 `settings_opener` / `memory_opener` 模式，在 `TrayController` 注入 `pairing_opener`，点击「手机伴游配对…」时向 `Integration` 取 `companion.get_pairing_bundle()` 并调用 `host.ui.pairing.open_pairing_dialog(...)`。
