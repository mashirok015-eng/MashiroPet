# analysis-click-s2.md — 「点击 → 动作/表情反馈」链路梳理（D-058，**只分析、未改 `pet/**` 代码**）

> **作者**：S2（`s2-carrier`）· 观察时刻 **@ 2026-11-20 13:19** · 基线 HEAD `d15984e`（工作区含首脑 3 处 docs 改动）。
> **依据**：
> 1. 真机日志 `app/_data/logs/console-20261120-125826.log`（用户 12:58:26 重启的**新代码**实例）；
> 2. **离屏只读探针**（`Live2DRenderer offscreen`，无可见窗口、不重启用户实例）：`app/pet/` 代码未改，探针脚本临时放 `app/.s2-tmp/`（gitignored）跑完已删；
> 3. `dig/app-320/`（BandoriPet v3.2.0 **Python 原版**，S1 指定基线）与 `dig/app-source/native/pet_backend/`（**LITE 重构版**）源码 —— 全部**先 grep 确认符号存在**再引用（行号见 §6/§9）。
> **本轮边界**：只写本文档 + `progress-S2.md`；不改 `pet/**`、不 commit、不重启用户实例、不弹真窗。

---

## 0. 结论摘要（给 Lead / S1 先看）

| # | 问题 | 结论（一句话） | 证据 |
|---|---|---|---|
| **1** | 每次单击都变 `kime` 表情 | **主修方向确认（Lead 线索 1 成立）**：`pet/act.py:410` 把 `click_motion_auto_buckets(region)` 解包成 `(motion_tags, expression_tags)` —— 但原版**两张桶都是 motion**；`kime` 来自第二张 motion 桶，被我们当表情挑中。**expression 原版只来自配置，默认空**（S1 @13:18 §追问1）；我们**完全没有配置层**（grep `click_motion_actions/poke_motion` 在 `pet/**`、`shared/**`、`config.json` 全 0 命中），所以这个 `kime` **只能**来自 act 层误读。 | §5、§6 |
| **2** | region 恒 `head` | **S1 的两个猜测都不成立**：实测 `area='body'`（不是 `head`，head 命中盒**结构不可达**）、`area_bounds` 是 **body 盒投影值**（不是 None/整窗）。真机 11 点按**原版 Python 同一公式**（hit-area bounds 归一化）算出来**也是 head**（y_ratio 0.188–0.366 < 0.38）。只有改成 **LITE 的 content-bounds 归一化**，才会出现 upper_body_*（11 点里 3 点）。 | §2、§4 |
| **3** | 「动作名带角色前缀导致 bucket 落空 → 恒 surprised」 | **对当前 mashiro 资产不成立**：动作名是裸名（`_current_motion_names()` 前 10 个已打印），每个 bucket tag 都能解析（head bucket1: `surprised→surprised01, smile→smile0x`）；`find_motion()` **已实现**原版三种匹配（直名/角色前缀/分隔符正则）+ thinking 别名 + `random.choice`。**恒 surprised 的真正原因**是 `_pick_available()` 取**第一个可用 tag**（不是 random），与 tag 解析无关。 | §2、§5 |
| **4** | Lead 线索 2：坐标空间是否 window/canvas 混用 | **没有混用，坐标正确、未越界**。该实例 `pet.scale=2.0026` → 点击时画布 **801×1001**（日志第 3/16/19/22 行），`x=294,y=567` 在画布内；且 `area='body'` 只能由画布坐标命中得出（窗口坐标 `(190,133)` 会 hit 不到 → 日志会是「pet.hit 未发送」）。「400×500 / y 超界」来自 fit 内部的**基础画布临时 resize 行**（日志第 17 行），不是点击时状态。 | §1、§4.1 |
| **5** | 隐藏的第二个真实退化 | **40% 的模型不透明像素 `hit_area_name_at()==""` → 整次点击被丢弃**（`pet/bridge.py:632-636` 直接 return：不发 `pet.hit`、不播反应）。原版这些点击照样触发动作（`area_name` 允许为空）。这是「有的地方点了没反应」的根因，且**与 region 恒 head 是两个独立 bug**。 | §2 网格、§4.4 |

> **修复优先级建议**（供 D-059 派工）：① 动作选择（两张 **motion** 桶顺序试 + `random.choice` + 非 idle 兜底）② 去掉点击自动表情 ③ 点击资格改用 alpha 命中、不再用 `hit_area_name_at` 丢弃 ④ region 归一化基准（原版 Python hit-area bounds vs LITE content bounds，需拍板）⑤ 双击 poke 反馈（backlog）。

---

## 1. 真机证据（原样摘录，`console-20261120-125826.log`）

**启动/画布/缩放（决定坐标空间的关键 7 行）**

```text
12:58:28,059 INFO    pet          renderer: Live2DRenderer 801x1001                       ← 启动画布就按 scale 建
12:58:28,932 INFO    pet.bridge   view applied: ViewParams(scale=2.0026, ...)             ← host 重放视图
12:58:29,131 INFO    pet.window   fit_to_model(union=True): canvas 400x500（不变）/ 窗口 801x1001 → 175x295   ← fit 内部基础画布（临时）
12:58:29,132 INFO    pet          fit_to_model 完成: 窗口 (801,1001) → (175,295)，画布 (400,500)（实测 (400,500)）
12:58:29,212 INFO    pet.window   fit_to_model(union=True): canvas 801x1001（不变）/ 窗口 175x295 → 335x575
12:58:29,221 INFO    pet         缩放已保存: pet.scale=2.0026
12:58:29,221 INFO    pet.window   scale=2.003 canvas=801x1001（400x500）/ 窗口 335x575 / offset=(104,434) / bbox=(112,442,431,1001)
```

→ **点击发生时画布 = 801×1001，窗口 335×575，offset=(104,434)，pet.scale=2.0026**。日志里唯一出现过的 400×500 是第 17 行 fit 内部「基础画布扫描」的临时 resize，**不是点击时的画布**。

**11 次单击（原样，全部同一结果）**

```text
12:58:30,544 pet.act  click x=287 y=583 area='body' -> region=head motion='surprised' expression='kime'
12:58:31,961 pet.act  click x=289 y=580 area='body' -> region=head motion='surprised' expression='kime'
12:58:33,044 pet.act  click x=291 y=557 area='body' -> region=head motion='surprised' expression='kime'
12:58:34,073 pet.act  click x=294 y=567 area='body' -> region=head motion='surprised' expression='kime'
12:58:38,714 pet.act  click x=269 y=742 area='body' -> region=head motion='surprised' expression='kime'
12:58:39,762 pet.act  click x=295 y=587 area='body' -> region=head motion='surprised' expression='kime'
12:58:46,617 pet.act  click x=285 y=569 area='body' -> region=head motion='surprised' expression='kime'
12:58:47,700 pet.act  click x=267 y=733 area='body' -> region=head motion='surprised' expression='kime'
12:58:55,090 pet.act  click x=333 y=583 area='body' -> region=head motion='surprised' expression='kime'
12:58:55,591 pet.act  click x=299 y=578 area='body' -> region=head motion='surprised' expression='kime'
13:01:27,119 pet.act  click x=272 y=753 area='body' -> region=head motion='surprised' expression='kime'
```

