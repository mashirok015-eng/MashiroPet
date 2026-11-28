# analysis-jitter-s2.md — 动作回复时「模型画面内局部抖动」诊断（task-16，**只分析、未改 `pet/**`**）

> **作者**：S2（`s2-carrier`）· 观察/分析 **@ 2026-11-20 21:02** · 基线 HEAD `c186ed3`（工作区含他线改动）。
> **依据**：① 用户 20:48 反馈原文「触发动作回复时模型会出现抖动」；② 真机日志
> `app/_data/logs/console-20261120-203711.log`（实例 20:37:12 启动）+ `run-20261120-203712.log`（host 侧，含 lip/SpeakEnd 时序）；
> ③ `pet/**` 代码阅读（file:line 见下）；④ `dig/app-320` 原版与 `dig/app-source` LITE 对照。
> **已排除**：整窗动效（host 侧 `emotion.window_fx_enabled=false` 默认关闭；且 `window_fx.py:177-185` 动的是**顶层窗口**
> `window.move(...)`，不是模型在窗内移动）。**本轮不改码、不 commit、不重启/不弹真窗**。

## 1. 现象与已知流程（真机原样证据）

**实例环境（console-20261120-203711.log 原样）**

```text
20:37:13,724 pet.bridge  view applied: ViewParams(scale=2.301, ...)          ← 2.3x
20:37:13,843 pet.window  fit_to_model(union=True): canvas 920x1150（不变）/ 窗口 175x295 → 381x658 / offset=(121, 500)
20:37:13,849 pet.window  scale=2.301 canvas=920x1150（400x500）/ 窗口 381x658 / offset=(121, 500) / bbox=(129, 508, 494, 1150)
```

**六轮动作流程（20:38:43–20:45:50，原样节选；完整日志见 console 文件）**

| 轮 | `pet.action` 开始 | find_motion 结果 | hold 开始（动作播完） | host `idle01` 到达 | hold 停留 |
|---|---|---|---|---|---|
| 1 | 20:38:43.989 | `uziuzi04` | 20:38:49.193 | 20:38:50.777 | 1.58 s |
| 2 | 20:39:26.220 | `smile01` | 20:39:30.426 | 20:39:31.495 | 1.07 s |
| 3 | 20:39:43.003 | `uziuzi03` | 20:39:47.209 | 20:39:49.016 | 1.81 s |
| 4 | 20:40:15.862 | `uziuzi01` | 20:40:20.075 | 20:40:23.479 | 3.40 s |
| 5 | 20:41:44.907 | `smile03` | 20:41:49.642 | 20:41:54.425 | 4.78 s |
| 6 | 20:45:42.468 | `uziuzi02` | 20:45:46.658 | 20:45:50.728 | 4.07 s |

```text
20:39:30,427 pet.act  [pet.act] hold 期间锁定面部参数 20 项（motion=smile01）
20:39:30,427 pet.act  [pet.act] hold 微生命：眨眼=on 眼球微动=on hold上限=10000ms
20:39:31,495 pet.bridge 动作 'idle01'（source=system）→ 保留当前表情（D-006n 不清）
20:39:31,495 pet.act  [pet.act] hold 结束（新动作）：解锁面部参数 20 项
20:39:31,495 pet.act  action tag='idle01' source=system -> motion='idle01' started=True token=7
20:39:31,896 pet.act  expression 'smile01' -> 'smile01' hold=永久 token=4     ← idle 后 0.4s 表情重压
```

- 每轮顺序：`pet.action(tag)` → `bridge._handle_action` → `executor.play_action` → `find_motion`（组内随机具体动作）→
  播动作（约 4.2–4.7 s）→ 播完 **hold 末帧**（锁定 20 项面部参数 + 微生命眨眼/眼球微动，上限 10 s）→
  SpeakEnd 后 0.4 s host 发 `idle01` → hold 结束解锁 → 播 idle。
- 含情绪的轮次还会在此之前收到 `pet.emotion`：`clear expression before action（reason=pet.emotion，原 'smile01' -> 'default'）`
  → 0.4 s 后 `expression 'smile01' -> 'smile01' hold=永久`（D-054 恢复链；**用户要求表情先不动，本轮不处理**）。
