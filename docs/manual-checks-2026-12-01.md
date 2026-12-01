# manual-checks 执行记录（2026-12-01）

> 依据：`docs/manual-checks.md`（S2 载体 · 三项 + 缩放/拖动 + 气泡 + 右键菜单 + 点击反应）。
> 环境：Windows 11 26200 / 2560×1600 / NVIDIA RTX 5070 Laptop / Python 3.12.14 / repo `main@599b88c`。
> 方式：`pet/selfcheck.py` 自动化探针（report/fit/click/hitpoints/bubble/act/face/canvas/profile）
> + `tools/run_all_tests.py --skip-heavy` 回归；日志与截图全部落在
> `_data/manual-checks/2026-12-01/`。
> **本清单里“只能人工点”的项，探针只能覆盖日志/几何/事件层；视觉与手感仍需你亲手确认**，见 §6。

---

## 1. 结果总表

| 项 | 状态 | 自动化证据 | 仍需人工 |
|---|---|---|---|
| ① 点空白穿透桌面 | **PASS（探针）+ 待人工** | `selfcheck-fit.log`：窗口四角穿透 `[True,True,True,True] PASS` | 真桌面图标双击/右键 |
| ② 点头部 → `pet.hit{area:"head"}` | **PASS（探针）** | `selfcheck-click.log`：`head/upper_body_* PASS`；R3 area='' 不丢；R4 区域可达 | 真机点身体/头看 host 日志 |
| ③ 150% 拖拽不漂 | **PASS（脚本）** | `test_window_s2.py` PASS、`test_scale_s2.py` PASS | 真机拖 5 次跟手 |
| ④ Ctrl+滚轮连续缩放 | **PASS（脚本）** | `test_scale_s2.py` PASS；`selfcheck-fit.log` 窗口/画布同源 | 真机滚轮手感 |
| ⑤ 缩放后拖动 + DPI | **PASS（脚本）** | `test_window_s2.py`、`test_scale_s2.py` PASS | 200% 来回拖 |
| ⑥ 重启恢复比例/位置 | **PASS（脚本）** | `test_scale_s2.py`、`test_window_s2.py`；`config.json pet.scale=1.9777` 持久化 | 真机重启目测 |
| ⑦ 气泡头顶/拖动/重启/双击复位 | **PASS（探针）+ 待人工** | `selfcheck-bubble.log`：182×38、98.3% 不透明、append 生效、ttl 后隐藏；`test_bubble_sync.py` PASS | 头顶位置、拖动、重启恢复、双击复位 |
| ⑧ 拖动模型 + 常态表情 + 表情保持 | **PARTIAL** | `selfcheck-act.log`：5 动作/末帧 hold/面部锁 1 次；`selfcheck-canvas.log` PASS | 表情持久与动作后保持目测 |
| ⑨ 动作保持期间眼睛不提前恢复/眨眼 | **FAIL（探针）** | `selfcheck-face.log`：B 真机流程「保持末帧：finish 后 0.10s EYE_L_OPEN=1.000 → **H2 成立：脸部参数在保持期间被恢复**」 | 需修 H2 后复测 |
| ⑩ 右键菜单 5 项 | **PASS（脚本）+ 待人工** | `test_menu_s2.py` PASS；`selfcheck-click.log` 双击零视觉副作用 | 真机菜单项/顺序/记忆库 |
| ⑪ 单击/双击点击反应 | **PASS（探针）** | `selfcheck-click.log`：单击随机动作不改表情、双击取消点击反应、R3/R4 PASS | 真机连点目测 |
| ⑫ 重启缩放≠1 窗口完整 | **PASS（探针）+ 待人工** | `selfcheck-fit.log`：`fit_to_model` 后窗口 276×442，模型完整；`window_fit.png` 目测完整身体；`test_fit_race_s2`/`test_costume_fit_cache` PASS | 真机重启目测 |

---

## 2. 自动化探针结果

| 探针 | 结果 | 关键证据 |
|---|---|---|
| `--report` | **PASS** | 59 套/动作组/`pet.ready` 校验（`selfcheck-report.log`） |
| `--fit` | **PASS** | 画布 400×500 不变；窗口 276×442；四角穿透；5 点命中一致；`widget.pos` 不反弹（`selfcheck-fit.log`、`window_fit.png`） |
| `--click-probe` | **PASS** | 双击零视觉副作用；单击随机动作不改表情；R3 空 area 不丢；R4 区域可达（`selfcheck-click.log`） |
| `--hitpoints` | **FAIL（环境）** | offscreen 模式所有点 `alpha=0` → 夹具复核失败「量不到包围盒」；但同机 `--fit`/`--click-probe` 可见窗口路径正常。判为 **offscreen+该 NVIDIA 驱动环境限制**，非产品点击回归；建议后续用可见窗口探针替代或修 offscreen FBO（`selfcheck-hitpoints.log`） |
| `--bubble` | **PASS** | 有字/append/ttl 隐藏；截图 `bubble_probe.png` |
| `--act` | **PASS** | 5 次动作都起，末帧 hold、面部锁 1 次；无 stale 卡死（`selfcheck-act.log`） |
| `--face-probe` | **FAIL（产品 bug 线索）** | 见 ⑨：B 真机流程保持期间脸部参数被恢复（H2 成立） |
| `--canvas-probe` | **PASS** | 画布/适配器/bbox 对照正确（`selfcheck-canvas.log`） |
| `--profile` | **PASS** | paintGL 预算内、画面非空（`selfcheck-profile.log`、`render_probe.png`） |

