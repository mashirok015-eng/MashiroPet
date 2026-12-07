# -*- coding: utf-8 -*-
"""设置窗运行期换装：pet.model.set(costume) 必须回调 main 的完整换装流程。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pet.bridge import PetBridge
from shared import contracts

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" ({detail})" if detail else ""))
    if not ok:
        FAILS.append(name)


def test_costume_payload_invokes_callback() -> None:
    calls: list[str] = []
    sent: list[object] = []
    fake = SimpleNamespace(
        _costume_switch_callback=lambda name: calls.append(name),
        _send=lambda env: sent.append(env),
        renderer=None,
    )
    PetBridge._handle_model_set(fake, {
        "character": "mashiro", "path": "", "format": "moc", "costume": "live_event_242_ur",
    })
    check("callback_called_with_costume", calls == ["live_event_242_ur"], f"calls={calls!r}")
    check("no_direct_renderer_load", sent == [], f"sent={sent!r}")


def test_no_callback_reports_nonfatal_error() -> None:
    sent: list[object] = []
    fake = SimpleNamespace(
        _costume_switch_callback=None,
        _send=lambda env: sent.append(env),
        renderer=None,
    )
    PetBridge._handle_model_set(fake, {"path": "", "format": "moc", "costume": "winter"})
    check("missing_callback_sends_error", len(sent) == 1, f"sent={sent!r}")
    if sent:
        env = sent[0]
        check("error_type_is_costume_switch", env.type == contracts.Msg.PET_ERROR,
              f"type={env.type!r}")
        check("error_is_nonfatal", env.payload.get("fatal") is False,
              f"payload={env.payload!r}")


def test_path_load_does_not_use_costume_callback() -> None:
    calls: list[str] = []
    fake = SimpleNamespace(
        _costume_switch_callback=lambda name: calls.append(name),
        _send=lambda env: None,
        renderer=None,
    )
    # path 非空走原有 model.set 分支；这里缺 renderer 会抛，但绝不该先调 costume 回调
    try:
        PetBridge._handle_model_set(fake, {
            "character": "mashiro", "path": "x.model.json", "format": "moc", "costume": "winter",
        })
    except Exception:
        pass
    check("nonempty_path_skips_costume_callback", calls == [], f"calls={calls!r}")


def main() -> int:
    print("== 设置窗运行期换装回调自证 ==")
    test_costume_payload_invokes_callback()
    test_no_callback_reports_nonfatal_error()
    test_path_load_does_not_use_costume_callback()
    if FAILS:
        print(f"FAIL: {FAILS}")
        return 1
    print("costume live switch self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