- 语音期间 host 以 **30 Hz** 发 `pet.lip`（`run` 日志 `[lip] ... 间隔均值≈33.3ms`），pet 每帧用口型值写 `PARAM_MOUTH_OPEN_Y`（见 §3-R5）。
- 用户口径：抖动发生在**动作回复期间**；窗口整体不动（排除 window_fx）。

## 2. 链路与「可能引入抖动的点」全表（file:line）

| # | 环节 | 位置 | 与抖动的关联 |
|---|---|---|---|
| L1 | 动作入口 | `bridge.py:448` `_handle_action` → `act.py` `play_action` | 每个 `pet.action` 起一个 motion（组内随机） |
| L2 | 起动作 + 采样 | `act.py:514-561` `_start_motion_with_guard`；**`:551` 起 33 ms 的 `_face_track_tick`** | 播放期间每 33 ms 做 **22 次跨语言 `get_param`** |
| L3 | 面部滚动采样 | `act.py:653-687` `_face_track_tick`（22 次 `renderer.get_param`，`:666-672`） | 主线程周期性开销（30 Hz） |
| L4 | 播完进 hold | `act.py:572-601` `_restore_idle_if_finished`（hold 分支）→ `:604-651` `_begin_hold` | 动作完成瞬间切锁脸 |
| L5 | hold 写回 | `act.py:704-737` `_hold_apply`（20 次 `renderer.set_param`）；`:689-702` `_hold_tick`（33 ms） | 30 Hz 参数写回 + 微生命 |
| L6 | 微生命 | `act.py:88` `HOLD_BLINK_DURATION_MS=120`、`:94` `HOLD_TICK_MS=33`；`:714-721` 眨眼 `0/1`；`:728-732` 眼球 `sin` 33 ms 采样 | 眨眼/眼球**非平滑**（硬切/阶梯） |
| L7 | 解锁 + 起 idle | `act.py:738-747` `_end_hold`（`clear_params` 20 项）→ `:811` `_start_idle_if_current`（`start_motion(idle, loop=True)`） | 过渡 1–2 帧参数阶跃 |
| L8 | 表情重压 | `act.py:62` `EXPRESSION_REAPPLY_MS=80`、`:544`；`_reapply_expression:841` | 80 ms 后二次写表情（过渡跳一下） |
| L9 | 渲染循环（帧驱动） | `main.py:42` `PUMP_INTERVAL_MS=16`、`:190-191` QTimer→`bridge.pump`（`bridge.py:309`）；`live2d_widget_base.py:169` `_render_timer`、`:589-600` `_update_render_timer` | **两条 Qt 定时器 + 渲染定时器**同线程竞争 |
| L10 | 引擎时间步 | `live2d_lua_adapter_base.py:763-779` `Draw()`：`:767` **`time_msec = time.monotonic()*1000`**；`:768-776` 每帧构建 Lua 参数表 | 引擎 motion/physics **按墙钟 dt 推进** → 帧间隔不均直接变成运动步进不均匀 |
| L11 | 绘制顺序 | `live2d_widget_base.py:991-1041` `paintGL`：`:1025` `_apply_lip_sync`（`:1231-1242` 每帧写 `PARAM_MOUTH_OPEN_Y/FORM`）→ `:1027` `model.Draw()` | 口型每帧写 pending；与 hold 写回共用同一 pending 表 |
| L12 | 参数通道 | `live2d.py:146-150` `set_param`→adapter `:800-801` 写入 `_pending_parameters`；`:200-210` `get_param`（每次一次 Lua `pcall`） | 每次读写都跨 Python↔Lua |
| L13 | 窗口几何 | `window.py` D-030 无布局 + `setGeometry(-offset)`；动作期间无改几何路径 | 可用于**排除**几何类抖动（探针断言） |
| L14 | 整窗动效 | `window_fx.py:177-185` `window.move(...)`（顶层窗口） | 已排除（动的是窗口；host 已默认关） |

## 3. 候选根因排序（先修哪个）

### R1（最可能）主线程 30 Hz 附加工作 + 引擎墙钟 dt → 帧间隔不均 → 动作/物理微跳
- **机制**：60 fps 帧预算 16.7 ms。动作播放期间我们新增了 **30 Hz 的 22 次 `get_param`**（L2/L3/L12），hold 期间
  再加 **30 Hz 的 20 次 `set_param` + 微生命计算**（L5/L12）。这些都在 Qt 主线程，与渲染定时器（L9）抢同一线程；
  引擎又以**墙钟时间**作为 `time_msec`（L10）计算 motion/physics 的 dt —— 一旦某帧被 30 Hz 的 tick 顶过 16.7 ms，
  下一帧引擎就按「更大的 dt」推进，**部件运动步进不匀**（头发/手/身体尤其明显），视觉上就是「画面内局部抖」。
  2.3x 时画布 920×1150、paintGL 更重，余量更小 → 更容易抖（与用户环境吻合）。
