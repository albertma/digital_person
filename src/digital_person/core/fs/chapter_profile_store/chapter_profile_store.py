"""FS-17 章级档案存储 —— 业务模块入口。

跟 FS-14 / FS-16 一样：只做两件事——**登记表** + **提供仓储**。
连接、DDL 汇总、事务边界全由数据库模块（`core/fs/database/`）掌管。

```python
db = Database("~/.digital_person/library.db")
db.register_models(CHAPTER_PROFILE_TABLES)
db.register_repo("chapter_profile", lambda: ChapterProfileRepo(db.connection))
db.initialize()
```
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.chapter_profile import (
    BookChapterSummary,
    BookStoryFlow,
    ChapterObservation,
    ChapterProfile,
)
from digital_person.core.fs.chapter_profile_store.chapter_profile_store_base import (
    ChapterProfileStoreBase,
)
from digital_person.core.fs.database.chapter_profile_model import (
    ALL_TABLES,
    BOOK_CHAPTER_SUMMARIES_DDL,
    BOOK_STORY_FLOWS_DDL,
    CHAPTER_OBSERVATIONS_DDL,
    CHAPTER_PROFILES_DDL,
    SCAN_PROFILE_TABLES,
    TABLE_BOOK_CHAPTER_SUMMARIES,
    TABLE_BOOK_STORY_FLOWS,
    TABLE_CHAPTER_OBSERVATIONS,
    TABLE_CHAPTER_PROFILES,
    row_to_book_chapter_summary,
    row_to_book_story_flow,
    row_to_observation,
    row_to_profile,
)
from digital_person.core.fs.database.chapter_profile_repo import (
    ChapterProfileRepo,
    normalize_title_sql,
    observation_id_for,
    profile_id_for,
)
from digital_person.core.fs.database.database_base import ConnectionBase

__all__ = [
    "ALL_TABLES",
    "BOOK_CHAPTER_SUMMARIES_DDL",
    "BOOK_STORY_FLOWS_DDL",
    "CHAPTER_OBSERVATIONS_DDL",
    "CHAPTER_PROFILES_DDL",
    "SCAN_PROFILE_TABLES",
    "TABLE_BOOK_CHAPTER_SUMMARIES",
    "TABLE_BOOK_STORY_FLOWS",
    "TABLE_CHAPTER_OBSERVATIONS",
    "TABLE_CHAPTER_PROFILES",
    "ChapterProfileRepo",
    "ChapterProfileStore",
    "ChapterProfileStoreBase",
    "normalize_title_sql",
    "observation_id_for",
    "profile_id_for",
    "row_to_book_chapter_summary",
    "row_to_book_story_flow",
    "row_to_observation",
    "row_to_profile",
]


def chapter_profile_ddl() -> str:
    """本模块的全部 DDL（按建表顺序）。"""
    return (
        CHAPTER_PROFILES_DDL
        + CHAPTER_OBSERVATIONS_DDL
        + BOOK_CHAPTER_SUMMARIES_DDL
        + BOOK_STORY_FLOWS_DDL
    )


def migrate_chapter_profile_columns(connection: ConnectionBase) -> None:
    """给已存在的表补列。

    新表用 ``CREATE TABLE IF NOT EXISTS`` 一次到位；
    以后加列时在这里补钩子。
    """
    if not connection.table_exists(TABLE_CHAPTER_PROFILES):
        return
    cols = connection.table_columns(TABLE_CHAPTER_PROFILES)
    if "coverage" not in cols:
        with connection.transaction():
            connection.execute(
                f"ALTER TABLE {TABLE_CHAPTER_PROFILES}"
                " ADD COLUMN coverage TEXT NOT NULL DEFAULT '{}'"
            )
    if "cache_key" not in cols:
        with connection.transaction():
            connection.execute(
                f"ALTER TABLE {TABLE_CHAPTER_PROFILES}"
                " ADD COLUMN cache_key TEXT NOT NULL DEFAULT ''"
            )


def chapter_profile_migrations() -> list:
    """章级档案模块的迁移钩子（按执行顺序）。"""
    return [migrate_chapter_profile_columns]


class ChapterProfileStore(ChapterProfileStoreBase):
    """章级档案存储门面。"""

    def __init__(self, repo: ChapterProfileRepo) -> None:
        self.repo = repo

    @property
    def connection(self) -> ConnectionBase:
        return self.repo.db

    # ── 章级档案 ───────────────────────────────
    def replace_profile(
        self, profile: ChapterProfile, observations: list[ChapterObservation]
    ) -> int:
        return self.repo.replace_profile(profile, observations)

    def get_profile(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> ChapterProfile | None:
        return self.repo.get_profile(character_id, material_id, chapter_no)

    def list_profiles_for_material(
        self, material_id: str
    ) -> list[ChapterProfile]:
        return self.repo.list_profiles_for_material(material_id)

    def list_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> list[ChapterProfile]:
        return self.repo.list_profiles(character_id, material_id)

    def delete_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        return self.repo.delete_profiles(character_id, material_id)

    # ── 书级故事摘要 / 总体故事流程 ────────────
    def upsert_book_chapter_summary(self, item: BookChapterSummary) -> None:
        return self.repo.upsert_book_chapter_summary(item)

    def list_book_chapter_summaries(
        self, material_id: str
    ) -> list[BookChapterSummary]:
        return self.repo.list_book_chapter_summaries(material_id)

    def upsert_book_story_flow(self, flow: BookStoryFlow) -> None:
        return self.repo.upsert_book_story_flow(flow)

    def get_book_story_flow(self, material_id: str) -> BookStoryFlow | None:
        return self.repo.get_book_story_flow(material_id)

    def delete_book_story(self, material_id: str) -> int:
        return self.repo.delete_book_story(material_id)

    # ── 观察项 ────────────────────────────────
    def list_observations(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
    ) -> list[ChapterObservation]:
        return self.repo.list_observations(character_id, kind, material_id)

    def list_observations_for_chapter(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> list[ChapterObservation]:
        return self.repo.list_observations_for_chapter(
            character_id, material_id, chapter_no
        )

    def count_observations(
        self, character_id: str, kind: str | None = None
    ) -> int:
        return self.repo.count_observations(character_id, kind)

    def aggregate_by_kind(
        self, character_id: str, material_id: str
    ) -> list[dict[str, Any]]:
        return self.repo.aggregate_by_kind(character_id, material_id)

    # ── 级联删除 ──────────────────────────────
    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部章级档案。"""
        return self.repo.delete_material(material_id)

    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部章级档案。"""
        return self.repo.delete_character(character_id)
