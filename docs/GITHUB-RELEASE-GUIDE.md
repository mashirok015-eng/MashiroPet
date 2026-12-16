# 把 MashiroPet 上传到 GitHub（新手版）

> 目标：把**代码**推到 GitHub 仓库，并把 **Release 资源包**（便携版 zip、模型包、语音包、指南、校验和）
> 挂到仓库的 Releases 页面，让其他人能下载。
> 本文两条路：**A 网页/GitHub Desktop 手动**（不需要命令，第一次推荐）、**B 令牌 + 脚本自动**。

> ⚠️ **2026-12-16 校正**：本文最初写于 v1.0.0 首次建仓时期；仓库已建、`v1.2.0` 已发布，
> 文中 `v1.0.0` 标签示例、`-CreateRepo` 建仓流程、以及路 B `_data/upload_release.ps1` 均已**过时/弃用**。
> 现状与发新版的正确顺序以 `docs/HANDOFF-NEXT-SESSION.md` §6 为准：
> 先 commit → 构建/stage → 更新 SHA256SUMS/RELEASE-NOTES → **先打 tag 再跑预检（`tools/release_preflight.py`）** → 推 main+tag → 网页上传。
> **路 B `_data/upload_release.ps1` 已弃用（历史脚本硬编码 `-Tag v1.0.0`、会强制 `git push` 且把 `dist\release` 整个目录包括 `_archive/` 当资产上传），请勿直接运行**；统一走路 A（网页上传）。
> 未来若包含 Irodori-TTS v5 模型/服务端，见文末 **§1.3「Irodori-TTS v5 模型与服务端分卷分发规范」**。

---

## 0. 先搞清楚：什么放仓库、什么放 Release

| 内容 | 放哪 | 原因 |
|---|---|---|
| 代码 / `docs/` / `tools/` / `schemas/` / `tests/` / `LICENSE` / `NOTICE.md` | **仓库**（git） | 体积小，需要版本管理 |
| `MashiroPet-1.2.0-win64-portable.zip`（便携版） | **Release 资产** | 约 182 MB，不适合进 git |
| `mashiro-models-1.1.0.modelpkg.zip`（74 套，约 86 MB） | **Release 资产** | 版权素材，不进仓库 |
| `mashiro-voice-1.0.0.voicepkg.zip`（314 MB，可选 GSV 语音包） | **Release 资产** | 版权 + 大文件 |
| `mashiro-irodori-v5-<ver>.7z.001` / `.002` / …（未来 v5 分卷） | **Release 资产** | 单体超 2 GB，需按 `<= 2 GB/卷` 分卷 |
| `INSTALL-GUIDE.md` / `RELEASE-NOTES.md` / `SHA256SUMS.txt` / 两个 manifest / LICENSE / NOTICE | **Release 资产** | 下载者需要的说明与校验 |
| `config.json` / `data/` / `_data/` / `.venv/` / `resources/models_patched/` / 权重 | **都不放** | 含密钥/本机数据/版权素材，`.gitignore` 已排除 |

> 本仓库的 `.gitignore` 已保证不会被误传；**永远不要** `git add -f config.json`。

### 0.1 发布前预检（每次发布必做）

在仓库根目录执行：

```powershell
.venv\Scripts\python.exe -X utf8 tools\release_preflight.py
```

它会检查：`SHA256SUMS.txt` 与实际文件 hash、tag `v1.0.0` 是否指向 HEAD、便携 zip 是否含角色版权资产/音频/密钥、
运行时 `.onnx` 是否白名单且不超体积、zip 根是否有 NOTICE/LICENSE/使用说明、资产包 manifest 的
`license.name = personal-fan-use-only`，并写出 `dist\release\release_receipt.json`。
**exit 0 才上传**；有失败项先修，不要带着 FAIL 发布。快速单查可用 `--portable-only` 或 `--docs`。

---

## 路 A：网页 + GitHub Desktop（第一次推荐，不用命令）

### A1. 建仓库

1. 登录 <https://github.com> → 右上角 `+` → **New repository**；
2. Repository name 填 `MashiroPet`；
3. 选 **Public**（私有也能用，但别人看不到）；
4. 不要勾 Add README / .gitignore / license（本地已有）；
5. 点 **Create repository**，复制页面上的仓库地址（形如 `https://github.com/你的用户名/MashiroPet`）。

### A2. 装 GitHub Desktop 并推代码

1. 下载安装 <https://desktop.github.com/>，用你的 GitHub 账号登录；
2. 菜单 **File → Add local repository…** → 选择 `D:\MashiroPet`；
3. 若提示 “not a Git repository” 说明选错了目录；选对后左侧出现变更列表；
4. 点 **Publish repository**（右上角）→ 取消勾选 “Keep this code private”（要公开就取消）→ Publish；
5. 等推送完成，网页刷新能看到代码。

> 本地已提交并打了标签 `v1.0.0`；GitHub Desktop → History 里能看到，
> 推送时标签也会一起推上去（也可以之后在网页 Releases 里新建标签）。
> 发布前先跑 `tools\release_preflight.py`：它会校验 tag 指向当前 HEAD、SHA256SUMS 与实际文件一致。

