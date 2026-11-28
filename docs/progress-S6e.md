# progress-S6e · task-15 / task-1：修日志管道（HANDOVER §A5 批次 C）

> 会话：`s6e-logpipe`（Agent Team）· 共享任务板 **task-1**（subject「task-15 修日志管道」，Lead 派工）
> 首脑：lead · 开工 @ 23:21 · 收工 @ 23:33
> 解释器：`D:\mashiro dsh\.venv\Scripts\python.exe`（3.12.14）· 不 pip / 不 commit / 不碰运行中 app / 不碰 TTS 9880
> 写作用域（严格）：`host/main.py`（仅 logging 接线）/ `host/logging_setup.py`（新建）/ `run.cmd` / `tests/test_logging_s6.py`（新建）/ 本文件
> 未改动：契约 v2、`shared/**`、`config.json`、`host/ui/**`、`host/integrate.py`、`pet/**`（`git status` 里其它 M 是别的队友的活）

## 1. 做了什么

把日志从「run.cmd 里 PowerShell `*>>` 重定向」改成 **host 进程内 `logging.FileHandler` 直写 UTF-8**，
落盘 `app/_data/logs/run-YYYYMMDD-HHMMSS.log`；`run.cmd` 只留纯 ASCII+CRLF 的启动/退出提示，
**不再回显逐行日志**；非 run.cmd 启动（`--once` / `--chat` / 直接 `-m host.main`）也有落盘日志。

1. **新建 `host/logging_setup.py`**（190 行）
   - `setup_logging(level, log_dir=None, console=None) -> Optional[Path]`：装 UTF-8 FileHandler
     （无 BOM、`errors="backslashreplace"`、不折行、每条 flush），格式与旧 `basicConfig` 完全一致：
     `%(asctime)s %(levelname)-7s %(name)-12s %(message)s` → 现有 grep/测试文风不用改；
   - `default_log_dir()` = `app/_data/logs`；`new_log_path()` = `run-YYYYMMDD-HHMMSS.log`；
   - `teardown_logging()` / `current_log_path()`；重复调用**幂等**（只清自己标记过的 handler）；
   - 目录不可写 → 返回 `None` 并退回控制台（**不因日志装不上让 host 起不来**）；
   - 环境变量：`MASHIRO_LOG_DIR`（测试隔离/多实例）、`MASHIRO_LOG_CONSOLE=1`（`--ui` 下看控制台日志的逃生门）。
2. **`host/main.py` 只加 logging 接线**（+7/−5）：删掉 `logging.basicConfig(...)`，改成
   `log_path = setup_logging(args.log_level, console=not args.ui)` + 一行「日志文件：…」INFO。其余零改动。
   - **`--ui`（产品形态）不镜像控制台**（文件 only）：控制台拖选=选取模式会阻塞写→冻结 Qt（HANDOVER §7 坑#3）；
   - 非 `--ui`（`--once/--chat/总线`）**保留 stderr 镜像**（与旧行为一致；`tests/m0_smoke.py` 依赖 stderr 日志行）。
3. **重写 `run.cmd`**（137 行，纯 ASCII+CRLF）：删掉 PowerShell `& python ... *>> $log` 那行；改成
   `"%PY%" -m host.main %PSARGS% 2>> "%CD%\_data\logs\console-<ts>.log"`：
   - stdout 留给控制台（只会有 READY / `--chat` 正文），stderr（pet 子进程日志 + 未捕获 traceback）
     用 **cmd 原生 `2>>` 按字节原始追加**（不经 PowerShell、不做 CP936 解码、不折 120 宽）；
   - 时间戳用 `for /f` 取 `Get-Date -Format yyyyMMdd-HHmmss`（纯 ASCII）；`set "PYTHONIOENCODING=utf-8"` 保证 host+pet 的 stderr 都是 UTF-8；
   - 启动/退出提示重写：明确「日志不回显 / 控制台拖选会冻 GUI」+ 日志与 stderr 路径；非 0 退出保留 pause，0 退出直接退；
   - 顺手修一个潜在坑：`if "%PSARGS%"==""` → `if not defined PSARGS`（参数带引号时旧写法会 `was unexpected at this time`）。
   单实例守卫 / venv 自检 / TTS 9880 逻辑**原样保留**。
4. **新建 `tests/test_logging_s6.py`**（7 项）：文件名/目录约定、中文 UTF-8 无 BOM、641 字符长行不截断、
   非 run.cmd 启动（`-m host.main --once "你好" --no-tts --port 0`）落盘、console 镜像开关、
   `MASHIRO_LOG_DIR` 覆盖、重复 setup 幂等。测试全程 `log_dir` 隔离在 `_data/test-tmp/` 并自行清理。
