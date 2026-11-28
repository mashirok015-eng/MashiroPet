# 任务卡与工作边界（派活用）

> 用法：开某个会话时，**只贴四样东西给它**——① `docs/directive-<它会话>.md`（首脑的指示，最新在最上面）
> ② 本文档里它那张卡 ③ `docs/ARCHITECTURE.md` 的指定节 ④ `docs/contracts.md`。
> 它会自己读、自己干活、自己跑「自证命令」、自己写 `docs/progress-<会话>.md`。
> **首脑不做持续监督**：只做三件一次性的事 —— 发卡、裁边界冲突、改契约（改则版本号 +1）。
> 汇报/指示的完整规矩见 [`BOARD.md`](BOARD.md)。
>
> **当前契约版本：v2（已冻结）**。`pet.lip.at`、`pet.ready.motion_groups`、信封 `trace`、重连重同步
> 都已落地，语义见 `contracts.md` §1 / §2.5 / §2.6 / §2.7。**卡里不再有 ⏳ 项，可以一路干到底。**

---

## 0. 四条铁律（所有卡通用，不再重复）

1. **契约只读**：`shared/contracts.py`、`docs/contracts.md` 分支**只准读**。发现不够用 → 在 `progress` 里写「申请：需要 X 字段，理由 Y」，我改 + `PROTOCOL_VERSION += 1`。**不许私加 payload 字段、不许新增消息类型。**
2. **环境不许自己装**：统一用项目 venv **`D:\mashiro dsh\.venv\Scripts\python.exe`**（首脑创建与维护）。系统 python（3.9）与 DSH 共享解释器都不许用（后者是 harness 自己的运行时）。要新包 → 写申请，首脑统一装；并发 `pip install` 会互相破坏 site-packages。
3. **只写自己的目录**：`docs/` 下只准写 `progress-<自己的会话>.md`；别人的测试、别人的模块，一律不碰。
4. **汇报与指示走文件，不走聊天**：开工先读 `docs/directive-<你>.md`，并在 `progress-<你>.md` 第一行写回执；
   收工按五段写汇报；要越界就在 progress 的「卡在哪」写申请。细则见 [`BOARD.md`](BOARD.md)。
   **不要**指望首脑在聊天里给你裁决——裁决只出现在 directive 文件里。
5. **一切都要带时间戳（`@ HH:MM`）**：回执、progress 每轮标题、给首脑的消息、directive 条目标题。
   原因：文件时间与消息时间不一致时没人能判断谁读的是哪一版——已经因此误过一次
   （S2 按 D-011 干活，而 D-013/D-014 已写好却没被读到）。
6. **自动化测试与自证**默认**不许弹窗**（2026-11-17 用户实际投诉：跑测试时真白窗口飘在他浏览器最上层）。
   * pet 的 GUI 模式是「置顶 + 穿透 + 不抢焦点」的真窗口，一旦弹出就会盖住用户在干的事；
   * 规则：测试用 `--no-gui`（Ticker 泵 + stub 渲染器，总线行为一致）；
     需要真渲染的自证用 `show=False` / `QT_QPA_PLATFORM=offscreen`；
     **只有人工验收才允许可见窗口**，且要事先说明「接下来会弹一个窗口」；
   * 音频同理：默认 `voice.mute` / `BANDORIPET_NO_AUDIO=1`，只有人耳验收才外放。

---

## 1. 任务类型（决定"什么算完"和"允不允许重写"）

