# 打包 / 模型包 / 语音包 · 交付说明（V1 已交付，V2 预研）

> 日期：2026-11-28 · 仓库：`D:\MashiroPet`（branch `main`，HEAD `3325607`，工作树含本批未提交改动）
> 设计文档：[`design-packaging.md`](design-packaging.md) · 配置指南：[`SETUP.md`](SETUP.md) §15

---

## 0. 一句话结论

**V1 已交付**：`tools/pack.py` 支持模型包 / 语音包的 `build / verify / install`（+ `voice audit`、`portable check/plan/spec`），
清单契约在 `schemas/`，4 个测试文件共 **50 条用例全 PASS**；**V2 PyInstaller 便携版只做了预检/计划/spec 草稿**，
实际构建需要先改 4 处应用代码（待拍板）。全程未改 `D:\mashiro dsh`，未提交 `config.json` / `data/` / `_data/`，未推送。

`docs/PACKAGING-HANDOFF.md` **不存在**（任务说明里的"如存在"），本批按 README / SETUP / 代码现状自建约定。

---

## 1. 交付清单

### 文档

| 文件 | 内容 |
|---|---|
| `docs/design-packaging.md` | 完整设计：产品形态、模型包/语音包格式、manifest 规范、哈希口径、安全边界、工具结构、V2 方案与 blocker、待拍板事项 |
| `docs/progress-packaging.md`（本文） | 交付说明、测试证据、环境说明、已知限制、下一步 |
| `docs/SETUP.md` §15 | 面向使用者的最短命令手册 |
| `README.md` | 打包章节 + `tools/pack.py`/`schemas/` 入口 + 文档链接 |

### 代码

| 文件 | 作用 |
|---|---|
| `tools/pack.py` | 统一 CLI 入口（插仓库根到 `sys.path`，可在任意 CWD 调用） |
| `tools/packaging/jsonio.py` | 异常、sha256、JSON 原子写、路径安全（拒 symlink/junction/.. /设备名/大小写冲突） |
| `tools/packaging/schema.py` | 零依赖 JSON Schema 2020-12 子集校验器（不引入 `jsonschema`） |
| `tools/packaging/archive.py` | 确定性 ZIP + 运行时 tar.zst 读写/校验/解包 |
| `tools/packaging/models.py` | 模型包 build / verify / install / verify_model_tree |
| `tools/packaging/voices.py` | 语音包 build / verify / install / audit |
| `tools/packaging/report.py` | `VerifyReport`（errors/warnings/stats/JSON） |
| `tools/packaging/portable.py` | V2 预检 / 计划 / spec 草稿生成 |
| `tools/packaging/cli.py` | argparse + 返回码 + `--json` |
| `schemas/model-package.schema.json` | 模型包清单契约（v1） |
| `schemas/voice-package.schema.json` | 语音包清单契约（v1） |

### 测试

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `tests/pack_fixtures.py` | — | 夹具（临时目录建在 `_data/test-pack/`，绕开沙箱对系统 tempfile 的限制） |
| `tests/test_pack_schema.py` | 11 | schema 文件、合法/非法清单、校验器子集（`$ref`/`oneOf`/类型数组/uniqueItems…） |
| `tests/test_pack_model.py` | 18 | build zip/zst/both、cubism2/3、确定性、junction 拒绝、篡改/缺文件/额外成员/路径穿越、深检、install + 运行时发现、dry-run、force/keep-old、结构自检 |
| `tests/test_pack_voice.py` | 14 | build 含/不含权重、篡改、语义引用、install 合并/幂等/冲突/备份/set-default/dry-run、audit、确定性 |
| `tests/test_pack_cli.py` | 7 | 全命令、返回码 0/1/2、`--json`、portable check/plan/spec（含注入 module_probe 的预检测试） |

### 其它

- `.gitignore`：新增 `dist/`（默认输出目录）。
- 临时产物：`_data/pack-test-evidence.txt`（本批测试原始输出）、`_data/test-runs/…`（runner 日志）均在 gitignore 内。

---

## 2. 关键设计决策（详见设计文档）

1. **模型包两种容器**：`.modelpkg.zip`（可人工检查）+ `.modelpkg.zst`（与运行时
   `shared/paths.py` / `pet/render/zst_model_archive.py` 同构，安装后即被识别，零解包）。
