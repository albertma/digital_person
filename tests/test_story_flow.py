"""引导流程测试 —— 选人物卡 → 选故事背景 → 按章节演绎。

覆盖三条主线：

1. **故事背景目录（BU-12 / IS-04）**：背景自带章节骨架与叙事规则；
2. **公平线索（本格推理）**：两位侦探看到**完全相同**的线索与细节，
   差别只在各自的方法论与结论；
3. **导演按各自人物特点推进**：多人同框时导演给每人各自的方法论意图，
   章节按回目推进，不靠全局轮数硬推。
"""

from __future__ import annotations

import asyncio

import pytest

from digital_person.app.container import build_application
from digital_person.app.fixtures import ALL_CARDS
from digital_person.contracts.world import Scene, StorySpec


@pytest.fixture()
def app():
    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
    return application


def _spec(scenario, characters=("holmes_canon_v1", "poirot_canon_v1")):
    return StorySpec(
        title=scenario["title"],
        goal=scenario["goal"],
        character_ids=list(characters),
        opening_scene=Scene(
            place=scenario["place"],
            time=scenario["time"],
            weather=scenario["weather"],
            description=scenario["description"],
            present_characters=list(characters),
        ),
        narrative_rules=list(scenario["narrative_rules"]),
        beat_template=scenario["beat_template"],
        scenario_id=scenario["scenario_id"],
        evidence_policy=scenario["evidence_policy"],
    )


# ── 故事背景目录 ────────────────────────────────────
def test_scenario_catalog_lists_orient_express(app):
    items = app.catalog.list_all()
    ids = {s["scenario_id"] for s in items}
    assert "orient_express_murder" in ids

    oe = next(s for s in items if s["scenario_id"] == "orient_express_murder")
    assert oe["beat_template"] == "orient_express"
    assert oe["chapter_count"] == 9
    assert oe["evidence_policy"] == "shared"
    # 章节名按原作顺序
    names = [c["name"] for c in oe["chapters"]]
    assert names[0].startswith("楔子")
    assert names[-1].startswith("尾声")


def test_scenario_catalog_get_returns_none_for_unknown(app):
    assert app.catalog.get("nope") is None


def test_scenario_suggests_cast(app):
    oe = app.catalog.get("orient_express_murder")
    assert set(oe["suggested_cast"]) == {"holmes_canon_v1", "poirot_canon_v1"}


# ── 公平线索 ────────────────────────────────────────
def test_shared_evidence_gives_both_detectors_identical_clues(app):
    """本格推理的公平性：线索与细节对两位侦探完全等同。"""
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    asyncio.run(app.story.step(state.story_id))
    state = app.world.require(state.story_id)

    panels = app.story.panels(state.story_id)
    assert len(panels) == 2
    clue_sets = [set(p["known_clue_ids"]) for p in panels]
    assert clue_sets[0] == clue_sets[1], "两位侦探掌握的线索集合必须一致"

    # 线索详情也一致：感知层的 visible_clue_details 对两人相同
    world = app.world
    holmes = world.perceive(state, "holmes_canon_v1")
    poirot = world.perceive(state, "poirot_canon_v1")
    assert holmes.visible_clue_details == poirot.visible_clue_details
    assert holmes.visible_clue_details, "线索详情不应为空"


def test_private_evidence_hides_clues_from_others(app):
    """private 政策下仍是「谁发现谁知晓」。"""
    from digital_person.contracts.events import DomainEvent, EventType

    scenario = app.catalog.get("orient_express_murder")
    spec = _spec(scenario)
    spec.evidence_policy = "private"
    state = asyncio.run(app.story.create(spec))
    state = app.world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            story_id=state.story_id,
            actor="poirot_canon_v1",
            payload={
                "clue_id": "secret",
                "desc": "只有波洛发现的线索",
                "known_to": ["poirot_canon_v1"],
            },
        ),
    )

    holmes = app.world.perceive(state, "holmes_canon_v1")
    poirot = app.world.perceive(state, "poirot_canon_v1")
    assert "secret" not in holmes.visible_clues
    assert "secret" in poirot.visible_clues


