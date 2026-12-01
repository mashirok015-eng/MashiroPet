# -*- coding: utf-8 -*-
"""GSV 自检：探活 → 载权重 → 合成一句日语 → 存 wav → 报延迟。

默认从仓库的 ``resources/tts/voices.json`` 读当前音色（``default_voice``）：
API 地址、参考音频、prompt_text、双权重路径全部来自注册表，**脚本里不写死任何本机路径**；
需要临时换素材时用命令行参数覆盖。

用法：
    python probe-gsv.py                      # 用 voices.json 的默认音色，合成「あ、あの…」
    python probe-gsv.py --voice mashiro      # 指定音色
    python probe-gsv.py --text "えっ…！？"   # 换文本
    python probe-gsv.py --ref <路径> --prompt-text <参考文本>   # 换参考音频
    python probe-gsv.py --api-base http://127.0.0.1:9880
    python probe-gsv.py --skip-weights       # 服务已在跑、不重载权重

退出码：0 成功；1 服务没起；2 合成失败/配置缺失。
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

#: 本文件在 ``<root>/resources/tts/tools/probe-gsv.py`` → 仓库根 = parents[3]。
APP_ROOT = Path(__file__).resolve().parents[3]
VOICES_FILE = APP_ROOT / "resources" / "tts" / "voices.json"

#: 与 ``host/voice/gsv.py`` 的 ``TTS_PARAM_KEYS`` 同序；缺省字段补 None 让请求形状与客户端一致。
TTS_PARAM_KEYS = (
    "text", "text_lang", "ref_audio_path", "aux_ref_audio_paths", "prompt_text",
    "prompt_lang", "top_k", "top_p", "temperature", "text_split_method", "batch_size",
    "batch_threshold", "split_bucket", "speed_factor", "fragment_interval",
    "streaming_mode", "seed", "parallel_infer", "repetition_penalty", "media_type",
)


def resolve(path_like):
    """相对路径按仓库根解析；绝对路径原样返回。"""
    path = Path(str(path_like))
    return path if path.is_absolute() else (APP_ROOT / path)


def load_voice(voices_file=None, voice_id=None):
    """读 ``voices.json`` 并返回 ``(voice_id, entry)``；缺文件/缺音色给可读错误。"""
    path = resolve(voices_file or VOICES_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit("✗ 音色注册表不存在：%s" % path)
    except json.JSONDecodeError as exc:
        raise SystemExit("✗ 音色注册表不是合法 JSON：%s（%s）" % (path, exc))
    voices = data.get("voices") or {}
    if not isinstance(voices, dict) or not voices:
        raise SystemExit("✗ 音色注册表缺少 voices 段：%s" % path)
    chosen = voice_id or data.get("default_voice") or next(iter(voices))
    if chosen not in voices:
        raise SystemExit("✗ voices.json 里没有 voice_id=%r（有：%s）" % (chosen, sorted(voices)))
    return chosen, voices[chosen] or {}


def get(base, path, timeout=120):
    with urllib.request.urlopen(base + path, timeout=timeout) as resp:
        return resp.read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="あ、あの……わたし、ましろ、です……")
    ap.add_argument("--voices", default=None, help="音色注册表路径（默认 resources/tts/voices.json）")
    ap.add_argument("--voice", default=None, help="音色 id（默认 voices.json 的 default_voice）")
    ap.add_argument("--api-base", default=None, help="GSV 地址（默认取注册表的 api_base）")
    ap.add_argument("--ref", default=None, help="参考音频（默认取注册表的 ref_audio）")
    ap.add_argument("--prompt-text", default=None, help="参考音频对应文本（默认取注册表的 prompt_text）")
    ap.add_argument("--gpt-weights", default=None, help="GPT 权重（默认取注册表）")
    ap.add_argument("--sovits-weights", default=None, help="SoVITS 权重（默认取注册表）")
    ap.add_argument("--out", default="probe.wav")
    ap.add_argument("--skip-weights", action="store_true", help="不重新载权重（已在跑时用）")
    args = ap.parse_args()

    voice_id, voice = load_voice(args.voices, args.voice)
    base = str(args.api_base or voice.get("api_base") or "http://127.0.0.1:9880").rstrip("/")
    ref = resolve(args.ref or voice.get("ref_audio") or "")
    prompt_text = args.prompt_text if args.prompt_text is not None else str(voice.get("prompt_text") or "")
    gpt_weights = resolve(args.gpt_weights or voice.get("gpt_weights") or "")
    sovits_weights = resolve(args.sovits_weights or voice.get("sovits_weights") or "")
    params = dict(voice.get("params") or {})

    print("音色：%s（%s）" % (voice_id, voice.get("label") or voice_id))
    print("注册表：%s" % resolve(args.voices or VOICES_FILE))
    print("API：%s" % base)
    print("参考音频：%s" % ref)
    if not ref.is_file():
        print("✗ 参考音频不存在：%s（改 voices.json 的 ref_audio，不要改脚本）" % ref)
        return 2
    if not prompt_text.strip():
        print("⚠ prompt_text 为空（必须与参考音频逐字一致，否则会走音）")

    # 1) 探活
    t0 = time.time()
    try:
        body = get(base, "/control?command=nothing", timeout=5)
    except Exception:
        try:
            body = get(base, "/", timeout=5)
        except Exception as exc:
            print("✗ 服务没起（%s）——先跑 tools\\start-gsv.cmd" % str(exc)[:80])
            return 1
    print("✓ 服务在 %s（%.2f s）" % (base, time.time() - t0))

    # 2) 载权重
    if not args.skip_weights:
        for label, endpoint, path in (
            ("GPT", "/set_gpt_weights", gpt_weights),
            ("SoVITS", "/set_sovits_weights", sovits_weights),
        ):
            if not path.is_file():
                print("⚠ %s 权重不存在，跳过：%s" % (label, path))
                continue
            url = endpoint + "?weights_path=" + urllib.parse.quote(str(path), safe="")
            t1 = time.time()
            try:
                out = get(base, url, timeout=300)
                print("✓ %s 权重已载（%.1f s）：%s" % (
                    label, time.time() - t1, out[:80].decode("utf-8", "replace")))
            except Exception as exc:
                print("✗ %s 权重加载失败：%s" % (label, str(exc)[:120]))
                return 2

    # 3) 合成（与 host/voice/gsv.py 的 20 字段同形：aux_ref_audio_paths 必须是 []）
    payload = {
        "text": args.text,
        "text_lang": voice.get("text_lang") or "ja",
        "ref_audio_path": str(ref),
        "aux_ref_audio_paths": [],
        "prompt_text": prompt_text,
        "prompt_lang": voice.get("prompt_lang") or "ja",
    }
    payload.update(params)
    # spec/gsv-api.md §2 + voices.json：短句（≤30 字）关并行推理，首音更快；探针不测长文本。
    payload["parallel_infer"] = False
    payload["media_type"] = str(params.get("media_type") or "wav")
    for key in TTS_PARAM_KEYS:
        payload.setdefault(key, None)

    req = urllib.request.Request(
        base + "/tts",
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
        print("✗ 返回的不是音频（ctype=%s，%d 字节）：%s" % (
            ctype, len(audio), audio[:120].decode("utf-8", "replace")))
        return 2

    out = Path(args.out)
    out.write_bytes(audio)
    print("✓ 合成成功：%s（%.1f KB，耗时 %.1f s）" % (out.name, len(audio) / 1024, took))
    print("  播放：start %s" % out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
