# 打包 / 模型包 / 语音包设计（V1 已实现，V2 预研）

> 状态：**V1 已实现并通过自测**（`tools/pack.py` + `schemas/` + `tests/test_pack_*.py`）。
> V2（PyInstaller 便携版）只交付**预检/计划/spec 草稿**，实际构建等待用户拍板。
> 变更说明见 [`progress-packaging.md`](progress-packaging.md)；安装/配置见 [`SETUP.md`](SETUP.md)。

---

## 1. 目标与非目标

### 1.1 目标

1. **素材可搬运**：把「模型 / 音色」从一台机器搬到另一台机器，不靠手抄目录结构。
2. **可校验**：任何包在 build / 传输 / install 后都能回答「有没有缺文件、有没有被改坏」。
3. **不碰版权红线**：工具只处理用户自备素材；仓库本身不新增任何模型/音频/权重。
4. **不动运行时契约**：模型包安装后的落点必须被现有 `shared/paths.py` 直接识别
   （目录形式 `<models_dir>/<character>/<costume>/` 或归档 `<models_dir>/<character>.zst`）。
5. **可复现**：同输入 + 同 `SOURCE_DATE_EPOCH` → 同包字节（便于 diff / 二次分发）。

### 1.2 非目标（V1 明确不做）

- 不做在线仓库/更新服务器（发布与推送需用户拍板）；
- 不打包 GPT-SoVITS 程序本体（它独立安装，本项目只连 `127.0.0.1:9880`）；
- 不做模型格式转换（只接受 Cubism 2.1 `model.json` 与 Cubism 3/5 `*.model3.json`）；
- 不自动下载素材；
- 不做 V2 便携版的实际构建（依赖装不全 + 需改 4 处代码，见 §7）。

### 1.3 约束（来自任务）

| 约束 | 落实方式 |
|---|---|
| 不得修改 `D:\mashiro dsh` | 本批只读该目录取 Python 3.12 运行时建副本 venv，未改其文件 |
| `config.json` / `data/` / `_data/` 不提交 | `.gitignore` 已覆盖；工具只写 `dist/`（新加忽略）与上述运行数据 |
| 用副本自己的 `.venv` | `D:\MashiroPet\.venv`（3.12.14）；测试命令全部走它 |
| 发布/推送等用户拍板 | 工具只产本地文件；无任何网络/推送行为 |

---

## 2. 产品形态与分发边界

### 2.1 三种形态

| 形态 | 状态 | 分发内容 | 素材 |
|---|---|---|---|
| **源码运行**（`setup.cmd` + `run.cmd`） | ✅ 现状 | 仓库代码 + `requirements.txt` | 用户自备 |
| **模型包 / 语音包**（本批 V1） | ✅ 已实现 | `.modelpkg.zip/.zst`、`.voicepkg.zip` | 包内含用户自备素材，**不提交仓库** |
| **便携版**（PyInstaller） | 🟡 V2 预研 | 代码 + 依赖 + 启动器 | 外置目录，随包不含模型/权重 |

### 2.2 文件该进哪个目录

```
仓库（git）            用户本机（不提交）              安装后可被运行时读取
─────────────────     ──────────────────────────      ────────────────────────────
tools/pack.py          dist/*.modelpkg.zip/.zst  ──►  resources/models_patched/<character>/…
tools/packaging/       dist/*.voicepkg.zip       ──►  resources/audio_reference/<voice_id>/…
schemas/*.json         dist/*.manifest.json            resources/tts/models/<voice_id>/…
tests/test_pack_*.py                                  resources/tts/voices.json（合并）
```

`.gitignore` 已忽略 `resources/models_patched/`、`resources/audio_reference/`、
`resources/tts/models/`、`resources/tts/voices.json`、`config.json`、`data/`、`_data/`；
本批新增忽略 `dist/`（默认输出目录）。

---

## 3. 模型包（V1）

### 3.1 源目录约定

包构建的输入是运行时已经认的目录（README §素材准备 / SETUP §4）：

