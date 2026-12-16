# -*- coding: utf-8 -*-
"""Qt 主循环 + asyncio 桥（task-5 / directive-S6 D-005）。

结构（严格照 ``shared/loopbridge.py`` 的接缝，**Qt 主线程一个 ``await`` 都没有**）::

    Qt 主线程                                     asyncio 线程（AsyncLoopThread）
    ─────────                                    ──────────────────────────────
    ChatWindow / TrayController 的信号
      └─ 调 coro → loopbridge.submit(coro) ─────▶ Integration._submit / _interrupt_active / apply_mute
    QTimer(30ms) ── inbox.drain() ◀────────────── Mailbox.put（_echo 流式增量 / turn_done / ui_ready）
      ├─ 追加到聊天窗
      └─ 发现 run_future.done() → app.quit()

* `AsyncLoopThread`：把整个 :class:`host.integrate.Integration` 丢后台 asyncio 循环跑；
* `Mailbox`：asyncio → Qt 的唯一单向通道（``Integration._echo`` 被 :class:`UiIntegration` 重写成投递）；
* Qt → asyncio 用 ``AsyncLoopThread.submit`` / ``call_threadsafe``（线程安全，不阻塞主线程）。

静音开关的运行时语义见 :func:`apply_mute_runtime`：改内存里的 ``voice.mute``（``save=False``，
**不写配置文件**）+ 直接落 TTS 后端/播放器的 ``mute`` 属性，下一次播放即走 null sink。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

_APP_ROOT = Path(__file__).resolve().parents[2]
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from PySide6.QtCore import Qt, QTimer                                 # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox                # noqa: E402

from shared import contracts                                          # noqa: E402
from shared.config import ConfigManager                               # noqa: E402
from shared.contracts import Msg                                      # noqa: E402
from shared.loopbridge import AsyncLoopThread, Mailbox                # noqa: E402
from host.integrate import Integration, _costume_from_model_path   # noqa: E402
from host import action_log                                          # noqa: E402
from host.ui.chat import ChatWindow                                  # noqa: E402
from host.ui.theme import apply_theme                                # noqa: E402
from host.ui.tray import TrayController                              # noqa: E402

log = logging.getLogger("host.ui")

__all__ = ["UiBridge", "UiIntegration", "apply_mute_runtime",
           "persist_changed_settings", "run_ui"]

#: ``persist_changed_settings`` 的哨兵：区分「原值就是 None」和「键不存在」
_MISSING = object()


def persist_changed_settings(cfg: Any, updates: dict[str, Any]) -> dict[str, Any]:
    """把 ``updates``（点分键 → 值）**事务**写入配置；失败回滚内存值，不部分写。

    优先 ``cfg.set_many``（若未来 ConfigManager 提供原子批量接口）；v1.1.0 的
    :class:`shared.config.ConfigManager` 没有 ``set_many``，退化为
    ``with cfg.transaction(): cfg.set(key, value, save=False)``：

    * ``transaction`` 退出时只算一次 diff、做**一次**原子 ``save()``；
    * 任何一步抛异常 → 磁盘仍是旧内容；这里再把内存里的已改键恢复成调用前的值，
      保证「失败后原值保留、不会部分生效」。

    返回证据 dict：``{"count", "keys", "path"}``。
    """
    keys = list(updates)
    path = str(getattr(cfg, "path", "") or "")
    if not keys:
        return {"count": 0, "keys": [], "path": path}
    getter = getattr(cfg, "get", None)
    before = ({key: getter(key, _MISSING) for key in keys}
              if callable(getter) else {key: _MISSING for key in keys})
    try:
        set_many = getattr(cfg, "set_many", None)
        if callable(set_many):
            set_many(dict(updates))
        else:
            transaction = getattr(cfg, "transaction", None)
            if callable(transaction):
                with transaction():
                    for key, value in updates.items():
                        cfg.set(key, value, save=False)
            else:                                        # 最小 cfg 接口兜底（仍只 save 一次）
                for key, value in updates.items():
                    cfg.set(key, value, save=False)
                cfg.save()
    except Exception:
        # 回滚内存：ConfigManager 写盘失败时 _data 已被改，必须恢复；磁盘本身未变。
        for key, old in before.items():
            if old is _MISSING:
                continue
            try:
                cfg.set(key, old, save=False)
            except Exception:                            # noqa: BLE001
                log.warning("[settings.saved] 回滚内存配置失败：key=%s", key, exc_info=True)
        raise
    return {"count": len(keys), "keys": keys, "path": path}


def _collect_setting_updates(cfg: Any, changed: dict[str, Any],
                             values: dict[str, Any]) -> dict[str, Any]:
    """合并 payload 的 changed / values：以 changed 为准，values 只补「与磁盘现值不同」的键。

    这样既保证最小写入集（changed），又不会在旧 payload/直接调用时丢掉 values 里的有效值。
    """
    updates: dict[str, Any] = {}
    getter = getattr(cfg, "get", None)
    if values and callable(getter):
        for key, value in values.items():
            try:
                if getter(key, _MISSING) != value:
                    updates[key] = value
            except Exception:                                    # noqa: BLE001
                log.debug("[settings.saved] 读取现值失败（跳过 values 合并）：key=%s", key,
                          exc_info=True)
    updates.update(changed)
    return updates


#: Qt → Qt 事件泵间隔（ms）：流式文字/系统消息都从这里进聊天窗。
PUMP_INTERVAL_MS = 30
#: 退出时等 asyncio 侧收尾的上限（秒）；超时只记日志，不再无限等。
QUIT_TIMEOUT_S = 25.0


# --------------------------------------------------------------------------- #
# 静音：运行时覆盖（纯函数，便于单测；不碰配置文件落盘）
# --------------------------------------------------------------------------- #
def apply_mute_runtime(cfg: Any, tts: Any, muted: bool) -> dict[str, Any]:
    """把「静音开关」落到内存配置 + TTS 后端 / 播放器，返回证据 dict。

    * ``cfg.set("voice.mute", …, save=False)`` —— **只改内存**，不写 ``config.json``；
    * ``tts.mute``（S3b ``GsvSpeakBackend`` 的公开属性）与内部 ``player.mute`` 同时落；
    * 播放器下次 ``play()`` 就命中 null sink：口型照发、不写声卡（S3b 自证口径）。
    """
    muted = bool(muted)
    before = bool(cfg.get("voice.mute", False)) if cfg is not None else False
    if cfg is not None:
        cfg.set("voice.mute", muted, save=False)          # 运行时覆盖，不落盘
    detail = "tts=None（TTS 尚未创建；创建时会按新的 voice.mute 生效）"
    player = None
    if tts is not None:
        tts.mute = muted                                   # 公开属性（S3b 用它构造 player）
        player = getattr(tts, "_player", None)
        if player is not None:
            player.mute = muted                            # 下一次 play() 即 null sink
        detail = (
            f"backend.mute={getattr(tts, 'mute', '?')} "
            f"player.mute={getattr(player, 'mute', '?') if player is not None else '?'}"
        )
    after = bool(cfg.get("voice.mute", False)) if cfg is not None else False
    return {"before": before, "after": after, "detail": detail, "player": player is not None}


# --------------------------------------------------------------------------- #
# 带 UI 事件的 Integration：只重写「输出/收尾」几个钩子，不复制任何业务逻辑
# --------------------------------------------------------------------------- #
class UiIntegration(Integration):
    """把 Integration 的输出接成 UI 事件；线程安全地暴露 UI 控制入口。"""

    def __init__(self, cfg: ConfigManager, inbox: Mailbox, **kwargs: Any) -> None:
        super().__init__(cfg, **kwargs)
        self.inbox = inbox
        self._ui_ready = asyncio.Event()
        self.ui_ready = False
        #: 桌宠双击检测（D-006 第 1 条：双击桌宠打开聊天窗）：两次 pet.hit 间隔 < 450ms 算双击
        self._last_pet_hit = 0.0
        #: task-20：聊天窗流式正文的累积（与 inbox 的 delta 同源）
        self._echo_buf: list[str] = []
        #: task-20：当前是否在 ``_run_turn`` 里（决定 ``_echo_end`` 要不要补 turn_done）
        self._in_run_turn = False

    # -- pet 消息：先走 Integration 的正常处理，再补「双击桌宠 → 打开聊天窗」----
    async def _on_message(self, peer: str, env: Any) -> None:
        await super()._on_message(peer, env)
        try:
            if env.type != Msg.PET_HIT:
                return
            now = time.monotonic()
            last = self._last_pet_hit
            self._last_pet_hit = now
            if last and (now - last) < 0.45:
                self._last_pet_hit = 0.0
                log.info("[ui] 检测到桌宠双击（两次 pet.hit 间隔 %.0f ms）→ 请求打开聊天窗",
                         (now - last) * 1000.0)
                self.inbox.put({"k": "open_chat", "reason": "pet_double_click"})
        except Exception:                                          # noqa: BLE001
            log.exception("[ui] 处理 pet.hit 失败（忽略）")

    # -- Integration 钩子（都在 asyncio 线程上被调用）----------------------
    def _remember_pet_assets(self, payload: dict[str, Any]) -> None:
        """``pet.ready`` / 换装后重发 ready → 词表更新时让 UI 侧同步（控制台窗开着也刷新）。

        基类在 asyncio 线程写 ``_pet_assets``；Qt 控件只能在主线程碰，所以这里只投一条
        inbox 事件，由 :meth:`_dispatch` 在主线程重新注入 ``set_assets``。

        为什么必须做：旧实现只在「打开控制台」时注入词表。换装后控制台仍显示上一套的
        动作名，用户点 ``smile02`` 实际发的是旧模型的标签，pet 侧按当前模型模糊解析，
        就可能播成 ``smile02_ingameV2`` 之类的变体（242 期实测）。
        """
        super()._remember_pet_assets(payload)
        try:
            # ``pet.ready`` 是换装后**唯一**的“当前服装”权威来源（pet 先发 ready 再写盘）。
            # 从 model_path 反推服装目录名，缓存到 ``_last_costume``（Qt 线程只读）；
            # ``pet_assets`` 事件仍是**纯 ping**（既有控制台契约：数据由主线程重读）。
            costume = ""
            with contextlib.suppress(Exception):
                costume = _costume_from_model_path(payload.get("model_path"),
                                                   getattr(self, "character", "") or "")
            if costume:
                self._last_costume = str(costume)
            self.inbox.put({"k": "pet_assets"})
        except Exception:                                          # noqa: BLE001
            log.debug("[ui] 投递 pet_assets 刷新事件失败（忽略）", exc_info=True)

    def last_pet_costume(self) -> str:
        """Qt 线程只读：最近一次 ``pet.ready`` 报来的实际服装（推不出时空串）。"""
        return str(getattr(self, "_last_costume", "") or "")

    async def _on_lost(self, peer: str) -> None:
        """pet 连接断开（含渲染层崩溃/进程死）→ 通知 Qt 线程。

        设置窗若还停在「已同步/已保存」的成功态，换装其实可能没生效；Qt 侧收到
        ``pet_offline`` 会把成功态改成明确警告。这里只投事件，不做任何窗口操作。
        """
        await super()._on_lost(peer)
        try:
            self.inbox.put({"k": "pet_offline", "peer": str(peer or "")})
        except Exception:                                          # noqa: BLE001
            log.debug("[ui] 投递 pet_offline 事件失败（忽略）", exc_info=True)

    def _on_pet_menu(self, action: str) -> None:
        """``pet.menu``（契约 v3 / D-060）→ 投递 UI 事件（Qt 线程只收 inbox）。

        与 `pet.hit` 双击路径不同：这是**显式命令**，不需要 450ms 双击窗口；
        Qt 侧收到 ``open_chat`` / ``open_memory`` 后走既有的用户动作路径开窗。
        """
        action = str(action or "")
        if action == "open_chat":
            log.info("[ui] pet.menu action=open_chat → inbox open_chat（来源=pet 右键菜单）")
            self.inbox.put({"k": "open_chat", "reason": "pet_menu"})
        elif action == "open_memory":
            log.info("[ui] pet.menu action=open_memory → inbox open_memory（记忆库只读 v0）")
            self.inbox.put({"k": "open_memory", "reason": "pet_menu"})
        else:                                                      # 契约层已拦，双保险
            log.warning("[ui] pet.menu 未知 action=%r（忽略；合法值见 contracts.PET_MENU_ACTIONS）",
                        action)

    @property
    def _needs_dialog(self) -> bool:
        # UI 必须建 brain + TTS（否则聊天窗发消息没有大脑）
        return True

    async def _serve(self) -> None:
        """UI 模式下没有 stdin/终端：置「就绪」后等退出（--voice 时顺带跑语音输入）。"""
        self.ui_ready = True
        self._ui_ready.set()
        log.info("[ui] asyncio 侧就绪：聊天窗可发消息 / 打断 / 静音（Qt 主线程不 await）")
        self.inbox.put({"k": "ui_ready"})
        if self.voice:
            await self._conversation_loop()
        else:
            await self._stop.wait()

    def _echo(self, text: str) -> None:
        """流式干净文本 → Qt 聊天窗（不再写 stdout）。"""
        if text:
            piece = str(text)
            self._echo_buf.append(piece)
            self.inbox.put({"k": "delta", "text": piece})

    def _echo_end(self) -> None:
        """流式结束。

        task-20：正常回合**不**在这里收尾 —— ``_run_turn`` 的 turn_done 会带权威最终文本，
        Qt 侧用它校正聊天窗正文。但在 ``_run_turn`` 之外（**主动台词** ``_run_proactive``
        也走 ``_echo``/``_echo_end`` 复用管线）没有 turn_done，必须补一条，否则聊天窗的
        流式状态永远不闭合、下一条回复会拼到同一行上。
        """
        self.inbox.put({"k": "delta_end"})
        if not self._in_run_turn:
            reply = "".join(self._echo_buf)
            self._echo_buf = []
            if reply:
                log.info("[ui] 非回合流式收尾（主动台词等）→ 补 turn_done（%d 字）", len(reply))
            self.inbox.put({
                "k": "turn_done",
                "text": "",                       # 没有用户输入（与正常回合区分）
                "reply": reply,                   # 助手最终文本（聊天窗校正用）
                "source": "proactive",
                "outcome": "proactive",
                "actions": [],
                "interrupted": False,
            })

    def _echo_user(self, text: str) -> None:
        """task-22：语音输入（``FinalTranscript``）的用户话术 → Qt 聊天窗。

        基类 ``Integration._echo_user`` 打到 stdout；UI 模式覆写成 inbox 事件。
        **只有语音路径**调用这里（文本框输入路径 ``ChatWindow.submit_text`` 自己已 append_user，
        不能再经本事件，否则会显示两遍）。
        """
        body = str(text or "").strip()
        if not body:
            return
        log.info("[ui] 语音用户话术 → 聊天窗：%r", body)
        self.inbox.put({"k": "user", "text": body})

    def _notify_new_chat(self, conv_id: int) -> None:
        """task-22：后端开好新会话后通知 UI 清屏（``Integration.start_new_conversation`` 调用）。"""
        try:
            conv_id = int(conv_id)
        except (TypeError, ValueError):
            conv_id = 0
        log.info("[ui] 后端已开新会话 conv_id=%s → 通知 UI 清屏（旧会话/长期记忆保留）", conv_id)
        self.inbox.put({"k": "new_chat", "conv_id": conv_id})

    async def _run_turn(self, text: str, source: str = "text") -> dict[str, Any]:
        result: dict[str, Any] = {}
        self._in_run_turn = True
        self._echo_buf = []
        self._final_text_done = False
        try:
            result = dict(await super()._run_turn(text, source) or {})
            return result
        finally:
            self._in_run_turn = False
            self._echo_buf = []
            self.inbox.put({
                "k": "turn_done",
                "text": str(text),                # 用户输入（历史字段；**不是**助手回复）
                # task-20：助手**权威最终文本**（与气泡/DB 同源）。聊天窗收尾时用它逐字校正，
                # 否则流式内容与后处理最终文本有差异时聊天窗会永久缺字（真机「只剩 那、」）。
                "reply": str(result.get("text") or ""),
                "source": str(source),
                "outcome": str(result.get("outcome") or ""),
                "error": str(result.get("error") or ""),
                "actions": list(result.get("actions") or []),
                "interrupted": bool(result.get("interrupted")),
            })

    def _notify_assistant_final(self, text: str) -> None:
        """TTS 之前把权威终稿推给聊天窗（避免“语音播完才补全”）。"""
        body = str(text or "")
        if not body:
            return
        self._final_text_done = True
        self.inbox.put({"k": "assistant_final", "text": body})
        log.info("[ui] 权威终稿提前送聊天窗（%d 字，TTS 之前）", len(body))

    def _notify_tts_message_meta(
        self,
        *,
        text: str,
        cache_key: str,
        style_caption: str,
        speed: float,
        spoken: bool,
    ) -> None:
        """TTS 播完后把可重播元数据推给聊天窗（含主动消息）。"""
        if not text or not spoken:
            return
        self.inbox.put({
            "k": "tts_message_meta",
            "text": str(text),
            "cache_key": str(cache_key or ""),
            "style_caption": str(style_caption or ""),
            "speed": float(speed or 1.0),
            "spoken": True,
        })

    def _notify_replay_status(self, text: str, *, ok: bool = True) -> None:
        self.inbox.put({
            "k": "replay_status",
            "text": str(text or ""),
            "ok": bool(ok),
        })

    # -- UI 控制入口（async；由 UiBridge 从 Qt 线程 submit 进来）------------
    async def apply_mute(self, muted: bool) -> dict[str, Any]:
        ev = apply_mute_runtime(self.cfg, self.tts, muted)
        log.info("[ui] 静音开关：voice.mute %s → %s（运行时覆盖，未写配置文件）；%s",
                 ev["before"], ev["after"], ev["detail"])
        self.inbox.put({
            "k": "system",
            "text": "静音：" + ("开（口型照发、不写声卡）" if bool(muted) else "关"),
        })
        return ev

    # -- 显式检查更新（asyncio 线程跑网络/解压；Qt 只收事件）----------------
    async def check_update(self) -> None:
        from host import update as updater
        from shared import paths as shared_paths

        try:
            info = await asyncio.to_thread(updater.check_update, shared_paths.app_root())
        except Exception as exc:                              # noqa: BLE001
            info = {"ok": False, "error": f"检查更新异常：{exc}"}
        self.inbox.put({"k": "update_checked", "info": dict(info)})

    async def apply_update(self, info: dict[str, Any]) -> None:
        from host import update as updater
        from shared import paths as shared_paths

        last_pct = [-1]

        def _progress(phase: str, done: int, total: int) -> None:
            if phase != "download" or total <= 0:
                return
            pct = int(done * 100 / total)
            if pct // 10 != last_pct[0] // 10:
                last_pct[0] = pct
                self.inbox.put({"k": "update_progress",
                                "text": f"正在下载新版本… {pct}%（{done // 1048576} / {total // 1048576} MB）"})

        self.inbox.put({"k": "update_progress", "text": "正在下载并校验新版本…"})
        try:
            result = await asyncio.to_thread(
                updater.apply_update, shared_paths.app_root(), dict(info), _progress)
        except Exception as exc:                              # noqa: BLE001
            result = {"ok": False, "error": f"更新异常：{exc}", "target": "", "report_path": ""}
        self.inbox.put({"k": "update_done", "result": dict(result)})

    async def set_pet_visible(self, visible: bool) -> None:
        visible = bool(visible)
        opacity = 1.0 if visible else 0.0
        sent = await self._send_pet(contracts.pet_view(opacity=opacity))
        log.info("[ui] 宠物显示开关 → pet.view opacity=%.1f（sent=%d；隐藏=窗口透明，进程与口型仍在）",
                 opacity, sent)
        self.inbox.put({"k": "system", "text": f"宠物已{'显示' if visible else '隐藏'}"})

    # -- 记忆库只读查询（记忆库 v0 / task-7）-------------------------------
    # 薄包装：**唯一碰 DB 的线程仍然是 asyncio 线程**（和回合写库同一线程）；
    # 结果只投 inbox，Qt 主线程收 dict —— Qt 线程绝不拿 SQLite 连接/游标。
    def _memory_db(self) -> Any:
        brain = self.brain
        return getattr(brain, "db", None) if brain is not None else None

    def _memory_ident(self) -> dict[str, Any]:
        """``(character, user_key, user_name)`` —— 与回合注入同源的身份参数。"""
        brain = self.brain
        user_key = str(getattr(brain, "user_key", "") or "__default__")
        user_name = ""
        runner = getattr(brain, "runner", None)
        if runner is not None:
            user_name = str(getattr(runner, "user_name", "") or "")
        if not user_name:
            try:
                user_name = str(self.cfg.get("persona.user_name", "") or "")
            except Exception:                                      # noqa: BLE001
                user_name = ""
        return {
            "character": self.character,
            "user_key": user_key,
            "user_name": user_name or "用户",
        }

    async def memory_snapshot(self, req_id: str = "") -> None:
        """只读快照（统计/关系/心情/注入预览）→ ``inbox{memory_snapshot}``。"""
        from host.memory import librarian

        try:
            db = self._memory_db()
            if db is None:
                data: dict[str, Any] = {
                    "status": "unavailable",
                    "reason": "brain 未初始化（宿主降级；记忆库只读窗不可用，详见日志）",
                }
            else:
                ident = self._memory_ident()
                conv_id = librarian.latest_conversation_id(db, ident["character"])
                data = librarian.memory_snapshot(
                    db,
                    character=ident["character"],
                    user_key=ident["user_key"],
                    user_name=ident["user_name"],
                    conv_id=conv_id,
                    cfg=self.cfg,
                )
            log.info("[ui] 记忆库快照：status=%s req=%s（只读，不写 DB）",
                     data.get("status"), req_id or "-")
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[ui] 记忆库快照失败（降级返回，不抛到 Qt）")
            data = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        self.inbox.put({"k": "memory_snapshot", "req_id": str(req_id), "data": data})

    async def memory_query(self, req_id: str = "", *, query: str = "", kind: str = "",
                           scope: str = "all", offset: int = 0,
                           limit: int = 50) -> None:
        """只读分页列表（搜索/筛选）→ ``inbox{memory_query}``。"""
        from host.memory import librarian

        try:
            db = self._memory_db()
            if db is None:
                data: dict[str, Any] = {
                    "status": "unavailable",
                    "reason": "brain 未初始化（记忆库列表不可用，详见日志）",
                }
            else:
                ident = self._memory_ident()
                data = librarian.memory_query(
                    db,
                    character=ident["character"],
                    user_key=ident["user_key"],
                    query=query,
                    kind=kind,
                    scope=scope,
                    offset=offset,
                    limit=limit,
                )
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[ui] 记忆库列表查询失败（降级返回，不抛到 Qt）")
            data = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        self.inbox.put({"k": "memory_query", "req_id": str(req_id), "data": data})

    async def memory_detail(self, req_id: str = "", memory_id: int = 0) -> None:
        """只读单条详情 → ``inbox{memory_detail}``。"""
        from host.memory import librarian

        try:
            db = self._memory_db()
            if db is None:
                data: dict[str, Any] = {
                    "status": "unavailable",
                    "reason": "brain 未初始化（记忆详情不可用，详见日志）",
                }
            else:
                data = librarian.memory_detail(db, int(memory_id))
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[ui] 记忆详情查询失败（降级返回，不抛到 Qt）")
            data = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        self.inbox.put({"k": "memory_detail", "req_id": str(req_id), "data": data})

    # -- 记忆库 v2 写操作 / 审计（task-23 阶段 B）--------------------------
    # 薄包装：**唯一碰 DB 的线程仍是 asyncio 线程**（与回合写库同线程；抽取 executor 的
    # 并发由 db.py 写锁 + SQLite 串行兜底）；结果只投 inbox，Qt 主线程收 dict。
    async def memory_write(self, req_id: str = "", payload: Any = None) -> None:
        """v2 写操作（add/update/delete/pin/import/export/backup）→ ``inbox{memory_write}``。

        ``payload`` 来自 Qt 窗口（不可信）：librarian.memory_write_dispatch 内部逐项校验，
        异常一律降级成 ``status=error``（不把裸异常抛回 Qt）。
        """
        from host.memory import librarian

        data: dict[str, Any]
        op = str(payload.get("op") or "") if isinstance(payload, dict) else ""
        trace = str(payload.get("trace") or "") if isinstance(payload, dict) else ""
        try:
            db = self._memory_db()
            if db is None:
                data = {
                    "status": "unavailable",
                    "ok": False,
                    "error": "brain 未初始化（记忆库写入不可用，详见日志）",
                }
            else:
                ident = self._memory_ident()
                data = librarian.memory_write_dispatch(
                    db, payload,
                    character=ident["character"],
                    user_key=ident["user_key"],
                    source="ui",
                    trace=trace,
                )
            status = str(data.get("status") or "")
            if status == "ok":
                log.info("[ui.memory] 写操作完成：op=%s trace=%s req=%s（asyncio 线程已提交）",
                         op, trace or "-", req_id or "-")
            else:
                log.warning("[ui.memory] 写操作失败：op=%s trace=%s status=%s error=%s",
                            op, trace or "-", status, str(data.get("error"))[:120])
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[ui] 记忆库写操作失败（降级返回，不抛到 Qt）")
            data = {"status": "error", "ok": False,
                    "error": f"{type(exc).__name__}: {exc}"}
        self.inbox.put({"k": "memory_write", "req_id": str(req_id), "data": data})

    async def memory_audit(self, req_id: str = "", limit: int = 100) -> None:
        """读审计 tail（只读）→ ``inbox{memory_audit}``。"""
        from host.memory import librarian

        try:
            db = self._memory_db()
            if db is None:
                data: dict[str, Any] = {
                    "status": "unavailable",
                    "reason": "brain 未初始化（审计不可用，详见日志）",
                }
            else:
                data = librarian.memory_audit(db, limit=int(limit or 100))
            log.info("[ui.memory] 审计 tail：status=%s req=%s", data.get("status"), req_id or "-")
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[ui] 记忆库审计读取失败（降级返回，不抛到 Qt）")
            data = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        self.inbox.put({"k": "memory_audit", "req_id": str(req_id), "data": data})

    # -- 给 UI 查询的只读状态（跨线程读取 bool/引用是安全的）-------------
    @property
    def is_ui_ready(self) -> bool:
        return bool(self.ui_ready)


# --------------------------------------------------------------------------- #
# Qt 应用：托盘 + 聊天窗 + 事件泵
# --------------------------------------------------------------------------- #
class UiBridge:
    """Qt 主循环与 asyncio 主流程的黏合层。"""

    def __init__(
        self,
        cfg: ConfigManager,
        args: Any,
        *,
        integration_factory: Optional[Callable[[ConfigManager, Mailbox], Any]] = None,
    ) -> None:
        self.cfg = cfg
        self.args = args
        self._factory = integration_factory or (
            lambda cfg_, inbox_: UiIntegration(cfg_, inbox_, **self._integration_kwargs())
        )
        self.app = QApplication.instance() or QApplication(sys.argv[:1])
        self.app.setApplicationName("BandoriPet")
        self.app.setQuitOnLastWindowClosed(False)          # 关窗最小化到托盘，不退出进程
        # P0（design-ui-console §2.1）：QApplication 创建后立即应用全局主题。
        # 颜色/尺度唯一真相源 = host/ui/tokens.py；ui.theme=light/dark/system。
        # apply_theme 内部异常兜底，绝不影响窗口与业务；这里只记录实际主题便于排查。
        self.theme = "light"
        try:
            self.theme = apply_theme(self.app, cfg)
        except Exception:                                  # noqa: BLE001
            log.warning("[ui] 全局主题应用失败（继续用 Qt 默认样式；不影响业务）", exc_info=True)
        log.info("[ui] 全局主题：%s（token 唯一源 host/ui/tokens.py；支持 light/dark/system）",
                 self.theme)

        self.inbox = Mailbox(maxsize=8192)
        self.integration: Optional[UiIntegration] = None
        self.loop_thread: Optional[AsyncLoopThread] = None
        self.run_future = None
        self.exit_code = 0
        self._finished = False
        self._ready_announced = False
        self._turn_done_count = 0
        self._stream_delta_count = 0
        #: 权威终稿是否已在 TTS 前送过聊天窗（避免 turn_done 重复校正/插两遍）
        self._final_text_done = False
        #: 检查更新防重入（下载/迁移期间按钮再点只提示）
        self._update_busy = False
        self._quit_poll: Optional[QTimer] = None
        self._quit_deadline = 0.0
        self._autoclose_timer: Optional[QTimer] = None

        display_name = "仓田真白"
        self.chat = ChatWindow(display_name)
        self._settings_dialog: Any = None
        #: 最近一次 ``pet.ready`` 报来的实际服装（Qt 线程只读）。设置窗新开时先按它
        #: 对齐一次，避免 host 内存里的 config 快照比 pet 实际服装旧（右键换装只写盘）。
        self._last_pet_costume = ""
        #: pet 在线状态（None=还没收到过事件 → 回退问 integration；True/False=事件已确认）。
        self._pet_online_flag: Optional[bool] = None
        #: 记忆库窗（记忆库 v0 / task-7）：非模态单例；关窗只隐藏，下次显示并刷新。
        self._memory_dialog: Any = None
        #: 控制台窗（v1.1.0）：非模态单例；关窗只隐藏，下次重新注入当前 assets 再显示。
        self._console_dialog: Any = None
        #: 手机伴游配对窗（S8）：非模态单例。
        self._pairing_dialog: Any = None
        #: 记忆库查询的请求序号（防旧结果覆盖新结果；Qt 线程只递增）
        self._memory_req_seq = 0
        self._memory_last_snapshot_req = ""
        self._memory_last_query_req = ""
        self._memory_last_detail_req = ""
        #: v2（task-23 阶段 B）：写操作/审计 tail 的请求序号（防旧结果覆盖）
        self._memory_last_write_req = ""
        self._memory_last_audit_req = ""
        # M5 批次 A 接线（task-16）：托盘「设置…」→ UiBridge.open_settings（非模态）。
        # v1.1.0 P0：保存经 on_settings_saved 用 ConfigManager 事务写盘；运行时 apply 仍只做
        # 「需重启」提示，不伪造即时生效。
        # 记忆库 v0 接线（task-7）：托盘「记忆库…」→ UiBridge.open_memory（非模态只读窗，不写 DB）。
        self.tray = TrayController(muted=bool(cfg.get("voice.mute", False)),
                                   settings_opener=self.open_settings,
                                   memory_opener=self.open_memory)
        self._wire_signals()
        self._pump_timer = QTimer()
        self._pump_timer.setInterval(PUMP_INTERVAL_MS)
        self._pump_timer.timeout.connect(self._pump)
        self._selfcheck = bool(getattr(args, "ui_selfcheck", False))
        self._sc_timer: Optional[QTimer] = None
        self._sc_state = "wait_ready"
        self._sc_next_at = 0.0
        self._sc_deadline = 0.0
        self._sc_turn_before = 0
        log.info("[ui] Qt 主线程就绪；聊天窗/托盘已创建（关窗=最小化到托盘，退出请用托盘菜单或 Ctrl+C）")

    # ------------------------------------------------------------------ #
    # 信号接线（Qt 主线程）
    # ------------------------------------------------------------------ #
    def _wire_signals(self) -> None:
        self.chat.message_submitted.connect(self.on_user_text)
        self.chat.interrupt_requested.connect(self.on_interrupt)
        self.chat.closed_to_tray.connect(self.on_chat_hidden)
        # task-22（用户 2026-11-23）：「新聊天」按钮 → 后端开新会话（asyncio 线程），
        # 成功后后端回调 _notify_new_chat → inbox new_chat → 清屏 + 系统提示。
        self.chat.new_chat_requested.connect(self.on_new_chat)
        self.chat.update_requested.connect(self.on_check_update)
        self.chat.memory_requested.connect(self.open_memory)
        self.chat.settings_requested.connect(self.open_settings)
        # 控制台（v1.1.0）：独立非模态窗；预览/恢复都经 asyncio 线程的 Integration。
        self.chat.console_requested.connect(self.open_console)
        self.chat.replay_requested.connect(self.on_replay_requested)
        # 记忆库 v0 辅助入口（task-7）：托盘「记忆库…」（聊天窗按钮见 progress-S6m 待办：
        # 本轮已试做但因 test_ui_s6 的 UiBridge.run offscreen 用例既有偶发不稳定而回滚，单独复验后再加）。
        self.tray.open_chat_requested.connect(self.on_open_chat)
        self.tray.memory_requested.connect(self.open_memory)
        self.tray.pet_toggle_requested.connect(self.on_pet_toggle)
        self.tray.mute_toggle_requested.connect(self.on_mute_toggle)
        self.tray.quit_requested.connect(self.on_quit)

    # ------------------------------------------------------------------ #
    # 设置窗（M5 批次 A 入口 + v1.1.0 P0 真落盘）
    # ------------------------------------------------------------------ #
    def open_settings(self) -> None:
        """托盘「设置…」→ 非模态打开设置窗（用户动作路径，可聚焦；不阻塞事件循环）。"""
        from host.ui.settings import open_settings
        dlg = self._settings_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()          # 用户动作路径，合法抢前台
                    return
            except Exception:                     # noqa: BLE001
                log.debug("设置窗 raise 失败", exc_info=True)
        self._settings_dialog = open_settings(self.cfg, parent=self.chat,
                                              on_save=self.on_settings_saved)
        # 打开瞬间先对齐一次：①磁盘最新（pet 右键换装已写盘）；②pet.ready 的实际服装
        # （host 内存里的 cfg 快照可能比 pet 实际服装旧；不等 1.5s 定时器）。
        dlg = self._settings_dialog
        try:
            dlg._sync_from_disk()
            if self._pet_online():
                if self._last_pet_costume:
                    dlg.note_runtime_costume(self._last_pet_costume, source="open_settings")
            else:
                # pet 未连上：不要把「已同步宠物菜单」写成成功态（磁盘值≠实际服装）。
                dlg.note_pet_offline("open_settings")
        except Exception:                                      # noqa: BLE001
            log.debug("[ui] 设置窗打开时同步宠物实际服装失败（忽略）", exc_info=True)

    def _pet_online(self) -> bool:
        """pet 是否在线：优先用事件跟踪（pet_assets/pet_offline），未收到事件再问 integration。"""
        integration = self.integration
        if integration is None:
            return False
        if self._pet_online_flag is not None:
            return bool(self._pet_online_flag)
        try:
            return bool(integration.pet_online())
        except Exception:                                      # noqa: BLE001
            return False

    def on_settings_saved(self, payload: dict[str, Any]) -> bool:
        """设置保存回调：``ConfigManager`` 事务写盘 → 聊天窗反馈 + ``settings.saved`` 日志。

        * 写入用 :func:`persist_changed_settings`：优先 ``ConfigManager.set_many``；没有则
          ``with cfg.transaction(): cfg.set(key, value, save=False)``（退出时一次原子
          ``cfg.save()``），失败回滚内存、磁盘不部分写；
        * 写入 ``payload["changed"]``（最小变更集）；``payload["values"]`` 只补「与磁盘现值
          不同」的键（旧 payload/直接调用也能落盘）；
        * 成功：聊天窗「设置已保存（N 项）」；``needs_restart`` 里的键明确提示需重启；
        * 失败：回滚内存、磁盘保持原值；聊天窗显示错误并**返回 False**，让设置窗保持
          打开（``SettingsDialog.save`` 识别 False 后不 accept），原值保留；
        * **不做运行时 apply**：除提示外不重建 LLM/TTS/ASR/模型；需重启项只提示。
        """
        changed = dict(payload.get("changed") or {})
        values = dict(payload.get("values") or {})
        updates = _collect_setting_updates(self.cfg, changed, values)
        try:
            evidence = persist_changed_settings(self.cfg, updates)
        except Exception as exc:                                   # noqa: BLE001
            log.exception("[settings.saved] 失败：已回滚，config.json 与原值保持不变（keys=%s）",
                          sorted(updates))
            message = (
                f"设置保存失败：{type(exc).__name__}: {exc}\n"
                "已回滚：config.json 与原值保持不变（没有部分写入）。"
            )
            try:
                self.chat.append_system(message)
            except Exception:                                      # noqa: BLE001
                log.debug("设置保存失败提示写入聊天窗失败", exc_info=True)
            return False
        needs_restart = [key for key in (payload.get("needs_restart") or [])
                         if key in updates]
        runtime_keys: list[str] = []
        if "models.active_costume" in updates:
            costume = str(updates["models.active_costume"])
            online = bool(getattr(self.integration, "pet_online", lambda: False)())
            if online:
                self._submit_coro(
                    self.integration.switch_costume(costume, source="settings"),
                    "settings_costume")
                runtime_keys.append("models.active_costume")
                needs_restart = [key for key in needs_restart
                                 if key != "models.active_costume"]
        if "ui.theme" in updates:
            try:
                self.theme = apply_theme(self.app, self.cfg)
                runtime_keys.append("ui.theme")
                needs_restart = [key for key in needs_restart if key != "ui.theme"]
                log.info("[settings.saved] 运行时主题已切换：theme=%s", self.theme)
            except Exception:                                      # noqa: BLE001
                log.warning("[settings.saved] 运行时切换主题失败（重启后生效）", exc_info=True)
        count = int(evidence.get("count", len(updates)))
        log.info("[settings.saved] event=settings.saved count=%d keys=%s "
                 "needs_restart=%s path=%s",
                 count, sorted(updates), needs_restart, evidence.get("path", ""))
        # 用户操作日志：成功保存只记**键名**（不记值）；secret 类键只留
        # 「键名 + <redacted>」，绝不把 api_key 之类的值写进 user-actions jsonl。
        action_log.record(
            "settings.save",
            keys=sorted(str(key) for key in updates),
            count=count,
            needs_restart=[str(key) for key in needs_restart],
            runtime=[str(key) for key in runtime_keys],
            secrets={str(key): action_log.REDACTED for key in updates
                     if action_log.is_secret_key(key)},
        )
        lines = [f"设置已保存（{count} 项）"]
        if runtime_keys:
            lines.append("正在切换服装…（约 1–2 秒，换装期间会短暂隐藏画面）")
        if needs_restart:
            lines.append("需重启后生效：" + "、".join(needs_restart))
        others = [key for key in updates
                  if key not in needs_restart and key not in runtime_keys]
        if others:
            lines.append("其余已写入 config.json，未做运行时应用：" + "、".join(others))
        try:
            self.chat.append_system("\n".join(lines))
        except Exception:                         # noqa: BLE001
            log.debug("设置保存成功提示写入聊天窗失败", exc_info=True)
        return True

    # ------------------------------------------------------------------ #
    # 控制台（v1.1.0）：非模态单例；预览/恢复全部投递到 asyncio 线程
    # ------------------------------------------------------------------ #
    def _console_assets(self) -> dict[str, list[str]]:
        """当前模型包的动作/表情词表（``Integration.pet_assets()`` 的 Qt 线程只读副本）。"""
        integration = self.integration
        getter = getattr(integration, "pet_assets", None)
        if callable(getter):
            try:
                data = getter()
                if isinstance(data, dict):
                    def _names(key: str) -> list[str]:
                        raw = data.get(key)
                        if not isinstance(raw, (list, tuple)):
                            return []
                        return [str(name) for name in raw if str(name)]

                    return {
                        "motion_names": _names("motion_names"),
                        "expression_names": _names("expression_names"),
                    }
            except Exception:                                  # noqa: BLE001
                log.debug("[ui] 读取控制台 assets 失败（注入空列表）", exc_info=True)
        return {"motion_names": [], "expression_names": []}

    def open_console(self) -> None:
        """聊天窗左栏「控制台」→ 非模态打开控制台窗（单例，显示前重新注入 assets）。

        * 已打开：刷新词表并**带到最前**，不重复创建；
        * 已关闭（隐藏）：复用同一窗口，重新注入当前模型包词表再显示；
        * 首次：``open_console_window(assets, activate=True)`` + 接线；
        * 窗口本身**不显示运行日志**，只有一行用户级状态。
        """
        assets = self._console_assets()
        dlg = self._console_dialog
        if dlg is not None:
            try:
                dlg.set_assets(assets)
                if dlg.isVisible():
                    self._bring_to_front(dlg, "控制台（已打开）")
                    log.info("[ui] 控制台窗已打开 → 刷新词表并带到最前（不重复创建）")
                else:
                    self._bring_to_front(dlg, "控制台（重新打开）")
                    log.info("[ui] 控制台窗重新打开 → 已注入当前模型包词表")
                return
            except Exception:                                  # noqa: BLE001
                log.debug("[ui] 复用控制台窗失败（将新建）", exc_info=True)
        from host.ui.console import open_console_window

        try:
            dlg = open_console_window(assets, parent=self.chat, activate=True)
        except Exception:                                      # noqa: BLE001
            log.exception("[ui] 打开控制台窗失败（不影响聊天/语音）")
            return
        dlg.preview_requested.connect(self.on_console_preview)
        dlg.closed_to_host.connect(self.on_console_hidden)
        self._console_dialog = dlg
        self._bring_to_front(dlg, "控制台（首次打开）")
        log.info("[ui] 用户动作 → 打开控制台窗（动作 %d / 表情 %d；非模态；不显示运行日志）",
                 len(assets.get("motion_names") or []),
                 len(assets.get("expression_names") or []))

    def on_console_preview(self, kind: str, tag: str) -> None:
        """控制台选中动作/表情 → ``Integration.preview``（asyncio 线程，10s 后恢复待机）。"""
        log.info("[ui] 控制台选择预览：kind=%s tag=%r → asyncio pet.preview", kind, tag)
        if (self.integration is None or self.loop_thread is None
                or not getattr(self.loop_thread, "running", False)):
            log.warning("[ui] 控制台预览：asyncio 线程未运行 → 忽略（不阻塞 Qt 线程）")
            return
        self._submit_coro(self.integration.preview(str(kind), str(tag)), "console_preview")

    def on_console_hidden(self) -> None:
        """关闭控制台 → 取消 10s 计时并**立即恢复待机**（经 asyncio 线程）。"""
        log.info("[ui] 控制台窗关闭 → 立即恢复待机（取消 10s 计时；UI 不显示错误栈）")
        if (self.integration is None or self.loop_thread is None
                or not getattr(self.loop_thread, "running", False)):
            log.debug("[ui] 控制台关闭：asyncio 线程未运行 → 无需恢复")
            return
        self._submit_coro(self.integration.stop_preview(), "console_stop_preview")

    def open_pairing(self) -> None:
        """S8：打开手机伴游配对二维码窗（需已启用 companion.enabled）。"""
        if (self.integration is None or self.loop_thread is None
                or not getattr(self.loop_thread, "running", False)):
            self.chat.append_system("双端服务尚未就绪，请稍后再试。")
            return
        try:
            bundle = self.loop_thread.submit(
                self.integration.get_pairing_bundle(), timeout=5.0,
            )
        except Exception as exc:                                   # noqa: BLE001
            log.warning("[ui.pairing] 获取配对信息失败：%s", exc)
            self.chat.append_system(f"获取手机配对信息失败：{exc}")
            return
        if not bundle or not bundle.get("ok"):
            reason = str((bundle or {}).get("error") or "未启用 companion.enabled")
            self.chat.append_system(f"手机伴游未启用或不可用：{reason}")
            return
        from host.ui.pairing import open_pairing_dialog

        def _refresh() -> dict[str, Any] | None:
            if self.integration is None or self.loop_thread is None:
                return None
            return self.loop_thread.submit(self.integration.get_pairing_bundle(), timeout=5.0)

        def _revoke() -> None:
            if self.integration is not None and self.loop_thread is not None:
                self._submit_coro(self.integration.revoke_companion_devices(), "companion_revoke")

        dlg = self._pairing_dialog
        if dlg is not None:
            try:
                dlg.set_bundle(bundle)
                self._bring_to_front(dlg, "手机伴游配对（复用）")
                return
            except Exception:                                      # noqa: BLE001
                log.debug("[ui.pairing] 复用配对窗失败（将新建）", exc_info=True)
        dlg = open_pairing_dialog(
            bundle,
            on_refresh=_refresh,
            on_revoke=_revoke,
            parent=self.chat,
            activate=True,
        )
        self._pairing_dialog = dlg
        self._bring_to_front(dlg, "手机伴游配对")

    # ------------------------------------------------------------------ #
    # 记忆库（记忆库 v0 / task-7）：非模态只读窗；DB 查询全部经 asyncio 线程
    # ------------------------------------------------------------------ #
    def _memory_display_name(self) -> str:
        integration = self.integration
        brain = getattr(integration, "brain", None) if integration is not None else None
        name = str(getattr(brain, "display_name", "") or "")
        return name or "仓田真白"

    def open_memory(self) -> None:
        """托盘「记忆库…」/ pet 右键「记忆库…」→ 非模态打开只读记忆库窗。

        * 单例：已打开就**带到最前** + 刷新，不重复创建（design §2.1）；
        * 只读 v0：**不写 DB/config**；数据查询先 ``_submit_coro`` 进 asyncio 线程；
        * **用户动作路径必须抢前台**（D-061 真机反馈：旧实现只 ``show/raise_`` 不激活，
          Windows 前台锁下窗口停在其它窗口后面，用户看不到 → 以为「打不开」）。
        """
        dlg = self._memory_dialog
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.request_refresh()
                    self._bring_to_front(dlg, "记忆库（已打开）")
                    log.info("[ui] 记忆库窗已打开 → 刷新并带到最前（不重复创建）")
                    return
            except Exception:                                      # noqa: BLE001
                log.debug("[ui] 记忆库窗前置失败（忽略）", exc_info=True)
        from host.ui.memory import open_memory_window

        try:
            dlg = open_memory_window(self._memory_display_name(), parent=self.chat,
                                     activate=True)
        except Exception:                                          # noqa: BLE001
            log.exception("[ui] 打开记忆库窗失败（不影响聊天/语音）")
            return
        dlg.snapshot_requested.connect(self.on_memory_refresh)
        dlg.query_requested.connect(self.on_memory_query)
        dlg.detail_requested.connect(self.on_memory_detail)
        dlg.write_requested.connect(self.on_memory_write)
        dlg.audit_requested.connect(self.on_memory_audit)
        dlg.closed_to_host.connect(self.on_memory_hidden)
        self._memory_dialog = dlg
        self._bring_to_front(dlg, "记忆库（首次打开）")
        log.info("[ui] 用户动作 → 打开记忆库窗（v2 可编辑；写库经 asyncio 线程；已强制前置）")
        dlg.request_refresh()

    def _bring_to_front(self, win: Any, reason: str) -> None:
        """用户动作路径：Qt 层 show/raise/activate + Windows 前台补偿（D-061）。

        不这么做的话，后台进程新建的窗口会被前台锁挡在其它窗口后面（用户看不到）。
        """
        try:
            win.showNormal()
            win.raise_()
            win.activateWindow()
        except Exception:                                          # noqa: BLE001
            log.warning("[ui] Qt 层前置失败（忽略）", exc_info=True)
        forced = False
        if sys.platform == "win32":
            try:
                forced = self._win32_force_foreground(int(win.winId()))
            except Exception:                                      # noqa: BLE001
                log.debug("[ui] 窗口前台补偿失败（忽略）", exc_info=True)
        log.info("[ui] 已把窗口带到最前（原因=%s，AttachThreadInput=%s，visible=%s，active=%s）",
                 reason, forced, win.isVisible(), win.isActiveWindow())

    def _next_memory_req(self, prefix: str) -> str:
        self._memory_req_seq += 1
        return f"{prefix}-{self._memory_req_seq}"

    def on_memory_refresh(self) -> None:
        """记忆库窗「打开/刷新/重新检查」→ 查快照 + 首屏列表（全在 asyncio 线程）。"""
        dlg = self._memory_dialog
        if dlg is None:
            return
        if self.integration is None:
            dlg.apply_unavailable("宿主还在启动（asyncio 侧未就绪）；稍后点「重新检查」")
            return
        dlg.set_loading()
        self._memory_last_snapshot_req = self._next_memory_req("snap")
        self._memory_last_query_req = self._next_memory_req("query")
        self._submit_coro(
            self.integration.memory_snapshot(self._memory_last_snapshot_req), "memory_snapshot")
        params = dlg.query_params()
        self._submit_coro(
            self.integration.memory_query(self._memory_last_query_req, **params), "memory_query")

    def on_memory_query(self, params: Any = None) -> None:
        """搜索防抖/筛选/翻页（只查列表，不动快照）。"""
        dlg = self._memory_dialog
        if dlg is None:
            return
        if self.integration is None:
            dlg.apply_unavailable("宿主还在启动（asyncio 侧未就绪）；稍后点「重新检查」")
            return
        payload = dict(params or {}) if isinstance(params, dict) else dlg.query_params()
        self._memory_last_query_req = self._next_memory_req("query")
        self._submit_coro(
            self.integration.memory_query(self._memory_last_query_req, **payload), "memory_query")

    def on_memory_detail(self, memory_id: int) -> None:
        """左栏选中某条 → 查详情。"""
        dlg = self._memory_dialog
        if dlg is None or self.integration is None:
            return
        self._memory_last_detail_req = self._next_memory_req("detail")
        self._submit_coro(
            self.integration.memory_detail(self._memory_last_detail_req, int(memory_id)),
            "memory_detail")

    def on_memory_write(self, payload: Any = None) -> None:
        """记忆库窗写操作（新增/编辑/删除/置顶/导入/导出/备份）→ asyncio 线程写库。

        Qt 线程只投递：``_submit_coro(UiIntegration.memory_write(...))``；
        结果经 inbox ``memory_write`` → ``_dispatch`` → 窗口 ``apply_write_result``。
        """
        dlg = self._memory_dialog
        if dlg is None:
            return
        if self.integration is None:
            dlg.apply_write_result({
                "status": "unavailable", "ok": False,
                "error": "宿主还在启动（asyncio 侧未就绪）；稍后再试",
            })
            return
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        self._memory_last_write_req = self._next_memory_req("write")
        self._submit_coro(
            self.integration.memory_write(self._memory_last_write_req, data), "memory_write")
        log.info("[ui.memory] 写请求已投递 asyncio：op=%s trace=%s req=%s（Qt 线程不碰 DB）",
                 data.get("op"), data.get("trace") or "-", self._memory_last_write_req)

    def on_memory_audit(self, limit: int = 100) -> None:
        """「查看审计」→ 读审计 jsonl tail（只读，asyncio 线程）→ inbox `memory_audit`。"""
        dlg = self._memory_dialog
        if dlg is None:
            return
        if self.integration is None:
            dlg.apply_audit({"status": "unavailable", "reason": "宿主还在启动（asyncio 侧未就绪）"})
            return
        self._memory_last_audit_req = self._next_memory_req("audit")
        self._submit_coro(
            self.integration.memory_audit(self._memory_last_audit_req, limit=int(limit or 100)),
            "memory_audit")

    def on_memory_hidden(self) -> None:
        log.info("[ui] 记忆库窗关闭 → 仅隐藏（v2：写库只经 asyncio 线程，关窗不丢数据）")

    def _integration_kwargs(self) -> dict[str, Any]:
        a = self.args
        return {
            "character": a.character,
            "costume": a.costume,
            "models_dir": a.models_dir,
            "port": a.port,
            "token": a.token,
            "spawn_pet": a.spawn_pet,
            "demo": a.demo,
            "chat": False,                 # UI 自带输入，不用 stdin
            "voice": bool(a.voice),
            "once": "",                    # UI 模式不走 --once（一次一轮用 --once 单独跑）
            "seconds": a.seconds,
            "interrupt_after": 0.0,
            "pet_timeout": a.pet_timeout,
            "no_tts": a.no_tts,
            "db_path": a.db,
        }

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def run(self) -> int:
        try:
            self.integration = self._factory(self.cfg, self.inbox)
            self.loop_thread = AsyncLoopThread("host-async", on_error=self._on_async_error)
            self.loop_thread.start()
            self.run_future = self.loop_thread.submit(self.integration.run())
            log.info("[ui] asyncio 线程已启动（AsyncLoopThread=host-async），Integration.run() 已提交")
        except Exception:                                          # noqa: BLE001
            log.exception("[ui] 启动失败")
            return 1

        self.tray.show()
        # D-006e：托盘图标用户未必看得到（Win11 ^ 溢出区）→ 同一图标设为应用/窗口图标，
        # 聊天窗是普通窗口，任务栏 / Alt+Tab 至少给用户一个入口。
        self.app.setWindowIcon(self.tray.icon)
        log.info("[ui] 应用/窗口图标已设置（与托盘同一图标；任务栏/Alt+Tab 可见）：iconNull=%s",
                 self.app.windowIcon().isNull())
        # D-006b（用户裁决 2026-11-17 01:46）：**启动时聊天窗默认可见**，但只
        # show()/raise_()，**绝不抢前台**——不调 activateWindow()、不调
        # AttachThreadInput/SetForegroundWindow。D-006 的结论不变：后台进程抢前台
        # 会被 Windows 静默拒绝；焦点只走「用户动作」路径（点已可见的窗口 / 托盘 /
        # 双击桌宠）——用户点一下窗口即满足「最近有用户输入动作」，这才是能打字的关键。
        self._show_chat_at_startup()
        self.chat.append_system("启动中…（等 pet / 大脑 / TTS 就绪）")
        self.tray.show_message("BandoriPet", "已启动：聊天窗已打开（不抢前台），点一下输入框即可打字")
        self._pump_timer.start()
        QTimer.singleShot(250, lambda: self._log_active_window(
            "启动后（聊天窗可见、不应抢前台/不应有输入焦点）"))
        if self._selfcheck:
            self._start_selfcheck()

        try:
            code = int(self.app.exec())
        finally:
            self._pump_timer.stop()
            self.tray.hide()
            self._stop_async_loop()
        return self.exit_code if self.exit_code else code

    # ------------------------------------------------------------------ #
    # 启动可见性（D-006b）：显示出来，但绝不抢前台
    # ------------------------------------------------------------------ #
    def _show_chat_at_startup(self) -> None:
        """启动时把聊天窗**显示出来**（用户裁决 01:46：「启动时聊天窗默认可见」）。

        **只调** ``ChatWindow.show_visible_without_focus()``（内部只有 ``show()/raise_()``）：
        不调 ``activateWindow()``、不调 ``AttachThreadInput/SetForegroundWindow`` —— D-006
        的结论不变（后台进程抢前台会被 Windows 静默拒绝，重试也没用）。
        焦点仍只在**用户动作**路径里拿（用户点一下已可见的窗口/托盘/双击桌宠）。
        """
        try:
            self.chat.show_visible_without_focus()
            log.info("[ui] 启动时显示聊天窗：visible=%s（只 show/raise_，未调 activateWindow/"
                     "AttachThreadInput，不抢前台；用户动作路径仍会合法聚焦）",
                     self.chat.isVisible())
        except Exception:                                          # noqa: BLE001
            log.warning("[ui] 启动时显示聊天窗失败（忽略；仍可由托盘/双击桌宠打开）",
                        exc_info=True)

    # ------------------------------------------------------------------ #
    # 焦点（D-006）：只有「用户动作触发」的打开才指望合法拿到前台
    # ------------------------------------------------------------------ #
    def _log_active_window(self, prefix: str) -> None:
        active = self.app.activeWindow()
        title = None
        if active is not None:
            with contextlib.suppress(Exception):
                title = active.windowTitle()
        if active is self.chat:
            title = f"{title}（=聊天窗）"
        log.info("[ui] %s：activeWindow=%r；chat.visible=%s；input.hasFocus=%s",
                 prefix, title, self.chat.isVisible(), self.chat.input_has_focus)

    def _focus_chat(self, reason: str = "用户动作") -> None:
        """把前台/焦点交给聊天窗（仅限用户动作路径）。

        在 Windows 上补 ``AttachThreadInput + SetForegroundWindow``：
        从托盘点击/双击桌宠进来时，本进程刚有用户输入，前台锁允许切换；
        attach 当前前台线程是为了绕过「后台进程不能抢前台」的静默拒绝。
        """
        win = self.chat
        try:
            win.raise_()
            win.activateWindow()
            win.focus_input()
        except Exception:                                          # noqa: BLE001
            log.warning("[ui] Qt 层聚焦失败（忽略）", exc_info=True)
        forced = self._win32_force_foreground() if sys.platform == "win32" else False
        win.focus_input()                                          # 再补一次（焦点可能被系统挪走）
        log.info("[ui] 聚焦聊天窗（原因=%s，AttachThreadInput=%s）", reason, forced)
        QTimer.singleShot(150, lambda: self._log_active_window(f"聚焦后（{reason}）"))
        QTimer.singleShot(150, self._log_chat_exstyle)

    def _win32_force_foreground(self, hwnd: int | None = None) -> bool:
        """Windows：AttachThreadInput(当前前台线程) + SetForegroundWindow(指定 hwnd；缺省=聊天窗)。"""
        try:
            import ctypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            target = int(hwnd if hwnd is not None else self.chat.winId())
            foreground = int(user32.GetForegroundWindow() or 0)
            cur_thread = int(kernel32.GetCurrentThreadId())
            fg_thread = int(user32.GetWindowThreadProcessId(foreground, None)) if foreground else 0
            attached = False
            if fg_thread and fg_thread != cur_thread:
                attached = bool(user32.AttachThreadInput(cur_thread, fg_thread, True))
            user32.BringWindowToTop(target)
            user32.SetForegroundWindow(target)
            user32.SetFocus(target)
            if attached:
                user32.AttachThreadInput(cur_thread, fg_thread, False)
            log.debug("[ui] win32 前台补偿：hwnd=%s foreground_before=%s attached=%s",
                      target, foreground, attached)
            return attached
        except Exception:                                          # noqa: BLE001
            log.warning("[ui] win32 前台补偿失败（忽略）", exc_info=True)
            return False

    def _log_chat_exstyle(self) -> None:
        """D-006 第 4 条：确认 WS_EX_NOACTIVATE **没有**误套在 chat 窗口上。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = int(self.chat.winId())
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            ex = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            noactivate = bool(ex & WS_EX_NOACTIVATE)
            log.info("[ui] chat 窗口扩展样式：ex=0x%08X WS_EX_NOACTIVATE=%s（必须 False；"
                     "该样式只允许 pet 窗口用）", ex, noactivate)
        except Exception:                                          # noqa: BLE001
            log.debug("[ui] 读取窗口扩展样式失败（忽略）", exc_info=True)

    def _stop_async_loop(self) -> None:
        try:
            if self.run_future is not None and not self.run_future.done():
                with contextlib.suppress(Exception):
                    self.loop_thread.call_threadsafe(self.integration._request_stop, "UI 退出")
                with contextlib.suppress(Exception):
                    self.run_future.result(timeout=10.0)
        finally:
            if self.loop_thread is not None:
                with contextlib.suppress(Exception):
                    self.loop_thread.stop(timeout=5.0)
        log.info("[ui] Qt 主循环已退出（exit=%d）", self.exit_code)

    # ------------------------------------------------------------------ #
    # asyncio → Qt：事件泵（QTimer，主线程）
    # ------------------------------------------------------------------ #
    def _pump(self) -> None:
        for event in self.inbox.drain():
            try:
                self._dispatch(event)
            except Exception:                                      # noqa: BLE001
                log.exception("[ui] 事件分发失败（忽略）：%r", event)
        if self.integration is not None and self.integration.is_ui_ready and not self._ready_announced:
            self._announce_ready()
        if self.run_future is not None and self.run_future.done() and not self._finished:
            self._finish("asyncio 主流程结束")

    def _finish_stream(self, reply: str) -> None:
        """收尾聊天窗当前流式回复（task-20 根因修复，Qt 主线程）。

        * 有权威最终文本 → ``chat.end_stream(reply)``：**整段替换**流式正文，逐字一致；
        * 没有（异常/被打断）→ ``chat.end_stream()`` 旧行为（只补换行，保留已显示内容）。
        """
        reply = str(reply or "")
        if reply:
            self.chat.end_stream(reply)
            log.info("[ui] 聊天窗流式正文按最终文本校正：%d 字（流式 delta=%d 段）",
                     len(reply), self._stream_delta_count)
        else:
            self.chat.end_stream()
            log.info("[ui] 流式收尾：无最终文本（异常/打断）→ 保留已显示内容（delta=%d 段）",
                     self._stream_delta_count)

    def _dispatch(self, event: Any) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("k") or "")
        if kind == "delta":
            self._stream_delta_count += 1
            self.chat.append_stream_delta(str(event.get("text") or ""))
        elif kind == "delta_end":
            # task-20：**不在这里收尾**。流式文本是 postprocess 的「前缀增量」，后处理最终
            # 文本可能改写已发前缀（如「那、那个」被收敛成「那个」再删句首填充）→ 只信流式
            # 内容会让聊天窗永久缺字。等 turn_done 带权威最终文本再校正（见 _finish_stream）。
            log.debug("[ui] 流式 delta 结束（等 turn_done 的最终文本校正聊天窗）")
        elif kind == "system":
            self.chat.append_system(str(event.get("text") or ""))
        elif kind == "user":
            # task-22：**只有语音输入**（FinalTranscript → UiIntegration._echo_user）走这里；
            # 文本框输入路径 ChatWindow.submit_text 已经自己 append_user，不能再重复显示。
            text = str(event.get("text") or "")
            if text:
                self.chat.append_user(text)
                log.info("[ui] 语音用户话术已显示到聊天窗：%r", text)
        elif kind == "new_chat":
            # task-22：后端已开新会话（旧会话保留、长期记忆不受影响）→ 清屏 + 系统提示。
            self.chat.clear_history()
            self.chat.append_system("—— 新聊天开始（长期记忆保留）——")
            self._stream_delta_count = 0
            log.info("[ui] 新聊天已清屏 conv_id=%s（旧会话保留；长期记忆继续生效）",
                     event.get("conv_id"))
            # 与记忆库适配：若记忆库窗开着，刷新一次（注入预览按「最新会话」拼，新会话后要更新；
            # 长期记忆/关系/心情本身不受影响）。窗口没开就不查，省一次 DB 读。
            dlg = self._memory_dialog
            if dlg is not None:
                try:
                    if dlg.isVisible():
                        dlg.request_refresh()
                        log.info("[ui] 新聊天 → 记忆库窗已请求刷新（长期记忆保留）")
                except Exception:                                  # noqa: BLE001
                    log.debug("[ui] 新聊天后刷新记忆库窗失败（忽略）", exc_info=True)
        elif kind == "ui_ready":
            pass                                    # 由 _pump 的 ready 检测统一播报
        elif kind == "pet_assets":
            # pet.ready / 换装后重发 ready：控制台窗开着就重注入词表。
            # 否则用户会拿上一套服装的动作名去点当前模型（实测会把 smile02 点成 ingameV2）。
            dlg = self._console_dialog
            if dlg is not None:
                try:
                    dlg.set_assets(self._console_assets())
                    log.info("[ui] 模型词表已更新 → 控制台动作/表情已刷新")
                except Exception:                                  # noqa: BLE001
                    log.debug("[ui] 刷新控制台词表失败（忽略）", exc_info=True)
            # 设置窗：右键换装（pet 自己的 _switch_costume）只重发 pet.ready。
            # 以 pet.ready 的实际服装为准刷新下拉，不依赖 config.json 是否已写成功。
            self._pet_online_flag = True
            costume = ""
            integration = self.integration
            if integration is not None:
                getter = getattr(integration, "last_pet_costume", None)
                if callable(getter):
                    try:
                        costume = str(getter() or "").strip()
                    except Exception:                      # noqa: BLE001
                        costume = ""
            if costume:
                self._last_pet_costume = costume
                settings = self._settings_dialog
                if settings is not None:
                    try:
                        if settings.isVisible() and settings.note_runtime_costume(
                                costume, source="pet_ready"):
                            log.info("[ui] pet.ready 服装 %r → 设置窗下拉已同步", costume)
                    except Exception:                              # noqa: BLE001
                        log.debug("[ui] 同步设置窗服装失败（忽略）", exc_info=True)
        elif kind == "pet_offline":
            # 换装期间 pet 崩溃/进程死：设置窗不能停在「已保存/已同步」的成功态。
            self._pet_online_flag = False
            peer = str(event.get("peer") or "")
            settings = self._settings_dialog
            if settings is not None:
                try:
                    if settings.isVisible():
                        settings.note_pet_offline(peer)
                        log.warning("[ui] pet 断开（%s）→ 设置窗提示改为「换装可能未生效」",
                                    peer or "-")
                except Exception:                                  # noqa: BLE001
                    log.debug("[ui] 设置窗处理 pet 断线失败（忽略）", exc_info=True)
        elif kind == "open_chat":
            reason = str(event.get("reason") or "")
            log.info("[ui] 收到「打开聊天窗」事件（%s）→ 转成用户动作路径", reason or "-")
            # 兼容既有双击路径的事件名；pet.menu（契约 v3）直接用它自己的原因文案
            self.on_open_chat("双击桌宠" if reason in ("", "pet_double_click") else reason)
        elif kind == "open_memory":
            log.info("[ui] 收到「打开记忆库」事件（%s）→ 记忆库只读窗（与托盘入口共用）",
                     event.get("reason") or "-")
            self.open_memory()
        elif kind == "assistant_final":
            # TTS 开始前就拿到权威终稿 → 立刻校正聊天窗（否则要等语音播完的 turn_done）
            self._finish_stream(str(event.get("text") or ""))
            self._final_text_done = True
        elif kind == "tts_message_meta":
            self.chat.attach_replay_meta(
                str(event.get("text") or ""),
                cache_key=str(event.get("cache_key") or ""),
                style_caption=str(event.get("style_caption") or ""),
                speed=float(event.get("speed") or 1.0),
                spoken=bool(event.get("spoken", True)),
            )
        elif kind == "replay_status":
            self.chat.set_replay_status(
                str(event.get("text") or ""),
                ok=bool(event.get("ok", True)),
            )
        elif kind == "update_progress":
            self.chat.append_system(str(event.get("text") or ""))
        elif kind == "update_checked":
            self._update_busy = False
            info = dict(event.get("info") or {})
            if not info.get("ok"):
                err = str(info.get("error") or "未知错误")
                self.chat.append_system(f"检查更新失败：{err}")
                QMessageBox.warning(self.chat, "检查更新失败", err)
            elif not info.get("is_newer"):
                cur = str(info.get("current") or "?")
                self.chat.append_system(f"检查更新：已是最新版本（{cur}）。")
                QMessageBox.information(self.chat, "检查更新",
                                        f"当前已是最新版本：v{cur}")
            else:
                latest = str(info.get("latest") or "?")
                notes = str(info.get("notes") or "").strip()
                if len(notes) > 1200:
                    notes = notes[:1200] + "…"
                text = f"发现新版本 v{latest}（当前 v{info.get('current')}）。\n\n{notes}\n\n" \
                       "现在下载并迁移旧数据吗？\n" \
                       "会迁移：聊天/关系库、config、语音包、ASR/模型运行时、日志缓存；\n" \
                       "不会迁移：旧版模型包（resources/models_patched）。"
                answer = QMessageBox.question(
                    self.chat, "发现新版本", text,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    self._update_busy = True
                    self.chat.append_system(
                        f"开始更新到 v{latest}：下载 → SHA256 校验 → 解压新目录 → 迁移旧数据…")
                    self._submit_coro(self.integration.apply_update(info), "apply_update")
                else:
                    self.chat.append_system(f"已取消更新到 v{latest}。")
        elif kind == "update_done":
            self._update_busy = False
            res = dict(event.get("result") or {})
            if res.get("ok"):
                target = str(res.get("target") or "")
                report = str(res.get("report_path") or "")
                self.chat.append_system(
                    f"更新完成：v{res.get('version')} 已准备在 {target}\n迁移报告：{report}")
                answer = QMessageBox.question(
                    self.chat, "更新完成",
                    f"新版本已下载并迁移旧数据：\n{target}\n\n"
                    "现在打开新版本并退出当前版本吗？\n"
                    "（旧目录保留，可回滚；迁移报告见 _data/update/）",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if answer == QMessageBox.StandardButton.Yes:
                    try:
                        from host import update as updater
                        updater.launch_new_after_exit(target, os.getpid())
                        self.chat.append_system("正在退出当前版本并启动新版本…")
                        self.on_quit()
                    except Exception as exc:                  # noqa: BLE001
                        QMessageBox.warning(self.chat, "启动新版本失败",
                                            f"{exc}\n请手动打开：{target}")
            else:
                err = str(res.get("error") or "未知错误")
                report = str(res.get("report_path") or "")
                self.chat.append_system(f"更新失败：{err}\n迁移报告：{report}")
                QMessageBox.critical(
                    self.chat, "更新失败",
                    f"{err}\n\n失败现场已保留，报告：\n{report}\n"
                    "可重试；旧版本目录未改动。")
        elif kind == "turn_done":
            self._turn_done_count += 1
            outcome = str(event.get("outcome") or "")
            error = str(event.get("error") or "").strip()
            actions = list(event.get("actions") or [])
            # task-20：先按**权威最终文本**校正流式正文（气泡/DB 同源），再考虑系统行；
            # 若 assistant_final 已经提前校正过，这里不再重复插入整行。
            if not getattr(self, "_final_text_done", False):
                self._finish_stream(str(event.get("reply") or ""))
            self._final_text_done = False
            if outcome == "error":
                # 之前只在日志里报错，聊天窗看起来"没反应"；这里明确告诉用户下一步怎么做。
                detail = error or "未知错误"
                hint = "请打开 1-启动与设置.cmd，在第 1 步重新填写 API Key 并点“保存并测试”。"
                self.chat.append_system(f"这次没有回复：{detail}\n{hint}")
                log.warning("[ui] 回合失败已提示用户：%s", detail)
            if bool(self.cfg.get("ui.debug_turn_notes", False)):
                if event.get("interrupted"):
                    note = "（被打断）"
                elif actions:
                    note = "（动作：" + "、".join(actions) + "）"
                else:
                    note = "（本轮完成）"
                self.chat.append_system(f"{note} outcome={outcome or '-'}")
                log.info("[ui] 回合收尾（调试行开 ui.debug_turn_notes=True）：outcome=%s "
                         "actions=%s 流式 delta=%d 段（第 %d 次）",
                         outcome or "-", actions, self._stream_delta_count,
                         self._turn_done_count)
            else:
                # task-20（用户 2026-11-23 要求）：调试系统行默认不显示，只落日志可诊断。
                log.info("[ui] 回合收尾：outcome=%s actions=%s 流式 delta=%d 段（第 %d 次；"
                         "调试系统行已关 ui.debug_turn_notes=False）",
                         outcome or "-", actions, self._stream_delta_count,
                         self._turn_done_count)
            self._stream_delta_count = 0
        elif kind == "memory_snapshot":
            dlg = self._memory_dialog
            if dlg is None:
                log.debug("[ui] 记忆库快照到达时窗口已不存在（忽略）")
            elif str(event.get("req_id") or "") == self._memory_last_snapshot_req:
                dlg.apply_snapshot(event.get("data") or {})
            else:
                log.debug("[ui] 丢弃过期记忆库快照：req=%r", event.get("req_id"))
        elif kind == "memory_query":
            dlg = self._memory_dialog
            if dlg is None:
                log.debug("[ui] 记忆库列表到达时窗口已不存在（忽略）")
            elif str(event.get("req_id") or "") == self._memory_last_query_req:
                dlg.apply_query(event.get("data") or {})
            else:
                log.debug("[ui] 丢弃过期记忆库列表：req=%r", event.get("req_id"))
        elif kind == "memory_detail":
            dlg = self._memory_dialog
            if dlg is None:
                log.debug("[ui] 记忆详情到达时窗口已不存在（忽略）")
            elif str(event.get("req_id") or "") == self._memory_last_detail_req:
                dlg.apply_detail(event.get("data") or {})
            else:
                log.debug("[ui] 丢弃过期记忆详情：req=%r", event.get("req_id"))
        elif kind == "memory_write":
            dlg = self._memory_dialog
            if dlg is None:
                log.debug("[ui] 记忆写结果到达时窗口已不存在（忽略）")
            elif str(event.get("req_id") or "") == self._memory_last_write_req:
                dlg.apply_write_result(event.get("data") or {})
            else:
                log.debug("[ui] 丢弃过期记忆写结果：req=%r", event.get("req_id"))
        elif kind == "memory_audit":
            dlg = self._memory_dialog
            if dlg is None:
                log.debug("[ui] 记忆审计结果到达时窗口已不存在（忽略）")
            elif str(event.get("req_id") or "") == self._memory_last_audit_req:
                dlg.apply_audit(event.get("data") or {})
            else:
                log.debug("[ui] 丢弃过期记忆审计结果：req=%r", event.get("req_id"))
        else:
            log.debug("[ui] 未知事件：%r", event)

    def _announce_ready(self) -> None:
        self._ready_announced = True
        msg = ("已就绪。聊天窗已打开（可见、不抢前台）：点一下输入框即可打字"
               "（Enter 发送 / Shift+Enter 换行 / Esc 打断）；"
               "被别的窗口挡住时点托盘图标/双击桌宠把它叫到前面；"
               "关窗收进托盘，退出用托盘菜单。")
        self.chat.append_system(msg)
        self.tray.show_message("BandoriPet", "已就绪：点一下聊天窗输入框即可对话")
        log.info("[ui] 启动完成：%s", msg)

    # ------------------------------------------------------------------ #
    # Qt → asyncio：控制入口（全部只投递，不阻塞主线程）
    # ------------------------------------------------------------------ #
    def _submit_coro(self, coro: Any, what: str) -> None:
        if self.loop_thread is None or not self.loop_thread.running:
            log.warning("[ui] asyncio 线程未运行，忽略：%s", what)
            coro.close()
            return
        try:
            future = self.loop_thread.submit(coro)
        except RuntimeError as exc:
            log.warning("[ui] 提交失败（%s）：%s", what, exc)
            coro.close()
            return

        def _done(fut: Any) -> None:
            with contextlib.suppress(Exception):
                exc = fut.exception()
                if exc is not None:
                    log.error("[ui] %s 执行异常：%r", what, exc)

        future.add_done_callback(_done)
        log.debug("[ui] 已提交到 asyncio：%s", what)

    def _ui_ready(self) -> bool:
        return bool(self.integration is not None and self.integration.is_ui_ready)

    # -- 聊天窗 ----------------------------------------------------------
    def on_user_text(self, text: str) -> None:
        log.info("[ui] 聊天窗回车发送（与打字框同一条路径）：%r", text)
        if not self._ui_ready():
            self.chat.append_system("还在启动中，稍等一下再发…")
            return
        self._submit_coro(self.integration._submit(text, "text"), "submit_user_text")

    def on_interrupt(self) -> None:
        log.info("[ui] 打断（按钮/Esc）")
        if not self._ui_ready():
            return
        self._submit_coro(
            self.integration._interrupt_active("UI 打断（按钮/Esc）", evidence=False),
            "interrupt",
        )
        self.chat.append_system("（已请求打断）")

    def on_replay_requested(self, meta: Any) -> None:
        if not self._ui_ready():
            self.chat.append_system("还在启动中，稍等一下再重播…")
            return
        payload = dict(meta) if isinstance(meta, dict) else {"text": str(meta or "")}
        self._submit_coro(self.integration.replay_tts(payload), "replay_tts")

    def on_chat_hidden(self) -> None:
        log.info("[ui] 聊天窗关闭 → 最小化到托盘（进程继续；托盘菜单可再打开）")
        self.tray.show_message("BandoriPet", "已最小化到托盘，双击托盘图标可打开聊天窗")
        # task-24（旧首脑第十七轮）：会话结束信号①=聊天窗关闭 → 后端异步补抽未抽记忆。
        # 只投递不阻塞关窗；每会话最多补抽 1 次由 Integration 保证（0 token 部分很快返回）。
        if (self.integration is not None and self.loop_thread is not None
                and getattr(self.loop_thread, "running", False)):
            self._submit_coro(self.integration.catchup_session("chat_window_close"),
                              "session_catchup")

    def on_open_chat(self, reason: str = "") -> None:
        """D-006：打开/聚焦聊天窗**只由用户动作触发**（托盘点击/菜单、双击桌宠）。

        D-006b 起启动时聊天窗已可见；这里恢复「用户动作路径」的聚焦语义：
        窗口被别的窗口挡住时抬到前面并把焦点给输入框（用户动作 = 合法的前台切换）。
        """
        reason = str(reason or "托盘/双击")
        log.info("[ui] 用户动作（%s）→ 打开/聚焦聊天窗（此路径合法抢前台）", reason)
        self.chat.prepare_user_action_show()          # 用户动作路径：恢复「显示即聚焦」
        if not self.chat.isVisible():
            self.chat.show()
        self.chat.raise_()
        self._focus_chat(reason)

    # -- 新聊天（task-22）--------------------------------------------------
    def on_check_update(self) -> None:
        """聊天窗「检查更新」按钮 → 显式查询 GitHub（不后台轮询）。"""
        if self._update_busy:
            self.chat.append_system("正在检查或下载更新，请稍候…")
            return
        if self.integration is None:
            QMessageBox.warning(self.chat, "检查更新", "后端尚未就绪，请稍后再试。")
            return
        self._update_busy = True
        self.chat.append_system("正在检查 GitHub 最新版本…")
        self._submit_coro(self.integration.check_update(), "check_update")

    def on_new_chat(self) -> None:
        """聊天窗「新聊天」按钮 → 后端 ``Integration.start_new_conversation()``（asyncio 线程）。

        成功后后端回调 ``_notify_new_chat`` → inbox ``new_chat`` → 本类 ``_dispatch`` 清屏 +
        系统提示。**只投递不阻塞 Qt 线程**；后端失败只记日志（不擅自清屏）。
        """
        log.info("[ui] 聊天窗「新聊天」→ 请求后端开新会话（旧会话保留；长期记忆不受影响）")
        if (self.integration is None or self.loop_thread is None
                or not getattr(self.loop_thread, "running", False)):
            log.warning("[ui] asyncio 线程未运行 → 忽略「新聊天」（启动完成后再试）")
            self.chat.append_system("还在启动中，稍等一下再点「新聊天」…")
            return
        self._submit_coro(self.integration.start_new_conversation(), "new_conversation")

    # -- 托盘菜单 --------------------------------------------------------
    def on_pet_toggle(self, visible: bool) -> None:
        log.info("[ui] 托盘「显示宠物」→ %s", "显示" if visible else "隐藏")
        if self._ui_ready():
            self._submit_coro(self.integration.set_pet_visible(bool(visible)), "set_pet_visible")
        else:
            self.tray.set_pet_visible(True)

    def on_mute_toggle(self, muted: bool) -> None:
        log.info("[ui] 托盘「静音」→ %s", "开" if muted else "关")
        if self._ui_ready():
            self._submit_coro(self.integration.apply_mute(bool(muted)), "apply_mute")
        else:
            # 启动前切换：直接改内存配置，TTS 创建时会按新值生效
            ev = apply_mute_runtime(self.cfg, None, bool(muted))
            log.info("[ui] 静音开关（启动前）：voice.mute %s → %s；%s",
                     ev["before"], ev["after"], ev["detail"])
            self.chat.append_system("静音：" + ("开" if muted else "关"))

    def on_quit(self) -> None:
        if self._finished:
            return
        log.info("[ui] 托盘「退出」→ 请求 asyncio 优雅停止（pet.shutdown → 等子进程）")
        if self.loop_thread is not None and self.loop_thread.running:
            with contextlib.suppress(Exception):
                self.loop_thread.call_threadsafe(self.integration._request_stop, "UI 托盘退出")
        self._quit_deadline = time.monotonic() + QUIT_TIMEOUT_S
        if self._quit_poll is None:
            self._quit_poll = QTimer()
            self._quit_poll.setInterval(100)
            self._quit_poll.timeout.connect(self._poll_quit)
            self._quit_poll.start()

    def _poll_quit(self) -> None:
        if self.run_future is not None and self.run_future.done():
            self._finish("托盘退出完成")
            return
        if time.monotonic() > self._quit_deadline:
            log.error("[ui] 退出等待超时（%.0fs）→ 强制结束 asyncio 线程", QUIT_TIMEOUT_S)
            if self._quit_poll is not None:
                self._quit_poll.stop()
            self._finish("退出超时（强制）")

    # ------------------------------------------------------------------ #
    # 收尾
    # ------------------------------------------------------------------ #
    def _finish(self, reason: str) -> None:
        if self._finished:
            return
        self._finished = True
        log.info("[ui] 收尾：%s", reason)
        for timer in (self._pump_timer, self._sc_timer, self._quit_poll):
            if timer is not None:
                with contextlib.suppress(Exception):
                    timer.stop()
        if self.run_future is not None:
            try:
                self.exit_code = int(self.run_future.result(timeout=0) or 0)
            except Exception:                                      # noqa: BLE001
                log.exception("[ui] asyncio 主流程异常退出")
                self.exit_code = 1
        self.tray.hide()
        with contextlib.suppress(Exception):
            self.chat.hide()
        if self._memory_dialog is not None:
            with contextlib.suppress(Exception):
                self._memory_dialog.close_aux_windows()
            with contextlib.suppress(Exception):
                self._memory_dialog.hide()
        self.app.quit()

    def _on_async_error(self, exc: BaseException) -> None:
        log.error("[ui] asyncio 线程未捕获异常：%r", exc)
        self.inbox.put({"k": "system", "text": f"后台异常：{type(exc).__name__}: {exc}"})

    # ------------------------------------------------------------------ #
    # 自证：--ui-selfcheck（自动走一遍托盘动作 + 聊天窗回车 + 最小化 + 托盘退出）
    # ------------------------------------------------------------------ #
    def _start_selfcheck(self) -> None:
        log.info("[ui-selfcheck] 开始：等就绪 → 托盘打开聊天窗(验焦点) → 静音开/关 → 宠物隐/显 → "
                 "聊天窗提交 → 关窗 → 托盘退出")
        # D-006b：启动时聊天窗**可见但不抢焦点**（用户动作前 activeWindow 不应是 chat）
        log.info("[ui-selfcheck] ⓪ 启动时（用户动作前，聊天窗应可见但不抢焦点）："
                 "chat.visible=%s input.hasFocus=%s",
                 self.chat.isVisible(), self.chat.input_has_focus)
        self._sc_timer = QTimer()
        self._sc_timer.setInterval(150)
        self._sc_timer.timeout.connect(self._selfcheck_tick)
        self._sc_state = "wait_ready"
        self._sc_deadline = time.monotonic() + 120.0
        self._sc_timer.start()

    def _selfcheck_tick(self) -> None:
        now = time.monotonic()
        state = self._sc_state
        if now > self._sc_deadline:
            log.warning("[ui-selfcheck] 总超时（120s）→ 直接走退出")
            self._sc_state = "quit"
            self._sc_next_at = 0.0
            return
        if state == "wait_ready":
            if self._ui_ready():
                log.info("[ui-selfcheck] ① asyncio 侧就绪（brain + TTS 状态已定）")
                self._sc_go("open_chat", delay=0.4)
            return
        if now < self._sc_next_at:
            return
        if state == "open_chat":
            self._log_active_window("② 用户动作前")
            log.info("[ui-selfcheck] ② 模拟用户点托盘「打开聊天窗」（QAction.trigger = 同一路径）")
            self.tray.chat_action.trigger()
            self._sc_go("wait_focus", delay=0.5)
        elif state == "wait_focus":
            self._log_active_window("② 打开聊天窗后")
            ok = self.chat.input_has_focus
            log.info("[ui-selfcheck] ② 焦点验收：chat.visible=%s input.hasFocus=%s → %s",
                     self.chat.isVisible(), ok, "PASS" if ok else "FAIL（前台锁未解开？）")
            self._sc_go("mute_on", delay=0.4)
        elif state == "mute_on":
            log.info("[ui-selfcheck] ③ 托盘「静音」勾选（QAction.trigger，与鼠标点击同一路径）")
            self.tray.mute_action.trigger()
            self._sc_go("mute_off", delay=0.8)
        elif state == "mute_off":
            log.info("[ui-selfcheck] ④ 托盘「静音」取消")
            self.tray.mute_action.trigger()
            self._sc_go("pet_hide", delay=0.8)
        elif state == "pet_hide":
            log.info("[ui-selfcheck] ⑤ 托盘「显示宠物」取消勾选 → pet.view opacity=0")
            self.tray.pet_action.trigger()
            self._sc_go("pet_show", delay=0.8)
        elif state == "pet_show":
            log.info("[ui-selfcheck] ⑥ 托盘「显示宠物」重新勾选 → pet.view opacity=1")
            self.tray.pet_action.trigger()
            self._sc_go("say", delay=0.8)
        elif state == "say":
            ok = self.chat.submit_text("今天好累")
            self._sc_turn_before = self._turn_done_count
            log.info("[ui-selfcheck] ⑦ 聊天窗提交文本（Enter 等价路径，submit_text=%s）", ok)
            self._sc_go("wait_turn", delay=0.0)
        elif state == "wait_turn":
            if self._turn_done_count > self._sc_turn_before:
                log.info("[ui-selfcheck] ⑧ 本轮结束（聊天窗流式文字 + 动作事件已到达）")
                self._sc_go("close_chat", delay=0.5)
        elif state == "close_chat":
            self.chat.close()
            log.info("[ui-selfcheck] ⑨ 关闭聊天窗（应只隐藏到托盘、不退出）：visible=%s",
                     self.chat.isVisible())
            self._sc_go("quit", delay=0.8)
        elif state == "quit":
            log.info("[ui-selfcheck] ⑩ 托盘「退出」→ 优雅收尾")
            if self._sc_timer is not None:
                self._sc_timer.stop()
            self.on_quit()

    def _sc_go(self, state: str, *, delay: float) -> None:
        self._sc_state = state
        self._sc_next_at = time.monotonic() + max(0.0, float(delay))


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def run_ui(cfg: ConfigManager, args: Any) -> int:
    """启动 Qt 界面（在 **主线程** 调；内部自己跑 QApplication.exec）。"""
    ui = UiBridge(cfg, args)
    return ui.run()
