"""FS-13 RAG 存储服务 —— 抽象契约层。

人物库的持久化与检索底座：

- **持久化**：人物条目、作品、分块、抽取事实，全部落在 SQLite。
- **检索**：分块的向量与原文存在 SQLite 里，按查询向量做余弦相似度召回。

为什么单独一个 FS 模块，而不是塞进 FS-04 `StorageBase`？
FS-04 是**通用键值存储**（集合 → payload），没有表结构、没有检索。
人物库需要的是**有 schema 的关系表 + 向量召回**，硬塞进通用 KV 会
把「按 character_id 级联删除」「按 work_id 取分块」这些需求
变成应用层的脏活。

默认实现见 `rag_store.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.library import (
    CharacterEntry,
    ChunkHit,
    ExtractedFact,
    Material,
    Work,
)


class RagStoreBase(ABC):
    """人物库存储 + 检索契约。"""

    # ── 人物条目 ───────────────────────────────
    @abstractmethod
    def upsert_character(self, entry: CharacterEntry) -> CharacterEntry:
        """写入或覆盖一个人物条目。"""

    @abstractmethod
    def get_character(self, character_id: str) -> CharacterEntry | None: ...

    @abstractmethod
    def list_characters(self) -> list[CharacterEntry]: ...

    @abstractmethod
    def delete_character(self, character_id: str) -> bool:
        """删除人物条目，并级联删除其作品、分块与抽取事实。"""

    # ── 作品 ───────────────────────────────────
    @abstractmethod
    def add_work(self, work: Work) -> Work: ...

    @abstractmethod
    def get_work(self, work_id: str) -> Work | None: ...

    @abstractmethod
    def list_works(self, character_id: str) -> list[Work]: ...

    @abstractmethod
    def delete_work(self, work_id: str) -> bool:
        """删除作品，并级联删除其分块。"""

    # ── 资料 ───────────────────────────────────
    @abstractmethod
    def list_materials(
        self, character_id: str | None = None
    ) -> list[Material]:
        """列出资料；给了 character_id 就只列与该人物关联的。"""

    @abstractmethod
    def get_material(self, material_id: str) -> Material | None:
        """取一份资料；抽「故事梗概」时用它拿到正文与已有梗概。"""

    @abstractmethod
    def update_material(self, material: Material) -> Material:
        """回写资料（“故事梗概”抽完会写回 ``summary``）。"""

    # ── 分块（检索单元） ────────────────────────
    @abstractmethod
    def list_chunks(self, material_id: str) -> list[Any]:
        """列出某份资料的全部分块（按顺序）。

        抽故事梗概时用它均匀取样——梗概要看全书走向，
        只取最相关的几段会看不到结局。
        """
    @abstractmethod
    def replace_chunks(self, work_id: str, character_id: str, chunks: list[str]) -> int:
        """用新的分块覆盖某作品的旧分块，返回分块数。"""

    @abstractmethod
    def chunk_count(self, work_id: str) -> int: ...

    @abstractmethod
    def search_chunks(
        self,
        character_id: str,
        query: str,
        top_k: int = 6,
        work_id: str | None = None,
    ) -> list[ChunkHit]:
        """按查询文本召回相关分块（向量相似 + 关键词重合的混合打分）。"""

    @abstractmethod
    def search_library_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        boost_material_ids: list[str] | None = None,
    ) -> list[ChunkHit]:
        """跨人物检索：在整个资料库里召回相关分块。

        「从资料库提取」通道用的就是它——搜索范围不限于该人物
        已关联的资料，因为书可能讲很多人，人物也可能还没被关联上。
        """

    # ── 抽取事实 ───────────────────────────────
    @abstractmethod
    def add_facts(self, facts: list[ExtractedFact]) -> list[ExtractedFact]: ...

    @abstractmethod
    def list_facts(
        self,
        character_id: str,
        category: str | None = None,
        source_kind: str | None = None,
    ) -> list[ExtractedFact]: ...

    @abstractmethod
    def delete_facts(
        self, character_id: str, source_kind: str | None = None
    ) -> int:
        """清空某人物的抽取事实，返回删除条数。

        给了 ``source_kind`` 就只清空该通道的事实，
        「从作品抽取」不会顺手抹掉「从资料库抽取」的结果。
        """