| 类型 | 定义 | 什么算完 | 允不允许重写 |
|---|---|---|---|
| **T1 移植型** | 把既有 `dig/` 下的代码搬进来、剥依赖、接口化 | 能跑 + `port-notes.md` 写清改了哪些行 + 自证命令通过 | **只许改接缝，不许重写算法**（引擎/解析器原样搬） |
| **T2 新建型** | 从零写模块，约束只有契约与外部服务 | 单测 + 自证脚本 + 实测指标达标 | 内部随便写，**接口必须照契约** |
| **T3 集成型** | 把已有模块接线，不新写算法 | 端到端路径可跑 + 不回归既有验收 | **不许为了接线改上游模块**，要改走申请 |
| **T4 调参型** | 在既定双轨内收敛规则（如朗读层） | 量化对照表（改前/改后同批输入） | **不许改结构**，只许改规则表/参数 |
| **T5 归位型** | 抽素材、建索引、写配置骨架，不产代码 | 文件就位 + 能被下游读到 | 随便 |

> 你现在要开的 S2 = **T1**，S3a / S3b = **T2**。这个分类不是学术分类，是用来回答分支最爱问的一句话：「我能不能重写这段？」

---

## 2. 工作边界总表（谁独占、谁只读、谁要申请）

### 2.1 独占写入（只有这个会话能写）

| 路径 | owner | 备注 |
|---|---|---|
| `shared/**` | **首脑** | 分支只读 |
| `host/main.py` | S6 | M0 骨架，S6 接手重写 |
| `host/voice/**` | S3a + S3b | **按 §2.3 细分，不许越界** |
| `host/brain/**`、`host/memory/**` | S4 | |
| `host/senses/**`、`host/proactive/**` | S5 | |
| `host/ui/**` | S6 | |
| `host/companion/**` | S8 | |
| `pet/main.py`、`pet/window.py`、`pet/act.py`、`pet/lip.py`、`pet/bubble.py`、`pet/pixel_fallback.py` | S2 | |
| `pet/render/**`、`pet/third_party/**` | S2 | 移植件，改动记 `port-notes.md` |
| `docs/progress-<会话>.md` | 各自的会话 | 一会话一文件 |
| `docs/adr/ADR-*.md` | 谁提出谁写 | 写完通知首脑 |

### 2.2 只读（任何分支都不许写）

| 路径 | 谁能写 |
|---|---|
| `docs/ARCHITECTURE.md`、`docs/TASKS.md`、`docs/contracts.md`、`docs/HANDOFF.md`、`docs/progress-lead.md`、本文档 | 只有首脑 |
| `shared/**` | 只有首脑 |
| `resources/models/**`、`resources/audio_reference/**`、`resources/characters/**` | 首脑归位；**`characters/` 只有 S4 追加、S7 末尾追加** |
| `tests/test_contracts_schema.py`、`tests/test_bus_roundtrip.py`、`tests/m0_smoke.py` | 只有首脑（回归基线） |

### 2.3 `host/voice/` 细分（S3a 与 S3b 的唯一硬边界）

| 文件 | owner | 内容 |
|---|---|---|
| `voice/service.py` | **冻结** | 只有 `AsrBackend` / `TtsBackend` 两个 Protocol + 事件回调类型。**谁都不许塞实现** |
| `voice/capture.py`、`kws.py`、`vad.py`、`asr.py`、`service_listen.py` | **S3a** | 听的全部 |
| `voice/gsv.py`、`splitter.py`、`translate.py`、`player.py`、`viseme.py`、`policy.py`、`tts_text.py`、`service_speak.py` | **S3b** | 说的全部 |
| `voice/selfcheck_s3a.py` / `_s3b.py` | 各自 | 自证脚本，别共用一个文件 |

> 编排（谁调谁）归 S4：`brain/turn.py` 里把 `service_listen` 与 `service_speak` 接起来。**S3a/S3b 都不许写编排。**

### 2.4 测试文件命名（防止抢文件）

`tests/test_<领域>_<会话>.py`，例：`test_voice_asr_s3a.py`、`test_voice_gsv_s3b.py`、`test_render_s2.py`。
**不许改别人的测试文件**，也不许删。

---

## 3. 契约依赖（写进卡里，分支不用猜）

