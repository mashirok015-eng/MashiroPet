"""动作 / 表情名归一化 —— 契约 v2 §2.6 ``pet.ready.motion_groups`` 的生产端实现。

为什么单独一个模块
------------------
同一套规则有两个消费者：
1. **我（S2）**：组装 ``pet.ready.motion_groups`` 上报给 host；
2. **host 侧 S4**：拿不到 ``motion_groups`` 时必须能退回同样的兜底逻辑（契约 §2.6「缺失时」）。
规则写在一处、带单测，比两边各抄一份靠谱。本模块**不 import Qt、不 import lupa**，
纯字符串处理，因此可以在没有 GUI 依赖的环境里直接跑测试。

归一化规则（契约 §2.6，一字不改）
--------------------------------
| 原始名 | 组名 |
|---|---|
| ``smile01`` / ``smile02`` | ``smile`` |
| ``mtn_smile01_C`` / ``_L`` / ``_R`` | ``smile`` |
| ``nf_left`` / ``nf_right`` / ``nf_left01`` | ``nf`` |
| ``exp_smile01`` / ``smile01.exp`` | —— 是**表情**，不进动作组 |

顺序很重要：**先剥 ``_C/_L/_R``，再剥尾数字，再剥 ``_left/_right``，最后再剥一次尾数字**
（``nf_right01`` 要走到第二遍才会变成 ``nf``）。
"""

from __future__ import annotations

import re
from typing import Iterable

__all__ = [
    "build_motion_groups",
    "is_expression_name",
    "is_idle_motion",
    "normalize_motion_group",
]

#: moc3（Cubism 3/5）给动作统一加的前缀。
_MOTION_PREFIXES: tuple[str, ...] = ("mtn_",)

#: moc3 的方向后缀：``mtn_angry01_C`` 的 C = center，L/R = 左右。
_DIRECTION_SUFFIXES: tuple[str, ...] = ("_c", "_l", "_r")

#: 方向词变体：``nf_left`` / ``nnf_right``（Cubism 2.1 的命名习惯）。
_DIRECTION_WORDS: tuple[str, ...] = ("_left", "_right", "_center")

_TRAILING_DIGITS = re.compile(r"\d+$")
_TRAILING_SEPARATORS = re.compile(r"[_\-]+$")


def is_expression_name(name: str) -> bool:
    """这个模型里的名字是**表情**而不是动作吗？

    两种命名都要认：Cubism 2.1 的 ``<char>_xxx.exp`` 与 moc3 的 ``exp_xxx``。
    契约 §2.6 明确要求 `.exp` 结尾的名字不许当动作组。
    """
    low = str(name or "").strip().lower()
    return bool(low) and (low.endswith(".exp") or low.startswith("exp_"))


def normalize_motion_group(name: str) -> str:
    """把模型里的一个动作名归一成**组名**；不是动作（空 / 表情）时返回 ``""``。

    例：``smile01 -> smile``、``mtn_smile01_L -> smile``、``nf_right01 -> nf``。
    """
    low = str(name or "").strip().lower()
    if not low or is_expression_name(low):
        return ""

    for prefix in _MOTION_PREFIXES:
        if low.startswith(prefix) and len(low) > len(prefix):
            low = low[len(prefix) :]
            break

    # ① _C/_L/_R（moc3）
    for suffix in _DIRECTION_SUFFIXES:
        if low.endswith(suffix) and len(low) > len(suffix):
            low = low[: -len(suffix)]
            break

    # ② 尾数字（smile01 -> smile）
    low = _TRAILING_DIGITS.sub("", low)

    # ③ 方向词（nf_left -> nf；nf_right01 上一轮剥完是 nf_right）
    for word in _DIRECTION_WORDS:
        if low.endswith(word) and len(low) > len(word):
            low = low[: -len(word)]
            break

    # ④ 再剥一次尾数字（nf_left01 这种「方向词 + 数字」的写法）
    low = _TRAILING_DIGITS.sub("", low)
    low = _TRAILING_SEPARATORS.sub("", low)
    return low


def build_motion_groups(motion_names: Iterable[str] | None) -> dict[str, list[str]]:
    """``motion_names`` → ``{组名: [组内动作名…]}``（保序、去重、丢弃表情）。

    直接喂给 ``contracts.pet_ready(..., motion_groups=...)``。
    """
    groups: dict[str, list[str]] = {}
    for name in motion_names or []:
        raw = str(name)
        group = normalize_motion_group(raw)
        if not group:
            continue
        bucket = groups.setdefault(group, [])
        if raw not in bucket:
            bucket.append(raw)
    return groups


def is_idle_motion(name: str) -> bool:
    """是不是待机动作 —— 照抄 ``pet_window._is_idle_motion_name``，另加 moc3 的 ``mtn_idle01_C``。

    源码判据：``startswith("idle")`` 或含 ``_idle`` / ``-idle``。
    moc3 的名字是 ``mtn_idle01_C``，靠 ``_idle`` 命中，因此无需改规则；
    但**不能**用「组名 == idle」判断，否则 ``mtn_idle01_C`` 归一后是 ``idle`` 也没问题 —— 两种都支持。
    """
    low = str(name or "").strip().lower()
    if not low:
        return False
    return low.startswith("idle") or "_idle" in low or "-idle" in low
