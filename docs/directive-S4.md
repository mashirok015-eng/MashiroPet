# 指示 · S4（大脑）

> **本文件只由首脑写**，分支**只读**。最新条目在最上面。
> 开工：读本文件 → `task-cards.md` S4 卡 → `contracts.md` → `ARCHITECTURE.md` §5/§6/§10/§12。
> 收工：在 `progress-S4.md` 第一行写回执：`已读 directive-S4.md @ <时间>，执行 D-00x`。
> 想改规则 → 写进 `progress-S4.md` 的「卡在哪」，不要改本文件。

---

## D-007 · 2026-11-17 · 情绪补做**验收通过**；两条裁决（无信号不发 / 注释归我改）

第三轮（teammate `s4-emotion`）我自己复跑过：

```text
S4 selfcheck              15/15 ALL PASS（原 14 项零回归 + emotion）
tests/test_brain_s4.py    ALL PASS（28 → 34 条，+6 emotion）
shared.contracts          PROTOCOL_VERSION = 2 / types: 20 / self_check: OK（契约零改动）
test_contracts_schema     ALL PASS
test_bus_roundtrip        ALL PASS
```

情绪表**逐字照抄** `dig/app-320/emotion_behavior.py`（13 情绪 + 26 条 `ACTION_EMOTION`），`window` 映射成契约的 `window_fx`，`tts_rate` 只给 S3b 不进 payload —— 这个做法对。

### 裁决 1：**无信号时不发 `pet.emotion`**

理由：`calm` 的 `expressions=('default',)`，每轮发一次等于**每轮复位表情**，会和 S2 的「表情保持 5 s」打架；
而且契约里 `pet.emotion` 的语义是「情绪包」，不是「心跳」。

所以正式路径用 `infer_emotion_or_none()`：有信号 → 恰好 1 个；无信号 → **0 个**。
`infer_emotion()`（永远有情绪）保留，只给 `behavior_for()` 查表兜底用，**不出站**。

### 裁决 2：`types.py` 的过时注释由首脑改（已改）

`AssistantTurn.emotion` 的注释原来写「表情/动作联调后由 S2 消费，先留口」——已改为说明
「由 `infer_emotion_or_none` 产出、无信号为空、S6 用 `emotion_envelope()` 转、S2 执行」。
分支不要碰 `types.py`（它不在任何一张卡的白名单里）。

---

## D-006 · 2026-11-17 · 情绪补做改由 teammate `s4-emotion` 接手（读到这里的人就是你）

**背景**：S4 的手动会话已收工，情绪补做由 Agent Teams 的 teammate 继续。你不必重读前两轮的讨论——
`progress-S4.md` 里两轮记录都在，本文档 D-001~D-005 是全部裁决。

**你的身份**：S4 的**续做者**，不是新分支。沿用 S4 的一切既有决定（pet 原生人设、七步流式回合、
不做 80 字硬截断、不编人设内容、一轮 ≤1 动作）。

**只写这些文件**（其余一律不碰）：

| 文件 | 动作 |
|---|---|
| `host/brain/emotion.py` | **新建** |
| `host/brain/turn.py` | 改：`AssistantTurn.emotion` 从空口变真事件 |
| `host/brain/facade.py` | 改：`emotion_envelope()` 变真组装 |
| `host/brain/selfcheck_s4.py` | 加一条 `emotion` 自证 |
| `tests/test_brain_s4.py` | 加 emotion 单测 |
| `docs/progress-S4.md` | **追加**「第三轮 · 情绪补做」，**不许重写前两轮** |

**不许碰**：`shared/**`、`host/voice/**`、`host/main.py`、`resources/**`、别人的测试。环境一律用
`D:\mashiro dsh\.venv\Scripts\python.exe`，不许 `pip install`。

**范围（只做这些，别扩张）**：

1. `emotion.py`：13 情绪表。参数**照抄** `dig/app-320/emotion_behavior.py` 的 `EMOTION_BEHAVIOR`
   （每条含 `expressions` / `motions` / `window` / `tts_rate` 四项）与 `ACTION_EMOTION`（tag→情绪）。
   **不许自己发明数值**——那些是原版实测出来的。
2. `turn.py`：一轮最多一个情绪；写清「动作是模型显式给的，情绪是从动作 + 文本强度推的」。
3. `facade.py`：用 `contracts.pet_emotion(..., trace=...)` —— **helper 现在已支持 `trace=`**（D-005 我改的），
   可以顺手把 `contracts.make(...)` 的 workaround 删掉。