### A3. 创建 Release 并上传资产

1. 打开仓库网页 → 右侧 **Releases** → **Draft a new release**；
2. **Choose a tag**：输入 `v1.0.0` → 点 **Create new tag: v1.0.0 on publish**（目标分支选 `main`）；
3. Release title：`MashiroPet v1.0.0 · 单角色资源包（仓田真白）`；
4. Description：把 `dist\release\RELEASE-NOTES.md` 的内容整段粘贴进去；
5. **Attach binaries by dropping them here or selecting them**：
   把 `D:\MashiroPet\dist\release\` 里这些文件拖进去：
   - `MashiroPet-1.2.0-win64-portable.zip`（便携版，构建后生成）
   - `mashiro-models-1.1.0.modelpkg.zip` / `.modelpkg.zst`
   - `mashiro-voice-1.0.0.voicepkg.zip`（若本版沿用旧语音包，可在 Release Notes 说明从旧版下载）
   - 若本版附带 Irodori-TTS v5 模型/服务端：上传全部 `mashiro-irodori-v5-<ver>.7z.001/.002/...` 分卷（见 §1.3）
   - `INSTALL-GUIDE.md`、`RELEASE-NOTES.md`、`SHA256SUMS.txt`
   - 两个 `*.manifest.json`、`LICENSE`、`NOTICE.md`
6. 等上传完成（总共约 700 MB–1 GB，视网络；浏览器不要关页面，可分批拖）；
7. 点 **Publish release**。完成后的页面地址形如 `https://github.com/你的用户名/MashiroPet/releases/tag/v1.0.0`。

> 浏览器上传大文件偶尔失败：可分几次编辑 Release 补传（Release 页面 → Edit → 重新拖缺少的文件）。

---

## 路 B：令牌 + 脚本（历史遗留 / 已弃用，不推荐使用）

> ⚠️ **已弃用警告**：`_data\upload_release.ps1` 是 v1.0.0 建仓时期的一次性历史脚本，存在**硬编码 `-Tag v1.0.0`、自动执行 `git push`、把 `dist\release` 目录下所有文件（含残留旧目录/文件）全量上传**等已知问题，且本机不保存 GitHub Token。日常发版请一律使用 **路 A（网页手动上传）** + `tools\release_preflight.py`。下方仅作历史参考：

本仓库已备好脚本 `_data\upload_release.ps1`（会做：建仓 → 推 main+标签 → 建 draft Release →
用 curl 流式上传全部资产 → 正式发布）。**它会用到你的令牌，请按下面步骤申请并只在本机使用。**

### B1. 申请 Personal Access Token（细粒度）

1. GitHub → 右上角头像 → **Settings**；
2. 左侧最下 **Developer settings** → **Personal access tokens** → **Fine-grained tokens**；
3. **Generate new token**：
   - Token name：`mashiro-release-once`
   - Expiration：`7 days`（越短越安全）
   - Repository access：**All repositories**（第一次建仓需要）或 `Only select repositories`（已有仓库时选它）
   - Permissions：**Contents → Read and write**；若要脚本建仓，再加 **Administration → Read and write**
4. 生成后复制 `github_pat_...`（**只显示一次**）。

### B2. 执行（在 `D:\MashiroPet` 打开 PowerShell）

```powershell
# 先干跑，确认计划（不联网、不写东西）
powershell -NoProfile -ExecutionPolicy Bypass -File .\_data\upload_release.ps1 -Token dummy -Repo MashiroPet -CreateRepo -DryRun

# 真正执行：新建公开仓库 + 推代码 + 发 Release + 传资产
powershell -NoProfile -ExecutionPolicy Bypass -File .\_data\upload_release.ps1 `
  -Token "把令牌粘在这里" -Repo MashiroPet -CreateRepo -Visibility public
```

已有仓库则去掉 `-CreateRepo`，加 `-Owner 你的用户名`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\_data\upload_release.ps1 `
  -Token "令牌" -Owner 你的用户名 -Repo MashiroPet
