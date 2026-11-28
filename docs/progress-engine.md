# progress-engine — 换装后偶发 Live2D draw failed：根因调查与修复

> 分支：`engine-deep`（task-1）。写范围：`pet/third_party/**`、`pet/render/**`、`tests/test_engine_*.py`、本文件。
> 状态：🟢 **已修复并自证**（数据层 + 生命周期层；离屏压力基线本身 0 复现 → 用「故障注入 + 真 GL 端到端」证明修复链路有效）。
> 不重启用户正在运行的应用；所有验证均为独立离屏进程。

## 0. 现场（真机，`_data/logs/console-20261128-130341.log`）

13:03:58 从 `live_event_318_ur` → `dream_festival_5_ur` 换装完成；随后 13:05:40 / 13:05:53 / 13:06:21（换装后 102s / 115s / 143s）各 1 次 `Live2D draw failed`，另 13:11:37 1 次（换装后 7.6min）：

| 时间(换装后) | 错误 | 上游调用链 |
|---|---|---|
| +102s | `pivot_manager.lua:43: attempt to index local 'aH' (a number value)` | rotation_deformer.lua:84 setupInterpolate → model_context.lua:213 → live2d_embed.lua:216 |
| +115s | `pivot_manager.lua:80: attempt to index upvalue 'def' (a number value)` | 同上 |
| +143s | `ut_interpolate.lua:237: attempt to index local 'bq' (a nil value)` | warp_deformer.lua:56 |
| +459s | `ut_interpolate.lua:237`（同 3） | 同上 |

**关键特征**：错误不在换装瞬间（换装期有遮罩 + 18 帧成功门闩，恢复后 2s 内 0 失败——§77 已自证），而是**换装完成 1.7–7.6 分钟后、动作结束回 idle / 点击附近偶发 1 帧**，下一帧自愈；用户偶尔看到「闪一下」。

### 0.1 真机追加现场（同一旧代码实例，13:34 / 13:49–13:52，用户报「一闪一闪」）

同一实例运行到 ~50min 后错误变得**成串**（旧代码 22 条，之前只有 4 条），且仍在换装后：

| 次数 | 错误 |
|---|---|
| **13×** | `pivot_manager.lua:48: attempt to compare table with number`（新类型！`aI` 变成 table） |
| 3× | `ut_interpolate.lua:237: attempt to index local 'bq' (a nil value)` |
| 2× | `pivot_manager.lua:80: attempt to index upvalue 'def' (a number value)` |
| 1× | `pivot_manager.lua:69: attempt to perform arithmetic on local 'aS' (a nil value)` |
| 1× | `model_context.lua:361: attempt to index field 'updatedParamFlags' (a nil value)` |
| 1× | `pivot_manager.lua:43: attempt to index local 'aH' (a number value)` |
| 1× | `deformer_context.lua:37: attempt to index field 'outsideParam' (a nil value)` |

- 全程**无** `rendering suspended` → 失败帧**非连续**（单帧偶发、下一帧自愈）→ 与「单帧同帧重试」策略匹配。
- 同一窗口反复出现 `hold 面部锁跳过（渲染器不支持读参数）` → §1.4 stale codec 缺陷真机实锤（换装后一直失效）。
- 说明类型混淆会随**运行时长/换装次数**变得更频繁（累积型污染），更支持「换装重建 Lua state + 消除幽灵参数」的清理策略。

## 1. 根因判定（三层证据链）

### 1.1 这不是「某套服装数据坏」，而是「Lua 状态/内存级类型混淆」家族

对 `_data/logs/` 全部 console 日志 grep `Live2D draw failed`，跨 11-17 / 11-19 / 11-20 / 11-24 / 11-27 / 11-28 均出现，且**类型错误五花八门**：

```
clipping_manager_opengl.lua:231: attempt to index upvalue 'self' (a number value)
pivot_manager.lua:80:            attempt to index upvalue 'def'  (a number value)
clipping_manager_opengl.lua:272: attempt to call field 'floor' (a table value)   ← math.floor 变成 table
clip_matrix.lua:37:              attempt to perform arithmetic on local 'aJ' (a table value)
model_context.lua:361:           attempt to index field 'updatedParamFlags' (a nil value)
ut_interpolate.lua:211:          attempt to perform arithmetic on local 'numPts' (a table value)
```

`def`（模块 upvalue）、`self`（模块 upvalue）**从来不会被赋值**，变成 number 只能是运行期状态被踩坏；`math.floor` 变成 table 同理。→ **排除「pivot 数据格式错」，指向 LuaJIT 状态/内存被跨模型残留污染**（真机上偶发、自愈，符合单帧踩坏）。