def test_panels_expose_each_methodology(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    panels = app.story.panels(state.story_id)
    by_name = {p["name"]: p for p in panels}
    assert "物证" in by_name["夏洛克·福尔摩斯"]["methodology"]
    assert "心理" in by_name["赫尔克里·波洛 Hercule Poirot"]["methodology"]


# ── 章节推进 ────────────────────────────────────────
def test_chapters_report_status_and_nine_chapters(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    chapters = app.story.chapters(state.story_id)
    assert len(chapters) == 9
    assert chapters[0]["status"] == "current"
    assert chapters[1]["status"] == "todo"
    assert all(c["must_happen"] for c in chapters)


def test_advance_to_next_chapter_moves_the_chapter(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    result = asyncio.run(
        app.story.advance_to_next_chapter(state.story_id, max_turns=8)
    )
    assert result["advanced"] is True
    assert result["beat_index"] == 1
    assert result["turns"] >= 1
    assert result["events"], "应返回本轮新增的发言"


def test_advance_emits_beats_with_chapter_coordinates(app):
    """发言事件带 beat_index —— UI 才能把台词归到正确的回目。"""
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    result = asyncio.run(app.story.advance_to_next_chapter(state.story_id, max_turns=8))
    for ev in result["events"]:
        assert "beat_index" in (ev.get("payload") or {})


def test_story_records_scenario_and_policy(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    assert state.scenario_id == "orient_express_murder"
    assert state.evidence_policy == "shared"
    assert state.beat_template == "orient_express"


# ── 导演：多人同框时各走各的方法论 ──────────────────
def test_director_gives_each_character_own_intent(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    asyncio.run(app.story.step(state.story_id))

    state = app.world.require(state.story_id)
    intents = {}
    for ev in state.events_log:
        if ev.get("type") == "director.decision":
            intents = (ev.get("payload") or {}).get("dispatch_intents") or {}
    assert intents, "导演应给出每位在场人物的意图"
    values = list(intents.values())
    assert len(values) >= 2
    # 两位侦探的意图不得完全相同（各自的方法论）
    assert len(set(values)) == len(values), f"意图重复：{intents}"


def test_character_state_keeps_own_hypotheses(app):
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    asyncio.run(app.story.step(state.story_id))
    state = app.world.require(state.story_id)
    for cid in state.scene.present_characters:
        st = state.character_state(cid)
        assert st is not None
        assert st.latest_thought, f"{cid} 应记录最近一次内心推演"


# ── 章节翻页的公平性底线 ────────────────────────────
def test_chapter_never_closes_before_everyone_spoke(app):
    """本章内每个在场者都开口之前不许翻页。

    否则某位侦探可能整章没发言就被跳过——
    「他们分别会怎么做」这一层就退化成一个人的独角戏。
    """
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    result = asyncio.run(app.story.advance_to_next_chapter(state.story_id, max_turns=8))

    assert result["advanced"] is True
    # 翻章之前，本章里两位侦探都必须发过言
    spoken = {ev.get("actor") for ev in result["events"]}
    assert "holmes_canon_v1" in spoken
    assert "poirot_canon_v1" in spoken


def test_next_chapter_returns_clues_and_facts(app):
    """推进一章后，UI 的线索池与事实栏要拿到数据。"""
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    result = asyncio.run(app.story.advance_to_next_chapter(state.story_id, max_turns=8))
    assert "clues" in result
    assert "facts" in result
    assert result["clues"], "本章应产出线索"


# ── 回归：导演把人物名写进在场名单 ──────────────────
def test_scene_update_with_names_does_not_create_ghost(app):
    """导演的 scene_update 常填人物名而不是 character_id。

    不归一化会造出幽灵在场者：它能通过「在场」检查而被调度，
    然后在 `cards.require()` 上抛 KeyError，整个故事当场崩掉。
    """
    from digital_person.contracts.events import DomainEvent, EventType

    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.SCENE_UPDATED,
            story_id=state.story_id,
            payload={"present_characters": ["夏洛克·福尔摩斯", "赫尔克里·波洛 Hercule Poirot"]},
        ),
    )
    state = app.world.require(state.story_id)
    assert state.scene.present_characters == ["holmes_canon_v1", "poirot_canon_v1"]


def test_scene_update_with_unknown_name_is_dropped(app):
    """解析不出来的名字直接丢弃——宁可少一个在场者，也不要幽灵。"""
    from digital_person.contracts.events import DomainEvent, EventType

    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.SCENE_UPDATED,
            story_id=state.story_id,
            payload={"present_characters": ["夏洛克·福尔摩斯", "查无此人"]},
        ),
    )
    state = app.world.require(state.story_id)
    assert "查无此人" not in state.scene.present_characters
    assert "holmes_canon_v1" in state.scene.present_characters


def test_story_survives_unknown_character_id(app):
    """即便有幽灵混进在场名单，故事也不能崩——只跳过它。"""
    from digital_person.contracts.events import DomainEvent, EventType

    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.SCENE_UPDATED,
            story_id=state.story_id,
            payload={"present_characters": ["夏洛克·福尔摩斯", "波洛"]},
        ),
    )
    # 强行塞一个查不到人物卡的 id
    st = app.world.require(state.story_id)
    st.scene.present_characters = list(st.scene.present_characters) + ["ghost_id"]
    app.world.save(st)

    result = asyncio.run(app.story.advance_to_next_chapter(state.story_id, max_turns=8))
    assert result["events"], "故事应继续推进"


def test_chapter_requires_two_rounds_per_character(app):
    """每人在本章至少说满两轮才翻页——一章不能只跑一轮就翻过去。"""
    scenario = app.catalog.get("orient_express_murder")
    state = asyncio.run(app.story.create(_spec(scenario)))
    result = asyncio.run(app.story.advance_to_next_chapter(state.story_id, max_turns=8))

    counts = {}
    for ev in result["events"]:
        counts[ev["actor"]] = counts.get(ev["actor"], 0) + 1
    for cid in ("holmes_canon_v1", "poirot_canon_v1"):
        assert counts.get(cid, 0) >= 2, f"{cid} 本章只发言 {counts.get(cid, 0)} 次就翻页了"
