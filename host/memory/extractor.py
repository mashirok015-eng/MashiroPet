"""长期记忆抽取（aux 模型，一轮之后异步跑）。

为什么默认很省
--------------
一次提炼就是一次完整生成。参照 bot 的实测是「比一次对话贵四倍」，所以：

1. **0 token 前置闸门**：:meth:`MemoryExtractor.note_turn` / :meth:`MemoryExtractor.should_run`
   只用本地规则判断（太短 / 纯招呼 → 直接不调模型）；
2. **按轮数节流**：``memory.extract_after_turns``（**默认 5**；S4m task-14 由 20 调低 —— S1 第十六轮核校
   确认 BandoriPet 原版**没有 20 轮节流**（每条消息/每轮实时抽），20 是我们自设、也是"记忆库长期空"的根因）；
   S4m task-8 起「累计待抽取轮数」**持久化到 ``meta``（跨会话/重启累计）**，短会话攒够 N 轮也会提炼，
   见 :meth:`MemoryExtractor.note_turn`；
3. **额度**：``memory.max_memories`` 超了按重要性最低淘汰；
4. **失败不影响对话**：抽不到/解析失败就当这轮没记，下一轮再说；
5. **会话结束补抽（task-24，自研；旧首脑第十七轮核校：原版每轮抽、关窗只作废在途抽取，
   **没有**"会话结束触发"，所以这是我们的扩展）**：三信号（聊天窗关闭 / 新聊天切换 / 最后消息后
   ``memory.session_end_idle_s`` 空闲）任一命中 → **每会话最多补抽 1 次**，只抽「上次成功抽取水位
   之后的新消息」，合并成一条 transcript（≤ ``session_catchup_max_chars`` 字 / ≤
   ``session_catchup_max_turns`` 轮，超限取最近），**一次 aux 调用**；见
   :func:`build_catchup_transcript` / :meth:`MemoryExtractor.run_catchup`。
   与 ``extract_after_turns=5`` 主触发并存（补抽是兜底，不把默认改回 20）。

``outdated`` 机制（防记忆污染，验收第 9 条）
------------------------------------------
模型可以声明「某条旧记忆已被新信息取代」，则**逐字**匹配并删除旧条目。
匹配用去空白的规范化键，避免模型多打一个空格就删不掉。

没有模型时（没 key / aux 挂了）：退回 :func:`host.memory.relationship.analyze_interaction`
的纯规则更新关系数值 —— 一分钱不花，记忆块照常注入。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import accounting, relationship

log = logging.getLogger("brain.memory")

MIN_CHARS = 4
MAX_MEMORIES_PER_CALL = 4

#: ``memory.extract_after_turns`` 的缺省值（与 ``shared.config.DEFAULTS`` 一致；task-14 由 20 调低）。
#: 语义 = 累计 N 轮到期才抽一次；1 = 贴近 BandoriPet 原版「每轮实时抽」。
DEFAULT_EVERY = 5

#: ``meta`` 表里「累计待抽取轮数」的键前缀（**零 schema 迁移**，复用通用 KV；按角色×用户分开计数）。
#: 例：``memory.extract_pending.mashiro.__default__``
PENDING_META_KEY = "memory.extract_pending.%s.%s"

#: ``meta`` 表里「上次**成功**抽取到的最后一条 message id」的键前缀（task-24 会话结束补抽用）。
#: 补抽只取 ``id > 该水位`` 的新消息；成功抽取（主触发或补抽）后前移（只增不减）。
LAST_EXTRACTED_META_KEY = "memory.extract_last_msg.%s.%s"

#: 会话结束补抽的默认上限（与 ``shared.config`` 的 ``memory.session_catchup_*`` 一致）。
DEFAULT_CATCHUP_MAX_CHARS = 4000
DEFAULT_CATCHUP_MAX_TURNS = 20

#: 提炼提示词（中文，短 —— 长 prompt 本身就是成本）
EXTRACT_SYSTEM_PROMPT = (
    "你是桌宠「仓田真白」的长期记忆整理器。读用户这句话（她的回复只作上下文），"
    "判断哪些是**关于用户本人的稳定信息**值得长期记住。\n"
    "只记：身份/称呼、稳定偏好与雷区、长期生活事实（家人/宠物/作息/目标/健康）、"
    "与本角色有关的约定与称呼。\n"
    "不记：一次性的状态（今天天气、刚才在干什么、临时情绪）、纯任务请求、寒暄、"
    "关于角色自己的事、任何猜测或推断。\n"
    "判断标准：一周后还值得知道 → 记；否则跳过。\n"
    "已保存的记忆会给你，**不要重复**；如果新信息纠正了旧记忆，"
    "把纠正后的写进 memories，并把**旧记忆原文逐字**放进 outdated 以便删除。\n"
    "只输出 JSON，不要解释：\n"
    '{"memories":[{"scope":"user|relationship","kind":"profile|preference|relationship|note",'
    '"content":"不超过 40 字的陈述句","importance":1-100}],'
    '"outdated":["<旧的记忆原文>"],'
    '"relationship":{"affection_delta":-5~5,"trust_delta":-5~5,"familiarity_delta":0~3,'
    '"mood":"calm|happy|excited|soft|concerned|sad|hurt|annoyed|angry|shy|thoughtful|surprised|tired",'
    '"mood_intensity":0-100,"reason":"一句话"}}\n'
    "没有可记的就输出 {\"memories\":[],\"outdated\":[]}。"
)

_GREETING_RE = re.compile(r"^[\s，。！？、,.!?~～]*(在吗|在么|你好|您好|嗨|哈喽|hi|hello|早|晚安|早安|"
                          r"在不在|喂|嗯+|哦+|啊+|哈+)[\s，。！？、,.!?~～]*$", re.IGNORECASE)


def _normalize_key(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).strip().lower()


def build_catchup_transcript(
    rows: Sequence[Dict[str, Any]],
    *,
    max_chars: int = DEFAULT_CATCHUP_MAX_CHARS,
    max_turns: int = DEFAULT_CATCHUP_MAX_TURNS,
) -> str:
    """会话结束补抽（task-24）：把 messages 行合并成**一条** transcript。

    * 只取 user/assistant（``db.messages_after`` 已过滤）；空内容行跳过；
    * 上限：最多最近 ``max_turns`` 轮（一轮 = user+assistant 两条）且 ≤ ``max_chars`` 字；
      超限**从最早开始丢**（保留最近），单行仍超长时截断到尾部 ``max_chars``；
    * 返回 ``""`` = 没有可补抽内容（调用方据此 0 token 返回）。
    """
    try:
        turns = max(1, int(max_turns))
    except (TypeError, ValueError):
        turns = DEFAULT_CATCHUP_MAX_TURNS
    try:
        chars = max(1, int(max_chars))
    except (TypeError, ValueError):
        chars = DEFAULT_CATCHUP_MAX_CHARS
    lines: List[str] = []
    for row in rows or ():
        content = re.sub(r"\s+", " ", str(row.get("content") or "")).strip()
        if not content:
            continue
        speaker = "用户" if str(row.get("role")) == "user" else "她"
        lines.append("%s：%s" % (speaker, content))
    if not lines:
        return ""
    lines = lines[-turns * 2:]                       # 一轮 ≈ 2 条；只留最近 N 轮
    text = "\n".join(lines)
    while len(text) > chars and len(lines) > 1:      # 超字数从最早的行开始丢
        lines.pop(0)
        text = "\n".join(lines)
    return text[-chars:] if len(text) > chars else text


def _json_object(text: str) -> Dict[str, Any]:
    """模型偶尔会包 ```json 或前后加话，逐个大括号试解析。"""
    source = str(text or "").strip()
    if not source:
        return {}
    fence = re.search(r"```(?:json)?\s*(.+?)```", source, re.DOTALL)
    if fence:
        source = fence.group(1).strip()
    try:
        data = json.loads(source)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", source):
        try:
            candidate, _end = decoder.raw_decode(source[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            return candidate
    return {}


def _bounded(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def parse_response(text: str) -> Dict[str, Any]:
    """解析成 ``{"memories": [...], "outdated": [...], "relationship": {...}}``。"""
    data = _json_object(text)
    memories: List[Dict[str, Any]] = []
    seen = set()
    for item in data.get("memories") or ():
        if not isinstance(item, dict):
            continue
        content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if len(content) < 2 or _normalize_key(content) in seen:
            continue
        seen.add(_normalize_key(content))
        scope = str(item.get("scope") or "").strip().lower()
        kind = str(item.get("kind") or "note").strip().lower()
        if kind not in relationship.MEMORY_KIND_LABELS:
            kind = "note"
        if scope not in ("user", "relationship"):
            scope = "user" if kind in ("profile", "preference") else "relationship"
        memories.append({
            "scope": scope,
            "kind": kind,
            "content": content[:180],
            "importance": _bounded(item.get("importance"), 1, 100, 60),
        })
        if len(memories) >= MAX_MEMORIES_PER_CALL:
            break

    outdated: List[str] = []
    for item in data.get("outdated") or ():
        if isinstance(item, dict):
            item = item.get("content") or ""
        content = re.sub(r"\s+", " ", str(item or "")).strip()
        if content:
            outdated.append(content[:180])

    rel_raw = data.get("relationship")
    rel: Dict[str, Any] = {}
    if isinstance(rel_raw, dict):
        mood = str(rel_raw.get("mood") or "").strip().lower()
        rel = {
            "affection_delta": _bounded(rel_raw.get("affection_delta"), -5, 5, 0),
            "trust_delta": _bounded(rel_raw.get("trust_delta"), -5, 5, 0),
            "familiarity_delta": _bounded(rel_raw.get("familiarity_delta"), 0, 3, 1),
            "mood": mood if mood in relationship.MOOD_LABELS else "",
            "mood_intensity": _bounded(rel_raw.get("mood_intensity"), 0, 100, 30),
            "reason": str(rel_raw.get("reason") or "模型互动分析")[:120],
        }
    return {"memories": memories, "outdated": outdated, "relationship": rel}


class MemoryExtractor:
    """一次抽取 = 一次 aux 生成。**不要放在回合主路径上**（会把回复拖慢十几秒）。"""

    def __init__(
        self,
        client: Any,
        db: Any,
        cfg: Any = None,
        *,
        user_key: str = "__default__",
        user_name: str = "用户",
    ) -> None:
        self.client = client
        self.db = db
        self.cfg = cfg
        self.user_key = user_key
        self.user_name = user_name

    # -- 开关与闸门（0 token）----------------------------------------------
    def enabled(self) -> bool:
        if self.cfg is None:
            return True
        if not bool(self.cfg.get("memory.enabled", True)):
            return False
        return bool(self.cfg.get("memory.extract_enabled", True))

    def every(self) -> int:
        if self.cfg is None:
            return 1
        return max(1, int(self.cfg.get("memory.extract_after_turns", DEFAULT_EVERY) or DEFAULT_EVERY))

    # -- 0 token 内容闸门（纯本地，不碰模型）--------------------------------
    def _gate(self, user_text: str) -> Tuple[bool, str]:
        """内容闸门：太短 / 纯招呼 → 不值得花 token 提炼。返回 (值不值得, 原因)。"""
        text = re.sub(r"\s+", " ", str(user_text or "")).strip()
        if len(text) < MIN_CHARS:
            return False, "too_short"
        if _GREETING_RE.match(text):
            return False, "greeting"
        return True, "due"

    def should_run(self, user_text: str, turn_index: int = 1) -> Tuple[bool, str]:
        """纯本地判断（0 token）：返回 (要不要提炼, 原因)。

        **旧的进程内 ``turn_index`` 闸门**，保留给单测/兼容（``turn_index % every == 0``）。
        正式回合路径用 :meth:`note_turn`：它把「累计待抽取轮数」持久化到 ``meta``，跨会话累计，
        不再出现「每次会话都不到 N 轮 → 永远不提炼」的空窗（S4m task-8 / task-14 默认 N=5）。
        """
        if not self.enabled():
            return False, "memory_disabled"
        ok, why = self._gate(user_text)
        if not ok:
            return False, why
        if self.every() > 1 and turn_index % self.every() != 0:
            return False, "not_due"
        return True, "due"

    # -- 持久化抽取水位（meta kv；S4m task-8，零 schema 迁移）----------------
    def pending_key(self, character: str) -> str:
        """该角色×用户的水位 meta 键（``meta`` 是通用 KV 表，不需要加列/迁移）。"""
        return PENDING_META_KEY % (str(character or "mashiro"),
                                   str(self.user_key or "__default__"))

    def pending(self, character: str) -> int:
        """「已累计、尚未触发抽取」的轮数；**持久化**，进程重启/跨会话都不丢。"""
        try:
            return max(0, int(self.db.meta_get(self.pending_key(character), "0") or 0))
        except (TypeError, ValueError):
            log.warning("记忆抽取水位读取失败（按 0 处理）：character=%r", character)
            return 0

    def _set_pending(self, character: str, value: int) -> int:
        value = max(0, int(value))
        try:
            self.db.meta_set(self.pending_key(character), str(value))
        except Exception as exc:                     # noqa: BLE001 —— 水位写失败不许影响对话
            log.warning("记忆抽取水位写入失败（忽略，本轮照常判断）：%s", exc)
        return value

    def reset_pending(self, character: str) -> int:
        """把水位归零（切角色/手动清空/排障用；正常触发由 :meth:`note_turn` 前移）。"""
        return self._set_pending(character, 0)

    def note_turn(self, character: str, user_text: str) -> Tuple[bool, str]:
        """回合收尾调用（**0 token**）：持久化累计轮数，判断这次要不要真的提炼。

        语义（保留 ``memory.extract_after_turns`` 的配置含义）：
        * 记忆功能开启时，每来一轮就把「累计待抽取轮数」+1 写进 ``meta`` → **跨会话累计**；
        * 累计 >= N 且**内容闸门通过** → 扣掉 N（前移/归零）并返回 ``(True, "due")``；
        * 内容闸门不通过（太短/纯招呼）→ 返回 ``False`` 且**保留水位**：短会话/寒暄不会把
          水位耗掉，等真正有内容的一轮再提炼（避免饿死；也保证闸门期间 0 token）；
        * N <= 1（每轮都提炼的旧配置）→ **不写 meta**，行为与旧实现逐字一致、零额外写。
        """
        if not self.enabled():
            return False, "memory_disabled"
        every = self.every()
        ok, why = self._gate(user_text)
        if every <= 1:
            return (True, "due") if ok else (False, why)
        # 先累计（旧值 +1），再按分支**一次写回**（每轮最多一次 meta commit）：
        #   未到期 / 到期但闸门不过 → 写回累计值（水位保留）；到期且闸门通过 → 写回 累计-N（前移）。
        # 太短/招呼也算「待抽取轮数」，否则短会话永远攒不够 N 轮（本次要修的就是这个）。
        total = self.pending(character) + 1
        if total < every:
            self._set_pending(character, total)
            log.debug("记忆抽取水位：%d/%d（未到，不调模型）", total, every)
            return False, "not_due"
        if not ok:
            self._set_pending(character, total)
            # 已到期但内容不值得提炼：**水位保留**，下一轮真正有信号时再触发。
            log.debug("记忆抽取已到期（%d/%d）但闸门未过：%s（水位保留）", total, every, why)
            return False, why
        left = self._set_pending(character, total - every)
        log.info("记忆抽取已到期：累计 %d/%d 轮 → 触发一次（水位前移到 %d）", total, every, left)
        return True, "due"

    # -- 成功抽取水位（task-24 会话结束补抽用；meta kv，零 schema 迁移）-----
    def last_extracted_message_id(self, character: str) -> int:
        """「上次**成功**抽取到的最后一条用户消息 id」；0 = 还没有成功抽取过。"""
        meta_key = LAST_EXTRACTED_META_KEY % (str(character or "mashiro"),
                                              str(self.user_key or "__default__"))
        try:
            return max(0, int(self.db.meta_get(meta_key, "0") or 0))
        except (TypeError, ValueError):
            log.warning("上次抽取水位读取失败（按 0 处理）：character=%r", character)
            return 0

    def mark_extracted(self, character: str, message_id: Optional[int]) -> int:
        """成功抽取后前移水位（**只增不减**）；``message_id`` 空则不动。返回新水位。"""
        current = self.last_extracted_message_id(character)
        try:
            target = int(message_id or 0)
        except (TypeError, ValueError):
            target = 0
        if target > current:
            meta_key = LAST_EXTRACTED_META_KEY % (str(character or "mashiro"),
                                                  str(self.user_key or "__default__"))
            try:
                self.db.meta_set(meta_key, str(target))
                log.debug("抽取水位前移：%d → %d（character=%r）", current, target, character)
                return target
            except Exception as exc:                 # noqa: BLE001 —— 水位写失败不影响对话
                log.warning("抽取水位写入失败（忽略）：%s", exc)
        return current

    # -- 装配 ---------------------------------------------------------------
    def build_messages(
        self,
        character: str,
        user_text: str,
        assistant_text: str = "",
        *,
        display_name: str = "",
    ) -> List[Dict[str, str]]:
        key = self.user_key
        existing: Sequence[Dict[str, Any]] = self.db.list_memories(character, key, limit=12)
        globals_ = self.db.list_memories("__global__", key, limit=12)
        lines_global = relationship.memory_lines(globals_) or ["（无）"]
        lines_local = relationship.memory_lines(existing) or ["（无）"]
        payload = (
            "当前角色：%s\n\n跨角色用户档案：\n%s\n\n与当前角色相关的记忆：\n%s\n\n用户最新消息：\n%s"
            % (display_name or character, "\n".join(lines_global), "\n".join(lines_local), str(user_text).strip())
        )
        reply = str(assistant_text or "").strip()
        if reply:
            payload += "\n\n她的回复（只用于判断语境，不要抽取她的事实）：\n" + reply[:600]
        return [
            {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": payload},
        ]

    # -- 主流程 -------------------------------------------------------------
    def run(
        self,
        character: str,
        user_text: str,
        assistant_text: str = "",
        *,
        source_message_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """同步跑一次（调用方用 ``asyncio.to_thread`` 包出去，别堵事件循环）。

        ``source_message_id`` = **触发这条记忆的用户消息 id**（P1-7a：``turn.py`` 传
        ``trigger_id``，不是回复 id）；成功抽取后前移补抽水位。
        """
        result: Dict[str, Any] = {"called": False, "added": 0, "deleted": 0, "error": "", "reason": ""}
        if self.client is None:
            result["reason"] = "no_model"
            self._fallback(character, user_text, result)
            return result
        messages = self.build_messages(character, user_text, assistant_text)
        result["called"] = True
        try:
            reply = self.client.complete(messages, thinking=False, max_tokens=700)
        except Exception as exc:                     # noqa: BLE001
            result["error"] = str(exc)
            log.warning("记忆提炼失败（不影响对话）：%s", exc)
            self._fallback(character, user_text, result)
            return result
        accounting.record(self._db_file(), "extract", getattr(reply, "usage", {}) or {})
        parsed = parse_response(getattr(reply, "text", "") or "")
        result.update(self.apply(character, parsed, source_message_id=source_message_id))
        # task-24：成功抽取后前移「上次成功抽取水位」（会话结束补抽只抽水位之后的新消息）。
        self.mark_extracted(character, source_message_id)
        return result

    async def run_async(
        self,
        character: str,
        user_text: str,
        assistant_text: str = "",
        *,
        source_message_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self.run, character, user_text, assistant_text, source_message_id=source_message_id
        )

    # -- 会话结束补抽（task-24：三信号兜底；一次 aux、只抽新消息）------------
    def build_catchup_messages(
        self,
        character: str,
        transcript: str,
        *,
        display_name: str = "",
    ) -> List[Dict[str, str]]:
        """补抽 prompt：与常规抽取同一 system 提示词 + 一条 transcript（多轮合并）。"""
        key = self.user_key
        existing: Sequence[Dict[str, Any]] = self.db.list_memories(character, key, limit=12)
        globals_ = self.db.list_memories("__global__", key, limit=12)
        lines_global = relationship.memory_lines(globals_) or ["（无）"]
        lines_local = relationship.memory_lines(existing) or ["（无）"]
        payload = (
            "当前角色：%s\n\n跨角色用户档案：\n%s\n\n与当前角色相关的记忆：\n%s\n\n"
            "【会话结束补抽】以下是上次提炼之后的新对话（按时间顺序，可能是多轮）：\n%s\n\n"
            "只提炼**关于用户本人的稳定信息**（身份/称呼、稳定偏好与雷区、长期生活事实、"
            "与本角色有关的约定）；一次性状态/任务请求/寒暄/关于角色自己的事/猜测都不要记；"
            "已有记忆不要重复；如果新信息纠正了旧记忆，把纠正后的写进 memories，"
            "并把**旧记忆原文逐字**放进 outdated。只输出 JSON。"
            % (display_name or character, "\n".join(lines_global), "\n".join(lines_local),
               str(transcript or "").strip())
        )
        return [
            {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": payload},
        ]

    def run_catchup(
        self,
        character: str,
        transcript: str,
        *,
        source_message_id: Optional[int] = None,
        display_name: str = "",
    ) -> Dict[str, Any]:
        """同步跑一次**会话结束补抽**（调用方用 ``asyncio.to_thread`` 包出去）。

        * 无 transcript / 无模型 / 记忆关闭 → 0 token 直接返回（``called=False``）；
        * 成功 → apply + 前移「上次成功抽取水位」到 ``source_message_id``（只增不减）。
        """
        result: Dict[str, Any] = {"called": False, "added": 0, "deleted": 0,
                                  "error": "", "reason": "catchup"}
        if not str(transcript or "").strip():
            result["reason"] = "empty"
            return result
        if not self.enabled():
            result["reason"] = "memory_disabled"
            return result
        if self.client is None:
            result["reason"] = "no_model"
            return result
        messages = self.build_catchup_messages(character, transcript, display_name=display_name)
        result["called"] = True
        try:
            reply = self.client.complete(messages, thinking=False, max_tokens=700)
        except Exception as exc:                     # noqa: BLE001
            result["error"] = str(exc)
            log.warning("会话补抽失败（不影响对话/关窗）：%s", exc)
            return result
        accounting.record(self._db_file(), "extract", getattr(reply, "usage", {}) or {})
        parsed = parse_response(getattr(reply, "text", "") or "")
        result.update(self.apply(character, parsed, source_message_id=source_message_id))
        self.mark_extracted(character, source_message_id)
        return result

    async def run_catchup_async(
        self,
        character: str,
        transcript: str,
        *,
        source_message_id: Optional[int] = None,
        display_name: str = "",
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self.run_catchup, character, transcript,
            source_message_id=source_message_id, display_name=display_name,
        )

    def apply(
        self,
        character: str,
        parsed: Dict[str, Any],
        *,
        source_message_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """落库一次抽取结果：outdated 删旧（带审计）+ memories 新增（过黑名单+带审计）+ 关系增量。

        * ``outdated``：按 content **全库**查（P0-5；旧实现只看 ``list_memories(limit=100)``，
          库上限 300 时低重要度旧句永远删不到），删除统一走
          :meth:`MemoryDB.delete_character_memory`（``source="extractor"``，审计落
          ``_data/memory-audit.jsonl``），不再用无审计的 ``delete_memory``。
        * ``memories``：复用 :func:`librarian.validate_memory_fields`（P1-7b，单一实现：
          长度/kind/scope/注入黑名单），被拒条目计入 ``rejected``、**不静默入库**；
          入库统一走 :meth:`MemoryDB.add_character_memory`（``source="extractor"``）落审计，
          重复内容计入 ``skipped``（不重复落库/不写多余审计）；``trim_memories`` 淘汰同步落
          ``op="trim"`` 审计。
        """
        key = self.user_key
        deleted = 0
        for line in parsed.get("outdated") or ():
            target = _normalize_key(line)
            if not target:
                continue
            owners = (character, "__global__")
            for owner in owners:
                ids = self.db.find_memory_ids_by_content(owner, key, line, limit=1)
                if not ids:
                    continue
                removed = self.db.delete_character_memory(
                    ids[0],
                    owner,
                    user_key=key,
                    source="extractor",
                    trace="extractor.outdated",
                    note="outdated：旧记忆被新信息取代（抽取器）",
                )
                if removed.get("ok"):
                    deleted += int(removed.get("deleted") or 0)

        # P1-7b：抽取和记忆库窗共用同一份校验（不重复实现黑名单/长度/枚举）。
        from .librarian import validate_memory_fields

        added = 0
        rejected = 0
        skipped = 0
        for item in parsed.get("memories") or ():
            scope = "global" if str(item.get("scope") or "").strip().lower() == "user" else "character"
            checked = validate_memory_fields(
                kind=item.get("kind") or "note",
                content=item.get("content") or "",
                importance=item.get("importance"),
                scope=scope,
            )
            if not checked.get("ok"):
                rejected += 1
                # 隐私纪律：只记校验原因（不含正文）；正常情况下面向调试。
                log.info("抽取记忆被校验拒绝：%s", "；".join(checked.get("errors") or [])[:160])
                continue
            values = checked["values"]
            kind_val = str(values.get("kind") or "note")
            content_val = str(values.get("content") or "")
            imp_val = int(values.get("importance") or 60)
            if hasattr(self.db, "add_character_memory"):
                res = self.db.add_character_memory(
                    character,
                    key,
                    kind=kind_val,
                    content=content_val,
                    importance=imp_val,
                    scope=scope,
                    source_message_id=source_message_id,
                    source="extractor",
                    trace="extractor.add",
                    note="长期记忆抽取新增",
                )
                if res.get("ok"):
                    added += 1
                else:
                    skipped += 1
                    log.debug("抽取记忆未入库（%s）：reason=%s", scope, res.get("error") or "unknown")
            else:
                owner = "__global__" if scope == "global" else character
                if self.db.add_memory(
                    owner,
                    key,
                    kind_val,
                    content_val,
                    imp_val,
                    source_message_id=source_message_id,
                ):
                    added += 1
                else:
                    skipped += 1

        rel = parsed.get("relationship") or {}
        if rel:
            self.db.apply_relationship_delta(
                character,
                key,
                affection_delta=int(rel.get("affection_delta") or 0),
                trust_delta=int(rel.get("trust_delta") or 0),
                familiarity_delta=int(rel.get("familiarity_delta") or 0),
                mood=str(rel.get("mood") or ""),
                mood_intensity=rel.get("mood_intensity"),
                reason=str(rel.get("reason") or "模型互动分析"),
                event_type="chat_model",
            )

        cap = 300
        if self.cfg is not None:
            cap = int(self.cfg.get("memory.max_memories", 300) or 300)
        self.db.trim_memories(character, key, keep=cap)
        self.db.trim_memories("__global__", key, keep=cap)
        return {"added": added, "deleted": deleted, "rejected": rejected, "skipped": skipped}

    # -- 兜底 ---------------------------------------------------------------
    def _fallback(self, character: str, user_text: str, result: Dict[str, Any]) -> None:
        """没有模型也要让关系会动（纯规则，0 token）。"""
        try:
            deltas = relationship.analyze_interaction(user_text)
            self.db.apply_relationship_delta(
                character,
                self.user_key,
                affection_delta=int(deltas.get("affection_delta") or 0),
                trust_delta=int(deltas.get("trust_delta") or 0),
                familiarity_delta=int(deltas.get("familiarity_delta") or 0),
                mood=str(deltas.get("mood") or ""),
                mood_intensity=deltas.get("mood_intensity"),
                reason=str(deltas.get("reason") or "关键词规则"),
                event_type="interaction",
            )
            result["reason"] = result.get("reason") or "rule_fallback"
        except Exception as exc:                     # noqa: BLE001
            log.warning("规则兜底失败：%s", exc)

    def _db_file(self) -> str:
        return str(getattr(self.db, "path", "") or "")
