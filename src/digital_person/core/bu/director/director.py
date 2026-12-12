"""BU-06 叙事导演 —— 默认实现（LLM 调度 + 约束收敛）。"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.events import EventType
from digital_person.contracts.output import DirectorDecision
from digital_person.contracts.world import WorldState
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.director.director_base import NarrativeDirectorBase
from digital_person.core.bu.story_beats.story_beats_base import StoryBeatsServiceBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase


class NarrativeDirector(NarrativeDirectorBase):
    """BU-06 主实现。"""

    def __init__(
        self,
        cards: CharacterCardServiceBase,
        beats: StoryBeatsServiceBase,
        structured: StructuredOutputServiceBase,
    ) -> None:
        self.cards = cards
        self.beats = beats
        self.structured = structured

    async def step(
        self,
        state: WorldState,
        beat_template: str = "default",
        allow_canon_deviation: bool = True,
        user_input: str | None = None,
    ) -> DirectorDecision:
        """产出一次调度决策。

        决策依据三类信息：
        1. **人物**——各角色的当前状态（情绪、意图、手上掌握的线索）
        2. **事件**——已经发生了什么（事件日志摘要）
        3. **结构**——故事目标、当前节拍、叙事规则
        """
        beat = self.beats.current(beat_template, state.beat_index)
        # 防御：查不到人物卡的 id 跳过，不能让导演因 KeyError 整个崩掉
        cards = [
            card
            for cid in state.scene.present_characters
            if (card := self.cards.get(cid)) is not None
        ]
        names = ", ".join(c.meta.name for c in cards)
        # 人物设定：稳定的性格特征（与「当前状态」区分开）
        card_brief = "\n".join(
            f"- {c.meta.name}：{c.core_traits.summary}｜思维：{c.intellect.reasoning_style}"
            for c in cards
        )
        # 方法论对照：多位侦探同框时，每人走各自的方法论，结论可以互相冲突
        methodology = self._methodology_block(state, cards)

        system = (
            "【角色：叙事导演】\n"
            "你是叙事导演。你负责**根据人物当前状态和已发生的事件**推进剧情与调度人物，"
            "但**绝不替角色写台词**。\n"
            "你的输出只包含：场景变化、要行动的人物及意图、节拍引导、"
            "当前节拍是否完成、下一拍方向。\n"
            "人物各自按自己的性格与动机行动，因此结果可能偏离原作 —— 这正是价值所在。\n"
            "\n"
            "调度原则：\n"
            "· 不要让所有人每轮都说话——挑出此刻**该说话的人**\n"
            "· 意图要具体到「他现在要干什么、为什么」，而不是「继续调查」这类空话\n"
            "· 若某角色的情绪或线索已指向某个方向，让他去推进它\n"
            "· 当前节拍的目标已达成时，置 beat_completed=true 并给出下一拍方向\n"
            "· **多人同框时必须给每人各自的意图**：在【方法论对照】里给每个人的"
            "dispatch_intents 都要贴合他本人的方法论，不得把一个人的思路安到另一个人头上；"
            "允许他们得出互相矛盾的结论，由导演保留分歧而不是强行统一"
        )
        prompt = (
            f"【故事目标】{state.story_goal or '（未设定）'}\n"
            f"【当前场景】{state.scene.place}，{state.scene.time}，"
            f"在场：{names}\n"
            f"【在场人物设定】\n{card_brief}\n"
            f"{methodology}"
            f"【人物当前状态】\n{self._character_states_block(state)}\n"
            f"【已发生的事】\n{self._event_digest(state)}\n"
            f"【已知事实】\n" + "\n".join(f"- {f}" for f in state.fact_texts()) + "\n"
            f"【已掌握线索】\n"
            + "\n".join(
                f"- {c.clue_id}：{c.desc}（知情人：{', '.join(c.known_to) or '无'}）"
                for c in state.clues
            )
            + "\n"
            f"【当前节拍】第 {state.beat_index + 1} 拍"
            f"{'／共 ' + str(self.beats.total(beat_template)) + ' 拍' if self.beats.total(beat_template) else ''}"
            f"：{beat.name if beat else '自由发挥'}："
            f"{beat.must_happen if beat else ''}\n"
            f"【导演指引】{beat.guidance if beat else ''}\n"
            f"【叙事规则】{'；'.join(state.narrative_rules) or '（无）'}\n"
            f"【允许偏离原作】{'是' if allow_canon_deviation else '否'}\n"
        )
        if user_input:
            prompt += (
                f"【用户刚刚介入了场景】{user_input}\n"
                "请把用户的行为纳入调度——它可能改变了场面或让某个人必须回应。\n"
            )
        prompt += "\n请给出本轮调度决策。"

        try:
            decision = await self.structured.generate(
                DirectorDecision, prompt=prompt, system=system, temperature=0.6
            )
        except Exception as exc:  # noqa: BLE001
            # 导演决策失败不能拖垮整个故事：退化为「在场人物依次行动」的兜底决策。
            # 真实模型上 DirectorDecision 的字段形状不稳定是常态，
            # 但故事推进必须继续。
            decision = DirectorDecision(
                dispatch=list(state.scene.present_characters),
                beat_guidance="导演输出异常，本轮由在场人物各自按性格反应。",
                notes=f"director_fallback: {exc}",
            )

        # 约束：只调度在场人物（支持模型返回人物名或 character_id）
        present = set(state.scene.present_characters)
        resolved: list[str] = []
        for item in decision.dispatch:
            cid = self._resolve_character_id(item, state)
            if cid and cid in present and cid not in resolved:
                resolved.append(cid)
        decision.dispatch = resolved
        if not decision.dispatch and present:
            decision.dispatch = [next(iter(present))]

        # 意图的 key 可能是人物名，必须与 dispatch 一样归一化为 character_id，
        # 否则会因「名字 != id」而被误删（模型确实填了，但看着像没填）。
        intents: dict[str, str] = {}
        for key, intent in (decision.dispatch_intents or {}).items():
            cid = self._resolve_character_id(str(key), state)
            if cid and cid in resolved:
                intents[cid] = str(intent)
        # 兜底：被调度却没拿到意图的人，按其人物卡的方法论生成一条，
        # 保证「每人都有自己的一条线」不会因为模型漏填而失效。
        for cid in resolved:
            if not intents.get(cid):
                intents[cid] = self._fallback_intent(cid, state, beat)
        decision.dispatch_intents = intents
        return decision

    def _methodology_block(self, state: WorldState, cards: list[Any]) -> str:
        """方法论对照块 —— 导演据此给每人分配各自的一条线。

        多位侦探同框时（本项目最典型的场景：福尔摩斯 × 波洛），
        他们看到的是**同一套线索与细节**，但走的路必须不同。
        """
        if len(cards) < 2:
            return ""
        lines = ["【方法论对照】（同框者共享同一套线索，但各走各的路）"]
        for card in cards:
            st = state.character_state(card.meta.character_id)
            focus = st.known_clue_ids if st else []
            lines.append(
                f"- {card.meta.name}：{card.intellect.reasoning_style}"
                f"｜擅长：{'、'.join(card.intellect.cognitive_strengths[:3]) or '（未定义）'}"
                f"｜手上线索：{'、'.join(focus) if focus else '（暂无）'}"
            )
        lines.append(
            "→ 请让每人的意图明确落在**他自己的方法论**上；"
            "两人得出不同结论是合理的，不必调和。"
        )
        return "\n".join(lines) + "\n"

    def _fallback_intent(self, character_id: str, state: WorldState, beat: Any) -> str:
        """导演漏给意图时的兜底 —— 用人物卡的方法论拼一条具体指令。"""
        card = self.cards.get(character_id)
        if card is None:
            return ""
        st = state.character_state(character_id)
        clue_ids = st.known_clue_ids if st else []
        clue_part = (
            f"就你已掌握的线索（{'、'.join(clue_ids)}）做下一步验证"
            if clue_ids
            else "先在现场找出一个别人还没注意的细节"
        )
        return (
            f"按你自己的方法论（{card.intellect.reasoning_style}）{clue_part}；"
            f"当前章节要做的事是：{beat.must_happen if beat else '推进剧情'}"
        )

    # ── 调度依据的构造 ──────────────────────────
    def _character_states_block(self, state: WorldState) -> str:
        """人物当前状态块 —— 导演据此判断「谁该说话、怎么说话」。"""
        lines: list[str] = []
        for cid in state.scene.present_characters:
            card = self.cards.get(cid)
            name = card.meta.name if card else cid
            st = state.character_state(cid)
            if st is None:
                lines.append(f"- {name}：刚进入场景，无特殊状态")
                continue
            bits = []
            if st.emotion:
                bits.append(f"情绪={st.emotion}")
            if st.current_intent:
                bits.append(f"当前意图={st.current_intent}")
            if st.personal_goal:
                bits.append(f"私人目标={st.personal_goal}")
            if st.known_clue_ids:
                bits.append(f"已掌握线索={', '.join(st.known_clue_ids)}")
            if st.spoken_turns:
                bits.append(f"已发言{st.spoken_turns}次")
            if st.last_line:
                bits.append(f"上一句=「{st.last_line}」")
            if st.relations:
                rels = "，".join(f"对{k}: {v}" for k, v in st.relations.items())
                bits.append(f"关系={rels}")
            lines.append(f"- {name}：" + ("；".join(bits) if bits else "无特殊状态"))
        return "\n".join(lines) or "（无）"

    def _event_digest(self, state: WorldState, limit: int = 12) -> str:
        """已发生事件摘要 —— 导演据此判断故事走到哪了。"""
        relevant = [
            e
            for e in state.events_log
            if e.get("type")
            in (
                EventType.CHARACTER_SPOKE.value,
                EventType.CLUE_FOUND.value,
                EventType.FACT_ESTABLISHED.value,
                EventType.ACTION_RESOLVED.value,
                EventType.USER_INPUT.value,
                EventType.BEAT_ADVANCED.value,
                EventType.CHARACTER_ENTERED.value,
                EventType.CHARACTER_LEFT.value,
                EventType.SCENE_UPDATED.value,
            )
        ]
        if not relevant:
            return "（故事刚刚开始）"
        lines: list[str] = []
        for e in relevant[-limit:]:
            actor = e.get("actor")
            payload = e.get("payload") or {}
            etype = e.get("type")
            if etype == EventType.CHARACTER_SPOKE.value:
                text = payload.get("dialogue", "")
                emo = payload.get("emotion")
                who = self._display_name(actor)
                lines.append(f"- {who}说：「{text}」" + (f"（{emo}）" if emo else ""))
            elif etype == EventType.CLUE_FOUND.value:
                lines.append(
                    f"- 发现线索 {payload.get('clue_id', '')}：{payload.get('desc', '')}"
                )
            elif etype == EventType.FACT_ESTABLISHED.value:
                lines.append(f"- 确立事实：{payload.get('text', '')}")
            elif etype == EventType.ACTION_RESOLVED.value:
                res = payload.get("result", "")
                if res:
                    lines.append(f"- {self._display_name(actor)}的行动结果：{res}")
            elif etype == EventType.USER_INPUT.value:
                lines.append(f"- 用户介入：{payload.get('text', '')}")
            elif etype == EventType.BEAT_ADVANCED.value:
                lines.append(f"- 进入新节拍：{payload.get('beat_name', '')}")
            elif etype == EventType.SCENE_UPDATED.value:
                where = payload.get("place")
                if where:
                    lines.append(f"- 场景转到：{where}")
        return "\n".join(lines[-limit:]) or "（无）"

    def _display_name(self, character_id: str | None) -> str:
        if not character_id:
            return "某人"
        card = self.cards.get(character_id)
        return card.meta.name if card else character_id

    def _resolve_character_id(self, item: str, state: WorldState) -> str | None:
        """把模型返回的人物名或 id 统一解析为 character_id。"""
        candidate = (item or "").strip()
        if not candidate:
            return None
        if candidate in state.scene.present_characters:
            return candidate
        for cid in state.scene.present_characters:
            card = self.cards.get(cid)
            if card is None:
                continue
            if candidate == card.meta.name or candidate in card.meta.aliases:
                return cid
        # 模糊匹配：包含关系
        for cid in state.scene.present_characters:
            card = self.cards.get(cid)
            if card and candidate and (candidate in card.meta.name or card.meta.name in candidate):
                return cid
        return None

    async def arbitrate(
        self,
        state: WorldState,
        character_id: str,
        action: Any,
        beat_template: str = "default",
    ) -> dict[str, Any]:
        """裁定一次行动的成败与后果。"""
        action_desc = action.model_dump() if hasattr(action, "model_dump") else str(action)
        system = (
            "【角色：行动仲裁】\n"
            "你是叙事导演，负责裁定人物行动的结果。"
            "结果要符合逻辑（成功/失败各有代价），并推动剧情。"
        )
        prompt = (
            f"【场景】{state.scene.place}，{state.scene.time}\n"
            f"【人物】{character_id}\n"
            f"【行动】{json.dumps(action_desc, ensure_ascii=False)}\n"
            f"【已知事实】{'; '.join(state.fact_texts()) or '（无）'}\n"
            f"【当前节拍】{self.beats.current(beat_template, state.beat_index)}\n\n"
            "输出 JSON：{result, discovered_clue, established_fact, scene_change, notes}\n"
            "其中 discovered_clue / established_fact / scene_change 若无则填 null。"
            "discovered_clue 的格式为 {clue_id, desc, known_to}，known_to 填发现者。"
        )
        raw = await self.structured.generate_dict(
            {
                "type": "object",
                "properties": {
                    "result": {"type": "string"},
                    "discovered_clue": {"type": "object", "nullable": True},
                    "established_fact": {"type": "string", "nullable": True},
                    "scene_change": {"type": "object", "nullable": True},
                    "notes": {"type": "string"},
                },
                "required": ["result", "notes"],
            },
            prompt,
            system=system,
        )
        return raw
