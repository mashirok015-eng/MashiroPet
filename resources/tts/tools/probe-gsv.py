# -*- coding: utf-8 -*-
"""GSV 自检：探活 → 载权重 → 合成一句日语 → 存 wav → 报延迟。

用法：
    python probe-gsv.py                      # 用默认参考音频，合成「あ、あの…」
    python probe-gsv.py --text "えっ…！？"   # 换文本
    python probe-gsv.py --ref <路径> --prompt-text <参考文本>   # 换参考音频

退出码：0 成功；1 服务没起；2 合成失败。
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:9880"
DEFAULT_REF = r"D:\语音模型\GPT-SoVITS v2 pro plus\morfonica\倉田真白\なんだか、のど自慢大会のステージは、普段のライブで歌う時と会場の雰囲気が全然違ったっていうか…….mp3"
DEFAULT_PROMPT = "なんだか、のど自慢大会のステージは、普段のライブで歌う時と会場の雰囲気が全然違ったっていうか……"
GPT_WEIGHTS = r"D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\GPT_weights_v2ProPlus\モニカ_倉田真白_v2pp.ckpt"
SOVITS_WEIGHTS = r"D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50\SoVITS_weights_v2ProPlus\モニカ_倉田真白_v2pp.pth"


def get(path, timeout=120):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as resp:
        return resp.read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="あ、あの……わたし、ましろ、です……")
    ap.add_argument("--ref", default=DEFAULT_REF)
    ap.add_argument("--prompt-text", default=DEFAULT_PROMPT)
    ap.add_argument("--out", default="probe.wav")
    ap.add_argument("--skip-weights", action="store_true", help="不重新载权重（已在跑时用）")
    args = ap.parse_args()

    # 1) 探活
    t0 = time.time()
    try:
        body = get("/control?command=nothing", timeout=5)
    except Exception:
        try:
            body = get("/", timeout=5)
        except Exception as exc:
            print("✗ 服务没起（%s）——先跑 tools\\start-gsv.cmd" % str(exc)[:80])
            return 1
    print("✓ 服务在 %s（%.2f s）" % (BASE, time.time() - t0))

    # 2) 载权重
    if not args.skip_weights:
        for label, endpoint, path in (
            ("GPT", "/set_gpt_weights", GPT_WEIGHTS),
            ("SoVITS", "/set_sovits_weights", SOVITS_WEIGHTS),
        ):
            if not Path(path).exists():
                print("⚠ 权重不存在，跳过：%s" % path)
                continue
            url = endpoint + "?weights_path=" + urllib.parse.quote(path)
            t1 = time.time()
            try:
                out = get(url, timeout=300)
                print("✓ %s 权重已载（%.1f s）：%s" % (label, time.time() - t1, out[:80].decode("utf-8", "replace")))
            except Exception as exc:
                print("✗ %s 权重加载失败：%s" % (label, str(exc)[:120]))
                return 2

    # 3) 合成
    payload = {
        "text": args.text,
        "text_lang": "ja",
        "ref_audio_path": args.ref,
        "prompt_text": args.prompt_text,
        "prompt_lang": "ja",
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
        "parallel_infer": True,
        "repetition_penalty": 1.35,
        "media_type": "wav",
    }
    req = urllib.request.Request(
        BASE + "/tts",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t2 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            audio = resp.read()
            ctype = resp.headers.get("Content-Type", "")
    except Exception as exc:
        print("✗ 合成失败：%s" % str(exc)[:200])
        return 2

    took = time.time() - t2
    if not audio or not (ctype.startswith("audio") or audio[:4] == b"RIFF"):
        print("✗ 返回的不是音频（ctype=%s，%d 字节）：%s" % (ctype, len(audio), audio[:120].decode("utf-8", "replace")))
        return 2

    out = Path(args.out)
    out.write_bytes(audio)
    print("✓ 合成成功：%s（%.1f KB，耗时 %.1f s）" % (out.name, len(audio) / 1024, took))
    print("  播放：start %s" % out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
