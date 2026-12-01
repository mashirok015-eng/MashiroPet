# 桌面 Live2D 电子伴侣 · 架构设计 v1

> 角色：本文件是「控制分支会话」产出的**唯一架构基线**。所有分支会话以它为准；要改架构，先在 `docs/adr/` 加一条 ADR 并通知本会话。
> 状态：**设计定稿，等待开工**。已确认的决策见 §2.3；待你提供的输入见 §16。

---

## 0. 一页看懂

```
┌────────────────────────────── host.exe（主进程 · PySide6 QApplication）──────────────────────────────┐
│                                                                                                      │
│  ui/          托盘 · 设置窗 · 聊天窗 · 头顶气泡（气泡实际由 pet 画，host 只送文本）                        │
│  brain/       LLM 编排：流式解析 · 动作标签 · 情绪 · 人设 · 记忆注入 · 打断                              │
│  voice/       ASR 采集(KWS+VAD) · ASR 客户端 · TTS 客户端 · 播放器 · 口型生成                            │
│  senses/      前台窗口/进程/空闲采样 → 状态分类(gaming/coding/media/idle…)                              │
│  proactive/   规则调度 + 冷却 + 静默时段 + NO_SPEAK → 主动开口                                           │
│  memory/      SQLite：会话历史 · 关系状态 · 长期记忆 · 使用统计                                          │
│  bus/         WebSocket 服务端（127.0.0.1，token），本地总线                                              │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
                    ▲                              │  WebSocket(JSON + 预留二进制)
                    │ pet.ready / hit / error       ▼
┌────────────────────────────── pet.exe（每角色一个 · 纯 QWidget + QOpenGLWidget）──────────────────────┐
│  window/      无边框透明置顶 · 点击穿透命中 · 拖拽 · 多屏位置                                                      │
│  render/      ★移植 BandoriPet 载体层（Live2D-v2-Lua 引擎 + lupa + QOpenGLWidget），不自研引擎                     │
│  act/         动作执行器：模糊匹配 · guard token · 8s 硬清 · 回 idle · 表情保持/恢复                     │
│  lip/         口型：level/form → PARAM_MOUTH_OPEN_Y/FORM（0.55/0.45 低通，180ms 归零）                   │
│  bubble/      头顶气泡（QWidget 子控件，跟随窗口）                                                       │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**一句话数据流**：`麦克风/键盘 → host.voice|ui → host.brain(LLM 流式) → {文字气泡, TTS 分句流式播放+口型, 动作标签, 情绪事件} → bus → pet 执行`。

---

## 1. 目标与非目标

### 1.1 v1 必须做到

| # | 目标 | 验收口径 |
|---|---|---|
| G1 | 桌面透明 Live2D 角色，可拖拽、置顶、不吃任务栏焦点 | 拖动跟手无漂移；点空白能点到桌面图标 |
| G2 | 像素级点击命中，能分辨 head/upper_body/lower_body 并触发对应动作 | 点脸和点手反应不同 |
| G3 | 文本对话（流式），回复带文字气泡 + 动作 + 表情 | 首字 < 1.2 s（视模型） |
| G4 | 语音输出：分句流式 TTS + 口型同步 + 可打断 | 首音 < 1.2 s；打断 < 300 ms 静音 |
| G5 | 语音输入：**常听**（唤醒词可开关）+ 热键，复用你现有 ASR | 唤醒→录音 < 200 ms；说话结束→出字 < 1.5 s |
| G6 | 桌面感知：前台窗口/进程/空闲 → 状态分类 | 「在玩某游戏」判定准确率主观可接受 |
| G7 | 主动开口：分时段 + 冷却 + 静默时段，能说「半夜了快去睡」 | 深夜游戏 30 min 后必有一次合适提醒，且不重复刷屏 |
| G8 | 完整资源库：多角色 × 多套服装，可切换不重启 | 换装 < 2 s（含预取） |
| G9 | 人设沿用 AstrBot 格式 | 换角色只改人设文件 + 配置 |
| G10 | 记忆：关系/长期记忆落库并注入对话 | 隔天能记得昨天说过的事 |

### 1.2 v1 明确不做

- 手机伴游 / 远程接入 / QQ 接入 / 外部程序接入（后置）
- 插件系统（后置；但总线要考虑将来能有第三方消息）
- computer use（截屏 + 鼠标键盘自动化）
- 屏幕截图 + VLM 观察（**用窗口/进程感知替代**，你已明确不选截图）
- 自动更新 / 安装器 / 多语言 UI
- macOS / Linux（只做 Windows 10/11）

---

## 2. 技术选型与决策

### 2.1 选型表

| 层 | 选择 | 备注 |
|---|---|---|
| 语言 | **Python 3.12** | 与 BandoriPet 同构，生态最全 |
| UI | **PySide6 6.x** | 透明窗、托盘、设置窗 |
| Live2D | **直接移植 BandoriPet 的载体层**：`Live2D-v2-Lua`（LuaJIT 引擎）+ `lupa` + `QOpenGLWidget` + 它的 `live2d_lua_adapter_*` / `live2d_widget_base` + PyOpenGL | **不自研引擎**。`Renderer` 接口保留，将来如需闭源/商用可换 `live2d-py` 或 native 插件 |
| 总线 | **WebSocket（localhost）**，JSON 文本 + 预留二进制 | 可调试性优先于极致延迟 |
| ASR | **自建本地**：KWS（sherpa-onnx）+ VAD（silero-vad）+ faster-whisper 转写；`AsrBackend` 接口保留远端实现 | 你没有现成 ASR 服务可复用，v1 必须自带 |
| TTS | **GPT-SoVITS api_v2**（`127.0.0.1:9880`），已拿到完整契约与权重路径、8 条参考音频 | 非流式短句合成（1–3 s/句），靠分句 + 队列保首音 |
| 手机端 | **复用现成 APK**（`com.bandori.pet`，Jetpack Compose + LuaJIT + 同款引擎），host 实现它期望的 companion 协议 | 见 §18：这套协议就是 BandoriPet 的 `companion_server` |
| 播放 | sounddevice（PortAudio），可选 ASIO | |
| 存储 | SQLite（WAL） | 单文件，易备份 |
| 资源库 | 目录形式为主 + 可选 `.zst`（tar.zst + 首成员索引） | |
| 日志/观测 | `logging` + 结构化事件 trace + `--profile` 帧统计 | |

### 2.2 为什么这么选（关键几条）

1. **为什么双进程（host/pet）**：120 fps 的 GL 循环一旦和 LLM 流式解析、SQLite 写、TTS 解码同进程，必然掉帧；且 Live2D 引擎崩了不能带走聊天历史。**代价**是一条总线，值得。
2. **为什么总线用 WebSocket 而不是共享内存**：BandoriPet 用 QSharedMemory 环形队列（延迟 <0.1 ms），代价是要 dump 二进制槽才能调试。我们只有 `LIP` 是 30–60 Hz 的高频消息，WebSocket + 本地环回完全够（<1 ms），换来的是 `wscat` 就能看全链路。
3. **为什么动作用文本标签而不是 tool call**：兼容不支持 tools 的模型；模型在台词里顺手写 `[smile]` 比额外一轮 tool call 便宜且延迟低。代价是要做流式半截标签缓冲 + 模糊匹配兜底。
4. **为什么 ASR 要自建**：你之前没有 ASR 服务可复用（也没接触过），所以 v1 必须自带一条本地链路：KWS 只监听唤醒词（1 MB 模型、CPU <3%），VAD 切句，faster-whisper（`int8`，CPU 可跑；有显卡更快）负责转写。远端 ASR 只作为可选后端。
5. **为什么不自己写引擎**：BandoriPet 的载体层已经把最难的三件事做完了 —— Cubism 2.1/3/5 两套格式的加载与渲染、像素级命中/穿透、动作与表情的时序编排。自研一个能追平它的引擎至少 3–4 周。**项目已确认开源二创，GPL 不再是障碍**（§2.4），所以直接搬。
6. **为什么感知只用窗口/进程/空闲**：判断「在打游戏/在写代码/半夜没睡」只需要 exe 名 + 空闲时长，准确率高、零成本、不碰屏幕内容。

### 2.3 决策记录（ADR 摘要）

| 编号 | 决策 | 理由 | 可逆性 |
|---|---|---|---|
| ADR-001 | host/pet 双进程 | 帧率隔离 + 崩溃隔离 | 低（架构级） |
| ADR-002 | 总线 = WebSocket + JSON，LIP 走「最新值优先」 | 可调试性 | 高 |
| ADR-003 | 动作/表情用 `[tag]` 文本协议 | 兼容性 + 延迟 | 高（可加 tool 兜底） |
| ADR-004 | **动作词表动态注入**（由 pet 上报 `motion_names/expression_names`，host 生成提示词） | 修掉 BandoriPet「62 条手写表」的维护地狱 | 高 |
| ADR-005 | 常听 = 本地 KWS + VAD，转写走你的 ASR | 成本/隐私 | 中 |
| ADR-006 | TTS = 客户端 + 分句流式 + 可打断 | 首音延迟 | 中 |
| ADR-007 | 感知 = 窗口/进程/空闲，不截图 | 成本/隐私 | 中（将来可加按需截图） |
| ADR-008 | **载体 = 移植 BandoriPet 载体层**（Live2D-v2-Lua + lupa + QOpenGLWidget），**不自研引擎**；用 `Renderer` 接口隔离，将来可换 live2d-py / native 插件 | 不重复造轮子：格式解析、穿透、动作编排它都做完了 | 中（接口隔离后切换成本 = 重写一个实现） |
| ADR-009 | 资源库 = 目录优先 + 索引缓存；`.zst` 可选 | 开发期好调试，发布期省 inode | 高 |
| ADR-010 | 人设源 = **pet 原生** `characters/<中文名>/{A_*.md, soul.md}`；用户走配置三处 | 用户要求保住 pet 结构；`compiled.md` 是另一套实现（见 §10.3） | 中 |
| ADR-011 | M0 总线用 **stdlib asyncio + 换行分隔 JSON**（非 WebSocket），保留 `Transport` 边界 | 零依赖先把双进程跑通；Envelope 语义与 WS 版一致，M1 可无痛切换 | 高（只改 `bus.py` 的读写两处） |
| ADR-012 | M0 **不引入 PySide6**；Qt 事件循环在 M1 由 pet/host 各自接入（QThread + asyncio loop） | 骨架可独立跑测试，不必先起 GUI | 高 |

### 2.4 载体来源与许可（已确认：无碍）

「直接用 pet 的载体」= 把 BandoriPet 的这两层搬过来（**不自研**）：

| 搬什么 | 源文件（`dig\app-320\`） | 说明 |
|---|---|---|
| Lua 引擎 | `third_party\Live2D-v2-Lua\**`（上游 `HELPMEEADICE/Live2D-v2-Lua`） | Cubism 2.1 + 3/5 渲染，纯 LuaJIT |
| Python 桥 | `live2d_lua_adapter.py` / `_base.py` / `_moc.py` / `_moc3.py` / `live2d_lua_source_patch.py` | 伪 live2d-py API（20 个方法）
| 渲染控件 | `live2d_widget.py` / `live2d_widget_base.py` / `live2d_widget_moc3.py` / `live2d_surface_format.py` / `live2d_quality.py` / `qt_gl.py` | 透明窗、帧循环、SSAA、口型、命中/穿透
| 动作执行器 | `pet_window.py` 里的 `_on_chat_action` / `_start_motion_now` / `_safe_*` / `_clear_motion_if_current` 等~300 行 | 模糊匹配 + guard token + 定时器
| 命中投影 | `lua_hit_area_projection.py` + `custom_hit_area_state.lua` | head/body 包围盒投影

**许可结论（2026-11 更新）**：项目定位是 **二创 + 最终开源**，不商用、不闭源 ⇒ BandoriPet（GPL-3.0）与 Live2D-v2-Lua（LGPL-3.0）可以**直接搬，不需要任何隔离设计**。

唯一义务：仓库根放 `LICENSE`（GPL-3.0）+ `NOTICE.md`，写明
「载体层移植自 HELPMEEADICE/BANDORI-PET-REV（GPL-3.0）」「Live2D-v2-Lua（LGPL-3.0）」。
模型/贴图/语音仍属 BanG Dream! 版权方：按二创惯例**不分发模型资源**，让使用者自备或首次启动引导下载。

> `Renderer` 接口仍然保留，但理由从「规避许可」变成**工程解耦**（将来换 live2d-py / 原生插件只改一层）。别再拿许可当理由绕弯路。

---

## 3. 进程与线程模型

### 3.1 host.exe

| 线程 | 内容 | 禁则 |
|---|---|---|
| Qt 主线程 | QApplication、托盘、设置窗、聊天窗、总线服务端（asyncio 跑在独立线程，用 `qasync` 或信号桥接） | 不做阻塞 IO |
| `brain` 工作线程 | LLM HTTP 流式（`urllib`/`requests` 阻塞式）、工具调用、记忆抽取 | 不直接碰 QWidget（用 Signal） |
| `voice.capture` 线程 | sounddevice InputStream 回调 → 环形缓冲 → KWS → VAD | 回调里不做重活（只 copy + 入队） |
| `voice.play` 线程 | TTS 请求队列 + 解码 + OutputStream 写帧 + 口型推进 | 不阻塞 UI |
| `senses` 定时器（Qt 主线程 2 s） | 前台窗口/进程/空闲采样 | 单次 < 5 ms |

### 3.2 pet.exe

| 线程 | 内容 |
|---|---|
| Qt 主线程 | QOpenGLWidget 的 `paintGL`（QTimer 驱动）、窗口事件、气泡 |
| `bus` 读线程 | WebSocket 收包 → `queue.Queue` |
| 主线程 16 ms 定时器 | 排空队列，把指令应用到渲染器（**所有渲染器调用只发生在主线程**） |

> 硬规则：**渲染器不是线程安全的，任何 `SetParameterValue/Draw/StartMotion` 都只能在持有 GL 上下文的线程**（移植后这一条更关键，因为 Lua 运行时同样不可重入）。总线线程只准投递消息。

---

## 4. 模块地图与归属

```
D:\mashiro dsh\app\
├─ docs\
│   ├─ ARCHITECTURE.md        # 本文件（只读，改要开会话）
│   ├─ contracts.md           # 总线消息 + 数据类的权威定义（S1 起草，谁改谁加版本）
│   ├─ adr\                   # 架构决策记录
│   ├─ progress-<会话>.md     # 每个会话的进度/接口变更/下一步
│   └─ inputs\                # 你提供的素材登记（人设/TTS 适配/参考音频）
├─ shared\                    # 【S1 负责】两个进程都 import
│   ├─ contracts.py           # dataclass + 消息 schema + 版本号
│   ├─ bus.py                 # BusServer / BusClient（WebSocket + token + 重连）
│   ├─ config.py              # ConfigManager（原子写 + 三方合并 + 默认值补全）
│   ├─ logging.py             # 统一日志 + trace
│   └─ paths.py               # 资源路径解析（目录 / .zst::member）
├─ host\                      # 【S1 骨架，S3/S4/S5/S6 各自填】
│   ├─ main.py                # QApplication + 编排 + 单实例锁
│   ├─ ui\                    # 【S6】托盘、设置窗、聊天窗
│   ├─ brain\                 # 【S4】llm_client、prompt、actions、emotion、persona、memory_inject
│   ├─ voice\                 # 【S3】kws、vad、asr_client、tts_client、splitter、player、viseme
│   ├─ senses\                # 【S5】probe、classifier
│   ├─ proactive\             # 【S5】rules、scheduler、generator
│   └─ memory\                # 【S4】db、extractor、relationship
├─ pet\                       # 【S2】宠物窗口进程
│   ├─ main.py
│   ├─ window.py              # 透明窗 + 穿透 + 拖拽 + 多屏
│   ├─ render\                # live2d-py 封装：Renderer 接口 + Live2DPyRenderer
│   ├─ act.py                 # 动作/表情执行器（模糊匹配 + guard token + 定时器）
│   ├─ lip.py                 # 口型低通
│   └─ bubble.py              # 头顶气泡
├─ resources\                 # 资源库（不进 git）
│   ├─ models\<char>\<costume>\...
│   ├─ characters\<char>\     # 人设（AstrBot 格式适配）
│   ├─ audio_reference\       # TTS 参考音频（你提供）
│   ├─ outfit.json  band.json
│   └─ index\model_index.json
├─ tests\
└─ tools\                     # 资源导入/打包/体检脚本
```

**归属原则**：一个目录只有一个会话写；跨目录改动必须先写 `docs/progress-<会话>.md` 并在契约里加版本。

---

## 5. 数据契约

> **权威定义已落地**：代码 `app/shared/contracts.py`、文档 [`contracts.md`](contracts.md)（20 种消息 + 信封 + 错误约定）。
> 下面是语义摘要；两者冲突时**以 `contracts.py` 为准**（它带自检 `python -m shared.contracts`）。

### 5.1 总线消息（host → pet）

| 消息 | 字段 | 说明 |
|---|---|---|
| `pet.model.set` | `character, costume, path, format(moc\|moc3)` | 切模型；`path` 可为 `dir/…/model.json` 或 `a.zst::costume/model.json` |
| `pet.view` | `scale, quality, opacity, fps, vsync, click_through, show_bubble` | 视图参数 |
| `pet.action` | `character, tag, source` | **原始标签**，由 pet 做模糊匹配（模型知识在 pet 侧） |
| `pet.expression` | `character, name, hold_ms` | 直接指定表情（用于预览/调试） |
| `pet.emotion` | `character, intensity, motion_tags[], expression_tags[], source_actions[], window_fx` | 情绪包 |
| `pet.lip` | `character, level, form` | 30–60 Hz；接收端只保留最新（丢旧） |
| `pet.window_fx` | `kind(hop\|settle\|back\|forward\|shake\|wobble), intensity` | 整窗动效 |
| `pet.bubble` | `character, text, ttl_ms, mode(replace\|append)` | 头顶气泡 |
| `pet.preview` | `kind(motion\|expression), tag` | 设置页试演 |
| `pet.state.query` | — | 请求上报 |
| `pet.shutdown` | — | 退出 |

### 5.2 总线消息（pet → host）

| 消息 | 字段 | 用途 |
|---|---|---|
| `pet.ready` | `character, model_path, format, motion_names[], expression_names[], hit_areas[]` | **关键**：host 用 `motion_names` 动态生成动作词表（ADR-004） |
| `pet.hit` | `area(head\|upper_body_*\…), x, y, button` | 点击部位 → 触发对应动作桶 |
| `pet.motion.finished` | `tag` | 执行器回执（调试用） |
| `pet.state` | `character, motion, expression, fps, draw_ms` | 观测 |
| `pet.error` | `code, message, fatal` | host 决定是否降级到像素模式 |

### 5.3 host 内部数据类

```python
UserTurn      = {text, source: text|voice|hotkey|proactive, at, lang}
AssistantTurn = {text, actions[], emotion, segments[], interrupted:bool}
SenseSample   = {ts, process, exe, title, idle_s, state, confidence}
ProactiveCue  = {kind, urgency, tone_hint, context, deadline_s}
SpeechSeg     = {index, text, lang, speed, audio_bytes?}
LipFrame      = {level, form, at}
```

### 5.4 会话状态机（brain）

```
IDLE ──user_turn──► THINKING ──first_segment──► SPEAKING ──done──► IDLE
  ▲                    │                          │
  └──interrupt─────────┴──────interrupt──────────┘
