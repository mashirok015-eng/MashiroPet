# progress-fit — 首次换新服装 fit ≈8s 提速（task-2，`fit-perf`）

> 分支：换装 fit 性能。起点 HEAD `38616f3`（工作树干净），应用在跑旧代码（host PID 2220 / pet PID 26032），
> **全程离屏进程验证、未重启用户实例、未 git commit**（改动留工作树）。
> 目标：首次切到没缓存过的服装 <2.5s；连续切换不退化；正确性/稳定性语义（不裁切、缩放保持、
> 遮罩、连续成功帧门闩、15s 超限回滚、fit 期间换装排队、置顶）全不变。
> **结论：已达成** —— 生产换装链路首切 **8548ms → 438–476ms**（mean 451ms，17.9×），
> 单 fit `7589–8216ms → 13–14ms`；与旧并集算法 15 套模型数值**逐边相同（diff=0）**。

---

## 1. 任务与旧链路

用户待办④：**首次切到某套没缓存过的服装，画面隐藏 + 气泡「正在换装」持续 ≈8s**
（真机 13:20:52→13:21:00），同一套再切是秒级。

旧链路（`pet/main.py::_fit_once` + `pet/window.py::fit_window_to_model`）：

1. `bridge.begin_fit()` 门闩（host `pet.view` 暂存，不改画布）；
2. 画布钉在 1×（400×500）→ `renderer.resize`；
3. `fit_window_to_model(use_union=True, per_motion_s=0.5)` →
   `renderer.motion_union_bbox(reps, per_motion_s=0.5)`：**idle 首帧 + 每个代表动作各播 0.5s、
   窗口内均匀抓 2 帧**，每帧 `grabFramebuffer()` → PNG → PIL 取 alpha bbox，逐帧并集；
4. 写 `_data/fit_cache.json`（旧 key = `模型 model.json 路径|400x500`）；
5. `end_fit()` → 按 host 比例 `apply_scale(force)` → 恢复显示（task-41 起恢复显示前要过
   「连续 18 成功帧」门闩，15s 超限回滚旧服装）。

关键事实：真机 `motion_names` 传的是 `_representative_motions()`（**每组 1 个代表动作，最坏 14 个**），
不是全部 29 个动作。所以首切扫描 ≈ `14 × 0.5s` 墙钟 + 29 次 alpha 抓帧。

---

## 2. Profile（Part A 实测，离屏真模型 + 真 GL + 真抓帧）

测试机：RTX 5070 Laptop（NVIDIA 617.14，OpenGL 4.6）；离屏窗口 `(-10000,-10000)+opacity0`；
模型 `resources/models_patched/mashiro/*`。证据脚本/原始数据归档在 `_data/logs/fit-evidence/`
（`profile_fit.py` / `profile_fit.json` / `fake_time_probe.py` / `e2e_switch_fit.py` / `m0_file_smoke.py`，
临时工具，未入 git）。

> 第一版 profile 故意用 **29 个动作**（selfcheck 口径）看单项成本；真机 14 个动作的总耗时可换算，
> 且见 §2.2 的 14 动作直接实测（`--live` 冷扫描 7589/8216ms）。

### 2.1 时间分解（dream_festival_5_ur，29 动作 × 0.5s × 2 采样）

| 子步骤 | 总耗时 | 次数 | 单位 | 占比 |
|---|---|---|---|---|
| `_pump_for` 墙钟等待（让动作真播到 0.25/0.5s） | **14 191.9 ms** | 295 段 | 48 ms/段 | **≈89%** |
| `_alpha_bbox_in_canvas`（`grabFramebuffer`→PNG→PIL alpha bbox） | **1 399.3 ms** | 60 | **25.4 ms/次** | ≈9% |
| `start_motion`（首次含 .mtn 解析） | 438.3 ms | 29 | 15.1 ms/次 | ≈3% |
| `renderer.load_model`（换装已含，不属 fit 扫描） | 240 ms | 1 | 240 ms | — |
| **整个 union 扫描** | **16 030 ms** | 29 动作 | — | 100% |