5. **自证方式**：旧日志只读取证 → 新管道单测/真跑 → 从**真 `run.cmd` 逐字提取改动过的 tail 段**
   做成临时 harness 用真 venv python 端到端跑（用户 app 在跑，真 run.cmd 会被单实例守卫挡，且不许停用户进程）→
   `--ui` offscreen 证明控制台无日志回显。

## 2. 接口变了什么（对外可见变化 / 迁移注意）

| 项 | 旧 | 新 |
|---|---|---|
| host 落盘日志路径 | `app/logs/run-*.log`（run.cmd PowerShell 写，UTF-16LE 错码+119 字折行） | **`app/_data/logs/run-YYYYMMDD-HHMMSS.log`**（host 进程内 UTF-8 直写，无折行） |
| 非 run.cmd 启动日志 | 无 | **有**（同一路径） |
| 控制台回显 | 逐行日志被 PowerShell 吞掉/错码 | **不逐行回显**；`--ui` 下 host 完全不写 stderr，非 `--ui` 只镜像到 stderr（`2>>` 时进 console 文件） |
| 新增 launcher stderr 原始捕获 | 无 | `app/_data/logs/console-YYYYMMDD-HHMMSS.log`（只含 pet 子进程日志/未捕获 traceback，cmd 按字节写，UTF-8） |
| 日志格式 | `asctime level-7 name-12 message` | **不变**（旧 grep 习惯继续可用） |
| 新环境变量 | — | `MASHIRO_LOG_DIR`（覆盖日志目录，测试/多实例用）；`MASHIRO_LOG_CONSOLE=1`（`--ui` 下强制镜像 stderr） |
| 契约 v2 | — | **零改动**；config.json 零改动 |
| `logs/` 旧目录 | run.cmd 写这里 | 不再写入（旧文件保留可查；建议后续 Lead 决定是否清理/改 docs 引用） |

注意（给 Lead/文档维护）：`docs/**` 里大量历史引用写的是 `logs/run-*.log`（如 HANDOVER §A3/HANDOFF/progress-S6 等，
**不是我改写的范围**），新日志在 `_data/logs/`；变更后「看一眼真机日志」的路径要跟着换。

## 3. 自证输出（原样）

### 3.0 修复前真机证据（只读 `app/logs/run-20261119-230530.log`，@23:23）

```text
== BEFORE 旧管道 run.cmd PowerShell *>> ==
  path : D:\mashiro dsh\app\logs\run-20261119-230530.log
  bytes: 66864 | head bytes: ff fe 70 00 79 00 74 00 68 00 6f 00
  UTF-16LE BOM(FF FE): True | UTF-8 BOM(EF BB BF): False
  encoding: utf-16 (BOM) | lines: 396 | max_line_chars: 119 | lines>=120chars: 0
  first log line (raw):
   | python.exe : 2026-11-19 23:05:31,149 INFO    host.ui.tray [ui] 鎵樼洏鑿滃崟灏辩华锛氭樉绀哄疇鐗?/ 鎵撳紑鑱婂ぉ绐?/ 闈欓煶 / 閫€鍑猴紙tray_available=T
旧管道折行/截断样本（UTF-16LE 解码后，错码原样；每行 max=119 字符）：
  L1 len=119 |python.exe : ... 鎵樼洏鑿滃崟灏辩华锛氭樉绀哄疇鐗?/ ... tray_available=T|
  L2 len=5 |rue锛?|   <- 下一行是折下来的尾巴（无时间戳/前缀）
  L100 len=119 |... outcome=ok 27 瀛?actions=[] emotion=tired in=7938 hi|
```

> 结论：① UTF-16LE+BOM、中文 `鎵樼洏鑿滃崟…`（UTF-8 字节被当 CP936 解）**全错码**；
> ② 每行硬折在 119/120 字符（`L100` 的 `in=7938 hi|` 明显是 `hit=` 被折走，`actions=`/`trace=` 同命）；
> ③ 旧文件在 `app/logs/`，且只有 run.cmd 会写。

### 3.1 ① 中文正确（同一次 `--once` 真跑，默认目录，@23:29:53）

命令（不设 `MASHIRO_LOG_DIR`，即真机默认 `_data/logs`）：

```text
cd "D:\mashiro dsh\app"
D:\mashiro dsh\.venv\Scripts\python.exe -X utf8 -m host.main --once "你好" --no-tts --port 0 --pet-timeout 1 --db "D:\mashiro dsh\app\_data\test-tmp\s6e-default\selftest.db"
```

