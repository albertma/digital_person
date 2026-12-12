"""FS-16 扫描仓储 —— 场景 / 出场索引 / 事件账本的 SQL。

与 FS-14 的 `MaterialRepo` 一样：继承 `RepoBase` 拿到**共享连接**，
因此扫描结果与资料落在同一个事务边界里。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from digital_person.contracts.scan import (
    ChapterDigest,
    CharacterEvent,
    CharacterScene,
    Scene,
)
from digital_person.core.fs.database.database_base import RepoBase
from digital_person.core.fs.database.scan_model import (
    TABLE_CHAPTER_DIGESTS,
    TABLE_CHARACTER_EVENTS,
    TABLE_CHARACTER_SCENES,
    TABLE_MATERIAL_SCENES,
    row_to_character_scene,
    row_to_digest,
    row_to_event,
    row_to_scene,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ScanRepo(RepoBase):
    """扫描数据仓储 —— 所有 SQL 都在这里。"""

    # ── 场景 ───────────────────────────────────
    def replace_scenes(self, material_id: str, scenes: list[Scene]) -> int:
        """整份资料的场景集**整体替换**。

        整体替换而不是增量更新：场景划分是**全局**决策
        （改一章的切法可能影响后面所有场景的序号），
        增量对不齐。所以正文一变就整份重来——
        反正重建场景是纯规则、毫秒级。
        """
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_MATERIAL_SCENES} WHERE material_id = ?",
                (material_id,),
            )
            now = _now()
            for scene in scenes:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_MATERIAL_SCENES}
                        (scene_id, material_id, chapter_no, chapter_title, seq,
                         char_start, char_end, text, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        scene.scene_id,
                        scene.material_id,
                        scene.chapter_no,
                        scene.chapter_title,
                        scene.seq,
                        scene.char_start,
                        scene.char_end,
                        scene.text,
                        now,
                    ),
                )
        return len(scenes)

    def list_scenes(
        self, material_id: str | None = None, character_id: str | None = None
    ) -> list[Scene]:
        """按叙事顺序列出场景。

        ``character_id`` 给了就只返回**该人物出场的**场景——
        这正是 Stage ③ 的输入。
        """
        sql = f"SELECT * FROM {TABLE_MATERIAL_SCENES}"
        where: list[str] = []
        params: list[Any] = []
        if material_id:
            where.append("material_id = ?")
            params.append(material_id)
        if character_id:
            sql += (
                f" JOIN {TABLE_CHARACTER_SCENES} cs"
                f" ON cs.scene_id = {TABLE_MATERIAL_SCENES}.scene_id"
            )
            where.append("cs.character_id = ?")
            params.append(character_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY material_id, seq"
        return [row_to_scene(r) for r in self.db.query_all(sql, params)]

    def get_scene(self, scene_id: str) -> Scene | None:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_MATERIAL_SCENES} WHERE scene_id = ?",
            (scene_id,),
        )
        return row_to_scene(rows[0]) if rows else None

    # ── 出场索引 ───────────────────────────────
    def replace_character_scenes(
        self, character_id: str, rows: list[CharacterScene]
    ) -> int:
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHARACTER_SCENES} WHERE character_id = ?",
                (character_id,),
            )
            for row in rows:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHARACTER_SCENES}
                        (character_id, scene_id, mention_count, confidence, role)
                    VALUES (?,?,?,?,?)
                    """,
                    (
                        row.character_id,
                        row.scene_id,
                        row.mention_count,
                        row.confidence,
                        row.role,
                    ),
                )
        return len(rows)

    def list_character_scenes(
        self, character_id: str | None = None, material_id: str | None = None
    ) -> list[CharacterScene]:
        sql = (
            f"SELECT cs.* FROM {TABLE_CHARACTER_SCENES} cs"
            f" JOIN {TABLE_MATERIAL_SCENES} s ON s.scene_id = cs.scene_id"
        )
        where: list[str] = []
        params: list[Any] = []
        if character_id:
            where.append("cs.character_id = ?")
            params.append(character_id)
        if material_id:
            where.append("s.material_id = ?")
            params.append(material_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY s.material_id, s.seq"
        return [row_to_character_scene(r) for r in self.db.query_all(sql, params)]

    # ── 事件账本 ───────────────────────────────
    def add_events(self, events: list[CharacterEvent]) -> int:
        """写入事件（幂等——同一条 event_id 覆盖写）。"""
        with self.db.transaction():
            for ev in events:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHARACTER_EVENTS}
                        (event_id, character_id, material_id, scene_id, chapter_no,
                         seq, actor, kind, target, summary, quote, outcome,
                         time_marker, value_marker, speech_features, attribution,
                         batch_id, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(event_id) DO UPDATE SET
                        kind=excluded.kind, target=excluded.target,
                        summary=excluded.summary, quote=excluded.quote,
                        outcome=excluded.outcome, time_marker=excluded.time_marker,
                        value_marker=excluded.value_marker,
                        speech_features=excluded.speech_features,
                        attribution=excluded.attribution,
                        batch_id=excluded.batch_id
                    """,
                    (
                        ev.event_id,
                        ev.character_id,
                        ev.material_id,
                        ev.scene_id,
                        ev.chapter_no,
                        ev.seq,
                        ev.actor,
                        ev.kind,
                        ev.target,
                        ev.summary,
                        ev.quote,
                        ev.outcome,
                        ev.time_marker,
                        ev.value_marker,
                        json.dumps(ev.speech_features, ensure_ascii=False),
                        ev.attribution,
                        ev.batch_id,
                        ev.created_at or _now(),
                    ),
                )
        return len(events)

    def list_events(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[CharacterEvent]:
        sql = f"SELECT * FROM {TABLE_CHARACTER_EVENTS} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        sql += " ORDER BY chapter_no, seq, event_id"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        return [row_to_event(r) for r in self.db.query_all(sql, params)]

    def count_events(self, character_id: str, batch_id: str | None = None) -> int:
        sql = (
            f"SELECT COUNT(*) AS n FROM {TABLE_CHARACTER_EVENTS}"
            " WHERE character_id = ?"
        )
        params: list[Any] = [character_id]
        if batch_id:
            sql += " AND batch_id = ?"
            params.append(batch_id)
        row = self.db.query_one(sql, params)
        return int(row["n"]) if row else 0

    def has_batch(self, character_id: str, batch_id: str) -> bool:
        """这个批次已经扫过了吗？（增量缓存）"""
        return self.count_events(character_id, batch_id) > 0

    # ── 章级摘要 ───────────────────────────────
    def replace_digests(
        self, character_id: str, material_id: str, digests: list[ChapterDigest]
    ) -> int:
        """整批替换某份资料的章级摘要（重扫时先清后写）。"""
        self.db.execute(
            f"DELETE FROM {TABLE_CHAPTER_DIGESTS}"
            " WHERE character_id = ? AND material_id = ?",
            (character_id, material_id),
        )
        return self.add_digests(digests)

    def add_digests(self, digests: list[ChapterDigest]) -> int:
        if not digests:
            return 0
        with self.db.transaction():
            for d in digests:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHAPTER_DIGESTS} (digest_id, character_id,
                        material_id, chapter_no, chapter_title, story, dialogue,
                        actions, outcome, scenes, events, created_at, cache_key)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(digest_id) DO UPDATE SET
                        chapter_title=excluded.chapter_title,
                        story=excluded.story, dialogue=excluded.dialogue,
                        actions=excluded.actions, outcome=excluded.outcome,
                        scenes=excluded.scenes, events=excluded.events,
                        cache_key=excluded.cache_key
                    """,
                    (
                        d.digest_id,
                        d.character_id,
                        d.material_id,
                        d.chapter_no,
                        d.chapter_title,
                        d.story,
                        json.dumps(
                            [x.model_dump() for x in d.dialogue], ensure_ascii=False
                        ),
                        json.dumps(d.actions, ensure_ascii=False),
                        d.outcome,
                        json.dumps(d.scenes, ensure_ascii=False),
                        json.dumps(d.events, ensure_ascii=False),
                        d.created_at or _now(),
                        d.cache_key,
                    ),
                )
        return len(digests)

    def list_digests(
        self,
        character_id: str,
        material_id: str | None = None,
    ) -> list[ChapterDigest]:
        sql = f"SELECT * FROM {TABLE_CHAPTER_DIGESTS} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        sql += " ORDER BY material_id, chapter_no"
        return [row_to_digest(r) for r in self.db.query_all(sql, params)]

    def get_digest_by_chapter(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> ChapterDigest | None:
        """取某人在某章的摘要（缓存判定用）。"""
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHAPTER_DIGESTS}"
            " WHERE character_id = ? AND material_id = ? AND chapter_no = ?",
            (character_id, material_id, chapter_no),
        )
        if not rows:
            return None
        return row_to_digest(rows[0])

    def delete_digests(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        sql = f"DELETE FROM {TABLE_CHAPTER_DIGESTS} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        return self.db.execute(sql, params)

    def delete_events(self, character_id: str, material_id: str | None = None) -> int:
        sql = f"DELETE FROM {TABLE_CHARACTER_EVENTS} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        cur = self.db.execute(sql, params)
        return cur

    def list_batch_ids(self, character_id: str) -> list[str]:
        rows = self.db.query_all(
            f"SELECT DISTINCT batch_id FROM {TABLE_CHARACTER_EVENTS}"
            " WHERE character_id = ? AND batch_id <> ''",
            (character_id,),
        )
        return [r["batch_id"] for r in rows]

    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部扫描痕迹。

        **必须做**——否则删了书，场景树和事件账本还留在库里，
        变成没人认领的孤儿行；下次同 id 的资料进来还会读到旧数据。
        """
        cur = self.db.execute(
            f"DELETE FROM {TABLE_CHARACTER_SCENES}"
            " WHERE scene_id IN (SELECT scene_id FROM"
            f" {TABLE_MATERIAL_SCENES} WHERE material_id = ?)",
            (material_id,),
        )
        self.db.execute(
            f"DELETE FROM {TABLE_CHARACTER_EVENTS} WHERE material_id = ?",
            (material_id,),
        )
        # 章级摘要也要清——它同样依赖这份正文，
        # 留着就是孤儿行，而且正文换了以后旧摘要必然失效。
        self.db.execute(
            f"DELETE FROM {TABLE_CHAPTER_DIGESTS} WHERE material_id = ?",
            (material_id,),
        )
        self.db.execute(
            f"DELETE FROM {TABLE_MATERIAL_SCENES} WHERE material_id = ?",
            (material_id,),
        )
        return cur

    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部扫描痕迹。"""
        cur = self.db.execute(
            f"DELETE FROM {TABLE_CHARACTER_EVENTS} WHERE character_id = ?",
            (character_id,),
        )
        self.db.execute(
            f"DELETE FROM {TABLE_CHAPTER_DIGESTS} WHERE character_id = ?",
            (character_id,),
        )
        self.db.execute(
            f"DELETE FROM {TABLE_CHARACTER_SCENES} WHERE character_id = ?",
            (character_id,),
        )
        return cur