以及每次点击后：`expression 'kime' -> 'kime01' hold=5000ms token=N（到期恢复 'smile01'）`；
D-056 新行为正常：动作播完 `motion finished token=N -> 回 idle` + `idle motion: 'idle01'`（**点击动作不再 hold 末帧**），5s 后 `临时表情结束 → 恢复持久表情 'smile01'`。**即 D-056 修的两件事没有回归，本轮 bug 是点击选择逻辑本身。**

---

## 2. 离屏只读探针（原样输出；不改代码、无可见窗口）

> 复现方式见 §9-B。探针 = 真 `Live2DRenderer`（offscreen）+ 真 `load_model` + 真 `hit_area_*`，与真机同一模型/同一画布尺寸。

### 2.1 hit-area 盒、可见模型盒、阈值（canvas=801×1001，scale=2.0026）

```text
canvas(viewport)=801x1001  load_ok=True
body bounds (min_x,max_x,min_y,max_y) = (250.35, 500.6, 350.3499999999999, 1451.45)
head bounds (min_x,max_x,min_y,max_y) = (275.375, 901.0000000000001, 375.37499999999994, 400.4)
hit_area union_bounds                 = (250.35, 901.0000000000001, 350.3499999999999, 1451.45)
visible model bbox (alpha)            = (114, 443, 422, 1001)

现行 head 阈值 y = min_y + 0.38*(max_y-min_y) = 768.8（canvas 坐标）；可见模型 y 范围 443..1001
现行 lower_body 阈值 y = 1055.1（> canvas 高度 1001 → lower_body* 永远到不了）
```

对照 **scale=1.0（canvas 400×500，把真机同一物理点除以 2.0026）**：`body bounds=(125.0,250.0,175.0,725.0)`、`head bounds=(137.5,450.0,187.5,200.0)`，**归一化比例完全相同**（bounds 与坐标同倍缩放）。

### 2.2 真机 11 点逐点（现行 region = 原版 Python 同公式；LITE = content-bounds 归一化）

```text
  ( 287, 583) area='body' x_ratio=0.146 y_ratio=0.211 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.211)
  ( 289, 580) area='body' x_ratio=0.154 y_ratio=0.209 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.208)
  ( 291, 557) area='body' x_ratio=0.162 y_ratio=0.188 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.188)
  ( 294, 567) area='body' x_ratio=0.174 y_ratio=0.197 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.197)
  ( 269, 742) area='body' x_ratio=0.075 y_ratio=0.356 | 现行/原版Python region=head | LITE region=upper_body_center (原版400x500 y_ratio=0.355)
  ( 295, 587) area='body' x_ratio=0.178 y_ratio=0.215 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.215)
  ( 285, 569) area='body' x_ratio=0.138 y_ratio=0.199 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.198)
  ( 267, 733) area='body' x_ratio=0.067 y_ratio=0.348 | 现行/原版Python region=head | LITE region=upper_body_center (原版400x500 y_ratio=0.347)
  ( 333, 583) area='body' x_ratio=0.330 y_ratio=0.211 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.211)
  ( 299, 578) area='body' x_ratio=0.194 y_ratio=0.207 | 现行/原版Python region=head | LITE region=head             (原版400x500 y_ratio=0.207)
  ( 272, 753) area='body' x_ratio=0.087 y_ratio=0.366 | 现行/原版Python region=head | LITE region=upper_body_center (原版400x500 y_ratio=0.365)
```

> **重要**：这 11 点**按原版 Python 的 `click_motion_region_for_point`（hit-area bounds 归一化）也是 head** —— 用户点的是脸部/胸口（窗口坐标 y≈123–319 / 窗口高 575）。**region=head 本身不是移植错误**；按 LITE 的 content-bounds 归一化才有 3 点落 upper_body_center。真正让用户觉得「退化」的是 **region 之后的选择逻辑**（§5）。

### 2.3 可见模型不透明像素网格（40×40 采样，实测不透明 1032 点）

```text
-- 可见模型不透明像素网格（40x40，实测不透明 1032 个）--
  现行: area='' 被丢弃 = 414/1032 (40%)
  现行 region 分布 : {"(dropped:area='')": 414, 'head': 315, 'upper_body_left': 204, 'upper_body_center': 90, 'upper_body_right': 9}
  LITE region 分布 : {'lower_body_left': 177, 'upper_body_left': 91, 'head': 284, 'upper_body_center': 90, 'lower_body_center': 126, 'upper_body_right': 89, 'lower_body_right': 175}
```

### 2.4 bucket tag 解析 + 原版 random.choice 分布（模型 = mashiro/casual_winter-2023）

```text
character='mashiro'  motions=33
_current_motion_names() 前 10 个: ['angry01', 'bye01', 'cry01', 'idle01', 'kandou01', 'kime01', 'nf01', 'nf02', 'nf03', 'nf04']

== 每个 bucket tag 的解析结果（等价原版 _resolve_motion_tag）==
  head               bucket1: {'surprised': 'surprised01', 'shame': None, 'pui': None, 'smile': 'smile02'}
  head               bucket2: {'kandou': 'kandou01', 'kime': 'kime01', 'nf': 'nf01'}
  upper_body_left    bucket1: {'nf_left': 'nf_left01', 'nnf_left': 'nnf_left01'}
  upper_body_left    bucket2: {'shame': None, 'surprised': 'surprised01', 'smile': 'smile01'}
  upper_body_center  bucket1: {'smile': 'smile02', 'kime': 'kime01', 'surprised': 'surprised01', 'shame': None}
  upper_body_center  bucket2: {'angry': 'angry01', 'pui': None, 'nf': 'nf01'}
  upper_body_right   bucket1: {'nf_right': 'nf_right01', 'nnf_right': 'nnf_right01'}
  lower_body_left    bucket1: {'nf_left': 'nf_left01', 'nnf_left': 'nnf_left01'}
  lower_body_left    bucket2: {'surprised': 'surprised01', 'sad': 'sad01', 'smile': 'smile03'}
  lower_body_center  bucket1: {'shame': None, 'surprised': 'surprised01', 'angry': 'angry01'}
  lower_body_center  bucket2: {'smile': 'smile03', 'kime': 'kime01'}
  lower_body_right   bucket1: {'nf_right': 'nf_right01', 'nnf_right': 'nnf_right01'}
  lower_body_right   bucket2: {'surprised': 'surprised01', 'sad': 'sad01', 'smile': 'smile02'}

== 模拟：原版 random.choice（300 次）vs 现行首匹配 ==
  head               原版分布: {'surprised01': 152, 'smile03': 46, 'smile02': 45, 'smile01': 57}
                     现行恒定: 'surprised01'
  upper_body_left    原版分布: {'nnf_left01': 144, 'nf_left01': 156}
                     现行恒定: 'nf_left01'
  upper_body_center  原版分布: {'smile01': 35, 'surprised01': 78, 'smile02': 43, 'kime01': 104, 'smile03': 40}
                     现行恒定: 'smile02'（tag 'smile' 二次解析会随机，属 tag 内随机）
  lower_body_center  原版分布: {'surprised01': 162, 'angry01': 138}
                     现行恒定: 'surprised01'
```