```text
READY tcp://127.0.0.1:49693
贵安，浅仓同学。
===== EXIT=0 elapsed=3.7526552s =====
--- app/_data/logs 里新增的 run-*.log ---
Name                        Length LastWriteTime
----                        ------ -------------
run-20261119-232953.log       4358 2026/11/19 23:29:57
```

新日志文件（`run-20261119-232953.log`）原样行（`strict UTF-8 decode: OK` / 无 BOM）：

```text
2026-11-19 23:29:53,675 INFO    host         [host] 日志文件：D:\mashiro dsh\app\_data\logs\run-20261119-232953.log
2026-11-19 23:29:53,792 INFO    brain.persona 已加载：人设 10112 字 / 指纹 08263bc8 / 2 个文件（A_仓田真白.md、soul.md）
2026-11-19 23:29:54,824 INFO    host.integrate [host] --once：跑一轮就退出（输入='你好'）
2026-11-19 23:29:54,837 INFO    host.integrate [turn #1] 开始 source=text trace=bbe45011 user='你好'
2026-11-19 23:29:57,028 INFO    host.integrate [turn #1] 收尾 outcome=ok trace=bbe45011 首字=1631ms 总=2184ms in=6797 hit=6656 out=7 actions=[]
```

```text
== AFTER  新管道 host FileHandler UTF-8 ==
  path : D:\mashiro dsh\app\_data\logs\run-20261119-232953.log
  bytes: 4358 | head bytes: 32 30 32 36 2d 31 31 2d 31 39 20 32
  UTF-16LE BOM(FF FE): False | UTF-8 BOM(EF BB BF): False
  strict UTF-8 decode ok: True
  encoding: utf-8 | lines: 33 | max_line_chars: 170 | lines>=120chars: 9
```

新测试的独立中文自证（`tests/test_logging_s6.py`，@23:31:58）：

```text
     [chinese] 2026-11-19 23:31:58,236 INFO    host.selftest 中文自证：托盘菜单就绪（显示宠物/打开聊天窗/静音/退出）；回合收尾 outcome=ok；末尾 marker=中文结束。
  PASS  test_chinese_roundtrip_utf8_no_bom
```

> 判定：中文逐字可读、盘上就是 `msg.encode("utf-8")` 原字节、无 BOM、无 `鎵樼洏` 类错码特征。

### 3.2 ② 单行 >120 字符不截断（长 trace/JSON，@23:31:58）

```text
     [long-line] 构造单行长度 = 641 字符
     [long-line] 落盘单行长度 = 687 字符（>120，未截断）
     [long-line] 行尾 60 字符：…e", "idle01", "uziuzi04"], "hit": "body@(272,694)"} LONG-END
  PASS  test_long_line_not_truncated
```

测试断言（`tests/test_logging_s6.py::test_long_line_not_truncated`）：整条 641 字消息（含中文 + 长 JSON
`trace/out/actions/hit`）落盘后 `len(lines) == 1`、行尾是 `LONG-END`、`msg in line`、盘上字节含 `msg.encode()`。
真跑日志里也有实证：`[turn #1] 收尾 …` 单行 **138 字符**（旧管道会在 119 处折走 `out=/actions=`）；
整份日志 `max_line_chars: 170`、`lines>=120chars: 9`，全部一行到底。

### 3.3 ③ 非 run.cmd 启动也生成日志（@23:29:53）

即 3.1 的同一条命令：**没有经过 run.cmd**，`EXIT=0`，生成
`app/_data/logs/run-20261119-232953.log`（4358 bytes，33 行，UTF-8）。
（验收要求原文示例 `-m host.main --once "你好" --no-tts --port 0`；为了不碰用户正在用的
`data/mashiro.db` 另加了 `--db` 到临时目录、`--pet-timeout 1` 缩短等待，其余一致。）

### 3.4 run.cmd：纯 ASCII+CRLF、不再回显逐行日志

字节级检查（@23:31）：

```text
run.cmd                      bytes=6475   sha1=380b5510da96 nonascii=0
--- byte property re-check ---
len=6475 nonascii=0 CRLF=137 loneLF=0
--- forbidden patterns (\*>> / Tee-Object / Out-File / chcp) ---
(none above = good)
```

**launcher tail E2E**（用户 app 在跑 → 真 run.cmd 会被单实例守卫挡、也不许停用户进程；
于是从**真 `run.cmd` 逐字提取改动过的 tail 段**（`rem args` 起到 EOF，含 `_data\logs` mkdir 行）做成
`_data/test-tmp/run_tail_e2e.cmd`，用同一个 venv python 端到端跑，@23:30:47）：

