# MashiroPet 版本回滚

> 适用：v1.0.0 及以后。原则：**旧 Release 永久保留、已发布 tag 不移动、同版本资产不替换**；
> 回滚 = 重新下载旧版资产并校验，而不是覆盖当前发布。
> 资产包（模型包/语音包）的授权口径不变：`personal-fan-use-only`，**请勿再分发、请勿商用**。

## 0. 先判断回滚哪一层

| 现象 | 回滚范围 |
|---|---|
| 新版桌宠崩溃/功能退化，配置和素材没问题 | 只回滚程序（便携版目录或源码 checkout） |
| 程序正常，但某套模型/音色异常 | 只回滚对应的模型包/语音包 |
| 新版同时改了程序与资源格式 | 程序 + 资产包一起回滚到同一版本 |

## 1. 保留旧 Release（回滚的前提）

- **不要删除旧 Release**，也不要把已发布的 tag 移到新 commit；GitHub Releases 页面按 tag 保留历史资产。
- 发布新版本时，旧版 zip / modelpkg / voicepkg / manifest / `SHA256SUMS.txt` 全部留在旧 Release。
- 本地 `dist\release` 被 `.gitignore` 忽略，不作为唯一备份；旧 Release 才是用户的回滚源。

## 2. 源码版回滚

```powershell
git fetch --tags
git tag -l "v1.0.*"                 # 找到要回的版本，如 v1.0.0
git switch --detach v1.0.0          # 只读 checkout，不动 main
setup.cmd                            # 重建/复用 .venv（按旧版 requirements）
run.cmd --ui --spawn-pet
```

- 回到 `main` 继续开发：`git switch main`。
- 不要对已推送的 `main` 做 `git reset --hard` 强推；回滚用旧 tag checkout 或新提交 revert。
- 旧版依赖可能不同：优先用该 tag 自带的 `setup.cmd` / `requirements.txt` 重建 venv。

## 3. 便携版回滚：重新下载旧 tag 的 zip

1. 打开 GitHub → Releases → 选中旧 tag（如 `v1.0.0`）；
2. 下载该 Release 的 `MashiroPet-1.0.0-win64-portable.zip` 和 `SHA256SUMS.txt`；
3. **先校验 SHA256，再解压**：

```powershell
Get-FileHash -Algorithm SHA256 .\MashiroPet-1.0.0-win64-portable.zip
# 与旧 Release 的 SHA256SUMS.txt 中同名文件比对；不一致就重新下载
```

也可以用 `certutil -hashfile .\MashiroPet-1.0.0-win64-portable.zip SHA256`。
不要用来路不明的网盘/第三方镜像包；没有 SHA256 对照就不要运行。

## 4. 替换便携版目录（保留用户数据）

1. 退出桌宠、设置窗口、语音服务（托盘右键退出；确认任务管理器没有 `MashiroPet*.exe`）；
2. 把当前目录改名备份，例如 `MashiroPet-portable-backup-20261201`；
3. 把旧版 zip **解压到一个全新目录**（不要直接覆盖旧目录，避免残留新版 `_internal`）；
4. 从备份目录按需复制用户数据到新目录：
   - `config.json`（含你的 API key，注意不要外传）
   - `_data\`、`data\`（日志/记忆/缓存）
   - `resources\models_patched\`（已导入的模型）
   - `resources\audio_reference\`（参考音频）
   - `resources\tts\voices.json`（语音注册表，若存在）
   不要复制旧版/新版的 exe、`_internal\`、`.cmd`。
5. 双击 `1-启动与设置.cmd` → 点绿色「✅ 启动桌宠」；确认版本与 `_data\logs` 无报错；
6. 确认稳定后再删除备份目录（或至少保留到下一次正常使用）。

## 5. 资产包回滚

模型包和语音包都带版本号与 manifest，回滚时**成对使用同一版本**：

1. 从旧 Release 下载对应 `mashiro-models-<version>.modelpkg.zip`（或 `.zst`）/
   `mashiro-voice-<version>.voicepkg.zip`，以及对应 `*.manifest.json`；
2. 核对 manifest 的 `license.name` 必须为 `personal-fan-use-only`，并用旧 Release 的
   `SHA256SUMS.txt` 校验 SHA256；
3. 模型回滚：备份 `resources\models_patched\` 后，用 `MashiroPetSetup.exe` 的“导入模型包”重新导入旧包；
   或命令行 `python tools\pack.py model install <旧包> --dest resources\models_patched`；
4. 语音回滚：备份 `resources\tts\voices.json` 后，用设置向导“导入语音包”重新导入旧包，
   或 `python tools\pack.py voice install <旧包> --set-default`；
5. 不要混用新程序 + 旧资产格式；若新版已迁移目录结构，先清理对应已安装目录再导入（保留备份）。

## 6. 回滚后检查

- 便携版：确认根目录仍是 3 个 exe、4 个 cmd、`使用说明.md`；没有 `config.json`/key 被误打包；
- 源码版：`git describe --tags` 与 `git rev-parse HEAD` 对得上；`.venv` 依赖与旧 tag 匹配；
- 若重建了 `dist\release`，在发布目录运行：

```powershell
.venv\Scripts\python.exe -X utf8 tools\release_preflight.py
```

  必须 exit 0，`release_receipt.json` 的 `tag`/`commit`/`version` 与回滚目标一致；
- 确认 `config.json` 里的 API key 没有随备份/日志外泄；泄露就立即撤销并换新 key。

## 7. 禁止事项

- 不删除旧 Release、不移动已发布 tag、不原地替换同版本资产（会破坏 SHA256SUMS 与回滚链）；
- 不跳过 SHA256 校验；不使用无法核对来源的“整合包”；
- 不把模型包/语音包再次分发或商用（`personal-fan-use-only`）。

相关文档：[`GITHUB-RELEASE-GUIDE.md`](GITHUB-RELEASE-GUIDE.md)（发布/更新约定）；
当前版本说明见 GitHub Release 页面的 `RELEASE-NOTES.md`（本地在 `dist\release\`，该目录不进 git）。
