# -*- coding: utf-8 -*-
"""用 Python zipfile 打 zip（UTF-8 文件名，Windows 解压不乱码）。

Windows 自带 ``tar.exe -a`` 打 zip 时按本机 ANSI/OEM 代码页写文件名，含中文的
启动器/说明在别的机器上会变成乱码；``zipfile`` 会自动设置 UTF-8 标志位（bit 11）。

用法::

    python packaging/make_zip.py <src_dir> <out.zip>
"""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

FIXED_DATE = (2026, 1, 1, 0, 0, 0)


def make_zip(src: str, out: str) -> int:
    source = Path(src).resolve()
    if not source.is_dir():
        print(f"[X] source dir not found: {source}")
        return 2
    target = Path(out).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    root = source.name
    files = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(source.rglob("*")):
            rel = path.relative_to(source).as_posix()
            arcname = f"{root}/{rel}"
            if path.is_dir():
                info = zipfile.ZipInfo(arcname + "/", date_time=FIXED_DATE)
                info.external_attr = (0o40775 << 16) | 0x10
                archive.writestr(info, b"")
                continue
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            with open(path, "rb") as handle, archive.open(info, "w") as sink:
                while True:
                    block = handle.read(1 << 20)
                    if not block:
                        break
                    sink.write(block)
            files += 1
    os.replace(tmp, target)
    print(f"ZIP_OK files={files} size={target.stat().st_size} path={target}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: make_zip.py <src_dir> <out.zip>")
        raise SystemExit(2)
    raise SystemExit(make_zip(sys.argv[1], sys.argv[2]))
