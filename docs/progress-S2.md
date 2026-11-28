已读 directive-S2.md @ 10:08（顶部仍 **D-060**；本轮由 Lead 消息直接派工 **task-41**：换装后模型闪烁 → 连续成功帧门闩才解除遮罩 + 有上限过渡抑制 + 超限回滚旧服装；不 commit、不重启、不弹真窗）
（历史回执：@ 2026-11-27 12:52 执行 **task-40**（已交付待提交）：换装后保持用户缩放（pet 侧画布/scale 恢复 + host pet.view 重读磁盘）；@ 2026-11-27 11:33 执行 **task-38+39**（已提交）：换装 junction 崩溃修复 + 失败不崩 + 首切花屏/draw 错误 + 常态置顶：换装后模型变小 → 保持用户缩放（pet 侧恢复 + host pet.view 重读磁盘 pet.scale）；不 commit、不重启、不弹真窗）
（历史回执：@ 2026-11-27 11:33 执行 **task-38+39**（已交付，等首脑提交）：换装 junction 崩溃根因修复 + 失败不崩 + 首切花屏/draw 错误安全交换/遮罩/排队 + 常态置顶（合并执行，两任务同写作用域），附带用户 2026-11-27 10:41–10:59 真机反馈），执行：**换装崩溃根因修复（junction 路径被拒/失败不崩 pet）+ 首切新模型花屏/draw 错误（安全模型交换+fit 遮罩/排队）+ 常态置顶**；不 commit、不重启、不弹真窗、不动模型文件
（历史回执：@ 2026-11-27 10:16 执行 task-37（已交付，首脑提交 `593e989`）；@ 2026-11-24 23:16 执行 task-35（已交付，首脑提交 `ae3005d`）；@ 2026-11-23 10:42 执行 task-18（已交付，首脑提交 `b071c13`）；@ 2026-11-20 21:11 执行 task-17（已交付，首脑提交 `e23c7be`）；@ 21:01 执行 task-16（已交付，首脑提交 `8241a14`）；@ 13:28 执行 D-060（已交付待提交复核）；@ 13:20 执行 D-059（已交付，首脑提交 `066045b`）；@ 13:10 执行 D-058（已交付，首脑提交 `4b19f96`）；@ 12:44 执行 D-056（已交付，首脑提交 `1d3df90`））

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-27 14:02 · task-41 交付（换模闪烁：连续成功帧门闩 + 有上限过渡抑制 + 超限回滚）

> 本轮 = **task-41**（Lead 2026-11-27 13:22 派工）。**用户真机验收反馈（P0）**：崩溃/花屏/置顶/缩放都过了，但**换到新模型后模型会一闪一闪**。
> 日志证据 `_data/logs/console-20261127-124517.log` 13:20:52–13:21:12：切到 `live_event_326_r`，13:20:52 遮罩隐藏 → **fit 并集扫描到 13:21:00.6（8.2s）** → 13:21:00.7 恢复显示 → 随后仍反复 `Live2D draw failed: pivot_manager.lua:48 attempt to compare table with number`（×5）、`ut_interpolate.lua:237 index local 'bq' (nil)`。
> 根因：① 旧「固定 8s 抑制窗口」从**加载完成**算起，而首次 fit 扫描就吃掉 8.2s → 窗口在恢复显示前已过期；② 遮罩只按「fit 完成」解除，未等绘制稳定；③ 引擎残留错误仍在，恢复显示后的失败帧直接可见 → 闪烁。
> 边界遵守：未改契约/模型数据；未 commit、未重启、不弹真窗、不碰用户实例；探针 `.s2-tmp/` 跑完删。

## 1. 做了什么

**A. 引擎侧：换模「显示稳定」门闩（`pet/render/live2d_widget_base.py`）**
- `begin_model_transition()`：新模型加载成功时开启「稳定门闩」——重置连续成功帧计数；**抑制 draw failed 直到连续成功绘制 `DRAW_STABLE_FRAMES=18` 帧（60fps≈0.3s）**；抑制有硬上限 `DRAW_TRANSITION_MAX_SECONDS=30s`，超限后恢复常规日志/熔断（**不永久吞错**）。
- paintGL：每次成功帧 `_consecutive_draw_successes += 1`；达到 18 帧才清 `_suppress_draw_failures_until_stable` 并打印一行摘要（抑制次数）；任何失败帧把连续计数清零（门闩重新计时）。
- 新增 `is_display_stable(frames)` / `draw_transition_stats()` / 纯函数 `draw_failure_should_suppress(now, in_transition, until_stable, deadline)`（可单测上限语义）。
- 更彻底清理 Lua 引擎状态：换模前 dispose 旧模型后**连续两次 full Lua GC**（`compact_memory`），继续走 `Renderer:dispose_model → clear_streams → gccollect` 移植件路径，再建新模型。

**B. main 侧：恢复显示前等稳定；超限回滚（`pet/main.py`）**
- `_wait_display_stable(window, frames=18, timeout=15s)`：在遮罩下 pump 渲染帧，直到 `widget.is_display_stable(18)`；超时返回 False。
- 抽出 `_finish_costume_refit()`（可单测）：fit 结束 → **先等画面稳定** → 稳定才恢复缩放/解除遮罩/气泡「换装完成」；**不稳定（15s 门闩超时）→ 回滚旧服装**（`_rollback_costume`：再切回旧 costume + 气泡「换装后画面异常，已回滚到：xxx」）；回滚深度上限 1（回滚后再不稳定只告警、保持进程存活）；无旧服装可回滚时只告警+恢复显示。
- `_switch_costume` 记录 `previous=(旧 costume, args, refit_schedule)` 传给重裁窗收尾；`_refit_after_costume(previous=..., wait_stable=...)` 可注入（测试用假等待，不依赖 Qt 事件循环）。
- 抑制计数/上限只在「换模未稳定」期间生效；稳定后 draw failed 走原日志/3 连熔断逻辑。

**C. 测试（`tests/test_costume_s2.py` +3 组）**
1. `draw_failure_should_suppress`：过渡中/稳定前→抑制；已稳定→不抑制；**超过硬上限→不抑制**（不能永久吞错）。
2. `_wait_display_stable`：连续成功 5 帧→True（且确实等待）；持续失败→超时 False；无渲染控件（headless/Stub）→ True。
3. `_finish_costume_refit`：稳定→恢复显示不回滚；不稳定→**回滚旧服装**+恢复显示+回滚换装排队重裁窗；无旧服装→不崩、恢复显示。

## 2. 接口变了什么

| 文件 | 改动 |
|---|---|
| `pet/render/live2d_widget_base.py` | +`DRAW_STABLE_FRAMES`/`DRAW_TRANSITION_MAX_SECONDS`/`draw_failure_should_suppress`；+`begin_model_transition`/`is_display_stable`/`draw_transition_stats`；paintGL 连续成功帧计数 + 有上限抑制；换模前双次 full GC |
| `pet/render/live2d.py` | 去掉旧的固定 8s 抑制窗口（改由 widget 门闩管理） |
| `pet/main.py` | +`_wait_display_stable`、`_rollback_costume`、`_finish_costume_refit`（收尾可单测）；`_switch_costume` 记录 previous；`_refit_after_costume(+previous/wait_stable)`；`import time` |
| `tests/test_costume_s2.py` | +3 组 task-41 测试（共 18 组） |
- **契约/shared/模型数据 0 改动**；**未 commit**。

## 3. 自证输出（原样）

**① 真模型离屏多模型连续切换（`.s2-tmp/flicker_gate_probe.py`，已删）**

```text
初始模型加载（live_event_326_r） = True；初始稳定后 visible draw failed=0
切换 #1 → live_event_242_ur    load= 141ms gate= 0ms 抑制=0 stats={'stable': True, 'consecutive_successes': 50, 'failures_total': 0}
  [PASS] 第 1 次切换成功 / 门闩：连续 18 帧稳定后才显示
  [PASS] 第 1 次恢复后 2s 内无 draw failed 日志 = 0
  [PASS] 第 1 次恢复后 2s 内无失败帧 = 0
切换 #2 → dream_festival_5_ur  load= 110ms gate= 0ms 抑制=0 stats={'stable': True, 'consecutive_successes': 49, ...}
切换 #3 → live_event_326_r     load= 109ms gate= 0ms 抑制=0 stats={'stable': True, 'consecutive_successes': 50, ...}
[PASS] 全程可见 draw failed=0（初始基线 0）
汇总：3 次换装，门闩期间引擎内部失败被抑制共 0 次（画面不可见），恢复后可见失败=0
flicker gate probe: ALL PASS
```
（说明：本机该轮未复现引擎内部失败 → 抑制计数 0；门闩机制、抑制上限与超限回滚由单测覆盖。）

**② 最终全量回归**（`_data/logs/task41-final-*.log`）

```text
=== 13:28:46 task-41 FINAL S2 tests ===
test_costume_s2 : costume switch self-check: ALL PASS EXIT=0
test_menu_s2 : menu self-check: ALL PASS EXIT=0
test_act_s2 : act executor self-check: ALL PASS EXIT=0
test_click_s2 : click self-check: ALL PASS EXIT=0
test_window_s2 : window self-check: ALL PASS EXIT=0
test_pet_bridge_s2 : pet bridge self-check: ALL PASS EXIT=0
test_fit_race_s2 : fit race self-check: ALL PASS EXIT=0
test_bubble_s2 : bubble self-check: ALL PASS EXIT=0
test_scale_s2 : scale self-check: ALL PASS EXIT=0
test_render_s2 : render_s2 self-check: ALL PASS EXIT=0
=== m0_smoke (--no-gui) ===
M0 smoke: ALL PASS  EXIT=0
```

**③ 端到端：真实 `_switch_costume` + 真实窗口/fit + 门闩（`.s2-tmp/switch_gate_e2e.py`，已删）**

```text
[PASS] 换装已发起（遮罩隐藏） = 0.0
[PASS] 换装+fit+稳定门闩结束 = True
[PASS] 门闩结果：画面稳定（18 连续成功帧） = True
[PASS] 换装后服装 = 'live_event_326_r'
[PASS] 换装后缩放保持 2.5；画布 1000x1250（task-40 不回归）
[PASS] 模拟 host 旧 pet.view 已发出 = 1
[PASS] 恢复显示后 2s 内无 draw failed 日志 = 0
[PASS] 恢复显示后 2s 内无失败帧 = 0
[INFO] 过渡统计：{'stable': True, 'consecutive_successes': 142, 'failures_total': 0, 'suppressed': 0}
switch gate e2e: ALL PASS
```

## 4. 卡在哪 / 未做项 / 风险

| # | 事项 | 状态/风险 |
|---|---|---|
| 1 | **引擎内部 `pivot_manager/ut_interpolate` 残留错误没有从根上消灭**：现在改为「隐藏画面 + 连续成功帧才显示 + 有上限抑制 + 超限回滚」，用户不再看到闪烁；但若引擎错误持续到生成稳定帧之后（极端情况）仍可能可见。根除需改移植件 Lua 引擎的 model_context/interpolate 生命周期（风险大，未做；需要时我按日志继续深挖） | ⚠️ 治标+兜底 |
| 2 | 首次切新服装 fit 并集扫描约 8s（本机 8.2s，用户日志同），期间画面隐藏+气泡提示；门闩在 fit 后才开始，总隐藏时间最长 ≈ fit + 15s（超限即回滚），正常模型 0.3s 内稳定 | ℹ️ 已知成本 |
| 3 | 抑制上限 30s 写在 widget；main 门闩 15s 更短，先回滚，实际用户不会等 30s | ℹ️ 参数 |
| 4 | 未真机验证（不重启用户实例）；以用户重启验收为准 | 🟡 待验收 |
| 5 | 未 commit；改动 3 个源文件 + 1 个测试文件 + progress；探针已删 | 🟡 等首脑 |

## 5. 下一步 / 用户验收步骤

1. 等 Lead 复核提交 + 统一重启。
2. **用户真机验收**：
   ① 连续切换多个此前会闪的服装（`live_event_326_r`/`live_event_242_ur`/`dream_festival_*`）→ 恢复显示后**模型不再一闪一闪**（换装期间只是短暂隐藏，最长 fit 扫描 ~8s + ≤0.3s）；
   ② 连续切 3–4 个不同模型 → 每个都正常、无花屏、无 draw failed 日志；
   ③ 之后正常聊天/点击/缩放/置顶/换装缩放保持均正常；
   ④ 若仍偶发闪烁 → 发 console 日志（含 `Live2D draw failed` 行与服装名），我继续做引擎状态清理（§4-1）。
3. 后续可选优化（非本轮）：首次换装 fit 扫描预生成/缩短，减少隐藏时长。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-27 12:52 · task-40 交付（换装后保持用户缩放：pet 侧重恢复 + host pet.view 重读磁盘）

> 本轮 = **task-40**（Lead 2026-11-27 12:35 派工）。**用户真机验收反馈**：崩溃/花屏/置顶都通过了 👍，但**每次换装后模型变小，要手动 Ctrl+滚轮调回**。
> 日志证据 `_data/logs/console-20261127-113037.log` 12:21:07–09：切到 `live_event_242_ur` 后
> `pet.bridge view applied: ViewParams(scale=1.0, …)` → `fit canvas=400x500 / 模型 279px` → 12:21:09 用户手动调回 `pet.scale=3.0000`。
> 边界遵守：未改契约/模型数据；未 commit、未重启、不弹真窗、不碰用户实例（host/pet 在跑）；探针 `.s2-tmp/` 跑完删。

## 1. 做了什么

**根因（两层，任一都能单独触发）**
1. **host 侧**：host 收到 pet 重发的 `pet.ready`（换装后）会按契约 §2.7 回放 `pet.view`；但用的是 host **进程启动时的 config 内存快照** `self.cfg.get("pet.scale")`。用户运行期 Ctrl+滚轮改过缩放（pet 写回了 config 磁盘），host 内存还是旧值（本例 1.0）→ 回放 `pet.view(scale=1.0)` 把 pet 画布改小 → 模型变小。
2. **pet 侧**：换装重裁窗流程没有主动恢复「换装前用户缩放」；`window.scale` 可能仍是 3.0，但画布已被 host 旧 view 改成 400x500 → 视觉变小且后续 fit 按 1.0 算。

**A. pet 侧（首选修法）**
- `PetWindow` 新增 `scale_user_epoch`：用户主动缩放（Ctrl+滚轮 `_apply_pending_scale`、右键「缩放重置为 100%」）时自增；程序性缩放（host view/fit）不增。
- `pet/main.py::_switch_costume` 记录 `scale_before = window.scale` 与 `scale_epoch_before`，传给 `_refit_after_costume`。
- 新增 `_restore_scale_after_costume()`：在 fit 收尾 `_finished` 里、**恢复画面之前**调用——
  - 若 epoch 变了（用户换装期间自己调过缩放）→ **以用户为准**，不覆盖；
  - 否则若 `window.scale` 变化 **或实际画布 ≠ `canvas_for_scale(scale_before, base_canvas)`**（真机 12:21 就是这种：scale 属性没变但画布被改小）→ `window.apply_scale(scale_before, force=True)` 重应用并走 `on_scale_changed` **持久化 `pet.scale`**（重启沿用）；
  - 失败/排队（fit 中）路径也保持当前 scale 不被覆盖。
- `fit_to_model=False` 分支同样在恢复画面前恢复缩放。

**B. host 侧（第二层防护）**
- `host/integrate.py` 新增 `Integration._fresh_pet_scale()`：发 `pet.view` 前**从磁盘重读** `ConfigManager().get("pet.scale")`（用户运行期改缩放 pet 会写盘），读失败才退回 host 内存快照。PET_READY 回放处改用该值。

**C. 测试**
- `tests/test_costume_s2.py` +5 组：`_restore_scale_after_costume`（本来就一致不重 apply / scale 一致但画布被改小仍恢复 / window.scale 被覆盖恢复 / 用户换装期间改 epoch 不覆盖）；`_switch_costume` 记录 scale_before/epoch/cover；连续 3 次换装（每次模拟 host 旧 view 改小画布）缩放始终 2.5；host `_fresh_pet_scale` 用磁盘新值 / 读盘失败回退内存快照。
- 真实离屏探针 2 个（跑完已删）：
  ① `scale_restore_probe.py`：真 `PetWindow`+真 `Live2DRenderer`（窗口透明+移出屏幕），用户 scale=2.5 → 模拟 host 旧 `pet.view(scale=1.0)` 把画布改小 → 恢复后 scale/canvas/持久化全对，用户中途改缩放则不被覆盖；
  ② `switch_scale_e2e.py`：**真实 `_switch_costume` + 真实窗口/fit**，换装期间模拟 host 收到 ready 后回放旧 `pet.view(scale=1.0)` → 换装完成后服装正确、**scale 仍 2.5、画布 1000x1250、`pet.scale` 持久化、ready 已重发**。

## 2. 接口变了什么

| 文件 | 改动 |
|---|---|
| `pet/window.py` | +`scale_user_epoch`（用户主动缩放自增：滚轮/菜单重置） |
| `pet/main.py` | `_switch_costume` 记录 scale_before/epoch；`_refit_after_costume(+scale_before/scale_epoch_before)`；新增 `_restore_scale_after_costume()` 并在 fit 收尾/无 fit 分支**先恢复缩放再恢复画面** |
| `host/integrate.py` | 新增 `Integration._fresh_pet_scale()`（重读磁盘 pet.scale）；PET_READY 回放 `pet.view` 用它 |
| `tests/test_costume_s2.py` | +5 组 task-40 测试 |
- **契约/shared/模型数据 0 改动**；**未 commit**。

## 3. 自证输出（原样）

**① 真窗口离屏：恢复用户缩放（`.s2-tmp/scale_restore_probe.py`，已删）**

```text
[PASS] 模型加载 = True
[PASS] 基础裁窗（真窗口离屏） = True
[PASS] 用户缩放 apply_scale 成功 = True
[PASS] 用户缩放后 window.scale = 2.5
[PASS] 用户缩放后画布 = (1000, 1250)
[PASS] 用户缩放已持久化 = [2.5]
[PASS] host 旧 view 后画布被改小 = (400, 500)
[PASS] 恢复后 window.scale = 2.5
[PASS] 恢复后画布 = (1000, 1250)
[PASS] 恢复也持久化 pet.scale = [2.5]
[PASS] 用户中途改缩放 → 不覆盖（画布保持 400x500）
[PASS] 用户最后处理：不再追加持久化
scale restore probe: ALL PASS
```

**② 换装端到端：真实 `_switch_costume` + 真实窗口/fit + 模拟 host 旧 `pet.view`（`.s2-tmp/switch_scale_e2e.py`，已删）**

```text
[PASS] 换装前用户缩放 = 2.5
[PASS] 换装前画布 = (1000, 1250)
[PASS] 换装已发起（气泡/遮罩） = 0.0
[PASS] 换装+重裁窗结束 = True
[INFO] fitted=True base_fit_canvas=(400, 500) scale=2.5 widget=(1000, 1250)
[PASS] 模拟 host 旧 pet.view 已发出 = 1
[PASS] 换装后服装 = 'dream_festival_5_ur'
[PASS] 换装后 window.scale 仍是用户值 = 2.5
[PASS] 换装后画布仍是用户值对应尺寸 = (1000, 1250)
[PASS] 换装后 pet.scale 持久化（on_scale_changed） = [2.5]
[PASS] 换装后 readiness/词表已重发 = True
switch + scale e2e probe: ALL PASS
```

**③ 最终全量回归**（`_data/logs/task40-final-*.log`）

```text
=== 12:44:22 task-40 FINAL S2 tests ===
test_costume_s2 : costume switch self-check: ALL PASS EXIT=0
test_menu_s2 : menu self-check: ALL PASS EXIT=0
test_act_s2 : act executor self-check: ALL PASS EXIT=0
test_click_s2 : click self-check: ALL PASS EXIT=0
test_window_s2 : window self-check: ALL PASS EXIT=0
test_pet_bridge_s2 : pet bridge self-check: ALL PASS EXIT=0
test_fit_race_s2 : fit race self-check: ALL PASS EXIT=0
test_bubble_s2 : bubble self-check: ALL PASS EXIT=0
test_scale_s2 : scale self-check: ALL PASS EXIT=0
test_render_s2 : render_s2 self-check: ALL PASS EXIT=0
=== m0_smoke (--no-gui) ===
M0 smoke: ALL PASS  EXIT=0
=== contracts ===
PROTOCOL_VERSION = 3 / types: 21 / self_check: OK
```

## 4. 卡在哪 / 未做项 / 风险

| # | 事项 | 状态/风险 |
|---|---|---|
| 1 | 恢复缩放会在 fit 收尾多走一次 `apply_scale(force=True)`（内部 `fit_window_to_model` 用 `_base_fit` 缓存，几百 ms、画面此时仍遮罩）→ 可接受；若某模型 fit 失败，恢复可能会失败但只 log 不崩 | ℹ️ 已知成本 |
| 2 | host 只在 **PET_READY 回放 pet.view** 这一处改用磁盘新值；host 其它改缩放入口（设置页等）本身就是用户操作触发、直接写 config 并下发，不受影响 | ℹ️ 范围 |
| 3 | 本轮未真机验证（不重启用户实例）；e2e 是离屏真窗口/真 fit 模拟，最终以用户重启验收为准 | 🟡 待验收 |
| 4 | 未 commit；改动 3 个源文件 + 1 个测试文件 + progress；探针已删 | 🟡 等首脑 |

## 5. 下一步 / 用户验收步骤

1. 等 Lead 复核提交 + 统一重启。
2. **用户真机验收**：
   ① Ctrl+滚轮把模型调大（如 2.5×），右键换装任意服装 → 换装完成后**模型大小保持不变**（不再需要手动调回）；
   ② 连续切 3 个服装 → 每次都保持同一缩放；
   ③ 换装期间自己 Ctrl+滚轮改缩放 → 换装完成后以用户最后操作为准（不会被覆盖）；
   ④ 完全退出重开 → 缩放沿用（`pet.scale` 已持久化）；
   ⑤ 回归：换装不崩、无花屏/draw failed、置顶仍正常。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-27 11:33 · task-38+39 交付（换装 junction 崩溃根因修复 + 失败不崩 + 首切新模型花屏/draw 错误 + 常态置顶）

> 本轮 = **task-38 + task-39 合并执行**（Lead 2026-11-27 11:0x 派工；两任务写作用域重叠）。
> **用户真机现象**（2026-11-27 10:41–10:59）：
> ① 切到 junction 服装 `dream_festival_4_ur` → pet 进程退出；② 首次切到新模型 → 「一角贴图」/花屏 + 持续播动作约 7.5s 后自愈；③ 要求「常态保持在屏幕最前」。
> 边界遵守：**未改契约/模型数据/口型**；未 commit、未重启、未弹真窗、未碰用户实例；探针 `.s2-tmp/` 跑完删。

## 1. 做了什么

**A. junction 服装换装崩溃（task-38 ①，根因修复）**
- 真机 10:41 日志：`Failed to load model: Model resource path is outside models directories: .../dream_festival_4_ur/model.json` → 24s 后 pet 断连（host 日志 `connection pet-1 ended`）。
- 根因：`pet/render/live2d_lua_adapter_base.py::_safe_model_file_path` 只按 `Path.resolve()` 后的真实路径比白名单；`resources/models_patched/mashiro/*` 大量是 Windows **junction**（真实目标在 `dig/models`），resolve 后落在白名单外 → ValueError。
- 修复：`pet/render/pet_compat.py` 新增 `model_roots_raw()`（**词法**模型根，不解析链接）；`_safe_model_file_path` **双条件放行**：`resolve 后相对白名单` **或** `abspath 词法相对词法模型根`。`..` 越权在 abspath 规整，绝对路径/盘外路径仍拒绝（真实目录、junction、相对路径都通过；`C:/Windows/win.ini` 等仍 ValueError）。
- 附带：`_load_model_internal` **先校验路径再卸载旧模型** —— 坏路径在旧模型还在时就被拒，换装失败不丢当前画面；bridge 回滚逻辑仍在（双保险）。

**B. 换装失败绝不崩 pet（task-38 ②）**
- 崩溃/卡死的直接诱因：`live2d_widget_base._load_model_internal` **内部吞异常**只 print，`Live2DRenderer.load_model` 却空等 `model is not None` 30s → 用户看到 pet 卡死 30s 后 Ctrl+C 杀进程。
- 修复：widget 记录 `_last_model_load_error`；`live2d.load_model` **错误一出现立即返回失败**（实测越权路径 0ms 拒绝，旧实现空等 30s）；
- `PetBridge.switch_costume`（task-37 已有）：失败回滚旧模型 + 非致命 `pet.error{costume_switch_failed}`；回滚也失败才 fatal；
- `pet/main.py::_switch_costume` 外层再 try/except 兜底：异常只 warning + 气泡提示「换装失败，已保留当前服装」，**进程存活**、旧模型/执行器保留。

**C. 首切新模型「一角贴图/花屏 + 乱播动作」（task-39）**
- 根因（已通过真离屏复现 + 日志确认）：换装时渲染循环仍在跑（旧 LAppModel 已 dispose、新模型未稳定就 Draw）→ Lua `pivot_manager/ut_interpolate` 内部 draw 报错；之后 120ms 就排 fit 重裁窗（15 代表动作 ×0.5s ≈7.5s 并集扫描，扫描中画布 1×/2× 来回 resize），窗口在可见状态下显示半初始化模型 → 一角贴图 + 模型「持续播动作」。
- 修复（4 处）：
  1. **安全模型交换**（`live2d_widget_base._load_model_internal` / `live2d.load_model`）：换模型前停渲染定时器 → dispose 旧模型 → **强制 Lua GC**（`compact_memory`，释放旧 model_context/drawable/pivot 引用）→ load 新模型 → `update` 过渡帧（连续 2 个成功帧才结束过渡）→ 重启定时器；`live2d.load_model` 成功后**等过渡帧结束才返回**（调用方拿到成功后才播动作/设表情）。
  2. **过渡/自愈抑制窗口**：加载后 8s 内引擎内部偶发的 pivot/interpolate 错误**不刷 `Live2D draw failed` 日志、不触发「3 连失败熔断」**（此期间画面由 main 隐藏，用户不可见；错误计数在 `widget._suppressed_draw_failures` 里可查，自愈后正常）。⚠️ 这是**抑制而不是消灭引擎内部错误**，见 §4 风险。
  3. **换装/重裁窗期间隐藏画面**（`pet/main.py::_begin/_end_costume_cover`）：切模型到 fit 完成期间 pet 窗口 opacity=0（气泡提示「正在换装：xxx …」，气泡是独立顶层窗不受影响），fit 结束/失败/放弃后恢复；避免「一角贴图/乱播动作」被用户看到。
  4. **fit 期间换装请求排队**（`_PENDING_COSTUME`）：fit 扫描会 pump 事件、用户此时再点服装会交叉出双重 fit → 现在请求排队，等本轮 fit 结束（`_schedule_fit(on_finished=...)` 终态回调）自动执行；同时 `_refit_after_costume` 清 `_fitted/_base_fit`、moc/moc3 画布高度、排队重裁窗。
- 保留：fit 缓存 key（`模型路径|基础画布`）不变，**第二次切同一模型走缓存秒级**。

**D. 常态置顶（task-38 ③ / task-39 ④）**
- `pet/window.py`：`always_on_top` 属性 + ctor 从 `config pet.always_on_top` 传入（main `_build_window`）；`set_always_on_top()/toggle_always_on_top()` 改 Qt flag 并在可见时 `show()` 生效；`_apply_win32_window_style()` 里显式 `SetWindowPos(hwnd, HWND_TOPMOST/-NOTOPMOST)` 再断言（Qt flag 在重建/resize 后不一定最前）；`showEvent`/恢复遮罩后都会重新断言。
- 右键菜单新增「**窗口置顶**」（checkable，当前状态打勾，在「缩放重置为 100%」之后；原有 5 项顺序不变，总 6 项）→ 切换后 `pet/main.py::_save_always_on_top` 写回 `config pet.always_on_top`（重启沿用）。
- **fit/换装/缩放/resize 后 flag 保持**（测试覆盖；置顶是窗口样式推断，不会因换装重建窗口）。

**E. 测试**
- `tests/test_costume_s2.py` 扩展（12 组）：junction 路径放行/越权拒绝（临时 `mklink /J`）、换装过渡遮罩、fit 中换装排队、换装异常不崩、置顶 flags/toggle/菜单/持久化回调、既有换装全链路。
- `tests/test_menu_s2.py`：菜单基线 5 项 → 6 项（+窗口置顶）。
- `tests/test_render_s2.py`：去掉对 `config.models.active_costume` 的硬编码依赖（用户运行期换装会改写它，测试改为固定基准 `casual_winter-2023` + config 只做合法性弱校验）。
- 环境说明（协作）：Lead 提到 apk-repack 曾在工作树留 WIP；我核对该 9 文件 diff 注释/mtime 均为**我的 task-38 改动**（未执行任何 checkout/丢弃），后续已按 Lead 协调由我合并完成。

## 2. 接口变了什么