### 1.2 模型数据层：**排除**（dream_festival_5_ur 与对照服装结构一致）

`_data/engine-repro/inspect_state.py`（离屏真引擎，加载后立刻 dump）：

| 服装 | moc 参数数 | drawData | deformers | pivot manager 数 | **pivot 表坏项** | globalDrawOrder |
|---|---|---|---|---|---|---|
| live_event_318_ur | 86 | 418 | 354 | 772 | **0** | [300,800] |
| dream_festival_5_ur | 93 | 339 | 256 | 595 | **0** | [300,800] |
| dream_festival_4_ur | 82 | 407 | 476 | 883 | **0** | [290,800] |
| live_event_318_ur（再切回） | 86 | 418 | 354 | 772 | **0** | **[290,800]** ← 被上一模型污染 |

- 每个 PivotManager 的 `paramPivotTable` 元素全是 `ParamPivots` table，`pivotPoints`/`affines` 都在 → **模型 moc 数据与引擎解析匹配，换装瞬间无坏表**。
- 但 **`IDrawData.totalMinOrder/totalMaxOrder` 是模块级静态量，跨模型只增不减**（`live2d/core/draw/idraw_data.lua:20-21,109` 原版 `setDrawOrders` 只合并不 reset）：300→290 后切回 318 仍是 290。**实锤跨模型状态残留**。

### 1.3 我们的 patch 注入（项目特有变量）：**确认数据污染**（已修）

- 59 套服装 `data/motions/idle01.mtn` 基本是同一份 patch 文件（48 套 hash 相同 `B785B086…`），`dig/models` 原版为 `AFA1993D…`。
- **patch 后 idle01.mtn 的每条 `$fadein:` / `$fadeout:` 指令都被引擎 motion parser 误当参数曲线**：`Live2DMotion.loadMotion` 只识别 `VISIBLE:`/`LAYOUT:`/`FADEIN:`（大写无 `$`），不认 `$fps=` / `$fadein:PARAM_…=0`。
- 离屏实测：每次 `StartMotion('idle01')` 后 modelContext 被 `extendAndAddParam` 追加 **49 个幽灵参数**：`fps`, `fadein`, `fadeout`, `fadein:PARAM_EYE_L_OPEN`… `fadeout:PARAM_HAND_L_07_001`（各服装一致，86→135）。
- 这些幽灵参数只进 `paramIdList/paramValues/updatedParamFlags`（不进 PivotManager 的 paramPivotTable），**不直接产生 pivot 错误**，但属于应修的数据/引擎边界问题（参数表膨胀、每帧多扫 49 项）。

### 1.4 生命周期缺陷①：换装后 `get_param` 永久失效（旧模型 Lua renderer 表残留）

`pet/render/live2d.py::_lua_param_codec()` 把 `widget.model._delegate._renderer`（Lua 表）**缓存**在 `Live2DRenderer._lua_param_codec_cache`，`load_model()` 换装时**从不失效**：

```
A 载入 live_event_318_ur 后：get_param(PARAM_EYE_L_OPEN)=1.0   codec cached=True
换到 dream_festival_5_ur 后：get_param(PARAM_EYE_L_OPEN)=None  codec cached=True   ← 旧 renderer（model=nil）
```

真机日志佐证：`13:11:28 [pet.act] hold 面部锁跳过（渲染器不支持读参数）motion=smile03` —— 换装后 hold 面部锁（D-047 A′）一直静默失效，只在换装后出现该日志。

### 1.5 生命周期缺陷②：整个 LuaJIT state 跨换装复用（所有旧模型状态存活）

`LuaLive2DRuntimeBase._ensure_runtime()` 每个进程只建一次 LuaJIT state；`widget.release_model()`（会 `Live2D.dispose()`）**无人调用**。因此换装只 dispose 了 renderer 表，下面这些**模块级/全局状态全部跨模型存活**：

| 静态量 | 位置 | 换装时 reset？ | 影响 |
|---|---|---|---|
| `IDrawData.totalMinOrder/totalMaxOrder` | `core/draw/idraw_data.lua` | ❌ 只增不减 | drawOrder 槽位按旧模型算（实测 300→290 残留） |
| `Mesh.INSTANCE_COUNT` / `L2DBaseModel.texCount` | `core/draw/mesh.lua` 等 | ❌ / 只加减 | 仅计数 |
| `Id.instances` | `core/id/id.lua` | ❌ 只增（本 App 不调 `Live2D.dispose`） | 内存增长 |
| `PlatformManager` 单例 | `live2d_embed.lua` | 换模 `setResourceStreams` 不清旧项 | 旧模型资源字节残留 |
| 各模块 upvalue/缓存 | 整个 `live2d/**` | ❌ | **旧模型 Lua 表/静态缓存跨模型存活** |

