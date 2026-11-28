# -*- coding: utf-8 -*-
"""口型生产端 —— **移植自 BandoriPet（GPL-3.0）**，不是自研。

移植来源
--------
* 原文件：``dig/app-320/tts_manager.py``（BandoriPet，GPL-3.0；来源声明见仓库 ``NOTICE.md``）
* 原实现：``_CancelableTTSWorker`` 里的口型状态机（音频回调抬高电平 + 33 ms 定时器发帧）

搬过来的函数 / 段落（**算法逐字照抄，只改接口壳**；换引擎时按此清单做 diff）：

| 本文件 | 原文件行号 | 说明 |
|---|---|---|
| ``_WORD_RE`` | :28 | 拉丁词正则 |
| ``_VISEME_POSES`` | :257 | 7 个 viseme → ``(OPEN_Y, FORM)`` 目标 |
| ``_estimate_viseme_units`` | :267 | 整段文本 → viseme 单元（队列来源） |
| ``_estimate_latin_word_visemes`` | :289 | 英文词 → viseme |
| ``_estimate_kana_visemes`` | :322 | 假名 → viseme |
| ``_estimate_units_per_second`` | :341 | 每秒 viseme 单元数（en=10 / ja=8 / 其它=7） |
| ``prepare_lip_sync_text`` | :767 | 文本 → 待用 viseme 队列 |
| ``_allocate_chunk_visemes`` | :797 | 音频块 → ``[(end_frame, open, form)]`` |
| ``_audio_callback`` 的「能量/口型」段 | :847 | ``level = max(level, min(max(rms*4.0, peak*0.35), 0.55))``（**只有抬升即时**） |
| ``_update_mouth_pose_for_range`` | :880 | ``start_frame + frames//2`` 探针取当前块 ``(open_base, form_base)`` |
| ``_emit_level`` | :892 | 每 33 ms：发帧 → ``level *= 0.55``；闭口/文本兜底/活动度公式 |

**唯一新写的接口壳**（不改算法）：
``LipSyncState.begin_chunk()``（我们一句音频 = 一块，把 prepare+allocate 串起来）、
``LipSyncState.feed_audio()``（把原 ``_audio_callback`` 里的能量/口型段抽成可调用方法）、
``LipSyncState.emit_level()``（原 ``_emit_level`` 去掉 Qt 信号/队列 done 判定，返回三元组）、
``allocate_visemes()`` / ``pose_name()``（自证&单测用的只读查询壳）。
"""

from __future__ import annotations

import re
import threading
from collections import deque
from dataclasses import dataclass

__all__ = [
    "DECAY",
    "FPS",
    "LEVEL_FLOOR",
    "LipPose",
    "LipSyncState",
    "MBP_OPEN_THRESHOLD",
    "OPEN_MAX",
    "VISEME_FORMS",
    "VISEME_TARGETS",
    "allocate_visemes",
    "estimate_units_per_second",
    "estimate_viseme_units",
    "kana_visemes",
    "latin_word_visemes",
    "pose_name",
    "pose_open_form",
]

#: 拉丁词正则（原 :28，逐字）。
_WORD_RE = re.compile(r"[A-Za-z']+")

#: 7 个 viseme 的权威目标表 ``(PARAM_MOUTH_OPEN_Y, PARAM_MOUTH_FORM)``（原 :257，逐字）。
_VISEME_POSES = {
    "aa": (0.55, 0.0),
    "ow": (0.34, -0.72),
    "iy": (0.28, 0.82),
    "uw": (0.22, -1.0),
    "mbp": (0.0, 0.0),
    "fv": (0.18, 0.32),
    "neutral": (0.24, 0.0),
}

#: 兼容引用（旧名字 → 同一张表，别在别处再抄一份）。
VISEME_TARGETS = _VISEME_POSES
VISEME_FORMS = {name: form for name, (_, form) in _VISEME_POSES.items()}

#: 口型帧率：原实现是 Qt ``QTimer.setInterval(33)`` → 1000/33 ≈ 30.3 Hz（照抄，不取整 30）。
FPS = 1000.0 / 33.0

#: ``_emit_level`` 里的三个门槛/系数（原样；测试与自证引用这些名字，**不是新系数**）。
OPEN_MAX = 0.55
DECAY = 0.55
LEVEL_FLOOR = 0.01
MBP_OPEN_THRESHOLD = 0.05


def estimate_viseme_units(text: str, language: str = "") -> list[str]:
    """整段文本 → viseme 单元列表（原 :267 ``_estimate_viseme_units``，逐字）。"""
    text = str(text or "").strip()
    if not text:
        return []
    language = str(language or "").lower()
    units: list[str] = []
    for token in re.findall(r"[A-Za-z']+|[\u3040-\u30ff]+|[\u3400-\u9fff]+|.", text):
        if not token or token.isspace():
            continue
        if _WORD_RE.fullmatch(token):
            units.extend(latin_word_visemes(token.lower()))
        elif all("\u3040" <= ch <= "\u30ff" for ch in token):
            units.extend(kana_visemes(token))
        elif any("\u3400" <= ch <= "\u9fff" for ch in token):
            fallback = "aa" if language in {"chinese", "zh", "中文"} else "neutral"
            units.extend([fallback] * len(token))
        elif token in ",，.。!！?？:：;；、~～-":
            units.append("mbp")
        else:
            units.append("neutral")
    return units


