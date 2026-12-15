"""FS-18 人物关系图谱存储 —— 两张表的结构定义。

与 FS-17（章级档案）同构：**原始观察一张表，聚合状态一张表**。

- :data:`TABLE_CHAPTER_RELATIONS` 存**章级原始观察**：
  一章 × 一对人 × 一次变化，可被整章重跑替换；
- :data:`TABLE_CHARACTER_RELATIONS` 存**状态区间**：
  ``from_chapter … until_chapter``，是图快照与合并的读取来源。

两级分开的理由和「观察项 → 事实」一样：
原始观察是**输入**（要能被重跑覆盖），状态是**派生物**（可随时重建）。
把两者混成一张表，重跑时没法区分「上一轮的状态」和「这一轮的输入」。
"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.relation import (
    RelationObservation,
    RelationState,
)
from digital_person.core.fs.database.database_base import TableDefinition

# ── 表名常量 ────────────────────────────────────────
TABLE_CHAPTER_RELATIONS = "chapter_relations"
TABLE_CHARACTER_RELATIONS = "character_relations"
TABLE_BOOK_RELATIONS = "book_relations"

ALL_TABLES: tuple[str, ...] = (
    TABLE_CHAPTER_RELATIONS,
    TABLE_CHARACTER_RELATIONS,
    TABLE_BOOK_RELATIONS,
)

# ── DDL ─────────────────────────────────────────────
# 章级原始观察。没有外键：与 chapter_observations 保持一致
# （删除由 store 的级联方法负责，而不是 SQL 级联）。
CHAPTER_RELATIONS_DDL = """
CREATE TABLE IF NOT EXISTS chapter_relations (
    relation_id         TEXT PRIMARY KEY,
    character_id        TEXT NOT NULL,
    material_id         TEXT NOT NULL,
    chapter_no          INTEGER NOT NULL DEFAULT 0,
    chapter_title       TEXT NOT NULL DEFAULT '',
    source_name         TEXT NOT NULL DEFAULT '',
    source_character_id TEXT,
    target_name         TEXT NOT NULL,
    target_character_id TEXT,
    relation_type       TEXT NOT NULL DEFAULT 'other',
    label               TEXT NOT NULL DEFAULT '',
    attitude            TEXT NOT NULL DEFAULT '',
    polarity            TEXT NOT NULL DEFAULT 'neutral',
    change_kind         TEXT NOT NULL DEFAULT 'sustained',
    basis               TEXT NOT NULL DEFAULT 'other',
    summary             TEXT NOT NULL DEFAULT '',
    quote               TEXT NOT NULL DEFAULT '',
    scene_id            TEXT NOT NULL DEFAULT '',
    strength            TEXT NOT NULL DEFAULT 'certain',
    created_at          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chrel_char_order
    ON chapter_relations(character_id, material_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_chrel_pair
    ON chapter_relations(character_id, material_id, target_name);
"""

# 状态区间。``until_chapter IS NULL`` = 到书末仍未结束。
# 不用 -1 之类哨兵值：NULL 才是 SQL 里「未结束」的语义，
# 前端也少一次翻译。
CHARACTER_RELATIONS_DDL = """
CREATE TABLE IF NOT EXISTS character_relations (
    state_id            TEXT PRIMARY KEY,
    character_id        TEXT NOT NULL,
    material_id         TEXT NOT NULL,
    source_name         TEXT NOT NULL DEFAULT '',
    source_character_id TEXT,
    target_name         TEXT NOT NULL,
    target_character_id TEXT,
    relation_type       TEXT NOT NULL DEFAULT 'other',
    label               TEXT NOT NULL DEFAULT '',
    attitude            TEXT NOT NULL DEFAULT '',
    polarity            TEXT NOT NULL DEFAULT 'neutral',
    change_kind         TEXT NOT NULL DEFAULT 'formed',
    basis               TEXT NOT NULL DEFAULT 'other',
    summary             TEXT NOT NULL DEFAULT '',
    from_chapter        INTEGER NOT NULL DEFAULT 0,
    until_chapter       INTEGER,
    evidence            TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_crel_char_work
    ON character_relations(character_id, material_id);
CREATE INDEX IF NOT EXISTS idx_crel_span
    ON character_relations(character_id, material_id, from_chapter, until_chapter);
"""


# 书级关系图谱：**每本书一份**，已经归并好（去重、别名、家族称谓），
# 不挂在某个扫描主体下。前端图谱和合并预览都读这张表。
BOOK_RELATIONS_DDL = """
CREATE TABLE IF NOT EXISTS book_relations (
    state_id            TEXT PRIMARY KEY,
    material_id         TEXT NOT NULL,
    source_name         TEXT NOT NULL,
    source_character_id TEXT,
    target_name         TEXT NOT NULL,
    target_character_id TEXT,
    relation_type       TEXT NOT NULL DEFAULT 'other',
    label               TEXT NOT NULL DEFAULT '',
    attitude            TEXT NOT NULL DEFAULT '',
    polarity            TEXT NOT NULL DEFAULT 'neutral',
    change_kind         TEXT NOT NULL DEFAULT 'formed',
    basis               TEXT NOT NULL DEFAULT 'other',
    summary             TEXT NOT NULL DEFAULT '',
    from_chapter        INTEGER NOT NULL DEFAULT 0,
    until_chapter       INTEGER,
    evidence            TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_brel_material
    ON book_relations(material_id);
CREATE INDEX IF NOT EXISTS idx_brel_pair
    ON book_relations(material_id, source_name, target_name);
CREATE INDEX IF NOT EXISTS idx_brel_span
    ON book_relations(material_id, from_chapter, until_chapter);
"""

# ── 行 ↔ 模型 ────────────────────────────────────────
def row_to_relation_observation(row: Any) -> RelationObservation:
    """``chapter_relations`` 一行 → :class:`RelationObservation`。"""
    return RelationObservation(
        relation_id=row["relation_id"],
        character_id=row["character_id"],
        material_id=row["material_id"],
        chapter_no=row["chapter_no"],
        chapter_title=row["chapter_title"],
        source_name=row["source_name"] or "",
        source_character_id=row["source_character_id"],
        target_name=row["target_name"],
        target_character_id=row["target_character_id"],
        relation_type=row["relation_type"] or "other",
        label=row["label"] or "",
        attitude=row["attitude"] or "",
        polarity=row["polarity"] or "neutral",
        change_kind=row["change_kind"] or "sustained",
        basis=row["basis"] or "other",
        summary=row["summary"] or "",
        quote=row["quote"] or "",
        scene_id=row["scene_id"] or "",
        strength=row["strength"] or "certain",
        created_at=row["created_at"] or "",
    )


def row_to_relation_state(row: Any) -> RelationState:
    """``character_relations`` 一行 → :class:`RelationState`。"""
    return RelationState(
        state_id=row["state_id"],
        character_id=row["character_id"],
        material_id=row["material_id"],
        source_name=row["source_name"] or "",
        source_character_id=row["source_character_id"],
        target_name=row["target_name"],
        target_character_id=row["target_character_id"],
        relation_type=row["relation_type"] or "other",
        label=row["label"] or "",
        attitude=row["attitude"] or "",
        polarity=row["polarity"] or "neutral",
        change_kind=row["change_kind"] or "formed",
        basis=row["basis"] or "other",
        summary=row["summary"] or "",
        from_chapter=int(row["from_chapter"] or 0),
        until_chapter=(
            None if row["until_chapter"] is None else int(row["until_chapter"])
        ),
        evidence=json.loads(row["evidence"] or "[]"),
        created_at=row["created_at"] or "",
    )


def row_to_book_state(row: Any) -> RelationState:
    """``book_relations`` 一行 → :class:`RelationState`（不带扫描主体）。"""
    return RelationState(
        state_id=row["state_id"],
        character_id="",
        material_id=row["material_id"],
        source_name=row["source_name"] or "",
        source_character_id=row["source_character_id"],
        target_name=row["target_name"] or "",
        target_character_id=row["target_character_id"],
        relation_type=row["relation_type"] or "other",
        label=row["label"] or "",
        attitude=row["attitude"] or "",
        polarity=row["polarity"] or "neutral",
        change_kind=row["change_kind"] or "formed",
        basis=row["basis"] or "other",
        summary=row["summary"] or "",
        from_chapter=int(row["from_chapter"] or 0),
        until_chapter=(
            None if row["until_chapter"] is None else int(row["until_chapter"])
        ),
        evidence=json.loads(row["evidence"] or "[]"),
        created_at=row["created_at"] or "",
    )


# ── 表登记 ──────────────────────────────────────────
RELATION_TABLES: tuple[TableDefinition, ...] = (
    TableDefinition(
        TABLE_CHAPTER_RELATIONS,
        CHAPTER_RELATIONS_DDL,
        row_to_relation_observation,
    ),
    TableDefinition(
        TABLE_CHARACTER_RELATIONS,
        CHARACTER_RELATIONS_DDL,
        row_to_relation_state,
    ),
    TableDefinition(
        TABLE_BOOK_RELATIONS,
        BOOK_RELATIONS_DDL,
        row_to_book_state,
    ),
)
