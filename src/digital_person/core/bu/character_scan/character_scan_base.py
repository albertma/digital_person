"""BU-16 深度扫描 —— 抽象契约。

五阶段流水线：

    Stage ① 结构化  scene_segmenter   正文 → 场景树（纯规则）
    Stage ② 结构化  presence_index     出场索引 + 对话归属（纯规则）
    Stage ③ 结构化  event_ledger       场景 → 事件账本（LLM）
    Stage ④ 归纳    trait_inducer      事件 → 人物要素（LLM）
    Stage ⑤ 报告    coverage           覆盖度报告

设计文档：`docs/character-scan-design.md`
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.scan import (
    CharacterEvent,
    CharacterScene,
    Scene,
    ScanCoverage,
    SpeakerLine,
)


class SceneSegmenterBase(ABC):
    """Stage ① 契约。"""

    @abstractmethod
    def segment(
        self, material_id: str, text: str
    ) -> tuple[list[Scene], str]: ...


class PresenceIndexBase(ABC):
    """Stage ② 契约。"""

    @abstractmethod
    def aliases(self, character_id: str) -> list[str]: ...

    @abstractmethod
    def speaker_lines(
        self, scenes: list[Scene], aliases: list[str]
    ) -> dict[str, list[SpeakerLine]]: ...

    @abstractmethod
    def index(
        self, character_id: str, scenes: list[Scene], aliases: list[str]
    ) -> list[CharacterScene]: ...


class EventLedgerBase(ABC):
    """Stage ③ 契约。"""

    @abstractmethod
    async def build(
        self,
        character_id: str,
        material_id: str,
        scenes: list[Scene],
        aliases: list[str],
        speaker_lines: dict[str, list[SpeakerLine]],
    ) -> list[CharacterEvent]: ...


class TraitInducerBase(ABC):
    """Stage ④ 契约。"""

    @abstractmethod
    async def induce(
        self, character_id: str, events: list[CharacterEvent]
    ) -> dict[str, list[dict[str, Any]]]: ...


class CoverageBase(ABC):
    """Stage ⑤ 契约。"""

    @abstractmethod
    def build(
        self,
        material_id: str,
        title: str,
        scenes: list[Scene],
        character_scenes: list[CharacterScene],
        events: list[CharacterEvent],
        dimensions: dict[str, list[dict[str, Any]]],
    ) -> ScanCoverage: ...