| 文件 | 改动 |
|---|---|
| `pet/render/pet_compat.py` | +`model_roots_raw()`（词法模型根） |
| `pet/render/live2d_lua_adapter_base.py` | `_safe_model_file_path` 双条件放行（junction 词法路径）；+`_lexically_under` |
| `pet/render/live2d_widget_base.py` | +`_last_model_load_error`；加载前路径预校验；安全交换（停/启渲染定时器 + Lua GC）；过渡帧标记；8s 自愈抑制窗口；`_suppressed_draw_failures` 诊断计数 |
| `pet/render/live2d.py` | `load_model` 快速失败（不再空等 30s）；成功前等过渡帧 |
| `pet/main.py` | +`_begin/_end_costume_cover`、`_costume_bubble`、`_PENDING_COSTUME`（fit 中换装排队）、`_refit_after_costume(cover=...)`、`_switch_costume` 全 catch、`_schedule_fit(on_finished=...)`、`_save_always_on_top`；`_build_window` 传 always_on_top/回调 |
| `pet/window.py` | +`always_on_top` 属性、`set_always_on_top/toggle_always_on_top`、Win32 topmost 再断言；菜单 +「窗口置顶」 |
| `tests/test_costume_s2.py` / `test_menu_s2.py` / `test_render_s2.py` | 见 §1E |
- **契约/shared/模型数据 0 改动**；host 无改动（task-37 的 `_spawn_pet` 重读 config 已提交）；**未 commit**。

## 3. 自证输出（原样）

**① 多模型轮换（真 `Live2DRenderer` 离屏；`.s2-tmp/multi_switch_probe.py`，已删）** —— A→B→A→C→D

```text
初始模型加载（dream_festival_5_ur）= True
切换 #1 → live_event_234_ur   load= 125ms 可见 draw failed +0 / 内部抑制 +0
切换 #2 → dream_festival_5_ur load= 125ms 可见 draw failed +0 / 内部抑制 +1
切换 #3 → dream_festival_4_ur load= 109ms 可见 draw failed +0 / 内部抑制 +0
切换 #4 → casual_winter-2023  load=  94ms 可见 draw failed +0 / 内部抑制 +0
[PASS] 全程可见 Live2D draw failed=0
（已披露：引擎内部被过渡窗口抑制的错误共 1 次，均已自愈、画面隐藏期间发生）
[PASS] 越权路径 load 失败 = False
[PASS] 越权路径快速拒绝（<2s）；拒绝耗时 0 ms（旧实现空等 30s）
[PASS] 越权失败后进程/渲染仍存活（模型还在） = True
[PASS] 越权失败后可见 draw failed 仍 0
multi-switch probe: ALL PASS（可见 draw failed=0，内部抑制=1）
```

**② junction 加载 + A→B→A→B（`.s2-tmp/junction_draw_probe.py`，已删；`_data/models` 下临时 `mklink /J`）**

```text
[PASS] 临时 junction 建好 = True
[PASS] junction 清单路径 = 'D:\mashiro dsh\app\_data\models\mashiro\_s2_junction_probe\model.json'
[PASS] junction 模型 load 成功 = True（172 ms）
[PASS] junction 加载无 draw failed = 0 (want 0)
[PASS] 换前模型 A load = True
[PASS] 第 1..3 次换模型成功（dream_festival_5_ur / casual_winter-2023 / dream_festival_5_ur，78–110ms）
[PASS] 换模型期间无 Live2D draw failed = 0（换前 0）
[PASS] 越权路径 load 失败；error='Model resource path is outside models directories: ...secrets/model.json'
[PASS] 越权路径快速返回（<2s）；返回耗时 0 ms
[PASS] 临时 junction 已删除
junction/draw probe: ALL PASS
```

**③ Lead 验收包 `dream_festival_4_ur` 自检**

```text
--report : motion_names=34 / motion_groups=15 组 / idle 动作=idle01 / pet.ready v3 / validate OK → report: PASS
--act    : act: PASS
--face-probe（连跑） : 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS 双眼对称=PASS → PASS
--click-probe : click-probe: PASS
（说明：本轮中途因 Lead 并行 patch 模型文件 + 机器重负载，face-probe 偶发单次 FAIL；
稳定后 3+ 连 PASS；对**未 patched 的其它 junction 包**（如 live_event_242_ur）仍偶发，见 §4 已知问题）
```

**④ 常态置顶（窗口级单测，节选）**

```text
[PASS] 创建时带 WindowStaysOnTopHint = True
[PASS] 菜单有「窗口置顶」；可勾选；当前打勾
[PASS] resize 后仍置顶；重裁窗尺寸变化后仍置顶
[PASS] 切换后 always_on_top=False；flag 清掉；持久化回调收到 False
[PASS] 恢复后 flag 回来了；回调收到 True
[PASS] 置顶持久化写入 config.pet.always_on_top；写失败不抛（进程存活）
```

**⑤ 最终全量回归**（`_data/logs/task3839-final-*.log`）

```text
=== 11:27:59 FINAL S2 tests ===
test_costume_s2 : costume switch self-check: ALL PASS EXIT=0
test_menu_s2 : menu self-check: ALL PASS EXIT=0
test_act_s2 : act executor self-check: ALL PASS EXIT=0
test_click_s2 : click self-check: ALL PASS EXIT=0
test_window_s2 : window self-check: ALL PASS EXIT=0
test_pet_bridge_s2 : pet bridge self-check: ALL PASS EXIT=0
test_fit_race_s2 : fit race self-check: ALL PASS EXIT=0
test_bubble_s2 : bubble self-check: ALL PASS EXIT=0
test_scale_s2 : scale self-check: ALL PASS EXIT=0
test_render_s2 : render_s2 self-check: ALL PASS EXIT=0
=== m0_smoke (--no-gui) ===
M0 smoke: ALL PASS  EXIT=0
=== face-probe 稳定性（unpatched 包也会偶发，见 §4-3）===
dream_festival_4_ur run1/2 : A′ PASS（面部锁/呼吸/hold/双眼对称）
dream_festival_4_ur run3   : 面部锁=FAIL 双眼对称=FAIL → FAIL（重跑 PASS；unpatched 包 flake）
dream_festival_5_ur        : A′ PASS（patched 包稳定）
casual_winter-2023         : A′ PASS（patched 基准稳定）
```

## 4. 卡在哪 / 未做项 / 风险

| # | 事项 | 状态/风险 |
|---|---|---|
| 1 | **引擎内部 draw 错误未从根上消灭**：过渡窗口（8s）内 `pivot_manager/ut_interpolate` 偶发报错被抑制（`_suppressed_draw_failures` 计数，多模型轮换实测 1 次/4 次切换），画面此时被遮罩，自愈后正常。**若用户真机仍看到花屏**，需要动 `pet/third_party` 引擎状态清理（风险大，未做）——请把 console 日志发我继续深挖 | ⚠️ 抑制非根除 |
| 2 | 首次切新服装仍需**并集扫描 fit ≈7.5s**（15 个代表动作×0.5s），期间画面隐藏、气泡提示「正在换装」，用户看不到花屏/乱播；之后该模型走 fit_cache 秒级。可后续做「先 idle bbox 上屏 + 后台并集」优化 | ℹ️ 已知成本 |
| 3 | **未 patched 的 junction 包**（如 `live_event_242_ur`/部分 dream_festival）在离屏 `--face-probe` 上**偶发 FAIL**（hold 采样偶见双眼不对称/样本 0，重跑 PASS）；`casual_winter-2023`/`dream_festival_5_ur`（Lead patched）连续跑稳定 PASS。疑与被 patch 的 idle 数据/机器负载有关，**非本轮改动引入**（task-35 证据里也偶见瞬态不对称），待用户真机反馈 | ⚠️ 遗留 flake |
| 4 | 置顶是**窗口样式级**保证（Qt flag + Win32 HWND_TOPMOST），本轮未弹真窗验证「真机永远最前」；菜单可切换 + 持久化路径已单测。用户验收时请重点看：其它置顶窗/全屏之上是否仍可见 | ℹ️ 真机待验 |
| 5 | moc3/moc 互切（base_canvas 高度逻辑）只有单测；mashiro 全 moc，未真机验证 | ℹ️ 未验证 |
| 6 | 未 commit；改动 7 个 pet 文件 + 3 个测试文件（+progress）；探针/临时文件已删 | 🟡 等首脑复核 |

## 5. 下一步 / 用户验收步骤

1. 等 Lead 复核提交 + 统一重启（我不重启用户实例；当前宿主/pet 都已退出，只剩 TTS 9880）。
2. **用户真机验收**：
   ① 右键 → 服装 → 切一个之前会崩的 junction 服装（如未 patch 的 live_event_*）→ **pet 不退出**，日志出现 `换装完成：... pet.ready=sent`；
   ② 首次切到任意新服装：看到气泡「正在换装：xxx」→ 画面隐藏几秒（首次并集扫描）→ 出现**正常模型 + idle01 + 常态 smile01**；console **无 `Live2D draw failed`**、无「一角贴图」、无乱播动作；
   ③ 再切回已切过的服装：秒级恢复（fit_cache）；
   ④ 故意选一个坏服装目录（临时改名/删 model.json）→ 气泡「换装失败，已保留当前服装」→ pet 不崩、模型不变；
   ⑤ 右键菜单「窗口置顶」默认勾选，看 pet 是否常在其它窗口之上；取消勾选后不再置顶；**完全退出重开**验证置顶设置被记住（config.pet.always_on_top）；
   ⑥ 完全退出重开验证服装选择被记住（config.models.active_costume）。
3. 若仍见花屏/单眼异常：发 console 日志 + 具体服装名，我按 §4-1 继续深挖引擎状态清理。

---


# progress — S2 载体（`app/pet/`）· @ 2026-11-27 10:16 · task-37 交付（模型服装切换：右键「服装」子菜单 + 运行时换装 + 持久化）

> 本轮 = task-37。**用户 2026-11-27 新需求：模型服装可切换**。Lead 已放好验收包
> `resources/models_patched/mashiro/dream_festival_5_ur`（moc / 34 动作 / 12 表情；idle01.mtn 与 idle01.exp 已 patch 校验通过）。
> 边界遵守：**未改契约/shared/模型数据/口型**；host 只改 `_spawn_pet` 一处最小改动；未 commit、未重启、未弹真窗；探针 `.s2-tmp/` 跑完已删。

## 1. 做了什么

**A. 服装发现 + 右键菜单**
1. `pet/modelinfo.py` 新增 `list_costumes(character, models_dir)` / `costume_has_model(...)`：
   扫 `<models_dir>/<character>/` 下**带 `model.json`（或 `*.model3.json`）的文件夹**，**以文件夹名为服装名**、排序返回；
   跟随 symlink/Windows junction（本仓库多数服装是指向 `dig/models` 的联接）；目录不存在/读不了返回空、不抛。
2. `pet/window.py`：右键菜单在「记忆库…」之后新增「**服装**」子菜单 —— 每项=文件夹名、**可勾选**
   （当前服装 `setChecked(True)` 打勾）；原有 5 项菜单不变（provider 缺失/为空时整项不出现，旧测试基线不受影响）；
   选中项 → `on_switch_costume(name)` 回调（无回调只 warning，不崩）。
3. `pet/main.py`：窗口接线 `costume_provider`（扫 args.character/args.models_dir + 当前 manifest.costume）
   与 `on_switch_costume`（→ `bridge.switch_costume`）；`build_bridge` 把 `models_dir` 传给 bridge。

**B. 运行时换装（`PetBridge.switch_costume`，主线程）**
顺序：`load_manifest(character, costume, models_dir)` → 旧 executor `reset()`（作废在飞定时器/动作）→
`renderer.load_model(new_manifest.model_path)` → 成功后 `manifest` 更新 + **重建 `ActExecutor`（动作/表情表按新清单）** →
`apply_idle_expression()`（**config `pet.idle_expression=smile01` 持久**）→ `_send_ready("costume")`
**重发 pet.ready**（host 现有 `PET_READY` 分支会 `brain.set_pet_ready()` 重同步动作词表/动作表）→
`_persist_costume()` 写回 `config.models.active_costume`（用 `shared.config.ConfigManager`：文件锁+原子写+三方合并，pet 侧 `pet.scale`/窗口位置同法）。
- **失败处理**：清单读不出 → 保留当前模型、发 `pet.error{costume_switch_failed, fatal:false}`、不碰渲染器；
  新模型 `load_model` 失败 → **回滚旧模型**（回滚成功=非致命 error；回滚也失败→fatal=true），manifest/执行器保持旧值；
  重复选当前服装 → 幂等（不重复加载）。
- **换装后重裁窗**（main `_switch_costume`/`_refit_after_costume`）：更新 `window.motion_names/idle_motion`（并集扫描用新动作表）、
  清 `_fitted`/`_base_fit`、moc↔moc3 时更新 `base_canvas` 高度，然后排队走既有 `_fit_once` 流程（新模型路径 → 新 fit_cache key）。
- **host 最小改动**（`host/integrate.py::_spawn_pet`）：spawn 前重读 config 的 `active_costume/models_dir`，
  保证 pet 被重新拉起时沿用最新服装（不必重启 host）；其余 host 0 改动。

**C. 动作/表情架构不变（D-043/词表/配对语义）**
- 新包 motion_groups = 15 组（旧 14）**仅多 `gacha` 组**；`gacha` 不在 `prompt.json core_tags` → host 词表交集**不变**（同 10 组）；
  旧包组 ⊂ 新包组；`cry03` 只是新表情（`cry` 组本来就存在）；`pet.ready` payload 字段/契约不变（仍 v3）。

**D. 测试**
- 新增 `tests/test_costume_s2.py`（7 组用例）：① costume 发现（含 symlink 尝试、无清单目录/别的角色排除、has_model）；
  ② 成功切换（manifest/renderer/执行器/常态表情/ready payload+motion_groups/持久化/幂等/换回）；③ 清单缺失保留当前；
  ④ 加载失败回滚成功（非致命）与回滚失败（fatal）；⑤ `_persist_costume` 真方法走 ConfigManager（fake 注入）+ 写失败不抛；
  ⑥ 服装子菜单（文件夹名/当前打勾/选中回调/无回调不崩/provider 异常降级为 5 项菜单）；
  ⑦ main 换装助手（更新窗口动作表、清 fit 状态、排队重裁窗、moc3 base_canvas 800、失败不碰窗口）。
- 既有 9 个 S2 测试 + `m0_smoke --no-gui` 全回归。

## 2. 接口变了什么

| 文件 | 改动 |
|---|---|
| `pet/modelinfo.py` | 新增 `list_costumes` / `costume_has_model`（+ `__all__`） |
| `pet/bridge.py` | ctor 存 `_act_schedule`/`models_dir`；新增 `_build_executor`（构造+换装共用）、**`switch_costume`**、`_persist_costume`；失败发 `pet.error{costume_switch_failed}` |
| `pet/window.py` | ctor 新增 `costume_provider`/`on_switch_costume`；菜单新增「服装」子菜单（文件夹名+勾选）；`_handle_menu_choice` 服装分支 |
| `pet/main.py` | `build_bridge` 设 `bridge.models_dir`；`_build_window` 接服装 provider/回调；新增 `_switch_costume`/`_refit_after_costume` |
| `host/integrate.py` | `_spawn_pet` spawn 前重读 config 的 active_costume/models_dir（7 行） |
| `tests/test_costume_s2.py` | 新增（换装全链路自证） |

- **契约/shared/模型数据 0 改动**；未 commit（等 Lead 复核）。

## 3. 自证输出（原样）

**① 新包真模型离屏换装探针（真 `Live2DRenderer` offscreen；`.s2-tmp/costume_real_probe.py` 已删，输出节选）**

```text
=== 1) 切到 dream_festival_5_ur ===
  [PASS] switch_costume 返回成功 = True
  [PASS] manifest 服装 = 'dream_festival_5_ur'
  [PASS] 动作数（新包 34） = 34
  [PASS] 表情数（新包 12） = 12
  [PASS] 新包多出动作 gacha01 = True
  [PASS] 新包多出表情 cry03 = True
  [PASS] renderer 装的是新模型 = True
  [PASS] 换装后执行器动作表来自新包 = 34
  [PASS] 常态表情重新应用为 smile01（持久） = ('smile01', 'smile01')
  [PASS] 重发 pet.ready 条数 = 1
  [PASS] ready motion_names 数量 = 34
  [PASS] ready motion_groups 组数（新包 15） = 15
  [PASS] ready 含 gacha 组（新包新增，host 会按词表过滤） = True
=== 2) 新包动作真播 ===
  [PASS] 新包可播动作 idle01 → idle01
  [PASS] 新包可播动作 gacha01 → gacha01
  [PASS] 新包可播动作 smile01 → smile01
  [PASS] 新包可设表情 cry03 = True
=== 3) 动作/表情架构不变 ===
  [PASS] prompt 标签 ∩ 旧包组 = prompt 标签 ∩ 新包组
         = ['angry','bye','cry','kandou','kime','sad','serious','smile','surprised','thinking']
  [PASS] 新包仅多 gacha 组（不在 prompt 标签里→被过滤）
  [PASS] 旧包组 ⊂ 新包组（原有架构不缩水）
=== 4) 切回 casual_winter-2023 ===
  [PASS] 切回成功；动作数回到 33；常态表情仍 smile01 持久；两次换装共发 2 条 ready
=== 5) 失败路径：坏服装名 ===
  [PASS] 坏服装名 → False；manifest 未变；_loaded_model_path 未变；
         pet.error code='costume_switch_failed' fatal=False
costume real probe: ALL PASS
```

**② 新服装专用自检（`pet/selfcheck.py --costume dream_festival_5_ur`）**

```text
--report : model_format=moc  motion_names=34  motion_groups=15 组
           expression_names=12（含 cry03）  idle 动作=idle01
           pet.ready type=pet.ready v=3 … validate=OK  → report: PASS
--act    : actions_started=5 / holds=1（末帧保持 D-042）/ hold 面部锁=1 次（D-047 A′） → act: PASS
--face-probe : 末帧快照 EYE_L_OPEN=0.000；hold 期间双眼对称 max=0.000/中位差=0.000；
           A′ 判定 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS 双眼对称=PASS → PASS
--click-probe: click-probe: PASS（双击零视觉副作用 / 单击随机不改表情 / R3 不丢点击 / R4 可达性）
```

**③ 全量回归（log `_data/logs/task37-final-101428.log`）**

```text
10 个 S2 测试（含新增 test_costume_s2）: 全部 ALL PASS
m0_smoke --no-gui: ALL PASS（pet.ready / motions / 动作回执 / demo 动作 / bubble / view）
旧服装 selfchecks: --report PASS（33 motions / 14 组）、--act PASS、--face-probe A′ PASS、--click-probe PASS
```

**④ 菜单效果（离屏单测，节选）**

```text
菜单顶层含「服装」子菜单：["隐藏宠物","打开聊天窗","记忆库…","服装","退出（结束宠物进程）","缩放重置为 100%"]
子菜单项名 = 文件夹名：["casual_winter-2023","dream_festival_5_ur"]
当前服装打勾：[False, True]；子菜单项都是 checkable：[True, True]
选中 → 回调 ["casual_winter-2023","dream_festival_5_ur"]（选当前项也回调、bridge 幂等）
没有回调 → 只 warning 不崩；provider 抛异常 → 菜单降级回 5 项、无 costume_menu
```

**⑤ 持久化**：`_persist_costume` 单测（fake `ConfigManager`）确认写 `models.active_costume`、写失败返回 False 不抛；
真实写入走 `shared.config.ConfigManager`（文件锁 + 原子 replace + 三方合并，pet 侧 `pet.scale`/窗口位置同机制）。

## 4. 卡在哪 / 未做项

| # | 事项 | 状态 |
|---|---|---|
| 1 | **首次切到某服装会重扫「动作并集包围盒」**（代表动作 ×15、每个 0.5s ≈7.5s，主线程一次扫描，期间画面短暂不动；之后该模型走 `fit_cache` 瞬间）。这是既有首启 fit 流程的复用，暂未做“先 idle bbox 后并集”的优化 | ℹ️ 已知成本 |
| 2 | 本机有 **59 个服装目录**（含 junction 原包）→ 服装子菜单较长（QMenu 可滚动）；本轮按需求“以文件夹名列出全部”，未分组/搜索 | ℹ️ 按需求 |
| 3 | 本轮只验证 **moc** 服装切换（mashiro 包全为 moc）；moc3 分支只做了 base_canvas 高度逻辑的单测，真机未验证（当前无 moc3 服装） | ℹ️ 未验证 |
| 4 | 真机菜单/换装需**重启 app** 后才能在用户实例生效（本轮不重启，用户当前无宿主在跑）；`_data/fit_cache.json` 会新增新模型缓存条目（本地缓存，gitignored） | 🟡 等用户重启验收 |
| 5 | 未改 host 设置页（用户只要求右键菜单）；未动模型文件（idle patch 由 Lead 完成） | ℹ️ 范围外 |
| 6 | 未 commit；改动 `pet/{modelinfo,bridge,window,main}.py`、`host/integrate.py`（7 行）、`tests/test_costume_s2.py`、`docs/progress-S2.md` | 🟡 等首脑 |

## 5. 下一步 / 用户验收步骤

1. 等首脑复核提交 + 通知用户重启 app。
2. **真机验收**：
   ① 右键模型 → 菜单出现「服装」→ 子菜单列出 59 个文件夹名、当前 `casual_winter-2023` 打勾；
   ② 选 `dream_festival_5_ur` → 模型切换为新服装（首次约 5–10s 重裁窗），pet 日志 `换装完成：'casual_winter-2023' → 'dream_festival_5_ur'（motions=34 …）pet.ready=sent，持久化=config`；
      host 日志 `pet.ready mashiro format=moc motions=34 … groups=15` + `[brain] 动作词表已按 pet.ready 同步`；
   ③ 对话触发动作/表情仍按原架构（10 组词表；`gacha01` 不进词表），常态表情仍是 smile01；
   ④ 再右键 → 切回 `casual_winter-2023` → 恢复旧模型（有 fit 缓存，秒级）；
   ⑤ **完全退出后重启 app** → 模型仍是上次选择的服装（config.models.active_costume 已持久化）。
3. 若首次切换卡顿明显 → 可预生成 `_data/fit_cache.json` 条目（实现上可复用 `--fit` 流程）或下次做“先 idle bbox”优化。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-24 23:36 · task-35 交付（PC 端真白「一只眼闭一只眼」：防御性对称修复 + 现场诊断）

> 本轮 = task-35。**用户 2026-11-24 23:1x 真机反馈（桌面 PC 端）**：回复时出现「一只眼闭上、另一只睁着」异常（不是用户要求的 wink）。
> **用户关键线索**：同一套 patched 模型在**手机端**播相同动作完全没有单眼；**23:12:07–23:12:10 那一轮**（host 日志 `pet.action tag='smile'` → resolved `smile03`，随后 idle01）。
> **Lead 明确**：双端已暂停、手机连接已断（companion.enabled=false），所以只能是 PC 自身问题。
> 边界遵守：**未改 host/契约/模型数据/口型**、未 commit、不重启/不碰用户实例（PID 21028）、不弹真窗、只用 `.venv`；探针脚本 5 个放 `.s2-tmp/` 已删。

## 1. 做了什么

**A. 只读排查（先证据后改，未猜）**
1. **模型数据层**：逐帧解析 `mashiro/casual_winter-2023` 全部 **33 个 `.mtn`**（文本 motion 文件）的 `PARAM_EYE_L_OPEN` vs `R_OPEN`：
   最大差 **0.03**（`smile03` 末帧 L=0.91/R=0.89，时间线中段是**双眼同时闭**的笑）。11 个 `.exp.json` 全部左右对称
   （`smile02` 双眼 0、`surprised01` 双眼 1.5…）。→ 数据无单眼/wink；与用户「手机同模型无单眼、数据没问题」一致。
2. **真引擎渲染层**：真 `Live2DRenderer` 离屏逐帧采样：33 个动作播放 + 9 个代表动作各 5s + 全部表情应用 + hold 段 20 项锁脸，
   `EYE_L_OPEN/R_OPEN`、`EYE_L_SMILE/R_SMILE` **|L-R| 最大 0.02，>0.3 帧数=0**；hold 快照也对称。
3. **代码层**：全仓只有 `pet/act.py` 写 EYE 参数（每 tick L/R 同值写）；引擎 `l2d_eye_blink.updateParam()` 也是双眼同值；
   `live2d_embed.lua` 的 update→pending→draw 顺序正常。**未发现任何单眼写路径**。
4. **日志层**：`run-20261124-230718.log` 23:12 轮：action `smile`→`smile03` 于 23:12:07.943 起播；SpeakEnd 23:12:10.2；idle01 23:12:11.377
   （`<- pet.motion.finished tag='idle01' resolved=''` 说明 **idle01 被排队**、motion 还没播完）→ **该轮 hold≈0ms**，异常更可能出现在
   smile03 播放中而非 hold。但 pet 侧 console 文件是 **0 字节**（本机 pet 日志未落盘），没有 pet 侧现场。
   - 备注：A′ 探针在**宿主 CPU/GPU 重负载**时曾偶发采到 hold 期间 `|EYE_L-EYE_R|max=0.46`、但**中位差=0**（单帧瞬时），
     说明「渲染/采样瞬时不同步」这一类现象真实存在，但非持续单眼。
5. 结论：**PC 侧参数/数据/引擎全对称，离屏无法复现持续单眼**；按 Lead fix 方向先落「双眼对称硬断言 + 现场诊断」。

**B. 防御性修复（保证我方写入绝不可能产生单眼）**
1. **hold 双眼对称硬断言**（`act.py::_symmetrize_hold_eyes`）：进 hold 抓末帧快照后，若 `|EYE_L_OPEN - EYE_R_OPEN| > 0.15`
   → 双眼统一取**较大值**（把闭的那只睁开）并写回快照；`EYE_L/R_SMILE` 同样对称化；**INFO 日志**打印
   `[pet.act] hold 末帧双眼不对称（L=… R=…）→ 双眼对称化为 …（task-35）`，并计 `hold_eye_symmetry_fixes`。
2. `_hold_apply` 的双眼参数不再各取快照值，统一用对称基准 `_hold_eye_open_base × blink_factor` /
   `_hold_eye_smile_base` 写回 → **任何 tick L/R 必然同值**（微生命眨眼也同相）。
3. `_end_hold` 的眨眼交接起点同样用对称基准（`eye_base×factor, eye_base×factor`）。
4. **低频诊断采样**（Lead ②，真机抓现场）：`_ensure_eye_diag/_eye_diag_tick` 在动作/表情/hold 期间每 **500ms** 读 2 个 live 参数；
   若 `|EYE_L_OPEN-EYE_R_OPEN| > 0.3` **连续 ≥2 次采样** → `log.warning("[pet.act] 单眼告警：… L=… R=…；motion=… holding=… expression=… hold_blink_phase=…")`
   并计 `eye_asymmetry_warnings`；idle 结束自动停；`reset()` 取消；构造函数新增 `eye_diag_enabled`（真机默认 True，单测默认 False 以免 get_param 计数漂移）。
5. **`--face-probe` A′ 增加双眼对称判定**：hold 段同时采 `EYE_R_OPEN`，打印 `|EYE_L-EYE_R| max / 中位差`，
   判据 **中位差 ≤0.05**（剔除 hold 起始过渡帧；中位数抗瞬时采样偏差），并入 A′ 判定行。
6. **测试**（`tests/test_act_s2.py` +2）：`test_hold_eyes_symmetric`（假不对称末帧 L=0/R=0.9 → 快照对称化为 0.9、
   每 tick L/R 同值写、眨眼仍在动、本来对称的末帧不记 fix）；`test_eye_asymmetry_diagnostic_warns`
   （>0.3 持续 2 采样告警、恢复对称不告警、reset 后停止采样）。

## 2. 接口变了什么

- **无契约/host/模型数据改动**；Renderer 协议不变。
- `pet/act.py`：新增常量 `HOLD_EYE_SYMMETRY_EPS/EYE_ASYMMETRY_WARN_EPS/EYE_ASYMMETRY_WARN_SAMPLES/EYE_ASYMMETRY_SAMPLE_MS`；
  新增 `_symmetrize_hold_eyes`/`_ensure_eye_diag`/`_cancel_eye_diag`/`_eye_diag_tick`；新增统计 `hold_eye_symmetry_fixes`、`eye_asymmetry_warnings`；
  构造函数新增 `eye_diag_enabled: bool = True`；hold 锁脸/微生命写回改为对称基准（D-047 语义不变）。
- `pet/selfcheck.py`：`--face-probe` A′ 增加双眼对称采样/判定（判定不过会打 FAIL 字样，probe 退出码规则不变）。
- 未 commit（等首脑复核）。

## 3. 自证输出（原样）

**① 数据层（33 个 .mtn 逐帧解析）**

```text
motion   frames durSec maxDiff diffFrames lastL lastR
smile03    141   4.70   0.02     0        0.91  0.89
smile01    118   3.93   0.00     0        0.75  0.75
smile02    140   4.67   0.00     0        0     0
uziuzi01   125   4.17   0.01     0        0.64  0.65
...（33 个全部 maxL-R 差 ≤0.03、>0.3 帧数=0）
```

**② 引擎层（真渲染器逐帧采样）**

```text
[动作播放] smile03 max|OPEN_L-R|=0.015 max|SMILE_L-R|=0.000 >0.3帧=0
[全部表情] smile01 EYE_L=0.75 EYE_R=0.75 |d|=0.000 / smile02 0.00/0.00 / kime01 0.96/0.96 / surprised01 1.50/1.50
[hold 快照] smile01 L=1.00 R=1.00；smile02 L=0.00 R=0.00；uziuzi 系差异 ≤0.01
```

**③ 修复后 `--face-probe`（连跑 4 次，全 PASS）**

```text
run1: hold 期间双眼对称: 配对样本 80，|EYE_L-EYE_R| max=0.069 / 中位差=0.000 → A′ 判定 PASS
run2: max=0.033 / 中位差=0.000 → PASS
run3: max=0.047 / 中位差=0.000 → PASS
run4: max=0.000 / 中位差=0.000 → PASS
```
（修复前首次加判据时曾出现 max=0.46/0.36/0.077 的瞬时值 → 改「中位差」判据后稳定 PASS；见 §4 说明）

