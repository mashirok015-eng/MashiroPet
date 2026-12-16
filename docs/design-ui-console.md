# MashiroPet UI / 控制台改造规格（v1.1.0 基线）

> 参考包：`_data/ui-kit-20261207/MashiroPet-UI-Console-Kit/`（数字小祥 / dsakiko 拆解）
> 本文是**给实现智能体的契约**：先定 token 与页面结构，再允许写页面。
> 基线：MashiroPet v1.1.0（PySide6/Qt Widgets，host + pet 双进程）。

---

## 0. 结论

参考项目赢在**规格先于实现**：一套 token、一套组件契约、每屏空/载/错三态、日志有错误编号。
MashiroPet 功能不缺，缺的是**单一视觉真相源、消息流结构、状态反馈**。

**不要抄**：全幅舞台背景、玻璃输入条、24px 大标题、320px 侧栏。
**要抄**：暖纸底色、卡片层次、语义 token、紧凑桌面密度、三态、140ms 动效。
桌宠层没有舞台，环境层只借“文字在未知壁纸上仍可读”的自适应兜底。

参考截图：
- `assets/01-home.png`：暖纸侧栏 + 圆角卡片 + 底部胶囊输入
- `assets/02-settings-model.png`：208px 设置侧栏 + 卡片区块 + 主按钮
- `assets/05-storage.png`：数字大标题 + 分区卡片 + 行式信息
- `assets/06-devdiag.png`：开关卡片 + 空态/说明 + 次级按钮

当前基线截图（offscreen，仅看布局；实际字体以真机为准）：
- `_data/ui-current-chat.png`：单 QTextEdit 文本流 + 底部输入
- `_data/ui-current-settings.png`：左导航 + 表单/页脚

---

## 1. 现状（v1.1.0 复核）

| 项 | 现状 | 影响 |
|---|---|---|
| 样式 | 0 个 `.qss`；`chat/settings/memory` 三套内联 QSS，硬编码色值重复 | 改一处主色要改三处；AI/人工每次新增色值 |
| 聊天窗 | 560×640 单 `QTextEdit` 文本流；无头像/时间/消息卡片/空态 | 像终端，不像“角色聊天” |
| 聊天状态 | 发送/打断按钮永不禁用；无“正在输入…” | 流式期可重复发送，等待无反馈 |
| 设置 | 880×620，左 6 页实装 3 页；**保存只打日志不落盘** | 用户改设置重启即丢 |
| 记忆库 | 双栏 + 工具栏 + 关系条；但样式仍是“表单堆叠” | 信息密度高、层次弱 |
| 桌宠气泡 | 固定深色 0.85；只有淡出；固定置顶；正文进日志 | 暗壁纸糊、关置顶仍压最上层、隐私风险 |
| 窗口 | 无几何持久化；无深色主题（`ui.theme` 死键） | 每次重启回到默认位置 |
| 图标/字体 | 托盘 QPainter 手绘；无统一字体回退 | 观感不统一，中文缺字风险 |
| 更新入口 | v1.1.0 聊天窗已有「检查更新」 | 重做聊天窗时必须保留 |

已有优势（不要推翻）：
- Qt 主线程零 `await`，`loop_thread.submit + Mailbox`；
- 聊天流式增量 + **权威终稿整段替换**（真机修过的 bug）；
- pet 双进程、像素穿透、Ctrl+滚轮缩放、气泡拖拽/复位；
- 向导 DPI awareness、发布预检、回滚文档。

---

## 2. 设计方向：暖纸控制台 + 灰蓝角色

### 2.1 语义 token（唯一真相源）

新增 `host/ui/tokens.py`，只允许该文件出现 `#rrggbb`。建议 light：

| token | 值 | 用途 |
|---|---|---|
| `background` | `#FBF8F3` | 窗口底 |
| `card` | `#FFFDFA` | 抬升卡片 |
| `card-muted` | `#F4F0E9` | 次级块 |
| `foreground` | `#3D3833` | 正文 |
| `muted-foreground` | `#7C746C` | 说明/时间 |
| `border` | `#E8E1D8` | 1px 边 |
| `primary` | `#8B5F6E` | 主按钮/选中 |
| `primary-hover` | `#7A5260` | hover |
| `secondary` | `#F0E4E2` | 选中底 |
| `accent` | `#6677CC` | 真白角色蓝（头像/状态） |
| `success` | `#4A7859` | 在线/成功 |
| `warning` | `#9A6732` | 降级/警告 |
| `danger` | `#BB394B` | 删除/错误 |
| `ring` | `#8B5F6E` | 焦点环 |

