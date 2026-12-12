"""资料管理（FS-14 / BU-14 / IS-11）测试。

覆盖三条主线：

1. **三层封装**（connection / model / repo）：建表、事务、级联、去重、检索。
2. **上传书籍**：正文 / txt / epub 三种来源，解析 → 落盘 → 切块 → 入库。
3. **与人物库打通**：同一本书只有一份副本；上传后即可用于 RAG 抽取。
"""

from __future__ import annotations

import io
import os
import zipfile

import pytest

from digital_person.app.container import build_application
from digital_person.contracts.library import (
    CharacterEntry,
    ExtractedFact,
    Material,
)
from digital_person.core.fs.database import (
    Database,
    ModelRegistry,
    SqliteConnection,
    TableDefinition,
)
from digital_person.core.fs.database.material_repo import MaterialRepo
from digital_person.core.fs.material_store import (
    MATERIAL_TABLES,
    MaterialStore,
    material_ddl,
)

BOOK_TEXT = """第一章 雪夜列车

福尔摩斯仔细观察了雪地上的脚印，注意到鞋跟的深度，判断出凶手身材高大。

第二章 密室疑案

波罗反复追问证人的时间点，发现对方在撒谎。

第三章 十二位旅客

众人各有隐瞒，线索散落在每个人的行李中。
"""