按真机 14 动作换算：`14 × 0.5s ≈ 7.0s` 墙钟 + `29 × 25.4ms ≈ 0.74s` 抓帧 + `14 × ~6ms` start_motion
≈ **7.9s**；`--live` 单独实测 14 动作冷扫描 **7589ms / 8216ms**，与用户日志 8.2s 吻合。

### 2.2 其它实测

- idle 单帧 alpha bbox：**首帧 172 ms**（管线预热），之后 **25–29 ms/帧**；
- `apply_scale(force)`（fit 收尾恢复用户缩放 2.2724）：**113–124 ms**；
- 缓存命中路径（`bbox_override`，只裁窗不扫描）：**0.0–0.1 ms**（窗口几何计算）；
- `load_model` 每套服装：**174–240 ms**；
- 模型内容指纹计算（59 文件 stat+sha1）：**4.2 ms/次**（mean，20 次）。

### 2.3 结论

**8.2s 里 ~7s（85%+）是「等动作真的播 0.5s」的墙钟等待**，不是引擎 load/纹理，也不是 Lua↔Python 往返。
抓帧只占 ~0.7s，load 只占 ~0.2s。因此：
- 靠「少抓帧/更快抓帧」最多省 0.7s，**不可能达标**；
- 靠「缩短每动作采样窗口」会漏掉动作峰值（实测 dream_5：`per_motion_s` 0.5→0.3/0.2/0.1 时并集 bbox
  从 `(44,218,223,500)` 缩到 `(49/51,219,220,500)`，左右各少 5–7px；8px 边距勉强兜住但**不可证明**）；
- 正解只有：**不重复扫**（持久化缓存/预计算）或 **不等墙钟**（引擎时钟 seek 快进）。

---

## 3. 方案矩阵与采纳

| 方案 | 做法 | 首切预期 | 结论 |
|---|---|---|---|
| a 静态计算 | 由 model.json/.mtn 直接算 union bbox，不过引擎 | <50ms | ❌ 不可行：Cubism2 moc 的变形/物理/纹理 alpha 无法静态复算，真正决定 alpha bbox 的是**渲染结果** |
| **b 持久化缓存（采纳）** | 预生成每套服装 union bbox 写 `_data/fit_cache.json`，key 带**模型内容指纹**；失配回退旧扫描 | **命中 438–476ms（含换模+门闩+缩放恢复）；单 fit 13–14ms** | ✅ **主方案**（数据见 §5） |
| c 启动后台预热 | 后台加载邻近服装扫描 | 邻套 <2s | ❌ 每套要真加载+扫描、抢 GPU/CPU，运行期换模会打断显示；b 已覆盖 |
| d 减少扫描动作数 | 只扫部分动作 | ~2–4s | ❌ 无法证明不裁切；缩窗口实测少 5–7px，只靠 8px 边距兜底不可证明（§2.3） |
| e 引擎时钟 seek（探索） | 引擎 Lua 全局 `UtSystem.userTimeMSec` 可设置 → 动作「快进」抓帧，省墙钟等待 | 14 动作×2 帧 ≈0.75–1.0s | 🟡 探针确认可行（4 帧 105ms vs 真时钟 631ms、3 个不同 bbox），但恢复时钟时不清 motion 队列会污染引擎（v1 出现 draw failed）；须清队列+2s 观察验证，且与 engine-deep 引擎生命周期修复强耦合 → **暂不投产**，作为「缓存未命中时」后续优化 |

**采纳 b**：预生成 59 套服装 union bbox（用旧算法 + 真引擎扫描 = ground truth），按「模型目录内容指纹」
持久化；运行时首切直接命中（<0.5s）；指纹失配/坏数据 → **完全回退旧并集扫描**（语义/正确性不变，
只是慢）。缓存只影响快慢，不影响正确性。

---

## 4. 实现（`pet/main.py`，+99/−7）

1. `_model_fingerprint(manifest)`：模型目录下所有文件 `相对路径|size|mtime_ns` 的 sha1 前 16 位
   （含 model.json / moc / mtn / 纹理）；`.zst::member` 归档模型退化为「归档路径|size|mtime」；
   任何异常 → `""`（退回无指纹旧语义）。实测 4.2ms/次。
