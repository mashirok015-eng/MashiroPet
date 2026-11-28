"""S4 记忆层：SQLite + 关系状态 + 长期记忆抽取。

分工
----
* :mod:`host.memory.db`         —— 唯一写库入口（表结构、窗口、记账）
* :mod:`host.memory.relationship` —— 关系数值/心情/记忆块（进 prompt 的「关于浅仓月，你记得的」）
* :mod:`host.memory.extractor`  —— aux 模型抽取长期记忆（+ 无模型时的纯规则兜底）
* :mod:`host.memory.accounting` —— 额外调用账本（``extra-usage.jsonl``）

纪律：本目录只被 :mod:`host.brain.turn` 调用（单一提交者）。
"""

from __future__ import annotations

__all__ = ["accounting", "db", "extractor", "relationship"]
