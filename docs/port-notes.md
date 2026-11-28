# 移植说明（port-notes）— S2 载体

> **用途**：① 记录「文档说的和实际不一样」的地方；② 将来换引擎（live2d-py / 原生插件）时做 diff 的唯一依据；
> ③ 记录每一个**偏离源码的数值**及其理由。
> 维护者：S2。改动本文件不需要动契约；但任何「改了 BandoriPet 源码行为」的行必须在 §4 留痕。

---

## 1. 事实核对：文档这么说，实际不是（开工前逐条实测）

| # | 文档/交接这么说 | 实测 | 处置 |
|---|---|---|---|
| 1 | `TASKS.md` S2 输入清单：`dig/app-320/third_party\Live2D-v2-Lua\**` | **该目录不存在**；全盘 **0 个 `.ljbc`**。引擎只能取 `dig/upstream/live2d/`（108 个 `.lua` / 595 KB）+ `dig/upstream/{live2d_embed,live2d_moc3_embed,live2d_moc3_pet_embed}.lua` | 已由首脑把 TASKS 该条标作废。落地路径改为 `pet/third_party/live2d-v2-lua/` |
| 2 | `progress-lead.md` E1「环境是空的」 | venv `D:\mashiro dsh\.venv` 已建；`lupa 2.8` + `LuaJIT 2.1.1774896198` + `ffi=table` **已实测通过**；`PySide6/PyOpenGL/Pillow/numpy/zstandard` **仍缺** | 一号风险（lupa 无 LuaJIT）**已解除**；GUI 等装完 |
| 3 | `TASKS.md` 产出：`pet/lip.py`（0.55/0.45 低通 + 180 ms 归零） | 这段逻辑**已经在** `live2d_widget_base._apply_lip_sync()`（源码 1227–1238 行） | `lip.py` 只做「总线 `pet.lip.at` → `set_lip_sync_pose()`」的排程适配，**不重写低通** |
| 4 | v1 只用自带 mashiro | mashiro 58 套**全是 Cubism 2.1**（`model.json` + `data/model.moc` + `.mtn`）；moc3 样机在 `app/resources/models/mana/casual_spring_01/`（50 动作 / 21 表情，`mtn_*_C/_L/_R` + `exp_*`） | moc 完整验收；moc3 只保证「加载 + 播一个动作不崩」，但**命名归一化不降级** |
| 5 | `progress-lead.md` §4：`prompt.json/outfit.json/band.json` 缺 | 四个 json（含 `motion_glossary.json`）都已在 `app/resources/` | 资源缺口已消；S2 不消费它们，仅 `outfit.json` 将来换装用 |
| 6 | （我 S2 自己的误判）`resources/index/` 在但空 | **连目录都不存在**（`Test-Path` = False）。我此前把三条 `Test-Path` 的输出数错了 | **不写任何兼容分支**，首脑已裁决 |

## 2. 移植清单（源 → 目标）