---

## 3. 回归套件（--skip-heavy）

首轮：41 项，**PASS 37 / FAIL 4**（`regression.md`）。
定位后修复 2 个测试/代码问题，再跑：**PASS 39 / FAIL 2**（`regression-after-fixes.md`）。

| 失败项 | 初判 | 处理 |
|---|---|---|
| `test_memory_ui_s4m.py`：`window_source_main_path_nonblocking` | **我们的回归**：新加的「我的信息」用 `dialog.exec()` 破坏了“主路径非阻塞”约定 | 已改为 `dialog.open()` + `accepted` 回调（`host/ui/memory.py`），重跑 **203/203 PASS** |
| `test_ui_accept_s6.py`：`run_cmd_single_instance_guard` | 测试期望旧文案 `another mashiro instance...`，run.cmd 实际是 `another MashiroPet instance...` | 已更新测试期望（`tests/test_ui_accept_s6.py`），重跑 **71/71 PASS** |
| `test_pet_bridge_s2.py`（首轮崩溃） | 测试硬编码 `resources/models`，当前配置是 `resources/models_patched` | 已改为读 `config.json.models.models_dir`（测试侧修复），重跑 **ALL PASS** |
| `test_logging_s6.py`：`test_non_run_cmd_launch_writes_log` | 需要 `--once` 回合 `outcome=ok`；当前 `config.json` **没有 API key** → outcome=error | **环境限制**：需有效 key 才能过；不计产品回归 |
| `test_tts_recovery.py`：`test_speak_end_idles_after_tail_delay` | 计时 391ms vs 期望 400ms（首轮偶发） | 单独重跑 **9/9 PASS**，判为**时序 flake** |

> 结论：代码/测试可修的 3 项已修；剩余 2 项为「需 API key」与「偶发时序」，不影响载体验收。

---

## 4. 失败/风险项（需要处理）

1. **⑨ 表情保持 H2（产品）**：`--face-probe` 的 B 流程（真机持久 smile01 → 动作前清 default）在动作结束进入 hold 后，`EYE_L_OPEN` 从 -0.210 回到 1.000，即**脸部参数在保持期间被恢复**。与文档 ⑨ 的判据“保持期间眼睛表情不提前恢复”冲突。
   - 证据：`selfcheck-face.log:69`
   - 建议：优先查 hold 期间面部锁的生效范围（`hold 面部锁` 已记录 1 次），确认 `play_expression`/参数恢复路径是否在 hold 后被 idle 覆盖；补 `--face-probe` 断言版（当前只打印线索、exit 0，不会自动失败）。
2. **`--hitpoints` offscreen 环境失败**：影响“规则选点/夹具复核”的可复跑性；需在可见窗口路径或 offscreen FBO 上修，或标注环境限制。
3. **测试债**：`test_logging_s6` 依赖 API key（应在无 key 时 skip 或改用 fake LLM）；`--face-probe` 建议加 exit code；`test_tts_recovery` 计时容差偏紧（±?）。
4. **本清单不覆盖**：TTS/ASR/LLM/记忆库/向导/便携包（需 API key、GSV 9880、麦克风）；本次 9880 关闭、无 API key，故未跑这些端到端项。

---

## 5. 截图/附件

- `window_fit.png`：fit 后窗口 276×442，完整身体（用于 ④/⑫ 目测）
- `bubble_probe.png`：气泡有字/尺寸
- `render_probe.png`：profile 抓帧
- 全部日志：`_data/manual-checks/2026-12-01/*.log`

---

## 6. 仍需你亲手做的部分（约 15–25 分钟）

1. **① 穿透**：把 pet 拖到桌面有图标处，双击空白 → 应打开/重命名桌面图标；右键空白 → 桌面菜单。
2. **② 真机点头部**：终端跑 `run.cmd` + 点头部，确认 host 日志 `pet.hit area="head"`；点空白无 hit。
3. **③/④/⑤ 手感**：Ctrl+滚轮缩放是否连续、窗口完整；200% 下拖 5 次是否跟手/不累积漂移。
4. **⑥/⑫ 重启**：调到 150–200%、拖到固定位置 → 退出重开 → 比例/位置保持、窗口完整。
5. **⑦ 气泡**：头顶位置、拖动、重启恢复、双击复位（`气泡偏移复位 (0,0)`）。
6. **⑧/⑨ 表情**：说一句带情绪的话，观察表情是否持久；动作播完后 2–3 秒内眼睛/微笑是否保持、是否眨眼（⑨ 已探针 FAIL，修好后再看）。
7. **⑩ 右键菜单**：5 项顺序、打开聊天窗/记忆库、无点击视觉副作用。
8. **⑪ 点按**：单击 5–6 下动作是否变化、表情是否保持微笑；双击开聊天窗不闪 kime。

> 真机确认后把结果补到本文件 §1 的“仍需人工”列即可；⑨ 先由开发修 H2 再复测。
