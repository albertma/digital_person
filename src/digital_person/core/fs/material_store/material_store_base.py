"""FS-14 资料存储 —— 仓储层契约。

**通用数据库设施不在这里**——连接、模型登记、仓储基类都由
数据库模块（`core/fs/database/`）提供。资料模块只负责：

1. 在 `material_model.py` 里登记自己的表；
2. 在 `repo.py` 里写自己的 SQL；
3. 用本文件里的 `MaterialRepoBase` 声明「资料仓储能做什么」。

实体（`Material` / `MaterialChunk` / `ExtractedFact`）放在
`contracts/library.py`，因为它们是跨层共享的领域对象，
不是某一层的私有实现。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.library import (
    CharacterEntry,
    ChunkHit,
    ExtractedFact,
    Material,
    MaterialChunk,
)


class MaterialRepoBase(ABC):
    """仓储层契约 —— 资料、人物、分块、事实的存取。"""

    # ── 人物条目 ───────────────────────────────
    @abstractmethod
    def upsert_character(self, entry: CharacterEntry) -> CharacterEntry: ...

    @abstractmethod
    def get_character(self, character_id: str) -> CharacterEntry | None: ...

    @abstractmethod
    def list_characters(self) -> list[CharacterEntry]: ...

    @abstractmethod
    def delete_character(self, character_id: str) -> bool: ...

    # ── 资料 ───────────────────────────────────
    @abstractmethod
    def add_material(self, material: Material) -> Material: ...

    @abstractmethod
    def update_material(self, material: Material) -> Material: ...

    @abstractmethod
    def get_material(self, material_id: str) -> Material | None: ...

    @abstractmethod
    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[Material]: ...

    @abstractmethod
    def find_material(self, title: str, author: str | None = None) -> Material | None:
        """按标题（可选作者）查找已有资料——用于去重。

        「上传书籍」与「人物库添加作品」是同一个动作的两个入口，
        必须落到**同一份**资料上，否则同一本书会有两份副本。
        """

    @abstractmethod
    def delete_material(self, material_id: str) -> bool:
        """删除资料，并级联删除关联、分块与抽取事实。"""

    # ── 资料 ↔ 人物 关联 ───────────────────────
    @abstractmethod
    def link_character(self, material_id: str, character_id: str) -> None: ...

    @abstractmethod
    def unlink_character(self, material_id: str, character_id: str) -> bool: ...

    @abstractmethod
    def list_character_ids(self, material_id: str) -> list[str]: ...

    # ── 分块 ───────────────────────────────────
    @abstractmethod
    def replace_chunks(
        self, material_id: str, chunks: list[str], character_id: str | None = None
    ) -> int:
        """覆盖某资料的分块，返回分块数。"""

    @abstractmethod
    def list_chunks(self, material_id: str) -> list[MaterialChunk]: ...

    @abstractmethod
    def chunk_count(self, material_id: str) -> int: ...

    @abstractmethod
    def search_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        character_id: str | None = None,
    ) -> list[ChunkHit]:
        """按查询文本召回相关分块。"""

    @abstractmethod
    def search_library_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        boost_material_ids: list[str] | None = None,
    ) -> list[ChunkHit]:
        """跨人物检索：在整个资料库里召回相关分块。"""

    # ── 抽取事实 ───────────────────────────────
    @abstractmethod
    def add_facts(self, facts: list[ExtractedFact]) -> list[ExtractedFact]: ...

    @abstractmethod
    def list_facts(
        self,
        character_id: str | None = None,
        category: str | None = None,
        material_id: str | None = None,
    ) -> list[ExtractedFact]: ...

    @abstractmethod
    def delete_facts(
        self,
        character_id: str | None = None,
        material_id: str | None = None,
    ) -> int:
        """删除抽取事实，返回删除条数。"""
