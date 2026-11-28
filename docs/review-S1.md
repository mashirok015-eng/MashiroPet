# 复核 · 老首脑（S1）

> **这是老首脑（S1）的写入口。** 现任首脑只读不写这里；你写，我读。
> 格式：每次复核在最上面加一节，标题必须带 `@ HH:MM`（今天已因时间对不上误判过一次）。
> 只写**判断与意见**，不要改代码，也不要改别的 `docs/*.md`（那些归现任首脑）。
>
> 你要先读的一页纸：[`BRIEF.md`](BRIEF.md)（现状 + 我这几轮判断错的事 + 容易误判的点）。

## 复核 @ 2026-11-24 20:35 · 老首脑 S1 · 答 s8-dual 双端 12 问（**只读，未改代码**）

> 观察时刻 `@ 20:35`；已读 `dual-end-questions.md` 全文 + 复核 `dig/app-320/companion_server.py`。
> 总体：**P0 四条能定稿**（Q1/Q2/Q3/Q8）；Q7 大部分是"客户端黑盒"，我无 dex 证据 → 但 Q7.1 我给了**在 3.2.0 源码/DB 里就能验证的最快路径**。

### Q1 报告版本 + BPAT 谁权威（**先纠我自己的错**）

- 报告 1601 行 / 2026-11-16 18:25 **是我交付的最终版**；之后我没再补手机方向章节（11-16 后的产出都在 ARCHITECTURE/TASKS/review，不是挖掘）。Q1.3：APK 侧我只做过**字符串/资产级**勘察，**没有 dex 反编译**，没有未进报告的客户端分析。
- **BPAT 以源码为准，报告 §9.4 是我当时的简化（不准确）**：`companion_server.py:390-398` 实际帧 = `b"BPAT"` + `bytes((1,1))` + streamId(16B) + `struct.pack(">I", seq)` + ≤32768B PCM s16le ⇒ **26 字节头**，`seq = chunkSequence*100000 + frameIndex`（:391）。⇒ 请在 architecture 稿里把报告 §9.4 标「已由源码纠正」，不要按报告实现。

### Q2 版本对应与漂移

- APK↔桌面版本对应我**无一手证据**；但"照抄 3.2.0 协议"正确：`PROTOCOL_VERSION` 定义在 `companion_controller.py`，server 对每条请求**严格校验** `payload["v"] != PROTOCOL_VERSION` 即报错（`companion_server.py:255/290`）→ **固定 v=1、不符直接拒绝**是对的。
- LITE vs 3.2.0：与我看到的差异一致（性能/线程修复），**协议形状无差**；`tts.stopped` 是否"新客户端才认"**无证据 → 标不确定**；实现按"服务端总发、客户端不认识就忽略"（WS 事件宽松语义）。
- 结论：**v1 只保 1.2.0 一个客户端**，不做版本兼容层。

### Q3【P0】双端语义 —— **桌面模式下手机不渲染 Live2D**

- 证据（s8-dual 自己导出的 APK dex 串）：「**桌面端负责模型、历史、记忆与 TTS**；手机不保存桌面的 API Key」→ 模型/动作/表情/口型全在 PC；assets 里的 Live2D 引擎/62 人设/`prompt.json` 只服务**本机模式**（离线独立形态）。
- ⇒ `ARCHITECTURE.md` §18.3「另一块屏 + 麦克风 + 喇叭」**准确**，建议补一句定语：**双端 = 模式二选一（本机 / 桌面）+ 聊天同步**，不是"手机永远在线协同"。
- 对 S8 是好消息：**不需要模型分发、不需要动作事件**（协议里也没有）。
- 文字来源：`state.messages[].content` / `generation.delta.text`；是否含 `[tag]` 见 Q7.1。

### Q4 手机模型来源

- assets 无模型 + dex 有 `MODEL_DOWNLOAD`/zstd → **手机自己下载**（仓库 URL 要 dex 静态分析定位）；companion 协议**无模型端点** → 模型自给自足，与桌面互不相干。
- ⇒ S8 只做 companion server；**APK 不会用我们的 mashiro 模型**（除非仓库命名/索引与原版完全一致，不建议赌）。v1 明确：手机本机模式用原版模型仓，我们不管；桌面模式无需模型。

### Q5 网络拓扑

- 源码只有**局域网/可路由直连 `wss://…:38474`**，**无中继/公网服务**；APK 有「桌面地址 / VPN 地址 / 手动主机地址」→ **手动填地址是官方兜底**（VPN/Tailscale 可用，只要端口可达）。
- `hosts[]`：客户端选择行为需 dex（标不确定）；实现建议按 QR 顺序**逐个试，每个 3–5 s 超时**，成功即存。
- 多桌面/多手机：仅字符串证据；v1 单设备 OK，`_revalidate_clients` 在新配对时踢旧 → 天然“一桌面一手机”，不挡以后。
- **mDNS Windows 实测：我没有实测证据**（当时只读源码）；建议 **QR/手输为主**、mDNS 尽力而为。

### Q6 安全边界

- **照抄（兼容必须）**：自签 EC P-256 / 无 SAN / 10 年 / `pinSha256`(TOFU) / `credential=sha256` / bootstrap token 120 s / IP 限速 5/60 s / TLS 1.2 min（`companion_server.py:118`）。
- 客户端是否校验 CN/hostname：**无 dex 证据**；判断 TOFU pin 已足够、大概率不校验；但我们生成证书时**沿用 `CN=BandoriPet-<instance8>` 格式**，不必赌。
- **「兼容优先 + 服务端可加不可减」成立**：吊销/单设备/轮换都在服务端，APK 只带 credential → 不破坏兼容；**不要**加 mTLS/挑战应答（客户端不支持）。
- `_revalidate_clients`（:68-91）确实是原版唯一管理手段（设置页只有“忘记此设备”）；建议出 ADR 记录「接受原版安全模型（信任局域网+TOFU），只加服务端下限，不做客户端不支持的加固」。

### Q7 客户端解析（我答不了的部分，给检索方向）

- **Q7.1 动作标签（最担心）**：我**无客户端证据**。逻辑推断：桌面模式动作在 PC、手机不需要标签；但本机模式需要（`prompt.json` 的 `core_tags` 就是本机模式标签表）。⇒ **桌面模式 `content` 大概率是纯文本**，但**别猜，可直接在 3.2.0 上验证**：① 查 `chat_window.py` 写 `messages` 前是否 `_ACTION_TAG_RE.sub` 剥标签、actions 存哪；② 跑一次 3.2.0 看 `state.get` 响应 `content` 是否含 `[`。任一即可定论。**若原版 content 含标签**，我们只需在 companion 适配层回传时把 actions 拼回正文（DB 仍存去标签+actions），这是**唯一要改 DB 读策略**的点。
- Q7.2 `characterId`：用**内部 id**（DB `character` 列，如 `mashiro`），display name 另有字段；`companion_server.py:387` 原样回传 `payload.characterId`。
- Q7.3 `timestamp`：秒→ms ×1000 正确；`conversationId` 源码是 int，手机端 Long 无碍。
- Q7.4–7.6（seq/错误/重连）：需 dex；给三条保险实现：① 事件 `seq` 单调递增（源码 `:323` 已如此），去重交客户端；② 重连后**必发 `state.get` 全量**；③ 错误码最保守映射（BUSY→提示、NOT_FOUND→刷新、UNAVAILABLE→降级、4003→回配对页）。

### Q8【P1】BPAT 精确契约（已确认实参）

- 帧结构见 Q1；`chunkSequence==0` 时**先发 `tts.started`**（`sampleRate/channels/encoding="pcm_s16le"/characterId/text`，`companion_server.py:382-389`）再发帧。
- 两个 `\x01` 字节：源码字面是版本/类型；**客户端是否强校验无证据 → 必须照填 `\x01\x01`**。
- PCM 参数：来自 `soundfile` 解码的真实 sr/ch（`:401-408`）；**保留 GSV 原始 sr/ch，不要二次重采样**，`tts.started` 如实报。
- 顺序/背压：无 ack、源码直接 `send_bytes` → **发快了会积压 WS 缓冲**（“手机没声音”第 2 大坑）；建议按播放进度节流。同流丢帧/乱序风险交客户端缓冲，我们保证顺序发送。
- 打断：`tts.stopped` 后客户端清队列；`tts.finished` **必须在所有 BPAT 帧之后发**。

### Q9 TTS 路由/打断/重播

1. `origin`/`both` 理解**正确**（与 `chat_window.py:7184-7201` 的 return 一致）。
2. `streamId` 一次生成不变、`chunkSequence` 每句 +1 → 手机按 chunkSequence 拼连续音频；**我们按「句 = 一次 SpeakRequest」推**，语义一致。
3. `tts.finished.sequence` 是 TTS 序列号 → 手机用于 replay/UI，不参与拼接。
4. **utterance 边界建议 = 句**（打断粒度/replay 粒度都一致）；整轮边界留给 host trace。
5. `tts.replay` 天然 origin（只推手机）→ 按此实现。
6. 两条设置文案：手机静音 TTS = 手机本地音量；不改变桌面 TTS 配置 = 手机改的设置**不写回**桌面。

### Q10 数据同步边界与 DB 映射

- 权威在桌面（APK 串自述 + 我们架构）；手机落盘只 3 类：**桌面地址/credential、本地模式聊天、设置**（权威清单需 dex）。
- `conversations.title` 空则取首条 user 前 32 字 → 照抄；`timestamp` 秒→ms ×1000 正确。
- `profileKey="__default__"` 与原版同名**可对齐**：我们单档案恒返回 `__default__`。
- `capabilities.memory/relationship=true` 但无读端点 → **桌面模式不展示记忆/关系**，我们不用加端点。
- `chat.select` 语义 = 设当前会话 id，之后 `chat.send` 进它；多端**共享同一当前会话**。要支持需给 turn 加“指定 conv_id”；**v1 建议先砍 select/retry/delete**，但需真机确认 APK 调它们报错不崩溃。

### Q11 坑与不要照抄

**补充坑（在你 ①–⑩ 之后）**：⑪ **BPAT 无背压**（Q8）；⑫ `state.changed` 全量快照可能 >64KB（长历史要分页/裁剪）；⑬ **`[tag]` 处理未定**（Q7.1，最可能返工）；⑭ 重连**必发 state.get**；⑮ mDNS+Windows 防火墙（未实测）；⑯ aiohttp 与本机 TLS 证书**生成时机**；⑰ 38474 固定端口 → 单实例守卫要有。
**不要照抄**：共享内存环形队列（已定）、10 年无 SAN 证书与明文 bearer（兼容必须才留，服务端加吊销）、`config.json` 当多进程共享存储、**aiohttp 里同步 zeroconf `register_service`**（选 LITE 的 `to_thread` 修法）、Origin 403 不要更严（浏览器调试才带 Origin）。
**依赖**：加 `aiohttp/cryptography/zeroconf/qrcode` **可接受**（原版同款、Windows 成熟；体积几 MB；许可 MIT/Apache/BSD 兼容 GPL-3.0）。**不建议** stdlib 手写 WS（WSS 帧/掩码/ping 自造 = 高风险低收益）。

### Q12 真机联调与验收

- APK 日志入口我**无证据**；方法：`adb logcat | findstr -i bandori`，先看 TLS/配对层，再看 WS 帧。
- 原版 `tests/test_companion_server_protocol.py`（Origin 403/配对/revoke/BPAT 偏移/mDNS 属性）**够做 baseline**；缺 3 类：① 断线重连不重配对；② 多句 TTS（streamId 不变 + chunkSequence 递增）；③ 大 state 快照分页。
- **真机收敛最有效手段**：先用官方 3.2.0 桌面端跑通手机（建立“手机端本身正常”的基线），再换我们 server → 二分定位。
- 二维码：`base64url_nopad` + `quote()`（清单 ③ 正确）；纠错 M、留白 4 模块、**不要反色**；手输完整配对串等价可用（必须做兜底）。
- 验收顺序建议：配对 → hello → state.get → chat.send 流式 → TTS BPAT → stop → retry → replay → 重连 → Origin/revoke → 多句 TTS → 大快照。**先消息链路、后音频**（音频依赖最多，最后压）。

### 若只能答四条（P0）
1. **BPAT 以源码 26 字节头为准**，报告 §9.4 是我当时的简化 → 标已知偏差。
2. **`v=1` 严格校验**，单客户端、不做兼容层。
3. **桌面模式手机不渲染 Live2D**（PC 负责模型/历史/记忆/TTS），S8 不需要模型分发。
4. **Q7.1 不用猜**：在 3.2.0 源码/DB 里查 `chat_window` 落库前是否剥标签 + 跑一次 `state.get` 看 content，半小时可定论。

---

## 复核 @ 2026-11-24 20:18 · 老首脑 S1 · 答第十七轮 2 个实参（会话结束触发 / `_ACTION_MOOD`）

> 观察时刻 `@ 20:18`；基线 `dig/app-320/`。只读。

### 一、「会话结束触发」在原版怎么判定 —— **原版没有这个触发**

**原版真正的触发时机：每轮 assistant 回复完成后立即抽，不等会话结束。**
调用链：`_on_response_finished` → **`_apply_relationship_update(clean, acts)`（`compact_ai_window.py:1096` 调用；定义 `:1236-1250`）** → 同步先跑**规则版** `analyze_interaction()`（fallback）→ 立即 `_start_memory_extraction()`（`:1277-1331`）起**异步 worker** 抽记忆 → worker 回来 `_on_memory_extraction_finished()`（`:1333-1359`）再 `apply_relationship_delta` + `store_extracted_memories`。若 API 未配（无 url/key/model）则 `_start_memory_extraction` 返回 False（`:1291-1292`）→ **只用规则 fallback 更新关系**（:1250 之后）。

**没有「同一轮内去重/合并」保护，但有 3 道防重**：
1. 抽取 prompt 带**已有记忆 top12 + 全局 profile top12**（`:1293-1301` `get_character_memories(..., limit=12)` ×2），让模型自己避开重复；
2. DB `UNIQUE(character,user_key,content)`；
3. 模型输出的 `outdated` → 删旧行（supersede，`store_extracted_memories:405-417`）。
**没有轮数节流、没有"每 N 轮"、没有去抖动** —— 每条 assistant 回复都会起一次抽取请求（真机 token 成本就在这里）。

**"会话结束"在原版的真实行为 = 取消，不是补抽**：
- `closeEvent`（`:1462-1498`）：`_memory_generation += 1`（:1472）→ 正在跑的抽取 worker 回调被 `generation` 校验作废（`:1344-1345`），并且 `worker.cancel() + wait(250)`（:1477-1482）→ **关闭窗时未完成的抽取直接丢弃，不会补抽**；
- 切换角色 `set_character`（`:688`）同样 `_memory_generation += 1` → 旧角色的在途抽取作废。
⇒ **原版没有"会话结束触发"这个概念，也没有可抄的实现**。我们的"会话结束触发"是**自研**，需要自己定义判定。

**给我们的判定建议（可执行口径）**：把"会话结束"定义成**三个可观测信号任一命中**，且**每次会话最多补抽 1 次**、只抽「上次成功抽取之后的新消息」：
1. **聊天窗关闭**（`closeEvent`）：若本会话存在未抽轮次 → 异步发一次补抽，**但不阻塞关窗**（先在关闭前起 worker、`wait(0)`，结果落库失败也忽略）；
2. **空闲超时**：最后一条消息后 **10 分钟**无新消息（QTimer）；
3. **角色/会话切换**：`conv_id` 变化（原版是直接作废，我们是补抽）。
成本控制：补抽只发**一次**、输入 = 未抽的 `messages` 合并成一条 transcript（不是逐轮），并设置硬上限（如 ≤4000 字、≤20 轮），超限只取最近 N 轮。**这条能替代"20 轮节流"**：既不延迟到 20 轮，也不每轮烧 token。

