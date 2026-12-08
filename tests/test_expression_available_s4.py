# -*- coding: utf-8 -*-
"""S4 动态表情过滤：候选 ∩ 当前模型实际可用表情（家族回退 / default / 空）。

背景（已核对）：``host/brain/emotion.py::_expressions_for`` 只返回**静态**候选，
候选表里没有的表情永远选不到；但不同模型包表情集不同：

* ``casual`` / ``casual_winter-2023`` 等 11 个（含 ``cry01``、``smile01``，**没有** ``cry03``）；
* ``live_event_345_sr``（以及 arbeit_2023 / dream_festival_5_ur / event_340_story_01 /
  live_event_340_ur）12 个 = 上面 11 个 + ``cry03``；
* 另有 ``live_sr_01`` / ``live_ssr_01`` / ``live_event_111_ssr`` 只有 10 个（没有 ``smile01``）。

本测试覆盖：
1. :func:`~host.brain.emotion.filter_available` 的语义（保序 / 去重 / 大小写 / ``.exp``）；
2. casual 11：happy 仍走 smile*，hurt 选 ``cry01``；
3. 345 的 12 个：静态候选里有 ``cry01`` 时仍优先 ``cry01``（``cry03`` 不抢）；
4. 「静态首选缺失、但 ``cry03`` 可用」→ 家族回退到 ``cry03``；
5. 可用集为空 → ``""``；只有 ``default`` → ``default``；
6. ``available_expressions=None`` 时与改动前逐字一致（回归）；
7. 硬约束：给了可用集就**绝不返回**不在里面的名字；``serious01`` 仍全局禁用。

跑法::

    .\\.venv\\Scripts\\python.exe tests/test_expression_available_s4.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.brain import emotion as emotion_mod                            # noqa: E402

E = emotion_mod

#: 真实模型 ``casual`` / ``casual_winter-2023`` 的 11 个表情（= ``MASHIRO_EXPRESSIONS``）。
CASUAL_11 = tuple(E.MASHIRO_EXPRESSIONS)

#: 真实模型 ``live_event_345_sr`` 的 12 个表情（11 个 + ``cry03``）。
LIVE_345_12 = tuple(sorted(set(CASUAL_11) | {"cry03"}))

#: 真实模型 ``live_sr_01`` / ``live_ssr_01`` 的 10 个表情（没有 ``smile01``）。
NO_SMILE01_10 = tuple(tag for tag in CASUAL_11 if tag != "smile01")


# --------------------------------------------------------------------------- #
# 1) filter_available：保序、去重、大小写 / .exp 不敏感
# --------------------------------------------------------------------------- #
def test_filter_available_semantics() -> None:
    assert len(CASUAL_11) == 11 and len(LIVE_345_12) == 12
    assert "cry03" not in CASUAL_11 and "cry03" in LIVE_345_12
    assert "smile01" not in NO_SMILE01_10 and len(NO_SMILE01_10) == 10

    # 保序 + 只保留可用
    assert E.filter_available(["cry01", "smile02", "nope99"], CASUAL_11) == ["cry01", "smile02"]
    assert E.filter_available(["smile02", "smile01"], CASUAL_11) == ["smile02", "smile01"]
    # 大小写 / .exp 不敏感；去重（规范名相同只留第一个）
    assert E.filter_available(["SMILE01.exp", "Smile02", "cry03"], CASUAL_11) == \
        ["smile01", "smile02"]
    assert E.filter_available(["smile01", "SMILE01", "smile01.exp"], CASUAL_11) == ["smile01"]
    # 345 的额外表情：cry03 只在 345 里可用
    assert E.filter_available(["cry03"], LIVE_345_12) == ["cry03"]
    assert E.filter_available(["cry03"], CASUAL_11) == []
    # 空输入 / 空可用集
    assert E.filter_available([], CASUAL_11) == []
    assert E.filter_available(["smile01"], []) == []
    # 返回的是 available 里的原名（模型里怎么写就怎么返回，pet 端 find_expression 可解析）
    assert E.filter_available(["smile01"], ["Smile01.exp"]) == ["Smile01.exp"]


# --------------------------------------------------------------------------- #
# 2) casual 的 11 个：happy 仍 smile*、hurt 选 cry01
# --------------------------------------------------------------------------- #
def test_casual_happy_stays_smile_and_hurt_cry01() -> None:
    available = list(CASUAL_11)
    # happy 的静态候选是 (smile02, smile01)，两个都在 casual 里 → 优先级原样保留
    assert E.behavior_for("happy")["expressions"] == ["smile02", "smile01"]
    assert E.filter_available(E.behavior_for("happy")["expressions"], available) == \
        ["smile02", "smile01"]
    # 动作搭配路径（bye01→smile01）也被可用集验过：仍是 smile*
    assert E.refine_for_display({"emotion": "happy"}, ["bye"], available)["expression_tags"] == \
        ["smile01"]
    # 无动作连续 6 轮：happy 若给表情，只能是 smile*（候选里没有 cry/sad）
    E.reset_display_rotation()
    for _ in range(6):
        tags = E.refine_for_display({"emotion": "happy"}, [], available)["expression_tags"]
        assert all(tag in available for tag in tags), tags
        assert all(tag.startswith("smile") for tag in tags), tags
    # hurt：静态首选 cry01 在 casual 里可用 → 仍 cry01（负面兜底路径是确定的）
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "hurt"}, [], available)["expression_tags"] == \
        ["cry01"]
    assert E.refine_for_display({"emotion": "hurt"}, ["uziuzi"], available)["expression_tags"] \
        == ["cry01"]
    # sad / angry / surprised 的负面兜底同样只在可用集里选
    assert E.refine_for_display({"emotion": "sad"}, ["uziuzi"], available)["expression_tags"] \
        == ["sad01"]
    assert E.refine_for_display({"emotion": "angry"}, ["uziuzi"], available)["expression_tags"] \
        == ["angry01"]
    assert E.refine_for_display(
        {"emotion": "surprised"}, ["uziuzi"], available)["expression_tags"] == ["surprised01"]


# --------------------------------------------------------------------------- #
# 3) live_event_345_sr 的 12 个：静态首选 cry01 仍优先（cry03 不抢）
# --------------------------------------------------------------------------- #
def test_live345_keeps_static_cry01() -> None:
    available = list(LIVE_345_12)
    assert E.filter_available(["cry01", "cry03"], available) == ["cry01", "cry03"]
    assert E.resolve_expression("cry01", available) == "cry01"
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "hurt"}, [], available)["expression_tags"] == \
        ["cry01"]
    assert E.refine_for_display({"emotion": "hurt"}, ["uziuzi"], available)["expression_tags"] \
        == ["cry01"]
    assert E.refine_for_display({"emotion": "sad"}, ["uziuzi"], available)["expression_tags"] \
        == ["sad01"]


# --------------------------------------------------------------------------- #
# 4) 「静态首选缺失、但 cry03 可用」→ 家族回退到 cry03
# --------------------------------------------------------------------------- #
def test_missing_preferred_falls_back_to_cry03() -> None:
    # 构造成「345 的 12 个里去掉 cry01」：有 cry03，没有 cry01
    available = [tag for tag in LIVE_345_12 if tag != "cry01"]
    assert "cry03" in available and "cry01" not in available
    # filter_available 只做交集（不会凭空造 cry03）；家族回退是 resolve_expression 的职责
    assert E.filter_available(["cry01"], available) == []
    assert E.resolve_expression("cry01", available) == "cry03"
    # 走 refine：负面兜底路径（动作无搭配）确定 → cry01 缺失 → 家族 cry03
    assert E.refine_for_display(
        {"emotion": "hurt"}, ["uziuzi"], available)["expression_tags"] == ["cry03"]
    # 走 refine：无动作第一轮同样先把候选 cry01 解析成 cry03
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "hurt"}, [], available)["expression_tags"] == \
        ["cry03"]
    # sad 的候选 (sad01, cry01) 里 cry01 缺失也不影响 sad01 的优先级
    assert E.refine_for_display({"emotion": "sad"}, ["uziuzi"], available)["expression_tags"] \
        == ["sad01"]


# --------------------------------------------------------------------------- #
# 5) 家族回退的其余三组：smile / sad / serious
# --------------------------------------------------------------------------- #
def test_family_fallback_mapping() -> None:
    # 真实模型 live_sr_01 没有 smile01：smile01 → 家族 smile02
    assert E.resolve_expression("smile01", NO_SMILE01_10) == "smile02"
    # 反向：smile03 缺失、只有 smile01
    assert E.resolve_expression("smile03", ["smile01"]) == "smile01"
    # sad02 ↔ sad01
    assert E.resolve_expression("sad02", ["sad01", "default"]) == "sad01"
    assert E.resolve_expression("sad01", ["sad02"]) == "sad02"
    # serious02 ↔ serious01，但 serious01 全局禁用 → 走 default，不许借家族放回来
    assert E.resolve_expression("serious02", ["serious01", "default"]) == "default"
    assert E.resolve_expression("serious02", ["serious01"]) == ""
    # 家族也没有 → default → ""
    assert E.resolve_expression("kime01", ["default"]) == "default"
    assert E.resolve_expression("kime01", ["smile01"]) == ""
    # 真实场景：soft 走 nf03 的搭配 smile01，模型没有 smile01 → 家族 smile02
    E.reset_display_rotation()
    seen = []
    for _ in range(6):
        seen.extend(E.refine_for_display(
            {"emotion": "soft"}, [], list(NO_SMILE01_10))["expression_tags"])
    assert seen, "soft 在缺 smile01 的模型上应有家族回退"
    assert "smile01" not in seen, seen
    assert all(tag.startswith("smile") for tag in seen), seen


# --------------------------------------------------------------------------- #
# 6) 可用集为空 → ""；只有 default → default
# --------------------------------------------------------------------------- #
def test_empty_and_default_only() -> None:
    E.reset_display_rotation()
    # 空可用集：一个表情都不给（不是 default，也不是原候选）
    assert E.refine_for_display({"emotion": "calm"}, [], [])["expression_tags"] == []
    assert E.refine_for_display({"emotion": "happy"}, ["bye"], [])["expression_tags"] == []
    assert E.refine_for_display({"emotion": "angry"}, ["uziuzi"], [])["expression_tags"] == []
    assert E.resolve_expression("smile02", []) == ""
    assert E.filter_available(["smile02"], []) == []
    # 只有 default：所有候选都回退到 default
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "calm"}, [], ["default"])["expression_tags"] == \
        ["default"]
    assert E.refine_for_display({"emotion": "happy"}, ["bye"], ["default"])["expression_tags"] \
        == ["default"]
    assert E.resolve_expression("smile02", ["default"]) == "default"
    assert E.resolve_expression("cry03", ["default"]) == "default"
    # 有真实表情时不拿 default 参与轮换（calm: smile01 缺失/idle01 可用 → 只轮 idle01）
    E.reset_display_rotation()
    for _ in range(3):
        assert E.refine_for_display(
            {"emotion": "calm"}, [], ["default", "idle01"])["expression_tags"] == ["idle01"]


# --------------------------------------------------------------------------- #
# 7) serious01 仍全局禁用（不会因为 available 又放回来）
# --------------------------------------------------------------------------- #
def test_serious01_stays_banned() -> None:
    assert E.EXPRESSION_BANNED == ("serious01",)
    assert E.resolve_expression("serious01", ["serious01"]) == ""
    assert E.resolve_expression("serious01", ["serious01", "default"]) == "default"
    # 禁用候选不借家族绕路：serious02 也不会顶上来
    assert E.resolve_expression("serious01", ["serious01", "serious02"]) == ""
    # 模型只有 serious01 时：emo（哪怕负面）也不许出 serious01
    available = ["serious01", "default"]
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "calm"}, [], available)["expression_tags"] != \
        ["serious01"]
    for emotion in E.NEGATIVE_EMOTIONS:
        tags = E.refine_for_display({"emotion": emotion}, ["uziuzi"], available)[
            "expression_tags"]
        assert "serious01" not in tags, (emotion, tags)
        assert all(tag in available for tag in tags), (emotion, tags)


# --------------------------------------------------------------------------- #
# 8) 硬约束：给了可用集，expression_tags / resolve 结果绝不在集外
# --------------------------------------------------------------------------- #
def test_never_returns_unavailable() -> None:
    available_sets = (
        list(CASUAL_11),
        list(LIVE_345_12),
        list(NO_SMILE01_10),
        ["default"],
        [],
        ["Smile01.exp", "cry03"],
    )
    for available in available_sets:
        for name in E.EMOTIONS:
            for acts in ([], ["uziuzi"], ["bye"], ["smile01"]):
                E.reset_display_rotation()
                tags = E.refine_for_display(
                    {"emotion": name}, list(acts), list(available))["expression_tags"]
                assert isinstance(tags, list), (name, acts, tags)
                for tag in tags:
                    assert tag in available, (name, acts, available, tag)
    # 单候选解析同样不许越界
    probes = tuple(E.MASHIRO_EXPRESSIONS) + ("cry03", "sad02", "serious02", "nope99")
    for available in available_sets:
        for raw in probes:
            got = E.resolve_expression(raw, list(available))
            assert got == "" or got in available, (raw, available, got)


# --------------------------------------------------------------------------- #
# 9) 回归：available_expressions=None 时与改动前逐字一致
# --------------------------------------------------------------------------- #
def test_none_keeps_legacy_behavior() -> None:
    # 契约 / 静态候选 / infer 的表达式字段都**没有**动
    assert E.behavior_for("happy")["expressions"] == ["smile02", "smile01"]
    assert E.behavior_for("calm")["expressions"] == ["smile01", "idle01"]
    assert E.infer_emotion("嗯。", ["smile"])["expression_tags"] == ["smile02", "smile01"]
    assert E.infer_emotion("嗯。", [])["expression_tags"] == ["smile01", "idle01"]

    # 改动前的确定序列（轮换 + 动作搭配 + 负面兜底）
    E.reset_display_rotation()
    assert E.refine_for_display(E.behavior_for("calm"), [])["expression_tags"] == ["smile01"]
    assert E.refine_for_display(E.behavior_for("calm"), [])["expression_tags"] == ["idle01"]
    E.reset_display_rotation()
    assert E.refine_for_display(E.behavior_for("happy"), [])["expression_tags"] == []
    assert E.refine_for_display(E.behavior_for("happy"), [])["expression_tags"] == []
    assert E.refine_for_display(E.behavior_for("happy"), [])["expression_tags"] == ["smile01"]
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "hurt"}, ["uziuzi"])["expression_tags"] == ["cry01"]
    assert E.refine_for_display({"emotion": "happy"}, ["uziuzi"])["expression_tags"] == []
    assert E.refine_for_display({"emotion": "happy"}, ["bye"])["expression_tags"] == ["smile01"]
    assert E.refine_for_display({"emotion": "happy"}, ["smile01"])["expression_tags"] == []
    assert E.refine_for_display({"emotion": "angry"}, ["uziuzi"])["expression_tags"] == \
        ["angry01"]
    assert E.refine_for_display({"emotion": "sad"}, ["uziuzi"])["expression_tags"] == ["sad01"]
    assert E.refine_for_display({"emotion": "sad"}, ["nf"])["expression_tags"] == ["smile01"]

    # 传 None 与不传第三个参数：逐字段完全一致（含轮换状态推进）
    for name in E.EMOTIONS:
        for acts in ([], ["uziuzi"], ["bye"], ["smile01"]):
            E.reset_display_rotation()
            two = E.refine_for_display(E.behavior_for(name), list(acts))
            E.reset_display_rotation()
            three = E.refine_for_display(E.behavior_for(name), list(acts), None)
            assert two == three, (name, acts, two, three)

    # None = 不做任何过滤：即使模型（假想）没有 cry01，也照旧交给 pet 端解析
    E.reset_display_rotation()
    assert E.refine_for_display({"emotion": "hurt"}, ["uziuzi"], None)["expression_tags"] == \
        ["cry01"]
    assert E.resolve_expression("cry01", None) == "cry01"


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
    print("expression available tests:", "ALL PASS" if not failed else "%d FAILED" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
