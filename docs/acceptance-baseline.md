# 验收基线：全量回归（2026-11-28，HEAD `38616f3`）

> 会话：teammate `verifier`（验收与回归专线）｜工作目录 `D:\mashiro dsh\app`
> 解释器：`D:\mashiro dsh\.venv\Scripts\python.exe`（Python 3.12.14）
> 运行方式：**串行**逐项独立子进程（单测超时 600s，不并发，避免把用户桌宠卡死）
> 应用实例：**全程未重启/未 kill**（用户 host/pet PID 2220/26032 前后均在；`m0_smoke` 自起随机端口 host + `pet --no-gui`，不连用户实例）
> 一键复现：`..\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py`（本次交付的 runner，见 §6）

## 0. TL;DR（结论先行）

| 项 | 数据 |
|---|---|
| 测试项 | 首轮 **33 项**（31 个 `tests/test_*.py` + `m0_smoke` + `pet/selfcheck --report`）；二轮 **36 项**（并行分支又新增 3 个测试文件）；二轮后 s6-ui 分支再新增 `test_ui_accept_s6.py`（当前仓库 `tools/run_all_tests.py` 发现 **37 项**） |
| 首轮结果（起点工作树干净） | **PASS 30 / 环境债 3**（另有 2 项 runner 汇总行误判，实为 PASS）· 总耗时 **98.1s** |
| 二轮结果（工作树已含并行分支改动） | **PASS 33 / 环境债 3 / 偶发 1**（`test_logging_s6` 单跑复现 PASS 7/7）· 总耗时 **102.6s** |
| 真回归 | **0**（可测范围内；未发现 HEAD 引入的代码回归） |
| 环境债 | ① DSH 沙箱 + `tempfile` 0o700 临时目录（`test_fit_race_s2` / `test_costume_s2`）② DSH 沙箱禁命名管道（`m0_smoke`）③ 历史 KWS ACL 债（本次未触发） |
| 需并行分支落地后复跑 | `test_proactive_s5` / `test_senses_s5` / `test_brain_s4` / `test_settings_s6`（`host/proactive/*` + `shared/config.py` 正在被 greeting-rules 分支改）；`test_ui_accept_s6`（s6-ui 分支新测试，当前单跑 66/71，5 项失败待该分支确认是期望中间态还是代码差异） |

## 1. 环境与方法

- **HEAD**：`38616f3`（会话收尾交接提交）；首轮开始时 `git status` **干净**。
- **并行分支影响（重要）**：首轮跑到 13:16:44 时工作树出现未提交改动 ——
  `host/proactive/rules.py`、`host/proactive/scheduler.py`、`host/proactive/__init__.py`、
  `host/proactive/generator.py`、`resources/proactive/rules.json`、`shared/config.py`（greeting-rules 分支），
  以及 `.s2-tmp/*`（fit-perf 分支的临时探针）。
  因此**首轮后段测试是在「工作树已脏」的状态下跑的**；二轮则全程含这些改动。
  涉及这些文件的功能套件（proactive/senses/brain/settings）虽都 PASS，但**可能含中间态**，见 §5 复跑建议。
- **串行纪律**：逐个测试独立进程；重负载套件（voice/costume/act/render）排在最后；全程无并发大进程。
- **产物位置**：
  - 首轮逐项 stdout/stderr：`_data/acceptance/logs/<测试名>.out.log` / `.err.log`
  - 首轮机读结果：`_data/acceptance/results.jsonl`；进度：`_data/acceptance/progress.txt`
  - 二轮（`tools/run_all_tests.py` 自证）：`_data/test-runs/20261128-131947/`
  - 二轮机读/报告：`_data/acceptance/run_all_tests-report.json` / `.md`
  - 并行改动快照：`_data/acceptance/parallel-changes.txt`

## 2. 全量结果表

> 条数 = 该测试自己打印的 `PASS` 用例行数；`—` 表示该测试是整体 self-check，不逐条打印（结尾 `ALL PASS`）。
> 耗时取首轮（干净起点）；二轮新增测试取二轮。