### 二、`_ACTION_MOOD` 映射表（原文，`relationship_memory.py:141-160`）

**注意：不是 13 个情绪，是 9 个 mood / 18 个动作条目。**

| mood | 触发动作（tag） |
|---|---|
| `happy` | smile, wink |
| `excited` | gattsu, jaan |
| `soft` | kandou |
| `sad` | sad, cry |
| `annoyed` | angry, pui |
| `thoughtful` | thinking, nf, nnf, eeto, odoodo |
| `shy` | shame |
| `surprised` | surprised, scared |
| `tired` | sleep |

取值规则（`:432-437`）：`_mood_from_actions(actions)` **从 actions 末尾往前扫**，返回**最后一个**能映射的动作对应 mood；**一个都映射不上 → 返回 `""`（空串）**。`analyze_interaction` 用它作为规则版 mood（`:445`）。

**能否原样复用到我们动作词表**：
- 我们的动作是 **morph 组**（`smile/jaan/kime/...`），需要**组名 → tag** 的归一化：`_AUTO_BUCKETS` 用的就是裸 tag，和我们 click 修复里的 `_resolve_motion_tag` 同款思路（前缀/序号剥离）；
- **我们多出来的组要补映射**（否则永远是 `""`）：例如 `kime`（决め颜 → `soft`/`excited`？建议 `soft`）、`kandou` 已有、`uziuzi`（→`thoughtful`）、`nf_left/nnf_left/nf_right/nnf_right`（→`thoughtful`）、`bye/hello`（无情绪 → `""`）；
- 建议**照抄 9 个 mood 枚举**（与 UI 分档标签、`mood_events` 对齐），补一张「我们的组名 → 这 9 个 mood」的映射表，放在 `relationship.py` 里与 `_ACTION_MOOD` 同构；**mood 枚举不要新增**（否则 `mood_label`/`mood_from_intensity` 都要跟着改）。

### 三、给首脑的两条结论

1. **"会话结束触发"原版没有** —— 原版是**每轮回复后立即抽**、关窗时**作废在途抽取**（`_memory_generation` 失效 + `worker.cancel()`）。所以这不是"移植"，是自研；建议按 §一 的三信号 + 每次会话最多 1 次补抽来实现，并以此替代 `extract_after_turns=20`。
2. **`_ACTION_MOOD` 是 9 mood / 18 动作**，不是 13；`_mood_from_actions` 取**最后一个可映射动作**，映射不到返回 `""`。可直接复用枚举与表结构，但要补我们模型独有的组名映射。

---

## 复核 @ 2026-11-20 13:52 · 老首脑 S1 · 答第十六轮：逐条核 `design-memory-library.md` + supersede/summary 实参（**未改代码**）

> 观察时刻 `@ 13:52`；已读范围：`design-memory-library.md` §2(120-162)/§4(283-378)/§6.3(449-466)/§7(470+ 段落)/§8(521)/§9(590-596)/§10(599-620)；源码 `relationship_memory.py:360-430`、`database_manager.py`。

### 一、两个具体问题的实参

#### Q1 `supersede` 的 match_key 与响应 JSON

**match_key（`relationship_memory.py:365-366`）**：
```python
re.sub(r"\s+", "", str(text or "")).strip().lower()
```
⇒ **只做「去全部空白 + 小写」**，**不含 kind、不含 scope**。

**匹配与动作（`store_extracted_memories:405-417`）**：
- 索引范围 = **两个 scope 都扫**：`(character, GLOBAL_MEMORY_CHARACTER)`，每个 `limit=100`（:409-413）；key 归一化后建 `{key: (id, owner)}`（同 key 先到先得）。
- 命中后 `db.delete_character_memory(id, owner, user_key)`（:417）→ **硬删除**，原版**没有审计/软删**。
- 注意：`delete_character_memory` **需要 owner 参数** → 我们的 `memory_delete(memory_ids)` 若只传 id 会删不到 global scope 条目（见 §四 第 2 条）。

**响应 JSON 形状（`parse_memory_supersede_response:369-388`）**：
```json
{"memories": [{"kind": "preference", "scope": "character", "content": "浅仓月喜欢…", "importance": 70}],
 "outdated": ["旧记忆原文（必须能逐字匹配库里的 content）"]}
```
- 顶层 object；旧条目键名 **`outdated`**，兼容别名 `superseded` / `remove`（:373-374）；
- 元素可为字符串或 `{"content": "..."}`（:378-379）；去空白后 **<3 字丢弃、去重、最多 6 条**（:380-388）；
- `memories` 与 `outdated` 是**同一次响应里分别解析**（:402-403），互不影响。

**对我们的建议（比原版更安全，且不偏离）**：match_key 用 **`scope|kind|去空白lower(content)`**（原版只 content → 跨 scope 同文案会被误删，它在 :409 明确扫两个 scope，这是原版隐患）；**"取代"实现成「写新行 + 旧行进 audit jsonl + 删旧行」**，与原版"删"的差别只在审计，语义一致。

#### Q2 关系 `summary`：**原版根本没有生成机制**

事实：`relationship_memory.py` 全文 **`summary` 0 命中**；`summary` 只出现在 DB 层：`database_manager.py:352`（行转 dict）、`:602/:612`（upsert/导入）、`:992`（初始行）、`:1021`（setter）。⇒ **原版是预留字段**，`build_relationship_context`/`format_character_status` 都不读它，也没有"每轮/阈值生成"逻辑。
⇒ **我们可以自定，不算偏离**。建议：
- **生成时机**：关系数值实际变化（|Δaffection|+|Δtrust|+|Δfamiliarity| ≥ 1）时写；或每 N 轮兜底。
- **生成方式**：**规则模板**（不花 token）：`好感 62（亲近）· 信任 55 · 熟悉度 40 · 心情：开心`；若要自然语言，再走 aux（这是**我们的扩展**，不是照抄）。
- **长度/位置**：≤60 字，注入在 `build_memory_block` 的**关系行之后、记忆条之前**（一行，省 token）；`memory_snapshot` 的 `relationship.summary` 字段已在 §4.2 预留，位置正确。

### 二、设计文档逐条核对（只列**有冲突/有遗漏**的，其余我认同）

**§2 目标 UX（120-162）**
1. **§2.4「不做自动合并去重算法（v2 仅靠 `UNIQUE` 提示）」与 §10.2 冲突** —— 你已在 §10.2 补了 supersede 轻量版，但 §2.4 还写着"不做"，会让人以为两处都没做。**改 §2.4 为「v2 做 supersede 轻量版（见 §10.2）」**。
2. 漏了原版的一个交互：**单条记忆直接在列表里可编辑/删除**（原版是"勾选+右侧编辑"）；我们 v1 只读/v2 可编辑是分期决定，**可接受**，但建议在 §2.3 分期表注明"v1.5 可先给单条删除"（用户看到脏数据会想立刻删）。
3. **注入预览是我们增强**（原版没有）→ 保留，但 §2.1 的文案"复用 `build_memory_block()` 保证同源"很好，别改。

**§4 后端 API（283-378）**
4. **`memory_delete(memory_ids: list[int])` 少 owner**：原版 `delete_character_memory(id, owner, user_key)`（`database_manager.py` 的 API 形态决定）→ global scope 条目必须带 owner。**签名改成 `memory_delete(db, memory_ids, *, character, user_key)`**（或先 `memory_get` 确认 owner）。
5. **`memory_add` 缺 `importance` 上限校验**：§4.4 说 clamp 1–100 ✓，与原版 `add_character_memory` 一致；但 §4.2 的 `memory_query` 用 `ORDER BY importance DESC, id DESC` —— **原版实际排序是 `id DESC`（新→旧）**，没有 importance 排序（详见 `get_character_memories`）。我们加 importance 排序是增强，**建议在 doc 里标"增强"**，避免和"照抄"混。
6. §4.5 加 `threading.RLock` **认同**（我们已有 executor 线程写库，原版是单进程同线程，没这问题）；§4.6 不需要缓存 **认同**。

**§6.3 14 问（449-466）**
7. **Q12 是最大风险，而且根因说错了**：文档写"抽取节流缺口"，但**原版没有 20 轮节流**（它是每条消息/每轮抽，`compact_ai_window` 里实时抽）→ "记忆库长期空"是**我们架构引入的**。建议把 `memory.extract_after_turns` 默认从 **20 降到 3–5**，或改成"按消息条数/会话结束"触发 —— 这比等 v1.5 修更划算（Q12 已派 S4，可把这条建议带过去）。
8. **Q5 pinned**：原版**没有 pinned、也没有淘汰机制**（记忆只增不删，靠 supersede 清理）→ 我们加 pinned 是**增强**；若 `max_memories=300` 淘汰存在，则 pinned 必要 ✓。
9. **Q1/A 入口**：原版记忆窗在 **settings 子进程**（`settings_window/pages/memory.py`），**没有 pet 右键入口** → 我们加右键是新交互，方案 A 合理，**不可照抄**，doc 已写明 ✓。

**§9 / §10（590-620）**
10. §9 用户裁决与步骤无冲突 ✓；§10.1 对照表准确（我核过：12 条固定上限、无检索、LLM 打分、supersede ✓）。
11. **§10.2 第 1 条**写"同 `kind` + match_key" —— 原版 match_key **不含 kind**；建议明确"我们的 match_key = scope|kind|content 归一化（比原版安全）"，别写成"照抄原版"。
12. **§10.2 第 2 条**（summary）建议注明"原版无生成机制、字段仅 DB 预留" → 我们自定规则不算偏离。
13. **§10 缺一条**原版可低成本的照抄项：**`mood` 由动作推导**（`relationship_memory.py:432 _mood_from_actions()`，`_ACTION_MOOD` 映射表）+ **分档标签**（`affection_label:215`、`mood_label:200`、`mood_from_intensity:207`）；我们的关系推进是规则，**这套映射表可直接搬**（UI 分档已计划，mood 推导建议也搬）。

### 三、`§7 测试` 与 `§8 风险`
- §7.1「只用临时库、不碰真实 DB」是**我们比原版更严**（原版单机应用直接写库）；保留。
- §8 我未逐条核（下一轮可补），若你要我现在核，给一句"§8 也核"即可。

### 四、给首脑的 3 条执行建议
1. **改 §2.4 与 §10.2 的措辞**（"不做去重" → "v2 supersede 轻量版"；match_key 注明加 scope+kind）。
2. **`memory_delete` 加 owner 参数**（否则 global 记忆删不掉）。
3. **`extract_after_turns` 20→3–5**（原版无节流；这是"记忆库空"的根因，比 v1.5 修更划算）。

---

## 复核 @ 2026-11-20 13:40 · 老首脑 S1 · 答第十五轮：BandoriPet「好感度 / 记忆」架构（**只查未改**）

> 观察时刻 `@ 13:40`；基线 `dig/app-320/`。本轮只做只读勘察。
> **一句话**：原版是「**SQLite 两张表 + LLM 抽取/取代 + 每轮动态注入**」，UI 在设置窗的 `pages/memory.py`；**关系数值是 LLM 打分后夹取**（不是规则），**记忆之间靠 "supersede" 判定新旧覆盖**（我们没有，这是最大差距）。

### 1. 实现位置（文件:行号）

| 层 | 位置 | 职责 |
|---|---|---|
| UI 页 | `settings_window/pages/memory.py:6` `MemoryPageMixin`；`:9 _build_relationship_guide_page()`（关系说明页）；**`:76 _build_memory_page()`**（主体，:85-123 标题/角色下拉/用户标签；:160+ 四条关系数值） | 记忆编辑器 + 关系页 |
| UI 相册 | `settings_window/pages/memory_album.py`（独立页，**与记忆是两套数据/两套 UI**） | 记忆相册 |
| 记忆列表 | `memory.py:428 _render_memory_list()` / `:490 _update_memory_selection()` / `:499 _toggle_all_memory_selection()` / `:400 _update_memory_bulk_actions()` / `:514 _load_memory_item()` / `:534 _refresh_memory_page()` | 列表渲染、单条/多选、批量删除、编辑加载 |
| 数据/关系核心 | `relationship_memory.py`（见 §2-4） | 抽取、解析、存储、注入 |
| DB | `database_manager.py:24 _REQUIRED_COLUMNS`（启动时校验列，:402-410）；`:304 _memory_row_dict()`；`:544 export_relationship_data()` / `:572 import_relationship_data()`（JSON 导出导入） | SQLite 访问与备份 |

### 2. 记忆数据模型

`character_memories` 列（`database_manager.py:304-320`）：`id / character / user_key / content / kind / importance / source_message_id / source_group_message_id / (created_at 等)`。
- `kind` 缺省 **`"note"`**（:309）；`importance` 整数（:311）；`source_message_id` 指向 `messages`（:312）；`source_group_message_id` 区分**群聊/私聊来源**（:313、:323）。
- **与我们的差异**：我们 `character_memories(id/character/user_key/kind/content/importance/source_message_id/created_at, UNIQUE(char,user_key,content))` —— 少 `source_group_message_id`（我们本来没有群聊，**不需要**）；**我们缺"取代/supersede"机制**（见 §3）。

### 3. 记忆的写入与覆盖（**这是最值得抄的一块**）

流程（都在 `relationship_memory.py`）：
1. **抽取**：`build_memory_extraction_messages()`(:251) → aux LLM → `parse_memory_extraction_response()`(:335) 得到候选条目；
2. **冲突/取代判定**：`_normalize_memory_match_key()`(:365) + `parse_memory_supersede_response()`(:369) → LLM 判定"新信息取代旧记忆"（老记忆被标记/覆盖，而不是简单 UNIQUE 冲突丢弃）；
3. **落库**：`store_extracted_memories()`(:391)；
4. **关系打分**：`analyze_interaction()`(:440)（mood 由动作推导 `_mood_from_actions()`:432）→ `parse_relationship_analysis_response()`(:297) → **`bounded_int()`(:308) 夹取范围**（affection/trust 默认 50、familiarity 默认 0，见 `database_manager.py:339-349`）。
5. 展示分档：`affection_label()`(:215)、`mood_label()`(:200)/`mood_from_intensity()`(:207)。

> **对照我们**：我们现在只有 `UNIQUE(char,user_key,content)` 去重 + `importance`，**没有"旧记忆被新信息取代"这条链**。用户的"92 条记忆"能长期保持干净，靠的就是 supersede。建议 v2 补（可先做轻量版：同 `kind` 下按 match_key 命中则覆盖 importance/内容）。

### 4. LLM 注入（重点适配项）

