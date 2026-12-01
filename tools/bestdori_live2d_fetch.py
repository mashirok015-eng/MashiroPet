"""按 Bestdori buildData.asset 直接下载仓田真白缺失 Live2D 服装包（无第三方依赖）。

下载器（bestdori-live2d-downloader）的 TUI 超时后，用同一套 Bestdori 资源 URL 补齐：
  https://bestdori.com/assets/jp/live2d/chara/<bundle>/<file>
输出结构与下载器一致：<out>/<name>/model.json + data/{model.moc,physics.json,textures,motions,expressions}
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

BASE = "https://bestdori.com/assets/jp/"
UA = {"User-Agent": "Mozilla/5.0"}
PREFIX = "026_"

#: 用户 2026-12-02 指定：当前 59 套 + 缺的 12 套 = 71 套（general 不是服装，不补）。
DEFAULT_NAMES = (
    "2021af", "2022_furisode", "2024_furisode", "arbeit_2023",
    "event_119_story_01", "event_132_story_01", "event_194_story_01",
    "event_203_story_01", "event_272_story_01", "event_340_story_01",
    "special_5th", "swim_swit",
)

HIT_AREAS = {
    "body_x": [-0.3, 0.2], "body_y": [0.3, -1.9],
    "head_x": [-0.25, 1], "head_y": [0.25, 0.2],
}


def _get(url: str, retries: int = 6, timeout: int = 90) -> bytes:
    last: Exception | None = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                low = body[:300].lstrip().lower()
                if low.startswith(b"<!doctype") or low.startswith(b"<html"):
                    raise RuntimeError("anti-bot HTML page (not an asset)")
                return body
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def _stem(name: str, suffix: str) -> str:
    base = Path(name).name
    return base[: -len(suffix)] if base.endswith(suffix) else Path(base).stem


def fetch_one(name: str, out_root: Path) -> dict[str, Any]:
    live2d_name = PREFIX + name
    build_url = f"{BASE}live2d/chara/{live2d_name}_rip/buildData.asset"
    data = json.loads(_get(build_url).decode("utf-8-sig"))
    base = data["Base"]
    dst = out_root / name
    if dst.exists():
        shutil.rmtree(dst)
    (dst / "data" / "textures").mkdir(parents=True)
    (dst / "data" / "motions").mkdir(parents=True)
    (dst / "data" / "expressions").mkdir(parents=True)

    model = base["model"]
    physics = base["physics"]
    textures = list(base.get("textures") or [])
    motions = list(base.get("motions") or [])
    expressions = list(base.get("expressions") or [])

    def _get_item(item: dict[str, Any]) -> bytes:
        """下载器同款 URL：<bundle>_rip/<file>，并去掉 .bytes 后缀。"""
        bundle = str(item["bundleName"]) + "_rip"
        name = str(item["fileName"])
        if name.endswith(".bytes"):
            name = name[: -len(".bytes")]
        return _get(f"{BASE}{bundle}/{name}")

    def asset_url(item: dict[str, Any]) -> str:
        return f"{BASE}{item['bundleName']}/{item['fileName']}"

    # model/physics
    (dst / "data" / "model.moc").write_bytes(_get_item(model))
    (dst / "data" / "physics.json").write_bytes(_get_item(physics))

    tex_rel: list[str] = []
    for item in textures:
        out = dst / "data" / "textures" / Path(item["fileName"]).name
        out.write_bytes(_get_item(item))
        tex_rel.append(f"data/textures/{out.name}")

    motion_map: dict[str, list[dict[str, str]]] = {}
    for item in motions:
        file_name = Path(item["fileName"]).name
        stem = _stem(file_name, ".mtn.bytes")
        out = dst / "data" / "motions" / f"{stem}.mtn"
        out.write_bytes(_get_item(item))
        motion_map.setdefault(stem, []).append({"file": f"data/motions/{out.name}"})

    expr_list: list[dict[str, str]] = []
    for item in expressions:
        file_name = Path(item["fileName"]).name
        stem = _stem(file_name, ".exp.json")
        out = dst / "data" / "expressions" / f"{stem}.exp.json"
        out.write_bytes(_get_item(item))
        expr_list.append({"name": stem, "file": f"data/expressions/{out.name}"})

    model_json = {
        "version": "Sample 1.0.0",
        "layout": {"center_x": 0, "center_y": 0, "width": 2},
        "hit_areas_custom": HIT_AREAS,
        "model": "data/model.moc",
        "physics": "data/physics.json",
        "textures": tex_rel,
        "motions": motion_map,
        "expressions": expr_list,
    }
    (dst / "model.json").write_text(
        json.dumps(model_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # 下载器的 .model.json 是通用控制器配置；按已有包复制一份（不同服装等价）
    return {"name": name, "motions": len(motion_map), "expressions": len(expr_list), "textures": len(tex_rel)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="_data/bestdori_download")
    p.add_argument("--names", nargs="*", default=list(DEFAULT_NAMES))
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--proxy", default="", help="例如 http://127.0.0.1:7890（日本代理）")
    p.add_argument("--template", default="",
                   help="可选：已有下载包的 .model.json 模板路径；默认用 event_266_story_01")
    args = p.parse_args(argv)
    if args.proxy:
        op = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": args.proxy, "https": args.proxy}))
        urllib.request.install_opener(op)
        print("proxy:", args.proxy, flush=True)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    template = Path(args.template) if args.template else Path(
        r"D:\bestdori-live2d-downloader_v1.4.0_Windows_x86_64\live2d_download\mashiro\event_266_story_01\.model.json")
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
        futs = {pool.submit(fetch_one, name, out_root): name for name in args.names}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                info = fut.result()
                if template.is_file():
                    shutil.copyfile(template, out_root / name / ".model.json")
                results.append(info)
                print("OK", info, flush=True)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
                print("FAIL", name, exc, flush=True)
    print(json.dumps({"ok": len(results), "failed": len(errors), "errors": errors},
                     ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
