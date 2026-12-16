# -*- coding: utf-8 -*-
"""GPT-SoVITS ``api_v2.py`` 客户端（端口 9880，见 ``resources/tts/spec/gsv-api.md``）。

能力
----
* :meth:`GsvClient.set_weights` —— 起服务后设一次 GPT/SoVITS 权重（URL 编码、绝对路径）；
* :meth:`GsvClient.set_refer_audio` —— 设默认参考音频（可选优化；合成时仍显式传）；
* :meth:`GsvClient.tts` —— ``POST /tts``，**20 个参数**（真白实际值见 ``voices.json``），
  超时 **120 s**（首次合成含加载），返回 wav 字节；
* :meth:`GsvClient.probe` —— 探针，**结果缓存 30 s**，能分别报出
  「服务未起 / 权重未设 / 参考音频缺失 / 合成失败」四种具体错；
* :meth:`GsvClient.close_active` —— **打断时 close 未完成的 response**
  （不 close 会挂死读线程 + 泄漏连接，D-001 明确点名的坑）。

边界
----
* 只读 ``resources/tts/voices.json``；不写任何 resources。
* 本模块是**同步阻塞**的：HTTP 调用方（``service_speak.py``）用 ``asyncio.to_thread``。
* 权重路径若与本机不同，改 ``voices.json``，不改代码。
"""

from __future__ import annotations

import dataclasses
import json
import logging
import socket as socketlib
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import requests

from shared import paths as shared_paths

__all__ = [
    "DEFAULT_ENDPOINT",
    "DEFAULT_PROBE_CACHE_S",
    "DEFAULT_TIMEOUT_S",
    "PROBE_KINDS",
    "TTS_PARAM_KEYS",
    "GsvAborted",
    "GsvClient",
    "GsvError",
    "GsvRefAudioMissing",
    "GsvServiceDown",
    "GsvWeightsNotSet",
    "ProbeResult",
    "VoiceProfile",
    "load_voice_profile",
    "load_voices_file",
]

log = logging.getLogger("voice.gsv")

#: 默认服务地址（与 ``shared/config.py`` 的 ``tts.endpoint`` 一致）。
DEFAULT_ENDPOINT = "http://127.0.0.1:9880"

#: 合成超时（``spec/gsv-api.md`` §4：给 120 秒，首次含模型加载）。
DEFAULT_TIMEOUT_S = 120.0

#: 探针缓存（D-001：缓存 30 s，别每条都探）。
DEFAULT_PROBE_CACHE_S = 30.0

#: 探针能报出的状态（自证按这四种检查）。
PROBE_KINDS = ("ok", "service_down", "weights_unset", "ref_audio_missing", "tts_failed")

#: ``POST /tts`` 的 20 个字段（顺序同 ``spec/gsv-api.md`` §2 的表）。
TTS_PARAM_KEYS: tuple[str, ...] = (
    "text",
    "text_lang",
    "ref_audio_path",
    "aux_ref_audio_paths",
    "prompt_text",
    "prompt_lang",
    "top_k",
    "top_p",
    "temperature",
    "text_split_method",
    "batch_size",
    "batch_threshold",
    "split_bucket",
    "speed_factor",
    "fragment_interval",
    "streaming_mode",
    "seed",
    "parallel_infer",
    "repetition_penalty",
    "media_type",
)

#: 权重错误响应里可能出现的字样（用来把「权重未设」和其它失败区分开）。
_WEIGHT_ERROR_HINTS = (
    "weight", "weights", "ckpt", "pth", "未加载", "请先", "not loaded", "not initialized",
    "model is not loaded", "load model", "加载模型",
)

#: 参考音频错误响应里可能出现的字样（**别用裸 "ref_audio"**：``aux_ref_audio_paths``
#: 这种字段名的 pydantic 校验错误会被误判成「参考音频缺失」）。
_REF_ERROR_HINTS = (
    "ref_audio_path not found", "reference audio not found", "参考音频不存在",
    "参考音频缺失", "音频路径不存在", "no such file", "does not exist",
)


# --------------------------------------------------------------------------- #
# 异常 / 结果
# --------------------------------------------------------------------------- #
class GsvError(RuntimeError):
    """GSV 调用失败的基类。"""

    kind = "tts_failed"


