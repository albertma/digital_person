"""契约层测试：人物卡与世界状态的数据约束。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from digital_person.app.fixtures import HOLMES
from digital_person.contracts.character import CharacterCard, CharacterMeta
from digital_person.contracts.world import Clue, WorldState


def test_character_card_has_all_dimensions():
    card = HOLMES
    assert card.core_traits.traits
    assert card.intellect.reasoning_style
    assert card.knowledge.domains
    assert card.experience.timeline
    assert card.worldview.worldview
    assert card.worldview.values
    assert card.worldview.life_philosophy
    assert card.expression_style.catchphrases
    assert card.behavior_style.micro_actions
    assert card.speech_examples
    assert card.hard_constraints


def test_knowledge_boundary_is_explicit():
    """知识边界必须存在 —— 这是防 OOC 的关键字段。"""
    assert HOLMES.knowledge.notable_ignorance
    assert any("哥白尼" in i for i in HOLMES.knowledge.notable_ignorance)


def test_evidence_coverage_is_computable():
    coverage = HOLMES.evidence_coverage()
    assert 0.0 <= coverage <= 1.0
    assert coverage > 0.5, "示例人物卡应有较高证据覆盖率"


def test_invalid_intensity_rejected():
    data = HOLMES.model_dump()
    data["core_traits"]["traits"][0]["intensity"] = 1.8
    with pytest.raises(ValidationError):
        CharacterCard.model_validate(data)


def test_unknown_evidence_signal_is_rejected():
    """signal 是 Literal，非法值应被拒 —— 保证蒸馏数据质量。"""
    data = HOLMES.model_dump()
    data["core_traits"]["traits"][0]["evidence"][0]["signal"] = "hallucinated"
    with pytest.raises(ValidationError):
        CharacterCard.model_validate(data)


def test_world_state_roundtrip():
    state = WorldState(
        story_id="s1",
        scene={"place": "餐车", "time": "午夜"},
        facts=[{"text": "门从内侧反锁"}],
        clues=[Clue(clue_id="c1", desc="烟斗", known_to=["holmes"])],
    )
    restored = WorldState.model_validate(state.model_dump(mode="json"))
    assert restored.fact_texts() == ["门从内侧反锁"]
    assert restored.clues[0].known_to == ["holmes"]