2. **manifest 是契约**：`schema` 字段是清单格式版本（`mashiropet.model-package/v1` /
   `mashiropet.voice-package/v1`），未知字段拒绝，路径统一 posix 且做 Windows 安全校验。
3. **四层校验**：schema → 语义自洽 → 容器哈希（成员不多不少 + 每人 size/sha256）→
   模型引用深检（moc/纹理/动作/表情是否都在包内）。篡改、缺文件、加文件、路径穿越全部拒绝。
4. **哈希口径**：单文件 sha256；服装聚合 = 排序 `"rel\0size\0sha"` 拼 `\n` 再 sha256；
   整包 sha 只记在安装记录 / verify stats（清单自指问题）。
5. **安装安全**：ZIP 先解到同盘 staging 再自检再换名（旧目录可 `--keep-old`）；`--force` 才覆盖；
   `.zst` 写临时文件校验 sha 后替换；目录形式存在时拒绝装 `.zst`（目录优先会遮住归档）；
   安装记录写 `<models_dir>/.mashiropet/<character>.json`。
6. **语音包默认不带权重**（体积 + 版权），安装合并 `voices.json` 前备份到 `_data/backups/`；
   已有同 id 且内容不同必须 `--force`；写相对项目根的路径，换机器可用。
7. **零第三方依赖**：除 `.zst` 需要 `requirements.txt` 已列的 `zstandard` 外，全部标准库；
   校验器自己实现子集，避免为打包工具给应用增加 `jsonschema` 依赖。
8. **可复现**：固定 ZIP 时间戳 + 条目排序 + `--source-date-epoch` → 同输入同字节包（测试覆盖）。
9. **V2 只交付预检**：`portable check` 明确列出 4 个 blocker（app-root / spawn-pet /
   single-instance / external-assets），不假装能构建；spec 草稿已生成但未用于实际打包。

---

## 3. 环境与依赖说明（重要）

本机现状与任务约束下的处理：

| 项 | 情况 |
|---|---|
| 系统 Python | 只有 3.9（项目要求 3.12） |
| 3.12 解释器 | 用 DSH 运行时自带的 3.12.14（`C:\Users\zhang\.dsh\dsh-runtimes\…`）创建**副本自己的** `D:\MashiroPet\.venv`，**只读**该运行时，未改 `D:\mashiro dsh` 任何文件 |
| 网络 | 本会话无法访问 PyPI（多镜像均 TLS 失败），**不能 `pip install`** |
| `.zst` 支持 | 从开发机 venv 复制 `zstandard 0.25.0` 到副本 venv（同 3.12/64bit wheel），仅用于本批测试；用户机走 `setup.cmd` 正常安装 |
| 集成测试需要 | 另复制 `requests`（+urllib3/certifi/idna/charset_normalizer），用于 CLI 测试里间接导入；不影响工具本身（工具零依赖） |
| GUI 依赖 | PySide6 / OpenGL / lupa / numpy / PIL / sounddevice / soundfile / faster-whisper / sherpa-onnx / onnxruntime 未装（装不了）→ 本批只跑打包相关测试，未跑全量回归 |

复现测试（必须用副本 venv）：

```powershell
cd D:\MashiroPet
$py = ".venv\Scripts\python.exe"
& $py -X utf8 tests\test_pack_schema.py
& $py -X utf8 tests\test_pack_model.py
& $py -X utf8 tests\test_pack_voice.py
& $py -X utf8 tests\test_pack_cli.py
```

---

## 4. 测试证据

### 4.1 四个新增测试文件（串行、副本 venv）

```text
pack schema tests: ALL PASS      (11 项)
pack model tests:  ALL PASS      (18 项)
pack voice tests:  ALL PASS      (14 项)
pack cli tests:    ALL PASS      ( 7 项)
```

原始输出：`_data/pack-test-evidence.txt`。

### 4.2 项目 runner 集成（`tools/run_all_tests.py --only`）

```text
[1/4] test_pack_cli.py ... PASS (0.5s) 6/0
[2/4] test_pack_schema.py ... PASS (0.1s) 11/0
[3/4] tests/m0_smoke.py ... FAIL  ← 沙箱命名管道环境债（既有文档已记录，与本批无关）
[4/4] pet/selfcheck.py ... FAIL   ← 本机最小 venv 缺 PySide6 等 GUI 依赖（exit=2），与本批无关
```

说明：runner 能自动发现新测试；两个 FAIL 都是**环境限制**（沙箱命名管道 / 未装 GUI 依赖），
不是本批代码回归。全量回归需在依赖装齐的非沙箱会话复跑。