SPEAKING 中收到 user_turn（常听/热键/文本）→ 立即 interrupt（取消 LLM + 停播 + 清队列）→ THINKING
```

---

## 6. 关键流程

### 6.1 文本对话
`聊天窗输入 → UserTurn → brain(LLM 流式) → 每来一段：① 抽标签（半截缓冲）② 去标签文本进气泡 ③ 句子攒够 → TTS 分句队列 → 播放+口型 ④ 收尾 infer_emotion → pet.emotion → pet.action`

### 6.2 语音对话（常听 · 唤醒词模式开）
`麦克风常开 → KWS 命中唤醒词 → 进入 8 s 对话窗（可续）→ VAD 判停 → ASR 上传 → UserTurn(voice) → 同 6.1 → 播放时暂停采集（防自听）`

### 6.3 语音对话（唤醒词模式关）
`麦克风常开 → VAD 切出一段语音 → 本地初筛（时长/能量/是否有人在最近交互窗口内）→ ASR → 「是否在对我说话」判定（aux 小模型，一句话 yes/no）→ 是则应答，否则丢弃并记录`

### 6.4 热键
`按住热键 → 立即录音（压过常听）→ 松开 → ASR → 应答`；热键任何时候可用。

### 6.5 主动开口
`senses 每 2 s 采样 → 规则引擎（时段/状态/冷却/每日上限）→ 命中 → ProactiveCue → LLM(aux, 带感知上下文 + 关系记忆 + tone_hint) → NO_SPEAK 则跳过 → 否则 1–2 句 + 动作 → 播放`

### 6.6 打断
`任意输入源 → brain.interrupt() → 取消 HTTP 流（必须 close response）→ player.stop() → generation+1 → 清空待播队列/待发动作 → 回到 THINKING`

---

## 7. 常听 ASR 详细设计

```
sounddevice.InputStream(16000, mono, float32, blocksize=512, callback)
   └─ ring buffer（0.5 s 滑窗）
        ├─ [KWS] sherpa-onnx 关键词检测：默认关键词集 {"小真白","真白"}（可配置，支持拼音/近似音）
        │     命中 → 事件 wake_detected（<100 ms 出结果）
        ├─ [VAD] silero-vad onnx：speech_start / speech_end
        │     参数：min_speech 250 ms、min_silence 600 ms、pad 200 ms、max_utterance 20 s
        └─ [采集] 命中后把这段 PCM 攒成 16-bit WAV（也可直接传 PCM，按你 ASR 服务的口味）
              → POST 你的 ASR（复用 AstrBot 的接口）→ text
