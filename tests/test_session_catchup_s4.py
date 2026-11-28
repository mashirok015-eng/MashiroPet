"""task-24 会话结束补抽（自研；旧首脑第十七轮核证原版无此触发）测试。

临时 DB + FakeLLM；不碰真实 DB、不联网、不弹窗。

覆盖：
1. 配置默认：``memory.session_end_idle_s=600`` / ``session_catchup_max_chars=4000`` /
   ``session_catchup_max_turns=20``（旧首脑建议口径）；
2. ``build_catchup_transcript``：合并成一条 transcript，≤ 字数 / ≤ 轮数上限，超限取最近；
3. **无未抽新消息 → 0 token**（FakeLLM 不被调用、不消耗额度）；
4. 信号①关窗：一次 aux、记忆入库、**水位前移**；同会话重复信号不再抽（每会话最多 1 次）；
5. 信号②新聊天：切换前补抽旧会话；新会话额度重置（可再补 1 次）；
6. 信号③空闲：``session_end_idle_s`` 到点自动补抽一次；重复等待不再抽；
7. 关窗**不阻塞**（慢 aux 下 ``catchup_session`` 返回 < 100ms）；
8. 只抽「上次成功抽取水位之后」的新消息（旧消息不再进 transcript）；
9. ``host/ui/app.py`` 关窗钩子已接线（源码断言）；
10. 记忆关闭时直接 disabled（0 token）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_session_catchup_s4.py
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import DEFAULTS, ConfigManager                        # noqa: E402

from host.brain.facade import Brain                                      # noqa: E402
from host.integrate import Integration                                   # noqa: E402
from host.memory.db import MemoryDB                                      # noqa: E402
from host.memory.extractor import (                                      # noqa: E402
    DEFAULT_CATCHUP_MAX_CHARS,
    DEFAULT_CATCHUP_MAX_TURNS,
    MemoryExtractor,
    build_catchup_transcript,
)

_SCRATCH = APP_ROOT / ".s4m-t24-tests"
#: 打开的临时 DB（Windows 上连接未关时 rmtree 会失败 → main() 收尾统一关闭后再删）。
_OPEN_DBS: List[MemoryDB] = []


def scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _close_open_dbs() -> None:
    while _OPEN_DBS:
        db = _OPEN_DBS.pop()
        try:
            db.close()
        except Exception:                                  # noqa: BLE001
            pass


class FakeLLM:
    """同步假 aux 模型：记录 prompt、返回固定 JSON；``delay_s`` 用于「不阻塞」测试。"""

    def __init__(self, *, delay_s: float = 0.0) -> None:
        self.delay_s = float(delay_s)
        self.calls: List[List[Dict[str, str]]] = []

    def complete(self, messages: Any, thinking: bool = False, max_tokens: int = 700) -> Any:
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        self.calls.append(list(messages or []))
        content = "补抽记忆%d：用户喜欢MyGO与春日影" % len(self.calls)
        text = json.dumps({
            "memories": [{"scope": "user", "kind": "profile", "content": content,
                          "importance": 70}],
            "outdated": [],
            "relationship": {"affection_delta": 0, "trust_delta": 0, "familiarity_delta": 0,
                             "mood": "", "mood_intensity": 0, "reason": "补抽"},
        }, ensure_ascii=False)
        prompt = "".join(str(item.get("content") or "") for item in (messages or ()))
        return SimpleNamespace(text=text,
                               usage={"prompt_tokens": max(1, len(prompt) // 4),
                                      "completion_tokens": 30})


def make_instance(tmp: Path, *, delay_s: float = 0.0, **memory_overrides: Any) -> tuple:
    """临时配置 + 临时 DB + FakeLLM + Brain + Integration（不启动总线/UI/TTS）。"""
    cfg = ConfigManager(tmp / "config.json", autosave=False)
    for key, value in memory_overrides.items():
        cfg.set("memory." + key, value, save=False)
    db = MemoryDB(tmp / "m.db")
    _OPEN_DBS.append(db)
    client = FakeLLM(delay_s=delay_s)
    extractor = MemoryExtractor(client, db, cfg)
    brain = Brain(cfg, db=db, llm=None, extractor=extractor, character="mashiro")
    brain.runner._display_override = "仓田真白"        # 避免读真实人设文件（测试纯本地）
    inst = Integration(cfg, character="mashiro", once="hook", no_tts=True,
                       db_path=str(tmp / "m.db"), port=0, token="task24-token")
    inst.brain = brain
    return inst, brain, client


def add_round(db: MemoryDB, conv_id: int, user_text: str, assistant_text: str = "嗯。") -> int:
    """插一轮 user+assistant（返回 assistant 消息 id = 本轮最后一条）。"""
    db.insert_message(conv_id, "user", user_text, source="text")
    return db.insert_message(conv_id, "assistant", assistant_text, source="brain")


def _prompt_text(messages: Any) -> str:
    return "\n".join(str(item.get("content") or "") for item in (messages or ()))


# --------------------------------------------------------------------------- #
# 1. 配置默认 + transcript 合并上限（纯本地）
# --------------------------------------------------------------------------- #
def test_config_defaults_and_transcript_limits() -> None:
    memory = DEFAULTS["memory"]
    assert memory["session_end_idle_s"] == 600                   # 旧首脑：10 分钟
    assert memory["session_catchup_max_chars"] == 4000
    assert memory["session_catchup_max_turns"] == 20
    assert DEFAULT_CATCHUP_MAX_CHARS == 4000 and DEFAULT_CATCHUP_MAX_TURNS == 20

    rows = []
    for index in range(30):                                     # 30 轮
        rows.append({"role": "user", "content": "用户第%d轮" % index})
        rows.append({"role": "assistant", "content": "她第%d轮" % index})
    text = build_catchup_transcript(rows, max_chars=4000, max_turns=20)
    lines = text.split("\n")
    assert len(lines) == 40                                     # 20 轮 × 2 条
    assert "用户第10轮" in text and "用户第9轮" not in text      # 只取最近 20 轮
    assert "用户第29轮" in text
    short = build_catchup_transcript(rows, max_chars=120, max_turns=20)
    assert 0 < len(short) <= 120
    assert "用户第29轮" in short                                # 超字数时保留最近
    assert build_catchup_transcript([]) == ""
    assert build_catchup_transcript([{"role": "user", "content": "   "}]) == ""


# --------------------------------------------------------------------------- #
# 2. 无未抽新消息 → 0 token
# --------------------------------------------------------------------------- #
def test_no_new_messages_zero_token() -> None:
    tmp = scratch("no-new")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp)
            conv = brain.db.create_conversation("mashiro", title="会话")
            last_id = add_round(brain.db, conv, "今天社团活动练了贝斯")
            brain.extractor.mark_extracted("mashiro", last_id)    # 水位 = 最新
            result = await inst.catchup_session("chat_window_close")
            assert result["status"] == "no_new_messages", result
            assert client.calls == []                             # 0 token
            assert inst._catchup_done is False                    # 未消耗额度

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 3. 信号①：关窗 → 一次 aux + 水位前移 + 同会话不重抽
# --------------------------------------------------------------------------- #
def test_window_close_signal_dispatches_once() -> None:
    tmp = scratch("close")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp)
            conv = brain.db.create_conversation("mashiro", title="会话")
            last_id = add_round(brain.db, conv, "今天社团活动练了贝斯，手都酸了")
            result = await inst.catchup_session("chat_window_close")
            assert result["status"] == "dispatched", result
            assert result["messages"] == 2 and result["chars"] > 0
            await inst._drain_aux(timeout=3.0)
            assert len(client.calls) == 1                          # 一次 aux
            assert inst._catchup_stats["calls"] == 1
            # transcript 里有这一轮内容
            assert "贝斯" in _prompt_text(client.calls[0])
            # 水位前移到本轮最后一条消息
            assert brain.extractor.last_extracted_message_id("mashiro") == last_id
            # 记忆入库（scope=user → __global__）
            assert brain.db.list_memories("__global__", limit=10)
            # 同会话重复信号（关窗/空闲/新聊天都算）→ 不再抽
            again = await inst.catchup_session("idle_timeout")
            assert again["status"] == "already_done", again
            assert len(client.calls) == 1
            assert inst._catchup_stats["skipped"] >= 1

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 4. 信号②：新聊天 → 切换前补抽旧会话；新会话额度重置
# --------------------------------------------------------------------------- #
def test_new_chat_signal_catches_old_session_and_resets_quota() -> None:
    tmp = scratch("new-chat")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp)
            old_conv = brain.db.create_conversation("mashiro", title="旧会话")
            add_round(brain.db, old_conv, "旧会话里说的秘密偏好是喜欢猫")
            await inst.start_new_conversation()
            await inst._drain_aux(timeout=3.0)
            new_conv = brain.db.latest_conversation_id("mashiro")
            assert new_conv != old_conv
            assert len(client.calls) == 1                          # 旧会话补抽 1 次
            assert "秘密偏好" in _prompt_text(client.calls[0])
            # 新会话额度重置 → 新会话有未抽消息时可再补 1 次
            assert inst._catchup_done is False and inst._catchup_conv_id == new_conv
            add_round(brain.db, new_conv, "新会话里说周末想去猫咪咖啡店")
            result = await inst.catchup_session("chat_window_close")
            assert result["status"] == "dispatched", result
            await inst._drain_aux(timeout=3.0)
            assert len(client.calls) == 2
            assert "猫咪咖啡店" in _prompt_text(client.calls[1])

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 5. 信号③：空闲 N 秒 → 自动补抽一次
# --------------------------------------------------------------------------- #
def test_idle_timer_signal_dispatches_once() -> None:
    tmp = scratch("idle")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp, session_end_idle_s=1)
            assert inst._catchup_config()["idle_s"] == 1
            conv = brain.db.create_conversation("mashiro", title="会话")
            add_round(brain.db, conv, "聊了一会儿就挂机了")
            inst._arm_idle_catchup()
            await asyncio.sleep(1.3)                               # 等空闲信号触发
            await inst._drain_aux(timeout=3.0)
            assert len(client.calls) == 1, client.calls
            assert inst._catchup_last_reason == "idle_timeout"
            # 同一会话不再触发（每会话最多 1 次）
            inst._arm_idle_catchup()
            await asyncio.sleep(1.3)
            assert len(client.calls) == 1
            # idle_s<=0 → 不 arm（关闭空闲信号）
            inst2, _brain2, _client2 = make_instance(scratch("idle-off"), session_end_idle_s=0)
            inst2._arm_idle_catchup()
            assert inst2._idle_catchup_task is None

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 6. 关窗不阻塞（慢 aux 下 catchup_session 立即返回）
# --------------------------------------------------------------------------- #
def test_close_does_not_block_slow_aux() -> None:
    tmp = scratch("nonblock")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp, delay_s=0.4)
            conv = brain.db.create_conversation("mashiro", title="会话")
            add_round(brain.db, conv, "说了一句话就关窗")
            started = time.monotonic()
            result = await inst.catchup_session("chat_window_close")
            elapsed = time.monotonic() - started
            assert result["status"] == "dispatched", result
            assert elapsed < 0.1, "catchup_session 阻塞了 %.0f ms" % (elapsed * 1000)
            await inst._drain_aux(timeout=3.0)                     # 后台确实跑了
            assert len(client.calls) == 1

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 7. 只抽「上次成功抽取之后」的新消息
# --------------------------------------------------------------------------- #
def test_only_message_after_watermark() -> None:
    tmp = scratch("watermark")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp)
            conv = brain.db.create_conversation("mashiro", title="会话")
            add_round(brain.db, conv, "旧消息：我养了一只叫小黑的猫")
            first = await inst.catchup_session("chat_window_close")
            assert first["status"] == "dispatched"
            await inst._drain_aux(timeout=3.0)
            watermark = brain.extractor.last_extracted_message_id("mashiro")
            assert watermark == first["last_message_id"]

            add_round(brain.db, conv, "新消息：我决定搬去东京工作")
            inst._reset_session_catchup(0)                          # 模拟新会话额度
            second = await inst.catchup_session("idle_timeout")
            assert second["status"] == "dispatched", second
            assert second["messages"] == 2                          # 只有新消息
            await inst._drain_aux(timeout=3.0)
            prompt = _prompt_text(client.calls[1])
            assert "新消息" in prompt and "东京" in prompt
            assert "旧消息" not in prompt and "小黑" not in prompt
            assert brain.extractor.last_extracted_message_id("mashiro") == second["last_message_id"]

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 8. 上限截断：一次 aux 的 transcript ≤ 配置字数/轮数
# --------------------------------------------------------------------------- #
def test_catchup_transcript_capped_in_real_dispatch() -> None:
    tmp = scratch("cap")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp, session_catchup_max_chars=300,
                                                session_catchup_max_turns=5)
            conv = brain.db.create_conversation("mashiro", title="会话")
            for index in range(12):
                add_round(brain.db, conv, "第%d轮：今天聊了很多关于乐队的话题内容" % index)
            result = await inst.catchup_session("chat_window_close")
            assert result["status"] == "dispatched", result
            assert result["chars"] <= 300, result
            await inst._drain_aux(timeout=3.0)
            assert len(client.calls) == 1
            prompt = _prompt_text(client.calls[0])
            assert "第11轮" in prompt and "第0轮" not in prompt      # 只带最近 5 轮
            transcript = prompt.split("【会话结束补抽】", 1)[1].split("只提炼", 1)[0]
            assert len(transcript.strip()) <= 300

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 9. UI 关窗钩子接线（源码断言，避免导入 Qt）
# --------------------------------------------------------------------------- #
def test_ui_close_hook_wired() -> None:
    source = (APP_ROOT / "host" / "ui" / "app.py").read_text(encoding="utf-8")
    start = source.find("def on_chat_hidden")
    assert start >= 0
    block = source[start:start + 1200]
    assert "catchup_session" in block and "chat_window_close" in block, block
    assert "session_catchup" in block, block


# --------------------------------------------------------------------------- #
# 10. 记忆关闭 → disabled（0 token）
# --------------------------------------------------------------------------- #
def test_memory_disabled_skips_catchup() -> None:
    tmp = scratch("disabled")
    try:
        async def scenario() -> None:
            inst, brain, client = make_instance(tmp)
            inst.cfg.set("memory.enabled", False, save=False)
            brain.db.create_conversation("mashiro", title="会话")
            add_round(brain.db, brain.db.latest_conversation_id("mashiro"), "不该被抽")
            result = await inst.catchup_session("chat_window_close")
            assert result["status"] == "disabled", result
            assert client.calls == []
            assert inst._catchup_done is False

        asyncio.run(scenario())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("  PASS  %s" % name)
            except AssertionError as exc:
                failed += 1
                print("  FAIL  %s: %s" % (name, exc))
            except Exception as exc:                   # noqa: BLE001
                failed += 1
                print("  FAIL  %s: %s: %s" % (name, type(exc).__name__, exc))
    _close_open_dbs()                                  # Windows：先关连接再删临时目录
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    print("session catchup tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
