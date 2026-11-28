#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""MashiroPet 打包统一入口（模型包 / 语音包 / 便携版预检）。

用法::

    .venv\\Scripts\\python.exe tools\\pack.py --help
    .venv\\Scripts\\python.exe tools\\pack.py model build --src resources\\models_patched\\mashiro --format both
    .venv\\Scripts\\python.exe tools\\pack.py model verify dist\\mashiro-models-1.0.0.modelpkg.zip
    .venv\\Scripts\\python.exe tools\\pack.py model install dist\\mashiro-models-1.0.0.modelpkg.zst --dest resources\\models_patched
    .venv\\Scripts\\python.exe tools\\pack.py voice build --voice-id mashiro
    .venv\\Scripts\\python.exe tools\\pack.py voice install dist\\mashiro-voice-1.0.0.voicepkg.zip

设计文档：``docs/design-packaging.md``；变更说明：``docs/progress-packaging.md``。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.packaging.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
