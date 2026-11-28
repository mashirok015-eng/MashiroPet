# -*- coding: utf-8 -*-
"""S3a「听」分支：ASR 后端 A/B/C 可复跑对比工具（无真麦，仓库内 WAV 语料）。

三档后端（对应 ``docs/asr-status.md`` §4.1 的协议）::

    A = SenseVoice（llama.cpp GGUF, CUDA 包 + --backend cpu）   resources/asr/funasr-llamacpp
    B = SenseVoice（llama.cpp GGUF, Vulkan 包 + --backend vulkan）resources/asr/funasr-llamacpp-vulkan
        （只归档了 exe；gguf/vad 复用 A 包的同一份权重，路径用 ``../funasr-llamacpp/...``）
    C = faster-whisper（small / int8 / cpu）                     resources/asr/faster-whisper-small

本工具把「A/B/C 手工对比协议」落成**可复跑**的一步：同一批语料 → 每档记
load / warmup / 逐句转写耗时 / 逐句文本 → 三档一致率（两两 + 三方）→
后端回退是否触发（真加载 faster-whisper，不是桩）。B 档先探测归档包
是否存在/可用，不可用时**如实标注**（不跳过、不假装通过）。

跑法（必须用项目 venv）::

    cd <MashiroPet repo root>
    .venv\\Scripts\\python.exe tools\\asr_ab.py

    # 只跑 3 条自证语料，每句 2 轮（取最快；耗时会翻倍）
    ... tools\\asr_ab.py --corpus selftest --rounds 2

    # 落盘（JSON 给机器读、Markdown 贴进 docs/acceptance-asr.md）
    ... tools\\asr_ab.py --json-out _data\\asr-tmp\\asr_ab_last.json --md-out _data\\asr-tmp\\asr_ab_report.md

    # 跳过 Vulkan / 跳过回退探测（更轻）
    ... tools\\asr_ab.py --skip-vulkan --skip-fallback

设计取舍（为什么这样写）：
* **不 import 产品 UI/host 主程序**，只复用 ``host.voice`` 的后端与工厂；不加载 KWS/VAD，
  不改任何产品配置、不启停用户实例（只起 SenseVoice 的一次性 CLI 子进程 + 进程内 whisper）。
* **口径与真链路一致**：转写耗时 = 单次 ``transcribe()`` 墙钟（含 SenseVoice 每次
  ~0.6 s 进程/模型加载成本）；``load/warmup`` 用后端自己的 ``load()/warmup()``；
  回退用 ``service_listen.prepare_asr_backend()``（与 ``ListenService.start()`` 同一路径）。
* **失败要响**：任何一档不可用/某句转写失败都记 ``error``，报告里如实显示；
  一致率只在「两档都有成功文本」的句子上算，避免把失败当一致。
* 语料不带人工真值：**三档一致率只说明后端间一致性**，不等于准确率；3 条自证 WAV
  的历史转写文本仅作「参考文本（SAPI 合成语料，非人工真值）」列出来，不冒充标准答案。
"""

from __future__ import annotations

import argparse
import gc
import json
import platform
import re
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import numpy as np  # noqa: E402

from host.voice.asr import (  # noqa: E402
    SAMPLE_RATE,
    AsrConfig,
    FasterWhisperAsr,
)
from host.voice.asr_sensevoice import (  # noqa: E402
    SenseVoiceAsr,
    SenseVoiceConfig,
    probe_sensevoice,
)
from host.voice.capture import read_wav_16k  # noqa: E402
from host.voice.service_listen import ListenConfig, prepare_asr_backend  # noqa: E402

# --------------------------------------------------------------------------- #
# 常量 / 语料
# --------------------------------------------------------------------------- #
RESOURCES = APP_ROOT / "resources" / "asr"
SELFTEST_DIR = RESOURCES / "_selftest"
KWS_TEST_WAVS_DIR = RESOURCES / "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01" / "test_wavs"
SENSEVOICE_CPU_DIR = RESOURCES / "funasr-llamacpp"
SENSEVOICE_VULKAN_DIR = RESOURCES / "funasr-llamacpp-vulkan"
WHISPER_DIR = RESOURCES / "faster-whisper-small"

#: 三个后端档位（顺序即报告顺序）
BACKEND_KEYS = ("A", "B", "C")
BACKEND_LABELS = {
    "A": "A: SenseVoice CPU",
    "B": "B: SenseVoice Vulkan",
    "C": "C: faster-whisper int8",
}
BACKEND_DESC = {
    "A": "llama.cpp GGUF / --backend cpu / CPU 包（CUDA DLL 同目录）",
    "B": "llama.cpp GGUF / --backend vulkan / Vulkan 归档包（权重复用 A 包）",
    "C": "faster-whisper small / int8 / cpu / 模型常驻",
}
#: 3 条自证 WAV 的历史转写文本（SAPI 合成语料，**不是人工真值**，只作参考）
REFERENCE_TEXTS = {
    "selftest/ask_zh.wav": "真白，晚上好，最近过得怎么样？？",
    "selftest/wake_zh.wav": "小真白，你在吗？今天想听你唱歌。",
    "selftest/hotkey_zh.wav": "帮我放一首歌吧。",
}

