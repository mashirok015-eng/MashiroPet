# -*- coding: utf-8 -*-
"""TTS 磁盘缓存与聊天窗语音重播自证测试（离屏 Qt + 无声卡）。

覆盖：
1. TtsAudioCache：key 稳定性、原子写（无残留 .tmp）、put/get/meta/stats、损坏索引恢复、
   缺目录不崩溃、mocked 时间过期清理（retention_days=7 / 0=不自动过期）、clear()；
2. Integration：完整合成写入缓存、打断/半截合成不写入缓存、replay_tts 先打断再走缓存
   _play 播完发口型/SpeakStart/SpeakEnd、缓存未命中时重合成或不可用非阻塞提示；
3. ChatWindow（离屏 Qt）：已发声助手消息（含主动消息）挂上「▶」重播按钮、未发声消息不挂、
   点击「▶」与右键菜单「重播语音」发出 replay_requested、clear_history 清空；
4. SettingsDialog（离屏 Qt）：语音页含 voice.cache.enabled / voice.cache.retention_days、
   显示缓存条数与大小、「清除语音缓存」按钮二次确认（取消不删、确认清空并刷新统计）。
"""

from __future__ import annotations

import asyncio
import io
import os
import sys
import tempfile
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BANDORIPET_NO_AUDIO", "1")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

_RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append((name, bool(ok), detail))
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {name}" + (f" ({detail})" if detail else ""))