class GsvServiceDown(GsvError):
    kind = "service_down"


class GsvWeightsNotSet(GsvError):
    kind = "weights_unset"


class GsvRefAudioMissing(GsvError):
    kind = "ref_audio_missing"


class GsvAborted(GsvError):
    kind = "aborted"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """探针结果。``kind`` ∈ :data:`PROBE_KINDS`；``ok`` = ``kind == "ok"``。"""

    kind: str
    message: str
    elapsed_s: float = 0.0
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "ok"

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "kind": self.kind,
            "message": self.message,
            "elapsed_s": round(self.elapsed_s, 3),
            "detail": self.detail,
        }


# --------------------------------------------------------------------------- #
# 音色配置（只读 resources/tts/voices.json）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class VoiceProfile:
    """一个音色的全部配置（``voices.json`` 的归一化视图）。"""

    voice_id: str
    label: str
    character: str
    api_base: str
    timeout_s: float
    gpt_weights: Path
    sovits_weights: Path
    ref_audio: Path
    prompt_text: str
    prompt_lang: str
    text_lang: str
    params: Mapping[str, Any] = field(default_factory=dict)
    ref_audio_candidates: tuple[Path, ...] = ()
    source_file: Path | None = None

    def tts_payload(self, text: str, *, speed: float = 1.0) -> dict[str, Any]:
        """组装 ``POST /tts`` 的 20 个字段（真白实际值 + 覆盖项）。"""
        params = dict(self.params)
        params["speed_factor"] = _clamp_speed(speed)
        payload: dict[str, Any] = {
            "text": str(text),
            "text_lang": self.text_lang,
            "ref_audio_path": str(self.ref_audio),
            # 真机 api_v2（v2ProPlus）的 pydantic 模型要求这里是 list，传 None 会 400
            # （实测：[{'type':'list_type','loc':['body','aux_ref_audio_paths']}]）→ 用空列表。
            "aux_ref_audio_paths": [],
            "prompt_text": self.prompt_text,
            "prompt_lang": self.prompt_lang,
            **params,
        }
        for key in TTS_PARAM_KEYS:
            payload.setdefault(key, None)
        return {key: payload[key] for key in TTS_PARAM_KEYS}

    @property
    def params_count(self) -> int:
        return len(TTS_PARAM_KEYS)


def _clamp_speed(speed: float) -> float:
    """语速收窄到 [0.9, 1.1]（ARCHITECTURE §8.5：GSV 对语速敏感，1.25 会机械）。"""
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return 1.0
    if value != value:                                   # NaN
        return 1.0
    return max(0.9, min(1.1, value))


def load_voices_file(voices_file: str | Path | None = None) -> dict[str, Any]:
    """读 ``resources/tts/voices.json``（只读；相对路径按 app 根解析）。"""
    path = shared_paths.resolve(voices_file or "resources/tts/voices.json")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise GsvWeightsNotSet(f"音色注册表不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise GsvError(f"音色注册表不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, dict) or not isinstance(data.get("voices"), dict):
        raise GsvError(f"音色注册表缺少 voices 段：{path}")
    return data