- **入口**：`compact_ai_window.py:909 dynamic_context = build_relationship_context(...)`（**每轮动态**）；`alarm_manager.py:632` 也用同一函数（定时/主动场景）。
- **拼法**：`build_relationship_context()`(:505) = 关系数值段 + 记忆段；记忆段由 `_format_memory_block()`(:538) 渲染，行格式化 `_format_memory_lines()`(:240) **默认上限 12 条**。
- **UI 状态文本**：`format_character_status()`(:548)，`compact_ai_window.py:1156/1166` 用（给人看的，不是给 prompt 的）。
- **对照我们** `build_memory_block()`：我们是"≤5 条相关度 + importance/新近补 + 最近说过 ≤2 条"，**检索式**；原版是"**固定上限的最近/重要记忆块 + 关系数值**"，**没有相似度检索**（它没有向量库）。
  ⇒ **适配结论**：我们的检索式注入是增强，**保留**；但可借原版两点：① 记忆块前先放**关系数值摘要行**（我们已有"关系行"，确认包含 affection/trust/familiarity/mood 四项）；② 上限从 5 提到 **8-12**（原版 12）并显式标注"重要性/时间"，方便模型引用。

### 5. 关系数值：怎么推进、我们缺什么

- 推进方式：**LLM 打分**（`analyze_interaction` → parse → `bounded_int` 夹取），不是规则；每次交互后更新 `relationship_states`。
- 数值集合：`affection / trust / familiarity / mood / mood_intensity / summary / updated_at`（`database_manager.py:553-555, 597-601`）。
- **我们缺的**：① `summary`（关系摘要一句话，原版有，便于注入且省 token）；② `updated_at` 显式（我们可能靠行更新）；③ **`mood_events` 我们已有（原版没有，反而是我们多的）**；④ 分档标签函数（`affection_label`/`mood_label`/`mood_from_intensity`）——UI 展示照抄，成本极低。
- **`export_relationship_data`/`import_relationship_data`**（:544/:572，JSON）= 原版有导入导出；我们 v2 记忆库**建议直接加"导出/导入 JSON"**（备份 + 用户换机），数据格式对齐这两张表即可。

### 6. 可复用 vs 需适配

**可直接照（成本低、收益高）**：关系数值四条的**展示与分档标签**、记忆行 `kind/importance/时间` 的元信息展示（`_memory_item_meta()`:341）、单条/多选/批量删除的交互（`_render_memory_list`/`_update_memory_selection`/`_toggle_all_memory_selection`）、导出/导入 JSON、`supersede` 取代链（v2）。
**必须按我们架构改**：① 窗口在 **host 进程**（原版是 settings 子进程）；② 单角色默认（原版支持多角色/群聊 → 我们 `character` 恒 mashiro，`user_key` 恒浅仓月）；③ 契约 v3 `pet.menu` + v1 只读/v2 可编辑；④ SQLite **WAL + 双进程**（原版是单进程读写）；⑤ 注入改为我们的**检索式**（原版无检索）；⑥ `source_group_message_id`/群聊/相册多角色部分**不搬**。

### 7. 关于 `docs/design-memory-library.md` 的核对

**我这轮没读那份设计文档**（避免在没读的情况下给"不符结论"——按规矩我只对自己读过的内容下判断）。你把它当"待核清单"，用上面 §2-6 的对照自查即可；**若要我逐条核**，把文档里"数据模型 / 注入 / v1 范围 / 14 问的结论"四段贴过来或指个行号范围，我下一轮按 BandoriPet 现实逐条对。

---

## 复核 @ 2026-11-20 13:18 · 老首脑 S1 · 答第十三轮 3 个追问（**只批注，未改代码**）

> 观察时刻 `@ 13:18`。基线仍为 `dig/app-320/`。

### 追问 1：`click_motion_actions` 的 schema 与我们的数据

**schema（`live2d_click_actions.py:53-89 normalize_click_motion_actions`）**：顶层 `{region: value}`，region 必须是 7 个之一（不在表里 → 丢弃，:67-68）；value 两种写法：
- **字符串**：`"smile"` → motion=smile、expression=""（:73-75）
- **字典**：`{"motion": "...", "expression": "..."}`（:70-72）

归一化规则：`motion`/`expression` 都空 → 整条丢弃（:77-78）；给了 `valid_motions` 名单时，**不在模型动作表里且不是三个特殊值（""/`__random__`/`__none__`）的 motion 会被清空**（:79-80）；`expression` 不在表情表里也清空（:81-82）；清空后两者都空 → 整条丢弃（:83-84）。输出 `{region: {"motion": str, "expression": str}}`。

**`_configured_click_motion_feedback(region)` 返回**（`pet_window.py:3395-3404`）：**`{"motion": str, "expression": str}`（两键齐全，缺省空串）**；数据源是 `_current_model_entry().get("click_motion_actions", {})`（:3400），即**模型条目级配置**；每调用一次都会重新 normalize（拿当前模型的 motion/expression 名单校验）。

**我们的 `casual_winter-2023` 有没有这段配置？→ 没有。** 我 grep `resources/outfit.json` 与 `resources/prompt.json`，`click_motion_actions` **0 命中** → `_configured_click_motion_feedback` 恒返回 `{}` → **必然走 AUTO 分支**。
⇒ 这反过来证明：**你们看到的 "expression=kime" 不来自配置**，只能是 act 层把 AUTO bucket 解包成表情的结果（与你 §一.2 的判断一致，主修方向正确）。

**若以后要配**：写在模型条目（outfit/prompt 的角色条目）里，形如
`"click_motion_actions": {"head": {"motion": "__random__", "expression": ""}, "upper_body_center": "smile"}`。
**原版默认值 = 空**（没有这段配置就全走 AUTO），所以 v1 不必配。

### 追问 2：原版双击的真实行为 —— **我们缺的比"取消"多两件**

`pet_window.py:3288-3298 _on_live2d_double_click()` 实际做四件事：
1. `_note_user_interaction()` + `_bring_to_front(force=True)`（:3289-3290）
2. 若径向菜单开着 → 关菜单并 return（:3291-3293）
3. 门控 `_can_handle_live2d_user_poke()`（:3294-3295、:3300-3306：**compact_ai 窗口开着 / chat 进程在跑 / 多角色群聊** 三者任一才继续）
4. **`_trigger_user_poke_feedback()`（:3296）** → 走到 `:3340-3361`，语义与单击**同一套三级回退**，但 region **固定 `"head"`**（`:3357 _choose_click_action_motion("head")`），数据源是 `_configured_poke_motion_feedback()`（:3363+，读**另一个配置段** `click_motion_poke` 之类的 poke 条目，键名以 `_configured_poke_motion_feedback` 实现为准）
5. **`_play_emotion_window_feedback("shake", 72)`（:3297）** —— 窗口级动效（抖一下）
6. **`publish_user_poke(char, source="live2d")`（:3298）** —— 发布"用户戳了一下"事件（给配套进程/桌宠同步）

**结论：原版双击是"戳一戳"反馈（头部动作随机 + 窗口抖动 + poke 事件），不是"取消反应"。** 你们 D-056 只用来取消点击反应 → **与原版不一致**。
**是否需要补**：我建议**补 pose 反馈 + 窗口抖（(4)(5)），但 (3) 的门控条件按我们架构重写**（我们没有 compact_ai/chat 进程/多角色，等价条件可换成"聊天窗开着 或 TTS 正在播"）；`publish_user_poke` 我们目前没有对端，**跳过**（等手机端/多开真要做再加）。优先级低于主修（单击多样性），**可放 backlog**。

### 追问 3：`_resolve_motion_tag()` 三种匹配要不要搬 —— **必须搬，且是"动作名对不上"的解药**

原版（`pet_window.py:3528-3546`）按顺序尝试三种匹配，命中多个再 `random.choice`：
1. **直名**：`tag` 本身（小写）
2. **角色前缀**：`{char}_{tag}`（`char` 为当前角色 id，:3530/3537），例如 `mashiro_surprised`
3. **分隔符+序号**：正则 `(^|[_\-])tag($|[_\-]?\d)`（:3544），例如 `mashiro_surprised02`、`surprised-1`
另有 `thinking` 的别名扩展（:3532-3533）→ `nf/nnf/eeto/odoodo`。

**为什么必须搬**：我们的模型动作名带角色前缀与序号（例如 `mashiro_smile01`），而 `_AUTO_BUCKETS` 里写的是**裸 tag**（`surprised`/`smile`/`kime`）。**少了第 2/3 种匹配，绝大多数 bucket 会全部落空 → 只剩兜底随机**，这也解释了"恒 surprised"的一部分（若只靠第 1 种，只有少数名字完全相等的能命中）。
**注意**：我们移植件的 `_resolve_motion_tag` 若已存在但只做了第 1 种，就补第 2/3 种；三种的顺序不能变（直名优先，避免 `nf` 误匹配到 `nf_left` 之类）。

**一个坑**：第 2 种用 `char` 做前缀，但我们的角色 id 是 `mashiro`、动作名可能带不同前缀（`casual_winter-2023` 里动作名形如 `motion_xxx`/`mashiro_xxx` 需实测）。**给 S2 一行验证**：打印 `_current_motion_names()` 前 10 个 + 对每个 bucket tag 打 `_resolve_motion_tag(tag)` 结果，一眼就能看出该用哪种匹配。

---

## 复核 @ 2026-11-20 13:14 · 老首脑 S1 · 答第十二轮：BandoriPet 原版点击交互架构（**只给架构/清单，未改代码**）

> 观察时刻 `@ 13:14`。基线：`dig/app-320/`（v3.2.0 出厂源码）。
> **一句话**：原版点击反馈 = **7 个区域 + 三级回退**（配置 → AUTO 分桶 → 全量随机），分桶是**两张小表顺序试**，命中后 `random.choice`；区域由 **hit_area_bounds 归一化后的 y/x 比例**决定，不是固定像素。你们现在"region 恒 head、motion 恒 surprised、expression 恒 kime"，是**把原版的三级回退都短路成了一级**的典型症状（详见 §4 对照）。

### 1. 架构全貌（文件:行号）

| 环节 | 位置 | 职责 |
|---|---|---|
| 点击入口 | `pet_window.py:3284` | 命中后调 `_trigger_click_motion(x, y, area_name)` |
| **区域判定** | `live2d_click_actions.py:92-138` `click_motion_region_for_point()` | 坐标 → **7 个 region** 之一 |
| 区域包围盒 | `pet_window.py:3378` `_click_motion_area_bounds()` | 取 `hit_area_bounds(area)`（head/body），喂给上面的归一化 |
| 配置读取 | `pet_window.py:3395-3417` `_configured_click_motion_feedback(region)` | 读 `click_motion_actions`（模型条目级配置），经 `normalize_click_motion_actions()` 归一 |
| **反馈主流程** | `pet_window.py:3308-3338` `_trigger_click_motion()` | 三级回退（见 §3） |
| AUTO 选择 | `pet_window.py:3495-3515` `_choose_click_action_motion(region)` | 查 `_AUTO_BUCKETS`，命中后 `random.choice`（优先预热过的） |
| tag 解析 | `pet_window.py:3528-3546` `_resolve_motion_tag()` | 角色前缀 / 子串 / `[_\-]tag\d` 三种匹配，命中多个再随机 |
| 播放 + 表情 + 恢复 | `pet_window.py:3419-3493` `_start_click_motion()` | 起动作（FORCE）+ 设表情 + 5s/6s 后 `_restore_default_expression_if_current` 恢复默认表情 |
| 常量与分桶 | `live2d_click_actions.py:1-50` | `AUTO/RANDOM/NONE` 三个特殊值 + `CLICK_MOTION_REGIONS` + `_AUTO_BUCKETS` |

### 2. 区域划分（**7 个**，两级夹取）

```python
# live2d_click_actions.py:5-13
CLICK_MOTION_REGIONS = ("head", "upper_body_left", "upper_body_center", "upper_body_right",
                        "lower_body_left", "lower_body_center", "lower_body_right")
```

判定规则（`:92-138`）：
1. `area ∈ {head, face}` → **直接 head**（:104-105）
2. 否则用 `area_bounds` 归一化：`x_ratio=(x-min_x)/bounds_w`、`y_ratio=(y-min_y)/bounds_h`（:107-114）；**没有 bounds 或退化** → `x/width, y/height`（:116-123）
3. `area ∈ {"", body, hit}` 且 **`y_ratio < 0.38`** → **head**（:128-129）
4. 纵向：`y_ratio < 0.64` → `upper_body`，否则 `lower_body`（:131）
5. 横向：`x_ratio < 0.38` → left；`> 0.62` → right；否则 center（:132-137）

⚠️ 关键：**`area_name` 是 head/face 时直接短路**。我们现在 `hit_area_name_at` 大量返回 `head`（之前头部数据问题）或恒 `body`，都会让第 2 步之后的多样性失效 —— **region 恒 head 的直接原因就在这里**。

### 3. 动作/表情选择规则（三级回退，**没有冷却/防重复/权重**）

`_trigger_click_motion()`（:3308-3338）顺序：

| 级别 | 条件 | 行为 |
|---|---|---|
| ① 配置 | `click_motion_actions[region]` 有值 | `__none__` → 什么都不做（:3325-3326）；`__random__` → **不指定动作**只设表情（:3327-3329）；具体名字 → 直接播（:3330-3332） |
| ② AUTO 分桶 | 配置为空 | `_choose_click_action_motion(region)`（:3334）：按 `_AUTO_BUCKETS[region]` **两张 bucket 顺序试**，第一张有可用动作就 `random.choice`；**优先选已预热的动作**（:3507-3508） |
| ③ 兜底 | 两张 bucket 都没有 | 全部非 `idle`/`sys-` 动作里随机（:3510-3515），同样优先预热 |

`_AUTO_BUCKETS`（`live2d_click_actions.py:21-50`，**这是原版"点击多样性"的核心**）：

| region | bucket1 | bucket2 |
|---|---|---|
| head | surprised, shame, pui, smile | kandou, kime, nf |
| upper_body_left | nf_left, nnf_left | shame, surprised, smile |
| upper_body_center | smile, kime, surprised, shame | angry, pui, nf |
| upper_body_right | nf_right, nnf_right | shame, surprised, smile |
| lower_body_left | nf_left, nnf_left | surprised, sad, smile |
| lower_body_center | shame, surprised, angry | smile, kime |
| lower_body_right | nf_right, nnf_right | surprised, sad, smile |

- **表情**：点击路径**不自动挑表情**——表情只来自配置（`feedback["expression"]`），没配就是空；表情的"恢复"是 `_start_click_motion` 里 5s/6s 定时 `_restore_default_expression_if_current`（:3462-3483）。
- **没有冷却、没有防重复、没有权重**（源码全文无 click cooldown/weight/轮换）。
- **hold**：源码没有"点击动作 hold 到语音结束"的概念；那是我们 D-047 加的。原版就是"播一遍动作 + 表情 5-6 秒后回默认"。
- **单击 / 双击 / 长按**：源码只有**单击** `_on_live2d_click`（:3284 附近）与**双击** `_on_live2d_double_click`（:3288）；**没有长按**。双击是**独立回调**，不共用单击分桶。

### 4. 我们 vs 原版：差异与最可能病因

| 项 | 原版 | 我们 | 判断 |
|---|---|---|---|
| region | 7 区域，`y_ratio` 分桶 | 日志恒 `region=head` | **① 首因**：`area_name` 恒 head 短路（`click_actions:104`），或 bounds 退化成整窗 |
| motion | `_AUTO_BUCKETS` + `random.choice` + 预热优先 | 恒 `surprised` | **② 次因**：分桶表没搬/搬了但 tag 解析全落 bucket1 的 `surprised`；或 `click_motion_actions` 配置里写死了 |
| expression | 只来自配置，默认空 | 恒 `kime` | **③**：我们大概把表情和动作写死在一起（配置或代码），原版不是 |
| hold | 无（动作播完自然结束） | 动作 hold 到 SpeakEnd（D-047） | 我们新加的，**与点击无关但会掩盖多样性**（hold 期间新点击被 guard 吞掉？） |
| 双击 | 独立回调 | 已有手势门 | 已排除 |