> 注：现行 `_pick_available` 返回的是 **tag**，`_start_motion_with_guard(tag)` 里再 `find_motion(tag)` 二次解析 —— 所以「桶里只有 smile 一类」时仍有 tag 内 3 选 1；但 head bucket1 第一个可用 tag 是 `surprised`（单命中）→ **恒 surprised01**。这就是日志里的恒定值。

---

## 3. 完整链路与决策点（file:line）

### 3.1 链路总表

| # | 环节 | 位置 | 输入 → 输出 | 备注 |
|---|---|---|---|---|
| 1 | 鼠标 release | `pet/render/live2d_widget_base.py:707-734` | Qt 事件 → `_click_callback(x, y, hit_area_name_at(x,y))` | x/y = **widget 局部 = canvas 坐标**；先在 press 时用 **alpha** 判 `_pressed_on_model`（:688、:1279-1300） |
| 2 | 双击回调 | 同文件 `:736-748` | `_double_click_callback(...)` | 回调绑定在 `pet/window.py:339,341` |
| 3 | 窗口层（D-056 手势门） | `pet/window.py:492-513` `_on_click`；`:515-533` `_on_double_click`；`:535-548` `_fire_click_reaction`；`pet/click.py:34-114` | 单击 → **立即** `request_hit(react=False)`；280ms 后确认不是双击 → `react_hit`；双击 → 取消本地反应 | 双击两击的 `pet.hit` 都立即发（host 开聊天窗） |
| 4 | bridge 发送 | `pet/bridge.py:620-654` `request_hit` | `renderer.hit_test(x,y)` → area；**area 空 → warning+return（不发消息）**（:632-636）；否则 `pet.hit{character,area,x,y}` | **点击被丢弃的闸门在这里** |
| 5 | bridge 延迟反应 | `pet/bridge.py:656-684` `react_hit` | area 空则重新 hit_test；空 → warning+return；否则 `executor.on_click(x,y,area)` | |
| 6 | region 计算 | `pet/act.py:390-409`；`pet/render/live2d.py:297-298`（`viewport_size`）、`:279-295`（`hit_area_bounds`）；`pet/live2d_click_actions.py:92-138` | `(x,y,w,h,area,bounds)` → 7 区域之一 | 公式与原版逐字节相同（文件 142 行 0 diff） |
| 7 | 候选桶 | `pet/live2d_click_actions.py:21-50` `_AUTO_BUCKETS`；`:141-142` `click_motion_auto_buckets` | region → **两张 tuple** | 原版两张都是 **motion 桶**（§5/§6） |
| 8 | **挑选（错在这）** | `pet/act.py:410-415` + `:851-862` `_pick_available` | 解包成 `(motion_tags, expression_tags)`；各取**第一个可用 tag** | 见 §5 |
| 9 | 播放/表情/恢复 | `pet/act.py:416-425`；`:312-341` `play_expression`；`:448-487` `_start_motion_with_guard`；`:780-807` 临时表情到期恢复 | 日志行 `click x=… -> region=…`；`play_expression(kime, hold_ms=5000)`；动作 `hold_last_frame=False` | 恢复链 D-054/D-056 已修好 |

### 3.2 关键代码（摘录）

```python
# pet/act.py:390-426（现行）
def on_click(self, x, y, area=""):
    width, height = self.renderer.viewport_size()
    bounds = self.renderer.hit_area_bounds(area) if area else None      # :403-407
    region = click_motion_region_for_point(x, y, width, height, area, bounds)   # :409
    motion_tags, expression_tags = click_motion_auto_buckets(region)    # :410 ← 解包错误
    if motion_tags == CLICK_MOTION_NONE:                                # :411 ← 死代码（tuple 永不等于哨兵）
        return ""
    motion = self._pick_available(motion_tags)                          # :414 ← 首匹配
    expression = self._pick_available(expression_tags, expressions=True) # :415 ← bucket2 被当表情
    log.info("click x=%.0f y=%.0f area=%r -> region=%s motion=%r expression=%r", ...)
    if expression:
        self.play_expression(expression, hold_ms=DEFAULT_EXPRESSION_HOLD_MS)   # 5000ms
    if motion:
        self._start_motion_with_guard(motion, loop=False,
                                      reapply_expression=expression or "",
                                      hold_last_frame=False)            # D-056：点击动作不 hold
```

```python
# pet/live2d_click_actions.py:21-25（原版同文件、逐字节相同）
_AUTO_BUCKETS = {
    "head": (
        ("surprised", "shame", "pui", "smile"),     # ← 桶 1（motion tag）
        ("kandou", "kime", "nf"),                   # ← 桶 2（也是 motion tag！不是表情）
    ),
    ...
```

```python
# pet/act.py:851-862（现行「简化」选择器）
def _pick_available(self, tags, *, expressions: bool = False) -> str:
    for tag in tags or ():
        clean = strip_tag(tag)
        if expressions:
            if find_expression(clean, self._expressions): return clean
        elif find_motion(clean, self._motions, self.character): return clean
    return ""
```

---

## 4. 为什么 region 恒 `head`（推导 + 为什么 S1 的两个猜测不成立）

### 4.1 坐标空间：**正确**（Lead 线索 2 的排查结论）

- 真机该实例 `pet.scale=2.0026` → 画布 **801×1001**（§1 日志第 3/16/19/22 行），点击 x=267–333、y=557–753 **全在画布内**，未越界；
- widget 的 `mouseReleaseEvent` 用 `event.position()`（widget 局部坐标 = canvas 坐标）→ window 原样透传 → bridge → act，**整条链没有窗口坐标混入**（`pet/window.py` 不做任何坐标换算；`CanvasCrop` 只用于右键菜单/穿透）；
- **反证**：若 y 是窗口坐标（例如 x=294→窗口 x=190、y=567→窗口 y=133），`hit_area_name_at(190,133)` 在 801×1001 画布上会返回 `""`（body 盒 min_y=350 > 133），bridge 会打 `pet.hit 未发送` warning 而不是 `click x=…`。日志里 11 次全是 `click x=…`，**说明 area 非空、坐标就是画布坐标**；
- 「pet.scale=1.0 / 400×500 / y 超界」的出处：日志第 17 行 `fit_to_model(...): canvas 400x500（不变）` 是 fit 内部**基础画布扫描**的临时 resize，第 22 行最终 `scale=2.003 canvas=801x1001`。点击发生在 12:58:30 之后，画布早已回到 801×1001。
- **结论：不是坐标空间 bug。region=head 的原因在 §4.2–4.3。**