> 当前实现：用 `tools/theme_forge.py --preset sakura` 从品牌色 `#d16d9e` 生成（中性 warm）；浅色正文/次要/按钮对比度 11.85/4.88/4.93，深色 15.09/6.96/6.66，均 OK。换色只改生成 token，不手写 24 个 hex。`n`n尺度：字号 11/12/13/14/18；圆角 8/12/16；间距 4/8/12/16/24；动效出现 120ms、消失 220ms、常规 140ms。
字体：`Microsoft YaHei UI → Microsoft YaHei → PingFang SC → Noto Sans SC → sans-serif`。

### 2.2 组件契约（P1 前先落 3 个原子）

- `Card(title, body, action=None, tone="default|muted|danger")`：圆角 12、内边距 16、1px border；
- `SectionHeader(title, hint=None, action=None)`：14px/600 + 12px muted；
- `SegmentedTabs(items)`：选中底 `secondary`，高 28。
- 后续：`EmptyState`、`ErrorBanner`、`StatusPill`、`Toast`、`LoadingDots`。

### 2.3 页面结构

**聊天窗（980×700，最小 760×560）**

```
┌ 左侧 248 语境栏 ─────────┬ 右侧对话 ─────────────────────────┐
│ 圆头像「真」 + 仓田真白   │ 顶栏：对话 / 状态 pill（在线/语音/记忆）│
│ 状态：模型 71 套 · 语音…  │ 消息流（QScrollArea + 卡片）          │
│ ─ 对话                   │  - 真白：左卡片 + 头像 + 时间          │
│ ─ 记忆库                 │  - 你：右卡片（secondary 底）          │
│ ─ 设置                   │  - 系统：居中灰字                     │
│ ─ 检查更新               │ 空态：一句「晚上好，我在。」+ 快捷问题  │
│ 底部：v1.1.0             │ 输入胶囊 + 发送/打断 + 字数/状态       │
└──────────────────────────┴──────────────────────────────────────┘
```

保留语义：
- 流式增量追加到最后一条助手卡片；终稿仍**整段替换**该卡片正文；
- `assistant_final` 仍先于 TTS 校正；
- 「检查更新」放左栏底部或顶栏右侧（不能丢）。

**设置窗（980×700）**：左 208 导航 + 右内容卡片；底部 sticky 保存/取消；脏状态提示；
保存必须经 `UiBridge` → `ConfigManager.set_many`（事务写），失败回滚并 Toast/错误条。

**记忆库（1100×720）**：左列表卡片 + 右详情卡片；关系四项用细进度条 + 数字；空态/加载/错误三态。

**气泡**：自适应深/浅皮肤（环形采样 + 滞回）、文字阴影、最多 6 行省略、置顶跟随 pet、正文不写日志、120ms 淡入/220ms 淡出。

---

## 3. 分阶段

### P0（止血，本轮）
1. `tokens.py` + 全局 QSS + 字体/主题读取（light；dark 预留）；
2. 聊天窗结构重做（保留流式/终稿/更新按钮）；
3. 设置落盘 + 脏状态/反馈；
4. 气泡五连：自适应/阴影/行数/置顶/隐私；
5. 窗口几何记忆 + 修死链（`1-首次配置.cmd` → `1-启动与设置.cmd`）。

### P1（成型）
组件库、消息 hover 复制/重试、Toast、设置空/错态、记忆库卡片化、Ctrl+K、几何/滚动恢复。

### P2（追平）
诊断面板、JSONL/错误码/一键导出、请求快照/缓存率、light/dark/system、Tk 向导收敛。

---

## 4. 智能体分工（文件所有权，避免冲突）

| 智能体 | 文件 | 交付 |
|---|---|---|
| `ui-foundation` | `host/ui/tokens.py`（新）、`host/ui/theme.py`（新）、`host/ui/app.py`（仅 app 初始化/几何/死链） | 全局 QSS、token 唯一源、窗口几何、测试 |
| `ui-chat` | `host/ui/chat.py`、`tests/test_ui_*chat*` | 新聊天布局/卡片/状态机；保留流式+终稿+更新按钮 |
| `ui-settings` | `host/ui/settings.py`、`host/ui/app.py`（仅 settings 接线，foundation 完成后） | 设置卡片化 + 真正落盘 + 脏状态 |
| `ui-memory` | `host/ui/memory.py` | 记忆库卡片化、关系条、三态 |
| `ui-bubble` | `pet/bubble.py`、`pet/bubble_contrast.py`（新）、`tests/test_bubble*` | 自适应/阴影/6 行/置顶/隐私 |
| `ui-qa` | `tests/`、`_data/ui-shots/` | 截图回归 + 全量回归复核 |