## 2. 修复（已落地）

1. **换装重建整个 LuaJIT state**（`pet/render/live2d_widget_base.py` 新增 `_recycle_live2d_runtime()`）：
   换模时（且仅当之前载入过模型）先 `_dispose_model_renderer()` 丢掉所有 Lua 模型/draw-opts 表，再 `self._live2d.dispose()`（内部 `Live2D.dispose()` + `Id.releaseStored()` + `PlatformManager` 清流 + Lua state 丢弃）+ `gc.collect()`，下次 `LAppModel()` 惰性重建全新 state。**这是「生命周期根除」**：旧模型任何静态量/upvalue/表都不可能再被新模型看到。
   首次加载不重建（state 本来就是新的），不付额外开销。
2. **`_lua_param_codec` 生命周期修正**（`pet/render/live2d.py`）：`load_model()` 先清 `_lua_param_codec_cache`；reader 缓存以「Lua state 对象」为键、renderer 表**每次现取** → 换装/重建 state 后自动重绑，`get_param` 不会读旧模型，也避免 Python 持有已销毁 state 的 Lua 句柄（use-after-free 风险）。
3. **motion parser 跳过 `$` 指令行**（`pet/third_party/live2d-v2-lua/live2d/core/motion/live2d_motion.lua`）：
   `$fps/$fadein/$fadeout/$fadein:PARAM=…` 是 Live2D Animator 元数据，整行跳过 → 49 个幽灵参数归零（实测真 patch idle01.mtn 播完参数数不变，`fps/fadein:/fadeout:` 0 个）。
4. **`IDrawData.resetDrawOrders()`**（`core/draw/idraw_data.lua` + `core/alive2d_model.lua`）：每次载入 moc 前复位全局 draw order 极值，即使不重建 state 也只统计当前模型（第二道保险）。
5. **单帧 draw 失败同帧重试（防闪烁，不吞错）**（`live2d_widget_base.py::_draw_model_with_single_retry`）：
   `paintGL` 里模型 `Draw()` 抛异常 → 清屏后**同一帧再画一次**；成功则画面完整（`retry_recoveries+1`，5s 限频打一条「已同帧重试恢复」日志），失败则异常原样交给原有失败处理（计数/抑制/熔断，**绝不吞掉**）。真机上这些错误本来就是单帧自愈，重试把「一帧可见闪烁」直接消掉。
   `draw_transition_stats()` 增加 `retry_attempts/retry_recoveries` 供自证/诊断。

## 3. 自证（原样数据）

### 3.1 离屏压力（真 GL 离屏窗口，真实动作/点击/hit_test/get_param/缩放/view/换装；`_data/engine-repro/stress.py`）

| 组 | 内容 | 结果 |
|---|---|---|
| 基线 A（旧代码）BEFORE-SWITCH | 318↔dream5，2 次换装，10min，110 动作 | **draw failed = 0**（failures_total=0） |
| 基线 B（旧代码）BEFORE-NOSWITCH | 只 dream5 不换装，10min，109 动作（对照） | **draw failed = 0** |
| 基线 C（旧代码）BEFORE-OTHER | dream4→326r→dream5，2 次换装，10min | **draw failed = 0**；换装后 `get_param` 开始返回 None（旧代码 bug 实锤，32944/72672 次） |
| 修复后 AFTER-INJECT | 318↔dream5，**2 次换装**，3min，34 动作，**每 25s 注入一次单帧引擎 Draw 异常**（模拟真机 pivot_manager 单帧错误） | **注入 7 次 → 同帧重试恢复 7/7**；`failures_total=0`；**可见 `Live2D draw failed:`=0**（只有 7 条「已同帧重试恢复」INFO 日志）；`get_param` 换装后 0/21600 次 None（旧代码换装后大量 None） |