def load_voice_profile(
    voice_id: str | None = None,
    *,
    voices_file: str | Path | None = None,
) -> VoiceProfile:
    """按 ``voice_id``（默认 ``default_voice``）读出 :class:`VoiceProfile`。

    只做「读 + 路径补全」，**不检查文件是否存在**（那由 :meth:`GsvClient.probe` 分别报错）。
    """
    data = load_voices_file(voices_file)
    voices = data["voices"]
    chosen = voice_id or data.get("default_voice") or next(iter(voices))
    if chosen not in voices:
        raise GsvError(f"voices.json 里没有 voice_id={chosen!r}（有：{sorted(voices)}）")
    raw = voices[chosen] or {}
    source = shared_paths.resolve(voices_file or "resources/tts/voices.json")
    try:
        profile = VoiceProfile(
            voice_id=str(chosen),
            label=str(raw.get("label") or chosen),
            character=str(raw.get("character") or chosen),
            api_base=str(raw.get("api_base") or DEFAULT_ENDPOINT).rstrip("/"),
            timeout_s=float(raw.get("timeout_s") or DEFAULT_TIMEOUT_S),
            gpt_weights=shared_paths.resolve(str(raw.get("gpt_weights") or "")),
            sovits_weights=shared_paths.resolve(str(raw.get("sovits_weights") or "")),
            ref_audio=shared_paths.resolve(str(raw.get("ref_audio") or "")),
            prompt_text=str(raw.get("prompt_text") or ""),
            prompt_lang=str(raw.get("prompt_lang") or "ja"),
            text_lang=str(raw.get("text_lang") or "ja"),
            params=dict(raw.get("params") or {}),
            ref_audio_candidates=tuple(
                shared_paths.resolve(str(p)) for p in (raw.get("ref_audio_candidates") or [])
            ),
            source_file=Path(source),
        )
    except (TypeError, ValueError) as exc:
        raise GsvError(f"voices.json 的 voice_id={chosen!r} 字段不合法：{exc}") from exc
    missing_params = [key for key in TTS_PARAM_KEYS[6:] if key not in profile.params]
    if missing_params:                                   # 只提示，不擅自改配置
        log.warning("voices.json[%s].params 缺少字段 %s（用 GSV 默认值）", chosen, missing_params)
    return profile


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #
class GsvClient:
    """GPT-SoVITS HTTP 客户端（同步阻塞；线程安全够用：单句串行 + 打断）。"""

    name = "gpt-sovits-api-v2"

    def __init__(
        self,
        voice_id: str | None = None,
        *,
        profile: VoiceProfile | None = None,
        voices_file: str | Path | None = None,
        endpoint: str | None = None,
        timeout_s: float | None = None,
        probe_cache_s: float = DEFAULT_PROBE_CACHE_S,
        session: requests.Session | None = None,
        clock=time.monotonic,
    ) -> None:
        self._profile = profile or load_voice_profile(voice_id, voices_file=voices_file)
        if endpoint:
            self._profile = dataclasses.replace(self._profile, api_base=endpoint.rstrip("/"))
        self._timeout_s = float(timeout_s if timeout_s is not None else self._profile.timeout_s)
        self._probe_cache_s = max(0.0, float(probe_cache_s))
        self._session = session or requests.Session()
        self._clock = clock
        self._lock = threading.Lock()
        self._active_lock = threading.Lock()
        self._active_response: requests.Response | None = None
        self._cancel = threading.Event()
        # 探针缓存：deep=False（活）+ deep=True（含合成）；都按 probe_cache_s 过期
        self._cache: dict[bool, tuple[float, ProbeResult]] = {}
        self._weights_loaded = False
        self.last_tts_ms: float = 0.0

    # -- 只读 ---------------------------------------------------------------
    @property
    def profile(self) -> VoiceProfile:
        return self._profile

    @property
    def endpoint(self) -> str:
        return self._profile.api_base

    @property
    def weights_loaded(self) -> bool:
        return self._weights_loaded

    @property
    def available(self) -> bool:
        """服务在不在（**活探针**，缓存 30 s；不含权重状态的深度合成）。

        ``TtsBackend.available`` 用它回答「服务在不在」这一道检查：
        权重是 :meth:`prepare` 的职责，不在这里每次重设。
        """
        return self.probe(deep=False).ok

    # -- 权重 / 参考音频 ----------------------------------------------------
    def _get_json(self, path: str, *, timeout: float) -> dict[str, Any]:
        url = self.endpoint + path
        try:
            resp = self._session.get(url, timeout=(5.0, timeout), stream=False)
        except requests.RequestException as exc:
            raise GsvServiceDown(f"连接 {self.endpoint} 失败：{exc}") from exc
        body = resp.content
        if resp.status_code != 200:
            raise GsvError(f"{path} 返回 HTTP {resp.status_code}：{_snippet(body)}")
        try:
            data = json.loads(body.decode("utf-8", "replace") or "{}")
        except json.JSONDecodeError:
            data = {"raw": _snippet(body)}
        return data if isinstance(data, dict) else {"raw": data}

    def set_weights(self, *, timeout_s: float = 300.0, voice_id: str | None = None) -> list[str]:
        """设 GPT/SoVITS 权重（每次起服务后必须做一次；顺序错了会输出别人的声音）。

        返回 GPT/SoVITS 两条服务端 message（日志用）。路径不存在 → :class:`GsvWeightsNotSet`。
        """
        profile = self._profile if voice_id is None else load_voice_profile(voice_id)
        for label, path in (("GPT", profile.gpt_weights), ("SoVITS", profile.sovits_weights)):
            if not Path(path).is_file():
                raise GsvWeightsNotSet(f"{label} 权重文件不存在：{path}")
        messages: list[str] = []
        for label, endpoint, path in (
            ("GPT", "/set_gpt_weights", profile.gpt_weights),
            ("SoVITS", "/set_sovits_weights", profile.sovits_weights),
        ):
            query = urllib.parse.quote(str(Path(path)), safe="")
            started = self._clock()
            data = self._get_json(f"{endpoint}?weights_path={query}", timeout=timeout_s)
            message = str(data.get("message") or data.get("raw") or "ok")
            messages.append(f"{label}: {message}")
            log.info("[gsv] %s 权重已载（%.1f s）：%s", label, self._clock() - started, message)
        self._weights_loaded = True
        self._invalidate_cache()
        return messages

    def set_refer_audio(self, *, timeout_s: float = 30.0, voice_id: str | None = None) -> str:
        """设默认参考音频（``GET /set_refer_audio``；合成时仍会显式传路径）。"""
        profile = self._profile if voice_id is None else load_voice_profile(voice_id)
        if not Path(profile.ref_audio).is_file():
            raise GsvRefAudioMissing(f"参考音频不存在：{profile.ref_audio}")
        query = urllib.parse.quote(str(Path(profile.ref_audio)), safe="")
        data = self._get_json(f"/set_refer_audio?refer_audio_path={query}", timeout=timeout_s)
        message = str(data.get("message") or data.get("raw") or "ok")
        log.info("[gsv] 默认参考音频已设：%s", message)
        return message

    # -- 合成 ---------------------------------------------------------------
    def tts(
        self,
        text: str,
        *,
        speed: float = 1.0,
        timeout_s: float | None = None,
        media_type: str | None = None,
        style_caption: str | None = None,  # 仅 irodori-v5 用；GSV 忽略
    ) -> bytes:
        """合成一句日语，返回 wav 字节（阻塞；超时默认 120 s）。

        打断：另一线程调 :meth:`close_active` → 这里抛 :class:`GsvAborted`，
        响应在 ``finally`` 里被 ``close()``（**不留半截连接**）。
        """
        body = str(text or "").strip()
        if not body:
            raise GsvError("tts: 空文本不合成")
        payload = self._profile.tts_payload(body, speed=speed)
        if media_type:
            payload["media_type"] = media_type
        with self._active_lock:
            self._cancel.clear()
        timeout = float(timeout_s if timeout_s is not None else self._timeout_s)
        started = self._clock()
        url = self.endpoint + "/tts"
        try:
            resp = self._session.post(
                url, json=payload, timeout=(5.0, timeout), stream=True,
            )
        except requests.RequestException as exc:
            if self._cancel.is_set():
                raise GsvAborted("tts 在合成阶段被中断") from exc
            raise GsvServiceDown(f"POST {url} 失败（服务未起？）：{exc}") from exc
        with self._active_lock:
            self._active_response = resp
        try:
            chunk = resp.iter_content(chunk_size=64 * 1024)
            if resp.status_code != 200:
                raw = b"".join(_iter_safe(chunk))
                raise _classify_http_error(resp, raw)
            content_type = str(resp.headers.get("Content-Type") or "").lower()
            chunks: list[bytes] = []
            for piece in chunk:
                if self._cancel.is_set():
                    raise GsvAborted("tts 在读取响应时被中断")
                if piece:
                    chunks.append(piece)
            data = b"".join(chunks)
            is_audio = content_type.startswith("audio") or data[:4] == b"RIFF"
            if not data or not is_audio:
                raise _classify_body_error(content_type, data)
            self.last_tts_ms = (self._clock() - started) * 1000.0
            return data
        except requests.RequestException as exc:
            if self._cancel.is_set():
                raise GsvAborted("tts 被中断（连接已 close）") from exc
            raise GsvError(f"读取 /tts 响应失败：{exc}") from exc
        finally:
            with self._active_lock:
                if self._active_response is resp:
                    self._active_response = None
            try:
                resp.close()
            except Exception:                            # noqa: BLE001 —— close 失败不影响主流程
                log.debug("[gsv] close response 失败（忽略）", exc_info=True)

    def close_active(self) -> bool:
        """打断：close 未完成的 /tts response。返回是否真的 close 了一个响应。

        只调 ``resp.close()`` 在「另一个线程正阻塞读 socket」时会等读超时（实测能卡 0.5 s），
        所以先 **shutdown 底层 socket** 把读线程立刻踹醒，再 close —— 这才是「不挂死」。
        **幂等**：没有在途请求时返回 ``False``，不抛。
        """
        with self._active_lock:
            resp = self._active_response
            self._cancel.set()                            # 无论有没有在途响应都打取消标记
            if resp is None:
                return False
        log.info("[gsv] 打断：close 未完成的 /tts response（防挂死/连接泄漏）")
        sock = _socket_of(resp)
        if sock is not None:
            try:
                sock.shutdown(socketlib.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        try:
            resp.close()
        except Exception:                                # noqa: BLE001
            log.debug("[gsv] close_active 异常（忽略）", exc_info=True)
        return True

    def reset_after_abort(self) -> None:
        """打断后清掉取消标记（下一次 tts 自己也会清，这里给自证脚本用）。"""
        with self._active_lock:
            self._cancel.clear()

    # -- 探针 ---------------------------------------------------------------
    def probe(
        self,
        *,
        deep: bool = True,
        force: bool = False,
        use_cache: bool = True,
    ) -> ProbeResult:
        """探针：服务在不在 / 权重设没设 / 参考音频在不在（缓存 30 s）。

        ``deep=True`` 会做一次极小样合成（"あ"）自证「权重确实可用」，耗时可达数秒；
        ``deep=False`` 只探服务是否在（轻量，供 ``available`` 用）。
        """
        now = self._clock()
        if use_cache and not force:
            cached = self._cache.get(deep)
            if cached is not None and now - cached[0] < self._probe_cache_s:
                return cached[1]
        result = self._probe_impl(deep=deep)
        self._cache[deep] = (now, result)
        return result

    def _invalidate_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def _probe_impl(self, *, deep: bool) -> ProbeResult:
        started = self._clock()

        def done(kind: str, message: str, detail: str = "") -> ProbeResult:
            return ProbeResult(kind, message, self._clock() - started, detail)

        # ① 服务在不在（任何 HTTP 响应都算在；连接失败/超时才是不在）
        try:
            resp = self._session.get(self.endpoint + "/", timeout=(2.0, 3.0), stream=False)
            _ = resp.status_code                          # 404 也算在（api_v2 没有根路由）
            resp.close()
        except requests.RequestException as exc:
            return done("service_down",
                        f"服务未起：{self.endpoint} 连不上（{type(exc).__name__}）",
                        str(exc))

        # ② 权重（先看本地文件；deep 时再让服务端自证一次）
        for label, path in (("GPT", self._profile.gpt_weights), ("SoVITS", self._profile.sovits_weights)):
            if not Path(path).is_file():
                return done("weights_unset", f"权重未设：{label} 权重文件不存在：{path}",
                            "改 resources/tts/voices.json 里的路径，别改代码")
        # ③ 参考音频
        if not Path(self._profile.ref_audio).is_file():
            return done("ref_audio_missing",
                        f"参考音频缺失：{self._profile.ref_audio}",
                        "voices.json 的 ref_audio 必须是存在的绝对路径")
        if not self._profile.prompt_text.strip():
            return done("ref_audio_missing", "参考音频缺失：prompt_text 为空（必须与参考音频逐字一致）")

        if not deep:
            return done("ok", f"服务在：{self.endpoint}")

        # ④ 极小样合成：让服务端证明「权重已加载且能出声」
        try:
            wav = self.tts("あ", timeout_s=self._timeout_s)
        except GsvAborted:
            return done("tts_failed", "探针合成被中断", "aborted")
        except GsvWeightsNotSet as exc:
            return done("weights_unset", f"权重未设：{exc}", exc.kind)
        except GsvRefAudioMissing as exc:
            return done("ref_audio_missing", f"参考音频缺失：{exc}", exc.kind)
        except GsvServiceDown as exc:
            return done("service_down", f"服务未起：{exc}", exc.kind)
        except GsvError as exc:
            return done("tts_failed", f"合成失败：{exc}", exc.kind)
        if wav[:4] != b"RIFF":
            return done("tts_failed", "合成返回的不是 wav", _snippet(wav))
        return done("ok", f"服务在/权重已载/参考音频正常（{self.endpoint}）")

    # -- 上下文管理 ---------------------------------------------------------
    def close(self) -> None:
        """释放 session（进程退出/自证收尾时用；幂等）。"""
        with self._active_lock:
            if self._active_response is not None:
                try:
                    self._active_response.close()
                except Exception:                        # noqa: BLE001
                    pass
                self._active_response = None
        try:
            self._session.close()
        except Exception:                                # noqa: BLE001
            log.debug("[gsv] session close 失败（忽略）", exc_info=True)

    def __enter__(self) -> "GsvClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _socket_of(resp: requests.Response) -> Any | None:
    """从 ``requests.Response`` 挖到底层 socket。

    打断时只 ``resp.close()`` 在「读线程正阻塞在 socket.recv」的场景会等读超时
    （实测能卡 0.5 s，就是这个坑）；``socket.shutdown + close`` 才能立刻解阻塞。
    """
    try:
        holder = getattr(resp, "raw", None)
        candidates: list[Any] = []
        http_resp = getattr(holder, "_fp", None)                # urllib3 2.x
        if http_resp is not None:
            candidates.append(http_resp.fp if hasattr(http_resp, "fp") else None)
            candidates.append(getattr(http_resp, "_fp", None))
        candidates.append(getattr(holder, "fp", None))
        conn = getattr(holder, "_connection", None)
        candidates.append(getattr(conn, "sock", None))
        for node in candidates:
            for _ in range(3):
                if node is None:
                    break
                if hasattr(node, "shutdown") and hasattr(node, "fileno"):
                    return node
                node = getattr(node, "_sock", None) or getattr(node, "raw", None)
    except Exception:                                        # noqa: BLE001
        return None
    return None


def _snippet(body: bytes | str, limit: int = 200) -> str:
    if isinstance(body, bytes):
        text = body.decode("utf-8", "replace")
    else:
        text = str(body)
    return text.replace("\n", " ")[:limit]


def _iter_safe(iterator):
    try:
        yield from iterator
    except requests.RequestException:
        return


def _classify_http_error(resp: requests.Response, raw: bytes) -> GsvError:
    content_type = str(resp.headers.get("Content-Type") or "").lower()
    error = _classify_body_error(content_type, raw)
    if isinstance(error, GsvError) and error.kind != "tts_failed":
        return error
    return GsvError(f"/tts 返回 HTTP {resp.status_code}：{_snippet(raw)}")


def _classify_body_error(content_type: str, body: bytes) -> GsvError:
    """把服务端返回的错误体分类成「权重未设 / 参考音频缺失 / 合成失败」。"""
    text = body.decode("utf-8", "replace")
    lowered = text.lower()
    message = ""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            message = str(data.get("message") or data.get("msg") or data.get("detail") or "")
            lowered = f"{lowered} {message.lower()}"
    except json.JSONDecodeError:
        pass
    detail = _snippet(text)
    if any(hint in lowered for hint in _WEIGHT_ERROR_HINTS):
        return GsvWeightsNotSet(f"权重未设（服务端报错）：{message or detail}")
    if any(hint in lowered for hint in _REF_ERROR_HINTS):
        return GsvRefAudioMissing(f"参考音频缺失（服务端报错）：{message or detail}")
    return GsvError(
        f"合成失败：返回的不是音频（content-type={content_type or '?'}，{len(body)} 字节）：{detail}"
    )