硬约束：
- 不新增裸 `#rrggbb`（tokens 除外）；不新增页面级 `setStyleSheet("...")`；
- 不推翻 `assistant_final` / 终稿替换 / 主线程零 await；
- 每屏必须有空/载/错三态；改完跑对应测试；
- 所有视觉改动固定窗口尺寸截图存档，供并排对比。

---

## 5. 验收

1. `grep -R "#[0-9a-fA-F]\{6\}" host/ui pet | grep -v tokens.py` 为空（允许 bubble 调色板文件）；
2. 聊天：流式期发送/打断禁用、有“正在输入…”，终稿不重复/不缺字；
3. 设置：改 key/模型/语音后重启仍在；失败有回滚提示；
4. 气泡：纯白/纯黑壁纸可读（对比度 ≥4.5:1）、关置顶后不压最上层、日志无正文；
5. 固定 980×700 与 1280×800 截图各一张；全量测试通过。

---

## 6. 实施状态（2026-12-16 同步，UI P0 + E 类补齐）

> 每轮进展、下一步与来源出处统一记在 [`docs/PROGRESS.md`](PROGRESS.md)（本规格只维护“应该长什么样”）。

| 项 | 状态 | 证据 |
|---|---|---|
| token / 全局 QSS / 主题 | ✅ | `host/ui/tokens.py`、`theme.py`（支持 `light` / `dark` / `system` 读 `AppsUseLightTheme`）；各窗口调色板动态跟随；`tests/test_ui_tokens.py`、`tests/test_ui_s6.py` |
| 聊天窗 980×700 / 左栏 / 空态 / 发送状态 | ✅ | `host/ui/chat.py`（含 `记忆库`/`控制台`/`设置`/`检查更新`/`新聊天` 入口与动态主题调色板）；`tests/test_chat_ui_v110.py`、`tests/test_ui_s6.py` |
| 设置 980×700（6 页全实现）+ 事务落盘/回滚 | ✅ | `settings.py`（角色与模型 / LLM / 语音·TTS / 感知与主动 / 聊天与显示 / 关于 6 页全部实装）+ `app.py::on_settings_saved`；`tests/test_settings_s6.py`、`tests/test_settings_tts_s6.py`、`tests/test_settings_persist_v110.py` |
| 记忆库 1100×720 / 双栏卡片 / 关系条 / 三态 | ✅ | `memory.py`（v2 可编辑 + 动态主题调色板）；`tests/test_memory_ui_v110.py`、`tests/test_memory_ui_s4m.py` |
| 托盘图标 / 菜单 | ✅ | `host/ui/tray.py`（已迁移至 `tokens.LIGHT` 取色，无裸 hex；6 项菜单含「设置…」「记忆库…」） |
| 设置服装下拉 | ✅ | `settings.py::costume_options`；74 套扫描 + 中文标签 + 未知值保留；`tests/test_settings_costume_combo.py` |
| 控制台动作/表情预览 | ✅ | `host/ui/console.py` + `Integration.preview/stop_preview`；单个 `.mtn`、10s 恢复 `idle01+smile01`；`tests/test_console_v110.py` |
| 气泡自适应/阴影/6 行/置顶跟随/隐私 | ✅ | `pet/bubble.py`、`bubble_contrast.py`、`pet/bridge.py`；`tests/test_bubble_contrast.py`、`tests/test_bubble_sync.py` |

**尚未做（P1/P2）**：
- 聊天消息仍是 `QTextEdit` 文本流，不是卡片/头像/时间戳/hover 复制（P1）；
- 左栏状态是静态文字，未接实时模型/语音/记忆状态；
- `ui.theme` 在设置保存后运行时即时重绘需在 `host/ui/app.py::UiBridge.on_settings_saved` 接线（当前由 `apply_theme` 在启动时应用）；
- 设置窗 LLM「测试连接…」探活回调（`llm_probe`）与全局热键监听（`asr.hotkey` 注册）未接线；
- 无 Toast / Ctrl+K / 诊断面板 / 词条导出；
- 气泡尾巴仍固定下方（P1 四向尾巴）；
- 无窗口几何/滚动位置持久化（P0 表中原计划，待排期）；
- 首次配置向导仍为 Tkinter（`tools/portable_setup.py`，Qt 化延后）。

> 视觉参考截图在 `_data/ui-kit-20261207/.../assets/`；当前实现截图为真实 Windows 字体（非 offscreen 方框）。
