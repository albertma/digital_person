"""BU-14 资料管理 —— 抽象契约层。

「资料」是内容的唯一存放处：上传一本书 = 新建一份资料。
资料与人物是多对多——一份《东方快车谋杀案》里有很多人物。

本模块的职责：

- **上传**：接收正文或文件，落盘副本 + 入库 + 自动切块
- **管理**：列表、详情、删除、关联人物
- **供给**：把资料切成检索单元，供 RAG 抽取使用

默认实现见 `material_library.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.library import Material, MaterialChunk


class MaterialLibraryServiceBase(ABC):
    """资料管理契约。"""

    # ── 上传 ───────────────────────────────────
    @abstractmethod
    def upload(
        self,
        title: str,
        content: str = "",
        author: str | None = None,
        category: str = "book",
        nation: str | None = None,
        year: str | None = None,
        language: str | None = None,
        file_name: str | None = None,
        file_bytes: bytes | None = None,
        character_ids: list[str] | None = None,
        auto_chunk: bool = True,
    ) -> Material:
        """上传一份资料。

        ``file_bytes`` 与 ``content`` 至少给一个：
        给了文件就先落盘再解析正文；只给正文就直接入库。
        返回已入库（含切块）的资料。
        """

    # ── 读取 ───────────────────────────────────
    @abstractmethod
    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[Material]:
        """列出资料；给了 ``character_id`` 则只看与该人物相关的。"""

    @abstractmethod
    def get_material(self, material_id: str) -> Material | None: ...

    @abstractmethod
    def list_chunks(self, material_id: str) -> list[MaterialChunk]:
        """列出某资料的分块（检索单元）。"""

    # ── 关联 ───────────────────────────────────
    @abstractmethod
    def link_character(self, material_id: str, character_id: str) -> Material:
        """把资料关联到人物（资料 ↔ 人物 多对多）。"""

    @abstractmethod
    def unlink_character(self, material_id: str, character_id: str) -> Material:
        """解除资料与人物的关联。"""

    # ── 删除 ───────────────────────────────────
    @abstractmethod
    def delete_material(self, material_id: str) -> bool:
        """删除资料（级联删除分块、关联与抽取事实，并清理落盘文件）。"""

    # ── 切块 ───────────────────────────────────
    @abstractmethod
    def chunk_text(self, text: str, size: int = 480, overlap: int = 80) -> list[str]:
        """把正文切成检索单元。"""

    @abstractmethod
    def rechunk(self, material_id: str) -> int:
        """重新切块（正文改了之后用），返回分块数。"""
