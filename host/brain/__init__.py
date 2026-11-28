"""S4 大脑：一轮对话的「文字」产物。

边界（task-cards.md §2.1）
- 只写 ``host/brain/**`` 与 ``host/memory/**``；``shared/**``、``resources/**`` 只读。
- 素材是 **pet 原生人设** ``resources/characters/<中文显示名>/{A_*.md, soul.md}``；
  ``docs/inputs/persona-astrbot/compiled.md`` 是另一套结构，**不允许塞进 system**。
- 不做 80 字硬截断；篇幅由人设与 ``max_tokens`` 管。

结构照搬参照 bot（mashiro-core）的七步回合，去掉群聊相关部分：
    0 闸门 → 1 归一化落库 → 2 读快照 → 3 装配 → 4 生成
    → 5 校验 → 6 提交（单一提交者记账）→ 7 返回

对外只有两个入口（见 :mod:`host.brain.facade`）::

    async for delta in brain.handle_turn(UserTurn(text="…")): ...
    brain.interrupt()
"""

from __future__ import annotations

__all__ = [
    "facade",
    "turn",
    "types",
]