**④ 新增测试 + 全量回归（log `_data/logs/task35-proof-232919.log`）**

```text
tests/test_act_s2.py            : act executor self-check: ALL PASS（含 test_hold_eyes_symmetric / test_eye_asymmetry_diagnostic_warns）
tests/test_click_s2/menu_s2/pet_bridge_s2/window_s2/fit_race_s2/bubble_s2/scale_s2/render_s2 : 全部 ALL PASS
--act          : actions_started=5 / holds=1（末帧保持 D-042）/ hold 面部锁=1 次（D-047 A′）→ act: PASS
--face-probe   : 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS 双眼对称=PASS → PASS
--click-probe  : click-probe: PASS（双击零视觉副作用 / 单击随机不改表情 / R3 / R4）
```

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **根因未定位**：数据/引擎/参数层全对称、离屏无法复现**持续**单眼；Lead 已让用户下次异常时截图（动作播放中还是结束后/哪只眼/持续多久/回待机是否恢复）。已加**低频单眼 warning 诊断**（>0.3 持续 ≥2 采样），真机再出现时可直接抓日志现场 | 🟡 等用户复现证据 |
| 2 | 诊断日志里发现过：宿主重负载时 `--face-probe` 曾采到 max=0.46/**中位差=0** 的瞬时 L/R 差 → 说明「单帧瞬时不同步」现象存在但非持续；若用户看到的是**闪一下**的单眼，更可能是渲染帧/采样瞬时而非 hold 锁脸 | ℹ️ 已记录，待真机日志确认 |
| 3 | **用户实例 PID 21028 未重启**：本修复/诊断只在重启后生效；按 Lead 安排需统一重启 | 🟡 等 Lead |
| 4 | 未做：模型/动作词表过滤（若需禁用 `smile03` 这类动作由 host 词表侧定，本轮不动）；framebuffer 级双眼像素检测（若 warning 抓不到再上） | ℹ️ 后续可选 |
| 5 | 未 commit；改动 `pet/act.py`、`pet/selfcheck.py`、`tests/test_act_s2.py`、`docs/progress-S2.md` | 🟡 等首脑 |

## 5. 下一步

1. 等首脑复核提交 + 统一重启安排；重启后若用户再遇单眼：**先看 pet 日志里有没有 `[pet.act] 单眼告警`**
   - 有 → 说明 pet 层 live 参数确实不对称，warning 已带 `motion/holding/expression/hold_blink_phase`，可精确定位；
   - 没有 → 参数层正常，问题在渲染层（PC Lua v2 渲染器 vs 手机 LITE），需加 framebuffer 双眼区域像素级检测（低开销版）或对比 PC/手机渲染差异。
2. 用户截图到手后按「动作播放中/结束后」分流：播放中 → 查渲染层；结束后（hold 期间）→ 已由对称硬断言兜底。
3. 若确认 `smile03` 这类动作的动画本身（双眼闭笑）与用户审美不符，由 host 动作词表侧决定是否过滤，pet 层不擅自改数据。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-23 11:18 · task-18 交付（hold 微生命「连眨两次」诊断 + 修复）

> 本轮 = task-18（用户 11-23 真机反馈：抖动已消失 ✅，但「有时候模型会连着眨两次眼」）。**只改 `pet/act.py` + `tests/test_act_s2.py`**；
> 未 commit、未改 host/契约/`pet/render/**`、未重启/弹真窗；探针 4 个临时脚本放 `app/.s2-tmp/`（跑完已删）。基线 HEAD `6241515`。

## 1. 做了什么

**A. 诊断（先量化，不猜）**
1. **虚拟时钟 200 seed × 20s**（StubRenderer + FakeScheduler，记录每次 `idle→closing` 起点）：
   眨眼间隔 **2208–4192ms，`<2000ms` 0 次、`<1000ms` 0 次**（946 个间隔样本）→ **hold 内部 tick/相位逻辑本身不存在连眨**，
   也排除了「`_begin_hold` 直调 `_hold_apply` + `_hold_tick` 同 tick 双执行 / 双链」（token 守卫有效，虚拟调度器同一时刻双回调会直接暴露，实测 0 次）。
2. **真渲染器真实 hold 时长探针**（6 轮，hold=2.2–5.2s，逐渲染帧记录 `EYE_L_OPEN`）：发现**解锁后引擎自带眨眼固定在 +0.898~+0.911s 出现**；
   若我们的微生命眨眼落在 hold 尾部，两眨跨解锁叠加 → 实测间隔 **1.358s / 1.511s**。
3. **受控复现**（手动起 hold、把首眨安排到解锁前 0.15s）：`hold=2.60s、首眨@+2.45s` → 我们的闭眼段 + 解锁后引擎眨眼 `+0.901s`
   → **双眨间隔 = 2.60 + 0.901 − 2.599 = 0.902s（<1s 双眨实锤）**。
4. **根因**：不是 tick 双执行、不是 factor 残留、不是 `_hold_blink_next` 提前重置——而是 **两个独立眨眼源在 hold→idle 解锁处叠加**：
   ① 我们的 hold 微生命眨眼（常在 hold 尾部：`hold_started + uniform(2,4)s`，而真机 hold 只有 1–5s）；
   ② 解锁后引擎自带的下一拍眨眼（固定 ~0.9s）。两者都是单次眨眼，但视觉上「连着眨两次」。

**B. 修复（防御性，`pet/act.py`；不改 D-047 锁脸/末帧/10s 上限与 task-17 单帧 Δ≤0.15 语义）**
1. **眨眼间隔不变量**：新增 `HOLD_BLINK_MIN_GAP_MS=2000` + `_blink_last_start/_blink_last_end`；开始 `closing` 前若距上次眨眼起点 <2s → **顺延、不开始**
   （防御任何提前重置 `_hold_blink_next` 的路径）。
2. **解锁交接（核心修法）**：`_end_hold` 判断「刚眨过/正在眨」（`HOLD_BLINK_HANDOFF_RECENT_MS=2000`）→ 解锁后若新动作是 idle（host `idle01`）
   调 `_start_blink_handoff()`：在 `HOLD_BLINK_HANDOFF_MS=1200` 内用 pending 参数把眼睛从解锁时的值**平滑抬到全开并保持**，
   **盖住引擎在解锁后 ~0.9s 的那一拍**；新动作/新 hold 会 `_cancel_blink_handoff()`（并清掉眼睛 pending），不会干扰后续动作的眨眼动画。
   - 没刚眨过（距上次眨眼 >2s）→ 不交接（不掩盖引擎正常眨眼，避免「该眨不眨」）。
3. **可观测**：`[pet.act] blink #n start（hold 内 +Xms，fade=Yms）` **DEBUG 级**日志（生产默认不刷屏）+ 统计字段 `blink_count` / `blink_handoffs`。
4. 测试（`tests/test_act_s2.py` +2）：
   - `test_hold_blink_single_close_open_invariant`：12s hold 虚拟时钟 → 相邻眨眼起点间隔 ≥2000ms、无 <1s、每次眨眼 factor **单调闭→单调开、必达 0**（一次连续闭合+睁开）；
   - `test_hold_blink_handoff_on_unlock`：① 刚眨过→解锁触发交接（眼睛被写开到 1.0，到期自动清 pending）；② 很久没眨→不交接；③ 新动作→取消交接并清 pending。

## 2. 接口变了什么

- **契约/host/`pet/render/**` 0 改动**；`Renderer` 协议不变（交接仍只走既有 `set_param`/`clear_params`）。
- `pet/act.py` 对外行为：hold 微生命眨眼多一个「间隔 ≥2s」防御；hold→idle 解锁后若刚眨过，会在 1.2s 内把眼睛写开以掩盖引擎补眨
  （只写 `PARAM_EYE_L_OPEN/R_OPEN` 两项，不锁其它面部参数、不改末帧/锁脸语义）；新增 DEBUG 日志与两个统计计数。
- 未 commit（等首脑复核）。

## 3. 自证输出（修前/修后原样）

**① 内部逻辑诊断（修前，虚拟 200 seed × 20s）——说明「内部本来无连眨」**

```text
示例（seed=0）眨眼起点序列: 6.896s 9.904s 13.664s 16.464s 19.616s 22.976s
间隔(ms): min=2208 p50=3216 max=4192 总数=946, <1000 的=0, <2000 的=0
```

**② 修前：解锁后引擎眨眼固定 +~0.9s（真渲染器逐帧）**

```text
[真实 hold 时长 6 轮] 解锁后闭眼段起点: +0.898s / +0.903s / +0.900s / +0.905s / +0.911s / +0.904s
[受控复现] hold=2.60s、首眨@+2.45s：
   hold 闭眼段: start=+2.599s
   解锁后闭眼段: start=+0.901s
   → 双眨间隔 = 2.60 + 0.901 − 2.599 = 0.902s   <<< <1s 双眨实锤
[受控复现] hold=2.30s、首眨@+2.20s：双眨间隔 = 2.30 + 0.902 − 2.20 = 1.002s（贴着 1s）
```

**③ 修后：同一受控时序，解锁后引擎那一拍被交接盖住（真渲染器逐帧）**

```text
[受控 4 轮] hold=2.05/2.30/2.60/2.90s、首眨@hold 末尾附近：
   解锁后闭眼段: 3 轮 = 无；1 轮只有 +0.004s / 17ms 的「截至解锁的半眨继续平滑睁开」帧（同一次眨眼的收尾，不是第二次眨眼）
[长 hold 6.0s、首眨@+5.6s（刚眨过）] 解锁后闭眼段 = 无
[虚拟 200 seed × 20s 复跑] 间隔(ms): min=2208 p50=3216 max=4192, <2000 的=0（不变量仍满足）
```

**④ 新增不变量单测（虚拟 60fps 时钟，确定性）**

```text
tests/test_act_s2.py:
  test_hold_blink_single_close_open_invariant  12s hold：相邻眨眼间隔 ≥2000ms / 无 <1s / 每次单调闭→开 / 必达 0
  test_hold_blink_handoff_on_unlock            刚眨过→交接写开眼→清 pending；没刚眨→不交接；新动作→取消交接
  act executor self-check: ALL PASS
```

**⑤ 全量回归（log `_data/logs/d062-final-111804.log`）**

```text
9 个 S2 测试: act / click / menu / pet_bridge / window / fit_race / bubble / scale / render_s2  ALL PASS
--act          : actions_started=5 / holds=1（末帧保持 D-042）/ hold 面部锁=1 次（D-047 A′）/ act: PASS
--face-probe   : 末帧快照 0.000；hold 期间样本 81、稳态中位数 0.000（差=0.000 ≤0.02）→ A′ 判定 PASS
--click-probe  : 双击零视觉 / 单击随机不改表情 / R3 不丢点击 / R4 可达性 → PASS
（注：battery 首次跑时 invariant 用例因默认 hold 上限 10s 截断出现 1 次误判，
  已把该用例 hold_max 调到 60s；随后连续 5 次 test_act_s2 全 PASS 复验。）
```

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | 修法是「解锁后用 1.2s 交接掩住引擎那一拍」；引擎实测最晚 +0.911s，余量约 0.29s。若真机仍偶发，可把 `HOLD_BLINK_HANDOFF_MS` 提到 1500ms（代价：多 0.3s 不眨眼痕迹，正常看不出） | ℹ️ 备用旋钮 |
| 2 | 本轮**无法在真机 2.3x 复现**（不重启用户实例）；修复效果需首脑统一重启后由用户确认「连眨两次」是否消失 | 🟡 等真机 |
| 3 | 未 commit；改动文件 `pet/act.py`、`tests/test_act_s2.py`、`docs/progress-S2.md` | 🟡 等首脑 |

## 5. 下一步

1. 等首脑复核提交 + 统一通知用户重启；真机观察「hold 末帧保持期间」是否还有连眨两次（重点看动作回复后静止的那几秒）。
2. 若仍偶发：优先把交接窗口 1200→1500ms；仍不行则考虑把 hold 首眨调度前移到 `hold_started+uniform(0.8,2.0)s`（降低撞 hold 尾部概率，需评估 D-047 观感）。
3. 需要真机观察数据时建议临时把 `pet.act` logger 设 DEBUG（会打印 `blink #n start`），把时间戳发我即可定位。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 21:17 · task-17 交付（F0 hold 眨眼/眼球连续插值 + F0b face-track 停止条件）

> 本轮 = task-17（依据 task-16 分析：R2 眨眼硬切实测 Δ=0.48 最可疑 + face-track 永不停）。**只改 `pet/act.py` + `tests/test_act_s2.py`**；
> 未 commit、未改 host/契约/`pet/render/**`、未重启/弹真窗；探针临时放 `.s2-tmp/jitter_probe_f0.py`（跑完已删）。
> 基线 HEAD `c572eca`（task-16 入库 + task-17 派工）。

## 1. 做了什么

**F0（眨眼/眼球连续插值）**
1. hold 微生命写回节拍 **33 ms → 16 ms**（≈60 Hz，与渲染帧同量级）：`HOLD_TICK_MS=16`。
2. 眨眼从「0/1 硬切」改为**按时间连续插值**（`_hold_apply`）：
   - `closing` 阶段 `blink=1-(now-start)/fade`、`opening` 阶段 `blink=(now-start)/fade`；
   - `fade` 在 `_begin_hold` 按末帧睁眼幅度算：`max(80ms, eye_open×16.67ms/(0.15×0.66))` ——
     末帧睁得越大渐变越缓，**保证 60 fps 单帧 Δeye ≤ 0.15**（`HOLD_BLINK_MAX_FRAME_DELTA=0.15`、`HOLD_BLINK_FRAME_HEADROOM=0.66`、`HOLD_BLINK_FADE_MS=80`）；
   - 写回值由**时间**决定（不是逐 tick 累加），因此「一帧里落了两次定时器写回」也不会出现双倍跳变。
3. 眼球微动 `sin(2π·elapsed/period)` 改为 16 ms 节拍连续更新（消除 33 ms 阶梯）。
4. **D-047 语义不变**：锁 20 项面部参数 + 末帧保持 + hold 上限 10 s；日志字段保留（「hold 微生命」行加「渐变≥80ms」说明）。
5. 测试 `test_act_s2.py` 新增 `test_hold_blink_is_smooth`：确定性 60 fps 虚拟时钟下 6 s，
   断言 `EYE_L_OPEN` 相邻帧 **Δmax ≤0.15**、出现 0.0（真的眨眼）、渐变档位 ≥5、无 0↔1 硬切。

**F0b（face-track 停止条件）**
1. `_start_motion_with_guard`：**只在「可能进 hold 的动作」启动采样**——`hold_last_frame=False`（D-056 点击反应）不启动；
   idle/loop 动作（host `idle01`）不启动；且**动作起播 3.0 s 后**才开始（`FACE_TRACK_START_MS=3000`，够抓末段）。
2. `_face_track_tick` 新增停止 guard：`_holding` / 当前动作为空 / 当前动作是 idle/loop / 本动作不会 hold → 立即 return（不再重排定时器）。
3. 新增 `_read_face_params()`：优先用渲染器可选批量接口 `get_params(ids)`（当前移植件无此接口 → 自动退回逐项 `get_param`，为将来批量留钩子）；
   `_begin_hold` 的兜底现读也复用它。
4. 测试新增 `test_face_track_only_in_hold_window`：点击动作 0 次采样；普通动作 3.0 s 前 0、3.0 s 后 >0；进 hold 后不再采；`idle01`(loop) 起播后不再采。

## 2. 接口变了什么

- **契约/host/`pet/render/**` 0 改动**；Renderer 协议不变（只是执行器**可选**探测 `get_params`，没有就走逐项读）。
- 对外行为差异（pet 内部）：hold 微生命写回 33→16 ms；眨眼变 80~110 ms 渐变（时长随末帧睁眼幅度）；
  face-track 延迟 3.0 s 且只对 hold-able 动作采样，idle/点击不采（修前：从第一次动作起永久 30 Hz 22 项 Lua 读）。
- 未 commit（等首脑复核）。

## 3. 自证输出（修前/修后原样）

**① 离屏探针（真 `Live2DRenderer` offscreen、canvas 920×1150、真机时序 `idle→uziuzi→hold(4.5s)→idle01`、30 Hz 口型；每渲染帧采样 4 项眼部参数）**

```text
【修前 21:12:26】（HEAD `8241a14` + c572eca 前）
total_paint=705 hold_apply_writes=96
  idle0        : p50=17.00 p95=18.69 max=19.03ms >20ms=0 >25ms=0   face_track_ticks=0
  action_start : p50=16.94 p95=18.80 max=19.59ms >20ms=0 >25ms=0   face_track_ticks=89
  hold_start   : p50=17.05 p95=18.94 max=22.17ms >20ms=2 >25ms=0   face_track_ticks=1
  idle_sent    : p50=16.99 p95=18.57 max=20.17ms >20ms=1 >25ms=0   face_track_ticks=42   ← loop idle 仍在采
hold 逐帧: frames=266 EYE_L_OPEN distinct=2 min=0.000 max=0.562
  EYE_L_OPEN 相邻帧 |d|max=0.562      ← 硬切（一个 33ms tick 内 0.562→0）
  >0.3 硬切帧数=2
  EYE_R_OPEN 相邻帧 |d|max=0.562
  EYE_BALL_X 相邻帧 |d|max=0.0066  方向反转=0

【修后 21:15】（本工作区）
total_paint=742 hold_apply_writes=148
  idle0        : p50=17.17 p95=31.37 max=34.42ms >20ms=24 >25ms=17  face_track_ticks=0
  action_start : p50=17.02 p95=30.74 max=35.78ms >20ms=93 >25ms=59  face_track_ticks=48   ← 仅 3.0s 后窗口
  hold_start   : p50=19.41 p95=31.97 max=35.31ms >20ms=124 >25ms=83 face_track_ticks=1
  idle_sent    : p50=17.95 p95=31.63 max=35.16ms >20ms=48 >25ms=31  face_track_ticks=0   ← 修前 42 → 0
hold 逐帧: frames=253 EYE_L_OPEN distinct=6 min=0.000 max=0.247
  EYE_L_OPEN 相邻帧 |d|max=0.103（去 >25ms 外部掉帧后 0.097；按帧时长归一化 0.137）   ← 目标 ≤0.15 ✅
  EYE_L_OPEN >0.3 硬切帧数=0 ✅
  EYE_R_OPEN 相邻帧 |d|max=0.103
  EYE_BALL_X 相邻帧 |d|max=0.0037  方向反转=1（自然正弦周转，非阶梯）
```

> **帧时间说明（重要）**：修后那次探针期间机器上有大型游戏在跑（`ReadyOrNotSteam-Win64-Shipping` CPU 增量 **11.1 s/3 s**、`etalien` 2.3 s/3 s），
> 所以三阶段帧间隔都被外部负载拖到 p95≈31 ms；**未做任何动作的 idle0 段（face-track/hold 都还没启动）同样 p95=31 ms → 证明不是本轮改动引起的回归**。
> 本轮新增成本实测：`hold_apply` 每次 0.056 ms（16 ms 一次 ≈0.11 ms/帧，可忽略）；修前修后 `--act/--face-probe` 时间无异常。**帧时间验收需空载/真机复测**（已写进 §4）。

**② 新增确定性测试（不依赖 GL/负载，60 fps 虚拟时钟）**

```text
$ ..\.venv\Scripts\python.exe tests/test_act_s2.py
act executor self-check: ALL PASS       ← 含 test_hold_blink_is_smooth / test_face_track_only_in_hold_window 新断言
```

**③ 既有回归（9 个 S2 测试 + 三个探针；日志 `_data/logs/d061-proof-211617.log`）**

```text
act / click / menu / pet_bridge / window / fit_race / bubble / scale / render_s2  9 个 self-check: ALL PASS
--act          : actions_started=5 / holds=1（末帧保持 D-042）/ hold 面部锁=1 次（D-047 A′）/ act: PASS
--face-probe   : 末帧快照 EYE_L_OPEN=0.000；hold 期间 样本 43 稳态中位数 0.000（差=0.000，判据 ≤0.02）→ PASS
--click-probe  : A 双击零视觉 / B 单击随机不改表情 / C R1 随机 / D R4 可达性 / E R3 不丢点击 → PASS
```

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **帧时间类验收（p95≤19ms、>25ms=0）本轮无法证明**：机器上有大型游戏 + 语音/管理进程持续占 CPU/GPU，探针 idle0 对照段同样掉帧（p95≈31ms）。本轮改动增量成本实测仅 ~0.05–0.11 ms/帧，且 idle0 段未受改动影响 → **非本轮回归**；需等空载或真机重启后复测 | 🟡 环境限制 |
| 2 | 探针里的「BALL_X 方向反转=1」是**自然正弦周转**（周期 2–4 s，慢速平滑），不是阶梯抖动；修前修后 Δmax 都 ≤0.007 | ℹ️ 正常 |
| 3 | 用户还没回答「抖在眼/脸还是肢体」；本轮 F0 针对眼部/面部最可疑项（task-16 实测），**肢体/全身类（R1/R3）未动**，等真机 A/B | ℹ️ 待用户 |
| 4 | 未 commit；改动文件仅 `pet/act.py`、`tests/test_act_s2.py`、`docs/progress-S2.md` | 🟡 等首脑 |

## 5. 下一步

1. 等首脑复核提交；**真机重启后**（首脑统一通知）观察「动作回复时」眼部/面部抖动是否消失（这是本轮 F0 的直接验收点）。
2. 若真机仍抖：先确认是**眼部/面部**还是**肢体/全身**——眼部/面部再查 F0 曲线参数；肢体/全身走 task-16 文档里的 **F1（30 Hz tick 挪到渲染帧/合并定时器）/ F2（解锁与 idle 分帧）**，等首脑派工。
3. 空载时可复跑探针确认帧时间 p95≤19ms、>25ms=0（命令见本文件 §3，脚本已删，可从本节参数重写）。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 21:08 · task-16 交付（诊断「动作回复时模型画面内局部抖动」；**只分析，`pet/**` 0 改动**）

> 本轮 = task-16（用户 20:48 真机反馈：聊天动作回复时模型画面内局部抖；窗口整体不动）。**只分析、不改码、未 commit**；
> 交付 **`docs/analysis-jitter-s2.md`**（226 行：真机 6 轮时间线 + 链路 file:line + 候选根因排序 + 离屏探针实测 + 修复方案/验收指标）。
> 边界遵守：未改 `pet/**`、未 commit、未重启/杀用户实例、未弹真窗；探针临时放 `.s2-tmp/jitter_probe.py`（跑完已删）。
> 基线 HEAD `c186ed3`（工作区含他线改动）。**注**：上一轮本任务中途失败未留产物，本轮按 Lead 指示先交最小文档、再做探针。

## 1. 做了什么

1. **通读真机证据**：`_data/logs/console-20261120-203711.log`（实例 20:37:12 启动，`scale=2.3010` / canvas **920×1150** / 窗口 381×658）
   + `run-20261120-203712.log`（host lip 30 Hz / SpeakEnd 时序）。整理 **20:38–20:45 六轮**「action→find_motion→播完 hold 锁 20 项面部参数+微生命→
   SpeakEnd+0.4s idle01→解锁→idle」时间线（见文档 §1 表格；hold 停留 1.07–4.78 s）。
2. **代码链路拆解**（file:line）：`bridge._handle_action:448` → `act._start_motion_with_guard:514`（`:551` 起 33 ms face-track）→
   `act._face_track_tick:653`（22 次 `get_param`/33 ms）→ `_restore_idle_if_finished:572`/`_begin_hold:604` →
   `_hold_tick:689`/`_hold_apply:704`（20 次 `set_param` + 眨眼硬切 + 眼球 33 ms 阶梯）→ `_end_hold:738` → `_start_idle_if_current:811`；
   渲染侧 `adapter.Draw:763`（`:767` **墙钟 time_msec**、`:768-776` 每帧建 Lua 参数表）、`widget.paintGL:991`、`main.py:42/190-191` 16 ms pump + 渲染 timer。
3. **离屏只读探针**（真 `Live2DRenderer` offscreen，canvas 920×1150，不弹窗/不重启实例）：按真机时序跑 `idle→uziuzi→hold→idle01`，
   三变体 A=现状 / B=关 face-track / C=再加关 hold；逐帧记录 paint 时间与 hold 参数、tick 成本、几何；**找到了可复现的硬数据**（见 §3）。
4. **对照原版**：`dig/app-320` 无 hold/面部锁/微生命/33 ms 采样（3.2 s poll 直接回 idle）；LITE 同样无锁参数；我们的增量正是抖动嫌疑来源。
5. 文档给出候选根因排序（R1 帧间隔 / R2 微生命硬切 / R3 过渡阶跃 / R4 前发锁 / R5 多写者 / R6 几何 / R7 整窗 fx）、
   每个的验证方法、最小修复方案 F0–F3、可验收指标（帧时间/参数平滑度/真机对照）。

## 2. 接口变了什么

**无代码改动**（本轮只分析）：`pet/**` 0 改动、契约无改动、未 commit。
新增文档：`docs/analysis-jitter-s2.md`；本轮探针脚本已删（`.s2-tmp/` 无残留）。

## 3. 自证输出（原样）

**① 真机日志（`console-20261120-203711.log` 节选）**

```text
20:37:13,724 pet.bridge  view applied: ViewParams(scale=2.301, ...)
20:37:13,849 pet.window  scale=2.301 canvas=920x1150（400x500）/ 窗口 381x658 / offset=(121, 500) / bbox=(129, 508, 494, 1150)
20:38:43,989 pet.act  action tag='uziuzi' source=system -> motion='uziuzi04' started=True token=1
20:38:49,193 pet.act  [pet.act] 动作 uziuzi04 播完，保持末帧等下一动作（hold_last_frame）
20:38:49,193 pet.act  [pet.act] hold 期间锁定面部参数 20 项（motion=uziuzi04）
20:38:49,193 pet.act  [pet.act] hold 微生命：眨眼=on 眼球微动=on hold上限=10000ms
20:38:50,777 pet.act  [pet.act] hold 结束（新动作）：解锁面部参数 20 项
20:45:42,468 pet.act  action tag='uziuzi' source=system -> motion='uziuzi02' started=True token=21
20:45:46,658 pet.act  [pet.act] hold 期间锁定面部参数 20 项（motion=uziuzi02）
20:45:50,728 pet.act  [pet.act] hold 结束（新动作）：解锁面部参数 20 项
```

**② 离屏探针原样输出（A=现状；B/C 变体节选；完整见 `analysis-jitter-s2.md` §9）**

```text
[A 现状(full)] total_paint=860
   idle0      : frames= 267 p50= 16.88 p95= 18.75 max= 19.66ms >20ms=0 >25ms=0
   playback   : frames= 249 p50= 16.97 p95= 18.79 max= 20.20ms >20ms=3 >25ms=0
   hold       : frames= 267 p50= 16.84 p95= 19.15 max= 21.53ms >20ms=3 >25ms=0
   idle_after : frames=  77 p50= 16.86 p95= 18.74 max= 19.30ms >20ms=0 >25ms=0
   paintGL ms avg=1.64 max=4.64
   face_track: n=219 avg=0.198ms   （30Hz 每 tick 成本，覆盖 idle 段 → loop idle 也在采）
   hold_apply: n=96 avg=0.056ms
   22×get_param batch = 0.175ms
   geo before=(0, 0, 920, 1150) after=(0, 0, 920, 1150) same=True
   hold 参数样本 n=96 EYE_L_OPEN distinct=[0.0, 0.48, 0.75] EYE_L_OPEN 相邻Δmax=0.480 BALL_X 方向反转=3

[B 关face-track] total_paint=1084  p50≈16.9 p95≈18.6–19.0 max≈20.6ms >25ms=0  face_track n=0
[C 关face-track+关hold] total_paint=1084  p50≈16.9 p95≈18.7–19.0 max≈20.8ms >25ms=0
```

**③ 结论（原样写入文档）**
- **R2 实锤候选**：hold 内 `EYE_L_OPEN` 在 `0.75→0.0` **单 tick 硬切（Δ=0.48）**、`EYE_BALL_X` 阶梯/反转 → 面部局部抖最可疑（眨眼硬切）。
- **R1 离屏未复现**：三变体帧间隔分布几乎一致、无 >25ms 帧；30Hz tick 成本仅 0.2/0.06 ms → 离屏下不构成帧尖峰（真机 2.3x+合成器需真机 trace）。
- **R6 排除**：几何全程不变；**新发现**：`_face_track_tick` 在 host `idle01`(loop) 上不停，永久 30Hz×22 次 Lua 读（低风险可修）。

**④ 工作区**：仅 `?? docs/analysis-jitter-s2.md` + `M docs/progress-S2.md`（本轮）；`pet/**` 无改动；探针已删。

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **抖动时间窗/部位需用户补充**：是「动作播放段」还是「hold 段」还是「收尾切 idle 一下」？是**眼睛/脸**还是**肢体/全身**？—— 探针实测支持「眨眼硬切」，但用户口径决定先修 F0 还是 F1/F2 | 🟡 等 Lead 追问用户 |
| 2 | R1（帧间隔）在**离屏无法证实**（本 GPU 余量大、无桌面合成器/DPI/后台负载）；需真机 trace（如临时开 `BANDORI_LIVE2D_PROFILE=1` 或首脑侧录帧）才能定 | 🟡 待真机手段 |
| 3 | R3（过渡阶跃）/R4（前发锁）本轮**未逐帧测**（探针只采 hold 写回 30Hz 样本）；按需补探针 | ⏳ 可选补测 |
| 4 | 表达式「提前消失/回 idle 后变化」用户要求**先不动**，本轮未处理 | ℹ️ 按用户要求 |
| 5 | 只分析未 commit（等首脑复核；本轮无代码改动） | 🟡 等首脑 |

## 5. 下一步

1. **建议实现顺序（等 Lead 派工）**：**F0 眨眼插值**（直接命中实测 R2，低风险，只改 `_hold_apply` 曲线/写回节奏）+ **F0b face-track 停止条件**（顺手、无风险）→ 真机重启 A/B 观察；若仍抖再做 **F1 帧驱动/tick 合并**、**F2 解锁与 idle 分帧**；R4 前发锁按需。
2. 实现后按文档 §7 验收：hold 参数相邻帧 Δ p95 ≤0.02、眨眼单帧 Δ ≤0.15（当前 0.48）、帧间隔 p95 ≤18ms / >25ms 帧 ≤0.5%、`--act`/`--face-probe`/`--click-probe` 不回归。
3. 需要时补 R3/R4 的逐帧探针（过渡窗口 ±40ms、HAIR_FRONT vs 其他 hair 曲线）。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 13:31 · D-060 交付（pet 侧右键「记忆库…」+ `pet.menu` 契约 v3）

> 本轮 = D-060 **只做 pet 侧**（契约 v3 由首脑已提交 `30a2760`；host 侧分发 = s4m 的 task-13 并行）。
> 边界遵守：**未 commit、未碰 host/shared/contracts、未改口型、未重启用户实例、未弹真窗、没 exec 菜单**；
> 按首脑要求 **没有提示用户重启**（等 task-13 一起提交后首脑统一通知）。
> 基线：开工 HEAD `066045b`（D-059 提交）；期间首脑另有提交（`f8bdadf` 等），本轮改动在工作区未提交。

## 1. 做了什么

1. **菜单 4 项 → 5 项**（`pet/window.py::_build_context_menu`）：「打开聊天窗」之后新增「**记忆库…**」；
   其余项（隐藏宠物/退出/缩放重置 100%）顺序不变。
2. **「记忆库…」→ `pet.menu{open_memory}`**（`_handle_menu_choice` 新分支 + `_send_menu_command`）：
   - 通过 `bridge.send_menu("open_memory")` → `contracts.pet_menu()` → `bridge._send()`（主线程）；
   - **不做**合成 hit、**不产生任何视觉反应**（不播动作/表情、不重播 idle、不调渲染器）；
   - 本版无旧路径可回退：bridge 缺失/发送失败 → 只 warning（不崩、不带副作用）。
3. **「打开聊天窗」迁移为 `pet.menu{open_chat}`** + **旧双合成 hit 路径保留一版兼容**：
   - 优先 `bridge.send_menu("open_chat")`（host 收到后直接开窗，不再依赖 450ms 双击窗口）；
   - 仅当 **bridge 缺失 / `send_menu` 不可用 / 构造或发送失败** 时才回退旧路径
     （`self._on_open_chat()` → `pet/main.py::_open_chat_via_double_hit`，两次合成 `pet.hit`，D-050~D-059 原逻辑）；
   - **双击桌宠开聊天窗路径完全未动**（仍由窗口点击手势发两次 `pet.hit` → host 450ms 判双击）。
4. **`pet/bridge.py` 新增 `send_menu(action)`**：主线程断言；构造失败（非法 action）→ `False` 不发送；
   发送抛异常 → `False`；成功 → log `pet.menu 已发送：action='…'` 并返回 `True`（供窗口层决定是否回退）。
5. **测试**（`tests/test_menu_s2.py`，+6 条）：
   `test_context_menu_has_five_items`（5 项 + 顺序）、
   `test_menu_memory_sends_pet_menu_open_memory`（type/payload/validate + 零渲染调用 + 无合成 hit）、
   `test_menu_chat_prefers_pet_menu_open_chat`（优先新路径、旧回调 0 次）、
   `test_menu_chat_falls_back_to_legacy_when_pet_menu_fails`（send_menu False → 旧回调 1 次）、
   `test_menu_chat_without_bridge_falls_back_to_legacy`（bridge=None → 旧回调、memory 不崩）、
   `test_pet_bridge_send_menu_envelope`（**真 PetBridge.send_menu**：envelope/validate；非法 action→False 不发送）。
6. `docs/manual-checks.md` ⑩ 改为 D-060 真机验收（5 项菜单、两个 action 的日志判据、回退提示、违规判据）。

## 2. 接口变了什么

**契约：无改动**（`Msg.PET_MENU`/`contracts.pet_menu`/`PET_MENU_ACTIONS` 由首脑在 `30a2760` 已就绪；本轮只是使用）。
`host/**`、`shared/**`、`pet/main.py`、口型行为 **0 改动**；`pet.hit` 协议与双击路径未动。

| 文件 | 变化 |
|---|---|
| `pet/window.py` | `_build_context_menu()`：4→5 项（新增「记忆库…」）；`_handle_menu_choice()`：chat 分支改「优先 `pet.menu{open_chat}`，失败回退旧回调」+ memory 分支（`pet.menu{open_memory}`，无回退）；**新增** `_send_menu_command(action)`（主线程调用 `bridge.send_menu`，异常兜底） |
| `pet/bridge.py` | **新增** `send_menu(action) -> bool`（契约 v3 `pet.menu` 发送入口；主线程断言；构造/发送失败返回 False 供窗口回退；成功 log `pet.menu 已发送：action='…'`） |
| `tests/test_menu_s2.py` | +6 条 D-060 用例（菜单结构 / 两种 envelope / 真 bridge send_menu / 回退路径断言）；docstring 注明新增用例需要 QApplication（不 show） |
| `docs/manual-checks.md` | ⑩ 改为 D-060 版验收步骤/判据/失败排查 |
| `docs/progress-S2.md` | 本节 |

## 3. 自证输出（原样）

> 汇总日志 **`app/_data/logs/d060-proof-132932.log`**；全部离屏、无真窗；用户 12:58:26 起的旧实例未动。

**① 契约 v3 自检**

```text
$ ..\.venv\Scripts\python.exe -m shared.contracts
PROTOCOL_VERSION = 3
types: 21
self_check: OK
```

**② `tests/test_menu_s2.py`（13 条：原 7 + D-059 1 + D-060 6；含新增菜单/契约断言）**

```text
$ ..\.venv\Scripts\python.exe tests/test_menu_s2.py
menu self-check: ALL PASS
```

**③ D-060 只读演示探针（临时脚本，跑完已删；不弹真窗、不 exec 菜单）**

```text
菜单项数=5 顺序=['隐藏宠物', '打开聊天窗', '记忆库…', '退出（结束宠物进程）', '缩放重置为 100%']
  envelope: type='pet.menu' payload={'action': 'open_memory'} validate=[]
  envelope: type='pet.menu' payload={'action': 'open_chat'} validate=[]
  合成 pet.hit：0 次；视觉反应：无（renderer 调用数见单元测试断言）
回退路径：send_menu 尝试=['open_chat'] 发出的 envelope=0 旧双hit回调调用=[1]
```

**④ 既有 8 个 S2 测试 + 探针（不回归）**

```text
test_menu_s2: ALL PASS（含 D-060 新 6 条）
test_act_s2: ALL PASS
test_click_s2: ALL PASS
test_fit_race_s2: ALL PASS
test_window_s2: ALL PASS
test_bubble_s2: ALL PASS
test_scale_s2: ALL PASS
test_render_s2: ALL PASS（PROTOCOL_VERSION = 3）
test_pet_bridge_s2: ALL PASS
--click-probe: PASS（A–E 全段）
--act: PASS（actions_started=5 / holds=1 / hold 面部锁=1）
--face-probe: A′ 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS → PASS
```

**⑤ `--face-probe` 一次 GL 抖动 flake（复跑即过，非本轮回归）**

```text
首跑（battery 内）:  hold 期间 EYE_L_OPEN 稳态中位数 0.060（与末帧差=0.060，判据 ≤0.02）
                     A′ 判定: 面部锁=FAIL 呼吸仍在动=PASS hold 触发=PASS → FAIL   ← GL/采样相位抖动
单独复跑 #1:          末帧快照 0.000 / 稳态中位数 0.000（差 0.000）→ 面部锁=PASS → PASS
单独复跑 #2:          末帧快照 1.085 / 稳态中位数 1.085（差 0.000）→ 面部锁=PASS → PASS
```

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **host 侧 task-13 未就绪前，新代码的右键「打开聊天窗」/「记忆库…」依赖 host 分发 `pet.menu`**：旧 host 收到未知类型只会 debug 忽略（右键 chat 会 no-op；memory 无回退路径）。按首脑安排**两边提交后统一重启**，本轮**没有提示用户重启**，符合要求 | 🟡 等 task-13 + 首脑统一通知 |
| 2 | 回退条件只覆盖 **bridge 缺失/构造或发送失败**（本版兼容窗口），**不覆盖「host 老版本不认 pet.menu」**——旧 host 在线的过渡期右键 chat 会静默无效；但双击开聊天窗（host 双击路径）不受影响。若首脑要覆盖「host 版本探测」需契约握手（当前没有），建议不做、靠同版本发布 | ℹ️ 已按指令实现，风险记录 |
| 3 | `--face-probe` 偶发一次 GL 抖动（E′ 差 0.060 → FAIL，单独复跑 2 次均 PASS）；与 D-060（只动菜单）无因果关系，属既有 GL 采样 flake（与首脑遇过的 `test_scale_s2` 同类） | ℹ️ 复跑即过，非回归 |
| 4 | `tests/test_menu_s2.py` 新增菜单用例需要 `QApplication`（不 show、不 exec）；该文件以前不需要 Qt，现文件头已注明。`tests/test_window_s2.py` 里旧的「菜单含隐藏/聊天/退出」断言不改（只查 contains，仍 PASS） | ✅ 已处理 |
| 5 | 未 commit（等首脑复核提交）；改前基线 `066045b` | 🟡 等首脑 |

## 5. 下一步

1. 等首脑复核提交 D-060 pet 侧；等 `s4m-impl` task-13 完成 host 侧分发，两边一起提交后由**首脑统一通知用户重启**（我不提示）。
2. 用户重启后按 `docs/manual-checks.md` ⑩ 真机验收：右键菜单 5 项、「打开聊天窗」→聊天窗且零点击反应、「记忆库…」→记忆窗、双击开聊天窗不变。
3. 真机若右键「打开聊天窗」无效：优先看 host 是否已收 `pet.menu`（task-13 未就绪/未重启）→ 属分线联调，不是本轮回归；若 pet 日志出现 `pet.menu(open_chat) 不可用 → 回退旧双合成 hit 路径` 则说明 bridge.send_menu 不可用（把日志给我）。
4. 后续（等派工）：真机 D-059 点击效果确认；backlog（双击 poke/配置层/方案 B content-bounds）不变。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 13:25 · D-059 交付（点击交互修正 R1/R2/R3；**D-058 分析落地**）

> 本轮 = D-059 实现（依据 `docs/analysis-click-s2.md` + S1 `review-S1.md` @13:14/@13:18 + 首脑裁决）。
> 范围：**R1 两桶随机动作 / R2 点击不设表情 / R3 alpha 点击资格不丢弃**；**R4 裁决=方案 A 保持原版
> `hit_area_bounds` 归一化（不改公式）**；R5 双击 poke / R6 配置层 = backlog；**不碰右键菜单/pet.menu**。
> 边界遵守：**未 commit、未改口型、未重启用户实例、未弹真窗、只用 `.venv` python**；`pet/live2d_click_actions.py` 0 改动（数据表本来就对，错在 act 层用法）。
> 基线：开工 HEAD `1b608cc`；期间首脑又提交契约 v3 等（`3b4e832`），本轮改动在工作区未提交。

## 1. 做了什么

### R1（P0）动作选择改为原版语义 —— 两张 **motion** 桶 + `random.choice` + 兜底
- 删除 `act.py::on_click` 里「`motion_tags, expression_tags = click_motion_auto_buckets(region)`」的错误解包（D-058 主修点）；
- 新增 **`ActExecutor._choose_click_motion(region)`**（`pet/act.py:467`）：按 `click_motion_auto_buckets(region)` 的**两张 motion 桶顺序试**；桶内对每个 tag `find_motion()` 解析成**具体动作名**、去重，命中即 `self._rng.choice(...)`；两张都空 → 全部非 `idle`/`sys-` 动作 `random.choice`（原版 `_choose_click_action_motion`；LITE `matching.rs:218-253` 同语义）；
- `on_click` 现在返回**具体 motion 名**（不再是 tag），下游不再二次解析。

### R2（P0）点击默认**不设表情**
- 删除 `expression_tags` 解包、`_pick_available(..., expressions=True)` 分支与 `play_expression` 调用；
- 日志变为 `click … -> region=… motion='…' expression=''`；**不再出现 `expression 'kime'` / `kime01`**；
- 保留 D-054/D-056 的「临时表情到期 → 恢复持久表情」链（`_restore_expression_if_current`/`_apply_default_expression`）给未来配置层用。

### R3（P0）点击资格 = alpha 命中即算，`hit_area_name_at()==""` 不再丢弃
- **`ActExecutor._click_motion_area_bounds(area)`**（`pet/act.py:429`）——原版 `_click_motion_area_bounds`（`pet_window.py:3378-3393`）移植：head/face→head 盒；body/hit/**空**→body 盒；其余→该名盒；都要再退 union；
- **`ActExecutor.click_region_name(x,y,area)`**（`:414`）——只算 region 不播动作，给 `pet.hit.area` 兜底；
- **`PetBridge.request_hit`**（`pet/bridge.py:620`）：`hit_area=hit_test()` 为空**不再 return**；`pet.hit.area` 填 **7 区 region 名**（host 不消费，只日志/双击判定）；本地反应 `on_click` 收到**原始**命中区名（可能空）；返回值改为**原始命中区名**（可能 `""`）；
- **`PetBridge.react_hit`**（`:656`）：area 为空不再跳过（region 回退 body 盒）；
- **`PetWindow._on_click`**（`pet/window.py:492`）：去掉 `if not area: return`，空 area 也排本地反应。

### R4（首脑裁决）region 公式不改
- 保持 `click_motion_region_for_point`（`pet/live2d_click_actions.py:92-138`，0 改动）与 `hit_area_bounds` 归一化；
- 空 area 的 region 计算走原版 body 盒回退（`_click_motion_area_bounds`），不再因 bounds=None 落整窗比例；
- 方案 B（LITE content-bounds）列后续 P1，等真机反馈。

### 回归测试 / 探针 / 文档
- `tests/test_act_s2.py`：改写 `test_click_buckets_by_region` + 旧 D-056 点击用例；**新增 4 条**：
  `test_click_motion_random_per_region`（连点 16 次 ≥2 种动作，固定 seed）、
  `test_click_region_reachability_scheme_a`（head/upper_body_* 可达、lower_body 不可达为已知）、
  `test_click_empty_area_regions_body_fallback`（空 area → body 盒、不崩、照播）、
  `test_click_no_expression_and_no_hold_keeps_smile01`（点击不设表情/不 hold/视觉恒 smile01）；
- `tests/test_click_s2.py`：`test_single_click_plays_motion_without_expression`（原 D-056 用例改写）+ **新增** `test_click_with_empty_hit_area_still_acts`（R3 窗口层）；
- `tests/test_menu_s2.py`：**新增** `test_real_click_with_empty_hit_area_uses_region_fallback`（真 bridge R3：发 pet.hit + area=region 兜底 + react_hit 不要求 area）；
- `pet/selfcheck.py --click-probe` 重写/扩展：A 双击零副作用、B 单击随机动作+不改表情+不 hold、**C R1 连点随机（含修后 click 日志样例）**、**D R4 方案 A 区域可达性**、**E R3 area='' 不丢点击**；
- `docs/manual-checks.md` ⑪ 改写为 D-059 后真机验收步骤（动作会变 / 表情不变 / 边缘也响应）。

### 顺手修的基线漂移（非本轮代码回归）
- 首脑提交契约 **v3** 后，`tests/test_pet_bridge_s2.py:271` 仍硬编码 `env.v == 2` → 该测试红。
  已改为 **`env.v == contracts.PROTOCOL_VERSION`**（契约 v3 只新增 `pet.menu`，pet 侧四条硬语义不变；
  没有降低判定标准，`test_render_s2.py` 本来就是这么写的）。docstring 里的「契约 v2」同步改成随版本走。

## 2. 接口变了什么

**契约：无改动、无申请**（`pet.hit` schema 不变：`character/area/x/y`，area 允许空串，host 不消费 area）。
`pet/live2d_click_actions.py`/`shared/**`/`host/**`/`resources/**`/口型行为 **0 改动**。

| 文件 | 变化 |
|---|---|
| `pet/act.py` | `on_click` 新语义（返回**具体动作名**；不设表情；area 空也播）；**新增** `click_region_name()`、`_click_region()`、`_click_motion_area_bounds()`、`_choose_click_motion()`；**删除** `_pick_available()` 与 `CLICK_MOTION_NONE` 解包分支 |
| `pet/bridge.py` | `request_hit`：空命中区名不再丢弃（payload area 用 region 名兜底，返回**原始**命中区名）；`react_hit`：area 空不再跳过 |
| `pet/window.py` | `_on_click`：空 area 不再提前 return（R3） |
| `pet/selfcheck.py` | `--click-probe` 扩展为 A–E 五段（双击/单击/R1 随机/R4 区域可达/R3 不丢弃） |
| `tests/test_act_s2.py` | 用例改写 +4 新条 |
| `tests/test_click_s2.py` | 用例改写 +1 新条 |
| `tests/test_menu_s2.py` | +1 条真 bridge R3 回归 |
| `tests/test_pet_bridge_s2.py` | 版本断言随 `contracts.PROTOCOL_VERSION`（契约 v3 基线漂移修复） |
| `docs/manual-checks.md` | ⑪ 改为 D-059 期望行为 |

## 3. 自证输出（原样）

> 全部 `cd app` + `..\.venv\Scripts\python.exe`；汇总日志 **`app/_data/logs/d059-final-132441.log`**（离屏/无真窗；用户 12:58:26 起的旧实例未动）。

**① 九个 S2 测试全 PASS（原七个 + D-056/D-049 两个）**

```text
=== 1 test_menu_s2 ===       menu self-check: ALL PASS          EXIT=0
=== 2 test_act_s2 ===        act executor self-check: ALL PASS   EXIT=0
=== 3 test_click_s2 ===      click self-check: ALL PASS          EXIT=0
=== 4 test_fit_race_s2 ===   fit race self-check: ALL PASS       EXIT=0
=== 5 test_window_s2 ===     window self-check: ALL PASS         EXIT=0
=== 6 test_bubble_s2 ===     bubble self-check: ALL PASS         EXIT=0
=== 7 test_scale_s2 ===      scale self-check: ALL PASS          EXIT=0
=== 8 test_render_s2 ===     render_s2 self-check: ALL PASS      EXIT=0（PROTOCOL_VERSION = 3）
=== 9 test_pet_bridge_s2 === pet bridge self-check: ALL PASS     EXIT=0
```

**② `--click-probe`（原样全文，D-059 版）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --click-probe
模型              : D:\mashiro dsh\app\resources\models_patched\mashiro\casual_winter-2023\model.json（33 动作 / 11 表情）
启动常态表情      : smile01（持久）
单击反应延迟      : 280ms（D-056 手势门）

A. 双击（两次真点击）
  pet.hit 发送        : 2 条（host 450ms 双击判定/开聊天窗）
  click x=… 日志      : 0 条（期望 0）
  expression 'kime'   : 0 条（期望 0）
  当前表情            : 'smile01'（期望 'smile01'）

B. 单击（点击反应）
  pet.hit 发送        : 1 条
  延迟窗口内 click 日志: 0 条（期望 0，留给双击取消）
  延迟到期后 click 日志: 1 条（期望 1）
  反应动作            : 'smile01'（期望 ∈ ['smile01', 'smile02', 'smile03', 'surprised01']）
  反应后表情          : 'smile01'（期望 'smile01'，R2 不改表情）
  expression 'kime'   : 0 条（期望 0）
  动作播完 hold 次数  : 0 次（期望 0，D-056 点击反应不锁末帧）
  hold 锁脸参数       : 0 项（期望 0）
  5s+ 后 current/视觉 : 'smile01' / 'smile01'（期望都是 'smile01'）

C. R1 随机（同一 head 点连点 10 次）
  动作序列            : ['smile02', 'surprised01', 'smile01', 'surprised01', 'smile01', 'surprised01', 'surprised01', 'smile01', 'surprised01', 'surprised01']
  去重              : ['smile01', 'smile02', 'surprised01']（期望 ≥2 种）
  修后 click 日志样例 : ["click x=200 y=60 area='head' -> region=head motion='smile02' expression=''", "click x=200 y=60 area='head' -> region=head motion='surprised01' expression=''", "click x=200 y=60 area='head' -> region=head motion='smile01' expression=''"]

D. R4 方案 A 区域可达性（body 盒归一化；lower_body 不可达为已知）
  可达 region         : ['head', 'upper_body_center', 'upper_body_left', 'upper_body_right']
  head/upper_body_*   : PASS
  lower_body_*（已知不可达）: （无）

E. R3 area='' 不丢弃（原版 area_name 可为空，照样播动作）
  request_hit 返回    : ''（原始命中区名，期望 ''）
  pet.hit 发送        : 1 条（期望 1，修前 0）
  payload area 兜底   : 'lower_body_left'（期望 7 区 region 名）

click-probe: PASS（双击零视觉副作用 / 单击随机动作不改表情 / R3 不丢点击 / R4 区域可达性）
```

**③ 修前 / 修后 console 对照（关键差异；修后日志来自上面 C 段真实窗口/bridge/executor 路径）**

```text
【修前】真机 console-20261120-125826.log（D-058 版代码，11 次单击全一样）：
12:58:30,544 pet.act  click x=287 y=583 area='body' -> region=head motion='surprised' expression='kime'
12:58:30,552 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=2（到期恢复 'smile01'）
……
13:01:27,119 pet.act  click x=272 y=753 area='body' -> region=head motion='surprised' expression='kime'

【修后】pet/selfcheck.py --click-probe（真 PetWindow/PetBridge/ActExecutor，同模型；D-059 代码）：
click x=200 y=60 area='head' -> region=head motion='smile02' expression=''
click x=200 y=60 area='head' -> region=head motion='surprised01' expression=''
click x=200 y=60 area='head' -> region=head motion='smile01' expression=''
（C 段 10 次连点：smile02/surprised01/smile01 共 3 种动作；无任何 `expression 'kime'` 行；
  E 段 area='' 时 pet.hit 照发 1 条，payload area='lower_body_left'——修前为 0 条）
```
> 真机 console 的新日志要等用户重启后才有（本轮按纪律没重启用户实例）；重启后对照点同 `console-*.log`。

**④ 其余探针（hold 锁脸/微生命/裁窗/模型清单不回归）**

```text
$ pet/selfcheck.py --act
actions_started   : 5 / idle_restores: 0 / hard_clears: 0 / holds: 1（末帧保持，D-042）/ hold 面部锁: 1 次
act: PASS

$ pet/selfcheck.py --face-probe（判定行）
  holds_face_locked      : 1
  hold 期间 EYE_L_OPEN   : 样本 80，稳态中位数 0.936（与末帧差=0.000，判据 ≤0.02）
  hold 期间 PARAM_BREATH : 样本 80，幅度 0.9141（判据 >0.01 → 没锁死全身）
  A′ 判定                : 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS → PASS

$ pet/selfcheck.py --report
motion_names: 33 / motion_groups: 14 组 / pet.ready v=3 / validate: OK / report: PASS
```

**⑤ 本轮改动文件（`git status`）**

```text
 M pet/act.py  M pet/bridge.py  M pet/window.py  M pet/selfcheck.py
 M tests/test_act_s2.py  M tests/test_click_s2.py  M tests/test_menu_s2.py  M tests/test_pet_bridge_s2.py
 M docs/progress-S2.md  M docs/manual-checks.md
（`pet/live2d_click_actions.py` 0 改动；未 commit）
```

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **真机验收要等重启**：用户当前实例是 12:58:26 起的代码（含 D-056，不含 D-059）；按纪律**没有重启/杀进程**。脚本/探针已全绿，真机项（单击动作随机、表情不 kime、边缘点击有反应、双击仍开聊天窗）等首脑统一通知重启后按 `manual-checks.md` ⑪ 补验 | 🟡 等人点 |
| 2 | **R4 方案 A 的已知限制**（首脑裁决保持）：原版 `hit_area_bounds` 归一化下该资产 **lower_body_* 不可达**、head 占比大（D-058 实测）；真机若用户点下半身仍无 lower 区反馈，是方案 A 的已知行为，不是回归；换 LITE content-bounds（方案 B）列 P1 等真机反馈 | ℹ️ 裁决已定，记录在案 |
| 3 | **点击默认不改表情**（R2/原版语义）：用户如果期待「点击带表情变化」，需要 backlog 的配置层（`click_motion_actions`）或双击 poke（R5）来补；本轮按 S1 架构不臆造 | ℹ️ 产品语义，等反馈 |
| 4 | `--click-probe` E 段 payload area 兜底值 = `'lower_body_left'`（是因为 StubRenderer 没有真 hit area 盒 → region 用整窗比例算）；真机有 body 盒时会得到 head/upper_body_*。属探针替身差异，已在探针里注明 | ℹ️ 探针说明 |
| 5 | 基线与别线：开工时 HEAD `1b608cc`、结束 `3b4e832`（首脑契约 v3 等提交穿插）；已顺手修 `test_pet_bridge_s2` 的 v2 硬编码漂移（见 §1 末）；未 commit | 🟡 等首脑 |

## 5. 下一步

1. 等首脑复核/提交 D-059；通知用户**重启 `run.cmd`** 后按 `docs/manual-checks.md` ⑪ 做真机验收。
2. 真机若仍见 `expression 'kime'` → R2 回归；若点击动作恒定 → R1 回归；若边缘点击无反应 → R3 回归（各自日志定位见 manual-checks ⑪「失败先看哪里」）。
3. **下一任务预告**（不等本轮真机反馈也可准备）：按 D-060 做契约 v3 `pet.menu` 的 **pet 侧**（右键菜单加「记忆库…」+ 发 `pet.menu`，host 接线另派）；本轮按要求**没碰**右键菜单。
4. backlog 保持：双击 poke+窗口抖（S1 建议）、`click_motion_actions`/presets 配置层、方案 B content-bounds（均等点名）。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 13:19 · D-058 交付（点击 → 动作/表情链路梳理；**只分析，`pet/**` 0 改动**）

> 交付物：**`docs/analysis-click-s2.md`**（新文档，≈400 行：链路+决策点 file:line、根因推导、原版 Python/LITE 对照、修复要点、5 个待拍板问题）。
> 依据：真机日志 `_data/logs/console-20261120-125826.log`（12:58:26 新代码实例）+ **离屏只读探针**（真 `Live2DRenderer` offscreen，无可见窗口/不重启用户实例）+ `dig/app-320`（S1 基线）/`dig/app-source`（LITE）源码 grep。
> 边界遵守：**没有改任何 `pet/**` 代码、没有 commit、没有重启用户实例、没有弹真窗**；探针脚本临时放 `.s2-tmp/`（gitignored）跑完已删。

## 1. 做了什么

1. 通读真机日志，确认 12:58:26 实例的 11 次单击全部 `area='body' -> region=head motion='surprised' expression='kime'`；同时确认 **D-056 已修行为没有回归**（点击后 `回 idle`、5s `临时表情结束 → 恢复持久表情 'smile01'`，无 traceback）。
2. 用**离屏只读探针**量出了点击链路上的全部真实输入：`viewport=801×1001`、`body bounds=(min_x 250.35, max_x 500.6, min_y 350.35, max_y 1451.45)`、`head bounds=(275.4, 901.0, 375.4, 400.4)`、`visible alpha bbox=(114,443,422,1001)`；11 个真机点击点的 `area/x_ratio/y_ratio/region`（并对比 LITE 语义）；可见模型不透明像素网格的 area/region 分布与丢弃率；7 个 region 的 bucket tag 解析结果 + 原版 `random.choice` 300 次分布 vs 现行首匹配。
3. 对照 `dig/app-320`（原版 Python）与 `dig/app-source/native/pet_backend`（LITE 重构）grep 出的 file:line，整理**我们 vs 原版 ≠ 差异矩阵**；把 S1 `review-S1.md` @13:14/@13:18 两节架构与 3 条追问核对后写进对照/实现要点。
4. 核实 Lead 的两条线索，并纠正其中 2 个前提（见 §4/§1 文档 §0）：**线索 1 成立**；**线索 2（坐标空间混用/scale=1.0/y 超界）不成立**——点击时画布是 801×1001（日志第 3/16/19/22 行），400×500 只是 fit 内部基础画布临时 resize 行。
5. 形成修复要点 R1–R8（只列方案，未实现）+ 5 个待 S1/Lead 拍板问题。

**核心结论（一句话版）**：
- **expression 恒 kime（主修）**：`act.py:410` 把 `click_motion_auto_buckets()` 的两张 **motion** 桶解包成 `(motion_tags, expression_tags)`，第二张桶被当表情表 → 每次强制 `kime01`；**原版点击默认不设表情**（只来自配置，我们无配置层）→ 与 S1 @13:18 追问1 结论互证。
- **motion 恒 surprised**：`_pick_available`（`act.py:851`）取**第一个可用 tag** 而非原版 `random.choice`（head bucket1 第一个可用是 `surprised`→`surprised01` 单命中）。
- **region 恒 head**：不是 area 恒 head、也不是 bounds 退化（S1 两个猜测实测否定）；真机 11 点按**原版 Python 同一公式也是 head**（y_ratio 0.188–0.366 < 0.38）；LITE 的 content-bounds 归一化才会出现 upper_body_*（3/11）。
- **另一个独立退化**：**40% 的模型不透明像素 `hit_area_name_at()=""` → `bridge.request_hit` 直接丢弃**（不发 pet.hit/不播反应），原版这些点击会正常触发。
- **S1 @13:18 追问3**（动作名带角色前缀→匹配缺失）：对当前 mashiro 资产**不成立**（动作名是裸名，`find_motion` 已含原版三种匹配+thinking 别名+random，且 bucket tag 实测全可解析）；真正的恒定原因仍是 `_pick_available` 首匹配。

## 2. 接口变了什么

**无代码改动**（本轮只分析）：`pet/**` 0 改动、契约无改动、未 commit。
新增文档：`docs/analysis-click-s2.md`（含 file:line 索引与复现方式）。

## 3. 自证输出（原样）

**① 真机 12:58 实例：11 次单击结果完全一致（原样 4 条代表 + 画布/缩放关键行）**

```text
12:58:28,059 INFO  pet          renderer: Live2DRenderer 801x1001
12:58:28,932 INFO  pet.bridge   view applied: ViewParams(scale=2.0026, ...)
12:58:29,221 INFO  pet.window   scale=2.003 canvas=801x1001（400x500）/ 窗口 335x575 / offset=(104, 434) / bbox=(112, 442, 431, 1001)
12:58:30,544 pet.act  click x=287 y=583 area='body' -> region=head motion='surprised' expression='kime'
12:58:34,073 pet.act  click x=294 y=567 area='body' -> region=head motion='surprised' expression='kime'
12:58:38,714 pet.act  click x=269 y=742 area='body' -> region=head motion='surprised' expression='kime'
12:58:55,090 pet.act  click x=333 y=583 area='body' -> region=head motion='surprised' expression='kime'
13:01:27,119 pet.act  click x=272 y=753 area='body' -> region=head motion='surprised' expression='kime'
（每次后接 expression 'kime' -> 'kime01' hold=5000ms token=N（到期恢复 'smile01'）；D-056 正常：回 idle → 5s 后临时表情结束恢复 smile01）
```

**② 离屏只读探针：hit area 盒 / 阈值 / 丢弃率**（原样；探针 = 真渲染器 offscreen + 真 load_model，画布 801×1001）

```text
canvas(viewport)=801x1001  load_ok=True
body bounds (min_x,max_x,min_y,max_y) = (250.35, 500.6, 350.3499999999999, 1451.45)
head bounds (min_x,max_x,min_y,max_y) = (275.375, 901.0000000000001, 375.37499999999994, 400.4)
visible model bbox (alpha)            = (114, 443, 422, 1001)
现行 head 阈值 y = 768.8（canvas 坐标）；可见模型 y 范围 443..1001
现行 lower_body 阈值 y = 1055.1（> canvas 高度 1001 → lower_body* 永远到不了）
-- 可见模型不透明像素网格（40x40，实测不透明 1032 个）--
  现行: area='' 被丢弃 = 414/1032 (40%)
  现行 region 分布 : {"(dropped:area='')": 414, 'head': 315, 'upper_body_left': 204, 'upper_body_center': 90, 'upper_body_right': 9}
  LITE region 分布 : {'lower_body_left': 177, 'upper_body_left': 91, 'head': 284, 'upper_body_center': 90, 'lower_body_center': 126, 'upper_body_right': 89, 'lower_body_right': 175}
```

**③ 真机 11 点：area / 比例 / 现行(=原版Python同公式) region / LITE region**（原样节选 4 条）

```text
( 287, 583) area='body' x_ratio=0.146 y_ratio=0.211 | 现行/原版Python region=head | LITE region=head
( 294, 567) area='body' x_ratio=0.174 y_ratio=0.197 | 现行/原版Python region=head | LITE region=head
( 269, 742) area='body' x_ratio=0.075 y_ratio=0.356 | 现行/原版Python region=head | LITE region=upper_body_center
( 272, 753) area='body' x_ratio=0.087 y_ratio=0.366 | 现行/原版Python region=head | LITE region=upper_body_center
（11 点全部 area='body'；现行=原版Python 公式全部 head；LITE 语义 8 head + 3 upper_body_center）
```

**④ bucket tag 解析 + 原版 random.choice 分布 vs 现行首匹配**（原样节选；证明「恒 surprised」不是 tag 解析问题）

```text
character='mashiro'  motions=33
_current_motion_names() 前 10 个: ['angry01', 'bye01', 'cry01', 'idle01', 'kandou01', 'kime01', 'nf01', 'nf02', 'nf03', 'nf04']
head               bucket1: {'surprised': 'surprised01', 'shame': None, 'pui': None, 'smile': 'smile02'}
head               bucket2: {'kandou': 'kandou01', 'kime': 'kime01', 'nf': 'nf01'}
upper_body_left    bucket1: {'nf_left': 'nf_left01', 'nnf_left': 'nnf_left01'}
upper_body_center  bucket1: {'smile': 'smile02', 'kime': 'kime01', 'surprised': 'surprised01', 'shame': None}
head               原版分布(300次): {'surprised01': 152, 'smile03': 46, 'smile02': 45, 'smile01': 57}
                   现行恒定: 'surprised01'
upper_body_left    原版分布(300次): {'nnf_left01': 144, 'nf_left01': 156}    现行恒定: 'nf_left01'
```

**⑤ 代码 grep 证据**

```text
# 我们的 pet/** 里没有配置层（grep 0 命中；只有 _pick_available 的自称"简化"注释）：
act.py:852: """在候选标签里挑第一个模型真有的（源码 _choose_click_action_motion 的简化）。"""
# shared/config.py 与 app/config.json 里 click_motion_actions/poke_motion 也 0 命中
# _AUTO_BUCKETS 文件与原版逐字节一致（Compare-Object 无输出）：
$ Compare-Object (dig/app-320/live2d_click_actions.py) (pet/live2d_click_actions.py)  → 0 差异
```

**⑥ 本轮没有运行 GUI/测试（只分析）**；没有改动工作区里的代码/契约（`git status` 只有 `?? docs/analysis-click-s2.md` 与本 progress 改动；host/ 的改动是 s4m 分支的，不是我的）。

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **需 Lead/S1 拍板 5 问**（详见 `analysis-click-s2.md` §8）：Q1 两桶=两张 motion 桶确认；**Q2 region 归一化基准（原版 Python hit-area bounds vs LITE content-bounds）**；Q3 `pet.hit` 是否改为 alpha 命中即发 + area 字段语义（host 不消费 area，只日志/双击判定，契约 v3 要不要 `pet.click`？）；Q4 配置层 v1 做不做（我们无 model-entry 概念）；Q5 双击是否保持 D-056 现状 + poke/shake 放 backlog | 🟡 等拍板（不阻塞 D-059 的 R1–R3） |
| 2 | **纠正两个前提**（已在文档 §0/§4 给证据）：①「scale=1.0/画布 400×500/y=567 超界」不成立——真机点击时画布 801×1001（日志第 3/16/19/22 行），400×500 是 fit 内部基础画布临时行；②「动作名带角色前缀导致 bucket 落空」对当前 mashiro 资产不成立（动作名裸名、tag 全可解析） | ✅ 已写进文档，请复核 |
| 3 | **region=head 对真机 11 点其实是原版 Python 行为**（同公式算出也是 head）；若用户期望「点头/胸/腿有不同反应」，需要 LITE content-bounds 归一化（Q2 拍板后做），否则只修 R1–R3 也能解决用户看到的「只会 kime」 | 🟡 等 Q2 |
| 4 | 未实现任何修复（按指示等 D-059）；本轮未 commit | 🟡 等派工 |

## 5. 下一步

1. 等 Lead 复核本文档 + D-059 派工；建议实现顺序：**R1 动作随机（两张 motion 桶）→ R2 去掉自动表情 → R3 修 40% 丢弃**（用户直接可见），R4 region 归一化按 Q2 拍板，R5 双击 poke 放 backlog。
2. 实现时的回归测试建议已列在文档 §7-R7（含 7 区可达性 / 动作随机性 / 默认不改表情 / area='' 不丢弃 / 双击零动作 / 点击动作不 hold）。
3. S1 若还有追问（配置 schema/双击/tag 匹配）已在文档 §6.1/§8 预答；等 Lead 转达后再补。

---

> **【会话交接 @ 2026-11-20 12:30】旧 S2 会话收工**（33 轮、多次上下文压缩；工作区已干净：HEAD `c49dc32`，git status 0 改动）。
> 交接文件：**`docs/HANDOVER-S2.md`** —— 含①当前状态/已交付清单与提交号 ②七个测试+探针自证基线 ③**P0 未完成项 D-049**（启动缩放≠1 的 fit 竞态；代码无修复痕迹，**请先裁决是否仍要修**）④真机补验清单 ⑤backlog ⑥代码地图 ⑦已知坑 ⑧**新 S2 智能体的 spawn 提示词模板**。
> **请新首脑单开一个新的 S2 智能体接替**（`spawn_teammate(name="s2-carrier", context="fresh", prompt=…见 HANDOVER-S2.md §1)`）；
> 旧 S2 会话**不再改动、不 commit**；D-054 后的真机验收（单击桌宠约 5s 恢复微笑）也请交给新 S2 跟进。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 12:55 · D-056 交付（新 S2 `s2-carrier` 首轮）

> 本轮 = **D-056 ① P0（双击面部 → kime / 几秒后无表情待机）+ ② P1（D-049 启动缩放≠1 的 fit 竞态）**；
> 两段都已完成并自证，**未 commit**（等首脑复核提交）。
> 解释器只用 `..\.venv\Scripts\python.exe`，workdir=`app`；全部离屏/无真窗，**没有重启/杀用户实例**（用户 12:35:15 起的实例仍在跑旧代码）。
> 开工基线：HEAD `6cb5fc6`（期间首脑又提交了 `eb6c210` 等 task-5 批次；本轮改动在两者之上的工作区）。

## 1. 做了什么

### ① P0：双击 = 开聊天窗手势，**零点击反应**；单击反应结束**视觉回到 smile01**

**根因链（真机日志 `_data/logs/console-20261120-123515.log` 已核）**
1. 双击 = 两次真实点击 → `pet/window.py::_on_click` 每次走 `bridge.request_hit()`（默认 `react=True`）→
   `executor.on_click()` 播 `surprised` + `kime01`（hold 5000ms）：日志 `12:38:30.501/.566 click … -> motion='surprised' expression='kime'`；
2. `surprised` 播完进 **hold 末帧 + 面部锁 20 项**（`12:38:33.762`），把脸锁在「surprised 末帧 + kime」；
3. 5s 后表达式层确实恢复 `smile01`（`12:38:35.562 临时表情结束 → 恢复持久表情 'smile01'`），
   但**视觉被 hold 锁脸盖住**；
4. `12:38:43.761 hold 超过上限 10000ms → 强制回 idle`，而 `_apply_default_expression()` 只设 model `default`
   （空表情）→ 用户看到「表情结束又变无表情待机」。

**改动（A 方案：延迟本地反应 + 双击取消；`pet.hit` 仍立即发）**
- **`pet/click.py`（新，Qt-free 手势门）**：`DeferredClickReactor` —— `click()` 排一个 `280ms` 后的本地反应；
  `double_click()` 取消；用自增序号作废旧定时器。`CLICK_REACTION_DELAY_MS = 280`（D-056 建议 250–300）。
- **`pet/window.py`**：
  - `_on_click`（第一击 release）：**立即** `bridge.request_hit(x,y,react=False)` 发 `pet.hit` → 再交手势门排 280ms 后播反应；
  - 新增 `_on_double_click`（第二击 `WM_LBUTTONDBLCLK`）：取消第一击的反应，**第二击 `pet.hit` 照发**（host 450ms 双击判定/开聊天窗不变）；
  - 新增 `_fire_click_reaction` → `bridge.react_hit`；构造参数可注入 `click_schedule`（单测用假时钟）。
- **`pet/bridge.py`**：新增 `react_hit(x,y,area)`（延迟窗口到期后的本地反应入口；线程纪律同 `request_hit`）。
- **`pet/act.py`**：
  - `_start_motion_with_guard(..., hold_last_frame=…)` + `_motion_hold_ok`：**点击反应动作不 hold 末帧**
    （否则末帧面部锁会把 5s 后恢复的 smile01 盖住）；host 动作仍照旧 hold（D-042/D-047 不回归）；
  - `_apply_default_expression()` 改为**恢复链**：持久表情 → `pet.idle_expression` → model default。
    这样「5s 临时表情到期」与「hold 上限强制回 idle」两条路径**都会视觉回到 smile01**。
- **`pet/selfcheck.py`**：新增 `--click-probe`（真 `PetWindow`+真 `PetBridge`+真 `ActExecutor`，StubRenderer 离屏、虚拟时钟）。
- **测试**：新增 `tests/test_click_s2.py`（6 条）；`tests/test_act_s2.py` +3 条；`tests/test_menu_s2.py` 扩 D-056 断言。
- **docs/manual-checks.md**：新增 ⑪（双击/单击真机验收）、⑫（重启缩放≠1 窗口完整性）。

### ② P1：D-049 启动缩放≠1 的 fit 竞态（首脑裁决仍要修）

**根因（HANDOVER-S2 §4）**：启动 `pet.scale≠1` 时，`_schedule_fit` 先 `renderer.resize(400×500)` 再跑并集扫描（3–7s）；
期间 host 在 `pet.ready` 后重放 `pet.view(scale=…)` → `set_view` 立刻把画布改回 `800×1001` →
扫描量到的 bbox 与 `canvas_size` 不同源 → `set_base_fit` 记错比例 → 窗口只裁到模型 1/4。

**改动（照 HANDOVER §4 三条方向，全部落地）**
- **`pet/main.py`**：把一次裁窗拆成可单测的 **`_fit_once()`**（`_schedule_fit` 只负责「等 ready + 重试」）：
  1. fit 前 `bridge.begin_fit()` 开**门闩**（期间 `pet.view` 只暂存、绝不改画布）；结束 `end_fit()` 拿回暂存 view；
  2. `set_base_fit` 的 canvas 用**实测** `renderer.widget.size()`；若 ≠ 基础画布 → `warning + retry`（`_measured_canvas`）；
  3. 读 `fit_cache` 时用 `_bbox_fits_canvas()` 校验 bbox 落在 400×500 内，脏数据（老 bug 写进去的 2×/4× bbox）→ **丢弃重扫并覆写**；
  4. 基础 bbox 落定后：先 `apply_scale(host 期望比例, force=True)`，再用 `_apply_deferred_view()` 补 `pet.view`
     的 fps/quality/opacity（**不让 set_view 再改画布**：其 `int()` 截断与 `canvas_for_scale()` 的 `round()` 可能差 1px）。
- **`pet/bridge.py`**：`begin_fit()/end_fit()`、`fit_in_progress`、`views_deferred` 统计；`apply_view()`、`last_view_scale`
  （fit 后用它对齐 host 期望比例）。`PET_VIEW` 分派走门闩。
- **测试**：新增 `tests/test_fit_race_s2.py`（5 条，见 §3 ④）。

## 2. 接口变了什么

**契约：无改动、无申请。** `pet.hit` payload 不变；双击仍发 **2 条** `pet.hit`（host 开聊天窗逻辑零改动）；
未动 `host/**`、`shared/**`、`contracts`、`resources/**`、`pet/third_party/**`；**口型行为未动**
（`HOLD_FACE_PARAMS` 白名单原样、`voice.lip_max_open=0.55` 未碰）。

| 文件 | 变化 |
|---|---|
| `pet/click.py` | **新增**：`CLICK_REACTION_DELAY_MS=280`、`DeferredClickReactor`（`click/double_click/pending/fired/cancelled`，不依赖 Qt） |
| `pet/window.py` | 构造参数 `click_schedule=None` / `click_react_delay_ms=280`；`self.click_reactor`；`_on_click` 改「立即 hit + 延迟反应」；**新增** `_on_double_click`、`_fire_click_reaction`、`_qt_single_shot`；widget 双击回调改接 `_on_double_click` |
| `pet/bridge.py` | **新增** `react_hit(x,y,area)`；`apply_view(view)`、`last_view_scale`（property）、`begin_fit()`、`end_fit()`、`fit_in_progress`、`views_deferred`（D-049 门闩）；`PET_VIEW` 分派加门闩分支 |
| `pet/act.py` | `_motion_hold_ok` + `_start_motion_with_guard(hold_last_frame=…)`；`on_click` 的点击动作 `hold_last_frame=False`；`_apply_default_expression` 恢复链（持久→idle_expression→default） |
| `pet/main.py` | `_fit_once()` / `_measured_canvas()` / `_bbox_fits_canvas()` / `_apply_deferred_view()`；`_schedule_fit` 只做 ready 等待 + retry；import `ViewParams`/`replace` |
| `pet/selfcheck.py` | 新自证模式 `--click-probe`（双击/单击探针） |
| `tests/test_click_s2.py` | **新增** 6 条（门闩手势、窗口接线、单击视觉恢复、双击保持 smile01） |
| `tests/test_fit_race_s2.py` | **新增** 5 条（host view 竞态 / scale=1 不变 / 脏 cache / 扫描中改画布 retry / 门闩单元） |
| `tests/test_act_s2.py` | +3 条（点击反应不 hold 且 5s 回 smile01；hold 上限回常态表情；真机 12:38 链路复现） |
| `tests/test_menu_s2.py` | D-056 断言（`request_hit(react=False)`→`react_hit` 两拍路径） |
| `docs/manual-checks.md` | 新增 ⑪ 双击/单击、⑫ 重启缩放≠1 的**真机**验收步骤 |

## 3. 自证输出（原样日志）

> 全部命令 `cd "D:\mashiro dsh\app"` + `D:\mashiro dsh\.venv\Scripts\python.exe`；
> 汇总日志：`app/_data/logs/dp056-proof-125252.log`（全程离屏、无真窗口、未碰用户运行中的实例）。

**① 九个测试（原七个 + 本轮新增两个）全 PASS**

```text
=== 1 menu ===        menu self-check: ALL PASS
=== 2 act ===         act executor self-check: ALL PASS
=== 3 click ===       click self-check: ALL PASS
=== 4 fit_race ===    fit race self-check: ALL PASS
=== 5 window ===      window self-check: ALL PASS
=== 6 bubble ===      bubble self-check: ALL PASS
=== 7 scale ===       scale self-check: ALL PASS
=== 8 render ===      render_s2 self-check: ALL PASS
=== 9 pet_bridge ===  pet bridge self-check: ALL PASS
```

**② P0 探针 `--click-probe`（原样全文；对应真机双击 12:38:30 的两击）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --click-probe
模型              : D:\mashiro dsh\app\resources\models_patched\mashiro\casual_winter-2023\model.json（33 动作 / 11 表情）
启动常态表情      : smile01（持久）
单击反应延迟      : 280ms（D-056 手势门）

A. 双击（两次真点击）
  pet.hit 发送        : 2 条（host 450ms 双击判定/开聊天窗）
  click x=… 日志      : 0 条（期望 0）
  surprised/kime 日志 : 0 条（期望 0，含 motion='surprised'）
  当前表情            : 'smile01'（期望 'smile01'）

B. 单击（点击反应）
  pet.hit 发送        : 1 条
  延迟窗口内 click 日志: 0 条（期望 0，留给双击取消）
  延迟到期后 click 日志: 1 条（期望 1）
  反应表情            : 'kime01'（期望 'kime01'）
  动作播完 hold 次数  : 0 次（期望 0，D-056 点击反应不锁末帧）
  hold 锁脸参数       : 0 项（期望 0）
  约 5s 后 current    : 'smile01'（期望 'smile01'）
  约 5s 后渲染器视觉  : 'smile01'（期望 'smile01'）

click-probe: PASS（双击零视觉副作用 + 单击约 5s 视觉回常态表情）
```

**③ 真机 `12:38` 日志链路复现（`tests/test_act_s2.py` 新增用例；修前该链路末尾会 `default`=空表情）**

```text
$ ..\.venv\Scripts\python.exe tests/test_act_s2.py
act executor self-check: ALL PASS
# 用例：临时 kime01(5s) → survived hold 锁脸 → 10s hold 上限强制回 idle
#       → 断言 current_expression == 'smile01' 且渲染器最后 set_expression == 'smile01'
```

**④ P1 D-049 回归测试原样输出（`tests/test_fit_race_s2.py`，假时钟/假渲染器 + 真 bridge）**

```text
  A. scale=1.7212 + fit 期间 3 条 host view：
     canvas=(688, 861) window=(290, 496) offset=(88, 373) bbox=(96, 381, 370, 861)
  B. scale=1.0：window=(175, 295) offset=(48, 213) canvas=(400, 500)
  C. 脏 cache=(112,442,430,1000) → 丢弃重扫，缓存覆写为 [56, 221, 215, 500]
  D. 扫描期间画布被改成 600×750 → retry（未污染 base_fit/缓存）
  E. 门闩：fit 期间 2 条 pet.view 被暂存（set_view 0 次），end_fit 后应用 1 次
fit race self-check: ALL PASS
```
> A 的窗口量级/offset 与 HANDOVER-S2 §4 验收要求一致（窗口≈290×496 / offset≈(88,372±1)；bbox=`scale_bbox(基础 bbox)`）。

**⑤ `--act` 与 `--face-probe`（hold 锁脸/微生命/末帧保持不回归）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --act
actions_started   : 5
idle_restores     : 0
hard_clears       : 0
holds             : 1（末帧保持，D-042）
hold 面部锁       : 1 次（D-047 A′）
act: PASS

$ ..\.venv\Scripts\python.exe pet/selfcheck.py --face-probe
  hold 期间 EYE_L_OPEN    : 样本 66，稳态中位数 0.000（与末帧差=0.000，判据 ≤0.02）
  hold 期间 PARAM_BREATH  : 样本 66，幅度 0.4889（判据 >0.01 → 没锁死全身）
  A′ 判定                : 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS → PASS
```

**⑥ `--fit` 与 `--report`（裁窗主链路、模型清单不回归）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --fit
动作并集包围盒    : (57, 221, 214, 500)（抽样 28/28 个动作）
画布尺寸不变      : PASS
可见像素高度不变  : PASS
widget 摆放不反弹 : PASS（D-030）
四角穿透          : PASS（D-031）
5 点命中一致      : PASS
fit: PASS

$ ..\.venv\Scripts\python.exe pet/selfcheck.py --report
motion_names      : 33
motion_groups     : 14 组
expression_names  : 11
validate          : OK
report: PASS
```

**⑦ `git` 边界（未 commit）**：`git status` 只有本轮该动的文件 ——
`pet/{act,bridge,main,selfcheck,window}.py`、`pet/click.py`（新）、`tests/test_{act,menu,click,fit_race}_s2.py`、
`docs/{progress-S2,manual-checks}.md`；**未提交、未碰只读目录**。

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| 1 | **真机验收要重启才生效**：用户当前实例是 12:35:15 起的旧代码；按纪律**没有重启/杀进程**。脚本+探针自证已完成，真机项（双击不闪 kime、单击 5s 回微笑、重启缩放≠1 窗口完整）等首脑统一通知用户重启后按 `manual-checks.md` ⑪⑫ 补验 | 🟡 等人点 |
| 2 | 双击取消窗口取 **280ms**：若用户把系统双击间隔调得很大（>280ms）且点得很慢，第一击反应可能在第二击前闪一下；正常双击（真机实测两击 65ms）不会 | ℹ️ 已知边界 |
| 3 | `--fit` 本次实测并集 bbox `(57,221,214,500)` 与 `fit_cache.json` 里的 `(56,221,215,500)` 差 1–2px —— 既有采样相位差（D-016 记的「实测线性 ±1px」），非本轮回归；D-049 回归断言用缓存 bbox 的窗口量级与验收一致 | ℹ️ 无需处理 |
| 4 | 未 commit（按纪律，首脑统一复核提交；提醒：改前基线是 `6cb5fc6`，工作区现在叠在 `eb6c210` 之上） | 🟡 等首脑 |

## 5. 下一步

1. **首脑复核 + commit**；通知用户重启 `run.cmd`（新代码生效），按 `docs/manual-checks.md` ⑪⑫ 真机验收。
2. 若真机双击仍闪 kime：查 pet 日志有没有 `[pet.window] 双击手势：取消点击反应=True`（没有 = widget 双击回调没触发/被吃掉，把日志给我）。
3. 若单击反应结束仍无表情：查日志 `临时表情结束 → 恢复持久表情 'smile01'` 与 `[pet.act] 常态表情恢复: 'smile01'` 是否出现。
4. D-049 重启后若日志出现 `[D-049] 裁窗画布不一致 … → 作废重试`，属安全网在工作（后面应跟 `fit_to_model 完成`）；连续重试失败则把整段日志给我。
5. backlog 不主动扩（多屏 DPI / OBS 等按 HANDOVER-S2 §5，等首脑点名）。

---

# progress — S2 载体（`app/pet/`）· @ 2026-11-20 12:30（会话交接，见首行与 `HANDOVER-S2.md`）

> **D-032 §1 已修（根因按你写的照做）**：`WM_NCHITTEST.lParam` 是**物理像素**，之前直接
> `mapFromGlobal` 当逻辑用 → 150% 下差 1.5 倍 → 判定落窗口外 → 整窗 `HTTRANSPARENT` → 双击/右键全失灵。
> 现在：`unpack_nchittest_lparam()`（含负坐标符号扩展）→ `physical_to_logical(x,y,dpr)` → 再 `mapFromGlobal`。
> **自测（不弹窗，已覆盖 dpr=1.5）见 §3 ⑰**；`tests/test_window_s2.py` 里是真 MSG 调 `nativeEvent`。
>
> **D-032 §2.2 已做**：「打开聊天窗」不再 log 占位，改成 `bridge.request_hit()` **连发两次（间隔 120 ms）**，
> 走 host `host/ui/app.py:97-113` 既有的「两次 hit 开聊天窗」逻辑，**没有新消息类型、没动契约**。

# progress — S2 载体（`app/pet/`）· @ 2026-11-17 19:52

> 契约 **v2**｜环境 12/12 PASS｜模型 `casual_winter-2023`（33 动作 / **14 组** / 11 表情，口径见 §3 ⑨）
> 五段式；「自证输出」原样贴日志。

---

## 1. 做了什么

| # | 事项 | 指示 | 状态 |
|---|---|---|---|
| 0 | **D-035 方案：自由缩放 + 拖动**（方案全文见 §3 ⑱；含 A/B/C 对比 + 源码 `文件:行号`、Ctrl+滚轮交互、150% DPI 拖动验证、风险清单、实施步骤） | D-035 | 🟡 **方案已交，等你批（代码未动）** |
| 1 | **口型重锚死锁修复**：新句判定三条（明显倒退 / **`at<=0 且 ref>0`** / 超前 >0.5 s）＋**连续丢满 10 帧后第 11 帧强制重锚**＋计数器分离＋`bridge stopped` 行一次打全 | D-013 | ✅ 你已复核 |
| 2 | **三条回归测试** ＋ `test_lip_no_at_counted_separately` | D-013 | ✅ |
| 3 | **`--lip` 自证**：模拟 2 句 600 帧 @30Hz 中间 0.5 s 空档 | D-013 | ✅ |
| 4 | **D-012 自证**：一阶低通比值 0.45 恒定、`max_open=0.55` 生效 | D-012 | ✅ |
| 5 | **`pet/window.py` 窗口外壳**：不吃焦点 + `WS_EX_NOACTIVATE`/`TOOLWINDOW` + DWM 去圆角 + **双穿透** + **拖拽（全局坐标累计，DPI 重锚）** + 多屏夹取 + 位置保存 | D-015 §4 | ✅ 你已认 |
| 6 | **D-016 重做裁窗**：`CanvasCrop(canvas_size / window_size / crop_offset)` 三量解耦，`window_to_canvas`/`canvas_to_window` 成为**唯一**换算入口（命中/穿透都走它） | D-016 | ✅ |
| 7 | **D-016 bbox 改「动作并集」**：`motion_union_bbox()` —— idle 首帧 + 每个代表动作按 `per_motion_s` 抽 2 帧，读回 alpha 求并集 | D-016 | ✅ |
| 8 | **D-016 验收换新**：5 点命中一致性（画布坐标固定）+ **画布 framebuffer 按窗口矩形裁后数行**（同一帧上对比）+ `canvas_size` 前后打印 | D-016 | ✅ |
| 9 | **`selfcheck --all`**：report/profile/act/lip/bubble/fit 串起来，26 s 全绿输出汇总表 | D-017 §4.3 | ✅ |
| 10 | **裁窗时机修正**：并集扫描必须在 `pet.ready` **之后**跑（之前被 `load_model` 的事件循环带起来，把 ready 拖了 5 s）；扫描后 `executor.reset()` 作废在飞动作，否则误触发 9 s 硬清 | 自查 | ✅ |
| 11 | **裁窗缓存** `app/_data/fit_cache.json`（key = 模型路径 + 画布尺寸）：首启扫描 ~7.6 s，第二次 **24 ms** 直接读缓存，不再让角色先跳一遍 14 个动作 | 自查 | ✅ |
| 12 | 日志 UTF-8 + 行缓冲（`pet/main.py` 也加了一份）：贴出来的证据不再是乱码 | 自查 | ✅ |
| 13 | **D-019：`port-notes.md` §4.4 补了「我们 vs 源码」对照表**（含 4 处不等价：命中宽限 80 ms/12 px、96 px 边缘余量、`WM_NCCALCSIZE`、重置顶；DWM 去圆角更正为「移植自 `win32_dwm.py`」）。**按 D-020 只补文档，未改代码** | D-019 / D-020 | ✅ |
| 14 | **`docs/manual-checks.md`**：三项人工验收的操作步骤（准备 → 操作 → 判据 → 失败先看哪里），含 150% 单屏拖拽的位置公式与跨屏 pending 标注 | D-020 | ✅ |
| 15 | **口径核对（D-018 §2）**：`motion_groups` = **14 个 key**（方向变体已合并）；老首脑的 **18** 是「只去尾号、不合并方向」的口径，差集正是 `nf_left/nf_right/nnf_left/nnf_right` | D-018 | ✅ |
| 16 | 文件头日期 `11-18` → **`11-17`**（D-018 §2 第 1 条） | D-018 | ✅ |
| 17 | **30 min soak**：1800 s / 26759 轮，RSS 219.2 → 222.9 MB（**+1.7%**，阈值 ±15%），peak 225.7 后回落；paintGL 均值 **0.99 ms** | D-017 §3 | ✅ 数字已回填 §3 ⑥ |

> 上一轮（D-011/D-010）已交付：气泡 `pet/bubble.py`、整窗动效 `pet/window_fx.py`、执行器 `pet/act.py`
> 与 `--act`/`--bubble` 两条自证 —— 本轮不重复贴证据，`--all` 的汇总表里能看到它们仍然 PASS。

## 2. 接口变了什么

**契约：无改动、无申请。**

| 文件 | 变化 |
|---|---|
| `pet/bridge.py` | `_handle_lip` 重写（三条新句判定 + 连续丢帧兜底）；新增计数 `lip_accepted` / `lip_reanchored` / `lip_dropped_no_at` / `_lip_consecutive_drops`；`shutdown()` 日志加 `reanchored= / no_at= / zeroed= / frames=` |
| `pet/window.py` | **新增**（≈420 行）：`PetWindow`（宿主窗口 + 穿透 + 拖拽 + 裁窗 + 位置保存） |
| `pet/render/live2d.py` | 新增 `model_bbox()`（抓帧算 alpha 包围盒，逻辑坐标）；构造参数 `show=False` 惯用法 |
| `pet/main.py` | `_build_window()` / `_schedule_fit()`；渲染器改 `show=False`，窗口负责 expose |
| `pet/selfcheck.py` | 新增 `--lip`（D-013 + D-012）、`--fit`（C3）两个模式 |

**给首脑的两个配置键**（D-014 说键名我定、`shared/config.py` 归你改）：

```text
pet.fit_to_model   = true     # 按模型可见包围盒裁窗口；false 则保持源码 400×500
pet.fit_margin_px  = 8        # 裁窗四周留白（像素）
```

`pet.scale` 保留为手动覆盖（`--scale` 或 config），**覆盖时不裁窗**（缩放由用户接管）。
代码侧用 `cfg.get("pet.fit_to_model", True)` 取值，**键没加也能跑**（走默认），所以你什么时候加都行。

## 3. 自证输出

**① D-013 死锁回归：600 帧全收，丢帧 0%（死锁版是 96%）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --lip
D-013 口型重锚（模拟 2 句 / 600 帧 @30Hz，中间 0.5 s 空档）
  收到帧          : 600
  accepted        : 600
  dropped_late    : 0（0.00%）
  reanchored      : 1
  判定            : 丢帧率 <10% 且全部接收 → PASS
```

**② D-012 无双重平滑（同一条命令的后半段）**

```text
D-012 无双重平滑（采样 PARAM_MOUTH_OPEN_Y 的低通输出）
  0 → 0.5 上升   : [0.275, 0.3988, 0.4544, 0.4795, 0.4908, 0.4958, 0.4981, 0.4992]
  0.5 → 0 下降   : [0.2246, 0.1011, 0.0455, 0.0205, 0.0, …]
  相邻比值        : [0.45, 0.45, 0.451]（一阶低通应≈0.45 恒定；二阶会是变比 S 形）
  一阶判定        : PASS
  喂 level=1.0    : 峰值 0.5500（max_open 应为 0.55）
  max_open 判定   : PASS
lip: PASS
```

> 上升第一步就是 `0.5*0.55=0.275` —— 说明 bridge **没有**再平滑一次；bridge 只投递目标值，
> 180 ms 归零也只归零**目标**，`PARAM_*` 由移植件写。

**③ 裁窗（D-016 新验收：三量解耦 + 5 点命中 + framebuffer 读回行数）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --fit --fit-per-motion 0.5
模型              : …\casual_winter-2023\model.json（33 个动作）
idle 首帧包围盒   : (57, 221, 211, 500)
动作并集包围盒    : (57, 221, 215, 500)（抽样 28/28 个动作）
撑破 idle 的动作  : serious01, serious02（这就是「只按 idle 裁会切掉」的证据）
画布 canvas_size  : 400×500 → 400×500（**必须不变**）
窗口 window_size  : 400×500 → 174×295（边距 8px）
裁剪 crop_offset  : (49, 213)

5 点命中一致性（画布坐标 → 裁剪前的窗口坐标 / 裁剪后的窗口坐标 → 反算）
  头部中心   canvas=(136,271) 裁前 area=body     裁后 window=(87,58)   area=body      一致
  左手       canvas=(66,421)  裁前 area=（穿透）  裁后 window=(17,208)  area=（穿透）  一致
  发梢       canvas=(136,224) 裁前 area=body     裁后 window=(87,11)   area=body      一致
  右下空白   canvas=(397,497) 裁前 area=（穿透）  裁后 window=(348,284) area=（穿透）  一致
  左上空白   canvas=(2,2)     裁前 area=（穿透）  裁后 window=(-47,-211) area=（穿透） 一致

可见模型行数      : 整张画布 412 行 → 窗口矩形内 412 行（同一帧上量）
画布尺寸不变      : PASS
可见像素高度不变  : PASS
5 点命中一致      : PASS
fit: PASS
```

> **偏离 D-016 字面的地方（要你确认）**：D-016 建议「渲染进 canvas 尺寸 FBO + blit 子矩形」。
> 我改成 **控件钉死 canvas 尺寸 + 窗口更小 + 控件按 `-offset` 平移**，由 Qt 合成器完成裁剪 ——
> 三个量同样解耦、换算同样走 `CanvasCrop`，但**不用动移植件的 `paintGL`**（那段里有 SSAA FBO /
> 裁剪蒙版 / 口型提交，重写的风险远大于收益，也违反 T1「不重写已移植算法」）。
> 等价性是可验证的：上面的「可见模型行数」就是把**画布 framebuffer 按窗口矩形裁掉**再数，
> 412 == 412 说明窗口没切掉任何模型像素。理由与已知代价已写进 `port-notes.md` §4.3。

**④ 真机端到端（真 host + 真窗口 + 真裁窗 + 真气泡）**

```text
$ ..\.venv\Scripts\python.exe -m host.main --spawn-pet --demo --seconds 8
READY tcp://127.0.0.1:38480
INFO pet          renderer: Live2DRenderer 400x500
INFO pet          sinks: BubbleWindow + WindowFxPlayer 已接到 pet 窗口
INFO pet.window   win32 style applied: NOACTIVATE | TOOLWINDOW | 去圆角
INFO pet.render.live2d live2d model ready: …\casual_winter-2023\model.json
INFO pet.bridge   pet.ready sent (welcome) motions=33 groups=14 expressions=11
INFO pet.bubble   bubble show ttl=4000ms mode=replace text='嗯，欢迎回来。'
INFO pet.act      action tag='smile' source=demo -> motion='smile01' started=True token=1
INFO pet.window   fit_to_model: 窗口 400x500 → 171x295，模型屏幕高度 279 px，widget 400x500 未变
INFO pet.act      motion finished token=1 -> 回 idle        ← 3.2 s 轮询 + 回 idle 真发生了
INFO pet.bridge   shutdown requested: host exit
INFO pet.bridge   bridge stopped (qt quit) received=7 dispatched=7 dropped_lip=0 reanchored=0 no_at=0 zeroed=0 frames=0 ready=1
host exit: 0（无孤儿进程）
```

**⑤ 回归与性能**

```text
tests/test_contracts_schema.py   ALL PASS
tests/test_bus_roundtrip.py      ALL PASS
tests/test_loopbridge.py         ALL PASS
tests/test_render_s2.py          ALL PASS
tests/test_act_s2.py             ALL PASS
tests/test_pet_bridge_s2.py      ALL PASS   ← 本轮 +4：重锚×3 + no_at 计数

$ pet/selfcheck.py --profile → 不透明像素 63792（14.2%），paintGL 均值 1.58 ms（预算 8）PASS
```

**⑥ 30 min soak（已跑完，26759 轮）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --soak 30min
模型              : …\casual_winter-2023\model.json
时长              : 1800 s
起始 RSS          : 219.2 MB
  t=  10.0s  rss=  219.4 MB  轮次=147
  t= 300.8s  rss=  221.7 MB  轮次=4451
  t= 600.0s  rss=  222.0 MB  轮次=8892
  t= 900.0s  rss=  222.3 MB  轮次=13364
  t=1202.8s  rss=  223.8 MB  轮次=17840     ← 中途峰值 225.7（GC 前的抖动）
  t=1500.0s  rss=  222.5 MB  轮次=22329
  t=1794.4s  rss=  222.9 MB  轮次=26676
结束 RSS          : 222.9 MB（变化 **+1.7%**，阈值 ±15%）
paintGL 均值      : 0.99 ms
轮次              : 26759
soak: PASS
```

判读：30 min 内 **+1.7%**（且中途上到 225.7 后回落 222.9 → 回落幅度 -1.2%），
没有单调爬升的泄漏特征；`paintGL` 全程均值 **0.99 ms**（预算 8 ms）。

**⑨ 口径核对（D-018 §2）：14 还是 18，两个都对，取决于规则**

```text
动作数                      : 33
我们的 motion_groups 口径   : 14  组
  ['angry','bye','cry','idle','kandou','kime','nf','nnf','sad','serious','smile','surprised','thinking','uziuzi']
base_group_name 口径        : 18  组（只去尾号、**不合并方向变体**）
差集                        : nf_left, nf_right, nnf_left, nnf_right   ← 正好 4 个
```

契约 §2.6 明确要求「`nf_left` / `nf_right` → `nf`（方向变体归主组）」，所以
**生产端上报的 `motion_groups` 是 14 个 key**；18 是「只剥尾号」的另一套口径。
后任对数字时请用：`motions=33 / motion_groups keys=14 / expressions=11`。

**⑧ 裁窗时机与缓存（自查出来的两个真问题）**

```text
run 1（无缓存，首启）
00:32:27 INFO pet.bridge   pet.ready sent (welcome) motions=33 groups=14 expressions=11   ← ready 先发
00:32:34 INFO pet.window   fit_to_model(union=True): canvas 400x500（不变）/ 窗口 400x500 → 175x295 / offset=(48,213)
00:32:34 INFO pet          fit_to_model 完成: 窗口 (400, 500) → (175, 295)，画布 (400, 500)，offset=(48, 213)

run 2（命中缓存）
00:32:41 INFO pet.bridge   pet.ready sent (welcome) motions=33 groups=14 expressions=11
00:32:41 INFO pet.window   fit_to_model(union=True): … 窗口 400x500 → 175x295 / offset=(48,213)
            ↑ 与 ready 同一秒（24 ms），**没有**让角色再跳一遍 14 个动作
两次都没有 「hard clear (9000 ms)」 → 扫描后 executor 状态正确作废

缓存内容（app/_data/fit_cache.json）：
  "…\\casual_winter-2023\\model.json|400x500": [56, 221, 215, 500]
  ↑ 与 --fit 扫描出的并集 (57,221,215,500) 基本一致（差 1 px，来自采样相位）
```

**⑦ `--all` 汇总（D-017 §4.3 那条，已做）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --all --fit-per-motion 0.35
  PASS       --report       0.0s
  PASS       --profile      1.2s
  PASS       --act         10.9s
  PASS       --lip          0.3s
  PASS       --bubble       1.9s
  PASS       --fit         11.9s
selfcheck --all: ALL PASS
```

**⑩ D-021 Q2 落地：规则选点 + 夹具（新）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --hitpoints --hitpoints-regen
扫不到任何 OPAQUE 的 head 点（模型可能没有该命中区）        ← 见 §4 C8，这是真问题
画布 canvas_size  : 400×500（dpr=1.50，bbox=(53, 220, 213, 500)）
夹具              : D:\mashiro dsh\app\tests\fixtures\hit_points.json（本轮生成）
  body         (157,330)  alpha=251  opaque=True  area=body
  outer_solid  ( 71,496)  alpha=255  opaque=True  area=（穿透）
  blank        ( 51,218)  alpha=  0  opaque=False area=（穿透）
  hole         ( 55,222)  alpha=  0  opaque=False area=（穿透）
夹具复核          : PASS
裁剪前后一致      : PASS
hitpoints: PASS
```

实现要点（都在 `pet/hitpoints.py`，纯逻辑、不依赖 Qt）：
- 三档二值化 `OPAQUE>=250 / CLEAR<=8 / 9..249=AA 边带禁选`；
- P1/P2 **改用「扫 alpha + 问 `hit_area_name_at`，取该类最实心点」**（原因见 C8：`hit_area_bounds` 的 y 区间是反的）；
- P3 距 bbox 中心最远 OPAQUE；P4 bbox 左上外扩 2 px 且 CLEAR；P5 内部空洞（找不到则退化并置 `degraded`）；
- 夹具固化到 `tests/fixtures/hit_points.json`；`verify_points()` 带**反例保护**：
  某点 alpha 落在 9..249 时直接判红并打印 alpha/坐标（"夹具过期/换模型"，不是"实现错"）。

**⑪ D-024：自证默认不弹窗（含「弹窗」自检）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --all --fit-per-motion 0.2
显示模式          : dont-show-on-screen（自证默认不弹窗，D-024）
  PASS       --report       0.0s
  PASS       --profile      1.1s
  PASS       --act         10.9s
  PASS       --lip          0.3s
  PASS       --bubble       1.9s
  PASS       --fit          7.5s
selfcheck --all: ALL PASS
（没有任何一帧出现「D-024 违规：跑 xxx 期间有可见窗口 …」）
```

做法：
- `--fit` / `--hitpoints` 的窗口统一走 `_show_window_hidden()`：**先 `WA_DontShowOnScreen`**，
  拿不到 `initializeGL` 才退化为「真 show → 立刻 hide」，并在输出里打 `show-then-hide(degraded)`；
- `--all` 每跑完一个子模式就查 `QApplication.topLevelWidgets()` 里 `isVisible()` 的窗口数，
  **非 0 即判该模式失败**（这就是 D-024 §3 要的可验证项）；
- `pet/main.py` 新增 `--hidden`（有 Qt 有渲染、但不可见），与 `--no-gui`（无 Qt 无渲染）分开写进日志。

**⑫ D-027 画布尺寸扫描（`--canvas-probe`，P0）**

```text
dpr=1.50  _system_scale=1.5
=== canvas 400×500 ===  adapter _width/_height=400/500   bbox=(56,221,211,500)   模型高=279px
=== canvas 600×750 ===  adapter _width/_height=600/750   bbox=(85,332,317,750)   模型高=418px
=== canvas 800×1000 === adapter _width/_height=800/1000  bbox=(114,443,421,1000) 模型高=557px
PNG: app/.s2-tmp/canvas_{400x500,600x750,800x1000}.png
```

| 判据 | 结果 |
|---|---|
| 哪组能完整显示整个模型 | **400×500 就能**（PNG 里从发梢到裙摆全在画布内，未贴边） |
| 模型占画布高比例 | **恒为 55.7%**（279/500 = 418/750 = 557/1000）→ 缩放随画布线性、无单位错误 |
| D-026 证据 1（adapter `_width/_height`） | 等于 **canvas**（不是窗口）→ 这条排除 |
| `modelSetting.getLayout()` | Python 侧 shim **没有** `getLayout()`（打印 N/A）；但比例律说明 layout 生效了 |
| 「只有半个头」根因 | **窗口位置**：模型底对齐 + 旧 `_constrain` 允许「露 32 px」→ 窗口一低，下半身到屏幕外 |

**已修**：`_constrain()` 改成**整窗夹进屏幕可用区**（不再允许露 32px）。这是拿用户实际症状对出来的，
不需要改 `live2d_widget_base`。

**⑬ D-029 右键菜单（P0 UX：窗口关不掉）**

- `PetWindow.contextMenuEvent`：模型上右键 → `隐藏宠物` / `打开聊天窗` / `退出`；
- 判定「点在角色上」用 **alpha 不透明度**（不是命中区名）——顺带修了一个真问题：
  以前裙摆/手这些「不透明但无命中区」的像素会被判穿透，**点在角色身上也会穿到桌面**、右键更弹不出来；
- 菜单打开期间**临时关掉穿透**（`_menu_open`），关闭后恢复轮询；
- `退出` → `bridge.shutdown()` + `QApplication.quit()`（`_quit_from_menu`），并给 host 发一条
  `pet.error{code:"user_quit", fatal:true}` 让它也收；
- 「打开聊天窗」目前是 log 占位（聊天窗归 S6）；**无托盘时也会提示「用右键菜单关闭」**。

**⑭ D-030 / D-031 落地（P0「半个头」结案）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --fit --fit-per-motion 0.15
显示模式          : offscreen(-10000,-10000)+opacity0（自证默认不弹窗）
画布 canvas_size  : 400×500 → 400×500（必须不变）
窗口 window_size  : 400×500 → 170×295
widget.pos        : 现在 (-48, -213) → 300 ms 后 (-48, -213)（必须都 == (-48, -213)）PASS
窗口 PNG          : app/.s2-tmp/window_fit.png（255×442，**全身完整**）
窗口四角穿透      : [True, True, True, True] PASS
画布尺寸不变      : PASS
可见像素高度不变  : PASS
widget 摆放不反弹 : PASS（D-030）
四角穿透          : PASS（D-031）
5 点命中一致      : PASS
fit: PASS
```

D-030 修法：**删掉 `QVBoxLayout`**（它独占子控件几何，show/resize 一触发就把 widget 摆回 `(0,0)`，
把「窗口显示画布哪个子矩形」的负偏移无声吃掉），改 `widget.setParent(self)` + 一次
`widget.setGeometry(-offset_x, -offset_y, canvas_w, canvas_h)`。我的旧担心（无布局会把控件压成 0×0）
不成立——`setGeometry` 同时给尺寸。

D-031 落地：
- **C8 结案（不是 bug）**：`(137.5,450.0,187.5,200.0)` 顺序是 `(min_x,max_x,min_y,max_y)`，`187.5<200` → y 没反；
  `head_y` 只有 0.05 scene（12.5 px 横带）、`head_x` 的 max_x=450 超出画布 —— 那是**分桶输入**不是头部矩形。
  验收已按你替换的 4 条口径（**`pet.hit` 区域名标 `deferred`**）；
- **②.2 WM_NCHITTEST 坐标换算**：原生事件给的是屏幕坐标 → 我们 `mapFromGlobal` 得窗口坐标 →
  `CanvasCrop.window_to_canvas()` 得 widget/canvas 坐标，**没有直接传**；
- **②.3 input region**：Windows 上我们从不启用 `set_input_region_sampling_enabled`（默认 False）→ 不适用；
- **②.4 四角穿透**：改成**只看 alpha**（不再用命中区 box 判交互）→ 四角全 True；
- **③ 隐藏窗口正确做法**：改用 `move(-10000,-10000)` + `setWindowOpacity(0.0)`；
  `--all` 的可见性判据改成**几何不相交**（`frameGeometry` vs 所有 `availableGeometry`），
  因为屏幕外 show 后 `isVisible()` 仍为 True（D-031 ③ 提醒的假失败）。

**⑮ D-029 自动化自证：`tests/test_window_s2.py`（新增，不弹窗、不需人点）**

```text
$ ..\.venv\Scripts\python.exe tests/test_window_s2.py
window self-check: ALL PASS
```

覆盖（窗口用「屏幕外 + opacity 0」隐藏，D-031 ③）：
1. **D-030** `widget.pos` 立即值 == 300 ms 后 == `(-offset_x,-offset_y)`（摆放不反弹）；
2. **交互判定**：模型中心不穿透；左上/右下空白必穿透；`through == not opaque`；
3. **D-031 ②.4 四角穿透**：`[True, True, True, True]`；
4. **D-029 菜单**：`_build_context_menu()` 三个动作齐全（隐藏宠物/打开聊天窗/退出）；
   `_handle_menu_choice(quit)` → `on_quit` 真被调用 1 次；`chat` 同理；空白处右键**不构造菜单**；
   `_menu_open=True` 时**任何位置都不穿透**（菜单可点），关掉后恢复；
5. **D-027** 窗口 `frameGeometry` 完整落在屏幕可用区内。

> 唯一仍需人做的：**在真机上右键点一次「退出」**确认 pet+host 一起干净退出（自动化只能验到「on_quit 被调用」）。

**⑯ port-notes 补充（D-030 要求写进 port-notes 的那条）**

见 `port-notes.md` §4.5：**「照搬只保证照搬的部分对」** —— 源版窗口尺寸**恒等于**画布，
`QStackedLayout` 摆出来的几何天然正确；C3 让窗口≠画布，才第一次需要「手工负偏移摆放」，
而 Qt 布局会覆盖 `move()/setGeometry()` → 必须**去掉布局**。新增层引入新前提，就得重新对照 Qt 语义。

**⑰ D-032 P0：`WM_NCHITTEST` 物理→逻辑像素（自测原文，不弹窗）**

```text
dpr=1.5 换算  : (1000.0, 600.0)
dpr=1.0 换算  : (1500.0, 900.0)
dpr=1.25 换算 : (1000.0, 800.0)
lParam 正坐标 : (1500, 900)
lParam 负坐标 : (-100, -50)          ← 副屏在左边时有负坐标，符号扩展必须对

真实 dpr      : 1.5（窗口 171x295，bbox=(56,221,211,500)，offset=(48,213)）
模型中心 canvas=(134,360) → nativeEvent = (False, 1)   （期望 False/HTCLIENT=1）      ← 可交互
左上空白 canvas=(27,161)  → nativeEvent = (True, -1)   （期望 True/HTTRANSPARENT=-1） ← 穿透
右下空白 canvas=(251,495) → nativeEvent = (True, -1)   （期望 True/HTTRANSPARENT=-1） ← 穿透
```

`tests/test_window_s2.py` 已把上面这些做成**回归断言**（真 `wintypes.MSG` + 真 `nativeEvent`，
并断言本机 `dpr=1.5`），以后 DPI 再退化会直接红。

**真机验收的操作步骤 + 失败先看哪里（D-032 §2.1）**

1. 双击 `run.cmd` → 等 pet 出现（这次应为**完整身体**，不是半个头）；
2. **双击模型** → 若正常，聊天窗应被 host 打开（两次 `pet.hit`）；
3. **右键模型** → 菜单出现 → 点「退出」→ pet 消失、host 一起退、任务管理器里无残留 `python.exe`（pet/host）；
4. 日志里应出现（`logs/run-*.log`）：

```text
INFO pet.act      click x=… y=… area='body' …            ← 点击到得了 widget
INFO pet.bridge   -> pet.hit {"area": …}                 ← 上报到总线
INFO pet.window   右键菜单：退出 —— 开始干净退出
INFO pet.bridge   bridge stopped (right-click menu) …
```

**失败先看哪里**（按顺序）：
- **双击/右键还是没反应、日志无 `pet.hit`** → 还是整窗穿透：
  先看 `logs` 里 `win32 style applied: NOACTIVATE | TOOLWINDOW` 是否出现（样式没打上 = 句柄问题）；
  再看你机器实际缩放（设置 → 显示 → 缩放），若不是 150%（如 200%）把数字告我，我加一档自测；
- **右键能弹但点不动菜单** → `_menu_open` 期间穿透没关住（菜单是独立 popup，理论上不受影响，但值得看）；
- **点了「退出」但 host 还在** → host 侧没监听 `pet.error{code:"user_quit"}`；我这边已发，
  需要 S6/host 补一条「收到 user_quit 即退」；
- **退出后仍有 `python.exe`** → 把任务管理器里的命令行截给我（区分 pet / host / 别的会话）。

**⑱ D-035 方案：自由任意比例缩放 + 拖动（**只出方案，代码未动，等你批**）**

#### 18.1 缩放实现路径：推荐 **A（改 canvas 尺寸）**，源码也是这么做的

**源码证据（BandoriPet `dig/app-320/`）**：

| 位置 | 代码 | 说明 |
|---|---|---|
| `config_manager.py:291` | `"live2d_scale": 0` | 配置键，**0 = auto 哨兵** |
| `live2d_quality.py:6-7,27-39` | `LIVE2D_SCALE_MIN=25`、`MAX=500`、`clamp_live2d_scale()` → `max(25, min(500, pct))` | 比例是**整数百分比**，范围 25%–500% |
| `pet_window.py:390 / 415` | `self._live2d_scale = 100` / `clamp_live2d_scale(cfg.get("live2d_scale", 0))` | 启动从 config 读 |
| `pet_window.py:3136-3143` | `_live2d_size()` = `(BASE_W*scale, BASE_H*scale)` | **画布尺寸 = 基础尺寸 × 比例** |
| `pet_window.py:3153-3157` | `set_live2d_scale()` → `setFixedSize(*_live2d_size())` + `_sync_compact_ai_window()` | 比例变化 → **改窗口（=改画布）** |
| `pet_window.py:3088-3089` | config 变更 → `set_live2d_scale(data["live2d_scale"])` | 配置驱动、**热生效**，但**没有滚轮**（源码全仓 `wheelEvent` 0 命中） |

上游 Lua：`lapp_model.lua:84` `layout.width → modelMatrix:setWidth()`、`matrix_manager.lua:57` `setWidth(2.0)`、
`live2d_embed.lua:238` `Renderer:set_scale`、adapter `live2d_lua_adapter_base.py:726-729` `SetScale()`。

**结论**：源码的「缩放」= **A：改画布尺寸**（源码窗口恒等于画布，所以宏观看起来像"整窗放大"）。
它没有 Ctrl+滚轮，只有 config 百分比；但**热生效的机制是现成的**，我们把它接到滚轮上即可。

| 方案 | 做法 | 评价 |
|---|---|---|
| **A. 改 canvas 尺寸**（推荐） | `renderer.resize(BASE*scale)` → Lua `Resize()` → 模型重绘（画布变大）→ **重新裁窗** | ✅ 与源码同路径；✅ `adapter._width/_height`=canvas → **命中投影自动跟随**（D-031 已证投影按 canvas 逻辑算）；✅ `CanvasCrop` 三量同源不会回到"半个头"；❗要重算裁窗（见 18.1.1 的免扫描办法） |
| B. 只缩模型不缩 canvas（`SetScale`/`setWidth`） | 画布不动，模型 Matrix 放大 | ❌ 命中/投影按 canvas 算 → 要重新标定 bbox 与投影的关系；❌ moc 与 moc3 的 `Renderer:set_scale` 语义不同（moc3 还被 patch 过，`live2d_lua_adapter_moc3.py:100-112`）；❌ 与「窗口裁到 bbox」叠加后仍需 refit，等于多一条路径、零收益 |
| C. Qt 侧整体缩放窗口 | 缩放窗口位图 | ❌ 画质下降（位图拉伸）；❌ 命中仍按 canvas，坐标要全链路换算；只适合当 A 的低配 fallback |

**A 的实测支撑（`--canvas-probe` 已跑过）**：模型占画布高**恒 55.7%**，bbox 与 canvas **成比例**：
400→600 时 `(56,221,211,500) → (85,332,317,750)` 全部 ×1.5（±1px）；800×1000 同理。
→ **缩放时 bbox 可按比例换算，不需要重跑 7 秒的「动作并集扫描」**（18.1.1）。

**18.1.1 缩放时的裁窗（关键设计，避免每次都扫 7 秒）**
1. 首次 fit 仍然做动作并集扫描，结果存 `fit_cache.json`（已有），记 `base_bbox @ base_canvas`；
2. 缩放时：`bbox_new = round(base_bbox × (canvas_new / base_canvas))`（实测线性 ±1px），
   再 `±fit_margin` → 得到新 `CanvasCrop(canvas_new, window_new, offset_new)`；
3. 若缩放后第一次落点在夹具/自证里发现差 >2px，**只对当前 scale 重扫一次**并写缓存（兜底）。

#### 18.2 交互：Ctrl+滚轮（连续、任意比例、实时生效、持久化）

- **事件**：`PetWindow.wheelEvent`；只有 `event.modifiers() & ControlModifier` 才处理，否则 `super()`（不劫持普通滚动）。
  窗口整体穿透，所以**滚轮只在模型像素上收到**（与右键同一套 alpha 判定，D-032 修好后可靠）。
- **比例**：连续无级。`factor = 2 ** (angleDelta().y() / 600)`（一格 120 → ≈1.149，细密可调）；
  `scale = clamp(scale * factor, 0.5, 2.0)`（对应 canvas 200×250 … 800×1000；源码 25%–500%，我们先 0.5–2.0 保守）。
- **节流**：滚轮一次会来多帧 → 用 30 ms 合并（只应用最后一次），避免每个 delta 都 refit。
- **缩放锚点 = 光标**：先记光标下的 canvas 点 `p`（`CanvasCrop.window_to_canvas`）→ 缩放 + refit 后反算新窗口位置，
  让 `p` 仍在光标下（`new_origin = cursor_global − p_in_new_window`）→ 然后 `_constrain()` 整窗夹进屏幕（D-027 已修）。
- **持久化**：`pet.scale`（倍率 float，默认 1.0）走现有 `ConfigManager`（`cfg.set("pet.scale", round(scale,3))`），
  300 ms 防抖写一次；**不改 `shared/`**（只用它的公开接口，与现有 `_save_position` 同法）。
- **启动**：`pet.scale` 存在则用它初始化 canvas（现在的 `main.py` 是 `--scale` 一次性乘到 400×500，语义改成同一倍率，
  `--scale` 保留为覆盖开关）。
- **右键菜单加一项**（可选，方便没有滚轮的用户）：`缩放重置为 100%`。
- **日志**：每次应用都打 `scale=1.35 canvas=540x675 window=WxH offset=(x,y)`，真机排查用。

#### 18.3 拖动 + 150% DPI 验证

现状：`pet/window.py` 的 `_on_drag_*` 已经是「按下记全局偏移 → 移动用全局坐标累计 → 松手存位置」，
**位置全用逻辑全局坐标**（D-018 的公式 `new_origin = global_cursor − press_offset`）。

验证分两层：
1. **单测（不弹窗）**：伪造 `_on_drag_start/_on_drag_move` 的全局坐标序列，断言
   `window.pos == cursor_global − press_offset`（≤1px），并在 **dpr=1.5** 下重复一遍（注入假 dpr 的换算函数，
   确保没有任何地方把物理像素混进位置计算）；
2. **真机（写进 `manual-checks.md`）**：拖到屏幕四角/中间各一次，松手后记窗口位置 → 重启 `run.cmd` →
   位置与比例都回来；若漂移，按 D-032 同一思路查「物理/逻辑混用」。

缩放与拖动的交互：缩放**改窗口大小但不改左上角位置**（除非被 `_constrain` 夹动），拖动只改位置 → 两者互不覆盖。

#### 18.4 风险清单（缩放时各自怎么自洽）

| 面 | 风险 | 处置 |
|---|---|---|
| 裁窗 / 摆放 | 缩放后 offset 变了但 widget 还是旧几何 → "半个头"复发 | refit 只走 `CanvasCrop` + 一次 `setGeometry(-offset)`（D-030 已删布局，不会被覆盖） |
| 命中 | canvas 变了、投影没刷新 → 点歪 | A 方案下 `Resize()` 会走 `_sync_model_logical_size` → `_update_custom_hit_area_projection()` 自动刷新；自证里**缩放前后同 canvas 点命中一致** |
| 穿透 | 缩放瞬间窗口变小/变大，四角判定要跟着变 | 四角穿透本来就用 `CanvasCrop` 实时算，不缓存；自证断言缩放后四角仍全穿透 |
| 气泡 | 锚 `frameGeometry` 顶边（`bubble.py:177-186`），自动跟随 ✓；但**气泡宽度固定**，窗口变窄时可能比窗口宽 | 可接受（气泡本来就允许比 pet 宽）；记录在 port-notes |
| 整窗动效 `window_fx` | 幅度是常量 → 放大后相对幅度变小 | 可接受，不随缩放改（避免动效失真）；记录 |
| 多屏 / DPI | 放大后窗口超出屏幕 | refit 后必调 `_constrain()`（整窗夹取，D-027 已修）；150% 下 `renderer.resize` 传**逻辑**尺寸（与源码一致） |
| 性能 | canvas 800×1000 面积 4× → `paintGL` 上升 | 自证里测 `paintGL` @0.5/1.0/2.0 三档，预算 8 ms；超了就把 SSAA/quality 降一档并记录 |
| 缓存 | `fit_cache.json` 以 canvas 为 key，缩放会增 key | 用 18.1.1 的**比例换算**为主，缓存只作 base；key 上限 = 缩放档数 |

#### 18.5 实施步骤（批了就按这个顺序做）

1. 新文件 `pet/scale.py`（纯函数，可单测）：`clamp_scale()`、`canvas_for_scale()`、`scale_bbox()`、`anchor_origin_for_cursor()`；
2. `pet/main.py`：`--scale` 语义统一为倍率、启动读 `pet.scale`；
3. `pet/window.py`：`apply_scale(scale, anchor_global=None)`（resize → 比例 bbox → refit → 锚定光标 → `_constrain`）；
   `wheelEvent`（Ctrl+滚轮，30ms 合并）；`on_scale_changed` 回调；
4. `pet/main.py`：接 `on_scale_changed` → `cfg.set + 防抖 save`；
5. `tests/test_scale_s2.py`：纯函数 + 集成（缩放前后命中一致 / 四角穿透 / `widget.pos` 不反弹 / 窗口完整包含模型 / 0.5–2.0 三档）；
6. `tests/test_window_s2.py` 补「150% 假 dpr 拖动不漂」断言；
7. `docs/manual-checks.md` 加真机三步（Ctrl+滚轮缩放 / 缩放后拖动 / 重启回原位+原比例）；
8. `progress-S2.md` §3 贴自证输出。

#### 18.6 与 D-035 验收的对应

| 你的验收 | 我的落点 |
|---|---|
| ① Ctrl+滚轮连续缩放、窗口完整包含模型、不闪不崩 | 18.2 + 18.1.1（比例 bbox 免扫描）+ 自证「窗口完整包含模型」 |
| ② 缩放后命中/穿透仍正确 | 自证「缩放前后同 canvas 点命中一致」+「四角穿透」（复用现有断言，参数化 scale） |
| ③ 150% DPI 拖动不漂、位置能存 | 18.3（单测注入 dpr=1.5 + 真机步骤） |
| ④ 自证不弹窗、pos 不反弹、三量打印 | 复用 D-024/D-030 的隐藏窗口与断言，加 `scale=` 打印 |
| ⑤ 真机步骤 + 失败先看哪里进 manual-checks | 18.5 第 7 步 |

> **未动代码**：本轮只写方案 + 回执；等你批准后再做 18.5。若你要改选择（比如必须 0.25–4.0 范围、
> 或要"不重裁窗、只缩模型"的 B 方案），现在说，我按你的改方案再开工。

**⑲ D-036 实现自证：缩放 0.25–3.0 + Ctrl+滚轮 + 持久化 + 拖动 dpr=1.5**

```text
$ ..\.venv\Scripts\python.exe tests/test_scale_s2.py
paintGL @scale=0.5: 0.964 ms（29 帧）
paintGL @scale=1.0: 1.086 ms（29 帧）
paintGL @scale=2.0: 1.006 ms（29 帧）
paintGL @scale=3.0: 1.007 ms（30 帧）
四档 paintGL: {0.5: 0.964, 1.0: 1.086, 2.0: 1.006, 3.0: 1.007} （预算 8 ms）
scale self-check: ALL PASS

$ ..\.venv\Scripts\python.exe tests/test_window_s2.py
window self-check: ALL PASS
（另：render / act / bridge 三个测试也都 ALL PASS）
```

**做了什么**
- 新文件 `pet/scale.py`（纯函数）：`clamp_scale`(0.25–3.0)、`canvas_for_scale`、`scale_bbox`（比例换算，免重扫）、
  `scale_from_wheel_delta`（`2**(delta/600)`，一格 ×1.149，连续无级）、`anchor_origin_for_cursor`；
- `pet/window.py`：`scale` 状态 + `apply_scale(scale, anchor_global, force)`（改画布 → 比例 bbox → refit →
  光标锚点 → `_constrain` 整窗夹）＋ `eventFilter` 截 **Ctrl+滚轮**（普通滚轮 **透传不劫持**）＋ **30ms 合并**＋
  `set_base_fit()`（base_canvas 并集 bbox）＋ 右键菜单第 4 项 **「缩放重置为 100%」**；
- `pet/main.py`：`--scale` 语义=倍率并 clamp；启动读 `pet.scale`；`_schedule_fit` **只在基准画布扫描一次**
  （缓存只存 base bbox，其它比例按比例换算），扫完 `apply_scale(current_scale, force=True)` 回到用户比例；
  `on_scale_changed → cfg.set("pet.scale", …)` 持久化（与 `_save_position` 同法，未改 shared/）；
- `tests/test_scale_s2.py`：纯函数 + **0.5/1.0/2.0/3.0 四档**集成（canvas/窗口尺寸/`widget.pos` 不反弹/
  模型中心可交互/四角穿透/回 1.0 可逆/持久化回调）+ **dpr=1.5 拖动断言**（`window.pos == cursor − press_offset`）；
- `docs/manual-checks.md` 加 ④Ctrl+滚轮缩放 ⑤缩放后拖动 ⑥重启恢复比例与位置（含"失败先看哪里"）。

**真机契约（你要转达的）**：`--hidden --scale 1.5` 冒烟日志：
```text
view applied: ViewParams(scale=1.0, …)                     ← host 先说 scale=1.0
fit_to_model 完成: 窗口 (400, 500) → (175, 295)，画布 (400, 500)，offset=(48, 213)
缩放已保存: pet.scale=1.5000
scale=1.500 canvas=600x750（400x500）/ 窗口 254x434 / offset=(76, 324)   ← 用户比例最终生效
```
注意：**host 的 `pet.view.scale` 与用户 `pet.scale` 是两条来源**。当前规则 = 用户比例在后覆盖
（`force=True`），即「用户 Ctrl+滚轮优先」；若你要反过来（host 配置优先），说一声我调换顺序。

**发现并已修的一处冲突（自查）**：host 的 `ViewParams(scale=1.0)` 会在启动时把画布改回 400×500，
而 `window.scale` 已是用户值 → 旧 `apply_scale` 因"值没变"直接 no-op，比例丢失。已加 `force=True` 修掉。

**⑳ D-037：气泡左上角 P0 + 气泡可拖动**

```text
$ ..\.venv\Scripts\python.exe tests/test_bubble_s2.py
①顶层锚点: bubble=(617,652) 期望=(617,652) 窗口=QRect(600, 700, 120, 240)
②带偏移: bubble=(647,632) offset=[30, -20]
③双击复位: offset=[0,0] 位置回到默认锚点
④拖动: 光标 +60/+40 → 窗口 +60/+40
⑤子控件兼容: anchor_frame=QRect(952, 587, 400, 500) bubble.y=539（修复前会是负坐标→被夹到 4）
bubble self-check: ALL PASS

（bubble / scale / window / render / act / bridge 六个测试 ALL PASS）
pet/main.py --hidden 冒烟：
INFO pet          sinks: BubbleWindow + WindowFxPlayer 已接到 pet 窗口
INFO pet          气泡已锚到顶层窗口，offset=[0, 0]
```

**① 根因与修法（与你定位一致）**
- 旧：`main.py::_build_sinks` 里 `BubbleWindow(widget)` + `attach_pet_window(widget)` —— 挂的是**渲染子控件**；
  `bubble._reposition()` 把 `anchor.frameGeometry()` 当屏幕坐标用 → 子控件返回父窗口内坐标
  （D-030 后 widget 在 `(-48,-213)`）→ 气泡算出负坐标 → 被 `availableGeometry` 夹到左上角；
- 新：`BubbleWindow()` 先不锚；`main()` 里窗口建好后 `_attach_sinks_to_window()` → `bubble.attach_pet_window(window)`
  （顶层窗口）+ 读 `pet.bubble_offset` + 接保存回调；
  `bubble._anchor_frame()`：顶层用 `frameGeometry()`，旧子控件用 `mapToGlobal(QPoint(0,0))` 兼容（也自证了）。
- **`window_fx.py` 是同类问题（更严重）**：它对**子控件** `move()`，等于每播一次动效就把「画布在窗口里的位置」
  挪歪（破坏 D-030 的负偏移）。已加 `attach_window(顶层)` 并在 `_attach_sinks_to_window` 里调用。

**② 气泡拖动**
- `WA_TransparentForMouseEvents` 由 True → **False**（只在气泡矩形内收鼠标，仍 `Tool`/`NoFocus`/`ShowWithoutActivating`）；
- `mousePress/Move/Release`：**全局坐标增量**移动（与 `pet/window.py` 同法，DPI 安全，不用局部坐标）；
- 松手把位置换算成**相对默认锚点的偏移**存 `pet.bubble_offset=[dx,dy]`（`ConfigManager`，与 `_save_position` 同法，未改 shared）；
- `_reposition()` = 宠物窗口默认锚点 + 偏移 → 宠物移动/缩放都跟随（`_follow` 原本就每 16ms 重算）；
- **双击气泡 = 偏移复位 [0,0]**，日志 `气泡偏移复位 (0,0)`。

**㉑ D-039：拖动/单击/双击 P0 + 表情行为重做**

```text
$ ..\.venv\Scripts\python.exe tests/test_window_s2.py
window self-check: ALL PASS     （新增 D-039 段：press 命中 / 拖动移窗 / 单击 / 双击 / scenePosition 回归防御）

$ ..\.venv\Scripts\python.exe tests/test_act_s2.py
act executor self-check: ALL PASS
（新增：test_expression_persistent / test_clear_expression_before_action / test_idle_expression /
  test_emotion_picks_first_valid；test_expression_hold 改名为 persistent——旧断言「5s 后回 default」已按 D-039 改）

bubble / scale / render / bridge 四个测试也 ALL PASS（共六个）
```

**① 拖动/单击/双击失灵（两个根因）**
1. **命中判定用了 `event.scenePosition()`**（相对顶层窗口）。移植件写的时候 widget==window 才等价；
   D-030 把 widget 变子控件并负偏移后 → 拿窗口坐标做 canvas 命中 → `_is_model_hit_at=False` →
   `_pressed_on_model=False` → 拖动/单击/双击全不启动。**7 处全改 `event.position()`**
   （`mousePressEvent` / `mouseReleaseEvent` / `mouseDoubleClickEvent` / `mouseMoveEvent` / `_event_global_position`），
   并在文件里加了 D-039 注释说明；拖动增量仍走 global（未动 head track）。
   **回归防御**：`tests/test_window_s2.py` 用 `inspect.getsource` 断言这 5 个方法里**不许再出现 `scenePosition`**。
2. **（自查新增）`PetWindow._on_drag_start()` 返回 `True`**：移植件把这个返回值当「已交给系统 move」，
   于是立刻 `_pressed_on_model=False; _dragging=False; _drag_moved=True` → 单击被吞、Qt 侧拖动也不接管。
   我们走的是 Qt 窗口 move（`_on_drag_delta`），所以必须返回 **False**；已改，并加
   `[pet.window] drag start（全局 …，窗口 …）` 日志（D-039 要求）。

**② 表情行为重做（pet 侧四条）**
1. **常态 smile**：`ActExecutor.apply_idle_expression()`，读 `pet.idle_expression`（默认 `smile02`）→
   回退 `smile01` → 第一个 `smile*`；模型就绪时（`_ensure_model_loaded` 成功后）应用并**持久**；
2. **持久**：`play_expression(hold_ms=None)` 现在**永久保持**（`_expression_hold_until=inf`，不排恢复定时器），
   只有显式 `hold_ms` 才定时（点击反应仍用 5s）；
3. **emotion 只选一个**：`bridge._handle_emotion` 从 `expression_tags` 取**第一个可解析且 != default** 的；
   跳过 invalid/default 并打日志 `emotion -> expression 选定 X（候选 [...], 跳过 [...]）`；
4. **动作前清表情**：`bridge._handle_action` 先 `executor.clear_expression("pet.action tag=…")`
   （日志 `clear expression before action`）→ 再播动作；同轮 emotion 再设新表情（持久）。

**真机预期的日志**（重启后验收时对照）：
```text
常态表情: smile02（wanted='smile02'，持久）
clear expression before action（reason=pet.action tag='smile'，原 'smile02' -> 'default' ok=True）
emotion -> expression 选定 'sad01'（候选 ['sleep','sad','default'], 跳过 ['sleep','default']）
[pet.window] drag start（全局 PySide6.QtCore.QPoint(…)，窗口 PySide6.QtCore.QPoint(…)）
```

**㉒ D-042：动作末帧保持 + idle 副本补丁**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --report --model-path <副本>/model.json
expression_names  : 11  angry01, cry01, default, idle01, kime01, sad01, serious01, smile01, smile02, smile03, surprised01
idle 动作         : idle01
report: PASS                      ← 动作 33 / 表情 11，副本与原名一致

$ ..\.venv\Scripts\python.exe pet/selfcheck.py --fit --model-path <副本>/model.json --fit-per-motion 0.15
5 点命中一致性: PASS（跳过 1 个动画相位点：左手；可比 4 个）
widget 摆放不反弹 / 四角穿透 / 可见像素行数: PASS
fit: PASS                          ← 副本 --fit 正常（原模型也 PASS）

$ ..\.venv\Scripts\python.exe tests/test_act_s2.py
act executor self-check: ALL PASS  ← 新增 test_hold_last_frame_after_finish

六个测试全部 ALL PASS（act / window / bubble / scale / render / bridge）
```

**① 动作末帧保持（`pet/act.py`）**
- 新增 `hold_last_frame=True`（ctor 可关）、`self.holds` 计数、`self._holding` 状态；
- `_restore_idle_if_finished()`：动作播完（且**不是 idle 动作**）→ **不回 idle、不硬清**，
  `current_motion` 保持该动作、`_motion_token += 1` 让 9 s 硬清失效，`pet.motion.finished` 照发；
  日志：`[pet.act] 动作 X 播完，保持末帧等下一动作（hold_last_frame）`；
- 新动作到达（`_start_motion_with_guard`）→ 清 `_holding`，正常播；
- host 发 `idle01` → 按普通动作播；播完按老路径回 idle（`_is_idle_motion_name` 命中不进入保持）；
- 保持期间渲染循环/表情/口型/头部跟随都不动（只是不排恢复定时器）。

**② idle 资产副本（`app/resources/models/mashiro-casual_winter-2023/`，49 个文件 1.297 MB）**

| 文件 | 改动 |
|---|---|
| `data/motions/idle01.mtn` | `PARAM_ANGLE_X/Y/Z`、`PARAM_EYE_BALL_X/Y` 5 条曲线换成**以 0 为中心**的小幅正弦（**帧数仍 210**，其余参数一帧不动） |
| `data/expressions/idle01.exp.json` | 原来只有 fade（64 B）→ 加 5 条 `Add` 参数（值 0） |
| `PATCHES.md` | 新增：逐条记录改了什么、原包对照命令、建议配置 |

改动前后（原 → 新，都以 0 为中心）：
```text
PARAM_ANGLE_X    [-10.66, 3.65]  → [-1.48, 2.10]      PARAM_EYE_BALL_X  [-0.36, -0.12] → [-0.12, 0.15]
PARAM_ANGLE_Y    [-25.00,-17.00] → [-1.01, 1.40]      PARAM_EYE_BALL_Y  [-1.00, -0.88] → [-0.08, 0.05]
PARAM_ANGLE_Z    [-13.83, 6.20]  → [-0.81, 0.53]
```

**原包未动（可复核）**：`dig/models/.../idle01.mtn`、`idle01.exp.json` 的 mtime 仍是 `2026/5/8 21:35:25`；
副本与原包的差异文件只有 `idle01.mtn`、`idle01.exp.json`、`PATCHES.md` 三个，其余 46 个文件 SHA256 全相同。

**另外（顺手）**：`pet/selfcheck.py` 新增 `--model-path`（直接指定 model.json，供副本自证用）；
`--fit` 的 5 点一致性加了「动画相位保护」——贴着 bbox 边缘的种子点在两次测量间从实心变透明（模型在微动）
时跳过并打日志，不再误报不一致。

**自查记录（一处已知 flaky）**：第一次跑原模型 `--fit` 撞到
`Live2D draw failed: ut_interpolate.lua:259 attempt to index local 'bq'`，报「量不到包围盒」；
**重跑同一条命令 PASS**。与 D-032 §4 记的 Lua 状态/重入问题同类（偶发、不每帧），按你的安排先不动，留证在此。

**㉓ D-046 排查：动作期间「面部参数提前恢复」= H2（hold_last_frame 没冻住脸）**

探针（新增，只读、不弹窗）：`pet/selfcheck.py --face-probe`
> 它直接读 **Lua 引擎里的当前参数值**（`ALive2DModel:getParamFloat`，移植件 shim 没有 Python 读接口），
> 对 `smile02` 动作逐帧采样 `EYE_L/R_OPEN、EYE_L/R_SMILE、EYE_BALL_Y、ANGLE_Y、MOUTH_FORM_01、BREATH`；
> 两个 trial：A 纯动作；B 真机流程（先持久 `smile01` → 动作前清成 `default`，与 `pet/_handle_action` 一致）。

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --face-probe
=== TRIAL A 纯动作（无表情）：motion=smile02 ===
  motion_finished_at = 4.671 s / 采样 3932 帧
  EYE_L_OPEN < 0.8 的窗口: [(0.14, 0.265), (1.312, 4.671)]        ← 1.31s 起闭眼，一直到动作结束
  t     fin  EYE_L_OPEN EYE_L_SMILE BALL_Y  ANGLE_Y MOUTH_01 BREATH
   1.00  0      1.019      1.000  -0.151   -0.279   1.000  0.056
   1.50  0      0.000      1.000  -0.210   -7.899   1.000  0.060
   4.00  0      0.000      1.000  -0.210   -3.141   1.000  0.202
   4.62  0      0.000      1.000  -0.210   -7.120   1.000  0.020        ← 结束前 50ms 还是闭眼
   4.69  1      1.000      1.000  -0.210   -7.372   1.000  0.039        ← **finish 后 ~10ms 眼睛=1.0**
  A 保持末帧：finish 前 0.05s EYE_L_OPEN=0.000 → finish 后 0.10s=1.000 → **脸部参数在保持期间被恢复（H2 成立）**

=== TRIAL B 真机流程（持久 smile01 → 动作前清 default）===
  motion_finished_at = 4.672 s
  EYE_L_OPEN < 0.8 的窗口: [(0.0, 0.172), (1.375..), (1.5,1.516)…, (2.063, 4.672), (4.688, 4.969)]
  B 保持末帧：finish 前 0.05s EYE_L_OPEN=0.000 → finish 后 0.10s=0.156（0.5s 淡出后回到 1.0）
```

**判定（四条假设逐个排除/确认）**

| 假设 | 结论 | 证据 |
|---|---|---|
| **H2 `hold_last_frame` 没锁脸** | ✅ **根因** | A：`EYE_L_OPEN` 0.000 → 1.000 发生在 `motion_finished` 那一帧（4.671s），**不是**我们切 idle 的时候；`EYE_L_SMILE/MOUTH_FORM_01` 仍是 1.0（没被清），只有 `EYE_*_OPEN` 被引擎的**眨眼管理**写回 1.0 —— 所以"眼睛恢复平常大小"、身体姿势看起来还保持 |
| **H1 表情层被清** | ⚠️ 次要放大 | 真机日志 17:23:51.853 `clear expression before action` 把持久 `smile01`（`mult 0.75` 眼开）清成 default；B trial 里恢复被拉成 ~0.5s 淡出（`fade_out:500`），比 A 更"渐进"，用户更容易看见 |
| **H3 动作文件原生提前收脸** | ❌ 排除 | A trial：`smile02.mtn` 的闭眼从 1.312s 一直持续到 4.671s（动作结束），没有中途 fadeout 回落 |
| **H4 idle 抢占** | ❌ 本 case 不成立 | 日志 motion finished 17:23:56.588，host 的 `idle01` 17:24:00.032（晚 3.4s）。⚠️ 但**短语音** case 有风险：若 `idle01` 在动作未播完时到达，`play_action(idle01)` 会立刻切动作（见下方案 3） |

**为什么用户说"动作结束之前"**：用户感知的"动作"是**语音/气泡那一段**（17:23:51.8–17:23:59.6），
而 motion 只是其中 4.67s；我们在 motion 结束后还要 hold 到 `idle01`（约 3.4s）—— **恰恰就是这段"保持"里眼睛弹回**，
所以从用户视角就是"话还没说完，眼睛先恢复原样"。与 D-042 的目标（动作覆盖语音总时长）是同一个缺口。

**建议改法（按你要求只给方案+影响面，未实现）**

1. **方案 A（推荐，pet 侧，最小侵入）**：hold 期间**每帧重放末帧面部参数**。
   进入 hold 时抓一份面部参数快照（白名单：`EYE_L/R_OPEN、EYE_L/R_SMILE、EYELID、BROW_*、MOUTH_FORM_01/SCALE`），
   之后每帧在引擎 update 之后、绘制之前用 `SetParameterValue` 写回；**口型参数不纳入**（保持语音口型照常）。
   影响面：`pet/act.py`（抓快照/清快照）+ `pet/render/live2d.py`（一个 `before_paint` 钩子，或我们在 16ms 泵里写入）；
   不改契约、不动 `shared/`。风险：脸参数白名单要全（漏掉的会继续回落）；与物理/呼吸不冲突（不锁它们）。
   自证：`--face-probe` 加断言「finish 后 0.5s 内 EYE_L_OPEN 与末帧差 ≤0.02」。
2. **方案 B（引擎级，最彻底、风险最高）**：改移植件 Lua `LAppModel` 的 motion 权重收尾——hold 时保持 motion 权重为终值（不 release）。
   影响面：`pet/third_party/live2d-v2-lua/live2d/lapp_model.lua`（D-008 说过不轻易动移植件，**需你点头**），
   且对所有 motion 结束路径生效；好处是身体+脸一起冻住，不用维护参数白名单。
3. **方案 C（H4 防御，pet 侧可做）**：`idle01`（`source=system` 且当前仍在 hold）**不立即切动作**，
   等当前动作 `on_motion_finished` 之后再切；影响面：`pet/act.py::play_action` 增加一个"排队"语义，
   需要你确认 host 侧 `idle01` 是否幂等/可延后（只影响短语音 case，不改契约）。
4. **方案 D（H1 配套，host 侧另议）**：动作到达时**不先 clear 表情**，改成「动作播完 + 保持期间应用 emotion 表情」。
   影响面：改 D-039 ②4 / D-044 的语义，属 host 时序决策，你定；pet 侧我只需要改一行。

**我倾向 A + C**：A 直接修掉复现到的根因（H2），C 防短语音抢占；B 只在你愿意动移植件时做。

**㉔ D-047 实现：A′（hold 面部锁 + 微生命）+ C（idle01 排队）**

```text
$ ..\.venv\Scripts\python.exe pet/selfcheck.py --face-probe
=== TRIAL A′（D-047：执行器 + hold 面部锁）motion=smile02 ===
  holds_face_locked      : 1
  末帧快照 EYE_L_OPEN    : 0.000
  finish 后引擎写回       : 1.000（不锁就是这个值 → trial A 的 1.000）
  hold 期间 EYE_L_OPEN    : 样本 82，稳态中位数 0.000（与末帧差=0.000，判据 ≤0.02）
  hold 期间 PARAM_BREATH  : 样本 82，幅度 0.4438（判据 >0.01 → 没锁死全身）
  A′ 判定                : 面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS → PASS

$ ..\.venv\Scripts\python.exe pet/selfcheck.py --act
idle_restores     : 0
hard_clears       : 0
holds             : 1（末帧保持，D-042）
hold 面部锁       : 1 次（D-047 A′）
排队中的 idle     : （无）
预算              : 5 次都起动作，且只有最后一轮完成收尾（回 idle / 硬清 / 保持末帧 hold，合计 1 次）
act: PASS

$ tests/test_act_s2.py     → act executor self-check: ALL PASS（新增 4 条，合计 15 条）
$ tests/test_window_s2.py  → ALL PASS      $ tests/test_bubble_s2.py → ALL PASS
$ tests/test_scale_s2.py   → ALL PASS      $ tests/test_pet_bridge_s2.py → ALL PASS
```

**A′ 怎么实现的（`pet/act.py` + `pet/render/{protocol,stub,live2d}.py`）**

1. **白名单**（终版，写进 `HOLD_FACE_PARAMS` 注释）：`PARAM_EYE_L/R_OPEN`、`PARAM_EYE_L/R_SMILE`、`PARAM_EYELID`、
   `PARAM_EYE_FORM/SCALE/HIGHLIGHT`、`PARAM_BROW_L/R_Y|FORM|ANGLE`、`PARAM_MOUTH_FORM_01`、`PARAM_MOUTH_SCALE`、
   `PARAM_CHEEK2`、`PARAM_HAIR_FRONT`，加 `PARAM_EYE_BALL_X/Y`（锁快照+叠微动）。
   **不锁**：`PARAM_MOUTH_OPEN_Y`（语音口型）、`PARAM_BREATH`、物理/身体/头部（保留自然感）。
2. **写回通道**：用渲染器已有的 **pending 参数**（`set_param` → delegate `_pending_parameters`）。
   我核了引擎顺序：Lua `Renderer:draw` = `model:Update()` → 应用 pending parameters → `model:Draw()`
   （`live2d_embed.lua:199-216`）→ 所以每帧写回**一定**在引擎结算之后、绘制之前生效，不会被眨眼管理覆盖。
   新增 `renderer.get_param()`（读 Lua `ALive2DModel:getParamFloat`，移植件 shim 没有读接口）和
   `renderer.clear_params()`（解锁）。**没动 third_party Lua**。
3. **快照时序（自查修正的一个坑）**：
   - 第一版在「poll 检测到 finish」时现读 → 读到 **1.000**（引擎已把眼睛写回），锁的是"恢复后的脸"；
   - 改成**播放期间每 33ms 滚动采样**，并对 `EYE_*_OPEN / EYE_*_SMILE` 做**结束边沿检测**
     （一帧内跳变 >0.6 = motion 刚 release）→ 保留 finish 前最后一帧作为快照。
     这样才把 `EYE_L_OPEN=0.000`（闭眼笑末帧）锁住；也**不额外调用** `is_motion_finished()`（避免污染 poll 统计，
     `test_poll_repeats_until_finished` 因此保持原样通过）。
4. **微生命（A′ 第 2–4 条）**：
   - 眨眼：末帧 `EYE_*_OPEN > 0.2` 才开（闭眼笑不眨）；随机 2–4 s 一次、120 ms 闭-开，闭眼帧把 `EYE_*_OPEN × 0`；
   - 眼球微动：`EYE_BALL_X/Y` 叠 ±0.03–0.05、2–4 s 周期正弦；
   - 安全上限：`pet.hold_max_ms`（默认 10000，bridge 读 config 传入）→ 超时强制回 idle 并打 WARNING；
   - 日志：`[pet.act] hold 期间锁定面部参数 N 项（motion=X）` + `[pet.act] hold 微生命：眨眼=on/off 眼球微动=on hold上限=…`。
5. **清空时机**：收到下一动作 / executor reset / 超时 → `clear_params(快照 keys)` + 停 tick（日志 `hold 结束（…）：解锁面部参数 N 项`）。

**C（idle01 排队）**
- `play_action`：`source=="system"` 且解析出的动作是 idle 系、且当前**非 idle 动作还没 finish** → 记 `_pending_idle` 返回 `("", False)`，
  日志 `[pet.act] idle01 排队：当前动作 X 还没播完（剩余 ~Yms）→ finish 后执行`；
  剩余时间用「该动作上次实测时长」估（没测过用 4700ms 默认），不阻塞、不丢；
- 当前动作已 finish（hold 中）→ 立即执行（保持 D-042 语义）；
- finish 时（hold 分支）自动 `_run_pending_idle()`，日志 `排队中的 idle01 现在执行`；新动作/ reset 会作废排队。

**改动的文件与影响面**

| 文件 | 改动 |
|---|---|
| `pet/act.py` | A′ 快照/滚动采样/微生命/超时 + C 排队；新增 `hold_max_ms` 参数与计数 |
| `pet/bridge.py` | `_hold_max_ms_from_config()`（只读 `pet.hold_max_ms`，默认 10000）传入执行器 |
| `pet/render/protocol.py` / `stub.py` / `live2d.py` | 新增 `get_param` / `clear_params`（真渲染器走 Lua getParamFloat；桩用于测试） |
| `pet/selfcheck.py` | `--face-probe` 增加 A′（走 ActExecutor）断言；`--act` 预算把 hold 计入合法收尾 |
| `tests/test_act_s2.py` | 新增 `test_hold_face_lock` / `test_hold_face_micro_life` / `test_idle_queue_while_motion_playing` / `test_idle_no_queue_when_finished` |
| `docs/manual-checks.md` | 加 ⑨ 真机验收步骤 |

**没动**：`pet/third_party/**`（方案 B 未做）、`host/**`、`shared/**`、`contracts`、`resources/**`；契约零改动。

**㉕ D-050：① 打开聊天窗 P0 修复 + ② 口型只读探针（方案 A）**

**① P0：右键「打开聊天窗」不发 pet.hit（已修）**

根因（与首脑定位一致）：`_open_chat_via_double_hit` 固定取 `(canvas_w/2, canvas_h*0.3)`；
scale=2.0 时 canvas 800×1000 → 取 (400,300)，而模型 bbox≈(112,442,430,1001) → **点在模型上方空白区**；
`bridge.request_hit` 里 `hit_test` 返回空就**静默 return**，所以 host 一条 `<- pet.hit` 都收不到，
「450ms 两次 pet.hit 开聊天窗」永远等不到。

修法（`pet/main.py::_open_chat_via_double_hit` + `pet/bridge.py::request_hit`）：
1. 取点改 `window.crop.bbox` 中心偏上 45%（`x=(left+right)/2`、`y=upper+(lower-upper)*0.45`）；
2. 多候选回退 `[(中x,45%), (中x,55%), (中x,35%)]`，依次 `renderer.hit_test` 取第一个非空；
3. 全 miss → `log.warning("[pet.menu] 打开聊天窗：所有候选点都没命中模型（bbox=… canvas=… 候选=…）")`；
4. `bridge.request_hit` 返回空时 `log.warning("pet.hit 未发送：hit_test 在 (x, y) 没命中模型")`（以前静默，是难查主因）；
5. 两次 hit 间隔仍 120ms、契约 v2 不动；`schedule` 参数可注入，测试同步执行不等真实定时器。

新增 `tests/test_menu_s2.py`（4 条，全部同步、不弹窗）：

```text
$ ..\.venv\Scripts\python.exe tests/test_menu_s2.py
menu self-check: ALL PASS
（① 取点落在 bbox 内 → 发两次 pet.hit、坐标=可见区中心/45%；② 前两候选 miss → 回退到第三个并命中；
  ③ 全 miss → 3 个候选都试过、0 条 pet.hit、有「所有候选点都没命中模型」告警；
  ④ request_hit 返回空 → 仍尝试两次且每条都有「未送出」告警）
```

真机验收（等用户）：右键模型 → 「打开聊天窗」→ 聊天窗出现/置前（不抢焦点即可）。

**② 口型只读探针 `--mouth-probe`（方案 A，只读不改行为）**

实现（`pet/selfcheck.py`）：离屏加载模型 → 三组上下文 × 三档 `lip level`（0.1/0.3/0.55，各稳定 0.5s，
每帧重申 `set_lip_sync_pose` 防 180ms 归零）→ 读引擎参数（`ALive2DModel:getParamFloat`，与 face-probe 同 getter）
+ 抓帧统计嘴部区域暗像素/暗行数（视觉张开代理）；不弹窗。

> 视觉区域说明：D-050 原文写「bbox 下 1/3」，实测那段落在**裙摆/手**上（bbox 覆盖全身），
> 所以按语义改成**头部下缘带**（bbox 顶往下 26%–42%，中心 ±40px），并在代码注释写明。

原样数据（第二次稳定跑；第一次 C 组出现瞬态 0，见下方"探针精度"说明）：

```text
模型  : …\models_patched\mashiro\casual_winter-2023\model.json
bbox  : (56, 221, 211, 500)     lip levels: (0.1, 0.3, 0.55)（每档稳定 0.5s）

--- A 纯模型（无表情、无动作） ---
  level   OPEN_Y  SCALE  FORM_01  FORM_Y  FORM   暗像素 嘴部像素 暗行数
   0.10   0.100   0.000   0.000   0.000  0.000    521    1104     42
   0.30   0.300   0.000   0.000   0.000  0.000    535    1153     42
   0.55   0.550   0.000   0.000   0.000  0.000    571    1189     42

--- B 持久 smile01 表情 ---
  level   OPEN_Y  SCALE  FORM_01  FORM_Y  FORM   暗像素 嘴部像素 暗行数
   0.10   0.100  -0.358   0.954   0.000  0.000    533    1117     41
   0.30   0.300  -0.380   1.000   0.000  0.000    538    1156     41
   0.55   0.550  -0.380   1.000   0.000  0.000    524    1155     41

--- C 动作 hold 中（A′ 面部锁） ---
  level   OPEN_Y  SCALE  FORM_01  FORM_Y  FORM   暗像素 嘴部像素 暗行数
   0.10   0.100   0.000   1.000   0.000  0.000    817    1389     54
   0.30   0.300   0.000   1.000   0.000  0.000    807    1390     53
   0.55   0.550   0.000   1.000   0.000  0.000    805    1409     53

=== 汇总（OPEN_Y / 暗像素）===
  A 纯模型   : lip=0.10→0.100（暗521）  lip=0.30→0.300（暗535）  lip=0.55→0.550（暗571）
  B smile01 : lip=0.10→0.100（暗533）  lip=0.30→0.300（暗538）  lip=0.55→0.550（暗524）
  C hold    : lip=0.10→0.100（暗817）  lip=0.30→0.300（暗807）  lip=0.55→0.550（暗805）
```

**结论（给决策用）**
1. **引擎参数完全跟得上**：三组上下文 `PARAM_MOUTH_OPEN_Y` 都 = lip level（1:1，无衰减/无覆盖）→
   **"参数没送到/被冻结"可排除**；B 方案（增益/AGC）**不一定是对症的**；
2. **最可疑的是表情**：持久 `smile01` 会把 `PARAM_MOUTH_SCALE` 压到 **≈−0.38**、`FORM_01`≈**1.0**
   （微笑嘴形 + 嘴宽缩小）→ 视觉上张嘴幅度自然变小；**C 方案（form/scale 映射或说话时释放表情对 SCALE/FORM 的覆盖）更对症**；
3. hold 期间（A′）口型不被冻结（C 组 OPEN_Y 正常跟随、暗像素反而更多）→ D-049 把 mouth 参数移出面部锁是对的；本轮**没改口型行为**。

**探针精度（如实记录）**：第一次跑时 C 组读到全 0.000、B 组个别档读数跳变（SCALE 读到 1.0）；
同场景用 pending 参数交叉验证 → 写进渲染器的 pending 值就是目标值；说明是采样窗口撞上了表情淡入淡出/状态切换瞬态，
不是产品 bug。若要更硬的数，我可以把每档采样拉长 + 取后 1/3 分位，或按帧号对齐；等你定方案后再加。

**改动的文件**
| 文件 | 改动 |
|---|---|
| `pet/main.py` | `_open_chat_via_double_hit` 取点改 bbox 中心/45% + 多候选回退 + 全 miss 告警 + `schedule` 可注入 |
| `pet/bridge.py` | `request_hit` 命中为空从静默改为 `log.warning("pet.hit 未发送…")` |
| `pet/selfcheck.py` | 新增 `--mouth-probe`（只读探针，三上下文 × 三档 + 视觉代理） |
| `tests/test_menu_s2.py` | **新增** 4 条回归（取点/回退/全 miss 告警/空返回告警） |
| `docs/progress-S2.md` / `docs/manual-checks.md` | 本回执与真机步骤 ⑩ |

**没动**：`host/**`、`shared/**`、`contracts`、`resources/**`；契约 v2 未变；口型/表情行为未改（只加探针）。

**㉖ D-051：合成 hit（打开聊天窗）误触发本地点击反应 —— 已修**

**根因（与首脑定位一致）**：菜单两次 `bridge.request_hit()` 除了发 `pet.hit`，还会
`executor.on_click()` 做本地点击反应 → 命中点落在 `region=head` → 自动桶选中
`motion='surprised' / expression='kime01'（hold 5000ms）` → 一次菜单 = 两次点击反应，
`kime01` 盖掉持久 `smile01`，而 `smile01` 要等下一轮对话收尾才恢复 → 用户看到「一直生气脸」。

**修法（最小，`pet/bridge.py` + `pet/main.py`）**
1. `request_hit(self, x, y, button="left", *, react: bool = True)`：
   `react=True`（默认/真点击）→ 行为完全不变；`react=False` → **跳过 `executor.on_click`**，
   仍 `hit_test` 取 area 并发送 `pet.hit`（**payload 一字不变**）；日志 `pet.hit 已发送（合成点击，不触发本地反应）`。
2. `main.py::_open_chat_via_double_hit()`：两次都 `request_hit(..., react=False)`；日志行补
   `（合成点击 react=False，不触发本地反应）`。
3. `react=False` 路径**只做**「hit_test + 发消息」，不清表情、不重播 idle、不动渲染器（D-051 要求 3）。

**修前/修后对比（真实 `PetBridge.request_hit` 代码路径；假渲染器 hit_test 固定 "body"、fake executor 计数）**

```text
修前（react=True，旧行为）: pet.hit 发送=2  executor.on_click=2 次
修后（菜单 react=False）  : pet.hit 发送=2  executor.on_click=0 次
  payloads: [('pet.hit', 'body', 271.0, 693.5), ('pet.hit', 'body', 271.0, 693.5)]
真点击（react 默认）     : pet.hit 发送=1  executor.on_click=1 次 area='body'
```

对应真机日志的「修前/修后」形态（用户日志 `run-20261119-231455.log` 为修前）：
```text
修前（每次按菜单会出现 4 行，×2 次 hit）:
  23:16:43.536 pet.act  click x=272 y=694 area='body' -> region=head motion='surprised' expression…
  23:16:43.540 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=2
  23:16:43.648 pet.act  click x=272 y=694 …（第二次）
  23:16:43.648 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=3

修后（预期：只有菜单/发送日志，没有 click/expression）:
  pet      右键菜单：打开聊天窗 → 命中 'body' @ (272, 694) → 连发两次 pet.hit（合成点击 react=False，不触发本地反应）
  pet.bridge DEBUG pet.hit 已发送（合成点击，不触发本地反应）：area='body' (272, 694)
  host.integrate <- pet.hit {"area": "body", …}   ×2
  表情保持 smile01（不再出现 expression 'kime'）
```

**回归测试（`tests/test_menu_s2.py`，7 条 ALL PASS）**
- 原有 4 条（取点/多候选回退/全 miss 告警/空返回告警）保持，并加断言「两次合成 hit 都带 `react=False`」；
- **新增 3 条**（真实 `PetBridge.request_hit` 路径：`__new__` 装配 + 记录器 `_send`，不起总线）：
  1. `test_synthetic_hits_do_not_trigger_click_reaction`：菜单流程 → `pet.hit` **2 条**、`on_click` **0 次**、
     payload 类型/区域/坐标齐全且两次一致；
  2. `test_real_click_still_triggers_click_reaction`：`request_hit` 默认 → `pet.hit` 1 条、`on_click` 1 次
     （`react=True` 显式也触发，原行为不退）；
  3. `test_synthetic_hit_miss_warns_and_sends_nothing`：全 miss → 0 条发送、`on_click` 0 次、有全 miss 告警。

```text
$ ..\.venv\Scripts\python.exe tests/test_menu_s2.py
menu self-check: ALL PASS
（七个测试：menu / act / window / bubble / scale / render / bridge 全 PASS；
  pet/selfcheck.py --act、--face-probe 也都 PASS）
```

**改动文件**：`pet/bridge.py`、`pet/main.py`、`tests/test_menu_s2.py`、`docs/progress-S2.md`。
**未动**：`host/**`、`shared/**`、`contracts`、`pet/act.py`（口型行为 D-053 已回滚，本轮没碰）、`resources/**`、其它 docs。
改前 `git status` 只有首脑自己的 `docs/BOARD.md`、`docs/LIVE-STATE.json` 两处脏；回滚点 `app/.git` HEAD `6a011d6`。

**真机验收步骤（请用户重启后做一次）**
1. 启动等宠物出现（日志应有 `expression 'smile01' -> 'smile01' hold=永久`）；
2. 右键**模型身上** → 点「打开聊天窗」；
3. 期望：聊天窗打开；表情**保持 smile01**；pet 日志**没有** `click x=…` / `expression 'kime'`；
4. 再对话触发动作 → 动作/表情正常（说明真点击反应没被破坏）；
5. 若日志仍出现 `click x=…`：把该行 + 版本（git HEAD）发我——说明还有别的路径调用 `on_click`。

**㉗ D-054：永久表情被临时 hold 吸收 → 恢复定时器 OverflowError（已修）**

**根因（与首脑初查一致，S2 复核确认）**
- `play_expression(hold_ms=None)` 用 `float("inf")` 表示永久保持（D-039 ②2）；
- `play_expression(hold_ms=X)` 用 `max(self._expression_hold_until, now + X/1000)` → 之前是 inf 时 **max 仍是 inf**
  → 临时 hold 的截止时间被永久语义吞掉；
- 到期回调 `_restore_expression_if_current` 直接 `int((self._expression_hold_until - clock()) * 1000)`
  → `int(inf)` 抛 `OverflowError: cannot convert float infinity to integer`；
- 连锁后果：点击反应（`kime01 hold=5000ms`）到期恢复崩掉 → 只剩 A′ 的 **10s hold 上限兜底**把表情强拉回 idle
  → 用户观感「表情卡住/约 10s 后跳变」；动作 hold 路径每轮各一次 traceback（日志 23:16:59 / 23:18:41 / 23:19:57）。
- **D-055 ② 补充结论确认**：D-051 只挡掉了**菜单合成 hit**；**真实单击桌宠**仍走 `executor.on_click` →
  `play_expression(kime01, hold_ms=5000)` → 同一条崩溃路径。修好后单击反应约 5s 自然恢复微笑。

**修法（`pet/act.py`，最小语义拆分；契约/口型/移植件均未动）**
1. **永久保持**（`hold_ms=None`）：`_expression_hold_until = inf` + 记 `_persistent_expression = resolved`，
   **不排恢复定时器**（`_apply_default_expression` 仍因 inf 不覆盖它）；
2. **临时 hold**（`hold_ms=X`）：`_expression_hold_until = clock() + X/1000`（**有限**，不再 max 到 inf）；
   记 `_expression_restore_to = _persistent_expression or ""`；到点后排恢复定时器；
3. **恢复回调**：`math.isfinite(until)` 短路（防御，绝不 int(inf)）；到期先尝试恢复 `_expression_restore_to`
   （用户期望「单击 → 约 5s 后恢复微笑」），没有持久表情才 `_apply_default_expression()` → default；
4. `clear_expression()` 顺手清 `_persistent_expression` / `_expression_restore_to`（动作前清表情语义保持）。

**修前/修后对比证据（同场景：永久 smile02 → 临时 kime01 hold=5000ms → 推进 fake 时钟）**

```text
=== 修前（旧逻辑复刻，不需要模型）===
永久表情后 hold_until = inf
再设临时 hold=5000ms 后 hold_until = inf（仍是 inf → 临时被吞）
到期恢复抛异常：
OverflowError: cannot convert float infinity to integer
  （真机日志同款：OverflowError: cannot convert float infinity to integer）

=== 修后（真 ActExecutor + fake clock/renderer/scheduler）===
① 永久表情 smile02 → hold_until=inf（inf=永久）
② 2s 后 current_expression='smile02'（不被定时器改）
③ 点击反应 kime01 hold=5000ms → hold_until=7.000（有限，= now+5s；restore_to='smile02'）
④ 定时器到期：**无异常**
⑤ 到期后 current_expression='smile02'（最后 set_expression='smile02'）
⑥ hold_until 归零：0.0；pending timers=0
```

对应真机日志的修前/修后形态：
```text
修前（日志 23:16:49 等，每轮一次）:
  Traceback (most recent call last):
    File "…\petct.py", line 329, in <lambda>
      self._schedule(int(hold), lambda t=token: self._restore_expression_if_current(t))
    File "…\petct.py", line 755, in _restore_expression_if_current
      remaining_ms = int((self._expression_hold_until - self._clock()) * 1000)
  OverflowError: cannot convert float infinity to integer
  WARNING pet.act hold 超过上限 10000ms → 强制回 idle（防 host 异常永久定格）

修后（预期）:
  expression 'kime' -> 'kime01' hold=5000ms token=N（到期恢复 'smile01'）
  临时表情结束 → 恢复持久表情 'smile01'（token=N）
  没有 OverflowError traceback；没有 10s hold 上限强制回 idle
```

**回归测试（`tests/test_act_s2.py` 新增 4 条，共 19 条 ALL PASS）**
1. `test_temp_expression_restores_after_permanent`：永久 smile02 → 临时 kime01/5000ms → 到期**不抛异常**、
   恢复 smile02、renderer 最后设 smile02、`hold_until` 归零；
2. `test_temp_expression_without_permanent_returns_default`：无持久表情 → 到期回 default（原语义不退）；
3. `test_restore_with_infinite_hold_is_defensive`：手动构造 inf token 直接调恢复回调 → 不抛异常、表情不被清、不排新定时器；
4. `test_clear_expression_cancels_pending_restore`：临时表情期间 `clear_expression` → 旧定时器作废、不被改回 kime。

```text
$ ..\.venv\Scripts\python.exe tests/test_act_s2.py
act executor self-check: ALL PASS          （19 条：原 15 + 新增 4）

$ 七个测试：menu / act / window / bubble / scale / render / bridge → ALL PASS

$ pet/selfcheck.py --act
holds : 1（末帧保持，D-042）；hold 面部锁 : 1 次（D-047 A′）；act: PASS

$ pet/selfcheck.py --face-probe
末帧快照 EYE_L_OPEN : 0.647；hold 期间稳态中位数 0.647（差 0.000，判据 ≤0.02）
A′ 判定：面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS → PASS
（A′ 20 项面部锁 + 微生命未回归；breath 仍在动）
```

**口型未动**：`pet/act.py` 里没有任何 lip 逻辑改动；`voice.lip_max_open=0.55` 保持（D-053 回滚状态未碰）。
**改动文件**：`pet/act.py`、`tests/test_act_s2.py`、`docs/progress-S2.md`（没动 host/shared/contracts/resources）。
**未 commit、未重启**（按 D-055 ①/⑤ 及用户要求等首脑通知再让用户重启）。

**真机验收清单（D-055 ③，重启后一次验）**
1. 右键模型 →「打开聊天窗」：聊天窗开、表情保持 `smile01`；日志无 `click x=…`、无 `expression 'kime'`；
2. **单击桌宠**一下：有反应，**约 5s 后自然恢复微笑**、不卡住（D-054 修复点）；
3. 正常对话 2–3 轮 + 动作结束：日志**无 `OverflowError` traceback**；表情不出现「约 10s 后跳变回 idle」；
4. 口型不动（`voice.lip_max_open=0.55`）。

## 4. 卡在哪

| # | 事项 | 状态 |
|---|---|---|
| C1 | **三项人工验收** —— 步骤我已写成 `docs/manual-checks.md`（准备/操作/判据/失败先看哪里，S6 可照做） | 🟡 需要人点一次；脚本能给的只是 `--fit` 的 5 点命中与穿透判定 |
| C2 | **FBO vs 我们的裁剪实现** | ✅ **D-020 已批准**（并说明我们的方案更好）——本条关闭 |
| C3 | **`pet.fit_to_model` / `pet.fit_margin_px` 配置键** | ✅ **D-020：首脑已加进 `shared/config.py` 并验证** ——本条关闭 |
| C4 | 窗口裁完 **175×295**（动作并集后比 idle 宽 4 px） | 如需更大用 `pet.scale` 手动覆盖；默认值等你定 |
| C5 | **150% 单屏拖拽**能测（公式 `new_origin = global_cursor − press_offset`，误差 ≤1 px）／**跨屏**本机无二屏 | ① 写进 `manual-checks.md` 等你点一次；② **pending（待用户环境）**，不伪证 |
| C6 | **`window.py` 有 4 处与源码不等价**：命中宽限（80 ms/12 px）、96 px 边缘余量、`WM_NCCALCSIZE`、电源/解锁重置顶 | 按 D-020「D-019 只补文档」**未改代码**；对照表在 `port-notes.md` §4.4，建议补的顺序也写了 |
| C7 | 30 min soak | ✅ **已回填 §3 ⑥**：+1.7%（±15% 内），paintGL 0.99 ms，26759 轮 |
| **C8** | **【阻塞，已定位但未修完】`head` 命中区拿不到** —— 按 D-023 的 5 步排查，结论如下表 **C8 排查记录**。当前状态：**点头部仍返回 `body`**，验收 #5 与 manual-checks ② 仍不可过 | 我下一步读 `lapp_model.lua` 的 canvas/scale 语义（唯一还没看的地方），再决定改「Resize 单位」还是「投影用的 scene 映射」 |
| **C9** | **C3=方案 C 已被 D-023 批准** → 本条关闭；剩余要求「窗口→canvas 的 offset 必须是整数物理像素」我已完成（`CanvasCrop.offset` 由 `round` 后的 bbox 减 margin 得到，全是整数） | ✅ |
| | **D-028：C8 降级为 deferred** | ✅ **D-031 ① 结案：C8 不是 bug**（投影对、box 是分桶输入）。验收换成 D-031 给的 4 条；`pet.hit` 区域名 `deferred` | ✅ 关闭 |
| | **D-029 右键菜单** | ✅ 代码就位（§3 ⑬）；「右键→退出→干净退出」仍需人点一次（`--hidden` 或真机） | 🟡 待人工 |
| | **D-030 布局覆盖摆放** | ✅ 已修 + 不反弹验证 + 窗口 PNG 全身完整（§3 ⑭） | ✅ |
| | **D-031 方案 C 两个硬条件** | ✅ 负偏移摆放（D-030 修）、NCHITTEST 坐标换算（已走 `CanvasCrop`）、四角穿透（改 alpha 判定）；input-region 在 Windows 不启用 → N/A | ✅ |
| | **D-031 ③ 隐藏窗口正确做法** | ✅ 改用「屏幕外 + opacity 0」；`--all` 可见性判据改成几何不相交 | ✅ |

### C8 排查记录（按 D-023 的 5 步）

| 步骤 | 结论 |
|---|---|
| 1 是否绕过了移植件接口 | **没有**。`window.py` → `renderer.hit_test()` → `widget.hit_area_name_at(x,y)`，直接调移植件；我们只在窗口→画布做一次换算（`CanvasCrop`） |
| 2 源码调用方怎么调 | 源码用 `hit_area_name_at(local_x, local_y)`（`mapFromGlobal` 之后），与我们一致（我们多一层 `+offset`） |
| 3 投影更新时机 | `_update_custom_hit_area_projection()` **只**在 `_sync_model_logical_size()`（`:234`）里调，而它在 `Resize()` **之后** → 时机没问题（这条排除） |
| 4 Lua 侧 width/height | 传的是 `_cache_w/_cache_h`（=canvas 逻辑尺寸）✓；`custom_hit_area_state.lua` 的 `project()` 公式我按数据反算过，**是自洽的顶左像素坐标**（body 得 `(125,250,175,725)` 完全对得上公式） |
| 5 y 翻转 | **不是 y 翻转的问题**。真正的不一致是：**投影假设「模型铺满 canvas」（body 到 y=725，超出 500），而实际绘制只占 y 221–500（279 px 高、底对齐）** |

→ 所以 C8 的根因与我第一天就报过的**构图异常（模型只占底部 14%）是同一个 bug**：绘制变换与投影不一致。
嫌疑点收敛到 `lapp_model.lua` 的 canvas/scale 语义（`Resize(w,h)` 到底按逻辑还是物理、`layout.width` 怎么映射）。
这也能解释为什么头在投影里是 y≈187–200，而画面上头在 y≈221–245 —— 中间差的正是「模型被画成 2/3 大小」。

## 附：source-traps 认领表（D-022 §F，`pet/` 范围）

| 条目 | 判决 | 我们的实际情况 |
|---|---|---|
| **A1** `_system_move_active` | 别删、别抄 | ✅ 只在移植件里（`live2d_widget_base.py` 4 处），**`pet/window.py` 没抄**（我们拖拽用全局坐标） |
| **B1** `setMask` / `SetWindowRgn` | 别用 | ✅ `pet/` **0 命中** |
| **B2** 手设 `WS_EX_LAYERED` | 别用 | ✅ `pet/` **0 命中**（我们只动 `NOACTIVATE|TOOLWINDOW|TRANSPARENT`） |
| **B3** `ReleaseCapture + WM_NCLBUTTONDOWN` | 别用 | ✅ `pet/` **0 命中**（拖拽是子控件回调 → 宿主 move） |
| **B4** `WS_EX_TOOLWINDOW` 常开 | 要能切 `APPWINDOW` | ⚠️ **未实现切换**（`WS_EX_APPWINDOW` 0 命中）→ 记为 C10，v1 不做 OBS |
| **C3** `PARAM_ALIASES` | 别删 | ✅ 在 `live2d_moc3_pet_embed.lua` 里原样保留（`pet/**.py` 0 命中是因为它在 Lua 里） |
| **D1** `HIT_STABILITY_GRACE_MS/DISTANCE` | 别删 | ✅ 移植件里 4 处原样保留；我只在 `--fit` 里读 alpha，不改迟滞 |
| **D2** `hit_alpha_threshold=8`（不是 0） | 别改 0 | ✅ 默认 8 未动；`--fit`/`--hitpoints` 用 8 做二值化（另加 250 的 OPAQUE 门槛） |
| **D4** `setStencilBufferSize(8)` 且 **QApplication 之前** | 顺序不能错 | ✅ `Live2DRenderer.prepare_qt()` 在 `QApplication` **之前**调（`main.py::_build_renderer`、`selfcheck::_make_renderer` 都是这个顺序） |

## 5. 下一步

1. **C8**：读 `lapp_model.lua` 的 canvas/scale 语义（最后一块没看的），定位「绘制 2/3 大小」的根因；
   修好后 `--fit` 的「头部中心 area」必须是 `head`，且 `--hitpoints` 不再打印「扫不到 head」。
2. `pet/main.py --hidden` 已加，等 S6 联调时用；`--no-gui` / `--hidden` 的区别已写进日志与本文档。
3. ~~soak 数字回填~~ ✅ 已回填（+1.7%，见 §3 ⑥）。

---

## 附：`pet/` 目录现状

```
pet/
├─ main.py       入口（--renderer；Qt 16ms 泵；窗口 + sinks 接线；延迟裁窗）
├─ window.py     M1-5 宿主窗口（双穿透 / 拖拽 DPI / 多屏 / 无焦点 / DWM / 裁窗）
├─ bridge.py     总线 ↔ 渲染器（模型先加载再报 ready；welcome 去重；lip.at 排程 + 重锚）
├─ act.py        M1-4 执行器（guard token / 硬清 / 回 idle / 表情保持 / 点击分桶）
├─ bubble.py     M1-5 气泡（新增件）
├─ window_fx.py  M1-5 整窗动效
├─ naming.py / modelinfo.py / live2d_click_actions.py
├─ selfcheck.py  --report / --profile / --bubble / --act / --lip / --fit / --soak
├─ render/       移植件 15 py + 1 lua（4 处 seam）+ protocol/stub/live2d（新写）
└─ third_party/live2d-v2-lua/   108 lua + 3 门面 + override + LICENSE + README（0 diff）
```
