"""FS-14 资料存储 —— 业务模块入口。

资料模块对数据库模块只做两件事：

1. **注册表**（`material_model.MATERIAL_TABLES`）
2. **提供仓储**（`MaterialRepo`）

连接、DDL 汇总、事务边界全部由数据库模块（`core/fs/database/`）掌管。
因此资料模块可以和其他业务模块共享同一个连接、同一批事务。

```python
db = Database("~/.digital_person/library.db")
db.register_models(MATERIAL_TABLES)
db.register_repo("material", lambda: MaterialRepo(db.connection))
db.register_migration(migrate_material_store)
db.initialize()

repo = db.repo("material")
```
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from digital_person.contracts.library import (
    CharacterEntry,
    ChunkHit,
    ExtractedFact,
    Material,
    MaterialChunk,
)
from digital_person.core.fs.database.database_base import ConnectionBase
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
from digital_person.core.fs.database.embeddings import embed
from digital_person.core.fs.material_store.material_store_base import MaterialRepoBase

if TYPE_CHECKING:
    from digital_person.core.fs.database.material_repo import MaterialRepo


# ══════════════════════════════════════════════════════
# 迁移
# ══════════════════════════════════════════════════════
def migrate_legacy_works(connection: ConnectionBase) -> None:
    """把旧版的 works / chunks / facts 迁进 materials 体系。

    旧版把「作品」建成独立的 works 表，与新的 materials 重复。
    这里做一次性搬迁，让同一本书只有一份副本。
    迁完把旧表改名归档（不删，万一迁移有问题还能回退）。
    """
    if not connection.table_exists("works"):
        return
    if not connection.table_exists(TABLE_MATERIALS):
        return

    # 已经迁过（materials 非空）就不再迁，只做归档
    row = connection.query_one("SELECT COUNT(*) AS n FROM materials")
    already = bool(row and int(row["n"]) > 0)
    legacy = [] if already else connection.query_all("SELECT * FROM works")

    if legacy:
        with connection.transaction():
            for w in legacy:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO materials (material_id, title, author, category,
                        nation, year, language, word_count, file_name, file_path, content,
                        summary, status, chunk_count, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        w["work_id"],
                        w["title"],
                        w["author"],
                        "book",
                        w["nation"],
                        w["year"],
                        None,
                        0,
                        None,
                        None,
                        w["content"] or "",
                        None,
                        "chunked",
                        int(w["chunk_count"] or 0),
                        w["created_at"] or "",
                        w["created_at"] or "",
                    ),
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO material_characters
                        (material_id, character_id, created_at)
                    VALUES (?,?,?)
                    """,
                    (w["work_id"], w["character_id"], w["created_at"] or ""),
                )
            if connection.table_exists("chunks"):
                for c in connection.query_all("SELECT * FROM chunks"):
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO material_chunks
                            (chunk_id, material_id, ordinal, text, vector, created_at)
                        VALUES (?,?,?,?,?,?)
                        """,
                        (
                            c["chunk_id"],
                            c["work_id"],
                            int(c["ordinal"]),
                            c["text"],
                            c["vector"],
                            c["created_at"] or "",
                        ),
                    )
            if connection.table_exists("facts"):
                for f in connection.query_all("SELECT * FROM facts"):
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO material_facts
                            (fact_id, material_id, character_id, category, title,
                             detail, evidence, created_at)
                        VALUES (?,?,?,?,?,?,?,?)
                        """,
                        (
                            f["fact_id"],
                            f["work_id"],
                            f["character_id"],
                            f["category"],
                            f["title"],
                            f["detail"],
                            f["evidence"],
                            f["created_at"] or "",
                        ),
                    )

    for legacy_table in ("works", "chunks", "facts"):
        if connection.table_exists(legacy_table):
            connection.script(
                f"ALTER TABLE {legacy_table} RENAME TO _legacy_{legacy_table}"
            )


