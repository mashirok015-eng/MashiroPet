# 人设文件说明（pet 原生格式）

> **TL;DR（真白）**：用 `app\resources\characters\仓田真白\` 下的这一对 ——
> `A_仓田真白.md`（8,016 字符，末尾有「与浅仓月」节）+ `soul.md`（1,865 字符）。
> 代码里写 `PersonaLoader().load_for("mashiro")`（会自动解析成中文目录名）；
> **不要** `load("mashiro")`（目录名是中文，会报找不到），**也不要**用
> `docs\inputs\persona-astrbot\compiled.md`（QQ bot 的另一套结构，仅参考）。
> 实测拼接后 9,883 字符 / 指纹 `51996be7`。

## 1. 结构（照抄 BandoriPet，不要发明新格式）

```
resources/characters/<中文显示名>/
  A_<名>.md      # 客观档案 + 人格（PART A 角色记忆 / PART B 角色人格）
  soul.md        # 内在核心（驱动力/价值观/情感/矛盾/弧光）
```

- 目录名 = `outfit.json` 里该角色的 `display`（中文简称），不是 `mashiro` 这种 id。
- 加载规则（`llm_manager._load_character_md_prompt`）：`sorted(glob("*.md"))` → `"\n\n".join`（`A_` 排在前）→ **放在 system prompt 最前**；`lru_cache(16)`，缓存键含每个文件的 `(path, mtime_ns, size)`，**改文件即时生效**。
- 62 个角色目录全部是这个结构，来自 BandoriPet v3.2.0（GPL-3.0，见仓库 `NOTICE.md`）。

## 2. 「用户」不进人设文件，进配置

pet 原生就有三条用户身份注入（`llm_manager.build_system_prompt`）：

| 配置键 | 注入成 | 位置 |
|---|---|---|
| `user_name` | `【用户身份】\n用户是{user_name}。` | `llm_manager.py:691` |
| `pov_mode="custom"` + `pov_custom_prompt` | `【用户视角设定】\n{pov_custom_prompt}` | `:693-695` |
| `llm_custom_system_prompt`（+ `_enabled`） | `【最高优先级用户自定义系统指令】` | `build_system_prompt` |

本项目取值：`user_name = "浅仓月"`（不带空格）、`pov_mode = "custom"`、`pov_custom_prompt` 用现成那段「浅仓月 · 偏好与关系补全」、`llm_custom_system_prompt` 用现成那段「与对话者处于恋爱交往状态……」。

## 3. 唯一被改动的人设文件

`resources/characters/仓田真白/A_仓田真白.md` 末尾追加了一节 `## 与浅仓月（用户本人）`（7,186 → 8,089 字符，其余一字未动）。

| 来源 | 保留 | 剔除 |
|---|---|---|
| 用户提供的人设包 `sections/key_life_events.md` 「事件十二：与浅仓月的相遇与交往」 | 身份设定、初遇共鸣、看演出转折、深入了解、确立关系、情感影响 | — |
| 同上 `sections/relationship_dynamics.md` 「浅仓月（… / 恋人）」 | 互为镜像、情感动态、关键互动、信任/冲突、这段关系的意义 | 「提到他时容易结巴、语速变快或突然变小声」「叫他'浅、浅仓同学'，叫出口后常自己先慌一下」等**慌张/结巴描写**（用户明确要求不加，怀疑是语音结巴的来源之一） |

**称呼规则**（写进该节，也是全局规则）：

| 场合 | 称呼 |
|---|---|
| 日常 | 「浅仓同学」 |
| 亲密时 | 「月」（表示更进一步，不常用，留到真正亲近的场合） |
| — | **尽量少用单独的「你」**（用称呼比用「你」更有实感） |

## 4. 不要做的事

- ❌ 不要把 QQ bot 的 `compiled.md`（2337 tok 整块）塞进 system —— 那是另一套结构，会覆盖这里的 `A_*.md + soul.md`。参考件已移到 `docs/inputs/persona-astrbot/`。
- ❌ 不要换掉 `A_*.md` 的分节（PART A / PART B / Layer 1-4），那是给模型读的结构提示。
- ❌ 不要把 `soul.md` 和 `A_*.md` 合并（两段分工：客观事实 vs 内在人格）。
- ✅ 加内容**追加在末尾**、用小标题分节；改完量一遍（见 `docs/inputs/persona-astrbot/CHANGES.md` 的 6 句 4 指标）。
