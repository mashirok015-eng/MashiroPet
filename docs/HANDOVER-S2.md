# HANDOVER — S2（载体层 `pet/**`）会话交接

> **交接原因**：S2 旧会话过长（33 轮、多次上下文压缩），工作已到干净边界（`git status` 0 改动、无未提交）。
> **交接对象**：① 新首脑（读本文件 + `progress-lead.md` §19）；② **新的 S2 智能体**（本文件 §2 起全部内容）。
> **生成时间**：2026-11-20 12:30（旧 S2 会话）；项目 HEAD：`c49dc32`（工作区干净）。

---

## 1. 给新首脑：怎么接替

1. 你是首脑 → 按惯例重挂哨兵 + 看板，读 `HANDOVER-LEAD.md` §A + `progress-lead.md` §19 + `LIVE-STATE.json`。
2. **为 S2 单开一个新的持久智能体**（旧 S2 会话不要再叫醒，它已收工）：

```
spawn_teammate(
  name="s2-carrier",
  context="fresh",
  description="S2 载体层（pet/**）：裁窗/窗口/拖拽/缩放/表情/动作/口型/气泡",
  prompt="你是 S2（载体层，只写 app/pet/** + tests + docs/progress-S2.md）。开工顺序："
         "① 读 app/docs/HANDOVER-S2.md（完整交接：状态/待办/规则/坑/自证命令/代码地图）；"
         "② 读 app/docs/directive-S2.md 顶部最新条目；③ 读 app/docs/progress-S2.md 第一行回执 + §3 最近 2–3 小节 + §4 卡在哪；"
         "④ cd app && git status/log 确认基线干净。"
         "纪律：不 commit（首脑统一复核提交）；改前 git status 必须干净；只动 pet/** + tests + progress/manual-checks；"
         "不动 host/shared/contracts/resources、不动口型行为（voice.lip_max_open=0.55）；不弹真窗口；"
         "只在 app 下用 ..\\.venv\\Scripts\\python.exe。"
         "开工第一条动作 = 在 progress-S2.md 第一行写回执 `已读 directive-S2.md @ HH:MM，执行 D-xxx`。"
)
```

3. 新 S2 的第一条汇报应包含：`git log -1`/`git status`、当前 directive 顶部条目、它准备做的第一件事（默认是 §3 的 P0 或最新 directive）。

---

## 2. S2 身份与文件协议（不变）

- **角色**：S2 = 载体/渲染层，负责 Windows Live2D 桌宠的「窗口 + 渲染 + 交互 + 表情/动作/口型/气泡」。
  技术栈：Python 3.12 + PySide6 + 移植的 BandoriPet 载体（LuaJIT Live2D v2 引擎，`lupa`），host/pet 双进程 + 本地 JSON 总线。
- **T1 移植纪律**：不重写引擎/解析器；改「接缝」必须记录进 `docs/port-notes.md`。
- **文件协议**（S2 无程序通道，靠文件）：
  1. 开工读 `docs/directive-S2.md` **顶部**（最新在最上面）→ 完成后在 `docs/progress-S2.md` **第一行**写回执：
     `已读 directive-S2.md @ HH:MM，执行 D-xxx`（时间用真实时钟，带 D 编号）。
  2. `progress-S2.md` 用五段式：**1 做了什么 / 2 接口变了什么 / 3 自证输出（原样日志）/ 4 卡在哪 / 5 下一步**。
  3. `BOARD.md`、`directive-*.md`、`progress-*.md`（他人的）、`HANDOVER-*.md` = **只读**；你的写作用域只有
     `pet/**`、`tests/test_*s2.py` 等 pet 测试、`docs/progress-S2.md`、`docs/manual-checks.md`（指令另有边界时以指令为准）。
  4. **不 commit**：首脑统一复核后提交（D-055 ① 明确）。改完在 progress 里提醒首脑提交。
- **首脑会读 `progress-S2.md`**（哨兵监控 mtime）→ 写完即被叫醒，**不要等**。

---

## 3. 当前状态快照（2026-11-20 12:30）

### 3.1 已交付并被首脑复核提交（最近三批）