def make_epub(chapters: dict[str, str]) -> bytes:
    """构造一个最小可用的 EPUB（zip + container.xml + opf + spine）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        manifest = "".join(
            f'<item id="c{i}" href="ch{i}.xhtml" media-type="application/xhtml+xml"/>'
            for i in range(len(chapters))
        )
        spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            f"<metadata><title>测试书</title></metadata>"
            f"<manifest>{manifest}</manifest><spine>{spine}</spine></package>",
        )
        for i, body in enumerate(chapters.values()):
            z.writestr(
                f"OEBPS/ch{i}.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
                "<title>x</title><style>p{}</style></head>"
                f"<body><h1>第{i + 1}章</h1>{body}</body></html>",
            )
    return buf.getvalue()


# ══════════════════════════════════════════════════════
# 一、三层封装：connection / model / repo
# ══════════════════════════════════════════════════════
def test_connection_creates_schema():
    """model 层负责建表。"""
    conn = SqliteConnection(":memory:")
    conn.script(material_ddl())
    tables = {r["name"] for r in conn.query_all("SELECT name FROM sqlite_master")}
    assert {"characters", "materials", "material_characters"} <= tables
    assert {"material_chunks", "material_facts"} <= tables


def test_connection_transaction_rolls_back():
    """事务异常时回滚：不能提交半成品。"""
    conn = SqliteConnection(":memory:")
    conn.script(material_ddl())
    with pytest.raises(RuntimeError):
        with conn.transaction():
            conn.execute(
                "INSERT INTO characters (character_id, name, created_at)"
                " VALUES (?,?,?)",
                ("c1", "张三丰", ""),
            )
            raise RuntimeError("boom")
    row = conn.query_one("SELECT COUNT(*) AS n FROM characters")
    assert row["n"] == 0


def test_repo_layer_is_independent_of_connection():
    """repo 层只依赖连接契约，可以单独组装。"""
    conn = SqliteConnection(":memory:")
    conn.script(material_ddl())
    repo = MaterialRepo(conn)
    saved = repo.add_material(
        Material(material_id="m1", title="测试书", content="正文", author="某作者")
    )
    assert saved.material_id == "m1"
    assert repo.get_material("m1").title == "测试书"


def make_store(db_path: str = ":memory:") -> MaterialStore:
    """按新结构组装：Database 注册表 + 注册仓储 → MaterialStore 门面。"""
    db = Database(db_path)
    db.register_models(MATERIAL_TABLES)
    db.register_repo("material", lambda: MaterialRepo(db.connection))
    db.initialize()
    return MaterialStore(db.repo("material"))


def test_store_material_crud_and_cascade():
    """资料增删改查；删资料 → 分块 / 关联 / 事实级联消失。"""
    store = make_store()
    store.upsert_character(CharacterEntry(character_id="c1", name="福尔摩斯"))
    mat = store.add_material(
        Material(material_id="m1", title="东方快车", content=BOOK_TEXT, author="阿加莎")
    )
    store.link_character("m1", "c1")
    store.replace_chunks("m1", ["第一块", "第二块"])
    store.add_facts(
        [
            ExtractedFact(
                fact_id="f1",
                material_id="m1",
                character_id="c1",
                category="trait",
                title="观察入微",
                detail="",
            )
        ]
    )
    assert store.chunk_count("m1") == 2
    assert store.list_facts(character_id="c1")

    assert store.delete_material("m1") is True
    assert store.get_material("m1") is None
    assert store.chunk_count("m1") == 0
    assert store.list_facts(character_id="c1") == []
    assert store.list_character_ids("m1") == []


def test_store_delete_character_cascades_only_unshared_work_materials():
    """删人物 → 关联与事实清理；多人共用的资料不该被烧掉。

    连带删除只针对**人物带进来的作品**（``origin='work'``）。
    用户自己在资料库上传的资料（``origin='library'``）一律保留——
    删人物只是删掉了它的一条关联而已，那本书是用户的。
    """
    store = make_store()
    store.upsert_character(CharacterEntry(character_id="c1", name="甲"))
    store.upsert_character(CharacterEntry(character_id="c2", name="乙"))
    shared = store.add_material(
        Material(material_id="m1", title="共读书", origin="work")
    )
    solo = store.add_material(
        Material(material_id="m2", title="专属书", origin="work")
    )
    store.link_character("m1", "c1")
    store.link_character("m1", "c2")
    store.link_character("m2", "c1")
    store.replace_chunks("m2", ["片段"])

    assert store.delete_character("c1") is True
    # 共读书还在（乙还引用着）
    assert store.get_material("m1") is not None
    assert store.list_character_ids("m1") == ["c2"]
    # 专属书连同分块一起没了
    assert store.get_material("m2") is None
    assert store.chunk_count("m2") == 0


def test_store_delete_character_keeps_library_uploaded_materials():
    """删人物**不能**连带删掉用户上传到资料库的书。

    这是一条真实的丢数据路径：
    用户把《东方快车谋杀案》上传到资料库，
    关联到某个人物（扫描用），
    然后删掉那个人物——书也跟着没了。

    资料是内容唯一存放处，不属于任何人物。
    """
    store = make_store()
    store.upsert_character(CharacterEntry(character_id="c1", name="甲"))
    book = store.add_material(
        Material(material_id="m1", title="东方快车谋杀案", origin="library")
    )
    store.link_character("m1", "c1")
    store.replace_chunks("m1", ["片段"])

    assert store.delete_character("c1") is True

    # 关联断了，但书还在
    assert store.get_material("m1") is not None
    assert store.list_character_ids("m1") == []
    assert store.chunk_count("m1") == 1


def test_material_origin_defaults_to_library():
    """默认来源是 library——默认不连带删除。

    宁可多留一份没人引用的资料，也不能毁了用户上传的内容。
    """
    assert Material(material_id="m1", title="书").origin == "library"


def test_store_find_material_deduplicates():
    """按标题（+作者）查已有资料——上传去重的基础。"""
    store = make_store()
    store.add_material(Material(material_id="m1", title="东方快车", author="阿加莎"))
    assert store.find_material("东方快车", author="阿加莎").material_id == "m1"
    assert store.find_material("东方快车", author="别的作者") is None
    assert store.find_material("不存在的书") is None


def test_store_search_chunks_filters_by_character():
    """检索支持按人物与资料过滤。"""
    store = make_store()
    store.upsert_character(CharacterEntry(character_id="c1", name="福尔摩斯"))
    store.upsert_character(CharacterEntry(character_id="c2", name="波洛"))
    store.add_material(Material(material_id="m1", title="甲书"))
    store.add_material(Material(material_id="m2", title="乙书"))
    store.link_character("m1", "c1")
    store.link_character("m2", "c2")
    store.replace_chunks("m1", ["雪地上的脚印判断出凶手身高"])
    store.replace_chunks("m2", ["雪地上的脚印判断出凶手身高"])

    hits = store.search_chunks("雪地 脚印", top_k=5, character_id="c1")
    assert hits and all(h.material_id == "m1" for h in hits)

    hits2 = store.search_chunks("雪地 脚印", top_k=5, material_ids=["m2"])
    assert hits2 and all(h.material_id == "m2" for h in hits2)


def test_store_migrates_legacy_works_table(tmp_path):
    """旧版 works / chunks / facts 迁进 materials 体系。"""
    import sqlite3

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE characters (character_id TEXT PRIMARY KEY, name TEXT NOT NULL,
          role TEXT, nation TEXT, aliases TEXT NOT NULL DEFAULT '[]',
          source_works TEXT NOT NULL DEFAULT '[]', author TEXT, notes TEXT,
          status TEXT NOT NULL DEFAULT 'draft', card_id TEXT,
          created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
        CREATE TABLE works (work_id TEXT PRIMARY KEY, character_id TEXT NOT NULL,
          title TEXT NOT NULL, author TEXT, nation TEXT, year TEXT,
          content TEXT NOT NULL DEFAULT '', chunk_count INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT '');
        CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, work_id TEXT NOT NULL,
          character_id TEXT NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL,
          vector TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT '');
        CREATE TABLE facts (fact_id TEXT PRIMARY KEY, character_id TEXT NOT NULL,
          work_id TEXT, category TEXT NOT NULL, title TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL DEFAULT '');
        """
    )
    conn.execute(
        "INSERT INTO characters VALUES ('c1','张三丰','道士','中国','[]','[]',NULL,NULL,"
        "'draft',NULL,'t','t')"
    )
    conn.execute(
        "INSERT INTO works VALUES ('w1','c1','倚天屠龙记','金庸',NULL,'明末','正文',1,'t')"
    )
    conn.execute(
        "INSERT INTO chunks VALUES ('w1#0','w1','c1',0,'正文','[0.1]','t')"
    )
    conn.execute(
        "INSERT INTO facts VALUES ('f1','c1','w1','trait','沉默寡言','','[]','t')"
    )
    conn.commit()
    conn.close()

    database = Database(str(db))
    database.register_models(MATERIAL_TABLES)
    database.register_repo("material", lambda: MaterialRepo(database.connection))
    from digital_person.core.fs.material_store import material_migrations

    for migration in material_migrations():
        database.register_migration(migration)
    database.initialize()
    store = MaterialStore(database.repo("material"))
    assert [m.title for m in store.list_materials()] == ["倚天屠龙记"]
    assert store.list_materials()[0].character_ids == ["c1"]
    assert len(store.list_chunks("w1")) == 1
    assert store.list_facts(character_id="c1")[0].title == "沉默寡言"
    # 旧表被归档，不再参与业务
    tables = {r["name"] for r in store.connection.query_all("SELECT name FROM sqlite_master")}
    assert "_legacy_works" in tables


