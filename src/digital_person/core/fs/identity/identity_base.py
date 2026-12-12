"""FS-08 身份与会话 —— 抽象契约层。

默认实现见 `identity.py`。
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ParticipationMode(StrEnum):
    """参与模式（IS-04）。"""

    OBSERVER = "observer"  # 观察者
    PLAYER = "player"  # 扮演某个角色
    DIRECTOR = "director"  # 导演
    HYBRID = "hybrid"  # 混合


@dataclass
class Principal:
    """已认证主体。"""

    user_id: str
    roles: list[str] = field(default_factory=list)

    def has(self, role: str) -> bool:
        return role in self.roles


@dataclass
class Session:
    """会话。"""

    session_id: str
    user_id: str
    mode: ParticipationMode = ParticipationMode.OBSERVER
    player_character_id: str | None = None
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


class IdentityServiceBase(ABC):
    """身份与会话契约。"""

    @abstractmethod
    def authenticate(self, api_key: str) -> Principal:
        """认证并返回主体。"""

    @abstractmethod
    def open_session(
        self,
        user_id: str,
        mode: ParticipationMode = ParticipationMode.OBSERVER,
        player_character_id: str | None = None,
    ) -> Session:
        """开启会话。"""

    @abstractmethod
    def get_session(self, session_id: str) -> Session | None:
        """按 id 取会话。"""

    @abstractmethod
    def set_mode(self, session_id: str, mode: ParticipationMode) -> Session:
        """切换会话的参与模式。"""
