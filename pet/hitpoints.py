"""命中测试点：**用规则从 alpha 图选点**，再固化成夹具（D-021 Q2）。

为什么不能手挑：「左手 / 发梢」这类点靠人眼选，必然落在抗锯齿（AA）边缘上，
同一像素两次渲染的 alpha 只要抖 1，结论就翻转 —— 那正是「假失败」的来源。

三档二值化（D-021 原文）：
    OPAQUE = alpha >= 250
    CLEAR  = alpha <= 8
    9..249 = AA 边带，**禁止选点**

五个点（记 **canvas 逻辑坐标**）：

| 点 | 规则 | 期望 |
|---|---|---|
| P1 ``head`` | ``hit_area_bounds("head")`` 矩形中心；非 OPAQUE 就在矩形内以 3 px 步长螺旋外扩取首个 OPAQUE | ``hit_area_name_at == "head"`` |
| P2 ``body`` | 同上，用 ``body`` 矩形 | ``== "body"`` |
| P3 实心最外沿 | 全部 OPAQUE 像素中距 bbox 中心**最远**者 | ``is_model_opaque_at_local == True`` |
| P4 空白 | bbox 左上角外扩 2 px，且必须是 CLEAR | ``opaque==False`` 且 ``hit_area_name_at == ""`` |
| P5 内部空洞 | bbox 内 CLEAR 且距最近 OPAQUE ≥2 px；找不到则退化到「bbox 中心向下 25%」并置 ``degraded=true`` | ``opaque==False`` |

本模块**不碰 Qt / lupa**：所有输入都是回调（`alpha_at` / `hit_area_bounds` / `hit_area_name_at`），
所以能在没有 GL 的环境里单测；真实取点由 `pet/selfcheck.py --fit` 驱动。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict
from pathlib import Path

log = logging.getLogger("pet.hitpoints")

OPAQUE_MIN = 250
CLEAR_MAX = 8
SPIRAL_STEP = 3
HOLE_MIN_DISTANCE = 2

__all__ = [
    "HitPoint",
    "build_fixture",
    "classify",
    "load_fixture",
    "pick_points",
    "save_fixture",
    "verify_points",
]


@dataclass(frozen=True, slots=True)
class HitPoint:
    id: str
    x: int                      # canvas 逻辑坐标
    y: int
    expect_opaque: bool
    expect_area: str            # "" 表示穿透
    degraded: bool = False


def classify(alpha: int) -> str:
    if alpha >= OPAQUE_MIN:
        return "opaque"
    if alpha <= CLEAR_MAX:
        return "clear"
    return "aa"


def _spiral_search(start_x: int, start_y: int, bounds, alpha_at, *, limit=400) -> tuple[int, int] | None:
    """从矩形中心以 3 px 步长螺旋外扩，找第一个 OPAQUE 像素（必须仍在矩形内）。"""
    min_x, max_x, min_y, max_y = bounds
    cx, cy = start_x, start_y
    if classify(alpha_at(cx, cy)) == "opaque":
        return cx, cy
    step = SPIRAL_STEP
    for radius in range(step, limit, step):
        # 方环扫四周
        for dx in range(-radius, radius + 1, step):
            for dy in (-radius, radius):
                x, y = cx + dx, cy + dy
                if min_x <= x <= max_x and min_y <= y <= max_y and classify(alpha_at(x, y)) == "opaque":
                    return x, y
        for dy in range(-radius + step, radius, step):
            for dx in (-radius, radius):
                x, y = cx + dx, cy + dy
                if min_x <= x <= max_x and min_y <= y <= max_y and classify(alpha_at(x, y)) == "opaque":
                    return x, y
    return None


def pick_points(
    *,
    bbox: tuple[int, int, int, int],
    alpha_at,
    hit_area_name_at,
    canvas_size: tuple[int, int],
    step: int = 2,
) -> list[HitPoint]:
    """按 D-021 的规则选 5 个点。``alpha_at(x, y) -> int`` 用 canvas 逻辑坐标。

    注意：D-021 的 P1/P2 原本写「用 ``hit_area_bounds`` 的矩形中心」。实测
    ``hit_area_bounds("head")`` 返回的 y 区间是**反的且范围异常**（如 head 得
    ``(137.5, 450.0, 187.5, 200.0)``，y 从 450 到 200），不像顶左原点的像素矩形
    （很可能是 GL 的下原点 / scene 单位）——拿它当像素矩形会选到模型外。
    所以这里改成：**扫 alpha + 问 ``hit_area_name_at``**，取「该类命中区里最实心的那个点」，
    规则更硬、不依赖那个可疑的投影矩形。
    """
    left, upper, right, lower = bbox
    width, height = canvas_size
    points: list[HitPoint] = []

    # ---- 一次扫描：收集 OPAQUE 点及它们的命中区名（供 P1/P2/P3/P5 用） ----
    opaque_points: list[tuple[int, int]] = []
    by_area: dict[str, list[tuple[int, int]]] = {}
    for y in range(max(0, upper), min(height, lower), max(1, int(step))):
        for x in range(max(0, left), min(width, right), max(1, int(step))):
            if classify(alpha_at(x, y)) != "opaque":
                continue
            opaque_points.append((x, y))
            area = str(hit_area_name_at(x, y) or "")
            if area:
                by_area.setdefault(area, []).append((x, y))
    if not opaque_points:
        return points

    # ---- P1 / P2：命中区里最实心的点（取该类点集的重心，再落回最近的真实 OPAQUE 点） ----
    for area in ("head", "body"):
        members = by_area.get(area) or []
        if not members:
            log.warning("扫不到任何 OPAQUE 的 %s 点（模型可能没有该命中区）", area)
            continue
        cx = sum(p[0] for p in members) / len(members)
        cy = sum(p[1] for p in members) / len(members)
        x, y = min(members, key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
        points.append(HitPoint(
            id=area, x=int(x), y=int(y),
            expect_opaque=True,
            expect_area=area,
        ))

    # ---- P3：距 bbox 中心最远的 OPAQUE（天然实心，不是 AA 边） ----
    ccx = (left + right) // 2
    ccy = (upper + lower) // 2
    far = max(opaque_points, key=lambda p: (p[0] - ccx) ** 2 + (p[1] - ccy) ** 2)
    points.append(HitPoint(
        id="outer_solid", x=int(far[0]), y=int(far[1]),
        expect_opaque=True,
        expect_area=str(hit_area_name_at(*far) or ""),
    ))

    # ---- P4：bbox 左上角外扩 2 px，必须 CLEAR ----
    x = max(0, left - 2)
    y = max(0, upper - 2)
    if classify(alpha_at(x, y)) == "clear":
        points.append(HitPoint(
            id="blank", x=int(x), y=int(y),
            expect_opaque=False, expect_area="",
        ))
    else:
        log.warning("bbox 左上外扩 2px 不是 CLEAR（alpha=%s），P4 退化", alpha_at(x, y))

    # ---- P5：bbox 内 CLEAR 且距最近 OPAQUE ≥ 2 px ----
    opaque_set = set(opaque_points)
    hole = None
    for y in range(max(0, upper) + 2, min(height, lower) - 2):
        for x in range(max(0, left) + 2, min(width, right) - 2):
            if classify(alpha_at(x, y)) != "clear":
                continue
            near = any(
                (x + dx, y + dy) in opaque_set
                for dx in range(-HOLE_MIN_DISTANCE, HOLE_MIN_DISTANCE + 1)
                for dy in range(-HOLE_MIN_DISTANCE, HOLE_MIN_DISTANCE + 1)
            )
            if not near:
                hole = (x, y)
                break
        if hole:
            break
    degraded = hole is None
    if degraded:
        hole = ((left + right) // 2, upper + int((lower - upper) * 0.75))
    points.append(HitPoint(
        id="hole", x=int(hole[0]), y=int(hole[1]),
        expect_opaque=classify(alpha_at(hole[0], hole[1])) == "opaque",
        expect_area=str(hit_area_name_at(*hole) or ""),
        degraded=degraded,
    ))
    return points


def build_fixture(*, model: str, costume: str, canvas_size, points: list[HitPoint]) -> dict:
    return {
        "model": model,
        "costume": costume,
        "canvas_w": int(canvas_size[0]),
        "canvas_h": int(canvas_size[1]),
        "opaque_min": OPAQUE_MIN,
        "clear_max": CLEAR_MAX,
        "points": [asdict(p) for p in points],
    }


def save_fixture(path: str | Path, fixture: dict) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_fixture(path: str | Path) -> dict | None:
    target = Path(path)
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except Exception:                                  # noqa: BLE001
        log.warning("夹具读不了：%s", target)
        return None


def verify_points(*, fixture: dict, alpha_at, hit_area_name_at, is_opaque_at=None) -> list[str]:
    """按夹具逐点复核；返回问题列表（空 = 全一致）。

    D-021 的「反例保护」：**读取时**若该点当前 alpha 落在 AA 边带（9..249），
    说明夹具过期或换了模型 → 直接报红，并打印 alpha 与坐标，而不是含糊地说"实现错了"。
    """
    problems: list[str] = []
    for point in fixture.get("points", []):
        x, y = int(point["x"]), int(point["y"])
        alpha = int(alpha_at(x, y))
        kind = classify(alpha)
        label = point.get("id", "?")
        if kind == "aa":
            problems.append(
                f"[{label}] ({x},{y}) alpha={alpha} 落在 AA 边带 9..249 → 夹具过期/换模型，请重新生成")
            continue
        opaque = kind == "opaque"
        if opaque != bool(point.get("expect_opaque")):
            problems.append(
                f"[{label}] ({x},{y}) 期望 opaque={point.get('expect_opaque')} 实际 {opaque}（alpha={alpha}）")
        area = str(hit_area_name_at(x, y) or "")
        if area != str(point.get("expect_area") or ""):
            problems.append(
                f"[{label}] ({x},{y}) 期望 area={point.get('expect_area')!r} 实际 {area!r}")
        if is_opaque_at is not None:
            actual_opaque = bool(is_opaque_at(x, y))
            if actual_opaque != opaque:
                problems.append(
                    f"[{label}] ({x},{y}) is_model_opaque 与 alpha 不一致：{actual_opaque} vs {opaque}")
    return problems
