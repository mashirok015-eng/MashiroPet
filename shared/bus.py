"""本地总线：host 起服务端，pet 连上来；一行一条 JSON（见 ``contracts``）。

设计取舍（ADR-011）
------------------
M0 骨架**不引第三方依赖**：用 ``asyncio`` + 换行分隔 JSON 跑在 127.0.0.1。
Envelope 语义与未来的 WebSocket 版完全一致，``Transport`` 边界留在这里：
换成 ``websockets`` 只改 ``_ServerProtocol`` / ``_ClientProtocol`` 的读写两处，
上层（host/pet 的业务代码）一行不动。

鉴权
----
握手第一条必须是 ``hello``，带 ``token``（从配置或环境变量读）。
token 不对 → 回 ``error`` 并断开。这不是要防住本机恶意进程（防不住），
是为了防止「误连到别人的端口」和「浏览器/别的程序乱发消息」。

背压与丢弃
----------
``LATEST_ONLY``（目前只有 ``pet.lip``）在**接收侧**合并：队列里只保留最新一条，
消费慢时丢旧的无害。其它类型不丢。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import contracts
from .contracts import Envelope, Msg, ProtocolError

log = logging.getLogger("bus")

DEFAULT_TOKEN = "bandoripet-local"
ENV_TOKEN = "BANDORIPET_BUS_TOKEN"


def bus_token(explicit: str | None = None) -> str:
    return (explicit or os.environ.get(ENV_TOKEN) or DEFAULT_TOKEN).strip() or DEFAULT_TOKEN


# --------------------------------------------------------------------------- #
# 接收队列：支持「只留最新」的合并
# --------------------------------------------------------------------------- #
class LatestQueue:
    """asyncio 队列 + LATEST_ONLY 合并。

    ``LATEST_ONLY``（目前只有 ``pet.lip``）在**接收侧**合并：消费慢时只处理最后一帧。

    **2026-11 修的一个真 bug**：原实现只把最新帧存进 ``_latest``、**不唤醒**阻塞在
    ``get()`` 里的消费者，于是纯口型流会被"饿死"——30 Hz 连发 30 帧，消费端一帧都拿不到，
    直到**别的消息**进来才顺手带出一帧（实测：797 帧 pet.lip → pet 侧收到 0 帧）。
    现在任何会让数据可读的动作（更新 ``_latest`` 或真正入队）都会 ``_wake.set()``。
    """

    def __init__(self, maxsize: int = 1024) -> None:
        self._q: asyncio.Queue[Envelope] = asyncio.Queue(maxsize=maxsize)
        self._latest: dict[str, Envelope] = {}
        #: 只表示「可能有新数据」，不承载数据本身；由 put() 置位、get() 消费后清除。
        self._wake = asyncio.Event()
        self.dropped = 0

    def put(self, env: Envelope) -> None:
        if env.type in contracts.LATEST_ONLY:
            self._latest[env.type] = env
            self._wake.set()
            return
        try:
            self._q.put_nowait(env)
        except asyncio.QueueFull:
            # 不该发生；宁可丢最旧的，也不要阻塞读循环
            with contextlib.suppress(asyncio.QueueEmpty):
                self._q.get_nowait()
                self.dropped += 1
            self._q.put_nowait(env)
        self._wake.set()

    def combine_latest_only(self) -> int:
        """把「只留最新」的合并进主队列；返回合并条数。"""
        n = 0
        for env in list(self._latest.values()):
            try:
                self._q.put_nowait(env)
                n += 1
            except asyncio.QueueFull:
                break
        self._latest.clear()
        return n

    async def get(self) -> Envelope:
        while True:
            self.combine_latest_only()
            try:
                return self._q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            # 先清标志、再复查一次，避免「清空之后、await 之前」到达的数据丢掉唤醒。
            self._wake.clear()
            self.combine_latest_only()
            try:
                return self._q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            await self._wake.wait()

    def get_nowait(self) -> Envelope | None:
        self.combine_latest_only()
        try:
            return self._q.get_nowait()
        except asyncio.QueueEmpty:
            return None

    def empty(self) -> bool:
        return self._q.empty() and not self._latest


# --------------------------------------------------------------------------- #
# 服务端
# --------------------------------------------------------------------------- #
class BusServer:
    """host 侧：监听 127.0.0.1，接收多个 pet 连接，可向全部或指定连接广播。"""

    def __init__(self, token: str, host: str = contracts.DEFAULT_HOST,
                 port: int = contracts.DEFAULT_PORT) -> None:
        self.token = token
        self.host = host
        self.port = port
        self._server: asyncio.AbstractServer | None = None
        self._clients: dict[str, asyncio.StreamWriter] = {}
        self.on_client_message: Callable[[str, Envelope], Awaitable[None] | None] | None = None
        self.on_client_connected: Callable[[str], Awaitable[None] | None] | None = None
        self.on_client_lost: Callable[[str], Awaitable[None] | None] | None = None

    # -- 生命周期 ---------------------------------------------------------
    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, self.host, self.port, limit=contracts.MAX_LINE_BYTES)
        assert self._server.sockets
        self.port = self._server.sockets[0].getsockname()[1]
        log.info("bus server listening on %s:%s", self.host, self.port)
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        for peer, writer in list(self._clients.items()):
            with contextlib.suppress(Exception):
                writer.close()
            self._clients.pop(peer, None)

    @property
    def clients(self) -> dict[str, asyncio.StreamWriter]:
        return dict(self._clients)

    # -- 收发 -------------------------------------------------------------
    async def send(self, env: Envelope, peer: str | None = None) -> int:
        """发给指定 peer 或全部；返回成功写入数。"""
        targets = [(peer, self._clients[peer])] if peer and peer in self._clients else list(self._clients.items())
        raw = env.to_line()
        sent = 0
        for name, writer in targets:
            try:
                writer.write(raw)
                await writer.drain()
                sent += 1
            except (ConnectionError, RuntimeError) as exc:
                log.warning("send to %s failed: %s", name, exc)
                self._drop(name)
        return sent

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = f"conn-{id(writer) & 0xffff:04x}"
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            env = Envelope.from_line(line)
            if env.type != Msg.HELLO or str(env.payload.get("token") or "") != self.token:
                writer.write(contracts.make(Msg.PET_ERROR, code="bad_token",
                                            message="hello with valid token required", fatal=True).to_line())
                await writer.drain()
                return
            peer = str(env.payload.get("peer") or peer)
            self._clients[peer] = writer
            log.info("pet connected: %s", peer)
            writer.write(contracts.make(Msg.WELCOME, session=self._session_name(), server_time=time.time()).to_line())
            await writer.drain()
            if self.on_client_connected:
                await _maybe_await(self.on_client_connected(peer))

            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    env = Envelope.from_line(line)
                except ProtocolError as exc:
                    log.warning("bad message from %s: %s", peer, exc)
                    continue
                if self.on_client_message:
                    await _maybe_await(self.on_client_message(peer, env))
        except (asyncio.TimeoutError, ConnectionError, ProtocolError, asyncio.IncompleteReadError) as exc:
            log.info("connection %s ended: %s", peer, exc)
        finally:
            self._drop(peer)
            with contextlib.suppress(Exception):
                writer.close()

    def _drop(self, peer: str) -> None:
        if self._clients.pop(peer, None) is None:
            return
        log.info("pet disconnected: %s", peer)
        if self.on_client_lost:
            with contextlib.suppress(Exception):
                res = self.on_client_lost(peer)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res)

    def _session_name(self) -> str:
        return f"BandoriPet-{abs(hash((self.host, self.port))) & 0xffffffff:08x}"


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #
class BusClient:
    """pet 侧：连 host，断线自动重连（指数退避，上限 5 s）。"""

    def __init__(self, token: str, host: str = contracts.DEFAULT_HOST,
                 port: int = contracts.DEFAULT_PORT, peer: str = "pet") -> None:
        self.token = token
        self.host = host
        self.port = port
        self.peer = peer
        self.inbox = LatestQueue()
        self.connected = asyncio.Event()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._closed = False
        self._reader_task: asyncio.Task[None] | None = None

    async def run(self) -> None:
        """连接并持续读；直到 ``close()``。"""
        delay = 0.2
        while not self._closed:
            try:
                self._reader, self._writer = await asyncio.open_connection(
                    self.host, self.port, limit=contracts.MAX_LINE_BYTES)
                self._writer.write(contracts.make(Msg.HELLO, token=self.token, peer=self.peer).to_line())
                await self._writer.drain()
                welcome = Envelope.from_line(await asyncio.wait_for(self._reader.readline(), timeout=5.0))
                if welcome.type != Msg.WELCOME:
                    log.error("handshake rejected: %s", welcome.payload)
                    self._closed = True
                    break
                log.info("connected to host: %s", welcome.payload.get("session"))
                self.connected.set()
                delay = 0.2
                while not self._closed:
                    line = await self._reader.readline()
                    if not line:
                        break
                    try:
                        self.inbox.put(Envelope.from_line(line))
                    except ProtocolError as exc:
                        log.warning("bad message from host: %s", exc)
            except (ConnectionError, OSError, asyncio.TimeoutError, ProtocolError) as exc:
                log.warning("bus connection failed: %s (retry in %.1fs)", exc, delay)
            finally:
                self.connected.clear()
                if self._writer is not None:
                    with contextlib.suppress(Exception):
                        self._writer.close()
                self._writer = None
            if self._closed:
                break
            await asyncio.sleep(delay)
            delay = min(5.0, delay * 2)

    async def send(self, env: Envelope) -> bool:
        if self._writer is None:
            return False
        try:
            self._writer.write(env.to_line())
            await self._writer.drain()
            return True
        except (ConnectionError, RuntimeError):
            return False

    async def close(self) -> None:
        self._closed = True
        self.connected.clear()
        if self._writer is not None:
            with contextlib.suppress(Exception):
                self._writer.close()
            self._writer = None


# --------------------------------------------------------------------------- #
async def _maybe_await(value: Any) -> None:
    if asyncio.iscoroutine(value) or isinstance(value, Awaitable):
        await value
