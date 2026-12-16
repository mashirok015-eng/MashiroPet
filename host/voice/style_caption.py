# -*- coding: utf-8 -*-
"""情绪 → Irodori V5 朗读风格（``style_caption``）映射。

词汇严格取自 Irodori-TTS v5 的训练口径（``USAGE_V5.md §5``）：
情绪词（12 个）/ 语气 / 语流 / 语速 / 音量 / 语调，不发明新词。

依据炼模型会话的审阅（``_data/tts-emotion-mapping-handoff/TRAINING-REVIEW.md``）：
* 情绪词之外，按**台词文本**补「语气 / 语流」：
  - 整句括号/引号包裹 → 心の中のつぶやき（放最前）
  - 句末是问号 → 語尾を上げて；句末是叹号 → 感嘆を込めて（放最后）
  - 只有真的结巴（えっと / か、… 这种）才加 口ごもりがちな，不固定绑在 shy/hurt 上
* 拼接顺序：``[心の中のつぶやき] + 情绪词 + [口ごもりがちな] + 语速 + 音量 + 语调 + [語尾を上げて|感嘆を込めて]``
* 校准情绪组合到训练集更常见的写法（excited 不再用「楽しげな」（=笑））。

调用链：``host/integrate.py::_speak_or_skip`` 从 brain 的 ``done["emotion"]`` 取情绪名与
``tts_rate``，把本回合台词传入 :func:`style_caption_for_emotion` → ``SpeakRequest.style_caption``
→ ``IrodoriV5Client.tts``。v5 后端下 ``speed`` 固定 1.0（语速交给 caption，避免叠乘）。
未知/空情绪回落到 ``tts.style_caption``（配置值），再回落到 :data:`DEFAULT_V5_STYLE`。
"""
from __future__ import annotations

import re

#: V5 默认推荐 caption（训练口径默认；也是 calm / 未知情绪的回落值）。
DEFAULT_V5_STYLE = "落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう"

#: 情绪 → (情绪词序列, 语速, 音量, 语调)。语调可为空串（不写该槽）。
#: 键与 host/brain/emotion.py::EMOTIONS 一致。
V5_STYLE_PARTS: dict[str, tuple[tuple[str, ...], str, str, str]] = {
    "happy": (("嬉しそうな",), "やや早口", "大きめの声", "抑揚ゆたか"),
    # 审阅：楽しげな=「笑」的用词，兴奋改用 happy 同款（训练集有原样组合）
    "excited": (("嬉しそうな",), "やや早口", "大きめの声", "抑揚ゆたか"),
    "soft": (("優しい",), "ゆっくりめ", "控えめな音量", "抑揚はふつう"),
    # 审阅：不再固定口ごもりがちな（口吃由文本判断）；语调取训练集常见写法
    "shy": (("照れた",), "ゆっくりめ", "控えめな音量", "抑揚ゆたか"),
    "angry": (("怒った",), "やや早口", "大きめの声", "抑揚ゆたか"),
    "annoyed": (("落ち着いた",), "ふつうの速さ", "中くらいの音量", "抑揚はひかえめ"),
    "sad": (("悲しげな",), "ゆっくりめ", "中くらいの音量", "抑揚はひかえめ"),
    # 审阅：口吃不固定绑在 hurt 上
    "hurt": (("悲しげな",), "ゆっくりめ", "控えめな音量", "抑揚はひかえめ"),
    "concerned": (("心配そうな",), "ふつうの速さ", "中くらいの音量", "抑揚はひかえめ"),
    "thoughtful": (("落ち着いた",), "ゆっくりめ", "控えめな音量", "抑揚はふつう"),
    "surprised": (("驚いた",), "ゆっくりめ", "控えめな音量", "抑揚ゆたか"),
    "tired": (("疲れた様子", "悲しげな"), "ゆっくりめ", "控えめな音量", ""),
    "calm": (("落ち着いた",), "ふつうの速さ", "中くらいの音量", "抑揚はふつう"),
}

