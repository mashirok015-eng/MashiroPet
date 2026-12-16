# -*- coding: utf-8 -*-
"""TTS 合成音频磁盘缓存（原子写 + 索引 + 过期清理 + 线程安全）。

存储位置
--------
默认 ``<app_root>/data/tts_cache/``（见 :func:`default_cache_dir`，走 ``shared.paths.app_root``，
便携版与源码运行均落在每用户 ``data/`` 目录，已 gitignore）：

* ``<key>.wav``：完整合成的音频（只在整段合成无打断完成后写入）；
* ``index.json``：元数据索引（text / style_caption / backend / voice / speed /
  created_at / duration / sample_rate / size_bytes）。

设计要点
--------
* 键为 ``(backend, voice, style_caption, speed, text)`` 的稳定 SHA-256 摘要，
  进程重启后从历史重建气泡仍能命中同一份音频；
* 全部写盘走 ``tmp + os.replace`` 原子替换（带 Windows 杀软占用重试）；
* 损坏的 ``index.json`` 或缺失/空 ``.wav`` 不会崩溃，只视为未命中并清理脏索引；
* 目录不存在时只读方法（``get`` / ``stats`` / ``clear`` / ``prune_expired``）安全返回空，
  不主动建空目录。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
import time
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from shared import paths

__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "TtsAudioCache",
    "combine_wavs",
    "default_cache_dir",
    "format_cache_size",
    "inspect_wav",
    "make_cache_key",
]

log = logging.getLogger("voice.cache")

DEFAULT_RETENTION_DAYS = 7
_REPLACE_RETRIES = 15
_INDEX_VERSION = 1


def default_cache_dir() -> Path:
    """默认磁盘缓存目录：``<app_root>/data/tts_cache``。"""
    return paths.app_root() / "data" / "tts_cache"


def make_cache_key(
    backend: str,
    voice: str,
    style_caption: str,
    speed: float,
    text: str,
) -> str:
    """生成稳定缓存键（SHA-256 hex）：``(backend, voice, style_caption, speed, text)``。"""
    try:
        spd = round(float(speed if speed is not None else 1.0), 3)
    except (TypeError, ValueError):
        spd = 1.0
    payload = [
        str(backend or "").strip().lower(),
        str(voice or "").strip(),
        str(style_caption or "").strip(),
        f"{spd:.3f}",
        str(text or "").strip(),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def inspect_wav(wav_bytes: bytes) -> tuple[float, int]:
    """读取 WAV 时长（秒）与采样率；损坏/非标准格式返回 ``(0.0, 0)``。"""
    if not wav_bytes:
        return 0.0, 0
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = int(wf.getframerate() or 0)
            frames = int(wf.getnframes() or 0)
            duration = (frames / float(rate)) if rate > 0 else 0.0
            return round(duration, 4), rate
    except Exception:                                          # noqa: BLE001
        pass
    try:
        import soundfile as sf                               # noqa: PLC0415

        data, rate = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
        rate_i = int(rate or 0)
        n = int(len(data)) if data is not None else 0
        duration = (n / float(rate_i)) if rate_i > 0 else 0.0
        return round(duration, 4), rate_i
    except Exception:                                          # noqa: BLE001
        return 0.0, 0


def combine_wavs(wavs: Sequence[bytes]) -> bytes:
    """把多段 WAV 拼成一条完整 WAV（单段原样返回，不重编码）。"""
    items = [bytes(w) for w in wavs if w]
    if not items:
        return b""
    if len(items) == 1:
        return items[0]

    # 优先走标准库 wave（无损拼接同格式 PCM，快且零额外依赖）
    try:
        params: tuple[int, int, int, str, str] | None = None
        pcm_parts: list[bytes] = []
        for raw in items:
            with wave.open(io.BytesIO(raw), "rb") as wf:
                cur = (
                    wf.getnchannels(),
                    wf.getsampwidth(),
                    wf.getframerate(),
                    wf.getcomptype(),
                    wf.getcompname(),
                )
                if params is None:
                    params = cur
                elif cur[:4] != params[:4]:
                    raise ValueError("wav format mismatch")
                pcm_parts.append(wf.readframes(wf.getnframes()))
        if params is not None:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as out:
                out.setnchannels(params[0])
                out.setsampwidth(params[1])
                out.setframerate(params[2])
                out.setcomptype(params[3], params[4])
                for part in pcm_parts:
                    out.writeframes(part)
            return buf.getvalue()
    except Exception:                                          # noqa: BLE001
        pass

    # 回退 soundfile（支持 float/非 PCM 或声道差异）
    try:
        import numpy as np                                   # noqa: PLC0415
        import soundfile as sf                               # noqa: PLC0415

        arrays = []
        target_rate = 0
        for raw in items:
            arr, rate = sf.read(io.BytesIO(raw), dtype="float32", always_2d=False)
            if target_rate == 0:
                target_rate = int(rate)
            elif int(rate) != target_rate:
                raise ValueError(f"sample rate mismatch: {rate} != {target_rate}")
            if arr.ndim == 2:
                arr = arr.mean(axis=1)
            arrays.append(np.asarray(arr, dtype=np.float32))
        merged = np.concatenate(arrays)
        buf = io.BytesIO()
        sf.write(buf, merged, target_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()
    except Exception as exc:                                     # noqa: BLE001
        log.warning("[cache] 多段 WAV 拼接失败（放弃缓存）：%s", exc)
        return b""


def format_cache_size(num_bytes: int) -> str:
    """字节数转可读字符串（供设置页显示）。"""
    size = max(0, int(num_bytes or 0))
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024.0:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024.0 * 1024.0):.2f} MB"
    return f"{size / (1024.0 * 1024.0 * 1024.0):.2f} GB"


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    """原子写：写同目录临时文件 → flush/fsync → ``os.replace``（带重试）。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        last_exc: OSError | None = None
        for attempt in range(_REPLACE_RETRIES):
            try:
                os.replace(tmp, target)
                return
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.02 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


