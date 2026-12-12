"""FS-03 向量检索服务 —— 抽象契约层。

蒸馏证据检索 + 运行时知识/情节记忆检索。
默认的内存实现见 `vector.py`；生产可替换为 pgvector / Qdrant / Milvus。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from digital_person.contracts.character import Evidence


@dataclass
class Document:
    """一条被索引的文档。"""

    doc_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    vector: list[float] = field(default_factory=list)


@dataclass
class Hit:
    """一次检索命中的结果。"""

    doc_id: str
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_evidence(self, source: str | None = None) -> Evidence:
        """转成人物卡里的证据结构（蒸馏结果需要带出处）。"""
        return Evidence(
            quote=self.text[:300],
            source=self.metadata.get("source") or source or self.metadata.get("title", "未知出处"),
            signal=self.metadata.get("signal", "self_statement"),
            strength=self.metadata.get("strength", "canon"),
        )


class VectorIndexBase(ABC):
    """单个集合的向量索引契约。"""

    @abstractmethod
    def index(
        self, doc_id: str, text: str, metadata: dict[str, Any] | None = None
    ) -> Document:
        """写入或覆盖一条文档。"""

    @abstractmethod
    def search(self, query: str, top_k: int = 5, **filters: Any) -> list[Hit]:
        """按相似度检索，filters 为元数据过滤条件。"""


class VectorServiceBase(ABC):
    """向量服务门面契约 —— 管理多个集合。"""

    @abstractmethod
    def collection(self, name: str) -> VectorIndexBase:
        """获取（或惰性创建）一个集合索引。"""

    @abstractmethod
    def index(
        self, collection: str, doc_id: str, text: str, metadata: dict[str, Any] | None = None
    ) -> Document:
        """向指定集合写入文档。"""

    @abstractmethod
    def search(self, collection: str, query: str, top_k: int = 5, **filters: Any) -> list[Hit]:
        """在指定集合中检索。"""
