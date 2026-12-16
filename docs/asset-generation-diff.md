# 模型资产代际对照：当前 74 套现状与 59 套 vs 本地 73 套历史记录

> **现状对齐说明（2026-12-07 / v1.2.0 更新）**：
> * 2026-12-07（commit `82022f8`）已按 Bestdori `026_*` 资源树（74 服装 + 1 个共享 `general`）将
>   `resources/models_patched/mashiro/` 补齐至 **74 套**（在 2026-12-01 的 59 套基础上补齐了
>   本地代际 14 个独立 MOC 及 `event_272_story_01` 共 15 套，保留 `dream_festival_5_ur`）；
> * [`docs/asset-inventory.json`](asset-inventory.json) 与安装记录 `resources/models_patched/.mashiropet/mashiro.json`
>   （`mashiro-models-1.1.0.modelpkg.zip`）已同步更新为 **74 套 / 3,593 文件 / 122,502,705 B / 148 贴图槽 / `missing_files=0`**；
> * `resources/outfit.json` 已补齐 74/74 条中文显示名（其中 `live_event_318_ur` / `326_r` / `334_ur` 缺官方活动副标题，
>   `340_ur` / `345_sr` 为按日文标题意译，见 `docs/LIVE2D-DOWNLOADER-GUIDE.md` §4.2）；
> * 下文保留 2026-12-01「59 套 vs 本地 73 套」的原始代际对比记录，供追溯 `dream_festival_5_ur` 与各期来源。

---

> 生成：2026-12-01（D7 资产/换装，P1-8）。**只写文本，不复制任何资产字节**。
> 机器可读证据：本仓库 [`docs/asset-inventory.json`](asset-inventory.json)（已于 2026-12-07 更新为 74 套逐套 sha/size/计数；下文表为 2026-12-01 时 59 套基线快照）。
> 朋友资料包证据：`_data/friend_research_20261129_v2/06_ASSET_COMPARE.md`（只读，v2）。
> 口径：本文的「当前」= 仓库 `resources/models_patched/mashiro/`（59 套，安装记录
> `resources/models_patched/.mashiropet/mashiro.json` 显示来源包
> `mashiro-models-1.0.0.modelpkg.zip`）；「本地代际」= `06_ASSET_COMPARE.md` 记录的
> garupa_V261116 本地货架 73 套（**不在本仓库内**，本轮未下载、未解包）。

## 1. 结论速览

| 项 | 结论 | 证据 |
|---|---|---|
| 当前资产 | **59 套** / 2,816 文件 / 97,241,379 B / 贴图 118 槽 / 物理 59 / 主 MOC 59 / 缺失文件 0 | `docs/asset-inventory.json` 的 `counts`（`ok=true`） |
| 本地代际 | **73 套**（garupa_V261116，编号 001–073 的独立服装） | `06_ASSET_COMPARE.md` §一、§二 |
| 名字交集 | **58 套**；同名主 MOC **异哈希 = 0** | `06_ASSET_COMPARE.md` §一「同名不同版本检查」 |
| 朋友独有 | **1 套**：`dream_festival_5_ur`（当前 59 套里有；本地 73 套里没有，也没有同尺寸候选） | 本仓库清单：`moc.size=810880`、`moc.sha256=dd585e3e…`；与 `06_ASSET_COMPARE.md` §一逐字节一致 |
| 本地独有 | **15 个名字**，其中 **14 个独立主 MOC**；另 1 个名字（`event_272_story_01`）复用 `live_event_272_r` 的 MOC | `06_ASSET_COMPARE.md` §二 |
| 代际判断 | 互有缺席，**不能**概括成「朋友更新」或「本地更新」；只能等新 dump 或另议授权 | `06_ASSET_COMPARE.md` §一「代际判断」 |

一句话：**59 套是朋友包这一代**（含朋友独有的 `dream_festival_5_ur`）；**73 套是本地
261116 代际**（含 14 个朋友没有的独立 MOC）。两边共同名字 58 套，主 MOC 同名同哈希 0 差异。

## 2. 当前 59 套的机器清单（本仓库可复算）

`tools/asset_inventory.py` 只读扫描 `resources/models_patched/mashiro/*/model.json`，输出
`docs/asset-inventory.json`。字段口径：

