# source-traps · 源码里的坑（**别删 / 别用 / 别抄**）

> 来源：老首脑（S1）复核，第一批 13 条，观察时刻 `@ 2026-11-17 00:40`，每条带 `文件:行号`。
> 维护者：首脑。**判决一律三选一：`别删`、`别用`、`别抄`**（照抄会翻车 / 删了会坏 / 看着像死代码其实不是）。
> 用法：**各分支收工前认领自己目录里的条目**，在 progress 里写"我们这边是保留还是避开了"——避免"文档有、代码没照做"。

## A. 看起来是死代码，其实是「另一条平台/条件路径」——**别删、也别照抄**

### A1. `_system_move_active` 不是死代码，是 **Wayland 拖拽路径**
- 启用条件：`if self._window_drag_start_callback(): self._system_move_active = True`（`live2d_widget_base.py:696-701`）
- 该回调 = `pet_window.py:599` 注册的 `_on_peer_drag_started`，**只在 native Wayland 返回 True**（`pet_window.py:1869-1881`）；**Windows 恒 False**
- 判决：**别删，也别当拖拽实现抄**。Windows 拖拽 = 子控件算增量 → `_on_drag` → `move()` + `_drag_anchor_ratio` 重锚

## B. 看起来能用，其实必须避开（**照抄就翻车**）

| # | 看起来能用的 | 为什么不能 | 依据 |
|---|---|---|---|
| B1 | `setMask` / `SetWindowRgn` | Windows 上与 `WS_EX_TRANSPARENT` 双穿透打架 + 边缘锯齿 | 源码只在 X11 径向菜单用（`radial_menu.py:367`）；我们 `pet/` 里 0 命中 |
| B2 | 手设 `WS_EX_LAYERED` | `WA_TranslucentBackground` 已让 Qt 管理分层窗口，自己设会破坏 backing store | 源码无此调用 |
| B3 | `ReleaseCapture + WM_NCLBUTTONDOWN(HTCAPTION)` | 会进系统 modal 拖动循环 → 渲染掉帧 | 源码 0 命中 |
| B4 | `WS_EX_TOOLWINDOW` 常开 | OBS/WGC 枚举不到该窗口（录屏黑屏）；需能切 `WS_EX_APPWINDOW` | `obs_window_capture_compatible` 开关即为此 |

## C. 看起来是冗余兜底，其实是给「另一版/另一条件」留的——**别删**

| # | 看起来冗余的 | 实际作用 |
|---|---|---|
| C1 | `.ljbc` 运行时字符串补丁（`_patch_lua_moc3_pet_embed_delta` 等） | 对上游 HEAD 的 `.lua` 已是 **no-op**；但**打包的旧 `.ljbc` 需要它**。删了 → 旧引擎 delta 恒 1/60、物理不推进。**我们只用 `.lua`（0 个 `.ljbc`），所以当前可删——但别把它当"死代码"一类的结论推广** |
| C2 | `_ACTION_INSTRUCTION_RE.subn(count=1)` 后 `if count == 0: prompt += replacement`（`llm_manager.py:115-116`） | 自定义人设/未知角色的 prompt 里没有动作指令 → 必须 append，否则 moc3 动作指令**整体丢失** |
| C3 | `PARAM_ALIASES`（`live2d_moc3_pet_embed.lua`） | `PARAM_MOUTH_OPEN_Y → ParamMouthOpenY` 等 7 条，是 Cubism2 参数名 → moc3 参数名的**唯一通道**；删了嘴就不动 |
| C4 | `should_prefetch_web_search()` **恒 `return False`**（`local_tools.py:639-642`） | **故意的死路**（让模型自己决定 query）。别"修好"它，别以为联网坏了 |
| C5 | **双平滑**：生产端 `level *= 0.55`（`tts_manager.py:895`）+ 消费端 0.55/0.45 低通（`live2d_widget_base.py:1231-1232`） | 看起来像双重平滑 bug，**两端都必需**。只删一边 → 嘴动迟钝或抖动 |

## D. 看起来是过度设计，其实防的是具体故障

| # | 看起来多余的 | 防的是什么 |
|---|---|---|
| D1 | `HIT_STABILITY_GRACE_MS=120` / `HIT_STABILITY_DISTANCE=12` | 睫毛、发丝处 alpha 短暂掉破阈值 → 点击/拖拽"丢一下" |
| D2 | `hit_alpha_threshold=8`（不是 0） | 抗锯齿边缘 alpha 很小但 >0；用 0 会把整圈 AA 边算成命中 → **点空白也命中** |
| D3 | 3 个 PBO 轮转 + `glFenceSync` | 防整屏 `glReadPixels` 同步回读 → 帧率腰斩 |
| D4 | `QSurfaceFormat.setStencilBufferSize(8)` 且在 **QApplication 之前**设 | Cubism 裁剪蒙版走模板缓冲；缺了 → 破洞/遮挡错误。**设晚了同样无效** |
| D5 | `_safe_make_current()`（`:249`）在非 paint 上下文读像素前调用 | `_read_alpha_at` 可能在鼠标事件里被调，此时没有当前 GL 上下文 |
| D6 | 活跃时 `PreciseTimer` / 空闲 `CoarseTimer` | 空闲省电、活跃保 33ms 口型精度 |

