# §A · 2026-11-19 23:12 交接（现任首脑 → 新首脑，**先读这一节**）

> 一句话：项目已到 **M4 完成、SenseVoice ASR 已验收并切默认、右键聊天窗已修、口型实验已按用户要求回滚** 的状态；
> 当前没有进行中的共享任务，teammates 全部待命；新首脑接手后主要做 **用户真机验收 + 后续体验/打包阶段**。
> 本文件旧的 2026-11-17 版交接保留在下面（**已过时，只作历史**）；当前状态以 `docs/LIVE-STATE.json` + 本节为准。
>
> **⚠️ 2026-11-19 23:35 第三任首脑接手后增量（以 `LIVE-STATE.json` + `progress-lead.md` §15–§18 为准）**：
> 7 套基线全绿；**D-051（右键菜单 kime 盖 smile01）已修并提交 `f54acbe`**；**D-054（表情恢复 OverflowError）已修并提交 `59a8bfd`**；
> **日志管道已重做**（host 内 UTF-8 FileHandler → `_data/logs/run-*.log`，旧 `logs/` 不再写）；**ACL 环境债已修**（KWS skip 消失，ASR 36/36 真跑）；
> **vulkan 对比已完成=负结果，保持 CPU**；**M5 批次 A 切片1**（设置窗地基+3页+托盘「设置…」入口）已提交 `994ca3a`/`cec3e00`（v1 保存不写 config，6 拍板点待用户）。
> 下文 A1 的 HEAD、A3 的部分"待办"、A5 的批次 A/C 部分条目已过时——以增量与 LIVE-STATE 为准。

## A1. 当前基线
- **git**：`D:\mashiro dsh\app\.git`（A1 原文写于交接时 HEAD `3571a94`；**接任后已推进**：见 `git log --oneline`，最新为 `65dfcee` 日志管道）。`.gitignore` 已排除 logs/_data/config.json/模型大资源；工作区应干净。
- **解释器**：只用 `D:\mashiro dsh\.venv\Scripts\python.exe`（3.12）。
- **运行**：`run.cmd`（host+pet 两进程；TTS 9880 通常已由外部提供，别乱起停）。
- **配置现状**（`config.json` 覆盖优先）：`asr.backend="sensevoice"`、`asr.backend_fallback="faster-whisper"`、`voice.lip_max_open=0.55`（回滚后）、`senses.bucket_minutes=60`、`pet.scale=1.0`、`models.models_dir=.../models_patched`。

## A2. 已完成（按分支）
| 分支 | 状态 |
|---|---|
| S1 控制/架构 | 本会话（旧首脑）＋用户手动源码顾问会话（review-S1/replies-S1） |
| S2 载体 | ✅ D-049/D-050 交付：A′ 锁脸、右键「打开聊天窗」修复（取点落模型外→bbox 多候选+warning，`tests/test_menu_s2.py` 4 条 PASS，**用户已确认修好**）、`--mouth-probe` 口型只读探针。**口型行为实验已回滚（D-053）** |
| S3a 听 | ✅ SenseVoiceSmall(llama.cpp/GGUF) 后端验收：`tests/test_voice_asr_s3a.py` **36/36**；真机直比 SV 准确度更好、启动 1.23s vs whisper 4.76s、端到端说完→出字 938–1125ms；**默认已切 `asr.backend=sensevoice`**（失败自动回退 whisper；回滚一行）。资源 `resources/asr/funasr-llamacpp/`（761.5MB，gitignore；CUDA 版 exe 即使 CPU 也需两个 cublas DLL）。真麦验收未做 |
| S3b 说 | ✅ 前期 D-006o 已验收（prefetch 句间 0 空隙、真 GSV 数字在 progress-S3b） |
| S4 大脑 | ✅ 人设/记忆/emotion/动作词表 v2 锁定；D-043b 连续动作不重复 |
| S5 感知/主动(M4) | ✅ 阶段1+2 交付并复核：2s 只读采样（0.594ms）、bucket（**配置 60min**）、`state_block ≤400字`、15s 本地规则、命中才 1 次 aux（≤1200字）、契约 v2 零改动、10 套回归绿。真机 1h 观察待用户 |
| S6 界面/集成 | 🟡 D-006n（TTS 自愈/气泡 ttl/idle 表情）已核验通过（s6c-sync 只读复跑 9/8/6/60 全 PASS）；M5 剩余未做 |
| S7 语音卫生 | ✅ 前期任务完成，待命 |
| S8 双端 | ⬜ 未启动 |

