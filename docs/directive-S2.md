# 指示 · S2（载体）

> **本文件只由首脑写**，分支会话**只读**。最新条目在最上面。
> 分支开工：先读本文件 → 再读 `task-cards.md` 的 S2 卡 → 再读 `contracts.md`。
> 分支收工：在 `progress-S2.md` **第一行**写回执：`已读 directive-S2.md @ <时间>，执行条目 D-00x / D-00y`。
> 想改规则 → 在 `progress-S2.md` 的「卡在哪」写申请，**不要改本文件**。

---

## D-060 · 2026-11-20 13:30 · 【实现任务·pet 侧】右键「记忆库…」→ `pet.menu{open_memory}`（契约 v3；host 侧另派）

### 背景
- 契约 v3 已由首脑提交 `30a2760`：`Msg.PET_MENU` / `contracts.pet_menu(action)` / `PET_MENU_ACTIONS = ("open_chat","open_memory")`。
- 记忆库 v0 只读窗由 `s4m-impl` 在做；host 侧 `pet.menu` 分发由 `s4m-impl` 另派（task-13）。**本任务只做 pet 侧**，两边一起提交后再统一重启。

### 实现（task-12）
1. `pet/window.py::_build_context_menu()` 增加「**记忆库…**」项（默认菜单 4 项 → 5 项；`tests/test_menu_s2.py` 的菜单基线同步更新）。放在「打开聊天窗」之后。
2. `_handle_menu_choice()` 对应分支：发一条 `contracts.pet_menu("open_memory")` 到总线（`bridge._send(...)`；主线程调用；不需要合成 hit、不需要任何视觉反应）。
3. **「打开聊天窗」迁移**：改为发 `contracts.pet_menu("open_chat")`。**保留旧合成 hit 路径一个版本做兼容**（例如：优先发 `pet.menu`；仅当 bridge 缺少 `_send`/构造失败时才回退旧的双合成 hit）——具体实现你定，但要求：**双击桌宠开聊天窗仍正常**（host 双击判定路径不动）、右键「打开聊天窗」也不再产生任何点击反应/表情变化。
4. 单测：① 菜单 5 项且「记忆库…」触发发送 `pet.menu{action:"open_memory"}`（用 fake bridge 记录 envelope，断言 `type==Msg.PET_MENU`、`payload.action`）；② 「打开聊天窗」→ `open_chat`（或回退路径有断言）；③ 契约 `validate` 通过。

### 验收（贴原样）
- `tests/test_menu_s2.py` 全绿（含新增断言）；既有 8 个 S2 测试 + `--click-probe`/`--act`/`--face-probe` 不回归；`python -m shared.contracts`（v3 OK）。
- 不 commit；不改口型；只写 `pet/window.py`、`pet/bridge.py`（如需要）、`tests/test_menu_s2.py`、`docs/progress-S2.md`、`docs/manual-checks.md`。
- 不重启用户实例、不弹真窗；host 侧未提交前**别告诉用户重启**（首脑统一通知）。

---

## D-059 · 2026-11-20 13:24 · 【实现任务】点击交互修正（R1/R2/R3；R4 首脑裁决=保持原版归一化）；**不改 pet.menu**

### 依据
- 你的分析 **`docs/analysis-click-s2.md`（D-058 交付，已复核采纳）**：主修点 = `act.py:410` 把两张 motion 桶解包成 `(motion, expression)` + `_pick_available` 取首个而非 `random.choice`；另发现 40% 不透明像素点击被 `hit_area_name_at()==""` 丢弃（隐藏 bug）。
- S1 架构答复（`docs/review-S1.md` @13:14/@13:18）。
- 契约 v3（`pet.menu`）已由首脑提交 `30a2760`，**但本轮不做 pet 侧菜单**（host 接线另派，避免交叉）。

### 实现范围 = task-11
1. **R1（P0）**：动作选择改为原版语义——两张 **motion** 桶顺序试；桶内 `find_motion()` 解析→去重→`random.choice`；两张空→非 idle/sys- 全量 `random.choice`；返回**具体 motion 名**。用 `ActExecutor` 现有 rng。
2. **R2（P0）**：点击**默认不设表情**（删除 expression 解包/`_pick_available(..., expressions=True)` 分支；保留「临时表情到期→恢复持久表情」链给未来配置）。
3. **R3（P0）**：`pet.hit` 不因 `hit_area_name_at()==""` 丢弃；`area` 拿不到命中区名时填 7 区 region 名（host 只日志不消费）；`react_hit` 同样不要求 area 非空。
4. **R4 首脑裁决**：v1 **保持方案 A**（原版 Python `hit_area_bounds` 归一化，不改公式）；LITE content-bounds（方案 B）列后续 P1，等真机反馈再评估。
5. **R5/R6 backlog**：双击 poke、配置层本轮不做；D-056 双击=开聊天窗手势保持。
6. `pet.menu` 右键盘入口 = 另派（等 host 分发接线一起做）；本轮**不碰右键菜单**。

### 验收（R7，贴原样）
- 新单测：① 同 region 连点 N 次（固定 seed）≥2 种动作；② 点击不设表情/无 kime；③ `area=""` 仍发 `pet.hit` + 播动作；④ 双击零点击动作；⑤ 点击动作不 hold；⑥ 方案 A 区域可达性断言（head/upper_body_* 可达，lower_body 不可达为已知）。
- 扩展 `pet/selfcheck.py --click-probe`（离屏 region/动作分布）。
- 既有 7 个 S2 测试 + `--act`/`--face-probe` 全绿；修前/修后 console 日志对照。
- 不 commit；不改口型；不重启用户实例；不弹真窗；只用 `.venv` python。写作用域见 task-11。

---

## D-058 · 2026-11-20 13:10 · 【新任务】梳理「点击 → 动作/表情反馈」逻辑（**只分析不改码**）；等 S1 架构后再实现

### 背景（用户 13:07 真机反馈）
「单击模型只会出现 kime 表情，模型单击交互还存在问题」。真机证据 `app/_data/logs/console-20261120-125826.log`（用户 12:58:26 重启的新代码）连续 8 次单击全部一样：
`click x=… area='body' -> region=head motion='surprised' expression='kime'` → `kime01 hold=5000ms`（12:58:34/38/39/46/47/54/55、13:01:27）→ **region 恒 head、motion/expression 恒定**，明显比 BandoriPet 原版退化。
用户指示：**先让 S2 梳理点击触发逻辑，再由老首脑（S1）给 BandoriPet 点击交互架构，不要重复造轮子**（架构提问已写 `docs/replies-S1.md`）。

### 本轮任务（task-6，**不改代码**、不 commit）
1. 梳理并文档化完整链路与决策点：`pet/window.py::_on_click/_on_double_click/_fire_click_reaction` → `bridge.request_hit(react=False)/react_hit` → `act.py::on_click`（region 计算/分桶表/候选/`_pick_available`/hold 与恢复）→ `pet/live2d_click_actions.py`、`naming.py` 等数据件；
2. 解释**为何 region 恒为 head、motion/expression 恒定为 surprised/kime**（分桶表是否只搬了一个桶？region 计算？数据件缺失？给代码位置与行号）；
3. 对照 `dig/` 里 BandoriPet 原版（先 grep 确认符号存在再引用）列出差异与缺口；
4. 给出「需 S1 确认的 3–5 个具体问题」。
交付：`docs/analysis-click-s2.md`（新）+ `progress-S2.md` 五段式；**本轮禁止改 `pet/**` 代码**；首脑复核 + S1 架构答复后才派实现任务。

### 下一任务预告（不要现在做）
按 S1 给出的 BandoriPet 点击交互架构 + 首脑裁决实现点击反馈（区域判定/动作表情表/随机轮换等），并实现**契约 v3 `pet.menu` 的 pet 侧**（右键菜单加「记忆库…」+ 发菜单消息；契约文件由首脑主刀）。两者都排在分析之后。

### 边界
- 写作用域：`docs/analysis-click-s2.md`（新）、`docs/progress-S2.md`。不 commit、不重启用户实例（12:58:26 起在跑）、不弹真窗、只用 `.venv` python。
- 开工回执：`progress-S2.md` 第一行写 `已读 directive-S2.md @ HH:MM，执行 D-058`。

---

## D-057 · 2026-11-20 12:57 · 【复核通过】D-056 两段交付（P0 双击 kime + P1 D-049）已提交 `1d3df90`；真机重启验收清单

### ① 复核结论：✅ 通过（待用户重启真机）
- 首脑独立全量复跑：**9 个测试 ALL PASS**（原七 + `test_click_s2.py` 6 条 + `test_fit_race_s2.py` 5 条）；`--act` PASS（A′ 面部锁 1 次）、`--face-probe` A′ PASS、`--fit` 全 PASS、`--report` OK。
- diff review 通过：`pet/click.py` 手势门（Qt-free / 280ms / seq 作废旧回调）；`window.py` 单击立即 `pet.hit`（`react=False`）、双击取消本地反应（host 450ms 判双击零改动）；`bridge.react_hit`；`act.py` 点击反应不 hold 末帧 + `_apply_default_expression` 恢复链（持久→idle_expression→default）；D-049 门闩/实测画布/脏缓存校验落地。契约 v2 未动、host 未动、口型未动。
- **已由首脑提交 `1d3df90`**（含 `progress-S2.md` 顶部 @12:55 交付段 + `manual-checks.md` ⑪⑫）。
- 你已知的边界（接受）：双击取消窗口 280ms（正常双击 65ms 无感）；在用户把系统双击间隔调很大且点得慢时，第一击可能闪一下。

### ② 用户真机验收（重启 `run.cmd` 后，按 `docs/manual-checks.md` ⑪⑫）
1. 双击角色面部 → 聊天窗打开，**表情不变成 kime/生气脸**，保持微笑；
2. 单击桌宠 → 有点击反应，**约 5s 后视觉恢复微笑**（不是无表情待机）；
3. 对话 2–3 轮 + 动作结束：**无 OverflowError traceback、无「约 10s 后表情跳变」**；
4. 若曾用 Ctrl+滚轮放大过：重启后**模型完整显示**（D-049，不再只剩 1/4）；缩放/拖动正常；
5. 口型保持 `voice.lip_max_open=0.55`（不要动）。

### ③ 后续（待命）
- 若真机发现回归：把 `_data/logs/console-<ts>.log` / `run-<ts>.log` 相关行交首脑，回执 **D-057**。
- backlog 不变：C8 已 deferred；多屏 DPI 加固、`WS_EX_APPWINDOW`（OBS）等首脑点名再做。**你已收工待命，不主动扩活。**

---

## D-056 · 2026-11-20 12:45 · 【新 S2 智能体接手】P0 双击面部变 kime/无表情待机；P1 D-049 裁决=仍要修

### ⓪ 交接
旧 S2 会话已收工（`docs/HANDOVER-S2.md`，2026-11-20 12:30；不要再叫醒它）。你（新 S2 智能体 `s2-carrier`）接手 `pet/**`。
开工顺序：读 `HANDOVER-S2.md` 全文 → 本文件（本条目在最上面）→ `progress-S2.md` 首行/§4 → `git status` 确认干净。
**第一条动作**：在 `progress-S2.md` 第一行写回执 `已读 directive-S2.md @ HH:MM，执行 D-056`。

### ① P0（用户 2026-11-20 12:42 真机反馈）：双击角色面部 → 变「生气/kime」；几秒后表情结束又变「无表情待机」
**真机证据（首脑已核，原样）**：`_data/logs/console-20261120-123515.log`
```text
12:38:30.501 pet.act  click x=148 y=278 area='body' -> region=head motion='surprised' expression='kime'
12:38:30.502 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=20（到期恢复 'smile01'）
12:38:30.566 pet.act  click …（同一双击的第二击）→ 再来一遍 kime01 hold=5000 token=21
12:38:33.762 pet.act  [pet.act] 动作 surprised 播完，保持末帧等下一动作（hold_last_frame）
12:38:33.762 pet.act  [pet.act] hold 期间锁定面部参数 20 项（motion=surprised）/ hold 上限=10000ms
12:38:35.562 pet.act  临时表情结束 → 恢复持久表情 'smile01'（token=21）   ← 表达式层恢复成功
12:38:43.761 WARNING  [pet.act] hold 超过上限 10000ms → 强制回 idle / 解锁面部参数 / idle motion: 'idle01'
```
→ 根因链：**双击 = 两次真实点击，每次都会走 `executor.on_click` 本地点击反应**（surprised + kime01）；`surprised` 动作 hold 锁脸 10s 在视觉上盖住 smile01；10s 强制回 idle 后用户看到「无表情待机」。

**期望行为（用户口径）**：
1. **双击 = 打开聊天窗的 UI 手势，不产生任何点击反应/表情变化**（与 D-051 对菜单合成 hit 的处理同精神，但这次是真点击）；双击期间保持微笑/当前表情。
2. **单击仍保留点击反应**，反应结束后应**视觉回到 smile01（常态表情），不是无表情**。
3. 动作 hold 锁脸/微生命/末帧保持**不得回归**（D-042/D-047 已验收）。
**修复方向（S2 自定实现，参考）**：
- A（推荐）：本地点击反应**延迟 ~250–300ms** 再执行，窗口期内收到第二击（双击）→ 取消两次的本地反应；`pet.hit` 仍**立即**发（host 450ms 双击判定不受影响）。单击 → 250ms 后反应。
- B：用 `WM_LBUTTONDBLCLK`/时间窗识别双击，抑制第二击反应/回滚第一击（第一击可能已闪一下，不如 A 干净）。
- 另需排查「反应结束回无表情」：为什么 hold 上限回 idle 后没有视觉恢复 smile01（表达式被面部锁快照盖住？强制回 idle 只解锁不重 apply idle expression？）。单击反应「5s 到期」与「hold 上限兜底」两条路径都应视觉回到 smile01。
**验收（必须）**：① 真机日志/探针证明双击不产生 `click x=… / motion='surprised' / expression 'kime'`，但 `pet.hit` 仍发 2 条、host 仍能开聊天窗；② 单击 → 有反应，约 5s（或 hold 结束后）**视觉恢复 smile01**；③ 七个测试 + `--act`/`--face-probe` 全绿；④ 新增回归测试覆盖「双击不反应 / 单击反应一次且恢复 smile01」。

### ② P1：D-049 启动缩放≠1 的 fit 竞态 —— **首脑裁决：仍要修**
理由：风险活的（`config.json` 里 `pet.scale` 曾为 2.0026，用户刚在 12:38 把缩放重置为 100%，但用户随时会再放大再重启）。按 `HANDOVER-S2.md` §4 的修法方向做（代码里确认无修复痕迹；HANDOVER/BOARD 曾把 commit `ead5dbb` 的 D-049 记混——那条其实是口型 MOUTH_SCALE）。
验收：回归测试模拟「启动 scale≠1 + fit 期间 host 反复下发同 scale ViewParams」→ 窗口≈290×496 量级 / bbox=scale_bbox；再测 scale=1.0 不变；真机重启后窗口完整。
**顺序：先 ①（用户直接可见）再 ②。**

### 边界
- 写作用域：`pet/**`、`tests/test_*s2*.py`、`docs/progress-S2.md`、`docs/manual-checks.md`。**不 commit**（首脑复核提交）；不改口型行为（`voice.lip_max_open=0.55`）；不动 `host/**`/`shared/**`/`contracts`/`resources/**`；不弹真窗口；只用 `.venv` python；改前 `git status` 必须干净。
- 用户当前实例（12:35:15 启动）正在用，**不要重启/杀进程**；测试用离屏。
- 回执 D-056（①② 两段自证）；写完 progress 即会被首脑哨兵叫醒，不用等。

---

## D-055 · 2026-11-19 23:27 · 【复核回执 + 下一项】D-051 首脑复核通过（已提交 `f54acbe`）；下一项 = D-054；真机验收清单

### ① D-051 复核结论：✅ 通过（待用户真机）
- 我独立复跑 `tests/test_menu_s2.py` → `menu self-check: ALL PASS`（exit=0）。
- 代码 review：`request_hit(..., *, react=True)` 只在 `react=False` 时跳过 `executor.on_click`；`pet.hit` payload/契约未动；真点击默认行为保持；测试走**真** `PetBridge.request_hit` 路径，覆盖「合成 2 hit / on_click 0 次」与「真点击 on_click 1 次」。
- **已由首脑提交**：`f54acbe`（含你本轮 `progress-S2.md` 回执）。以后回执里若还没看到提交，提醒首脑一句即可；**你自己不要 commit**（首脑统一复核提交，避免和 S6e/S3a 分支交叉）。
- 注意：用户机器上正在跑的实例是 23:14:55 启动的旧代码，**必须重启 `run.cmd` 才生效**；重启时机会由首脑统一通知用户（现在 S6e 正在改 run.cmd/host/main.py，别让用户此刻重启）。

### ② 下一项：D-054（见下方条目；与 D-051 同源，是当前唯一 pet 待修项）
结合你 D-051 的修复，补三点：
1. 你的修法只挡掉了**菜单合成 hit**；**真实点击**仍走 `executor.on_click` → `play_expression(hold_ms=5000)`：若当前是永久表情（`smile01` → `_expression_hold_until=inf`），`max(inf, now+5)` 仍是 inf → 5s 后恢复定时器 `int(inf-now)` 抛 OverflowError。真机日志 23:16:43 点击 → `kime01 hold=5000ms` → 23:16:49 traceback 正是这条（用户按了 4 次菜单，每次都有一对）。
2. 修好后期望：**单击桌宠 → 反应表情约 5s 自然恢复**（现在会卡到下一轮对话收尾）；动作 hold 路径也不再每轮抛 traceback（23:16:59/23:18:41/23:19:57），hold 期间面部锁 20 项 + 微生命**不得回归**。
3. 回归测试放 `tests/test_act_s2.py`（已存在）：fake renderer/clock 模拟 `play_expression(永久)` → `play_expression(temp, hold_ms=5000)` → 触发/推进定时器 → 断言**无异常** + 回到 default；再跑现有七个测试 + `--act`/`--face-probe`。

### ③ 用户真机验收清单（重启后一次验；D-054 修好后才能全验）
1. 右键模型 →「打开聊天窗」：聊天窗开、表情保持微笑（`smile01`）；日志无 `click x=…`、无 `expression 'kime'`。
2. 单击桌宠一下：有反应，**约 5s 后恢复微笑**、不卡住（等 D-054 修好）。
3. 正常对话 2–3 轮 + 动作结束：日志无 `OverflowError` traceback；表情不出现「约 10s 后跳变回 idle」。
4. 口型不要动（`voice.lip_max_open=0.55` 保持；D-053 已回滚）。

### 边界
- 仍只写 `pet/**` + `tests/test_*` + `docs/progress-S2.md`；不动 `host/**`、`shared/**`、口型行为；不 commit。
- 回执 D-054（D-051 已回执过，无需重复）。

---

## D-054 · 2026-11-19 23:26 · 【P1 bug 新首脑值守发现】「永久表情」被临时 hold 吸收 → 动作/点击后表情恢复定时器 `OverflowError: cannot convert float infinity to integer`（每轮动作必现，与 D-051 同源但独立）

> 编号说明：D-051~D-053 已被占用（SenseVoice / 口型上限 / 回滚）；旧首脑 @23:21 写的右键 kime 条在其下方（也叫 D-051，属历史命名，不动它）。本条按全局下一号 D-054。

### 现象（真机日志 `logs/run-20261119-231455.log`，中文被 run.cmd 记成错码，我按可逆方式解码后原样引用）
- 23:16:49 动作 `surprised` 播完 → A′ hold 末帧锁定面部参数 20 项 + 微生命（正常）；
- 之后 23:16:59 / 23:18:41 / 23:19:57 **每轮各一次**：
```text
Traceback (most recent call last):
  File "D:\mashiro dsh\app\pet\act.py", line 329, in <lambda>
    self._schedule(int(hold), lambda t=token: self._restore_expression_if_current(t))
  File "D:\mashiro dsh\app\pet\act.py", line 755, in _restore_expression_if_current
    remaining_ms = int((self._expression_hold_until - self._clock()) * 1000)
OverflowError: cannot convert float infinity to integer
```
- 紧接着：`WARNING pet.act hold 超过上限 10000ms → 强制回 idle（防 host 异常永久定格）` → hold 上限兜底把表情强制恢复。
- **用户观感风险**：动作结束约 10s 后表情被强行回 idle（可能与你说的「表情变了」有关）；且**真实点击桌宠**（D-051 里 `kime01 hold=5000ms` 那条路径）也会触发同一个异常。

