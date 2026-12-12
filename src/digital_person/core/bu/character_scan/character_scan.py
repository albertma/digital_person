"""BU-16 深度扫描 —— 实现层入口。

组合各阶段部件：场景切分 / 出场索引 / 事件账本 / 章级摘要 / 归纳 / 覆盖度。
编排（起任务、SSE、结果落库）在 IS-13（``core/integration/scan.py``）。
"""

from __future__ import annotations

from digital_person.core.bu.character_scan.character_scan_base import (
    CoverageBase,
    EventLedgerBase,
    PresenceIndexBase,
    SceneSegmenterBase,
    TraitInducerBase,
)
from digital_person.core.bu.character_scan.coverage import CoverageReporter
from digital_person.core.bu.character_scan.event_ledger import EventLedger
from digital_person.core.bu.character_scan.presence_index import (
    build_aliases,
    detect_value_marker,
    find_mentions,
    find_speaker_lines,
    index_presence,
)
from digital_person.core.bu.character_scan.scene_segmenter import segment_scenes
from digital_person.core.bu.character_scan.trait_inducer import TraitInducer


class ScanPipeline(SceneSegmenterBase, PresenceIndexBase, TraitInducerBase, CoverageBase):
    """BU-16 的组合实现：把四个阶段部件绑成一个可注入的流水线。

    事件账本（EventLedger）在 IS-13 里单独装配——
    它需要 StructuredOutputService，而其余阶段是纯规则。
    """


__all__ = [
    "CoverageBase",
    "CoverageReporter",
    "ScanPipeline",
    "EventLedger",
    "EventLedgerBase",
    "PresenceIndexBase",
    "SceneSegmenterBase",
    "TraitInducer",
    "TraitInducerBase",
    "build_aliases",
    "detect_value_marker",
    "find_mentions",
    "find_speaker_lines",
    "index_presence",
    "segment_scenes",
]