## A3. 用户当前诉求 / 最近反馈（务必优先响应）
1. **右键「打开聊天窗」已修好**（用户确认）——若回归，先查 `_data/logs/run-*.log`（新管道；旧 `logs/` 为历史）是否有 `<- pet.hit`，再查 pet 侧 warning。
2. **口型**：用户决定**自己用载体会话（S2）测**；主线已在 `3571a94` 回滚为「改上限之前」：hold 嘴部参数恢复锁定、`voice.lip_max_open=0.55`。**不要再主动改口型行为**；若用户提出，走 S2 + 用户实测。
3. **表情观感**：用户 23:0x 觉得「表情变了」——已回滚口型实验；注意启动后**第一轮对话前是中性脸**（idle `smile01` 在回合收尾才恢复）。根因两条**均已修复（23:29–23:30）**：① 按右键「打开聊天窗」后变「kime/生气脸」（菜单两次合成 hit 误触发本地点击反应，region=head → `kime01` hold 5s 盖掉 `smile01`）→ **D-051 提交 `f54acbe`**；② 永久表情 `inf` 吞掉临时 hold → 表情恢复定时器 `OverflowError`（每轮动作/真实点击）→ **D-054 提交 `59a8bfd`**。真机观感待用户重启确认；若仍有异常 → S2。
4. **ASR 真麦**：默认 SenseVoice；命令：`cd "D:\mashiro dsh\app"; D:\mashiro dsh\.venv\Scripts\python.exe host/voice/selfcheck_s3a.py --mic 10 --device 1`（说「小真白，你好」）。**仍未做——当前唯一遗留的人肉验收项**。
5. **vulkan 包**：**已完成（task-17 @23:28）**——同一 gguf 文本与 CPU 逐字一致，但推理慢 3.0–3.8×、墙钟 2.1–2.7×、启动 +0.26s → **默认保持 CPU**；包归档 `resources/asr/funasr-llamacpp-vulkan/`（gitignore，50MB 可删）。
6. **M4 观察**：重启挂 1 小时左右，grep `[senses]`/`[proactive]`/`[autonomy]`（**新日志：`app/_data/logs/run-*.log`**）；预期最多 1 次合适主动。
7. **日志管道（批次 C 硬伤）**：✅ **已重做（`65dfcee` @23:33）**——host 内 UTF-8 FileHandler 直写 `_data/logs/run-*.log`（无 BOM、不折行），run.cmd 纯 ASCII 重写只留启动/退出提示 + stderr 原生捕获 `console-<ts>.log`；**下次重启起不再有中文错码 / 120 字截断**。

## A4. Teammates（Agent Team，Lead 可 spawn/send_message；除注明外全待命）
- `s3a-asr`：task-14 完成待命（vulkan 对比/ASR 问题找它）。
- `s5-senses`：task-13 完成待命（M4 阶段3：冷却持久化 db.kv、误判补 app_map、设置项接入）。
- `s6c-sync`：可能仍在收尾（复核 D-006n 真机日志 + 整理 M5 缺口清单，见 progress-S6）。
- `s6d-sync`、`s6b-ui`、`s7-hygiene`：待命。
- **用户手动会话**：S2（载体，文件 `progress-S2.md`）、S3b（说）、S1（源码顾问，`review-S1.md` ↔ `replies-S1.md`，最近第十轮口型调查已答复）。
- 任务板：task-13、task-14 均 completed；无 in_progress。

## A5. 待办优先级（建议顺序）
1. 用户真机验收：SenseVoice 真麦、M4 1h 观察、右键复验（已 OK）。
2. 表情观感异常（若重启后仍在）→ S2 查；不要主线自己改 pet。
3. 口型后续 → 完全交用户 + S2（已在回滚状态）。
4. 环境债：`resources/asr/sherpa-onnx-kws-.../tokens.txt` ACL（WinError 5，影响部分老测试）；用 `diagnose-windows-sandbox-acl` skill 或重下权重；`_data/test-tmp/m700*` 同类。
5. 可选：vulkan ASR 对比；M4 阶段3（见 A4 s5-senses）；多屏 DPI 加固（S1 给过逐窗 `GetWindowRect÷geometry` 方案）。
6. **M5/S6 剩余**（详见 `progress-S6.md` §8.15 的 9 项缺口总表 + 批次 A→B→C→D）：
   - **批次 A（建议先做）**：设置窗地基 + 角色/LLM/语音 3 页 + 托盘「设置」入口 + `test_settings_s6.py`（约 1.5–2 天）；
   - B：剩余 3 页（感知与主动/聊天与显示/关于）+ 托盘全项（缺设置、常听开关）+ 聊天窗重发/清空；
   - C：热键 / 自启 / 单实例 / 崩溃恢复 / **日志管道修复（重要，见下）** / pet 守护；
   - D：打包 `tools/pack.py` + 首启引导（等用户点头）。
   - **日志管道硬伤（S6c 真机发现）**：run.cmd 的 PowerShell `*>>` 导致中文全错码 + **每行截断 120 字符**（trace/out/actions 尾部丢失）→ 建议 host 进程内写 UTF-8 FileHandler 到 `_data/logs/run-*.log`，run.cmd 只留控制台提示；顺带解决"非 run.cmd 启动无日志"。归入批次 C。
   - **6 个待用户拍板点**（即时生效边界/主题/热键方案/打包体积无 console/崩溃恢复语义/清空历史语义）在 `progress-S6.md` §8.15，派工前先问用户。
