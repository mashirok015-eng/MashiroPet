# 任务分解与分支会话清单 v1

> 配套：[`ARCHITECTURE.md`](ARCHITECTURE.md)（架构基线）。本文件定义**要解决什么问题、谁来解决、怎么算解决**。
> **v1.1 变更**：载体路线定为「**直接移植 BandoriPet 的载体层，不自研引擎**」（见架构 §2.4）。S2 的任务因此从「写渲染器」改为「移植 + 封装 + 接总线」；S1 的 `Renderer` 协议保留，用于隔离许可与将来换引擎。
> 原则：一个目录一个会话；跨目录只走契约；每个会话开工先读架构，收工写进度。

---

## 1. 要解决的问题（问题域分解）

按「技术难点密度」排序，而不是按模块：

| # | 问题域 | 具体要解决什么 | 难点在哪 | 归属 |
|---|---|---|---|---|
| P1 | **载体移植与窗口** | 把 BandoriPet 的载体层（LuaJIT 引擎 + adapter + 渲染控件 + 动作执行器）搬进来并接总线；透明窗、穿透、拖拽、多屏 | 剥离它的业务依赖（多开/i18n/platform_patch）；Win32 穿透要两套机制；DPI 拖拽漂移；moc/moc3 两套动作名 | S2 |
| P2 | **常听语音输入** | 常开麦 + 本地 KWS/VAD + 唤醒词开关 + 热键 + **自建本地 ASR** | 误触发、自听（TTS 回灌）、**没有现成 ASR 可复用**（必须自建）、延迟 | S3 |
| P3 | **语音输出** | 分句 + GPT-SoVITS 逐句合成 + 播放队列 + 打断 + 口型（音频 rms × 文本 viseme） | 首音延迟（GSV 整句 1–3 s）；打断时 HTTP 挂死；口型自然度 | S3 |
| P4 | **对话质量** | LLM 编排、动作标签协议、情绪、**pet 原生人设（A_*.md + soul.md）+ 用户身份注入（浅仓月）**、记忆注入 | 模型不听话（多标签/括号描写）；动作词表与模型同步；口癖与人设保真的平衡 | S4 |
| P5 | **主动性与感知** | 前台窗口/进程/空闲采样 → 状态分类 → 规则调度 → 主动开口 | 时机（不烦人）、不重复、深夜场景的措辞分寸 | S5 |
| P6 | **资源与换装** | 角色×服装索引、预取、缓存、人设/参考音频组织 | 首次加载时间、内存、扫描缓存失效 | S2 + S4 |
| P7 | **集成与体验** | 托盘/设置/聊天窗/气泡、开机自启、崩溃恢复、打包 | 多进程生命周期、配置多写合并 | S6 |
| P8 | **语音卫生**（延后） | 结巴、重复语气词、省略号拖音 —— **文本保人设、只收敛朗读层** | 两条改法已被否决过（见 CHANGES.md），必须量化而非凭感觉 | S7 |
| P9 | **手机端/双端**（加分项） | host 实现 APK 期望的 companion 协议（TLS 配对 + WS + BPAT 音频） | TLS 钉扎、配对二维码、协议版本漂移 | S8 |

---

## 2. 会话总览

| 会话 | 目标一句话 | 目录 | 依赖 | 建议工作量 |
|---|---|---|---|---|
| **S1 控制/架构**（本会话） | 定契约、搭骨架、验收各分支 | `shared/`、`docs/` | — | 持续 |
| **S2 载体** | **移植并封装 BandoriPet 的载体层**（不自研引擎），接总线后能播动作/口型/可点可拖 | `pet/` | S1 契约 | 1–1.5 周 |
| **S3a 听** | 常听：KWS/VAD/热键/本地 whisper/打断判定 | `host/voice/`（听的那半） | S1 契约 | 1–1.5 周 |
| **S3b 说** | GSV 合成：分句/翻译/三道检查/播放/口型 | `host/voice/`（说的那半） | S1 契约；GSV 契约已到 | 1–1.5 周 |
| **S4 大脑** | 一轮对话端到端（compiled.md 人设 + 流式 + 动作/情绪/记忆） | `host/brain/`、`host/memory/` | S1、S3 的 TTS 接口；已收到人设包 | 2 周 |
| **S5 感知/主动** | 能判断你在干什么，并挑合适时机开口 | `host/senses/`、`host/proactive/` | S1、S4 的生成接口 | 1 周 |
| **S6 界面/集成** | 托盘+设置+聊天窗+气泡，打包成能日常用的程序 | `host/ui/`、`host/main.py` | S2/S3/S4 | 1.5 周 |
| **S7 语音卫生**（延后） | 朗读层收敛（文本保人设），6 句 4 指标量化 | `host/voice/tts_text.py` + 人设 | S3/S4 跑通 + `实测样例.md` | 3–5 天 |
| **S8 手机端/双端**（加分项） | 移植 companion 协议，让现成 APK 能配对 | `host/companion/` | S1、S4；APK 已实证 | 1 周 |

