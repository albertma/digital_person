"""BU-01 语料管理 —— 抽象契约层。

导入、切分、标注、版权元数据。
默认实现见 `corpus.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

COLLECTION = "corpus"


@dataclass
class CorpusChunk:
    """一块带出处的语料。"""

    chunk_id: str
    work: str
    author: str | None
    section: str
    text: str
    signal: str = "narrator"  # self_statement / others_view / narrator / behavior_result
    mentions: list[str] = field(default_factory=list)
    license_note: str | None = None


class CorpusServiceBase(ABC):
    """语料管理契约。"""

    @abstractmethod
    def import_work(
        self,
        work: str,
        text: str,
        author: str | None = None,
        license_note: str | None = None,
        sections: list[str] | None = None,
    ) -> list[CorpusChunk]:
        """导入一部作品并切分为带出处的块。"""

    @abstractmethod
    def annotate(self, chunk_id: str, signal: str, mentions: list[str]) -> CorpusChunk:
        """标注一块语料的信号类型与提及人物。"""

    @abstractmethod
    def chunks(self, work: str) -> list[CorpusChunk]:
        """取某部作品的全部语料块。"""
