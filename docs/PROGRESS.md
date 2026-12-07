# 开发进展与后续方向（PROGRESS）

> **固定约定（每轮必写）**：每完成一轮改动，在本文件顶部追加一条，至少包含：
> 日期 / 版本或预览号 / commit / 做了什么 / 验证结果 / 未做与下一步 / 来源出处。
> 发版级变更同时写 `docs/CHANGELOG.md`；九维评分变化写 `docs/九维评测-现状与改进计划.md §11`；
> UI 规格变化写 `docs/design-ui-console.md`。**没有来源出处的结论不要写进来。**

---

## 2026-12-07 · UI P0/P0+（预览 `1.2.0-ui-preview2`，未发布）

**commit**：`3efb680`（P0 基础）→ `a4528a7`（sakura 配色）→ `7b0c26a`（服装下拉 + 控制台）

### 本轮完成

1. **设计 token / 全局 QSS**
   - 新增 `host/ui/tokens.py`、`host/ui/theme.py`；全仓 UI 裸 hex 收敛到 token（托盘图标同步迁移）。
   - 由 `tools/theme_forge.py --preset sakura` 从品牌色生成浅/深两套 palette。
2. **聊天窗 P0**
   - `host/ui/chat.py` 重做：980×700、248px 语境栏、空态、`sending/streaming` 发送禁用、“正在输入…”。
   - 保留 `assistant_final` 终稿替换、检查更新/新聊天/记忆库/设置入口。
3. **设置窗**
   - `host/ui/settings.py`：980×700 卡片化；保存经 `UiBridge.on_settings_saved` **事务写 config.json**（失败回滚）。
   - `models.active_costume` 改为**服装下拉**（扫描当前 71 套，中文标签，未知值保留）。
4. **记忆库**
   - `host/ui/memory.py`：1100×720 双栏卡片、关系 4 条细进度条、空/载/错三态；修复指标条 QStyle 生命周期崩溃。
5. **气泡**
   - `pet/bubble.py` + `pet/bubble_contrast.py`：自适应深/浅皮肤、文字阴影、最多 6 行、置顶跟随、120ms 淡入；`pet/bridge.py` 日志只留 len+sha256。
6. **控制台**
   - 新增 `host/ui/console.py`；聊天窗左栏「控制台」。
   - 动作页列当前模型 **单个 `.mtn`**，表情页列 `expression_names`；选中发 `pet.preview`；
     host `Integration.preview/stop_preview` 在 asyncio 线程 **10 秒后固定恢复 `idle01` + `smile01`**；
     连续选择取消上一计时，关闭控制台立即恢复；UI 不显示运行日志。
7. **清理**
   - 旧 eval `MashiroPet-1.1.0`、旧预览 `MashiroPet-1.2.0-ui-preview`、旧预览 zip 已删；
     保留已发布的 `MashiroPet-1.1.0-win64-portable.zip`；一个空目录被 VS Code 占用未删（内容已清空）。

### 验证

- 全量回归 **61/61 PASS**：`_data/ui-final-regression.md`（2026-12-07）。
- UI 定向：token 52、chat 43、settings persist 34、settings costume 27、memory 56、
  console 50、bubble 19/8、UI acceptance 72、UI s6 86，全部 PASS。
- 最终预览包：`dist/eval/MashiroPet-1.2.0-ui-preview2`（`VERSION=1.2.0-ui-preview2`，71 套模型）。
- 冒烟：`pet.ready` + 聊天窗启动完成（`_data/logs` 本轮记录）。

### 未做 / 下一步（P1）

- 聊天消息仍是 `QTextEdit` 文本流，不是卡片/头像/时间戳/hover 复制。
- 左栏模型/语音/记忆状态是静态文字，未实时化。
- dark 主题 token 已备，页面仍显式浅色；窗口几何/滚动位置未持久化。
- 设置保存后不做运行时 apply（提示重启）；Toast / Ctrl+K / 诊断面板未做。
- 控制台不自动跟随换装刷新（需重开）；预览状态是乐观提示。
- 建议下一版：**v1.2.0 UI P1**（消息卡片 + 实时状态 + dark 跟随 + 诊断/Toast），
  或先发 `1.2.0-ui` 预览收集反馈。

### 来源出处（可复核）

- 参考包：`D:\saki\dist\MashiroPet-UI-Console-Kit-2026-12-07-v2.zip`
  - 解包：`_data/ui-kit-v2-20261207/MashiroPet-UI-Console-Kit/`
  - 拆解/路线：`saki-ui-console-deconstruction.md` §6（P0/P1/P2）、`HANDOFF.md` §3
  - 桌宠适配：`desktop-overlay-adaptation.md` §3/§5
  - 换色器：`starter/theme_forge.py`；候选色板 `assets/07-palettes.png`
- 设计规格：`docs/design-ui-console.md`（§2 token/页面结构、§4 分工、§6 实施状态）
- 验收口径：`docs/acceptance-ui.md` §4（设置落盘）
- 截图：
  - `_data/ui-shots/2026-12-07-theme-forge/`（配色改前/改后 + `README.md`）
  - `_data/ui-shots/2026-12-07-final/`（聊天入口/服装下拉/控制台 + `README.md`）
- 测试日志：`_data/ui-final-regression.md`；定向日志 `_data/final-ui-*.log`
- 代码：`host/ui/{tokens,theme,chat,settings,memory,console}.py`、`host/integrate.py`、
  `pet/{bubble,bubble_contrast,bridge}.py`

---

## 2026-12-02 · v1.1.0（已发布）

- 显式检查更新 + 旧数据迁移；tag `v1.1.0`，Release 已发布。
- 来源：`docs/CHANGELOG.md` v1.1.0、`dist/release/RELEASE-NOTES.md`、`docs/九维评测-现状与改进计划.md §11.4`。

## 2026-12-01 · v1.0.2 / v1.0.3（已发布）

- v1.0.2：负面表情、主动人设、关系动态、向导 DPI、TTS 提示。
- v1.0.3：pet 崩溃日志/faulthandler/自动重启。
- 来源：`docs/CHANGELOG.md`、`docs/九维评测-现状与改进计划.md §11.1/§11.2`。

## 2026-12-01 · v1.0.1（已发布）

- 九维 P0/P1 批量修复；便携包 182.2 MB。
- 来源：`docs/九维评测-现状与改进计划.md §10`、`docs/CHANGELOG.md`。
