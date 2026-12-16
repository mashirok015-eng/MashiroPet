# -*- coding: utf-8 -*-
"""S3b「说」单测（不依赖 pytest；也可被 pytest 收集）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests\\test_voice_gsv_s3b.py

覆盖：分句 / 朗读归一化空实现 / 三道检查顺序 / viseme 规则 /
GSV 20 参数与探针缓存与三种错 / 翻译清洗 / 播放口型时基与打断 / 设备重试 /
``TtsBackend`` 冻结签名 / ``pet.lip`` 契约。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import io
import json
import logging
import os
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import numpy as np                                                   # noqa: E402
import soundfile as sf                                               # noqa: E402

from shared import contracts                                         # noqa: E402
from shared.events import LipFrame, SpeakEnd, SpeakRequest, SpeakStart  # noqa: E402
from host.voice import gsv as gsv_mod                                # noqa: E402
from host.voice import player as player_mod                          # noqa: E402
from host.voice import service_speak                                 # noqa: E402
from host.voice import splitter, translate, tts_text, viseme         # noqa: E402
from host.voice.policy import THREE_CHECKS, VoicePolicy              # noqa: E402
from host.voice.service import TtsBackend                            # noqa: E402
from host.voice.selfcheck_s3b import (                               # noqa: E402
    FakeCfg,
    FakeGsvServer,
    FakeTranslator,
    RecordingListener,
    fake_profile,
    make_fake_backend,
    make_fake_client,
    make_player,
)

RATE = 48000


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def make_wav(parts: list[tuple[str, float]], *, rate: int = RATE) -> bytes:
    chunks: list[np.ndarray] = []
    for kind, seconds in parts:
        n = max(0, int(round(seconds * rate)))
        if kind == "tone":
            t = np.arange(n, dtype=np.float32) / float(rate)
            chunks.append((0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32))
        else:
            chunks.append(np.zeros(n, dtype=np.float32))
    audio = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, audio, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def run(coro):
    return asyncio.run(coro)


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.005) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


# --------------------------------------------------------------------------- #
# 分句器
# --------------------------------------------------------------------------- #
def test_splitter_signature_matches_s4() -> None:
    """S4 的 brain/ports.py 按这个签名 re-export：split_sentences(text, *, max_chars, min_chars)。"""
    sig = inspect.signature(splitter.split_sentences)
    assert list(sig.parameters) == ["text", "max_chars", "min_chars", "max_chars_ja"], list(sig.parameters)
    assert isinstance(splitter.split_sentences("今天也辛苦了。"), list)
    assert splitter.split_sentences("") == []
    assert splitter.split_sentences("   ") == []


def test_splitter_splits_on_terminators_and_keeps_punctuation() -> None:
    sentences = splitter.split_sentences("今日は疲れたね。ゆっくり休もう……！？あと、明日は早いから。")
    assert len(sentences) == 3, sentences
    assert sentences[0].endswith("。")
    assert "……" in sentences[1] or "！？" in sentences[1]
    assert all(s.strip() for s in sentences)


def test_splitter_limits_zh_30_ja_25() -> None:
    zh = "今天" * 40                                         # 80 个汉字 → 中文 30 上限
    ja = "あ" * 60                                           # 60 假名 → 日语 25 上限
    zh_sentences = splitter.split_sentences(zh)
    ja_sentences = splitter.split_sentences(ja)
    assert all(len(s) <= splitter.MAX_SENTENCE_CHARS for s in zh_sentences), [len(s) for s in zh_sentences]
    assert all(len(s) <= splitter.MAX_SENTENCE_CHARS_JA for s in ja_sentences), [len(s) for s in ja_sentences]
    assert "".join(zh_sentences).replace(" ", "") == zh
    assert "".join(ja_sentences).replace(" ", "") == ja


def test_splitter_merges_short_pieces() -> None:
    sentences = splitter.split_sentences("嗯。今天也辛苦了。")
    assert sentences == ["嗯。今天也辛苦了。"], sentences
    assert all(len(s) >= 1 for s in sentences)


# --------------------------------------------------------------------------- #
# 朗读归一化（S7：fillers / ellipsis / stutter / kamo / fallback）
# --------------------------------------------------------------------------- #
def test_tts_text_switch_and_leading_fillers() -> None:
    """S7 打开开关：句首填充词**反复**剥离；关掉开关则原样返回。"""
    assert tts_text.ENABLED is True
    assert tts_text.is_enabled() is True
    assert tts_text.normalize_for_tts("") == ""
    assert tts_text.normalize_for_tts("  あの…  ") == "あの…"          # 只剥空白（开关关闭语义）
    assert tts_text.normalize_for_tts("  あの…  ", enabled=False) == "あの…"
    # 真机日志原样：翻译层加的「あ、あの…」「あの…」逐轮剥掉
    assert tts_text.normalize_for_tts("あ、あの…用户さん、こんばんは…") == "用户さん、こんばんは……"
    assert tts_text.normalize_for_tts("あのー……そうですね。") == "そうですね。"
    assert tts_text.normalize_for_tts("えっと、今日はありがとう。") == "今日はありがとう。"
    assert tts_text.normalize_for_tts("あの、じゅ…じゅ、ごめん。") == "じゅ、ごめん。"
    # 不误伤正文：填充词后面不是标点/省略号 → 不动
    assert tts_text.normalize_for_tts("あの子は私の友達です。") == "あの子は私の友達です。"
    assert tts_text.normalize_for_tts("あの日のことは忘れない。") == "あの日のことは忘れない。"


def test_tts_text_ellipsis_and_stutter() -> None:
    """省略号：统一写法和每句上限 1；重复假名结巴收敛；正常词不动。"""
    assert tts_text.normalize_for_tts("今日は……楽しかった……またね。") == "今日は……楽しかったまたね。"
    assert tts_text.normalize_for_tts("そうだね。……でも、大丈夫。") == "そうだね。でも、大丈夫。"
    assert tts_text.normalize_for_tts("そうだね・・・でも、大丈夫。") == "そうだね……でも、大丈夫。"
    assert tts_text.normalize_for_tts("じゅじゅ、だいじょうぶ。") == "じゅ、だいじょうぶ。"
    # 正常词/语气词不误伤（同假名但非結巴音节：「いい」「そうそう」「ねえ」）
    assert tts_text.normalize_for_tts("今日はいい天気ですね。") == "今日はいい天気ですね。"
    assert tts_text.normalize_for_tts("そうそう、思い出した。") == "そうそう、思い出した。"
    assert tts_text.normalize_for_tts("ねえ、聞いてる？") == "ねえ、聞いてる？"


def test_tts_text_kamo_cap_and_fallback() -> None:
    """かも：同句最多 1 次（不删光；かもしれない不算口癖）；空结果兜底原文。"""
    assert tts_text.normalize_for_tts("明日は雨かも。") == "明日は雨かも。"          # 保留辨识度
    assert tts_text.normalize_for_tts("明日は雨かも、雪かも、どうしよう。") == \
        "明日は雨かも、雪、どうしよう。"
    assert tts_text.normalize_for_tts("明日は雨かもしれない。") == "明日は雨かもしれない。"
    # 兜底：规则后为空/只剩标点 → 返回原文（绝不把整句吞掉）
    assert tts_text.normalize_for_tts("あの…") == "あの…"
    assert tts_text.normalize_for_tts("……") == "……"
    # 规则幂等（同一段再跑不再变化）
    sample = "あ、あの…じゅ…じゅ、明日は雨かも、雪かも…"
    once = tts_text.normalize_for_tts(sample)
    assert tts_text.normalize_for_tts(once) == once, (sample, once)


# --------------------------------------------------------------------------- #
# 三道检查
# --------------------------------------------------------------------------- #
def test_policy_three_checks_order_constant() -> None:
    assert THREE_CHECKS == ("should_speak", "service_available", "text_enough")


def test_policy_check1_skips_before_probe_and_translate() -> None:
    calls: list[str] = []

    def probe() -> bool:
        calls.append("probe")
        return True

    policy = VoicePolicy()
    decision = policy.evaluate("……嗯。我在。", probe=probe)
    assert decision.should_speak is False
    assert decision.stage == "check1"
    assert calls == [], f"check1 就该跳过，探针不该被调用：{calls}"
    assert [name for name, _, _ in decision.trace] == ["should_speak"]


def test_policy_check2_service_down() -> None:
    policy = VoicePolicy()
    decision = policy.evaluate("今天也辛苦了，早点休息吧。", probe=lambda: False)
    assert decision.should_speak is False and decision.stage == "check2"
    assert [name for name, _, _ in decision.trace] == ["should_speak", "service_available"]


def test_policy_check3_too_short() -> None:
    policy = VoicePolicy()
    decision = policy.evaluate("好的。", probe=lambda: True)
    assert decision.should_speak is False and decision.stage == "check3"
    assert decision.speakable_chars < 4
    assert [name for name, _, _ in decision.trace] == list(THREE_CHECKS)


def test_policy_normal_passes_all_three() -> None:
    policy = VoicePolicy()
    decision = policy.evaluate("今天也辛苦了，早点休息吧。", probe=lambda: True)
    assert decision.should_speak is True and decision.stage == "ok"
    assert [name for name, ok, _ in decision.trace] == list(THREE_CHECKS)
    assert all(ok for _, ok, _ in decision.trace)


def test_policy_fixed_short_phrases_never_voiced() -> None:
    policy = VoicePolicy()
    for text in ("……嗯。我在。", "嗯。", "我在。", "…………", "嗯，我在的。"):
        decision = policy.evaluate(text, probe=lambda: True)
        assert decision.should_speak is False, text


def test_policy_extra_skip_phrases() -> None:
    policy = VoicePolicy(extra_skip_phrases=("今天的天气真不错",))
    decision = policy.evaluate("今天的天气真不错", probe=lambda: True)
    assert decision.should_speak is False and decision.stage == "check1"


# --------------------------------------------------------------------------- #
# viseme（**移植自 BandoriPet tts_manager.py**；测试锁定权威表/算法，不许自己设计）
# --------------------------------------------------------------------------- #
def test_viseme_poses_match_bandoripet_table() -> None:
    """移植清单：``_VISEME_POSES``（tts_manager.py:257）逐字一致。"""
    assert viseme.VISEME_TARGETS == {
        "aa": (0.55, 0.0),
        "ow": (0.34, -0.72),
        "iy": (0.28, 0.82),
        "uw": (0.22, -1.0),
        "mbp": (0.0, 0.0),
        "fv": (0.18, 0.32),
        "neutral": (0.24, 0.0),
    }
    assert viseme.VISEME_FORMS["iy"] > 0 > viseme.VISEME_FORMS["uw"]
    assert viseme.FPS == 1000.0 / 33.0                     # 原 QTimer 33 ms


def test_viseme_text_mapping_ported() -> None:
    """``_estimate_viseme_units`` / ``_estimate_kana_visemes`` / ``_estimate_latin_word_visemes``。"""
    assert viseme.estimate_viseme_units("あいうえお") == ["aa", "iy", "uw", "neutral", "ow"]
    assert viseme.estimate_viseme_units("まみむめも") == ["mbp"] * 5
    assert viseme.estimate_viseme_units("ふ") == ["fv"]
    assert viseme.estimate_viseme_units("、") == ["mbp"]            # 标点 → mbp（原表）
    assert viseme.estimate_viseme_units("漢字") == ["neutral", "neutral"]
    assert viseme.estimate_viseme_units("漢字", "chinese") == ["aa", "aa"]
    assert viseme.estimate_viseme_units("") == []
    assert viseme.latin_word_visemes("hello") == ["aa", "aa", "neutral", "neutral", "ow"]
    assert viseme.kana_visemes("アイウ") == ["aa", "iy", "uw"]
    assert viseme.estimate_units_per_second("japanese") == 8.0
    assert viseme.estimate_units_per_second("english") == 10.0
    assert viseme.estimate_units_per_second("") == 7.0


def test_viseme_allocate_chunk_visemes_ported() -> None:
    """``_allocate_chunk_visemes``：每块 → [(end_frame, open, form)]，末项收在 frame_count。"""
    allocated = viseme.allocate_visemes("あいうえお", RATE, RATE, "japanese")   # 1.0s ×8 单元
    assert [entry[0] for entry in allocated] == [9600, 19200, 28800, 38400, 48000]
    assert [(round(o, 2), round(f, 2)) for _, o, f in allocated] == [
        (0.55, 0.0), (0.28, 0.82), (0.22, -1.0), (0.24, 0.0), (0.34, -0.72),
    ]
    # 文本为空 → 单条 neutral（原实现：raw_units 为空补 "neutral"）
    empty = viseme.allocate_visemes("", 1200, RATE, "")
    assert empty == [(1200, 0.24, 0.0)]


def test_viseme_emit_level_peak_hold_ported() -> None:
    """原 ``_emit_level``（:892）：抬升即时、每 33 ms ×0.55、不瞬间归零。"""
    state = viseme.LipSyncState()
    state.begin_chunk(RATE, RATE, "", "")                  # 1s 音频、无文本
    loud = (0.25 * np.sin(2 * np.pi * 220 * np.arange(int(RATE * 0.02)) / RATE)).astype(np.float32)
    silent = np.zeros(int(RATE * 0.1), dtype=np.float32)
    state.feed_audio(loud)
    frames = [state.emit_level()]                          # 抬升：level ≈0.55 → mouth_open .495
    for _ in range(7):
        state.feed_audio(silent)
        frames.append(state.emit_level())
    opens = [frame.mouth_open for frame in frames]
    assert opens[0] > 0.45, opens
    assert opens[1] > 0.2, f"没有 peak-hold（瞬间归零）：{opens}"
    assert abs(opens[1] / opens[0] - 0.55) < 0.02, opens[:3]      # 每帧 ×0.55
    assert all(b <= a + 1e-9 for a, b in zip(opens, opens[1:])), opens
    assert opens[-1] < 0.02, f"静音后没有衰减到收尾阈值：{opens}"
    assert frames[0].level > 0.4                                # level 本身也抬升即时


def test_viseme_closed_mbp_small_but_not_constant() -> None:
    """闭口音（原 ``_emit_level``）：``min(level*0.2, 0.04)`` —— **随音量微动、非恒零**。"""
    state = viseme.LipSyncState()
    state.begin_chunk(RATE, RATE, "ま", "japanese")
    loud = (0.25 * np.sin(2 * np.pi * 220 * np.arange(int(RATE * 0.02)) / RATE)).astype(np.float32)
    silent = np.zeros(int(RATE * 0.1), dtype=np.float32)
    state.feed_audio(loud)
    poses = [state.emit_level()]
    for _ in range(5):
        state.feed_audio(silent)
        poses.append(state.emit_level())
    opens = [pose.mouth_open for pose in poses]
    assert max(opens) <= 0.04, opens
    assert all(pose.mouth_form == 0.0 for pose in poses), "闭口音 form 必须 0"
    positives = [value for value in opens if value > 0.0]
    assert len({round(value, 5) for value in positives}) >= 2, f"闭口音恒为常数：{opens}"


def test_viseme_text_fallback_neutral_from_audio() -> None:
    """viseme 队列空/未就绪 → neutral=(0.24,0.0)；mouth_open 仍由音频驱动、form=0。"""
    state = viseme.LipSyncState()
    state.begin_chunk(RATE, RATE, "", "")                  # 无文本 = viseme 队列空
    loud = np.full(int(RATE * 0.03), 0.2, dtype=np.float32)
    state.feed_audio(loud)
    pose = state.emit_level()
    assert pose.mouth_open > 0.1, pose
    assert pose.mouth_form == 0.0, pose
    assert viseme.VISEME_TARGETS["neutral"] == (0.24, 0.0)


def test_viseme_stop_condition_ported() -> None:
    """原收尾判定：音频送完 + level < 0.01 → 允许发 (0.0, 0.0) 收尾。"""
    state = viseme.LipSyncState()
    state.begin_chunk(1200, RATE, "", "")
    state.feed_audio(np.full(1200, 0.2, dtype=np.float32))
    assert state.chunk_done is True
    poses = [state.emit_level() for _ in range(8)]
    assert poses[-1].level < 0.01, [round(p.level, 4) for p in poses]
    assert poses[-1].mouth_open <= 0.02, poses[-1]


# --------------------------------------------------------------------------- #
# GSV 客户端（假服务）
# --------------------------------------------------------------------------- #
def test_gsv_payload_has_20_params_incl_list_aux() -> None:
    profile = gsv_mod.load_voice_profile()
    payload = profile.tts_payload("あ、あの…", speed=1.0)
    assert len(payload) == 20 and len(gsv_mod.TTS_PARAM_KEYS) == 20
    assert tuple(payload) == gsv_mod.TTS_PARAM_KEYS
    assert payload["text"] == "あ、あの…"
    assert payload["text_lang"] == "ja" and payload["media_type"] == "wav"
    # 真机 api_v2 的 pydantic 模型要求 list（传 None 直接 400，实测踩过）
    assert isinstance(payload["aux_ref_audio_paths"], list)
    assert payload["ref_audio_path"].endswith(".mp3")
    assert payload["prompt_text"] == profile.prompt_text


def test_gsv_speed_clamped_to_architecture_range() -> None:
    profile = gsv_mod.load_voice_profile()
    assert profile.tts_payload("あ", speed=0.1)["speed_factor"] == 0.9
    assert profile.tts_payload("あ", speed=2.0)["speed_factor"] == 1.1
    assert profile.tts_payload("あ", speed=1.0)["speed_factor"] == 1.0


def test_gsv_tts_posts_20_params_and_returns_wav() -> None:
    with FakeGsvServer(mode="ok") as fake:
        client = make_fake_client(fake)
        wav = client.tts("テスト", speed=1.05)
        client.close()
        assert wav[:4] == b"RIFF"
        payload = fake.tts_payloads[-1]
        assert len(payload) == 20, len(payload)
        assert payload["text"] == "テスト"
        assert payload["speed_factor"] == 1.05


def test_gsv_probe_cache_30s() -> None:
    now = [1000.0]

    def clock() -> float:
        return now[0]

    with FakeGsvServer(mode="ok") as fake:
        client = gsv_mod.GsvClient(
            profile=fake_profile(fake.base_url), timeout_s=10.0,
            probe_cache_s=30.0, clock=clock,
        )
        first = client.probe(deep=True)
        count_after_first = fake.tts_count()
        second = client.probe(deep=True)                  # 30 s 内 → 命中缓存
        count_after_second = fake.tts_count()
        now[0] += 31.0
        third = client.probe(deep=True)                   # 过期 → 重探
        count_after_third = fake.tts_count()
        client.close()
    assert first.ok and second.ok and third.ok
    assert count_after_first == 1
    assert count_after_second == 1, "30 s 内的探针不该再合成"
    assert count_after_third == 2, "过期后应重新探"


def test_gsv_probe_reports_three_specific_errors() -> None:
    # ① 服务未起
    down = gsv_mod.GsvClient(profile=fake_profile("http://127.0.0.1:1"), timeout_s=2.0,
                             probe_cache_s=0.0)
    assert down.probe(deep=False).kind == "service_down"
    down.close()
    # ② 权重未设（服务端报错）
    with FakeGsvServer(mode="weights_error") as fake:
        client = make_fake_client(fake)
        assert client.probe(deep=True).kind == "weights_unset"
        client.close()
    # ③ 参考音频缺失（本地文件不存在）
    with FakeGsvServer(mode="ok") as fake:
        client = make_fake_client(fake, ref_missing=True)
        assert client.probe(deep=False).kind == "ref_audio_missing"
        client.close()
    # ④ 权重文件缺失也能本地先报出来
    with FakeGsvServer(mode="ok") as fake:
        client = make_fake_client(fake, weights_missing=True)
        assert client.probe(deep=False).kind == "weights_unset"
        client.close()


def test_gsv_close_active_idempotent_when_idle() -> None:
    with FakeGsvServer(mode="ok") as fake:
        client = make_fake_client(fake)
        assert client.close_active() is False
        assert client.close_active() is False
        client.close()


def test_gsv_close_active_unblocks_streaming_read() -> None:
    """打断时 HTTP 不能挂死：close_active 要立刻解阻塞读线程（并 close 响应）。"""
    with FakeGsvServer(mode="slow", pattern=(("tone", 10.0),), chunk_delay_s=0.05) as fake:
        client = make_fake_client(fake)
        outcome: dict[str, object] = {}

        def worker() -> None:
            try:
                client.tts("あ" * 20)
                outcome["result"] = "wav"
            except gsv_mod.GsvAborted as exc:
                outcome["result"] = f"aborted: {exc}"
            except BaseException as exc:                  # noqa: BLE001
                outcome["result"] = f"error: {exc!r}"

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        assert fake.first_chunk_sent.wait(5.0)
        assert wait_until(lambda: client._active_response is not None, timeout=2.0), \
            "客户端还没拿到响应对象"
        started = time.perf_counter()
        assert client.close_active() is True
        close_ms = (time.perf_counter() - started) * 1000.0
        thread.join(2.0)
        assert not thread.is_alive(), "读线程没有被解阻塞"
        assert close_ms < 300.0, f"close_active 卡了 {close_ms:.0f} ms"
        assert str(outcome.get("result", "")).startswith("aborted"), outcome
        assert wait_until(lambda: fake.closed_early, timeout=2.0), "假服务端没看到断连"
        client.close()


# --------------------------------------------------------------------------- #
# 翻译
# --------------------------------------------------------------------------- #
def test_translate_needs_translation() -> None:
    assert translate.needs_translation("今天也辛苦了。") is True
    assert translate.needs_translation("你") is True
    assert translate.needs_translation("あ、あの…") is False       # 已是日语
    assert translate.needs_translation("今天も辛苦了…") is False    # 有假名 → 日语
    assert translate.needs_translation("hello") is False
    assert translate.needs_translation("") is False


def test_translate_clean_translation() -> None:
    assert translate.clean_translation('「あ、あの…」') == "あ、あの…"
    assert translate.clean_translation("翻译：あ、あの…") == "あ、あの…"
    assert translate.clean_translation("```\n日语：あの…\n```") == "あの…"
    assert translate.clean_translation("あの…\n\nきょうは。") == "あの…きょうは。"
    assert translate.clean_translation("   ") == ""
    assert "翻译" not in translate.clean_translation("翻译：あの…")


def test_translate_prompt_is_faithful_not_persona_filler() -> None:
    """S7 核心修复：提示词**不许主动要求**加结巴/省略号/句尾かも（真机根因）。"""
    prompt = translate.TRANSLATE_PROMPT
    # 旧的「主动加口癖」指令必须消失（真机日志里每句都被加了）：
    # 原文是「3. 用真白的口吻：结巴「あ、あの…」、惊呼「えっ…！？」、省略号「……」、句尾「…かも」。」
    assert "用真白的口吻" not in prompt
    assert "惊呼「えっ…！？」" not in prompt
    assert "省略号「……」、句尾「…かも」" not in prompt
    # 改成忠实翻译导向，且点名字面禁止项
    assert "忠实翻译" in prompt
    assert "不得自行添加" in prompt
    for verboten in ("结巴", "填充词", "あ、あの…", "えっと", "かも", "……"):
        assert verboten in prompt, verboten
    # 原有要求保留：完整翻译 / 只输出日语 / 自然口语（别用完整です・ます腔）/ 称呼读法
    assert "完整翻译" in prompt and "只输出日语" in prompt
    assert "です・ます" in prompt
    assert "同学→さん" in prompt and "筑紫→つくし" in prompt


class _LogCapture(logging.Handler):
    """收集指定 logger 的日志记录（断言 WARNING 用，不依赖 pytest 的 caplog）。"""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def messages(self) -> str:
        return " | ".join(record.getMessage() for record in self.records)


class _FakeChatHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:                  # noqa: D401,ANN002
        return

    def do_POST(self) -> None:                             # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {}
        server = self.server
        server.requests.append(payload)                    # type: ignore[attr-defined]
        status, response = server.next_response()          # type: ignore[attr-defined]
        data = json.dumps(response, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _FakeChatServer(ThreadingHTTPServer):
    """假 OpenAI 兼容服务：``responses`` 按顺序回放（支持 status/body 故障注入）。"""

    daemon_threads = True
    allow_reuse_address = True

    DEFAULT_RESPONSE: dict = {
        "choices": [{"message": {"content": "「あ、あの……きょうは、たのしかったです」"},
                     "finish_reason": "stop"}],
        "usage": {"completion_tokens": 18},
    }

    def __init__(self, responses: list[dict] | None = None) -> None:
        super().__init__(("127.0.0.1", 0), _FakeChatHandler)
        self.responses: list[dict] = list(responses or [])
        self.requests: list[dict] = []
        self._thread: threading.Thread | None = None

    def next_response(self) -> tuple[int, dict]:
        spec = self.responses.pop(0) if self.responses else dict(self.DEFAULT_RESPONSE)
        status = int(spec.get("status", 200))
        response = spec.get("body", spec)
        return status, response

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"

    def __enter__(self) -> "_FakeChatServer":
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.shutdown()
        self.server_close()


def test_translate_aux_client_request_shape_and_cleaning() -> None:
    with _FakeChatServer() as server:
        translator = translate.AuxLlmTranslator(
            base_url=server.base_url, api_key="test-key", model="fake-model", env={},
        )
        assert translator.available is True
        out = translate.translate_text(translator, "今天也辛苦了。")
        assert out == "あ、あの……きょうは、たのしかったです"
        request = server.requests[-1]
        assert request["model"] == "fake-model"
        assert request["stream"] is False
        assert translate.TRANSLATE_PROMPT in request["messages"][0]["content"]
        assert request["messages"][1]["content"] == "今天也辛苦了。"
        translator.close()


def test_translate_unavailable_raises_without_request() -> None:
    translator = translate.AuxLlmTranslator(base_url="", model="", env={}, cfg=_NoCfg())
    assert translator.available is False
    try:
        translate.translate_text(translator, "今天也辛苦了。")
    except translate.TranslateError as exc:
        assert "翻译不可用" in str(exc) or "未配置" in str(exc)
    else:
        raise AssertionError("翻译器不可用时应抛 TranslateError")


# --------------------------------------------------------------------------- #
# 翻译 · 空译文缺陷修复（reasoning 吃光 max_tokens / thinking 字段被网关 400）
# --------------------------------------------------------------------------- #
def test_translate_empty_content_with_reasoning_retries_and_succeeds() -> None:
    """只返回 reasoning（content=''）→ 必须自动重试（关思考 + 2000 tokens）并最终成功。"""
    responses = [
        {"body": {
            "choices": [{"message": {"content": "", "reasoning_content": "思考很久很久……"},
                         "finish_reason": "length", "index": 0}],
            "usage": {"completion_tokens": 800},
        }},
        {"body": {
            "choices": [{"message": {"content": "「あ、あの……ありがとう」"},
                         "finish_reason": "stop", "index": 0}],
            "usage": {"completion_tokens": 12},
        }},
    ]
    with _FakeChatServer(responses) as server:
        translator = translate.AuxLlmTranslator(
            base_url=server.base_url, api_key="k", model="m", env={}, cfg=_NoCfg(),
        )
        assert translator.max_tokens == translate.DEFAULT_MAX_TOKENS == 800
        out = translate.translate_text(translator, "谢谢。")
        assert out == "あ、あの……ありがとう"
        assert len(server.requests) == 2, server.requests
        first, second = server.requests
        # 第一次：按配置（800 + 关思考）；触发空译文后的重试：2000 + 关思考
        assert first["max_tokens"] == 800
        assert first["thinking"] == {"type": "disabled"}
        assert second["max_tokens"] == translate.RETRY_MAX_TOKENS == 2000
        assert second["thinking"] == {"type": "disabled"}
        assert translator.last_debug["finish_reason"] == "stop"
        translator.close()

    # max_tokens 从配置 voice.translate_max_tokens 读（缺省 800）
    cfg = FakeCfg({
        "brain": {"base_url": "http://127.0.0.1:1/v1", "model": "m", "api_key": "k"},
        "voice": {"translate_max_tokens": 1234},
    })
    configured = translate.AuxLlmTranslator(cfg, env={})
    assert configured.max_tokens == 1234
    defaulted = translate.AuxLlmTranslator(cfg=_NoCfg(), env={})
    assert defaulted.max_tokens == translate.DEFAULT_MAX_TOKENS == 800


def test_translate_empty_after_retry_warns_and_raises_readable_error() -> None:
    """重试仍空 → WARNING（finish_reason/completion_tokens/只有 reasoning）+ 可读失败原因。"""
    empty = {"body": {
        "choices": [{"message": {"content": "", "reasoning_content": "全是思考"},
                     "finish_reason": "length"}],
        "usage": {"completion_tokens": 2000},
    }}
    capture = _LogCapture()
    logger = logging.getLogger("voice.translate")
    logger.addHandler(capture)
    try:
        with _FakeChatServer([dict(empty), dict(empty)]) as server:
            translator = translate.AuxLlmTranslator(
                base_url=server.base_url, api_key="k", model="m", env={},
                cfg=_NoCfg(), max_tokens=400,
            )
            try:
                translate.translate_text(translator, "今天也辛苦了。")
            except translate.TranslateError as exc:
                message = str(exc)
            else:
                raise AssertionError("重试仍空译文时必须抛 TranslateError（不许静默 SKIP）")
            assert len(server.requests) == 2
            translator.close()
    finally:
        logger.removeHandler(capture)

    assert "翻译返回空内容" in message, message
    assert "finish_reason='length'" in message, message
    assert "completion_tokens=2000" in message, message
    assert "只有 reasoning=True" in message, message
    warned = capture.messages()
    assert "空译文" in warned and "reasoning=True" in warned, warned
    assert "仍空译文" in warned, warned


def test_translate_thinking_field_rejected_then_retried_without() -> None:
    """网关不认 thinking 字段（HTTP 400）→ 去掉该字段重试一次，不许整句失败。"""
    responses = [
        {"status": 400, "body": {"error": {"message": "unknown field `thinking`"}}},
        {"body": {"choices": [{"message": {"content": "あの、きょうは。"},
                               "finish_reason": "stop"}],
                  "usage": {"completion_tokens": 9}}},
    ]
    capture = _LogCapture()
    logger = logging.getLogger("voice.translate")
    logger.addHandler(capture)
    try:
        with _FakeChatServer(responses) as server:
            translator = translate.AuxLlmTranslator(
                base_url=server.base_url, api_key="k", model="m", env={}, cfg=_NoCfg(),
            )
            out = translate.translate_text(translator, "今天也辛苦了。")
            assert out == "あの、きょうは。"
            assert len(server.requests) == 2, server.requests
            assert server.requests[0].get("thinking") == {"type": "disabled"}
            assert "thinking" not in server.requests[1], "重试必须去掉 thinking 字段"
            assert translator.last_debug["thinking_rejected"] is True
            translator.close()
    finally:
        logger.removeHandler(capture)
    assert "不认 thinking" in capture.messages(), capture.messages()


class _NoCfg:
    def get(self, dotted: str, default=None):
        return default


# --------------------------------------------------------------------------- #
# 播放 / 口型时基 / 静音 / 打断 / 设备重试（口型算法本身在 viseme 段测）
# --------------------------------------------------------------------------- #
def test_player_at_matches_real_playback_position() -> None:
    """at = 已播采样数/采样率（不是 seq/30）：首帧不早发、间隔≈33 ms、seq0→seq1<60 ms。"""
    player = player_mod.Player(mute=True, realtime=True)   # null sink：按真实时间推进位置
    frames: list[tuple[int, float]] = []
    try:
        result = player.play(
            make_wav([("tone", 0.6)]),
            "ああああ",
            on_frame=lambda seq, level, form, at: frames.append((seq, at)),
        )
    finally:
        player.close()
    assert result.muted is True and result.silent is True
    assert result.frames_emitted == len(frames)
    ats = [at for _, at in frames]
    assert ats, "没有口型帧"
    assert ats[0] > 0.0, f"首帧不许用名义 0（应来自回调产出后的位置）：{ats[:3]}"
    assert all(b > a for a, b in zip(ats, ats[1:])), f"at 倒退：{ats[:6]}"
    diffs = [b - a for a, b in zip(ats, ats[1:])]
    assert diffs[0] < 0.06, f"seq0→seq1 = {diffs[0] * 1000:.1f} ms（必须 <60ms）"
    assert min(diffs) > 0.0, f"最小 Δat = {min(diffs) * 1000:.1f} ms（at 必须严格递增）"
    assert max(diffs) < 0.055, f"最大 Δat = {max(diffs) * 1000:.1f} ms（必须 <~50ms）"
    median = sorted(diffs)[len(diffs) // 2]
    assert abs(median - 1 / viseme.FPS) < 0.012, f"Δat 中位数 = {median * 1000:.1f} ms"
    nominal = [index / viseme.FPS for index in range(len(ats))]
    off = sum(1 for at, nom in zip(ats, nominal) if abs(at - nom) > 1e-4)
    assert off >= len(ats) // 2, f"at 太像 seq/30 名义时间（偏离 {off}/{len(ats)}）"
    seqs = [seq for seq, _ in frames]
    assert seqs == list(range(len(seqs)))
    # 收尾：最后必须有一帧 (0,0) → 见 test_player_abort / lip-dump 自证


def test_player_tail_ends_with_zero_pose() -> None:
    """播完判定：音频结束 + level<0.01 → 最后一帧 (0.0, 0.0)（BandoriPet ``_emit_level``）。"""
    poses: list[tuple[float, float]] = []
    player = player_mod.Player(mute=True, realtime=False)
    try:
        player.play(
            make_wav([("tone", 0.15)]), "ああ",
            on_frame=lambda seq, level, form, at: poses.append((level, form)),
        )
    finally:
        player.close()
    assert poses, "没有口型帧"
    assert poses[-1] == (0.0, 0.0), f"收尾不是 (0,0)：{poses[-3:]}"
    assert poses[0][0] > 0.0, poses[:3]
    assert poses[0][1] == 0.0 or abs(poses[0][1]) <= 1.0


def test_player_null_sink_mute_switch() -> None:
    """voice.mute / BANDORIPET_NO_AUDIO=1 → null sink：不碰设备、口型照发、时基照常。"""

    class _NeverSd:
        def __getattr__(self, name: str):
            raise AssertionError("mute 命中时不该碰 sounddevice")

    frames: list[int] = []
    player = player_mod.Player(mute=True, realtime=False, sd_module=_NeverSd())
    try:
        result = player.play(
            make_wav([("tone", 0.3)]), "ああ",
            on_frame=lambda seq, level, form, at: frames.append(seq),
        )
    finally:
        player.close()
    assert result.muted is True and result.silent is True
    assert result.device.startswith("(null sink"), result.device
    assert frames, "null sink 也必须发口型帧"

    # 环境变量同样能命中（用户静音开关）
    os.environ["BANDORIPET_NO_AUDIO"] = "1"
    try:
        assert player_mod.no_audio_requested() is True
        muted = player_mod.Player(realtime=False)
        assert muted.mute is True
        muted.close()
    finally:
        os.environ.pop("BANDORIPET_NO_AUDIO", None)
    assert player_mod.no_audio_requested() is False


def test_player_abort_stops_frames_quickly() -> None:
    player = player_mod.Player(force_virtual=True, realtime=True)
    frames: list[tuple[float, int]] = []
    result_box: dict[str, object] = {}

    def run_play() -> None:
        result_box["result"] = player.play(
            make_wav([("tone", 4.0)]), "ああああ",
            on_frame=lambda seq, level, form, at: frames.append((time.perf_counter(), seq)),
        )

    thread = threading.Thread(target=run_play, daemon=True)
    thread.start()
    assert wait_until(lambda: len(frames) >= 2, timeout=3.0)
    abort_at = time.perf_counter()
    player.abort()
    thread.join(2.0)
    player.close()
    result = result_box.get("result")
    assert isinstance(result, player_mod.PlayResult) and result.interrupted is True
    elapsed_ms = (time.perf_counter() - abort_at) * 1000.0
    assert elapsed_ms < 300.0, f"打断后 play() 返回花了 {elapsed_ms:.0f} ms"
    frames_after = [stamp for stamp, _ in frames if stamp > abort_at + 0.15]
    assert frames_after == [], "打断 150 ms 后还有口型帧"


class _FakeStream:
    latency = 0.005

    def __init__(self, callback, frames: int) -> None:
        self._callback = callback
        self._frames = int(frames)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        buffer = np.zeros(self._frames, dtype=np.float32)
        while not self._stop.is_set():
            self._callback(buffer, self._frames, None, None)
            time.sleep(0.002)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def abort(self) -> None:
        self.stop()

    def close(self) -> None:
        self.stop()


class _FakeSd:
    """假 sounddevice：第一次打开设备失败（模拟设备被占），第二次成功。"""

    def __init__(self) -> None:
        self.open_count = 0
        self.default = type("Default", (), {"device": (None, None)})()

    def query_devices(self, device=None, kind=None):
        info = {"name": "fake-output", "max_output_channels": 2, "max_input_channels": 0}
        if device is None:
            return [info]
        return info

    def OutputStream(self, **kwargs):                      # noqa: N802
        self.open_count += 1
        if self.open_count == 1:
            raise RuntimeError("device busy (fake)")
        return _FakeStream(kwargs["callback"], kwargs["blocksize"])


def test_player_retries_default_device_once() -> None:
    sd = _FakeSd()
    player = player_mod.Player(sd_module=sd, realtime=False)
    result = player.play(make_wav([("tone", 0.12)]), "ああああ")
    player.close()
    assert sd.open_count == 2, sd.open_count
    assert result.silent is False
    assert result.device_fallbacks == 1


def test_player_all_devices_dead_falls_back_to_silent_virtual() -> None:
    class _DeadSd(_FakeSd):
        def OutputStream(self, **kwargs):                  # noqa: N802
            self.open_count += 1
            raise RuntimeError("no device")

    sd = _DeadSd()
    player = player_mod.Player(sd_module=sd, realtime=False)
    frames: list[int] = []
    result = player.play(make_wav([("tone", 0.12)]), "ああ",
                         on_frame=lambda seq, level, form, at: frames.append(seq))
    player.close()
    assert result.silent is True
    assert frames, "静音降级也要发口型帧"
    assert result.played_s > 0.0


# --------------------------------------------------------------------------- #
# TtsBackend 集成（冻结签名 + 三道检查 + 事件 + 打断）
# --------------------------------------------------------------------------- #
def test_tts_backend_protocol_and_frozen_signature() -> None:
    with FakeGsvServer(mode="ok") as fake:
        backend = make_fake_backend(fake)
        assert isinstance(backend, TtsBackend)
        assert backend.name == "gpt-sovits-api-v2"
        assert isinstance(backend.available, bool)
        # 冻结签名（host/voice/service.py）
        assert list(inspect.signature(backend.prepare).parameters) == []
        assert list(inspect.signature(backend.speak).parameters) == ["req"]
        assert list(inspect.signature(backend.abort).parameters) == ["utterance_id", "reason"]
        assert list(inspect.signature(backend.subscribe).parameters) == ["on_event"]
        assert list(inspect.signature(backend.selfcheck).parameters) == []
        backend._shutdown()


def test_service_skip_before_translate_and_synth() -> None:
    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            translator = FakeTranslator()
            listener = RecordingListener()
            backend = make_fake_backend(fake, translator=translator)
            backend.subscribe(listener)
            await backend.speak(SpeakRequest(text="……嗯。我在。"))
            skipped = {
                "translator_calls": len(translator.calls),
                "tts_requests": fake.tts_count(),
                "starts": len(listener.of(SpeakStart)),
                "frames": len(listener.of(LipFrame)),
                "stage": backend.stats["last_decision"].get("stage"),
            }
            await backend.speak(SpeakRequest(text="今天也辛苦了，早点休息吧。"))
            normal = {
                "translator_calls": len(translator.calls),
                "tts_requests": fake.tts_count(),
                "starts": len(listener.of(SpeakStart)),
                "frames": len(listener.of(LipFrame)),
                "ends": len(listener.of(SpeakEnd)),
                "interrupted": listener.of(SpeakEnd)[-1].interrupted if listener.of(SpeakEnd) else None,
                # S7 接线证据：喂给 TTS 的是**归一化后的**日语（假翻译器输出带 あ、あの…）
                "tts_text": fake.tts_payloads[-1]["text"] if fake.tts_payloads else "",
            }
            backend._shutdown()
            return {"skipped": skipped, "normal": normal}

    outcome = run(scenario())
    assert outcome["skipped"]["translator_calls"] == 0
    assert outcome["skipped"]["tts_requests"] == 0
    assert outcome["skipped"]["starts"] == 0 and outcome["skipped"]["frames"] == 0
    assert outcome["skipped"]["stage"] == "check1"
    assert outcome["normal"]["translator_calls"] == 1
    assert outcome["normal"]["tts_requests"] == 1
    assert outcome["normal"]["starts"] == 1
    assert outcome["normal"]["frames"] > 0
    assert outcome["normal"]["ends"] == 1
    assert outcome["normal"]["interrupted"] is False
    # S7：朗读轨归一化确实在 TTS 前生效（FakeTranslator 的「あ、あの…」被剥掉）
    assert outcome["normal"]["tts_text"] == "きょうも、おつかれさま、でした……", \
        outcome["normal"]["tts_text"]


def test_service_service_down_skips_before_translate() -> None:
    async def scenario() -> dict:
        translator = FakeTranslator()
        listener = RecordingListener()
        backend = make_fake_backend(None, translator=translator,
                                    endpoint="http://127.0.0.1:1")
        backend.subscribe(listener)
        await backend.speak(SpeakRequest(text="あ、あの……きょうは。"))
        backend._shutdown()
        return {
            "translator_calls": len(translator.calls),
            "stage": backend.stats["last_decision"].get("stage"),
            "starts": len(listener.of(SpeakStart)),
        }

    outcome = run(scenario())
    assert outcome["translator_calls"] == 0
    assert outcome["stage"] == "check2"
    assert outcome["starts"] == 0


def test_service_abort_during_synthesis_returns_fast_and_closes_http() -> None:
    async def scenario() -> dict:
        with FakeGsvServer(mode="slow", pattern=(("tone", 10.0),), chunk_delay_s=0.05) as fake:
            backend = make_fake_backend(fake, translator=FakeTranslator())
            listener = RecordingListener()
            backend.subscribe(listener)
            task = asyncio.create_task(backend.speak(SpeakRequest(text="あ" * 20)))
            got = await asyncio.get_running_loop().run_in_executor(
                None, fake.first_chunk_sent.wait, 5.0
            )
            abort_at = time.perf_counter()
            await backend.abort(reason="test")
            await asyncio.wait_for(task, timeout=2.0)
            return_ms = (time.perf_counter() - abort_at) * 1000.0
            await asyncio.sleep(0.3)
            outcome = {
                "got_chunk": bool(got),
                "return_ms": return_ms,
                "closed_early": fake.closed_early,
                "starts": len(listener.of(SpeakStart)),
                "frames": len(listener.of(LipFrame)),
            }
            backend._shutdown()
            return outcome

    outcome = run(scenario())
    assert outcome["got_chunk"], "假服务还没开始慢流就 abort 了"
    assert outcome["return_ms"] < 300.0, outcome["return_ms"]
    assert outcome["closed_early"] is True
    assert outcome["starts"] == 0 and outcome["frames"] == 0


def test_service_abort_without_speaking_is_noop() -> None:
    async def scenario() -> None:
        with FakeGsvServer(mode="ok") as fake:
            backend = make_fake_backend(fake)
            await backend.abort()
            await backend.abort(utterance_id="nonexistent", reason="test")
            backend._shutdown()

    run(scenario())                                        # 不抛即通过


# --------------------------------------------------------------------------- #
# pet.lip 契约
# --------------------------------------------------------------------------- #
def test_lip_envelope_uses_contracts_and_validates() -> None:
    frame = LipFrame(level=0.4439, form=-1.0, at=0.0333, seq=1)
    envelope = service_speak.lip_envelope("mashiro", frame)
    assert envelope.type == "pet.lip"
    assert envelope.payload["character"] == "mashiro"
    assert contracts.validate(envelope) == []
    roundtrip = contracts.Envelope.from_line(envelope.to_line())
    assert roundtrip.payload["at"] == 0.0333
    assert roundtrip.payload["seq"] == 1
    assert roundtrip.payload["level"] == 0.4439


# --------------------------------------------------------------------------- #
# D-006i：并行预合成 + 全就绪后无缝连播（continuous_playback）
# --------------------------------------------------------------------------- #
def _pin_playback_mode(backend, mode: str):
    """测试用：显式 pin 播放模式（默认已是 hybrid；D-006i 的 all_ready 验收用例显式指定）。"""
    backend._playback_mode = mode
    return backend


def _patch_synth(backend, delays: dict, *, duration: float = 0.5,
                 fail_texts: tuple = (), real_wav=None):
    """把 ``backend._synth`` 换成**按句文本**控制延迟/失败的假合成（不碰 GSV，可被打断）。

    返回 ``done``：``[(japanese, 完成时刻)]``（自证时间线用）。假合成每 10ms 检查 generation，
    被打断立刻抛 ``GsvAborted``（与真实 ``_synth`` 的打断语义一致，避免测试等长 sleep）。
    """
    wav = real_wav if real_wav is not None else make_wav([("tone", duration)])
    done: list[tuple[str, float]] = []

    async def fake_synth(japanese, req, generation):
        if japanese in fail_texts:
            raise gsv_mod.GsvError(f"模拟合成失败：{japanese}")
        deadline = time.perf_counter() + float(delays.get(japanese, 0.0))
        while True:
            if backend._generation != generation:
                raise gsv_mod.GsvAborted("假合成在合成阶段被打断")
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.01, remaining))
        done.append((japanese, time.perf_counter()))
        return wav

    backend._synth = fake_synth                       # type: ignore[method-assign]
    return done


class _RecordingLiveStream:
    """包 ``player._LiveStream``：记录每段 append 的时刻/文本/调用时已合成句数。"""

    def __init__(self, inner, recorder, first_text: str) -> None:
        self.inner = inner
        self._recorder = recorder
        self.first_text = first_text
        self.appends: list[tuple[float, str, int]] = []
        self.finished = False

    @property
    def all_texts(self) -> list[str]:
        return [self.first_text] + [text for _stamp, text, _count in self.appends]

    def append(self, wav, text="", language=""):
        self.appends.append(
            (time.perf_counter(), str(text), int(self._recorder._synth_counter()))
        )
        return self.inner.append(wav, text, language)

    def finish(self) -> None:
        self.finished = True
        return self.inner.finish()

    def wait(self, timeout=None):
        return self.inner.wait(timeout)

    def abort(self) -> None:
        return self.inner.abort()

    @property
    def gaps_ms(self) -> list[float]:
        return list(self.inner.gaps_ms)

    @property
    def underrun_frames(self) -> int:
        return int(self.inner.underrun_frames)

    @property
    def played_seconds(self) -> float:
        return float(self.inner.played_seconds)


class _RecordingPlayer:
    """包真 ``Player``：记录 play / play_sequence / start_stream 的调用时刻、队列与已合成句数。"""

    def __init__(self, inner, synth_counter) -> None:
        self.inner = inner
        self._synth_counter = synth_counter
        self.play_calls: list[tuple[float, str, int]] = []
        self.sequence_calls: list[tuple[float, list, int]] = []
        self.live_calls: list[tuple[float, "_RecordingLiveStream", int]] = []
        self.abort_calls = 0

    def play(self, wav, text, **kwargs):
        self.play_calls.append(
            (time.perf_counter(), str(text), int(self._synth_counter()))
        )
        return self.inner.play(wav, text, **kwargs)

    def play_sequence(self, items, **kwargs):
        sequence = list(items)
        self.sequence_calls.append(
            (time.perf_counter(), sequence, int(self._synth_counter()))
        )
        return self.inner.play_sequence(sequence, **kwargs)

    def start_stream(self, wav, text="", *, language="", on_frame=None,
                     on_start=None, realtime=None):
        inner = self.inner.start_stream(
            wav, text, language=language, on_frame=on_frame,
            on_start=on_start, realtime=realtime,
        )
        wrapped = _RecordingLiveStream(inner, self, str(text))
        self.live_calls.append((time.perf_counter(), wrapped, int(self._synth_counter())))
        return wrapped

    def abort(self) -> None:
        self.abort_calls += 1
        return self.inner.abort()

    def close(self) -> None:
        return self.inner.close()


class _FlakyClient:
    """包真 ``GsvClient``：包含 ``fail_marker`` 的句子合成直接抛 ``GsvError``（模拟中句失败）。"""

    def __init__(self, inner, fail_marker: str) -> None:
        self._inner = inner
        self._fail_marker = fail_marker
        self.tts_calls: list[str] = []

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def tts(self, text: str, **kwargs) -> bytes:
        self.tts_calls.append(str(text))
        if self._fail_marker in str(text):
            raise gsv_mod.GsvError(f"模拟合成失败：{text}")
        return self._inner.tts(text, **kwargs)


#: 批量用例的 3 句日语（有假名 → 不触发翻译；每句都过 policy 的 4 字下限）
BATCH_SENTENCES = (
    "今日はいい天気ですね。",
    "明日も元気でいきましょう。",
    "また明日会いましょう。",
)


def test_batch_prepares_all_then_plays_continuous() -> None:
    """D-006i：3 句全部**先合成完**（synth=3 且发生在首个 play 之前），再一次连播（队列 3 段）。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok", pattern=(("tone", 0.2), ("silence", 0.1))) as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            # D-006k：本用例验收的是 all_ready（D-006i 旧行为）；默认已改 hybrid，这里显式指定
            backend = _pin_playback_mode(
                make_fake_backend(fake, player=recorder), "all_ready",
            )
            listener = RecordingListener()
            backend.subscribe(listener)
            reqs = [SpeakRequest(text=text) for text in BATCH_SENTENCES]
            played = await backend.speak_batch(reqs)
            outcome = {
                "played": played,
                "tts": fake.tts_count(),
                "seq_calls": list(recorder.sequence_calls),
                "play_calls": list(recorder.play_calls),
                "starts": listener.of(SpeakStart),
                "ends": listener.of(SpeakEnd),
                "frames": listener.of(LipFrame),
                "first_utt": reqs[0].utterance_id,
                "batch_segments": backend.stats["batch_segments"],
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 3 and out["tts"] == 3, out
    # 只调一次 play_sequence（队列在开播前已填满 3 段），绝不再走逐句 play()
    assert len(out["seq_calls"]) == 1, out["seq_calls"]
    assert out["play_calls"] == [], "连续播放模式不应逐句 play()"
    _, items, synth_count_at_play = out["seq_calls"][0]
    assert len(items) == 3
    assert [item.text for item in items] == list(BATCH_SENTENCES)
    assert synth_count_at_play == 3, "播放前必须 3 句全部合成完"
    assert out["batch_segments"] == 3
    # 事件：整段只有 1 个 SpeakStart / 1 个 SpeakEnd（首句开播前 / 整段播完）
    assert len(out["starts"]) == 1 and len(out["ends"]) == 1, out
    assert out["starts"][0].utterance_id == out["first_utt"]
    assert out["starts"][0].text == "".join(BATCH_SENTENCES)
    assert out["ends"][0].utterance_id == out["first_utt"]
    assert out["ends"][0].interrupted is False
    assert out["ends"][0].played_s > 0.0
    # 口型帧跨句连续：at 严格递增、seq 从 0 连续
    frames = out["frames"]
    assert frames, "没有口型帧"
    ats = [frame.at for frame in frames]
    assert all(b > a for a, b in zip(ats, ats[1:])), ats
    seqs = [frame.seq for frame in frames]
    assert seqs == list(range(len(seqs))), seqs
    print(f"  [D-006i] 3 句预合成完才播放：tts@play={synth_count_at_play} "
          f"队列={len(items)} 段 Start=1 End=1 frames={len(frames)}")


def test_batch_skips_failed_middle_sentence() -> None:
    """中间某句合成失败 → 只跳过该句，其余照播（不整段静音、不抛）。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok", pattern=(("tone", 0.1),)) as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            # D-006k：本用例验收的是 all_ready（D-006i 旧行为）；默认已改 hybrid，这里显式指定
            backend = _pin_playback_mode(
                make_fake_backend(fake, player=recorder), "all_ready",
            )
            flaky = _FlakyClient(backend._client, fail_marker="失敗")
            backend._client = flaky
            listener = RecordingListener()
            backend.subscribe(listener)
            requests = [SpeakRequest(text=text) for text in BATCH_SENTENCES]
            requests[1] = SpeakRequest(text="二番目の文が失敗します。")
            played = await backend.speak_batch(requests)
            outcome = {
                "played": played,
                "tts_attempts": len(flaky.tts_calls),
                "seq_calls": list(recorder.sequence_calls),
                "starts": len(listener.of(SpeakStart)),
                "ends": listener.of(SpeakEnd),
                "frames": len(listener.of(LipFrame)),
                "skip": backend.stats["last_skip_reason"],
                "batch_segments": backend.stats["batch_segments"],
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["tts_attempts"] == 3, out["tts_attempts"]
    assert out["played"] == 2 and out["batch_segments"] == 2
    assert len(out["seq_calls"]) == 1
    played_texts = [item.text for item in out["seq_calls"][0][1]]
    assert played_texts == [BATCH_SENTENCES[0], BATCH_SENTENCES[2]], played_texts
    assert "synth" in out["skip"] and "模拟合成失败" in out["skip"], out["skip"]
    assert out["starts"] == 1 and len(out["ends"]) == 1
    assert out["ends"][0].interrupted is False
    assert out["frames"] > 0
    print(f"  [D-006i] 中句失败跳过：合成尝试={out['tts_attempts']} 实播={out['played']} 段 "
          f"skip={out['skip']}")


def test_batch_abort_mid_playback_clears_queue_and_ends_interrupted() -> None:
    """播到一半 abort → 立刻停播 + 清队列，SpeakEnd(interrupted=True) 恰好一条。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok", pattern=(("tone", 2.0),)) as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            # D-006k：本用例验收的是 all_ready（D-006i 旧行为）；默认已改 hybrid，这里显式指定
            backend = _pin_playback_mode(
                make_fake_backend(fake, player=recorder), "all_ready",
            )
            listener = RecordingListener()
            backend.subscribe(listener)
            task = asyncio.create_task(
                backend.speak_batch([SpeakRequest(text=t) for t in BATCH_SENTENCES])
            )
            deadline = time.monotonic() + 5.0
            while len(listener.of(LipFrame)) < 2 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert len(listener.of(LipFrame)) >= 2, "还没开播就 abort 了"
            assert len(recorder.sequence_calls) == 1, "批量模式应走 play_sequence"
            t_abort = time.perf_counter()
            await backend.abort(reason="test-batch-abort")
            await asyncio.wait_for(task, timeout=2.0)
            abort_ms = (time.perf_counter() - t_abort) * 1000.0
            frames_at_return = len(listener.of(LipFrame))
            await asyncio.sleep(0.2)
            outcome = {
                "abort_ms": abort_ms,
                "ends": listener.of(SpeakEnd),
                "starts": listener.of(SpeakStart),
                "frames_at_return": frames_at_return,
                "frames_after_200ms": len(listener.of(LipFrame)),
                "player_aborts": recorder.abort_calls,
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["abort_ms"] < 300.0, f"abort 到 speak_batch 返回 {out['abort_ms']:.0f} ms"
    assert len(out["starts"]) == 1
    assert len(out["ends"]) == 1, out["ends"]
    assert out["ends"][0].interrupted is True
    assert out["player_aborts"] >= 1
    assert out["frames_after_200ms"] == out["frames_at_return"], "打断后还有口型帧"
    print(f"  [D-006i] abort：speak_batch 返回耗时={out['abort_ms']:.0f} ms "
          f"End.interrupted={out['ends'][0].interrupted} 帧冻结@{out['frames_at_return']}")


def test_batch_abort_during_synthesis_returns_fast_no_events() -> None:
    """预合成阶段 abort → 立刻停合成、丢弃音频、不播放（沿用旧语义：未开播不补发事件）。"""

    async def scenario() -> dict:
        # 慢合成：每句 ≈0.16 s（8 块 ×20 ms）。断言「预合成阶段 abort 不进入播放、返回 <300 ms」；
        # 流本身很短，被打断的后台合成线程很快自己结束（不拖慢 asyncio.run 的 executor 收尾）。
        with FakeGsvServer(mode="slow", pattern=(("tone", 0.2),),
                           chunk_delay_s=0.02, chunk_count=8) as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            # D-006k：本用例验收的是 all_ready（D-006i 旧行为）；默认已改 hybrid，这里显式指定
            backend = _pin_playback_mode(
                make_fake_backend(fake, player=recorder), "all_ready",
            )
            listener = RecordingListener()
            backend.subscribe(listener)
            task = asyncio.create_task(
                backend.speak_batch([SpeakRequest(text=t) for t in BATCH_SENTENCES])
            )
            got = await asyncio.get_running_loop().run_in_executor(
                None, fake.first_chunk_sent.wait, 5.0
            )
            assert got, "假服务还没开始慢流就 abort 了"
            t_abort = time.perf_counter()
            await backend.abort(reason="test-batch-abort-synth")
            await asyncio.wait_for(task, timeout=2.0)
            abort_ms = (time.perf_counter() - t_abort) * 1000.0
            pending_after_abort = len(backend._pending_synth)
            await asyncio.sleep(0.1)
            pending_after_100ms = len(backend._pending_synth)
            t_shutdown = time.perf_counter()
            await asyncio.to_thread(backend._shutdown)
            shutdown_ms = (time.perf_counter() - t_shutdown) * 1000.0
            outcome = {
                "abort_ms": abort_ms,
                "starts": len(listener.of(SpeakStart)),
                "frames": len(listener.of(LipFrame)),
                "ends": len(listener.of(SpeakEnd)),
                "seq_calls": len(recorder.sequence_calls),
                "tts_attempted": fake.tts_count(),
                "pending_after_abort": pending_after_abort,
                "pending_after_100ms": pending_after_100ms,
                "shutdown_ms": shutdown_ms,
            }
            return outcome

    out = run(scenario())
    assert out["abort_ms"] < 300.0, f"abort 到返回 {out['abort_ms']:.0f} ms"
    assert out["tts_attempted"] > 0
    assert out["seq_calls"] == 0, "预合成阶段被打断不该进入播放"
    assert out["starts"] == 0 and out["frames"] == 0 and out["ends"] == 0, out
    print(f"  [D-006i] 预合成中 abort：返回耗时={out['abort_ms']:.0f} ms，"
          f"未播放（Start/End/帧=0）pending={out['pending_after_abort']}"
          f"→{out['pending_after_100ms']} shutdown={out['shutdown_ms']:.0f}ms")


def test_player_play_sequence_at_clock_continuous_across_sentences() -> None:
    """player.play_sequence：``at`` 跨句连续（不 reset），句间无空档；单段 play() 未改。"""
    wav = make_wav([("tone", 0.3)])
    items = [
        player_mod.SequenceItem(wav, "あああ", "japanese"),
        player_mod.SequenceItem(wav, "いいい", "japanese"),
        player_mod.SequenceItem(wav, "ううう", "japanese"),
    ]
    frames: list[tuple[int, float, float, float]] = []
    player = player_mod.Player(mute=True, realtime=True)          # null sink：不出声
    try:
        result = player.play_sequence(
            items,
            on_frame=lambda seq, level, form, at: frames.append((seq, at, level, form)),
        )
    finally:
        player.close()
    assert result.muted is True and result.interrupted is False
    assert result.frames_emitted == len(frames) and frames
    assert round(result.played_s, 3) == 0.9
    ats = [frame[1] for frame in frames]
    assert ats[0] > 0.0, ats[:3]
    assert all(b > a for a, b in zip(ats, ats[1:])), "at 倒退"
    diffs = [b - a for a, b in zip(ats, ats[1:])]
    assert max(diffs) < 0.06, f"跨句空档 {max(diffs) * 1000:.1f} ms"
    assert min(ats) < 0.3 and max(ats) > 0.6, (min(ats), max(ats))   # 覆盖 3 段
    assert [frame[0] for frame in frames] == list(range(len(frames)))  # seq 跨句连续
    assert frames[-1][2] == 0.0 and frames[-1][3] == 0.0               # 收尾 (0,0)
    print(f"  [D-006i] play_sequence：3 段×0.3s，at={ats[0]:.3f}..{ats[-1]:.3f}s，"
          f"跨句 max Δat={max(diffs) * 1000:.1f} ms（帧≈33ms）")


def test_batch_timeline_all_ready_prepare_evidence() -> None:
    """D-006o 时间线：合成按**句序串行**（GSV 1 路最优）→ all_ready 等待≈串行合成总和。"""
    import statistics as _stats  # noqa: PLC0415

    async def scenario() -> dict:
        with FakeGsvServer(mode="slow", pattern=(("tone", 0.2),),
                           chunk_delay_s=0.05, chunk_count=10) as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            # D-006k：本用例验收的是 all_ready（D-006i 旧行为）；默认已改 hybrid，这里显式指定
            backend = _pin_playback_mode(
                make_fake_backend(fake, player=recorder), "all_ready",
            )
            listener = RecordingListener()
            backend.subscribe(listener)
            synth: list[tuple[float, float]] = []
            original_synth = backend._synth

            async def timed_synth(japanese, req, generation):
                started = time.perf_counter()
                wav = await original_synth(japanese, req, generation)
                synth.append((started, time.perf_counter()))
                return wav

            backend._synth = timed_synth              # type: ignore[method-assign]
            t0 = time.perf_counter()
            played = await backend.speak_batch(
                [SpeakRequest(text=t) for t in BATCH_SENTENCES]
            )
            starts = listener.timed(SpeakStart)
            seq_calls = list(recorder.sequence_calls)
            outcome = {
                "played": played,
                "synth": synth,
                "t0": t0,
                "play_call": seq_calls[0][0] if seq_calls else 0.0,
                "queue_len": len(seq_calls[0][1]) if seq_calls else 0,
                "start": starts[0][0] if starts else 0.0,
                "tts": fake.tts_count(),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    t0 = out["t0"]
    synth = out["synth"]
    assert len(synth) == 3 and out["tts"] == 3
    durations = [end - start for start, end in synth]
    serial_estimate = sum(durations)
    prepare_ms = (out["play_call"] - t0) * 1000.0
    # ① 全部合成完才调用播放器（队列在 play_sequence 调用时已 3 段）
    assert out["play_call"] > 0 and out["queue_len"] == 3
    for start, end in synth:
        assert end <= out["play_call"] + 1e-6, "还有句子没合成完就开播了"
    # ② D-006o：合成阶段按句序**串行**（不并行打 GSV）→ 第二段开始不早于第一段结束，
    #    全就绪等待 ≈ 串行合成总和（并行只发生在翻译阶段，见 test_translate_parallel_synth_serial_limits）
    for previous, current in zip(synth, synth[1:]):
        assert current[0] >= previous[1] - 0.05, f"合成没按句序串行：{synth}"
    assert prepare_ms >= serial_estimate * 1000.0 * 0.9, (prepare_ms, serial_estimate)
    assert prepare_ms <= serial_estimate * 1000.0 * 1.6, (prepare_ms, serial_estimate)
    first_audio_ms = (out["start"] - t0) * 1000.0
    print("  [D-006o] timeline（fake GSV，每句合成≈0.5s；阶段B 合成按句序串行）:")
    for index, (start, end) in enumerate(synth, start=1):
        print(f"    synth#{index}: start={start - t0:.3f}s done={end - t0:.3f}s "
              f"dur={(end - start) * 1000:.1f}ms")
    print(f"    预合成全部就绪@{(out['play_call'] - t0) * 1000:.0f}ms → play_sequence"
          f"（队列 {out['queue_len']} 段）→ 首音@{(out['start'] - t0) * 1000:.0f}ms")
    print(f"    首音等待={prepare_ms:.0f}ms ≈ 串行合成总和 {serial_estimate * 1000:.0f}ms"
          f"（dur 中位={_stats.median(durations) * 1000:.0f}ms）")
    assert first_audio_ms >= prepare_ms - 1e-6


def test_batch_concurrency_clamp_and_config_key() -> None:
    """并发上限钳 1–4（缺省 2）；``voice.batch_concurrency`` 可覆盖。"""
    assert service_speak._clamp_batch_concurrency(3) == 3
    assert service_speak._clamp_batch_concurrency(99) == 4
    assert service_speak._clamp_batch_concurrency(0) == 1
    assert service_speak._clamp_batch_concurrency("bad") == 2
    with FakeGsvServer(mode="ok") as fake:
        backend = make_fake_backend(fake)
        assert backend._batch_concurrency == 2
        assert backend._playback_mode == "hybrid"          # D-006k 新默认
        backend._shutdown()


def test_integrate_continuous_switch_batch_vs_per_sentence() -> None:
    """``voice.continuous_playback``：True=批量连播；False=回退旧逐句（合成→播放交替）。"""
    from host.integrate import Integration                    # noqa: PLC0415

    async def scenario() -> dict:
        results: dict = {}
        with FakeGsvServer(mode="ok", pattern=(("tone", 0.1), ("silence", 0.05))) as fake:
            for continuous in (True, False):
                recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
                # D-006k：本用例只验 integrate 的开关分流，播放行为显式 pin all_ready
                backend = _pin_playback_mode(
                    make_fake_backend(fake, player=recorder), "all_ready",
                )
                listener = RecordingListener()
                backend.subscribe(listener)
                cfg = FakeCfg({
                    "voice": {"continuous_playback": continuous, "split_max_chars": 30},
                    "models": {"active_character": "mashiro"},
                })
                integration = Integration(cfg)
                integration.tts = backend
                integration._tts_enabled = True
                integration._tts_ready = True
                base_tts = fake.tts_count()               # 同一假服务跨两种模式，用增量断言
                await integration._speak_reply(
                    "今日はいい天気ですね。明日も元気でいきましょう。",
                    speed=1.0, trace="d006i", turn_no=1,
                )
                label = "continuous" if continuous else "per_sentence"
                results[label] = {
                    "seq": len(recorder.sequence_calls),
                    "play": len(recorder.play_calls),
                    "base": base_tts,
                    "play_counts": [count for _t, _text, count in recorder.play_calls],
                    "starts": len(listener.of(SpeakStart)),
                    "ends": len(listener.of(SpeakEnd)),
                }
                backend._shutdown()
        return results

    out = run(scenario())
    assert out["continuous"]["seq"] == 1 and out["continuous"]["play"] == 0, out
    assert out["continuous"]["starts"] == 1 and out["continuous"]["ends"] == 1
    # 开关 False：旧逐句路径，合成→播放交替（每次 play 时相对本模式起点已合成 1、2 句）
    assert out["per_sentence"]["seq"] == 0, out
    assert out["per_sentence"]["play"] == 2, out
    per_base = out["per_sentence"]["base"]
    per_deltas = [count - per_base for count in out["per_sentence"]["play_counts"]]
    assert per_deltas == [1, 2], out["per_sentence"]["play_counts"]
    assert out["per_sentence"]["starts"] == 2 and out["per_sentence"]["ends"] == 2
    print("  [D-006i] 开关：True→play_sequence×1（队列 2 段）/ Start×1 End×1；"
          "False→play()×2，每次 play 时已合成句数增量="
          f"{per_deltas}")


# --------------------------------------------------------------------------- #
# D-006k：hybrid 播放模式（首段就绪即开播，后续边播边续；默认）
# --------------------------------------------------------------------------- #
async def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.01) -> bool:
    """异步等待条件成立（自证/打断用例用；不忙等 CPU）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


def test_hybrid_starts_on_first_segment_then_appends_while_playing() -> None:
    """hybrid（**预取=1**，D-006k 旧行为）：段1 就绪就开播，后续段在播放期间 append，at 连续。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            assert backend._playback_mode == "hybrid", backend._playback_mode
            # 本用例验收「不预取」时的边播边续机制（新默认预取 2 段见 D-006o 用例）
            backend._hybrid_prefetch_segments = 1
            synth_done = _patch_synth(backend, {          # 段1 快、段2/3 慢（长尾）
                BATCH_SENTENCES[0]: 0.03,
                BATCH_SENTENCES[1]: 0.25,
                BATCH_SENTENCES[2]: 0.30,
            }, duration=0.5)
            # 合成被 patch 成假实现后，自证的「已合成句数」以假合成完成数为准
            recorder._synth_counter = lambda: len(synth_done)
            listener = RecordingListener()
            backend.subscribe(listener)
            t0 = time.perf_counter()
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES]
            )
            end_t = time.perf_counter()
            live_calls = list(recorder.live_calls)
            stream = live_calls[0][1] if live_calls else None
            outcome = {
                "played": played,
                "t0": t0,
                "end_t": end_t,
                "live_calls": live_calls,
                "stream": stream,
                "starts": listener.timed(SpeakStart),
                "ends": listener.of(SpeakEnd),
                "frames": listener.of(LipFrame),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 3
    assert len(out["live_calls"]) == 1, "hybrid 应只开一条连续播放流"
    _t_open, stream, synth_at_start = out["live_calls"][0]
    assert synth_at_start == 1, f"首段就绪就开播，此刻已合成 {synth_at_start} 句（应=1）"
    assert len(stream.appends) == 2 and stream.finished is True, "段2/段3 应边播边续追加"
    assert stream.all_texts == list(BATCH_SENTENCES), stream.all_texts   # 段序不错
    first_audio = out["starts"][0][0]
    first_audio_ms = (first_audio - out["t0"]) * 1000.0
    assert first_audio_ms < 450.0, f"首音 {first_audio_ms:.0f} ms（all_ready 要等 ~350ms 长尾）"
    for stamp, _text, _count in stream.appends:      # append 都发生在播放期间
        assert first_audio < stamp < out["end_t"], (first_audio, stamp, out["end_t"])
    ats = [frame.at for frame in out["frames"]]
    assert ats and ats[-1] > 1.0, ats[-1]            # 3 段 ×0.5s 都播了
    assert all(b > a for a, b in zip(ats, ats[1:])), "at 倒退"
    assert sum(stream.gaps_ms) < 100.0, f"段2/3 应赶在前段播完前就绪：{stream.gaps_ms}"
    assert len(out["starts"]) == 1 and len(out["ends"]) == 1
    assert out["ends"][0].interrupted is False
    append_ms = [round((stamp - first_audio) * 1000) for stamp, _t, _c in stream.appends]
    print(f"  [D-006k] hybrid 首段就绪即开播：首音={first_audio_ms:.0f}ms"
          f"（合成延迟 30/250/300ms，all_ready 会等 ~350ms）；播放中 append={append_ms}ms；"
          f"at={ats[0]:.3f}..{ats[-1]:.3f}s 长尾等待={sum(stream.gaps_ms):.0f}ms")


def test_hybrid_waits_for_late_segment_without_dropping() -> None:
    """hybrid（**预取=1**）：段2 就绪晚于段1 播完 → 播放器等它（唯一空隙），无丢段、at 连续。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            backend._hybrid_prefetch_segments = 1             # 验「已开播后等长尾」路径
            _patch_synth(backend, {
                BATCH_SENTENCES[0]: 0.03,
                BATCH_SENTENCES[1]: 0.9,                  # 段2 长尾 > 段1 时长 0.35s
            }, duration=0.35)
            listener = RecordingListener()
            backend.subscribe(listener)
            t0 = time.perf_counter()
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES[:2]]
            )
            live_calls = list(recorder.live_calls)
            stream = live_calls[0][1] if live_calls else None
            outcome = {
                "played": played,
                "t0": t0,
                "stream": stream,
                "frames": listener.of(LipFrame),
                "ends": listener.of(SpeakEnd),
                "last_at": listener.of(LipFrame)[-1].at if listener.of(LipFrame) else 0.0,
            }
            backend._shutdown()
            return outcome

    capture = _LogCapture()                                   # 断言「合成长尾等待」日志口径
    logger = logging.getLogger("voice.speak")
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(capture)
    try:
        out = run(scenario())
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)
    stream = out["stream"]
    assert out["played"] == 2, "长尾也不许丢段"
    assert len(stream.appends) == 1
    assert stream.gaps_ms and sum(stream.gaps_ms) >= 250.0, f"应有长尾等待空档：{stream.gaps_ms}"
    logged = capture.messages()
    assert "hybrid 等待下一段" in logged and "合成长尾" in logged, logged
    assert out["last_at"] > 0.9, out["last_at"]              # 两段都播（0.35 + 空隙 + 0.35）
    assert len(out["ends"]) == 1 and out["ends"][0].interrupted is False
    ats = [frame.at for frame in out["frames"]]
    assert all(b > a for a, b in zip(ats, ats[1:])), "at 在等待空档里也必须连续（不许倒退）"
    print(f"  [D-006k] hybrid 长尾等待：段2 晚 {sum(stream.gaps_ms):.0f}ms 就绪 → 播放器等它后继续，"
          f"无丢段（at={ats[0]:.3f}..{ats[-1]:.3f}s）")


def test_hybrid_skips_failed_segment() -> None:
    """hybrid：中间某句合成失败 → 只跳过该句，其余边播边续。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            _patch_synth(backend, {
                BATCH_SENTENCES[0]: 0.02,
                BATCH_SENTENCES[2]: 0.1,
            }, duration=0.2, fail_texts=(BATCH_SENTENCES[1],))
            listener = RecordingListener()
            backend.subscribe(listener)
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES]
            )
            live_calls = list(recorder.live_calls)
            outcome = {
                "played": played,
                "stream": live_calls[0][1] if live_calls else None,
                "starts": len(listener.of(SpeakStart)),
                "ends": listener.of(SpeakEnd),
                "skip": backend.stats["last_skip_reason"],
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 2 and out["stream"] is not None
    assert out["stream"].all_texts == [BATCH_SENTENCES[0], BATCH_SENTENCES[2]]
    assert "synth" in out["skip"] and "模拟合成失败" in out["skip"], out["skip"]
    assert out["starts"] == 1 and len(out["ends"]) == 1
    assert out["ends"][0].interrupted is False
    print(f"  [D-006k] hybrid 中句失败跳过：实播 {out['played']} 段，"
          f"段序={out['stream'].all_texts}，skip={out['skip']}")


def test_hybrid_abort_during_playback_ends_interrupted() -> None:
    """hybrid：播放中 abort → 尽快停、End interrupted、帧冻结。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            _patch_synth(backend, {text: 0.02 for text in BATCH_SENTENCES}, duration=2.0)
            listener = RecordingListener()
            backend.subscribe(listener)
            task = asyncio.create_task(
                backend.speak_batch([SpeakRequest(text=t) for t in BATCH_SENTENCES])
            )
            assert await _wait_until(lambda: len(listener.of(LipFrame)) >= 2), "还没开播就 abort"
            t_abort = time.perf_counter()
            await backend.abort(reason="test-hybrid-abort")
            await asyncio.wait_for(task, timeout=2.0)
            abort_ms = (time.perf_counter() - t_abort) * 1000.0
            frames_at_return = len(listener.of(LipFrame))
            await asyncio.sleep(0.2)
            outcome = {
                "abort_ms": abort_ms,
                "ends": listener.of(SpeakEnd),
                "starts": len(listener.of(SpeakStart)),
                "frames_at_return": frames_at_return,
                "frames_after": len(listener.of(LipFrame)),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["abort_ms"] < 300.0, f"abort 到 speak_batch 返回 {out['abort_ms']:.0f} ms"
    assert out["starts"] == 1 and len(out["ends"]) == 1, out
    assert out["ends"][0].interrupted is True
    assert out["frames_after"] == out["frames_at_return"], "打断后还有口型帧"
    print(f"  [D-006k] hybrid 播放中 abort：返回={out['abort_ms']:.0f}ms "
          f"End.interrupted={out['ends'][0].interrupted} 帧冻结@{out['frames_at_return']}")


def test_hybrid_abort_during_long_tail_gap() -> None:
    """hybrid：段1 播完、段2 还在长尾（播放器写静音等待中）时 abort → 尽快停、End interrupted。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            backend._hybrid_prefetch_segments = 1             # 要先进「已开播，等长尾」状态
            _patch_synth(backend, {
                BATCH_SENTENCES[0]: 0.02,
                BATCH_SENTENCES[1]: 1.5,
                BATCH_SENTENCES[2]: 1.5,
            }, duration=0.3)
            listener = RecordingListener()
            backend.subscribe(listener)
            task = asyncio.create_task(
                backend.speak_batch([SpeakRequest(text=t) for t in BATCH_SENTENCES])
            )

            def _in_gap() -> bool:
                calls = recorder.live_calls
                return bool(calls) and calls[0][1].underrun_frames > 0

            assert await _wait_until(_in_gap), "还没进入长尾等待空档"
            t_abort = time.perf_counter()
            await backend.abort(reason="test-hybrid-gap-abort")
            await asyncio.wait_for(task, timeout=2.0)
            abort_ms = (time.perf_counter() - t_abort) * 1000.0
            frames_at_return = len(listener.of(LipFrame))
            await asyncio.sleep(0.15)
            outcome = {
                "abort_ms": abort_ms,
                "ends": listener.of(SpeakEnd),
                "starts": len(listener.of(SpeakStart)),
                "frames_at_return": frames_at_return,
                "frames_after": len(listener.of(LipFrame)),
                "appends": len(recorder.live_calls[0][1].appends) if recorder.live_calls else -1,
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["abort_ms"] < 300.0, f"长尾等待中 abort 到返回 {out['abort_ms']:.0f} ms"
    assert out["starts"] == 1 and len(out["ends"]) == 1, out
    assert out["ends"][0].interrupted is True
    assert out["frames_after"] == out["frames_at_return"], "打断后还有口型帧"
    print(f"  [D-006k] hybrid 长尾等待中 abort：返回={out['abort_ms']:.0f}ms "
          f"End.interrupted=True 帧冻结@{out['frames_at_return']}")


def test_playback_mode_config_and_sequential_fallback() -> None:
    """``voice.playback_mode``：hybrid 默认；all_ready/sequential 可配；坏值回落 hybrid。"""
    assert service_speak._resolve_playback_mode("hybrid") == "hybrid"
    assert service_speak._resolve_playback_mode("ALL_READY") == "all_ready"
    assert service_speak._resolve_playback_mode("sequential") == "sequential"
    assert service_speak._resolve_playback_mode("bogus") == "hybrid"
    assert service_speak._resolve_playback_mode(None) == "hybrid"
    with FakeGsvServer(mode="ok") as fake:
        for configured, expected in (
            ("hybrid", "hybrid"),
            ("all_ready", "all_ready"),
            ("sequential", "sequential"),
            ("bogus", "hybrid"),
        ):
            backend = service_speak.GsvSpeakBackend(
                FakeCfg({
                    "models": {"active_character": "mashiro"},
                    "tts": {"min_chars": 4},
                    "voice": {"playback_mode": configured},
                }),
                client=make_fake_client(fake), translator=FakeTranslator(),
                player=make_player(realtime=False), warmup=False,
            )
            assert backend._playback_mode == expected, (configured, backend._playback_mode)
            backend._shutdown()

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            backend = _pin_playback_mode(make_fake_backend(fake, player=recorder), "sequential")
            listener = RecordingListener()
            backend.subscribe(listener)
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES]
            )
            outcome = {
                "played": played,
                "play": len(recorder.play_calls),
                "seq": len(recorder.sequence_calls),
                "live": len(recorder.live_calls),
                "starts": len(listener.of(SpeakStart)),
                "ends": len(listener.of(SpeakEnd)),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 3 and out["play"] == 3, out
    assert out["seq"] == 0 and out["live"] == 0, "sequential 不该走批量播放路径"
    assert out["starts"] == 3 and out["ends"] == 3, "逐句 = 每句一对 Start/End"
    print(f"  [D-006k] sequential 回退：play()×{out['play']} Start/End={out['starts']}/{out['ends']}")
    # 配置键：make_fake_backend 默认 FakeCfg 没有该键 → hybrid
    with FakeGsvServer(mode="ok") as fake:
        default_backend = make_fake_backend(fake)
        assert default_backend._playback_mode == "hybrid"
        default_backend._shutdown()


def test_integrate_uses_hybrid_by_default() -> None:
    """integrate 现分流不动（continuous_playback=True → speak_batch）；service 内部默认 hybrid。"""
    from host.integrate import Integration                    # noqa: PLC0415

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)     # 不 pin：默认 hybrid
            listener = RecordingListener()
            backend.subscribe(listener)
            integration = Integration(FakeCfg({
                "voice": {"continuous_playback": True, "split_max_chars": 30},
                "models": {"active_character": "mashiro"},
            }))
            integration.tts = backend
            integration._tts_enabled = True
            integration._tts_ready = True
            await integration._speak_reply(
                "今日はいい天気ですね。明日も元気でいきましょう。",
                speed=1.0, trace="d006k", turn_no=1,
            )
            outcome = {
                "live": len(recorder.live_calls),
                "seq": len(recorder.sequence_calls),
                "play": len(recorder.play_calls),
                "starts": len(listener.of(SpeakStart)),
                "ends": len(listener.of(SpeakEnd)),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["live"] == 1, out
    assert out["seq"] == 0 and out["play"] == 0
    assert out["starts"] == 1 and out["ends"] == 1
    print(f"  [D-006k] integrate 默认走 hybrid：start_stream×1 Start×1 End×1")


# --------------------------------------------------------------------------- #
# D-006o：hybrid 预取 2 段再开播 + 翻译并行 / 合成串行（修「个别句子空隙」）
# --------------------------------------------------------------------------- #
class _ConcurrencyTranslator:
    """假翻译器：记录**翻译并发峰值**（自证阶段 A 并行）；固定延迟后返回固定日语。"""

    name = "fake-concurrency-translator"

    def __init__(self, delay: float = 0.12, output: str = "今日はいい天気ですね。") -> None:
        self.delay = float(delay)
        self.output = output
        self.active = 0
        self.peak = 0
        self.calls = 0
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return True

    def translate(self, text: str, *, timeout_s: float | None = None) -> str:
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls += 1
        try:
            time.sleep(self.delay)
            return self.output
        finally:
            with self._lock:
                self.active -= 1

    def status_text(self) -> str:
        return "假翻译器（并发自证用，不联网）"


def test_hybrid_prefetch_waits_two_segments_before_start() -> None:
    """D-006o 预取：第二句延迟 800ms → **两句都就绪才开播**，不超时、句间零空隙。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            assert backend._hybrid_prefetch_segments == 2, backend._hybrid_prefetch_segments
            assert backend._hybrid_prefetch_timeout_ms == 1500
            synth_done = _patch_synth(backend, {
                BATCH_SENTENCES[0]: 0.03,
                BATCH_SENTENCES[1]: 0.8,                  # 第二句延迟 800ms（< 1500ms 超时）
            }, duration=1.0)
            recorder._synth_counter = lambda: len(synth_done)
            listener = RecordingListener()
            backend.subscribe(listener)
            t0 = time.perf_counter()
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES[:2]]
            )
            live_calls = list(recorder.live_calls)
            stream = live_calls[0][1] if live_calls else None
            starts = listener.timed(SpeakStart)
            outcome = {
                "played": played,
                "t0": t0,
                "live_calls": live_calls,
                "stream": stream,
                "synth_done": [stamp for _text, stamp in synth_done],
                "first_audio_ms": (starts[0][0] - t0) * 1000.0 if starts else None,
                "ends": listener.of(SpeakEnd),
                "frames": listener.of(LipFrame),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 2
    _t_open, stream, synth_at_start = out["live_calls"][0]
    assert synth_at_start == 2, f"预取 2 段：开播时两句都应合成完（实际 {synth_at_start} 句）"
    # 开播不早于第二句合成完成；且没有等到超时
    assert _t_open >= out["synth_done"][1] - 0.01, (_t_open, out["synth_done"])
    assert 780.0 <= out["first_audio_ms"] < 2300.0, out["first_audio_ms"]
    assert stream.all_texts == list(BATCH_SENTENCES[:2])
    assert sum(stream.gaps_ms) == 0.0, f"预取 2 段后再开播应零空隙：{stream.gaps_ms}"
    assert len(out["ends"]) == 1 and out["ends"][0].interrupted is False
    ats = [frame.at for frame in out["frames"]]
    assert ats and ats[-1] > 1.4, ats[-1]
    print(f"  [D-006o] hybrid 预取 2 段：第二句 800ms 才就绪 → 开播等它，"
          f"首音={out['first_audio_ms']:.0f}ms，长尾等待={sum(stream.gaps_ms):.0f}ms（零空隙）")


def test_hybrid_prefetch_timeout_opens_with_partial_ready() -> None:
    """D-006o 超时：第二句 3000ms 长尾 → 1500ms 超时后先开播，后续段 append 不丢段。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=True), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            synth_done = _patch_synth(backend, {
                BATCH_SENTENCES[0]: 0.03,
                BATCH_SENTENCES[1]: 3.0,                  # 第二句 3s 长尾 > 1500ms 超时
            }, duration=0.6)
            recorder._synth_counter = lambda: len(synth_done)
            listener = RecordingListener()
            backend.subscribe(listener)
            t0 = time.perf_counter()
            played = await backend.speak_batch(
                [SpeakRequest(text=text) for text in BATCH_SENTENCES[:2]]
            )
            live_calls = list(recorder.live_calls)
            stream = live_calls[0][1] if live_calls else None
            starts = listener.timed(SpeakStart)
            outcome = {
                "played": played,
                "t0": t0,
                "live_calls": live_calls,
                "stream": stream,
                "synth_done": [stamp for _text, stamp in synth_done],
                "first_audio_ms": (starts[0][0] - t0) * 1000.0 if starts else None,
                "ends": listener.of(SpeakEnd),
                "frames": listener.of(LipFrame),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 2, "超时开播后长尾段也必须播（不丢段）"
    _t_open, stream, synth_at_start = out["live_calls"][0]
    assert synth_at_start == 1, f"超时开播时只应就绪 1 段（实际 {synth_at_start}）"
    assert 1400.0 <= out["first_audio_ms"] < 2600.0, out["first_audio_ms"]
    assert out["first_audio_ms"] < (out["synth_done"][1] - out["t0"]) * 1000.0, \
        "超时后应早于第二句就绪就开播"
    assert len(stream.appends) == 1, "长尾段应在播放期间 append"
    assert sum(stream.gaps_ms) >= 300.0, f"长尾段没赶上会留空隙（物理下限）：{stream.gaps_ms}"
    assert len(out["ends"]) == 1 and out["ends"][0].interrupted is False
    print(f"  [D-006o] hybrid 预取超时：等 1500ms 只就绪 1/2 段 → 先开播（首音"
          f"{out['first_audio_ms']:.0f}ms），长尾段后追加；空隙={sum(stream.gaps_ms):.0f}ms（物理下限）")


def test_hybrid_single_sentence_starts_immediately() -> None:
    """D-006o 单句：不预取、立即开播（只有 1 句时预取无从等）。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            backend = make_fake_backend(fake, player=recorder)
            _patch_synth(backend, {BATCH_SENTENCES[0]: 0.03}, duration=0.25)
            listener = RecordingListener()
            backend.subscribe(listener)
            t0 = time.perf_counter()
            played = await backend.speak_batch([SpeakRequest(text=BATCH_SENTENCES[0])])
            starts = listener.timed(SpeakStart)
            live_calls = list(recorder.live_calls)
            outcome = {
                "played": played,
                "live_calls": live_calls,
                "first_audio_ms": (starts[0][0] - t0) * 1000.0 if starts else None,
                "ends": listener.of(SpeakEnd),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 1
    assert len(out["live_calls"]) == 1
    _t_open, stream, _count = out["live_calls"][0]
    assert stream.appends == [], "单句没有后续段可 append"
    assert out["first_audio_ms"] < 500.0, f"单句应立即开播：{out['first_audio_ms']:.0f}ms"
    assert len(out["ends"]) == 1 and out["ends"][0].interrupted is False
    print(f"  [D-006o] hybrid 单句立即开播：首音={out['first_audio_ms']:.0f}ms（不等待）")


def test_translate_parallel_synth_serial_limits() -> None:
    """D-006o 分离限流：翻译并发峰值 ≥2（阶段 A 并行），合成并发峰值 =1（阶段 B 串行按句序）。"""

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok") as fake:
            translator = _ConcurrencyTranslator(delay=0.12)
            recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
            backend = make_fake_backend(fake, translator=translator, player=recorder)
            backend._playback_mode = "all_ready"              # 只验预合成阶段，与播放编排无关
            backend._batch_concurrency = 1                    # 真机配置：合成 1 路（GSV 单模型最优）
            assert backend._translate_concurrency == 2
            synth_active = 0
            synth_peak = 0
            synth_order: list[str] = []

            async def fake_synth(japanese, req, generation):
                nonlocal synth_active, synth_peak
                synth_active += 1
                synth_peak = max(synth_peak, synth_active)
                synth_order.append(str(req.text))
                try:
                    await asyncio.sleep(0.08)
                    return make_wav([("tone", 0.1)])
                finally:
                    synth_active -= 1

            backend._synth = fake_synth                     # type: ignore[method-assign]
            chinese = ["你，晚上好呀。", "今天上课累不累呢？", "明天也要一起加油哦。"]
            played = await backend.speak_batch([SpeakRequest(text=text) for text in chinese])
            outcome = {
                "played": played,
                "translate_peak": translator.peak,
                "translate_calls": translator.calls,
                "synth_peak": synth_peak,
                "synth_order": synth_order,
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["played"] == 3
    assert out["translate_calls"] == 3
    assert out["translate_peak"] >= 2, f"翻译应并行（峰值≥2）：{out['translate_peak']}"
    assert out["synth_peak"] == 1, f"合成应串行（峰值=1）：{out['synth_peak']}"
    assert out["synth_order"] == ["你，晚上好呀。", "今天上课累不累呢？", "明天也要一起加油哦。"], \
        out["synth_order"]
    print(f"  [D-006o] 分离限流：翻译并发峰值={out['translate_peak']}（阶段A 并行），"
          f"合成并发峰值={out['synth_peak']}（阶段B 串行且按句序）")


def test_hybrid_prefetch_config_defaults_and_clamp() -> None:
    """D-006o 配置：预取段数/超时/翻译并发 缺省 2/1500/2，可覆盖且钳制。"""
    with FakeGsvServer(mode="ok") as fake:
        default_backend = make_fake_backend(fake)
        assert default_backend._hybrid_prefetch_segments == 2
        assert default_backend._hybrid_prefetch_timeout_ms == 1500
        assert default_backend._translate_concurrency == 2
        default_backend._shutdown()

        configured = service_speak.GsvSpeakBackend(
            FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"min_chars": 4},
                "voice": {
                    "hybrid_prefetch_segments": 3,
                    "hybrid_prefetch_timeout_ms": 800,
                    "translate_concurrency": 3,
                },
            }),
            client=make_fake_client(fake), translator=FakeTranslator(),
            player=make_player(realtime=False), warmup=False,
        )
        assert (configured._hybrid_prefetch_segments,
                configured._hybrid_prefetch_timeout_ms,
                configured._translate_concurrency) == (3, 800, 3)
        configured._shutdown()

        clamped = service_speak.GsvSpeakBackend(
            FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"min_chars": 4},
                "voice": {
                    "hybrid_prefetch_segments": 99,
                    "hybrid_prefetch_timeout_ms": -5,
                    "translate_concurrency": 0,
                },
            }),
            client=make_fake_client(fake), translator=FakeTranslator(),
            player=make_player(realtime=False), warmup=False,
        )
        assert (clamped._hybrid_prefetch_segments,
                clamped._hybrid_prefetch_timeout_ms,
                clamped._translate_concurrency) == (4, 0, 1)
        clamped._shutdown()
    print("  [D-006o] 配置：缺省 2/1500/2；覆盖 3/800/3 生效；坏值钳到 4/0/1")


# --------------------------------------------------------------------------- #
# 2026-12-15：不分句（V5 整段同一个 style_caption）
# --------------------------------------------------------------------------- #
class _FakeV5Handler(BaseHTTPRequestHandler):
    """Irodori v5 OpenAI 兼容端点的最小假服务（/health + /v1/audio/speech）。"""

    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> "_FakeV5Server":
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt: str, *args: object) -> None:
        logging.getLogger("test.fake-v5").debug("[fake-v5] " + fmt, *args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path != "/health":
            self._send(404, b'{"error":"not found"}', "application/json")
            return
        body = json.dumps({
            "status": "ok",
            "runtime": {"loaded": True, "checkpoint": "fake-v5"},
        }).encode("utf-8")
        self._send(200, body, "application/json; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        if path != "/v1/audio/speech":
            self._send(404, b'{"error":"not found"}', "application/json")
            return
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            payload = {"_raw": raw[:200].decode("utf-8", "replace")}
        fake = self.fake
        with fake.lock:
            fake.requests.append(payload)
        self._send(200, fake.wav_bytes, "audio/wav")


class _FakeV5Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _FakeV5Handler)
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.wav_bytes = make_wav([("tone", 0.25)])
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        return f"http://{host}:{port}"

    def start(self) -> "_FakeV5Server":
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self.serve_forever, name="fake-v5-server", daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        with contextlib.suppress(Exception):
            self.shutdown()
        with contextlib.suppress(Exception):
            self.server_close()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def __enter__(self) -> "_FakeV5Server":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()


def test_integrate_no_split_config_and_gsv_split_default() -> None:
    """gsv 默认仍按句；``voice.split_max_chars<=0`` 或 ``tts.backend=irodori-v5`` → 整段 1 次。"""
    from host.integrate import Integration                    # noqa: PLC0415

    text = "今日はいい天気ですね。明日も元気でいきましょう。"
    expected = splitter.split_sentences(text, max_chars=30)
    assert len(expected) >= 2, expected

    async def scenario() -> dict:
        out: dict[str, dict] = {}
        cases = (
            ("gsv_default_split",
             {"voice": {"continuous_playback": True, "split_max_chars": 30}}),
            ("gsv_config_off",
             {"voice": {"continuous_playback": True, "split_max_chars": 0}}),
            ("v5_config_off",
             {"voice": {"continuous_playback": True, "split_max_chars": 30},
              "tts": {"backend": "irodori-v5"}}),
        )
        for label, extra in cases:
            with FakeGsvServer(mode="ok", pattern=(("tone", 0.25),)) as fake:
                recorder = _RecordingPlayer(make_player(realtime=False), fake.tts_count)
                backend = make_fake_backend(fake, player=recorder)
                listener = RecordingListener()
                backend.subscribe(listener)
                cfg: dict = {"models": {"active_character": "mashiro"},
                             "tts": {"min_chars": 4}}
                for key, value in extra.items():
                    cfg[key] = {**cfg.get(key, {}), **value}
                integration = Integration(FakeCfg(cfg))
                integration.tts = backend
                integration._tts_enabled = True
                integration._tts_ready = True
                capture = _LogCapture()
                integr_log = logging.getLogger("host.integrate")
                old_level = integr_log.level
                integr_log.setLevel(logging.INFO)
                integr_log.addHandler(capture)
                try:
                    spoke = await integration._speak_reply(
                        text, speed=1.0, trace=label, turn_no=1,
                    )
                finally:
                    integr_log.removeHandler(capture)
                    integr_log.setLevel(old_level)
                payloads = [dict(p) for p in fake.tts_payloads]
                out[label] = {
                    "spoke": spoke,
                    "requests": len(payloads),
                    "texts": [p.get("text") for p in payloads],
                    "starts": len(listener.of(SpeakStart)),
                    "ends": len(listener.of(SpeakEnd)),
                    "frames": len(listener.of(LipFrame)),
                    "logs": capture.messages(),
                }
                backend._shutdown()
        return out

    out = run(scenario())
    default = out["gsv_default_split"]
    assert default["requests"] == len(expected), default
    assert default["texts"] == expected, default
    assert default["spoke"] == len(expected), default
    assert "不分句：整段一次合成" not in default["logs"], default["logs"]

    for label in ("gsv_config_off", "v5_config_off"):
        case = out[label]
        assert case["requests"] == 1, (label, case)
        assert case["texts"] == [text], (label, case)
        assert case["spoke"] == 1, (label, case)
        assert case["starts"] == 1 and case["ends"] == 1, (label, case)
        assert case["frames"] > 0, (label, case)
        assert "不分句：整段一次合成" in case["logs"], (label, case["logs"])
    print("  [no-split] gsv 默认仍按句；split_max_chars=0 / tts.backend=irodori-v5 "
          "→ 1 次合成、整段文本、1 对 Start/End、口型帧照发")


def test_integrate_irodori_v5_backend_sends_whole_text_once() -> None:
    """真正的 V5 后端：不配 split_max_chars=0 也默认整段；一次 POST、整个 input、同一 style。"""
    from host.integrate import Integration                    # noqa: PLC0415
    from host.voice import irodori                           # noqa: PLC0415

    text = "今日はいい天気ですね。明日も元気でいきましょう。"

    async def scenario() -> dict:
        with _FakeV5Server() as server:
            listener = RecordingListener()
            backend = irodori.IrodoriV5SpeakBackend(
                FakeCfg({
                    "models": {"active_character": "mashiro"},
                    "tts": {"min_chars": 4, "voice_id": "mashiro",
                            "style_caption": "テスト用スタイル"},
                    "voice": {"continuous_playback": True, "split_max_chars": 30},
                }),
                endpoint=server.base_url,
                translator=FakeTranslator(),
                player=make_player(realtime=False),
                warmup=False,
            )
            backend.subscribe(listener)
            # Integration 的 cfg 故意不写 tts.backend：走「后端 name」识别 V5 默认不分句。
            integration = Integration(FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"min_chars": 4},
                "voice": {"continuous_playback": True, "split_max_chars": 30},
            }))
            integration.tts = backend
            integration._tts_enabled = True
            integration._tts_ready = True
            spoke = await integration._speak_reply(
                text, speed=1.2, trace="v5-whole", turn_no=1,
            )
            starts = listener.of(SpeakStart)
            ends = listener.of(SpeakEnd)
            frames = listener.of(LipFrame)
            outcome = {
                "requests": len(server.requests),
                "payloads": [dict(p) for p in server.requests],
                "spoke": spoke,
                "starts": len(starts),
                "start_texts": [s.text for s in starts],
                "ends": len(ends),
                "frames": len(frames),
                "ats": [f.at for f in frames],
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["requests"] == 1, out
    payload = out["payloads"][0]
    assert payload["input"] == text, payload
    assert payload["irodori"]["style_caption"] == "テスト用スタイル", payload
    assert payload["speed"] == 1.2, payload
    assert out["spoke"] == 1 and out["starts"] == 1 and out["ends"] == 1, out
    assert out["start_texts"] == [text], out
    assert out["frames"] > 0, out
    assert all(b > a for a, b in zip(out["ats"], out["ats"][1:])), out["ats"]
    print(f"  [no-split] irodori-v5 默认整段：POST×{out['requests']} "
          f"input={payload['input']!r} frames={out['frames']}")


def test_integrate_emotion_maps_to_v5_style_caption() -> None:
    """brain 情绪 → V5 style_caption：happy 用映射；未知/空情绪回落到 tts.style_caption。"""
    from host.integrate import Integration                    # noqa: PLC0415
    from host.voice import irodori                           # noqa: PLC0415
    from host.voice.style_caption import V5_STYLE_BY_EMOTION  # noqa: PLC0415

    async def scenario() -> dict:
        with _FakeV5Server() as server:
            backend = irodori.IrodoriV5SpeakBackend(
                FakeCfg({
                    "models": {"active_character": "mashiro"},
                    "tts": {"min_chars": 4, "voice_id": "mashiro",
                            "style_caption": "FALLBACK-STYLE"},
                    "voice": {"continuous_playback": True, "split_max_chars": 30},
                }),
                endpoint=server.base_url,
                translator=FakeTranslator(),
                player=make_player(realtime=False),
                warmup=False,
            )
            integration = Integration(FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"style_caption": "FALLBACK-STYLE"},
                "voice": {"continuous_playback": True, "split_max_chars": 30},
            }))
            integration.tts = backend
            integration._tts_enabled = True
            integration._tts_ready = True
            cases = (
                ("happy", "今日はいい天気ですね。", {"emotion": "happy", "tts_rate": 1.12}),
                ("unknown", "今日はいい天気ですね。", {"emotion": "nope", "tts_rate": 1.0}),
                ("missing", "今日はいい天気ですね。", {}),
                ("happy_q", "これでいいの？", {"emotion": "happy", "tts_rate": 1.12}),
                ("happy_stutter", "えっと、あの……", {"emotion": "happy", "tts_rate": 1.12}),
            )
            captions: dict[str, str] = {}
            speeds: dict[str, float] = {}
            for label, text, emotion in cases:
                await integration._speak_or_skip(
                    text, {"emotion": emotion}, trace=label, turn_no=1,
                )
                payload = server.requests[-1]
                captions[label] = payload["irodori"]["style_caption"]
                speeds[label] = float(payload.get("speed", -1))
            backend._shutdown()
            return {"captions": captions, "speeds": speeds}

    out = run(scenario())
    caps = out["captions"]
    assert caps["happy"] == V5_STYLE_BY_EMOTION["happy"], caps
    assert caps["unknown"] == "FALLBACK-STYLE", caps
    assert caps["missing"] == "FALLBACK-STYLE", caps
    assert caps["happy_q"] == V5_STYLE_BY_EMOTION["happy"] + "、語尾を上げて", caps
    assert "口ごもりがちな" in caps["happy_stutter"], caps
    # v5：语速交给 caption，speed 固定 1.0（不叠乘）
    assert all(abs(v - 1.0) < 1e-9 for v in out["speeds"].values()), out["speeds"]
    print(f"  [style] happy→{caps['happy']!r}；疑问→{caps['happy_q']!r}；"
          f"未知/缺失→回落 {caps['unknown']!r}；speed=1.0")


def test_integrate_no_split_boundaries_do_not_synthesize() -> None:
    """整段路径的边界：空/纯空白/过短/固定短句 不被误发合成，正常整段仍能播。"""
    from host.integrate import Integration                    # noqa: PLC0415

    async def scenario() -> dict:
        with FakeGsvServer(mode="ok", pattern=(("tone", 0.25),)) as fake:
            backend = make_fake_backend(fake, player=make_player(realtime=False))
            listener = RecordingListener()
            backend.subscribe(listener)
            integration = Integration(FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"min_chars": 4},
                "voice": {"continuous_playback": True, "split_max_chars": 0},
            }))
            integration.tts = backend
            integration._tts_enabled = True
            integration._tts_ready = True
            out: dict[str, dict] = {}
            samples = (
                ("empty", ""),
                ("spaces", "   \n\t "),
                ("too_short", "好的。"),           # 2 字 < tts.min_chars=4
                ("fixed_short", "嗯。"),            # policy check1 固定短句
                ("normal", "今日はいい天気ですね。明日も元気でいきましょう。"),
            )
            for label, txt in samples:
                requests0 = fake.tts_count()
                starts0 = len(listener.of(SpeakStart))
                ends0 = len(listener.of(SpeakEnd))
                frames0 = len(listener.of(LipFrame))
                spoke = await integration._speak_reply(
                    txt, speed=1.0, trace=label, turn_no=1,
                )
                out[label] = {
                    "spoke": spoke,
                    "requests": fake.tts_count() - requests0,
                    "starts": len(listener.of(SpeakStart)) - starts0,
                    "ends": len(listener.of(SpeakEnd)) - ends0,
                    "frames": len(listener.of(LipFrame)) - frames0,
                }
            backend._shutdown()
            return out

    out = run(scenario())
    for label in ("empty", "spaces", "too_short", "fixed_short"):
        case = out[label]
        assert case["spoke"] == 0, (label, case)
        assert case["requests"] == 0, (label, case)
        assert case["starts"] == 0 and case["ends"] == 0 and case["frames"] == 0, \
            (label, case)
    normal = out["normal"]
    assert normal["spoke"] == 1 and normal["requests"] == 1, normal
    assert normal["starts"] == 1 and normal["ends"] == 1 and normal["frames"] > 0, normal
    print("  [no-split] 边界：空/纯空白/过短/固定短句 → 0 合成 0 口型；正常整段 → 1 次合成+口型")


def test_integrate_no_split_single_long_request_abort() -> None:
    """不分句的单个长请求仍可被 abort 快速打断（close_active 生效、不补发事件）。"""
    from host.integrate import Integration                    # noqa: PLC0415

    async def scenario() -> dict:
        with FakeGsvServer(
            mode="slow", pattern=(("tone", 10.0),), chunk_delay_s=0.05,
        ) as fake:
            backend = make_fake_backend(fake, translator=FakeTranslator())
            listener = RecordingListener()
            backend.subscribe(listener)
            integration = Integration(FakeCfg({
                "models": {"active_character": "mashiro"},
                "tts": {"min_chars": 4},
                "voice": {"continuous_playback": True, "split_max_chars": 0},
            }))
            integration.tts = backend
            integration._tts_enabled = True
            integration._tts_ready = True
            task = asyncio.create_task(integration._speak_reply(
                "あ" * 30, speed=1.0, trace="nosplit-abort", turn_no=1,
            ))
            got = await asyncio.get_running_loop().run_in_executor(
                None, fake.first_chunk_sent.wait, 5.0,
            )
            aborted_at = time.perf_counter()
            await backend.abort(reason="test-nosplit-abort")
            spoke = await asyncio.wait_for(task, timeout=2.0)
            return_ms = (time.perf_counter() - aborted_at) * 1000.0
            await asyncio.sleep(0.1)
            outcome = {
                "got_chunk": bool(got),
                "spoke": spoke,
                "return_ms": return_ms,
                "closed_early": fake.closed_early,
                "starts": len(listener.of(SpeakStart)),
                "ends": len(listener.of(SpeakEnd)),
                "frames": len(listener.of(LipFrame)),
                "requests": fake.tts_count(),
            }
            backend._shutdown()
            return outcome

    out = run(scenario())
    assert out["got_chunk"], "假服务还没开始慢流就 abort 了"
    assert out["requests"] == 1, out
    assert out["spoke"] == 0, out
    assert out["return_ms"] < 300.0, out
    assert out["closed_early"] is True, out
    assert out["starts"] == 0 and out["ends"] == 0 and out["frames"] == 0, out
    print(f"  [no-split] 单请求长合成中 abort：返回={out['return_ms']:.0f}ms "
          f"closed_early={out['closed_early']} Start/End/帧=0")


# --------------------------------------------------------------------------- #
# runner（与项目其它测试一致：不依赖 pytest）
# --------------------------------------------------------------------------- #
def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            started = time.perf_counter()
            try:
                fn()
                print(f"  PASS  {name}（{(time.perf_counter() - started) * 1000:.0f} ms）")
            except BaseException as exc:                   # noqa: BLE001
                failed += 1
                print(f"  FAIL  {name}: {exc!r}")
                import traceback
                traceback.print_exc()
    print("voice S3b tests:", f"ALL PASS（{total} 条）" if not failed else f"{failed}/{total} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
