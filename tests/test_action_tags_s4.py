# -*- coding: utf-8 -*-
"""动作/表情真机修复回归（2026-11-20 用户反馈「对话不触发表情动作」）。

根因（已用真实历史 DB 副本实测）：对话历史里的 assistant 消息都不带 ``[tag]``，
模型强烈模仿上下文格式 → system 的「必须加标签」被压过去；且文本无情绪关键词时
``infer_emotion_or_none`` 返回空 → 整轮既无动作也无表情。

修复：
1. ``context_blocks.build_history`` 给历史 assistant 回复补动作标签（优先消息里存的
   ``actions_json``，否则按内容哈希确定性补温和池标签）；
2. ``TurnRunner._resolve_actions`` 在模型仍不给标签时兜底（``brain.action_fallback``）：
   先按台词情绪挑动作候选，再退回温和池哈希。

跑法::

    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_action_tags_s4.py
"""

from __future__ import annotations

import asyncio
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.config import ConfigManager                                  # noqa: E402

from host.brain import context_blocks, emotion as emotion_mod, prompt as prompt_mod  # noqa: E402
from host.brain.actions import build_vocabulary                           # noqa: E402
from host.memory.db import MemoryDB                                       # noqa: E402

_SCRATCH = APP_ROOT / ".s4-tests"
_RESULTS: List[Dict[str, Any]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def scratch(name: str) -> Path:
    path = _SCRATCH / ("%s-%d" % (name, int(time.time() * 1000000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cfg_at(tmp: Path) -> ConfigManager:
    cfg = ConfigManager(tmp / "config.json")
    cfg.autosave = False
    return cfg


def ready_payload() -> Dict[str, Any]:
    return {
        "character": "mashiro",
        "model_format": "moc",
        "motion_names": ["smile01", "smile02", "angry01", "cry01", "kandou01",
                         "thinking01", "surprised01", "bye01", "kime01", "uziuzi01"],
        "motion_groups": {
            "smile": ["smile01", "smile02"], "angry": ["angry01"], "cry": ["cry01"],
            "kandou": ["kandou01"], "thinking": ["thinking01"],
            "surprised": ["surprised01"], "bye": ["bye01"], "kime": ["kime01"],
            "uziuzi": ["uziuzi01"],
        },
        "expression_names": ["default", "smile01"],
    }


def _pool() -> List[str]:
    vocab = build_vocabulary(character_id="mashiro", ready_payload=ready_payload(),
                             prompt_data=None)
    return prompt_mod.history_tag_pool(vocab)


def _runner(tmp: Path):
    """轻量 TurnRunner（不接 LLM/不联网），用来直接测 `_fallback_action`。"""
    from host.brain.llm_client import LLMClient, LLMConfig
    from host.brain.turn import TurnRunner

    runner = TurnRunner(
        cfg=cfg_at(tmp), db=MemoryDB(tmp / "fallback.db"), llm=LLMClient(LLMConfig()),
        character="mashiro", display_name="仓田真白")
    runner.set_pet_ready(ready_payload())
    return runner


# --------------------------------------------------------------------------- #
# 1) 历史补标签（纯函数）
# --------------------------------------------------------------------------- #
def test_history_tags_added() -> None:
    rows = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "嗯，我在。", "actions_json": "[]"},
        {"role": "assistant", "content": "今天也辛苦啦。", "actions_json": '["smile"]'},
    ]
    resolver = lambda content: prompt_mod.tag_for_text(content, _pool())   # noqa: E731
    msgs, _tokens, _degraded = context_blocks.build_history(rows, tag_resolver=resolver)
    check("history_user_untouched", msgs[0]["content"] == "你好", f"{msgs[0]['content']!r}")
    check("history_synthesized_tag",
          msgs[1]["role"] == "assistant" and msgs[1]["content"].endswith("]")
          and msgs[1]["content"].startswith("嗯，我在。"),
          f"{msgs[1]['content']!r}")
    check("history_stored_action_tag_used",
          msgs[2]["content"].endswith("[smile]"), f"{msgs[2]['content']!r}")
    # 关掉 resolver：历史保持原样（不补）
    plain, _t2, _d2 = context_blocks.build_history(rows)
    check("history_no_resolver_unchanged", plain[1]["content"] == "嗯，我在。",
          f"{plain[1]['content']!r}")


# --------------------------------------------------------------------------- #
# 2) 真回合：模型不给标签 → 兜底；给了标签 → 原样用
# --------------------------------------------------------------------------- #
def _turn_with_fake(llm_chunks: List[str], *, fallback: bool = False) -> Dict[str, Any]:
    """跑一轮真回合（假 LLM）。默认 ``fallback=False`` = 用户拍板「无信号不硬塞」。"""
    from host.brain.facade import Brain
    from host.brain.llm_client import LLMClient, LLMConfig
    from host.brain.selfcheck_s4 import FakeLLM
    from host.brain.types import UserTurn

    tmp = scratch("action-tags")
    with FakeLLM(llm_chunks) as fake:
        cfg = cfg_at(tmp)
        cfg.set("brain.base_url", fake.url, save=False)
        cfg.set("brain.api_key", "sk-fake", save=False)
        cfg.set("brain.model", "fake-model", save=False)
        cfg.set("brain.action_fallback", fallback, save=False)
        brain = Brain(cfg, db=MemoryDB(tmp / "action.db"),
                      llm=LLMClient(LLMConfig.from_config(cfg)),
                      extractor=None, display_name="仓田真白")
        brain.set_pet_ready(ready_payload())
        done: Dict[str, Any] = {}
        try:
            async def run() -> None:
                nonlocal done
                async for delta in brain.handle_turn(UserTurn(text="今天好累啊")):
                    if delta.kind == "done":
                        done = dict(delta.data or {})

            asyncio.run(run())
        finally:
            brain.db.close()
            brain.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return done


def test_model_without_tag_default_no_action() -> None:
    """默认策略（用户 2026-11-20 20:38 拍板）：无信号不硬塞 → 模型没给标签就不动作/不表情。"""
    done = _turn_with_fake(["嗯……", "我在的。"])
    check("default_no_tag_no_action", list(done.get("actions") or []) == [],
          f"actions={done.get('actions')}")
    check("default_no_tag_no_emotion", dict(done.get("emotion") or {}) == {},
          f"emotion={done.get('emotion')}")


def test_model_tag_preserved() -> None:
    done = _turn_with_fake(["今天也辛苦啦。[smile]"])
    check("model_tag_used", list(done.get("actions") or []) == ["smile"],
          f"actions={done.get('actions')}")
    check("model_tag_emotion", (done.get("emotion") or {}).get("emotion") == "happy",
          f"emotion={(done.get('emotion') or {}).get('emotion')!r}")


def test_fallback_opt_in_rotation_and_semantics() -> None:
    """可选兜底（开启时）必须走旧首脑总表：轮换 + D-043b 连续不重复 + 尊重 "" 语义 + 禁用词不出现。"""
    tmp = scratch("fallback")
    runner = _runner(tmp)
    try:
        runner.cfg.set("brain.action_fallback", True, save=False)
        emotion_mod.reset_display_rotation()
        vocab = runner.vocabulary()
        banned = set(emotion_mod.MOTION_BANNED)
        first = runner._fallback_action("我好开心呀！")
        second = runner._fallback_action("我好开心呀！")
        check("fallback_only_with_emotion_signal", bool(first) and bool(second),
              f"first={first} second={second}")
        check("fallback_tag_in_vocab",
              all(a in vocab.tags or any(a.lower() == str(n).lower()
                                         for names in vocab.groups.values() for n in names)
                  for a in first + second),
              f"{first + second} vs tags={vocab.tags}")
        check("fallback_no_banned", not any(a in banned for a in first + second),
              f"banned_hit={[a for a in first + second if a in banned]}")
        check("fallback_d043b_no_repeat", first != second, f"{first} vs {second}")
        # calm 的 §D 候选只有 ("",) → 本轮只出表情，不硬塞动作
        emotion_mod.reset_display_rotation()
        calm = runner._fallback_action("嗯，这样啊。")
        check("fallback_respects_empty_motion", calm == [], f"calm→{calm}")
        # 开关关闭 → 一律不兜底
        runner.cfg.set("brain.action_fallback", False, save=False)
        check("fallback_off", runner._fallback_action("我好开心呀！") == [], "关闭后不动作")
    finally:
        runner.db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_config_defaults_are_user_decision() -> None:
    """默认值 = 用户 2026-11-20 20:38 拍板：history_action_tags 开 / action_fallback 关。"""
    from shared.config import DEFAULTS

    check("default_history_action_tags_on",
          DEFAULTS["brain"]["history_action_tags"] is True,
          f"{DEFAULTS['brain']['history_action_tags']}")
    check("default_action_fallback_off",
          DEFAULTS["brain"]["action_fallback"] is False,
          f"{DEFAULTS['brain']['action_fallback']}")


def test_history_prompt_contains_tags() -> None:
    """端到端：真实历史行进入 messages 时 assistant 回复带标签（模型才能模仿格式）。"""
    rows = [
        {"role": "user", "content": "晚上好"},
        {"role": "assistant", "content": "晚上好，你。", "actions_json": "[]"},
        {"role": "user", "content": "今天过得怎么样"},
    ]
    resolver = lambda content: prompt_mod.tag_for_text(content, _pool())   # noqa: E731
    built = context_blocks.assemble(
        system_text="SYS", history_rows=rows, history_tag_resolver=resolver)
    assistant = [m for m in built.messages if m["role"] == "assistant"]
    check("assembled_history_has_tag",
          bool(assistant) and assistant[0]["content"].endswith("]"),
          f"{assistant[0]['content']!r}" if assistant else "no assistant")


def test_ten_round_history_each_assistant_has_pool_tag() -> None:
    """P1-4 3.5：真实历史 10 轮（assistant 全无标签）→ **每条**都补上池内标签。

    只进 system prompt 的历史消息，**不回写**数据库/原始 rows（build_history 是纯函数）：
    原始历史行必须一字不差。标签必须来自 ``history_tag_pool``（温和池 ∩ 当前词表）。
    """
    pool = _pool()
    assert pool, "动作池不应为空"
    rows: List[Dict[str, Any]] = []
    for index in range(10):
        rows.append({"role": "user", "content": "第 %d 轮：今天也辛苦了。" % index})
        rows.append({"role": "assistant", "content": "嗯，第 %d 次回应你。" % index,
                     "actions_json": "[]"})
    snapshot = [dict(row) for row in rows]
    resolver = lambda content: prompt_mod.tag_for_text(content, pool)   # noqa: E731
    built = context_blocks.assemble(
        system_text="SYS", history_rows=rows, history_tag_resolver=resolver)
    assistants = [msg for msg in built.messages if msg["role"] == "assistant"]
    check("ten_round_assistant_count", len(assistants) == 10, f"{len(assistants)}")
    tagged = 0
    for offset, msg in enumerate(assistants):
        content = str(msg["content"])
        match = re.search(r"\[([^\]]+)\]$", content)
        ok = bool(match) and match.group(1) in pool
        if ok:
            tagged += 1
        else:
            check("ten_round_tag_%d" % offset, False, repr(content))
    check("ten_round_all_tagged", tagged == 10, f"{tagged}/10")
    check("ten_round_rows_unchanged", rows == snapshot, "历史 rows 未被修改（只进 prompt）")


def test_core_tags_fallback_not_leaked() -> None:
    """旧首脑提醒：`prompt.py::CORE_TAGS_FALLBACK`（原版照抄，含 shame/serious/wink）只在源 B
    缺失时兜底用，**不能泄漏进常规词表**（pet.ready + prompt.json 都在时）。"""
    leaked = [t for t in ("shame", "serious", "wink")
              if t in build_vocabulary(character_id="mashiro",
                                       ready_payload=ready_payload(), prompt_data=None).tags]
    check("core_tags_fallback_not_leaked", not leaked, f"leaked={leaked}")
    check("core_tags_fallback_still_has_them",
          {"shame", "serious", "wink"} <= set(prompt_mod.CORE_TAGS_FALLBACK),
          "兜底常量本身保持原版照抄（只在无源时用）")


def test_window_fx_default_off() -> None:
    """用户 2026-11-20 拍板：整窗动效默认关闭（host 侧 emotion_envelope 门控）。"""
    from shared.config import DEFAULTS

    check("default_window_fx_off", DEFAULTS["emotion"]["window_fx_enabled"] is False,
          f"{DEFAULTS['emotion']['window_fx_enabled']}")
    integrate_src = (APP_ROOT / "host" / "integrate.py").read_text(encoding="utf-8")
    check("host_gates_window_fx", "_emotion_envelope_for_send" in integrate_src
          and "emotion.window_fx_enabled" in integrate_src,
          "生成 pet.emotion 前按开关抑制 window_fx")


def main() -> int:
    print("动作/表情回归（history tags + 可选兜底策略）")
    print("=" * 82)
    try:
        test_history_tags_added()
        test_history_prompt_contains_tags()
        test_ten_round_history_each_assistant_has_pool_tag()
        test_model_without_tag_default_no_action()
        test_model_tag_preserved()
        test_fallback_opt_in_rotation_and_semantics()
        test_config_defaults_are_user_decision()
        test_core_tags_fallback_not_leaked()
        test_window_fx_default_off()
    finally:
        shutil.rmtree(_SCRATCH, ignore_errors=True)
    passed = sum(1 for r in _RESULTS if r["ok"])
    total = len(_RESULTS)
    print("-" * 82)
    if passed == total:
        print(f"action tags tests: ALL PASS（{total} 项）")
        return 0
    failed = [r["name"] for r in _RESULTS if not r["ok"]]
    print(f"action tags tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
