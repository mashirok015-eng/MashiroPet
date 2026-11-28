"""OpenAI 兼容客户端（只用标准库 ``urllib``，和参照 bot 一样不引 httpx）。

三种用法
--------
* :meth:`LLMClient.stream` —— SSE 增量。桌面端首字要 < 1.2 s，必须流式。
* :meth:`LLMClient.complete` —— 非流式，给 aux 调用（记忆提炼）用，一次拿全文。
* ``cancel`` —— :class:`threading.Event`，打断时置位后**立刻关响应**（打断 < 300 ms 的关键）。

几条从参照 bot / BandoriPet 抄来的硬经验
----------------------------------------
1. ``max_tokens`` 是「思考 + 回答」的总预算，给小了会直接空回复；
   纯工具型调用（提炼/描述）要显式关思考。
2. DeepSeek 不认 ``enable_thinking`` → 按模型名清洗请求体，别指望服务端无视。
3. 记账要 ``prompt_cache_hit_tokens`` / ``prompt_cache_miss_tokens``，
   缺了就看不出「前缀缓存到底有没有生效」。
4. 思考内容可能在 ``reasoning_content``，也可能被塞在 ``content`` 里的
   ``<think…>`` 标签里 —— 两条都要拆干净，否则思考会当台词念出来。
"""

from __future__ import annotations

import json
import logging
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional

from .types import LLMResult

log = logging.getLogger("brain.llm")

#: 中/日文按 0.62 tok/字、ASCII 0.3（DeepSeek 口径，参照 bot 实测值）
_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")

_USAGE_FIELDS = (
    "prompt_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
    "completion_tokens",
)


def estimate_tokens(text: str) -> int:
    """粗估 token（只用于窗口预算与日志，不用于计费）。"""
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = max(0, len(re.sub(r"\s", "", text)) - cjk)
    return max(1, int(round(cjk * 0.62 + other * 0.3)))


def estimate_messages_tokens(messages: Iterable[Dict[str, Any]]) -> int:
    total = 0
    for item in messages or ():
        content = item.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total += estimate_tokens(part["text"])
        total += 3                                   # 每条消息的固定开销
    return total


# --------------------------------------------------------------------------- #
# 错误
# --------------------------------------------------------------------------- #
class LLMError(RuntimeError):
    """可读的模型错误。``code`` 用来分类，``hint`` 是给用户看的中文建议。"""

    def __init__(self, code: str, message: str, *, status: int = 0) -> None:
        self.code = code
        self.hint = readable_error(message, status)
        self.status = status
        super().__init__("%s: %s\n%s" % (code, message, self.hint))


class LLMCancelled(RuntimeError):
    """被打断（不是故障，不记 error）。"""


_QUOTA_TERMS = (
    "insufficient_quota", "quota", "exceeded your current quota", "billing", "balance",
    "credit", "payment required", "余额", "额度", "欠费", "账单", "用量",
)
_AUTH_TERMS = (
    "api key", "apikey", "authorization", "authentication", "auth", "unauthorized",
    "forbidden", "invalid key", "invalid token", "密钥", "未授权", "鉴权", "认证", "权限",
)
_MODEL_TERMS = (
    "model_not_found", "model not found", "model does not exist", "invalid model",
    "unknown model", "no such model", "模型不存在", "模型不支持", "模型无效",
)
_NETWORK_TERMS = (
    "urlopen error", "timed out", "timeout", "connection refused", "connection reset",
    "connection aborted", "network is unreachable", "name or service not known",
    "getaddrinfo failed", "no route to host", "ssl:", "certificate verify failed",
    "proxy", "连接失败", "连接超时", "网络",
)


