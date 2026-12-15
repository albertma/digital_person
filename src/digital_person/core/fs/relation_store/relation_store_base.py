"""FS-18 人物关系图谱存储 —— 契约层。

只声明「有什么」，不声明「怎么做」。
实现层见 :mod:`digital_person.core.fs.relation_store.relation_store`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.relation import (
    RelationObservation,
    RelationState,
)


class RelationStoreBase(ABC):
    """关系图谱存储。"""

    @abstractmethod
    def replace_chapter_relations(
        self,
        character_id: str,
        material_id: str,
        chapter_no: int,
        relations: list[RelationObservation],
    ) -> int:
        """写一章的关系观察（整章替换）。"""

    @abstractmethod
    def list_chapter_relations(
        self,
        character_id: str,
        material_id: str | None = None,
        chapter_no: int | None = None,
    ) -> list[RelationObservation]:
        """列出章级关系观察。"""

    @abstractmethod
    def replace_states(
        self,
        character_id: str,
        material_id: str,
        states: list[RelationState],
    ) -> int:
        """重写一本书的全部关系状态。"""

    @abstractmethod
    def list_material_ids(self) -> list[str]:
        """有关系的书（跨扫描主体去重）。"""

    @abstractmethod
    def list_material_states(self, material_id: str) -> list[RelationState]:
        """一本书的全部关系状态（不区分是谁扫的）。"""

    @abstractmethod
    def list_scopes(self, material_id: str) -> list[dict[str, Any]]:
        """这本书被哪些人物扫描过、各有多少条状态。"""

    @abstractmethod
    def list_chapter_material_ids(self) -> list[str]:
        """有章级关系观察的书。"""

    @abstractmethod
    def list_chapter_scopes(self, material_id: str) -> list[dict[str, Any]]:
        """这本书的章级观察来自哪些扫描主体。"""

    @abstractmethod
    def list_states(
        self, character_id: str, material_id: str | None = None
    ) -> list[RelationState]:
        """列出一本书（或全部书）的关系状态。"""

    @abstractmethod
    def snapshot(
        self,
        character_id: str,
        material_id: str,
        at_chapter: int | None = None,
    ) -> list[RelationState]:
        """第 N 章时有效的状态（空 = 书末）。"""

    @abstractmethod
    def list_works(self, character_id: str) -> list[dict[str, Any]]:
        """这个人有关系的书。"""

    @abstractmethod
    def count_states(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        """状态条数。"""

    @abstractmethod
    def list_chapter_relations_for_material(
        self, material_id: str
    ) -> list[RelationObservation]:
        """一本书的全部章级观察（跨扫描主体）。"""

    @abstractmethod
    def replace_book_states(
        self, material_id: str, states: list[RelationState]
    ) -> int:
        """重写一本书的书级图谱。"""

    @abstractmethod
    def list_book_states(self, material_id: str) -> list[RelationState]:
        """读取一本书的书级图谱。"""

    @abstractmethod
    def snapshot_book(
        self, material_id: str, at_chapter: int | None = None
    ) -> list[RelationState]:
        """书级图谱在某一章时点的快照。"""

    @abstractmethod
    def list_book_material_ids(self) -> list[str]:
        """有书级图谱的书。"""

    @abstractmethod
    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部关系。"""

    @abstractmethod
    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部关系。"""
