# -*- coding: utf-8 -*-
"""S3b「说」+ S7 语音卫生验收：**只读断言**（不联网、不出声、不碰 9880/DB/config）。

为什么单独一个文件
------------------
`tests/test_voice_gsv_s3b.py` 已覆盖 68 项功能回归；本文件只把 **S7 语音卫生验收**
（朗读轨收敛 / 文本轨保人设 / 单轨隔离 / 翻译层忠实）固化成可复跑的只读断言，
供 Lead 在改动 `host/voice/**`、`host/brain/postprocess.py`、`translate.py` 后快速复核。

判定口径（与 docs/acceptance-voice.md 一致）
-------------------------------------------
* 朗读轨（喂 TTS 的日语）过 :func:`host.voice.tts_text.normalize_for_tts`：
  句首填充词剥离 / 省略号每句≤1 / 重复假名结巴收敛 / 句尾「かも」每句≤1（不删光）/
  空结果兜底原文 / 幂等；
* 文本轨（聊天窗/气泡/DB）**不经过**朗读归一化（单轨隔离）：`host/brain/**`、`host/ui/**`
  不得引用 `normalize_for_tts`；全仓唯一调用点是 `host/voice/service_speak.py`；
* 文本轨自身只按 C 单轨做温和收敛（`host/brain/postprocess.py`：句首「那个…」独立句 /
  句中「那个，」去掉，保留「诶/欸」语气词）；
* 翻译层是**忠实翻译**（不再主动加结巴/省略号/句尾かも）。

跑法：``..\\.venv\\Scripts\\python.exe -X utf8 tests/test_voice_accept_s3b.py``
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_ROOT))

from host.brain import postprocess                      # noqa: E402
from host.voice import translate, tts_text              # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, got, want) -> bool:
    ok = got == want
    _RESULTS.append((ok, name, "" if ok else f"got={got!r} want={want!r}"))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"：got={got!r} want={want!r}"))
    return ok


def check_true(name: str, cond: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(cond), name, "" if cond else detail))
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"：{detail}"))
    return bool(cond)


def _source(rel: str) -> str:
    return (APP_ROOT / rel).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# A. 朗读轨：tts_text.normalize_for_tts 规则（S7 D-006g）
# --------------------------------------------------------------------------- #
def test_tts_track_rules() -> None:
    n = tts_text.normalize_for_tts
    check_true("朗读轨开关 ENABLED=True", tts_text.ENABLED is True and tts_text.is_enabled() is True)
    check("空文本 → 空", n(""), "")
    # 句首填充词逐轮剥离；正文「あの子/あの日」不误伤
    check("句首填充词剥离（あ、あの…）", n("あ、あの…浅仓さん、こんばんは…"), "浅仓さん、こんばんは……")
    check("填充词+省略号整段剥离", n("あのー……そうですね。"), "そうですね。")
    check("正文「あの子」不误伤", n("あの子は私の友達です。"), "あの子は私の友達です。")
    check("正文「あの日」不误伤", n("あの日のことは忘れない。"), "あの日のことは忘れない。")
    # 省略号：统一 + 每句最多 1 个
    check("省略号统一/每句≤1（同句两个→一个）", n("今日は……楽しかった……またね。"), "今日は……楽しかったまたね。")
    check("句首光秃秃省略号去掉", n("そうだね。……でも、大丈夫。"), "そうだね。でも、大丈夫。")
    check("「・・・」统一成「……」", n("そうだね・・・でも、大丈夫。"), "そうだね……でも、大丈夫。")
    # 结巴收敛
    check("重复假名结巴（じゅ…じゅ→じゅ）", n("あの、じゅ…じゅ、ごめん。"), "じゅ、ごめん。")
    check("连续重复音节（じゅじゅ→じゅ）", n("じゅじゅ、だいじょうぶ。"), "じゅ、だいじょうぶ。")
    check("正常词不动（そうそう）", n("そうそう、思い出した。"), "そうそう、思い出した。")
    # かも：每句 ≤1、不删光、正常语法不动
    check("句尾かも≤1（不删光）", n("明日は雨かも。"), "明日は雨かも。")
    check("同句第二个かも去掉", n("明日は雨かも、雪かも、どうしよう。"), "明日は雨かも、雪、どうしよう。")
    check("かもしれない不算口癖", n("明日は雨かもしれない。"), "明日は雨かもしれない。")
    # 兜底 + 幂等
    check("纯标点/只剩填充词 → 兜底原文（不吞句）", n("あの…"), "あの…")
    check("纯省略号兜底", n("……"), "……")
    sample = "あ、あの…じゅ…じゅ、明日は雨かも、雪かも……どうしよう。"
    check_true("归一化幂等", n(n(sample)) == n(sample), f"once={n(sample)!r}")


# --------------------------------------------------------------------------- #
# B. 单轨隔离：朗读归一化只作用于 TTS 文本（聊天文字/气泡/DB 不受影响）
# --------------------------------------------------------------------------- #
def test_single_track_isolation() -> None:
    import os

    host_py = []
    for dirpath, _dirnames, filenames in os.walk(APP_ROOT / "host"):
        for name in filenames:
            if name.endswith(".py"):
                host_py.append(Path(dirpath) / name)
    call_sites = []
    for path in host_py:
        if path.name in ("tts_text.py", "selfcheck_s3b.py"):
            continue                                   # 定义处 / 自证输出不算调用点
        text = path.read_text(encoding="utf-8")
        if "normalize_for_tts" in text:
            call_sites.append(path.relative_to(APP_ROOT).as_posix())
    check("全仓唯一调用点 = host/voice/service_speak.py", call_sites, ["host/voice/service_speak.py"])

    for sub in ("host/brain", "host/ui"):
        leaked = []
        for path in host_py:
            rel = path.relative_to(APP_ROOT).as_posix()
            if rel.startswith(sub) and "normalize_for_tts" in path.read_text(encoding="utf-8"):
                leaked.append(rel)
        check(f"{sub}/** 不引用朗读归一化（文本轨保人设）", leaked, [])
    check_true("host/pet 目录不引用朗读归一化",
               not any("normalize_for_tts" in p.read_text(encoding="utf-8")
                       for p in (APP_ROOT / "pet").rglob("*.py")))


def test_speak_pipeline_order() -> None:
    src = _source("host/voice/service_speak.py")
    order = [
        ("① policy", src.find("decision = self._evaluate_policy(text)")),
        ("② translate", src.find("japanese = await self._translate_step(decision.text)")),
        ("③ normalize", src.find("normalized = self._normalize_step(japanese)")),
        ("④ synth", src.find("wav = await self._synth(japanese, req, generation)")),
        ("⑤ play", src.find("await self._play(wav, japanese, req, generation)")),
    ]
    check_true("speak 管线顺序 ①检查→②翻译→③归一化→④合成→⑤播放",
               all(pos >= 0 for _n, pos in order)
               and [pos for _n, pos in order] == sorted(pos for _n, pos in order),
               str(order))
    check_true("③ 归一化只调 tts_text.normalize_for_tts",
               "tts_text.normalize_for_tts(japanese)" in src)
    check_true("hybrid 预取配置键仍在服务端读取（2 段/1500ms）",
               "hybrid_prefetch_segments" in src and "hybrid_prefetch_timeout_ms" in src)


# --------------------------------------------------------------------------- #
# C. 文本轨：C 单轨温和收敛（postprocess.clean_reply），人设/语气词保留
# --------------------------------------------------------------------------- #
def test_text_track_persona() -> None:
    clean = postprocess.clean_reply
    check("文本轨：句首「那个……」独立句去掉", clean("那个……我今天有点累。"), "我今天有点累。")
    check("文本轨：句中「。那个，」去掉（保留前标点）", clean("嗯、嗯……我在听。"), "嗯……我在听。")
    check("文本轨：「诶」保留（不算填充词）", clean("诶，真的吗？"), "诶，真的吗？")
    check("文本轨：「欸」保留", clean("欸？那个孩子是谁？"), "欸？那个孩子是谁？")
    check_true("文本轨：clean_reply 仍保留省略号（人设停顿不被删光）",
               "……" in clean("浅仓同学……晚上好……"))
    check_true("文本轨：_FILLER_ELLIPSIS_RE 规则仍在（防回退）",
               hasattr(postprocess, "_FILLER_ELLIPSIS_RE"))


# --------------------------------------------------------------------------- #
# D. 翻译层：忠实翻译（不主动制造口癖）
# --------------------------------------------------------------------------- #
def test_translate_prompt_faithful() -> None:
    prompt = str(translate.TRANSLATE_PROMPT)
    check_true("翻译提示词含「忠实翻译」导向", "忠实翻译" in prompt)
    check_true("翻译提示词禁止主动加结巴", "不得添加结巴" in prompt)
    check_true("翻译提示词禁止主动加句尾かも", "不得添加句尾" in prompt and "かも" in prompt)
    check_true("翻译提示词不再含旧的「用真白的口吻」主动加口癖指令",
               "用真白的口吻" not in prompt)
    check_true("翻译提示词要求保留原文称呼/完整翻译", "完整翻译" in prompt)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    print("S3b 说 + S7 语音卫生验收（只读断言；不联网/不出声/不碰 9880）")
    print("=" * 78)
    for fn in (test_tts_track_rules, test_single_track_isolation,
               test_speak_pipeline_order, test_text_track_persona,
               test_translate_prompt_faithful):
        fn()
    total = len(_RESULTS)
    passed = sum(1 for ok, _n, _d in _RESULTS if ok)
    print("-" * 78)
    if passed == total:
        print(f"voice accept tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _d in _RESULTS if not ok]
    print(f"voice accept tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
