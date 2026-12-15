"""BU-17 章节优先的人物特性提取 —— 抽取器与聚合器测试。"""

from __future__ import annotations

import json

import pytest

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ObservationKind,
)
from digital_person.contracts.scan import Scene, SpeakerLine
from digital_person.core.bu.chapter_profile.chapter_profiler import (
    MAX_ITEMS_PER_KIND,
    ChapterProfiler,
    digest_key,
    profile_id_for,
)
from digital_person.core.bu.chapter_profile.observation_validator import (
    validate_observation,
)
from digital_person.core.bu.chapter_profile.profile_aggregator import (
    RECUR_THRESHOLD,
    ProfileAggregator,
)
from digital_person.core.bu.chapter_profile.title_canonicalizer import (
    TitleCanonicalizer,
)

CHAPTER_TEXT = (
    "波洛走进房间，仔细地检查了窗口。"
    "“是的，是的，十分重大。我──我必须赶上那趟车。”德贝汉小姐说。"
    "“一次只应该前进一步。”波洛说。"
    "他接着去找鲍克先生。"
)


def _scenes(text: str = CHAPTER_TEXT) -> list[Scene]:
    return [
        Scene(
            scene_id="sc_1", material_id="m1", chapter_no=1,
            chapter_title="第一章", seq=1, text=text,
        )
    ]


def _speakers() -> dict[str, list[SpeakerLine]]:
    return {
        "sc_1": [
            SpeakerLine(
                scene_id="sc_1", speaker="波洛",
                quote="一次只应该前进一步。", start=0,
            )
        ]
    }


# ── 校验器：四道关 ─────────────────────────────────


def test_validator_keeps_verbatim_quote():
    """关 1：逐字 → 采纳。"""
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="证据先于结论",
        detail="他不肯把未证实的推论写进结论",
        quote="一次只应该前进一步。",
        scene_id="sc_1",
        source="第1章",
        chapter_text=CHAPTER_TEXT,
        aliases=["波洛"],
    )
    assert obs is not None
    assert obs.quote == "一次只应该前进一步。"
    assert obs.strength == "certain"


def test_validator_drops_non_verbatim_quote():
    """关 1：引文不逐字 → 丢掉引文，条目保留。"""
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="证据先于结论",
        detail="说明",
        quote="这句话根本不在原文里。",
        scene_id="sc_1",
        source="第1章",
        chapter_text=CHAPTER_TEXT,
        aliases=["波洛"],
    )
    assert obs is not None
    assert obs.quote == ""
    assert obs.title == "证据先于结论"


def test_validator_drops_others_quote():
    """关 2：确证是别人说的 → 丢掉引文。

    这是防张冠李戴的关键——章级档案是后面所有结论的输入，
    混进一句别人的话，后面全跟着错。
    """
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="标题",
        detail="说明",
        quote="是的，是的，十分重大。我──我必须赶上那趟车。",
        scene_id="sc_1",
        source="第1章",
        chapter_text=CHAPTER_TEXT,
        aliases=["波洛"],
    )
    assert obs is not None
    assert obs.quote == "", "别人说的话不该被当成本人的证据"


def test_validator_marks_unknown_as_uncertain():
    """关 3：归属查不出 → 保留但降级。

    丢掉就看不出「到底哪部分是猜的」；
    而且聚合时 uncertain 不计入「确证数」。
    """
    text = "“你很谨慎，我的老朋友。”\n“一次只应该前进一步。”\n“可是，有一个喊声惊醒了你。”"
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="标题",
        detail="说明",
        quote="一次只应该前进一步。",
        scene_id="sc_1",
        source="第1章",
        chapter_text=text,
        aliases=["波洛"],
    )
    assert obs is not None
    assert obs.quote != "", "查不出不代表是别人说的，引文要留"
    assert obs.strength == "uncertain"


def test_validator_rejects_empty_title():
    """关 4：没标题的条目没有意义。"""
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="   ",
        detail="说明",
        quote="",
        scene_id="sc_1",
        source="第1章",
        chapter_text=CHAPTER_TEXT,
        aliases=["波洛"],
    )
    assert obs is None


