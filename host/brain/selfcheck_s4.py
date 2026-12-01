"""S4 自证脚本：**不联网、不需要 API key**，跑卡里那几条验收。

::

    cd app
    .venv\\Scripts\\python.exe -m host.brain.selfcheck_s4 --report   # 全跑（默认）
    ... --list / --only persona,postprocess / --keep

里面自带一个**假 OpenAI 兼容服务**（本地 ``127.0.0.1``），按脚本吐 SSE，
所以「首字延迟 / 半截标签 / 打断 300 ms」这些都可以在离线环境里量出来。
真实模型只需把 ``brain.base_url`` / ``brain.api_key`` / ``brain.model`` 填上，
不用改一行代码。

首脑 D-003：**必须用 venv 的 Python 3.12**，所以本文件第一件事就是校验解释器。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: venv 根目录（D-003）。设 ``BANDORIPET_VENV`` 可覆盖，便于换机器。
_VENV_ROOT = Path(os.environ.get("MASHIRO_VENV", str(Path(sys.executable).resolve().parent.parent)))
if not Path(sys.executable).resolve().is_relative_to(_VENV_ROOT.resolve()):
    raise SystemExit(
        "S4 自证必须用 venv 的 Python（D-003）。\n"
        "  当前解释器：%s\n"
        "  期望在：    %s\\Scripts\\python.exe\n"
        "  正确跑法：  & \"%s\\Scripts\\python.exe\" -m host.brain.selfcheck_s4 --report"
        % (sys.executable, _VENV_ROOT, _VENV_ROOT)
    )

import argparse
import asyncio
import json
import logging
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                                  # noqa: E402
from shared.config import ConfigManager                       # noqa: E402

from host.brain import context_blocks, emotion as emotion_mod, postprocess, prompt as prompt_mod  # noqa: E402
from host.brain.actions import (                               # noqa: E402
    ActionVocabulary,
    TagStreamFilter,
    build_vocabulary,
    consume_stream_action_tags,
    load_glossary,
    parse_action_tags,
    strip_action_tags,
)
from host.brain.facade import Brain                            # noqa: E402
from host.brain.llm_client import LLMClient, LLMConfig         # noqa: E402
from host.brain.persona import PersonaLoader                   # noqa: E402
from host.brain.ports import NullTts, SpeakEnd, SpeakRequest, split_sentences, speak_text  # noqa: E402
from host.brain.types import Segment, UserTurn                # noqa: E402
from host.brain.user_identity import UserIdentity              # noqa: E402
from host.memory import relationship                           # noqa: E402
from host.memory.db import MemoryDB                            # noqa: E402
from host.memory.extractor import MemoryExtractor, parse_response   # noqa: E402

log = logging.getLogger("selfcheck")

#: 一份真实的 pet.ready 形状（真白 casual-2023 的 37 个动作组）
READY_PAYLOAD = {
    "character": "mashiro",
    "model_path": "resources/models/mashiro/casual-2023/model.json",
    "model_format": "moc",
    "motion_names": [
        "angry01", "bye01", "cry01", "idle01", "kandou01", "kime01",
        "nf01", "nf02", "nf03", "nf_left01", "nnf01", "nnf02", "sad01", "sad02",
        "serious01", "serious02", "smile01", "smile02", "smile03", "surprised01",
        "thinking01", "uziuzi01", "uziuzi02",
    ],
    "expression_names": ["angry01", "cry01", "default", "smile01"],
    "hit_areas": ["head", "body"],
}

ALT_READY_PAYLOAD = {
    "character": "mashiro",
    "model_format": "moc3",
    "motion_names": ["mtn_nod01_C", "mtn_sing01_C", "mtn_idle01_C"],
    "expression_names": ["default"],
    "hit_areas": ["head"],
}


# --------------------------------------------------------------------------- #
# 假 LLM 服务
# --------------------------------------------------------------------------- #
class _QuietServer(ThreadingHTTPServer):
    """打断测试里客户端会主动断连，服务端不该因此打印一堆 traceback。"""

    daemon_threads = True

    def handle_error(self, request, client_address):     # noqa: D102
        return


class FakeLLM:
    """本地假 OpenAI 兼容服务。

    ``script`` 的元素：
      * ``str``                     → 正文增量
      * ``("reasoning", text)``     → 思考增量（``reasoning_content``）
      * ``("sleep", seconds)``      → 停一下（测打断/首字）
      * ``("usage", dict)``         → usage 帧
      * ``("status", code, text)``  → 直接返回一个 HTTP 错误
    """

    def __init__(
        self,
        script: Optional[Sequence[Any]] = None,
        *,
        non_stream: str = "",
        chunk_delay: float = 0.0,
    ) -> None:
        self.script: List[Any] = list(script or [])
        self.non_stream = non_stream
        self.chunk_delay = float(chunk_delay)
        self.requests: List[Dict[str, Any]] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:      # noqa: A003
                pass

            def do_POST(self) -> None:                      # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8", "replace") or "{}")
                except json.JSONDecodeError:
                    body = {}
                owner.requests.append({"path": self.path, "body": body,
                                       "auth": self.headers.get("Authorization") or ""})
                if body.get("stream"):
                    owner._send_stream(self, body)
                else:
                    owner._send_json(self, body)

        self._server = _QuietServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    # -- 生命周期 -----------------------------------------------------------
    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return "http://%s:%d/v1" % (host, port)

    def shutdown(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:                                # noqa: BLE001
            pass

    def __enter__(self) -> "FakeLLM":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.shutdown()

    # -- 发送 ---------------------------------------------------------------
    def _usage(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": 1280,
            "prompt_cache_hit_tokens": 960,
            "prompt_cache_miss_tokens": 320,
            "completion_tokens": 42,
        }

    def _send_json(self, handler: BaseHTTPRequestHandler, body: Dict[str, Any]) -> None:
        payload = json.dumps({
            "model": body.get("model") or "fake",
            "choices": [{"message": {"content": self.non_stream or "嗯。"}, "finish_reason": "stop"}],
            "usage": self._usage(),
        }, ensure_ascii=False).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def _send_stream(self, handler: BaseHTTPRequestHandler, body: Dict[str, Any]) -> None:
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "no-cache")
            handler.send_header("Connection", "close")
            handler.end_headers()
        except (ConnectionError, OSError):
            return                                  # 客户端已经打断，正常情况

        def write(payload: Dict[str, Any]) -> None:
            line = ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")
            handler.wfile.write(line)
            handler.wfile.flush()

        try:
            for item in self.script:
                if isinstance(item, tuple) and item:
                    kind = item[0]
                    if kind == "sleep":
                        time.sleep(float(item[1]))
                        continue
                    if kind == "status":
                        break
                    if kind == "usage":
                        write({"choices": [], "usage": dict(item[1])})
                        continue
                    if kind == "reasoning":
                        write({"choices": [{"delta": {"reasoning_content": item[1]}}]})
                        continue
                write({"choices": [{"delta": {"content": str(item)}}]})
                if self.chunk_delay:
                    time.sleep(self.chunk_delay)
            write({"choices": [], "usage": self._usage()})
            handler.wfile.write(b"data: [DONE]\n\n")
            handler.wfile.flush()
        except (ConnectionError, OSError):
            # 客户端打断（S4 的 interrupt 就是这么工作的），不是测试失败
            pass
        finally:
            handler.close_connection = True


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def make_cfg(tmp: Path, fake: Optional[FakeLLM] = None, **overrides: Any) -> ConfigManager:
    cfg = ConfigManager(tmp / "config.json")
    cfg.autosave = False
    if fake is not None:
        cfg.set("brain.base_url", fake.url, save=False)
        cfg.set("brain.api_key", "sk-fake", save=False)
        cfg.set("brain.model", "deepseek-flash", save=False)
    for key, value in overrides.items():
        cfg.set(key, value, save=False)
    return cfg


def make_brain(tmp: Path, fake: FakeLLM, cfg: Optional[ConfigManager] = None, **kwargs: Any) -> Brain:
    cfg = cfg or make_cfg(tmp, fake)
    db = MemoryDB(tmp / ("brain-%d.db" % int(time.time() * 1000)))
    brain = Brain(cfg, db=db, llm=LLMClient(LLMConfig.from_config(cfg)), **kwargs)
    brain.set_pet_ready(READY_PAYLOAD)
    return brain


async def collect(brain: Brain, text: str, *, source: str = "text") -> Tuple[List[Any], Optional[Dict[str, Any]]]:
    deltas = []
    done: Optional[Dict[str, Any]] = None
    async for delta in brain.handle_turn(UserTurn(text=text, source=source)):
        deltas.append(delta)
        if delta.kind == "done":
            done = delta.data
    return deltas, done


def joined(deltas: Sequence[Any]) -> str:
    return "".join(d.text for d in deltas if d.kind == "text")


# --------------------------------------------------------------------------- #
# 检查项（每条对应任务卡上的验收）
# --------------------------------------------------------------------------- #
def check_stream_and_half_tag(tmp: Path) -> Tuple[bool, str]:
    """验收 1 + 6：流式首字、半截标签不进台词、收尾文本干净。"""
    with FakeLLM(["嗯……", "（小声）", "[sm", "ile]", "今天也", "辛苦了。"], chunk_delay=0.004) as fake:
        brain = make_brain(tmp, fake)
        deltas, done = asyncio.run(collect(brain, "今天好累"))
        streamed = joined(deltas)
        text = (done or {}).get("text", "")
        problems = []
        if "[sm" in streamed or "[smile]" in streamed:
            problems.append("半截/完整标签进了台词: %r" % streamed)
        if "（" in streamed or "）" in streamed or "小声" in streamed:
            problems.append("括号描写在流式阶段被发出去了: %r" % streamed)
        if text != "嗯……今天也辛苦了。":
            problems.append("收尾文本不对: %r" % text)
        if (done or {}).get("actions") != ["smile"]:
            problems.append("动作不对: %r" % (done or {}).get("actions"))
        first = int((done or {}).get("first_text_ms") or 0)
        if first <= 0 or first > 1200:
            problems.append("首字延迟不合格: %d ms" % first)
        usage = (done or {}).get("usage") or {}
        if not usage.get("prompt_tokens"):
            problems.append("没记到 usage（记账断了）")
        _close_brain(brain)
        detail = "首字 %d ms / 收尾 %r / actions=%s / in=%s hit=%s" % (
            first, text, (done or {}).get("actions"),
            usage.get("prompt_tokens"), usage.get("prompt_cache_hit_tokens"))
        return (not problems), "; ".join(problems) or detail


def check_action_policy(tmp: Path) -> Tuple[bool, str]:
    """验收 2：一轮 ≤1 个动作；中文标签/多个标签被清理并降级。"""
    problems: List[str] = []
    details: List[str] = []

    with FakeLLM(["[smile][angry]好的，我知道了。", ]) as fake:
        brain = make_brain(tmp, fake)
        _deltas, done = asyncio.run(collect(brain, "我今天很累"))
        actions = (done or {}).get("actions") or []
        if len(actions) != 1:
            problems.append("多标签没收敛到 1 个: %r" % actions)
        details.append("多标签→%s" % actions)
        _close_brain(brain)

    with FakeLLM(["（拍了拍你）[微笑]我在的。", ]) as fake:
        brain = make_brain(tmp, fake)
        deltas, done = asyncio.run(collect(brain, "在吗"))
        text = (done or {}).get("text") or ""
        actions = (done or {}).get("actions") or []
        if "（" in text or "[" in text:
            problems.append("括号/中文标签没清掉: %r" % text)
        if len(actions) != 1:
            problems.append("中文标签没降级为动作: %r" % actions)
        if actions and actions[0] not in brain.vocabulary().tags:
            problems.append("降级动作不在词表里: %r" % actions)
        details.append("中文标签→%s / 台词 %r" % (actions, text))
        _close_brain(brain)

    # 2026-11-20 20:38 用户拍板 B「无信号不硬塞」（默认）：模型没给标签 → 不动作；
    # 显式打开 brain.action_fallback 且台词有情绪信号时，才按旧首脑总表轮换补动作。
    with FakeLLM(["嗯，我在。"]) as fake:
        brain = make_brain(tmp, fake)
        _deltas, done = asyncio.run(collect(brain, "你好"))
        fallback_actions = list((done or {}).get("actions") or [])
        if fallback_actions:
            problems.append("默认（兜底关）却硬塞了动作: %r" % fallback_actions)
        details.append("无标签→[]（默认不硬塞）")
        _close_brain(brain)

    with FakeLLM(["嗯，我好开心呀。"]) as fake:
        brain = make_brain(tmp, fake)
        brain.cfg.set("brain.action_fallback", True, save=False)
        _d2, done2 = asyncio.run(collect(brain, "你好"))
        opt_in = list((done2 or {}).get("actions") or [])
        if len(opt_in) != 1:
            problems.append("可选兜底开启后动作不合格: %r" % opt_in)
        details.append("可选兜底开启→%s" % opt_in)
        _close_brain(brain)

    return (not problems), "; ".join(problems) if problems else " | ".join(details)


def check_persona_first_segment(tmp: Path) -> Tuple[bool, str]:
    """验收 3（a）：system 第一段**逐字**等于 characters/<display>/*.md 拼接（不 strip）。"""
    with FakeLLM(["嗯。"]) as fake:
        brain = make_brain(tmp, fake)
        persona = brain.runner.persona()
        system = brain.system_prompt()
        problems = []
        # P0-7：不许 strip。真白人设末尾本来就有换行，strip 会让 9053 字变 9052 字。
        if not system.startswith(persona.text):
            head = system[:60].replace("\n", " ")
            problems.append("第一段与人设不一致（system 开头 %r）" % head)
        if "运行时槽位" in system or "S0 输出铁律" in system:
            problems.append("疑似把 compiled.md 塞进了 system")
        # P1-3：契约 = A_*.md + soul.md + 可选 用户信息.md（排序末尾）。
        # 旧版要求「恰好双文件」，一放用户信息.md 就误报。
        a_files = [n for n in persona.files if n.startswith("A_") and n.endswith(".md")]
        expected = tuple(a_files) + ("soul.md",)
        if "用户信息.md" in persona.files:
            expected += ("用户信息.md",)
        if len(a_files) != 1:
            problems.append("A_*.md 应恰好 1 个: %r" % (a_files,))
        if persona.files != expected:
            problems.append("人设文件/顺序不对: %r（期望 %r）" % (persona.files, expected))
        # 人设 = resources/characters/<display>/ 下的 *.md 全部拼接（原版 BandoriPet 人设）。
        # 额外个人化请写 resources/characters/<display>/用户信息.md（只追加，不改原人设）。
        a_file = Path(persona.directory) / "A_仓田真白.md"
        soul_file = Path(persona.directory) / "soul.md"
        if not a_file.is_file() or not soul_file.is_file():
            problems.append("缺少人设文件（A_仓田真白.md / soul.md）")
        user_info = Path(persona.directory) / "用户信息.md"
        if user_info.exists() and user_info.stat().st_size > 0:
            pass  # 用户个人化文件存在即可，不检查具体称呼
        for banned in ("容易慌", "紧张得", "语速变快", "自己先慌"):
            if banned in persona.text:
                problems.append("人设里出现了被禁的慌张描写: %s" % banned)
        _close_brain(brain)
        detail = "人设 %d 字 / 指纹 %s / 文件 %s" % (
            persona.chars, persona.fingerprint, "、".join(persona.files))
        if persona.truncated_user_info:
            detail += " / 用户信息已截断到 %d 字" % persona.user_info_chars
        return (not problems), "; ".join(problems) or detail


def check_persona_hot_reload(tmp: Path) -> Tuple[bool, str]:
    """验收 3（b）：改 md 不重启即生效（mtime 缓存失效）。"""
    chars = tmp / "characters"
    target = chars / "测试角色"
    target.mkdir(parents=True, exist_ok=True)
    (target / "A_测试角色.md").write_text("# 档案\n第一版设定\n", encoding="utf-8")
    (target / "soul.md").write_text("内核第一版\n", encoding="utf-8")

    loader = PersonaLoader(str(chars))
    first = loader.load("测试角色")
    time.sleep(0.02)
    (target / "A_测试角色.md").write_text("# 档案\n第二版设定，变长一点\n", encoding="utf-8")
    second = loader.load("测试角色")
    problems = []
    if "第一版设定" in second.text:
        problems.append("缓存没失效，仍是旧内容")
    if "第二版设定" not in second.text:
        problems.append("新内容没读到")
    if first.fingerprint == second.fingerprint:
        problems.append("指纹没变（缓存键没含 mtime/size）")
    return (not problems), "; ".join(problems) or "指纹 %s → %s，%d → %d 字" % (
        first.fingerprint, second.fingerprint, first.chars, second.chars)


def check_user_identity(tmp: Path) -> Tuple[bool, str]:
    """验收 4：用户身份/视角/最高优先级三处注入，且用户姓名逐字正确。"""
    cfg = make_cfg(tmp)
    cfg.set("persona.user_name", "测试用户", save=False)
    cfg.set("persona.llm_custom_system_prompt_enabled", True, save=False)
    cfg.set("persona.llm_custom_system_prompt", "与对话者处于恋爱交往状态。", save=False)
    cfg.set("persona.pov_mode", "custom", save=False)
    cfg.set("persona.pov_custom_prompt", "用户 · 偏好与关系补全。", save=False)
    with FakeLLM(["嗯。"]) as fake:
        brain = make_brain(tmp, fake, cfg=cfg)
        system = brain.system_prompt()
        problems = []
        if "【用户身份】\n用户是测试用户。" not in system:
            problems.append("缺【用户身份】块或姓名不对")
        if "【用户视角设定】\n用户 · 偏好与关系补全。" not in system:
            problems.append("缺【用户视角设定】块")
        if "【最高优先级用户自定义系统指令】" not in system:
            problems.append("缺最高优先级块")
        for bad in ("【用户身份】\n用户是测试用户 。", "用户是测试用户 "):
            if bad in system:
                problems.append("姓名里带了空格")
        identity = UserIdentity.from_config(cfg)
        if identity.missing():
            problems.append("配置缺项: %s" % identity.missing())
        _close_brain(brain)
    return (not problems), "; ".join(problems) or "三处注入齐全（user_name=%s）" % identity.user_name


def check_vocab_sync(tmp: Path) -> Tuple[bool, str]:
    """验收 5：动作词表随模型自动同步（换模型 → 表变，不需要改代码）。"""
    vocab_a = build_vocabulary(character_id="mashiro", ready_payload=READY_PAYLOAD, prompt_data=None)
    vocab_b = build_vocabulary(character_id="mashiro", ready_payload=ALT_READY_PAYLOAD, prompt_data=None)
    table_a = prompt_mod.build_action_table(vocab_a)
    table_b = prompt_mod.build_action_table(vocab_b)
    problems = []
    if not vocab_a.tags or not vocab_b.tags:
        problems.append("词表为空: %r / %r" % (vocab_a.tags, vocab_b.tags))
    if set(vocab_a.tags) == set(vocab_b.tags):
        problems.append("换模型后词表没变")
    if "smile" not in vocab_a.tags:
        problems.append("moc 词表丢了 smile")
    if any(tag.lower().startswith("mtn_") for tag in vocab_a.tags):
        problems.append("moc 词表混进了 mtn_ 名称")
    if not all(tag.lower().startswith("mtn_") for tag in vocab_b.tags):
        problems.append("moc3 词表应为 mtn_* 全名: %r" % vocab_b.tags)
    if "idle" in {t.lower() for t in vocab_a.tags}:
        problems.append("站姿 idle 被列进了动作表")
    if table_a == table_b:
        problems.append("动作表文本没随模型变化")
    if "【角色动作表】" not in table_a:
        problems.append("动作表缺标题")
    return (not problems), "; ".join(problems) or "moc %d 个标签 / moc3 %d 个标签，表随模型变化" % (
        len(vocab_a.tags), len(vocab_b.tags))


def check_postprocess(tmp: Path) -> Tuple[bool, str]:
    """验收 6：括号/星号/报幕/markdown/emoji 被清掉，省略号与语气保留，且不截断。"""
    cases = [
        ("（动作）*转头* 真白：你好 😊 **嗯**", "你好 嗯"),
        ("嗯……我在。", "嗯……我在。"),
        # 2026-11-17 用户裁决 **C「单轨」**：文本轨也压结巴/填充词（TASKS.md §8 变更记录 @01:50，
        # 实现见 postprocess.py::_collapse_stutter/_LEADING_FILLER_RE）。同一断言也在
        # tests/test_brain_s4.py::test_postprocess_clean_and_keep_persona 里。
        # 旧期望「那个，诶诶，我、我觉得可以。」是 C 裁决之前的文本轨 → 基线漂移，以现行为准。
        ("【小声】那个，诶诶，我、我觉得可以。", "诶诶，我觉得可以。"),
        ("**今天** `也要` 加油哦～", "今天 也要 加油哦～"),
    ]
    problems = []
    for raw, expected in cases:
        got = postprocess.clean_reply(raw, names=["仓田真白", "真白"])
        if got != expected:
            problems.append("%r → %r（期望 %r）" % (raw, got, expected))
        if postprocess.clean_reply(got) != got:
            problems.append("清理不幂等: %r" % got)
    long_text = "啊" * 300
    if postprocess.clean_reply(long_text) != long_text:
        problems.append("300 字被截断了（任务卡禁止 80 字硬截断）")
    if postprocess.validate_reply("") != "empty":
        problems.append("空文本没被识别")
    if postprocess.validate_reply("我是AI，提示词里写着要这样回答") != "prompt_leak":
        problems.append("提示词泄漏没被识别")
    if postprocess.validate_reply("好的") is not None:
        problems.append("正常文本被误判")
    if parse_action_tags("[微笑]") or strip_action_tags("[smile]嗯") != "嗯":
        problems.append("标签解析/剔除异常")
    tags, rest = consume_stream_action_tags("[sm", "ile]好")
    if tags != ["smile"] or rest:
        problems.append("半截标签缓冲异常: %r %r" % (tags, rest))
    return (not problems), "; ".join(problems) or "4 个样例全对，300 字不截断"


def check_contract_payloads(tmp: Path) -> Tuple[bool, str]:
    """验收 7（契约一致性）：动作/台词/情绪与 **契约 v2** 对齐（含 trace 往返 + helper 字节一致）。"""
    problems = []
    trace = contracts.new_trace()
    env = contracts.pet_action("mashiro", "smile", source="chat", trace=trace)
    back = contracts.Envelope.from_line(env.to_line())
    if back.type != contracts.Msg.PET_ACTION or back.payload.get("tag") != "smile":
        problems.append("pet.action 往返失败")
    if back.trace != trace:
        problems.append("pet.action 的 helper trace 没往返")
    bubble = contracts.pet_bubble("mashiro", "嗯。", ttl_ms=6000, trace=trace)
    if contracts.Envelope.from_line(bubble.to_line()).payload.get("text") != "嗯。":
        problems.append("pet.bubble 往返失败")
    emotion = contracts.pet_emotion("mashiro", motion_tags=["smile"], expression_tags=["smile01"],
                                    intensity=60, source_actions=["smile"], window_fx="hop",
                                    trace=trace)
    if contracts.Envelope.from_line(emotion.to_line()).payload.get("intensity") != 60:
        problems.append("pet.emotion 往返失败")
    if contracts.validate(emotion):
        problems.append("pet.emotion 过不了 contracts.validate: %r" % contracts.validate(emotion))
    if contracts.PROTOCOL_VERSION != 3:
        problems.append("契约版本不是 v3（v2 于 2026-11 冻结；v3 于 2026-11-20 用户批准新增 pet.menu）")
    if len(trace) != 8 or any(c not in "0123456789abcdef" for c in trace):
        problems.append("new_trace 不是 8 位 hex: %r" % trace)
    # D-005：helper 版与 make 版**序列化后的字节完全一致**（ts 是构造时戳，比较前对齐）。
    pairs = [
        ("pet.action",
         contracts.pet_action("mashiro", "smile", source="chat", trace=trace),
         contracts.make(contracts.Msg.PET_ACTION, trace=trace,
                        character="mashiro", tag="smile", source="chat")),
        ("pet.bubble",
         contracts.pet_bubble("mashiro", "嗯。", ttl_ms=6000, mode="replace", trace=trace),
         contracts.make(contracts.Msg.PET_BUBBLE, trace=trace,
                        character="mashiro", text="嗯。", ttl_ms=6000, mode="replace")),
        ("pet.emotion",
         contracts.pet_emotion("mashiro", motion_tags=["smile"], expression_tags=["smile01"],
                               intensity=60, source_actions=["smile"], window_fx="hop", trace=trace),
         contracts.make(contracts.Msg.PET_EMOTION, trace=trace, character="mashiro",
                        intensity=60, motion_tags=["smile"], expression_tags=["smile01"],
                        source_actions=["smile"], window_fx="hop")),
    ]
    for name, helper_env, manual_env in pairs:
        manual_env.ts = helper_env.ts = 1750000000.0
        if helper_env.to_line() != manual_env.to_line():
            problems.append("%s：helper 版与 make 版序列化字节不一致" % name)
    return (not problems), "; ".join(problems) or (
        "v2 OK：pet.action / pet.bubble / pet.emotion + trace 往返通过；"
        "helper 与 make 字节一致（3/3）；pet.emotion 过 validate")


def check_emotion(tmp: Path) -> Tuple[bool, str]:
    """验收 7 + D-007：13 情绪表 + 强度/窗口/语速合法 + **有信号才发** ``pet.emotion``。

    出站语义按首脑裁决：有信号 → 一轮**恰好 1 个**；无信号 → **0 个**（不发明 ``calm`` 兜底包，
    否则每轮复位表情，会和 S2 的「表情保持 5 s」打架）。``infer_emotion()``（永远有情绪）
    只用于内部查表兜底，不出站。
    """
    problems: List[str] = []
    expected = {
        "happy", "excited", "soft", "shy", "angry", "annoyed", "sad", "hurt",
        "concerned", "thoughtful", "surprised", "tired", "calm",
    }
    valid_fx = ("",) + tuple(contracts.WINDOW_FX_KINDS)

    # D-041 A 方案（用户 2026-11-17 20:45 裁决 / 21:16 修正）：对外**表情候选**走
    # EXPRESSION_OVERRIDE 覆盖层（当前模型 casual_winter-2023 的真实表情名），原版
    # EMOTION_BEHAVIOR 仍作动作候选/window/tts_rate 的基准且**不许被改**。覆盖层须 13 条齐全、
    # 只用当前模型真实表情、且不含全局禁用表情（用户："serious01 极其严厉，不可使用"）。
    override = getattr(emotion_mod, "EXPRESSION_OVERRIDE", {})
    if set(override) != expected:
        problems.append("D-041 表情覆盖层不齐: 缺 %r 多 %r"
                        % (sorted(set(expected) - set(override)),
                           sorted(set(override) - set(expected))))
    available_expressions = tuple(getattr(emotion_mod, "MASHIRO_EXPRESSIONS", ()))
    banned_expressions = tuple(getattr(emotion_mod, "EXPRESSION_BANNED", ()))
    for name in sorted(expected):
        for expr in override.get(name, ()):
            if available_expressions and expr not in available_expressions:
                problems.append("D-041 覆盖层 %s 用了当前模型没有的表情: %r" % (name, expr))
            if expr in banned_expressions:
                problems.append("D-041 覆盖层 %s 含全局禁用表情: %r" % (name, expr))

    # --- 1) 13 条齐全，每条四个字段齐全且值合法（参数照抄原版 emotion_behavior.py）----
    if len(emotion_mod.EMOTIONS) != 13 or set(emotion_mod.EMOTIONS) != expected:
        problems.append("13 情绪不齐: %r" % (emotion_mod.EMOTIONS,))
    for name in sorted(expected):
        base = emotion_mod.EMOTION_BEHAVIOR.get(name)
        if not isinstance(base, dict):
            problems.append("%s 不在 EMOTION_BEHAVIOR 里" % name)
            continue
        missing = [k for k in ("expressions", "motions", "window", "tts_rate") if k not in base]
        if missing:
            problems.append("%s 行为表缺字段: %r" % (name, missing))
            continue
        if str(base["window"]) not in valid_fx:
            problems.append("%s window 不在合法枚举: %r" % (name, base["window"]))
        if not 0.75 <= float(base["tts_rate"]) <= 1.25:
            problems.append("%s tts_rate 越界: %r" % (name, base["tts_rate"]))
        behavior = emotion_mod.behavior_for(name)
        if behavior["window_fx"] != str(base["window"]):
            problems.append("%s window→window_fx 映射不一致" % name)
        # 表情候选 = 覆盖层（没有覆盖才回退原版表）；动作候选 = 原版表（不许被 D-041/D-043 改掉）。
        # 旧断言要求 behavior["expressions"] == base["expressions"]，是覆盖层落地前的基线漂移。
        want_expressions = list(override.get(name, base["expressions"]))
        if behavior["expressions"] != want_expressions:
            problems.append("%s 表情候选不符合 D-041 覆盖层: %r != %r"
                            % (name, behavior["expressions"], want_expressions))
        if behavior["motions"] != list(base["motions"]):
            problems.append("%s 动作候选被改动: %r != %r"
                            % (name, behavior["motions"], list(base["motions"])))

    def check_payload(behavior: Dict[str, Any], where: str) -> None:
        intensity = behavior.get("intensity")
        if not isinstance(intensity, int) or not 20 <= intensity <= 100:
            problems.append("%s intensity 越界: %r" % (where, intensity))
        if str(behavior.get("window_fx", "")) not in valid_fx:
            problems.append("%s window_fx 非法: %r" % (where, behavior.get("window_fx")))
        tts_rate = behavior.get("tts_rate")
        if not isinstance(tts_rate, (int, float)) or not 0.75 <= float(tts_rate) <= 1.25:
            problems.append("%s tts_rate 越界: %r" % (where, tts_rate))
        if behavior.get("emotion") not in expected:
            problems.append("%s 情绪名不在 13 条表里: %r" % (where, behavior.get("emotion")))

    # --- 2) 每条情绪都推得出来：10 条走动作标签 + hurt/concerned 走关键词 + calm 走内部查表兜底 ---
    action_cases = [
        ("smile", "happy"), ("gattsu", "excited"), ("kandou", "soft"), ("shame", "shy"),
        ("angry", "angry"), ("sigh", "annoyed"), ("sad", "sad"), ("nf", "thoughtful"),
        ("surprised", "surprised"), ("sleep", "tired"),
    ]
    for tag, want in action_cases:
        got = emotion_mod.infer_emotion("嗯。", [tag])
        if got.get("emotion") != want:
            problems.append("动作 %r 推成了 %r（期望 %r）" % (tag, got.get("emotion"), want))
        check_payload(got, "动作 %r" % tag)
    for text, want in (("我有点心痛……", "hurt"), ("你没事吧？", "concerned"),
                       ("嗯，我在。", "calm")):
        got = emotion_mod.infer_emotion(text, [])
        if got.get("emotion") != want:
            problems.append("文本 %r 推成了 %r（期望 %r）" % (text, got.get("emotion"), want))
        check_payload(got, "文本 %r" % text)
    # 边界：空文本 / 极端标点 / 超长文本 都不许越界（强度钳制、语速钳制）
    for text, acts in (("", []), ("好开心！！！！！！", []), ("难过" * 200, ["sad", "smile"])):
        got = emotion_mod.infer_emotion(text, acts)
        check_payload(got, "边界 %r" % text[:8])
    if emotion_mod.infer_emotion_or_none("嗯。", []) != {}:
        problems.append("infer_emotion_or_none 无信号时应返回 {}（原版语义）")
    if not 0.75 <= emotion_mod.emotion_tts_rate("超级开心！！！！！！", ["smile"]) <= 1.25:
        problems.append("emotion_tts_rate 越界")

    # --- 3) 出站语义（D-007）：有信号 → 恰好 1 个 pet.emotion；无信号 → 0 个（不发明情绪）---
    emotion_detail = "（没有正常回复轮，未测到情绪）"
    with FakeLLM(["嗯……", "我在的。", "[smile]"]) as fake:
        brain = make_brain(tmp, fake)
        deltas, done = asyncio.run(collect(brain, "在吗"))
        emotion = dict((done or {}).get("emotion") or {})
        actions = list((done or {}).get("actions") or [])
        trace = str((done or {}).get("trace") or "")
        if not emotion:
            problems.append("有情绪信号的轮（[smile]）没产出情绪（done.data.emotion 为空）")
        else:
            check_payload(emotion, "一轮回合")
            if emotion.get("emotion") != "happy":
                problems.append("动作 [smile] 没推出 happy: %r" % emotion.get("emotion"))
            if list(emotion.get("source_actions") or []) != actions:
                problems.append("source_actions 与已播动作不一致: %r vs %r"
                                % (emotion.get("source_actions"), actions))
            env = brain.emotion_envelope(emotion, trace=trace)
            if env is None:
                problems.append("有信号轮 emotion_envelope 却返回 None")
            else:
                validate_problems = contracts.validate(env)
                if validate_problems:
                    problems.append("pet.emotion 过不了 contracts.validate: %r" % validate_problems)
                if env.type != contracts.Msg.PET_EMOTION or env.trace != trace:
                    problems.append("pet.emotion 类型/trace 不对：%r/%r" % (env.type, env.trace))
                payload = contracts.Envelope.from_line(env.to_line()).payload
                for key in ("character", "intensity", "motion_tags", "expression_tags",
                            "source_actions", "window_fx"):
                    if key not in payload:
                        problems.append("pet.emotion payload 缺 %r" % key)
            # 「一轮 ≤1」：delta 流里没有另造情绪载体，收尾只有这一个 dict；动作也 ≤1 个。
            if [d for d in deltas if d.kind == "emotion"]:
                problems.append("delta 流里多发了 emotion 增量（约定只在 done 里给一个 dict）")
            if len(actions) > 1:
                problems.append("动作没收敛到 ≤1 个: %r" % actions)
            emotion_detail = "有信号→一轮 1 个 pet.emotion（%s / intensity=%s / window_fx=%r / tts_rate=%s，validate OK）；无信号→0 个（不发明情绪）" % (
                emotion.get("emotion"), emotion.get("intensity"),
                emotion.get("window_fx"), emotion.get("tts_rate"))
        _close_brain(brain)
    # 无信号轮：**不发**（0 个 pet.emotion）。单独一个假服务：脚本里既无动作标签、也无情绪关键词。
    # 默认策略即「无信号不硬塞」（用户 2026-11-20 20:38 拍板 B）；这里再显式关一次兜底，
    # 防止运行环境把 config 改过。
    with FakeLLM(["嗯，我在。"]) as fake_neutral:
        brain = make_brain(tmp, fake_neutral)
        brain.cfg.set("brain.action_fallback", False, save=False)
        neutral_deltas, done2 = asyncio.run(collect(brain, "你好"))
        neutral = dict((done2 or {}).get("emotion") or {})
        neutral_trace = str((done2 or {}).get("trace") or "")
        if neutral:
            problems.append("无信号轮发明了情绪（应为空 dict）: %r" % neutral)
        if not neutral_trace:
            problems.append("无信号轮缺 trace（trace 仍要贯穿本轮）")
        if brain.emotion_envelope(neutral, trace=neutral_trace) is not None:
            problems.append("无信号轮仍组装出 pet.emotion（应返回 None，不发空包）")
        if [d for d in neutral_deltas if d.kind == "emotion"]:
            problems.append("delta 流里多发了 emotion 增量（无信号轮应 0 个）")
        _close_brain(brain)
    return (not problems), "; ".join(problems) or (
        "13 情绪齐全（%s）/ intensity∈[20,100] / window_fx 合法枚举 / %s"
        % ("、".join(emotion_mod.EMOTIONS), emotion_detail))


def check_trace(tmp: Path) -> Tuple[bool, str]:
    """D-004：一轮一个 trace；所有出站消息带同一 trace；回执原样带回；库里可查。"""
    script = ["嗯，", "我在的。[smile]"]
    with FakeLLM(script) as fake:
        brain = make_brain(tmp, fake)
        _deltas, done = asyncio.run(collect(brain, "在吗"))
        problems: List[str] = []
        trace = str((done or {}).get("trace") or "")
        if not trace or len(trace) != 8 or any(c not in "0123456789abcdef" for c in trace):
            problems.append("done.data.trace 不是 8 位 hex: %r" % trace)
        tag = ((done or {}).get("actions") or ["smile"])[0]
        emotion_env = brain.emotion_envelope((done or {}).get("emotion") or {}, trace=trace)
        if emotion_env is None:
            problems.append("有信号轮 emotion_envelope 返回 None（trace 校验缺一条出站消息）")
        for env in (brain.action_envelope(tag, trace=trace),
                    brain.bubble_envelope("嗯。", trace=trace), emotion_env):
            if env is None:
                continue
            if env.trace != trace:
                problems.append("%s 没带同一 trace" % env.type)
            if contracts.Envelope.from_line(env.to_line()).trace != trace:
                problems.append("%s 序列化后 trace 丢失" % env.type)
        # 回执（pet.motion.finished）必须原样带回 trace
        echo = contracts.make(contracts.Msg.PET_MOTION_FINISHED, trace=trace,
                              character="mashiro", tag=tag, resolved="smile01")
        if contracts.Envelope.from_line(echo.to_line()).trace != trace:
            problems.append("回执无法带回 trace")
        row = brain.db.get_trace(int((done or {}).get("trace_id") or 0))
        if str(row.get("trace") or "") != trace:
            problems.append("库里 trace 没落盘")
        # 同一个 brain 的下一轮必须是**新** trace
        _d2, done2 = asyncio.run(collect(brain, "再说一句"))
        if str((done2 or {}).get("trace") or "") == trace:
            problems.append("两轮复用了同一个 trace")
        _close_brain(brain)
        return (not problems), "; ".join(problems) or (
            "trace=%s 贯穿 action/bubble/回执/turn_traces，下一轮已换新" % trace)


def check_ports(tmp: Path) -> Tuple[bool, str]:
    """S4→S3b 的端口：分句 + 逐句 SpeakRequest + abort（D-001 的约束）。"""
    tts = NullTts()
    events: List[Any] = []
    tts.subscribe(events.append)

    async def scenario() -> Dict[str, Any]:
        count = await speak_text(tts, "嗯……今天也辛苦了。明天见！", lang="ja", speed=0.95)
        await tts.abort(reason="test")
        return {"count": count, "requests": list(tts.requests), "aborts": list(tts.aborts)}

    result = asyncio.run(scenario())
    problems: List[str] = []
    sentences = split_sentences("嗯……今天也辛苦了。明天见！")
    if len(sentences) < 2:
        problems.append("分句器没切开: %r" % sentences)
    if result["count"] != len(result["requests"]) or result["count"] < 2:
        problems.append("speak_text 没逐句调用: %r" % result["count"])
    for req in result["requests"]:
        if not isinstance(req, SpeakRequest):
            problems.append("事件类型不是 shared.events.SpeakRequest")
            break
        if len(req.text) > 30:
            problems.append("单句超过 30 字: %r" % req.text)
    if any(req.lang != "ja" or abs(req.speed - 0.95) > 1e-6 for req in result["requests"]):
        problems.append("lang/speed 没透传")
    if not result["aborts"] or result["aborts"][0].reason != "test":
        problems.append("abort 没透传")
    if not any(isinstance(event, SpeakEnd) for event in events):
        problems.append("没推 SpeakEnd 事件")
    if tts.available:
        problems.append("NullTts.available 应为 False（GSV 未起）")
    return (not problems), "; ".join(problems) or "分 %d 句 / 逐句 SpeakRequest / abort 与事件都通" % len(sentences)


def check_vocab_v2_groups(tmp: Path) -> Tuple[bool, str]:
    """D-004/§2.6：有 motion_groups 就**原样消费**（不许再归一化一次）。"""
    payload = {
        "character": "mashiro",
        "model_format": "moc",
        "motion_names": ["mtn_nod01_C", "mtn_smile02_C"],
        "motion_groups": {"mtn_nod": ["mtn_nod01_C"], "smile": ["mtn_smile02_C"]},
    }
    vocab = build_vocabulary(character_id="mashiro", ready_payload=payload, prompt_data=None)
    problems: List[str] = []
    if vocab.groups.get("mtn_nod") != ["mtn_nod01_C"]:
        problems.append("组名被二次归一化了: %r" % vocab.groups)
    if "smile" not in vocab.tags:
        problems.append("B 源能对上的组没进词表: %r" % vocab.tags)
    if any(tag.startswith("nod") for tag in vocab.tags):
        problems.append("把 mtn_nod 又剥成了 nod: %r" % vocab.tags)
    if "motion_groups(v2)" not in vocab.source:
        problems.append("词表来源没标 v2: %r" % vocab.source)
    # glossary：inferred 释义不许进 prompt
    glossary_all = load_glossary(include_inferred=True)
    glossary_safe = load_glossary()
    if len(glossary_safe) >= len(glossary_all) and glossary_all:
        problems.append("没有过滤 confidence=inferred 的释义（%d vs %d）" % (
            len(glossary_safe), len(glossary_all)))
    return (not problems), "; ".join(problems) or (
        "motion_groups 原样消费（%s）/ 释义 %d 条（滤掉 %d 条 inferred）" % (
            "、".join(sorted(vocab.groups)), len(glossary_safe), len(glossary_all) - len(glossary_safe)))


def check_interrupt(tmp: Path) -> Tuple[bool, str]:
    """验收 8：interrupt() 后 300 ms 内不再产出新 delta。"""
    script = ["第一句。", ("sleep", 0.05), "第二句。", ("sleep", 0.6), "第三句。"]
    with FakeLLM(script) as fake:
        brain = make_brain(tmp, fake)

        async def scenario() -> Dict[str, Any]:
            deltas = []
            interrupted_at = 0.0
            after = []
            agen = brain.handle_turn(UserTurn(text="讲个长故事"))
            async for delta in agen:
                now = time.time()
                if interrupted_at and delta.kind == "text":
                    after.append(now - interrupted_at)
                deltas.append(delta)
                if delta.kind == "text" and not interrupted_at:
                    interrupted_at = now
                    brain.interrupt()
                if delta.kind == "done":
                    return {
                        "done": delta.data,
                        "after": after,
                        "interrupted_at": interrupted_at,
                        "text": "".join(d.text for d in deltas if d.kind == "text"),
                    }
            return {"done": None, "after": after, "interrupted_at": interrupted_at, "text": ""}

        result = asyncio.run(scenario())
        problems = []
        done = result.get("done") or {}
        if not done.get("interrupted"):
            problems.append("done.interrupted 不是 True")
        if done.get("outcome") != "interrupted":
            problems.append("outcome 不是 interrupted: %r" % done.get("outcome"))
        if result.get("after"):
            problems.append("打断后仍有 %d 个 text delta（首个 %.0f ms 后）" % (
                len(result["after"]), result["after"][0] * 1000))
        _close_brain(brain)
        return (not problems), "; ".join(problems) or "打断后 0 个新 delta，outcome=interrupted"


def check_memory(tmp: Path) -> Tuple[bool, str]:
    """验收 9：隔天能引用昨天的记忆；outdated 能删掉旧记忆。"""
    db_path = tmp / "memory.db"
    problems = []
    db = MemoryDB(db_path)
    extractor = MemoryExtractor(None, db, None)
    first = parse_response(json.dumps({
        "memories": [
            {"scope": "user", "kind": "preference", "content": "最喜欢的乐队是MyGO", "importance": 82},
            {"scope": "relationship", "kind": "relationship", "content": "约好周末一起看演唱会直播", "importance": 70},
        ],
        "outdated": [],
        "relationship": {"affection_delta": 3, "trust_delta": 1, "familiarity_delta": 1,
                         "mood": "happy", "mood_intensity": 62, "reason": "聊到喜欢的乐队"},
    }, ensure_ascii=False))
    applied = extractor.apply("mashiro", first)
    if applied["added"] != 2:
        problems.append("记忆没写进去: %r" % applied)
    db.close()

    # 「隔天」= 新进程/新连接读同一个库
    db2 = MemoryDB(db_path)
    block, refs = relationship.build_memory_block(
        db2, character="mashiro", user_key="__default__", query="今天想听点歌", user_name="用户")
    if "最喜欢的乐队是MyGO" not in block:
        problems.append("第二天没引用到昨天的记忆: %r" % block[:80])
    if not refs:
        problems.append("记忆引用（trace 用）为空")
    extractor2 = MemoryExtractor(None, db2, None)
    second = parse_response(json.dumps({
        "memories": [{"scope": "user", "kind": "preference",
                      "content": "最喜欢的乐队换成了Roselia", "importance": 85}],
        "outdated": ["最喜欢的乐队是MyGO"],
        "relationship": {"affection_delta": 0, "trust_delta": 0, "familiarity_delta": 1,
                         "mood": "calm", "mood_intensity": 30, "reason": "更新偏好"},
    }, ensure_ascii=False))
    cleared = extractor2.apply("mashiro", second)
    if cleared["deleted"] != 1:
        problems.append("outdated 没删掉旧记忆: %r" % cleared)
    block2, _ = relationship.build_memory_block(db2, character="mashiro", user_key="__default__")
    if "MyGO" in block2:
        problems.append("旧记忆还在: %r" % block2[:80])
    if "Roselia" not in block2:
        problems.append("新记忆没生效")

    # 纯规则兜底（没有模型也要能动）
    deltas = relationship.analyze_interaction("谢谢你还记得我")
    if int(deltas["affection_delta"]) <= 0 or int(deltas["trust_delta"]) <= 0:
        problems.append("纯规则关系增量异常: %r" % deltas)
    gate_ok, why = MemoryExtractor(None, db2, None).should_run("嗯", 1)
    if gate_ok:
        problems.append("过短输入没被 0 token 闸门挡掉（%s）" % why)
    db2.close()
    return (not problems), "; ".join(problems) or "隔天引用 ✓ / outdated 删除 ✓ / 规则兜底 ✓ / 闸门 ✓"


def check_budget_and_accounting(tmp: Path) -> Tuple[bool, str]:
    """附：历史窗口成块淘汰 + P0-2 总预算（先裁动态、再裁历史）+ 每轮记账。"""
    db = MemoryDB(tmp / "budget.db")
    problems = []
    conv = db.ensure_conversation("mashiro")
    for index in range(80):
        db.insert_message(conv, "user" if index % 2 == 0 else "assistant", "第%d句。" % index)
    rows = db.window(conv, 40, 10)
    if len(rows) > 40:
        problems.append("窗口没按条数淘汰: %d" % len(rows))
    if int(db.conversation(conv).get("window_floor") or 0) <= 0:
        problems.append("window_floor 没前移（不是成块淘汰）")
    if len(rows) != 40:
        problems.append("成块淘汰后条数不对: %d（期望 40）" % len(rows))

    many = [{"role": "user", "content": "很长的一句话" * 40} for _ in range(20)]
    msgs, est, degraded = context_blocks.build_history(many, budget=1200)
    if not degraded:
        problems.append("超预算没标记 degraded")
    if len(msgs) >= 20:
        problems.append("没有淘汰任何历史")
    if len(msgs) < context_blocks.HISTORY_FLOOR:
        problems.append("历史被清空了（保底线 %d 条）" % context_blocks.HISTORY_FLOOR)
    if est > 1200 and len(msgs) > context_blocks.HISTORY_FLOOR:
        problems.append("超预算却还在丢之前停手: %d tok / %d 条" % (est, len(msgs)))

    # P0-2 G1：40×1250 字历史 + 20 段感知，总预算必须兜住（先裁动态、再裁历史）。
    long_rows = [{"role": "user", "content": "长" * 1250} for _ in range(40)]
    senses = [Segment(name="dyn:sense%02d" % i, text="感知" * 150, source="senses", dynamic=True)
              for i in range(20)]
    total_budget = context_blocks.DEFAULT_TOTAL_BUDGET
    built = context_blocks.assemble(system_text="SYS", history_rows=long_rows,
                                    dynamic=senses, total_budget=total_budget)
    if built.est_input_tokens > total_budget and \
            len(built.messages) > 1 + context_blocks.HISTORY_FLOOR:
        problems.append("P0-2 总预算超限却没继续裁: %d tok > %d（%d 条）"
                        % (built.est_input_tokens, total_budget, len(built.messages) - 1))
    if not built.degraded or not built.degrade_reason:
        problems.append("P0-2 裁剪后 degraded/reason 为空")
    # 保底 6 条（4,668 tok）本身超过 1,200 历史窗口 → 必须在 reason 里写清，且总预算仍兜住。
    if "history_floor" not in built.degrade_reason:
        problems.append("P0-2 保底冲突没写 reason: %r" % built.degrade_reason)
    db.close()
    return (not problems), "; ".join(problems) or (
        "窗口 40 条（floor 前移）/ 20 条长消息 → 留 %d 条 %d tok（成块淘汰 + 保底 %d 条）/ "
        "G1 40×1250+20 段感知 → %d tok（预算 %d，丢动态 %d 段，保底 %d 条）"
        % (len(msgs), est, context_blocks.HISTORY_FLOOR,
           built.est_input_tokens, total_budget, built.dynamic_dropped,
           len(built.messages) - 1))


CHECKS: List[Tuple[str, str, Callable[[Path], Tuple[bool, str]]]] = [
    ("stream", "验收1/6 流式首字 + 半截标签不进台词", check_stream_and_half_tag),
    ("actions", "验收2 一轮 ≤1 动作 + 中文/多标签降级", check_action_policy),
    ("persona", "验收3a system 第一段逐字等于人设 md", check_persona_first_segment),
    ("reload", "验收3b 改 md 不重启即生效", check_persona_hot_reload),
    ("identity", "验收4 用户身份/视角/最高优先级注入", check_user_identity),
    ("vocab", "验收5 动作词表随模型同步", check_vocab_sync),
    ("groups", "D-004 有 motion_groups 就原样消费 + 释义滤 inferred", check_vocab_v2_groups),
    ("postprocess", "验收6 后处理清干净且不截断", check_postprocess),
    ("contract", "验收7 输出与契约 v2 对齐", check_contract_payloads),
    ("emotion", "验收7 13 情绪表 + 有信号才发 pet.emotion", check_emotion),
    ("trace", "D-004 一轮一个 trace 贯穿出站消息", check_trace),
    ("ports", "D-001 S4→S3b 端口：分句/逐句/abort", check_ports),
    ("interrupt", "验收8 打断后 300 ms 内不再产出", check_interrupt),
    ("memory", "验收9 隔天记忆 + outdated 删除", check_memory),
    ("budget", "附：窗口成块淘汰 + 预算", check_budget_and_accounting),
]


def _close_brain(brain: Brain) -> None:
    """自己建的库要自己关（Windows 上不关就删不掉临时文件）。"""
    try:
        brain.db.close()
    finally:
        brain.close()


def _scratch_dir(key: str) -> Path:
    """工作区内的临时目录（沙箱只允许写工作区，系统 temp 会被拒）。"""
    base = APP_ROOT / ".s4-selfcheck"
    base.mkdir(parents=True, exist_ok=True)
    path = base / ("%s-%d" % (key, int(time.time() * 1000)))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="S4 大脑自证（离线，不需要 key）")
    parser.add_argument("--report", action="store_true", help="全跑（默认行为）")
    parser.add_argument("--list", action="store_true", help="只列检查项")
    parser.add_argument("--only", default="", help="只跑指定项，逗号分隔（stream,actions,…）")
    parser.add_argument("--verbose", action="store_true", help="打印异常堆栈")
    parser.add_argument("--keep", action="store_true", help="保留临时目录（排查用）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.list:
        for key, title, _fn in CHECKS:
            print("%-12s %s" % (key, title))
        return 0

    wanted = {item.strip() for item in args.only.split(",") if item.strip()}
    selected = [c for c in CHECKS if not wanted or c[0] in wanted]
    if wanted and not selected:
        print("没有匹配的检查项：%s" % args.only)
        return 2

    logging.basicConfig(level=logging.WARNING, format="%(levelname)-7s %(name)s %(message)s")
    passed = failed = 0
    started = time.time()
    print("S4 大脑自证（离线假模型；契约 v%s）" % contracts.PROTOCOL_VERSION)
    print("=" * 76)
    for key, title, fn in selected:
        tmp = _scratch_dir(key)
        try:
            ok, detail = fn(tmp)
        except Exception as exc:                     # noqa: BLE001
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
            if args.verbose:
                traceback.print_exc()
        finally:
            if not args.keep:
                _cleanup(tmp)
        if ok:
            passed += 1
            print("  PASS  %-12s %s" % (key, title))
        else:
            failed += 1
            print("  FAIL  %-12s %s" % (key, title))
        for line in str(detail).splitlines():
            print("        %s" % line)
    print("-" * 76)
    print("S4 selfcheck: %s（%d/%d 通过，%.1f s）" % (
        "ALL PASS" if not failed else "%d FAILED" % failed, passed, passed + failed, time.time() - started))
    if not args.keep:
        base = APP_ROOT / ".s4-selfcheck"
        if base.is_dir() and not any(base.iterdir()):
            base.rmdir()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
