"""S4m 记忆抽取节流测试（临时库，不碰真实 DB）：task-8 水位持久化 + task-14 阈值 20→5。

覆盖（task-8 验收）：
1. **跨会话累计**：``extract_after_turns=20``（**显式配置覆盖**），会话 A 攒 19 轮不触发、第 20 轮触发；
   换一个 ``MemoryExtractor`` + 重开同一个库文件（模拟进程重启）后水位继续累计；
2. **未到水位不触发**，且短句/招呼仍累计（不饿死）、闸门期间**不调用模型**（0 token）；
3. **多角色不串**：mashiro 的注入块不含 yukina 的记忆；
4. **``__global__`` 仍可见**：两个角色都能看到跨角色档案；
5. **水位只写 meta kv**：本任务不迁移表；v2 记忆库的 pinned 小迁移把 ``schema_version`` 升到 2（用户 2026-11-24 记忆库 v2，属预期变化）；
6. **接线**：``TurnRunner._schedule_extraction`` 已改走 ``note_turn``（不再是进程内 turn_index 取模）。

覆盖（task-14 验收，S1 第十六轮：原版无 20 轮节流）：
7. **默认阈值 = 5**（``DEFAULTS`` 与 ``MemoryExtractor.DEFAULT_EVERY`` 一致；旧值 20 只作配置覆盖保留）；
8. **量化结论落测**：10 轮模拟下默认 5 → aux 调用 **2 次**、**首条记忆第 5 轮**；旧默认 20 → **0 次、无记忆**；
9. **配置覆盖生效**：``extract_after_turns=3`` / ``=20`` / ``=1`` 都按配置走；cfg 缺键时回退 ``DEFAULT_EVERY``。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_memory_throttle_s4.py
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import DEFAULTS, ConfigManager                       # noqa: E402

from host.brain.llm_client import LLMClient, LLMConfig                 # noqa: E402
from host.brain.turn import TurnRunner                                 # noqa: E402
from host.memory import relationship                                   # noqa: E402
from host.memory.db import MemoryDB                                    # noqa: E402
from host.memory.extractor import DEFAULT_EVERY, MemoryExtractor       # noqa: E402

#: 测试临时目录根（仓库内，gitignore 的 ``.*`` 目录不会入库；测试结束自清理）。
_SCRATCH = APP_ROOT / ".s4m-t8-tests"
#: 显式配置覆盖用的阈值（**旧默认 20**；task-14 后默认已改 5，这里专门验证「配置覆盖仍生效」）。
EVERY = 20
#: 足够长、不是招呼、含「可记信号」的一句（4 字以上）——闸门必过。
_LONG_TEXT = "今天社团活动结束以后我去练了很久的贝斯，手都酸了"
_GREETING = "hello"          # 命中 _GREETING_RE（且长度 >= MIN_CHARS）
_SHORT = "嗯"                # 长度 < MIN_CHARS
#: 10 轮模拟用的用户文本（真实对话轮数；task-14 量化口径）。
_TEN_TURNS = [_LONG_TEXT] * 10


def scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cfg_at(tmp: Path, every: int = EVERY) -> ConfigManager:
    """临时配置（autosave=False：绝不写盘，也不碰真实 config.json）。"""
    cfg = ConfigManager(tmp / "config.json", autosave=False)
    cfg.set("memory.extract_after_turns", every, save=False)
    cfg.set("memory.enabled", True, save=False)
    return cfg


class _NoCallClient:
    """「调我就失败」的假模型：证明水位/闸门判断完全不联网、不花 token。"""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *_args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        raise AssertionError("记忆抽取闸门判断（0 token）不应该调用模型")


class _MemoryClient:
    """模拟 aux 模型：每次返回 2 条可写入的记忆 + 关系增量（task-14 量化用，不联网）。"""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *_args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        text = json.dumps({
            "memories": [
                {"scope": "user", "kind": "preference",
                 "content": "用户喜欢MyGO与春日影（第%d次）" % self.calls, "importance": 70},
                {"scope": "relationship", "kind": "note",
                 "content": "约定周末去猫咪咖啡店（第%d次）" % self.calls, "importance": 60},
            ],
            "outdated": [],
            "relationship": {"affection_delta": 1, "trust_delta": 0, "familiarity_delta": 1,
                             "mood": "happy", "mood_intensity": 50, "reason": "测试"},
        }, ensure_ascii=False)
        return SimpleNamespace(text=text, usage={"prompt_tokens": 300, "completion_tokens": 60})


# --------------------------------------------------------------------------- #
# 1. 跨会话累计（核心修复）
# --------------------------------------------------------------------------- #
def test_watermark_accumulates_across_sessions() -> None:
    tmp = scratch("cross-session")
    try:
        db = MemoryDB(tmp / "m.db")
        client = _NoCallClient()
        ext = MemoryExtractor(client, db, cfg_at(tmp))

        for index in range(EVERY - 1):
            should, why = ext.note_turn("mashiro", _LONG_TEXT)
            assert should is False and why == "not_due", (index, should, why)
        assert ext.pending("mashiro") == EVERY - 1

        # 第 N 轮：触发一次，水位归零（扣掉 N）
        assert ext.note_turn("mashiro", _LONG_TEXT) == (True, "due")
        assert ext.pending("mashiro") == 0
        assert client.calls == 0                       # 全程 0 token

        # 再攒 7 轮 → 模拟进程重启：新 extractor + 重开同一个库文件
        for _ in range(7):
            assert ext.note_turn("mashiro", _LONG_TEXT)[0] is False
        db.close()

        db2 = MemoryDB(tmp / "m.db")
        ext2 = MemoryExtractor(_NoCallClient(), db2, cfg_at(tmp))
        assert ext2.pending("mashiro") == 7            # 水位跨会话保留
        results: List[bool] = [ext2.note_turn("mashiro", _LONG_TEXT)[0]
                               for _ in range(EVERY - 7)]
        assert results[:-1] == [False] * (EVERY - 7 - 1)
        assert results[-1] is True                     # 第 20 轮（跨会话累计）触发
        assert ext2.pending("mashiro") == 0
        db2.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 2. 0 token 闸门与水位保留
# --------------------------------------------------------------------------- #
def test_gate_keeps_watermark_and_stays_zero_token() -> None:
    tmp = scratch("gate")
    try:
        db = MemoryDB(tmp / "m.db")
        client = _NoCallClient()
        ext = MemoryExtractor(client, db, cfg_at(tmp))

        # 招呼/短句：仍累计轮数（不饿死），但返回 False 且不调模型。
        # 注意：未到水位时原因先报 not_due；攒够 N 轮后同一条招呼才报 greeting（水位保留）。
        for index in range(EVERY):
            should, why = ext.note_turn("mashiro", _GREETING)
            assert should is False, (index, should, why)
            assert why in ("not_due", "greeting"), (index, why)
        assert ext.pending("mashiro") == EVERY
        assert ext.note_turn("mashiro", _SHORT) == (False, "too_short")
        assert ext.pending("mashiro") == EVERY + 1      # 已到期但闸门不过 → 水位保留

        # 真正有内容的一轮：触发，水位前移到余数（22 - 20 = 2）
        assert ext.note_turn("mashiro", _LONG_TEXT) == (True, "due")
        assert ext.pending("mashiro") == 2
        assert client.calls == 0

        # 每轮都提炼的旧配置（N=1）：不写 meta，行为与旧实现一致
        ext_one = MemoryExtractor(client, db, cfg_at(tmp, every=1))
        before = db.meta_get(ext_one.pending_key("mashiro"), "")
        assert ext_one.note_turn("mashiro", _LONG_TEXT) == (True, "due")
        assert ext_one.note_turn("mashiro", _SHORT) == (False, "too_short")
        assert db.meta_get(ext_one.pending_key("mashiro"), "") == before   # N=1 不写 meta
        assert client.calls == 0
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_watermark_in_meta_kv_without_schema_change() -> None:
    tmp = scratch("meta")
    try:
        db = MemoryDB(tmp / "m.db")
        ext = MemoryExtractor(None, db, cfg_at(tmp))
        for _ in range(3):
            ext.note_turn("mashiro", _LONG_TEXT)
        assert ext.pending("mashiro") == 3
        assert db.meta_get(ext.pending_key("mashiro")) == "3"
        assert db.meta_get("schema_version") == "2"     # v2 pinned 小迁移（记忆库 v2，预期）
        # 不同角色/用户分开计数，互不影响
        assert ext.pending("yukina") == 0
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_memory_disabled_does_not_touch_watermark() -> None:
    tmp = scratch("disabled")
    try:
        db = MemoryDB(tmp / "m.db")
        cfg = cfg_at(tmp)
        cfg.set("memory.enabled", False, save=False)
        ext = MemoryExtractor(None, db, cfg)
        assert ext.note_turn("mashiro", _LONG_TEXT) == (False, "memory_disabled")
        assert db.meta_get(ext.pending_key("mashiro"), "") == ""
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 3/4. 跨角色过滤：只取「当前角色 + __global__」
# --------------------------------------------------------------------------- #
def test_cross_character_memories_do_not_leak() -> None:
    tmp = scratch("scope")
    try:
        db = MemoryDB(tmp / "m.db")
        assert db.add_memory("mashiro", "__default__", "preference", "最喜欢MyGO的春日影", 90)
        assert db.add_memory("yukina", "__default__", "preference", "最喜欢Roselia的歌曲", 95)
        assert db.add_memory("__global__", "__default__", "profile", "用户叫浅仓月", 100)

        block_m, refs_m = relationship.build_memory_block(
            db, character="mashiro", user_key="__default__", query="乐队", user_name="浅仓月")
        assert "MyGO" in block_m                     # 本角色记忆可见
        assert "浅仓月" in block_m                    # __global__ 可见
        assert "Roselia" not in block_m               # 其它角色记忆不得混入

        rows = db.search_memories("__default__", limit=100)
        owner = {int(r["id"]): str(r["character"]) for r in rows}
        assert refs_m and all(owner.get(int(ref["id"])) in ("mashiro", "__global__")
                              for ref in refs_m)

        # 反向：从 yukina 视角看，也不能串到 mashiro 的记忆
        block_y, _refs_y = relationship.build_memory_block(
            db, character="yukina", user_key="__default__", query="乐队", user_name="浅仓月")
        assert "Roselia" in block_y
        assert "浅仓月" in block_y
        assert "MyGO" not in block_y
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_global_still_visible_for_each_character() -> None:
    tmp = scratch("global")
    try:
        db = MemoryDB(tmp / "m.db")
        assert db.add_memory("__global__", "__default__", "profile", "用户叫浅仓月", 100)
        for character in ("mashiro", "yukina"):
            block, refs = relationship.build_memory_block(
                db, character=character, user_key="__default__", query="",
                user_name="浅仓月")
            assert "用户叫浅仓月" in block, character
            assert len(refs) == 1, character
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 5. 接线：TurnRunner 调度走持久化水位
# --------------------------------------------------------------------------- #
def test_turn_scheduler_uses_persistent_watermark() -> None:
    tmp = scratch("wire")
    try:
        db = MemoryDB(tmp / "turn.db")
        cfg = cfg_at(tmp)
        extractor = MemoryExtractor(None, db, cfg)     # client=None → 触发后只走规则兜底，不联网
        runner = TurnRunner(cfg=cfg, db=db, llm=LLMClient(LLMConfig()), character="mashiro",
                            display_name="仓田真白", extractor=extractor)

        async def scenario() -> None:
            for _ in range(EVERY - 1):
                runner._schedule_extraction("mashiro", _LONG_TEXT, "嗯嗯。", None)
            assert not runner._tasks                    # 未到水位：不排队、不花 token
            assert extractor.pending("mashiro") == EVERY - 1
            runner._schedule_extraction("mashiro", _LONG_TEXT, "嗯嗯。", None)
            await runner.drain()                        # 第 N 轮触发一次后台提炼（规则兜底）
            assert extractor.pending("mashiro") == 0

        asyncio.run(scenario())
        # 触发的那次提炼确实跑过（无模型 → relationship fallback 写 mood_events，0 token）
        assert db.recent_mood_events("mashiro"), "触发后台提炼应写入规则兜底的关系事件"
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 6. task-14：默认阈值 20→5（S1 第十六轮：原版无 20 轮节流；量化后落地）
# --------------------------------------------------------------------------- #
def test_default_threshold_is_five() -> None:
    """``DEFAULTS`` 与 ``MemoryExtractor.DEFAULT_EVERY`` 都是 5（task-14 落地；旧值 20 只作配置覆盖）。"""
    assert DEFAULT_EVERY == 5
    assert int(DEFAULTS["memory"]["extract_after_turns"]) == 5

    tmp = scratch("default-5")
    try:
        db = MemoryDB(tmp / "m.db")
        cfg = ConfigManager(tmp / "config.json", autosave=False)   # 干净默认配置，不做覆盖
        client = _NoCallClient()
        ext = MemoryExtractor(client, db, cfg)
        assert ext.every() == 5
        for index in range(4):
            assert ext.note_turn("mashiro", _LONG_TEXT) == (False, "not_due"), index
        assert ext.pending("mashiro") == 4
        assert ext.note_turn("mashiro", _LONG_TEXT) == (True, "due")   # 第 5 轮触发
        assert ext.pending("mashiro") == 0
        assert client.calls == 0                                       # 闸门判断 0 token

        # cfg 缺键时回退 DEFAULT_EVERY（不是旧的 1/20）
        class _EmptyCfg:
            def get(self, _key: str, default: Any = None) -> Any:
                return default

        assert MemoryExtractor(None, db, _EmptyCfg()).every() == DEFAULT_EVERY
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_config_override_still_wins() -> None:
    """配置覆盖仍生效：3 / 20 / 1 都按配置走（阈值不再写死 5）。"""
    for every, first_due_at in ((3, 3), (20, 20), (1, 1)):
        tmp = scratch("override-%d" % every)
        try:
            db = MemoryDB(tmp / "m.db")
            cfg = cfg_at(tmp, every=every)
            client = _NoCallClient()
            ext = MemoryExtractor(client, db, cfg)
            assert ext.every() == every
            results = [ext.note_turn("mashiro", _LONG_TEXT)[0] for _ in range(first_due_at)]
            assert results[:-1] == [False] * (first_due_at - 1), (every, results)
            assert results[-1] is True, (every, results)
            assert ext.pending("mashiro") == 0
            assert client.calls == 0
            db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def test_ten_turn_quant_default_five_vs_old_twenty() -> None:
    """task-14 量化结论落测（10 轮模拟）：默认 5 → 2 次 aux、首条记忆第 5 轮；
    旧默认 20（显式配置覆盖）→ 0 次 aux、10 轮内无记忆（这正是「记忆库长期空」的根因）。"""
    def simulate(tag: str, every: int) -> tuple:
        tmp = scratch(tag)
        db = None
        try:
            db = MemoryDB(tmp / "m.db")
            cfg = ConfigManager(tmp / "config.json", autosave=False)
            cfg.set("memory.extract_after_turns", every, save=False)
            client = _MemoryClient()
            ext = MemoryExtractor(client, db, cfg)
            first_memory_turn = 0
            for turn, user_text in enumerate(_TEN_TURNS, 1):
                if ext.note_turn("mashiro", user_text)[0]:
                    ext.run("mashiro", user_text, "嗯嗯。", source_message_id=None)
                memories = db.list_memories("mashiro", limit=10) + db.list_memories("__global__", limit=10)
                if memories and not first_memory_turn:
                    first_memory_turn = turn
            return client.calls, first_memory_turn, len(
                db.list_memories("mashiro", limit=10) + db.list_memories("__global__", limit=10))
        finally:
            if db is not None:
                db.close()
            shutil.rmtree(tmp, ignore_errors=True)

    calls_5, first_5, count_5 = simulate("quant-5", DEFAULT_EVERY)
    assert (calls_5, first_5) == (2, 5), (calls_5, first_5)      # 2 次 × ~474 tok，首条第 5 轮
    assert count_5 == 4                                          # 每次抽 2 条（跨角色 2 + 本角色 2）

    calls_20, first_20, count_20 = simulate("quant-20", EVERY)
    assert (calls_20, first_20, count_20) == (0, 0, 0), (calls_20, first_20, count_20)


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
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    print("memory throttle tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
