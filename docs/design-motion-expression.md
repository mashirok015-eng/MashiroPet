# 动作 × 表情 设计表（v2 · 已由用户确认 2026-11-18 00:1x）

> 依据：用户 2026-11-17 21:16 / 11-18 00:07 口述 + 00:1x 对 10 个问题的答复。
> 模型：`D:\mashiro dsh\dig\models\mashiro\casual_winter-2023\data\`（33 动作 `.mtn` / 11 表情 `.exp.json`，**原包不动**，改副本）
> 机器事实：[model-assets-mashiro.md](model-assets-mashiro.md)

---

## 0. 用户确认的硬约束（已锁定）

- **禁用的动作**：`nf01`、`nf02`、`nf04`、`nf05`、`nf_left01`、`nf_right01`、`nnf01`、`nnf02`、`nnf03`、`nnf04`、`nnf05`、`nnf_left01`、`serious01`、`serious02`（**全部不用**）
  → 可用动作只剩 19 个：`idle01 / smile01 / smile02 / smile03 / nf03 / nnf_right01 / sad01 / sad02 / angry01 / cry01 / surprised01 / thinking01 / kime01 / kandou01 / bye01 / uziuzi01 / uziuzi02 / uziuzi03 / uziuzi04`
- **禁用的表情**：`serious01`（极其严厉）；`default`（不用，仅清表情）；`smile03`（一般不用）
- `sad01` 与 `sad02` 差别不大 → **可随机选用**
- `smile03` 动作**自带表情、不配表情**
- `kime01` **表情**可用，但**低频**：只在"很过分的情况"（例：凌晨两三点还不睡）才用，**不能一上来就用**
- `bye01` **默认配 `smile01`**（开心答应）；另有 `bye01+smile02`（更开心）/ `bye01+sad01`（流泪答应）
- 动作时长：**末帧保持到语音结束**（方案 A 批准，不改契约）
- idle 资产：**改副本**（复制到 `app/resources/models/`），原包不动
- 动作标签词表：待这张表定稿后由首脑整理给 LLM（Q3 后续）

---

## A. 表情表（11）

| 表情 | 表现 | 覆盖关系 | 用法 |
|---|---|---|---|
| **smile01** | 微笑，眼睛稍眯，和正常差异不大 | **几乎盖所有动作**；例外 `kandou01`/`kime01`/`surprised01`；⚠️ `thinking01+smile01` 眼睛过小，不宜 | 轻微笑；**bye01 默认搭配** |
| **smile02** | 闭眼微笑 | **几乎盖所有动作 → 全闭眼笑** | 可配 `bye01`、`uziuzi03`；其余少用 |
| **smile03** | 眼睛正常、眉毛 U 型 | — | **一般不用**（表情层） |
| **idle01** | 低头斜眼（姿态不正） | 被 `angry01/bye01/cry01/kandou01/kime01/sad01/sad02/smile01-03/surprised01/thinking01/uziuzi01-04` 盖 | 常态/担心/累；**改副本**：加 ANGLE_X/Y/Z、EYE_BALL_X/Y 以 0 浮动 |
| **angry01** | 生气 | **盖所有动作** | 生气专用 |
| **cry01** | 梨花带雨（有泪） | 除 `kandou01`（保留眼泪）/`serious01,02`/`smile01-03`/`surprised01` 以外都盖 | 难过/委屈 |
| **default** | — | — | 只当"清表情" |
| **kime01** | 双眉内斜的严肃 | 除 `kandou01` 以外都盖 | **低频特殊**（凌晨不睡等"很过分"场景） |
| **sad01** | 普通伤心、微皱眉 | 除 `angry01`/`kandou01`/`kime01`/`smile01-03`/`surprised01`/`thinking01` 以外都盖 | 难过/失落 |
| **serious01** | 极其严厉 | — | ❌ 全局禁用 |
| **surprised01** | 惊讶 | **盖所有动作** | 惊讶 |

---

## B. 动作表（可用 19 / 禁用 14）

### 可用
| 动作（时长） | 表现 | 自带表情 | 配表情 |
|---|---|---|---|
| `idle01`（7.00s） | 待机；**改副本**：ANGLE_X/Y/Z、EYE_BALL_X/Y 以 0 浮动（正视屏幕） | 是 | 不配 |
| `smile01`（3.93s） | 歪头笑 + 手指放脸边，可爱 | 是 | 不配 |
| `smile02`（4.67s） | 闭眼笑 + 双手背后，可爱 | 是 | 不配 |
| `smile03`（4.70s） | "真拿你没办法"的笑，可表宠溺 | 是 | 不配 |
| `nf03`（3.67s） | 思考动作 / 少女清纯举动 | — | **最好配 smile01** |
| `nnf_right01`（3.67s） | 与 nf03 基本一致（同类） | — | 同 nf03 |
| `sad01` / `sad02`（3.67s） | 普通伤心（**差别不大，随机**） | 是 | 不配 |
| `angry01`（3.57s） | 生气（自带动作+表情） | 是 | 不配；**先清旧表情** |
| `cry01`（4.33s） | 伤心流泪，身体/头偏一边 | 是 | 不配 |
| `surprised01`（3.13s） | 惊讶 | 是 | 不配 |
| `thinking01`（5.13s） | 思考，面带微笑 | 是 | 不配（或 `nf_right01+smile01` 已废弃→用 nf03+smile01） |
| `kime01`（4.10s） | 稍严肃但可爱；**低频**（凌晨打游戏被抓包） | 是 | 不配 |
| `kandou01`（3.83s） | 抱胸、微笑睁大眼、惊喜 | 是 | 不配 |
| `bye01`（3.67s） | 点头致意、身体略上下、嘴角带笑 | 是 | **默认 smile01**；可 smile02（更开心）/sad01（流泪答应） |
| `uziuzi01`（4.17s） | 双手胸前左顾右盼、脸不安 | 是 | 不配 |
| `uziuzi02`（4.17s） | 双手胸前、眼睛一闪一闪不敢看你 | 是 | **不配**（§G 修订：不叠表情） |
| `uziuzi03`（4.17s） | 不好意思左顾右盼（害羞扭捏） | 是 | **不配**（§G 修订：不叠表情） |
| `uziuzi04`（4.87s） | 垂头丧气 | 是 | 不配 |

### 禁用（14）
`nf01`（原"摇头否认"）、`nf02`、`nf04`（原"点头"）、`nf05`、`nf_left01`、`nf_right01`、`nnf01`、`nnf02`、`nnf03`、`nnf04`、`nnf05`、`nnf_left01`、`serious01`、`serious02`

---

## C. 允许的组合（有意搭配）
- `bye01 + smile01`（**默认**，"开心答应"）
- `bye01 + smile02`（更开心）、`bye01 + sad01`（流泪答应）
- `nf03 / nnf_right01 + smile01`（思考/清纯）
- ~~`uziuzi02 + sad01/cry01`~~、~~`uziuzi03 + smile02`~~ → **§G 用户 2026-11-23 修订：uziuzi 组一律不配表情（删除）**
- 其余动作**默认不叠表情**（自带）

## D. 情绪 → 动作 / 表情（v2）

| 情绪 | 动作候选 | 表情候选 | 备注 |
|---|---|---|---|
| happy | smile01 / smile02 / bye01(+smile01) | smile01 / smile02 | |
| excited | smile02 / smile03 / kandou01 / surprised01 | smile02 | |
| soft | smile01 / nf03(+smile01) / kandou01 | smile01 | |
| shy | uziuzi03 / smile02 | smile02 / smile01 | §G 修订：去掉 uziuzi01 与 idle01 |
| angry | angry01 | 无（动作自带） | 先清旧表情 |
| annoyed | angry01 / uziuzi01 | angry01 | kime01 仅特殊场景（后续情景感知） |
| sad | sad01 / sad02（随机）/ uziuzi04 | 无（动作自带） | |
| hurt | cry01 / uziuzi02（不配表情，§G） | cry01 | |
| concerned | uziuzi01 / thinking01 | idle01 | |
| thoughtful | thinking01（无表情）/ nf03+smile01 / nnf_right01+smile01 | idle01 / smile01 | |
| surprised | surprised01 | surprised01（可省） | |
| tired | uziuzi04 / idle01 | idle01 | |
| calm | idle01 | smile01 | 常态 |

**特殊场景（待情景感知接入后再启用）**：凌晨 2–3 点 + 检测到在打游戏 → `kime01`（动作+表情都可用），低频、不主动使用。

---

## E. 技术规则（已确认）

1. **动作末帧保持（方案 A）**：动作正常播完后保持最后一帧，直到收到下一条 `pet.action`；host 在 `SpeakEnd` 后发 `pet.action(tag="idle01", source="system")` 回 idle。契约不改（`source` 无枚举限制）。
2. **同步**：动作 + 表情 + 气泡 + 语音在 **`SpeakStart`** 同一刻开始；聊天窗文字保持提前流式。流式期间不发气泡。
3. **表情清理/持久**：动作前先清表情；动作自带的就不叠；只有 C 的组合才叠；新表情保持到下一条新表情。
4. **idle 资产副本**：复制到 `app/resources/models/mashiro-casual_winter-2023/`，改副本的 `idle01.exp.json`（加 ANGLE_X/Y/Z、EYE_BALL_X/Y 浮动）与 `idle01.mtn`（同参数以 0 浮动）；原包不动；配置由首脑切到副本。
5. **动作选择**：给 LLM 的动作词表只含**可用 19 个**（禁用词剔除），每个标签附"表现/适用意图/可否配表情"；表情按情绪推断；kime01 特殊场景不主动给词表（或词表标注"极低频"）。

---

## F. 遗留待办
1. `kime01` 低频触发条件：等情景感知（senses）接入后实现"凌晨+游戏"判定；当前先不进常规词表。
2. 动作词表（Q3）：首脑按本表 v2 生成 `resources/characters/` 或 prompt 词表，下一轮交付。
3. 验证：改完副本 + 末帧保持 + 同步落地后，用户重启一次统一验收。

---

## G. 用户 2026-11-23 修订（覆盖 §B / §C / §D 相关行）

> **来源**：用户 2026-11-23 10:37 口述修订（以用户口径为准，覆盖旧表）。
> **实现**：`host/brain/emotion.py`（`MOTION_EXPRESSION_PAIRS` / `MOTION_OVERRIDE` / `EXPRESSION_OVERRIDE`）。

### G.1 A 组：动作标签路径（模型给 `[tag]`）——uziuzi 组一律不配表情

用户语义：`[uziuzi]` 由 pet 随机 uziuzi01–04 —— **uziuzi01/02 = 不安、uziuzi03 = 害羞、
uziuzi04 = 伤心，都不需要额外叠表情**（依赖动作自带表情）。

| 旧 | 新 |
|---|---|
| `MOTION_EXPRESSION_PAIRS["uziuzi02"] = ("sad01","cry01")` | **删除**（uziuzi02 不配任何表情） |
| `MOTION_EXPRESSION_PAIRS["uziuzi03"] = ("smile02",)` | **删除**（uziuzi03 不配任何表情） |

- `_pair_for_action(["uziuzi"])` → `[]`（组标签 alias `uziuzi → uziuzi03` 在 pair 删除后自然落空）；
- 其余有意搭配**保持**：`bye01 → smile01`、`nf03 → smile01`、`nnf_right01 → smile01`；
- 动作自带表情的不叠（D-043 不变）。

### G.2 B 组：情绪路径（模型没给标签、文本有情绪）——`shy` 去掉两项

| 表 | 旧 | 新 |
|---|---|---|
| `MOTION_OVERRIDE["shy"]` | `("uziuzi03","uziuzi01","smile02","")` | **`("uziuzi03","smile02","")`**（去掉 `uziuzi01`） |
| `EXPRESSION_OVERRIDE["shy"]` | `("smile02","idle01","smile01")` | **`("smile02","smile01")`**（去掉 `idle01`） |

其余情绪表**不动**；mood/窗口/语速等参数不变。

### G.3 覆盖后的行为（验收口径）

1. `[uziuzi]` 标签 → `expression_tags == []`（不叠表情）；uziuzi01–04 具体名同理；
2. `behavior_for("shy")` 表情候选 = `smile02 / smile01`（不再有 idle01）；`MOTION_OVERRIDE["shy"]` 不再含 uziuzi01；
3. `bye/nf03/nnf_right01` 的搭配保持；
4. 回归：`tests/test_brain_s4.py::test_emotion_motion_rotation_and_pairs`（改为断言 uziuzi02/03 不叠）
   + 新增 `test_action_expression_pairs_user_20261123_revision`；`selfcheck_s4` 15/15、
   `tests/test_action_tags_s4.py` 21、`tests/test_memory_throttle_s4.py` 10 全绿。
