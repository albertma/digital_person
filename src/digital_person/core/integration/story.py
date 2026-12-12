"""IS-03 故事演绎服务 —— 多人互动主循环。

循环：导演调度 → 人物响应 → 守卫 → 写回世界状态 → 仲裁 → 节拍推进 → 用户介入。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.world import StorySpec, WorldState
from digital_person.core.bu.character_card import CharacterCardService
from digital_person.core.bu.consistency_guard import ConsistencyGuard
from digital_person.core.bu.director import NarrativeDirector
from digital_person.core.bu.story_renderer import StoryRenderer
from digital_person.core.bu.runtime import CharacterRuntime
from digital_person.core.bu.story_beats import StoryBeatsService
from digital_person.core.bu.world_state import WorldStateService
from digital_person.core.fs.identity import ParticipationMode
from digital_person.core.fs.memory import MemoryService
from digital_person.core.fs.storage import InMemoryStore


def _as_text(value: object) -> str:
    """把模型返回的文本字段统一为字符串（模型常返回 dict 形态）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "content", "description", "desc", "summary"):
            got = value.get(key)
            if isinstance(got, str) and got.strip():
                return got.strip()
        return ""
    if isinstance(value, (list, tuple)):
        return "；".join(p for p in (_as_text(v) for v in value) if p)
    return str(value).strip()


