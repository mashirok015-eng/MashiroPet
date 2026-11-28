# -*- coding: utf-8 -*-
"""中文 → 日语翻译（aux 模型，一次一条，只输出译文）。

为什么必须翻译
--------------
音色是日语训练的（`resources/tts/README.md` §6）：**中文直接喂 GSV 会串味**。
翻译只用于喂 TTS，所以三道检查必须在此之前把「不该出声」的句子拦掉（最省钱，见 policy.py）。

提示词来源（**2026-11-17 19:36 用户真机反馈后获批修改**，D-006g）
--------------------------------------------------------------
原提示词照抄 ``resources/tts/spec/voice-flow.md`` §①，但第 3 条**主动要求**翻译模型
加结巴「あ、あの…」/ 惊呼「えっ…！？」/ 省略号 / 句尾「…かも」，于是中文原文明明
没有停顿迟疑也会被翻成「あ、あの…用户さん、こんばんは…」（真机日志
``logs/run-20261117-193239.log`` @19:33 铁证）。用户 19:36 反馈「语音结巴和かも口癖
还是经常出现」，首脑批准把提示词改成**忠实翻译**导向（spec 文档由首脑同步，见 D-006g）；
朗读轨另有确定性归一化兜底（``tts_text.py``）。
翻译失败一律降级成「只发文字」：静默跳过语音，不重试（VOICE-POLICY §4）。

边界
----
* 本模块**不依赖** ``host/brain/**``（避免 voice → brain 的反向依赖）；
  配置只读 ``shared/config.py``：
  ``brain.base_url`` / ``brain.api_key`` / ``brain.aux_model|model`` / ``voice.translate_max_tokens``，
  环境变量优先级与 S4 的 ``llm_client`` 保持一致
  （``BANDORIPET_LLM_BASE_URL`` / ``BANDORIPET_LLM_API_KEY`` / ``BANDORIPET_LLM_MODEL`` / ``DEEPSEEK_API_KEY``）。
* 同步阻塞：调用方用 ``asyncio.to_thread``。

实测缺陷修复（2026-11 · deepseek-flash 下四组对照）
----------------------------------------------------
``max_tokens=400`` 会被 reasoning 内容吃光 → ``content=''`` → 整句「翻译返回空内容」静音。
现在的策略：**默认关思考**（``thinking={"type":"disabled"}``，网关不认该字段 400 时自动去掉重试）、
``max_tokens`` 从 ``voice.translate_max_tokens`` 读（缺省 800）、空译文记 WARNING 并自动重试一次
（关思考 + 2000 tokens），仍空才抛带 ``finish_reason/completion_tokens/reasoning`` 的 :class:`TranslateError`。
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Mapping, Protocol, runtime_checkable

import requests

from host.voice.splitter import has_kana

__all__ = [
    "CJK_RE",
    "DEFAULT_MAX_TOKENS",
    "RETRY_MAX_TOKENS",
    "THINKING_DISABLED",
    "TRANSLATE_PROMPT",
    "AuxLlmTranslator",
    "TranslateError",
    "Translator",
    "clean_translation",
    "needs_translation",
    "translate_text",
]

log = logging.getLogger("voice.translate")

#: 提示词。**已获首脑批准修改**（D-006g / 用户 2026-11-17 19:36 真机反馈）：
#: 原 §① 第 3 条"用真白的口吻：结巴「あ、あの…」…句尾「…かも」"是**主动加口癖**的指令，
#: 真机日志证明它让每句日语都被翻译层人为加上结巴/省略号/かも（误伤点：原文没有也加）。
#: 现改为**忠实翻译**：只翻原文有的东西；口癖是内容/人设层的事，不在翻译层制造。
TRANSLATE_PROMPT = """把下面这句仓田真白的中文台词完整翻译成日语。