## E. 已修正/撤回的说法（防止误传）

1. ~~`_system_move_active` 是死代码~~ → **不准确**，是 Wayland 路径（见 A1）。
2. ~~「取 viseme 的时机不等价」~~ → **已撤回**（S1 `@00:28`，等价）。
3. ~~「`should_prefetch_web_search` 恒 False = 预取链路坏了」~~ → 函数是活的，**故意**返回 False（C4）。

## F. **我们自己的新增层**的坑（不是源码的坑，是我们新引入的前提撞了 Qt/Windows 语义）

> 来源：S1 `@01:01` 主动补刀。**照搬只保证"照搬的那部分"是对的**；新增层每引入一个新前提
> （窗口≠画布 / 同进程 UI / 无边框无关闭），就必须重新对照 Qt 与 Windows 语义。

| # | 我们的新前提 | 撞到的语义 | 现象 | 判决 |
|---|---|---|---|---|
| **F1** | C3 让**窗口 ≠ 画布**，需要手工把 child 负偏移摆放 | **`QVBoxLayout` 独占子控件几何**，下一次布局（`show`/`resize`/`updateGeometry`）就把 `widget.move()` **无声覆盖** | 窗口显示画布左上角 = **只看到头+肩**（用户实机"半个头"） | **别用布局摆位置**：`setParent(self)` + `setGeometry(-ox,-oy,w,h)`；`layout.setEnabled(False)` 无效 |
| **F2** | UI 与 pet 同进程、启动即弹聊天窗 | **Windows 前台锁**：后台进程 `SetForegroundWindow` 被静默拒绝（只允许"最近有用户输入动作"的进程抢前台） | 窗口画出来但**字打不进、IME 不出候选窗**；重试 `activateWindow()` 无效 | **用户动作触发开窗**（托盘点击/双击桌宠）；要主动抢前台须 `AttachThreadInput` + `SetForegroundWindow` |
| **F3** | 无边框 + 穿透 + 置顶的 pet 窗口 | 没有系统标题栏/关闭按钮，穿透区点不到 | **"关不掉"**（用户实机卡死，只能 taskkill） | 必须自建出口：**右键菜单**（隐藏/聊天/退出）+ 托盘菜单 + 快捷键，三条至少两条 |

## G. 认领表（各分支收工前填）

| 条目 | 影响谁 | 认领结论 |
|---|---|---|
| F1 | S2（`pet/window.py`） | 🟡 已定位（D-030），待修 + 验收 `pos()` 两次一致 + 截图 |
| F2 | S6（`host/ui/**`） | 🟡 已定位（D-006），待改成"用户动作开窗 + QTextEdit 子类" |
| F3 | S2（`pet/window.py`） | 🟡 已派（D-029 右键菜单） |
| A1 | S2（拖拽） | ⬜ 待认领：确认我们的拖拽**没有**复制 `_system_move_active` |
| B1/B2/B4 | S2（窗口）、S6（UI 托盘） | ⬜ 待认领：确认无 `setMask` / 手设 `WS_EX_LAYERED`；`TOOLWINDOW↔APPWINDOW` 切换是否要做 |
| B3 | S2 | ⬜ 待认领：确认拖拽不是 `ReleaseCapture+WM_NCLBUTTONDOWN` |
| C3 | S2（moc3 渲染） | ⬜ 待认领：`PARAM_ALIASES` 是否已随移植件带入 |
| C5 | S3b + S2 | ✅ **已确认两端都在**（生产端 `emit_level` ×0.55；消费端移植件低通 0.55/0.45） |
| D2 | S2 | ✅ 我们 config 有 `pet.hit_alpha_threshold=8`，与源码一致 |
| D1/D3/D4/D5/D6 | S2 | ⬜ 待认领：确认移植件里这些都在（`D4` 尤其关键：`setStencilBufferSize` 必须在 QApplication 之前） |
| C2 | S4 | ⬜ 待认领：我们的 prompt 装配是否在"动作指令缺失时 append" |
| C4 | S5（将来） | ⬜ 未开工，先记着 |

> C1（`.ljbc` 运行时补丁）在我们这里**当前可以删**（我们 0 个 `.ljbc`），但**不能把"它没用"这个结论推广**——
> 将来若要支持旧引擎归档，它就得回来。

> 下一批（S1 计划）：`pet_window` 的 Win32 段、`tts/asr` 的降级路径、`mcp/local_tools` 的失败分支。