def readable_error(message: str, status: int = 0) -> str:
    """把原始报错翻成「该去改哪里」（照 ``dig/app-320/llm_error_hints.py`` 的 5 类）。"""
    text = str(message or "").lower()
    if status == 402 or any(t in text for t in _QUOTA_TERMS):
        return "错误提示（额度不足）：检查余额/额度是否用完，或换一个 key。"
    if status in (401, 403) or any(t in text for t in _AUTH_TERMS):
        return "错误提示（API Key）：key 可能无效或没有权限，检查 brain.api_key。"
    if any(t in text for t in _MODEL_TERMS):
        return "错误提示（模型）：模型 ID 与服务商后台不一致，检查 brain.model。"
    if status in (408, 429, 502, 503, 504) or any(t in text for t in _NETWORK_TERMS):
        return "错误提示（网络/限流）：检查 brain.base_url、网络与代理，或稍后重试。"
    if status == 404:
        return "错误提示（地址）：base_url 不对（应为 .../v1），检查 brain.base_url。"
    return "错误提示：按上面的原始报错检查 key、模型 ID、base_url。"


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    aux_model: str = ""
    api_mode: str = "chat_completions"
    timeout_s: float = 120.0
    thinking: bool = False
    max_tokens: int = 0
    temperature: float = 0.85
    provider: str = ""

    @classmethod
    def from_config(cls, cfg: Any) -> "LLMConfig":
        """从 ``shared.config.ConfigManager`` 读 ``brain.*``；环境变量优先于配置文件。"""
        import os

        def get(key: str, default: Any = "") -> Any:
            return cfg.get("brain." + key, default)

        base_url = os.environ.get("BANDORIPET_LLM_BASE_URL") or str(get("base_url", "") or "")
        api_key = (
            os.environ.get("BANDORIPET_LLM_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY")
            or str(get("api_key", "") or "")
        )
        model = os.environ.get("BANDORIPET_LLM_MODEL") or str(get("model", "") or "")
        return cls(
            base_url=base_url.strip(),
            api_key=api_key.strip(),
            model=model.strip(),
            aux_model=str(get("aux_model", "") or "").strip(),
            api_mode=str(get("api_mode", "chat_completions") or "chat_completions"),
            timeout_s=float(get("timeout_s", 120) or 120),
            thinking=bool(get("thinking", False)),
            max_tokens=int(get("max_tokens", 0) or 0),
            temperature=float(get("temperature", 0.85) or 0.85),
            provider=str(get("provider", "") or ""),
        )

    # -- 派生 ---------------------------------------------------------------
    def aux_model_name(self) -> str:
        return self.aux_model or self.model

    def chat_url(self) -> str:
        return chat_completions_url(self.base_url)

    def ready(self) -> bool:
        return bool(self.base_url and self.model)

    def missing(self) -> str:
        miss = []
        if not self.base_url:
            miss.append("brain.base_url")
        if not self.model:
            miss.append("brain.model")
        if not self.api_key:
            miss.append("brain.api_key")
        return "、".join(miss)


def chat_completions_url(base_url: str) -> str:
    """``.../v1`` → ``.../v1/chat/completions``；已带全路径则原样返回。"""
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        raise LLMError("config", "没有配置 brain.base_url")
    lower = url.lower()
    if lower.endswith("/chat/completions"):
        return url
    if lower.endswith("/v1") or lower.endswith("/api/v1"):
        return url + "/chat/completions"
    if "/v1/" in lower:
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


# --------------------------------------------------------------------------- #
# 流式分片
# --------------------------------------------------------------------------- #
@dataclass
class StreamChunk:
    kind: str                       # delta | reasoning | usage | done
    text: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 思考标签拆分（``<think…>`` 可能是成对的、只开不闭的、只闭不开的）
# --------------------------------------------------------------------------- #
_REASONING_NAME = r"(?:think(?:ing)?|reasoning|analysis)"
_CLOSED_RE = re.compile(r"<\s*%s\b[^>]*>\s*(.*?)\s*<\s*/\s*%s\s*>" % (_REASONING_NAME, _REASONING_NAME),
                       re.IGNORECASE | re.DOTALL)
_OPEN_RE = re.compile(r"<\s*%s\b[^>]*>" % _REASONING_NAME, re.IGNORECASE)
_CLOSE_RE = re.compile(r"<\s*/\s*%s\s*>" % _REASONING_NAME, re.IGNORECASE)
_PARTIAL_TAG_RE = re.compile(r"<\s*/?\s*(?:t(?:h(?:i(?:n(?:k(?:i(?:n(?:g)?)?)?)?)?)?)?|r(?:e(?:a(?:s(?:o(?:n(?:i(?:n(?:g)?)?)?)?)?)?)?)?|a(?:n(?:a(?:l(?:y(?:s(?:i(?:s)?)?)?)?)?)?)?)?$",
                             re.IGNORECASE)


