# 交接文档（给下一任「控制分支」首脑）

> 写于 M0 骨架完成时。上一任首脑（S1）已经把架构定稿、把可复用素材归位、把总线骨架跑通。
> **你的第一件事不是写代码，是读完本文 + 跑通 §5 的三条命令**，然后才开始派活。

---

## 1. 项目是什么

Windows 桌面 Live2D 电子伴侣：透明置顶的直播少女（v1 固定仓田真白），文本/语音对话（LLM 流式 → TTS → 动作/表情/口型），常听语音输入，桌面感知与主动开口，最终开源（二创、不商用）。

**一句话技术形态**：Python 3.12 + PySide6（UI）+ **移植 BandoriPet 的载体层**（LuaJIT 的 Live2D 引擎 + lupa + QOpenGLWidget）+ GPT-SoVITS（TTS）+ faster-whisper（ASR）+ 本地总线（host/pet 双进程）。

## 2. 现在到哪了

| 里程碑 | 状态 |
|---|---|
| **M0 骨架** | ✅ **已完成**（契约 + 总线 + 双进程握手 + 冒烟测试全绿） |
| M1 静态载体（S2） | ⬜ 未开始（可立刻开始） |
| M2 出声（S3a/S3b） | ⬜ 未开始（素材已齐） |
| M3 对话闭环（S4） | ⬜ 未开始（人设已就位） |
| M4 感知/主动（S5） | ⬜ 未开始 |
| M5 日用（S6） | ⬜ 未开始 |
| M6 双端（S8） | ⬜ 未开始（协议已实证） |
| M7 语音卫生（S7） | ⬜ 等真实样本 |

已交付的代码（都在 `app/`）：

```
app/
  shared/contracts.py   # 20 种消息、信封、校验、self_check()         ← 唯一接口来源
  shared/bus.py         # BusServer / BusClient（token、重连、LIP 合并）
  shared/config.py      # ConfigManager（默认值/原子写/文件锁/三方合并）
  shared/paths.py       # 目录与 .zst::member 解析；parse_model_manifest()
  host/main.py          # 起总线、等 pet、握手、心跳、--spawn-pet/--demo/--seconds
  pet/main.py           # 连总线、报 pet.ready（真实读 model.json）、收指令、回执
  tests/test_contracts_schema.py
  tests/test_bus_roundtrip.py
  tests/m0_smoke.py     # 真起两个进程的端到端验收
```

## 3. 已经拍死的事（不要重新讨论，除非有强理由）

| # | 决策 | 理由 / 依据 |
|---|---|---|
| 1 | **载体 = 移植 BandoriPet**，不自研引擎 | 它已解决格式解析/穿透/动作编排；项目开源二创，GPL 无碍（只需 `NOTICE.md`） |
| 2 | 双进程 host/pet | 120 fps 渲染与 LLM/TTS/DB 隔离 |
| 3 | 动作/表情用**文本标签** `[tag]`，不用 tool call | 兼容不支持 tools 的模型 + 延迟低 |
| 4 | 动作词表**双源动态生成**（`pet.ready` × `prompt.json`） | 修掉原版 62 条手写表的维护地狱 |
| 5 | 人设 = **pet 原生** `characters\<中文名>\{A_*.md, soul.md}` | 用户明确要求保住 pet 结构；`compiled.md` 是另一套实现，**不要塞进 system** |
| 6 | 浅仓月 = **用户身份**，走配置三处（`user_name` / `llm_custom_system_prompt` / `pov_mode+pov_custom_prompt`） | pet 原生机制，代码零改动 |
| 7 | 称呼：日常「浅仓同学」，亲密「月」，**少用裸「你」** | 用户指定；「月」不常用 |
| 8 | 人设里**不要**写「容易慌/紧张/结巴/叫完自己先慌」 | 用户判断这是 TTS 结巴的来源之一 |
| 9 | TTS = **GPT-SoVITS api_v2（9880）**，非流式短句 + 分句队列 | 契约、权重、8 条参考音频都在 `resources/tts/` |
| 10 | ASR = **自建本地**（KWS + VAD + faster-whisper） | 用户没接触过 ASR，没有现成服务 |
| 11 | 感知只做**前台窗口/进程/空闲**，不截图 | 用户选择；成本/隐私 |
| 12 | 主动性：分时段 + 冷却 + 静默时段（默认 00:30–08:00、日上限 8） | 用户选择 |
| 13 | 模型：**v1 只用自带 mashiro**（58 套已就位） | 用户明确「这个足够了」 |
| 14 | 手机端**不写代码**，host 实现现成 APK 期望的 companion 协议 | APK 实证（§7.3） |
| 15 | M0 总线用 **stdlib asyncio + 换行 JSON**（非 WebSocket） | 零依赖先跑通；`Transport` 边界留着，M1 可切 WS（ADR-011） |
| 16 | M0 **不引入 PySide6** | 骨架能独立跑；Qt 事件循环由 S2/S6 在 M1 接入（ADR-012） |
| 17 | S3 已拆成 **S3a 听 / S3b 说** | 两边都大，并行更快 |

## 4. 你会反复用到的路径