- **能解释**：抖动只在动作/回复期间出现（新增 30 Hz 工作只在这段时间存在）；窗口不动；2.3x 更明显。
- **证据**：`act.py:551`（face-track 启动）、`:666-672`（22 次 get_param）、`HOLD_TICK_MS=33`（`:94`、`:651`、`:687`、`:702`）、
  `live2d.py:200-210`（每参数一次 Lua `pcall`）、`live2d_lua_adapter_base.py:767`（墙钟 dt）、`:768-776`（每帧 Lua 表）、
  `main.py:42/190-191`、`live2d_widget_base.py:169/589-600`。
- **排除/证实方法**：见 §4 探针：帧间隔分布 vs 30 Hz tick 时间戳；对比「开/关 face-track」「开/关 hold」变体。

### R2 hold 微生命是「硬切」眨眼 + 33 ms 阶梯眼球 → 面部局部抖
- `_hold_apply` 的 `blink_factor` 直接 `0.0/1.0`（`act.py:714-721`）：`HOLD_BLINK_DURATION_MS=120`、tick 33 ms（`:88/:94`）→
  眼睛在**一帧内**闭/开；引擎自带的平滑眨眼在 hold 期间被 pending 覆写；
  眼球微动 `value + amp*sin(...)`（`:728-732`）只在 33 ms 时刻更新、帧间保持 → **30 Hz 阶梯**。
- **能解释**：若用户看到的是「眼睛/脸部抽动」或「每 2–4 s 一次」的抖，R2 更符合；不能解释全身肢体抖动。
- **排除/证实**：探针 hold 段逐帧采 `PARAM_EYE_*_OPEN`/`EYE_BALL_X`：应看到方波（0↔1）与平台阶梯；
  若把 `_hold_apply` 置空/只写一次后抖动消失 → 实锤 R2。

### R3 motion→hold→idle 过渡的 1–2 帧阶跃（过渡抖一下，不是持续抖）
- hold 结束与 idle 起播在**同一毫秒**里做（`act.py:738-747` 清 20 项 pending + `:811` `start_motion(idle, FORCE)`），
  随后 80 ms 再压一次表情（`:62/:544`）；真机日志 `20:39:31,495 hold 结束` 与 `started=True` 同行、`20:39:31,896` 才表情重压。
- **能解释**：每次动作收尾/切 idle 时「顿一下/跳一下」；不能解释播放过程中的持续抖动。
- **排除/证实**：探针在过渡窗口 ±40 ms 内逐帧采参数，检查单帧 Δ 是否远超相邻帧；对比无 hold 变体是否仍跳。

### R4 hold 白名单锁住物理参数 `PARAM_HAIR_FRONT` → 前发冻结/解锁回弹（局部）
- `HOLD_FACE_PARAMS` 含 `PARAM_HAIR_FRONT`（`act.py:73-81`），hold 每帧以 weight=1.0 覆写（`:724-737`），
  而其它头发继续物理 → 前发与其余发丝不一致；解锁瞬间回弹（局部跳一下）。
- **能解释**：头发/发梢局部抖或解锁回弹；不能解释全身。
- **排除/证实**：探针 hold 段对比 `HAIR_FRONT` 与其它 hair 参数曲线；视觉 crop 图片序列。

### R5 多写者（口型/表情/hold）— 目前只能解释「嘴部」异常，排除整体抖
- 口型每帧写 `PARAM_MOUTH_OPEN_Y/FORM`（L11），hold 写 `PARAM_MOUTH_FORM_01/SCALE`（白名单），
  `PARAM_MOUTH_FORM` 在该模型不存在（D-053/S1 已核）；`MOUTH_FORM_01/SCALE` 被锁而 `OPEN_Y` 变动 → 嘴形不一致，
  但**不可能**造成身体/头发抖动：**降级/排除**。可用「关 lip 对比」验证。

