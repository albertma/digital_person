"""FS-15 数据库模块 —— connection / model / repo 的通用设施。

业务模块（资料库、记忆库、场景库……）只做两件事：
**注册表** + **写自己的 repo**。它们不碰连接、不碰 DDL 汇总。
"""

from digital_person.core.fs.database.connection import SqliteConnection
from digital_person.core.fs.database.database import Database
from digital_person.core.fs.database.database_base import (
    ConnectionBase,
    DatabaseBase,
    RepoBase,
    TableDefinition,
)
from digital_person.core.fs.database.model import ModelRegistry

__all__ = [
    "ConnectionBase",
    "Database",
    "DatabaseBase",
    "ModelRegistry",
    "RepoBase",
    "SqliteConnection",
    "TableDefinition",
]