| # | 测试 | 首轮 | 二轮 | 条数 | 首轮耗时 | 备注 |
|---|---|---|---|---|---|---|
| 1 | `test_contracts_schema.py` | PASS | PASS | 20 | 0.1s | 契约 v3 |
| 2 | `test_bus_roundtrip.py` | PASS | PASS | 6 | 1.2s | |
| 3 | `test_loopbridge.py` | PASS | PASS | 9 | 0.4s | |
| 4 | `test_integrate_quit.py` | PASS | PASS | 6 | 0.2s | |
| 5 | `test_memory_window_foreground_s4m.py` | PASS | PASS | 11 | 0.3s | D-061 前置回归 |
| 6 | `test_action_tags_s4.py` | PASS | PASS | 21 | 1.5s | |
| 7 | `test_memory_throttle_s4.py` | PASS | PASS | 10 | 1.2s | Q12 节流 |
| 8 | `test_relationship_baseline_s4.py` | PASS | PASS | 7 | 0.6s | 关系只升不降 |
| 9 | `test_logging_s6.py` | PASS | **FAIL(偶发)** | 7 | 2.4s | 二轮 1/7 失败=子进程 `--once` 未等到回合收尾行；**单跑复跑 PASS 7/7**，见 §3.3 |
| 10 | `test_bubble_s2.py` | PASS | PASS | — | 0.5s | 气泡锚点/拖动 |
| 11 | `test_bubble_sync.py` | PASS | PASS | 8 | 5.8s | |
| 12 | `test_session_catchup_s4.py` | PASS | PASS | 10 | 4.0s | |
| 13 | `test_tts_recovery.py` | PASS | PASS | 9 | 6.0s | |
| 14 | `test_voice_gsv_s3b.py` | PASS | PASS | 68 | 49.0s | 重负载；音频设备为 fake |
| 15 | `test_voice_asr_s3a.py` | PASS | PASS | 36 | 1.8s | `36/36 PASS`（首轮 runner 汇总行误判为 NOSUMMARY，已修 runner） |
| 16 | `test_brain_s4.py` | PASS | PASS | 40 | 3.4s | |
| 17 | `test_proactive_s5.py` | PASS | PASS | 25 | 2.8s | 可能含 greeting 分支中间态 |
| 18 | `test_senses_s5.py` | PASS | PASS | 21 | 0.3s | 可能受 `shared/config.py` 改动影响 |
| 19 | `test_settings_s6.py` | PASS | PASS | 78 | 0.8s | |
| 20 | `test_ui_s6.py` | PASS | PASS | 85 | 1.2s | offscreen |
| 21 | `test_memory_ui_s4m.py` | PASS | PASS | 203 | 2.1s | offscreen |
| 22 | `test_memory_edit_s4m.py` | PASS | PASS | 93 | 1.2s | 临时路径写库 |
| 23 | `test_click_s2.py` | PASS | PASS | — | 0.3s | self-check |
| 24 | `test_menu_s2.py` | PASS | PASS | — | 0.4s | self-check |
| 25 | `test_pet_bridge_s2.py` | PASS | PASS | — | 0.4s | self-check |
| 26 | `test_window_s2.py` | PASS | PASS | — | 2.9s | 真 GL 离屏 |
| 27 | `test_scale_s2.py` | PASS | PASS | — | 5.7s | 真渲染 paintGL 四档 |
| 28 | `test_render_s2.py` | PASS | PASS | — | 0.2s | 真模型 `dream_festival_5_ur` |
| 29 | `test_act_s2.py` | PASS | PASS | — | 0.4s | self-check |
| 30 | `test_fit_race_s2.py` | **FAIL** | **FAIL** | 0 | 0.3s | **沙箱环境债**（tempfile 0o700 写不进），非回归 → §3.1 |
| 31 | `test_costume_s2.py` | **FAIL** | **FAIL** | 0 | 0.3s | **同一沙箱环境债**（TemporaryDirectory cleanup），非回归 → §3.2 |
| 32 | `tests/m0_smoke.py`（`--no-gui`） | **FAIL** | **FAIL** | — | 0.2s | **沙箱禁命名管道**（asyncio 子进程 stdio），非回归 → §3.4 |
| 33 | `pet/selfcheck.py --report` | PASS | PASS | — | 0.2s | `validate OK / report: PASS` |
| 34 | `test_asr_ab.py` | （二轮新增） | PASS | 16 | 0.4s | 并行分支 s3a-asr 新增 |
| 35 | `test_memory_accept_s4.py` | （二轮新增） | PASS | 70 | 1.0s | 并行分支 s4-memory 新增 |
| 36 | `test_proactive_greeting.py` | （二轮新增） | PASS | 25 | 0.3s | 并行分支 greeting-rules 新增 |
| 37 | `test_ui_accept_s6.py` | （二轮后新增） | **FAIL 66/71** | 71 | 1.1s | 并行分支 s6-ui 的**在写**验收测试：5 项失败（`memory.py_no_sqlite` / `qt_thread_submits_without_await` / `startup_path_source_clean` / `bubble_final_is_authoritative` / `chat_and_bubble_text_identical`）→ 交 s6-ui 分支确认（不是本基线结论，勿当已确认回归） |