7. S8 双端（companion/APK）未启动。

## A6. 操作纪律（不变）
- 契约 v2 **不动**；改契约要 `PROTOCOL_VERSION+1` + 用户同意。
- 每次改动走 git（先 commit 基线，再改，可 `git checkout` 回滚）；config.json 不入库。
- **始终保持恰好一个**进度哨兵：`python tools/watch_progress.py --timeout 14400 --interval 10` 作为 DSH 后台任务；醒来后重挂。
- 分支/teammate：写作用域要明确 + 用共享任务板；用户在用机器 → 测试不弹窗、不起停 GSV。
- 用户偏好：**先排查再改**、真机验证、不要为小问题大改；口型/表情这类观感问题以用户实拍为准。

## A7. 交接后旧首脑（我）的位置
- 本会话仍由用户手动叫起；可作为「上一任首脑顾问」答疑。
- 文件渠道（可选）：新首脑把问题追加到 `docs/ask-oldlead.md`，我在 `docs/answer-oldlead.md` 回复（用户把问题转给我即可）；没启用就忽略。
- 不参与写代码/写 directive；避免与新首脑双写。

## A8. 新首脑开工自检清单
1. 读 `BRIEF.md`（历史坑）+ 本节 + `LIVE-STATE.json` + `BOARD.md`。
2. 跑基线测试（都在 `app/`，venv python）：`tests/test_senses_s5.py`、`tests/test_proactive_s5.py`、`tests/test_brain_s4.py`、`tests/test_integrate_quit.py`、`tests/test_tts_recovery.py`、`tests/test_voice_gsv_s3b.py`、`tests/test_voice_asr_s3a.py`（KWS 一条 skip 属 ACL 环境债）。
3. 检查 `git status --short` 是否干净（除 progress-S6）、job list 里是否恰好一个哨兵。
4. 向用户确认当前优先级（用户很在乎「先别乱改」）。

---

# 历史交接（2026-11-17 版，已过时，只作参考）

> 以下为旧首脑 2026-11-17 01:25 写、01:35 更新；其中状态/任务早已变化，**以 §A 为准**。

# 首脑交接（lead handover）· 旧首脑 → 新首脑

> 写给**接任的控制分支首脑**。读完这一份 + [`BRIEF.md`](BRIEF.md) + [`source-traps.md`](source-traps.md)，你就能接手。
> 旧首脑（本文件的作者）**继续以"顾问"身份待命**，渠道见 §9。
> 写于 **2026-11-17 01:25**，**最后更新 01:35**。**每条结论后面标了它的证据来源**：`[实测]` = 真机跑过、`[代码]` = 读过源码、`[汇报]` = 分支自证、`[待验]` = 还没验。

---

## §0 ⚠️ 交接期间的最后改动（新首脑必读，@ 01:35）

旧首脑在交接过程中又改了**一处**，与你可能已读到的旧描述冲突，以此节为准：

### 0.1 `persona.llm_custom_system_prompt` 已替换（config.json + shared/config.py）

- **原来**：`config.json` 里填的是 **QQ 机器人（persona-astrbot）那套 RP 指令**——「你扮演仓田真白/主动构思并推进剧情/你占主导」。
  它和 pet 原生人设（`A_仓田真白.md` + `soul.md`）**是两套东西**，会让口吻变成 RP bot。
- **现在**：改成**从 S4 人设文件派生**的版本（称呼规则/分寸/只说话/篇幅/叙事），正文在
  `shared/config.py` DEFAULTS + `config.json`（两处同一份）。
- **旧值备份**：[`docs/inputs/old-llm_custom_system_prompt.txt`](inputs/old-llm_custom_system_prompt.txt)（要回滚就照它写回）。
- **实测** `[实测]`：`--once "今天社团活动累死了"` → 「诶，社团活动……浅仓同学也在参加社团吗？我还以为你只专心学习呢。是做什么的社团？」
  （自然、用「浅仓同学」、无结巴、仅 1 个省略号）。
- **连带修正**：本文件 §8 与 `BRIEF.md` 原先写"两段人设正文为空、只有用户能给"——**已过时**：
  `custom` 段现在有值；`pov_custom_prompt`（浅仓月偏好画像）一直有值，现在保留不动。
- **未做**：没有按 S7 协议量化（见 §13.3），这条属于"用户直接要求"的例外，仍建议补 6 句×4 指标。

### 0.2 其它仍然有效的判断

§13.3 的 S7 越权改动**仍然待决策**（A/B/C 三选一），不要因为 §0 这条就认为 P8 已处理完。

---


## 1. 现在是什么状态（一句话）