```

脚本结束会打印 Release 地址。**执行完立刻去 GitHub → Settings → Developer settings 撤销该令牌。**

> 不想把令牌贴在对话里？就自己运行上面命令；或者走路 A 网页上传。
> 不要把令牌写进文件/仓库/截图；泄露就立即 revoke 并重建。

---

## 1. 以后发新版本（更新约定）

### 1.1 版本与资产命名

- **tag 递增**：`v1.0.0` → `v1.0.1`（修 bug）→ `v1.1.0`（加功能）；已发布的 tag 视为只读，不移动、不覆盖。
- **资产名固定 `<id>-<version>.<ext>`**：
  - `MashiroPet-<version>-win64-portable.zip`
  - `mashiro-models-<version>.modelpkg.zip` / `.modelpkg.zst`
  - `mashiro-voice-<version>.voicepkg.zip`
  - 对应 `mashiro-models-<version>.manifest.json` / `mashiro-voice-<version>.manifest.json`
  版本号必须与 tag、manifest、RELEASE-NOTES、SHA256SUMS 全部一致。
- **同版本不替换**：已发布版本的资产不原地替换（会破坏已分发的 SHA256SUMS，用户也无法判断拿到的是哪一版）；发现问题就升版本重发，旧资产留在旧 Release。
- **旧版保留**：不删除旧 Release；用户回滚步骤见 [`docs/ROLLBACK.md`](ROLLBACK.md)。

### 1.2 发布步骤

1. 改代码 → 本地提交并跑测试；
2. 重新构建资源包/便携版（`python tools\pack.py ...` / PyInstaller 构建脚本），更新 `SHA256SUMS.txt`、`RELEASE-NOTES.md`；
3. **更新九维现状**：在 `docs/九维评测-现状与改进计划.md` §11 追加本版条目（分数/变化/证据），并在 `docs/CHANGELOG.md` 补条目；
4. **解压一份到 `dist\eval\MashiroPet-<版本>`**（与 `MashiroPet-1.2.0-ui-preview5` 同级）并冒烟，确认包内 `models.active_costume` 不是已知崩溃的 `live_event_242_ur`；
5. 打新标签（如 `v1.0.1`，**tag 递增**）→ 推送；
6. 在 `dist\release` 跑 `python tools\release_preflight.py --tag v<版本>`，必须 exit 0 且 `release_receipt.json` 为 `"ok": true`；
7. GitHub Releases → Draft a new release → 选新标签 → 上传新资产（**注意只拖当期发布文件，不要把旧子目录误传**）→ Publish；
8. **旧版保留**、**同版本不替换**，用户可回退（见 `docs/ROLLBACK.md`）。

### 1.3 Irodori-TTS v5 模型与服务端分卷分发规范（已拍板）

Irodori-TTS v5 已作为 MashiroPet 默认 TTS 后端（`irodori-v5`，端口 `8088`）。由于其运行时依赖体量远超单文件限制，公开 Release 附带 Irodori v5 资源时必须遵守以下分卷规范：

1. **为什么必须分卷**：
   - `mashiro_v5_lora1500/model.safetensors`（约 **4.75 GB**）+ 编解码器 `Semantic-DACVAE-Japanese-32dim/weights.pth`（约 **410 MB**）+ 服务端代码与依赖合计超过 GitHub Release **单资产 2 GB 硬上限**，无法单文件直传。
2. **命名与分卷切分**：
   - 严禁把模型/权重/服务端放入 git；
   - 使用 **7-Zip 分卷压缩**（或等价标准分卷格式），**严格控制每卷 `<= 2 GB`**（建议 `-v1900m` 或 `-v1800m`，留出冗余余量）；
   - 推荐命名：`mashiro-irodori-v5-<ver>.7z.001`、`mashiro-irodori-v5-<ver>.7z.002`、……（不得跳号，必须从 `.001` 连续编号）。
3. **SHA256 校验与 Release 说明**：
   - 必须把**每一个分卷**（`.7z.001`、`.7z.002`…）的 SHA256 逐一登记进 `SHA256SUMS.txt`；
   - 运行 `tools\release_preflight.py` 会校验 `SHA256SUMS.txt` 与所有分卷连续性（无缺卷/错 hash）；
   - 在 `RELEASE-NOTES.md` 中必须写明下载与合并放置步骤：
     1. 下载全部分卷到同一目录，先按 `SHA256SUMS.txt` 逐卷校验 SHA256；
     2. 用 7-Zip 打开 **`.7z.001`** 解压合并（其余分卷自动串联）；
     3. 解压到独立服务目录（例如 `D:\Irodori-TTS-5`），确认 `model.safetensors`、分词器与 codec 路径就绪（参见 `docs/TTS-BACKENDS.md`）；
     4. 启动服务端监听 `127.0.0.1:8088`，确认 `GET /health` 返回 `status=ok` 且 `runtime.loaded=true` 后再启动 MashiroPet。
4. **授权与免责**：
   - 随包须注明模型与参考音素材为 **`personal-fan-use-only`**（仅供个人同人使用，**请勿再分发、请勿商用**）。

## 2. 常见错误

| 现象 | 原因/处理 |
|---|---|
| `remote: Permission denied` / 403 | 令牌权限不够（Contents R/W）、过期，或不是该仓库的协作者 |
| `tag already exists` | 同标签已有 Release：换新版本号，或编辑已有 Release |
| 上传 422/失败 | 资产名重复（先删旧资产或换版本号）；网络中断（重试/分批） |
| 网页看不到 Release | Release 是 draft 状态：点 Edit → Publish |
| 文件超过 2 GB | GitHub 单资产上限 2 GB；本包最大约 1 GB，正常 |
| 克隆别人看不到大文件 | 大文件在 Release，不在仓库；老师/用户要下载 Release 资产 |

## 3. 版权提醒

模型/贴图/动作/音色权重/参考音频版权归原权利方，公开分发有风险；建议：
- 仓库公开（GPL 代码），**素材包是否公开上传由你决定**；
- 若只给朋友用，选 **私有仓库**（Release 也私有）；
- 发布页写清楚“素材仅供个人同人使用、请勿二次分发”。
