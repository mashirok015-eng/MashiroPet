# progress — S1 控制/架构（已收尾，交接给下一任）

## 2026-11-16 · M0 骨架完成

### 做了什么

| 类别 | 内容 |
|---|---|
| 契约 | `shared/contracts.py`：20 种消息、信封、`ProtocolError`、`self_check()`、LATEST_ONLY 合并 |
| 总线 | `shared/bus.py`：`BusServer`（token 握手/多客户端/广播）、`BusClient`（自动重连/`LatestQueue`） |
| 配置 | `shared/config.py`：`DEFAULTS`（含 `persona.user_name=浅仓月`）、原子写、文件锁、三方合并、损坏回落 |
| 路径 | `shared/paths.py`：目录 / `.zst::member` 解析、`parse_model_manifest()`（moc 与 moc3 都支持） |
| 进程 | `host/main.py`（总线宿主 + `--spawn-pet/--demo/--seconds`）、`pet/main.py`（真读 model.json 上报 `pet.ready`、动作模糊匹配、回执） |
| 测试 | `test_contracts_schema.py`(8)、`test_bus_roundtrip.py`(5)、`m0_smoke.py`(跨进程 6 项) —— **全绿** |
| 文档 | `docs/contracts.md`、`docs/HANDOFF.md`、`app/README.md`、`app/NOTICE.md`、`app/requirements.txt` |

### M0 验收实测

```
contracts: 20 types, self_check: OK
bus:       handshake / host→pet / pet→host+reply / LIP 100→1 合并 / wrong-token 拒绝
smoke:     pet.ready(motions=37, expressions=11) → [smile] → smile02 → pet.motion.finished
           bubble / view 双向通，两进程正常退出
```

### 接口/决策变更

- ADR-010 修正：人设源 = **pet 原生** `characters/*.md`（不是 `compiled.md`）。
- ADR-011：M0 总线 = stdlib asyncio + 换行 JSON（非 WebSocket），保留 `Transport` 边界。
- ADR-012：M0 不引入 PySide6；Qt 循环由 S2/S6 在 M1 接入。
- 人设：`A_仓田真白.md` 末尾追加 `## 与浅仓月（用户本人）`（7186→8016 字符），剔除慌张/结巴描写。
- 素材归位：62 角色、mashiro 58 套模型（junction）、GSV 契约 + 8 条参考音频、`voices.json`。

### 卡在哪 / 已知问题

- `m0_smoke.py` 收尾用 `terminate()`，两个进程 exit code=1 属正常（不是测试失败）。
- pet 目前**不渲染**（S2 的活）；`pet.model.set` 在 M0 里只被忽略（未处理）。
- `.zst` 读取路径未跑过真机（`zstandard` 未安装），只有目录形式验证过。
- `resources/models/mashiro` 是 junction 指向 `dig/models/mashiro` —— 仅开发期可用，打包时要换真实目录。

### 下一步

按 `docs/HANDOFF.md` §6 派活：**S2 / S3a / S3b 三路并行**。