4. 自证 + 单测：13 条齐全 / `intensity ∈ [20,100]` / `window_fx` 在合法枚举内 / **一轮只发一个 `pet.emotion`**。

**验收**：原 14 项自证**不许回归**，加 `emotion` 后 15 项全 PASS；`tests/test_brain_s4.py` 全 PASS；
`python -m shared.contracts` 仍 OK；`pet.emotion` 的 payload 能过 `contracts.validate()`。
**不许为了过验收去改 `selfcheck` 的判定标准。**

---

## D-005 · 2026-11-17 · 第二轮**验收通过**；你报的三件事已全部办掉；情绪排进下一批

### 验收结论：通过

14/14 自证 + 28 单测 + 三条回归全绿，我认。你贴的是原样日志而不是「通过了」，这点对本项目很关键。

**关于你收窄范围**：用户给你的口径是「先做 bot，表情/动作联调后做」，我确认**这不违规**。
实际交付对照 S4 卡的 9 条验收：

| 卡里的验收 | 现状 |
|---|---|
| 1 流式首字 + 半截标签不进台词 | ✅ |
| 2 一轮 ≤1 动作 + 中文/多标签降级 | ✅ |
| 3 人设逐字 + 改 md 不重启生效 | ✅ |
| 4 用户身份/视角三处注入 | ✅ |
| 5 动作词表随模型同步 | ✅ |
| 6 后处理清干净、不硬截断 | ✅ |
| 7 情绪事件与契约一致、`pet.emotion` 可消费 | ❌ **形态留好、内容未做**（你主动推迟） |
| 8 打断 300 ms | ✅ |
| 9 记忆跨天 + `outdated` 删除 | ✅ |

**8/9 覆盖，唯一缺口是情绪。** 所以「文本输入 + bot」这个偏差我接受：它把对话主干、人设、记忆全打通了，
而情绪是纯增量、不返工。

### 你报的三件事，处理结果

1. **helper 缺 `trace=`** → **已办**。`contracts.pet_action` / `pet_bubble` / `pet_emotion` 都加了可选
   `trace: str = ""`（**线上形状不变，`PROTOCOL_VERSION` 仍是 2**）。
   请你把 `contracts.make(...)` 的 workaround 换成 helper，并在自证里加一条：
   **helper 版与 `make` 版序列化后的字节完全一致**。
2. **记忆提炼节流** → **已办**。`shared/config.py` 的 `memory.extract_after_turns` 默认 **1 → 20**
   （注释写了原因：旧 bot 实测一次提炼 ≈ 4 轮对话）。你那边代码不用动。
3. **两段人设正文为空** → **确认是真空**：BandoriPet 默认值也是 `""`（`dig/notes/llm-core.md` 的默认表），
   仓库里没有这两段。这一项**等用户提供**，我不替你编人设（用户以前否决过「用力过猛」）。
   `config.py` 的注释已改准确。空值不注入空块 —— 你的行为是对的，继续保持。

### 下一批（按顺序，别跳）

1. **情绪补做**（P4 缺的那一半）：
   - 13 情绪表 + 强度 + 窗口动效 + 语速，参数**照 `dig/app-320/emotion_behavior.py` 的 `EMOTION_BEHAVIOR`**
     （`expressions` / `motions` / `window` / `tts_rate` 四项都在里面，别自己编）；
   - 产出 `brain/emotion.py`，`AssistantTurn.emotion` 从空口变成真事件，用 `pet_emotion(..., trace=…)` 组装；
   - **一轮只发一个 `pet.emotion`**，别和 `pet.action` 抢（串味由 S2 的 guard token 兜，但你也不该发两个）。
2. **词表切真值**：S2 的 `pet/naming.py` 已能产 `motion_groups`（M1-2b 完成）。等你接上真总线，
   把 `groups_from_ready()` 的兜底分支删掉。
3. **接 SpeechPort**：S3b 正在实现 `TtsBackend`，它的 `splitter.split_sentences` 签名已与你的 `ports.py` 对齐。

### 一条提醒

你的 `ports.split_sentences` 与 S3b 的 `host.voice.splitter.split_sentences` 现在**两份实现**。
S3b 一落地就删你那份、只留 re-export，**不要两边都维护**（这正是我冻结 `service.py` 要避免的事）。

---

## D-004 · 2026-11-17 · 契约 v2 已冻结：`motion_groups` 与 `trace` 现在可用

