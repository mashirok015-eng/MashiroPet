"""关系模式/基线测试（用户 2026-12-01 实测修正后）。

覆盖：
1. ``baseline_from_config``：默认 **generic 三值 0**；``preset != lover`` / ``enforce_floor=False``
   → 0；显式 ``preset=lover + enforce_floor=true`` → 100（可三项覆盖、越界钳 0..100）；
   坏 cfg 回退 **generic 0**（不再回退 100）。
2. ``apply_floor`` 纯函数：只动三项、**mood 不动**、floor 钳制、不修改入参。
3. ``ensure_relationship_baseline``（lover）：低于 floor 才写且**只升不降**；mood/intensity 不变；
   写一条 ``baseline_init`` mood_event；**幂等**（第二次调用不写库/事件）。
4. **lover 下限保护**：规则负 delta / LLM 抽取负 delta 都不能把 100 降下来。
5. **generic 动态变化**：从 0/0/0 起连续 3 轮互动，三项逐步上升；负面一轮后能回落（不锁死）。
6. **老库迁移**：已有 100/100/100 + 旧 floor，generic 启动种子清空 floor → 负向 delta 能下调。
7. 配置覆盖：lover 基线 60；``enforce_floor=False`` → 不保护（数值可回落）。
8. turn 集成（显式 lover）：``_commit_relationship`` 后关系行仍 100/非常亲近；mood 动态。
9. host 启动集成（lover）：自动种子 + 日志 + 重启幂等。
10. host 启动集成（generic）：默认不打 100，日志说明通用递增，旧 floor 清空。

全部用临时库、0 联网、不碰真实 DB/真实 config.json。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_relationship_baseline_s4.py
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, Tuple

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                                # noqa: E402

from host.brain.llm_client import LLMClient, LLMConfig                 # noqa: E402
from host.brain.turn import TurnRunner                                 # noqa: E402
from host.memory import relationship                                   # noqa: E402
from host.memory.db import MemoryDB                                    # noqa: E402
from host.memory.extractor import MemoryExtractor, parse_response      # noqa: E402

_SCRATCH = APP_ROOT / ".s4m-t15-tests"
LOVER = {"affection": 100, "trust": 100, "familiarity": 100}
ZEROS = {"affection": 0, "trust": 0, "familiarity": 0}


def scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cfg_at(tmp: Path, name: str = "config", **relationship_overrides: Any) -> ConfigManager:
    """临时配置（autosave=False 不写盘）；``relationship_overrides`` 只覆盖关系键。"""
    cfg = ConfigManager(tmp / ("%s.json" % name), autosave=False)
    for key, value in relationship_overrides.items():
        cfg.set("relationship." + key, value, save=False)
    return cfg


def lover_cfg(tmp: Path, name: str = "lover", **overrides: Any) -> ConfigManager:
    """显式恋人预设（新默认是 generic，必须同时开 preset + enforce_floor）。"""
    payload: Dict[str, Any] = {"preset": "lover", "enforce_floor": True}
    payload.update(overrides)
    return cfg_at(tmp, name, **payload)


def metrics(state: Dict[str, Any]) -> Tuple[int, int, int]:
    return (int(state["affection"]), int(state["trust"]), int(state["familiarity"]))


# --------------------------------------------------------------------------- #
# 1. baseline_from_config（纯配置读取，防御性；默认 generic）
# --------------------------------------------------------------------------- #
def test_baseline_from_config_contract() -> None:
    tmp = scratch("baseline-config")
    try:
        # 无 cfg / 默认 cfg → **generic 0/0/0**（不再锁死 100）
        assert relationship.baseline_from_config(None) == ZEROS
        assert relationship.baseline_from_config(cfg_at(tmp)) == ZEROS

        # preset 非 lover / enforce_floor=False → 三项 0（不保护）
        assert relationship.baseline_from_config(
            cfg_at(tmp, "generic", preset="generic")) == ZEROS
        assert relationship.baseline_from_config(
            cfg_at(tmp, "off", enforce_floor=False)) == ZEROS

        # 显式 lover + enforce_floor=true → 100/100/100（三项全 0 = 未自定义 → 恋人默认）
        assert relationship.baseline_from_config(lover_cfg(tmp)) == LOVER
        # 缺省映射只给 preset 时，enforce_floor 默认 true → 仍然 100（兼容旧调用方）
        assert relationship.baseline_from_config({"relationship.preset": "lover"}) == LOVER
        # lover 但显式关掉下限 → 0
        assert relationship.baseline_from_config(
            lover_cfg(tmp, "lover-off", enforce_floor=False)) == ZEROS

        # 三项可单独覆盖（60/70/0），越界钳 0..100
        assert relationship.baseline_from_config(lover_cfg(
            tmp, "custom", affection=60, trust=70, familiarity=0)) == \
            {"affection": 60, "trust": 70, "familiarity": 0}
        assert relationship.baseline_from_config(lover_cfg(
            tmp, "clamp", affection=150, trust=-20, familiarity=100)) == \
            {"affection": 100, "trust": 0, "familiarity": 100}

        # 坏 cfg（读配置抛异常）→ 回退 generic 0，不抛
        class _BrokenCfg:
            def get(self, *_args: Any, **_kwargs: Any) -> Any:
                raise RuntimeError("模拟配置读取故障")

        assert relationship.baseline_from_config(_BrokenCfg()) == ZEROS
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 2. apply_floor（纯函数；lover 模式下仍然可用）
# --------------------------------------------------------------------------- #
def test_apply_floor_only_metrics_mood_untouched() -> None:
    values = {"affection": 52, "trust": 83, "familiarity": 82,
              "mood": "hurt", "mood_intensity": 70, "summary": "旧摘要"}
    out = relationship.apply_floor(values, LOVER)
    assert out == {"affection": 100, "trust": 100, "familiarity": 100,
                   "mood": "hurt", "mood_intensity": 70, "summary": "旧摘要"}
    assert values["affection"] == 52 and values["mood"] == "hurt"   # 入参不被修改

    # floor 越界钳制；缺失键按 0；mood 原样
    out2 = relationship.apply_floor({"affection": 120, "trust": 30, "mood": "happy"},
                                    {"affection": 150, "trust": -5})
    assert out2["affection"] == 100 and out2["trust"] == 30 and out2["familiarity"] == 0
    assert out2["mood"] == "happy"
    # floors 坏值/None 都不抛
    assert relationship.apply_floor({"affection": 52}, None)["affection"] == 52
    assert relationship.apply_floor({}, {"affection": "bad"})["affection"] == 0
    # generic 的 floors=0 = 原样返回（动态变化的关键）
    assert relationship.apply_floor({"affection": 52}, ZEROS)["affection"] == 52


# --------------------------------------------------------------------------- #
# 3. ensure_relationship_baseline（显式 lover：只升不降 / mood 不动 / 幂等）
# --------------------------------------------------------------------------- #
def test_seed_raises_only_and_is_idempotent() -> None:
    tmp = scratch("seed")
    try:
        db = MemoryDB(tmp / "m.db")
        # 造非满状态（心情也设一个非 calm 值，验证种子不动 mood）
        db.update_relationship_state(
            "mashiro", "__default__", affection=52, trust=83, familiarity=82,
            mood="thoughtful", mood_intensity=40,
        )
        events_before = len(db.recent_mood_events("mashiro", limit=100))

        info = db.ensure_relationship_baseline("mashiro", "__default__", LOVER)
        assert info["updated"] is True
        assert info["before"] == {"affection": 52, "trust": 83, "familiarity": 82}
        assert info["after"] == LOVER
        state = db.get_relationship_state("mashiro", "__default__")
        assert metrics(state) == (100, 100, 100)
        assert state["mood"] == "thoughtful" and int(state["mood_intensity"]) == 40  # mood 不动

        events = db.recent_mood_events("mashiro", limit=100)
        assert len(events) == events_before + 1
        init_event = events[0]
        assert init_event["event_type"] == "baseline_init"
        assert int(init_event["affection_delta"]) == 48        # 52 → 100（追溯用）
        assert db.relationship_floors("mashiro", "__default__") == LOVER  # 保护已持久化

        # 幂等：第二次调用不再写行/事件；也不会把 100 往下拉
        info2 = db.ensure_relationship_baseline("mashiro", "__default__", LOVER)
        assert info2["updated"] is False and info2["after"] == LOVER
        assert len(db.recent_mood_events("mashiro", limit=100)) == len(events)
        info3 = db.ensure_relationship_baseline("mashiro", "__default__", {"affection": 60})
        assert info3["updated"] is False                       # 只升不降：不会降回 60
        assert db.get_relationship_state("mashiro")["affection"] == 100
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 4. lover 下限保护：规则 + LLM 抽取的负 delta 都不能跌破 100
# --------------------------------------------------------------------------- #
def test_negative_deltas_cannot_drop_below_floor() -> None:
    tmp = scratch("floor")
    try:
        db = MemoryDB(tmp / "m.db")
        cfg = lover_cfg(tmp)
        db.ensure_relationship_baseline("mashiro", "__default__",
                                        relationship.baseline_from_config(cfg))
        assert metrics(db.get_relationship_state("mashiro")) == (100, 100, 100)

        # 4a) 规则路径（turn 用的 analyze_interaction）：负面文本 → 仍 100，mood 动态变 hurt
        deltas = relationship.analyze_interaction("烦死了，闭嘴，你真讨厌", [])
        assert deltas["affection_delta"] < 0 and deltas["trust_delta"] < 0
        state = db.apply_relationship_delta(
            "mashiro", "__default__",
            affection_delta=int(deltas["affection_delta"]),
            trust_delta=int(deltas["trust_delta"]),
            familiarity_delta=int(deltas["familiarity_delta"]),
            mood=str(deltas["mood"]), mood_intensity=deltas["mood_intensity"],
            reason=str(deltas["reason"]), event_type="interaction",
            floors=relationship.baseline_from_config(cfg),
        )
        assert metrics(state) == (100, 100, 100)
        assert state["mood"] == "hurt"                          # 心情仍动态
        assert int(state["mood_intensity"]) == 70

        # 4b) 不显式传 floors 的调用（LLM 抽取路径就是这样）→ 仍被持久化基线保护
        state2 = db.apply_relationship_delta(
            "mashiro", "__default__", affection_delta=-5, trust_delta=-3,
            familiarity_delta=-2, mood="sad")
        assert metrics(state2) == (100, 100, 100)
        assert state2["mood"] == "sad"

        # 4c) 抽取器 apply（LLM 关系 JSON 里的负 delta）→ 仍 100
        extractor = MemoryExtractor(None, db, cfg)
        parsed = parse_response(json.dumps({
            "memories": [],
            "outdated": [],
            "relationship": {"affection_delta": -5, "trust_delta": -5, "familiarity_delta": 0,
                             "mood": "hurt", "mood_intensity": 60, "reason": "模型判定"},
        }, ensure_ascii=False))
        extractor.apply("mashiro", parsed)
        state3 = db.get_relationship_state("mashiro", "__default__")
        assert metrics(state3) == (100, 100, 100)
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 5. **核心修复**：generic 从 0 开始连续 3 轮互动，三值逐步变化（不锁死）
# --------------------------------------------------------------------------- #
def test_generic_mode_moves_from_zero_over_three_rounds() -> None:
    tmp = scratch("generic-dynamic")
    try:
        cfg = cfg_at(tmp)                                   # 默认 generic
        assert relationship.baseline_from_config(cfg) == ZEROS

        db = MemoryDB(tmp / "m.db")
        db.update_relationship_state("mashiro", "__default__",
                                     affection=0, trust=0, familiarity=0,
                                     mood="calm", mood_intensity=20)
        runner = TurnRunner(cfg=cfg, db=db, llm=LLMClient(LLMConfig()), character="mashiro",
                            display_name="仓田真白")

        # 每轮都走 turn 的真实提交路径（规则增量 + generic floors=0）
        previous = (0, 0, 0)
        for index, text in enumerate(("谢谢你一直陪着我", "喜欢你，抱抱", "辛苦了，谢谢你"), 1):
            runner._commit_relationship("mashiro", text, [])
            state = db.get_relationship_state("mashiro", "__default__")
            current = metrics(state)
            assert current[0] > previous[0], (index, "好感度必须上升", current)
            assert current[1] > previous[1], (index, "信任必须上升", current)
            assert current[2] > previous[2], (index, "熟悉度必须上升", current)
            assert max(current) < 100, (index, "不能一轮就锁死 100", current)
            previous = current

        assert previous == (11, 8, 3), previous              # 3 轮累计增量可解释

        block, _refs = relationship.build_memory_block(
            db, character="mashiro", user_key="__default__", query="")
        assert "好感度 11/100" in block and "信任 8/100" in block, block

        # 负面一轮：generic 无 floor → 三项可以回落（熟悉度仍按规则 +1）
        runner._commit_relationship("mashiro", "烦死了，闭嘴，你真讨厌", [])
        state = db.get_relationship_state("mashiro", "__default__")
        assert metrics(state) == (6, 5, 4), metrics(state)
        assert state["mood"] == "hurt"
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 6. 老库迁移：已有 100 + 旧 lover floor → generic 启动种子清 floor、可下调
# --------------------------------------------------------------------------- #
def test_generic_clears_legacy_lover_floors() -> None:
    tmp = scratch("generic-migrate")
    try:
        db = MemoryDB(tmp / "m.db")
        # 模拟旧版本留下的库：100/100/100 + meta 里持久化 lover floor
        db.ensure_relationship_baseline("mashiro", "__default__", LOVER)
        assert db.relationship_floors("mashiro", "__default__") == LOVER
        assert metrics(db.get_relationship_state("mashiro")) == (100, 100, 100)

        # 新默认 generic：启动种子写空 floors（清旧保护），但不强行下调当前值
        info = db.ensure_relationship_baseline("mashiro", "__default__", ZEROS)
        assert info["updated"] is False
        assert db.relationship_floors("mashiro", "__default__") == ZEROS
        assert metrics(db.get_relationship_state("mashiro")) == (100, 100, 100)

        # 之后负向 delta 不再被 100 挡住 → 可以下调
        state = db.apply_relationship_delta("mashiro", "__default__",
                                            affection_delta=-5, trust_delta=-3,
                                            familiarity_delta=0, mood="hurt")
        assert metrics(state) == (95, 97, 100), metrics(state)
        # 正向也能从低位回升
        state2 = db.apply_relationship_delta("mashiro", "__default__",
                                             affection_delta=2, trust_delta=1,
                                             familiarity_delta=1)
        assert metrics(state2) == (97, 98, 100), metrics(state2)
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 7. 配置覆盖：lover 基线 60 / enforce_floor=False 不保护
# --------------------------------------------------------------------------- #
def test_config_override_baseline_60_and_enforce_off() -> None:
    tmp = scratch("override")
    try:
        # 显式 lover 基线 60：默认 50/50/0 → 抬到 60；负 delta 不跌破 60
        cfg60 = lover_cfg(tmp, "c60", affection=60, trust=60, familiarity=60)
        floors60 = relationship.baseline_from_config(cfg60)
        assert floors60 == {"affection": 60, "trust": 60, "familiarity": 60}
        db = MemoryDB(tmp / "m60.db")
        info = db.ensure_relationship_baseline("mashiro", "__default__", floors60)
        assert info["updated"] is True and info["after"] == floors60
        state = db.apply_relationship_delta("mashiro", "__default__",
                                            affection_delta=-5, trust_delta=-5,
                                            floors=floors60)
        assert state["affection"] == 60 and state["trust"] == 60
        db.close()

        # enforce_floor=False：不做下限保护（退回通用递增，数值可以回落）
        cfg_off = cfg_at(tmp, "off", enforce_floor=False)
        assert relationship.baseline_from_config(cfg_off) == ZEROS
        db2 = MemoryDB(tmp / "moff.db")
        db2.update_relationship_state("mashiro", "__default__", affection=52, trust=83, familiarity=82)
        info2 = db2.ensure_relationship_baseline("mashiro", "__default__",
                                                 relationship.baseline_from_config(cfg_off))
        assert info2["updated"] is False
        assert db2.relationship_floors("mashiro", "__default__") == ZEROS
        state2 = db2.apply_relationship_delta("mashiro", "__default__", affection_delta=-5,
                                              trust_delta=-3)
        assert state2["affection"] == 47 and state2["trust"] == 80   # 无保护时会回落
        db2.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 8. turn 集成（显式 lover）：关系行仍是 100/非常亲近，mood 动态
# --------------------------------------------------------------------------- #
def test_turn_commit_relationship_floored_and_line_100() -> None:
    tmp = scratch("turn")
    try:
        cfg = lover_cfg(tmp)
        db = MemoryDB(tmp / "turn.db")
        db.ensure_relationship_baseline("mashiro", "__default__",
                                        relationship.baseline_from_config(cfg))
        runner = TurnRunner(cfg=cfg, db=db, llm=LLMClient(LLMConfig()), character="mashiro",
                            display_name="仓田真白")

        # 负面文本：规则有负 delta，但被 floors 挡住
        runner._commit_relationship("mashiro", "烦死了，闭嘴，你真讨厌", [])
        state = db.get_relationship_state("mashiro", "__default__")
        assert metrics(state) == (100, 100, 100)
        assert state["mood"] == "hurt"                           # mood 不受 floor 影响（动态）

        block, _refs = relationship.build_memory_block(
            db, character="mashiro", user_key="__default__", query="")
        assert "好感度 100/100（非常亲近）" in block, block
        assert "信任 100/100" in block and "熟悉度 100/100" in block
        assert "当前心情：受伤" in block

        # 正面文本：数值仍 100，心情转好（动态）
        runner._commit_relationship("mashiro", "谢谢你，最喜欢你了", [])
        state2 = db.get_relationship_state("mashiro", "__default__")
        assert metrics(state2) == (100, 100, 100)
        assert state2["mood"] in ("shy", "happy", "soft")        # 心情随文本动态变化
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 9. host 启动集成（lover）：自动种子 + 日志 + 重启幂等
# --------------------------------------------------------------------------- #
class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def test_integrate_startup_seed_log_and_idempotent() -> None:
    """`_build_brain` 创建 brain 后立刻跑种子并打日志；重启第二次不写库。"""
    tmp = scratch("integrate")
    logger = logging.getLogger("host.integrate")
    cap = _Capture()
    old_level = logger.level
    logger.addHandler(cap)
    logger.setLevel(logging.INFO)          # 默认 root=WARNING 会过滤 INFO，这里显式开
    try:
        cfg = lover_cfg(tmp)
        from host.integrate import Integration

        def build(db_path: Path) -> Any:
            inst = Integration(cfg, character="mashiro", once="你好", no_tts=True,
                               db_path=str(db_path), port=0, token="task15-token")
            inst._build_brain()
            assert inst.brain is not None
            return inst

        inst = build(tmp / "m.db")
        state = inst.brain.db.get_relationship_state("mashiro")
        assert metrics(state) == (100, 100, 100)
        assert any("关系基线初始化：50/50/0 → 100/100/100" in msg for msg in cap.messages), \
            cap.messages
        inst.brain.close()

        # 模拟重启：同一个库再来一次 → 日志「已满足」，不再写 baseline_init
        cap.messages.clear()
        inst2 = build(tmp / "m.db")
        assert any("关系基线已满足" in msg for msg in cap.messages), cap.messages
        events = inst2.brain.db.recent_mood_events("mashiro", limit=20)
        assert [e["event_type"] for e in events].count("baseline_init") == 1
        assert inst2.brain.db.relationship_floors("mashiro") == LOVER
        inst2.brain.close()
    finally:
        logger.removeHandler(cap)
        logger.setLevel(old_level)
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 10. host 启动集成（默认 generic）：不打到 100、日志说明通用递增、floor 清空
# --------------------------------------------------------------------------- #
def test_integrate_startup_generic_does_not_lock_100() -> None:
    tmp = scratch("integrate-generic")
    logger = logging.getLogger("host.integrate")
    cap = _Capture()
    old_level = logger.level
    logger.addHandler(cap)
    logger.setLevel(logging.INFO)
    try:
        cfg = cfg_at(tmp)                                  # 默认 generic
        from host.integrate import Integration

        inst = Integration(cfg, character="mashiro", once="你好", no_tts=True,
                           db_path=str(tmp / "m.db"), port=0, token="task15-token")
        inst._build_brain()
        assert inst.brain is not None
        try:
            state = inst.brain.db.get_relationship_state("mashiro")
            assert metrics(state) == (50, 50, 0), metrics(state)   # 不再被种子抬到 100
            assert inst.brain.db.relationship_floors("mashiro") == ZEROS
            assert any("关系模式：通用递增" in msg for msg in cap.messages), cap.messages
            assert not any("关系基线初始化" in msg for msg in cap.messages), cap.messages
            events = inst.brain.db.recent_mood_events("mashiro", limit=20)
            assert [e["event_type"] for e in events].count("baseline_init") == 0
        finally:
            inst.brain.close()
    finally:
        logger.removeHandler(cap)
        logger.setLevel(old_level)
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
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    print("relationship mode tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