```

**策略开关**（配置项，UI 可切）：

| 键 | 默认 | 说明 |
|---|---|---|
| `asr.always_listening` | true | 常开麦 |
| `asr.wake_word_enabled` | true | 关掉 = 听到话就转写（6.3 模式） |
| `asr.wake_words` | `["小真白","真白"]` | 本地 KWS 词表 |
| `asr.conversation_window_s` | 8 | 唤醒后的连续对话窗 |
| `asr.hotkey` | `Ctrl+Shift+Space` | 按住说 |
| `asr.pause_while_speaking` | true | 播放时暂停采集（防自听） |

**隐私与成本**：本地只跑 KWS+VAD（CPU <3%），**只有在唤醒或 VAD 判定为有效语句后才上传**；UI 上有麦克风状态灯 + 一键关常听。

**已知风险**：`faster-whisper` 首次加载模型要几秒（做启动预热）；中文/日文混说时语言检测要固定（`language="zh"` 或 "ja" 手动配）；唤醒词模型需挑一个中文 KWS 权重（sherpa-onnx 有现成的）。

---

## 8. TTS 详细设计（已锁定 GPT-SoVITS）

### 8.1 服务与权重（每次起服务后必须设置一次）

```
启动：D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880
设权重（URL 编码，绝对路径）：
  GET /set_gpt_weights?weights_path=…\GPT_weights_v2ProPlus\モニカ_倉田真白_v2pp.ckpt
  GET /set_sovits_weights?weights_path=…\SoVITS_weights_v2ProPlus\モニカ_倉田真白_v2pp.pth