# ══════════════════════════════════════════════════════
# 二、BU-14：上传书籍
# ══════════════════════════════════════════════════════
def test_upload_text_material():
    """粘贴正文 → 入库 → 自动切块。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    mat = lib.upload(title="雾都疑案", content=BOOK_TEXT, author="某作者")
    assert mat.status == "chunked"
    assert mat.chunk_count >= 1
    assert mat.word_count == len(BOOK_TEXT)
    assert store.chunk_count(mat.material_id) == mat.chunk_count


def test_upload_long_material_splits_into_many_chunks():
    """长文 → 多个检索片段（短段落会被合并到目标长度内）。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    long_text = "\n\n".join(f"第{i}段。" + "内容" * 120 for i in range(12))
    mat = lib.upload(title="长篇", content=long_text)
    assert mat.chunk_count >= 5


def test_upload_txt_file_saves_copy(tmp_path):
    """上传 txt → 解析正文 + 落盘留档。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store, storage_dir=str(tmp_path / "files"))
    payload = BOOK_TEXT.encode("utf-8")
    mat = lib.upload(title="雾都疑案", file_name="book.txt", file_bytes=payload)
    assert "雪夜列车" in mat.content
    assert mat.file_name == "book.txt"
    assert mat.file_path and mat.file_path.endswith(".txt")
    assert (tmp_path / "files").exists()

    # 删除资料时落盘副本也要清掉，不能留孤儿文件
    lib.delete_material(mat.material_id)
    assert not (tmp_path / "files").exists() or not list((tmp_path / "files").iterdir())


def test_upload_epub_extracts_spine_text():
    """上传 epub → 按 spine 抽正文。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    epub = make_epub(
        {
            "ch0": "<p>福尔摩斯观察雪地脚印。</p>",
            "ch1": "<p>波罗注意到车厢里的毛发。</p>",
        }
    )
    mat = lib.upload(title="测试电子书", file_name="book.epub", file_bytes=epub)
    assert "福尔摩斯观察雪地脚印" in mat.content
    assert "波罗注意到车厢里的毛发" in mat.content
    assert mat.chunk_count >= 1