def test_validator_drops_too_short_quote():
    """太短的引文无法供人核验。"""
    obs = validate_observation(
        kind=ObservationKind.VALUE,
        title="标题",
        detail="说明",
        quote="好。",
        scene_id="sc_1",
        source="第1章",
        chapter_text="他说“好。”",
        aliases=["波洛"],
    )
    assert obs is not None
    assert obs.quote == ""


# ── 抽取器 ──────────────────────────────────────────


class _Stub:
    """可控的假模型。"""

    def __init__(self, payload: dict | None = None, fail: bool = False):
        self.payload = payload or {}
        self.fail = fail
        self.calls: list[str] = []

    async def generate(self, model, prompt, system="", **kwargs):
        self.calls.append(prompt)
        if self.fail:
            raise RuntimeError("模拟模型不可用")
        data = self.payload
        try:
            return model(**data)
        except Exception:
            # 补写路径只返回部分字段
            return model()


@pytest.mark.asyncio
async def test_profiler_produces_story_and_observations():
    """一次调用产出故事线 + 六类观察。"""
    stub = _Stub({
        "story_line": "他接手了案子，先检查了窗口。",
        "turning_point": "确认了作案路径。",
        "speech_habits": [
            {"title": "连环短问", "detail": "一次只问一件事", "quote": "一次只应该前进一步。"}
        ],
        "thinking_patterns": [
            {"title": "先钉死事实", "detail": "信息不足就停下", "quote": "一次只应该前进一步。"}
        ],
        "behavior_habits": [
            {"title": "先查再问", "detail": "先看现场", "quote": ""}
        ],
        "values": [
            {"title": "证据先于结论", "detail": "宁可悬着", "quote": "一次只应该前进一步。"}
        ],
        "worldview": [
            {"title": "表象之下有真相", "detail": "物证会留痕", "quote": ""}
        ],
        "life_philosophy": [],
    })
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章",
        _scenes(), aliases=["波洛"], speaker_lines=_speakers(),
        content_hash="h1",
    )
    assert profile is not None
    assert profile.story_line == "他接手了案子，先检查了窗口。"
    assert profile.turning_point == "确认了作案路径。"
    assert profile.chapter_no == 1
    kinds = {o.kind.value for o in profile.observations}
    assert "speech_habit" in kinds
    assert "value" in kinds
    assert profile.coverage["speech_habit"] == 1
    assert profile.cache_key


@pytest.mark.asyncio
async def test_profiler_backfills_missing_quotes():
    """丢掉引文的观察项 → 专项补抄一次，把逐字引文补回来。"""
    stub = _Stub({
        "story_line": "他接手了案子。",
        "turning_point": "确认了作案路径。",
        "behavior_habits": [
            {"title": "先查再问", "detail": "先看现场", "quote": ""},
        ],
    })
    # 第二次调用是「引文补抄」
    stub.payload = {
        "story_line": "他接手了案子。",
        "turning_point": "确认了作案路径。",
        "behavior_habits": [
            {"title": "先查再问", "detail": "先看现场", "quote": ""},
        ],
    }
    calls = {"n": 0}

    async def generate(model, prompt, system="", **kwargs):
        calls["n"] += 1
        if "【角色：引文补抄】" in system:
            return model(items=[{
                "title": "先查再问",
                "quote": "波洛走进房间，仔细地检查了窗口。",
            }])
        return model(**stub.payload)

    stub.generate = generate
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章",
        _scenes(), aliases=["波洛"], speaker_lines=_speakers(),
        content_hash="h1",
    )
    assert profile is not None
    obs = [o for o in profile.observations if o.title == "先查再问"]
    assert obs, "行为习惯应在"
    assert obs[0].quote == "波洛走进房间，仔细地检查了窗口。"
    assert calls["n"] >= 2, "补抄应额外发起一次调用"


@pytest.mark.asyncio
async def test_profiler_backfill_rejects_non_verbatim_quote():
    """补抄的引文**也要**过逐字校验——不合格照样丢，不降标准。"""
    async def generate(model, prompt, system="", **kwargs):
        if "【角色：引文补抄】" in system:
            return model(items=[{
                "title": "先查再问",
                "quote": "波洛走进房间，端详那扇窗子。",  # 改写版
            }])
        return model(
            story_line="他接手了案子。",
            turning_point="确认了作案路径。",
            behavior_habits=[
                {"title": "先查再问", "detail": "先看现场", "quote": ""},
            ],
        )

    stub = _Stub()
    stub.generate = generate
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章",
        _scenes(), aliases=["波洛"], speaker_lines=_speakers(),
        content_hash="h1",
    )
    assert profile is not None
    obs = [o for o in profile.observations if o.title == "先查再问"]
    assert obs and obs[0].quote == "", "改写过的引文必须被丢弃"


