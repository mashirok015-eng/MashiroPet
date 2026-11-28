"""`pet/render/` —— 载体层的渲染实现目录。

两类文件共处一室，**导入方式故意不同**，别混：

| 文件 | 来源 | 导入方式 |
|---|---|---|
| `protocol.py`、`stub.py`、将来的 `bandori.py` | 本项目新写 | `from pet.render.protocol import Renderer`（包导入） |
| `live2d_*`、`qt_gl`、`zst_model_archive` … | 移植件，**与源码逐字一致** | 扁平名 `import live2d_lua_adapter`（调用方把本目录插进 `sys.path`） |

为什么移植件不包化：它们之间互相用扁平名 import（`from qt_gl import gl`），
包化要改几十行 import —— 那就不是「只改接缝」了，`port-notes.md` 的 diff 也会失去意义。

本文件**不产生任何副作用**（不插 sys.path、不 import PySide6），谁需要扁平导入，
谁自己 `sys.path.insert(0, <本目录>)`。
"""