def test_upload_rejects_unsupported_format():
    """不支持的格式要给出明确错误，而不是静默失败。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    with pytest.raises(ValueError, match="不支持的文件格式"):
        lib.upload(title="x", file_name="a.pdf", file_bytes=b"%PDF-1.4")


def test_upload_rejects_empty_content():
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    with pytest.raises(ValueError):
        lib.upload(title="空书", content="   ")


def test_upload_deduplicates_same_book():
    """同一本书只有一份副本。"""
    store = make_store()
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(store)
    a = lib.upload(title="东方快车", content="正文一", author="阿加莎")
    b = lib.upload(title="东方快车", content="正文二更长的内容", author="阿加莎")
    assert a.material_id == b.material_id
    assert len(store.list_materials()) == 1
    # 更长的正文会覆盖较短的
    assert store.get_material(a.material_id).content == "正文二更长的内容"


def test_chunk_text_overlaps_adjacent_blocks():
    """相邻分块保留重叠，避免答案正好落在接缝上。"""
    from digital_person.core.bu.material_library import MaterialLibraryService

    lib = MaterialLibraryService(make_store())
    chunks = lib.chunk_text("A" * 300 + "\n\n" + "B" * 300, size=200, overlap=40)
    assert len(chunks) >= 2
    assert chunks[0][-40:] == chunks[1][:40]


# ══════════════════════════════════════════════════════
# 三、IS-11 + 与人物库打通
# ══════════════════════════════════════════════════════
def test_material_service_upload_and_list():
    """IS-11 编排：上传 → 列表 → 详情。"""
    app = build_application()
    row = app.material_service.upload(title="雾都疑案", content=BOOK_TEXT)
    assert row["title"] == "雾都疑案"
    assert row["category_label"] == "书籍"
    assert row["chunk_count"] >= 1

    rows = app.material_service.list_materials()
    assert [r["material_id"] for r in rows] == [row["material_id"]]

    detail = app.material_service.detail(row["material_id"])
    assert detail["preview"]
    assert len(detail["chunks"]) == row["chunk_count"]


def test_uploaded_material_feeds_character_library_works():
    """资料库里关联过的书，出现在人物库的「作品」里。"""
    app = build_application()
    entry = app.library.create_character(name="测试侦探", role="侦探")
    app.material_service.upload(
        title="雾都疑案",
        content=BOOK_TEXT,
        character_ids=[entry.character_id],
    )
    works = app.library.list_works(entry.character_id)
    assert [w.title for w in works] == ["雾都疑案"]


def test_material_upload_and_character_work_share_one_copy():
    """两个入口落到**同一份**资料，不产生副本。"""
    app = build_application()
    entry = app.library.create_character(name="测试侦探", role="侦探")
    app.library.add_work(
        character_id=entry.character_id, title="雾都疑案", content=BOOK_TEXT
    )
    app.material_service.upload(title="雾都疑案", content=BOOK_TEXT)
    assert len(app.material_service.list_materials()) == 1
    assert len(app.library.list_works(entry.character_id)) == 1


def test_material_link_and_unlink_character():
    app = build_application()
    row = app.material_service.upload(title="雾都疑案", content=BOOK_TEXT)
    app.material_service.link_character(row["material_id"], "holmes_canon_v1")
    assert app.material_service.list_materials(character_id="holmes_canon_v1")
    app.material_service.unlink_character(row["material_id"], "holmes_canon_v1")
    assert app.material_service.list_materials(character_id="holmes_canon_v1") == []


def test_material_delete_cleans_everything():
    """删资料 → 分块 / 关联 / 事实全清。"""
    app = build_application()
    entry = app.library.create_character(name="测试侦探", role="侦探")
    row = app.material_service.upload(
        title="雾都疑案", content=BOOK_TEXT, character_ids=[entry.character_id]
    )
    assert app.material_service.delete_material(row["material_id"]) is True
    assert app.material_service.list_materials() == []
    assert app.library.list_works(entry.character_id) == []


def test_store_migrates_facts_source_kind_column(tmp_path):
    """旧库的 material_facts 没有 source_kind 列 → 迁移补上。

    旧库里的事实全部来自「从作品抽取」，所以默认填 'work'。
    """
    import sqlite3

    db = tmp_path / "old_facts.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE characters (character_id TEXT PRIMARY KEY, name TEXT NOT NULL,
          role TEXT, nation TEXT, aliases TEXT NOT NULL DEFAULT '[]',
          source_works TEXT NOT NULL DEFAULT '[]', author TEXT, notes TEXT,
          status TEXT NOT NULL DEFAULT 'draft', card_id TEXT,
          created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
        CREATE TABLE materials (material_id TEXT PRIMARY KEY, title TEXT NOT NULL,
          author TEXT, category TEXT NOT NULL DEFAULT 'book', nation TEXT, year TEXT,
          language TEXT, word_count INTEGER NOT NULL DEFAULT 0, file_name TEXT,
          file_path TEXT, content TEXT NOT NULL DEFAULT '', summary TEXT,
          status TEXT NOT NULL DEFAULT 'uploaded', chunk_count INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
        CREATE TABLE material_facts (fact_id TEXT PRIMARY KEY, material_id TEXT,
          character_id TEXT NOT NULL, category TEXT NOT NULL, title TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL DEFAULT '');
        """
    )
    conn.execute(
        "INSERT INTO material_facts VALUES ('f1','m1','c1','trait','沉默寡言','','[]','t')"
    )
    conn.commit()
    conn.close()

    database = Database(str(db))
    database.register_models(MATERIAL_TABLES)
    database.register_repo("material", lambda: MaterialRepo(database.connection))
    from digital_person.core.fs.material_store import material_migrations

    for migration in material_migrations():
        database.register_migration(migration)
    database.initialize()

    assert "source_kind" in database.connection.table_columns("material_facts")
    store = MaterialStore(database.repo("material"))
    facts = store.list_facts(character_id="c1")
    assert len(facts) == 1
    assert facts[0].source_kind == "work", "旧事实应迁移为「从作品抽取」"
    # 可以按来源通道筛选
    assert store.list_facts(character_id="c1", source_kind="library") == []