| 源（`dig/`） | 目标（`app/`） | 量 | 改动 |
|---|---|---|---|
| `upstream/live2d/**`（108 `.lua`） | `pet/third_party/live2d-v2-lua/live2d/**` | 595 KB | ✅ **0 处改动**（GLSL 与 GL loader 上游已修好，证据见 §4.1） |
| `upstream/live2d_embed.lua` / `live2d_moc3_embed.lua` / `live2d_moc3_pet_embed.lua` | `pet/third_party/live2d-v2-lua/` | 45.8 KB | 不改 |
| `app-320/live2d_platform_manager_override.lua` | 同上 | 17.4 KB | 不改 |
| `app-320/custom_hit_area_state.lua` | `pet/render/`（与 `lua_hit_area_projection.py` **同目录**，源码按 `__file__` 找） | 3.7 KB | 不改 |
| `app-320/live2d_widget_base.py` | `pet/render/live2d_widget_base.py` | 1346 行 | 见 §4.2（6 个 seam） |
| `app-320/qt_gl.py` | `pet/render/qt_gl.py` | 244 行 | 不改（依赖 PyOpenGL） |
| `app-320/live2d_lua_adapter_base.py` | `pet/render/live2d_lua_adapter_base.py` | 879 行 | 见 §4.2 |
| `app-320/live2d_lua_adapter.py` | `pet/render/live2d_lua_adapter.py` | 145 行 | 不改 |
| `app-320/live2d_lua_adapter_moc.py` | 同 | 63 行 | 不改 |
| `app-320/live2d_lua_adapter_moc3.py` | 同 | 180 行 | 不改 |
| `app-320/live2d_widget.py` / `live2d_widget_moc3.py` | 同 | 26 + 91 行 | 不改 |
| `app-320/live2d_surface_format.py` / `live2d_quality.py` / `live2d_lua_source_patch.py` | 同 | 15 / 39 / 24 行 | 不改 |
| `app-320/lua_hit_area_projection.py` | 同 | 105 行 | 不改（`.lua` 同目录即可） |
| `app-320/live2d_click_actions.py` | `pet/live2d_click_actions.py`（点击分桶常量，`act.py` 用） | 142 行 | 不改 |
| `app-320/platform_patch.py` | `pet/render/platform_patch.py` | 13 行 | ✅ 不改（零依赖，只是纹理质量的一个全局开关） |
| `app-320/zst_model_archive.py` | `pet/render/zst_model_archive.py` | 395 行 | ✅ 不改（只依赖标准库 + `zstandard`，`.zst` 虚拟 FS 与缓存全在里面 —— **比我自己写 shim 更忠实**） |
| `app-320/gpu_acceleration.py` | `pet/render/gpu_acceleration.py` | 101 行 | ✅ 不改（只 import `os`/`sys`） |

**同目录下的新写文件**（不是移植件，改动不计入 BandoriPet 的 diff）：

| 文件 | 行数 | 作用 |
|---|---|---|
| `pet/render/__init__.py` | 25 | 说明「两类文件、两种导入方式」；**无副作用**（不插 sys.path、不 import PySide6） |
| `pet/render/protocol.py` | 130 | `Renderer` 协议 + `ViewParams`/`ModelLoadResult`/`RendererState`（TASKS 要求的接口化层） |
| `pet/render/stub.py` | 140 | 骨架期 `Renderer` 实现（记录调用 + 线程 id，参数越界即抛） |
| `pet/render/pet_compat.py` | 68 → 110 | 见 §4.2 S1/S2；新增 `model_roots()`（模型白名单，配 seam S4） |
| `pet/render/live2d.py` | 260 | **M1-2**：`Live2DRenderer` —— `Renderer` 协议的唯一真实实现（封装 `live2d_widget_base` + Lua 桥；`prepare_qt()` 必须在 QApplication 之前） |
| `pet/bubble.py` | 210 | **M1-5 新增件**：BandoriPet **没有**气泡。跟随 pet 窗口、`ttl` 淡出、`mode=append`、`WA_TransparentForMouseEvents`（不吃点击） |
| `pet/window_fx.py` | 200 | **M1-5**：整窗动效，参数逐条照抄 `pet_window.py:4548-4617`（落表见 §3），曲线 `OutCubic` |
| `pet/act.py` | 380 | **M1-4**：执行器（guard token / 9 s 硬清 / 3.2 s 轮询 / 表情 5 s / 点击分桶）。源码 `pet_window.py` 分散在 2718–3530、4820–5115 两段，逻辑照搬、剥掉插件桥与多开 |

**不搬**：`process_utils`、`platform_patch`、`i18n_manager`、多开 `PEER_POS`/`LAYER_ORDER`、托盘、径向菜单、`plugin_system`、`chat_window`、像素模式（本轮不做）。

## 3. 参数表：我们的值 / 源码值 / 为什么

> 规则：**参数以源码为准**，凡偏离必在此留痕。源码值均标注 `pet_window.py` / `live2d_widget_base.py` 行号。