> **必须诚实披露**：真机的偶发错误**无法在离屏复现**（旧代码 30 分钟 × 3 组、真实动作/点击/get_param/缩放全上，0 次）。因此「修复前后 draw failed 次数」无法用自然复现对比；改用**故障注入**证明「同样的单帧引擎错误在修复后不再变成用户可见的失败帧/闪烁」，并用真 GL 端到端验证生命周期修复项。真机残留概率需用户重启后观察（见 §5）。
> 另：4 个离屏/真 GL 进程并发时曾出现 GL 驱动级 stall（两个 stress 进程同刻卡住、无日志），单进程顺序跑正常；与 App 单进程形态无关，列出以免误判。

### 3.2 真 GL 换装端到端（`tests/test_engine_switch_gl.py`，ALL PASS）

- 换装后 **Lua state 对象已重建**（id 变化）；换装后 `get_param` 有值（旧实现为 None，hold 面部锁恢复）；drawOrder 极值重新统计不继承旧模型。
- 播 idle01/surprised01 后 modelContext 参数数不变（93→93）、幽灵参数 0 个。
- **注入一次单帧引擎 Draw 异常** → `retry_recoveries≥1`、`failures_total=0`、重试后画面非空（alpha bbox 有效）→ 用户不可见。
- 换装 + 3 个动作回归播放 + 2s：stderr **无 `Live2D draw failed`**。

### 3.2b 重启后真机新实例验证（`_data/logs/console-20261128-135500.log`，13:55:00 启动，代码=修复后工作树）

重启后用户立即连续换装/点击，只读核对（截至 13:57:22）：

| 标记 | 计数 | 结论 |
|---|---|---|
| `换装：已重建 Lua 引擎状态` | **6** | 每次换装都按预期重建 LuaJIT state（新日志行生效） |
| `换装完成：` | 12 | 连续换装全部成功（live_default / casual / collabo_d_3_ur …），**零崩溃** |
| `Live2D draw failed:` | **0** | 换装后与换装间期均无真失败帧 |
| `已同帧重试恢复` | 0 | 连单帧错误都还没出现（干净） |
| `rendering suspended` / `Traceback` | 0 / 0 | 无熔断、无异常 |
| `hold 期间锁定面部参数 20 项` | 1 | **stale codec 修复生效**：换装后 hold 面部锁正常（旧实例同一路径是「hold 面部锁跳过」） |
| `hold 面部锁跳过` | **0** | 旧实例的该告警消失 |

换装延迟实测 ≈190–200ms（遮罩内），`换装后缩放保持 2.2724` 正常；`fit 命中指纹缓存 11ms`。
→ **重启后首轮真机验证通过**（用户继续拖动/点击/连切，若出现 `已同帧重试恢复` 属兜底正常；出现裸 `Live2D draw failed:` 需回报）。


### 3.3 单元测试（`tests/test_engine_lifecycle.py`，ALL PASS，42 项检查）

- motion parser：合成 mtn `$` 指令全部跳过；真 patch idle01.mtn 无幽灵参数、曲线 ≥60、maxLength>100、含 PARAM_ANGLE_X。
- `IDrawData.resetDrawOrders()`：300/800 → 290 残留 → reset 回 500/500 → 再载入 A 不再被污染。
- `_lua_param_codec`：换装后取新 renderer 表、同 state 复用 reader、state 重建后重建 reader。
- `_recycle_live2d_runtime`：调用 dispose、复位标记、无接口返回 False、dispose 抛错不崩。- `_draw_model_with_single_retry`：失败一次 → 清屏+重试成功、计数正确；持续失败 → 异常抛出（不吞错）、不计 recovery。
- 改动过的 3 个引擎 Lua 文件均可编译。

### 3.4 全量回归（本 sandbox 内跑法见 §6）

- 10 个 S2 测试：**9/10 PASS**；`tests/test_fit_race_s2.py` FAIL(4) —— **不是本分支引入**：fit-perf 分支正在改 `pet/main.py` 的 fit cache（新增 `_fit_cache_key` 模型指纹，工作树 diff 98 行），该测试仍按旧 key 断言（`_cache_key = model_path|WxH`），属跨分支在途冲突，需 Lead 合并期统一修测试。
- `tests/m0_smoke.py --no-gui`：**ALL PASS**（真 host+pet 子进程；本 sandbox 禁命名管道，需用 `_data/engine-repro/run_m0.py` 文件重定向版，见 §6）。
- `pet/selfcheck.py --report`：**PASS**（validate OK）。

## 4. 风险 / 未做