**关键路径**：S1（✅ M0）→ S2（载体可静态显示）→ S3a/S3b（出声）→ S4（对话闭环）→ S5 → S6。S3a 与 S2/S3b 全部可并行；S7 等测试数据；S8 在 M3 之后。

---

## 3. 各会话详细任务

### S1 控制/架构（本会话 · 已收尾）

**已交付**
- `docs/ARCHITECTURE.md`（架构基线，18 节）、`docs/TASKS.md`（本文件）、`docs/contracts.md`（总线契约）、`docs/HANDOFF.md`（交接）
- 决策记录 ADR-001~012
- **M0 骨架全部代码**：`shared/{contracts,bus,config,paths}.py`、`host/main.py`、`pet/main.py`
- 三个测试：`tests/test_contracts_schema.py`、`tests/test_bus_roundtrip.py`、`tests/m0_smoke.py`（**全部通过**）
- 素材归位：62 角色人设、mashiro 58 套模型（junction）、GSV 契约与 8 条参考音频、`voices.json`

**M0 验收结果（已达成）**
- 契约自检：20 种消息 roundtrip OK
- 进程内总线：握手 / 双向投递 / 回环 / LIP 100 帧合并为最新 / 错误 token 被拒
- **跨进程冒烟**：host 起、pet 连、`pet.ready` 上报真实模型（motions=37, expressions=11）、`[smile]` 模糊命中 `smile02`、回执 `pet.motion.finished`、bubble/view 双向通

**交接**：见 `docs/HANDOFF.md`。下一任首脑从它开始读。

**第一条硬约定（对后续所有会话）**：契约先于实现。发现契约不够用 → 先提改动（`contracts.md` + `PROTOCOL_VERSION += 1`），不要私下加字段。

---

### S2 载体（`pet/`）

**目标**：**把 BandoriPet 的载体层搬进来并封装**（不自研引擎），使其接受总线指令播动作/表情/口型、像素级可点、可拖、不闪不卡。

> 定位变更（v1.1）：本会话是「**移植 + 封装 + 接线**」，不是「写渲染器」。**不要重写 Live2D 引擎、不要写 MOC/MOC3 解析器。**