**合计**：首轮 33 项 → PASS 30 / 环境债 3 / 真回归 0；二轮 36 项 → PASS 33 / 环境债 3 / 偶发 1 / 真回归 0。
> 说明：二轮之后 s6-ui 分支又新增 `test_ui_accept_s6.py`（单跑 66/71）。该文件属别的分支仍在写，
> 其失败**不计入**本基线结论；Lead 需要时由 s6-ui 交付后复跑确认。

## 3. 失败项分类（逐条，含证据）

### 3.1 `test_fit_race_s2.py` —— **DSH 沙箱环境债（非代码回归）**

> ⚠️ **后续状态**：本项已由上游 task-49（`bb92fab`，修测试侧沙箱 tempfile 用法）解除 ——
> HEAD `e336879` 起同一沙箱内也 PASS，见 §7.3。本节保留当时（HEAD `38616f3`）的原始判定。

- **现象**（`_data/acceptance/logs/test_fit_race_s2.py.err.log`）：
  ```
  FAIL (3):
    - 缓存里写的是 1× bbox: got None, want [56, 221, 215, 500]
    - 缓存写的是 1× bbox: got None, want [56, 221, 215, 500]
    - test_dirty_fit_cache_is_discarded 抛异常: PermissionError: [Errno 13] Permission denied:
      'D:\\mashiro dsh\\app\\.s2-tmp\\fit-cache-xxxx\\fit_cache.json'
  ```
- **根因（已做最小复现）**：测试内 `_TempCache` 用 `tempfile.mkdtemp()` 建临时目录（Windows 上以
  mode `0o700` 创建）。在当前 DSH **workspace-write 沙箱**里，这类 0o700 目录**同进程也写不进**；
  前两条「缓存 bbox=None」是缓存写失败的连带结果。
  最小复现（`_data/acceptance/probe_tmp_perm*.py` 实测）：
  ```text
  d.mkdir()（默认 mode）→ 写 d/x.json            : OK
  os.mkdir(d, 0o700) → 写 d/x.json              : PermissionError [Errno 13]
  tempfile.mkdtemp(...) → 写 d/fit_cache.json    : PermissionError [Errno 13]
  ```
  stderr 带 `[sandbox: file access denied under workspace-write mode]` 标记，属**沙箱策略**而非产品代码。
- **为何判定非回归**：① 全程 `git status` 中 **`pet/**` 零改动**；② 同 HEAD 历史记录（progress §75/§76/§77）
  明确「10 个 S2 测试 ALL PASS」含本测试；③ 失败点全部是临时目录写权限，无逻辑断言失败。
- **复跑方式**：在**非沙箱/完整权限**会话执行 `python tests/test_fit_race_s2.py`（预期 ALL PASS）。

### 3.2 `test_costume_s2.py` —— **同一沙箱环境债（非代码回归）**

> ⚠️ **后续状态**：同 §3.1，已由 task-49 解除（HEAD `e336879` 起沙箱内 PASS；见 §7.3）。

- **现象**：测试第一项 `test_list_costumes` 的 `TemporaryDirectory` 退出清理时崩：
  ```
  tempfile.py → _resetperms → os.chmod(path, 0o700)
  PermissionError: [WinError 5] 拒绝访问。: 'C:\\Users\\zhang\\AppData\\Local\\Temp\\dsh-…\\costume-list-…'
  ```
- **根因**：同 §3.1 的 `tempfile` 0o700 沙箱策略（系统 temp 下 `dsh-…` 是 DSH 的临时目录）。
  测试逻辑还没跑完就被清理阶段打断（所以 output 为空）。
