# 本轮 74 套 Live2D 修复说明（2026-12-07）

## 结论

仓田真白在 Bestdori 有 **75 个 `026_` 资源**：74 套服装 + 1 个 `026_general` 共享基础。
此前项目只有 71 套；本包补齐为 **74 套**。

## 缺的 3 套

| 下载器名 | 项目 slug | 中文名 |
|---|---|---|
| `026_event_266_story_01` | `event_266_story_01` | 266期 故事1 |
| `026_live_event_340_ur` | `live_event_340_ur` | 340期 挑战钓水球！ |
| `026_live_event_345_sr` | `live_event_345_sr` | 345期 让光辉绽放于天空 |

> 340/345 中文名是日文标题意译；Bestdori 接口只给日文。有官方译名直接改
> `resources/outfit.json`。

## 根因

- 下载器日志 `2026-12-01.log`：`026_live_event_340_ur` / `026_live_event_345_sr`
  在拉 `buildData.asset` 和 `026_general` 表情时 `context deadline exceeded`；
- 两套只落了 21 个文件（缺 expressions/部分 motions），不是完整模型；
- `event_266_story_01` 已在下载器缓存中，直接复制。

## 做了什么

1. 从下载器缓存复制 `event_266_story_01`；
2. 按 Bestdori `buildData.asset` 补齐 340/345 的
   `model.moc` / `physics.json` / textures / motions / expressions，生成 `model.json`；
3. 修正 340/345 生成时 `expression name` 多出的 `.exp` 后缀；
4. `resources/outfit.json` 补 3 条中文显示名；
5. 生成 **`mashiro-models-1.1.0`**：
   - `dist/mashiro-models-1.1.0.modelpkg.zip`（84.4 MB）
   - `dist/mashiro-models-1.1.0.modelpkg.zst`（30.4 MB）
   - `dist/mashiro-models-1.1.0.manifest.json`
   - 校验：`74 套服装 / 3593 文件 / 114.7 MiB`，`model verify` exit 0；
6. 重打本预览包：**`1.2.0-ui-preview6`**（74 套模型随私用/评测目录）。
7. 新增下载器指南：`docs/LIVE2D-DOWNLOADER-GUIDE.md`。

## 本包/项目运行方式

- 本包：`dist/eval/MashiroPet-1.2.0-ui-preview6`
- 模型目录：`resources/models_patched/mashiro/`（74 套）
- 服装中文名：`resources/outfit.json` 的 `characters.mashiro.costumes`（74 条）
- 下载器：`D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\bestdori-live2d-downloader.exe`
- 下载器输出：该目录下 `live2d_download\mashiro\<slug>\`
- 下载器日志：该目录下 `logs\YYYY-MM-DD.log`

## 校验命令

```powershell
cd D:\MashiroPet
.\.venv\Scripts\python.exe -X utf8 tools\pack.py model verify dist\mashiro-models-1.1.0.modelpkg.zip
.\.venv\Scripts\python.exe -X utf8 -c "from host.ui.settings import costume_options; print(len(costume_options('mashiro','resources/models_patched')))"
```

预期：`74`。

## 注意

- 模型/贴图/音频受版权保护，**不要上传 GitHub 公开 Release**；本包是本地评测/私用包。
- 旧 `mashiro-models-1.0.0`（71 套）保留作历史，不要原地覆盖；新版本号用 `1.1.0`。
- 预览包 `1.2.0-ui-preview5` 是旧 71 套；本包替换为 `preview6`。
