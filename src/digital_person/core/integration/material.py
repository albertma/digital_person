"""IS-11 资料管理服务 —— 编排资料的上传、检索与人物关联。

web 层只做 HTTP 适配；资料的编排在这里：

- **上传**：接收文件或正文 → 落盘副本 → 解析正文 → 入库 → 切块 → 关联人物
- **列表 / 详情**：给资料管理页提供数据
- **关联**：把资料挂到人物名下，让 RAG 抽取能用上它
- **供给**：把资料切块后供 RAG 召回

## 与人物库的关系

人物库的「添加作品」其实是「上传一份资料 + 关联到这个人物」。
所以这里提供 `upload_for_character()`，让两个入口共用同一条链路，
不会出现「人物库的作品」和「资料库的资料」两份副本。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.library import (
    FACT_CATEGORY_LABELS,
    MATERIAL_CATEGORY_LABELS,
)
from digital_person.core.bu.material_library.material_library_base import (
    MaterialLibraryServiceBase,
)


class MaterialManagementService:
    """IS-11 资料管理服务。"""

    def __init__(
        self,
        library: MaterialLibraryServiceBase,
        scan_store: Any | None = None,
        chapter_profile: Any | None = None,
        chapter_profile_store: Any | None = None,
        relation_store: Any | None = None,
    ) -> None:
        self.library = library
        #: FS-16 扫描存储（可选）。
        #: 删资料时要把它的场景树和事件账本一起删——
        #: 不删就留下一堆没人认领的孤儿行。
        self.scan_store = scan_store
        #: IS-14 章节优先提取服务（可选）——详情页要展示书级故事摘要/流程。
        self.chapter_profile = chapter_profile
        #: FS-17 章级档案存储（可选）——删资料时级联清理。
        self.chapter_profile_store = chapter_profile_store
        #: FS-18 关系存储（可选）——删资料时级联清理。
        self.relation_store = relation_store

    # ── 上传 ───────────────────────────────────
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
    ) -> dict[str, Any]:
        material = self.library.upload(
            title=title,
            content=content,
            author=author,
            category=category,
            nation=nation,
            year=year,
            language=language,
            file_name=file_name,
            file_bytes=file_bytes,
            character_ids=character_ids,
            auto_chunk=auto_chunk,
        )
        return self._row(material)

    def upload_for_character(
        self, character_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        """上传一份资料并关联到指定人物（人物库「添加作品」走这条）。"""
        ids = list(kwargs.pop("character_ids", None) or [])
        if character_id not in ids:
            ids.append(character_id)
        return self.upload(character_ids=ids, **kwargs)

    # ── 列表 / 详情 ────────────────────────────
    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[dict[str, Any]]:
        """资料列表（精简视图）。"""
        return [
            self._row(m)
            for m in self.library.list_materials(
                character_id=character_id, category=category
            )
        ]

    def detail(self, material_id: str) -> dict[str, Any]:
        """资料详情：正文预览 + 分块 + 关联人物。"""
        material = self.library.get_material(material_id)
        if material is None:
            raise KeyError(f"资料不存在: {material_id}")
        chunks = self.library.list_chunks(material_id)
        row = self._row(material)
        row["preview"] = material.content[:400]
        row["chunks"] = [
            {
                "chunk_id": c.chunk_id,
                "ordinal": c.ordinal,
                "text": c.text,
                "length": len(c.text),
            }
            for c in chunks
        ]
        # 每本书的分章故事摘要 + 总体故事流程（已落库；旧库首次读取时按档案回填）
        if self.chapter_profile is not None:
            story = self.chapter_profile.book_story(material_id)
            row["story_flow"] = story["flow"]
            row["story_chapters"] = story["chapters"]
        else:
            row["story_flow"] = {
                "material_id": material.material_id,
                "title": material.title,
                "synopsis": material.summary or "",
                "key_points": [],
                "updated_at": "",
            }
            row["story_chapters"] = []
        return row

    # ── 关联 ───────────────────────────────────
    def link_character(self, material_id: str, character_id: str) -> dict[str, Any]:
        material = self.library.link_character(material_id, character_id)
        return self._row(material)

    def unlink_character(self, material_id: str, character_id: str) -> dict[str, Any]:
        material = self.library.unlink_character(material_id, character_id)
        return self._row(material)

    # ── 删除 ───────────────────────────────────
    def delete_material(self, material_id: str) -> bool:
        ok = self.library.delete_material(material_id)
        if ok and self.scan_store is not None:
            # 扫描痕迹要跟着资料一起走
            self.scan_store.delete_material(material_id)
        if ok and self.chapter_profile_store is not None:
            self.chapter_profile_store.delete_material(material_id)
        if ok and self.relation_store is not None:
            self.relation_store.delete_material(material_id)
        return ok

    # ── 内部 ───────────────────────────────────
    @staticmethod
    def _row(material: Any) -> dict[str, Any]:
        return {
            "material_id": material.material_id,
            "title": material.title,
            "author": material.author,
            "category": material.category,
            "category_label": MATERIAL_CATEGORY_LABELS.get(
                material.category, material.category
            ),
            "nation": material.nation,
            "year": material.year,
            "language": material.language,
            "word_count": material.word_count,
            "file_name": material.file_name,
            "file_path": material.file_path,
            "summary": material.summary,
            "status": material.status,
            "chunk_count": material.chunk_count,
            "character_ids": list(material.character_ids),
            "created_at": material.created_at,
            "updated_at": material.updated_at,
            "category_labels": FACT_CATEGORY_LABELS,
        }