_DONE_RE = re.compile(r"done\s+([0-9.]+)s")
_CJK_PUNCT = set("，。！？；：、,.!?;:\"'“”‘’（）()《》<>【】[]{}—-…~～·`\\/|_+=*&^%$#@ \t\r\n")


# --------------------------------------------------------------------------- #
# 语料
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CorpusItem:
    """一条语料：短名（报告里的行名）、路径、参考文本（可空）。"""

    name: str
    path: Path
    reference: str | None = None


def discover_corpus(which: str = "all") -> list[CorpusItem]:
    """发现仓库内已有中文 WAV 语料。

    * ``selftest``：``resources/asr/_selftest/*.wav``（3 条，SAPI 合成，带参考文本）
    * ``kws``：KWS 权重自带 ``test_wavs/*.wav``（7 条 AISHELL 真人中文，无参考文本）
    * ``all``：两者合并（默认；10 句，覆盖 2.0–8.0 s 长短句）
    """
    which = str(which or "all").strip().lower()
    if which not in ("all", "selftest", "kws"):
        raise ValueError(f"--corpus 非法: {which!r}（可选 all | selftest | kws）")
    items: list[CorpusItem] = []
    if which in ("all", "selftest") and SELFTEST_DIR.is_dir():
        for path in sorted(SELFTEST_DIR.glob("*.wav")):
            name = f"selftest/{path.name}"
            items.append(CorpusItem(name=name, path=path, reference=REFERENCE_TEXTS.get(name)))
    if which in ("all", "kws") and KWS_TEST_WAVS_DIR.is_dir():
        wavs = sorted(KWS_TEST_WAVS_DIR.glob("*.wav"),
                      key=lambda p: (int(p.stem) if p.stem.isdigit() else 10**9, p.name))
        for path in wavs:
            items.append(CorpusItem(name=f"kws/{path.name}", path=path, reference=None))
    return items


def read_corpus_pcm(items: Iterable[CorpusItem]) -> dict[str, np.ndarray]:
    """读语料 → ``{短名: float32 mono 16k PCM}``（保持传入顺序）。"""
    pcms: dict[str, np.ndarray] = {}
    for item in items:
        pcms[item.name] = read_wav_16k(item.path)
    return pcms


# --------------------------------------------------------------------------- #
# 后端配置
# --------------------------------------------------------------------------- #
def cpu_config() -> SenseVoiceConfig:
    """A 档：SenseVoice CPU 包。"""
    return SenseVoiceConfig(model_dir=str(SENSEVOICE_CPU_DIR), backend="cpu")


def vulkan_config() -> SenseVoiceConfig:
    """B 档：Vulkan 归档包（exe 在 vulkan 目录，权重复用 A 包）。"""
    return SenseVoiceConfig(
        model_dir=str(SENSEVOICE_VULKAN_DIR),
        model=f"../{SENSEVOICE_CPU_DIR.name}/sensevoice-small-q8.gguf",
        vad=f"../{SENSEVOICE_CPU_DIR.name}/fsmn-vad.gguf",
        backend="vulkan",
    )


def whisper_config() -> AsrConfig:
    """C 档：faster-whisper small / int8 / cpu。"""
    return AsrConfig(model_dir=str(WHISPER_DIR))


def backend_factory(key: str):
    """返回构造后端实例的工厂（不 load/warmup）。"""
    key = str(key).strip().upper()
    if key == "A":
        return lambda: SenseVoiceAsr(cpu_config())
    if key == "B":
        return lambda: SenseVoiceAsr(vulkan_config())
    if key == "C":
        return lambda: FasterWhisperAsr(whisper_config())
    raise ValueError(f"未知后端档位: {key!r}（可选 A | B | C）")


def probe_problems(key: str) -> list[str]:
    """文件级探针（不跑进程）：B 档用它先判断「归档包是否存在」。"""
    key = str(key).strip().upper()
    if key == "A":
        return probe_sensevoice(cpu_config())
    if key == "B":
        return probe_sensevoice(vulkan_config())
    if key == "C":
        from host.voice.asr import probe_whisper_model  # noqa: PLC0415

        return probe_whisper_model(str(WHISPER_DIR))
    raise ValueError(f"未知后端档位: {key!r}")


