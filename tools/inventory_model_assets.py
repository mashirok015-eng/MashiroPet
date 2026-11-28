# -*- coding: utf-8 -*-
"""一次性：解析模型包的 .mtn / .exp.json，产出「动作/表情清单」给用户核对。

只读模型文件，不写产品路径；输出 Markdown 到 docs/model-assets-mashiro.md。
"""
from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
MODEL = Path(sys.argv[1]) if len(sys.argv) > 1 else APP / "resources" / "models_patched" / "mashiro" / "casual_winter-2023"

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

FACE_PREFIXES = (
    "PARAM_EYE", "PARAM_EYELID", "PARAM_BROW", "PARAM_MOUTH",
    "PARAM_CHEEK", "PARAM_NOSE", "PARAM_HAIR_FRONT",
)

#: 各 PARAM 的「人话」含义（用于让用户快速看懂机器分析）
PARAM_CN = {
    "PARAM_ANGLE_X": "头部左右转", "PARAM_ANGLE_Y": "头部上下", "PARAM_ANGLE_Z": "头部歪",
    "PARAM_BODY_ANGLE_X": "身体左右", "PARAM_BODY_ANGLE_Z": "身体歪",
    "PARAM_EYE_L_OPEN": "左眼睁闭", "PARAM_EYE_R_OPEN": "右眼睁闭",
    "PARAM_EYE_L_SMILE": "左眼弯笑", "PARAM_EYE_R_SMILE": "右眼弯笑",
    "PARAM_EYELID": "眼皮", "PARAM_EYE_BALL_X": "眼球左右", "PARAM_EYE_BALL_Y": "眼球上下",
    "PARAM_EYE_HIGHLIGHT": "眼睛高光",
    "PARAM_BROW_L_Y": "左眉上下", "PARAM_BROW_R_Y": "右眉上下",
    "PARAM_BROW_L_X": "左眉左右", "PARAM_BROW_R_X": "右眉左右",
    "PARAM_BROW_L_ANGLE": "左眉角度", "PARAM_BROW_R_ANGLE": "右眉角度",
    "PARAM_BROW_L_FORM": "左眉形", "PARAM_BROW_R_FORM": "右眉形",
    "PARAM_MOUTH_FORM_01": "嘴形", "PARAM_MOUTH_OPEN_Y": "张嘴",
    "PARAM_MOUTH_SCALE": "嘴巴缩放", "PARAM_CHEEK": "脸颊",
}


def _short(pid: str) -> str:
    return pid.replace("PARAM_", "")


def parse_mtn(path: Path) -> dict:
    txt = path.read_text(encoding="utf-8", errors="replace")
    fps = int(re.search(r"\$fps=(\d+)", txt).group(1)) if re.search(r"\$fps=(\d+)", txt) else 30
    params: dict[str, int] = {}
    for m in re.finditer(r"^([A-Z][A-Z0-9_]+)=([^\n]*)$", txt, re.M):
        params[m.group(1)] = len(m.group(2).split(","))
    frames = max(params.values()) if params else 0
    loop = "$loop" in txt
    fadein = re.search(r"\$fadein=(\d+)", txt)
    fadeout = re.search(r"\$fadeout=(\d+)", txt)
    fade_per_param = re.findall(r"^\$fade(?:in|out):([A-Z0-9_]+)=", txt, re.M)
    face = [k for k in params if k.startswith(FACE_PREFIXES)]
    return {
        "dur": round(frames / fps, 2) if fps else 0,
        "frames": frames,
        "nparams": len(params),
        "loop": loop,
        "fadein": int(fadein.group(1)) if fadein else 0,
        "fadeout": int(fadeout.group(1)) if fadeout else 0,
        "face": sorted(face),
        "all": sorted(params),
        "fade_params": sorted(set(fade_per_param)),
    }


