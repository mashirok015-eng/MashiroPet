"""Qt ↔ asyncio 接缝（ADR-012 的落地件，S2 与 S6 共用）。

为什么要有这个文件
------------------
`pet` 与 `host` 都是「Qt 主线程 + 后台 asyncio 事件循环」的结构：

* Qt 主线程：`paintGL`、窗口事件、气泡、动作执行 —— **渲染器与 Lua 运行时只准在这个线程碰**（ARCHITECTURE §3.2）。
* 后台线程：总线读循环、心跳、重连。业务代码不该关心线程细节。

两边只通过两种东西说话，就是本文件的两个类：

1. :class:`AsyncLoopThread` —— 在后台线程跑 asyncio 循环；主线程用 :meth:`submit` 投递协程。
2. :class:`Mailbox` —— 线程安全单向队列：async 侧 :meth:`put`，主线程定时器 :meth:`drain`。

用法（pet 侧）::

    loop = AsyncLoopThread(name="bus")
    loop.start()
    loop.submit(client.run())                    # 协程丢进后台 loop

    def on_tick():                               # 由 QTimer 每 16 ms 调用（主线程）
        for env in inbox.drain():
            apply_to_renderer(env)               # 只在主线程碰渲染器

    def on_bus_message(env):                     # 在后台线程被调用
        inbox.put(env)                           # 只投递，不做重活

**禁止**：在 async 侧直接调用渲染器；在主线程 `await` 任何东西。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import queue
import threading
import time
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

log = logging.getLogger("loopbridge")

T = TypeVar("T")


# --------------------------------------------------------------------------- #
# 后台 asyncio 事件循环
# --------------------------------------------------------------------------- #
class AsyncLoopThread:
    """在独立 daemon 线程里跑一个 asyncio 事件循环。

    * :meth:`submit` 可以从**任意线程**调用，返回 :class:`concurrent.futures.Future`。
    * :meth:`stop` 会先取消所有任务、再停循环；带超时，绝不无限等（否则退出时会卡住 Qt）。
    * 未捕获异常走 ``on_error`` 回调（默认记日志），**不吞掉**。
    """

    def __init__(self, name: str = "async", *, on_error: Callable[[BaseException], None] | None = None) -> None:
        self.name = name
        self._on_error = on_error
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    # -- 生命周期 ---------------------------------------------------------
    def start(self, timeout: float = 5.0) -> asyncio.AbstractEventLoop:
        if self._thread is not None and self._thread.is_alive():
            assert self._loop is not None
            return self._loop
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name=f"{self.name}-loop", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError(f"asyncio loop did not start within {timeout}s")
        assert self._loop is not None
        return self._loop

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        loop.set_exception_handler(self._exception_handler)
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:                                  # noqa: BLE001
                log.debug("errors while draining tasks", exc_info=True)
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None

    def _exception_handler(self, loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        message = context.get("message") or "asyncio error"
        if exc is None:
            log.error("%s: %s", self.name, message)
            return
        self._report(exc)

    def _report(self, exc: BaseException) -> None:
        """把异常交给 ``on_error``（默认记日志）。**绝不静默吞掉**。"""
        if self._on_error is not None:
            try:
                self._on_error(exc)
                return
            except Exception:                                  # noqa: BLE001
                log.exception("%s: on_error callback failed", self.name)
        log.error("%s: %s", self.name, exc, exc_info=exc)

    def stop(self, timeout: float = 5.0) -> None:
        loop = self._loop
        if loop is None or not loop.is_running():
            self._thread = None
            return
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("%s: loop thread did not stop within %.1fs", self.name, timeout)
        self._thread = None

    # -- 互操作 -----------------------------------------------------------
    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        return self._loop

    @property
    def running(self) -> bool:
        loop = self._loop
        return bool(loop and loop.is_running())

    def submit(self, coro: Coroutine[Any, Any, T]) -> concurrent.futures.Future[T]:
        """从任意线程投递一个协程；返回的 Future 可 ``.result(timeout)``。"""
        loop = self._loop
        if loop is None or not loop.is_running():
            coro.close()                                   # 避免 "coroutine was never awaited"
            raise RuntimeError(f"{self.name}: loop is not running")
        return asyncio.run_coroutine_threadsafe(coro, loop)

    def call_threadsafe(self, fn: Callable[..., Any], *args: Any) -> None:
        """把普通函数排到 loop 线程执行（不等待结果）。"""
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError(f"{self.name}: loop is not running")
        loop.call_soon_threadsafe(fn, *args)

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        """投递一个**不等结果**的协程（fire-and-forget）。

        与 :meth:`submit` 的区别：``submit`` 把结果/异常交给返回的 Future，由调用方负责取；
        ``spawn`` 没人取，所以异常必须走 ``on_error``——否则会被静默吞掉，这是后台任务最常见的坑。
        """
        loop = self._loop
        if loop is None or not loop.is_running():
            coro.close()
            raise RuntimeError(f"{self.name}: loop is not running")
        loop.call_soon_threadsafe(lambda: loop.create_task(self._guard(coro)))

    async def _guard(self, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except BaseException as exc:                           # noqa: BLE001
            self._report(exc)


# --------------------------------------------------------------------------- #
# 线程安全单向队列
# --------------------------------------------------------------------------- #
class Mailbox:
    """线程安全单向队列：一头 async/后台线程，一头主线程定时器。

    * :meth:`put` 永不阻塞（满了丢最旧的并计数，避免把总线读循环拖死）。
    * :meth:`drain` 一次性取走最多 ``max_items`` 条，返回**有序**列表。
    """

    def __init__(self, maxsize: int = 1024) -> None:
        self._q: queue.Queue[Any] = queue.Queue(maxsize=maxsize)
        self.dropped = 0
        self.accepted = 0
        self._closed = threading.Event()

    def put(self, item: Any) -> bool:
        """投递一条；返回是否入队（False 表示被丢弃或已关闭）。"""
        if self._closed.is_set():
            return False
        try:
            self._q.put_nowait(item)
            self.accepted += 1
            return True
        except queue.Full:
            try:
                self._q.get_nowait()                       # 丢最旧
                self.dropped += 1
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(item)
                self.accepted += 1
                return True
            except queue.Full:
                self.dropped += 1
                return False

    def drain(self, max_items: int = 64) -> list[Any]:
        """取走一批（主线程调用）。"""
        out: list[Any] = []
        for _ in range(max_items):
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                break
        return out

    def close(self) -> None:
        self._closed.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def __len__(self) -> int:
        return self._q.qsize()


# --------------------------------------------------------------------------- #
# 一个常用的定时器替换品：不给 Qt 也能跑（给自证脚本用）
# --------------------------------------------------------------------------- #
class Ticker:
    """按固定间隔调用 ``fn`` 的后台线程；用于没有 QTimer 的自证脚本。

    Qt 里请用 ``QTimer.singleShot(0, ...)`` / ``QTimer`` 代替，别用这个。
    """

    def __init__(self, interval_s: float, fn: Callable[[], Any], name: str = "ticker") -> None:
        self.interval_s = max(0.001, float(interval_s))
        self.fn = fn
        self.name = name
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        next_at = time.monotonic()
        while not self._stop.is_set():
            next_at += self.interval_s
            try:
                self.fn()
            except Exception:                              # noqa: BLE001
                log.exception("%s: tick failed", self.name)
            self._stop.wait(max(0.0, next_at - time.monotonic()))

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
