"""FS-14 资料存储 —— 业务模块（表定义 + 仓储 + 迁移）。

通用数据库设施在 `core/fs/database/`；这里只声明资料相关的表与 SQL。
"""

from digital_person.core.fs.database.material_model import (
    ALL_TABLES,
    MATERIAL_TABLES,
    TABLE_CHARACTERS,
    TABLE_MATERIAL_CHARACTERS,
    TABLE_MATERIAL_CHUNKS,
    TABLE_MATERIAL_FACTS,
    TABLE_MATERIALS,
    material_ddl,
    row_to_character,
    row_to_chunk,
    row_to_fact,
    row_to_material,
    row_to_vector,
)
from digital_person.core.fs.material_store.material_store import (
    MaterialStore,
    material_migrations,
    migrate_legacy_works,
    migrate_material_characters_fk,
)
from digital_person.core.fs.material_store.material_store_base import MaterialRepoBase

__all__ = [
    "ALL_TABLES",
    "MATERIAL_TABLES",
    "MaterialRepoBase",
    "MaterialStore",
    "TABLE_CHARACTERS",
    "TABLE_MATERIALS",
    "TABLE_MATERIAL_CHARACTERS",
    "TABLE_MATERIAL_CHUNKS",
    "TABLE_MATERIAL_FACTS",
    "material_ddl",
    "material_migrations",
    "migrate_legacy_works",
    "migrate_material_characters_fk",
    "row_to_character",
    "row_to_chunk",
    "row_to_fact",
    "row_to_material",
    "row_to_vector",
]