```
<models_dir>/<character>/<costume>/        # character 默认 mashiro；costume 如 casual_winter-2023
├─ model.json                              # Cubism 2.1：motions 是 dict、expressions 是 list
├─ <任意 .moc / 纹理 / motions/*.mtn / expressions/*.exp.json>
└─ （或）<name>.model3.json                # Cubism 3/5：FileReferences.Moc/Textures/Motions/Expressions
```

- `--src` 指向 `<models_dir>/<character>/`，`--character` 默认取目录名；
- 服装 = 直接子目录里「有 `model.json` 或 `*.model3.json`」的目录（与运行时 `list_costumes` 同口径）；
- junction / symlink **一律拒绝**（README 的 `resources/models/mashiro` junction 债必须在打包时炸，
  而不是把悬空链接打进包）。

### 3.2 两种容器

#### A. `.modelpkg.zip`（可检查、可归档）

```
mashiro-models-1.0.0.modelpkg.zip
├─ package.json                      # 清单（schema: mashiropet.model-package/v1）
└─ payload/<costume>/...             # 载荷；路径以服装目录为根
```

- 条目排序 + 固定 1980-01-01 时间戳 → 确定性；
- 已压缩格式（png/mp3/ckpt/pth/moc…）用 STORED，避免无谓 CPU；
- 安装：解包到 `<models_dir>/<character>/<costume>/`（目录形式）。

#### B. `.modelpkg.zst`（运行时格式，推荐分发）

与 `shared/paths.py::load_virtual_bytes` / `pet/render/zst_model_archive.py` 完全同构：

```
mashiro-models-1.0.0.modelpkg.zst（tar.zst）
├─ .bandori_zst_index.json          # 第 1 成员：{"files":["casual/model.json", …]}
├─ manifest.json                    # 第 2 成员：与 zip 的 package.json 同一份清单
└─ <costume>/...                    # 载荷，路径相对归档根
```

- 安装 = 复制为 `<models_dir>/<character>.zst`，**零解包**，运行时直接
  `models/mashiro.zst::casual/model.json` 读取；
- 索引成员是运行时 `list_archive_files` 的约定，必须存在且只列载荷（不含 manifest/索引自身）；
- `zstandard` 在 `requirements.txt` 已列（`zstandard>=0.22`）。
- ⚠️ **换装菜单只枚举目录**（`pet/modelinfo.py::list_costumes` 扫 `<models_dir>/<character>/` 下的子目录）：
  `.zst` 适合"固定一套服装 + 省空间/省文件数"，**要 59 套换装必须装 ZIP（目录形式）**。
  发布包建议两种都带，用户按需选（见 `USER-GUIDE.md` §3.3）。

### 3.3 安装落点与运行时发现顺序

```
<models_dir>/<character>/<costume>/model.json     ← 目录形式（优先）
<models_dir>/<character>.zst::<costume>/model.json ← 归档形式（目录不存在时才用）
```

因此：

- 同时存在目录与 `.zst` 时**目录优先**，安装 `.zst` 会检测到目录并拒绝（`--force` 也只会警告）；
- 安装记录写在 `<models_dir>/.mashiropet/<character>.json`（运行时忽略该隐藏目录）；
- 安装后工具会用 `shared.paths.model_candidates()` 实测每个服装的候选路径，作为"运行时能找到"的证据；
- 换装菜单可见性见 §3.2 末尾：**要换装就装目录形式**。

### 3.4 校验分层（verify 从浅到深）

| 层 | 内容 | 失败后果 |
|---|---|---|
| L1 schema | 清单符合 `schemas/model-package.schema.json` | 拒绝 |
| L2 语义 | 文件/costume 索引自洽、聚合 sha、`total_*`、大小上限、ID/版本 | 拒绝 |
| L3 容器 | 成员集合与清单**完全一致**（不多不少）+ 每个成员 size/sha256 | 拒绝（篡改/缺文件） |
| L4 深检 | 读 `model.json`/`*.model3.json`，核对 moc/纹理/动作/表情引用都在包内 | 拒绝（装上也是黑屏/无动作） |

L4 的口径（与运行时一致）：