可选：GET /set_refer_audio?refer_audio_path=…（设默认参考音频，之后请求可省略 ref_audio_path）
探针：GET /tts 小样试合成 / 或 tts/tools/probe-gsv.py
```

### 8.2 请求（`POST /tts`，JSON；20 个字段，只有 4 个必填）

| 字段 | 真白实际值 | 说明 |
|---|---|---|
| `text` | 日语台词 | 已剥掉动作标签、已翻译 |
| `text_lang` | `ja` | |
| `ref_audio_path` | 参考音频绝对路径 | 默认用 `なんだか、のど自慢大会の…mp3`（最长那条，最稳） |
| `prompt_text` | 与参考音频**逐字一致**的文本 | 不一致会走音 |
| `prompt_lang` | `ja` | |
| `top_k` / `top_p` / `temperature` | `5` / `1.0` / `1.0` | |
| `text_split_method` | `cut3` | 中日短句更自然 |
| `speed_factor` | `1.0`（情绪可调 ±0.1） | |
| `fragment_interval` | `0.3` | 句间停顿 |
| `repetition_penalty` | `1.35` | 低了会复读 |
| `media_type` | `wav` | 也支持 `ogg`/`aac`/`raw` |
| `streaming_mode` | `false` | **短句不需要流式**：整句合成 1–3 s，靠分句 + 队列压首音 |
| 其余 | `seed=-1`、`batch_size=1`、`parallel_infer=true`、`sample_steps=32`、`super_sampling=false` | |

**超时给 120 s**（首次合成含模型加载，实测十几秒）。

### 8.3 我们的处理链

```
AssistantTurn 文本
  → splitter：按 ，。！？；… 切句 + 短句合并（单句 ≤ 30 字，日语 ≤ 25 字）
  → 逐句（串行队列，可并发 2 路）：
       ① 三道检查（见 8.4）→ ② 翻译成日语（aux 模型，~¥0.004/条）
       → ③ POST /tts → wav  bytes → ④ 解码放入播放队列
  → 播放：sounddevice OutputStream(blocksize=0) + queue；每块算 rms → level；
         同时用该句文本算 viseme → form；30 Hz 合成 LipFrame → pet.lip
  → 打断：generation 自增 + 立即停播 + 清队列 + close 未完成 response