### 4.2 数据来源：hit-area 盒是 model.json 的**粗略分桶输入**，且投影与绘制不同源

- `hit_areas_custom`（`resources/models_patched/mashiro/casual_winter-2023/model.json:8-25`）= `{"body_x":[-0.3,0.2], "body_y":[0.3,-1.9], "head_x":[-0.25,1], "head_y":[0.25,0.2]}`（**dig 原版同值**）；
- 移植件 `_prepare_custom_hit_areas()`（`live2d_widget_base.py:516-534`）→ Lua `state:project()`（`custom_hit_area_state.lua:29-76`）用 `matrixManager.screenToScene()` 把盒投影到**画布坐标**；`_update_custom_hit_area_projection()`（`:536-550`）每次 Resize 用 `_cache_w/_cache_h`（=canvas）重投影；
- 实测投影结果（801×1001）：`body=(min_x 250.35, max_x 500.6, min_y 350.35, max_y 1451.45)`、`head=(275.4, 901.0, 375.4, 400.4)`；
- **head 盒不可达**：命中判定 `bounds_for` 返回 `(min_x,max_x,min_y,max_y)`（D-031 已核对顺序），head 的 `min_y=375.4, max_y=400.4`，而**可见模型 y 从 443 起** → 头/脸像素 y≥443 永远不落在 375–400 的横带里 → `hit_test_area()` **永远不会返回 head**（这就是 D-031/C8 记录过的「head 扫不到、数据注定」，当时判定不是 bug，因为只把它当**分桶输入的加分项**）。
- 结论：`hit_test()` 只会返回 **`body` 或 `""`**；日志 11 次 `area='body'` 与此一致。

### 4.3 归一化基准是 **body 盒**（不是整窗），且盒的几何把可见模型压在「顶部 38%」

`click_motion_region_for_point`（`live2d_click_actions.py:92-138`）在 `area='body'` 时走区盒归一化：

```
y_ratio = (y - min_y) / (max_y - min_y) = (y - 350.35) / 1101.1
```

- **head 阈值** = `350.35 + 0.38*1101.1 = 768.8`（canvas 坐标），而**可见模型 y 范围 443..1001**、用户点的 557..753 全 < 768.8 → `y_ratio < 0.38` → **`if area in {"", "body", "hit"} and y_ratio < 0.38: return "head"`（:128-129）恒成立**；
- **lower_body 阈值** = `350.35 + 0.64*1101.1 = 1055.1 > 画布高 1001` → **lower_body_* 永远不可达**（scale=1 时同理 527 > 500）；
- 横向同理：body 盒 x 只覆盖 250.35–500.6，而可见模型 x 114–422 → x_ratio 被压到 0.07–0.33，`>0.62 → right` 几乎不可达（§2.3 网格里 upper_body_right 仅 9/1032）。
- **所以**：`region=head` 的直接原因 = 「**area 恒 body + body 盒几何错位 + y_ratio<0.38→head 规则**」三者叠加；**不是** area 恒 head 短路（S1 猜测①），**不是** bounds 为 None/退化整窗（S1 猜测②；实测 bounds 非空、非退化）。
- **重要修正**：对真机这 11 个点，**按原版 Python 在 400×500 下的同一公式也是 head**（§2.2 表）。即「region=head」本身不算移植回归；回归是 **region 之后的选择逻辑**，以及下面 §4.4 的「点击被丢弃」。

### 4.4 第二个真实退化：40% 不透明像素的点击被**丢弃**

- `live2d_widget_base.hit_area_name_at()`（`:1266-1268`）只是 alpha 命中后的**加分项**；原版 `_on_click` → `_trigger_click_motion(x, y, area_name)` **无论 area_name 是否为空都播动作**（`pet_window.py:3284`，`_trigger_click_motion` 里 `_click_motion_area_bounds("")` 还会回退到 `hit_area_bounds("body") or union_bounds`，`:3378-3393`）；
- 我们：`bridge.request_hit` 在 `area == ""` 时 **直接 return**（`pet/bridge.py:632-636`）→ 不发 `pet.hit`、不播本地反应；`window._on_click` 拿到空串也提前 return（`pet/window.py:511-512`）。
- 实测：可见模型不透明像素网格 **414/1032 = 40% 的 area=''**（§2.3，主要是头像左侧/手臂/头发等 body 盒外的像素）→ 用户点这些地方**完全没反应**。原版会正常播动作。
- 这是「模型单击交互还存在问题」的另一半，**与 region 恒 head 独立**，修复时不要遗漏。

---

## 5. 为什么 motion 恒 `surprised`、expression 恒 `kime`（主修）

### 5.1 motion 恒 surprised：`_pick_available` 取「第一个可用」而不是 `random.choice`

- head bucket1 = `("surprised","shame","pui","smile")`；当前模型可用 = `surprised01`（1 个）+ `smile01/02/03`（3 个），`shame/pui` 无（§2.4）；
- `_pick_available` 按顺序**返回第一个可用 tag** → `"surprised"`（**永远不会轮到 smile**）；
- 随后 `_start_motion_with_guard("surprised")` → `find_motion("surprised")` 单命中 `surprised01` → **恒定**；
- 原版 `_choose_click_action_motion`（`pet_window.py:3495-3515`）是「**第一张桶取全部可用动作 → `random.choice`**」→ head 实测分布 `surprised01 152 : smile01 57 : smile02 45 : smile03 46`（§2.4 300 次模拟）→ **原版天然有 4 种反馈**。我们砍成 1 种。

### 5.2 expression 恒 kime：把**第二张 motion 桶**当成了「表情桶」

- 原版 `_AUTO_BUCKETS` 的**两张 tuple 都是 motion tag 桶**，`_choose_click_action_motion` 对第二张桶的 tag 也调 `_resolve_motion_tag`（`pet_window.py:3501-3509`）；LITE 重构版把它写成显式函数 `auto_buckets(region) -> (bucket1, bucket2)`，**类型是两个 `&[&str]` 的 motion 桶**，测试 `auto_motion_prefers_bucket_one`/`auto_motion_falls_back_when_buckets_empty` 可证（`dig/app-source/native/pet_backend/crates/pet-input/src/matching.rs:40-59,218-253,434-456`）；
- 我们却把第二张当表达式候选：`_pick_available(("kandou","kime","nf"), expressions=True)`：`kandou` 不是表情→跳过、`kime` 经 `find_expression` 前缀匹配到 `kime01` → **每次点击都 `play_expression(kime01, hold=5000ms)`**，并 80ms 后再压一次（`reapply_expression`，`act.py:470-479`），日志正是 `expression 'kime' -> 'kime01' hold=5000ms`；
- **原版点击默认不挑表情**：expression 只来自配置 `click_motion_actions`（S1 @13:18 §追问1）；我们的 `pet/**`、`shared/**`、`config.json` grep `click_motion_actions` **0 命中**（无配置层）→ 这个 kime **只能是 act 层误读**，与 S1 结论一致（Lead 线索 1 确认）。
- 附带：`if motion_tags == CLICK_MOTION_NONE: return ""`（`act.py:411`）是**死代码**——`click_motion_auto_buckets` 永远返回两个 tuple，不等于字符串哨兵；原版里 `CLICK_MOTION_NONE` 判断发生在**配置分支**（`pet_window.py:3325-3326`），我们移植时放错了层。