- Cubism 2.1：`model`（moc）、`textures[]`、`motions{group:[{file}]}`、`expressions[].file`
  必须在包内；`physics` / `pose` 缺失只警告（能跑）；
- Cubism 3/5：`FileReferences.Moc/Textures/Motions{...File}/Expressions[].File` 同上；
- 无 motions / 无 expressions 只警告（README 说可显示但无动作/表情）。

### 3.5 版本、覆盖与回滚

- `id`（`^[a-z0-9][a-z0-9._-]{0,63}$`）+ `version`（semver）决定输出文件名
  `<id>-<version>.modelpkg.{zip,zst}`；
- `install`：
  - 目标已存在且无 `--force` → 拒绝并提示；
  - `--force`：ZIP 形式先解到同盘 staging → 自检 → 旧目录改名 `.mashiro.old-<ts>` → 换名 →
    （默认）删除旧目录；`--keep-old` 保留。全过程同卷 rename，避免半装状态；
  - `.zst`：先写临时文件并校验 sha256 → 替换目标；`--keep-old` 把旧包留为 `.bak-<ts>`；
- `--dry-run` 只打印计划，不建目录、不写文件；
- 安装记录含 `package` 文件名、`package_sha256`、`installed_at`、完整清单 → 可复查来源。

### 3.6 版权

模型包内含角色模型/贴图/动作/表情（Bushiroad / Craft Egg / BanG Dream! Project 权利方素材），
**只能个人同人使用**。清单默认写：

```json
"license": {"name": "personal-fan-use-only", "note": "版权素材…再分发前请自行确认授权。"}
```

工具不把包推送到任何地方，也不上传。

---

## 4. manifest 规范（V1）

### 4.1 通用约定

- 清单是 UTF-8 JSON；容器内位置：ZIP = 根 `package.json` / `voice.json`；
  ZST = 第 2 成员 `manifest.json`（内容与 ZIP 的清单相同）；
- 顶层 `schema` 是**清单格式版本**（不是 JSON Schema 的 `$schema`）：
  - `mashiropet.model-package/v1`
  - `mashiropet.voice-package/v1`
- 路径一律 **posix 斜杠**、相对包内根、禁止 `..`/绝对路径/盘符/Windows 设备名/控制字符；
- 未知字段**拒绝**（`additionalProperties: false`）→ 防止"写错字段名却静默忽略"；
- `created_at`：`YYYY-MM-DDTHH:MM:SSZ`；`--source-date-epoch` 可复现。

### 4.2 模型包字段（`schemas/model-package.schema.json`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | const | `mashiropet.model-package/v1` |
| `id` / `version` | string | 包标识 / semver |
| `character` | string | 运行时子目录名（`<models_dir>/<character>/` 或 `<character>.zst`） |
| `format` | enum | `cubism2` / `cubism3` / `mixed` |
| `costumes[]` | array | `{name, entry, moc_format?, files, bytes, sha256, motion_count?, expression_count?}` |
| `files[]` | array | `{path, size, sha256}`；`path` 相对载荷根（`<costume>/…`） |
| `total_files` / `total_bytes` | int | 与 `files` 一致 |
| `license` | object? | `{name, url?, note?}` |
| `display_name` / `notes` / `min_app_version` | 可选 | 展示/备注/建议最低版本（advisory） |

### 4.3 语音包字段（`schemas/voice-package.schema.json`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | const | `mashiropet.voice-package/v1` |
| `id` / `version` / `created_at` / `generator` | | 同上 |
| `voice` | object | `id/label/character/api_base/timeout_s?/ref_audio/ref_audio_candidates?/gpt_weights?/sovits_weights?/prompt_text/prompt_lang/text_lang/params?` |
| `files[]` | array | `{path, size, sha256}`；`path` 只能 `audio/…` 或 `weights/…` |
| `license` / `notes` | 可选 | 同上 |

`gpt_weights` / `sovits_weights` 为 `null` 或缺省 = 包内不带权重（默认）。

### 4.4 哈希口径

