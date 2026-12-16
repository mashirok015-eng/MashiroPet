# -*- coding: utf-8 -*-
"""S6 装配层（T3 集成型）：把 pet / brain / voice 接成**一个真能对话的宿主**。

这个文件**只做接线**（directive-S6 D-001），不实现任何算法：

* pet 侧（S2）：`pet.ready`（含 ``motion_groups``）→ ``brain.set_pet_ready()``；
  出站只用 ``contracts.*`` 助手（``pet_view`` / ``pet_action`` / ``pet_emotion`` /
  ``pet_bubble`` / ``pet_lip``），动作/气泡/情绪都带本轮同一个 ``trace``。
* 脑（S4）：``Brain.handle_turn(UserTurn)`` 的 ``AsyncIterator[AssistantDelta]``；
  **聊天窗文本保持流式提前**（``_echo``）；**有语音时气泡/动作/表情压到 ``SpeakStart``
  与语音同刻发出**（D-006j/task-9：动作 → 表情 → 气泡；``SpeakEnd`` 后发 ``idle01`` 回待机）；
  无语音时回放旧行为（增量 ``append`` + 收尾 ``replace``）；
  ``emotion_envelope()`` **非 None 才发** ``pet.emotion``（D-007：无信号不发）。
* 说（S3b）：``split_sentences``（``voice.split_max_chars<=0`` 或 irodori-v5 后端时整段
  不分句）→ ``create_tts_backend(cfg)`` → ``await prepare()`` →
  **整段批量** ``await speak_batch(SpeakRequest...)``（D-006i：每句并行预合成，全就绪后无缝连播；
  开关 ``voice.continuous_playback=False`` 回退旧「逐句 ``await speak()``」）；TTS 事件里的
  ``LipFrame`` 用 ``lip_envelope()`` 转成 ``pet.lip`` 发总线；播放前后调 S3a 的
  ``await listen.set_paused(True/False)`` 防自听。
* 听（S3a，``--voice`` 时）：实现冻结的 ``AsrBackend``；**只有 ``FinalTranscript``
  触发对话**，Partial 只记日志。

D-006n（task-11，2026-11-19 用户真机反馈）
------------------------------------------
1. **TTS 晚到自愈**：``prepare()`` 失败不再「整会话哑巴」→ 后台每 15s 重试（最多 20 次 ≈ 5 分钟），
   ``_speak_or_skip`` 时也按需尝试一次（节流 ≥10s/次）；成功即恢复语音（用户不用重启 host）。
2. **动作末帧余量**：``SpeakEnd`` 后延迟 ``pet.action_tail_ms``（1150ms；用户 2026-11-23 要求 +0.75s）再发 ``idle01``，动作末帧比语音略长。
3. **无语音动作兜底**：本回合发过 ``pet.action`` 但没有 ``SpeakStart``（TTS 未就绪/被跳过/--no-tts/
   开播前打断）→ 收尾延迟 800ms 发 ``idle01``；没动作的回合不发。
4. **气泡时长对齐语音**：``SpeakStart`` 时气泡 ttl=``ui.bubble_sync_ttl_ms``（30000ms，朗读中不消失），
   ``SpeakEnd``（含 interrupted）再发同文本 ``replace`` ttl=``ui.bubble_after_speech_ms``（1200ms）；
   无语音旧路径仍是默认 ``ui.bubble_ttl_ms``（6000ms）。
5. **回待机恢复常态表情**：回 ``idle01`` 后，本回合无附加表情 → 再延迟约 400ms 发
   ``pet.expression(name="smile01")``（持久）；有附加表情 → host 不发覆盖、让 pet 端保持。

降级（硬要求）
--------------
* **GSV 没起** → ``prepare()`` 报问题 → 本会话降级「只出文字」；对话不崩、不阻塞。
* pet 没上来 / 中途掉线 → 气泡等出站消息丢弃并计数，对话照常（纯文字）。
* S3a 启动失败 → 只降级「听」，键盘输入/文字对话照常。

线程模型（与 ``shared/loopbridge.py`` 同一纪律）
-----------------------------------------------
host **没有 Qt**：asyncio 主循环跑总线/TTS/LLM；唯一的后台线程是 stdin 读线程
（阻塞式 ``readline``），它只做 ``loop.call_soon_threadsafe(...)`` 投递、不碰任何状态。
pet 在自己的子进程里（自带 Qt 主线程），host 只发消息 —— 不在 Qt 主线程 await 任何东西。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

def _bootstrap_root() -> Path:
    """源码=仓库根；PyInstaller onedir=exe 所在目录（外部资源/配置/_data 都在这里）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


APP_ROOT = _bootstrap_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.paths import app_root as _app_root                 # noqa: E402

from host import action_log                                   # noqa: E402
from shared import bus as busmod                              # noqa: E402
from shared import contracts                                  # noqa: E402
from shared.config import ConfigManager                       # noqa: E402
from shared.contracts import Envelope, Msg                    # noqa: E402
from shared.events import (                                   # noqa: E402
    FinalTranscript,
    LipFrame,
    PartialTranscript,
    SpeakEnd,
    SpeakRequest,
    SpeakStart,
    SpeechEnd,
    SpeechStart,
    WakeEvent,
)

log = logging.getLogger("host.integrate")

__all__ = ["Integration", "PREVIEW_RESTORE_EXPRESSION", "PREVIEW_RESTORE_MOTION",
           "PREVIEW_RESTORE_SECONDS"]

#: 命令行里退出聊天 / 结束会话的词（与 ``host/brain/cli.py`` 一致）
EXIT_WORDS = {"exit", "quit", "/exit", "/quit", "再见"}

#: 口型区间日志：每 N 帧一行（30 Hz 下约 0.5 s 一行）。自证要贴的 ``pet.lip`` 证据。
LIP_LOG_EVERY = 15

#: 控制台（v1.1.0）：选中动作/表情后固定多久恢复待机（秒）。
#: 计时在 **host asyncio 线程**（``asyncio.sleep``），Qt 主线程零 await。
PREVIEW_RESTORE_SECONDS = 10.0
#: 控制台预览结束后的固定恢复目标（用户口径：idle01 动作 + smile01 表情）。
PREVIEW_RESTORE_MOTION = "idle01"
PREVIEW_RESTORE_EXPRESSION = "smile01"


def _elapsed_ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _addr_in_use(exc: BaseException) -> bool:
    """是不是「端口被占用」：Linux ``errno 98`` / Windows ``WSAEADDRINUSE 10048``。"""
    if getattr(exc, "winerror", None) == 10048:
        return True
    return getattr(exc, "errno", None) in (98, 10048)


#: 主动生成用的人设片段预算（P1-13，用户 2026-12-01 实测）。
#: 只取 system prompt 的开头（身份档案 + 性格标签）会占掉 generator 的 1200 字预算，
#: 所以这里给一个**硬上限**：``≤600`` 字，generator 再按自己的预算（560）收口。
PERSONA_SNIPPET_CHARS = 600
#: 人设开头取这么多字（A 卡前 ~400 字正好是「基础身份表 + 性格标签」）。
PERSONA_HEAD_CHARS = 400
#: soul 里「她为什么这样说话」的锚点段落标记（找不到就只用人设开头）。
PERSONA_SOUL_MARKER = "核心驱动力"
#: soul 锚点段落进 prompt 的字数上限。
PERSONA_SOUL_CHARS = 150