2. `_fit_cache_key(manifest, base_canvas, fingerprint)`：`model_path|WxH[|指纹]`。
   **指纹进 key 而不是进 entry** → 缓存文件格式完全不变（仍是 flat `key -> [bbox]`），
   旧条目照旧可读，也不会和正在跑的旧版本进程互相写坏。
3. `_read_fit_cache` / `_write_fit_cache`：写盘改为**读-改-写 + mkstemp + os.replace 原子替换**
   （半截文件不会让下次读崩，且不丢别人的条目）；`_read_fit_cache` 容错不变。
4. `_fit_once`：
   - 命中指纹 key → 不扫描（同旧缓存命中路径，不 `executor.reset`）；
   - 指纹失配 → 视为 miss，记日志并重扫，成功后写新指纹 key（**旧 model 缓存自动失效**）；
   - 旧格式（无指纹）条目**兼容命中**（不破坏既有缓存），命中后顺手迁移成指纹条目；
   - 旧格式**脏**条目（bbox 超画布）→ 丢弃重扫 + 自愈旧 key（老代码进程也受益）；
   - 日志带「走缓存：指纹/旧格式 / 并集扫描，耗时 X ms」，便于真机复核。
5. `pet/window.py` **无需改动**（复用既有 `bbox_override` 缓存路径；裁窗/缩放/offset 公式一字未动）。

---

## 5. 预生成结果（59 套全部服装）

命令：`python tests/test_costume_fit_cache.py --build-cache`（可断点续跑：已有指纹条目的服装跳过）
日志：`_data/logs/fit-cache-build.log`

- **59/59 套成功，0 失败**；新增 58 + 跳过 1（前次已生成），总耗时 **357.2s**（≈6.2s/套，含换模+扫描）。
- `_data/fit_cache.json` 现有 **75 条**：59 条指纹条目（全部服装）+ 16 条旧格式条目（历史遗留，兼容可读）。
- 59 套 bbox 分布：left 21–57 / top 198–221 / right 212–250 / bottom **恒 500**（模型脚踩画布底）；
  窗口（bbox+2×8 边距）**最小 173×295（casual_winter）→ 最大 242×295（live_event_272_r）**。
- **与旧算法一致性：15 套「旧格式条目 vs 新指纹条目逐边 diff 全为 0」**（birthday_2021/2022、
  casual_summer、casual_winter-2023、collabo_d_3_ur、dream_festival_5_ur、live_event_137_r/217_ur/
  234_ur/242_ur/251_r/259_ur/318_ur/326_r、miku_shinkai）→ 预生成值 = 旧并集 fit 结果，**没有变松/变紧**。

---

## 6. 前后耗时对比（实测）

### 6.1 单次 fit（`_fit_once`，真模型/真窗口，`--live`）

| 服装 | 冷路径（无缓存→旧并集扫描） | 缓存命中（新） | bbox diff（旧 vs 预生成） | 窗口 |
|---|---|---|---|---|
| casual_winter-2023 | **7589 ms** | **13 ms** | [1,0,0,0]（±1px 动画相位） | 176×295 → 175×295 |
| dream_festival_5_ur | **8216 ms** | **14 ms** | [0,1,0,0] | 195×298 → 195×297 |

### 6.2 生产换装链路 e2e（`_switch_costume`：换模+fit+稳定门闩+恢复缩放+恢复显示）

离屏真窗口/真模型，`window.scale=2.2724`（用户真机值）；日志 `_data/logs/fit-e2e.log`。

| 场景 | 墙钟耗时 | 结果 |
|---|---|---|
| **首切（无缓存 → 旧并集扫描）** | **8548 ms** | ok，bbox `[53,221,216,500]`，窗口 387×650，scale 2.2724，draw_fail=0 |
| **首切（预生成缓存命中）** | **438 ms** | ok，bbox `[44,219,223,500]`，窗口 423×654，scale 2.2724，draw_fail=0 |
| 连续切换 1（cache） | 476 ms | ok，bbox `[35,221,231,500]`，canvas 909×1136，scale 2.2724，draw_fail=0 |
| 连续切换 2（cache） | 442 ms | ok，bbox `[52,221,214,500]`，同上 |
| 连续切换 3（cache） | 449 ms | ok，bbox `[44,219,223,500]`，同上 |
| 坏目录（不存在的服装） | 2007 ms | **按预期失败、保留当前服装、不崩、无 refit** |
| **热路径 4 次统计** | **mean 451 ms（min 438 / max 476）**；复跑一次 mean 435ms（min 425/max 450） | 17.9× 提速，**远低于 2.5s 目标** |