1. **单文件** `sha256`：文件字节的 sha256（小写 hex）。
2. **服装聚合** `costumes[].sha256`（依次）：
   ```
   lines = sorted(f"{rel}\0{size}\0{file_sha256}")   # rel = 服装内相对路径（posix）
   aggregate = sha256(("\\n".join(lines) + "\\n").encode("utf-8"))
   ```
   用途：快速比较两套服装是否同内容，不用逐文件比。
3. **整包**：清单不存整包 sha（自指）；`install` 记录与 `verify.stats.package_sha256` 另行计算。

### 4.5 schema 校验器实现

`tools/packaging/schema.py` 是**零依赖**的 JSON Schema 2020-12 子集实现（不引入 `jsonschema`，
避免给运行时增加依赖）。支持：`$ref`（本地 `#/$defs/…`）、`type`（含类型数组）、`const`、`enum`、
`required`、`properties`、`additionalProperties`（bool/schema）、`min/maxProperties`、
`items`、`min/maxItems`、`uniqueItems`、`pattern`、`min/maxLength`、`minimum/maximum`、
`exclusiveMinimum/Maximum`、`allOf`/`anyOf`/`oneOf`/`not`。
**不支持**（用到时再加，不静默假装）：`if/then/else`、`patternProperties`、`propertyNames`、
`dependentRequired`、`contains`、`prefixItems`、`unevaluated*`、`format` 断言。

### 4.6 版本演进

- 破坏性变更 → 新 schema id（`…/v2`）+ 工具同时接受 v1/v2（迁移期）；
- 新增**可选**字段 → 仍在 v1 内，但本工具 `additionalProperties:false` 会先拒绝未知字段，
  所以新增字段必须同时改 schema 与 `__version__`（清单生成器版本），避免旧工具"假装通过"。

---

## 5. 语音包（V1）

### 5.1 来源

从现有 `resources/tts/voices.json` 的**一个音色**构建（`--voice-id`，缺省用 `default_voice`）。
运行时读法见 `host/voice/gsv.py::load_voice_profile`：相对路径按项目根解析。

### 5.2 容器与载荷

```
mashiro-voice-1.0.0.voicepkg.zip
├─ voice.json
└─ payload/
   ├─ audio/<voice_id>/<参考音频>        # ref_audio + ref_audio_candidates
   └─ weights/<voice_id>/<*.ckpt|*.pth>  # 仅 --include-weights 时
```

- 权重默认**不打包**（动辄 300 MB+ 且版权敏感）；清单里 `gpt_weights/sovits_weights = null`；
- `--include-weights` 时两者都必须存在，否则构建失败；
- 参考音频扩展名限 `wav/mp3/flac/ogg/m4a/aac`，构建后深检文件头（RIFF/WAVE、ID3/frame、fLaC、OggS）。

### 5.3 安装：落盘 + 合并 `voices.json`

| 载荷 | 落点（项目根相对） |
|---|---|
| `audio/…` | `resources/audio_reference/<voice_id>/…` |
| `weights/…` | `resources/tts/models/<voice_id>/…`（`.gitignore` 已排除） |
| 清单条目 | 合并进 `resources/tts/voices.json` 的 `voices.<id>` |

合并规则（安全优先）：

1. 目标 `voices.json` 不存在 → 新建（`default_voice` 默认设为该音色）；
2. 已有 `<id>` 且**内容不同** → 拒绝，必须显式 `--force`（避免静默改掉用户调好的
   `prompt_text` / `params`）；`--force` 前会备份到 `_data/backups/voices-<ts>-<pid>-<n>.json`；
3. 其它音色、顶层未知键（如 `_说明`）保留不动；
4. 写进 `voices.json` 的是**相对项目根**的 posix 路径（`resources/audio_reference/…`），
   与运行时 `shared/paths.resolve` 一致，换机器不用改绝对路径；
5. `--set-default` 或原本没有 `default_voice` 时才改默认音色；
6. 安装后自动 `voice audit`：条目路径文件真实存在 + 权重是否齐全（警告）。

### 5.4 校验