| 参数 | 源码值 | 我们的值 | 为什么 |
|---|---|---|---|
| 动作硬清（防卡死） | `9000` ms（`pet_window.py:3459`） | **9000 ms** | 照抄。动作不回调 `IsMotionFinished` 时唯一兜底 |
| 起轮询判完成 | `3200` ms（`:3460`） | **3200 ms** | 照抄 |
| 轮询间隔 | `500` ms（`:5037`） | **500 ms** | 照抄 |
| 硬清后起 idle | `50` ms（`:5020`） | **50 ms** | 照抄（等 `ClearMotions` 落地） |
| 点击动作后二次设表情 | `80` ms（`:3458`） | **80 ms** | 照抄：等动作首帧把参数重置完再压表情 |
| 表情保持 | `5.0` s 单调时钟 + `5000` ms 定时器（`:3480`、`:3483`） | **`hold_ms` 优先，缺省 5000 ms** | 契约 `pet.expression.hold_ms` 允许 host 指定；无则回落源码值 |
| 表情恢复轮询上限 | `min(remaining, 1000)` ms（`:5087`） | **1000 ms** | 照抄 |
| 口型低通 | `0.55` / `0.45`（`live2d_widget_base.py:1231-1232`） | **不变** | 已在 widget 内，不重写 |
| 口型归零 | 无新值 `180` ms（`widget:1229`） | **180 ms** | 契约 §2.5 已写死 |
| 口型最大张口 | `0.55`（`widget:13`） | **0.55** | 照抄（等于 viseme `aa` 的 open，防穿模） |
| **口型丢帧阈值** | **源码无** | **120 ms** | 契约 v2 §2.5 新增：落后超 120 ms 的帧直接丢、不补播 |
| 命中 alpha 阈值 | `8`（`widget:12`） | **8** | 照抄 |
| 命中迟滞 | `120` ms / `12` px（`widget:14-15`） | **不变** | 照抄（防发丝空隙导致点击丢失） |
| 连续绘制失败熔断 | `3` 次（`widget:16`） | **3** | 照抄 |
| 有效帧率 | `clamp(fps,10,240)`；vsync 且 `24≤刷新率≤360` → `min(fps, max(24, round(refresh)))`（`widget:556-569`） | **不变** | 照抄 |
| 精确/粗糙定时器切换 | `fps>75 或口型活跃或跟眼` → `PreciseTimer`（`widget:574-585`） | **不变** | 照抄（省电且不抖） |
| 点击分区阈值 | Y `<0.38` 头 / `>0.64` 下体；X `<0.38` 左 / `>0.62` 右 | **不变** | 照抄（`live2d_click_actions.py:128-137`） |
| 预热等待重试 | `LIVE2D_PREWARM_WAIT_MS = 25`（`pet_window.py:252`） | **不移植** | 预热是我们自己的动作缓存策略；v1 不做 `PreloadMotionGroup` 预热，直接 `StartMotion` |
| idle 判定 | `startswith("idle")` 或含 `_idle`/`-idle`（`:5073-5075`） | **不变** | 照抄，另加 moc3 的 `mtn_idle*` |
| idle 优先级 | `FORCE` + `loop=True`（`:5058`、`:5064`） | **不变** | 照抄 |
| 窗口动效幅值/时长 | shake/hop/wobble/settle/forward/back 见报告 §2.13 | **不变** | 照抄（`OutCubic`） |

> **口型归零有两条，故意保留、互不冲突**（D-008 要求写清，否则将来是幽灵行为）：
> ① **移植件内**：`live2d_widget_base._apply_lip_sync()`，180 ms 没有新值就把目标清零，
>    并用 `0.55/0.45` 低通逐帧逼近 —— 这是「渲染侧」的兜底，兜的是 GL 线程掉帧；
> ② **bridge 内**：`PetBridge._tick_lip()`，180 ms 没有新帧就主动发一次 `set_lip(0,0)` ——
>    这是「协议侧」的兜底，兜的是总线丢包 / 上层忘了发停止帧，也保证换掉移植件后
>    这条契约语义仍然成立（`Renderer` 协议里 `set_lip` 是唯一口型入口）。
> 两条都触发时只是多写一次 0，**不会打架**，也不会让嘴抖（低通对 0 输入的输出仍是 0）。

## 4. 我们改了哪些行

### 4.1 Lua 引擎（fork 进 `pet/third_party/`）—— 实测 **0 行改动**

原计划（照 BandoriPet 做法）要改 2 处，落地时逐条核对 upstream HEAD，**两处都已不需要改**：