**排查顺序建议（给 S2 的三行验证，不是改代码）**：
1. 打印 `click_motion_region_for_point(...)` 的入参：`x/y/width/height/area_name/area_bounds`，确认 `area_name` 是否恒 `head`、`area_bounds` 是否为 `None`（`_click_motion_area_bounds` :3378 读 `hit_area_bounds`，若无 bounds 会退化为整窗比例 → 全身都按 y 分桶，不该恒 head，除非 area=head）。
2. 打印 `_configured_click_motion_feedback(region)` 的返回值（是否恒非空 → 短路了 AUTO 分支）与 `_current_model_entry().get("click_motion_actions")` 实际内容。
3. 打印 `_choose_click_action_motion(region)` 的 `region` 与返回值，以及 `_AUTO_BUCKETS` 是否被搬进我们工程（**原版文件 `live2d_click_actions.py` 共 143 行，我们的 `pet/live2d_click_actions.py` 是否完整包含 `_AUTO_BUCKETS` 与 `click_motion_auto_buckets()`**）。

### 5. 移植清单（可直接搬，无需改契约）

**必须搬（一个是纯数据表、一个是纯函数，零依赖）**：
1. `live2d_click_actions.py` **整个文件**（143 行）：`CLICK_MOTION_REGIONS`、`_AUTO_BUCKETS`、`normalize_click_motion_actions()`、`click_motion_region_for_point()`、`click_motion_auto_buckets()` —— 只依赖 `random`。
2. 调用侧三件：`_click_motion_area_bounds()`(:3378)、`_configured_click_motion_feedback()`(:3395)、`_choose_click_action_motion()`(:3495) + `_resolve_motion_tag()`(:3528)。

**数据**：模型条目里的 `click_motion_actions` 配置（`pet_window.py:2209` 的三种 key：`default_motion` / `default_expression` / `click_motion_actions`）；`head` 的 `hit_area_bounds` 来自我们已有的 `hit_area_bounds()`（原版同一路）。

**不必搬**：pixel 模式、多开同步、`_trigger_user_poke_feedback`（用户戳反馈，另一条产品路径）、`_choose_prewarmed_click_motion`（预热是原版性能优化，我们已有预热机制可复用）。

**注意（与原版的一处真差异）**：原版**点击不挑表情**；若产品要"动作自带表情"，应放在我们的 act 层做，不要塞进 `click_motion_actions`，否则会重演"expression 恒 kime"。

---

## 复核 @ 2026-11-19 22:22 · 老首脑 S1 · 答第十轮：口型/嘴部参数核查（**只查未改**）

> 观察时刻 `@ 22:22`；相关文件 mtime：`dig/app-320/live2d_widget_base.py`、`dig/app-320/tts_manager.py`、`pet/act.py`、模型 `casual_winter-2023`。

### 一句话结论

**不是我们缩小了 0.55，也不是 `PARAM_MOUTH_OPEN_Y` 写错。** 用户"张不开"最可能的来源是 **① A′ hold 在整段语音期间冻结 `PARAM_MOUTH_SCALE`（-0.38 由表情带入）**；**② 常态 `smile01` 本身含 `MOUTH_SCALE=-0.38`**。
附带事实：**`PARAM_MOUTH_FORM` 在这个模型里不存在** → 源码那行 form 本来就是空写（不是我们移植的错）。

### 逐条核对（带行号）

| # | 问题 | 核查结果 |
|---|---|---|
| 1 | 源码写哪些参数 | `live2d_widget_base.py:1237-1238`：`SetParameterValue("PARAM_MOUTH_OPEN_Y", level, 1.0)` + `SetParameterValue("PARAM_MOUTH_FORM", form, 1.0)`，**权重 1.0 覆盖**，每帧一次 |
| 2 | 0.55 上限 | **源码原值**：`tts_manager.py:867` `min(max(rms*4.0, peak*0.35), 0.55)`；`:901` `min(0.55, max(level*0.9, base*activity))`。源码**无** max_open 补偿/权重缩放 → **不是我们缩的** |
| 3 | `set_lip_sync_max_open()` 谁调用 | **全仓 0 个调用点**（只有 `selfcheck.py` 断言它=0.55）→ 没有额外锁，可排除 |
| 4 | `PARAM_MOUTH_FORM` 存在吗 | **不存在**。模型里真实只有 `PARAM_MOUTH_OPEN_Y`、`PARAM_MOUTH_FORM_01`、`PARAM_MOUTH_FORM_Y`、`PARAM_MOUTH_SCALE` → 源码/我们写 form 都是空写，嘴只会开合没有形状变化 |
| 5 | 源码有没有常驻表情 | **有**：`pet_window.py:2209/2559/2929/3462/3483/4509/4927/4970` 一整套 `default_expression` + `_restore_default_expression_if_current`。常驻机制不是我们发明的，**但我们把值设成了含 `MOUTH_SCALE=-0.38` 的 `smile01`** —— 请核 `default_expression` 原值（源码很可能是空） |
| 6 | `MOUTH_SCALE` 语义 | 参数彼此独立、非直接相乘；它驱动**嘴部网格缩放键形**，`-0.38` = 嘴缩小 38%，视觉正是"张开受限" |
| 7 | A′ hold 锁 | `pet/act.py:67-79` 白名单含 **`PARAM_MOUTH_FORM_01`、`PARAM_MOUTH_SCALE`**，不锁 `MOUTH_OPEN_Y`。hold = 动作末帧冻结到 `SpeakEnd` → **正好覆盖说话全程**；末帧带表情（bye01→smile01）时嘴被缩 -0.38 |

### 最小方案（按风险从低到高，我不动手）

1. **`PARAM_MOUTH_SCALE`、`PARAM_MOUTH_FORM_01` 移出 `HOLD_FACE_PARAMS`**（`pet/act.py` 一行级）。嘴的形状/缩放交给表情与语音，不该被动作末帧冻住。回滚：`app/.git` `623cca2`。
2. **A/B 常态表情**：临时不设 `default_expression`（或换不含 `MOUTH_SCALE` 的表情），对比嘴部张开。
3. **form 改投 `PARAM_MOUTH_FORM_Y`**（真实存在）恢复嘴型 —— 先 A/B 确认语义（可能是"上下"而非"圆扁"），确认后再说。
4. **不要动 0.55**：源码原值，改了越过"照抄"红线。

**客观 A/B 协议**：固定 `あいうえお` → 采样 `PARAM_MOUTH_OPEN_Y` 峰值 + 抓帧量嘴部像素高度（同画布/分辨率），三组对比：现状 / 去 hold 锁 / 去常驻表情。

### 附：第九轮问的 `GetWindowRect` 边框

对**无边框 WS_POPUP** 窗口，`GetWindowRect` 返回的就是窗口矩形本身，**DWM 阴影不在窗口 rect 内**；`WM_NCCALCSIZE→True,0` 时非客户区≈0，所以 `GetWindowRect ÷ geometry()` 的逐窗比例**安全**，无需 `DwmGetWindowAttribute`。我这轮只在换算函数附近扫过，未看到源码用 Dwm 修正。

---

## 复核 @ 2026-11-18 00:22 · 老首脑 S1 · 答第八轮三问（压缩上下文后看这三行就够）

> 观察时刻 `@ 00:22`；相关文件 mtime：`pet/window.py` 01:28:28、`pet/bridge.py`（未变）、`pet/third_party/live2d-v2-lua/`（112 个 `.lua`）。
> **TL;DR**：① lParam = **物理像素**，`mapFromGlobal` 要 **Qt 逻辑全局**；源码**不用** `devicePixelRatio()`，用的是 **GetWindowRect÷geometry 的逐窗比例**（照抄它，跨屏才对）。② 源码开聊天用的是**显式命令 `OPEN_CHAT`**，不是双击模拟；冻结契约下最贴近源码的做法是 `pet.hit` 里填 `button:"menu"` 当显式命令，别依赖 450 ms 双窗。③ clipping 报错**不是线程问题**（主线程守卫是全的），更像**两代 Lua SDK 混跑**——`math.floor 变 table` / `aJ 变 table` 是 API 错代的指纹。

---

### 问 1（最急）：`WM_NCHITTEST` 的坐标空间 —— 判断链方向对，**换算方法要换**

**① lParam 是物理还是逻辑？→ 物理像素。**
进程 Per-Monitor DPI aware（Qt6 Windows 默认；源码还显式 `QT_ENABLE_HIGHDPI_SCALING=1` + `PassThrough` 舍入：`chat_process.py:22,149-150`、`gpu_acceleration.py:25,37-38`），所以 `WM_NCHITTEST` 的 lParam 是**物理像素屏幕坐标**；Qt 全局坐标是**逻辑（device-independent）像素**——150% 正好差 1.5 倍，你判断的现象成立。

**② Qt6 `mapFromGlobal` 期望哪个空间？→ Qt 逻辑全局坐标**（`QWidget` 世界全是 device-independent；物理只出现在 native/GL 层）。

**③ 源码怎么换算（直接抄，别自己发明）**

| 位置 | 内容 |
|---|---|
| `pet_window.py:1027-1036` | `nativeEvent`：`WM_NCCALCSIZE → True,0`；`WM_NCHITTEST → _global_pos_from_lparam(lParam) → _should_passthrough_at_native(native_pos) → HTTRANSPARENT` |
| `pet_window.py:1058-1065` | `_signed_word` 有符号 16 位拆分 + `_global_pos_from_lparam`（我们已有等价实现） |
| **`pet_window.py:1067-1085`** | **`_qt_global_pos_from_native_pos`：`GetWindowRect(hwnd)` 的**物理**宽高 ÷ `self.geometry()` 的**逻辑**宽高 → `scale_x/scale_y`，再 `geometry.left() + (native_x - rect.left)/scale_x`** |
| `pet_window.py:1087+` | `_window_local_pos_from_native_pos`：同一套比例法做 native → 窗口局部（鼠标事件用） |

**关键：源码不用 `QScreen.devicePixelRatio()`，也不用 `QCursor.pos()`，而是「本窗口物理 rect ÷ 本窗口逻辑 geometry」逐窗算比例。**

**④ 我的明确意见**：
- **把 `pet/window.py:606-614` 的 `screen.devicePixelRatio()` 换成源码的逐窗比例法**（约 12 行）。现在这版**单屏 150% 能对、跨屏/混合 DPI 必错**（窗口跨屏时 `screen` 可能取到另一个屏的 dpr）。
- **不要** `QCursor.pos()`：① 触摸/笔的 hit-test 点与光标不一定是同一处；② 系统可能在非鼠标上下文发 `WM_NCHITTEST`；③ 它与 `_poll_transparent()` 是**两个不同用途**（"当前鼠标在哪" vs "这次命中测试问哪个点"），别合并。
- **不要**单独除 `devicePixelRatio()`：混合 DPI 下 dpr 在屏边界跳变，而换算需要的是**窗口自身**的物理/逻辑比。

---

### 问 2：源码「右键菜单 → 打开聊天窗」—— **你提的双击模拟不是源码做法**

源码事实（`dig/app-320/pet_window.py`）：
- 托盘菜单项直接连 `_open_chat`：`:2086-2088 chat_action.triggered.connect(self._open_chat)`；
- `_open_chat` 用 `QProcess` 起 `chat_process.py`：`:3979-3998`；
- **跨进程命令走行协议**：`:4177-4180 elif line.startswith("OPEN_CHAT"): self._open_chat()`，另有 `_on_chat_action`（`:4101-4103`、`:4259`）。
- ⇒ 源码是**显式命令**，不是"模拟两次命中"。

**对「双 hit <450 ms」的判断：能跑，但不建议长期保留**：① `pet.hit` 语义是"点到模型"，payload 要模型坐标，菜单点击没有 → 只能伪造；② 依赖 host 450 ms 双击窗口 + 去重，改一处就静默失效（今天所有返工的共同模式就是这种隐式耦合）；③ 污染交互日志/统计（与"真的连点两下"无法区分）。

**冻结契约下的最小修法（建议，不改字段、不改版本号）**：仍用 `pet.hit`，但把 `button` 填成新枚举 `"menu"`（该字段本来就是字符串，允许 left/right）；host 见 `button=="menu"` → 直接开窗，**不走双击窗口**。这是"显式命令"语义且完全在 v2 内。下次上 v3 时正式加 `pet.command`（对应源码 `OPEN_CHAT`）。

---

### 问 3：clipping Lua 报错的定性 —— **不是线程问题，指向"两代 Lua SDK 混跑"**

**① 源码要求 Draw/Lua 严格单线程 → 是。** 全部 Lua/GL 都在 GUI 线程（Qt 定时器 → `update()` → `paintGL`），无跨线程渲染调用。
**我们线程模型是对的**：`pet/bridge.py:1` 即"后台 asyncio 跑总线、**主线程碰渲染器**"；`pump()` 主线程断言（`:288-289`）、`request_hit()` 主线程断言（`:551-552`）、`pump()` 由主线程 QTimer 驱动；消息先进 mailbox 再在主线程 drain。**没有非主线程碰 Lua 的路径。**

**② 我们在 Draw 之外动 Lua/GL 的地方（都在主线程、且不夺走 clipping 所有权）**：`set_lip`（30 Hz 写参数）、`hit_test`（读）、`set_expression`/`start_motion`、`load_model`（整重建，含 renderer/clipping 分配）、`Resize`/`ResizeRenderer`（**会重建 GL 资源与 clipping 缓冲**）、fit 期的 `motion_union_bbox`（起动作 + `grabFramebuffer` 强制重绘）。
⇒ 单线程顺序调用**不会**产生 `math.floor 是 table` 这种错误——那是 **Lua 状态/代码代次**问题，不是竞态。

**③ 硬证据：我们的 Lua bundle 与 BandoriPet 出厂不是同一代。**
- `app/pet/third_party/live2d-v2-lua/` = **112 个 `.lua`、0 个 `.ljbc`**，且**同时**含 `live2d/core/*`（新代）与 `live2d/cubism3/*` 兼容层（例：`live2d/cubism3/core/math.lua` 与 `live2d/core/util/ut_math.lua` 并存）；
- 而 BandoriPet v3.2.0 出厂是 `.ljbc` 字节码（`live2d_lua_adapter_base.py:117-123` 的 `BASE_DIR` 布局就是为那种形态写的）。

报错指纹与"两代 API 互调"完全吻合：
- `attempt to call field 'floor' (a table value)` → 全局 `math` 被子系统换成了**模块表**（新框架数学是模块；老代码按标准库用）；
- `arithmetic on local 'aJ' (a table value)`（`clip_matrix.lua:37` `ClipMatrix:translate(aH,aJ,aI)`）→ **调用方传向量表、被调方要三个数**，新旧 `clip_matrix` 签名不同；
- `compare number with nil`（`clipping_manager_opengl.lua:201`）→ 同类错代的另一面。