```text
============================================================
 mashiro starting...
 python  : D:\mashiro dsh\app\..\.venv\Scripts\python.exe
 host log: D:\mashiro dsh\app\_data\logs\run-*.log  (UTF-8, written by host)
 stderr  : D:\mashiro dsh\app\_data\logs\console-20261119-233047.log
 stop    : close this window or Ctrl+C
 NOTE  : log lines are NOT echoed here on purpose.
         Windows console selection mode blocks writes and can freeze
         the GUI; press Esc if you ever drag-select this window.
============================================================

READY tcp://127.0.0.1:49814
贵安，浅仓同学。这么晚了还没休息吗？

 [ok] exited cleanly (code 0).
      host log: D:\mashiro dsh\app\_data\logs\run-*.log
      stderr  : D:\mashiro dsh\app\_data\logs\console-20261119-233047.log
===== HARNESS EXIT=0 elapsed=3.8960478s =====
```

- 控制台只有启动/退出提示 + READY + 正文 → **没有逐行日志回显**；
- stderr 原始捕获文件 `console-20261119-233047.log`（4413 bytes）与 host 文件日志同内容：
  `strict UTF-8 decode: OK`、`UTF-16LE BOM: False`、`max_line_chars: 170`、`lines>=120chars: 10`、
  `[turn #1] 收尾 (raw, len=139)` → cmd `2>>` 是**字节级**的，不再有 CP936 双层编码/折行；
- 失败分支也验过：传非法参数（`--definitely-not-an-arg`）→ 打印
  「`[X] exited with code 2 -- window kept open on purpose.`」+ 日志路径 + pause，退出码 2。

`--ui` 控制台静默证明（offscreen 3s，不弹窗、不碰 TTS，@23:31:05）：

```text
=== --ui（offscreen，3s 自动退出，不弹窗；验证 --ui 不镜像控制台）===
READY tcp://127.0.0.1:49869
===== EXIT=0 elapsed=25.7166248s =====
--- host log file ---
run-20261119-233105.log   5442
--- stderr bytes（应只有 Qt/第三方 warning；无 host 日志行）---
stderr bytes=1316
QFontDatabase: Cannot find font directory ...（Qt 自身的 offscreen 字体告警，与日志管道无关）
This plugin does not support propagateSizeHints()
```

> stderr 里只有 Qt 警告、**没有任何 host 日志行** → `--ui` 下日志只落盘、控制台不会回显。

### 3.5 ④ 现有回归 PASS（@23:31:58 复跑）

```text
$ .venv\Scripts\python.exe -X utf8 tests/test_integrate_quit.py
  PASS  test_missing_fields_do_not_stop
  PASS  test_other_fatal_error_keeps_running
  PASS  test_pet_error_branch_wired_in_on_message
  PASS  test_stop_is_idempotent
  PASS  test_user_quit_fatal_requests_stop
  PASS  test_user_quit_not_fatal_keeps_running
integrate quit tests: ALL PASS（6 项）
EXIT=0

$ .venv\Scripts\python.exe -X utf8 tests/test_tts_recovery.py
  动作末帧余量=400ms；无语音 idle 延迟=800ms；待机表情延迟=400ms
  气泡：SpeakStart ttl=30000ms → SpeakEnd replace ttl=1200ms；无语音默认 ttl=6000ms
tts recovery tests: ALL PASS（9 项）
EXIT=0
```
（`test_integrate_quit` 6 项全 PASS；`test_tts_recovery` 9 项全 PASS，明细见收工复跑输出。）

### 3.6 ⑤ 新测试 `tests/test_logging_s6.py` PASS（@23:31:58）