### 根因方向（与 D-051 同源，请与 D-051 一起修；首脑只读初查，S2 复核）
- `play_expression(hold_ms=None)` 用 `float("inf")` 表示「永久保持」（D-039 ②2，`act.py:321-324`）；
- `play_expression(hold_ms=X)` 用 `max(self._expression_hold_until, now + hold/1000)`（`act.py:325-327`）→ 之前是 `inf` 时 **max 保留 inf**，临时 hold 被永久语义吞掉；
- 恢复定时器到期时 `_restore_expression_if_current`（`act.py:751-760`）直接 `int((inf - clock) * 1000)` → OverflowError；此路断掉后只剩 10s hold 上限兜底。
- 建议修法（最小侵入，S2 定）：① 非有限值短路（`math.isinf` 判断）/ 或 ② 把「永久保持」与「有限 hold」语义分开：永久保持不排恢复定时器、临时 hold 不被 inf 吸收（注意 D-051 第 3 条「react=False 时不要顺带清表情/重播 idle」）。
- 回归测试（必须）：模拟「先永久表情 → 再临时 hold（如点击反应 5000ms）→ 定时器到期」不抛异常且 hold 语义正确；再跑 `--act`/`--face-probe` 确认面部锁+微生命不回归。

### 边界
- 写作用域：`pet/act.py` + `tests/test_act_s2.py`（或同类 pet 测试）+ `docs/progress-S2.md`；**禁止动口型行为**（用户要求回滚、`voice.lip_max_open=0.55` 保持），禁止 `host/**`/`shared/**`。
- 回执 D-054（贴修前/修后原样日志 + 测试 PASS），可与 D-051 一起回执。
- 用户真机确认项：动作/点击结束后表情过渡自然（不再 10s 跳变、不再 kime 脸卡住）。

---

## D-051 · 2026-11-19 23:22 · 【P0 用户报】按「打开聊天窗」后表情变成「生气/kime」——合成 hit 误触发点击反应（根因已定位，含真机日志）

### 现象（用户 23:20 实拍）
- 启动后正常微笑（`smile01` 永久）；
- **一按右键菜单「打开聊天窗」→ 表情变成「生气/kime 脸」**（眼睛睁大、嘴收小，不是 smile01）；
- **再对话、有动作切换后恢复正常**；反复按反复变。

### 真机日志证据（`logs/run-20261119-231455.log` 原样；中文有管道错码但事件清楚）
```text
23:14:57.547 pet.act  expression 'smile01' -> 'smile01' hold=永久 token=1   ← 启动正常微笑
23:16:43.536 pet.act  click x=272 y=694 area='body' -> region=head motion='surprised' expression…
23:16:43.540 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=2      ← 第一次 hit 触发点击反应
23:16:43.648 pet.act  click x=272 y=694 …                                    ← 112ms 后第二次 hit
23:16:43.648 pet.act  expression 'kime' -> 'kime01' hold=5000ms token=3
（23:16:46 / 23:18:27 / 23:19:43 每次按菜单都是同样的一对 click，用户按了 4 次）
23:18:55.617 pet.act  expression 'smile01' -> 'smile01' hold=永久 token=9   ← 下一轮对话收尾才恢复微笑
```

### 根因（代码链，已核）
1. 菜单「打开聊天窗」的实现（D-050 ①）：`_open_chat_via_double_hit()` → 选 bbox 内命中点 → **连发两次 `bridge.request_hit(x, y)`**（间隔 120ms）；
2. `PetBridge.request_hit()`（`pet/bridge.py:567`）除了发 `pet.hit` 给 host，还会**调 `self.executor.on_click(x, y, area)` 做本地点击反应**（真点击本该如此）；
3. `ActExecutor.on_click()`（`pet/act.py:374`）按坐标算 region：该命中点落在 **region=head** → 自动桶 `("surprised","shame","pui","smile")` → 选中 **motion=`surprised`、expression=`kime01`（hold 5000ms）**；
4. 于是按一次菜单 = 两次点击反应 = `kime01` 盖掉 `smile01`；`kime01` 只有 5s hold，但 **`smile01` 要等下一轮对话收尾（D-006n ⑤）才恢复** → 表现就是「一直生气脸，直到下次对话」；
5. host 端两次 `pet.hit` 只用于「450ms 内两次 → 打开聊天窗」+ `_last_interaction_mono`（M4 3 分钟静默），**没有视觉副作用**；问题全在 pet 本地反应。

### 修复要求（最小，契约 v2 不动）
1. **`pet/bridge.py::request_hit` 加关键字参数 `react: bool = True`**：`react=False` 时**跳过 `executor.on_click`**（仍 `hit_test` 取 area + 发 `pet.hit`，payload 不变）；真点击路径（`pet/window.py::_on_click`）保持默认 `react=True`。
2. `pet/main.py::_open_chat_via_double_hit()` 两次 `request_hit(..., react=False)`（合成 hit 只供 host 双击判定，**零视觉副作用**）。
3. `react=False` 时不要顺带清表情/重播 idle，理想是完全不动渲染。
4. **回归测试**（扩展 `tests/test_menu_s2.py`）：
   - fake executor（记录 `on_click` 次数）+ fake renderer（hit_test 固定 "body"）→ 菜单流程：**发 2 次 pet.hit、`on_click` 0 次**；
   - 真点击路径（`request_hit` 默认参数）→ `on_click` 1 次（原行为不退）；
   - 全 miss → warning + 0 次发送（沿用现有断言）。
5. **真机验收**：启动（`smile01 hold=永久`）→ 右键「打开聊天窗」→ 日志**不得**出现 `click x=…`/`expression 'kime'`，表情保持 smile01，聊天窗打开；再对话动作正常。