L1 schema → L2 语义（引用都在 `files` 内、`ref_audio` 必须存在、权重 null 与 files 一致）→
L3 哈希（额外/缺失/篡改都拒绝）→ L4 扩展名 + 音频文件头（不想让"包能装但合成炸"）。

---

## 6. 工具设计

### 6.1 CLI（`tools/pack.py`）

```powershell
# 模型包
python tools\pack.py model build   --src resources\models_patched\mashiro --format both
python tools\pack.py model verify  dist\mashiro-models-1.0.0.modelpkg.zip
python tools\pack.py model install dist\mashiro-models-1.0.0.modelpkg.zst --dest resources\models_patched

# 语音包
python tools\pack.py voice build   --voice-id mashiro [--include-weights]
python tools\pack.py voice verify  dist\mashiro-voice-1.0.0.voicepkg.zip
python tools\pack.py voice install dist\mashiro-voice-1.0.0.voicepkg.zip [--force] [--set-default]
python tools\pack.py voice audit   --voice-id mashiro

# V2 便携版（只预检/计划/spec，不构建）
python tools\pack.py portable check
python tools\pack.py portable plan
python tools\pack.py portable spec --out packaging\MashiroPet.spec
```

返回码：`0` 成功；`1` verify 失败（有 errors）；`2` 参数/包错误（含文件不存在）；
`130` Ctrl+C。`--json` 输出机器可读结果（build/verify/install/audit/portable check）。

### 6.2 代码结构

```
tools/pack.py                      # 统一入口（插入仓库根到 sys.path）
tools/packaging/
├─ __init__.py                     # 版本 / GENERATOR / schema id
├─ jsonio.py                       # 异常、sha256、JSON 原子写、路径安全、源目录扫描
├─ schema.py                       # 零依赖 JSON Schema 子集校验器
├─ archive.py                      # 确定性 ZIP + 运行时 tar.zst 读写/校验/解包
├─ models.py                       # 模型包 build / verify / install / verify_tree
├─ voices.py                       # 语音包 build / verify / install / audit
├─ report.py                       # VerifyReport（errors / warnings / stats）
├─ portable.py                     # V2 预检 / 计划 / spec 草稿
└─ cli.py                          # argparse
schemas/*.schema.json              # 清单契约（与实现同测）
```

### 6.3 安全/健壮性清单

- 成员名统一过 `safe_member_name`：拒绝绝对路径、盘符、`..`、反斜杠、控制字符、
  Windows 设备名（CON/NUL/COM1…）、尾点/尾空格、超长路径；
- 大小写不敏感重名检测（Windows 上 `A.png`/`a.png` 会互相覆盖）；
- 读包时按清单 size/sha256 **边读边校验**，不符立即失败；拒绝 ZIP 加密成员/目录条码；
- 解包只写到调用方给的 staging 根（从受信根拼路径，不拿包内路径当根）；
- 写入 tmp + `os.replace`；目录安装同卷改名；失败清理 staging；
- `.zst` 读写需要 `zstandard`，缺失时报明确安装提示（不静默降级）。

### 6.4 发布包（release kit）布局

面向 GitHub Release 的成品目录（本批已在 `dist/release/` 生成，待用户拍板后上传）：

```
MashiroPet-1.0.0-win64-portable.zip      # 便携版（免装 Python；三 exe + 资源骨架 + 启动器 + 指南）
mashiro-models-1.0.0.modelpkg.zip        # 目录形式模型包（推荐：59 套换装）
mashiro-models-1.0.0.modelpkg.zst        # 省空间归档（换装菜单为空，固定服装用）
mashiro-voice-1.0.0.voicepkg.zip         # 语音包（权重 + 参考音频 + 参数）
*.manifest.json                          # 两份清单（人工核对/二次打包）
INSTALL-GUIDE.md（= docs/USER-GUIDE.md）  # 源码版步骤
PORTABLE-GUIDE.md                        # 便携版步骤（免命令）
RELEASE-NOTES.md                         # 版本/内容/校验说明
SHA256SUMS.txt                           # 下载校验（Get-FileHash -Algorithm SHA256）
LICENSE / NOTICE.md                      # GPL 合规与第三方声明
```