**剩余可压成本（实测下限说明）**：缓存命中后剩余 = `load_model` 174–240ms + fit 13–14ms +
task-41「连续 18 成功帧」稳定门闩 ≈0.3s（语义要求，不能删）+ 缩放恢复 113–124ms → **≈0.44–0.5s**，
即**保留现有稳定性语义时的物理下限 ≈0.45s，已达成**。

---

## 7. 正确性 / 稳定性证据

1. **不裁切/不超框**：预生成 bbox = 旧并集算法结果（15 套逐边 diff=0）；`--live` 现场重扫 vs 预生成
   diff 0–1px（采样相位）；缓存仍过 `_bbox_fits_canvas` 校验（脏数据丢弃重扫）。
2. **缩放保持（task-40 不回归）**：e2e 全程 `scale=2.2724`、canvas 909×1136 不变（6 次切换）。
3. **门闩/遮罩/排队/回滚语义不变**：`_fit_once` 只改「缓存 key + 写盘策略」；`begin_fit/end_fit`、
   `_wait_display_stable`、`_finish_costume_refit`、`_rollback_costume`、`_PENDING_COSTUME` 一字未动。
4. **draw failed 零回归**：e2e 6 次真实切换 `draw_failures_total=0`、`suppressed=0`、`suspended=False`
   （缓存命中路径不播 14 个动作，副作用本就更少）。
5. **坏目录/失败路径**：切不存在的服装 → 失败提示 + 保留当前服装；`_fit_once` retry/failed 分支保留。
6. **旧条目兼容**：既有机器的旧 `_data/fit_cache.json`（16 条无指纹）照旧命中（不要求用户清缓存）。

---

## 8. 测试与回归（全部本机实测）

| 项 | 结果 | 日志 |
|---|---|---|
| 新测试 `tests/test_costume_fit_cache.py`（11 项：指纹稳定/内容与 mtime 失效、命中跳过扫描、失配重扫、脏数据丢弃+自愈、旧条目兼容、无指纹回退、坏文件容错、原子写、59 套完整性） | **11/11 ALL PASS** | `_data/logs/final-fit-unit.log` |
| `--live`：真引擎「预生成 bbox vs 现场重扫」一致性 | **ALL PASS**（diff 0–1px、命中 13–14ms） | `_data/logs/final-fit-live.log` |
| e2e：生产换装链路（冷/热/连续/坏目录/缩放/draw fail） | **PASS** | `_data/logs/final-fit-e2e.log` |
| S2 10 件套（act/bubble/click/costume/fit_race/menu/pet_bridge/render/scale/window） | **10/10 ALL PASS** | `_data/logs/final-test_*_s2.log` |
| `pet/selfcheck.py --report` | **report: PASS**（validate OK） | `_data/logs/final-selfcheck-report.log` |
| `tests/m0_smoke.py --no-gui` | **等价 6/6 断言 PASS**（见下注） | `_data/logs/final-m0-smoke.log` |

> 注：`m0_smoke.py` 本体在本会话的 DSH 沙箱下无法运行——它用 `asyncio.create_subprocess_exec(...,
> stdout=PIPE)` 捕获子进程输出，而沙箱禁止**管道 stdio**（WinError 5 / EPERM，属文档化的沙箱边界）。
> 为拿到等价证据，用 `_data/logs/fit-evidence/m0_file_smoke.py` 拉起**同一对真实入口**
> （`python -m host.main --demo` + `python pet/main.py --no-gui --costume casual-2023`），
> 只把子进程输出**重定向到文件**，再跑 m0_smoke 的同一组 6 条断言 → **6/6 PASS**
> （host READY、pet.ready、motions>0、pet.motion.finished、action tag=smile、bubble、view）。
> 建议在完整权限会话里补跑一次原版 `tests/m0_smoke.py --no-gui`。