| # | 原补丁 | 核对结果 | 结论 |
|---|---|---|---|
| L1 | GLSL：`precision mediump float;` 包 `#ifdef GL_ES` | upstream **已经包好**：`live2d/core/graphics/draw_param_opengl.lua:443-445` / `:491-493`、`live2d/cubism3/opengl_renderer.lua:54-56` | ✅ 不改 |
| L2 | GL loader：补 `PFNGL*PROC` typedef + `loadCoreFromHostContext()` | upstream 已有完整 GL 1.1 原型：`live2d/gl_loader.lua:65-97` | ✅ 不改（细节与残留风险见下） |

**为什么 BandoriPet 要补，我们不用**：它随包发的是 `.ljbc`（较老的引擎快照），我们是 upstream 当前 HEAD（`c46c254`）。

**残留风险（已知、无害、留待 bring-up 验证）**：`live2d_lua_adapter_base._patch_lua_gl_loader()` 仍会被调用，其中
- typedef 插入分支因 marker（`*PFNGLGENERATEMIPMAPPROC`）在 upstream 搜不到而**静默跳过**；
- `loadCoreFromHostContext()` 的插入分支会执行（`ensureExtensions` marker 存在），它引用的 `PFNGLCLEARPROC` 等类型不存在 → 17 个 `pcall(loadGL, …)` 全部静默失败。

功能上不影响（上游自己已定义核心函数），但**如果 bring-up 出现 GL 调用失败，第一嫌疑就是这里**。处置方案（二选一，等有 GL 环境再定）：
① 把该分支改成「marker 不匹配就跳过 + 一行 warning」；② 按 upstream 实际 marker 重写 typedef 注入。

> 结论：`pet/third_party/live2d-v2-lua/` 保持 **0 diff**，将来换引擎时 `git diff` 一眼可见全部改动。

### 4.2 Python 接缝（seam）替换 —— 实际只有 **3 处**

落地后发现比预估少得多：`platform_patch`（13 行）/ `zst_model_archive`（395 行）/ `gpu_acceleration`（101 行）
都是**零业务依赖**的小文件，整搬即可，不需要替换。

| # | 源码依赖 | 出现处（落地文件） | 替换成 | 状态 |
|---|---|---|---|---|
| S1 | `process_utils.app_base_dir()` / `app_data_dir()` | `pet/render/live2d_lua_adapter_base.py:13`（import）、`:22-36`（常量块） | `pet/render/pet_compat.py`（新写 68 行） | ✅ |
| S2 | `process_utils.interaction_trace()` | `pet/render/live2d_widget_base.py:8`（import）；调用点在 `mousePressEvent` 等多处，**函数体不改** | 同上 `pet_compat.interaction_trace()`，行为与源码逐字一致（同一环境变量 `BANDORI_PET_INTERACTION_TRACE`） | ✅ |
| S3 | `BASE_DIR` / `LIVE2D_LUA_DIR` / `MODELS_DIR` 三个常量 | `pet/render/live2d_lua_adapter_base.py:13`、`:22-36` | `BASE_DIR = pet/third_party/live2d-v2-lua`（同时是扁平 lua 模块根、`package.path` 根、懒加载 searcher 根）；`MODELS_DIR = app/resources/models` | ✅ |
| S4 | `_safe_model_file_path()` 的模型目录白名单 | `pet/render/live2d_lua_adapter_base.py:321-332` | 原：`{MODELS_DIR, MODELS_DIR_USER}` → 现：再并上 `pet_compat.model_roots()`（配置里的 `models_dir` + `app/resources/models` + `app/_data/models`）。**不放宽成任意路径**，白名单语义保留 | ✅ 2026-11-16（D-009 触发：`models_dir` 改到 `app/` 之外，不加这条真渲染器一加载就抛 `ValueError`） |
| — | `wayland.input_region` | `live2d_widget_base.py:1190`（**函数内惰性 import**） | 不改；Windows 分支不触发 | ✅ 无需改 |
| — | 扁平 import（`from qt_gl import gl` 等） | 全部 15 个移植件 | **移植件不包化**：调用方（`pet/main.py`、将来的 `bandori.py`）自己把 `pet/render` 插进 `sys.path`，保持与源码一致的扁平模块名（diff 最小）。`pet/render/__init__.py` 只写文档、**不产生副作用**；新写模块（`protocol`/`stub`/`modelinfo`）走正常包导入 `from pet.render.xxx import` | ✅ 约定 |