```

### 8.4 三道检查（顺序不能换，来自 VOICE-POLICY）

1. **该不该出声**（策略）：v1 只有「私聊/桌面」一个场景 → 几乎都出声；但**固定短句（`……嗯。我在。`）绝不配音**，否则每次点击都白跑翻译。
2. **服务在不在**：`127.0.0.1:9880` 探针结果缓存 30 s，别每条都探。
3. **文本够不够**：清洗后 < 4 字、或只有标点/省略号 → 不合成，直接出文字。

> **跳过必须发生在翻译之前**。翻译的唯一用途是喂 TTS；TTS 不在就别翻（这条最省钱）。

### 8.5 口型与语速

- `level` 来自音频 rms（上限 0.55），`form` 来自文本 viseme（`aa/ow/iy/uw/mbp/fv/neutral`），闭口音强制 `level ≤ 0.04`。
- 语速：`speed_factor` 跟情绪走，但**范围收窄到 [0.9, 1.1]**（GSV 对语速敏感，1.25 会明显机械）。
- `fragment_interval` 固定 0.3：句间留气口，比在文本里塞省略号可靠。

### 8.6 失败降级

| 失败点 | 处理 |
|---|---|
| GSV 没起 | 本回合**放弃语音**（不翻译、不重试），只出文字；UI 角标提示 |
| 合成非 200 | 该句回退到文字（记一条 skip 日志）；不影响后续句子 |
| 参考音频/权重路径错 | 启动自检时报错并给修复指引（`probe-gsv.py` 的检查项照抄） |
| 播放设备被占 | 切换默认设备重试一次，仍失败则静音 + 提示 |

---

## 9. 感知与主动性

### 9.1 采样（`senses/probe.py`，每 2 s）

```python
hwnd = user32.GetForegroundWindow()
pid  = user32.GetWindowThreadProcessId(hwnd)
exe  = psutil.Process(pid).name()          # 只取 exe 名，不取全路径
title = user32.GetWindowTextW(hwnd)        # 可配置是否采集
idle  = (GetTickCount64 - GetLastInputInfo.dwTime)/1000
```

### 9.2 分类（`senses/classifier.py`）

规则表 `resources/senses/app_map.json`：

```jsonc
{ "games":  { "exe": ["GenshinImpact.exe","Starrail.exe","…"], "titles": ["原神","崩坏"] },
  "coding": { "exe": ["Code.exe","pycharm64.exe","WindowsTerminal.exe","…"] },
  "media":  { "exe": ["PotPlayerMini64.exe","vlc.exe","…"] },
  "chatting": { "exe": ["WeChat.exe","QQ.exe","Discord.exe"] } }
```

输出 `state ∈ {gaming, coding, media, chatting, web, desktop, idle, unknown}` + `confidence`；`idle` 优先（`idle_s > 180` 直接 idle）。未命中的 exe 用窗口标题关键词兜底，再不行 `unknown`。

### 9.3 规则与调度（`proactive/`）

规则文件 `resources/proactive/rules.json`，字段与 BandoriPet 对齐（daily / interval / active window / cooldown / per-day cap / state rules / quiet hours）。

v1 内置 5 条：

| id | 触发 | 文案基调 |
|---|---|---|
| `morning` | 每天 08:30 | 轻轻确认今天要做什么 |
| `water` | 每 90 min（09:00–22:00） | 提醒喝水，不说教 |
| `sedentary` | 每 60 min（同上） | 起来活动，护肩颈眼睛 |
| `late_night` | 23:00–04:00 且 `state ∈ {gaming, media}` 且连续活跃 ≥ 30 min | **关心但不指责**，明确劝睡 |
| `bedtime` | 每天 23:30 | 收尾休息 |

闸门顺序：`enabled` → 静默时段 → 状态规则（`coding/working` 视为 quiet，冷却×2）→ 全局冷却（×乘子）→ 每日上限。

**NO_SPEAK 协议**：模型输出清洗后若等于 `NO_SPEAK`，本次跳过（不弹、不记冷却）。

### 9.4 主动生成（`proactive/generator.py`）

用 **aux 小模型**（省钱、够用）；输入一个 JSON：

```jsonc
{ "cue": {"kind":"late_night","urgency":"high","tone_hint":"关心但不指责"},
  "character": "仓田真白",
  "sense": {"state":"gaming","exe":"xxx.exe","idle_s":12,"at":"02:14"},
  "recent": "…最近 3 轮对话摘要…",
  "relationship": "…关系状态+记忆片段…",
  "rules": "一句话；不要复述进程名/窗口标题；不要说教；带一个动作标签" }
```

输出：一句台词 + 一个 `[tag]`；解析失败就退回预置文案（保证「半夜提醒」永远能说出口）。

---

## 10. 人设与提示词（已锁定真白现状）

### 10.1 人设来源：**pet 原生结构，不另起一套**

> 结论修正（2026-11）：早前我把 QQ bot 的 `compiled.md`（2337 tok 整块）当成了人设源，**这是错的** —— 那是另一套实现，塞进来会覆盖 pet 的结构。已回滚。

```
resources/characters/<中文显示名>/        # 目录名 = outfit.json 的 display
  A_<名>.md      # 客观档案 + 人格：PART A 角色记忆 / PART B 角色人格（Layer 1-4 + 弧光 + 台词）
  soul.md        # 内在核心：驱动力/价值观/情感/矛盾/弧光/记忆锚点
  用户信息.md     # 可选：用户个人化（永远拼在最后，上限 persona.user_info_max_chars=2,000）