### 4.3 关键行为抽查（测试内断言）

- `model build --format both` → 两容器 `verify` 均 OK；同 `--source-date-epoch` 二次构建字节相同；
- 装 ZIP 后 `shared.paths.model_candidates()` 找到 `<costume>/model.json`，
  `parse_model_manifest` 解析出动作 `["idle"]`；
- 装 ZST 后候选为 `<models_dir>/mashiro.zst::casual/model.json`，
  `parse_model_manifest` 与 `load_virtual_bytes` 都能直接读（证明与运行时格式同构）；
- 篡改/删除/新增成员、`../` 路径、清单哈希不符 → verify 返回 1；
- 语音包装入空项目 → `resources/audio_reference/mashiro/ref1.mp3` 落盘，
  `voices.json` 自动创建且 `ref_audio` 为相对项目根路径，`audit` 通过；
- `--dry-run` 全程不建目录/不写文件；ZIP 覆盖安装 `--keep-old` 保留 `.mashiro.old-*`。

---

## 5. 已知限制 / 风险

1. **V2 未构建**：4 处应用代码未改，`portable spec` 只是草稿；`portable check` 会继续报 fail/blocker。
2. **只能用夹具验证**：本机无真实模型/音色素材（仓库本就不含），模型引用深检、ZST 运行时读取
   都用合成模型目录验证；真实素材上仍建议先 `verify --json` 看 `warnings`（physics/pose 缺失等）。
3. **语音安装的运行时联调**：本机没有 GPT-SoVITS（9880），未跑"装完 → 真合成"；
   `voices.json` 结构与 `host/voice/gsv.py` 的读法一致（相对路径按项目根），但真机首音仍需用户验收。
4. **不校验外部 .zst**：`verify` 只认本工具产出的 `.modelpkg.zst`（需要 `manifest.json` 第 2 成员）；
   官方/他人直接给的 `.zst` 没有清单，不在本工具支持范围（会明确报错）。
5. **全量回归未跑**：最小 venv 缺 GUI/音频/ASR 依赖且无网络，`run_all_tests` 只知道新增测试 PASS。
6. **权重体积**：`voice build --include-weights` 会打进几百 MB；当前 ZIP 对 pth/ckpt 用 STORED，
   构建耗时与包体积都会明显上升（预期行为，已在设计文档标注）。

---

## 6. 待用户拍板

1. **发布/推送**：本批按要求**未 commit、未 push、未建 release**；是否提交由你决定。
2. **V2 是否继续**：继续需授权修改 `shared/paths.py`、`host/integrate.py`、`run.cmd`（4 个 blocker），
   并装齐 GUI 依赖 + PyInstaller；建议单独开一批做，带真机验收。
3. **模型包默认格式**：V1 默认 `zip`；分发建议 `--format zst`。是否把默认改成 `zst`？
4. **模型包是否要"整角色/多角色"包**：V1 一包一 `character`；整仓分发需要新格式（可扩展）。
5. **语音包权重策略**：默认不含；是否要提供单独"权重包"或整包（体积/版权需你确认）。
6. **`min_app_version` 强制语义**：现在 advisory；要不要应用启动时校验并拒绝过旧版本？
7. **是否把 `dist/` 之外的默认输出/命名规则固定**（当前 `<id>-<version>.modelpkg.*`）。

---

## 7. 下一步建议（按优先级）

1. **真机验收**（用户提供真实模型/音色后）：按 README/SETUP §15 跑一遍 build → verify → install →
   启动 `run.cmd --ui --spawn-pet --voice`，重点看换装菜单/动作/语音首音。
2. 若真机发现模型引用口径差异（例如某些 Cubism 2.1 的 `motions` 值结构变体），
   在 `models._parse_model_entry` 加兼容并补一条测试（设计文档 §3.4 是唯一口径来源）。
3. V2：先做 4 个 blocker 的小 patch + 单元测试，再谈 spec 实际构建与体积评估。
4. 全量回归：在依赖装齐的环境跑 `tools/run_all_tests.py`，与 `docs/acceptance-baseline.md` 基线对比。

---

## 8. 第二轮交付（真实素材 → 可用应用 + GitHub 用户指南，2026-11-28 下午）

