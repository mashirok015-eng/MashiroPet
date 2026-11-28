"""点击手势门（D-056）：**本地点击反应延迟执行，双击窗口内取消**。

为什么需要它
------------
用户真机反馈（2026-11-20 12:42）：双击角色面部想开聊天窗 → 表情却变成「生气/kime」，
几秒后又变成「无表情待机」。
根因是双击 = **两次真实点击**，每一次都会走 `ActExecutor.on_click` 本地点击反应
（`surprised` 动作 + `kime01` 表情 hold 5s），第二击再把 hold 续上 →
视觉上被「surprised 末帧 + kime」锁住约 10s（hold 上限）。

修法（directive D-056 方向 A）
----------------------------
1. `pet.hit` **立即**发（host 的 450ms 双击判定不受影响，双击仍能开聊天窗）；
2. 本地点击反应**延迟** `CLICK_REACTION_DELAY_MS` 再播：
   - 窗口期内收到双击回调 → 取消第一击的反应 → 双击**零视觉副作用**；
   - 窗口期内没有第二击 → 按单击处理，正常播一次点击反应。
3. 本模块**不依赖 Qt**：`schedule` 由调用方注入（Qt 里是 `QTimer.singleShot`，
   单测里是假时钟），所以手势时序可以被确定性断言。

线程纪律：只允许在 Qt 主线程调用（由 `pet/window.py` 保证）。
"""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger("pet.click")

__all__ = ["CLICK_REACTION_DELAY_MS", "DeferredClickReactor"]

#: 单击本地反应延迟（ms）：directive D-056 建议 250–300；取中值。
#: 要 > 双击两击的典型间隔（用户真机证据是 65ms），又要小到单击不觉得卡。
CLICK_REACTION_DELAY_MS = 280


class DeferredClickReactor:
    """双击/单击手势门：延迟播本地点击反应，双击取消。

    用法（`pet/window.py`）::

        reactor = DeferredClickReactor(react, schedule=QTimer.singleShot)
        # 单击回调（第一次 release）：
        reactor.click(x, y, area)          # → 约 280ms 后 react(x, y, area)
        # 双击回调（第二次 press）：
        reactor.double_click()             # → 取消上面那次待决反应

    ``react(x, y, area)`` 是真正播本地点击反应的函数（窗口里接到
    `PetBridge.react_hit`）。``schedule(delay_ms, fn)`` 负责延时执行。
    """

    def __init__(
        self,
        react: Callable[[float, float, str], Any],
        *,
        schedule: Callable[[int, Callable[[], None]], Any],
        delay_ms: int = CLICK_REACTION_DELAY_MS,
    ) -> None:
        self._react = react
        self._schedule = schedule
        self._delay_ms = max(0, int(delay_ms))
        #: 自增序号：定时器回调先比对序号，被取消/被后续手势顶掉的旧回调直接作废。
        self._seq = 0
        #: 待决的单击 (x, y, area)；None = 没有待决反应
        self._pending: tuple[float, float, str] | None = None
        # 统计（自证/单测看这两个数）
        self.fired = 0
        self.cancelled = 0

    # ------------------------------------------------------------------ #
    # 外部手势回调
    # ------------------------------------------------------------------ #
    def click(self, x: float, y: float, area: str = "") -> bool:
        """登记一次单击，安排在 `delay_ms` 后播反应。

        返回 ``True`` = 已登记（等待期内没有别的点击）；
        如果**已有一个待决单击**（说明两击落在手势窗口内、OS 没判成双击的边界情况），
        把新的这一击当作双击的第二击：取消待决反应、不再排新的，返回 ``False``。
        """
        if self._pending is not None:
            self._pending = None
            self._seq += 1                             # 作废在飞定时器
            self.cancelled += 1
            log.info("[pet.click] 手势窗口内第二次单击 → 取消点击反应（双击语义）")
            return False
        self._seq += 1
        seq = self._seq
        self._pending = (float(x), float(y), str(area or ""))
        self._schedule(self._delay_ms, lambda s=seq: self._fire(s))
        return True

    def double_click(self) -> bool:
        """双击手势（第二次 press）：取消还没执行的单击反应。

        返回 ``True`` = 确实取消了一次（双击零视觉副作用）；``False`` = 本来就没有待决反应。
        """
        if self._pending is None:
            return False
        self._pending = None
        self._seq += 1
        self.cancelled += 1
        log.info("[pet.click] 双击手势 → 取消待决的点击反应（不播 surprised/kime01）")
        return True

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    @property
    def pending(self) -> tuple[float, float, str] | None:
        """当前待决的单击（自证/单测用；None = 空闲）。"""
        return self._pending

    def _fire(self, seq: int) -> None:
        if seq != self._seq or self._pending is None:
            return                                     # 已取消 / 已被后续手势顶掉
        x, y, area = self._pending
        self._pending = None
        self.fired += 1
        self._react(x, y, area)