要求：
1. 完整翻译，一句都不许漏、不许概括。
2. 只输出日语，不加解释、不加引号、不加括号、不许出现中文。
3. **忠实翻译**：不得自行添加原文没有的内容 ——
   * 不得添加结巴、重复音节，也不得添加「あ、あの…」「えっと」「えーと」「その…」这类填充词；
   * 不得添加多余的「……」；只有中文原文本身有停顿、迟疑或省略号时才用「……」；
   * 不得添加句尾「…かも」或「…かも？」；只有原文有「吧 / 可能 / 也许 / 说不定」这类
     不确定语气时，才可以译出对应的不确定表达；
   * 不得凭空添加「えっ…！？」这类惊呼；原文有感叹、惊讶才用感叹号。
4. 保持真白的自然口语感：用轻松的常体口语，不要用完整的「です・ます」敬语腔；
   原句的礼貌程度照译（对同学 / 前辈该有的称呼保留）。
5. 专有名词用日语读法：同学→さん、前辈→先輩、
   筑紫→つくし、透子→とうこ、七深→ななみ、瑠唯→るい、香澄→かすみ、月→つき。"""

#: 汉字（判断「这段是不是中文待翻译」用；假名单独判断）。
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

_PREFIX_RE = re.compile(
    r"^\s*(?:翻译|译文|日文|日语|日本語|Japanese|Japanese translation|JA|JP)\s*[:：]\s*",
    re.IGNORECASE,
)
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*$|^```\s*$")
_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ("「", "」"),
    ("『", "』"),
    ("“", "”"),
    ('"', '"'),
    ("'", "'"),
    ("（", "）"),
    ("(", ")"),
)

DEFAULT_TRANSLATE_TIMEOUT_S = 30.0
#: 翻译输出上限（**从配置 ``voice.translate_max_tokens`` 读，缺省 800**）。
#: 曾经的 400 会被 deepseek-flash 的 reasoning_content 吃光 → content='' → 整句静音（实测缺陷）。
DEFAULT_MAX_TOKENS = 800
#: 空译文重试时提到的上限（关思考 + 给足输出预算）。
RETRY_MAX_TOKENS = 2000
#: 关思考的请求体字段（DeepSeek 等网关支持；不支持的网关会 400，必须能降级）。
THINKING_DISABLED = {"type": "disabled"}
DEFAULT_TEMPERATURE = 0.3


class TranslateError(RuntimeError):
    """翻译失败（调用方据此降级成「只发文字」）。

    消息里要带**可读原因**（finish_reason / completion_tokens / 是否只有 reasoning），
    让上层的 skip 日志能区分「翻译失败」和「不需要翻译」。
    """


@runtime_checkable
class Translator(Protocol):
    """翻译器接口（自证脚本用假实现；真实现见 :class:`AuxLlmTranslator`）。"""

    @property
    def name(self) -> str:
        ...

    @property
    def available(self) -> bool:
        ...

    def translate(self, text: str, *, timeout_s: float | None = None) -> str:
        ...


# --------------------------------------------------------------------------- #
# 纯函数
# --------------------------------------------------------------------------- #
def needs_translation(text: str) -> bool:
    """要不要翻译：**含假名 = 已是日语，不翻**；有汉字无假名 = 中文，要翻。

    这样 S4 直接把日语台词丢进来时不会白跑一次翻译（也方便离线自证）。
    """
    body = str(text or "")
    if not body.strip():
        return False
    if has_kana(body):
        return False
    return bool(CJK_RE.search(body))


def clean_translation(raw: str) -> str:
    """清洗译文：去代码围栏/「翻译：」前缀/包裹引号/换行，返回可朗读文本。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    # 1) 代码围栏
    lines = [line for line in text.splitlines() if not _FENCE_RE.match(line.strip())]
    text = "\n".join(lines).strip()
    # 2) 前缀（可能叠了两层，最多剥 3 次）
    for _ in range(3):
        stripped = _PREFIX_RE.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    # 3) 包裹引号/括号（成对才剥）
    changed = True
    while changed and len(text) >= 2:
        changed = False
        for opener, closer in _QUOTE_PAIRS:
            if text.startswith(opener) and text.endswith(closer):
                text = text[len(opener):len(text) - len(closer)].strip()
                changed = True
                break
    # 4) 多行合并成一句（TTS 不需要排版换行）
    rows = [row.strip() for row in text.splitlines() if row.strip()]
    text = "".join(rows) if len(rows) > 1 else (rows[0] if rows else "")
    # 5) 全角空格/连续空白压成一个
    text = re.sub(r"[ \t\u3000]+", " ", text).strip()
    return text