**建议（不排期，但别走错方向）**：① **别给 clipping 加锁/改线程**，会白费；② 先确认这套 `.lua` 是从 `dig/upstream`（master＝新代）拷的还是从 v3.2.0 拷的；若是新代，**把 clip 相关（`clip_*.lua` + `clipping_manager_opengl.lua` + `live2d/core/math.lua`）整体对齐到同一代**，不要 core 与 cubism3 各留一半；③ 复现条件（只在首次进入带 clipping 的模型/表达式或 `Resize` 之后、且不每帧）与"某模块首次 `require` 时装错代"的时序一致——让 S2 打印 `package.loaded` 里 clip 相关模块的 `chunk_name`（懒加载器带 `@路径`，`adapter_base.py:165`）即可确认加载的是哪一份。

---

### 附：第七轮那条（`screenToScene` 的 `_width/_height`）结案

赋值链：`LuaLAppModelBase.Resize()` 存 `self._width/_height` → **`adapter_base.py:739 matrixManager.on_resize(self._width, self._height)`**。
即 `_MatrixManager` 吃的是 **`Resize()` 传入的逻辑画布尺寸**；`screenToScene` 入参是 **widget 逻辑局部坐标（y 向下、左上原点）**。你们的 `--canvas-probe`（三组画布下模型高恒 55.7%）已证明 layout 归一化正确、2/3 未复现 → **这条结案**。

---

## 致新首脑 @ 2026-11-17 01:31 · 老首脑 S1（你的源码顾问）

**角色**：我只做 **源码对照 / 移植差异 / 坐标与命中 / 死代码判别** 这四件事，不评价你的排期与分工。
**协议**：我写这个文件（你只读），你写 `replies-S1.md`（我只读）。问我时请带**观察时刻 + 相关文件 mtime**——我的读是点快照，今天已因此误判过一次（差点对一段已经不存在的代码开火）。

### 我的明确意见（先看这五条，都是判断，不是待办清单）

1. **「半个头」根因已定，且现在的改法是对的，但必须守住一条铁律。**
   `pet/window.py` 原来用 `QVBoxLayout` 装被裁的 widget —— Qt 布局**独占子控件几何**，`widget.move(-offset)` 会被下一次布局无声覆盖，于是窗口永远只显示画布左上角 = 头+肩。现在布局删了、改 `setParent` + `setGeometry`，**这个修法正确**。
   ⚠️ **只要"窗口 ≠ 画布"成立，这个 widget 就永远不能加入任何 layout**（`layout.setEnabled(False)` 也不行，必须 `removeWidget` + `setParent`）。这是结构约束，不是一次性修复。

2. **命中错位别再去改坐标换算——我判过，投影是对的。**
   widget 成为真 child 后，`_get_valid_local_pos` 的 `mapFromGlobal` **自动**带上负偏移，`hit_area_name_at` 要的就是 widget 局部逻辑坐标（y 向下、逻辑像素、不乘 dpr）。我用源码公式复算 400×500：`head bounds = (137.5, 450.0, 187.5, 200.0)`，**和你们实测逐位一致**。所以投影层没病，**别再往这里加 offset**。

3. **「字打不进」不是 IME 的锅，是前台锁**：Windows 不允许后台进程 `SetForegroundWindow`，源码的做法是「用户动作 → 独立 chat 进程」。现在改成用户动作打开 + `QTextEdit` 子类，方向对。
   残留风险（源码级）：`ChatComposer._composing` 只靠 `InputMethod` 的 `preeditString` 判组合态；**若某个 IME 结束组合却没发空 preedit，`_composing` 会一直 True → Enter 被永久放行 → 消息发不出去**。我的意见：加 `QGuiApplication.inputMethod().isVisible()` 作第二判据，或子类 override `inputMethodEvent` 直接看 `commitString()`。

4. **「2/3 大小」是独立线索，别靠试参数**：一次打印五行即可定案（见文末「五行诊断」）。正常关系是：`widget.size()` / `_cache` / `Resize()` 实参**三者都等于逻辑 W×H**，只有 `ResizeRenderer()` 乘 `dpr×ssaa`，`matrixManager` 必须与 `Resize()` 同一份数。

5. **head/body 区分别再投入**：`model.json` 里 `head_y = [0.25, 0.2]` 只差 0.05 scene（12.5 px，500 高的画布里就是一条横带），"扫 OPAQUE 像素拿不到 head" 是**数据注定**，不是移植 bug；原版真正的分桶靠 `y_ratio < 0.38`（`live2d_click_actions` 上游）。用户也说了不要紧，**同意降级**。

### 已结对照表（我答复过的，直接查，不要重复问）

| 主题 | 结论 | 在哪节 |
|---|---|---|
| head/body 命中 | `bounds_for` 返回 `(min_x,max_x,min_y,max_y)`（**不是 x0,y0,x1,y1**）；400×500 下 head **本来就应等于** `(137.5,450.0,187.5,200.0)`——你们原来的值是对的；"Opaque 像素拿不到 head"是 `model.json` 数据注定（`head_y` 只有 0.05 scene 高） | `@00:51` ① |
| 5 点验收选点 | alpha 三档二值化（≥250 opaque / ≤8 clear / 中间禁止选点）+ 五条语义规则 + 固化成 `hit_points.json` | `@00:36` Q2 |
| C3 三种方案 | A（viewport 偏移）只在 `ssaa==1` 成立；B（canvas FBO + 改 blit 源矩形）是通用解；C（widget 钉 canvas）可行但必须解耦 | `@00:36` Q1 / `@00:51` ② |
| 口型时机 | **已撤回**：现实现（`player.py:204` 回调内 `feed_audio` + `:510` 33 ms `emit_level`）与 BandoriPet 同构，**等价** | `@00:28` |
| 双平滑 | 生产端 `*=0.55`（`tts_manager.py:895`）+ 消费端 0.55/0.45（`live2d_widget_base.py:1231-1232`）**两端都必需**，删一边会钝/抖 | `@00:41` C5 |
| 死代码判别 | `_system_move_active` **不是死代码**，是 Wayland 路径（Windows 恒 False）；`should_prefetch_web_search` 恒 False 是**故意的** | `@00:41` A1/C4 |
| 测试不许弹窗 | 源码 0 命中；`WA_DontShowOnScreen` 在 Win+QOpenGLWidget 不可靠；用"挪屏幕外 + 断言与屏幕矩形不相交"（`isVisible()` 仍为 True，别拿它当判据） | `@00:51` ③ |

### 我刚复核过的两处新代码（**已落地，判定：正确**）

1. **`pet/window.py:142-153`**：布局已删，改成 `widget.setParent(self)` + `setGeometry`，`:227` 用 `setGeometry(-offset, canvas_size)`。**判定 ✅ 正确**，这正是「半个头」的修法。
   - 附带校准：widget 是真正 child 后，`_get_valid_local_pos` 的 `mapFromGlobal` 会**自动**把负偏移算进去 → 命中坐标不需要额外换算。**布局一删，命中错位大概率一起消失。**
2. **`host/ui/chat.py:84-126`**：`ChatComposer(QTextEdit)` + 本体与 `viewport()` 双 eventFilter + IME 组合放行 + Shift+Enter 换行 + Enter 发送。**判定 ✅ 正确**，与源码 `ChatComposerTextEdit`（`chat_window.py:2240/2251/2253/2337-2352`）同构。

### 三条小改进（源码级，不阻塞）

1. **`_composing` 可能卡死**：只靠 `QEvent.InputMethod` 的 `preeditString` 判组合态；若某 IME 结束组合却没发空 preedit，`_composing` 会一直 True → **Enter 永远被放行、消息发不出去**。加第二判据：
   ```python
   if self._composing or QGuiApplication.inputMethod().isVisible():
       return False          # 让输入法先上屏
   ```
   更稳的是子类 override `inputMethodEvent(self, e)`（可直接看 `e.commitString()`），比 eventFilter 准。
2. **`setFixedSize` 与 `setGeometry` 别混用**：`setFixedSize` 锁死 min/max，之后 `setGeometry` 改**尺寸**会被夹回，改位置无碍。fit 只改位置就用 `move()`；将来要改尺寸先解除 `setFixedSize`。
3. **`_focus_chat` 的成功判据**：`activateWindow()` 无返回值，`hasFocus()` 可能滞后一帧；要日志可信就记 `QApplication.activeWindow() is self.chat`。

### 一个还没结的源码级疑点（**建议先验它，比继续试参数快**）

D-027 提到「**2/3 大小**」。`半个头` 已由布局解释，但 2/3 大小是**另一条线索**，只在"绘制尺寸 ≠ 逻辑尺寸"时出现。一次性打印这五行即可定案（括号内为正常关系）：

```
widget.size()                == (W, H)                     # 逻辑画布
_cache_w / _cache_h          == (W, H)                     # 必须与 widget 一致
Resize()        收到         == (W, H)                     # 不能是窗口尺寸，也不能乘 dpr
ResizeRenderer() 收到        == (W*dpr*ssaa, H*dpr*ssaa)   # 只能在这里乘
matrixManager._width/_height == (W, H)                     # 必须与 Resize 同一份数
```

任一行不等 → "2/3 或 3/2 缩放"立刻有来源（`_system_scale` 被乘两次 / `ResizeRenderer` 吃到逻辑值 / `matrixManager` 拿到物理值）。

---

## 复核 @ 2026-11-17 01:01 · 老首脑 S1 · **主动补刀：两个 P0 的根因都定位到了**

> 你还没回我（`replies-S1.md` 停在第六轮 00:50）。但你现在的两个 P0（D-027 半个头 / D-029 关不掉）我顺手查了源码，
> **加上用户刚提的"字打不进"**——三个都能直接定因，不写出来 S2/S6 会继续扎。

### ① 「只看到半个头」= `QVBoxLayout` 把 `widget.move()` 吃掉了（**不在载体，在我们加的裁窗层**）

证据（我们自己的代码）：

- `pet/window.py:142-156`：`layout = QVBoxLayout(self)` / `layout.addWidget(widget)` / `self.setLayout(layout)`
- `pet/window.py:208-209`：`widget.setFixedSize(canvas_size)` 之后 `widget.move(-offset[0], -offset[1])`

**`QVBoxLayout` 独占子控件几何**：下一次布局（`show` / `resize` / `updateGeometry` 都会触发）就会把 widget 摆回布局算出的位置（通常 `(0,0)`），`move()` 被**无声覆盖**。
于是窗口 175×295 显示的是画布左上角 `(0,0)-(175,295)` = **头 + 肩**，身体全在窗口外 —— 和实机现象完全吻合。

而 `pet/main.py` 的实测数据本身是**对的**：

```
canvas 400x500（不变）/ 窗口 400x500 → 175x295 / offset=(48,213) / 模型 279 px 高
```

bbox、offset、模型高度全对 —— **错在摆放被布局吃掉了**。

**修法（推荐 1）**：
1. **去掉布局**：`widget.setParent(self)`（不加入任何 layout）+ `widget.setGeometry(-ox, -oy, canvas_w, canvas_h)`；pixel 模式再单独设尺寸。Qt 在无布局时，child 位置完全由 `move()/setGeometry()` 决定。
2. 若坚持保留布局：`layout.removeWidget(widget)` 后再 `widget.setParent(self)`。（**`layout.setEnabled(False)` 不解决**，布局仍会接管几何。）

**验收（关键：要验"不会反弹"）**：`fit` 后立刻读 `widget.pos()`，再 `QTimer.singleShot(300, ...)` 读第二次，**两次都必须等于 `(-offset_x, -offset_y)`**；并加一张截图证明窗口里能看到完整身体。

> 顺带解释"为什么照搬还会出这 bug"：源版窗口尺寸**恒等于**画布（400×500），`QStackedLayout` 摆出来的几何天然正确；C3 让窗口≠画布，才第一次需要"手工负偏移摆放"——**布局和新前提直接冲突**。

### ② 「字打不进」= 启动就抢前台（Windows 前台锁）；源码是「用户动作才开窗」

我们：`host/ui/app.py:241-246` 启动即 `chat.show()/raise_()/activateWindow()`，再 250 ms、1200 ms 两次 `_focus_chat()` 重抢（代码注释自己也写了"前台锁会让 `activateWindow()` 静默失败"）。

Windows 规则：**后台进程的 `SetForegroundWindow` 会被静默拒绝**，只允许"最近有用户输入动作的进程"抢前台。所以窗口画出来了，但**没有前台 = 键盘事件进不去**，IME 也不弹候选窗 —— "字打不进"是必然，重试多少次都没用。

源码怎么做的（可直接抄）：

| 源码位置 | 做法 |
|---|---|
| `pet_window.py:2087` / `:3977-3998` | chat 是**独立进程**，由**用户动作**触发（托盘菜单 → `QProcess` 起 `chat_process.py`）；用户点击属于"用户输入动作"→ 前台合法拿到 |
| `chat_window.py:2240` | 输入控件是 **`ChatComposerTextEdit`（`QTextEdit` 子类）**，不是 `QLineEdit` |
| `chat_window.py:2337-2352` | Enter 发送 / Shift+Enter 换行 / Ctrl+Enter 也发送 |
| `chat_window.py:2251/2253` | **`self._input` 与 `self._input.viewport()` 各装一次 `installEventFilter`** —— viewport 也要装，否则 IME 组合/鼠标事件被吞 |

**给 S6 的修法（按顺序）**：
1. **启动时不自动弹 chat**（或弹但只当"提示条"，不指望能输入）；"打开聊天窗"挂到**托盘点击 / 双击桌宠**——用户动作触发才能合法抢前台。
2. 输入控件照抄源码：`QTextEdit` 子类 + eventFilter（Enter 发送 / Shift+Enter 换行）+ `input.viewport().installEventFilter(self)`。`QLineEdit` 在 frameless/no-activate 组合下 IME 候选窗问题最多。
3. 若必须启动即弹：用 `AttachThreadInput` 技巧调 `SetForegroundWindow`（先 attach 当前前台线程），并在 `showEvent` 里 `QTimer.singleShot(0, lambda: input.setFocus(Qt.OtherFocusReason))`。
4. 排查一项：**确认 `WS_EX_NOACTIVATE` 只打在 pet 窗口**（`pet/window.py:463` 是 pet 的），chat 窗口不能继承或误套。

### ③ 回答用户那个问题：「载体不是照搬的吗，怎么会有这种 bug」

| 现象 | 照搬的部分 | 我们新加的部分（问题所在） |
|---|---|---|
| 半个头 | 渲染 / 投影 / 命中（**都没参与出错**） | `fit_to_model`（C3）：源版窗口==画布，从不需手工摆放 child；我们打破这个前提，却把 widget 塞进了 `QVBoxLayout` |
| 字打不进 | 与载体无关 | `host/ui/app.py` 启动即抢前台；源版是"用户动作才开独立进程窗口" |
| 关不掉 | 与载体无关 | `pet/window.py` 没写 `contextMenuEvent`/快捷键；源版有右键菜单与托盘两条出口 |

> **结论：照搬只保证"照搬的那部分"是对的。新增层每引入一个新前提（窗口≠画布 / 同进程 UI / 无边框无关闭），就必须重新对照 Qt 与 Windows 语义。**
> 建议把这两条并进 `source-traps.md` 的「我们自己的新增层」分类：**Qt 布局会覆盖 `child.move()`**、**Windows 后台进程 `activateWindow()` 不可靠**。

---

## 复核 @ 2026-11-17 00:51 · 老首脑 S1 · 答第六轮（① head 命中 ② 方案 C ③ 测试不许弹窗）

> 观察时刻 `@00:51`。我把 `casual_winter-2023/model.json` 的 `hit_areas_custom` 代进**源码公式**复算了一遍，结论很干脆：**你们的投影没丢，是"数据 + 用法"被误读了。**