- **为何判定非回归**：同一提交历史记录「10 个 S2 测试 ALL PASS」；失败点是临时目录 chmod，不是服装切换逻辑。
- **复跑方式**：非沙箱会话 `python tests/test_costume_s2.py`。

### 3.3 `test_logging_s6.py` —— **偶发/负载抖动（非回归，已复现 PASS）**

- 首轮（13:16:09，干净树）**PASS 7/7**；二轮（13:19:57，并行分支高负载时）`test_non_run_cmd_launch_writes_log`
  失败：子进程 `python -m host.main --once 你好` 没有在超时内写出回合收尾行。
- **隔离复跑**（13:25:41）：**PASS 7/7**，且子进程日志正常：
  ```
  [once] 1 个 run-*.log；中文用户输入原样：user='你好'
  [once] 原样行：… host.integrate [turn #1] 开始 source=text trace=… user='你好'
  ```
- **判定**：并行分支/并行 agent 高负载下的**时序偶发**（该用例启动真实 host 子进程 + 等日志落盘），非回归。
  §5 复跑时若再偶发，建议单独串行复跑判定。

### 3.4 `tests/m0_smoke.py` —— **DSH 沙箱禁命名管道环境债（非代码回归）**

- **现象**（`_data/acceptance/logs/tests_m0_smoke.py.err.log`）：
  ```
  asyncio → windows_utils.pipe → _winapi.CreateFile(...)
  PermissionError: [WinError 5] 拒绝访问。
  ```
- **根因**：Windows 上 `asyncio.create_subprocess_exec` 用**命名管道**接子进程 stdio；DSH 沙箱
  （workspace-write/read-only 两种受限模式）**禁止命名管道**（Harness 文档化边界）。host 进程都还没起来。
- **为何判定非回归**：失败发生在「起子进程」这一步，产品代码未参与；历史会话中该冒烟测试均为
  `M0 smoke: ALL PASS`。
- **复跑方式**：非沙箱/完整权限会话 `python tests/m0_smoke.py`（脚本内部已给 pet 传 `--no-gui`，不会弹窗）。

### 3.5 首轮 runner 的两个「PASS 误报」（已修正）

- `test_voice_asr_s3a.py`：`36/36 PASS`（退出码 0），但首轮 runner 只认 `ALL PASS` / `PASS n/n` 格式，
  标成 `PASS_NOSUMMARY`。
- `pet/selfcheck.py --report`：输出 `validate: OK / report: PASS`（退出码 0），同样被标汇总行缺失。
- **已修**：`tools/run_all_tests.py` 以**退出码为权威判据**（PASS = exit 0），汇总行只用于展示与失败初分类。

## 4. 已知环境债清单（本机，不重复修）

| # | 环境债 | 影响 | 处理 |
|---|---|---|---|
| 1 | **DSH 沙箱 + `tempfile` 0o700 目录**（本次新发现） | `test_fit_race_s2`、`test_costume_s2` 在沙箱内必失败 | 非沙箱会话复跑；不在产品代码里修 |
| 2 | **DSH 沙箱禁命名管道** | `m0_smoke` 在沙箱内必失败 | 非沙箱会话复跑 |
| 3 | **KWS 唤醒词权重 ACL**（`resources/asr/sherpa-onnx-kws-…/tokens.txt` 拒绝访问，修法不持久，见 `docs/asr-status.md` §5） | 唤醒词真跑相关断言（本次 `test_voice_asr_s3a` 36/36 未触发该项） | 已记录，不重复修；需要时非受限会话重解压 |
| 4 | 不可读残留：`_data/test-tmp/m700*`、app 根 `s6-ui-test-*` | 无测试引用、清不掉 | 忽略（asr-status §5 #10） |
| 5 | `asr.enabled` / `always_listening` / `hotkey` / `whisper_device` 未接线 | 改这些键无效果 | 文档已标注，勿误判 |

## 5. 并行分支影响与复跑建议