class StoryImprovisationService:
    """IS-03 主实现。"""

    def __init__(
        self,
        director: NarrativeDirector,
        runtime: CharacterRuntime,
        guard: ConsistencyGuard,
        world: WorldStateService,
        beats: StoryBeatsService,
        cards: CharacterCardService,
        memory: MemoryService,
        renderer: StoryRenderer,
        bus: Any | None = None,
        store: InMemoryStore | None = None,
        show_inner_thought: bool = True,
        allow_canon_deviation: bool = True,
        max_steps: int = 50,
    ) -> None:
        self.director = director
        self.runtime = runtime
        self.guard = guard
        self.world = world
        self.beats = beats
        self.cards = cards
        self.memory = memory
        self.renderer = renderer
        self.bus = bus
        self.store = store
        self.show_inner_thought = show_inner_thought
        self.allow_canon_deviation = allow_canon_deviation
        self.max_steps = max_steps
        self._counter = 0
        # 每故事的事件游标：让调用方只拿到「本轮新增」的发言（UI 增量渲染）
        self._event_cursor: dict[str, int] = {}

    # ── 创建故事 ────────────────────────────────
    async def create(self, spec: StorySpec) -> WorldState:
        self._counter += 1
        story_id = f"story_{self._counter:03d}"
        state = self.world.create(
            story_id,
            spec.opening_scene,
            goal=spec.goal,
            narrative_rules=spec.narrative_rules,
            title=spec.title,
            beat_template=spec.beat_template or "default",
            scenario_id=spec.scenario_id,
            evidence_policy=spec.evidence_policy,
        )
        for cid in spec.character_ids:
            if cid not in state.scene.present_characters:
                state.scene.present_characters.append(cid)
            # 初始化人物状态：私人目标来自人物卡动机
            st = state.ensure_character_state(cid)
            card = self.cards.get(cid)
            if card is not None and not st.personal_goal:
                st.personal_goal = "、".join(card.motivations) or None
        self.world.save(state)
        if self.bus:
            await self.bus.publish(
                DomainEvent(
                    type=EventType.STORY_STARTED,
                    story_id=story_id,
                    payload={"goal": spec.goal, "characters": spec.character_ids},
                )
            )
        return state

    # ── 章节推进 ────────────────────────────────
    async def advance_to_next_chapter(
        self, story_id: str, max_turns: int = 6
    ) -> dict[str, Any]:
        """一直演到**下一章**为止（最多 max_turns 轮）。

        「按章节推进」是 UI 的主控方式：用户点一下，
        导演在当前章节内自由调度，直到该章节目标达成并翻到下一章。
        """
        state = self.world.require(story_id)
        start_index = state.beat_index
        begin = len(state.events_log)
        turns = 0
        while turns < max_turns:
            state = await self.step(story_id)
            turns += 1
            if state.beat_index != start_index:
                break
            if any(e.get("type") == EventType.STORY_ENDED.value for e in state.events_log):
                break
        events = [
            e
            for e in state.events_log[begin:]
            if e.get("type") == EventType.CHARACTER_SPOKE.value
        ]
        return {
            "story_id": story_id,
            "turns": turns,
            "beat_index": state.beat_index,
            "advanced": state.beat_index != start_index,
            "chapters": self.chapters(story_id),
            "panels": self.panels(story_id),
            "events": events,
            # 线索与事实：UI 的线索池 / 事实栏要跟着章节一起更新
            "clues": [c.model_dump(mode="json") for c in state.clues],
            "facts": state.fact_texts(),
            "scene": state.scene.model_dump(mode="json"),
        }

    def step_events(self, story_id: str) -> list[dict[str, Any]]:
        """本轮新增的发言事件（供 UI 增量渲染）。"""
        state = self.world.require(story_id)
        cursor = self._event_cursor.get(story_id, 0)
        return [
            e
            for e in state.events_log[cursor:]
            if e.get("type") == EventType.CHARACTER_SPOKE.value
        ]

    # ── 章节 / 人物视角 ─────────────────────────
    def chapters(self, story_id: str) -> list[dict[str, Any]]:
        """章节清单 —— 引导流程的「按章节推进」用。

        每章给出：名称、必须发生什么、状态（已完成 / 进行中 / 未开始）。
        """
        state = self.world.require(story_id)
        template = state.beat_template or "default"
        beats = self.beats.load(template)
        current = state.beat_index
        out: list[dict[str, Any]] = []
        for beat in beats:
            if beat.index < current:
                status = "done"
            elif beat.index == current:
                status = "current"
            else:
                status = "todo"
            out.append(
                {
                    "index": beat.index,
                    "name": beat.name,
                    "must_happen": beat.must_happen,
                    "guidance": beat.guidance,
                    "is_turning_point": beat.is_turning_point,
                    "status": status,
                }
            )
        return out

    def panels(self, story_id: str) -> list[dict[str, Any]]:
        """每位在场人物的方法论与当前状态 —— 回答「他们分别会怎么做」。

        线索池是共享的（公平性），但每个人拿到的线索**细节完全相同**，
        差别只在于：他的方法论、当前意图、已知线索、自己的推断。
        """
        state = self.world.require(story_id)
        out: list[dict[str, Any]] = []
        for cid in state.scene.present_characters:
            card = self.cards.get(cid)
            st = state.character_state(cid)
            out.append(
                {
                    "character_id": cid,
                    "name": card.meta.name if card else cid,
                    "methodology": card.intellect.reasoning_style if card else "",
                    "strengths": list(card.intellect.cognitive_strengths) if card else [],
                    "summary": card.core_traits.summary if card else "",
                    "emotion": (st.emotion if st else None),
                    "intent": (st.current_intent if st else None),
                    "last_line": (st.last_line if st else None),
                    "latest_thought": (st.latest_thought if st else None),
                    "known_clue_ids": list(st.known_clue_ids) if st else [],
                    "hypotheses": list(st.hypotheses) if st else [],
                    "spoken_turns": (st.spoken_turns if st else 0),
                }
            )
        return out

    # ── 主循环 ──────────────────────────────────
    async def step(self, story_id: str, user_input: str | None = None) -> WorldState:
        """推进一轮故事。"""
        state = self.world.require(story_id)
        self._event_cursor[story_id] = len(state.events_log)
        # 用故事自己的骨架模板（如 orient_express 按原作章节推进）
        template = state.beat_template or "default"

        # ① 用户介入：作为场景事件注入
        if user_input:
            await self._publish(
                DomainEvent(
                    type=EventType.USER_INPUT,
                    story_id=story_id,
                    payload={"text": user_input},
                )
            )

        # ② 导演决策：根据人物状态 + 已发生的事件 + 用户介入
        decision = await self.director.step(
            state, template, self.allow_canon_deviation, user_input=user_input
        )
        await self._publish(
            DomainEvent(
                type=EventType.DIRECTOR_DECISION,
                story_id=story_id,
                payload=decision.model_dump(mode="json"),
            )
        )
        state = self.world.require(story_id)

        # ③ 场景更新
        if decision.scene_update:
            await self._publish(
                DomainEvent(
                    type=EventType.SCENE_UPDATED,
                    story_id=story_id,
                    payload=decision.scene_update,
                )
            )
            state = self.world.require(story_id)

        # ④ 调度人物依次行动
        dispatched = [c for c in decision.dispatch if c in state.scene.present_characters]
        # 发言轮转保障：避免某个角色长期失声（导演可能只关注一人）
        for cid in self._silent_characters(state, dispatched):
            dispatched.append(cid)
        for character_id in dispatched:
            if character_id not in state.scene.present_characters:
                continue
            # 防御：找不到人物卡的 id 直接跳过，绝不让整个故事因 KeyError 崩掉
            if self.cards.get(character_id) is None:
                continue
            # 每位角色行动前刷新世界状态，保证他能感知到本轮前面角色的发言
            state = self.world.require(story_id)
            # 导演给该角色的本轮意图（没有则回退到节拍指引）
            intent = decision.dispatch_intents.get(character_id, "")
            guidance = intent or decision.beat_guidance or ""
            if intent and decision.beat_guidance:
                guidance = f"{decision.beat_guidance}；你现在的意图：{intent}"
            await self._run_character(state, character_id, guidance, template)

        # ⑤ 节拍推进判断：导演说了算，启发式只作兜底
        state = self.world.require(story_id)
        beat = self.beats.current(template, state.beat_index)
        # 公平性底线：本章里每个在场者都开口之前不许翻页——
        # 否则某位侦探可能整章都没发言就被跳过，方法论对照就落空了。
        everyone_spoke = self._everyone_spoked_in_chapter(state)
        # 硬底线：每人至少说满两轮才允许翻页。
        # 导演很容易在第一轮就判定“章节目标达成”，但一章只有一人一句
        # 独白既谈不上“回目”，也让两位侦探的对照无从展开。
        floor_reached = self._chapter_floor_reached(state)
        if beat and everyone_spoke and floor_reached and (
            decision.beat_completed or self._beat_satisfied(state, beat)
        ):
            nxt = self.beats.advance(template, state.beat_index)
            if nxt != state.beat_index:
                await self._publish(
                    DomainEvent(
                        type=EventType.BEAT_ADVANCED,
                        story_id=story_id,
                        payload={
                            "beat_index": nxt,
                            "beat_name": beat.name,
                            "reason": "director" if decision.beat_completed else "heuristic",
                            "next_beat_hint": decision.next_beat_hint,
                        },
                    )
                )
            else:
                # 已在最后一拍且该拍完成 —— 故事结束
                await self._publish(
                    DomainEvent(
                        type=EventType.STORY_ENDED,
                        story_id=story_id,
                        payload={"final_beat": beat.name, "goal": state.story_goal},
                    )
                )
        return self.world.require(story_id)

    async def _run_character(
        self, state: WorldState, character_id: str, guidance: str, template: str
    ) -> None:
        # 感知过滤：角色只知道自己该知道的
        perception = self.world.perceive(state, character_id)
        pending = guidance or f"当前场景：{state.scene.place}，请按你的性格做出反应。"

        output = await self.runtime.respond(character_id, perception, pending_event=pending)
        output, ooc = await self.guard.enforce(
            character_id,
            output,
            context=pending,
            regenerate=lambda: self.runtime.respond(
                character_id, perception, pending_event=pending
            ),
        )
        if ooc.ooc:
            await self._publish(
                DomainEvent(
                    type=EventType.OOC_FLAGGED,
                    story_id=state.story_id,
                    actor=character_id,
                    payload={"severity": ooc.severity, "reason": ooc.reason},
                )
            )

        # 内心独白
        if output.inner_thought and self.show_inner_thought:
            await self._publish(
                DomainEvent(
                    type=EventType.CHARACTER_THINKT,
                    story_id=state.story_id,
                    actor=character_id,
                    payload={"inner_thought": output.inner_thought},
                )
            )

        # 对白 + 行动
        await self._publish(
            DomainEvent(
                type=EventType.CHARACTER_SPOKE,
                story_id=state.story_id,
                actor=character_id,
                payload={
                    "dialogue": output.dialogue,
                    "inner_thought": output.inner_thought,
                    "emotion": output.emotion,
                    "action": output.action.model_dump() if output.action else None,
                    # 章节坐标：让 UI 能把发言归到正确的「回目」下
                    "beat_index": state.beat_index,
                },
            )
        )

        # 行动仲裁
        if output.action:
            result = await self.director.arbitrate(state, character_id, output.action, template)
            await self._publish(
                DomainEvent(
                    type=EventType.ACTION_RESOLVED,
                    story_id=state.story_id,
                    actor=character_id,
                    payload=result,
                )
            )
            if result.get("discovered_clue"):
                clue = result["discovered_clue"]
                await self._publish(
                    DomainEvent(
                        type=EventType.CLUE_FOUND,
                        story_id=state.story_id,
                        actor=character_id,
                        payload={
                            "clue_id": _as_text(clue.get("clue_id"))
                            or f"clue_{len(state.clues) + 1}",
                            "desc": _as_text(clue.get("desc")),
                            # 归一化知情人为 character_id（模型常填人物名）
                            "known_to": self._normalize_known_to(
                                clue.get("known_to", [character_id]), state
                            ),
                        },
                    )
                )
            if result.get("established_fact"):
                await self._publish(
                    DomainEvent(
                        type=EventType.FACT_ESTABLISHED,
                        story_id=state.story_id,
                        actor=character_id,
                        payload={"text": _as_text(result["established_fact"])},
                    )
                )

    def _normalize_known_to(self, raw: object, state: Any) -> list[str]:
        """把模型给出的知情名单归一化为 character_id。

        复用 BU-07 的名称解析（单一实现，避免两处行为不一致）。
        """
        if raw is None:
            return []
        items = [raw] if isinstance(raw, str) else list(raw)
        out: list[str] = []
        for item in items:
            text = str(item).strip()
            if not text:
                continue
            cid = self.world.resolve_name(text, state)
            if cid and cid not in out:
                out.append(cid)
        return out

    def _silent_characters(
        self, state: WorldState, dispatched: list[str], window: int = 3
    ) -> list[str]:
        """找出"被冷落"的在场角色。

        规则：若某个在场角色在最近 window 轮中从未发言，而本轮也没被调度，
        则补入本轮，防止多人故事退化为单人独白。
        """
        recent = [
            e
            for e in state.events_log
            if e.get("type") == EventType.CHARACTER_SPOKE.value
        ][-window:]
        spoken = {e.get("actor") for e in recent}
        silent = []
        for cid in state.scene.present_characters:
            if cid in dispatched or cid in spoken:
                continue
            silent.append(cid)
        return silent

    def _everyone_spoked_in_chapter(self, state: WorldState) -> bool:
        """本章内是否每个在场者都发过言。

        这是翻页的**硬底线**：导演就算判定章节目标已达成，
        只要还有人一句话没说，就不许翻过去——否则「两人各自怎么想」
        这一层就会退化成只有一个人独角戏。
        """
        in_chapter = self._events_in_current_chapter(state)
        spoken = {
            e.get("actor")
            for e in in_chapter
            if e.get("type") == EventType.CHARACTER_SPOKE.value
        }
        present = set(state.scene.present_characters)
        return bool(present) and present.issubset(spoken)

    def _chapter_floor_reached(self, state: WorldState) -> bool:
        """本章的最低互动量：每人至少说满两轮。

        导演判定“章节目标达成”不能绕过这条线——否则一章可能只跑一轮，
        两位侦探各说一句就翻页，回目被压成了一幕剧。
        """
        in_chapter = self._events_in_current_chapter(state)
        speeches = [
            e for e in in_chapter if e.get("type") == EventType.CHARACTER_SPOKE.value
        ]
        present = len(state.scene.present_characters)
        if present == 0:
            return True
        return len(speeches) >= 2 * present

    def _beat_satisfied(self, state: WorldState, beat: Any) -> bool:
        """启发式（导演不置位时的兜底）：当前章节内的发言量与线索量已达标。

        统计口径是**当前章节内**的发言（上次翻章之后），
        而不是全局累计——否则故事一开始就会因为“总共说了几句话”而连翻数章。
        达标条件：每位在场者至少发言一次，且本章至少产出两条线索。
        """
        in_chapter = self._events_in_current_chapter(state)
        speech_events = [
            e for e in in_chapter if e.get("type") == EventType.CHARACTER_SPOKE.value
        ]
        spoken = {e.get("actor") for e in speech_events}
        present = set(state.scene.present_characters)
        everyone_spoke = bool(present) and present.issubset(spoken)
        # 每人在本章至少说满两轮——避免“一轮就翻页”，章节失去互动空间
        enough_turns = len(speech_events) >= 2 * len(present)
        clues_here = sum(
            1 for e in in_chapter if e.get("type") == EventType.CLUE_FOUND.value
        )
        return everyone_spoke and enough_turns and clues_here >= 2

    def _events_in_current_chapter(self, state: WorldState) -> list[dict]:
        """当前章节内的事件（上次翻章之后的全部事件）。"""
        events: list[dict] = []
        for e in state.events_log:
            if e.get("type") == EventType.BEAT_ADVANCED.value:
                events = []
                continue
            events.append(e)
        return events

    async def _publish(self, event: DomainEvent) -> None:
        if self.bus:
            await self.bus.publish(event)
        state = self.world.get(event.story_id) if event.story_id else None
        if state is not None:
            self.world.apply(state, event)

    # ── 渲染 ────────────────────────────────────
    def render(self, story_id: str) -> str:
        """渲染剧本。故事带节拍模板时输出**分章节**形态。"""
        state = self.world.require(story_id)
        names = {
            cid: self.cards.get(cid).meta.name if self.cards.get(cid) else cid
            for cid in state.scene.present_characters
        }
        beats = self.beats.load(state.beat_template or "default")
        return self.renderer.render(
            state, names, self.show_inner_thought, beats=beats or None
        )

    async def run(
        self, story_id: str, steps: int = 5, user_inputs: list[str] | None = None
    ) -> WorldState:
        """连续推进若干步（便于 Demo / 批量评测）。"""
        user_inputs = user_inputs or []
        for i in range(steps):
            await self.step(story_id, user_inputs[i] if i < len(user_inputs) else None)
        return self.world.require(story_id)