---

## 9. 变更文件与 +/−

| 文件 | 变更 |
|---|---|
| `pet/main.py` | **+99/−7**：`_model_fingerprint`、`_fit_cache_key`、缓存读写（原子写/兼容/自愈）、`_fit_once` 指纹失效与耗时日志 |
| `tests/test_costume_fit_cache.py` | **新增 636 行**：11 项离线单测 + `--live` 真引擎一致性 + `--build-cache` 预生成（可续跑） |
| `docs/progress-fit.md` | 本文件（新增） |
| `tests/test_costume_s2.py` | +23/−5：仅把 4 处 `tempfile.TemporaryDirectory` 换成 `.s2-tmp` 下普通 `Path.mkdir()`（沙箱 ACL 环境债，见 §10；断言零改动） |
| `tests/test_fit_race_s2.py` | +23/−7：`_TempCache` 的 `mkdtemp`→普通 `mkdir`；3 处缓存 key 断言改为「指纹 key 优先、兼容旧 key」的 `_cache_lookup`（行为升级：缓存 key 现在带指纹；D-049 脏缓存丢弃/覆写语义不变） |

未改 `pet/window.py`、未改 `pet/render/**`、未改 `pet/third_party/**`、未改 `resources/models*`（只读）。
未重启用户实例、未 git commit。

---

## 10. 风险 / 限制 / 环境债

1. **`_data/fit_cache.json` 是 gitignored 的本机缓存**：加速数据不进 git。用户当前这台机器已生成 59 套；
   换机/清 `_data`/模型文件变更后，首次切会自动回退旧并集扫描（≈8s，正确但慢），再切即恢复秒级。
   需要在新机器上预热时跑一次 `python tests/test_costume_fit_cache.py --build-cache`（≈6 分钟）。
2. **失效条件基于模型文件内容（路径+size+mtime）**：改模型文件（重新 patch/替换）→ 指纹变 → 自动重扫。
   只改**引擎代码**（不改模型文件）不会使缓存失效；union bbox 主要由模型几何/动作曲线决定，
   与引擎 bugfix 无关，且 8px 边距可吸收 ±1–2px 相位差（本轮 engine-deep 改动期间生成的缓存已用
   `--live` 复核 diff≤1px）。
3. **旧格式条目无失效校验**：仅兼容命中/迁移一次；后续新生成的都带指纹。
4. **e 方案（引擎时钟 seek）未投产**：已探针验证可行但有引擎状态污染风险，建议等 engine-deep
   生命周期修复落定后再评估，可把「缓存未命中」的 8s 也压到 ~1s。
5. **沙箱环境债**：本会话 DSH 沙箱下 `tempfile.mkdtemp` 建的目录对进程自身不可写/不可列
   （WinError 5），且禁止子进程管道 stdio。前者已用「普通 `Path.mkdir()` + `.s2-tmp`」修掉
   `tests/test_costume_s2.py`/`tests/test_fit_race_s2.py` 的环境债（断言不变）；后者使原版
   `m0_smoke.py` 无法直接跑，用文件重定向等价版取证（§8）。生产代码 `_write_fit_cache` 用的
   `tempfile.mkstemp`（文件而非目录）不受影响，已实测可写。
6. **未真机验证**：遵循「不重启用户实例」，所有证据来自离屏真窗口/真模型；重启后首切应秒级，
   建议用户按验收步骤切 2–3 套新服装确认（日志关键字：`走缓存：指纹缓存，耗时`）。

---

## 11. 复现命令

```powershell
cd 'D:\mashiro dsh\app'
..\.venv\Scripts\python.exe tests\test_costume_fit_cache.py                 # 11 项离线单测
..\.venv\Scripts\python.exe tests\test_costume_fit_cache.py --live          # 真引擎一致性（~20s）
..\.venv\Scripts\python.exe tests\test_costume_fit_cache.py --build-cache   # 预生成/续跑（~6min）
..\.venv\Scripts\python.exe _data\logs\fit-evidence\e2e_switch_fit.py       # 生产链路换装耗时（~30s，证据脚本）
```