**输入**
- 架构 §2.4（搬什么 + 许可）、§4/§5（契约）、§11（资源库）
- 源文件（`D:\mashiro dsh\dig\app-320\`，编译/移植基线）：
  `live2d_widget_base.py`、`live2d_lua_adapter*.py`（4 个）、`live2d_surface_format.py`、`live2d_quality.py`、`qt_gl.py`、`lua_hit_area_projection.py`、`custom_hit_area_state.lua`、`live2d_platform_manager_override.lua`、`third_party\Live2D-v2-Lua\**`
- 引擎源码（可读、更利于调试）：`D:\mashiro dsh\dig\upstream\`（LGPL-3.0）
  > **⚠️ 2026-11 由 S2 实测更正**：`dig\app-320\third_party\Live2D-v2-Lua\` **不存在**，全盘 `.ljbc` 数量为 **0**。
  > 引擎只能取自 `dig\upstream\live2d\`（108 个 `.lua` / 595 KB）＋ app 侧 2 个 Lua 补丁
  > （`live2d_platform_manager_override.lua`、`custom_hit_area_state.lua`）。上一行清单里的
  > `third_party\Live2D-v2-Lua\**` 作废。
- 你提供的模型资源库（角色×服装；至少一个 Cubism 2.1 + 一个 Cubism 3/5 样例）
- 现成调试素材：`D:\mashiro dsh\dig\models\mashiro\`（真白 58 套，已解包）

**移植步骤（按顺序做，每步可验收）**
1. **原样落地**：`third_party/live2d-v2-lua/`（用 `dig\upstream` 的 `.lua`，不要用 `.ljbc`，方便调试）+ 把 4 个 adapter 与 `live2d_widget_base` 放进 `pet/render/`，先不做任何改动，跑通「静态显示一个模型」。
2. **剥依赖**：去掉 BandoriPet 专属引用（`platform_patch`、`process_utils`、`i18n`、`app_base_dir`），换成本项目 `shared/paths.py`；把 `_live2d_quality` 的 profile 表保留但配置化。
3. **接口化**：抽出 `Renderer` 协议（`load_model/resize/draw/set_param/start_motion/set_expression/hit_test/dispose`），`BandoriPetRenderer` 作为唯一实现；**其它模块只准用协议**。
4. **接总线**：`pet/main.py` 起 WS 客户端 → 收 `pet.*` → 投递到主线程队列 → 16 ms 定时器应用（渲染器绝不跨线程）。
5. **动作执行器**：把 `pet_window.py` 里 `_on_chat_action` / `_start_motion_now` / `_safe_start_motion` / `_safe_set_expression` / `_restore_default_*` / `_find_motion` / `_find_expression` 抽成 `pet/act.py`（≈300 行，逻辑照搬，去掉 Qt 以外的业务依赖）。
6. **口型**：`_apply_lip_sync` → `pet/lip.py`（0.55/0.45 低通 + 180 ms 归零）。
7. **窗口外壳**：穿透两套机制（`WM_NCHITTEST` + `WS_EX_TRANSPARENT` 轮询）、拖拽（子控件增量 → 宿主 `move` + DPI 重锚）、多屏位置、`WS_EX_NOACTIVATE`/`TOOLWINDOW`、DWM 去圆角。
8. **气泡**：`pet/bubble.py`（跟随窗口 + 淡出），这是新增，BandoriPet 没有。
9. **降级**：`.zst` 与目录两种资源路径都要能读；读失败时**退回像素小人**（`pet/pixel_fallback.py`，可选，M0 前不做）。

**产出**
- `pet/main.py`：进程入口 + 总线客户端 + 单实例保护
- `pet/window.py`：`QOpenGLWidget` 宿主窗口（透明/无边框/置顶/不吃焦点）+ 双穿透 + 拖拽 + 多屏
- `pet/render/`：`Renderer` 协议 + `BandoriPetRenderer`（移植件）+ 资源加载（目录 / `.zst`）
- `pet/act.py`：动作执行器（模糊匹配三级、guard token、8 s 硬清、1.8 s 起轮询回 idle、表情保持 5 s、click 分桶）
- `pet/lip.py`、`pet/bubble.py`
- `pet/pixel_fallback.py`（可选，最后做）
- `docs/progress-S2.md` + `docs/port-notes.md`（记录「改了哪些、为什么」，方便将来换引擎时 diff）

**验收（逐条可测）**
1. `pet.exe --model <dir> --character X` 起窗，模型正确显示（含裁剪蒙版、透明区）。
2. 总线发 `pet.action {tag:"smile"}` → 播 smile01/02/03 中随机一个，播完回 idle。
3. 发 `pet.emotion` → 表情+动作+窗口抖动都发生；连发 5 次不串味（guard token 生效）。
4. 发 `pet.lip` 30 Hz 序列 → 嘴型跟随，停 200 ms 自动闭合。
5. 点空白能点到桌面图标；点角色能上报 `pet.hit {area:"head"}`。
6. 拖到第二块屏、改 150% 缩放后位置正确、不漂移。
7. `pet.ready` 上报的 `motion_names` 与模型文件一致（S4 用它生成提示词）。
8. 连续运行 30 min，内存无持续增长（切 3 次服装后回落到基线 ±15%）。
9. `--profile` 打印 `paintGL < 8 ms`。
10. **`port-notes.md` 能说清「我们改了 BandoriPet 哪些行、为什么」**（为将来换引擎留 diff 依据）。

**不做**：LLM、TTS、托盘、设置页、多开同步（多开只预留接口）；**不重写引擎**。

**关键风险**
- **许可**：搬进来即 GPL-3.0（引擎 LGPL-3.0）→ 闭源分发不可行；靠 `Renderer` 协议兜底（见架构 §2.4）。
- `lupa` 必须是带 LuaJIT 的 wheel（`lupa.luajit21`），否则 `require("ffi")` 失败、整个渲染起不来。
- BandoriPet 的代码里混着大量业务钩子（多开、i18n、platform_patch），**剥离不干净会牵连一堆依赖** —— 建议先只搬「渲染 + 窗口 + 动作」三条线，其余一律不搬。
- `moc3` 与 `moc` 的动作名不同（`mtn_*_C` vs `smile01`），执行器的模糊匹配要覆盖两种。

---

### S3 语音（已拆为 **S3a 听** / **S3b 说**，两个会话并行）

| 子会话 | 负责 | 目录 | 依赖 | 工作量 |
|---|---|---|---|---|
| **S3a 听** | 麦克风常开、KWS 唤醒词（可开关）、VAD 判停、热键、**本地 faster-whisper 转写**、打断判定 | `host/voice/`（`capture/kws/vad/asr/service`） | S1 契约 | 1–1.5 周 |
| **S3b 说** | 分句器、**GPT-SoVITS 客户端**（设权重/探针/20 参数）、三道检查（VOICE-POLICY）、中→日翻译、`sounddevice` 播放队列、口型（rms × viseme） | `host/voice/`（`gsv/splitter/translate/player/viseme/policy`） | S1 契约；已收到 GSV 契约 | 1–1.5 周 |

> 同一目录 `host/voice/`，但**文件不重叠**；两边各写 `progress-S3a.md` / `progress-S3b.md`。
> 共同契约：`contracts.pet_lip`（S3b 产 / S2 收），语义见 `docs/contracts.md` §2.2。

**目标**（两个子会话合起来）：常听能稳定出字、GSV 能低延迟出声、口型对得上、随时能打断。

**输入**
- 架构 §7（ASR）/§8（TTS，已锁定 GSV）
- **已收到**：`dig\packs\persona-tts\…\tts\`（GSV 契约 20 参数、权重路径、8 条参考音频、`probe-gsv.py`、`VOICE-POLICY.md`）
- 参考实现（只读）：`dig\app-320\tts_manager.py`（**注意它是 Qwen3TTS，不是 GSV**，只借「分句/队列/打断」结构）、`asr_manager.py`（录音/上传结构）

**产出**
- `voice/capture.py`：麦克风采集（16 k mono float32，环形缓冲、设备枚举、可选 ASIO）
- `voice/kws.py`：本地唤醒词（sherpa-onnx，词表可配；<100 ms 出结果）
- `voice/vad.py`：silero-vad（min_speech 250 ms / min_silence 600 ms / pad 200 ms / 最长 20 s）
- `voice/asr.py`：**本地 faster-whisper**（`int8`，模型常驻 + 启动预热）+ `AsrBackend` 接口（远端实现留空）
- `voice/gsv.py`：**GPT-SoVITS 客户端**——`set_weights()`（启动时设 GPT/SoVITS 权重）、`set_refer_audio()`、`tts()`（20 参数，`POST /tts`，`media_type=wav`，超时 120 s）、`probe()`（30 s 缓存）
- `voice/policy.py`：VOICE-POLICY 的三道检查（该不该出声 / 服务在不在 / 文本够不够），**跳过发生在翻译之前**
- `voice/translate.py`：中文→日语（aux 模型，只输出译文，保留语气，不输出标签）
- `voice/splitter.py`：分句（标点 + 单句 ≤30 字中日文分别上限 + 短句合并）
- `voice/player.py`：`sounddevice` 播放队列 + `generation` 打断 + 设备选择
- `voice/viseme.py`：文本 → viseme → 每块音频均摊 → `(level, form)`
- `voice/tts_text.py`：**`normalize_for_tts()` 空实现 + 开关**（S7 填规则；只作用于朗读轨）
- `voice/service.py`：`VoiceService`（`listen()/speak(text)/abort()/on_partial/selfcheck()`）

**验收**
1. 常听 + 唤醒词开：说「小真白」→ 200 ms 内状态灯变「在听」→ 说一句 → 静音 600 ms 后出文本。
2. 常听 + 唤醒词关：直接说话也能出文本；有「是否在对我说话」初筛（可关）。
3. 热键按住/松开任一时刻都能录音，且压过常听。
4. GSV：30 字句首音 < 1.5 s（本地 GPU）；连续 3 句无爆音/无重叠；`probe()` 能报「权重未设/参考音频缺失/服务未起」三种具体错。
5. 播放中打断 → 300 ms 内静音，未完成的 HTTP 请求被 close（无线程/连接泄漏）。
6. 口型：`level` 与音量同步、`form` 在圆唇/咧唇/闭口可辨；静音 180 ms 归零。
7. 三道检查生效：`……嗯。我在。` 这种短句**不翻译不合成**（日志能证明「跳过发生在翻译前」）。
8. GSV 不在线 → 只出文字、不翻译、不重试；恢复后自动可用。
9. 常听 8 h 内存平稳、CPU < 5%（KWS+VAD 常驻 + whisper 按需）。

**不做**：训练 TTS/ASR 模型；唤醒词训练（用现成 KWS 权重 + 自定义词表）；语音克隆。

**关键风险**：GSV 首次合成含加载（十几秒）→ 必须启动预热；faster-whisper 中/日混说语言要固定；播放时自听要暂停采集；唤醒词误触发。

---

### S4 大脑（`host/brain/` + `host/memory/`）

**目标**：一轮对话从输入到「文字 + 动作 + 情绪 + 语音任务」全部产出，且人设不崩。

**输入**
- 架构 §6（流程）/§10（人设，已锁定为 **pet 原生结构**）
- **已就位**：`app\resources\characters\`（62 个角色目录，`A_*.md` + `soul.md`；真白已追加「与浅仓月」一节，见 `characters\persona-notes.md`）
- **已就位**：APK 里的 `assets/prompt.json`（62 角色的 `{identity, action_rules, tags}` + `core_tags` + `common_rules`）
- **不要用**：`docs\inputs\persona-astrbot\compiled.md`（那是 QQ bot 的另一套结构，仅作参考，禁止塞进 system）
- 参考实现（只读）：`dig\app-320\llm_manager.py`（`_load_character_md_prompt` / `build_system_prompt`）、`emotion_behavior.py`、`relationship_memory.py`

**产出**
- `brain/llm_client.py`：OpenAI 兼容流式（chat_completions；`responses` 预留）、思考分离、错误可读化
- `brain/persona.py`：**pet 原生加载器**——`characters\<display>\*.md` 排序拼接（`A_` 在前）+ `soul.md`，`lru_cache` 按 `(path, mtime_ns, size)` 失效 + 启动日志打印「已加载：人设 N 字 / 指纹 xxxx」
- `brain/user_identity.py`：注入 `【用户身份】用户是{user_name}` / `【用户视角设定】{pov_custom_prompt}` / `【最高优先级用户自定义系统指令】`（三处，照 §10.3），`user_name=浅仓月`
- `brain/prompt.py`：按 §10.2 的**九段装配顺序**拼 system；动作词表**双源合并**（`pet.ready.motion_names` ∩ `prompt.json.tags` + `motion_glossary.json`）
- `brain/context_blocks.py`：`【现在】/【之前发生过什么】/【关于浅仓月，你记得的】/【刚查到的资料】` —— **只在有内容时出现**，且**追加在最后一条 user 末尾**（不塞 system，保前缀缓存）
- `brain/postprocess.py`：抽标签 → 去括号/旁白/句首前缀/markdown/emoji（**不做 80 字硬截断**，篇幅由人设自己管）
- `brain/actions.py`：`parse_action_tags` / `consume_stream_action_tags`（半截缓冲）/ 白名单校验 / 模糊匹配兜底
- `brain/emotion.py`：13 情绪表 + 强度 + 窗口动效 + 语速（照报告 §8.1）
- `brain/turn.py`：会话状态机、历史按 token 截断（≈1200）、打断、auto_continue（可选）
- `memory/db.py` + `memory/extractor.py` + `memory/relationship.py`：§12 的表与异步抽取
- `brain/facade.py`：对外只暴露 `handle_turn(UserTurn) -> AsyncIterator[AssistantDelta]` 与 `interrupt()`

**验收**
1. 文本输入 → 首字 < 1.2 s（视模型）；流式过程中半截标签不会当成台词，也不会进 TTS。
2. 一轮只产生 ≤1 个动作；模型给多个/给中文标签时被清理并降级为随机动作。
3. **人设注入合规**：system 的第一段逐字等于 `characters\<display>\` 下按序拼接的 md（自动化断言）；改 md 后**不重启**也生效（mtime 缓存失效）；日志能打印字数与指纹。
4. **用户身份生效**：system 里能找到 `【用户身份】用户是浅仓月。` 与 `【用户视角设定】`；用固定提问测「她怎么称呼我」——应出现「浅仓同学」，亲密语境下可出现「月」，**不应大量出现裸「你」**。
5. 动作词表随模型自动同步：换一个动作名不同的模型，提示词里的动作表跟着变（不需要改代码）。
6. 输出后处理：`（动作）`、`*动作*`、`真白：`、emoji 都被去掉；动作标签不丢、不进 TTS。
7. 情绪事件字段与契约一致，`pet.emotion` 能直接消费。
8. 打断：`interrupt()` 后 300 ms 内不再产出新的 delta/语音任务。
9. 隔天对话能引用昨天的记忆条目；`outdated` 能删除旧记忆。

**不做**：不做工具调用/MCP/computer use（v1）；不做多模型路由；**不要重新设计人设格式**（`A_*.md` + `soul.md` 是既有资产，只能追加，不能重排/替换）。

**关键风险**：`A_*.md` 被重排或和 `soul.md` 合并（→ 明确禁止 + 加载器只做 `sorted` 拼接）；动作表太长挤占上下文（→ 只列当前模型有的组 + 释义一行）；把结巴/慌张描写又加回人设（→ §10.3 已明确剔除，S7 也禁止）。

---

### S5 感知与主动性（`host/senses/` + `host/proactive/`）

**目标**：知道你在干什么，并在合适的时机用合适的语气开口（尤其是深夜）。

**输入**：架构 §9；参考实现（只读）`dig\app-320\screen_awareness.py`（只借结构，不用截图）、`proactive_care_policy.py`、`alarm_manager.py`。

**产出**
- `senses/probe.py`：`GetForegroundWindow` / `GetWindowThreadProcessId` / `psutil` / `GetLastInputInfo`（每 2 s，单次 <5 ms）
- `senses/classifier.py` + `resources/senses/app_map.json`：9 类状态 + confidence
- `proactive/rules.py`：规则加载与校验（daily / interval / active window / cooldown / per-day cap / state rules / quiet hours）
- `proactive/scheduler.py`：15 s tick、并发上限、watchdog
- `proactive/generator.py`：拼 JSON 上下文 → aux 模型 → 解析台词+标签 → **NO_SPEAK** 处理 → 失败退回预置文案
- `resources/proactive/rules.json`：内置 5 条（morning / water / sedentary / late_night / bedtime）

**验收**
1. 打开一个「游戏 exe」→ 3 s 内 `state=gaming` 且上报；切到 VS Code → `coding`；离开 3 min → `idle`。
2. 深夜（23:00 后）游戏连续 30 min → 触发一次 `late_night`，措辞是「关心但不指责」，且带一个动作标签。
3. 同一规则 30 min 内不重复触发；`coding` 状态下冷却 ×2 生效。
4. 静默时段（默认 00:30–08:00）内不主动开口（`late_night` 例外，可配）。
5. 模型返回 `NO_SPEAK` → 本次静默且不消耗冷却。
6. 关掉 `proactive.enabled` → 完全安静。
7. 进程名/窗口标题**不出现**在台词里（检查生成结果）。

**不做**：截图/VLM；系统资源监控（CPU/GPU/电量）；日历/邮件接入。

**关键风险**：误判（把视频播放器当游戏）；深夜措辞分寸（需要你给一两条「你希望它怎么说」的样例）。

---

### S6 界面与集成（`host/ui/` + `host/main.py`）

**目标**：从「能跑」到「能日常用」：托盘、设置、聊天窗、气泡、自启、崩溃恢复、打包。

**产出**
- `host/main.py`：QApplication + 编排 + 单实例锁 + 子进程管理（起 pet、守护、崩溃重启）+ 优雅退出
- `ui/tray.py`：显示/隐藏、聊天、设置、常听开关、静音、退出（全部 `QTimer.singleShot(0, …)` 包裹防消息泵重入）
- `ui/settings/`：MVP 只做 6 页 —— 角色与模型、LLM、语音(TTS/ASR)、感知与主动、聊天与显示、关于
- `ui/chat.py`：聊天窗（历史、输入、重发、清空）
- 气泡渲染在 `pet/bubble.py`，host 只发文本（含淡出时长）
- `tools/pack.py`：PyInstaller/Nuitka 打包（pet 与 host 两个 exe，或一个 exe 双模式）
- 开机自启（注册表 `HKCU\...\Run`）+ 崩溃日志

**验收**
1. 双击图标 → 托盘出现 + 桌宠出现，无控制台窗口。
2. 关闭主程序时 pet 子进程一定被清掉（不留孤儿）。
3. 设置改完即时生效（换模型不重启）。
4. 托盘菜单全项可用；`keep_tray_icon_visible` 式抗 Explorer 重启。
5. 打包后单目录可运行（资源外置），首次启动有引导（选模型/填 API key）。
6. 崩溃后下次启动能提示「上次异常退出」并给日志路径。

**不做**：自动更新；安装器；多语言。

---

### S7 语音卫生（延后启动 · 双轨策略）

**目标**：让**语音听起来**不结巴、不拖省略号，同时**保住文本里的人设辨识度**。

**先读这段（血的教训，来自 `persona/CHANGES.md`）**：这个项目已经试过两次改口癖，都被用户否决了：

| 试过的方向 | 结果 | 用户原话 |
|---|---|---|
| 删结巴 + 加「能撒娇能任性 + 句子完整」 | 变成强势的人 | **「你用力过猛了，小白不会这么说话」** |
| 往回收，但示例每条加一处结巴 | 过拟合，每条都结巴 | **「怎么退了」** |

结论：**结巴/省略号不是 bug，是她的辨识度**（省略号率偏高本来就是原始人设特征）。所以 S7 **不做「治口癖」**，做的是**分层**：

| 轨道 | 处理 | 目的 |
|---|---|---|
| 文本轨（气泡/聊天记录） | **原样保留**（省略号、紧张结巴、称呼） | 保住「用户认的那个真白」 |
| 朗读轨（喂给 GSV 的文本） | `normalize_for_tts()` 收敛 | 语音不拖沓 |

> **已确认的一条因果（用户判断）**：「容易慌、紧张」「叫完自己先慌」这类人设描写，可能就是语音一直结巴的来源之一。所以 S4 在给真白加「与浅仓月」那节时**已经把这部分剔掉了**（见 `resources\characters\persona-notes.md`），S7 **不要再加回去**。

**触发条件**：S3+S4 跑通、能产出真实对话后（约 M4 之后）。

**输入（已就位 + 仍需要）**
- ✅ `app\resources\characters\仓田真白\{A_仓田真白.md, soul.md}`（**S7 的改动对象**，只能末尾追加、不能重排）
- ✅ `docs\inputs\persona-astrbot\`（QQ bot 那套：`compiled.md`、`sections\*`、`实测样例.md`、`CHANGES.md`）—— **只作参考语料与指标协议，不参与运行**
- ✅ GSV 的 `fragment_interval` 参数（省略号可交给它做停顿，而不是靠文本里堆 `……`）
- ⬜ 20–50 条「你觉得听着难受」的真实回复样本（你听语音时随手记）

**产出**
1. **诊断报告**：把口癖拆成四类来源 —— 人设表达风格层（`A_*.md` 的 PART B Layer 2）/ 通用规则约束 / 分句与 TTS 参数（`fragment_interval`、`cut3`）/ 模型本身倾向；每类给证据（引用原文 + 样本）。
2. `normalize_for_tts()` 规则表（**只作用于朗读轨**）：
   - `……` → 折叠成一个停顿（或删掉，交给 `fragment_interval=0.3`）
   - `X、X`（我、我）→ 只留一个
   - 语气词去重：`诶诶`→`诶`、`啊啊`→`啊`（词表可配）
   - 去拖音 `——`、去括号内容、去 emoji
3. **不轻易动人设**：若确需改，只允许**一次一处、追加在末尾**，改完量指标；不要删「浅仓同学 / 月」的称呼规则。
4. 评测脚本（照抄 `CHANGES.md` 协议，不自创）：
   ```
   固定 6 句：今天好累 / 我今晚要熬夜写报告 / 你有没有想我 /
              我要去睡觉了 / 明天陪我去买东西好不好 / 你是不是生气了
   四项指标：平均字数、省略号率、结巴率(X、X)、感叹号条数
   输出：改前/改后对照表（同一批输入，各 3 轮取平均）
   ```

**验收**
- 朗读轨：`X、X` 出现率 0、`……` 出现率 0、语气词连续重复 0；
- 文本轨：**四项指标与改前相比没有显著变差**（省略号率允许保持「偏高」，因为它本来就是人设）；
- 称呼：能稳定出现「浅仓同学」，亲密语境偶尔「月」，裸「你」比例下降；
- 主观：拿 `实测样例.md` 对照，人工判断「还是她」（这一条一票否决）。

**提醒**：开工前把 `实测样例.md` 里你觉得「听着难受」的那几条圈出来发给它——它需要具体样本，不是笼统描述。

---

### S8 手机端 / 双端（加分项，M6）

**目标**：让我们自己写的 host 能被用户手上那个现成 APK 连上（配对 → 对话 → 手机出声）。

**输入**
- 架构 §18（协议要点，已由 APK 反查实证）
- APK：`C:\Users\zhang\Downloads\Bandori Pet.apk.1`（`com.bandori.pet`）
- 参考实现（**可直接移植**）：`dig\app-320\companion_server.py`、`companion_security.py`、`wayland\companion_service.py`

**产出**
- `host/companion/security.py`：EC P-256 自签证书（CN=`BandoriPet-<instance8>`，10 年）+ `pinSha256 = b64(sha256(SPKI DER))` + 配对 token（一次性、120 s、只存 sha256）+ 设备 `credential_hash`
- `host/companion/mdns.py`：`_bandoripet._tcp.local.` 广播（TXT：instance/name/v）
- `host/companion/server.py`：`wss://0.0.0.0:38474/v1/ws`（aiohttp + TLS1.2，`reject Origin`）
- `host/companion/protocol.py`：req/resp/event 三种信封 + 10 个方法（`state.get/chat.send/…`）+ `BPAT` 音频帧
- `host/ui/pairing.py`：生成配对二维码（`bandoripet://pair?data=…`），手机上用 APK 内 ML Kit 扫