def migrate_material_characters_fk(connection: ConnectionBase) -> None:
    """重建 material_characters，去掉 character_id 上的外键。

    旧版 DDL 给 character_id 加了指向 characters 的外键，
    但内置示例人物（福尔摩斯）并不在 characters 表里，
    导致无法把资料关联到它们身上。
    """
    row = connection.query_one(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (TABLE_MATERIAL_CHARACTERS,),
    )
    if not row:
        return
    ddl = str(row["sql"] or "")
    if "character_id) REFERENCES characters" not in ddl:
        return
    with connection.transaction():
        connection.script("ALTER TABLE material_characters RENAME TO _old_mc")
        connection.script(
            """
            CREATE TABLE material_characters (
                material_id  TEXT NOT NULL,
                character_id TEXT NOT NULL,
                created_at   TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (material_id, character_id),
                FOREIGN KEY (material_id) REFERENCES materials(material_id) ON DELETE CASCADE
            )
            """
        )
        connection.script(
            """
            INSERT OR IGNORE INTO material_characters (material_id, character_id, created_at)
            SELECT material_id, character_id, created_at FROM _old_mc
            """
        )
        connection.script("DROP TABLE _old_mc")
        connection.script(
            "CREATE INDEX IF NOT EXISTS idx_mc_character ON material_characters(character_id)"
        )


def migrate_material_facts_source_kind(connection: ConnectionBase) -> None:
    """给 material_facts 补上 source_kind 列。

    旧库的事实全部来自「从作品抽取」，所以默认值是 'work'。
    新增的「从资料库抽取」通道会写入 'library'，
    这样两条通道的事实可以分开统计、分开清空。
    """
    if not connection.table_exists(TABLE_MATERIAL_FACTS):
        return
    if "source_kind" in connection.table_columns(TABLE_MATERIAL_FACTS):
        return
    with connection.transaction():
        connection.execute(
            "ALTER TABLE material_facts "
            "ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'work'"
        )


def migrate_material_summary_evidence(connection: ConnectionBase) -> None:
    """给 materials 补上 summary_evidence 列。

    「故事梗概」需要带着**原文依据**才能用——
    光有一句概括，谁也不知道它是编的还是从原文来的。
    """
    if not connection.table_exists(TABLE_MATERIALS):
        return
    if "summary_evidence" in connection.table_columns(TABLE_MATERIALS):
        return
    with connection.transaction():
        connection.execute(
            "ALTER TABLE materials "
            "ADD COLUMN summary_evidence TEXT NOT NULL DEFAULT '[]'"
        )


def migrate_material_origin(connection: ConnectionBase) -> None:
    """给 materials 补上 ``origin`` 列。

    这列回答的是：「这份资料是谁带进来的？」

    - ``library``：用户自己在资料库上传的（**不会**被人物删除连带删掉）
    - ``work``：从「人物 → 添加作品」进来的

    为什么需要它：之前删人物时会把「不再被任何人引用」的资料一起删掉。
    出发点是清理「人物带进来的作品」，
    但实际效果是——**用户上传到资料库的书也会被连带删掉**。

    实测踩到过：把《东方快车谋杀案》关联到一个探针人物，
    删掉探针人物时书也跟着没了。

    历史数据一律当成 ``library``——
    宁可多留一份没人引用的资料，也不能毁了用户上传的内容。
    """
    if not connection.table_exists(TABLE_MATERIALS):
        return
    if "origin" in connection.table_columns(TABLE_MATERIALS):
        return
    with connection.transaction():
        connection.execute(
            "ALTER TABLE materials ADD COLUMN origin TEXT NOT NULL DEFAULT 'library'"
        )


def migrate_material_chunk_vectors(connection: ConnectionBase) -> None:
    """重算 ``material_chunks.vector``——旧的向量是用**带随机盐**的哈希算的。

    历史背景：嵌入函数曾用 Python 内置 ``hash()``，而字符串 ``hash()``
    默认带 PYTHONHASHSEED 随机盐。于是：

    - 同一份资料，不同进程算出的向量**不一样**；
    - 旧版本存进库的向量，用新版查询向量去比对，结果是**噪声**；
    - 重启后召回的块会变，抽取结果不可复现。

    现在嵌入改用 ``blake2b``（进程间稳定），所以旧向量必须重算一遍。
    """
    if not connection.table_exists(TABLE_MATERIAL_CHUNKS):
        return
    rows = connection.query_all(
        f"SELECT chunk_id, text FROM {TABLE_MATERIAL_CHUNKS}"
    )
    if not rows:
        return
    with connection.transaction():
        for row in rows:
            vector = embed(row["text"])
            connection.execute(
                f"UPDATE {TABLE_MATERIAL_CHUNKS} SET vector = ? WHERE chunk_id = ?",
                (json.dumps(vector), row["chunk_id"]),
            )


