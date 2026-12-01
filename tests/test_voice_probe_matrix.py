# -*- coding: utf-8 -*-
"""D4 探针矩阵 + 分句边界（不依赖 pytest；也可被 pytest 收集）。

跑法::

    cd app
    .venv\\Scripts\\python.exe -X utf8 tests\\test_voice_probe_matrix.py

覆盖（report P1-6）::

    PROBE_KINDS 五类全覆盖：ok / service_down / weights_unset / ref_audio_missing / tts_failed
    tts_failed：HTTP 200 但 body 不是音频、HTTP 200 空 body、HTTP 200 文本体
    分句边界：4 字（应合成）/ 31 字（切 2 句）/ 120 字（每句 ≤30 且拼接还原）

探针用**注入的假 session**（``GsvClient(session=...)``），不连真实 9880、不开端口。
"""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

import requests

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.voice import gsv as gsv_mod                                    # noqa: E402
from host.voice import splitter                                          # noqa: E402
from host.voice.policy import VoicePolicy                                # noqa: E402

#: 真机 20 参数里非 payload 覆盖项的默认值（探针只要求能组装出 20 字段）。
_PARAMS = {
    "top_k": 5,
    "top_p": 1.0,
    "temperature": 1.0,
    "text_split_method": "cut3",
    "batch_size": 1,
    "batch_threshold": 0.75,
    "split_bucket": True,
    "speed_factor": 1.0,
    "fragment_interval": 0.3,
    "streaming_mode": False,
    "seed": -1,
    "parallel_infer": False,
    "repetition_penalty": 1.35,
    "media_type": "wav",
}


#: 本测试的临时根：仓库内 ``_data/test-tmp``（gitignore；不用系统 %TEMP%，
#: 与 ``tests/pack_fixtures.TempDir`` 同口径，避免 DSH 沙箱下系统临时目录不可写）。
_TEST_ROOT = APP_ROOT / "_data" / "test-tmp"


@contextmanager
def _tempdir(name: str = "probe"):
    path = _TEST_ROOT / f"d4-{name}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=False)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 假 HTTP（注入 requests.Session，不连服务）
# --------------------------------------------------------------------------- #
class FakeResponse:
    """够 ``GsvClient`` 用的最小 ``requests.Response`` 替身。"""

    def __init__(
        self,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
    ) -> None:
        self.status_code = int(status_code)
        self.headers = dict(headers or {})
        self.content = bytes(body)
        self.closed = False

    def iter_content(self, chunk_size: int = 64 * 1024):
        for offset in range(0, len(self.content), max(1, int(chunk_size))):
            yield self.content[offset:offset + int(chunk_size)]

    def close(self) -> None:
        self.closed = True


class FakeSession:
    """按预设返回 GET/POST；``get_response`` 可以是异常实例（模拟连不上）。"""

    def __init__(
        self,
        *,
        get_response: FakeResponse | BaseException | None = None,
        post_response: FakeResponse | BaseException | None = None,
    ) -> None:
        self.get_response = get_response if get_response is not None else FakeResponse(200)
        self.post_response = post_response if post_response is not None else FakeResponse(200)
        self.get_calls: list[str] = []
        self.post_calls: list[dict] = []
        self.closed = False

    def get(self, url: str, **kwargs) -> FakeResponse:
        self.get_calls.append(url)
        if isinstance(self.get_response, BaseException):
            raise self.get_response
        return self.get_response

    def post(self, url: str, **kwargs) -> FakeResponse:
        self.post_calls.append(dict(kwargs.get("json") or {}))
        if isinstance(self.post_response, BaseException):
            raise self.post_response
        return self.post_response

    def close(self) -> None:
        self.closed = True


def _make_profile(tmp: Path, **overrides) -> gsv_mod.VoiceProfile:
    gpt = tmp / "voice.ckpt"
    sovits = tmp / "voice.pth"
    ref = tmp / "ref.mp3"
    gpt.write_bytes(b"ckpt")
    sovits.write_bytes(b"pth")
    ref.write_bytes(b"ID3fake-mp3")
    base = dict(
        voice_id="test",
        label="test",
        character="test",
        api_base="http://127.0.0.1:1",
        timeout_s=2.0,
        gpt_weights=gpt,
        sovits_weights=sovits,
        ref_audio=ref,
        prompt_text="てすとのさんぷるです。",
        prompt_lang="ja",
        text_lang="ja",
        params=dict(_PARAMS),
    )
    base.update(overrides)
    return gsv_mod.VoiceProfile(**base)


def _probe(
    *,
    deep: bool,
    get_response: FakeResponse | BaseException | None = None,
    post_response: FakeResponse | BaseException | None = None,
    **profile_overrides,
) -> gsv_mod.ProbeResult:
    with _tempdir("probe") as raw:
        profile = _make_profile(Path(raw), **profile_overrides)
        session = FakeSession(get_response=get_response, post_response=post_response)
        client = gsv_mod.GsvClient(
            profile=profile, session=session, timeout_s=2.0, probe_cache_s=0.0,
        )
        try:
            return client.probe(deep=deep, force=True)
        finally:
            client.close()


