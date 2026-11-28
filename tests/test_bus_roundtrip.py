"""总线进程内往返测试：起服务端 → 客户端连接 → 双向收发 → 错误 token 被拒。

跑法::

    cd app
    python tests/test_bus_roundtrip.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from shared import bus as busmod                      # noqa: E402
from shared import contracts                          # noqa: E402
from shared.contracts import Envelope, Msg            # noqa: E402

TOKEN = "test-token"


async def _scenario() -> None:
    got_from_client: list[Envelope] = []
    server = busmod.BusServer(token=TOKEN, port=0)

    async def on_msg(peer: str, env: Envelope) -> None:
        got_from_client.append(env)
        if env.type == Msg.PONG:
            await server.send(contracts.make(Msg.PING, seq=2), peer=peer)

    server.on_client_message = on_msg
    port = await server.start()
    assert port > 0

    # 1) 正确 token：握手成功
    client = busmod.BusClient(token=TOKEN, port=port, peer="unit-test")
    runner = asyncio.create_task(client.run())
    await asyncio.wait_for(client.connected.wait(), timeout=5)
    print("  PASS  handshake with valid token")

    # 2) host -> pet
    await server.send(contracts.make(Msg.PING, seq=1))
    env = await asyncio.wait_for(client.inbox.get(), timeout=5)
    assert env.type == Msg.PING and env.payload["seq"] == 1, env
    print("  PASS  host -> pet delivery")

    # 3) pet -> host（含一次往返回环）
    await client.send(contracts.make(Msg.PONG, seq=1))
    pong = await asyncio.wait_for(client.inbox.get(), timeout=5)
    assert pong.type == Msg.PING and pong.payload["seq"] == 2, pong
    assert any(e.type == Msg.PONG for e in got_from_client)
    print("  PASS  pet -> host delivery + reply loop")

    # 4) LATEST_ONLY 合并：连发 100 帧口型，队列只留最后一条
    for i in range(100):
        await server.send(contracts.pet_lip("mashiro", i / 100.0, 0.0))
    await asyncio.sleep(0.2)
    lip = await asyncio.wait_for(client.inbox.get(), timeout=5)
    assert lip.type == Msg.PET_LIP
    assert abs(lip.payload["level"] - 0.99) < 1e-6, lip.payload
    print("  PASS  latest-only coalescing (100 frames -> last one)")

    # 4b) 回归：阻塞中的消费者必须被 LATEST_ONLY 唤醒
    #     2026-11 的真 bug：put() 只更新 _latest 不唤醒，导致纯口型流被饿死
    #     （实测 797 帧 pet.lip → pet 侧收到 0 帧）。这条测试在旧实现上会超时。
    waiter = asyncio.create_task(client.inbox.get())
    await asyncio.sleep(0.1)                      # 让它真正阻塞在 get() 上
    for i in range(5):
        await server.send(contracts.pet_lip("mashiro", (i + 1) / 10.0, 0.0))
        await asyncio.sleep(0.03)
    got = await asyncio.wait_for(waiter, timeout=3)
    assert got.type == Msg.PET_LIP, got
    assert got.payload["level"] > 0, got.payload
    print(f"  PASS  blocked consumer woken by LATEST_ONLY (level={got.payload['level']:.2f})")

    # 5) 错误 token：握手被拒、不进 clients
    bad = busmod.BusClient(token="wrong", port=port, peer="evil")
    bad_task = asyncio.create_task(bad.run())
    await asyncio.sleep(0.5)
    assert "evil" not in server.clients
    await bad.close()
    bad_task.cancel()
    print("  PASS  wrong token rejected")

    await client.close()
    runner.cancel()
    for t in (runner, bad_task):
        try:
            await t
        except (asyncio.CancelledError, Exception):   # noqa: BLE001
            pass
    await server.stop()


def test_bus_roundtrip() -> None:
    asyncio.run(_scenario())


def main() -> int:
    try:
        asyncio.run(_scenario())
    except AssertionError as exc:
        print("  FAIL ", exc)
        return 1
    print("bus tests: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