### 5.3 其他差异（同一条链上）

| 差异 | 原版 | 我们 |
|---|---|---|
| 三级回退 | 配置 → AUTO 两张桶(random) → **全量非 idle 随机兜底** | 无配置、无兜底；只剩首匹配 |
| tag 解析 | `_resolve_motion_tag`：直名/角色前缀/`[_\-]tag\d` 正则 + thinking 别名 + 多命中 `random.choice`（`pet_window.py:3528-3546`） | `find_motion` **已实现同样三种**（`act.py:115-157`）+ thinking 别名 + random.choice，**另多一级 group 兜底**（`naming.normalize_motion_group`）；**不是**「少 2/3 种匹配」——实测 bucket tag 全都能解析（§2.4） |
| 预热优先 | `_live2d_prewarmed_motions` 优先（性能优化） | 无（可忽略） |
| hold | 无 hold 概念 | D-047 加；D-056 已让**点击动作不 hold**（`act.py:421-425`），本轮无回归 |
| 单击/双击 | 单击播动作；双击=poke（另一条回调，见 §6.2） | 单击播动作；双击=开聊天窗手势（D-056，产品语义） |
| 点击资格 | alpha 命中即触发（action 内部再算 region） | **hit_area_name 非空才触发**（40% 丢弃，§4.4） |

---

## 6. 原版对照（`dig/` 源码；先 grep 确认符号存在再引用）

### 6.1 S1 给的架构（`docs/review-S1.md` @13:14 / @13:18，已核对到具体行）

**@13:14 架构全貌**（S1 原文表格，文件:行号均指 `dig/app-320/`）：

| 环节 | 位置 | 职责 |
|---|---|---|
| 点击入口 | `pet_window.py:3284` | 命中后调 `_trigger_click_motion(x, y, area_name)` |
| 区域判定 | `live2d_click_actions.py:92-138` | 坐标 → 7 region |
| 区域包围盒 | `pet_window.py:3378` `_click_motion_area_bounds()` | `hit_area_bounds(area)` 喂归一化 |
| 配置读取 | `pet_window.py:3395-3417` | 读模型条目 `click_motion_actions` |
| 反馈主流程 | `pet_window.py:3308-3338` | 三级回退 |
| AUTO 选择 | `pet_window.py:3495-3515` | 两张桶顺序试 + `random.choice` |
| tag 解析 | `pet_window.py:3528-3546` | 三种匹配 + 多命中随机 |
| 播放/表情/恢复 | `pet_window.py:3419-3493` | 动作 FORCE + 表情 5s/6s 恢复 |
| 常量/分桶 | `live2d_click_actions.py:1-50` | AUTO/RANDOM/NONE + 7 region + `_AUTO_BUCKETS` |

**@13:18 三条追问（已核对）**：
1. **配置 schema**：`click_motion_actions = {region: value}`；value = 字符串（只给 motion，expression=""）或 `{"motion","expression"}`；**默认空 → 全走 AUTO**（`live2d_click_actions.py:53-89` `normalize_click_motion_actions`；`pet_window.py:3395-3404`）。→ 反证 expression=kime 不来自配置。
2. **原版双击 = 戳一戳**：`pet_window.py:3288-3298` `_on_live2d_double_click()` = `_note_user_interaction` + `_bring_to_front` + 关径向菜单 + 门控 `_can_handle_live2d_user_poke()`（`:3300-3306`）+ `_trigger_user_poke_feedback()`（`:3340-3361`，**同一套三级回退但 region 固定 "head"**，数据源 `_configured_poke_motion_feedback()` `:3363-3376`，config `poke_motion/poke_expression` 默认空） + `_play_emotion_window_feedback("shake", 72)`（`:4548`）+ `publish_user_poke`（`action_bus.py:12`）。
3. **`_resolve_motion_tag` 三支**：`pet_window.py:3528-3546`（直名 / `{char}_{tag}` / `(^|[_\-])tag($|[_\-]?\d)` + thinking 别名 + 多命中随机）—— 我们 `find_motion` 已覆盖（§5.3），无需重复造。

### 6.2 原版 Python 关键函数（`dig/app-320/`，全部 grep 确认存在）

| 函数 | 行号 | 与我们的关系 |
|---|---|---|
| `_on_click` | `pet_window.py:3264-3286` | 点击入口；我们对应 `window._on_click` + `act.on_click` |
| `_on_live2d_double_click` | `:3288-3298` | 双击 poke；我们 D-056 改成「开聊天窗手势」（产品差异，S1 建议后续补 poke+shake，backlog） |
| `_trigger_click_motion` | `:3308-3338` | **三级回退主流程**（我们只做了其中一小段） |
| `_configured_click_motion_feedback` | `:3395-3404` | 读模型条目配置（我们无此层） |
| `_start_click_motion` | `:3419-3467` | 动作 + 表情 + 9s/3.2s/5s 定时（我们的 `_start_motion_with_guard` + `play_expression` 对应） |
| `_apply_click_expression` | `:3469-3483` | 表情 5s 恢复（我们 D-054 已有等价恢复链） |
| `_choose_click_action_motion` | `:3495-3515` | **两张 motion 桶顺序试 + `random.choice`（优先预热） + 非 idle 兜底** ← 缺 |
| `_resolve_motion_tag` | `:3528-3546` | 已由 `pet/act.py:115-157` `find_motion` 覆盖 |
| `_click_motion_area_bounds` | `:3378-3393` | head/face→head bounds；body→body bounds；**空 area 也回退 body/union bounds**（我们 area 空直接丢弃） |
| `_AUTO_BUCKETS` / `click_motion_auto_buckets` | `live2d_click_actions.py:21-50/141-142` | 已逐字节搬入 `pet/live2d_click_actions.py`（**0 diff**，`Compare-Object` 验证） |
| `click_motion_presets.py` | 全文件 254 行 | preset（auto/genki/tsundere/shy/cool/surprised/random）+ `_EXPRESSION_TAG_MAP` + `resolve_preset_to_actions()`；我们未搬（配置层，v1 可不做） |
| 回调接线 | `pet_window.py:603-604` | `set_click_callback(self._on_click)` / `set_double_click_callback(self._on_live2d_double_click)` → **原版双击是独立 poke 回调，不是取消** |

### 6.3 LITE 重构版（`dig/app-source/native/pet_backend/`，官方注释明确说「mirrors Python」）

