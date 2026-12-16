# -*- coding: utf-8 -*-
"""S8 双端音频工具：BPAT 二进制帧封包、WAV→PCM s16le 提取分片、TTS 路由判定。

协议对齐（``docs/ARCHITECTURE.md`` §18.2）：
* 二进制帧：``b"BPAT" + struct.pack(">I", len) + PCM s16le``（8 字节头）；
* V5 兼容性：Irodori-TTS v5 整段返回 48 kHz WAV（支持 16-bit PCM / 24-bit PCM /
  32-bit PCM / 32-bit IEEE float），纯标准库解析为 ``pcm_s16le`` 并按样本帧边界分片；
* TTS 路由：``companion.tts_routing`` ∈ ``{"origin", "both"}``，决定桌面端与手机端谁出声。

注：另附 ``pack_bpat_stream_frame`` / ``unpack_bpat_stream_frame``（26 字节头变体
``BPAT + \\x01\\x01 + 16B streamId + >I seq``），供 Batch 3 真机 APK 联调核验帧头时按需切换。
"""

from __future__ import annotations

import math
import struct
import sys
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

__all__ = [
    "BPAT_FORMAT_LEN8",
    "BPAT_FORMAT_STREAM26",
    "BPAT_FORMATS",
    "BPAT_HEADER_SIZE",
    "BPAT_MAGIC",
    "BPAT_STREAM_HEADER_SIZE",
    "BPAT_STREAM_VERSION_KIND",
    "DEFAULT_BPAT_FORMAT",
    "DEFAULT_CHUNK_BYTES",
    "TTS_ROUTING_BOTH",
    "TTS_ROUTING_MODES",
    "TTS_ROUTING_ORIGIN",
    "BpatError",
    "TtsRouteDecision",
    "WavPcmData",
    "chunk_pcm_s16le",
    "extract_pcm_s16le_from_wav",
    "iter_bpat_frames_from_wav",
    "normalize_bpat_format",
    "normalize_tts_origin",
    "normalize_tts_routing",
    "pack_bpat_frame",
    "pack_bpat_stream_frame",
    "resolve_tts_routing",
    "unpack_bpat_frame",
    "unpack_bpat_stream",
    "unpack_bpat_stream_frame",
]

BPAT_MAGIC = b"BPAT"
BPAT_HEADER_SIZE = 8
BPAT_STREAM_VERSION_KIND = b"\x01\x01"
BPAT_STREAM_HEADER_SIZE = 26  # 4B magic + 2B (v=1,kind=1) + 16B streamId + 4B >I seq

BPAT_FORMAT_STREAM26 = "stream26"
BPAT_FORMAT_LEN8 = "len8"
BPAT_FORMATS: tuple[str, str] = (BPAT_FORMAT_STREAM26, BPAT_FORMAT_LEN8)
#: 与 BandoriPet 原版 companion_server.py:390-398 对齐的权威 26 字节帧头。
DEFAULT_BPAT_FORMAT = BPAT_FORMAT_STREAM26

#: 默认单帧 PCM 字节上限（32 KiB，按 2*channels 帧对齐；48 kHz 单声道 ≈ 341 ms/帧）。
DEFAULT_CHUNK_BYTES = 32768

TTS_ROUTING_ORIGIN = "origin"
TTS_ROUTING_BOTH = "both"
TTS_ROUTING_MODES: tuple[str, str] = (TTS_ROUTING_ORIGIN, TTS_ROUTING_BOTH)

_WAVE_FORMAT_PCM = 1
_WAVE_FORMAT_IEEE_FLOAT = 3
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE


class BpatError(ValueError):
    """BPAT 帧或 WAV 解码格式错误。"""


@dataclass(frozen=True, slots=True)
class WavPcmData:
    """从 WAV 字节提取出的 ``PCM s16le`` 及原始采样信息。"""

    pcm_s16le: bytes
    sample_rate: int
    channels: int
    source_bits_per_sample: int
    duration_s: float

    @property
    def frame_count(self) -> int:
        align = 2 * max(1, self.channels)
        return len(self.pcm_s16le) // align


@dataclass(frozen=True, slots=True)
class TtsRouteDecision:
    """一次发言在桌面端与手机端的音频路由决策。"""

    routing: str
    origin: str
    play_desktop: bool
    send_companion: bool