| 字段 | 状态 | 依赖它的卡 |
|---|---|---|
| `pet.lip{character, level, form}` | ✅ v1 已有 | S2（消费）、S3b（生产） |
| `pet.lip.at` + `seq`（落后 >120 ms 丢帧、静音 180 ms 归零） | ✅ **v2 已冻结**（`contracts.md` §2.5） | S2（消费）、S3b（生产） |
| `pet.ready.motion_groups{组:[名…]}`（含归一化规则） | ✅ **v2 已冻结**（§2.6） | S2（生产）、S4（消费） |
| 信封 `trace` | ✅ v2 已冻结（§1） | 全体（可选） |
| 每次 `welcome` 后重发 `pet.ready`；host 重放视图 | ✅ v2 已冻结（§2.7） | S2（pet 侧）、S6（host 侧） |
| `pet.action{character, tag, source}` | ✅ v1 已有 | S2、S4 |
| `pet.emotion{...}` / `pet.bubble{...}` / `pet.view{...}` | ✅ v1 已有 | S2、S4 |

> **v2 已冻结，没有待定项了**。字段语义以 `contracts.md` 为准；`python -m shared.contracts` 会校验
> payload（缺必填键 / 枚举错 / 超范围），写错会当场红，不用等运行时。

---

## 4. 任务卡

### S2 · T1 移植型 · `pet/`

**一句话目标**：把 BandoriPet 的载体层搬进来并封装，接受总线指令播动作/表情/口型，像素级可点、可拖、不闪不卡。

**开工必读**：`directive-S2.md`（最新在最上面）→ `ARCHITECTURE.md` §2.4 + §3.2 + §11 → `contracts.md` §2.5/§2.6 → 本卡。

**独占可写**：见 §2.1 的 `pet/**` 行。

**依赖契约**：`pet.ready{...}`（生产，**v2 起要带 `motion_groups`**）、`pet.lip`（消费，**v2 起按 `at` 排程**）、`pet.action`、`pet.emotion`、`pet.expression`、`pet.view`、`pet.window_fx`、`pet.bubble`、`pet.hit`（生产）、`pet.motion.finished`（生产）、`pet.error`（生产）。重连后**必须重发 `pet.ready`**（`contracts.md` §2.7）。

**接缝（首脑已提供，别自己造）**：Qt 主线程 ↔ 后台 asyncio 循环一律用 `shared/loopbridge.py`：
`AsyncLoopThread`（后台跑 loop：`submit` 拿结果 / `spawn` 发出去不等）、`Mailbox`（线程安全单向队列，主线程定时器 `drain`）、
`Ticker`（无 Qt 的自证脚本用）。**渲染器与 Lua 运行时只在主线程碰**；async 侧只准 `Mailbox.put`。
S6 会复用同一套，路径与 API 不许改。

**不许做**：
- 不许重写 Lua 引擎、不许写 MOC/MOC3 解析器（引擎与格式解析**原样搬** `dig/upstream` 的 `.lua`，**不许用 `.ljbc`**）。
- 不许搬 BandoriPet 的业务钩子（多开同步 / i18n / platform_patch / QQ / 托盘）。
- 不许渲染器跨线程调用（Qt 主线程独占，硬规则）。
- 不许在总线回调里做阻塞 IO。
- 不许碰 `host/**`、`shared/**`、`resources/models/**`。

**自证命令（收工必须把这些输出贴进 `progress-S2.md`）**：
1. `python pet/selfcheck.py --report` → 打印 `format / motion_names 数 / motion_groups / expression_names / hit_areas`。
   **v2 要求 `motion_groups` 非空**，且归一化正确：`smile01→smile`、`mtn_smile01_C/L/R→smile`、`nf_left→nf`（`contracts.md` §2.6）。
2. `python -m host.main --spawn-pet --demo --seconds 20` → 贴出「窗口出现 + 动作命中 + `pet.motion.finished` 回执 + 口型帧率」的日志。
3. `python pet/selfcheck.py --profile` → 贴 `paintGL` 耗时（目标 < 8 ms）。
4. `python pet/selfcheck.py --soak 30min` → 贴内存起止值（目标回落基线 ±15%）。
5. 手动两条：点空白区域能点到桌面图标；点角色头部上报 `pet.hit{area:"head"}`。

