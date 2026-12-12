"""FS-16 扫描存储 —— 业务模块入口。

跟 FS-14 一样：只做两件事——**登记表** + **提供仓储**。
连接、DDL 汇总、事务边界全由数据库模块（`core/fs/database/`）掌管。

```python
db = Database("~/.digital_person/library.db")
db.register_models(SCAN_TABLES)
db.register_repo("scan", lambda: ScanRepo(db.connection))
db.initialize()
```
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.scan import (
    ChapterDigest,
    CharacterEvent,
    CharacterScene,
    Scene,
)
from digital_person.core.fs.database.database_base import ConnectionBase
from digital_person.core.fs.database.scan_model import (
    ALL_TABLES,
    CHARACTER_EVENTS_DDL,
    CHARACTER_SCENES_DDL,
    CHAPTER_DIGESTS_DDL,
    MATERIAL_SCENES_DDL,
    SCAN_TABLES,
    TABLE_CHAPTER_DIGESTS,
    TABLE_CHARACTER_EVENTS,
    TABLE_CHARACTER_SCENES,
    TABLE_MATERIAL_SCENES,
    row_to_character_scene,
    row_to_event,
    row_to_scene,
)
from digital_person.core.fs.database.scan_repo import ScanRepo
from digital_person.core.fs.scan_store.scan_store_base import ScanStoreBase

__all__ = [
    "ALL_TABLES",
    "CHARACTER_EVENTS_DDL",
    "CHARACTER_SCENES_DDL",
    "MATERIAL_SCENES_DDL",
    "SCAN_TABLES",
    "ScanRepo",
    "ScanStore",
    "TABLE_CHARACTER_EVENTS",
    "TABLE_CHARACTER_SCENES",
    "TABLE_MATERIAL_SCENES",
    "row_to_character_scene",
    "row_to_event",
    "row_to_scene",
    "scan_ddl",
]


def scan_ddl() -> str:
    """本模块的全部 DDL（按建表顺序）。"""
    return MATERIAL_SCENES_DDL + CHARACTER_SCENES_DDL + CHARACTER_EVENTS_DDL


def migrate_digest_cache_key(connection: ConnectionBase) -> None:
    """给 ``chapter_digests`` 补 ``cache_key`` 列。

    章级摘要一章一次模型调用，一本书几十章——
    没有缓存键，重扫一次就是几十次白花的钱。
    """
    if not connection.table_exists(TABLE_CHAPTER_DIGESTS):
        return
    if "cache_key" in connection.table_columns(TABLE_CHAPTER_DIGESTS):
        return
    with connection.transaction():
        connection.execute(
            f"ALTER TABLE {TABLE_CHAPTER_DIGESTS}"
            " ADD COLUMN cache_key TEXT NOT NULL DEFAULT ''"
        )


def scan_migrations() -> list:
    """扫描模块的迁移钩子（按执行顺序）。

    表都是新增的，DDL 用 ``CREATE TABLE IF NOT EXISTS`` 一次到位；
    后加的列在这里补迁移钩子。
    """
    return [migrate_digest_cache_key]


class ScanStore(ScanStoreBase):
    """扫描存储门面 —— 把仓储的通用接口翻译成扫描视角。"""

    def __init__(self, repo: ScanRepo) -> None:
        self.repo = repo

    @property
    def connection(self) -> ConnectionBase:
        return self.repo.db

    # ── 场景 ───────────────────────────────────
    def replace_scenes(self, material_id: str, scenes: list[Scene]) -> int:
        return self.repo.replace_scenes(material_id, scenes)

    def list_scenes(
        self, material_id: str | None = None, character_id: str | None = None
    ) -> list[Scene]:
        return self.repo.list_scenes(material_id, character_id)

    def get_scene(self, scene_id: str) -> Scene | None:
        return self.repo.get_scene(scene_id)

    # ── 出场索引 ───────────────────────────────
    def replace_character_scenes(
        self, character_id: str, rows: list[CharacterScene]
    ) -> int:
        return self.repo.replace_character_scenes(character_id, rows)

    def list_character_scenes(
        self, character_id: str | None = None, material_id: str | None = None
    ) -> list[CharacterScene]:
        return self.repo.list_character_scenes(character_id, material_id)

    # ── 事件账本 ───────────────────────────────
    def add_events(self, events: list[CharacterEvent]) -> int:
        return self.repo.add_events(events)

    def list_events(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[CharacterEvent]:
        return self.repo.list_events(character_id, kind, material_id, limit, offset)

    def count_events(self, character_id: str, batch_id: str | None = None) -> int:
        return self.repo.count_events(character_id, batch_id)

    def has_batch(self, character_id: str, batch_id: str) -> bool:
        return self.repo.has_batch(character_id, batch_id)

    # ── 章级摘要 ───────────────────────────────
    def replace_digests(
        self, character_id: str, material_id: str, digests: list[ChapterDigest]
    ) -> int:
        return self.repo.replace_digests(character_id, material_id, digests)

    def get_digest_by_chapter(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> ChapterDigest | None:
        """取某人在某章的摘要（增量缓存判定用）。"""
        return self.repo.get_digest_by_chapter(
            character_id, material_id, chapter_no
        )

    def list_digests(
        self, character_id: str, material_id: str | None = None
    ) -> list[ChapterDigest]:
        return self.repo.list_digests(character_id, material_id)

    def delete_digests(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        return self.repo.delete_digests(character_id, material_id)

    def delete_events(self, character_id: str, material_id: str | None = None) -> int:
        return self.repo.delete_events(character_id, material_id)

    def list_batch_ids(self, character_id: str) -> list[str]:
        return self.repo.list_batch_ids(character_id)

    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部扫描痕迹（场景树 + 事件账本）。"""
        return self.repo.delete_material(material_id)

    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部扫描痕迹。"""
        return self.repo.delete_character(character_id)


def _unused(_: Any) -> None:  # pragma: no cover - 保持导入整洁
    return None
