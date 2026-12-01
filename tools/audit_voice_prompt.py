# -*- coding: utf-8 -*-
"""G3 语音注册表审计：``prompt_text`` 必须与参考音频逐字一致。

为什么需要这个工具
------------------
``resources/tts/voices.json`` 里 ``prompt_text`` 是「参考音频里实际说的那句话」，
GPT-SoVITS 用它对齐音色；写错/换音频忘改 = **静默走音**（服务不报错，只是声音不对）。
本轮之前全仓只有「prompt_text 非空」检查，没有可复跑的证据（report P0-3 / G3）。

两种模式
--------
1. **文件名模式（默认，纯标准库、无第三方依赖）**
   真白 8 条参考音频的约定是「文件名就是这句话」：断言
   ``prompt_text == Path(ref_audio).stem``（默认参考音频，硬门禁）；
   同时枚举 8 条参考音频（默认 + 7 条候选），逐条校验文件存在、文件名非占位符、
   不重复，并给出「若改用这一段，prompt_text 必须是什么」。
   默认模式不 import numpy/soundfile，从仓库任意 cwd 都能跑。

2. **``--asr``（可选，需要 ``resources/asr/funasr-llamacpp``）**
   用本地 SenseVoice（llama.cpp GGUF，纯 C++、不联网）把每条参考 mp3 转写回读，
   归一化后与期望文本算字符相似度：
   * 单条「一致」= 归一化相似度 ≥ ``--asr-min-similarity``（默认 0.80，容忍 ASR 固有噪声）；
   * **条目一致率 = 一致条数 / 总条数**，必须 ≥ ``--asr-target``（默认 0.95）才算 PASS。
   同时报告平均/最低字符相似度，便于看出「是 ASR 听错还是 prompt 真错」。
   SenseVoice 对日语有约 5–8% 的固有字符误差（同音汉字、促音/长音），所以 95% 门禁
   按「条目一致率」而不是「平均字符相似度」判定；两档数字都会写进 JSON。

结果
----
打印 ``PASS/FAIL`` 与逐条目明细；默认写 ``_data/voice-audit.json``（``--no-json`` 关闭）。
退出码：0 = 全部通过；1 = 有条目不一致（会指出 voice/角色/期望与实际）；2 = 用法/配置错误。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tools\\audit_voice_prompt.py
    .venv\\Scripts\\python.exe -X utf8 tools\\audit_voice_prompt.py --asr
    .venv\\Scripts\\python.exe -X utf8 tools\\audit_voice_prompt.py \\
        --voices resources/tts/voices.json --json _data/voice-audit.json
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

__all__ = [
    "APP_ROOT",
    "ASR_MODEL_DIR",
    "DEFAULT_ASR_MIN_SIMILARITY",
    "DEFAULT_ASR_TARGET",
    "DEFAULT_JSON",
    "DEFAULT_VOICES",
    "AuditEntry",
    "AuditError",
    "AuditReport",
    "audit_voices",
    "main",
    "normalize_text",
    "similarity",
]

#: 默认音色注册表（相对 app 根）。
DEFAULT_VOICES = "resources/tts/voices.json"
#: 默认审计结果（相对 app 根；``_data`` 不进版本库）。
DEFAULT_JSON = "_data/voice-audit.json"
#: 可选 ASR 后端目录（存在才启用 ``--asr``）。
ASR_MODEL_DIR = "resources/asr/funasr-llamacpp"
#: 单条 ASR 回读「算一致」的归一化相似度下限（SenseVoice 日语固有噪声约 5–8%）。
DEFAULT_ASR_MIN_SIMILARITY = 0.80
#: 条目一致率门禁（≥95% 的参考音频条目必须一致）。
DEFAULT_ASR_TARGET = 0.95

#: 与 ``tools/asr_ab.py::normalize_text`` **同一套语义**：去掉标点/空白/全半角差异，
#: 只比较可读字符。这里复制成纯标准库实现，保证默认文件名模式不依赖 numpy/soundfile。
_CJK_PUNCT = set("，。！？；：、,.!?;:\"'“”‘’（）()《》<>【】[]{}—-…~～·`\\/|_+=*&^%$#@ \t\r\n")

#: 文件名里出现这些字样 = 还没填自己的素材（voices.example.json 的占位符）。
_PLACEHOLDER_HINTS = ("<", ">", "你的", "your", "placeholder")


class AuditError(RuntimeError):
    """审计无法开始（注册表缺失/结构不合法/ASR 文件不完整）。"""


# --------------------------------------------------------------------------- #
# 文本归一化 / 相似度
# --------------------------------------------------------------------------- #
def normalize_text(text: Any) -> str:
    """比较用归一化：只保留字母/数字/汉字/假名（去标点、空白与全半角标点差异）。"""
    out: list[str] = []
    for ch in str(text or ""):
        if ch.isalnum():
            out.append(ch)
        elif ch in _CJK_PUNCT or ch.isspace():
            continue
        else:
            out.append(ch)
    return "".join(out)


def similarity(left: Any, right: Any) -> float:
    """归一化后的字符相似度（0.0–1.0；``difflib.SequenceMatcher``）。"""
    a, b = normalize_text(left), normalize_text(right)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return float(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio())


def _is_placeholder(stem: str) -> bool:
    body = str(stem or "").strip().lower()
    if not body:
        return True
    return any(hint in body for hint in _PLACEHOLDER_HINTS)


def _resolve(path_like: str | Path, root: Path) -> Path:
    p = Path(path_like)
    return p if p.is_absolute() else (root / p)


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class AuditEntry:
    """一条参考音频的审计结果（``role=ref_audio`` 是硬门禁，候选只做文件名校验）。"""

    voice_id: str
    role: str
    audio: str
    audio_exists: bool
    filename_prompt: str
    prompt_text: str | None
    status: str                                  # PASS / FAIL
    detail: str = ""
    #: ASR 回读（``--asr`` 才填）
    asr_text: str | None = None
    similarity: float | None = None
    asr_status: str | None = None

    @property
    def asr_expected(self) -> str:
        """ASR 比对的期望文本：有 ``prompt_text`` 用它，候选则用文件名（文件名即文本）。"""
        return self.prompt_text if self.prompt_text is not None else self.filename_prompt

    def as_dict(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "role": self.role,
            "audio": self.audio,
            "audio_exists": self.audio_exists,
            "filename_prompt": self.filename_prompt,
            "prompt_text": self.prompt_text,
            "status": self.status,
            "detail": self.detail,
            "asr_text": self.asr_text,
            "similarity": None if self.similarity is None else round(self.similarity, 4),
            "asr_status": self.asr_status,
        }


@dataclass(slots=True)
class AuditReport:
    voices_path: str
    mode: str
    entries: list[AuditEntry] = field(default_factory=list)
    asr: dict[str, Any] = field(default_factory=dict)
    generated_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

    # -- 统计 -------------------------------------------------------------
    @property
    def failures(self) -> list[AuditEntry]:
        return [entry for entry in self.entries if entry.status == "FAIL"]

    @property
    def audio_total(self) -> int:
        return len(self.entries)

    @property
    def audio_ok(self) -> int:
        return sum(1 for entry in self.entries if entry.status != "FAIL")

    @property
    def strict_entries(self) -> list[AuditEntry]:
        return [entry for entry in self.entries if entry.prompt_text is not None]

    @property
    def strict_passed(self) -> int:
        return sum(1 for entry in self.strict_entries if entry.status == "PASS")

    @property
    def ok(self) -> bool:
        if self.failures:
            return False
        if self.asr.get("available"):
            agreement = float(self.asr.get("agreement") or 0.0)
            target = float(self.asr.get("target") or DEFAULT_ASR_TARGET)
            return agreement >= target
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": "mashiropet.voice-audit/v1",
            "generated_at": self.generated_at,
            "voices_path": self.voices_path,
            "mode": self.mode,
            "ok": self.ok,
            "summary": {
                "audio_total": self.audio_total,
                "audio_ok": self.audio_ok,
                "strict_total": len(self.strict_entries),
                "strict_passed": self.strict_passed,
                "failures": len(self.failures),
            },
            "asr": self.asr,
            "entries": [entry.as_dict() for entry in self.entries],
        }


# --------------------------------------------------------------------------- #
# 审计
# --------------------------------------------------------------------------- #
def _load_registry(voices_path: str | Path, root: Path) -> tuple[Path, dict[str, Any]]:
    path = _resolve(voices_path, root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AuditError(f"音色注册表不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise AuditError(f"音色注册表不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, dict) or not isinstance(data.get("voices"), dict) or not data["voices"]:
        raise AuditError(f"音色注册表缺少非空 voices 段：{path}")
    return path, data


def _audit_voice(voice_id: str, raw: Any, root: Path) -> list[AuditEntry]:
    entry = raw if isinstance(raw, dict) else {}
    prompt_text = str(entry.get("prompt_text") or "")
    ref_audio = str(entry.get("ref_audio") or "")
    if not ref_audio:
        return [AuditEntry(
            voice_id=voice_id, role="ref_audio", audio="", audio_exists=False,
            filename_prompt="", prompt_text=prompt_text, status="FAIL",
            detail="voices.json 缺少 ref_audio",
        )]

    ref_path = _resolve(ref_audio, root)
    stem = Path(ref_audio).stem
    ref_exists = ref_path.is_file()
    if not ref_exists:
        status, detail = "FAIL", f"参考音频不存在：{ref_path}"
    elif not prompt_text:
        status, detail = "FAIL", "prompt_text 为空（必须与参考音频逐字一致）"
    elif prompt_text != stem:
        status, detail = "FAIL", (
            f"prompt_text 与参考音频文件名不一致：prompt_text={prompt_text!r} / "
            f"文件名 stem={stem!r}（写错 = 静默走音）"
        )
    else:
        status, detail = "PASS", f"prompt_text == 文件名 stem（{len(prompt_text)} 字）"

    entries = [AuditEntry(
        voice_id=voice_id, role="ref_audio", audio=str(ref_path), audio_exists=ref_exists,
        filename_prompt=stem, prompt_text=prompt_text, status=status, detail=detail,
    )]

    candidates = entry.get("ref_audio_candidates") or []
    if not isinstance(candidates, list):
        entries.append(AuditEntry(
            voice_id=voice_id, role="ref_audio_candidates", audio="", audio_exists=False,
            filename_prompt="", prompt_text=None, status="FAIL",
            detail="ref_audio_candidates 必须是 list",
        ))
        return entries

    seen = {stem}
    for index, candidate in enumerate(candidates):
        audio = str(candidate or "")
        role = f"ref_audio_candidates[{index}]"
        cand_stem = Path(audio).stem if audio else ""
        cand_path = _resolve(audio, root) if audio else Path("")
        exists = bool(audio) and cand_path.is_file()
        if not audio:
            status, detail = "FAIL", "候选参考音频路径为空"
        elif not exists:
            status, detail = "FAIL", f"候选参考音频不存在：{cand_path}"
        elif _is_placeholder(cand_stem):
            status, detail = "FAIL", f"候选参考音频文件名像占位符：{cand_stem!r}"
        elif cand_stem in seen:
            status, detail = "FAIL", f"候选参考音频文件名重复：{cand_stem!r}"
        else:
            status, detail = "PASS", (
                "候选参考音频：文件名即文本（无 prompt_text 字段）；"
                f"若改用此段，prompt_text 必须=“{cand_stem}”"
            )
        seen.add(cand_stem)
        entries.append(AuditEntry(
            voice_id=voice_id, role=role, audio=str(cand_path) if audio else "",
            audio_exists=exists, filename_prompt=cand_stem, prompt_text=None,
            status=status, detail=detail,
        ))
    return entries


def _load_sensevoice() -> tuple[Callable[[Path], str] | None, str]:
    """构造 SenseVoice 转写器；目录不存在 → ``(None, 原因)``（跳过，不算失败）。"""
    model_dir = _resolve(ASR_MODEL_DIR, APP_ROOT)
    if not model_dir.is_dir():
        return None, f"ASR 目录不存在（{model_dir}），--asr 跳过；文件名模式仍然有效"
    try:
        from host.voice.asr_sensevoice import (  # noqa: PLC0415
            SenseVoiceAsr,
            SenseVoiceConfig,
            probe_sensevoice,
        )
        from host.voice.capture import read_wav_16k  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001 —— 缺 numpy/soundfile 时给可读原因
        return None, f"ASR 依赖不可用（{type(exc).__name__}: {exc}），--asr 跳过"

    cfg = SenseVoiceConfig(model_dir=str(model_dir))
    problems = probe_sensevoice(cfg)
    if problems:
        raise AuditError("ASR 文件不完整：" + "；".join(problems))
    backend = SenseVoiceAsr(cfg)
    try:
        backend.load()
    except Exception as exc:  # noqa: BLE001 —— exe 起不来/DLL 缺失给可读错误
        raise AuditError(f"ASR 初始化失败：{type(exc).__name__}: {exc}") from exc

    def transcribe(path: Path) -> str:
        return backend.transcribe(read_wav_16k(path)).text

    return transcribe, ""


def _run_asr(
    entries: list[AuditEntry],
    transcribe: Callable[[Path], str],
    *,
    min_similarity: float,
    target: float,
) -> dict[str, Any]:
    for entry in entries:
        if not entry.audio_exists:
            entry.asr_status = "SKIP"
            entry.detail = f"{entry.detail}；ASR 跳过（文件不存在）"
            continue
        expected = entry.asr_expected
        try:
            text = transcribe(Path(entry.audio))
        except Exception as exc:  # noqa: BLE001 —— 单条 ASR 失败不拖垮整批，但这批要 FAIL
            entry.asr_text = ""
            entry.similarity = 0.0
            entry.asr_status = "ERROR"
            entry.detail = f"{entry.detail}；ASR 失败：{type(exc).__name__}: {exc}"
            continue
        entry.asr_text = text
        entry.similarity = similarity(expected, text)
        entry.asr_status = "PASS" if entry.similarity >= min_similarity else "FAIL"
        entry.detail = (
            f"{entry.detail}；ASR 相似度 {entry.similarity:.1%}"
            f"（期望 {len(normalize_text(expected))} 字 / 回读 {len(normalize_text(text))} 字）"
        )

    scored = [entry for entry in entries if entry.similarity is not None]
    passed = sum(1 for entry in scored if entry.asr_status == "PASS")
    total = len(entries)
    agreement = (passed / total) if total else 0.0
    mean_similarity = (sum(entry.similarity for entry in scored) / len(scored)) if scored else 0.0
    min_seen = min((entry.similarity for entry in scored), default=0.0)
    return {
        "available": True,
        "backend": "sensevoice-gguf",
        "passed": passed,
        "total": total,
        "agreement": round(agreement, 4),
        "mean_similarity": round(mean_similarity, 4),
        "min_similarity": round(min_seen, 4),
        "per_entry_min_similarity": min_similarity,
        "target": target,
        "note": "条目一致率 = 相似度≥per_entry_min_similarity 的条数/总条数；"
                "SenseVoice 日语固有误差约 5–8%，平均字符相似度仅作参考",
    }


def audit_voices(
    voices_path: str | Path = DEFAULT_VOICES,
    *,
    app_root: str | Path | None = None,
    asr_transcriber: Callable[[Path], str] | None = None,
    asr_min_similarity: float = DEFAULT_ASR_MIN_SIMILARITY,
    asr_target: float = DEFAULT_ASR_TARGET,
) -> AuditReport:
    """审计音色注册表；返回 :class:`AuditReport`（不打印、不写文件）。

    :param asr_transcriber: 注入的转写函数（测试用）；``None`` 且不跑 ASR 时只做文件名模式。
    """
    root = Path(app_root).resolve() if app_root is not None else APP_ROOT
    path, data = _load_registry(voices_path, root)
    voices = data["voices"]
    default_voice = data.get("default_voice")

    entries: list[AuditEntry] = []
    # 默认音色排最前，其余按名称排序（报告稳定、可 diff）。
    order = ([default_voice] if default_voice in voices else []) + [
        voice_id for voice_id in sorted(voices) if voice_id != default_voice
    ]
    for voice_id in order:
        entries.extend(_audit_voice(str(voice_id), voices[voice_id], root))

    report = AuditReport(voices_path=str(path), mode="filename", entries=entries)
    if asr_transcriber is not None:
        report.mode = "filename+asr"
        report.asr = _run_asr(
            entries, asr_transcriber,
            min_similarity=float(asr_min_similarity),
            target=float(asr_target),
        )
    return report


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def print_report(report: AuditReport) -> None:
    print("=" * 78)
    print(f"G3 语音注册表审计 · {report.voices_path}")
    print(f"模式：{report.mode}")
    print("=" * 78)
    for entry in report.entries:
        mark = "PASS" if entry.status == "PASS" else "FAIL"
        print(f"  {mark}  {entry.voice_id} · {entry.role}")
        print(f"        {entry.detail}")
        if entry.asr_text is not None:
            print(f"        ASR[{entry.asr_status}] {entry.similarity:.1%}：{entry.asr_text}")
    print("-" * 78)
    if report.asr.get("available"):
        print(
            f"ASR 条目一致率：{report.asr['passed']}/{report.asr['total']} = "
            f"{report.asr['agreement']:.1%}（门禁 ≥{report.asr['target']:.0%}）"
        )
        print(
            f"字符相似度：平均 {report.asr['mean_similarity']:.1%} / "
            f"最低 {report.asr['min_similarity']:.1%}（单条门禁 ≥{report.asr['per_entry_min_similarity']:.0%}）"
        )
    elif report.asr:
        print(f"ASR：跳过（{report.asr.get('reason', '')}）")
    strict_total = len(report.strict_entries)
    print(
        f"参考音频：{report.audio_ok}/{report.audio_total} 条通过；"
        f"prompt_text 逐字断言：{report.strict_passed}/{strict_total}"
    )
    if report.failures:
        names = ", ".join(f"{entry.voice_id}:{entry.role}" for entry in report.failures)
        print(f"结果：FAIL（{len(report.failures)} 条）→ {names}")
    else:
        print("结果：PASS")


def _write_json(report: AuditReport, target: str | Path) -> Path:
    path = Path(target)
    if not path.is_absolute():
        path = APP_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="G3 审计：prompt_text 必须与参考音频文件名逐字一致（可选 ASR 回读）。",
    )
    parser.add_argument("--voices", default=DEFAULT_VOICES,
                        help=f"音色注册表（默认 {DEFAULT_VOICES}）")
    parser.add_argument("--asr", action="store_true",
                        help="用本地 SenseVoice 转写参考音频回读（需 resources/asr/funasr-llamacpp）")
    parser.add_argument("--asr-min-similarity", type=float, default=DEFAULT_ASR_MIN_SIMILARITY,
                        help=f"单条 ASR 算一致的归一化相似度下限（默认 {DEFAULT_ASR_MIN_SIMILARITY}）")
    parser.add_argument("--asr-target", type=float, default=DEFAULT_ASR_TARGET,
                        help=f"ASR 条目一致率门禁（默认 {DEFAULT_ASR_TARGET}）")
    parser.add_argument("--json", default=DEFAULT_JSON,
                        help=f"审计结果 JSON（默认 {DEFAULT_JSON}）")
    parser.add_argument("--no-json", action="store_true", help="不写 JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 —— 非 tty/已重定向时忽略
        pass
    args = _parser().parse_args(argv)
    asr_reason = ""
    try:
        transcriber: Callable[[Path], str] | None = None
        if args.asr:
            transcriber, asr_reason = _load_sensevoice()
            if transcriber is None:
                print(f"ASR：{asr_reason}")
        report = audit_voices(
            args.voices,
            asr_transcriber=transcriber,
            asr_min_similarity=args.asr_min_similarity,
            asr_target=args.asr_target,
        )
        if args.asr and transcriber is None:
            report.asr = {"available": False, "reason": asr_reason}
    except AuditError as exc:
        print(f"FAIL：{exc}")
        return 2

    print_report(report)
    if not args.no_json:
        try:
            written = _write_json(report, args.json)
        except OSError as exc:
            print(f"FAIL：写 JSON 失败：{exc}")
            return 2
        print(f"结果已写入：{written}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