```

- 62 个角色目录全部是这个结构（来自 BandoriPet v3.2.0，GPL-3.0，`NOTICE.md` 已记）。
- 加载（`host/brain/persona.py::PersonaLoader`）：拼接顺序 `A_*.md`（文件名排序）→ `soul.md` → 多余 md（告警后追加）→ `用户信息.md`（最后）→ **放在 system prompt 最前**；进程内 `dict` 缓存，键含每个文件的 `(name, mtime_ns, size)`（**不是** `lru_cache(16)` —— 旧版文档写错了，实现从来没有 lru_cache），改文件即时生效。
- 人设预算（P1-2）：`A+soul` 超 `persona.max_chars`（默认 12,000）只告警、**不裁剪人设**并拒绝 `用户信息.md`；`用户信息.md` 超 `persona.user_info_max_chars`（默认 2,000）只截断该用户文件。
- 真白实测：`A_仓田真白.md` 7,186 字符 / 323 行 + `soul.md` 1,865 字符 / 88 行，拼接后 9,053 字符（7,186 + 1,865 + 2 个分隔换行），system 第一段逐字等于它（不 strip）。

### 10.2 system prompt 装配顺序（照 pet 的 `build_system_prompt`）

```
1) characters/<display>/*.md 拼接（A_ 在前）        ← 人设，放最前（前缀缓存友好）
2) 内置角色 prompt + 【重要指令】：必须在最后加动作标签：{动作表}
3) 【今日特殊事件】（生日/节日，且注明"只有用户问起才提"）
4) COMMON_RULES（禁（）/* 做动作描写；单次一个标签；不得提系统/工具）
5) 服装上下文（可选）
6) moc3 模型 → 把动作指令整段替换成 mtn_* 版
7) 【最高优先级用户自定义系统指令】            ← llm_custom_system_prompt
8) 【用户身份】\n用户是{user_name}。
9) 【用户视角设定】\n{pov_custom_prompt}        ← pov_mode="custom"
```
关系记忆/跨会话摘要**追加到最后一条 user message 末尾**（不塞 system，保前缀缓存）。

### 10.3 用户身份：用户（这是唯一需要「加人」的地方）

**配置三处**（pet 原生机制，代码零改动）：

| 配置键 | 注入成 | 代码位置 |
|---|---|---|
| `user_name = "用户"`（不带空格） | `【用户身份】\n用户是用户。` | `llm_manager.py:691` |
| `llm_custom_system_prompt`（现成那段「与对话者处于恋爱交往状态……」） | `【最高优先级用户自定义系统指令】` | `build_system_prompt` |
| `pov_mode = "custom"` + `pov_custom_prompt`（现成那段「用户 · 偏好与关系补全」） | `【用户视角设定】` | `:693-695` |

**人设文件本身不再追加「与用户」节**（2026-12-01 核对）：`A_仓田真白.md` 当前 7,186 字符 / 323 行、`soul.md` 1,865 字符 / 88 行，两者都是 pet 原生内容，一字未动；「与用户的关系」这种个人化只走上面的配置三处（或可选的 `用户信息.md`，永远拼在人设最后），不写进 `A_*.md` / `soul.md`。内容来源与取舍见 `resources/characters/persona-notes.md`：

| 取自用户提供的人设包 | 保留 | 剔除 |
|---|---|---|
| `key_life_events.md`「事件十二：与用户的相遇与交往」 | 身份设定、初遇共鸣 → 看演出转折 → 深入了解 → 确立关系、情感影响 | — |
| `relationship_dynamics.md`「用户（… / 恋人）」 | 互为镜像、情感动态、关键互动、信任/冲突、这段关系的意义 | **「提到他时容易结巴、语速变快」「叫他'浅、你'，叫出口后自己先慌一下」等慌张/结巴描写** |

**称呼规则**（写进该节，也是全局规则）：

| 场合 | 称呼 |
|---|---|
| 日常 | 「你」（中规中矩，最常用） |
| 亲密时 | 「月」（更进一步的意思，**不常用**，留到真正亲近的场合） |
| — | **尽量少用单独的「你」** —— 用称呼比用「你」更有实感 |

> 注意：原 `relationship_dynamics.md` 的「语言表现（真白侧）」整段是**结巴与慌张的说明书**，这正是口癖放大的可能来源之一，已按要求剔除（见 §10.6）。

### 10.4 动作词表：双源（这是我们对原版的唯一改进）

```
源 A：pet.ready → motion_names[]（当前模型真实有哪些组，如 angry01/smile01..03/nf01..05）
源 B：assets/prompt.json → characters.<id>.{identity, action_rules, tags}（原版的人写释义）
合并：以 A 为准过滤 B（模型里没有的动作不列）；B 里没有的组名用 motion_glossary.json 补释义，
      再没有就只列名字。
输出格式：
【角色动作表】
- smile: 微笑（命中 smile01/02/03，随机）
- angry: 生气
…
格式要求：在回复最后追加且仅追加一个 [tag]，例如 [smile]
```

好处：换角色/换服装自动同步（原版 62 条手写表的最大痛点），同时保留「这个词是什么意思」的可解释性。
`prompt.json` 直接从 APK 的 `assets/prompt.json` 取（JSON 比原版 Python 字面量好维护）。

### 10.6 语音卫生（文本保人设 / 朗读层收敛）

从用户提供的 `CHANGES.md` 读到的关键事实：**省略号率偏高是原始人设本身就这样**，且两条改法都被否决过：
1. 「删结巴 + 加撒娇」→ 变成强势的人（用户原话「用力过猛了」）；
2. 「往回收但示例每条加结巴」→ 过拟合（用户原话「怎么退了」）。

所以 S7 不做「治口癖」，做**双轨**：

| 轨道 | 处理 | 目的 |
|---|---|---|
| 文本轨 | **保留**省略号/紧张结巴/称呼习惯 | 保住辨识度（用户认的就是这个） |
| 朗读轨 | `normalize_for_tts()`：省略号→靠 `fragment_interval=0.3` 做停顿、`X、X`→只念一次、语气词去重、去拖音 | 语音听起来不结巴 |

**已确认的一条因果**：用户认为「容易慌、紧张」「叫完自己先慌」这类人设描写**可能就是语音一直结巴的来源之一** —— 所以 §10.3 把那部分已剔除，S7 不要再加回去。

评测协议（照 `CHANGES.md` 的 6 句 4 指标，不自创）：
固定提问 = `今天好累 / 我今晚要熬夜写报告 / 你有没有想我 / 我要去睡觉了 / 明天陪我去买东西好不好 / 你是不是生气了`
指标 = 平均字数、省略号率、结巴率（`X、X`）、感叹号条数。
**改一处、量一遍**；人设文件改动一律追加在末尾、不重排。

---

## 11. 资源库

```
resources/
  models/<char>/<costume>/{model.json, data/{model.moc, physics.json, motions/*.mtn,
                                          expressions/*.exp.json, textures/*.png}}
  models/<char>.zst                     # 可选：同构的 tar.zst（首成员 .index.json）
  characters/<中文显示名>/                # ★ pet 原生格式（62 个角色已就位）
      A_<名>.md                        # 客观档案 + 人格
      soul.md                          # 内在核心
      用户信息.md                       # 可选：用户个人化，永远拼在最后
      persona-notes.md                 # （仅真白）记录人设结构/用户信息约定与取舍
  audio_reference/{<voice_id>.mp3…}      # 8 条参考音频
  tts/{voices.json, gsv-provider.json, spec/, tools/}
  outfit.json                            # {characters:{<id>:{display, costumes:{<cid>:<名称>}}}}
  band.json                              # 可选：分组
  index/model_index.json                 # 扫描缓存（带 size+mtime_ns 校验）
  senses/app_map.json
  proactive/rules.json
```

- **加载顺序**：先查索引 → 命中则直接拿 `costume → model.json` 路径 → `pet.model.set`；未命中重扫。
- **预取**：进模型时预取 `model.json` 引用的全部文件；动作/表情在空闲 500 ms 后后台预热（`preload`）。
- **缓存**：字节级 LRU（默认 512 MiB），切角色时保留最近 2 个角色的贴图。
- **`.zst`**：读取用单遍顺序扫描 + 命中即缓存（tar 流不可随机读）；打包工具 `tools/pack_zst.py`。

---

## 12. 存储（SQLite）

```sql
conversations(id, character, title, created_at, updated_at)
messages(id, conv_id, role, content, actions_json, tool_trace_json, llm_usage_json, created_at)
relationship_states(character, user_key, affection, trust, familiarity, mood, mood_intensity, summary, updated_at)
character_memories(character, user_key, kind, content, importance, source_message_id, created_at)
mood_events(character, user_key, delta, mood, event_type, created_at)
usage_sessions(id, started_at, ended_at, seconds, character)
settings_kv(key, value)          -- 只放不适合进 config.json 的运行态
```

- WAL + `busy_timeout=2000`；迁移用 `PRAGMA table_info` 判缺列 + `ALTER TABLE`。
- 记忆抽取：每轮对话后异步跑（aux 模型），失败用关键词规则兜底；支持 `outdated` 字段删除旧记忆。

---

## 13. 配置（`config.json`）

```jsonc
{
  "app":   { "language":"zh_CN", "auto_start":false, "single_instance":true },
  "ui":    { "tray":true, "chat_window":true, "bubble":true, "bubble_ttl_ms":6000, "theme":"system" },
  "pet":   { "scale":1.0, "fps":60, "vsync":true, "opacity":1.0, "always_on_top":true,
             "click_through":true, "hit_alpha_threshold":8, "multi_open_reserved":false },
  "models":{ "active_character":"mashiro", "active_costume":"casual-2023", "preload_next":true,
             "characters_dir":"resources/characters" },
  "persona": { "user_name":"用户",
               "llm_custom_system_prompt_enabled":true,
               "llm_custom_system_prompt":"与对话者处于恋爱交往状态，你扮演仓田真白……",
               "pov_mode":"custom",
               "pov_custom_prompt":"用户 · 偏好与关系补全……" },
  "brain": { "provider":"deepseek", "base_url":"…", "model":"…", "aux_model":"…",
             "api_mode":"chat_completions", "history_limit":40, "auto_continue":false,
             "thinking":false, "action_tag_max_per_turn":1 },
  "voice": { "enabled":true, "lang":"Japanese", "speed":1.0, "emotion_speed":true,
             "split_max_chars":30, "device":"" },
  "asr":   { "enabled":true, "always_listening":true, "wake_word_enabled":true,
             "wake_words":["小真白","真白"], "conversation_window_s":8,
             "hotkey":"Ctrl+Shift+Space", "pause_while_speaking":true,
             "endpoint":"…", "token":"", "language":"zh" },
  "tts":   { "backend":"http", "endpoint":"…", "token":"", "voice_id":"mashiro",
             "ref_audio_dir":"resources/audio_reference", "streaming":true },
  "senses":{ "enabled":true, "interval_s":2, "collect_title":true,
             "send_title_to_llm":false, "app_map":"resources/senses/app_map.json" },
  "proactive": { "enabled":true, "quiet_hours":["00:30","08:00"], "global_cooldown_min":30,
                "per_day_cap":8, "rules_file":"resources/proactive/rules.json" },
  "memory":{ "enabled":true, "extract_after_turns":1, "max_memories":300 }
}
```

`ConfigManager`：默认值补全 + 损坏备份回落 + **原子写（tmp+fsync+replace 重试 25 次）** + 多进程写时三方合并 + `config.json.lock`。

---

## 14. 性能预算与可观测性

| 指标 | 预算 |
|---|---|
| pet `paintGL` | < 8 ms（60 fps）|
| 常听 CPU（KWS+VAD） | < 3% 单核 |
| 唤醒→开始录音 | < 200 ms |
| 说话结束→ASR 文本 | < 1.5 s（依赖你的 ASR）|
| LLM 首字 | < 1.2 s（视模型）|
| 首音（首句合成→播放） | < 1.2 s |
| 打断静音 | < 300 ms |
| 换装 | < 2 s（命中缓存 < 500 ms）|
| 内存（host + 1 pet） | < 800 MB（含模型）|

观测：`--profile` 打印帧耗时/总线延迟/各阶段时延；日志分级（`BANDORI_PET_DEBUG_LOG` 风格）；每个会话在 `progress-*.md` 里记已知问题。

---

## 15. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 载体移植时被它的业务钩子拖住 | 开工受阻 | 只搬「渲染+窗口+动作」三条线；其余（多开同步/i18n/platform_patch/QQ）一律不搬 |
| 穿透在 Win10/11 表现不一 | 点不到/误点 | A/B 两套机制都做；早期在真机上验证；加「点击穿透」开关 |
| 常听误触发 | 烦人 + 隐私 | 默认开唤醒词；关掉时加「是否在对我说话」初筛；一键关麦 |
| 本地 ASR 首次加载慢 | 首次说话要等 | 启动预热 + 模型常驻；CPU `int8` 或显卡加速 |
| TTS 首音慢（GSV 整句合成 1–3 s） | 体验差 | 分句（≤30 字）+ 并发 2 路预合成 + 先播一句 ack |
| 人设口癖被「治好」变味 | 人设崩 | 双轨策略（§10.5）：文本保人设、只收敛朗读层；6 句 4 指标量化 |
| 记忆污染/幻觉 | 越聊越怪 | 记忆抽取带 `outdated` 删除机制 + 注入条数上限 + 可一键清空 |

---

## 16. 输入状态（谁已收到、还缺什么）

### 16.1 已收到（2026-11）

| 内容 | 位置 | 状态 |
|---|---|---|
| 人设（compiled.md + 7 份 sections + 实测样例 + CHANGES） | `dig\packs\persona-tts\…\persona\` | ✅ 可直接用 |
| TTS 契约（GSV api_v2 全参数）+ 8 条参考音频 + 权重路径 | `dig\packs\persona-tts\…\tts\` | ✅ 可直接实现 |
| 语音策略（VOICE-POLICY：谁出声、什么时候跳过） | 同上 | ✅ 已并入 §8.4 |
| 探针与启动脚本（`probe-gsv.py` / `start-gsv.cmd`） | 同上 | ✅ 照抄成自检 |
| 手机端 APK（`com.bandori.pet`，含 prompt.json / characters / Lua 源码） | `C:\Users\zhang\Downloads\Bandori Pet.apk.1` | ✅ 协议已实证，见 §18 |

### 16.2 仍缺（按阻塞程度）

| # | 内容 | 阻塞谁 | 不给会怎样 |
|---|---|---|---|
| 1 | **模型资源库**（角色×服装；至少 1 个 Cubism 2.1 + 1 个 Cubism 3/5） | S2 | 只能拿 `dig\models\mashiro\` 顶（真白 58 套，已解包，够开工） |
| 2 | 唤醒词确认（默认「小真白」「真白」） | S3 | 用默认值 |
| 3 | 静默时段与主动频率偏好（默认 00:30–08:00、日上限 8） | S5 | 用默认值 |
| 4 | 语音语言（默认日语，与现有 GSV 一致） | S3 | 用默认值 |
| 5 | 手机端是否 v1 就要联调（还是 M6 再说） | S8 | 默认 M6 |
| 6 | 手机端模型来源（自己下载 / 从 PC 拿） | S8 | 需实测 APK 行为 |

---

## 17. 变更流程

1. 任何跨模块接口改动 → 先改 `docs/contracts.md`，标版本号（`v1` → `v1.1`），在 `progress-*.md` 写「谁改了什么、为什么」。
2. 架构级改动 → 新增 `docs/adr/ADR-0xx-*.md`，并让本会话确认。
3. 每个分支会话开工第一件事：读 `ARCHITECTURE.md` → 自己那一节 → `contracts.md` → 然后才写代码。

---

## 18. 手机端 / 双端协议（新增，来自 APK 实证）

### 18.1 结论：手机端不用我们写，**host 实现它期望的服务端即可**

用户提供的 `Bandori Pet.apk`（包名 `com.bandori.pet`）经拆包确认，就是本项目的 **Android 配套客户端**：

| 证据 | 说明 |
|---|---|
| `lib/arm64-v8a/libluajit.so` + `libbandoripet.so` | 手机端**自己渲染** Live2D（native + LuaJIT） |
| `assets/third_party/Live2D-v2-Lua/**`（完整 `.lua` 源码） | 同款引擎，且**源码明文**（比 PC 的 `.ljbc` 还好用） |
| `assets/characters/<中文名>/*.md`、`outfit.json`、`band.json`、`lang/*.json` | 与 PC 同一套人设/服装/乐队/语言资产 |
| `assets/prompt.json`（56 KB） | `{core_tags, characters{identity, action_rules, tags}, common_rules}` —— **动作标签词表的 JSON 版**（见 §10.4 源 B） |
| `assets/mlkit_barcode_models/*.tflite` | 扫码 → **配对二维码** |
| `classes.dex` 里的字符串 | `_bandoripet._tcp`、`/v1/ws`、`pinSha256`、`X-Bandori-Device`、`BPAT`、`bandoripet`、`instanceId`、`credential`、`deviceId`、`profileKey`、`chat.send`、`tts.replay`、`history.list`、`state.get` |
| `assets/dexopt` + Compose 特征字符串 | Jetpack Compose UI；`Live2DWallpaperService` = 还能当**安卓动态壁纸** |

⇒ 这套协议**就是 BandoriPet 的 `companion_server`**（aiohttp WS + TLS 自签 EC P-256 + 二维码配对 + `BPAT` 音频帧）。我们已经在 `dig\app-320` 里有它的完整实现（`companion_server.py` / `companion_security.py`），**移植过来即可，手机端一行不用改**。

### 18.2 我们要实现的协议要点（与 PC 端 source 对齐）

```
发现：mDNS  _bandoripet._tcp.local.  TXT {instance, name, v}
配对：二维码 bandoripet://pair?data=<b64url_nopad(json)>
      payload {v, instanceId, name, hosts[], port, pinSha256, token, expiresAt}
      token 一次性、120 s 过期、服务端只存 sha256；限速 5 次/60 s
连接：wss://<host>:38474/v1/ws  （TLS 自签 EC P-256，pinSha256 = b64(sha256(SPKI DER))）
      重连带 X-Bandori-Device + Authorization: Bearer <credential>
消息：req {v,id≤128,method≤80,params} / resp {v,id,ok,result|error{code,message}}
      event {v,seq,event,data}；带 Origin 头直接 403
方法：state.get / history.list / history.messages / chat.select / chat.new /
      chat.send / chat.stop / chat.retry / history.delete_conversation / tts.replay
事件：session.hello / state.changed / generation.delta / profile.changed /
      capabilities.changed / tts.started|finished|error
音频：二进制帧 b"BPAT" + struct.pack(">I", len) + PCM s16le
```

### 18.3 双端语义（比 PC 端多出来的一件事）

- **合成永远在 PC**（GSV 在 PC 上跑），手机只是「另一个麦克风 + 屏幕 + 喇叭」。
- `companion_tts_routing`：`origin`（谁发起谁播，默认）/ `both`（桌面与手机同播）。
- 手机发起的一轮对话：`chat.send` → host 走同一条 brain 链路 → `generation.delta` 流式回推 → `tts.started/finished` + `BPAT` 音频帧。

### 18.4 风险与待验证

| 风险 | 说明 | 对策 |
|---|---|---|
| 协议版本漂移 | APK 可能是新/旧版本，字段有增减 | 先用 `wscat` + 抓包跑通握手；以 APK 实测为准，source 只作参考 |
| 模型从哪来 | APK 里没有模型，只有 `modelDownloadLogEvent`/`.zst` 字样 | 需要确认手机端是「自己下载」还是「从 PC 拿」；若是后者，host 要加一个模型分发端点 |
| TLS 钉扎 | 自签证书必须与二维码里 `pinSha256` 一致 | 首次启动生成 EC P-256 + 10 年自签；二维码现算 |
| 端口冲突 | 38474 可能被占 | 可配置；mDNS TXT 里带实际 port |

> v1 策略：**先把 PC 端单机跑通**（M0–M5），手机端作为 M6 的加分项；因为协议是现成的，移植成本远低于重写，但调试 TLS/配对/音频帧会花时间。