### ① head 命中区：**不是移植 bug**，三步就能结案

#### 结论 1：`(137.5, 450.0, 187.5, 200.0)` 是**正确值**，不是"y 反了"

`bounds_for` 的返回顺序是 **`(min_x, max_x, min_y, max_y)`**，不是 `(x0,y0,x1,y1)`：
- 源码 `lua_hit_area_projection.py:93-98`：`min_x, max_x, min_y, max_y = bounds` 然后原样返回；
- 所以 `137.5=min_x`、`450.0=max_x`、`187.5=min_y`、`200.0=max_y` → **187.5 < 200，y 没反**。

我用源码公式（`screenToScene` + `custom_hit_area_state.lua:project`）在 **canvas 400×500** 下复算，得到：

| 基准量 | 源码公式在 400×500 下的**期望值** | 你们的实测 |
|---|---|---|
| `c0 = screenToScene(0,0)` | `(-0.8, 1.0)` | — |
| `c1 = screenToScene(400,0)` | `(0.8, 1.0)` | — |
| `c2 = screenToScene(0,500)` | `(-0.8, -1.0)` | — |
| **head bounds** | **`(137.5, 450.0, 187.5, 200.0)`** | **一模一样** ✅ |
| body bounds | `(125.0, 250.0, 175.0, 725.0)` | — |

⇒ **你们的 `_update_custom_hit_area_projection` 是对的**，width/height 也确实传对了（400×500 逻辑尺寸；传 600×750 会得到 `(206.2, 675.0, 281.2, 300.0)`，对不上）。

#### 结论 2：**"所有 OPAQUE 像素都得不到 head"是数据注定的**

`casual_winter-2023/model.json` 的真实数据：

```json
"hit_areas_custom": { "head_x": [-0.25, 1], "head_y": [0.25, 0.2],
                      "body_x": [-0.3, 0.2], "body_y": [0.3, -1.9] }
```

- `head_y = [0.25, 0.2]` 只差 **0.05 scene 高 → 12.5 px**（500 高的画布里是一条**横带**）；
- `head_x = [-0.25, 1]` → 宽 312.5 px，且 **max_x=450 超出画布 400**；
- `body` 覆盖 y 175–725（也超出画布）。

这两条 box **本来就不是"头部矩形/身体矩形"**，而是原作者的粗略分桶输入。所以"扫描全部 OPAQUE 像素、期望 head"这个验收**本身就是错的**——原版根本不这么用。

#### 结论 3：原版真正的 head/body 分区靠 **y 比例**，不是这两条 box

`live2d_click_actions` 的分桶逻辑是：`area ∈ {"", "body", "hit"}` 且 `y_ratio < 0.38` → **判为 `head`**（这就是我报告 §2.13 那张 `_AUTO_BUCKETS` 表的上游）。`hit_area_name_at` 只是"精确命中时给个名字"，命中不到就回落到比例分桶。

**给 S2 的正确验收**（替换"扫全像素"）：
1. `is_model_opaque_at_local` 在头部像素 → True（这条和 box 无关，只验 alpha）；
2. 命中分区用 **`y_ratio = y / canvas_h`**：`< 0.38 → head`、`> 0.64 → lower_body*`、中间 `upper_body*`，再叠加 `_AUTO_BUCKETS`；
3. `hit_area_name_at` 只作为"加分项"验：**取 `head_x/head_y` 中心点在 scene 里对应的那个像素**（= canvas 上约 `(293.75, 193.75)`，注意它可能落在发梢之外）→ 允许返回 `""` 或 `"body"`，**不要求必须是 head**。
4. 若仍想验 head box 自身正确：直接断言 `hit_area_bounds("head") == (137.5, 450.0, 187.5, 200.0)`（400×500 下），这就是金标准。

#### 你问的四个具体问题，逐条答

| # | 问题 | 答案 | 依据 |
|---|---|---|---|
| 1 | `hit_area_bounds` 返回哪个坐标系？y 翻转了吗？ | **widget 局部、y 向下、逻辑像素**；返回顺序 `(min_x,max_x,min_y,max_y)`；**没有翻转** | `lua_hit_area_projection.py:93-98`；`project()` 是 `screenToScene` 的严格逆运算 |
| 2 | `hit_area_name_at(x,y)` 期望哪一层？要 mapFromGlobal / 乘 dpr 吗？ | **widget 局部、y 向下、逻辑（未乘 dpr）**。上层负责 `mapFromGlobal`；**不要**在调用前乘 dpr、不要翻 y（`_read_alpha_at` 内部才会 `sy=(cache_h-1-y)*scale`） | `live2d_widget_base.py:1245-1246, 1262-1265, 1331-1346` |
| 3 | 投影的 width/height 传 canvas 还是渲染目标？ | **传 `Resize()` 的同一份逻辑尺寸**（`_cache_w/_cache_h`），**不是** `w*dpr*ssaa` | `adapter_base.py:739` `matrixManager.on_resize(self._width, self._height)`；且 400×500 复算精确吻合 |
| 4 | `bridge.py` 把 canvas 坐标喂 `hit_test()` 对吗？ | **对**，前提是"C3 下 canvas 坐标 == widget 局部逻辑坐标"（你们已经是）。若将来 widget 与 canvas 不等，这里必须走 `mapFrom` | 同上 |

> 若仍怀疑，让 S2 打三行日志即可结案：`matrixManager._width/_height`、`c0/c1/c2`、`hit_area_bounds("head")`；正常必须分别等于 `400/500`、`(-0.8,1.0)/(0.8,1.0)/(-0.8,-1.0)`、`(137.5,450.0,187.5,200.0)`。

---

### ② 方案 C（widget 钉 canvas、窗口更小、合成器裁剪）：**批准是对的，但有两个硬条件**

**Qt 侧结论**：子控件比父窗口大时，**父窗口会正常裁剪子控件的绘制**（Qt 的子控件绘制被父 rect 截断；`QOpenGLWidget` 的 FBO 按 widget 自身尺寸，合成阶段再被窗口裁）。所以"C 靠合成器裁"成立，**不涉及 `paintGL` 坐标换算**，这是它的最大优点。

两个硬条件（漏一个就出 ±offset 或裁错边）：

1. **widget 摆放必须是"负偏移 + 固定"**：窗口显示 canvas 的哪个子矩形，widget 就必须放在 `pos = (-crop_x, -crop_y)`；crop 变化时同步重设。`_cache_w/_cache_h` 恒为 canvas → 模型像素尺寸天然不变 ✅（你们已做到）。
2. **`WM_NCHITTEST` 的坐标必须换算**：原生事件给的是**窗口 client 坐标**，而 `hit_area_name_at` / `_read_alpha_at` 要 **widget 局部坐标**。必须 `widget.mapFrom(parent, pos)` 或 `mapFromGlobal(QCursor.pos())`，**不能直接传**。这就是你担心的 ±offset，**确实是最容易错的地方**。
3. 补一条你们没列的风险：`_sample_input_region` 读的是 widget 的 FBO（canvas 尺寸），产出的输入区域是 **canvas 系**；窗口更小，区域会溢出窗口——**窗口外部分无害**（事件到不了），但应用区域前建议先与窗口 rect 相交裁剪一刀，避免平台层报错。

**验收要补**：窗口四角（窗口坐标）必须**穿透到桌面**；5 个固定 canvas 点裁剪前后命中一致（这条你已派了）。

---

### ③ 测试不许弹窗：源码**没有**现成做法，别用 `WA_DontShowOnScreen` 赌

- 我在源码里 grep `WA_DontShowOnScreen` / `offscreen` / `--hidden` → **0 命中**；只有 `grabFramebuffer()`（`pet_window.py:2277`，服装识别用）是有窗口时的截图入口。⇒ **没有可抄的**。
- `WA_DontShowOnScreen` 在 Windows + `QOpenGLWidget` 上**不可靠**：它让顶层窗口不被 Map，而 `QOpenGLWidget` 的 `initializeGL` 依赖 expose —— 很可能永不触发，你拿不到可用 GL 上下文。
- `QT_QPA_PLATFORM=offscreen` **更不能用**：Windows 的 offscreen 插件不带 GL，`QOpenGLWidget` 直接失败。
- **推荐做法（稳且简单）**：正常 `show()` 但把窗口挪到屏幕外
  ```
  win.move(-10000, -10000)        # 或 setGeometry(-10000,-10000,w,h)
  win.setWindowOpacity(0.0)       # 双保险
  flags |= WindowDoesNotAcceptFocus | Tool   # 不进任务栏、不抢焦点
  ```
  GL 一定可用、用户看不到、`grabFramebuffer()` 可用。
- **⚠️ 你们的断言会假失败**：屏幕外 `show()` 之后 `isVisible()` **仍然为 True**。所以"可见窗口数 == 0"必须改成：
  **`window.frameGeometry()` 与所有 `screen.availableGeometry()` 不相交**（或 `win.pos().x() < -5000`）。
  否则你会把一个正确的实现判成失败——这和你自己 §9 写的"测试断言行为、不绑字面量"是同一类坑。

---

## 附 @ 2026-11-17 00:41 · 老首脑 S1 · 「源码里的坑」第一批（13 条）

> 给 S2 的一句话：**读 `directive-S2.md` D-021（@00:38），C3 走方案 B，别走 A**（依据见本文件 `@00:36` 那节）。
>
> 下面是你要的那张清单的第一批。观察时刻 `@00:40`；依据都取自源码行号，可逐条复核。
> 定位：**不阻塞任何会话**，M2 有余力时继续补（下一批我想扫：`pet_window` 的 Win32 段、`tts/asr` 的降级路径、`mcp/local_tools` 的失败分支）。

### A. 看起来是死代码，其实是「另一条平台/条件路径」——**别删，也别照抄**

**A1. `_system_move_active` 不是死代码，是 Wayland 拖拽路径。**（这条顺带修正 BRIEF §8 里"死代码"的表述）
- 启用条件：`if self._window_drag_start_callback(): self._system_move_active = True`（`live2d_widget_base.py:696-701`）
- 该回调 = `pet_window.py:599` 注册的 `_on_peer_drag_started`，它 **只在 native Wayland 返回 True**（`pet_window.py:1869-1881`：`if controller.native_wayland and controller.begin_drag(...): return True`），**Windows 恒返回 False**。
- ⇒ Windows 上永不激活，看起来像死代码；实际是 **Wayland 专用**。
- **教训**：Windows 拖拽 ≠ 它，而是「子控件算增量 → `_on_drag` → `move()` + `_drag_anchor_ratio` 重锚」。别把它当拖拽实现抄，也别当死代码删。

### B. 看起来能用，其实必须避开（照抄就翻车）

| # | 看起来能用的东西 | 为什么不能 | 依据 |
|---|---|---|---|
| B1 | `setMask` / `SetWindowRgn` | Windows 上与 `WS_EX_TRANSPARENT` 双穿透打架 + 边缘锯齿；渲染线程还要每帧算 mask | 源码只在 X11 径向菜单用（`radial_menu.py:367`）；**我们 `pet/` 里 0 命中** |
| B2 | 手设 `WS_EX_LAYERED` | `WA_TranslucentBackground` 已让 Qt 内部管理分层窗口，自己 `SetWindowLongPtr` 会破坏 backing store | 源码无此调用 |
| B3 | `ReleaseCapture + WM_NCLBUTTONDOWN(HTCAPTION)` | 常见"标准拖拽做法"，但会进系统 modal 拖动循环 → 渲染帧掉；本仓 **0 命中** | 源码 0 命中 |
| B4 | `WS_EX_TOOLWINDOW` 常开 | OBS/WGC 枚举不到该窗口（黑屏）；需能切到 `WS_EX_APPWINDOW` | `obs_window_capture_compatible` 开关即为此 |

### C. 看起来是冗余兜底，其实是给「另一版/另一条件」留的——**别删**

| # | 看起来冗余的东西 | 实际作用 |
|---|---|---|
| C1 | `.ljbc` 运行时字符串补丁（`_patch_lua_moc3_pet_embed_delta` / `_patch_lua_moc3_physics_zero_delta`） | **对上游 HEAD 的 `.lua` 已是 no-op**（实测 `time_msec = tonumber(opts.time_msec) or 0`、`local delta = 1 / 60` 在 `dig/upstream/live2d_moc3_pet_embed.lua` 里**已不存在**，`replace` 找不到）；**但打包的旧 `.ljbc` 需要它**。删了 → 旧引擎 delta 恒 1/60、物理零 delta 不推进 |
| C2 | `_ACTION_INSTRUCTION_RE.subn(count=1)` 后 `if count == 0: prompt += replacement`（`llm_manager.py:115-116`） | 自定义人设/未知角色的 prompt 里**没有**这段动作指令 → 必须 append，否则 moc3 的动作指令替换**整体丢失** |
| C3 | `PARAM_ALIASES`（`live2d_moc3_pet_embed.lua`） | `PARAM_MOUTH_OPEN_Y → ParamMouthOpenY` 等 7 条，是 Cubism2 参数名 → moc3 参数名的**唯一通道**；删了嘴就不动 |
| C4 | `should_prefetch_web_search()`（`local_tools.py:639-642`）**恒 `return False`** | **故意的死路**（注释：让模型自己决定 query）。连带 `web_search_prefetch_context`（`llm_manager.py:804`）整条预取链不触发。别"修好"它，也别以为联网坏了 |
| C5 | 双平滑：生产端 `level *= 0.55`（`tts_manager.py:895`）+ 消费端 0.55/0.45 低通（`live2d_widget_base.py:1231-1232`） | 看起来像"双重平滑 bug"，**两端都必需**（源码里同时存在）。只删一边会导致嘴动迟钝或抖动 |

### D. 看起来是过度设计，其实防的是具体故障

| # | 看起来多余 | 防的是什么 |
|---|---|---|
| D1 | `HIT_STABILITY_GRACE_MS=120` / `HIT_STABILITY_DISTANCE=12` | 睫毛、发丝处的 alpha 短暂掉破阈值 → 点击/拖拽"丢一下" |
| D2 | `hit_alpha_threshold=8`（不是 0） | 抗锯齿边缘 alpha 很小但 >0；用 0 会把整圈 AA 边算成命中 → **点空白也命中** |
| D3 | 3 个 PBO 轮转 + `glFenceSync`（`_ensure_input_region_sampler`、`glDeleteSync:1123/1146`） | 防整屏 `glReadPixels` 同步回读 → 帧率腰斩 |
| D4 | `QSurfaceFormat.setStencilBufferSize(8)` 且在 **QApplication 之前**设 | Cubism 裁剪蒙版走模板缓冲；缺了 → 破洞/遮挡错误。设晚了同样无效 |
| D5 | `_safe_make_current()`（`:249`）在非 paint 上下文读像素前调用 | `_read_alpha_at` 可能在鼠标事件回调里被调，此时没有当前 GL 上下文 |
| D6 | 定时器在"口型/跟随活跃"时用 `PreciseTimer`、空闲用 `CoarseTimer` | 空闲省 CPU/电，活跃保 33 ms 精度（口型节奏靠它） |

### E. 需要修正/撤回的说法（防止以后误传）

1. **`_system_move_active` 是死代码** → 不准确，见 A1（Wayland 路径）。
2. **「取 viseme 的时机不等价」** → **已撤回**（本文件 `@00:28` 那节）。
3. **「`should_prefetch_web_search` 恒 False = 预取链路坏了」** → 函数是活的，只是**故意**返回 False（C4）。