规则：release 只放**应用 + 用户素材包 + 指南**，不放 `config.json`/`data/`/`_data/`/`.venv/`、
不含任何 API key；便携版 zip 内也不含模型/语音/ASR（由向导从对应资源包导入）。
模型/语音/权重版权归原权利方，是否公开上传由用户决定。

---

## 7. 便携版（PyInstaller onedir，**已实现**，2026-11-28）

> 用户拍板：「做 B（exe）」→ 代码侧冻结支持已实现并完成真机启动验证，交付
> `MashiroPet-<version>-win64-portable.zip`（见 `docs/PORTABLE-GUIDE.md`）。
> 设计目标：GitHub 用户**不用装 Python、不用命令行**，解压 → 双击 `1-setup.cmd` → `2-start.cmd`。

### 7.1 形态（三个 exe）

- **onedir**（不是 onefile）：启动快、便于外置资源与调试；
- `MashiroPet.exe` —— host：托盘 + 聊天窗 + 总线（负责拉起 pet）；
- `MashiroPetPet.exe` —— pet：Live2D 渲染子进程（host 自动拉起，用户不点）；
- `MashiroPetSetup.exe` —— **首次配置向导**（Tkinter，无需命令行）：
  填 API key + 测连接 / 导入模型包 / 导入语音包 / 导入 SenseVoice 目录 / 环境检查 / 打开指南；
- 全部 `--noconsole`（双击无黑框）；日志落 `_data/logs/run-*.log`；
- 外置目录约定（COLLECT 同级）：`resources/`、`config.json`、`_data/`。

### 7.2 代码侧冻结支持（已实现）

| 项 | 实现 |
|---|---|
| `app_root` | `shared/paths.py`：`sys.frozen` → exe 目录；`MASHIRO_APP_ROOT` 覆盖；`bundle_root()` → `_MEIPASS`（只读随包数据） |
| spawn pet | `host/integrate.py::pet_command()`：冻结时同目录 `MashiroPetPet.exe`；源码仍 `python pet/main.py` |
| 单实例 | `shared/single_instance.py`：`CreateMutexW`（按 exe 目录哈希命名）；默认仅冻结启用，`MASHIRO_SINGLE_INSTANCE=0/1` 可覆盖；双开弹窗退出 |
| 外部资源 | 配置/数据/模型/语音全走 `app_root`；spec 只打包代码+依赖+Lua 数据，`packaging/stage_portable.ps1` 组装外置骨架 |
| 其他根路径 | `shared/config.py`、`host/logging_setup.py`、`host/memory/db.py`、`host/brain/*`、`host/senses/*`、`pet/render/pet_compat.py` 等统一改用 `shared.paths.app_root()`（源码行为不变） |
| Lua 数据 | `pet/render/custom_hit_area_state.lua` 冻结时从 `_MEIPASS/pet/render` 读取（兼容 exe 同级覆盖） |

### 7.3 构建步骤

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller

# 1) 生成 spec（三 exe；Lua 数据 + 显式 hiddenimports）
.venv\Scripts\python.exe tools\pack.py portable spec --out packaging\MashiroPet.spec --force

# 2) 冻结（onedir）
.venv\Scripts\pyinstaller.exe --noconfirm --clean --distpath dist\portable packaging\MashiroPet.spec