- `slug` / `entry`：服装目录名 / 入口清单（59 套都是 `model.json`，Cubism2）；
- `moc.path + size + sha256`：入口清单 `model` 字段指向的主 MOC；
- `textures[]`：入口清单 `textures` 指向的贴图（每套 2 槽），带 size/sha256；
- `physics`：入口清单 `physics` 指向的物理文件（59 套都有）；
- `motion_count` / `motion_groups` / `expression_count`：入口清单引用的动作文件数 /
  动作组数 / 表情数；
- `aggregate_sha256`：整目录聚合哈希，复用 `tools/packaging/models.py` 的
  `_entries_digest`（`rel\0size\0sha\n` 排序后再 sha256），与安装记录同源；
- `missing_files`：入口清单引用但目录里不存在的文件（当前 59 套全为空）。

复算命令（Python 用项目 venv）：

```powershell
.venv\Scripts\python.exe -X utf8 tools\asset_inventory.py
.venv\Scripts\python.exe -X utf8 tools\asset_inventory.py --check
```

`--check` 读取 `resources/models_patched/.mashiropet/mashiro.json`（若存在），逐套对比
入口 / 聚合 sha / 文件数 / 字节数 / 动作 / 表情。**2026-12-01 实测：59/59 全一致。**

### 2.1 朋友独有 1 套的现场证据

`docs/asset-inventory.json` 中 `dream_festival_5_ur` 一项：

| 字段 | 值 | 与朋友资料包对照 |
|---|---|---|
| `moc.path` | `data/model.moc` | 朋友同路径 |
| `moc.size` | 810,880 B | `06_ASSET_COMPARE.md` §一：810,880 B |
| `moc.sha256` | `dd585e3e1f4f5f0b7f8c5853b01a43dba0e6bc5542bc8308e48408e931b0d995` | 同文件 sha256 前 8 位 `dd585e3e` 一致 |
| `files` | 51（model.json + moc + physics + 12 表情 + 34 动作 + 2 贴图） | `06_ASSET_COMPARE.md` §一：51 件 |
| `expression_count` | 12 | 同 |
| `textures` | 2 槽（94,368 / 175,502 B） | 同 |

注意：`06_ASSET_COMPARE.md` 只落了朋友 ZIP 的中央目录和末尾 1 MB，**未下载朋友文件字节**；
因此「同 sha」是两侧清单/中央目录层面的证据，不是本轮重新逐字节比对朋友 ZIP。

## 3. 本地代际独有 14 个独立主 MOC（引用朋友资料包，资产不在本仓库）

下表来自 `06_ASSET_COMPARE.md` §二（本地 garupa_V261116 的 73 套，编号为包内顺序）：

| 编号 | slug | 中文名 | 主 MOC 字节 | sha256 前 16 | 动作组 | 表情 |
|---:|---|---|---:|---|---:|---:|
| 044 | `live_event_340_ur` | 演出服·挑战钓水球！（UR） | 952,571 | `a63ea879feaf9820` | 416 | 12 |
| 045 | `live_event_345_sr` | 演出服·将光辉释放向天空（SR） | 1,082,953 | `db7c83bf9ab52c4e` | 410 | 12 |
| 056 | `special_5th` | 活动·5周年特别服 | 599,627 | `17c7de61df78d79d` | 401 | 11 |
| 057 | `event_119_story_01` | 剧情·活动119剧情01 | 542,181 | `21e5c1e85c55676d` | 386 | 11 |
| 058 | `event_132_story_01` | 剧情·活动132剧情01 | 664,446 | `0a13702573ddbe27` | 401 | 11 |
| 059 | `event_194_story_01` | 剧情·活动194剧情01 | 622,703 | `9f42f5b438f3c8d9` | 407 | 11 |
| 060 | `event_203_story_01` | 剧情·活动203剧情01 | 1,088,175 | `e7458db34bad97f7` | 407 | 11 |
| 062 | `event_266_story_01` | 剧情·活动266剧情01 | 752,417 | `e455201230950fde` | 407 | 11 |
| 064 | `event_340_story_01` | 剧情·活动340剧情01 | 686,623 | `85cd8403a9fb33c5` | 410 | 12 |
| 065 | `2022_furisode` | 季节·2022振袖 | 653,301 | `de548572dae2d689` | 407 | 11 |
| 066 | `2024_furisode` | 季节·2024振袖 | 712,445 | `dbf85a8f6f9f9f3c` | 407 | 11 |
| 067 | `swim_swit` | 季节·泳装 | 645,695 | `36540a9015c653dd` | 407 | 11 |
| 070 | `bili_026_collabo_ur` | 联动·bilibili联动（UR） | 806,797 | `27a12003773a44df` | 410 | 11 |
| 073 | `2021af` | 其他·2021愚人节 | 838,013 | `8e2bbbf543eab978` | 386 | 11 |