def latin_word_visemes(word: str) -> list[str]:
    """英文单词 → viseme（原 :289 ``_estimate_latin_word_visemes``，逐字）。"""
    units: list[str] = []
    i = 0
    while i < len(word):
        pair3 = word[i:i + 3]
        pair2 = word[i:i + 2]
        ch = word[i]
        if pair2 in {"mb", "mp"}:
            units.append("mbp")
            i += 2
            continue
        if ch in "mbp":
            units.append("mbp")
        elif ch in "fv":
            units.append("fv")
        elif pair3 in {"you", "yoo"} or pair2 in {"oo", "uu", "ew"}:
            units.append("uw")
            i += 3 if pair3 in {"you", "yoo"} else 2
            continue
        elif pair2 in {"ow", "oh", "oa", "ou", "aw", "au"}:
            units.append("ow")
            i += 2
            continue
        elif pair2 in {"ee", "ea", "ie"} or ch in "iy":
            units.append("iy")
        elif ch == "u":
            units.append("uw")
        elif ch == "o":
            units.append("ow")
        elif ch in "ae":
            units.append("aa")
        elif ch in "rlwn":
            units.append("neutral")
        else:
            units.append("aa")
        i += 1
    return units


def kana_visemes(text: str) -> list[str]:
    """假名 → viseme（原 :322 ``_estimate_kana_visemes``，逐字）。"""
    units: list[str] = []
    for ch in text:
        if ch in "まみむめもマミムメモばびぶべぼバビブベボぱぴぷぺぽパピプペポんン":
            units.append("mbp")
        elif ch in "ふフゔヴ":
            units.append("fv")
        elif ch in "いきぎしじちぢにひびぴみりイキギシジチヂニヒビピミリぇェゃャ":
            units.append("iy")
        elif ch in "うくぐすずつづぬぶぷむゆるウクグスズツヅヌブプムユルぅゥゅュ":
            units.append("uw")
        elif ch in "おこごそぞとのほぼぽもよろをオコゴソゾトノホボポモヨロヲぉォょョ":
            units.append("ow")
        elif ch in "ぁァあかがさざただなはばぱやらわアカガサザタダナハバパヤラワ":
            units.append("aa")
        else:
            units.append("neutral")
    return units


def estimate_units_per_second(language: str) -> float:
    """每秒 viseme 单元数（原 :341 ``_estimate_units_per_second``，逐字）。"""
    language = str(language or "").lower()
    if language in {"english", "en", "英文"}:
        return 10.0
    if language in {"japanese", "ja", "日文"}:
        return 8.0
    return 7.0


def pose_open_form(name: str) -> tuple[float, float]:
    """viseme → ``(OPEN_Y, FORM)`` 目标（原 ``_VISEME_POSES.get(name, neutral)``）。"""
    return _VISEME_POSES.get(str(name), _VISEME_POSES["neutral"])


def pose_name(open_value: float, form_value: float) -> str:
    """反查：``(open, form)`` → viseme 名（自证/单测分类用；闭口与 neutral 都是 (0/0.24,0)）。"""
    for name, (pose_open, pose_form) in _VISEME_POSES.items():
        if abs(open_value - pose_open) < 1e-6 and abs(form_value - pose_form) < 1e-6:
            return name
    return "neutral"


@dataclass(frozen=True, slots=True)
class LipPose:
    """一次 33 ms 发帧的结果（原 ``_emit_level`` 的三元组）。"""

    level: float          # 衰减前的电平（原 level_changed.emit(level)）
    mouth_open: float     # PARAM_MOUTH_OPEN_Y
    mouth_form: float     # PARAM_MOUTH_FORM