**已经有"能对话、有声音、有口型、有气泡+动作+情绪、有托盘和聊天窗"的可运行程序**；
但**三个体验级 P0 里修好了一个、重写了一个、一个还没做**，且人设口吻刚改过**还没经过用户耳朵**。

## 2. 立刻能跑的东西（照抄）

```powershell
# 产品形态（托盘 + 聊天窗/打字框 + 真白窗口），TTS 未起时会自动拉起
cd "D:\mashiro dsh\app";  .\run.cmd

# 命令行形态（不开 UI，终端聊天）
..\.venv\Scripts\python.exe -m host.main --spawn-pet --chat

# 只跑一轮（自证/调试用；--port 0 避免端口冲突）
..\.venv\Scripts\python.exe -m host.main --once "今天好累" --port 0 --no-tts

# 语音后端（run.cmd 会自动拉；手动：
cd "D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50"; .\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880
```

- **唯一允许的解释器**：`D:\mashiro dsh\.venv\Scripts\python.exe`（系统 3.9 与 DSH 运行时的 python 都不行）。
- 看板：`http://127.0.0.1:8788/`（后台跑 `tools/live_server.py`，读 `docs/LIVE-STATE.json`）。
- 哨兵：`tools/watch_progress.py`（盯 `progress-*.md` 与 `review-*.md` 的 mtime，一有变化就退出→叫醒你）。
  **每次被叫醒读完 `.watch-last.md` 后要重新挂上**；只挂一个，别叠。

## 3. 三个体验级 P0（当前最高优先级）

| # | 问题 | 根因 | 状态 |
|---|---|---|---|
| P0-1 | 宠物窗口"只有半个头" | `QVBoxLayout` 覆盖了 `widget.setGeometry(-ox,-oy,…)` —— 窗口显示的是画布左上角 | ✅ **已修**（删布局改 `setParent+setGeometry`）`[汇报+实测]`；旧首脑看过窗口 PNG：全身完整 |
| P0-2 | 字打不进 / 光标不闪 / IME 不出候选窗 | **Windows 前台锁**：后台进程 `SetForegroundWindow` 被静默拒绝 | ✅ **已重写**（启动不抢前台；打开靠托盘/双击桌宠这类用户动作；`QTextEdit` 子类 + `viewport` eventFilter + `AttachThreadInput`）`[汇报]` 31/31 单测；**光标闪烁与 IME 候选窗仍需用户确认** `[待验]` |
| P0-3 | 宠物窗口关不掉（用户实机卡死，只能 taskkill） | 无边框+穿透+置顶**没留任何出口** | 🟡 **未做**：`directive-S2.md` **D-029**（模型上右键 → 隐藏宠物/打开聊天窗/退出；弹出菜单时临时取消穿透） |

## 4. 刚改完、还没被用户确认的（**接手第一件事：问用户口吻**）

**2026-11-17 01:1x 旧首脑改了两层**（用户反馈"结巴和口癖很严重""省略号尽量少用"）：

1. **人设**（`resources/characters/仓田真白/`）：
   - `A_仓田真白.md`：新增「说话方式铁律」（日常不结巴、结巴只在极限时允许一次）；删掉"省略号高频""日常结巴"的表行；"紧张→结巴加剧"改为"话变少/声音更小"；邀请/被夸/道歉等示例去掉重复音节。
   - `soul.md:31`：把"焦虑表现为结巴"改为"话变少、声音变小、迟疑，**不要把焦虑写成每句都结巴**"。
2. **输出后处理**（`host/brain/postprocess.py`）：`_collapse_stutter`（`那、那个`→`那个`）、`_LEADING_FILLER_RE`/`_INLINE_FILLER_RE`（句首/句中"那个/呃/唔"填充词去掉）、`_cap_ellipsis`（**全句最多 1 个「……」，句首省略号去掉**）。
   - 测试已同步更新（`tests/test_brain_s4.py`），`brain tests: ALL PASS`。
3. **真模型对照**：改前首句是「那个……浅仓同学，已经一点十八分了。」→ 改后「浅仓同学，已经一点十八分了。」

> ⚠️ **只改了当前角色「仓田真白」**。其它 100+ 角色的人设文件同样有大量"结巴/口癖"指令，换角色会原样复现。
> ⚠️ 这条改动**只经过本地收敛验证，没经过用户耳朵**。用户再听时仍觉得烦，就在 `postprocess.py` 里把 `_cap_ellipsis(out, 1)` 的 1 改成 0。

## 5. 谁在做什么 / 怎么跟他们说话