| 主题 | 提交 | 内容 |
|---|---|---|
| **D-051** 右键「打开聊天窗」误触发点击反应 | `f54acbe` | `PetBridge.request_hit(..., *, react=True)`；菜单两次合成 hit 用 `react=False` → 只发 pet.hit、不调 `executor.on_click`；真点击默认行为不变。`tests/test_menu_s2.py` 7 条 PASS。**真机已验证**（无 `click x=`/`expression 'kime'`）。 |
| **D-054** 永久表情被临时 hold 吸收 → `OverflowError: cannot convert float infinity to integer` | `59a8bfd` | `pet/act.py`：永久保持 = `hold_until=inf` + `_persistent_expression`、**不排除恢复定时器**；临时 hold = **有限**截止 + `_expression_restore_to`；恢复回调 `math.isfinite` 短路，到期**恢复持久表情**（单击桌宠约 5s 回微笑），无持久表情才回 default。`tests/test_act_s2.py` 19 条 PASS；`--act`/`--face-probe` 绿。**真机已验证无 traceback**；「单击后约 5s 恢复微笑」用户还没点验。 |
| 更早（均已验收） | — | D-042 动作末帧保持 + idle 副本；D-047 A′（hold 面部锁 20 项 + 眨眼/眼球微动）+ C（idle01 排队）；D-050 菜单取点/fit；D-036 缩放 0.25–3.0 + 拖动；D-030 摆放；D-032 DPI 穿透；D-023 方案 C 裁窗（`CanvasCrop`）。 |

### 3.2 自证基线（七个测试 + 探针，全部应绿）

```powershell
cd "D:\mashiro dsh\app"
$py = "D:\mashiro dsh\.venv\Scripts\python.exe"
& $py tests/test_menu_s2.py        # 7 条  → menu self-check: ALL PASS
& $py tests/test_act_s2.py         # 19 条 → act executor self-check: ALL PASS
& $py tests/test_window_s2.py      # 窗口/拖拽/DPI/menu/裁窗
& $py tests/test_bubble_s2.py      # 气泡锚点/拖动/复位
& $py tests/test_scale_s2.py       # 缩放 0.5/1/2/3 + 拖动 dpr
& $py tests/test_render_s2.py      # 模型/分组（依赖 models_patched junction）
& $py tests/test_pet_bridge_s2.py  # 总线/桥
& $py pet/selfcheck.py --act       # ACT 5 连发 + hold + 面部锁
& $py pet/selfcheck.py --face-probe# A′ 面部锁断言（EYE 差 ≤0.02、BREATH 仍在动）
& $py pet/selfcheck.py --fit       # 裁窗（5 点命中/四角穿透/摆放不反弹/窗口 PNG）
& $py pet/selfcheck.py --report    # 模型清单 33 动作/14 组/11 表情
& $py pet/selfcheck.py --mouth-probe  # 口型只读探针（三上下文 × 0.1/0.3/0.55）
```
> 所有自证**不弹真窗口**（离屏/`--hidden` 屏幕外+opacity0）。`--soak 30min` 已跑过（+1.7%，paintGL≈1ms）。

---

## 4. ⚠️ 交接重点：P0 未完成项 = **D-049 启动缩放≠1 的 fit 竞态**

**现状（旧 S2 会话结束时核对过代码）：** `directive-S2.md` 的 **D-049**（「启动时记住的缩放≠1 → 裁窗只显示模型 1/4」）
**在代码里没有任何修复痕迹**（无 `fit_in_progress` 门闩、无 view 收敛等待、无实测 canvas 校验）。
但 `HANDOVER-LEAD.md` / `BOARD.md` 的表述写成了「S2 D-049 交付」——**疑似编号混淆**（commit `ead5dbb` 的 D-049 其实是「口型 MOUTH_SCALE 移出 hold 面部锁」）。
**请新首脑先裁决**：D-049 是否仍需按原文修；若确认要修，直接下发 directive 给新 S2。

**风险是活的**：当前 `config.json` 里 `pet.scale = 2.0026`（用户用 Ctrl+滚轮放大过）。下次重启时：
1. `pet/main.py::_schedule_fit` 若 `current_scale≠1` → `renderer.resize(*base_canvas)`（400×500）后做并集扫描；
2. host 在这期间（或扫描的 5s 里）下发 `pet.view` → `pet/render/live2d.py::set_view` → `widget.resize(400*2.0026, 500*2.0026)` **立刻把画布改回 800×1001**；
3. 但扫描量的 bbox 仍是 1× 尺寸 → `window.set_base_fit(bbox, canvas≈800×1001)` → `apply_scale(2.0)` 比例≈1.0 → 窗口只裁到模型左上 **1/4**（D-049 现象）。
   临时处置（首脑当时把 `pet.scale` 重置 1.0）已失效——用户又保存了 2.0026。

**D-049 原文给的修法方向（可直接照做，改前 `git status` 确认干净）：**
1. fit 期间禁止 host ViewParams 改画布（`_fit_in_progress` 门闩：`set_view` 只记参数不 resize）；
   或扫描前把窗口 scale 临时置 1.0、扫描完 `apply_scale(force=True)`；
