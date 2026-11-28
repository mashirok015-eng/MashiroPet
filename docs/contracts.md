# 总线契约（权威定义）

> **当前版本：`PROTOCOL_VERSION = 3`**（2026-11-20 用户批准新增 `pet.menu`；v2 于 2026-11 冻结）。代码在 `app/shared/contracts.py`；**两者必须一致**。
> 改这里 → 改代码 → `PROTOCOL_VERSION += 1` → 在 `docs/progress-lead.md` 记一笔。
> 传输：`127.0.0.1` 上的 TCP，一行一条 JSON（`\n` 结尾），单行上限 1 MiB。
> 鉴权：连接后第一条必须是 `hello`，带 `token`；不对就回 `pet.error{bad_token}` 并断开。

## 1. 信封

```jsonc
{
  "v": 2,                       // 协议版本，必须相等
  "type": "pet.action",         // 必须在已知类型表里
  "ts": 1790410845.901,         // 秒级时间戳，只用于日志对齐，不参与逻辑
  "payload": { },               // 对象；字段见下
  "id": "a1b2c3d4e5f6",         // 可选，请求/响应配对用
  "trace": "9f3a1c07"           // 可选（v2），8 位 hex；空则不发这个键
}
```

**`trace` 语义**：同一轮对话产生的所有跨进程消息**共用同一个 trace**，回执（如 `pet.motion.finished`）必须原样带回。
用途是「这条动作是哪个 turn 产生的」。`make(..., trace=...)` 构造，`new_trace()` 生成。

> **便利参数（2026-11 追加，S4 申请）**：`pet_action` / `pet_bubble` / `pet_emotion` 三个构造函数接受可选 `trace=`。
> 它只写信封、不改 payload，所以**线上形状与版本号都不变**（仍是 2）。

## 2. 类型总表（21 个）

### 2.1 握手与心跳

| type | 方向 | payload |
|---|---|---|
| `hello` | pet → host | `token`, `peer` |
| `welcome` | host → pet | `session`, `server_time` |
| `ping` | host → pet | `seq` |
| `pong` | pet → host | `seq` |

### 2.2 host → pet（渲染指令）