| 环节 | 位置 | 要点 |
|---|---|---|
| 点击入口 | `src/main.rs:484-534` `click()` | 先 **alpha 命中 + 稳定性宽限**（`role.hit_test`）；**350ms 内第二次点击 → 发 `double_click` 事件并 return（不播点击动作）**；否则 `region = role.region_at(cursor)` + `role.on_click(region)`；最后 `emit("clicked", {region,x,y})` |
| 区域判定 | `src/role.rs:729-759` `region_at()` | `cursor_to_model()`（矩阵逆变换）→ `area = model.hit_test_area(model_point)`；**x_ratio/y_ratio 用 `self.bounds`（模型 content bounds，注释 `:77-78`「Model-space content bounds」、`:731`「excluding transparent padding」）归一化**，y 轴按 `model.flips_y()` 处理 → `classify_region()` |
| 7 区分类 | `crates/pet-input/src/region.rs:1-111` | 注释 `:1-6`：「Python original works in widget pixels with an optional hit-area bounding box. **LITE keeps the same ratios but normalizes against the model content box**, which makes the classification independent of window size and DPI」；阈值 0.38/0.64/0.38/0.62 与 Python 完全一致 |
| 动作选择 | `crates/pet-input/src/matching.rs:218-253` `choose_auto_motion()`，`:40-59` `auto_buckets()` | **两张 motion 桶顺序试**；每桶内 `resolve_motion_by_tag`（3 种匹配）后去重 → `rng.pick`；都空 → 非 idle 全量随机 |
| 配置动作解析 | `:255-288` `resolve_click_action()` | `__none__`→不播；`__random__`→随机非 idle；AUTO→`choose_auto_motion`；**expression 只在配置非空时返回** |
| 行为层 | `crates/pet-behavior/src/lib.rs:207-257` | `on_click(region)`：配置 action（默认全 auto）→ `PlayMotion`；**只有 expression 非空才 `PlayExpression` + `revert_expression_at=now+5s`**；动作 9s 硬清 / 3.2s settle → 回 rest motion |
| 默认配置 | `crates/pet-config/src/click.rs:78-125` | `ClickAction{default 空}`、`default_click_actions()` = 7 区全 auto |
| poke 配置 | `crates/pet-config/src/store.rs:164-168` | **LITE 已移除旧 poke 配置**（"removed obsolete poke settings"） → 双击在 LITE 只是独立事件，无 poke 动作 |

### 6.4 差异矩阵

| 项 | 原版 Python（app-320） | LITE（app-source） | 我们（现状） | 判断 |
|---|---|---|---|---|
| 坐标空间 | widget 像素（=canvas） | 物理像素 → 矩阵逆变换到 **model 空间** | canvas 像素 | ✅ 正确 |
| 点击资格 | alpha 命中即触发 | alpha 命中（+稳定性） | **hit_area_name 非空**才触发 | ❌ 40% 丢弃（§4.4） |
| 区域归一化 | `hit_area_bounds` 盒 | **model content bounds** | `hit_area_bounds` 盒（同原版） | ⚠️ 同原版；LITE 版才能 7 区可达（§4.3） |
| 区域数量 | 7 | 7 | 7（公式相同） | ✅ |
| 动作候选 | `_AUTO_BUCKETS` 两张 **motion** 桶 | 同（Rust 搬了） | 第一张当 motion、**第二张当 expression** | ❌ 主修 |
| 候选选择 | 每桶内 `random.choice`（优先预热） | 每桶内 `rng.pick`（去重后） | **第一个可用** | ❌ 主修 |
| 兜底 | 非 idle 全量随机 | 非 idle 全量随机 | 无 | ❌ 缺 |
| 点击表情 | **只来自配置，默认空** | 同 | **bucket2 误当表情 → 恒 kime01** | ❌ 主修 |
| 配置层 | 模型条目 `click_motion_actions` + presets | `click_motion_actions` 7 区（默认 auto） | 无 | ⏳ v1 可不做（硬编码 auto） |
| tag 解析 | 3 支 + thinking + random | 同（Rust 单测逐条对齐） | `find_motion` 同 3 支 + thinking + random（另多 group 兜底） | ✅ 基本等价 |
| 双击 | 独立回调 = poke（head 动作 + 窗口抖 + 事件） | 350ms 内 = `double_click` 事件（无点击动作） | D-056：取消反应 + host 两 hit 开聊天窗 | ⚠️ 产品差异；S1 建议后补 poke+shake（backlog） |
| 单击+双击同时 | 第一击也会播动作 | 双击时**两击都不播** | 两击都不播（D-056） | 与 LITE 一致 |
| hold | 无 | 无（settle 3.2s / clear 9s） | D-042/D-047 加；点击动作 D-056 已不 hold | ✅ 点击路径无回归 |

---

## 7. 修复要点（**只列方案，本轮不实现**；供 Lead D-059 派工）

### R1（P0）动作选择：搬 `_choose_click_action_motion` 语义（两张运动桶 + random + 兜底）
- 输入：`region`；输出：**具体 motion 名**（不是 tag）。算法（原版 `pet_window.py:3495-3515` / LITE `matching.rs:218-253`）：
  1. 按 `click_motion_auto_buckets(region)` 的两张桶顺序试；
  2. 每张桶内：对每个 tag 用 `find_motion`（已有，等价 `_resolve_motion_tag`）解析 → 可用动作去重后 `random.choice` → 返回；
  3. 两张都空：全部非 `idle`/`sys-` 动作里 `random.choice`；
  4. （可选）预热优先：原版 `_live2d_prewarmed_motions`，我们暂无可忽略。
- **不要**返回 tag 让下游二次解析（否则 `smile` 类 tag 会双重随机、`surprised` 单命中不受影响——现状就是被它坑的）。

### R2（P0）点击表情：默认**不设**；只保留配置入口（v1 无配置 → 恒不设）
- 删除 `expression_tags` 解包与 `_pick_available(..., expressions=True)`（`act.py:410,415,418-419`、`reapply_expression` 传参可保留给未来配置）；
- 保留 D-054/D-056 的「临时表情到期 → 恢复持久表情」链（配置表情时仍需要）；
- 产品若要「动作自带表情」，放 act 层单独定义（S1 @13:14 §5 明确提醒），**不要**塞进 `click_motion_actions`。

### R3（P0）点击资格：alpha 命中即算点击；`pet.hit` 不再因 `hit_area_name=""` 丢弃
- 现闸门：`bridge.request_hit`（`:632-636`）与 `window._on_click`（`:511-512`）。
- 建议：窗口层已由 widget 的 alpha `_is_model_hit_at` 判定过（press/release 回调只在不透明像素触发），**bridge 不应再把 area 当必填**：
  - `pet.hit` 的 `area` 字段：命中区名拿不到时填 **7 区 region 名**（更有信息量，host 现在不消费 area，只日志，见 §8-Q3）或保留 `"body"`/`""`；
  - 本地点击反应（`react_hit`）同样改用 region/alpha，不再要求 area 非空。
- 注意契约 v2 `pet.hit` schema 要求 keys `character/area/x/y`（`shared/contracts.py:308`），`area` 可为空串（只要 key 在）——**契约是否要 v3 改语义要 Lead 拍板**（§8-Q3）。

