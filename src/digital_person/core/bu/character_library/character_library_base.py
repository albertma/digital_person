"""BU-13 人物库 —— 抽象契约层。

人物库是**手工录入**的人物与作品的管理域，与 BU-03「蒸馏产出的人物卡」互补：

- BU-03：模型从语料蒸馏出的人物卡，发布即冻结。
- BU-13：人手工添加人物 → 录入作品 → **RAG 抽取**性格/案例/知识/经验 →
  编译成人物卡。

默认实现见 `character_library.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.library import (
    CharacterEntry,
    Material,
    ChunkHit,
    DimensionDiff,
    ExtractedFact,
    Work,
)

# 默认抽取的四个类别：性格 / 案例 / 知识 / 经验
DEFAULT_CATEGORIES: tuple[str, ...] = ("trait", "case", "knowledge", "experience")


class CharacterLibraryServiceBase(ABC):
    """人物库契约。"""

    # ── 人物条目 ───────────────────────────────
    @abstractmethod
    def create_character(
        self,
        name: str,
        role: str | None = None,
        nation: str | None = None,
        aliases: list[str] | None = None,
        author: str | None = None,
        notes: str | None = None,
        character_id: str | None = None,
    ) -> CharacterEntry:
        """添加一个人物。"""

    @abstractmethod
    def update_character(self, entry: CharacterEntry) -> CharacterEntry:
        """更新人物条目。"""

    @abstractmethod
    def get_character(self, character_id: str) -> CharacterEntry | None: ...

    @abstractmethod
    def list_characters(self) -> list[CharacterEntry]: ...

    @abstractmethod
    def delete_character(self, character_id: str) -> bool:
        """删除人物（级联删除作品、分块、抽取事实）。"""

    # ── 作品 ───────────────────────────────────
    @abstractmethod
    def add_work(
        self,
        character_id: str,
        title: str,
        content: str,
        author: str | None = None,
        nation: str | None = None,
        year: str | None = None,
    ) -> Work:
        """添加一部作品，并立即切块入库（RAG ingest）。"""

    @abstractmethod
    def list_works(self, character_id: str) -> list[Work]: ...

    @abstractmethod
    def list_materials(
        self, character_id: str | None = None
    ) -> list[Material]:
        """资料列表（可按人物过滤）。深度扫描要知道扫哪些资料。"""

    @abstractmethod
    def delete_work(self, work_id: str) -> bool: ...

    # ── 切块与检索 ─────────────────────────────
    @abstractmethod
    def chunk_text(self, text: str, size: int = 480, overlap: int = 80) -> list[str]:
        """把作品正文切成检索单元。"""

    @abstractmethod
    def retrieve(
        self,
        character_id: str,
        query: str,
        top_k: int = 6,
        work_id: str | None = None,
    ) -> list[ChunkHit]:
        """RAG 召回：按查询文本取回相关分块。"""

    # ── 抽取与编译 ─────────────────────────────
    @abstractmethod
    async def extract(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
        replace: bool = True,
    ) -> list[ExtractedFact]:
        """RAG 抽取：检索 → 生成 → 落库。返回落库的事实。"""

    @abstractmethod
    async def extract_from_library(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        replace: bool = False,
    ) -> list[ExtractedFact]:
        """从整个资料库抽取：经历 / 个性 / 语言习惯 / 思维习惯。

        检索范围不限于该人物已关联的资料——书可能讲很多人，
        人物也可能还没被关联到那份资料上。
        """

    @abstractmethod
    def list_facts(
        self, character_id: str, category: str | None = None
    ) -> list[ExtractedFact]: ...

    @abstractmethod
    async def merge_card(
        self,
        card: CharacterCard,
        facts: list[ExtractedFact],
    ) -> tuple[CharacterCard, list[DimensionDiff]]:
        """用大模型把抽取结果**合并进**已发布的人物卡，再**重新归纳一遍**。

        两步：

        1. 合并：现有内容 + 抽取事实 → 去重补全后的完整条目；
        2. 归纳：合并后的整张卡 → 重新提取条目、重写摘要 / 三观 / 总纲。

        返回 (合并后的卡, 各维度的修改前后对比)。
        合并后的卡**不落库**——预览确认后才写。
        """

    @abstractmethod
    def build_card(self, character_id: str) -> CharacterCard | None:
        """把抽取结果编译成人物卡草稿（无抽取结果时返回 None）。"""

    @abstractmethod
    def apply_extracted_to_card(
        self,
        card: CharacterCard | None,
        items: list[dict[str, Any]],
        character_name: str = "",
    ) -> CharacterCard:
        """把**人工确认过的**抽取结果写到人物卡上。

        与 ``build_card`` / ``merge_card`` 的区别：
        这里不调模型——用户已经在页面上逐条看过、改过、确认过，
        直接按确认的内容写回。
        """
