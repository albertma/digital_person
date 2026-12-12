"""IS-02 单人互动服务 —— 读者与单个人物对话。

编排：用户消息 → 人物运行时 → 一致性守卫 → 内容安全 → 记忆更新 → 流式返回。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.output import CharacterOutput
from digital_person.core.bu.character_card import CharacterCardService
from digital_person.core.bu.consistency_guard import ConsistencyGuard
from digital_person.core.bu.runtime import CharacterRuntime
from digital_person.core.fs.content_safety import ContentSafetyService
from digital_person.core.fs.memory import MemoryService


class InteractionService:
    """IS-02 主实现。"""

    def __init__(
        self,
        runtime: CharacterRuntime,
        guard: ConsistencyGuard,
        cards: CharacterCardService,
        memory: MemoryService,
        safety: ContentSafetyService,
        bus: Any | None = None,
        show_inner_thought: bool = True,
    ) -> None:
        self.runtime = runtime
        self.guard = guard
        self.cards = cards
        self.memory = memory
        self.safety = safety
        self.bus = bus
        self.show_inner_thought = show_inner_thought

    async def chat(
        self,
        character_id: str,
        user_message: str,
        session_id: str | None = None,
        story_id: str | None = None,
        user_id: str | None = None,
    ) -> CharacterOutput:
        verdict = self.safety.check(user_message)
        if not verdict.allowed:
            raise PermissionError(verdict.reason or "输入被安全策略拦截")

        card = self.cards.require(character_id)
        scope = f"story:{character_id}"

        # 角色侧感知：只有用户与角色自己
        from digital_person.contracts.output import Perception

        perception = Perception(
            character_id=character_id,
            visible_characters=[],
            visible_clues=[],
            known_facts=[],
            scene_description="与读者的一对一对话",
            recent_events=[],
        )

        self.memory.append(scope, "episodic", f"读者说：{user_message}", importance=0.6)

        output = await self.runtime.respond(
            character_id,
            perception,
            pending_event=user_message,
        )

        # 一致性守卫：违规则重生成一次
        output, ooc = await self.guard.enforce(
            character_id,
            output,
            context=user_message,
            regenerate=lambda: self.runtime.respond(
                character_id, perception, pending_event=user_message
            ),
        )
        if ooc.ooc and self.bus:
            await self.bus.publish(
                DomainEvent(
                    type=EventType.OOC_FLAGGED,
                    actor=character_id,
                    story_id=story_id,
                    payload={
                        "severity": ooc.severity,
                        "dimension": ooc.violated_dimension,
                        "reason": ooc.reason,
                    },
                )
            )

        # 输出安全检查
        out_verdict = self.safety.check_output(output.dialogue)
        if not out_verdict.allowed:
            output = output.model_copy(
                update={"dialogue": "（这句话我无法说出口。）"}
            )

        if self.bus:
            await self.bus.publish(
                DomainEvent(
                    type=EventType.CHARACTER_SPOKE,
                    actor=character_id,
                    story_id=story_id,
                    payload={
                        "dialogue": output.dialogue,
                        "inner_thought": output.inner_thought if self.show_inner_thought else None,
                        "emotion": output.emotion,
                        "action": output.action.model_dump() if output.action else None,
                    },
                )
            )
        return output
