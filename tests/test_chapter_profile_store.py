"""FS-17 章级档案存储 —— 仓储与门面测试。"""

from __future__ import annotations

import pytest

from digital_person.app.container import build_application
from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ChapterProfile,
    ObservationKind,
)
from digital_person.core.fs.chapter_profile_store import (
    ChapterProfileRepo,
    ChapterProfileStore,
    normalize_title_sql,
    observation_id_for,
    profile_id_for,
)


@pytest.fixture()
def app(tmp_path):
    return build_application()


def _profile(
    chapter_no: int = 1,
    story: str = "他检查了窗口。",
    cache_key: str = "k1",
) -> ChapterProfile:
    return ChapterProfile(
        profile_id=profile_id_for("poirot", "m1", chapter_no),
        character_id="poirot",
        material_id="m1",
        chapter_no=chapter_no,
        chapter_title=f"第{chapter_no}章",
        story_line=story,
        turning_point="局面未变。",
        scenes=["sc_1"],
        cache_key=cache_key,
    )


def _obs(
    kind: ObservationKind,
    title: str,
    chapter_no: int = 1,
    detail: str = "说明",
    quote: str = "“原话”",
    strength: str = "certain",
) -> ChapterObservation:
    return ChapterObservation(
        kind=kind,
        title=title,
        detail=detail,
        quote=quote,
        scene_id="sc_1",
        source=f"第{chapter_no}章",
        strength=strength,
    )


# ── 幂等 ────────────────────────────────────────────


def test_profile_id_is_stable(app):
    """同一人物×资料×章 → 同一个 id（重跑不产生第二行）。"""
    a = profile_id_for("poirot", "m1", 3)
    b = profile_id_for("poirot", "m1", 3)
    assert a == b
    assert a != profile_id_for("poirot", "m1", 4)
    assert a != profile_id_for("holmes", "m1", 3)


def test_observation_id_is_stable_and_distinct():
    """观察项 id 幂等；不同引文 → 不同 id。"""
    a = observation_id_for("p1", "value", "标题", "“甲”")
    b = observation_id_for("p1", "value", "标题", "“甲”")
    c = observation_id_for("p1", "value", "标题", "“乙”")
    assert a == b
    assert a != c


def test_replace_profile_is_idempotent(app):
    """重复写同一章 → 只有一行档案、观察项不重复。"""
    store = app.chapter_profile_store
    prof = _profile()
    obs = [_obs(ObservationKind.VALUE, "证据先于结论")]

    store.replace_profile(prof, obs)
    store.replace_profile(prof, obs)

    profiles = store.list_profiles("poirot")
    assert len(profiles) == 1
    assert store.count_observations("poirot") == 1


def test_replace_profile_replaces_observations(app):
    """整章替换：上一轮的观察项不能残留。"""
    store = app.chapter_profile_store
    prof = _profile()
    store.replace_profile(
        prof, [_obs(ObservationKind.VALUE, "旧条目")]
    )
    store.replace_profile(
        prof, [_obs(ObservationKind.VALUE, "新条目")]
    )
    titles = [o.title for o in store.list_observations("poirot")]
    assert titles == ["新条目"]


# ── 读写 ────────────────────────────────────────────


def test_profile_roundtrip(app):
    store = app.chapter_profile_store
    prof = _profile(story="故事脉络正文")
    store.replace_profile(prof, [])

    got = store.get_profile("poirot", "m1", 1)
    assert got is not None
    assert got.story_line == "故事脉络正文"
    assert got.turning_point == "局面未变。"
    assert got.chapter_title == "第1章"
    assert got.scenes == ["sc_1"]


def test_profile_storyline_text(app):
    """跨章拼接时这一章长什么样。"""
    prof = _profile(story="他接手了案子。")
    text = prof.to_storyline_text()
    assert "【第1章" in text
    assert "故事：他接手了案子。" in text
    assert "落点：局面未变。" in text


def test_list_profiles_sorted_by_chapter(app):
    store = app.chapter_profile_store
    for no in (3, 1, 2):
        store.replace_profile(_profile(chapter_no=no), [])
    chapters = [p.chapter_no for p in store.list_profiles("poirot")]
    assert chapters == [1, 2, 3]


def test_list_observations_filters_by_kind(app):
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(),
        [
            _obs(ObservationKind.VALUE, "价值观条目"),
            _obs(ObservationKind.SPEECH_HABIT, "语言条目"),
        ],
    )
    values = store.list_observations("poirot", kind="value")
    assert len(values) == 1
    assert values[0].title == "价值观条目"
    assert values[0].strength == "certain"


# ── 聚合 ────────────────────────────────────────────