# --------------------------------------------------------------------------- #
# BPAT 二进制帧封包 / 解包
# --------------------------------------------------------------------------- #
def pack_bpat_frame(pcm_s16le: bytes) -> bytes:
    """封包为 ``b"BPAT" + struct.pack(">I", len(pcm)) + PCM s16le``。"""
    payload = bytes(pcm_s16le)
    if len(payload) > 0xFFFFFFFF:
        raise BpatError(f"PCM payload too large for u32 length: {len(payload)}")
    return BPAT_MAGIC + struct.pack(">I", len(payload)) + payload


def unpack_bpat_frame(frame: bytes) -> bytes:
    """解包单个 BPAT 帧，校验魔数与声明长度，返回 ``PCM s16le`` 字节。"""
    raw = bytes(frame)
    if len(raw) < BPAT_HEADER_SIZE:
        raise BpatError(f"BPAT frame too short: {len(raw)} bytes")
    if raw[:4] != BPAT_MAGIC:
        raise BpatError(f"invalid BPAT magic: {raw[:4]!r}")
    declared_len = struct.unpack_from(">I", raw, 4)[0]
    actual_len = len(raw) - BPAT_HEADER_SIZE
    if declared_len != actual_len:
        raise BpatError(f"BPAT length mismatch: declared={declared_len}, actual={actual_len}")
    return raw[BPAT_HEADER_SIZE:]


def unpack_bpat_stream(buffer: bytes) -> tuple[list[bytes], bytes]:
    """从流式字节缓冲解出尽可能多的完整 BPAT 帧，返回 ``(frames, remainder)``。"""
    buf = bytes(buffer)
    frames: list[bytes] = []
    offset = 0
    total = len(buf)
    while offset + BPAT_HEADER_SIZE <= total:
        if buf[offset:offset + 4] != BPAT_MAGIC:
            raise BpatError(f"invalid BPAT magic at offset {offset}: {buf[offset:offset + 4]!r}")
        length = struct.unpack_from(">I", buf, offset + 4)[0]
        end = offset + BPAT_HEADER_SIZE + length
        if end > total:
            break
        frames.append(buf[offset + BPAT_HEADER_SIZE:end])
        offset = end
    return frames, buf[offset:]


def pack_bpat_stream_frame(pcm_s16le: bytes, *, stream_id: bytes, seq: int) -> bytes:
    """可选 26 字节头变体：``b"BPAT\\x01\\x01" + 16B streamId + >I seq + PCM``。"""
    sid = bytes(stream_id)
    if len(sid) != 16:
        raise BpatError(f"stream_id must be 16 bytes, got {len(sid)}")
    if seq < 0 or seq > 0xFFFFFFFF:
        raise BpatError(f"seq out of u32 range: {seq}")
    return BPAT_MAGIC + BPAT_STREAM_VERSION_KIND + sid + struct.pack(">I", seq) + bytes(pcm_s16le)


def unpack_bpat_stream_frame(frame: bytes) -> tuple[bytes, int, bytes]:
    """解包 26 字节头变体，返回 ``(stream_id, seq, pcm_s16le)``。"""
    raw = bytes(frame)
    if len(raw) < BPAT_STREAM_HEADER_SIZE:
        raise BpatError(f"BPAT stream frame too short: {len(raw)}")
    if raw[:4] != BPAT_MAGIC or raw[4:6] != BPAT_STREAM_VERSION_KIND:
        raise BpatError(f"invalid BPAT stream header: {raw[:6]!r}")
    stream_id = raw[6:22]
    seq = struct.unpack_from(">I", raw, 22)[0]
    return stream_id, seq, raw[BPAT_STREAM_HEADER_SIZE:]


