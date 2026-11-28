# -*- coding: utf-8 -*-
"""MashiroPet 打包工具（V1）：模型包 / 语音包 build-install-verify。

入口
----
* ``python tools/pack.py <model|voice> <build|verify|install> ...``
* ``python -m tools.packaging.cli ...``（等价）

设计文档：``docs/design-packaging.md``；变更说明：``docs/progress-packaging.md``。
"""

from __future__ import annotations

__all__ = [
    "GENERATOR",
    "__version__",
    "MODEL_PACKAGE_SCHEMA",
    "VOICE_PACKAGE_SCHEMA",
]

__version__ = "1.0.0"

#: 写进清单 generator 字段的标识
GENERATOR = f"MashiroPet/tools/pack.py {__version__}"

#: 清单 schema 标识（与 schemas/*.schema.json 的 const 一致）
MODEL_PACKAGE_SCHEMA = "mashiropet.model-package/v1"
VOICE_PACKAGE_SCHEMA = "mashiropet.voice-package/v1"