@pytest.mark.asyncio
async def test_profiler_records_failure_instead_of_silent_zero():
    """模型调用挂了 → 记一笔，不能静默。"""
    stub = _Stub(fail=True)
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章", _scenes(),
        aliases=["波洛"], content_hash="h1",
    )
    assert profile is None
    assert profiler.errors
    assert profiler.errors[0]["chapter_no"] == 1
    assert "模拟模型不可用" in profiler.errors[0]["error"]


@pytest.mark.asyncio
async def test_profiler_records_missing_story_line():
    """模型没给故事线 → 这一章等于没抽出来，必须记一笔。"""
    stub = _Stub({"story_line": ""})
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章", _scenes(),
        aliases=["波洛"], content_hash="h1",
    )
    assert profile is None
    assert profiler.errors[0]["kind"] == "no_story"


@pytest.mark.asyncio
async def test_profiler_fills_missing_kind_separately():
    """某一类空了就单独补一次（不整章重跑）。"""
    stub = _Stub({
        "story_line": "故事。",
        "speech_habits": [
            {"title": "连环短问", "detail": "说明", "quote": "一次只应该前进一步。"}
        ],
    })
    profiler = ChapterProfiler(stub)
    await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章", _scenes(),
        aliases=["波洛"], content_hash="h1",
    )
    # 第一调用 + 5 次补写（其余五类都空）
    assert len(stub.calls) >= 2
    assert "补这一类" in stub.calls[1]
    # 补写提示词里不应重写其他类
    assert "其余不要重写" in stub.calls[1]


@pytest.mark.asyncio
async def test_profiler_caps_items_per_kind():
    """每类条数有上限——不然单次输出会撑爆 max_tokens。"""
    items = [
        {"title": f"条目{i}", "detail": "说明", "quote": "一次只应该前进一步。"}
        for i in range(10)
    ]
    stub = _Stub({
        "story_line": "故事。",
        "speech_habits": items,
        "thinking_patterns": items,
        "behavior_habits": items,
        "values": items,
        "worldview": items,
        "life_philosophy": items,
    })
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章", _scenes(),
        aliases=["波洛"], content_hash="h1",
    )
    assert profile is not None
    for kind in ObservationKind:
        assert len(profile.by_kind(kind.value)) <= MAX_ITEMS_PER_KIND


@pytest.mark.asyncio
async def test_missing_kind_retries_are_capped():
    """模型整类漏写时，每章最多补 2 类，不能把一章的调用数翻几倍。"""
    stub = _Stub({"story_line": "故事。", "turning_point": "局面未变。"})
    profiler = ChapterProfiler(stub, kind_retry_limit=2)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章", _scenes(),
        aliases=["波洛"], content_hash="h",
    )
    assert profile is not None
    # 1 次主调用 + 最多 2 次补写（而不是 9 类各补一次）
    assert len(stub.calls) == 3, len(stub.calls)


# ── 缓存键 ──────────────────────────────────────────


def test_cache_key_changes_with_every_input():
    """正文、人物、章号、版本——任一变化都要失效。"""
    base = digest_key("m1", "poirot", "h1", 1)
    assert base == digest_key("m1", "poirot", "h1", 1)
    assert base != digest_key("m1", "poirot", "h2", 1)
    assert base != digest_key("m1", "holmes", "h1", 1)
    assert base != digest_key("m1", "poirot", "h1", 2)
    assert base != digest_key("m2", "poirot", "h1", 1)
    assert base != digest_key(
        "m1", "poirot", "h1", 1, prompt_version="chapter-v999"
    )
    assert base != digest_key(
        "m1", "poirot", "h1", 1, algorithm_version="chapter-algo-v999"
    )