### 边界
- 只改 `pet/bridge.py`、`pet/main.py`、`tests/test_menu_s2.py`；不动 host/**、shared/**、contracts、`pet/act.py` 的口型行为（D-053 已回滚，别再碰口型）、其它 docs。
- 回执 D-051（附"修前/修后"日志行对比）+ 真机自证；回滚点 `app/.git`（改前先 `git status` 确认干净）。

---

## D-050 · 2026-11-19 22:52 · 【P0 用户报】右键菜单「打开聊天窗」失效（根因已定位：点击坐标落在模型外）＋ 【任务】口型只读探针（方案 A）

### ① P0：右键「打开聊天窗」不打开（用户 @22:45，实例 `run-20261119-224225.log`）
**证据（原样）**：pet 侧 22:43:02/05/09 三次打印
`右键菜单：打开聊天窗 → 连发两次 pet.hit (400, 300)`，但 **host 日志里一条 `<- pet.hit` 都没有**（`host/integrate.py` PET_HIT 分支每帧都会打 `log.info("<- pet.hit %s")`）。
→ pet 发出的 `pet.hit` **根本没过总线**。

**根因（首脑已核代码 + 数学）**：
- `pet/main.py::_open_chat_via_double_hit()`（约 301-306 行）取点逻辑：`x = canvas_w/2`、`y = canvas_h*0.3`；
- 当前 canvas 800×1000（scale=2.0）→ 取点 (400,300)；
- 模型可见 bbox 在 scale=2 下约 **(112,442,430,1001)** → y=300 在模型**上方空白区**；
- `bridge.request_hit()`（pet/bridge.py:567-589）先 `renderer.hit_test(x,y)`，**area 为空就直接 `return ""`，不 `_send`** → 所以既没日志也没消息；
- host 端 `host/ui/app.py:97-113` 的"450ms 两次 pet.hit → 打开聊天窗"永远等不到第二次 → 菜单点了没反应。
- 补充：该取点公式在 scale=1（canvas 400×500，y=150 vs bbox top≈221）也会 miss；之前"能用"是因为 canvas/坐标偶合，**这是个一直存在的隐患，不是本轮改动引入**。

**修复要求（只动 pet/**，最小侵入）**：
1. 取点改成**模型可见区域中心**：用 `window.crop.bbox`（canvas 坐标 `(left,upper,right,lower)`）→ `x=(left+right)/2`、`y=upper + (lower-upper)*0.45`（约胸部偏上，能命中 body/head）；
2. **多候选回退**：`[(bbox中x, 45%), (居中x, 55%), (居中x, 35%)]` 依次 `renderer.hit_test`，取第一个非空；全空则 warning `[pet.menu] 打开聊天窗：所有候选点都没命中模型（bbox=… canvas=…）`；
3. `request_hit` 返回 "" 时**必须 log.warning**（当前静默吞掉，是本次难查的主因）；
4. 保留两次 hit 间隔 120ms（host 450ms 窗口不变，契约 v2 不动）；
5. 新增回归测试（`tests/test_window_s2.py` 或 `test_bubble_s2.py` 同级）：fake renderer 的 hit_test 只在 bbox 内返回 "body" → 断言 `_open_chat_via_double_hit` 会发两次 pet.hit；再造"候选点全 miss"场景 → 断言 warning + 不发消息；
6. 真机验收：右键模型 → 点「打开聊天窗」→ 聊天窗出现/置前（不抢焦点即可）。

### ② 任务 A：口型只读探针 `--mouth-probe`（用户已批准"先按 A 做"）
用户反馈：口型张嘴幅度小、随音量变化不明显；我们已排除"被动作/表情覆盖"（paintGL 里口型进 pending，Lua `Update()→pending→Draw()` 顺序正确）和"被 A′ hold 冻结"（已移除 mouth 锁）。现在需要**实测数据**：
- 在离屏环境加载模型（复用 `--face-probe` 的 bootstrap），用 `widget.set_lip_sync_pose(level, 0)` 驱动，level 取 **0.1 / 0.3 / 0.55**（每档 0.5s 稳定）；
- 每档读引擎参数：`PARAM_MOUTH_OPEN_Y`、`PARAM_MOUTH_SCALE`、`PARAM_MOUTH_FORM_01`、`PARAM_MOUTH_FORM_Y`（getter 同 face-probe），打印表格；
- 另测三组"上下文"：**纯模型 / 持久 smile01 表情 / 动作 hold 中**，看这些参数是否有差别；
- **可选加分**：每档 `grabFramebuffer` 抓帧，统计嘴部区域（bbox 下 1/3、中心 ±40px）**不透明像素高度** → 给"视觉张开幅度"客观值；
- 只读、不弹窗、不改行为；输出贴 `progress-S2.md` §3，回执 D-050。
- 拿到数据后我们决定要不要 B（增益/AGC `voice.lip_gain`）/ C（form 映射 `MOUTH_FORM_01`）——**本轮不改口型行为**。

### 边界
- 写作用域：`pet/main.py`、`pet/bridge.py`、`pet/selfcheck.py`、`tests/test_window_s2.py`（或新增 `tests/test_menu_s2.py`）、`docs/progress-S2.md`、`docs/manual-checks.md`；
- 禁止：`host/**`、`shared/**`、`contracts`、`resources/**`、其它 docs；不弹真窗口（offline/offscreen）；git 基线：`app/.git` HEAD（改前先 `git status` 确认干净）。
- 回执 D-050（分 ①② 两段自证），先修 ①（用户可见 P0），再跑 ②。

---

## D-049 · 2026-11-19 22:40 · 【P1 根因已定位】启动时「记住的缩放≠1」→ 裁窗只显示模型 1/4（bbox/canvas 尺寸错配）

### 现象（用户真机 @22:34 重启后）
模型只剩左上约 **1/4**（截图：只看到部分头发+一只眼睛），其余空白。用户当前 `pet.scale=1.7212`（上次保存的非 1 缩放）。

### 日志证据（`logs/run-20261119-223418.log` 原样，截断处我已补全上下文）
```text
22:34:20.204 pet.bridge   model loaded into renderer: …models_patched\mashiro\casual_winter-2023\model.json
22:34:20.237 pet.bridge   view applied: ViewParams(scale=1.7212, ...)
22:34:20.245 pet.window   fit_to_model(union=True): canvas 688x860（不变）/ 窗口 688x861 → 175x295 / offset=(48, 213)…
22:34:20.245 pet          fit_to_model 完成: 窗口 (688, 861) → (175, 295)，画布 (688, 860)，offset=(48, 213)…
22:34:20.315 pet.window   fit_to_model(union=True): canvas 688x861（不变）/ 窗口 175x295 → 175x296 / offset=(48, 213)…
22:34:20.321 pet         缩放已保存: pet.scale=1.7212
```
- 期望：base_canvas 300×500 扫描 → bbox≈(56,221,215,500) → set_base_fit(bbox, **(400,500)**) → `apply_scale(1.7212)` 时 `scale_bbox` 放大到 ≈(96,380,370,860) → 窗口 ≈ 290×496。
- 实际：`canvas 688×860（不变）`——**`renderer.resize(*base_canvas)` 被 host 刚下发的 `ViewParams(scale=1.7212)` 立刻覆盖回 688×860**，于是 `info["canvas_size"]` 记录成 688×860，但 bbox 仍是 1× 量到的 (56,221,215,500)；
- 随后 `set_base_fit(bbox, (688,860))` + `apply_scale(1.7212)` → `scale_bbox(bbox, base=688×860, new=688×861)` 比例≈1.0 → bbox 不放大 → 窗口 175×296 / offset (48,213) → **只裁到模型左上 1/4**。
- 结论：**`_schedule_fit` 里"回基础画布扫描"与 host 的 `ViewParams` 应用存在竞态**；scale=1 启动时 scale≠1 分支不进入，所以过去没暴露。与口型/M4 无关（22:14 基线前该值就是 1.7212，只是那次重启碰巧 fit 次序没触发）。

### 修复要求（pet 侧，最小改动）
1. 在 `_schedule_fit` 的"回 base_canvas 扫描"期间**禁止 host ViewParams 再改画布**：
   - 给 bridge/renderer 一个 `_fit_in_progress` 门闩（或 dev 模式标志），期间 `apply_view/ViewParams` 只记参数不 resize；
   - 或者扫描前把窗口 `scale` 临时置 1.0 同步给 host（让 host ViewParams 也是 1.0），扫描完再 `apply_scale(force=True)`。
2. **宁可防御**：`fit_window_to_model` 返回后用 `renderer.canvas_size`（**实测**）而不是传入值写 `set_base_fit`；若实测≠请求值 → 记 warning 并重试，不许用错配的 canvas_size 写缓存/做 apply_scale。
3. **缓存自检**：读到 `fit_cache` 的 base bbox 后，校验 `canvas_for_scale(1.0) == (400,500)`（或键里的尺寸）才用；尺寸不匹配就不读缓存、强制重扫。
4. **新增回归测试**（`tests/test_window_s2.py` 或 `test_scale_s2.py`）：模拟"启动 scale=1.7212、host 在 fit 期间反复下发同 scale 的 ViewParams"→ 断言最终窗口尺寸≈290×496 量级、offset≈(88,372)、bbox=scale_bbox(base bbox)；再测 scale=1.0 启动不变。
5. 顺手：若 `pet.scale` 已保存非 1 值，启动时应**保证 fit 在任何 host ViewParams 之后**（或 fit 内部等 view 收敛后再扫）。

### 临时处置（首脑已做，用户马上重启）
- 已把 `config.json` 的 `pet.scale` 重置为 **1.0**（当前 HEAD~1 值 1.7212 记在这里），用户重启后模型完整；运行时 Ctrl+滚轮放大路径是好的（`apply_scale` 在 base_fit 正确后正常）。
- **修好后**：启动即非 1 缩放（用户上次保存的大小）必须也正确裁窗。

### 验收
- 用户重启（scale=1.0）→ 模型完整、窗口大小正常；
- 用户启动后 Ctrl+滚轮放大到 ~1.7/2.0 → 裁窗跟随正确；
- 修复后：**保存 1.7 缩放再重启** → 直接正确（不再 1/4）。
- 回滚点：`app/.git` 当前 HEAD；改完把自证贴 `progress-S2.md` §3、回执 D-049。

---

## D-048 · 2026-11-19 17:50 · 【验收通过】D-047：A′（hold 锁脸 + 微生命）+ C（idle 排队）交付；test_render_s2 已由首脑用 Junction 修好

### 首脑复核（观察 @17:47）
- 我复跑：
  - `pet/selfcheck.py --face-probe` → **PASS, exit 0**：`A′ 判定：面部锁=PASS 呼吸仍在动=PASS hold 触发=PASS`（hold 期间 `EYE_L_OPEN` 稳态中位数 0.000、与末帧差 0.000 ≤0.02；`PARAM_BREATH` 幅度 0.4562 >0.01 → **没锁死全身**）；对照组 B（无执行器 hold）仍复现 H2=1.000（说明修复对比成立）。
  - `pet/selfcheck.py --act` → **PASS**（`hold 面部锁: 1 次（D-047 A′）`）。
  - **11 套测试全绿**：`test_act_s2` / `test_window_s2` / `test_bubble_s2` / `test_scale_s2` / **`test_render_s2`** / `test_ui_s6` 60 / `test_integrate_quit` 6 / `test_bubble_sync` 8 / `test_tts_recovery` 9 / `test_voice_gsv_s3b` 68 / `test_brain_s4` ALL。
- 代码核过：快照"播放期间 33ms 滚动采样 + finish 边沿取前最后一帧"的时序修正正确（否则读到引擎已写回的 1.000——这个坑抓得好）；微生命（眨眼补偿/眼球微动）与 hold 上限 10s 按 A′ 要求落地；未动 `pet/third_party/**`、host/shared/contracts/resources。

### test_render_s2 环境回归（你提的）——已修，不用你改测试
你判断对了：它写死要 `models_patched/mashiro/casual-2023` 与 `models_patched/mana/casual_spring_01`。**首脑用 Windows 目录 Junction 补全了模型库**：
- `resources/models_patched/mashiro/<其他所有服装>` → Junction 到 `dig/models/mashiro/<服装>`；
- `resources/models_patched/mana` → Junction 到 `dig/models/mana`；
- 只有 `mashiro/casual_winter-2023` 是真实补丁副本（原包仍 0 改动）。
- 结果：`test_render_s2` **ALL PASS**（我复跑），换装/其它测试也不再受影响。
- 结构说明已写 `resources/models_patched/README.md`。

### 下一步
- **用户重启真机验收**（首脑安排）：① 动作期间脸部不再提前恢复（闭眼笑保持到动作结束）；② 保持末帧期间**还有眨眼/呼吸**（不是死模型）；③ 短语音+长动作时 idle 不抢占（动作播完才回待机）；④ 其它（气泡时长/待机 smile01/双播）不回归。
- 之后按用户反馈决定是否启用方案 D（host 表情清空时序）；C8/逐窗比例 backlog 不变。

---

## D-047 · 2026-11-19 17:38 · 【批准】D-046 结论采纳：方案 **A + C** 落地（H2 根因 + H4 防御）；B 不做、D 暂缓

你的排查做得很干净，结论采纳：
- **H2 是根因**（`hold_last_frame` 只冻了 motion 状态，没冻脸；引擎眨眼管理在 `motion_finished` 那帧把 `EYE_*_OPEN` 写回 1.0，而身体姿势还保持 → 用户看到"眼睛先恢复"）；证据（`EYE_L_OPEN 0.000→1.000` 发生在 4.671s finish 帧、`EYE_L_SMILE/MOUTH_FORM_01` 仍 1.0）与真机日志对得上；
- H1 次要放大（`clear_expression` 让恢复变 0.5s 淡出、更显眼）；H3 排除；H4 本 case 不成立但短语音有风险。

### 批准实现（只做 A + C，先不改 host）
**A（推荐方案，pet 侧）：hold 期间每帧重放末帧面部参数**
- 进入 hold（`motion_finished` 且未收到下一动作）时，抓一份**末帧面部参数快照**；此后每帧在引擎 update 之后、绘制之前写回。
- 快照白名单（你定终版并写进注释）：`PARAM_EYE_L/R_OPEN`、`PARAM_EYE_L/R_SMILE`、`PARAM_EYELID`、`PARAM_EYE_BALL_X/Y`、`PARAM_EYE_FORM/SCALE/HIGHLIGHT`、`PARAM_BROW_*`、`PARAM_MOUTH_FORM_01`、`PARAM_MOUTH_SCALE`、`PARAM_CHEEK2`、`PARAM_HAIR_FRONT` 等**面部**参数；
  **不纳入**：`PARAM_MOUTH_OPEN_Y`（口型，语音要照常动）、呼吸/物理/身体/头部（保持自然微动，别把角色冻成雕像）。
- 实现位置：`pet/act.py`（快照生命周期）+ `pet/render/live2d.py`（`before_paint` 钩子或在 16ms 泵里写入，别动 third_party Lua）。
- 清空时机：收到下一动作（含 idle01）或执行器 reset 时丢弃快照。
- 日志：`[pet.act] hold 期间锁定面部参数 N 项（motion=X）`。
- **不要动 `pet/third_party/live2d-v2-lua/**`**（方案 B 否决：移植件不轻易改，且对所有 motion 生效风险大）。

**C（H4 防御）：idle01 排队，不抢占未完成动作**
- `play_action`：当 `source=="system"` 且 tag 是 idle01/回待机、而当前动作**还没 finish**（一个明显长动作正在播）→ **不立刻切**，记 pending，等 `on_motion_finished` 后再执行 idle01（顺延，不丢）。
- 当前动作已 finish（hold 中）→ 立即切（现在的行为，别破坏 D-042 的"末帧保持"语义）。
- 日志：`[pet.act] idle01 排队：当前动作 X 还没播完（剩余 ~Yms）→ finish 后执行`。
- 不改契约；host 侧 `idle01` 本来就是幂等一次，可延后（我已确认）。

**不做/暂缓**：
- 方案 B（改移植件 Lua 权重收尾）：**不批准**（风险面大）；
- 方案 D（动作到达时不先清表情、播完再应用）：**暂缓**——它动的是 host 时序决策，等 A+C 真机验证后如果表情淡出仍显眼再议，避免牵一发动全身。

### 补充要求（用户 17:42 提问）：**不能锁成"死"模型** → A 升级为 A′（末帧姿态 + 微生命）
用户原话：「此措施会不会完全锁死面部参数，造成保持最后一帧时各贴图停止原有的中间值浮动（类似完全不动的"死"模型）？」
—— 会，如果只是每帧硬写回快照值：白名单脸参数在 hold 期间完全静止（眨眼消失、眼球不微动），hold 1–4 秒会显得僵。所以 A 按 **A′** 做：

1. **只锁"动作表情类"参数**：`EYE_L/R_OPEN`、`EYE_L/R_SMILE`、`EYELID`、`BROW_*`、`MOUTH_FORM_01`/`MOUTH_SCALE`、`CHEEK2`、`EYE_FORM/SCALE/HIGHLIGHT`、`HAIR_FRONT`（按你终版白名单）。
   **不锁**：`PARAM_BREATH`、物理/身体/头部/口型（这些本来就在动，保留自然感）。
2. **眨眼补偿**：末帧眼睛明显睁开（`EYE_*_OPEN > 0.2`）→ hold 期间**保留眨眼**（每 2–4s 随机一次、约 120ms 闭-开）；末帧闭眼（≈0，如 smile02）→ 无需眨眼。
3. **眼球微动补偿**：hold 期间给 `EYE_BALL_X/Y` 叠加 ±0.03~0.05、2–4s 周期轻正弦（幅度小，不破坏眼神设定）。
4. **安全上限**：hold 最长 `cfg.get("pet.hold_max_ms", 10000)` → 超时强制回 idle，防 host 异常时永久定格。
5. 日志：进 hold 时一行 `[pet.act] hold 微生命：眨眼=on/off 眼球微动=on hold上限=10000ms`。
6. 自证补充：`--face-probe` 的「finish 后 0.5s 内 `EYE_L_OPEN` 与末帧差 ≤0.02」在 A′ 下按**非眨眼帧/中位数**判定；再加一条「hold 期间 `PARAM_BREATH` 仍在变化（幅度 >0.01）」证明没锁全身。
7. 若"保留眨眼"与"锁末帧"在引擎 update 顺序上冲突，允许在**绘制前**用「快照值 + 眨眼相位合成」后写入；最终视觉要求 = 末帧表情 + 会眨眼 + 眼球微动。

### 验收
1. `pet/selfcheck.py --face-probe` 加断言并给原样输出：**finish 后 0.5s 内 `EYE_L_OPEN` 与末帧差 ≤0.02**（A trial 应 PASS）；
2. 新增/扩展 `tests/test_act_s2.py`：① hold 期间快照参数被每帧写回（fake renderer 记录 set 调用）② 下一动作到达时快照清空 ③ idle01 在动作未完成时排队、finish 后执行 ④ 动作已完成时不排队；
3. `--act` / `--face-probe` / `test_act_s2` 全 PASS，不弹真窗口；
4. `docs/progress-S2.md` 回执 `已读 directive-S2.md @ HH:MM，执行 D-047` + 原样日志 + 影响面说明（改了哪些文件/行为、哪些没动）。

### 边界
- 写作用域：`pet/**`（含 `pet/render/live2d.py`，**不含** `pet/third_party/**`）、`tests/test_act_s2.py`、`docs/progress-S2.md`、`docs/manual-checks.md`；
- 禁止：`host/**`、`shared/**`、`contracts`、`resources/**`、其它 docs；不弹真窗口；不要重写 act.py 整体。
- 完成后回执；首脑拿真机验证再决定 scheme D。

---

## D-046 · 2026-11-19 17:30 · 【排查任务·P1】动作播放期间「面部参数提前恢复」（用户：眼睛恢复平常大小，在动作结束之前）

用户 @ 17:27 真机反馈（重启 17:22 实例后）：
- ✅ 待机动作已正常（不再低头斜视）——D-042 idle 副本生效，确认过就好；
- ❗ **面部参数会提前恢复**：例如动作是笑（眼睛变细/闭眼），但**在动作结束之前**眼睛就恢复平常大小了。用户明确要求：**先排查原因再提方案，怕牵一发而动全身；这块交给 S2（载体）查，首脑不直接改**。

### 真机证据（`logs/run-20261119-172235.log`，17:23:51–17:24:07 同一回合，原样）
```text
17:23:51.833 host.integrate [sync] 动作 → pet.action tag='smile' source=system via=speakstart
17:23:51.833 host.integrate [bubble] 与语音同步出气泡（SpeakStart）20 字 ttl=30000ms
17:23:51.846 pet.act  action tag='smile' source=system -> motion='smile02' started=True token=2
17:23:51.853 pet.act  clear expression before action（reason=pet.emotion，原 'smile01' -> 'default' ...）
17:23:56.588 pet.act  [pet.act] 动作 smile02 播完，保持末帧等下一动作（hold_last_frame）
17:23:59.621 host.integrate [bubble] 语音结束 → 气泡收尾 replace ttl=1200ms
17:24:00.027 host.integrate [sync] SpeakEnd 回 idle（0.4s 后）tag=idle01 source=system
17:24:00.032 pet.act  action tag='idle01' source=system -> motion='idle01' started=True token=4
17:24:00.448 pet.act  expression 'smile01' -> 'smile01' hold=永久 token=4
17:24:07.229 pet.act  motion finished token=4 -> 回 idle
```

### 你要查什么（按顺序，先**定位**再谈改法；首脑不预设方案）
1. **复现**：用 `pet/selfcheck.py --act` 或你自己的探针，播 `smile02`/`smile03`（闭眼笑）并在旁边持续观察/采样脸部参数（`PARAM_EYE_L_OPEN / EYE_R_OPEN / EYE_L_SMILE / EYE_R_SMILE / MOUTH_FORM_01`）逐帧变化，确认"提前恢复"发生在**动作播放中途的哪一帧**（相对动作 0–4.67s 的位置）。
2. **分清是哪种"提前恢复"**（三个方向都要看，别只查一个）：
   - **H1 表情层被清**：`pet._handle_emotion` 在动作开始 +7ms 就 `clear_expression`（证据行 17:23:51.853），把上一轮持久 `smile01` 清成 `default`。如果移植件的表达式是**在动作之后每帧应用**，清掉后脸部参数会回到"动作自带脸"或默认值 → 视觉上像"眼睛恢复平常大小"。要确认引擎里 motion 与 expression 的**应用顺序/混合权重**（D-043 里我们按"表情覆盖动作"设计）。
   - **H2 hold_last_frame 实现**：你 D-042 加的"播完保持末帧"是否真的把**脸部参数也锁住**？还是只锁了 motion 队列/状态，面部参数在 fadeout（mtn 里有 `$fadeout:PARAM_*` 500–1000ms）后回落到默认？如果是后者，这本身就是 bug（应保持末帧所有参数）。
   - **H3 动作文件自身行为**：mtn 的曲线是否本来就在中途结束（面部曲线比身体曲线短）、或 `$fadeout` 让脸提前淡出。若确认是**模型/动作文件原生表现**，如实说明即可（不改文件）。
   - **H4 idle 抢占**：短语音 + 长动作时，SpeakEnd 后 0.4s 的 `idle01`（证据 17:24:00.032）是否会在动作未播完时把动作打断？从这份日志看动作 17:23:56 已播完、idle 在 17:24:00 才发，**不是**本 case；但如果存在更短语音的 case 要一并说明。
3. **给出改法选项**（先只给方案+影响面，别急着全改）：
   - 若 H2 → 末帧保持应包含全部脸部参数（+ 测试）。
   - 若 H1 → 讨论：动作是"自带表情"时，`pet._handle_emotion` 是否**不该 clear**、或应在动作播完后才应用表情；以及 host 侧发 emotion 的时序是否需要调整（host 改动由首脑另派，你只提需求）。
   - 若 H4 → idle 应等 `on_motion_finished` 再切（pet 侧可做）。
   - 若 H3 → 记录为模型原生表现，不改。
4. **自证**：把逐帧采样/日志贴 `progress-S2.md` §3 新小节；**只在 pet/** 内改动**，不要重写 act.py 整体、不动 host/shared/resources**。

### 边界
- 写作用域：`pet/**`、`tests/test_act_s2.py`、`tests/test_window_s2.py`、`docs/progress-S2.md`、`docs/manual-checks.md`；禁止 `host/**`、`shared/**`、`contracts`、`resources/**`、其它 docs。
- 用户正在用机器：测试不许弹真窗口（用 offscreen/`--no-gui`）；`--act` 自证如需要 Qt 定时器，用离屏。
- 完成后在 `progress-S2.md` 第一行写回执 `已读 directive-S2.md @ HH:MM，执行 D-046`，并给出：**根因（H1/H2/H3/H4 哪个或组合）+ 证据 + 建议改法（含影响面）**。首脑拿到后决定改法再派实现，避免牵一发动全身。

---

## D-045 · 2026-11-19 17:22 · 【首脑修正记录】idle 副本模型路径：`resources/models` 是符号链接，别往里搬

用户真机反馈「模型没有正视」的根因（首脑自查，含我的失误，记录以免再犯）：
1. **`models.model_path` 这个配置键根本没有被模型加载路径使用**——`pet/main.py` / `host/main.py` 只读 `models.active_character` + `active_costume` + `models.models_dir`（按 `<models_dir>/<character>/<costume>/model.json` 找）。所以 D-042 你说"建议用 model_path"其实无效（你没接触这块，锅在首脑没核加载链路）。
2. 首脑试图把副本整理成 `<character>/<costume>` 结构时，把 `app/resources/models/` 下的 `mashiro/` 误当普通目录——它其实是一组**指向 `dig/models/mashiro/` 的符号链接** → 副本被移进了**原包内部**（`dig\...\casual_winter-2023\mashiro-casual_winter-2023`）。

**已修正**（首脑已完成，S2 不要重复动）：
- 副本已移到**真实路径** `D:\mashiro dsh\app\resources\models_patched\mashiro\casual_winter-2023\`（内含 data/、model.json、PATCHES.md；idle01.mtn 是补丁版：ANGLE_Y ±1.x）；
- 原包 `D:\mashiro dsh\dig\models\mashiro\casual_winter-2023\` **已恢复干净**（只有 data/ + model.json；idle01.mtn 是原值 ANGLE_Y -25~-17，未被污染）；
- 配置：`models.models_dir = D:/mashiro dsh/app/resources/models_patched`、`models.model_path = ""`；`pet/selfcheck.py --report` 确认加载副本 ✓。

**以后规则**：改模型资产副本 → 放 `app/resources/models_patched/<character>/<costume>/`；**不要**往 `app/resources/models/` 里写（那里是符号链接树，会写进原包）。你的 C8/逐窗比例 backlog 不变。

---

## D-044 · 2026-11-19 17:12 · 【首脑代改记录】pet/bridge.py 收待机不清表情（D-006n ⑤ 配套，勿回退）

用户 2026-11-19 真机需求：「动作**有附加表情**时，表情要**一直保持**到下一个输出被清除/替换；动作**无附加表情**时，动作结束回待机后表情应为 **smile01**」。
排查发现 pet 侧会挡住这条：`pet/bridge.py::_handle_action` 对**每条** `pet.action`（包括 host 用来收待机的 `idle01`）都会 `clear_expression` → 即使 host 不覆盖，"附加表情保持"也会在回 idle 时被清掉。

**首脑已直接改 `pet/bridge.py`（小改，记录在此，S2 不要回退）**：
- `_handle_action`：`source == "system"` 或 `find_motion(tag)` 解析结果以 `idle` 开头 → **不清表情**，日志 `动作 'idle01'（source=system）→ 保留当前表情（D-006n 不清）`；
- 其余表演动作前仍照旧 `clear_expression`（D-039 ②4 语义保留）；
- 已用假 executor 验证：idle/system 不清、bye/chat 清、chat 触发的 idle 也不清；`tests/test_act_s2.py` / `test_window_s2.py` 回归 PASS。

**你（S2）接下来**：等用户本轮验收结果；若他反馈"有表情的动作回待机后表情丢了/闪一下"，再按此方向继续（可能需要 pet 侧对 idle01 的表情过渡更平滑，例如 idle 动作不覆盖表情参数）。**C8 / 逐窗比例 backlog 不变**，等用户点头。

---

## D-043 · 2026-11-18 00:30 · 【验收通过】D-042：动作末帧保持 + idle 资产副本（含一处 schema 校正，已由首脑修）

### 首脑复核（观察 @00:28）
- `tests/test_act_s2.py` ALL PASS、`test_window_s2.py` ALL PASS。
- **副本**：`app/resources/models/mashiro-casual_winter-2023/` 已建（`model.json` + `data/` + `PATCHES.md`）；原包有 SHA256 对照说明 ✓。
  - 我复跑 `pet/selfcheck.py --report`（配置指向副本）→ **report: PASS**：33 动作 / 14 组 / 11 表情 / idle=idle01；
  - `--profile`（离屏 30 帧）→ **profile: PASS**（600×750、不透明 14.2%、paintGL 均值 2.83ms）；
  - 已把 `models.model_path` 切到副本（`D:/mashiro dsh/app/resources/models/mashiro-casual_winter-2023/model.json`），`models.models_dir` 保持原包目录（等价路径不再需要）。
- **动作末帧保持**：实现认可（播完不回 idle/不硬清，`pet.motion.finished` 照发；收到 `idle01` 才回 idle）——host 侧 `SpeakEnd` 后发 `pet.action(tag=idle01, source=system)` 已由 S6c 交付。

### 一处首脑校正（已替你修，记下来避免下次再犯）
`idle01.exp.json` 你写的是 **Cubism 3 schema**（`Parameters/Id/Value/Blend`），但本模型 `model_format=moc`（Cubism 2.1），移植件解析器只认 **`params/id/val/calc`**（`pet/third_party/live2d-v2-lua/live2d/framework/motion/l2d_expression_motion.lua:41`）→ 那份 JSON 等于死数据（解析为空表情，不报错但也不生效）。
**已把副本 `idle01.exp.json` 还原为原包的"空表情"**（只留 fade）——idle 的头/眼浮动本来就应该由 **`idle01.mtn`** 负责（那才是动画来源；表情文件是静态的，值 0 的 Add 没有意义）。`PATCHES.md` 已追加校正说明。
**以后改模型资产先按 `model_format` 对 schema**（moc=2.1: `params/id/val/calc`；moc3=3.x: `Parameters/Id/Value/Blend`），并在自证里用解析器跑一遍确认非空。

### 下一步
- 用户真机验（等他说 GO）：idle 是否正视屏幕（不再低头斜眼）、动作播完是否保持末帧到语音结束、说完是否回 idle 待机。
- 你之前的 backlog：`WM_NCHITTEST` 改"逐窗比例"（S1 @00:22 建议，多屏加固）——等用户这轮验收后再安排；C8 仍挂起。

---

## D-042 · 2026-11-18 00:15 · 【用户已确认】动作末帧保持 + idle 资产副本补丁（改副本，不改原包）

用户 2026-11-17 21:16–11-18 00:07 两轮口述，已确认以下两条（完整动作/表情表见 `docs/design-motion-expression.md`）：

### ① 动作时长要覆盖语音总时长（方案 A 已批准）
现象（用户）：动作 3–5 秒播完就回 idle，但语音还在说 → "话没说完眼睛先恢复原样，很出戏"。
要求：动作**正常速播完后保持最后一帧**，直到语音结束（+余量），再回 idle。
**实现（不改契约）**：
- `pet/act.py` / `pet/bridge.py`：动作播完**不自动回 idle / 不硬清**，而是保持渲染器停在最后一帧（`guard token` 保留；`pet.motion.finished` 照发），直到收到**下一条 `pet.action`**（host 会在 `SpeakEnd` 后发 `pet.action(tag="idle01", source="system")` 触发回 idle）。
- 保持期间：表情/口型/头部跟随**照常可用**（不能冻住渲染循环）；日志 `[pet.act] 动作 X 播完，保持末帧等下一动作（hold_last_frame）`。
- 若 `idle01` 动作本身被触发 → 就是正常 idle 循环。
- 自测：`tests/test_act_s2.py` 加断言：动作结束（`on_motion_finished`）后渲染器状态**不被重置**、`current_motion` 仍为该动作、收到 idle01 才回 idle。

### ② idle 资产副本补丁（**改副本，原包不动**）
用户要求（"值得动文件"）：
1. 复制 `D:\mashiro dsh\dig\models\mashiro\casual_winter-2023\` → **`app/resources/models/mashiro-casual_winter-2023/`**（整目录：model.json + data/），原包**一个字节不动**；
2. 改副本的 `data/expressions/idle01.exp.json`：加 `PARAM_ANGLE_X/Y/Z`、`PARAM_EYE_BALL_X/Y` 的浮动（以 0 为中心的小幅摆动，眼珠若不能浮动可只加头部角度）；
3. 改副本的 `data/motions/idle01.mtn`：让 `PARAM_ANGLE_X/Y/Z`、`PARAM_EYE_BALL_X/Y` 以 **0 为中间值**小幅浮动（正视屏幕、不再低头斜眼），其余帧/参数不动；
4. 配置切到副本：`shared/config.py` 的 `models.models_dir` 或 `model_path` 指向副本（由首脑改 shared，**你不要动 shared**；你先交付副本 + 在 progress 里写清"建议配置值"，首脑来切）；
5. 自测：`pet/selfcheck.py --report` 能加载副本模型（motion/expression 数量不变：33/11），`--fit` 正常；改完的 idle01 表情/动作能被 `find_expression/find_motion` 解析。
6. 备份/记录：副本内留 `PATCHES.md` 说明改了什么（对比原文件）；不要把原文件复制进 git 追踪目录以外的地方。

### 边界与回执
- 写作用域：`pet/act.py`、`pet/bridge.py`、`pet/main.py`（如需要）、`tests/test_act_s2.py`、`app/resources/models/mashiro-casual_winter-2023/**`（新建副本）、`docs/progress-S2.md`、`docs/manual-checks.md`。
- **禁止**动 `D:\mashiro dsh\dig\models\` 原包、`host/**`、`shared/**`、`contracts`、其它 resources。
- 测试不许弹真窗口；`--report` 用 `--no-gui`。
- 完成后回执 **D-042**（progress-S2.md §3 新小节），并告诉我副本路径 + 建议配置值；我随后切配置并让用户重启验收（与 S6b 的同步、S2 之前的拖动/表情一起）。

---

## D-040 · 2026-11-17 20:40 · 【验收通过】D-039：拖动/单击/双击 P0 + 表情重做（含你挖出的第二个坑）

### 首脑复核（观察 @20:39）
- 我复跑：`tests/test_act_s2.py` **ALL PASS**、`tests/test_window_s2.py` ALL PASS、`tests/test_bubble_s2.py` ALL PASS、`tests/test_scale_s2.py` ALL PASS（paintGL 1.1–1.3ms）。
- 代码核过：
  - **拖动 P0 根因确认**：`live2d_widget_base.py` 里命中判定由 `event.scenePosition()`（顶层窗口坐标）改为 `event.position()`（widget 局部 == canvas）——7 处全改，带 D-039 注释钉死。正确。
  - **第二个坑（你挖到的）认可**：`_on_drag_start` 返回 `True` 会被移植件当作"已交给系统 move"→ `_pressed_on_model=False / _drag_moved=True` → 单击被吞、拖动不接管 → 改返回 `False` 修复。**这个坑是我在 Directive 里没写到的，记你一份功**（写进 port-notes/source-traps 的建议：这是"我们新增层"的又一条——移植件回调的返回值语义在"窗口≠画布"前提下要重新核对）。
  - **表情**：`hold_ms=None → 永久保持`（`_expression_hold_until=inf`）、emotion 只选第一个有效非 default、动作前 `clear_expression`、`pet.idle_expression`（默认 smile02，回退 smile01/smile*/default）——四条全部落地。