class ThinkingFilter:
    """把 ``content`` 增量拆成 (可见文本, 思考文本)，半截标签先扣住。

    服务端已经分开给 ``reasoning_content`` 时不需要它；两种形态都会出现，所以两条都做。
    """

    def __init__(self) -> None:
        self._pending = ""          # 可能是半截标签的尾巴
        self._in_tag = False

    def feed(self, chunk: str) -> tuple[str, str]:
        source = self._pending + (chunk or "")
        self._pending = ""
        visible: List[str] = []
        reasoning: List[str] = []
        pos = 0
        while pos < len(source):
            if self._in_tag:
                close = _CLOSE_RE.search(source, pos)
                if close is None:
                    reasoning.append(source[pos:])
                    pos = len(source)
                    break
                reasoning.append(source[pos:close.start()])
                pos = close.end()
                self._in_tag = False
                continue
            open_m = _OPEN_RE.search(source, pos)
            if open_m is None:
                visible.append(source[pos:])
                break
            visible.append(source[pos:open_m.start()])
            pos = open_m.end()
            self._in_tag = True

        text = "".join(visible)
        if self._in_tag:
            # 标签内：整段都算思考，不需要再扣半截
            return text, "".join(reasoning)
        # 标签外：若尾部像半个标签，扣住等下一块（否则 "<thi" 会当台词发出去）
        partial = _PARTIAL_TAG_RE.search(text)
        if partial is not None:
            self._pending = text[partial.start():]
            text = text[:partial.start()]
        return text, "".join(reasoning)

    def flush(self) -> tuple[str, str]:
        rest, self._pending = self._pending, ""
        return rest, ""


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #
class LLMClient:
    """一个回合内可复用的客户端；``cancel`` 可按轮次替换。"""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    # -- 公共 ---------------------------------------------------------------
    def stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: str = "",
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        thinking: Optional[bool] = None,
        cancel: Any = None,
    ) -> Iterator[StreamChunk]:
        """SSE 增量。取消时抛 :class:`LLMCancelled`（不记 error）。"""
        self._require_key()
        body = self._body(
            messages,
            model=model or self.config.model,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking=thinking,
            stream=True,
        )
        started = time.time()
        resp = self._open(body, stream=True)
        try:
            yield from self._iter_sse(resp, cancel=cancel)
        finally:
            _close(resp)
        log.debug("stream done in %.0f ms", (time.time() - started) * 1000)

    def complete(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: str = "",
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        thinking: Optional[bool] = None,
        cancel: Any = None,
    ) -> LLMResult:
        """非流式，一次拿全文（aux 调用：记忆提炼等）。"""
        self._require_key()
        body = self._body(
            messages,
            model=model or self.config.aux_model_name(),
            max_tokens=max_tokens,
            temperature=temperature,
            thinking=thinking,
            stream=False,
        )
        started = time.time()
        resp = self._open(body, stream=False)
        try:
            if _is_cancelled(cancel):
                raise LLMCancelled("cancelled before read")
            raw = resp.read().decode("utf-8", "replace")
        finally:
            _close(resp)
        latency = int((time.time() - started) * 1000)
        try:
            parsed = json.loads(raw)
            choice = (parsed.get("choices") or [{}])[0]
            text = _content_text((choice.get("message") or {}).get("content"))
            reasoning = _reasoning_text(choice.get("message") or {})
        except Exception as exc:                     # noqa: BLE001
            raise LLMError("parse", "响应无法解析: %s | %s" % (exc, raw[:200]))
        if not text and reasoning:
            text, reasoning = reasoning, ""
        return LLMResult(
            text=text or "",
            model=str(parsed.get("model") or body.get("model") or ""),
            latency_ms=latency,
            usage=dict(parsed.get("usage") or {}),
            reasoning=reasoning,
        )

    # -- 内部 ---------------------------------------------------------------
    def _require_key(self) -> None:
        if not self.config.ready():
            raise LLMError("config", "模型未配置，缺：%s" % self.config.missing())

    def _body(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: str,
        max_tokens: Optional[int],
        temperature: Optional[float],
        thinking: Optional[bool],
        stream: bool,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else float(temperature),
            "stream": bool(stream),
        }
        limit = self.config.max_tokens if max_tokens is None else int(max_tokens)
        if limit and limit > 0:
            body["max_tokens"] = limit
        want_thinking = self.config.thinking if thinking is None else bool(thinking)
        if want_thinking:
            body["enable_thinking"] = True
            body["thinking"] = {"type": "enabled"}
            body["reasoning_effort"] = "medium"
        _sanitize_body(body)
        return body

    def _open(self, body: Dict[str, Any], *, stream: bool) -> Any:
        url = self.config.chat_url()
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if self.config.api_key:
            headers["Authorization"] = "Bearer %s" % self.config.api_key
        req = urllib.request.Request(url, data=data, method="POST", headers=headers)
        try:
            return urllib.request.urlopen(req, timeout=self.config.timeout_s)  # noqa: S310
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:                        # noqa: BLE001
                pass
            raise LLMError("http", detail or str(exc.reason), status=int(exc.code))
        except socket.timeout:
            raise LLMError("timeout", "请求超时（%.0fs）" % self.config.timeout_s)
        except urllib.error.URLError as exc:
            raise LLMError("network", str(exc.reason))
        except OSError as exc:
            raise LLMError("network", str(exc))

    def _iter_sse(self, resp: Any, *, cancel: Any = None) -> Iterator[StreamChunk]:
        filter_ = ThinkingFilter()
        saw_usage = False
        for raw in resp:
            if _is_cancelled(cancel):
                raise LLMCancelled("cancelled by interrupt")
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            if line.startswith(":"):                 # keep-alive 注释行
                continue
            payload = ""
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
            elif line.startswith("{"):
                payload = line                      # 兼容只吐整段 JSON 的代理
            else:
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            usage = obj.get("usage")
            if isinstance(usage, dict) and usage:
                saw_usage = True
                yield StreamChunk(kind="usage", usage=dict(usage))
            choices = obj.get("choices") or []
            if not choices:
                continue
            choice = choices[0] or {}
            delta = choice.get("delta") or choice.get("message") or {}
            reasoning = _reasoning_text(delta)
            if reasoning:
                yield StreamChunk(kind="reasoning", text=reasoning)
            content = _content_text(delta.get("content"))
            if content:
                visible, inline_thinking = filter_.feed(content)
                if inline_thinking:
                    yield StreamChunk(kind="reasoning", text=inline_thinking)
                if visible:
                    yield StreamChunk(kind="delta", text=visible)
            if choice.get("finish_reason"):
                # finish_reason 之后可能还有 usage 帧，继续读
                continue
        rest, _thinking = filter_.flush()
        if rest:
            yield StreamChunk(kind="delta", text=rest)
        if not saw_usage:
            yield StreamChunk(kind="usage", usage={})
        yield StreamChunk(kind="done")


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _sanitize_body(body: Dict[str, Any]) -> None:
    model = str(body.get("model") or "").lower()
    if "deepseek" in model:
        body.pop("enable_thinking", None)            # DeepSeek 不认这个字段
        body.pop("reasoning_effort", None)
        body["thinking"] = {"type": "enabled" if body.get("thinking", {}).get("type") == "enabled"
                            else "disabled"}
    if "google" in model or "gemini" in model:
        body.pop("enable_thinking", None)
        body.pop("thinking", None)


def _content_text(value: Any) -> str:
    """``content`` 可能是 str，也可能是 [{"type":"text","text":…}] 块。"""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        out = []
        for part in value:
            if isinstance(part, str):
                out.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    out.append(text)
        return "".join(out)
    return ""


def _reasoning_text(payload: Dict[str, Any]) -> str:
    for key in ("reasoning_content", "reasoning", "thinking"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            text = value.get("content") or value.get("text")
            if isinstance(text, str) and text:
                return text
    return ""


def _is_cancelled(cancel: Any) -> bool:
    if cancel is None:
        return False
    is_set = getattr(cancel, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return bool(cancel)


def _close(resp: Any) -> None:
    try:
        resp.close()
    except Exception:                                # noqa: BLE001
        pass
