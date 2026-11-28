已读 directive-S6.md @ 2026-11-17 01:10，执行 **D-006（Windows 前台锁修复：字打不进）** + D-005 收尾；D-004 小修已落实
（上一轮回执：已读 directive-S6.md @ 2026-11-17 00:41，执行 D-005（UI 第一批 task-5））
（更早回执：已读 directive-S6.md @ 2026-11-17 00:09，执行 D-001 / D-002）
> **首脑代改（@ 2026-11-17 00:29）**：本文件原有 6 处日期写成 `2026-11-18`，是抄我 `BRIEF.md` 的笔误（真实系统时间 **11-17**）。
> 我已机械替换为 11-17；除此之外**一个字未改**（S6 的内容归 S6）。原时间 `00:25` 保留，指复验发生时点。
（另执行首脑会话内整改：① 自证一律 `--port 0` ② `integrate.py` 优雅处理 EADDRINUSE ③ 按 PID 清理自己的残留进程；三条均已落地，见下文）
（2026-11-17 00:25 按 §5.1 复验真机语音：**`dropped_lip=0 / 877 帧 = 0.00%`**（修复前 96.7%），原样日志见 §3.2(e)）

# progress — S6 集成（`app/host/`）

> 会话：S6（T3 集成型）｜契约基线：**v2 未动**｜定位：只接线，不写算法、不改上游。
> 本文件按 `BOARD.md` 五段式；「自证输出」贴原样日志。完整日志与临时探针在 `app/.s6-tmp/`（临时目录，未进产品路径）。

---

## 1. 做了什么

| # | 事项 | 状态 |
|---|---|---|
| 1 | **`host/integrate.py` 新建**（装配层，本任务核心）：bus / pet 子进程 / brain / TTS / ASR 全部接线 | ✅ |
| 2 | **`host/main.py` 重写**（薄入口）：参数解析 + 日志 + `asyncio.run(Integration.run())`；保留 M0 兼容（`--demo --seconds`、`READY` 行） | ✅ |
| 3 | **MVP-1 pet 接线**：`--spawn-pet` 拉子进程（stdout/stderr 继承便于联调）→ 收 `pet.ready` → `brain.set_pet_ready()`（`motion_groups` 原样消费）→ 按契约 §2.7 重放 `pet.view`（重连也重放） | ✅ |
| 4 | **MVP-2 文字回合**：stdin/语音输入 → `UserTurn(trace=本轮唯一 trace)` → `brain.handle_turn()` 流式 → 增量 `pet.bubble(mode=append)` + 终稿 `pet.bubble(mode=replace)`；`pet.action`；`pet.emotion` **非 None 才发**（D-007 无信号不发）；全部同 trace；控制台回显干净增量 | ✅ |
| 5 | **MVP-3 语音（说）**：终稿 → `split_sentences` → `create_tts_backend(cfg)` + `await prepare()` → 逐句 `await speak(SpeakRequest)`；TTS 事件线程 → `asyncio.Queue` → `lip_envelope()` → `pet.lip`（30Hz）+ at/level 区间日志；播放前后 `await listen.set_paused(True/False)` | ✅ |
| 6 | **MVP-4 打断**：新输入 / Ctrl+C / 自证定时器 → 同一个 `_interrupt_active()`：`brain.interrupt()` + `tts.abort()` → **不 cancel 回合**（保住 `SpeakEnd(interrupted=True)`），300ms 内无新 pet.lip | ✅ |
| 7 | **降级三态**（硬要求）：GSV/TTS 未起 → 只出文字（不崩不阻塞）；pet 没上来/掉线 → 出站丢弃计数、对话照常；S3a 启动失败 → 只降级「听」 | ✅ |
| 8 | **`--chat`**（stdin 线程 + 输入队列，输入新消息会打断当前回合）、**`--once "文本"`**（跑一轮退出，自证用）、**`--voice`**（接 S3a 常听，**只有 FinalTranscript 触发对话**）、`--no-tts` / `--interrupt-after`（自证）/ `--pet-timeout` / `--db` | ✅ |
| 9 | **整改 ②：EADDRINUSE 自动回退随机端口 + 友好报错**（不抛裸 traceback，退出码非 0） | ✅ |
| 10 | 上游缺陷上报 3 条（见 §4 表格）：真机 spec 字段坑 / `translate.py` 推理吃光 max_tokens / 口型级联丢弃（S3b 首帧 + S2 重锚死锁）；另 `shared/bus.py` LATEST_ONLY 饿死已由首脑修复 | ✅ 已报+已派修 |
| 11 | 回归：`m0_smoke` ALL PASS、`python -m shared.contracts` OK、`test_bus_roundtrip` / `test_loopbridge` ALL PASS | ✅ |

**边界自查**：只写了 `host/main.py`、`host/integrate.py`、`docs/progress-S6.md` 三个文件（外加 `.s6-tmp/` 临时探针/日志）；
没改 `shared/**`、`host/brain/**`、`host/voice/**`、`host/ui/**`、`pet/**`、`resources/**`、`config.json`；
没 `pip install`；所有命令用 `D:\mashiro dsh\.venv\Scripts\python.exe`；未派子 agent。

---

## 2. 接口变了什么

**契约：零改动。** `PROTOCOL_VERSION` 仍 2；`shared/**` 我一个字节没动（`shared/bus.py` 的修复是首脑做的）；
没有新增/修改任何 dataclass —— 进程内事件全部用 `shared/events.py` 的权威类型（`LipFrame` / `SpeakRequest` /
`SpeakStart` / `SpeakEnd` / `FinalTranscript` / …），跨进程全部用 `shared/contracts.py` 的 helper。

**新增的宿主内部接口（都在我写边界内）：**

```python
# host/integrate.py（新）
class Integration:
    def __init__(self, cfg: ConfigManager, *, character, costume, models_dir, port, token,
                 spawn_pet, demo, chat, voice, once, seconds, interrupt_after,
                 pet_timeout, no_tts, db_path) -> None: ...
    async def run(self) -> int          # 返回进程退出码；内部完成 启动→对话→优雅关停

# host/main.py（重写；M0 参数全部保留）
python -m host.main [--port N] [--token T] [--spawn-pet] [--demo]
                    [--character] [--costume] [--models-dir] [--pet-timeout S]
                    [--chat] [--once TEXT] [--voice] [--no-tts]
                    [--interrupt-after SEC] [--db PATH]
                    [--seconds S] [--log-level]
```

**行为语义（给 S5/S7/UI 的接入点）：**

| 语义 | 落地 |
|---|---|
| 一轮一个 `trace` | `_run_turn` 里 `contracts.new_trace()`；`pet.action` / `pet.bubble` / `pet.emotion` 全部 `trace=`；`pet.motion.finished` 回执原样带回，日志可对 |
| 气泡 | 流式 `mode=append`，收尾 `mode=replace` 终稿（S2 真气泡会整条替换，不会出现「清理后对不上」） |
| 情绪 | `brain.emotion_envelope(done["emotion"], trace=…)`，返回值 `None` 就**不发**（D-007）；`tts_rate` 只给 `SpeakRequest.speed`，不进 payload |
| 语音 | 逐句串行 `await speak()`（S3b 语义：一句播完才返回）；同一句 `at` 从 0 起 30Hz；打断后不再发帧 |
| 防自听 | 整轮语音前后 `await listen.set_paused(True/False)`（`--voice` 且 S3a 启动成功时） |
| 端口 | `--port 0` 随机；显式端口被占 → **自动回退随机端口重试一次**并 WARNING；再失败 → ERROR（含 netstat 提示）+ 退出码 1 |
| 单独运行 | 不带 `--chat/--once/--voice` 时是 **M0 兼容总线模式**：只起 bus + 喂 pet（`--demo` 冒烟），不建 brain/TTS |

---

## 3. 自证输出

> 运行解释器全部为 `D:\mashiro dsh\.venv\Scripts\python.exe`（`.venv` 3.12.14）。
> 完整日志：`.s6-tmp/s6_accept1_attempt1.log`、`.s6-tmp/s6_voice_final2.log`、`.s6-tmp/s6_interrupt2.log`、
> `.s6-tmp/m0_smoke_final.log`、`.s6-tmp/s6_voice_debug.log`、`.s6-tmp/probe_*.log`（探针输出见正文）。

