"""FS-18 人物关系图谱存储 —— 两张新表 + 仓储。

章级关系观察 / 关系状态区间——人物关系图谱的持久化层。
"""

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
    RelationRepo,
    relation_id_for,
    state_id_for,
)
from digital_person.core.fs.relation_store.relation_store import (
    RelationStore,
    relation_migrations,
)
from digital_person.core.fs.relation_store.relation_store_base import (
    RelationStoreBase,
)

__all__ = [
    "ALL_TABLES",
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
