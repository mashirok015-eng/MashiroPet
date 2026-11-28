"""用户身份注入：浅仓月（配置三处，代码零改动 —— pet 原生机制）。

注入成（``ARCHITECTURE.md`` §10.3 的原文，**逐字**）：

=====================================  =====================================
配置                                   注入
=====================================  =====================================
``persona.user_name``                  ``【用户身份】\\n用户是浅仓月。``
``persona.llm_custom_system_prompt``   ``【最高优先级用户自定义系统指令】\\n…``
``persona.pov_mode=custom`` +          ``【用户视角设定】\\n…``
``persona.pov_custom_prompt``
=====================================  =====================================

> 两段 prompt 的正文（「与对话者处于恋爱交往状态……」/「浅仓月 · 偏好与关系补全」）
> 属于**配置值**，归首脑从 BandoriPet 配置迁移；本模块只负责拼装与顺序，
> 缺值时不注入空块（空块会白占 token，还会让模型以为设定被删了）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

DEFAULT_USER_NAME = "浅仓月"

TITLE_IDENTITY = "【用户身份】"
TITLE_CUSTOM = "【最高优先级用户自定义系统指令】"
TITLE_POV = "【用户视角设定】"


@dataclass
class UserIdentity:
    user_name: str = DEFAULT_USER_NAME
    custom_enabled: bool = True
    custom_prompt: str = ""
    pov_mode: str = "custom"
    pov_prompt: str = ""

    @classmethod
    def from_config(cls, cfg: Any = None) -> "UserIdentity":
        if cfg is None:
            return cls()
        name = str(cfg.get("persona.user_name", DEFAULT_USER_NAME) or "").strip()
        return cls(
            user_name=name or DEFAULT_USER_NAME,
            custom_enabled=bool(cfg.get("persona.llm_custom_system_prompt_enabled", True)),
            custom_prompt=str(cfg.get("persona.llm_custom_system_prompt", "") or "").strip(),
            pov_mode=str(cfg.get("persona.pov_mode", "custom") or "custom"),
            pov_prompt=str(cfg.get("persona.pov_custom_prompt", "") or "").strip(),
        )

    # -- 拼装 ---------------------------------------------------------------
    def custom_block(self) -> str:
        if not self.custom_enabled or not self.custom_prompt:
            return ""
        return "%s\n%s" % (TITLE_CUSTOM, self.custom_prompt)

    def identity_block(self) -> str:
        if not self.user_name:
            return ""
        return "%s\n用户是%s。" % (TITLE_IDENTITY, self.user_name)

    def pov_block(self) -> str:
        if self.pov_mode != "custom" or not self.pov_prompt:
            return ""
        return "%s\n%s" % (TITLE_POV, self.pov_prompt)

    def blocks(self) -> List[str]:
        """顺序写死：最高优先级 → 用户身份 → 用户视角设定（ARCHITECTURE §10.2 的 7/8/9）。"""
        return [b for b in (self.custom_block(), self.identity_block(), self.pov_block()) if b]

    def display_name(self) -> str:
        return self.user_name or DEFAULT_USER_NAME

    def missing(self) -> List[str]:
        """哪些不是代码能补的（给启动日志用，别静默）。"""
        miss: List[str] = []
        if not self.custom_prompt:
            miss.append("persona.llm_custom_system_prompt")
        if not self.pov_prompt:
            miss.append("persona.pov_custom_prompt")
        return miss


def build_user_identity_blocks(cfg: Any = None) -> List[str]:
    return UserIdentity.from_config(cfg).blocks()
