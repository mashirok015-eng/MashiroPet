"""唤醒词：sherpa-onnx 自定义 KWS（拼音 token 的 zipformer，中文）。

模型与词表格式（2024-01-01 wenetspeech 3.3M 版，已实机验证）
----------------------------------------------------------
* 权重：``encoder/decoder/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx``
* ``tokens.txt``：227 个 token，中文按**声母 + 韵母**拆（``x`` / ``iǎo`` / ``zh`` / ``ēn`` …）
* 关键词文件一行一个：``拼音 token 串 @显示文本``，如::

      x iǎo zh ēn b ái @小真白
      zh ēn b ái @真白

  想让唤醒更灵敏/更保守，可加 ``:boost #threshold``（本文件默认 ``:2.0 #0.25``，
  与 sherpa-onnx 官方示例一致）。

API 事实（sherpa-onnx 2.0.1，别照抄旧文档）
------------------------------------------
* ``spotter.get_result(stream)`` 返回的是 **str**（命中时 = ``@`` 后面的显示文本，
  未命中 = ``""``），**不是**带 ``.keyword/.score`` 的对象；本文件的 ``process()``
  因此返回 ``(keyword, score=0.0)``，score 字段保留但恒为 0（引擎不给分数）。

线程：``process()`` 由 pipeline 线程调用；本类不自带线程、不碰音频回调。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from shared.paths import app_root, resolve

__all__ = [
    "KwsConfig",
    "KwsError",
    "KeywordSpotter",
    "probe_kws_model",
    "find_kws_files",
]

log = logging.getLogger("voice.kws")


class KwsError(RuntimeError):
    """KWS 权重缺失 / 词表无法编码 / 引擎初始化失败。"""


# --------------------------------------------------------------------------- #
# 唤醒词 → 拼音 token（内置表；词表真的可配，见 KwsConfig.keywords_file）
# --------------------------------------------------------------------------- #
#: 默认唤醒词的 token 串（已对 tokens.txt 逐个校验过）
_WORD_TOKENS: dict[str, list[str]] = {
    "小真白": ["x", "iǎo", "zh", "ēn", "b", "ái"],
    "真白": ["zh", "ēn", "b", "ái"],
}

#: 常见字的声母+韵母（扩展唤醒词时能自动拼；不在表里就要求显式 keywords_file）
_CHAR_TOKENS: dict[str, list[str]] = {
    "小": ["x", "iǎo"],
    "真": ["zh", "ēn"],
    "白": ["b", "ái"],
    "你": ["n", "ǐ"],
    "好": ["h", "ǎo"],
    "早": ["z", "ǎo"],
    "晚": ["w", "ǎn"],
    "安": ["", "ān"],          # 零声母：直接用韵母 token
    "月": ["", "uè"],
    "小月": ["x", "iǎo"],
    "月月": ["", "uè"],
    "在": ["z", "ài"],
    "吗": ["m", "a"],
    "呀": ["", "iā"],
    "嗨": ["h", "āi"],
    "喂": ["w", "èi"],
    "浅": ["q", "iǎn"],
    "仓": ["c", "āng"],
}


@dataclass(slots=True)
class KwsConfig:
    """KWS 参数。``model_dir`` 可以是模型目录，也可以是它的父目录（自动找唯一模型）。"""

    model_dir: str = "resources/asr/kws-wenetspeech"
    wake_words: tuple[str, ...] = ("小真白", "真白")
    #: 显式关键词文件（覆盖内置拼音映射；「词表可配」的正式口子）
    keywords_file: str | None = None
    #: 选哪组 epoch（模型目录里有两组；12-avg-2 为默认，实测稳定）
    epoch: str = "epoch-12-avg-2"
    int8: bool = True
    num_threads: int = 1
    keywords_score: float = 2.0
    keywords_threshold: float = 0.25
    num_trailing_blanks: int = 1

    @property
    def model_path(self) -> Path:
        return resolve(self.model_dir)


# --------------------------------------------------------------------------- #
# 权重发现 / 自证探针
# --------------------------------------------------------------------------- #
def find_kws_files(model_dir: str | Path, *, epoch: str = "epoch-12-avg-2",
                   int8: bool = True) -> dict[str, Path]:
    """在模型目录里找齐 tokens/encoder/decoder/joiner。

    允许 ``model_dir`` 指向父目录（例如 ``resources/asr``）：自动找**唯一**一个含
    ``tokens.txt`` 的子目录，这样解包目录名不同也不影响。
    """
    p = Path(model_dir)
    if p.is_dir() and not (p / "tokens.txt").is_file():
        candidates = [d for d in sorted(p.iterdir()) if d.is_dir() and (d / "tokens.txt").is_file()]
        if len(candidates) == 1:
            p = candidates[0]
        elif len(candidates) > 1:
            named = [d for d in candidates if "kws" in d.name.lower()]
            if len(named) == 1:
                p = named[0]
    if not p.is_dir():
        raise KwsError(f"KWS 权重缺失: {p}（目录不存在）")

    def _pick(prefix: str) -> Path:
        exact = sorted(p.glob(f"{prefix}-{epoch}-chunk-*-left-*.onnx"))
        if not exact:
            exact = sorted(p.glob(f"{prefix}-*.onnx"))
        if not exact:
            raise KwsError(f"KWS 权重缺失: {p} 下没有 {prefix}-*.onnx")
        int8_files = [f for f in exact if f.name.endswith(".int8.onnx")]
        fp32_files = [f for f in exact if not f.name.endswith(".int8.onnx")]
        chosen = (int8_files or fp32_files) if int8 else (fp32_files or int8_files)
        # 优先 config 指定的 epoch（_pick 已经按 epoch 优先匹配）
        return chosen[0]

    files = {
        "tokens": p / "tokens.txt",
        "encoder": _pick("encoder"),
        "decoder": _pick("decoder"),
        "joiner": _pick("joiner"),
    }
    missing = [name for name, f in files.items() if not f.is_file()]
    if missing:
        raise KwsError(f"KWS 权重缺失: {p}（缺 {', '.join(missing)}）")
    return files


def probe_kws_model(config: KwsConfig) -> list[str]:
    """自证用：返回问题列表（空 = 文件齐）。不加载引擎。"""
    try:
        files = find_kws_files(config.model_path, epoch=config.epoch, int8=config.int8)
    except KwsError as exc:
        return [str(exc)]
    problems: list[str] = []
    for name, f in files.items():
        if f.stat().st_size < 1024:
            problems.append(f"KWS 权重未就绪: {f} 只有 {f.stat().st_size} 字节，像没下载完")
    tokens = _read_tokens(files["tokens"])
    if len(tokens) < 100:
        problems.append(f"KWS 权重未就绪: {files['tokens']} 只有 {len(tokens)} 个 token")
    if config.keywords_file is None:
        try:
            _encode_wake_words(config, tokens)
        except KwsError as exc:
            problems.append(str(exc))
    return problems


def _read_tokens(path: Path) -> dict[str, int]:
    tokens: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().rsplit(" ", 1)
            if len(parts) == 2 and parts[1].isdigit():
                tokens[parts[0]] = int(parts[1])
    except Exception as exc:                                  # noqa: BLE001
        raise KwsError(f"读 tokens.txt 失败 ({path}): {type(exc).__name__}: {exc}") from exc
    return tokens


def _encode_word(word: str, tokens: dict[str, int]) -> list[str]:
    """把中文唤醒词编码成模型 token 串；不认识的字抛 KwsError（附提示）。"""
    if word in _WORD_TOKENS:
        return list(_WORD_TOKENS[word])
    out: list[str] = []
    for ch in word:
        if ch.isspace():
            continue
        piece = _CHAR_TOKENS.get(ch)
        if piece is None:
            raise KwsError(
                f"唤醒词 {word!r} 里的字 {ch!r} 不在内置拼音表里；"
                f"请用 KwsConfig.keywords_file 显式给出 '拼音 token 串 @显示文本' 文件"
            )
        out.extend(piece)
    return [t for t in out if t]  # 零声母用 "" 占位


def _encode_wake_words(config: KwsConfig, tokens: dict[str, int]) -> list[tuple[str, list[str]]]:
    encoded: list[tuple[str, list[str]]] = []
    for word in config.wake_words:
        piece = _encode_word(word, tokens)
        missing = [t for t in piece if t not in tokens]
        if missing:
            raise KwsError(
                f"唤醒词 {word!r} 的 token {missing} 不在模型词表里 "
                f"（tokens.txt 共 {len(tokens)} 个）"
            )
        encoded.append((word, piece))
    if not encoded:
        raise KwsError("没有配置任何唤醒词（wake_words 为空）")
    return encoded


def _keywords_cache_path(content: str) -> Path:
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:12]
    cache_dir = app_root() / "resources" / "asr" / "_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"kws_keywords_{digest}.txt"


# --------------------------------------------------------------------------- #
# 引擎
# --------------------------------------------------------------------------- #
class KeywordSpotter:
    """sherpa-onnx KWS 的薄封装：``load()`` 一次，之后 ``process(block)`` 流式喂。"""

    def __init__(self, config: KwsConfig | None = None) -> None:
        self.config = config or KwsConfig()
        self._spotter: Any | None = None
        self._stream: Any | None = None
        self._files: dict[str, Path] | None = None
        self.keywords_file: Path | None = None
        self.ready = False
        self.blocks = 0
        self.hits = 0
        self.last_hit: str | None = None
        self.load_elapsed_s: float | None = None

    # -- 生命周期 ------------------------------------------------------ #
    def load(self) -> None:
        if self.ready:
            return
        import time  # 局部导入：本文件顶层保持轻量

        t0 = time.monotonic()
        cfg = self.config
        self._files = find_kws_files(cfg.model_path, epoch=cfg.epoch, int8=cfg.int8)
        tokens = _read_tokens(self._files["tokens"])
        if cfg.keywords_file:
            kw_file = resolve(cfg.keywords_file)
            if not kw_file.is_file():
                raise KwsError(f"KWS 关键词文件不存在: {kw_file}")
        else:
            lines = []
            for word, piece in _encode_wake_words(cfg, tokens):
                lines.append(
                    f"{' '.join(piece)} @{word} :{cfg.keywords_score:g} #{cfg.keywords_threshold:g}"
                )
            content = "\n".join(lines) + "\n"
            kw_file = _keywords_cache_path(content)
            if not kw_file.is_file() or kw_file.read_text(encoding="utf-8") != content:
                kw_file.write_text(content, encoding="utf-8")
        self.keywords_file = kw_file
        try:
            import sherpa_onnx  # noqa: PLC0415
        except Exception as exc:                              # noqa: BLE001
            raise KwsError(f"sherpa-onnx 不可用: {type(exc).__name__}: {exc}") from exc
        try:
            self._spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(self._files["tokens"]),
                encoder=str(self._files["encoder"]),
                decoder=str(self._files["decoder"]),
                joiner=str(self._files["joiner"]),
                keywords_file=str(kw_file),
                num_threads=int(cfg.num_threads),
                keywords_score=float(cfg.keywords_score),
                keywords_threshold=float(cfg.keywords_threshold),
                num_trailing_blanks=int(cfg.num_trailing_blanks),
                provider="cpu",
            )
            self._stream = self._spotter.create_stream()
        except Exception as exc:                              # noqa: BLE001
            raise KwsError(f"初始化 sherpa-onnx KeywordSpotter 失败: "
                           f"{type(exc).__name__}: {exc}") from exc
        self.ready = True
        self.load_elapsed_s = time.monotonic() - t0
        log.info("KWS 已加载: %s（关键词文件 %s，%.2fs）",
                 self._files["encoder"].name, kw_file.name, self.load_elapsed_s)

    def reset(self) -> None:
        """清掉流状态（唤醒命中后调，避免同一句重复命中）。"""
        if self._spotter is not None and self._stream is not None:
            try:
                self._spotter.reset_stream(self._stream)
            except Exception:                                 # noqa: BLE001
                log.debug("KWS reset 失败（忽略）", exc_info=True)

    # -- 推理 ---------------------------------------------------------- #
    def process(self, block: np.ndarray) -> list[tuple[str, float]]:
        """喂一块（任意长度，常规 512 点）；返回命中的 ``(keyword, score)`` 列表。

        ``score`` 恒为 0.0：sherpa-onnx 2.0.1 的 ``get_result`` 只给显示文本，不给分数。
        """
        if not self.ready or self._spotter is None or self._stream is None:
            raise KwsError("KWS 未加载（先调 load()）")
        audio = np.asarray(block, dtype=np.float32).reshape(-1)
        if audio.size == 0:
            return []
        self.blocks += 1
        hits: list[tuple[str, float]] = []
        try:
            self._stream.accept_waveform(16000, audio)
            while self._spotter.is_ready(self._stream):
                self._spotter.decode_stream(self._stream)
                result = self._spotter.get_result(self._stream)
                if result:
                    keyword = str(result)
                    self.hits += 1
                    self.last_hit = keyword
                    hits.append((keyword, 0.0))
                    self._spotter.reset_stream(self._stream)
        except Exception:                                     # noqa: BLE001
            log.exception("KWS 推理失败（本块跳过）")
        return hits

    # -- 读数 ---------------------------------------------------------- #
    def stats(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "model_dir": str(self.config.model_path),
            "keywords_file": str(self.keywords_file) if self.keywords_file else None,
            "wake_words": list(self.config.wake_words),
            "blocks": self.blocks,
            "hits": self.hits,
            "last_hit": self.last_hit,
            "load_s": self.load_elapsed_s,
        }
