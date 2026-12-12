"""业务单元层（BU）测试。"""

from __future__ import annotations

import pytest

from digital_person.app.fixtures import HOLMES, POIROT
from digital_person.contracts.character import Action, CaseStudy
from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.output import CharacterOutput, Perception
from digital_person.contracts.world import Clue, Scene
from digital_person.core.bu.runtime import PersonaRenderer, PerceptionFilter


def test_persona_renderer_contains_all_key_sections():
    prompt = PersonaRenderer().render(HOLMES)
    for marker in [
        "[角色身份]",
        "[性格]",
        "[思维与智力]",
        "[知识]",
        "[知识边界",
        "[世界观与价值观]",
        "[表达习惯]",
        "[行为习惯]",
        "[硬约束",
        "[语言样本",
        "[行为准则]",
    ]:
        assert marker in prompt, f"缺失段落: {marker}"


def test_persona_renderer_includes_catchphrases_and_speech_samples():
    prompt = PersonaRenderer().render(HOLMES)
    assert "我亲爱的华生" in prompt          # catchphrases
    assert "当你看到那两个人时" in prompt    # speech_examples（few-shot）


def test_perception_filter_hides_unknown_clues():
    """角色不应看到别人发现的、且未共享给自己的线索。"""
    perception = PerceptionFilter()
    clues = [
        Clue(clue_id="c1", desc="烟斗", known_to=["poirot"]),
        Clue(clue_id="c2", desc="靴印", known_to=["poirot", "holmes_canon_v1"]),
        Clue(clue_id="c3", desc="无人知晓", known_to=[]),
    ]
    result = perception.filter(
        character_id="holmes_canon_v1",
        known_clues=clues,
        facts=["门从内侧反锁"],
        present_characters=["holmes_canon_v1", "poirot_canon_v1"],
    )
    assert "c1" not in result.visible_clues
    assert "c2" in result.visible_clues
    assert "poirot_canon_v1" in result.visible_characters
    assert "holmes_canon_v1" not in result.visible_characters


def test_character_card_service_crud_and_snapshot(app):
    cards = app.cards
    assert cards.get("holmes_canon_v1") is not None
    assert cards.get("poirot_canon_v1") is not None
    assert len(cards.list_all()) == 2

    card = cards.require("holmes_canon_v1")
    card.core_traits.summary = "改写后的摘要"
    cards.update(card)
    assert cards.require("holmes_canon_v1").core_traits.summary == "改写后的摘要"


def test_world_state_service_applies_events(app):
    world = app.world
    state = world.create("s_test", Scene(place="餐车", time="午夜"), goal="找出凶手")

    world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            story_id="s_test",
            actor="holmes",
            payload={"clue_id": "c1", "desc": "烟斗通条", "known_to": ["holmes"]},
        ),
    )
    updated = world.require("s_test")
    assert len(updated.clues) == 1
    assert updated.clues[0].known_to == ["holmes"]

    # 事实去重
    world.apply(
        updated,
        DomainEvent(
            type=EventType.FACT_ESTABLISHED,
            story_id="s_test",
            payload={"text": "门从内侧反锁"},
        ),
    )
    world.apply(
        world.require("s_test"),
        DomainEvent(
            type=EventType.FACT_ESTABLISHED,
            story_id="s_test",
            payload={"text": "门从内侧反锁"},
        ),
    )
    assert world.require("s_test").fact_texts() == ["门从内侧反锁"]


def test_world_state_perception_respects_knowledge(app):
    world = app.world
    state = world.create(
        "s2", Scene(place="餐车", time="午夜", present_characters=["holmes_canon_v1", "poirot_canon_v1"])
    )
    world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            story_id="s2",
            actor="poirot_canon_v1",
            payload={"clue_id": "secret", "desc": "只给波洛", "known_to": ["poirot_canon_v1"]},
        ),
    )
    holmes_view = world.perceive(world.require("s2"), "holmes_canon_v1")
    assert "secret" not in holmes_view.visible_clues

    poirot_view = world.perceive(world.require("s2"), "poirot_canon_v1")
    assert "secret" in poirot_view.visible_clues


