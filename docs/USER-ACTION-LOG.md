# 用户操作日志（user action journal）

> 用途：用户说「我点了这个就坏了 / 换装后动作不对 / 设置没生效」时，用一份**只含动作元数据**
> 的流水，把他当时在聊天窗、设置窗、控制台里做过什么按时间对出来。
>
> **它不是运行日志的替代品**：逐行调试细节仍在 `_data/logs/run-*.log`。反馈问题时两份一起发。

---

## 1. 文件在哪

按天分文件，**本地日期**：

```
<app 根目录>/_data/user-actions/user-actions-YYYYMMDD.jsonl
```

* 源码形态：`D:\MashiroPet\_data\user-actions\user-actions-20261208.jsonl`
* 便携版：`<MashiroPet.exe 同级目录>\_data\user-actions\user-actions-20261208.jsonl`

文件名规则：`user-actions-` + `YYYYMMDD` + `.jsonl`。每行一个 JSON 对象，UTF-8、无 BOM。

---

## 2. 每行长什么样

```json
{"ts":"2026-12-08T00:35:10+08:00","event":"costume.switch","data":{"from":"casual","to":"dream_festival_5_ur","source":"settings"}}
```

| 字段 | 含义 |
|---|---|
| `ts` | 本地时间，ISO8601（带时区偏移，精确到秒） |
| `event` | 事件名（点分，见下表） |
| `data` | 该事件的**短元数据**（只有动作名/键名/数量/字数，没有正文、没有密钥） |

已知事件（埋点范围就这些，不记别的）：

| event | data | 什么时候写 |
|---|---|---|
| `app.start` | `pid`、`version`、`mode`（`ui`/`headless`）、`argc`、`flags` | host 启动（`host/main.py`） |
| `app.exit` | `pid`、`version`、`mode`、`exit_code`、`duration_s` | host 退出（含启动失败） |
| `pet.ready` | `motions`、`expressions`、`groups`、`costume` | 收到 `pet.ready`（或换装后重发）；定位「动作名对不上服装」最有用 |
| `costume.switch` | `from`、`to`、`source`（`settings`；pet 右键菜单触发的补记为 `menu`） | 用户换装（意图） |
| `costume.switch_result` | `to`、`ok`、`error`、`source` | 换装结果（成功/失败原因） |
| `settings.save` | `keys`（变更的**键名**列表）、`count`、`needs_restart`、`runtime`、`secrets`（敏感键名 → `<redacted>`） | 设置窗保存**成功** |
| `console.preview` | `kind`（`motion`/`expression`）、`tag` | 控制台点了某个动作/表情 |
| `console.stop` | `kind`、`tag` | 关闭控制台（记录当时正在预览的项） |
| `chat.send` | `channel`（`text`/`voice`）、`chars`（字数） | 发了一条消息（**不记内容**） |
| `chat.new` | `conv_id` | 点了「新聊天」 |

---

## 3. 反馈问题时怎么提供

请把**同一天**的这两类文件一起打包/附上：

1. `_data/user-actions/user-actions-YYYYMMDD.jsonl`（本文件；
   问题跨天就把涉及的几天都带上）
2. `_data/logs/run-YYYYMMDD-HHMMSS.log`（host 运行日志；时长与操作日志重叠的那几份）
3. 如果宠物侧出问题，再加 `_data/logs/pet-*.err.log`

> 只发 `user-actions` 也能看出「他做了什么」，但定位具体报错仍需要 `run-*.log`。

排查时可以直接读回（源码形态，仓库根执行）：

```powershell
.\.venv\Scripts\python.exe -X utf8 -c "from host import action_log; [print(e['ts'], e['event'], e['data']) for e in action_log.iter_events()]"
```

只看某时刻之后：

```python
from host import action_log
for event in action_log.iter_events(since="2026-12-08T00:00:00+08:00"):
    print(event["ts"], event["event"], event["data"])
```

---

## 4. 隐私说明（硬约束）

* **不含聊天正文**：`chat.send` 只写 `{channel, chars}`，永远没有 `text`；
* **不含 API key / token / password**：字段名命中敏感词（`api_key`、`token`、`password`、
  `secret`、`authorization` 等，按分段边界匹配，`voice.translate_max_tokens` 这类不误判）
  时，值一律写成 `"<redacted>"`；`settings.save` 对 `secret` 类键只保留
  「键名 + `<redacted>`」，**不写值**；
* **不含私人称呼/人设文本**：`persona.user_name` 之类只会作为**键名**出现在 `settings.save.keys`；
* **不含窗口标题全文**：本日志不接前台窗口（感知层只把标题 hash 写运行日志）；
* 字符串值另做过长截断（>200 字符截断并标记），就算调用方误塞了长文本也不会整段落盘；
* 全部为本机文件，不上传、不联网。

---

## 5. 保留策略

* 启动后**进程内首次写之前**，自动删除超过 **30 天** 的
  `user-actions-*.jsonl`（按文件名里的日期判断，与拷贝/解压无关）；
* 文件名不合约定的一律保留；删不掉（被占用/无权限）跳过，下次启动再试；
* 清理/写入失败**只记运行日志 `debug`，绝不影响主流程**（日志坏了不能拖垮应用）。

同一套清理思路参照 `host/logging_setup.py::prune_logs`（按日期/大小从旧到新删、失败跳过），
但运行日志的 `LOG_GLOBS` 只匹配 `run-*.log` / `pet-*.err.log` / `console-*.log`，
所以用户操作日志在本模块内单独实现，避免误删运行日志。

---

## 6. 开关与测试隔离

* **默认始终开启**（记录的全是元数据，不新增 `config.json` 键，也没有 UI 开关）；
* 测试/多实例排查可用环境变量 `MASHIRO_ACTION_LOG_DIR` 覆盖落盘目录
  （与 `MASHIRO_LOG_DIR` 同一套思路；只影响目录，不改产品行为）。

---

## 7. 实现位置

* `host/action_log.py`：`record(event, **data)` / `iter_events(since=None)` / `prune(...)`；
  追加写 + 行级 flush + `threading.RLock`；
* 埋点：`host/main.py`（`app.start`/`app.exit`）、`host/integrate.py`
  （`pet.ready`/`costume.*`/`console.*`/`chat.*`）、`host/ui/app.py`（`settings.save`）；
* 单测：`tests/test_action_log.py`（写入格式/按天分文件/30 天清理/写失败不抛/
  敏感键脱敏/按时间读回）。