### R4（P1）region 归一化基准（**需拍板**：原版 Python vs LITE）
- 方案 A（原版 Python 语义，改动最小）：保持 `hit_area_bounds` 归一化；接受「该资产 lower_body 不可达、head 占比大」；只修 R1–R3。**对真机 11 点 region 仍是 head（与原版一致）**。
- 方案 B（LITE 语义，推荐用于「7 区真好用」）：用 **模型内容盒**（可见 alpha bbox 或 model-space content bounds）归一化；我们 Python 侧可直接用 `renderer.model_bbox()`（已有，`live2d.py:307-313`）作 content box：
  `x_ratio=(x-min_x)/(max_x-min_x)`、`y_ratio=(y-min_y)/(max_y-min_y)`（widget y 向下，无需翻转）；`area` 只保留 head/face 短路。实测：7 区全部可达、40% 丢弃问题也随之缓解（不再依赖 hit-area 盒）。
  注意：`model_bbox()` 每帧抓帧较贵，应缓存/在裁窗时更新，或改用 widget 的 content bounds（若移植件有暴露）；**跨 scale/DPI 不变**需单测（LITE 注释就强调这点）。
- **建议**：R1–R3 先做（用户直接可见）；R4 按 Lead/S1 拍板后再做（建议 B，但要评估取 bbox 的成本与时机）。

### R5（P2/backlog）双击「戳一戳」反馈
- 原版：head 区三级回退动作 + 窗口 shake(72) + poke 事件；门控在 compact_ai/chat 进程/多角色。
- 我们：D-056 双击=开聊天窗手势（产品已验证）；S1 建议**补 head 动作 + 窗口抖**（门控按我们架构重写，`publish_user_poke` 跳过）；优先级低于 R1–R3，放 backlog。
- 实现注意：双击已取消第一击反应 → 补 poke 时不要重新引入「双击闪 kime」；poke 动作同样 **不设表情**（原版 poke 的 expression 也只来自配置）。

### R6（P2/backlog）配置层
- `click_motion_actions` schema（S1 @13:18：7 region → string 或 `{motion, expression}`；特殊值 `""/__random__/__none__`）+ 内置 presets；
- v1 用户明确说「不要重复造轮子」，且当前没有配置入口/设置窗 —— **建议 v1 先硬编码 auto**，等设置窗专项再做；
- 若做：放 `shared/config.py` 还是模型条目？我们目前**没有 model entry 概念**（§8-Q4）。

### R7 回归/验收建议（D-059 实现时用）
- 单测（假 renderer/`StubRenderer`）：
  1. **7 区 region 可达性**（方案 A 断言 head/upper_body_* 可达 + lower_body 不可达为已知；方案 B 断言 7 区全部可达且跨 0.25/1/2/3 scale 比例不变）；
  2. **动作随机性**：同一 region 连点 N 次（乱数种子固定）→ 出现 ≥2 种动作（head 至少 surprised01/smile0x）；
  3. **默认不改表情**：`on_click` 后 `current_expression` 仍是 `smile01`（持久）且无 5s 临时表情/无 `expression 'kime'` 日志；
  4. **点击不因 area='' 丢弃**：`hit_area_name_at` 返回空时仍发 `pet.hit` + 播动作；
  5. **双击零点击动作**（D-056 已有 `tests/test_click_s2.py`，补「无 kime」断言）；
  6. **点击动作不 hold**（D-056 已有 `test_act_s2.py` 用例，保留）。
- 探针：把本轮只读探针固化成 `pet/selfcheck.py --click-probe` 的扩展（region 分布 / 动作分布），真机重启后一次性验证。

### R8 风险
- R1 随机化后日志无法再靠「固定 surprised/kime」做回归断言 → 测试用固定 `random.Random(seed)` 注入（`ActExecutor(rng=...)` 已支持）；
- R2 去掉表情后用户可能觉得「点击没反馈」→ 动作随机化 + 双击 poke（backlog）补足；
- R4 若用 alpha bbox：布局/裁窗时机变化时会变，需要缓存失效策略；且 `model_bbox()` 依赖 GL 抓帧，不可在每次点击调用；
- 保持 D-056 已验证行为：单击 `pet.hit` 立即发、双击取消本地反应、点击动作不 hold、5s 恢复 smile01。

---

## 8. 需要 S1 / Lead 确认的问题（5 个）

**Q1（bucket 语义，已自证，请 S1 复核）**
`_AUTO_BUCKETS` 每 region 的两张 tuple **都是 motion tag 桶**（bucket1 优先、bucket2 次选，桶内 `random.choice`；LITE `matching.rs:40-59,218-253` 与 Python `pet_window.py:3495-3515` 一致）——确认按此改：**不再有「从桶里挑表情」这回事，expression 仅配置提供**？
（我们现状把 bucket2 当表情桶是 bug 源头；这也会让 `kandou/kime/nf` 这些 **motion** tag 回到第二张 motion 桶。）

**Q2（region 归一化基准：方案 A 原版 Python vs 方案 B LITE content-bounds）**
S1 @13:14 说原版是 `hit_area_bounds` 归一化；但实测该盒在打点位置/资产下 **lower_body 不可达、head 占 58%**；LITE 官方注释明确改成 **model content bounds** 才能「independent of window size and DPI」且 7 区可达（§2.3）。
→ **v1 按哪个基准实现？** 若选 B：我们 Python 侧用 `renderer.model_bbox()`（alpha bbox）还是改移植件/矩阵取真实 model-space content bounds？bbox 的缓存/更新时机？
（另：若选 A，则「region 恒 head」对用户点击的脸/胸位置是原版行为，不是 bug；需向用户解释「7 区差异只在下半身点击时才显现」。）

**Q3（`pet.hit` 语义 / 点击资格）**
① 是否改为「alpha 命中即发 `pet.hit`」，不再用 `hit_area_name_at` 空值丢弃（修 40% 无反应）？
② `pet.hit.area` 字段在拿不到命中区名时填什么（`""` / `"body"` / **7 区 region 名**）？host 目前**不消费** area（`host/integrate.py:937-940` 只日志；`host/ui/app.py:97-115` 只用两条 hit 判双击），所以改语义风险低，但契约 v2 schema 写的是「命中区名」；是否要契约 v3 加 `pet.click{region}` / 让 area 承载 region？

**Q4（配置层分期）**
`click_motion_actions` / presets / `poke_motion` 这层 v1 做不做？我们当前无「模型条目」配置概念（`shared/config.py` 只有 `pet.*`），若 v1 不做 → 点击硬编码 AUTO（动作随机、无表情）；若要做，schema 放哪、由谁配（设置窗 S6？）、字段名是否照原版？
（另：原版 `_click_motion_area_bounds` 对 **area 为空**也会回退 body/union bounds；我们若 R3 放宽 area，region 计算也要同样回退，否则 `area_bounds=None` 会走整窗比例——两条路线要一起定。）

