"""导出「人物画像检查库」—— 检查数据是否齐、视图是否可用。"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, "scripts")

from export_profile_db import export  # noqa: E402


def _mini_library(path: Path) -> None:
    """造一个只含三章、三条观察、两条事实的最小主库。"""
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE character_chapter_profiles (
        profile_id TEXT PRIMARY KEY, character_id TEXT, material_id TEXT,
        chapter_no INTEGER, chapter_title TEXT, story_line TEXT,
        turning_point TEXT, scenes TEXT, coverage TEXT, cache_key TEXT,
        created_at TEXT, updated_at TEXT);
    CREATE TABLE chapter_observations (
        observation_id TEXT PRIMARY KEY, profile_id TEXT, character_id TEXT,
        material_id TEXT, chapter_no INTEGER, kind TEXT, title TEXT,
        detail TEXT, quote TEXT, scene_id TEXT, source TEXT,
        strength TEXT, created_at TEXT);
    CREATE TABLE material_facts (
        fact_id TEXT PRIMARY KEY, material_id TEXT, character_id TEXT,
        category TEXT, title TEXT, detail TEXT, evidence TEXT,
        source_kind TEXT, created_at TEXT);
    """)
    db.execute(
        "INSERT INTO character_chapter_profiles VALUES"
        "('p1','poirot','m1',2,'第二章','故事线二','转折二','[]','{}','k1','','')"
    )
    db.execute(
        "INSERT INTO character_chapter_profiles VALUES"
        "('p2','poirot','m1',10,'第十章','故事线十','转折十','[]','{}','k2','','')"
    )
    db.execute(
        "INSERT INTO chapter_observations VALUES"
        "('o1','p1','poirot','m1',2,'speech_habit','短问','连环短问',"
        "'“你能肯定吗？”','s1','第2章','certain','')"
    )
    db.execute(
        "INSERT INTO chapter_observations VALUES"
        "('o2','p2','poirot','m1',10,'value','证据','宁可悬着','','s2',"
        "'第10章','certain','')"
    )
    db.execute(
        "INSERT INTO material_facts VALUES"
        "('f1','m1','poirot','speech_habit','短问','连环短问',"
        "'[{\"quote\":\"“你能肯定吗？”\",\"source\":\"第2章\"}]','scan','')"
    )
    db.execute(
        "INSERT INTO material_facts VALUES"
        "('f2','m1','poirot','value','证据','宁可悬着','[]','scan','')"
    )
    # 别的人物的数据——不应被导出
    db.execute(
        "INSERT INTO character_chapter_profiles VALUES"
        "('p3','holmes','m1',1,'第一章','别人的','别人的','[]','{}','k3','','')"
    )
    db.commit()
    db.close()


def test_export_creates_inspectable_db(tmp_path):
    """导出的库：表齐、只含目标人物、视图可查、章号数值排序。"""
    src = tmp_path / "library.db"
    _mini_library(src)
    out = tmp_path / "inspect.db"

    counts = export(src, "poirot", out)
    assert counts["chapter_profiles"] == 2
    assert counts["observations"] == 2
    assert counts["facts"] == 2

    db = sqlite3.connect(out)
    # 章号按数值排序：2 在 10 前面（TEXT 排序会是 10 < 2）
    nos = [
        r[0] for r in db.execute(
            "SELECT 章号 FROM v_chapter_summary ORDER BY 章号"
        )
    ]
    assert nos == [2, 10]

    # 视图：引文平铺、无引文事实可见
    rows = {
        r[0]: (r[1], r[2])
        for r in db.execute(
            "SELECT 标题, 引文数, 全部引文 FROM v_facts_with_quote"
        ).fetchall()
    }
    assert rows["短问"][0] == 1
    assert "你能肯定吗" in rows["短问"][1]
    assert rows["证据"][0] == 0

    # 只含目标人物
    n = db.execute(
        "SELECT COUNT(*) FROM chapter_profiles WHERE character_id != 'poirot'"
    ).fetchone()[0]
    assert n == 0
    db.close()
