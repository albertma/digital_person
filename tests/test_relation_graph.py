"""IS-15 人物关系图谱 —— 链路测试。

覆盖：章级抽取 → 状态聚合 → 时间回溯 → 跨书隔离 → 合并进人物卡。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from digital_person.app.container import build_application
from digital_person.contracts.library import CharacterEntry, Material
from digital_person.contracts.relation import (
    RelationObservation,
    RelationType,
)

ALL_PAIRS_BOOK = """第一章　会面

福尔摩斯与华生医生、拉斯特先生在贝克街会面，说：「先看现场。」

第二章　争执

华生医生与拉斯特先生起了争执，福尔摩斯说：「别急，先听完。」
"""


BOOK = """第一章　初见

福尔摩斯在实验室里与华生医生初次相见，说：「你从阿富汗回来。」

第二章　合作

福尔摩斯把备用枪交给华生医生，说：「这一次你来记录。」

第三章　分歧

福尔摩斯与华生医生起了争执，说：「你不该把这事写进去。」
"""


def _app_with_book(content: str = BOOK, material_id: str = "m1") -> object:
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(
            character_id="holmes", name="福尔摩斯", aliases=["福尔摩斯先生"]
        )
    )
    app.material_store.add_material(
        Material(
            material_id=material_id,
            title="探案集",
            content=content,
            word_count=len(content),
        )
    )
    app.material_store.link_character(material_id, "holmes")
    return app


@pytest.fixture()
def app():
    return _app_with_book()


# ── 章级抽取 ────────────────────────────────────────
@pytest.mark.asyncio
async def test_chapter_extraction_writes_relation_observations(app):
    """每章产出关系观察，落进 chapter_relations，并归一到同一个对方。"""
    job = await app.chapter_profile.run("holmes")
    assert job.status == "done", job.error

    rows = app.relation_store.list_chapter_relations("holmes", "m1")
    assert [r.chapter_no for r in rows] == [1, 2, 3]
    # 三章里的称呼不同（华生医生 / 交给华生医生…），必须归一到「华生」
    assert {r.target_name for r in rows} == {"华生"}
    assert [r.change_kind for r in rows] == ["formed", "strengthened", "strained"]


def test_relation_validator_rejects_absent_target():
    """模型编一个本章没出现的人 → 整条丢弃。"""
    from digital_person.core.bu.chapter_profile.relation_validator import (
        validate_relations,
    )

    items = [
        SimpleNamespace(target="莫里亚蒂", relation_type="enemy", quote=""),
        SimpleNamespace(target="华生医生", relation_type="friend", quote=""),
    ]
    out = validate_relations(
        items,
        chapter_text="福尔摩斯与华生医生初次相见。",
        aliases=["福尔摩斯"],
        chapter_no=1,
        character_id="holmes",
        material_id="m1",
        default_source="福尔摩斯",
    )
    assert [o.target_name for o in out] == ["华生"]


def test_relation_validator_rejects_non_person_names():
    """车厢号 / 地名 / 国家 / 泛称不是人物，不能变成节点。"""
    from digital_person.core.bu.chapter_profile.relation_validator import (
        validate_relations,
    )

    items = [
        SimpleNamespace(
            source="十五号的英国", target="华生", relation_type="friend", quote=""
        ),
        SimpleNamespace(
            source="福尔摩斯", target="列车员", relation_type="friend", quote=""
        ),
        SimpleNamespace(
            source="福尔摩斯", target="华生", relation_type="friend", quote=""
        ),
    ]
    out = validate_relations(
        items,
        chapter_text="福尔摩斯与华生医生在十五号的英国车厢里交谈。",
        aliases=["福尔摩斯"],
        chapter_no=1,
        character_id="holmes",
        material_id="m1",
        default_source="福尔摩斯",
    )
    assert [o.target_name for o in out] == ["华生"]


def test_person_name_filter_rejects_unnamed_entities():
    """只保留有名字的人：被害者、AOC、公爵、男佣人都不是人名。"""
    from digital_person.contracts.relation import is_plausible_person_name

    for bad in (
        "ＡＯＣ", "AOC", "被害者", "公爵", "将军", "男佣人", "私人秘书",
        "两个孩子", "女儿", "妹妹", "地方检察官", "美国老", "那个意大利人",
        "死胎儿", "十五号的英国",
    ):
        assert not is_plausible_person_name(bad), bad
    for good in (
        "阿姆斯特朗上校", "阿姆斯特朗太太", "阿姆斯特朗家",
        "赫尔克里·波洛 Hercule Poirot", "施密特", "黛西",
    ):
        assert is_plausible_person_name(good), good


def test_relation_validator_rejects_self_and_bad_enum():
    """不能和自己建立关系；非法枚举降级而不是整条丢弃。"""
    from digital_person.core.bu.chapter_profile.relation_validator import (
        validate_relations,
    )

    items = [
        SimpleNamespace(target="福尔摩斯", relation_type="friend", quote=""),
        SimpleNamespace(
            target="华生",
            relation_type="挚友",  # 非法枚举
            change_kind="忽然出现",  # 非法枚举
            basis="缘分",  # 非法枚举
            quote="",
        ),
    ]
    out = validate_relations(
        items,
        chapter_text="福尔摩斯与华生医生初次相见。",
        aliases=["福尔摩斯", "福尔摩斯先生"],
        chapter_no=1,
        character_id="holmes",
        material_id="m1",
        default_source="福尔摩斯",
    )
    assert len(out) == 1
    row = out[0]
    assert row.target_name == "华生"
    assert row.relation_type is RelationType.OTHER
    assert row.change_kind == "sustained"
    assert row.basis == "other"


@pytest.mark.asyncio
async def test_graph_includes_relations_between_other_characters():
    """关系图要包含**所有人之间**的关系，不只是主人公的。"""
    app = _app_with_book(ALL_PAIRS_BOOK)
    await app.chapter_profile.run("holmes")

    graph = app.relations.graph("holmes", "m1")
    pairs = {(e["source_name"], e["target_name"]) for e in graph["edges"]}
    # 关键：存在一条**两端都不是主人公**的边
    others = {pair for pair in pairs if "福尔摩斯" not in pair}
    assert {frozenset(("华生", "拉斯特"))} == {
        frozenset(pair) for pair in others
    }, pairs
    names = {n["name"] for n in graph["nodes"]}
    assert {"华生", "拉斯特"} <= names


@pytest.mark.asyncio
async def test_graph_is_available_for_other_characters():
    """关系是按书存的：没亲自扫过这本书的人物，也能看同一张网络。"""
    app = _app_with_book(ALL_PAIRS_BOOK)
    await app.chapter_profile.run("holmes")
    app.material_store.upsert_character(
        CharacterEntry(character_id="watson", name="华生", aliases=["华生医生"])
    )

    graph = app.relations.graph("watson")  # 不传 material，自动选书
    assert graph["material_id"] == "m1"
    assert graph["works"], "华生也应该能看到这本书"

    self_node = next(n for n in graph["nodes"] if n["kind"] == "self")
    assert self_node["name"] == "华生"
    assert self_node["id"] == "watson"

    pairs = {(e["source_name"], e["target_name"]) for e in graph["edges"]}
    assert any("华生" in pair for pair in pairs), pairs
    # 别人之间的关系也在这张图里
    assert any("华生" not in pair for pair in pairs), pairs


@pytest.mark.asyncio
async def test_graph_filters_non_person_nodes(app):
    """历史脏数据（「十五号的英国」）读的时候就该消失，不用等重扫。"""
    from digital_person.contracts.relation import RelationState

    app.relation_store.replace_states(
        "holmes",
        "m1",
        [
            RelationState(
                character_id="holmes",
                material_id="m1",
                source_name="福尔摩斯",
                target_name="十五号的英国",
                relation_type="friend",
                change_kind="formed",
                from_chapter=1,
            ),
            RelationState(
                character_id="holmes",
                material_id="m1",
                source_name="福尔摩斯",
                target_name="华生",
                relation_type="friend",
                change_kind="formed",
                from_chapter=1,
            ),
        ],
    )
    graph = app.relations.graph("holmes", "m1")
    names = {node["name"] for node in graph["nodes"]}
    assert "十五号的英国" not in names
    assert "华生" in names
    assert all(
        "十五号" not in f"{e['source_name']}{e['target_name']}"
        for e in graph["edges"]
    )


@pytest.mark.asyncio
async def test_bilingual_name_and_alias_variant_resolve_to_self(app):
    """人物卡叫「赫尔克里·波洛 Hercule Poirot」，关系里写「赫卡尔波洛」也要认出来。"""
    from digital_person.contracts.library import CharacterEntry
    from digital_person.contracts.relation import RelationState

    app.material_store.upsert_character(
        CharacterEntry(
            character_id="holmes",
            name="赫尔克里·波洛 Hercule Poirot",
            aliases=["波洛"],
        )
    )
    app.relation_store.replace_states(
        "holmes",
        "m1",
        [
            RelationState(
                character_id="holmes",
                material_id="m1",
                source_name="赫卡尔波洛",
                target_name="华生",
                relation_type="friend",
                change_kind="sustained",
                from_chapter=1,
            )
        ],
    )
    graph = app.relations.graph("holmes", "m1")
    self_node = next(n for n in graph["nodes"] if n["kind"] == "self")
    assert self_node["name"] == "赫尔克里·波洛"
    assert graph["edges"], "波洛不应该孤立"
    assert graph["edges"][0]["source_name"] == "赫尔克里·波洛"


@pytest.mark.asyncio
async def test_family_name_is_split_by_context(app):
    """阿姆斯特朗是姓：按上下文拆成上校 / 太太 / 家，错字也归并。"""
    from digital_person.contracts.relation import RelationState

    def state(source, target, summary):
        return RelationState(
            character_id="holmes",
            material_id="m1",
            source_name=source,
            target_name=target,
            relation_type="other",
            change_kind="sustained",
            summary=summary,
            from_chapter=1,
        )

    app.relation_store.replace_states(
        "holmes",
        "m1",
        [
            state("阿姆斯特朗", "海琳娜", "海琳娜是阿姆斯特朗太太的妹妹。"),
            state("阿巴思诺特", "阿姆斯特朗", "他知道阿姆斯特朗上校的为人。"),
            state("哈特曼", "阿姆斯特朗", "哈特曼曾与阿姆斯特朗家有关联。"),
            state("德贝汉", "阿姆思特朗家", "德贝汉住在阿姆思特朗家。"),
        ],
    )
    graph = app.relations.graph("holmes", "m1")
    names = {n["name"] for n in graph["nodes"]}
    assert "阿姆斯特朗上校" in names
    assert "阿姆斯特朗太太" in names
    assert "阿姆斯特朗家" in names
    assert "阿姆斯特朗" not in names, "光秃秃的姓不该单独成节点"
    assert "阿姆思特朗家" not in names, "音译错字应归并"


# ── 聚合与回溯 ──────────────────────────────────────
@pytest.mark.asyncio
async def test_relation_state_timeline(app):
    """形成 → 加深 → 裂痕：每段状态都要有正确的起止章。"""
    await app.chapter_profile.run("holmes")
    states = app.relation_store.list_states("holmes", "m1")
    assert [(s.from_chapter, s.until_chapter, s.change_kind) for s in states] == [
        (1, 1, "formed"),
        (2, 2, "strengthened"),
        (3, None, "strained"),
    ]


@pytest.mark.asyncio
async def test_graph_snapshot_backtracks_by_chapter(app):
    """拖到第 N 章，看到的是当时的状态——不是最新状态。"""
    await app.chapter_profile.run("holmes")

    at1 = app.relations.graph("holmes", "m1", at_chapter=1)
    assert len(at1["edges"]) == 1
    assert at1["edges"][0]["state"]["change_kind"] == "formed"
    assert at1["edges"][0]["state"]["from_chapter"] == 1

    at2 = app.relations.graph("holmes", "m1", at_chapter=2)
    assert at2["edges"][0]["state"]["change_kind"] == "strengthened"

    at3 = app.relations.graph("holmes", "m1", at_chapter=3)
    assert at3["edges"][0]["state"]["change_kind"] == "strained"

    # 书末 = 最新状态
    latest = app.relations.graph("holmes", "m1")
    assert latest["edges"][0]["state"]["change_kind"] == "strained"
    assert latest["chapters_total"] == 3


@pytest.mark.asyncio
async def test_graph_edge_carries_establishment_info(app):
    """边要能回答：哪本书、第几章、怎么建立、原文是什么。"""
    await app.chapter_profile.run("holmes")
    graph = app.relations.graph("holmes", "m1")
    edge = graph["edges"][0]
    assert edge["material_title"] == "探案集"
    assert edge["history"][0]["change_kind"] == "formed"
    assert edge["history"][0]["basis"] == "first_meeting"
    assert edge["history"][0]["from_chapter"] == 1
    assert edge["history"][0]["evidence"]
    assert graph["works"][0]["chapters_total"] == 3


def test_standing_kinship_survives_single_chapter():
    """揭底时交代的既有关系（亲属/共同秘密）一章就成立。"""
    aggregator = app_aggregator()
    rows = [
        RelationObservation(
            character_id="poirot",
            material_id="m1",
            chapter_no=12,
            source_name="琳达",
            target_name="阿姆斯特朗",
            relation_type=RelationType.ACQUAINTANCE,
            change_kind="sustained",
            basis="kinship",
            summary="她说死者是她的儿子",
        )
    ]
    result = aggregator.aggregate(rows)
    assert len(result.states) == 1, result.weak
    assert result.states[0].basis == "kinship"
    assert result.weak == []


def test_standing_relation_survives_single_chapter():
    """明确交代的既有关系（sustained）一章就成立，不因只出现一章被丢掉。"""
    aggregator = app_aggregator()
    rows = [
        RelationObservation(
            character_id="poirot",
            material_id="m1",
            chapter_no=12,
            source_name="琳达",
            target_name="阿姆斯特朗",
            relation_type=RelationType.ACQUAINTANCE,
            change_kind="sustained",
            basis="other",
        )
    ]
    result = aggregator.aggregate(rows)
    assert len(result.states) == 1, result.weak
    assert result.states[0].change_kind == "sustained"
    assert result.weak == []


def test_dense_denouement_keeps_all_standing_relations():
    """群像揭底章：一章交代 12 对既有关系，全部都要留下。"""
    aggregator = app_aggregator()
    passengers = [
        "布克", "麦克昆", "雷切特", "奥尔森", "施密特", "阿巴思诺特",
        "德本汉", "哈伯德", "安德烈尼", "哈德曼", "福斯卡雷利", "德拉戈米罗夫",
    ]
    rows = [
        RelationObservation(
            character_id="poirot",
            material_id="m1",
            chapter_no=12,
            source_name=name,
            target_name="阿姆斯特朗",
            relation_type=RelationType.ACQUAINTANCE,
            change_kind="sustained",
            basis="other",
            summary="与阿姆斯特朗一家有关",
        )
        for name in passengers
    ]
    result = aggregator.aggregate(rows)
    assert len(result.states) == 12, result.weak
    assert result.weak == []


def test_same_chapter_changes_do_not_overlap():
    """同一章里建立又破裂：后一条覆盖前一条，快照不能画出两条边。"""
    aggregator = app_aggregator()
    rows = [
        RelationObservation(
            character_id="holmes",
            material_id="m1",
            chapter_no=2,
            source_name="holmes",
            target_name="华生",
            relation_type=RelationType.FRIEND,
            change_kind="formed",
        ),
        RelationObservation(
            character_id="holmes",
            material_id="m1",
            chapter_no=2,
            source_name="holmes",
            target_name="华生",
            relation_type=RelationType.FRIEND,
            change_kind="strained",
        ),
        RelationObservation(
            character_id="holmes",
            material_id="m1",
            chapter_no=3,
            source_name="holmes",
            target_name="华生",
            relation_type=RelationType.FRIEND,
            change_kind="sustained",
        ),
    ]
    result = aggregator.aggregate(rows)
    assert [(s.from_chapter, s.until_chapter) for s in result.states] == [(2, None)]
    assert result.weak == []


def test_emotional_relation_needs_two_chapters():
    """朋友关系只出现一章 → 进 weak 区，不画进主图。"""
    aggregator = app_aggregator()
    rows = [
        RelationObservation(
            character_id="holmes",
            material_id="m1",
            chapter_no=1,
            source_name="holmes",
            target_name="雷斯垂德",
            relation_type=RelationType.FRIEND,
            change_kind="formed",
        )
    ]
    result = aggregator.aggregate(rows)
    assert result.states == []
    assert result.weak and result.weak[0]["target_name"] == "雷斯垂德"


def test_structural_relation_survives_single_chapter():
    """亲属 / 雇佣是结构性事实：出现一章就成立。"""
    aggregator = app_aggregator()
    rows = [
        RelationObservation(
            character_id="holmes",
            material_id="m1",
            chapter_no=1,
            source_name="holmes",
            target_name="迈克罗夫特",
            relation_type=RelationType.KINSHIP,
            change_kind="formed",
            basis="kinship",
        )
    ]
    result = aggregator.aggregate(rows)
    assert len(result.states) == 1
    assert result.weak == []


def app_aggregator():
    from digital_person.core.bu.relation_graph.relation_graph import (
        RelationGraphAggregator,
    )

    return RelationGraphAggregator()


@pytest.mark.asyncio
async def test_rescan_is_idempotent(app):
    """重扫同一本书：关系行数不变，状态不重复。"""
    await app.chapter_profile.run("holmes")
    before_rows = len(app.relation_store.list_chapter_relations("holmes", "m1"))
    before_states = len(app.relation_store.list_states("holmes", "m1"))

    # 清掉进程内缓存，强制重扫
    await app.chapter_profile.run("holmes")

    assert len(app.relation_store.list_chapter_relations("holmes", "m1")) == before_rows
    assert len(app.relation_store.list_states("holmes", "m1")) == before_states


@pytest.mark.asyncio
async def test_relations_do_not_merge_across_books():
    """两本书里的同名人物是两条边——不跨书合并。"""
    app = _app_with_book()
    second = """第一章　另一本书

