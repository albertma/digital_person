"""FS-16 扫描存储 —— 契约层。

只声明「有什么」，不声明「怎么做」。
实现层见 :mod:`digital_person.core.fs.scan_store.scan_store`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.scan import (
    ChapterDigest,
    CharacterEvent,
    CharacterScene,
    Scene,
)


class ScanStoreBase(ABC):
    """扫描存储：场景树 / 出场索引 / 事件账本 / 章级摘要。"""

    @abstractmethod
    def replace_scenes(self, material_id: str, scenes: list[Scene]) -> int:
        """整份替换场景树。"""

    @abstractmethod
    def list_scenes(
        self, material_id: str | None = None, character_id: str | None = None
    ) -> list[Scene]:
        """按叙事顺序列出场景。"""

    @abstractmethod
    def replace_character_scenes(
        self, character_id: str, rows: list[CharacterScene]
    ) -> int:
        """整份替换出场索引。"""

    @abstractmethod
    def add_events(self, events: list[CharacterEvent]) -> int:
        """追加事件。"""

    @abstractmethod
    def list_events(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[CharacterEvent]:
        """列出事件。"""

    @abstractmethod
    def replace_digests(
        self, character_id: str, material_id: str, digests: list[ChapterDigest]
    ) -> int:
        """整份替换章级摘要。"""

    @abstractmethod
    def list_digests(
        self, character_id: str, material_id: str | None = None
    ) -> list[ChapterDigest]:
        """列出章级摘要。"""

    @abstractmethod
    def delete_events(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        """删除事件。"""

    @abstractmethod
    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部扫描痕迹。"""

    @abstractmethod
    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部扫描痕迹。"""


__all__ = ["ScanStoreBase", "Any"]