# --------------------------------------------------------------------------- #
# 文本归一化 / 一致率（纯函数，单测直接调）
# --------------------------------------------------------------------------- #
def normalize_text(text: Any) -> str:
    """比较用归一化：只保留字母/数字/汉字（去标点、空白、全半角标点差异）。

    三档后端的标点风格不同（SenseVoice 全角、faster-whisper 半角），
    逐字一致性必须先把标点/空白差异抹掉，否则会把「标点风格」误报成「识别不一致」。
    """
    out: list[str] = []
    for ch in str(text or ""):
        if ch.isalnum():
            out.append(ch)
        elif ch in _CJK_PUNCT or ch.isspace():
            continue
        else:
            out.append(ch)
    return "".join(out)


def texts_agree(left: Any, right: Any) -> bool:
    """两句文本在「归一化后」是否一致。"""
    return normalize_text(left) == normalize_text(right)


def compute_agreement(
    texts_by_backend: dict[str, dict[str, str]],
    *,
    corpus_names: list[str] | None = None,
) -> dict[str, Any]:
    """算两两一致率 + 三方一致率 + 逐句对照。

    * ``texts_by_backend``：``{"A": {语料: 文本}, "B": ..., "C": ...}``；
      某档缺某句（转写失败）就**没有这个 key**，该句不进这一对的分母（宁缺毋滥）。
    * 一致 = ``normalize_text`` 后相等；空文本互不参与「一致」的粉饰，但仍计入
      ``empty`` 计数（报告里单独列）。
    """
    keys = [str(k) for k in texts_by_backend if texts_by_backend.get(k)]
    if not keys:
        return {"keys": [], "pairs": [], "three_way": None, "per_sentence": {},
                "corpus_names": list(corpus_names or [])}
    if corpus_names is None:
        seen: dict[str, None] = {}
        for key in keys:
            for name in texts_by_backend[key]:
                seen.setdefault(name, None)
        corpus_names = list(seen)
    corpus = [str(n) for n in corpus_names]

    per_sentence: dict[str, dict[str, Any]] = {name: {} for name in corpus}
    for name in corpus:
        texts = {key: texts_by_backend[key][name]
                 for key in keys if name in texts_by_backend[key]}
        normalized = {key: normalize_text(text) for key, text in texts.items()}
        per_sentence[name] = {
            "texts": texts,
            "normalized": normalized,
            "missing": [key for key in keys if key not in texts],
            "empty": [key for key, text in texts.items() if not normalize_text(text)],
            "all_agree": len(normalized) >= 2 and len(set(normalized.values())) == 1,
        }

    pairs: list[dict[str, Any]] = []
    for i, left in enumerate(keys):
        for right in keys[i + 1:]:
            agree = 0
            total = 0
            mismatches: list[str] = []
            for name in corpus:
                pair_texts = per_sentence[name]["texts"]
                if left not in pair_texts or right not in pair_texts:
                    continue
                total += 1
                if texts_agree(pair_texts[left], pair_texts[right]):
                    agree += 1
                else:
                    mismatches.append(name)
            pairs.append({
                "pair": f"{left}/{right}",
                "left": left,
                "right": right,
                "agree": agree,
                "total": total,
                "rate": round(agree / total, 4) if total else None,
                "mismatches": mismatches,
            })

    three_agree = 0
    three_total = 0
    three_mismatches: list[str] = []
    for name in corpus:
        texts = per_sentence[name]["texts"]
        if not all(key in texts for key in keys):
            continue
        three_total += 1
        if len({normalize_text(texts[key]) for key in keys}) == 1:
            three_agree += 1
        else:
            three_mismatches.append(name)

    return {
        "keys": keys,
        "pairs": pairs,
        "three_way": {
            "keys": keys,
            "agree": three_agree,
            "total": three_total,
            "rate": round(three_agree / three_total, 4) if three_total else None,
            "mismatches": three_mismatches,
        },
        "per_sentence": per_sentence,
        "corpus_names": corpus,
    }


# --------------------------------------------------------------------------- #
# 量测
# --------------------------------------------------------------------------- #
def _as_mono(pcm: Any) -> np.ndarray:
    return np.asarray(pcm, dtype=np.float32).reshape(-1)


def _extract_infer(stderr_tail: str) -> float | None:
    """从 SenseVoice exe 的 stderr 里抠它自报的纯推理耗时（``done X.XXs``）。"""
    match = _DONE_RE.search(stderr_tail or "")
    return round(float(match.group(1)), 3) if match else None


def load_entry(backend: Any) -> dict[str, Any]:
    """计时调 ``load()`` + ``warmup()``；失败如实记 ``error``（不抛给上层）。"""
    entry: dict[str, Any] = {
        "available": False,
        "backend_name": getattr(backend, "name", "?"),
        "load_s": None,
        "warmup_s": None,
        "error": None,
    }
    t0 = time.monotonic()
    try:
        backend.load()
    except Exception as exc:  # noqa: BLE001 - 任何后端加载异常都归为「不可用」
        entry["load_s"] = round(time.monotonic() - t0, 3)
        entry["error"] = f"{type(exc).__name__}: {exc}"
        return entry
    entry["load_s"] = round(time.monotonic() - t0, 3)
    t0 = time.monotonic()
    try:
        backend.warmup()
    except Exception as exc:  # noqa: BLE001
        entry["warmup_s"] = round(time.monotonic() - t0, 3)
        entry["error"] = f"warmup 失败: {type(exc).__name__}: {exc}"
        return entry
    entry["warmup_s"] = round(time.monotonic() - t0, 3)
    entry["available"] = True
    return entry


