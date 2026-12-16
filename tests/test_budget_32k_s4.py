"""P0-3 / S4 预算升级测试（32k 窗口 / 降级 / 校准 / 事实 vs 历史）。

不依赖 pytest；``python tests/test_budget_32k_s4.py`` 可直接跑。

覆盖 5 条验收：
1. 32k 窗口下正常对话不触发降级（prompt_total_budget=0 时由窗口封顶）；
2. 固定部分（system + 核心人设）超限 → ``minimal``，messages 只有 2 条；
3. system 指令本身超限 → ``blocked``，turn 层**不调 LLM**（FakeLLM 零请求）；
4. usage 校准：第一次 2× 估算 → EMA 得 1.2，下一轮预算按 1.2 生效；
5. 事实 vs 历史：更早历史先被丢，facts 后丢。
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                                      # noqa: E402

from host.brain import context_blocks                                        # noqa: E402
from host.brain.llm_client import (                                          # noqa: E402
    LLMClient,
    LLMConfig,
    estimate_messages_tokens,
)
from host.brain.turn import TurnRunner                                       # noqa: E402
from host.brain.types import Segment, UserTurn                               # noqa: E402
from host.memory.db import MemoryDB                                          # noqa: E402

_SCRATCH = APP_ROOT / ".s4-budget-tests"


def scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def ready_payload() -> Dict[str, Any]:
    return {
        "character": "mashiro",
        "model_format": "moc",
        "motion_names": ["smile01", "idle01", "nf01"],
        "expression_names": ["default", "smile01"],
    }


def make_runner(tmp: Path, fake: Any = None) -> TurnRunner:
    cfg = ConfigManager(tmp / "config.json")
    cfg.autosave = False
    if fake is not None:
        cfg.set("brain.base_url", fake.url, save=False)
        cfg.set("brain.api_key", "sk-fake", save=False)
        cfg.set("brain.model", "fake-model", save=False)
    db = MemoryDB(tmp / "turn.db")
    runner = TurnRunner(cfg=cfg, db=db, llm=LLMClient(LLMConfig.from_config(cfg)),
                        character="mashiro", display_name="仓田真白")
    runner.set_pet_ready(ready_payload())
    return runner


def run_turn(runner: TurnRunner, text: str) -> Dict[str, Any]:
    async def scenario() -> Dict[str, Any]:
        done: Dict[str, Any] = {}
        async for delta in runner.run(UserTurn(text=text)):
            if delta.kind == "done":
                done = delta.data
        return done

    return asyncio.run(scenario())


def trace_plan(runner: TurnRunner, trace_id: Any) -> Dict[str, Any]:
    row = runner.db.get_trace(int(trace_id))
    segments: List[Dict[str, Any]] = json.loads(row["segments_json"])
    plans = [seg for seg in segments if seg.get("name") == "budget_plan"]
    assert plans, segments
    return plans[-1]


# --------------------------------------------------------------------------- #
# A. 配置默认值
# --------------------------------------------------------------------------- #
def test_config_new_budget_keys_defaults() -> None:
    tmp = scratch("cfg")
    try:
        cfg = ConfigManager(tmp / "config.json")
        assert cfg.get("brain.context_window_tokens") == 32768
        assert cfg.get("brain.reserved_output_tokens") == 1024
        assert cfg.get("brain.budget_safety_tokens") == 512
        assert cfg.get("brain.prompt_total_budget") == 0           # 2026-12-08：默认不封顶，由 32k 窗口决定
        # 老 config.json（没有新键）也补齐默认值
        legacy = tmp / "legacy.json"
        legacy.write_text(json.dumps({"brain": {"history_limit": 40}}), encoding="utf-8")
        old = ConfigManager(legacy)
        assert old.get("brain.context_window_tokens") == 32768
        assert old.get("brain.history_limit") == 40
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 1. 32k 窗口正常对话不降级
# --------------------------------------------------------------------------- #
def test_32k_window_normal_turn_not_degraded() -> None:
    from host.brain.selfcheck_s4 import FakeLLM

    tmp = scratch("32k")
    runner = None
    try:
        with FakeLLM(["嗯，我在。"]) as fake:
            runner = make_runner(tmp, fake)
            # 关掉总预算封顶，让窗口算出 hard_limit = 32768 - 1024 - 512 = 31232
            runner.cfg.set("brain.prompt_total_budget", 0, save=False)
            done = run_turn(runner, "今天好累")
            assert done.get("outcome") == "ok", done
            record = trace_plan(runner, done["trace_id"])
            plan = record["budget_plan"]
            assert plan["hard_limit"] == 32768 - 1024 - 512, plan
            assert plan["window"] == 32768 and plan["cap"] == 0, plan
            assert record["minimal"] is False and record["blocked"] is False
            assert plan["minimal"] is False and plan["blocked"] is False
            assert plan["est"] <= plan["hard_limit"], plan
            assert "reason" == plan["reason"] or not plan["reason"], plan

            # 显式设置 prompt_total_budget 时仍作为**上限封顶**：窗口更大也取小值
            capped = context_blocks.assemble(
                system_text="SYS", context_window_tokens=32768, total_budget=8000)
            assert capped.budget_plan["hard_limit"] == 8000
            assert capped.budget_plan["window_limit"] == 31232
    finally:
        if runner is not None:
            runner.db.close()
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 2. 固定部分超限 → minimal（只有 system + 当前输入）
# --------------------------------------------------------------------------- #
def test_fixed_part_overflow_degrades_to_minimal() -> None:
    persona = "人设" * 800                                   # ≈ 992 tok
    instructions = "你是助手。"
    system_text = instructions + "\n\n" + persona
    rows = [
        {"role": "user", "content": "早上好"},
        {"role": "assistant", "content": "早上好。"},
        {"role": "user", "content": "今天好累"},
    ]
    dynamic = context_blocks.build_dynamic_blocks(
        now="现在是晚上。", memory="记得" * 60, user_name="你")
    built = context_blocks.assemble(
        system_text=system_text,
        system_sections=[Segment(name="1 人设", text=persona, source="persona")],
        dynamic=dynamic,
        history_rows=rows,
        total_budget=500,
    )
    assert built.minimal is True
    assert built.blocked is False
    assert built.degrade_reason == "minimal", built.degrade_reason
    assert len(built.messages) == 2, built.messages
    assert built.messages[0] == {"role": "system", "content": system_text}
    assert built.messages[1] == {"role": "user", "content": "今天好累"}
    plan = built.budget_plan
    assert plan["core"] > plan["hard_limit"]                   # 人设自己就超了预算
    assert plan["facts"] == 0 and plan["recent"] == 0          # 历史/记忆/事实全不发
    assert plan["dropped_facts"] == len(dynamic)
    assert plan["minimal"] is True and plan["blocked"] is False
    assert plan["est"] == plan["system"] + plan["core"] + plan["current"]


# --------------------------------------------------------------------------- #
# 3. system 指令本身超限 → blocked，turn 不调 LLM
# --------------------------------------------------------------------------- #
def test_system_instruction_overflow_blocks_without_llm_call() -> None:
    from host.brain.selfcheck_s4 import FakeLLM

    tmp = scratch("blocked")
    runner = None
    try:
        with FakeLLM(["不该被请求到"]) as fake:
            runner = make_runner(tmp, fake)
            runner.cfg.set("brain.prompt_total_budget", 1, save=False)
            runner.cfg.set("brain.context_window_tokens", 0, save=False)
            done = run_turn(runner, "在吗")

            assert done.get("outcome") == "error", done
            assert "persona_overflow" in str(done.get("error") or ""), done.get("error")
            assert fake.requests == []                         # 零 LLM 调用（核心断言）
            assert done.get("usage") == {}

            row = runner.db.get_trace(int(done["trace_id"]))
            assert row["outcome"] == "error"
            assert int(row["prompt_tokens"] or 0) == 0
            record = trace_plan(runner, done["trace_id"])
            assert record["blocked"] is True
            assert record["budget_plan"]["blocked"] is True
            assert record["budget_plan"]["system"] > record["budget_plan"]["hard_limit"]
    finally:
        if runner is not None:
            runner.db.close()
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 4. usage 校准：2× 估算 → EMA 1.2 → 下一轮预算按 1.2 生效
# --------------------------------------------------------------------------- #
def test_usage_calibration_ema_scales_next_budget() -> None:
    from host.brain.selfcheck_s4 import FakeLLM

    tmp = scratch("calib")
    runner = None
    runner2 = None
    try:
        # 4.1 纯函数：第一次 usage 是估算的 2× → EMA(1.0, 2.0, α=0.2) = 1.2
        runner = make_runner(tmp / "unit")
        runner._observe_usage({"prompt_tokens": 2000}, 1000)
        assert abs(runner.usage_ratio - 1.2) < 1e-9, runner.usage_ratio
        # 没有 usage 时保持原值；离谱比例被 clamp 到 [0.6, 1.6]
        runner._observe_usage({}, 1000)
        assert abs(runner.usage_ratio - 1.2) < 1e-9
        runner._observe_usage({"prompt_tokens": 999999}, 1000)
        assert runner.usage_ratio <= 1.6 + 1e-9

        # 4.2 预算估算乘系数（只影响预算，不改 prompt 文本）
        rows = [{"role": "user", "content": "普通的一句话。"} for _ in range(8)]
        plain = context_blocks.assemble(
            system_text="SYS", history_rows=rows, total_budget=100000, estimate_scale=1.0)
        scaled = context_blocks.assemble(
            system_text="SYS", history_rows=rows, total_budget=100000, estimate_scale=1.2)
        assert abs(scaled.budget_plan["scale"] - 1.2) < 1e-9
        assert scaled.est_input_tokens > plain.est_input_tokens
        assert abs(scaled.est_input_tokens / max(1, plain.est_input_tokens) - 1.2) < 0.05
        assert scaled.messages == plain.messages                    # 文本不变

        # 4.3 接线：下一轮 turn 的 assemble 真的吃到当前 usage_ratio
        with FakeLLM(["嗯。"]) as fake:
            runner2 = make_runner(tmp / "turn", fake)
            runner2._usage_ratio = 1.2
            done = run_turn(runner2, "在吗")
            assert done.get("outcome") == "ok", done
            record = trace_plan(runner2, done["trace_id"])
            assert abs(record["budget_plan"]["scale"] - 1.2) < 1e-9, record
    finally:
        for item in (runner, runner2):
            if item is not None:
                item.db.close()
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 5. 事实 vs 历史：更早历史先丢，facts 后丢
# --------------------------------------------------------------------------- #
def test_old_history_dropped_before_facts() -> None:
    rows = [
        {"role": "user", "content": "第%02d条旧历史" % index + "长" * 200}
        for index in range(20)
    ]
    rows.append({"role": "user", "content": "现在"})
    dynamic = [Segment(name="dyn:memory", text="【关于你，你记得的】\n" + "回忆" * 250,
                       source="dynamic", dynamic=True)]

    base = context_blocks.assemble(
        system_text="SYS", dynamic=dynamic, history_rows=rows,
        window_budget=0, total_budget=0)                       # 不裁剪，取基准估算
    assert base.budget_plan["dropped_old"] == 0
    assert base.budget_plan["dropped_facts"] == 0

    fixed = base.budget_plan["system"] + base.budget_plan["core"]
    current = base.budget_plan["current"]
    facts = base.budget_plan["facts"]
    recent = sum(estimate_messages_tokens([rows[index]]) for index in range(15, 20)) + current

    # 预算 1：刚好放得下「最近 6 条 + facts」→ 更早历史全丢、facts 保留
    built = context_blocks.assemble(
        system_text="SYS", dynamic=dynamic, history_rows=rows,
        window_budget=0, total_budget=fixed + recent + facts + 16)
    plan = built.budget_plan
    assert plan["dropped_old"] == 15, plan
    assert plan["old"] > 0
    assert plan["dropped_facts"] == 0, plan
    assert plan["facts"] > 0
    assert plan["dropped_recent"] == 0
    assert "history_dropped" in built.degrade_reason
    assert "dynamic_dropped" not in built.degrade_reason
    contents = [msg["content"] for msg in built.messages]
    assert any(text.startswith("第19条旧历史") for text in contents)
    assert not any(text.startswith("第00条旧历史") for text in contents)
    assert len(built.messages) - 1 == context_blocks.HISTORY_FLOOR

    # 预算 2：压缩到更小 → facts 才被丢（最近 6 条仍尽量保）
    tighter = context_blocks.assemble(
        system_text="SYS", dynamic=dynamic, history_rows=rows,
        window_budget=0, total_budget=fixed + recent + 1)
    tight_plan = tighter.budget_plan
    assert tight_plan["dropped_old"] == 15, tight_plan
    assert tight_plan["facts"] == 0
    assert tight_plan["dropped_facts"] == 1
    assert tight_plan["dropped_recent"] == 0
    assert "dynamic_dropped" in tighter.degrade_reason
    assert tighter.est_input_tokens <= tighter.budget_plan["hard_limit"]


# --------------------------------------------------------------------------- #
# 6. history_token_budget=0 / 32k 窗口内不误标 degraded / scale!=1.0 口径
# --------------------------------------------------------------------------- #
def test_history_token_budget_zero_disables_small_window() -> None:
    """``brain.history_token_budget=0`` 不得被 ``or DEFAULT_WINDOW_BUDGET`` 吞掉。"""
    from host.brain.selfcheck_s4 import FakeLLM

    tmp = scratch("win-zero")
    runner = None
    try:
        with FakeLLM(["好的。"]) as fake:
            runner = make_runner(tmp, fake)
            runner.cfg.set("brain.history_token_budget", 0, save=False)
            assert runner.window_budget == 0

            conv_id = runner.db.ensure_conversation("mashiro")
            for index in range(5):
                runner.db.insert_message(conv_id, "user", f"第{index}轮问题：" + "问" * 280)
                runner.db.insert_message(conv_id, "assistant", f"第{index}轮回答：" + "答" * 280)

            done = run_turn(runner, "最后再问一句")
            assert done.get("outcome") == "ok", done
            assert len(fake.requests) == 1
            sent = fake.requests[0]["body"]["messages"]
            # system(1) + 历史(10) + 当前输入(1) = 12，小窗口=0 时不应按 1200 裁掉
            assert len(sent) == 12, len(sent)
            plan = trace_plan(runner, done["trace_id"])["budget_plan"]
            assert plan["dropped_old"] == 0, plan
            assert plan["reason"] == "", plan
    finally:
        if runner is not None:
            runner.db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_32k_window_floor_conflict_not_marked_degraded() -> None:
    """32k 窗口总预算装得下时，小窗口撞保底不算降级；旧模式(window=0)仍保留原因。"""
    assert context_blocks.DEFAULT_WINDOW_BUDGET >= 4000
    rows = [{"role": "user", "content": "长" * 400} for _ in range(6)]

    built = context_blocks.assemble(
        system_text="SYS",
        history_rows=rows,
        window_budget=1200,
        total_budget=0,
        context_window_tokens=32768,
    )
    assert built.est_input_tokens <= built.budget_plan["hard_limit"]
    assert built.degraded is False
    assert built.degrade_reason == "", built.degrade_reason
    assert built.budget_plan["reason"] == "", built.budget_plan
    assert len(built.messages) - 1 == 6

    # context_window_tokens=0 旧模式下仍保留 history_floor 降级原因（兼容 P0-2）
    legacy = context_blocks.assemble(
        system_text="SYS",
        history_rows=rows,
        window_budget=1200,
        total_budget=8000,
        context_window_tokens=0,
    )
    assert legacy.degraded is True
    assert "history_floor" in legacy.degrade_reason, legacy.degrade_reason


def test_scaled_system_tokens_matches_est_input_tokens() -> None:
    """``estimate_scale != 1.0`` 时 ``AssembledPrompt.system_tokens`` 应与校准口径一致。"""
    persona = "人设档案内容" * 100
    rows = [
        {"role": "user", "content": "你好" * 20},
        {"role": "assistant", "content": "嗯。" * 15},
        {"role": "user", "content": "今天怎么样"},
    ]
    dyn = context_blocks.build_dynamic_blocks(
        now="现在是下午。", memory="记得喜欢红茶。", user_name="用户")
    scaled = context_blocks.assemble(
        system_text="系统指令\n\n" + persona,
        system_sections=[
            Segment(name="2 角色指令", text="系统指令", source="test"),
            Segment(name="1 人设", text=persona, source="persona"),
        ],
        dynamic=dyn,
        history_rows=rows,
        total_budget=100000,
        estimate_scale=1.25,
    )
    assert scaled.est_input_tokens == (
        scaled.system_tokens + scaled.history_tokens + scaled.dynamic_tokens)
    assert scaled.system_tokens == scaled.budget_plan["system"] + scaled.budget_plan["core"]
    assert scaled.base_input_tokens < scaled.est_input_tokens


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
            except Exception as exc:                 # noqa: BLE001
                failed += 1
                print("  FAIL  %s: %s: %s" % (name, type(exc).__name__, exc))
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    print("budget 32k tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