首轮 13:16:44 起、二轮全程，工作树含以下未提交改动（非本分支）：
`host/proactive/*`、`resources/proactive/rules.json`、`shared/config.py`（greeting-rules），
`.s2-tmp/*`（fit-perf），`docs/*`，以及二轮时新增的测试/工具
（`tests/test_asr_ab.py`、`tests/test_memory_accept_s4.py`、`tests/test_proactive_greeting.py`、`tools/asr_ab.py`）；
二轮后 s6-ui 分支又新增 `tests/test_ui_accept_s6.py`。

**Lead 在分支交付后请点名复跑（按依赖面）**：

1. greeting-rules 落地后：`test_proactive_s5.py`、`test_senses_s5.py`、`test_proactive_greeting.py`、`test_brain_s4.py`、`test_settings_s6.py`；
2. fit-perf / engine-deep 若改 `pet/**`：S2 十件套 —— `test_act_s2 / test_render_s2 / test_window_s2 / test_scale_s2 / test_costume_s2 / test_fit_race_s2 / test_click_s2 / test_menu_s2 / test_pet_bridge_s2 / test_bubble_s2` + `m0_smoke` + `pet/selfcheck --report`；
3. s4-memory / s3a-asr 落地后：`test_memory_ui_s4m / test_memory_edit_s4m / test_memory_accept_s4 / test_voice_asr_s3a / test_asr_ab`；
4. s6-ui 落地后：`test_ui_accept_s6.py`（当前单跑 66/71，5 项失败需该分支确认期望 vs 代码）+ `test_ui_s6 / test_settings_s6 / test_click_s2`。

**一键复跑命令（串行、安全）**：
```powershell
cd "D:\mashiro dsh\app"
..\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py --only test_proactive_s5.py,test_senses_s5.py,test_brain_s4.py
# 或全量（约 100s；重负载在最后）：
..\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py --md _data\acceptance\latest.md
```
> 沙箱会话里全量会稳定出现 §3 的 3 项环境债失败；**非沙箱会话应全绿**。判读时先看失败原因分类，别把环境债当回归。

## 6. 交付：`tools/run_all_tests.py`（一键串行全量）

```text
用法（app/ 下）:
  ..\.venv\Scripts\python.exe -X utf8 tools\run_all_tests.py            # 全量（含 m0 + selfcheck）
  ... --skip-heavy          # 跳过 voice/asr/act/render/costume/fit_race 重负载，先看快回归
  ... --only test_senses_s5.py,test_brain_s4.py
  ... --list                # 只列出将跑的项
  ... --md _data\report.md --json _data\report.json
  ... --timeout 600 --fail-fast
```

- 特性：**串行**独立子进程；超时杀进程树；每项完整日志落 `_data/test-runs/<时间戳>/`；
  失败初分类（超时 / 沙箱文件策略 / 沙箱命名管道 / ACL / 无汇总行 / 依赖缺失）；
  报告头记录 git HEAD + 工作树脏文件（并行分支中间态有据可查）；退出码 0=全 PASS。
- 本次二轮自证：36 项、102.6s、`PASS 32 / FAIL 4`（4 = 3 环境债 + 1 偶发，见 §3），
  报告 `_data/acceptance/run_all_tests-report.md`。
- 安全边界：不 kill/不重启用户实例；只有 `m0_smoke` 起临时子进程（随机端口 + `--no-gui`）。

## 7. 最终全量复跑 @ HEAD `e336879`（2026-11-28 收尾，task-42→50 全部入库后）

> **本轮收尾验收证据**。执行：`tools/run_all_tests.py`（串行、每项独立子进程、超时 600s）；
> stdout/stderr 重定向到 `_data/logs/accept-final/`，终端只看摘要。
> 用户应用新实例（13:55 启动，host/pet PID 13096/27956，38480 + TTS 9880）**未 kill、未重启**，
> 跑完后进程与两个端口均在（本次复跑只做进程内/离屏测试；`m0_smoke` 自起随机端口 + `pet --no-gui`，不连用户实例）。

### 7.1 总览