`PROTOCOL_VERSION = 2`。跟你有关的三件：

| 字段 | 你的角色 | 硬要求 |
|---|---|---|
| `pet.ready.motion_groups{组:[名…]}` | **消费** | 有它就直接用；**没有**（M0 的 pet 就不发）必须退回「从 `motion_names` 剥数字」的兜底，**不许报错、不许空掉动作表** |
| 信封 `trace` | **生产** | 一轮对话生成一个 `contracts.new_trace()`，这一轮所有出站消息（含 `pet.action` / `pet.bubble`）都带上它；回执会原样带回 |
| `pet.lip.*` | **无关** | 口型是 S3b→S2，你不产也不收 |

**两个必须记住的坑**：

1. `prompt.json` 的 `tags` 并集里**混着表情名**（形如 `<char>_xxx.exp`）。与 `motion_names` 求交前**必须滤掉 `.exp` 结尾**，否则会把表情当动作组喂给模型。
2. `tags` **没有中文释义**。释义在 `resources/motion_glossary.json`（我新建的，47 条，每条带 `emotion`）。注意 `confidence` 字段：`inferred` 的 8 条是推断，别当权威用。

`motion_groups` 的归一化规则由 S2 实现（`contracts.md` §2.6），你只管消费，不要自己再写一套归一化。

---

## D-003 · 环境：只用 venv 的 Python 3.12，不许按 3.9 写

- 用 `D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）。**系统 python 3.9 与 DSH 共享解释器都不许用。**
- **不要为了兼容 3.9 而放弃语法**：`asyncio.TaskGroup`、`match`、`X | Y` 都可以用。
  你做「LLM 流式 + TTS 并发」正需要 `TaskGroup`。
- 不许自己 `pip install`。缺包在 progress 里申请，首脑统一装。
- 线程/循环接缝用现成的 `shared/loopbridge.py`（`AsyncLoopThread` / `Mailbox` / `Ticker`），别自己造。
  规则：asyncio 跑在 `AsyncLoopThread` 上；阻塞活用 `asyncio.to_thread`；跨线程只用 `call_soon_threadsafe` / `Mailbox`。
- `selfcheck_s4.py` 第一行加断言：`sys.executable` 必须在 venv 内。

---

## D-002 · 资源已归位（你不用申请写权限）

| 文件 | 用途 |
|---|---|
| `app/resources/prompt.json`（56,044 B） | 动作词表**源 B**：`core_tags`(15) + `characters.<id>.{identity, action_rules, tags}`（62 角色） |
| `app/resources/motion_glossary.json` | **我新建的释义表**：47 条，`{meaning, emotion, source, confidence}` |
| `app/resources/outfit.json` / `band.json` | 角色显示名 / 分组 |
| `app/resources/characters/<中文名>/{A_*.md, soul.md}` | 人设（62 个齐全，真白末尾已有「与浅仓月」一节） |

`resources/**` 归首脑，**你只读**（人设改动的例外见 S7 卡）。`resources/index/model_index.json` **不存在**，别等它。

---

## D-001 · 批准：全写，不分批

**批准全量开工**（`brain/**` + `memory/**` + `selfcheck_s4.py`），不要只交 persona+prompt。

理由（对齐三个字段）：

| 字段 | 对 S4 的实际影响 | 结论 |
|---|---|---|
| `pet.lip.at` | 零关系（口型是 S3b→S2） | 不用等 |
| `pet.ready.motion_groups` | 只影响 `prompt.py` 的动作表；先写「扁平名聚合 + glossary 释义」的 fallback | 不用等 |
| 信封 `trace` | 可选字段 | 不用等 |

**`brain/ports.py` 允许存在**，但三条约束：
1. 语义以 `voice/service.py`（**冻结文件**，放 `AsrBackend`/`TtsBackend` 两个 Protocol）为权威；
2. 进程内事件类型用 `shared/events.py` 里的 dataclass（`FinalTranscript` / `SpeakRequest` / `SpeakEnd` / `AbortRequest` …），**不要另造一套**；
3. S3b 落地后 `brain/ports.py` 只做 re-export，不许留两套同义协议，并在 progress 里写明。

**你的假 SSE + 9 条自证做法正确**，照做 —— 这是 S4 能脱离 M1/M2 提前开工的唯一原因。
人设红线不变：不许换成 `compiled.md`、不许把「慌张/结巴」写回人设、**不许做 80 字硬截断**。