# --------------------------------------------------------------------------- #
# WAV → PCM s16le 提取（兼容 V5 48 kHz wav，纯标准库实现）
# --------------------------------------------------------------------------- #
def _pcm16_array_to_bytes(samples: array) -> bytes:
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def _convert_to_s16le(
    raw_data: bytes,
    *,
    audio_format: int,
    channels: int,
    bits_per_sample: int,
) -> bytes:
    if bits_per_sample <= 0 or bits_per_sample % 8 != 0:
        raise BpatError(f"unsupported bits_per_sample: {bits_per_sample}")
    bytes_per_sample = bits_per_sample // 8
    frame_align = bytes_per_sample * channels
    usable = (len(raw_data) // frame_align) * frame_align
    if usable <= 0:
        raise BpatError("WAV data chunk has 0 complete sample frames")
    trimmed = raw_data[:usable]

    if audio_format == _WAVE_FORMAT_PCM:
        if bits_per_sample == 16:
            return trimmed
        if bits_per_sample == 8:
            # 8-bit WAV 为无符号 [0, 255]
            out = array("h", ((b - 128) << 8 for b in trimmed))
            return _pcm16_array_to_bytes(out)
        if bits_per_sample == 24:
            out = array("h")
            for idx in range(0, usable, 3):
                # 24-bit LE 的高 16 位即 idx+1..idx+3
                val = struct.unpack_from("<h", trimmed, idx + 1)[0]
                out.append(val)
            return _pcm16_array_to_bytes(out)
        if bits_per_sample == 32:
            out = array("h")
            for (val,) in struct.iter_unpack("<i", trimmed):
                out.append(val >> 16)
            return _pcm16_array_to_bytes(out)
        raise BpatError(f"unsupported PCM bit depth: {bits_per_sample}")

    if audio_format == _WAVE_FORMAT_IEEE_FLOAT:
        if bits_per_sample == 32:
            fmt = "<f"
        elif bits_per_sample == 64:
            fmt = "<d"
        else:
            raise BpatError(f"unsupported IEEE float bit depth: {bits_per_sample}")
        out = array("h")
        for (sample,) in struct.iter_unpack(fmt, trimmed):
            if not math.isfinite(sample):
                clamped = 0.0
            elif sample >= 1.0:
                clamped = 1.0
            elif sample <= -1.0:
                clamped = -1.0
            else:
                clamped = sample
            scaled = int(round(clamped * 32767.0))
            if scaled > 32767:
                scaled = 32767
            elif scaled < -32768:
                scaled = -32768
            out.append(scaled)
        return _pcm16_array_to_bytes(out)

    raise BpatError(f"unsupported WAV audio_format: {audio_format}")


def extract_pcm_s16le_from_wav(wav_bytes: bytes) -> WavPcmData:
    """解析 WAV（含 V5 48 kHz 16-bit/float WAV），返回归一化后的 ``PCM s16le`` 数据。"""
    raw = bytes(wav_bytes or b"")
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise BpatError("not a valid RIFF/WAVE payload")

    fmt_chunk: bytes | None = None
    data_chunks: list[bytes] = []
    offset = 12
    total = len(raw)

    while offset + 8 <= total:
        chunk_id = raw[offset:offset + 4]
        chunk_size = struct.unpack_from("<I", raw, offset + 4)[0]
        data_start = offset + 8
        data_end = min(total, data_start + chunk_size)
        chunk_body = raw[data_start:data_end]
        if chunk_id == b"fmt ":
            fmt_chunk = chunk_body
        elif chunk_id == b"data":
            data_chunks.append(chunk_body)
        # RIFF 块按 2 字节偶对齐
        step = 8 + chunk_size + (chunk_size & 1)
        if step <= 8:
            break
        offset += step

    if fmt_chunk is None or len(fmt_chunk) < 16:
        raise BpatError("WAV missing valid 'fmt ' chunk")
    if not data_chunks:
        raise BpatError("WAV missing 'data' chunk")

    audio_format, channels, sample_rate, _byte_rate, _block_align, bits_per_sample = (
        struct.unpack_from("<HHIIHH", fmt_chunk, 0)
    )
    if audio_format == _WAVE_FORMAT_EXTENSIBLE:
        if len(fmt_chunk) < 40:
            raise BpatError("WAV EXTENSIBLE fmt chunk truncated")
        audio_format = struct.unpack_from("<H", fmt_chunk, 24)[0]

    if channels < 1:
        raise BpatError(f"invalid channel count: {channels}")
    if sample_rate <= 0:
        raise BpatError(f"invalid sample_rate: {sample_rate}")

    pcm_raw = b"".join(data_chunks)
    pcm_s16le = _convert_to_s16le(
        pcm_raw,
        audio_format=audio_format,
        channels=channels,
        bits_per_sample=bits_per_sample,
    )
    frame_count = len(pcm_s16le) // (2 * channels)
    duration_s = frame_count / float(sample_rate)
    return WavPcmData(
        pcm_s16le=pcm_s16le,
        sample_rate=sample_rate,
        channels=channels,
        source_bits_per_sample=bits_per_sample,
        duration_s=duration_s,
    )


def chunk_pcm_s16le(
    pcm_s16le: bytes,
    *,
    channels: int = 1,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> Iterator[bytes]:
    """按样本帧边界切分 ``PCM s16le``，避免把单个采样撕裂到两个 BPAT 帧里。"""
    raw = bytes(pcm_s16le)
    if not raw:
        return
    align = 2 * max(1, int(channels))
    usable = (len(raw) // align) * align
    if usable <= 0:
        return
    step = max(align, (int(chunk_bytes) // align) * align)
    for start in range(0, usable, step):
        yield raw[start:min(start + step, usable)]


def normalize_bpat_format(value: Any) -> str:
    """归一化 BPAT 帧头格式：``"stream26"``（默认，26B 原版头）或 ``"len8"``（8B 简化头）。"""
    raw = str(value or "").strip().lower()
    if raw in ("len8", "8b", "len", "simple"):
        return BPAT_FORMAT_LEN8
    if raw in ("stream26", "26b", "stream", "v1"):
        return BPAT_FORMAT_STREAM26
    return DEFAULT_BPAT_FORMAT


def iter_bpat_frames_from_wav(
    wav_bytes: bytes,
    *,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    bpat_format: str = DEFAULT_BPAT_FORMAT,
    stream_id: bytes | None = None,
    chunk_sequence: int = 0,
) -> tuple[WavPcmData, list[bytes]]:
    """一步从 WAV 提取 ``PCM s16le`` 并按 ``bpat_format`` 封包为 BPAT 帧列表。"""
    wav = extract_pcm_s16le_from_wav(wav_bytes)
    fmt = normalize_bpat_format(bpat_format)
    pieces = chunk_pcm_s16le(
        wav.pcm_s16le,
        channels=wav.channels,
        chunk_bytes=chunk_bytes,
    )
    if fmt == BPAT_FORMAT_LEN8:
        frames = [pack_bpat_frame(piece) for piece in pieces]
    else:
        import uuid  # noqa: PLC0415

        sid = bytes(stream_id) if stream_id is not None else uuid.uuid4().bytes
        base_seq = max(0, int(chunk_sequence)) * 100000
        frames = [
            pack_bpat_stream_frame(piece, stream_id=sid, seq=base_seq + idx)
            for idx, piece in enumerate(pieces)
        ]
    return wav, frames


# --------------------------------------------------------------------------- #
# companion.tts_routing（origin / both）判定
# --------------------------------------------------------------------------- #
def normalize_tts_routing(value: Any) -> str:
    """归一化 ``companion.tts_routing``（非法/空值回落 ``"origin"``）。"""
    mode = str(value or "").strip().lower()
    return mode if mode in TTS_ROUTING_MODES else TTS_ROUTING_ORIGIN


def normalize_tts_origin(origin: Any) -> str:
    """归一化请求来源：``"companion"``（手机）或 ``"desktop"``（桌面）。"""
    raw = str(origin or "").strip().lower()
    if raw in ("companion", "mobile", "phone", "android", "remote"):
        return "companion"
    return "desktop"


def resolve_tts_routing(
    routing: Any,
    *,
    origin: Any = "desktop",
    companion_connected: bool = False,
) -> TtsRouteDecision:
    """判定桌面端与手机端是否各自播放本轮 TTS。

    规则（``docs/ARCHITECTURE.md`` §18.3）：
    * ``origin``（默认）：谁发起谁播。手机发起时桌面静默（口型仍可照发）、只推 BPAT 给手机；
      桌面发起时只由桌面播，不推手机；
    * ``both``：桌面播放，同时若手机已连接则推送 BPAT 给手机同播。
    """
    mode = normalize_tts_routing(routing)
    src = normalize_tts_origin(origin)
    connected = bool(companion_connected)

    if mode == TTS_ROUTING_BOTH:
        return TtsRouteDecision(
            routing=mode,
            origin=src,
            play_desktop=True,
            send_companion=connected,
        )

    if src == "companion":
        return TtsRouteDecision(
            routing=mode,
            origin=src,
            play_desktop=False,
            send_companion=connected,
        )

    return TtsRouteDecision(
        routing=mode,
        origin=src,
        play_desktop=True,
        send_companion=False,
    )
