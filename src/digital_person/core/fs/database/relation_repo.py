"""FS-18 人物关系图谱仓储 —— 所有 SQL 都在这里。

与 FS-17 的 `ChapterProfileRepo` 同构：继承 `RepoBase` 拿到**共享连接**，
所以关系与章级档案、资料、人物卡落在同一个事务边界里。

两个关键操作：

- ``replace_chapter_relations``：整章替换原始观察（重跑幂等）；
- ``snapshot``：按章取状态——一条带区间条件的 SQL，
  不在 Python 里重放历史。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from digital_person.contracts.relation import (
    RelationObservation,
    RelationState,
)
from digital_person.core.fs.database.database_base import RepoBase
from digital_person.core.fs.database.relation_model import (
    TABLE_BOOK_RELATIONS,
    TABLE_CHARACTER_RELATIONS,
    TABLE_CHAPTER_RELATIONS,
    row_to_book_state,
    row_to_relation_observation,
    row_to_relation_state,
)

#: 「书末」——传这个章号等价于「不设上限」。
BOOK_END = 1_000_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def relation_id_for(
    character_id: str,
    material_id: str,
    chapter_no: int,
    source_name: str,
    target_name: str,
    change_kind: str,
) -> str:
    """章级观察主键。

    由「视角人物 + 资料 + 章号 + 这端 + 对方 + 变化种类」哈希而来：
    同一章重跑得到同样的 id → 覆盖而不是重复。
    关系可能有多个主体（不止视角人物），所以 source 必须参与。
    """
    raw = (
        f"{character_id}:{material_id}:{chapter_no}:"
        f"{source_name}:{target_name}:{change_kind}"
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def state_id_for(
    character_id: str,
    material_id: str,
    source_name: str,
    target_name: str,
    from_chapter: int,
) -> str:
    """状态区间主键：一对人 + 起始章。"""
    raw = (
        f"{character_id}:{material_id}:{source_name}:"
        f"{target_name}:{from_chapter}"
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def book_state_id_for(
    material_id: str,
    source_name: str,
    target_name: str,
    from_chapter: int,
) -> str:
    """书级状态主键：一本书里的一对人 + 起始章。"""
    raw = f"book:{material_id}:{source_name}:{target_name}:{from_chapter}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class RelationRepo(RepoBase):
    """关系图谱数据仓储。"""

    # ── 章级原始观察 ───────────────────────────
    def replace_chapter_relations(
        self,
        character_id: str,
        material_id: str,
        chapter_no: int,
        relations: list[RelationObservation],
    ) -> int:
        """写一章的关系观察（**整章替换**）。

        与章级档案同一个理由：一次抽取是「这一章的完整画像」，
        重跑时整份换掉，否则上一轮的条目会残留下来。
        """
        now = _now()
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_RELATIONS}"
                " WHERE character_id = ? AND material_id = ? AND chapter_no = ?",
                (character_id, material_id, chapter_no),
            )
            for rel in relations:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHAPTER_RELATIONS}
                        (relation_id, character_id, material_id, chapter_no,
                         chapter_title, source_name, source_character_id,
                         target_name, target_character_id,
                         relation_type, label, attitude, polarity, change_kind,
                         basis, summary, quote, scene_id, strength, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(relation_id) DO UPDATE SET
                        relation_type=excluded.relation_type,
                        label=excluded.label,
                        attitude=excluded.attitude,
                        polarity=excluded.polarity,
                        change_kind=excluded.change_kind,
                        basis=excluded.basis,
                        summary=excluded.summary,
                        quote=excluded.quote,
                        scene_id=excluded.scene_id,
                        strength=excluded.strength
                    """,
                    (
                        rel.relation_id
                        or relation_id_for(
                            character_id,
                            material_id,
                            chapter_no,
                            rel.source_name,
                            rel.target_name,
                            rel.change_kind,
                        ),
                        character_id,
                        material_id,
                        chapter_no,
                        rel.chapter_title,
                        rel.source_name,
                        rel.source_character_id,
                        rel.target_name,
                        rel.target_character_id,
                        rel.relation_type.value
                        if hasattr(rel.relation_type, "value")
                        else str(rel.relation_type),
                        rel.label,
                        rel.attitude,
                        rel.polarity,
                        rel.change_kind,
                        rel.basis,
                        rel.summary,
                        rel.quote,
                        rel.scene_id,
                        rel.strength,
                        rel.created_at or now,
                    ),
                )
        return len(relations)

    def list_chapter_relations(
        self,
        character_id: str,
        material_id: str | None = None,
        chapter_no: int | None = None,
    ) -> list[RelationObservation]:
        """列出章级关系观察（按章号、插入顺序）。"""
        sql = f"SELECT * FROM {TABLE_CHAPTER_RELATIONS} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        if chapter_no is not None:
            sql += " AND chapter_no = ?"
            params.append(chapter_no)
        sql += " ORDER BY material_id, chapter_no, rowid"
        return [
            row_to_relation_observation(r) for r in self.db.query_all(sql, params)
        ]

    def list_chapter_relations_for_material(
        self, material_id: str
    ) -> list[RelationObservation]:
        """一本书的全部章级观察（不区分是哪个人物扫描时产出的）。"""
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHAPTER_RELATIONS}"
            " WHERE material_id = ?"
            " ORDER BY chapter_no, character_id, rowid",
            (material_id,),
        )
        return [row_to_relation_observation(r) for r in rows]

    # ── 书级图谱 ──────────────────────────────
    def replace_book_states(
        self, material_id: str, states: list[RelationState]
    ) -> int:
        """重写一本书的书级图谱（已经归并好的状态）。"""
        now = _now()
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_BOOK_RELATIONS} WHERE material_id = ?",
                (material_id,),
            )
            for state in states:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_BOOK_RELATIONS}
                        (state_id, material_id, source_name, source_character_id,
                         target_name, target_character_id, relation_type, label,
                         attitude, polarity, change_kind, basis, summary,
                         from_chapter, until_chapter, evidence, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        state.state_id
                        or book_state_id_for(
                            material_id,
                            state.source_name,
                            state.target_name,
                            state.from_chapter,
                        ),
                        material_id,
                        state.source_name,
                        state.source_character_id,
                        state.target_name,
                        state.target_character_id,
                        state.relation_type.value
                        if hasattr(state.relation_type, "value")
                        else str(state.relation_type),
                        state.label,
                        state.attitude,
                        state.polarity,
                        state.change_kind,
                        state.basis,
                        state.summary,
                        state.from_chapter,
                        state.until_chapter,
                        json.dumps(state.evidence, ensure_ascii=False),
                        state.created_at or now,
                    ),
                )
        return len(states)

    def list_book_states(self, material_id: str) -> list[RelationState]:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_BOOK_RELATIONS}"
            " WHERE material_id = ?"
            " ORDER BY source_name, target_name, from_chapter",
            (material_id,),
        )
        return [row_to_book_state(r) for r in rows]

    def snapshot_book(
        self, material_id: str, at_chapter: int | None = None
    ) -> list[RelationState]:
        at = BOOK_END if not at_chapter or at_chapter <= 0 else at_chapter
        rows = self.db.query_all(
            f"""
            SELECT * FROM {TABLE_BOOK_RELATIONS}
            WHERE material_id = ?
              AND from_chapter <= ?
              AND (until_chapter IS NULL OR until_chapter >= ?)
            ORDER BY from_chapter, source_name, target_name
            """,
            (material_id, at, at),
        )
        return [row_to_book_state(r) for r in rows]

    def list_book_material_ids(self) -> list[str]:
        rows = self.db.query_all(
            f"SELECT DISTINCT material_id FROM {TABLE_BOOK_RELATIONS}"
        )
        return [r["material_id"] for r in rows if r["material_id"]]

    def delete_book_material(self, material_id: str) -> int:
        return self.db.execute(
            f"DELETE FROM {TABLE_BOOK_RELATIONS} WHERE material_id = ?",
            (material_id,),
        )

    # ── 状态区间 ──────────────────────────────
    def replace_states(
        self,
        character_id: str,
        material_id: str,
        states: list[RelationState],
    ) -> int:
        """重写一本书的全部状态（聚合是纯规则，可随时重建）。"""
        now = _now()
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHARACTER_RELATIONS}"
                " WHERE character_id = ? AND material_id = ?",
                (character_id, material_id),
            )
            for state in states:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHARACTER_RELATIONS}
                        (state_id, character_id, material_id, source_name,
                         source_character_id, target_name, target_character_id,
                         relation_type, label, attitude, polarity, change_kind,
                         basis, summary, from_chapter, until_chapter, evidence,
                         created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        state.state_id
                        or state_id_for(
                            character_id,
                            material_id,
                            state.source_name,
                            state.target_name,
                            state.from_chapter,
                        ),
                        character_id,
                        material_id,
                        state.source_name,
                        state.source_character_id,
                        state.target_name,
                        state.target_character_id,
                        state.relation_type.value
                        if hasattr(state.relation_type, "value")
                        else str(state.relation_type),
                        state.label,
                        state.attitude,
                        state.polarity,
                        state.change_kind,
                        state.basis,
                        state.summary,
                        state.from_chapter,
                        state.until_chapter,
                        json.dumps(state.evidence, ensure_ascii=False),
                        state.created_at or now,
                    ),
                )
        return len(states)

    def list_material_ids(self) -> list[str]:
        """有关系的书（跨扫描主体去重）。"""
        rows = self.db.query_all(
            f"SELECT DISTINCT material_id FROM {TABLE_CHARACTER_RELATIONS}"
        )
        return [r["material_id"] for r in rows if r["material_id"]]

    def list_material_states(self, material_id: str) -> list[RelationState]:
        """一本书的全部关系状态（不区分是谁扫的）。"""
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHARACTER_RELATIONS}"
            " WHERE material_id = ?"
            " ORDER BY source_name, target_name, from_chapter",
            (material_id,),
        )
        return [row_to_relation_state(r) for r in rows]

    def list_scopes(self, material_id: str) -> list[dict[str, Any]]:
        """这本书被哪些人物扫描过、各有多少条状态。"""
        rows = self.db.query_all(
            f"""
            SELECT character_id, COUNT(*) AS states
            FROM {TABLE_CHARACTER_RELATIONS}
            WHERE material_id = ?
            GROUP BY character_id
            ORDER BY states DESC
            """,
            (material_id,),
        )
        return [
            {
                "character_id": r["character_id"],
                "states": int(r["states"] or 0),
            }
            for r in rows
        ]

    def list_chapter_material_ids(self) -> list[str]:
        """有章级关系观察的书（即使状态表还是空的）。"""
        rows = self.db.query_all(
            f"SELECT DISTINCT material_id FROM {TABLE_CHAPTER_RELATIONS}"
        )
        return [r["material_id"] for r in rows if r["material_id"]]

    def list_chapter_scopes(self, material_id: str) -> list[dict[str, Any]]:
        """这本书的章级关系观察是哪些人物扫描时产出的。"""
        rows = self.db.query_all(
            f"""
            SELECT character_id, COUNT(*) AS rows_count
            FROM {TABLE_CHAPTER_RELATIONS}
            WHERE material_id = ?
            GROUP BY character_id
            ORDER BY rows_count DESC
            """,
            (material_id,),
        )
        return [
            {
                "character_id": r["character_id"],
                "states": int(r["rows_count"] or 0),
            }
            for r in rows
        ]

    def list_states(
        self, character_id: str, material_id: str | None = None
    ) -> list[RelationState]:
        """一本书的全部状态（按对手、起始章排序）。"""
        sql = (
            f"SELECT * FROM {TABLE_CHARACTER_RELATIONS} WHERE character_id = ?"
        )
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        sql += " ORDER BY material_id, target_name, from_chapter"
        return [row_to_relation_state(r) for r in self.db.query_all(sql, params)]

    def snapshot(
        self,
        character_id: str,
        material_id: str,
        at_chapter: int | None = None,
    ) -> list[RelationState]:
        """第 ``at_chapter`` 章时有效的状态。

        ``at_chapter`` 为空 / ≤0 表示书末（最新状态）。
        区间不重叠由聚合保证，所以每对关系在结果里最多一行。
        """
        at = BOOK_END if not at_chapter or at_chapter <= 0 else at_chapter
        rows = self.db.query_all(
            f"""
            SELECT * FROM {TABLE_CHARACTER_RELATIONS}
            WHERE character_id = ? AND material_id = ?
              AND from_chapter <= ?
              AND (until_chapter IS NULL OR until_chapter >= ?)
            ORDER BY from_chapter, target_name
            """,
            (character_id, material_id, at, at),
        )
        return [row_to_relation_state(r) for r in rows]

    # ── 书与计数 ──────────────────────────────
    def list_works(self, character_id: str) -> list[dict[str, Any]]:
        """这个人有关系的书（供前端切换）。"""
        rows = self.db.query_all(
            f"""
            SELECT material_id,
                   COUNT(DISTINCT target_name) AS edges,
                   MAX(from_chapter)           AS last_chapter
            FROM {TABLE_CHARACTER_RELATIONS}
            WHERE character_id = ?
            GROUP BY material_id
            """,
            (character_id,),
        )
        return [
            {
                "material_id": r["material_id"],
                "edges": int(r["edges"] or 0),
                "last_chapter": int(r["last_chapter"] or 0),
            }
            for r in rows
        ]

    def count_states(self, character_id: str, material_id: str | None = None) -> int:
        sql = f"SELECT COUNT(*) AS n FROM {TABLE_CHARACTER_RELATIONS}"
        sql += " WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        rows = self.db.query_all(sql, params)
        return int(rows[0]["n"]) if rows else 0

    # ── 级联删除 ──────────────────────────────
    def delete_material(self, material_id: str) -> int:
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_RELATIONS} WHERE material_id = ?",
                (material_id,),
            )
            self.db.execute(
                f"DELETE FROM {TABLE_BOOK_RELATIONS} WHERE material_id = ?",
                (material_id,),
            )
            cur = self.db.execute(
                f"DELETE FROM {TABLE_CHARACTER_RELATIONS} WHERE material_id = ?",
                (material_id,),
            )
        return cur

    def delete_character(self, character_id: str) -> int:
        with self.db.transaction():
            # 这个人扫描过哪些书——书级图谱要一并清掉，读的时候按剩余观察重建
            mats = self.db.query_all(
                f"SELECT DISTINCT material_id FROM {TABLE_CHAPTER_RELATIONS}"
                " WHERE character_id = ?",
                (character_id,),
            )
            material_ids = {r["material_id"] for r in mats if r["material_id"]}
            mats = self.db.query_all(
                f"SELECT DISTINCT material_id FROM {TABLE_CHARACTER_RELATIONS}"
                " WHERE character_id = ?",
                (character_id,),
            )
            material_ids |= {r["material_id"] for r in mats if r["material_id"]}
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_RELATIONS} WHERE character_id = ?",
                (character_id,),
            )
            cur = self.db.execute(
                f"DELETE FROM {TABLE_CHARACTER_RELATIONS} WHERE character_id = ?",
                (character_id,),
            )
            for mid in material_ids:
                self.db.execute(
                    f"DELETE FROM {TABLE_BOOK_RELATIONS} WHERE material_id = ?",
                    (mid,),
                )
        return cur
