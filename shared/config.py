"""配置管理：默认值补全 + 原子写 + 文件锁 + 三方合并。

为什么要这么麻烦
----------------
host 和 pet 是**两个进程**，都可能改配置（设置页、窗口位置）。天真地
``read -> modify -> write`` 会互相覆盖。所以：

1. 写之前先 ``load()`` 一次拿磁盘现值；
2. 只把**本次改过的键**覆盖上去，其余键用磁盘值（三方合并）；
3. 全程持锁（Windows ``msvcrt`` / POSIX ``fcntl``）；
4. 写用 ``tmp + fsync + os.replace``，并**重试 25 次**（Windows 上常被杀软占用）。

用法::

    cfg = ConfigManager()          # 默认 app/config.json
    cfg.get("persona.user_name")   # "用户"
    with cfg.transaction() as data:
        data["pet"]["fps"] = 120   # 只改这一个键，其余保持磁盘值
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

log = logging.getLogger("config")

LOCK_TIMEOUT_S = 10.0
LOCK_RETRY_S = 0.05
REPLACE_RETRIES = 25


# --------------------------------------------------------------------------- #
# 默认值（与 ARCHITECTURE.md §13 保持一致；改这里要同步改文档）
# --------------------------------------------------------------------------- #
DEFAULTS: dict[str, Any] = {
    "app": {"language": "zh_CN", "auto_start": False, "single_instance": True, "log_level": "INFO"},
    "ui": {
        "tray": True, "chat_window": True, "bubble": True, "bubble_ttl_ms": 6000, "theme": "system",
        # 气泡与语音同步（D-006n，用户 2026-11-19）：开播时给大 ttl 保证朗读期间不消失；
        # 语音结束后用一条短 ttl 刷新，让气泡在说完话约 N ms 后淡出（气泡时长≈语音时长）。
        "bubble_sync_ttl_ms": 30000,
        "bubble_after_speech_ms": 1200,
        # task-20（用户 2026-11-23 明确要求）：聊天窗每轮末尾的「（动作：…）outcome=…」
        # 是调试输出（来源 host/ui/app.py::_dispatch 的 turn_done 分支），会干扰正文阅读
        # → 收进开关，**默认关**（False）。排查时在 config.json 里置 true 即可打开。
        "debug_turn_notes": False,
    },
    "pet": {
        "scale": 1.0, "fps": 60, "vsync": True, "opacity": 1.0, "always_on_top": True,
        "click_through": True, "hit_alpha_threshold": 8, "window_x": -1, "window_y": -1,
        # C3 构图（D-014 / D-015 §3）：保持源码 layout/scale 一字不改，只把窗口裁到模型可见包围盒。
        # "看起来够大"来自窗口变小，而不是模型被缩放（裁窗前后模型屏幕像素高度必须相同）。
        "fit_to_model": True,
        "fit_margin_px": 8,
        # D-039 ②1 / D-041：常态表情（无情绪时一直保持）。用户 2026-11-17 20:45 指定 **smile01**。
        # 空串 = 让 pet 端走回退链（smile01 → 第一个 smile* → 模型 default）。
        "idle_expression": "smile01",
        # D-006n（用户 2026-11-19）：语音结束回 idle 前的余量，让动作末帧比语音略长。
        # 用户 2026-11-23：动作/表情比语音再多保持 0.75s（原 400ms → 1150ms），
        # 解决「表情提前消失」——SpeakEnd 后再等 1.15s 才发 idle01，动作末帧/表情多留一会儿。
        "action_tail_ms": 1150,
    },
    "models": {
        "active_character": "mashiro",
        # 用户 2026-11 指定用这一套（Cubism 2.1：33 动作 / 11 表情 / hit=body+head）
        "active_costume": "casual_winter-2023",
        "preload_next": True,
        # 用户指定用解包目录；换成 .zst 时填 "mashiro.zst::casual_winter-2023/model.json"
        "model_path": "",
        "models_dir": "resources/models_patched",  # 模型根目录（自备模型放这里）
        "characters_dir": "resources/characters",
    },
    "persona": {
        # 你的名字/昵称：会以「【用户身份】用户是<名字>。」注入 system prompt。
        # 公开仓库默认给通用值「你」；请改成你自己的称呼（也可在设置窗改）。
        "user_name": "你",
        # 可选：最高优先级用户自定义指令（默认关闭；填好正文后再打开）。
        "llm_custom_system_prompt_enabled": False,
        "llm_custom_system_prompt": "",
        # 可选：用户视角/偏好补全（pov_mode=custom 且正文非空时注入）。
        "pov_mode": "custom",
        "pov_custom_prompt": "",
        # P1-2（2026-12-01）：人设预算。A_*.md + soul.md 拼接后的字符上限，超限**只告警、
        # 绝不裁剪人设**（此时拒绝 用户信息.md）；用户信息.md 单文件上限，超限只截断用户文件。
        # 读取方：PersonaLoader(cfg=...)；不传 cfg 时用同样的模块默认值（上限仍然生效）。
        "max_chars": 12000,
        "user_info_max_chars": 2000,
    },
    "brain": {
        "provider": "deepseek", "base_url": "", "api_key": "", "model": "", "aux_model": "",
        "api_mode": "chat_completions", "history_limit": 40, "auto_continue": False,
        "thinking": False, "action_tag_max_per_turn": 1, "timeout_s": 120,
        # P0-2（2026-12-01）：历史窗口 token 预算（成块淘汰；6 条保底优先，冲突会记
        # degraded 原因）。0 = 不按 token 截断历史（只受 history_limit 条数限制）。
        # 2026-12-16 放宽：从 1200 放宽到 8000，避免 32k 窗口内常规多轮对话提前截断至 ≤6 条。
        "history_token_budget": 8000,
        # P0-2/P0-3：单轮输入**总预算**（system + 历史 + 动态块）。P0-3 起裁剪顺序为
        # 更早历史 → 事实/记忆块 → 压缩最近轮次；保底与总预算冲突时以总预算为准并记
        # degraded/reason。0 = 关闭本层封顶（窗口约束仍可生效，向后兼容）。
        # 默认值与 context_blocks.DEFAULT_TOTAL_BUDGET 一致；运行时由调用方传
        # assemble(total_budget=...)。
        # 2026-12-08 S4 预算升级：本键改为**上限封顶**——当窗口算出的预算更大时取本值，
        # 更小时取窗口值（hard_limit = min(本值, context_window_tokens - 预留 - 余量)）。
        # 用户 2026-12-08 拍板：模型窗口按 32k 计、预算以窗口为准，所以默认 0（不额外封顶）；
        # 需要给某类 provider 留更小上限时再填正数。
        "prompt_total_budget": 0,
        # ---- 2026-12-08 S4 预算升级：模型窗口与输出预留 --------------------------
        # 硬上限 = min(prompt_total_budget(>0 时), context_window_tokens
        #              - reserved_output_tokens - budget_safety_tokens)。
        # context_window_tokens = 0 → 关闭窗口约束，退回「只看 prompt_total_budget」旧行为。
        # 常见对话模型 32k 窗口；输出预留与安全余量避免把「输入 + 回复」算爆窗口。
        "context_window_tokens": 32768,
        "reserved_output_tokens": 1024,
        "budget_safety_tokens": 512,
        # 2026-11-20 真机修复：历史里 assistant 消息都不带 [tag] → 模型模仿历史，也不再输出标签
        # （已用真实历史副本实测：空历史会出标签，真实历史 100% 不出）。给历史回复补标签纠正格式。
        "history_action_tags": True,
        # 模型仍不给标签时的**可选**兜底动作（默认关：用户 2026-11-20 20:38 拍板「无信号不硬塞」，
        # 保持 D-004/D-007 原取向）。开启后只在台词有情绪信号时按总表轮换选动作（详见 turn.py）。
        "action_fallback": False,
    },
    "emotion": {
        # 整窗动效（hop/back/settle/shake 等，原版 BandoriPet 的 _play_emotion_window_feedback 还原）。
        # 用户 2026-11-20 20:53 拍板**默认关闭**：先让画面稳定；想要氛围再改 true（pet 侧实现保留）。
        "window_fx_enabled": False,
    },
    "voice": {
        "enabled": True, "lang": "Japanese", "speed": 1.0, "emotion_speed": True,
        # 单句上限（字）；<= 0 表示不分句：整段文本一次合成（由服务端处理长文本）。
        # irodori-v5 后端不看此值、默认整段（整段同一个 style_caption，长文本由 V5 服务端分块）。
        "split_max_chars": 30, "device": "", "pause_while_speaking": True,
        # 静音：true 时 player 用 null sink（照常按时推进、照常发口型帧，只是不写设备）。
        # 给自证/CI/「不想被测试语音吵到」用。等价的环境变量：BANDORIPET_NO_AUDIO=1
        "mute": False,
        # 中→日翻译的预算。400 会被 reasoning 吃光（S3b 实测：completion=400 全是思考、
        # content 为空 → 整条语音链静音）。缺省 800，且 translate.py 现在还会在空译文时
        # 自动关思考 + 提到 2000 重试一次，所以这里只是平时的常值。
        "translate_max_tokens": 800,
        # 语音播放（D-006i，S7）：分句合成保留，全部预合成后无缝连播（句间无"等合成"空档）。
        # continuous_playback=false 回退旧逐句行为（合成→播放交替），调试/对比用。
        "continuous_playback": True,
        # 播放模式（D-006k）：hybrid=首段就绪即开播、后续边播边续（默认，首音最快）；
        # all_ready=全部预合成完再连播（最连贯但首音受后端长尾拖累）；
        # sequential=旧逐句（等价 continuous_playback=false）。
        "playback_mode": "hybrid",
        # 预合成并发上限（1–4）。**默认 1**：真机 GSV api_v2 是单模型推理，2 路并发实测单请求耗时×2；
        # 1 = 串行合成（配合下面「翻译并行/合成串行」）。
        "batch_concurrency": 1,
        # 翻译阶段并发（D-006o，2026-11-19 用户报"个别句子出现空隙"）：翻译是 API 可并发，
        # 合成仍按 batch_concurrency 串行。让第二段就绪不被第一段翻译阻塞。
        "translate_concurrency": 2,
        # hybrid 预取（D-006o）：首段就绪后再等「已就绪段数≥N」或「超时 ms」才开播，
        # 2 句回复会等两句都就绪 → 句间零空隙；单句立即播；超时后照常开播（不卡死）。
        "hybrid_prefetch_segments": 2,
        "hybrid_prefetch_timeout_ms": 1500,
        # D-052（2026-11-19 用户报"张嘴幅度小"）：口型开合上限。源码原值 0.55（照抄件），
        # 用户要求先只把上限抬到 0.63 做 A/B；注意 host（viseme）与 pet 渲染（widget clamp）
        # **两侧都读本键**，必须一致。
        # D-053（2026-11-19 23:10 用户要求回滚）：默认值**回滚为源码 0.55**；可配置开关保留，
        # 供载体会话（S2）单独做嘴部实验用（那时改 0.63 即可，无需改代码）。
        "lip_max_open": 0.55,
        # TTS 磁盘缓存与重播（2026-12-16）：默认开启、保留 7 天，支持聊天窗重播与设置页清理。
        "cache": {
            "enabled": True,
            "retention_days": 7,
        },
    },
    "asr": {
        # 便携版默认「直接说话」：VAD 切出语音就转写，不需要先喊唤醒词。
        # 想用唤醒词模式（喊“真白”才听）把它改成 true 即可。
        "enabled": True, "always_listening": True, "wake_word_enabled": False,
        "wake_words": ["小真白", "真白"], "conversation_window_s": 8,
        "hotkey": "Ctrl+Shift+Space", "language": "zh",
        "whisper_model": "small", "whisper_device": "cpu", "whisper_compute": "int8",
        # D-051（2026-11-19）：ASR 后端可切换。首脑验收后（36/36、真机后端直比 SV 准确度更好、
        # 启动 1.23s vs 4.76s、端到端说完→出字 938–1125ms vs 1063–1157ms）默认切 **sensevoice**；
        # 加载失败自动回退 faster-whisper（`backend_fallback`，不会静默成 stub）。
        # 回滚：`"backend": "faster-whisper"` 一行（config.json 覆盖优先，无需改代码）。
        "backend": "sensevoice",               # faster-whisper | sensevoice | stub
        "backend_fallback": "faster-whisper",  # 新后端加载失败时回退（不会静默成 stub）
        "sensevoice_dir": "resources/asr/funasr-llamacpp",
        "sensevoice_exe": "",                  # 空 = <dir>/llama-funasr-sensevoice.exe
        "sensevoice_model": "sensevoice-small-q8.gguf",
        "sensevoice_vad": "fsmn-vad.gguf",
        # 当前下载包是 CUDA arch 86（RTX 50 是 sm_120，需 -cuda-blackwell 包才能 cuda）→ 默认 cpu
        "sensevoice_backend": "cpu",           # cpu | cuda | vulkan
        "sensevoice_timeout_s": 60,
        "vad_min_speech_ms": 250, "vad_min_silence_ms": 600, "max_utterance_s": 20,
        # 2026-11-23（用户）：「模型准备/朗读回复时关掉录音以免被干扰」——
        # 回合期间暂停常听（生成 + 播放整段），与 TTS 播放段暂停取并集释放。
        "pause_while_replying": True,
    },
    "tts": {
        # 2026-12-15 用户拍板：公开包默认 TTS 后端为 irodori-v5（OpenAI 兼容服务，
        # 默认 127.0.0.1:8088）；用户可在设置窗「语音」页切回 gsv（9880）/ irodori
        # （v4，9881）。三后端默认端口见 host/ui/settings.py 的
        # TTS_BACKEND_DEFAULT_ENDPOINTS；`style_caption` 仅 v5 使用。
        "backend": "irodori-v5", "endpoint": "http://127.0.0.1:8088",
        "voice_id": "mashiro",
        "voices_file": "resources/tts/voices.json", "timeout_s": 120,
        "probe_cache_s": 30, "min_chars": 4,
        "style_caption": "落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう",
    },
    "senses": {
        "enabled": True, "interval_s": 2, "collect_title": True,
        "send_title_to_llm": False, "app_map": "resources/senses/app_map.json",
        # D-049（M4 设计，用户 2026-11-19）：感知**只读进程/窗口/空闲**；2s 采样零 token，
        # 每 bucket_minutes 聚合成一个紧凑 state_block（字数上限 state_block_max_chars），
        # **只在主动生成时**给 LLM 用 → 不会每轮对话都塞大段感知。
        "bucket_minutes": 20,
        "buckets_keep": 12,
        "state_block_max_chars": 400,
        "probe_budget_ms": 5,
        "log_path": "_data/senses/samples.jsonl",
        "log_retention_min": 1440,
    },
    "proactive": {
        "enabled": True, "quiet_hours": ["00:30", "08:00"], "global_cooldown_min": 30,
        "per_day_cap": 8, "rules_file": "resources/proactive/rules.json",
        # D-049：本地规则 15s tick（零 token）；命中且过冷却才调一次 LLM（NO_SPEAK 不耗冷却）。
        "scheduler_tick_s": 15,
        "suppress_after_interaction_min": 3,
        "late_night_exempt": True,
        "max_context_chars": 1200,
        "fallback_lines": [
            "（她轻轻碰了碰你的手肘）……还在忙呀。",
            "（她歪着头看了看你）……记得喝水哦。",
        ],
        # ---- 启动问候（2026-11-28 用户拍板：只加「启动问候 + 回座问候」，默认启用）----
        # host 启动后延迟 delay_s 秒说一句轻问候；只在此进程内做一次（重启重置）。
        # 启动落在 quiet_hours（00:30–08:00）内 → 本次启动**不问候、不补发**；
        # 照常受每日上限 / 交互抑制 / 静默时段等闸门约束（启动时通常无交互，自然满足）。
        # 冷却（2026-11-28 lead1 §4③）：事件型问候（startup/return）用**独立冷却桶**
        # greeting_cooldown_min，不占/不吃普通规则的 global_cooldown_min——否则 coding/work
        # 状态 ×2=60min 时，startup 会把首次 water 提醒从 45min 推迟到约 60min
        # （docs/progress-S5-accept.md 已量化）。
        "greeting_cooldown_min": 0,        # 问候级冷却（分钟）；0 = 不设（仍受日上限/交互抑制/静默/规则 interval）
        "startup_greeting": {
            "enabled": True,
            "delay_s": 30,                 # 启动后延迟多少秒问候（20–40s 区间；0 = 第二个 tick 起，首 tick 不触发）
            "window_min": 10,              # 延迟到点后的有效窗口；窗口内被闸门挡住也不补发
            "fallback_lines": [            # generator 失败/超时时的预置文案（按 kind 专用，不与其他规则混用）
                "（她抬起头，朝你轻轻挥了挥手）……我在这儿呢。",
                "（她看到你，眼睛亮了一下）……你来啦。",
            ],
        },
        # ---- 回座问候（失而复返）：用户离开 ≥absence_min 后回来，说一句「你回来啦」----
        # 判定口径（详见 docs/progress-greeting.md）：
        #   离开 = senses 的 state=away 或 idle_s ≥ away_idle_s（默认 900s，与感知 away 阈值一致）；
        #   回来 = state 属于活跃类且 idle_s < present_idle_s（默认 120s），且离开时长 ≥ absence_min；
        #   无 senses 时的兜底 = 「距上次交互 ≥absence_min 的首个新交互」（会被 3min 交互抑制延后）。
        "return_greeting": {
            "enabled": True,
            "absence_min": 30,             # 连续离开 ≥30 分钟才问候（最小可行阈值）
            "window_min": 15,              # 回座事件的有效窗口（覆盖 15s tick + 3min 交互抑制 + 抖动）
            "min_after_startup_min": 5,    # 启动后 5 分钟内不做回座问候（lead1 §4④：防与启动问候连发）
            "away_idle_s": 900,            # idle_s ≥ 该值 → 判定为离开（对齐 senses away 阈值）
            "present_idle_s": 120,         # idle_s < 该值且状态活跃 → 判定为在场/回来
            "fallback_lines": [
                "（她看到你回来，肩膀放松了一点）……你回来啦。",
                "（她抬起头看你，语气有点轻快）……回来啦，我一直在哦。",
            ],
        },
    },
    "memory": {
        "enabled": True,
        # 每 N 轮才跑一次 aux 提炼（0 token 闸门之外的成本节流；Q12 水位语义=到期才抽、未到期 0 token）。
        # 历史：旧 bot 实测「一次提炼 ≈ 4 轮对话」→ 首脑 2026-11 曾默认从 1 改 **20**；但 S1 第十六轮核校
        # （review-S1.md @2026-11-20 13:52）确认 **BandoriPet 原版没有 20 轮节流**（每条消息/每轮实时抽）
        # → 20 是自设的，"记忆库长期空"的根因。S4m task-14 量化（10 轮模拟）：20 → 0 次 aux、首条记忆 >10 轮；
        # **5 → 2 次、aux≈948 tok、首条记忆第 5 轮、总 token +1.2%**（仅原版每轮抽的 1/5 成本）
        # → 默认改 5（可配置覆盖；1 = 贴近原版每轮抽，越大越省）。
        "extract_after_turns": 5,
        "max_memories": 300,
        # ---- 会话结束补抽（task-24 / 旧首脑第十七轮答复；自研，非原版移植）----
        # 旧首脑核校：BandoriPet 原版**每轮回复后立即抽**、关窗只作废在途抽取，没有
        # 「会话结束触发」。我们自研「三信号任一 → 每会话最多补抽 1 次，只抽上次成功抽取之后
        # 的新消息」：① 聊天窗关闭；② 新聊天/会话切换前；③ 最后一条消息后 N 秒空闲。
        # 补抽输入合并成一条 transcript（一次 aux 调用），与 extract_after_turns=5 主触发并存（兜底）。
        "session_end_idle_s": 600,              # 空闲多久视作会话结束（秒；0/负 = 关闭空闲信号）
        "session_catchup_max_chars": 4000,      # 补抽 transcript 字数上限（超限从最早丢）
        "session_catchup_max_turns": 20,        # 补抽 transcript 最多带最近多少轮（user+assistant 算 2 条）
    },
    # 关系模式（用户 2026-12-01 实测修正）：默认 **generic 通用递增**——好感/信任/熟悉度
    # 从低值开始、随每轮互动上升/回落，不再锁死 100；心情 mood 本来就动态。
    # 想回到「恋人拉满 + 只升不降」的老行为，显式设：
    #   "preset": "lover", "affection": 100, "trust": 100, "familiarity": 100,
    #   "enforce_floor": true
    # （floors 由 host/memory/db.py::apply_relationship_delta 施加；generic 启动种子会清空旧 floor）。
    "relationship": {
        "preset": "generic",
        "affection": 0,
        "trust": 0,
        "familiarity": 0,
        "enforce_floor": False,
    },
    "bus": {"host": "127.0.0.1", "port": 38480, "token": "bandoripet-local"},
    # ---- M6 双端伴游（S8） ----
    # 默认 enabled=False（不监听端口）；开启后启用 WSS / mDNS / 二维码配对（见 docs/dual-end-design.md）。
    "companion": {
        "enabled": False,
        "host": "0.0.0.0",
        "port": 38474,
        "device_name": "MashiroPet Desktop",
        "mdns": True,
        "pairing_ttl_s": 120,
        "max_devices": 1,
        "tts_routing": "origin",
        "bpat_format": "stream26",
        "bpat_chunk_bytes": 32768,
        "bpat_pace_s": 0.012,
        "identity_dir": "_data/companion",
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """把 override 深合并进 base 的副本（override 优先）。"""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def default_config_path() -> Path:
    """配置文件路径：``BANDORIPET_CONFIG`` 覆盖优先，否则 ``<app_root>/config.json``。

    ``app_root`` 冻结感知（PyInstaller 便携版 = exe 同级目录，见 ``shared/paths.py``）。
    """
    override = os.environ.get("BANDORIPET_CONFIG")
    if override:
        return Path(override)
    from shared.paths import app_root                         # 延迟 import，避免循环

    return app_root() / "config.json"


# --------------------------------------------------------------------------- #
# 文件锁
# --------------------------------------------------------------------------- #
@contextlib.contextmanager
def file_lock(path: Path, timeout: float = LOCK_TIMEOUT_S) -> Iterator[None]:
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")                     # noqa: SIM115
    deadline = time.monotonic() + timeout
    acquired = False
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"config lock timeout: {lock_path}") from None
                time.sleep(LOCK_RETRY_S)
        yield
    finally:
        if acquired:
            with contextlib.suppress(Exception):
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


# --------------------------------------------------------------------------- #
class ConfigManager:
    def __init__(self, path: Path | str | None = None, *, autosave: bool = True) -> None:
        self.path = Path(path) if path else default_config_path()
        self.autosave = autosave
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self._disk: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # -- 读 ---------------------------------------------------------------
    def load(self) -> dict[str, Any]:
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config root must be an object")
            except Exception as exc:                    # noqa: BLE001
                backup = self.path.with_suffix(f".broken-{int(time.time())}.json")
                with contextlib.suppress(OSError):
                    self.path.replace(backup)
                log.error("config broken (%s), backed up to %s, using defaults", exc, backup.name)
                raw = {}
        self._disk = deep_merge(DEFAULTS, raw)
        self._data = copy.deepcopy(self._disk)
        return self._data

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any, *, save: bool | None = None) -> None:
        parts = dotted.split(".")
        node = self._data
        for part in parts[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                node[part] = nxt
            node = nxt
        node[parts[-1]] = value
        if save if save is not None else self.autosave:
            self.save()

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    # -- 写 ---------------------------------------------------------------
    @contextlib.contextmanager
    def transaction(self) -> Iterator[dict[str, Any]]:
        """改一批键再自动保存；只覆盖改过的键（三方合并）。"""
        before = copy.deepcopy(self._data)
        yield self._data
        changed = _diff(before, self._data)
        if changed:
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(self.path):
            disk = {}
            if self.path.exists():
                with contextlib.suppress(Exception):
                    disk = json.loads(self.path.read_text(encoding="utf-8"))
            # 三方合并：磁盘现状 + 本次相对 _disk 的改动
            merged = deep_merge(DEFAULTS, disk)
            merged = deep_merge(merged, _diff(self._disk, self._data))
            _atomic_write_json(self.path, merged)
            self._disk = copy.deepcopy(merged)
            self._data = copy.deepcopy(merged)


def _diff(base: Any, new: Any) -> dict[str, Any]:
    """返回 new 相对 base 的最小改动集（用于三方合并）。"""
    if isinstance(base, dict) and isinstance(new, dict):
        out: dict[str, Any] = {}
        for key, value in new.items():
            if key not in base:
                out[key] = copy.deepcopy(value)
            else:
                sub = _diff(base[key], value)
                if sub != {}:
                    out[key] = sub
        return out
    if isinstance(new, dict):
        return copy.deepcopy(new)
    return copy.deepcopy(new) if new != base else {}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(REPLACE_RETRIES):
            try:
                os.replace(tmp_name, path)
                return
            except PermissionError:
                time.sleep(min(0.2, 0.02 * (attempt + 1)))
        os.replace(tmp_name, path)               # 最后一次不吞异常
    finally:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)


if __name__ == "__main__":
    cm = ConfigManager()
    print("path:", cm.path)
    print("user_name:", cm.get("persona.user_name"))
    print("bus:", cm.get("bus"))