def translate_text(translator: Translator, text: str, *, timeout_s: float | None = None) -> str:
    """``translator.translate`` 的薄封装：空译文当失败（不要拿空串去合成）。"""
    body = str(text or "").strip()
    if not body:
        raise TranslateError("空文本不翻译")
    out = clean_translation(translator.translate(body, timeout_s=timeout_s))
    if not out:
        raise TranslateError("翻译返回空译文")
    return out


# --------------------------------------------------------------------------- #
# 真实实现：OpenAI 兼容 chat/completions
# --------------------------------------------------------------------------- #
def _chat_completions_url(base_url: str) -> str:
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        raise TranslateError("翻译不可用：没有配置 brain.base_url")
    lowered = url.lower()
    if lowered.endswith("/chat/completions"):
        return url
    if lowered.endswith("/v1") or lowered.endswith("/api/v1"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


class AuxLlmTranslator:
    """用 aux 模型做中→日翻译（OpenAI 兼容接口，非流式，一次一句）。

    配置优先级：构造参数 > 环境变量 > ``shared/config.py``。
    读的键：``brain.base_url`` / ``brain.api_key`` / ``brain.aux_model|model`` /
    ``voice.translate_max_tokens``（缺省 :data:`DEFAULT_MAX_TOKENS`=800）。
    **没有 base_url / model 时 ``available=False``**（不会偷偷发请求）。

    空译文防护（实测缺陷修复）
    -------------------------
    reasoning 模型可能把 ``max_tokens`` 全花在 ``reasoning_content`` 上、``content=''``：
    此时**不许静默 SKIP**——记 WARNING（finish_reason / completion_tokens / 是否只有 reasoning），
    自动「关思考 + 提到 2000 tokens」重试一次；仍空才抛带原因的 :class:`TranslateError`。
    ``thinking`` 字段不被网关认（HTTP 400）时，自动去掉该字段重试一次（不因此整句失败）。
    """

    name = "aux-llm-zh-ja"

    def __init__(
        self,
        cfg: Any = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout_s: float = DEFAULT_TRANSLATE_TIMEOUT_S,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int | None = None,
        disable_thinking: bool = True,
        session: requests.Session | None = None,
    ) -> None:
        environ = env if env is not None else os.environ
        cfg_values = self._read_cfg(cfg)
        self.base_url = str(
            base_url
            if base_url is not None
            else (environ.get("BANDORIPET_LLM_BASE_URL") or cfg_values.get("base_url", ""))
        ).strip().rstrip("/")
        self.api_key = str(
            api_key
            if api_key is not None
            else (
                environ.get("BANDORIPET_LLM_API_KEY")
                or environ.get("DEEPSEEK_API_KEY")
                or cfg_values.get("api_key", "")
            )
        ).strip()
        self.model = str(
            model
            if model is not None
            else (
                environ.get("BANDORIPET_LLM_MODEL")
                or cfg_values.get("aux_model", "")
                or cfg_values.get("model", "")
            )
        ).strip()
        self.timeout_s = float(timeout_s)
        self.temperature = float(temperature)
        self.max_tokens = int(
            max_tokens if max_tokens is not None else cfg_values.get("translate_max_tokens", DEFAULT_MAX_TOKENS)
        )
        if self.max_tokens <= 0:
            self.max_tokens = DEFAULT_MAX_TOKENS
        self.disable_thinking = bool(disable_thinking)
        self._session = session or requests.Session()
        #: 最近一次翻译的调试信息（自证/日志用；协议外只读属性）。
        self.last_debug: dict[str, Any] = {}

    @staticmethod
    def _read_cfg(cfg: Any) -> dict[str, Any]:
        """读 ``shared/config.py`` 的 ``brain.*`` / ``voice.translate_max_tokens``（只读）。"""
        if cfg is None:
            try:
                from shared.config import ConfigManager
                cfg = ConfigManager()
            except Exception:                            # noqa: BLE001 —— 配置坏了也不该让导入炸
                return {}
        try:
            raw_max = cfg.get("voice.translate_max_tokens", DEFAULT_MAX_TOKENS)
            try:
                max_tokens = int(raw_max)
            except (TypeError, ValueError):
                max_tokens = DEFAULT_MAX_TOKENS
            return {
                "base_url": str(cfg.get("brain.base_url", "") or ""),
                "api_key": str(cfg.get("brain.api_key", "") or ""),
                "model": str(cfg.get("brain.model", "") or ""),
                "aux_model": str(cfg.get("brain.aux_model", "") or ""),
                "translate_max_tokens": max_tokens,
            }
        except Exception:                                # noqa: BLE001
            return {}

    # -- 状态 ---------------------------------------------------------------
    @property
    def available(self) -> bool:
        return bool(self.base_url and self.model)

    def status_text(self) -> str:
        if self.available:
            return f"翻译可用：{self.model} @ {self.base_url}"
        missing = [
            name
            for name, value in (
                ("brain.base_url（或 BANDORIPET_LLM_BASE_URL）", self.base_url),
                ("brain.model/aux_model（或 BANDORIPET_LLM_MODEL）", self.model),
            )
            if not value
        ]
        return "翻译不可用：未配置 " + "、".join(missing) + "（中文台词只会出文字）"

    # -- 调用 ---------------------------------------------------------------
    def translate(self, text: str, *, timeout_s: float | None = None) -> str:
        """中文 → 日语。空译文会**自动重试一次**（关思考 + 提 max_tokens），仍空才抛错。"""
        body = str(text or "").strip()
        if not body:
            raise TranslateError("空文本不翻译")
        if not self.available:
            raise TranslateError(self.status_text())
        url = _chat_completions_url(self.base_url)
        timeout = float(timeout_s if timeout_s is not None else self.timeout_s)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        # 第一次按配置（默认关思考、max_tokens 从配置读）；
        # 第二次（只有空译文才走）：关思考 + 给足输出预算。
        attempts: list[dict[str, Any]] = [
            {"label": "首次", "max_tokens": self.max_tokens, "thinking": self.disable_thinking},
            {"label": "空译重试", "max_tokens": max(self.max_tokens, RETRY_MAX_TOKENS),
             "thinking": True},
        ]
        thinking_supported = True                    # 网关 400 拒绝 thinking → 后续不再带
        last: dict[str, Any] = {}
        for index, attempt in enumerate(attempts, start=1):
            thinking = bool(attempt["thinking"]) and thinking_supported
            payload = self._build_payload(
                body, max_tokens=int(attempt["max_tokens"]), thinking=thinking,
            )
            data, thinking_rejected = self._post_chat(url, headers, payload, timeout)
            if thinking_rejected:
                thinking_supported = False
            content = clean_translation(_extract_content(data))
            debug = {
                "attempt": index,
                "max_tokens": int(payload["max_tokens"]),
                "thinking": thinking,
                "thinking_rejected": thinking_rejected,
                "finish_reason": _extract_finish_reason(data),
                "completion_tokens": _extract_completion_tokens(data),
                "reasoning_only": bool(_extract_reasoning(data).strip()),
            }
            self.last_debug = debug
            if content:
                log.info(
                    "[translate] zh=%r → ja=%r（第 %d 次：max_tokens=%s thinking=%s）",
                    body, content, index, payload["max_tokens"], thinking,
                )
                return content

            # 空内容 = 实测缺陷（reasoning 把预算吃光）→ 绝不许静默 SKIP
            last = debug
            if index < len(attempts):
                log.warning(
                    "[translate] 空译文（第 %d 次，max_tokens=%s，thinking=%s）："
                    "finish_reason=%r completion_tokens=%r 只有 reasoning=%s"
                    " → 自动重试（关思考 + max_tokens 提到 %d）",
                    index, debug["max_tokens"], thinking, debug["finish_reason"],
                    debug["completion_tokens"], debug["reasoning_only"],
                    attempts[1]["max_tokens"],
                )
            else:
                log.warning(
                    "[translate] 重试后仍空译文：finish_reason=%r completion_tokens=%r "
                    "只有 reasoning=%s max_tokens=%s → 放弃（上层降级成只出文字）",
                    debug["finish_reason"], debug["completion_tokens"],
                    debug["reasoning_only"], debug["max_tokens"],
                )

        raise TranslateError(
            "翻译返回空内容"
            f"（finish_reason={last.get('finish_reason')!r}, "
            f"completion_tokens={last.get('completion_tokens')!r}, "
            f"只有 reasoning={last.get('reasoning_only')}, "
            f"重试 max_tokens={last.get('max_tokens')}；已关思考重试一次仍空）"
        )

    def _build_payload(self, body: str, *, max_tokens: int, thinking: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": TRANSLATE_PROMPT},
                {"role": "user", "content": body},
            ],
            "temperature": self.temperature,
            "max_tokens": int(max_tokens),
            "stream": False,
        }
        if thinking:
            payload["thinking"] = dict(THINKING_DISABLED)
        return payload

    def _post_chat(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> tuple[Any, bool]:
        """POST 一次。``thinking`` 字段被网关 400 拒绝 → **去掉该字段重试一次**。

        返回 ``(响应 JSON, 是否因为 thinking 字段被拒而重试过)``。
        """
        resp = self._post(url, headers, payload, timeout)
        if resp.status_code == 400 and "thinking" in payload:
            snippet = resp.text.replace("\n", " ")[:160]
            log.warning(
                "[translate] 网关不认 thinking 字段（HTTP 400：%s）→ 去掉该字段重试一次",
                snippet,
            )
            retry_payload = {key: value for key, value in payload.items() if key != "thinking"}
            resp = self._post(url, headers, retry_payload, timeout)
            return self._parse_response(resp), True
        return self._parse_response(resp), False

    def _post(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> Any:
        try:
            return self._session.post(url, json=payload, headers=headers, timeout=(5.0, timeout))
        except requests.RequestException as exc:
            raise TranslateError(f"翻译请求失败（{url}）：{exc}") from exc

    @staticmethod
    def _parse_response(resp: Any) -> Any:
        if resp.status_code != 200:
            snippet = str(resp.text or "").replace("\n", " ")[:200]
            raise TranslateError(f"翻译返回 HTTP {resp.status_code}：{snippet}")
        try:
            return resp.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise TranslateError(f"翻译响应不是 JSON：{exc}") from exc

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:                                # noqa: BLE001
            pass

    def __enter__(self) -> "AuxLlmTranslator":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _extract_content(data: Any) -> str:
    """从 chat/completions 响应里取 ``choices[0].message.content``（兼容常见变体）。"""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):                    # 少数网关给分段内容
            parts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            ]
            return "".join(parts)
    if isinstance(first.get("text"), str):
        return str(first["text"])
    return ""


def _extract_reasoning(data: Any) -> str:
    """从响应里取思考内容（``reasoning_content`` / ``reasoning``），诊断空译文用。"""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    first = choices[0]
    message = first.get("message")
    if isinstance(message, dict):
        for key in ("reasoning_content", "reasoning"):
            value = message.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _extract_finish_reason(data: Any) -> str:
    """``choices[0].finish_reason``（``length`` 表示被 max_tokens 截断）。"""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    value = choices[0].get("finish_reason")
    return str(value) if value is not None else ""


def _extract_completion_tokens(data: Any) -> int | None:
    """``usage.completion_tokens``（判断是不是把预算全花在 reasoning 上）。"""
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None
    value = usage.get("completion_tokens")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