| 项 | 数据 |
|---|---|
| HEAD | **`e336879`**（task-42→50 全部入库：greeting/基线/UI/记忆/文案/S5/语音/ASR/fit 缓存/引擎残留修复） |
| 工作树 | 仅 `.gitignore` + `docs/{LIVE-STATE,ask-lead1,replies-S1}.md` 已改（**产品代码 host/pet/shared 干净**） |
| 测试项 | **42**（39 个 `tests/test_*.py` + `tests/m0_smoke.py` + `pet/selfcheck.py --report`） |
| 结果 | **PASS 41 / FAIL 1 / 真回归 0 / 偶发 0** |
| 总耗时 | **114.4s**（串行；重负载 `voice_gsv` 39.3s、`engine_switch_gl` 10.0s 为大头） |
| 唯一失败 | `tests/m0_smoke.py` = **DSH 沙箱命名管道环境债**（同 §3.4；非代码回归，需非沙箱会话复跑） |
| 产物 | `_data/logs/accept-final/{run_all_tests.out.log,report.md,report.json,env.txt}`；逐项日志 `_data/test-runs/20261128-135754/` |

### 7.2 上游分支新增测试（全部 PASS，本轮首次进全量）

| 测试 | 结果 | 条数/断言 | 耗时 | 来源 |
|---|---|---|---|---|
| `test_engine_lifecycle.py` | PASS | self-check | 0.6s | task-50 引擎残留：LuaJIT state 隔离/单帧失败同帧重试 |
| `test_engine_switch_gl.py` | PASS | self-check（真 GL） | 10.0s | task-50 换模型端到端，draw failed 同帧重试恢复 |
| `test_costume_fit_cache.py` | PASS | self-check | 0.6s | task-49 fit 缓存（内容指纹 key/旧条目迁移/原子写） |
| `test_asr_ab.py` | PASS | 16 | 0.4s | task-48 ASR A/B/C 自动化（asr_ab.py） |
| `test_voice_accept_s3b.py` | PASS | 36 | 0.4s | task-47 S3b 说 + S7 语音卫生只读验收 |
| `test_memory_accept_s4.py` | PASS | 70 | 1.0s | task-45 记忆库 v2 边界 |
| `test_proactive_greeting.py` | PASS | 25 | 0.3s | task-42 启动问候/回座问候 |
| `test_senses_watch.py` | PASS | 11 | 0.3s | task-46 S5 观察工具 |
| `test_ui_accept_s6.py` | PASS | 71 | 0.4s | task-44 UI/集成验收 |

### 7.3 失败分类与环境债状态（对照 §3）

1. **`tests/m0_smoke.py` = 沙箱命名管道环境债（唯一失败，非回归）**：与 §3.4 同一根因
   （`asyncio.create_subprocess_exec` → Windows 命名管道 `CreateFile` → `PermissionError [WinError 5]`）。
   需在**非沙箱/完整权限会话**复跑 `python tests/m0_smoke.py`（历史非沙箱均 `M0 smoke: ALL PASS`）。
2. **历史 2 项 tempfile 0o700 环境债已解除**：§3.1 `test_fit_race_s2`、§3.2 `test_costume_s2`
   本次在**同一沙箱内均 PASS**（0.3s / 1.1s）。原因：上游 task-49（`bb92fab`）顺带修了这两个测试的
   沙箱 tempfile 用法。这反向印证 §3 当时的判定 —— 那是**测试/沙箱侧环境债，不是产品回归**。
3. **偶发 flake：本次 0**。§3.3 的 `test_logging_s6` 本次 PASS（7/7，2.4s），未复现（上次是并行高负载时序抖动）。
4. **真回归：0**。即除上述沙箱环境债外，HEAD `e336879` 下全部 41 项绿。

### 7.4 全 42 项明细（原样取 `report.md`）

