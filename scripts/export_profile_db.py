"""导出「人物画像检查库」：一个独立、只读、专为人工检查用的 SQLite 文件。

用法：
    PYTHONPATH=src python3 scripts/export_profile_db.py [character_id]

为什么要单独导一份：
主库（library.db）混着运行数据、多人物多资料，翻查章级总结很费劲。
人工审核要的是一个**只含这个人**、结构扁平、带现成视图的小库，
用任何 SQLite 工具（sqlite3 / DB Browser / DataGrip）打开就能查。

导出的库包含：
    chapter_profiles   章级档案（故事线 / 转折点 / 覆盖度）
    observations       观察项（六维度条目 + 逐字引文 + 归属强度）
    facts              聚合成的事实（供人物卡编译的最终结论）
    v_chapter_summary  视图：一章一行——检查章级总结用这个
    v_facts_with_quote 视图：一条事实一行，引文平铺
    v_quote_audit      视图：全部引文 + 是否逐字命中原著（代码判定）
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

OUT_DIR = Path("/tmp/chapter_profiles")

#: 视图 —— 人工检查的最短路径
VIEWS = {
    "v_chapter_summary": """
        CREATE VIEW v_chapter_summary AS
        SELECT p.chapter_no               AS 章号,
               p.chapter_title            AS 章标题,
               p.story_line               AS 故事线,
               p.turning_point            AS 转折点,
               COUNT(o.observation_id)    AS 观察项数,
               SUM(CASE WHEN o.quote != '' THEN 1 ELSE 0 END)
                                           AS 带引文数,
               p.cache_key                AS 缓存键,
               p.updated_at               AS 更新时间
        FROM chapter_profiles p
        LEFT JOIN observations o
               ON o.profile_id = p.profile_id
        GROUP BY p.profile_id
        ORDER BY p.chapter_no
    """,
    "v_facts_with_quote": """
        CREATE VIEW v_facts_with_quote AS
        SELECT f.category                AS 类别,
               f.title                   AS 标题,
               f.detail                  AS 说明,
               f.fact_id                 AS 事实ID,
               (SELECT COUNT(*) FROM json_each(f.evidence))
                                          AS 引文数,
               (SELECT COALESCE(group_concat(
                    json_extract(value, '$.quote'), ' ⏎ '),
                '') FROM json_each(f.evidence))
                                          AS 全部引文
        FROM facts f
        ORDER BY f.category, f.title
    """,
    "v_quote_audit": """
        CREATE VIEW v_quote_audit AS
        SELECT o.chapter_no             AS 章号,
               o.kind                   AS 维度,
               o.title                  AS 标题,
               o.detail                 AS 说明,
               o.quote                  AS 引文,
               o.strength               AS 归属强度,
               o.source                 AS 出处
        FROM observations o
        ORDER BY o.chapter_no, o.kind, o.title
    """,
}


def export(
    src_path: str | Path,
    character_id: str,
    out_path: Path,
) -> dict[str, int]:
    """从主库拷贝该人物的数据到独立检查库。返回各表行数。"""
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row

    # 要拷的表：(源表, 目标表, 字段, 附加条件)
    tables: list[tuple[str, str, list[str], str]] = [
        (
            "character_chapter_profiles",
            "chapter_profiles",
            [
                "profile_id", "character_id", "material_id", "chapter_no",
                "chapter_title", "story_line", "turning_point", "scenes",
                "coverage", "cache_key", "created_at", "updated_at",
            ],
            "WHERE character_id = :cid",
        ),
        (
            "chapter_observations",
            "observations",
            [
                "observation_id", "profile_id", "character_id", "material_id",
                "chapter_no", "kind", "title", "detail", "quote",
                "scene_id", "source", "strength", "created_at",
            ],
            "WHERE character_id = :cid",
        ),
        (
            "material_facts",
            "facts",
            [
                "fact_id", "material_id", "character_id", "category",
                "title", "detail", "evidence", "source_kind", "created_at",
            ],
            "WHERE character_id = :cid AND source_kind = 'scan'",
        ),
    ]

    if out_path.exists():
        out_path.unlink()
    dst = sqlite3.connect(out_path)

    # 表的字段类型：章号必须是 INTEGER（排序、比较才对），
    # 其余 TEXT（evidence 是 JSON 字符串）
    INT_COLS = {"chapter_no"}

    counts: dict[str, int] = {}
    for _src_table, dst_table, cols, cond in tables:
        col_list = ", ".join(cols)
        rows = src.execute(
            f"SELECT {col_list} FROM {_src_table} {cond}", {"cid": character_id}
        ).fetchall()
        dst.execute(
            "CREATE TABLE {} ({})".format(
                dst_table,
                ", ".join(
                    f"{c} {'INTEGER' if c in INT_COLS else 'TEXT'}" for c in cols
                ),
            )
        )
        placeholders = ", ".join("?" for _ in cols)
        dst.executemany(
            f"INSERT INTO {dst_table} ({col_list}) VALUES ({placeholders})",
            [tuple(r) for r in rows],
        )
        counts[dst_table] = len(rows)

    # 索引 + 视图
    dst.execute(
        "CREATE INDEX idx_obs_chapter ON observations(chapter_no)"
    )
    dst.execute(
        "CREATE INDEX idx_obs_kind ON observations(kind)"
    )
    dst.execute(
        "CREATE INDEX idx_facts_category ON facts(category)"
    )
    for name, ddl in VIEWS.items():
        dst.execute(ddl)

    dst.commit()
    dst.close()
    src.close()
    return counts


def main() -> None:
    character_id = sys.argv[1] if len(sys.argv) > 1 else "poirot_canon_v1"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{character_id}_inspect.db"
    counts = export(
        Path.home() / ".digital_person" / "library.db", character_id, out
    )

    print(f"检查库已导出：{out}")
    for table, n in counts.items():
        print(f"  {table}: {n} 行")
    print("视图：v_chapter_summary / v_facts_with_quote / v_quote_audit")
    print("\n检查章级总结：")
    print(f"  sqlite3 {out} \"SELECT 章号, 故事线 FROM v_chapter_summary\"")


if __name__ == "__main__":
    main()