| 会话 | 类型 | 通道（你写 → 他读） | 当前任务 |
|---|---|---|---|
| **S2** 载体 `pet/` | **用户手动会话**，你**不能**发消息 | `directive-S2.md`（你写，最新在最上面） | D-030 已修 ✅；**D-029 右键菜单未做**；之后：D-019 `window.py` 对照表、9 条 source-traps 认领、30min soak 回填、`manual-checks.md` |
| **S6** 集成/UI `host/` | Agent Team（`s6-integrate`，可发消息） | `directive-S6.md` + `send_message` | D-006 已交付（31/31）；下一批：设置窗 6 页 / 日志 / 打包（用户说**暂不发布**，可缓） |
| **S1** 老首脑（顾问） | 用户手动会话 | 他写 `review-S1.md`，你写 `replies-S1.md` | 已交 3 批复核（含 13 条「源码里的坑」+ 3 个 P0 根因）；计划继续扫 Win32/降级路径 |
| **S3a/S3b/S4** | Agent Team（已下线） | `directive-*.md`（需要时 `send_message` 唤醒） | 全部验收通过：听 18/18、说 45/45、大脑 9/9 |
| **旧首脑（本文件作者）** | 顾问 | 你写 `docs/ask-lead1.md` 提问，我写 `docs/advice-lead1.md` 答 | 见 §9 |

**分工铁律**：契约（`shared/contracts.py`、`contracts.md`）只有首脑能改，改动必须 `PROTOCOL_VERSION += 1`；
分支只写自己目录 + `docs/progress-<自己>.md`；首脑写 directive / BOARD / BRIEF / source-traps / tests 基线。

## 6. 测试基线（接任第一步：跑一遍确认全绿）

```powershell
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"
& $py -m shared.contracts                    # self_check: OK
& $py tests/test_contracts_schema.py         # ALL PASS
& $py tests/test_bus_roundtrip.py            # ALL PASS
& $py tests/test_loopbridge.py               # ALL PASS
& $py tests/test_pet_bridge_s2.py            # ALL PASS
& $py tests/test_render_s2.py                # ALL PASS
& $py tests/test_voice_asr_s3a.py            # 18/18
& $py tests/test_voice_gsv_s3b.py            # 45/45
& $py tests/test_brain_s4.py                 # ALL PASS
& $py tests/test_ui_s6.py                    # 31/31
& $py tests/m0_smoke.py                      # ALL PASS 6/6（已加 --no-gui，不弹窗）
```

## 7. 必须知道的坑（血泪教训，按代价排序）

1. **`taskkill` 不要杀宽**：旧首脑清理进程时匹配过宽，把 DSH 自己的 job runner 一起杀了 → **harness 崩溃**。只按 PID 精确杀，且先确认不在 DSH 子进程树里。
2. **`.cmd` 里绝不能写中文**：cmd.exe 按 GBK 解析，UTF-8 中文被拆成乱码命令 → 双击闪退。已踩两次。`.cmd` 必须**纯 ASCII + CRLF**。
3. **`run.cmd` 不能往控制台回显日志**（PowerShell `Tee-Object`）：用户在控制台拖选文字 → 控制台进入选取模式 → **阻塞 stdout → 整个 Qt 程序冻住**（表现为"窗口在但打不进字"）。现在日志只写 `logs\run-*.log`。
4. **单实例守卫的 cmd 引用**：`cmd` 里 `\"` 不是转义；守卫的 PowerShell 片段必须**不含内层双引号**，且按 `Name -eq 'python.exe'` 过滤，否则会自匹配。
5. **自动化测试不许弹窗**：pet 的 GUI 是"置顶+穿透"真窗口，测试一跑就飘在用户屏幕上（用户投诉过两次）。测试用 `--no-gui`；真渲染自证用 `show=False`；隐藏窗口别用 `WA_DontShowOnScreen`（Windows 下 GL 初始化可能永不触发），用"挪到 -10000,-10000 + opacity 0"，断言用 `frameGeometry` 不相交（屏幕外 `isVisible()` 仍为 True）。
6. **`QVBoxLayout` 会覆盖 `child.move()/setGeometry()`**：布局独占子控件几何。C3 让"窗口≠画布"后必须无布局 + 手工 `setGeometry(-offset)`。
7. **Windows 前台锁**：后台进程 `activateWindow()` 静默失败 → 键盘/IME 都进不来。必须"用户动作触发开窗"。
8. **契约 v2 已冻结**：`pet.lip.at`/`seq`、`pet.ready.motion_groups`、信封 `trace`。不要私加字段。
9. **时间戳纪律**：所有条目带 `@ HH:MM`。旧首脑在时间上错过两次（日期差一天、时间写未来），都是别人抓的。
10. 更多 Qt/Windows/源码坑：见 [`source-traps.md`](source-traps.md)（含"我们自己的新增层"分类 F1-F3）。

## 8. 环境债 / 待用户的事项

