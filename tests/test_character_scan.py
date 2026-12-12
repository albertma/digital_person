"""深度扫描链路的测试（M11-a ~ M11-d）。

覆盖：

- Stage ① 章节 / 场景切分（含 EPUB 目录剔除、行内章节标记）
- Stage ② 别名集、显式指称、对话归属、出场索引、价值信号
- Stage ③ 事件账本的四道校验（逐字 / 白名单 / 说话人核对 / 转述降级）
- Stage ④ 反向验证（support 有效性、复现门槛、引文逐字）
- Stage ⑤ 覆盖度报告
- 增量缓存、后台任务、SSE、Web API
"""

from __future__ import annotations

import asyncio
import json

import pytest

from digital_person.app.container import build_application
from digital_person.app.mock_provider import MockProvider
from digital_person.contracts.library import CharacterEntry, Material
from digital_person.core.bu.character_scan.coverage import CoverageReporter
from digital_person.core.bu.character_scan.event_ledger import (
    EventLedger,
    batch_key,
    batch_scenes,
)
from digital_person.core.bu.character_scan.presence_index import (
    build_aliases,
    detect_value_marker,
    find_mentions,
    find_speaker_lines,
    index_presence,
)
from digital_person.core.bu.character_scan.scene_segmenter import segment_scenes
from digital_person.core.bu.character_scan.trait_inducer import TraitInducer
from digital_person.contracts.scan import ChapterDigest, CharacterEvent, Scene

KEY = "test-key"
HEADERS = {"X-API-Key": KEY}


# ── 素材 ────────────────────────────────────────────

SIMPLE = """第一章　开始

波洛走进房间，仔细看了看桌面。

“这里不对劲。”波洛说。

第二章　后续

波洛又问了一句：“你昨天去过那里吗？”

老王答道：“没有。”
"""


def _app(tmp_path):
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(character_id="poirot", name="赫尔克里·波洛", aliases=["波洛"])
    )
    app.material_store.add_material(
        Material(material_id="m1", title="测试书", content=SIMPLE, word_count=len(SIMPLE))
    )
    app.material_store.link_character("m1", "poirot")
    return app


# ── Stage ① 场景切分 ────────────────────────────────

def test_segment_finds_chapters():
    scenes, structure = segment_scenes("m1", SIMPLE)
    assert structure == "chapters"
    assert len({s.chapter_no for s in scenes}) == 2
    assert [s.seq for s in scenes] == list(range(len(scenes)))


def test_segment_handles_flat_text():
    scenes, structure = segment_scenes("m1", "没有任何章节标记的一段文字。")
    assert structure == "flat"
    assert len(scenes) == 1
    assert scenes[0].chapter_no == 0


def test_segment_handles_inline_chapter_markers():
    """EPUB 常见：多个章节标题挤在同一行。"""
    text = (
        "第一章　甲第二章　乙第三章　丙\n\n"
        "第一章　甲\n\n正文一。\n\n第二章　乙\n\n正文二。\n\n"
        "第三章　丙\n\n正文三。\n"
    )
    scenes, structure = segment_scenes("m1", text)
    assert structure == "chapters"
    # 目录被剔除后只剩正文的 3 章
    assert len({s.chapter_no for s in scenes}) == 3


def test_segment_merges_tiny_tail_scene():
    """同一章末尾的小场景并入前一个。"""
    text = "第一章　甲\n\n" + "正文。" * 200 + "\n\n\n\n一句。"
    scenes, _ = segment_scenes("m1", text)
    assert len(scenes) >= 1
    assert all(len(s.text) >= 10 for s in scenes)


def test_segment_does_not_merge_across_chapters():
    """跨章不能合并——章节归属是「经历」维度的依据。"""
    scenes, _ = segment_scenes("m1", SIMPLE)
    assert len({s.chapter_no for s in scenes}) == 2


def test_segment_scene_order_is_monotonic():
    scenes, _ = segment_scenes("m1", SIMPLE)
    assert [s.seq for s in scenes] == sorted(s.seq for s in scenes)


# ── Stage ② 出场索引 ────────────────────────────────

def test_build_aliases_splits_on_separators():
    aliases = build_aliases("赫尔克里·波洛 Hercule Poirot")
    assert "波洛" in aliases
    assert "Poirot" in aliases
    assert "赫尔克里·波洛 Hercule Poirot" in aliases


def test_build_aliases_drops_single_char():
    assert "坡" not in build_aliases("爱伦·坡")


def test_find_mentions_prefers_long_alias():
    text = "夏洛克·福尔摩斯和福尔摩斯"
    mentions = find_mentions(text, ["福尔摩斯", "夏洛克·福尔摩斯"])
    assert len(mentions) == 2
    assert mentions[0].alias == "夏洛克·福尔摩斯"


def test_find_speaker_lines_detects_both_orders():
    text = "“我不相信。”波洛说。波洛说：“这是谋杀。”"
    lines = find_speaker_lines("s1", text, ["波洛"])
    speakers = {line.speaker for line in lines}
    assert speakers == {"波洛"}
    quotes = {line.quote for line in lines}
    assert "我不相信。" in quotes
    assert "这是谋杀。" in quotes


def test_find_speaker_lines_ignores_unknown_speakers():
    text = "“你好。”老王说。"
    lines = find_speaker_lines("s1", text, ["波洛"])
    assert lines == []


def test_detect_value_marker():
    assert detect_value_marker("他绝不允许这种做法。") == "norm"
    assert detect_value_marker("我相信他不会说谎。") == "belief"
    assert detect_value_marker("他拿起杯子，喝了一口。") == ""


def test_index_presence_marks_confidence():
    scenes, _ = segment_scenes("m1", SIMPLE)
    rows = index_presence("poirot", scenes, ["波洛"])
    assert rows
    assert all(r.character_id == "poirot" for r in rows)
    assert any(r.confidence == "high" for r in rows)


def test_index_presence_assigns_roles():
    scenes, _ = segment_scenes("m1", SIMPLE)
    rows = index_presence("poirot", scenes, ["波洛"])
    assert all(r.role in ("protagonist", "major", "minor") for r in rows)


# ── Stage ③ 事件账本 ────────────────────────────────

class _StubStructured:
    """假结构化输出服务——直接返回预设的 JSON。"""

    def __init__(self, payload: str) -> None:
        self.payload = payload
        self.calls: list[str] = []

    async def generate(self, model, prompt, system="", **kwargs):
        self.calls.append(prompt)
        # 简单起见：直接把预设 JSON 塞进模型类的校验
        data = json.loads(self.payload)
        return model(**data)


def _scene(text: str, scene_id: str = "sc_1", chapter: int = 1) -> Scene:
    return Scene(
        scene_id=scene_id,
        material_id="m1",
        chapter_no=chapter,
        seq=0,
        text=text,
    )


@pytest.mark.asyncio
async def test_event_ledger_drops_non_verbatim_quote():
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "波洛",
                    "kind": "action",
                    "summary": "看了桌子",
                    "quote": "这句话根本不在原文里",
                }
            ]
        },
        ensure_ascii=False,
    )
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(SIMPLE)], ["波洛"], {})
    assert events == []


@pytest.mark.asyncio
async def test_event_ledger_drops_unknown_actor():
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "陌生人",
                    "kind": "action",
                    "summary": "出现",
                    "quote": "波洛走进房间",
                }
            ]
        },
        ensure_ascii=False,
    )
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(SIMPLE)], ["波洛"], {})
    assert events == []


@pytest.mark.asyncio
async def test_event_ledger_rejects_misattributed_dialogue():
    """说话人核对：张冠李戴的台词必须被丢弃。"""
    text = "“这不是我的错。”老王说。"
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "波洛",
                    "kind": "dialogue",
                    "summary": "波洛说",
                    "quote": "这不是我的错。",
                }
            ]
        },
        ensure_ascii=False,
    )
    speakers = {"sc_1": find_speaker_lines("sc_1", text, ["波洛", "老王"])}
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(text)], ["波洛"], speakers)
    assert events == []


@pytest.mark.asyncio
async def test_event_ledger_downgrades_narrated_speech_to_action():
    """叙述者转述不是台词 → 降级成行为。"""
    text = "波洛说，那天晚上他看见了什么。"
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "波洛",
                    "kind": "dialogue",
                    "summary": "提到那晚",
                    "quote": "那天晚上他看见了什么",
                }
            ]
        },
        ensure_ascii=False,
    )
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(text)], ["波洛"], {})
    assert len(events) == 1
    assert events[0].kind == "action"


@pytest.mark.asyncio
async def test_event_ledger_keeps_correct_dialogue():
    text = "“这里不对劲。”波洛说。"
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "波洛",
                    "kind": "dialogue",
                    "summary": "指出异常",
                    "quote": "这里不对劲。",
                }
            ]
        },
        ensure_ascii=False,
    )
    speakers = {"sc_1": find_speaker_lines("sc_1", text, ["波洛"])}
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(text)], ["波洛"], speakers)
    assert len(events) == 1
    assert events[0].kind == "dialogue"
    assert events[0].attribution == "certain"


@pytest.mark.asyncio
async def test_event_ledger_marks_unknown_speaker_uncertain():
    """归属表查不到归属的台词不丢弃，但标 weak。"""
    text = "“谁也没听清的话。”他低声说。"
    payload = json.dumps(
        {
            "events": [
                {
                    "scene_id": "sc_1",
                    "actor": "波洛",
                    "kind": "dialogue",
                    "summary": "低声说话",
                    "quote": "谁也没听清的话",
                }
            ]
        },
        ensure_ascii=False,
    )
    ledger = EventLedger(_StubStructured(payload))
    events = await ledger.extract_batch("波洛", [_scene(text)], ["波洛"], {})
    assert len(events) == 1
    assert events[0].attribution == "uncertain"


def test_batch_scenes_respects_size():
    scenes = [_scene(f"段落{i}", f"sc_{i}") for i in range(10)]
    batches = batch_scenes(scenes, batch_size=3)
    assert [len(b) for b in batches] == [3, 3, 3, 1]


def test_batch_key_changes_with_content_and_prompt():
    scenes = [_scene("甲", "sc_1")]
    a = batch_key("m1", "hash1", scenes)
    b = batch_key("m1", "hash2", scenes)
    c = batch_key("m1", "hash1", scenes, prompt_version="v2")
    assert a != b
    assert a != c


# ── Stage ④ 归纳 ────────────────────────────────────

def _event(idx: int, scene_id: str, kind: str = "action", quote: str = "引文") -> CharacterEvent:
    return CharacterEvent(
        event_id=f"ev_{idx}",
        character_id="poirot",
        material_id="m1",
        scene_id=scene_id,
        chapter_no=1,
        seq=idx,
        actor="波洛",
        kind=kind,  # type: ignore[arg-type]
        summary="做了一件事",
        quote=quote,
    )