### R6 窗口几何类（排除）
- 动作期间没有任何 `resize/move widget/setGeometry` 路径；探针将断言 `widget.pos()`、`canvas_size`、`window.pos()` 恒定。

### R7 整窗动效（排除）
- `window_fx.py:177-185` 移动的是**顶层窗口**；且 host 已加 `emotion.window_fx_enabled=false` 默认关。

### 实测结论（本轮离屏探针，canvas 920×1150；原样输出见 §9）

| 候选 | 实测 | 判定 |
|---|---|---|
| **R2 微生命** | hold 期间逐 tick 采 `EYE_L_OPEN` 得到 **distinct=[0.0, 0.48, 0.75]，相邻 Δmax=0.48**（一个 33 ms tick 内从睁 0.75 直接切到闭 0.0）；`EYE_BALL_X` 方向反转 3 次 | ✅ **实测支持，面部局部抖第一嫌疑** |
| R1 帧间隔 | 三变体（A 现状 / B 关 face-track / C 再关 hold）paint 间隔 p50≈16.9 ms、p95≈18.6–19.1 ms、max≈19.9–21.5 ms、**>25 ms 帧均为 0**；paintGL avg≈1.6 ms / max≈5.2 ms；30 Hz tick 单次成本 0.20 ms（face-track）/0.06 ms（hold） | **离屏未复现明显帧尖峰** → R1 降为次级（真机 2.3x + 桌面合成器/后台负载仍可能；需真机 trace 才能定） |
| R6 几何 | 全程 `widget.pos/size=(0,0,920,1150)`、canvas 不变 | ✅ 排除 |
| 新发现 | `_face_track_tick` 在 host `idle01`（loop 动作）上**不会停**：guard 只在 `not current_motion` 时停（`act.py:660`），loop 动作 `current_motion` 恒非空 → 从第一次动作起**永久 30 Hz × 22 次 Lua 读**（实测 n=219 覆盖 idle 段） | 低风险可修（省 CPU/降噪），非直接抖动源 |

→ 修复优先级据此调整为：**先修 R2（眨眼硬切）**，顺手修 face-track 常驻；再看真机是否仍抖决定是否做 R1/F1/R3。

## 4. 与原版（`dig/app-320`）差异

| 项 | 原版 Python（app-320） | 我们 |
|---|---|---|
| 动作播完收尾 | 3.2 s 轮询 `is_motion_finished` → `_restore_default_if_finished`（`pet_window.py:3459-3460` 起 9000/3200 ms 定时）→ **直接回 idle/rest**，无锁参数 | **D-042 hold 末帧** + **D-047 A′ 锁 20 项面部参数**；hold 停留到 host `idle01`（真机 1.1–4.8 s） |
| 面部采样 | 无 33 ms 采样/写回 | `_face_track_tick` 22 次 `get_param`/33 ms（播放期间常驻） |
| 微生命 | 引擎自带眨眼/物理 | hold 期间用 pending 参数覆写（硬切眨眼 + 33 ms 眼球阶梯） |
| 帧驱动 | 原版单渲染定时器 | 我们多一条 `main.py` 16 ms `bridge.pump` 定时器 + 渲染定时器同线程 |
| 表情 | 5 s 恢复默认表情（`_restore_default_expression_if_current`） | D-054 临时→持久恢复链（`.4s` 重压日志可证）|
| LITE 重构 | `pet-behavior/src/lib.rs:269-295`：只有 5 s 表情恢复 + 3.2 s settle/9 s 清动作，**同样没有面部参数锁/微生命** | 同左 + hold 锁 |

→ 结论：**我们比两个上游都多出「30 Hz 主线程参数读写 + hold 硬微生命 + 收尾瞬间批量解锁」**，
这些正是新引入、且只在动作/回复期间活跃的抖动嫌疑；原版路径没有这些。

## 5. 验证方法（可执行；本轮先给方法，下一步再做探针）

