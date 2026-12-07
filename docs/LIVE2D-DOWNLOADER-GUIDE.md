# Bestdori Live2D 下载器使用指南（MashiroPet 74 套服装）

> 适用：从 Bestdori 下载仓田真白（角色 ID 026）的 Live2D 模型，补进
> `D:\MashiroPet\resources\models_patched\mashiro\`。
>
> 本指南是本地操作文档；模型/音频/贴图版权归原权利方，**不要上传 GitHub**，
> 不要放进公开 Release（除非你明确决定并承担版权风险）。

---

## 0. 先看结论（当前状态）

- 下载器：`D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\bestdori-live2d-downloader.exe`
- 它的默认输出目录：**下载器目录下的 `live2d_download\`**
  （从别的目录启动时，输出会跑到那个“当前目录”下，所以**一定要先 cd 到下载器目录**）
- 你截图标题里的 `D:\bestdori-live2d-download` **当前不存在**；实际路径以上面为准。
- Bestdori 上仓田真白有 **75 个 `026_` 资源**：
  - 74 个服装（下载器 UI 显示的 74 items）
  - 1 个 `026_general` 是**共享基础资源**，不是独立服装
- 当前项目已补齐到 **74 套**：
  - 原先 71 套
  - 新增 `event_266_story_01`、`live_event_340_ur`、`live_event_345_sr`
  - 之前 340/345 在 2026-12-01 下载时是 `context deadline exceeded`，只下到 21 个文件；
    现在已按 buildData 补齐（340：52 文件 / 345：50 文件）。
- `resources/outfit.json` 已补 3 个中文显示名（见 §5，含翻译标注）。

---

## 1. 下载器是什么

**Bestdori Live2D 下载器**（作者 Akirami，MIT）是一个 Go 写的终端 TUI：

- 输入角色名（如「仓田真白」）→ 列出该角色的 Live2D 服装
- 空格选择 / `A` 全选 / `Enter` 确认 / `Esc` 返回 / `Ctrl+C` 退出
- 也支持直接输入模型名（如 `026_live_event_340_ur`）下载单个
- 自动从 `https://bestdori.com/assets/` 拉取 `buildData.asset`，再下载
  `model.moc`、`physics.json`、`textures/*.png`、`motions/*.mtn`、`expressions/*.exp.json`
- 自动生成 `model.json`

下载器目录里通常有：

```text
bestdori-live2d-downloader_v1.4.0_Windows_x86_64\
  bestdori-live2d-downloader.exe
  README.md
  live2d_download\          # 默认输出：<角色名>/<服装名>/
  live2d_chara_cache\       # 角色/资源缓存（chara_26.json、assets_info.json 等）
  logs\                     # YYYY-MM-DD.log，下载失败/超时看这里
```

---

## 2. 操作步骤（推荐：批量补齐 74 套）

### 2.1 打开正确的目录

```powershell
cd "D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64"
.\bestdori-live2d-downloader.exe
```

> 不要从 `D:\` 或其它目录直接双击/运行，否则 `live2d_download` 会生成在别的目录。
> 如果它已经在错误目录生成了输出，进入那个目录找 `live2d_download`，或把输出移回下载器目录。

### 2.2 搜索角色

1. 在输入框输入：`仓田真白`（也可输 `Mashiro`）；
2. `Enter` 确认；
3. 选择「仓田 真白」，进入服装列表；
4. 列表应显示 **74 items**（不是 71）。

### 2.3 选择并下载

- 方向键 `↑/↓` 移动；
- `空格` 选择/取消单个；
- `A` 全选/取消全选；
- `Enter` 确认开始下载；
- `Esc` 返回，`Ctrl+C` 退出；
- `/` 可过滤名称（找 `340`、`345`、`266` 时很方便）。

**首次/大批量下载**：74 套可能较慢，建议分批（例如先 20 套）以降低超时概率。
每套下载完成会生成：

```text
live2d_download\mashiro\<slug>\
  model.json
  data\
    model.moc
    physics.json
    textures\texture_00.png
    textures\texture_01.png
    motions\*.mtn
    expressions\*.exp.json
```

### 2.4 检查是否完整

正常一套大约 **33–52 个文件、0.7–4 MB**。如果只有 21 个文件、没有
`data\expressions` 或 `data\motions` 不全，就是下载中断，别急着复制。

```powershell
$p="D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\live2d_download\mashiro\live_event_340_ur"
(Get-ChildItem $p -Recurse -File).Count
Get-ChildItem "$p\data\expressions" -File | Measure-Object
```

下载器日志：

```text
D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\logs\YYYY-MM-DD.log
```

搜 `下载失败` / `获取构建数据失败` / `context deadline exceeded`。

---

## 3. 失败/超时怎么办

### 3.1 最常用：重试

1. 删除该套**未完成**的目录（只删这套，别删整个 `live2d_download`）；
2. 重新运行下载器，选同一套；
3. 换网络（代理/热点）或避开高峰再试。

### 3.2 单套直下（推荐给 340/345）

在下载器输入框直接输入完整模型名：

```text
026_live_event_340_ur
026_live_event_345_sr
```

`Enter` 后按提示选择下载。

### 3.3 仍然超时：按 buildData 手工补

下载器失败通常是 `buildData.asset` 或 `026_general` 表情超时；可以：

1. 下载：
   `https://bestdori.com/assets/jp/live2d/chara/026_live_event_340_ur_rip/buildData.asset`