def _trim_to_line(text: str, limit: int) -> str:
    """截到 ``limit`` 字以内，尽量在换行/句末边界收尾（不把表格/句子切成半截）。"""
    body = str(text or "").strip()
    if len(body) <= limit:
        return body
    head = body[:limit]
    cut = max(head.rfind("\n"), head.rfind("。"), head.rfind("；"))
    if cut >= max(80, limit // 2):
        head = head[: cut + 1]
    return head.strip()


def _pick_restore_motion(names: Any, wanted: str = PREVIEW_RESTORE_MOTION) -> str:
    """从当前模型包的动作名里选「恢复待机」要用的单个 ``.mtn`` 名称。

    优先精确匹配 ``idle01``（忽略大小写）；缺了就退到任何 idle 系列动作
    （``idle`` / ``mtn_idle01_c`` …）。都没有返回空串 —— 调用方只记日志、不报错。
    """
    wanted_low = str(wanted or "").strip().lower()
    values = [str(name).strip() for name in (names or []) if str(name).strip()]
    for name in values:
        if name.lower() == wanted_low:
            return name
    prefix = "idle"
    for name in values:
        low = name.lower()
        if low.startswith(prefix) or f"_{prefix}" in low or f"-{prefix}" in low:
            return name
    return ""


def _pick_restore_expression(names: Any, wanted: str = PREVIEW_RESTORE_EXPRESSION) -> str:
    """从当前模型包的表情名里选「恢复待机」要用的表情（``smile01`` / ``exp_smile01``）。

    优先精确匹配；缺了按 pet 侧 ``find_expression`` 的同口径（去 ``.exp`` / ``exp_`` 装饰）
    再匹配；仍没有就退到任意 ``smile*``。都没有返回空串（只记日志、不报错）。
    """
    wanted_text = str(wanted or "").strip()
    wanted_low = wanted_text.lower()
    values = [str(name).strip() for name in (names or []) if str(name).strip()]

    def bare(value: str) -> str:
        low = value.strip().lower()
        if low.endswith(".exp"):
            low = low[: -len(".exp")]
        if low.startswith("exp_"):
            low = low[len("exp_"):]
        return low

    wanted_bare = bare(wanted_text)
    for name in values:
        if name.lower() == wanted_low:
            return name
    for name in values:
        if bare(name) == wanted_bare:
            return name
    for name in values:
        if wanted_bare and bare(name).startswith(wanted_bare):
            return name
    for name in values:
        if "smile" in bare(name):
            return name
    return ""


def _costume_from_model_path(model_path: Any, character: str = "") -> str:
    """从 ``pet.ready.payload.model_path`` 推「服装目录名」（纯函数；推不出返回空串）。

    两种形态：
    * 目录形式 ``<models_dir>/<character>/<costume>/model.json`` → ``<costume>``；
    * 归档形式 ``<character>.zst::<costume>/model.json`` → ``<costume>``。
    只用于**用户操作日志**（定位「动作名对不上服装」），不参与业务判断。
    """
    text = str(model_path or "").strip()
    if not text:
        return ""
    if "::" in text:
        member = text.split("::", 1)[1].strip("/\\")
        parts = [part for part in member.replace("\\", "/").split("/") if part]
        return parts[0] if len(parts) >= 2 else ""
    parts = [part for part in text.replace("\\", "/").split("/") if part]
    if len(parts) >= 2 and parts[-1].lower().endswith(".json"):
        return parts[-2] if parts[-2] != str(character or "") else ""
    return ""


#: 换装崩溃守卫（task-43）：**计数与「上次可用服装」只写 `_data/`，不写 config.json**。
#: config 只保留用户可见的 `models.active_costume`（与 pet 侧换装持久化同一键）。
PET_COSTUME_GUARD_REL = Path("_data") / "pet_costume_guard.json"
PET_COSTUME_GUARD_SCHEMA = 1


def pet_costume_guard_path() -> Path:
    """守卫文件的绝对路径（`<app_root>/_data/pet_costume_guard.json`）。"""
    return _app_root() / PET_COSTUME_GUARD_REL


def load_pet_costume_guard() -> dict[str, Any]:
    """读换装崩溃守卫（**永不抛**；损坏/缺失都退化成空守卫）。

    字段：``crash_count``（连续崩溃次数，pet.ready 成功后清零）、``last_good_costume``
    （最近一次 pet.ready 确认可用的服装）、``crashed_costume``（最近一次把它打崩的服装）。
    用途：重启 pet 时别再用崩过的服装，回退到 ``last_good_costume``。
    """
    path = pet_costume_guard_path()
    data: dict[str, Any] = {}
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
    except Exception:                                              # noqa: BLE001
        log.debug("[costume-guard] 守卫文件读取失败（按空守卫继续）：%s", path, exc_info=True)
    try:
        crash_count = max(0, int(data.get("crash_count") or 0))
    except (TypeError, ValueError):
        crash_count = 0
    return {
        "schema": PET_COSTUME_GUARD_SCHEMA,
        "crash_count": crash_count,
        "last_good_costume": str(data.get("last_good_costume") or ""),
        "crashed_costume": str(data.get("crashed_costume") or ""),
        "updated_at": str(data.get("updated_at") or ""),
    }


def save_pet_costume_guard(*, crash_count: int | None = None,
                           last_good_costume: str | None = None,
                           crashed_costume: str | None = None) -> dict[str, Any]:
    """原子写换装守卫（**永不抛**；写不进去只记 debug，不影响运行）。

    只覆盖显式传入的字段，其余沿用磁盘现值 —— 多进程/多次 restart 不会互相抹掉信息。
    """
    guard = load_pet_costume_guard()
    if crash_count is not None:
        guard["crash_count"] = max(0, int(crash_count))
    if last_good_costume is not None:
        guard["last_good_costume"] = str(last_good_costume or "")
    if crashed_costume is not None:
        guard["crashed_costume"] = str(crashed_costume or "")
    guard["schema"] = PET_COSTUME_GUARD_SCHEMA
    guard["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    path = pet_costume_guard_path()
    tmp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(guard, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:                                              # noqa: BLE001
        log.debug("[costume-guard] 守卫文件写入失败（忽略）：%s", path, exc_info=True)
        with contextlib.suppress(Exception):
            tmp.unlink(missing_ok=True)
    return guard


def resolve_guard_costume(wanted: str, guard: dict[str, Any] | None = None) -> tuple[str, str]:
    """给定「本来要用的服装」，返回 ``(实际该用的服装, 跳过的崩溃服装)``（纯函数，便于单测）。

    规则：只有「上次就是它崩的」（``crash_count > 0`` 且 ``crashed_costume == wanted``）
    且有 ``last_good_costume``（≠ wanted）时才跳过；否则原样返回（``跳过`` 为空串）。
    """
    name = str(wanted or "")
    data = guard if isinstance(guard, dict) else load_pet_costume_guard()
    crashed = str(data.get("crashed_costume") or "")
    last_good = str(data.get("last_good_costume") or "")
    try:
        count = max(0, int(data.get("crash_count") or 0))
    except (TypeError, ValueError):
        count = 0
    if name and count > 0 and crashed and name == crashed and last_good and last_good != name:
        return last_good, name
    return name, ""


def _costume_from_argv(argv: Any) -> str:
    """从 pet 子进程命令行里取 ``--costume`` 的值（取不到返回空串；纯函数便于单测）。"""
    try:
        args = [str(item) for item in (argv or [])]
    except Exception:                                              # noqa: BLE001
        return ""
    for index, item in enumerate(args):
        if item == "--costume" and index + 1 < len(args):
            return args[index + 1]
        if item.startswith("--costume="):
            return item.split("=", 1)[1]
    return ""


def _persona_snippet_from(system_prompt: str) -> str:
    """从完整 system prompt 里抽一段**主动生成用**的人设摘要（纯函数，便于测试）。

    P1-13（用户 2026-12-01）：原实现是 ``system_prompt()[:160]``，主动台词因此完全没有人设。
    现在按「身份档案 + 性格标签 + soul 核心驱动力首段」抽，总长 ``≤ PERSONA_SNIPPET_CHARS``：

    1. 人设开头 ``PERSONA_HEAD_CHARS`` 字（在行/句边界收尾）——含角色名、学校、乐队、性格标签；
    2. soul 里 ``核心驱动力`` 后的第一段（``≤ PERSONA_SOUL_CHARS``）——她「想要改变平凡的自己」
       「想看到闪闪发光的景色」的动机；找不到标记就跳过（缺文件也不报错）。
    """
    full = str(system_prompt or "").strip()
    if not full:
        return ""
    head = _trim_to_line(full, PERSONA_HEAD_CHARS)
    # 去掉结尾的孤立 Markdown 标题（如「### 核心经历时间线」后面没内容，直接接 soul 会串段）
    lines = head.splitlines()
    while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith("#")):
        lines.pop()
    head = "\n".join(lines).strip()
    soul = ""
    index = full.find(PERSONA_SOUL_MARKER)
    if index >= 0:
        body = full[index + len(PERSONA_SOUL_MARKER):].lstrip("# \t\r\n")
        first_para = body.split("\n\n", 1)[0].strip()
        if first_para:
            soul = _trim_to_line(first_para, PERSONA_SOUL_CHARS)
    text = head + ("\n" + soul if soul else "")
    return text if len(text) <= PERSONA_SNIPPET_CHARS else _trim_to_line(text, PERSONA_SNIPPET_CHARS)


class Integration:
    """把 bus / pet 子进程 / brain / TTS / ASR 绑成一个可运行的宿主。"""

    # ------------------------------------------------------------------ #
    # 构造：只存参数，不碰网络/进程（真正的启动在 :meth:`run`）
    # ------------------------------------------------------------------ #
    def __init__(
        self,
        cfg: ConfigManager,
        *,
        character: str = "",
        costume: str = "",
        models_dir: str = "",
        port: Optional[int] = None,
        token: str = "",
        spawn_pet: bool = False,
        demo: bool = False,
        chat: bool = False,
        voice: bool = False,
        once: str = "",
        seconds: float = 0.0,
        interrupt_after: float = 0.0,
        pet_timeout: float = 25.0,
        no_tts: bool = False,
        db_path: str = "",
        # ---- M4/D-049：感知与主动（可注入 fake，便于单测/自证；默认按配置自建）----
        senses_service: Any = None,
        proactive_scheduler: Any = None,
        proactive_generator: Any = None,
    ) -> None:
        self.cfg = cfg
        self.character = character or str(cfg.get("models.active_character", "mashiro") or "mashiro")
        self.costume = costume or str(cfg.get("models.active_costume", "") or "")
        self.models_dir = models_dir or str(cfg.get("models.models_dir", "") or "")
        self.port = int(port if port is not None else cfg.get("bus.port", 38480))
        self.token = str(token or cfg.get("bus.token", busmod.DEFAULT_TOKEN))

        # 用户操作日志（host/action_log.py）埋点用的两个短字段——不参与业务：
        # ``_known_costume`` = 最近一次 pet.ready 确认的服装（推不出时退回启动配置）；
        # ``_pending_costume`` = 设置窗刚请求、等 pet.ready 确认的服装（用来区分来源）。
        self._known_costume = str(self.costume or "")
        self._pending_costume = ""

        # 运行模式
        self.spawn_pet = bool(spawn_pet)
        self.demo = bool(demo)
        self.chat = bool(chat)
        self.voice = bool(voice)
        self.once = str(once or "")
        self.seconds = float(seconds or 0.0)
        self.interrupt_after = float(interrupt_after or 0.0)
        self.pet_timeout = float(pet_timeout or 25.0)
        self.no_tts = bool(no_tts)
        self.db_path = str(db_path or "")

        # 总线
        self.server = busmod.BusServer(token=self.token, port=self.port)
        self.server.on_client_connected = self._on_connected
        self.server.on_client_message = self._on_message
        self.server.on_client_lost = self._on_lost

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop = asyncio.Event()
        self._exit_code = 0
        self._shutting_down = False

        # 上游（按需构造）
        self.brain: Any = None            # host.brain.facade.Brain
        self.tts: Any = None              # host.voice.service_speak.GsvSpeakBackend
        self.listen: Any = None           # host.voice.service_listen.ListenService

        # pet
        self._pet_peer = ""
        self._pet_ready = asyncio.Event()
        self._pet_proc: Optional[subprocess.Popen] = None
        #: pet 子进程 stderr/stdout 落盘句柄（GUI 启动时无控制台，否则崩溃证据全丢）
        self._pet_streams: list[Any] = []
        #: 运行期 pet 异常退出后的自动重启次数（防一次 GL 崩溃直接“宠物消失”）
        self._pet_restarts = 0
        self._pet_dropped = 0
        #: 控制台（v1.1.0）：当次 ``pet.ready`` 的**当前模型包词表快照**。
        #: Qt 线程只读副本（``pet_assets()``），不参与协议、不改既有 action/emotion 行为。
        self._pet_assets: dict[str, list[str]] = {"motion_names": [], "expression_names": []}
        #: 控制台预览：最近一次选中的 kind/tag + 10s 恢复任务（全部在 asyncio 线程）。
        self._preview_kind = ""
        self._preview_tag = ""
        self._preview_task: Optional[asyncio.Task] = None
        #: 预览代际 token：连续选择/关闭时作废旧计时（旧 task 醒来发现 token 不等就退出）。
        self._preview_token = 0

        # 说：TTS 就绪状态 / 事件
        self._tts_enabled = False
        self._tts_ready = False
        self._tts_issues: list[str] = []
        # D-006n ①：TTS 晚到自愈——prepare 尝试计数 + 上次尝试时刻（按需节流 ≥10s/次）
        self._tts_prepare_attempts = 0
        self._tts_last_attempt_mono = 0.0
        self._tts_events: Optional[asyncio.Queue] = None
        self._speaking = False
        self._speak_end_total = 0
        self._speak_end_interrupted = False
        # TTS 磁盘缓存与重播（2026-12-16）
        from host.voice.cache import TtsAudioCache

        self.tts_cache = TtsAudioCache()
        self._utterance_wavs: Optional[list[bytes]] = None
        #: 2026-11-23（用户）：常听暂停的引用计数。多个来源并存（"turn" 整回合 /
        #: "tts" 仅播放段），取并集：仍有任一来源就不恢复采集。
        self._listen_pauses: set[str] = set()

        # D-006j（task-9）气泡/动作/表情与语音**同时刻**：本回合的同步状态。
        # 有语音预期时流式期只累计文本、动作先暂存 → ``SpeakStart`` 一次性发
        # 动作 → 表情 → 气泡（与语音开播同一刻）→ ``SpeakEnd`` 后发 ``idle01`` 回待机。
        self._sync: dict[str, Any] = {}

        # 听：S3a
        self._listen_started = False
        self._voice_events: Optional[asyncio.Queue] = None

        # 回合 / 打断
        self._turn_task: Optional[asyncio.Task] = None
        self._turn_seq = 0
        self._active_trace = ""
        self._abort_requested = False
        self._aux_tasks: set[asyncio.Task] = set()
        self._interrupt_scheduled = False

        # task-24 会话结束补抽（自研；旧首脑第十七轮核证原版无此触发）：
        # 三信号（聊天窗关闭 / 新聊天切换 / 最后消息后空闲 N 秒）任一 → **每会话最多 1 次**，
        # 只抽「上次成功抽取水位」之后的新消息，合并 transcript 一次 aux；异步不阻塞。
        self._catchup_conv_id = 0               # 本会话补抽对应的 conv_id
        self._catchup_done = False              # 本会话是否已补抽过（每会话最多 1 次）
        self._catchup_task: Optional[asyncio.Task] = None
        self._idle_catchup_task: Optional[asyncio.Task] = None
        #: 自证/观测计数：attempts=真正发起补抽次数；calls=aux 已调用次数；
        #: skipped=命中但不需要补抽/已补过的次数
        self._catchup_stats = {"attempts": 0, "dispatched": 0, "skipped": 0, "calls": 0}
        self._catchup_last_reason = ""

        # 输入
        self._input_q: Optional[asyncio.Queue] = None
        self._stdin_thread: Optional[threading.Thread] = None
        self._stdin_closed = False

        # 口型统计（自证用：证明 pet.lip 真的以 at/level 区间发给了 S2）
        self._lip_total = 0
        self._lip_sent = 0
        self._lip_prev_mono = 0.0
        self._lip_last_mono = 0.0
        self._lip_intervals: list[float] = []
        self._lip_win: Optional[dict[str, Any]] = None
        self._lip_win_seq = 0

        # 控制台回显（--chat/--once 把干净增量打到 stdout；日志走 stderr）
        self._echoed = False

        # ------------------------------------------------------------------ #
        # M4/D-049：感知（senses）与主动（proactive）。全部本地：2s 采样 0 token、
        # 20min 聚合成 state_block、15s 规则 tick 0 token；**只有规则命中且过冷却**
        # 才调 1 次 aux 模型生成主动台词，然后走现有发送管线（聊天窗+DB→气泡→TTS→动作/表情）。
        # ------------------------------------------------------------------ #
        self.senses: Any = None                    # host.senses.SensesService 或 fake
        self.proactive: Any = None                 # host.proactive.Scheduler 或 fake
        self.proactive_gen: Any = None             # host.proactive.ProactiveGenerator 或 fake
        self._senses_injected = senses_service
        self._proactive_scheduler_injected = proactive_scheduler
        self._proactive_generator_injected = proactive_generator
        #: 用户最近一次交互（monotonic 秒；文本/语音/pet.hit 都算）→ 3 分钟内不主动
        self._last_interaction_mono = 0.0
        self._proactive_fired = 0                  # 命中规则的次数（不含 NO_SPEAK 静默）
        self._proactive_spoken = 0                 # 真正开口次数（自证统计）
        self._proactive_loop_skip = ""             # 调度循环最近一次静默原因（日志去重）
        self._senses_sample_total = 0
        self._senses_bucket_total = 0
        self._last_proactive_line = ""             # 自证：最近一次主动台词（本地日志用）
        #: 自证/观测：最近一次主动生成的预算元数据（chars/est_tokens/model/latency/source）
        self._last_proactive_meta: dict[str, Any] = {}

        # M6/S8：双端手机伴游（默认 companion.enabled=False，不监听端口）。
        self.companion: Any = None
        self._turn_origin: str = "desktop"
        self._last_wav_bytes: bytes = b""
        self._last_wav_text: str = ""
        self._last_wav_utterance_id: str = ""
        self._companion_send_audio: bool = False
        self._companion_device_id: Optional[str] = None

    # ------------------------------------------------------------------ #
    # 主流程
    # ------------------------------------------------------------------ #
    async def run(self) -> int:
        self._loop = asyncio.get_running_loop()
        self._install_signals()
        self._tts_events = asyncio.Queue(maxsize=8192)
        self._voice_events = asyncio.Queue(maxsize=8192)
        self._input_q = asyncio.Queue()

        bg: list[asyncio.Task] = []
        startup: list[asyncio.Task] = []
        try:
            self._build_brain()

            try:
                port = await self._start_bus()
            except Exception as exc:                               # noqa: BLE001 —— 总线起不来=无法运行
                # 不许把裸 traceback 抛给用户：给出可操作的友好提示 + 非 0 退出码。
                log.error("[host] 总线启动失败，无法运行：%s", exc)
                log.error("[host] 请检查端口占用（netstat -ano | findstr :%s），"
                          "或直接用 `--port 0` 让系统分配随机端口。", self.port)
                self._exit_code = 1
                return self._exit_code
            self.server.port = port
            print(f"READY tcp://{self.server.host}:{port}", flush=True)
            log.info("bus on %s:%s (token=%s…)", self.server.host, port, self.token[:4])

            if self.spawn_pet:
                self._spawn_pet()
                bg.append(asyncio.create_task(self._pet_watchdog(), name="pet-watchdog"))

            bg.append(asyncio.create_task(self._heartbeat(), name="heartbeat"))
            bg.append(asyncio.create_task(self._tts_event_loop(), name="tts-events"))
            bg.append(asyncio.create_task(self._voice_event_loop(), name="voice-events"))

            if self.seconds > 0:
                self._loop.call_later(self.seconds, self._request_stop, f"--seconds {self.seconds:g}")

            if self._needs_dialog:
                self._tts_enabled = (not self.no_tts) and bool(self.cfg.get("voice.enabled", True))
                if self._tts_enabled:
                    startup.append(asyncio.create_task(self._prepare_tts(), name="tts-prepare"))
                if self.voice:
                    startup.append(asyncio.create_task(self._start_listen(), name="listen-start"))

            # 先把 pet 等上来（握手 + 词表），再等 TTS/听就绪（两者互相不阻塞）
            await self._wait_pet_ready()
            for task in startup:
                await self._await_task(task, timeout=90.0, what=task.get_name())

            # D-006n ①（task-11）：启动时 TTS 没就绪（GSV 晚起/连不上）→ **后台自愈重试**，
            # 晚到也能在本会话内恢复语音（用户不用重启 host）。随 run() 收尾 cancel。
            if self._tts_enabled and not self._tts_ready:
                bg.append(asyncio.create_task(self._tts_retry_loop(), name="tts-retry"))
            bg.append(asyncio.create_task(self._tts_cache_prune_loop(), name="tts-cache-prune"))

            # M4/D-049：感知 + 主动（与 heartbeat 同生命周期；运行中可通过配置关闭）
            self._start_autonomy(bg)

            # M6/S8：双端手机伴游（companion.enabled=true 时启动，失败只降级不影响桌面）
            await self._start_companion()

            if self.once:
                await self._once_mode()
            else:
                await self._serve()
        except asyncio.CancelledError:
            raise
        except Exception:                                          # noqa: BLE001 —— 主流程兜底不静默
            log.exception("[host] 主流程异常")
            self._exit_code = 1
        finally:
            await self._shutdown(bg + startup)
        return self._exit_code

    # ------------------------------------------------------------------ #
    # 启动：脑 / TTS / 听 / pet
    # ------------------------------------------------------------------ #
    @property
    def _needs_dialog(self) -> bool:
        """只有 --once / --chat / --voice 才需要脑与语音；纯总线（M0 兼容）不建。"""
        return bool(self.once or self.chat or self.voice)

    async def _start_bus(self) -> int:
        """起总线。**端口被占时自动回退随机端口重试一次**。

        为什么：固定 38480 会和「用户手动启动的 host」「并发自证/回归」互相撞
        （EADDRINUSE 10048）。回退一次能让 ``--once`` 在端口被占时照样跑通；
        回退也失败就交给上层给友好提示（不抛裸 traceback）。
        """
        try:
            return await self.server.start()
        except OSError as exc:
            if not _addr_in_use(exc):
                raise
            old = self.server.port
            log.warning("[bus] 端口 %d 被占用（%s）→ 自动改用随机端口重试一次", old, exc)
            server = busmod.BusServer(token=self.token, host=self.server.host, port=0)
            server.on_client_connected = self._on_connected
            server.on_client_message = self._on_message
            server.on_client_lost = self._on_lost
            self.server = server
            port = await server.start()
            log.warning("[bus] 已改用随机端口 %d（并发自证 / 用户手动启动都更安全）", port)
            return port

    def _build_brain(self) -> None:
        if not self._needs_dialog:
            return
        try:
            from host.brain.facade import Brain

            kwargs: dict[str, Any] = {}
            if self.db_path:
                kwargs["db_path"] = self.db_path
            self.brain = Brain.from_config(self.cfg, character=self.character, **kwargs)
            # 预先读一次 system（人设 ~10 KB）：首轮不再吃这段 IO，也顺手证明人设可读。
            log.info("[brain] 就绪：display=%s 人设=%d 字 character=%s",
                     self.brain.display_name, len(self.brain.system_prompt()), self.character)
            # 关系模式同步（用户 2026-12-01）：默认 generic 递增；显式 lover 才抬 100 + 下限保护。
            self._ensure_relationship_baseline()
        except Exception as exc:                                   # noqa: BLE001
            log.error("[brain] 初始化失败（本次不能对话，只能演示总线）：%s", exc)
            self.brain = None

    def _ensure_relationship_baseline(self) -> None:
        """启动同步关系模式（asyncio 线程）：默认 generic 递增；lover 才拉满 + 下限保护。

        用户 2026-12-01 实测修正：默认不再把好感/信任/熟悉度锁死 100，改为随互动变化的
        generic 模式（``baseline_from_config`` 返回 0）。调用 ``ensure_relationship_baseline``
        仍是必要的：它会把 floors 持久化到 ``meta``；generic 时写入空 payload → **清掉旧版
        遗留的 100 下限**，此后规则/LLM 推进都能正常升/降。显式 ``preset=lover`` +
        ``enforce_floor=true`` 时才抬到 100 并由 floors 保护。

        失败只 warning，不影响对话；重启第二次调用 ``updated=False``（不再写库）。
        """
        brain = self.brain
        if brain is None:
            return
        try:
            from host.memory import relationship

            floors = relationship.baseline_from_config(self.cfg)
            info = brain.db.ensure_relationship_baseline(self.character, brain.user_key, floors)
            before = dict(info.get("before") or {})
            after = dict(info.get("after") or {})
            preset = self.cfg.get("relationship.preset", "")
            if info.get("updated"):
                mode = "恋人预设，下限保护生效" if any(int(v or 0) > 0 for v in floors.values()) \
                    else "通用递增"
                log.info("[brain] 关系基线初始化：%d/%d/%d → %d/%d/%d"
                         "（%s；mood 保持动态）",
                         before.get("affection", 0), before.get("trust", 0),
                         before.get("familiarity", 0), after.get("affection", 0),
                         after.get("trust", 0), after.get("familiarity", 0), mode)
            elif any(int(value or 0) > 0 for value in floors.values()):
                log.info("[brain] 关系基线已满足：%d/%d/%d（无需写入；下限保护 %d/%d/%d）"
                         "；当前为显式恋人模式，如需三项随互动变化请改 config.json："
                         "relationship.preset=generic / enforce_floor=false",
                         after.get("affection", 0), after.get("trust", 0),
                         after.get("familiarity", 0), floors["affection"], floors["trust"],
                         floors["familiarity"])
            else:
                log.info("[brain] 关系模式：通用递增（preset=%r / enforce_floor=%r）"
                         "→ 好感/信任/熟悉度随互动变化，不做下限保护",
                         preset, self.cfg.get("relationship.enforce_floor", False))
        except Exception:                                          # noqa: BLE001 —— 种子失败不许挡对话
            log.warning("[brain] 关系基线种子失败（忽略；对话/记忆不受影响）", exc_info=True)

    def _make_tts_backend(self) -> Any:
        """构造 S3b 后端（单独一个方法：构造与 ``prepare`` 分开，自愈重试只重跑 prepare）。"""
        from host.voice.service_speak import create_tts_backend

        return create_tts_backend(self.cfg)

    async def _prepare_tts(self) -> bool:
        """构造 S3b 后端（**只构造一次**）+ 尝试一次 ``prepare()``；返回是否就绪。

        D-006n ①（task-11）：失败不再是「本会话整段哑巴」——后端留着，
        由 :meth:`_tts_retry_loop` 每 15s 重试（最多 20 次），:meth:`_speak_or_skip`
        时也会按需尝试（节流 ≥10s/次）。异常只降级不崩。
        """
        self._tts_prepare_attempts = int(getattr(self, "_tts_prepare_attempts", 0)) + 1
        self._tts_last_attempt_mono = time.monotonic()

        if self.tts is None:
            try:
                self.tts = self._make_tts_backend()
                self.tts.subscribe(self._on_tts_event)
                sub_wav = getattr(self.tts, "subscribe_wav", None)
                if callable(sub_wav):
                    sub_wav(self._on_tts_wav)
                log.info("[voice] TTS 后端：%s endpoint=%s", self.tts.name,
                         self.cfg.get("tts.endpoint", "?"))
            except Exception as exc:                               # noqa: BLE001
                log.error("[voice] TTS 后端构造失败 → 降级为只出文字：%s", exc)
                self.tts = None
                self._tts_ready = False
                self._tts_issues = [f"后端构造失败：{type(exc).__name__}: {exc}"]
                return False

        issues: list[str] = []
        try:
            issues = list(await asyncio.wait_for(self.tts.prepare(), timeout=40.0) or [])
        except asyncio.TimeoutError:
            issues = ["prepare() 40s 超时（GSV 可能没起/卡住）"]
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                   # noqa: BLE001
            issues = [f"prepare() 异常：{type(exc).__name__}: {exc}"]

        self._tts_issues = issues
        if issues:
            self._tts_ready = False
            log.warning("[voice] TTS 未就绪 → **降级为只出文字**（对话不受影响；"
                        "不崩、不阻塞；后台每 15s 重试，等它晚到）：")
            for line in issues:
                log.warning("[voice]   - %s", line)
            return False
        self._tts_ready = True
        log.info("[voice] TTS 就绪：%s（prepare 无问题，可以真出声 + 发 pet.lip）", self.tts.name)
        return True

    async def _tts_retry_loop(self) -> None:
        """D-006n ①（task-11）：TTS 晚到自愈——每 15s 重试一次，最多 20 次（5 分钟）。

        成功即 ``_tts_ready=True`` 并打 ``[voice] TTS 已就绪（重试第 N 次，等待 X s）→ 语音恢复``。
        随 ``run()`` 收尾 cancel；任何异常只 log，绝不崩。
        """
        interval = self._tts_retry_interval_s()
        max_retries = self._tts_retry_max()
        log.info("[voice] TTS 未就绪 → 启动后台自愈重试：每 %.1fs 一次，最多 %d 次（约 %.0fs 窗口）",
                 interval, max_retries, interval * max_retries)
        for retry_no in range(1, max_retries + 1):
            await asyncio.sleep(interval)
            if not self._tts_enabled or self._tts_ready:
                return
            try:
                ready = await self._prepare_tts()
            except asyncio.CancelledError:
                raise
            except Exception:                                      # noqa: BLE001 —— 自愈循环不许崩
                log.exception("[voice] TTS 重试异常（忽略，继续重试）")
                continue
            if ready:
                log.info("[voice] TTS 已就绪（重试第 %d 次，等待 %.1fs）→ 语音恢复",
                         retry_no, interval * retry_no)
                return
        log.warning("[voice] TTS 自愈重试 %d 次仍失败（约 %.0fs）→ 本会话维持只出文字",
                    max_retries, interval * max_retries)

    async def _tts_on_demand_attempt(self) -> bool:
        """D-006n ①：``_speak_or_skip`` 时未就绪 → 按需尝试一次 ``prepare``（节流 ≥10s/次）。"""
        throttle = self._tts_on_demand_throttle_s()
        now = time.monotonic()
        last = float(getattr(self, "_tts_last_attempt_mono", 0.0) or 0.0)
        if last > 0 and (now - last) < throttle:
            log.info("[voice] TTS 未就绪：按需尝试节流中（距上次 %.1fs < %.1fs）→ 本轮仍只出文字",
                     now - last, throttle)
            return False
        log.info("[voice] TTS 未就绪：按需尝试一次 prepare（节流 %.1fs，失败不暴扫）", throttle)
        try:
            ready = await self._prepare_tts()
        except asyncio.CancelledError:
            raise
        except Exception:                                          # noqa: BLE001
            log.exception("[voice] TTS 按需尝试异常（忽略，本轮只出文字）")
            return False
        if ready:
            log.info("[voice] TTS 按需唤醒成功 → 本轮直接出声")
        return ready

    async def _start_listen(self) -> None:
        """构造并启动 S3a 常听；失败只降级「听」，不崩。"""
        try:
            from host.voice.service_listen import make_service_from_config

            asr_cfg = dict(self.cfg.get("asr", {}) or {})
            self.listen = make_service_from_config(asr_cfg)
            self.listen.subscribe(self._on_voice_event)
            log.info("[voice] 启动 S3a 常听（唤醒词=%s，语言=%s）…",
                     asr_cfg.get("wake_words"), asr_cfg.get("language"))
            await self.listen.start()
            self._listen_started = True
            log.info("[voice] S3a 已启动：%s（只有 FinalTranscript 会触发对话）", self.listen.name)
        except Exception as exc:                                   # noqa: BLE001
            log.error("[voice] S3a 启动失败 → 降级为纯键盘/文字输入（不崩）：%s", exc)
            self._listen_started = False
            if self.listen is not None:
                with contextlib.suppress(Exception):
                    await self.listen.stop()
                self.listen = None

    # ------------------------------------------------------------------ #
    # M4/D-049：感知（senses）与主动（proactive）
    #   2s 采样（0 token）→ 20min bucket → state_block(≤400 字)；
    #   15s 本地规则 tick（0 token）→ 命中才调 1 次 aux（上下文≤1200 字）→ 主动台词；
    #   输出**复用现有管线**：聊天窗+DB → 气泡 → TTS → 动作/表情（不新建契约消息）。
    # ------------------------------------------------------------------ #
    def _start_autonomy(self, bg: list[asyncio.Task]) -> None:
        """按配置装配感知/主动并挂进 ``run()`` 的后台任务（与 heartbeat 同生命周期）。"""
        if self.brain is None:
            log.info("[senses] 纯总线模式（brain 未初始化）→ 感知/主动不启动")
            return

        # -- 感知：senses.enabled --
        if self._cfg_bool_any("senses.enabled", True):
            try:
                if self._senses_injected is not None:
                    self.senses = self._senses_injected
                else:
                    from host.senses import SensesService

                    self.senses = SensesService.from_config(self.cfg)
            except Exception:                                      # noqa: BLE001 —— 感知失败不拖垮对话
                log.exception("[senses] 装配失败 → 不启动采样（主动规则仍可按时间规则工作）")
                self.senses = None
        else:
            log.info("[senses] senses.enabled=false → 采样不启动（零 token、零系统读取）")
        if self.senses is not None:
            bg.append(asyncio.create_task(self._senses_loop(), name="senses"))

        # -- 主动：proactive.enabled --
        if not self._cfg_bool_any("proactive.enabled", True):
            log.info("[proactive] proactive.enabled=false → 完全安静（规则 tick 也不启动）")
            return
        try:
            if self._proactive_scheduler_injected is not None:
                self.proactive = self._proactive_scheduler_injected
            else:
                from host.proactive.scheduler import build_scheduler

                self.proactive = build_scheduler(self.cfg)
        except Exception:                                          # noqa: BLE001
            log.exception("[proactive] 规则调度装配失败 → 主动开口不启动（对话不受影响）")
            self.proactive = None
        try:
            if self._proactive_generator_injected is not None:
                self.proactive_gen = self._proactive_generator_injected
            elif self.proactive is not None:
                self.proactive_gen = self._make_proactive_generator()
        except Exception:                                          # noqa: BLE001
            log.exception("[proactive] 生成器装配失败 → 主动开口不启动")
            self.proactive_gen = None
        if self.proactive is None:
            log.info("[proactive] 没有可用的规则调度（enabled=false 或规则全非法）→ 不主动开口")
            return
        if self.proactive_gen is None:
            log.info("[proactive] 没有可用的生成器 → 不主动开口")
            return
        bg.append(asyncio.create_task(self._proactive_loop(), name="proactive"))

    def _make_proactive_generator(self) -> Any:
        """用 brain 的**只读**接口装生成器：llm（aux 官方调用）+ 人设摘要 + 用户名。"""
        from host.proactive.generator import ProactiveGenerator

        fallback_lines = self.cfg.get("proactive.fallback_lines", []) or []
        max_chars = int(self.cfg.get("proactive.max_context_chars", 1200) or 1200)
        user_name = str(self.cfg.get("persona.user_name", "用户") or "用户")
        display_name = ""
        with contextlib.suppress(Exception):
            display_name = str(self.brain.display_name or "")
        return ProactiveGenerator(
            getattr(self.brain, "llm", None),
            self.cfg,
            character=self.character,
            display_name=display_name or self.character,
            user_name=user_name,
            fallback_lines=fallback_lines,
            max_context_chars=max_chars,
        )

    def _persona_snippet(self) -> str:
        """人设摘要（只读复用 brain.system_prompt；P1-13，用户 2026-12-01）。

        原来只取前 160 字 —— 主动回复"晚上好呀，我就这样安静地陪着你一会儿。"没有任何
        真白的影子（内向/容易紧张/礼貌）。现在抽「身份档案 + 性格标签 + soul 核心驱动力首段」
        （见 :func:`_persona_snippet_from`，``≤600`` 字）；generator 再按 1200 字预算收到 560 字内。
        """
        if self.brain is None:
            return ""
        try:
            return _persona_snippet_from(str(self.brain.system_prompt() or ""))
        except Exception:                                          # noqa: BLE001
            log.debug("[proactive] 人设摘要读取失败（忽略）", exc_info=True)
            return ""

    # -- 感知循环：每 senses.interval_s 采样（零 token）--------------------
    async def _senses_loop(self) -> None:
        senses = self.senses
        if senses is None:
            return
        interval = max(0.2, self._cfg_float_any("senses.interval_s", 2.0))
        log.info("[senses] 采样循环启动：每 %.1fs 一次（只读前台窗口/进程/空闲；零 token；"
                 "每 20 分钟聚合成一个 state_block）", interval)
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                outcome = senses.sample()
                self._senses_sample_total += 1
                count = int(getattr(senses, "sample_count", self._senses_sample_total) or 0)
                sample = getattr(outcome, "sample", None)
                if sample is not None and count % 30 == 0:
                    log.info("[senses] #%d state=%s idle=%.0fs probe=%.2fms title_hash=%s"
                             "（title 只落本地、不进 LLM；send_title_to_llm=%s）",
                             count, sample.state, float(sample.idle_s),
                             float(getattr(outcome, "probe_ms", 0.0) or 0.0),
                             sample.title_hash or "-",
                             bool(self.cfg.get("senses.send_title_to_llm", False)))
                bucket = getattr(outcome, "bucket", None)
                if bucket is not None:
                    self._senses_bucket_total += 1
                    log.info("[senses] 20min bucket 完成 #%d dominant=%s switches=%d "
                             "idle_ratio=%.2f late_night=%s | %s",
                             self._senses_bucket_total, bucket.dominant, bucket.switches,
                             bucket.idle_ratio, bucket.late_night, bucket.summary_line())
            except asyncio.CancelledError:
                raise
            except Exception:                                      # noqa: BLE001 —— 感知层绝不拖垮宿主
                log.exception("[senses] 采样循环异常（忽略，继续下一次）")
            await self._sleep_or_stop(max(0.2, interval - (time.monotonic() - t0)))

    # -- 主动循环：每 scheduler_tick_s 本地判定（零 token）-------------------
    async def _proactive_loop(self) -> None:
        scheduler = self.proactive
        if scheduler is None or self.proactive_gen is None:
            return
        tick_s = max(1.0, self._cfg_float_any("proactive.scheduler_tick_s", 15.0))
        log.info("[proactive] 调度启动：每 %.0fs tick（本地规则判定，零 token；"
                 "命中且过冷却才调 1 次 aux 模型，上下文≤%s 字）", tick_s,
                 self.cfg.get("proactive.max_context_chars", 1200))
        while not self._stop.is_set():
            try:
                if not self._cfg_bool_any("proactive.enabled", True):
                    await self._sleep_or_stop(tick_s)
                    continue
                snapshot = self._proactive_snapshot()
                cue = scheduler.tick(
                    snapshot,
                    interaction_age_s=self._interaction_age_s(),
                    speaking=self._is_busy(),
                )
                if cue is None:
                    reason = str(getattr(scheduler, "last_skip_reason", "") or "")
                    if reason != self._proactive_loop_skip:
                        self._proactive_loop_skip = reason
                        log.info("[proactive] 静默（原因：%s；零 token）", reason or "-")
                else:
                    self._proactive_loop_skip = ""
                    await self._handle_proactive_cue(cue)
            except asyncio.CancelledError:
                raise
            except Exception:                                      # noqa: BLE001 —— 主动层绝不拖垮对话
                log.exception("[proactive] 调度循环异常（忽略，继续 tick）")
            await self._sleep_or_stop(tick_s)

    def _proactive_snapshot(self) -> dict[str, Any]:
        """取当前感知快照（无 senses 时 unknown；给规则本地判定用，零 token）。"""
        snap: dict[str, Any] = {}
        if self.senses is not None:
            with contextlib.suppress(Exception):
                snap = dict(self.senses.snapshot() or {})
        snap.setdefault("state", "unknown")
        snap.setdefault("active_min", 0.0)
        snap.setdefault("idle_s", 0.0)
        snap.setdefault("late_night", False)
        return snap

    def _interaction_age_s(self) -> Optional[float]:
        """距用户最近一次交互（文本/语音/pet.hit）多少秒；从未交互返回 None（不抑制）。"""
        last = float(self._last_interaction_mono or 0.0)
        if last <= 0.0:
            return None
        return max(0.0, time.monotonic() - last)

    def _is_busy(self, *, include_turn: bool = True) -> bool:
        """说话中/回合进行中 → 主动规则静默（防和语音/聊天打架）。"""
        if self._speaking:
            return True
        if not include_turn:
            return False
        task = self._turn_task
        return bool(task is not None and not task.done())

    async def _sleep_or_stop(self, seconds: float) -> None:
        """可被 ``_stop`` 提前唤醒的 sleep（后台循环统一用，退出时不用等满一个周期）。"""
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(0.0, float(seconds)))
        except asyncio.TimeoutError:
            pass

    # -- 一次主动触发：拼上下文 → 调 1 次 aux → 解析 → 走现有输出管线 --------
    async def _handle_proactive_cue(self, cue: Any) -> None:
        """规则命中后的唯一 token 入口：**只在这里**调一次 aux 模型。"""
        generator = self.proactive_gen
        scheduler = self.proactive
        if generator is None or scheduler is None:
            return
        self._proactive_fired += 1
        state_block = ""
        if self.senses is not None:
            with contextlib.suppress(Exception):
                state_block = self.senses.state_block(extra=scheduler.status_line())
        if not state_block:
            state_block = "当前：未知｜连续活跃 0 分钟\n时段：%s" % time.strftime("%H:%M")
        # S5 情景感知（用户 2026-11-24）：只有「主动生成这一次」带时段 + 当前在做什么；
        # **ephemeral**：只进本次 prompt，不写 DB/记忆库、也不影响普通对话。
        scene_block = ""
        if self.senses is not None:
            with contextlib.suppress(Exception):
                scene_block = str(self.senses.scene_block() or "")
        context = self._proactive_context(state_block, cue)
        if scene_block:
            context["kwargs"]["scene_block"] = scene_block
            context["context_chars"] = int(context.get("context_chars") or 0) + len(scene_block)
        log.info("[proactive] 命中规则 → 拼上下文（state_block=%d 字，scene=%d 字，预计总 chars=%s）"
                 "→ 调 1 次 aux 模型", len(state_block), len(scene_block),
                 context.get("context_chars", "?"))
        timeout = max(5.0, self._cfg_float_any("proactive.generate_timeout_s", 20.0))
        task = asyncio.create_task(
            generator.generate_async(cue, state_block, **context["kwargs"]),
            name="proactive-generate")
        try:
            line = await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            task.cancel()
            log.warning("[proactive] 生成超时（%.0fs）→ 退预置文案", timeout)
            line = generator.fallback(cue, error="timeout")
        except asyncio.CancelledError:
            task.cancel()
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[proactive] 生成异常 → 退预置文案")
            line = generator.fallback(cue, error=str(exc))
        if line is None:
            scheduler.mark_result(cue, "error")
            return
        # 自证/观测：把本次生成的预算元数据留一份（不参与业务）
        self._last_proactive_meta = {
            "rule_id": str(getattr(cue, "rule_id", "") or ""),
            "source": str(getattr(line, "source", "") or ""),
            "text": str(getattr(line, "text", "") or ""),
            "action": str(getattr(line, "action", "") or ""),
            "prompt_chars": int(getattr(line, "prompt_chars", 0) or 0),
            "est_tokens": int(getattr(line, "est_tokens", 0) or 0),
            "state_block_chars": len(state_block),
            "scene_block_chars": len(scene_block),
            "model": str(getattr(line, "model", "") or ""),
            "latency_ms": int(getattr(line, "latency_ms", 0) or 0),
        }
        speak = bool(getattr(line, "speak", False))
        source = str(getattr(line, "source", "") or "")
        if not speak:
            scheduler.mark_result(cue, "no_speak" if source == "no_speak" else "error")
            log.info("[proactive] 本次不出声（source=%s）→ 记入 NO_SPEAK/失败计数，不消耗冷却",
                     source or "-")
            return
        self._proactive_spoken += 1
        self._last_proactive_line = str(getattr(line, "text", "") or "")
        scheduler.mark_result(cue, "fallback" if source.startswith("fallback") else "spoke")
        log.info("[proactive] 开口 rule=%s source=%s %s", cue.rule_id, source, line.brief())
        await self._run_proactive(cue, line)

    def _proactive_context(self, state_block: str, cue: Any = None) -> dict[str, Any]:
        """拼生成器的只读上下文（人设/最近对话/关系/动作白名单/隐私黑名单）。"""
        kwargs: dict[str, Any] = {"persona": self._persona_snippet()}
        recent = relationship = ""
        db = getattr(self.brain, "db", None) if self.brain is not None else None
        if db is not None:
            from host.proactive.generator import (
                build_recent_context,
                build_relationship_context,
            )

            with contextlib.suppress(Exception):
                recent = build_recent_context(db, self.character)
            with contextlib.suppress(Exception):
                relationship = build_relationship_context(
                    db, self.character,
                    user_key=str(getattr(self.brain, "user_key", "__default__") or "__default__"))
        kwargs["recent"] = recent
        kwargs["relationship"] = relationship
        allowed: list[str] = []
        if self.brain is not None:
            with contextlib.suppress(Exception):
                allowed = [str(tag) for tag in (self.brain.vocabulary().tags or [])]
        kwargs["allowed_actions"] = allowed
        # 隐私黑名单：cue 快照（规则命中时的 exe/title）+ 最新感知快照，取并集
        snap: dict[str, Any] = {}
        if cue is not None:
            snap.update(dict(getattr(cue, "snapshot", {}) or {}))
        snap.update(self._proactive_snapshot())
        from host.proactive.generator import banned_from_snapshot

        kwargs["banned"] = banned_from_snapshot(snap)
        context_chars = len(state_block) + len(str(kwargs.get("persona") or "")) \
            + len(recent) + len(relationship)
        return {"kwargs": kwargs, "context_chars": context_chars}

    async def _run_proactive(self, cue: Any, line: Any) -> None:
        """主动台词的输出：**复用现有管线**（与正常回合同一套 helper，无新契约消息）。"""
        text = str(getattr(line, "text", "") or "").strip()
        if not text or self.brain is None:
            return
        action = str(getattr(line, "action", "") or "").strip()
        usage = dict(getattr(line, "usage", {}) or {})
        from host.brain.emotion import infer_emotion_or_none, refine_for_display

        self._turn_seq += 1
        n = self._turn_seq
        trace = contracts.new_trace()
        self._active_trace = trace
        self._abort_requested = False
        self._speak_end_interrupted = False
        self._reset_sync(turn_no=n, trace=trace)

        # 1) 聊天窗追加 assistant 消息 + 写 DB（现有 API；source=proactive 便于区分）
        self._echo(text)
        self._echo_end()
        try:
            conv_id = self.brain.db.ensure_conversation(self.character, title="")
            reply_id = self.brain.db.insert_message(
                conv_id, "assistant", text, source="proactive",
                actions=([action] if action else []), usage=usage)
            self.brain.db.insert_trace(
                character=self.character, conv_id=conv_id, reply_msg_id=reply_id,
                prompt_tokens=int(usage.get("prompt_tokens")
                                   or getattr(line, "est_tokens", 0) or 0) or None,
                output_tokens=int(usage.get("completion_tokens") or 0) or None,
                model=str(getattr(line, "model", "") or ""),
                latency_ms=int(getattr(line, "latency_ms", 0) or 0),
                outcome="proactive", trace=trace,
            )
            log.info("[proactive] 聊天窗+DB 已追加 assistant 消息 msg_id=%s source=proactive trace=%s",
                     reply_id, trace)
        except Exception:                                          # noqa: BLE001
            log.exception("[proactive] 写 DB 失败（忽略，继续出气泡/语音）")

        # 2) 情绪：复用 brain 的纯函数；为空时按主动规则 kind/tone 兜底，并按当前模型过滤可用表情
        from host.brain.emotion import behavior_for, infer_emotion_or_none, refine_for_display
        from host.proactive.rules import emotion_for_cue

        emotion: dict[str, Any] = {}
        try:
            acts = [action] if action else []
            behavior = infer_emotion_or_none(text, acts)
            if not behavior:
                fallback_name = emotion_for_cue(cue)
                if fallback_name:
                    behavior = behavior_for(fallback_name)
            if behavior:
                avail_exprs = list((self._pet_assets or {}).get("expression_names") or []) or None
                emotion = refine_for_display(behavior, acts, available_expressions=avail_exprs)
        except Exception:                                          # noqa: BLE001
            log.debug("[proactive] 情绪推断失败（忽略）", exc_info=True)

        # 3) 动作/气泡/语音：与 _run_turn 收尾完全同一套（D-006j 同步路径也复用）
        voice_expected = self._voice_expected()
        self._sync["text"] = text
        self._sync["source"] = "proactive"
        self._sync["emotion"] = emotion
        if voice_expected:
            if action:
                self._sync.setdefault("deferred_actions", []).append(action)
            spoke = int(await self._speak_or_skip(
                text, {"emotion": emotion}, trace=trace, turn_no=n) or 0)
            if not spoke and not self._sync.get("speak_started"):
                await self._emit_turn_fallback(trace=trace, turn_no=n, source="proactive")
        else:
            if action:
                await self._emit_sync_action(action, trace=trace, source="proactive",
                                             via="proactive")
            await self._emit_turn_bubble(text, trace=trace, turn_no=n)
            await self._emit_turn_emotion({"emotion": emotion}, trace=trace, turn_no=n)
        self._schedule_voiceless_idle(n)
        log.info("[proactive] 输出完成 rule=%s（聊天窗/气泡/动作/TTS 走现有管线；trace=%s）",
                 cue.rule_id, trace)

    # -- pet 子进程 --------------------------------------------------------
    def _fresh_pet_scale(self) -> float:
        """task-40：发 `pet.view` 前**从磁盘重读** `pet.scale`。

        `self.cfg` 是 host 进程启动时的 config 快照；用户运行期 Ctrl+滚轮改缩放时
        pet 会写回 `pet.scale`，但 host 内存不会更新。换装后 pet 重发 `pet.ready`，
        host 若用旧快照回放 `pet.view(scale=…)`，会把用户缩放覆盖回旧值（真机 12:21
        换装后模型变小 bug）。读失败才退回内存快照。
        """
        fallback = float(self.cfg.get("pet.scale", 1.0))
        try:
            fresh = ConfigManager()
            return float(fresh.get("pet.scale", fallback))
        except Exception:                                  # noqa: BLE001
            return fallback

    def _spawn_pet(self) -> None:
        # task-37：运行期换装会把 models.active_costume 写回 config；spawn 前重读一次，
        # 保证 pet 被重新拉起时沿用最新服装（不必重启 host）。读失败就沿用内存里的旧值。
        with contextlib.suppress(Exception):
            fresh = ConfigManager()
            wanted = str(fresh.get("models.active_costume", self.costume) or self.costume)
            self.models_dir = str(fresh.get("models.models_dir", self.models_dir)
                                  or self.models_dir)
            # task-43：**别再用把它打崩过的服装**（连 host 重启也拦住）—— 守卫在 `_data/`，
            # 回退到上次 pet.ready 确认可用的服装，并给 UI 一条系统消息。
            actual, skipped = resolve_guard_costume(wanted, load_pet_costume_guard())
            if skipped:
                log.error("[pet] 守卫：服装 %r 上次把 pet 打崩（crash_count>0）→ 本次改用上次可用服装 %r",
                          skipped, actual)
                self._write_active_costume_if(actual, skipped)
                self._notify_costume_fallback(skipped, actual)
            self.costume = actual
        cmd = self.pet_command()
        # stdout/stderr 继承在 GUI 形态下没有控制台 → pet 的 traceback/GL 错误全丢；
        # 统一落 _data/logs/pet-<ts>.err.log（与 host 日志同目录，便于用户回报）。
        pet_log = None
        try:
            log_dir = _app_root() / "_data" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            pet_log_path = log_dir / f"pet-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.err.log"
            pet_log = open(pet_log_path, "ab", buffering=0)       # noqa: SIM115
            self._pet_streams.append(pet_log)
            log.info("[pet] 子进程日志 → %s", pet_log_path)
        except Exception:                                          # noqa: BLE001
            log.exception("[pet] 子进程日志文件创建失败（忽略，继续启动）")
            pet_log = None
        self._pet_proc = subprocess.Popen(
            cmd, cwd=str(_app_root()),
            stdout=pet_log, stderr=pet_log,  # type: ignore[arg-type]
        )  # noqa: S603

    #: 便携版 pet 可执行文件名（PyInstaller spec 里定义，与 host exe 同级）
    PET_EXE_NAME = "MashiroPetPet.exe"

    def pet_command(self) -> list[str]:
        """pet 子进程命令。

        * 源码形态：``<venv python> pet/main.py --port ...``；
        * PyInstaller 形态：同目录 ``MashiroPetPet.exe --port ...``（不依赖外部 Python）。
        """
        if getattr(sys, "frozen", False):
            pet_exe = Path(sys.executable).resolve().parent / self.PET_EXE_NAME
            cmd = [str(pet_exe)]
        else:
            cmd = [sys.executable, str(APP_ROOT / "pet" / "main.py")]
        cmd += ["--port", str(self.server.port), "--token", str(self.token),
                "--character", str(self.character)]
        if self.costume:
            cmd += ["--costume", str(self.costume)]
        if self.models_dir:
            cmd += ["--models-dir", str(self.models_dir)]
        return cmd

    async def _pet_watchdog(self, *, interval_s: float = 2.0,
                            restart_delay_s: float = 2.0) -> None:
        """pet 运行期异常退出 → 记录并自动重启（最多 3 次；host 不崩）。

        task-43：每次崩溃都把「崩溃计数 + 崩溃服装」写进 `_data/pet_costume_guard.json`，
        重启时**不再使用崩过的那个服装**，而是回退到上次 pet.ready 确认可用的服装
        （并给 UI 一条系统消息）。这样「重启 → 同一服装再崩 → 放弃」的循环不会发生，
        也不会把计数/回退状态写进 config.json 的公版默认。

        ``interval_s`` / ``restart_delay_s``：轮询与重启前的等待（默认 2s；单测可调小）。
        """
        interval = max(0.0, float(interval_s))
        restart_delay = max(0.0, float(restart_delay_s))
        while not self._stop.is_set():
            await asyncio.sleep(interval)
            proc = self._pet_proc
            if proc is None or proc.poll() is None:
                continue
            if self._stop.is_set():
                return
            code = proc.returncode
            self._pet_restarts += 1
            # 崩的是哪套服装：优先「设置窗刚请求、还没被 pet.ready 确认」的那套；
            # 其次 config 里被换装写新、但还没 ready 确认的服装（右键菜单换装也走持久化）；
            # 再看崩溃进程自己的 --costume；最后才是最近一次 ready 的服装。
            crashed = self._crashed_costume_for(proc)
            guard = save_pet_costume_guard(
                crash_count=int(load_pet_costume_guard().get("crash_count") or 0) + 1,
                crashed_costume=crashed,
            )
            log.error("[pet] 子进程异常退出 code=%s（第 %d 次；服装=%r）→ host 继续，2s 后重启"
                      "（守卫 %s crash_count=%s）",
                      code, self._pet_restarts, crashed or "-",
                      pet_costume_guard_path(), guard.get("crash_count"))
            if self._pet_restarts > 3:
                log.error("[pet] 连续异常退出，停止自动重启；请把 _data/logs/pet-*.err.log 发给开发者")
                return
            fallback = self._fallback_costume_for(crashed, guard)
            if fallback and fallback != crashed:
                self.costume = fallback
                self._pending_costume = ""
                log.error("[pet] 崩溃服装 %r 不再复用 → 回退到上次可用服装 %r（守卫文件 %s）",
                          crashed, fallback, pet_costume_guard_path())
                self._write_active_costume_if(fallback, crashed)
                self._notify_costume_fallback(crashed, fallback)
            await asyncio.sleep(restart_delay)
            if self._stop.is_set():
                return
            try:
                self._pet_ready.clear()
                self._spawn_pet()
            except Exception:                                  # noqa: BLE001
                log.exception("[pet] 自动重启失败")

    def _crashed_costume_for(self, proc: Any = None) -> str:
        """推断「这次崩溃时 pet 正在用的服装」（**只用于回退决策**，宁可保守不误伤）。

        顺序：
        1. ``_pending_costume``：设置窗刚请求、等 pet.ready 确认的（最可信）；
        2. config 里**已经变新**的 ``models.active_costume``（pet 侧换装成功会持久化；
           它 != 上次 ready 的服装 → 说明崩溃前刚换过装）；
        3. 崩溃进程命令行的 ``--costume``（启动崩溃时最准）；
        4. ``_known_costume`` / ``self.costume``。
        """
        pending = str(getattr(self, "_pending_costume", "") or "")
        known = str(getattr(self, "_known_costume", "") or "")
        try:
            active = str(ConfigManager().get("models.active_costume", "") or "")
        except Exception:                                          # noqa: BLE001
            active = ""
        if pending:
            return pending
        if active and known and active != known:
            return active
        proc_costume = _costume_from_argv(getattr(proc, "args", None))
        if proc_costume:
            return proc_costume
        return known or active or str(self.costume or "")

    def _fallback_costume_for(self, crashed: str, guard: dict[str, Any]) -> str:
        """选重启要用的服装：守卫里的「上次可用」优先，其次常服 casual（存在才用）。"""
        last_good = str((guard or {}).get("last_good_costume") or "")
        if last_good and last_good != crashed:
            return last_good
        try:
            models_dir = Path(str(self.models_dir or ""))
            if not models_dir.is_absolute():
                models_dir = _app_root() / models_dir
            casual = models_dir / str(self.character) / "casual" / "model.json"
            if casual.is_file() and crashed != "casual":
                return "casual"
        except Exception:                                      # noqa: BLE001
            log.debug("[pet] 探测常服失败（忽略）", exc_info=True)
        return ""

    def _write_active_costume_if(self, costume: str, expected_current: str) -> None:
        """把 ``models.active_costume`` 从崩溃服装改回可用服装（仅当配置仍是崩溃值）。

        只改**用户可见的服装选择**（与 pet 侧换装持久化同一个键），崩溃计数/回退历史
        仍然只在 `_data/pet_costume_guard.json` 里。异常只记 warning。
        """
        try:
            cfg = ConfigManager()
            current = str(cfg.get("models.active_costume", "") or "")
            if current and current == str(expected_current) and costume:
                cfg.set("models.active_costume", str(costume))
                log.error("[pet] 已把 models.active_costume 从崩溃服装 %r 改为 %r（下次启动不再复用它）",
                          expected_current, costume)
        except Exception:                                      # noqa: BLE001
            log.warning("[pet] 改写 models.active_costume 失败（内存回退仍生效）", exc_info=True)

    def _notify_costume_fallback(self, crashed: str, fallback: str) -> None:
        """换装崩溃回退 → 给 UI 一条**系统消息**（无 UI 时只记日志）。同一对只提示一次。"""
        key = (str(crashed or ""), str(fallback or ""))
        seen = getattr(self, "_costume_fallback_notified", None)
        if seen is None:
            seen = set()
            self._costume_fallback_notified = seen
        if key in seen:
            return
        seen.add(key)
        self._ui_notice(
            f"桌宠在服装「{crashed or '未知'}」上崩溃，已自动回退到「{fallback}」，"
            f"模型不会消失；如需再试可从设置里重新选择。")

    def _ui_notice(self, text: str) -> None:
        """向 Qt 聊天窗推一条系统消息；基类（无 UI）只写日志，绝不抛。"""
        message = str(text or "").strip()
        if not message:
            return
        inbox = getattr(self, "inbox", None)
        if inbox is None:
            log.info("[host] 系统消息（无 UI）：%s", message)
            return
        try:
            inbox.put({"k": "system", "text": message})
            log.info("[host] 系统消息 → UI：%s", message)
        except Exception:                                      # noqa: BLE001
            log.debug("[host] 系统消息投递失败（忽略）：%s", message, exc_info=True)

    async def _wait_pet_ready(self) -> None:
        timeout = max(0.5, self.pet_timeout)
        try:
            await asyncio.wait_for(self._pet_ready.wait(), timeout=timeout)
            log.info("[pet] 在线：peer=%s（motion_groups 已同步给 brain 词表）", self._pet_peer)
        except asyncio.TimeoutError:
            log.warning("[pet] %.1fs 内没有收到 pet.ready → 继续运行（降级为无宠物/纯文字，不影响对话）",
                        timeout)

    async def _wait_pet_exit(self) -> None:
        proc = self._pet_proc
        if proc is None:
            return
        if proc.poll() is not None:
            log.info("[pet] 子进程已退出 code=%s", proc.returncode)
            return
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and proc.poll() is None:
            await asyncio.sleep(0.05)
        if proc.poll() is None:
            log.warning("[pet] 5s 内没退出 → terminate")
            with contextlib.suppress(Exception):
                proc.terminate()
            for _ in range(60):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.05)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
            await asyncio.sleep(0.1)
        log.info("[pet] 子进程退出 code=%s", proc.poll())

    # ------------------------------------------------------------------ #
    # 总线回调（pet 侧）
    # ------------------------------------------------------------------ #
    async def _on_connected(self, peer: str) -> None:
        log.info("[pet] peer online: %s", peer)

    async def _on_lost(self, peer: str) -> None:
        if peer == self._pet_peer:
            self._pet_peer = ""
        log.info("[pet] peer offline: %s", peer)

    async def _on_message(self, peer: str, env: Envelope) -> None:
        mtype = env.type
        payload = env.payload or {}

        if mtype == Msg.PET_READY:
            self._pet_peer = peer
            p = dict(payload)
            log.info(
                "pet.ready %s format=%s motions=%d expressions=%d groups=%d hit=%s trace=%s",
                p.get("character"), p.get("model_format"),
                len(p.get("motion_names") or []), len(p.get("expression_names") or []),
                len(p.get("motion_groups") or {}), p.get("hit_areas"), env.trace or "-",
            )
            # 控制台（v1.1.0）：缓存**当前模型包**的动作/表情名（单个 .mtn / 表情名）。
            # 只做快照，不改变 brain 词表同步与既有 action/emotion 行为。
            self._remember_pet_assets(p)
            if self.brain is not None:
                try:
                    self.brain.set_pet_ready(p)
                    log.info("[brain] 动作词表已按 pet.ready 同步（motion_groups 原样消费）")
                except Exception:                                  # noqa: BLE001
                    log.exception("[brain] set_pet_ready 失败（忽略，词表退回兜底）")
            first = not self._pet_ready.is_set()
            self._pet_ready.set()
            self._journal_pet_ready(p, first=first)
            # 契约 §2.7：收到 pet.ready 要重放视图参数（重连后 pet 不记得）。
            # 注意先置 _pet_ready 再发，否则 _send_pet 会把它们当「pet 还没就绪」丢掉。
            with contextlib.suppress(Exception):
                await self.server.send(contracts.pet_view(
                    # task-40：重读磁盘 pet.scale，不用 host 启动快照（否则换装后会把用户缩放覆盖小）
                    scale=self._fresh_pet_scale(),
                    fps=int(self.cfg.get("pet.fps", 60)),
                    click_through=bool(self.cfg.get("pet.click_through", True)),
                ), peer=peer)
            if first and self.demo:
                await self._demo_messages(peer)
        elif mtype == Msg.PET_MOTION_FINISHED:
            log.info("<- pet.motion.finished tag=%r resolved=%r trace=%s",
                     payload.get("tag"), payload.get("resolved"), env.trace or "-")
        elif mtype == Msg.PET_HIT:
            log.info("<- pet.hit %s", payload)
            # M4/D-049：用户戳宠物 = 交互 → 主动规则 3 分钟内静默（防和用户动作打架）
            self._last_interaction_mono = time.monotonic()
        elif mtype == Msg.PET_MENU:
            # 契约 v3（D-060）§2.8：pet 右键菜单是**显式命令**，不再靠两次合成 pet.hit 猜双击。
            # 非法 payload：按 docs/contracts.md §4 记 warning 丢弃，**不断连**（脏消息不该打断用户）。
            problems = contracts.validate(env)
            if problems:
                log.warning("<-- pet.menu 不合契约（丢弃，不断连）：%s payload=%r",
                            problems, dict(payload))
                return
            action = str(payload.get("action") or "")
            log.info("<- pet.menu action=%r（v3 显式菜单命令；trace=%s）", action, env.trace or "-")
            self._on_pet_menu(action)
        elif mtype == Msg.PET_ERROR:
            self._handle_pet_error(payload)
        elif mtype == Msg.PONG:
            log.debug("<-- pong seq=%s", payload.get("seq"))
        elif mtype == Msg.PET_STATE:
            log.info("<-- pet.state motion=%r expression=%r fps=%s draw_ms=%s",
                     payload.get("motion"), payload.get("expression"),
                     payload.get("fps"), payload.get("draw_ms"))
        else:
            log.info("<-- %s %s", mtype, payload)

    def _journal_pet_ready(self, payload: dict[str, Any], *, first: bool) -> None:
        """用户操作日志：``pet.ready`` → ``{motions, expressions, groups, costume}``。

        这条对定位「动作名对不上服装」最有用：词表规模 + 实际服装名同刻一条。
        另外：若换装是 pet 右键菜单发起的（不经 host 的 ``switch_costume``），这里补一条
        ``costume.switch``（``source="menu"``）；设置窗发起的已由 :meth:`switch_costume`
        记过，``_pending_costume`` 命中时不重复记。绝不参与业务、绝不抛（record 自身不抛）。
        """
        try:
            payload = dict(payload or {})
            costume = (_costume_from_model_path(payload.get("model_path"), self.character)
                       or str(self.costume or ""))
            action_log.record(
                "pet.ready",
                motions=len(payload.get("motion_names") or []),
                expressions=len(payload.get("expression_names") or []),
                groups=len(payload.get("motion_groups") or {}),
                costume=str(costume or ""),
            )
            previous = str(getattr(self, "_known_costume", "") or "")
            pending = str(getattr(self, "_pending_costume", "") or "")
            self._known_costume = str(costume or "")
            self._pending_costume = ""
            # task-43：pet.ready = 这套服装**确实能跑起来** → 记「上次可用服装」并把崩溃计数清零
            # （守卫文件在 _data/，不进 config）。若这套就是崩溃过的那个 → 说明用户重试成功，清掉。
            if costume:
                guard = load_pet_costume_guard()
                crashed = str(guard.get("crashed_costume") or "")
                new_crashed = "" if costume == crashed else crashed
                if (int(guard.get("crash_count") or 0) != 0
                        or str(guard.get("last_good_costume") or "") != str(costume)
                        or crashed != new_crashed):
                    save_pet_costume_guard(crash_count=0, last_good_costume=str(costume),
                                           crashed_costume=new_crashed)
                    if int(guard.get("crash_count") or 0) > 0:
                        log.info("[pet] 已恢复正常：服装 %r 可用 → 崩溃计数清零（守卫 %s）",
                                 costume, pet_costume_guard_path())
            if not first and previous and costume and costume != previous and costume != pending:
                action_log.record("costume.switch", **{"from": previous, "to": costume,
                                                       "source": "menu"})
                action_log.record("costume.switch_result", to=costume, ok=True, source="menu")
                log.info("[settings] 检测到 pet.ready 换了服装（%r → %r；非设置窗发起）→ "
                         "用户操作日志记 source=menu", previous, costume)
        except Exception:                                          # noqa: BLE001 —— 埋点绝不拖垮主流程
            log.debug("[action-log] pet.ready 埋点失败（忽略）", exc_info=True)

    def _handle_pet_error(self, payload: dict[str, Any]) -> None:
        """处理 ``pet.error``（D-006d）：**只有 pet 侧的「用户主动退出」才让 host 跟着退**。

        * ``code == "user_quit"`` 且 ``fatal`` 为真 → 这是用户在 pet 右键菜单点「退出」
          （``pet/main.py::_quit_from_menu`` 发完即自己退出）；host 必须同步优雅退出，
          否则 pet 没了、cmd/host 还挂着（D-029 验收「pet+host 都干净退出」不过）。
          退出通道复用 ``_request_stop`` → ``run()`` 结束 → ``host/ui/app.py`` 的
          ``_poll`` 发现 ``run_future.done()`` → 退出 Qt。
        * **其它** ``pet.error``（含 pet 真崩溃）保持原样**只 log 不退出** —— 降级路径
          要继续跑（没有 pet 也能文字对话），不能因为一次渲染错误把用户正在用的 host 带走。
        """
        code = str(payload.get("code") or "")
        fatal = bool(payload.get("fatal"))
        log.error("<-- pet.error code=%s fatal=%s message=%s",
                  payload.get("code"), payload.get("fatal"), payload.get("message"))
        if code == "user_quit" and fatal:
            log.info("[host] pet 侧用户右键「退出」（user_quit, fatal）→ host 同步优雅退出")
            self._request_stop("pet 右键菜单退出（user_quit）")

    def _on_pet_menu(self, action: str) -> None:
        """``pet.menu``（契约 v3 / D-060）的宿主侧动作钩子。

        基类=无窗口（``--no-gui`` / ``--once`` 等纯终端模式）：只记日志、不崩；
        :class:`host.ui.app.UiIntegration` 覆写成「投 ``inbox`` 事件」，由 Qt 线程开窗。
        合法 action 已由 :func:`shared.contracts.validate` 在 :meth:`_on_message` 里把过关。
        """
        log.info("[pet] 菜单命令 action=%r：当前宿主无窗口可开（非 --ui 模式忽略）", action)

    # ------------------------------------------------------------------ #
    # 控制台（v1.1.0）：当前模型包词表 + pet.preview 预览 + 10s 固定恢复
    # ------------------------------------------------------------------ #
    def _remember_pet_assets(self, payload: dict[str, Any]) -> None:
        """缓存 ``pet.ready`` 的动作/表情名（去重、去空、保序；Qt 线程只读副本）。"""
        def _names(key: str) -> list[str]:
            raw = payload.get(key) or []
            if not isinstance(raw, (list, tuple)):
                raw = []
            names: list[str] = []
            for item in raw:
                name = str(item or "").strip()
                if name and name not in names:
                    names.append(name)
            return names

        self._pet_assets = {
            "motion_names": _names("motion_names"),
            "expression_names": _names("expression_names"),
        }
        log.info("[console] 已缓存当前模型包词表：动作 %d 个 / 表情 %d 个（控制台只读快照）",
                 len(self._pet_assets["motion_names"]),
                 len(self._pet_assets["expression_names"]))

    def pet_assets(self) -> dict[str, list[str]]:
        """返回当前模型包词表副本（``{"motion_names": [...], "expression_names": [...]}``）。

        供 Qt 线程在打开控制台时注入；返回新 list，调用方改不到内部快照。
        """
        return {
            "motion_names": list(self._pet_assets.get("motion_names") or []),
            "expression_names": list(self._pet_assets.get("expression_names") or []),
        }

    def _preview_restore_tags(self) -> tuple[str, str]:
        """按当前模型包词表解析恢复目标；缺失时记**后台日志**并尽量回退。"""
        assets = self._pet_assets or {}
        motion = _pick_restore_motion(assets.get("motion_names") or [])
        expression = _pick_restore_expression(assets.get("expression_names") or [])
        if not motion:
            log.info("[console] 当前模型包没有 idle 系列动作（期望 %r）→ 跳过动作恢复，"
                     "不向 UI 报错", PREVIEW_RESTORE_MOTION)
        if not expression:
            log.info("[console] 当前模型包没有 smile 系列表情（期望 %r）→ 跳过表情恢复，"
                     "不向 UI 报错", PREVIEW_RESTORE_EXPRESSION)
        if motion and motion.lower() != PREVIEW_RESTORE_MOTION:
            log.info("[console] 当前模型包缺 %r → 动作恢复回退到 %r",
                     PREVIEW_RESTORE_MOTION, motion)
        if expression and expression.lower() != PREVIEW_RESTORE_EXPRESSION:
            log.info("[console] 当前模型包缺 %r → 表情恢复回退到 %r",
                     PREVIEW_RESTORE_EXPRESSION, expression)
        return motion, expression

    async def _restore_preview_idle(self, reason: str,
                                    token: int | None = None) -> dict[str, Any]:
        """恢复待机：``pet.preview(motion=idle01)`` + ``pet.preview(expression=smile01)``。

        复用既有 ``pet.preview`` 契约（``kind`` 只能是 motion/expression），不新造协议。
        缺目标时按当前模型包词表回退；再缺就只记日志、跳过该项。
        ``token`` 给定时每发一条前都比对代际：关闭恢复途中用户又选了新预览 → 本次旧恢复作废。
        """
        def _stale() -> bool:
            return token is not None and token != self._preview_token

        if _stale():
            return {"ok": True, "restored": False, "reason": "stale"}
        self._preview_kind = ""
        self._preview_tag = ""
        motion, expression = self._preview_restore_tags()
        sent = 0
        if motion and not _stale():
            sent += await self._send_pet(contracts.make(
                Msg.PET_PREVIEW, kind="motion", tag=motion))
        if expression and not _stale():
            sent += await self._send_pet(contracts.make(
                Msg.PET_PREVIEW, kind="expression", tag=expression))
        log.info("[console] 预览结束（%s）→ 恢复待机 motion=%r expression=%r（sent=%d）",
                 reason, motion or "-", expression or "-", sent)
        return {"ok": True, "restored": True, "motion": motion,
                "expression": expression, "sent": sent, "reason": reason}

    def _clear_preview_task(self, task: asyncio.Task) -> None:
        if self._preview_task is task:
            self._preview_task = None

    def _cancel_preview_timer(self) -> bool:
        """取消 10s 恢复计时；返回「之前是否有待执行的计时」。"""
        task = self._preview_task
        self._preview_task = None
        self._preview_token += 1                       # 作废旧 task 醒来后的恢复
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def _preview_restore_after(self, token: int, delay: float) -> None:
        """10s 到点恢复；token 不匹配（连续选择/关闭）时静默退出。"""
        try:
            await asyncio.sleep(max(0.0, float(delay)))
        except asyncio.CancelledError:
            raise
        if token != self._preview_token:
            return
        await self._restore_preview_idle("10 秒计时到", token=token)

    async def preview(self, kind: str, tag: str) -> dict[str, Any]:
        """控制台选择：通过 ``pet.preview`` 让 pet 播放单个动作/表情，10s 后固定恢复。

        * ``kind`` 只能是 ``"motion"`` / ``"expression"``（契约 v3 枚举）；
        * 连续选择**取消上一个计时**（``_cancel_preview_timer`` 作废旧 token），
          只有最后一次选择会触发恢复；
        * 计时用 ``asyncio.create_task`` 跑在 host asyncio 线程，Qt 主线程零 await；
        * 宠物未就绪/发送失败只记日志并返回 ``ok=False``，绝不把异常抛回 Qt。
        """
        kind = str(kind or "").strip().lower()
        tag = str(tag or "").strip()
        if kind not in ("motion", "expression") or not tag:
            log.warning("[console] 忽略非法预览请求：kind=%r tag=%r（合法 kind=motion/expression）",
                        kind, tag)
            return {"ok": False, "error": "bad_args"}
        # 用户操作日志：记「用户点了哪个动作/表情」（动作名是元数据，不是聊天正文）。
        action_log.record("console.preview", kind=kind, tag=tag)
        if not self._pet_ready.is_set():
            log.info("[console] 宠物未就绪 → 预览不发送（kind=%s tag=%r）", kind, tag)
            return {"ok": False, "error": "pet_not_ready"}
        self._cancel_preview_timer()
        env = contracts.make(Msg.PET_PREVIEW, kind=kind, tag=tag)
        sent = await self._send_pet(env)
        self._preview_kind = kind
        self._preview_tag = tag
        self._preview_token += 1
        token = self._preview_token
        delay = max(0.0, float(PREVIEW_RESTORE_SECONDS))
        task = asyncio.create_task(
            self._preview_restore_after(token, delay), name="console-preview-restore")
        self._preview_task = task
        task.add_done_callback(self._clear_preview_task)
        log.info("[console] 预览 %s=%r（sent=%d）→ %.1fs 后固定恢复 %s/%s",
                 kind, tag, sent, delay, PREVIEW_RESTORE_MOTION, PREVIEW_RESTORE_EXPRESSION)
        return {"ok": bool(sent), "kind": kind, "tag": tag, "sent": sent,
                "restore_in_s": delay}

    async def stop_preview(self) -> dict[str, Any]:
        """关闭控制台/退出：取消 10s 计时并**立即**恢复待机。

        没有进行中的预览时什么都不做（避免把聊天动作/表情误恢复成 idle01/smile01）。
        """
        had_timer = self._cancel_preview_timer()
        had_active = bool(self._preview_kind or self._preview_tag or had_timer)
        # 用户操作日志：记关闭时正在预览的 kind/tag（没有就记空串）。
        action_log.record("console.stop", kind=str(self._preview_kind or ""),
                          tag=str(self._preview_tag or ""))
        token = self._preview_token
        self._preview_kind = ""
        self._preview_tag = ""
        if not had_active:
            log.debug("[console] 没有进行中的预览 → 关闭控制台无需恢复")
            return {"ok": True, "restored": False, "reason": "no_active_preview"}
        return await self._restore_preview_idle("控制台关闭", token=token)

    def pet_online(self) -> bool:
        """Qt 线程只读：pet 是否已就绪（设置保存时决定是否能立即换装）。"""
        return bool(self._pet_ready.is_set())

    async def switch_costume(self, costume: str, source: str = "settings") -> dict[str, Any]:
        """设置窗保存后**立即**让 pet 走右键菜单同一条换装流程。

        发 ``pet.model.set`` 的 costume 分支（path 为空）；pet/main 收到后调用
        ``_switch_costume``（隐藏画面 → 重载 → 重裁窗 → 稳定性回滚），不是单纯 reload。
        宠物未就绪只返回 ``pet_not_ready``，让调用方提示重启；不抛异常。

        ``source`` 只用于用户操作日志（``"settings"`` / 将来的 ``"menu"`` 等调用点），
        这里记两条：``costume.switch``（意图 from/to/source）与
        ``costume.switch_result``（ok/fail）。**不记任何用户数据**。
        """
        name = str(costume or "").strip()
        if not name:
            return {"ok": False, "error": "bad_args"}
        previous = str(getattr(self, "_known_costume", "") or self.costume or "")
        action_log.record("costume.switch", **{"from": previous, "to": name,
                                               "source": str(source or "")})
        if not self._pet_ready.is_set():
            log.info("[settings] 宠物未就绪 → 服装切换不发送（costume=%r）", name)
            action_log.record("costume.switch_result", to=name, ok=False,
                              error="pet_not_ready", source=str(source or ""))
            return {"ok": False, "error": "pet_not_ready", "costume": name}
        env = contracts.make(
            Msg.PET_MODEL_SET,
            character=str(self.character or ""),
            path="",
            format="moc",
            costume=name,
        )
        sent = await self._send_pet(env)
        if sent:
            self._pending_costume = name
            action_log.record("costume.switch_result", to=name, ok=True,
                              source=str(source or ""))
        else:
            action_log.record("costume.switch_result", to=name, ok=False,
                              error="not_sent", source=str(source or ""))
        log.info("[settings] 已请求 pet 运行期换装：costume=%r sent=%d", name, sent)
        return {"ok": bool(sent), "costume": name, "sent": sent}

    async def _demo_messages(self, peer: str) -> None:
        """``--demo``：pet 上线后自动发一条气泡 + 动作（M0 冒烟测试断言依赖它）。"""
        character = str(self.character)
        with contextlib.suppress(Exception):
            await self.server.send(contracts.pet_bubble(
                character, "嗯，我在这里。", ttl_ms=4000), peer=peer)
            await self.server.send(contracts.pet_action(
                character, "smile", source="demo"), peer=peer)
        log.info("[demo] 已发 pet.bubble + pet.action(smile, source=demo) → 等 pet.motion.finished")

    async def _send_pet(self, env: Envelope, *, quiet: bool = False) -> int:
        """发一条出站消息给 pet；没有 pet / 未就绪时丢弃并计数（不阻塞对话）。"""
        peer = self._pet_peer
        if not peer or not self._pet_ready.is_set():
            self._pet_dropped += 1
            if not quiet:
                log.debug("[pet] 无 pet，丢弃 %s", env.type)
            return 0
        try:
            return await self.server.send(env, peer=peer)
        except Exception:                                          # noqa: BLE001
            log.exception("[pet] 发送 %s 失败（忽略，对话继续）", env.type)
            return 0

    async def _heartbeat(self) -> None:
        seq = 0
        while True:
            await asyncio.sleep(3.0)
            if not self.server.clients:
                continue
            seq += 1
            with contextlib.suppress(Exception):
                await self.server.send(contracts.make(Msg.PING, seq=seq))

    # ------------------------------------------------------------------ #
    # 输入（stdin 线程 + S3a 语音事件 → 同一个输入队列）
    # ------------------------------------------------------------------ #
    def _start_stdin(self) -> None:
        if self._stdin_thread is not None or self._stdin_closed:
            return

        def reader() -> None:
            try:
                while True:
                    line = sys.stdin.readline()
                    if not line:
                        break
                    self._post_input(line.rstrip("\r\n"), "text")
            except Exception:                                      # noqa: BLE001
                log.debug("stdin 读线程异常", exc_info=True)
            finally:
                self._post_input(None, "eof")

        self._stdin_thread = threading.Thread(target=reader, name="host-stdin", daemon=True)
        self._stdin_thread.start()
        log.info("[input] 键盘输入已就绪（--chat；/exit 退出，输入新消息会打断当前回合）")

    def _listen_pause_set(self) -> set[str]:
        """惰性取「常听暂停来源」集合。

        task-24 在 ``__init__`` 里初始化了 ``_listen_pauses``；但测试/旧子类存在
        不经 ``Integration.__init__`` 的构造方式（如直接 ``__new__`` + 手塞字段），
        这里做防御式惰性初始化，避免 ``AttributeError``（2026-11-24 tts_recovery 回归）。
        """
        pauses = getattr(self, "_listen_pauses", None)
        if pauses is None:
            pauses = set()
            self._listen_pauses = pauses
        return pauses

    async def _pause_listen(self, reason: str) -> None:
        """暂停常听（引用计数）。2026-11-23 用户要求：模型准备/朗读回复期间不收音。

        多个来源取并集：如 ``turn``（整回合）与 ``tts``（播放段）同时存在时，
        只有最后一个来源释放才恢复采集，避免提前恢复被自听/环境音干扰。
        """
        pauses = self._listen_pause_set()
        pauses.add(str(reason))
        if len(pauses) != 1:
            log.debug("[听] 暂停来源 +%s（当前 %s）", reason, sorted(pauses))
            return
        if not getattr(self, "_listen_started", False) or getattr(self, "listen", None) is None:
            return
        try:
            await self.listen.set_paused(True)
            log.info("[听] 暂停常听（reason=%s）", reason)
        except Exception:                                      # noqa: BLE001
            log.warning("[voice] set_paused(True) 失败（忽略）", exc_info=True)

    async def _resume_listen(self, reason: str) -> None:
        """释放一个暂停来源；仍被其他来源占用则保持暂停。"""
        pauses = self._listen_pause_set()
        pauses.discard(str(reason))
        if pauses:
            log.debug("[听] 仍保持暂停（release=%s，剩 %s）", reason, sorted(pauses))
            return
        if not getattr(self, "_listen_started", False) or getattr(self, "listen", None) is None:
            return
        try:
            await self.listen.set_paused(False)
            log.info("[听] 恢复常听（release=%s）", reason)
        except Exception:                                      # noqa: BLE001
            log.warning("[voice] set_paused(False) 失败（忽略）", exc_info=True)

    def _echo_user(self, text: str) -> None:
        """语音输入的用户话术回显（2026-11-23）。基类打到 stdout；UI 模式覆写成聊天窗。"""
        body = str(text or "").strip()
        if not body:
            return
        try:
            log.info("[听] 用户说：%r", body)
            sys.stdout.write("你：" + body + "\n")
            sys.stdout.flush()
        except Exception:                                      # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # 会话结束补抽（task-24；自研，旧首脑第十七轮核证原版无此触发）
    # ------------------------------------------------------------------ #
    def _catchup_config(self) -> dict[str, int]:
        """读补抽配置（防御性：缺键/坏值回退旧首脑建议默认 600s / 4000 字 / 20 轮）。"""
        def _int(key: str, default: int, low: int, high: int) -> int:
            try:
                value = int(self.cfg.get(key, default) if self.cfg is not None else default)
            except (TypeError, ValueError):
                value = default
            return max(low, min(high, value))

        return {
            "idle_s": _int("memory.session_end_idle_s", 600, 0, 86400),
            "max_chars": _int("memory.session_catchup_max_chars", 4000, 200, 200000),
            "max_turns": _int("memory.session_catchup_max_turns", 20, 1, 200),
        }

    def _cancel_idle_catchup(self) -> None:
        task = self._idle_catchup_task
        self._idle_catchup_task = None
        if task is not None and not task.done():
            task.cancel()

    def _reset_session_catchup(self, conv_id: int = 0) -> None:
        """新会话 → 补抽额度重置（每会话最多 1 次）。"""
        self._catchup_conv_id = int(conv_id or 0)
        self._catchup_done = False
        self._cancel_idle_catchup()

    async def catchup_session(self, reason: str = "signal") -> dict[str, Any]:
        """会话结束补抽（task-24）：三信号任一命中时调用；**每会话最多 1 次、异步不阻塞**。

        0 token 部分：取当前 conv / 上次成功抽取水位 → 查水位之后的新消息 →
        合并 transcript（≤ ``session_catchup_max_chars`` 字 / ≤ ``session_catchup_max_turns`` 轮）→
        **有内容才**标记本会话已补抽 + 起后台 aux task（一次 ``run_catchup_async``）；立即返回快照 dict。
        无未抽消息 / 无模型 / 记忆关闭 → 直接返回且不调模型（0 token，不消耗额度）。
        """
        if self.brain is None:
            return {"status": "unavailable", "reason": str(reason or "signal")}
        snapshot: dict[str, Any] = {"reason": str(reason or "signal")}
        try:
            memory_enabled = (bool(self.cfg.get("memory.enabled", True))
                              if self.cfg is not None else True)
        except Exception:                                          # noqa: BLE001
            memory_enabled = True
        if not memory_enabled:
            return {"status": "disabled", **snapshot}
        cfg = self._catchup_config()
        snapshot.update(cfg)
        db = getattr(self.brain, "db", None)
        extractor = getattr(self.brain, "extractor", None)
        if db is None or extractor is None:
            return {"status": "no_extractor", **snapshot}
        try:
            conv_id = int(db.latest_conversation_id(self.character) or 0)
        except Exception:                                          # noqa: BLE001
            log.warning("[memory] 会话补抽：读取当前会话失败（忽略）", exc_info=True)
            return {"status": "db_error", **snapshot}
        if conv_id <= 0:
            return {"status": "no_conversation", **snapshot}
        snapshot["conv_id"] = conv_id
        if self._catchup_done and self._catchup_conv_id == conv_id:
            self._catchup_stats["skipped"] += 1
            log.info("[memory] 会话补抽跳过（%s）：conv_id=%d 本会话已补抽过（每会话最多 1 次）",
                     reason, conv_id)
            return {"status": "already_done", **snapshot}
        watermark = int(extractor.last_extracted_message_id(self.character) or 0)
        snapshot["watermark"] = watermark
        try:
            rows = db.messages_after(conv_id, watermark,
                                     limit=max(50, int(cfg["max_turns"]) * 2 + 10))
        except Exception:                                          # noqa: BLE001
            log.warning("[memory] 会话补抽：读取未抽消息失败（忽略）", exc_info=True)
            return {"status": "db_error", **snapshot}
        from host.memory.extractor import build_catchup_transcript
        transcript = build_catchup_transcript(
            rows, max_chars=int(cfg["max_chars"]), max_turns=int(cfg["max_turns"]))
        if not transcript:
            # 没有未抽新消息 → 0 token；**不消耗**本会话额度（之后真有内容还能补）
            self._catchup_stats["skipped"] += 1
            log.info("[memory] 会话补抽跳过（%s）：无未抽新消息（0 token；watermark=%d）",
                     reason, watermark)
            return {"status": "no_new_messages", **snapshot}
        # 每会话最多 1 次：先标记（即使后续 aux 失败也不在同一会话重试）
        self._catchup_conv_id = conv_id
        self._catchup_done = True
        last_message_id = int(rows[-1].get("id") or watermark)
        snapshot.update({
            "status": "dispatched", "messages": len(rows),
            "chars": len(transcript), "last_message_id": last_message_id,
        })
        self._catchup_stats["attempts"] += 1
        self._catchup_stats["dispatched"] += 1
        self._catchup_last_reason = str(reason or "signal")
        log.info("[memory] 会话结束补抽（%s）：conv_id=%d 未抽消息 %d 条 → transcript %d 字"
                 "（上限 %d 字 / %d 轮）→ 后台一次 aux（watermark %d → %d）",
                 reason, conv_id, len(rows), len(transcript),
                 cfg["max_chars"], cfg["max_turns"], watermark, last_message_id)
        character = self.character
        display_name = getattr(self.brain, "display_name", "") or ""

        async def _run_catchup() -> None:
            try:
                result = await extractor.run_catchup_async(
                    character, transcript,
                    source_message_id=last_message_id, display_name=display_name)
                if result.get("called"):
                    self._catchup_stats["calls"] += 1
                log.info("[memory] 会话补抽完成（%s）：called=%s added=%s deleted=%s reason=%s",
                         reason, result.get("called"), result.get("added"),
                         result.get("deleted"), result.get("reason"))
            except asyncio.CancelledError:
                raise
            except Exception:                                  # noqa: BLE001 —— 失败只日志
                log.warning("[memory] 会话补抽失败（忽略，不影响对话/关窗）", exc_info=True)

        try:
            task = asyncio.create_task(_run_catchup(), name="session-catchup")
        except RuntimeError:                                   # 无运行循环（理论上不会）
            log.debug("[memory] 会话补抽：无运行中的事件循环，跳过")
            return {"status": "no_loop", **snapshot}
        self._catchup_task = task
        self._aux_tasks.add(task)

        def _done(_task: asyncio.Task) -> None:
            self._aux_tasks.discard(_task)
            if self._catchup_task is _task:
                self._catchup_task = None

        task.add_done_callback(_done)
        return snapshot

    def _arm_idle_catchup(self) -> None:
        """信号③：最后一条消息后 ``memory.session_end_idle_s`` 秒空闲 = 会话结束（每轮收尾重置）。"""
        self._cancel_idle_catchup()
        if self.brain is None:
            return
        idle_s = self._catchup_config()["idle_s"]
        if idle_s <= 0:
            return

        async def _wait() -> None:
            try:
                await asyncio.sleep(float(idle_s))
                await self.catchup_session("idle_timeout")
            except asyncio.CancelledError:
                raise
            except Exception:                                  # noqa: BLE001
                log.warning("[memory] 空闲补抽异常（忽略）", exc_info=True)

        try:
            self._idle_catchup_task = asyncio.create_task(_wait(), name="idle-catchup")
        except RuntimeError:
            log.debug("[memory] 空闲补抽：无运行中的事件循环，跳过")

    def _notify_new_chat(self, conv_id: int) -> None:
        """「新聊天」通知钩子（UI 覆写成 inbox 事件；基类只记日志）。"""
        log.info("[chat] 新聊天通知（conv_id=%s）", conv_id)

    async def start_new_conversation(self) -> dict[str, Any]:
        """开始新聊天：结束当前会话上下文，开一个**新 conversation 行**。

        * 旧会话消息仍保留在 DB（``conversations``/``messages`` 不动）；
        * 长期记忆库按 ``character + user_key`` 全局存储，**不受会话切换影响**，
          新会话依旧能回忆（记忆注入逻辑本来就不按 conv 过滤）；
        * 记忆抽取水位 ``pending`` 跨会话累计（``note_turn`` 语义），不重置。
        """
        if self.brain is not None:
            with contextlib.suppress(Exception):
                await self._interrupt_active("新聊天", evidence=False)
        # task-24：信号②=会话切换 → 先在**旧会话**上补抽未抽消息（异步起 aux，不阻塞切换）
        with contextlib.suppress(Exception):
            await self.catchup_session("new_chat_switch")
        conv_id = 0
        try:
            conv_id = int(self.brain.db.create_conversation(self.character, title="新聊天"))
            log.info("[chat] 新聊天：新会话 conv_id=%d（旧会话保留；长期记忆继续生效）", conv_id)
        except Exception:                                      # noqa: BLE001
            log.warning("[chat] 新聊天创建会话失败（继续通知 UI 清屏）", exc_info=True)
        self._reset_session_catchup(conv_id)                   # 新会话 → 补抽额度重置
        # 用户操作日志：新会话（只记 conv_id，不记任何消息内容）。
        action_log.record("chat.new", conv_id=conv_id)
        self._notify_new_chat(conv_id)
        return {"conv_id": conv_id}

    def _post_input(self, text: Optional[str], source: str) -> None:
        """任意线程 → asyncio 输入队列（只投递，不碰状态）。"""
        q = self._input_q
        loop = self._loop
        if q is None or loop is None or not loop.is_running():
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(q.put_nowait, (text, source))

    def _on_voice_event(self, event: Any) -> None:
        """S3a 事件回调：在 pipeline 线程被调用，**只投递**（EventBackend 约定）。"""
        q = self._voice_events
        loop = self._loop
        if q is None or loop is None or not loop.is_running():
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(q.put_nowait, event)

    async def _voice_event_loop(self) -> None:
        while True:
            event = await self._voice_events.get()
            if event is None:
                return
            try:
                if isinstance(event, WakeEvent):
                    log.info("[听] 唤醒词命中：%r", event.keyword)
                elif isinstance(event, SpeechStart):
                    log.info("[听] 开口")
                elif isinstance(event, SpeechEnd):
                    log.info("[听] 说完：%.2fs", event.duration_s)
                elif isinstance(event, PartialTranscript):
                    log.info("[听] 部分转写：%r（只给 UI，不触发对话）", event.text)
                elif isinstance(event, FinalTranscript):
                    text = str(event.text or "").strip()
                    log.info("[听] 最终转写：%r lang=%s dur=%.2fs from_hotkey=%s",
                             text, event.lang, event.duration_s, event.from_hotkey)
                    if not text:
                        continue
                    if self.once:
                        log.info("[听] --once 模式忽略语音输入")
                        continue
                    source = "hotkey" if event.from_hotkey else "voice"
                    self._echo_user(text)                 # 2026-11-23：用户话术回显（UI 聊天窗）
                    self._post_input(text, source)
                else:
                    log.debug("[听] 事件 %r", type(event).__name__)
            except Exception:                                      # noqa: BLE001
                log.exception("[听] 事件处理失败（忽略）")

    async def _conversation_loop(self) -> None:
        assert self._input_q is not None
        while not self._stop.is_set():
            try:
                item = await asyncio.wait_for(self._input_q.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            text, source = item
            if text is None:                                       # stdin EOF
                self._stdin_closed = True
                if self.voice:
                    log.info("[input] stdin 关闭；继续等语音输入（Ctrl+C 退出）")
                    continue
                log.info("[input] stdin 关闭（EOF）→ 结束对话")
                break
            line = str(text).strip()
            if not line:
                continue
            if source == "text" and line.lower() in EXIT_WORDS:
                log.info("[input] 用户要求退出")
                break
            if source == "text" and line.startswith("/"):
                self._handle_command(line)
                continue
            await self._submit(line, source)
        # 收尾：等当前回合讲完（含语音），别把半句话掐掉
        await self._wait_current_turn(timeout=180.0)

    def _handle_command(self, line: str) -> None:
        if self.brain is None:
            print("（brain 未初始化）", flush=True)
            return
        if line == "/system":
            print(self.brain.system_prompt(), flush=True)
        elif line == "/vocab":
            vocab = self.brain.vocabulary()
            print(f"动作标签 {len(vocab.tags)} 个（{vocab.source}）：{'、'.join(vocab.tags)}", flush=True)
        elif line == "/usage":
            print(self.brain.usage_summary(), flush=True)
        else:
            print(f"未知命令：{line}（可用 /system /vocab /usage /exit）", flush=True)

    async def _serve(self) -> None:
        if self.chat:
            self._start_stdin()
        if self.chat or self.voice:
            if self.voice and not self.chat:
                log.info("[host] 语音会话模式（--voice）：说「小真白」唤醒；Ctrl+C 退出")
            await self._conversation_loop()
        else:
            log.info("[host] 总线模式（M0 兼容：只起 bus + 喂 pet）；Ctrl+C 退出")
            await self._stop.wait()

    async def _once_mode(self) -> None:
        log.info("[host] --once：跑一轮就退出（输入=%r）", self.once)
        if self.brain is None:
            log.error("[host] brain 未初始化，--once 无法对话")
            self._exit_code = 1
            return
        await self._submit(self.once, "text")
        await self._wait_current_turn(timeout=180.0)
        await self._drain_aux(timeout=10.0)

    # ------------------------------------------------------------------ #
    # 回合：UserTurn → 流式 delta → pet.bubble / pet.action / pet.emotion
    # ------------------------------------------------------------------ #
    async def _submit(self, text: str, source: str = "text") -> None:
        if not text:
            return
        # 用户操作日志：只记「发了一条消息」的元数据（channel + 字数），**不记正文**。
        action_log.record("chat.send",
                          channel="voice" if str(source) in ("voice", "hotkey") else "text",
                          chars=len(str(text)))
        # M4/D-049：用户交互时间（主动规则据此 3 分钟内静默；说话中也不主动）
        self._last_interaction_mono = time.monotonic()
        self._turn_origin = "companion" if str(source) == "companion" else "desktop"
        if self._turn_origin != "companion":
            self._companion_device_id = None
        if self._turn_task is not None and not self._turn_task.done():
            await self._interrupt_active("新输入" if source == "text" else "新的语音输入")
        self._abort_requested = False
        self._interrupt_scheduled = False
        self._turn_task = asyncio.create_task(self._run_turn_listening_paused(text, source),
                                              name="turn")

    async def _run_turn_listening_paused(self, text: str, source: str = "text") -> dict[str, Any]:
        """用户回合包装：模型准备/朗读回复期间暂停常听（2026-11-23 用户要求，可配置关闭）。

        配置：``asr.pause_while_replying``（默认 true）。暂停从收到用户输入开始，
        到「回复生成 + TTS 播放」整段结束（``_run_turn`` 返回）才恢复；
        与 TTS 播放段的 ``tts`` 暂停来源取并集，不会提前恢复。
        """
        pause = True
        try:
            pause = bool(self.cfg.get("asr.pause_while_replying", True))
        except Exception:                                      # noqa: BLE001
            pause = True
        if pause:
            await self._pause_listen("turn")
        try:
            return await self._run_turn(text, source)
        finally:
            if pause:
                await self._resume_listen("turn")
            # task-24：信号③=最后一条消息后空闲 N 秒 → 每轮收尾重置空闲补抽计时器
            self._arm_idle_catchup()

    async def _wait_current_turn(self, *, timeout: float = 180.0) -> None:
        task = self._turn_task
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            log.warning("[turn] 等待当前回合超时（%.0fs）", timeout)
        except Exception:                                          # noqa: BLE001 —— 已在回合里记过
            log.debug("[turn] 回合异常已记录", exc_info=True)

    async def _run_turn(self, text: str, source: str = "text") -> dict[str, Any]:
        """跑一轮：流式气泡 + 动作 + 情绪 + 语音；全程一个 ``trace``。"""
        if self.brain is None:
            return {}
        from host.brain.types import UserTurn

        self._turn_seq += 1
        n = self._turn_seq
        trace = contracts.new_trace()
        self._active_trace = trace
        self._abort_requested = False
        self._speak_end_interrupted = False
        self._reset_sync(turn_no=n, trace=trace)
        t0 = time.monotonic()
        log.info("[turn #%d] 开始 source=%s trace=%s user=%r", n, source, trace, text)

        done: dict[str, Any] = {}
        emitted = ""
        self._echoed = False
        # D-006j：本回合会不会真出声（与 ``_speak_or_skip`` 同一判定）。有语音时流式期
        # **只累计文本/动作**，气泡与动作/表情都压到 ``SpeakStart`` 与语音开播同一刻。
        voice_expected = self._voice_expected()
        try:
            turn = UserTurn(text=text, source=source, trace=trace, character=self.character)
            async for delta in self.brain.handle_turn(turn):
                kind = delta.kind
                if kind == "text":
                    emitted += delta.text
                    self._echo(delta.text)      # 聊天窗文本照旧**提前**流式显示（用户需求不变）
                    comp = getattr(self, "companion", None)
                    if comp is not None and getattr(self, "_turn_origin", "desktop") == "companion":
                        self._spawn_aux(comp.emit_generation_delta(
                            turn_id=f"turn-{n}", text=delta.text, done=False,
                            character_id=self.character, trace=trace,
                            device_id=getattr(self, "_companion_device_id", None),
                        ))
                    if not voice_expected:
                        # 无语音路径（旧行为）：流式期照旧 append 气泡
                        await self._send_pet(contracts.pet_bubble(
                            self.character, delta.text,
                            ttl_ms=self._bubble_ttl(), mode="append", trace=trace), quiet=True)
                    # 有语音路径：不刷气泡，等 SpeakStart 一次性出（D-006j）
                elif kind == "action":
                    if voice_expected:
                        # D-006j：动作也压到 SpeakStart 与气泡/语音同刻发（用户：动作/表情也要同步）
                        self._sync.setdefault("deferred_actions", []).append(str(delta.tag or ""))
                        log.debug("[turn #%d] 有语音预期：动作 %r 暂存到 SpeakStart（trace=%s）",
                                  n, delta.tag, trace)
                        continue
                    try:
                        env = self.brain.action_envelope(delta.tag, trace=trace, source=source)
                    except Exception:                              # noqa: BLE001
                        log.exception("[turn #%d] 组装 pet.action 失败（忽略）", n)
                        continue
                    await self._send_pet(env)
                    self._sync["action_sent"] = True
                    log.info("[turn #%d] 动作 → pet.action tag=%r trace=%s", n, delta.tag, trace)
                elif kind == "error":
                    log.warning("[turn #%d] brain error: %s", n, delta.text)
                elif kind == "thinking":
                    log.debug("[turn #%d] 思考：%s", n, delta.text)
                elif kind == "done":
                    done = dict(delta.data or {})
        except asyncio.CancelledError:
            log.info("[turn #%d] 被取消（打断）trace=%s", n, trace)
            self._echo_end()
            raise
        except Exception:                                          # noqa: BLE001
            log.exception("[turn #%d] 回合异常（本轮作废，对话继续）", n)
            self._echo_end()
            self._schedule_voiceless_idle(n)           # D-006n ③：发过动作就别让宠物卡在动作末帧
            return {}

        self._echo_end()
        outcome = str(done.get("outcome") or "")
        interrupted = bool(done.get("interrupted")) or self._abort_requested
        final = str(done.get("text") or "")
        usage = done.get("usage") or {}
        log.info(
            "[turn #%d] 收尾 outcome=%s trace=%s 首字=%sms 总=%sms in=%s hit=%s out=%s actions=%s",
            n, outcome, trace, done.get("first_text_ms"), done.get("latency_ms"),
            usage.get("prompt_tokens"), usage.get("prompt_cache_hit_tokens"),
            usage.get("completion_tokens"), done.get("actions"),
        )
        # 聊天窗必须**在 TTS 之前**拿到权威终稿：_run_turn 会同步 await 播放，
        # 等返回再发 turn_done 会让文字拖到语音播完才补全（用户实测）。UI 子类覆盖此钩子。
        if final and outcome == "ok":
            self._notify_assistant_final(final)
            comp = getattr(self, "companion", None)
            if comp is not None and getattr(self, "_turn_origin", "desktop") == "companion":
                self._spawn_aux(comp.emit_generation_delta(
                    turn_id=f"turn-{n}", text="", done=True,
                    character_id=self.character, trace=trace,
                    device_id=getattr(self, "_companion_device_id", None),
                ))

        if interrupted or outcome == "interrupted":
            log.info("[turn #%d] 已打断：不再发终稿气泡/情绪/语音（trace=%s）", n, trace)
            # D-006n ③：开播前被打断（动作已发但没 SpeakStart）→ 延迟回 idle，别停在动作末帧
            self._schedule_voiceless_idle(n)
            return done

        # D-006j（task-9）用户需求：「聊天框文本可以提前出现，但气泡和语音还是一起出现；
        # 动作和表情也要和气泡、语音同步」。所以：
        #   * 有语音预期且本回合会出声 → 流式期已**只累计**文本/动作；这里把终稿文本与 emotion
        #     挂到 ``_sync``，等 ``_tts_event_loop`` 收到 ``SpeakStart``（真正开播）时一次性发
        #     动作 → 表情 → 气泡（同刻），``SpeakEnd`` 后回 ``idle01``；
        #   * 无语音路径 / 本回合最终不会出声（outcome≠ok、无 final、已被新回合顶掉）→
        #     回放旧行为：终稿气泡 + 情绪在收尾各自发（动作已在流式期发过）。
        voice_expected = self._voice_expected()
        will_speak = outcome == "ok" and bool(final) and self._turn_seq == n
        # D-006n ⑤：本回合情绪（含 expression_tags）留给收尾判断「回待机是否恢复常驻表情」
        self._sync["emotion"] = dict(done.get("emotion") or {})
        if voice_expected and will_speak:
            self._sync["text"] = final
            self._sync["source"] = source
            log.info("[sync] 本回合有语音预期 → 流式期不刷气泡；动作/表情/气泡等 SpeakStart "
                     "同刻发（trace=%s）", trace)
            spoke = int(await self._speak_or_skip(final, done, trace=trace, turn_no=n) or 0)
            if not spoke and not self._sync.get("speak_started"):
                # 兜底（TTS 被 policy 跳过 / 开播前打断 / speak 异常）：回放旧行为，
                # 气泡、情绪、被暂存的动作都不丢（只要文字，没语音时气泡照常出）
                await self._emit_turn_fallback(trace=trace, turn_no=n, source=source)
        else:
            await self._emit_turn_bubble(final, trace=trace, turn_no=n)
            await self._emit_turn_emotion(done, trace=trace, turn_no=n)
            # 语音：只有 outcome=ok 且 TTS 就绪才出声；否则只出文字
            if will_speak:
                await self._speak_or_skip(final, done, trace=trace, turn_no=n)
            else:
                log.info("[turn #%d] outcome=%s → 不出声（只出文字）", n, outcome or "-")

        # D-006n ③：本回合发过动作但最终没有 SpeakStart（无语音/被跳过/开播前打断）→
        # 延迟 800ms 回 idle01（幂等；有语音的回合会在 SpeakEnd 路径收尾，这里让位）
        self._schedule_voiceless_idle(n)
        if self._abort_requested:
            log.info("[turn #%d] 语音播放期间被打断（trace=%s）", n, trace)
        log.debug("[turn #%d] 结束（%.0f ms）", n, _elapsed_ms(t0))
        return done

    def _notify_assistant_final(self, text: str) -> None:
        """权威终稿钩子（基类无 UI，空实现；UI 子类在 TTS 前推给聊天窗）。"""
        return None

    def _notify_tts_message_meta(
        self,
        *,
        text: str,
        cache_key: str,
        style_caption: str,
        speed: float,
        spoken: bool,
    ) -> None:
        """TTS 播完后把可重播元数据推给聊天窗（UI 子类覆写；基类空实现）。"""
        _ = (text, cache_key, style_caption, speed, spoken)

    def _notify_replay_status(self, text: str, *, ok: bool = True) -> None:
        """重播状态/非阻塞提示推给聊天窗（UI 子类覆写；基类空实现）。"""
        _ = (text, ok)

    def _echo(self, text: str) -> None:
        """干净增量打到 stdout（聊天窗的等价物）；日志走 stderr，互不污染。"""
        if not text:
            return
        self._echoed = True
        sys.stdout.write(text)
        sys.stdout.flush()

    def _echo_end(self) -> None:
        if self._echoed:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._echoed = False

    def _bubble_ttl(self) -> int:
        try:
            return int(self.cfg.get("ui.bubble_ttl_ms", 6000) or 6000)
        except Exception:                                          # noqa: BLE001
            return 6000

    # ------------------------------------------------------------------ #
    # D-006n（task-11）：配置读取（缺省即 DEFAULTS；测试可覆盖以跑快）
    # ------------------------------------------------------------------ #
    def _cfg_int(self, key: str, default: int) -> int:
        try:
            return int(self.cfg.get(key, default) or default)
        except Exception:                                          # noqa: BLE001 —— 配置坏了按默认
            return int(default)

    def _cfg_float(self, key: str, default: float) -> float:
        try:
            return float(self.cfg.get(key, default) or default)
        except Exception:                                          # noqa: BLE001
            return float(default)

    # -- M4/D-049：感知/主动的配置读取（坏配置按默认，不抛）--------------------------
    def _cfg_bool_any(self, key: str, default: bool) -> bool:
        if self.cfg is None:
            return bool(default)
        try:
            value = self.cfg.get(key, default)
        except Exception:                                          # noqa: BLE001
            return bool(default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on", "enabled")

    def _cfg_float_any(self, key: str, default: float) -> float:
        if self.cfg is None:
            return float(default)
        try:
            value = self.cfg.get(key, default)
        except Exception:                                          # noqa: BLE001
            return float(default)
        if value is None:
            return float(default)
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    def _action_tail_ms(self) -> int:
        """② 动作末帧余量：``SpeakEnd`` 后延迟这么久再发 ``idle01``（缺省 1150ms；原 400ms，用户 2026-11-23 要求语音结束后 +0.75s）。"""
        return max(0, self._cfg_int("pet.action_tail_ms", 1150))

    def _bubble_sync_ttl(self) -> int:
        """④ ``SpeakStart`` 气泡 ttl：够长，保证整段语音朗读期间气泡不消失（缺省 30000ms）。"""
        return max(1, self._cfg_int("ui.bubble_sync_ttl_ms", 30000))

    def _bubble_after_speech_ms(self) -> int:
        """④ ``SpeakEnd`` 后气泡短 ttl：说完话约这么久淡出（缺省 1200ms）。"""
        return max(1, self._cfg_int("ui.bubble_after_speech_ms", 1200))

    def _voiceless_idle_ms(self) -> int:
        """③ 有动作但没语音的回合：收尾延迟这么久回 ``idle01``（缺省 800ms）。"""
        return max(0, self._cfg_int("pet.voiceless_idle_ms", 800))

    def _idle_expression_delay_ms(self) -> int:
        """⑤ ``idle01`` 之后延迟这么久再恢复常态表情（缺省 1150ms；原 400ms，用户 2026-11-23 要求语音结束后 +0.75s）。"""
        return max(0, self._cfg_int("pet.idle_expression_restore_ms", 400))

    def _idle_expression_name(self) -> str:
        """⑤ 回待机恢复的常态表情（``pet.idle_expression``，缺省 smile01，持久 hold）。"""
        try:
            return str(self.cfg.get("pet.idle_expression", "smile01") or "smile01")
        except Exception:                                          # noqa: BLE001
            return "smile01"

    def _tts_retry_interval_s(self) -> float:
        """① TTS 自愈重试间隔（缺省 15s/次）。"""
        return max(0.01, self._cfg_float("voice.tts_retry_interval_s", 15.0))

    def _tts_retry_max(self) -> int:
        """① TTS 自愈最多重试次数（缺省 20 次 ≈ 5 分钟）。"""
        return max(1, self._cfg_int("voice.tts_retry_max", 20))

    def _tts_on_demand_throttle_s(self) -> float:
        """① ``_speak_or_skip`` 按需 prepare 的节流（缺省 ≥10s/次，避免暴扫）。"""
        return max(0.0, self._cfg_float("voice.tts_on_demand_throttle_s", 10.0))

    # ------------------------------------------------------------------ #
    # D-006j（task-9）：气泡/动作/表情与语音**同时刻**出现（SpeakStart 同步发）
    # ------------------------------------------------------------------ #
    def _voice_expected(self) -> bool:
        """本回合是否**预期会出声**：与 :meth:`_speak_or_skip` 里判定 TTS 可用的条件完全同一套。

        成立时流式期不刷气泡（只累计文本/动作），等 ``SpeakStart`` 与语音同刻发；
        但最终可能被 policy 跳过（短句/服务不在/翻译失败）→ 那时走收尾兜底（照旧出气泡）。
        """
        return bool(self._tts_enabled and self._tts_ready and self.tts is not None)

    def _reset_sync(self, *, turn_no: int, trace: str) -> None:
        """新回合开始：重建同步状态（上一回合的 idle/SpeakEnd 标记不让它串轮）。"""
        self._sync = {
            "n": int(turn_no),
            "trace": str(trace),
            "source": "",
            "text": "",                  # 收尾后的最终干净文本（SpeakStart 时进气泡）
            "emotion": {},               # done["emotion"]（SpeakStart 时发 pet.emotion）
            "deferred_actions": [],      # 有语音时流式期暂存的动作标签
            "action_sent": False,        # 本回合是否已发过 pet.action（SpeakEnd 回 idle 的依据）
            "emotion_sent": False,
            "bubble_sent": False,
            "bubble_text": "",           # 本回合已出气泡的文本（D-006n ④ SpeakEnd 同文本收尾用）
            "bubble_after_sent": False,  # D-006n ④ SpeakEnd 后的短 ttl replace（幂等一次）
            "speak_started": False,      # SpeakStart 幂等：同回合只同步发一次
            "speak_ended": False,
            "idle_sent": False,          # SpeakEnd 幂等：同回合只回一次 idle
        }

    def _sync_action_tags(self) -> list[str]:
        """本回合「最终动作」：优先 emotion 包 refine 后的 ``motion_tags[0]``，其次流式期暂存的动作。

        D-043 之后 emotion 包里的 ``motion_tags`` 已经过 ``refine_for_display`` 收敛（单个动作）；
        LLM 显式给动作时 refine 会把 ``motion_tags`` 清空、动作仍是 brain 解析出的 tag
        → 这时用 ``deferred_actions``（流式期暂存，未在流式期发出）。
        """
        emotion = dict(self._sync.get("emotion") or {})
        motion_tags = [str(t) for t in (emotion.get("motion_tags") or []) if str(t)]
        if motion_tags:
            return motion_tags[:1]
        return [str(t) for t in (self._sync.get("deferred_actions") or []) if str(t)]

    async def _emit_sync_action(self, tag: str, *, trace: str, source: str, via: str) -> bool:
        """发一条 ``pet.action`` 并记下「本回合已发过动作」（SpeakEnd 回 idle / 去重依据）。"""
        try:
            env = contracts.pet_action(self.character, tag, source=source, trace=trace)
        except Exception:                                          # noqa: BLE001
            log.exception("[sync] 组装 pet.action 失败（忽略，tag=%r）", tag)
            return False
        await self._send_pet(env)
        self._sync["action_sent"] = True
        log.info("[sync] 动作 → pet.action tag=%r source=%s via=%s trace=%s",
                 tag, source, via, trace)
        return True

    async def _emit_turn_bubble(self, final: str, *, trace: str, turn_no: int) -> None:
        """气泡终稿（``replace``）：流式增量可能有收尾清理差异，这里补一条完整台词（S2 整条替换）。

        无语音路径 / 语音兜底都走这里（有语音且开播时由 :meth:`_sync_on_speak_start` 发）。
        """
        if not final:
            return
        await self._send_pet(self.brain.bubble_envelope(
            final, trace=trace, ttl_ms=self._bubble_ttl(), mode="replace"))
        self._sync["bubble_sent"] = True
        self._sync["bubble_text"] = final
        log.info("[turn #%d] 气泡终稿 → pet.bubble(replace) %d 字 ttl=%dms trace=%s：%r",
                 turn_no, len(final), self._bubble_ttl(), trace, final)

    def _emotion_envelope_for_send(self, emotion: Any, *, trace: str) -> Any:
        """组装 ``pet.emotion``；``emotion.window_fx_enabled`` 关闭（用户 2026-11-20 拍板）时抑制整窗动效。

        背景：整窗动效（hop/back/settle/shake）是原版 BandoriPet 还原，但用户在真机上更希望
        画面稳定 → 默认关闭；pet 侧实现保留，改 config 即可恢复。
        """
        env = self.brain.emotion_envelope(emotion, trace=trace)
        if env is not None and not bool(self.cfg.get("emotion.window_fx_enabled", False)):
            env = self.brain.emotion_envelope(emotion, trace=trace, window_fx="")
        return env

    async def _emit_turn_emotion(self, done: dict[str, Any], *, trace: str,
                                 turn_no: int) -> bool:
        """情绪：非空才发（D-007）；``emotion_envelope`` 无信号返回 ``None`` → 跳过。"""
        try:
            env = self._emotion_envelope_for_send(done.get("emotion"), trace=trace)
        except Exception:                                          # noqa: BLE001
            log.exception("[turn #%d] 组装 pet.emotion 失败（忽略）", turn_no)
            env = None
        if env is None:
            log.info("[turn #%d] 本轮无情绪信号 → 不发 pet.emotion（D-007）", turn_no)
            return False
        await self._send_pet(env)
        self._sync["emotion_sent"] = True
        ep = env.payload or {}
        log.info("[turn #%d] 情绪 → pet.emotion intensity=%s motions=%s expressions=%s fx=%r trace=%s",
                 turn_no, ep.get("intensity"), ep.get("motion_tags"),
                 ep.get("expression_tags"), ep.get("window_fx"), trace)
        return True

    async def _emit_turn_fallback(self, *, trace: str, turn_no: int, source: str) -> None:
        """有语音预期、但本回合最终**没有** ``SpeakStart`` → 回放旧行为，别丢消息。

        场景：TTS 被 policy 跳过（短句/服务不在/翻译失败）、开播前被打断、``speak`` 异常。
        顺序照旧：动作（流式期被暂存的）→ 终稿气泡（replace）→ 情绪。
        """
        log.info("[turn #%d] 有语音预期但没有 SpeakStart（policy 跳过/开播前打断）→ "
                 "收尾兜底发 动作/气泡/情绪（回放旧行为，trace=%s）", turn_no, trace)
        if not self._sync.get("action_sent"):
            for tag in self._sync_action_tags():
                if not await self._emit_sync_action(
                        tag, trace=trace, source=source or "chat", via="fallback"):
                    break
        await self._emit_turn_bubble(str(self._sync.get("text") or ""),
                                     trace=trace, turn_no=turn_no)
        fallback_emotion = {"emotion": dict(self._sync.get("emotion") or {})}
        if self._sync.get("action_sent") and fallback_emotion["emotion"].get("motion_tags"):
            # D-006p：同 SpeakStart 路径——动作已单独发过，emotion 不再带 motion_tags（防双播）。
            fallback_emotion["emotion"]["motion_tags"] = []
        await self._emit_turn_emotion(
            fallback_emotion, trace=trace, turn_no=turn_no)

    async def _sync_on_speak_start(self, event: SpeakStart) -> None:
        """``SpeakStart`` = **语音真正开播的时刻** → 动作/表情/气泡一次性同一批发出（D-006j）。

        顺序写死：**动作 → 表情 → 气泡**（用户 20:20：动作和表情也要和气泡、语音同步）。
        幂等：同一回合同一批只发一次（重复 ``SpeakStart`` 不刷第二条气泡）；
        ``_sync["action_sent"]`` 为真时不重复发动作（流式期/兜底已发过）。
        """
        sync = self._sync
        if not sync or sync.get("speak_started"):
            return
        text = str(sync.get("text") or "")
        if not text:
            return                        # 没有待同步的回合（陈旧事件）→ 不抢发
        sync["speak_started"] = True
        trace = str(sync.get("trace") or self._active_trace or "")
        action_desc = "-"
        action_tags: list[str] = []
        if not sync.get("action_sent"):
            action_tags = self._sync_action_tags()
            for tag in action_tags:
                await self._emit_sync_action(tag, trace=trace, source="system", via="speakstart")
            if action_tags:
                action_desc = ",".join(action_tags)
        emotion = dict(sync.get("emotion") or {})
        emotion_desc = "-"
        if not sync.get("emotion_sent") and emotion:
            if action_tags:
                # D-006p（2026-11-19 真机日志 16:48:32 发现）：动作已经作为独立 ``pet.action`` 发过，
                # emotion 包里再带 ``motion_tags`` 会让 pet 的 ``_handle_emotion`` **再播一次同一动作**
                # （日志里 `action tag='smile01' source=system` 紧跟 `action tag='smile01' source=emotion`）。
                # → 发 emotion 前把 motion_tags 清掉，只保留表情/强度/整窗动效。
                emotion = dict(emotion)
                emotion["motion_tags"] = []
            try:
                env = self._emotion_envelope_for_send(emotion, trace=trace)
            except Exception:                                      # noqa: BLE001
                log.exception("[sync] 组装 pet.emotion 失败（忽略）")
                env = None
            if env is not None:
                await self._send_pet(env)
                sync["emotion_sent"] = True
                ep = env.payload or {}
                emotion_desc = "%s(intensity=%s motions=%s expressions=%s fx=%r)" % (
                    str(emotion.get("emotion") or "-"), ep.get("intensity"),
                    ep.get("motion_tags"), ep.get("expression_tags"), ep.get("window_fx"))
        # 气泡：最终干净文本（整段回复；v1 已知取舍——不是逐句滚动，见 docs/progress-S6.md §8.11）
        # D-006n ④（task-11）：ttl 用 ``ui.bubble_sync_ttl_ms``（缺省 30000ms）→ 朗读期间不提前淡出；
        # ``SpeakEnd`` 时再用短 ttl replace 一条同文本，让「气泡时长 ≈ 语音时长」。
        if not sync.get("bubble_sent"):
            bubble_ttl = self._bubble_sync_ttl()
            try:
                env = contracts.pet_bubble(
                    self.character, text, ttl_ms=bubble_ttl,
                    mode="replace", trace=trace)
            except Exception:                                      # noqa: BLE001
                log.exception("[sync] 组装 pet.bubble 失败（忽略）")
                env = None
            if env is not None:
                await self._send_pet(env)
                sync["bubble_sent"] = True
                sync["bubble_text"] = text
                log.info("[bubble] 与语音同步出气泡（SpeakStart）%d 字 ttl=%dms trace=%s：%r",
                         len(text), bubble_ttl, trace, text)
        log.info("[sync] SpeakStart 同步发 action/emotion/bubble（action=%s emotion=%s）",
                 action_desc, emotion_desc)

    async def _emit_bubble_after_speech(self, sync: dict[str, Any], *, trace: str) -> None:
        """D-006n ④（task-11）：``SpeakEnd``（含 interrupted）→ 同文本气泡用短 ttl 收尾。

        开播时气泡 ttl 是 ``ui.bubble_sync_ttl_ms``（30000ms）→ 朗读中不消失；
        语音一结束立刻 replace 成 ``ui.bubble_after_speech_ms``（缺省 1200ms）→ 约 1.2s 后淡出，
        这样「气泡显示时长 ≈ 语音时长」（用户 16:54 需求）。无语音旧路径不走这里。
        """
        if not sync.get("bubble_sent"):
            return
        text = str(sync.get("text") or sync.get("bubble_text") or "")
        if not text:
            return
        ttl_ms = self._bubble_after_speech_ms()
        try:
            env = contracts.pet_bubble(
                self.character, text, ttl_ms=ttl_ms, mode="replace", trace=trace)
        except Exception:                                          # noqa: BLE001
            log.exception("[bubble] 组装语音结束后的 pet.bubble 失败（忽略）")
            return
        await self._send_pet(env)
        log.info("[bubble] 语音结束 → 气泡收尾 replace ttl=%dms（气泡时长≈语音时长，"
                 "%d 字 trace=%s）：%r", ttl_ms, len(text), trace, text)

    async def _send_idle_action(self, *, trace: str, via: str) -> bool:
        """发一条 ``pet.action(tag="idle01", source="system")`` 让宠物回待机（幂等由调用方保证）。"""
        try:
            env = contracts.pet_action(self.character, "idle01", source="system", trace=trace)
        except Exception:                                          # noqa: BLE001
            log.exception("[sync] 组装 idle pet.action 失败（忽略，via=%s）", via)
            return False
        sent = await self._send_pet(env)
        return bool(sent)

    async def _restore_expression_after_idle(self, sync: dict[str, Any], *, trace: str) -> None:
        """D-006n ⑤（task-11）：回待机后恢复常态表情 / 有附加表情则保持不动。

        * 本回合 ``emotion["expression_tags"]`` 为空 → ``idle01`` 后再等
          ``pet.idle_expression_restore_ms``（缺省 1150ms；原 400ms，用户 2026-11-23 要求语音结束后 +0.75s）发 ``pet.expression(name=smile01)``
          （``hold_ms`` 缺省 = **持久**，下一次新表情来时由 pet 侧清除/替换）；
        * 有附加表情（如 bye01+smile01 / uziuzi03+smile02）→ **host 不发覆盖**，让 pet 端持久保持
          （D-006n 起 pet 侧对 ``source=system``/idle01 的动作不再清表情）。
        """
        emotion = dict(sync.get("emotion") or {})
        extra = [str(tag) for tag in (emotion.get("expression_tags") or []) if str(tag)]
        if extra:
            log.info("[sync] 有附加表情 %s → 保持（不发 pet.expression 覆盖，trace=%s）",
                     ",".join(extra), trace)
            return
        delay_ms = self._idle_expression_delay_ms()
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        if self._sync is not sync:                     # 新回合已开始 → 不抢发旧回合的表情
            return
        name = self._idle_expression_name()
        try:
            # hold_ms 省略 = None = 持久保持（契约里 hold_ms 是可选字段，见 pet/bridge.py）
            env = contracts.make(Msg.PET_EXPRESSION, trace=trace,
                                 character=self.character, name=name)
        except Exception:                                          # noqa: BLE001
            log.exception("[sync] 组装 pet.expression 失败（忽略）")
            return
        await self._send_pet(env)
        log.info("[sync] 无附加表情 → 回待机恢复 %s（idle01 后 %.0fms，持久，trace=%s）",
                 name, delay_ms, trace)

    def _schedule_voiceless_idle(self, turn_no: int) -> None:
        """D-006n ③（task-11）：本回合发过 ``pet.action`` 但**没有 SpeakStart** → 收尾延迟回 idle。

        覆盖：TTS 未就绪 / 被 policy 跳过 / ``--no-tts`` / 开播前打断。没动作的回合**不发**
        （发 idle 只会白打断 pet 的表情保持）。延迟 ``pet.voiceless_idle_ms``（缺省 800ms），
        后台任务里再做一次幂等/串轮检查。
        """
        sync = self._sync
        if not sync or sync.get("n") != turn_no:
            return
        if not sync.get("action_sent") or sync.get("speak_started") or sync.get("idle_sent"):
            return
        self._spawn_aux(self._emit_voiceless_idle(turn_no))

    async def _emit_voiceless_idle(self, turn_no: int) -> None:
        """③ 的后台任务：延迟 ``pet.voiceless_idle_ms`` 后回 ``idle01``（幂等 + 串轮保护）。"""
        sync = self._sync
        if not sync or sync.get("n") != turn_no:
            return
        if not sync.get("action_sent") or sync.get("speak_started") or sync.get("idle_sent"):
            return
        delay_ms = self._voiceless_idle_ms()
        trace = str(sync.get("trace") or self._active_trace or "")
        log.info("[sync] 有动作但没有 SpeakStart → %.0fms 后回 idle（无语音回合兜底）trace=%s",
                 delay_ms, trace)
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        # 睡醒后再判一次：新回合已开始 / 语音其实开播了（由 SpeakEnd 路径收尾）→ 让位
        if self._sync is not sync or sync.get("speak_started") or sync.get("idle_sent"):
            return
        sync["idle_sent"] = True
        if not await self._send_idle_action(trace=trace, via="voiceless"):
            return
        log.info("[sync] 无语音回合收尾 → idle01 已发（%.0fms 后，tag=idle01 source=system "
                 "trace=%s）", delay_ms, trace)
        await self._restore_expression_after_idle(sync, trace=trace)

    async def _sync_on_speak_end(self, event: SpeakEnd) -> None:
        """``SpeakEnd``（含 interrupted）后的收尾（D-006j + D-006n，每回合恰好一次）。

        * ④ 先发同文本短 ttl 气泡（气泡时长≈语音时长）；
        * ② 只有本回合**真发过动作**才回 ``idle01``（没动作时发 idle 只会白打断表情保持），
          且先等 ``pet.action_tail_ms``（缺省 1150ms；原 400ms，用户 2026-11-23 要求语音结束后 +0.75s）**动作末帧余量**再发；
        * ⑤ 回待机后恢复常态表情（无附加表情 → smile01；有附加表情 → 保持不动）。
        首条 ``SpeakEnd`` 到达即处理（hybrid 批量播放只有一个 ``SpeakEnd``），重复事件幂等。
        """
        sync = self._sync
        if not sync:
            return
        sync["speak_ended"] = True
        trace = str(sync.get("trace") or self._active_trace or "")
        # ④ 语音结束（含 interrupted）→ 气泡短 ttl replace（幂等一次）
        if not sync.get("bubble_after_sent"):
            sync["bubble_after_sent"] = True
            await self._emit_bubble_after_speech(sync, trace=trace)
        # ② 动作末帧余量 → idle01（没有动作的回合不回 idle）
        if sync.get("idle_sent") or not sync.get("action_sent"):
            return
        sync["idle_sent"] = True
        tail_ms = self._action_tail_ms()
        if tail_ms > 0:
            await asyncio.sleep(tail_ms / 1000.0)
        if self._sync is not sync:                     # 新回合已开始 → 旧回合的 idle 不再补发
            return
        if not await self._send_idle_action(trace=trace, via="speak-end"):
            return
        log.info("[sync] SpeakEnd 回 idle（%.1fs 后）tag=idle01 source=system "
                 "interrupted=%s trace=%s", tail_ms / 1000.0, bool(event.interrupted), trace)
        # ⑤ 回待机后恢复常态表情 / 有附加表情保持
        await self._restore_expression_after_idle(sync, trace=trace)

    # ------------------------------------------------------------------ #
    # 语音：说（S3b）
    # ------------------------------------------------------------------ #
    def _on_tts_event(self, event: Any) -> None:
        """S3b 事件回调：在播放线程被调用，**只投递**。"""
        q = self._tts_events
        loop = self._loop
        if q is None or loop is None or not loop.is_running():
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(q.put_nowait, event)

    async def _tts_event_loop(self) -> None:
        from host.voice.service_speak import lip_envelope

        while True:
            event = await self._tts_events.get()
            if event is None:
                return
            try:
                if isinstance(event, SpeakStart):
                    log.info("[voice] SpeakStart utterance=%s（开始出声 → 已暂停常听防自听）",
                             event.utterance_id)
                    # D-006j（task-9）：语音开播同刻把 动作/表情/气泡 一次性发出
                    await self._sync_on_speak_start(event)
                elif isinstance(event, LipFrame):
                    await self._send_lip(lip_envelope, event)
                elif isinstance(event, SpeakEnd):
                    self._speak_end_total += 1
                    self._speak_end_interrupted = bool(event.interrupted)
                    log.info("[voice] SpeakEnd utterance=%s interrupted=%s played=%.2fs",
                             event.utterance_id, event.interrupted, event.played_s)
                    # D-006j（task-9）：播完（含被打断）→ 让宠物回 idle（幂等一次）
                    await self._sync_on_speak_end(event)
                else:
                    log.debug("[voice] TTS 事件 %r", type(event).__name__)
            except asyncio.CancelledError:
                raise
            except Exception:                                      # noqa: BLE001
                log.exception("[voice] TTS 事件处理失败（忽略）")

    async def _send_lip(self, lip_envelope: Any, frame: LipFrame) -> None:
        """``LipFrame`` → ``pet.lip``（唯一构造点 ``lip_envelope``）→ 发总线 + 区间日志。"""
        env = lip_envelope(self.character, frame)
        await self._send_pet(env, quiet=True)
        self._lip_total += 1
        self._lip_sent += 1
        # --log-level DEBUG 时逐帧留发送时刻：排查「pet 侧迟到丢帧」到底是发送抖动还是接收问题
        if log.isEnabledFor(logging.DEBUG):
            log.debug("[lip#] at=%.4f seq=%s send_mono=%.6f", float(frame.at or 0.0),
                      frame.seq, time.monotonic())
        self._record_lip_window(frame)

    def _record_lip_window(self, frame: LipFrame) -> None:
        mono = time.monotonic()
        if self._lip_prev_mono:
            self._lip_intervals.append(mono - self._lip_prev_mono)
        self._lip_prev_mono = mono
        self._lip_last_mono = mono

        w = self._lip_win
        if w is None:
            w = self._lip_win = {
                "n": 0, "at_min": None, "at_max": None,
                "lv_min": None, "lv_max": None, "fm_min": None, "fm_max": None,
                "seq_min": None, "seq_max": None,
            }
        w["n"] += 1
        at = frame.at
        if at is not None:
            w["at_min"] = at if w["at_min"] is None else min(w["at_min"], at)
            w["at_max"] = at if w["at_max"] is None else max(w["at_max"], at)
        if frame.seq is not None:
            w["seq_min"] = frame.seq if w["seq_min"] is None else min(w["seq_min"], frame.seq)
            w["seq_max"] = frame.seq if w["seq_max"] is None else max(w["seq_max"], frame.seq)
        w["lv_min"] = frame.level if w["lv_min"] is None else min(w["lv_min"], frame.level)
        w["lv_max"] = frame.level if w["lv_max"] is None else max(w["lv_max"], frame.level)
        w["fm_min"] = frame.form if w["fm_min"] is None else min(w["fm_min"], frame.form)
        w["fm_max"] = frame.form if w["fm_max"] is None else max(w["fm_max"], frame.form)

        if w["n"] % LIP_LOG_EVERY == 0:
            self._flush_lip_window(final=False)

    def _flush_lip_window(self, *, final: bool) -> None:
        w, self._lip_win = self._lip_win, None
        if not w or not w["n"]:
            return
        at_txt = ("-" if w["at_min"] is None
                  else f"{w['at_min']:.3f}..{w['at_max']:.3f}s")
        seq_txt = ("-" if w["seq_min"] is None else f"{w['seq_min']}..{w['seq_max']}")
        # 间隔均值：优先用本窗口内的间隔样本
        mean_ms = (sum(self._lip_intervals[-w["n"]:]) * 1000 / w["n"]) if self._lip_intervals else 0.0
        tag = "尾段" if final else f"#{self._lip_win_seq}"
        log.info("[lip] %s frames=%d at=%s seq=%s level=%.2f..%.2f form=%.2f..%.2f "
                 "间隔均值≈%.1fms（trace=%s）",
                 tag, w["n"], at_txt, seq_txt, w["lv_min"], w["lv_max"],
                 w["fm_min"], w["fm_max"], mean_ms, self._active_trace or "-")
        if not final:
            self._lip_win_seq += 1

    async def _speak_or_skip(
        self, final: str, done: dict[str, Any], *, trace: str, turn_no: int,
    ) -> int:
        """决定本轮出不出声；**返回真正送进播放的段数**（0 = 本轮没开播，调用方走兜底）。

        D-006j（task-9）：``_run_turn`` 用返回值区分「SpeakStart 会来（气泡已同刻发）」
        与「被 policy 跳过/开播前打断（需要收尾兜底发气泡）」。
        """
        if not self._tts_enabled:
            log.info("[voice] TTS 已关闭（--no-tts 或 voice.enabled=false）→ 本轮只出文字")
            return 0
        if not self._tts_ready or self.tts is None:
            # D-006n ①（task-11）：未就绪 → 先按需尝试一次 prepare（节流 ≥10s/次，避免暴扫）；
            # 成功则**本轮直接出声**（同时后台自愈循环继续兜底）。
            if await self._tts_on_demand_attempt():
                pass
            else:
                reason = (self._tts_issues[0] if self._tts_issues else "未就绪")
                log.info("[voice] TTS 未就绪（%s）→ **本轮只出文字**（降级路径，不阻塞对话）", reason)
                return 0
        speed = 1.0
        emotion_name = ""
        try:
            emotion = done.get("emotion") or {}
            speed = float(emotion.get("tts_rate", 1.0) or 1.0)
            emotion_name = str(emotion.get("emotion") or "")
        except Exception:                                          # noqa: BLE001
            speed = 1.0
        # v5 的语速主交给 style_caption（训练口径里的「速さ」）；speed 固定 1.0，避免叠乘。
        if self._is_v5_backend():
            speed = 1.0
        style_caption = ""
        try:
            from host.voice.style_caption import style_caption_for_emotion

            fallback = str(self.cfg.get("tts.style_caption", "") or "")
            style_caption = style_caption_for_emotion(emotion_name, fallback, text=final)
        except Exception:                                          # noqa: BLE001 —— 映射失败不影响出声
            style_caption = ""
        return int(await self._speak_reply(final, speed=speed, trace=trace, turn_no=turn_no,
                                           style_caption=style_caption) or 0)

    def _continuous_playback_enabled(self) -> bool:
        """D-006i 开关：``voice.continuous_playback``（缺省 **True**；False=回退旧逐句行为）。

        ``shared/config.py`` 的 DEFAULTS 由首脑加；这里用 ``cfg.get(..., True)``，没有该键也默认开。
        """
        try:
            return bool(self.cfg.get("voice.continuous_playback", True))
        except Exception:                                          # noqa: BLE001 —— 配置坏了按默认开
            return True

    def _split_max_chars(self) -> int:
        """读 ``voice.split_max_chars``：缺省 30；**<= 0 表示不分句**（与旧 ``or 30`` 不同）。"""
        try:
            raw = self.cfg.get("voice.split_max_chars", 30)
        except Exception:                                          # noqa: BLE001 —— 配置坏了按默认
            return 30
        if raw is None or raw == "":
            return 30
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 30

    def _no_split_reason(self, max_chars: int) -> str | None:
        """整段一次合成的原因（``None`` = 仍按句切分）。

        两档触发（任一成立即整段）：
        * 配置 ``voice.split_max_chars <= 0``：显式关闭分句，任何后端都生效；
        * irodori-v5 后端（按后端名 / 类名 / ``tts.backend`` 识别）：V5 每个请求只带
          一个 ``style_caption``，按句切会让整段情绪逐句跳；由 V5 服务端自己
          按 150 字分块、同一 style。gsv / irodori-v4 保持原分句行为。

        用现有 ``voice.split_max_chars`` 而不新增 ``voice.split_enabled``：不扩配置面，
        且原本就是分句上限键，0/负数天然表达「不切」；V5 的默认整段不依赖用户配置。
        """
        if max_chars <= 0:
            return f"voice.split_max_chars={max_chars}（<=0 表示不分句）"
        if self._is_v5_backend():
            return (
                "irodori-v5 后端默认不分句（"
                f"backend={getattr(self.tts, 'name', '') or self.cfg.get('tts.backend', '')}）"
            )
        return None

    def _is_v5_backend(self) -> bool:
        """当前 TTS 后端是不是 irodori-v5（按后端名 / 类名 / tts.backend 识别）。"""
        try:
            backend_name = str(getattr(self.tts, "name", "") or "").strip().lower()
        except Exception:                                          # noqa: BLE001 —— 后端坏了不影响降级
            backend_name = ""
        try:
            configured = str(self.cfg.get("tts.backend", "") or "").strip().lower()
        except Exception:                                          # noqa: BLE001
            configured = ""
        class_name = type(self.tts).__name__.lower() if self.tts is not None else ""
        v5_aliases = {"irodori-v5", "irodori5", "irodori-tts-v5"}
        return bool(
            backend_name in v5_aliases
            or configured in v5_aliases
            or ("irodori" in class_name and "v5" in class_name)
        )

    async def _speak_reply(self, text: str, *, speed: float, trace: str, turn_no: int,
                           style_caption: str = "") -> int:
        """干净文本 →（按配置/后端）分句或整段 → **批量预合成连播**（开关 False 回退逐句 ``speak()``）。

        分句策略见 :meth:`_no_split_reason`：``voice.split_max_chars <= 0`` 或 irodori-v5 后端
        → **整段一次合成**（一个 ``SpeakRequest`` / 一次 ``speak_batch``），由后端/服务端处理
        长文本；gsv / irodori-v4 默认保持按句切分。两条路径复用同一条 ``speak_batch`` /
        ``speak`` 管线，下游播放/口型/气泡/打断不变。

        D-006j（task-9）：返回真正送入播放的段数（0 = 没有开播 → 调用方收尾兜底发气泡）。
        """
        from host.voice.splitter import split_sentences

        max_chars = self._split_max_chars()
        no_split = self._no_split_reason(max_chars)
        try:
            if no_split:
                whole = str(text or "").strip()
                sentences = [whole] if whole else []
            else:
                sentences = split_sentences(text, max_chars=max_chars)
        except Exception as exc:                                   # noqa: BLE001
            log.warning("[voice] 分句失败（本轮不出声）：%s", exc)
            return 0
        if not sentences:
            log.info("[voice] 没有可读句子 → 本轮不出声")
            return 0

        if no_split:
            log.info("[voice] 不分句：整段一次合成（%s，speed=%.2f trace=%s，%d 字）：%r",
                     no_split, speed, trace, len(sentences[0]), sentences[0])
        else:
            log.info("[voice] 分句 %d 句（speed=%.2f trace=%s）：%r",
                     len(sentences), speed, trace, sentences)
        if style_caption:
            log.info("[voice] 情绪 → style_caption：%r（trace=%s）", style_caption, trace)
        self._speaking = True
        self._lip_win = None
        await self._pause_listen("tts")                    # 播放段暂停常听（防自听，引用计数）

        # 自证用：播到一半模拟「新输入/Ctrl+C」打断（走同一个 _interrupt_active 路径）
        if self.interrupt_after > 0 and not self._interrupt_scheduled:
            self._interrupt_scheduled = True
            self._spawn_aux(self._scripted_interrupt(self.interrupt_after))

        continuous = self._continuous_playback_enabled()
        batch = getattr(self.tts, "speak_batch", None) if continuous else None
        spoke = 0

        # S8 双端音频分流：origin 模式下手机发起回合桌宠静音走 null sink，仍发口型帧
        routing_mode = str(self.cfg.get("companion.tts_routing", "origin") or "origin")
        comp = getattr(self, "companion", None)
        companion_connected = bool(
            comp is not None and getattr(comp, "has_connected_device", False)
        )
        try:
            from host.companion.audio_bpat import resolve_tts_routing
            routing = resolve_tts_routing(
                routing_mode,
                origin=getattr(self, "_turn_origin", "desktop"),
                companion_connected=companion_connected,
            )
        except Exception:                                          # noqa: BLE001
            routing = None
        self._companion_send_audio = bool(routing is not None and routing.send_companion)
        player = getattr(self.tts, "_player", None)
        restore_mute: Optional[bool] = None
        if routing is not None and not routing.play_desktop and player is not None:
            restore_mute = bool(getattr(player, "mute", False))
            player.mute = True

        self._utterance_wavs = []
        try:
            if callable(batch):
                # ---- D-006i：并行预合成 + 全就绪后无缝连播（首音≈最慢一句，句间无空档）----
                if self._abort_requested or self._stop.is_set():
                    log.info("[voice] 连续播放前检测到打断 → 本轮不出声")
                else:
                    requests = [
                        SpeakRequest(text=sentence, lang="ja", speed=float(speed),
                                     style_caption=style_caption)
                        for sentence in sentences
                    ]
                    t_batch = time.monotonic()
                    log.info("[voice] 连续播放模式（voice.continuous_playback=True）："
                             "%d 句并行预合成 → 全就绪后按序连播（speed=%.2f trace=%s）",
                             len(requests), speed, trace)
                    spoke = int(await batch(requests) or 0)
                    log.debug("[voice] speak_batch() 返回 %d 段（%.1f ms）",
                              spoke, _elapsed_ms(t_batch))
            else:
                if continuous:
                    log.info("[voice] 后端没有 speak_batch → 回退逐句播放（%d 句）", len(sentences))
                else:
                    log.info("[voice] 逐句播放模式（voice.continuous_playback=False，回退旧行为）："
                             "%d 句", len(sentences))
                for index, sentence in enumerate(sentences):
                    if self._abort_requested or self._stop.is_set():
                        log.info("[voice] 第 %d/%d 句前检测到打断 → 停止出声",
                                 index + 1, len(sentences))
                        break
                    req = SpeakRequest(text=sentence, lang="ja", speed=float(speed),
                                       style_caption=style_caption)
                    t_speak = time.monotonic()
                    await self.tts.speak(req)
                    spoke += 1
                    log.debug("[voice] 第 %d/%d 句 speak() 返回（%.1f ms）",
                              index + 1, len(sentences), _elapsed_ms(t_speak))
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.warning("[voice] speak 异常（本轮降级为只出文字，不中断会话）：%s", exc)
        finally:
            collected = list(self._utterance_wavs or [])
            self._utterance_wavs = None
            if restore_mute is not None and player is not None:
                player.mute = restore_mute
            self._companion_send_audio = False
            self._flush_lip_window(final=True)
            await self._resume_listen("tts")                   # 播放结束释放 tts 暂停来源
            self._speaking = False
            log.info("[voice] 本轮语音结束：speak %d/%d 句，pet.lip 共 %d 帧，SpeakEnd interrupted=%s（trace=%s）",
                     spoke, len(sentences), self._lip_total,
                     self._speak_end_interrupted if self._speak_end_total else "-", trace)

        # 完整合成且未被打断时写入磁盘缓存（不阻塞 Qt 主线程）
        cache_key = self._tts_cache_key_for(text, style_caption=style_caption, speed=speed)
        if (
            spoke == len(sentences)
            and len(collected) == len(sentences)
            and not self._abort_requested
            and not self._stop.is_set()
            and not self._speak_end_interrupted
            and self._tts_cache_enabled()
            and self.tts_cache is not None
        ):
            await self._cache_utterance_wavs(
                cache_key,
                collected,
                text=text,
                style_caption=style_caption,
                speed=speed,
            )
        if spoke > 0:
            self._notify_tts_message_meta(
                text=text,
                cache_key=cache_key,
                style_caption=style_caption,
                speed=speed,
                spoken=True,
            )
        return spoke

    # ------------------------------------------------------------------ #
    # 打断：新输入 / Ctrl+C → brain.interrupt() + tts.abort()
    # ------------------------------------------------------------------ #
    async def _interrupt_active(self, reason: str, *, evidence: bool = False) -> None:
        """打断当前回合/语音。**不 cancel 回合**：abort 后让 speak 自然返回，
        这样 S3b 会照常发 ``SpeakEnd(interrupted=True)``（不残留半截播放）。"""
        if self._abort_requested:
            log.info("[interrupt] 已在打断中（忽略重复请求：%s）", reason)
            return
        self._abort_requested = True
        t_abort = time.monotonic()
        lip_before = self._lip_total
        last_lip = self._lip_last_mono
        log.info("[interrupt] %s → brain.interrupt() + tts.abort()（已发 lip_frames=%d）",
                 reason, lip_before)
        try:
            if self.brain is not None:
                self.brain.interrupt()
        except Exception:                                          # noqa: BLE001
            log.exception("[interrupt] brain.interrupt() 异常（忽略）")
        if self.tts is not None and self._speaking:
            try:
                await self.tts.abort(reason=str(reason))
            except Exception:                                      # noqa: BLE001
                log.exception("[interrupt] tts.abort() 异常（忽略）")
            comp = getattr(self, "companion", None)
            if comp is not None and getattr(self, "_companion_send_audio", False):
                with contextlib.suppress(Exception):
                    await comp.emit_tts_stopped(
                        utterance_id=getattr(self, "_last_wav_utterance_id", "") or "",
                        reason=str(reason),
                        character_id=self.character,
                        device_id=getattr(self, "_companion_device_id", None),
                    )

        task = self._turn_task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=3.0)
            except asyncio.TimeoutError:
                log.warning("[interrupt] 回合 3s 内没结束")
            except Exception:                                      # noqa: BLE001
                log.debug("[interrupt] 回合异常已记录", exc_info=True)

        if evidence:
            await asyncio.sleep(0.35)                              # 观察窗口：≥300 ms
            new_frames = self._lip_total - lip_before
            last_gap_ms = (t_abort - last_lip) * 1000.0 if last_lip else -1.0
            log.info("[interrupt] **证据**：abort@%.3f；abort 后 300ms 内新增 pet.lip 帧=%d；"
                     "最后一帧距 abort=%.1f ms；SpeakEnd.interrupted=%s（共 %d 条 SpeakEnd）",
                     t_abort, new_frames, last_gap_ms,
                     self._speak_end_interrupted, self._speak_end_total)

    async def _scripted_interrupt(self, delay: float) -> None:
        """自证专用：睡 ``delay`` 后模拟「新输入」——与 --chat 新消息 / Ctrl+C 同一路径。"""
        await asyncio.sleep(max(0.05, delay))
        log.info("[interrupt] 自证触发：模拟新输入（走与 --chat/Ctrl+C 相同的 _interrupt_active）")
        await self._interrupt_active("自证：新输入（300ms 静音证据）", evidence=True)

    # ------------------------------------------------------------------ #
    # 信号 / 退出
    # ------------------------------------------------------------------ #
    def _install_signals(self) -> None:
        def _sigint(_signum: int, _frame: Any) -> None:
            loop = self._loop
            if loop is not None and loop.is_running():
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(self._handle_sigint)

        def _sigterm(_signum: int, _frame: Any) -> None:
            loop = self._loop
            if loop is not None and loop.is_running():
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(self._request_stop, "SIGTERM")

        for sig, handler in ((signal.SIGINT, _sigint), (signal.SIGTERM, _sigterm)):
            with contextlib.suppress(Exception):
                signal.signal(sig, handler)

    def _handle_sigint(self) -> None:
        busy = self._speaking or (
            self._turn_task is not None and not self._turn_task.done()
        )
        if busy and not self._abort_requested:
            log.info("[host] Ctrl+C → 打断当前回合/语音（再按一次退出）")
            self._spawn_aux(self._interrupt_active("Ctrl+C", evidence=True))
        else:
            self._request_stop("Ctrl+C")

    def _request_stop(self, reason: str = "stop") -> None:
        if not self._stop.is_set():
            log.info("[host] 请求退出：%s", reason)
        self._stop.set()

    def _spawn_aux(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._aux_tasks.add(task)
        task.add_done_callback(self._aux_tasks.discard)

    async def _drain_aux(self, *, timeout: float = 5.0) -> None:
        if not self._aux_tasks:
            return
        tasks = list(self._aux_tasks)
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True), timeout=timeout)
        except asyncio.TimeoutError:
            log.warning("[host] 自证任务未在 %.1fs 内结束（忽略）", timeout)

    async def _await_task(self, task: asyncio.Task, *, timeout: float, what: str) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            log.warning("[host] %s 超时（%.0fs）→ 取消并继续（降级路径）", what, timeout)
            task.cancel()
        except Exception:                                          # noqa: BLE001
            log.exception("[host] %s 失败（已降级，不阻塞对话）", what)

    async def _shutdown(self, bg_tasks: list[asyncio.Task]) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        log.info("[host] shutting down…")
        self._stop.set()

        # 0) 控制台预览计时不跨退出（避免 pending task 警告；pet 随后会 shutdown）
        self._cancel_preview_timer()

        # 0) task-24：取消空闲/在途「会话结束补抽」（补抽允许被退出打断，失败只日志）
        self._cancel_idle_catchup()
        catchup_task = self._catchup_task
        self._catchup_task = None
        if catchup_task is not None and not catchup_task.done():
            catchup_task.cancel()

        # 1) 打断进行中的回合（含语音），让 S3b 早停
        with contextlib.suppress(Exception):
            if self._turn_task is not None and not self._turn_task.done():
                await asyncio.wait_for(
                    self._interrupt_active("host 退出", evidence=False), timeout=8.0)

        # 2) 停「听」→ 停「说」
        if self.listen is not None and self._listen_started:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.listen.stop(), timeout=15.0)
            self._listen_started = False
        if self.tts is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.tts.abort(reason="host exit"), timeout=3.0)

        # 2.5) 停 S8 双端服务
        await self._stop_companion()

        # 3) 事件消费循环收尾：先让已排队的事件（SpeakEnd/lip）落地，再发哨兵
        await asyncio.sleep(0.05)
        self._flush_lip_window(final=True)
        for q in (self._tts_events, self._voice_events):
            if q is not None:
                with contextlib.suppress(Exception):
                    q.put_nowait(None)
        for task in bg_tasks:                                  # 心跳等常驻任务直接取消
            if task.get_name() not in ("tts-events", "voice-events"):
                task.cancel()
        try:
            await asyncio.wait_for(
                asyncio.gather(*bg_tasks, return_exceptions=True), timeout=2.0)
        except asyncio.TimeoutError:
            for task in bg_tasks:
                task.cancel()
            await asyncio.gather(*bg_tasks, return_exceptions=True)

        log.info("[lip] 会话汇总：共发 pet.lip %d 帧、%d 段区间日志、"
                 "平均间隔≈%.1f ms（trace 随回合换）",
                 self._lip_total, self._lip_win_seq,
                 (sum(self._lip_intervals) / len(self._lip_intervals) * 1000.0)
                 if self._lip_intervals else 0.0)

        # M4/D-049：感知/主动收尾（未满的 20min 桶定稿；打会话汇总，方便真机自证）
        if self.senses is not None:
            with contextlib.suppress(Exception):
                self.senses.reset_exchange()
        log.info("[autonomy] 会话汇总：感知采样 %d 次 / bucket %d 个；主动命中 %d 次 / "
                 "开口 %d 次 / NO_SPEAK %d 次；最近一句=%r",
                 self._senses_sample_total, self._senses_bucket_total,
                 self._proactive_fired, self._proactive_spoken,
                 int(getattr(self.proactive, "no_speak_count", 0) or 0),
                 self._last_proactive_line or "-")

        # 4) 优雅关 pet：pet.shutdown → 等子进程退出（防孤儿）
        with contextlib.suppress(Exception):
            await self.server.send(contracts.make(Msg.PET_SHUTDOWN, reason="host exit"))
        await self._wait_pet_exit()
        for stream in self._pet_streams:
            with contextlib.suppress(Exception):
                stream.close()
        self._pet_streams.clear()

        # 5) 收总线 / 库
        await asyncio.sleep(0.1)
        with contextlib.suppress(Exception):
            await self.server.stop()
        if self.brain is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.brain.drain(), timeout=3.0)
            with contextlib.suppress(Exception):
                self.brain.close()
        log.info("[host] bye（exit=%d；pet 丢弃出站=%d）", self._exit_code, self._pet_dropped)

    # ------------------------------------------------------------------ #
    # M6/S8：双端手机伴游生命周期与回调桥接
    # ------------------------------------------------------------------ #
    async def _start_companion(self) -> None:
        if not bool(self.cfg.get("companion.enabled", False)):
            return
        try:
            from host.companion.server import CompanionConfig, CompanionService

            comp_cfg = CompanionConfig.from_config(self.cfg)
            service = CompanionService(comp_cfg, callbacks=self._build_companion_callbacks())
            port = await service.start()
            self.companion = service
            log.info("[companion] 双端服务就绪 port=%d routing=%s", port, comp_cfg.tts_routing)
        except Exception as exc:                                   # noqa: BLE001
            log.warning("[companion] 启动失败（降级为仅桌面端，不影响使用）：%s", exc)
            self.companion = None

    async def _stop_companion(self) -> None:
        svc = self.companion
        self.companion = None
        if svc is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(svc.stop(), timeout=5.0)

    async def get_pairing_bundle(self) -> dict[str, Any]:
        if self.companion is None:
            return {"ok": False, "error": "companion 服务未运行（请在配置中开启 companion.enabled）"}
        try:
            bundle = dict(self.companion.get_pairing_bundle())
            bundle["ok"] = True
            bundle["connectedDevices"] = list(self.companion.connected_devices)
            return bundle
        except Exception as exc:                                   # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def revoke_companion_devices(self) -> dict[str, Any]:
        if self.companion is None:
            return {"ok": False, "revoked": 0}
        count = 0
        for dev_id in list(self.companion.connected_devices):
            with contextlib.suppress(Exception):
                if hasattr(self.companion, "disconnect_device"):
                    await self.companion.disconnect_device(dev_id)
                elif hasattr(self.companion, "_disconnect_device"):
                    await self.companion._disconnect_device(dev_id, code=4003, reason=b"revoked")
                count += 1
        with contextlib.suppress(Exception):
            self.companion.security.revoke_all()
        return {"ok": True, "revoked": count}

    def _on_tts_wav(self, wav: bytes, text: str, req: Any) -> None:
        if not wav:
            return
        if self._utterance_wavs is not None:
            self._utterance_wavs.append(wav)
        uid = str(getattr(req, "utterance_id", "") or f"utt-{int(time.time() * 1000)}")
        self._last_wav_bytes = wav
        self._last_wav_text = str(text or "")
        self._last_wav_utterance_id = uid
        if self.companion is not None and self._companion_send_audio:
            self._spawn_aux(self.companion.emit_tts_wav(
                wav,
                utterance_id=uid,
                text=self._last_wav_text,
                character_id=self.character,
                device_id=self._companion_device_id,
            ))

    # -- TTS 磁盘缓存与重播（2026-12-16）------------------------------------
    def _tts_cache_enabled(self) -> bool:
        try:
            return bool(self.cfg.get("voice.cache.enabled", True))
        except Exception:                                          # noqa: BLE001
            return True

    def _tts_cache_retention_days(self) -> int:
        try:
            val = self.cfg.get("voice.cache.retention_days", 7)
            return max(0, int(7 if val is None else val))
        except Exception:                                          # noqa: BLE001
            return 7

    def _tts_cache_backend(self) -> str:
        from host.voice.service_speak import canonical_tts_backend

        raw = ""
        try:
            raw = str(self.cfg.get("tts.backend", "") or "")
        except Exception:                                          # noqa: BLE001
            raw = ""
        if not raw and self.tts is not None:
            raw = str(getattr(self.tts, "name", "") or "")
        return canonical_tts_backend(raw or "irodori-v5")

    def _tts_cache_voice(self) -> str:
        try:
            vid = str(self.cfg.get("tts.voice_id", "") or "").strip()
            if vid:
                return vid
        except Exception:                                          # noqa: BLE001
            pass
        return str(self.character or "mashiro")

    def _tts_cache_key_for(
        self,
        text: str,
        *,
        style_caption: str = "",
        speed: float = 1.0,
    ) -> str:
        from host.voice.cache import make_cache_key

        eff_speed = 1.0 if self._is_v5_backend() else float(speed or 1.0)
        return make_cache_key(
            self._tts_cache_backend(),
            self._tts_cache_voice(),
            style_caption,
            eff_speed,
            text,
        )

    async def _cache_utterance_wavs(
        self,
        cache_key: str,
        wavs: list[bytes],
        *,
        text: str,
        style_caption: str,
        speed: float,
    ) -> bool:
        from host.voice.cache import combine_wavs

        if not wavs or self.tts_cache is None:
            return False
        combined = combine_wavs(wavs)
        if not combined:
            return False
        backend = self._tts_cache_backend()
        voice = self._tts_cache_voice()
        eff_speed = 1.0 if self._is_v5_backend() else float(speed or 1.0)
        ok = await asyncio.to_thread(
            self.tts_cache.put,
            cache_key,
            combined,
            text=text,
            style_caption=style_caption,
            backend=backend,
            voice=voice,
            speed=eff_speed,
        )
        if ok:
            log.debug("[cache] 已缓存完整语音 key=%s bytes=%d", cache_key[:12], len(combined))
        return bool(ok)

    async def _tts_cache_prune_loop(self) -> None:
        """启动时 + 每 6 小时自动清理过期 TTS 缓存（在工作线程执行磁盘 IO）。"""
        interval_s = 6 * 3600.0
        while not self._stop.is_set():
            try:
                days = self._tts_cache_retention_days()
                if self.tts_cache is not None and days > 0:
                    removed = await asyncio.to_thread(self.tts_cache.prune_expired, days)
                    if removed:
                        log.info("[cache] 自动清理过期 TTS 缓存 %d 条（保留 %d 天）",
                                 removed, days)
            except asyncio.CancelledError:
                raise
            except Exception:                                      # noqa: BLE001
                log.debug("[cache] 过期清理异常（忽略）", exc_info=True)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_s)
                break
            except asyncio.TimeoutError:
                continue

    async def _replay_cached_wav(
        self,
        wav: bytes,
        text: str,
        *,
        style_caption: str = "",
        speed: float = 1.0,
    ) -> bool:
        """通过现有 player 路径播放缓存 WAV（保留口型帧 + 静音开关）。"""
        if not wav:
            return False
        if self.tts is None:
            try:
                self.tts = self._make_tts_backend()
                self.tts.subscribe(self._on_tts_event)
                sub_wav = getattr(self.tts, "subscribe_wav", None)
                if callable(sub_wav):
                    sub_wav(self._on_tts_wav)
            except Exception as exc:                               # noqa: BLE001
                log.warning("[replay] 无法构造 TTS 播放器：%s", exc)
                return False

        play_fn = getattr(self.tts, "_play", None)
        if not callable(play_fn):
            return False

        self._speaking = True
        self._lip_win = None
        await self._pause_listen("tts")
        try:
            req = SpeakRequest(
                text=text,
                lang="ja",
                speed=float(speed or 1.0),
                style_caption=style_caption,
            )
            gen = int(getattr(self.tts, "_generation", 0) or 0)
            await play_fn(wav, text, req, gen)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.warning("[replay] 播放缓存 WAV 失败：%s", exc)
            return False
        finally:
            self._flush_lip_window(final=True)
            await self._resume_listen("tts")
            self._speaking = False

    async def replay_tts(self, meta: dict[str, Any]) -> dict[str, Any]:
        """重播聊天窗某条助手消息的语音：先打断当前语音 → 查磁盘缓存 → 未命中则重新合成。"""
        text = str((meta or {}).get("text") or "").strip()
        if not text:
            return {"ok": False, "reason": "empty_text"}
        style_caption = str((meta or {}).get("style_caption") or "").strip()
        if not style_caption:
            try:
                style_caption = str(self.cfg.get("tts.style_caption", "") or "").strip()
            except Exception:                                      # noqa: BLE001
                style_caption = ""
        try:
            speed = float((meta or {}).get("speed") or 1.0)
        except (TypeError, ValueError):
            speed = 1.0
        if self._is_v5_backend():
            speed = 1.0

        cache_key = str((meta or {}).get("cache_key") or "").strip()
        if not cache_key:
            cache_key = self._tts_cache_key_for(text, style_caption=style_caption, speed=speed)

        # 1) 先打断当前正在播的语音/回合
        if self._speaking or (self.tts is not None and callable(getattr(self.tts, "abort", None))):
            await self._interrupt_active("replay")
            self._abort_requested = False

        # 2) 优先读磁盘缓存（不阻塞 Qt 主线程）
        wav: bytes | None = None
        if self._tts_cache_enabled() and self.tts_cache is not None:
            wav = await asyncio.to_thread(self.tts_cache.get, cache_key)

        if wav:
            log.info("[replay] 命中磁盘缓存 key=%s（%d bytes）→ 开始播放",
                     cache_key[:12], len(wav))
            ok = await self._replay_cached_wav(
                wav, text, style_caption=style_caption, speed=speed,
            )
            if ok:
                return {"ok": True, "source": "cache", "cache_key": cache_key}

        # 3) 缓存未命中（过期/已清除/禁用）→ 检查 TTS 可用性并重新合成
        if not self._tts_enabled:
            self._notify_replay_status("语音输出已关闭，无法重新合成该语音。", ok=False)
            return {"ok": False, "reason": "tts_disabled"}
        if not self._tts_ready or self.tts is None:
            if not await self._tts_on_demand_attempt():
                self._notify_replay_status("TTS 服务当前不可用，无法重播该语音。", ok=False)
                return {"ok": False, "reason": "tts_unavailable"}

        self._notify_replay_status("缓存未命中，正在重新合成语音…", ok=True)
        spoke = int(await self._speak_reply(
            text,
            speed=speed,
            trace=contracts.new_trace(),
            turn_no=self._turn_seq,
            style_caption=style_caption,
        ) or 0)
        if spoke > 0:
            return {"ok": True, "source": "resynth", "cache_key": cache_key}
        self._notify_replay_status("TTS 重新合成失败，请检查语音服务状态。", ok=False)
        return {"ok": False, "reason": "resynth_failed"}

    def _build_companion_callbacks(self) -> Any:
        from host.companion.server import CompanionCallbacks

        def _state_get(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            conv_id = int(getattr(self.brain, "conv_id", 0) or 0) if self.brain else 0
            return {
                "characterId": self.character,
                "costume": str(self.costume or ""),
                "convId": conv_id,
                "petOnline": self.pet_online(),
                "ttsReady": bool(self._tts_ready),
                "speaking": bool(self._speaking),
            }

        def _history_list(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            db = getattr(self.brain, "db", None) if self.brain else None
            if db is None:
                return {"conversations": []}
            limit = max(1, min(100, int((params or {}).get("limit") or 20)))
            rows = db._rows(
                "SELECT id, character, title, created_at, updated_at "
                "FROM conversations WHERE character=? ORDER BY updated_at DESC, id DESC LIMIT ?",
                (self.character, limit),
            )
            return {"conversations": rows}

        def _history_messages(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            db = getattr(self.brain, "db", None) if self.brain else None
            if db is None:
                return {"messages": []}
            conv_id = int((params or {}).get("convId") or getattr(self.brain, "conv_id", 0) or 0)
            limit = max(1, min(200, int((params or {}).get("limit") or 40)))
            rows = db._rows(
                "SELECT id, role, content, source, display_name, created_at "
                "FROM messages WHERE conv_id=? ORDER BY id ASC LIMIT ?",
                (conv_id, limit),
            )
            return {"convId": conv_id, "messages": rows}

        async def _chat_new(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            res = await self.start_new_conversation()
            return dict(res or {})

        async def _chat_send(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            body = str((params or {}).get("text") or "").strip()
            if not body:
                return {"accepted": False, "error": "empty text"}
            dev_id = (context or {}).get("deviceId") if isinstance(context, dict) else None
            self._companion_device_id = str(dev_id) if dev_id else None
            await self._submit(body, source="companion")
            return {"accepted": True}

        async def _chat_stop(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            await self._interrupt_active("companion chat.stop")
            return {"stopped": True}

        async def _tts_replay(params: dict[str, Any], *, context: Any = None) -> dict[str, Any]:
            if self.companion is None or not self._last_wav_bytes:
                return {"replayed": False, "reason": "no_cached_audio"}
            dev_id = (context or {}).get("deviceId") if isinstance(context, dict) else None
            frames = await self.companion.emit_tts_wav(
                self._last_wav_bytes,
                utterance_id=self._last_wav_utterance_id or "replay",
                text=self._last_wav_text,
                character_id=self.character,
                device_id=str(dev_id) if dev_id else None,
            )
            return {"replayed": frames > 0, "frames": frames}

        return CompanionCallbacks(
            state_get=_state_get,
            history_list=_history_list,
            history_messages=_history_messages,
            chat_new=_chat_new,
            chat_send=_chat_send,
            chat_stop=_chat_stop,
            tts_replay=_tts_replay,
        )