**P1 帧时间分布（核心）**：离屏真渲染器（920×1150，同真机画布）按真机时序跑「动作→hold→idle」，
逐帧记录 paint 时间戳（利用 `_perf_probe` 的 `paintGL`/`draw_py`/`lua_update_draw` 计数）与总帧间隔；
报告 p50/p95/max、>20 ms 与 >25 ms 帧占比；把 30 Hz tick 时间戳叠加到帧间隔序列上，看**帧间隔尖峰是否落在 tick 上**。
**P2 参数平滑度**：同一流程每渲染帧采 22 项锁定参数 + `PARAM_ANGLE_X/Y/Z`、`PARAM_BODY_ANGLE_X`、`PARAM_BREATH`、`PARAM_HAIR_FRONT`；
计算相邻帧 Δ、二阶差分、方向反转率；分「播放段 / hold 段 / 过渡段」统计。
**P3 变体对照（只读、不改码）**：A=现状；B=关 face-track（实例属性改 no-op）；C=B+关 hold（`hold_last_frame=False`）；
D=只 idle 基线。比较 A/B/C 的 P1/P2 差异 → 定位是哪一段 30 Hz 开销/锁参数造成。
**P4 排除几何/窗口**：同时记录 `widget.pos()`、`widget.size()`、`window.pos()`；若全程恒定 → R6 排除。
**P5 真机 A/B**：重启后先用现有版本复现 1 次录屏/日志；实现修复后再录一次同动作对比（同一角色/同一动作/2.3x）。

## 6. 最小修复方案（先不动手，等 Lead 派工；按实测证据排序）

- **F0（P0，直接命中实测 R2）**：hold 微生命**眨眼改成按时间插值**：`blink_factor` 用连续函数
  （如 60–80 ms 渐闭/渐开），并按帧（或 16 ms）写回；眼球 `sin` 同样每帧/更细粒度写回。
  目标把「一个 33 ms tick 内 Δ=0.48」压到单帧 **Δ≤0.1**。风险：只改 `_hold_apply` 的写回节奏与曲线，
  D-047 的「锁 20 项 + 末帧保持」不变，`--face-probe` 应仍 PASS。
- **F0b（顺手、低风险）**：修 `_face_track_tick` 的停止条件：只在「动作可能进入 hold」的窗口采样
  （动作起播后 ~3.0 s 再开始，或 `hold_last_frame=False` 时不采样）；host idle01 起来后立即停（当前 loop 也不停，实测覆盖 idle 段）；
  `get_param` 改成**一次 Lua 调用返回 22 项**。省 CPU、减少 30 Hz 噪声。
- **F1（若真机仍抖，R1 成立）**：把「33 ms 采样/写回」从独立 QTimer 挪到**渲染帧回调**（每帧一次，60 Hz 自然同步），
  或至少合并为 15–20 Hz + `PreciseTimer`；两条定时器（`main.py` 16 ms pump 与 render timer）合并/降频，减少同线程竞争。
- **F2（R3）**：hold 解锁与 idle 起播**分两帧**：先 `_end_hold` 让引擎接管一帧，再 `start_motion(idle)`；
  表情重压（80 ms/0.4 s）与解锁错开 ≥100 ms。
- **F3（R4）**：hold 白名单去掉 `PARAM_HAIR_FRONT`（让物理继续）或降低写回频率；`CHEEK2` 等无物理依赖的保留。
- **风险**：F0/F2 可能影响 D-047 A′「末帧保持/面部锁/微生命」与 D-056「点击动作不 hold」的既有验收；
  需回归 `--act`/`--face-probe`/`--click-probe` + 9 个 S2 测试。

## 7. 可验收指标（修好后怎么证明）

1. **帧时间**：920×1150 @60 fps 下 paint 帧间隔 **p95 ≤ 18 ms、>25 ms 帧占比 ≤0.5%**；`paintGL` max ≤ 8 ms；
   30 Hz tick 时间窗内**无系统性帧间隔尖峰**（本轮离屏基线：p50≈16.9 / p95≈18.7–19.1 / max≈21.5 / >25ms=0）。
2. **参数平滑度**：hold/播放段 22 项参数相邻帧 Δ 的 **p95 ≤ 0.02**（60 fps），无 0↔1 硬切；
   眨眼阶段单帧 Δ ≤ 0.15 且单调渐变（**当前实测硬切 Δ=0.48 → 必须降下来**）；
   **解锁/切 idle 瞬时单帧 Δ ≤ 0.1**（idle 起播自身合法变化除外）。
3. **真机**：同一动作重复 5 次 + 2.3x 放大，肉眼无局部抖；录屏逐帧比对抖动帧数 = 0。
4. **不回归**：`--act`/`--face-probe`/`--click-probe` 全绿（面部锁差值 ≤0.02、呼吸仍动、点击随机/无 kime/R3）。