def transcribe_corpus(
    backend: Any,
    pcms: dict[str, np.ndarray],
    *,
    rounds: int = 1,
    key: str = "?",
) -> dict[str, Any]:
    """逐句跑 ``transcribe()`` ``rounds`` 轮，返回逐句文本/耗时（纯函数式：后端可注入）。"""
    rounds = max(1, int(rounds))
    sentences: dict[str, dict[str, Any]] = {}
    all_walls: list[float] = []
    errors = 0
    for name, pcm in pcms.items():
        audio = _as_mono(pcm)
        entry: dict[str, Any] = {
            "name": name,
            "audio_s": round(audio.size / float(SAMPLE_RATE), 3),
            "texts": [],
            "walls": [],
            "reported": [],
            "text": "",
            "stable": None,
            "wall_min_s": None,
            "wall_median_s": None,
            "wall_max_s": None,
            "reported_s": None,
            "infer_s": None,
            "process_overhead_s": None,
            "empty": False,
            "error": None,
        }
        for _ in range(rounds):
            t0 = time.monotonic()
            try:
                result = backend.transcribe(audio)
            except Exception as exc:  # noqa: BLE001 - 单句失败不能打断整批
                entry["error"] = f"{type(exc).__name__}: {exc}"
                errors += 1
                break
            wall = round(time.monotonic() - t0, 3)
            entry["texts"].append(str(getattr(result, "text", "") or ""))
            entry["walls"].append(wall)
            entry["reported"].append(round(float(getattr(result, "elapsed_s", 0.0) or 0.0), 3))
        if entry["walls"]:
            walls = entry["walls"]
            entry["wall_min_s"] = min(walls)
            entry["wall_max_s"] = max(walls)
            entry["wall_median_s"] = round(statistics.median(walls), 3)
            entry["text"] = entry["texts"][0]
            entry["stable"] = len(set(entry["texts"])) == 1
            entry["reported_s"] = entry["reported"][-1]
            entry["empty"] = not normalize_text(entry["text"])
            entry["infer_s"] = _extract_infer(getattr(backend, "last_stderr_tail", "") or "")
            if entry["infer_s"] is not None:
                entry["process_overhead_s"] = round(entry["wall_min_s"] - entry["infer_s"], 3)
            all_walls.extend(walls)
        sentences[name] = entry
    ok = [e for e in sentences.values() if e["walls"]]
    return {
        "key": key,
        "backend_name": getattr(backend, "name", "?"),
        "rounds": rounds,
        "sentences": sentences,
        "sentences_total": len(sentences),
        "sentences_ok": len(ok),
        "empty_count": sum(1 for e in ok if e["empty"]),
        "unstable_count": sum(1 for e in ok if e["stable"] is False),
        "errors": errors,
        "mean_wall_s": round(statistics.mean(all_walls), 3) if all_walls else None,
        "min_wall_s": min(all_walls) if all_walls else None,
        "max_wall_s": max(all_walls) if all_walls else None,
        "total_wall_s": round(sum(all_walls), 3) if all_walls else None,
    }


def release_backend(backend: Any) -> None:
    """主动释放后端（faster-whisper 模型常驻 ~0.5 GB，避免和下一档叠加）。"""
    if backend is None:
        return
    try:
        if hasattr(backend, "_model"):
            backend._model = None          # type: ignore[attr-defined]
    except Exception:                      # noqa: BLE001 - 释放失败不影响结论
        pass
    gc.collect()


def probe_fallback() -> dict[str, Any]:
    """回退探测：故意把 sensevoice 指到不存在目录，看 ``backend_fallback`` 是否真回退。

    走的是 ``prepare_asr_backend()``（与 ``ListenService.start()`` 同一条工厂/回退路径），
    回退成功会**真加载** faster-whisper（不是桩）。另验证 ``fallback=stub`` 被拒绝。
    """
    missing_dir = "resources/asr/__missing_sensevoice_for_fallback_probe__"
    cfg = ListenConfig(
        asr_backend_kind="sensevoice",
        sensevoice_dir=missing_dir,
        asr_backend_fallback="faster-whisper",
        whisper_model_dir=str(WHISPER_DIR),
        wake_word_enabled=False,
    )
    result: dict[str, Any] = {
        "missing_dir": missing_dir,
        "triggered": False,
        "backend": None,
        "ready": None,
        "elapsed_s": None,
        "error": None,
        "stub_refused": None,
        "stub_error": None,
    }
    t0 = time.monotonic()
    backend = None
    try:
        backend = prepare_asr_backend(cfg)
    except Exception as exc:  # noqa: BLE001
        result["elapsed_s"] = round(time.monotonic() - t0, 3)
        result["error"] = f"{type(exc).__name__}: {exc}"
    else:
        result["elapsed_s"] = round(time.monotonic() - t0, 3)
        result["triggered"] = True
        result["backend"] = getattr(backend, "name", "?")
        result["ready"] = bool(getattr(backend, "ready", False))
    finally:
        release_backend(backend)

    stub_cfg = replace(cfg, asr_backend_fallback="stub")
    try:
        stub_backend = prepare_asr_backend(stub_cfg)
    except Exception as exc:  # noqa: BLE001
        result["stub_refused"] = "禁止静默降级" in str(exc)
        result["stub_error"] = f"{type(exc).__name__}: {exc}"
    else:
        result["stub_refused"] = False
        release_backend(stub_backend)
    return result


