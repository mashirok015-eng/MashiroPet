"""输出后处理 + 输出侧护栏。

**不做 80 字硬截断**（S4 硬红线）。篇幅由人设的软上限与 ``max_tokens`` 管；
这里只负责把「不该出现的写法」清干净，让台词能直接上气泡、直接喂 TTS。

清什么（照参照 bot 的 ``_BRACKET_RE`` / ``_MARKUP_RE`` 扩一点）
--------------------------------------------------------------
* ``（动作）`` ``(动作)`` ``*动作*`` ``【旁白】``  —— 人设明令禁止的括号描写；
* markdown：``**粗体**``、```代码```、``# 标题``、行首列表、``[文字](链接)``；
* 句首前缀：``真白：`` / ``仓田真白:``（模型爱替自己报幕）；
* emoji 与装饰符号（TTS 念不出来，气泡里也显得乱）。

不清什么
--------
* 省略号 ``……`` —— 那是人设的辨识度（§10.6 双轨策略）。
  只把 **超长连缀** ``…………``/``………`` 收敛成 ``……``，不删省略号本身。
* 语气词（"呜""唔""诶""呐"）—— 保留。

**会收敛的（2026-11-17 用户实机反馈"结巴和口癖很严重"后加的）**
---------------------------------------------------------------
* 「开头音节重复」的结巴写法：``那、那个`` → ``那个``；``我、我`` → ``我``；
  ``嗯、嗯……`` → ``嗯……``；``呜呜、呜呜`` → ``呜呜``。
  人设里"紧张时偶发一次"是**内容层**的许可，而"每句都 X、X"是**形式层**的失控；
  这一层只收敛形式，不动人设、不动语气。
  为什么必须在输出层做：只改人设提示词不可靠（模型会照着人设表逐条模仿），
  而重复音节是**确定性可判**的，用正则收敛零误伤。
* 标点后的孤立填充句 —— ``。那个……`` / ``，那个…`` 连填充词带省略号整段去掉
  （2026-11-17 真机残留：分句后多出一个 2 字的「那个……」独立句 → 语音里一次卡顿）。
* 动作标签 —— 它们在此之前已被 :mod:`host.brain.actions` 抽走存进 ``actions``，
  这里再 strip 一次只是兜底（保证标签不会混进台词）。
* **尾部半截标签**（P0-1/G2）—— ``你好[smi`` 这种流式截断片段整段清掉（只清那个片段，
  前面的正常台词保留），否则会漏进气泡与 TTS。
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional

from .actions import ACTION_PATTERN, strip_action_tags

#: 括号/星号/方括号里的「描写」；限制长度，避免把正常的一整句括号里的话吃掉
BRACKET_RE = re.compile(
    r"[（(][^（）()]{0,60}[）)]"
    r"|\*[^*\n]{0,40}\*"
    r"|【[^【】]{1,20}】"
)

_MARKUP_RES = (
    re.compile(r"```[a-zA-Z0-9_+.\-]*\s*\n?(.*?)```", re.DOTALL),   # 代码块 → 只留内容
    re.compile(r"`([^`\n]*)`"),                                    # 行内代码 → 只留内容
    re.compile(r"!\[[^\]]*\]\([^)]*\)"),                           # 图片
    re.compile(r"\[([^\]\n]+)\]\([^)]*\)"),                        # 链接 → 只留文字
    re.compile(r"\*\*([^*\n]+)\*\*"),
    re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)"),
    re.compile(r"__([^_\n]+)__"),
    re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*", re.MULTILINE),          # 标题
    re.compile(r"^[ \t]{0,3}[>＞][ \t]*", re.MULTILINE),           # 引用
    re.compile(r"^[ \t]{0,3}(?:[-*•·]|\d+[.)])[ \t]+", re.MULTILINE),   # 列表
)

#: 残留的方括号（模型给了中文标签 ``[微笑]`` 或编造标签时的样子）
SQUARE_RE = re.compile(r"\[[^\[\]\n]{1,24}\]")
#: **尾部未闭合标签片段**（P0-1/G2）：流在 ``"[smi"`` 处结束时，``flush`` 之前可能漏出
#: 半截标签；这里做最终台词的最后一道兜底。只认 ASCII 标签字符（与 actions 的标签字符集
#: 同源），所以普通正文里的 ``[世界`` 不会被吃掉；``[`` 后面是中文的也不动。
_TAIL_TAG_FRAGMENT_RE = re.compile(r"\[[A-Za-z0-9_.\-]*[ \t\r\n]*$")
_INVALID_TAG_TOKEN_RE = re.compile(r"^[^\s]{1,24}$")


def find_invalid_brackets(text: str) -> List[str]:
    """找出「模型想当动作标签、但不是合法标签」的方括号内容（用于降级兜底）。

    合法标签（纯 ASCII + ``_.-``）已经被 :mod:`host.brain.actions` 抽走，
    所以这里剩下的都是中文标签或编造标签 —— 它们必须在台词里清掉。
    """
    out: List[str] = []
    for token in SQUARE_RE.findall(str(text or "")):
        inner = token[1:-1].strip()
        if not inner or not _INVALID_TAG_TOKEN_RE.match(inner):
            continue
        from .actions import _TOKEN_PATTERN  # 纯 ASCII 的是合法标签，归 actions 管
        if _TOKEN_PATTERN.match(inner):
            continue
        if inner not in out:
            out.append(inner)
    return out


#: 提示词泄漏（模型把幕后机制说出来 = 破戏）
LEAK_RE = re.compile(
    r"(输出铁律|系统提示|系统指令|提示词|设定文件|人设文件|prompt|system prompt|"
    r"我是在扮演|作为一个?AI|语言模型|模型不知道)",
    re.IGNORECASE,
)

_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"      # 表情/手势/食物…
    "\U00002600-\U000027BF"      # 杂项符号 + dingbats
    "\U00002B00-\U00002BFF"      # 星星箭头
    "\U0000FE00-\U0000FE0F"      # variation selector
    "\U0000200D"                 # ZWJ
    "\U00002028\U00002029\U0000203C\U00002049"  # 分行符/双叹号
    "\U00003030\U0000303D\U000030FB\U00003297\U00003299"
    "]+"
)

_WS_RE = re.compile(r"[ \t\u3000]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([，。！？；：、…—）」』])")

#: 结巴收敛（2026-11-17 用户实机反馈"结巴严重"）：
#: ``那、那个`` -> ``那个``；``我、我`` -> ``我``；``呜呜、呜呜`` -> ``呜呜``。
#: 只压「X、X」这种**紧邻重复**，不碰正常的顿号并列（``水、食物``）。
_STUTTER_1_RE = re.compile(r"([\u4e00-\u9fff])、(?=\1)")
_STUTTER_2_RE = re.compile(r"([\u4e00-\u9fff]{2,3})、(?=\1)")
#: 超长省略号连缀收敛成两个（保留人设的"……"，只去刷屏）
_ELLIPSIS_RUN_RE = re.compile(r"[…]{3,}")
#: 省略号切分（用于总量限制）
_ELLIPSIS_SPLIT_RE = re.compile(r"……|…")
#: 句首纯填充词（"那个……""呃、"）直接去掉：
#: 不只是文风问题——分句后"那个……"只有 2 字，会被 policy 当短句整句跳过，
#: 听感上就是一次卡顿/结巴（2026-11-17 真模型实测确实这么开头）。
#: 注意：**「诶」「欸」不算填充词**（它们是正常感叹），只收 那个/呃/唔/嘛/内个。
_LEADING_FILLER_RE = re.compile(r"^(?:(?:那个|呃|唔|嘛|内个)[…、，,\s]*)+")
#: 句中孤立填充（"，那个，" / "。呃，"）→ 去掉填充、保留前面的标点
_INLINE_FILLER_RE = re.compile(r"(?<=[，,。；;])\s*(?:那个|呃|唔)\s*[，,、]")
#: 填充词后跟**省略号/句末**（旧规则管不到的独立句，2026-11-17 真机残留）：
#: 真机回复分句后出现 ``['你，晚上好。', '那个……', '上课上到这么晚，一定很累吧？']``，
#: ``_LEADING_FILLER_RE`` 只去**串首**、``_INLINE_FILLER_RE`` 只认「填充词+逗号」，
#: 于是「。那个……」这种标点后独立句整句漏过去（2 字短句还会被语音 policy 跳过 → 一次卡顿）。
#: 这里把**标点后的填充词连同它带的省略号/逗号/句末**整段删掉（保留前面的标点）：
#: ``你，晚上好。那个……`` → ``你，晚上好。``。
#: **「诶」「欸」不算填充词**（正常感叹），不在表里。
_FILLER_ELLIPSIS_RE = re.compile(
    r"(?<=[，,。；;！？!?])\s*(?:那个|内个|呃|唔)\s*(?:[…]{1,3}|[、，,]|$)"
)


def _collapse_stutter(text: str) -> str:
    """把结巴式的「X、X…」重复压成一次。幂等。

    注意：要**去掉前一个字 + 顿号、保留后面那个**（``那、那个`` → ``那个``），
    所以替换成空串而不是 ``\\1``（写成 ``\\1`` 会得到 ``那那个``）。
    """
    out = text
    for _ in range(3):
        before = out
        out = _STUTTER_2_RE.sub("", out)
        out = _STUTTER_1_RE.sub("", out)
        if out == before:
            break
    return out


def _cap_ellipsis(text: str, limit: int = 1) -> str:
    """省略号**总量限制**：全句最多留 ``limit`` 个「……」，其余删掉并修标点。

    2026-11-17 用户："省略号尽量少用，能正常说话就好"。
    人设里已经写了"克制"，但模型仍会一句一个「……」；这里是确定性的最后一道。
    只在**超出**时才动手：``limit=1`` 时"嗯……我在。"原样保留。
    """
    if not text:
        return text
    parts = _ELLIPSIS_SPLIT_RE.split(text)
    if len(parts) - 1 <= limit:
        return text
    out = text
    seen = 0

    def _repl(_m: "re.Match[str]") -> str:
        nonlocal seen
        seen += 1
        return "" if seen > limit else "……"

    out = _ELLIPSIS_SPLIT_RE.sub(_repl, out)
    # 删掉省略号后可能留下「。，」「，。」这类叠标点
    out = re.sub(r"[，,]\s*[，,]", "，", out)
    out = re.sub(r"[。！？；]\s*[，,]", lambda m: m.group(0)[0], out)
    out = re.sub(r"[，,]\s*[。！？；]", lambda m: m.group(0)[-1], out)
    # 句首/句尾光秃秃的省略号去掉（"……我在。" → "我在。"）
    out = re.sub(r"^[\s……]+", "", out)
    return out



def _strip_speaker_prefix(text: str, names: Iterable[str]) -> str:
    """去掉句首「真白：」这类替自己报幕。只处理第一行，且只认配置/人设给的称呼。"""
    lines = text.split("\n")
    if not lines:
        return text
    head = lines[0].lstrip()
    for name in names:
        key = str(name or "").strip()
        if not key:
            continue
        for sep in ("：", ":"):
            prefix = key + sep
            if head.startswith(prefix):
                lines[0] = head[len(prefix):].lstrip()
                return "\n".join(lines)
    m = re.match(r"^[\u4e00-\u9fffA-Za-z]{2,6}[：:]", head)
    if m:
        lines[0] = head[m.end():].lstrip()
    return "\n".join(lines)


def clean_reply(text: str, *, names: Iterable[str] = ()) -> str:
    """清理台词。幂等：对已经干净的文本再跑一次不改变结果。"""
    out = str(text or "")
    out = out.replace("[DONE]", "")
    out = strip_action_tags(out)                 # 兜底：标签不该走到这里
    out = SQUARE_RE.sub("", out)                 # 中文/编造标签：整块清掉（降级动作由 turn 负责）
    out = BRACKET_RE.sub("", out)                # （动作）(动作) *动作* 【旁白】
    for pattern in _MARKUP_RES:
        out = pattern.sub(r"\1" if pattern.groups else "", out)
    out = _EMOJI_RE.sub("", out)
    out = _strip_speaker_prefix(out, names)
    out = _collapse_stutter(out)                  # 「那、那个」→「那个」（结巴收敛）
    out = _LEADING_FILLER_RE.sub("", out)         # 句首「那个……」→ 去掉（避免短句被跳过）
    out = _INLINE_FILLER_RE.sub("", out)          # 句中「。那个，」→「。」（保留前标点）
    out = _FILLER_ELLIPSIS_RE.sub("", out)        # 「。那个……」独立句整段去掉（真机残留）
    out = _ELLIPSIS_RUN_RE.sub("……", out)         # 「…………」→「……」
    out = _cap_ellipsis(out, 1)                    # 全句最多 1 个「……」（用户：尽量少用）
    out = re.sub(r"^[…\s]+", "", out)             # 句首光秃秃的省略号一律去掉
    out = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", out)
    out = _WS_RE.sub(" ", out)
    out = _MULTI_NL_RE.sub("\n\n", out)
    # P0-1/G2：尾部半截标签兜底（`你好[smi` → `你好`）。放最后，保证前面所有清理
    # （emoji/填充词/省略号）都做过之后仍然落网；正常文本不受影响。
    out = _TAIL_TAG_FRAGMENT_RE.sub("", out)
    return out.strip()


#: 流式阶段「下一片可能改写它」的尾巴 —— 聊天窗只追加，发出去就删不掉，所以先扣住。
#: 这些尾巴本身可能还不是最终形态：
#: * 半截填充词 ``那``/``内`` —— 下一片补成 ``那个``/``内个`` 后，会被
#:   ``_LEADING_FILLER_RE`` / ``_FILLER_ELLIPSIS_RE`` 整段删掉；
#: * 结尾孤立的 ``、``（只有前面是 ``那``/``内``/``那个``/``内个`` 时才连它们一起扣住）——
#:   下一片可能补成 ``X、X`` 结巴：``_collapse_stutter`` 会把已发的「X、」回改成「X」；
#:   普通 ``X、`` 留下的 X 与已发一致，只有填充词会再被句首/句末规则删光。
#: * 其它结尾孤立标点 —— 让下一片先和它重新组合，避免标点/填充词规则回改前缀。
_STREAM_HOLD_PUNCT_RE = re.compile(r"[，,。．.；;！？!?]$")
_STREAM_HOLD_STUTTER_RE = re.compile(r"(?:那个|内个|那|内)?、$")
_STREAM_HOLD_FILLER_RE = re.compile(r"[那内]$")


def _unclosed_open_index(text: str, open_ch: str, close_ch: str) -> int:
    """最外层未闭合起始符的位置（没有则 -1）。同一字符成对（``*``）按奇偶判断。"""
    if open_ch == close_ch:
        return text.rfind(open_ch) if text.count(open_ch) % 2 else -1
    stack: List[int] = []
    for index, char in enumerate(text):
        if char == open_ch:
            stack.append(index)
        elif char == close_ch and stack:
            stack.pop()
    return stack[0] if stack else -1


def _stream_hold_index(text: str, names: Iterable[str] = ()) -> int:
    """返回流式阶段「可以安全发出」的截断位置（不含）—— 尾巴先扣住等下一片。

    只扣会被后一片改写的最小尾巴，**不整段缓冲**：普通正文照旧逐片发出，
    被扣住的尾巴在下一片到达（或回合收尾补发）时再定。

    扣一段之后露出来的新尾巴要再判一次（``"那、那"``：先扣末尾的「那」，
    剩下的「那、」本身也还是会被结巴规则回改的形态），所以循环到稳定为止。
    """
    hold = len(text)
    for _ in range(8):
        before = hold
        head = text[:hold]
        for open_ch, close_ch in (("（", "）"), ("(", ")"), ("【", "】"),
                                  ("*", "*"), ("[", "]")):
            index = _unclosed_open_index(head, open_ch, close_ch)
            if index >= 0:
                hold = min(hold, index)
        tail = text[:hold].rstrip()
        if tail:
            for pattern in (_STREAM_HOLD_STUTTER_RE, _STREAM_HOLD_PUNCT_RE,
                            _STREAM_HOLD_FILLER_RE):
                match = pattern.search(tail)
                if match:
                    hold = min(hold, match.start())
            # 句首自报幕（``真白：``）还没到冒号时，名字前半截也扣住 ——
            # 下一片补上冒号后 ``_strip_speaker_prefix`` 会把这几个字整段删掉。
            for name in names:
                name = str(name or "").strip()
                if name and name.startswith(tail):
                    hold = min(hold, 0)
                    break
        if hold == before:
            break
    return hold


def stream_safe_clean(text: str, *, names: Iterable[str] = ()) -> str:
    """流式「可以安全发出去」的清理结果：扣住**没闭合的括号/星号**和**可能被改写的尾巴**。

    为什么需要：``clean_reply`` 会删掉 ``（小声）``，但如果流式时括号还没闭合，
    这段文本就不该先发出去 —— 聊天窗是追加渲染的，发出去就再也删不掉了。
    同理，``clean_reply`` 里还有几条会**回改已发前缀**的规则（句首/句末填充词、
    结巴收敛、自报幕前缀）：分片恰好切在这些规则的中间时（``"那"`` + ``"个……"``），
    旧实现会把「那」先发出去，下一片又把「那个……」整段删掉 → 前缀不再单调，
    ``turn.py`` 的 ``startswith`` 检查此后恒为 False（终稿正确、流式永久停发）。
    所以流式阶段规则是：「已闭合的括号清掉，没闭合/可能被改写的尾巴先扣着」。
    """
    name_list = [str(name) for name in names if str(name or "").strip()]
    out = strip_action_tags(str(text or ""))
    hold = _stream_hold_index(out, name_list)
    out = out[:hold]
    return clean_reply(out, names=name_list)


def clean_stream_text(text: str, *, names: Iterable[str] = ()) -> str:
    """流式中间态清理（不删括号的保守版）。一般用 :func:`stream_safe_clean`。"""
    out = strip_action_tags(str(text or ""))
    out = _EMOJI_RE.sub("", out)
    return out


def validate_reply(text: str, *, max_chars: int = 0) -> Optional[str]:
    """返回 None = 通过；否则返回原因（写进 turn_traces.error）。

    ``too_long`` 只**报告**不截断：任务卡明令不许 80 字硬截断，
    超长说明人设或 ``max_tokens`` 需要调，而不是把话剪成半句。
    """
    body = str(text or "").strip()
    if not body:
        return "empty"
    if LEAK_RE.search(body):
        return "prompt_leak"
    if BRACKET_RE.search(body):
        return "bracket_residue"
    if max_chars and max_chars > 0 and len(body) > max_chars:
        return "too_long"
    return None


def split_sentences(text: str) -> List[str]:
    """**仅用于日志/自证**的粗分句；真正的分句归 S3b 的 ``voice/splitter.py``。"""
    body = str(text or "").strip()
    if not body:
        return []
    parts = re.split(r"(?<=[。！？!?；;…])", body)
    return [p.strip() for p in parts if p.strip()]