```text
S6e task-1：日志管道单测（UTF-8 落盘 / 长行不截断 / 非 run.cmd 启动有日志）
==============================================================================
     [chinese] 2026-11-19 23:31:58,236 INFO    host.selftest 中文自证：托盘菜单就绪（显示宠物/打开聊天窗/静音/退出）；回合收尾 outcome=ok；末尾 marker=中文结束。
  PASS  test_chinese_roundtrip_utf8_no_bom
     [console] console=False 静默 / console=True 镜像 / env 逃生门 均正确
  PASS  test_console_mirror_opt_in
     [dir] default=D:\mashiro dsh\app\_data\logs  env_override=D:\mashiro dsh\app\_data\test-tmp\logging-s6-19408\env-override\custom-logs
  PASS  test_default_log_dir_is_data_logs
     [name] run-20261119-233158.log
  PASS  test_log_path_name_and_dir
     [long-line] 构造单行长度 = 641 字符
     [long-line] 落盘单行长度 = 687 字符（>120，未截断）
     [long-line] 行尾 60 字符：…e", "idle01", "uziuzi04"], "hit": "body@(272,694)"} LONG-END
  PASS  test_long_line_not_truncated
     [once] $ -X utf8 -m host.main --once 你好 --no-tts --port 0 --pet-timeout 1 --db D:\mashiro dsh\app\_data\test-tmp\logging-s6-19408\once-launch\once.db
     [once] log = D:\mashiro dsh\app\_data\test-tmp\logging-s6-19408\once-launch\logs\run-20261119-233158.log
     [once] 1 个 run-*.log；中文用户输入原样：user='你好'
     [once] 原样行：2026-11-19 23:31:59,595 INFO    host.integrate [turn #1] 开始 source=text trace=845366fd user='你好'
  PASS  test_non_run_cmd_launch_writes_log
     [idempotent] 两次 setup_logging → 1 个文件 handler，DEBUG 生效
  PASS  test_setup_is_idempotent
logging tests: ALL PASS（7 项）
EXIT=0
```

## 4. 卡在哪 / 边界（如实记录）

1. **真 `run.cmd` 无法在用户实例运行期间端到端跑**：单实例守卫会命中用户 23:14:55 起的 app（禁止停/杀），
   故用「真 run.cmd 逐字提取的改动 tail 段 + 同 venv python」做 E2E（见 3.4），head 段（venv 自检/守卫/TTS）
   **逐字未改**（仅 `mkdir logs`→`mkdir _data\logs` 与 `if not defined PSARGS` 两处），等用户下次重启 `run.cmd`
   即真机生效；**请 Lead 在首次真机启动时扫一眼 `_data\logs\run-*.log` 是否出现**。
2. **`tests/m0_smoke.py` 在本沙箱跑不起来（环境债，非本次改动）**：在
   `asyncio.create_subprocess_exec` 的 `CreateFile` 处 `PermissionError: [WinError 5]`（named pipe 被沙箱拦），
   进程还没启动就失败，与日志改动无关（BRIEF §0+ 已记录同类「子进程管道 EPERM」环境债）。
   本任务的新测试因此**不用管道**，改用「父进程打开临时文件 → `stdout/stderr=` 传给子进程」的方式取证，可稳定复跑。
3. **argparse 参数错误发生在 logging 初始化之前**：`host/main.py` 先 `parse_args` 再 `setup_logging`（旧代码同样顺序），
   所以 `-m host.main --bogus` 这类**参数错误不生成 run-*.log**，只有 launcher 的 console stderr 捕获 + 启动器报错提示；
   正常启动/短跑不受影响（验收①③都覆盖到）。
4. **`--chat` 经 run.cmd 时控制台中文显示**：run.cmd 为让 stderr 捕获统一 UTF-8 设了 `PYTHONIOENCODING=utf-8`
   （旧 run.cmd 也设，只是当时全被重定向吞掉）；`--chat` 正确显示请按 HANDOVER 直接跑 venv python。
   产品形态（`run.cmd` 无参 = `--ui --spawn-pet`）不涉及该路径。
5. 旧 `app/logs/` 目录与旧错码日志**原样保留**（未删，避免误删真机历史证据）；文档层 `logs/run-*.log` 引用未改（非本任务范围）。

## 5. 下一步（建议）

1. **Lead 复核并统一 commit**（本任务不 commit）：改动 = `host/logging_setup.py`(新) + `host/main.py`(接线) +
   `run.cmd`(重写) + `tests/test_logging_s6.py`(新) + 本文件。文件指纹（@23:31）：
   `run.cmd sha1=380b5510da96` / `host/logging_setup.py sha1=c193e10fd186` / `tests/test_logging_s6.py sha1=67c0e18ddabe`。
2. **用户下次重启 `run.cmd`** 后抽查：`app/_data/logs/` 下有 `run-<ts>.log`（UTF-8、中文正常、无 119/120 折行）
   与 `console-<ts>.log`；若中文仍异常请把该文件发给 Lead（新管道理论上不可能再错码）。
3. 后续批次 C 可顺手接：设置页「关于」里加「打开日志目录/打开本次日志」入口（S6d 设置窗地基已在做）；
   崩溃恢复哨兵 `_data/host.lock` 可直接复用 `host/logging_setup.default_log_dir()` 约定。
4. 文档维护（Lead 或后续任务）：把 `docs/HANDOVER-LEAD.md` §A3、「progress-S6.md」等处 `logs/run-*.log`
   引用统一改成 `_data/logs/run-*.log`（本任务不写别人的 docs）。
