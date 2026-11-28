# -*- coding: utf-8 -*-
"""host/ui：S6 的 Qt 界面（托盘 + 聊天窗 + Qt/asyncio 桥）。

* :mod:`host.ui.app`   —— Qt 主循环 + asyncio 桥（``AsyncLoopThread`` / ``Mailbox``）
* :mod:`host.ui.chat`  —— 聊天窗（历史 + 打字框 + 流式追加 + 打断）
* :mod:`host.ui.tray`  —— 托盘与菜单（显示宠物 / 聊天窗 / 静音 / 退出）

入口是 ``python -m host.main --ui [--spawn-pet]``（见 :mod:`host.main`）。
"""

from __future__ import annotations

__all__ = ["app", "chat", "tray"]
