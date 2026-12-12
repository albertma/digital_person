"""FS-14 资料存储 —— 表定义（model 层）。

资料相关的表在这里登记到**数据库模块**的模型登记簿，
由 `Database.initialize()` 统一建表。

业务模块只声明"我有哪些表"，不自己建表——
这样多个业务模块的表能按依赖顺序统一落地，
迁移时也只有一个地方知道有哪些表。
"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.library import (
    CharacterEntry,
    ExtractedFact,
    Material,
    MaterialChunk,
)
from digital_person.core.fs.database.database_base import TableDefinition

# ── 表名 ───────────────────────────────────────────
TABLE_CHARACTERS = "characters"
TABLE_MATERIALS = "materials"
TABLE_MATERIAL_CHARACTERS = "material_characters"
TABLE_MATERIAL_CHUNKS = "material_chunks"
TABLE_MATERIAL_FACTS = "material_facts"

ALL_TABLES = (
    TABLE_CHARACTERS,
    TABLE_MATERIALS,
    TABLE_MATERIAL_CHARACTERS,
    TABLE_MATERIAL_CHUNKS,
    TABLE_MATERIAL_FACTS,
)


# ── 行 → 实体 ─────────────────────────────────────
def row_to_character(row: Any) -> CharacterEntry:
    return CharacterEntry(
        character_id=row["character_id"],
        name=row["name"],
        role=row["role"],
        nation=row["nation"],
        aliases=json.loads(row["aliases"] or "[]"),
        source_works=json.loads(row["source_works"] or "[]"),
        author=row["author"],
        notes=row["notes"],
        status=row["status"],
        card_id=row["card_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_material(row: Any) -> Material:
    return Material(
        material_id=row["material_id"],
        title=row["title"],
        author=row["author"],
        category=row["category"],
        nation=row["nation"],
        year=row["year"],
        language=row["language"],
        word_count=int(row["word_count"] or 0),
        file_name=row["file_name"],
        file_path=row["file_path"],
        content=row["content"],
        summary=row["summary"],
        summary_evidence=json.loads(_row_value(row, "summary_evidence", "[]")),
        status=row["status"],
        origin=row["origin"] if "origin" in row.keys() else "library",
        chunk_count=int(row["chunk_count"] or 0),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_chunk(row: Any) -> MaterialChunk:
    return MaterialChunk(
        chunk_id=row["chunk_id"],
        material_id=row["material_id"],
        ordinal=int(row["ordinal"]),
        text=row["text"],
        created_at=row["created_at"],
    )


def row_to_fact(row: Any) -> ExtractedFact:
    return ExtractedFact(
        fact_id=row["fact_id"],
        material_id=row["material_id"],
        character_id=row["character_id"],
        work_id=row["material_id"],
        category=row["category"],
        title=row["title"],
        detail=row["detail"],
        evidence=json.loads(row["evidence"] or "[]"),
        source_kind=_row_value(row, "source_kind", "work"),
        created_at=row["created_at"],
    )


def _row_value(row: Any, key: str, default: str) -> str:
    """安全地取一列——旧库可能还没这列（迁移前）。"""
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return value if value else default


def row_to_vector(row: Any) -> list[float]:
    """从分块行里取出向量。"""
    return json.loads(row["vector"] or "[]")


# ── DDL ───────────────────────────────────────────
# 人物条目：手工添加的人物（草稿区，发布后才是运行时真相源）
CHARACTERS_DDL = """
CREATE TABLE IF NOT EXISTS characters (
    character_id TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    role         TEXT,
    nation       TEXT,
    aliases      TEXT NOT NULL DEFAULT '[]',
    source_works TEXT NOT NULL DEFAULT '[]',
    author       TEXT,
    notes        TEXT,
    status       TEXT NOT NULL DEFAULT 'draft',
    card_id      TEXT,
    created_at   TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL DEFAULT ''
);
"""

# 资料：内容唯一存放处（书籍 / 文章 / 剧本 / 粘贴的正文）
MATERIALS_DDL = """
CREATE TABLE IF NOT EXISTS materials (
    material_id TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    author      TEXT,
    category    TEXT NOT NULL DEFAULT 'book',
    nation      TEXT,
    year        TEXT,
    language    TEXT,
    word_count  INTEGER NOT NULL DEFAULT 0,
    file_name   TEXT,
    file_path   TEXT,
    content     TEXT NOT NULL DEFAULT '',
    summary     TEXT,
    summary_evidence TEXT NOT NULL DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'uploaded',
    origin      TEXT NOT NULL DEFAULT 'library',
    chunk_count INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_materials_category ON materials(category);
"""

# 资料 ↔ 人物：多对多
# 注意：character_id **不加外键**。
# characters 表只存「手工添加的草稿人物」，
# 而内置示例人物（福尔摩斯等）住在卡库里、不在这张表里。
# 加了外键就会导致无法把书关联到示例人物上。
# 删除人物时由仓储层显式清理关联（见 repo.delete_character）。
MATERIAL_CHARACTERS_DDL = """
CREATE TABLE IF NOT EXISTS material_characters (
    material_id  TEXT NOT NULL,
    character_id TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (material_id, character_id),
    FOREIGN KEY (material_id) REFERENCES materials(material_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_mc_character ON material_characters(character_id);
"""

# 分块：RAG 检索单元（vector 存 JSON 浮点数组）
MATERIAL_CHUNKS_DDL = """
CREATE TABLE IF NOT EXISTS material_chunks (
    chunk_id    TEXT PRIMARY KEY,
    material_id TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    vector      TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (material_id) REFERENCES materials(material_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_chunks_material ON material_chunks(material_id);
"""

# 抽取事实：性格 / 案例 / 知识 / 经验 / 语言习惯 / 思维习惯（每条都带原文依据）
MATERIAL_FACTS_DDL = """
CREATE TABLE IF NOT EXISTS material_facts (
    fact_id      TEXT PRIMARY KEY,
    material_id  TEXT,
    character_id TEXT NOT NULL,
    category     TEXT NOT NULL,
    title        TEXT NOT NULL,
    detail       TEXT NOT NULL DEFAULT '',
    evidence     TEXT NOT NULL DEFAULT '[]',
    source_kind  TEXT NOT NULL DEFAULT 'work',
    created_at   TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (material_id) REFERENCES materials(material_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_facts_character ON material_facts(character_id);
CREATE INDEX IF NOT EXISTS idx_facts_material ON material_facts(material_id);
"""


# ── 表定义（登记到数据库模块） ─────────────────────
# 登记顺序 = 建表顺序：父表在前，外键指向的表才不会被拒。
MATERIAL_TABLES: tuple[TableDefinition, ...] = (
    TableDefinition(TABLE_CHARACTERS, CHARACTERS_DDL, row_to_character),
    TableDefinition(TABLE_MATERIALS, MATERIALS_DDL, row_to_material),
    TableDefinition(TABLE_MATERIAL_CHARACTERS, MATERIAL_CHARACTERS_DDL),
    TableDefinition(TABLE_MATERIAL_CHUNKS, MATERIAL_CHUNKS_DDL, row_to_chunk),
    TableDefinition(TABLE_MATERIAL_FACTS, MATERIAL_FACTS_DDL, row_to_fact),
)


def material_ddl() -> str:
    """资料相关的全部建表语句（兼容旧调用）。"""
    return "\n".join(definition.ddl for definition in MATERIAL_TABLES)