1. **真机残留根因未 100% 定位**：离屏 0 复现，类型混淆的具体越界来源（宿主 FFI/GL 桥 vs 引擎移植件）无法在无复现条件下坐实。已做的是「把生命周期隔离到不可能跨模型残留」+「单帧失败不再可见」，即使根因仍在，用户可见症状（闪一下）被同帧重试消除、错误仍会以「已同帧重试恢复」日志留痕（可继续深挖）。
2. 重建 LuaJIT state 会给换装增加 **~80–140ms**（实测 load 219–282ms vs 141ms；换装期画面有遮罩 + 「正在换装」气泡，用户不可见）。
3. 单帧重试只在「模型 Draw 抛异常」时生效（不覆盖清屏/SSAA blit 阶段的异常）；重试也失败时行为与旧版一致（计数/熔断）。
4. motion parser 跳过 `$fadein/$fadeout` 指令 = 沿用引擎原状（本来就没有实现 per-param/整体 fade 指令），不会改变观感。
5. 未做：引擎全量 FFI/GL 边界审计（成本高、无复现条件）；`Id.instances` 等内存在长时间运行时仍只增（换装重建 state 会一并回收，已缓解）。
6. **真机成串失败（13:49–13:52，§0.1）提示污染会随运行时长累积**；若重启后仍频繁出现裸 `draw failed`（即同帧重试也救不回、连续多帧坏），下一步硬化方案：**连续 3 帧失败时自动「重建 state + 重载当前模型」自愈**（需与 main 的遮罩/回滚门闩协调，本分支未实现，避免在无真机复现时改动主链路）。

## 5. 用户验收建议（需重启一次才生效）

当前用户实例跑旧代码（PID 2220/26032，未动）。重启 `run.cmd` 后：

1. 右键连续切 3–4 套服装（含 `dream_festival_5_ur` / `live_event_318_ur`）→ 换装后**不再闪烁**；console 里偶发单帧错误如仍在，应以「Live2D draw failed 已同帧重试恢复（…画面不闪）」出现，而不是裸 `Live2D draw failed`。
2. 换装后对模型做「动作结束回 idle / 点击」2–3 分钟 → 观察是否有闪烁；有则发 console 日志（新日志含重试计数，可直接定位）。
3. 换装后**持有动作末帧**（hold）时面部应保持（`get_param` 修复后 hold 面部锁恢复）；不再出现「hold 面部锁跳过（渲染器不支持读参数）」。
4. 换装耗时略增（state 重建 +100ms 级）属预期。
5. 已重启后用 `_data/logs/console-*.log` 核对：`Live2D draw failed:`（带冒号=真失败帧）条数应为 0 或极少；`已同帧重试恢复` 条数可 >0（正常兜底）。

## 6. 本 sandbox 的测试跑法（环境限制，非代码问题）

本会话（delegated subagent）在 DSH Windows sandbox（workspace-write）里跑测试有两个环境限制（已在验证中绕过，Lead 在正常环境重跑即可）：

1. `tempfile.mkdtemp()` 创建（mode 0700）的目录在本 sandbox 内不可再读写（WinError 5，ACL 债务类；修复需非受限权限，本会话无法申请）→ 用 `_data/engine-repro/run_tests.py`（先 patch `os.mkdir` 忽略 mode 再 runpy 跑各测试脚本）。
2. 命名管道被禁 → `tests/m0_smoke.py` 的 `asyncio` 管道 stdio 失败；按 sandbox 指引「restructure to avoid capturing output through pipes」，用 `_data/engine-repro/run_m0.py` 把子进程 stdout 重定向到文件并轮询，**子进程与断言均为真实 m0**。

## 7. 变更文件（工作树，未提交；总 +113/−7，新增测试 440 行）

- `pet/render/live2d.py`（+14/−5）：codec 生命周期修正（换装清缓存 + 按 Lua state 重绑 + renderer 表现取）。
- `pet/render/live2d_widget_base.py`（+75/−2）：换模重建 LuaJIT state、单帧 draw 重试、`draw_transition_stats` 扩展。
- `pet/third_party/live2d-v2-lua/live2d/core/motion/live2d_motion.lua`（+12）：motion parser 跳过 `$` 指令行（消除 49 幽灵参数）。
- `pet/third_party/live2d-v2-lua/live2d/core/draw/idraw_data.lua`（+8）：新增 `resetDrawOrders()`。
- `pet/third_party/live2d-v2-lua/live2d/core/alive2d_model.lua`（+4）：每次载入 moc 前 reset draw order 极值。
- `tests/test_engine_lifecycle.py`（新增 239 行，无 GL 单测 42 项）。
- `tests/test_engine_switch_gl.py`（新增 201 行，真 GL 端到端；缺依赖自动 SKIP）。
- `docs/progress-engine.md`（本文件）。
- 验证脚本/日志（不入库，`_data/engine-repro/*`、`_data/logs/engine-repro-*.log`）。
- **未动**：`pet/main.py` / `pet/window.py`（fit-perf 分支）——本分支不需要；`test_costume_s2.py` 未追加（独立 `tests/test_engine_*.py` 覆盖，避免跨分支冲突）。