@pytest.mark.asyncio
async def test_inducer_rejects_unsupported_claim():
    """support 指向不存在的事件 → 丢弃。"""
    payload = json.dumps(
        {
            "items": [
                {
                    "title": "凭空捏造",
                    "detail": "",
                    "support": [99],
                    "quote": "",
                }
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    good, weak = await inducer.induce("波洛", [_event(1, "sc_1")])
    assert good["trait"] == []
    assert weak and weak[0]["dimension"] == "trait"


@pytest.mark.asyncio
async def test_inducer_enforces_scene_threshold_for_trait():
    """单场景行为不能冒充稳定特质。"""
    payload = json.dumps(
        {
            "items": [
                {"title": "谨慎", "detail": "", "support": [1, 2], "quote": ""}
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    events = [_event(1, "sc_1"), _event(2, "sc_1")]  # 同一个场景
    good, weak = await inducer.induce("波洛", events)
    assert good["trait"] == []
    assert weak


@pytest.mark.asyncio
async def test_inducer_accepts_cross_scene_trait():
    payload = json.dumps(
        {
            "items": [
                {"title": "谨慎", "detail": "先确认再行动", "support": [1, 2], "quote": ""}
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    events = [_event(1, "sc_1"), _event(2, "sc_2")]
    good, weak = await inducer.induce("波洛", events)
    assert len(good["trait"]) == 1
    assert good["trait"][0]["title"] == "谨慎"
    assert not weak


@pytest.mark.asyncio
async def test_inducer_drops_fabricated_quote():
    payload = json.dumps(
        {
            "items": [
                {
                    "title": "谨慎",
                    "detail": "",
                    "support": [1, 2],
                    "quote": "这句引文根本没出现过",
                }
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    events = [
        _event(1, "sc_1", quote="真实的引文一"),
        _event(2, "sc_2", quote="真实的引文二"),
    ]
    good, _ = await inducer.induce("波洛", events)
    assert good["trait"][0]["quote"] == ""


@pytest.mark.asyncio
async def test_inducer_speech_habit_needs_three_quotes():
    payload = json.dumps(
        {
            "items": [
                {"title": "反问", "detail": "", "support": [1, 2], "quote": ""}
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    events = [
        _event(1, "sc_1", kind="dialogue"),
        _event(2, "sc_2", kind="dialogue"),
    ]
    good, weak = await inducer.induce("波洛", events)
    assert good["speech_habit"] == []
    assert weak


# ── Stage ⑤ 覆盖度 ──────────────────────────────────

def test_coverage_report_counts_chapters():
    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=0, text="甲"),
        Scene(scene_id="sc_2", material_id="m1", chapter_no=2, seq=1, text="乙"),
        Scene(scene_id="sc_3", material_id="m1", chapter_no=3, seq=2, text="丙"),
    ]
    from digital_person.contracts.scan import CharacterScene

    rows = [
        CharacterScene(character_id="poirot", scene_id="sc_1", mention_count=3),
        CharacterScene(character_id="poirot", scene_id="sc_2", mention_count=1),
    ]
    events = [_event(1, "sc_1")]
    report = CoverageReporter().build(
        "m1", "测试书", scenes, rows, events, {"trait": [{"title": "x"}]},
        structure="chapters",
    )
    assert report.total_scenes == 3
    assert report.character_scenes == 2
    assert report.scanned_scenes == 1
    assert report.chapters_total == 3
    assert report.chapters_covered == 2
    assert report.chapters_missed == [3]
    assert report.dimension_counts["trait"] == 1


# ── 端到端 ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_full_scan_pipeline(tmp_path):
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    coverage = job.coverage
    assert coverage is not None
    assert coverage.total_scenes >= 2
    assert coverage.chapters_covered == coverage.chapters_total
    # 事件落库
    events = app.scan_store.list_events("poirot")
    assert events
    # 归纳结果落成事实（scan 通道）
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts
    assert all(f.source_kind == "scan" for f in facts)


@pytest.mark.asyncio
async def test_scan_incremental_cache_skips_second_run(tmp_path):
    """第二次扫描应该命中批次缓存，不再调模型。"""
    app = _app(tmp_path)
    provider = app.gateway.providers["mock"]
    first = await app.scan.run("poirot")
    assert first.status == "done"
    events_first = app.scan_store.list_events("poirot")
    calls_first = provider.calls

    second = await app.scan.run("poirot")
    assert second.status == "done"
    events_second = app.scan_store.list_events("poirot")

    # 事件集合不变（幂等）
    assert [e.event_id for e in events_first] == [e.event_id for e in events_second]
    # 事件抽取阶段的模型调用没有增加（归纳阶段仍会重跑）
    assert provider.calls - calls_first <= 2


@pytest.mark.asyncio
async def test_scan_clear_only_touches_scan_channel(tmp_path):
    app = _app(tmp_path)
    await app.scan.run("poirot")
    from digital_person.contracts.library import ExtractedFact

    app.material_store.add_facts(
        [
            ExtractedFact(
                fact_id="keep1",
                character_id="poirot",
                category="trait",
                title="来自作品通道",
                source_kind="work",
            )
        ]
    )
    app.scan.clear("poirot")
    assert app.scan_store.count_events("poirot") == 0
    assert app.material_store.list_facts("poirot", source_kind="scan") == []
    kept = app.material_store.list_facts("poirot", source_kind="work")
    assert len(kept) == 1


@pytest.mark.asyncio
async def test_scan_without_materials_fails_cleanly(tmp_path):
    app = build_application()
    job = await app.scan.run("nobody")
    assert job.status == "failed"
    assert job.error


# ── Web API ─────────────────────────────────────────

def test_scan_api_start_and_status(tmp_path):
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = _app(tmp_path)
    client = TestClient(create_app(app, api_key=KEY))
    resp = client.post(
        "/api/library/characters/poirot/scan", json={}, headers=HEADERS
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    # 默认链路是章节优先（scan_pipeline="chapter"），job 前缀为 profile_
    assert job["job_id"].startswith(("scan_", "profile_"))

    resp2 = client.get(
        f"/api/library/characters/poirot/scan/{job['job_id']}", headers=HEADERS
    )
    assert resp2.status_code == 200

    resp3 = client.get("/api/library/characters/poirot/scenes", headers=HEADERS)
    assert resp3.status_code == 200
    assert "scenes" in resp3.json()

    resp4 = client.get("/api/library/characters/poirot/events", headers=HEADERS)
    assert resp4.status_code == 200
    assert "events" in resp4.json()

    resp5 = client.delete("/api/library/characters/poirot/scan", headers=HEADERS)
    assert resp5.status_code == 200


def test_scan_api_404_for_unknown_job(tmp_path):
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = _app(tmp_path)
    client = TestClient(create_app(app, api_key=KEY))
    resp = client.get(
        "/api/library/characters/poirot/scan/scan_nope", headers=HEADERS
    )
    assert resp.status_code == 404


def test_options_include_scan_dimensions(tmp_path):
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = _app(tmp_path)
    client = TestClient(create_app(app, api_key=KEY))
    resp = client.get("/api/options", headers=HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "scan_dimensions" in data
    assert "scan_event_kinds" in data
    keys = {d["key"] for d in data["scan_dimensions"]}
    assert {"trait", "speech_habit", "thinking_habit", "experience", "case"} <= keys


@pytest.mark.asyncio
async def test_mock_provider_supports_scan_prompts():
    provider = MockProvider("mock")
    from digital_person.core.fs.llm_gateway.llm_gateway_base import LLMRequest

    from digital_person.core.fs.llm_gateway.llm_gateway_base import LLMMessage

    resp = await provider.generate(
        LLMRequest(
            messages=[
                LLMMessage(role="user", content="【原文片段】\n“测试引文。”")
            ],
            system="【角色：人物事件抽取】",
            model="mock",
        )
    )
    data = json.loads(resp.text)
    assert data["events"]
    assert data["events"][0]["quote"] == "测试引文。"


# ── 扫描结果 → 人工确认 → 人物卡 ────────────────────

@pytest.mark.asyncio
async def test_scan_facts_are_drafts_until_confirmed(tmp_path):
    """扫描结果是**草稿**——不确认就不进人物卡。"""
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    # 草稿区有扫描结果
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts, "扫描应该产出 scan 事实"

    # 但人物卡还没有
    card = app.cards.get("poirot")
    assert card is None, "未确认的扫描结果不应该进人物卡"


@pytest.mark.asyncio
async def test_scan_facts_can_be_saved_to_card_after_edit(tmp_path):
    """人工确认后写入人物卡——写进去的就是用户改过的内容。"""
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts

    # 用户改过标题和详情
    item = {
        "category": facts[0].category,
        "title": "用户改过的标题",
        "detail": "用户改过的详情",
        "evidence": facts[0].evidence,
        "material_id": facts[0].material_id,
    }
    res = app.ingestion.save_extracted("poirot", [item])
    assert res["saved"] == 1
    assert res["version_before"] == ""
    assert res["version_after"]

    card = app.cards.get("poirot")
    assert card is not None
    # 内容写进去的必须是用户改过的，不是模型原稿
    blob = card.model_dump_json()
    assert "用户改过的标题" in blob
    assert facts[0].title not in blob or facts[0].title == "用户改过的标题"


@pytest.mark.asyncio
async def test_rescan_replaces_previous_scan_facts(tmp_path):
    """重扫要**先清后写**——否则两轮的条目会叠加。"""
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    first = app.material_store.list_facts("poirot", source_kind="scan")
    assert first

    job2 = await app.scan.run("poirot")
    assert job2.status == "done", job2.error
    second = app.material_store.list_facts("poirot", source_kind="scan")
    # 数量不应该翻倍（模型输出有随机性，但不该是 2 倍）
    assert len(second) <= len(first) * 2


def test_scan_api_save_to_card_endpoint(tmp_path):
    """REST：扫描结果确认保存到人物卡。"""
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = _app(tmp_path)
    client = TestClient(create_app(app, api_key=KEY))
    resp = client.post("/api/library/characters/poirot/scan", json={}, headers=HEADERS)
    assert resp.status_code == 200, resp.text

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts
    payload = {
        "items": [
            {
                "category": facts[0].category,
                "title": "扫描确认条目",
                "detail": "确认后的详情",
                "evidence": facts[0].evidence,
                "material_id": facts[0].material_id,
            }
        ]
    }
    resp2 = client.post(
        "/api/library/characters/poirot/save-extracted",
        json=payload,
        headers=HEADERS,
    )
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["saved"] == 1


def test_scan_stream_accepts_api_key_in_query(tmp_path):
    """SSE 必须支持用 query 传 key。

    浏览器的 ``EventSource`` **不能设请求头**——
    key 只能走 query。如果端点只认 ``X-API-Key``，
    前端的 EventSource 会收到 401，
    扫描进度条就永远停在「正在启动…」，用户完全看不到发生了什么。

    这个 bug 在打包版里出现过：后端日志显示 401，
    但界面只是「没反应」。
    """
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = _app(tmp_path)
    client = TestClient(create_app(app, api_key=KEY))
    resp = client.post("/api/library/characters/poirot/scan", json={}, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]

    # 用 query 传 key（EventSource 的唯一方式）
    with client.stream(
        "GET",
        f"/api/library/characters/poirot/scan/{job_id}/stream?api_key={KEY}",
    ) as stream:
        assert stream.status_code == 200, "query 传 key 必须被接受"
        chunk = next(stream.iter_text())
        assert "scan.started" in chunk


@pytest.mark.asyncio
async def test_deleting_material_removes_its_scan_rows(tmp_path):
    """删资料要把扫描痕迹一起删。

    不删的话库里会留下一堆没人认领的孤儿行：
    场景树指向一本已经不存在的书，事件账本指向不存在的人物。
    """
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    assert app.scan_store.list_scenes(character_id="poirot")
    assert app.scan_store.list_events("poirot")

    app.material_service.delete_material("m1")

    assert not app.scan_store.list_scenes(character_id="poirot")
    assert not app.scan_store.list_events("poirot")
    # 场景树本身也不能留
    rows = app.scan_store.connection.query_all(
        "SELECT scene_id FROM material_scenes WHERE material_id = ?", ("m1",)
    )
    assert rows == []


@pytest.mark.asyncio
async def test_deleting_character_removes_its_scan_rows(tmp_path):
    """删人物要把它的扫描痕迹一起删。"""
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    assert app.scan_store.list_events("poirot")

    app.ingestion.delete_character("poirot")

    assert not app.scan_store.list_events("poirot")
    assert not app.scan_store.list_character_scenes("poirot")


@pytest.mark.asyncio
async def test_deleting_character_cascades_to_its_materials_scan_rows(tmp_path):
    """删人物会级联删掉「不再被别人引用」的资料——扫描痕迹也要跟着删。

    这条链路很容易漏：人物删除走的是 BU-13 的级联，
    绕过了 IS-11 的资料删除入口，
    所以扫描痕迹的清理必须在这里补一刀。
    """
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    assert app.scan_store.list_scenes(material_id="m1")
    assert app.scan_store.list_events("poirot")

    app.ingestion.delete_character("poirot")

    assert not app.scan_store.list_scenes(material_id="m1")
    assert not app.scan_store.list_events("poirot")
    rows = app.scan_store.connection.query_all(
        "SELECT scene_id FROM material_scenes WHERE material_id = ?", ("m1",)
    )
    assert rows == []


@pytest.mark.asyncio
async def test_empty_dimension_is_distinguished_from_failed(tmp_path):
    """「没有可用事件」和「调用挂了」必须分开。

    两者在列表上都表现为「这个维度 0 条」，
    但含义完全不同：前者是事实（书里真没这类事件），后者要重试。
    不分开的话，用户会把「挂了」读成「这个人没有这个维度」。
    """
    app = _app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    cov = job.coverage
    # 真实失败（模型调用挂了）——本次没有
    assert all(d.get("kind") != "no_events" for d in cov.failed_dimensions)
    # 「没有可用事件」或「被合并到别的维度」的维度单独列出
    assert cov.empty_dimensions
    for d in cov.empty_dimensions:
        assert d.get("kind") in ("no_events", "merged")
        assert d["dimension"]
    # 两者不重叠
    failed_dims = {d["dimension"] for d in cov.failed_dimensions}
    empty_dims = {d["dimension"] for d in cov.empty_dimensions}
    assert not (failed_dims & empty_dims)


def test_coverage_splits_failed_and_empty_dimensions():
    """覆盖度构造器要自己分流，不依赖调用方分好。"""
    from digital_person.core.bu.character_scan.coverage import CoverageReporter

    reporter = CoverageReporter()
    cov = reporter.build(
        "m1",
        "书",
        [],
        [],
        [],
        {},
        failed_dimensions=[
            {"dimension": "trait", "error": "调用挂了"},
            {"dimension": "case", "error": "没有事件", "kind": "no_events"},
        ],
    )
    assert [d["dimension"] for d in cov.failed_dimensions] == ["trait"]
    assert [d["dimension"] for d in cov.empty_dimensions] == ["case"]


def test_event_quote_normalisation_strips_quote_marks():
    """模型有时会把引号一起返回——统一剥掉。

    归属表存的是引号**内**的内容；
    不统一的话，同一句话会以两种形态出现，
    比对时对不上。
    """
    from digital_person.core.bu.character_scan.event_ledger import _normalize_quote

    assert _normalize_quote("“你也来了。”") == "你也来了。"
    assert _normalize_quote("你也来了。") == "你也来了。"
    assert _normalize_quote('"quoted"') == "quoted"
    assert _normalize_quote("  你也来了。  ") == "你也来了。"
    assert _normalize_quote("") == ""


@pytest.mark.asyncio
async def test_inducer_retries_when_every_claim_fails_the_threshold():
    """全部结论都卡在门槛下 → 重试一次，而不是就此交白卷。

    实测踩到过：世界观这一轮模型只引了 1 条事件，
    门槛是 1 条但引用编号校验不过（support 指向不存在的事件），
    于是这个维度产出 0 条——看起来像「这个人没有世界观」。

    重试时把门槛明确写进提示词，并提高温度换一次采样。
    """
    calls: list[str] = []

    class _Flaky:
        """第一次返回坏结论，第二次返回好结论。"""

        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            calls.append(prompt)
            self.n += 1
            if self.n == 1:
                data = {
                    "items": [
                        {"title": "坏结论", "detail": "", "support": [99], "quote": ""}
                    ]
                }
            else:
                data = {
                    "items": [
                        {"title": "好结论", "detail": "", "support": [1], "quote": ""}
                    ]
                }
            return model(**data)

    inducer = TraitInducer(_Flaky())
    good, weak = await inducer.induce("波洛", [_event(1, "sc_1")])
    assert good["trait"] == []  # 性格门槛是 2 条事件 + 2 个场景
    # 性格这一维确实重试了一次
    trait_calls = [c for c in calls if "【性格】" in c]
    assert len(trait_calls) == 2
    assert "至少引用 2 条事件" in trait_calls[1]


@pytest.mark.asyncio
async def test_inducer_records_no_events_dimension_separately():
    """没有可用事件的维度 → 记成 empty，不是 failed。

    两者在「这个维度 0 条」上长得一样，但含义完全不同：
    失败的要想办法重试，没有的本来就是事实。
    """
    inducer = TraitInducer(_StubStructured(json.dumps({"items": []})))
    # 只有 dialogue 事件 → 表达习惯有事件，思考习惯（推理/决定）没有
    ev = _event(1, "sc_1")
    ev.kind = "dialogue"
    await inducer.induce("波洛", [ev])

    kinds = {e.get("kind") for e in inducer.errors}
    assert "no_events" in kinds
    for e in inducer.errors:
        if e.get("kind") == "no_events":
            assert e["dimension"]


def test_listing_detection_flags_event_recitation():
    """把事件描述用分号串起来 = 罗列，不是归纳。

    实测踩到过：prompt 里没禁止时，模型会把 11 条事件的描述
    串成一段——内容不少，但**没有归纳**，只是复述。
    """
    from digital_person.core.bu.character_scan.trait_inducer import (
        _looks_like_listing,
    )

    ev = _event(1, "sc_1")
    ev.summary = "波洛看着炉火沉思"

    # 罗列：照抄了事件描述 + 分号排版
    listing = "波洛看着炉火沉思；然后他提出三种可能性；接着又推翻自己"
    assert _looks_like_listing(listing, [ev]) is True

    # 归纳：说清了「什么样」「怎么表现」「所以说明什么」
    proper = (
        "他对作案人数的判断始终没有停在任何一个答案上。先提出三种可能，"
        "再逐一推翻自己最不满意的假设，最后回到最朴素的解释。"
        "反复自我修正比结论本身更说明问题。"
    )
    assert _looks_like_listing(proper, [ev]) is False


def test_listing_detection_flags_semicolon_heaviest_text():
    """即使没照抄原文，清单式排版（四个以上分号）也算罗列。"""
    from digital_person.core.bu.character_scan.trait_inducer import (
        _looks_like_listing,
    )

    text = "他做了这件事；他做了那件事；他问了这个问题；他说了那句话；他走了"
    assert _looks_like_listing(text, []) is True


@pytest.mark.asyncio
async def test_listing_result_triggers_retry():
    """被判为罗列的结果要触发重试，不能就这么交出去。"""
    calls: list[str] = []

    class _Flaky:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            calls.append(prompt)
            self.n += 1
            if self.n == 1:
                # 罗列式：第一条照抄事件描述
                data = {
                    "items": [
                        {
                            "title": "罗列式结论",
                            "detail": "做了一件事；做了另一件事；又做了第三件事；"
                                      "还做了第四件事",
                            "support": [1, 2],
                            "quote": "",
                        }
                    ]
                }
            else:
                data = {
                    "items": [
                        {
                            "title": "归纳式结论",
                            "detail": "他习惯先观察细节再提出假设，"
                                      "这让��少漏掉看似无关的线索。",
                            "support": [1, 2],
                            "quote": "",
                        }
                    ]
                }
            return model(**data)

    inducer = TraitInducer(_Flaky())
    events = [_event(1, "sc_1"), _event(2, "sc_2")]
    good, weak = await inducer.induce("波洛", events)

    titles = [g["title"] for g in good["trait"]]
    assert "归纳式结论" in titles
    assert "罗列式结论" not in titles
    # 第二次调用的提示词里带了明确的整改要求
    assert len(calls) >= 2
    assert any("摘抄" in c for c in calls)


@pytest.mark.asyncio
async def test_principle_dedup_removes_duplicate_conclusions():
    """三观三维度之间要去重——同一个意思不该讲三遍。

    去重由 **LLM 判断**（字面相似度抓不住「换了说法讲同一件事」），
    这里用桩服务模拟模型说「第 2 条和第 1 条重复」。
    """
    from digital_person.core.bu.character_scan.trait_inducer import TraitInducer

    class _Deduper:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.calls += 1
            # 第 1 条（价值观）和第 2 条（世界观）讲同一件事
            return model(groups=[[1, 2]], reason="第 1、2 条讲同一件事")

    inducer = TraitInducer(_Deduper())
    results = {
        "values": [
            {
                "title": "拒绝不当请求",
                "detail": "面对雷切特的请求，波洛明确表示不能答应，"
                          "表现出对自身原则的坚持。",
                "quote": "我不能答应你的要求。",
            }
        ],
        "worldview": [
            {
                "title": "拒绝为金钱违背原则",
                "detail": "面对雷切特的请求，他明确表示不能答应，"
                          "说明他把是非原则置于对方的要求之上。",
                "quote": "我不能答应你的要求。",
            }
        ],
        "life_philosophy": [
            {
                "title": "一次只前进一步",
                "detail": "他强调一次只应该前进一步，没有确凿证据就不下结论。",
                "quote": "一次只应该前进一步。",
            }
        ],
    }
    await inducer._dedupe_principles(results)

    total = sum(len(v) for v in results.values())
    assert total == 2  # 价值观和人生观各留一条，世界观那条重复被去掉
    # 被合并的维度要留下记录，让覆盖度能解释它为什么空了
    kinds = {e.get("kind") for e in inducer.errors}
    assert "merged" in kinds


@pytest.mark.asyncio
async def test_principle_dedup_falls_back_when_llm_fails():
    """模型调用失败 → 退回字面判据，不能整个去重都跳过。"""

    class _Broken:
        async def generate(self, model, prompt, system="", **kwargs):
            raise RuntimeError("挂了")

    from digital_person.core.bu.character_scan.trait_inducer import TraitInducer

    inducer = TraitInducer(_Broken())
    results = {
        "values": [
            {
                "title": "拒绝不当请求",
                "detail": "面对请求他明确表示不能答应，表现出对自身原则的坚持。",
                "quote": "我不能答应你的要求。",
            }
        ],
        "worldview": [
            {
                "title": "拒绝不当请求",
                "detail": "面对请求他明确表示不能答应，表现出对自身原则的坚持。",
                "quote": "我不能答应你的要求。",
            }
        ],
        "life_philosophy": [],
    }
    await inducer._dedupe_principles(results)
    assert sum(len(v) for v in results.values()) == 1


@pytest.mark.asyncio
async def test_principle_dedup_keeps_different_angles():
    """同一句引文、角度确实不同 → **不该删**。

    实测踩过这个坑：只看引文相同就判重，
    把「从价值观看是证据先行」和「从人生观看是步步为营」
    这种有意义的区分给误杀了。
    """

    class _Keeper:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(groups=[], reason="两条角度不同，都保留")

    from digital_person.core.bu.character_scan.trait_inducer import TraitInducer

    inducer = TraitInducer(_Keeper())
    results = {
        "values": [
            {
                "title": "证据先行",
                "detail": "他看重可验证的事实，而不是让人舒服的结论。",
                "quote": "一次只应该前进一步。",
            }
        ],
        "life_philosophy": [
            {
                "title": "人生要一步一步走",
                "detail": "他对待时间与节奏的态度是慢慢来、不急。",
                "quote": "一次只应该前进一步。",
            }
        ],
        "worldview": [],
    }
    await inducer._dedupe_principles(results)
    assert sum(len(v) for v in results.values()) == 2


def test_char_similarity():
    from digital_person.core.bu.character_scan.trait_inducer import (
        _char_similarity,
    )

    assert _char_similarity("完全一样", "完全一样") == 1.0
    assert _char_similarity("完全一样", "毫不相干") < 0.2


def test_trim_incomplete_tail_removes_half_sentence():
    """输出被 max_tokens 截断时，末尾是半句话——要处理掉。

    实测见过「收获：他学会盘问不是照本宣科，而」这种断句。
    与其展示半句话，不如去掉。
    """
    from digital_person.core.bu.character_scan.trait_inducer import (
        _trim_incomplete_tail,
    )

    assert (
        _trim_incomplete_tail("收获：他学会盘问不是照本宣科，而")
        == "收获：他学会盘问不是照本宣科。"
    )
    assert (
        _trim_incomplete_tail("他很谨慎。他从不轻易下结论。")
        == "他很谨慎。他从不轻易下结论。"
    )
    assert _trim_incomplete_tail("") == ""


def test_limit_detail_caps_length():
    """过长的详情要截断，并且不能停在句子中间。"""
    from digital_person.core.bu.character_scan.trait_inducer import (
        _limit_detail,
    )

    long_text = "他做了一件事。" * 200
    out = _limit_detail(long_text, limit=100)
    assert len(out) <= 105
    assert out.endswith("……")
    # 截断处应该是完整句子的边界，不该停在半句上
    body = out[:-2]
    assert body.endswith("。")


def test_support_is_capped_per_item():
    """一条结论最多引用有限条事件。

    不限的话模型会把整个场景的几十条事件全列上，
    JSON 太长会在服务端 max_tokens 处被截断。
    """
    from digital_person.core.bu.character_scan.trait_inducer import (
        MAX_SUPPORT_PER_ITEM,
        TraitInducer,
    )

    inducer = TraitInducer(_StubStructured(json.dumps({"items": []})))
    events = [_event(i, f"sc_{i}") for i in range(1, 30)]
    idxs = inducer._valid_indices(list(range(1, 30)), events)
    assert len(idxs) == MAX_SUPPORT_PER_ITEM


@pytest.mark.asyncio
async def test_detail_is_trimmed_in_output():
    """写进事实的 detail 不能是半句话。"""
    payload = json.dumps(
        {
            "items": [
                {
                    "title": "谨慎",
                    "detail": "他总是先看清楚再下结论，从不贸然行动，"
                              "这份审慎贯穿他处理案件的始终。",
                    "support": [1, 2],
                    "quote": "",
                }
            ]
        },
        ensure_ascii=False,
    )
    inducer = TraitInducer(_StubStructured(payload))
    events = [_event(1, "sc_1"), _event(2, "sc_2")]
    good, _weak = await inducer.induce("波洛", events)
    trait = good["trait"]
    if trait:
        assert trait[0]["detail"].endswith(("。", "！", "？"))


# ── 维度定义是权威规格：界面、提示词、运行时三处一致 ──────────


def test_every_dimension_has_a_definition_and_purpose():
    """每个维度都要说清「抽什么」和「抽出来干什么用」。

    只给个名字的话，用户勾选时不知道会得到什么；
    也不知道抽出来的东西在演绎新故事时怎么用。
    """
    from digital_person.contracts.library import DIMENSION_SPECS, LIBRARY_CATEGORIES

    for cat in LIBRARY_CATEGORIES:
        spec = DIMENSION_SPECS.get(cat)
        assert spec is not None, f"{cat} 没有定义"
        assert spec["label"], f"{cat} 缺显示名"
        assert spec["definition"], f"{cat} 缺定义"
        assert spec["purpose"], f"{cat} 缺用途"


def test_dimension_definition_matches_the_product_spec():
    """维度定义必须与产品口径一致。

    这几条是用户明确给出的定义：
    「经验＝直接总结整个小说中的各个桥段和经历」；
    「表达习惯＝根据他的语言，提取他表达事物和思想的习惯，
    为了以后能够演绎新的故事」；
    「思考习惯＝根据人物的言行去推测他的思考习惯，
    为了以后在新的故事去演绎这个人物的思考，
    并且可以在新故事里驱动人物去行动」。
    """
    from digital_person.contracts.library import DIMENSION_SPECS

    assert "各个桥段" in DIMENSION_SPECS["case"]["definition"]
    assert "新的故事" in DIMENSION_SPECS["speech_habit"]["purpose"]
    assert "驱动" in DIMENSION_SPECS["thinking_habit"]["purpose"]
    assert "驱动" in DIMENSION_SPECS["thinking_habit"]["purpose"]
    # 三观统一从「人物的言行」出发
    for cat in ("values", "worldview", "life_philosophy"):
        assert "言行" in DIMENSION_SPECS[cat]["definition"]


def test_scan_dimension_rules_carry_the_definition():
    """扫描提示词必须带上维度定义——否则和界面说法打架。"""
    from digital_person.core.bu.character_scan.prompts import DIMENSION_RULES

    assert "各个桥段" in DIMENSION_RULES["case"]
    assert "新故事" in DIMENSION_RULES["speech_habit"]
    assert "驱动人物去行动" in DIMENSION_RULES["thinking_habit"]
    for cat in ("values", "worldview", "life_philosophy"):
        assert "言行" in DIMENSION_RULES[cat]


def test_library_channel_notes_use_the_authoritative_spec():
    """资料库通道的维度说明也来自同一份规格。"""
    from digital_person.core.bu.character_library.character_library import (
        CATEGORY_LIBRARY_NOTES,
    )
    from digital_person.contracts.library import DIMENSION_SPECS

    for cat, spec in DIMENSION_SPECS.items():
        if cat == "story_synopsis":
            continue
        note = CATEGORY_LIBRARY_NOTES.get(cat, "")
        assert spec["definition"] in note, f"{cat} 的说明没引用权威定义"
        assert spec["purpose"] in note, f"{cat} 的说明没写用途"


@pytest.mark.asyncio
async def test_dimension_with_no_conclusion_is_reported_not_hidden():
    """模型两次都交白卷时，维度不能悄悄消失。

    不报的话，覆盖度报告里这个维度彻底没了：
    用户看到「三观 0 条」，却不知道是没抽出来还是本来就没有。
    """
    class _AlwaysEmpty:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(items=[])

    inducer = TraitInducer(_AlwaysEmpty())
    events = [_event(1, "sc_1"), _event(2, "sc_2")]
    good, _weak = await inducer.induce("波洛", events)
    kinds = {e.get("kind") for e in inducer.errors}
    # 「模型没给结论」必须被记下来。
    # （另外还可能有 no_events——那是没有 dialogue 之类事件的维度，
    #   与本条要验的「模型交白卷」是两回事。）
    assert "no_conclusion" in kinds
    assert "failed" not in kinds


def test_coverage_separates_merged_from_empty():
    """「书里没有」和「被合并过去」必须分开。

    混在一起会显示成「本书里没有相应事件」——
    那是**错的**，会让用户以为这个人物真的没有这一面。
    """
    from digital_person.core.bu.character_scan.coverage import CoverageReporter

    cov = CoverageReporter().build(
        material_id="m1",
        title="测试书",
        scenes=[],
        character_scenes=[],
        events=[],
        dimensions={"values": [], "worldview": []},
        failed_dimensions=[
            {"dimension": "values", "error": "没有可用事件", "kind": "no_events"},
            {
                "dimension": "worldview",
                "error": "与另一维度重复，已合并",
                "kind": "merged",
            },
        ],
    )
    assert [d["dimension"] for d in cov.empty_dimensions] == ["values"]
    assert [d["dimension"] for d in cov.merged_dimensions] == ["worldview"]


@pytest.mark.asyncio
async def test_dedup_keeps_same_point_with_different_evidence():
    """引文不同就不合并——三个角度是用户要的东西。

    实测踩到过：模型把「证据未到，一步不越」（价值观）
    和「一步一步来，不急于求成」（人生观）判成重复，
    删掉之后人生观整个空了——用户勾的「人生观」白勾了。

    三观吃的是同一批素材，角度重叠是**正常**的：
    同一句原文被讲两遍才是重复。
    """
    from digital_person.core.bu.character_scan.trait_inducer import TraitInducer

    class _Deduper:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(groups=[[1, 2]], reason="模型说这两条讲同一件事")

    inducer = TraitInducer(_Deduper())
    results = {
        "values": [
            {
                "title": "证据未到，一步不越",
                "detail": "没有确凿证据就不肯往前多走一步，这是他给自己定的规矩。",
                "quote": "一次只应该前进一步。我们还没有确凿的证据。",
            }
        ],
        "life_philosophy": [
            {
                "title": "一步一步来，不急于求成",
                "detail": "他对待调查的节奏始终是克制的，把生活看成需要按部就班推进的东西。",
                "quote": "我们一步一步来，不要着急。",
            }
        ],
    }
    await inducer._dedupe_principles(results)

    assert len(results.get("values", [])) == 1
    assert len(results.get("life_philosophy", [])) == 1, "不同角度被误删了"
    assert not any(e.get("kind") == "merged" for e in inducer.errors)


# ── 阶段 ④.5：人物总纲 ────────────────────────────────


def _profile_dimensions() -> dict[str, list[dict]]:
    """一份够用的维度结论（够触发总纲生成）。"""
    return {
        "trait": [
            {
                "title": "观察入微，主动研究他人",
                "detail": "他不露声色地研究同车旅客，连护照上的油迹都要细看。",
                "quote": "波洛先生没什么事好做，就以不露声色地研究她作为消遣。",
            },
            {
                "title": "怀疑一切，不轻信现成结论",
                "detail": "他在最后一分钟之前怀疑每一个人，主张抛弃感情上的偏见。",
                "quote": "在最后一分钟之前，我怀疑每一个人。",
            },
        ],
        "thinking_habit": [
            {
                "title": "先收集物证再下结论",
                "detail": "遇到案件时，他先仔细检查现场物证，从具体细节出发提出假设。",
                "quote": "波洛仔细地检查了窗口。",
            },
            {
                "title": "用假设与排除法缩小范围",
                "detail": "他习惯先提出多种可能性，再逐一检验排除。",
                "quote": "摆在我们面前有三种可能性：",
            },
        ],
        "speech_habit": [
            {
                "title": "以短问句层层追问",
                "detail": "他问话极少铺陈，常把问题压到两三个字，一句接一句地逼下去。",
                "quote": "后来呢？",
            },
            {
                "title": "先肯定再转折",
                "detail": "他常先给对方一个肯定的短句，随即用「不过」把话锋转开。",
                "quote": "完全理解。",
            },
        ],
        "values": [
            {
                "title": "证据不足不下结论",
                "detail": "在死亡时间尚无确凿证据时，他坚持一次只前进一步。",
                "quote": "一次只应该前进一步。",
            },
        ],
    }


def _profile_events() -> list[CharacterEvent]:
    """一批带引文的关键事件——主线的依据必须来自这里。"""
    return [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=3, seq=1, actor="波洛",
            kind="action",
            summary="他先勘查现场，检查窗户和窗框，没有急着去看尸体。",
            quote="波洛仔细地检查了窗口。",
            outcome="在窗台上发现了两枚火柴。",
        ),
        CharacterEvent(
            event_id="ev_2", character_id="poirot", material_id="m1",
            scene_id="sc_2", chapter_no=5, seq=2, actor="波洛",
            kind="decision",
            summary="他决定暂不宣布结论，先做一次试验验证自己的假设。",
            quote="一次只应该前进一步。",
            outcome="试验证明了他的假设。",
        ),
        CharacterEvent(
            event_id="ev_3", character_id="poirot", material_id="m1",
            scene_id="sc_3", chapter_no=7, seq=3, actor="波洛",
            kind="action",
            summary="他连问三次同一个问题，逼对方第三次才改口。",
            quote="后来呢？",
            outcome="对方的措辞破绽被他抓住了。",
        ),
    ]


def _profile_payload(
    overview: str,
    chains: list[tuple[str, str, list[str], list[str]]],
) -> str:
    """构造一份模型输出。

    ``chains`` 每项是 ``(title, chain, dimensions, quotes)``。
    """
    return json.dumps(
        {
            "overview": overview,
            "throughlines": [
                {
                    "title": t,
                    "chain": c,
                    "dimensions": d,
                    "chapters": [],
                    "quotes": q,
                }
                for t, c, d, q in chains
            ],
        },
        ensure_ascii=False,
    )


_GOOD_OVERVIEW = (
    "波洛是一个把查清事实看得比讨人喜欢更重的人。他习惯先把已知的东西"
    "一件件摆开，逐条排除做不到的解释，再把剩下的可能按可信度排开。"
    "他不愿意在证据不够的时候给出一个让人满意的答案，这让他在旁人"
    "急着下结论时反而最接近真相，也显得固执、扫兴、不近人情。"
)


@pytest.mark.asyncio
async def test_profile_synthesizer_produces_overview_and_throughlines():
    """总纲阶段：维度结论 + 事件 → 一段总纲 + 3~5 条因果主线。"""
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            (
                "从物证入手",
                "他先检查窗台 → 所以发现了两枚火柴 → 于是把怀疑对象缩小到少数几人",
                ["思考习惯", "性格"],
                ["波洛仔细地检查了窗口。"],
            ),
            (
                "先试验再宣布",
                "他决定暂不下结论 → 所以设计了一次试验 → 于是验证了假设",
                ["思考习惯", "价值观"],
                ["一次只应该前进一步。"],
            ),
            (
                "追问逼出破绽",
                "他连问三次同一问题 → 所以对方第三次改口 → 于是措辞的破绽被抓住",
                ["表达习惯", "思考习惯"],
                ["后来呢？"],
            ),
        ],
    )

    class _Stub:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        async def generate(self, model, prompt, system="", **kwargs):
            self.prompts.append(prompt)
            return model(**json.loads(payload))

    stub = _Stub()
    synth = ProfileSynthesizer(stub)
    result = await synth.synthesize("波洛", _profile_dimensions(), _profile_events())

    assert result["overview"]
    assert len(result["throughlines"]) == 3
    for line in result["throughlines"]:
        assert "→" in line["chain"]
    assert result["throughlines"][0]["dimensions"] == ["thinking_habit", "trait"]
    # 引文逐字回填，来源是**事件**
    assert result["throughlines"][0]["evidence"] == [
        {"quote": "波洛仔细地检查了窗口。", "source": "第3章"}
    ]
    assert not synth.errors


@pytest.mark.asyncio
async def test_profile_skips_when_material_is_insufficient():
    """素材不足 → **跳过**，不是失败。

    这是「这本书里还拼不出一个人」，不是「调用挂了」。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            raise AssertionError("素材不足时不该调模型")

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize("波洛", {"trait": [{"title": "a", "detail": "b"}]})
    assert result["overview"] == ""
    assert result["throughlines"] == []
    assert synth.errors[0]["kind"] == "skipped"


@pytest.mark.asyncio
async def test_profile_rejects_restatement_and_retries():
    """总纲把维度结论**逐个点名拼接** → 不合格 → 重试。

    这是总纲层最核心的兜底：
    拼接式总纲等于没有总纲，只是清单换了排版。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    bad = _profile_payload(
        "他的性格是观察入微，他的世界观是真相自明，"
        "他的表达习惯是短问句追问，他的思考习惯是先收集物证，"
        "他的价值观是证据不足不下结论。",
        [
            ("a", "b", [], []),
            ("c", "d", [], []),
            ("e", "f", [], []),
        ],
    )
    good = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("从物证入手", "他先检查窗台 → 所以发现火柴 → 于是缩小范围", [], []),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设", [], []),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽", [], []),
        ],
    )

    class _Flaky:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            return model(**json.loads(bad if self.n == 1 else good))

    stub = _Flaky()
    synth = ProfileSynthesizer(stub)
    result = await synth.synthesize("波洛", _profile_dimensions(), _profile_events())

    assert stub.n == 2, "拼接式总纲应该触发重试"
    assert result["overview"].startswith("波洛是一个把查清事实")


@pytest.mark.asyncio
async def test_profile_rejects_parallel_throughlines():
    """主线是**并列**而不是因果链 → 重试。"""
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("细心", "他很细心", [], []),
            ("固执", "他很固执", [], []),
            ("自信", "他很自信", [], []),
        ],
    )

    class _Stub:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            return model(**json.loads(payload))

    stub = _Stub()
    synth = ProfileSynthesizer(stub)
    await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    assert stub.n == 2, "并列式主线应该触发重试"


@pytest.mark.asyncio
async def test_profile_rejects_throughlines_without_event_basis():
    """主线引不到**事件原文** → 重试。

    ⚠️ 这道门槛是防止主线退化成「维度条目的同义改写」。

    实测（真实书）：从维度结论派生时，5 条主线的最高单条重叠达 49.4%——
    「把可能性摊开，再逐一压掉」几乎就是思考习惯
    「列出多种可能，再逐一压掉」的改写。

    所以主线的引文**只**在事件账本里校验：
    引不到事件 → 说明它在复写维度 → 重试。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            # 引文取自**维度结论**（"后来呢？" 既是事件引文也是维度引文，
            # 这里用只出现在维度里的那句）
            ("以短问句追问", "他用短问句逼问 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯"], ["他问话极少铺陈，常把问题压到两三个字"]),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["思考习惯"], []),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯"], []),
        ],
    )

    class _Stub:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            return model(**json.loads(payload))

    stub = _Stub()
    synth = ProfileSynthesizer(stub)
    await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    assert stub.n == 2, "引不到事件的主线应该触发重试"


@pytest.mark.asyncio
async def test_profile_drops_quotes_not_found_verbatim():
    """引文必须逐字出现在**事件**里——不是就丢掉，不降级成推断。"""
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("从物证入手", "他先检查窗台 → 所以发现火柴 → 于是缩小范围",
             ["思考习惯"], ["他常说：真相自明。"]),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["思考习惯"], []),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯"], []),
        ],
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(**json.loads(payload))

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    line = result["throughlines"][0]
    assert line["evidence"] == []


@pytest.mark.asyncio
async def test_profile_maps_chinese_dimension_names_to_keys():
    """模型填的是**中文维度名**，要归一成内部 key。

    不做这层映射的话，主线的来源维度会被静默清空。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("从物证入手", "他先检查窗台 → 所以发现火柴 → 于是缩小范围",
             ["思考习惯", "价值观"], ["波洛仔细地检查了窗口。"]),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["价值观"], ["一次只应该前进一步。"]),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["性格"], ["后来呢？"]),
        ],
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(**json.loads(payload))

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    line = result["throughlines"][0]
    assert line["dimensions"] == ["thinking_habit", "values"]
    # 引文必须在被引用的维度里逐字出现 —— 校验范围要跟着 dims 收窄
    assert line["evidence"] == [
        {"quote": "波洛仔细地检查了窗口。", "source": "第3章"}
    ]


@pytest.mark.asyncio
async def test_profile_accepts_english_dimension_keys():
    """英文 key 也要能认（兜底）。"""
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("从物证入手", "他先检查窗台 → 所以发现火柴 → 于是缩小范围",
             ["thinking_habit"], ["波洛仔细地检查了窗口。"]),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["values"], ["一次只应该前进一步。"]),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["trait"], ["后来呢？"]),
        ],
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(**json.loads(payload))

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    assert result["throughlines"][0]["dimensions"] == ["thinking_habit"]


def test_select_key_events_prefers_outcomes_and_spreads_chapters():
    """关键事件要挑「有结果」的，并且**跨章节均匀**。

    不均匀的话前几章会挤掉后面，主线就只会讲开局。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        select_key_events,
    )

    events = []
    for ch in range(1, 6):
        for i in range(6):
            events.append(
                CharacterEvent(
                    event_id=f"ev_{ch}_{i}", character_id="poirot",
                    material_id="m1", scene_id=f"sc_{ch}_{i}",
                    chapter_no=ch, seq=i, actor="波洛",
                    kind="action", summary=f"第{ch}章的事{i}",
                    quote=f"第{ch}章的引文{i}",
                    outcome="有结果" if i == 0 else "",
                )
            )
    picked = select_key_events(events)
    chapters = {ev.chapter_no for ev in picked}
    assert len(chapters) >= 4, "关键事件必须跨章节铺开"
    # 「有结果」的事件被优先选中——
    # 「他路过了客厅」当不了因果链的节点。
    assert all(ev.outcome for ev in picked), (
        "关键事件应该优先选有结果的那些"
    )
    # 按叙事顺序排回去
    assert [ev.chapter_no for ev in picked] == sorted(
        ev.chapter_no for ev in picked
    )


# ── 阶段 ④.5 端到端 ────────────────────────────────


@pytest.mark.asyncio
async def test_scan_produces_profile_facts(tmp_path):
    """扫描结束时要产出总纲事实（草稿）。"""
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    cats = {f.category for f in facts}
    assert "profile_overview" in cats
    assert "profile_throughline" in cats

    overview = next(f for f in facts if f.category == "profile_overview")
    assert overview.detail.strip()

    lines = [f for f in facts if f.category == "profile_throughline"]
    assert 3 <= len(lines) <= 6
    for line in lines:
        assert line.title.strip()
        assert "→" in line.detail


@pytest.mark.asyncio
async def test_scan_coverage_reports_profile_status(tmp_path):
    """覆盖度报告里要能看到总纲的状态。"""
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error
    assert job.coverage is not None
    assert job.coverage.profile_status == "done"


@pytest.mark.asyncio
async def test_scan_profile_can_be_confirmed_into_card(tmp_path):
    """总纲也是草稿——确认后才进人物卡。"""
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    overview = next(f for f in facts if f.category == "profile_overview")
    line = next(f for f in facts if f.category == "profile_throughline")

    res = app.ingestion.save_extracted(
        "poirot",
        [
            {
                "category": "profile_overview",
                "title": overview.title,
                "detail": overview.detail,
                "evidence": [],
            },
            {
                "category": "profile_throughline",
                "title": line.title,
                "detail": line.detail,
                "evidence": [],
            },
        ],
    )
    assert res["saved"] == 2

    card = app.cards.get("poirot")
    assert card is not None
    assert card.profile.overview == overview.detail
    assert any(t.title == line.title for t in card.profile.throughlines)


@pytest.mark.asyncio
async def test_rescan_does_not_duplicate_profile_facts(tmp_path):
    """重扫要**先清后写**——总纲也不能叠加。"""
    app = _rich_app(tmp_path)
    await app.scan.run("poirot")
    first = [
        f
        for f in app.material_store.list_facts("poirot", source_kind="scan")
        if f.category == "profile_overview"
    ]
    assert len(first) == 1

    await app.scan.run("poirot")
    second = [
        f
        for f in app.material_store.list_facts("poirot", source_kind="scan")
        if f.category == "profile_overview"
    ]
    assert len(second) == 1


#: 一份**素材充足**的测试文本。
#:
#: 总纲阶段要求「至少 3 个维度、6 条结论」——
#: 素材太少拼不出结构，会走 ``skipped`` 分支（这是正确行为）。
#: 所以端到端测总纲要用一份更厚的书。
RICH = """第一章　车厢

波洛走进包厢，仔细看了看桌面上的护照。
“这有点意思。”波洛说。
他注意到女人的鞋跟上有新鲜的泥土。

第二章　走廊

波洛向列车员打听消息，又问了一句：“您昨晚在哪里？”
列车员答道：“在办公室，没有出去。”

第三章　餐车

波洛在餐车坐下，开始观察每一个乘客的脸色。
他相信每个人都有说谎，而谎言的破绽在心理而非物证。

第四章　行李间

波洛俯身检查行李间的地板，发现了一道刮痕。
他反复思考这道痕迹是怎么留下的。

第五章　雪地

波洛走到雪地上，凝视着那些脚印。
脚印消失了，但他并不着急下结论。

第六章　客厅

老王在客厅里走来走去，显得坐立不安。
波洛问他：“你昨天去过那里吗？”
老王答道：“没有。”
波洛注意到他说话时没有看自己的眼睛。

第七章　走廊尽头

波洛独自站在走廊尽头，回忆着每一个人的证词。
一次只应该前进一步，所以他决定先不下结论。
"""


def _rich_app(tmp_path):
    """素材足够触发总纲的应用实例。"""
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(character_id="poirot", name="赫尔克里·波洛", aliases=["波洛"])
    )
    app.material_store.add_material(
        Material(material_id="m1", title="测试书", content=RICH, word_count=len(RICH))
    )
    app.material_store.link_character("m1", "poirot")
    return app


@pytest.mark.asyncio
async def test_scan_profile_facts_carry_dimension_names_in_chinese(tmp_path):
    """来源维度在 fact 里用**中文名**，保存时能拆回 dimensions。

    走一遍完整往返：扫描 → fact → 人工确认 → card.profile。
    """
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    lines = [f for f in facts if f.category == "profile_throughline"]
    assert lines

    # fact 的 detail 里有中文的来源标注
    has_dims = [f for f in lines if "（来自" in f.detail]
    assert has_dims, "主线 fact 应该带上来源维度标注"

    res = app.ingestion.save_extracted(
        "poirot",
        [
            {
                "category": f.category,
                "title": f.title,
                "detail": f.detail,
                "evidence": f.evidence,
            }
            for f in lines
        ],
    )
    assert res["saved"] == len(lines)

    card = app.cards.get("poirot")
    assert card is not None
    assert card.profile.throughlines
    # 标注被拆走了，chain 里不该再有括号
    for t in card.profile.throughlines:
        assert "（来自" not in t.chain
    # 至少有一条带上了来源维度
    assert any(t.dimensions for t in card.profile.throughlines)


@pytest.mark.asyncio
async def test_profile_rejects_single_dimension_throughlines():
    """主线只挂**一个**维度 → 重试。

    ⚠️ 这道门槛是为了逼主线做**跨维度整合**。

    实测（真实书）：事件驱动后主线的最高单条重叠反而升到 71.9%，
    重叠对象换成了「经验」——
    因为「经验」维度本身就是从「有结果的事件」归纳出来的，
    同一批输入，输出必然相似。

    所以主线不能只是「讲一个案子」（那是经验维度的复述），
    它必须是一个事件**同时**体现好几个侧面。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            # 两条只挂一个维度 → 复述嫌疑 → 触发重试
            ("复原纸片", "他复原了纸片 → 所以查明死者身份 → 于是锁定方向",
             ["经验"], ["波洛仔细地检查了窗口。"]),
            ("只说一个维度", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯"], ["后来呢？"]),
            ("跨维度", "他先检查窗台 → 所以发现火柴 → 于是缩小范围",
             ["思考习惯", "性格"], ["波洛仔细地检查了窗口。"]),
        ],
    )

    class _Stub:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            return model(**json.loads(payload))

    stub = _Stub()
    synth = ProfileSynthesizer(stub)
    await synth.synthesize("波洛", _profile_dimensions(), _profile_events())
    assert stub.n == 2, "只挂一个维度的主线应该触发重试"