2. `fit_window_to_model` 返回后用**实测** `renderer.widget.size()` 作 `set_base_fit` 的 canvas（≠请求值 → warning + 重试）；
3. 读 `fit_cache` 时校验键尺寸 == `canvas_for_scale(1.0)`，不匹配就强制重扫；
4. 回归测试：模拟「启动 scale=1.7212 + host 在 fit 期间反复下发同 scale 的 ViewParams」→ 窗口≈290×496 / offset≈(88,372) /
   bbox=scale_bbox(base bbox)；再测 scale=1.0 不变。

**快速验证有无回归（不弹窗）**：`pet/selfcheck.py --fit --fit-per-motion 0.15`（scale=1 路径）+ 重启真实例看窗口是否完整。
> 用户现在机器上运行的是 23:36 启动的实例（运行中缩放正常）；**下次重启前务必确认 D-049 已修或 `pet.scale` 已被重置为 1**。

---

## 5. 待办清单（按优先级）

### P0
- **D-049 启动缩放≠1 的 fit 竞态**（见 §4，先找首脑裁决是否仍要修）。

### P1 · 用户真机补验（首脑§19.3 列出，等用户有空）
1. **单击桌宠 → 约 5s 自然恢复微笑**（D-054 修复点；目前只验证了「无 traceback」）；
2. 动作结束/对话 2–3 轮后：表情不出现「约 10s 后跳变回 idle」；
3. 口型保持 `voice.lip_max_open=0.55`（**不要再改口型行为**，D-053 已回滚）。

### P2 · backlog（等首脑点名再做，别主动扩）
- **多屏 DPI 加固 / 逐窗比例**：S1 建议「逐窗 `GetWindowRect ÷ window.devicePixelRatio` 求窗口物理比例」替代当前单屏假设（`pet/window.py::nativeEvent`、`CanvasCrop`）。
- **`window.py` 与源码 4 处不等价**（`port-notes.md` §4.4）：命中宽限 80ms/12px、96px 边缘余量、`WM_NCCALCSIZE`、电源/解锁重置顶。
- **OBS 录屏兼容**（`WS_EX_APPWINDOW` 切换，B4，v1 不做）。
- C8（head/body 命中分区）**已按 D-031 结案不是 bug**，`pet.hit` 区域名 deferred——**别再花时间**。

---

## 6. 关键代码地图（`app/pet/`）

| 文件 | 职责 / 现有关键机制 |
|---|---|
| `main.py` | 入口；`--renderer live2d|stub`、`--hidden`、`--scale`；`_build_renderer/_build_window/_build_sinks`；**`_schedule_fit`**（base_canvas 并集扫描 + fit_cache + `apply_scale(force)`；D-049 待修点）；`_open_chat_via_double_hit`（D-050 bbox 多候选 + **D-051 react=False**）；`_quit_from_menu`、`_show_hidden`、`--hidden` 屏幕外+opacity0 |
| `window.py` | `PetWindow`（顶层窗口：无边框/置顶/不抢焦点/去圆角）；**`CanvasCrop`**（canvas_size/window_size/offset 三量，D-016/D-023 方案 C）；**D-030 无布局 + `setGeometry(-offset)`**；双穿透（`WM_NCHITTEST`+`WS_EX_TRANSPARENT` 轮询）；**D-032 物理→逻辑像素换算**；拖拽（全局坐标累计）；缩放（Ctrl+滚轮 30ms 合并 + 光标锚点 + `apply_scale`）；右键菜单 4 项（隐藏/聊天窗/退出/缩放重置） |
| `bridge.py` | 总线 ↔ 渲染器；`request_hit(..., *, react=True)`（**D-051**）；lip 重锚/丢帧/计数（D-013）；`_handle_action`（动作前清表情、idle/system **不清**，D-044 首脑代改勿回退）；`_handle_emotion`（只取第一个有效非 default 表情并持久）；`_send_ready` / `_ensure_model_loaded`（模型就绪即应用常态表情） |
| `act.py` | `ActExecutor`：动作 guard token / 硬清 9s / **D-042 hold 末帧** / **D-047 A′ 面部锁 + 眨眼/眼球微动 + hold 上限** / **D-047 C idle01 排队** / 点击分桶；**D-054 表情永久 vs 临时语义**（`_persistent_expression`/`_expression_restore_to`/`math.isfinite`） |
| `render/live2d.py` | `Live2DRenderer`：Qt 生命周期、`prepare_qt()`、`load_model`、`resize`、`motion_union_bbox`（D-016）、`is_opaque`、`get_param`/`clear_params`（D-047）、`set_view`（**D-049 竞态点：scale → widget.resize**） |
| `render/live2d_widget_base.py` 等 | **移植件**（100+ Lua 文件在 `render/third_party` 之外；`pet/third_party/live2d-v2-lua/**` 一律不要改，方案 B 已否决）。D-039 只改过 7 处 `scenePosition→position`，勿回退 |
| `scale.py` | 纯函数：`clamp_scale(0.25–3.0)`、`canvas_for_scale`、`scale_bbox`、滚轮 delta、光标锚点 |
| `bubble.py` | 气泡：**锚顶层 `PetWindow`**（顶层 frameGeometry 才是屏幕坐标）、**可拖动 + `pet.bubble_offset` 持久化 + 双击复位** |
| `window_fx.py` | 整窗动效：**必须作用在顶层窗口**（D-037 连带修复） |
| `selfcheck.py` | 自证/探针：`--report/--profile/--act/--lip/--bubble/--fit/--hitpoints/--canvas-probe/--face-probe/--mouth-probe/--soak/--all`、`--model-path`、离屏/隐藏窗口封装 |
| `third_party/live2d-v2-lua/**` | 移植引擎（LGPL-3.0）**只读** |