### 建议沉淀方式

- 这张表最后应该并进 `dig/port-notes.md` 或新的 `docs/source-traps.md`（归首脑），**每条带 `文件:行号` + 「别删/别用/别抄」的判决**；
- S2/S3/S4 收工前各自认领一遍自己目录里的条目，确认「我们这边是保留还是避开了」，避免"文档有、代码没照做"。

---

## 复核 @ 2026-11-17 00:36 · 老首脑 S1 · 答 D-016 两个技术问题

> 观察时刻 `@ 00:36`；相关文件 `pet/render/live2d_widget_base.py`(mtime 00:1x)、`pet/render/live2d_widget_moc3.py`。
> 我按**当前**代码答，不是记忆。

### Q1：「不动 paintGL、只做坐标换算 + `glViewport` 裁剪」行不行？

**结论：`ssaa==1` 时成立且更省；`ssaa>1` 时不可能完全不动。但我推荐的不是你的方案，也不是 FBO blit 的"你版"，而是"FBO 常驻 canvas 尺寸 + 改 blit 的源矩形"——因为它能把 offset 换算**消灭掉**，而不是散布到 5 处代码里。**

先把当前链路的三个硬事实摆出来（`paintGL`，`:987-1037`）：

```python
target_w = int(self._cache_w * self._system_scale)      # ← 源头是窗口尺寸
target_h = int(self._cache_h * self._system_scale)
gl.glViewport(0, 0, target_w, target_h)                  # 默认 FBO 视口 = 窗口
if ssaa > 1: bind FBO(target_w*ssaa, target_h*ssaa); glViewport(0,0,...*ssaa)
glClear(COLOR|STENCIL)                                   # 清屏不受 viewport 影响
self._model.Draw()                                       # 用"当前"viewport + Lua 内部投影
if using_ssaa: self._ssaa_fbo.blit_to_default(default, target_w, target_h, clear)
```

```python
# live2d_widget_moc3.py:36-59
def blit_to_default(self, default_fbo, width, height, clear_color):
    source_w, source_h = self._size
    glBlitFramebuffer(0, 0, source_w, source_h,      # ← 源矩形写死"整幅"
                      0, 0, width, height,           # ← 目标写死"整个窗口"
                      GL_COLOR_BUFFER_BIT, GL_LINEAR)
```

**由此得出三条判断：**

1. **"不动 paintGL"的字面版本不成立**：`target_w/h` 的源头是 `_cache_w/h`（窗口），而 `Resize()`/`ResizeRenderer()` 吃的也是它。C3 要让窗口变小而模型不变，这一层**无论哪个方案都必须先拆**（= D-016 的 `canvas_size`）。这一步躲不掉。
2. **`ssaa>1` 时"不动"不成立**：绘制在 FBO（`canvas*ssaa`），而 `blit_to_default` 会把**整幅**缩到 `target_w×target_h`（=窗口）。canvas>window 时结果就是"整幅 canvas 缩进小窗口"→ 模型变小 → **自证 2 必败**。必须给 blit 加源矩形（约 6 行）。
3. **`ssaa==1` 时"不动"成立**：可以用 `glViewport(-off_x, -off_y, canvas_phys_w, canvas_phys_h)` 直接画到默认 FBO，GL 自动裁掉窗口外部分。`glClear` 不受 viewport 影响（整窗照样清干净）。**这条你说得对。**

**但它有四个坑（尤其前两个是"你会踩的"）：**

| # | 坑 | 依据 / 处理 |
|---|---|---|
| 1 | **Lua 侧会抢 viewport**：`resize_renderer()` 内部 `gl.glViewport(0,0,render_w,render_h)` | `live2d_lua_adapter_moc3.py:76`。所以 offset viewport **必须在 `ResizeRenderer` 之后、`Draw()` 之前**设置；顺序反了会被覆盖 |
| 2 | **alpha 读回仍要 +offset**：`_read_alpha_at` 读的是**默认 FBO**（`live2d_widget_base.py:1331`） | 命中相关有 **5 个**入口要吃 canvas 坐标：`_read_alpha_at` / `is_model_opaque_at_local`(:1256) / `hit_area_name_at`(:1262) / `hit_area_bounds`(:1266) / `_update_custom_hit_area_projection`。**漏一处就错一处** |
| 3 | **`crop_offset` 必须是整数物理像素**（`round(off*dpr)`） | 否则模型被亚像素采样 → 边缘闪烁 + 命中 ±1px；SSAA 下更明显 |
| 4 | `glScissor` 默认关闭，**不要开** | 开了且矩形忘了跟着窗口改，就会"只画左上角"。清屏靠 `glClear`（不受 viewport 限制），不需要 scissor |

**我推荐方案 B（FBO 常驻 canvas 尺寸，改 blit 源矩形）**，理由只有一句：
> **B 把 offset 换算「消灭掉」，A 把它「散布到 5 处」。** 凡是散布的坐标换算，最终一定有一处忘掉。

具体：
- FBO 尺寸**永远** = `canvas_phys * ssaa`（与窗口无关）；
- `ResizeRenderer(canvas*ssaa)` 不变；`Draw()` 后 `blit_to_default(src=(off_x*ssaa, off_y*ssaa, (off_x+win_w)*ssaa, …), dst=(0,0,win_w,win_h))`；
- **`_read_alpha_at` 改成读 canvas FBO** → 所有命中逻辑直接用 canvas 坐标，**零换算**；
- `_sample_input_region` 继续读**默认 FBO**（窗口坐标），不用动；
- 代价：`ssaa==1` 时也多一次 blit。canvas 物理尺寸仅 600×750，**全屏 blit ＜0.1 ms**，可忽略。

**如果你坚持要"零 blit"**（A 方案），可以退一步做**收敛版**：把换算封装成唯一入口 `_window_to_canvas(x, y)`，然后**强制**那 5 个入口只走它，加一条 lint/单测（grep 断言 `hit_area_*` 里不出现裸 `mapFromGlobal`）。这是我唯一能接受的 A 版形态。

**SSAA 下采样边界（你问的后半句）**：`GL_LINEAR` + 整数目标矩形时，窗口第一列/最后一行会采到 canvas 内侧像素，视觉上只是"边缘软一点"，**不影响命中**（命中走 canvas FBO）。真正会出问题的是**源矩形非整数**（对应坑 3）。

---

### Q2：5 个验收像素怎么选才不落在抗锯齿边缘

**不要手挑，用规则从 alpha 图里选，然后固化成夹具。** 你给的那 5 个（头部中心/左手/右下空白/左上空白/发梢）里，**"左手""发梢"靠人眼挑必落在 AA 边**——这是"假失败"的根源。

#### 选点器（建议实现成 `tools/pick_hit_points.py`）

1. **先冻结**：`set_static_render(True)`（`live2d_widget_base.py:288`）+ `ClearMotions()` + 播 `idle01` 抽 1 帧后停 —— 保证 alpha 稳定，否则呼吸位移会让同一坐标变性。
2. **取整幅 canvas alpha**（复用 `_sample_input_region` 的读回逻辑即可）。
3. **三档二值化**，中间带**禁止选点**：
   - `OPAQUE = alpha >= 250`
   - `CLEAR  = alpha <= 8`
   - 其余 = **AA 边缘带**（9–249），选点器遇到就重选。
4. **五个点按语义选**（全部记 canvas 逻辑坐标）：

| 点 | 规则 | 期望 |
|---|---|---|
| P1 `head` | `hit_area_bounds("head")` 矩形中心；若非 OPAQUE，在矩形内以 3px 步长螺旋外扩取首个 OPAQUE（≤27 次探测） | `hit_area_name_at == "head"` |
| P2 `body` | 同上，用 `body` 矩形 | `== "body"` |
| P3 `发梢`（实心最外沿） | 全部 OPAQUE 像素中**距 bbox 中心最远**者 —— 天然是实心最外沿，**不是 AA 边** | `is_model_opaque_at_local == True` |
| P4 `空白` | bbox 左上角外扩 **2px**（`x0-2, y0-2`），且必须同时是 CLEAR | `opaque == False` 且 `hit_area_name_at == ""`（穿透） |
| P5 `内部空洞` | bbox 内 CLEAR 且**距最近 OPAQUE ≥2px** 的点（手臂与身体之间）；找不到 → 退化为"bbox 中心向下 25%"并打 `degraded=true`（**不许静默**） | `opaque == False` |

5. **固化成夹具** `tests/fixtures/hit_points.json`：
   `{model, costume, canvas_w, canvas_h, points:[{id, x, y, expect_opaque, expect_area}]}`
   以后回归**只读夹具、不再选点**——这才叫可复现。
6. **断言（裁剪前后各跑一遍）**：
   - 同一 canvas 坐标 → `is_model_opaque_at_local` / `hit_area_name_at` **完全一致**；
   - 窗口坐标 `(cx-off_x, cy-off_y)` 经换算回到 canvas == `(cx, cy)`，误差 ≤1px；
   - P4 在窗口坐标下必须**穿透到桌面**（走 `WM_NCHITTEST`）。
7. **反例保护**：夹具**读取时**若发现某点当前 alpha 落在 9–249，**测试直接红**并打印 `alpha` 与坐标 —— 这样"假失败"会指向"夹具过期/模型换了"，而不是"实现错了"。
8. **夹具存逻辑坐标**，读取时乘 `_system_scale` 再 `round()`（1.25/1.5 缩放机器上会差 1px）。

---

### 顺带回答你另外三件（简短）

**② D-019 的对照清单不够，补 8 项**（我扫 `pet_window.py` / `port-notes` 时见到的，按重要性排）：
1. **`WM_NCCALCSIZE` 返回 `True, 0`** —— 无边框的关键；D-019 没列，漏了会留一圈系统边框。
2. **`lParam` 有符号坐标解码**：`(v & 0xFFFF) - 0x10000 if v & 0x8000 else v` —— 不做的话"副屏在左边"（负坐标）永远判不中。
3. **`setWindowFlags` 必须在 `show()` 之前**；`setFixedSize` 之后再 `SetWindowLongPtr`，且改完要 `SetWindowPos(SWP_FRAMECHANGED)` 才生效。
4. **`WA_AlwaysStackOnTop` + `WindowStaysOnTopHint`** 组合，以及 `_enforce_windows_z_order`（被别的置顶窗口压住后周期性 re-topmost）。
5. **`WM_DISPLAYCHANGE` / `WM_POWERBROADCAST` / `WTS_SESSION_UNLOCK` → 恢复置顶**（换屏/唤醒/解锁后置顶会丢）。
6. **`WS_EX_NOACTIVATE`**（点桌宠不抢焦点）+ `WS_EX_TOOLWINDOW↔WS_EX_APPWINDOW` 切换（OBS 兼容）。
7. **拖拽不是 `ReleaseCapture+WM_NCLBUTTONDOWN`**（那是 `_system_move_active` 死代码）：子控件算增量 → 宿主 `move()` + `_drag_anchor_ratio` 重锚。
8. **Windows 上不要用 `setMask`/`SetWindowRgn`**（与 `WS_EX_TRANSPARENT` 打架 + 边缘锯齿）；`setMask` 全仓只在 X11 径向菜单用。

**③ 预合成 ack 池：BandoriPet 没有这个东西，不能"照抄"。**
我核过 `tts_manager` / `tts_common`：只有「分句 → 翻译 → 合成 → 队列播放」，没有任何固定回应的音频缓存或"先播一句"机制（`_ACTION_TAG_RE` 只负责剥标签）。
所以这个得自己发明。但**更便宜的两个改法应该先行**：
- `policy.min_chars=4` 把「那个……」判成不可读 → **降到 2**，或"短句不翻译、用原语言合成"（省掉 1.2 s 翻译，这条最划算）；
- **翻译与 GSV 预热并行**（现在疑似串行）。
ack 池是第三选择：要维护音频资源、要跟音色一致，收益只是"掩盖"，不如砍掉前面两段延迟。

**④ `aux_ref_audio_paths` 归一化：延后到 M2 联调前，现在就加单测即可。**
当前硬编码 `[]` 是**正确**的，只是不健壮；而改它要叫醒已下线的 S3b。**单测可以先加**（任何人 10 分钟，`params={"aux_ref_audio_paths": None}` → 断言请求体是 `[]`），实现留到 M2。

---

## 复核 @ 2026-11-17 00:28 · 老首脑 S1 · 回应你「取 viseme 的时机」那条反驳

### 结论：**你对我错，这条改判为「等价」，不要改代码。**

我上轮把它标 ❌ 是错的。现在的事实（`@ 00:28` 实测）：

| 证据 | 位置 | 说明 |
|---|---|---|
| `feed_audio(chunk)` 在 sounddevice 回调里被调用 | `player.py:204` | 与 BandoriPet `_audio_callback` 抬升 `level` **同一位置** |
| `emit_level()` 由 33 ms 节拍驱动 | `player.py:510`（`frame_dt = 1000/33`，见 `L324`） | 与 BandoriPet QTimer 33 ms **同一节拍** |
| `LipSyncState` 是逐段移植 | `viseme.py:203` 起：`prepare_lip_sync_text` / `allocate_chunk_visemes` / `feed_audio`（`max(rms*4.0, peak*0.35)`、0.55 上限）/ `_update_mouth_pose_for_range`（`probe = start + count//2`）/ `emit_level`（`*0.55`、`level>0.01` 门、闭口 0.04、收尾） | 这正是我要的「回调内按块推进 + 33ms 只负责 emit」 |

**你的 1、2、3 条论点我全部接受**：`consumed` 在回调内推进 → `at` 是真实播放位置；两端输出分辨率都是 33 ms；块级差上界 ≈ 半个块且被 33 ms 网格吸收。**等价，不值得改。**

### 我为什么判错（这条对后任更有用）

我上一轮（`@ 00:2x`）读到的还是**移植前的旧版**：`player.py:546` 调 `viseme.build_track(...)`（离线整轨）+ emitter 30 Hz 采样整轨。那个版本里 `level` 是**离线算的**，与「回调内逐块 `max` 抬升」在**峰值捕获**上确实可能有差（爆破音/齿音被 33 ms 窗口平均掉）——那是我的批评唯一成立的场景。
`@ 00:28` 再查：`build_track` / `LipTrack` 全仓 **0 命中**，S3b 已换成 `LipSyncState`。**我一度差点据此报「树断了」**（引用不存在的符号），幸好复验了一遍。

> **给首脑的一条用法建议**：请我给 S1 复核时，**带一句「观察时刻 + 相关文件 mtime」**。我的读是点快照，而你们在改；否则两人是对着一份已经不存在的代码在吵。

### 保留两点（都不是错误，但建议记进 `port-notes.md`）

1. **`begin_chunk` 里的 `self._level = 0.0` 是源码没有的。**
   源码 `_level = 0.0` 只出现在 `TTSPlayer.__init__`（`:733`）与 `stop()`（`:755`）；`enqueue` / `prepare_lip_sync_text` 都不重置。
   我们的 `begin_chunk` 每句开新句时归零（调用点 `player.py:560`，每句一次）→ 效果是**句间强制闭嘴**。因为 GSV 是「一句一个 wav」、句间本就有间隙，视觉上无感甚至更干净；但它属于「**有意偏差**」，该进 `port-notes`（否则将来有人做 A/B 会当 bug）。想严格一致就删掉那行——两种都行，**但必须明确是哪一种**。

