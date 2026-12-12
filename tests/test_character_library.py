"""人物库（BU-13 / FS-13 / IS-10）测试。

覆盖三条主线：
1. **列表只显示精简字段**（名称 / 角色 / 国家 / 来自作品）。
2. **添加 / 删除**在另外的页面完成，且删除是级联的。
3. **RAG 抽取**：作品切块入库 → 检索召回 → 模型抽取 → 证据校验 → 编译成人设卡。
"""

from __future__ import annotations

import asyncio

import pytest

from digital_person.app.container import build_application
from digital_person.app.fixtures import ALL_CARDS
from digital_person.contracts.library import ExtractedFact
from digital_person.core.fs.rag_store import SqliteRagStore

SAMPLE_WORK = """张三丰是武当派的开山祖师，少时在少林寺出家，法名觉行。
他性格沉默寡言，常年隐居终南，不喜与人交往。
某年山下瘟疫流行，张三丰下山施药，救活百姓三百余口，此事被记入《武林志》。
他精通太极拳与内功吐纳，于武当山写下《太极拳论》一部。
晚年在雪中羽化，留下一柄真武剑于三清殿。
"""


@pytest.fixture()
def app():
    """内存库的应用实例（每个测试独立）。"""
    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
    return application


# ── FS-13 SQLite 存储 ────────────────────────────────
def test_sqlite_store_persists_to_disk(tmp_path):
    """同一个文件两次打开，数据还在。"""
    db = tmp_path / "library.db"
    store = SqliteRagStore(str(db))
    from digital_person.contracts.library import CharacterEntry

    store.upsert_character(
        CharacterEntry(character_id="c1", name="张三丰", role="道士", nation="中国")
    )
    store.close()

    again = SqliteRagStore(str(db))
    got = again.get_character("c1")
    again.close()
    assert got is not None
    assert got.name == "张三丰"
    assert got.role == "道士"
    assert got.nation == "中国"


def test_sqlite_store_cascades_delete():
    """删人物 → 作品 / 分块 / 事实一并消失。"""
    store = SqliteRagStore(":memory:")
    from digital_person.contracts.library import CharacterEntry, ExtractedFact, Work

    store.upsert_character(CharacterEntry(character_id="c1", name="张三丰"))
    store.add_work(Work(work_id="w1", character_id="c1", title="倚天屠龙记", content="正文"))
    store.replace_chunks("w1", "c1", ["片段一", "片段二"])
    store.add_facts(
        [ExtractedFact(fact_id="f1", character_id="c1", category="trait", title="沉默寡言")]
    )

    assert store.delete_character("c1") is True
    assert store.get_character("c1") is None
    assert store.list_works("c1") == []
    assert store.list_facts("c1") == []
    assert store.chunk_count("w1") == 0


def test_sqlite_store_search_chunks_ranks_relevant_first():
    """检索：命中相关分块，不相关的排后面。"""
    store = SqliteRagStore(":memory:")
    from digital_person.contracts.library import CharacterEntry, Work

    store.upsert_character(CharacterEntry(character_id="c1", name="张三丰"))
    store.add_work(Work(work_id="w1", character_id="c1", title="武林志", content="正文"))
    store.replace_chunks(
        "w1",
        "c1",
        [
            "张三丰性格沉默寡言，常年隐居终南山。",
            "张三丰精通太极拳与内功吐纳。",
            "张三丰曾言：剑走偏锋，胜在奇。",
        ],
    )
    hits = store.search_chunks("c1", "张三丰 性格 沉默 隐居", top_k=2)
    assert hits
    assert "沉默寡言" in hits[0].text
    assert hits[0].score > 0


# ── BU-13 分块与 RAG 抽取 ────────────────────────────
def test_chunk_text_splits_and_keeps_content(app):
    """切块后所有内容都还在（不丢字）。"""
    long_text = "\n\n".join(f"第{i}段。" + "内容" * 100 for i in range(6))
    chunks = app.library.chunk_text(long_text, size=200, overlap=20)
    assert len(chunks) > 1
    for ch in chunks:
        assert ch.strip()


def test_add_work_chunks_and_indexes(app):
    """添加作品 → 自动切块入库。"""
    entry = app.library.create_character(name="张三丰", role="道士", nation="中国")
    work = app.library.add_work(entry.character_id, "倚天屠龙记", SAMPLE_WORK)
    assert work.chunk_count >= 1
    assert app.library.list_works(entry.character_id)[0].title == "倚天屠龙记"
    # 作品标题并入人物的「来自作品」
    assert "倚天屠龙记" in app.library.get_character(entry.character_id).source_works


def test_retrieve_finds_character_related_chunks(app):
    """RAG 召回：能按类别检索到相关片段。"""
    entry = app.library.create_character(name="张三丰")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)
    hits = app.library.retrieve(entry.character_id, "张三丰 性格 沉默", top_k=3)
    assert hits
    assert "张三丰" in hits[0].text


def test_extract_produces_four_categories_with_evidence(app):
    """抽取：性格 / 案例 / 知识 / 经验 四类，且每条都带原文依据。"""
    entry = app.library.create_character(name="张三丰")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)

    facts = asyncio.run(app.library.extract(entry.character_id))
    assert facts
    cats = {f.category for f in facts}
    assert cats <= {"trait", "case", "knowledge", "experience"}
    for f in facts:
        assert f.title
        assert f.evidence, f"事实「{f.title}」没有证据"
        for ev in f.evidence:
            assert ev["quote"]


def test_extract_rejects_facts_without_verbatim_evidence(app, monkeypatch):
    """证据校验：引用不在原文里的，直接丢弃。"""
    entry = app.library.create_character(name="张三丰")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)

    async def fake_generate(model_cls, prompt, **kwargs):
        from digital_person.core.bu.character_library.character_library import (
            _ExtractedItem,
            _ExtractionResult,
        )

        from digital_person.contracts.character import Evidence

        return _ExtractionResult(
            items=[
                _ExtractedItem(
                    category="trait",
                    title="凭空捏造的特质",
                    detail="没有依据",
                    evidence=[Evidence(quote="这句话根本不在原文里", source="假的")],
                )
            ]
        )

    monkeypatch.setattr(app.structured, "generate", fake_generate)
    facts = asyncio.run(app.library.extract(entry.character_id))
    assert facts == [], "没有逐字原文依据的事实不应被采纳"