**交付**：`pet/**` 代码 + `docs/progress-S2.md` + **`docs/port-notes.md`**（必须写清「改了 BandoriPet 哪些文件/哪些行、为什么」，为将来换引擎留 diff 依据）。

**预置风险**（先看，别踩）：
- `lupa` 必须带 LuaJIT（`lupa.luajit21`），否则 `require("ffi")` 失败、整窗起不来 → 这是**一号前置风险**，起不来先查它。
- 穿透有两套机制（`WM_NCHITTEST` + `WS_EX_TRANSPARENT` 轮询），A/B 都要做，否则 Win10/11 表现不一。
- 拖拽在 150% DPI 下会漂移：子控件增量 → 宿主 `move` + DPI 重锚。
- `moc` 与 `moc3` 动作名两套（`smile01` vs `mtn_*_C`），模糊匹配要覆盖两种。
- `resources/models/mashiro` 是 **junction**，打包会炸；开发期可用，别写死路径。

---

### S3a · T2 新建型 · `host/voice/`（听的一半）

**一句话目标**：常开麦 + 本地 KWS/VAD + 热键 + faster-whisper 转写，稳定出字、能被打断、不自听。

**开工必读**：`ARCHITECTURE.md` §7 + §3.1（线程模型）；`contracts.md` §2.2（口型语义，你只读不产）；`TASKS.md` S3（听）；本卡。

**独占可写**：`voice/{capture,kws,vad,asr,service_listen}.py` + `voice/selfcheck_s3a.py` + `tests/test_voice_asr_s3a.py`。

**依赖契约**：**不产任何 `pet.*` 消息**。产 `AsrBackend` 事件（`on_wake / on_partial / on_final`），供 S4 消费。

**不许做**：
- 不许碰 `voice/gsv.py`、`splitter`、`translate`、`player`、`viseme`、`policy`、`service_speak.py`（S3b 的）。
- 不许碰 `pet.*` 消息、不许自己发口型。
- 不许写编排（谁决定要不要应答归 S4）。
- 不许自己 pip install（faster-whisper / sherpa-onnx / onnxruntime / sounddevice 由首脑统一装）。
- 不许在音频回调里做重活（只 copy + 入队）。

**自证命令（贴进 `progress-S3a.md`）**：
1. `python voice/selfcheck_s3a.py --devices` → 贴设备枚举结果。
2. `python voice/selfcheck_s3a.py --mic 10` → 贴「唤醒命中时间戳 / VAD 切段 / ASR 文本 / 三段耗时」（目标：唤醒→在听 < 200 ms；说完→出字 < 1.5 s）。
3. `python voice/selfcheck_s3a.py --self-hearing` → 贴日志，**证明播放期间采集被暂停**（自听抑制）。
4. `python voice/selfcheck_s3a.py --hotkey` → 贴「热键压过常听，任一时点可录」的日志。
5. `python voice/selfcheck_s3a.py --soak 1h` → 贴内存/CPU（目标 CPU < 5%、内存平稳）。

**交付**：上述代码 + `docs/progress-S3a.md` + `tests/test_voice_asr_s3a.py`。

**预置风险**：faster-whisper 首次加载模型数秒（必须启动预热 + 常驻）；中/日混说语言要**固定**（别让它自己检测）；KWS 权重需下载（体积提前确认）；无麦克风时要有 `--mic 0` 之类可测的降级路径。

---

### S3b · T2 新建型 · `host/voice/`（说的一半）

**一句话目标**：GPT-SoVITS 逐句合成 + 播放队列 + 打断 + 口型，首音快、不爆音、能随时掐断。

