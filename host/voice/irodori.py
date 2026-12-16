# -*- coding: utf-8 -*-
"""Irodori-TTS v4 / v5 后端：HTTP 客户端 + ``TtsBackend`` 实现。

为什么还要“兼容 GsvClient”：
    ``GsvSpeakBackend`` 里的**播放队列 / 字幕气泡 / 口型时基 / 打断 close_active / 探针缓存**
    都与“合成客户端”无关，是 S3b 的公共管线。这里只替换**合成这一层**（``tts()`` / 探活 /
    权重与参考音频），播放与口型仍然复用同一套实现，避免复制一份播放器。

与 GSV 的区别：
    * **不依赖 ``resources/tts/voices.json``**：构造时注入轻量占位 ``VoiceProfile``，
      即使工作目录/公开便携包中没有 ``voices.json`` 也可正常初始化与 ``prepare()``；
    * 不需要 ``/set_*weights``（模型是合并后的单文件），调用直接 no-op；
    * 健康检查走 ``GET /health``（复用 ``GsvClient.probe`` 的 30 秒缓存逻辑）。

配置：
    ``tts.backend = "irodori"`` / ``"irodori-v5"`` 时由
    :func:`host.voice.service_speak.create_tts_backend` 选中；
    地址仍用 ``tts.endpoint``（v4 默认 ``http://127.0.0.1:9881``，v5 默认 ``http://127.0.0.1:8088``）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import requests

from . import gsv as gsv_mod
from .service_speak import GsvSpeakBackend, _cfg_get
from .style_caption import DEFAULT_V5_STYLE

__all__ = [
    "IrodoriClient",
    "IrodoriSpeakBackend",
    "IrodoriV5Client",
    "IrodoriV5SpeakBackend",
    "DEFAULT_V5_STYLE",
]


def _placeholder_profile(
    *,
    endpoint: str,
    voice_id: str,
    label: str,
    timeout_s: float,
) -> gsv_mod.VoiceProfile:
    """构造无磁盘 I/O 的占位 ``VoiceProfile``，彻底解耦 ``voices.json``。"""
    vid = str(voice_id or "mashiro").strip() or "mashiro"
    return gsv_mod.VoiceProfile(
        voice_id=vid,
        label=label,
        character=vid,
        api_base=str(endpoint or "").strip().rstrip("/"),
        timeout_s=float(timeout_s),
        gpt_weights=Path(""),
        sovits_weights=Path(""),
        ref_audio=Path(""),
        prompt_text="",
        prompt_lang="ja",
        text_lang="ja",
        params={},
    )


def _post_wav_stream(
    client: gsv_mod.GsvClient,
    url: str,
    payload: dict[str, Any],
    *,
    timeout_s: float | None,
    label: str,
    path_label: str,
) -> bytes:
    """流式 POST 合成 wav，对齐 ``GsvClient.tts`` 的打断/连接关闭与异常分类。"""
    timeout = float(timeout_s if timeout_s is not None else client._timeout_s)
    started = client._clock()
    with client._active_lock:
        client._cancel.clear()
    try:
        resp = client._session.post(
            url, json=payload, timeout=(5.0, timeout), stream=True,
        )
    except requests.RequestException as exc:
        if client._cancel.is_set():
            raise gsv_mod.GsvAborted(f"{label} tts 在合成阶段被中断") from exc
        raise gsv_mod.GsvServiceDown(f"POST {url} 失败（{label} 未起？）：{exc}") from exc
    except Exception as exc:  # noqa: BLE001
        if client._cancel.is_set():
            raise gsv_mod.GsvAborted(f"{label} tts 在合成阶段被中断") from exc
        raise gsv_mod.GsvServiceDown(f"POST {url} 失败（{label} 未起？）：{exc}") from exc

    with client._active_lock:
        if client._cancel.is_set():
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
            raise gsv_mod.GsvAborted(f"{label} tts 在连接建立期间被中断")
        client._active_response = resp

    try:
        if resp.status_code != 200:
            raw = resp.content[:300]
            raise gsv_mod.GsvError(
                f"{label} {path_label} 返回 HTTP {resp.status_code}：{raw!r}"
            )
        chunks: list[bytes] = []
        for piece in resp.iter_content(chunk_size=64 * 1024):
            if client._cancel.is_set():
                raise gsv_mod.GsvAborted(f"{label} tts 被中断")
            if piece:
                chunks.append(piece)
        data = b"".join(chunks)
        if not data or data[:4] != b"RIFF":
            raise gsv_mod.GsvError(f"{label} 返回的不是 wav：{data[:32]!r}")
        client.last_tts_ms = (client._clock() - started) * 1000.0
        return data
    except requests.RequestException as exc:
        if client._cancel.is_set():
            raise gsv_mod.GsvAborted(f"{label} tts 被中断（连接已 close）") from exc
        raise gsv_mod.GsvError(f"{label} 读取 {path_label} 响应失败：{exc}") from exc
    except OSError as exc:
        if client._cancel.is_set():
            raise gsv_mod.GsvAborted(f"{label} tts 被中断（连接已 close）") from exc
        raise gsv_mod.GsvError(f"{label} 读取 {path_label} 响应失败：{exc}") from exc
    finally:
        with client._active_lock:
            if client._active_response is resp:
                client._active_response = None
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass


class IrodoriClient(gsv_mod.GsvClient):
    """Irodori v4 合成客户端：协议面与 :class:`GsvClient` 对齐，不依赖 ``voices.json``。"""

    def __init__(
        self,
        *,
        endpoint: str = "http://127.0.0.1:9881",
        probe_cache_s: float = 30.0,
        timeout_s: float = 120.0,
        voice: str = "mashiro",
        session: requests.Session | None = None,
        clock=time.monotonic,
    ) -> None:
        ep = str(endpoint or "http://127.0.0.1:9881").strip().rstrip("/") or "http://127.0.0.1:9881"
        profile = _placeholder_profile(
            endpoint=ep, voice_id=voice, label="Irodori-TTS v4", timeout_s=timeout_s,
        )
        super().__init__(
            profile=profile,
            endpoint=ep,
            probe_cache_s=probe_cache_s,
            timeout_s=timeout_s,
            session=session,
            clock=clock,
        )
        self.voice = profile.voice_id

    # -- 探活（复用 GsvClient.probe 的 30 s 缓存）---------------------------
    def _probe_impl(self, *, deep: bool) -> gsv_mod.ProbeResult:  # noqa: ARG002
        started = self._clock()
        resp = None
        try:
            resp = self._session.get(self.endpoint + "/health", timeout=(2.0, 3.0))
            data: Any = {}
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}
            status_code = int(resp.status_code)
        except Exception as exc:  # noqa: BLE001
            return gsv_mod.ProbeResult(
                "service_down", f"irodori 未响应：{exc}", self._clock() - started,
                detail=str(self.endpoint),
            )
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
        if status_code != 200 or not isinstance(data, dict) or not data.get("ok"):
            return gsv_mod.ProbeResult(
                "tts_failed", f"irodori /health 返回 HTTP {status_code}",
                self._clock() - started, detail=str(data)[:200],
            )
        return gsv_mod.ProbeResult(
            "ok", f"irodori 就绪（{data.get('device', '?')}）",
            self._clock() - started, detail=json.dumps(data, ensure_ascii=False)[:200],
        )

    # -- 权重 / 参考音频：合并模型无需设置，保持幂等 --------------------------
    def set_weights(self, *, timeout_s: float = 300.0, voice_id: str | None = None) -> list[str]:
        self._weights_loaded = True
        self._invalidate_cache()
        return ["irodori: 合并模型已内置音色，忽略权重设置"]

    def set_refer_audio(self, *, timeout_s: float = 30.0, voice_id: str | None = None) -> str:
        return "irodori: 使用内置参考音频"

    # -- 合成 ---------------------------------------------------------------
    def tts(
        self,
        text: str,
        *,
        speed: float = 1.0,
        timeout_s: float | None = None,
        media_type: str | None = None,
        style_caption: str | None = None,
    ) -> bytes:
        body = str(text or "").strip()
        if not body:
            raise gsv_mod.GsvError("tts: 空文本不合成")
        payload = {"text": body, "speed": float(speed or 1.0), "steps": 32}
        return _post_wav_stream(
            self,
            self.endpoint + "/tts",
            payload,
            timeout_s=timeout_s,
            label="irodori",
            path_label="/tts",
        )


class IrodoriSpeakBackend(GsvSpeakBackend):
    """``TtsBackend`` 的 irodori 实现：合成走 irodori，播放/口型复用 S3b 管线。"""

    @property
    def name(self) -> str:
        return "irodori-tts-v4"

    def __init__(self, cfg: Any = None, *, endpoint: str | None = None, **kwargs: Any) -> None:
        cfg_obj = cfg
        ep = (
            str(endpoint or "").strip()
            or str(_cfg_get(cfg_obj, "tts.endpoint", "") or "").strip()
            or "http://127.0.0.1:9881"
        )
        client = kwargs.pop("client", None) or IrodoriClient(
            endpoint=ep,
            probe_cache_s=float(_cfg_get(cfg_obj, "tts.probe_cache_s", 30) or 30),
            timeout_s=float(_cfg_get(cfg_obj, "tts.timeout_s", 120) or 120),
            voice=str(_cfg_get(cfg_obj, "tts.voice_id", "mashiro") or "mashiro"),
        )
        super().__init__(cfg_obj, client=client, endpoint=ep, **kwargs)


class IrodoriV5Client(gsv_mod.GsvClient):
    """Irodori-TTS v5 官方 OpenAI 兼容服务端客户端（``/health`` + ``/v1/audio/speech``）。

    说明：v5 的服务端由 ``D:\\Irodori-TTS-5``（或它的工作副本）的
    ``work\\start_tts_server.ps1`` 启动，默认 ``127.0.0.1:8088``；模型是
    ``mashiro_v5_lora1500``（LoRA 已合并）。v5 只支持日语，不依赖 ``voices.json``。
    """

    def __init__(
        self,
        *,
        endpoint: str = "http://127.0.0.1:8088",
        probe_cache_s: float = 30.0,
        timeout_s: float = 120.0,
        voice: str = "mashiro",
        style_caption: str = DEFAULT_V5_STYLE,
        session: requests.Session | None = None,
        clock=time.monotonic,
    ) -> None:
        ep = str(endpoint or "http://127.0.0.1:8088").strip().rstrip("/") or "http://127.0.0.1:8088"
        profile = _placeholder_profile(
            endpoint=ep, voice_id=voice, label="Irodori-TTS v5", timeout_s=timeout_s,
        )
        super().__init__(
            profile=profile,
            endpoint=ep,
            probe_cache_s=probe_cache_s,
            timeout_s=timeout_s,
            session=session,
            clock=clock,
        )
        self.voice = profile.voice_id
        self.style_caption = str(style_caption or DEFAULT_V5_STYLE)

    def _probe_impl(self, *, deep: bool) -> gsv_mod.ProbeResult:  # noqa: ARG002
        started = self._clock()
        resp = None
        try:
            resp = self._session.get(self.endpoint + "/health", timeout=(2.0, 3.0))
            data: Any = {}
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}
            status_code = int(resp.status_code)
        except Exception as exc:  # noqa: BLE001
            return gsv_mod.ProbeResult(
                "service_down", f"irodori v5 未响应：{exc}", self._clock() - started,
                detail=str(self.endpoint),
            )
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
        if status_code != 200 or not isinstance(data, dict) or data.get("status") != "ok":
            return gsv_mod.ProbeResult(
                "tts_failed", f"irodori v5 /health 返回 HTTP {status_code}",
                self._clock() - started, detail=str(data)[:200],
            )
        runtime = data.get("runtime") if isinstance(data.get("runtime"), dict) else {}
        if not runtime.get("loaded"):
            return gsv_mod.ProbeResult(
                "tts_failed", "irodori v5 模型尚未加载完成",
                self._clock() - started, detail=str(runtime)[:200],
            )
        return gsv_mod.ProbeResult(
            "ok", f"irodori v5 就绪（{runtime.get('checkpoint', '?')}）",
            self._clock() - started, detail=str(data)[:200],
        )

    def set_weights(self, *, timeout_s: float = 300.0, voice_id: str | None = None) -> list[str]:
        self._weights_loaded = True
        self._invalidate_cache()
        return ["irodori-v5: 合并模型已内置音色，忽略权重设置"]

    def set_refer_audio(self, *, timeout_s: float = 30.0, voice_id: str | None = None) -> str:
        return "irodori-v5: 参考音由服务端 voices 目录管理"

    def tts(
        self,
        text: str,
        *,
        speed: float = 1.0,
        timeout_s: float | None = None,
        media_type: str | None = None,
        style_caption: str | None = None,
    ) -> bytes:
        body = str(text or "").strip()
        if not body:
            raise gsv_mod.GsvError("tts: 空文本不合成")
        payload = {
            "model": "irodori-tts",
            "input": body,
            "voice": self.voice,
            "response_format": "wav",
            "speed": float(speed or 1.0),
            "irodori": {"style_caption": (style_caption or self.style_caption)},
        }
        return _post_wav_stream(
            self,
            self.endpoint + "/v1/audio/speech",
            payload,
            timeout_s=timeout_s,
            label="irodori v5",
            path_label="/v1/audio/speech",
        )


class IrodoriV5SpeakBackend(GsvSpeakBackend):
    """``TtsBackend`` 的 Irodori-TTS v5 实现（OpenAI 兼容服务端）。"""

    @property
    def name(self) -> str:
        return "irodori-tts-v5"

    def __init__(self, cfg: Any = None, *, endpoint: str | None = None, **kwargs: Any) -> None:
        cfg_obj = cfg
        ep = (
            str(endpoint or "").strip()
            or str(_cfg_get(cfg_obj, "tts.endpoint", "") or "").strip()
            or "http://127.0.0.1:8088"
        )
        client = kwargs.pop("client", None) or IrodoriV5Client(
            endpoint=ep,
            probe_cache_s=float(_cfg_get(cfg_obj, "tts.probe_cache_s", 30) or 30),
            timeout_s=float(_cfg_get(cfg_obj, "tts.timeout_s", 120) or 120),
            voice=str(_cfg_get(cfg_obj, "tts.voice_id", "mashiro") or "mashiro"),
            style_caption=str(_cfg_get(cfg_obj, "tts.style_caption", "") or DEFAULT_V5_STYLE),
        )
        super().__init__(cfg_obj, client=client, endpoint=ep, **kwargs)