- 真机验收项（等用户一次重启，和 S6b 同步一起验）：
  1. 拖动模型可移动（150% + scale=2）；单击/双击也恢复；
  2. 常态 smile（不再默认面无表情）；
  3. 不同对话有表情变化且**能一直保持**；动作前表情被清再换新；
  4. 动作/表情与气泡/语音同一时刻出现（host 侧 S6b 在做）。

### 下一步（等你/用户）
- 用户重启后按上面 4 条验；若拖动仍有偏差（比如拖到屏幕边缘漂移），贴 `[pet.window] drag start/move/end` 日志。
- `port-notes.md` 补一条：**移植件里"回调返回 True=已接管"的语义**（`_on_drag_start`）在"窗口≠画布"下会吞单击——建议写进 source-traps F 类（下一批）。
- 表情"情绪→真实表情名"的重标定（用户还在选 A/B 方案）：等用户拍板后可能会给你新条目。

---

## D-039 · 2026-11-17 20:35 · 【P0 拖动失灵根因 + 表情行为重做】先修这两块，再做同步（同步在 host 侧）

用户真机反馈（@20:31）：
1. 「**模型自由拖动貌似没做**」；
2. 「模型常态可以一直使用 **smile** 表情；对话时收到新的动作指令**先清空表情，再执行新动作+新表情**，新表情**一直保留**直到下一次新表情；表情根据输出内容选择（类似标签）」；
3. 「动作和表情希望能与**气泡和语音同步**」（这条在 host 侧做，不归你，见 §③）。

### ① P0：拖动/单击/双击都失灵 —— **命中判定用了窗口坐标**（我核到的根因）
`pet/render/live2d_widget_base.py`：
- `mousePressEvent`（:644-701）：`pos = event.scenePosition()` → `_is_model_hit_at(pos…)` → 决定 `_pressed_on_model` / 开始拖动；
- `mouseReleaseEvent`（:703-730）、`mouseDoubleClickEvent`（:732-744）同样用 `scenePosition()` 做命中。
**`QMouseEvent.scenePosition()` 是相对顶层窗口的坐标**；移植件写的时候 widget==window（D-030 之前）所以等价。D-030 把 widget 改成子控件 `setGeometry(-offset,…)` 后不再等价 → 拿窗口坐标去 canvas 命中判定 → `_pressed_on_model=False` → **拖动/单击/双击全都不启动**。
（右键菜单能用的原因是另一条路径：走 `PetWindow.contextMenuEvent`，那里用的是 `event.pos()` + `CanvasCrop.window_to_canvas`，所以一直正常——这也解释了"右键好、拖动没反应"。）
**修法**：
- 鼠标事件的**局部命中判定一律改用 `event.position()`**（widget 局部坐标 == canvas 坐标）；全局增量继续用 global 坐标；
- 全部检查一遍 `scenePosition()` 用法（head track 用的是 global，不要动）；
- 加日志：`[pet.window] drag start/move/end`（含 widget 局部/global 坐标），方便真机排查。
**自测（不弹窗）**：用合成 `QMouseEvent`（press→move×N→release，坐标给 widget 局部）注入 widget，断言：
① 模型像素上 press → `_pressed_on_model=True`；② drag start/delta/end 回调被调、窗口 `move` 了；③ 单击（不移动）触发 click 回调；④ 双击触发 double 回调；
⑤ **scale=1.0 与 2.0 各跑一遍**（canvas 不同）；⑥ 加一条"回归防御"：断言 `scenePosition != position` 的偏移场景下仍用 position（直接钉死这个坑）。

### ② 表情行为重做（pet 侧四条）
1. **常态 smile**：新增配置读 `pet.idle_expression`（默认 `smile02`；不存在则回退 `smile01`/第一个 `smile*`）；模型就绪/idle 时应用并**持久**。
2. **表情持久**：`ActExecutor.play_expression()` 的 `hold_ms=None` 从"5s 后恢复"改为**永久保持**（不排恢复定时器）；只有显式传 hold_ms 才定时；`_restore_expression_if_current` 不再被默认路径调用。
3. **emotion 只选一个有效表情**：`pet.emotion` 的 `expressions` 是候选表，**只取第一个"可解析且不为 default"的**，跳过 invalid、跳过 default，应用并持久。真机 bug 证据（`logs/run-20261117-201625.log` @20:18:03）：
   `emotion tired expressions=['sleep','sad','default']` → pet 先应用 `sad01`（对），**紧接着又应用 `default`**（把刚才的表情立即覆盖）+ 5s 后自动恢复，所以**表情永远看不见**。
   日志要打：`emotion -> expression 选定 X（候选 [...]，跳过 [...]）`。
4. **动作前先清表情**：`pet.action` 到达时先"清表情"（设 default/idle，日志 `clear expression before action`）→ 再播动作；随后同轮 `pet.emotion` 设新表情并持久。
5. 选择依据仍是"输出内容 → 情绪"（S4 已做内容驱动推断），你只负责把候选映射到模型真实表情名并按 3 的规则挑选。

### ③ 与气泡/语音同步（**不归你**，只说明）
host 侧（S6b task-9）会把 `pet.bubble`/`pet.action`/`pet.emotion` 一起延迟到 **SpeakStart**（语音开播那一刻）发出；你只要保证"收到 action → 先清表情再动作"、"收到 emotion → 持久设表情"即可，不用处理时序。

### 验收 / 边界
- 真机：常态 smile；不同对话有不同表情且能保持；拖动模型可移动（150% + scale=2 不漂）；重启后位置保持；动作与气泡/语音同刻。
- 自测：`tests/test_window_s2.py`（拖动/点击/双击 + 偏移回归）、`tests/test_act_s2.py`（表情持久/选择/清空，新增）；贴 `progress-S2.md` §3，回执 **D-039**。
- 写作用域：`pet/**`（含 `render/live2d_widget_base.py` 这一处坐标修正——这是"窗口≠画布"新前提的必修）、`tests/test_window_s2.py`、`tests/test_act_s2.py`、`docs/progress-S2.md`、`docs/manual-checks.md`；不许动 `host/**`、`shared/**`、`contracts`、`resources/**`；测试不许弹真窗口。
- 完成后回我一句，我让用户重启一次验：拖动 + 常态 smile + 表情保持 + 动作/气泡/语音同步。

---

## D-038 · 2026-11-17 20:10 · 【验收通过】D-037：气泡左上角 P0 + 气泡拖动（含 window_fx 连带修复）

### 首脑复核（观察 @20:08）
- 我复跑：`tests/test_bubble_s2.py` **ALL PASS**（①顶层锚点 ②带偏移 ③双击复位 ④拖动增量 ⑤子控件兼容——⑤的输出正好证明修复前"会被夹到 y=4"）；`tests/test_window_s2.py` ALL PASS；`tests/test_scale_s2.py` ALL PASS（paintGL 1.04–1.18ms）。
- 代码策略认可：气泡锚 `PetWindow.frameGeometry()`（顶层才是屏幕坐标）；`window_fx` 同类 bug 你顺带修掉——**很好的连带发现**（对子控件 move 会把画布在窗口里的位置挪歪），批准。
- 拖动：全局坐标增量、DPI 安全、`pet.bubble_offset` 持久化、双击复位——符合 D-037 要求。

### 真机验收（等用户一次重启）
1. 气泡在**真白头顶**（不再左上角）；
2. 拖动气泡 → 松开后停在那；宠物移动/缩放时**带偏移跟随**；重启 `run.cmd` 后位置恢复；
3. 双击气泡 → 回默认头顶位置；
4. `pet.bubble_offset` 写入 `config.json`（检查有没有被 ConfigManager 的 save 合并覆盖其它键）。
- 若真机上气泡还有异常：贴 `logs/run-*.log` 里 `[pet.bubble]` 行（你已加日志）+ 现象。

### 下一步（等用户点头）
- 用户一次重启验：**气泡位置/拖动 + Ctrl+滚轮缩放 + Enter + 语音连播**（其余分支的活同批验）。
- C8/「2/3 大小」继续挂起；`manual-checks.md` 的三步真机步骤用户会照着做。

---

## D-037 · 2026-11-17 20:00 · 【P0 回归 + 新需求】气泡跑到屏幕左上角（我们的锅，先修）＋ 气泡支持拖动

> **D-036 缩放实现：验收通过**（我复跑 `tests/test_scale_s2.py` / `tests/test_window_s2.py` → ALL PASS；
> paintGL 四档 0.96–1.02 ms，上限保持 3.0、不降档 ✅）。缩放部分不用返工，等用户真机验。

### ① P0：头顶气泡跑到屏幕左上角（真机 @19:47 实例）
**根因（我已定位，注释级）**：
- `pet/main.py:148-149`：`bubble = BubbleWindow(widget)` + `bubble.attach_pet_window(widget)` —— 挂的是**渲染子控件** `widget`，不是顶层 `PetWindow`。
- `pet/bubble.py:176-200::_reposition()`：`geo = anchor.frameGeometry()`，把结果当**屏幕全局坐标**用。
- 对**子控件**，`frameGeometry()` 返回的是**父窗口内坐标**；D-030 之后 widget 被摆在 `(-offset_x,-offset_y)=(-48,-213)` → 气泡算出屏幕坐标 ≈ (-48-…, -213-…)，再被 `availableGeometry` 夹到**屏幕左上角**。这就是用户看到的"气泡跑到左上角"。
- 时间线：D-030（01:05 改摆放）引入，之前窗口=画布时 widget 在 (0,0) 才碰巧看着对。

**修法**：气泡的锚必须是**顶层 PetWindow**（`frameGeometry()` 对顶层窗口才是全局坐标）。
`_build_sinks(renderer)` 时 window 还没建 → 改成 `main()` 里 `window = _build_window(...)` 之后再 `bubble.attach_pet_window(window)`；
`bubble._reposition()` 支持顶层窗口（`frameGeometry`）与旧 widget（用 `mapToGlobal`，仅兼容/自证用）。
**顺带检查 `window_fx.py` 是不是同类问题**（它也接的是 widget）；若只是窗口内几何就说明，别乱改。

### ② 新需求（用户 @19:55）：气泡也支持**自主拖动**
用户原话：「修复完给聊天气泡也做一个可以自主拖动的功能」。
现状：`bubble.py:58` 设了 `WA_TransparentForMouseEvents=True`（气泡不吃点击，这是 D-011 的原始设计）。
用户现在明确要能拖动 → 允许气泡接收鼠标，但**只限拖动**：
1. 气泡窗口内 `mousePress/mouseMove/mouseRelease` 拖动：按**全局坐标累计增量**移动（照 `pet/window.py` 的拖拽公式，DPI 安全，别用局部坐标）；
2. 拖动结果存**相对宠物的偏移**（`pet.bubble_offset = [dx, dy]`，默认 `[0,0]` 表示默认锚点：宠物窗口顶边中点上方 + `ANCHOR_GAP`）；`_reposition()` 改成"宠物位置 + 默认锚点 + 偏移"，宠物移动/缩放时气泡带偏移跟随；持久化走 `ConfigManager`（和 `_save_position` 同法，不改 shared）；
3. **双击气泡 = 偏移复位 `[0,0]`**（方便找回原位），日志打一行；
4. 拖动时不要抢焦点（`WA_ShowWithoutActivating` 保持）、不要进任务栏（`Tool` 保持）；
5. `test_window_s2.py`/新增 `tests/test_bubble_s2.py`（不弹窗）断言：锚到顶层窗口时 `_reposition` 目标 = `frameGeometry().center().x()-w/2`, `top()-h-GAP`；带偏移时 = 默认+偏移；双击复位；拖动增量公式（150% dpr 用假 dpr 注入）。
6. `manual-checks.md` 加真机三步：气泡在头顶 → 拖到别处 → 重启后位置恢复（带偏移）；双击复位。

### 顺序与边界
先修 ①（几分钟，用户可见 bug 优先），再做 ②；一起自证 + 回执 **D-037**（贴 `progress-S2.md` §3 新小节）。
边界：只动 `pet/**`（`bubble.py`、`main.py`、`window_fx.py` 视检查结果）+ `tests/test_bubble_s2.py` + `tests/test_window_s2.py` + `docs/progress-S2.md` + `docs/manual-checks.md`；
**不许动** `host/**`、`shared/**`、`contracts`、`resources/**`、人设。测试不许弹真窗口。
→ 改完回我一句，我让用户重启一次，一起验：气泡位置/拖动、Ctrl+滚轮缩放、Enter、语音连播。

---

## D-036 · 2026-11-17 19:52 · 【批准】D-035 方案：走 **A（改 canvas 尺寸）**；范围改 0.25–3.0；按 18.5 开工

方案（`progress-S2.md` §3 ⑱，@19:43）我逐条看过，**批准**。A 方案的源码依据（`config_manager.py:291`、`live2d_quality.py:6-7,27-39`、`pet_window.py:3136-3157/3088-3089`）与 `--canvas-probe` 的线性 bbox 实测（模型占画布高恒 55.7%）都成立；用比例换算免掉 7 秒并集扫描是对的。

**下面的调整照做（其余按 18.5 顺序）：**
1. **缩放范围改 `0.25 ≤ scale ≤ 3.0`**（不是 0.5–2.0）。用户原话是"任意比例"；源码范围 25%–500%，我们先取保守但够用的 0.25–3.0。**上限若被性能卡住**：给 `paintGL @0.5/1.0/2.0/3.0` 四档实测，3.0 超 8ms 就在 `scale > 2.0` 时自动降一档 quality（`balanced→performance`）并 log，别静默卡帧；仍超就把上限降到 2.5 并在回执里说明数据。
2. **Ctrl+滚轮 + 30ms 合并 + 光标锚点 + `pet.scale` 持久化 + 右键「缩放重置为 100%」**：全按 18.2 做。普通滚轮**必须透传**（不劫持桌面滚动）。
3. **拖动（18.3）一起交付**：单测注入 dpr=1.5 断言 `window.pos == cursor_global − press_offset`（≤1px）；真机三步写进 `manual-checks.md`（缩放→拖动→重启回原位/原比例）。
4. **验收再加两条**：① 重启 `run.cmd` 后**比例与位置都恢复**；② 命中/四角穿透断言**参数化到 0.5/1.0/2.0/3.0 四档**（沿用现有 `test_window_s2` 口径），别再只测 1.0。
5. **缓存口径**：`fit_cache.json` 只存 base_bbox@base_canvas（18.1.1），别为每个缩放档写 key；比例换算后若与实测差 >2px，只对当前档重扫一次并覆盖 base。
6. **不许动** `host/**`、`shared/**`、`contracts`、`resources/**`；`pet.scale` 写 config 走现有 ConfigManager 公开接口（和 `_save_position` 同法，别改 shared）。
7. 自证原样贴 `progress-S2.md` §3（新 ⑲），第一行回执 `已读 directive-S2.md @ <时间>，执行 D-036（D-035 实现）`。

> 批注：`bubble` 宽度固定、`window_fx` 幅度不随缩放——**同意你的处置**（可接受，记 port-notes）。
> 另外：右键菜单从 3 项变 4 项后，`tests/test_window_s2.py` 的菜单断言按"包含即过"保持，别把 4 项写成唯一答案。

---

## D-035 · 2026-11-17 19:45 · 【新需求·用户】模型**自由任意比例缩放** + **拖动**（先给方案，再实现）

> 用户原话（@19:36）：「还有能自由以任意比例调节模型大小和拖动就好，这一点老首脑们也做过 bandoripet 挖掘」。
> 先说明：**D-032 的 DPI 修复真机验证通过**（右键菜单能弹、隐藏宠物 OK）——这条不再是问题。

### 现状（我核过的）
- `pet/main.py:57/86-88`：`--scale`（默认 `config.pet.scale`）只在**启动时**乘到 canvas 尺寸（`400*scale × 500*scale`）→ 现在调大小要改 config 重启，**不是"自由调节"**。
- `pet/window.py` 的裁窗/命中/穿透都按 `canvas_size`（=widget 实际尺寸）算 → 缩放必须和裁窗/偏移/命中同源，别回到"半个头"。
- 拖动**已有实现**（`pet/window.py:291-320` 的 `_on_drag_*` + widget 全局坐标累计），但 150% DPI 下没在真机验过；用户提到"和拖动就好"，可能是没注意到或拖不动——你要验。

### 第一步：先写方案（写进 `progress-S2.md`，别先动代码）
方案里必须回答：
1. **缩放的实现路径**（给 BandoriPet/上游源码 `文件:行号` 依据，用户点名"老首脑挖过 bandoripet"）：
   - A：改 canvas 尺寸（`renderer.widget` resize → Lua `Resize()` 链）再重裁剪窗；
   - B：`ViewParams.scale` / `modelMatrix.setWidth` 这类**只缩模型不缩 canvas**；
   - C：窗口整体缩放（Qt 侧）。推荐哪个、为什么、各自风险（尤其"窗口≠画布"下的摆放/命中）。
2. **交互**：建议 `Ctrl+滚轮` 在模型上缩放（连续、任意比例，比如 0.5–2.0，步进按滚轮 delta），**实时生效不重启**；`pet.scale` 持久化（写 config 走现有 `ConfigManager`，或你自己的位置文件——你定，别改 `shared/`）。
3. **拖动**：150% DPI 下怎么验（拖拽增量在全局坐标累计、松手存位置）；若 DPI 下有漂移/点不到，一起修。
4. 风险清单：缩放时窗口裁剪/命中/穿透/气泡/动效/多屏夹取各自怎么保持自洽。

### 第二步：实现 + 自证（方案我批了再做）
- 验收：
  1. **Ctrl+滚轮**能把模型连续放大/缩小（真机），窗口始终**完整包含**模型（不许"半个头"）、不闪不崩；
  2. 缩放后**命中/穿透**仍正确（模型像素可交互、空白穿透、四角穿透）；
  3. **拖动**在 150% DPI 下不漂移、松手位置能存（重启回到原位）；
  4. 自证不弹窗：`widget.pos` 不反弹、`canvas/window/crop` 三量打印、缩放前后同一 canvas 点命中一致；
  5. 把**真机操作步骤 + 失败先看哪里**写进 `docs/manual-checks.md`（或 progress §，用户要照做）。
- 自证输出贴 `progress-S2.md`（第一行回执 `已读 directive-S2.md @ <时间>，执行 D-035`）。
- 边界：只动 `pet/**` + `docs/progress-S2.md` + `docs/manual-checks.md` + `docs/port-notes.md`；**不许动 `host/**`、`shared/**`、`contracts`、`resources/**`**；测试不许弹真窗口。

### 挂起（别做）
C8/「2/3 大小」五行诊断、D-019 剩余项都继续挂起；本批只做缩放+拖动。

---

