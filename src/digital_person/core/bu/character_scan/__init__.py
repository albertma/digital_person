"""BU-16 深度扫描 —— 长篇小说人物要素抽取。

把「一本书里这个人是什么样的人」这个问题，
从「关键词检索 + 一次性抽象」改成「通读 + 事件账本 + 分维度归纳」。

详见 `docs/character-scan-design.md`。
"""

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
from digital_person.core.bu.character_scan.character_scan import ScanPipeline
from digital_person.core.bu.character_scan.trait_inducer import TraitInducer

__all__ = [
    "CoverageBase",
    "CoverageReporter",
    "EventLedger",
    "EventLedgerBase",
    "PresenceIndexBase",
    "ScanPipeline",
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