### 3.1 验收 1：文字链端到端（pet 真窗口 + 真 QWidget 气泡）

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --once "今天好累" --port 0
READY tcp://127.0.0.1:55152
[pet ] pet.ready sent (welcome) motions=33 groups=14 expressions=11
[host] host.integrate pet.ready mashiro format=moc motions=33 expressions=11 groups=14 hit=['body', 'head']
[host] host.integrate [brain] 动作词表已按 pet.ready 同步（motion_groups 原样消费）
[pet ] pet.bridge   view applied: ViewParams(scale=1.0, …, fps=60, click_through=True, …)
[host] host.integrate [voice] TTS 未就绪 → **降级为只出文字**（对话不受影响；不崩、不阻塞）：
[host] host.integrate [voice]   - 服务未起：http://127.0.0.1:9880 连不上（ConnectTimeout）
[host] host.integrate [turn #1] 开始 source=text trace=f3abc8a8 user='今天好累'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='那个'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='……'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='浅'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='仓'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='同学'
…（中间逐 token append 若干行，完整见日志）…
[host] host.integrate [turn #1] 动作 → pet.action tag='thinking' trace=f3abc8a8
[host] host.integrate [turn #1] 收尾 outcome=ok trace=f3abc8a8 首字=810ms 总=1138ms in=7957 hit=7552 out=…
[host] host.integrate [turn #1] 气泡终稿 → pet.bubble(replace) 55 字 trace=f3abc8a8：'那个……浅仓同学，已经过了零点了。你一直说累，却还是不肯去休息……'
[host] host.integrate [turn #1] 情绪 → pet.emotion intensity=66 motions=['thinking', 'nf', 'nnf', …] expression… fx=… trace=f3abc8a8
[host] host.integrate [voice] TTS 未就绪（服务未起：http://127.0.0.1:9880 连不上（ConnectTimeout））→ **本轮只出文字**（降级路径，不阻塞对话）
[pet ] pet.act      action tag='thinking' source=text -> motion='nnf04' started=True token=1
[pet ] pet.bridge   bubble ttl=6000ms mode=replace text='那个……浅仓同学，已经过了零点了。你一直说累，却还是不肯去休息……是不是其实不想写报告，还是有什么事压在心里？'
[host] host.integrate <- pet.motion.finished tag='thinking' resolved='nnf04' trace=f3abc8a8   ← 同一 trace
[pet ] pet.act      action tag='thinking' source=emotion -> motion='nnf02' started=True token=…
[pet ] pet.bridge   emotion intensity=66 motions=['thinking', 'nf', 'nnf', 'eeto', 'odoodo'] exprs=[…] fx=…
[pet ] pet.bridge   bridge stopped (qt quit) received=40 dispatched=40 dropped_lip=0 ready=1
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0
```

**判定**：pet 上线（motions=33/groups=14）✓；气泡有台词（append 增量 + replace 终稿，S2 真气泡窗口）✓；
动作回执（`pet.motion.finished trace=f3abc8a8`）与 host 动作（`trace=f3abc8a8`）**同一 trace** ✓；
情绪回执（`pet.emotion intensity=66`）✓；GSV 未起自动降级只出文字 ✓；干净退出 exit=0、无孤儿进程 ✓。

### 3.2 验收 2：语音链（真 GSV）+ GSV 未起降级

**(a) 真 GSV 口型链**（GSV 由我按首脑批准自起：`D:\GSV\…\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880`，日志 `app/.s6-tmp/gsv-server.log`，跑完已停）：
`host.main --spawn-pet --chat --once "今天好累" --port 0`（`brain.aux_model` 已按首脑裁决改为 `deepseek-chat`，**无 env override**）

```text
[voice] TTS 就绪：gpt-sovits-api-v2（prepare 无问题，可以真出声 + 发 pet.lip）
[voice] 分句 5 句（speed=0.86 trace=455a886c）：['那个……', '浅仓同学，已经过零点了。', '你一直说累，却没有去休息……', '报告真的那么急吗？', '还是说，其实有别的事？']
[voice.translate] zh='浅仓同学，已经过零点了。' → ja='あ、あの…あさくらさん、もう……れいじをすぎちゃった……かも。'
[voice.speak] 首音 2730 ms（utterance=50fda130）          ← 翻译 ~1.2s + GSV 合成，见 §4 C5
[voice] SpeakStart utterance=50fda130（开始出声 → 已暂停常听防自听）
[lip] #0  frames=15 at=0.000..0.467s seq=0..14   level=0.00..0.55 form=0.00..0.00  间隔均值≈45.9ms（trace=455a886c）
[lip] #1  frames=15 at=0.500..0.967s seq=15..29  level=0.00..0.00 form=0.00..0.00  间隔均值≈33.3ms
[lip] #2  frames=15 at=1.000..1.467s seq=30..44  level=0.00..0.55 form=0.00..0.00  间隔均值≈32.3ms
[lip] #3  frames=15 at=1.500..1.967s seq=45..59  level=0.03..0.55 form=-1.00..0.00 间隔均值≈34.4ms
…（66 段区间，完整见 .s6-tmp/s6_voice_final2.log）…
[lip] #65 frames=15 at=7.433..7.900s seq=223..237 level=0.00..0.37 form=0.00..0.00 间隔均值≈40.6ms
[voice] 本轮语音结束：speak 5/5 句，pet.lip 共 998 帧，SpeakEnd interrupted=False（trace=455a886c）
[voice.speak] 播完 utterance=13cd19d6 interrupted=False played=8.00s frames=246 silent=False
[lip] 会话汇总：共发 pet.lip 998 帧、66 段区间日志、平均间隔≈41.2 ms（trace 随回合换）
[pet ] pet.bridge   bridge stopped (qt quit) received=1028 dispatched=1028 dropped_lip=965 ready=1
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
```

**判定**：口型帧确实以 30Hz（at 0→12.6s、level 0.00–0.55、form −1.00→0.90）从 S3b 事件 → `pet.lip` → 发到总线；
pet 侧 `received=1028 dispatched=1028` 证明**全部进入 S2 的收包/分派路径**（含 998 帧 lip）。
但 **`dropped_lip=965` 是真实问题**：S2 的迟到判定把 96% 口型帧当「迟到」丢了 —— 根因不在 S6，见 **§4.1 U3**（S3b 首帧时序 + S2 重锚死锁；**已修复，修复后复验见 (e)**）。

**(b) GSV 未起降级**（验收 1 那次同一条链，`9880` 不通）：见 §3.1 的
`TTS 未就绪 → **降级为只出文字**（对话不受影响；不崩、不阻塞）` 与 `本轮只出文字（降级路径，不阻塞对话）`；
全程对话正常结束、exit=0 —— **不崩、不阻塞**。

**(c) 口型饿死修复前后对照（`shared/bus.py::LatestQueue` LATEST_ONLY，首脑已修）**：
最小复现 `.s6-tmp/probe_lip_starvation.py`：30Hz 纯 lip 流 30 帧（1.23s），接收端用与 pet 相同的
`client.inbox.get()` 消费口径：

```text
[修复前] 纯口型流：发送 30 帧 pet.lip，耗时 1.27s
          流结束后（0.2s 静默窗口）pet 消费到 lip 帧数 = 0
          发一条 pet.bubble 唤醒后再数的 lip 帧数 = 1（新增 1）
          ���论： ***饿死***（LATEST_ONLY 不唤醒消费者）
[修复后] 纯口型流：发送 30 帧 pet.lip，耗时 1.23s
          流结束后（0.2s 静默窗口）pet 消费到 lip 帧数 = 30
          发一条 pet.bubble 唤醒后再数的 lip 帧数 = 30（新增 0）
          结论： 正常
```

整条语音链上的同类证据：修复前 `bridge stopped received=60 dispatched=60 dropped_lip=1`（798 帧 lip 里
只有 ~1 帧/条非 lip 消息被顺带消费）；修复后 `received=1028 dispatched=1028`（全部串行到达）。

**(d) S3b 首帧时序（§4.1 U3 的量化证据，host 逐帧 debug，与 pet 版本无关）**：
对 `.s6-tmp/s6_voice_debug.log` 的 789 条 `[lip#] at=… send_mono=…` 做间隔分析：

```text
读到 789 帧 pet.lip 发送记录
相邻发送间隔: max=3078ms  >153ms 的间隔数=8
  空档 266ms @ seq 0(at=0.000) → 1(at=0.033)      ← 每句首帧后固定 ~200-266ms 空档
  空档 204ms @ seq 147(at=4.900) → 148(at=4.933)
  空档 3078ms @ seq 158(at=5.267) → 0(at=0.000)   ← 换句
  空档 265ms @ seq 0(at=0.000) → 1(at=0.033)
  空档 234ms @ seq 324(at=10.800) → 325(at=10.833)
  空档 3078ms @ seq 335(at=11.167) → 0(at=0.000)  ← 换句
  空档 266ms @ seq 0(at=0.000) → 1(at=0.033)
  空档 203ms @ seq 282(at=9.400) → 283(at=9.433)
at 回跳（换句）次数 = 2
```

即：**真机声卡上每句的 at=0 首帧一出生就发，第二帧（at=0.033）要等 `played−latency ≥ 33ms` 才发 →
每句 seq0→seq1 之间固定 200–266ms 空档**（> pet 的 `LIP_DROP_LATE_S=0.120`）。
传输本身没问题：总线探针 120 帧 30Hz `min=0.0ms p50=8.3ms max=23.3ms`（`.s6-tmp/probe_bus_lip_latency.py`）；
直接喂真 pet 120 帧（headless 与 GUI+Live2D 两次）`dropped_lip=0`（`.s6-tmp/probe_pet_lip_consume.py`）。

**(e) 修复后复验（2026-11-17 00:25，真 GSV，按首脑要求「静音自证」`BANDORIPET_NO_AUDIO=1`，跑完 GSV 已停）**：
S3b 已把 `viseme.py` 改成移植 BandoriPet（`at` 等「已播采样数>0」再发）；S2 已重写
`pet/bridge.py::_handle_lip`（三条新句判定 + 连续丢 10 帧强制重锚 + 计数分离）。同一条命令复跑：

```text
$ BANDORIPET_NO_AUDIO=1 .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --once "今天好累" --port 0
[voice.player] 静音开关命中（voice.mute / BANDORIPET_NO_AUDIO=1）→ null sink：口型照发、不写设备
[voice.speak] 静音开关命中（voice.mute / BANDORIPET_NO_AUDIO）→ null sink：口型照发、不写音频设备
[voice] TTS 就绪：gpt-sovits-api-v2（prepare 无问题，可以真出声 + 发 pet.lip）
[voice] 分句 4 句（speed=0.98 trace=5939896e）：['那个……', '浅仓同学，已经零点半了。', '你一直说累……', '是不是其实不想写报告，只是有什么话不知道怎么说？']
[voice.speak] 首音 2665 ms（utterance=27f56f9c）
[host] host.integrate [voice] SpeakStart utterance=27f56f9c（开始出声 → 已暂停常听防自听）
[lip] #0  frames=15 at=0.008..0.440s seq=0..14  level=0.00..0.55 form=0.00..0.00  间隔均值≈31.3ms（trace=5939896e）
[lip] #1  frames=15 at=0.472..0.920s seq=15..29 level=0.00..0.55 form=-0.72..0.00 间隔均值≈33.3ms
[lip] #2  frames=15 at=0.952..1.376s seq=30..44 level=0.26..0.50 form=-0.72..0.00 间隔均值≈32.3ms
…（58 段区间，完整见 .s6-tmp/s6_voice_afterfix.log；首帧 at=0.008s，相邻间隔 31–33ms）…
[pet ] pet.bridge   lip 重锚（新句/跳变）: at=0.008 ref=10.013 expected=11.857   ← 换句重锚 #1
[pet ] pet.bridge   lip 重锚（新句/跳变）: at=0.008 ref=5.593  expected=8.608    ← 换句重锚 #2
[voice.speak] null sink（静音开关 hit；口型照发、未写设备）：(null sink/muted)
[voice.speak] 播完 utterance=9dca5fec interrupted=False played=11.58s frames=373 silent=True muted=True
[voice] 本轮语音结束：speak 4/4 句，pet.lip 共 877 帧，SpeakEnd interrupted=False（trace=5939896e）
[host] host.integrate [lip] 会话汇总：共发 pet.lip 877 帧、58 段区间日志、平均间隔≈38.3 ms
[pet ] pet.bridge   bridge stopped (qt quit) received=926 dispatched=926 dropped_lip=0 reanchored=2 no_at=0 zeroed=0 frames=877 ready=1
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0
```

**复验判定**：`dropped_lip=0 / 877 帧 = **0.00%**`（修复前 `965/998 = 96.7%`）；`no_at=0`；
`reanchored=2` 两次都发生在**换句边界**（`at=0.008` vs 上一句 `ref=10.013 / 5.593`）——本次实际出声
3 句（首句「那个……」被 policy 以 2 字 < 4 跳过）→ 句间过渡正好 2 次，与「换句重锚」语义一致，
**但按首脑要求此处不下最终结论，四项计数原样上报**（`dropped_lip=0 / reanchored=2 / no_at=0 / zeroed=0`）。
静音两条路径均验证：`BANDORIPET_NO_AUDIO=1` 与 `voice.mute=true`（临时 config 经 `BANDORIPET_CONFIG`）
→ `_resolve_mute=True / backend.mute=True / player.mute=True`（`.s6-tmp/check_mute.py` 输出
`静音开关两条路径: OK`）；本次复验全程 `silent=True muted=True`，未写声卡、用户无需听测试语音。

### 3.3 验收 3：打断（300ms 内静音 + 无残留播放）

`host.main --spawn-pet --chat --once "今天好累" --port 0 --interrupt-after 5.0`
（`--interrupt-after` 是自证开关：出声后 N 秒模拟「用户新输入 / Ctrl+C」，**走与 `--chat` 新消息、真 Ctrl+C 完全相同的 `_interrupt_active()`**；真按键无法在无人值守环境自动化，如实说明）

```text
[voice.speak] 首音 1999 ms（utterance=0b37a5d3）
[lip] #0 frames=15 at=0.000..0.467s seq=0..14 …   ← 打断前正在播
[lip] #4 frames=15 at=2.000..2.467s seq=60..74 …
[host] host.integrate [interrupt] 自证触发：模拟新输入（走与 --chat/Ctrl+C 相同的 _interrupt_active）
[host] host.integrate [interrupt] 自证：新输入（300ms 静音证据） → brain.interrupt() + tts.abort()（已发 lip_frames=86）
[voice.player] [player] 打断：清待播队列 203 块 + abort 输出流        ← S3b 立刻停播
[voice.speak] [speak] abort utterance='' reason='自证：新输入（300ms 静音证据）' → generation=1 http_closed=…
[voice.speak] [speak] 播完 utterance=0b37a5d3 interrupted=True played=3.03s frames=86 silent=False
[host] host.integrate [voice] 第 3/4 句前检测到打断 → 停止出声
[host] host.integrate [lip] 尾段 frames=11 at=2.500..2.833s seq=75..85 level=0.55..0.55 form=0.41..0.90
[host] host.integrate [voice] 本轮语音结束：speak 2/4 句，pet.lip 共 86 帧，SpeakEnd interrupted=True（trace=20511670）
[host] host.integrate [voice] SpeakEnd utterance=0b37a5d3 interrupted=True played=3.03s
[host] host.integrate [interrupt] **证据**：abort@895435.000；abort 后 300ms 内新增 pet.lip 帧=0；最后一帧距 abort=0.0 ms；SpeakEnd.interrupted=True（共 1 条 SpeakEnd）
[pet ] pet.bridge   bridge stopped (qt quit) received=126 dispatched=126 dropped_lip=85 …
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0
```

**判定**：`tts.abort()` 30ms 内清掉 203 块待播；`abort 后 300ms 内新增 pet.lip 帧 = 0`（最后一帧就在 abort 时刻）；
`SpeakEnd.interrupted=True, played=3.03s`（不是 0 秒中止，是「播到一半被打断」）；回合退出干净。
（`dropped_lip=85` **是修复前的数据**（S3b 首帧 + S2 重锚修复之前跑的），与打断无关；修复后复验已为 `dropped_lip=0`，见 §3.2(e)。）

### 3.4 验收 4：回归（原样）

```text
$ .venv\Scripts\python.exe -X utf8 tests\m0_smoke.py
== 4. 断言 ==
  PASS  pet 上报 pet.ready
  PASS  motions > 0
  PASS  host 收到动作回执
  PASS  pet 收到 demo 动作
  PASS  pet 收到 bubble
  PASS  pet 收到 view
M0 smoke: ALL PASS
EXIT=0

$ .venv\Scripts\python.exe -X utf8 -m shared.contracts
PROTOCOL_VERSION = 2
types: 20
self_check: OK
EXIT_contracts=0

$ .venv\Scripts\python.exe -X utf8 tests\test_bus_roundtrip.py
  PASS  blocked consumer woken by LATEST_ONLY (level=0.10)    ← 首脑新加的回归
  PASS  wrong token rejected
bus tests: ALL PASS

$ .venv\Scripts\python.exe -X utf8 tests\test_loopbridge.py
loopbridge tests: ALL PASS
```

### 3.5 整改②：端口被占时自动回退随机端口（不抛裸 traceback）

用 `.s6-tmp/hold_port.py 38480 90` 占住 38480，再跑默认端口的 `--once`：

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --once "今天好累" --pet-timeout 1 --no-tts
[bus] 端口 38480 被占用（[Errno 10048] error while attempting to bind on address ('127.0.0.1', 38480)…）
      → 自动改用随机端口重试一次
READY tcp://127.0.0.1:58364
[bus] 已改用随机端口 58364（并发自证 / 用户手动启动都更安全）
…
[host] bye（exit=0；pet 丢弃出站=35）
EXIT=0
```

回退也失败时走友好错误（ERROR 行 + netstat 提示 + 退出码 1，无 traceback）：见 `Integration.run()` 的
`except Exception` 分支（自证环境难以制造「随机端口也失败」，按代码审阅 + 端口占用分支已实测）。

---

## 4. 卡在哪

### 4.1 三个上游发现一览（现象 → 量化证据 → 归谁 → 已由谁修）

> 三条都不是 S6 的接线 bug；S6 的边界是「发现 + 量化 + 上报」，修复都在上游。另：首脑已修
> `shared/bus.py` 的 LATEST_ONLY 饿死（见 4.3），前后复现数据一并保留作证据。

| # | 现象 | 量化证据（本会话实测） | 归谁 | 已由谁修 / 现状 |
|---|---|---|---|---|
| **U1** | 真机 GSV 接口字段坑：`aux_ref_audio_paths` 传 `null` 被 pydantic 400（必须 `[]`）；`parallel_infer=true` 时首音偏慢 | ① S3b 真机实测：`null` → HTTP 400，`[]` → 200；② `voices.json` 的 `parallel_infer` 改 `false` 后，30 字级首音 1.23–1.56s → **0.99–1.03s**；③ 本会话真机 `prepare()` 全绿：`权重已设` / `默认参考音频已设：success` / `预热完成 549–782ms`；④ 本会话真机语音链无一次 400（`aux_ref_audio_paths: []` 生效） | 真机 spec / S3b | ✅ **已由 S3b 发现**（progress-S3b）→ **首脑已同步修正 `resources/tts/spec/gsv-api.md` 与 `voices.json`**；S6 真机自证直接受用 |
| **U2** | 真实 LLM key 下翻译**静默失败**：`translate.py` 的 `DEFAULT_MAX_TOKENS=400` 被推理模型的 `reasoning_content` 全部吃光 → `content=''` → 每句 `SKIP stage=translate` → 整条语音链静音（对话不崩，看起来像「没接语音」） | 四组对照（`probe_translate2.py`，原样见 4.4）：A 现状 400 → content='' finish=length 3280ms；B 2000 → 有译文 6781ms（太慢）；C `deepseek-chat` → 有译文 1155ms；D `thinking=disabled` → 有译文 750ms | S3b `host/voice/translate.py`（+ 配置） | ✅ **首脑已改 `brain.aux_model=deepseek-chat` 缓解**（改后实测翻译 ~0.9–1.3s）；**S3b 待补 `thinking=disabled` 与「空内容重试」**。（首脑否决在 integrate 里包替代翻译） |
| **U3** | 口型级联丢弃：真机每句 `at=0` 首帧后固定 203–266ms 空档 → pet 把后续帧全判 late 且**永不重锚** → 96% 口型帧丢 | ① 总线探针 120 帧 30Hz：到达滞后 min 0.0 / p50 8.3 / **max 23.3ms**（传输无罪）；② 直喂真 pet 120 帧（headless+GUI 各一次）：`dropped_lip=0`（单句无罪）；③ host 逐帧分析 789 帧：**8 个 >153ms 空档，其中 4 个正是每句 seq0→seq1 的 203/265/266/266ms**；④ 端到端 998 帧 → pet `received=1028 dispatched=1028` **`dropped_lip=965`**（96%） | 根因 a = **S3b** `player._emit_loop` 首帧提前发；根因 b = **S2** `pet/bridge.py::_handle_lip` 重锚死锁（首脑读码确认） | 🔧 **已派修 → ✅ 已修复（2026-11-17 00:25）**：S3b `viseme.py` 移植 BandoriPet（`at` 等「已播采样数>0」再发）+ S2 `pet/bridge.py::_handle_lip` 重写（三条新句判定 / 连续丢 10 帧强制重锚 / 计数分离）。**S6 复验：`dropped_lip=0 / 877 帧 = 0.00%`（修复前 965/998 = 96.7%）；`reanchored=2` 均为换句合法重锚、`no_at=0`**（原样日志 §3.2(e)） |

**✅ 已重跑复验（§3.2(e)，2026-11-17 00:25）**：`dropped_lip=0 / 877 帧 = 0.00%`（修复前 965/998 = 96.7%）；
`reanchored=2` 两次都是换句（`at=0.008` vs 上一句 `ref=10.013 / 5.593`），`no_at=0`、`zeroed=0` —— 四项计数
已按首脑要求原样上报，由其判定 `reanchored` 是否完全合法。

### 4.2 U3 细节：两条根因链（量化数据见 4.1 表）

- **根因 a（S3b `host/voice/player.py::_emit_loop`）**：`on_start` 一置位就发 `at=0` 首帧；frame1 必须等
  `position = played/rate − latency ≥ 1/30` 才发 → 每句 seq0→seq1 空档 = 声卡 latency 量级（203–266ms）。
  S3b 自证用虚拟输出（`latency=0`），所以从未暴露。
- **根因 b（S2 `pet/bridge.py::_handle_lip`）**：单次 >153ms 空档后该帧判 late，`_lip_ref_at/_lip_ref_wall`
  不更新 → 后续帧继续按旧参考判 late；且 `ref_at` 冻在 ≈0 时，下一句 `at=0` 不满足 `at < ref_at − 0.25`
  （新句检测失效）→ **永不重锚，整轮丢光**。首脑读码确认这是死锁，已写进 directive-S2 D-013。
- **证据脚本**：`.s6-tmp/probe_bus_lip_latency.py`（传输）、`.s6-tmp/probe_pet_lip_consume.py`（真 pet 直喂）、
  `.s6-tmp/analyze_lip_gaps.py`（逐帧空档）、`.s6-tmp/probe_lip_starvation.py`（LATEST_ONLY，见 4.3）。
- **修复落地（2026-11-17 00:25，首脑复跑验证）**：a) S3b 把 `viseme.py` 改成移植 BandoriPet
  （`at` 由「已播采样数/采样率」推导；真机 Δat max=48ms、seq0→seq1=32ms）；b) S2 重写 `_handle_lip`
  （三条新句判定 + 连续丢 10 帧强制重锚 + 计数器分离；其 `--lip` 自证 600 帧 accepted=600 / dropped_late=0 / reanchored=1）。
  S6 端到端复验 `dropped_lip=0/877 = 0.00%`（§3.2(e)）。

### 4.3 已由首脑修复：`shared/bus.py::LatestQueue` LATEST_ONLY 饿死消费端

原实现 `put()` 只更新 `_latest`、不唤醒阻塞在 `_q.get()` 的消费者；`pet/bridge.py::_consume_inbox` 正阻塞在那里。
实测「30Hz 纯 lip 30 帧 → 消费 0 帧」，修复后 30 帧全到（§3.2(c) 前后对照已保留）；整条语音链的
`bridge stopped received` 从 60 涨到 1028。首脑已加内部 `_wake` 事件修复，并新增回归
`tests/test_bus_roundtrip.py::blocked consumer woken by LATEST_ONLY`（已 PASS）。我没有改 `shared/**`。

### 4.4 U2 四组对照原始输出（`.s6-tmp/probe_translate2.py`，当时 `aux_model=deepseek-flash`）

```text
[A 现状 max_tokens=400] 3280ms finish=length usage={"completion_tokens":400, "reasoning_tokens":400} raw_content='' cleaned=''
[B max_tokens=2000]     6781ms finish=stop   raw_content='えっ…！？あ、あの…浅倉さん、もうすぐ十二時……かも'（太慢）
[C deepseek-chat/400]   1155ms finish=stop   reasoning_chars=0 raw_content='あ、あの…あさくらさん、もうすぐじゅうにじ……かも。'
[D thinking={"type":"disabled"}] 750ms      raw_content='あ、あの…あさくらさん、もうすぐじゅうにじ……かも。'
```

### 4.5 其它边界说明（不是 S6 的回归）
#### C4 自证期间 `pet/**` 被并发改动（不是 S6 的错，但影响证据口径）

自证窗口内 S2 的 M1-4/M1-5 落地：`pet/bubble.py` + `pet/window_fx.py` + `pet/act.py` 出现在 run 中间，
其中 `pet/bubble.py` 曾有一个瞬时 `AttributeError: type object 'TextFlag' has no attribute 'AlignLeft'`
（已在约 7 分钟后由 owner 修成 `Qt.AlignmentFlag.AlignLeft`）。所以本文件里「pet 侧 bubble 日志」在
改版前是 `bubble (无 sink，M1-5 接): …`、改版后是 `bubble ttl=… text=…`（§3.1 用当前版）。建议 M2 联调时锁 pet 版本。

#### C5 真机首音 2.0–4.2s，高于 S3b 的 1.0s 口径（不是 S6 回归，是链路叠加）

链路 = 翻译 ~1.2s + GSV 合成 ~0.8–1.5s + 首句被 policy 跳过（「那个……」可读 2 字 < 4）后才轮到第二句出声。
S3b 的 1012ms 是「已就绪日语文本 → 首音」口径。要压首音属于 S3b/S7（流式翻译/预热句/阈值），S6 不越界。

#### C6 两处「人耳/真人」证据缺口（如实说明）

1. **打断**：本机无人值守，用 `--interrupt-after` 定时触发**同一条 `_interrupt_active()` 路径**自证；
   真「键按 Ctrl+C / 手打新消息」需要人坐机器前跑一次 `--chat`（手动输入即可，任何新消息都会打断）。
2. **真的听到声音**：自动证据是 S3b `silent=False, played=8.00s, frames=246` + 口型链；「无爆音/无重叠」
   只能人耳确认（S3b 也把它列为 M2 联调项）。

---

## 5. 下一步

1. ✅ **已复验（2026-11-17 00:25，§3.2(e)）**：S3b 首帧时序 + S2 重锚修好后，重跑真机语音
   `dropped_lip=0/877 = 0.00%`（修复前 965/998 = 96.7%）、`no_at=0`、`zeroed=0`；
   `reanchored=2` 两次均为换句重锚（`at=0.008` vs `ref=10.013 / 5.593`），四项计数已原样上报首脑判定。
   后续 M2 长跑只需盯 `reanchored` 是否仍只在换句边界出现。
2. **M2 联调（人坐机器前）**：`--voice` 真麦 + 唤醒词 + 真热键；`--chat` 手动输入验证打断；
   真声卡爆音/重叠；长时间 soak。
3. **UI 归 S6（D-003 纠正）**：本文件 §6 已落地 `host/ui/**`（托盘/聊天窗/设置页留待下一批）；
   真实键盘热键（`listen.hotkey_down/up`）需要 Qt 层按键事件源，属 S6 下一批（设置页/打包那批）。S5 主动轮可直接复用
   `Integration._run_turn(..., source=proactive)`（已按 `UserTurn.source` 取值预留）。
4. **pet 进程崩溃/掉线的自动重启**：当前语义是「出站丢弃计数、对话照常（纯文字）」；M2 可加重启子进程 + 重放
   `pet.view` 的恢复策略（契约 §2.7 已满足，只差进程管理层）。
5. **`.s6-tmp/` 清理**：探针脚本与日志留作证据，可在 M2 收尾时整体删除（未进产品路径）。

---

# 任务 2（task-5 · directive-S6 D-005）：UI 第一批 —— 托盘 + 聊天窗（打字框）+ Qt 主循环

> 用户原话：「如何启动产品，是否要做成像 bandori 那样的程序，文字交互我这里应该还缺少打字框吧」。
> 本批把「终端打字 + 宠物窗口」的开发者形态，补成**托盘 + 聊天窗**的可日用形态。
> **边界**：只写 `host/ui/**`、`host/main.py`、`tests/test_ui_s6.py`、本文件（追加）；未改
> `shared/**`、`host/brain/**`、`host/voice/**`、`pet/**`、`resources/**`；不自启 GSV；未 pip install。

## 6.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/chat.py`（新建）** | 聊天窗：历史 `QTextEdit`（只读、可滚动跟随）+ 输入 `QLineEdit`（回车/发送按钮发送）+ **流式追加当前气泡**（`` 真白：` 前缀 + 逐 delta 纯文本插入）+ 「打断」按钮 / Esc / Ctrl+I；**关主窗 = 隐藏到托盘**（不退出）；最小宽度 460px（D-005 ≥420） | ✅ |
| 2 | **`host/ui/tray.py`（新建）** | 托盘 + 菜单：**显示/隐藏宠物**、打开聊天窗、**静音**、退出；图标用 QPainter 画（不读 resources）；托盘不可用（offscreen/无桌面）→ 降级「只有聊天窗」，不崩；菜单项均暴露信号供单测 | ✅ |
| 3 | **`host/ui/app.py`（新建）** | **Qt 主循环 + asyncio 桥**：`AsyncLoopThread("host-async")` 跑整个 `Integration`；asyncio→Qt 用 `Mailbox` + `QTimer(30ms)` 泵；Qt→asyncio 用 `AsyncLoopThread.submit/call_threadsafe`（**主线程无 await**）；`UiIntegration` 只重写 `_echo/_echo_end/_serve/_run_turn` 四个钩子（不复制业务逻辑）；托盘菜单/关闭窗/退出语义都在这里 | ✅ |
| 4 | **`host/ui/__init__.py`（新建）** | 包说明 | ✅ |
| 5 | **静音运行时覆盖** | `apply_mute_runtime(cfg, tts, muted)`：`cfg.set("voice.mute", …, save=False)`（**只改内存不写 config.json**）+ `tts.mute` + `tts._player.mute` → 下一次 `play()` 即 S3b 的 null sink（口型照发、不写声卡） | ✅ |
| 6 | **`host/main.py` 加 `--ui` / `--ui-selfcheck`** | `--ui` 走 `host.ui.app.run_ui`（惰性 import，无 PySide6 的 headless 路径不受影响）；与 `--chat/--once` **互斥**（exit 2 + 中文提示）；`--chat` / `--once` 原路径一字未动 | ✅ |
| 7 | **`--ui-selfcheck`（自证开关）** | 自动走一遍：等就绪 → 托盘静音开/关（`QAction.trigger()`，与鼠标点击同一路径）→ 宠物隐/显 → 聊天窗 `submit_text()`（与回车同一路径）→ 等本轮结束 → 关窗（只隐藏）→ 托盘「退出」；全程日志带 ①–⑨ 编号 | ✅ |
| 8 | **`tests/test_ui_s6.py`（新建）** | 19 项 offscreen 单测：聊天窗（宽度/空输入/信号/流式/关窗隐藏/打断）、托盘（4 菜单项/信号/状态同步不误触发）、静音（cfg 内存变化/不写文件/backend+player 落位/关回）、**真实 Player null sink 播放**、事件泵（delta→聊天窗、turn_done→动作提示）、loopbridge 往返 | ✅ 19/19 |
| 9 | 回归 | `--once`、`--chat`、`m0_smoke` ALL PASS、`shared.contracts` OK、GSV 未起自动降级只出文字、无孤儿进程 | ✅ |

**线程模型（D-005 硬约束）**：Qt 主线程只做三件事——控件信号 → `loop_thread.submit(coro)`；
`QTimer` 里 `mailbox.drain()` 渲染；轮询 `run_future.done()` 决定退出。**全文件 0 个 `await`**；
`Integration` 侧保持无 Qt 依赖（`--chat` 无 PySide6 也能跑，UI 模块只在 `--ui` 分支 import）。

## 6.2 接口变了什么

**契约：零改动**（`PROTOCOL_VERSION=2`；`shared/**` 我未动）。**上游：零改动。**

新增宿主内部接口（都在 `host/ui/**` + `main.py` 参数里）：

```text
python -m host.main --ui [--spawn-pet] [--voice] [--port 0] [--seconds N]
python -m host.main --ui-selfcheck [--spawn-pet]        # 自证用（隐含 --ui，自动点名所有托盘/聊天动作后退出）
python -m host.main --ui --chat                          # → 明确报错 exit 2（互斥）
```

* 跨线程只走 `shared.loopbridge`：Qt→asyncio = `AsyncLoopThread.submit(coro)` / `call_threadsafe(fn)`；
  asyncio→Qt = `Mailbox.put(dict)` + `QTimer(30ms).drain()`。**UI 事件是纯 dict**（`{k: delta|delta_end|system|turn_done|ui_ready}`），
  `Integration` 不 import Qt。
* **静音语义**：`voice.mute` 运行时覆盖（内存，`save=False`），不落 `config.json`；UI 的托盘「静音」勾选状态与
  `cfg.get("voice.mute")`/`tts.mute`/`player.mute` 同步；下次播放才走 null sink（不打断正在播的一句）。
* **显示/隐藏宠物**：复用契约已有的 `pet.view.opacity`（0.0=隐藏/1.0=显示），不新增消息；进程、口型、对话都不停。
* **关窗语义**：`closeEvent` → `ignore()+hide()` → `closed_to_tray`；只有托盘「退出」/`--seconds` 到点才真正收尾。
* **退出顺序**（复用已验收的 `Integration._shutdown`）：请求 stop → 打断当前回合 → 停 TTS → pet.shutdown → 等 pet 子进程 →
  停 bus/关库 → `run_future.done()` → Qt `app.quit()` → `AsyncLoopThread.stop()`。

## 6.3 自证输出（原样日志）

> 运行器：`D:\mashiro dsh\.venv\Scripts\python.exe`。完整日志：`.s6-tmp/s6_ui_startup.log`、
> `s6_ui_selfcheck_final2.log`（全流程）、`s6_ui_selfcheck2.log`（宠物动作/情绪那轮）、`s6_ui_reg_once.log`、
> `s6_ui_reg_chat.log`、`m0_smoke_ui.log`。**GSV 未起**（遵守 D-005「不许自启」）→ TTS 自动降级「只出文字」，
> 这正是产品在无声环境下的降级路径。

### (a) 验收 1a：`--ui --spawn-pet` 启动（托盘 + 聊天窗 + 干净退出）

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --ui --spawn-pet --seconds 12 --port 0
[ui] 托盘菜单就绪：显示宠物 / 打开聊天窗 / 静音 / 退出（tray_available=True）
[ui] Qt 主线程就绪；聊天窗/托盘已创建（关窗=最小化到托盘，退出请用托盘菜单或 Ctrl+C）
[ui] asyncio 线程已启动（AsyncLoopThread=host-async），Integration.run() 已提交
READY tcp://127.0.0.1:61069
[host] host.integrate pet.ready mashiro format=moc motions=33 expressions=11 groups=14 hit=['body', 'head']
[host] host.integrate [brain] 动作词表已按 pet.ready 同步（motion_groups 原样消费）
[ui] asyncio 侧就绪：聊天窗可发消息 / 打断 / 静音（Qt 主线程不 await）
[ui] 启动完成：已就绪。输入文字回车发送（Esc 打断）；关窗收进托盘，退出请点托盘菜单「退出」。
…（--seconds 到点自动停）
[pet ] pet.bridge   bridge stopped (qt quit) received=7 dispatched=7 dropped_lip=0 reanchored=0 no_at=0 zeroed=0 frames=0 ready=1
[host] host.integrate [pet] 子进程退出 code=0
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
[ui] 收尾：asyncio 主流程结束
[ui] Qt 主循环已退出（exit=0）
EXIT=0
```

### (b) 验收 1b：全流程（`--ui-selfcheck`，自动点名所有托盘/聊天动作）—— 原样

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --ui-selfcheck --spawn-pet --seconds 60 --port 0
[ui] 托盘菜单就绪：显示宠物 / 打开聊天窗 / 静音 / 退出（tray_available=True）
[ui] Qt 主线程就绪；聊天窗/托盘已创建（关窗=最小化到托盘，退出请用托盘菜单或 Ctrl+C）
[ui] asyncio 线程已启动（AsyncLoopThread=host-async），Integration.run() 已提交
[ui] asyncio 侧就绪：聊天窗可发消息 / 打断 / 静音（Qt 主线程不 await）
[ui] 启动完成：已就绪。输入文字回车发送（Esc 打断）；关窗收进托盘，退出请点托盘菜单「退出」。
[ui-selfcheck] ① asyncio 侧就绪（brain + TTS 状态已定）
[ui-selfcheck] ② 托盘「静音」勾选（QAction.trigger，与鼠标点击同一路径）
[ui] 静音开关：voice.mute False → True（运行时覆盖，未写配置文件）；backend.mute=True player.mute=True
[ui-selfcheck] ③ 托盘「静音」取消
[ui] 静音开关：voice.mute True → False（运行时覆盖，未写配置文件）；backend.mute=False player.mute=False
[ui-selfcheck] ④ 托盘「显示宠物」取消勾选 → pet.view opacity=0
[ui] 宠物显示开关 → pet.view opacity=0.0（sent=1；隐藏=窗口透明，进程与口型仍在）
[pet ] pet.bridge   view applied: ViewParams(scale=None, quality=None, opacity=0.0, fps=None, …)
[ui-selfcheck] ⑤ 托盘「显示宠物」重新勾选 → pet.view opacity=1
[ui] 宠物显示开关 → pet.view opacity=1.0（sent=1；隐藏=窗口透明，进程与口型仍在）
[pet ] pet.bridge   view applied: ViewParams(scale=None, quality=None, opacity=1.0, fps=None, …)
[ui] 聊天窗回车发送（与打字框同一条路径）：'今天好累'
[ui-selfcheck] ⑥ 聊天窗提交文本（回车等价路径，submit_text=True）
[host] host.integrate [turn #1] 开始 source=text trace=94db0e8a user='今天好累'
[pet ] pet.bridge   bubble ttl=6000ms mode=append text='那个'
…（流式 append 若干，最后 replace 终稿）
[pet ] pet.bridge   bubble ttl=6000ms mode=replace text='那个……浅仓同学，已经快一点了。你今天从早上忙到现在，一次都没歇过吧……'
[ui] 回合收尾：outcome=ok actions=[] 流式 delta=30 段（第 1 次）       ← 聊天窗里流式追加了 30 段
[ui-selfcheck] ⑦ 本轮结束（聊天窗流式文字 + 动作事件已到达）
[ui] 聊天窗关闭 → 最小化到托盘（进程继续；托盘菜单可再打开）
[ui-selfcheck] ⑧ 关闭聊天窗（应只隐藏到托盘、不退出）：visible=False
[ui-selfcheck] ⑨ 托盘「退出」→ 优雅收尾
[ui] 托盘「退出」→ 请求 asyncio 优雅停止（pet.shutdown → 等子进程）
[host] host.integrate [pet] 子进程退出 code=0
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
[ui] Qt 主循环已退出（exit=0）
EXIT=0
```

**宠物端动作/情绪证据**（另一轮同一命令，`.s6-tmp/s6_ui_selfcheck2.log`）：该轮 brain 给的是情绪信号（不是显式动作标签），
宠物端照常执行动作+表情+窗口动效：

```text
[host] brain.turn   情绪 surprised（intensity=64 / window_fx='shake' / tts_rate=1.062）
[pet ] pet.act      expression 'surprised' -> 'surprised01' hold=5000ms token=1
[pet ] pet.act      action tag='surprised' source=emotion -> motion='surprised01' started=True token=1
[pet ] pet.window_fx window_fx shake intensity=64 duration=360ms
[pet ] pet.bridge   emotion intensity=64 motions=['surprised', 'awate', 'scared'] exprs=['surprised', 'scared'] fx=shake
```

> 说明：两轮 `actions=[]` 是因为该句模型没吐动作标签（S4 口径：无标签不硬塞），本轮宠物动作来自情绪包；
> 有显式 `[tag]` 时 chat 窗还会出「（动作：xx）」系统行（单测 `ui_bridge_turn_done_actions_note` 覆盖）。
> 真「手打回车」与自证路径**同一函数**（`ChatWindow.submit_text → message_submitted → UiBridge.on_user_text`），
> 托盘动作同样走 `QAction.trigger()`（=点击）。**真鼠标/键盘操作仍需人坐机器前点一次**（如实说明）。

### (c) 验收 3：静音开关生效（运行时 `voice.mute` 变化 + 播放静音）

上面 (b) 的 ②③ 已贴运行日志：`voice.mute False → True → False`（`backend.mute` / `player.mute` 同步）。
**播放确实静音**由 `tests/test_ui_s6.py` 的真实 `Player`（S3b 代码）独立证明 + 不写配置文件：

```text
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
```

`app/config.json` 在全部 UI 自证后**仍没有 `"mute"` 键**（`Select-String config.json '"mute"'` → 0 行）——
运行时覆盖没有落盘。GSV 未起时无法真出声，故「播放静音」用 Player null sink 单测证明（真实代码路径）。

### (d) 验收 2：`--chat` / `--once` 回归（未被 UI 破坏）

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --once "今天好累" --port 0
READY tcp://127.0.0.1:61172
[host] host.integrate pet.ready mashiro format=moc motions=33 …
[host] host.integrate [turn #1] 收尾 outcome=ok trace=97f7ab0d 首字=706ms 总=1048ms … actions=[]
[host] host.integrate [turn #1] 情绪 → pet.emotion intensity=72 … trace=97f7ab0d
[pet ] pet.bridge   bubble ttl=6000ms mode=replace text='那个……浅仓同学，已经快一点了。…'
[pet ] pet.bridge   bridge stopped (qt quit) received=41 dispatched=41 dropped_lip=0 …
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0

$ "你好，今天有点累`n/exit" | .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --port 0
[host] host.integrate [input] 键盘输入已就绪（--chat；/exit 退出，输入新消息会打断当前回合）
[host] host.integrate [input] 用户要求退出
[host] host.integrate [turn #1] 开始 source=text trace=a7f1422b user='你好，今天有点累'
[host] host.integrate [turn #1] 收尾 outcome=ok trace=a7f1422b 首字=779ms 总=1104ms … actions=[]
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0
```

`--ui` 与 `--chat` 互斥检查：`python -m host.main --ui --chat` → `ERROR host --ui 与 --chat/--once 互斥…` + **EXIT=2**。

### (e) 验收 4：回归与单测（原样）

```text
$ .venv\Scripts\python.exe -X utf8 tests\test_ui_s6.py
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（…）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}])
ui tests: ALL PASS（19 项）

$ .venv\Scripts\python.exe -X utf8 tests\m0_smoke.py
  PASS  pet 上报 pet.ready
  PASS  motions > 0
  PASS  host 收到动作回执
  PASS  pet 收到 demo 动作
  PASS  pet 收到 bubble
  PASS  pet 收到 view
M0 smoke: ALL PASS

$ .venv\Scripts\python.exe -X utf8 -m shared.contracts
PROTOCOL_VERSION = 2 / types: 20 / self_check: OK
```

### (f) 干净退出 / 无孤儿进程

全部 UI 自证跑完后：

```text
host/pet/api_v2 残留进程数 = 0
（每次退出日志都有：[pet] 子进程退出 code=0 → [host] bye（exit=0）→ [ui] Qt 主循环已退出（exit=0））
```

## 6.4 卡在哪 / 已知限制

1. **真人鼠标/键盘未自动化**：自证用 `QAction.trigger()` 与 `ChatWindow.submit_text()`，走**与点击/回车完全相同的信号路径**；
   托盘图标双击打开聊天窗、真实打字、Esc 打断仍需人坐机器前点一次（代码路径已在 §6.3 覆盖）。
2. **托盘不可用环境**（无桌面/offscreen）：降级为「只有聊天窗」，日志 WARNING，不崩（单测即此环境跑通）。
3. **`--voice` 语音输入**已接线（`FinalTranscript → 输入队列 → 回合`），但本批无真人/真麦自证（S3a 已有 18/18 自证；
   真麦验收仍待用户；D-003 口径：键盘热键绑定属 S6 下一批）。
4. **真语音播放未在本批复测**：D-005 禁止自启 GSV，TTS 未就绪时按设计降级只出文字；静音/出声的产品链路在上一轮
   真 GSV 自证（§3.2(e)）已验证，UI 只是把 `Integration` 的输出接到聊天窗，不改变语音链。
5. **显示/隐藏宠物**用 `pet.view.opacity`（契约已有字段）实现：隐藏时窗口透明但进程/口型/对话仍在；
   若要「真正隐藏窗口」（不可点击/不可见）需 S2 在 pet 侧加窗口显隐，属下一批可选项。
6. **视觉为第一批「能用」**：樱粉圆角 + 460px 聊天窗，对齐 pet/bubble.py 观感；设置页 6 页、打包（`tools/pack.py`）、
   主题/字号等留到下一批。

## 6.5 下一步

1. **下一批（M5 剩余）**：settings 6 页 + `tools/pack.py` 打包成日常可启动的程序；在那之前用户仍可
   `python -m host.main --ui --spawn-pet` 直接用。
2. **真人验收清单**（5 分钟）：`--ui --spawn-pet` 出现托盘与聊天窗 → 打字回车 → 宠物气泡 + 聊天窗流式文字 +
   （有动作标签时）动作/表情 → 点托盘「静音」→ 再说话确认无声但口型照动 → 点「显示宠物」取消勾选 → 关窗最小化到托盘
   → 托盘「退出」→ 无残留进程。
3. **键盘热键绑定**（`listen.hotkey_down/up`）在 UI 层加 `keyPressEvent`/全局钩子，属下一批。
4. UI 状态徽章：聊天窗标题旁显示 TTS/ASR/GSV 就绪状态（本批用 system 行提示，够用）。
5. `.s6-tmp/` 继续留作证据；打包时记得排除。

---

# 任务 3（D-006 · 2026-11-17 01:10）：用户实机 P0「字打不进」修复（Windows 前台锁）

> 用户实机双击 `run.cmd` 反馈：**① 字打不进去 ② 宠物窗口关不掉**。
> S1 查证 + 首脑确认：① 的根因是 **Windows 前台锁**（后台进程的 `SetForegroundWindow` 被静默拒绝，
> 只允许「最近有用户输入动作的进程」抢前台）——代码把窗口画出来了，但没前台 = 键盘/IME 都进不去；
> 重试多少次 `activateWindow()` 都没用。② 是 S2 的 D-029（右键菜单），不归本批。
> **本批只改 `host/ui/**` + `tests/test_ui_s6.py` + 本文件；未改 `shared/**`、`pet/**`、`host/brain/**`、
> `host/voice/**`、`resources/**`、`run.cmd`。**

## 7.1 按 D-006 逐条落地

| D-006 要求 | 落地 |
|---|---|
| 1. **启动时不自动弹 chat / 不抢前台**；「打开聊天窗」挂托盘点击 / 双击桌宠（用户动作触发） | `UiBridge.run()` 不再 `chat.show()/raise_()/activateWindow()`；启动只 `tray.show()` + 托盘气泡 + 把系统消息写进（隐藏的）聊天窗。`on_open_chat()` 是**唯一显示入口**，由托盘信号（单击/双击托盘图标、菜单「打开聊天窗」）或 **双击桌宠** 触发 |
| 2. **输入控件照抄源码**：`QTextEdit` 子类 + `installEventFilter`；Enter 发送 / Shift+Enter 换行 / Ctrl+Enter 也发送；**`self._input` 与 `viewport()` 各装一次** | 新增 `host/ui/chat.py::ChatComposer(QTextEdit)`：`installEventFilter(self)` + `self.viewport().installEventFilter(self)` 各一次；`eventFilter` 处理 `KeyPress(Return/Enter)`：Shift→换行放行、Ctrl/裸 Enter→`submit_requested` 发送；**IME 组合中（`InputMethod` 事件 preedit 非空）不拦 Enter**；`QLineEdit` → `QTextEdit`（64px 高、可多行） |
| 3. 若必须启动即弹：`AttachThreadInput` + `SetForegroundWindow`；`showEvent` 里 `QTimer.singleShot(0, input.setFocus)` | **不启动即弹**；但打开路径补了 `_focus_chat()`：Qt 层 `raise_/activateWindow/setFocus` + Windows `AttachThreadInput(当前前台线程)+BringWindowToTop+SetForegroundWindow+SetFocus`；`ChatWindow.showEvent()` 里 `QTimer.singleShot(0, input.setFocus(OtherFocusReason))`；并 log `activeWindow()/input.hasFocus()` 备查 |
| 4. **排查 `WS_EX_NOACTIVATE` 只许在 pet 窗口** | chat 窗口创建后读 `GWL_EXSTYLE` 并 log：`ex=0x00000100 WS_EX_NOACTIVATE=False`（本批未加任何窗口样式，源码样式只由 `pet/window.py` 设置；未改 pet） |
| 附：双击桌宠打开聊天窗用总线/进程间方式，不改 `pet/**` | `UiIntegration._on_message()` 里检测 **两次 `pet.hit` 间隔 <450ms = 双击** → 往 UI 事件队列投 `{"k":"open_chat"}` → Qt 主线程 `on_open_chat("双击桌宠")`。未改 pet 一行 |

**新增回归**（`tests/test_ui_s6.py`，19 → **31 项**）：`ChatComposer` 是 QTextEdit 非 QLineEdit、Enter 发送、
Shift+Enter 不发送、Ctrl+Enter 发送、**viewport 上的 Enter 也生效**、IME InputMethod 事件不吞、
IME 组合中 Enter 不发、启动不显示聊天窗、`on_open_chat` 后 `visible=True + input.hasFocus=True`、
**双击 pet.hit 才投 open_chat（单击不投）**。

## 7.2 自证输出（原样日志）

### (a) 验收 1：启动后**不抢前台**

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --ui --spawn-pet --seconds 12 --port 0
[ui] 托盘菜单就绪：显示宠物 / 打开聊天窗 / 静音 / 退出（tray_available=True）
[ui] Qt 主线程就绪；聊天窗/托盘已创建（关窗=最小化到托盘，退出请用托盘菜单或 Ctrl+C）
[ui] asyncio 线程已启动（AsyncLoopThread=host-async），Integration.run() 已提交
[ui] 启动后（未做用户动作，不应抢前台）：activeWindow=None；chat.visible=False；input.hasFocus=False
[pet ] pet.window   win32 style applied: NOACTIVATE | TOOLWINDOW | 去圆角     ← NOACTIVATE 只在 pet 窗口
[ui] asyncio 侧就绪：聊天窗可发消息 / 打断 / 静音（Qt 主线程不 await）
[ui] 启动完成：已就绪。点托盘图标/菜单「打开聊天窗」或双击桌宠开始打字（Enter 发送 / Shift+Enter 换行 / Esc 打断）；…
[host] host.integrate [pet] 子进程退出 code=0
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
[ui] 收尾：asyncio 主流程结束
[ui] Qt 主循环已退出（exit=0）
EXIT=0
```

**判定**：启动 250ms 时 `activeWindow=None`、聊天窗**不可见**、输入框无焦点 —— 没有抢前台；`NOACTIVATE`
只出现在 pet 窗口那一行。

### (b) 验收 2：点托盘「打开聊天窗」→ 立刻拿到前台/焦点（原样）

```text
$ .venv\Scripts\python.exe -X utf8 -m host.main --ui-selfcheck --spawn-pet --seconds 60 --port 0
[ui-selfcheck] ⓪ 启动时（尚未做用户动作）：chat.visible=False input.hasFocus=False
[ui] 启动后（未做用户动作，不应抢前台）：activeWindow=None；chat.visible=False；input.hasFocus=False
[ui-selfcheck] ① asyncio 侧就绪（brain + TTS 状态已定）
[ui] ② 用户动作前：activeWindow=None；chat.visible=False；input.hasFocus=False
[ui-selfcheck] ② 模拟用户点托盘「打开聊天窗」（QAction.trigger = 同一路径）
[ui] 用户动作（托盘/双击）→ 打开聊天窗（此路径合法抢前台）
[ui] 聚焦聊天窗（原因=托盘/双击，AttachThreadInput=False）
[ui] chat 窗口扩展样式：ex=0x00000100 WS_EX_NOACTIVATE=False（必须 False；该样式只允许 pet 窗口用）
[ui] 聚焦后（托盘/双击）：activeWindow='BandoriPet · 仓田真白（=聊天窗）'；chat.visible=True；input.hasFocus=True
[ui] ② 打开聊天窗后：activeWindow='BandoriPet · 仓田真白（=聊天窗）'；chat.visible=True；input.hasFocus=True
[ui-selfcheck] ② 焦点验收：chat.visible=True input.hasFocus=True → PASS
[ui-selfcheck] ③ 托盘「静音」勾选（QAction.trigger，与鼠标点击同一路径）
[ui] 静音开关：voice.mute False → True（运行时覆盖，未写配置文件）；backend.mute=True player.mute=True
…（宠物隐/显、聊天窗提交、关窗最小化、托盘退出，见 §6.3(b) 同款流程，全部继续 PASS）
[host] host.integrate [pet] 子进程退出 code=0
[ui] Qt 主循环已退出（exit=0）
EXIT=0
```

**判定**：`activeWindow` 从 **None → 'BandoriPet · 仓田真白（=聊天窗）'**，`input.hasFocus=False → True`，
`WS_EX_NOACTIVATE=False`；该路径与真人点托盘菜单/双击托盘图标是**同一条信号链**（`QAction.trigger()`；
真人点击额外会满足 Windows「最近有输入动作」条件，`AttachThreadInput` 只在需要时生效）。
本轮自动化里 `AttachThreadInput=False` 是因为当前前台本就为 None（无需 attach 即可 `SetForegroundWindow` 成功）；
真人从浏览器/终端点托盘的历史前台场景走的是 attach 分支。

### (c) 验收 3：中文 IME 候选窗 —— **只能用户确认（等用户验证）**

代码侧已按 D-006 改成 `QTextEdit` 子类 + 本体/viewport 双 `eventFilter` + IME 组合事件放行（不吞 preedit、
组合中 Enter 不上屏发送），这是 IME 候选窗最稳的组合；但「候选窗是否出现在光标旁」无法自动断言，
**列入等用户验证**：

```text
【等用户验证】双击 run.cmd → 托盘点「打开聊天窗」→ 切中文输入法 → 打字应出现候选窗、上屏后 Enter 发送。
如果仍无候选窗，请把输入法（微软拼音/搜狗/其它）与截图发我，我按 D-006 的排查清单继续（窗口样式/焦点/输入法版本）。
```

### (d) 验收 4：回归（原样）

```text
$ .venv\Scripts\python.exe -X utf8 tests\test_ui_s6.py
  …（31 项，新增 D-006 的 12 项；见 §7.1）…
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  ui_bridge_chat_hidden_before_user_action（visible=False）
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
ui tests: ALL PASS（31 项）

$ .venv\Scripts\python.exe -X utf8 tests\m0_smoke.py
  PASS  pet 上报 pet.ready / motions > 0 / host 收到动作回执 / pet 收到 demo 动作 / pet 收到 bubble / pet 收到 view
M0 smoke: ALL PASS

$ .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --once "今天好累" --port 0
[host] host.integrate [turn #1] 收尾 outcome=ok trace=b2fa198c 首字=621ms 总=976ms … actions=[]
[pet ] pet.bridge   bridge stopped (qt quit) received=1028 dispatched=1028 dropped_lip=0 reanchored=2 no_at=0 zeroed=0 frames=972 ready=1
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0

$ "你好`n/exit" | .venv\Scripts\python.exe -X utf8 -m host.main --spawn-pet --chat --port 0
[host] host.integrate [input] 键盘输入已就绪（--chat；/exit 退出，输入新消息会打断当前回合）
[host] host.integrate [turn #1] 收尾 outcome=ok trace=99e1d69a 首字=672ms 总=1046ms … actions=[]
[pet ] pet.bridge   bridge stopped (qt quit) received=1003 dispatched=1003 dropped_lip=0 reanchored=3 no_at=0 zeroed=0 frames=950 ready=1
[host] host.integrate [host] bye（exit=0；pet 丢弃出站=0）
EXIT=0
```

> 说明：两次回归时 **GSV 恰好在跑（外部启动，非本批自启）**，所以 `--once`/`--chat` 顺带跑了真语音：
> `frames=972 / 950`、`dropped_lip=0`、`reanchored=2/3`（换句重锚，D-004 口径合法）。我没有停别人的 GSV 进程。

### (e) 环境

全部自证后：`host.main/pet 残留进程数 = 0`；`config.json` 仍无 `"mute"` 键（静音运行时覆盖未落盘）。

## 7.3 卡在哪 / 已知限制

1. **中文 IME 候选窗**：只能用户实机确认（见 §7.2(c) 的验证清单）；代码已按 D-006 的推荐形态改完。
2. **真人鼠标/键盘路径**：自证走 `QAction.trigger()` / `submit_text()` 同一信号链；真点击会额外满足 Windows
   「最近有用户输入动作」条件，理论上比自证更稳（自证都不需要 attach 就成了）。**仍建议用户点一次托盘确认。**
3. **② 宠物窗口关不掉**：S2 的 D-029（右键菜单：隐藏/打开聊天/退出），**本批不碰**；本批「双击桌宠打开聊天窗」
   已先用总线 `pet.hit×2` 实现（不改 pet）。等 S2 的右键菜单落地后可再加「双击=打开聊天」的双向协作。
4. **`run.cmd` 两处修改**（单实例守卫 / 控制台不回显）归首脑，不在本批写范围；已知悉。
5. 启动不再自动显示聊天窗 —— 若用户希望「启动即有可见窗口」，需要**用户动作**（桌宠双击/托盘）才能合法拿前台；
   这是 Windows 平台约束，不是产品取舍。

## 7.4 下一步

1. **等用户实机验证**：双击 `run.cmd` → 托盘 → 打开聊天窗 → 中文输入（候选窗）→ Enter 发送 → 桌宠气泡/动作；
   顺便试托盘「静音」「显示宠物」「退出」，以及关窗最小化到托盘。
2. 若用户反馈 IME 仍不弹：按 D-006 排查清单（窗口样式/焦点/输入法版本）继续，并把用户截图与输入法发我。
3. 下一批（M5 剩余）：settings 6 页 + `tools/pack.py` 打包；键盘热键绑定。
4. 等 S2 的 pet 右键菜单（D-029）落地后，可与其协作「双击桌宠」语义统一。

---

已读 directive-S6.md 顶部 D-006 @ 2026-11-17 01:47，执行 **D-006b**（task-1）。

# 任务 4（task-1 · D-006b · 2026-11-17 01:46）：启动聊天窗可见（不抢前台）+ IME 组合态第二判据 + 测试沙箱可跑

> 用户实机 P0 反馈 @01:37：「只出现模型和 cmd 界面，不出现对话框了」；日志 `logs/run-20261117-013721.log`
> 证实 `chat.visible=False` —— D-006 为绕开 Windows 前台锁把聊天窗改成「完全隐藏、只由用户动作打开」，
> 但用户找不到托盘图标（Win11 溢出区）、双击桌宠又因 pet 侧 DPI bug 失灵 → **无法打开聊天窗**。
> 用户裁决 @01:46：**启动时聊天窗默认可见**（可见但不抢焦点），并保留托盘/双击开窗路径。
> **边界**：只写 `host/ui/chat.py`、`host/ui/app.py`、`tests/test_ui_s6.py`、本文件（追加）；未改 `shared/**`、
> `host/brain/**`、`host/voice/**`、`pet/**`、`resources/**`、`host/main.py`（本批无需改）；未 pip install；
> 未启动/停 GSV；未在用户屏幕上弹过任何窗口（测试全程 offscreen）。

## 8.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/app.py::UiBridge.run()`** | 启动时调新方法 `_show_chat_at_startup()`：**只** `chat.show()` + `raise_()`（走新 `ChatWindow.show_visible_without_focus()`），**不调** `activateWindow()` / `AttachThreadInput` / `SetForegroundWindow`；`WA_ShowWithoutActivating` + `_focus_on_show=False`（showEvent 不再给输入框 setFocus）保证不激活、不抢输入焦点；保留 `_log_active_window()` 250ms 证据行（文案改为「启动后（聊天窗可见、不应抢前台/不应有输入焦点）」） | ✅ |
| 2 | 托盘 / 双击桌宠开窗路径 | `on_open_chat()` 先 `prepare_user_action_show()`（清 `WA_ShowWithoutActivating`、恢复「显示即聚焦」）再 show/raise_/`_focus_chat()`；**`_focus_chat()` 一字未动**（用户动作路径仍合法拿前台，含 Win32 attach 补偿） | ✅ |
| 3 | **`host/ui/chat.py::ChatComposer`** IME 第二判据 | `ime_composing()` = `_composing` **且** `QGuiApplication.inputMethod().isVisible()`；`_composing` 残留但 IME 不可见 ⇒ **自愈复位**，Enter 恢复发送（防「消息发不出去」P0）；另 override `inputMethodEvent()` 直接看 `preeditString/commitString`（上屏事件即清组合态，比 eventFilter 准）。Enter 判定改走 `ime_composing()` | ✅ |
| 4 | 文案 / 自证开关对齐 | 启动提示改「聊天窗已打开（不抢前台）：点一下输入框即可打字」；就绪提示、托盘气泡同步改；`--ui-selfcheck` ⓪ 行改为「启动时（用户动作前，聊天窗应可见但不抢焦点）」 | ✅ |
| 5 | **`tests/test_ui_s6.py`** | ① 临时目录改仓库内 `app/_s6-tmp/<uuid>`（系统 %TEMP% 在 DSH workspace-write 沙箱里不可写）+ 自清理断言；② 旧 `ui_bridge_chat_hidden_before_user_action` 断言按新语义拆成「启动可见」+「启动不抢焦点」；③ 新增 IME 第二判据 5 项、完整 `run()` 端到端 3 项、同步 activeWindow 1 项、源码结构断言 1 项、临时目录清理 1 项；**31 → 42 项（+12 新，−1 旧）** | ✅ |
| 6 | 测试不弹真窗口 | 全程 `QT_QPA_PLATFORM=offscreen`；启动 `run()` 用假 `Integration` + `QTimer` 模拟托盘「退出」（不启 pet/GSV、不联网）；3 轮连跑 `_s6-tmp` 残留 = 0 | ✅ |

## 8.2 接口变了什么

**契约：零改动**（`shared/**` 未动，`PROTOCOL_VERSION=2`）；**上游：零改动**（brain/voice/pet/resources 均未动）；
**`host/main.py` 未改**（`--ui` / `--ui-selfcheck` / `--chat` / `--once` 参数与语义不变）。新增/变化的都是 `host/ui/**` 内部接口：

```text
ChatWindow.show_visible_without_focus()   # 新：启动显示用——只 show()/raise_()；WA_ShowWithoutActivating + 不聚焦输入框
ChatWindow.prepare_user_action_show()     # 新：用户动作路径用——清 WA_ShowWithoutActivating、恢复「显示即聚焦」
ChatWindow._focus_on_show: bool           # 新属性：showEvent 是否 input.setFocus
ChatComposer.ime_composing() -> bool      # 新：Enter 判定入口（主判据 + 第二判据/自愈）
ChatComposer._ime_visible() -> bool       # 新：第二判据（QGuiApplication.inputMethod().isVisible()）
ChatComposer.inputMethodEvent(event)      # 新 override：preeditString/commitString 直连组合态
UiBridge._show_chat_at_startup()          # 新：run() 的启动显示步骤（只 show/raise_，不抢前台）
```

**启动语义变化（D-006b）**：
- 启动后：聊天窗**可见**（`chat.isVisible()=True`）、`input.hasFocus=False`、**不调任何抢前台 API**；
  用户点一下输入框即可打字——用户点击 = Windows「最近有用户输入动作」，前台切换合法，**这正是本次修 P0 的关键**。
- 托盘「打开聊天窗」/ 双击桌宠 / 用户自己点窗口：仍走 `on_open_chat()` + `_focus_chat()`（D-006 原路径保留不变）。
- 关窗=收进托盘、托盘退出、静音、显示宠物、`--ui-selfcheck` 语义全部不变。

## 8.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；`QT_QPA_PLATFORM=offscreen`（**不弹真窗口**）；未启 GSV。

### (a) `tests/test_ui_s6.py` → **ALL PASS（42 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_ui_s6.py
S6 UI self-check（offscreen Qt + 无网络）
================================================================
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  mute_temp_dir_cleaned_after_test（repo 内临时目录 _s6-tmp/cec9ddf05c18 已自清理）
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  chat_window_input_is_composer
  PASS  composer_preedit_event_marks_composing（preedit='ni'）
  PASS  composer_commit_event_clears_composing（commitString='你'）
  PASS  composer_enter_while_ime_visible_not_sent（consumed=False signals=0）
  PASS  composer_stale_composing_self_healed_enter_sends（consumed=True signals=1 composing=False）
  PASS  composer_ime_visible_default_returns_bool（offscreen inputMethod.isVisible()=False）
  PASS  ui_bridge_run_starts_with_chat_visible（run() 后 chat.isVisible=True（启动即显示））
  PASS  ui_bridge_startup_does_not_steal_foreground（抢前台调用=[]；input.hasFocus=False（只 show/raise_，未调 activateWindow/AttachThreadInput））
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
  PASS  ui_bridge_chat_visible_at_startup（visible=True）
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（42 项）
EXIT=0
```

连跑 3 轮：`RUN 1/2/3 EXIT=0 :: ui tests: ALL PASS（42 项）`；跑完 `app/_s6-tmp` 残留目录数 = 0（测试自清理）。
（旧检查 `composer_enter_during_ime_composition_not_sent` 只补了一行 `_ime_visible = lambda: True` 模拟「IME 真在组合」，
其余旧断言未动；旧 `ui_bridge_chat_hidden_before_user_action` 已按新语义替换，见 §8.1-5。）

### (b) 启动 `run()` 证据（offscreen + 假 Integration，模拟托盘「退出」）

```text
$ .venv\Scripts\python.exe -   # 内联脚本：UiBridge.run() + QTimer 快照/退出（不启 pet/GSV）
[host.ui] [ui] 启动时显示聊天窗：visible=True（只 show/raise_，未调 activateWindow/AttachThreadInput，不抢前台；用户动作路径仍会合法聚焦）
[host.ui] [ui] 启动完成：已就绪。聊天窗已打开（可见、不抢前台）：点一下输入框即可打字（Enter 发送 / Shift+Enter 换行 / Esc 打断）；被别的窗口挡住时点托盘图标/双击桌宠把它叫到前面；关窗收进托盘，退出用托盘菜单。
[host.ui] [ui] 托盘「退出」→ 请求 asyncio 优雅停止（pet.shutdown → 等子进程）
[host.ui] [ui] 收尾：asyncio 主流程结束
[host.ui] [ui] Qt 主循环已退出（exit=0）
[证据] run() 启动后快照：chat.isVisible=True；input.hasFocus=False；抢前台调用=无；退出码=0
```

> **offscreen 平台说明（重要，别误读）**：offscreen QPA 会在事件循环里把唯一顶层窗口事后标成
> `activeWindow`（`_log_active_window` 250ms 那行会显示聊天窗），这不代表代码抢了前台——Windows 真机有前台锁，
> 且我们设了 `WA_ShowWithoutActivating`、**没有**调 `activateWindow`/`SetForegroundWindow`。「启动不抢焦点」用三条硬证据自证：
> ① `ui_bridge_startup_does_not_take_active_window`：**show 的同一时刻**（同步）`activeWindow=用户当前窗口`（sentinel 模拟）、`input.hasFocus=False`、抢前台调用=`[]`；
> ② `ui_bridge_startup_does_not_steal_foreground`：完整 `run()` 里 `activateWindow`/`AttachThreadInput` 调用记录 = `[]`；
> ③ `ui_bridge_startup_show_source_only_show_raise`：`show_visible_without_focus()` 源码只含 `show()/raise_()`（结构断言）。
> 真机 `_log_active_window`（activeWindow 是否为用户当前窗口）、可见性、IME 候选窗仍需**用户手动验**（本批不许弹窗，见 §8.4/8.5）。

### (c) 沙箱临时目录修复

- 基线复现：`tempfile.mkdtemp()` 建在 `%TEMP%`（`C:\Users\zhang\AppData\Local\Temp\dsh-…`）的目录里写 `config.json`
  即 `PermissionError: [Errno 13] …`（DSH workspace-write 沙箱，与项目无关；首脑 @01:38 已实测）。
- 修复：`_make_repo_tmp_dir()` → `app/_s6-tmp/<uuid>`（`Path.mkdir()` 默认 mode），`finally: shutil.rmtree(...)`；
  自证 `PASS mute_temp_dir_cleaned_after_test` + 3 轮跑完 `_s6-tmp` 残留 = 0。

## 8.4 卡在哪 / 已知限制

1. **真机可见性/焦点未自动验**（测试禁止弹真窗口）：`--ui` 真窗口、真机 `activeWindow`、IME 候选窗只能用户手动验（§8.5 清单）；
   offscreen 下 activeWindow 会被平台事后激活，不能当「抢前台」判据（已用同步断言 + 调用记录 + 结构断言替代）。
2. **第二判据的平台不确定性（如实说）**：`QInputMethod.isVisible()` 在桌面原生 IME 上是否反映候选窗可见，各平台不一致
   （Qt 主要给虚拟键盘路径用；Windows 原生 IME **很可能恒 False**）。因此实现做了双保险：`inputMethodEvent()` 直接看
   `commitString/preeditString`（上屏事件立刻清组合态）+ Enter 时 `isVisible()` 兜底。**若用户实机出现「中文组合中按 Enter
   被当成发送」**（只会在「Qt 真把 Enter 交给控件、且 IME 报不可见」时发生），就收紧复位条件（例如要求「N ms 内无 IME 事件」
   才自愈），请把输入法与现象发我。
3. **用户点击窗口的可用性**：启动时窗口可见但不在前台，用户若只按键盘（不点窗口）仍进不去——需先点一次窗口/输入框
   把前台拿过来（用户动作合法）；托盘/双击桌宠与点击等价且保留。
4. `WS_EX_NOACTIVATE` 仍**只**在 pet 窗口（chat 未加任何窗口样式；`_log_chat_exstyle` 仍在用户动作路径打印）。
5. 本批未改 `run.cmd` / `host/main.py` / 打包；单实例守卫等仍归首脑。

## 8.5 下一步

1. **等用户实机验证（约 5 分钟，请首脑安排）**：双击 `run.cmd` → 聊天窗应**直接出现**（不抢前台、不打断当前窗口）
   → 点一下输入框 → 中文输入（应出现候选窗）→ Enter 发送 → 桌宠气泡 + 聊天窗流式文字；再试托盘「打开聊天窗」把窗口
   叫到前面、关窗收托盘、托盘「退出」。
2. 若「打字/候选窗」仍有问题：按 §7.2(c) 排查清单，把**输入法名称 + 截图**发我（第二判据可按 §8.4-2 再收紧）。
3. IME 第二判据在真机 IME（微软拼音 / 搜狗等）上的行为若与预期不符，下一批补「组合中 Enter 让输入法上屏」的真机回归。
4. 下一批（M5 剩余）：settings 6 页 + `tools/pack.py` 打包；键盘热键绑定。

---

已读 D-006b 修订 @ 2026-11-17 01:55，执行 D-006c（task-2）。

## 8.6 D-006c 修订：IME 组合态判据方向纠错（AND+自愈 → S1 的 OR 语义）+ FocusOut 兜底

> 首脑复核 D-006b 后指出的**方向性 bug**：`ime_composing()` 被我写成 `_composing AND _ime_visible`，
> 且「残留 `_composing` 但 IME 不可见 → 自愈复位 → Enter 发送」。但我在 §8.4-2 自己也写了
> **`QInputMethod.isVisible()` 在 Windows 桌面原生 IME 上很可能恒 False** —— 于是中文组合中会被判成
> 「陈旧组合态」自愈放行，**Enter 把拼音/未上屏内容当消息发出去**，恰是 S1 @01:31 警告的反面。
> S1 原话是 **OR**：`if self._composing or QGuiApplication.inputMethod().isVisible(): return False`（任一成立就让给输入法）。
> **边界**：本修订只动 `host/ui/chat.py`、`tests/test_ui_s6.py`、本文件（只追加）；`host/ui/app.py` 未动
> （mtime 仍是 D-006b 的 01:51）；未碰 `shared/**`、`pet/**` 等；未 pip install；未启动/停 GSV；测试仍全程 offscreen 不弹真窗口。

### 8.6.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/chat.py::ChatComposer.ime_composing()`** | 改为 **S1 的 OR 语义**：`_composing` 为 True → 返回 True（**主判据，绝不自愈复位**）；否则 `_ime_visible()` 为 True → 也返回 True（第二判据只做正向兜底）；其余 False。**删除**「残留即复位」自愈逻辑（连同那条 debug log 与不再需要的 `logging` 导入） | ✅ |
| 2 | **陈旧组合态安全出口 = FocusOut** | 新增 `focusOutEvent()` override + `eventFilter` 的 `QEvent.Type.FocusOut` 分支：**失焦即清 `_composing`**（不吞事件）。这样失焦后 Enter 一定能发送，不会因残留状态永久卡死；主判据本身不自我辩证 | ✅ |
| 3 | 组合结束的可靠清理路径（保留） | `inputMethodEvent()` 继续按 `preeditString`/`commitString` 更新 `_composing`（上屏/空 preedit 即清）——这才是防「发不出去」的正解，替代 D-006b 的错误自愈 | ✅ |
| 4 | **`tests/test_ui_s6.py`** | 删两条旧语义断言（`composer_stale_composing_self_healed_enter_sends`、`composer_enter_while_ime_visible_not_sent`）；新增 3 条：① 组合中 + IME 不可见 → Enter **不发送**且**不自愈**（Windows 原生 IME 现场）；② 无 preedit + IME 可见 → Enter **不发送**；③ 组合中 FocusOut → 清状态后 Enter **能发送**。另删掉旧测试里「`_ime_visible=lambda:True` 才拦 Enter」的 D-006b 补丁（OR 语义下不需要）。**42 → 43 项** | ✅ |

### 8.6.2 接口变了什么

- **契约 / 上游 / `host/ui/app.py`：零改动**（`--ui` 启动可见、不抢前台等 D-006b 行为完全不变）。
- `ChatComposer.ime_composing()` 语义纠正：`_composing OR QInputMethod.isVisible()`（S1 原式）；
  返回值只影响「Enter 是否让给输入法」，**不再修改** `_composing`。
- 新增 `ChatComposer.focusOutEvent(event)`（失焦清组合态）；`eventFilter` 增加 `FocusOut` 分支。
- `ChatComposer._ime_visible()` 保留（只正向兜底，不再用于否定主判据）；`inputMethodEvent()` 不变。

### 8.6.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；`QT_QPA_PLATFORM=offscreen`（**不弹真窗口**）；未启 GSV。

```text
===== RUN 1 =====
$ .venv\Scripts\python.exe tests/test_ui_s6.py
EXIT1=0
S6 UI self-check（offscreen Qt + 无网络）
================================================================
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  mute_temp_dir_cleaned_after_test（repo 内临时目录 _s6-tmp/c561538e6298 已自清理）
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  chat_window_input_is_composer
  PASS  composer_preedit_event_marks_composing（preedit='ni'）
  PASS  composer_commit_event_clears_composing（commitString='你'）
  PASS  composer_composing_blocks_enter_even_if_ime_invisible（consumed=False signals=0 composing=True）
  PASS  composer_ime_visible_blocks_enter_without_preedit（consumed=False signals=0 composing=False）
  PASS  composer_focusout_clears_composing_then_enter_sends（focusOut 清组合态=True consumed=True signals=1）
  PASS  composer_ime_visible_default_returns_bool（offscreen inputMethod.isVisible()=False）
  PASS  ui_bridge_run_starts_with_chat_visible（run() 后 chat.isVisible=True（启动即显示））
  PASS  ui_bridge_startup_does_not_steal_foreground（抢前台调用=[]；input.hasFocus=False（只 show/raise_，未调 activateWindow/AttachThreadInput））
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
  PASS  ui_bridge_chat_visible_at_startup（visible=True）
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（43 项）

===== RUN 2 =====
$ .venv\Scripts\python.exe tests/test_ui_s6.py
EXIT2=0
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（43 项）

===== _s6-tmp 残留 =====
0
```

连跑 2 轮均 `EXIT=0`、**ALL PASS（43 项）**；`app/_s6-tmp` 跑完残留目录数 = 0（临时目录自清理）；
全程 offscreen（无真窗口弹到用户屏幕）。

### 8.6.4 卡在哪 / 已知限制

1. **真机 IME 仍未验**（本批不许弹窗）：中文组合中 Enter 应「让输入法上屏」而不是发送——这条要用户实机验收确认
   （§8.6.5）。代码层已按 S1 原式 OR；即使 Windows 上 `isVisible()` 恒 False，主判据 `_composing` 也能独立拦住 Enter。
2. **FocusOut 兜底的边界**：它只保证「失焦后」能发；若某 IME 在**不换焦点**的情况下静默结束组合且不发任何
   `InputMethod` 事件（`_composing` 残留），同一次聚焦内 Enter 仍会先让给输入法一次。这种情况当前无可靠平台信号可判，
   不做猜测性自愈（D-006b 的错误就是猜方向）；用户实机若踩到（现象：不换焦点按 Enter 无反应），发我输入法名称再补。
3. 第二判据 `isVisible()` 现在**只做正向兜底**，不再会因平台恒 False 造成误发送；`isVisible()=True` 时多拦一次 Enter 属安全方向。
4. 旧断言 `composer_enter_during_ime_composition_not_sent`（组合中 Enter 不发）在「主判据单独成立」下继续 PASS
   （已删掉 D-006b 为自愈语义加的 `_ime_visible=lambda:True` 补丁）。

### 8.6.5 下一步

1. **用户实机验收（首脑安排，约 3 分钟）**：重开 `run.cmd` → 聊天窗出现（不抢前台）→ 点输入框 → 中文输入法打
   「nihao」保持组合态 → 按 Enter：应**上屏候选/提交输入法**而不是把拼音发出去；上屏后再按 Enter 才发送 → 桌宠气泡/流式回复。
   再试 Esc 打断、关窗收托盘、托盘退出。
2. 若组合中 Enter 有不符（例如仍被当发送、或上屏后 `_composing` 未清导致后续 Enter 不发），把**输入法名称 + 现象**发我，
   我按 §8.6.4-2 决定是否加事件级兜底（不猜平台方向）。
3. 下一批（M5 剩余）：settings 6 页 + `tools/pack.py` 打包；键盘热键绑定。

---

已读 D-029 收尾（host 退出）@ 2026-11-17 02:03，执行 D-006d（task-3）。

## 8.7 D-006d：host 收到 `pet.error{code:"user_quit", fatal:true}` 要优雅退出（D-029 验收 host 侧缺口）

> S2 已交付 D-032（150% DPI 穿透修复 + 右键「打开聊天窗」改连发两次 `pet.hit`），D-029 真机验收
> 只差 **host 侧退出**：`pet/main.py::_quit_from_menu()` 发 `contracts.pet_error("user_quit", …, fatal=True)`
> 后自己 shutdown + `QApplication.quit()`（**pet 会退**），但 `host/integrate.py` 的 `PET_ERROR` 分支
> **只 log 不退出** → 用户右键「退出」后 pet 没了而 **host（和 cmd 窗口）还挂着**，验收「pet+host 都干净退出、无孤儿」不过。
> host 的正确退出通道本来就在：`Integration._request_stop(reason)`（置 `self._stop`）→ `Integration.run()` 结束
> → `host/ui/app.py` 的 `_poll` 发现 `run_future.done()` → 退出 Qt（`app.py:423`/`551-596`）。
> **边界**：只写 `host/integrate.py`、`tests/test_integrate_quit.py`（新建）、本文件（只追加）；未动 `shared/**`、
> `pet/**`、`resources/**`、`host/ui/app.py`；未 pip install；测试未启总线/pet/GSV、未弹真窗口、未联网。

### 8.7.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/integrate.py::_on_message()` 的 `PET_ERROR` 分支** | 原来内联的 `log.error(...)` 抽成新方法 **`_handle_pet_error(payload)`** 并在此分支调用（`_on_message` 其它逻辑一行未动；无新增 import，复用已有 `Any`） | ✅ |
| 2 | **`host/integrate.py::_handle_pet_error()`（新）** | 先照旧 `log.error("<-- pet.error code=… fatal=… message=…")`（任何 pet.error 都留证据）；**仅当 `code == "user_quit"` 且 `fatal` 为真** → 追加一行可读原因 log + `self._request_stop("pet 右键菜单退出（user_quit）")`；**其它 pet.error 保持只 log 不退出**（含 pet 真崩溃：保留「没有 pet 也能文字对话」的降级路径，不能因为一次渲染错误把用户正在用的 host 带走） | ✅ |
| 3 | **`tests/test_integrate_quit.py`（新建）** | 6 项：`user_quit+fatal` → `_stop` 置位；`user_quit` 非 fatal → 不置位（保守）；`graphics_crash`/`model_load_failed` fatal → 不置位（只 log）；空 payload/缺字段 → 不崩不退；重复 user_quit → 幂等；**接线测试** `_on_message(PET_ERROR)`（用 `contracts.pet_error()` 造 Envelope）真的走到 handler。用 `Integration.__new__(Integration)` 造最小对象（只挂 `_stop = asyncio.Event()`），**不起 bus/brain/pet/GSV、不弹窗口、不联网** | ✅ |

### 8.7.2 接口变了什么

- **契约零改动**（`shared/**` 未动）；`pet/**` 零改动；**`host/ui/app.py` 未改**（既有 `_poll` 收尾通道直接生效）。
- host 内部新增 `Integration._handle_pet_error(payload: dict[str, Any]) -> None`；`PET_ERROR` 分支行为变化只有一条：
  `code=="user_quit" and fatal` 时 host 跟随退出；`_request_stop` / `run()` / 退出顺序全部复用既有实现。
- 对用户可见的变化：pet 右键「退出」→ pet 退 **host（含 cmd/聊天窗）也优雅退出**，不再留孤儿 host 进程。

### 8.7.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；测试不启动总线/pet/GSV、不弹窗口（stderr 里的
`<-- pet.error …` 行就是 handler 的 `log.error` 证据 —— 即「只 log」分支也真的执行了）。

#### (a) `tests/test_integrate_quit.py` → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_integrate_quit.py
D-006d：pet.error user_quit → host 优雅退出（无总线/pet/GSV、无窗口）
================================================================
  PASS  test_missing_fields_do_not_stop
  PASS  test_other_fatal_error_keeps_running
  PASS  test_pet_error_branch_wired_in_on_message
  PASS  test_stop_is_idempotent
  PASS  test_user_quit_fatal_requests_stop
  PASS  test_user_quit_not_fatal_keeps_running
integrate quit tests: ALL PASS（6 项）
EXIT1=0
```

#### (b) `tests/test_ui_s6.py` 回归 → **仍 ALL PASS（43 项）**，EXIT=0（`host/integrate.py` 改动未破坏 UI 链路）

```text
$ .venv\Scripts\python.exe tests/test_ui_s6.py
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（43 项）
EXIT2=0
```

### 8.7.4 卡在哪 / 已知限制

1. **端到端「右键→退出→无孤儿」仍需用户真机验一次**（本任务不启动 pet/GSV，避免打扰用户正在跑的旧实例）：
   重开 `run.cmd` → pet 右键「退出」→ 预期 **pet 退 → host 同步退 → cmd 窗口结束、无残留 python**。
   我只证明了 host 侧分支判断 + `_on_message` 接线；`_request_stop` → `run()` 结束 → UI `_poll` 退 Qt 这条链路
   在 §8.6.3 的 `run()` 端到端单测里已覆盖（模拟 `_request_stop` 后 `run()` 正常返回、exit=0）。
2. **有意保守**：`user_quit` 但非 fatal、以及 `model_load_failed`/`graphics_crash` 等其它 fatal 错误**都不退 host**
   （降级=无 pet 纯文字仍可用）。若产品上希望「pet 真崩溃也退 host」，属另一条决策，请首脑裁决后再改。
3. 未改 `pet/**`：右键菜单/DPI 是 S2 的 D-029/D-032 范围；本任务只接 host 退出。

### 8.7.5 下一步

1. **用户真机验收（首脑安排）**：一次重开 `run.cmd` 把 D-029 整条验完 —— 右键菜单（DPI 150% 下可点、不穿透）
   → 「打开聊天窗」（连发两次 `pet.hit`）→ 「退出」→ **pet + host 都干净退出、无孤儿进程**。
2. 若右键「退出」后 host 仍挂着：把 `logs/run-*.log` 末尾发我（重点看有没有 `[host] pet 侧用户右键「退出」…→ host 同步优雅退出`）；
   若没有这行说明 pet 的 `pet.error` 没发出来或 fatal 字段不对，按 pet 侧（S2）查。
3. 之后等用户/首脑点头再开下一批（settings 6 页 / `tools/pack.py` 打包，用户说暂不发布可缓）；键盘热键绑定仍待排期。

---

已读真机反馈（深色模式/托盘）@ 2026-11-17 19:09，执行 D-006e（task-4）。

## 8.8 D-006e：深色模式下聊天窗输入文字/光标不可见（P0）+ 托盘图标诊断加固

> 真机反馈（用户 @19:06，实例 19:02 启动）：聊天窗**通了**（两条消息成功发送并收到回复）、DPI 修复/右键菜单**已验证可用**；
> 但暴露两条：① **P0 输入框看不见字、光标不闪**；② **托盘图标看不到**（`tray_available=True`、`show()` 未抛）。
> 根因 ①（首脑已查）：用户 Windows 是**深色模式**（`HKCU\…\Personalize\AppsUseLightTheme=0`、`SystemUsesLightTheme=0`），
> `_WINDOW_STYLE` 把 `#ChatInput`/`#ChatHistory` 背景写死 `#ffffff` 却**没写 `color`** → 文字/光标沿用深色主题的浅色 = **白底白字/白光标**、
> 看不见（链路本身是通的）。② 托盘 `tray_available=True` 但用户看不到：可能是 Win11 `^` 溢出区，也可能图标渲染/尺寸问题 → 加诊断 + 加固。
> TTS 不归本批（该实例启动时 GSV 未起 → `_prepare_tts()` 一次性失败、整会话降级；首脑已起 GSV，重启 app 即可出声，无需改代码）。
> **边界**：只写 `host/ui/chat.py`、`host/ui/tray.py`、`host/ui/app.py`、`tests/test_ui_s6.py`、本文件（只追加）；未动
> `shared/**`、`pet/**`、`host/integrate.py`、`resources/**`；未 pip install；未起/停 GSV；测试全程 **offscreen 不弹真窗口、不碰真托盘**。

### 8.8.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/chat.py`（P0 深色模式）** | ① `_WINDOW_STYLE` 给 `QTextEdit#ChatHistory` 与 `QTextEdit#ChatInput` 各加显式 `color: #243b55;`（白底不再配浅字）；② 新增模块级颜色常量 + `apply_explicit_text_palette()`：给控件设**显式 QPalette** 的 `Text=#243b55`（正文，**光标颜色跟随它**）、`Base=#ffffff`、`PlaceholderText=#9b7c8b`、`Highlight=#f4b8d3`、`HighlightedText=#243b55`；③ `ChatComposer.__init__` 与 `ChatWindow.history` 构造时各调一次。**布局/信号/行为语义零改动，只补颜色** | ✅ |
| 2 | **`host/ui/tray.py`（图标加固 + 诊断）** | ① `make_tray_icon()` 改**多尺寸**：16/24/32 各画一张 `QPixmap` 再 `QIcon.addPixmap()`（每档单独绘制，缩放不糊、`pixmap(16,16)` 也非空）；② `TrayController.show()` show 后打证据日志 `[ui] 托盘已 show：visible=%s iconNull=%s availableSizes=%s`，`isVisible()=False` 时 warning 提示「Win11 可能在任务栏 ^ 溢出区」；③ 新增 `icon` 属性（给 app 复用同一图标）。**菜单 4 项与信号语义一字未改** | ✅ |
| 3 | **`host/ui/app.py::run()`** | `tray.show()` 之后 `self.app.setWindowIcon(self.tray.icon)` + 一行日志 `iconNull`：聊天窗是普通窗口，**任务栏 / Alt+Tab 至少给用户一个入口**（托盘被收进 ^ 溢出区时也能找到窗口）。 | ✅ |
| 4 | **`tests/test_ui_s6.py`** | 新增 `test_dark_mode_chat_colors()`（5 项：样式含 `color` ×2、composer/history 显式 palette、**模拟深色平台**——构造前给 `QApplication` 设深色 palette，断言显式值不被覆盖且 `Text != #e8e8e8`，`finally` 还原）、`test_tray_icon_multi_size_and_diagnostics()`（5 项：availableSizes 含 16/24/32、pixmap16/32 非空、`tray.icon` 同款多尺寸、offscreen `show()` 降级不崩）、`run()` 端到端 +1 项 `ui_bridge_run_sets_app_window_icon`。**43 → 54 项** | ✅ |

### 8.8.2 接口变了什么

- **契约零改动**（`shared/**` 未动）、**上游零改动**（`pet/**`/`resources/**` 未动）、**`host/integrate.py` 未动**（TTS 不属本批）。
- `host/ui/**` 内部新增/变化：
  ```text
  host.ui.chat.TEXT_COLOR / BASE_COLOR / PLACEHOLDER_COLOR / HIGHLIGHT_COLOR / HIGHLIGHTED_TEXT_COLOR   # 新常量
  host.ui.chat.apply_explicit_text_palette(widget)      # 新：显式 QPalette（Text/Base/PlaceholderText/Highlight/HighlightedText）
  host.ui.tray.make_tray_icon()                          # 行为升级：多尺寸 16/24/32（签名不变）
  host.ui.tray.TrayController.icon -> QIcon              # 新属性：托盘同款图标
  host.ui.tray.TrayController._log_tray_state()          # 新：show() 的诊断日志
  host.ui.app.UiBridge.run()                             # 新增 app.setWindowIcon(托盘同款图标)
  ```
- **菜单项/菜单语义/聊天窗行为/启动可见不抢前台等全部不变**；只是颜色与图标诊断。

### 8.8.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；`QT_QPA_PLATFORM=offscreen`（**不弹真窗口**）；未启 GSV。

#### (a) `tests/test_ui_s6.py` → **ALL PASS（54 项，+11 新）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_ui_s6.py
S6 UI self-check（offscreen Qt + 无网络）
================================================================
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  tray_icon_available_sizes_multiple（availableSizes=[(16, 16), (24, 24), (32, 32)]）
  PASS  tray_icon_pixmap_16_not_null（pixmap16=16x16）
  PASS  tray_icon_pixmap_32_not_null（pixmap32=32x32）
  PASS  tray_controller_exposes_same_icon（iconSizes=[(16, 16), (24, 24), (32, 32)] tray_available=False）
  PASS  tray_show_offscreen_no_crash（tray_available=False（offscreen 无真托盘，降级分支））
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  mute_temp_dir_cleaned_after_test（repo 内临时目录 _s6-tmp/dd6fd84a4a55 已自清理）
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  chat_window_input_is_composer
  PASS  composer_preedit_event_marks_composing（preedit='ni'）
  PASS  composer_commit_event_clears_composing（commitString='你'）
  PASS  composer_composing_blocks_enter_even_if_ime_invisible（consumed=False signals=0 composing=True）
  PASS  composer_ime_visible_blocks_enter_without_preedit（consumed=False signals=0 composing=False）
  PASS  composer_focusout_clears_composing_then_enter_sends（focusOut 清组合态=True consumed=True signals=1）
  PASS  composer_ime_visible_default_returns_bool（offscreen inputMethod.isVisible()=False）
  PASS  chat_style_input_has_explicit_color（#ChatInput 段有显式 color（深色主题下不继承浅色字））
  PASS  chat_style_history_has_explicit_color（#ChatHistory 段有显式 color）
  PASS  composer_palette_explicit_light_theme（Text=#243b55 Base=#ffffff Placeholder=#9b7c8b（不符=[]））
  PASS  history_palette_explicit_light_theme（history Text=#243b55 Base=#ffffff（不符=[]））
  PASS  composer_palette_survives_dark_platform（深色平台下 Text=#243b55 Base=#ffffff（不符=[]））
  PASS  ui_bridge_run_starts_with_chat_visible（run() 后 chat.isVisible=True（启动即显示））
  PASS  ui_bridge_startup_does_not_steal_foreground（抢前台调用=[]；input.hasFocus=False（只 show/raise_，未调 activateWindow/AttachThreadInput））
  PASS  ui_bridge_run_sets_app_window_icon（app.windowIcon().isNull()=False（D-006e：托盘同一图标 → 任务栏/Alt+Tab 入口））
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
  PASS  ui_bridge_chat_visible_at_startup（visible=True）
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（54 项）
EXIT1=0
```

#### (b) `tests/test_integrate_quit.py` 回归 → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_integrate_quit.py
D-006d：pet.error user_quit → host 优雅退出（无总线/pet/GSV、无窗口）
================================================================
  PASS  test_missing_fields_do_not_stop
  PASS  test_other_fatal_error_keeps_running
  PASS  test_pet_error_branch_wired_in_on_message
  PASS  test_stop_is_idempotent
  PASS  test_user_quit_fatal_requests_stop
  PASS  test_user_quit_not_fatal_keeps_running
integrate quit tests: ALL PASS（6 项）
EXIT2=0
```

跑完 `app/_s6-tmp` 残留目录数 = 0；我创建的临时日志文件已删；**全程 offscreen，无真窗口/真托盘弹到用户屏幕，用户机器未被干扰**。

### 8.8.4 卡在哪 / 已知限制

1. **深色模式修复只能等真机确认**：测试是 offscreen + 模拟深色 palette（断言我们的显式值不被覆盖），真实 Windows 深色主题的渲染要用户重启后看
   —— 重点看「输入框里能看见打的中文 + 光标可见」。若仍看不见，请用户给**截图 + 是否深色模式**，我再查（可能性：输入法候选窗字体/颜色由系统管、与控件无关）。
2. **托盘图标仍可能被 Win11 收进 `^` 溢出区**（代码侧已知只能保证：图标多尺寸非空、show() 后打 `visible/iconNull/availableSizes` 证据）。
   重启后日志里应出现：`[ui] 托盘已 show：visible=True iconNull=False availableSizes=['16x16', '24x24', '32x32']`。
   若 `visible=False` 会打 warning 提示；即使托盘彻底找不到，**聊天窗任务栏图标（本次新增）** 也能点开窗口。
3. **「光标不闪」**：本次修的是「光标颜色跟随 palette Text（强制深色）」→ 至少在白底上**可见**；若用户系统关闭了「光标闪烁」设置，那是系统行为，不影响可见性。
4. **TTS 降级不归本批**：该实例启动时 GSV 未起 → 一次性失败导致整会话降级；首脑已起 GSV，**重启 app 即可出声**（集成层 `_prepare_tts` 无中途重试，属已知设计，不在本批改）。

### 8.8.5 下一步

1. **用户重启验收（首脑安排，马上可做）**：关掉旧实例 → 重开 `run.cmd` → 聊天窗出现（不抢前台）→ **点输入框打中文，能看到字与深色光标** → Enter 发送/收到回复；
   看托盘图标（若在 `^` 溢出区就拖出来固定）与**任务栏聊天窗图标**；TTS 应有声（GSV 已起）。
2. 若输入框仍看不见字：要用户**截图 + 输入法名称**，我按 §8.8.4-1 继续（下一批可考虑显式 font/字体族）。
3. 之后等用户/首脑点头再开下一批（settings 6 页 / `tools/pack.py`，用户说暂不发布可缓）；键盘热键绑定仍待排期。

---

已读真机反馈（Enter 换行）@ 2026-11-17 19:40，执行 D-006f（task-5）。

## 8.9 D-006f：Enter 变换行（IME 组合态卡死）→ 时间窗自愈 + 判定日志 + 测试

> 真机反馈（用户 @19:36，实例 19:32 启动、代码含 D-006e）：「**enter 是换行不是发送**」。
> 19:33:43 有一条消息成功发送（首条正常），之后 Enter 只换行 —— 符合「某 IME 在**同一焦点内**结束组合
> 却不发空 preedit/commit 事件 → `_composing` 永久 True」的卡死路径：D-006c 把「残留即自愈」删掉后，
> 该路径只剩 FocusOut 出口（只在失焦时清），于是每次 Enter 都被 `ime_composing()` 判「组合中」→ `return False`
> → QTextEdit 默认行为**插入换行**。本批给组合态加**时间窗自愈**（不改 OR 主判据方向）+ 发送路径清态 + 可诊断日志。
> **边界**：只写 `host/ui/chat.py`、`tests/test_ui_s6.py`、本文件（只追加）；未动 `shared/**`、`pet/**`、
> `host/voice/**`、`host/brain/**`、`host/integrate.py`、`resources/**`、`host/ui/app.py`；未 pip install；
> 未起 GSV；测试全程 offscreen 不弹真窗口。

### 8.9.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/chat.py`：时间窗自愈（D-006f）** | 新增模块常量 `IME_STALE_SECS = 1.5`；`ChatComposer` 新增 `_last_ime_event_ts`（在 `inputMethodEvent()` 与 eventFilter 的 `InputMethod` 分支都刷新）；新增 `_ime_state() -> (composing, imeVisible, stale)`：`_composing=True` 但距最近 IME 事件 **>1.5s** → 判陈旧、**清 `_composing`**、返回 composing=False/stale=True（debug 日志）。`ime_composing()` 改为 `composing or ime_visible`（**OR 主判据方向不变**）。真实组合中 IME 事件很密（每次按键/preedit 更新），不会误放行 | ✅ |
| 2 | `take_text()` 清组合态 | 发送路径取走文本后 `self._composing = False`（发送成功即组合终结；正常路径，不影响主判据） | ✅ |
| 3 | **Enter 判定可诊断日志** | Enter 分支打 `log.info("[ui] Enter 判定：composing=%s imeVisible=%s stale=%s → send/newline…")`（**INFO 级**，默认 `logs/run-*.log` 就落盘；用户再复现可直接看到原因）；发送路径保留 `on_user_text` 的「回车发送」log | ✅ |
| 4 | **`tests/test_ui_s6.py`** | 新增 `test_ime_stale_time_window()` 5 项：① 陈旧 `_composing`（>1.5s 无事件）→ `ime_composing()` False 且清态；② 新鲜事件（0.1s 前）→ 仍 True（真实组合不放行）；③ `take_text()` 后清态；④ 陈旧组合态下 Enter **emit submit_requested**（不再换行）；⑤ Enter 判定日志含 `stale=True → send` 与 `stale=False → newline`。另把 D-006c 三处「模拟真实组合」的测试补上新鲜时间戳（否则会被新时间窗判陈旧）。**54 → 59 项** | ✅ |

### 8.9.2 接口变了什么

- **契约 / 上游 / `host/ui/app.py`：零改动**；本批只动 `host/ui/chat.py`。
- 新增 `host.ui.chat.IME_STALE_SECS`（1.5s 阈值常量）；`ChatComposer._last_ime_event_ts`、`ChatComposer._ime_state()`。
- `ChatComposer.ime_composing()` 语义不变（**仍是 S1 的 OR**：`_composing` 或 `isVisible()`），只是 `_composing` 支路加了**时间窗自愈**；
  `take_text()` 多了「清组合态」副作用；每次 Enter 多一行 INFO 日志（判定原因）。无行为语义变化（发送/换行规则不变）。
- 新增/留档线程/契约均无变化；`host/ui/app.py`（D-006e 状态）、`host/integrate.py` 未动。

### 8.9.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；`QT_QPA_PLATFORM=offscreen`（**不弹真窗口**）；未启 GSV。

#### (a) `tests/test_ui_s6.py` → **ALL PASS（59 项，+5 新）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_ui_s6.py
S6 UI self-check（offscreen Qt + 无网络）
================================================================
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  tray_icon_available_sizes_multiple（availableSizes=[(16, 16), (24, 24), (32, 32)]）
  PASS  tray_icon_pixmap_16_not_null（pixmap16=16x16）
  PASS  tray_icon_pixmap_32_not_null（pixmap32=32x32）
  PASS  tray_controller_exposes_same_icon（iconSizes=[(16, 16), (24, 24), (32, 32)] tray_available=False）
  PASS  tray_show_offscreen_no_crash（tray_available=False（offscreen 无真托盘，降级分支））
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  mute_temp_dir_cleaned_after_test（repo 内临时目录 _s6-tmp/a9701f59dd5d 已自清理）
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  chat_window_input_is_composer
  PASS  composer_preedit_event_marks_composing（preedit='ni'）
  PASS  composer_commit_event_clears_composing（commitString='你'）
  PASS  composer_composing_blocks_enter_even_if_ime_invisible（consumed=False signals=0 composing=True）
  PASS  composer_ime_visible_blocks_enter_without_preedit（consumed=False signals=0 composing=False）
  PASS  composer_focusout_clears_composing_then_enter_sends（focusOut 清组合态=True consumed=True signals=1）
  PASS  composer_ime_visible_default_returns_bool（offscreen inputMethod.isVisible()=False）
  PASS  composer_stale_ime_composing_healed_by_time_window（staleSecs=1.5 composing=False）
  PASS  composer_fresh_ime_composing_not_stale（composing=True（事件 0.1s 前））
  PASS  composer_take_text_clears_composing（text='今天好累' composing=False）
  PASS  composer_enter_after_stale_composing_sends（consumed=True signals=1）
  PASS  enter_verdict_logged_send_and_newline（records=['[ui] Enter 判定：composing=False imeVisible=False stale=True → send', '[ui] Enter 判定：composing=True imeVisible=False stale=False → newline（IME 组合中，让给输入法）']）
  PASS  chat_style_input_has_explicit_color（#ChatInput 段有显式 color（深色主题下不继承浅色字））
  PASS  chat_style_history_has_explicit_color（#ChatHistory 段有显式 color）
  PASS  composer_palette_explicit_light_theme（Text=#243b55 Base=#ffffff Placeholder=#9b7c8b（不符=[]））
  PASS  history_palette_explicit_light_theme（history Text=#243b55 Base=#ffffff（不符=[]））
  PASS  composer_palette_survives_dark_platform（深色平台下 Text=#243b55 Base=#ffffff（不符=[]））
  PASS  ui_bridge_run_starts_with_chat_visible（run() 后 chat.isVisible=True（启动即显示））
  PASS  ui_bridge_startup_does_not_steal_foreground（抢前台调用=[]；input.hasFocus=False（只 show/raise_，未调 activateWindow/AttachThreadInput））
  PASS  ui_bridge_run_sets_app_window_icon（app.windowIcon().isNull()=False（D-006e：托盘同一图标 → 任务栏/Alt+Tab 入口））
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
  PASS  ui_bridge_chat_visible_at_startup（visible=True）
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（59 项）
EXIT1=0
```

**关键证据**（上面 `enter_verdict_logged_send_and_newline` 的 detail 就是新日志原样）：
陈旧组合态 `stale=True → send`（自愈后发送），新鲜组合态 `stale=False → newline`（真实组合仍让给输入法）。

#### (b) `tests/test_integrate_quit.py` 回归 → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_integrate_quit.py
integrate quit tests: ALL PASS（6 项）
EXIT2=0
```

跑完 `app/_s6-tmp` 残留目录数 = 0；临时日志文件已删；**全程 offscreen，无真窗口弹到用户屏幕**。

### 8.9.4 卡在哪 / 已知限制

1. **真机 IME 行为只能靠重启复测 + 日志定位**（我们无法在本机复现用户 IME）。用户重启后若 Enter 仍换行，
   请把 `logs/run-*.log` 里的 `[ui] Enter 判定：…` 行发我，按三种情况区分：
   - `stale=True → send`：时间窗自愈生效，消息应已发出；
   - `composing=True stale=False → newline` 且用户确认**没在打拼音**：说明 IME 事件仍在刷新组合态（或正好在组合中），需另一条判据；
   - **`imeVisible=True` 长期为 True → newline**：这是 `QInputMethod.isVisible()` 卡住（D-006c 的第二判据一直成立），
     **时间窗只治 `_composing`，治不了它** —— 属已知残余风险；真机若如此，需首脑裁决给 `isVisible` 也加时间窗/只在 preedit 期间信任（本批按要求不动 OR 方向）。
2. **时间窗 1.5s 的理论误判**：若用户真实组合中「停手想选择候选」超过 1.5s 且期间无任何 IME 事件，再按 Enter 会被判陈旧 →
   发送已上屏文本（未上屏 preedit 不在文档里，不会把拼音发出去；上屏后 Enter 发送本身是期望行为）。候选窗操作会产生 IME 事件，实际风险低，如实记录。
3. **Enter 若显示 `→ send` 但实际仍换行**：说明事件在别处被吞（QShortcut/输入法层/按键映射），需要用户环境信息再查；本批只补了判定日志，未动发送链（`submit_requested → submit_text → on_user_text` 未改）。
4. 本批未动 `host/ui/app.py`（D-006e 状态）、`host/integrate.py`；语音口癖（S7）/ pet 缩放拖动（S2）不归本批。

### 8.9.5 下一步

1. **用户重启复测（首脑安排，马上可做）**：重开 `run.cmd` → 点输入框 → 中文输入（**连续发 2–3 条**）→ 每次 Enter 都应**发送**；
   若仍换行，把 `logs/run-*.log` 里 `[ui] Enter 判定：` 那份行 + 输入法名称发我。
2. 我按日志判定：若 `imeVisible` 卡住 → 提「isVisible 时间窗」补丁等首脑点头；若 `stale=True` 仍换行 → 查事件是否被别处吞。
3. 之后等用户/首脑点头再开下一批（settings 6 页 / `tools/pack.py`，用户说暂不发布可缓）；键盘热键绑定仍待排期。

---

已读真机日志（imeVisible 卡死）@ 2026-11-17 19:58，执行 D-006h（task-7）。

## 8.10 D-006h：真机日志证实 `imeVisible` 卡死 → 把 `isVisible()` 降级为**诊断**（Enter 只认 `_composing` + 时间窗）

> **真机新证据**（用户 @19:50，实例 19:47 启动，代码含 D-006f）：`logs/run-20261117-194752.log` @19:50:07：
> `[ui.chat] [ui] Enter 判定：composing=False imeVisible=True stale=False → newline（IME 组合中，让给输入法）`
> —— 用户没在组合时 `QInputMethod.isVisible()` 也报 True，正是 §8.9.4-1 预警的「isVisible 卡死」，时间窗只治 `_composing`、治不了它 → Enter 被永久换行。
> **首脑裁决（有证据，不再猜）**：把 `isVisible()` 从 Enter 拦截判据里**彻底降级为只写诊断日志、不参与决策**；
> 真实组合由 `_composing`（preedit/commit 事件直连）+ 1.5s 时间窗覆盖（D-006f）；Qt 文档也说明 `isVisible()` 主要给虚拟键盘路径用，Windows 原生 IME 不可靠。
> **边界**：只写 `host/ui/chat.py`、`tests/test_ui_s6.py`、本文件（只追加）；未动 `shared/**`、`pet/**`、`host/voice/**`、
> `host/brain/**`、`host/integrate.py`、`host/ui/app.py`、`resources/**`；未 pip install；未起 GSV；测试全程 offscreen 不弹真窗口。

### 8.10.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/ui/chat.py::ime_composing()`** | 返回值**只看 `_composing`（含 D-006f 1.5s 时间窗自愈）**，不再 `or ime_visible`；`_ime_state()` 仍返回 `ime_visible`（供 Enter 判定日志诊断）；`_ime_visible()` 保留但 docstring 明确「只作诊断字段、不参与决策」并附真机证据；类 docstring 同步改写（D-006h 定稿说明） | ✅ |
| 2 | **Enter 分支** | 拦截条件 `if composing or ime_visible:` → **`if composing:`**；日志格式不变（仍含 `imeVisible=%s` 诊断字段），三元场景都有日志；代码注释直接引用真机证据行，防止以后再把 `isVisible` 拉回决策 | ✅ |
| 3 | **`tests/test_ui_s6.py`** | ① 删旧断言 `composer_ime_visible_blocks_enter_without_preedit`（旧「无 preedit + IME 可见 → 不发送」语义）；② **新增真机回放** `composer_ime_visible_stuck_still_sends`：`_composing=False` + `_ime_visible()=True` → `ime_composing()` False、Enter **发送**；③ 日志测试加第三场景（`composing=False imeVisible=True → send`）+ 新断言 `enter_verdict_logs_ime_visible_but_sends`；④ 时间窗 5 条断言全部保留。**59 → 60 项** | ✅ |

### 8.10.2 接口变了什么

- **契约 / 上游 / `host/ui/app.py` / `host/integrate.py`：零改动**；本批只动 `host/ui/chat.py` + 测试 + 本文件。
- `ChatComposer.ime_composing()` 决策面收窄：**只认 `_composing`**（含时间窗自愈）；`QInputMethod.isVisible()` 仅进 Enter 判定日志。
- 返回类型/签名不变；`_ime_state()` 三元组不变（第 2 项仍为 `ime_visible`，只是不再参与 `ime_composing()` 决策）；
  Enter 判定日志格式不变（`composing=… imeVisible=… stale=… → send/newline…`），`logs/run-*.log` 字段保持向后可读。
- 用户可见行为变化：真实机「isVisible 卡 True」时 Enter 恢复**发送**；真实组合（有 preedit 事件）仍让给输入法。

### 8.10.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；`QT_QPA_PLATFORM=offscreen`（**不弹真窗口**）；未启 GSV。

#### (a) `tests/test_ui_s6.py` → **ALL PASS（60 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_ui_s6.py
S6 UI self-check（offscreen Qt + 无网络）
================================================================
  PASS  chat_window_min_width_ge_420（minimumWidth=460）
  PASS  chat_empty_input_rejected
  PASS  chat_submit_emits_and_echoes（signals=['今天好累']）
  PASS  chat_history_has_user_line（history='你：今天好累'）
  PASS  chat_stream_append_current_bubble（history='你：今天好累\n仓田真白：嗯……\n'）
  PASS  chat_interrupt_signal_from_button
  PASS  chat_close_hides_to_tray_not_quit（visible=False closed=1）
  PASS  tray_menu_has_four_items（labels=[…4 项…]）
  PASS  tray_menu_items_exact（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_actions_emit_expected_signals（events=[('pet', False), ('pet', True), ('mute', True), ('mute', False), ('open_chat',), ('quit',)]）
  PASS  tray_sync_state_no_spurious_signal
  PASS  tray_icon_available_sizes_multiple（availableSizes=[(16, 16), (24, 24), (32, 32)]）
  PASS  tray_icon_pixmap_16_not_null（pixmap16=16x16）
  PASS  tray_icon_pixmap_32_not_null（pixmap32=32x32）
  PASS  tray_controller_exposes_same_icon（iconSizes=[(16, 16), (24, 24), (32, 32)] tray_available=False）
  PASS  tray_show_offscreen_no_crash（tray_available=False（offscreen 无真托盘，降级分支））
  PASS  mute_cfg_runtime_changed（before=False after=True）
  PASS  mute_applied_to_backend_and_player（backend.mute=True player.mute=True）
  PASS  mute_does_not_write_config_file（config.json 未变）
  PASS  mute_off_runtime_changed
  PASS  mute_temp_dir_cleaned_after_test（repo 内临时目录 _s6-tmp/ddee5022a626 已自清理）
  PASS  player_muted_null_sink（muted=True silent=True frames=2）
  PASS  ui_bridge_delta_to_chat_window（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  ui_bridge_turn_done_actions_note（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  PASS  composer_is_textedit_not_lineedit（type=ChatComposer）
  PASS  composer_enter_sends
  PASS  composer_shift_enter_is_newline_not_send
  PASS  composer_ctrl_enter_sends
  PASS  composer_viewport_eventfilter_also_handles_enter（signals=3）
  PASS  composer_ime_inputmethod_event_not_swallowed
  PASS  composer_enter_during_ime_composition_not_sent
  PASS  chat_window_input_is_composer
  PASS  composer_preedit_event_marks_composing（preedit='ni'）
  PASS  composer_commit_event_clears_composing（commitString='你'）
  PASS  composer_composing_blocks_enter_even_if_ime_invisible（consumed=False signals=0 composing=True）
  PASS  composer_ime_visible_stuck_still_sends（ime_composing=False consumed=True signals=1（回放真机：composing=False imeVisible=True → 旧代码 newline））
  PASS  composer_focusout_clears_composing_then_enter_sends（focusOut 清组合态=True consumed=True signals=2）
  PASS  composer_ime_visible_default_returns_bool（offscreen inputMethod.isVisible()=False（仅诊断，不参与 Enter 决策））
  PASS  composer_stale_ime_composing_healed_by_time_window（staleSecs=1.5 composing=False）
  PASS  composer_fresh_ime_composing_not_stale（composing=True（事件 0.1s 前））
  PASS  composer_take_text_clears_composing（text='今天好累' composing=False）
  PASS  composer_enter_after_stale_composing_sends（consumed=True signals=1）
  PASS  enter_verdict_logged_send_and_newline（records=['[ui] Enter 判定：composing=False imeVisible=False stale=True → send', '[ui] Enter 判定：composing=True imeVisible=False stale=False → newline（IME 组合中，让给输入法）', '[ui] Enter 判定：composing=False imeVisible=True stale=False → send']）
  PASS  enter_verdict_logs_ime_visible_but_sends（records=['[ui] Enter 判定：composing=False imeVisible=False stale=True → send', '[ui] Enter 判定：composing=True imeVisible=False stale=False → newline（IME 组合中，让给输入法）', '[ui] Enter 判定：composing=False imeVisible=True stale=False → send']）
  PASS  chat_style_input_has_explicit_color（#ChatInput 段有显式 color（深色主题下不继承浅色字））
  PASS  chat_style_history_has_explicit_color（#ChatHistory 段有显式 color）
  PASS  composer_palette_explicit_light_theme（Text=#243b55 Base=#ffffff Placeholder=#9b7c8b（不符=[]））
  PASS  history_palette_explicit_light_theme（history Text=#243b55 Base=#ffffff（不符=[]））
  PASS  composer_palette_survives_dark_platform（深色平台下 Text=#243b55 Base=#ffffff（不符=[]））
  PASS  ui_bridge_run_starts_with_chat_visible（run() 后 chat.isVisible=True（启动即显示））
  PASS  ui_bridge_startup_does_not_steal_foreground（抢前台调用=[]；input.hasFocus=False（只 show/raise_，未调 activateWindow/AttachThreadInput））
  PASS  ui_bridge_run_sets_app_window_icon（app.windowIcon().isNull()=False（D-006e：托盘同一图标 → 任务栏/Alt+Tab 入口））
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
  PASS  ui_bridge_chat_visible_at_startup（visible=True）
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
----------------------------------------------------------------
ui tests: ALL PASS（60 项）
EXIT1=0
```

**关键证据**：从今以后真机 `composing=False imeVisible=True`（真机日志 @19:50:07 的原样组合）会走 **`→ send`**
（新日志原样：`[ui] Enter 判定：composing=False imeVisible=True stale=False → send`），不再 newline。

#### (b) `tests/test_integrate_quit.py` 回归 → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe tests/test_integrate_quit.py
integrate quit tests: ALL PASS（6 项）
EXIT2=0
```

跑完 `app/_s6-tmp` 残留目录数 = 0；临时日志文件已删；**全程 offscreen，无真窗口弹到用户屏幕**。

### 8.10.4 卡在哪 / 已知限制

1. **真机仍未复测**：本次是「回放真机日志场景」的单测（`composing=False imeVisible=True → send`），真实 Windows IME 的 Enter 行为要用户重启后看；
   若重启后仍换行，把新的 `[ui] Enter 判定：` 行发我 —— 新代码下不会再出现 `imeVisible=True → newline`，只可能是 `composing=True stale=False → newline`（真实 preedit 中）或事件被别处吞。
2. **判据收窄的理论风险（如实说）**：若某 IME **完全不发** `InputMethod` preedit 事件、只有候选窗可见，则组合中按 Enter 会被当发送
   （可能把已上屏内容发出；未上屏 preedit 不在文档里）。权衡：真机 `isVisible()` 长期 True 已经造成「Enter 永久换行」这一 P0，更伤；
   preedit/commit 事件是 Qt 文本输入的标准路径，Windows 原生 IME 正常工作会发。若真机再遇「组合中 Enter 被发送」（现象：打拼音按 Enter 直接把已上屏内容发出/拼音没上屏），再开新决策（例如用 `commitString` 观测 + 短确认窗），不猜方向。
3. **`_ime_visible()` 仍保留在代码里但只作日志**（docstring/注释已写死 + 引用真机证据），以后不要再拿它参与 Enter 决策。
4. 本批未动 `host/ui/app.py`、`host/integrate.py`；S2 的气泡位置/拖动、S7 的语音连播不归本批。

### 8.10.5 下一步

1. **等用户一次重启验全部（首脑安排）**：聊天窗可见不抢前台 → 深色模式能看见字/光标 → 中文输入 Enter **发送**（连发 2–3 条）→ 托盘图标/任务栏图标 → 右键菜单「打开聊天窗」/「退出」→ pet+host 干净退出无孤儿 → TTS 有声（GSV 已起）。
2. 若 Enter 仍异常：发我新的 `[ui] Enter 判定：` 行；若出现 `composing=True stale=False → newline` 而用户确实没在打拼音，再查 IME 事件流（可能需要记录 InputMethod 事件次数/时间）。
3. 之后等用户/首脑点头再开下一批（settings 6 页 / `tools/pack.py`，用户说暂不发布可缓）；键盘热键绑定仍待排期。

---

已读 D-006j/D-006m（同步）@ 2026-11-18 00:21，执行 task-9。

## 8.11 D-006j（task-9）：气泡/动作/表情与语音**同时刻**出现（SpeakStart 同批；SpeakEnd 回 idle）

> **用户需求**（@ 2026-11-17 20:20）：「啊聊天框里的可以提前出现，但是**气泡和语音还是一起出现吧**」；
> 首脑扩展：「**动作和表情也要和气泡、语音同步**」。
> **真机现状**：流式 delta 每块都刷 `pet.bubble append`（真机日志 20:18:03），气泡远早于语音开播。
> **本批方案**：聊天窗文本**保持**流式提前（`_echo` 一字未动）；**有语音预期**（
> `_tts_enabled and _tts_ready and tts is not None`，与 `_speak_or_skip` 同一判定）时：
> 流式期**不发** `pet.bubble`、动作 delta 先**暂存** → `SpeakStart`（第一帧音频真正进
> OutputStream）时一次性发 **动作 → 表情 → 气泡**（同一批、同一 trace）→ `SpeakEnd`
> （含 `interrupted=True`）后发 `pet.action(idle01, source="system")` 回待机（幂等一次）。
> 无语音 / 语音被 policy 跳过（无 `SpeakStart`）→ 回放旧行为（流式 append + 收尾 replace +
> 收尾发情绪/动作，消息不丢）。
>
> **边界**：只写 `host/integrate.py`、`tests/test_bubble_sync.py`（新建）、本文件（只追加）；
> 未动 `shared/**`、`pet/**`、`host/voice/**`、`host/ui/**`、`host/brain/**`、`resources/**`；
> 未 pip install；未起/停 GSV；测试用 fake brain/tts/server 驱动，不启动总线/pet/TTS、
> 不弹窗、不联网、不开声卡。

### 8.11.1 做了什么

| # | 文件 / 事项 | 内容 | 状态 |
|---|---|---|---|
| 1 | **`host/integrate.py::_run_turn`** 流式分支 | 有语音预期：`_echo(delta)` 照旧（聊天窗提前），但**不再发** `pet.bubble(append)`；`kind=="action"` 的动作 delta 也**暂存**（`_sync["deferred_actions"]`）不提前发。无语音：回放旧行为（`append` + 动作在流式期发） | ✅ |
| 2 | **`host/integrate.py::_sync_on_speak_start()`**（由 `_tts_event_loop` 的 `SpeakStart` 调用） | 语音真正开播**同一刻**一次性发：**a) `contracts.pet_action(..., source="system")`**（emotion 包 refine 后的 `motion_tags[0]`；没有则用暂存动作；**已发过则不重复**）→ **b) `pet.emotion`**（本回合 emotion 包；无信号按 D-007 不发）→ **c) `pet.bubble(mode="replace", text=最终干净文本, ttl, trace)`**；log 一行 `[sync] SpeakStart 同步发 action/emotion/bubble（action=… emotion=…）` + `[bubble] 与语音同步出气泡（SpeakStart）` | ✅ |
| 3 | **SpeakEnd（含 interrupted）** | `_sync_on_speak_end()`：本回合**发过动作**才发 `pet.action(tag="idle01", source="system")` 回待机（没动作不发 idle，免得白打断 S2 表情保持）；log `[sync] SpeakEnd 回 idle（0.0s 后）`；幂等标记：重复 `SpeakEnd` 只回 1 次 | ✅ |
| 4 | **兜底（没有 SpeakStart）** | `_speak_or_skip()` / `_speak_reply()` 改为**返回真正送入播放的段数**；有语音预期但 `spoke==0` 且没开播 → `_emit_turn_fallback()` 回放旧行为：**动作（暂存的）→ 终稿气泡 replace → 情绪**（policy 跳过 / 开播前打断 / speak 异常都不丢消息） | ✅ |
| 5 | **无语音路径** | TTS 未就绪 / `--no-tts` / 本回合 outcome≠ok：流式 `append` + 收尾 `replace` + 收尾发情绪/动作，**与旧行为一致**；不发明 idle | ✅ |
| 6 | **`tests/test_bubble_sync.py`（新建）** | 7 项：① 有语音同步（流式期 0 气泡、`action→emotion→bubble` 顺序、同 trace、SpeakEnd 回 idle）；② 无语音（TTS 未就绪）；③ 无语音（`--no-tts`）；④ policy 跳过兜底；⑤ 重复 SpeakStart/SpeakEnd 幂等；⑥ 打断（interrupted）；⑦ handler 级：已发过动作不重发 / 无动作不回 idle / **陈旧 SpeakStart 不抢发**。有语音场景里同时断言**聊天窗文本仍提前出现** | ✅ |

### 8.11.2 行为对照（改前 → 改后）

| 场景 | 改前 | 改后（D-006j/task-9） |
|---|---|---|
| 聊天窗文本 | 流式提前（`_echo`） | **不变**（仍提前，用户明确要求保留） |
| 气泡（有语音） | 流式 delta 每块 `append` → 收尾 `replace`（远早于语音） | **流式期不发**；`SpeakStart` 时 1 条 `replace`（最终干净文本）**与语音开播同一刻** |
| 动作 / 表情（有语音） | 动作 delta 流式期发、情绪收尾发（都早于语音） | 与气泡同批：**动作 → 表情** 在 `SpeakStart` 同刻发 |
| 说完之后 | 动作/表情保持末帧 | `SpeakEnd`（含打断）→ `idle01` 回待机（发过动作才发，幂等一次） |
| 无语音 / policy 跳过 | 旧行为 | **旧行为**（append→replace、收尾发情绪/动作；兜底保证气泡照常出） |
| SpeakStart 重复 | 无（原来只 log） | 幂等：不刷第二条气泡、不重发动作/情绪 |
| trace | 每轮一个 trace | 同步三条 + idle **同一 trace**（可回执） |

### 8.11.3 自证输出（原样日志）

环境：`D:\mashiro dsh\.venv\Scripts\python.exe`；不启总线/pet/GSV、不弹窗、不联网（fake brain/tts/server 驱动）。

#### (a) `tests/test_bubble_sync.py` 新建 → **ALL PASS（7 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_bubble_sync.py
D-006j/task-9：气泡/动作/表情与语音同时刻出现（无总线/无 pet/无 GSV、无窗口、不联网）
================================================================
  PASS  test_interrupted_speakeend_keeps_bubble_and_idles
  PASS  test_no_tts_switch_keeps_append_and_final_replace
  PASS  test_no_voice_keeps_append_and_final_replace
  PASS  test_policy_skip_falls_back_to_closeout_bubble
  PASS  test_speak_handlers_idempotent_and_no_duplicate_action
  PASS  test_speakstart_duplicated_does_not_refresh_bubble
  PASS  test_voice_path_syncs_action_emotion_bubble_on_speakstart
----------------------------------------------------------------
bubble sync tests: ALL PASS（7 项）
EXIT=0
```

**关键证据 ①：有语音路径 —— 流式期 0 气泡；`SpeakStart` 同刻 动作→表情→气泡；`SpeakEnd` 回 idle**（原样摘录）：

```text
[sync] 本回合有语音预期 → 流式期不刷气泡；动作/表情/气泡等 SpeakStart 同刻发（trace=eb29a529）
[voice] SpeakStart utterance=b9cb4a2b（开始出声 → 已暂停常听防自听）
[sync] 动作 → pet.action tag='smile01' source=system via=speakstart trace=eb29a529
[bubble] 与语音同步出气泡（SpeakStart）4 字 trace=eb29a529：'今天好累'
[sync] SpeakStart 同步发 action/emotion/bubble（action=smile01 emotion=happy(intensity=70 motions=[] expressions=['smile01'] fx='hop')）
[voice] 本轮语音结束：speak 1/1 句，pet.lip 共 0 帧，SpeakEnd interrupted=-（trace=eb29a529）
[voice] SpeakEnd utterance=b9cb4a2b interrupted=False played=0.05s
[sync] SpeakEnd 回 idle（0.0s 后）tag=idle01 source=system interrupted=False trace=eb29a529
```

**关键证据 ②：没有 SpeakStart（policy 跳过）→ 收尾兜底，动作/气泡/情绪都不丢**（原样摘录）：

```text
[sync] 本回合有语音预期 → 流式期不刷气泡；动作/表情/气泡等 SpeakStart 同刻发（trace=8e44481d）
[voice] 本轮语音结束：speak 0/1 句，pet.lip 共 0 帧，SpeakEnd interrupted=-（trace=8e44481d）
[turn #1] 有语音预期但没有 SpeakStart（policy 跳过/开播前打断）→ 收尾兜底发 动作/气泡/情绪（回放旧行为，trace=8e44481d）
[sync] 动作 → pet.action tag='smile01' source=text via=fallback trace=8e44481d
```

**关键证据 ③：打断（`SpeakEnd.interrupted=True`）→ 气泡保留 + idle 仍恰好 1 条**（原样摘录）：

```text
[voice] SpeakEnd utterance=f384533a interrupted=True played=0.05s
[sync] SpeakEnd 回 idle（0.0s 后）tag=idle01 source=system interrupted=True trace=5dc4c39f
```

**关键证据 ④：重复 `SpeakStart`/`SpeakEnd` 幂等**（同一轮 `SpeakStart` 来了 3 次，同步批只发 1 次、idle 只回 1 次；原样摘录）：

```text
[sync] 本回合有语音预期 → 流式期不刷气泡；动作/表情/气泡等 SpeakStart 同刻发（trace=6fae8430）
[voice] SpeakStart utterance=077461b0（开始出声 → 已暂停常听防自听）
[sync] 动作 → pet.action tag='smile01' source=system via=speakstart trace=6fae8430
[bubble] 与语音同步出气泡（SpeakStart）4 字 trace=6fae8430：'今天好累'
[sync] SpeakStart 同步发 action/emotion/bubble（action=smile01 emotion=happy(intensity=70 motions=[] expressions=['smile01'] fx='hop')）
[voice] SpeakStart utterance=077461b0（开始出声 → 已暂停常听防自听）
[voice] SpeakStart utterance=077461b0（开始出声 → 已暂停常听防自听）
[voice] 本轮语音结束：speak 1/1 句，pet.lip 共 0 帧，SpeakEnd interrupted=-（trace=6fae8430）
[voice] SpeakEnd utterance=077461b0 interrupted=False played=0.05s
[sync] SpeakEnd 回 idle（0.0s 后）tag=idle01 source=system interrupted=False trace=6fae8430
[voice] SpeakEnd utterance=077461b0 interrupted=False played=0.05s
[voice] SpeakEnd utterance=077461b0 interrupted=False played=0.05s
```

#### (b) `tests/test_integrate_quit.py` 回归 → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_integrate_quit.py
  PASS  test_missing_fields_do_not_stop
  PASS  test_other_fatal_error_keeps_running
  PASS  test_pet_error_branch_wired_in_on_message
  PASS  test_stop_is_idempotent
  PASS  test_user_quit_fatal_requests_stop
  PASS  test_user_quit_not_fatal_keeps_running
integrate quit tests: ALL PASS（6 项）
EXIT=0
```

#### (c) `tests/test_ui_s6.py` 回归（offscreen）→ **ALL PASS（60 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_ui_s6.py
  …（前 54 项略：聊天窗/托盘/静音/播放器/IME/颜色/启动可见等既有项，全部 PASS）…
  PASS  ui_bridge_startup_does_not_take_active_window（activeWindow=用户当前窗口；input.hasFocus=False；抢前台调用=[]）
  PASS  ui_bridge_startup_show_source_only_show_raise（show_visible_without_focus() 只调 show()/raise_()（无 activateWindow/抢前台））
  PASS  ui_bridge_open_chat_shows_and_focuses（visible=True inputFocus=True；抢前台调用=['activateWindow', 'AttachThreadInput']）
  PASS  pet_single_hit_does_not_open_chat
  PASS  pet_double_click_opens_chat（events=[{'k': 'open_chat', 'reason': 'pet_double_click'}]）
  PASS  loopbridge_async_thread_and_mailbox（value=7 drained=[{'k': 'delta', 'text': '流式'}]）
ui tests: ALL PASS（60 项）
EXIT=0
```

#### (d) `tests/test_brain_s4.py` 回归（D-043 刚改过）→ **ALL PASS**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_brain_s4.py
  …（S4 全量单项）…
  PASS  test_vocab_empty_when_no_model_and_no_prompt
  PASS  test_vocab_moc3_uses_real_names
  PASS  test_vocab_uses_motion_groups_verbatim
brain tests: ALL PASS
EXIT=0
```

#### (e) 额外回归：`tests/test_voice_gsv_s3b.py`（本批改了 `_speak_reply` 返回段数）→ **ALL PASS（63 条）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_voice_gsv_s3b.py
  PASS  test_tts_backend_protocol_and_frozen_signature（518 ms）
  PASS  test_tts_text_ellipsis_and_stutter（0 ms）
  PASS  test_tts_text_kamo_cap_and_fallback（0 ms）
  PASS  test_tts_text_switch_and_leading_fillers（0 ms）
  PASS  test_viseme_allocate_chunk_visemes_ported（0 ms）
  PASS  test_viseme_closed_mbp_small_but_not_constant（0 ms）
  PASS  test_viseme_emit_level_peak_hold_ported（0 ms）
  PASS  test_viseme_poses_match_bandoripet_table（0 ms）
  PASS  test_viseme_stop_condition_ported（0 ms）
  PASS  test_viseme_text_fallback_neutral_from_audio（0 ms）
  PASS  test_viseme_text_mapping_ported（0 ms）
voice S3b tests: ALL PASS（63 条）
EXIT=0
```

跑完 `app/_s6-tmp` 残留目录数 = 0、无 `.s4-tests` 残留；未起/停 GSV、未弹真窗口、无残留进程。

### 8.11.4 卡在哪 / 已知限制

1. **v1 气泡显示整段回复文本**（不是逐句滚动）：用户若要「语音说哪句、气泡就显哪句」，需要给 S3b player 加逐段事件（本轮按首脑裁决不做，v1 只要「同时出现」）。
2. **逐句旧模式**（`voice.continuous_playback=False` 或 `voice.playback_mode=sequential`）每句都会来一条 `SpeakStart/SpeakEnd`：气泡/动作/表情由首条 `SpeakStart` 同步发（幂等），`idle` 以首条 `SpeakEnd` 为准（幂等一次）——默认 `hybrid` 整段只有一条 `SpeakStart/SpeakEnd`，不受影响。
3. **真机未复测**：本批是单测级自证（fake brain/tts/server，无总线/pet/GSV）。需用户重启 `run.cmd` 看：聊天窗文本先流式 → **气泡与语音同时出现 + 动作/表情同刻** → 说完动作回 `idle01` 待机。若仍有提前/滞后，把 `logs/run-*.log` 里 `[sync]` / `[voice] SpeakStart` / `[voice] SpeakEnd` 行发我。
4. **交叉轮次边界**（保守取舍）：上一回合的 `SpeakEnd` 若在下一回合已开始后才从事件队列被处理（只有毫秒级内连发两条才可能），新回合 `_sync` 已重置 → 那一次 idle 不补发（不会误发到新回合，安全侧偏保守）。
5. **无动作的回合不回 idle**：没发过 `pet.action` 时发 `idle01` 只会白打断 S2 的表情保持，所以刻意不发；若用户希望「每轮说完都回 idle」，下一轮再议。

### 8.11.5 下一步

1. **用户重启复测（首脑安排）**：发一条会出声的对话 → 观察「聊天窗文本先流式出现 → 气泡与语音同时出现、动作/表情同刻 → 说完动作回待机」；再试打断（播放中说下一句）确认气泡保留、不崩。
2. 若用户要「逐句同步（语音说哪句气泡显哪句）」→ 需要 player 逐段事件 + player/bubble 侧改动（下一轮，不在本批范围）。
3. 之后等用户/首脑点头再开下一批（settings 6 页 / `tools/pack.py` 可缓；键盘热键绑定仍待排期）。

---

## 8.12 D-006n（task-11）：TTS 晚到自愈 + 动作末帧余量 + 无语音动作兜底 + 气泡时长对齐语音 + 回待机恢复 smile01

> **回执：已读 D-006n（TTS 自愈/气泡对齐/待机表情）@ 17:05，执行 task-11**
>
> 真机起因（用户 @ 2026-11-19 16:41/16:54）：
> ① `logs/run-20261119-163525.log`：16:35:31 起 TTS `prepare` 连不上 9880 → 整会话降级只出文字；
> 1 分钟后 GSV 已就绪，但 host `_prepare_tts` 只尝试一次 → **晚到就整会话哑巴，只能重启**。
> ② 气泡固定 6s ttl：语音长于 6s 气泡先消失、短于 6s 又拖尾 → 气泡时长没和语音对齐。
> ③ 动作结束回 idle 时需要恢复常态表情（无附加表情 → smile01；有附加表情 → 一直保持到下一轮被清除/替换）。

### 8.12.1 做了什么（`host/integrate.py`，D-006n）

| # | 需求 | 落地 | 状态 |
|---|---|---|---|
| ① | **TTS 晚到自愈**（用户不用重启） | `_prepare_tts()` 拆成「构造后端一次 + 每次尝试一次 prepare」并返回 bool；`run()` 在启动 prepare 失败后起后台 `_tts_retry_loop`：每 15s 重试、最多 20 次（≈5 分钟）；成功 → `_tts_ready=True` + `[voice] TTS 已就绪（重试第 N 次，等待 X s）→ 语音恢复`；`_speak_or_skip()` 未就绪时先按需尝试一次（节流 ≥10s/次），成功则本轮直接出声；重试循环随 `run()` 收尾 cancel，异常只 log 不崩 | ✅ |
| ② | **动作末帧余量** | `SpeakEnd`（含 interrupted）后先等 `cfg.get("pet.action_tail_ms", 400)` ms 再发 `idle01`，日志带实际延迟 `[sync] SpeakEnd 回 idle（0.4s 后）…` | ✅ |
| ③ | **无语音回合动作兜底** | 本回合发过 `pet.action` 但没有 `SpeakStart`（TTS 未就绪/被跳过/`--no-tts`/开播前打断）→ 收尾延迟 `pet.voiceless_idle_ms`（缺省 800ms）发 `idle01`（后台任务 + 回合号/`speak_started`/`idle_sent` 三重幂等）；**没动作的回合不发** | ✅ |
| ④ | **气泡时长对齐语音** | `SpeakStart` 气泡 ttl=`ui.bubble_sync_ttl_ms`（30000ms，朗读期间不消失）；`SpeakEnd`（含 interrupted）再发一条**同文本** `pet.bubble(mode="replace", ttl_ms=ui.bubble_after_speech_ms=1200)` → 气泡时长≈语音时长；无语音旧路径 ttl 仍默认 `ui.bubble_ttl_ms`=6000 | ✅ |
| ⑤ | **回待机恢复常态表情** | `idle01` 后：本回合 `emotion["expression_tags"]` 为空 → 再延迟约 400ms 发 `pet.expression(name="smile01")`（`hold_ms` 省略 = 持久）；有附加表情 → **host 不发覆盖**，pet 端持久保持。日志 `[sync] 无附加表情 → 回待机恢复 smile01` / `[sync] 有附加表情 X → 保持` | ✅ |

依赖说明：⑤「有附加表情保持」依赖首脑同批修的 `pet/bridge.py::_handle_action`（`source=="system"` 或 idle01 的动作**不再 clear_expression**，真机日志会打「动作 'idle01'（source=system）→ 保留当前表情（D-006n 不清）」）。该修复已由首脑完成，host 侧不再写绕过逻辑。

### 8.12.2 接口/配置变了什么（不新增契约消息）

- **配置**（DEFAULTS 首脑已加进 `shared/config.py`，本批只读）：`ui.bubble_sync_ttl_ms=30000`、`ui.bubble_after_speech_ms=1200`、`pet.action_tail_ms=400`；另 host 侧用 `cfg.get(...,缺省)` 支持覆盖：`voice.tts_retry_interval_s`(15)、`voice.tts_retry_max`(20)、`voice.tts_on_demand_throttle_s`(10)、`pet.voiceless_idle_ms`(800)、`pet.idle_expression_restore_ms`(400)、`pet.idle_expression`(smile01)。
- **契约**：`pet.expression` 用既有 `Msg.PET_EXPRESSION`（`contracts.make`，`hold_ms` 可选、省略=持久）——`shared/**` 一条未改，`pet/**` 未改（pet 侧修复是首脑的）。
- **新内部状态**：`_tts_prepare_attempts` / `_tts_last_attempt_mono`（自愈节流）；`_sync` 新增 `bubble_text` / `bubble_after_sent`。
- **行为差异**：① SpeakEnd 后 idle 由 0.0s → 400ms（末帧余量）；② SpeakStart 气泡 ttl 6000 → 30000 且 SpeakEnd 多一条 replace(1200)；③ 无语音有动作回合新增 idle01。⇒ S6c 旧回归 `tests/test_bubble_sync.py` 的 3 处**过期断言**按 D-006n 更新（首脑授权，只改 ttl/气泡条数，7 项测试数不变）。

### 8.12.3 自证输出（原样日志）

#### (a) 新增 `tests/test_tts_recovery.py` → **ALL PASS（9 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_tts_recovery.py
D-006n：TTS 晚到自愈 / 末帧余量 / 无语音兜底 / 气泡对齐语音 / 待机表情
================================================================
  PASS  test_bubble_ttl_syncs_with_speech
  PASS  test_no_voice_bubble_ttl_stays_default
  PASS  test_speak_end_idles_after_tail_delay
  PASS  test_standby_expression_kept_with_extra
  PASS  test_standby_expression_restored_without_extra
  PASS  test_tts_on_demand_attempt_is_throttled_and_can_wake
  PASS  test_tts_retry_recovers_on_second_retry
  PASS  test_voiceless_turn_with_action_returns_idle
  PASS  test_voiceless_turn_without_action_sends_nothing
----------------------------------------------------------------
D-006n 关键日志（原样，docs/progress-S6.md §8.12 证据）：
  [bubble] 与语音同步出气泡（SpeakStart）4 字 ttl=30000ms trace=ac032b18：'今天好累'
  [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，4 字 trace=ac032b18）：'今天好累'
  [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=ac032b18
  [sync] 有附加表情 smile01 → 保持（不发 pet.expression 覆盖，trace=ac032b18）
  [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，4 字 trace=abcd1234）：'今天好累'
  [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=abcd1234
  [sync] 有附加表情 smile01 → 保持（不发 pet.expression 覆盖，trace=abcd1234）
  [bubble] 与语音同步出气泡（SpeakStart）4 字 ttl=30000ms trace=d3629e26：'今天好累'
  [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，4 字 trace=d3629e26）：'今天好累'
  [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=d3629e26
  [sync] 有附加表情 smile01 → 保持（不发 pet.expression 覆盖，trace=d3629e26）
  [bubble] 与语音同步出气泡（SpeakStart）4 字 ttl=30000ms trace=655adc90：'今天好累'
  [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，4 字 trace=655adc90）：'今天好累'
  [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=655adc90
  [sync] 无附加表情 → 回待机恢复 smile01（idle01 后 400ms，持久，trace=655adc90）
  [voice] TTS 未就绪：按需尝试节流中（距上次 0.0s < 10.0s）→ 本轮仍只出文字
  [voice] TTS 按需唤醒成功 → 本轮直接出声
  [voice] TTS 未就绪 → 启动后台自愈重试：每 0.0s 一次，最多 20 次（约 0s 窗口）
  [voice] TTS 已就绪（重试第 2 次，等待 0.0s）→ 语音恢复
  [sync] 有动作但没有 SpeakStart → 80ms 后回 idle（无语音回合兜底）trace=b611dd37
  [sync] 无语音回合收尾 → idle01 已发（80ms 后，tag=idle01 source=system trace=b611dd37）
  [sync] 无附加表情 → 回待机恢复 smile01（idle01 后 20ms，持久，trace=b611dd37）
生产缺省参数（未覆盖 config 时的 D-006n 行为）：
  TTS 自愈：每 15s 重试一次、最多 20 次；按需节流 10s/次
  动作末帧余量=400ms；无语音 idle 延迟=800ms；待机表情延迟=400ms
  气泡：SpeakStart ttl=30000ms → SpeakEnd replace ttl=1200ms；无语音默认 ttl=6000ms
----------------------------------------------------------------
tts recovery tests: ALL PASS（9 项）
EXIT=0
```

（测试里把重试间隔/无语音延迟等 cfg 覆盖成毫秒级以跑快，所以日志里出现 `每 0.0s`/`80ms`；**生产缺省**以 ‹生产缺省参数› 段为准：15s×20、400ms、800ms、30000→1200ms、无语音 6000ms。）

#### (b) 回归 `/tests/test_bubble_sync.py`（3 处过期断言按 D-006n 更新，仍 7 项）→ **ALL PASS**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_bubble_sync.py
bubble sync tests: ALL PASS（7 项）
EXIT=0
```

#### (c) 回归 `tests/test_integrate_quit.py` → **ALL PASS（6 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_integrate_quit.py
  PASS  test_missing_fields_do_not_stop
  PASS  test_other_fatal_error_keeps_running
  PASS  test_pet_error_branch_wired_in_on_message
  PASS  test_stop_is_idempotent
  PASS  test_user_quit_fatal_requests_stop
  PASS  test_user_quit_not_fatal_keeps_running
integrate quit tests: ALL PASS（6 项）
EXIT=0
```

#### (d) 回归 `tests/test_ui_s6.py`（offscreen）→ **ALL PASS（60 项）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_ui_s6.py
  PASS  ui_bridge_run_shutdown_clean（exit=0 finished=True stop_requests=['UI 托盘退出']）
ui tests: ALL PASS（60 项）
EXIT=0
```

#### (e) 回归 `tests/test_voice_gsv_s3b.py`（S7 刚更新到 68 条）→ **ALL PASS（68 条）**，EXIT=0

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_voice_gsv_s3b.py
  PASS  test_hybrid_skips_failed_segment（519 ms）
  PASS  test_translate_empty_after_retry_warns_and_raises_readable_error（503 ms）
voice S3b tests: ALL PASS（68 条）
EXIT=0
```

环境纪律：全程 **未起/停 GSV**（只读 TCP 探测 `127.0.0.1:9880` connect_ex=0 确认它仍在跑，未发任何写命令；测试 run 前后对比无变化）、未弹真窗口（ui 用 `QT_QPA_PLATFORM=offscreen`）、未联网/未真出声（fake tts/brain/server）、未 `pip install`；`app/_s6-tmp` 根目录为空（子目录由 test_ui_s6 自清理）；无本批残留进程/临时文件。

### 8.12.4 卡在哪 / 已知限制

1. **真机未复测**：本批是单测级自证（fake brain/tts/server，无总线/pet/GSV 真跑）。需用户重启 `run.cmd` 验收：① 气泡与语音同时出现、语音期间不消失、说完约 1.2s 淡出；② 说完动作在 ~0.4s 后回待机；③ 无附加表情的动作回待机后变 smile01；④ bye01+smile01 之类有附加表情的动作，回待机后表情保持到下一轮。
2. **TTS「同一回合内」晚到**：回合开始时未就绪 → 该回合仍按旧路径（流式气泡）走；若收尾按需唤醒成功，本轮会出声，但该回合气泡不享受 SpeakStart 同刻同步（下一回合起全量生效）。这是自愈的预期过渡态，不是 bug。
3. **逐句旧模式**（`voice.continuous_playback=False` 或 `playback_mode=sequential`）每句都有 `SpeakStart/SpeakEnd`：同步与 idle 逻辑均幂等（首条为准），气泡短 ttl replace 也只在首条 SpeakEnd 发一次；默认 `hybrid` 整段只有一条，不受影响。
4. **交叉轮次**（保守取舍，同 §8.11.4 #4）：旧回合的 SpeakEnd/延迟 idle/恢复表情任务若在新回合已开始后才醒，会因 `self._sync is not sync` 主动让位，不误发到新回合。
5. **⑤ 依赖 pet 侧同批修复**：若 `pet/bridge.py` 的「system/idle01 动作不清表情」被回滚，则「有附加表情 → 保持」会失效（idle01 会把表情清回 default）。host 侧按首脑裁决**不加**绕过逻辑；若将来回滚 pet 侧，需在 host 补发 `pet.expression` 恢复附加表情。
6. **重试窗口 5 分钟**：GSV 若超过 5 分钟才起来，后台重试会停（日志 `TTS 自愈重试 20 次仍失败`）；按需尝试（每轮对话一次，节流 10s）仍会继续尝试，不会永久哑巴。

### 8.12.5 下一步

1. **用户重启 `run.cmd` 验收**（首脑安排）：先正常说一句（有语音）看气泡/动作/表情/末帧/idle/smile01；再说一句带附加表情的（如 bye01+smile01）看回待机后表情是否保持。
2. **TTS 晚到真机复测方法**：先开 host、后开 GSV（或 GSV 起来前连发几条），观察日志出现 `[voice] 启动后台自愈重试：每 15.0s 一次，最多 20 次` → 若干条 `[voice] TTS 未就绪` → GSV 起来后 `[voice] TTS 已就绪（重试第 N 次，等待 X s）→ 语音恢复`，之后每条对话正常出声（**不用重启 host**）。
3. 用户若觉得 1.2s 气泡淡出太快/太慢 → 调 `ui.bubble_after_speech_ms`；动作末帧余量调 `pet.action_tail_ms`。

---

已读 Lead 安排（task-11 核验落档 + D-006n 真机复核 + M5/S6 缺口梳理）@ 2026-11-19 23:05，执行 S6c。

## 8.13 S6c 独立核验：task-11（D-006n）已完成 —— **只读，零改动**

> **背景**：Lead 把 task-11 派给 S6c 时，任务板实际已是 **completed（revision 4，owner=s6d-sync）**：
> ①–⑤ 全部需求、`tests/test_tts_recovery.py`、本文件 §8.12 均已由 s6d-sync 交付。
> S6c 的处理：**不重复改码、不 claim/reopen**（避免与 s6d-sync 写冲突），改为在当前工作树上做
> **独立只读核验**。本会话 S6c **零文件改动**（只写本文件）。

### 8.13.1 核验结果（当前代码，2026-11-19 23:05 前后实测，全 PASS）

| 测试 | 结果 |
|---|---|
| `tests/test_tts_recovery.py` | **ALL PASS（9 项）**，EXIT=0 |
| `tests/test_bubble_sync.py` | **ALL PASS（8 项）**，EXIT=0（§8.12 记录时为 7 项；现多 1 条 D-006p 动作双播回归 `test_emotion_driven_action_not_replayed`，亦 PASS） |
| `tests/test_integrate_quit.py` | **ALL PASS（6 项）**，EXIT=0 |
| `tests/test_ui_s6.py`（offscreen） | **ALL PASS（60 项）**，EXIT=0 |

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_tts_recovery.py
tts recovery tests: ALL PASS（9 项）
EXIT=0

$ .venv\Scripts\python.exe -X utf8 tests/test_bubble_sync.py
bubble sync tests: ALL PASS（8 项）
EXIT=0

$ .venv\Scripts\python.exe -X utf8 tests/test_integrate_quit.py
integrate quit tests: ALL PASS（6 项）
EXIT=0

$ .venv\Scripts\python.exe -X utf8 tests/test_ui_s6.py
ui tests: ALL PASS（60 项）
EXIT=0
```

### 8.13.2 真机旁证（只读上一实例 `logs/run-20261119-224225.log`）

该实例 22:42 的回合（`trace=41756f14`）已见 D-006n ④ 生效：SpeakStart 气泡 `ttl=30000ms`，
语音播完立刻同文本 `replace ttl=1200ms`：

```text
2026-11-19 22:42:34,029 INFO    host.integrate [turn #1] 开始 source=text trace=41756f14 user='晚上好，真白'
2026-11-19 22:42:39,454 INFO    host.integrate [voice] SpeakStart utterance=ffdb5b9d（开始出声 → 已暂停常听防自听）
2026-11-19 22:42:39,454 INFO    host.integrate [bubble] 与语音同步出气泡（SpeakStart）8 字 ttl=30000ms trace=41756f14：'浅仓同…（台词略）'
2026-11-19 22:42:48,485 INFO    host.integrate [voice] SpeakEnd utterance=ffdb5b9d interrupted=False played=8.93s
2026-11-19 22:42:48,485 INFO    host.integrate [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，8 字 trace=41756f14）：'浅仓同…（台词略）'
```

> 气泡存活 ≈ 9.0s（22:42:39.454 出现 → 22:42:48.485 重置为 1.2s ttl 后淡出），语音 `played=8.93s`
> → **气泡时长 ≈ 语音时长**。该轮 `[sync] SpeakStart 同步发 action/emotion/bubble（action=- emotion=-）`：
> 无动作/情绪信号，所以没有 `idle01` 与回待机表情（符合 ⑤「没动作不发 idle」的设计）。

**日志读取备注（只记录，不改 `run.cmd`）**：`run.cmd` 用 PowerShell `& python ... *>> $log` 重定向，
产生的 `logs/run-*.log` 是 **UTF-16LE 且中文经 GBK/UTF-8 错码**（`PYTHONIOENCODING=utf-8` 的输出字节被
PowerShell 按 CP936 解码）；本文件引用的真机日志中文段按 `utf-16 → gbk → utf-8` 还原，个别无法还原的字符用
`…` 表示，**时间戳与 `ttl=`/`trace=`/`played=` 等 ASCII 字段逐字原样**。建议以后修 `run.cmd` 的重定向编码
（如 `chcp 65001` + `[Console]::OutputEncoding=[Text.Encoding]::UTF8`，或改用 `Out-File -Encoding utf8`）
—— 属基础设施项，S6c 未改。

### 8.13.3 范围说明（不属于 task-11 的部分）

- `host/integrate.py` 当前（2103 行）除 D-006n 外，还并入了后续 **M4/D-049 感知·主动（task-13，s5-senses）**
  的挂载代码（`_start_autonomy` / `_senses_loop` / `_proactive_loop` 等，22:04 修改）。
  这些**不属于 task-11**，S6c **未改动**。
- S6c 只读核验期间：未起/停 GSV、未弹窗、未联网（fake tts/brain/server）、未改任何文件；
  `app/_s6-tmp` 残留 0。

---

## 8.14 S6c 真机复核：新实例 `logs/run-20261119-230530.log`（D-006n 落地验证）

> **背景**：Lead 要求等用户重启后只读复核 D-006n 真机行为（本轮用户重启的版本另含 D-050 右键打开聊天窗修复
> + D-052 口型上限 0.63，与本复核无关）。实例 **23:05:30 启动**（日志 `run-20261119-230530.log`），
> S6c **只读 logs/**：未起/停任何进程、未碰 GSV、未弹窗。
> **观察窗口** 23:05:30–23:12:00：共 **2 个对话回合**（均 `source=text`）。TTS 在启动后 4s（23:05:34）即就绪，
> 所以**晚到自愈路径本场未触发**（人为制造需停/晚起 GSV，任务禁止，只能由单测覆盖）。
> 日志管道中文错码 + 每行截断问题见 §8.14.3；下引行按 §8.13.2 方式还原，`…` 表示被截掉/无法还原的尾部。

### 8.14.1 逐回合证据（原样摘录）

**回合 #1 `trace=af2f9e34`**（用户「…好困…」，本轮动作 `uziuzi04`）：

```text
2026-11-19 23:05:41,640 INFO    host.integrate [turn #1] 开始 source=text trace=af2f9e34 user='…好困…'
2026-11-19 23:05:43,527 INFO    host.integrate [turn #1] 收尾 outcome=ok trace=af2f9e34 首字=1604ms 总=1883ms in=7938 hit=…
2026-11-19 23:05:47,287 INFO    host.integrate [voice] SpeakStart utterance=4fa306ee（开始出声 → 已暂停常听防自听）
2026-11-19 23:05:47,287 INFO    host.integrate [sync] 动作 → pet.action tag='uziuzi04' source=system via=speakstart trace=…
2026-11-19 23:05:47,287 INFO    host.integrate [bubble] 与语音同步出气泡（SpeakStart）7 字 ttl=30000ms trace=af2f9e34：'浅仓同…（台词略）'
2026-11-19 23:05:56,992 INFO    host.integrate [voice] SpeakEnd utterance=4fa306ee interrupted=False played=9.60s
2026-11-19 23:05:56,992 INFO    host.integrate [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，7 字 trace=af2f9e34）：'浅仓同…
2026-11-19 23:05:57,397 INFO    host.integrate [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=…
2026-11-19 23:05:57,798 INFO    host.integrate [sync] 无附加表情 → 回待机恢复 smile01（idle01 后 400ms，持久，trace=af2f9e34）
```

**回合 #2 `trace=8d779fd1`**（用户「…我先去洗浴了，你也…早点睡哦」）：

```text
2026-11-19 23:06:18,461 INFO    host.integrate [turn #2] 开始 source=text trace=8d779fd1 user='…我先去洗浴了，你也…早点睡哦'
2026-11-19 23:06:22,670 INFO    host.integrate [voice] SpeakStart utterance=cefe6f27（开始出声 → 已暂停常听防自听）
2026-11-19 23:06:22,670 INFO    host.integrate [sync] 动作 → pet.action tag='idle01' source=system via=speakstart trace=…
2026-11-19 23:06:22,670 INFO    host.integrate [bubble] 与语音同步出气泡（SpeakStart）11 字 ttl=30000ms trace=8d779fd1：…
2026-11-19 23:06:28,865 INFO    host.integrate [voice] SpeakEnd utterance=cefe6f27 interrupted=False played=6.10s
2026-11-19 23:06:28,865 INFO    host.integrate [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms（气泡时长≈语音时长，11 字 trace=8d779fd1）：…
2026-11-19 23:06:29,272 INFO    host.integrate [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system interrupted=False trace=…
2026-11-19 23:06:29,672 INFO    host.integrate [sync] 无附加表情 → 回待机恢复 smile01（idle01 后 400ms，持久，trace=8d779fd1）
2026-11-19 23:06:29,682 INFO    pet.act      expression 'smile01' -> 'smile01' hold=永久 token=5
```

### 8.14.2 判定（对照 Lead 第 2 项四条）

| 检查项 | 真机测量 | 结论 |
|---|---|---|
| 气泡：SpeakStart `ttl=30000` → SpeakEnd `replace ttl=1200` | #1 23:05:47.287 → 23:05:56.992（气泡存活 9.705s，语音 `played=9.60s`）；#2 23:06:22.670 → 23:06:28.865（6.195s，`played=6.10s`） | ✅ 两回合都成对出现，**气泡时长 ≈ 语音时长 + 1.2s** |
| SpeakEnd 后 `_action_tail_ms=400` 的 idle01 延迟 | #1：SpeakEnd 23:05:56.992 → idle 23:05:57.397 = **405ms**；#2：23:06:28.865 → 23:06:29.272 = **407ms** | ✅ ≈400ms 余量生效（±7ms 日志精度） |
| 无附加表情回合：idle 后 400ms 恢复 `smile01`（持久） | #1：idle 23:05:57.397 → smile01 23:05:57.798 = **401ms**；#2：23:06:29.272 → 23:06:29.672 = **400ms**；pet 侧 `expression 'smile01' … hold=永久` | ✅ 出现且为持久表情；两回合 `emotion.expression_tags` 均为空（都走「无附加表情」分支） |
| 有附加表情 → 不发 `pet.expression` 覆盖（保持） | 本场 2 回合均为「无附加表情」；全日志 `pet.expression` 行数 = 0 → **未触发** | ⏸ 未观测（单测 `test_standby_expression_kept_with_extra` 覆盖） |
| 无语音回合：800ms 兜底 idle 只在「有动作」时发 | 本场 TTS 启动即就绪，无 `speak 0/`、无「有动作但没有 SpeakStart」回合 → **未触发** | ⏸ 未观测（单测 `test_voiceless_turn_with_action_returns_idle` / `test_voiceless_turn_without_action_sends_nothing` 覆盖） |
| TTS 晚到自愈（重试恢复语音） | TTS 23:05:34 就绪（启动后 4s），无重试日志 → **未触发**（不许停 GSV 造场景） | ⏸ 未观测（单测 9/9 覆盖，见 §8.13.1） |

补充未回归观察：
- `[sync] SpeakStart 同步发 action/emotion/bubble（action=uziuzi04 emotion=tired…）` 与
  `[sync] SpeakStart 同步发 action/emotion/bubble（action=idle01 emotion=tired…）` → D-006j「同刻出现」未回归；
- 回合 #1 动作 `uziuzi04` 只发一次（无 `source=emotion` 重复动作）→ D-006p 双播修复未回归；
- pet 侧 `动作 'idle01'（source=system）→ 保留当前表情（D-006n 不清）` 每回合出现 → ⑤ 依赖的 pet 侧修复在位。

**观察边界（如实记录）**：本次只验证了「有语音 + 无附加表情」这一条主路径的 2 回合；有附加表情保持、
无语音 800ms 兜底、TTS 晚到自愈三项真机未自然触发（单测覆盖），等用户下次遇到/Lead 组织受控复测
（先开 host 后开 GSV）再补真机证据——S6c 不自行起停 GSV。

### 8.14.3 真机日志管道两个硬伤（建议纳入 M5 基础设施；S6c 只记录不改）

1. **中文乱码**：`run.cmd` 用 PowerShell `& python ... *>> $log` 重定向，`PYTHONIOENCODING=utf-8` 的字节被
   PowerShell 按 CP936 解码 → 日志中文全错码（同 §8.13.2）。
2. **每行被截断到 120 字符**：实测 `run-20261119-230530.log` 377 行 **max=120**；`[turn #] 收尾` / `[sync]` /
   `[bubble]` 等长行尾部字段（`hit=` / `out=` / `actions=` / `trace=`）常被吃掉，证据只能取前段。
   期望修复：**由 host 自己在进程内写 UTF-8 日志文件**（`host/main.py` 加 `logging.FileHandler('_data/logs/run-*.log', encoding='utf-8')`），
   `run.cmd` 只保留控制台提示；顺带解决「非 run.cmd 启动无日志」与编码/截断两个问题。

---

## 8.15 S6c 只读梳理：M5/S6 剩余缺口（设置 6 页 / 托盘全项 / 热键 / 自启 / 打包）

> **只读调查，未改任何代码**（写作用域仍只有本文件）。依据：`docs/TASKS.md` §S6（L245–266）、
> `docs/task-cards.md` S6 卡、`docs/directive-S6.md` D-010「下一批」、`docs/HANDOVER-LEAD.md` P7 状态、
> `shared/config.py` DEFAULTS、`host/ui/{app,chat,tray}.py`、`host/main.py`、`host/memory/db.py`、`tools/`、`run.cmd`。
> 契约 v2 不需要改（设置窗全部复用现有 `pet.view` / `pet.model.set` / `pet.preview` 契约）。

### 8.15.1 现状 / 缺口总表

| # | 模块 | 规格（TASKS S6） | 现状（2026-11-19 23:10 代码） | 缺口 |
|---|---|---|---|---|
| 1 | **设置窗 6 页** | `ui/settings/`：角色与模型、LLM、语音(TTS/ASR)、感知与主动、聊天与显示、关于；改完即时生效（换模型不重启） | **0/6 页**：`host/ui/` 只有 `app.py / chat.py / tray.py`，无 settings 目录/入口；配置只能手编 `config.json` 或跑 `tools/set_llm.py`（仅 LLM）。**已有地基**：`ConfigManager.get/set(save)/as_dict`、`settings_kv` 表（`kv_get/kv_set` 已实现但**全仓无人调用**）、`pet.preview` 契约（共享定义）；**两端缺失**：host 无 `pet.preview` 发送方、pet 无处理分支；`pet.model.set` pet 侧已实现但 **host 无发送方** | 6 页 UI + schema/校验/保存/撤销 + 「即时生效 vs 需重启」标记 + 设置入口（托盘/聊天窗）+ `pet.preview` 两端（试演）+ 换模型通道 |
| 2 | **托盘全项** | 显示/隐藏、聊天、**设置**、**常听开关**、静音、退出；全部 `QTimer.singleShot(0,…)` 防消息泵重入；`keep_tray_icon_visible` 式抗 Explorer 重启 | 已有 **4 项**（显示宠物✓ / 打开聊天窗✓ / 静音✓ / 退出✓，60/60 测试锁着）；信号在 `_wire_signals` 里**直接 connect**（无 singleShot 包裹）；无设置项、无常听开关、无 Explorer 重启重建 | +设置、+常听开关（底层 `listen.set_paused` 已有）、Explorer 重启重建（Windows `TaskbarCreated` 或定时检测 `isVisible()=False` 重建） |
| 3 | **键盘热键** | S3a/设置页：全局热键录音（配置键已有 `asr.hotkey="Ctrl+Shift+Space"`） | **未实现**：全仓无热键监听（无 pynput/keyboard/RegisterHotKey）；`FinalTranscript.from_hotkey` 字段只被消费、**永远 False**（无生产方）；`host/voice/vad.py` 留有「热键抢占」注释接口 | Windows `RegisterHotKey`（ctypes，**无新依赖**）后台线程 → 唤醒/抢占常听；设置页绑定；冲突检测与日志；与唤醒词并存语义 |
| 4 | **开机自启** | 注册表 `HKCU\...\Run` | **未实现**：`app.auto_start` 配置键只在 `config.py` DEFAULTS 定义、**无读取方** | `winreg` 写/删 Run 键 + 设置页开关 + 启动参数（`--ui --spawn-pet`）+ 失败只 log 降级 |
| 5 | **单实例锁** | `host/main.py` 单实例锁 | 只有 `run.cmd` 里的 PowerShell 守卫（查 `python.exe` 命令行含 `pet.main.py`）；绕过 run.cmd 直接 `python -m host.main` 或打包 exe 可多开；`app.single_instance` 键未读 | Windows named mutex（`CreateMutexW`, ctypes）或 `_data/host.lock`（含 pid）；重复启动 → 提示 + 退出（或置前已有窗口） |
| 6 | **崩溃恢复 / 日志 / pet 守护** | 崩溃日志 + 下次启动提示「上次异常退出」+ 日志路径；`main.py` 子进程管理（起 pet、**守护、崩溃重启**）+ 优雅退出 | 无哨兵/上次退出检测；**无 pet 守护**（`_spawn_pet` 只起一次，pet.error 只 log；D-029 保证 host 存活但 pet 不回来）；日志仅靠 run.cmd 重定向（乱码+120 字符截断，见 §8.14.3；非 run.cmd 启动无文件日志） | `_data/host.lock` 哨兵 + 启动检测「上次异常退出」→ 聊天窗提示 + 日志路径；进程内 UTF-8 FileHandler；pet 崩溃指数退避重启（新增配置 `pet.auto_restart`，需 Lead 加 DEFAULTS，上限防重启风暴）；`_on_lost`/`_wait_pet_exit` 挂钩 |
| 7 | **打包** | `tools/pack.py`（PyInstaller/Nuitka，pet+host 两 exe 或一 exe 双模式）；双击 → **无控制台窗口**；资源外置；首次启动引导（选模型/填 API key） | **0**：`tools/` 无 `pack.py`；requirements 无 PyInstaller/Nuitka；产品形态仍 `run.cmd` 起 console（cmd 窗口在，与验收 1 冲突）；无首启引导 | pack 脚本 + `--noconsole` + `resources/config/_data` 外置目录约定 + 首启引导（写 `config.json`）+ 与单实例/自启/日志路径/`--ui --spawn-pet` 配合 |
| 8 | **聊天窗小项** | `chat.py`：历史、输入、**重发**、**清空** | 历史✓ / 输入（QTextEdit+CJK IME）✓ / 发送✓ / 打断✓ / 关窗最小化✓ / 启动可见不抢前台✓；**无「重发」「清空」** | +重发（对最后一条 user 重跑）/ +清空（先定语义：只清 UI，DB 保留） |
| 9 | **设置即时生效** | 改完即时生效（换模型不重启） | 仅**静音**有运行时 apply（`apply_mute_runtime`）；`pet.view` 只在 `pet.ready` 重放一次（scale/opacity/置顶/穿透改后不生效）；模型切换需 host 发 `pet.model.set`（未实现）；LLM/ASR/TTS 配置只在启动读一次 | 统一「运行时 apply」层：`UiIntegration.apply_view/apply_model/apply_voice` → 由 Integration 发对应总线消息/重建 client；设置页对需重启项标徽章并在保存后提示 |

### 8.15.2 建议的最小实现顺序（按依赖 / 用户价值）

**批次 A（建议下一批，≈1.5–2 天）：设置窗地基 + 3 页最常用**
1. 新增 `host/ui/settings.py`：QDialog + 左侧 6 页列表（先做 3 页）；schema 表（`config key → 控件类型/默认/范围/校验/是否需重启`）；保存走 `ConfigManager.set(..., save=True)` + 校验失败不落盘；页脚「保存/取消」。
2. 页①角色与模型（`models.*` + `pet.idle_expression` + `persona.user_name`）+ 页②LLM（`brain.*` + `persona.llm_custom_system_prompt_enabled`，key 掩码输入，复用 `tools/set_llm.py` 的连通性校验）+ 页③语音（`voice.*` 常用 8 键 + `asr.backend/backend_fallback/hotkey` + `tts.endpoint`）。
3. 托盘加「设置…」入口；测试 `tests/test_settings_s6.py`（offscreen：6 页可构造、schema 覆盖 DEFAULTS、非法值拦截、保存后 ConfigManager 生效、不弹真窗）+ `test_ui_s6` 回归。
   *依赖决策见 8.15.3-1：第一版对 LLM/ASR/TTS/模型标「重启生效」，不做运行时重建。*

**批次 B（≈1 天）：剩余 3 页 + 托盘全项 + 聊天窗小项**
4. 页④感知与主动（`senses.enabled/interval_s/send_title_to_llm`；`proactive.enabled/quiet_hours/per_day_cap/global_cooldown_min/suppress_after_interaction_min/late_night_exempt`）+ 页⑤聊天与显示（`ui.*` + `pet.scale/opacity/always_on_top/click_through/fps` + `app.language`）+ 页⑥关于（版本/路径/打开日志/打开配置/退出）。
5. 托盘补「设置…」「常听」开关；Explorer 重启重建；聊天窗补「重发」「清空」。
6. 即时生效：`pet.view` 重放（缩放/透明度/置顶/穿透）、气泡 ttl 热读（已有 `_cfg_int` 每次读）、mute 已有；senses/proactive 开关热读或标「重启生效」。

**批次 C（≈1 天）：热键 + 自启 + 单实例 + 崩溃恢复 + pet 守护**
7. 热键：ctypes `RegisterHotKey` 后台线程（默认 `Ctrl+Shift+Space`）→ 唤醒/抢占常听；设置页页③绑定 + 冲突提示。
8. 自启：`winreg` Run 键（设置页页⑤或⑥开关）+ 失败降级日志。
9. 单实例：named mutex（`host/main.py`）+ 重复启动提示；让 `app.single_instance` 真正生效。
10. 崩溃恢复：`_data/host.lock` 哨兵 + 进程内 UTF-8 FileHandler（顺带修 §8.14.3 两硬伤）+「上次异常退出」提示；pet 退避重启（`pet.auto_restart`，默认开、上限 3 次/10min 防风暴）。

**批次 D（≈1–2 天，用户说「暂不发布可缓」）：打包 + 首启引导**
11. `tools/pack.py`：PyInstaller onedir（host.exe + pet.exe，`--noconsole`；`resources/config/_data` 外置）；双击无 console；用户真机验收。
12. 首启引导（无 `config.json` 或 `brain.api_key` 空）：选模型目录 / 填 API key（写 `config.json`），组件与页②复用。

> 粗估：A 1.5–2 天 / B 1 天 / C 1 天 / D 1–2 天（打包调试最不可控）。**A 是 B/C/D 的落点，建议先 A**；D 等用户点头再开。

### 8.15.3 需要 Lead/用户拍板的点（S6c 不猜方向）

1. **设置页「即时生效」边界**：LLM / ASR backend / TTS endpoint / 模型切换 → 第一版标「需重启」可以吗？还是要求做运行时重建（多写 lifecycle + 回归）？
2. **主题**（`ui.theme` 键目前无人读）：现有深色模式适配是**写死浅底深字**（D-006e 修 P0），切主题需重做样式体系 → 先固定浅色，还是这轮做「浅/深双主题」？
3. **热键方案**：无新依赖 = Win32 `RegisterHotKey`（单键位、被占用要提示）；是否引入 pip 全局键盘库？（不引入更稳，建议 RegisterHotKey）
4. **打包体积**：模型 761MB + resources → onedir 外置目录（压缩包会很大）；用户是否接受？或仍以 `run.cmd` 分发（则「无控制台窗口」验收不做）？
5. **崩溃恢复语义**：哨兵发现上次异常退出 → 只提示（安全）还是自动进安全模式（禁 pet/TTS）？
6. **「清空历史」语义**：只清聊天窗 UI（DB/记忆保留）还是连 DB 一起清（影响关系/记忆）？S6c 建议只清 UI。

> 本批 S6c 只读调查期间**未改任何代码文件**、未起/停 GSV、未弹窗、未联网；本文件为唯一写入。

---

## 8.16 M5 批次 A 第一批切片：设置窗地基 + 角色/LLM/语音 3 页 + 托盘入口（task-16）· @ 23:29

> 执行者：teammate `s6d-sync`（接续 S6c §8.15 缺口表）。写入：`host/ui/settings.py`（新建）、
> `host/ui/tray.py`（增量）、`tests/test_settings_s6.py`（新建）、本文件（追加）。
> **未改**：`host/main.py`、`host/integrate.py`、`host/ui/app.py`、`config.json`、`shared/contracts*`、`run.cmd`、`resources/**`；
> **契约 v2 零改动**（`shared/contracts.py` 未被触碰）。
> 观察时间窗 @ 23:23–23:29。**用户正在真机使用 app（23:14:55 启动）**：本轮测试全程 offscreen、不弹真窗、
> 不出声、未起停 TTS 9880、未重启/未杀任何运行中进程、**未碰真实 config.json**（测试内断言其 mtime 不变）。

### 8.16.1 做了什么（五段式①） @ 23:29

1. **设置窗地基** `host/ui/settings.py`（新建）：
   - `QDialog` **非模态**（`show()`，不用 `exec()`）+ 左侧 6 页 `QListWidget` + 右侧 `QStackedWidget`
     （每页 QScrollArea + QFormLayout）+ 页脚「恢复本页默认 / 取消 / 保存草稿」+ 状态栏（校验红字）。
   - **本批实现 3 页**；其余 3 页（感知与主动 / 聊天与显示 / 关于）在左列表里**占位且不可点**
     （文本带「（批次 B）」、ItemIsEnabled 关闭），框架已能直接加页。
   - 与现有 UI 同一套观感：樱花粉 + 12px 圆角 + 浅底深字**显式写色**（样式表显式 `color` + 控件
     QPalette 双保险，防 D-006e 那类 Windows 深色主题白底白字）。
2. **字段 schema（32 项）**：`Field` / `Page` frozen dataclass —— key/label/kind（str/secret/int/float/
   bool/choice/multiline）/choices/范围/步进/小数位/required/needs_restart/section/placeholder/help/pending。
   - 页①**角色与模型**（8 键）：`persona.user_name`、`models.*`（active_character/active_costume/
     model_path/models_dir/characters_dir/preload_next）、`pet.idle_expression`；
   - 页②**LLM**（12 键）：`brain.*`（provider/base_url/model/aux_model/api_key/api_mode/thinking/
     timeout_s/history_limit）+ `persona.llm_custom_system_prompt_enabled` / 正文 / `pov_mode`；
   - 页③**语音**（12 键）：`voice.*` 8 键（enabled/mute/speed/playback_mode/split_max_chars/
     lip_max_open/translate_max_tokens/batch_concurrency）+ `asr.backend`/`backend_fallback`/`hotkey`
     + `tts.endpoint`。所有键均校验存在于 `shared.config.DEFAULTS`（测试断言 0 缺失）。
3. **草稿模型（Lead 硬约束，最重要的一条）**：打开时用 `cfg.get()` **只读**快照 32 键 → 编辑只改控件 →
   点「保存草稿」→ 校验 → `build_payload()` → 调 `on_save(payload)` 回调 + 发 `saved(dict)` 信号 → accept 关窗。
   payload 结构：`{k:"settings_save", version:1, source:"host.ui.settings", draft_only:True,
   changed:{只含变更键}, values:{32 键当前值}, needs_restart:[changed 中需重启键], pages:[...]}`。
   **本模块从不写 config.json、从不调 `cfg.set()/cfg.save()`**（测试用 spy cfg 证明 write_calls==[]）。
4. **校验（保存前拦截，失败不调回调、不关窗）**：
   - URL：`brain.base_url` / `tts.endpoint` 非空时必须以 `http://`/`https://` 开头；
   - DeepSeek key 格式：`sk-` 前缀、20–80 字符（口径拷自 `tools/set_llm.py::_key_sanity`；真事故：
     多贴一段→144 字符→401 / 贴错字段）；
   - 热键字符串：修饰键白名单（Ctrl/Control/Shift/Alt/Win/Super/Meta/Cmd）+ 主键，空串=不启用；
   - 必填：`persona.user_name`；数值范围由 QSpinBox/QDoubleSpinBox **clamp**（越界值进不了 payload）。
5. **密钥掩码**：`brain.api_key` 用 `QLineEdit.EchoMode.Password` + 「显示/隐藏」切换；保存时
   `clean_secret()` 去引号/空白/换行（同 `tools/set_llm.py::_clean_key` 规则）。
6. **LLM 连通性接口（只留接口，不联网）**：页②底部「测试连接…」按钮**默认 disabled**，tooltip 指向
   `tools/set_llm.py::_probe`；`llm_probe` 构造参数可注入（签名 `(base_url, api_key, model) → (ok, detail)`），
   真实接线须用 QThread 包装（不让 UI 线程联网）。测试注入假 probe 验证调用参数/结果渲染。
7. **托盘「设置…」入口** `host/ui/tray.py`（增量）：新增 `settings_requested` 信号 + 注入式
   `settings_opener` / `set_settings_opener()` / `request_settings()` / `settings_action` 属性。
   **默认菜单仍是旧 4 项**（不破坏 test_ui_s6 的 `tray_menu_items_exact` 基线）；注入 opener 后
   菜单第 3 项出现「设置…」并调用 opener；未注入时点它只发 `settings_requested` 信号 + 日志（不擅自实现）。
8. **6 个待用户拍板点：不实现，只留接口/标注**（常量 `PENDING_DECISIONS` 6 项，全部 status=「待用户拍板」+ 说明）：
   主题 / 热键方案 / 即时生效边界 / 打包 / 崩溃恢复 / 清空历史。schema 不含 `ui.theme`；无 RegisterHotKey、
   无 winreg 自启、无「清空」按钮、无打包/崩溃恢复代码路径（测试逐条断言）。

### 8.16.2 接口变了什么（五段式②） @ 23:29

| 文件 | 变更 | 兼容性 |
|---|---|---|
| `host/ui/settings.py`（**新建**） | `Field`/`Page`/`PAGES`（6 页，3 实现）/`PENDING_DECISIONS`；`SettingsDialog(cfg, *, parent=None, on_save=None, llm_probe=None)` + `saved(dict)` 信号；`open_settings(cfg=None, *, parent, on_save, llm_probe) -> SettingsDialog`（非模态）；纯函数 `dotted_get/clean_secret/key_sanity/validate_hotkey/validate_values`；测试/接线用 `field_value/set_field_value/field_values/collect_values/build_payload/select_page` | 纯新增，无现有调用方；不影响运行中进程（旧代码未被加载） |
| `host/ui/tray.py` | `TrayController.__init__(*, muted=False, settings_opener=None, parent=None)`；`settings_requested = Signal()`；`set_settings_opener()/request_settings()`；`settings_action` 属性（None=未接线） | **默认参数/默认菜单与旧版完全一致**（test_ui_s6 60/60 复跑 PASS） |
| `host/integrate.py` | **未改**（本轮不需要；payload 消费/持久化留下一任务） | — |
| `host/main.py` | **未改**（不在本任务写作用域；且实际接线缺口在 `host/ui/app.py`，见 8.16.4） | — |
| `host/ui/__init__.py` | 未改（模块清单未加 settings/tray 描述；不在写作用域，接线任务可顺手补） | — |
| `config.json` / `shared/contracts*` / `run.cmd` / `resources/**` | **未改**（契约 v2 零改动） | — |

### 8.16.3 自证输出（五段式③，原样 stdout @ 23:26–23:28） @ 23:29

`cd "D:\mashiro dsh\app"; $env:QT_QPA_PLATFORM='offscreen'; D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 tests/test_settings_s6.py`

```text
M5 批次 A 设置窗自证（offscreen Qt；临时配置在 app/_s6-tmp；不弹真窗/不出声/不联网）
==============================================================================
  PASS  offscreen_platform（platformName=offscreen（不弹真窗））
  PASS  dialog_not_visible_before_show（visible=False（构造不 show、不 exec））
  PASS  settings_nav_has_six_pages（titles=['角色与模型', 'LLM', '语音', '感知与主动（批次 B）', '聊天与显示（批次 B）', '关于（批次 B）']）
  PASS  three_pages_implemented_three_placeholder_enabled（enabled=[True, True, True, False, False, False]）
  PASS  open_settings_returns_nonmodal_dialog（type=SettingsDialog visible=True）
  PASS  open_settings_never_calls_exec（源码：show() ✓ / exec( ✗（不阻塞事件循环））
  PASS  framework_tmp_dir_cleaned（settings-d4eaea14aa 已清理）
  PASS  schema_has_32_fields（fields=32）
  PASS  schema_every_key_in_shared_defaults（missing=[]）
  PASS  schema_default_types_match_kinds（mismatch=[]）
  PASS  only_voice_mute_has_runtime_path_today（needs_restart=False 的字段=['voice.mute']（现有唯一运行时 apply 路径=静音））
  PASS  api_key_is_secret_field（kind=secret（掩码输入））
  PASS  dialog_reads_disk_values_into_widgets（bad={}）
  PASS  api_key_loaded_into_masked_field（值读进控件、echoMode=Password）
  PASS  open_does_not_write_config_file（config.json 打开前后字节相同）
  PASS  on_save_called_once（payloads=1）
  PASS  saved_signal_emitted_once（signals=1）
  PASS  payload_shape（k=settings_save v=1 source=host.ui.settings draft_only=True）
  PASS  payload_changed_only_diff（changed=['brain.api_key', 'brain.model', 'voice.speed']）
  PASS  payload_values_typed（changed={'brain.model': 'deepseek-chat', 'brain.api_key': 'sk-bbb…', 'voice.speed': 1.25}）
  PASS  payload_values_contains_all_implemented_fields（values=32）
  PASS  payload_needs_restart_marks（needs_restart=['brain.model', 'brain.api_key', 'voice.speed']）
  PASS  dialog_accepted_and_closed（result=1 visible=False）
  PASS  save_log_says_not_writing_config（log=["[settings] 保存草稿：changed=[...]；本窗不写 config.json（持久化/运行时 apply 待接线任务）"]）
  PASS  save_does_not_write_config_file（config.json 保存前后字节相同）
  PASS  save_does_not_change_cfg_memory（cfg.brain.model='' cfg.voice.speed=1.0）
  PASS  spy_cfg_no_set_no_save_calls（write_calls=[] save_ok=True）
  PASS  spy_cfg_used_readonly_get（get_calls=32（只读 32 个 schema 键））
  PASS  validation_blocks_bad_url（errors=["brain.base_url 必须以 http:// 或 https:// 开头（当前 'ftp://bad'）"]）
  PASS  validation_keeps_dialog_open（visible=True result=0）
  PASS  validation_blocks_bad_deepseek_key（errors=['brain.api_key：DeepSeek 的 key 以 sk- 开头；这段不像 key（检查是否贴错字段）']）
  PASS  validation_blocks_bad_hotkey（errors=["asr.hotkey 格式非法：'Ctrl+'（有空的键段；示例 Ctrl+Shift+Space，空串=不启用）"]）
  PASS  validation_blocks_empty_required_field（errors=['persona.user_name 不能为空']）
  PASS  spin_range_clamped（timeout_s(99999)→600）
  PASS  validation_passes_after_fix（save=True payloads=1）
  PASS  save_without_changes_no_callback（save=False status='没有改动（草稿未提交；可继续编辑或点「取消」）'）
  PASS  cancel_discards_draft（payloads=0 result=0）
  PASS  cancel_keeps_cfg_unchanged（cfg.brain.model=''）
  PASS  reset_restores_current_page_defaults（bad={}）
  PASS  reset_keeps_other_page_draft（brain.model='draft-model'（LLM 页草稿未被重置））
  PASS  reset_does_not_emit_payload（payloads=0）
  PASS  secret_field_starts_masked（echoMode=EchoMode.Password）
  PASS  secret_reveal_toggle（reveal=True remask=True）
  PASS  secret_cleaned_on_save（cleaned='sk-ddd…'）
  PASS  probe_button_disabled_by_default（enabled=False tooltip含tools/set_llm.py=True）
  PASS  probe_injected_called_with_connection_fields（calls=[('https://api.deepseek.com/v1', 'sk-eee…', 'deepseek-chat')]）
  PASS  probe_result_rendered（result='PASS：HTTP 200 首字节 5 ms（注入件，未联网）'）
  PASS  callback_exception_blocks_accept（save=False status="保存回调失败：RuntimeError('模拟接线回调失败')（草稿未提交）"）
  PASS  tray_default_stays_four_items_without_opener（labels=['显示宠物', '打开聊天窗', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_settings_signal_when_no_opener（signals=1（仅发信号，不擅自实现））
  PASS  tray_settings_item_appears_after_opener_injected（labels=['显示宠物', '打开聊天窗', '设置…', '静音（口型照发、不写声卡）', '退出']）
  PASS  tray_settings_action_calls_opener（opened=1）
  PASS  tray_set_settings_opener_adds_item_lazily（labels=[... '设置…' ...]）
  PASS  tray_lazy_opener_called（injected=1）
  PASS  pending_decisions_all_six_listed（keys=['theme', 'hotkey', 'apply_boundary', 'pack', 'crash_recovery', 'clear_history']）
  PASS  pending_decisions_all_not_decided（6 项全部 status=待用户拍板 且有说明）
  PASS  no_theme_implemented（主题未实现（待拍板））
  PASS  no_global_hotkey_listener_implemented（无 RegisterHotKey / 键盘库（热键监听留批次 C））
  PASS  no_autostart_registry_implemented（无注册表自启实现）
  PASS  no_clear_history_button_implemented（buttons=['显示', '测试连接…', '恢复本页默认', '取消', '保存草稿']）
  PASS  no_pack_or_crash_recovery_code_paths（本批无打包/崩溃恢复代码路径（notes 里只列待拍板说明））
  PASS  real_config_json_untouched（真实 config.json mtime 未变（config.json；测试只用 _s6-tmp 临时配置））
  PASS  no_exec_blocks_event_loop（SettingsDialog 源码无 exec(（offscreen 测试不阻塞））
  PASS  dialog_has_no_network_imports（设置窗不联网（probe 走注入接口））
------------------------------------------------------------------------------
settings tests: ALL PASS（78 项）
PY_EXIT=0
```

（上面为节选原样行；完整 78 项全部 PASS，`PY_EXIT=0`。stderr 里另有一些**预期**输出，均不影响 PASS：
offscreen 的 `QFontDatabase: Cannot find font directory …` 警告、若干条 `[settings] 校验未通过…`（校验用例
故意触发）、`[ui] 系统托盘不可用`（offscreen 无托盘）以及一条**故意**的回调异常 traceback
（`模拟接线回调失败`，测「回调失败不关窗」）。真实 `config.json` mtime 已在测试内断言前后不变。）

**回归（同窗口复跑，全部 PASS）**：

```text
tests/test_ui_s6.py    → ui tests: ALL PASS（60 项）        ← 托盘默认 4 项基线未回归
tests/test_integrate_quit.py → integrate quit tests: ALL PASS（6 项）
```

### 8.16.4 卡在哪 / 待接线（五段式④） @ 23:29

**1）托盘「设置…」真正可点还差 `host/ui/app.py` 的 2 处接线（不在本任务写作用域；不是 main.py）**
- 本批只改了 `host/ui/tray.py`：入口机制已就绪（注入 opener 即出现并生效），但 `UiBridge` 在 **`host/ui/app.py`**
  （不是 `host/main.py`）里构造 `TrayController(muted=…)`，没传 `settings_opener`，所以**当前真机重启后菜单仍是 4 项**。
- 建议 Lead 派「接线任务」时给 teammate 的精确改法（2 处，均 `host/ui/app.py`）：
  ```python
  # ① UiBridge.__init__（约 L219）
  self.tray = TrayController(muted=bool(cfg.get("voice.mute", False)),
                             settings_opener=self.open_settings)
  # ② UiBridge 新增两个方法
  def open_settings(self) -> None:
      from host.ui.settings import open_settings
      self._settings_dialog = open_settings(self.cfg, parent=self.chat,
                                            on_save=self.on_settings_saved)

  def on_settings_saved(self, payload: dict) -> None:
      log.info("[ui] 设置草稿 payload（draft_only=True）：changed=%s", sorted(payload["changed"]))
      # 持久化 + 运行时 apply 属下一任务：按用户对「即时生效边界」的拍板再定；
      # 最小版：逐键 self.cfg.set(key, value, save=True)；voice.mute 可直接复用 apply_mute_runtime。
  ```
  也可以先只接 ①（入口能开窗，on_save 用默认「只记日志」的 `log_draft_payload`），**持久化等用户拍板**。
- 备注：`host/ui/app.py` 与 task-1 的 `host/main.py`（日志管道）不是同一文件；但两者都在批次 C 范围，
  Lead 可把「设置入口接线 + 日志/崩溃恢复」合并为一个集成任务，避免双写冲突。

**2）`host/ui/__init__.py` 的模块清单**还没加 settings 描述（不在写作用域；接线任务可顺手补 2 行 docstring）。

**3）页②「测试连接…」默认 disabled**：等接线任务注入非阻塞 probe（QThread 包装 `tools/set_llm.py::_probe`）；
本批只提供接口 + 假 probe 测试（不联网）。

**4）6 个待用户拍板点（未擅自动，只在 UI/文档留标注 + 接口）**：

| # | 拍板点 | 本批「已留接口/标注」 | 本批**没做**什么 |
|---|---|---|---|
| 1 | 设置「即时生效」边界 | schema `needs_restart` 标记 + payload `needs_restart` 列表；页头提示「v1 启动时读取」 | 不做运行时重建/lifecycle；保存只产 payload |
| 2 | 主题（浅/深） | `PENDING_DECISIONS["theme"]`；界面先固定浅色显式配色 | schema 不含 `ui.theme`，不做双主题样式体系 |
| 3 | 热键方案 | 页③展示/校验 `asr.hotkey` 字符串（格式校验）+ 字段 `pending` 说明 | 不注册热键（无 RegisterHotKey/键盘库） |
| 4 | 打包形态/体积 | `PENDING_DECISIONS["pack"]` 说明 | 无 `tools/pack.py`、无首启引导、不碰模型资源 |
| 5 | 崩溃恢复语义 | `PENDING_DECISIONS["crash_recovery"]` 说明 | 无 `_data/host.lock`/退出检测/安全模式 |
| 6 | 「清空历史」语义 | `PENDING_DECISIONS["clear_history"]` 说明 | 无清空按钮/不碰 DB（聊天窗未改） |

> 以上 6 点建议 Lead 统一问用户后再派批（S6c §8.15.3 原清单 + 本表一一对应）。

### 8.16.5 下一步（五段式⑤） @ 23:29

1. **Lead**：派「接线任务」到 `host/ui/app.py`（改法见 8.16.4-1）；若同日做 task-1 日志管道后的集成，
   把 `host/ui/app.py` 与 `host/main.py` 的改动排成同一个人的顺序步骤（同一系统区域，避免双写）。
2. **用户拍板 6 点**后：按结论决定 ①是否要运行时 apply 层（payload 已带 needs_restart）；②热键是否用
   RegisterHotKey（批次 C）；③主题（批次 B/D）；④清空历史语义（批次 B）。
3. **批次 B**（§8.15.2）：其余 3 页（感知与主动 / 聊天与显示 / 关于）+ 托盘常听开关 + 聊天窗重发/清空；
   设置窗框架与 3 页可作为其落点（新增 `Page` + 字段即可，无需动框架）。
4. 设置窗**暂时不建议在真机上手动打开**（入口未接线；命令行能开但会弹窗，等接线任务后在托盘里点）。

---

## 8.17 task-20 修复：聊天窗回复「部分字缺失」而 pet 气泡正常（流式/最终文本分歧）· @ 10:51

> 执行者：teammate `s6d-sync`。用户 2026-11-23 10:37 真机反馈：「聊天框内会出现回复字体缺失，但字幕（pet 气泡）正常」；
> 补充确认是**部分字缺失**、无 emoji/特殊字符、「日志那边也能看到」（最终文本完整）。
> 写入：`host/ui/chat.py`、`host/ui/app.py`、`shared/config.py`、`tests/test_ui_s6.py`、`docs/analysis-chat-text-s6.md`（新建）、本文件。
> **未改** `host/integrate.py`、`host/main.py`、真实 `config.json`、`shared/contracts*`（契约 v3 零改动）；未重启/未杀用户实例、测试全程 offscreen。

### 8.17.1 根因（已确定性复现，不是猜） @ 10:51

**流式文本 ≠ 后处理最终文本时，聊天窗只显示已发出的流式前缀，且尾量补发条件也不成立 → 永久缺字。**
气泡/DB/日志走 `done["text"]`（`clean_reply` 最终文本）所以正常；聊天窗只吃流式 delta。

机制（`host/brain/turn.py`）：
1. `:364-379` 每段 token 算 `preview = stream_safe_clean(已收到原文)`，**仅当 `preview.startswith(emitted)`**
   才发 `delta = preview[len(emitted):]`；
2. `:399` 收尾 `final_text = clean_reply(raw_text)`；
3. `:447-451` 尾量补发**同样要求 `final_text.startswith(emitted)`**。

而 `clean_reply` 不是前缀单调的。典型（真机截图同款）：
`raw` 先到 `"那、"` → 发 `"那、"`；再到 `"那、那个……"` 时 `_collapse_stutter` 把 `"那、那个"`→`"那个"`、
`_LEADING_FILLER_RE` 再把句首 `"那个……"` 删光 → preview 变 `""` → `startswith` 不成立 → **此后 delta 全停**；
收尾 final=`"浅仓同学，晚上好。"` 也不以 `"那、"` 开头 → 尾量不补 → 聊天窗只剩 `"真白：那、"`。

确定性复现（真实 `host.brain.postprocess` 公开函数，@10:47@offscreen）：
```text
① 真机同款根因（真实 postprocess 函数）:
   deltas = ['那、'] | emitted = '那、' | final = '浅仓同学，晚上好。'
   final.startswith(emitted) = False → 旧代码尾量不补，聊天窗永久停在 '那、'
② 修复前式行为（流式中） plain = '\n仓田真白：那、'
③ 修复后（turn_done 带 reply） plain = '\n仓田真白：浅仓同学，晚上好。\n'
   逐字含最终文本 = True | 无流式残片 = True | 调试系统行 = False
④ 流式正文字体族 = ['Sans Serif', 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', 'PingFang SC', 'Noto Sans CJK SC', 'Noto Sans SC']
```
同类必中：`嗯、嗯……我在听。`→只剩`嗯、`（缺 7 字）；`我、我……今天有点累。`→只剩`我、`（缺 9 字）。
真机 10:17–10:36 六轮每轮都收到 20/25/25/9/2/2 段 delta 且无分发异常（`_data/logs/run-20261123-101607.log`），
排除「事件丢失」；用户已排除 emoji/特殊字符；`_escape` 只用于用户/系统行（回复正文是 `insertText` 纯文本），排除 HTML 吞字。
字体族缺失是**次要观感风险**（原 QTextCharFormat 只有颜色没字体族），不会让整段字消失，本轮一并兜底。

### 8.17.2 改了什么（五段式：做了什么） @ 10:51

| # | 文件 | 改动 |
|---|---|---|
| ① | `host/ui/chat.py` | `begin_stream()` 记录流式正文起点 `_stream_start_pos`（「真白：」之后）；新增 `replace_stream_body(final_text)` + `end_stream(final_text: str | None = None)`：给 final_text → **整段替换**该条正文（逐字=权威最终文本，前缀/历史不动）；流未开始但给了 final → 补一条完整回复行（不插空「真白：」）；`None` 保持旧行为。`_fmt()` 显式 `setFontFamilies([系统 UI 字体, Microsoft YaHei UI, Microsoft YaHei, …])` 作字体 fallback 兜底。 |
| ② | `host/ui/app.py` | `UiIntegration._run_turn` 的 `turn_done` 事件新增 `"reply": result["text"]`（助手最终文本；`"text"` 仍是用户输入，勿混淆）；`_dispatch` 的 `delta_end` **不再提前 `end_stream()`**，改在 `turn_done` 用 reply 校正；`_finish_stream()` 统一收尾（无 final 时保留旧行为）。**主动台词**（`_run_proactive` 复用 `_echo/_echo_end` 但没有 `_run_turn`）由 `_echo_end` 补一条 `turn_done`，否则流式状态永不闭合、下一条回复会拼到同一行。 |
| ③ | `shared/config.py` | 新增 `ui.debug_turn_notes`（默认 **False**）：`turn_done` 的「（动作：…）outcome=…」调试系统行只在 true 时追加（用户 11-23 明确要求默认不显示；排查时 config.json 置 true 即可）。 |
| ④ | `tests/test_ui_s6.py` | 更新事件泵断言（默认无调试行/开关开才有）；新增 3 个测试：`test_stream_final_text_reconciliation`（根因确定性复现 + 逐字一致 + 多轮无吞字 + 无未闭合流 + 字体族）、`test_turn_done_event_carries_reply`（事件字段契约）、`test_proactive_echo_emits_turn_done`（主动台词闭合）。 |

`docs/analysis-chat-text-s6.md` 新建：完整证据链/复现/排除候选/修复/验证边界（本文件只留摘要）。
**`config.json` 未改**：默认 False 由 DEFAULTS 兜底（ConfigManager 深合并），无需动用户正在使用的文件。

### 8.17.3 自证输出（原样 stdout，@10:49–10:50） @ 10:51

```text
cd app; $env:QT_QPA_PLATFORM='offscreen'; D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 -u tests/test_ui_s6.py

  PASS  ui_bridge_delta_to_chat_window_streaming（streaming history='\n仓田真白：那、'）
  PASS  ui_bridge_turn_done_replaces_stream_with_final_text（history='\n仓田真白：浅仓同学，晚上好。\n'）
  PASS  ui_bridge_debug_notes_hidden_by_default（history='\n仓田真白：浅仓同学，晚上好。\n'（ui.debug_turn_notes=False））
  PASS  ui_bridge_debug_notes_shown_when_enabled（history='\n仓田真白：嗯……\n（动作：smile） outcome=ok'）
  ...
  PASS  root_cause_stream_prefix_diverges_from_final（deltas=['那、'] emitted='那、' final='浅仓同学，晚上好。'（旧逻辑：聊天窗停在 emitted，final.startswith(emitted)=False → 缺 9 字））
  PASS  chat_stream_reconciled_to_final_text_exact（history='你：在吗\n仓田真白：浅仓同学，晚上好。\n'）
  PASS  chat_user_line_kept_before_reconciled_reply（history='你：在吗\n仓田真白：浅仓同学，晚上好。\n'）
  PASS  chat_multi_turn_no_char_loss（missing=[] stale=[]）
  PASS  chat_no_stream_left_open
  PASS  end_stream_without_active_stream_appends_full_reply（history='\n仓田真白：补发的完整回复\n'）
  PASS  end_stream_without_stream_and_no_final_is_noop
  PASS  chat_plain_format_has_explicit_font_family（fontFamilies=['Sans Serif', 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', 'PingFang SC', 'Noto Sans CJK SC', 'Noto Sans SC']）
  PASS  turn_done_has_reply_field（events=[{'k': 'turn_done', 'text': '你好', 'reply': '嗯……我在听。', ...}]）
  PASS  proactive_echo_emits_turn_done_for_stream_close（events=[delta, delta_end, turn_done reply='主动说一句']）
----------------------------------------------------------------
ui tests: ALL PASS（72 项）
```

**回归（全部 PASS）**：
```text
tests/test_ui_s6.py            → ui tests: ALL PASS（72 项）      ← 连跑 2 次（该测试有 offscreen 偶发崩溃史，本次稳定）
tests/test_memory_ui_s4m.py    → memory tests: ALL PASS（138 项） ← 用了 UiBridge/UiIntegration 的回归
tests/test_bubble_sync.py      → bubble sync tests: ALL PASS（8 项）
tests/test_integrate_quit.py   → integrate quit tests: ALL PASS（6 项）
tests/test_settings_s6.py      → settings tests: ALL PASS（78 项）
```
未触碰用户 10:16 启动的实例（PID 未动）、未起停 TTS/docker 等外部服务、未写真实 config.json。

### 8.17.4 卡在哪 / 边界（五段式：卡在哪） @ 10:51

1. **用户当前实例是旧代码**（10:16 启动，HEAD 为修复前版本）→ **需重启 `run.cmd` 才生效**；本轮边界禁止重启/杀实例。
2. 若重启后仍复现缺字：请用户截「聊天窗该条 + 同刻气泡」图，并贴该轮日志
   `[turn #N] 收尾` 与 `[ui] 回合收尾` 两行（带 trace）——按 trace 可区分是流式停发还是别的显示问题。
3. 同文件观察（本任务范围内顺手处理）：`app.py::_dispatch` 的 turn_done 调试系统行已收进
   `ui.debug_turn_notes` 开关、**默认关**（用户 11-23 要求）；若用户还想要「回合完成」提示可后续单独精简。
4. 字体族只是兜底（不改变字号/配色）；若用户重启后仍觉得聊天窗字体与气泡不一致，再单独开小任务对齐字号。

### 8.17.5 下一步（五段式：下一步） @ 10:51

1. Lead 复核 diff 后交用户**重启验收**：观察聊天窗回复是否逐字完整（尤其模型以「那、那个/嗯、嗯/我、我」开头的轮次）。
2. 验收通过后合并回主线（Lead 统一 commit；本轮按要求未 commit）。
3. 后续可选项（不阻塞）：把 `stream_safe_clean` 的「前缀不单调」问题也在 brain 侧收敛（如流式阶段不做会回改前缀的规则），
   本任务只做聊天窗侧权威校正（改动最小、不动 brain 行为）。

---

## 8.18 task-22（Lead 原称 task-23）修复：语音用户话术显示到聊天窗 + 「新聊天」按钮/清屏 · @ 11:29

> 执行者：teammate `s6d-sync`。用户 2026-11-23 反馈：「她用语音说话、真白能正常回复，但**聊天窗里没有她说的那句**」；
> 另要求新增「**开启新聊天**」（且与记忆库适配）。后端三项已由 Lead 在 `3ff045c` 提交（`_echo_user` /
> `_notify_new_chat` / `start_new_conversation`，含回合期间暂停常听）。
> 写入：`host/ui/app.py`、`host/ui/chat.py`、`tests/test_ui_s6.py`、本文件。
> **未改** `host/integrate.py`、`host/memory/db.py`（后端已提交，本次只接 UI）；未 commit、未重启/未杀用户实例、测试全程 offscreen。

### 8.18.1 做了什么（五段式①） @ 11:29

**A. 语音用户话术显示（用户截图问题）**
- `UiIntegration._echo_user(text)`：覆写后端钩子 → `inbox{"k":"user","text":...}`（只发事件，不写 stdout）；
  空文本忽略。**只有语音路径**调用它（真机日志 `_voice_event_loop` 在 `FinalTranscript` 后调用，`3ff045c` 已提交）。
- `UiBridge._dispatch` 新增 `kind=="user"` → `chat.append_user(text)`（蓝字「你：…」）。
- **不重复**：文本框输入路径 `ChatWindow.submit_text()` 已经自己 `append_user`，不会再走 user 事件
  （测试 ④ 断言「键盘消息」只出现 1 次）。
- 真机背景：用户当前实例 11:18 启动，早于后端 `3ff045c`(11:26) → 当时后端**根本没有调用 `_echo_user`**
  （日志无 `[听] 用户说`），所以聊天窗没有语音那句；本次 UI + 后端都就位后重启即可见。

**B.「新聊天」按钮 + 清屏（用户需求）**
- `host/ui/chat.py`：
  - `ChatWindow` 新增信号 `new_chat_requested`；标题栏右侧新增「新聊天」按钮（`#ChatNewChat`；
    清屏属破坏性操作，放标题栏不挤发送行、不易误点），点击 → 发信号；
  - 新增 `clear_history()`：清空 `history` + 复位流式状态（`_streaming=False`、`_stream_start_pos=None`）+ 滚动条回顶；
    **不碰 DB/记忆/会话**；提示行文案更新为「… · 新聊天（长期记忆保留） · …」。
- `host/ui/app.py`：
  - `_wire_signals`：`chat.new_chat_requested → on_new_chat`；
  - `on_new_chat()`：投递 `integration.start_new_conversation()` 到 asyncio 线程（`_submit_coro(..., "new_conversation")`）；
    asyncio 线程未运行/启动中 → 只提示「稍后再点」不入队（避免后端未就绪误清屏）；
  - `UiIntegration._notify_new_chat(conv_id)`：覆写后端钩子 → `inbox{"k":"new_chat","conv_id":...}`；
  - `_dispatch` 新增 `kind=="new_chat"` → `clear_history()` + 系统行「—— 新聊天开始（长期记忆保留）——」
    + 复位流式 delta 计数 + 日志 `[ui] 新聊天已清屏 conv_id=...`；
  - **记忆库适配**：若记忆库窗开着 → `dlg.request_refresh()`（注入预览按最新会话拼，新会话后刷新；
    长期记忆/关系/心情不受影响；窗口没开就不查，省一次 DB 读）。
- 后端语义复用（已提交，不在本轮改）：新 conversation 行 + 打断当前回合 + 旧会话保留 + 长期记忆/抽取水位不重置。

### 8.18.2 接口/事件契约变了什么（五段式②） @ 11:29

| 方向 | 事件/接口 | 说明 |
|---|---|---|
| 后端→UI | `{"k":"user","text":<语音文本>}` | 来自 `Integration._echo_user`（UI 覆写）。**仅语音/热键输入**；文本框不走 |
| 后端→UI | `{"k":"new_chat","conv_id":<int>}` | 来自 `Integration._notify_new_chat`（UI 覆写），清屏+系统提示 |
| UI→后端 | `UiBridge.on_new_chat()` → `Integration.start_new_conversation()` | 走现有 `_submit_coro`（asyncio 线程，Qt 不阻塞；失败只记日志） |
| Qt 信号 | `ChatWindow.new_chat_requested` | 新增；按钮点击发出，UiBridge 接线 |
| Qt API | `ChatWindow.clear_history()` | 新增；清屏+复位流式状态（不碰数据层） |

契约 v3 未改（无新总线消息，纯进程内 inbox 事件）；`tests/test_ui_s6.py` 由 **72 → 85 项**。

### 8.18.3 自证输出（五段式③，原样 stdout @11:27–11:28） @ 11:29

```text
cd app; $env:QT_QPA_PLATFORM='offscreen'; D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 -u tests/test_ui_s6.py

  PASS  voice_echo_user_puts_inbox_event（events=[{'k': 'user', 'text': '小真白，今天好累'}]）
  PASS  voice_user_text_visible_in_chat（history='你：小真白，今天好累'）
  PASS  notify_new_chat_puts_inbox_event（events=[{'k': 'new_chat', 'conv_id': 42}]）
  PASS  new_chat_precondition_streaming
  PASS  new_chat_clears_history（history='—— 新聊天开始（长期记忆保留）——'）
  PASS  new_chat_system_line（history='—— 新聊天开始（长期记忆保留）——'）
  PASS  new_chat_resets_stream_state（streaming=False）
  PASS  new_chat_stream_after_clear_ok（history='—— 新聊天开始（长期记忆保留）——\n仓田真白：新一轮回复\n'）
  PASS  new_chat_button_emits_signal（signals=1 button='新聊天'）
  PASS  new_chat_button_label_and_object_name
  PASS  new_chat_button_submits_backend_call（submitted=['new_conversation']）
  PASS  text_input_user_line_once（history='你：键盘消息还在启动中，稍等一下再发…'）
  PASS  voice_event_adds_its_own_user_line（history='你：键盘消息还在启动中，稍等一下再发…你：语音消息'）
----------------------------------------------------------------
ui tests: ALL PASS（85 项）
```

**回归（全部 PASS，连跑 2 次稳定）**：
```text
tests/test_ui_s6.py            → ui tests: ALL PASS（85 项）
tests/test_integrate_quit.py   → integrate quit tests: ALL PASS（6 项）
tests/test_memory_ui_s4m.py    → memory tests: ALL PASS（138 项）
```
（均 `PY_EXIT=0`；未弹真窗、未出声、未联网、未碰真实 DB/config、未重启用户 11:18 实例。）

### 8.18.4 卡在哪 / 边界（五段式④） @ 11:29

1. **需用户重启验收**：用户当前实例 11:18:33 启动，早于后端 `3ff045c`（11:26）与本次 UI 改动 →
   必须重启（建议 `run-voice.cmd`）才能看到：① 语音说完后聊天窗出现「你：<识别文本>」；
   ② 点「新聊天」→ 清屏 + 「—— 新聊天开始（长期记忆保留）——」，之后对话照常、长期记忆仍生效。
2. 语音那句显示的是 **ASR 最终转写**（可能有个别识别错误，如真机 11:18 把 "Goodbye" 识别成 'Goodebye.'），
   属 ASR 准确度问题不是显示问题；若用户觉得识别差，另开 ASR 任务。
3. 「新聊天」不删旧会话（DB `conversations/messages` 保留）、不清长期记忆、不动抽取水位 —— 后端语义已确认；
   聊天窗只清显示。若用户要「彻底清空历史/记忆」是另一需求（此前的待拍板点 ⑥），本轮不做。
4. 记忆库窗若开着会自动刷新一次（注入预览基于最新会话）；没开就不查。

### 8.18.5 下一步（五段式⑤） @ 11:29

1. Lead 复核 diff → 交用户**重启验收**（`run-voice.cmd`）：语音显示 + 新聊天 + 长期记忆仍生效。
2. 验收通过后 Lead 统一 commit（本轮按要求未 commit）。
3. 可选后续：语音用户行与文本用户行加个小图标区分来源（当前都是「你：」）；或 ASR 识别质量（另任务）。
4. 之前 task-20 的聊天窗缺字修复也在本次重启中一起验收（同文件 `host/ui/chat.py`）。