**验收**
1. 手机 APK 能发现 PC（mDNS）或扫二维码配对成功；
2. 手机能拉到历史（`history.list`）、发消息（`chat.send`）→ PC 走同一 brain → 流式回推；
3. 手机能收到语音（`BPAT` PCM 帧）并播放；`companion_tts_routing=both` 时 PC 也同时出声；
4. 断开重连（`X-Bandori-Device`）不需要重新配对；
5. 带 `Origin` 头的请求被 403。

**不做**：不写/不改 APK（它是现成的）；v1 不做多设备并发。

**关键风险**：APK 版本与源码协议可能不完全一致（以抓包为准）；TLS 钉扎必须与二维码一致；手机端模型来源待实测（见架构 §18.4）。

---

## 4. 里程碑与依赖

```
M0 骨架（S1）          ✅ 已完成（契约+总线+双进程握手，测试全绿）
M1 静态载体（S2）      模型显示+透明+穿透+拖拽            ← 可立刻开始
M2 出声（S3a+S3b）     常听出字、GSV 出声、口型、打断      ← 可与 M1 并行
M3 对话闭环（S4）      A_*.md 人设 → 流式 → 动作+语音       ← 依赖 M1+M2
M4 感知与主动（S5）     状态分类 + 深夜提醒               ← 依赖 M3
M5 日用（S6）          托盘+设置+聊天窗+打包+自启          ← 依赖 M3（可与 M4 并行）
M6 双端（S8）          手机 APK 配对 → 手机说话/出声        ← 依赖 M3（协议已实证）
M7 打磨（S7）          语音卫生、记忆调优、性能调优         ← 依赖 M4/M5 与真实样本
```