def test_profile_id_matches_store_convention():
    """抽取器与仓储的主键算法必须一致。"""
    from digital_person.core.fs.chapter_profile_store import (
        profile_id_for as store_profile_id,
    )
    assert profile_id_for("poirot", "m1", 3) == store_profile_id(
        "poirot", "m1", 3
    )


# ── 聚合器 ──────────────────────────────────────────


class _Store:
    def __init__(self, groups):
        self._groups = groups

    def aggregate_by_kind(self, character_id, material_id):
        return self._groups

    def list_observations(self, character_id, kind=None, material_id=None):
        return []


def _group(kind: str, title: str, chapters: int, **extra) -> dict:
    g = {
        "kind": kind,
        "title": title,
        "chapters": chapters,
        "chapter_list": list(range(1, chapters + 1)),
        "certain_count": chapters,
        "quotes": [f"“引文{chapters}”"],
        "sources": [f"第{chapters}章"],
        "details": ["说明"],
    }
    g.update(extra)
    return g


def test_aggregator_applies_recur_threshold():
    """习惯类要跨章复现才进正式结论。"""
    store = _Store([
        _group("speech_habit", "连环短问", 2),
        _group("thinking_pattern", "先钉死事实", 1),
    ])
    agg = ProfileAggregator(store)
    out = agg.aggregate("poirot", "m1")
    assert len(out["speech_habit"]) == 1
    assert "thinking_habit" not in out
    assert len(out["weak"]) == 1
    assert out["weak"][0]["kind"] == "thinking_pattern"
    assert "门槛是 2 章" in out["weak"][0]["reason"]


def test_aggregator_allows_single_chapter_for_values():
    """三观门槛是 1——一条主张本身就是一条主张。"""
    store = _Store([_group("value", "证据先于结论", 1)])
    agg = ProfileAggregator(store)
    out = agg.aggregate("poirot", "m1")
    assert len(out["values"]) == 1
    assert out["weak"] == []


def test_aggregator_maps_kinds_to_fact_categories():
    """kind → 人物卡上的事实分类。"""
    store = _Store([
        _group("trait", "G", 2),
        _group("speech_habit", "A", 2),
        _group("thinking_pattern", "B", 2),
        _group("behavior_habit", "C", 2),
        _group("value", "D", 1),
        _group("worldview", "E", 1),
        _group("life_philosophy", "F", 1),
    ])
    agg = ProfileAggregator(store)
    out = agg.aggregate("poirot", "m1")
    # 性格与行为习惯是**两个**维度：前者是特质，后者是可观察的动作
    assert set(out) >= {
        "trait", "behavior_habit", "speech_habit", "thinking_habit",
        "values", "worldview", "life_philosophy",
    }


def test_aggregator_merges_evidence_and_dedupes():
    """证据按章号去重，最多 3 条。"""
    store = _Store([_group(
        "value", "证据先于结论", 3,
        quotes=["“甲”", "“甲”", "“乙”", "“丙”"],
        sources=["第1章", "第1章", "第2章", "第3章"],
    )])
    agg = ProfileAggregator(store)
    out = agg.aggregate("poirot", "m1")
    evidence = out["values"][0]["evidence"]
    assert len(evidence) == 3
    assert [e["quote"] for e in evidence] == ["“甲”", "“乙”", "“丙”"]


def test_aggregator_takes_longest_detail_not_concatenation():
    """说明取最长的那条，**不拼接**——拼接出来的是流水账。"""
    store = _Store([_group(
        "value", "证据先于结论", 2,
        details=["短。", "这是一条更完整的说明。"],
    )])
    agg = ProfileAggregator(store)
    out = agg.aggregate("poirot", "m1")
    assert out["values"][0]["detail"] == "这是一条更完整的说明。"


def test_recur_thresholds_match_design():
    """门槛值与设计文档一致。"""
    assert RECUR_THRESHOLD["speech_habit"] == 2
    assert RECUR_THRESHOLD["thinking_pattern"] == 2
    assert RECUR_THRESHOLD["behavior_habit"] == 2
    assert RECUR_THRESHOLD["value"] == 1
    assert RECUR_THRESHOLD["worldview"] == 1
    assert RECUR_THRESHOLD["life_philosophy"] == 1


# ── 标题归并（Stage ③.5）─────────────────────────