| # | 测试 | 结果 | PASS行 | 耗时 |
|---|---|---|---|---|
| 1 | `test_contracts_schema.py` | PASS | 20 | 0.1s |
| 2 | `test_bus_roundtrip.py` | PASS | 6 | 1.2s |
| 3 | `test_loopbridge.py` | PASS | 9 | 0.4s |
| 4 | `test_integrate_quit.py` | PASS | 6 | 0.2s |
| 5 | `test_memory_window_foreground_s4m.py` | PASS | 11 | 0.3s |
| 6 | `test_action_tags_s4.py` | PASS | 21 | 1.5s |
| 7 | `test_memory_throttle_s4.py` | PASS | 10 | 1.3s |
| 8 | `test_relationship_baseline_s4.py` | PASS | 7 | 0.6s |
| 9 | `test_logging_s6.py` | PASS | 7 | 2.4s |
| 10 | `test_bubble_s2.py` | PASS | — | 0.5s |
| 11 | `test_bubble_sync.py` | PASS | 8 | 5.8s |
| 12 | `test_session_catchup_s4.py` | PASS | 10 | 4.0s |
| 13 | `test_tts_recovery.py` | PASS | 9 | 5.9s |
| 14 | `test_brain_s4.py` | PASS | 40 | 3.2s |
| 15 | `test_proactive_s5.py` | PASS | 25 | 2.6s |
| 16 | `test_senses_s5.py` | PASS | 21 | 0.2s |
| 17 | `test_settings_s6.py` | PASS | 78 | 0.8s |
| 18 | `test_ui_s6.py` | PASS | 85 | 1.1s |
| 19 | `test_memory_ui_s4m.py` | PASS | 203 | 2.0s |
| 20 | `test_memory_edit_s4m.py` | PASS | 93 | 1.2s |
| 21 | `test_click_s2.py` | PASS | — | 0.3s |
| 22 | `test_menu_s2.py` | PASS | — | 0.3s |
| 23 | `test_pet_bridge_s2.py` | PASS | — | 0.4s |
| 24 | `test_window_s2.py` | PASS | — | 2.7s |
| 25 | `test_scale_s2.py` | PASS | — | 5.4s |
| 26 | `test_voice_gsv_s3b.py` | PASS | 68 | 39.3s |
| 27 | `test_voice_asr_s3a.py` | PASS | 36 | 1.7s |
| 28 | `test_render_s2.py` | PASS | — | 0.2s |
| 29 | `test_act_s2.py` | PASS | — | 0.4s |
| 30 | `test_fit_race_s2.py` | PASS | — | 0.3s |
| 31 | `test_costume_s2.py` | PASS | — | 1.1s |
| 32 | `test_asr_ab.py` | PASS | 16 | 0.4s |
| 33 | `test_costume_fit_cache.py` | PASS | — | 0.6s |
| 34 | `test_engine_lifecycle.py` | PASS | — | 0.6s |
| 35 | `test_engine_switch_gl.py` | PASS | — | 10.0s |
| 36 | `test_memory_accept_s4.py` | PASS | 70 | 1.0s |
| 37 | `test_proactive_greeting.py` | PASS | 25 | 0.3s |
| 38 | `test_senses_watch.py` | PASS | 11 | 0.3s |
| 39 | `test_ui_accept_s6.py` | PASS | 71 | 0.4s |
| 40 | `test_voice_accept_s3b.py` | PASS | 36 | 0.4s |
| 41 | `tests/m0_smoke.py`（`--no-gui`） | **FAIL** | — | 0.2s |
| 42 | `pet/selfcheck.py --report` | PASS | — | 0.2s |

### 7.5 结论

- **HEAD `e336879` 全量 42 项：PASS 41 / FAIL 1，真回归 0**，总耗时 114.4s。
- 唯一失败 `m0_smoke` 是**沙箱命名管道环境债**（非沙箱会话预期 `M0 smoke: ALL PASS`）；
  沙箱下其余 41 项全绿，含 9 项上游分支新增测试。
- 早期基线（§2，HEAD `38616f3`）的 3 项失败中，2 项 tempfile 环境债已被上游修复、1 项 `m0_smoke` 仍属沙箱限制。
- **真机待用户验收**清单：`docs/acceptance-voice.md`（12 项听感）、`docs/acceptance-memory-v2.md`、
  `docs/acceptance-ui.md`、`docs/acceptance-asr.md`、`docs/acceptance-s5.md`。

## 8. 附：复现命令与日志索引

```powershell
# 首轮（干净起点）数据重生成命令等价于：
..\.venv\Scripts\python.exe -X utf8 tests\<每个 test_*.py>
..\.venv\Scripts\python.exe -X utf8 tests\m0_smoke.py --no-gui
..\.venv\Scripts\python.exe -X utf8 pet\selfcheck.py --report

# 逐项日志：
#   首轮  _data\acceptance\logs\<测试名>.out.log / .err.log
#   二轮  _data\test-runs\20261128-131947\<测试名>.out.log / .err.log
```

> 本文件由 verifier 分支维护；不修改产品源码、不 git commit（改动留工作树由 Lead 统一提交）。
