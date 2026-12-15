"""FS-17 章级档案存储 —— 表格 + 仓储。

章节优先的人物特性提取链路的持久化层：
章级档案（故事脉络）+ 观察项（习惯 / 三观条目）+
每本书一份的分章故事摘要与总体故事流程。

详见 `docs/chapter-first-extraction-design.md`。
"""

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
from digital_person.core.fs.chapter_profile_store.chapter_profile_store import (
    ChapterProfileStore,
    chapter_profile_ddl,
    chapter_profile_migrations,
)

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
    "chapter_profile_ddl",
    "chapter_profile_migrations",
    "normalize_title_sql",
    "observation_id_for",
    "profile_id_for",
    "row_to_book_chapter_summary",
    "row_to_book_story_flow",
    "row_to_observation",
    "row_to_profile",
]