class _FakeStructured:
    """按脚本回放 JSON 的假结构化服务。"""

    def __init__(self, payload: str) -> None:
        self.payload = payload

    async def generate(self, model_cls, prompt, **kwargs):
        import json as _json

        return model_cls.model_validate(_json.loads(self.payload))


def _canonicalizer(payload: str) -> TitleCanonicalizer:
    return TitleCanonicalizer(_FakeStructured(payload))


@pytest.mark.asyncio
async def test_canonicalize_merges_synonyms():
    payload = json.dumps(
        {
            "groups": [
                {
                    "canonical": "先观察再判断",
                    "members": ["先观察再判断", "不轻下断语", "下结论留有余地"],
                }
            ]
        },
        ensure_ascii=False,
    )
    mapping = await _canonicalizer(payload).canonicalize(
        "thinking_pattern",
        ["先观察再判断", "不轻下断语", "下结论留有余地", "无关的一条"],
    )
    assert mapping == {"不轻下断语": "先观察再判断", "下结论留有余地": "先观察再判断"}
    # 恒等项与无关项不占位
    assert "先观察再判断" not in mapping
    assert "无关的一条" not in mapping


@pytest.mark.asyncio
async def test_canonicalize_drops_group_with_foreign_canonical():
    """canonical 不在 members 里 → 整组丢弃（模型不能自造新词）。"""
    payload = json.dumps(
        {
            "groups": [
                {
                    "canonical": "模型自造的规范标题",
                    "members": ["甲习惯", "乙习惯"],
                }
            ]
        },
        ensure_ascii=False,
    )
    mapping = await _canonicalizer(payload).canonicalize(
        "speech_habit", ["甲习惯", "乙习惯"]
    )
    assert mapping == {}


@pytest.mark.asyncio
async def test_canonicalize_drops_overlapping_groups():
    """同一标题进了两组 → 后到的组丢弃，先到的保留。"""
    payload = json.dumps(
        {
            "groups": [
                {"canonical": "甲", "members": ["甲", "乙"]},
                {"canonical": "乙", "members": ["乙", "丙"]},
            ]
        },
        ensure_ascii=False,
    )
    mapping = await _canonicalizer(payload).canonicalize(
        "value", ["甲", "乙", "丙"]
    )
    assert mapping == {"乙": "甲"}


@pytest.mark.asyncio
async def test_canonicalize_drops_group_with_foreign_member():
    """members 含清单之外的标题 → 整组丢弃。"""
    payload = json.dumps(
        {"groups": [{"canonical": "甲", "members": ["甲", "不存在的标题"]}]}
    )
    mapping = await _canonicalizer(payload).canonicalize("worldview", ["甲"])
    assert mapping == {}


@pytest.mark.asyncio
async def test_canonicalize_single_member_group_is_noop():
    """单条不成组——保持恒等即可。"""
    payload = json.dumps({"groups": [{"canonical": "甲", "members": ["甲"]}]})
    mapping = await _canonicalizer(payload).canonicalize("value", ["甲", "乙"])
    assert mapping == {}


@pytest.mark.asyncio
async def test_canonicalize_all_in_one_group_is_rejected():
    """把整个清单并成一组（偷懒）→ 作废退回恒等。

    六类观察不可能只有一条习惯；全并几乎必然是错的。
    """
    titles = [f"习惯{i}" for i in range(6)]
    payload = json.dumps(
        {"groups": [{"canonical": "习惯0", "members": titles}]},
        ensure_ascii=False,
    )
    mapping = await _canonicalizer(payload).canonicalize("speech_habit", titles)
    assert mapping == {}


@pytest.mark.asyncio
async def test_canonicalize_failure_returns_identity():
    """模型调用失败 → 恒等映射，流程不中断。"""

    class _Boom:
        async def generate(self, model_cls, prompt, **kwargs):
            raise RuntimeError("额度用尽")

    mapping = await TitleCanonicalizer(_Boom()).canonicalize(
        "speech_habit", ["甲", "乙"]
    )
    assert mapping == {}


@pytest.mark.asyncio
async def test_canonicalize_skips_single_title():
    """只有一个标题 → 没什么可归并，不调模型。"""

    class _MustNotCall:
        async def generate(self, model_cls, prompt, **kwargs):
            raise AssertionError("不应调用模型")

    mapping = await TitleCanonicalizer(_MustNotCall()).canonicalize(
        "value", ["唯一的标题"]
    )
    assert mapping == {}