| type | payload | 说明 |
|---|---|---|
| `pet.model.set` | `character, costume, path, format(moc\|moc3)` | 换模型；`path` 可为目录清单或 `a.zst::costume/model.json` |
| `pet.view` | `scale, quality, opacity, fps, vsync, click_through, show_bubble`（都可选） | 视图参数 |
| `pet.action` | `character, tag, source` | **原始标签**，由 pet 做模糊匹配（模型知识在 pet 侧） |
| `pet.expression` | `character, name, hold_ms` | 直接指定表情（预览/调试） |
| `pet.emotion` | `character, intensity(20-100), motion_tags[], expression_tags[], source_actions[], window_fx` | 情绪包 |
| `pet.lip` | `character, level(0-1), form(-1..1), **at**(秒,可选), **seq**(可选) | **30–60 Hz，只保留最新值**（详见 §2.5） |
| `pet.window_fx` | `kind(hop\|settle\|back\|forward\|shake\|wobble), intensity(0-100)` | 整窗动效 |
| `pet.bubble` | `character, text, ttl_ms(>0), mode(replace\|append)` | 头顶气泡 |
| `pet.preview` | `kind(motion\|expression), tag` | 设置页试演 |
| `pet.state.query` | — | 请求上报（配 `id`） |
| `pet.shutdown` | `reason` | 优雅退出 |

### 2.3 pet → host（状态与事件）

| type | payload | 说明 |
|---|---|---|
| `pet.ready` | `character, model_path, model_format, motion_names[], expression_names[], hit_areas[], **motion_groups{组:[名…]}**` | **关键**：host 用 `motion_groups` 生成动作词表（ADR-004，详见 §2.6） |
| `pet.hit` | `character, area(head\|upper_body_*), x, y, button` | 点击部位 |
| `pet.menu` | `action(open_chat\|open_memory)` | **v3 新增**：右键菜单显式命令（详见 §2.8） |
| `pet.motion.finished` | `character, tag, resolved` | 动作结束回执 |
| `pet.state` | `character, motion, expression, fps, draw_ms` | 观测 |
| `pet.error` | `code, message, fatal` | `fatal=true` 时 host 应降级（如切像素模式） |

### 2.4 高频消息的取舍

`LATEST_ONLY = {pet.lip}`：接收端在队列里**合并**——消费慢时只处理最后一帧，中间的丢掉。
其它类型（`pet.action`、`pet.emotion`、`pet.bubble`…）**一条都不能丢**。

### 2.5 口型时基（v2 新增，S3b 产 / S2 收）

`pet.lip.at` = **这一帧对应本句音频播放的秒数**（同一句内单调递增，从 0 起）。`seq` 是同一句内的帧号，仅用于诊断。

| 场景 | 生产端（S3b） | 消费端（S2） |
|---|---|---|
| 正常 | 每帧必填 `at`（`当前播放位置 / 采样率`） | 按 `at` 排程；**落后超过 120 ms 的帧直接丢弃**，不补播 |
| `at` 缺失 | 不该发生（M0 的自发口型与离线调试除外） | 按「收到即应用」处理 |
| 音频结束 / 静音 | 停止发帧 | **静音 180 ms 后 `level` 归零**（`form` 保持中性） |

> 为什么要有它：没有 `at` 时，口型和声音的相对速度完全由总线抖动与队列合并决定，
> 会出现「嘴比声音早闭」。`LATEST_ONLY` 合并会改变帧的时序密度，所以**不能靠「收到就张」**。

### 2.6 动作组（v2 新增，S2 产 / S4 收）

`pet.ready.motion_groups` = `{组名: [该组内的动作名…]}`，例：

```jsonc
{"smile": ["smile01","smile02","smile03"], "nf": ["nf01","nf02","nf03","nf04","nf05"], "angry": ["angry01"]}
```

**归一化规则（生产端 S2 负责实现并单测）**：

| 模型里的原始名 | 组名 |
|---|---|
| `smile01` / `smile02` | `smile`（剥尾数字） |
| `mtn_smile01_C` / `mtn_smile01_L` / `mtn_smile01_R` | `smile`（剥 `mtn_` 前缀、`_C/_L/_R` 后缀、尾数字） |
| `nf_left` / `nf_right` / `nnf_left` / `nnf_right` | `nf` / `nnf`（方向变体归主组） |

**缺失时**：若生产端没提供 `motion_groups`，消费端（S4）必须退回「从 `motion_names` 剥数字」的兜底逻辑，
**不许报错、不许因此空掉动作表**（M0 的 pet 就不提供它，必须仍能工作）。
`.exp` 结尾的名字是**表情**不是动作组，S4 求交前必须滤掉。

### 2.7 重连与重同步（v2 新增的硬要求）

总线会自动重连，但**连接重建后双方状态是空的**（host 的 `_on_lost` 会清掉该 peer 的 `ready_peers`）。因此：

1. pet 侧：**每次收到 `welcome` 之后，必须无条件重发 `pet.ready`**（不是只在启动时发一次）。
2. host 侧：收到 `pet.ready` 后必须**重放该 peer 的视图参数**（`pet.view` 等），不能假设 pet 还记得。
3. 重连**不重发历史**（不补 `pet.action`），丢失的动作按「本回合已结束」处理。

### 2.8 菜单事件（v3 新增，S2 产 / host 收）

```text
pet.menu { action: "open_chat" | "open_memory" }
```

- **语义**：右键菜单是**显式命令**，不是「模拟两次点击」。pet 侧选中菜单项后发一条 `pet.menu`，host 收到后直接执行对应动作（打开聊天窗 / 打开记忆库窗），**不再依赖 host 的 450ms 双击窗口**。
- **取代的历史债**：`open_chat` 以前用「两次合成 `pet.hit`（`react=False`）」让 host 判双击（D-051/D-056）；v3 起新路径用 `pet.menu`，旧路径保留一个版本做兼容后删除。
- **扩展**：新增命令需改 `PET_MENU_ACTIONS` + 本表 + `PROTOCOL_VERSION += 1`。

## 3. 一次完整交互（时序）

```
pet                          host
  |-- hello(token) ---------->|
  |<------------ welcome -----|
  |-- pet.ready(motion_groups)>|        ← host 用它生成动作词表（缺失则剥数字兜底）
  |<---------- pet.view ------|
  |<---------- pet.bubble ----|
  |<---------- pet.action ----|  tag="smile"   trace=9f3a1c07
  |   （本地模糊匹配 → smile02）
  |-- pet.motion.finished --->|  resolved="smile02", trace 原样带回
  |<---------- pet.lip ×30Hz -|  {level, form, at}   （合并为最新值）
  |<---------- pet.shutdown --|
  |-- （连接关闭）----------->|

  … pet 崩溃后重启 …
  |-- hello(token) ---------->|
  |<------------ welcome -----|
  |-- pet.ready(...) -------->|        ← §2.7：重连也必须重发
  |<---------- pet.view ------|        ← host 重放视图参数