def test_aggregate_counts_distinct_chapters(app):
    """复现门槛的判据：出现在**几个不同章节**。"""
    store = app.chapter_profile_store
    for no in (1, 2):
        store.replace_profile(
            _profile(chapter_no=no),
            [_obs(ObservationKind.VALUE, "证据先于结论", chapter_no=no)],
        )
    store.replace_profile(
        _profile(chapter_no=3),
        [_obs(ObservationKind.SPEECH_HABIT, "连环短问", chapter_no=3)],
    )

    groups = store.aggregate_by_kind("poirot", "m1")
    by_kind = {g["kind"]: g for g in groups}

    assert by_kind["value"]["chapters"] == 2
    assert by_kind["value"]["chapter_list"] == [1, 2]
    assert by_kind["speech_habit"]["chapters"] == 1


def test_aggregate_normalizes_titles(app):
    """标点与空白差异不应该算成两条。

    归一化**只做保守处理**（去空白、去标点）——
    不做同义改写：「一次只前进一步」和「一次只应该前进一步」
    差的是实词，不是标点，仍然是两条（那是模型命名不一致的问题，
    靠聚合规则解决不了）。
    """
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(chapter_no=1),
        [_obs(ObservationKind.THINKING_PATTERN, "一次只前进一步", chapter_no=1)],
    )
    store.replace_profile(
        _profile(chapter_no=2),
        [_obs(
            ObservationKind.THINKING_PATTERN, "一次只前进一步。", chapter_no=2
        )],
    )
    groups = store.aggregate_by_kind("poirot", "m1")
    thinking = [g for g in groups if g["kind"] == "thinking_pattern"]
    assert len(thinking) == 1, "标点差异应当合并成一组"
    assert thinking[0]["chapters"] == 2


def test_aggregate_does_not_merge_different_words(app):
    """实词差异**不合并**——归一化不做同义改写。"""
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(chapter_no=1),
        [_obs(ObservationKind.THINKING_PATTERN, "一次只前进一步", chapter_no=1)],
    )
    store.replace_profile(
        _profile(chapter_no=2),
        [_obs(
            ObservationKind.THINKING_PATTERN, "一次只应该前进一步", chapter_no=2
        )],
    )
    groups = store.aggregate_by_kind("poirot", "m1")
    thinking = [g for g in groups if g["kind"] == "thinking_pattern"]
    assert len(thinking) == 2, "实词差异不应被归一化合并"


def test_aggregate_keeps_quotes_with_commas(app):
    """引文里可能有逗号——分隔符不能是逗号。"""
    store = app.chapter_profile_store
    quote = "“一次只应该前进一步, 还要再想想”"
    store.replace_profile(
        _profile(), [_obs(ObservationKind.VALUE, "证据先于结论", quote=quote)]
    )
    groups = store.aggregate_by_kind("poirot", "m1")
    quotes = groups[0]["quotes"]
    assert quotes == [quote], f"引文被错误拆分了：{quotes}"


def test_aggregate_tracks_certain_count(app):
    """uncertain 的条目不计入「确证」数。"""
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(chapter_no=1),
        [_obs(ObservationKind.VALUE, "甲", chapter_no=1, strength="certain")],
    )
    store.replace_profile(
        _profile(chapter_no=2),
        [_obs(ObservationKind.VALUE, "甲", chapter_no=2, strength="uncertain")],
    )
    groups = store.aggregate_by_kind("poirot", "m1")
    assert groups[0]["chapters"] == 2
    assert groups[0]["certain_count"] == 1


# ── 级联删除 ────────────────────────────────────────


def test_delete_profiles_removes_observations(app):
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(), [_obs(ObservationKind.VALUE, "条目")]
    )
    store.delete_profiles("poirot")
    assert store.list_profiles("poirot") == []
    assert store.list_observations("poirot") == []


def test_delete_material_removes_profiles(app):
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(), [_obs(ObservationKind.VALUE, "条目")]
    )
    store.delete_material("m1")
    assert store.list_profiles("poirot") == []
    assert store.list_observations("poirot") == []


def test_delete_character_removes_profiles(app):
    store = app.chapter_profile_store
    store.replace_profile(
        _profile(), [_obs(ObservationKind.VALUE, "条目")]
    )
    store.delete_character("poirot")
    assert store.list_profiles("poirot") == []
    assert store.list_observations("poirot") == []


# ── 归一化 ──────────────────────────────────────────


def test_normalize_title_sql_strips_punctuation():
    sql = normalize_title_sql("title")
    assert "replace(" in sql
    # 空白与标点都要被去掉
    for ch in [" ", "　", "，", "。", "、", "「", "」"]:
        assert f"'{ch}'" in sql, f"归一化漏了 {ch!r}"


def test_store_is_registered_in_database(app):
    """仓储要挂在同一个 Database 上（跨模块事务）。"""
    assert isinstance(app.chapter_profile_store, ChapterProfileStore)
    assert isinstance(app.chapter_profile_store.repo, ChapterProfileRepo)
    assert app.chapter_profile_store.connection is app.database.connection