| 项 | 说明 |
|---|---|
| **真麦克风未验证** | 用户定在 **9:00 之后**跑 `python host/voice/selfcheck_s3a.py --mic 10`（说「小真白」+ 一句话）。ASR 模块 18/18 已验收，缺的只是"真人对着麦"这一条证据 |
| **人耳验收** | 无爆音/无重叠、以及**口吻是否正常**（见 §4），机器证不了 |
| **人设正文两段为空** | `llm_custom_system_prompt` / `pov_custom_prompt` 为空，且不是任何来源包里的——**只有用户能提供**，不要替他编 |
| **junction 债** | `resources/models/mashiro` 是指向 `dig/models` 的 junction，打包会拿悬空链接（用户说暂不发布，可缓） |
| **GSV 不自启** | 9880 不在就跑"只出文字"降级，不崩；`run.cmd` 已自动拉起 `start-tts.cmd` |
| **首音 2.0–4.2s** | 预算 1.2s。S1 建议顺序：① `policy.min_chars` 4→2 或"短句不翻译用原语言合成"（最省 1.2s）② 翻译与 GSV 预热并行 ③ ack 池退第三 |

## 9. 两个顾问怎么用（**分工按"问题类型"，不是按资历**）

项目里会有**两个顾问**：S1（原始架构首脑，读过 `dig/` 源码）和 lead1（本文件作者，跑过全流程）。
**不要让两人互相审阅/互相转述**——那会变成三角循环。规则如下：

| | **S1 · 源码顾问** | **lead1 · 工程顾问**（本文件作者） |
|---|---|---|
| 独有价值 | **读过 `dig/app-320` 与 `dig/upstream` 源码**，能给行号、能把文档和源码对上 | 跑过全部流程：谁在做什么、哪些已验/未验、测试基线、时间线、协作坑 |
| 该问什么 | 移植是否等同源码 / 坐标与命中 / Qt+Win32 语义 / "源码里这里到底怎么写" / 死代码判别 | 项目状态与优先级 / 某份汇报可信吗 / 该派给谁 / 文档与流程 / 命令行与测试 / 交接 |
| **不该**问 | 项目进度、分工、优先级 | 源码细节（**我没读过全部源码，会凭记忆答错**——今天已经因此错两次） |
| 渠道 | 他写 `review-S1.md` → **你写 `replies-S1.md`** | 你写 `ask-lead1.md` → 我写 `advice-lead1.md` |
| 什么时候叫 | 有具体源码/移植问题时（**不要日常汇报给他**，他的价值在"核源码"） | 需要判断、复盘、写文档、核对汇报时 |

**冲突处理（重要）**：
1. 两人意见冲突时，**你（现任首脑）裁决**，不要来回问；
2. 裁决理由写进 `directive-<相关分支>.md` 或 `BRIEF.md`，**不要只在聊天里说**；
3. 若冲突是"源码事实"层面的，**以能给出 `文件:行号` 的一方为准**；
4. 两个顾问**不直接对话**，都通过你转述，避免循环。

**时效性纪律**（S1 踩过、我踩过）：
- 请顾问给结论时，**附上"观察时刻 + 相关文件 mtime"**；
- 顾问引用代码前**必须确认符号还在**（S1 曾据已不存在的 `build_track` 差点报"树断了"）；
- 顾问的回答默认是**点快照**，分支在持续改文件。

**成本控制**：两位顾问都按需调用。不要让 S1 做"日常巡检"；也不要让我做"源码考古"。


## 10. 给新首脑的第一小时

1. 跑 §6 全部测试，确认全绿；若有红，先别改别人代码，报用户。
2. 读 `directive-S2.md` 顶部三条（D-031/D-030/D-029），确认 S2 手上是什么。
3. 挂哨兵；然后**给 S2 一条**：只问 D-029 右键菜单进度。
4. **问用户两件事**：① 打字/光标/IME 现在行不行 ② 真白说话口吻还烦不烦。
5. 根据回答决定：P0-3 收尾 → 让用户体验 → 再规划 M4（感知主动）/M5（设置窗）。

## 11. 子智能体 / 后台服务 / S2 的交接（**换会话时会断的都在这一节**）

### 11.1 Teammate 是**会话内**对象，不会自动继承

旧首脑会话里的 `s6-integrate`（S6）以及更早的 `s3a-listen` / `s3b-speak` / `s4-brain` **都属于旧会话的 Agent Team**。
新会话不会继承它们；但**它们的全部产出都在磁盘上**（代码 + `progress-*.md` + `directive-*.md`），所以交接成本很低：

| 旧队友 | 它做完了什么 | 新首脑要做什么 |
|---|---|---|
| `s3a-listen` | 听：`host/voice/{capture,kws,vad,asr,service_listen}.py`，18/18 | 无。除非要在真麦/热键上续做，才 `spawn_teammate` |
| `s3b-speak` | 说：`gsv/viseme/player/splitter/translate/policy`，45/45 | 无（口型已移植 BandoriPet，勿再重造） |
| `s4-brain` | 大脑：`host/brain/*` + `host/memory/*`，9/9 | 无（人设正文缺两段，只有用户能给） |
| `s6-integrate` | 集成 + UI 第一批：`host/integrate.py`、`host/ui/*`、`host/main.py`，31/31 | 若续做设置窗/打包：**新开一个 teammate**（如 `s6b-ui`），上下文写进 `directive-S6.md`，让它先读 `progress-S6.md` §6/§7 |

