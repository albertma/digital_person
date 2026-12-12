"""BU-05 一致性守卫 —— 默认实现（LLM 裁判 + 规则化修补）。"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.output import CharacterOutput, OOCVerdict
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.consistency_guard.consistency_guard_base import ConsistencyGuardBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase


class ConsistencyGuard(ConsistencyGuardBase):
    """BU-05 主实现。"""

    def __init__(
        self,
        cards: CharacterCardServiceBase,
        structured: StructuredOutputServiceBase,
        enabled: bool = True,
    ) -> None:
        self.cards = cards
        self.structured = structured
        self.enabled = enabled

    async def check(
        self,
        character_id: str,
        output: CharacterOutput,
        context: str = "",
    ) -> OOCVerdict:
        if not self.enabled:
            return OOCVerdict(ooc=False)

        card = self.cards.require(character_id)
        system = self._judge_prompt(card)
        prompt = (
            f"【待检输出】\n"
            f"对白：{output.dialogue}\n"
            f"内心：{output.inner_thought or '（无）'}\n"
            f"情绪：{output.emotion or '（无）'}\n"
            f"行动：{output.action.model_dump() if output.action else '（无）'}\n"
            f"【情境】{context or '（无）'}"
        )
        verdict = await self.structured.generate(
            OOCVerdict, prompt=prompt, system=system, temperature=0.1
        )
        return verdict

    def _judge_prompt(self, card: CharacterCard) -> str:
        return (
            f"【角色：一致性裁判】\n"
            f"你是人物一致性裁判。判断下面的输出是否忠于人物「{card.meta.name}」的设定。\n\n"
            f"性格：{card.core_traits.summary}\n"
            f"思维：{card.intellect.reasoning_style}\n"
            f"知识边界：{'、'.join(card.knowledge.notable_ignorance) or '（无）'}\n"
            "  ※ 重要：知识边界指的是该人物在本世界观之外**本就不该具备的知识**"
            "（如现代科技、跨作品体系的知识）。\n"
            "  ※ 角色对**当前场景中亲眼所见、亲耳所闻**的细节进行推理，不属于越界，不应判为 OOC。\n"
            "  ※ 当前场景中的人物与事件已由故事设定授权；角色与在场其他角色（包括来自不同作品的角色）\n"
            "    相识、交谈、共同调查，均**不构成**越界，不得因此判为 OOC。\n"
            f"世界观：{card.worldview.worldview}\n"
            f"价值观：{card.worldview.values}\n"
            f"表达习惯：{card.expression_style.tone}\n"
            f"口头禅：{'、'.join(card.expression_style.catchphrases) or '（无）'}\n"
            f"硬约束：{'；'.join(card.hard_constraints) or '（无）'}\n\n"
            "检查维度（逐项判断）：表达习惯 / 知识边界 / 性格一致性 / 价值观一致性 / 行为合理性。\n"
            "- 措辞偏差、语气轻微不符 → severity=minor\n"
            "- 使用了不该掌握的世界观外知识 / 违反硬约束 / 价值观背离 → severity=major\n"
            "- 完全符合 → ooc=false, severity=none\n\n"
            "严格输出 JSON：{ooc, severity, violated_dimension, reason, suggested_fix}"
        )

    async def enforce(
        self,
        character_id: str,
        output: CharacterOutput,
        context: str = "",
        regenerate: Callable[[], Awaitable[CharacterOutput]] | None = None,
    ) -> tuple[CharacterOutput, OOCVerdict]:
        """检查并按需重写。`regenerate` 为可调用对象（由调用方注入重生成逻辑）。"""
        verdict = await self.check(character_id, output, context)
        if not verdict.ooc or verdict.severity == "none":
            return output, verdict
        if verdict.severity == "minor" and verdict.suggested_fix and regenerate is None:
            # 轻违规：就地修补措辞
            patched = output.model_copy()
            patched.dialogue = verdict.suggested_fix
            return patched, verdict
        if regenerate is not None:
            new_output = await regenerate()
            return new_output, verdict
        return output, verdict
