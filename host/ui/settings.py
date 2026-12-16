# -*- coding: utf-8 -*-
"""设置窗（v1.1.0 P0）：六页导航 + 卡片页 + 草稿校验 + 经 UiBridge 事务落盘。

职责边界
--------
* **本模块从不写 config.json**：打开时从 :class:`shared.config.ConfigManager` 只读加载快照；
  编辑只改控件；保存 → 校验 → 产出 payload 交给 ``on_save`` 回调（同时发 ``saved(dict)``
  信号）。**落盘由接线侧** ``host/ui/app.py::UiBridge.on_settings_saved`` 用
  ``ConfigManager`` **事务写**（``set_many`` 优先，退化为逐项 ``set`` + 一次 ``save``），
  失败回滚、不部分写。本模块不调 ``cfg.set()/cfg.save()``。
* **不做运行时 apply**：需要重启的字段在 schema 里标 ``needs_restart``，payload 里带
  ``needs_restart``；接线侧只提示「需重启后生效」，不伪造即时生效。
* **视觉**：980×700（最小 760×560）；左侧 208px 导航卡片 + 右侧内容卡片；页脚脏状态。
  颜色/尺度只来自 ``host/ui/tokens.py`` 的全局 QSS + ``role`` / ``variant`` / ``tone``
  属性选择器，本文件**不写裸色值、不写页级样式表**。
* **6 个待用户拍板点本轮不实现**，只在 :data:`PENDING_DECISIONS` 与字段 ``pending``/``help``
  里标注：主题 / 全局热键方案 / 即时生效边界 / 打包 / 崩溃恢复 / 清空历史语义。

payload 结构（version=1；接线侧按此消费）::

    {
      "k": "settings_save", "version": 1, "source": "host.ui.settings",
      "draft_only": True,                                  # 本模块自身未落盘（由 on_save 落盘）
      "changed": {"brain.model": "deepseek-chat", ...},    # 只含相对「打开时快照」变更的键
      "values": {…本批 3 页全部键的当前值…},                # 便于接线侧直接写入/apply
      "needs_restart": ["brain.model", ...],               # changed 中 schema 标「需重启」的键
      "pages": ["character", "llm", "voice"],
    }

为什么 offscreen 友好
--------------------
构造只读配置文件（不联网/不出声/不开真窗）；打开走**非模态** ``show()``，
**不要**用 ``QDialog.exec()``（自证/接线都不阻塞事件循环）。
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_APP_ROOT = Path(__file__).resolve().parents[2]
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from PySide6.QtCore import Qt, QTimer, QUrl, Signal                   # noqa: E402
from PySide6.QtGui import QDesktopServices                               # noqa: E402
from PySide6.QtWidgets import (                                          # noqa: E402
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from host.ui.theme import resolve_theme                                  # noqa: E402
from host.ui.tokens import SPACING                                       # noqa: E402
from shared.config import DEFAULTS, ConfigManager, default_config_path   # noqa: E402
from shared.paths import app_root, resolve as resolve_path               # noqa: E402

log = logging.getLogger("host.ui.settings")

__all__ = [
    "FIELD_KINDS",
    "PAGES",
    "PENDING_DECISIONS",
    "COSTUME_MISSING_SUFFIX",
    "OUTFIT_LABELS_PATH",
    "Page",
    "Field",
    "SettingsDialog",
    "open_settings",
    "dotted_get",
    "clean_secret",
    "costume_options",
    "load_costume_labels",
    "scan_costume_slugs",
    "key_sanity",
    "validate_hotkey",
    "validate_quiet_hours",
    "validate_values",
    "TTS_BACKENDS",
    "TTS_BACKEND_LABELS",
    "TTS_BACKEND_DEFAULT_ENDPOINTS",
    "TTS_PROBE_TIMEOUT_S",
    "probe_tts_service",
]

#: 窗口尺寸（design-ui-console §2.3：设置窗 980×700，最小 760×560）
WINDOW_SIZE = (980, 700)
MINIMUM_SIZE = (760, 560)
#: 左侧导航固定宽度（design-ui-console §2.3：208px）
NAV_WIDTH = 208
#: 页脚脏状态文案（验收关键词；改文案要同步测试）
DIRTY_TEXT = "有未保存更改"
CLEAN_TEXT = "没有未保存的更改"


# --------------------------------------------------------------------------- #
# 6 个待用户拍板点：**只留接口/标注，不实现**（Lead 任务硬约束）
# --------------------------------------------------------------------------- #
PENDING_DECISIONS: tuple[dict[str, str], ...] = (
    {
        "key": "theme",
        "title": "主题（浅色 / 深色 / 跟随系统）",
        "status": "已支持切换",
        "note": "设置窗「聊天与显示」已暴露 ui.theme（light / dark / system，Windows 读取 "
                "AppsUseLightTheme）；运行时即时重绘需在 Batch 2 接入 host/ui/app.py。",
    },
    {
        "key": "hotkey",
        "title": "全局热键方案",
        "status": "待用户拍板",
        "note": "候选 A：Win32 RegisterHotKey（无新依赖，单键位、被占用要提示）；候选 B：引入 pip "
                "全局键盘库。本批只展示/校验 asr.hotkey 字符串，**不注册任何热键**（批次 C 再做）。",
    },
    {
        "key": "apply_boundary",
        "title": "设置「即时生效」边界",
        "status": "待用户拍板",
        "note": "v1.1.0 P0 已接事务落盘；LLM/ASR/TTS/模型/感知主动/桌宠启动参数仍在启动时读取 → "
                "字段标「（需重启）」。是否补齐更多运行期热更新由用户拍板。",
    },
    {
        "key": "pack",
        "title": "打包形态 / 体积",
        "status": "待用户拍板",
        "note": "模型 761MB + resources：onedir 外置目录（压缩包很大） vs 仍以 run.cmd 分发"
                "（「无控制台窗口」验收不做）。本批无 tools/pack.py、无首启引导。",
    },
    {
        "key": "crash_recovery",
        "title": "崩溃恢复语义",
        "status": "待用户拍板",
        "note": "哨兵发现上次异常退出 → 只提示（安全） vs 自动进安全模式（禁 pet/TTS）。"
                "本批不写 _data/host.lock、不做检测，只留说明。",
    },
    {
        "key": "clear_history",
        "title": "「清空历史」语义",
        "status": "待用户拍板",
        "note": "只清聊天窗 UI（DB/记忆保留） vs 连 DB 一起清（影响关系/记忆）。"
                "本批聊天窗没有清空按钮（等拍板）。",
    },
)


# --------------------------------------------------------------------------- #
# 字段 schema
# --------------------------------------------------------------------------- #
FIELD_KINDS = (
    "str", "secret", "int", "float", "bool", "choice", "costume", "multiline", "str_list",
)

#: 服装显示名来源（相对 app 根；缺失/坏文件/没有该角色都回落 slug）
OUTFIT_LABELS_PATH = "resources/outfit.json"

#: 配置值不在「本机扫描到的服装列表」里时，下拉里保留项的显示后缀。
#: 语义：**保留原值**（不是静默改成第一套），保存时也仍写原 slug。
COSTUME_MISSING_SUFFIX = "（本机未找到，保留原值）"

#: 与 host/voice/service_listen.py::ASR_BACKEND_KINDS 保持一致（有意拷贝：UI 不 import 语音大模块）
ASR_BACKENDS = ("sensevoice", "faster-whisper", "stub")
PLAYBACK_MODES = ("hybrid", "all_ready", "sequential")
API_MODES = ("chat_completions", "responses")
LLM_PROVIDERS = ("deepseek", "openai", "custom")

UI_THEMES = ("light", "dark", "system")
UI_THEME_LABELS = {
    "light": "浅色（暖纸）",
    "dark": "深色（暖黑）",
    "system": "跟随系统（Windows）",
}
APP_LANGUAGES = ("zh_CN", "ja_JP", "en_US")
APP_LANGUAGE_LABELS = {
    "zh_CN": "简体中文 (zh_CN)",
    "ja_JP": "日本語 (ja_JP)",
    "en_US": "English (en_US)",
}

#: TTS 后端（`tts.backend`）：与 host/voice/service_speak.py::create_tts_backend 的分发口径一致。
TTS_BACKENDS = ("gsv", "irodori", "irodori-v5")
#: 下拉显示名（配置值仍是 TTS_BACKENDS 里的 backend id）。
TTS_BACKEND_LABELS = {
    "gsv": "GPT-SoVITS · 9880",
    "irodori": "Irodori v4 · 9881",
    "irodori-v5": "Irodori v5 · 8088",
}
#: 各后端默认服务地址（切换后端时 endpoint 为空/仍是任一默认值则自动填）。
TTS_BACKEND_DEFAULT_ENDPOINTS = {
    "gsv": "http://127.0.0.1:9880",
    "irodori": "http://127.0.0.1:9881",
    "irodori-v5": "http://127.0.0.1:8088",
}
#: 「测试连接」只做探活的连接/读取超时（秒；用户要求 2–3 s，不阻塞 UI）。
TTS_PROBE_TIMEOUT_S = 2.5

#: 非空时必须 http(s):// 开头的键
_URL_KEYS = frozenset({"brain.base_url", "tts.endpoint"})

#: 热键修饰键别名（大小写不敏感）
HOTKEY_MODIFIERS = frozenset({"ctrl", "control", "shift", "alt", "win", "super", "meta", "cmd"})


@dataclass(frozen=True)
class Field:
    """一个配置项 → 控件的 schema（只描述，不含默认值；默认值统一从 ``shared.config.DEFAULTS`` 取）。"""

    key: str                                   # 点分配置键，如 "brain.model"
    label: str                                 # 表单左侧标签
    kind: str = "str"                          # FIELD_KINDS 之一
    choices: tuple[str, ...] = ()              # kind=choice 时的配置值（保存进 config）
    choice_labels: tuple[str, ...] = ()        # 与 choices 一一对应的下拉显示名（空 = 直接用值）
    minimum: float = 0.0                       # int/float 下限
    maximum: float = 1_000_000.0               # int/float 上限
    step: float = 1.0                          # 步进
    decimals: int = 2                          # kind=float 的小数位
    required: bool = False                     # 是否必填
    needs_restart: bool = True                 # 本批「保存后是否需重启」（仅标注，不实现 apply）
    section: str = ""                          # 表单分组标题（"" = 不换组）
    placeholder: str = ""
    help: str = ""
    pending: str = ""                          # 待拍板/未实现说明（UI 用 ⏳ 标出）


@dataclass(frozen=True)
class Page:
    """设置窗的一页。``implemented=False`` 的页只在左列表占位（本批 3/6）。"""

    key: str
    title: str
    fields: tuple[Field, ...] = ()
    implemented: bool = True
    note: str = ""


PAGES: tuple[Page, ...] = (
    Page(
        "character",
        "角色与模型",
        implemented=True,
        note="models.* + pet.idle_expression + persona.user_name",
        fields=(
            Field("persona.user_name", "称呼（你的名字）", "str", required=True,
                  section="角色", placeholder="你的名字（昵称）",
                  help="prompt 里她怎么称呼你。必填（她需要知道在跟谁说话）。"),
            Field("models.active_character", "角色", "str", section="模型", placeholder="mashiro",
                  help="对应 resources/characters/<角色>/{A_*.md,soul.md}。"),
            Field("models.active_costume", "服装", "costume",
                  needs_restart=False,
                  help="下拉列出 <模型根目录>/<角色>/ 下带 model.json 的服装目录（目录名即 slug）；"
                       "保存后立即让 pet 走右键菜单同一条换装流程（含重裁窗），未启动则下次启动生效。"
                       "显示名取 resources/outfit.json，缺失回落 slug。当前值不在本机列表时"
                       "保留原值并标注，不会静默改成别的服装。"),
            Field("models.model_path", "模型路径（可空）", "str", placeholder="空 = 按角色/服装自动拼",
                  help="也可填 .zst::包内路径。"),
            Field("models.models_dir", "模型根目录", "str",
                  help="本机路径（模型大件走 gitignore；打包时外置）。"),
            Field("models.characters_dir", "角色目录", "str",
                  help="人设 md 所在目录（相对 app 根）。"),
            Field("models.preload_next", "预加载下一套模型", "bool",
                  help="M5 预取/换装未接线；此键仅进入草稿。"),
            Field("pet.idle_expression", "待机表情", "str", placeholder="smile01",
                  help="空串 = pet 端回退链（smile01 → 第一个 smile* → 模型默认）；D-039/D-041。"),
        ),
    ),
    Page(
        "llm",
        "LLM",
        implemented=True,
        note="brain.* + persona.llm_custom_system_prompt_enabled",
        fields=(
            Field("brain.provider", "provider", "choice", choices=LLM_PROVIDERS, section="连接",
                  help="deepseek / openai / custom。"),
            Field("brain.base_url", "base_url", "str", placeholder="https://api.deepseek.com/v1",
                  help="非空时必须 http(s):// 开头（存储/环境的取值优先级：环境变量 > config.json）。"),
            Field("brain.model", "model", "str", placeholder="deepseek-chat",
                  help="对话模型名。"),
            Field("brain.aux_model", "aux_model", "str", placeholder="空 = 同 model",
                  help="提炼/翻译用的小模型。"),
            Field("brain.api_key", "api_key", "secret",
                  help="DeepSeek key 以 sk- 开头（35 字符左右）。保存时清洗并写入 config.json；"
                       "写盘失败会回滚、原值保留。"),
            Field("brain.api_mode", "api_mode", "choice", choices=API_MODES, section="行为",
                  help="chat_completions（DeepSeek 默认） / responses。"),
            Field("brain.thinking", "thinking（推理模式）", "bool",
                  help="翻译/提炼场景建议关（D-006i：reasoning 会吃 token）。"),
            Field("brain.timeout_s", "timeout_s（秒）", "int", minimum=5, maximum=600,
                  help="单次 LLM 请求超时。"),
            Field("brain.history_limit", "history_limit（轮）", "int", minimum=1, maximum=200,
                  help="带进 prompt 的历史条数上限。"),
            Field("persona.llm_custom_system_prompt_enabled", "启用自定义人设正文", "bool",
                  section="人设", help="对应 persona.llm_custom_system_prompt。"),
            Field("persona.llm_custom_system_prompt", "人设正文", "multiline",
                  help="改人设正文要按 S7 双轨纪律/用户同意（BRIEF §7）；本批只展示+草稿。"),
            Field("persona.pov_mode", "pov_mode", "str", placeholder="custom",
                  help="仅 \"custom\" 启用【用户视角设定】段（host/brain/user_identity.py）。"),
        ),
    ),
    Page(
        "voice",
        "语音",
        implemented=True,
        note="voice.* 常用 8 键 + tts.backend/endpoint/style_caption + asr.backend/backend_fallback/hotkey",
        fields=(
            Field("voice.enabled", "启用语音输出", "bool", section="TTS",
                  help="关闭 = 走「只出文字」降级。"),
            Field("tts.backend", "TTS 引擎", "choice", choices=TTS_BACKENDS,
                  choice_labels=tuple(TTS_BACKEND_LABELS[b] for b in TTS_BACKENDS),
                  help="公开包默认 irodori-v5（8088）。切换到某后端时，若服务地址为空或仍是"
                       "任一后端的默认地址（9880/9881/8088），会自动填成该后端默认地址；"
                       "手工填写的自定义地址保留。后端在启动时装配，改引擎需重启。"),
            Field("tts.endpoint", "TTS 服务地址", "str",
                  placeholder="http://127.0.0.1:8088",
                  help="irodori-v5 默认 http://127.0.0.1:8088；irodori v4 默认 9881；"
                       "gsv 默认 9880。非空时必须 http(s):// 开头。改地址需重启。"),
            Field("tts.style_caption", "风格描述（style_caption）", "str",
                  placeholder="落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう",
                  help="仅 irodori-v5 使用：训练口径的日文关键词串（情绪、语速、音量、语调）。"
                       "默认「落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう」；"
                       "v4 / GSV 忽略。改后需重启。"),
            Field("voice.mute", "静音（口型照发、不写声卡）", "bool", needs_restart=False,
                  help="保存写入 config.json；托盘「静音」仍走 apply_mute_runtime 即时切换，"
                       "设置保存本身不做运行时 apply。"),
            Field("voice.speed", "语速", "float", minimum=0.5, maximum=2.0, step=0.05,
                  help="用于 GPT-SoVITS / Irodori v4；irodori-v5 下固定 1.0，语速由 style_caption 控制。"),
            Field("voice.playback_mode", "播放模式", "choice", choices=PLAYBACK_MODES,
                  help="hybrid=首段就绪即播（默认）；all_ready=全合成完再连播；sequential=旧逐句。"),
            Field("voice.split_max_chars", "分句最大字数（0=不分句）", "int", minimum=0, maximum=120,
                  help="integrate 分句上限（默认 30）；<= 0 表示不分句：整段一次合成"
                       "（由服务端处理长文本）。irodori-v5 默认整段合成、不看该值。"),
            Field("voice.lip_max_open", "口型开合上限", "float", minimum=0.0, maximum=1.0, step=0.01,
                  help="源码默认 0.55（D-053 回滚值）；host 与 pet 两侧都读，必须一致。"),
            Field("voice.translate_max_tokens", "翻译 max_tokens", "int", minimum=100, maximum=4000,
                  step=50, help="400 会被 reasoning 吃光（S3b 实测）；默认 800。"),
            Field("voice.batch_concurrency", "预合成并发", "int", minimum=1, maximum=4,
                  help="GSV 单模型，实测 1 最优（默认 1）。"),
            Field("voice.cache.enabled", "启用语音磁盘缓存", "bool", needs_restart=False,
                  help="开启后将完整合成的语音缓存到 data/tts_cache/，支持聊天窗重播。"),
            Field("voice.cache.retention_days", "语音缓存保留天数（0=不自动清理）", "int",
                  minimum=0, maximum=365, needs_restart=False,
                  help="启动时及每隔 6 小时自动清理超过该天数的缓存音频；默认 7 天。"),
            Field("asr.backend", "ASR 后端", "choice", choices=ASR_BACKENDS, section="ASR",
                  help="默认 sensevoice（D-051 验收切默认）；失败按 backend_fallback 回退。"),
            Field("asr.backend_fallback", "ASR 回退后端", "choice", choices=ASR_BACKENDS,
                  help="主后端加载失败时回退（不会静默成 stub）。"),
            Field("asr.hotkey", "全局热键", "str", placeholder="Ctrl+Shift+Space",
                  help="格式：修饰键+主键（空串 = 不启用热键）。",
                  pending="热键监听尚未实现（批次 C；方案待用户拍板：Win32 RegisterHotKey vs 键盘库）。"
                          "本批只编辑/校验配置字符串，**不注册热键**。"),
        ),
    ),
    Page(
        "senses",
        "感知与主动",
        implemented=True,
        note="senses.* / proactive.*（前台感知采样与主动对话配置）",
        fields=(
            Field("senses.enabled", "启用前台感知", "bool", section="感知",
                  help="只读前台进程/窗口类别与空闲时长（零截图、零 token）；关闭后不采样。"),
            Field("senses.interval_s", "采样间隔（秒）", "int", minimum=1, maximum=60,
                  help="前台感知采样周期（默认 2 秒）。"),
            Field("senses.collect_title", "本地采集窗口标题", "bool",
                  help="仅写入本地 _data/senses/samples.jsonl，用于状态分类，默认不发给 LLM。"),
            Field("senses.send_title_to_llm", "允许窗口标题发给 LLM", "bool",
                  help="默认关闭（false）以保护隐私；仅在确有需要时开启。"),
            Field("senses.bucket_minutes", "统计聚合窗口（分钟）", "int", minimum=5, maximum=120,
                  help="每隔多少分钟聚合一次状态桶（默认 20）。"),
            Field("senses.state_block_max_chars", "状态摘要字数上限", "int",
                  minimum=50, maximum=2000, step=50,
                  help="主动对话拼装状态摘要的字符上限（默认 400）。"),
            Field("proactive.enabled", "启用主动对话", "bool", section="主动对话",
                  help="关闭后完全安静，不触发任何定时主动问候/提醒。"),
            Field("proactive.per_day_cap", "每日主动上限（次）", "int", minimum=0, maximum=50,
                  help="每天最多主动搭话次数（默认 8；0 = 不限制）。"),
            Field("proactive.global_cooldown_min", "全局冷却（分钟）", "int", minimum=1, maximum=360,
                  help="两次普通主动触发之间的最小冷却时间（默认 30 分钟）。"),
            Field("proactive.suppress_after_interaction_min", "交互后静默（分钟）", "int",
                  minimum=0, maximum=120,
                  help="刚聊完天后多少分钟内不主动打扰（默认 3 分钟）。"),
            Field("proactive.scheduler_tick_s", "规则检查间隔（秒）", "int", minimum=5, maximum=300,
                  help="本地规则扫描周期（默认 15 秒，纯本地零 token）。"),
            Field("proactive.quiet_hours", "静默时段（起, 止）", "str_list",
                  placeholder="00:30, 08:00",
                  help="逗号分隔两个 HH:MM 时间（如 00:30, 08:00）；时段内不主动打扰。"),
            Field("proactive.late_night_exempt", "深夜规则豁免静默时段", "bool",
                  help="开启后，标记深夜豁免的规则（如熬夜提醒）可在静默时段触发。"),
            Field("proactive.max_context_chars", "主动上下文上限（字）", "int",
                  minimum=200, maximum=4000, step=100,
                  help="单次主动生成的上下文预算上限（默认 1200 字）。"),
        ),
    ),
    Page(
        "chat",
        "聊天与显示",
        implemented=True,
        note="ui.* / pet.scale/opacity/always_on_top/click_through/fps / app.language",
        fields=(
            Field("ui.theme", "界面主题", "choice", section="界面与主题",
                  choices=UI_THEMES,
                  choice_labels=tuple(UI_THEME_LABELS[t] for t in UI_THEMES),
                  needs_restart=False,
                  help="应用全局主题：浅色（暖纸）/ 深色（暖黑）/ 跟随系统（Windows AppsUseLightTheme）。"),
            Field("ui.debug_turn_notes", "聊天窗显示回合调试摘要", "bool",
                  needs_restart=False,
                  help="开启后每轮末尾显示动作与 outcome 调试行；默认关闭，只写日志文件。"),
            Field("app.language", "应用语言", "choice", choices=APP_LANGUAGES,
                  choice_labels=tuple(APP_LANGUAGE_LABELS[k] for k in APP_LANGUAGES),
                  help="界面与默认语言代码（改后需重启）。"),
            Field("ui.bubble", "启用桌宠头顶气泡", "bool", section="头顶气泡",
                  help="控制桌宠头顶台词气泡开关（配置预留；修改需重启）。"),
            Field("ui.bubble_ttl_ms", "无语音气泡停留（毫秒）", "int",
                  minimum=500, maximum=60000, step=500, needs_restart=False,
                  help="纯文字或无语音时气泡淡出延时（默认 6000 ms，下一轮即生效）。"),
            Field("ui.bubble_sync_ttl_ms", "朗读期间气泡上限（毫秒）", "int",
                  minimum=1000, maximum=120000, step=1000, needs_restart=False,
                  help="语音朗读期间防止气泡提前消失的同步 TTL（默认 30000 ms）。"),
            Field("ui.bubble_after_speech_ms", "说完后气泡淡出（毫秒）", "int",
                  minimum=200, maximum=10000, step=100, needs_restart=False,
                  help="语音结束后气泡再停留多少毫秒淡出（默认 1200 ms）。"),
            Field("pet.scale", "桌宠缩放倍率", "float", section="桌宠显示",
                  minimum=0.25, maximum=3.0, step=0.05, decimals=2,
                  help="模型显示倍率（0.25–3.0）；运行期也可直接在桌宠身上 Ctrl+滚轮缩放并即时保存。"),
            Field("pet.opacity", "桌宠不透明度", "float",
                  minimum=0.1, maximum=1.0, step=0.05, decimals=2,
                  help="桌宠窗口透明度（0.1–1.0，默认 1.0）。"),
            Field("pet.always_on_top", "窗口置顶", "bool",
                  help="桌宠是否置顶显示；运行期也可通过右键菜单「窗口置顶」即时切换。"),
            Field("pet.click_through", "透明区域鼠标穿透", "bool",
                  help="开启后点击模型透明空白区域会穿透到下层窗口（默认开启）。"),
            Field("pet.fps", "渲染帧率（FPS）", "int", minimum=15, maximum=144, step=5,
                  help="Live2D 渲染目标帧率（默认 60）。"),
        ),
    ),
    Page(
        "about",
        "关于",
        implemented=True,
        note="版本 / 运行环境 / 配置文件 / 日志目录 / 模型与角色路径（只读信息）",
        fields=(),
    ),
)

_PAGE_BY_KEY = {page.key: page for page in PAGES}
_IMPLEMENTED_PAGES = tuple(page for page in PAGES if page.implemented)


# --------------------------------------------------------------------------- #
# 纯函数：配置读取 / 校验（不依赖 Qt，单测友好）
# --------------------------------------------------------------------------- #
def dotted_get(data: Mapping[str, Any], dotted: str, default: Any = None) -> Any:
    """按点分键读嵌套 dict；缺任一层返回 default。"""
    node: Any = data
    for part in str(dotted).split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def clean_secret(raw: Any) -> str:
    """密钥清洗：去引号/空白/换行（与 tools/set_llm.py::_clean_key 同规则；拷贝以解耦 UI 与工具脚本）。"""
    return (str(raw or "").strip().strip('"').strip("'")
            .replace("\r", "").replace("\n", "").replace(" ", ""))


def key_sanity(key: Any, *, provider: str = "") -> str:
    """密钥格式体检：返回空串 = 看起来正常；否则返回原因（口径同 tools/set_llm.py::_key_sanity）。"""
    text = clean_secret(key)
    if not text:
        return ""
    if str(provider or "").strip().lower() == "deepseek":
        if not text.startswith("sk-"):
            return "DeepSeek 的 key 以 sk- 开头；这段不像 key（检查是否贴错字段）"
        if len(text) < 20:
            return f"太短（{len(text)} 字符），可能没贴全"
        if len(text) > 80:
            return (f"太长（{len(text)} 字符）——DeepSeek 一般 35 字符（sk- + 32 位），"
                    "可能多贴了一段")
    elif len(text) > 200:
        return f"太长（{len(text)} 字符），可能多贴了一段"
    return ""


def validate_hotkey(value: Any) -> list[str]:
    """``asr.hotkey`` 字符串格式校验（空串合法 = 不启用；**只校验字符串，不注册热键**）。"""
    text = str(value or "").strip()
    if not text:
        return []
    parts = [part.strip() for part in text.split("+")]
    if any(not part for part in parts):
        return [f"asr.hotkey 格式非法：{text!r}（有空的键段；示例 Ctrl+Shift+Space，空串=不启用）"]
    if len(parts) < 2:
        return [f"asr.hotkey 需要「修饰键+主键」至少两段（当前 {text!r}）"]
    modifiers, main_key = parts[:-1], parts[-1]
    bad = [mod for mod in modifiers if mod.lower() not in HOTKEY_MODIFIERS]
    if bad:
        return [f"asr.hotkey 修饰键不认识：{bad}（可用 Ctrl/Shift/Alt/Win）"]
    if main_key.lower() in HOTKEY_MODIFIERS:
        return [f"asr.hotkey 最后一段必须是主键，现在是修饰键 {main_key!r}"]
    return []


_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def validate_quiet_hours(value: Any) -> list[str]:
    """校验 ``proactive.quiet_hours``：须为两个 ``HH:MM`` 时间段（起, 止）。"""
    if isinstance(value, str):
        items = [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(part or "").strip() for part in value if str(part or "").strip()]
    else:
        return [f"proactive.quiet_hours 格式非法：{value!r}（需要两个 HH:MM 时间，如 00:30, 08:00）"]
    if len(items) != 2:
        return [f"proactive.quiet_hours 需要起止两个时间（当前 {items!r}，示例 00:30, 08:00）"]
    bad = [item for item in items if not _HHMM_RE.match(item)]
    if bad:
        return [f"proactive.quiet_hours 时间格式非法：{bad}（需 HH:MM，范围 00:00–23:59）"]
    return []


def _validate_field(field: Field, value: Any) -> list[str]:
    """单字段校验（类型/必填/URL/热键/时间段）。**只校验，不改值**。"""
    errors: list[str] = []
    if field.kind in ("str", "secret", "multiline", "costume"):
        text = str(value or "")
        if field.required and not text.strip():
            errors.append(f"{field.key} 不能为空")
        if field.key in _URL_KEYS and text.strip() and not text.strip().startswith(
                ("http://", "https://")):
            errors.append(f"{field.key} 必须以 http:// 或 https:// 开头（当前 {text!r}）")
        if field.key == "asr.hotkey":
            errors.extend(validate_hotkey(text))
    elif field.kind == "str_list":
        if field.key == "proactive.quiet_hours":
            errors.extend(validate_quiet_hours(value))
    elif field.kind == "int":
        try:
            number = int(value)
        except (TypeError, ValueError):
            errors.append(f"{field.key} 不是整数：{value!r}")
            return errors
        if number < field.minimum or number > field.maximum:
            errors.append(f"{field.key} 超出范围 [{int(field.minimum)}, {int(field.maximum)}]：{number}")
    elif field.kind == "float":
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f"{field.key} 不是数字：{value!r}")
            return errors
        if number < field.minimum or number > field.maximum:
            errors.append(f"{field.key} 超出范围 [{field.minimum}, {field.maximum}]：{number}")
    elif field.kind == "choice":
        if not str(value or ""):
            errors.append(f"{field.key} 未选择")
    return errors


def validate_values(values: Mapping[str, Any]) -> list[str]:
    """校验本批 3 页所有字段的取值（跨字段规则也在这里）。返回错误列表（空 = 通过）。"""
    errors: list[str] = []
    for page in _IMPLEMENTED_PAGES:
        for field in page.fields:
            errors.extend(_validate_field(field, values.get(field.key)))
    # 跨字段：DeepSeek 的 key 格式体检（真事故：多贴一段 → 144 字符 → 401；贴错字段）
    why = key_sanity(values.get("brain.api_key"), provider=str(values.get("brain.provider") or ""))
    if why:
        errors.append(f"brain.api_key：{why}")
    return errors


# --------------------------------------------------------------------------- #
# TTS「测试连接」：只读探活（模块级纯函数；设置窗在后台线程调用，不阻塞 UI）
# --------------------------------------------------------------------------- #
def _tts_http_get(url: str, timeout_s: float) -> tuple[int, bytes]:
    """GET url 并返回 ``(status, body)``；HTTP 错误码也照常返回，不抛（连接失败才抛）。"""
    request = urllib.request.Request(
        url, method="GET", headers={"User-Agent": "MashiroPet-settings-probe/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            status = int(getattr(response, "status", 200) or 200)
            return status, response.read(256 * 1024)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(256 * 1024)
        except Exception:                                        # noqa: BLE001
            body = b""
        finally:
            try:
                exc.close()
            except Exception:                                    # noqa: BLE001
                pass
        return int(exc.code), body


def _tts_probe_connect_error(url: str, exc: BaseException,
                             timeout_s: float) -> tuple[bool, str]:
    """把连接失败/超时翻成一句可读原因（设置窗按钮旁直接显示）。"""
    reason = getattr(exc, "reason", exc)
    text = str(reason)
    lowered = text.lower()
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or (
            "timed out" in lowered or "timeout" in lowered):
        return False, f"连接超时（{timeout_s:.1f}s）：{url}"
    return False, f"连不上 {url}：{text}"


def _tts_probe_json(status: int, body: bytes, label: str) -> tuple[Optional[dict[str, Any]], str]:
    """校验 HTTP 200 + 合法 JSON 对象；返回 ``(data, error)``。"""
    if status != 200:
        return None, f"{label} 返回 HTTP {status}"
    try:
        data = json.loads(body.decode("utf-8", "replace")) if body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, f"{label} 返回的不是合法 JSON"
    if not isinstance(data, dict):
        return None, f"{label} 的 JSON 不是对象"
    return data, ""


def probe_tts_service(backend: Any, endpoint: Any, *,
                      timeout_s: float = TTS_PROBE_TIMEOUT_S) -> tuple[bool, str]:
    """TTS 服务「测试连接」：**只做 GET 探活**，不加载模型、不启动任何服务。

    口径与各后端客户端一致（不导入语音大模块，避免 UI 拉起重依赖）：

    * ``irodori-v5``：``GET {endpoint}/health`` → ``status == "ok"`` 且
      ``runtime.loaded == True``；服务在但模型没加载完时返回「服务在，但模型还没加载完」；
    * ``irodori``（v4）：``GET {endpoint}/health`` → ``ok == True``；
    * ``gsv``：``GET {endpoint}/`` → 任何 HTTP 响应都算在（连不上/超时才失败）。

    返回 ``(ok, detail)``；设置窗在后台线程调用，结果只显示在按钮旁（不弹窗）。
    """
    name = str(backend or "").strip().lower()
    url = str(endpoint or "").strip().rstrip("/")
    if not url:
        return False, "TTS 服务地址为空"
    if not url.startswith(("http://", "https://")):
        return False, f"服务地址必须以 http:// 或 https:// 开头（当前 {url!r}）"
    timeout = max(0.1, float(timeout_s or TTS_PROBE_TIMEOUT_S))

    if name in ("irodori-v5", "irodori5", "irodori-tts-v5"):
        probe_url = url + "/health"
        try:
            status, body = _tts_http_get(probe_url, timeout)
        except (urllib.error.URLError, OSError) as exc:
            return _tts_probe_connect_error(probe_url, exc, timeout)
        data, error = _tts_probe_json(status, body, "irodori v5 /health")
        if error:
            return False, error
        if data.get("status") != "ok":
            return False, f"irodori v5 /health status={data.get('status')!r}（期望 ok）"
        runtime = data.get("runtime") if isinstance(data.get("runtime"), dict) else {}
        if runtime.get("loaded") is not True:
            return False, "服务在，但模型还没加载完"
        checkpoint = runtime.get("checkpoint") or "?"
        return True, f"irodori v5 就绪（模型已加载，checkpoint={checkpoint}）"

    if name in ("irodori", "irodori-tts", "irodori-tts-v4"):
        probe_url = url + "/health"
        try:
            status, body = _tts_http_get(probe_url, timeout)
        except (urllib.error.URLError, OSError) as exc:
            return _tts_probe_connect_error(probe_url, exc, timeout)
        data, error = _tts_probe_json(status, body, "irodori /health")
        if error:
            return False, error
        if data.get("ok") is not True:
            return False, f"irodori /health ok={data.get('ok')!r}（期望 true）"
        device = data.get("device") or "?"
        return True, f"irodori v4 服务正常（device={device}）"

    if name == "gsv":
        probe_url = url + "/"
        try:
            status, _body = _tts_http_get(probe_url, timeout)
        except (urllib.error.URLError, OSError) as exc:
            return _tts_probe_connect_error(probe_url, exc, timeout)
        return True, f"GSV 服务在（GET / 返回 HTTP {status}；任何 HTTP 响应都算在）"

    return False, f"未知的 TTS 后端：{backend!r}（可选：{' / '.join(TTS_BACKENDS)}）"


# --------------------------------------------------------------------------- #
# 服装下拉的数据源（只读、容错；扫描失败不阻塞设置窗打开）
# --------------------------------------------------------------------------- #
def load_costume_labels(character: Any, outfit_path: str | None = None) -> dict[str, str]:
    """读 ``outfit.json`` 里某个角色的 ``slug → 中文名``（按角色分组）。

    只读、容错：文件缺失 / JSON 坏 / 没有该角色 / 字段类型不对 → 返回 ``{}``
    （下拉回落显示 slug，不抛异常）。参数 ``outfit_path=None`` 时用模块常量
    :data:`OUTFIT_LABELS_PATH`（测试可 monkeypatch 模块常量指向临时文件）。
    """
    raw_path = Path(outfit_path if outfit_path is not None else OUTFIT_LABELS_PATH)
    try:
        path = raw_path if raw_path.is_absolute() else resolve_path(raw_path)
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("[settings] 服装标签文件不存在：%s（下拉回落显示 slug）", raw_path)
        return {}
    except Exception:                                        # noqa: BLE001
        log.warning("[settings] 读取服装标签文件失败：%s（下拉回落显示 slug）", raw_path,
                    exc_info=True)
        return {}
    characters = raw.get("characters") if isinstance(raw, dict) else None
    node = characters.get(str(character)) if isinstance(characters, dict) else None
    costumes = node.get("costumes") if isinstance(node, dict) else None
    if not isinstance(costumes, dict):
        return {}
    return {
        str(slug): str(label)
        for slug, label in costumes.items()
        if isinstance(slug, str) and isinstance(label, str)
    }


def scan_costume_slugs(character: Any, models_dir: Any = None) -> list[str]:
    """列出 ``<models_dir>/<character>/`` 下可换装的服装目录名（slug）。

    直接复用 :func:`pet.modelinfo.list_costumes`，与右键菜单/运行时**同一口径**：
    ``model.json`` 或 ``*.model3.json`` 都算，跟随 symlink/junction；
    避免设置下拉只认 ``model.json`` 而漏掉 model3 服装。
    """
    character = str(character or "").strip()
    if not character:
        return []
    base_value = str(models_dir or "").strip() or str(
        dotted_get(DEFAULTS, "models.models_dir", "") or "")
    try:
        from pet.modelinfo import list_costumes
        return list_costumes(character, base_value)
    except Exception:                                        # noqa: BLE001
        log.warning("[settings] 扫描服装目录失败：models_dir=%r character=%r（下拉为空）",
                    models_dir, character, exc_info=True)
        return []


def costume_options(character: Any, models_dir: Any,
                    outfit_path: str | None = None) -> list[tuple[str, str]]:
    """服装下拉选项：``[(slug, 显示名), ...]``，与右键菜单同源。

    显示名缺失/为空/与 slug 相同都回落 slug；``outfit_path`` 为空时用模块常量。
    """
    character = str(character or "").strip()
    if not character:
        return []
    base_value = str(models_dir or "").strip() or str(
        dotted_get(DEFAULTS, "models.models_dir", "") or "")
    labels_path = str(outfit_path if outfit_path is not None else OUTFIT_LABELS_PATH)
    try:
        from pet.modelinfo import list_costume_entries
        entries = list_costume_entries(character, base_value, labels_path)
    except Exception:                                        # noqa: BLE001
        log.warning("[settings] 读取服装条目失败（回落空列表）：character=%r models_dir=%r",
                    character, models_dir, exc_info=True)
        return []
    options: list[tuple[str, str]] = []
    for entry in entries:
        slug = str(getattr(entry, "slug", "") or "").strip()
        label = str(getattr(entry, "label", "") or "").strip()
        if slug:
            options.append((slug, label if label and label != slug else slug))
    return options


# --------------------------------------------------------------------------- #
# 控件绑定（Field ↔ Qt widget）
# --------------------------------------------------------------------------- #
class _SecretRow(QWidget):
    """api_key 一行：密码框 + 「显示/隐藏」按钮（默认掩码，显式点才回显）。"""

    def __init__(self, field: Field, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.field = field
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.edit = QLineEdit(self)
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText(field.placeholder or "（未设置）")
        self.reveal_button = QPushButton("显示", self)
        self.reveal_button.setProperty("variant", "ghost")
        self.reveal_button.setCheckable(True)
        self.reveal_button.setFixedWidth(64)
        self.reveal_button.toggled.connect(self._on_reveal_toggled)
        row.addWidget(self.edit, 1)
        row.addWidget(self.reveal_button)

    def _on_reveal_toggled(self, checked: bool) -> None:
        self.edit.setEchoMode(QLineEdit.EchoMode.Normal if checked
                              else QLineEdit.EchoMode.Password)
        self.reveal_button.setText("隐藏" if checked else "显示")


class _Binder:
    """一个字段 ↔ 控件的读写器（value() 返回 Python 值；set_value() 写控件）。"""

    def __init__(self, field: Field, widget: QWidget,
                 getter: Callable[[], Any], setter: Callable[[Any], None]) -> None:
        self.field = field
        self.widget = widget
        self._getter = getter
        self._setter = setter

    def value(self) -> Any:
        return self._getter()

    def set_value(self, value: Any) -> None:
        try:
            self._setter(value)
        except Exception:                                       # noqa: BLE001
            log.warning("[settings] 控件回填失败：key=%s value=%r", self.field.key, value,
                        exc_info=True)


def _costume_value(combo: QComboBox) -> str:
    """下拉当前值 = item 的 ``UserRole`` 数据（slug）；无选中项 = 空串。"""
    data = combo.currentData()
    return "" if data is None else str(data)


def _costume_unknown_label(slug: str) -> str:
    return f"{slug}{COSTUME_MISSING_SUFFIX}"


def _add_costume_item(combo: QComboBox, slug: str, label: str, *, missing: bool = False) -> int:
    """加一项：显示 ``label``，数据存 ``slug``；tooltip 同时给出 slug，便于核对配置。"""
    combo.addItem(label, slug)
    index = combo.count() - 1
    if missing:
        tip = (f"配置值 {slug!r} 不在本机扫描到的服装目录里（目录不存在/已改名/模型未下载）。"
               "保留原值，保存时仍写这个 slug；选别的项才会改。")
    else:
        tip = f"{label}（slug={slug}）"
    combo.setItemData(index, tip, Qt.ItemDataRole.ToolTipRole)
    return index


def _populate_costume_combo(combo: QComboBox, options: list[tuple[str, str]],
                            current: Any) -> None:
    """重建下拉：列 ``options``，并尽量选中 ``current``；不在列表则**保留原值**为额外一项。

    ``blockSignals`` 包住重建过程：切角色/改模型根目录触发的重扫不应被当成用户编辑。
    """
    combo.blockSignals(True)
    try:
        combo.clear()
        for slug, label in options:
            _add_costume_item(combo, slug, label)
        target = str(current or "").strip()
        if not target:
            combo.setCurrentIndex(-1)          # 不自动选第一套（避免静默改配置）
            return
        index = combo.findData(target)
        if index < 0:
            index = _add_costume_item(combo, target, _costume_unknown_label(target),
                                      missing=True)
        combo.setCurrentIndex(index)
    finally:
        combo.blockSignals(False)


def _select_costume(combo: QComboBox, value: Any) -> None:
    """把下拉选中到 ``value``；列表里没有就动态补一项保留（兼容手改过的配置值）。"""
    target = "" if value is None else str(value).strip()
    if not target:
        combo.setCurrentIndex(-1)
        return
    index = combo.findData(target)
    if index < 0:
        index = _add_costume_item(combo, target, _costume_unknown_label(target), missing=True)
    combo.setCurrentIndex(index)


def _build_editor(field: Field, *,
                  costume_choices: Optional[list[tuple[str, str]]] = None,
                  ) -> tuple[QWidget, Callable[[], Any], Callable[[Any], None]]:
    """按 kind 造控件，返回 (widget, getter, setter)。"""
    if field.kind == "bool":
        box = QCheckBox(f"{field.label}（需重启）" if field.needs_restart else field.label)
        return box, (lambda: bool(box.isChecked())), (lambda value: box.setChecked(bool(value)))

    if field.kind == "int":
        spin = QSpinBox()
        spin.setRange(int(field.minimum), int(field.maximum))
        spin.setSingleStep(max(1, int(field.step)))
        return (spin,
                (lambda: int(spin.value())),
                (lambda value: spin.setValue(int(float(value or 0)))))

    if field.kind == "float":
        spin = QDoubleSpinBox()
        spin.setRange(float(field.minimum), float(field.maximum))
        spin.setDecimals(int(field.decimals))
        spin.setSingleStep(float(field.step))
        return (spin,
                (lambda: float(spin.value())),
                (lambda value: spin.setValue(float(value or 0.0))))

    if field.kind == "choice":
        combo = QComboBox()
        labels = field.choice_labels if len(field.choice_labels) == len(field.choices) else ()
        for index, choice in enumerate(field.choices):
            display = labels[index] if labels else str(choice)
            combo.addItem(display, str(choice))

        def _set_choice(value: Any) -> None:
            text = str(value if value is not None else "")
            index = combo.findData(text)
            if index < 0:
                index = combo.findText(text)
            if index < 0 and text:
                # 当前磁盘值不在预设选项里（例如手改过 provider）→ 动态补一项，不丢用户配置
                combo.addItem(text, text)
                index = combo.count() - 1
            if index >= 0:
                combo.setCurrentIndex(index)

        def _choice_value() -> str:
            data = combo.currentData()
            return str(data) if data is not None else str(combo.currentText())

        return combo, _choice_value, _set_choice

    if field.kind == "costume":
        # 选项来自 <models_dir>/<active_character>/ 的扫描结果（由 _build_page 现扫现传）；
        # 显示中文名、用户数据存 slug —— 下拉显示名与配置值解耦。
        combo = QComboBox()
        combo.setObjectName("SettingsCostumeCombo")
        combo.setPlaceholderText("（未设置；点开选择服装）")
        _populate_costume_combo(combo, list(costume_choices or []), "")
        return (combo,
                (lambda: _costume_value(combo)),
                (lambda value: _select_costume(combo, value)))

    if field.kind == "secret":
        row = _SecretRow(field)
        return (row,
                (lambda: str(row.edit.text())),
                (lambda value: row.edit.setText("" if value is None else str(value))))

    if field.kind == "multiline":
        editor = QPlainTextEdit()
        editor.setPlaceholderText(field.placeholder)
        editor.setFixedHeight(96)
        return (editor,
                (lambda: str(editor.toPlainText())),
                (lambda value: editor.setPlainText("" if value is None else str(value))))

    if field.kind == "str_list":
        line = QLineEdit()
        line.setPlaceholderText(field.placeholder)
        line.setClearButtonEnabled(True)

        def _parse_list() -> list[str]:
            raw = str(line.text() or "").replace("，", ",")
            return [part.strip() for part in raw.split(",") if part.strip()]

        def _format_list(value: Any) -> None:
            if isinstance(value, (list, tuple)):
                line.setText(", ".join(str(item).strip() for item in value if str(item).strip()))
            else:
                line.setText("" if value is None else str(value))

        return line, _parse_list, _format_list

    # kind == "str"（未知 kind 也回退成单行输入，不让 UI 崩）
    line = QLineEdit()
    line.setPlaceholderText(field.placeholder)
    line.setClearButtonEnabled(True)
    return (line,
            (lambda: str(line.text()).strip()),
            (lambda value: line.setText("" if value is None else str(value))))


# --------------------------------------------------------------------------- #
# 设置窗
# --------------------------------------------------------------------------- #
class SettingsDialog(QDialog):
    """设置窗（非模态）。只读打开配置、只产出 payload；落盘交给 ``on_save`` 接线侧。

    用法::

        dlg = SettingsDialog(cfg, on_save=handler)
        dlg.show()          # 非模态（测试/接线都别用 exec()）

    * 保存成功后关窗；``on_save`` 抛异常（例如事务写盘失败）时**保持打开**并把错误写进
      页脚，原值由接线侧回滚；
    * 自动化/测试可置 ``dlg.skip_discard_prompt = True`` 跳过「有未保存更改」确认框。
    """

    saved = Signal(dict)
    #: TTS「测试连接」后台线程 → UI 线程（dict: ok/detail/backend/endpoint）。
    tts_probe_done = Signal(dict)
    #: TTS 缓存统计/清理后台线程 → UI 线程（dict: count/bytes/cleared）。
    tts_cache_done = Signal(dict)
    #: 「关于」页打开路径请求（测试/接线可监听，默认走 path_opener / QDesktopServices）。
    path_open_requested = Signal(str)

    def __init__(
        self,
        cfg: Any,
        *,
        parent: QWidget | None = None,
        on_save: Optional[Callable[[dict[str, Any]], Any]] = None,
        llm_probe: Optional[Callable[[str, str, str], Any]] = None,
        tts_probe: Optional[Callable[[str, str], Any]] = None,
        path_opener: Optional[Callable[[Path], Any]] = None,
        tts_cache: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsDialog")
        self.setWindowTitle("BandoriPet 设置")
        self.setModal(False)
        self.resize(*WINDOW_SIZE)
        self.setMinimumSize(*MINIMUM_SIZE)

        self.cfg = cfg
        self._on_save = on_save if on_save is not None else log_draft_payload
        self._llm_probe = llm_probe
        self._path_opener = path_opener
        self._cfg_path = getattr(cfg, "path", None)
        #: 打开时的只读快照（key → 值）；保存时用它算 changed
        self._initial: dict[str, Any] = {}
        #: 编辑基线（控件值）；用于「有未保存更改」判定（保存成功后更新）
        self._dirty_baseline: dict[str, Any] = {}
        self._dirty = False
        #: 自动化/测试可置 True，跳过关闭/取消时的「丢弃草稿」确认
        self.skip_discard_prompt = False
        self._binders: dict[str, _Binder] = {}
        self._page_fields: dict[str, list[str]] = {}
        self._fields: dict[str, Field] = {
            field.key: field for page in _IMPLEMENTED_PAGES for field in page.fields
        }
        self.last_errors: list[str] = []
        self.last_payload: Optional[dict[str, Any]] = None
        self._probe_button: Optional[QPushButton] = None
        self._probe_result: Optional[QLabel] = None
        #: TTS「测试连接」：默认走模块级只读探活函数；测试/接线可注入 (backend, endpoint) -> (ok, detail)。
        self._tts_probe = tts_probe
        self._tts_probe_button: Optional[QPushButton] = None
        self._tts_probe_result: Optional[QLabel] = None
        self._tts_probe_running = False
        self._tts_cache = tts_cache
        self._tts_cache_clear_button: Optional[QPushButton] = None
        self._tts_cache_stats_label: Optional[QLabel] = None
        self._tts_cache_busy = False
        self.skip_cache_clear_prompt = False
        self._about_theme_label: Optional[QLabel] = None
        self._status: Optional[QLabel] = None
        #: 服装下拉（唯一一个 kind=costume 字段）；切角色/改模型根目录时就地重扫
        self._costume_combo: Optional[QComboBox] = None
        #: pet.ready 报来的「当前实际服装」。非空时**优先于 config.json**：pet 右键换装
        #: 是先发 pet.ready、后持久化；写盘失败/延迟/崩溃回退时磁盘值可能不是实际服装。
        #: 宠物断线（``note_pet_offline``）时清空，交回磁盘轮询。
        self._runtime_costume = ""
        #: 最近是否收到过 pet 断线事件（pet.ready 到达时清零）。用于避免宠物没连上时
        #: 把「已同步宠物菜单」写成成功态（此时磁盘值只是配置，不代表实际服装）。
        self._pet_offline = False
        #: 外部同步回填控件期间为 True：此时控件信号**不算用户编辑**（不改脏状态）。
        self._syncing_external = False

        for key in self._fields:
            self._initial[key] = self._read_cfg(key)

        self._build_ui()
        self.tts_probe_done.connect(self._on_tts_probe_done)
        self.tts_cache_done.connect(self._on_tts_cache_done)
        self._refresh_tts_cache_stats()
        self._wire_dirty_tracking()
        self._wire_costume_rescan()
        self._wire_tts_autofill()
        self._dirty_baseline = self.field_values()
        self._refresh_dirty()
        # 宠物右键换装/换模型会由 pet 进程直接写 config；设置窗若一直开着，
        # 需要在不脏时同步磁盘最新值，避免“设置显示常服、实际已是新服装”的冲突。
        self._external_timer = QTimer(self)
        self._external_timer.setInterval(1500)
        self._external_timer.timeout.connect(self._sync_from_disk)
        self._external_timer.start()
        log.info(
            "[settings] 设置窗已构造（只读打开）：cfg=%s 实现页=%s（共 %d 页）"
            "字段=%d；保存由 UiBridge 事务写盘，本窗自身不写 config.json",
            self._cfg_path, [page.key for page in _IMPLEMENTED_PAGES], len(PAGES),
            len(self._fields),
        )

    # -- 只读配置快照 ----------------------------------------------------
    def _read_cfg(self, key: str) -> Any:
        fallback = dotted_get(DEFAULTS, key)
        try:
            value = self.cfg.get(key, fallback)
        except Exception:                                        # noqa: BLE001
            log.warning("[settings] 读取配置失败（用默认值）：%s", key, exc_info=True)
            return fallback
        return fallback if value is None else value

    # -- UI 构建 ----------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING["lg"], SPACING["lg"],
                                SPACING["lg"], SPACING["lg"])
        root.setSpacing(SPACING["md"])

        title = QLabel("设置")
        title.setProperty("role", "h1")
        root.addWidget(title)
        subtitle = QLabel(
            "保存会写入 config.json（经 UiBridge 事务写，失败回滚、不部分写）。"
            "标「需重启」的字段重启后生效；本窗不做运行时 apply。"
        )
        subtitle.setProperty("role", "hint")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        body = QHBoxLayout()
        body.setSpacing(SPACING["lg"])
        nav_card = QFrame()
        nav_card.setObjectName("SettingsNavCard")
        nav_card.setProperty("role", "card")
        nav_card.setFixedWidth(NAV_WIDTH)
        nav_layout = QVBoxLayout(nav_card)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(SPACING["sm"])
        nav_title = QLabel("导航")
        nav_title.setProperty("role", "h3")
        nav_layout.addWidget(nav_title)
        self.pages = QListWidget()
        self.pages.setObjectName("SettingsPages")
        self.pages.setFrameShape(QFrame.Shape.NoFrame)
        for page in PAGES:
            label = page.title if page.implemented else f"{page.title}（批次 B）"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, page.key)
            if not page.implemented:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip("本批只做 3 页（角色与模型 / LLM / 语音）；剩下 3 页在批次 B。")
            self.pages.addItem(item)
        nav_layout.addWidget(self.pages, 1)
        nav_hint = QLabel("保存后需重启的字段会明确提示")
        nav_hint.setProperty("role", "caption")
        nav_hint.setWordWrap(True)
        nav_layout.addWidget(nav_hint)

        self.stack = QStackedWidget()
        for page in PAGES:
            self.stack.addWidget(self._build_page(page))
        body.addWidget(nav_card)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING["sm"])
        self._status = QLabel(CLEAN_TEXT)
        self._status.setObjectName("SettingsStatus")
        self._status.setProperty("role", "hint")
        self._status.setWordWrap(True)
        self.reset_button = QPushButton("恢复本页默认")
        self.reset_button.setProperty("variant", "ghost")
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setProperty("variant", "ghost")
        self.save_button = QPushButton("保存")
        self.save_button.setObjectName("SettingsSave")
        self.save_button.setProperty("variant", "primary")
        self.save_button.setDefault(True)
        footer.addWidget(self._status, 1)
        footer.addWidget(self.reset_button)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.save_button)
        root.addLayout(footer)

        self.pages.currentRowChanged.connect(self._on_page_changed)
        self.reset_button.clicked.connect(self.reset_current_page)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.save)
        self.pages.setCurrentRow(0)

    def _build_page(self, page: Page) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(0, 0, 0, 0)          # 内边距来自 tokens 的 card QSS
        outer.setSpacing(SPACING["md"])

        if not page.implemented:
            title = QLabel(page.title)
            title.setProperty("role", "empty-title")
            body = QLabel(
                f"「{page.title}」计划在批次 B 实现（{page.note}）。\n\n"
                "本批（M5 批次 A 第一批切片）只做 3 页：角色与模型 / LLM / 语音。\n"
                "缺口总表与顺序见 docs/progress-S6.md §8.15.2 / §8.16。"
            )
            body.setProperty("role", "empty-body")
            body.setWordWrap(True)
            body.setAlignment(Qt.AlignmentFlag.AlignCenter)
            outer.addStretch(1)
            outer.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)
            outer.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
            outer.addStretch(1)
            return card

        if page.key == "about":
            return self._build_about_page(card, outer, page)

        title = QLabel(page.title)
        title.setProperty("role", "h2")
        outer.addWidget(title)
        note = QLabel(f"本页字段（{page.note}）。标「（需重启）」的字段 v1 只在启动时读取一次；"
                      "保存写入 config.json，重启后生效。")
        note.setProperty("role", "hint")
        note.setWordWrap(True)
        outer.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        form = QFormLayout(host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(SPACING["sm"])
        form.setHorizontalSpacing(SPACING["md"])
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        current_section = ""
        for field in page.fields:
            if field.section and field.section != current_section:
                current_section = field.section
                section = QLabel(current_section)
                section.setProperty("role", "h3")
                form.addRow(section)
            if field.kind == "costume":
                # 服装下拉的选项来自「当前配置的模型根目录 + 角色」的现扫结果
                choices = costume_options(self._initial.get("models.active_character"),
                                          self._initial.get("models.models_dir"))
                editor, getter, setter = _build_editor(field, costume_choices=choices)
                self._costume_combo = editor                    # type: ignore[assignment]
                # 让「下拉到底扫到几套」可复核：用户报「少了几套」时，先看这条日志与 tooltip
                log.info("[settings] 服装下拉初始化：character=%r models_dir=%r 选项=%d",
                         self._initial.get("models.active_character"),
                         self._initial.get("models.models_dir"), len(choices))
            else:
                editor, getter, setter = _build_editor(field)
            binder = _Binder(field, editor, getter, setter)
            self._binders[field.key] = binder
            self._page_fields.setdefault(page.key, []).append(field.key)
            tooltip = field.help + (("\n⏳ " + field.pending) if field.pending else "")
            label_text = f"{field.label}（需重启）" if field.needs_restart else field.label
            if field.kind == "bool":
                editor.setToolTip(tooltip)
                form.addRow(editor)
            else:
                label = QLabel(label_text)
                label.setWordWrap(True)
                label.setToolTip(tooltip)
                if field.kind == "secret":
                    editor.setToolTip(tooltip)
                form.addRow(label, editor)
                if field.pending:
                    hint = QLabel("⏳ " + field.pending)
                    hint.setProperty("role", "hint")
                    hint.setWordWrap(True)
                    form.addRow("", hint)
            binder.set_value(self._initial[field.key])
            if field.kind == "costume":
                self._refresh_costume_tooltip()
            if field.key == "tts.style_caption":
                # 「测试连接」紧挨 TTS 引擎/地址/风格三个字段；只探活，不加载模型、不启动服务。
                form.addRow(self._build_tts_probe_row())
            if field.key == "voice.cache.retention_days":
                form.addRow(self._build_tts_cache_row())
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        if page.key == "llm":
            outer.addWidget(self._build_probe_row())
        return card

    def _about_snapshot(self) -> dict[str, str]:
        """收集「关于」页的只读版本与路径摘要（全部只读，不写盘/不联网）。"""
        try:
            from shared.version import __version__ as app_version
        except Exception:                                          # noqa: BLE001
            app_version = "1.2.0"
        root_dir = app_root()
        cfg_raw = self._cfg_path if self._cfg_path else default_config_path()
        cfg_file = Path(str(cfg_raw))
        log_dir = root_dir / "_data" / "logs"
        models_dir = str(self._read_cfg("models.models_dir") or "")
        characters_dir = str(self._read_cfg("models.characters_dir") or "")
        character = str(self._read_cfg("models.active_character") or "mashiro")
        costume = str(self._read_cfg("models.active_costume") or "")
        tts_backend = str(self._read_cfg("tts.backend") or "irodori-v5")
        tts_endpoint = str(self._read_cfg("tts.endpoint") or "")
        return {
            "version": f"v{app_version}",
            "theme": f"{resolve_theme(self.cfg)}（配置：{self._read_cfg('ui.theme')}）",
            "character": f"{character} / {costume or '（未选服装）'}",
            "tts": f"{tts_backend} · {tts_endpoint or '（默认地址）'}",
            "config_path": str(cfg_file),
            "config_dir": str(cfg_file.parent),
            "app_root": str(root_dir),
            "log_dir": str(log_dir),
            "models_dir": str(resolve_path(models_dir)) if models_dir else str(root_dir),
            "characters_dir": str(resolve_path(characters_dir)) if characters_dir else str(root_dir),
        }

    def _build_about_page(self, card: QFrame, outer: QVBoxLayout, page: Page) -> QWidget:
        """构造「关于」页：只读展示版本、路径信息与打开目录/复制摘要契约。"""
        info = self._about_snapshot()
        title = QLabel(page.title)
        title.setProperty("role", "h2")
        outer.addWidget(title)
        note = QLabel("本页展示当前版本、主题与关键目录（只读信息，不含运行日志）。")
        note.setProperty("role", "hint")
        note.setWordWrap(True)
        outer.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SPACING["md"])

        def _make_info_card(heading: str, rows: list[tuple[str, str]],
                            *, track_theme: bool = False) -> QFrame:
            box = QFrame()
            box.setProperty("role", "card")
            box.setProperty("tone", "muted")
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(SPACING["md"], SPACING["md"],
                                          SPACING["md"], SPACING["md"])
            box_layout.setSpacing(SPACING["sm"])
            h = QLabel(heading)
            h.setProperty("role", "h3")
            box_layout.addWidget(h)
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            form.setVerticalSpacing(SPACING["xs"])
            form.setHorizontalSpacing(SPACING["md"])
            form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for label_text, value_text in rows:
                k_label = QLabel(label_text)
                k_label.setProperty("role", "hint")
                v_label = QLabel(value_text)
                v_label.setObjectName(
                    "SettingsAboutTheme" if (track_theme and label_text == "当前主题") else "")
                v_label.setWordWrap(True)
                v_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                if track_theme and label_text == "当前主题":
                    self._about_theme_label = v_label
                form.addRow(k_label, v_label)
            box_layout.addLayout(form)
            return box

        col.addWidget(_make_info_card("运行概况", [
            ("应用版本", info["version"]),
            ("当前主题", info["theme"]),
            ("角色与服装", info["character"]),
            ("TTS 引擎", info["tts"]),
        ], track_theme=True))

        col.addWidget(_make_info_card("目录与文件", [
            ("配置文件", info["config_path"]),
            ("应用根目录", info["app_root"]),
            ("日志目录", info["log_dir"]),
            ("模型目录", info["models_dir"]),
            ("角色目录", info["characters_dir"]),
        ]))

        actions = QHBoxLayout()
        actions.setSpacing(SPACING["sm"])
        self.about_copy_button = QPushButton("复制路径信息")
        self.about_copy_button.setObjectName("SettingsAboutCopy")
        self.about_copy_button.setProperty("variant", "ghost")
        self.about_open_config_button = QPushButton("打开配置目录")
        self.about_open_config_button.setObjectName("SettingsAboutOpenConfig")
        self.about_open_config_button.setProperty("variant", "ghost")
        self.about_open_logs_button = QPushButton("打开日志目录")
        self.about_open_logs_button.setObjectName("SettingsAboutOpenLogs")
        self.about_open_logs_button.setProperty("variant", "ghost")
        self.about_copy_button.clicked.connect(self._copy_about_info)
        self.about_open_config_button.clicked.connect(
            lambda: self._open_about_path(Path(info["config_dir"]), "配置目录"))
        self.about_open_logs_button.clicked.connect(
            lambda: self._open_about_path(Path(info["log_dir"]), "日志目录"))
        actions.addWidget(self.about_copy_button)
        actions.addWidget(self.about_open_config_button)
        actions.addWidget(self.about_open_logs_button)
        actions.addStretch(1)
        col.addLayout(actions)
        col.addStretch(1)

        scroll.setWidget(host)
        outer.addWidget(scroll, 1)
        return card

    def _copy_about_info(self) -> None:
        info = self._about_snapshot()
        lines = [
            f"BandoriPet {info['version']}",
            f"主题: {info['theme']}",
            f"角色/服装: {info['character']}",
            f"TTS: {info['tts']}",
            f"配置文件: {info['config_path']}",
            f"日志目录: {info['log_dir']}",
            f"模型目录: {info['models_dir']}",
            f"角色目录: {info['characters_dir']}",
        ]
        summary = "\n".join(lines)
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(summary)
        except Exception:                                          # noqa: BLE001
            log.debug("[settings] 复制关于信息到剪贴板失败（忽略）", exc_info=True)
        self.set_status("已复制版本与路径信息", tone="success")

    def _open_about_path(self, target: Path, label: str) -> None:
        target_str = str(target)
        self.path_open_requested.emit(target_str)
        if callable(self._path_opener):
            try:
                self._path_opener(target)
                self.set_status(f"已请求打开{label}：{target_str}", tone="success")
            except Exception as exc:                             # noqa: BLE001
                self.set_status(f"打开{label}失败：{exc}", error=True)
            return
        if not target.exists():
            self.set_status(f"{label}尚不存在：{target_str}", tone="warning")
            return
        ok = QDesktopServices.openUrl(QUrl.fromLocalFile(target_str))
        if ok:
            self.set_status(f"已打开{label}：{target_str}", tone="success")
        else:
            self.set_status(f"无法打开{label}：{target_str}", error=True)

    def apply_theme(self, theme: str | None = None) -> None:
        """主题切换后刷新「关于」页主题文本与状态标签属性样式。"""
        if self._about_theme_label is not None:
            resolved = theme if theme is not None else resolve_theme(self.cfg)
            self._about_theme_label.setText(
                f"{resolved}（配置：{self._read_cfg('ui.theme')}）")
        for label in (self._status, self._tts_probe_result, self._probe_result):
            if label is not None:
                self._set_label_tone(label, str(label.property("tone") or ""))
        self.update()

    def _build_probe_row(self) -> QWidget:
        """LLM 连通性「测试连接…」——**只留接口**：本批不联网、不在 UI 线程跑真 probe。"""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        self._probe_button = QPushButton("测试连接…")
        self._probe_button.setObjectName("SettingsProbe")
        self._probe_button.setProperty("variant", "ghost")
        enabled = callable(self._llm_probe)
        self._probe_button.setEnabled(enabled)
        self._probe_button.setToolTip(
            "接线任务注入 probe（复用 tools/set_llm.py::_probe；需 QThread 包装，避免 UI 线程联网）"
            if not enabled else "用注入的 probe 做一次最小代价连通性校验（注入方负责非阻塞）")
        self._probe_result = QLabel(
            "未接线（接口已留）：接线任务注入 tools/set_llm.py::_probe 的**非阻塞**包装"
            if not enabled else "")
        self._probe_result.setProperty("role", "hint")
        self._probe_result.setWordWrap(True)
        self._probe_button.clicked.connect(self._on_probe_clicked)
        row.addWidget(self._probe_button)
        row.addWidget(self._probe_result, 1)
        return holder

    def _build_tts_probe_row(self) -> QWidget:
        """TTS「测试连接」按钮 + 结果标签（后台线程探活；默认实现已接线，不弹窗）。"""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        self._tts_probe_button = QPushButton("测试连接")
        self._tts_probe_button.setObjectName("SettingsTtsProbe")
        self._tts_probe_button.setProperty("variant", "ghost")
        self._tts_probe_button.setToolTip(
            "只做探活，不加载模型、不启动任何服务：irodori-v5/irodori 请求 GET {endpoint}/health，"
            "gsv 请求 GET {endpoint}/；后台线程执行，超时约 2.5 秒，结果显示在按钮旁。")
        self._tts_probe_result = QLabel("")
        self._tts_probe_result.setProperty("role", "hint")
        self._tts_probe_result.setWordWrap(True)
        self._tts_probe_button.clicked.connect(self._on_tts_probe_clicked)
        row.addWidget(self._tts_probe_button)
        row.addWidget(self._tts_probe_result, 1)
        return holder

    def _build_tts_cache_row(self) -> QWidget:
        """语音缓存统计 + 「清除语音缓存」按钮（后台线程读写，不阻塞 UI）。"""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        self._tts_cache_clear_button = QPushButton("清除语音缓存")
        self._tts_cache_clear_button.setObjectName("SettingsTtsCacheClear")
        self._tts_cache_clear_button.setProperty("variant", "ghost")
        self._tts_cache_clear_button.setToolTip(
            "清空 data/tts_cache/ 下已缓存的合成语音与索引（需二次确认）；"
            "清除后重播对应消息会重新合成。")
        self._tts_cache_stats_label = QLabel("缓存统计中…")
        self._tts_cache_stats_label.setProperty("role", "hint")
        self._tts_cache_stats_label.setObjectName("SettingsTtsCacheStats")
        self._tts_cache_stats_label.setWordWrap(True)
        self._tts_cache_clear_button.clicked.connect(self._on_tts_cache_clear_clicked)
        row.addWidget(self._tts_cache_clear_button)
        row.addWidget(self._tts_cache_stats_label, 1)
        return holder

    # -- 页切换 ----------------------------------------------------------
    def _on_page_changed(self, row: int) -> None:
        if not (0 <= row < len(PAGES)):
            return
        page = PAGES[row]
        if not page.implemented:
            return
        self.stack.setCurrentIndex(row)
        log.debug("[settings] 切页：%s（%s）", page.key, page.title)

    def current_page_key(self) -> str:
        """当前选中页的 key（占位页不会成为当前页）。"""
        row = self.pages.currentRow() if hasattr(self, "pages") else 0
        if 0 <= row < len(PAGES):
            return PAGES[row].key
        return PAGES[0].key

    def select_page(self, key: str) -> bool:
        """切到指定页（占位页返回 False 并提示；测试/接线可用）。"""
        for row, page in enumerate(PAGES):
            if page.key != key:
                continue
            if not page.implemented:
                self.set_status(f"「{page.title}」计划批次 B 实现（本批只做 3 页）", error=True)
                return False
            self.pages.setCurrentRow(row)
            return True
        log.warning("[settings] select_page：未知页 %r", key)
        return False

    # -- 字段读写（测试/接线用的公开 API）---------------------------------
    @staticmethod
    def implemented_page_keys() -> list[str]:
        return [page.key for page in _IMPLEMENTED_PAGES]

    @staticmethod
    def all_page_keys() -> list[str]:
        return [page.key for page in PAGES]

    @staticmethod
    def schema_keys() -> list[str]:
        return [field.key for page in _IMPLEMENTED_PAGES for field in page.fields]

    def field_value(self, key: str) -> Any:
        return self._binders[key].value()

    def set_field_value(self, key: str, value: Any) -> None:
        self._binders[key].set_value(value)

    def field_widget(self, key: str) -> QWidget:
        return self._binders[key].widget

    def field_values(self) -> dict[str, Any]:
        return {key: binder.value() for key, binder in self._binders.items()}

    def initial_values(self) -> dict[str, Any]:
        """打开时的只读快照（key → 值）。"""
        return dict(self._initial)

    # -- 脏状态（页脚：有未保存更改）--------------------------------------
    def _wire_dirty_tracking(self) -> None:
        """把每个字段控件的编辑信号接到脏状态刷新（初始回填在连接之前完成）。"""
        for key, binder in self._binders.items():
            widget = binder.widget
            kind = binder.field.kind
            try:
                if kind == "secret":
                    widget.edit.textChanged.connect(self._on_edited)
                elif kind == "bool":
                    widget.toggled.connect(self._on_edited)
                elif kind in ("int", "float"):
                    widget.valueChanged.connect(self._on_edited)
                elif kind == "choice":
                    widget.currentTextChanged.connect(self._on_edited)
                elif kind == "costume":
                    # 用 index 而不是 text：outfit.json 允许同角色两套同名标签（如 aya「联动」）
                    widget.currentIndexChanged.connect(self._on_edited)
                elif kind == "multiline":
                    widget.textChanged.connect(self._on_edited)
                else:
                    widget.textChanged.connect(self._on_edited)
            except Exception:                                    # noqa: BLE001
                log.warning("[settings] 脏状态监听接线失败：key=%s", key, exc_info=True)

    def _on_edited(self, *_args: Any) -> None:
        # 外部同步（磁盘/pet.ready）回填控件时也会发 currentIndexChanged/textChanged；
        # 那不是用户编辑，不能把刚同步好的状态又标成“有未保存更改”。
        if self._syncing_external:
            return
        self._refresh_dirty()

    # -- 服装下拉：数据来源 / 切角色后重扫 ---------------------------------
    def _costume_tooltip(self, character: Any, models_dir: Any, count: int) -> str:
        base = str(models_dir or "").strip() or str(
            dotted_get(DEFAULTS, "models.models_dir", "") or "")
        char = str(character or "").strip() or "（未设置角色）"
        source = f"{base}/{char}/"
        if count <= 0:
            return (f"未在 {source} 找到带 model.json 的服装目录（目录不存在 / 为空 / 扫描失败）"
                    "→ 下拉为空；当前值会保留，不阻塞打开与保存。")
        return (f"数据来源：{source}（{count} 套带 model.json 的目录）。显示名来自 "
                f"{OUTFIT_LABELS_PATH}，缺失回落 slug；当前值不在列表时保留原值并标注。")

    def _refresh_costume_tooltip(self) -> None:
        combo = self._costume_combo
        if combo is None:
            return
        character = self._current_field_or_initial("models.active_character")
        models_dir = self._current_field_or_initial("models.models_dir")
        # 只数「本机扫描到的」选项（末尾可能有一个保留当前值的额外项）
        options = costume_options(character, models_dir)
        combo.setToolTip(self._costume_tooltip(character, models_dir, len(options)))

    def _current_field_or_initial(self, key: str) -> Any:
        binder = self._binders.get(key)
        if binder is not None:
            try:
                return binder.value()
            except Exception:                                # noqa: BLE001
                pass
        return self._initial.get(key)

    def _reload_costume_options(self, *_args: Any) -> None:
        """切角色 / 改模型根目录后重扫服装下拉：保留当前值（不在新列表则标注保留）。"""
        combo = self._costume_combo
        if combo is None:
            return
        current = _costume_value(combo)
        character = self._current_field_or_initial("models.active_character")
        models_dir = self._current_field_or_initial("models.models_dir")
        options = costume_options(character, models_dir)
        _populate_costume_combo(combo, options, current)
        combo.setToolTip(self._costume_tooltip(character, models_dir, len(options)))
        log.debug("[settings] 重扫服装下拉：character=%r models_dir=%r 选项=%d 保留当前=%r",
                  character, models_dir, len(options), current)

    def _wire_costume_rescan(self) -> None:
        """角色 / 模型根目录一改就重扫服装列表（重扫本身不改服装值）。"""
        for key in ("models.active_character", "models.models_dir"):
            binder = self._binders.get(key)
            widget = getattr(binder, "widget", None)
            signal = getattr(widget, "textChanged", None)
            if signal is None:
                continue
            try:
                signal.connect(self._reload_costume_options)
            except Exception:                                # noqa: BLE001
                log.warning("[settings] 服装下拉重扫接线失败：key=%s", key, exc_info=True)

    def _wire_tts_autofill(self) -> None:
        """TTS 引擎切换 → 地址为空或仍是任一后端默认地址时，自动填该后端默认地址。"""
        binder = self._binders.get("tts.backend")
        widget = getattr(binder, "widget", None)
        if not isinstance(widget, QComboBox):
            return
        try:
            widget.currentIndexChanged.connect(self._on_tts_backend_changed)
        except Exception:                                    # noqa: BLE001
            log.warning("[settings] TTS 地址自动填接线失败", exc_info=True)

    def _on_tts_backend_changed(self, *_args: Any) -> None:
        """切后端时只改「空地址/任一后端默认地址」，用户手填的自定义地址绝不覆盖。"""
        if self._syncing_external:
            return
        backend = str(self._current_field_or_initial("tts.backend") or "").strip().lower()
        default = TTS_BACKEND_DEFAULT_ENDPOINTS.get(backend)
        if not default:
            return
        endpoint_binder = self._binders.get("tts.endpoint")
        if endpoint_binder is None:
            return
        current = str(endpoint_binder.value() or "").strip()
        known_defaults = {
            value.rstrip("/") for value in TTS_BACKEND_DEFAULT_ENDPOINTS.values()
        }
        if current and current.rstrip("/") not in known_defaults:
            return                                          # 用户自定义地址：保留
        if current.rstrip("/") == default.rstrip("/"):
            return
        endpoint_binder.set_value(default)
        log.info("[settings] 切换 TTS 引擎 → 自动填服务地址：backend=%s endpoint=%s",
                 backend, default)

    def _has_unsaved_changes(self) -> bool:
        """控件当前值是否与「编辑基线」不同（基线 = 打开时/上次保存成功的控件值）。"""
        baseline = self._dirty_baseline
        if not baseline:
            return False
        current = self.field_values()
        return any(current.get(key) != value for key, value in baseline.items())

    def _refresh_dirty(self) -> None:
        """刷新页脚提示：有改动 → 「有未保存更改」（warning 色）；无改动 → 清空提示。"""
        if self._status is None:                                 # 构造早期信号（防御）
            return
        self._dirty = self._has_unsaved_changes()
        if self._dirty:
            self.set_status(DIRTY_TEXT, tone="warning")
        else:
            self.set_status(CLEAN_TEXT)

    def _apply_external_updates(self, updates: Mapping[str, Any], *,
                                status: str = "") -> bool:
        """把外部（宠物菜单写盘 / pet.ready 实际服装）变更回填到控件。

        * 窗口不可见 → 不回填（下次打开重新读）；
        * **有未保存草稿 → 绝不覆盖**，只把页脚改成警告（用户自己的编辑优先）；
        * 回填期间 ``_syncing_external=True``：控件信号不算用户编辑，避免刚同步完就变脏；
        * 回填成功后同步 ``_initial`` / ``_dirty_baseline``（保存时的 changed 基线）。

        返回 True = 已回填；False = 未回填（不可见/有草稿/无有效键）。
        """
        if not self.isVisible():
            return False
        updates = {str(key): value for key, value in dict(updates).items()
                   if str(key) in self._binders}
        if not updates:
            return False
        if self._has_unsaved_changes():
            self.set_status(
                "检测到宠物菜单已更改；当前有未保存草稿，不会自动覆盖，"
                "请先取消/保存后重开设置。",
                tone="warning",
            )
            return False
        self._syncing_external = True
        try:
            for key, value in updates.items():
                self.set_field_value(key, value)
        except Exception:                                        # noqa: BLE001
            log.warning("[settings] 外部配置回填失败（忽略）：keys=%s", sorted(updates),
                        exc_info=True)
            return False
        finally:
            self._syncing_external = False
        self._initial.update(updates)
        if any(key in updates for key in
               ("models.active_costume", "models.active_character", "models.models_dir")):
            self._reload_costume_options()
        self._dirty_baseline = self.field_values()
        self._refresh_dirty()
        if status:
            self.set_status(status, tone="success")
        return True

    def _sync_from_disk(self) -> None:
        """设置窗可见且无未保存改动时，同步 pet 菜单写入磁盘的最新配置。

        场景：设置窗打开后，用户右键桌宠换装 → pet 进程写 config.json。
        旧实现仍显示打开时的快照，用户会误以为设置值才是当前服装。
        这里只读 ConfigManager（不写），不覆盖用户正在编辑的草稿。

        **注意**：``models.active_costume`` 在 pet 在线时以 ``pet.ready`` 报来的实际
        服装为准（见 :meth:`note_runtime_costume`）——pet 是「先发 ready、后写盘」，
        写盘失败/延迟或崩溃回退时磁盘值会短暂落后。所以有 ``_runtime_costume`` 时
        不把磁盘的 costume 回填（其余键照常同步）。
        """
        if not self.isVisible() or not self._cfg_path:
            return
        try:
            fresh = ConfigManager(str(self._cfg_path))
            current = {key: fresh.get(key, DEFAULTS.get(key)) for key in self._fields}
        except Exception:                                        # noqa: BLE001
            log.debug("[settings] 外部配置同步读取失败（忽略）", exc_info=True)
            return
        external = {key: value for key, value in current.items()
                    if value != self._initial.get(key)}
        if self._runtime_costume and "models.active_costume" in external:
            # pet.ready 已确认实际服装；磁盘的旧值可能只是还没写/写失败，不能覆盖实际值。
            external.pop("models.active_costume", None)
        if not external:
            return
        if self._has_unsaved_changes():
            self.set_status(
                "检测到宠物菜单已更改；当前有未保存草稿，不会自动覆盖，"
                "请先取消/保存后重开设置。",
                tone="warning",
            )
            return
        if not self._apply_external_updates(
                external, status=("已同步 config.json 最新值（宠物未连接，实际服装待恢复后确认）"
                                  if self._pet_offline
                                  else "已同步宠物菜单中的最新配置")):
            return
        if self._pet_offline:
            self.set_status(
                "已同步 config.json 最新值；宠物进程未连接，实际服装以恢复后的 pet.ready 为准。",
                tone="warning",
            )
        log.info("[settings] 已同步外部配置变更：%s", sorted(external))

    def note_runtime_costume(self, costume: str, *, source: str = "pet") -> bool:
        """``pet.ready`` 报来的**实际服装** → 设置窗（可见且干净时）刷新下拉与提示。

        为什么不能只依赖 ``config.json``：pet 右键换装走自己的 ``_switch_costume``，
        成功后才 ``ConfigManager().set("models.active_costume", …)``；若写盘失败、写盘
        慢于 ``pet.ready``，或者换装后画面不稳定触发回退，磁盘值都可能不是用户眼前
        实际加载的服装。``pet.ready`` 里的 ``model_path`` 才是当前真实模型。

        行为：
        * 记录 ``_runtime_costume``：在宠物在线期间它压过磁盘值（``_sync_from_disk``
          不会把下拉改回旧值）；
        * 无草稿 → 选中下拉里的该服装（列表里没有就动态补一项并标注），页脚提示
          「已同步宠物当前服装」；
        * 有未保存草稿 → 只警告、不覆盖（用户编辑优先）。

        返回 True = 已确认/已回填；False = 未处理（空值/窗口不可见/有草稿）。
        """
        name = str(costume or "").strip()
        if not name or not self.isVisible():
            return False
        was_offline = self._pet_offline
        self._runtime_costume = name
        self._pet_offline = False
        combo = self._costume_combo
        previous = _costume_value(combo) if combo is not None else ""
        if (combo is not None and previous == name
                and str(self._initial.get("models.active_costume") or "") == name):
            if was_offline:                                  # 恢复在线：撤掉断线警告
                self.set_status(f"宠物已恢复：当前服装 {name}", tone="success")
                log.info("[settings] 宠物恢复在线（服装未变：%r），已撤掉断线警告", name)
            return True                                       # 已经是这个值：不重复提示
        if not self._apply_external_updates({"models.active_costume": name}):
            return False
        label = name
        if combo is not None:
            index = combo.findData(name)
            if index >= 0:
                label = str(combo.itemText(index))
        self.set_status(f"已同步宠物当前服装：{label}（slug={name}）", tone="success")
        log.info("[settings] pet.ready 实际服装已同步到设置窗：%r（source=%s）",
                 name, source or "-")
        return True

    def note_pet_offline(self, reason: str = "") -> None:
        """宠物进程断开/崩溃 → 交回磁盘口径，并撤掉页脚的「已保存/已同步」成功态。

        换装失败的常见现场就是 pet 渲染层崩溃（0xC0000005）：此时设置窗若还显示
        「已同步…」，用户会以为新服装已经生效。这里改成明确警告；宠物 watchdog
        重启后收到新的 ``pet.ready``，会自动按**实际加载的服装**再刷新一次。
        """
        self._runtime_costume = ""
        self._pet_offline = True
        if not self.isVisible() or self._status is None:
            return
        text = str(self._status.text() or "")
        tone = str(self._status.property("tone") or "")
        if tone != "success" and "已同步" not in text and "已保存" not in text:
            return
        self.set_status(
            "宠物进程已断开：刚才的换装可能没有生效；宠物恢复后会自动按实际服装刷新。",
            tone="warning",
        )
        log.warning("[settings] 宠物进程断开（%s）→ 设置窗成功态提示已改为警告",
                    reason or "-")

    # -- 草稿：收集 → 校验 → payload --------------------------------------
    def collect_values(self) -> tuple[dict[str, Any], list[str]]:
        """读所有控件 → 规范化（密钥清洗）→ 校验。返回 (values, errors)；errors 非空 = 不提交。"""
        values: dict[str, Any] = {}
        errors: list[str] = []
        for key, binder in self._binders.items():
            try:
                value = binder.value()
            except Exception as exc:                             # noqa: BLE001
                errors.append(f"{key}：读取控件失败（{exc}）")
                continue
            if binder.field.kind == "secret":
                value = clean_secret(value)
            values[key] = value
        errors.extend(validate_values(values))
        return values, errors

    def build_payload(self, values: Mapping[str, Any]) -> dict[str, Any]:
        changed = {key: value for key, value in values.items()
                   if value != self._initial.get(key)}
        needs_restart = [key for key in changed
                         if self._fields[key].needs_restart]
        return {
            "k": "settings_save",
            "version": 1,
            "source": "host.ui.settings",
            "draft_only": True,
            "changed": changed,
            "values": dict(values),
            "needs_restart": needs_restart,
            "pages": [page.key for page in _IMPLEMENTED_PAGES],
        }

    def save(self) -> bool:
        """校验并提交：调 ``on_save``（接线侧事务落盘）+ 发 ``saved`` 信号；本窗不写盘。

        成功 → 更新脏状态基线并关窗；``on_save`` 抛异常（写盘失败/回滚）→ 保持打开并把
        错误写到页脚（原值由接线侧恢复）。
        """
        values, errors = self.collect_values()
        self.last_errors = list(errors)
        if errors:
            summary = "；".join(errors[:6])
            if len(errors) > 6:
                summary += f"（共 {len(errors)} 项）"
            self.set_status("校验未通过：" + summary, error=True)
            log.warning("[settings] 校验未通过，草稿未提交（%d 项）：%s", len(errors), "；".join(errors))
            return False
        payload = self.build_payload(values)
        if not payload["changed"]:
            self.last_payload = payload
            self.set_status("没有改动（回调未触发；可继续编辑或点「取消」）")
            log.info("[settings] 保存：无变更 → 回调未触发（不写 config.json）")
            return False
        self.last_payload = payload
        log.info("[settings] 保存：changed=%s needs_restart=%s；落盘由 on_save 接线侧事务完成",
                 sorted(payload["changed"]), payload["needs_restart"])
        if callable(self._on_save):
            try:
                result = self._on_save(payload)
            except Exception as exc:                             # noqa: BLE001
                log.exception("[settings] on_save 回调失败（写盘失败/已回滚；设置窗保持打开）")
                self.set_status(f"保存失败：{exc}（已回滚，原值保留）", error=True)
                return False
            if result is False:
                # 接线侧（UiBridge.on_settings_saved）已把具体错误写进聊天窗/日志；
                # 这里保持设置窗打开，用户可修正后重试，原值已由接线侧回滚。
                log.warning("[settings] on_save 返回 False（写盘失败/已回滚）→ 设置窗保持打开")
                self.set_status("保存失败：写入未完成（已回滚，原值保留）", error=True)
                return False
        self._dirty_baseline = self.field_values()
        self._dirty = False
        self.saved.emit(payload)
        self.set_status(f"已保存（{len(payload['changed'])} 项变更）；设置窗关闭")
        self.accept()
        return True

    # -- 恢复默认 / 状态 ---------------------------------------------------
    def reset_current_page(self) -> None:
        """把当前页控件恢复成 shared.config.DEFAULTS 的值（仍需点「保存」才写盘）。"""
        page_key = self.current_page_key()
        page = _PAGE_BY_KEY.get(page_key)
        if page is None or not page.implemented:
            self.set_status("本页未实现，没有可恢复的字段", error=True)
            return
        keys = self._page_fields.get(page_key, [])
        if not keys:
            self.set_status(f"「{page.title}」页为只读信息，无需恢复默认")
            return
        for key in keys:
            self._binders[key].set_value(dotted_get(DEFAULTS, key))
        if page_key == "character" and self._costume_combo is not None:
            # 角色/模型根目录可能刚被重置 → 选项已随 textChanged 重扫；同步 tooltip
            self._refresh_costume_tooltip()
        self._refresh_dirty()
        tail = DIRTY_TEXT if self._dirty else CLEAN_TEXT
        self.set_status(f"已恢复「{page.title}」默认值（{tail}；点「保存」才写盘）",
                        tone="warning" if self._dirty else "")
        log.info("[settings] 恢复本页默认值：page=%s keys=%s",
                 page_key, self._page_fields.get(page_key, []))

    def set_status(self, text: str, *, error: bool = False, tone: str = "") -> None:
        """页脚状态：颜色由 ``tone`` / ``error`` 走 tokens 全局 QSS（不写内联样式）。"""
        label = self._status
        if label is None:
            return
        label.setText(str(text))
        self._set_label_tone(label, "error" if error else tone)

    @staticmethod
    def _set_label_tone(label: QLabel, tone: str) -> None:
        """改 QSS 动态属性 ``tone`` 后重新 polish（等价于换 class，不写局部样式表）。"""
        label.setProperty("tone", tone or "")
        style = label.style()
        if style is not None:
            style.unpolish(label)
            style.polish(label)
        label.update()

    # -- 连通性测试（注入式；默认未接线）-----------------------------------
    def _on_probe_clicked(self) -> None:
        if not callable(self._llm_probe):
            return
        base_url = str(self.field_value("brain.base_url") or "")
        api_key = clean_secret(self.field_value("brain.api_key"))
        model = str(self.field_value("brain.model") or "")
        result_label = self._probe_result
        if result_label is not None:
            result_label.setText("测试中…")
            self._set_label_tone(result_label, "")
        try:
            result = self._llm_probe(base_url, api_key, model)
        except Exception as exc:                                 # noqa: BLE001
            log.warning("[settings] LLM 连通性 probe 抛异常：%r", exc)
            if result_label is not None:
                result_label.setText(f"FAIL：{type(exc).__name__}: {exc}")
                self._set_label_tone(result_label, "error")
            return
        if isinstance(result, tuple) and len(result) >= 2:
            ok, detail = bool(result[0]), str(result[1])
        else:
            ok, detail = bool(result), ""
        text = ("PASS：" if ok else "FAIL：") + (detail or "（无详情）")
        log.info("[settings] LLM 连通性 probe（注入件）：%s", text)
        if result_label is not None:
            result_label.setText(text)
            self._set_label_tone(result_label, "success" if ok else "error")

    # -- TTS 测试连接（只读探活；后台线程，不加载模型、不启动服务、不弹窗）---
    def _on_tts_probe_clicked(self) -> None:
        if self._tts_probe_running:
            return
        backend = str(self.field_value("tts.backend") or "")
        endpoint = str(self.field_value("tts.endpoint") or "")
        probe = self._tts_probe if callable(self._tts_probe) else probe_tts_service
        self._tts_probe_running = True
        if self._tts_probe_button is not None:
            self._tts_probe_button.setEnabled(False)
        label = self._tts_probe_result
        if label is not None:
            label.setText("测试中…")
            self._set_label_tone(label, "")

        def _worker() -> None:
            try:
                result = probe(backend, endpoint)
                if isinstance(result, tuple) and len(result) >= 2:
                    ok, detail = bool(result[0]), str(result[1])
                else:
                    ok, detail = bool(result), ""
                payload = {"ok": ok, "detail": detail,
                           "backend": backend, "endpoint": endpoint}
            except Exception as exc:                             # noqa: BLE001
                payload = {"ok": False, "detail": f"{type(exc).__name__}: {exc}",
                           "backend": backend, "endpoint": endpoint}
            try:
                self.tts_probe_done.emit(payload)
            except RuntimeError:
                log.debug("[settings] TTS 测试连接完成时设置窗已销毁（忽略）")

        try:
            threading.Thread(target=_worker, name="settings-tts-probe",
                             daemon=True).start()
        except Exception as exc:                                 # noqa: BLE001
            self._tts_probe_running = False
            if self._tts_probe_button is not None:
                self._tts_probe_button.setEnabled(True)
            if label is not None:
                label.setText(f"失败：无法启动后台检测（{exc}）")
                self._set_label_tone(label, "error")

    def _on_tts_probe_done(self, payload: Any) -> None:
        self._tts_probe_running = False
        if self._tts_probe_button is not None:
            self._tts_probe_button.setEnabled(True)
        data = payload if isinstance(payload, dict) else {}
        ok = bool(data.get("ok"))
        detail = str(data.get("detail") or "").strip()
        label = self._tts_probe_result
        if label is not None:
            text = ("成功：" if ok else "失败：") + (
                detail or ("服务可用" if ok else "未知错误"))
            label.setText(text)
            self._set_label_tone(label, "success" if ok else "error")
        log.info("[settings] TTS 测试连接（只探活）：backend=%s endpoint=%s ok=%s detail=%s",
                 data.get("backend", ""), data.get("endpoint", ""), ok, detail)

    # -- TTS 磁盘缓存统计与清理（后台线程，不阻塞 Qt 主线程）--------------
    def _get_tts_cache(self) -> Any:
        if self._tts_cache is None:
            from host.voice.cache import TtsAudioCache

            self._tts_cache = TtsAudioCache()
        return self._tts_cache

    def _refresh_tts_cache_stats(self) -> None:
        cache = self._get_tts_cache()

        def _worker() -> None:
            try:
                count, total_bytes = cache.stats()
            except Exception:                                  # noqa: BLE001
                count, total_bytes = 0, 0
            try:
                self.tts_cache_done.emit({
                    "action": "stats",
                    "count": int(count),
                    "bytes": int(total_bytes),
                })
            except RuntimeError:
                pass

        try:
            threading.Thread(target=_worker, name="settings-tts-cache-stats",
                             daemon=True).start()
        except Exception:                                      # noqa: BLE001
            pass

    def _on_tts_cache_clear_clicked(self) -> None:
        if self._tts_cache_busy:
            return
        cache = self._get_tts_cache()
        try:
            count, total_bytes = cache.stats()
        except Exception:                                      # noqa: BLE001
            count, total_bytes = 0, 0
        from host.voice.cache import format_cache_size

        size_str = format_cache_size(total_bytes)
        if not self.skip_cache_clear_prompt:
            ans = QMessageBox.question(
                self,
                "清除语音缓存",
                f"确定要清除全部语音缓存吗？（当前 {count} 条，{size_str}）\n"
                "清除后重播对应消息将重新合成语音。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        self._tts_cache_busy = True
        if self._tts_cache_clear_button is not None:
            self._tts_cache_clear_button.setEnabled(False)
        if self._tts_cache_stats_label is not None:
            self._tts_cache_stats_label.setText("正在清除语音缓存…")

        def _worker() -> None:
            removed = 0
            try:
                removed = int(cache.clear())
                new_count, new_bytes = cache.stats()
            except Exception:                                  # noqa: BLE001
                new_count, new_bytes = 0, 0
            try:
                self.tts_cache_done.emit({
                    "action": "clear",
                    "removed": removed,
                    "count": int(new_count),
                    "bytes": int(new_bytes),
                })
            except RuntimeError:
                pass

        try:
            threading.Thread(target=_worker, name="settings-tts-cache-clear",
                             daemon=True).start()
        except Exception:                                      # noqa: BLE001
            self._tts_cache_busy = False
            if self._tts_cache_clear_button is not None:
                self._tts_cache_clear_button.setEnabled(True)

    def _on_tts_cache_done(self, payload: Any) -> None:
        self._tts_cache_busy = False
        if self._tts_cache_clear_button is not None:
            self._tts_cache_clear_button.setEnabled(True)
        if not isinstance(payload, dict):
            return
        from host.voice.cache import format_cache_size

        count = int(payload.get("count") or 0)
        total_bytes = int(payload.get("bytes") or 0)
        size_str = format_cache_size(total_bytes)
        if self._tts_cache_stats_label is not None:
            self._tts_cache_stats_label.setText(f"已缓存 {count} 条（{size_str}）")
        if payload.get("action") == "clear":
            removed = int(payload.get("removed") or 0)
            self.set_status(f"已清除语音缓存（{removed} 条）", tone="success")

    # -- 取消 / 关窗：有未保存更改先确认 ----------------------------------
    def _confirm_discard(self, action: str) -> bool:
        """有未保存更改时确认是否丢弃；返回 True = 继续（丢弃/无改动）。"""
        if not self._has_unsaved_changes() or self.skip_discard_prompt:
            return True
        answer = QMessageBox.question(
            self,
            "有未保存更改",
            f"当前{DIRTY_TEXT}，{action}会丢弃这些修改。是否继续？",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        discard = answer == QMessageBox.StandardButton.Discard
        if discard:
            log.info("[settings] 用户确认丢弃未保存更改（action=%s）", action)
        else:
            log.info("[settings] 用户取消%s（保留未保存更改）", action)
        return discard

    def reject(self) -> None:
        """「取消」/Esc：有未保存更改先确认，否则丢弃并关窗。"""
        if not self._confirm_discard("取消"):
            self.set_status(f"{DIRTY_TEXT}（已取消关闭，修改仍在）", tone="warning")
            return
        log.info("[settings] 取消设置 → 丢弃未保存更改（未调用 on_save）")
        super().reject()

    def closeEvent(self, event: Any) -> None:                    # noqa: N802
        self._external_timer.stop()
        if not self._confirm_discard("关闭"):
            self.set_status(f"{DIRTY_TEXT}（已取消关闭，修改仍在）", tone="warning")
            event.ignore()
            return
        log.info("[settings] 关闭设置窗 → 丢弃未保存更改（未调用 on_save）")
        # QDialog::closeEvent 内部还会再走一次 reject()（Qt 的默认行为）；这里临时跳过，
        # 避免同一个「有未保存更改」确认框弹两次。
        previous = self.skip_discard_prompt
        self.skip_discard_prompt = True
        try:
            super().closeEvent(event)
        finally:
            self.skip_discard_prompt = previous


def log_draft_payload(payload: dict[str, Any]) -> None:
    """默认 ``on_save``：只记日志（不落盘）。UiBridge 注入的回调负责事务写盘。"""
    changed = payload.get("changed") or {}
    log.info("[settings] payload（draft_only=%s，本回调未落盘）：%d 项变更 %s；needs_restart=%s",
             payload.get("draft_only"), len(changed), sorted(changed),
             payload.get("needs_restart") or [])


def open_settings(
    cfg: Any = None,
    *,
    parent: QWidget | None = None,
    on_save: Optional[Callable[[dict[str, Any]], Any]] = None,
    llm_probe: Optional[Callable[[str, str, str], Any]] = None,
    tts_probe: Optional[Callable[[str, str], Any]] = None,
    path_opener: Optional[Callable[[Path], Any]] = None,
    tts_cache: Any = None,
) -> SettingsDialog:
    """**非模态**打开设置窗并返回对话框（不要用 ``exec()``，会阻塞事件循环）。

    ``cfg=None`` 时惰性构造 ``ConfigManager()``。``on_save`` 缺省只记日志；UiBridge 注入
    ``on_settings_saved`` 后由它用 ``ConfigManager`` 事务写盘。
    """
    cfg_obj = cfg if cfg is not None else ConfigManager()
    dialog = SettingsDialog(cfg_obj, parent=parent, on_save=on_save, llm_probe=llm_probe,
                            tts_probe=tts_probe, path_opener=path_opener,
                            tts_cache=tts_cache)
    dialog.show()
    log.info("[settings] 非模态打开设置窗：cfg=%s（只读加载；保存经 on_save 接线落盘）",
             getattr(cfg_obj, "path", "?"))
    return dialog