**Q5（双击语义与 poke）**
用户 D-056 已拍板「双击=开聊天窗手势、零视觉副作用」；原版双击= poke（head 动作 + 窗口抖 + poke 事件）、LITE 双击=独立事件。
→ 保持我们现状（单击反应 + 双击开聊天窗）对不对？是否把 **head-poke + 窗口 shake 作为 backlog**（S1 建议，不影响开聊天窗），还是双击就彻底不做任何视觉反馈？
（若补 poke：门控条件我们这边等价物是「聊天窗开着 / TTS 正在播」，请确认。）

---

## 9. 附录

### A. 本文引用的 file:line 索引

**我们的代码（`app/pet/`）**

| 符号 | 位置 |
|---|---|
| `PetWindow._connect_widget`（回调接线） | `window.py:335-342` |
| `PetWindow._on_click` / `_on_double_click` / `_fire_click_reaction` | `window.py:492-513` / `:515-533` / `:535-548` |
| `DeferredClickReactor`（D-056 手势门） | `click.py:34-114`（`CLICK_REACTION_DELAY_MS=280` `:34`；`click()` `:73`；`double_click()` `:92`） |
| `PetBridge.request_hit`（**area 空 → 丢弃** `:632-636`） | `bridge.py:620-654` |
| `PetBridge.react_hit` | `bridge.py:656-684` |
| `Live2DRenderer.hit_test` / `hit_area_bounds` / `viewport_size` / `model_bbox` | `render/live2d.py:252-257` / `:279-295` / `:297-298` / `:307-313` |
| `Live2DWidgetBase` 鼠标回调 / `hit_area_name_at` / `hit_area_bounds` / 投影 | `render/live2d_widget_base.py:707-748` / `:1266-1273` / `:516-550` |
| Lua 命中区投影 | `render/custom_hit_area_state.lua:16-112`（`project` `:29`、`hit_test_name` `:78`、`bounds_for` `:95`） |
| `ActExecutor.on_click`（**主修点**） | `act.py:390-426` |
| `_pick_available`（首匹配） | `act.py:851-862` |
| `find_motion` / `find_expression` | `act.py:115-157` / `:160-191` |
| `play_expression`（临时表情 5s） | `act.py:312-341` |
| `_start_motion_with_guard(hold_last_frame=...)` | `act.py:448-487` |
| `_motion_hold_ok`（点击动作不 hold） | `act.py:236-239,448-462`；`on_click` 传 `False` `:421-425` |
| `_AUTO_BUCKETS` / `click_motion_region_for_point` / `click_motion_auto_buckets` | `live2d_click_actions.py:21-50` / `:92-138` / `:141-142` |
| `normalize_motion_group` / `is_idle_motion` | `naming.py:59-91` / `:111-121` |
| 命中区数据 | `resources/models_patched/mashiro/casual_winter-2023/model.json:8-25` |
| 契约 `pet.hit` 必填字段 | `shared/contracts.py:308` |

**原版 Python（`dig/app-320/`）**：`pet_window.py` `:603-604`（回调接线）、`:3264-3286`、`:3288-3298`、`:3300-3306`、`:3308-3338`、`:3340-3376`、`:3378-3393`、`:3395-3404`、`:3419-3467`、`:3469-3493`、`:3495-3515`、`:3528-3546`；`live2d_click_actions.py` 全 142 行（与 `pet/live2d_click_actions.py` **0 diff**）；`click_motion_presets.py:6-89/115-169/172-206`；`config_manager.py:297-298/466-499`；`action_bus.py:12`。

**LITE（`dig/app-source/native/pet_backend/`）**：`src/main.rs:484-534`；`src/role.rs:77-78,204,669-674,729-759`；`crates/pet-input/src/region.rs:1-111`；`crates/pet-input/src/matching.rs:94-101,143-169,218-253,255-288,290-336,434-456`；`crates/pet-behavior/src/lib.rs:207-257,269-295`；`crates/pet-config/src/click.rs:10-125`；`crates/pet-config/src/config.rs:426-478`；`crates/pet-config/src/store.rs:164-168`。

### B. 探针复现（脚本已删；核心步骤 30 行内）

```python
# cd app && ..\.venv\Scripts\python.exe <脚本>
# 1) 建真渲染器（offscreen，无可见窗口）
from pet.selfcheck import _make_renderer
r = _make_renderer(offscreen=True)
# 2) 与真机同画布加载模型
r.resize(801, 1001)
r.load_model("resources/models_patched/mashiro/casual_winter-2023/model.json",
             character="mashiro", costume="casual_winter-2023")
for _ in range(20): r.process_events()
# 3) 量 bounds / 逐点 region
print(r.hit_area_bounds("body"), r.hit_area_bounds("head"), r.model_bbox())
from pet.live2d_click_actions import click_motion_region_for_point
for x, y in [(287,583),(289,580),(291,557),(294,567),(269,742),(295,587),(285,569),(267,733),(333,583),(299,578),(272,753)]:
    area = r.hit_test(x, y)
    print(x, y, area, click_motion_region_for_point(x, y, *r.viewport_size(), area, r.hit_area_bounds(area)))
# 4) 可见 alpha bbox 上 40×40 网格，只统计 r.is_opaque(x,y) 的点 → area/region/丢弃率
```

### C. 相关历史账（避免重复/误判）

| 条目 | 结论 | 与本轮关系 |
|---|---|---|
| **D-031 ①（C8）** | 「head 命中区扫不到」= **数据注定不是 bug**：`head_y=[0.25,0.2]` 只差 0.05 scene，投影成 12.5px 横带且在可见模型上方；原版真正的分区靠 y_ratio 分桶。**别再花时间修 head 盒**。 | §4.2 引用；本轮不修盒，修「拿不到 area 时别丢点击」 |
| **D-042 / D-047** | hold 末帧 + 面部锁 + 微生命是我们的增量，原版没有 | 点击动作 D-056 起**不 hold**（`act.py:421-425`），本轮不动 |
| **D-051 / D-056** | 菜单合成 hit `react=False`；双击手势门 280ms / 点击 `pet.hit` 立即发 / 点击动作不 hold / 5s 视觉恢复 smile01 | 均已真机验证（12:58 日志 `回 idle`/`临时表情结束` 正常），**本轮不改** |
| **D-049** | 启动缩放 fit 竞态 | 无关（12:58 日志 `实测 (400,500)`/`canvas=801x1001` 两段都正确，无回归） |
| C8 网格数据 | `--fit`/`--hitpoints` 的 5 点命中仍 PASS（`bbox` 采样相位 ±1px 属既有） | 无关 |

### D. 一句话给用户（如需要）

> 「双击变 kime」已修好（12:58 实例日志正常）；「单击只出 kime」是两个独立问题：
> ① 我们错误地把原版**第二张运动桶**当成了表情表，所以每次点击都强制 `kime01`（原版点击默认**不改表情**）；
> ② 动作选择用了「第一个可用」而不是原版随机，所以永远是 `surprised01`。
> 另外约 40% 的模型像素（如手臂/头发边缘）点击会被静默丢弃（原版不会）——这三件一起在下一轮修。
