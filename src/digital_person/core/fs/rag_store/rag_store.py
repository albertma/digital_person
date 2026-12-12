"""FS-13 人物库存储 —— 门面（翻译层）。

这一层**不再自己写 SQL**：连接、表结构、仓储全部由数据库模块提供。
它只做一件事——把仓储的通用接口**翻译成人物卡视角的语义**：

| 仓储（资料模块）            | 人物库视角（FS-13）        |
|---------------------------|----------------------------|
| `materials` + 关联表       | `works`（某人物相关的资料） |
| `material_chunks`         | `chunks`                   |
| `material_facts`          | `facts`                    |

为什么保留这一层：BU-13 说的是「这个人的这部作品」，
说的是**人物维度**；而存储说的是「这份资料」。两者不是一回事，
翻译放在门面里，业务层就不用关心资料的通用性。

**连接来自数据库模块**：人物库与资料库共用同一个 `Database`，
因此它们的写操作落在同一个事务里。
"""

from __future__ import annotations

from digital_person.contracts.library import (
    CharacterEntry,
    ChunkHit,
    ExtractedFact,
    Material,
    Work,
)
from digital_person.core.fs.database.material_model import MATERIAL_TABLES
from digital_person.core.fs.material_store.material_store import material_migrations
from digital_person.core.fs.database.material_repo import MaterialRepo
from digital_person.core.fs.database.database import Database
from digital_person.core.fs.material_store.material_store import MaterialStore
from digital_person.core.fs.rag_store.rag_store_base import RagStoreBase


class SqliteRagStore(RagStoreBase):
    """人物库存储门面。

    ``database`` 可以是现成的 `Database`（与其他模块共享连接），
    也可以是路径字符串（自己建一个独立数据库，仅供测试/脚本使用）。
    """

    def __init__(self, database: Database | str = ":memory:") -> None:
        if isinstance(database, str):
            # 独立用法：自建一个数据库（注册资料模块的表与仓储）
            database = Database(database)
            database.register_models(MATERIAL_TABLES)
            database.register_repo("material", lambda: MaterialRepo(database.connection))
            for migration in material_migrations():
                database.register_migration(migration)
            database.initialize()
            self._owns_database = True
        else:
            self._owns_database = False
        self.database: Database = database
        self.store: MaterialStore = MaterialStore(
            self.database.repo("material")
        )

    @property
    def db_path(self) -> str:
        return self.database.db_path

    def close(self) -> None:
        if self._owns_database:
            self.database.close()

    # ── 人物条目 ───────────────────────────────
    def upsert_character(self, entry: CharacterEntry) -> CharacterEntry:
        return self.store.upsert_character(entry)

    def get_character(self, character_id: str) -> CharacterEntry | None:
        return self.store.get_character(character_id)

    def list_characters(self) -> list[CharacterEntry]:
        return self.store.list_characters()

    def delete_character(self, character_id: str) -> bool:
        return self.store.delete_character(character_id)

    # ── 作品（= 该人物关联的资料） ───────────────
    def add_work(self, work: Work) -> Work:
        """作品落到 materials 表，同时建立与人物的关联。

        已有同名资料时**复用**它（不产生第二份副本），
        只把当前人物关联上去。
        """
        from digital_person.contracts.library import Material

        existing = self.store.find_material(work.title, author=work.author)
        if existing is not None:
            self.store.link_character(existing.material_id, work.character_id)
            return Work(
                work_id=existing.material_id,
                character_id=work.character_id,
                title=existing.title,
                author=existing.author,
                nation=existing.nation,
                year=existing.year,
                content=existing.content,
                chunk_count=existing.chunk_count,
                created_at=existing.created_at,
            )

        material = self.store.add_material(
            Material(
                material_id=work.work_id,
                title=work.title,
                author=work.author,
                category="book",
                nation=work.nation,
                year=work.year,
                content=work.content,
                status="uploaded",
                # 从「人物 → 添加作品」进来的。
                # 标上来源，删人物时才知道该不该连带删。
                origin="work",
                chunk_count=work.chunk_count,
                created_at=work.created_at,
            )
        )
        self.store.link_character(material.material_id, work.character_id)
        return work.model_copy(update={"created_at": material.created_at})

    def get_work(self, work_id: str) -> Work | None:
        material = self.store.get_material(work_id)
        if material is None:
            return None
        char_ids = material.character_ids or self.store.list_character_ids(work_id)
        return Work(
            work_id=material.material_id,
            character_id=char_ids[0] if char_ids else "",
            title=material.title,
            author=material.author,
            nation=material.nation,
            year=material.year,
            content=material.content,
            chunk_count=material.chunk_count,
            created_at=material.created_at,
        )

    def list_works(self, character_id: str) -> list[Work]:
        works: list[Work] = []
        for material in self.store.list_materials(character_id=character_id):
            works.append(
                Work(
                    work_id=material.material_id,
                    character_id=character_id,
                    title=material.title,
                    author=material.author,
                    nation=material.nation,
                    year=material.year,
                    content=material.content,
                    chunk_count=material.chunk_count,
                    created_at=material.created_at,
                )
            )
        return works

    def delete_work(self, work_id: str) -> bool:
        return self.store.delete_material(work_id)

    # ── 资料 ───────────────────────────────────
    def list_materials(self, character_id: str | None = None) -> list[Material]:
        return self.store.list_materials(character_id=character_id)

    def get_material(self, material_id: str) -> Material | None:
        return self.store.get_material(material_id)

    # ── 分块 ───────────────────────────────────
    def list_chunks(self, material_id: str) -> list[Any]:
        return self.store.list_chunks(material_id)

    def replace_chunks(self, work_id: str, character_id: str, chunks: list[str]) -> int:
        return self.store.replace_chunks(work_id, chunks, character_id=character_id)

    def chunk_count(self, work_id: str) -> int:
        return self.store.chunk_count(work_id)

    def search_chunks(
        self,
        character_id: str,
        query: str,
        top_k: int = 6,
        work_id: str | None = None,
    ) -> list[ChunkHit]:
        return self.store.search_chunks(
            query,
            top_k=top_k,
            material_ids=[work_id] if work_id else None,
            character_id=character_id,
        )

    def search_library_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        boost_material_ids: list[str] | None = None,
    ) -> list[ChunkHit]:
        return self.store.search_library_chunks(
            query,
            top_k=top_k,
            material_ids=material_ids,
            boost_material_ids=boost_material_ids,
        )

    # ── 抽取事实 ───────────────────────────────
    def add_facts(self, facts: list[ExtractedFact]) -> list[ExtractedFact]:
        return self.store.add_facts(facts)

    def list_facts(
        self,
        character_id: str,
        category: str | None = None,
        source_kind: str | None = None,
    ) -> list[ExtractedFact]:
        return self.store.list_facts(
            character_id=character_id, category=category, source_kind=source_kind
        )

    def delete_facts(self, character_id: str, source_kind: str | None = None) -> int:
        return self.store.delete_facts(character_id=character_id, source_kind=source_kind)

    # ── 资料（通用层） ───────────────────────────
    def find_material(self, title: str, author: str | None = None) -> Material | None:
        return self.store.find_material(title, author=author)

    def update_material(self, material: Material) -> Material:
        return self.store.update_material(material)