**新首脑重建队友的标准动作**：

1. 先 `team_task_create` 建任务（写清写作用域：`write_scopes`）；
2. `spawn_teammate(name="s6b-ui", description=..., prompt=...)`，prompt 里必须包含：
   - 先读 `docs/directive-S6.md` 顶部 + `docs/progress-S6.md` §6/§7（历史上下文）；
   - 只写 `host/ui/**` + `host/main.py`（+ 自己的 progress）；
   - 一切命令用 `.venv` python；
   - 回执带 D 编号与 `@ HH:MM`；测试不许弹窗。
3. 队友的活干完 → 让它写 `progress-<sid>.md`，你复核后 `team_task_update complete`。

> **不要试图"迁移"旧队友**：它们的状态是会话内消息历史，迁移不了。**文件就是交接介质。**

### 11.2 任务板（team_task_*）也是会话内

旧会话的 `task-1…task-5` 不会出现在新会话的任务板里。
新首脑需要时自己建任务；**旧任务的状态已写进本文件 §3/§5 与各 `progress-*.md`，不需要恢复任务板。**

### 11.3 S2（用户手动会话）**完全不受影响**

S2 是用户自己开的会话，走**纯文件协议**：它读 `directive-S2.md`、写 `progress-S2.md`。
换首脑对它唯一的影响是**读它的人变了**——所以请用户对它说一句：

> 首脑换人了（新会话接手）。你继续按 `directive-S2.md` 干活、写 `progress-S2.md`；回执照旧带 D 编号和时间戳。

**新首脑接手 S2 的动作**：读 `directive-S2.md` 顶部三条 + `progress-S2.md` 最新回执 → 写新 directive（最新在最上面）。

### 11.4 后台服务会随旧会话退出（**必读**）

旧首脑跑的后台任务（GSV、看板、哨兵）**绑定在旧会话的 job runner 上**，换会话即终止。新首脑必须重启：

```powershell
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"
cd "D:\mashiro dsh\app"

# 1) 看板（http://127.0.0.1:8788/）
& $py tools/live_server.py --port 8788          # 后台任务

# 2) 哨兵（改完 progress/review 会叫醒你；只挂一个）
& $py tools/watch_progress.py --timeout 3600 --interval 5   # 后台任务

# 3) 语音后端（或让 run.cmd 自动拉起）
cd "D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50"
.\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880          # 后台任务
```

**检查是否已经在跑**：`Test-NetConnection 127.0.0.1 -Port 8788 / 9880`。

### 11.5 进程卫生（旧首脑踩过的坑）

- **不要宽泛 `taskkill`**：曾把 DSH 自己的 job runner 一起杀掉 → **harness 崩溃**。只按 PID 精确杀；
- 杀之前确认不是 DSH 子进程树里的；
- 正常情况下用户用托盘「退出」或 Ctrl+C 关程序，不要代他 kill。

## 12. 交接清单（新首脑签收用）

- [ ] §6 全部测试全绿
- [ ] 哨兵已挂（且只有一个）
- [ ] 看板 8788 已起；GSV 9880 状态已确认
- [ ] 已读 `directive-S2.md` 顶部三条 + `progress-S2.md` 最新回执
- [ ] 已问用户：打字/光标/IME + 口吻
- [ ] 已告知 S2「首脑换人」（用户转达）
- [ ] 已告知 S1「首脑换人、继续源码顾问」（用户转达）
- [ ] `LIVE-STATE.json` / `BOARD.md` 已按现实更新
- [ ] **已处理 §13.3 的 S7 越权改动疑点（见下）**

## 13. 原始框架对照：问题域 P1–P9 / 会话 S1–S8（`TASKS.md` §1/§2）

> **这张表是项目的原始分工，不要丢。** 新功能/新优先级都要能落回这张表里；落不进去说明是范围变更，要问用户。

### 13.1 问题域状态