def test_reupload_does_not_leave_orphan_file_copies(tmp_path):
    """同一本书重传一次，磁盘上只能有一份副本。

    之前每次上传都写一个新文件（文件名带随机后缀），
    去重命中时那份文件就成了孤儿——
    磁盘上堆着一堆没人认领的副本。
    """
    from digital_person.core.bu.material_library.material_library import (
        MaterialLibraryService,
    )

    storage = tmp_path / "materials"
    service = MaterialLibraryService(store=make_store(), storage_dir=str(storage))
    data = "第一章　起\n\n波洛走进车厢。\n".encode("utf-8")

    first = service.upload(title="测试书", file_name="a.txt", file_bytes=data)
    assert first.file_path and os.path.exists(first.file_path)
    assert len(os.listdir(storage)) == 1

    # 重传同样的内容 → 复用同一份资料，磁盘上仍然只有一份
    second = service.upload(title="测试书", file_name="a.txt", file_bytes=data)
    assert second.material_id == first.material_id
    assert len(os.listdir(storage)) == 1

    # 重传更长的正文 → 换新的副本，并清掉旧的那份
    longer = "第一章　起\n\n波洛走进车厢，看了看窗外的雪。\n".encode("utf-8")
    third = service.upload(title="测试书", file_name="a.txt", file_bytes=longer)
    assert third.material_id == first.material_id
    assert len(os.listdir(storage)) == 1
    assert third.file_path != first.file_path