---

## 7. 已知坑（踩过的，别再踩）

1. **GL 上下文只初始化一次**：先建 `PetWindow`（渲染控件 `show=False`）→ `window.show()` → 再 `renderer.load_model()`；反过来会上下文重建、Lua draw 崩（`pivot_manager.lua:123`）。
2. **不能用 `QVBoxLayout` 管渲染控件**：布局会盖掉 `setGeometry(-offset)` → 「半个头」（D-030）。
3. **自证不许弹真窗口**：`_show_window_hidden()`（`move(-10000,-10000)` + `setWindowOpacity(0)`）已验证 GL 可用；`WA_DontShowOnScreen` 在 Windows+QOpenGLWidget 不可靠。
4. **解码窗口坐标**：`WM_NCHITTEST.lParam` 是**物理像素**，必须先除 dpr 再 `mapFromGlobal`（D-032 根因，150% 缩放下的整窗穿透）。
5. **`fit_to_model` 的 bbox 必须用「全动作并集」**，且缩放时按 base bbox 比例换算（免 7s 扫描）；`fit_cache` 只存 base_canvas 键。
6. **模型资产改副本**：只放 `app/resources/models_patched/<character>/<costume>/`；`app/resources/models/` 是**符号链接树**，别往里写（会写进原包，D-045）。副本 `idle01.exp.json` 已由首脑还原为空表情（moc 2.1 只认 `params/id/val/calc`）。
7. **不要 commit**；不要动 `host/**`、`shared/**`、`contracts`、`resources/**`、口型行为。
8. 解释器：只用 `D:\mashiro dsh\.venv\Scripts\python.exe`，`workdir=D:\mashiro dsh\app`；不要 `pip install`。
9. Windows 控制台中文易乱码：Python 侧 `PYTHONIOENCODING=utf-8`/`sys.stdout.reconfigure`，PowerShell 读日志用 `-Encoding UTF8`。
10. 已知偶发：`Live2D draw failed: ut_interpolate.lua … attempt to index local 'bq'`（Lua 状态偶然重入，重跑即过；D-032 §4 已记，别当成本轮回归）。

---

## 8. 当前 `git` / 环境 / 配置事实（2026-11-20 12:30）

- HEAD `c49dc32`；工作区 **0 改动**（旧 S2 的 D-051/D-054 均已由首脑提交）。
- `config`：`models.models_dir = D:/mashiro dsh/app/resources/models_patched`、`models.active_character = mashiro`、
  `models.active_costume = casual_winter-2023`、`pet.idle_expression = smile01`、`pet.scale = 2.0026`
  （⚠️ 见 §4：非 1 缩放 + D-049 未修 = 下次重启有 1/4 风险）、`voice.lip_max_open = 0.55`。
- 用户当前实例：23:36 启动的新代码（运行正常，日志在 `app/_data/logs/run-*.log`，UTF-8 直读）。
- 队友：S6e/S3a 等分支各自收工；S2 = 你（新智能体）。
- 旧 S2 会话**已收工**：不要再向它派活；它没有未提交的工作。

---

## 9. 新 S2 第一条回复模板（建议）

```text
已读 HANDOVER-S2.md + directive-S2.md 顶部（最新 D-xxx）+ progress-S2.md 首行/§4。
基线：HEAD <sha>，git status 干净。
我先做：<P0/D-049 裁决后的任务 或 最新 directive>；预计自证命令：<…>。
等你确认/直接开工。
```

---

*本文件由旧 S2 会话在 2026-11-20 12:30 生成；后续状态以 `progress-S2.md` 最新回执 + `directive-S2.md` 顶部为准。*