| # | 问题域 | 归属 | 状态 |
|---|---|---|---|
| **P1** | 载体移植与窗口（LuaJIT+adapter+渲染控件+执行器；透明/穿透/拖拽/多屏） | S2 | 🟡 渲染/动作/口型/气泡/动效 ✅；窗口三个 P0 中"半个头"已修、"关不掉"未做；DPI 多屏 pending |
| **P2** | 常听语音输入（KWS/VAD/唤醒词/热键/本地 ASR） | S3a | ✅ 模块验收 18/18；**真麦待用户 9:00**；热键绑定未做（缺按键源） |
| **P3** | 语音输出（分句+GSV+队列+打断+口型） | S3b | ✅ 45/45；口型移植 BandoriPet 后端到端 `dropped_lip=0.00%`；首音 2.0–4.2s 待优化 |
| **P4** | 对话质量（编排/动作标签/情绪/人设/身份注入/记忆） | S4 | ✅ 9/9；真模型可用；**两段人设正文仍为空（只有用户能提供）** |
| **P5** | 主动性与感知（前台/进程/空闲 → 分类 → 规则 → 主动开口） | S5 | ❌ **未开始**（M4） |
| **P6** | 资源与换装（角色×服装索引/预取/缓存） | S2+S4 | 🟡 单角色单服装可跑；换装与预取未做 |
| **P7** | 集成与体验（托盘/设置/聊天窗/气泡/自启/崩溃/打包） | S6 | 🟡 托盘+聊天窗+`--ui` ✅；设置窗 6 页/自启/打包 ❌（**用户说暂不发布，打包可缓**） |
| **P8** | 语音卫生（结巴/重复语气词/省略号拖音）**延后** | S7 | 🟡 **被旧首脑提前动了，且方法越权 → 见 §13.3** |
| **P9** | 手机端/双端（companion 协议/TLS 配对/BPAT） | S8 | ❌ 未开始（加分项） |

### 13.2 会话状态

| 会话 | 目标 | 状态 |
|---|---|---|
| **S1** 控制/架构 | 定契约、搭骨架、验收分支 | ✅ 骨架完成；现在以**源码顾问**身份继续（`review-S1.md`） |
| **S2** 载体 | 移植 BandoriPet 载体层 | 🟡 见 P1；有 D-029/D-019/soak/manual-checks 待办 |
| **S3a** 听 | 常听 | ✅ 验收通过（真麦待用户） |
| **S3b** 说 | GSV 合成 | ✅ 验收通过 |
| **S4** 大脑 | 一轮对话端到端 | ✅ 验收通过（人设正文待用户） |
| **S5** 感知/主动 | 判断你在干什么并挑时机开口 | ❌ **未开工** |
| **S6** 界面/集成 | 托盘+设置+聊天窗+打包 | 🟡 集成 ✅、UI 第一批 ✅；设置/打包未做 |
| **S7** 语音卫生（延后） | 朗读层收敛（文本保人设），6 句 4 指标量化 | 🟡 **未按协议开工；旧首脑有越权改动，见 §13.3** |
| **S8** 手机端 | companion 协议 | ❌ 未开工 |

### 13.3 ⚠️ S7 越权改动（**新首脑必须处理**）

**背景（S7 卡原文，必须遵守）**：
- 口癖问题历史上**试过两次都被否决**：「删结巴+加完整句」→ 用户说「你用力过猛了，小白不会这么说话」；「往回收但示例每条加结巴」→ 「怎么退了」；
- 结论：**结巴/省略号不是 bug，是她的辨识度**；
- 正确做法是 **双轨**：**文本轨（气泡/聊天记录）原样保留**，只在**朗读轨**（喂 GSV 的文本，`host/voice/tts_text.py::normalize_for_tts`）收敛；
- 动人设的纪律：**只允许一次一处、追加在末尾、改完量指标**；不要删「浅仓同学/月」称呼规则；
- 验收要量化：固定 6 句 × 4 指标（平均字数、省略号率、结巴率、感叹号条数）× 3 轮取平均，改前/改后对照 + `实测样例.md` 人工"还是她"一票否决。

**旧首脑 01:1x–01:2x 实际做了什么（越权）**：
1. **改了文本轨**：把 `_collapse_stutter`/`_LEADING_FILLER_RE`/`_cap_ellipsis` 加在 `host/brain/postprocess.py::clean_reply` —— 它会同时作用于**气泡与聊天记录**，违反"文本轨原样保留"；
2. **按感觉改了人设**：直接重写 `A_仓田真白.md` 的 Layer 2（删表行、加"说话方式铁律"）与 `soul.md:31`，**不是"末尾追加一次一处"，也没有跑 6 句×4 指标**。
3. 当时的理由：用户实机反馈「结巴和口癖很严重」「省略号尽量少用，能正常说话就好」。

**新首脑要做的三选一（先问用户，再动手）**：
- **A（按 S7 协议纠正，推荐）**：把收敛从 `clean_reply` **移到朗读轨** `tts_text.normalize_for_tts`（`ENABLED` 打开）；**回滚**人设文件到改动前；按 6 句×4 指标做改前/改后对照；拿 `实测样例.md` 人工判断；
- **B（保留现状但补测量）**：保留当前实现，补跑 6 句×4 指标 + 人工"还是她"判定；若指标显著变差 → 回滚；
- **C（用户确认新方向）**：用户明确说"现在就要少省略号、不顾文本轨"，则把 A 的双轨改成单轨，但要**写进 TASKS.md 变更记录**（不要只留在聊天里）。

**注意**：`tests/test_brain_s4.py` 的断言已被旧首脑改成新行为（文本轨收敛），若走 A 方案，**测试要一起回滚**。


