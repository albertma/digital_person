"""FS-16 扫描存储 —— 三张新表的结构定义。

与 FS-14（material_store）的关系：同属「资料存储」这一族，
共用同一个 `Database`（唯一连接、同一批事务），但表和仓储分开。

分开的理由：
`material_scenes` 是**正文的结构化视图**，`character_events` 是
**人物的行为账本**——它们的生命周期、写入模式和查询维度都跟
「资料 / 人物 / 抽取事实」不同。混在一张表模块里会让两边都别扭。
"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.scan import (
    ChapterDigest,
    ChapterDialogue,
    CharacterEvent,
    CharacterScene,
    Scene,
)
from digital_person.core.fs.database.database_base import TableDefinition

# ── 表名常量 ────────────────────────────────────────
TABLE_MATERIAL_SCENES = "material_scenes"
TABLE_CHARACTER_SCENES = "character_scenes"
TABLE_CHARACTER_EVENTS = "character_events"
TABLE_CHAPTER_DIGESTS = "chapter_digests"

ALL_TABLES: tuple[str, ...] = (
    TABLE_MATERIAL_SCENES,
    TABLE_CHARACTER_SCENES,
    TABLE_CHARACTER_EVENTS,
    TABLE_CHAPTER_DIGESTS,
)

# ── DDL ─────────────────────────────────────────────
MATERIAL_SCENES_DDL = """
CREATE TABLE IF NOT EXISTS material_scenes (
    scene_id      TEXT PRIMARY KEY,
    material_id   TEXT NOT NULL,
    chapter_no    INTEGER NOT NULL DEFAULT 0,
    chapter_title TEXT NOT NULL DEFAULT '',
    seq           INTEGER NOT NULL DEFAULT 0,
    char_start    INTEGER NOT NULL DEFAULT 0,
    char_end      INTEGER NOT NULL DEFAULT 0,
    text          TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_scenes_material_seq
    ON material_scenes(material_id, seq);
CREATE INDEX IF NOT EXISTS idx_scenes_material_chapter
    ON material_scenes(material_id, chapter_no);
"""

CHARACTER_SCENES_DDL = """
CREATE TABLE IF NOT EXISTS character_scenes (
    character_id  TEXT NOT NULL,
    scene_id      TEXT NOT NULL,
    mention_count INTEGER NOT NULL DEFAULT 0,
    confidence    TEXT NOT NULL DEFAULT 'high',
    role          TEXT NOT NULL DEFAULT 'minor',
    PRIMARY KEY (character_id, scene_id)
);
CREATE INDEX IF NOT EXISTS idx_char_scenes_scene
    ON character_scenes(scene_id);
"""

CHARACTER_EVENTS_DDL = """
CREATE TABLE IF NOT EXISTS character_events (
    event_id        TEXT PRIMARY KEY,
    character_id    TEXT NOT NULL,
    material_id     TEXT NOT NULL,
    scene_id        TEXT NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    seq             INTEGER NOT NULL DEFAULT 0,
    actor           TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'action',
    target          TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    quote           TEXT NOT NULL DEFAULT '',
    outcome         TEXT NOT NULL DEFAULT '',
    time_marker     TEXT NOT NULL DEFAULT '',
    value_marker    TEXT NOT NULL DEFAULT '',
    speech_features TEXT NOT NULL DEFAULT '{}',
    attribution     TEXT NOT NULL DEFAULT 'certain',
    batch_id        TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_character_kind
    ON character_events(character_id, kind);
CREATE INDEX IF NOT EXISTS idx_events_character_order
    ON character_events(character_id, chapter_no, seq);
CREATE INDEX IF NOT EXISTS idx_events_material_scene
    ON character_events(material_id, scene_id);
"""

CHAPTER_DIGESTS_DDL = """
CREATE TABLE IF NOT EXISTS chapter_digests (
    digest_id       TEXT PRIMARY KEY,
    character_id    TEXT NOT NULL,
    material_id     TEXT NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    chapter_title   TEXT NOT NULL DEFAULT '',
    story           TEXT NOT NULL DEFAULT '',
    dialogue        TEXT NOT NULL DEFAULT '[]',
    actions         TEXT NOT NULL DEFAULT '[]',
    outcome         TEXT NOT NULL DEFAULT '',
    scenes          TEXT NOT NULL DEFAULT '[]',
    events          TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT NOT NULL DEFAULT '',
    cache_key       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_digests_character_order
    ON chapter_digests(character_id, material_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_digests_cache
    ON chapter_digests(character_id, material_id, cache_key);
"""


# ── 行 ↔ 模型 ────────────────────────────────────────
def row_to_digest(row: Any) -> ChapterDigest:
    return ChapterDigest(
        digest_id=row["digest_id"],
        character_id=row["character_id"],
        material_id=row["material_id"],
        chapter_no=row["chapter_no"],
        chapter_title=row["chapter_title"],
        story=row["story"],
        dialogue=[
            ChapterDialogue(**d) for d in json.loads(row["dialogue"] or "[]")
        ],
        actions=json.loads(row["actions"] or "[]"),
        outcome=row["outcome"],
        scenes=json.loads(row["scenes"] or "[]"),
        events=json.loads(row["events"] or "[]"),
        created_at=row["created_at"],
        cache_key=row["cache_key"] if "cache_key" in row.keys() else "",
    )


def row_to_scene(row: Any) -> Scene:
    return Scene(
        scene_id=row["scene_id"],
        material_id=row["material_id"],
        chapter_no=row["chapter_no"],
        chapter_title=row["chapter_title"],
        seq=row["seq"],
        char_start=row["char_start"],
        char_end=row["char_end"],
        text=row["text"],
    )


def row_to_character_scene(row: Any) -> CharacterScene:
    return CharacterScene(
        character_id=row["character_id"],
        scene_id=row["scene_id"],
        mention_count=row["mention_count"],
        confidence=row["confidence"],
        role=row["role"],
    )


def row_to_event(row: Any) -> CharacterEvent:
    try:
        features = json.loads(row["speech_features"] or "{}")
    except (TypeError, ValueError):
        features = {}
    if not isinstance(features, dict):
        features = {}
    return CharacterEvent(
        event_id=row["event_id"],
        character_id=row["character_id"],
        material_id=row["material_id"],
        scene_id=row["scene_id"],
        chapter_no=row["chapter_no"],
        seq=row["seq"],
        actor=row["actor"],
        kind=row["kind"],
        target=row["target"],
        summary=row["summary"],
        quote=row["quote"],
        outcome=row["outcome"],
        time_marker=row["time_marker"],
        value_marker=row["value_marker"],
        speech_features=features,
        attribution=row["attribution"],
        batch_id=row["batch_id"],
        created_at=row["created_at"],
    )


SCAN_TABLES: tuple[TableDefinition, ...] = (
    TableDefinition(TABLE_MATERIAL_SCENES, MATERIAL_SCENES_DDL, row_to_scene),
    TableDefinition(TABLE_CHARACTER_SCENES, CHARACTER_SCENES_DDL, row_to_character_scene),
    TableDefinition(TABLE_CHARACTER_EVENTS, CHARACTER_EVENTS_DDL, row_to_event),
    TableDefinition(TABLE_CHAPTER_DIGESTS, CHAPTER_DIGESTS_DDL, row_to_digest),
)
