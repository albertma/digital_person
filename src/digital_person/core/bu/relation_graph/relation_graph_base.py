"""BU-18 人物关系图谱 —— 契约层。

只声明「有什么」，不声明「怎么做」。
实现层见 :mod:`digital_person.core.bu.relation_graph.relation_graph`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

from digital_person.contracts.relation import (
    RelationAggregateResult,
    RelationObservation,
)


class RelationGraphBase(ABC):
    """关系聚合器：章级观察 → 状态区间。"""

    @abstractmethod
    def aggregate(
        self,
        rows: list[RelationObservation],
        canonicalize: Callable[[str], str] | None = None,
        default_source: str = "",
    ) -> RelationAggregateResult:
        """把一章章的观察聚合成关系状态。

        ``canonicalize`` 把名字归一到规范称呼（同名合并用）；
        ``default_source`` 是没填 source 的旧数据的兜底（视角人物）。
        """