**并行建议**：**S2 + S3a + S3b 三个可以同时开**（只在 `pet_lip` 契约与 `pet.ready` 上耦合，已在 `contracts.md` 定死）；S4 等 S3b 的 `TtsBackend` 接口稳定后开工；S5/S6 在 M3 之后并行；S8 在 M3 之后。

---

## 5. 开工前必须先拿到的东西（已到 4/5）

| # | 内容 | 阻塞谁 | 状态 |
|---|---|---|---|
| 1 | 人设（compiled.md + sections） | S4 | ✅ **已到**（`dig\packs\persona-tts\…\persona\`） |
| 2 | TTS 契约 + 参考音频 + 权重路径 | S3 | ✅ **已到**（同包 `tts\`，GSV api_v2 全参数） |
| 3 | ASR | S3 | ✅ **不需要外部**：改为自建本地 faster-whisper（你没接触过 ASR，不依赖现成服务） |
| 4 | 手机端 APK | S8 | ✅ **已到**（协议已实证 = BandoriPet companion） |
| 5 | 模型资源库 | S2 | ✅ **已决定：v1 只用自带 mashiro（58 套）**，其它角色/服装后续再补 |
| 6 | 目标角色 / 唤醒词 / 静默时段 / 语音语言 | S2/S3/S5 | ⬜ 未定则用默认值（真白 / 「小真白」「真白」 / 00:30–08:00 / 日语） |

---

## 6. 协作规则（避免多会话互相踩）

1. **一个目录只有一个会话写**；要改别人的文件，先在 `docs/progress-<会话>.md` 里申请，并在契约里标版本。
2. 每个会话开工第一步：读 `ARCHITECTURE.md` 的对应章节 → `contracts.md` → 再写代码。
3. 收工必写 `docs/progress-<会话>.md`：今天做了什么 / 接口变了什么 / 卡在哪 / 下一步。
4. 契约改动一律走 `contracts.md` + 版本号；架构级改动走 `docs/adr/`。
5. 所有跨进程消息都要有 `trace_id`，方便对着日志查「这条动作是哪个 turn 产生的」。

---

## 7. 现在这一步要你做的三件事

1. **模型资源库**：把角色×服装发过来（至少一个 Cubism 2.1 + 一个 Cubism 3/5）。这是唯一还卡 S2 的东西；也可以先让我拿 `dig\models\mashiro\` 开工，模型后补。
2. **确认会话拆分**：S3 现在同时包含「ASR 常听（含 KWS/VAD/faster-whisper）」和「GSV 合成播放（含分句/翻译/口型/打断）」，两边都不小。建议拆成 **S3a 听** 与 **S3b 说**，各自独立验收——你同意的话我就改。
3. **确认 M0 谁来写**：我（S1）先写 `shared/contracts.py` + `shared/bus.py` + 两个空进程握手（约 1 天），S2/S3 在此基础上并行开工；还是你想直接开 S2/S3 让它们自己搭总线？

> 另外两件不阻塞、但影响默认值：**唤醒词**（默认「小真白 / 真白」）、**静默时段**（默认 00:30–08:00、日上限 8 次）。

---

## 8. 变更记录（首脑追加；最新在最上面）

### @ 2026-11-17 01:50 · S7/P8 结巴收敛：**用户裁决 = C（单轨）**

- **决策人**：用户（现任首脑 @ 01:46 问，用户 01:46 选 C「就用现在这样」）。
- **内容**：气泡/聊天**文本轨也压结巴与省略号**，不再坚持 §1 P8 的「文本保人设、只收敛朗读层」。
  已落地的实现**保持不变**：`host/brain/postprocess.py::clean_reply` 的 `_collapse_stutter` /
  `_LEADING_FILLER_RE` / `_cap_ellipsis`（全句最多 1 个「……」）＋ 人设 `A_仓田真白.md` / `soul.md:31` 的改动。
  朗读轨 `host/voice/tts_text.py::normalize_for_tts` **暂不新做**。
- **例外标注**：这是对 §1 P8 协议的一次**用户授权例外**（不是把协议改掉）。
  若将来用户改口要"双轨"，按 `HANDOVER-LEAD.md §13.3` 的 A 方案回滚（人设 + 后处理 + `tests/test_brain_s4.py` 断言一起回滚）。
- **未做（挂起）**：6 句×4 指标量化；S7 会话仍未开工。

