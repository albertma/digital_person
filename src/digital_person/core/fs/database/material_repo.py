"""FS-14 仓储层 —— 资料 / 人物 / 分块 / 事实的 SQL。

这一层**只认表名与列名**，不关心连接怎么来、也不关心业务规则：

- 「插入一条资料并关联人物」→ 一段 SQL + 参数绑定
- 「按查询召回分块」→ 一段 SQL + 相似度计算

相似度计算放在这里而不是连接层，因为它是**数据的性质**
（分块带向量），不是连接的性质。

仓储继承数据库模块的 `RepoBase`，因此**拿到的是共享连接**——
和其他业务模块的 repo 天然在同一个事务里。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from digital_person.contracts.library import (
    CharacterEntry,
    ChunkHit,
    ExtractedFact,
    Material,
    MaterialChunk,
)
from digital_person.core.fs.database.database_base import RepoBase
from digital_person.core.fs.database.embeddings import (
    _tokenize,
    cosine,
    embed,
    keyword_overlap,
)
from digital_person.core.fs.database.material_model import (
    TABLE_CHARACTERS,
    TABLE_MATERIALS,
    TABLE_MATERIAL_CHARACTERS,
    TABLE_MATERIAL_CHUNKS,
    TABLE_MATERIAL_FACTS,
    row_to_character,
    row_to_fact,
    row_to_material,
    row_to_vector,
)
from digital_person.core.fs.material_store.material_store_base import MaterialRepoBase


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MaterialRepo(MaterialRepoBase, RepoBase):
    """资料仓储 —— 所有 SQL 都在这里。

    继承 `RepoBase` 拿到共享连接；`MaterialRepoBase` 是业务契约。
    """

    def __init__(self, connection) -> None:
        super().__init__(connection)

    # ── 人物条目 ───────────────────────────────
    def upsert_character(self, entry: CharacterEntry) -> CharacterEntry:
        existing = self.get_character(entry.character_id)
        created = existing.created_at if existing else (entry.created_at or _now())
        payload = entry.model_copy(update={"created_at": created, "updated_at": _now()})
        self.db.execute(
            f"""
            INSERT INTO {TABLE_CHARACTERS} (character_id, name, role, nation, aliases,
                source_works, author, notes, status, card_id, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(character_id) DO UPDATE SET
                name=excluded.name, role=excluded.role, nation=excluded.nation,
                aliases=excluded.aliases, source_works=excluded.source_works,
                author=excluded.author, notes=excluded.notes,
                status=excluded.status, card_id=excluded.card_id,
                updated_at=excluded.updated_at
            """,
            (
                payload.character_id,
                payload.name,
                payload.role,
                payload.nation,
                json.dumps(payload.aliases, ensure_ascii=False),
                json.dumps(payload.source_works, ensure_ascii=False),
                payload.author,
                payload.notes,
                payload.status,
                payload.card_id,
                payload.created_at,
                payload.updated_at,
            ),
        )
        return payload

    def get_character(self, character_id: str) -> CharacterEntry | None:
        row = self.db.query_one(
            f"SELECT * FROM {TABLE_CHARACTERS} WHERE character_id = ?", (character_id,)
        )
        return row_to_character(row) if row else None

    def list_characters(self) -> list[CharacterEntry]:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHARACTERS} ORDER BY created_at, character_id"
        )
        return [row_to_character(r) for r in rows]

    def delete_character(self, character_id: str) -> bool:
        """删除人物，并级联清理它带来的东西。

        级联范围：
        - 抽取事实（只属于这个人）
        - 资料关联（这个人 ↔ 资料）
        - **这个人带进来的作品**（origin='work' 且不再被任何人物关联）

        最后一条的边界很关键：
        一份资料可能同时讲多个人物，删掉其中一个不该把书一起烧了；
        而且**用户自己在资料库上传的书更不能删**——
        它不属于任何人物，删人物只是删掉了它的一条关联而已。

        所以只删 ``origin='work'`` 的资料（即从「人物→添加作品」进来的）。
        资料库上传的资料（``origin='library'``）一律保留，
        由用户自己在资料库页面删。
        """
        linked = [
            m.material_id for m in self.list_materials(character_id=character_id)
        ]
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_MATERIAL_FACTS} WHERE character_id = ?",
                (character_id,),
            )
            self.db.execute(
                f"DELETE FROM {TABLE_MATERIAL_CHARACTERS} WHERE character_id = ?",
                (character_id,),
            )
            cur = self.db.execute(
                f"DELETE FROM {TABLE_CHARACTERS} WHERE character_id = ?", (character_id,)
            )
            # 只有「人物带进来的作品」才连带删除；
            # 资料库上传的资料永远保留。
            for material_id in linked:
                if not self.list_character_ids(material_id):
                    material = self.get_material(material_id)
                    if material is not None and material.origin == "work":
                        self.db.execute(
                            f"DELETE FROM {TABLE_MATERIALS} WHERE material_id = ?",
                            (material_id,),
                        )
        return cur > 0

    # ── 资料 ───────────────────────────────────
    def add_material(self, material: Material) -> Material:
        payload = material.model_copy(
            update={
                "created_at": material.created_at or _now(),
                "updated_at": _now(),
            }
        )
        # 正文变了，之前抽的「故事梗概」就过期了——必须清掉，
        # 否则会拿着旧梗概去回答新内容。
        existing = self.db.query_one(
            f"SELECT content FROM {TABLE_MATERIALS} WHERE material_id = ?",
            (payload.material_id,),
        )
        if existing and (existing["content"] or "") != (payload.content or ""):
            payload.summary = None
            payload.summary_evidence = []
        self.db.execute(
            f"""
            INSERT INTO {TABLE_MATERIALS} (material_id, title, author, category, nation,
                year, language, word_count, file_name, file_path, content, summary,
                summary_evidence, status, origin, chunk_count, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(material_id) DO UPDATE SET
                title=excluded.title, author=excluded.author, category=excluded.category,
                nation=excluded.nation, year=excluded.year, language=excluded.language,
                word_count=excluded.word_count, file_name=excluded.file_name,
                file_path=excluded.file_path, content=excluded.content,
                summary=excluded.summary, summary_evidence=excluded.summary_evidence,
                status=excluded.status,
                chunk_count=excluded.chunk_count, updated_at=excluded.updated_at
            """,
            (
                payload.material_id,
                payload.title,
                payload.author,
                payload.category,
                payload.nation,
                payload.year,
                payload.language,
                payload.word_count,
                payload.file_name,
                payload.file_path,
                payload.content,
                payload.summary,
                json.dumps(payload.summary_evidence, ensure_ascii=False),
                payload.status,
                payload.origin,
                payload.chunk_count,
                payload.created_at,
                payload.updated_at,
            ),
        )
        return payload

    def update_material(self, material: Material) -> Material:
        return self.add_material(material)

    def get_material(self, material_id: str) -> Material | None:
        row = self.db.query_one(
            f"SELECT * FROM {TABLE_MATERIALS} WHERE material_id = ?", (material_id,)
        )
        if not row:
            return None
        material = row_to_material(row)
        material.character_ids = self.list_character_ids(material_id)
        return material

    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[Material]:
        sql = f"SELECT DISTINCT m.* FROM {TABLE_MATERIALS} m"
        where: list[str] = []
        params: list[Any] = []
        if character_id:
            sql += (
                f" JOIN {TABLE_MATERIAL_CHARACTERS} mc ON mc.material_id = m.material_id"
            )
            where.append("mc.character_id = ?")
            params.append(character_id)
        if category:
            where.append("m.category = ?")
            params.append(category)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY m.created_at DESC, m.material_id"
        rows = self.db.query_all(sql, params)
        out = []
        for row in rows:
            material = row_to_material(row)
            material.character_ids = self.list_character_ids(material.material_id)
            out.append(material)
        return out

    def find_material(self, title: str, author: str | None = None) -> Material | None:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_MATERIALS} WHERE title = ? ORDER BY created_at",
            (title,),
        )
        for row in rows:
            material = row_to_material(row)
            if author and material.author and material.author != author:
                continue
            material.character_ids = self.list_character_ids(material.material_id)
            return material
        return None

    def delete_material(self, material_id: str) -> bool:
        with self.db.transaction():
            cur = self.db.execute(
                f"DELETE FROM {TABLE_MATERIALS} WHERE material_id = ?", (material_id,)
            )
        return cur > 0

    # ── 资料 ↔ 人物 ────────────────────────────
    def link_character(self, material_id: str, character_id: str) -> None:
        self.db.execute(
            f"""
            INSERT INTO {TABLE_MATERIAL_CHARACTERS} (material_id, character_id, created_at)
            VALUES (?,?,?)
            ON CONFLICT(material_id, character_id) DO NOTHING
            """,
            (material_id, character_id, _now()),
        )

    def unlink_character(self, material_id: str, character_id: str) -> bool:
        cur = self.db.execute(
            f"DELETE FROM {TABLE_MATERIAL_CHARACTERS} WHERE material_id = ? AND character_id = ?",
            (material_id, character_id),
        )
        return cur > 0

    def list_character_ids(self, material_id: str) -> list[str]:
        rows = self.db.query_all(
            f"SELECT character_id FROM {TABLE_MATERIAL_CHARACTERS} WHERE material_id = ?",
            (material_id,),
        )
        return [r["character_id"] for r in rows]

    # ── 分块 ───────────────────────────────────
    def replace_chunks(
        self, material_id: str, chunks: list[str], character_id: str | None = None
    ) -> int:
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_MATERIAL_CHUNKS} WHERE material_id = ?", (material_id,)
            )
            now = _now()
            for ordinal, text in enumerate(chunks):
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_MATERIAL_CHUNKS}
                        (chunk_id, material_id, ordinal, text, vector, created_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (
                        f"{material_id}#{ordinal}",
                        material_id,
                        ordinal,
                        text,
                        json.dumps(embed(text)),
                        now,
                    ),
                )
            self.db.execute(
                f"UPDATE {TABLE_MATERIALS} SET chunk_count = ?, updated_at = ? WHERE material_id = ?",
                (len(chunks), now, material_id),
            )
        return len(chunks)

    def list_chunks(self, material_id: str) -> list[MaterialChunk]:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_MATERIAL_CHUNKS} WHERE material_id = ? ORDER BY ordinal",
            (material_id,),
        )
        return [
            MaterialChunk(
                chunk_id=r["chunk_id"],
                material_id=r["material_id"],
                ordinal=int(r["ordinal"]),
                text=r["text"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def chunk_count(self, material_id: str) -> int:
        row = self.db.query_one(
            f"SELECT COUNT(*) AS n FROM {TABLE_MATERIAL_CHUNKS} WHERE material_id = ?",
            (material_id,),
        )
        return int(row["n"]) if row else 0

    def search_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        character_id: str | None = None,
    ) -> list[ChunkHit]:
        """召回：向量余弦 + 关键词重合的混合打分。

        ``material_ids`` 与 ``character_id`` 都是可选的过滤条件，
        两者都给时取交集（资料属于该人物 **且** 在给定资料集合内）。
        """
        if not query.strip():
            return []
        sql = (
            f"SELECT c.*, m.title AS work_title FROM {TABLE_MATERIAL_CHUNKS} c"
            f" JOIN {TABLE_MATERIALS} m ON m.material_id = c.material_id"
        )
        where: list[str] = []
        params: list[Any] = []
        if material_ids:
            where.append("c.material_id IN (" + ",".join("?" * len(material_ids)) + ")")
            params.extend(material_ids)
        if character_id:
            sql += (
                f" JOIN {TABLE_MATERIAL_CHARACTERS} mc ON mc.material_id = c.material_id"
            )
            where.append("mc.character_id = ?")
            params.append(character_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self.db.query_all(sql, params)

        qvec = embed(query)
        hits: list[ChunkHit] = []
        for row in rows:
            score = 0.6 * cosine(qvec, row_to_vector(row)) + 0.4 * keyword_overlap(
                query, row["text"]
            )
            if score <= 0:
                continue
            hits.append(
                ChunkHit(
                    chunk_id=row["chunk_id"],
                    work_id=row["material_id"],
                    material_id=row["material_id"],
                    character_id=character_id or "",
                    ordinal=int(row["ordinal"]),
                    text=row["text"],
                    score=round(score, 6),
                    work_title=row["work_title"] or "",
                )
            )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def search_library_chunks(
        self,
        query: str,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        boost_material_ids: list[str] | None = None,
    ) -> list[ChunkHit]:
        """跨人物检索：在**整个资料库**里找相关分块。

        与 :meth:`search_chunks` 的区别是**不限归属人物**——
        一本书可能讲了很多人物，人物甚至还没被关联到那份资料上。

        ``boost_material_ids`` 里的资料会获得额外的排序加分：
        已经和目标人物关联过的书，理应排在前面。
        """
        if not query.strip():
            return []
        sql = (
            f"SELECT c.*, m.title AS work_title FROM {TABLE_MATERIAL_CHUNKS} c"
            f" JOIN {TABLE_MATERIALS} m ON m.material_id = c.material_id"
        )
        params: list[Any] = []
        if material_ids:
            sql += " WHERE c.material_id IN (" + ",".join("?" * len(material_ids)) + ")"
            params.extend(material_ids)
        rows = self.db.query_all(sql, params)

        qvec = embed(query)
        boost = set(boost_material_ids or [])
        hits: list[ChunkHit] = []
        for row in rows:
            base = 0.6 * cosine(qvec, row_to_vector(row)) + 0.4 * keyword_overlap(
                query, row["text"]
            )
            if base <= 0:
                continue
            score = base + (0.15 if row["material_id"] in boost else 0.0)
            hits.append(
                ChunkHit(
                    chunk_id=row["chunk_id"],
                    work_id=row["material_id"],
                    material_id=row["material_id"],
                    character_id="",
                    ordinal=int(row["ordinal"]),
                    text=row["text"],
                    score=round(score, 6),
                    work_title=row["work_title"] or "",
                )
            )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    # ── 抽取事实 ───────────────────────────────
    def add_facts(self, facts: list[ExtractedFact]) -> list[ExtractedFact]:
        with self.db.transaction():
            for fact in facts:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_MATERIAL_FACTS} (fact_id, material_id, character_id,
                        category, title, detail, evidence, source_kind, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(fact_id) DO UPDATE SET
                        material_id=excluded.material_id, category=excluded.category,
                        title=excluded.title, detail=excluded.detail,
                        evidence=excluded.evidence, source_kind=excluded.source_kind
                    """,
                    (
                        fact.fact_id,
                        fact.material_id,
                        fact.character_id,
                        fact.category,
                        fact.title,
                        fact.detail,
                        json.dumps(fact.evidence, ensure_ascii=False),
                        fact.source_kind or "work",
                        fact.created_at or _now(),
                    ),
                )
        return facts

    def list_facts(
        self,
        character_id: str | None = None,
        category: str | None = None,
        material_id: str | None = None,
        source_kind: str | None = None,
    ) -> list[ExtractedFact]:
        sql = f"SELECT * FROM {TABLE_MATERIAL_FACTS}"
        where: list[str] = []
        params: list[Any] = []
        if character_id:
            where.append("character_id = ?")
            params.append(character_id)
        if category:
            where.append("category = ?")
            params.append(category)
        if material_id:
            where.append("material_id = ?")
            params.append(material_id)
        if source_kind:
            where.append("source_kind = ?")
            params.append(source_kind)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at, fact_id"
        rows = self.db.query_all(sql, params)
        return [row_to_fact(r) for r in rows]

    def delete_facts(
        self,
        character_id: str | None = None,
        material_id: str | None = None,
        source_kind: str | None = None,
    ) -> int:
        sql = f"DELETE FROM {TABLE_MATERIAL_FACTS}"
        where: list[str] = []
        params: list[Any] = []
        if character_id:
            where.append("character_id = ?")
            params.append(character_id)
        if material_id:
            where.append("material_id = ?")
            params.append(material_id)
        if source_kind:
            where.append("source_kind = ?")
            params.append(source_kind)
        if where:
            sql += " WHERE " + " AND ".join(where)
        cur = self.db.execute(sql, params)
        return cur