## 8. 待 Lead/用户确认

1. 抖动**时间窗**更细：是「动作播放段」还是「hold 静止段」还是「收尾切 idle 一下」？（用户 20:48 只说了"动作回复期间"）
   这直接决定先修 F0/F0b 还是 F1/F2。
2. 抖动看起来是**全身/肢体**还是**眼睛/脸部局部**？（本轮实测支持「眼睛硬切眨眼」；若用户确认是眼睛附近抖，
   F0 就是直接解；若是肢体/全身 → R1/R3 权重上调，需真机 trace）
3. 表达式「提前消失/回 idle 后变化」用户要求先不动 —— 本轮完全未处理。

## 9. 附：离屏只读探针（本轮已跑，脚本 `app/.s2-tmp/jitter_probe.py` 跑完已删）

**设置**：真 `Live2DRenderer` offscreen（无可见窗口、不重启用户实例），canvas **920×1150**（与真机 2.3x 同画布），
模型 `mashiro/casual_winter-2023`；按真机时序模拟 `idle → pet.action(uziuzi) → 播完 → hold → idle01`，
30 Hz 喂口型；逐帧记录 paint 时间与参数；三变体：**A 现状 / B 关 face-track / C 关 face-track + 关 hold**；
不改 `pet/**`（只在探针进程里用实例属性包计时，进程退出即消失）。

**原样输出（节选；完整三变体见本轮工具输出，关键行全部在此）**

```text
[A 现状(full)] total_paint=860
   idle0      : frames= 267 p50= 16.88 p95= 18.75 max= 19.66ms >20ms=0 >25ms=0
   playback   : frames= 249 p50= 16.97 p95= 18.79 max= 20.20ms >20ms=3 >25ms=0
   hold       : frames= 267 p50= 16.84 p95= 19.15 max= 21.53ms >20ms=3 >25ms=0
   idle_after : frames=  77 p50= 16.86 p95= 18.74 max= 19.30ms >20ms=0 >25ms=0
   paintGL ms avg=1.64 max=4.64
   face_track: n=219 avg=0.198ms   （30Hz 每 tick 成本）
   hold_apply: n=96 avg=0.056ms    （30Hz 每 tick 成本）
   22×get_param batch = 0.175ms
   geo before=(0, 0, 920, 1150) after=(0, 0, 920, 1150) same=True
   hold 参数样本 n=96 EYE_L_OPEN distinct=[0.0, 0.48, 0.75] EYE_L_OPEN 相邻Δmax=0.480 BALL_X 方向反转=3

[B 关face-track] total_paint=1084
   idle0/playback/hold/idle_after: p50≈16.9  p95≈18.6–19.0  max≈19.7–20.6ms  >25ms=0
   paintGL ms avg=1.64 max=3.35   face_track: n=0

[C 关face-track+关hold] total_paint=1084
   idle0/playback/hold/idle_after: p50≈16.9  p95≈18.7–19.0  max≈19.6–20.8ms  >25ms=0
   paintGL ms avg=1.68 max=5.22   face_track: n=0
```

**结论**：
- **R2 实锤候选**：hold 内 `EYE_L_OPEN` 在 `0.75 → 0.0` 之间**单 tick 硬切（Δ=0.48）**，且 `EYE_BALL_X` 出现阶梯/反转
  → 与「模型（尤其面部）局部抖/眨得生硬」的观感一致。
- **R1 离屏未复现**：三变体帧间隔分布几乎一致、无 >25 ms 帧；30 Hz tick 成本很小（0.2/0.06 ms）。
  说明「离屏+本 GPU」下 30 Hz 开销不构成帧尖峰；**真机 2.3x + 桌面合成器/DPI/其他进程负载仍需真机 trace**。
- **R6 排除**：几何全程不变。
- **新发现（顺手可修）**：`_face_track_tick` 在 host `idle01`（loop 动作）上不停（guard 只查 `not current_motion`），
  实测 n=219 覆盖 idle 段 → 从第一次动作起**永久 30 Hz×22 次 Lua 读**（不算大但白费/增噪）。

**探针局限**：离屏无桌面合成器/DPI 缩放/其他进程干扰，帧时间比真机乐观；B/C 变体 playback 帧数不同因等待 hold 的逻辑差异
（不影响帧间隔统计）；`hold_engaged` 标记脚本里有 bug（恒 True），未用于结论。