# --------------------------------------------------------------------------- #
# PROBE_KINDS 五类
# --------------------------------------------------------------------------- #
def test_probe_kinds_constant_is_five() -> None:
    assert gsv_mod.PROBE_KINDS == (
        "ok", "service_down", "weights_unset", "ref_audio_missing", "tts_failed",
    )
    assert len(gsv_mod.PROBE_KINDS) == 5
    assert [kind for kind in gsv_mod.PROBE_KINDS
            if gsv_mod.ProbeResult(kind, "").ok] == ["ok"]


def test_probe_matrix_covers_all_five_kinds() -> None:
    wav = b"RIFF" + b"\x00" * 64
    observed = {
        "ok": _probe(
            deep=True,
            post_response=FakeResponse(200, {"Content-Type": "audio/wav"}, wav),
        ).kind,
        "service_down": _probe(
            deep=False, get_response=requests.ConnectionError("fake refused"),
        ).kind,
        "weights_unset": _probe(
            deep=False, gpt_weights=Path("D:/__d4_missing__/voice.ckpt"),
        ).kind,
        "ref_audio_missing": _probe(
            deep=False, ref_audio=Path("D:/__d4_missing__/ref.mp3"),
        ).kind,
        "tts_failed": _probe(
            deep=True,
            post_response=FakeResponse(
                200, {"Content-Type": "application/json"},
                b'{"message":"internal inference error: empty audio"}',
            ),
        ).kind,
    }
    assert observed == {kind: kind for kind in gsv_mod.PROBE_KINDS}, observed
    assert len(observed) == 5


def test_probe_http_200_non_audio_is_tts_failed() -> None:
    """HTTP 200 但 body 是 JSON 错误/空 body —— **不能**算 ok（P1-6 核心）。"""
    cases = {
        "json": FakeResponse(200, {"Content-Type": "application/json"},
                             b'{"message":"internal inference error: empty audio"}'),
        "empty": FakeResponse(200, {"Content-Type": "audio/wav"}, b""),
        "text": FakeResponse(200, {"Content-Type": "text/plain"}, b"not audio at all"),
    }
    for label, response in cases.items():
        result = _probe(deep=True, post_response=response)
        assert result.kind == "tts_failed", f"{label}: {result}"
        assert result.ok is False
        assert "合成失败" in result.message, f"{label}: {result.message}"


def test_probe_tts_connection_error_is_service_down() -> None:
    result = _probe(
        deep=True, post_response=requests.ConnectionError("fake reset during tts"),
    )
    assert result.kind == "service_down", result


# --------------------------------------------------------------------------- #
# 分句边界（4 / 31 / 120）
# --------------------------------------------------------------------------- #
def test_splitter_four_chars_should_be_synthesized() -> None:
    """4 字 = 政策下限：分句原样保留，且 policy 三道全过（应合成）。"""
    text = "今天真好"
    assert len(text) == 4
    assert splitter.split_sentences(text) == [text]
    decision = VoicePolicy().evaluate(text, probe=lambda: True)
    assert decision.should_speak is True, decision
    assert decision.stage == "ok"
    assert decision.speakable_chars == 4


def test_splitter_31_chars_splits_into_two() -> None:
    """31 个汉字 → 中文上限 30，必须切 2 句且拼接还原。"""
    text = "今天" * 15 + "好"
    assert len(text) == 31
    parts = splitter.split_sentences(text)
    assert len(parts) == 2, parts
    assert all(len(part) <= splitter.MAX_SENTENCE_CHARS for part in parts), parts
    assert "".join(parts) == text

    # 31 个假名 → 日语上限 25，同样 2 句（日/中上限不同的边界都锁住）
    ja = "あ" * 31
    ja_parts = splitter.split_sentences(ja)
    assert len(ja_parts) == 2, ja_parts
    assert all(len(part) <= splitter.MAX_SENTENCE_CHARS_JA for part in ja_parts), ja_parts
    assert "".join(ja_parts) == ja


def test_splitter_120_chars_each_at_most_30_and_roundtrips() -> None:
    """120 个汉字 → 4 句，每句 ≤30，按序拼接必须还原原文（不吞字/不重复）。"""
    text = "今天" * 60
    assert len(text) == 120
    parts = splitter.split_sentences(text)
    assert len(parts) == 4, parts
    assert all(1 <= len(part) <= splitter.MAX_SENTENCE_CHARS for part in parts), parts
    assert "".join(parts) == text


# --------------------------------------------------------------------------- #
# 运行器（与本目录其它测试同款，不依赖 pytest）
# --------------------------------------------------------------------------- #
def main() -> int:
    failed = 0
    total = 0
    for name, func in sorted(globals().items()):
        if not (name.startswith("test_") and callable(func)):
            continue
        total += 1
        try:
            func()
            print(f"  PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL  {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\ntest_voice_probe_matrix: {total - failed}/{total} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