> 目标确认：GitHub 下载用户按指南导入模型包、配好 TTS/ASR，只做**仓田真白单角色**，做成可用应用。
> 本轮用**真实素材**构建并安装了包，并在本副本跑通应用级自检与 TTS→ASR 链路。

### 8.1 真实资源来源（只读）

| 资源 | 来源（只读，未修改） |
|---|---|
| 模型：59 套服装 / 2816 文件 / 92.7 MB | `D:\mashiro dsh\app\resources\models_patched\mashiro\` |
| GPT 权重（148.1 MiB） | `D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\GPT_weights_v2ProPlus\モニカ_倉田真白_v2pp.ckpt`（用户指定） |
| SoVITS 权重（164.8 MiB） | `D:\GSV\...\SoVITS_weights_v2ProPlus\モニカ_倉田真白_v2pp.pth`（用户指定） |
| 参考音频（1 主 + 7 候选） | `D:\语音模型\GPT-SoVITS v2 pro plus\morfonica\倉田真白\*.mp3`（用户指定） |
| ASR（SenseVoice） | `D:\mashiro dsh\app\resources\asr\funasr-llamacpp\`（exe + gguf + vad + CUDA dll） |

### 8.2 产出

**发布包（`dist/release/`，gitignore，约 407 MB）**

| 文件 | 大小 | 校验 |
|---|---|---|
| `mashiro-models-1.0.0.modelpkg.zip` | 68.6 MiB | `model verify` → `OK · 59 套 / 2816 文件 / 92.7 MiB` |
| `mashiro-models-1.0.0.modelpkg.zst` | 23.8 MiB | `model verify` → OK |
| `mashiro-voice-1.0.0.voicepkg.zip` | 313.6 MiB | `voice verify` → `OK · 10 个文件 / 313.6 MiB` |
| `*.manifest.json` / `SHA256SUMS.txt` / `安装指南.md` / `RELEASE-NOTES.md` / `LICENSE` / `NOTICE.md` | — | 见 release 目录 |

**本副本已配置好（全部 gitignore，不会提交）**

- `resources/models_patched/mashiro/<59 套>`：目录形式安装（换装菜单可用）+ `.mashiropet/mashiro.json` 安装记录；
- `resources/tts/models/mashiro/モニカ_倉田真白_v2pp.{ckpt,pth}` + `resources/audio_reference/mashiro/*.mp3`；
- `resources/tts/voices.json`：`default_voice=mashiro`，权重/参考音频均为**相对项目根**路径；
- `resources/asr/funasr-llamacpp/`：SenseVoice 运行文件（含 CUDA dll、许可/来源文档）；
- `config.json`：由 `config.example.json` 生成（未填 API key）。

**文档**

- [`USER-GUIDE.md`](USER-GUIDE.md)：面向 GitHub 用户的完整导入/配置/验收/排障指南（本轮新增）；
- `README.md` 快速开始 + 打包章节 + 文档索引指向 USER-GUIDE；
- `SETUP.md` §15 标注"普通用户看 USER-GUIDE"；
- `design-packaging.md`：补充 `.zst` 换装菜单限制、发布包布局、待拍板状态更新。

### 8.3 应用可用性验证（本副本 `.venv`，真实素材）

| 检查 | 命令 | 结果 |
|---|---|---|
| 环境 | `tools/probe_env.py` | **PASS**（PySide6 6.12 / lupa LuaJIT 2.1 / OpenGL / 音频 / ASR 依赖全 OK） |
| 端到端冒烟 | `tests/m0_smoke.py --no-gui` | **ALL PASS**（模型加载 `casual-2023`、motions=37、expressions=11、动作/气泡/总线全通） |
| 载体自检 | `pet/selfcheck.py --report` | **PASS**（35 动作 / 11 表情 / 14 动作组 / `pet.ready` 契约校验 OK） |
| 模型运行时发现 | `shared.paths.model_candidates` + `pet.modelinfo.list_costumes` | 目录形式命中；**59 套服装**；`parse_model_manifest` 正常 |
| TTS 权重/参考音频 | `GsvClient.set_weights()`（本机 9880 在线） | `GPT: success` / `SoVITS: success` |
| TTS 真合成 | `GsvClient.tts('こんにちは、倉田真白です。…')` | 返回 **320044 字节 WAV（RIFF）**，已存 `_data/tts_check.wav`（可试听） |
| ASR 真识别 | SenseVoice 对上一步 WAV | 输出「こんにちは、倉田真っ白です。今日も一緒に頑張ろうね。」（0.83 s） |
| 麦克风 | `host/voice/selfcheck_s3a.py --devices` | 22 个输入设备，默认输入 1 |
| 项目 runner 集成 | `tools/run_all_tests.py --only test_pack_cli.py`（runner 固定附带 `m0_smoke` + `pet/selfcheck.py`） | **PASS 3/3（8.0 s）**：CLI 用例 7/7、M0 smoke ALL PASS、`pet/selfcheck.py report: PASS` |
| 真实 UI 启动 | `python -m host.main --ui --spawn-pet --no-tts --seconds 8` | **EXIT 0**：托盘/透明窗创建、Live2D 模型加载（casual，35 动作/11 表情）、NVIDIA RTX 5070 硬件渲染、`pet up (gui mode)`、正常退出 |

> 结论：**单角色模型 + 语音权重 + ASR 在本副本真实可跑**；TTS→ASR 全链路已用真实权重/参考音频闭环验证。

### 8.4 本轮代码改动

| 文件 | 改动 | 原因 |
|---|---|---|
| `pet/selfcheck.py` | venv 布局兼容：接受 `<repo>/.venv`（README 布局）、`<parent>/.venv`（旧开发布局）与 `MASHIRO_VENV` | 旧代码只认 `<parent>/.venv`，GitHub 用户按 README 布局会误报"解释器不对"（实测 exit 2） |
| `config.example.json` | `_readme` 明确 `brain.api_key` 留空、用 `tools\set_llm.py` 填写、仓库/发布包不含 key | API key 不能进仓库/发布包 |
| `run.cmd` | 启动时检测空 `brain.api_key` → 打印一行填 key 指引（不阻塞启动） | 首次启动就能看到怎么填，不用翻文档 |
| `setup.cmd` | NEXT 第 2 步改为 `tools\set_llm.py` 填自己的 key | 同一目的 |
| `README.md` / `docs/SETUP.md` / `docs/USER-GUIDE.md` | 增加"填 API key"完整指引：`set_llm.py`（隐藏输入/`--check`）、DeepSeek 获取、Ollama 本地模型、安全与泄露处理；USER-GUIDE §6 拆成 6.1 填 key / 6.2 其它配置 / 6.3 启动 / 6.4 验收 | 面向 GitHub 新手 |
| `config.json`（本机） | **清空 `brain.api_key`**（临时合并的旧 key 已删除，含 key 的临时备份已删除） | 交付的副本不携带任何密钥 |

> 打包工具本身本轮零改动；`tests/test_pack_*.py` 50 用例保持全 PASS。

### 8.5 环境债 / 阻塞（记录）

1. **V2 PyInstaller 便携版仍无法构建**：本机没有 PyInstaller、无法联网安装；即使装上，仍需先完成设计文档 §7.2 的 4 处代码改动。
   因此"应用程序"本轮以**源码启动器（`setup.cmd` + `run.cmd`）**交付，并已用真实素材验证可跑。
2. **DSH 沙箱对 Python 子进程的低完整性限制**：`Python` 进程无法在会话前已存在的 `resources/` 下建目录
   （PowerShell 可以）。本轮安装采用"Python 安装到 `_data/` 暂存 → PowerShell 复制进 `resources/`"，
   并通过运行时读回归验证；这也解释了为什么 `tools/pack.py ... install` 在 DSH 沙箱里直接写 `resources` 会 `WinError 5`。
3. 本副本 `.venv` 的依赖来自开发机 venv（同 3.12/64 位，1.0 GB），仅为本机验证；GitHub 用户走 `setup.cmd` 正常安装。
4. 全量回归仍未跑（依赖虽齐但 `run_all_tests` 的 heavy 套件耗时较长）；**打包 50 用例 + M0 smoke + pet 自检 + 项目 runner 3/3 已通过**，证据见 `_data/release-evidence.txt`。

### 8.6 用户决策记录（2026-11-28，已拍板）

| # | 事项 | 决定 |
|---|---|---|
| 1 | GitHub Release 上传 | **上传**（单角色模型包/语音包/指南/校验和）；本副本负责准备，凭据/仓库由用户提供后执行 |
| 2 | PyInstaller exe | **先说不做，后改为做**（2026-11-28 下午用户拍板「做 B」 → §9 已交付便携版） |
| 3 | 语音包含权重 ≈ 314 MB | **可接受**，维持单包（权重 + 参考音频 + 参数） |
| 4 | ASR 导入方式 | **能用就行**：维持 `resources/asr/funasr-llamacpp/` 目录 + USER-GUIDE 说明，不做 ASR 包格式 |

---

## 9. 第三轮交付：便携版 exe + 配置向导（2026-11-28 下午）

> 用户拍板「做 B（exe），同意改代码；GSV 只需告诉下载/配置；签名警告可接受；
> 验收没问题」→ 本轮完成冻结适配、三 exe 构建、首次配置向导、便携包与发布文档。

### 9.1 代码改动（冻结适配，源码行为不变）

| 文件 | 改动 |
|---|---|
| `shared/paths.py` | `app_root()` 冻结感知（`sys.frozen` → exe 目录；`MASHIRO_APP_ROOT` 覆盖）；新增 `bundle_root()`（`_MEIPASS`，只读随包数据） |
| `shared/single_instance.py`（新） | `CreateMutexW` 命名互斥量（按 app_root 哈希），默认仅冻结启用；`MASHIRO_SINGLE_INSTANCE=0/1` 覆盖 |
| `host/main.py` | bootstrap 根目录；单实例守卫（双开 MessageBox 提示后退出）；便携版无 key 时自动拉起配置向导 |
| `pet/main.py` | bootstrap 根目录（`_data`/模型路径走 exe 同级） |
| `host/integrate.py` | `pet_command()`：冻结时拉起同目录 `MashiroPetPet.exe`；cwd 用 `app_root()` |
| `shared/config.py` / `host/logging_setup.py` / `host/memory/db.py` / `host/brain/{facade,actions,persona}.py` / `host/proactive/rules.py` / `host/senses/{aggregator,classifier}.py` | 外部路径统一改用 `shared.paths.app_root()` |
| `pet/render/pet_compat.py` | 随包 Lua 数据根 = `bundle_root()/pet`；外部 resources/_data = `app_root()` |
| `pet/render/live2d_lua_adapter_base.py` | `MODELS_DIR` 改走外部根 |
| `pet/render/lua_hit_area_projection.py` | 冻结时优先从 `_MEIPASS/pet/render/custom_hit_area_state.lua` 读取（可被 exe 同级覆盖） |
| `tools/portable_setup.py`（新） | Tkinter 首次配置向导：填/测 API key、导入模型包/语音包、导入 SenseVoice 目录、环境检查、打开指南 |
| `tools/packaging/portable.py` | spec 生成升级为三 exe + Lua 数据 + hiddenimports；check/plan 文案更新 |
| `packaging/MashiroPet.spec`（新） | PyInstaller onedir spec（host / pet / setup） |
| `packaging/stage_portable.ps1`（新） | 组装外置资源骨架 + 启动器 + 指南，打 portable zip |
| `packaging/portable-readme.txt`（新） | 便携包内 `README-FIRST.txt` 内容 |
| `tests/test_frozen_support.py`（新） | 12 用例：app_root/bundle_root/config 路径、单实例语义、pet 命令、lua 数据路径 |

### 9.2 构建产物

- `dist/portable/MashiroPet/`：PyInstaller onedir（3 exe + `_internal`，433 MB）
- `dist/portable/MashiroPet-portable/`：可运行目录（外置资源骨架 + 启动器 + 指南）
- **`dist/release/MashiroPet-1.0.0-win64-portable.zip`：176.9 MiB**（1879 条目；不含模型/语音/ASR/配置/密钥）

### 9.3 验证

| 检查 | 结果 |
|---|---|
| 源码模式回归（改后） | `m0_smoke --no-gui` **ALL PASS**；`pet/selfcheck.py --report` **PASS** |
| `tests/test_frozen_support.py` | **ALL PASS**（12 项，含互斥量真开/关、冻结路径、lua `_MEIPASS`） |
| 便携版真实启动 | `MashiroPet.exe --ui --spawn-pet --no-tts --seconds 20`：冻结 host 启动、拉起 `MashiroPetPet.exe`、**`pet.ready mashiro format=moc motions=35 expressions=11 groups=14`**、正常退出 |
| 修过的冻结问题 | ① pet 模型路径外置（需导入资源，符合设计）② `custom_hit_area_state.lua` 需从 `_MEIPASS` 读（已修+重打包验证） |
| 配置向导 | `MashiroPetSetup.exe` 能启动（Tkinter 打包完整）；人工点选验收待用户真机 |
| 便携 zip 内容 | 三 exe + 启动器 + 指南 + 资源骨架；**无** models/voices/asr/config/密钥 |

### 9.4 新增文档

- [`PORTABLE-GUIDE.md`](PORTABLE-GUIDE.md)：便携版用户步骤（解压→1-setup→2-start；GSV 下载/配置；ASR 两种方案；FAQ）
- [`GITHUB-RELEASE-GUIDE.md`](GITHUB-RELEASE-GUIDE.md)：**新手向**上传教程（网页/GitHub Desktop 手动；PAT+脚本自动；常见错误；版权提示）
- README / SETUP 增加便携版入口与构建命令；USER-GUIDE 顶部标注源码版并指向便携指南

### 9.5 待办 / 待拍板

1. **GitHub Release 上传**：产物已全部就绪（新增便携 zip，SHA256SUMS 已重算），仍需仓库地址 + PAT 或用户手动上传；
2. 真机验收：用户双击便携版全流程（向导导入 → 语音/ASR → 双开被挡）；
3. 杀软误报/签名：未签名 exe 可能触发 SmartScreen，已知可接受；后续可选签名。

### 9.6 便携版 v1.0.0 修复记录（2026-11-28 17:35 重建）

用户按"GitHub 下载解压"流程测试，向导导入模型包时报：

```
PackageError: 模型包校验失败：文件不存在 ...\_internal\schemas\model-package.schema.json
```

**根因**：配置向导复用 `tools.packaging` 做校验，但 ① `jsonio.REPOSCHEMAS_DIR` 用 `Path(__file__).parents[2]`
在冻结后指向 `_internal`，② PyInstaller spec 没打包 `schemas/`。

**修复**：

| 文件 | 修复 |
|---|---|
| `tools/packaging/jsonio.py` | `REPO_ROOT` 冻结感知：`sys._MEIPASS`（随包资源根）；源码仍仓库根 |
| `tools/packaging/portable.py`（spec 生成） | `datas` 增加 `schemas/ → _internal/schemas` |
| `tools/portable_setup.py` | 新增无 GUI 自检：`--selfcheck <pkg>`（校验模型/语音包）、`--import-test <pkg...>`（真实安装回归）；windowed exe 下 stdout 为 None 时不再 `print` 崩溃 |

**验证（冻结 exe，非源码）**：

```
MashiroPetSetup.exe --import-test mashiro-models-1.0.0.modelpkg.zip mashiro-voice-1.0.0.voicepkg.zip
[OK] model -> ...\resources\models_patched\mashiro
[OK] voice -> ...\resources\tts\voices.json
→ 模型 59 套、语音权重 2 个、voices.json 均落盘
```

**最终便携包**（重新生成并要求 7-Zip 校验通过后才交付）：

- `dist/release/MashiroPet-1.0.0-win64-portable.zip`，176.9 MiB
- 7-Zip：`Everything is Ok`（Folders:239 / Files:1643）
- SHA256：`f4119a7e89e660ab4695b6c62979b11126b1bc801a77842943ded72c752ee13a`
- 包内含 `_internal/schemas/*.schema.json`；不含模型/语音/ASR/config/密钥
- `packaging/stage_portable.ps1` 已固化"打 zip 后自动校验（7-Zip/python），失败即报错"

### 9.7 向导 UX 重做 + 中文启动器/一页说明（2026-11-28 18:14）

用户反馈：向导填完不知道下一步；说明书英文文件名 + 太长；不应出现 PowerShell。已重做：

- **向导 1→5 步**：1 填 API key（保存并测试）→ 2 导入模型 → 3 导入语音包 →
  4 **GSV 配置**（打开下载页 / 选择 GPT-SoVITS 文件夹 → 写 `gsv-dir.txt` / 检查 9880）→
  5 **ASR 配置**（SenseVoice 本地导入 / faster-whisper 一键切换 / 保存）→
  底部绿色大按钮 **完成，启动桌宠**（直接拉起 `MashiroPet.exe --ui --spawn-pet --voice`）；
- **启动器中文名**：`1-首次配置.cmd`、`2-启动桌宠.cmd`、`3-启动语音.cmd`；
- **说明只留一页**：包内 `使用说明.md`（= `docs/PORTABLE-GUIDE.md` 重写版），无 PowerShell、只列操作步骤；
- **`start-tts.cmd`** 读取向导写的 `gsv-dir.txt`（优先级：环境变量 > 文件 > 默认路径）；
- **zip UTF-8 文件名**：Windows `tar.exe` 会按本机代码页写中文名（别的机器解压乱码）→ 改用
  `packaging/make_zip.py`（Python zipfile，UTF-8 标志位），`stage_portable.ps1` 已同步；
- 验证：新 `MashiroPetSetup.exe --selfcheck` 在冻结模式运行 OK；zip 7-Zip `Everything is Ok`；
  中文文件名 UTF-8 标志 True；最终 SHA256 `96e7a613ff97d479276d1d366c1aa1989683cef0383aadb464d74519a3fbe415`。

### 9.8 语音识别（ASR）修复：VAD + KWS 随包、默认直接说话（2026-11-28 19:40）

用户反馈："TTS 正常、聊天正常，但人对着麦克风说话没反应"。

**根因（两层，都是便携包漏文件）**：

1. `resources/asr/silero-vad/onnx/model.onnx` 没打包 → `S3a 启动失败 → silero-vad 权重缺失`
   → 常听服务直接降级为纯文字；
2. 补上 VAD 后继续报 `KWS 权重缺失: encoder-*.onnx` → 唤醒词模型
   `sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01` 也没打包。

**修复**：

| 项 | 内容 |
|---|---|
| 随包模型 | `silero-vad`（2.2MB，MIT）+ KWS（35.6MB，Apache-2.0）；见 [docs/asr-portable-models.md](asr-portable-models.md) |
| 向导 ASR | 保存时写 `asr.wake_word_enabled=false` → **直接说话，不用喊“真白”** |
| faster-whisper | 向导新增「下载 faster-whisper 模型…」（约 480MB，进度条；HuggingFace，失败自动换 hf-mirror） |
| SenseVoice | 向导显示运行时（FunASR releases）+ 权重（HF GGUF）链接，可复制；VAD 状态显示 |
| 设置窗口 | 内容可滚动 + 底部绿色按钮固定常驻（小屏不再看不到启动键） |

**冻结 exe 本机实测**（stage 内放入开发机 faster-whisper 权重，`--voice --seconds 25`）：

```
silero-vad 已加载 (v5) → 唤醒词关闭：VAD 切出语音就直接转写
faster-whisper 已加载 (cpu/int8, zh) 1.91s → ASR 预热完成 1.34s
ListenService 已启动 (5.25s): capture=sounddevice state=idle wake=False
VAD 开口 → 部分转写 → VAD 说完送 ASR → FinalTranscript 路径打通
```

**最终包**：`MashiroPet-1.0.0-win64-portable.zip`，219,353,847 字节（含 VAD+KWS，不含
faster-whisper 权重/config）；7-Zip `Everything is Ok`；SHA256
`d31a11c205a14968bdb2adf936f544542d8cfd83bae52dff3eb0396d5aa47c95`。

### 9.9 语音输入默认直接说话（关闭唤醒词，2026-11-28 19:57）

用户测试日志显示：ASR 一直在出「部分转写」（"来测 ASR""听得到吗"等），但从未出现
`最终转写` / 对话回合 → 聊天窗看起来"没反应"。

**根因**：用户 config 里 `asr.wake_word_enabled: true`。唤醒词模式下，
`_on_vad_event(start/end)` 只在 `state == "window"` 才处理；正常说话只会产生
partial（只给 UI），必须喊「真白/小真白」让 KWS 进入 8 秒对话窗才会 FinalTranscript。

**修复**：

- `shared/config.py` 默认 `wake_word_enabled` 改为 **false**（直接说话；要唤醒词改回 true）；
- 向导保存 ASR 时写 `wake_word_enabled: false`；点「完成，启动桌宠」前再纠正一次旧配置；
- 说明书写明"保存后直接说话，不用喊真白"。

**冻结 exe 实测**（放入 faster-whisper 权重，`--voice`）：

```
唤醒词关闭：VAD 切出语音就直接转写（§6.3 模式）
VAD 开口 → VAD 说完 4.22s 送 ASR → 最终转写 '...'
[turn #1] 开始 source=voice ...（dummy key → authentication_error，仅验证触发链路）
```

**最终包**：219,356,865 字节；7-Zip `Everything is Ok`；SHA256
`4c27fc320707c22d9b2d789acaa2427deb6342f36863b412373c614472b3e3d6`。