## 8. 收尾（2026-11-28 14:35，lead1 建议的后续——未完成，留作下一轮）

用户 14:28 表示「目前模型不影响使用，先收尾吧」→ 以下 old-lead（lead1）@14:12 建议的后续**停止推进、留作 backlog**（均未产出代码）：
1. **task-10（A/B 降级 + fail-fast）**：A/B=同进程只 `_dispose_model_renderer`+新 `LAppModel`（不重建 LuaJIT state）连续 reload 20 次 × 多服装，统计 draw failed/suspended/get_param None；若干净 → 正常换装不重建 state、改「连续 3 次 draw 失败→自动重建 state+重载」兜底（可配置）；另 `PivotManager` 入口加一次性类型断言（异常只 dump 一次后 fail-fast）。恢复：读团队任务板 task-10 描述 + `docs/advice-lead1.md` §0/§5，派 engine 分支接。
2. **task-12（进程级换装评估）**：原版 `on_model_selected → launch_pet()` 重启 pet 进程（`dig/app-320/main.py:1243-1254`），评估窗口位置/缩放/置顶保持、遮罩归属、bus 重连、中断/回滚、风险与人日。恢复：任务板 task-12 + `docs/design-costume-switch-process.md`（未创建）。
3. 本轮已入库修复（§2/§3）**不再改动**；用户 14:03 真机验收通过（连切 6 套 draw failed=0、切装很快）。

## 9. 收尾确认（2026-11-28 14:35，lead1 建议后续 · 最终 WIP 状态）

按 Lead 14:35 指示「task-10 / task-12 立即停止推进、不写产品代码」，最终状态确认：

| 项 | 状态 | 证据/说明 |
|---|---|---|
| task-10 A/B（不重建 state 连续 reload 20 次） | **未跑**（0 数据） | 尚未开始即被叫停；无任何 draw failed/suspended/get_param None 对照数字可报 |
| task-10 代码改动（降级「每切必重建」→ 连续 3 次失败自动重建 + PivotManager fail-fast 断言） | **未改代码** | `git status` 干净；工作树 = HEAD（含 task-50 `e336879` 修复） |
| task-12 `docs/design-costume-switch-process.md` | **未开始**（文件不存在） | 无草稿、无半成品文档 |
| 本轮已交付修复（parser `$` 指令跳过 / 换装重建 state / 同帧重试 / get_param codec / resetDrawOrders） | **已入库且真机验收通过** | 见 §2/§3/§3.2b；用户 14:03「都没有问题，切服装很快」 |
| 工作树残留 | **无** | `git status --short` 空；无未完成的代码/测试改动 |

**恢复方法（下一会话接 task-10/12 时）**：
1. A/B：用 `_data/engine-repro/stress.py` 思路（真 GL 离屏 + 多服装），把 `live2d_widget_base._load_model_internal` 里的 `_recycle_live2d_runtime()` 调用临时禁用（仅实验分支）→ 同进程连续 reload 20 次（dream_festival_5_ur / live_event_318_ur / live_event_326_r / casual），统计 `draw_transition_stats()["failures_total"]`、`rendering suspended`、`get_param` None 次数；对照现行「每切重建」版本。**注意：离屏压力已证明旧代码 30min 自然 0 复现，A/B 的「干净」不足以单独作降级依据，需叠加真机日志证据。**
2. 降级开关建议放 `shared/config.py`（如 `pet.rebuild_lua_state_on_costume_switch`，默认按 A/B+真机结论），兜底「连续 3 次 draw failed → 重建 state+重载模型」要复用 `paintGL` 现有失败计数并防止风暴，需与 main 的遮罩/回滚门闩协调。
3. task-12 文档模板见任务板 task-12 描述（现状对照 / 进程级方案时序 / 风险成本 / 是否值得做），只写文档不改代码。

**风险提示**：若未来出现「连切速度快但偶发闪烁」复发，先看新日志是否有 `已同帧重试恢复`（兜底正常）与裸 `Live2D draw failed:`（异常）；后者成串时再考虑提前做 task-10 的自动重建兜底。用户应用在跑（新实例 PID 13096/27956），别 kill/重启。