def material_migrations() -> list:
    """资料模块的迁移钩子（按执行顺序）。"""
    return [
        migrate_legacy_works,
        migrate_material_characters_fk,
        migrate_material_facts_source_kind,
        migrate_material_summary_evidence,
        migrate_material_origin,
        migrate_material_chunk_vectors,
    ]


# ══════════════════════════════════════════════════════
# 资料模块门面
# ══════════════════════════════════════════════════════
class MaterialStore(MaterialRepoBase):
    """资料存储门面 —— 把仓储的通用接口翻译成资料视角。

    仓储本身已经在数据库模块里就位；这一层只是**命名空间**，
    让上层用 `store.add_material(...)` 而不是 `repo.add_material(...)`。
    """

    def __init__(self, repo: MaterialRepo) -> None:
        self.repo = repo

    @property
    def connection(self) -> ConnectionBase:
        return self.repo.db

    @property
    def db_path(self) -> str:
        return getattr(self.connection, "db_path", "")

    # ── 委托给仓储层 ───────────────────────────
    def upsert_character(self, entry: CharacterEntry) -> CharacterEntry:
        return self.repo.upsert_character(entry)

    def get_character(self, character_id: str) -> CharacterEntry | None:
        return self.repo.get_character(character_id)

    def list_characters(self) -> list[CharacterEntry]:
        return self.repo.list_characters()

    def delete_character(self, character_id: str) -> bool:
        return self.repo.delete_character(character_id)

    def add_material(self, material: Material) -> Material:
        return self.repo.add_material(material)

    def update_material(self, material: Material) -> Material:
        return self.repo.update_material(material)

    def get_material(self, material_id: str) -> Material | None:
        return self.repo.get_material(material_id)

    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[Material]:
        return self.repo.list_materials(character_id=character_id, category=category)

    def find_material(self, title: str, author: str | None = None) -> Material | None:
        return self.repo.find_material(title, author=author)

    def delete_material(self, material_id: str) -> bool:
        return self.repo.delete_material(material_id)

    def link_character(self, material_id: str, character_id: str) -> None:
        self.repo.link_character(material_id, character_id)

    def unlink_character(self, material_id: str, character_id: str) -> bool:
        return self.repo.unlink_character(material_id, character_id)

    def list_character_ids(self, material_id: str) -> list[str]:
        return self.repo.list_character_ids(material_id)

    def replace_chunks(
        self, material_id: str, chunks: list[str], character_id: str | None = None
    ) -> int:
        return self.repo.replace_chunks(material_id, chunks, character_id=character_id)

    def list_chunks(self, material_id: str) -> list[MaterialChunk]:
        return self.repo.list_chunks(material_id)

    def chunk_count(self, material_id: str) -> int:
        return self.repo.chunk_count(material_id)

    def search_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        character_id: str | None = None,
    ) -> list[ChunkHit]:
        return self.repo.search_chunks(
            query, top_k=top_k, material_ids=material_ids, character_id=character_id
        )

    def search_library_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        boost_material_ids: list[str] | None = None,
    ) -> list[ChunkHit]:
        return self.repo.search_library_chunks(
            query,
            top_k=top_k,
            material_ids=material_ids,
            boost_material_ids=boost_material_ids,
        )

    def add_facts(self, facts: list[ExtractedFact]) -> list[ExtractedFact]:
        return self.repo.add_facts(facts)

    def list_facts(
        self,
        character_id: str | None = None,
        category: str | None = None,
        material_id: str | None = None,
        source_kind: str | None = None,
    ) -> list[ExtractedFact]:
        return self.repo.list_facts(
            character_id=character_id,
            category=category,
            material_id=material_id,
            source_kind=source_kind,
        )

    def delete_facts(
        self,
        character_id: str | None = None,
        material_id: str | None = None,
        source_kind: str | None = None,
    ) -> int:
        return self.repo.delete_facts(
            character_id=character_id,
            material_id=material_id,
            source_kind=source_kind,
        )