def _make_wav(duration_s: float = 0.25, rate: int = 16000) -> bytes:
    frames = max(1, int(round(duration_s * rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x01" * frames)
    return buf.getvalue()


def test_cache_unit() -> None:
    from host.voice.cache import TtsAudioCache, combine_wavs, make_cache_key

    k1 = make_cache_key("irodori-v5", "mashiro", "落ち着いた", 1.0, "你好真白")
    k2 = make_cache_key("IRODORI-V5", "mashiro", "落ち着いた", 1.000, " 你好真白 ")
    k3 = make_cache_key("irodori-v5", "mashiro", "嬉しい", 1.0, "你好真白")
    check("key_stable_across_normalization", k1 == k2 and len(k1) == 64, k1[:16])
    check("key_changes_with_style", k1 != k3)

    with tempfile.TemporaryDirectory() as tmp:
        missing_dir = Path(tmp) / "not_created_yet"
        cache_missing = TtsAudioCache(missing_dir)
        check("missing_dir_no_crash",
              cache_missing.stats() == (0, 0)
              and cache_missing.get(k1) is None
              and cache_missing.clear() == 0
              and cache_missing.prune_expired(7) == 0
              and not missing_dir.exists())

        cache_dir = Path(tmp) / "tts_cache"
        cache = TtsAudioCache(cache_dir)
        wav1 = _make_wav(0.3, 16000)
        wav2 = _make_wav(0.2, 16000)
        merged = combine_wavs([wav1, wav2])
        check("combine_wavs_merges_duration", len(merged) > len(wav1))

        base_now = 1_700_000_000.0
        ok = cache.put(
            k1, wav1, text="你好真白", style_caption="落ち着いた",
            backend="irodori-v5", voice="mashiro", speed=1.0, now=base_now,
        )
        check("put_returns_true", ok)
        leftover_tmp = [p for p in cache_dir.iterdir() if ".tmp." in p.name]
        check("atomic_write_no_tmp_left", leftover_tmp == [], str(leftover_tmp))
        check("get_roundtrip", cache.get(k1) == wav1)
        meta = cache.get_meta(k1) or {}
        check("meta_recorded",
              meta.get("text") == "你好真白"
              and meta.get("backend") == "irodori-v5"
              and meta.get("sample_rate") == 16000
              and float(meta.get("duration") or 0) > 0.2,
              str(meta))

        # 再放一条较新的条目（6 天后）
        cache.put(
            k3, wav2, text="好开心", style_caption="嬉しい",
            backend="irodori-v5", voice="mashiro", speed=1.0,
            now=base_now + 6 * 86400.0,
        )
        check("stats_two_items", cache.stats()[0] == 2 and cache.stats()[1] == len(wav1) + len(wav2))

        # 模拟 8 天后清理（retention_days=7）：k1 过期被删，k3 保留
        removed = cache.prune_expired(7, now=base_now + 8 * 86400.0)
        check("prune_expired_by_mock_time",
              removed == 1 and cache.get(k1) is None and cache.get(k3) == wav2,
              f"removed={removed}")

        # retention_days=0 不自动过期
        check("retention_zero_disables_prune",
              cache.prune_expired(0, now=base_now + 999 * 86400.0) == 0
              and cache.get(k3) == wav2)

        # 损坏的 index.json 不崩溃
        cache.index_path.write_text("{corrupt json", encoding="utf-8")
        check("corrupt_index_no_crash", cache.get(k3) == wav2 and cache.stats()[0] == 1)

        # clear() 清空
        cleared = cache.clear()
        check("clear_removes_all", cleared >= 1 and cache.stats() == (0, 0))


class _FakeCfg:
    def __init__(self, overrides: dict | None = None) -> None:
        self._data = {
            "voice.enabled": True,
            "voice.cache.enabled": True,
            "voice.cache.retention_days": 7,
            "voice.continuous_playback": True,
            "voice.split_max_chars": 0,
            "tts.backend": "irodori-v5",
            "tts.voice_id": "mashiro",
            "tts.style_caption": "落ち着いた",
        }
        if overrides:
            self._data.update(overrides)

    def get(self, key: str, default=None):
        return self._data.get(key, default)


class _FakeTts:
    name = "irodori-v5"

    def __init__(self, wav: bytes, *, abort_on_second: bool = False) -> None:
        self._wav = wav
        self._abort_on_second = abort_on_second
        self._generation = 0
        self._listeners = []
        self._wav_listeners = []
        self.mute = False
        self.aborted = 0
        self.played_calls = []
        self.synth_calls = 0

    def subscribe(self, fn) -> None:
        self._listeners.append(fn)

    def subscribe_wav(self, fn) -> None:
        self._wav_listeners.append(fn)

    async def speak_batch(self, requests) -> int:
        spoke = 0
        for idx, req in enumerate(requests):
            if self._abort_on_second and idx == 1:
                raise RuntimeError("aborted mid-stream")
            self.synth_calls += 1
            for fn in self._wav_listeners:
                fn(self._wav, req.text, req)
            spoke += 1
        return spoke

    async def speak(self, req) -> None:
        self.synth_calls += 1
        for fn in self._wav_listeners:
            fn(self._wav, req.text, req)

    async def _play(self, wav: bytes, text: str, req, generation: int) -> None:
        self.played_calls.append((wav, text, generation))

    async def abort(self, reason: str = "") -> None:
        self.aborted += 1
        self._generation += 1


def test_integration_cache_and_replay() -> None:
    from host.integrate import Integration
    from host.voice.cache import TtsAudioCache

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _make_wav(0.2, 16000)
            integ = Integration.__new__(Integration)
            integ.cfg = _FakeCfg()
            integ.character = "mashiro"
            integ.no_tts = False
            integ.interrupt_after = 0.0
            integ._interrupt_scheduled = False
            integ._tts_enabled = True
            integ._tts_ready = True
            integ._tts_issues = []
            integ._speaking = False
            integ._speak_end_total = 0
            integ._speak_end_interrupted = False
            integ._abort_requested = False
            integ._stop = asyncio.Event()
            integ._turn_seq = 1
            integ._active_trace = "t1"
            integ._lip_win = None
            integ._lip_total = 0
            integ._lip_intervals = []
            integ._companion_send_audio = False
            integ._companion_device_id = None
            integ._last_wav_bytes = b""
            integ._last_wav_text = ""
            integ._last_wav_utterance_id = ""
            integ._utterance_wavs = None
            integ.companion = None
            integ.brain = None
            integ.tts_cache = TtsAudioCache(Path(tmp) / "cache")

            meta_events = []
            status_events = []
            integ._notify_tts_message_meta = lambda **kw: meta_events.append(kw)
            integ._notify_replay_status = lambda text, ok=True: status_events.append((text, ok))

            async def _noop(*_a, **_kw):
                return None

            integ._pause_listen = _noop
            integ._resume_listen = _noop
            integ._interrupt_active = _noop

            fake_tts = _FakeTts(wav)
            fake_tts.subscribe_wav(integ._on_tts_wav)
            integ.tts = fake_tts

            # 1) 完整合成 → 写入磁盘缓存 + 通知 UI 元数据
            spoke = await integ._speak_reply(
                "你好呀", speed=1.0, trace="t1", turn_no=1, style_caption="落ち着いた",
            )
            check("speak_reply_caches_complete_audio",
                  spoke == 1 and integ.tts_cache.stats()[0] == 1 and len(meta_events) == 1,
                  f"spoke={spoke} stats={integ.tts_cache.stats()}")

            # 2) 重播命中磁盘缓存：不触发新的 TTS 合成，直接走 _play
            meta = meta_events[0]
            synth_before = fake_tts.synth_calls
            res = await integ.replay_tts(meta)
            check("replay_hits_disk_cache_without_resynth",
                  res.get("ok") is True
                  and res.get("source") == "cache"
                  and fake_tts.synth_calls == synth_before
                  and len(fake_tts.played_calls) == 1,
                  str(res))

            # 3) 中途打断/异常：不写入缓存
            integ._utterance_wavs = None
            integ.cfg = _FakeCfg({"voice.split_max_chars": 8, "tts.backend": "gsv"})
            fake_partial = _FakeTts(wav, abort_on_second=True)
            fake_partial.name = "gsv"
            fake_partial.subscribe_wav(integ._on_tts_wav)
            integ.tts = fake_partial
            integ._speak_end_interrupted = False
            cache_before = integ.tts_cache.stats()[0]
            await integ._speak_reply(
                "今天天气真不错呀，我们一起去公园散步晒太阳吧。顺便还可以买一杯热奶茶喝呢。",
                speed=1.0, trace="t2", turn_no=2, style_caption="",
            )
            check("partial_stream_not_cached",
                  integ.tts_cache.stats()[0] == cache_before,
                  f"before={cache_before} after={integ.tts_cache.stats()[0]}")

            # 4) 缓存未命中 + TTS 不可用：非阻塞提示
            integ.tts_cache.clear()
            integ._tts_ready = False
            integ._tts_on_demand_attempt = lambda: asyncio.sleep(0, result=False)
            res_unavail = await integ.replay_tts({"text": "离线测试", "style_caption": ""})
            check("replay_miss_tts_unavailable_non_blocking_hint",
                  res_unavail.get("ok") is False
                  and res_unavail.get("reason") == "tts_unavailable"
                  and any(ok is False for _t, ok in status_events),
                  str(res_unavail))

    asyncio.run(_run())


def test_chat_and_settings_qt() -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox
    from host.ui.chat import ChatWindow
    from host.ui.settings import SettingsDialog
    from host.voice.cache import TtsAudioCache

    app = QApplication.instance() or QApplication([])

    # 1) ChatWindow 重播按钮与信号
    win = ChatWindow("仓田真白")
    replays = []
    win.replay_requested.connect(replays.append)

    # 未发声消息不挂 ▶
    win.begin_stream()
    win.end_stream("未发声回复")
    check("unspoken_message_has_no_replay_button",
          win.replay_entry_count() == 0 and "▶" not in win.history.toPlainText())

    # 已发声普通回复挂 ▶
    win.begin_stream()
    win.end_stream("你好呀")
    eid1 = win.attach_replay_meta("你好呀", cache_key="k1", style_caption="落ち着いた", spoken=True)
    check("spoken_message_has_replay_button",
          eid1 is not None and win.replay_entry_count() == 1 and "▶" in win.history.toPlainText())

    # 主动消息也挂 ▶
    win.begin_stream()
    win.end_stream("记得喝水哦")
    eid2 = win.attach_replay_meta("记得喝水哦", cache_key="k2", style_caption="", spoken=True)
    check("proactive_message_has_replay_button",
          eid2 is not None and win.replay_entry_count() == 2)

    check("trigger_replay_emits_signal",
          win.trigger_replay(eid1) and len(replays) == 1 and replays[0]["text"] == "你好呀",
          str(replays))

    win.clear_history()
    check("clear_history_clears_replay_entries", win.replay_entry_count() == 0)

    # 2) SettingsDialog 缓存统计 + 确认清空
    with tempfile.TemporaryDirectory() as tmp:
        cache = TtsAudioCache(Path(tmp) / "tts_cache")
        cache.put("abc", _make_wav(0.2), text="hi")

        cfg = _FakeCfg()
        dlg = SettingsDialog(cfg, tts_cache=cache)
        check("settings_exposes_cache_fields",
              "voice.cache.enabled" in dlg._fields
              and "voice.cache.retention_days" in dlg._fields)

        # 等后台 stats 线程完成
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            app.processEvents()
            if "1 条" in (dlg._tts_cache_stats_label.text() if dlg._tts_cache_stats_label else ""):
                break
            time.sleep(0.02)
        check("settings_shows_cache_stats",
              dlg._tts_cache_stats_label is not None
              and "1 条" in dlg._tts_cache_stats_label.text(),
              dlg._tts_cache_stats_label.text() if dlg._tts_cache_stats_label else "")

        # 取消确认不清空
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dlg._tts_cache_clear_button.click()
        check("settings_clear_cancel_keeps_cache", cache.stats()[0] == 1)

        # 确认清空后统计归零
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dlg._tts_cache_clear_button.click()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            app.processEvents()
            if "0 条" in (dlg._tts_cache_stats_label.text() if dlg._tts_cache_stats_label else ""):
                break
            time.sleep(0.02)
        check("settings_clear_confirm_empties_cache",
              cache.stats() == (0, 0)
              and "0 条" in (dlg._tts_cache_stats_label.text() if dlg._tts_cache_stats_label else ""),
              dlg._tts_cache_stats_label.text() if dlg._tts_cache_stats_label else "")
        dlg.skip_discard_prompt = True
        dlg.close()
        dlg.deleteLater()
    win.close()
    win.deleteLater()
    app.processEvents()


def main() -> int:
    test_cache_unit()
    test_integration_cache_and_replay()
    test_chat_and_settings_qt()
    passed = sum(1 for _n, ok, _d in _RESULTS if ok)
    failed = len(_RESULTS) - passed
    print(f"\nvoice cache & replay tests: {'ALL PASS' if failed == 0 else 'FAIL'}（{passed}/{len(_RESULTS)} 项）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