**开工必读**：`ARCHITECTURE.md` §8（GSV 全参数）；`contracts.md` §2.2（`pet.lip` 你是生产端，含 ⏳`at`）；`TASKS.md` S3（说）；`resources/tts/` 下的 `voices.json`、`spec/gsv-api.md`、`VOICE-POLICY.md`、`tools/probe-gsv.py`；本卡。

**独占可写**：`voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}.py` + `voice/selfcheck_s3b.py` + `tests/test_voice_gsv_s3b.py`。

**依赖契约**：**产** `pet.lip{character, level, form, at}`（⏳ `at` 待冻结 A1）；**定义** `TtsBackend`（S4 等它稳定后开工，所以接口要早定、早写进 `progress`）。

**不许做**：
- 不许碰 S3a 的六个文件。
- 不许自己造口型节奏（必须按 A1 的时基发；A1 未冻结前只做内部实现，不发总线）。
- 不许把三道检查放到翻译之后（**顺序写死：该不该出声 → 服务在不在 → 文本够不够 → 才翻译 → 才合成**）。
- 不许自己做流式合成（GSV 短句非流式，靠分句 + 队列压首音）。
- 不许自己 pip install。
- 不许改人设文本（朗读层规则只放 `tts_text.py`，空实现起步，S7 才填）。

**自证命令（贴进 `progress-S3b.md`）**：
1. `python voice/selfcheck_s3b.py --probe` → 贴「服务未起 / 权重未设 / 参考音频缺失」三种具体错（各截一段）。
2. `python voice/selfcheck_s3b.py --speak "……嗯。我在。"` → 贴日志，**证明跳过发生在翻译之前**（不翻译、不合成）。
3. `python voice/selfcheck_s3b.py --latency` → 贴 30 字句「首音时延」表（目标 < 1.5 s，本地 GPU）。
4. `python voice/selfcheck_s3b.py --lip-dump` → 贴 `at/level/form` 序列，证明静音 180 ms 归零、闭口音 `level ≤ 0.04`。
5. `python voice/selfcheck_s3b.py --abort` → 贴「播放中打断 → 300 ms 内静音 + HTTP 被 close」的证据。

**交付**：上述代码 + `docs/progress-S3b.md` + `tests/test_voice_gsv_s3b.py` + **`TtsBackend` 接口签名**（S4 要用）。

**预置风险**：GSV 首次合成含加载（十几秒）→ 必须启动预热；`9880` 当前**未启动**，联调前自己起（命令见 ARCHITECTURE §8.1）；打断时 HTTP 会挂死 → 得 close response，否则线程/连接泄漏；播放设备被占要有一次切换重试。

---

### S4 · T2 · `host/brain/` + `host/memory/`（M3 之后开）

**前置**：S3b 的 `TtsBackend` 接口定稿（否则返工）+ 契约 v2 冻结。
**边界**：只写 `host/brain/**`、`host/memory/**`；`characters/` 只许**末尾追加**，不许重排。
**硬红线**：不许把人设换成 `compiled.md`；不许把「慌张/结巴」写回人设；**不许做 80 字硬截断**。
**自证**：system 第一段逐字等于 `characters/<display>/*.md` 拼接 → 断言可自动化；改 md 不重启即生效；`（动作）`/`*动作*`/emoji 被清掉但动作标签不丢。

### S5 · T2 · `host/senses/` + `host/proactive/`（M3 之后开）

**前置**：S4 的生成接口稳定。
**边界**：只写这两个目录 + `resources/senses/app_map.json`、`resources/proactive/rules.json`。
**硬红线**：不许截图；**进程名/窗口标题不许出现在台词里**；静默时段内不主动。
**自证**：9 类状态分类的实测日志；`NO_SPEAK` 不消耗冷却的证据；关掉 `enabled` 后完全安静。

### S6 · T3 集成型 · `host/main.py` + `host/ui/`（M3 之后开）