def test_build_card_compiles_facts_into_character_card(app):
    """抽取结果编译成人设卡：四类各就各位。"""
    entry = app.library.create_character(name="张三丰", role="道士", nation="中国")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)
    asyncio.run(app.library.extract(entry.character_id))

    card = app.library.build_card(entry.character_id)
    assert card is not None
    assert card.meta.name == "张三丰"
    assert card.meta.role == "道士"
    assert card.meta.nation == "中国"
    assert card.meta.source_works == ["武林志"]
    assert card.core_traits.traits
    assert card.knowledge.domains
    # 证据覆盖率应为 100%（每条都带证据）
    assert card.evidence_coverage() == 1.0


def test_extract_without_works_raises(app):
    """没有作品时不能抽取。"""
    entry = app.library.create_character(name="张三丰")
    with pytest.raises(ValueError):
        asyncio.run(app.library.extract(entry.character_id))


# ── IS-10 编排 ───────────────────────────────────────
def test_library_list_is_compact(app):
    """列表只给精简字段：名称 / 角色 / 国家 / 来自作品 / 状态。"""
    rows = app.ingestion.list_characters()
    assert rows
    row = next(r for r in rows if r["character_id"] == "holmes_canon_v1")
    assert row["name"] == "夏洛克·福尔摩斯"
    assert row["role"] == "私家侦探"
    assert row["nation"] == "英国"
    assert "血字的研究" in row["source_works"]
    assert row["status"] == "published"
    # 精简列表不该把整张人物卡的细节倒出来
    assert "core_traits" not in row


def test_ingest_publish_then_delete_roundtrip(app):
    """添加 → 作品 → 抽取 → 发布 → 删除，全链路。"""
    detail = app.ingestion.create_character(
        name="张三丰", role="道士", nation="中国", author="金庸"
    )
    cid = detail["entry"]["character_id"]
    assert detail["entry"]["status"] == "draft"

    app.ingestion.add_work(cid, "倚天屠龙记", SAMPLE_WORK)
    detail = app.ingestion.detail(cid)
    assert len(detail["works"]) == 1
    assert detail["works"][0]["chunk_count"] >= 1

    res = asyncio.run(app.ingestion.extract(cid))
    assert res["extracted"] > 0

    card = app.ingestion.publish(cid)
    assert card["meta"]["name"] == "张三丰"
    # 发布后卡片进入卡库，可以被对话/故事使用
    assert app.cards.get(cid) is not None
    assert app.ingestion.detail(cid)["entry"]["status"] == "published"

    # 删除：条目 + 作品 + 事实 + 人物卡 全部消失
    assert app.ingestion.delete_character(cid) is True
    assert app.cards.get(cid) is None
    assert app.library.list_works(cid) == []
    assert app.library.list_facts(cid) == []
    with pytest.raises(KeyError):
        app.ingestion.detail(cid)


def test_ingest_delete_work_also_unlinks_from_source_works(app):
    """删作品 → 人物的「来自作品」里也要去掉。"""
    detail = app.ingestion.create_character(name="张三丰")
    cid = detail["entry"]["character_id"]
    work = app.ingestion.add_work(cid, "武林志", SAMPLE_WORK)
    assert "武林志" in app.ingestion.detail(cid)["entry"]["source_works"]

    assert app.ingestion.delete_work(work["work_id"]) is True
    assert "武林志" not in app.ingestion.detail(cid)["entry"]["source_works"]


def test_ingest_detail_of_unknown_character_raises(app):
    with pytest.raises(KeyError):
        app.ingestion.detail("nope")


def test_ingest_add_work_to_card_only_character_creates_entry(app):
    """给「只有人物卡」的角色加作品时，自动补一条库条目。"""
    app.ingestion.add_work("holmes_canon_v1", "福尔摩斯探案集", "正文内容……")
    detail = app.ingestion.detail("holmes_canon_v1")
    assert len(detail["works"]) == 1
    assert detail["entry"]["name"] == "夏洛克·福尔摩斯"
    # 列表里这条也变成「在库中」
    row = next(r for r in app.ingestion.list_characters() if r["character_id"] == "holmes_canon_v1")
    assert row["in_library"] is True


# ══════════════════════════════════════════════════════
# 「从资料库提取」通道
#
# 与「从作品抽取」的区别：检索范围是**整个资料库**，
# 而不是该人物已关联的资料——书里讲的人可能还没被关联上。
# ══════════════════════════════════════════════════════

# 一本多人共用的书：张三丰只是其中一个角色
SHARED_BOOK = """第一章 终南论道

张三丰在终南山讲道，弟子问及生死，他答：「生时不必Oy七日，死后不必做周年。」语极简淡，众皆默然。
他平生不喜人直呼其名，弟子只称「真人」。有人以俗语相试，他只是微笑，并不反驳。

第二章 瘟疫施药

山下瘟疫流行，张三丰下山施药，救活百姓三百余口。医者问他为何出手，他答：「医者父母心。」
凡求医问药者，他必先问病情，后问家世，最后才问药钱。

第三章 太极之论

张三丰著《太极拳论》一部，其中云：「以静制动，以柔克刚。」后人反复推演，视为武学圭臬。
有人问他如何参悟，他说：「先观其行，再断其意，不可从其言。」

第四章 雪中羽化

张三丰晚年在雪中羽化，留一柄真武剑于三清殿，剑身铭文曰：「大道无为。」
"""


#: 一份**真正写到福尔摩斯本人**的短资料。
#:
#: 合并类测试原来拿《武林群侠录》去抽福尔摩斯——
#: 那本书里根本没有福尔摩斯，旧实现照样抽出「福尔摩斯的性格」。
#: 现在归属校验会全部拦下，所以测试得用一本对得上人的书。
HOLMES_BOOK = """第一章 贝克街的清晨

福尔摩斯坐在壁炉前，把烟斗搁在膝上，说：“数据还不够，华生，不要急着下判断。”
他从不凭猜测结案，凡有疑点，总要亲自走一趟，看过才算数。

第二章 血字的研究

案发现场血迹斑斑。福尔摩斯俯身细看地毯，说：“细节不会说谎，说谎的是人。”
他办案时话很少，只在关键处问一句，问完便不再开口。

第三章 四签名

有人带着一串珍珠上门。福尔摩斯听完，把珍珠推回去，说：“先讲清楚这颗珠子怎么来的。”
他向来如此：宁可先得罪人，也不肯在事实不清楚的时候答应任何事。

第四章 最后一案

福尔摩斯晚年退居乡间养蜂，对人说：“我这辈子只信两样东西——观察和推理。”
"""


def _upload_holmes_book(app):
    """把一份**对得上福尔摩斯**的资料放进资料库。"""
    return app.material_service.upload(
        title="福尔摩斯探案集",
        content=HOLMES_BOOK,
        author="柯南·道尔",
        category="book",
    )