# ── 聚合器的同义合并 ──────────────────────────────


def test_apply_aliases_merges_groups_and_counts():
    """同义组合并：章号并集、确证数相加、标题换规范标题。"""
    groups = [
        {
            "kind": "speech_habit",
            "title": "连环短问推进",
            "chapters": 2,
            "chapter_list": [1, 3],
            "certain_count": 2,
            "quotes": ["「问一」", "「问三」"],
            "sources": ["第1章", "第3章"],
            "details": ["说明甲", "说明乙"],
        },
        {
            "kind": "speech_habit",
            "title": "短句连问",
            "chapters": 1,
            "chapter_list": [2],
            "certain_count": 1,
            "quotes": ["「问二」"],
            "sources": ["第2章"],
            "details": ["说明丙"],
        },
        {
            "kind": "value",
            "title": "证据先于结论",
            "chapters": 3,
            "chapter_list": [1, 2, 3],
            "certain_count": 3,
            "quotes": ["「证据」"],
            "sources": ["第1章"],
            "details": ["说明丁"],
        },
    ]
    aliases = {
        "speech_habit": {
            "连环短问推进": "短句连问",  # 规范标题是另一组——两组并到它名下
        }
    }
    merged, merged_away = ProfileAggregator._apply_aliases(groups, aliases)

    assert merged_away == 1
    speech = [g for g in merged if g["kind"] == "speech_habit"]
    assert len(speech) == 1
    assert speech[0]["title"] == "短句连问"
    assert speech[0]["chapter_list"] == [1, 2, 3]
    assert speech[0]["chapters"] == 3
    assert speech[0]["certain_count"] == 3
    assert len(speech[0]["quotes"]) == 3
    # 其他 kind 不受影响
    values = [g for g in merged if g["kind"] == "value"]
    assert len(values) == 1
    assert values[0]["chapters"] == 3


def test_apply_aliases_keeps_kind_isolation():
    """同一标题出现在两个 kind 下，只按各自 kind 的映射归并。"""
    groups = [
        {"kind": "speech_habit", "title": "先观察", "chapters": 1,
         "chapter_list": [1], "certain_count": 0, "quotes": [], "sources": [],
         "details": []},
        {"kind": "thinking_pattern", "title": "先观察", "chapters": 1,
         "chapter_list": [2], "certain_count": 0, "quotes": [], "sources": [],
         "details": []},
        {"kind": "thinking_pattern", "title": "先核实", "chapters": 1,
         "chapter_list": [3], "certain_count": 0, "quotes": [], "sources": [],
         "details": []},
    ]
    aliases = {"thinking_pattern": {"先观察": "先核实"}}
    merged, _ = ProfileAggregator._apply_aliases(groups, aliases)
    kinds = {(g["kind"], g["title"]) for g in merged}
    assert ("speech_habit", "先观察") in kinds  # speech 侧未被跨 kind 合并
    assert ("thinking_pattern", "先核实") in kinds
    assert ("thinking_pattern", "先观察") not in kinds


@pytest.mark.asyncio
async def test_backfiller_strips_kind_prefix_in_title():
    """真实模型实测：会把整行「kind｜标题」抄进 title —— 必须能对上号。"""
    async def generate(model, prompt, system="", **kwargs):
        if "【角色：引文补抄】" in system:
            return model(items=[{
                "title": "behavior_habit｜先查再问",
                "quote": "波洛走进房间，仔细地检查了窗口。",
            }])
        return model(
            story_line="他接手了案子。",
            turning_point="确认了作案路径。",
            behavior_habits=[
                {"title": "先查再问", "detail": "先看现场", "quote": ""},
            ],
        )

    stub = _Stub()
    stub.generate = generate
    profiler = ChapterProfiler(stub)
    profile = await profiler.profile_chapter(
        "波洛", "poirot", "m1", 1, "第一章",
        _scenes(), aliases=["波洛"], speaker_lines=_speakers(),
        content_hash="h1",
    )
    assert profile is not None
    obs = [o for o in profile.observations if o.title == "先查再问"]
    assert obs and obs[0].quote, "带 kind 前缀的标题也要能对上号"