# --------------------------------------------------------------------------- #
# 跑全套
# --------------------------------------------------------------------------- #
def _git_head() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(APP_ROOT), capture_output=True, text=True, timeout=10,
        )
        if completed.returncode == 0:
            return completed.stdout.strip() or None
    except Exception:                      # noqa: BLE001 - 报告里 git 不是必须项
        return None
    return None


def run_all(
    pcms: dict[str, np.ndarray],
    *,
    keys: Iterable[str] = BACKEND_KEYS,
    rounds: int = 1,
    vulkan_rounds: int = 1,
    skip_vulkan: bool = False,
    with_fallback: bool = True,
) -> dict[str, Any]:
    """A→B→C 串行基准（**同一时刻只驻留一个后端**，控制内存/CPU）。"""
    keys = [str(k).strip().upper() for k in keys]
    summary: dict[str, Any] = {
        "meta": {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "python": sys.version.split()[0],
            "executable": sys.executable,
            "platform": platform.platform(),
            "app_root": str(APP_ROOT),
            "git_head": _git_head(),
            "rounds": rounds,
            "vulkan_rounds": vulkan_rounds,
            "corpus_count": len(pcms),
            "corpus_audio_s": round(sum(len(_as_mono(p)) for p in pcms.values()) / float(SAMPLE_RATE), 2),
        },
        "backends": {},
        "agreement": {},
        "fallback": None,
        "notes": [],
    }

    for key in keys:
        if key == "B" and skip_vulkan:
            summary["backends"][key] = {
                "key": key,
                "label": BACKEND_LABELS.get(key, key),
                "desc": BACKEND_DESC.get(key, ""),
                "available": False,
                "skipped": True,
                "backend_name": None,
                "load_s": None,
                "warmup_s": None,
                "error": "本次 --skip-vulkan 跳过",
                "probe_problems": [],
                "probe_present": None,
                "transcribe": None,
            }
            continue

        entry: dict[str, Any] = {
            "key": key,
            "label": BACKEND_LABELS.get(key, key),
            "desc": BACKEND_DESC.get(key, ""),
            "available": False,
            "skipped": False,
            "backend_name": None,
            "load_s": None,
            "warmup_s": None,
            "error": None,
            "probe_problems": [],
            "probe_present": None,
            "transcribe": None,
        }
        # 先做文件级探针（B 档 = 先判断「归档包是否存在」；缺文件就不起进程）
        try:
            problems = probe_problems(key)
        except Exception as exc:  # noqa: BLE001
            problems = [f"探针异常: {type(exc).__name__}: {exc}"]
        entry["probe_problems"] = list(problems)
        entry["probe_present"] = not problems
        _log(f"[{key}] 文件探针: {'OK（归档/权重齐）' if not problems else problems}")
        if problems:
            entry["error"] = "文件探针失败: " + "; ".join(problems)
            summary["backends"][key] = entry
            continue

        backend = None
        try:
            backend = backend_factory(key)()
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"构造后端失败: {type(exc).__name__}: {exc}"
            summary["backends"][key] = entry
            continue

        loaded = load_entry(backend)
        entry.update(loaded)
        if not entry["available"]:
            summary["backends"][key] = entry
            release_backend(backend)
            backend = None
            continue

        entry["backend_name"] = getattr(backend, "name", "?")
        _log(f"[{key}] {entry['backend_name']} 就绪: load={entry['load_s']}s "
             f"warmup={entry['warmup_s']}s，开跑 {len(pcms)} 句 × "
             f"{vulkan_rounds if key == 'B' else rounds} 轮 ...")
        run_rounds = vulkan_rounds if key == "B" else rounds
        entry["transcribe"] = transcribe_corpus(backend, pcms, rounds=run_rounds, key=key)
        t = entry["transcribe"]
        _log(f"[{key}] 完成: {t['sentences_ok']}/{t['sentences_total']} 句成功，"
             f"mean={t['mean_wall_s']}s errors={t['errors']} empty={t['empty_count']}")
        summary["backends"][key] = entry
        release_backend(backend)
        backend = None
        gc.collect()

    # 一致率（只用各档成功的文本；失败句不进分母）
    texts_by_backend: dict[str, dict[str, str]] = {}
    for key, entry in summary["backends"].items():
        transcribe = entry.get("transcribe")
        if not transcribe:
            continue
        texts = {
            name: sent["text"]
            for name, sent in transcribe["sentences"].items()
            if sent["walls"] and sent["error"] is None and sent["text"]
        }
        if texts:
            texts_by_backend[key] = texts
    summary["agreement"] = compute_agreement(texts_by_backend, corpus_names=list(pcms))

    if with_fallback:
        _log("[fallback] 探测 backend_fallback（缺 sensevoice 目录 → 应回退 faster-whisper）...")
        summary["fallback"] = probe_fallback()
        _log(f"[fallback] triggered={summary['fallback']['triggered']} "
             f"backend={summary['fallback']['backend']} "
             f"stub_refused={summary['fallback']['stub_refused']}")

    # 统一注记（报告里如实说明）
    summary["notes"] = [
        "耗时为单次 transcribe() 墙钟；SenseVoice 每次调用都起一个新进程（固定 ~0.6 s 模型加载），"
        "infer/overhead 列是从 exe stderr 的 `done X.XXs` 抠出的纯推理/进程开销。",
        "语料无人工真值：一致率只表示后端间一致性，不等于准确率；selftest 3 句的历史转写文本"
        "只作参考（SAPI 合成语料，非人工真值）。",
        "Vulkan 档每次仍是新进程 + 重载 254 MB GGUF，GPU 收益被固定开销吃掉；历史数据（2026-11-19）"
        "为推理慢 3.0–3.8×、单次墙钟慢 2.1–2.7×，本次重新实测。",
        "回退只在后端**加载失败**时触发一次；运行中转写失败不会切换后端（产品语义）。",
    ]
    return summary