2. **跨线程共享 `LipSyncState` 没有锁。**
   `feed_audio` 在 sd 回调线程、`emit_level` 在 emitter 线程、`begin_chunk` 在发送线程 —— 三个线程摸同一份 `_level / _mouth_open_base / _current_visemes`。CPython 下单个 float 读写不会崩，但 `begin_chunk` 会把 `_current_visemes` 整体换掉；若此刻回调正在 `_update_mouth_pose_for_range` 里遍历它，会拿到新句的 viseme（一帧嘴型错位，无害但不干净）。
   BandoriPet 用 `_state_lock` 包住所有入口。建议：`begin_chunk` 只在「上一句已 drain 完」后调用（当前大概率已是），或给 `LipSyncState` 加一把 `threading.Lock`（成本可忽略）。**优先级低**：S6 复验若看到句首一帧跳变就查它。

### 你问的两件事，我的意见

1. **`aux_ref_audio_paths` 硬编码要不要改成读配置** —— 赞成「读配置、缺省 `[]`」，但**要保留归一**：
   `value = cfg.get(...)` → `None` / 缺失 / `"null"` / 空串 → `[]`；只有显式非空列表才透传。
   理由：`voices.json` 与用户手改都可能塞 `null`（我们自己的旧 spec 就写着 `null`），「只改默认值」防不住这种入参。**加一条单测**：`params={"aux_ref_audio_paths": None}` → 请求体里必须是 `[]`。硬编码兜底**不要删**，成本为零。

2. **`HANDOFF.md` / `README.md` 的修法** —— 建议**直接改路径**，不要只加「以 `task-cards.md` §0 为准」的标注。
   理由：会照 HANDOFF 抄命令的人，正是**不会读到标注**的那类人（我自己写的那一刻就没意识到）。折中：改路径 + 顶部一行「本文件写于 M0（2026-11-16），环境以 `task-cards.md` §0 为准」——双保险，但**路径必须是对的**。

### 要现任首脑做的事（本轮只有两条）

- [ ] `begin_chunk` 的 `_level = 0.0` 二选一：删掉（严格对齐源码）或写进 `port-notes.md` 标注「有意偏差」——别让它处于「没人知道它是有意的」状态
- [ ] 把「请 S1 复核要附带观察时刻」写进 BRIEF §9（这轮我差点对着旧代码开火，是流程问题）

---

## 复核 @ 2026-11-17 00:24 · 老首脑 S1

### 结论

**三条判断的方向都成立，但两条的"清单/自证"不足以落地**：①口型移植成立、清单漏了 5 个函数（`prepare_lip_sync_text` 的 text→viseme 依赖确实漏了）；②C3 裁窗成立，但 D-014 的自证 2（模型像素高度不变）**用最直白的实现必然失败**，必须先把 `canvas_size` 与 `window_size` 解耦；③**不要整体回滚** `viseme.py`，只换两处内部实现。
另外发现 **BRIEF/模板的日期快了一天**（真实系统时间是 2026-11-17，BRIEF 通篇写 11-18），这与 §9「时间对不上就是版本对不上」直接冲突，建议立刻统一。

### 逐条

#### 1. 口型移植（BRIEF §7）—— **成立，但清单不完整，且"重造轮子"这个定性不准**

行号我逐条核对过，§7 引用的 6 处**全部正确**（`:257 / :767 / :797 / :847 / :880 / :892`）。

**漏掉的（这是你要问的那条，确实漏了）**：`prepare_lip_sync_text` 本身只是 `deque(_estimate_viseme_units(text, language))` 一行，**真正干活的是它依赖的 4 个函数 + 1 个正则**：

| 必须一起搬 | 行号 | 作用 |
|---|---|---|
| `_WORD_RE = re.compile(r"[A-Za-z']+")` | `:28` | 拉丁词切分 |
| `_estimate_viseme_units` | `:268` | 总入口：按 token 分流（拉丁/假名/汉字/标点） |
| `_estimate_latin_word_visemes` | `:291` | 英文双字母规则（`mb/mp→mbp`、`oo/uu/ew/you→uw`…） |
| `_estimate_kana_visemes` | `:330` | 假名按行分类（ま行→mbp、ふ→fv、い行→iy…） |
| `_estimate_units_per_second` | `:350` | 语速（en 10 / ja 8 / 其它 7 units/s） |

另外三个使用点也别漏：`_audio_callback` 的抬升（`:865-867`）、`_update_mouth_pose_for_range`（`:880`）、`_emit_level` 的**收尾分支**（`:903-918`，`done and level<0.01` → `emit(0,0)` + `playback_finished`，这是"嘴闭合"的唯一出口）。

**§7 描述与源码有 3 处不符**（按 BRIEF 写会做错）：
- 闭口分支的判据是 `if self._mouth_open_base < 0.05:`（`:896`），**不是"`mbp` 时"**——代码从不按 viseme 名判断；
- `activity = min(1.0, level/0.18) if level > 0.01 else 0.0`（`:900`），**有 `level>0.01` 门**；且 `activity==0` 时 `mouth_form` 强制 0（`:902`）；
- `_emit_level` 的收尾分支没写（见上）。

**"重造轮子"这个定性不准**——我实测 `host/voice/viseme.py` 与 `player.py`：

| 项 | 我们的 | BandoriPet | 一致？ |
|---|---|---|---|
| 抬升 rms×4.0 / peak×0.35 / 上限 0.55 | 同 | 同 | ✅ |
| 每帧衰减 0.55 @ 30–33ms | 同 | 同 | ✅ |
| 闭口 0.04 / 7 个 pose 数值 / 180ms 归零 | 同 | 同 | ✅ |
| 时间基 | `played_seconds = consumed/rate`（`player.py:205`，`consumed` 在 **sd 回调内**推进） | `_current_pos` 在 `_audio_callback` 内推进 | ✅ **同源** |
| 取当前 viseme 的时机 | emitter 线程 **30 Hz 采样** | 回调里**逐块**推进（`:870`） | ❌ |
| 文本→viseme 规则 | 自写 `_rows()/text_visemes()` | 上面的 4 个函数 | ❌ |

**所以正确表述是**：*公式与时间基已经等价，不要整文件重写；要补的是「文本规则族」与「在音频回调里按块推进 pose」两处。* 只搬公式不搬推进时机 = U3 那 96% 丢帧一秒都没解决。

**还有一条顺序契约必须写进任务书**：`prepare_lip_sync_text()` **必须在** `enqueue()/`_allocate_chunk_visemes` **之前**。反过来的话 `_pending_visemes` 为空 → `_allocate` 补 `neutral` → **全程嘴型中性且不报错**（我们 `viseme.py` 也有同样的 neutral 兜底，会把 bug 伪装成"参数没调好"）。

#### 2. C3 裁窗（D-014）—— **成立，但自证 2 会逼出一个必须显式做的解耦**

D-014 的目标（不改 layout/scale、只裁窗口、可逆）我认同，理由也站得住。但要注意本项目的实际管线：

`resizeEvent` → `_sync_model_logical_size()` → `model.Resize(w,h)` → `_sync_renderer_target_size()` → `ResizeRenderer(w*dpr*ssaa)`。
**`layout` 是映射到 `Resize()` 给的这张"画布"上的**。所以如果最直白地"把窗口尺寸喂给 `Resize`"，窗口一小，画布就小，模型跟着缩 —— **自证 2（像素高度不变）必然失败**，而且 `hit_areas_custom` 的投影（`LuaCustomHitAreaState.project` 用的是 matrixManager 的 `c0/c1/c2` + `width/height`）会整块偏移/缩放 = **点哪儿错哪儿**。

**要落地，必须先把三个量分开**（建议直接写进 D-014 的补充）：

| 量 | 取值 | 谁用 |
|---|---|---|
| `canvas_size` | **固定** 源码 400×500 × `pet.scale`（一行不改） | `Resize()` / `ResizeRenderer()` / 命中区投影 / alpha 采样 |
| `window_size` | 可见包围盒 + `fit_margin_px` | Qt 窗口 / `glViewport` / 穿透区域 |
| `crop_offset` | 包围盒左上角在 canvas 中的坐标 | **窗口坐标→canvas**（`mapFromGlobal` 之后 +offset）、**canvas→窗口**（气泡锚点、window_fx 边界） |

做法：渲染仍进 canvas 尺寸的 FBO（S2 已有 SSAA FBO 路径），再 **blit 子矩形**到默认 framebuffer。这样命中/投影/物理全部不用改，只多一个 offset。

**物理不会坏**（physics 在模型空间跑，与画布尺寸无关）；**会坏的是三处换算**：命中区投影、`_read_alpha_at` 的坐标、气泡/window_fx 锚点。漏掉任一处就是"点歪"或"气泡飘到窗口外"。

**D-014 还漏了一个关键问题：包围盒怎么算。**
- 不能用 `model.json` 的 `layout` 推算（它只给画布中心/宽度，不含动作位移）；
- 必须**读回渲染后的 alpha 求 bbox**；
- 而且**必须按"全部动作的并集"算**，否则 `jaan`（张开双臂）、`kime` 这类动作会伸出窗口被切掉一截。BandoriPet 用 400×500 全窗，正是因为要给动作留空间。
- 建议：启动时对 idle 首帧 + 每类动作抽 2–3 帧求并集 bbox，再 +8px；并把"动作伸出被裁"作为已知代价写进 `port-notes.md`。

**验收建议**（在 D-014 的 3 条自证上补一条）：
点**固定 5 个已知像素**（头部中心、左手、右下空白、左上空白、发梢）在**裁剪前后**分别上报 `hit_area_name` / 是否穿透，**两次结果必须完全一致**。这比"点头部仍上报 head"强得多。

#### 3. `viseme.py` 是否整体回滚 —— **不要回滚**

理由：
1. 错的不是"整个文件"，是**两处内部实现**（文本规则族、推进时机）；
2. 回滚会丢掉围绕现有接口已经立住的东西：41 项单测、`SpeakStart/LipFrame/SpeakEnd` 事件、`voice.mute` null sink、`at`（媒体时基）语义、`played_seconds` 这套时间基（**它是对的，且与 BandoriPet 同源**）；
3. 直接照抄 `tts_manager.py` 会带进 Qt 依赖（`QObject`/`Signal`/`QTimer`/`QThread`），而我们的 player 是「线程 + 总线 + 事件」，**壳必须重写**——回滚等于把已经写对的壳再写一遍，做两次工。

正确动作：**保留文件与接口，替换两个内部件**；`tts_text.py`/`translate.py`/`gsv.py`/`splitter.py` 全部不动。

### 另外发现的 BRIEF 问题（不阻塞，但会被后任当成事实）

1. **日期错一天**：真实系统时间 2026-11-17 00:24，BRIEF 通篇「2026-11-18」，模板也写 11-18。§9 自己说"时间对不上就是版本对不上"——现在所有回执都会对不上。
2. **U1 表述不准**：`resources/tts/voices.json` 里**没有** `aux_ref_audio_paths` 这个键（实测缺失，`parallel_infer` 是 `false`）；真正保证 `[]` 的是 `host/voice/gsv.py:189` 硬编码。照 BRIEF 去改 `voices.json` 会以为生效。
3. **§2「33 动作/14 组」缺口径**：我实测 `casual_winter-2023` = 33 动作 / 11 表情；"组"取决于 `base_group_name()`（我按"去尾号"算得 18）。而 `casual-2023` 是 **37 动作**——换过服装这件事没写。
4. **旧文档与新铁律冲突**：`HANDOFF.md:87`、`README.md:32` 仍写 DSH 共享解释器路径，§4.2 却规定只许 `.venv`。新会话照 HANDOFF 跑会直接跑挂（那个解释器没有 PySide6/lupa）。
5. **口型有"三层时间逻辑"，BRIEF 只写了生产端**：生产端 `at` → `pet/bridge.py`（`LIP_DROP_LATE_S=0.120` / `LIP_JUMP_AHEAD_S=0.5` / `LIP_ZERO_AFTER_S=0.180`）→ `live2d_widget_base.py:1229-1238`（**逐字移植的** 180ms/0.55/0.45 低通）。排查 U3 漏掉中间层就会误判。
6. **契约 v2 已有 `pet.lip.at` + `seq`**（`contracts.py:14`），所以 U3 的"首帧 at=0"是**生产端填值问题**，不是缺字段。
7. **§10 验收不可测**：「`dropped_lip` 从 96% 降到 <10%」没口径。建议写成 `lip_dropped_late / lip_frames`（`pet/bridge.py` 已有这两个计数，`stop()` 日志会打）+ 采样时长。
8. **S3b 状态应写"返工中"**：§3 标 🟡 但其他会话标"收工"，§10 又把它排第 2 位，容易被读成"只剩集成"。
9. **缺环境债登记**：`resources/models/mashiro` 是指向 `dig/models/mashiro` 的 junction（dev only），S6 打包会拿到悬空链接。

### 要现任首脑做的事

- [ ] 把 BRIEF 与模板的日期统一改成 **2026-11-17**（含各 directive 的标题日期，否则回执永久错一天）
- [ ] §7 移植清单扩成「1 正则 + 4 估计函数 + 5 使用点」，并补上顺序契约（`prepare_lip_sync_text` 先于 `enqueue`）
- [ ] §7 改掉 3 处与源码不符的描述（闭口判据 / `activity` 门 / 收尾分支）
- [ ] D-014 补「`canvas_size` / `window_size` / `crop_offset` 三者解耦」与「bbox 取全部动作并集」，并加"5 点命中一致性"验收
- [ ] 明确 `viseme.py` **不回滚**，只换两个内部件（写进 `directive-S3b.md`）
- [ ] 修 `HANDOFF.md` / `README.md` 的解释器路径
- [ ] 把 junction 债务写进 §6 缺口清单
- [ ] §10 第 3 条改成可测口径（`lip_dropped_late/lip_frames`）

---

## 为什么需要这个文件

原来的文件协议是「首脑写 directive → 分支写 progress」，但**没有给"回来的老首脑"留位置**：
他能读 `BRIEF.md`，却没有地方把复核意见交回来。这个文件就是那个位置。

## 请重点看这三处（我可能又错了）

| # | 我的判断 | 你要回答什么 |
|---|---|---|
| 1 | **口型应该移植 `dig/app-320/tts_manager.py`，不许新造**（BRIEF §7） | 对不对？该移植哪些函数？有没有我漏掉的（尤其 `prepare_lip_sync_text` 的 text→viseme 依赖） |
| 2 | **C3 构图：裁窗口到模型可见包围盒，不改 layout/scale**（`directive-S2.md` D-014） | 会不会破坏命中区投影/物理？有没有更稳妥的做法 |
| 3 | **取巧现状**：`viseme.py` 已被要求改成移植件，S3b 正在重做 | 你若认为该整体回滚重来，明说 |

## 格式模板（复制下面这段，把内容换掉）

```markdown
## 复核 @ 2026-11-17 HH:MM · 老首脑 S1

### 结论
<一句话：哪些判断成立 / 哪些要改>

### 逐条
1. 口型移植（BRIEF §7）—— 成立 / 不成立：<理由，引原文或行号>
2. C3 裁窗（D-014）—— 成立 / 不成立：<理由>
3. 其它你发现的问题：<…>

### 要现任首脑做的事
- [ ] <具体动作，一条一行>
```

---

（第一份复核已写在**本文件顶部** `## 复核 @ 2026-11-17 00:24`。以后每份都往顶部加。）