def _upload_shared_book(app):
    """把一本多人共用的书放进资料库（**不**关联到任何人物）。"""
    return app.material_service.upload(
        title="武林群侠录",
        content=SHARED_BOOK,
        author="无名氏",
        category="book",
    )


def test_extract_from_library_searches_whole_library(app):
    """资料库里的书没关联到这个人物，也能从中抽取。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    facts = asyncio.run(app.library.extract_from_library(entry.character_id))
    assert facts, "应该能从资料库里抽到关于张三丰的事实"
    for f in facts:
        assert f.source_kind == "library"
        assert f.evidence, f"事实「{f.title}」没有证据"
        # 证据必须逐字来自那本书
        corpus = SHARED_BOOK.replace("\n", "").replace(" ", "")
        for ev in f.evidence:
            assert ev["quote"].replace("\n", "").replace(" ", "") in corpus


def test_extract_from_library_covers_the_eight_dimensions(app):
    """性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历 都能抽。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    facts = asyncio.run(app.library.extract_from_library(entry.character_id))
    cats = {f.category for f in facts}
    assert cats <= {
        "trait",
        "values",
        "worldview",
        "life_philosophy",
        "thinking_habit",
        "speech_habit",
        "case",
        "experience",
    }
    assert cats, "至少要抽到一类"
    # 本次新增的三类观念维度必须抽得到
    assert cats & {"values", "worldview", "life_philosophy"}


def test_library_channel_labels_differ_from_work_channel(app):
    """同一个类别，两条通道的叫法不同（「案例」vs「经验」）。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    res = asyncio.run(app.ingestion.extract_from_library(entry.character_id))
    for f in res["facts"]:
        assert f["source_kind"] == "library"
        assert f["category_label"] != ""

    detail = app.ingestion.detail(entry.character_id)
    # 库通道的结果单独分组，不会跟作品通道的混在一起
    lib_groups = detail["facts_by_library_category"]
    assert lib_groups, "应该有按库通道分组的抽取结果"
    lib_total = sum(len(v) for v in lib_groups.values())
    assert lib_total == detail["facts_by_source"].get("library", 0)
    # 库通道的标签用的是自己的叫法
    for cat, items in lib_groups.items():
        for f in items:
            assert f["category_label"] == detail["library_category_labels"][cat]


def test_build_card_maps_worldview_values_life_philosophy(app):
    """价值观 / 世界观 / 人生观 → worldview 区块。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    asyncio.run(
        app.library.extract_from_library(
            entry.character_id,
            categories=["values", "worldview", "life_philosophy"],
        )
    )
    card = app.library.build_card(entry.character_id)
    assert card is not None
    worldview = card.worldview
    # 三个字段要么有内容、要么全空——不能只填一半
    filled = [
        bool(worldview.values),
        bool(worldview.worldview),
        bool(worldview.life_philosophy),
    ]
    assert all(filled) or not any(filled), (
        f"世界观三件套应同时有无：{worldview.values!r} / "
        f"{worldview.worldview!r} / {worldview.life_philosophy!r}"
    )


def test_library_facts_are_kept_separate_from_work_facts(app):
    """两条通道的事实分开存放；「从作品抽取」不会抹掉资料库的结果。"""
    entry = app.library.create_character(name="张三丰")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)
    _upload_shared_book(app)

    asyncio.run(app.library.extract(entry.character_id))
    asyncio.run(app.library.extract_from_library(entry.character_id))

    all_facts = app.library.list_facts(entry.character_id)
    kinds = {f.source_kind for f in all_facts}
    assert kinds == {"work", "library"}

    # 再跑一次作品抽取（replace=True），资料库的事实必须还在
    asyncio.run(app.library.extract(entry.character_id))
    after = app.library.list_facts(entry.character_id)
    assert {f.source_kind for f in after} == {"work", "library"}


def test_extract_from_library_rejects_empty_library(app):
    """资料库为空 → 明确报错，而不是静默返回空。"""
    entry = app.library.create_character(name="张三丰")
    with pytest.raises(ValueError, match="资料库为空"):
        asyncio.run(app.library.extract_from_library(entry.character_id))


def test_build_card_maps_speech_and_thinking_habits(app):
    """语言习惯 → expression_style；思维习惯 → intellect。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    asyncio.run(
        app.library.extract_from_library(
            entry.character_id, categories=["speech_habit", "thinking_habit"]
        )
    )
    card = app.library.build_card(entry.character_id)
    assert card is not None
    # Mock Provider 也能产出这两类，所以至少要落到正确的字段上
    assert isinstance(card.expression_style.habits, list)
    assert isinstance(card.intellect.thinking_habits, list)
    for habit in card.expression_style.habits:
        assert habit.strip()


def test_build_card_merges_both_channels(app):
    """两条通道的事实合并编译进同一张卡。"""
    entry = app.library.create_character(name="张三丰")
    app.library.add_work(entry.character_id, "武林志", SAMPLE_WORK)
    _upload_shared_book(app)

    asyncio.run(app.library.extract(entry.character_id))
    asyncio.run(app.library.extract_from_library(entry.character_id))

    card = app.library.build_card(entry.character_id)
    assert card is not None
    assert card.core_traits.traits or card.expression_style.habits


def test_ingestion_exposes_library_extract(app):
    """IS-10 层编排：详情里能看出各通道的事实条数。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)

    res = asyncio.run(app.ingestion.extract_from_library(entry.character_id))
    assert res["source_kind"] == "library"
    assert res["extracted"] == len(res["facts"])

    detail = app.ingestion.detail(entry.character_id)
    assert detail["facts_by_source"].get("library", 0) == res["extracted"]
    assert "speech_habit" in detail["category_labels"]
    assert set(detail["library_categories"]) == {
        "trait",
        "values",
        "worldview",
        "life_philosophy",
        "thinking_habit",
        "speech_habit",
        "case",
        "experience",
    }
    # 资料库通道用自己的一套叫法——「案例」在这里叫「经验」
    assert detail["library_category_labels"]["case"] == "经验"
    assert detail["library_category_labels"]["values"] == "价值观"
    assert detail["category_labels"]["case"] == "案例"