> 副作用（必须记住）：`_safe_model_file_path()` 要求模型路径必须在白名单目录内，
> 否则抛 `ValueError("outside models directories")`。这条**在 D-009 之后从「隐患」变成了「必踩」**：
> 配置把 `models_dir` 改到 `D:/mashiro dsh/dig/models`（在 `app/` 之外），原白名单只有
> `app/resources/models` + `app/_data/models` → 真渲染器第一次 `load_model` 就会抛。
> 所以补了 seam **S4**（`model_roots()` 求并集）。另外 `resources/models/mashiro` 是 junction，
> `.resolve()` 会落到 `dig/models/mashiro`，junction 参与白名单检查时行为「能过但脆」——统一按绝对路径传参，别依赖 junction。

## 4.3 裁窗（D-016）：三个量解耦 + 已知代价

裁窗**不改模型的 layout/scale**，只把「窗口」做小：

| 量 | 取值 | 谁用 |
|---|---|---|
| `canvas_size` | 固定 400×500 × `pet.scale`（**永远不随窗口变**） | `Resize()` / `ResizeRenderer()` / 命中区投影 / alpha 采样 |
| `window_size` | 可见包围盒（**动作并集**）+ `fit_margin_px`（默认 8） | Qt 窗口 / 穿透区域 / 气泡锚点 / `window_fx` |
| `crop_offset` | 包围盒左上 − margin | **窗口坐标 ↔ 画布坐标**的唯一换算入口（`CanvasCrop.window_to_canvas / canvas_to_window`） |

**实现方式与我们偏离 D-016 字面的地方**：D-016 建议「渲染进 canvas 尺寸的 FBO，再 blit 子矩形」。
我们改成**「控件保持 canvas 尺寸钉死 + 窗口更小 + 控件按 `-offset` 平移」**，由 Qt 合成器完成裁剪。
等价于「画布 + blit 子矩形」，但**不需要动移植件的 `paintGL`**（T1 纪律：不重写已移植的绘制算法；
那段 paintGL 里还有 SSAA FBO / 裁剪蒙版 / 口型提交，重写的风险远大于收益）。
已验证等价性：`--fit` 里「可见模型行数」是把**画布 framebuffer 按窗口矩形裁掉**再数的，
裁剪前后都是 413 行（同一帧），说明窗口没有切掉任何模型像素。

**三处换算（漏一处就是「点歪」/「气泡飘」）**：
1. 命中区投影：`renderer.hit_test()` 收的是**画布坐标**，`PetWindow.hit_area_at()` 负责 `window → canvas`；
2. `_read_alpha_at` / alpha 采样：同样吃画布坐标（移植件内部一致，我们只在入口换算）；
3. 气泡 / `window_fx` 锚点：都挂在**窗口**上（`frameGeometry`），所以用窗口坐标——这是刻意的，不参与裁剪换算。

**已知代价（照 D-016 要求写进来）**：包围盒按「idle 首帧 + 每个代表动作抽样」求并集
（`--fit-per-motion` 默认 0.3 s/动作，`--all` 用 0.35 s）。实测 `casual_winter-2023` 里
`serious01/serious02` 比 idle 宽 4 px，并集已经把这条算进去了；
但**抽样没覆盖到的极端帧**（例如某动作只在第 0.8 s 张开双臂）仍可能被窗口切掉一点。
处置：`pet.fit_margin_px` 调大即可（默认 8 px 已含余量），不必改代码。

## 4.4 `window.py` 对照（D-019）：我们的实现 vs 源码

> 定性：`window.py` **是移植 + 少量新写**（不是凭空造轮子），但之前没标清楚。逐条列如下。
> 源码行号都指 `dig/app-320/pet_window.py`（另注明者除外）。