class LipSyncState:
    """BandoriPet 口型状态机（原 ``_CancelableTTSWorker`` 的口型部分）。

    线程约定与原实现一致：``feed_audio`` 在音频回调线程、``emit_level`` 在 33 ms 定时器线程，
    共享状态用 ``RLock`` 保护（原 ``_state_lock``）。
    """

    def __init__(self, *, max_open: float | None = None) -> None:
        self._state_lock = threading.RLock()
        # D-052（用户 2026-11-19 23:0x）：张嘴上限可配。源码 OPEN_MAX=0.55；用户实测
        # "幅度小"→ 先只把上限抬到 0.63 做 A/B（pet 渲染侧也有同值 clamp，两侧必须一致）。
        self._max_open = float(OPEN_MAX if max_open is None else max(0.0, min(1.0, float(max_open))))
        self._level = 0.0
        self._mouth_open_base = 0.0
        self._mouth_form_base = 0.0
        self._pending_visemes: deque[str] = deque()
        self._pending_language = ""
        self._current_visemes: tuple[tuple[int, float, float], ...] = ()
        self._current_pos = 0
        self._chunk_frames = 0

    # -- 原 :767 -----------------------------------------------------------
    def prepare_lip_sync_text(self, text: str, language: str = "") -> None:
        with self._state_lock:
            self._pending_visemes = deque(estimate_viseme_units(text, language))
            self._pending_language = str(language or "")

    # -- 原 :797 -----------------------------------------------------------
    def allocate_chunk_visemes(self, frame_count: int, sample_rate: int) -> list[tuple[int, float, float]]:
        if frame_count <= 0 or sample_rate <= 0:
            return []
        duration = frame_count / float(sample_rate)
        count = max(1, int(round(duration * estimate_units_per_second(self._pending_language))))
        raw_units: list[str] = []
        while self._pending_visemes and len(raw_units) < count:
            raw_units.append(self._pending_visemes.popleft())
        if not raw_units:
            raw_units.append("neutral")
        per_unit = max(1, frame_count // len(raw_units))
        result: list[tuple[int, float, float]] = []
        for index, name in enumerate(raw_units, start=1):
            end_frame = frame_count if index == len(raw_units) else min(frame_count, per_unit * index)
            open_value, form_value = _VISEME_POSES.get(name, _VISEME_POSES["neutral"])
            result.append((end_frame, open_value, form_value))
        return result

    # -- 接口壳（新写，不改算法）：一句音频 = 一块 -------------------------
    def begin_chunk(
        self,
        frame_count: int,
        sample_rate: int,
        text: str = "",
        language: str = "",
    ) -> list[tuple[int, float, float]]:
        """一句音频开始：``prepare_lip_sync_text`` + ``_allocate_chunk_visemes``（原两处串起来）。"""
        if text:
            self.prepare_lip_sync_text(text, language)
        with self._state_lock:
            self._current_visemes = tuple(self.allocate_chunk_visemes(frame_count, sample_rate))
            self._current_pos = 0
            self._chunk_frames = int(frame_count)
            self._level = 0.0
            self._mouth_open_base, self._mouth_form_base = _VISEME_POSES["neutral"]
        return list(self._current_visemes)

    # -- 原 :847 的「能量/口型」段（音频回调线程） -------------------------
    def feed_audio(self, chunk) -> None:
        """一块音频：抬高 level（**只有抬升即时**）+ 更新当前 mouth pose 基准。"""
        if chunk is None or len(chunk) == 0:
            return
        with self._state_lock:
            try:
                import numpy as np                                       # 原 _numpy()
                rms = float(np.sqrt(np.mean(chunk * chunk)))
                peak = float(np.max(np.abs(chunk)))
                self._level = max(self._level, min(max(rms * 4.0, peak * 0.35), self._max_open))
            except Exception:                                            # noqa: BLE001 —— 原也是 pass
                pass
            self._update_mouth_pose_for_range(self._current_pos, len(chunk))
            self._current_pos += len(chunk)

    # -- 原 :880 -----------------------------------------------------------
    def _update_mouth_pose_for_range(self, start_frame: int, frame_count: int) -> None:
        if not self._current_visemes:
            self._mouth_open_base, self._mouth_form_base = _VISEME_POSES["neutral"]
            return
        probe = start_frame + max(0, frame_count // 2)
        for end_frame, open_value, form_value in self._current_visemes:
            if probe < end_frame:
                self._mouth_open_base = open_value
                self._mouth_form_base = form_value
                return
        self._mouth_open_base, self._mouth_form_base = self._current_visemes[-1][1:]

    # -- 原 :892（去掉 Qt 信号与队列 done 判定，返回三元组） ---------------
    def emit_level(self) -> LipPose:
        with self._state_lock:
            level = self._level
            self._level *= 0.55
            if self._mouth_open_base < 0.05:
                mouth_open = min(level * 0.2, 0.04)
                mouth_form = 0.0
            else:
                activity = min(1.0, level / 0.18) if level > 0.01 else 0.0
                mouth_open = min(self._max_open, max(level * 0.9, self._mouth_open_base * activity))
                mouth_form = self._mouth_form_base * max(0.25, activity) if activity > 0.0 else 0.0
        return LipPose(
            level=float(level),
            mouth_open=float(mouth_open),
            mouth_form=float(max(-1.0, min(1.0, mouth_form))),
        )

    # -- 查询壳（自证/单测用） --------------------------------------------
    @property
    def chunk_done(self) -> bool:
        with self._state_lock:
            return self._chunk_frames > 0 and self._current_pos >= self._chunk_frames

    @property
    def level(self) -> float:
        with self._state_lock:
            return float(self._level)

    @property
    def current_visemes(self) -> tuple[tuple[int, float, float], ...]:
        with self._state_lock:
            return tuple(self._current_visemes)


def allocate_visemes(
    text: str,
    frame_count: int,
    sample_rate: int,
    language: str = "",
) -> list[tuple[int, float, float]]:
    """纯函数壳：``prepare_lip_sync_text`` + ``_allocate_chunk_visemes``（自证/单测分类帧用）。"""
    state = LipSyncState()
    state.prepare_lip_sync_text(text, language)
    with state._state_lock:                                 # noqa: SLF001 —— 同上，只读查询壳
        return state.allocate_chunk_visemes(frame_count, sample_rate)
