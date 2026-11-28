"""`shared/loopbridge.py` 的测试（不依赖 pytest；也可被 pytest 收集）。

跑法::

    cd app
    python tests/test_loopbridge.py
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared.loopbridge import AsyncLoopThread, Mailbox, Ticker  # noqa: E402


def test_loop_submit_returns_value() -> None:
    loop = AsyncLoopThread("t1")
    try:
        loop.start()
        fut = loop.submit(asyncio.sleep(0, result=41))       # type: ignore[arg-type]
        assert fut.result(timeout=5) == 41
    finally:
        loop.stop()


def test_loop_submit_from_other_thread() -> None:
    loop = AsyncLoopThread("t2")
    try:
        loop.start()
        results: list[int] = []
        errs: list[BaseException] = []

        async def work() -> int:
            await asyncio.sleep(0.01)
            return 7

        def worker() -> None:
            try:
                results.append(loop.submit(work()).result(timeout=5))
            except BaseException as exc:                      # noqa: BLE001
                errs.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert not errs, errs
        assert results == [7, 7, 7, 7], results
    finally:
        loop.stop()


def test_loop_reports_exception_via_callback() -> None:
    seen: list[BaseException] = []
    loop = AsyncLoopThread("t3", on_error=seen.append)
    try:
        loop.start()

        async def boom() -> None:
            raise ValueError("boom")

        loop.spawn(boom())
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.02)
        assert seen, "exception handler was not called"
        assert isinstance(seen[0], ValueError)
    finally:
        loop.stop()


def test_loop_stop_is_idempotent_and_joins() -> None:
    loop = AsyncLoopThread("t4")
    loop.start()
    thread_ref = loop._thread
    loop.stop()
    loop.stop()                                                # 二次调用不许抛
    assert thread_ref is not None and not thread_ref.is_alive()
    assert not loop.running


def test_submit_after_stop_raises() -> None:
    loop = AsyncLoopThread("t5")
    loop.start()
    loop.stop()
    try:
        loop.submit(asyncio.sleep(0))                          # type: ignore[arg-type]
    except RuntimeError:
        return
    raise AssertionError("submit after stop should raise")


def test_mailbox_cross_thread_order() -> None:
    box = Mailbox()
    produced = list(range(200))

    def producer() -> None:
        for item in produced:
            box.put(item)

    t = threading.Thread(target=producer)
    t.start()
    got: list[int] = []
    deadline = time.monotonic() + 5
    while len(got) < len(produced) and time.monotonic() < deadline:
        got.extend(box.drain(64))
        t.join(0.05)
    t.join(5)
    assert got == produced, f"order broken: {got[:10]}…"
    assert box.dropped == 0


def test_mailbox_drops_oldest_when_full() -> None:
    box = Mailbox(maxsize=4)
    for item in range(10):
        box.put(item)
    assert len(box) == 4
    assert box.dropped == 6
    assert box.drain() == [6, 7, 8, 9]


def test_mailbox_close_stops_accepting() -> None:
    box = Mailbox()
    box.close()
    assert box.put(1) is False
    assert box.drain() == []


def test_ticker_fires_repeatedly_and_stops() -> None:
    count = 0
    lock = threading.Lock()

    def tick() -> None:
        nonlocal count
        with lock:
            count += 1

    ticker = Ticker(0.01, tick, "ticker")
    ticker.start()
    time.sleep(0.15)
    ticker.stop()
    with lock:
        fired = count
    assert 3 <= fired <= 60, f"unexpected tick count {fired}"
    time.sleep(0.05)
    with lock:
        assert count == fired, "ticker kept firing after stop"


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
    print("loopbridge tests:", "ALL PASS" if not failed else f"{failed} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
