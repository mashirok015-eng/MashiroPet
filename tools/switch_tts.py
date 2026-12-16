# -*- coding: utf-8 -*-
"""TTS 后端自由切换 / 回滚（只改 config.json，不联网、不加载模型、不占显存）。

用法::

    python tools/switch_tts.py                 # 看当前
    python tools/switch_tts.py --backend gsv --endpoint http://127.0.0.1:9880
    python tools/switch_tts.py --backend irodori --endpoint http://127.0.0.1:9881
    python tools/switch_tts.py --rollback      # 回到上一次设置
    python tools/switch_tts.py --history       # 看切换历史

约定：
* 写之前备份 ``config.json.bak-switch``；历史写 ``_data/tts-switch-history.jsonl``；
* **不做健康探测**（探测会触达 TTS 服务；本工具刻意保持“零副作用”）；
* 只接受 ``tts.backend ∈ {gsv, irodori, irodori-v5}``；endpoint 必须是 http(s)。
"""
from __future__ import annotations

import argparse
import os
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BACKENDS = ("gsv", "irodori", "irodori-v5")
DEFAULT_ENDPOINTS = {"gsv": "http://127.0.0.1:9880", "irodori": "http://127.0.0.1:9881", "irodori-v5": "http://127.0.0.1:8088"}
HISTORY = Path(os.environ.get("MASHIRO_TTS_SWITCH_HISTORY", "") or (ROOT / "_data" / "tts-switch-history.jsonl"))


def default_config_path() -> Path:
    import os

    override = os.environ.get("BANDORIPET_CONFIG", "").strip()
    return Path(override) if override else ROOT / "config.json"


def load(path: Path) -> dict:
    if not path.is_file():
        raise SystemExit(f"[错误] 找不到配置文件：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[错误] config.json 不是合法 JSON：{exc}") from exc
    return data if isinstance(data, dict) else {}


def save(path: Path, data: dict) -> None:
    tts = data.setdefault("tts", {})
    backup = path.with_name(path.name + ".bak-switch")
    shutil.copyfile(path, backup)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def current(data: dict) -> dict:
    tts = data.get("tts") if isinstance(data.get("tts"), dict) else {}
    backend = str(tts.get("backend") or "gsv").strip().lower()
    endpoint = str(tts.get("endpoint") or DEFAULT_ENDPOINTS.get(backend, "")).strip()
    return {"backend": backend, "endpoint": endpoint}


def append_history(before: dict, after: dict) -> None:
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "before": before, "after": after}
    with HISTORY.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def last_history() -> dict | None:
    if not HISTORY.is_file():
        return None
    rows = [line for line in HISTORY.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        return None
    try:
        return json.loads(rows[-1])
    except json.JSONDecodeError:
        return None


def _validate_endpoint(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise SystemExit("[错误] endpoint 不能为空")
    if not (text.startswith("http://") or text.startswith("https://")):
        raise SystemExit("[错误] endpoint 必须以 http:// 或 https:// 开头")
    return text.rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="切换 / 回滚 MashiroPet 的 TTS 后端（只改 config）")
    parser.add_argument("--config", default=str(default_config_path()))
    parser.add_argument("--backend", choices=BACKENDS)
    parser.add_argument("--endpoint")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args(argv)

    path = Path(args.config)
    data = load(path)
    now = current(data)

    if args.history:
        if not HISTORY.is_file():
            print("（还没有切换历史）")
            return 0
        for line in HISTORY.read_text(encoding="utf-8").splitlines():
            if line.strip():
                print(line)
        return 0

    if args.rollback:
        row = last_history()
        if not row:
            raise SystemExit("[错误] 没有可回滚的历史记录")
        before = row.get("before") or {}
        backend = str(before.get("backend") or "gsv").lower()
        endpoint = str(before.get("endpoint") or DEFAULT_ENDPOINTS.get(backend, ""))
        if backend not in BACKENDS:
            raise SystemExit(f"[错误] 历史里的 backend 非法：{backend}")
        tts = data.setdefault("tts", {})
        tts["backend"] = backend
        tts["endpoint"] = _validate_endpoint(endpoint)
        save(path, data)
        append_history(now, {"backend": backend, "endpoint": tts["endpoint"]})
        print(f"[ok] 已回滚：backend={backend} endpoint={tts['endpoint']}")
        return 0

    if not args.backend:
        print(f"当前：backend={now['backend']} endpoint={now['endpoint']}")
        print("可用：--backend " + "|".join(BACKENDS) + " [--endpoint URL]；回滚：--rollback")
        return 0

    backend = args.backend
    endpoint = _validate_endpoint(
        args.endpoint or DEFAULT_ENDPOINTS.get(backend, "")
    )
    tts = data.setdefault("tts", {})
    tts["backend"] = backend
    tts["endpoint"] = endpoint
    save(path, data)
    after = {"backend": backend, "endpoint": endpoint}
    append_history(now, after)
    print(f"[ok] 已切换：backend={backend} endpoint={endpoint}")
    print("提示：重启 MashiroPet 后生效（TTS 后端在启动时装配）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
