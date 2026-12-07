## 2026-12-07 晚 · 日志保留 + 操作审计（预览 `1.2.0-ui-preview3`，未发布）

**commit**：`c27b130`（基于 `5074f4e`）

### 本轮完成

1. **运行日志自动清理**：`host/logging_setup.py::prune_logs`
   - 启动时清理 `run-*.log` / `pet-*.err.log` / `pet-crash-*.log` / `console-*.log`；
   - 默认保留 **14 天 / 256 MB**，超体积从最旧删；当前正在写的日志永不删除；
   - 环境变量 `MASHIRO_LOG_KEEP_DAYS` / `MASHIRO_LOG_MAX_MB` 可覆盖；
   - 30 个现有 `_data/logs` 文件本轮清理结果：removed=0 / kept=29（都未过期）。
2. **项目操作审计**：`tools/ops_log.py`
   - 追加 `_data/ops/ops-YYYYMMDD.jsonl`，字段 ts/actor/action/target/result/note/pid；
   - 默认保留 90 天，追加时清理旧文件；写失败不阻塞主操作；
   - 本轮 UI 修复/日志/预览包操作已各写一条（`_data/ops/ops-20261207.jsonl`）。
3. **测试**：新增 `tests/test_log_retention.py`（按天/按体积/当前日志保护/非日志文件保护/ops 追加与清理 16 项）。

### 验证

- `test_log_retention.py` **ALL PASS（16 项）**；`test_logging_s6.py` **ALL PASS（7 项）**。
- 全量回归 62 项：61 PASS + `test_tts_recovery` 一次时序 flake（单跑 10/10 PASS）；见 `_data/ops-regression.md`。

### 下一步

- 项目操作审计统一走 `tools/ops_log.py`（改代码/构建/发布/清理都记一条）；
- 运行日志默认 14 天/256MB，需调整走环境变量；
- P1 UI（消息卡片/实时状态/dark/诊断）继续。

### 来源

- `host/logging_setup.py`（prune_logs + setup_logging 接线）、`tools/ops_log.py`、`tests/test_log_retention.py`
- 日志清理统计：`_data/logs`（removed=0/kept=29）；审计：`_data/ops/ops-20261207.jsonl`

---
## 2026-12-07 晚 · UI 修复（预览 `1.2.0-ui-preview3`，未发布）

**commit**：`5074f4e`（基于 `7b0c26a`）

### 修复

1. **服装下拉弹层黑屏**：`host/ui/tokens.py` 补 `QComboBox` / `QComboBox QAbstractItemView` 规则
   （输入底/正文/边框/选中色 + item 高度）；弹层从系统深色恢复为浅色可读。
2. **设置与右键换装不同步**：`SettingsDialog` 增加 1.5s 磁盘同步（仅无未保存草稿时）：
   宠物右键写 `config.json` 后，设置窗自动回填 `models.active_costume` 并提示
   「已同步宠物菜单中的最新配置」；有草稿时只警告、不覆盖。
3. **模型消失**：日志确认 pet 在切到 `live_event_242_ur` 后 `0xC0000005` 连续崩溃，
   watchdog 重启 3 次后停止；现在第二次崩溃时自动把 `models.active_costume` 回退 `casual`
   并重启，避免模型直接消失（后台日志记录回退原因）。

### 验证

- 定向：token 52、settings costume 30、settings persist 34、console 50、UI acceptance 72、integrate quit 6，全 PASS。
- 新增 `external_sync_initial/after_switch/status` 测试覆盖设置盘同步。
- 截图：`_data/ui-shots/2026-12-07-final/04-settings-costume-popup.png`（弹层浅色）。
- 日志证据：`dist/eval/MashiroPet-1.2.0-ui-preview2/_data/logs/run-20261207-210423.log`
  （21:05:46 切到新服装后 pet.ready 35 motions；21:06:06/18/26 连续 `code=3221225477`）。

### 下一步

- 真实链路验证：从设置下拉切换 71 套服装，确认脚本同步、无崩溃/回退提示；
- 若仍复现某套服装崩溃：记录 slug + `pet-crash-*.log`，考虑单套黑名单/模型复检；
- P1：聊天消息卡片、实时状态、dark 跟随、诊断/Toast。

### 来源

- `host/ui/tokens.py`、`host/ui/settings.py::_sync_from_disk`、`host/integrate.py::_pet_watchdog`
- 日志：上述 `run-20261207-210423.log`；截图目录 `_data/ui-shots/2026-12-07-final/`
- 参考：`D:\saki\MashiroPet-UI-Console-Kit\starter\theme_forge.py`、`assets/07-palettes.png`

---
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