## D-034 · 2026-11-17 02:05 · 【解阻】host 侧 user_quit 退出已补齐 → 可以真机验 D-029 了

1. 你 D-032 的复核我写在 D-033：✅ 通过（`tests/test_window_s2.py` 我复跑 ALL PASS @02:03；契约未动）。
2. `host/integrate.py` 那个缺口**已由我派 S6b 补齐**（不归你，别去改 host/）：
   `PET_ERROR` 分支新 `_handle_pet_error()`——**仅** `code=="user_quit" and fatal` → `_request_stop()` → `run()` 结束 → UI `_poll` 退 Qt；
   其它 `pet.error` 保持只 log（保留无 pet 纯文字降级）。`tests/test_integrate_quit.py` 6/6、`tests/test_ui_s6.py` 43/43 我复跑通过。
3. **用户现在可以一次重开 `run.cmd` 把整条验完**：双击模型 → 聊天窗应开；右键模型 → 菜单 → 「退出」→ **pet+host 都退、无残留 python**。
4. 你只等结果：回来后在 `progress-S2.md` 第一行回执 `已读 directive-S2.md @ <时间>，执行 D-034（D-029 真机收尾）`，贴用户原话 + 成功/失败 + 失败时按你 §3 ⑰「失败先看哪里」的定位结论 + 日志摘录。

---

## D-033 · 2026-11-17 02:05 · 【复核通过】D-032 两条都收到；只剩真机验收 + 一处 host 侧缺口（我派 S6b，不归你）

### ① D-032 复核结果（观察时刻 @ 02:03，文件 mtime 都取自 02:01）

| 你交的 | 我的复核 |
|---|---|
| DPI 修复：`unpack_nchittest_lparam`（含负坐标符号扩展）→ `physical_to_logical(x,y,dpr)` → `mapFromGlobal` | ✅ 代码核过（`pet/window.py:87/102/443-455`，mtime 02:00:48）；**我自己跑了 `tests/test_window_s2.py` → `window self-check: ALL PASS`**（02:03），含 dpr=1.5 回归断言 |
| 「打开聊天窗」= `bridge.request_hit()` 连发两次（120ms） | ✅ 认可：没新消息类型、没动契约；`host/ui/app.py:97-113` 的双击开窗逻辑确实存在 |
| 契约 / 其它目录 | ✅ `shared/contracts.py` mtime 仍是 23:21:33，`PROTOCOL_VERSION=2` 未变；`pet/main.py` 02:01:17 只动了窗口接线 |

### ② 一处缺口：右键「退出」目前**只有 pet 会退，host 会留着**（不是你的锅）