```

## 4. 错误处理约定

| 场景 | 行为 |
|---|---|
| 版本不符 | `ProtocolError`，断开，不尝试兼容 |
| 未知 type | 记日志后**丢弃该条**（不断开，避免一条脏消息带走整个连接） |
| 坏 JSON | 同上 |
| 超长行（>1 MiB） | 断开 |
| payload 不合规（缺必填/枚举错/超范围） | **库层不抛**：`contracts.validate(env)` 返回问题列表，由调用方决定「记日志丢弃」还是「断开」。**生产端错了要修，不许靠接收端兜底** |
| 发送失败 | 该 peer 视为离线，从 `clients` 移除（host 会收到 `on_client_lost`） |
| token 错 | 回 `pet.error{code:"bad_token", fatal:true}` 后断开 |

> `validate()` 的规则表就在 `contracts.py` 的 `REQUIRED` / `ENUMS` / `RANGES` 三个 dict 里；
> `self_check()` 会拿它校验每一条样例——**契约漂移会在 `python -m shared.contracts` 当场暴露**。

## 5. 变更流程

1. 改 `contracts.py`（类型/payload/校验）；
2. 同步改本文件；
3. `PROTOCOL_VERSION += 1`；
4. 跑三条：`python -m shared.contracts`、`python tests/test_contracts_schema.py`、`python tests/m0_smoke.py`；
5. 在 `docs/progress-lead.md` 记「改了什么、为什么、谁受影响」。

### 版本历史

| 版本 | 时间 | 改了什么 | 影响谁 |
|---|---|---|---|
| **3** | 2026-11-20 | ① 新增 `pet.menu`（§2.8）：右键菜单显式命令 `open_chat`/`open_memory`，取代「两次合成 `pet.hit` + 450ms 双击窗口」的隐式约定 ② `PROTOCOL_VERSION 2→3` | S2（生产）、S6/host（消费：聊天窗/记忆窗）；同仓同版本发布，旧/新版本不同会直接断连 |
| **2** | 2026-11 | ① `pet.lip` 加 `at`/`seq`（§2.5）② `pet.ready` 加 `motion_groups`（§2.6）③ 信封加 `trace`（§1）④ 重连重同步写死（§2.7）⑤ 新增 `REQUIRED/ENUMS/RANGES` + `validate()`，`self_check()` 开始校验 payload | S2（`motion_groups` 生产、`lip.at` 消费）、S3b（`lip.at` 生产）、S4（`motion_groups`/`trace` 消费）、S6（重连重放视图） |
| 1 | 2026-11 | M0 骨架：20 种消息 + 信封 + LATEST_ONLY | — |
