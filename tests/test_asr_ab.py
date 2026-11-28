# -*- coding: utf-8 -*-
"""``tools/asr_ab.py`` 的纯逻辑单测（不加载任何真实权重，秒级跑完）。

覆盖（对应 task-5 的「指标计算逻辑要用 mock/小语料验证」）::

    normalize_text / texts_agree      标点、空白、全半角差异不误报「不一致」
    compute_agreement                 两两一致率 / 三方一致率 / 失败句不进分母 / 缺句处理
    transcribe_corpus                 mock 后端：逐句文本、多轮稳定性、墙钟、单句失败不打断整批
    load_entry                        load/warmup 计时；加载失败如实归为不可用（不抛）
    discover_corpus / vulkan_config   语料发现与 B 档路径（归档包 → 复用 A 包权重）
    probe_sensevoice                  缺归档/权重时返回问题清单（B 档可用性探测基础）
    format_markdown                   报告含各节；空数据不崩

跑法::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests\\test_asr_ab.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
TOOLS_DIR = APP_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import asr_ab  # noqa: E402
from host.voice.asr import SAMPLE_RATE, AsrError, AsrResult  # noqa: E402
from host.voice.asr_sensevoice import SenseVoiceConfig, probe_sensevoice  # noqa: E402


# --------------------------------------------------------------------------- #
# Mock 后端（只替换 transcribe 流程，量测/报告逻辑全是真的）
# --------------------------------------------------------------------------- #
class FakeBackend:
    """按调用次序返回预设文本；可指定某几次调用抛 :class:`AsrError`。"""

    name = "fake-asr"

    def __init__(self, texts: list[str] | None = None, *, fail_calls: tuple[int, ...] = (),
                 delay_s: float = 0.0) -> None:
        self.texts = list(texts or ["你好。"])
        self.fail_calls = set(fail_calls)
        self.delay_s = float(delay_s)
        self.ready = False
        self.load_elapsed_s: float | None = None
        self.warmup_elapsed_s: float | None = None
        self.last_stderr_tail = ""
        self.calls = 0
        self.warmup_calls = 0
        self.load_calls = 0

    def load(self) -> None:
        self.load_calls += 1
        self.ready = True

    def warmup(self) -> float:
        self.warmup_calls += 1
        self.warmup_elapsed_s = 0.01
        return self.warmup_elapsed_s

    def transcribe(self, pcm: np.ndarray, *, partial: bool = False) -> AsrResult:
        index = self.calls
        self.calls += 1
        if index in self.fail_calls:
            raise AsrError(f"mock 转写失败 #{index}")
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        text = self.texts[min(index, len(self.texts) - 1)]
        audio = np.asarray(pcm, dtype=np.float32).reshape(-1)
        return AsrResult(text, "zh", audio.size / float(SAMPLE_RATE), 0.001, partial)


class FailLoadBackend(FakeBackend):
    name = "fail-load-asr"

    def load(self) -> None:
        raise AsrError("mock 权重缺失")


def _pcm(seconds: float) -> np.ndarray:
    return np.zeros(int(SAMPLE_RATE * seconds), dtype=np.float32)


# --------------------------------------------------------------------------- #
# 文本归一化
# --------------------------------------------------------------------------- #
def test_normalize_text_ignores_punctuation_and_spaces() -> None:
    assert asr_ab.normalize_text("真白，晚上好。") == "真白晚上好"
    assert asr_ab.normalize_text("  真白, 晚上好! ") == "真白晚上好"
    assert asr_ab.normalize_text("") == ""
    assert asr_ab.normalize_text(None) == ""
    # 三档标点风格不同，但归一化后应视为同一句
    assert asr_ab.texts_agree("真白，晚上好。", "真白,晚上好")
    assert not asr_ab.texts_agree("真白，晚上好。", "真白，早上好。")


# --------------------------------------------------------------------------- #
# 一致率
# --------------------------------------------------------------------------- #
def test_compute_agreement_pairwise_and_three_way() -> None:
    texts = {
        "A": {"s1": "你好。", "s2": "世界？", "s3": "缺失"},
        "B": {"s1": "你好！", "s2": "世界。", "s3": "不同"},
        "C": {"s1": "你好", "s2": "不一样", "s3": "不同"},
    }
    out = asr_ab.compute_agreement(texts, corpus_names=["s1", "s2", "s3"])
    pairs = {pair["pair"]: pair for pair in out["pairs"]}
    assert set(pairs) == {"A/B", "A/C", "B/C"}
    # A/B：s1 标点差异仍算一致、s2 一致、s3 不一致
    assert (pairs["A/B"]["agree"], pairs["A/B"]["total"]) == (2, 3)
    assert pairs["A/B"]["mismatches"] == ["s3"]
    assert (pairs["A/C"]["agree"], pairs["A/C"]["total"]) == (1, 3)
    three = out["three_way"]
    assert (three["agree"], three["total"]) == (1, 3)
    assert three["mismatches"] == ["s2", "s3"]
    assert out["per_sentence"]["s1"]["all_agree"] is True
    assert out["per_sentence"]["s2"]["all_agree"] is False


def test_compute_agreement_excludes_missing_sentences() -> None:
    # B 少了 s2（= 该句转写失败）→ 这一对分母只算 s1，不能把失败当一致
    texts = {"A": {"s1": "相同", "s2": "只有A有"}, "B": {"s1": "相同"}}
    out = asr_ab.compute_agreement(texts, corpus_names=["s1", "s2"])
    pair = out["pairs"][0]
    assert (pair["agree"], pair["total"]) == (1, 1)
    assert out["per_sentence"]["s2"]["missing"] == ["B"]
    # 只有 2 档时 three_way 实为「全部可用档位一致」：只剩 s1 可比
    assert (out["three_way"]["agree"], out["three_way"]["total"]) == (1, 1)


def test_compute_agreement_handles_no_data() -> None:
    out = asr_ab.compute_agreement({}, corpus_names=["s1"])
    assert out["pairs"] == [] and out["three_way"] is None
    out2 = asr_ab.compute_agreement({"A": {}, "B": {}}, corpus_names=[])
    assert out2["keys"] == [] and out2["pairs"] == []


def test_compute_agreement_flags_empty_texts() -> None:
    texts = {"A": {"s1": "你好"}, "B": {"s1": ""}}
    out = asr_ab.compute_agreement(texts, corpus_names=["s1"])
    assert out["per_sentence"]["s1"]["empty"] == ["B"]
    assert out["pairs"][0]["agree"] == 0


# --------------------------------------------------------------------------- #
# 量测
# --------------------------------------------------------------------------- #
def test_transcribe_corpus_collects_texts_timings_and_stability() -> None:
    backend = FakeBackend(texts=["你好。", "你好。", "世界！", "世界！"])
    pcms = {"s1": _pcm(1.0), "s2": _pcm(2.0)}
    out = asr_ab.transcribe_corpus(backend, pcms, rounds=2, key="A")
    assert out["key"] == "A" and out["rounds"] == 2
    assert (out["sentences_total"], out["sentences_ok"]) == (2, 2)
    s1 = out["sentences"]["s1"]
    assert s1["texts"] == ["你好。", "你好。"]
    assert s1["text"] == "你好。" and s1["stable"] is True
    assert abs(s1["audio_s"] - 1.0) < 0.01
    assert s1["wall_min_s"] is not None and s1["wall_median_s"] is not None
    assert backend.calls == 4
    assert out["errors"] == 0


def test_transcribe_corpus_single_failure_does_not_stop_batch() -> None:
    backend = FakeBackend(texts=["第一句", "第二句"], fail_calls=(0,))
    pcms = {"s1": _pcm(1.0), "s2": _pcm(1.0)}
    out = asr_ab.transcribe_corpus(backend, pcms, rounds=1, key="C")
    assert out["errors"] == 1
    assert out["sentences"]["s1"]["error"] and out["sentences"]["s1"]["texts"] == []
    assert out["sentences"]["s2"]["text"] == "第二句"
    assert out["sentences_ok"] == 1


def test_transcribe_corpus_marks_empty_result() -> None:
    backend = FakeBackend(texts=["", "…"])
    out = asr_ab.transcribe_corpus(backend, {"s1": _pcm(0.5), "s2": _pcm(0.5)}, rounds=1)
    assert out["empty_count"] == 2


def test_load_entry_times_load_and_warmup() -> None:
    backend = FakeBackend()
    entry = asr_ab.load_entry(backend)
    assert entry["available"] is True
    assert entry["load_s"] is not None and entry["warmup_s"] is not None
    assert backend.load_calls == 1 and backend.warmup_calls == 1


def test_load_entry_reports_failure_without_raising() -> None:
    entry = asr_ab.load_entry(FailLoadBackend())
    assert entry["available"] is False
    assert "mock 权重缺失" in (entry["error"] or "")


def test_extract_infer_from_stderr() -> None:
    assert asr_ab._extract_infer("[sensevoice] done 1.40s") == 1.4
    assert asr_ab._extract_infer("") is None


# --------------------------------------------------------------------------- #
# 配置 / 语料 / 报告
# --------------------------------------------------------------------------- #
def test_discover_corpus_selftest() -> None:
    if not asr_ab.SELFTEST_DIR.is_dir():
        print("      (skip: resources/asr/_selftest 不在)")
        return
    items = asr_ab.discover_corpus("selftest")
    assert len(items) >= 3
    assert all(item.name.startswith("selftest/") for item in items)
    assert all(item.path.is_file() for item in items)
    # 至少 3 条自证 WAV 有历史参考文本（仅参考，不是人工真值）
    assert sum(1 for item in items if item.reference) >= 3


def test_vulkan_config_reuses_cpu_weights() -> None:
    cfg = asr_ab.vulkan_config()
    assert cfg.backend == "vulkan"
    assert Path(cfg.model_dir).name == "funasr-llamacpp-vulkan"
    assert cfg.model.startswith("../funasr-llamacpp/") and cfg.model.endswith(".gguf")
    assert cfg.vad.startswith("../funasr-llamacpp/")
    assert cfg.exe_path.name == "llama-funasr-sensevoice.exe"


def test_probe_sensevoice_reports_missing_archive() -> None:
    problems = probe_sensevoice(SenseVoiceConfig(model_dir=str(APP_ROOT / "resources/asr/__no_such_dir__")))
    assert problems, "缺归档时探针必须返回问题清单（B 档可用性探测依赖它）"
    assert any("缺失" in item for item in problems)


def test_format_markdown_minimal_summary_has_sections() -> None:
    summary = {
        "meta": {"generated_at": "2026-11-28 00:00:00", "git_head": "abc1234",
                 "python": "3.12", "executable": "python.exe",
                 "corpus_count": 1, "corpus_audio_s": 1.0, "rounds": 1, "vulkan_rounds": 1},
        "backends": {
            "A": {"key": "A", "label": "A", "desc": "cpu", "available": True,
                  "backend_name": "fake-asr", "load_s": 0.1, "warmup_s": 0.2,
                  "error": None, "probe_problems": [], "probe_present": True,
                  "transcribe": {"sentences": {"s1": {"name": "s1", "audio_s": 1.0,
                                                      "text": "你好。", "texts": ["你好。"],
                                                      "walls": [1.0], "wall_min_s": 1.0,
                                                      "wall_median_s": 1.0, "wall_max_s": 1.0,
                                                      "error": None}}, "sentences_total": 1,
                                 "sentences_ok": 1, "empty_count": 0, "unstable_count": 0,
                                 "errors": 0, "mean_wall_s": 1.0, "min_wall_s": 1.0,
                                 "max_wall_s": 1.0}},
            "B": {"key": "B", "label": "B", "desc": "vulkan", "available": False,
                  "backend_name": None, "load_s": None, "warmup_s": None,
                  "error": "归档包缺失", "probe_problems": ["exe 缺失"], "probe_present": False,
                  "transcribe": None},
        },
        "agreement": asr_ab.compute_agreement({"A": {"s1": "你好。"}}, corpus_names=["s1"]),
        "fallback": {"missing_dir": "x", "triggered": True, "backend": "local-faster-whisper",
                     "ready": True, "elapsed_s": 3.0, "error": None,
                     "stub_refused": True, "stub_error": "禁止静默降级"},
        "notes": ["口径说明"],
        "corpus": [{"name": "s1", "path": "x.wav", "reference": None}],
    }
    markdown = asr_ab.format_markdown(summary)
    for section in ("# ASR 后端 A/B/C 实测报告", "## 1. 后端可用性", "## 2. 逐句转写文本",
                    "## 3. 逐句转写耗时", "## 4. 三档一致率", "## 5. 耗时/成功率汇总",
                    "## 6. 后端回退探测", "## 7. 口径与限制"):
        assert section in markdown, f"报告缺少小节: {section}"
    assert "❌ 不可用" in markdown
    assert "归档包缺失" in markdown
    assert "✅ 是" in markdown          # 回退触发
    assert "local-faster-whisper" in markdown


def test_format_markdown_empty_summary_does_not_crash() -> None:
    markdown = asr_ab.format_markdown(
        {"meta": {}, "backends": {}, "agreement": {}, "fallback": None, "notes": []}
    )
    assert isinstance(markdown, str) and markdown.startswith("# ASR 后端 A/B/C")


# --------------------------------------------------------------------------- #
# 运行器（与本目录其它测试同款，不依赖 pytest）
# --------------------------------------------------------------------------- #
def main() -> int:
    failed = 0
    total = 0
    started = time.monotonic()
    for name, fn in sorted(globals().items()):
        if not (name.startswith("test_") and callable(fn)):
            continue
        total += 1
        try:
            fn()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    elapsed = time.monotonic() - started
    print(f"\ntest_asr_ab: {total - failed}/{total} PASS（{elapsed:.2f}s）"
          + ("" if not failed else f"（{failed} FAILED）"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