**前置**：S2/S3/S4 至少各有一个可跑的模块。
**边界**：`host/main.py` 归它（**是它唯一能动别的模块入口的地方**，但只许编排、不许改模块内部）；`resources/index/model_index.json` 归它。
**硬红线**：不许为接线改上游模块（要改走申请）；关主程序时 pet 子进程必须被清掉（不许留孤儿）。
**自证**：双击起、托盘项全可用、改设置即时生效、杀主进程后无孤儿 `pet.exe`。

### S7 · T4 调参型 · `voice/tts_text.py` + 人设末尾（等真实样本）

**前置**：S3+S4 跑通 + 你圈出的「听着难受」样本。
**硬红线**：只作用于**朗读轨**；人设只许**末尾追加一处**；**不许删「浅仓同学／月」的称呼规则**；不许把结巴/慌张加回去。
**自证**：6 句固定输入 × 4 指标（平均字数/省略号率/结巴率/感叹号）改前改后对照表。

### S8 · T3 集成型 · `host/companion/`（M6）

**前置**：M3 跑通；`dig/app-320/companion_server.py`、`companion_security.py` 为移植基线。
**边界**：只写 `host/companion/**` + `host/ui/pairing.py`。
**硬红线**：**不许改 APK**；不许自己发明协议（照 §18 实证的那套）。
**自证**：手机发现/配对成功；`chat.send` 走同一 brain；`BPAT` 音频帧被手机播放；带 `Origin` 头 403。

---

## 5. 收工格式（唯一要求，统一 5 段）

每个会话的 `docs/progress-<会话>.md` 就写这五段，不要自由发挥：

```markdown
## 做了什么        （模块清单 + 一句话状态）
## 接口变了什么    （对契约的依赖/申请/新增；没有就写"无"）
## 自证输出        （把卡里那几条命令的原样输出贴进来，不许只说"通过了"）
## 卡在哪          （阻塞项 + 需要首脑/用户决策的具体问题）
## 下一步          （按优先级）
```

> **「自证输出」这一段是替代监督的关键**：命令不贴 = 活没干完。我不去读你的代码，我只读这段。

---

## 6. 边界冲突怎么办（一次性流程，不走长流程）

1. 分支发现「我需要动别人的文件」→ 在 `progress` 的「卡在哪」写：**要动哪个文件、为什么、最小改动是什么**。
2. 首脑裁决三选一：**授权**（你在 progress 里贴一句授权记录）/ **我改**（`shared/` 类）/ **换个做法**（不改文件也能过）。
3. 涉及契约 → 我改 `contracts.md` + `contracts.py` + `PROTOCOL_VERSION += 1`，跑三条回归，然后通知另外两路。
4. 架构级 → 写 `docs/adr/ADR-0xx-*.md`，我确认。

---

## 7. 一页速查

| 你是谁 | 类型 | 只写这些 | 一号风险 | 我只看这段 |
|---|---|---|---|---|
| S2 | T1 移植 | `pet/**` | lupa 无 LuaJIT | `port-notes.md` + 自证输出 |
| S3a | T2 新建 | `voice/{capture,kws,vad,asr,service_listen}` | 自听 / whisper 预热 | 自证输出 |
| S3b | T2 新建 | `voice/{gsv,splitter,translate,player,viseme,policy,tts_text,service_speak}` | GSV 首音 / 打断泄漏 | 自证输出 + `TtsBackend` 签名 |
| S4 | T2 | `host/brain/**`、`host/memory/**` | 人设被换/被截断 | 人设断言 + 自证输出 |
| S5 | T2 | `host/senses/**`、`host/proactive/**` | 深夜措辞 / 泄露进程名 | 自证输出 |
| S6 | T3 集成 | `host/main.py`、`host/ui/**` | 孤儿进程 | 自证输出 |
| S7 | T4 调参 | `voice/tts_text.py` + 人设末尾 | 把人设治没了 | 改前改后对照表 |
| S8 | T3 集成 | `host/companion/**` | 协议自己发明 | 自证输出 |
