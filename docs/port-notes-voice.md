# port-notes · 语音层移植记录（口型 / TTS）

> 谁写：首脑（记录**有意偏差**与**已知风险**）。分支只读。
> 对应的 pet 层移植记录是 [`port-notes.md`](port-notes.md)（S2 维护）。
> 目的：将来换引擎或做 A/B 时，能立刻分清「我们照抄的」「我们故意改的」「我们知道但没改的」。

## 1. 口型：`host/voice/viseme.py`（移植自 `dig/app-320/tts_manager.py`，GPL-3.0）

### 1.1 逐字照抄（系数一个未改，单测逐值锁定）

| 项 | 源码 | 我们的 |
|---|---|---|
| `_WORD_RE` | `:28` | 同名 |
| `_VISEME_POSES`（7 项，`(OPEN_Y, FORM)`） | `:257` | 同值 |
| `_estimate_viseme_units` / `_estimate_latin_word_visemes` / `_estimate_kana_visemes` / `_estimate_units_per_second` | `:268 / :291 / :330 / :350` | 同名同逻辑 |
| 文本→viseme 队列 | `prepare_lip_sync_text:767` | 同名 |
| 块内 viseme 分配 | `_allocate_chunk_visemes:797` | 同名 |
| 电平抬升 | `_audio_callback:865-867` | `feed_audio`：`level = max(level, min(max(rms*4.0, peak*0.35), 0.55))` |
| 当前块 mouth pose | `_update_mouth_pose_for_range:880` | 同名（`probe = start + count//2`） |
| 33ms 发射 | `_emit_level:892` | `emit_level`（`level*=0.55`、`level>0.01` 门、闭口 `min(level*0.2,0.04)`、收尾 `(0,0)`） |

### 1.2 **有意偏差 ①**：`begin_chunk()` 里每句把 `self._level = 0.0`

- 源码**没有**这一句：`_level = 0.0` 只出现在 `TTSPlayer.__init__`（`:733`）与 `stop()`（`:755`），
  `enqueue` / `prepare_lip_sync_text` 都不重置。
- 我们每句开新句归零（调用点 `player.py:560`）→ 效果是**句间强制闭嘴**。
- **判定：保留。** 理由：GSV 是「一句一个 wav」，句间本就有间隙，视觉上更干净；
  但它是**有意偏差**，不是照抄——将来若做 A/B 对比，别把它当 bug。
- 记录时间：2026-11-17 00:30（老首脑 S1 复核指出，首脑裁决保留）。

### 1.3 **已知风险 ②**：`LipSyncState` 跨线程共享、无锁

- 三个线程会碰同一份状态：`feed_audio`（sounddevice 回调线程）、`emit_level`（emitter 线程）、
  `begin_chunk`（发送线程）。源码用 `_state_lock` 包住所有入口，我们**没有**。
- 实际影响：`begin_chunk` 会整体替换 `_current_visemes`；若此刻回调正在 `_update_mouth_pose_for_range` 里遍历，
  可能拿到新句的 viseme → **一帧嘴型错位，无崩溃风险**（CPython 单 float 读写安全）。
- **判定：暂不修，记录在此。** 触发条件与排查指引：
  若复验中看到**句首第一帧嘴型跳变**，优先查这里（修法：给 `LipSyncState` 加一把 `threading.Lock`，成本可忽略）。
- 记录时间：2026-11-17 00:30（S1 指出，首脑裁决"低优先级、留观"）。

### 1.4 待办（M2 打磨，非缺陷）

- `host/voice/gsv.py:189` 的 `aux_ref_audio_paths = []` 目前是**硬编码**。S1 建议改成「读配置 + 归一化」：
  `None` / 缺失 / `"null"` / 空串 → 一律 `[]`；只有显式非空列表才透传。**硬编码兜底保留**（成本为零）。
  配一条单测：`params={"aux_ref_audio_paths": None}` → 请求体里必须是 `[]`。