def parse_expression(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = []
    for it in data.get("params", []):
        items.append({
            "id": str(it.get("id", "")),
            "val": it.get("val"),
            "calc": str(it.get("calc") or "set"),
        })
    return {
        "fade_in": data.get("fade_in"),
        "fade_out": data.get("fade_out"),
        "items": items,
    }


def main() -> int:
    motions = {p.stem: parse_mtn(p) for p in sorted((MODEL / "motions").glob("*.mtn"))}
    expressions = {p.stem: parse_expression(p) for p in sorted((MODEL / "expressions").glob("*.exp.json"))}

    # ---- 机器分析摘要 ----
    print("=== MOTIONS（动作 .mtn）===")
    for name, m in motions.items():
        face = ",".join(_short(x) for x in m["face"]) or "—"
        print(f"{name:16s} {m['dur']:>5.2f}s params={m['nparams']:>3d} loop={m['loop']} "
              f"fade={m['fadein']}/{m['fadeout']}ms face[{len(m['face'])}]: {face}")

    print("\n=== EXPRESSIONS（表情 .exp.json）===")
    for name, e in expressions.items():
        items = "; ".join(f"{_short(i['id'])}={i['val']}({i['calc']})" for i in e["items"])
        eye = [i for i in e["items"] if i["id"].startswith(("PARAM_EYE", "PARAM_EYELID"))]
        mouth = [i for i in e["items"] if i["id"].startswith("PARAM_MOUTH")]
        print(f"{name:16s} fade={e['fade_in']}/{e['fade_out']}ms eye={len(eye)} mouth={len(mouth)} :: {items}")

    # ---- 写 Markdown 清单（用户核对/批注用）----
    lines: list[str] = []
    lines.append("# 模型资产清单 · 仓田真白 casual_winter-2023（供用户核对表现）\n")
    lines.append("> 生成时刻：2026-11-17 21:20（首脑）。机器只读解析，**视觉表现/覆盖关系需要用户补**。")
    lines.append("> 路径：`" + str(MODEL) + "`")
    lines.append("> 说明：`face参数` 非空 = 这个动作**会动脸部参数** → 大概率覆盖/干扰表情文件。\n")

    lines.append("## A. 表情 `.exp.json`（11 个）\n")
    lines.append("| # | 表情文件 | 机器读取到的改动 | 视觉表现（请用户填） | 可用/禁用 | 适合情绪（请用户填） |")
    lines.append("|---|---|---|---|---|---|")
    for i, (name, e) in enumerate(sorted(expressions.items()), 1):
        items = "；".join(
            f"{_short(it['id'])}{'×' if it['calc'] == 'mult' else '='}{it['val']}"
            for it in e["items"]
        ) or "（空）"
        if name == "serious01":
            lines.append(f"| {i} | **{name}** | {items} | （用户：极其严厉，禁用） | ❌ 禁用 | — |")
        else:
            lines.append(f"| {i} | **{name}** | {items} |  | ✅/❌ |  |")
    lines.append("")

    lines.append("## B. 动作 `.mtn`（33 个；按动作组归类）\n")
    lines.append("| # | 动作文件 | 时长 | loop | face参数（会覆盖表情？） | 视觉表现（请用户填） | 大动作/小动作 | 与表情叠加注意（请用户填） |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for i, (name, m) in enumerate(sorted(motions.items()), 1):
        face = "、".join(PARAM_CN.get(x, _short(x)) for x in m["face"]) or "—（不动脸，只动身体/头）"
        lines.append(f"| {i} | **{name}** | {m['dur']}s | {'是' if m['loop'] else '否'} | {face} |  |  |  |")
    lines.append("")

    lines.append("## C. 已知约束（用户 2026-11-17 21:16 口述，已记录）\n")
    lines.append("- `serious01` 表情**极其严厉，不可使用**。")
    lines.append("- `excited` 情绪 → 表情用 **smile02**。")
    lines.append("- `concerned`（担心）→ 表情用 **idle**（= idle01）。")
    lines.append("- `tired` → **不要 sad**。")
    lines.append("- 思考（thoughtful）示例组合：`think(mtn) + 无表情`，或 `nf_right(mtn) + smile01`。")
    lines.append("- 有些 mtn 会**覆盖表情**（如 think 使角色脸部呈微笑）；**不许改动作文件**去强行适配。")
    lines.append("")
    out = APP / "docs" / "model-assets-mashiro.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nMarkdown 已写：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