2. 从 buildData 里读 `model/physics/textures/motions/expressions`；
3. 按文件名逐个下载到对应 `data/` 子目录；
4. 动作 `.mtn.bytes` 去掉 `.bytes`，表情从 `026_general_rip/` 取 `.exp.json`；
5. 用本仓库曾用过的临时修复脚本（可让维护者提供）生成 `model.json`。

> 不要手工拼错 `bundleName`：buildData 里 `live2d/chara/026_general` 的表情要加
> `_rip` 后缀，URL 才是 `.../026_general_rip/xxx.exp.json`。

---

## 4. 下载完放哪里

### 4.1 目标目录

项目模型根目录：

```text
D:\MashiroPet\resources\models_patched\mashiro\
  <slug>\
    model.json
    data\
```

下载器的 `<slug>` 已经**不带 `026_` 前缀**（例如 `live_event_340_ur`），
直接复制整个 `<slug>` 目录即可：

```powershell
$src = "D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\live2d_download\mashiro\live_event_340_ur"
$dst = "D:\MashiroPet\resources\models_patched\mashiro\live_event_340_ur"
robocopy $src $dst /E
```

**不要**：

- 不要复制 `live2d_download\mashiro\` 整个目录（会混入旧/半成品）；
- 不要把 `026_` 前缀带进 slug；
- 不要把 `general` 当成第 75 套服装；
- 不要覆盖还在运行的 pet 正在用的目录（先退出应用）。

### 4.2 同步 `outfit.json` 的中文名

当前项目：`D:\MashiroPet\resources\outfit.json` →
`characters.mashiro.costumes` 增加 slug → 显示名。

本次已补：

```json
"event_266_story_01": "266期 故事1",
"live_event_340_ur": "340期 挑战钓水球！",
"live_event_345_sr": "345期 让光辉绽放于天空"
```

> 340/345 的 Bestdori 接口只返回日文标题：
> - 340：`ヨーヨー釣りに挑戦！` → 「挑战钓水球！」（意译）
> - 345：`輝きを空に放って` → 「让光辉绽放于天空」（意译）
>
> 这两条的**中文名是意译**，不是官方中文；如有官方译名请在 `outfit.json` 直接改。
> `event_266_story_01` 按项目现有「266期 故事1」命名规则补。

### 4.3 校验

```powershell
cd D:\MashiroPet
.\.venv\Scripts\python.exe -X utf8 -c "from pet.modelinfo import load_manifest; m=load_manifest('mashiro','live_event_340_ur','resources/models_patched'); print(len(m.motion_names),len(m.expression_names))"

.\.venv\Scripts\python.exe -X utf8 -c "from host.ui.settings import costume_options; o=costume_options('mashiro','resources/models_patched'); print(len(o)); print([x for x in o if '340' in x[0] or '345' in x[0] or '266' in x[0]])"
```

预期：

- 74 套；
- `live_event_340_ur`：35 motions / 12 expressions；
- `live_event_345_sr`：33 motions / 12 expressions；
- `event_266_story_01`：33 motions / 11 expressions。

---

## 5. 当前 74 套与差集

- 下载器资源树有 75 个 `026_`：
  - `026_general`：共享基础（表情/转场），**不算服装**
  - 74 个实际服装
- 修复前项目 71 套，缺 3 套：
  - `event_266_story_01`（266期 故事1）
  - `live_event_340_ur`（340期 挑战钓水球！）
  - `live_event_345_sr`（345期 让光辉绽放于天空）
- 修复后：74 套，`outfit.json` 74 条显示名。

---

## 6. 发布/打包注意

- 模型/贴图/音频在 `.gitignore` 中，**不要 git add**；
- 如果要更新公开模型包（`mashiro-models-*.modelpkg.zip`）：
  1. 先确认 74 套完整；
  2. 用 `tools/pack.py` 重新生成 modelpkg + manifest；
  3. 更新 `SHA256SUMS.txt`、`RELEASE-NOTES.md`；
  4. 跑 `tools/release_preflight.py`，exit 0 才上传；
  5. 不要用同版本覆盖旧资产，发新版号。
- 公开分发模型/贴图有版权风险，由用户决定；本指南不构成授权。

---

## 7. 快捷记忆

| 问题 | 答案 |
|---|---|
| 下载器在哪 | `D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\bestdori-live2d-downloader.exe` |
| 输出在哪 | 下载器目录下 `live2d_download\mashiro\<slug>\` |
| 日志在哪 | 下载器目录下 `logs\YYYY-MM-DD.log` |
| 放项目哪 | `D:\MashiroPet\resources\models_patched\mashiro\<slug>\` |
| 中文名在哪 | `resources/outfit.json` 的 `characters.mashiro.costumes` |
| 74 还是 75 | 75 个 `026_` 资源；`general` 是基础，74 套服装 |
| 340/345 失败 | `context deadline exceeded`；重试/单套直下/按 buildData 补 |
