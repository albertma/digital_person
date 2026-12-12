"""FS-17 章级档案存储 —— 两张新表的结构定义。

与 FS-16（扫描存储）同族：共用同一个 `Database`（唯一连接、同一批事务），
但表和仓储分开——章级档案的生命周期、写入模式和查询维度
都跟「场景树 / 事件账本」不同。

## 为什么是两张表

- :data:`TABLE_CHAPTER_PROFILES` 存**章级主结果**：
  「故事脉络」是不可分割的大字段（平均 154 字），一行一章。
- :data:`TABLE_CHAPTER_OBSERVATIONS` 存**观察项**：
  可枚举的小条目，是跨章聚合的输入。

跨章聚合是核心操作（``GROUP BY kind, norm_title``），
观察项必须能直接被 SQL 扫——塞进 JSON 列就得拉进 Python 再聚合，
慢且没法用索引。
"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ChapterProfile,
)
from digital_person.core.fs.database.database_base import TableDefinition

# ── 表名常量 ────────────────────────────────────────
TABLE_CHAPTER_PROFILES = "character_chapter_profiles"
TABLE_CHAPTER_OBSERVATIONS = "chapter_observations"

ALL_TABLES: tuple[str, ...] = (
    TABLE_CHAPTER_PROFILES,
    TABLE_CHAPTER_OBSERVATIONS,
)

# ── DDL ─────────────────────────────────────────────
CHAPTER_PROFILES_DDL = """
CREATE TABLE IF NOT EXISTS character_chapter_profiles (
    profile_id      TEXT PRIMARY KEY,
    character_id    TEXT NOT NULL,
    material_id     TEXT NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    chapter_title   TEXT NOT NULL DEFAULT '',
    story_line      TEXT NOT NULL DEFAULT '',
    turning_point   TEXT NOT NULL DEFAULT '',
    scenes          TEXT NOT NULL DEFAULT '[]',
    coverage        TEXT NOT NULL DEFAULT '{}',
    cache_key       TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chprofiles_char_order
    ON character_chapter_profiles(character_id, material_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_chprofiles_cache
    ON character_chapter_profiles(character_id, material_id, cache_key);
"""

CHAPTER_OBSERVATIONS_DDL = """
CREATE TABLE IF NOT EXISTS chapter_observations (
    observation_id  TEXT PRIMARY KEY,
    profile_id      TEXT NOT NULL,
    character_id    TEXT NOT NULL,
    material_id     TEXT NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    kind            TEXT NOT NULL,
    title           TEXT NOT NULL,
    detail          TEXT NOT NULL DEFAULT '',
    quote           TEXT NOT NULL DEFAULT '',
    scene_id        TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL DEFAULT '',
    strength        TEXT NOT NULL DEFAULT 'certain',
    created_at      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_obs_char_kind
    ON chapter_observations(character_id, kind);
CREATE INDEX IF NOT EXISTS idx_obs_profile
    ON chapter_observations(profile_id);
CREATE INDEX IF NOT EXISTS idx_obs_chapter
    ON chapter_observations(character_id, material_id, chapter_no);
"""


# ── 行 ↔ 模型 ────────────────────────────────────────
def row_to_profile(row: Any) -> ChapterProfile:
    """``character_chapter_profiles`` 一行 → :class:`ChapterProfile`。

    观察项不在这一行里——它们在 ``chapter_observations`` 表，
    由仓储按需装配（见 ``ChapterProfileRepo.list_profiles``）。
    """
    return ChapterProfile(
        profile_id=row["profile_id"],
        character_id=row["character_id"],
        material_id=row["material_id"],
        chapter_no=row["chapter_no"],
        chapter_title=row["chapter_title"],
        story_line=row["story_line"],
        turning_point=row["turning_point"],
        scenes=json.loads(row["scenes"] or "[]"),
        coverage=json.loads(row["coverage"] or "{}"),
        cache_key=row["cache_key"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_observation(row: Any) -> ChapterObservation:
    """``chapter_observations`` 一行 → :class:`ChapterObservation`。"""
    return ChapterObservation(
        kind=row["kind"],
        title=row["title"],
        detail=row["detail"],
        quote=row["quote"],
        scene_id=row["scene_id"],
        source=row["source"],
        strength=row["strength"] or "certain",
    )


# ── 表登记 ──────────────────────────────────────────
SCAN_PROFILE_TABLES: tuple[TableDefinition, ...] = (
    TableDefinition(
        TABLE_CHAPTER_PROFILES, CHAPTER_PROFILES_DDL, row_to_profile
    ),
    TableDefinition(
        TABLE_CHAPTER_OBSERVATIONS, CHAPTER_OBSERVATIONS_DDL, row_to_observation
    ),
)
