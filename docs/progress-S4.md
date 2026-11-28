已读 directive-S4.md @ 2026-11-16 23:43（系统钟），执行 D-006 / D-005；收工前追加 D-007 裁决（无信号不发）已落地

---

# 第三轮（2026-11-17 · 情绪补做 by teammate s4-emotion）

> 身份：S4 的**续做者**，不是新分支。**没重写前两轮的代码**：对话主干/人设/记忆/动作/端口全部沿用，
> 只补「情绪」这一半（D-005 验收表里唯一的 ❌，8/9 → 目标 9/9）。
> **写入边界**：只动 `host/brain/emotion.py`（新建）、`turn.py`、`facade.py`、`selfcheck_s4.py`、
> `tests/test_brain_s4.py`、本文件；`shared/**`、`host/voice/**`、`host/main.py`、`resources/**`
> 一个字节没动，没改任何既有自证的判定标准（只加严、不加宽）。全部命令都用
> `D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14），没有 `pip install`。

## 做了什么

| D-006 要求 | 落地情况 |
|---|---|
| `emotion.py`：13 情绪表，参数照抄 | **新建**。`ACTION_EMOTION`（26 个 tag→情绪）、`EMOTION_BEHAVIOR`（13 条，每条 `expressions` / `motions` / `window` / `tts_rate`）、`_EMOTION_KEYWORDS`（12 组有序）、强度公式（基准 56/64 ＋ 有动作 +10 ＋ 连打 `!!/？？` +12 ＋ 省略号（sad/hurt/shy/tired）+8 ＋ 短句强情绪 +5，再钳 20–100）、语速缩放（`1+(rate-1)*min(1,intensity/82)`，再钳 0.75–1.25）—— **逐字照抄** `dig/app-320/emotion_behavior.py`，**没有自创一个数值**。对外 `infer_emotion(text, actions)` 输出 `{emotion, intensity, expression_tags, motion_tags, window_fx, tts_rate, source_actions}`；另给 `behavior_for()` / `infer_emotion_or_none()` / `emotion_tts_rate()` / `WINDOW_FX_ENUM`。原版表里的键名 `window` 保留原样，对外映射成契约字段 `window_fx`（枚举直接取 `shared.contracts.WINDOW_FX_KINDS`，不自己抄一份）。 |
| `turn.py`：`AssistantTurn.emotion` 从空口变真事件、一轮最多一个 | 新增第 **5.5 步**：台词定稿、动作已解析（此时动作已收敛 ≤1 个）之后调 `infer_emotion_or_none()` **一次**，写进 `AssistantTurn.emotion`（= `done.data["emotion"]`）。只在这一处推断 → 一轮在结构上只有一个情绪；**无信号时为空 dict、不发事件**（D-007，不造 `calm` 包）。`OUTCOME_EMPTY / BLOCKED / ERROR / INTERRUPTED` 也不发情绪（没说完的话不表达情绪）。注释写死分工：**动作是模型显式给的 `[tag]`（经白名单收敛 ≤1 个），情绪是从「动作 + 文本强度」推出来的**（动作优先、关键词兜底）。 |
| `facade.py`：`emotion_envelope()` 真组装 | `emotion_envelope(done["emotion"], trace=done["trace"])` 一行组装 `pet.emotion`（`contracts.pet_emotion(..., trace=...)`）；契约只取 `intensity / motion_tags / expression_tags / source_actions / window_fx`，`tts_rate` **不进 payload**（给 S3b 当 `SpeakRequest.speed`）。**无信号（空/None 且未显式给字段）返回 `None`**，调用方跳过发送（D-007）。并按 D-005 第 1 条**删掉 `contracts.make(...)` 的 workaround**：`action_envelope` / `bubble_envelope` / `emotion_envelope` 三个全部改用带 `trace=` 的 helper。 |
| `selfcheck_s4.py`：加 `emotion` 自证 | 新增第 15 项 `emotion`：13 条齐全（逐条查四个字段/窗口枚举/语速范围）＋ 12 条可由动作/关键词推出、calm 走内部查表兜底 ＋ 强度/语速边界 ＋ **有信号 → 一轮恰好 1 个 `pet.emotion`（`contracts.validate()` 空）；无信号 → 0 个（不发明情绪）**，保留「一轮 ≤1」断言（单 dict ＋ delta 流无额外情绪载体 ＋ 动作 ≤1）。另把 `contract` 项按 D-005 **加严**：断言 helper 版与 `contracts.make` 版**序列化字节完全一致**（3/3）；`trace` 项把 `pet.emotion` 也纳入「同一 trace」校验。**旧 14 项标题与判定一个没改**。 |
| `tests/test_brain_s4.py`：加 emotion 单测 | +6 条（表驱动覆盖 13 条、动作/文本优先级、强度与语速公式、边界钳制、收尾「有信号 1 / 无信号 0」＋ envelope、helper 与 make 字节一致），单测 28 → **34 条全 PASS**。 |

**收工前按 D-007 追加裁决改了三处（已落地，故上表以最终语义为准）**：

1. `turn.py`：正式路径 `infer_emotion()` → **`infer_emotion_or_none()`**；无信号时 `AssistantTurn.emotion = {}`（不再造 `calm` 包）。
   `infer_emotion()`（永远有情绪）**没删**：`behavior_for()` 查表还要 `calm` 兜底，但**不出站**。
2. `facade.py`：`emotion_envelope()` 在「`emotion` 为空/None 且未显式给字段」时**返回 `None`**，由调用方跳过发送；
   不发明 `calm` 兜底 —— 它的 `expressions=('default',)`，每轮发一次等于每轮复位表情，会和 S2 的「表情保持 5 s」打架。
3. `selfcheck` / 单测断言改成：**有信号 → 恰好 1 个；无信号 → 0 个（不发明情绪）**，并保留「一轮 ≤1」；
   无信号轮照样有本轮唯一 `trace`（只查 trace，不发消息）。

## 接口变了什么

**契约：零改动**（`PROTOCOL_VERSION` 仍是 2，`shared/**` 一个字节没动）。变化都在 host 内部：

```python
# 新模块 host/brain/emotion.py
EMOTIONS: tuple[str, ...]                 # 13 情绪名（原版表顺序；calm 是兜底）
EMOTION_BEHAVIOR: dict                    # 照抄；内部键仍是原版 window
ACTION_EMOTION: dict[str, str]            # tag → 情绪，照抄
behavior_for(emotion) -> {emotion, expressions, motions, window_fx, tts_rate}
infer_emotion(text, actions=()) -> {emotion, intensity(20-100), expression_tags,
                                    motion_tags, window_fx, tts_rate, source_actions}
                                    # 永远非空（无信号兜底 calm）；**内部查表/工具用，不出站**
infer_emotion_or_none(text, actions=()) -> dict    # 正式出站路径：无信号 {}（本轮不干预 → 0 个 pet.emotion）
emotion_tts_rate(text, actions=()) -> float        # 0.75–1.25
```

* **`AssistantTurn.emotion`：空口 → 真 dict**（与 `done.data["emotion"]` 同一份）。有信号轮有值；
  **无信号轮是空 dict `{}`**（D-007：不发明 `calm`、不发事件；`emotion_envelope()` 返回 `None`）。
* **`Brain.emotion_envelope(emotion=None, *, trace="", motion_tags=None, …, window_fx=None) -> Optional[Envelope]`**：
  第一个参数可以直接吃 `done["emotion"]` 整个 dict；**无信号（空/None 且未显式给字段）返回 `None`**，
  调用方跳过发送。旧的逐字段调用（显式给了 `motion_tags=` 等）仍然兼容。
* 三个出站信封的输出**字节不变**（helper 与 `contracts.make` 序列化一致，自证有断言）。
* 给 S3b 的用法：`speed = done["emotion"].get("tts_rate", 1.0)`（它不进 `pet.emotion` payload，契约里没这字段；
  无情绪轮没有这个键，取默认 1.0）。

**「无信号不发」的语义（D-007 已裁决并落地）**：原版 `infer_emotion_behavior()` 在「动作与文本都没有信号」
时返回 `{}`（宠物端本轮不干预）。brain 现在**正式路径就是原版语义**：`infer_emotion_or_none()` 返回 `{}` →
`AssistantTurn.emotion = {}` → `emotion_envelope()` 返回 `None` → **0 个 `pet.emotion`，不发空包、不复位表情**。
`infer_emotion()`（永远有情绪、无信号兜底 `calm`）只保留给 `behavior_for()` 的内部查表用，**不出站**。
断言（自证 + 单测）：有信号 → 一轮恰好 1 个；无信号 → 0 个；一轮 ≤1。

## 自证输出（原样日志）

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report

S4 大脑自证（离线假模型；契约 v2）
============================================================================
  PASS  stream       验收1/6 流式首字 + 半截标签不进台词
        首字 39 ms / 收尾 '嗯……今天也辛苦了。' / actions=['smile'] / in=1280 hit=960
  PASS  actions      验收2 一轮 ≤1 动作 + 中文/多标签降级
        多标签→['smile'] | 中文标签→['serious'] / 台词 '我在的。' | 无标签→[]
  PASS  persona      验收3a system 第一段逐字等于人设 md
        人设 9883 字 / 指纹 51996be7 / 文件 A_仓田真白.md、soul.md / 追加节 812 字
  PASS  reload       验收3b 改 md 不重启即生效
        指纹 8825edd4 → def9e397，19 → 24 字
  PASS  identity     验收4 用户身份/视角/最高优先级注入
        三处注入齐全（user_name=浅仓月）
  PASS  vocab        验收5 动作词表随模型同步
        moc 13 个标签 / moc3 2 个标签，表随模型变化
  PASS  groups       D-004 有 motion_groups 就原样消费 + 释义滤 inferred
        motion_groups 原样消费（mtn_nod、smile）/ 释义 39 条（滤掉 8 条 inferred）
  PASS  postprocess  验收6 后处理清干净且不截断
        4 个样例全对，300 字不截断
  PASS  contract     验收7 输出与契约 v2 对齐
        v2 OK：pet.action / pet.bubble / pet.emotion + trace 往返通过；helper 与 make 字节一致（3/3）；pet.emotion 过 validate
  PASS  emotion      验收7 13 情绪表 + 有信号才发 pet.emotion
        13 情绪齐全（happy、excited、soft、shy、angry、annoyed、sad、hurt、concerned、thoughtful、surprised、tired、calm）/ intensity∈[20,100] / window_fx 合法枚举 / 有信号→一轮 1 个 pet.emotion（happy / intensity=74 / window_fx='hop' / tts_rate=1.054，validate OK）；无信号→0 个（不发明情绪）
  PASS  trace        D-004 一轮一个 trace 贯穿出站消息
        trace=a5a968e4 贯穿 action/bubble/回执/turn_traces，下一轮已换新
  PASS  ports        D-001 S4→S3b 端口：分句/逐句/abort
        分 2 句 / 逐句 SpeakRequest / abort 与事件都通
  PASS  interrupt    验收8 打断后 300 ms 内不再产出
        打断后 0 个新 delta，outcome=interrupted
  PASS  memory       验收9 隔天记忆 + outdated 删除
        隔天引用 ✓ / outdated 删除 ✓ / 规则兜底 ✓ / 闸门 ✓
  PASS  budget       附：窗口成块淘汰 + 预算
        窗口 40 条（floor 前移）/ 20 条长消息 → 留 6 条 912 tok（成块淘汰 + 保底 6 条）/ degraded=True
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.1 s）
```

```text
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py

  PASS  test_actions_resolve_and_group
  PASS  test_assemble_appends_blocks_to_last_user
  PASS  test_dynamic_blocks_skip_empty_and_keep_order
  PASS  test_emotion_envelope_helpers_match_make
  PASS  test_emotion_infer_from_text_and_calm_fallback
  PASS  test_emotion_infer_priority
  PASS  test_emotion_intensity_and_tts_scale
  PASS  test_emotion_table_complete_and_reference_values
  PASS  test_emotion_turn_one_event_and_envelope
  PASS  test_find_invalid_brackets
  PASS  test_glossary_drops_inferred
  PASS  test_history_budget_evicts_in_blocks
  PASS  test_llm_url_and_tokens
  PASS  test_memory_db_window_and_memories
  PASS  test_memory_extractor_parse_and_apply
  PASS  test_memory_gate_is_zero_token
  PASS  test_persona_concat_order_and_hot_reload
  PASS  test_persona_missing_is_readable
  PASS  test_ports_split_and_speak
  PASS  test_postprocess_clean_and_keep_persona
  PASS  test_postprocess_validate
  PASS  test_prompt_first_section_is_persona
  PASS  test_rule_relationship_moves
  PASS  test_stream_safe_clean_holds_unclosed_brackets
  PASS  test_streaming_turn_end_to_end
  PASS  test_tag_parse_and_strip
  PASS  test_tag_stream_filter_buffers_and_rejects
  PASS  test_trace_plumbing
  PASS  test_turn_action_resolution
  PASS  test_turn_gate_blocks_prompt_injection
  PASS  test_user_identity_blocks
  PASS  test_vocab_empty_when_no_model_and_no_prompt
  PASS  test_vocab_moc3_uses_real_names
  PASS  test_vocab_uses_motion_groups_verbatim
brain tests: ALL PASS
```

```text
# 回归（没动 shared/**、pet/**、别人的测试；契约零改动）
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 -m shared.contracts
  PROTOCOL_VERSION = 2 / types: 20 / self_check: OK

D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests\test_contracts_schema.py   → contracts tests: ALL PASS
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests\test_bus_roundtrip.py      → bus tests: ALL PASS

# 手动核对一条 pet.emotion（场景：模型给 [smile]、台词带省略号；走 Brain.emotion_envelope 真路径）
infer_emotion_or_none : {"emotion": "happy", "intensity": 74, "expression_tags": ["smile", "f", "wink"], "motion_tags": ["smile", "gattsu", "jaan"], "window_fx": "hop", "tts_rate": 1.054, "source_actions": ["smile"]}
payload               : {"character": "mashiro", "intensity": 74, "motion_tags": ["smile", "gattsu", "jaan"], "expression_tags": ["smile", "f", "wink"], "source_actions": ["smile"], "window_fx": "hop"}
trace                 : 06a637f1 == 06a637f1
validate              : []

# 无信号轮（D-007：不发）
infer_emotion_or_none -> {}  |  emotion_envelope(...) -> None
```

## 卡在哪

1. **`types.py` 的过时注释** → **已由首脑改（D-007 裁决 2）**：`AssistantTurn.emotion` 的注释已改成
   「`infer_emotion_or_none` 产出、无信号为空、S6 用 `emotion_envelope()` 转、S2 执行」。本分支没碰 `types.py`。
2. **moc3 的情绪命中率未测**：moc3 的动作标签是 `mtn_smile01_C` 这类全名，而 `ACTION_EMOTION` 照抄原版
   只有 moc 基名（`smile`/`nf`/…），所以 moc3 下情绪主要靠文本关键词兜底。要提升得做「`mtn_*` 剥前缀→基名」
   的映射——那是**新增规则**，不属于照抄范围，我没擅自加。真跑 moc3 前建议先测命中率。
3. **没接真总线**：`pet.emotion` 现在只是 `Brain.emotion_envelope()` 可组装（有信号给 Envelope、无信号给 `None`）；
   S6 接线时按 `facade.py` docstring 调。与 S2 的 `pet.emotion` 消费（TASKS S2 验收 3「连发 5 次不串味」）**还没联调**。
4. **`emotion` 只在 `outcome=ok` 时发**：empty/blocked/error/interrupted 都不发（D-007 后连 calm 兜底也不发）。
   若将来产品口径改「每轮必发/靠情绪复位表情」，再讨论——那是产品语义变更，不是 bug。
5. **无信号不发的语义已定稿**：不再有「兜底 `calm` vs 原版 `{}`」的待裁决项。若看到 `infer_emotion()` 返回
   `calm`，那是**内部查表 API**（`behavior_for` 用），不是出站路径；出站一律走 `infer_emotion_or_none()`。

## 下一步

1. **S6 接线**：`handle_turn` 的 `done.data` → `env = brain.emotion_envelope(done["emotion"], trace=done["trace"])`，
   **`if env is not None:` 才发**（无信号轮 = 0 条，D-007）；再 `action_envelope` / `bubble_envelope`，全部同一个
   trace。S3b 的 `SpeakRequest.speed` 用 `done["emotion"].get("tts_rate", 1.0)`（无情绪轮没有这个键）。
2. **真模型联调**：量真模型输出标签命中 `ACTION_EMOTION` 的比例；moc3 要不要加 `mtn_` 映射（见卡点 2）。
3. **与 S2 联调 `pet.emotion`** → 表情 + 动作 + 窗口抖动（TASKS S2 验收 3：连发 5 次不串味，靠 guard token）；
   同时验证「无信号轮不发」不会把 S2 的表情保持状态打断。

---

已读 directive-S4.md @ 2026-11-17 00:05，执行 D-004 / D-003 / D-002 / D-001

---

# 第二轮（2026-11-17 · 按 D-001～D-004 改造）

## 做了什么

| 首脑指示 | 落地情况 |
|---|---|
| **D-001** 全量批准 + `brain/ports.py` 允许存在 | 新增 `host/brain/ports.py`：**只** re-export `host/voice/service.py::TtsBackend` 与 `shared.events` 的 `SpeakRequest/SpeakStart/SpeakEnd/AbortRequest`，**没有另造事件或协议**；另给离线实现 `NullTts`（`available=False`，GSV 没起时只出文字）和临时分句器 `split_sentences()`（S3b `voice/splitter.py` 一落地就改成 re-export，已写在文件 TODO） |
| **D-003** 只用 venv 的 3.12；`selfcheck_s4.py` 第一行断言解释器 | `selfcheck_s4.py` **import 之后第一步**断言 `sys.executable` 在 `D:\mashiro dsh\.venv` 内（可用 `BANDORIPET_VENV` 覆盖），不在就直接 `SystemExit` 并打印正确跑法。全部自证改用 `.venv\Scripts\python.exe` 跑 |
| **D-003** 线程/循环接缝用 `shared/loopbridge.py`，阻塞活走 `to_thread`/executor | 删掉自造的 `threading.Thread`：SSE 阻塞读改走 **`loop.run_in_executor`**，结果用 `asyncio.Queue` + `call_soon_threadsafe` 回传（只投递，不碰消费端状态）。为什么不用 `Mailbox`：它的语义是「后台 put / Qt 主线程定时 drain」，这里消费端是协程；已在 `turn.py::_spawn_stream_worker` 写清理由 |
| **D-004** `PROTOCOL_VERSION=2`；`trace` 一轮一个、贯穿所有出站消息、回执带回 | `turn.py` 每轮 `contracts.new_trace()`（输入若自带 trace 则沿用）；`AssistantTurn.trace` / `done.data["trace"]` 带出；`turn_traces` 新增 `trace` 列（`_add_column` 迁移）；`facade.py` 新增 `action_envelope` / `bubble_envelope` / `emotion_envelope`，**全部带同一 trace** |
| **D-004** 有 `motion_groups` 原样消费；没有才兜底；不许报错/空表 | `groups_from_ready()`：v2 字段存在 → **原样**使用（不再归一化）；缺失 → 优先 import **S2 的 `pet.naming.build_motion_groups`**（同一条规则，避免两边分叉），再不行才用本地剥数字兜底。两种情况都不空表 |
| **D-004** `prompt.json.tags` 要滤 `.exp`；`motion_glossary` 的 `inferred` 别当权威 | `.exp` 过滤本来就有；glossary 改为**默认丢弃 `confidence=inferred`**（实测 47 条里滤掉 8 条，进 prompt 39 条），并 log 跳过的条数 |
| **D-002** 资源已归位，`resources/` 只读 | 一个字节没写；`prompt.json` / `motion_glossary.json` / `outfit.json` 全部只读使用 |

一处**需要首脑裁决的小事**（不阻塞，见「卡在哪」1）：契约 v2 只在 `Envelope` 层加了 `trace`，
`contracts.pet_action()` / `pet_bubble()` / `pet_emotion()` 三个 helper **还没有 `trace=` 参数**，
所以 brain 用 `contracts.make(Msg.PET_ACTION, trace=…, …)` 组装信封（自证已验证往返一致）。

## 接口变了什么

* **契约：零改动**（v2 是首脑冻结的，我没有动 `shared/**`，也没有私加字段）。消费 v2 的三样：`pet.ready.motion_groups`、信封 `trace`；`pet.lip.*` 与我无关。
* **新增 host 内部接口**（`host/brain/ports.py`，只给 S4 自己用，S3b 落地后收缩为 re-export）：

```python
NullTts()                                                    # TtsBackend 的离线实现（available=False）
split_sentences(text, *, max_chars=30, min_chars=4) -> list[str]
await speak_text(tts, text, *, lang="ja", speed=1.0) -> int   # 逐句 await tts.speak(SpeakRequest(...))
```

* **新增出站信封 helper**（S6 接线直接用，避免各处手拼 payload）：

```python
brain.action_envelope(tag, trace=done["trace"])          # pet.action
brain.bubble_envelope(text, trace=done["trace"])         # pet.bubble
brain.emotion_envelope(trace=…, motion_tags=[…])         # pet.emotion（情绪包后做，形状先留好）
```

* **`done.data` 新增 `trace`**；`AssistantTurn` 新增 `trace` 字段（`trace_id` 仍是本库自增 id，两者不是一回事）。

## 自证输出

```text
D:\mashiro dsh\.venv\Scripts\python.exe -m host.brain.selfcheck_s4 --report

S4 大脑自证（离线假模型；契约 v2）
============================================================================
  PASS  stream       验收1/6 流式首字 + 半截标签不进台词
        首字 51 ms / 收尾 '嗯……今天也辛苦了。' / actions=['smile'] / in=1280 hit=960
  PASS  actions      验收2 一轮 ≤1 动作 + 中文/多标签降级
        多标签→['smile'] | 中文标签→['serious'] / 台词 '我在的。' | 无标签→[]
  PASS  persona      验收3a system 第一段逐字等于人设 md
        人设 9883 字 / 指纹 51996be7 / 文件 A_仓田真白.md、soul.md / 追加节 812 字
  PASS  reload       验收3b 改 md 不重启即生效
        指纹 e3716d0e → 9865d426，19 → 24 字
  PASS  identity     验收4 用户身份/视角/最高优先级注入
        三处注入齐全（user_name=浅仓月）
  PASS  vocab        验收5 动作词表随模型同步
        moc 13 个标签 / moc3 2 个标签，表随模型变化
  PASS  groups       D-004 有 motion_groups 就原样消费 + 释义滤 inferred
        motion_groups 原样消费（mtn_nod、smile）/ 释义 39 条（滤掉 8 条 inferred）
  PASS  postprocess  验收6 后处理清干净且不截断
        4 个样例全对，300 字不截断
  PASS  contract     验收7 输出与契约 v2 对齐
        v2 OK：pet.action / pet.bubble / pet.emotion + trace 往返通过
        （helper 无 trace 参数 → brain 用 contracts.make(trace=…)，已记在 progress）
  PASS  trace        D-004 一轮一个 trace 贯穿出站消息
        trace=97c3f7f7 贯穿 action/bubble/回执/turn_traces，下一轮已换新
  PASS  ports        D-001 S4→S3b 端口：分句/逐句/abort
        分 2 句 / 逐句 SpeakRequest / abort 与事件都通
  PASS  interrupt    验收8 打断后 300 ms 内不再产出
        打断后 0 个新 delta，outcome=interrupted
  PASS  memory       验收9 隔天记忆 + outdated 删除
        隔天引用 ✓ / outdated 删除 ✓ / 规则兜底 ✓ / 闸门 ✓
  PASS  budget       附：窗口成块淘汰 + 预算
        窗口 40 条（floor 前移）/ 20 条长消息 → 留 6 条 912 tok（成块淘汰 + 保底 6 条）/ degraded=True
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（14/14 通过，5.1 s）
```

```text
D:\mashiro dsh\.venv\Scripts\python.exe tests\test_brain_s4.py
  ...（28 条全 PASS，含新增 test_vocab_uses_motion_groups_verbatim /
       test_glossary_drops_inferred / test_trace_plumbing / test_ports_split_and_speak）
brain tests: ALL PASS

# 回归（没动 shared/**、pet/**、别人的测试）
python -m shared.contracts            → PROTOCOL_VERSION = 2 / types: 20 / self_check: OK
python tests/test_contracts_schema.py → contracts tests: ALL PASS
python tests/test_bus_roundtrip.py    → bus tests: ALL PASS
```

**解释器断言实证**（D-003）：

```text
PS> python -m host.brain.selfcheck_s4 --report      # 系统 3.9 / DSH 解释器
S4 自证必须用 venv 的 Python（D-003）。
  当前解释器：C:\Users\zhang\AppData\Local\Programs\Python\Python39\python.exe
  期望在：    D:\mashiro dsh\.venv\Scripts\python.exe
  正确跑法：  & "D:\mashiro dsh\.venv\Scripts\python.exe" -m host.brain.selfcheck_s4 --report
```

## 卡在哪

1. **契约 helper 缺 `trace=` 参数**（需要首脑决定，不阻塞）：v2 只把 `trace` 加在 `Envelope` 层，
   `contracts.pet_action/pet_bubble/pet_emotion` 构造时不接受 trace，所以我只能 `contracts.make(Msg.…, trace=…)`。
   建议给这三个 helper 加一个**可选** `trace: str = ""`（纯签名、不动协议版本）；给了之后我删掉 workaround。
2. **`extract_after_turns=1`（每轮都提炼记忆）** 仍是 `shared/config.py` 的默认值 —— 归你，我不改。
   我这边有 0 token 闸门兜着（太短/纯招呼/未到轮次不调），但真跑起来建议 `extract_enabled=False` 或
   `extract_after_turns=20`（你旧 bot 的实测是「一次提炼 ≈ 4 轮对话」）。
3. **S3b 的 `voice/splitter.py` 还没出现**：`brain/ports.py` 里的 `split_sentences()` 是临时实现
   （已标 TODO）。只要 `TtsBackend` 落地，我就把分句切给它、`ports.py` 收缩成 re-export。
4. **`persona.llm_custom_system_prompt` / `pov_custom_prompt` 正文仍为空**（D-002 没提这两项）：
   我只拼装不编内容，需要的那两段「恋爱交往」「浅仓月 · 偏好与关系补全」得从 BandoriPet 配置迁。
5. **没有真实 LLM key**：14 项自证全用本地假 SSE 覆盖结构，真模型那一轮要等你给 key（或本地端点）。

## 下一步

1. 你给 key（或本地 Ollama 地址）→ `python -m host.brain.cli` 真聊 5–10 轮，量首字、命中率、称呼比例。
2. S2 把 `motion_groups` 发上来后 → 词表直接吃 v2 字段（现在自证里已用真实 `pet.ready` 形状验过），
   再对一次 `[smile] → smile01/02/03` 的模糊命中。
3. S3b `TtsBackend` 定稿 → `ports.py` 收成 re-export，`speak_text()` 直接驱动 S3b（分句交给它）。
4. 契约 helper 补 `trace=` → 删掉 `contracts.make` 的 workaround。
5. 真跑 100 轮后看记忆块体积与 `usage_summary()`，再定 `extract_every` / `max_facts`。

---

# 第一轮（2026-11-17 之前 · 初版汇报，保留以备追溯）

## 做了什么

S4「大脑」第一版：**从一句输入到干净台词 + 动作标签 + 记账 + 记忆**，离线可自证，接上 key 就能真聊。

**写入边界（严格自查）**：只新增了 `host/brain/**`（13 个文件）、`host/memory/**`（5 个文件）、
`tests/test_brain_s4.py`、`docs/progress-S4.md`。**`shared/**`、`pet/**`、`host/main.py`、
`resources/**`、别人的测试：一个字节都没动**（有 git/时间戳可查）。临时目录用完即删，不留垃圾。

> 范围按你的要求收窄：**先做 bot，表情/动作联调后做**。所以现在动作标签只做「解析 + 剔除 + 降级」，
> `AssistantTurn.emotion` 留空口，不组装 `pet.emotion`。

照参照 bot（`deepseek-harness/default-workspace/mashiro-core`）的七步回合改写成流式版：
`0 闸门 → 1 归一化落库 → 2 读快照 → 3 装配 → 4 生成 → 5 校验 → 6 提交（单一提交者）→ 7 返回`。

| 模块 | 状态 | 说明 |
|---|---|---|
| `host/brain/types.py` | ✅ | `UserTurn` / `AssistantDelta` / `AssistantTurn` / `Segment` / `PromptBuild`（字段名对齐 ARCHITECTURE §5.3） |
| `host/brain/llm_client.py` | ✅ | OpenAI 兼容 **SSE 流式**（stdlib urllib）+ 非流式 `complete()`；思考分离（`reasoning_content` 与内联 `<think>` 两种）；取消即关响应；错误翻成中文；usage 带 `prompt_cache_hit_tokens` |
| `host/brain/persona.py` | ✅ | pet 原生加载器：`sorted(*.md)` → `"\n\n".join`（A_ 在前），缓存键 `(path, mtime_ns, size)` → **改 md 不重启即生效**；`outfit.json` 反查 display（mashiro→仓田真白） |
| `host/brain/user_identity.py` | ✅ | 三处注入：`【最高优先级用户自定义系统指令】`/`【用户身份】用户是浅仓月。`/`【用户视角设定】`；空值不生成空块 |
| `host/brain/actions.py` | ✅ | 标签解析/剔除/**半截缓冲**（`[sm`+`ile]`）/白名单/**中文标签记入 `rejected`**；双源词表（`pet.ready` ∩ `prompt.json` + `motion_glossary.json` 释义） |
| `host/brain/postprocess.py` | ✅ | 清理 `（）`/`*…*`/`【…】`/markdown/报幕/emoji；**流式安全版**扣住未闭合括号；**不做 80 字硬截断**；护栏 `validate_reply` |
| `host/brain/prompt.py` | ✅ | 九段装配（§10.2），人设**逐字放最前**；动作表按当前模型生成；moc3 直接给 `mtn_*` 真名 |
| `host/brain/context_blocks.py` | ✅ | 【现在】/【之前发生过什么】/【关于浅仓月，你记得的】/【刚查到的资料】，固定顺序、空块跳过、**追加到最后一条 user 末尾**（不塞 system）；历史按 token 成块淘汰 + 保底 6 条 |
| `host/brain/turn.py` | ✅ | 七步 + 流式增量 + 打断（generation/cancel）+ 每轮记账 + 关系推进 + 后台记忆抽取调度 |
| `host/brain/facade.py` | ✅ | 对外只有 `handle_turn()` / `interrupt()`，外加 `set_pet_ready()` / `system_prompt()` / `usage_summary()` |
| `host/brain/cli.py` | ✅ | 开发期聊天入口：`python -m host.brain.cli`（含 `/system` `/vocab` `/usage`） |
| `host/memory/db.py` | ✅ | SQLite（WAL）：conversations/messages/relationship_states/character_memories/mood_events/usage_sessions/settings_kv + `turn_traces` + `meta`；窗口分块淘汰（`window_floor`） |
| `host/memory/relationship.py` | ✅ | 13 情绪心情标签、好感/信任/熟悉度、纯规则 `analyze_interaction`（0 token）、二元组检索记忆块 |
| `host/memory/extractor.py` | ✅ | aux 模型抽取（含 `outdated` 逐字删除）；**0 token 闸门**（太短/纯招呼/未到轮次不调模型）；无模型时退回纯规则 |
| `host/memory/accounting.py` | ✅ | `extra-usage.jsonl` 账本（提炼等回合外调用单列） |
| `host/brain/selfcheck_s4.py` | ✅ | 内置**假 OpenAI 服务**（本地 SSE），11 项自证全离线 |
| `tests/test_brain_s4.py` | ✅ | 24 个单测（不依赖 pytest） |

**已有物品盘点（开工时查的，中途首脑补齐了 4 个 json）**

| 物品 | 状态 | 我怎么用 |
|---|---|---|
| `resources/characters/` 62 角色（每个 `A_*.md`+`soul.md`） | ✅ | 人设源；真白 = 9,883 字，指纹 `51996be7`，追加节「与浅仓月」812 字 |
| `resources/prompt.json`（56,044 B） | ✅ **中途归位** | 源 B：identity / action_rules / tags / core_tags / common_rules |
| `resources/motion_glossary.json`（7,089 B） | ✅ **中途归位** | 动作释义；照它的 `_meta.gotcha` 过滤 `.exp` 表情名 |
| `resources/outfit.json` / `band.json` | ✅ | display 反查（`mashiro→仓田真白`）；band 暂未用 |
| `resources/models/mashiro`（junction，58 套） | ✅ | `pet.ready` 未到前不读；契约里由 S2 提供动作名 |
| `shared/**` 契约 v1（20 类型） | ✅ 只读 | `pet.action`/`pet.bubble`/`pet.emotion` 形状已做往返自证 |
| `host/voice/**`（S3b `TtsBackend`） | ❌ 不存在 | 见「接口变了什么」——S4 只声明端口，不写 voice |
| 契约 v2（A1/A2/A3/A4/A6） | ❌ 未冻结 | `motion_groups` 走占位分支；`trace` 只在 host 内部串日志 |
| `persona.llm_custom_system_prompt` / `pov_custom_prompt` 正文 | ❌ 空 | 只拼装不编内容：空就不注入，等首脑从 BandoriPet 配置迁移 |

## 接口变了什么

**总线契约：零改动、未升版本**（`PROTOCOL_VERSION` 仍是 1；`shared/**` 一个字节没动）。

* 消费（只读）：`pet.ready{model_format, motion_names}`（⏳`motion_groups` 已写好读取分支，字段到了直接用）、`pet.action`/`pet.emotion`/`pet.bubble` 的 payload 形状。
* 生产（**未接总线**，等 S6 接线）：`Brain.handle_turn()` 产出的 `AssistantDelta`；动作/情绪 envelope 用 `contracts.pet_action(character, tag)` 一行即可（自证已验往返）。
* host 内部数据结构（新增，S5/S6 可直接用）：`UserTurn{text,source,at,lang,character,trace}`、`AssistantTurn{text,actions,emotion,segments,outcome,trace_id,usage,latency_ms,first_text_ms}`、`AssistantDelta{kind:text|thinking|action|done|error}`；`done.data` 带 `outcome/trace_id/usage/first_text_ms/interrupted`。

**申请 1（给 S3b，阻塞语音联调）**：S4 只想把「干净文本增量」喂出去，**分句/合成/播放/口型全部归 S3b**。我需要的最小端口是三个动作：

```python
feed(text: str) -> None      # 增量干净文本（不含标签/括号/emoji）
finish_turn() -> None        # 本轮说完了（触发最后一句合成→播放）
abort() -> None              # 打断：300 ms 内静音
```

S4 侧已留 `SpeechPort` 的调用位置（`turn.py` 里 4 处），S3b 的 `TtsBackend` 定稿后一行接上。

**申请 2（给首脑）**：`persona.llm_custom_system_prompt` / `persona.pov_custom_prompt` 的**正文**（ARCHITECTURE §13 里那两段「与对话者处于恋爱交往状态……」「浅仓月 · 偏好与关系补全……」）目前为空 —— 我只拼装、不编人设内容。

**申请 3（给首脑）**：记忆提炼的默认节流。`memory.extract_after_turns=1` 意味着每轮都跑一次 aux 生成（你旧 bot 的实测是「比一次对话贵 4 倍」）。我加了 0 token 闸门（太短/纯招呼/未到轮次不调），但建议默认改成 `extract_every=20` 这类值 —— `shared/config.py` 归你，我不改。

**契约 v2 到位后我要做的唯一改动**：`host/brain/actions.py::groups_from_ready` 第一分支已经写好读 `payload["motion_groups"]`，把占位分支删掉即可（代码里标了 `⏳A2`）。

## 自证输出

```text
cd app
python tests/test_brain_s4.py
  ...（全部 PASS）
brain tests: ALL PASS          # 24 个单测

python -m host.brain.selfcheck_s4 --report
S4 大脑自证（离线假模型；契约 v1）
============================================================================
  PASS  stream       验收1/6 流式首字 + 半截标签不进台词
        首字 32 ms / 收尾 '嗯……今天也辛苦了。' / actions=['smile'] / in=1280 hit=960
  PASS  actions      验收2 一轮 ≤1 动作 + 中文/多标签降级
        多标签→['smile'] | 中文标签→['thinking'] / 台词 '我在的。' | 无标签→[]
  PASS  persona      验收3a system 第一段逐字等于人设 md
        人设 9883 字 / 指纹 51996be7 / 文件 A_仓田真白.md、soul.md / 追加节 812 字
  PASS  reload       验收3b 改 md 不重启即生效
        指纹 f0f320a2 → 27108d95，19 → 24 字
  PASS  identity     验收4 用户身份/视角/最高优先级注入
        三处注入齐全（user_name=浅仓月）
  PASS  vocab        验收5 动作词表随模型同步
        moc 14 个标签 / moc3 2 个标签，表随模型变化
  PASS  postprocess  验收6 后处理清干净且不截断
        4 个样例全对，300 字不截断
  PASS  contract     验收7 输出与契约 v1 对齐
        pet.action / pet.bubble / pet.emotion 均与契约 v1 对齐
  PASS  interrupt    验收8 打断后 300 ms 内不再产出
        打断后 0 个新 delta，outcome=interrupted
  PASS  memory       验收9 隔天记忆 + outdated 删除
        隔天引用 ✓ / outdated 删除 ✓ / 规则兜底 ✓ / 闸门 ✓
  PASS  budget       附：窗口成块淘汰 + 预算
        窗口 40 条（floor 前移）/ 20 条长消息 → 留 6 条 912 tok（成块淘汰 + 保底 6 条）/ degraded=True
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（11/11 通过，4.4 s）

# 回归（没动 shared / pet / tests 里的既有文件）
python -m shared.contracts          → PROTOCOL_VERSION = 1 / types: 20 / self_check: OK
python tests/test_contracts_schema.py → contracts tests: ALL PASS
python tests/test_bus_roundtrip.py    → bus tests: ALL PASS

# 真实人设 + 首脑补齐的 json 组出来的 system（未填 key，只验装配）
display: 仓田真白   system chars: 10824   人设指纹: 51996be7
vocab: 18（无 pet.ready 时用 prompt.json 源 B）  释义示例: smile=微笑 nf=思考动作 uziuzi=犹豫不决／畏缩（真白专属）

# 命令行 bot（假模型，验证「流式 → 干净台词 → 动作 → 记账」整条链）
python -m host.brain.cli --once "今天好累"
嗯……今天也辛苦了。
[首字 43ms 总 47ms | in=1280 hit=960 out=42 | 动作 ['smile'] | ok]
```

## 卡在哪

1. **没有真实 LLM key** → 没跑真实模型。自证用本地假服务覆盖了全部结构（首字/半截标签/打断/记账/提示词装配），真跑只差三行配置：`brain.base_url`、`brain.model`、`brain.api_key`（或环境变量 `BANDORIPET_LLM_*`）。
2. **表情/情绪按你的指示后做** → `AssistantTurn.emotion` 留空；13 情绪表、`pet.emotion` 组装、窗口动效、语速都未落地（TASKS S4 验收 2 的一半、7 的组装部分推迟）。动作标签的解析/降级/剔除已经做完，接表情时不用改生成逻辑。
3. **契约 v2 未冻结**（A2 `motion_groups`、A3 `trace`）→ 词表用「按名字前缀分组」的**占位实现**（已在代码里标 `⏳A2`，字段到了切一行）；`trace_id` 目前只落在本库 `turn_traces`，不进总线。
4. **S3b 的 `TtsBackend` 还没定稿** → S4 不出声；端口签名见「接口变了什么」，等它冻结就接。
5. **人设两段配置值仍是空**（`llm_custom_system_prompt` / `pov_custom_prompt`）→ 这个只能你/首脑从 BandoriPet 配置里迁；S4 不编人设内容。
6. **记忆提炼默认每轮**（`extract_after_turns=1`）→ 有 0 token 闸门兜着，但真跑起来建议调大，见「申请 3」。

## 下一步

1. 你给一组 key（或本地 Ollama 地址）→ 我用 `python -m host.brain.cli` 真聊 5–10 轮，量首字、看 `usage_summary()` 的缓存命中率、核对「浅仓同学 / 月 / 裸你」的比例。
2. S2 上来 `pet.ready` 后 → 词表自动切到真白真实动作（现在 mock 是 14 个标签），再和 S2 对一次 `[smile]→smile01/02/03` 的模糊命中。
3. S3b `TtsBackend` 定稿 → 接 SpeechPort（先只出声，不做口型）。
4. 契约 v2 冻结 → 切 `motion_groups` 直读；紧接着补 13 情绪表 + `pet.emotion` 下发（表情联调）。
5. 真跑 100 轮后看记忆块体积/命中 → 定 `extract_every` 与 `max_facts`。

---

# 第四轮（2026-11-20 · task-10）：S4 selfcheck 基线漂移修复（postprocess / emotion 期望）

已读 task-10 描述 @ 2026-11-20 13:32；执行 task-10（**不 commit，等首脑复核提交**）。
写作用域遵守：只改 `host/brain/selfcheck_s4.py` + 本文件；`host/brain/postprocess.py`、`host/brain/emotion.py`、`host/brain/turn.py`、`tests/**` **一个字节没动**（诊断结论是「现行为正确、期望值漂移」，不是回归）。

## 做了什么（五段式①）

**现象**：`python -m host.brain.selfcheck_s4 --report` = 13/15，FAIL `postprocess` / `emotion`；三文件 `git diff` 为空 → HEAD 既存。

**诊断（逐项溯源到已验收决策，不凭感觉）**：

| FAIL | 旧期望 / 旧断言 | 现行为 | 裁决依据 | 结论 |
|---|---|---|---|---|
| `postprocess` | `【小声】那个，诶诶，我、我觉得可以。` → 期望 `那个，诶诶，我、我觉得可以。` | → `诶诶，我觉得可以。`（`_collapse_stutter` 压「我、我」、`_LEADING_FILLER_RE` 去句首「那个，」） | **用户 2026-11-17 01:46 裁决 C「单轨」**=文本轨也压结巴/填充词：`TASKS.md` §8 变更记录 @01:50（「已落地的实现保持不变：`_collapse_stutter`/`_LEADING_FILLER_RE`/`_cap_ellipsis`」）+ `BRIEF.md:16`；同一条断言已存在于 `tests/test_brain_s4.py:161` | **A 类漂移**：selfcheck 期望未随 C 裁决更新 |
| `emotion` | `behavior["expressions"] == base["expressions"]`（13 条全报「候选表被改动」） | `behavior_for()` 的 `expressions` 走 `EXPRESSION_OVERRIDE` 覆盖层（原版 `EMOTION_BEHAVIOR` 不动），`motions` 仍是原版表 | **D-041 A 方案（用户 2026-11-17 20:45 裁决 / 21:16 修正）**：`emotion.py:181-214`（覆盖层+`EXPRESSION_BANNED`）、`progress-lead.md:310`（「首脑加 EXPRESSION_OVERRIDE（13 情绪→模型真实 11 表情，用户 A 方案）+ EXPRESSION_BANNED」）、`tests/test_brain_s4.py:260-263,375-393`（覆盖层断言） | **A 类漂移**：旧断言是覆盖层落地前的「原版表直出」语义 |

**修法（只改 `selfcheck_s4.py` 期望，不改 postprocess/emotion 行为、不放宽判定）**：
1. `check_postprocess`：该样例期望改为现行为 `"诶诶，我觉得可以。"`，注释写明 C 单轨裁决与出处（同断言在单测里）。
2. `check_emotion`：
   - 表情候选期望改为 **D-041 覆盖层**（`want_expressions = override.get(name, base["expressions"])`），动作候选仍严格等于原版 `EMOTION_BEHAVIOR[name]["motions"]`（D-043 的展示轮换只发生在 `refine_for_display`，不许改候选表）；
   - **额外加严**（不是放宽）：覆盖层须 13 条齐全、候选必须是当前模型 `MASHIRO_EXPRESSIONS` 里的真实表情、且不得含 `EXPRESSION_BANNED`（serious01）。
3. 其它 13 项自证、`check_postprocess` 的 300 字不截断/幂等/validate、`check_emotion` 的 13 条齐全/强度/窗口/语速/「有信号 1 个、无信号 0 个」判定**均未改动**。

## 接口变了什么（五段式②）

- **零接口/零行为改动**：只改自检脚本 `host/brain/selfcheck_s4.py` 的两处硬编码期望与一处断言（+注释），不改 `postprocess.clean_reply`、不改 `emotion.behavior_for/refine_for_display`、不改 `tests/test_brain_s4.py`、不碰契约/配置/DB。
- 自证口径变化：`postprocess` 项仍是「逐字相等 + 幂等」；`emotion` 项表情期望从「原版表」改为「D-041 覆盖层」，并新增覆盖层完整性/禁用表情三条检查。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report
  PASS  stream / actions / persona / reload / identity / vocab / groups
  PASS  postprocess  验收6 后处理清干净且不截断
        4 个样例全对，300 字不截断
  PASS  contract     验收7 输出与契约 v2 对齐
  PASS  emotion      验收7 13 情绪表 + 有信号才发 pet.emotion
        13 情绪齐全（happy、excited、soft、shy、angry、annoyed、sad、hurt、concerned、
        thoughtful、surprised、tired、calm）/ intensity∈[20,100] / window_fx 合法枚举 /
        有信号→一轮 1 个 pet.emotion（happy / intensity=74 / window_fx='hop' / tts_rate=1.054，validate OK）；
        无信号→0 个（不发明情绪）
  PASS  trace / ports / interrupt / memory / budget
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.0 s）
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  ...（38 条全 PASS）
brain tests: ALL PASS
```

**「判定没放宽」负向自证（进程内 monkeypatch，不落盘、跑完恢复）**：

```text
# 把 behavior_for 退回「不做 D-041 覆盖」→ 必须 FAIL
drop D-041 override -> False | angry 表情候选不符合 D-041 覆盖层: ['angry', 'serious'] != ['angry01']; ...
# 把动作候选错用 MOTION_OVERRIDE（展示轮换表）→ 必须 FAIL
wrong motion candidates -> False | angry 动作候选被改动: ['angry01', ''] != ['angry', 'pui', 'kuyasii']; ...
# 往覆盖层塞全局禁用表情 → 必须 FAIL
banned expression -> False | D-041 覆盖层 angry 含全局禁用表情: 'serious01'
# 恢复后
restored -> True
```

## 卡在哪（五段式④）

1. **没有阻碍**。两处都归为「期望值未随已裁决行为更新」，不是功能回归；没有为变绿去删/改判定（相反 emotion 加严了 3 条）。
2. **已知局限（记录，不扩权修）**：`check_emotion` 的「动作候选 == 原版表」是**自引用比较**（`behavior_for` 与本检查读同一份 `EMOTION_BEHAVIOR`），若有人直接改原版表的 motions/window/tts_rate，selfcheck 自身抓不到；该防线在 `tests/test_brain_s4.py::test_emotion_table_complete_and_reference_values` 的硬编码参考值抽查（`:265-269`）与 `test_emotion_motion_rotation_and_pairs`（`:326-333` 可用/禁用动作表）里，本任务未动。
3. 若将来用户改口回滚到 S7「双轨」（`HANDOVER-LEAD.md §13.3` A 方案），要**连带**回滚 `postprocess` + `tests/test_brain_s4.py` + 本 selfcheck 期望（`TASKS.md` §8 已写明）；本任务的注释把出处留在代码里，便于追溯。

## 下一步（五段式⑤）

1. **首脑复核提交**（本次只 1 个文件 `host/brain/selfcheck_s4.py` + 本文件追加；未 commit）。
2. 可选：若希望 selfcheck 也挡「原版表被手改」，可另立小任务给 `EMOTION_BEHAVIOR` 加 import-time 快照比对（当前由单测硬编码参考值兜着，不阻塞）。
3. 之后 `selfcheck_s4` 重新成为可用的「15/15 一把尺」，`task-8` 那类任务复核时可以直接引用。

**回滚点**：HEAD `ca9cdc0`；单文件回滚 `git checkout -- host/brain/selfcheck_s4.py`（本文件追加段按需保留）。

---

# 第五轮（2026-11-20 · task-14）：抽取触发策略量化评估 + 默认 20→5 落地

已读 task-14 + `review-S1.md` 第十六轮（@13:52）+ `design-memory-library.md` §6.3 Q12 @ 2026-11-20 13:52；执行 task-14（**不 commit，等首脑复核提交**）。
写作用域遵守：只改 `shared/config.py`、`host/memory/extractor.py`、`tests/test_memory_throttle_s4.py`、`docs/design-memory-library.md`（仅 §6.3 Q12 行）、本文件；`host/brain/turn.py` **零改动**（已有 `note_turn` 接线），未碰 host/ui、真实 DB/config、用户实例。

## 做了什么（五段式①）

### 背景（S1 第十六轮核校纠正）
- **BandoriPet 原版没有 20 轮节流**：它是每条消息/每轮实时抽（`compact_ai_window` 实时抽）→ `memory.extract_after_turns=20` 是**我们自设**，也是「记忆库长期空」的根因（`review-S1.md:60,77`）。
- Q12 水位持久化已上线（`904e8b1`，跨会话累计），但阈值仍是 20 → 会话只聊 3–5 轮的用户要攒 4–7 个会话才出第一条记忆。

### 量化方法（10 轮模拟；临时库、真 config、假 aux 模型、0 联网）
- 10 轮真实风格对话（用户/她各 10 句，闸门全过）；fake aux 每次返回 2 条记忆 + 关系增量；
- token 用 `host.brain.llm_client.estimate_tokens/estimate_messages_tokens` 量 prompt，并从 `extra-usage.jsonl` 台账回读实际记录；
- 对话 token 参考真库最近 5 轮 trace 均值（in≈7,826/轮、out≈25/轮 → 10 轮 ≈ **78,510 tok**）；
- 按 Q12 水位语义（到期才抽、未到期 0 token）。

### 量化结果（原样输出）

```text
=== task-14 量化：10 轮模拟（Q12 水位语义：到期才抽、未到期 0 token）===
参考：真对话 10 轮 ≈ 78510 tokens（in 7826×10 + out 25×10，取自真库 trace 均值）

every  aux调用  aux_in    aux_out   aux合计   aux/10轮均值  首条记忆@     总token倍数
20     0      0         0         0       0          >10轮(不触发) 1.0000
5      2      736       212       948     95         第5轮       1.0121
3      3      1143      318       1461    146        第3轮       1.0186
1      10     4574      1060      5634    563        第1轮       1.0718

every=20：每次 aux ≈ 0 tokens（in 0 / out 0）；台账行=0；记忆条数=0
every=5 ：每次 aux ≈ 474 tokens（in 368 / out 106）；台账行=2；记忆条数=4
every=3 ：每次 aux ≈ 487 tokens（in 381 / out 106）；台账行=3；记忆条数=6
every=1 ：每次 aux ≈ 563 tokens（in 457 / out 106）；台账行=10；记忆条数=20

长期平均：每 100 轮 aux 调用次数 = 100/every → {20: 5.0, 5: 20.0, 3: 33.3, 1: 100.0}
原版（每轮实时抽，every=1 近似）为基准：every=5 的 aux 成本 = 原版 1/5；every=20 = 1/20（但 10 轮内 0 次、首条记忆 >10 轮）
方案 2「会话结束触发」估算：假设 10 轮≈3 个会话（3/3/4 轮）→ 3 次调用、aux≈3×单次；
首条记忆在首个会话结束后（≈3–4 轮），但需空闲/关窗判定（未实现）
```

### 决策
- 门槛「token 增量 <2×」：20→5 的**总 token 倍数 = 1.0121×**（+1.2%），远低于 2× → **直接改默认 5**（保留配置覆盖）。
- 收益：首条记忆时延 **>10 轮 → 第 5 轮**；aux 仍是原版「每轮实时抽」的 **1/5** 成本。
- 方案 2「会话结束触发」：估算成本≈every=3，首条记忆在首个会话结束后（≈3–4 轮），但需要空闲/窗口关闭判定（当前无此机制）、复杂度更高且无 token 优势 → **不采纳**（列为将来可选项）。

### 落地（before → after）
| 项 | before | after |
|---|---|---|
| `shared/config.py` DEFAULTS | `memory.extract_after_turns: 20` | **5** + 注释写清历史/量化/可配置（`review-S1` 出处） |
| `host/memory/extractor.py` | `every()` 缺键回退 `1`；docstring「默认 20」 | 新增 `DEFAULT_EVERY=5`；`every()` 缺键回退 **DEFAULT_EVERY**；docstring 同步 |
| `host/brain/turn.py` | 已接 `note_turn` | **零改动**（Q12 水位语义不变：到期才抽、未到期 0 token、跨会话累计） |
| `tests/test_memory_throttle_s4.py` | 7 条（task-8） | **10 条**：+默认=5 / 配置覆盖 3,20,1 / 10 轮量化默认 5 vs 旧 20；保留显式 20 的 task-8 回归（验证配置覆盖仍生效） |
| `docs/design-memory-library.md` | §6.3 Q12 行「纳入 v1.5…待量化」 | §6.3 Q12 行改为「已落地（task-14）+ 量化数字 + UI/回退值同步提醒」（仅此一行） |

## 接口变了什么（五段式②）

- **唯一行为变化 = 配置默认值**：`memory.extract_after_turns` 默认 **20 → 5**；配置覆盖语义不变（1=每轮抽≈原版，越大越省）。
- 新增常量 `host.memory.extractor.DEFAULT_EVERY = 5`（`every()` 缺键回退值，测试/文档可引用）。
- **不变**：Q12 水位语义（`meta` 持久化/跨会话/到期才抽/未到期 0 token）、注入逻辑与 token 预算、契约、DB schema、`should_run` 旧接口。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_throttle_s4.py
  PASS  test_config_override_still_wins
  PASS  test_cross_character_memories_do_not_leak
  PASS  test_default_threshold_is_five
  PASS  test_gate_keeps_watermark_and_stays_zero_token
  PASS  test_global_still_visible_for_each_character
  PASS  test_memory_disabled_does_not_touch_watermark
  PASS  test_ten_turn_quant_default_five_vs_old_twenty
  PASS  test_turn_scheduler_uses_persistent_watermark
  PASS  test_watermark_accumulates_across_sessions
  PASS  test_watermark_in_meta_kv_without_schema_change
memory throttle tests: ALL PASS
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  ...（38 条全 PASS）
brain tests: ALL PASS

PS app> ..\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.1 s）
```

**量化结论已落测**（`test_ten_turn_quant_default_five_vs_old_twenty`）：
```text
10 轮模拟，默认 5 → aux 调用 2 次、首条记忆第 5 轮、记忆 4 条
10 轮模拟，旧默认 20（显式覆盖）→ aux 调用 0 次、首条记忆 0（>10 轮）、记忆 0 条
```

**跨任务影响（需首脑/`s4m-impl` 处理；不在我写作用域）**：
```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_ui_s4m.py
  FAIL  window_status_stats_rendered（status=…提炼节流 memory.extract_after_turns=5（每会话第 5/10/…轮触发）…）
  FAIL  window_empty_hint_uses_config_turns（hint_has_20=False）
memory tests: FAIL 2/138：['window_status_stats_rendered', 'window_empty_hint_uses_config_turns']
```
→ `tests/test_memory_ui_s4m.py` 把旧默认 20 写死了两处（`:484` 期望 `memory.extract_after_turns=20`、`:631` 期望 `20 轮/次`）；**生产 UI 读 cfg → 重启后显示 5（正确）**。需把这两处期望改成 `DEFAULTS["memory"]["extract_after_turns"]`（或 `DEFAULT_EVERY`）。另建议把 `host/memory/librarian.py:141` 坏 cfg 回退值 `20`、`host/ui/memory.py` 内部回退 `20`（`:211/:554/:634/:647-666`）一并改 `DEFAULT_EVERY`（均为 `s4m-impl` 写作用域，我未动）。

## 卡在哪（五段式④）

1. **跨任务测试 2 条需 `s4m-impl` 修**（写作用域外）：不修则提交后 `test_memory_ui_s4m.py` 基线红（仅测试期望，生产功能不受影响）。
2. `design-memory-library.md §2.1` 的 UI 示意文案仍写「20 轮/次」；按本任务写作用域只改了 §6.3 Q12 行，§2.1 文案建议 `s4m-impl` 实现时动态取配置（其 UI 代码已动态，只有测试/文档字面值需同步）。
3. **真机验证未做**（用户实例在跑、禁止重启）：改动**下次重启生效**。
4. 方案 2（会话结束触发）只做估算、未实现（无 token 优势 + 需空闲/关窗判定 → 列将来可选项）。

## 下一步（五段式⑤）

1. **首脑复核提交**（本次 4 个文件：`shared/config.py`、`host/memory/extractor.py`、`tests/test_memory_throttle_s4.py`、`docs/design-memory-library.md` §6.3 一行 + 本文件追加；未 commit）。
2. 若 `s4m-impl` 仍在跑：同步修 `test_memory_ui_s4m.py` 两处期望 + librarian/UI 回退值（20→`DEFAULT_EVERY`）。
3. **真机预期（下次重启后）**：正常聊约 5 轮 → 日志出现
   `记忆抽取已到期：累计 5/5 轮 → 触发一次（水位前移到 0）`（INFO）；随后 `character_memories` 从 0 开始增长、记忆库窗看到第一条；
   `_data/../data/extra-usage.jsonl` 每 5 轮多一行 `{"kind":"extract","in":≈370,"out":≈110}`；记忆库窗状态栏显示 `extract_after_turns=5`。
4. 若用户觉得 5 太频繁/太省，改 `config.json` 即可（3 更贴近原版、10/20 更省）——无需改代码。

**回滚点**：HEAD `d6b1eff`。只回滚本任务（本文件追加段按需保留）：
```powershell
cd "D:\mashiro dsh\app"
git checkout -- shared/config.py host/memory/extractor.py tests/test_memory_throttle_s4.py docs/design-memory-library.md
```

---

# 第六轮（2026-11-20 · task-15）：恋人关系基线——好感/信任/熟悉度拉满 100 + 下限保护

已读 task-15 描述（用户 2026-11-20 19:46 指示）@ 2026-11-20 19:47；执行 task-15（**不 commit，等首脑复核提交**）。
写作用域遵守：只改 `shared/config.py`、`host/memory/relationship.py`、`host/memory/db.py`、`host/brain/turn.py`、`host/integrate.py`、新建 `tests/test_relationship_baseline_s4.py`、`docs/design-memory-library.md` §11、本文件；**未碰真实 DB/用户实例**（种子只在 host 启动时对真库执行；测试全部临时库）。

## 做了什么（五段式①）

**背景**：用户 19:46 指示——BandoriPet 的「通用关系递增」不适配「我和真白是恋人」的人设：
好感/信任/熟悉度**拉满 100**，今后对话推进**不能降**（下限保护），**mood 保持动态**。
现状真库（只读 @19:46）：affection 52 / trust 83 / familiarity 82 / mood calm；
`analyze_interaction` 会产生负 delta（affection −5、trust −3），旧逻辑会回落 → 必须 floor。

**落地（按 task-15 六点）**：

| # | 文件 | 改动 |
|---|---|---|
| 1 | `shared/config.py` | DEFAULTS 新增 `relationship: {preset:"lover", affection/trust/familiarity:100, enforce_floor:True}` + 注释（用户指示/开关语义） |
| 2 | `host/memory/relationship.py` | 新增 `RELATIONSHIP_METRIC_KEYS`/`LOVER_PRESET`/`DEFAULT_LOVER_FLOORS` + `baseline_from_config(cfg)`（None/坏 cfg 回退 100；preset≠lover 或 enforce_floor=False → 0；三项可覆盖、钳 0..100）+ `apply_floor(values, floors)` 纯函数（只动三项、mood 不动、floor 钳 0..100、不改入参）；模块 docstring 升级为「三层」 |
| 3 | `host/memory/db.py` | 新增 `RELATIONSHIP_METRIC_KEYS`/`RELATIONSHIP_FLOORS_META_KEY`；`relationship_floors()`（读 meta）+ `_persist_relationship_floors()`（配置关时写空清旧保护）；`apply_relationship_delta(..., floors=None)`：累加后 `max(值,floor)` 再钳 0..100；新增 `update_relationship_state(..., floors=None)`（直接设置，floors 保护）；新增 `ensure_relationship_baseline(character,user_key,floors)` 幂等种子（低于 floor 才写 + `mood_events.event_type="baseline_init"` + **mood 不动**；floors 落 meta → 之后**所有**调用（含 LLM 抽取路径）自动受保护） |
| 4 | `host/brain/turn.py` | `_commit_relationship` 传 `floors=relationship.baseline_from_config(self.cfg)`（规则推进只升不降） |
| 5 | `host/integrate.py` | `_build_brain` 成功后调新方法 `_ensure_relationship_baseline()`（asyncio 线程）：打印 `关系基线初始化：52/83/82 → 100/100/100`；幂等重启走「已满足」分支；异常只 warning |
| 6 | `tests/test_relationship_baseline_s4.py`（新） | **7 条**：baseline 契约 / apply_floor 纯函数 / 种子只升不降+幂等+baseline_init+mood 不动 / 规则负 delta 不跌破 100 / LLM 抽取负 delta 不跌破（持久化 floors 自动生效）/ 配置覆盖 60 + enforce_floor=False 可回落 / turn 集成关系行 100 且 mood 动态 / host 启动种子日志 + 重启幂等 |
| 7 | 文档 | `docs/design-memory-library.md` 新增 **§11 关系基线（恋人预设）**（差异表/配置/数据流/边界/测试与真机预期）+ 本文件五段式 |

**关键设计（值得复核）**：floors **持久化到 `meta`**（`relationship.floors.<character>.<user_key>`，零 schema 迁移），
`apply_relationship_delta` 在 `floors=None` 时自动读它 → **LLM 抽取路径（`extractor.apply` / `_fallback`）即使没有改代码也会受下限保护**；
配置关掉（`enforce_floor=False` 或 preset≠lover）时种子写空 → 清掉旧保护，不会「关了还保护」。

## 接口变了什么（五段式②）

- 配置：DEFAULTS 新增 `relationship.*` 5 键（`config.json` 首脑已加同名块，merge 后一致）。
- `host.memory.relationship`：新增 `baseline_from_config(cfg)`、`apply_floor(values, floors)`、常量 `RELATIONSHIP_METRIC_KEYS/LOVER_PRESET/DEFAULT_LOVER_FLOORS`。
- `host.memory.db.MemoryDB`：`apply_relationship_delta(..., floors=None)`（**旧调用不传 floors 行为不变**：无 meta 基线时与旧逻辑逐字一致）；新增 `update_relationship_state(...)`、`ensure_relationship_baseline(...)`、`relationship_floors(...)`。
- `TurnRunner`/`Integration` 内部接线，无对外签名变化；**契约/DB schema/UI 均零改动**（记忆库窗关系卡直接读库 → 自动显示 100）。
- 语义变化（用户要求）：关系三项只升不降（默认 100）；mood 仍动态。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_relationship_baseline_s4.py
  PASS  test_apply_floor_only_metrics_mood_untouched
  PASS  test_baseline_from_config_contract
  PASS  test_config_override_baseline_60_and_enforce_off
  PASS  test_integrate_startup_seed_log_and_idempotent
  PASS  test_negative_deltas_cannot_drop_below_floor
  PASS  test_seed_raises_only_and_is_idempotent
  PASS  test_turn_commit_relationship_floored_and_line_100
relationship baseline tests: ALL PASS
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  ...（38 条全 PASS）  brain tests: ALL PASS

PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_throttle_s4.py
  ...（10 条全 PASS）  memory throttle tests: ALL PASS

PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_ui_s4m.py
  ...（138 项）  memory tests: ALL PASS（138 项）

PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_ui_s6.py
  ...（60 项）  ui tests: ALL PASS（60 项）

PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_integrate_quit.py
  integrate quit tests: ALL PASS（6 项）

PS app> ..\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.0 s）
```

**种子/日志自证**（`test_integrate_startup_seed_log_and_idempotent` 的断言，原样语义）：
```text
第一次 _build_brain（临时库，未种子）→ 日志含「关系基线初始化：50/50/0 → 100/100/100」
                                          + db 关系值 = 100/100/100
第二次 _build_brain（模拟重启，同一库）→ 日志含「关系基线已满足」
                                          + baseline_init 事件仍只有 1 条（幂等）
真机首次（真库现状 52/83/82）→ 日志将是「关系基线初始化：52/83/82 → 100/100/100」
```

## 卡在哪（五段式④）

1. **真机生效需重启一次**：用户当前实例（跑旧代码）禁用重启；下次启动 host 时种子自动执行并打日志（首脑/用户方便时验）。**不碰真实 DB**：本次没有连接/写入 `data/mashiro.db`（种子代码在启动路径，只在下次真启动时生效）。
2. **mood 语义**：正面/负面文本仍会改 mood（如负面 → hurt/annoyed），这是用户要的「心情保持动态」；若用户之后想去掉 mood 波动属新需求。
3. **bandori 原版对照**：原版无 baseline/floor（§11.1 已注明这是我们的增强，不是照抄）。
4. **首脑复核时注意**：`update_relationship_state` 是新增 API（UI v2 手动调关系可复用）；当前只有种子调用，无其它调用者。
5. **`extractor.py` 未改**（不在写作用域）：靠 meta floors 自动保护，已用测试 4c 覆盖 LLM 路径；若未来有人绕过 `db` 直写 SQL 则不受保护（与既有「唯一写库入口」纪律一致）。

## 下一步（五段式⑤）

1. **首脑复核提交**（6 个文件：config/relationship/db/turn/integrate + 新测试 + design/progress 文档；未 commit）。
2. 用户方便时**重启一次** verify：日志 `[brain] 关系基线初始化：52/83/82 → 100/100/100`；记忆库窗关系卡 100/100/100（好感度「非常亲近」）；说负面话后数值不跌、只有心情变差。
3. 可选后续（不在本期）：记忆库 v2「关系调整…」危险操作可复用 `update_relationship_state(floors=...)`；多角色时 floors 按 character 分开（meta 键已含 character）。

**回滚点**：HEAD `ae37633`。只回滚本任务（本文件追加段按需保留）：
```powershell
cd "D:\mashiro dsh\app"
git checkout -- shared/config.py host/memory/relationship.py host/memory/db.py host/brain/turn.py host/integrate.py docs/design-memory-library.md
Remove-Item tests\test_relationship_baseline_s4.py
```

---

# 第七轮（2026-11-23 · task-19）：动作×表情搭配矩阵按用户修订

已读 task-19（用户 2026-11-23 10:37 修订）@ 2026-11-23 10:39；执行 task-19（**不 commit，等首脑复核提交**）。
写作用域遵守：只改 `host/brain/emotion.py`、`tests/test_brain_s4.py`、`docs/design-motion-expression.md`、本文件；**`host/brain/selfcheck_s4.py` 未改**（核实后无依赖旧搭配的断言，见下）；未碰运行中实例/真实 DB。

## 做了什么（五段式①）

用户 2026-11-23 10:37 修订（以用户口径为准，覆盖旧表）：

**A 组：动作标签路径（模型给 `[tag]`）——uziuzi 组一律不配表情**
用户语义：`[uziuzi]` 由 pet 随机 uziuzi01–04 —— uziuzi01/02 = **不安**、uziuzi03 = **害羞**、uziuzi04 = **伤心**，**都不需要额外叠表情**（依赖动作自带）。

| 常量 | 旧 | 新 |
|---|---|---|
| `MOTION_EXPRESSION_PAIRS["uziuzi02"]` | `("sad01","cry01")` | **删除** |
| `MOTION_EXPRESSION_PAIRS["uziuzi03"]` | `("smile02",)` | **删除** |
| `MOTION_EXPRESSION_PAIRS` 其余 | `bye01/nf03/nnf_right01 → smile01` | **保持** |
| `_pair_for_action(["uziuzi"])` | 经 alias `uziuzi→uziuzi03` 返回 `["smile02"]` | **返回 `[]`**（pair 删除后 alias 落空；已加注释） |

**B 组：情绪路径（模型没给标签、文本有情绪）——`shy` 去掉两项**

| 常量 | 旧 | 新 |
|---|---|---|
| `MOTION_OVERRIDE["shy"]` | `("uziuzi03","uziuzi01","smile02","")` | **`("uziuzi03","smile02","")`** |
| `EXPRESSION_OVERRIDE["shy"]` | `("smile02","idle01","smile01")` | **`("smile02","smile01")`** |

- 其余情绪表/窗口/语速 **均未动**；mood 等无关。

**测试同步（只同步新口径，不放宽判定）**
- `tests/test_brain_s4.py::test_emotion_motion_rotation_and_pairs`：原断言「hurt 的 uziuzi02→cry01；shy 的 uziuzi03→smile02」→ 改为 **断言两者 `expression_tags == []`**（仍是严格相等，不是放宽）。
- 新增 `tests/test_brain_s4.py::test_action_expression_pairs_user_20261123_revision`（1 条）：
  - A 组：pair 表不含 uziuzi02/03；`_pair_for_action` 对 `uziuzi/01/02/03/04` 均返回 `[]`；LLM 路径 `refine_for_display({"emotion":"happy"}, ["uziuzi"])` → 动作空+表情空；**其余搭配 bye/nf/nnf_right→smile01 保持**；
  - B 组：shy 的 MOTION_OVERRIDE 不含 uziuzi01、EXPRESSION_OVERRIDE 不含 idle01 且等于 `("smile02","smile01")`；shy 的 uziuzi03 不叠表情（严格相等）。
- `host/brain/selfcheck_s4.py`：**核实无依赖旧搭配的断言**（`check_emotion` 只校验 13 情绪/覆盖层合法性/出站语义，不引用 `MOTION_EXPRESSION_PAIRS`，也不对 shy 的具体候选写死）→ **未改**；跑 15/15 通过。
- `tests/test_action_tags_s4.py`：只用动作词表/标签解析，不涉及搭配 → 未改；21 项全绿。

**文档**
- `docs/design-motion-expression.md`：§B uziuzi02/03 备注改「不配（§G 修订）」、§C 删除两条 uziuzi 搭配标注、§D shy/hurt 行同步；**追加 §G 用户 2026-11-23 修订**（G.1 A 组 / G.2 B 组 / G.3 验收口径），明确覆盖 §B/§C/§D 相关行。

## 接口变了什么（五段式②）

- `host.brain.emotion` 常量数据变化（对外函数签名不变）：
  - `MOTION_EXPRESSION_PAIRS`：4 项 → **2 项**（只剩 bye01/nf03/nnf_right01）；
  - `MOTION_OVERRIDE["shy"]`：3+空 → 2+空（去 uziuzi01）；
  - `EXPRESSION_OVERRIDE["shy"]`：3 → 2（去 idle01）。
- 行为变化（用户口径）：模型给 `[uziuzi]`/uziuzi01–04 时不再叠任何表情；文本情绪 `shy` 不再挑 `uziuzi01` 动作、不再挑 `idle01` 表情。其它情绪/搭配不变。
- 契约/配置/DB/UI/selfcheck 判定均未改。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  PASS  test_action_expression_pairs_user_20261123_revision
  PASS  test_emotion_motion_rotation_and_pairs
  ...（共 39 条全 PASS；原 38 + 新增 1）
brain tests: ALL PASS
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report
  PASS  emotion      验收7 13 情绪表 + 有信号才发 pet.emotion
  ...
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.5 s）
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_action_tags_s4.py
  PASS  host_gates_window_fx（生成 pet.emotion 前按开关抑制 window_fx）
  ...
action tags tests: ALL PASS（21 项）
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_memory_throttle_s4.py
  ...（10 条全 PASS）
memory throttle tests: ALL PASS
```

## 卡在哪（五段式④）

1. **运行中实例是旧代码**：改动需用户/首脑下次重启生效（不 commit、不重启，按边界执行）。重启后：`[uziuzi]` 动作不再叠表情；shy 文本不再出现 uziuzi01 动作与 idle01 表情。
2. **`_MOTION_ALIASES["uziuzi"]="uziuzi03"` 保留**：目前只被 `_pair_for_action` 使用，pair 删除后自然不产生表情；若未来有其它用途需注意语义（已在 §G/注释写明）。
3. **`docs/design-memory-library.md` 未改**（本任务只动 motion-expression 设计文档；记忆库设计与搭配矩阵无关）。
4. 无其它阻塞。

## 下一步（五段式⑤）

1. **首脑复核提交**（3 个改动文件：`host/brain/emotion.py`、`tests/test_brain_s4.py`、`docs/design-motion-expression.md` + 本文件追加；未 commit）。
2. 用户重启后真机验：`[uziuzi]` 系列动作出现时表情不额外变化（动作自带）；文本带「害羞」时不再播 uziuzi01、不再用 idle01 表情。
3. 若用户还发现其它不想要的搭配，继续按同一流程改 `MOTION_EXPRESSION_PAIRS` / `MOTION_OVERRIDE` / `EXPRESSION_OVERRIDE` 并同步 §G。

**回滚点**：HEAD `6241515`。只回滚本任务：
```powershell
cd "D:\mashiro dsh\app"
git checkout -- host/brain/emotion.py tests/test_brain_s4.py docs/design-motion-expression.md
```

---

# 第八轮（2026-11-24 · task-24）：会话结束补抽（自研）+ `_ACTION_MOOD` 9 mood 映射

已读 `docs/review-S1.md` 顶部 @2026-11-24 20:18（旧首脑第十七轮，权威口径）+ task-24 @ 2026-11-24 20:15；执行 task-24（**不 commit，等首脑复核提交**）。
写作用域遵守：`host/memory/{extractor,relationship,db}.py`、`host/brain/turn.py`（**实际未改**）、`host/integrate.py`、`host/ui/app.py`（仅关窗一行钩子）、`shared/config.py`、`tests/test_session_catchup_s4.py`(新)、`tests/test_brain_s4.py`、`docs/progress-S4.md`、`docs/design-memory-library.md`；未碰真实 DB/实例、pet/契约。

## 做了什么（五段式①）

### A. 会话结束补抽（自研；旧首脑核证原版没有此触发）

旧首脑结论：原版**每轮回复后立即抽**、关窗只 `_memory_generation += 1` + `worker.cancel()` **作废在途抽取**，没有"会话结束触发"。
我们按他给的口径实现**三信号兜底**（与 `extract_after_turns=5` 主触发并存）：

| 项 | 实现 |
|---|---|
| 信号① 聊天窗关闭 | `host/ui/app.py::on_chat_hidden` 加一行：`_submit_coro(integration.catchup_session("chat_window_close"))`（异步、不阻塞关窗；不改 s4m-impl 的 `host/ui/memory.py`） |
| 信号② 新聊天/会话切换 | `Integration.start_new_conversation`：**创建新 conv 前** `await catchup_session("new_chat_switch")`；创建后 `_reset_session_catchup(new_conv)` 重置额度 |
| 信号③ 空闲超时 | `_run_turn_listening_paused` 每轮收尾 `_arm_idle_catchup()`：重置 asyncio 定时器，`memory.session_end_idle_s`（默认 600s）到点 → `catchup_session("idle_timeout")` |
| 每会话最多 1 次 | 内存 `_catchup_done + _catchup_conv_id`（按 conv）；新会话 reset；**无未抽内容不消耗额度** |
| 只抽新消息 | `meta` 水位 `memory.extract_last_msg.<character>.<user_key>`（**只增不减**）；主触发/补抽成功都前移；`db.messages_after(conv_id, watermark)` 取 user/assistant 行 |
| 合并 transcript | `build_catchup_transcript(rows, max_chars=4000, max_turns=20)`：超限**从最早丢**、只留最近；**一次 aux** `run_catchup_async` |
| 不阻塞/失败 | 补抽在后台 aux task（`_aux_tasks`，可 `_drain_aux` 等待）；失败只 warning；关窗路径实测 **<100ms** 返回 |
| 配置 | `shared/config.py` DEFAULTS：`session_end_idle_s=600`、`session_catchup_max_chars=4000`、`session_catchup_max_turns=20`（旧首脑建议口径；`idle_s<=0` 关闭空闲信号） |
| 与节流关系 | `extract_after_turns=5` **保留不变**（不把默认改回 20） |

DB 改动仅为**追加**一个只读查询 `messages_after(...)`（避开 s4m-impl 的 v2 写 API 区域）；水位/额度不新增表（`meta` KV）。

### B. `_ACTION_MOOD`（9 mood / 18 动作，旧首脑原文）

- `host/memory/relationship.py`：`_ACTION_MOOD` 按原版 **9 mood/18 动作**整理（原表 18 条不变），新增
  `_ACTION_MOOD_EXTRA` 补我们模型独有组：`kime→soft`（**先按 soft，可调**，旧首脑倾向 soft/excited）、
  `uziuzi(01–04)→thoughtful`、`nf/nnf 方向变体→thoughtful`；`bye/hello/idle` 不映射。
- 新增公开 **`mood_from_actions(actions)`**：归一化（去 `[]`/`.mtn`/`.exp`/`mtn_`/`_C/_L/_R`/尾号）后
  **从末尾往前扫，返回最后一个可映射动作的 mood；无匹配 → `""`**（原版同语义）；
  保留 `_mood_from_actions` 旧私有名做兼容。
- `analyze_interaction` 改用 `mood_from_actions` 作为规则版 mood 基底；**13 情绪展示层/枚举完全不动**
  （不新增 mood）。
- 文档：`docs/design-memory-library.md` 追加 **§12 会话结束补抽 + `_ACTION_MOOD`**（12.1/12.2/12.3）。

## 接口变了什么（五段式②）

- `host.memory.extractor`：新增 `LAST_EXTRACTED_META_KEY`/`build_catchup_transcript()`/
  `last_extracted_message_id()`/`mark_extracted()`/`build_catchup_messages()`/`run_catchup()`/`run_catchup_async()`；
  `run()` 成功路径自动前移水位（**旧主触发行为不变**，仅多写一个 meta KV）。
- `host.memory.db`：**仅追加** `messages_after(conv_id, after_id, limit)`（只读查询）。
- `host.memory.relationship`：新增 `mood_from_actions()`（公开）与 `_ACTION_MOOD_EXTRA`；`_mood_from_actions` 兼容保留；
  `analyze_interaction` 内部换成新函数（返回值形状不变）。
- `host.integrate.Integration`：新增 `catchup_session(reason)`/`_catchup_config()`/`_arm_idle_catchup()`/
  `_reset_session_catchup()`/`_cancel_idle_catchup()` + `_catchup_stats` 观测计数；`start_new_conversation`
  前补抽、`_run_turn_listening_paused` 收尾 arm 定时器、`_shutdown` 取消任务。
- `host.ui.app.UiBridge.on_chat_hidden`：加一行补抽投递（Qt 线程只投递，不 await）。
- `shared/config.py`：`memory.*` 新增 3 键（默认 600/4000/20）；契约/DB schema/UI 其它均未改。
- **`host/brain/turn.py` 未改**（水位在 extractor 内自动前移即可，无需 turn 接线）。

## 自证输出（五段式③，原样）

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_session_catchup_s4.py
  PASS  test_catchup_transcript_capped_in_real_dispatch
  PASS  test_close_does_not_block_slow_aux
  PASS  test_config_defaults_and_transcript_limits
  PASS  test_idle_timer_signal_dispatches_once
  PASS  test_memory_disabled_skips_catchup
  PASS  test_new_chat_signal_catches_old_session_and_resets_quota
  PASS  test_no_new_messages_zero_token
  PASS  test_only_message_after_watermark
  PASS  test_ui_close_hook_wired
  PASS  test_window_close_signal_dispatches_once
session catchup tests: ALL PASS
```

**0 token 数据（测试断言原样）**：
```text
无未抽新消息        → status="no_new_messages"，FakeLLM.calls == []（0 次 aux）
记忆关闭            → status="disabled"，FakeLLM.calls == []（0 次 aux）
上次成功抽取水位后无新消息 → 同上（不消耗本会话补抽额度）
关窗（慢 aux 0.4s）  → catchup_session 返回 < 100ms，后台 aux 随后 1 次（FakeLLM.calls == 1）
transcript 上限     → 12 轮 × 长句、上限 300 字/5 轮 → 实际 ≤300 字且只含最近 5 轮
```

**信号/水位/额度证据（测试断言）**：
```text
信号① 关窗  → dispatched（messages=2）→ 1 次 aux → 记忆入库 → watermark == 本轮最后消息 id
同会话再触发 → already_done，aux 仍 1 次（每会话最多 1 次）
信号② 新聊天 → 旧会话 1 次 aux（含旧会话内容）；新会话额度重置；新会话再有未抽 → 第 2 次 aux
信号③ 空闲   → idle_s=1 → 到点 1 次 aux（last_reason=idle_timeout）；重复等待不再抽
水位语义     → 第二次补抽 messages=2 且 prompt 只含新消息（旧消息/旧关键词不在 transcript）
```

```text
PS app> ..\.venv\Scripts\python.exe -X utf8 tests\test_brain_s4.py
  PASS  test_mood_from_actions_original9_and_our_groups
  ...（共 40 条；原 39 + 新增 1）
brain tests: ALL PASS

PS app> ..\.venv\Scripts\python.exe -X utf8 -m host.brain.selfcheck_s4 --report
----------------------------------------------------------------------------
S4 selfcheck: ALL PASS（15/15 通过，6.6 s）
```

**回归（原样）**：
```text
test_memory_throttle_s4.py     memory throttle tests: ALL PASS（10 条）
test_relationship_baseline_s4.py relationship baseline tests: ALL PASS（7 条）
test_memory_ui_s4m.py          memory tests: ALL PASS（138 项）
test_ui_s6.py                  ui tests: ALL PASS（85 项）
test_integrate_quit.py         integrate quit tests: ALL PASS（6 项）
```

## 卡在哪（五段式④）

1. **真机生效需重启**：用户当前实例跑旧代码；重启后关闭聊天窗（或新聊天/挂机 10 分钟）才会触发补抽；
   日志 grep `\[memory\] 会话结束补抽` / `会话补抽完成`。不碰真实 DB（测试全临时库）。
2. **会话定义**：本实现以 **conv_id** 作为"会话"身份（每次新聊天 = 新 conv）；用户若期望"关窗再开=同一会话"，也符合
   （同 conv 只补抽一次）；如果后续想让"重新打开聊天窗"也重置额度，改 `_reset_session_catchup` 一处即可（当前**不**重置，避免反复烧 token）。
3. **kime→soft 是可调项**：旧首脑倾向 soft/excited，按 task-24 先 soft；用户若觉得 kime 应更"兴奋"，改 `_ACTION_MOOD_EXTRA` 一行。
4. **`host/brain/turn.py` 未改**（写作用域允许但不需要）：水位在 `MemoryExtractor.run/run_catchup` 内自动前移。
5. 旧首脑另提的 `summary`/supersede 属 v2 编辑期（本任务未涉及）。

## 下一步（五段式⑤）

1. **首脑复核提交**（本次 7 个文件：`host/memory/extractor.py`、`db.py`、`relationship.py`、`host/integrate.py`、`host/ui/app.py`、`shared/config.py`、`tests/test_brain_s4.py` + 新测试 + 2 文档；未 commit）。
2. 用户重启后真机观察：正常聊几句 → 关闭聊天窗 → 日志 `[memory] 会话结束补抽（chat_window_close）：...后台一次 aux`；
   或新聊天按钮 → 日志 `new_chat_switch`；或挂机 10 分钟 → `idle_timeout`；随后记忆库窗出现补抽的记忆。
3. 用户若觉得"每会话 1 次"太省/太频，可调 `memory.session_catchup_*`（无需改代码）；补抽与 5 轮主触发共存，
   如果以后想要更接近原版"每轮抽"，把 `extract_after_turns` 调 1 即可（配置项仍在）。

**回滚点**：HEAD `0ff9f1a`。只回滚本任务（本文件追加段按需保留）：
```powershell
cd "D:\mashiro dsh\app"
git checkout -- host/memory/extractor.py host/memory/db.py host/memory/relationship.py host/integrate.py host/ui/app.py shared/config.py tests/test_brain_s4.py docs/design-memory-library.md
Remove-Item tests\test_session_catchup_s4.py
```




