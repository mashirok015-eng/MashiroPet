"""M0 骨架的契约与总线测试（不依赖 pytest；也可被 pytest 直接收集）。

跑法::

    cd app
    python tests/test_contracts_schema.py
    python tests/test_bus_roundtrip.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import contracts                          # noqa: E402
from shared.contracts import Envelope, ProtocolError, Msg  # noqa: E402


def test_self_check_passes() -> None:
    assert contracts.self_check() == []


def test_roundtrip_keeps_payload() -> None:
    env = contracts.pet_action("mashiro", "smile", source="chat")
    back = Envelope.from_line(env.to_line())
    assert back.type == Msg.PET_ACTION
    assert back.payload["tag"] == "smile"
    assert back.payload["character"] == "mashiro"


def test_unknown_type_rejected() -> None:
    try:
        contracts.make("pet.does.not.exist", x=1)
    except ProtocolError:
        return
    raise AssertionError("unknown type should raise")


def test_version_mismatch_rejected() -> None:
    line = b'{"v":999,"type":"ping","ts":0,"payload":{}}\n'
    try:
        Envelope.from_line(line)
    except ProtocolError as exc:
        assert "version" in str(exc)
        return
    raise AssertionError("version mismatch should raise")


def test_bad_json_rejected() -> None:
    try:
        Envelope.from_line(b"{not json}\n")
    except ProtocolError:
        return
    raise AssertionError("bad json should raise")


def test_lip_is_clamped() -> None:
    env = contracts.pet_lip("mashiro", 3.0, -9.0)
    assert env.payload["level"] == 1.0
    assert env.payload["form"] == -1.0


def test_latest_only_contains_lip() -> None:
    assert Msg.PET_LIP in contracts.LATEST_ONLY
    assert Msg.PET_ACTION not in contracts.LATEST_ONLY


def test_oversized_line_rejected() -> None:
    env = contracts.pet_bubble("mashiro", "x" * (contracts.MAX_LINE_BYTES + 10))
    try:
        env.to_line()
    except ProtocolError:
        return
    raise AssertionError("oversized message should raise")


# ---- v2 新增：口型时基 / 动作组 / trace / payload 校验 --------------------- #

def test_lip_carries_audio_clock() -> None:
    env = contracts.pet_lip("mashiro", 0.5, 0.1, at=2.5, seq=7)
    back = Envelope.from_line(env.to_line())
    assert back.payload["at"] == 2.5
    assert back.payload["seq"] == 7
    assert contracts.validate(back) == []


def test_lip_at_is_optional() -> None:
    """兼容 M0 的自发口型与离线调试：没有 at 也必须是合法帧。"""
    env = contracts.pet_lip("mashiro", 0.5)
    assert "at" not in env.payload
    assert contracts.validate(env) == []


def test_ready_carries_motion_groups() -> None:
    env = contracts.pet_ready(
        "mashiro",
        motion_names=["smile01", "smile02", "mtn_angry01_C"],
        motion_groups={"smile": ["smile01", "smile02"], "angry": ["mtn_angry01_C"]},
    )
    back = Envelope.from_line(env.to_line())
    assert back.payload["motion_groups"]["smile"] == ["smile01", "smile02"]
    assert contracts.validate(back) == []


def test_ready_without_groups_still_valid() -> None:
    """M0 的 pet 不报 motion_groups，不能因此变成非法消息。"""
    env = contracts.pet_ready("mashiro", motion_names=["smile01"])
    assert "motion_groups" not in env.payload
    assert contracts.validate(env) == []


def test_validate_catches_missing_required_key() -> None:
    env = contracts.make(Msg.PET_ACTION, character="mashiro", source="chat")
    problems = contracts.validate(env)
    assert any("tag" in p for p in problems), problems


def test_validate_catches_bad_enum_and_range() -> None:
    env = contracts.make(Msg.PET_WINDOW_FX, kind="explode", intensity=200)
    problems = contracts.validate(env)
    assert any("kind" in p for p in problems), problems
    assert any("intensity" in p for p in problems), problems


def test_validate_catches_out_of_range_lip() -> None:
    env = contracts.make(Msg.PET_LIP, character="mashiro", level=9.0, form=0.0)
    problems = contracts.validate(env)
    assert any("level" in p for p in problems), problems


def test_trace_roundtrip_and_omitted_when_empty() -> None:
    env = contracts.make(Msg.PING, trace="abc12345", seq=1)
    assert Envelope.from_line(env.to_line()).trace == "abc12345"
    plain = contracts.make(Msg.PING, seq=1)
    assert b'"trace"' not in plain.to_line()
    assert len(contracts.new_trace()) == 8


# ---- v3 新增：pet.menu 右键菜单显式命令 -------------------------------- #

def test_pet_menu_roundtrip_and_valid() -> None:
    env = contracts.pet_menu("open_memory")
    back = Envelope.from_line(env.to_line())
    assert back.type == Msg.PET_MENU
    assert back.payload["action"] == "open_memory"
    assert contracts.validate(back) == []


def test_pet_menu_rejects_unknown_action_at_builder() -> None:
    try:
        contracts.pet_menu("reboot")
    except ProtocolError:
        return
    raise AssertionError("unknown menu action should raise")


def test_pet_menu_enum_and_required_are_enforced() -> None:
    bad = contracts.make(Msg.PET_MENU, action="reboot")
    problems = contracts.validate(bad)
    assert any("action" in p for p in problems), problems
    missing = contracts.make(Msg.PET_MENU)
    assert any("missing required key 'action'" in p for p in contracts.validate(missing))


def test_protocol_version_is_3() -> None:
    """v3：用户 2026-11-20 批准新增 pet.menu（记忆库方案 A 的入口链路）。"""
    assert contracts.PROTOCOL_VERSION == 3
    assert Msg.PET_MENU in contracts.ALL_TYPES


def main() -> int:
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
    print("contracts tests:", "ALL PASS" if not failed else f"{failed} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