# 3) 组装外置资源骨架 + 启动器 + 指南，并打 zip 到 dist\release\
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\stage_portable.ps1 -Version 1.0.0
```

产物：`dist\portable\MashiroPet\`（exe + `_internal`）、
`dist\portable\MashiroPet-portable\`（可运行目录）、
`dist\release\MashiroPet-1.0.0-win64-portable.zip`。

### 7.4 验收（真机）

- [x] 双击 `MashiroPet.exe`：无 console、托盘/聊天窗创建、pet 子进程被拉起、日志落盘；
- [x] 冻结 host 从 exe 同级读 `config.json`/`resources/`/`_data`（不是 `_internal`）；
- [x] pet 能加载 59 套模型中的 casual 并上报 `pet.ready`（修 Lua 数据路径后）；
- [x] `MashiroPetSetup.exe` 能启动（Tkinter 打包完整）；
- [ ] 双开被 named mutex 挡住（真机手工验收项；单元测试已覆盖互斥量语义）；
- [ ] 首次无 key 时向导自动弹出（host 侧 `_maybe_start_first_run_setup`）+ 用户填完后重启生效。

### 7.5 风险 / 注意

- 体积：onedir 约 435 MB（未压缩，含 PySide6/ASR 回退依赖），zip 约 200–300 MB；模型/语音另发；
- 杀软误报（PyInstaller 未签名 exe 常见）；如需消除要买代码签名证书；
- GPL-3.0：便携包内已带 `LICENSE` / `NOTICE.md`，发布时同时提供源码（本仓库）；
- 模型/音色素材版权归原权利方，**不内置**在便携包，用户从 Release 另行下载后导入；
- GPT-SoVITS 无法内置（独立大程序），便携版只提供下载/配置指南与 `3-start-tts.cmd`。

---

## 8. 测试与验收

新增测试（均为「可直接 `python tests\xxx.py`」+ pytest 可收集的普通函数）：

| 文件 | 覆盖 |
|---|---|
| `tests/test_pack_schema.py` | schema 文件、合法/非法清单、校验器子集能力 |
| `tests/test_pack_model.py` | build（zip/zst/两者、cubism2/3）、确定性、junction 拒绝、篡改/缺文件/额外成员/路径穿越、深检引用缺失、install + 运行时发现、dry-run、force/keep-old、结构自检 |
| `tests/test_pack_voice.py` | build（含/不含权重）、篡改、语义引用、install 合并/幂等/冲突/备份/set-default/dry-run、audit、确定性 |
| `tests/test_pack_cli.py` | CLI 全命令、返回码、`--json`、portable check/plan/spec |

验收口径：

1. `model build --format both` 后 `verify` 两个容器都 OK；
2. 装 ZIP 后 `shared.paths.model_candidates()` 能找到 `<costume>/model.json`，`parse_model_manifest` 动作数正确；
3. 装 ZST 后运行时读到 `mashiro.zst::<costume>/model.json` 且能解出字节；
4. 任何篡改/缺文件/多余文件 → verify 非 0；
5. 语音包安装后 `resources/tts/voices.json` 可被 `host.voice.gsv.load_voice_profile` 解析（路径相对项目根）；
6. 复现同一 `--source-date-epoch` 得到同字节包。

---

## 9. 待用户拍板

1. **是否发布/推送**：本批已产出真实发布包（`dist/release/`，约 407 MB），但**未上传、未建 release**；
   素材版权敏感，是否公开上传由用户决定。
2. ~~**V2 是否继续**~~：**已拍板不做**（2026-11-28）。源码启动器（`setup.cmd` + `run.cmd`）即交付形态；
   便携版预研代码保留但不再推进。
3. **模型包默认格式**：`zip`（目录形式，换装菜单完整）已定为发布推荐；`.zst` 作为省空间选项。
4. **语音包是否随权重**：已按"随包（314 MB）"产出单角色语音包；是否单独再提供"仅音色描述包"待定。
5. **清单 `min_app_version` 语义**：目前 advisory（工具只校验格式），是否要在应用启动时强制检查？
6. **多角色分发**：本会话已明确**只做仓田真白单角色包**；多角色扩展留待以后。

---

## 10. 文件清单

新增：

```
docs/design-packaging.md
docs/progress-packaging.md
tools/pack.py
tools/packaging/{__init__,jsonio,schema,archive,models,voices,report,portable,cli}.py
schemas/model-package.schema.json
schemas/voice-package.schema.json
tests/pack_fixtures.py
tests/test_pack_schema.py
tests/test_pack_model.py
tests/test_pack_voice.py
tests/test_pack_cli.py
```

修改：

```
.gitignore        + dist/
README.md         打包工具入口 / 文档链接
docs/SETUP.md     §15 打包与分发
```