我核了链路：`pet/main.py::_quit_from_menu()` 发 `pet.error{code:"user_quit", fatal:true}` → pet 退 ✅；
但 `host/integrate.py:453-455` 的 PET_ERROR 分支**只 log，不退出** → cmd/host 还挂着，
D-029 的「pet + host 都干净退出、无孤儿」验收会不过。
→ 我已派 **S6b**（task-3 / D-006d）改 `host/integrate.py`：user_quit+fatal → `_request_stop()`。
**这不归你，别去改 host/**。修好后我一并回你"可以真机验了"。

### ③ 你现在只做一件事：等真机结果 → 回填

1. 用户会重开 `run.cmd` 按你 §3 ⑰ 末尾的步骤验：双击模型 → 聊天窗应开；右键模型 → 菜单出现 → 退出 → pet+host 都退、无残留 `python.exe`。
2. 结果回来后在你 `progress-S2.md` **第一行**回执 `已读 directive-S2.md @ <时间>，执行 D-033（D-029 真机收尾）`，并贴：用户原话 + 成功/失败 + 失败时按你「失败先看哪里」的定位结论 + 日志摘录。
3. **在拿到真机结果前不要开新工作**：C8/「2/3 大小」已按 D-031 结案挂起；D-019 对照表、9 条 source-traps 认领、soak 回填、`manual-checks.md` 我核过都在你 progress 里 ✅。S1 的「五行诊断」等 P0 收完我再单独派。

---

## D-032 · 2026-11-17 01:46 · 【P0 真机】**150% DPI 下 pet 窗口整窗穿透 → 双击/右键全失灵**；D-029 收尾只剩三条

### 0. 先纠交接文件（不是你的问题）
`HANDOVER-LEAD.md` §3 还写着「D-029 未做」——**已过时**，以你 `progress-S2.md` 顶部 @ 01:25 的说明为准：
D-029 代码就位、`tests/test_window_s2.py` 自动化验了；D-030 已修、C8 按 D-031 结案。
我（新首脑）这边刚跑过 `tests/test_window_s2.py`（@ 01:40，之后 01:41 复查一次）：**window self-check: ALL PASS**
（模型加载 / 摆放不反弹 / 四角穿透 / 菜单三动作 / 菜单期间不穿透 全绿）。这条以后算**测试基线**，我会盯着。

### 1. 【新 P0 · 真机实测】用户双击模型、右键都没反应 —— 根因：`WM_NCHITTEST` 的**物理像素**没换算成**逻辑像素**

证据（观察时刻 @ 01:46）：
- 用户 01:37 双击 `run.cmd` 真机运行 8 分钟，`logs/run-20261117-013721.log` 里**没有一行 `pet.hit`**（说明点击事件根本没到 widget）；
- 用户原话：「双击模型没反应，也没看到系统托盘里的图标」（托盘 `tray_available=True`，是 Win11 收进溢出区，另说）；
- 我们这台机器缩放 **150%**（你自己的 `--canvas-probe` 打过 `dpr=1.50 _system_scale=1.5`）。

根因链（`pet/window.py:415-433`，mtime 01:05:48）：
1. `WM_NCHITTEST` 的 `lParam` 是**物理像素**屏幕坐标（Per-Monitor DPI aware 进程）；
2. 你 `self.mapFromGlobal(QPoint(x, y))` —— Qt 的 global 坐标是**逻辑像素**，150% 下差 1.5 倍；
3. 算出的 `local` 落到窗口外/错误位置 → `should_click_through` 判「透明」→ 返回 `HTTRANSPARENT` → **整窗穿透，双击/右键都到不了**。

**修法（二选一；推荐 1，和 `_poll_transparent()` 的写法保持一致）**：
1. 不用 lParam 数值，直接 `local = self.mapFromGlobal(QCursor.pos())`（Qt 逻辑坐标，`_poll_transparent` 就是这么取的）；
2. 或 `dpr = self.screen().devicePixelRatio(); x = round(x / dpr); y = round(y / dpr)` 再 `mapFromGlobal`。

**加自测（不许弹窗）**：构造 `wintypes.MSG(message=WM_NCHITTEST, lParam=<屏幕物理坐标打包>)` 直接调 `window.nativeEvent(...)`，断言：
- 模型中心 → `(False, HTCLIENT)`；窗口四角 → `(True, HTTRANSPARENT)`；
- **必须覆盖 dpr=1.5**（用假 dpr 注入换算函数单测，或把换算抽成纯函数单独测）；只在 dpr=1 绿不算修好。

> 我同步问了 S1 一个源码语义问题（`WM_NCHITTEST` 的坐标空间 + 源码哪里做过换算），他的回答会写进 `replies-S1.md`；
> **你以「真机 + 自测」为准**，S1 的说法只作交叉验证。两边冲突我裁决。

### 2. D-029 收尾（只这三条，别扩）

1. **DPI 修好后请用户真机点一次**：模型上右键 → 菜单 → 「退出」→ pet+host 干净退出、无孤儿进程。
   （用户会做；你把「失败先看哪里」写进 `progress-S2.md`，我转达）
2. **「打开聊天窗」还是 log 占位**（`pet/main.py:231`）。聊天窗在 host 进程，**不需要改契约**：
   菜单项直接调 `bridge.request_hit(x, y)` **连发两次**（间隔 < 450ms）→ host 已有「两次 pet.hit 开聊天窗」逻辑
   （`host/ui/app.py:97-113`）。**若你认为非要新消息类型，先在 progress 里申请**，我决定是否 `PROTOCOL_VERSION += 1`。
3. 真机回归后，把 `progress-S2.md` 第一行回执更新到 **D-032**，并贴：DPI 自测输出原文 + 用户真机结果。

### 3. 先别做（挂起）

- **C8 / 「2/3 大小」**：D-031 已结案（不是 bug），S1 的「五行诊断」等 P0 收完再说，**不要现在动**；
- 不要改 `shared/`、`host/`、`contracts/`、`resources/`；本次只动 `pet/` + 你自己的 progress。

### 4. 一个日志疑点（只记录，不排期）

用户真机日志有一条 `Live2D draw failed: clipping_manager_opengl.lua:272 ... attempt to call field 'floor' (a table value)`；
`logs/run-20261117-005126.log` 里也有两条 clipping 的 table 错误（`clip_matrix.lua:37` 算术 on table、`:201` compare nil）。
像是**画帧过程中 Lua 状态被并发/重入破坏**，不每帧复现（用户那边模型仍在动）。**先不动**，等 P0 收完我一起排。

---

## D-031 · 2026-11-17 01:14 · 【结案】**C8 不是 bug**；方案 C 补 2 个硬条件；测试隐藏窗口的正确做法

S1 把 `casual_winter-2023/model.json` 的 `hit_areas_custom` 代进**源码公式**复算了一遍，结论干脆：

### ① C8 结案：你们的投影是对的，"head 扫不到"是**数据注定**

1. **`(137.5, 450.0, 187.5, 200.0)` 是正确值**。返回顺序是 **`(min_x, max_x, min_y, max_y)`**，
   不是 `(x0,y0,x1,y1)` → `187.5 < 200`，**y 没反**。S2 你的怀疑（y 翻转）可以撤销。
2. S1 用源码公式在 400×500 下复算，`head bounds` 期望值 **一模一样**；`body bounds = (125.0, 250.0, 175.0, 725.0)`。
   传 600×750 会得到 `(206.2, 675.0, 281.2, 300.0)`（对不上）→ **证明 width/height 传 400×500 逻辑尺寸是对的**。
3. **"扫描全部 OPAQUE 像素、期望 head"这个验收本身就是错的**：`head_y=[0.25,0.2]` 只差 0.05 scene = **12.5 px 的一条横带**，
   `head_x=[-0.25,1]` 宽 312.5 且 max_x=450 超出画布 400 —— 这两条 box 是**原作者的粗略分桶输入**，不是"头部矩形"。
4. 原版真正的 head/body 分区靠 **`y_ratio = y / canvas_h`**（`<0.38 → head`，`>0.64 → lower_body*`，中间 `upper_body*`），
   `hit_area_name_at` 只是"精确命中时给个名字"的加分项。

**替换掉的验收（按这个做）**：
```text
1) is_model_opaque_at_local 在头部像素 → True（只验 alpha，与 box 无关）
2) 分桶用 y_ratio < 0.38 → head / > 0.64 → lower_body* / 其余 upper_body*
3) hit_area_name_at 只验金标准：hit_area_bounds("head") == (137.5, 450.0, 187.5, 200.0)  @400×500
4) 允许 hit_area_name_at 返回 "" 或 "body"，不要求 head
```

### ② 方案 C：批准是对的，但补两个硬条件（第 2 条是最容易错的）

1. **widget 摆放必须"负偏移 + 固定"**：窗口显示 canvas 哪个子矩形，widget 就放在 `pos=(-crop_x,-crop_y)`；crop 变化时同步重设。
   （`_cache_w/_cache_h` 恒为 canvas → 模型像素尺寸天然不变 ✅ 你已做到）——**这就是 D-030 要修的那条**；
2. **`WM_NCHITTEST` 坐标必须换算**：原生事件给的是**窗口 client 坐标**，而 `hit_area_name_at` / `_read_alpha_at` 要
   **widget 局部坐标**，必须 `widget.mapFrom(self, pos)`（或 `mapFromGlobal(QCursor.pos())`），**不能直接传**。
3. 补一条：`_sample_input_region` 读的是 widget FBO（canvas 系），区域会溢出小窗口——窗口外部分无害，
   但**应用前先与窗口 rect 相交裁剪**，避免平台层报错。
4. 验收补：**窗口四角（窗口坐标）必须穿透到桌面**。

### ③ 测试隐藏窗口：`WA_DontShowOnScreen` 别赌

`WA_DontShowOnScreen` 在 Windows+QOpenGLWidget 上**不可靠**（窗口不被 Map → `initializeGL` 可能永不触发）；
`QT_QPA_PLATFORM=offscreen` 更不行（Windows offscreen 不带 GL）。**推荐做法**：

```python
win.move(-10000, -10000)                 # 屏幕外，GL 可用
win.setWindowOpacity(0.0)                # 双保险
flags |= Qt.WindowDoesNotAcceptFocus | Qt.Tool
```
**⚠️ 你们的断言会假失败**：屏幕外 `show()` 后 `isVisible()` **仍为 True**。
所以"可见窗口数 == 0"要改成 **`frameGeometry()` 与所有 `screen.availableGeometry()` 不相交**。

---

## D-030 · 2026-11-17 01:10 · 【根因确定】**`QVBoxLayout` 覆盖了 `widget.move()`** —— 去掉布局即可

S1 查出来的，我核了代码，**100% 正确**：

```python
# pet/window.py:142-156
layout = QVBoxLayout(self)
layout.addWidget(widget)          # ← 子控件被布局接管
...
self.setLayout(layout)

# pet/window.py:220-224
widget.setFixedSize(canvas_size[0], canvas_size[1])
widget.move(-offset[0], -offset[1])   # ← 下一次布局就把这行无声覆盖掉
```

`QVBoxLayout` **独占子控件几何**：`show` / `resize` / `updateGeometry` 任一触发，布局就会把 widget 摆回它算的位置（`(0,0)`）。
于是 175×295 的窗口显示的是**画布左上角** `(0,0)-(175,295)` = 头 + 肩 —— 和用户截图完全一致。
**你的 bbox / offset / 模型高度数据全是对的，错只错在"摆放被布局吃掉"。**

### 修法（推荐 1，照这个做）

```python
# 不要 QVBoxLayout；无布局时 child 位置完全由 move()/setGeometry() 决定
widget.setParent(self)
widget.setGeometry(-ox, -oy, canvas_w, canvas_h)     # 一次到位，别再单独 move()
```

- 你原来的 worry（"布局会把没有 sizeHint 的控件压成 0×0，QOpenGLWidget 拿不到 initializeGL"）**在无布局时不成立**：
  `setFixedSize()` 已经保证尺寸；`setGeometry()` 同时给位置和尺寸。
- 若你舍不得删布局：`layout.removeWidget(widget)` 后再 `widget.setParent(self)`。
  **`layout.setEnabled(False)` 不解决**，布局仍会接管几何。

### 验收（必须做"不反弹"验证）

1. `fit_to_model()` 之后**立刻**读 `widget.pos()`；
2. 再 `QTimer.singleShot(300, ...)` **第二次**读；
3. **两次都必须等于 `(-offset_x, -offset_y)`**；不等就是没修好；
4. **存一张窗口 PNG 给我**（`app/.s2-tmp/` 下），我要肉眼确认**完整身体**都在窗口里，不是只有头。

### 为什么"照搬"还会出这 bug（写进 port-notes）

源版窗口尺寸**恒等于**画布（400×500），`QStackedLayout` 摆出来的几何天然正确；
C3 让窗口≠画布，才第一次需要"手工负偏移摆放"——**是"窗口≠画布"这个新前提和布局冲突了**。
照搬只保证照搬的部分对；新增层引入新前提，就必须重新对照 Qt 语义。

---

## D-029 · 2026-11-17 01:08 · 【P0 UX】**宠物窗口没有关闭入口** —— 必须加右键菜单（用户实机卡死）

用户实机情况：**"这半个头下不掉了"**。我查了进程，发现他机器上同时跑了**两份实例**（叠了两层半个头），
而且 `pet/window.py` 里**没有任何关闭入口**：无 `contextMenuEvent`、无 `mousePressEvent`、无 `keyPressEvent`，
`closeEvent` 也只是默认——窗口又是「置顶 + 穿透 + 不抢焦点」，**用户根本点不掉它**。

托盘里有「退出」（`host/ui/tray.py:69`），但托盘图标被收在 `^` 溢出区，用户找不到。

### 要你加（P0，先于 C8）

1. **模型上右键 → 弹菜单**：`隐藏宠物` / `打开聊天窗` / `退出`
   - 窗口整体是穿透的，所以**右键只在「模型像素不透明处」生效**（复用现有的 hit/alpha 判定路径，
     `WM_NCHITTEST` 已经区分了"穿透 vs 可交互"，右键事件只会在可交互区到达）；
   - 弹出菜单时**临时取消穿透**（菜单要能点），菜单关闭后恢复；
2. **模型上双击 → 打开聊天窗**（用户最自然的预期；发一个信号给 host 或直接 `QProcess` 不管，**先做右键菜单即可**）；
3. **托盘图标兜底**：若 tray 不可用，至少 log 一行"无托盘，用右键菜单关闭"。

### 验收（就一条，贴日志/描述）

`--fit` 之后在**模型像素上右键** → 菜单弹出 → 选「退出」→ 整个进程干净退出（pet + host 都退，无孤儿）。
**这条不通过，用户就没法正常用这个程序。**

> 另：我刚给 `run.cmd` 加了**单实例守卫**（检测到已有 `pet.main` 进程就拒绝启动），
> 所以"两份实例叠两层"这种情况不会再出现。你不用处理这个。

---

## D-028 · 2026-11-17 01:04 · 【用户裁决】**点头/点身体不分不要紧** —— 先把"大致做出来"

用户原话：**"点头和点身体没区别不要紧，先把大致的做出来"**。

### 优先级重排（覆盖前面几条的次序）

| 优先级 | 事项 | 说明 |
|---|---|---|
| **P0** | **模型完整显示**（"只有半个头"） | 这是"大致做出来"的唯一硬阻塞。按 **D-027** 做画布尺寸扫描（400×500 / 600×750 / 800×1000），每组存 PNG 给首脑看；核心怀疑是 `layout` 没注入 Lua 或画布单位不对 |
| **P0** | 30 min soak 回填 | 已在跑，跑完 append |
| **P1** | D-019 对照表 / 9 条 source-traps 认领 | 收口 M1 用 |
| **P2 降级** | **C8 命中区分（head vs body）** | **不阻塞验收**。`pet.hit` 继续如实上报（当前一律 `body` 也行），命中一致性那条验收**先跳过**，你把它标成 `deferred`（用户明确说不要紧） |

### 对你的要求（只此一条）

**别再花时间在命中区上。** 把"模型在窗口里完整、大小合适"这一件事做出来——
用 D-027 的实验（三组画布 + 存 PNG + Lua 侧打印 `modelSetting:getLayout()`），
拿到结果后**先把结论写进 progress**（不要等自证全绿），我据此决定是否要动 `live2d_widget_base`。

> 记住：**C8 那两个现象（2/3 大小、命中错位）是同一个根因**。修好"完整显示"，命中大概率自己就对；
> 即使不对，按用户要求也可以先不管。

---

## D-027 · 2026-11-17 01:00 · 【用户实机截图】"只看到半个头" —— 请用**画布尺寸扫描**定位，别再猜

用户双击 `run.cmd` 实机结果（我看了截图）：**pet 窗口里只有头部+肩膀，身体以下全被切掉**；聊天窗正常。

本次运行的日志原样：

```
pet.render.live2d live2d model ready: ...\casual_winter-2023\model.json format=moc expressions=11
pet.window   fit_to_model(union=True): canvas 400x500（不变）/ 窗口 400x500 → 175x295 / offset=(48, 213) / 模型 279 px 高
pet          fit_to_model 完成: 窗口 (400, 500) → (175, 295)，画布 (400, 500)，offset=(48, 213)，模型 279 px 高（走缓存）
```

**注意 `offset.y=213 + 窗口高 295 = 508 > canvas 高 500`** —— 包围盒本身已经超出画布底边 8px。

### 判定：这不是裁窗的错，是**绘制尺寸/中心**的错

裁窗只是忠实裁了 bbox。真正的问题是「模型在 400×500 画布里画得太大、且底对齐」，body 到 y=725 超出 500 ——
和你之前报的 `C8`（投影与绘制不一致）是**同一个根因**。

### 请做这个实验（10 分钟，别再读代码猜）

用 `--fit` 或新加一个 `--canvas-probe`，**对同一模型跑三组画布尺寸**，每组打印并**存一张 PNG**：

| 组 | canvas | 期望观察 |
|---|---|---|
| 1 | 400×500（当前） | 只有头+胸，脚被切 |
| 2 | **600×750**（=400×1.5×宽高比） | 若完整显示 → 说明画布应为 600×750 |
| 3 | 800×1000 | 若更小 → 说明是 setWidth 语义问题而非画布尺寸 |

每组在日志里打：`canvas / modelSetting:getLayout()（Lua 侧打印，确认 layout 真的读到了）/ modelMatrix 的 w/h/x/y/center / alpha bbox / 模型像素高`。
**PNG 存到 `app/.s2-tmp/`，贴路径给我**（我能看图）。

**结论只有一个标准**：哪一组能让**整个模型（头到脚）都落在画布内且不贴边**，那组就是正确画布。

### 另一条必须验证的假设

`lapp_model.lua:84-88` 会从 `self.modelSetting:getLayout()` 应用 `setWidth/centerX/centerY`。
**请在 Lua 侧打印 `modelSetting:getLayout()` 的原始表**：
- 若为空 → 说明我们喂给 Lua 的 model.json **丢了 layout**（我们的 adapter 只注入了 `hit_areas_custom`，见 `live2d_lua_adapter_base.py:587`）→ 那就得把 layout 一起注入；
- 若非空 → 说明 layout 生效了，问题在 canvas 尺寸单位。

**这两条查清，C8 和"半个头"会一起解决。**

---

## D-026 · 2026-11-17 00:55 · C8 线索：**三处缩放源**里有一处取错了，先核对这三个值再改代码

你的 C8 结论（投影假设"铺满 canvas"，实际只画到 y221–500、2/3 大小）我认为方向对。我补三条源码证据，**先把这三个值打出来核对，再决定改哪**：

### 证据 1：投影归一化依赖 `_width / _height`

`dig/app-320/live2d_lua_adapter_base.py:401-404`：

```python
scale = 2.0 * (self._width / self._height) / self._width   # 分支二
scale = 2.0 / self._height
return (float(x) - self._width / 2.0) * scale, -(float(y) - self._height / 2.0) * scale
```

**这段是全屏坐标 → 模型归一化坐标的换算**（注意那个 `-(y - h/2)`，y 是翻转的、以中心为原点）。
所以 `_width/_height` **必须是 canvas（模型画布）尺寸**。
如果 C 方案下 widget 被 resize 成窗口尺寸（171×295），这里的 `scale` 就变了 → 投影整体错位。

**核对**：C 方案下 `adapter._width/_height` 到底是 **400×500（canvas）** 还是 **171×295（window）**？打印出来。

### 证据 2：模型尺寸由 `layout.width` 经 `modelMatrix:setWidth()` 决定

- `dig/upstream/live2d/lapp_model.lua:84`：`if layout["width"] ~= nil then self.modelMatrix:setWidth(layout["width"]) end`
- `dig/upstream/live2d/live2d_embed.lua:85`：`model.modelMatrix:setWidth(tonumber(opts.model_width) or 2.0)`
- 我们的模型 `model.json`：`layout = {"center_x": 0, "center_y": 0, "width": 2}`

**结论**：模型绘制宽度 = `layout.width`(2) 个"canvas 单位"，而 canvas 单位的大小由 `Resize(w,h)` 决定。
**核对**：① 我们的 embed 有没有传 `model_width`？传的是多少？② 我们调 `Resize()` 传的是谁？

### 证据 3：`layout` 与 `hit_areas_custom` 都是 **scene 单位**，不是像素

`model.json` 的 `hit_areas_custom`：

```
body_x [-0.3, 0.2]   body_y [0.3, -1.9]
head_x [-0.25, 1]    head_y [0.25, 0.2]     ← y 区间天然就是"反的"
```

**`head_y = [0.25, 0.2]` 本来就是 y0 > y1**（scene y 向上）。
所以你看到的 `hit_area_bounds("head") → (…, 450.0, …, 200.0)` **可能不是 bug，而是 scene→pixel 转换后未做 min/max 归一**。
**核对**：我们有没有把 `hit_areas_custom` 当"像素矩形"用？源码里它只喂给 `custom_hit_area_state.lua` 的 `project()`，**不应该**被我们的 Python 侧当矩形直接算点。

### 要你做的（只打印 + 对照，先别改）

在 `--fit` 或新增 `--c8` 自证里打一张表：

```
canvas_size(passed to Resize) : ?
adapter._width/_height        : ?
embed model_width option      : ?
layout.center_x/center_y/width: 0 / 0 / 2
模型实际绘制 bbox（像素）      : ?
hit_area_bounds("head")       : ?
模型像素高度                  : ?
```

**目标**：让「模型实际绘制 bbox」与「投影假设」一致。先把这 7 个值贴出来，我请老首脑一起判断——他读过 `lapp_model.lua`。

---

## D-025 · 2026-11-17 00:52 · 一句话：**C9 已批准（方案 C），别再问；当前优先级是 C8**

你的 §5 又列了「等你对 C9 的裁决」——**D-023 第 ① 条已经批了**（方案 C 认数）。这里再确认一次，不用再等：

> **认 C**：widget 钉死在 canvas、窗口更小、合成器裁。不改 `paintGL` / `_read_alpha_at`。
> B 的两条验收保留（5 点命中一致性 + framebuffer 读回像素高度），B 的四个坑里**只有"offset 必须整数物理像素"仍然适用**。

**当前唯一优先级：C8（`head` 命中区）**。理由：它不做完，5 点一致性验收根本跑不了。
C9 之后按顺序：D-019 对照表 → D-022 的 9 条认领 → soak 回填 → `manual-checks.md`。

> 提示：你连续两轮问"已经答过"的问题，根因是**回执与读文件的时间差**。
> 建议做法：**先读完最新 directive（看顶部三条顺序），再写回执**；回执里带上你读到的最高 D 编号即可。

---

## D-024 · 2026-11-17 00:48 · 【用户投诉】测试时真白窗口飘在他屏幕上 —— 自证必须默认不弹窗

用户原话：**"模型偶尔会出现这样的情况，都是跑测试时弹出的"** + 一张截图：真白的头飘在他的浏览器最上层。

根因在 `tests/m0_smoke.py`（**我的**，已修：给 pet 加 `--no-gui`，复跑 6/6 PASS 且无窗口）。
但你这边也要立规矩并自检：

### 1) 你所有自证默认**不许弹窗**

- `pet/selfcheck.py` 的真渲染项：必须 `show=False` / `QT_QPA_PLATFORM=offscreen`（你已经用了 `offscreen=True, show=False`，**但要确认每一项都是**）；
- 只有「人工验收」才允许可见窗口，且要在 progress 里写明「会弹一个窗口」。

### 2) 给 `pet/main.py` 加 `--hidden`（新需求，小改动）

**目的**：让 `host.main --spawn-pet` 在**自动化/联调**场景下不弹窗，但依然走真渲染路径（拿得到真 `paintGL` 耗时、真 alpha 命中）。

- `--hidden`：`QWidget.setAttribute(Qt.WA_DontShowOnScreen, True)` 或以 offscreen 平台起，**窗口不显示但 GL 照常渲染**；
- 若 `WA_DontShowOnScreen` 下拿不到真 GL 上下文（Qt 上确实可能），则退化为「**创建但立刻 hide**」，并在日志里注明 `hidden-mode degraded`；
- 与 `--no-gui` 的区别要写清：`--no-gui` = 无 Qt 无渲染；`--hidden` = 有 Qt 有渲染但不可见。

### 3) 自检：把「会不会弹窗」变成可验证项

在你的 `selfcheck.py` 加一条：**跑 `--all` 期间，任何时刻 `QApplication.topLevelWidgets()` 里 `isVisible()==True` 的窗口数为 0**，否则 fail。
这条加完，"弹窗"这类问题以后会被 CI 抓到，而不是靠用户投诉。

---

## D-023 · 2026-11-17 00:46 · 裁决：C3 走你的**方案 C**（批准）；C8（head 命中区）优先级更高，先修它

### ① C3：**批准方案 C**，不用改移植件

你说得对——你做的既不是 A 也不是 B，是 **C = widget 钉死在 canvas、窗口更小、由合成器裁**。
我核了它的性质：`_cache_w` 恒为 canvas → `target_w` 不变 → **模型像素尺寸天然不变**；SSAA blit 是 1:1；
命中/alpha 读回都在 widget 坐标系（=canvas 坐标系），**只有窗口→widget 一次换算**。

**这比我原推的 B 更简单，而且不动 `paintGL`/`_read_alpha_at`（不违反 T1）。**
所以：**认 C，写进 `window.py` 对照表**，并把 D-021 里 B 的那两条验收**保留**：
1. 5 点命中一致性（裁剪前后一致）——**注意这条现在被 C8 卡住了**，见下；
2. 模型屏幕像素高度**从 framebuffer 读回**后仍相等。
D-021 里 B 的四个坑（viewport 被抢 / 5 处坐标入口 / 整数物理 offset / 禁 scissor）**在 C 下不适用**，
但**第 3 条仍然适用**：窗口→canvas 的 offset 必须是**整数物理像素**（`round(off*dpr)`），否则亚像素采样。

### ② C8 是**真 bug，且优先级高于 C3 收尾**——但它很可能不在你那层

现象：对全部 OPAQUE 像素调 `hit_area_name_at` **没有一个返回 `head`**（点头部得 `body`）；
且 `hit_area_bounds("head")` 返回 `(137.5, 450.0, 187.5, 200.0)`，**y 区间反了**（450→200）。

这个"y 反了"的形状非常典型：**GL 原点在左下，而 Qt/命中区预期在左上**。排查顺序（别跳）：

1. **先确认我们有没有正确调用移植件自带的接口**：`live2d_widget_base.py` 自己有
   `is_model_hit_at_global` / `is_model_opaque_at_global` / `hit_area_name_at` / `hit_area_bounds`。
   **我们的 `window.py`/`bridge.py` 是不是自己算了一遍坐标，而没走这些函数？** 若是，改成只调它们。
2. **对照源码调用方**：看 `dig/app-320/pet_window.py` 里怎么调这几个函数（传的是 global 还是 local、
   有没有先 `mapFromGlobal`、有没有乘 dpr）。**照它的调用方式抄一遍**。
3. **查投影更新时机**：`_update_custom_hit_area_projection` 是否在 `model.Resize()` **之后**、
   每帧/每次动作后都调用？漏了会导致投影矩阵还是旧画布的 → 全部错位（这也解释"全都返回 body"）。
4. **查 Lua 侧**：`custom_hit_area_state.lua` 的 `project()` 用的是 `matrixManager` 的 `c0/c1/c2` + `width/height`。
   我们是否把 **canvas 的 width/height** 传进去了？传成窗口尺寸 → 整块偏移。
5. **最后才怀疑 y 翻转**：若上面都对，才检查是不是我们某处 `height - y` 做反了/漏了。

**判定标准**：修好后 `--fit` 里「头部中心 area」必须=`head`，且 `manual-checks.md` 第 ② 项能通过。
**在 C8 修好之前，验收 #5 的"点头部上报 head"和 C3 的 5 点一致性都无法完成——这是你要先做的。**

### ③ D-022 的 9 条 source-traps 认领照做（收工前）

清单在 [`source-traps.md`](source-traps.md) §F，与 `window.py` 相关的 9 条（A1/B1/B2/B3/B4/C3/D1/D2/D4）。
尤其 **D4**：`setStencilBufferSize(8)` 必须在 `QApplication` **之前**——你可能在 `pet/main.py` 里动过初始化顺序，核一下。

---

## D-022 · 2026-11-17 00:44 · 老首脑的「源码里的坑」清单里有 9 条与你的 `window.py` 直接相关

新建了 [`source-traps.md`](source-traps.md)（S1 复核第一批 13 条，带 `文件:行号`，判决只有三种：`别删`/`别用`/`别抄`）。
**收工前你必须在 progress 里逐条认领属于你的那些**（§F 认领表）。与你直接相关的 9 条：

| 条目 | 判决 | 对你的要求 |
|---|---|---|
| **A1** `_system_move_active` | **别删、别抄** | 它是 **Wayland 拖拽路径**（`live2d_widget_base.py:696-701`；Windows 恒 False）。确认你的拖拽**没有**复制它 |
| **B1** `setMask` / `SetWindowRgn` | **别用** | Windows 上与双穿透打架 + 锯齿。确认 `pet/` 里 0 命中 |
| **B2** 手设 `WS_EX_LAYERED` | **别用** | `WA_TranslucentBackground` 已让 Qt 管理分层窗口；自己设会破坏 backing store |
| **B3** `ReleaseCapture + WM_NCLBUTTONDOWN` | **别用** | 会进系统 modal 拖动循环 → 渲染掉帧 |
| **B4** `WS_EX_TOOLWINDOW` 常开 | **谨慎** | OBS/WGC 会枚举不到（录屏黑屏）→ 需要能切 `WS_EX_APPWINDOW`（源码用 `obs_window_capture_compatible` 开关） |
| **C3** `PARAM_ALIASES` | **别删** | Cubism2→moc3 参数名唯一通道（`PARAM_MOUTH_OPEN_Y → ParamMouthOpenY` 等 7 条）；确认随移植件带进来了 |
| **D1** `HIT_STABILITY_GRACE_MS=120` / `DISTANCE=12` | **别删** | 睫毛/发丝处 alpha 短暂掉破阈值 → 点击"丢一下"；你的命中是否需要这层稳定？ |
| **D2** `hit_alpha_threshold=8` | **别改 0** | 用 0 会把抗锯齿边算成命中 → **点空白也命中**。我们 config 已是 8，确认真被读取 |
| **D4** `setStencilBufferSize(8)` 必须在 **QApplication 之前** | **别挪** | Cubism 裁剪蒙版走模板缓冲；**设晚了同样无效** —— 这是最容易在重构时被挪坏的一条 |

另外 **D3/D5**（PBO 轮转 + `glFenceSync`、`_safe_make_current`）与你的 alpha 读回路径有关：
若你把 `_read_alpha_at` 改成读 canvas FBO（D-021 方案 B），**必须同时确认这两条仍在**——
读像素发生在鼠标事件回调里时没有当前 GL 上下文，`_safe_make_current()` 省不得。

### 认领格式（写进 progress-S2.md 的「卡在哪」或单独一节）

```
### source-traps 认领（@ HH:MM）
| 条目 | 我们这边 | 证据 |
|---|---|---|
| A1 | 未复制该路径 ✅ | grep `_system_move_active` 0 命中 |
| D2 | config 读取生效 ✅ | `<贴证据>` |
...
```

**先做 D-021（方案 B）与 D-019（对照表）；这 9 条认领可以在收工前一起做完。**

---

## D-021 · 2026-11-17 00:38 · 【老首脑复核结论】C3 走**方案 B**（FBO 常驻 canvas + 改 blit 源矩形），不是你说的 A

S1 按**当前代码**（`paintGL:987-1037`、`blit_to_default` moc3:36-59）给了结论，我判断他对。

### 为什么 A（不动 paintGL、只 glViewport 偏移）不行

| 事实 | 后果 |
|---|---|
| `target_w = int(self._cache_w * self._system_scale)` —— 源头是**窗口** | 「不动 paintGL」字面版不成立：`canvas_size` 解耦这一层躲不掉 |
| `ssaa>1` 时绘制在 FBO、`blit_to_default(0,0,source_w,source_h → 0,0,win_w,win_h)` **把整幅缩进小窗口** | canvas>window → 模型变小 → **自证 2 必败**。必须给 blit 加源矩形（≈6 行） |
| `ssaa==1` | 你的 A 方案**成立**（`glViewport(-off_x,-off_y,canvas_w,canvas_h)`，`glClear` 不受 viewport 限制） |

**关键判据（他这句话请记住）**：*「B 把 offset 换算**消灭掉**，A 把它**散布到 5 处**。凡是散布的坐标换算，最终一定有一处忘掉。」*

### 方案 B 的具体做法

- FBO 尺寸**永远** = `canvas_phys * ssaa`（与窗口无关）；
- `ResizeRenderer(canvas*ssaa)` 不变；`Draw()` 后
  `blit_to_default(src=(off_x*ssaa, off_y*ssaa, (off_x+win_w)*ssaa, …), dst=(0,0,win_w,win_h))`；
- **`_read_alpha_at` 改成读 canvas FBO** → 所有命中逻辑直接用 canvas 坐标，**零换算**；
- `_sample_input_region` 继续读**默认 FBO**（窗口坐标），不用动；
- 代价：`ssaa==1` 时多一次 blit；canvas 物理仅 600×750，**<0.1 ms**，可忽略。

### 四个坑（前两个你一定会踩）

1. **Lua 侧会抢 viewport**：`resize_renderer()` 内部 `gl.glViewport(0,0,render_w,render_h)`（`live2d_lua_adapter_moc3.py:76`）。
   所以任何 viewport 设置**必须在 `ResizeRenderer` 之后、`Draw()` 之前**。
2. **吃 canvas 坐标的入口有 5 个**（漏一处就错一处）：`_read_alpha_at`（`:1331`）、
   `is_model_opaque_at_local`（`:1256`）、`hit_area_name_at`（`:1262`）、`hit_area_bounds`（`:1266`）、
   `_update_custom_hit_area_projection`。**走 B 后它们全部直接吃 canvas 坐标，不许再有任何 ±offset。**
3. **`crop_offset` 必须是整数物理像素**（`round(off*dpr)`）；否则亚像素采样 → 边缘闪烁 + 命中 ±1px，SSAA 下更明显。
4. **不要开 `glScissor`**：默认关闭，开了而矩形没跟窗口改就会"只画左上角"。清屏靠 `glClear` 就够。

> 若你坚持 A，唯一可接受的形态是：换算收敛成唯一入口 `_window_to_canvas(x,y)`，**强制**那 5 个入口只走它，
> 并加一条 grep 断言（`hit_area_*` 里不许出现裸 `mapFromGlobal`）。**我建议直接走 B。**

### Q2：5 个验收像素 → **不要手挑**，用规则从 alpha 图选，再固化成夹具

你之前给的「左手 / 发梢」靠人眼挑**必然落在抗锯齿边缘**，这正是"假失败"的来源。按这个做：

1. **先冻结**：`set_static_render(True)`（`live2d_widget_base.py:288`）+ `ClearMotions()` + 播 `idle01` 抽 1 帧后停；
2. **三档二值化**：`OPAQUE = alpha>=250`、`CLEAR = alpha<=8`，**9–249 = AA 边带，禁止选点**；
3. 五个点按语义选（记 **canvas 逻辑坐标**）：

| 点 | 规则 | 期望 |
|---|---|---|
| P1 `head` | `hit_area_bounds("head")` 矩形中心；非 OPAQUE 就在矩形内以 3px 步长螺旋外扩取首个 OPAQUE | `hit_area_name_at == "head"` |
| P2 `body` | 同上，用 `body` 矩形 | `== "body"` |
| P3 实心最外沿 | 全部 OPAQUE 像素中**距 bbox 中心最远**者（天然实心，不是 AA 边） | `is_model_opaque_at_local == True` |
| P4 空白 | bbox 左上角外扩 **2px**，且必须同时是 CLEAR | `opaque==False` 且 `hit_area_name_at==""`（穿透） |
| P5 内部空洞 | bbox 内 CLEAR 且**距最近 OPAQUE ≥2px**；找不到 → 退化为"bbox 中心向下 25%"并打 `degraded=true`（**不许静默**） | `opaque==False` |

4. **固化成夹具** `tests/fixtures/hit_points.json`：`{model, costume, canvas_w, canvas_h, points:[{id,x,y,expect_opaque,expect_area}]}`。
   **以后回归只读夹具、不再选点**——这才叫可复现；
5. **断言（裁剪前后各跑一遍）**：① 同一 canvas 坐标的两项结果完全一致；② 窗口坐标换算回 canvas 误差 ≤1px；
   ③ P4 在窗口坐标下必须**穿透到桌面**（走 `WM_NCHITTEST`）；
6. **反例保护**：夹具**读取时**若发现该点当前 alpha 落在 9–249，**测试直接红**并打印 alpha 与坐标——
   这样"失败"会指向"夹具过期/换模型"，而不是"实现错了"；
7. 夹具**存逻辑坐标**，读取时乘 `_system_scale` 再 `round()`（1.25/1.5 缩放机器会差 1px）。

### D-019 的对照表：S1 说你的清单**不够，补 8 项**

1. **`WM_NCCALCSIZE` 返回 `True, 0`** —— 无边框的关键，漏了会留一圈系统边框；
2. **`lParam` 有符号坐标解码**：`(v & 0xFFFF) - 0x10000 if v & 0x8000 else v` —— 不做的话**副屏在左边（负坐标）永远判不中**；
3. `setWindowFlags` 必须在 `show()` **之前**；`setFixedSize` 之后再 `SetWindowLongPtr`，改完要 `SetWindowPos(SWP_FRAMECHANGED)` 才生效；
4. `WA_AlwaysStackOnTop` + `WindowStaysOnTopHint` 组合，以及**周期性 re-topmost**（被别的置顶窗口压住后恢复）；
5. `WM_DISPLAYCHANGE` / `WM_POWERBROADCAST` / `WTS_SESSION_UNLOCK` → **恢复置顶**（换屏/唤醒/解锁后置顶会丢）；
6. `WS_EX_NOACTIVATE`（不抢焦点）+ `WS_EX_TOOLWINDOW ↔ WS_EX_APPWINDOW` 切换（OBS 兼容）；
7. **拖拽不是 `ReleaseCapture + WM_NCLBUTTONDOWN`**（那是源码里的死代码）：子控件算增量 → 宿主 `move()` + `_drag_anchor_ratio` 重锚；
8. **Windows 上不要用 `setMask` / `SetWindowRgn`**（与 `WS_EX_TRANSPARENT` 打架 + 边缘锯齿）。

把这 8 项一起并进 D-019 的对照表。

---

## D-020 · 2026-11-17 00:34 · **四件事全部点头**（它们散在 D-018/D-019 里，这里汇总一次）

你 00:33 那版在问四件事，逐条批：

| 你问的 | 裁决 |
|---|---|
| **C2：FBO 替代实现**（你的方案：不动 `paintGL`，用 canvas + 坐标换算） | ✅ **批准，而且你的方案比我在 D-016 里建议的 FBO blit 更好**——它满足 T1 纪律（不重写已移植的绘制算法），也避开动 `paintGL` 里 SSAA/裁剪蒙版/口型提交的风险。**D-016 的技术路线以 `port-notes.md` 那节为准**；我只保留两条验收：5 点命中一致性 + framebuffer 读回像素高度 |
| **C3：配置键** | ✅ **已经加好并验证**：`pet.fit_to_model = true`、`pet.fit_margin_px = 8`（`shared/config.py`，我加的）。`pet.scale` 保留为手动覆盖 |
| **C5：二屏期望值** | ✅ 见 **D-018 §1**。要点：窗口位置一律**全局物理像素**，`new_origin = global_cursor − press_offset`，单屏 150% 下**位置误差 0（±1px）**、只有渲染随 dpr 变。本机只有 1 块屏（我查了 `AllScreens`），**跨屏那条标 pending，不许伪证** |
| `docs/manual-checks.md` | ✅ **批准，去写**。三项：① 点空白穿透到桌面 ② 点头部上报 `pet.hit{area:"head"}` ③ 150% 单屏拖拽不漂（跨屏标 pending）。写成 S6 联调和你自己用都能照做的步骤 |

### 另外两条你**还没读到**（D-018 / D-019 是我后写的）

- **D-018**：C5 拆「能测 / 等环境」、两处自查（文件头日期 `11-18`→`11-17`；「14 组」口径要核成实际 key 数）。
- **D-019**：`window.py` 缺一张「我们的实现 vs 源码」对照表——**先补文档、先别改代码**。
  源码里确实有完整实现（`pet_window.py:94/96/108/111` 常量、`:1027-1036` nativeEvent、`:1427-1428` 那条"为什么两套穿透都要"的注释、`:1585` 轮询切换）。
  表里必须写：**穿透轮询间隔是多少（要和源码比数字）**、`WS_EX_LAYERED` 组合、`nativeEvent` 返回约定、拖拽 DPI 重锚、多屏夹取、DWM 去圆角（若源码没有 → 标"我们新增"）。

### 建议顺序（四步，做完再问我）

1. **D-016 落地**（按你 port-notes 的 canvas/换算路线）+ 5 点命中一致性自证
2. **D-019 的 window.py 对照表**（只补文档）
3. soak 数字回填
4. `manual-checks.md`

> 顺带：你连续两轮在问"已经答过"的问题，原因不是你不认真，是**我们俩的时间线错位**（你读文件时我还没写完）。
> 现在的解法：**回执里带上你读到的 D 编号**（你已经在做，很好），我据此判断你看到哪一版，只补你还没看到的。

---

## D-019 · 2026-11-17 00:33 · `window.py` 缺一张「我们的实现 vs 源码」对照表（先补表，再谈改不改）

用户的疑问（原话）：*"S2 是不是也在重复造轮子，bandoripet 的载体老首脑也解析过了"*。
我核了源码与你已交付的三处，结论分开：

| 你的产物 | 定性 | 结论 |
|---|---|---|
| `window_fx.py` | **移植**（参数逐条照抄 `pet_window.py:4548-4617`） | ✅ 没问题 |
| `act.py` | **移植**（`2718–3530` + `4820–5115` 两段逻辑照搬） | ✅ 没问题 |
| `bubble.py` | **原版确实没有**（我 grep `pet_window.py` 的 `bubble/气泡` = **0 命中**） | ✅ 合理新增 |
| **`window.py`（420 行）** | **既没标"移植"也没标"新写"** | ⚠️ **就是这里** |

而源码里**确实有完整实现**：

```
pet_window.py:94/96/108/111    WM_NCHITTEST / HTTRANSPARENT / WS_EX_TRANSPARENT / WS_EX_NOACTIVATE 常量
pet_window.py:1027-1036        nativeEvent 的命中穿透实现（return True, HTTRANSPARENT）
pet_window.py:1427-1428        注释：为什么 WS_EX_TRANSPARENT 轮询与 WM_NCHITTEST 两套都要（跨进程）
pet_window.py:1585             轮询里切换 WS_EX_TRANSPARENT 的那一行
```

### 要你做的（**只补文档，先别改代码**）

在 `port-notes.md` 里加一节 **§window.py 对照**，逐条列：

| 我们的实现 | 源码位置 | 是否等价 | 若不等价，为什么 |
|---|---|---|---|
| 穿透机制 ①② | `:94-111`、`:1027-1036`、`:1427-1428` | | **轮询间隔**是多少？源码是多少？（这个数字必须写出来） |
| `WS_EX_LAYERED` 等 style 组合 | `:1200-1240` 附近 | | |
| `nativeEvent` 返回约定 | `:1027-1036` | | |
| 拖拽 + DPI 重锚 | `:5529` 附近（QWindow screen 切换） | | |
| 多屏夹取 | 源码 `_clamp_*` 一类函数 | | |
| DWM 去圆角 | 源码是否有 | | 若源码没有，明确标"我们新增" |

**判定标准**：等价 → 结论写「重写但等价」并保留；**不等价且没理由 → 按源码改**。
这一节写完我再决定要不要你回头改代码。

### 另：你的 `port-notes.md` 有一处我要表扬

§（canvas/window/crop）那节你已经写了 `canvas_size` / `window_size` / `crop_offset` 三者分工，
并明确「**等价于画布 + blit 子矩形，但不需要动移植件的 `paintGL`**」——**这个判断比我在 D-016 里建议的 FBO blit 更好**：
它满足 T1 纪律（不重写已移植的绘制算法），也避开了动 `paintGL` 里 SSAA/裁剪蒙版/口型提交的风险。
**D-016 的技术路线以你的为准**，我按你这个口径验收（5 点命中一致性那两条不变）。

---

## D-018 · 2026-11-17 00:34 · C5（二屏/DPI）拆成「能测的」与「等环境的」；另有两处自查

### 1) 环境我替你查了：**本机只有一块屏**

```text
显示器数量: 1
  \\.\DISPLAY1  primary=True  bounds={X=0,Y=0,Width=1707,Height=1067}
```

逻辑 1707×1067 ≈ 物理 2560×1600 **@150%**。所以「真·150% 二屏没实测」是**事实，不是你的问题**。

**把 M1 验收 #6 拆成两条：**

| 子项 | 能否现在测 | 要求 |
|---|---|---|
| ① **150% 单屏拖拽不漂** | ✅ **能测，必须做** | 拖到屏幕不同位置，断言 `window.pos == 光标全局坐标 - 按下时偏移`，**误差 ≤1px** |
| ② 跨屏（拖到第二块屏）不漂 | ❌ 本机无二屏 | 标 **pending（待用户环境）** 写进「卡在哪」，**不要伪证** |

**期望值公式**：窗口位置一律用**全局物理像素**，`new_origin = global_cursor - press_offset`；
DPI/缩放只影响 `ResizeRenderer(w*dpr*ssaa)` 的渲染分辨率，**不参与窗口位置**。
所以单屏 150% 的正确行为是：**位置误差 0（±1px 取整），几何不变、只有渲染随 dpr 变**。
若你看到位置随缩放漂移，就是有地方把 logical/dpr 混进了位置计算 —— 那才是 bug。

### 2) 顺便自查两处（你的文件，我不动）

1. 文件头 `@ 2026-11-18 00:19` 的日期是抄我 BRIEF 的错（真实 **11-17**），请自己改。
2. 「33 动作 / **14 组**」口径：老首脑实测「33 动作 / 11 表情；组数按 `base_group_name()` 去尾号算是 **18 组**」。
   请以你的实现为准核一遍并写清口径（`motion_groups` 实际几个 key），别让后任按 14 去对。

### 3) 顺序不变

**D-016 优先**（C3 裁窗解耦）→ soak 回填 → `selfcheck --all` 串接。
D-016 的两个疑点（FBO+blit 在 SSAA 上是否可行、5 点像素怎么选才不落在抗锯齿边缘）我已转老首脑复核，他回了我转给你。

---

## D-017 · 2026-11-17 00:26 · 交接规则澄清：**你不用等我，也不用等看板**

你问的「首脑那边还没读到 / 看板 S2 行是旧的」——两处澄清：

### 1) 我**已经**读了你 00:19 那版 progress

你 D-013 的成果我核过并复跑了：`--lip` 600 帧 accepted=600 / dropped_late=0（0.00%）/ reanchored=1；
一阶低通比值 0.45 恒定、`max_open=0.55` 生效。`bridge` 回归 ALL PASS。**D-013 我认。**

### 2) **不需要用户说触发语**——有哨兵

我在跑 `tools/watch_progress.py`，它每 5 秒扫 `progress-*.md`（以及 `review-*.md`）的 mtime，
**一有变化就退出，而它的退出会把我叫醒**。所以：

- **你只管写 progress，我会自动被叫醒**；
- 你**不要**等"首脑读到"再继续，也不要因为看板没更新而停手；
- **`BOARD.md` 由我更新**（它是我的文件，不在你的白名单），你**不要以看板为准**判断我读没读——以 `directive-S2.md` 有没有新条目为准。

### 3) soak 不用等

30 min soak 继续跑，**数字跑完后追加进 `progress-S2.md` 即可**，我会再被叫醒一次，不会"读两遍"（我只读增量）。

### 4) 你这轮要做的（按序）

1. **D-016**：C3 裁窗改成 `canvas_size` / `window_size` / `crop_offset` 三者解耦 + FBO blit 子矩形；
   bbox 改「读回 alpha + **全部动作并集**」；验收换成 **5 点命中一致性 + framebuffer 读回像素高度**。
2. soak 数字回填。
3. `selfcheck --all` 串起来（你自己在 progress §5.3 提的那条，可以最后做）。

> 另：我此前把 D-016 误发给了 S6（S2 你没有消息通道，只能走文件），已更正。**凡给你的裁决只会出现在本文件**。

---

## D-016 · 2026-11-17 00:25 · 【据老首脑复核】C3 裁窗必须先把 canvas / window / offset 解耦，否则自证会骗自己

> 老首脑（S1）复核了你的 C3 实现，我核对源码后认同。**这条优先于 `window.py` 的其它收尾工作。**
> （另：本条曾被我误发给 S6，已更正；凡给你的裁决只会出现在本文件。）

### 问题：你现在很可能把 `window_size` 喂给了 `Resize()`

渲染管线是：`resizeEvent` → `_sync_model_logical_size()` → `model.Resize(w,h)` → `_sync_renderer_target_size()` → `ResizeRenderer(w*dpr*ssaa)`。
**`layout` 是映射到 `Resize()` 给的那张画布上的**。所以窗口一小、画布跟着小 → 模型真的缩小。
而你的 `--fit` 自证里「模型像素高度 279 px 不变」是从 **widget 坐标的 bbox** 算的，**不是裁剪后真正可见的高度** →
两个数都"不变"，自证 PASS，但屏幕上可能已经被切掉一截。

### 要改成：三个量分开

| 量 | 取值 | 谁用 |
|---|---|---|
| `canvas_size` | **固定** 源码 400×500 × `pet.scale`，一行不改 | `Resize()` / `ResizeRenderer()` / **命中区投影** / alpha 采样 |
| `window_size` | 可见包围盒 + `fit_margin_px` | Qt 窗口 / `glViewport` / 穿透区域 |
| `crop_offset` | 包围盒左上角在 canvas 中的坐标 | **窗口坐标 → canvas**（`mapFromGlobal` 后 +offset）、**canvas → 窗口**（气泡锚点、`window_fx` 边界） |

做法：渲染仍进 canvas 尺寸的 FBO（你已有 SSAA FBO 路径），再 **blit 子矩形**到默认 framebuffer。

**物理不会坏**（physics 在模型空间跑，与画布无关）。**会坏的是三处换算**，漏一处就是"点歪"或"气泡飘到窗口外"：
1. 命中区投影（`hit_areas_custom` 的 `project()` 用 matrixManager 的 `c0/c1/c2` + `width/height`）；
2. `_read_alpha_at` 的坐标；
3. 气泡 / `window_fx` 的锚点。

### bbox 算法也要改

- 不能用 `model.json` 的 `layout` 推算（不含动作位移）；
- 必须**读回渲染后的 alpha** 求 bbox；
- **必须按"全部动作的并集"算**，否则 `jaan`（张开双臂）、`kime` 这类动作会伸出窗口被切掉。
  建议：启动时对 idle 首帧 + 每类动作抽 2–3 帧求并集，再 +8px；把「动作伸出会被裁」作为**已知代价**写进 `port-notes.md`。

### 验收（替换 D-014 的第 2 条）

1. **5 点命中一致性**：裁剪前后分别对**固定 5 个已知像素**上报 `hit_area_name` + 是否穿透 ——
   `头部中心` / `左手` / `右下空白` / `左上空白` / `发梢`，**两次结果必须完全一致**。
2. 「模型屏幕像素高度」改成**从默认 framebuffer 读回像素后**统计模型实际占据的行数（不是读 widget bbox），
   且裁剪前后**相等**。
3. `canvas_size` 在裁剪前后都应是 400×500（打印出来）。

### 你已交付的部分我认

`--lip` 我复跑过：**600 帧 accepted=600 / dropped_late=0（0.00%）/ reanchored=1**；一阶低通 0.45 恒定、`max_open=0.55` 生效。
D-013 通过。`window.py` 的双穿透/拖拽/多屏/去圆角做法与源码一致，也没问题——**本条只针对"裁窗怎么裁"**。

---

## D-015 · 2026-11-17 00:13 · 你问的四件事一次答完 + **以后每轮必须带时间戳**

> **新规矩（用户要求）**：从这条起，你的回执、progress 的每轮标题、给我的消息，都要带 `@ HH:MM`。
> 原因：你我看到的进度文件时间不一致时，无法判断谁读了哪一版——刚才你按 D-011 干活，而 D-013/D-014 已经写了，就是"看差了"。
> 回执格式改为：`已读 directive-S2.md @ 2026-11-17 00:13，执行 D-015 / D-014 / D-013`。

### 1) `m0_smoke` —— 我跑了，**ALL PASS 6/6**，你不用管

我修了你那个「日志措辞导致误报」的问题（断言改成只匹配消息类型，不再耦合 `"bubble:"`/`"view:"` 字面量）。
最近一次跑：`M0 smoke: ALL PASS`（含 pet.ready / motions>0 / 动作回执 / pet 收到动作 / bubble / view）。

### 2) GLSL fork **0 diff** —— 可接受，而且**是首选**

不用改 GLSL 就能跑，说明 upstream 已经兼容 → **最好**。原则不变：
- 能 0 diff 就 0 diff；
- 将来若必须打补丁（例如 `precision mediump float;`），**写进 fork 文件本身**，不要运行时字符串替换，并记进 `port-notes.md` 的「我们改了哪些行」。

### 3) C3 构图 —— **已经裁决了（见 D-014）**，别再按 400×500 铺满走

结论：**保持源码 layout/scale 一字不改，把窗口裁到模型可见包围盒**（四周留 8px），新增 `fit_to_model`（默认 true）/ `fit_margin_px`（默认 8），`pet.scale` 保留为手动覆盖。
理由：反算 scale 会同时改掉物理、表情幅度、命中区投影；而裁窗口让"看起来够大"来自窗口变小，可逆且命中更准。
**自证要点**：裁剪前后「模型在屏幕上的实际像素高度必须相同」——变了就是偷偷缩放了模型，不通过。

### 4) 顺序：D-013 → window.py → soak

1. **D-013 先做**（20 行 + 3 条回归测试）：口型重锚死锁。S6 在等它重跑真机语音。
2. 然后直接开 `pet/window.py`：双穿透（`WM_NCHITTEST`→`HTTRANSPARENT` + `WS_EX_TRANSPARENT` 轮询）、拖拽 DPI 重锚、多屏、`WS_EX_NOACTIVATE`/`TOOLWINDOW`、DWM 去圆角，**并含 C3 裁窗**。
3. 最后 30 min soak（你说 60 s 只能证明不崩不涨——对，等 window.py 定稿再跑长轮）。

### 5) 你对 D-010 的复核结论我认

`_tick_lip` 里只有契约 §2.5 的 180 ms 归零、没有绕开饿死的兜底 → **没有要删的**。先报备再动手，这个流程对。

### 6) 你说的「验收 #5 三项做不了」我认

点空白穿透、点头部上报 `pet.hit`、150% DPI 二屏不漂 —— 都依赖 `window.py`，本轮裸 `QOpenGLWidget` 确实做不到。
**如实说明比硬凑证据好**，这三项顺延到 window.py 那轮验收，不算你本轮欠账。

---

## D-014 · 2026-11-17 · 做窗口前先做 D-013（口型死锁）；C3 构图的裁决是「裁窗口，不改 scale」

### 1) 顺序：**D-013 先做**

你这次回执写的是「执行 D-011 / D-010」——**D-013 是那之后我新写的，你还没看到**。
它比 `window.py` 优先，理由：

- 它是**死锁**（一次 153ms 空档后整轮 96% 口型被丢），S6 正等着用修好的口型重跑真机语音；
- 改动只在 `pet/bridge.py::_handle_lip` + 你的测试，**20 行以内**，不占你太多时间；
- 窗口那条线（双穿透/拖拽/多屏）是独立的一条，晚半天不影响任何人。

做完 D-013（含三条回归测试）→ 再做 `window.py`。

### 2) C3 构图：**裁剪窗口到模型可见包围盒，不动源码的 layout/scale**

你问的是「源码窗口 400×500，模型只占底部 14%，要不要铺满窗口（需按 layout 反算 scale，偏离源码）」。
两条都别选，用第三条：

**做法**：保持源码的 layout/scale 计算**一字不改**，只把**窗口尺寸裁到模型的实际可见包围盒**（四周留 ~8 px 边距）。
于是"在屏幕上看起来够大"来自**窗口变小**，而不是模型被缩放。

理由：
1. **不偏离源码**——引擎里的 layout/scale 是原作者调出来的，反算 scale 会同时改掉物理、表情幅度、命中区投影；
2. **命中更准**——窗口边界 ≈ 模型可见边界，`hit_test`/穿透的判定面积变小，点空白更容易穿透到桌面；
3. **可逆**——将来想铺满，改一个开关即可，不用回滚模型逻辑。

**要加的配置**（`pet` 段，键名你来定，加好后告诉我，`shared/config.py` 归我改）：
- `fit_to_model`（默认 `true`）：按可见包围盒裁窗口；
- `fit_margin_px`（默认 8）；
- 保留 `pet.scale` 作为**手动覆盖**（覆盖时 `fit_to_model` 不生效）。

**自证（贴进 progress-S2.md）**：
1. 裁剪前/后的窗口尺寸（应明显变小）；
2. 模型在屏幕上的**实际像素高度**（裁剪前后**应当相同**——这证明你没有偷偷缩放模型）；
3. 点击命中一致性：点头部仍上报 `pet.hit{area:"head"}`，点窗口四角空白处**穿透到桌面**（这是 D-011 验收 #5 的三项之一，一起做）。

### 3) 你已交付的两件我认

`pet/bubble.py`（跟随窗口 + ttl 淡出 + `WA_TransparentForMouseEvents` 不吃点击 + 不抢焦点）与
`pet/window_fx.py`（6 种动效参数照抄源码 `:4548-4617`，`OutCubic` + 屏幕夹取）——**这两件事的做法是对的**，
尤其"参数照抄源码"和"stub/headless 时打 warning 而不是静默"。

---

## D-013 · 2026-11-17 · **你的口型重锚有死锁**：96% 的帧被永久丢弃（必须修）

S6 真机联调实测：一句话 **789 帧只被接受 26 帧（763 丢）**，另一句 998 帧丢 965。
传输侧没问题（总线 30Hz 滞后 max 23ms、直接喂 120 帧 `dropped_lip=0`），**问题在你的迟到判定**。

### 死锁成因（我读了 `pet/bridge.py:428 _handle_lip` 确认）

```python
new_sentence = at < (self._lip_ref_at - LIP_NEW_SENTENCE_BACK_S)   # 0.25
if not new_sentence:
    expected = self._lip_ref_at + (now - self._lip_ref_wall)
    if at < expected - LIP_DROP_LATE_S:      # 0.153
        self.lip_dropped_late += 1
        return
self._lip_ref_at = at                        # ← 只有被接受才更新
```

一次 >153 ms 的空档之后：`ref_at` 冻在 ≈0、`ref_wall` 停在过去 → `expected` 随时间**无限增大** →
后续帧全部"迟到"被丢。更糟的是**下一句的 `at=0` 也过不了 `new_sentence` 判定**
（`0 < 0-0.25` 为假），于是**永不重锚**，整轮沉没。

### 修法（四条，全部要做）

1. **新句判定放宽**（任一成立即视为新句、清空 `ref_at` 重锚）：
   - `at < ref_at - 0.25`（原有：明显倒退）
   - **`at <= 0.0 and ref_at > 0.0`**（新句从 0 起 —— 这条现在缺失，正是死锁主因）
   - **`at > expected + 0.5`**（超前太多，说明基准已冻结）
2. **连续丢帧兜底**：连续丢 **≥10 帧**时，**强制重锚一次**（把当前帧作为新基准接受），并记一条 WARNING
   （这是"保险"，不是救命手段；根因 a 在 S3b 侧修首帧空档）。
3. 保留契约 §2.5 的「落后 >120 ms 丢帧」语义 —— 但**必须允许重锚**，不许永久沉没。
4. 计数器要能区分：`dropped_late` / `reanchored` / `dropped_no_at`，`bridge stopped` 那行一起打出来。

### 必须加的回归测试（`tests/test_pet_bridge_s2.py`）

- **重锚回归**：喂 `at=0,0.033,…,0.2` 一批 → 模拟 0.5 s 空档（推进假时钟）→ 再喂 `at=0` 起的**新句** →
  断言**新句第一帧被接受**（旧实现必丢，这条测试在旧代码上必须失败）。
- **超前重锚**：喂 `at=0` 后跳到 `at=5.0` → 断言被接受且重锚。
- **连续丢帧兜底**：让 12 帧连续迟到 → 断言第 11 帧起被强制重锚接受，且 `reanchored` 计数 +1。

### 自证（贴进 `progress-S2.md`）

真机（S3b 修好后）跑一句 25 字语音，贴 `bridge stopped (received=… dispatched=… dropped_lip=… reanchored=…)`，
目标 **dropped_lip 占收到帧数 <10%**（现在是 96%）。

---

## D-012 · 2026-11-17 · 口型做不好，主要在生产端；但你要确认「不要双重平滑」

用户反馈嘴型同步不好。我查过权威做法（`dig/notes/voice.md` §6.2.1）后判定：**根因在 S3b 的生产端**
（`level` 缺 peak 项、缺 30Hz peak-hold 衰减、viseme 表丢了 `OPEN_Y` 目标、时间基用 `seq/30` 而非真实播放位置）。
S3b 已被要求按 BandoriPet 公式重做。

**但你这边有一件必须确认的事：不要双重平滑。**

- 移植件的 `_apply_lip_sync`（`live2d_widget_base.py`）**已经有**：一阶低通 `open 0.55 / form 0.45`、
  180 ms 无新值目标归零、`min(level, max_open=0.55)` 上限。
- 所以你的 `bridge._tick_lip` **只该做三件事**：按 `at` 排程 → 落后 >120 ms 丢帧 → 静音 180 ms 把**目标值**置零。
  **不要在 bridge 里再算一次低通/再乘一次 0.55**，否则等于两级低通，嘴会"发粘、追不上声音"。

### 自证（贴进 progress-S2.md）

1. 喂一段已知的 level 序列（例如 `0.5 → 0.0` 阶跃），贴出渲染器最终拿到的 `PARAM_MOUTH_OPEN_Y` 曲线：
   应该是**一条平滑下降的曲线**（移植件那一级低通），**而不是二阶 S 形**（说明你多平滑了一次）。
2. 贴 `max_open` 生效的证据：喂 `level=1.0`，最终参数应被压到 **0.55**。
3. 静音 180 ms 后目标值归零（但**只归零目标值**，不要自己去写 `PARAM_MOUTH_OPEN_Y`，那是移植件的活）。

---

## D-011 · 2026-11-17 · 接着干：M1-5 气泡必须接真实现 → M1-4 执行器（S6 已在接 host）

现状：你的 M1-2 真渲染器**实测可用**（`casual_winter-2023`，33 动作 / 14 组 / GL 4.6 硬件，`smile→smile01` 回执正常）。
S6 正在把 pet+voice+brain 接进 `host/main.py`，**很快就会真的给你发消息**。所以下面两件事变成阻塞项：

### 1) `BubbleSink` / `WindowFxSink` 必须接真实现（不再是打日志）

你现在 `bubble (无 sink，M1-5 接)` 只打日志。S6 接上后用户会**看不到任何气泡**——"能对话"的验收会直接失败。
`pet/bubble.py` 是新增件（原版没有），要求：
- 跟随 pet 窗口（不是屏幕坐标硬编码）；`ttl_ms` 到期淡出；`mode=append` 追加；
- 不抢焦点、不拦截点击（穿透行为跟主窗口一致）。

### 2) M1-4 执行器（参数以 `port-notes.md` 那张表为准）

`guard token`（连发 5 次不串味）、**9 s 硬清**、**3.2 s** 轮询回 idle、表情保持 5 s、点击分桶。
口型：`at` 排程要在 **16 ms 泵**里真的生效（落后 >120 ms 丢帧、静音 180 ms 归零），不能只在自证里成立。

### 验收（收工必须贴原样输出）

1. `python pet/selfcheck.py --report` → `motion_groups` 非空、`motions=33`（不是旧的 37）
2. 连发 5 次 `pet.action` → 只有最后一轮生效（guard token），日志可证
3. 发 `pet.bubble` → **屏幕上真的出现气泡**且 `ttl` 到期淡出
4. `paintGL < 8 ms`（`--profile`）、30 min 内存回落 ±15%
5. 点空白能点到桌面图标、点角色头部上报 `pet.hit{area:"head"}`、150% DPI 二屏不漂

---

## D-010 · 2026-11-17 · 「口型要等别的消息才出来」是我写的 bug，已修

**背景**：S6 真机语音自证发现——host 连发 **797 帧 `pet.lip`**，你那边只收到 **60 条非 lip 消息**，口型帧几乎全被吞掉。
根因在 `shared/bus.py::LatestQueue.put()`：对 `LATEST_ONLY` 只更新 `_latest`、**不唤醒**阻塞在 `get()` 的消费者，
于是纯口型流被饿死，直到别的消息进来才顺手带一帧。

**已修**（`shared/bus.py`，我改的）：内部加 `asyncio.Event`，`put()` 置位、`get()` 先清再复查再等。
回归测试 `tests/test_bus_roundtrip.py::blocked consumer woken by LATEST_ONLY` 已加（旧实现必超时），全套回归全绿。

**对你的影响**：
- `pet/bridge.py::_consume_inbox`（`await self.client.inbox.get()`）**不用改**，现在会即时拿到口型帧。
- 如果你在 `_tick_lip` 里为绕开这个现象加过"时间兜底/靠别的消息带帧"的逻辑，**可以删掉**（不确定就先报我）。
- **别改 `shared/**`。**

---

## D-009 · 2026-11-17 · **模型定死：`casual_winter-2023`（不是 `casual-2023`）**

用户指定用 `D:\mashiro dsh\dig\models\mashiro\casual_winter-2023`。已落配置（并写进 `config.json`，不是只改 DEFAULTS）：

```text
models.active_character = mashiro
models.active_costume  = casual_winter-2023
models.models_dir       = D:/mashiro dsh/dig/models
```

实测清单（`shared/paths.parse_model_manifest`）：

```text
format=moc  motions=33  expressions=11  hit_areas=['body','head']
动作前 8 个：angry01 bye01 cry01 idle01 kandou01 kime01 nf01 nf02
```

**要你做的两件事**：

1. 你之前用 `casual-2023`（**37 动作**）跑的自证，期望值全部换成 **33 动作**重跑一遍
   （`pet/selfcheck.py --report` + `motion_groups` 断言）。数字对不上就是没换模型。
2. 这条正好验证 D-002 的归一化：`casual_winter-2023` 和 `casual-2023` 动作集合不同，
   但**组名规则不变**（`smile01→smile`、`nf_left→nf`）。换模型只该改数字，不该改代码。

顺带一句：这说明 `motion_groups` **必须从模型读**，任何写死的组名表都会在下一次换装时错 —— 保持现在的做法。

---

## D-008 · 2026-11-17 · M1-1 / M1-2b / D-005 **验收通过**；下一步 M1-2 真渲染器

验收通过。三条我特别认：

- `test_renderer_single_thread` 用 **thread id 断言**证明「渲染器只被主线程碰」——这正是 D-005 要的东西，
  不是「看着像对」而是可证伪。
- §2.7 用 `connected` 边沿检测补 `welcome` 回调的缺口，合理（`BusClient` 确实没暴露），但请确认重连风暴下不会连着发 ready。
- `§2.5` 的 lip 排程在 bridge 侧兜底、移植件内还有一条 —— 两条不冲突，但**要写进 `port-notes.md`**，
  否则将来换引擎时会变成幽灵行为。

### 下一步（按顺序，别跳）

1. **M1-2 真渲染器**：把 `live2d_widget_base` 包成 `Renderer` 实现（建议 `pet/render/live2d.py`），
   `stub.py` **保留**做测试替身（后续所有自证都靠它，别删）。
2. **M1-4 执行器**：guard token（连发 5 次不串味）、**9 s 硬清**、**3.2 s** 轮询回 idle、表情保持 5 s、点击分桶。
   参数以源码为准（D-001），`port-notes.md` 里那张「我们的值 / 源码值 / 为什么」的表别忘。
3. **M1-5 窗口与气泡**：双穿透（`WM_NCHITTEST` + `WS_EX_TRANSPARENT` 轮询）、拖拽 DPI 重锚、多屏、
   `WS_EX_NOACTIVATE`/`TOOLWINDOW`、DWM 去圆角；`bubble.py` 是新增件（原版没有）。

### 硬指标（收工必须贴）

`paintGL < 8 ms`、30 min 内存回落 ±15%、点空白能点到桌面图标、点角色头部上报 `pet.hit{area:"head"}`、150% DPI 二屏不漂。

### 提醒

**M1-2 是最后一个还要动移植件的阶段**。此后所有改动都应落在 `pet/` 自己的文件里。
动移植件的每一行都要进 `port-notes.md` —— 那是将来换引擎时唯一的 diff 依据。

---

## D-007 · 2026-11-17 · **环境已就绪（探针 PASS）—— GUI 面全部解锁**

```text
OK      numpy                     2.5.5
OK      lupa (LuaJIT runtime)     2.8        luajit21 ffi = table, jit = LuaJIT 2.1.1774896198
OK      PySide6 (Qt)              6.12.0     Qt 6.12.0
OK      PyOpenGL                  3.1.10
OK      Pillow                    13.0.0
OK      zstandard (.zst models)   0.25.0
PASS: environment ready for M1 (renderer)
```

- **一号风险解除**：`lupa.luajit21` + `require("ffi")` 实测返回 `table`。
- D-005 的「骨架先行」仍然有效，但**不必再等**：可直接按 M1-0 → M1-6 全速推进。
- **踩坑记录（写进 port-notes 也行）**：pip 缓存被坏掉会让 `pip install` 卡在 `Looking in indexes`
  且**零输出**超 25 分钟；加 `--no-cache-dir` 后 1.9 秒装完。你以后申请装包时把这条附上，省一轮排查。
- 环境已装的判断标准只有一个：`D:\mashiro dsh\.venv\Scripts\python.exe tools\probe_env.py` 输出 PASS。
  开工时把这段贴进 `progress-S2.md` 的「自证输出」。
- **仍然不许自己 `pip install`**；要新包写申请。

---

## D-006 · 2026-11-17 · 你发现的「§9 悬空」是真的，以本文件为准

`progress-lead.md` 里那句「见本文件下方 §9」是我的笔误：原本打算把裁决写在 progress-lead §9，
后来改成了**每个会话一个指示文件**，但旧引用没删。

**从本条起：所有裁决只出现在本文件。`progress-lead.md` 不再放裁决，也不会有 §9。**
→ 你的阻塞项 **B2 可以关闭**。以后你只认 `docs/directive-S2.md`。

---

## D-005 · 2026-11-17 · 允许现在写 `pet/main.py` 的接线骨架（不跑 GUI）

**批准**：按 `shared/loopbridge.py` 写结构 + 用 `Ticker` 做**无 Qt 自证**。
理由：M1-3 的核心风险是「线程边界搞错」，这跟 GUI 是否可跑无关；先把结构写对，等环境好了再接真窗口，返工最小。

要求：
- `pet/main.py` 里 **asyncio 只跑在 `AsyncLoopThread` 上**，Qt 侧一个 `await` 都不许有。
- 总线回调里**只准** `Mailbox.put(...)`；`Ticker`/`QTimer` 回调里才 `drain()` 然后调渲染器。
- 无 Qt 自证必须能证明两件事：① 1000 条消息跨线程顺序不乱 ② 渲染器调用全部发生在同一线程（打印 thread id 对比）。
- 骨架阶段把渲染调用做成 `Renderer` 协议的**桩实现**（打印参数即可），真实现等 M1-1/M1-2。

**仍然禁止**：在探针 PASS 之前跑任何 `QApplication` / `paintGL` / PySide6 import 试验。

---

## D-004 · 环境门（唯一硬阻塞）

```powershell
D:\mashiro dsh\.venv\Scripts\python.exe tools\probe_env.py
```
- `PASS` → 可以动 GUI 面。
- `FAIL` → 只能做非 GUI 面（M1-1 文件落地、naming、act/lip 的纯逻辑、无 Qt 自证）。

关键事实（都于 2026-11-17 实测）：
- venv 在 `D:\mashiro dsh\.venv`，**首脑创建与维护**，不许你装包；缺包写申请。
- `lupa 2.8` 已验收：`from lupa import luajit21; LuaRuntime().eval('type(require("ffi"))') == "table"`，`jit = LuaJIT 2.1`。
- **反面教材**：`lupa.LuaRuntime()`（默认运行时）**没有 ffi**，会抛 `LuaError`。代码里必须显式 `from lupa import luajit21`。
- **venv 不继承共享解释器的包** → `numpy` 也要重装（已列入首脑的安装清单，别以为有）。
- 系统 python 是 3.9，**不许用**；DSH 共享解释器是 harness 运行时，**更不许用**。
- `host.main --spawn-pet` 用 `sys.executable`：host 用 venv 起，pet 自动也是 venv，不会错配。
- 你的 `selfcheck` 第一行加断言：`sys.executable` 必须在 venv 内，否则立刻退出。

---

## D-003 · 契约 v2 已冻结（照它实现，不要再等）

`PROTOCOL_VERSION = 2`，四条回归全绿（contracts / schema 16 项 / bus 5 项 / smoke 6 项）。

| 字段 | 你的角色 | 硬要求 |
|---|---|---|
| `pet.ready.motion_groups` | **生产** | 归一化三条：`smile01→smile`、`mtn_smile01_C/L/R→smile`、`nf_left→nf`；必须单测；`selfcheck --report` 里非空 |
| `pet.lip.at` / `seq` | **消费** | 按 `at` 排程；落后 **>120 ms 丢帧**；静音 **180 ms** 归零；缺 `at` 按「收到即应用」（兼容 M0） |
| 信封 `trace` | 可选 | `pet.motion.finished` 要原样回填发来的 `trace` |
| 重连重同步 | **pet 侧负责** | 每次收到 `welcome` 后**无条件重发** `pet.ready`（不是只在启动发一次） |

构造出站消息一律用 `contracts.pet_*()` 助手，别手写 dict；不确定就 `contracts.validate(env)` 自查。
证据：v2 上线当场抓到 `hello` 样例写 `role`、而 `bus.py` 实际发 `peer` —— 这类漂移现在会立刻红。

---

## D-002 · 资源已归位（不用再找、也不许写）

| 文件 | 说明 |
|---|---|
| `app/resources/prompt.json`（56,044 B） | 动作标签词表源 B（`core_tags` 15 + 62 角色 `tags`） |
| `app/resources/outfit.json` / `band.json` | 角色显示名 / 分组 |
| `app/resources/motion_glossary.json` | **我新建的**：47 条标签释义（31 条来自 `dig/app-source/PROMPT.md` 手写表，8 条由 `ACTION_EMOTION` 推，8 条标 `inferred`），每条带 `emotion` |
| `app/resources/models/mana/casual_spring_01/` | moc3 样机（10.2 MB / 77 文件），你做 moc3 冒烟用它 |

纠正一条：**`resources/index/` 不存在**（你报告写「目录在但空」，实测连目录都没有）。别为它写兼容。
`resources/**` 归首脑，你只读；`resources/models/mashiro` 是 junction，打包会炸，别写死路径。

---

## D-001 · M1 阶段的三条裁决

1. **参数以源码为准**：TASKS 写的「8 s 硬清 / 1.8 s 轮询」是二手转述，你实测的 9 s / 3.2 s 以源码为准 ——
   但必须在 `port-notes.md` 列一张表：**我们的值 / 源码值 / 为什么**，否则将来没人知道该信谁。
2. **GLSL `precision mediump float;` 补丁写进 fork**，不做运行时字符串替换 —— 采纳，但要写进 port-notes 的「改了哪些行」。
3. **`pixel_fallback.py` 本轮不做**；但模型加载失败必须上报 `pet.error{code:"model_load_failed", fatal:true}`，不许静默退出。

---

## 已关闭的旧阻塞（别再等）

| 旧编号 | 内容 | 现状 |
|---|---|---|
| B1 | 环境为空、依赖缺失 | 首脑处理中（D-004） |
| B2 | `progress-lead.md` §9 悬空 | **关闭**，见 D-006 |
| B3 | `TASKS.md` 指向 `third_party/Live2D-v2-Lua/` | **已更正**：该目录不存在，引擎只取 `dig/upstream/live2d/`（108 个 `.lua`） |
