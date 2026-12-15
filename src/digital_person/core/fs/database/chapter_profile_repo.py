"""FS-17 章级档案仓储 —— 所有 SQL 都在这里。

与 FS-16 的 `ScanRepo` 同构：继承 `RepoBase` 拿到**共享连接**，
因此章级档案与资料、人物卡落在同一个事务边界里。

聚合为什么放在 SQL 里而不是 Python：
跨章聚合要按「归一化标题」分组，几十万条观察项拉进 Python 再分组
既慢又没法用索引。归一化在 SQLite 里用 ``replace()`` 做——
只去空白和标点，不做同义改写（那需要模型，代价高且不稳定）。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from digital_person.contracts.chapter_profile import (
    BookChapterSummary,
    BookStoryFlow,
    ChapterObservation,
    ChapterProfile,
)
from digital_person.core.fs.database.database_base import RepoBase
from digital_person.core.fs.database.chapter_profile_model import (
    TABLE_BOOK_CHAPTER_SUMMARIES,
    TABLE_BOOK_STORY_FLOWS,
    TABLE_CHAPTER_OBSERVATIONS,
    TABLE_CHAPTER_PROFILES,
    row_to_book_chapter_summary,
    row_to_book_story_flow,
    row_to_observation,
    row_to_profile,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def profile_id_for(character_id: str, material_id: str, chapter_no: int) -> str:
    """章级档案主键——``sha1(人物 + 资料 + 章号)``。

    幂等：同一章重跑得到同一个 id，不会产生第二行。
    """
    raw = f"{character_id}:{material_id}:{chapter_no}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def observation_id_for(
    profile_id: str, kind: str, title: str, quote: str
) -> str:
    """观察项主键——``sha1(档案 + kind + 标题 + 引文)``。

    同一章重跑 → 同样的 id → 覆盖而不是重复。
    """
    raw = f"{profile_id}:{kind}:{title}:{quote}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


#: 标题归一化：去掉空白与标点。
#:
#: 「一次只前进一步」和「一次只应该前进一步」是同一条习惯，
#: 直接 ``GROUP BY title`` 会算成两条。
#:
#: 只做**保守**处理——不做同义改写。
_NORMALIZE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (" ", ""),
    ("　", ""),  # 全角空格
    ("\t", ""),
    ("\n", ""),
    ("，", ""),
    ("。", ""),
    ("、", ""),
    ("；", ""),
    ("：", ""),
    ("！", ""),
    ("？", ""),
    ("「", ""),
    ("」", ""),
    ("『", ""),
    ("』", ""),
    ("（", ""),
    ("）", ""),
    ("(", ""),
    (")", ""),
    ("《", ""),
    ("》", ""),
    ("“", ""),
    ("”", ""),
    ("‘", ""),
    ("’", ""),
    ("…", ""),
    ("—", ""),
    ("-", ""),
    ("·", ""),
    ("、", ""),
)


def normalize_title_sql(title: str) -> str:
    """把归一化规则编译成 SQL 表达式。

    SQLite 没有 ``regexp``，所以用嵌套 ``replace()``。
    """
    expr = "title"
    for src, dst in _NORMALIZE_REPLACEMENTS:
        expr = f"replace({expr}, '{src}', '{dst}')"
    return expr


class ChapterProfileRepo(RepoBase):
    """章级档案数据仓储。"""

    # ── 章级档案 ───────────────────────────────
    def replace_profile(
        self, profile: ChapterProfile, observations: list[ChapterObservation]
    ) -> int:
        """写一章的档案 + 它的观察项（**整章替换**）。

        整章替换而不是增量更新：一次抽取是「这一章的完整画像」，
        重跑时整份换掉——否则上一轮的条目会残留下来，
        用户看到的是「抽了两次的混合物」。
        """
        now = _now()
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_OBSERVATIONS} WHERE profile_id = ?",
                (profile.profile_id,),
            )
            self.db.execute(
                f"""
                INSERT INTO {TABLE_CHAPTER_PROFILES}
                    (profile_id, character_id, material_id, chapter_no,
                     chapter_title, story_line, turning_point, scenes, coverage,
                     cache_key, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    chapter_title=excluded.chapter_title,
                    story_line=excluded.story_line,
                    turning_point=excluded.turning_point,
                    scenes=excluded.scenes,
                    coverage=excluded.coverage,
                    cache_key=excluded.cache_key,
                    updated_at=excluded.updated_at
                """,
                (
                    profile.profile_id,
                    profile.character_id,
                    profile.material_id,
                    profile.chapter_no,
                    profile.chapter_title,
                    profile.story_line,
                    profile.turning_point,
                    json.dumps(profile.scenes, ensure_ascii=False),
                    json.dumps(profile.coverage, ensure_ascii=False),
                    profile.cache_key,
                    profile.created_at or now,
                    now,
                ),
            )
            for obs in observations:
                self.db.execute(
                    f"""
                    INSERT INTO {TABLE_CHAPTER_OBSERVATIONS}
                        (observation_id, profile_id, character_id, material_id,
                         chapter_no, kind, title, detail, quote, scene_id,
                         source, strength, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(observation_id) DO UPDATE SET
                        detail=excluded.detail,
                        quote=excluded.quote,
                        scene_id=excluded.scene_id,
                        source=excluded.source,
                        strength=excluded.strength
                    """,
                    (
                        observation_id_for(
                            profile.profile_id,
                            obs.kind.value,
                            obs.title,
                            obs.quote,
                        ),
                        profile.profile_id,
                        profile.character_id,
                        profile.material_id,
                        profile.chapter_no,
                        obs.kind.value,
                        obs.title,
                        obs.detail,
                        obs.quote,
                        obs.scene_id,
                        obs.source,
                        obs.strength,
                        now,
                    ),
                )
        return len(observations)

    def get_profile(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> ChapterProfile | None:
        """取某人在某章的档案（缓存判定用）。"""
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHAPTER_PROFILES}"
            " WHERE character_id = ? AND material_id = ? AND chapter_no = ?",
            (character_id, material_id, chapter_no),
        )
        if not rows:
            return None
        return row_to_profile(rows[0])

    def list_profiles_for_material(
        self, material_id: str
    ) -> list[ChapterProfile]:
        """一本书在**所有人物**名下的章级档案（书级摘要回填用）。"""
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_CHAPTER_PROFILES}"
            " WHERE material_id = ? ORDER BY chapter_no, character_id",
            (material_id,),
        )
        return [row_to_profile(r) for r in rows]

    def list_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> list[ChapterProfile]:
        sql = f"SELECT * FROM {TABLE_CHAPTER_PROFILES} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        sql += " ORDER BY material_id, chapter_no"
        return [row_to_profile(r) for r in self.db.query_all(sql, params)]

    def delete_profiles(
        self, character_id: str, material_id: str | None = None
    ) -> int:
        """删档案（连同它的观察项）。"""
        sql = f"DELETE FROM {TABLE_CHAPTER_PROFILES} WHERE character_id = ?"
        params: list[Any] = [character_id]
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        with self.db.transaction():
            cur = self.db.execute(sql, params)
            obs_sql = (
                f"DELETE FROM {TABLE_CHAPTER_OBSERVATIONS} WHERE character_id = ?"
            )
            obs_params: list[Any] = [character_id]
            if material_id:
                obs_sql += " AND material_id = ?"
                obs_params.append(material_id)
            self.db.execute(obs_sql, obs_params)
        return cur

    # ── 书级故事摘要 / 总体故事流程 ────────────
    def upsert_book_chapter_summary(self, item: BookChapterSummary) -> None:
        """写一本书的一章摘要（按 material_id + chapter_no 覆盖）。"""
        now = _now()
        self.db.execute(
            f"""
            INSERT INTO {TABLE_BOOK_CHAPTER_SUMMARIES}
                (material_id, chapter_no, chapter_title, summary,
                 turning_point, source_character_id, updated_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(material_id, chapter_no) DO UPDATE SET
                chapter_title=CASE WHEN excluded.chapter_title <> ''
                    THEN excluded.chapter_title
                    ELSE {TABLE_BOOK_CHAPTER_SUMMARIES}.chapter_title END,
                summary=CASE WHEN excluded.summary <> ''
                    THEN excluded.summary
                    ELSE {TABLE_BOOK_CHAPTER_SUMMARIES}.summary END,
                turning_point=CASE WHEN excluded.turning_point <> ''
                    THEN excluded.turning_point
                    ELSE {TABLE_BOOK_CHAPTER_SUMMARIES}.turning_point END,
                source_character_id=CASE WHEN excluded.source_character_id <> ''
                    THEN excluded.source_character_id
                    ELSE {TABLE_BOOK_CHAPTER_SUMMARIES}.source_character_id END,
                updated_at=excluded.updated_at
            """,
            (
                item.material_id,
                item.chapter_no,
                item.chapter_title,
                item.summary,
                item.turning_point,
                item.source_character_id,
                item.updated_at or now,
            ),
        )

    def list_book_chapter_summaries(
        self, material_id: str
    ) -> list[BookChapterSummary]:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_BOOK_CHAPTER_SUMMARIES}"
            " WHERE material_id = ? ORDER BY chapter_no",
            (material_id,),
        )
        return [row_to_book_chapter_summary(r) for r in rows]

    def upsert_book_story_flow(self, flow: BookStoryFlow) -> None:
        """写一本书的总体故事流程（每本书一行）。"""
        now = _now()
        self.db.execute(
            f"""
            INSERT INTO {TABLE_BOOK_STORY_FLOWS}
                (material_id, title, synopsis, key_points, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(material_id) DO UPDATE SET
                title=CASE WHEN excluded.title <> ''
                    THEN excluded.title
                    ELSE {TABLE_BOOK_STORY_FLOWS}.title END,
                synopsis=CASE WHEN excluded.synopsis <> ''
                    THEN excluded.synopsis
                    ELSE {TABLE_BOOK_STORY_FLOWS}.synopsis END,
                key_points=CASE WHEN excluded.key_points <> '[]'
                    THEN excluded.key_points
                    ELSE {TABLE_BOOK_STORY_FLOWS}.key_points END,
                updated_at=excluded.updated_at
            """,
            (
                flow.material_id,
                flow.title,
                flow.synopsis,
                json.dumps(flow.key_points, ensure_ascii=False),
                flow.updated_at or now,
            ),
        )

    def get_book_story_flow(self, material_id: str) -> BookStoryFlow | None:
        rows = self.db.query_all(
            f"SELECT * FROM {TABLE_BOOK_STORY_FLOWS} WHERE material_id = ?",
            (material_id,),
        )
        if not rows:
            return None
        return row_to_book_story_flow(rows[0])

    def delete_book_story(self, material_id: str) -> int:
        """删掉一本书的分章摘要与总体流程。"""
        with self.db.transaction():
            a = self.db.execute(
                f"DELETE FROM {TABLE_BOOK_CHAPTER_SUMMARIES}"
                " WHERE material_id = ?",
                (material_id,),
            )
            b = self.db.execute(
                f"DELETE FROM {TABLE_BOOK_STORY_FLOWS} WHERE material_id = ?",
                (material_id,),
            )
        return a + b

    # ── 观察项 ────────────────────────────────
    def list_observations(
        self,
        character_id: str,
        kind: str | None = None,
        material_id: str | None = None,
    ) -> list[ChapterObservation]:
        sql = (
            f"SELECT * FROM {TABLE_CHAPTER_OBSERVATIONS} WHERE character_id = ?"
        )
        params: list[Any] = [character_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if material_id:
            sql += " AND material_id = ?"
            params.append(material_id)
        sql += " ORDER BY chapter_no, kind, title"
        return [row_to_observation(r) for r in self.db.query_all(sql, params)]

    def list_observations_for_chapter(
        self, character_id: str, material_id: str, chapter_no: int
    ) -> list[ChapterObservation]:
        """某一章的观察项（补抄场景用）。

        观察项模型不带章号（章号在档案上），但表里有
        ``idx_obs_chapter`` 索引——按章查是原本就该支持的。
        """
        sql = (
            f"SELECT * FROM {TABLE_CHAPTER_OBSERVATIONS}"
            " WHERE character_id = ? AND material_id = ? AND chapter_no = ?"
            " ORDER BY kind, title"
        )
        rows = self.db.query_all(sql, [character_id, material_id, chapter_no])
        return [row_to_observation(r) for r in rows]

    def count_observations(
        self, character_id: str, kind: str | None = None
    ) -> int:
        sql = (
            f"SELECT COUNT(*) AS n FROM {TABLE_CHAPTER_OBSERVATIONS}"
            " WHERE character_id = ?"
        )
        params: list[Any] = [character_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        rows = self.db.query_all(sql, params)
        return int(rows[0]["n"]) if rows else 0

    def aggregate_by_kind(
        self, character_id: str, material_id: str
    ) -> list[dict[str, Any]]:
        """跨章聚合——**一条 SQL**。

        按「归一化标题」分组，统计：

        - ``chapters``：出现在几个不同章节（复现门槛的判据）
        - ``chapter_list``：具体是哪几章
        - ``certain_count``：其中多少条是确证的
        - ``quotes``：逐字引文（按章号去重）
        - ``details``：各章的说明（合并时取最长的那条）

        复现门槛是**代码判定**的，不靠模型自觉——
        这是章节优先架构相对旧链路最实在的改进。
        """
        norm = normalize_title_sql("title")
        # 分隔符说明：
        #   · 引文 / 说明可能本身含逗号 → 用 ``char(31)``（unit separator）分隔。
        #     这些字段**不用 DISTINCT**——SQLite 不允许
        #     ``GROUP_CONCAT(DISTINCT x, sep)``（会报
        #     "DISTINCT aggregates must have exactly one argument"）。
        #   · 章号是整数 → 可以用 DISTINCT + 默认逗号分隔。
        #
        # 引文与来源**必须绑在一起**传：
        # ``GROUP_CONCAT(quote)`` 与 ``GROUP_CONCAT(source)`` 是两个独立聚合，
        # SQLite 不保证它们的行序一致——分开取会错位。
        # 所以先用 ``char(30)`` 把一对拼起来，外层再用 ``char(31)`` 分隔。
        sql = f"""
            SELECT kind,
                   MIN(title)                  AS title,
                   COUNT(DISTINCT chapter_no)  AS chapters,
                   GROUP_CONCAT(DISTINCT chapter_no) AS chapter_list,
                   COUNT(CASE WHEN strength = 'certain' THEN 1 END) AS certain_count,
                   GROUP_CONCAT(quote || char(30) || source, char(31))
                                                AS quote_sources,
                   GROUP_CONCAT(detail, char(31))  AS details
            FROM {TABLE_CHAPTER_OBSERVATIONS}
            WHERE character_id = ? AND material_id = ?
            GROUP BY kind, {norm}
            ORDER BY kind, chapters DESC, title
        """
        rows = self.db.query_all(sql, [character_id, material_id])
        out: list[dict[str, Any]] = []
        for r in rows:
            pairs = _split_quote_sources(r["quote_sources"])
            out.append(
                {
                    "kind": r["kind"],
                    "title": r["title"] or "",
                    "chapters": int(r["chapters"] or 0),
                    "chapter_list": _split_ints(r["chapter_list"]),
                    "certain_count": int(r["certain_count"] or 0),
                    "quotes": [q for q, _ in pairs],
                    "sources": [s for _, s in pairs],
                    "details": _split_texts(r["details"]),
                }
            )
        return out

    def delete_material(self, material_id: str) -> int:
        """删掉一份资料的全部章级档案（含书级故事摘要与总体流程）。"""
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_OBSERVATIONS} WHERE material_id = ?",
                (material_id,),
            )
            self.db.execute(
                f"DELETE FROM {TABLE_BOOK_CHAPTER_SUMMARIES}"
                " WHERE material_id = ?",
                (material_id,),
            )
            self.db.execute(
                f"DELETE FROM {TABLE_BOOK_STORY_FLOWS} WHERE material_id = ?",
                (material_id,),
            )
            cur = self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_PROFILES} WHERE material_id = ?",
                (material_id,),
            )
        return cur

    def delete_character(self, character_id: str) -> int:
        """删掉一个人的全部章级档案。"""
        with self.db.transaction():
            self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_OBSERVATIONS} WHERE character_id = ?",
                (character_id,),
            )
            cur = self.db.execute(
                f"DELETE FROM {TABLE_CHAPTER_PROFILES} WHERE character_id = ?",
                (character_id,),
            )
        return cur


def _split_quote_sources(raw: Any) -> list[tuple[str, str]]:
    """拆「引文 + 来源」的对。

    外层用 ``char(31)`` 分隔元素，内层用 ``char(30)`` 分隔引文与来源。
    两个聚合合成一个，是为了避开 SQLite 不保证多聚合行序一致的问题。
    """
    if not raw:
        return []
    out: list[tuple[str, str]] = []
    for pair in str(raw).split("\x1f"):
        if not pair:
            continue
        quote, _, source = pair.partition("\x1e")
        out.append((quote, source))
    return out


def _split_texts(raw: Any) -> list[str]:
    """拆 ``GROUP_CONCAT`` 的结果。

    分隔符是 ``char(31)``（unit separator）——
    引文本身可能含逗号，用逗号分隔会把一条引文拆成两半。
    """
    if not raw:
        return []
    return [x for x in str(raw).split("\x1f") if x]


def _split_ints(raw: Any) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for x in str(raw).split(","):
        x = x.strip()
        if x.isdigit():
            out.append(int(x))
    return sorted(out)
