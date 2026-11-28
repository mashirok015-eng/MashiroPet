# -*- coding: utf-8 -*-
"""校验报告：模型包 / 语音包 / 已安装目录共用。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .jsonio import PackageError

__all__ = ["VerifyReport"]


@dataclass
class VerifyReport:
    """一次校验的完整结果（错误 → 失败；警告 → 仍可用但需留意）。"""

    kind: str
    target: str
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    manifest: dict[str, Any] | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    container: str = ""

    def add_error(self, message: str) -> None:
        self.ok = False
        self.errors.append(str(message))

    def add_warning(self, message: str) -> None:
        self.warnings.append(str(message))

    def raise_if_bad(self, *, what: str | None = None) -> None:
        if self.ok and not self.errors:
            return
        label = what or self.kind or "包"
        joined = "[pack] " + label + " 校验失败：\n  - " + "\n  - ".join(self.errors)
        raise PackageError(joined)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "target": self.target,
            "ok": bool(self.ok and not self.errors),
            "container": self.container,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "stats": dict(self.stats),
            "manifest": self.manifest,
        }

    def summary(self) -> str:
        state = "OK" if self.ok and not self.errors else f"FAILED（{len(self.errors)} 个错误）"
        parts = [f"[{self.kind}] {self.target}: {state}"]
        stats = self.stats
        if "costumes" in stats:
            parts.append(
                f"{stats['costumes']} 套服装 / {stats.get('files', '?')} 个文件 / "
                f"{stats.get('bytes_human', '?')}"
            )
        elif "files" in stats:
            parts.append(f"{stats.get('files', '?')} 个文件 / {stats.get('bytes_human', '?')}")
        if self.warnings:
            parts.append(f"{len(self.warnings)} 条警告")
        return " · ".join(parts)