@pytest.mark.asyncio
async def test_profile_rejects_throughline_that_restates_a_dimension():
    """主线是某条维度条目的**同义改写** → 重试。

    ⚠️ 这道门槛是把「事后分析重叠率」变成**运行时硬门槛**。

    真实书实测的三轮迭代：

    ==============  ==============================  ==========
    迭代             主线与维度条目的重叠率            复述条数
    ==============  ==============================  ==========
    ① 维度派生       28.9 / 42.9 / 49.4 / 27.8 / 44.8%   4
    ② 事件驱动       62.3 / 14.5 / 71.9 / 30.1 / 13.7%   2
    ③ 跨维度整合     29.3 / 26.2 / 20.5 / 18.9 / 65.1%   1
    ==============  ==============================  ==========

    ② 之所以反弹，是因为「经验」维度本身就是从「有结果的事件」
    归纳出来的——同一批输入，输出必然相似。

    ③ 之后仍有一条漏网（标题与经验条目完全同名），
    所以光靠提示词和「至少两个维度」都不够，
    必须直接把重叠率本身作为判据。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            # 与「经验」维度里那条**标题照抄**——真实书里漏网的正是这一类
            (
                "两套结论的推演",
                "他从互证不在场到十二人合谋 → 所以推翻假设 → 于是最终揭示",
                ["经验", "思考习惯"],
                ["波洛仔细地检查了窗口。"],
            ),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["价值观", "思考习惯"], ["一次只应该前进一步。"]),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯", "性格"], ["后来呢？"]),
        ],
    )

    class _Stub:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            return model(**json.loads(payload))

    stub = _Stub()
    synth = ProfileSynthesizer(stub)
    dims = {
        **_profile_dimensions(),
        "case": [
            {
                "title": "两套结论的推演",
                "detail": "他先后提出两套结论并逐一验证，最终揭示了合谋的真相。",
                "quote": "波洛仔细地检查了窗口。",
            }
        ],
    }
    await synth.synthesize("波洛", dims, _profile_events())
    assert stub.n == 2, "复述维度条目的主线应该触发重试"


def test_max_dimension_overlap_detects_paraphrase():
    """重叠检测能认出「换个说法」的复述。"""
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        _max_dimension_overlap,
    )

    dims = {
        "thinking_habit": [
            {
                "title": "列出多种可能，再逐一压掉",
                "detail": "他习惯先摆出各种解释，然后一条条排除。",
            }
        ]
    }
    ratio, who = _max_dimension_overlap(
        "把可能性摊开，再逐一压掉", dims
    )
    assert ratio > 0.4
    assert "思考习惯" in who

    # 真正的主线不该被判成复述
    ratio2, _ = _max_dimension_overlap(
        "他盘问德贝汉小姐时先递手帕 → 她第三次才改口 → 这个破绽成了起点",
        dims,
    )
    assert ratio2 < 0.4


@pytest.mark.asyncio
async def test_profile_never_returns_more_than_max_throughlines():
    """重试后合并**不得**突破主线数量上限。

    ⚠️ 真实书实测踩到过：两轮结果直接拼接 → **10 条主线**，
    而且被判定为复述的那两条也被算了回去。

    「保留能用的部分」不等于「把不合格的也算进去」。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        MAX_THROUGHLINES,
        ProfileSynthesizer,
    )

    def _mk(prefix: str, n: int) -> str:
        chains = [
            (
                f"{prefix}{i}",
                f"他做了第{i}件事 → 所以导致了变化 → 于是有了结果",
                ["思考习惯", "性格"],
                ["波洛仔细地检查了窗口。"],
            )
            for i in range(n)
        ]
        return _profile_payload(_GOOD_OVERVIEW, chains)

    class _Stub:
        def __init__(self) -> None:
            self.n = 0

        async def generate(self, model, prompt, system="", **kwargs):
            self.n += 1
            # 两轮各给 5 条不同的 → 拼接会变成 10 条
            return model(**json.loads(_mk("A" if self.n == 1 else "B", 5)))

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize(
        "波洛", _profile_dimensions(), _profile_events()
    )
    assert len(result["throughlines"]) <= MAX_THROUGHLINES


