# -*- coding: utf-8 -*-
"""D-006d 单测：host 收到 ``pet.error{code:"user_quit", fatal:true}`` → 优雅退出（D-029 验收 host 侧缺口）。

**只测分支判断**，不启动总线 / pet / GSV、不弹窗口、不联网：
用 ``Integration.__new__(Integration)`` 造最小对象（不跑 ``__init__``，避免建 bus/brain/听/说），
仅挂 ``_stop = asyncio.Event()`` —— ``_handle_pet_error()`` 只用到 ``_stop`` / ``log`` /
``_request_stop``，这个最小对象足够覆盖判断逻辑。

语义（D-006d）：
* ``code == "user_quit"`` 且 ``fatal`` 为真 → 用户在 pet 右键菜单主动退出 → host 也 ``_request_stop``；
* 其它 ``pet.error``（含 pet 真崩溃）→ **只 log 不退出**，保留「没有 pet 也能文字对话」的降级路径。

跑法::

    cd app
    .venv\\Scripts\\python.exe tests/test_integrate_quit.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                                  # noqa: E402
from shared.contracts import Msg                              # noqa: E402


def _make_integration():
    """最小 ``Integration``：跳过 ``__init__``（不建 bus/brain），只挂退出标志。"""
    from host.integrate import Integration

    inst = Integration.__new__(Integration)
    inst._stop = asyncio.Event()
    return inst


# --------------------------------------------------------------------------- #
# 1. _handle_pet_error 的分支判断
# --------------------------------------------------------------------------- #
def test_user_quit_fatal_requests_stop() -> None:
    """用户从 pet 右键菜单退出（user_quit + fatal）→ host 置退出标志。"""
    inst = _make_integration()
    inst._handle_pet_error({
        "code": "user_quit", "fatal": True,
        "message": "用户从右键菜单退出（预期行为）",
    })
    assert inst._stop.is_set() is True, "user_quit + fatal 应触发 _request_stop"


def test_user_quit_not_fatal_keeps_running() -> None:
    """user_quit 但非 fatal（保守）→ 不自动退出（只有明确的 fatal 用户动作才退）。"""
    inst = _make_integration()
    inst._handle_pet_error({"code": "user_quit", "fatal": False, "message": "?"})
    assert inst._stop.is_set() is False, "user_quit 非 fatal 不应退出"


def test_other_fatal_error_keeps_running() -> None:
    """其它 fatal pet.error（pet 真崩溃）→ 只 log 不退出（降级路径要保留）。"""
    inst = _make_integration()
    inst._handle_pet_error({"code": "graphics_crash", "fatal": True, "message": "渲染崩溃"})
    assert inst._stop.is_set() is False, "非 user_quit 的 fatal pet.error 不应退出"
    inst._handle_pet_error({"code": "model_load_failed", "fatal": True, "message": "无模型"})
    assert inst._stop.is_set() is False, "model_load_failed 也不应退出"


def test_missing_fields_do_not_stop() -> None:
    """payload 缺字段 / 空 dict → 不崩、不退出。"""
    inst = _make_integration()
    inst._handle_pet_error({})
    assert inst._stop.is_set() is False
    inst._handle_pet_error({"message": "只有 message"})
    assert inst._stop.is_set() is False


def test_stop_is_idempotent() -> None:
    """重复 user_quit + fatal → 幂等（_request_stop 已置位，不抛异常）。"""
    inst = _make_integration()
    inst._handle_pet_error({"code": "user_quit", "fatal": True, "message": "x"})
    first = inst._stop.is_set()
    inst._handle_pet_error({"code": "user_quit", "fatal": True, "message": "x"})
    assert first is True and inst._stop.is_set() is True


# --------------------------------------------------------------------------- #
# 2. 接线测试：_on_message 的 PET_ERROR 分支真的走到 _handle_pet_error
# --------------------------------------------------------------------------- #
def test_pet_error_branch_wired_in_on_message() -> None:
    """``_on_message(PET_ERROR)`` → ``_handle_pet_error``（契约助手造 Envelope，无总线）。"""
    inst = _make_integration()
    env = contracts.pet_error("user_quit", "用户从右键菜单退出（预期行为）", fatal=True)
    assert env.type == Msg.PET_ERROR
    asyncio.run(inst._on_message("pet-1", env))
    assert inst._stop.is_set() is True, "_on_message(PET_ERROR) 没接进 _handle_pet_error"

    # 同一条分支上的非 user_quit 错误：只 log 不退出
    inst2 = _make_integration()
    env2 = contracts.pet_error("render_failed", "boom", fatal=True)
    asyncio.run(inst2._on_message("pet-1", env2))
    assert inst2._stop.is_set() is False


def main() -> int:
    failed = 0
    total = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
    if failed:
        print(f"integrate quit tests: FAIL {failed}/{total}")
        return 1
    print(f"integrate quit tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    print("D-006d：pet.error user_quit → host 优雅退出（无总线/pet/GSV、无窗口）")
    print("=" * 64)
    raise SystemExit(main())
