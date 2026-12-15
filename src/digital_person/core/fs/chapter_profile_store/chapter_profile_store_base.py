"""FS-17 章级档案存储 —— 契约层。

只声明「有什么」，不声明「怎么做」。
实现层见 :mod:`digital_person.core.fs.chapter_profile_store.chapter_profile_store`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.chapter_profile import (
    BookChapterSummary,
    BookStoryFlow,
    ChapterObservation,
    ChapterProfile,
)


class ChapterProfileStoreBase(ABC):
    """章级档案存储。"""

    @abstractmethod
    def replace_profile(
        self, profile: ChapterProfile, observations: list[ChapterObservation]
    ) -> int:
        """写一章的档案 + 观察项（整章替换）。"""

    @abstractmethod
    def get_profile(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> ChapterProfile | None:
        """取某人在某章的档案（缓存判定用）。"""

    @abstractmethod
    def list_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> list[ChapterProfile]:
        """列出某人的全部章级档案。"""

    @abstractmethod
    def list_observations(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
    ) -> list[ChapterObservation]:
        """列出观察项。"""

    @abstractmethod
    def list_observations_for_chapter(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> list[ChapterObservation]:
        """某一章的观察项（引文补抄场景用）。"""

    @abstractmethod
    def aggregate_by_kind(
        self, character_id: str, material_id: str
    ) -> list[dict]:
        """跨章聚合（一条 SQL）。"""

    @abstractmethod
    def list_profiles_for_material(
        self, material_id: str
    ) -> list[ChapterProfile]:
        """一本书在所有人物名下的章级档案。"""

    @abstractmethod
    def upsert_book_chapter_summary(self, item: BookChapterSummary) -> None:
        """写一本书的一章故事摘要。"""

    @abstractmethod
    def list_book_chapter_summaries(
        self, material_id: str
    ) -> list[BookChapterSummary]:
        """读取一本书的分章故事摘要。"""

    @abstractmethod
    def upsert_book_story_flow(self, flow: BookStoryFlow) -> None:
        """写一本书的总体故事流程。"""

    @abstractmethod
    def get_book_story_flow(self, material_id: str) -> BookStoryFlow | None:
        """读取一本书的总体故事流程。"""

    @abstractmethod
    def delete_book_story(self, material_id: str) -> int:
        """删掉一本书的分章摘要与总体流程。"""

    @abstractmethod
    def delete_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        """删档案（连同观察项）。"""
