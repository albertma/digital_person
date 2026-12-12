"""IS-01 蒸馏流水线 / IS-04 参与模式 / IS-05 网关 / IS-06 实时流 / IS-07 会话编排。"""

from __future__ import annotations

import asyncio
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.events import DomainEvent, EventType
from digital_person.core.bu.character_card import CharacterCardService
from digital_person.core.bu.corpus import CorpusService
from digital_person.core.bu.distillation import DistillationService
from digital_person.core.bu.evaluation import EvaluationService
from digital_person.core.bu.review import ReviewService
from digital_person.core.fs.event_bus import EventBus
from digital_person.core.fs.identity import IdentityService, ParticipationMode
from digital_person.core.fs.orchestration import OrchestrationEngine, Workflow


# ── IS-01 蒸馏流水线 ────────────────────────────────
class DistillationPipeline:
    """IS-01：语料 → 蒸馏 → 审核(HITL) → 回测 → 发布 → 建索引。"""

    def __init__(
        self,
        corpus: CorpusService,
        distillation: DistillationService,
        review: ReviewService,
        evaluation: EvaluationService,
        cards: CharacterCardService,
        engine: OrchestrationEngine | None = None,
    ) -> None:
        self.corpus = corpus
        self.distillation = distillation
        self.review = review
        self.evaluation = evaluation
        self.cards = cards
        self.engine = engine or OrchestrationEngine()
        self._workflow = self._build_workflow()
        self.engine.register(self._workflow)

    def _build_workflow(self) -> Workflow:
        wf = Workflow(workflow_id="distillation")
        wf.add_node("distill", self._node_distill)
        wf.add_node("review", self._node_review)
        wf.add_node("evaluate", self._node_evaluate)
        wf.add_node("publish", self._node_publish)
        wf.add_edge("distill", "review")
        wf.add_edge("review", "evaluate")
        wf.add_edge("evaluate", "publish")
        return wf

    async def _node_distill(self, state: dict[str, Any]) -> dict[str, Any]:
        card = await self.distillation.distill(
            work=state["work"],
            character_name=state["character_name"],
            author=state.get("author"),
            snapshot=state.get("snapshot", "canon"),
        )
        state["card"] = card
        return {"card": card}

    def _node_review(self, state: dict[str, Any]) -> dict[str, Any]:
        # 默认跳过人工审核（auto_approve=True 时）
        if state.get("auto_approve", True):
            return {}
        state["__pause__"] = True
        return {"__pause__": True}

    def _node_evaluate(self, state: dict[str, Any]) -> dict[str, Any]:
        report = self.evaluation.static_eval(state["card"])
        state["report"] = report
        if not state.get("auto_approve", True) and report.evidence_coverage < 0.6:
            state["__pause__"] = True
            return {"__pause__": True}
        return {"report": report}

    def _node_publish(self, state: dict[str, Any]) -> dict[str, Any]:
        card: CharacterCard = state["card"]
        self.cards.save(card)
        state["knowledge_docs"] = self.distillation.build_knowledge_index(card)
        return {"published": True}

    async def run(
        self,
        work: str,
        character_name: str,
        author: str | None = None,
        snapshot: str = "canon",
        auto_approve: bool = True,
    ) -> dict[str, Any]:
        """执行流水线。auto_approve=False 时在审核节点暂停，返回 checkpoint 供人工介入。"""
        state = {
            "work": work,
            "character_name": character_name,
            "author": author,
            "snapshot": snapshot,
            "auto_approve": auto_approve,
        }
        return await self.engine.invoke("distillation", state)

    async def approve(self, instance_id: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
        """人工审核通过后继续。"""
        return await self.engine.resume(instance_id, patch)


# ── IS-04 参与模式 ──────────────────────────────────
class ParticipationService:
    """IS-04：把用户输入按当前模式路由为不同形态的事件。"""

    MODES = ParticipationMode

    def route_input(
        self,
        mode: ParticipationMode,
        text: str,
        player_character_id: str | None = None,
    ) -> DomainEvent:
        if mode == ParticipationMode.PLAYER and player_character_id:
            return DomainEvent(
                type=EventType.CHARACTER_SPOKE,
                actor=player_character_id,
                payload={"dialogue": text, "source": "user"},
            )
        if mode == ParticipationMode.DIRECTOR:
            return DomainEvent(
                type=EventType.USER_INPUT,
                payload={"text": text, "role": "director"},
            )
        # 观察者 / 混合：作为旁白提问
        return DomainEvent(
            type=EventType.USER_INPUT,
            payload={"text": text, "role": "observer"},
        )


# ── IS-06 实时流 ────────────────────────────────────
class RealtimeStreamService:
    """IS-06：把事件推给前端订阅者。"""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._queues: list[asyncio.Queue[DomainEvent]] = []
        bus.subscribe("*", self._on_event)

    def _on_event(self, event: DomainEvent) -> None:
        for queue in self._queues:
            queue.put_nowait(event)

    def subscribe(self) -> asyncio.Queue[DomainEvent]:
        queue: asyncio.Queue[DomainEvent] = asyncio.Queue()
        self._queues.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[DomainEvent]) -> None:
        """取消订阅。

        客户端断开后必须清理队列，否则订阅者会无限累积。
        """
        if queue in self._queues:
            self._queues.remove(queue)

    async def next(self, queue: asyncio.Queue[DomainEvent], timeout: float = 1.0) -> DomainEvent | None:
        try:
            return await asyncio.wait_for(queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None


# ── IS-05 API 网关 / BFF ────────────────────────────
class APIGateway:
    """IS-05：对前端暴露的统一入口（框架无关，可挂到 FastAPI）。"""

    def __init__(
        self,
        interaction: Any,
        story: Any,
        pipeline: DistillationPipeline,
        identity: IdentityService,
        participation: ParticipationService,
    ) -> None:
        self.interaction = interaction
        self.story = story
        self.pipeline = pipeline
        self.identity = identity
        self.participation = participation

    async def chat(self, api_key: str, character_id: str, message: str) -> dict[str, Any]:
        principal = self.identity.authenticate(api_key)
        output = await self.interaction.chat(character_id, message, user_id=principal.user_id)
        return output.model_dump(mode="json")

    async def create_story(self, api_key: str, spec: dict[str, Any]) -> dict[str, Any]:
        from digital_person.contracts.world import StorySpec

        principal = self.identity.authenticate(api_key)
        state = await self.story.create(StorySpec.model_validate(spec))
        return {"story_id": state.story_id, "scene": state.scene.model_dump(mode="json")}

    async def story_step(self, api_key: str, story_id: str, user_input: str | None = None) -> dict[str, Any]:
        state = await self.story.step(story_id, user_input)
        return {
            "story_id": state.story_id,
            "beat_index": state.beat_index,
            "scene": state.scene.model_dump(mode="json"),
            "clues": [c.model_dump(mode="json") for c in state.clues],
            "facts": state.fact_texts(),
        }

    async def story_script(self, api_key: str, story_id: str) -> str:
        return self.story.render(story_id)


# ── IS-07 会话编排 ──────────────────────────────────
class SessionOrchestrationService:
    """IS-07：把单聊与故事串成连续会话生命周期。"""

    def __init__(self, identity: IdentityService, participation: ParticipationService) -> None:
        self.identity = identity
        self.participation = participation

    def open(self, api_key: str, mode: ParticipationMode = ParticipationMode.OBSERVER) -> dict[str, Any]:
        principal = self.identity.authenticate(api_key)
        session = self.identity.open_session(principal.user_id, mode)
        return {"session_id": session.session_id, "mode": session.mode}

    def switch_mode(self, session_id: str, mode: ParticipationMode) -> dict[str, Any]:
        session = self.identity.set_mode(session_id, mode)
        return {"session_id": session.session_id, "mode": session.mode}
