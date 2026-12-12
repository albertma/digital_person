"""FS-05 记忆服务 —— 抽象契约层。

分层记忆（persona / episodic / semantic / relationship）。
三级装配：近期原文窗口 → 中期摘要 → 远期向量检索。
默认实现见 `memory.py`。
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

MemoryType = Literal["episodic", "semantic", "relationship", "persona"]


@dataclass
class MemoryEntry:
    """一条记忆。"""

    entry_id: str
    scope_id: str
    type: MemoryType
    content: str
    importance: float = 0.5
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "scope_id": self.scope_id,
            "type": self.type,
            "content": self.content,
            "importance": self.importance,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
        }


class MemoryServiceBase(ABC):
    """记忆服务契约。"""

    @abstractmethod
    def append(
        self,
        scope_id: str,
        memory_type: MemoryType,
        content: str,
        importance: float = 0.5,
        metadata: dict[str, Any] | None = None,
    ) -> MemoryEntry:
        """写入一条记忆。"""

    @abstractmethod
    def recent(self, scope_id: str, limit: int | None = None) -> list[MemoryEntry]:
        """取近期记忆（原文窗口）。"""

    @abstractmethod
    def retrieve(self, scope_id: str, query: str, top_k: int = 5) -> list[MemoryEntry]:
        """按语义检索远期记忆。"""

    @abstractmethod
    def assemble(self, scope_id: str, query: str = "", top_k: int = 5) -> str:
        """装配成可直接放进 prompt 的上下文块。"""

    @abstractmethod
    def summarize(self, scope_id: str) -> str:
        """按重要度摘要。"""

    @abstractmethod
    def clear(self, scope_id: str) -> None:
        """清空某作用域的记忆。"""