# --------------------------------------------------------------------------- #
# Markdown 报告
# --------------------------------------------------------------------------- #
def _cell(value: Any, empty: str = "（无）") -> str:
    text = "" if value is None else str(value)
    if not text.strip():
        text = empty
    return text.replace("|", "\\|").replace("\n", " ")


def _fmt(value: Any, digits: int = 3, suffix: str = "") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(value)


def _rate_text(rate: Any, agree: Any, total: Any) -> str:
    if rate is None:
        return f"{agree}/{total}（无可比句）"
    return f"{agree}/{total} = {float(rate):.1%}"


def format_markdown(summary: dict[str, Any]) -> str:
    """把 ``run_all()`` 的结果渲染成一张可直接贴进验收文档的 Markdown 报告。"""
    meta = summary.get("meta", {})
    lines: list[str] = []
    lines.append("# ASR 后端 A/B/C 实测报告（自动生成）")
    lines.append("")
    lines.append(f"- 生成时间：{_cell(meta.get('generated_at'))}　HEAD：`{_cell(meta.get('git_head'), '?')}`")
    lines.append(f"- Python：{_cell(meta.get('python'))}（`{_cell(meta.get('executable'))}`）")
    lines.append(f"- 语料：{meta.get('corpus_count', '?')} 句 / 共 {meta.get('corpus_audio_s', '?')} s"
                 f"（仓库内 WAV，无真麦）；rounds={meta.get('rounds')}（B 档 {meta.get('vulkan_rounds')}）")
    lines.append("")

    # 1. 可用性
    lines.append("## 1. 后端可用性 / 启动成本")
    lines.append("")
    lines.append("| 档 | 后端 | 说明 | 文件探针 | 可用 | load (s) | warmup (s) | 备注 / 失败原因 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    backends = summary.get("backends", {})
    for key in BACKEND_KEYS:
        entry = backends.get(key)
        if not entry:
            continue
        probe = "齐" if entry.get("probe_present") else "缺"
        available = "✅" if entry.get("available") else ("⏭️ 跳过" if entry.get("skipped") else "❌ 不可用")
        note = entry.get("error") or ""
        lines.append(
            f"| {key} | {_cell(entry.get('backend_name') or entry.get('label'))} | "
            f"{_cell(entry.get('desc'))} | {probe} | {available} | "
            f"{_fmt(entry.get('load_s'))} | {_fmt(entry.get('warmup_s'))} | {_cell(note, '')} |"
        )
    lines.append("")
    probe_details = [
        (key, entry.get("probe_problems") or [])
        for key, entry in backends.items() if entry.get("probe_problems")
    ]
    if probe_details:
        lines.append("文件探针问题清单（B 档即「归档包是否存在/可用」的探测结果）：")
        lines.append("")
        for key, problems in probe_details:
            lines.append(f"- **{key}**：" + "；".join(_cell(p, "") for p in problems))
        lines.append("")

    # 2. 逐句文本
    lines.append("## 2. 逐句转写文本")
    lines.append("")
    corpus_names = summary.get("agreement", {}).get("corpus_names") or []
    if not corpus_names:
        corpus_names = []
        for entry in backends.values():
            if entry.get("transcribe"):
                corpus_names = list(entry["transcribe"]["sentences"])
                break
    backend_cols = [key for key in BACKEND_KEYS
                    if (backends.get(key) or {}).get("transcribe")]
    has_ref = any(_reference_for(summary, name) for name in corpus_names)
    header_parts = ["#", "语料", "音频 (s)"] + [f"{key} 文本" for key in backend_cols]
    if has_ref:
        header_parts.append("参考文本")
    lines.append("| " + " | ".join(header_parts) + " |")
    lines.append("|" + "---|" * len(header_parts))
    for idx, name in enumerate(corpus_names, 1):
        audio_s = None
        texts: dict[str, str] = {}
        for key in backend_cols:
            sentence = backends[key]["transcribe"]["sentences"].get(name)
            if sentence:
                audio_s = sentence.get("audio_s")
                texts[key] = sentence.get("text") or ""
        row = [str(idx), f"`{_cell(name)}`", _fmt(audio_s, 2)]
        row += [_cell(texts.get(key), "（空/失败）") for key in backend_cols]
        if has_ref:
            row.append(_cell(_reference_for(summary, name), ""))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # 3. 逐句耗时
    lines.append("## 3. 逐句转写耗时（ms，单次 transcribe 墙钟）")
    lines.append("")
    header_parts = ["#", "语料", "音频 (s)"] + [f"{key} ms" for key in backend_cols]
    lines.append("| " + " | ".join(header_parts) + " |")
    lines.append("|" + "---|" * len(header_parts))
    for idx, name in enumerate(corpus_names, 1):
        audio_s = None
        cells: dict[str, str] = {}
        for key in backend_cols:
            sentence = backends[key]["transcribe"]["sentences"].get(name)
            if sentence:
                audio_s = sentence.get("audio_s")
                if sentence.get("error") and not sentence.get("walls"):
                    cells[key] = "失败"
                else:
                    cells[key] = _fmt((sentence.get("wall_min_s") or 0) * 1000, 0)
        row = [str(idx), f"`{_cell(name)}`", _fmt(audio_s, 2)]
        row += [cells.get(key, "—") for key in backend_cols]
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # 4. 一致率
    lines.append("## 4. 三档一致率（归一化后逐字比较）")
    lines.append("")
    agreement = summary.get("agreement", {})
    if len(agreement.get("keys") or []) < 2 or not agreement.get("pairs"):
        hint = ("只有 1 档可用，两两/三方一致率需要至少 2 档（见 §1 不可用原因）。"
                if len(agreement.get("keys") or []) == 1
                else "无可用一致率数据（后端全部不可用或没有成功文本）。")
        lines.append(f"_{hint}_")
    else:
        lines.append("| 比较 | 一致 | 总可比句 | 一致率 | 不一致句 |")
        lines.append("|---|---|---|---|---|")
        for pair in agreement["pairs"]:
            lines.append(
                f"| {pair['pair']} | {pair['agree']} | {pair['total']} | "
                f"{_fmt(pair['rate'], 4) if pair['rate'] is not None else '—'} | "
                f"{_cell(', '.join(pair['mismatches']), '无')} |"
            )
        three = agreement.get("three_way") or {}
        lines.append(
            f"| 三方 {'/'.join(agreement.get('keys', []))} | {three.get('agree', '—')} | "
            f"{three.get('total', '—')} | {_fmt(three.get('rate'), 4)} | "
            f"{_cell(', '.join(three.get('mismatches') or []), '无')} |"
        )
    lines.append("")

    # 5. 汇总
    lines.append("## 5. 耗时/成功率汇总")
    lines.append("")
    lines.append("| 档 | 成功句/总数 | 空文本 | 文本不稳 | 转写失败 | 平均 ms | 最快 ms | 最慢 ms |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for key in BACKEND_KEYS:
        entry = backends.get(key)
        transcribe = (entry or {}).get("transcribe")
        if not transcribe:
            lines.append(f"| {key} | — | — | — | — | — | — | — |")
            continue
        lines.append(
            f"| {key} | {transcribe.get('sentences_ok')}/{transcribe.get('sentences_total')} | "
            f"{transcribe.get('empty_count')} | {transcribe.get('unstable_count')} | "
            f"{transcribe.get('errors')} | "
            f"{_fmt((transcribe.get('mean_wall_s') or 0) * 1000, 0)} | "
            f"{_fmt((transcribe.get('min_wall_s') or 0) * 1000, 0)} | "
            f"{_fmt((transcribe.get('max_wall_s') or 0) * 1000, 0)} |"
        )
    lines.append("")

    # 6. 回退
    lines.append("## 6. 后端回退探测")
    lines.append("")
    fallback = summary.get("fallback")
    if not fallback:
        lines.append("_本次未探测（--skip-fallback）。_")
    else:
        lines.append(f"- 场景：`asr.backend=sensevoice` 指向不存在目录 `{fallback.get('missing_dir')}`，"
                     f"`backend_fallback=faster-whisper`")
        lines.append(f"- 回退是否触发：{'✅ 是' if fallback.get('triggered') else '❌ 否'}"
                     f"（实际后端 `{_cell(fallback.get('backend'), '无')}`，"
                     f"ready={fallback.get('ready')}，耗时 {_cell(fallback.get('elapsed_s'))} s）")
        if fallback.get("error"):
            lines.append(f"- 回退失败原因：{_cell(fallback['error'])}")
        lines.append(f"- `backend_fallback=stub` 拒绝静默降级："
                     f"{'✅ 是（抛 AsrError）' if fallback.get('stub_refused') else '❌ 否（未拒绝）'}")
        if fallback.get("stub_error"):
            lines.append(f"- stub 回退报错原文：`{_cell(fallback['stub_error'])}`")
    lines.append("")

    # 7. 注记
    lines.append("## 7. 口径与限制")
    lines.append("")
    for note in summary.get("notes") or []:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def _reference_for(summary: dict[str, Any], name: str) -> str | None:
    """报告里的参考文本（仅 selftest 3 条有；其余无人工真值）。"""
    for item in summary.get("corpus", []):
        if item.get("name") == name:
            return item.get("reference")
    return REFERENCE_TEXTS.get(name)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _log(message: str) -> None:
    """进度打到 stderr（stdout 只留 Markdown 报告，方便重定向）。"""
    print(message, file=sys.stderr, flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="S3a ASR 后端 A/B/C 可复跑对比（SenseVoice CPU / Vulkan / faster-whisper）",
    )
    parser.add_argument("--corpus", default="all", choices=("all", "selftest", "kws"),
                        help="语料集：all=selftest3+KWS7（默认）| selftest | kws")
    parser.add_argument("--rounds", type=int, default=1,
                        help="A/C 每句重复轮数（取最快，默认 1）")
    parser.add_argument("--vulkan-rounds", type=int, default=1,
                        help="B(Vulkan) 每句重复轮数（GPU 慢，默认 1）")
    parser.add_argument("--skip-vulkan", action="store_true", help="不跑 B 档（报告里如实标注跳过）")
    parser.add_argument("--skip-fallback", action="store_true", help="不探测 backend_fallback")
    parser.add_argument("--backend", default="ABC",
                        help="只跑指定档位，如 --backend AC（默认 ABC）")
    parser.add_argument("--json-out", default=None, help="把结构化结果写到该 JSON 路径")
    parser.add_argument("--md-out", default=None, help="把 Markdown 报告写到该路径")
    return parser.parse_args(argv)


def _write_text(path: str, text: str) -> Path:
    out = Path(path)
    if not out.is_absolute():
        out = APP_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    keys = "".join(dict.fromkeys(ch for ch in str(args.backend).upper() if ch in "ABC"))
    if not keys:
        _log(f"--backend 非法: {args.backend!r}（可选 A|B|C）")
        return 2

    items = discover_corpus(args.corpus)
    if not items:
        _log(f"语料为空：--corpus={args.corpus}（检查 resources/asr/_selftest 与 KWS test_wavs）")
        return 2
    pcms = read_corpus_pcm(items)
    _log(f"[corpus] {len(items)} 句 / "
         f"{sum(len(p) for p in pcms.values()) / float(SAMPLE_RATE):.2f} s："
         f"{', '.join(pcms)}")

    summary = run_all(
        pcms,
        keys=keys,
        rounds=max(1, int(args.rounds)),
        vulkan_rounds=max(1, int(args.vulkan_rounds)),
        skip_vulkan=bool(args.skip_vulkan),
        with_fallback=not args.skip_fallback,
    )
    summary["corpus"] = [
        {"name": item.name, "path": str(item.path), "reference": item.reference}
        for item in items
    ]

    markdown = format_markdown(summary)
    print(markdown)
    if args.md_out:
        _log(f"[out] markdown → {_write_text(args.md_out, markdown)}")
    if args.json_out:
        payload = json.dumps(summary, ensure_ascii=False, indent=1)
        _log(f"[out] json → {_write_text(args.json_out, payload)}")

    available = sum(1 for e in summary["backends"].values() if e.get("available"))
    _log(f"[done] 可用后端 {available}/{len(keys)}；"
         f"一致率三方={_rate_text((summary['agreement'].get('three_way') or {}).get('rate'), (summary['agreement'].get('three_way') or {}).get('agree'), (summary['agreement'].get('three_way') or {}).get('total'))}")
    return 0 if available else 1


if __name__ == "__main__":
    raise SystemExit(main())