| 我们的实现 | 源码位置 | 是否等价 | 说明 / 为什么 |
|---|---|---|---|
| 穿透①：`nativeEvent` 里 `WM_NCHITTEST` → `HTTRANSPARENT` | `:1033-1036` | ✅ 等价 | 返回约定同样是 `(True, HTTRANSPARENT)`；坐标解 `lParam` 高低字并做符号扩展，与源码 `_global_pos_from_lparam` 同法 |
| 穿透②：`WS_EX_TRANSPARENT` 轮询 | `:244` / `:538-541` / `:1584-1589` | ⚠️ **间隔等价，行为不等价** | 间隔 **16 ms**（源码 `MOUSE_PASSTHROUGH_INTERVAL_MS = 16`，两边一致）。但源码另有三个我们**没做**的旋钮：`MOUSE_PASSTHROUGH_EDGE_MARGIN = 96`（边缘余量）、`MOUSE_PASSTHROUGH_HIT_GRACE_SECONDS = 0.08` + `HIT_GRACE_DISTANCE = 12`（命中宽限，防光标在发梢/边缘抖动时反复闪穿）。**影响**：模型边缘 1–2 px 处快速移动鼠标时，可能出现「穿/不穿」抖动。不是硬 bug，但体验上会被用户看到 |
| `WM_NCCALCSIZE` → `(True, 0)` | `:1031-1032` | ❌ **缺** | 我们没处理这条。`FramelessWindowHint` 通常已经去掉了非客户区；若某些主题下出现 1 px 边框/阴影，就是这条没接 |
| 休眠/解锁/换分辨率后**重新置顶** | `:1037-1050`（POWERBROADCAST / WTSSESSION_UNLOCK / DISPLAYCHANGE） | ❌ **缺** | 我们没做。**影响**：唤醒或解锁后 pet 可能被别的置顶窗口盖住。M1-6 补 |
| `WS_EX_LAYERED` 组合 | 源码**没有**（全仓 0 命中） | ✅ 等价（两边都不加） | 与报告 §2.6 一致：Qt 的 `WA_TranslucentBackground` 已经让它成为分层窗口，再自己加会破坏 backing store |
| `WS_EX_NOACTIVATE` + `WS_EX_TOOLWINDOW` | `:1226-1229` | ✅ 等价 | 我们在 `showEvent` 里 `GetWindowLongPtrW` / `SetWindowLongPtrW(GWL_EXSTYLE)` 合位，语义相同 |
| `WS_EX_APPWINDOW`（OBS 捕获兼容） | `:110` 及分支 | ➖ 不做 | 我们不做 OBS 窗口捕获，不加这个反而更干净（少一个任务栏图标） |
| DWM 去 Win11 圆角 | **`win32_dwm.py:8/10/91`**（不在 `pet_window.py`） | ✅ 等价（移植） | `DWMWA_WINDOW_CORNER_PREFERENCE=33` / `DWMWCP_DONOTROUND=1`，我们用 ctypes 直接调同一个 API。**更正**：我之前在 progress 里把它写成「我们新增」，是错的——源码有，只是放在另一个文件 |
| 拖拽 + DPI 重锚 | `:5525-5536`（`screenChanged` → 下一轮刷新 DPR；`_drag_anchor_ratio` + `_drag_anchor_refresh_timer`） | ⚠️ **思路不同，单屏等价** | 源码用「相对锚点比例 + 屏幕变化后重锚」；我们用 **按下时的全局坐标 + 鼠标位移**（正是 D-018 给的公式 `new_origin = global_cursor − press_offset`）。单屏 150% 下两者位置误差都 ≤1 px；跨屏时源码那套是为 DPR 变化准备的重锚，我们没做 → 跨屏 **pending**（本机单屏，不伪证） |
| 多屏夹取 | `:4640 _constrained_emotion_point`、`:5568/:5583`（`availableGeometry`） | ✅ 近似等价 | 都按 `availableGeometry` 夹；源码允许「只露 32 px」，我们的 `_constrain` 也是 32 px 保底 |
| 轮询定时器类型 | `:539` `PreciseTimer` | ⚠️ 小差异 | 我们用普通 `QTimer(16ms)`，没显式设 Precise。16 ms 粒度下差异可忽略，但严格说不是等价 |

**结论（按 D-019 的判定标准）**：

- **等价 / 合理地移植**：穿透①、style 组合（含 DWM，实为移植）、多屏夹取；
- **不等价但本轮不动代码**（D-020 明确「只补文档」）：命中宽限（80 ms/12 px）与 96 px 边缘余量、`WM_NCCALCSIZE`、电源/解锁重置顶、`PreciseTimer`；
- 建议补的顺序：**命中宽限 → 重置顶 → NCCALCSIZE**（前两条用户能感觉到，第三条多数环境看不到）。