补充（同文件 §二）：

- 另有 **063 `event_272_story_01`**：名字在朋友包不存在，但主 MOC sha256 `d9c94181…`
  与 `live_event_272_r` **完全相同**（朋友包同名 MOC 也是它）→ 算「本地独有名字」，
  **不算独立主 MOC**。因此 73 = 58 同名 + 15 本地独有名字，独立 MOC 只有 14 个。
- 14 个独立 MOC 全部来自
  `garupa-live2d-source-20261116/zips/Morfonica__仓田真白.zip`（122,786,057 B），
  不是本仓库的 `resources/models_patched`。
- `resources/models_patched/mashiro/live_event_272_r/data/model.moc` 在当前清单里
  `sha256=d9c94181…`，与上条 063 的复用关系可交叉核对。

## 4. 同名异哈希 = 0 是怎么算的

`06_ASSET_COMPARE.md` §一/§二的方法：对共同名字逐套取主 MOC（`026_<slug>` 的
`model` 字段 → 读 MOC 求 sha256），与朋友 `mashiro-models-1.0.0.manifest.json` 的
`*/data/model.moc` 对比。

- 名字交集 **58 套**；
- 58 套主 MOC **全部同字节**；
- 没有「同名不同版本」；
- 朋友独有名字只有 `dream_festival_5_ur` 1 套。

本仓库当前 59 套中该套的 MOC 为 `dd585e3e…`/810,880 B（见 §2.1），与朋友清单一致；
其余 58 套与本地 73 套的同名关系按朋友资料包结论引用。**本轮没有把 73 套资产拉进仓库，
也没有对 73 套重算 sha；该结论的唯一来源是 `06_ASSET_COMPARE.md`。**

## 5. 与换装/标签接线的关系（P1-8）

- 59 套服装目录 → `resources/outfit.json` 的 `mashiro` 段 59 条 slug→中文名；
- 换装菜单（`pet/window.py`）显示中文名，身份仍是 slug（`action.setData(slug)`）；
- 缺标签 / 标签误填成 slug → 回落显示 slug 并在 `pet/modelinfo` 打 warning
  （回归见 `tests/test_costume_labels.py`）；
- 本次补的 4 条标签里，`dream_festival_5_ur` 可较有把握地按系列写成「梦限5」；
  `live_event_318_ur` / `live_event_326_r` / `live_event_334_ur` 的官方活动标题
  **尚未核对**，暂按已有 `210期`/`213期` 风格写成「318期」/「326期」/「334期」；
  `event_203_story_02` 由 slug 修正为「203期 故事2」。**这 5 个显示名是 TODO**，
  有官方中文标题后只需改 `resources/outfit.json`，代码与测试无需改（标签唯一性/顺序由
  目录 slug 决定）。

## 6. 风险与未做项

1. **4+1 个标签名不确定**（见 §5）：不影响功能（菜单非空、可切换），只影响显示文案；
   若与官方标题不符，以 `resources/outfit.json` 为准更新。
2. **73 套不在本仓库**：§3/§4 的 73 套数字、14 个独立 MOC、同名异哈希 0 均引用
   `06_ASSET_COMPARE.md`，本轮未重新下载/解包/复算；若朋友资料包更新，需重跑其方法。
3. `docs/asset-inventory.json` 会随资产变化（`generated_at` 每次生成不同）；提交前用
   `tools/asset_inventory.py --check` 对安装记录复核，测试
   `tests/test_asset_inventory.py` 会断言文档与现扫描一致（忽略 `generated_at`）。
4. 当前 59 套的 `model.json` 为 3,024–5,124 B（与朋友原版 Cubism2 清单同量级）；
   本地 73 套是另一套 viewerex 再包装（402–455 KB、含 400 级 UI 命令组），**不在本仓库**。
   两套口径的贴图、动作组织、热区不能整目录互换，本清单只描述当前 59 套形态
   （详见 `06_ASSET_COMPARE.md` §三）。