福尔摩斯在乡下与华生医生重逢，说：「好久不见。」

第二章　再会

福尔摩斯又与华生医生同行，说：「这一回你跟着我。」
"""
    app.material_store.add_material(
        Material(
            material_id="m2",
            title="第二本",
            content=second,
            word_count=len(second),
        )
    )
    app.material_store.link_character("m2", "holmes")
    await app.chapter_profile.run("holmes")

    works = {w["material_id"] for w in app.relations.works("holmes")}
    assert works == {"m1", "m2"}
    states = app.relation_store.list_states("holmes")
    assert {s.material_id for s in states} == {"m1", "m2"}

    # 每本书各自一份书级图谱，已经归并好并落库，不挂在扫描主体下。
    first_book = app.relation_store.list_book_states("m1")
    second_book = app.relation_store.list_book_states("m2")
    assert first_book and second_book
    assert {s.material_id for s in first_book} == {"m1"}
    assert {s.material_id for s in second_book} == {"m2"}
    assert len(first_book) == 3
    assert len(second_book) == 2
    assert {s.character_id for s in first_book + second_book} == {""}
    first_graph = app.relations.graph("holmes", "m1")
    second_graph = app.relations.graph("holmes", "m2")
    assert first_graph["material_id"] == "m1"
    assert first_graph["edges"]
    assert second_graph["edges"]
    assert {e["material_id"] for e in first_graph["edges"]} == {"m1"}


# ── 合并进人物卡 ────────────────────────────────────
@pytest.mark.asyncio
async def test_merge_preview_and_card_carry_relation(app):
    """合并预览要有「关系」栏；写回人物卡要带章节与出处。"""
    await app.chapter_profile.run("holmes")
    card = app.library.build_card("holmes")
    app.cards.save(card)

    preview = await app.ingestion.merge_preview("holmes")
    groups = {d["group"] for d in preview["dimensions"]}
    assert "关系" in groups, groups
    # 合并预览带上整本书图谱，最后一步能看到书里的所有人物。
    graph = preview["relation_graph"]
    assert graph["material_id"] == "m1"
    assert graph["edges"]
    names = {n["name"] for n in graph["nodes"]}
    assert "华生" in names
    works = {w["material_id"] for w in preview["relation_works"]}
    assert works == {"m1"}

    await app.ingestion.merge_apply("holmes")
    saved = app.cards.get("holmes")
    assert saved.relationships, "关系没有写进人物卡"
    relation = next(r for r in saved.relationships if r.target == "华生")
    assert relation.material_id == "m1"
    assert relation.since_chapter == 1


def test_apply_merge_unions_relations_instead_of_replacing(app):
    """模型只返回新书的关系时，卡上原有的关系必须保留（并入而不是覆盖）。"""
    from digital_person.core.bu.character_library.character_library import (
        _MergedCard,
        _MergedEntry,
    )
    from digital_person.contracts.character import Relationship

    from digital_person.app.fixtures import ALL_CARDS

    card = next(
        c for c in ALL_CARDS if c.meta.character_id == "holmes_canon_v1"
    ).model_copy(deep=True)
    card.relationships = [
        Relationship(target="雷斯垂德", relation="警探", material_id="m0")
    ]
    raw = _MergedCard(
        relations=[_MergedEntry(name="华生", detail="搭档")]
    )
    merged, _ = app.library._apply_merge(card, [], raw)
    targets = {r.target for r in merged.relationships}
    assert targets == {"雷斯垂德", "华生"}, targets


@pytest.mark.asyncio
async def test_detail_exposes_relation_items(app):
    """「从书籍中提取」面板要拿到逐章解析的关系清单。"""
    await app.chapter_profile.run("holmes")
    detail = app.ingestion.detail("holmes")
    items = detail["relation_items"]
    assert items, "详情页必须带关系清单"
    item = items[0]
    assert item["material_title"] == "探案集"
    assert item["target"] == "华生"
    assert item["from_chapter"] == 1
    assert item["status"] == "active"
    assert item["history"], "要带变化历史，页面才能显示流程"


def test_relation_migration_backfills_source(tmp_path):
    """旧库升级：补 source 列，并把旧数据的「主体」回填成视角人物。"""
    from digital_person.core.fs.database.connection import SqliteConnection
    from digital_person.core.fs.relation_store.relation_store import (
        migrate_relation_columns,
    )

    conn = SqliteConnection(str(tmp_path / "old.db"))
    conn.script(
        """
        CREATE TABLE characters (character_id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE chapter_relations (
          relation_id TEXT PRIMARY KEY, character_id TEXT NOT NULL,
          material_id TEXT NOT NULL, chapter_no INTEGER DEFAULT 0,
          chapter_title TEXT DEFAULT '', target_name TEXT NOT NULL,
          target_character_id TEXT, relation_type TEXT DEFAULT 'other',
          label TEXT DEFAULT '', attitude TEXT DEFAULT '',
          polarity TEXT DEFAULT 'neutral', change_kind TEXT DEFAULT 'sustained',
          basis TEXT DEFAULT 'other', summary TEXT DEFAULT '', quote TEXT DEFAULT '',
          scene_id TEXT DEFAULT '', strength TEXT DEFAULT 'certain',
          created_at TEXT DEFAULT ''
        );
        CREATE TABLE character_relations (
          state_id TEXT PRIMARY KEY, character_id TEXT NOT NULL,
          material_id TEXT NOT NULL, target_name TEXT NOT NULL,
          target_character_id TEXT, relation_type TEXT DEFAULT 'other',
          label TEXT DEFAULT '', attitude TEXT DEFAULT '',
          polarity TEXT DEFAULT 'neutral', change_kind TEXT DEFAULT 'formed',
          basis TEXT DEFAULT 'other', summary TEXT DEFAULT '',
          from_chapter INTEGER DEFAULT 0, until_chapter INTEGER,
          evidence TEXT DEFAULT '[]', created_at TEXT DEFAULT ''
        );
        """
    )
    conn.execute("INSERT INTO characters VALUES ('holmes', '福尔摩斯')")
    conn.execute(
        "INSERT INTO chapter_relations"
        " (relation_id, character_id, material_id, target_name)"
        " VALUES ('r1', 'holmes', 'm1', '华生')"
    )
    conn.execute(
        "INSERT INTO character_relations"
        " (state_id, character_id, material_id, target_name)"
        " VALUES ('s1', 'holmes', 'm1', '华生')"
    )

    migrate_relation_columns(conn)

    assert "source_name" in conn.table_columns("chapter_relations")
    row = conn.query_one(
        "SELECT source_name, source_character_id FROM chapter_relations"
    )
    assert (row["source_name"], row["source_character_id"]) == (
        "福尔摩斯",
        "holmes",
    )
    state = conn.query_one(
        "SELECT source_name, source_character_id FROM character_relations"
    )
    assert (state["source_name"], state["source_character_id"]) == (
        "福尔摩斯",
        "holmes",
    )
    conn.close()


# ── Web 接口 ────────────────────────────────────────
def test_relation_endpoints_and_clear(client):
    """graph / history / rebuild / 清空：全部走 IS 层。"""
    cid = "holmes_canon_v1"
    before = client.get(f"/api/library/characters/{cid}").json()
    client.post(
        "/api/library/characters",
        json={"name": before["card"]["meta"]["name"], "character_id": cid},
    )
    mat = client.post(
        "/api/materials",
        json={"title": "关系探针", "content": BOOK},
    ).json()
    client.post(
        f"/api/materials/{mat['material_id']}/characters",
        json={"character_id": cid},
    )
    assert client.post(f"/api/library/characters/{cid}/scan", json={}).status_code == 200
    _wait_scan(client, cid)

    detail = client.get(f"/api/library/characters/{cid}").json()
    assert detail["relation_works"], "详情页要能看到有哪些书"

    graph = client.get(
        f"/api/library/characters/{cid}/relations",
        params={"material_id": mat["material_id"], "at_chapter": 1},
    )
    assert graph.status_code == 200, graph.text
    body = graph.json()
    assert body["chapters_total"] == 3
    assert body["edges"][0]["state"]["change_kind"] == "formed"

    history = client.get(
        f"/api/library/characters/{cid}/relations/history",
        params={"material_id": mat["material_id"], "target_name": "华生"},
    )
    assert history.status_code == 200
    assert len(history.json()["states"]) == 3

    rebuilt = client.post(
        f"/api/library/characters/{cid}/relations/rebuild", json={}
    )
    assert rebuilt.status_code == 200
    assert rebuilt.json()["materials"][0]["edges"] == 1

    cleared = client.delete(f"/api/library/characters/{cid}/scan")
    assert cleared.status_code == 200
    after = client.get(
        f"/api/library/characters/{cid}/relations",
        params={"material_id": mat["material_id"]},
    ).json()
    assert after["edges"] == []


def _wait_scan(client, character_id: str, timeout: float = 10.0) -> dict:
    import time

    deadline = time.time() + timeout
    job: dict = {}
    while time.time() < deadline:
        job = client.get(f"/api/library/characters/{character_id}/scan").json()
        if job.get("status") in ("done", "failed"):
            return job
        time.sleep(0.05)
    return job


@pytest.fixture()
def client():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from digital_person.app.fixtures import ALL_CARDS
    from digital_person.web.server import create_app

    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
    api = create_app(application=application, api_key="test-key")
    with TestClient(api) as c:
        c.headers.update({"X-API-Key": "test-key"})
        yield c