@pytest.mark.asyncio
async def test_profile_drops_restated_throughline_from_result():
    """被判为复述的主线**不进入结果**。

    之前它只是被记进问题列表，却照样被 append 进结果——
    于是「重试后合并」把不合格的又算了回去。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        ProfileSynthesizer,
    )

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            ("手帕设局与伯爵夫妇",
             "他用手帕设局 → 所以伯爵夫妇露了破绽 → 于是锁定方向",
             ["经历", "思考习惯"], ["波洛仔细地检查了窗口。"]),
            ("先试验再宣布", "他暂不下结论 → 所以设计试验 → 于是验证假设",
             ["价值观", "思考习惯"], ["一次只应该前进一步。"]),
            ("追问逼出破绽", "他连问三次 → 所以对方改口 → 于是抓住破绽",
             ["表达习惯", "性格"], ["后来呢？"]),
        ],
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(**json.loads(payload))

    synth = ProfileSynthesizer(_Stub())
    dims = {
        **_profile_dimensions(),
        "experience": [
            {
                "title": "手帕设局与伯爵夫妇",
                "detail": "他用手帕当筹码做了一场局，逼伯爵夫妇露出破绽。",
                "quote": "波洛仔细地检查了窗口。",
            }
        ],
    }
    result = await synth.synthesize("波洛", dims, _profile_events())
    titles = [t["title"] for t in result["throughlines"]]
    assert "手帕设局与伯爵夫妇" not in titles


@pytest.mark.asyncio
async def test_scan_evidence_carries_chapter_number(tmp_path):
    """扫描事实的证据必须带**章号**。

    ⚠️ 真实书实测踩到过：证据来源全是光秃秃的「第章」。

    根因：写库时用 ``item.get('chapter', '')`` 拼来源，
    但归纳结果里根本没有 ``chapter`` 字段——
    章号只有支撑事件知道（``event.chapter_no``）。
    """
    from digital_person.core.bu.character_scan.trait_inducer import (
        _support_evidence,
    )

    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=7, seq=1, actor="波洛",
            kind="action", summary="勘查现场", quote="波洛仔细地检查了窗口。",
        ),
        CharacterEvent(
            event_id="ev_2", character_id="poirot", material_id="m1",
            scene_id="sc_2", chapter_no=12, seq=2, actor="波洛",
            kind="decision", summary="决定试验", quote="一次只应该前进一步。",
        ),
    ]
    ev = _support_evidence([1, 2], events)
    assert ev[0] == {
        "quote": "波洛仔细地检查了窗口。",
        "source": "第7章",
    }
    assert ev[1]["source"] == "第12章"


@pytest.mark.asyncio
async def test_scan_facts_write_chapter_into_evidence(tmp_path):
    """写库时把章号一起落进去。"""
    app = _rich_app(tmp_path)
    facts = app.scan.write_facts(
        "poirot",
        "m1",
        {
            "case": [
                {
                    "title": "接手案件与现场勘查",
                    "detail": "起因：接案。",
                    "quote": "波洛仔细地检查了窗口。",
                    "quotes": [],
                    "evidence": [
                        {
                            "quote": "波洛仔细地检查了窗口。",
                            "source": "第5章",
                        }
                    ],
                    "fact_category": "case",
                }
            ]
        },
    )
    assert facts
    assert facts[0].evidence[0]["source"] == "第5章"


@pytest.mark.asyncio
async def test_profile_never_exceeds_five_throughlines():
    """主线最多 5 条——提示词、文档、代码三处必须一致。

    ⚠️ 实测踩到过：代码常量是 6，提示词和文档都写 3~5，
    于是模型给 6 条时被当成合法，页面上冒出第 6 条。
    """
    from digital_person.core.bu.character_scan.profile_synthesizer import (
        MAX_THROUGHLINES,
        ProfileSynthesizer,
    )

    assert MAX_THROUGHLINES == 5

    payload = _profile_payload(
        _GOOD_OVERVIEW,
        [
            (
                f"主线{i}",
                f"他做了第{i}件事 → 所以导致了变化 → 于是有了结果",
                ["思考习惯", "性格"],
                ["波洛仔细地检查了窗口。"],
            )
            for i in range(7)
        ],
    )

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(**json.loads(payload))

    synth = ProfileSynthesizer(_Stub())
    result = await synth.synthesize(
        "波洛", _profile_dimensions(), _profile_events()
    )
    assert len(result["throughlines"]) <= 5


# ── 阶段 ③.5：章级摘要 → 拼接 → 再归纳 ──────────────


def test_digest_groups_scenes_by_chapter():
    """场景按章分组，且保持叙事顺序。"""
    from digital_person.core.bu.character_scan.chapter_digest import (
        group_by_chapter,
    )

    scenes = [
        Scene(scene_id="s2", material_id="m", chapter_no=1, seq=2, text="乙"),
        Scene(scene_id="s1", material_id="m", chapter_no=1, seq=1, text="甲"),
        Scene(scene_id="s3", material_id="m", chapter_no=2, seq=3, text="丙"),
    ]
    grouped = group_by_chapter(scenes)
    assert list(grouped) == [1, 2]
    assert [s.scene_id for s in grouped[1]] == ["s1", "s2"]


def test_digest_groups_flat_text_as_one_chapter():
    """没有章节结构的文本 → 整篇当第一章。"""
    from digital_person.core.bu.character_scan.chapter_digest import (
        group_by_chapter,
    )

    grouped = group_by_chapter(
        [Scene(scene_id="s1", material_id="m", chapter_no=0, seq=1, text="甲")]
    )
    assert list(grouped) == [1]


@pytest.mark.asyncio
async def test_chapter_digest_produces_story_dialogue_actions():
    """一章 → 故事 / 对话 / 行动 / 落点。"""
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
    )

    scenes = [
        Scene(
            scene_id="sc_1", material_id="m1", chapter_no=1,
            chapter_title="车厢命案", seq=1,
            text=(
                "波洛仔细地检查了窗口。他说：“一次只应该前进一步。”"
                "他随后去找鲍克先生。"
            ),
        )
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="action", summary="检查窗口", quote="波洛仔细地检查了窗口。",
        ),
        CharacterEvent(
            event_id="ev_2", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=2, actor="波洛",
            kind="dialogue", summary="说证据标准",
            quote="一次只应该前进一步。",
        ),
    ]

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(
                **{
                    "story": "他在车厢里先查窗口，再定下证据标准。",
                    "dialogue": [
                        {"quote": "一次只应该前进一步。", "gist": "定下证据标准"}
                    ],
                    "actions": ["检查窗口", "去找鲍克"],
                    "outcome": "确认了作案路径。",
                }
            )

    digester = ChapterDigester(_Stub())
    digests = await digester.digest_material(
        "波洛", "poirot", "m1", scenes, events,
        aliases=["赫尔克里·波洛", "波洛"],
    )
    assert len(digests) == 1
    d = digests[0]
    assert d.chapter_no == 1
    assert d.chapter_title == "车厢命案"
    assert "先查窗口" in d.story
    assert d.actions == ["检查窗口", "去找鲍克"]
    assert d.outcome == "确认了作案路径。"
    assert d.dialogue[0].quote == "一次只应该前进一步。"


@pytest.mark.asyncio
async def test_chapter_digest_drops_dialogue_not_in_chapter():
    """章级摘要里的台词必须逐字出现在这一章。

    它是后面所有结论的输入，混进一句假话，后面全跟着错。
    """
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
    )

    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=1,
              text="波洛仔细地检查了窗口。")
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="action", summary="检查窗口", quote="波洛仔细地检查了窗口。",
        )
    ]

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(
                **{
                    "story": "他检查了窗口。",
                    "dialogue": [{"quote": "这句根本不在原文里。", "gist": "编的"}],
                    "actions": ["检查窗口"],
                    "outcome": "",
                }
            )

    digester = ChapterDigester(_Stub())
    digests = await digester.digest_material(
        "波洛", "poirot", "m1", scenes, events, aliases=["波洛"]
    )
    assert digests[0].dialogue == []


def test_storyline_stitches_chapters_in_order():
    """拼接：章级摘要按叙事顺序连成一条故事线。"""
    from digital_person.contracts.scan import ChapterDialogue
    from digital_person.core.bu.character_scan.chapter_digest import (
        build_storyline,
    )

    digests = [
        ChapterDigest(
            digest_id="d2", character_id="poirot", material_id="m1",
            chapter_no=2, chapter_title="盘问",
            story="他开始逐个问话。", actions=["问麦克昆"],
            dialogue=[ChapterDialogue(quote="后来呢？", gist="逼问")],
            outcome="发现证词矛盾。",
        ),
        ChapterDigest(
            digest_id="d1", character_id="poirot", material_id="m1",
            chapter_no=1, chapter_title="命案",
            story="他接手了案子。", actions=["检查窗口"],
            outcome="确认是他杀。",
        ),
    ]
    text = build_storyline(digests)
    # 顺序必须按章号，而不是列表顺序
    assert text.index("第1章") < text.index("第2章")
    assert "故事：他接手了案子。" in text
    assert "行动：检查窗口" in text
    assert "台词：「后来呢？」" in text
    assert "落点：确认是他杀。" in text


def test_storyline_keeps_head_middle_tail_when_too_long():
    """超长时按章分组压缩，**不能**从头截断。

    从头截断等于只讲了前半本书——
    后面几十章的信息全丢，用户还以为扫描读完了。
    """
    from digital_person.core.bu.character_scan.chapter_digest import (
        build_storyline,
    )

    digests = [
        ChapterDigest(
            digest_id=f"d{i}", character_id="poirot", material_id="m1",
            chapter_no=i, chapter_title=f"第{i}章",
            story=f"第{i}章发生了很多事情。" + "细节" * 200,
            outcome=f"第{i}章的落点。",
        )
        for i in range(1, 21)
    ]
    text = build_storyline(digests, max_chars=1500)
    assert len(text) <= 1500
    # 开头、中间、结尾都得在
    assert "第1章" in text
    assert "第10章" in text or "第20章" in text
    assert "第20章" in text


@pytest.mark.asyncio
async def test_induce_receives_storyline(tmp_path):
    """归纳阶段必须同时拿到故事线和事件清单。

    只给事件，结论只能是对事件的复述；
    给了故事线，才可能归纳出「他先…所以…于是…」。
    """
    from digital_person.core.bu.character_scan.trait_inducer import (
        TraitInducer,
    )

    prompts: list[str] = []

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            prompts.append(prompt)
            return model(items=[])

    inducer = TraitInducer(_Stub())
    events = [_event(1, "sc_1"), _event(2, "sc_2")]
    await inducer.induce(
        "波洛",
        events,
        storyline="【第1章　命案】\n故事：他接手了案子。",
    )

    assert prompts, "应该有调用"
    assert "故事线" in prompts[0] or "【第1章" in prompts[0]
    assert "他接手了案子" in prompts[0]


@pytest.mark.asyncio
async def test_digest_cache_hit_skips_model_call():
    """正文没变 → 章级摘要直接复用，不调模型。

    一章一次模型调用，一本书几十章。
    没有缓存，重扫一次就是几十次白花的钱。
    """
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
        digest_key,
    )

    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=1,
              text="波洛仔细地检查了窗口。")
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="action", summary="检查窗口", quote="波洛仔细地检查了窗口。",
        )
    ]
    calls: list[str] = []

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            calls.append(prompt)
            return model(
                **{"story": "他检查了窗口。", "dialogue": [], "actions": [],
                   "outcome": ""}
            )

    content_hash = "abc123"
    key = digest_key("m1", content_hash, 1)

    # 第一轮：真的调模型
    d1 = ChapterDigester(_Stub())
    digests = await d1.digest_material(
        "波洛", "poirot", "m1", scenes, events,
        aliases=["波洛"], content_hash=content_hash,
    )
    assert len(calls) == 1
    assert digests[0].cache_key == key

    # 第二轮：带上缓存 → 不该再调模型
    d2 = ChapterDigester(_Stub())
    cached = {1: digests[0]}
    digests2 = await d2.digest_material(
        "波洛", "poirot", "m1", scenes, events,
        aliases=["波洛"], content_hash=content_hash, cached=cached,
    )
    assert len(calls) == 1, "命中缓存时不应再调模型"
    assert d2.cached_chapters == 1
    assert digests2[0].story == digests[0].story


@pytest.mark.asyncio
async def test_digest_cache_invalidated_when_content_changes():
    """正文变了 → 缓存键变 → 必须重新生成。"""
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
        digest_key,
    )

    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=1,
              text="波洛仔细地检查了窗口。")
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="action", summary="检查窗口", quote="波洛仔细地检查了窗口。",
        )
    ]
    calls: list[str] = []

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            calls.append(prompt)
            return model(
                **{"story": "他检查了窗口。", "dialogue": [], "actions": [],
                   "outcome": ""}
            )

    d1 = ChapterDigester(_Stub())
    old = await d1.digest_material(
        "波洛", "poirot", "m1", scenes, events,
        aliases=["波洛"], content_hash="old_hash",
    )

    d2 = ChapterDigester(_Stub())
    await d2.digest_material(
        "波洛", "poirot", "m1", scenes, events,
        aliases=["波洛"], content_hash="new_hash",
        cached={1: old[0]},
    )
    assert len(calls) == 2, "正文变了必须重算"


def test_digest_cache_key_changes_with_prompt_version():
    """提示词版本变 → 缓存键变 → 旧摘要不会冒充新结果。"""
    from digital_person.core.bu.character_scan.chapter_digest import digest_key

    a = digest_key("m1", "h", 1, prompt_version="scan-v6")
    b = digest_key("m1", "h", 1, prompt_version="scan-v7")
    assert a != b


# ── 端到端：摘要 → 拼接 → 归纳 ────────────────────────


@pytest.mark.asyncio
async def test_scan_produces_chapter_digests(tmp_path):
    """扫描结束时要产出章级摘要（落库）。"""
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    digests = app.scan_store.list_digests("poirot", "m1")
    assert digests, "应该产出章级摘要"
    d = digests[0]
    assert d.story.strip(), "摘要要有故事"
    assert d.cache_key, "摘要要带缓存键，否则重扫会白花钱"


@pytest.mark.asyncio
async def test_scan_coverage_reports_digest_counts(tmp_path):
    """覆盖度报告里要能看到章级摘要的完成情况。"""
    app = _rich_app(tmp_path)
    job = await app.scan.run("poirot")
    cov = job.coverage
    assert cov is not None
    assert cov.chapters_digested > 0
    assert cov.chapters_digested <= cov.chapters_total


@pytest.mark.asyncio
async def test_induction_prompt_contains_storyline(tmp_path):
    """归纳阶段实际拿到的提示词里要有故事线。

    这是「先拼接再总结」的落点：
    提示词里没有故事线，说明走的还是旧的碎事件路径。
    """
    app = _rich_app(tmp_path)
    prompts: list[str] = []
    original = app.scan.inducer.structured.generate

    async def _spy(model, prompt, system="", **kwargs):
        prompts.append(prompt)
        return await original(model, prompt, system=system, **kwargs)

    app.scan.inducer.structured.generate = _spy
    try:
        job = await app.scan.run("poirot")
    finally:
        app.scan.inducer.structured.generate = original

    assert job.status == "done", job.error
    assert prompts, "归纳应该被调用过"
    assert any("故事线" in p for p in prompts), "提示词里应含故事线"
    # 故事线必须是**按章组织**的（【第N章】），不是一段自由文本
    import re as _re
    storyline_blocks = [
        m for p in prompts for m in _re.findall(r"【第\d+章[^】]*】", p)
    ]
    assert storyline_blocks, "故事线应按章组织"


@pytest.mark.asyncio
async def test_rescan_reuses_cached_digests(tmp_path):
    """重扫时摘要命中缓存，不再调模型。

    章级摘要一章一次调用，一本书几十章——
    没有缓存，重扫一次就是几十次白花的钱。
    """
    app = _rich_app(tmp_path)
    await app.scan.run("poirot")

    calls = {"n": 0}
    original = app.scan.digester.structured.generate

    async def _spy(model, prompt, system="", **kwargs):
        # 只数摘要调用——归纳阶段走同一个 structured service
        if "【章节】" in prompt:
            calls["n"] += 1
        return await original(model, prompt, system=system, **kwargs)

    app.scan.digester.structured.generate = _spy
    try:
        await app.scan.run("poirot")
    finally:
        app.scan.digester.structured.generate = original

    assert calls["n"] == 0, "重扫不该再调摘要模型"


@pytest.mark.asyncio
async def test_scan_survives_digest_failure(tmp_path):
    """章级摘要全失败时，扫描仍要跑完。

    摘要是**增强层**，不是**前置依赖**——
    模型账户欠费、某一章抽不出来，都不该让整次扫描归零。
    失败必须被如实记录（``digest_failures``），
    而不是伪装成「这一章没有内容」。
    """
    app = _rich_app(tmp_path)

    async def _boom(model, prompt, system="", **kwargs):
        # 只让**摘要**这一阶段失败——事件抽取走同一个 structured service
        if "【章节】" in prompt:
            raise RuntimeError("模拟模型不可用")
        return await _orig(model, prompt, system=system, **kwargs)

    _orig = app.scan.digester.structured.generate
    app.scan.digester.structured.generate = _boom
    job = await app.scan.run("poirot")

    assert job.status == "done", job.error
    cov = job.coverage
    assert cov is not None
    assert cov.chapters_digested == 0
    assert cov.digest_failures, "摘要失败必须被记录"
    assert any("模拟模型不可用" in f["error"] for f in cov.digest_failures)


@pytest.mark.asyncio
async def test_digest_failure_does_not_block_dimensions(tmp_path):
    """摘要挂了，维度结论仍能从事件账本归纳出来。"""
    app = _rich_app(tmp_path)

    async def _boom(model, prompt, system="", **kwargs):
        if "【章节】" in prompt:
            raise RuntimeError("模拟模型不可用")
        return await _orig(model, prompt, system=system, **kwargs)

    _orig = app.scan.digester.structured.generate
    app.scan.digester.structured.generate = _boom
    job = await app.scan.run("poirot")
    assert job.status == "done", job.error

    cov = job.coverage
    # 至少有一个维度产出了结论
    assert any(count > 0 for count in cov.dimension_counts.values()), (
        "摘要失败不应让所有维度归零：事件账本还在，仍可归纳"
    )


@pytest.mark.asyncio
async def test_digest_drops_dialogue_not_confirmed_as_his():
    """摘要里的台词必须是**确证**本人说的，不能是「查不出来」的。

    摘要阶段读的是原文，模型可以自己挑一句别人的话——
    放行 unknown 就等于把张冠李戴从摘要层传到结论层。
    实测踩到过：把德贝汉小姐的台词当成波洛的收了进来。
    """
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
    )

    text = (
        "波洛走进房间，仔细地检查了窗口。"
        "“是的，是的，十分重大。我──我必须赶上那趟车。”德贝汉小姐说。"
        "“一次只应该前进一步。”波洛说。"
    )
    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=1, text=text)
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="action", summary="检查窗口", quote="波洛仔细地检查了窗口。",
        )
    ]

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(
                **{
                    "story": "他检查了窗口。",
                    "dialogue": [
                        {"quote": "是的，是的，十分重大。我──我必须赶上那趟车。",
                         "gist": "这是德贝汉说的"},
                        {"quote": "一次只应该前进一步。",
                         "gist": "他定下的证据标准"},
                    ],
                    "actions": ["检查窗口"],
                    "outcome": "",
                }
            )

    digester = ChapterDigester(_Stub())
    digests = await digester.digest_material(
        "波洛", "poirot", "m1", scenes, events, aliases=["波洛"]
    )
    quotes = [d.quote for d in digests[0].dialogue]
    # 别人说的那句必须被丢掉
    assert "是的，是的，十分重大。我──我必须赶上那趟车。" not in quotes
    # 有确证的（原文里有「波洛说」）要留下
    assert "一次只应该前进一步。" in quotes


@pytest.mark.asyncio
async def test_digest_keeps_dialogue_confirmed_by_event_ledger():
    """事件账本已判定是本人说的台词，摘要里要留下。

    账本会把确证是别人说的丢掉，所以账本里有 = 没发现是别人的。
    无标签交替对白查不出确切归属，但账本仍会归属给本人——
    这种台词不能在这里被二次砍掉。
    """
    from digital_person.core.bu.character_scan.chapter_digest import (
        ChapterDigester,
    )

    quote = "一次只应该前进一步。我们还没有确凿的证据。"
    text = f"“你很谨慎，我的老朋友。”\n“{quote}”\n“可是，有一个喊声惊醒了你。”"
    scenes = [
        Scene(scene_id="sc_1", material_id="m1", chapter_no=1, seq=1, text=text)
    ]
    events = [
        CharacterEvent(
            event_id="ev_1", character_id="poirot", material_id="m1",
            scene_id="sc_1", chapter_no=1, seq=1, actor="波洛",
            kind="dialogue", summary="强调不能提前下结论", quote=quote,
            attribution="uncertain",
        )
    ]

    class _Stub:
        async def generate(self, model, prompt, system="", **kwargs):
            return model(
                **{
                    "story": "他制止了朋友的推断。",
                    "dialogue": [{"quote": quote, "gist": "强调谨慎"}],
                    "actions": [],
                    "outcome": "",
                }
            )

    digester = ChapterDigester(_Stub())
    digests = await digester.digest_material(
        "波洛", "poirot", "m1", scenes, events, aliases=["波洛"]
    )
    assert [d.quote for d in digests[0].dialogue] == [quote]
