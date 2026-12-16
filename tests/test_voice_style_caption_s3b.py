# -*- coding: utf-8 -*-
"""情绪 + 台词文本 → Irodori V5 style_caption 映射自证（离线）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.brain.emotion import EMOTIONS  # noqa: E402
from host.voice import style_caption as sc  # noqa: E402


def main() -> int:
    assert set(sc.V5_STYLE_BY_EMOTION) == set(EMOTIONS), (
        set(sc.V5_STYLE_BY_EMOTION) ^ set(EMOTIONS))
    for emotion, caption in sc.V5_STYLE_BY_EMOTION.items():
        words = [w for w in caption.split("、") if w]
        assert words, (emotion, caption)
        bad = [w for w in words if w not in sc.V5_STYLE_WORDS]
        assert not bad, (emotion, caption, bad)

    assert sc.style_caption_for_emotion("happy") == sc.V5_STYLE_BY_EMOTION["happy"]
    assert sc.style_caption_for_emotion("HAPPY") == sc.V5_STYLE_BY_EMOTION["happy"]
    assert sc.style_caption_for_emotion("calm") == sc.DEFAULT_V5_STYLE
    assert sc.style_caption_for_emotion("") == sc.DEFAULT_V5_STYLE
    assert sc.style_caption_for_emotion("nope") == sc.DEFAULT_V5_STYLE
    assert sc.style_caption_for_emotion("nope", "マイスタイル") == "マイスタイル"
    assert sc.style_caption_for_emotion("happy", "マイスタイル") == sc.V5_STYLE_BY_EMOTION["happy"]

    # 关键情绪必须不是默认的「落ち着いた」平淡风格
    for emotion in ("happy", "excited", "surprised", "shy", "sad"):
        assert sc.style_caption_for_emotion(emotion) != sc.DEFAULT_V5_STYLE, emotion

    # ---- 审阅意见：按文本补语气/语流 ----
    # excited 不再用「楽しげな」（=笑），与 happy 同款
    assert "楽しげな" not in sc.style_caption_for_emotion("excited")
    # 不再把口吃固定绑在 shy/hurt 上
    assert "口ごもりがちな" not in sc.style_caption_for_emotion("shy")
    assert "口ごもりがちな" not in sc.style_caption_for_emotion("hurt")
    assert "口ごもりがちな" in sc.style_caption_for_emotion("shy", text="えっと、あの……")

    q = sc.style_caption_for_emotion("happy", text="これでいいの？")
    assert q.endswith("、語尾を上げて"), q
    e = sc.style_caption_for_emotion("happy", text="すごい！")
    assert e.endswith("、感嘆を込めて"), e
    mono = sc.style_caption_for_emotion("calm", text="（……ちょっと考えてみる）")
    assert mono.startswith("心の中のつぶやき、"), mono
    # 中文台词也适用（问号/叹号/括号/结巴）
    assert sc.style_caption_for_emotion("happy", text="这样可以吗？").endswith("語尾を上げて")
    assert sc.style_caption_for_emotion("happy", text="太好了！").endswith("感嘆を込めて")
    assert sc.style_caption_for_emotion("happy", text="那、那个……").find("口ごもりがちな") > 0
    # 训练顺序：独白在最前，疑问/感叹在最后
    both = sc.style_caption_for_emotion("happy", text="（真的吗？）")
    assert both.startswith("心の中のつぶやき、") and "口ごもりがちな" not in both, both

    # 所有输出词都必须在训练词表内
    for emo in sc.V5_STYLE_PARTS:
        for txt in ("", "えっと、あの……", "これでいいの？", "すごい！", "（……）"):
            cap = sc.style_caption_for_emotion(emo, text=txt)
            bad = [w for w in cap.split("、") if w not in sc.V5_STYLE_WORDS]
            assert not bad, (emo, txt, cap, bad)

    print(f"style caption tests: ALL PASS（{len(sc.V5_STYLE_PARTS)} 情绪 + 文本语气/语流）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
