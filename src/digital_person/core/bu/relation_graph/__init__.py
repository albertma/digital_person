"""BU-18 人物关系图谱 —— 跨章聚合。

章级关系观察 → 状态区间 + 弱关系。
"""

from digital_person.core.bu.relation_graph.relation_graph import (
    RelationGraphAggregator,
    normalize_target,
)
from digital_person.core.bu.relation_graph.relation_graph_base import (
    RelationGraphBase,
)

__all__ = [
    "RelationGraphAggregator",
    "RelationGraphBase",
    "normalize_target",
]