| 内容 | 路径 |
|---|---|
| 架构基线 | `app\docs\ARCHITECTURE.md`（18 节，含 §10 人设、§18 手机协议） |
| 任务与验收 | `app\docs\TASKS.md`（S1–S8，含阻塞项） |
| 总线契约 | `app\docs\contracts.md` |
| 人设说明 | `app\resources\characters\persona-notes.md`（含「哪段是从用户文件搬的、哪些剔除」） |
| BandoriPet v3.2.0 源码 | `dig\app-320\`（**移植基线**，GPL；`characters\` 已复制到 `resources\`） |
| Lua 引擎源码 | `dig\upstream\`（LGPL，126 个 .lua） |
| 出厂 .pyc / 反汇编工具 | `dig\pyc\`、`dig\mine.py`（`tree/str/dis/lines`） |
| 6 份专项笔记 | `dig\notes\{assets,llm-core,voice,window,emotion-proactive,arch}.md` |
| 技术挖掘总报告 | `BandoriPet-技术挖掘报告.md`（13 章，含所有可照抄参数） |
| 真白模型（解包） | `app\resources\models\mashiro\`（junction → `dig\models\mashiro`，58 套） |
| 人设（62 角色） | `app\resources\characters\` |
| TTS | `app\resources\tts\{voices.json, spec\gsv-api.md, tools\probe-gsv.py}` + `audio_reference\`（8 条 mp3） |
| 用户给的 AstrBot 人设（**仅参考**） | `app\docs\inputs\persona-astrbot\` |
| 手机 APK | `C:\Users\zhang\Downloads\Bandori Pet.apk.1`（`com.bandori.pet`） |

## 5. 你接手第一件事：跑这三条

```powershell
cd "D:\mashiro dsh\app"
# ⚠️ 2026-11-17 更正：**不要用 DSH 共享解释器**（它没有 PySide6/lupa，照下面这行跑会直接挂）。
#    现行铁律见 task-cards.md §0：一切命令只用项目 venv 的 python。
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"

& $py -m shared.contracts                 # 期望：PROTOCOL_VERSION = 2 / types: 20 / self_check: OK
& $py tests/m0_smoke.py                   # 期望：6 项 PASS + "M0 smoke: ALL PASS"
& $py -m host.main --spawn-pet --demo --seconds 12   # 手动看一眼握手（Ctrl+C 退出）
```

> `m0_smoke.py` 里两个进程的 exit code 是 1，因为测试用 `terminate()` 收尾 —— 不是失败。

## 6. 接下来怎么派活（顺序与依赖）

```
S2 载体（移植）──┐
S3a 听（KWS/VAD/whisper）──┤
S3b 说（GSV/分句/口型）──┼──> S4 大脑（对话闭环）──> S5 感知/主动 ──> S6 日用
                          │                              └──> S8 双端（M6）
                          └──> S7 语音卫生（等真实样本，M7）
```

* **S2 / S3a / S3b 可以立刻并行开工**，互不阻塞（只在 `LipFrame` 与 `pet.ready` 上有契约耦合）。
* S3b 的 `LipFrame` 生产端和 S2 的消费端**必须同时读 `contracts.md` §2.2**，别各写一份。
* S4 等 S3b 的 `TtsBackend` 接口定下来再开工，否则会返工。

## 7. 三个最容易踩的坑（上一任已经踩过）

### 7.1 别把人设换成 `compiled.md`
用户给的那份是 **QQ bot 的运行时人设**（2337 tok 整块、S0–S5、7 个动态块、80 字硬截断）。
它会把 pet 的 `A_*.md + soul.md` 结构顶掉，且带进 pet 没有的约束。**只用它当参考语料/评测样本。**

**正确用法（一句话版）**：

```python
PersonaLoader().load_for("mashiro")      # → display "仓田真白" → files ('A_仓田真白.md','soul.md')
```
`load_for()` 会经 `resources/outfit.json` 把 `mashiro` 解析成中文目录名；
**直接 `load("mashiro")` 会报「找不到人设目录」**——目录名是中文 display 名，这就是最容易踩的一脚。
实测：9,883 字符 / 指纹 `51996be7` / 已含「与浅仓月」追加节。

### 7.2 别把「慌张/结巴」写回人设
用户明确判断：人设里「容易慌、紧张」「叫完自己先慌」这类描写**可能就是语音一直结巴的来源**。
真白那节已经剔除，S7 也不要加回去。

### 7.3 手机端：协议是现成的，别自己发明
APK 里实证的协议 = BandoriPet 的 `companion_server`：
`_bandoripet._tcp`（mDNS）、`/v1/ws`、`pinSha256`（TLS 钉扎，EC P-256）、`X-Bandori-Device`（重连）、
`BPAT + uint32 长度 + PCM s16le`（音频帧）、方法 `state.get / history.list / chat.send / tts.replay …`。
**移植 `dig\app-320\companion_server.py` + `companion_security.py` 即可**，不要重写。

## 8. 还要用户拍板的事（问一次即可）

1. **模型资源库**：v1 用自带 mashiro，其它角色/服装等后续再给。
2. **唤醒词**：默认「小真白 / 真白」，要不要加别的。
3. **静默时段 / 主动频率**：默认 00:30–08:00、日上限 8。
4. **深夜提醒的语气样例**：给 1–2 句「你希望她怎么说」，S5 直接照这个调。

## 9. 上下文管理建议（给新首脑）

* **别把 `BandoriPet-技术挖掘报告.md` 整篇读进来**（1600 行）。按需读：载体看 §2，动作用 §3，TTS 看 §6，IPC 看 §9。
* `dig\notes\*.md` 是 570 KB 的细节池，**只在具体问题时 grep**，不要整篇读。
* 每个分支会话收工时要求它写 `docs/progress-<会话>.md`（做了什么/接口变了什么/卡在哪/下一步），你只读这些文件来掌握全局。
* 你自己维护一份 `docs/progress-S1.md`（或改名为 `progress-lead.md`）记录派活与决策。

## 10. 一句话给下一任

**地基已经浇好、接口已经定死、素材已经归位；你要做的是「按 TASKS.md 派活 + 收 progress + 守契约」，而不是重新设计。**
