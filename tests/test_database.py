"""数据库模块（FS-15）测试。

这个模块存在的理由是：**多个上层模块共用一个数据库**。
所以测试的重点不是"能不能建表"，而是：

1. **唯一连接** —— 各 repo 拿到的是同一条连接；
2. **模型登记簿** —— 各业务模块注册自己的表，DDL 统一汇总；
3. **跨模块事务** —— 两个模块的写操作在同一个事务里，一起提交 / 一起回滚；
4. **repo 登记簿** —— 按名字懒加载仓储。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]

from digital_person.contracts.library import Material
from digital_person.core.fs.database import (
    Database,
    ModelRegistry,
    RepoBase,
    SqliteConnection,
    TableDefinition,
)
from digital_person.core.fs.database.material_repo import MaterialRepo
from digital_person.core.fs.material_store import (
    MATERIAL_TABLES,
    material_migrations,
)


# ── 测试用的第二个业务模块（模拟记忆库） ──────────────
MEMORIES_DDL = """
CREATE TABLE IF NOT EXISTS memories (
    memory_id TEXT PRIMARY KEY,
    content   TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT ''
);
"""

MEMORIES_TABLE = TableDefinition(
    "memories",
    MEMORIES_DDL,
    mapper=lambda row: {"memory_id": row["memory_id"], "content": row["content"]},
)


class MemoryRepo(RepoBase):
    """假想的记忆库仓储 —— 只写自己的 SQL。"""

    def add_memory(self, memory_id: str, content: str) -> str:
        self.execute(
            "INSERT INTO memories (memory_id, content, created_at) VALUES (?,?,?)",
            (memory_id, content, "t"),
        )
        return memory_id

    def list_memories(self) -> list[str]:
        return [r["content"] for r in self.query_all("SELECT content FROM memories")]


@pytest.fixture()
def db(tmp_path):
    """一个装了「资料模块 + 假想记忆模块」的共享数据库。"""
    database = Database(str(tmp_path / "shared.db"))
    database.register_models(MATERIAL_TABLES)
    database.register_models([MEMORIES_TABLE])
    database.register_repo("material", lambda: MaterialRepo(database.connection))
    database.register_repo("memory", lambda: MemoryRepo(database.connection))
    for migration in material_migrations():
        database.register_migration(migration)
    database.initialize()
    return database


# ══════════════════════════════════════════════════════
# 连接管理
# ══════════════════════════════════════════════════════
def test_connection_creates_parent_directory(tmp_path):
    """连接管理负责把数据库文件的父目录建出来。"""
    target = tmp_path / "nested" / "deep" / "app.db"
    conn = SqliteConnection(str(target))
    assert target.parent.exists()
    conn.close()


def test_connection_transaction_rolls_back():
    """事务异常时回滚：不能提交半成品。"""
    conn = SqliteConnection(":memory:")
    conn.script("CREATE TABLE t (id TEXT PRIMARY KEY, v TEXT);")
    with pytest.raises(RuntimeError):
        with conn.transaction():
            conn.execute("INSERT INTO t VALUES ('a','1')")
            raise RuntimeError("boom")
    assert conn.query_one("SELECT COUNT(*) AS n FROM t")["n"] == 0
    conn.close()


def test_connection_nested_transaction_uses_savepoint():
    """嵌套事务：内层失败只回滚内层，外层继续。"""
    conn = SqliteConnection(":memory:")
    conn.script("CREATE TABLE t (id TEXT PRIMARY KEY);")
    with conn.transaction():
        conn.execute("INSERT INTO t VALUES ('outer')")
        with pytest.raises(ValueError):
            with conn.transaction():
                conn.execute("INSERT INTO t VALUES ('inner')")
                raise ValueError("inner fails")
        conn.execute("INSERT INTO t VALUES ('after')")
    ids = [r["id"] for r in conn.query_all("SELECT id FROM t")]
    assert ids == ["outer", "after"]
    conn.close()


# ══════════════════════════════════════════════════════
# 模型登记簿
# ══════════════════════════════════════════════════════
def test_model_registry_collects_ddl():
    """各模块注册自己的表，DDL 由登记簿统一汇总。"""
    registry = ModelRegistry()
    registry.register(MEMORIES_TABLE)
    assert registry.has("memories")
    assert registry.names == ["memories"]
    assert "CREATE TABLE IF NOT EXISTS memories" in registry.ddl()
    assert registry.mapper("memories") is not None
    assert registry.mapper("nope") is None


def test_database_builds_only_registered_tables(db):
    """Database 只建登记过的表。"""
    tables = {
        r["name"]
        for r in db.connection.query_all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"characters", "materials", "material_chunks", "memories"} <= tables
    assert "not_registered" not in tables


# ══════════════════════════════════════════════════════
# 唯一连接 + 跨模块事务
# ══════════════════════════════════════════════════════
def test_all_repos_share_one_connection(db):
    """各模块的 repo 拿到的是同一条连接。"""
    material = db.repo("material")
    memory = db.repo("memory")
    assert material.db is memory.db
    assert material.db is db.connection


def test_cross_module_transaction_commits_together(db):
    """两个模块的写在同一个事务里：一起提交。"""
    material = db.repo("material")
    memory = db.repo("memory")
    with db.transaction():
        material.add_material(Material(material_id="m1", title="跨模块测试书"))
        memory.add_memory("mem1", "记住这件事")
    assert material.get_material("m1") is not None
    assert memory.list_memories() == ["记住这件事"]


def test_cross_module_transaction_rolls_back_together(db):
    """一个模块失败 → 另一个模块的写也一起回滚。"""
    material = db.repo("material")
    memory = db.repo("memory")
    with pytest.raises(RuntimeError):
        with db.transaction():
            material.add_material(Material(material_id="m2", title="会回滚的书"))
            memory.add_memory("mem2", "不该留下")
            raise RuntimeError("boom")
    assert material.get_material("m2") is None
    assert memory.list_memories() == []


def test_repo_registry_lazy_and_cached(db):
    """repo 按名字懒加载，且同一个名字拿到同一个实例。"""
    first = db.repo("material")
    assert db.repo("material") is first
    with pytest.raises(KeyError):
        db.repo("not_registered")


# ══════════════════════════════════════════════════════
# 迁移
# ══════════════════════════════════════════════════════
def test_migrations_run_after_ddl(db):
    """迁移在全部 DDL 之后跑——迁移里可以判断新表在不在。"""
    tables = {
        r["name"]
        for r in db.connection.query_all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "materials" in tables
    # 迁移钩子已被执行过（无旧表时不做归档，但不该报错）
    assert "_legacy_works" not in tables


def test_database_initialize_is_idempotent(db):
    """重复 initialize 不应报错，也不应重复建表。"""
    db.initialize()
    db.initialize()
    assert db.repo("material").list_materials() == []


def test_merged_card_changes_survive_restart(tmp_path):
    """用户在 detail 页合并写入的改动必须跨进程留在数据库里。"""
    from digital_person.app.container import build_application
    from digital_person.app.fixtures import ALL_CARDS
    from digital_person.core.fs.feature_flags import AppConfig

    db = tmp_path / "merged.db"
    app = build_application(config=AppConfig(db_path=str(db)))
    card = next(c for c in ALL_CARDS if c.meta.character_id == "poirot_canon_v1")
    app.cards.save(card)

    edited = app.cards.get("poirot_canon_v1")
    edited.core_traits.traits = [edited.core_traits.traits[0].model_copy(
        update={"name": "合并后新特质"}
    )]
    app.cards.update(edited)

    app2 = build_application(config=AppConfig(db_path=str(db)))
    after = app2.cards.get("poirot_canon_v1")
    assert after is not None
    assert after.core_traits.traits[0].name == "合并后新特质"


# ── 人物卡落库（BU-03） ─────────────────────────────
def test_character_cards_are_persisted_in_sqlite(tmp_path):
    """人物卡必须落库——以前只存在内存里，进程一退就没了。"""
    from digital_person.app.container import build_application
    from digital_person.core.fs.feature_flags import AppConfig
    from digital_person.app.fixtures import ALL_CARDS

    db = tmp_path / "cards.db"
    app = build_application(config=AppConfig(db_path=str(db)))
    for card in ALL_CARDS:
        app.cards.save(card)

    # 重新开一个应用（模拟进程重启）→ 卡片还在
    app2 = build_application(config=AppConfig(db_path=str(db)))
    ids = {c.meta.character_id for c in app2.cards.list_all()}
    assert "holmes_canon_v1" in ids
    holmes = app2.cards.get("holmes_canon_v1")
    assert holmes is not None
    assert holmes.meta.name == "夏洛克·福尔摩斯"
    assert holmes.core_traits.traits


def test_character_card_version_increments_on_update(tmp_path):
    """保存（更新）会自增版本号。"""
    from digital_person.app.container import build_application
    from digital_person.core.fs.feature_flags import AppConfig
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application(config=AppConfig(db_path=str(tmp_path / "v.db")))
    card = ALL_CARDS[0]
    app.cards.save(card)
    before = app.cards.get(card.meta.character_id).meta.version

    app.cards.update(card)
    updated = app.cards.get(card.meta.character_id)
    assert updated.meta.version != before


def test_character_card_delete_removes_row(tmp_path):
    from digital_person.app.container import build_application
    from digital_person.core.fs.feature_flags import AppConfig
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application(config=AppConfig(db_path=str(tmp_path / "d.db")))
    card = ALL_CARDS[0]
    app.cards.save(card)
    assert app.cards.delete(card.meta.character_id) is True
    assert app.cards.get(card.meta.character_id) is None


def test_character_cards_share_the_same_connection_as_materials(tmp_path):
    """人物卡与资料共用一个 Database → 天然在同一个事务边界里。"""
    from digital_person.app.container import build_application
    from digital_person.core.fs.feature_flags import AppConfig

    app = build_application(config=AppConfig(db_path=str(tmp_path / "s.db")))
    card_repo = app.database.repo("card")
    material_repo = app.database.repo("material")
    assert card_repo.db is material_repo.db

    # 跨模块事务：写人物卡 + 写资料，一起提交
    from digital_person.contracts.character import (
        BehaviorStyle,
        CharacterCard,
        CharacterMeta,
        CoreTraits,
        Experience,
        ExpressionStyle,
        Intellect,
        Knowledge,
        Worldview,
    )
    from digital_person.contracts.library import CharacterEntry

    with app.database.transaction():
        card_repo.save_card(
            CharacterCard(
                meta=CharacterMeta(character_id="tx_probe", name="事务探针"),
                core_traits=CoreTraits(summary=""),
                intellect=Intellect(reasoning_style=""),
                knowledge=Knowledge(),
                experience=Experience(),
                worldview=Worldview(worldview="", values="", life_philosophy=""),
                expression_style=ExpressionStyle(tone=""),
                behavior_style=BehaviorStyle(),
            )
        )
        material_repo.upsert_character(
            CharacterEntry(character_id="tx_probe", name="事务探针")
        )

    assert app.cards.get("tx_probe") is not None
    assert material_repo.get_character("tx_probe") is not None


# ── 嵌入必须是进程间稳定的 ──────────────────────────
def test_embedding_is_stable_across_processes():
    """确定性哈希嵌入必须**跨进程**稳定。

    内置 ``hash()`` 对字符串带 PYTHONHASHSEED 随机盐——
    同一个词在不同进程里落到不同的桶，导致：
    同一份资料重启后向量变了、召回的块变了、抽取结果不可复现。
    这里起一个**不同 PYTHONHASHSEED** 的子进程来验证。
    """
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, %r);"
        "from digital_person.core.fs.database.material_repo import embed;"
        "print(round(sum(embed('波洛在列车上检查死者的行李')), 10))"
    ) % str(ROOT / "src")

    outputs = set()
    for seed in ("0", "1", "424242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(ROOT),
        )
        assert proc.returncode == 0, proc.stderr
        outputs.add(proc.stdout.strip())
    assert len(outputs) == 1, f"嵌入在不同 PYTHONHASHSEED 下不一致: {outputs}"


def test_vector_service_uses_the_same_stable_hash():
    """FS-03 的向量服务与资料仓储必须用**同一个**哈希实现，别各写一份。"""
    from digital_person.core.fs.database.material_repo import _tokenize, embed
    from digital_person.core.fs.vector.vector import stable_embed, tokenize

    a = embed("波洛检查行李")
    b = stable_embed(tokenize("波洛检查行李"))
    assert all(abs(x - y) < 1e-12 for x, y in zip(a, b))
    # 分词也要一致
    assert set(_tokenize("波洛检查行李")) == set(tokenize("波洛检查行李"))


def test_material_chunk_vectors_are_recomputed_by_migration():
    """旧向量是用带随机盐的哈希算的——迁移必须重算。"""
    import json

    from digital_person.core.fs.material_store.material_store import (
        migrate_material_chunk_vectors,
    )
    from digital_person.core.fs.database.material_repo import embed

    db = Database(":memory:")
    db.register_models(MATERIAL_TABLES)
    db.initialize()
    repo = MaterialRepo(db.connection)

    repo.add_material(
        Material(
            material_id="vecprobe",
            title="向量探针",
            content="波洛在列车上检查死者的行李，发现了一把手枪。",
        )
    )
    repo.replace_chunks("vecprobe", ["波洛在列车上检查死者的行李，发现了一把手枪。"])
    rows = db.connection.query_all(
        "SELECT chunk_id, text, vector FROM material_chunks"
    )
    assert rows
    # 故意写坏向量（模拟旧版落库的值）
    for row in rows:
        db.connection.execute(
            "UPDATE material_chunks SET vector = ? WHERE chunk_id = ?",
            (json.dumps([0.0] * 256), row["chunk_id"]),
        )

    migrate_material_chunk_vectors(db.connection)

    for row in db.connection.query_all(
        "SELECT chunk_id, text, vector FROM material_chunks"
    ):
        stored = json.loads(row["vector"])
        fresh = embed(row["text"])
        assert all(abs(a - b) < 1e-12 for a, b in zip(stored, fresh))


def test_material_origin_column_is_added_by_migration():
    """旧库没有 origin 列——迁移必须补上，且默认 library。

    默认 library = 默认不连带删除，
    宁可多留一份没人引用的资料，也不能毁了用户上传的内容。
    """
    from digital_person.core.fs.material_store.material_store import (
        migrate_material_origin,
    )

    db = Database(":memory:")
    db.register_models(MATERIAL_TABLES)
    db.initialize()
    # 手工删掉 origin 列，模拟旧库
    db.connection.execute("ALTER TABLE materials DROP COLUMN origin")
    assert "origin" not in db.connection.table_columns("materials")

    migrate_material_origin(db.connection)

    assert "origin" in db.connection.table_columns("materials")
    repo = MaterialRepo(db.connection)
    repo.add_material(Material(material_id="m1", title="旧书"))
    assert repo.get_material("m1").origin == "library"