def test_story_beats_advance_stops_at_end(app):
    beats = app.beats
    assert beats.current("default", 0).name == "开端"
    assert beats.advance("default", 0) == 1
    assert beats.advance("default", 4) == 4  # 不越界


def test_evaluation_reports_weak_dimensions(app):
    report = app.evaluation.static_eval(HOLMES)
    assert report.evidence_coverage > 0.5
    assert "性格" not in report.unknown_dimensions


@pytest.mark.asyncio
async def test_consistency_guard_flags_out_of_scope_knowledge(app):
    """福尔摩斯说出「互联网」应被判为严重 OOC。"""
    output = CharacterOutput(
        dialogue="我查了一下互联网，这个案子的所有资料都在云端数据库里。",
        inner_thought="用算法搜一下就好了。",
        action=Action(type="examine", target="手机"),
        emotion="得意",
    )
    verdict = await app.guard.check("holmes_canon_v1", output, context="测试")
    assert verdict.ooc is True
    assert verdict.severity == "major"
    assert "知识边界" in (verdict.violated_dimension or "")


@pytest.mark.asyncio
async def test_consistency_guard_passes_in_style_output(app):
    output = CharacterOutput(
        dialogue="我亲爱的华生，排除一切不可能之后，剩下的就是真相。",
        inner_thought="先看那靴印，再看雪。",
        action=Action(type="examine", target="靴印"),
        emotion="专注",
    )
    verdict = await app.guard.check("holmes_canon_v1", output, context="测试")
    assert verdict.ooc is False


def test_persona_carries_all_thinking_speech_and_case_entries():
    """思考习惯 / 表达习惯 / 经验必须**全部**进运行时提示词。

    之前只有前三条被拼进 ``reasoning_style`` / ``tone``，
    其余条目在演绎时根本看不到——
    抽出来的「思考习惯」有一部分没用上，
    「用来驱动人物在新故事里行动」这个用途就落空了。
    """
    from digital_person.contracts.character import (
    CaseStudy,
        CharacterCard,
        CharacterMeta,
        CoreTraits,
        ExpressionStyle,
        Intellect,
        Knowledge,
        Worldview,
        BehaviorStyle,
        Experience,
        TimelineEvent,
    )

    card = CharacterCard(
        meta=CharacterMeta(character_id="t", name="波洛"),
        core_traits=CoreTraits(summary="", traits=[]),
        intellect=Intellect(
            reasoning_style="一次只前进一步",
            thinking_habits=[
                "遇到信息不足时先确认已知事实，再考虑别的可能",
                "把每个解释都列出来，逐条排除不可能的",
                "怀疑巧合——认为太多巧合通常意味着有人安排",
                "拿不定主意时先找最小的可疑点",  # 第四条：以前进不去 prompt
            ],
        ),
        knowledge=Knowledge(),
        worldview=Worldview(worldview="", values="", life_philosophy=""),
        expression_style=ExpressionStyle(
            tone="平和",
            habits=[
                "用短问句推进对话，一句只问一件事",
                "先复述对方的关键词再给判断",
                "喜欢用节奏句收束",
                "从不直说「我错了」，只说「事情实际一定很简单」",  # 第四条
            ],
        ),
        behavior_style=BehaviorStyle(),
        experience=Experience(
            timeline=[TimelineEvent(time="第 9 章", event="盘问列车员")],
            known_cases=[
                CaseStudy(
                    title="雾夜车站盘问",
                    detail="他先确认时间线，再逐个追问细节，锁定了可疑时段。",
                ),
            ],
        ),
    )
    prompt = PersonaRenderer().render(card)

    # 第四条思考习惯必须在
    assert "拿不定主意时先找最小的可疑点" in prompt
    # 第四条表达习惯必须在
    assert "从不直说「我错了」" in prompt
    # 经验（可复用的桥段）必须在——并带上「桥段总结」而不只是标题
    assert "雾夜车站盘问" in prompt
    assert "锁定了可疑时段" in prompt
    # 三个段落都要有
    assert "[思考习惯" in prompt
    assert "[表达习惯的细节" in prompt
    assert "[经验 ——" in prompt