#: V5 训练词汇（用于自证：映射出的 caption 的每个词都必须在这里）。
V5_STYLE_WORDS = frozenset({
    "落ち着いた", "嬉しそうな", "楽しげな", "驚いた", "心配そうな", "悲しげな",
    "怒った", "慌てた", "照れた", "優しい", "強い調子", "疲れた様子",
    "ゆっくりめ", "ふつうの速さ", "やや早口",
    "控えめな音量", "中くらいの音量", "大きめの声",
    "抑揚はひかえめ", "抑揚はふつう", "抑揚ゆたか",
    "語尾を上げて", "感嘆を込めて", "心の中のつぶやき", "囁き声", "口ごもりがちな",
})

#: 段落前缀（独白 / 耳语）；语流；句尾语气
MOOD_MONO = "心の中のつぶやき"
MOOD_WHISPER = "囁き声"
MOOD_Q = "語尾を上げて"
MOOD_EXCL = "感嘆を込めて"
MOOD_FLUENT = "口ごもりがちな"

#: 结巴/口吃的文本线索：单个假名或汉字后紧跟读点，或常见犹豫词。
_STUTTER_PAT = re.compile(r"(?:^|[。…！？!?\s])(?:[ぁ-ん]|[\u4e00-\u9fff])、")
_STUTTER_WORDS = ("えっと", "えーと", "うーん", "んー", "あの、", "その、", "那个、", "那、", "呃", "嗯、")


def _parts_caption(emotion: str) -> str:
    words, speed, volume, intonation = V5_STYLE_PARTS[emotion]
    items = [*words, speed, volume]
    if intonation:
        items.append(intonation)
    return "、".join(items)


#: brain 的 13 个情绪名 → V5 style_caption（不含按文本补的语气/语流；键与 EMOTIONS 一致）。
V5_STYLE_BY_EMOTION: dict[str, str] = {
    name: _parts_caption(name) for name in V5_STYLE_PARTS
}


def derive_delivery(text: str) -> dict[str, bool]:
    """从台词文本判断语气/语流：独白 / 疑问 / 感叹 / 结巴。"""
    t = str(text or "").strip()
    mono = bool(t) and (
        (t.startswith("（") and t.endswith("）"))
        or (t.startswith("「") and t.endswith("」"))
    )
    tail = t
    while tail and tail[-1] in "」』）)」】…":
        tail = tail[:-1]
    tail = tail.strip()
    question = tail.endswith("?") or tail.endswith("？")
    exclaim = (not question) and (tail.endswith("!") or tail.endswith("！"))
    stutter = any(w in t for w in _STUTTER_WORDS) or bool(_STUTTER_PAT.search(t))
    return {"mono": mono, "question": question, "exclaim": exclaim,
            "stutter": stutter}


def style_caption_for_emotion(
    emotion: str | None, fallback: str = "", text: str = "",
) -> str:
    """情绪名（+ 本回合台词）→ V5 style_caption。

    未知/空情绪用 ``fallback``，再空则用默认；未知情绪不叠加文本语气标签。
    已知情绪按训练顺序拼接：独白 + 情绪词 + 口吃 + 语速 + 音量 + 语调 + 疑问/感叹。
    """
    key = str(emotion or "").strip().lower()
    parts = V5_STYLE_PARTS.get(key)
    if parts is None:
        text_fallback = str(fallback or "").strip()
        return text_fallback or DEFAULT_V5_STYLE
    words, speed, volume, intonation = parts
    delivery = derive_delivery(text)
    items: list[str] = []
    if delivery["mono"]:
        items.append(MOOD_MONO)
    items.extend(words)
    if delivery["stutter"]:
        items.append(MOOD_FLUENT)
    items.extend([speed, volume])
    if intonation:
        items.append(intonation)
    if delivery["question"]:
        items.append(MOOD_Q)
    elif delivery["exclaim"]:
        items.append(MOOD_EXCL)
    return "、".join(items)
