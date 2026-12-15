"""FS-18 人物关系图谱存储 —— 业务模块入口。

跟 FS-14 / FS-16 / FS-17 一样：只做两件事——**登记表** + **提供仓储**。
连接、DDL 汇总、事务边界全由数据库模块掌管。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.relation import (
    RelationObservation,
    RelationState,
)
from digital_person.core.fs.database.database_base import ConnectionBase
from digital_person.core.fs.database.relation_model import (
    ALL_TABLES,
    BOOK_RELATIONS_DDL,
    CHARACTER_RELATIONS_DDL,
    CHAPTER_RELATIONS_DDL,
    RELATION_TABLES,
    TABLE_BOOK_RELATIONS,
    TABLE_CHARACTER_RELATIONS,
    TABLE_CHAPTER_RELATIONS,
    row_to_book_state,
    row_to_relation_observation,
    row_to_relation_state,
)
from digital_person.core.fs.database.relation_repo import (
    BOOK_END,
    RelationRepo,
    relation_id_for,
    state_id_for,
)
from digital_person.core.fs.relation_store.relation_store_base import (
    RelationStoreBase,
)

__all__ = [
    "ALL_TABLES",
    "BOOK_END",
    "BOOK_RELATIONS_DDL",
    "CHARACTER_RELATIONS_DDL",
    "CHAPTER_RELATIONS_DDL",
    "RELATION_TABLES",
    "RelationRepo",
    "RelationStore",
    "RelationStoreBase",
    "TABLE_BOOK_RELATIONS",
    "TABLE_CHARACTER_RELATIONS",
    "TABLE_CHAPTER_RELATIONS",
    "relation_id_for",
    "relation_migrations",
    "row_to_book_state",
    "row_to_relation_observation",
    "row_to_relation_state",
    "state_id_for",
]


def relation_ddl() -> str:
    """本模块的全部 DDL（按建表顺序）。"""
    return CHAPTER_RELATIONS_DDL + CHARACTER_RELATIONS_DDL + BOOK_RELATIONS_DDL


def relation_migrations() -> list:
    """关系图谱模块的迁移钩子。

    新表用 ``CREATE TABLE IF NOT EXISTS`` 一次到位；
    以后加列时在这里补钩子。
    """
    return [migrate_relation_columns]


def migrate_relation_columns(connection: ConnectionBase) -> None:
    """给已存在的表补列，并回填旧数据的 source。

    关系从「只记视角人物 → 对方」升级为「任意两端」后，
    旧库的两张表都没有 ``source_name``——不补列，读写会直接报错。
    旧数据的关系主体就是视角人物，可以安全回填。
    """
    tables = (TABLE_CHAPTER_RELATIONS, TABLE_CHARACTER_RELATIONS)
    for table in tables:
        if not connection.table_exists(table):
            continue
        cols = connection.table_columns(table)
        with connection.transaction():
            if "source_name" not in cols:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN"
                    " source_name TEXT NOT NULL DEFAULT ''"
                )
            if "source_character_id" not in cols:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN source_character_id TEXT"
                )

    for table in tables:
        if not connection.table_exists(table):
            continue
        with connection.transaction():
            # 旧数据：主体是视角人物
            connection.execute(
                f"""
                UPDATE {table}
                SET source_name = COALESCE((
                    SELECT name FROM characters
                    WHERE characters.character_id = {table}.character_id
                ), '')
                WHERE source_name = ''
                """
            )
            connection.execute(
                f"""
                UPDATE {table}
                SET source_character_id = character_id
                WHERE source_character_id IS NULL
                  AND source_name <> ''
                  AND source_name = (
                      SELECT name FROM characters
                      WHERE characters.character_id = {table}.character_id
                  )
                """
            )


class RelationStore(RelationStoreBase):
    """关系图谱存储门面。"""

    def __init__(self, repo: RelationRepo) -> None:
        self.repo = repo

    @property
    def connection(self) -> ConnectionBase:
        return self.repo.db

    def replace_chapter_relations(
        self,
        character_id: str,
        material_id: str,
        chapter_no: int,
        relations: list[RelationObservation],
    ) -> int:
        return self.repo.replace_chapter_relations(
            character_id, material_id, chapter_no, relations
        )

    def list_chapter_relations(
        self,
        character_id: str,
        material_id: str | None = None,
        chapter_no: int | None = None,
    ) -> list[RelationObservation]:
        return self.repo.list_chapter_relations(
            character_id, material_id, chapter_no
        )

    def replace_states(
        self,
        character_id: str,
        material_id: str,
        states: list[RelationState],
    ) -> int:
        return self.repo.replace_states(character_id, material_id, states)

    def list_material_ids(self) -> list[str]:
        return self.repo.list_material_ids()

    def list_material_states(self, material_id: str) -> list[RelationState]:
        return self.repo.list_material_states(material_id)

    def list_scopes(self, material_id: str) -> list[dict[str, Any]]:
        return self.repo.list_scopes(material_id)

    def list_chapter_material_ids(self) -> list[str]:
        return self.repo.list_chapter_material_ids()

    def list_chapter_scopes(self, material_id: str) -> list[dict[str, Any]]:
        return self.repo.list_chapter_scopes(material_id)

    def list_states(
        self, character_id: str, material_id: str | None = None
    ) -> list[RelationState]:
        return self.repo.list_states(character_id, material_id)

    def snapshot(
        self,
        character_id: str,
        material_id: str,
        at_chapter: int | None = None,
    ) -> list[RelationState]:
        return self.repo.snapshot(character_id, material_id, at_chapter)

    def list_works(self, character_id: str) -> list[dict[str, Any]]:
        return self.repo.list_works(character_id)

    def count_states(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        return self.repo.count_states(character_id, material_id)

    def list_chapter_relations_for_material(
        self, material_id: str
    ) -> list[RelationObservation]:
        return self.repo.list_chapter_relations_for_material(material_id)

    def replace_book_states(
        self, material_id: str, states: list[RelationState]
    ) -> int:
        return self.repo.replace_book_states(material_id, states)

    def list_book_states(self, material_id: str) -> list[RelationState]:
        return self.repo.list_book_states(material_id)

    def snapshot_book(
        self, material_id: str, at_chapter: int | None = None
    ) -> list[RelationState]:
        return self.repo.snapshot_book(material_id, at_chapter)

    def list_book_material_ids(self) -> list[str]:
        return self.repo.list_book_material_ids()

    def delete_material(self, material_id: str) -> int:
        return self.repo.delete_material(material_id)

    def delete_character(self, character_id: str) -> int:
        return self.repo.delete_character(character_id)