## 4.5 为什么「照搬」还会出 bug：布局覆盖手工摆放（D-030）

源版窗口尺寸**恒等于**画布（400×500），`QStackedLayout` 摆出来的几何天然正确；
**C3 让「窗口 ≠ 画布」之后**，才第一次需要「手工负偏移摆放」：

```python
widget.setGeometry(-offset_x, -offset_y, canvas_w, canvas_h)   # 窗口显示画布的哪个子矩形
```

但 Qt 的**布局独占子控件几何**：`QVBoxLayout.addWidget(widget)` 之后，`show` / `resize` /
`updateGeometry` 任一触发，布局就把 widget 摆回它算的位置 `(0,0)` —— `setGeometry/move` 被**无声覆盖**。
后果正是用户看到的「只有半个头」：175×295 的窗口显示的是画布左上角 `(0,0)-(175,295)`。

**结论**：无布局时 child 位置完全由 `setGeometry` 决定 → `widget.setParent(self)` + 一次 `setGeometry`。
之前担心「无布局会把没有 sizeHint 的 GL 控件压成 0×0」**不成立**：`setGeometry` 同时给位置和尺寸。

**要带进 checklist 的一句话**：*照搬只保证照搬的部分对；新增一层（窗口≠画布）引入新前提，
就必须重新对照 Qt 的语义（这里是「布局 vs 手工几何」）。*

## 5. 已知坑（来自源码与实测）

1. **`lupa.LuaRuntime()` 默认无 `ffi`** —— 必须 `from lupa.luajit21 import LuaRuntime`（已实测：默认运行时报 `module 'ffi' not found`）。
2. `LuaRuntime(..., encoding=None)` 才能直接传 bytes；`lua_hit_area_projection.py` 用的是**默认 encoding**（返回 str），两者不能混，各建各的 runtime。
3. `SetParameterValue` 是**延迟生效**的（入队，`Draw()` 时统一提交）—— 改了没反应先看有没有紧跟一次 `Draw()`。
4. QSurfaceFormat 必须在创建任何 `QOpenGLWidget` **之前**设默认格式（否则不透明 / 缺模板缓冲 → 裁剪破面）。
5. `HTTRANSPARENT` 只对**同线程**窗口生效；跨进程必须 `WS_EX_TRANSPARENT` 轮询，两套都要。
6. 不要自己加 `WS_EX_LAYERED`（Qt 的 `WA_TranslucentBackground` 已管理），会破坏 backing store。
7. 高 DPI：alpha 采样坐标先乘 `devicePixelRatio`，屏幕坐标用 `mapFromGlobal`。
8. `resources/models/mashiro` 是 **junction**，不许写死路径（打包会炸）。
9. **`QOpenGLWidget` 先 `show()` 再 `setParent()` 会重建 GL 上下文** → Lua 直接崩在
   `pivot_manager.lua:123`；正确顺序是「控件不 show → 装进宿主窗口 → 窗口 show」（GL 只建一次）。
10. **`QVBoxLayout` 会把没有 sizeHint 的 GL 控件压成 0×0** → `initializeGL` 永不触发，
    表现为「OpenGL 初始化超时」；宿主窗口必须显式 `setFixedSize` 保尺寸。
11. 证据日志被 `*> 文件` 重定向时 stdout 是**块缓冲**：进度行会拖到进程退出才落盘
    （以为没在跑）→ `selfcheck` 里已 `reconfigure(line_buffering=True)`。

## 6. 许可

- 载体层移植自 **HELPMEEADICE/BANDORI-PET-REV（GPL-3.0）**
- 引擎 **Live2D-v2-Lua（LGPL-3.0）**
- 仓库根 `LICENSE`(GPL-3.0) + `NOTICE.md` 由首脑维护；**我们不在这里改根 NOTICE**，只在 `pet/third_party/live2d-v2-lua/README.md` 写明来源与改动。
- 模型/贴图/语音版权属 BanG Dream! 版权方：**不分发模型资源**。
