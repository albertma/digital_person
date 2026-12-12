"""BU-10 评测服务 —— 默认实现。"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.consistency_guard.consistency_guard_base import ConsistencyGuardBase
from digital_person.core.bu.evaluation.evaluation_base import EvalReport, EvaluationServiceBase


class EvaluationService(EvaluationServiceBase):
    """BU-10 主实现。"""

    def __init__(
        self, cards: CharacterCardServiceBase, guard: ConsistencyGuardBase | None = None
    ) -> None:
        self.cards = cards
        self.guard = guard

    def static_eval(self, card: CharacterCard) -> EvalReport:
        """静态评测：不跑模型，只看人物卡本身的完备度。"""
        weak: list[str] = []
        coverage = card.evidence_coverage()
        if not card.core_traits.traits:
            weak.append("性格")
        if not card.intellect.cognitive_strengths:
            weak.append("智商/智力")
        if not card.knowledge.domains:
            weak.append("知识")
        if not card.experience.timeline:
            weak.append("经历")
        if not card.worldview.worldview:
            weak.append("三观")
        if not card.expression_style.catchphrases:
            weak.append("表达习惯")
        if not card.behavior_style.micro_actions:
            weak.append("行为习惯")
        if not card.speech_examples:
            weak.append("语言样本")
        notes = []
        if not card.knowledge.notable_ignorance:
            notes.append("缺少知识边界（notable_ignorance），运行时越界风险高")
        if not card.hard_constraints:
            notes.append("缺少硬约束，建议至少 1 条")
        return EvalReport(
            character_id=card.meta.character_id,
            evidence_coverage=coverage,
            ooc_rate=0.0,
            unknown_dimensions=weak,
            notes=notes,
        )

    async def ooc_rate(self, character_id: str, samples: list[Any]) -> float:
        """对一组输出做 OOC 判定，返回违规比例。"""
        if not self.guard or not samples:
            return 0.0
        bad = 0
        for output, context in samples:
            verdict = await self.guard.check(character_id, output, context)
            if verdict.ooc:
                bad += 1
        return bad / len(samples)