class TtsAudioCache:
    """线程安全的 TTS 音频磁盘缓存。"""

    def __init__(self, cache_dir: str | os.PathLike[str] | None = None) -> None:
        self.cache_dir: Path = (
            Path(cache_dir) if cache_dir is not None else default_cache_dir()
        )
        self.index_path: Path = self.cache_dir / "index.json"
        self._lock = threading.RLock()

    def wav_path(self, key: str) -> Path:
        safe = "".join(ch for ch in str(key or "") if ch.isalnum() or ch in ("-", "_"))
        return self.cache_dir / f"{safe}.wav"

    def _load_index_unlocked(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return {"version": _INDEX_VERSION, "entries": {}}
        try:
            raw = self.index_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except Exception as exc:                                 # noqa: BLE001
            log.warning("[cache] index.json 损坏，按空索引恢复（%s）：%s",
                        self.index_path, exc)
        return {"version": _INDEX_VERSION, "entries": {}}

    def _save_index_unlocked(self, index: dict[str, Any]) -> None:
        raw = json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write_bytes(self.index_path, raw)

    def put(
        self,
        key: str,
        wav_bytes: bytes,
        *,
        text: str = "",
        style_caption: str = "",
        backend: str = "",
        voice: str = "",
        speed: float = 1.0,
        now: float | None = None,
    ) -> bool:
        """写入一条完整合成音频与索引元数据（原子写）。"""
        if not key or not wav_bytes:
            return False
        duration, sample_rate = inspect_wav(wav_bytes)
        created_at = float(time.time() if now is None else now)
        try:
            spd = round(float(speed if speed is not None else 1.0), 3)
        except (TypeError, ValueError):
            spd = 1.0

        with self._lock:
            try:
                wav_file = self.wav_path(key)
                _atomic_write_bytes(wav_file, bytes(wav_bytes))
                index = self._load_index_unlocked()
                entries = index.setdefault("entries", {})
                entries[key] = {
                    "key": key,
                    "text": str(text or ""),
                    "style_caption": str(style_caption or ""),
                    "backend": str(backend or ""),
                    "voice": str(voice or ""),
                    "speed": spd,
                    "created_at": created_at,
                    "duration": duration,
                    "sample_rate": sample_rate,
                    "size_bytes": len(wav_bytes),
                }
                self._save_index_unlocked(index)
                return True
            except Exception as exc:                             # noqa: BLE001
                log.warning("[cache] 写入缓存失败 key=%s：%s", key[:12], exc)
                return False

    def get(self, key: str) -> bytes | None:
        """读取缓存音频；不存在或损坏返回 ``None``。"""
        if not key:
            return None
        with self._lock:
            wav_file = self.wav_path(key)
            if not wav_file.is_file():
                # 清理悬空索引
                if self.index_path.is_file():
                    index = self._load_index_unlocked()
                    if key in index.get("entries", {}):
                        index["entries"].pop(key, None)
                        try:
                            self._save_index_unlocked(index)
                        except OSError:
                            pass
                return None
            try:
                data = wav_file.read_bytes()
            except OSError as exc:
                log.warning("[cache] 读取缓存失败 key=%s：%s", key[:12], exc)
                return None
            if not data:
                return None
            return data

    def has(self, key: str) -> bool:
        """缓存是否存在且非空。"""
        if not key:
            return False
        with self._lock:
            wav_file = self.wav_path(key)
            try:
                return wav_file.is_file() and wav_file.stat().st_size > 0
            except OSError:
                return False

    def get_meta(self, key: str) -> dict[str, Any] | None:
        """读取指定键的索引元数据副本。"""
        if not key:
            return None
        with self._lock:
            index = self._load_index_unlocked()
            entry = index.get("entries", {}).get(key)
            return dict(entry) if isinstance(entry, dict) else None

    def stats(self) -> tuple[int, int]:
        """返回 ``(缓存条数, 总字节数)``；目录不存在时返回 ``(0, 0)``。"""
        with self._lock:
            if not self.cache_dir.is_dir():
                return 0, 0
            count = 0
            total = 0
            try:
                for p in self.cache_dir.iterdir():
                    if p.is_file() and p.suffix.lower() == ".wav":
                        try:
                            sz = p.stat().st_size
                        except OSError:
                            continue
                        if sz > 0:
                            count += 1
                            total += sz
            except OSError:
                return 0, 0
            return count, total

    def clear(self) -> int:
        """清空全部缓存音频与索引，返回删除条数。"""
        with self._lock:
            if not self.cache_dir.is_dir():
                return 0
            removed = 0
            for p in list(self.cache_dir.iterdir()):
                if p.is_file() and (p.suffix.lower() == ".wav" or ".tmp." in p.name):
                    try:
                        p.unlink()
                        if p.suffix.lower() == ".wav":
                            removed += 1
                    except OSError:
                        pass
            if self.index_path.is_file():
                try:
                    index = self._load_index_unlocked()
                    removed = max(removed, len(index.get("entries", {})))
                    self._save_index_unlocked({"version": _INDEX_VERSION, "entries": {}})
                except OSError:
                    pass
            return removed

    def prune_expired(
        self,
        retention_days: float = DEFAULT_RETENTION_DAYS,
        *,
        now: float | None = None,
    ) -> int:
        """删除超过 ``retention_days`` 天的过期条目；``<= 0`` 表示不自动过期。"""
        try:
            days = float(retention_days)
        except (TypeError, ValueError):
            days = float(DEFAULT_RETENTION_DAYS)
        if days <= 0:
            return 0
        with self._lock:
            if not self.cache_dir.is_dir():
                return 0
            cur_now = float(time.time() if now is None else now)
            cutoff = cur_now - days * 86400.0
            index = self._load_index_unlocked()
            entries = index.get("entries", {})
            removed = 0
            expired_keys: list[str] = []
            for key, meta in list(entries.items()):
                try:
                    created_at = float((meta or {}).get("created_at") or 0.0)
                except (TypeError, ValueError):
                    created_at = 0.0
                wav_file = self.wav_path(key)
                if created_at < cutoff or not wav_file.is_file():
                    expired_keys.append(key)
            for key in expired_keys:
                entries.pop(key, None)
                wav_file = self.wav_path(key)
                if wav_file.is_file():
                    try:
                        wav_file.unlink()
                        removed += 1
                    except OSError:
                        pass
            # 同时清理索引外孤立过期 wav（例如崩溃遗留）
            try:
                for p in list(self.cache_dir.iterdir()):
                    if not (p.is_file() and p.suffix.lower() == ".wav"):
                        continue
                    stem = p.stem
                    if stem in entries:
                        continue
                    try:
                        if p.stat().st_mtime < cutoff:
                            p.unlink()
                            removed += 1
                    except OSError:
                        pass
            except OSError:
                pass
            if expired_keys and self.index_path.is_file():
                try:
                    self._save_index_unlocked(index)
                except OSError as exc:
                    log.warning("[cache] 保存清理后索引失败：%s", exc)
            elif expired_keys:
                try:
                    self._save_index_unlocked(index)
                except OSError:
                    pass
            return removed