# ── 故事梗概 ────────────────────────────────────────
def test_extract_story_synopsis_is_per_material(app):
    """梗概是**关于作品**的：一份资料一条，不是每人一条。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)
    material_id = app.material_service.list_materials()[0]["material_id"]

    facts = asyncio.run(
        app.library.extract_from_library(
            entry.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    synopses = [f for f in facts if f.category == "story_synopsis"]
    assert len(synopses) == 1, "一份资料应该只出一条梗概"
    syn = synopses[0]
    assert syn.material_id == material_id
    assert syn.detail, "梗概正文不能为空"
    # 梗概也必须带原文依据
    assert syn.evidence
    corpus = SHARED_BOOK.replace("\n", "").replace(" ", "")
    for ev in syn.evidence:
        assert ev["quote"].replace("\n", "").replace(" ", "") in corpus


def test_story_synopsis_is_written_back_to_material(app):
    """梗概回写到资料本身——换个人物再选同一本书就不用重抽。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)
    material_id = app.material_service.list_materials()[0]["material_id"]

    asyncio.run(
        app.library.extract_from_library(
            entry.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    material = app.rag_store.get_material(material_id)
    assert material.summary, "梗概应该回写到资料"
    assert material.summary_evidence, "梗概必须带原文依据"


def test_story_synopsis_is_reused_across_characters(app):
    """同一本书只抽一次：第二个人物直接复用缓存。"""
    first = app.library.create_character(name="张三丰")
    second = app.library.create_character(name="王重阳")
    _upload_shared_book(app)
    material_id = app.material_service.list_materials()[0]["material_id"]

    asyncio.run(
        app.library.extract_from_library(
            first.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    cached = app.rag_store.get_material(material_id).summary

    facts = asyncio.run(
        app.library.extract_from_library(
            second.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    synopses = [f for f in facts if f.category == "story_synopsis"]
    assert len(synopses) == 1
    assert synopses[0].detail == cached, "应该复用同一份梗概"


def test_replacing_material_content_invalidates_synopsis(app):
    """正文换了，之前抽的梗概必须作废——否则拿旧梗概答新内容。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)
    material_id = app.material_service.list_materials()[0]["material_id"]
    asyncio.run(
        app.library.extract_from_library(
            entry.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    assert app.rag_store.get_material(material_id).summary

    # 上传更长 / 不同的正文
    app.material_service.upload(
        title="武林群侠录",
        content=SHARED_BOOK + "\n\n番外：后日谈\n\n张三丰于此不复出。\n",
        author="无名氏",
        category="book",
    )
    material = app.rag_store.get_material(material_id)
    assert not material.summary, "正文变了，缓存的梗概应该被清掉"
    assert not material.summary_evidence


def test_card_compiles_story_synopses(app):
    """梗概编译进人物卡的 story_synopses。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)
    material_id = app.material_service.list_materials()[0]["material_id"]
    asyncio.run(
        app.library.extract_from_library(
            entry.character_id,
            categories=["story_synopsis"],
            material_ids=[material_id],
        )
    )
    card = app.library.build_card(entry.character_id)
    assert card is not None
    assert card.story_synopses
    syn = card.story_synopses[0]
    assert syn.title == "武林群侠录"
    assert syn.synopsis
    assert syn.evidence


# ── 合并进已发布的人物卡 ────────────────────────────
def _seed_holmes(app):
    """把示例人物卡装进卡库（福尔摩斯只有卡，没有库内条目）。"""
    from digital_person.app.fixtures import ALL_CARDS

    for card in ALL_CARDS:
        if app.cards.get(card.meta.character_id) is None:
            app.cards.save(card)
    return "holmes_canon_v1"


def test_merge_preview_shows_full_existing_content(app):
    """「修改前」要列全人物卡现有的内容，不能只显示被改动的那几条。

    用户要在 detail 页上看到「这个人原本是什么样」——
    只列改动项就等于没列。
    """
    cid = _seed_holmes(app)
    card = app.cards.get(cid)

    app.library.create_character(name=card.meta.name, character_id=cid)
    _upload_holmes_book(app)
    asyncio.run(app.library.extract_from_library(cid, categories=["trait"]))

    preview = asyncio.run(app.ingestion.merge_preview(cid))
    dims = {d["dimension"]: d for d in preview["dimensions"]}
    assert "性格" in dims
    before = " ".join(dims["性格"]["before"])
    # 原有性格条目 + 性格摘要都要在「修改前」里
    for t in card.core_traits.traits:
        assert t.name in before
    assert card.core_traits.summary in before


def test_merge_preview_covers_six_user_facing_groups(app):
    """合并对比按用户看得懂的六栏组织：性格 / 思考习惯 / 表达习惯 / 经历 / 经验 / 三观。"""
    cid = _seed_holmes(app)
    card = app.cards.get(cid)

    app.library.create_character(name=card.meta.name, character_id=cid)
    _upload_holmes_book(app)
    asyncio.run(
        app.library.extract_from_library(
            cid,
            categories=[
                "trait",
                "thinking_habit",
                "speech_habit",
                "experience",
                "case",
                "values",
            ],
        )
    )

    preview = asyncio.run(app.ingestion.merge_preview(cid))
    groups = {d["group"] for d in preview["dimensions"]}
    assert groups, "应该有分组"
    assert groups <= {
        "性格",
        "思考习惯",
        "表达习惯",
        "经历",
        "经验",
        "三观",
    }, f"出现了预期外的大类: {groups}"
    # 每一栏的「修改前」都要有内容（不是空）
    for d in preview["dimensions"]:
        assert d["before"], f"{d['dimension']} 的修改前是空的"
        assert d["after"], f"{d['dimension']} 的修改后是空的"


def test_merge_preview_reports_shortened_entry_as_rewrite(app):
    """模型把已有条目改短了——那是「改写」，不是「删一条 + 加一条」。"""
    from digital_person.core.bu.character_library.character_library import (
        _diff_by_dimension,
    )

    before = _seed_holmes_card(app)
    after = before.model_copy(deep=True)
    after.experience = after.experience.model_copy(
        update={
            "timeline": [
                e.model_copy(update={"event": "在 laboratory 中苦修化学"})
                if "laboratory" in e.event
                else e
                for e in before.experience.timeline
            ]
        }
    )
    diffs = _diff_by_dimension(before, after)
    exp = next(d for d in diffs if d.group == "经历")
    assert exp.added == [], "不该算成新增"
    assert exp.removed == [], "不该算成去掉"
    assert exp.modified, "应该算成改写"


def _seed_holmes_card(app):
    """把示例人物卡装进卡库并返回福尔摩斯那张。"""
    _seed_holmes(app)
    return app.cards.get("holmes_canon_v1")


def test_merge_apply_reuses_preview_without_second_model_call(app):
    """确认写入时直接用预览结果——不用再调一次大模型。

    预览本身是两步（合并 + 归纳），所以会有两次调用；
    重点是「确认写入」不再增加调用。
    """
    cid = _seed_holmes(app)
    app.library.create_character(name="夏洛克·福尔摩斯", character_id=cid)
    _upload_holmes_book(app)
    asyncio.run(app.library.extract_from_library(cid, categories=["trait"]))

    calls = {"n": 0}
    original = app.library.structured.generate

    async def counting(*args, **kwargs):
        calls["n"] += 1
        return await original(*args, **kwargs)

    app.library.structured.generate = counting  # type: ignore[method-assign]
    try:
        asyncio.run(app.ingestion.merge_preview(cid))
        assert calls["n"] == 2, "预览 = 合并 + 归纳，两次模型调用"
        asyncio.run(app.ingestion.merge_apply(cid))
        assert calls["n"] == 2, "确认写入不该再调一次模型"
    finally:
        app.library.structured.generate = original  # type: ignore[method-assign]


def test_merge_preview_shows_before_and_after(app):
    cid = _seed_holmes(app)
    card = app.cards.get(cid)
    before_traits = [t.name for t in card.core_traits.traits]

    app.library.create_character(name=card.meta.name, character_id=cid)
    _upload_holmes_book(app)
    asyncio.run(app.library.extract_from_library(cid, categories=["trait"]))

    preview = asyncio.run(app.ingestion.merge_preview(cid))
    assert preview["character_id"] == cid
    assert preview["pending_facts"] > 0
    assert preview["dimensions"], "应该有维度发生变化"

    trait_dim = next(
        d for d in preview["dimensions"] if d["dimension"] == "性格"
    )
    # 原有条目必须还在（合并，不是覆盖）
    for name in before_traits:
        assert name in [t.split("：", 1)[0] for t in trait_dim["before"]]
        assert name in [t.split("：", 1)[0] for t in trait_dim["after"]]
    # 新抽到的应该被加进去
    assert trait_dim["added"], "应该有新增的条目"
    # 预览**不落库**
    assert app.cards.get(cid).meta.version == card.meta.version


def test_merge_apply_keeps_existing_and_adds_new(app):
    """确认合并后写入人物卡：原有内容保留 + 新内容并入。"""
    cid = _seed_holmes(app)
    card = app.cards.get(cid)
    before_cases = list(card.experience.known_cases)
    before_version = card.meta.version

    app.library.create_character(name=card.meta.name, character_id=cid)
    _upload_holmes_book(app)
    asyncio.run(app.library.extract_from_library(cid, categories=["trait", "case"]))

    res = asyncio.run(app.ingestion.merge_apply(cid))
    assert res["applied"] is True

    merged = app.cards.get(cid)
    assert merged.meta.version != before_version, "版本号应该递增"
    # 「《X》是他亲手办下的案子」这种套模板条目归并成一条，
    # 书名收进 detail——不是把 5 行同款文案原样并进人物卡。
    cases = merged.experience.known_cases
    collapsed = [c for c in cases if "案子" in c.title]
    assert len(collapsed) == 1, [c.title for c in cases]
    for c in before_cases:
        assert c.title in collapsed[0].detail, f"原案例 {c.title} 丢了"
    # 新抽到的案例仍要进来
    assert any("典型案例" in c.title for c in cases)
    # 证据还得在
    assert merged.evidence_coverage() > 0


def test_merge_reports_added_removed_modified(app):
    """增删改要分开报——「被扩写」不等于「新增一条」。"""
    cid = _seed_holmes(app)
    card = app.cards.get(cid)
    # 造一个和现有条目同名的条目
    app.library.create_character(name=card.meta.name, character_id=cid)
    app.library.store.add_facts(
        [
            ExtractedFact(
                fact_id="f1",
                character_id=cid,
                category="trait",
                title=card.core_traits.traits[0].name,
                detail="一条补充说明",
                evidence=[{"quote": "原文", "source": "《测试》"}],
                source_kind="library",
            )
        ]
    )
    preview = asyncio.run(app.ingestion.merge_preview(cid))
    trait_dim = next(
        (d for d in preview["dimensions"] if d["dimension"] == "性格"), None
    )
    assert trait_dim is not None
    # 同名条目应该算「改写」而不是「新增 + 去掉」
    key = card.core_traits.traits[0].name
    assert key not in trait_dim["added"]
    assert key not in trait_dim["removed"]


def test_merge_requires_published_card(app):
    """没发布过人物卡的人物不能合并。"""
    entry = app.library.create_character(name="张三丰")
    _upload_shared_book(app)
    asyncio.run(app.library.extract_from_library(entry.character_id))
    with pytest.raises(ValueError):
        asyncio.run(app.ingestion.merge_preview(entry.character_id))


def test_merge_requires_facts(app):
    """一条抽取结果都没有时，合并要明确报错而不是静默成功。"""
    cid = _seed_holmes(app)
    app.library.create_character(name="夏洛克·福尔摩斯", character_id=cid)
    with pytest.raises(ValueError):
        asyncio.run(app.ingestion.merge_preview(cid))


def test_saving_extracted_keeps_the_bridge_summary_not_just_the_title():
    """保存到人物卡时，「经验」必须连**桥段总结**一起存。

    之前只存了标题：用户在页面上看到的明明有完整的桥段总结，
    点「确认保存」之后却只剩一个名字——
    「直接总结整个小说中的各个桥段和经历」这条要求直接落空。
    """
    from digital_person.core.bu.character_library.character_library import (
        CharacterLibraryService,
    )

    svc = CharacterLibraryService.__new__(CharacterLibraryService)
    card = CharacterLibraryService.apply_extracted_to_card(
        svc,
        None,
        [
            {
                "category": "case",
                "title": "被害人包房勘查",
                "detail": "他不急着看尸体，先查窗口再验窗框，然后俯身细看刀伤。",
            }
        ],
        "波洛",
    )
    cases = card.experience.known_cases
    assert len(cases) == 1
    assert cases[0].title == "被害人包房勘查"
    assert "先查窗口再验窗框" in cases[0].detail, "桥段总结丢了"


def test_saving_extracted_writes_profile_overview_and_throughlines():
    """总纲写进人物卡：总纲段落整段替换，主线按名 upsert。"""
    from digital_person.core.bu.character_library.character_library import (
        CharacterLibraryService,
    )

    svc = CharacterLibraryService.__new__(CharacterLibraryService)
    card = CharacterLibraryService.apply_extracted_to_card(
        svc,
        None,
        [
            {
                "category": "profile_overview",
                "title": "人物总纲",
                "detail": "波洛是一个把查清事实看得比讨人喜欢更重的人。",
            },
            {
                "category": "profile_throughline",
                "title": "只认事实，不认印象",
                "detail": (
                    "要求判断落在证据上 → 所以宁可停一步也不肯跳"
                    " → 所以最接近真相（来自 thinking_habit、values）"
                ),
                "evidence": [{"quote": "一次只应该前进一步。", "source": "第1章"}],
            },
        ],
        "波洛",
    )

    assert card.profile.overview == "波洛是一个把查清事实看得比讨人喜欢更重的人。"
    assert len(card.profile.throughlines) == 1
    line = card.profile.throughlines[0]
    assert line.title == "只认事实，不认印象"
    # 「（来自 …）」是写给人看的来源标注：
    # 要**拆出来**存进 dimensions，再从因果链里去掉。
    assert "（来自" not in line.chain
    assert line.chain.endswith("所以最接近真相")
    assert line.dimensions == ["thinking_habit", "values"]
    assert line.evidence[0].quote == "一次只应该前进一步。"


def test_profile_throughline_upsert_by_title():
    """同名主线替换，不同名追加。"""
    from digital_person.core.bu.character_library.character_library import (
        CharacterLibraryService,
    )

    svc = CharacterLibraryService.__new__(CharacterLibraryService)
    card = CharacterLibraryService.apply_extracted_to_card(
        svc,
        None,
        [{"category": "profile_throughline", "title": "只认事实", "detail": "旧内容"}],
        "波洛",
    )
    card = CharacterLibraryService.apply_extracted_to_card(
        svc,
        card,
        [
            {"category": "profile_throughline", "title": "只认事实", "detail": "新内容"},
            {"category": "profile_throughline", "title": "不受人情左右", "detail": "另一条"},
        ],
        "波洛",
    )
    titles = [t.title for t in card.profile.throughlines]
    assert titles == ["只认事实", "不受人情左右"]
    assert card.profile.throughlines[0].chain == "新内容"


async def test_merge_card_resummarizes_overview_with_existing(app):
    """合并进已发布人物卡：总纲是「现有 + 新扫描」再总结一次，不是整段覆盖。"""
    card = app.cards.get("holmes_canon_v1")
    assert card is not None
    card = card.model_copy(deep=True)
    card.profile.overview = "他把自己当成一台推理机器，情绪是干扰项。"

    merged, diffs = await app.library.merge_card(
        card,
        [
            ExtractedFact(
                fact_id="f_overview",
                character_id=card.meta.character_id,
                category="profile_overview",
                title="人物总纲",
                detail="他相信证据，不相信印象。",
                source_kind="scan",
            )
        ],
    )

    assert "他把自己当成一台推理机器" in merged.profile.overview
    assert "他相信证据" in merged.profile.overview
    assert merged.profile.overview != card.profile.overview
    assert "总纲" in {d.group for d in diffs}


async def test_merge_card_keeps_throughline_evidence(app):
    """同名主线沿用旧对象——模型改因果链措辞，依据不该丢。"""
    from digital_person.contracts.character import Evidence, Throughline

    card = app.cards.get("holmes_canon_v1").model_copy(deep=True)
    card.profile.throughlines = [
        Throughline(
            title="只认事实",
            chain="旧链",
            dimensions=["values"],
            evidence=[Evidence(quote="旧引文", source="第1章")],
        )
    ]

    merged, _ = await app.library.merge_card(
        card,
        [
            ExtractedFact(
                fact_id="f_line",
                character_id=card.meta.character_id,
                category="profile_throughline",
                title="只认事实",
                detail="新链",
                source_kind="scan",
            )
        ],
    )

    assert len(merged.profile.throughlines) == 1
    line = merged.profile.throughlines[0]
    assert line.chain == "新链"
    assert line.dimensions == ["values"]
    assert line.evidence[0].quote == "旧引文"


async def test_merge_card_reruns_synthesis_after_merge(app):
    """合并之后还要再总结、再提取一遍——不是把两块内容拼在一起。

    第一步只负责「把新旧内容并成完整条目」；第二步拿合并后的整张卡
    重新归纳，重写摘要 / 三观 / 总纲。少了第二步，摘要会停在旧版本。
    """
    from digital_person.core.bu.character_library.character_library import (
        CharacterLibraryService,
    )

    card = app.cards.get("holmes_canon_v1").model_copy(deep=True)
    card.core_traits.summary = "旧摘要"

    class _ScriptedStructured:
        def __init__(self) -> None:
            self.systems: list[str] = []
            self.prompts: list[str] = []

        async def generate(self, model_cls, prompt, *, system=None, **kwargs):
            self.systems.append(system or "")
            self.prompts.append(prompt)
            if "人物卡合并" in (system or ""):
                return model_cls(
                    traits=[{"name": "谨慎", "detail": "先看证据"}],
                    trait_summary="合并后的摘要",
                )
            # 第二步把逐章观察归并为一条新标题的概括结论
            return model_cls(
                traits=[{
                    "name": "审慎",
                    "detail": "判断先于表态（复现于 2 章）",
                    "sources": ["谨慎"],
                }],
                trait_summary="重新归纳后的摘要",
                overview="重新归纳后的总纲",
            )

    structured = _ScriptedStructured()
    svc = CharacterLibraryService(store=None, structured=structured)
    merged, _ = await svc.merge_card(
        card,
        [
            ExtractedFact(
                fact_id="f1",
                character_id=card.meta.character_id,
                category="trait",
                title="谨慎",
                detail="先看证据（复现于 2 章）",
                evidence=[{"quote": "先看证据", "source": "第3章"}],
                source_kind="scan",
            )
        ],
    )

    assert len(structured.systems) == 2, "合并 + 归纳应各调用一次模型"
    assert "人物卡合并" in structured.systems[0]
    assert "人物卡归纳" in structured.systems[1]
    # 归纳提示必须区分原有条目与本次并入的逐章观察，并要求概括
    assert "[本次并入]" in structured.prompts[1]
    assert "最多新增 3~5 条" in structured.prompts[1]
    assert merged.core_traits.summary == "重新归纳后的摘要"
    assert merged.profile.overview == "重新归纳后的总纲"
    trait = next(t for t in merged.core_traits.traits if t.name == "审慎")
    assert trait.note == "判断先于表态", "复现章数不该进人物卡"
    # 归并改了标题也不丢原文依据——靠 sources 回填
    assert trait.evidence and trait.evidence[0].quote == "先看证据"


async def test_merge_collapses_worldview_meta_and_placeholders(app):
    """三观收敛成一段：去掉「由《X》原文归纳得出」和「X 的说明」占位。"""
    card = app.cards.get("poirot_canon_v1").model_copy(deep=True)
    card.worldview.worldview = (
        "案件是人心的问题；真相存在于每个人的欲望与谎言之中。\n"
        "赫尔克里·波洛 Hercule Poirot的世界观：由《东方快车谋杀案》相关原文片段归纳得出。\n"
        "表象之下必有真相：表象之下必有真相的说明"
    )
    card.worldview.values = (
        "公正但有人情；理解甚至同情真正的罪犯，同时绝不放过他们。\n"
        "赫尔克里·波洛 Hercule Poirot的价值观：由《东方快车谋杀案》相关原文片段归纳得出。\n"
        "证据优先于结论：证据优先于结论的说明"
    )
    card.worldview.life_philosophy = (
        "与秩序井然、把握一切为美；从容不迫地解决难题。\n一步一步来的说明"
    )
    facts = [
        ExtractedFact(
            fact_id="meta_worldview",
            character_id=card.meta.character_id,
            category="worldview",
            title="赫尔克里·波洛的世界观",
            detail="由《东方快车谋杀案》相关原文片段归纳得出。",
            source_kind="library",
        )
    ]

    merged, _ = await app.library.merge_card(card, facts)
    w = merged.worldview
    for text in (w.worldview, w.values, w.life_philosophy):
        assert "\n" not in text
        assert "归纳得出" not in text
        assert "的说明" not in text
    assert "案件是人心的问题" in w.worldview
    assert "表象之下必有真相" in w.worldview
    assert "公正但有人情" in w.values
    assert "证据优先于结论" in w.values
    assert "一步一步来" in w.life_philosophy


async def test_merge_deduplicates_templated_cases(app):
    """经验栏不要把「同模板的案子 + 典型案例元信息」原样铺开。"""
    card = app.cards.get("poirot_canon_v1").model_copy(deep=True)
    facts = [
        ExtractedFact(
            fact_id="meta_case",
            character_id=card.meta.character_id,
            category="case",
            title="赫尔克里·波洛的典型案例",
            detail="由《东方快车谋杀案》相关原文片段归纳得出。",
            source_kind="library",
        )
    ]

    merged, _ = await app.library.merge_card(card, facts)
    cases = merged.experience.known_cases
    collapsed = [c for c in cases if "案子" in c.title]
    assert len(collapsed) == 1, [c.title for c in cases]
    for book in ("东方快车谋杀案", "罗杰疑案", "尼罗河上的惨案", "ABC 谋杀案"):
        assert book in collapsed[0].detail
    # 「典型案例」只是对同书案例的说明，不该再占一行
    assert not any("典型案例" in c.title for c in cases)


def test_profile_is_not_a_saved_dimension_group():
    """总纲**不是第七个维度大类**——它必须和六个维度严格分开。"""
    from digital_person.contracts.library import SAVED_DIMENSION_GROUPS

    keys = {key for key, _ in SAVED_DIMENSION_GROUPS}
    assert "profile_overview" not in keys
    assert "profile_throughline" not in keys


def test_saved_experience_keeps_detail_and_evidence(app):
    """「经验」进人物卡后必须带着**正文和证据**。

    ⚠️ 实测踩到过：扫描抽出的桥段有完整的
    「起因 / 处置 / 结果 / 收获」+ 逐字引文，
    但编译进人物卡时只留了标题——
    于是运行时提示词写着「当时怎么想、怎么做的、结果如何」，
    实际喂给模型的只有几个光秃秃的标题。
    """
    cid = _seed_holmes(app)
    app.library.create_character(name="赫尔克里·波洛", character_id="poirot")
    card = app.library.apply_extracted_to_card(
            None,
            [
                {
                    "category": "case",
                    "title": "接手案件与现场勘查",
                    "detail": (
                        "起因：接下案子。处置：先查窗口再验窗框。"
                        "结果：发现线索过于齐全反而可疑。收获：要分辨哪些是凶手留的。"
                    ),
                    "evidence": [
                        {
                            "quote": "波洛仔细地检查了窗口。",
                            "source": "第5章",
                        }
                    ],
                }
            ],
        character_name="赫尔克里·波洛",
    )
    assert card.experience.known_cases
    case = card.experience.known_cases[0]
    assert case.title == "接手案件与现场勘查"
    assert "先查窗口再验窗框" in case.detail, "桥段正文丢了"
    assert case.evidence, "证据丢了"
    assert case.evidence[0].quote == "波洛仔细地检查了窗口。"
    assert case.evidence[0].source == "第5章"


def test_persona_carries_experience_detail_not_only_title(app):
    """运行时提示词里的「经验」必须带正文。

    提示词承诺的是「当时怎么想、怎么做的、结果如何」——
    只给标题等于什么都没说。
    """
    from digital_person.core.bu.runtime import PersonaRenderer

    cid = _seed_holmes(app)
    app.library.create_character(name="赫尔克里·波洛", character_id="poirot")
    card = app.library.apply_extracted_to_card(
            None,
            [
                {
                    "category": "case",
                    "title": "接手案件与现场勘查",
                    "detail": "他先查窗口再验窗框，然后用烫发钳复原了烧焦纸片。",
                    "evidence": [],
                }
            ],
        character_name="赫尔克里·波洛",
    )
    prompt = PersonaRenderer().render(card)
    assert "接手案件与现场勘查" in prompt
    assert "复原了烧焦纸片" in prompt, "经验正文没进运行时提示词"


def test_old_card_with_string_known_cases_still_loads():
    """历史上按旧契约存的卡（known_cases 是字符串）还能打开。

    ⚠️ 实测踩到过：契约从 ``list[str]`` 变成 ``list[CaseStudy]`` 之后，
    真实数据库里已有的卡直接读不出来——
    打包版启动时 `seed_cards` 直接崩。

    卡是**运行时唯一真相源**，读不了旧卡等于用户数据报废。
    """
    import json

    from digital_person.core.fs.database.card_model import row_to_card

    from digital_person.app.fixtures import HOLMES

    legacy = HOLMES.model_dump(mode="json")
    # 换成旧结构：known_cases 是字符串列表
    legacy["experience"]["known_cases"] = ["血字的研究", "巴斯克维尔的猎犬"]
    row = {"payload": json.dumps(legacy, ensure_ascii=False)}
    card = row_to_card(row)
    assert len(card.experience.known_cases) == 2
    assert card.experience.known_cases[0].title == "血字的研究"
    assert card.experience.known_cases[1].title == "巴斯克维尔的猎犬"
    assert card.meta.name == HOLMES.meta.name
    # 旧数据本来就没有正文——不能凭空造出来
    assert card.experience.known_cases[0].detail == ""


# ── 说话人归属：证据不能是别人的话 ──────────────────


def test_attribution_rejects_quote_spoken_by_someone_else(app):
    """别人的台词不能当成本人的证据。

    ⚠️ 真实书实测：《东方快车谋杀案》里

        “怎么样？”鲍克先生问道，“你相信这个美国人的话吗？”

    被当成了**波洛的人生观**。旧的校验只查「这段字在原文里出现过」，
    查不出这句话其实是鲍克说的。
    """
    from digital_person.core.bu.character_library.character_library import (
        _evidence_attribution_ok,
    )

    corpus = (
        "“谢谢你，麦克昆先生。”\n"
        "美国人离开了这个包房。\n"
        "“怎么样？”鲍克先生问道，“你相信这个美国人的话吗？”\n"
        "“他似乎还老实，也还坦率。”\n"
    )
    ok, reason = _evidence_attribution_ok(
        corpus,
        "怎么样？”鲍克先生问道，“你相信这个美国人的话吗？",
        ["赫尔克里·波洛", "波洛", "波洛先生"],
        "life_philosophy",
    )
    assert ok is False
    assert "鲍克" in reason


def test_attribution_rejects_unattributable_dialogue(app):
    """查不出是谁说的台词，也不能当证据。

    这是另一半的漏洞：``find_quote_owner`` 把「是他说的」和
    「查不出来」都返回 ``None``。把「查不出来」当成「是他」，
    就是把交替对话里别人的台词算到他头上。
    """
    from digital_person.core.bu.character_library.character_library import (
        _evidence_attribution_ok,
    )

    corpus = (
        "“又是一个谎言，她为什么要这样呢？”\n"
        "“可能是为了更为忠实吧。给破案添些麻烦。”\n"
    )
    ok, reason = _evidence_attribution_ok(
        corpus,
        "可能是为了更为忠实吧。给破案添些麻烦。",
        ["赫尔克里·波洛", "波洛"],
        "worldview",
    )
    assert ok is False, "无法确认归属的台词不该被采纳"
    assert "无法确认" in reason


def test_attribution_accepts_narrator_text_about_the_character(app):
    """叙述文字只要写的是本人，就放过。"""
    from digital_person.core.bu.character_library.character_library import (
        _evidence_attribution_ok,
    )

    corpus = "波洛仔细地检查了窗口，又吹了一点粉末在窗框上。"
    ok, _reason = _evidence_attribution_ok(
        corpus,
        "波洛仔细地检查了窗口",
        ["赫尔克里·波洛", "波洛"],
        "trait",
    )
    assert ok is True


def test_attribution_rejects_narrator_text_about_someone_else(app):
    """叙述文字写的是别人 → 也不能当证据。"""
    from digital_person.core.bu.character_library.character_library import (
        _evidence_attribution_ok,
    )

    corpus = "鲍克先生搓着手，在车厢里来回踱步，显得十分焦虑。"
    ok, reason = _evidence_attribution_ok(
        corpus,
        "鲍克先生搓着手，在车厢里来回踱步",
        ["赫尔克里·波洛", "波洛"],
        "trait",
    )
    assert ok is False
    assert "没有写到本人" in reason


def test_attribution_accepts_quote_explicitly_given_to_the_character(app):
    """明确标注是本人说的台词 → 采纳。"""
    from digital_person.core.bu.character_library.character_library import (
        _evidence_attribution_ok,
    )

    corpus = "“在最后一分钟之前，我怀疑每一个人。”波洛说。"
    ok, _reason = _evidence_attribution_ok(
        corpus,
        "在最后一分钟之前，我怀疑每一个人。",
        ["赫尔克里·波洛", "波洛"],
        "values",
    )
    assert ok is True


def test_extraction_reports_why_a_dimension_got_zero(app):
    """某个维度 0 条时，要说清是哪一种 0 条。

    「0 条」至少有三种含义：没召回到片段 / 证据不达标 / 模型给空列表。
    混成一句「提取完成：0 条」，用户没法判断该重试还是该换资料。
    """
    cid = "zeroreport"
    app.library.create_character(name="零条探针", character_id=cid)
    app.material_service.upload(
        title="零条探针之书",
        content=(
            "第一章\n"
            "“你相信这个人的话吗？”旁白者问道。\n"
            "“我谁也不信。”另一个声音答道。\n"
        ),
        author="无名氏",
        category="book",
    )
    res = asyncio.run(
        app.ingestion.extract_from_library(cid, categories=["values"])
    )
    report = res["dimension_report"]
    assert "values" in report
    info = report["values"]
    assert info["label"] == "价值观"
    assert info["kept"] == 0
    assert info["reason"], "0 条必须给出原因"


def test_inner_speaker_requires_tag_between_quotes():
    """引文内部出现「说 / 问 / 道」≠ 有人在说话。

    ⚠️ 第一版把「引文里出现说话动词」当成说话标签，
    于是：

        “我要指出，我们手头还没有证据”      → 说话人成了「我要」
        “我还能想出另外十一种高明的解释”    → 说话人成了「十一种高明的」

    结果**本该采纳**的证据全被判成「别人的话」。
    正确的判据是：标签必须**夹在 `”` 和 `“` 之间**——
    那才是「台词 + 旁白 + 台词」。
    """
    from digital_person.core.bu.character_scan.presence_index import (
        find_inner_speaker,
    )

    aliases = ["赫尔克里·波洛", "波洛", "波洛先生"]
    # 真正的「台词 + 旁白 + 台词」→ 认得出是鲍克
    assert find_inner_speaker(
        "“怎么样？”鲍克先生问道，“你相信这个美国人的话吗？”", aliases
    ) == "鲍克"
    # 只是句子里出现了说话动词 → 不能当标签
    assert find_inner_speaker(
        "“也许你是对的，不过，朋友，我要指出，我们手头还没有证据呢。”", aliases
    ) is None
    assert find_inner_speaker(
        "“对于通条的出现，我还能想出另外十一种高明的解释。”", aliases
    ) is None
    # 是自己的标签 → 也不算「别人」
    assert find_inner_speaker("“是啊！”波洛先生表示赞同。", aliases) is None


def test_quote_complete_rejects_half_sentences():
    """半句话不能当证据。

    模型经常把「可截短到一句」理解成「截半个短语」：

        「不，」        ← 用户核验不了
        「这就是，」    ← 也核验不了
    """
    from digital_person.core.bu.character_library.character_library import (
        _quote_complete,
    )

    for bad in ("不，", "这就是，", "看来，", "嗯"):
        ok, why = _quote_complete(bad)
        assert ok is False, f"{bad!r} 不该通过"
        assert why

    for good in (
        "那是无关紧要的。",
        "我属于全世界，夫人。",
        "你会英语吗？",
        "“在最后一分钟之前，我怀疑每一个人。”",
    ):
        ok, _why = _quote_complete(good)
        assert ok is True, f"{good!r} 应该通过"
