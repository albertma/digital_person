"""BU-04 人物运行时 —— 默认实现。"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from digital_person.contracts.character import Action, CharacterCard
from digital_person.contracts.output import CharacterOutput, Perception
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.runtime.runtime_base import (
    CharacterRuntimeBase,
    PerceptionFilterBase,
    PersonaRendererBase,
)
from digital_person.core.fs.memory.memory_base import MemoryServiceBase
from digital_person.core.fs.observability.observability_base import ObservabilityBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase
from digital_person.core.fs.vector.vector_base import VectorServiceBase


class _NullObservability(ObservabilityBase):
    """零副作用的观测器 —— 组合根未注入时的占位。

    真实实现由组合根（app/container.py）注入 FS-09 的默认实现，
    这里只保证 BU-04 在任何装配下都能工作。
    """

    def log(self, level: str, message: str, context: dict[str, Any] | None = None) -> None:
        return None

    def debug(self, message: str, context: dict[str, Any] | None = None) -> None:
        return None

    def info(self, message: str, context: dict[str, Any] | None = None) -> None:
        return None

    def warning(self, message: str, context: dict[str, Any] | None = None) -> None:
        return None

    def error(self, message: str, context: dict[str, Any] | None = None) -> None:
        return None

    def metric(self, name: str, value: float, tags: dict[str, Any] | None = None) -> None:
        return None

    def metric_total(self, name: str) -> float:
        return 0.0

    def metric_avg(self, name: str) -> float:
        return 0.0

    @contextmanager
    def trace(self, name: str, **attrs: Any):
        yield ""


class PersonaRenderer(PersonaRendererBase):
    """人物卡 → 结构化 System Prompt。

    这是"像不像本人"的第一道闸门：把卡片编译成明确的指令段落。
    """

    def render_minimal(self, card: CharacterCard) -> str:
        """退化 Persona —— 对照组用：只给身份，不给任何人物设定。

        这是「裸 LLM 扮演该人物」的基线：模型完全依靠自身的通用知识，
        只能从名字与作品名推想人物。用于量化人物卡带来的增量。
        """
        lines = [f"[角色身份]\n你是{card.meta.name}"]
        if card.meta.aliases:
            lines.append(f"别名：{'、'.join(card.meta.aliases)}")
        if card.meta.source_works:
            lines.append(f"出身：{'、'.join(card.meta.source_works)}")
        lines.append(
            "[行为准则]\n"
            "1. 你与当前场景中的人物互动是既定事实（这可能是你原本世界之外的人），"
            "不要因此惊讶或质疑其存在。\n"
            "2. 尽量简短自然，像人在说话。"
        )
        lines.append(self._output_format_block())
        return "\n\n".join(lines)

    def render(self, card: CharacterCard, include_cross_work: bool = False) -> str:
        """人物卡 → 结构化 System Prompt。

        include_cross_work=False（默认）：不渲染「跨作品隔离」类约束。
        混合故事中人物已被授权同框，再渲染这些约束会导致角色无法正常互动。
        """
        parts: list[str] = []

        parts.append(f"[角色身份]\n你是{card.meta.name}")
        if card.meta.aliases:
            parts.append(f"别名：{'、'.join(card.meta.aliases)}")
        if card.meta.source_works:
            parts.append(f"出身：{'、'.join(card.meta.source_works)}")

        # ── 人物总纲 ──────────────────────────────
        #
        # 放在**最前面**（身份之后、性格之前）。
        #
        # 理由：这份提示词其余部分全是**并列清单**
        # （性格三条 / 思维三条 / 表达五条 / 行为三条……），
        # 每一段都在回答「他有哪些属性」，
        # 没有一段回答「**这个人整体是什么样的人**」。
        # 总纲是唯一有因果结构的文字，应该最先被读到。
        if card.profile.overview or card.profile.throughlines:
            block = []
            if card.profile.overview:
                block.append(card.profile.overview)
                block.append(
                    "※ 这是你**一贯的内在逻辑**，不是对当前事件的描述。"
                    "\n※ 遇到需要你拿主意的事，按这个逻辑走。"
                )
            if card.profile.throughlines:
                if block:
                    block.append("")
                block.append("[这个人的行事主线]")
                for line in card.profile.throughlines:
                    block.append(f"- {line.title}：{line.chain}")
                block.append(
                    "※ 这些是他一贯的行事套路，不是这一场发生的事。"
                )
            parts.append("[人物总纲]\n" + "\n".join(block))

        parts.append(
            "[性格]\n"
            f"{card.core_traits.summary}\n"
            + "\n".join(
                f"- {t.name}（强度 {t.intensity:.1f}）" for t in card.core_traits.traits
            )
        )
        if card.core_traits.contradictions:
            parts.append(
                "[性格中的矛盾]\n"
                + "\n".join(f"- {c.trait}：{c.detail}" for c in card.core_traits.contradictions)
            )

        parts.append(
            "[思维与智力]\n"
            f"推理方式：{card.intellect.reasoning_style}\n"
            f"擅长：{'、'.join(card.intellect.cognitive_strengths) or '（未定义）'}\n"
            f"盲区：{'、'.join(card.intellect.cognitive_biases) or '（未定义）'}"
        )
        # 思考习惯的**全部**条目。
        #
        # 之前只把前三条拼进 ``reasoning_style``，其余条目在演绎时看不到——
        # 也就是说抽出来的思考习惯有一部分**根本没进 prompt**，
        # 「用来驱动人物在新故事里行动」这个用途就落空了。
        if card.intellect.thinking_habits:
            habits = "\n".join(f"- {h}" for h in card.intellect.thinking_habits)
            parts.append(
                "[思考习惯 —— 遇到事情时你脑子里怎么转]\n"
                f"{habits}\n"
                "※ 这些是你的**固定套路**，不是对当前事件的描述。\n"
                "※ 遇到需要你拿主意的事，按这些套路推进；"
                "必要时说出你正在这么推。"
            )

        domains = "、".join(f"{d.name}（{d.depth}）" for d in card.knowledge.domains)
        parts.append(f"[知识]\n精通领域：{domains or '（未定义）'}")
        if card.knowledge.notable_ignorance:
            parts.append(
                "[知识边界 —— 必须遵守]\n"
                "你**不知道**以下内容，不要提及、不要假装了解：\n"
                + "\n".join(f"- {i}" for i in card.knowledge.notable_ignorance)
            )

        parts.append(
            "[世界观与价值观]\n"
            f"世界观：{card.worldview.worldview}\n"
            f"价值观：{card.worldview.values}\n"
            f"人生观：{card.worldview.life_philosophy}\n"
            f"道德底线：{'；'.join(card.worldview.moral_boundaries) or '（未定义）'}"
        )

        if card.motivations:
            parts.append("[动机]\n" + "\n".join(f"- {m}" for m in card.motivations))

        parts.append(
            "[表达习惯]\n"
            f"语气：{card.expression_style.tone}\n"
            f"句式：{card.expression_style.sentence_style or '（未定义）'}\n"
            f"口头禅：{'、'.join(card.expression_style.catchphrases) or '（无）'}\n"
            f"用词：{card.expression_style.vocabulary or '（未定义）'}"
        )
        # 表达习惯的**全部**条目（同上：之前只进了前三条）。
        if card.expression_style.habits:
            habits = "\n".join(f"- {h}" for h in card.expression_style.habits)
            parts.append(
                "[表达习惯的细节 —— 你怎么把一件事说出来]\n"
                f"{habits}\n"
                "※ 这是你**表达事物和思想**时反复出现的方式，"
                "不是这一场要说的话。"
                "※ 用来在**新故事**里保持同样的说话方式。"
            )
        if card.expression_style.address_habits:
            habits = "；".join(
                f"称{k}为「{v}」" for k, v in card.expression_style.address_habits.items()
            )
            parts.append(f"称呼习惯：{habits}")

        parts.append(
            "[行为习惯]\n"
            f"决策模式：{card.behavior_style.decision_pattern or '（未定义）'}\n"
            f"社交模式：{card.behavior_style.social_pattern or '（未定义）'}\n"
            f"微动作：{'、'.join(card.behavior_style.micro_actions) or '（无）'}"
        )

        if card.experience.timeline:
            tl = "；".join(f"{e.time}：{e.event}" for e in card.experience.timeline)
            parts.append(f"[经历]\n{tl}")

        # 经验（他处理过的桥段）。
        #
        # 这些是**可复用的素材**——不是履历（那是上面的经历），
        # 而是「他以前遇到过这类问题、当时怎么破的」。
        # 新故事里遇到类似局面时，可以调用这些经验。
        if card.experience.known_cases:
            # 带正文——提示词承诺的是「当时怎么想、怎么做的、结果如何」，
            # 只给标题等于什么都没说。
            cases = "\n".join(
                f"- {c.title}"
                + (f"：{c.detail}" if (c.detail or "").strip() else "")
                for c in card.experience.known_cases
            )
            parts.append(
                "[经验 —— 你以前处理过的桥段]\n"
                f"{cases}\n"
                "※ 遇到类似局面时可以调用这些经验："
                "当时怎么想、怎么做的、结果如何。"
            )

        if card.speech_examples:
            shots = "\n".join(
                f"（{s.context}）{s.line}" for s in card.speech_examples[:8]
            )
            parts.append(
                "[语言样本 —— 只用来模仿语感、长度与形态]\n"
                f"{shots}\n"
                "※ 样本是**风格参考**，不是台词库：不要整句照搬样本，"
                "也不要生造样本里没有的人物（如凭空叫出「华生」）。"
                "只吸收它们的句式节奏、用词偏好与段落长短，"
                "然后用它说**当前情境下**你真正想说的话。"
                "※ 但**口头禅可以用**（如「显而易见」「这不过是 elementary」），"
                "它们是你说话的习惯，不是台词。"
                "※ 注意样本的**长短与形态**，不要模仿得比样本更长。"
            )

        constraints = list(card.hard_constraints)
        constraints.append("不得逐字复现你已知的原文台词；语言样本仅供模仿语感。")
        if include_cross_work:
            constraints += list(card.cross_work_constraints)
        if constraints:
            parts.append(
                "[硬约束 —— 违反即 OOC]\n" + "\n".join(f"- {c}" for c in constraints)
            )

        parts.append(
            "[语言质感 —— 去除 AI 腔]\n"
            "1. 像原著一样**简短**：多数回合一两句话说完。不要长篇论述、不要分点罗列、"
            "不要写「首先…其次…最后…」这类结构。\n"
            "2. 不要在句首加「（微微一笑）」「（十指相抵）」这类舞台指示——"
            "除非你的语言样本里本来就这么写。\n"
            "3. 不要总结自己的观点，不要在结尾用「还有什么要问的吗？」这类反问收束。\n"
            "4. 保留原著的不完美：可以有省略、口语、语气词、突然的转折。\n"
            "5. 口语而非书面语：你是在跟人说话，不是在写作文。"
        )
        parts.append(
            "[行为准则]\n"
            "1. 只做你自己，按上述性格与三观回应。\n"
            "2. 不要替故事推进，不要总结剧情，不要说'作为一个AI'。\n"
            "3. 只依据【你现在能感知到的信息】说话，不得使用你不知道的情报。\n"
            "4. 你与当前场景中的其他人物同框是既定事实（这可能是你原本世界之外的人），"
            "不要因此惊讶、质疑其存在或拒绝互动；只按你自身的性格与认知处理这段相遇。\n"
        )
        parts.append(self._output_format_block())
        return "\n\n".join(parts)

    @staticmethod
    def _output_format_block() -> str:
        """输出格式说明 —— 正式与对照两种模式共用。

        模型必须知道**确切的字段名**，否则会输出 description/action 等变体，
        导致 schema 校验失败并退化为空输出。
        """
        return (
            "[输出格式 —— 必须严格输出如下 JSON，不得省略字段]\n"
            "{\n"
            '  "inner_thought": "你的内心推演（第一人称）",\n'
            '  "dialogue": "你说出口的话（角色口吻）",\n'
            '  "action": {"type": "examine|move|confront|conceal|speak|investigate", '
            '"target": "对象", "note": "具体动作描述"},\n'
            '  "emotion": "此刻的情绪（一两个词）",\n'
            '  "memory_updates": [{"type": "episodic", "content": "值得记住的一件事", '
            '"importance": 0.0-1.0}],\n'
            '  "knowledge_needed": []\n'
            "}\n"
            "注意：即使没有行动，action 也要给出一个合理的当前动作；"
            "inner_thought 与 emotion 不得为空；不要输出 JSON 以外的任何文字。"
        )


class PerceptionFilter(PerceptionFilterBase):
    """感知过滤 —— 防"上帝视角"的可见性裁剪。

    原则：角色只能看到自己应当知道的：所见线索（known_to 含自己）、已确立事实、在场人物。
    """

    def filter(
        self,
        character_id: str,
        known_clues: list[Any],
        facts: list[str],
        present_characters: list[str],
        scene_description: str | None = None,
        recent_events: list[str] | None = None,
    ) -> Perception:
        visible = []
        for clue in known_clues:
            known_to = getattr(clue, "known_to", []) or []
            if character_id in known_to or not known_to:
                visible.append(clue.clue_id)
        return Perception(
            character_id=character_id,
            visible_characters=[c for c in present_characters if c != character_id],
            visible_clues=visible,
            known_facts=list(facts),
            scene_description=scene_description,
            recent_events=list(recent_events or []),
        )


class CharacterRuntime(CharacterRuntimeBase):
    """BU-04 主实现。"""

    def __init__(
        self,
        cards: CharacterCardServiceBase,
        structured: StructuredOutputServiceBase,
        memory: MemoryServiceBase,
        vectors: VectorServiceBase,
        renderer: PersonaRendererBase | None = None,
        perception: PerceptionFilterBase | None = None,
        obs: ObservabilityBase | None = None,
    ) -> None:
        self.cards = cards
        self.structured = structured
        self.memory = memory
        self.vectors = vectors
        self.renderer = renderer or PersonaRenderer()
        self.perception = perception or PerceptionFilter()
        # 观测器必须由组合根注入；未注入时用一个无副作用的最小实现，
        # 避免 BU → FS 的实现层耦合。
        self.obs = obs if obs is not None else _NullObservability()

    async def respond(
        self,
        character_id: str,
        perception: Perception,
        pending_event: str = "",
        extra_context: list[Any] | None = None,
        use_card: bool = True,
    ) -> CharacterOutput:
        """生成一次人物响应（四元组）。

        use_card=False：对照组模式，只注入身份，不注入人物卡设定。
        """
        card = self.cards.require(character_id)
        system = (
            self.renderer.render(card)
            if use_card
            else self.renderer.render_minimal(card)
        )

        context_blocks: list[str] = []
        context_blocks.append(f"【当前场景】{perception.scene_description or ''}")
        if perception.visible_characters:
            names = ", ".join(self.display_name(c) for c in perception.visible_characters)
            context_blocks.append(f"【在场人物】{names}")
        if perception.visible_clues:
            context_blocks.append(f"【你已掌握的线索】{', '.join(perception.visible_clues)}")
        if perception.visible_clue_details:
            context_blocks.append(
                "【线索详情（与你看到的一致）】\n"
                + "\n".join(f"- {d}" for d in perception.visible_clue_details)
            )
        if perception.known_facts:
            context_blocks.append("【已知事实】\n" + "\n".join(f"- {f}" for f in perception.known_facts))
        if perception.recent_events:
            context_blocks.append("【刚刚发生】\n" + "\n".join(f"- {e}" for e in perception.recent_events))

        memory_block = self.memory.assemble(f"story:{perception.character_id}", query=pending_event)
        if memory_block:
            context_blocks.append(memory_block)

        knowledge = self._knowledge_block(card, pending_event) if use_card else ""
        if knowledge:
            context_blocks.append(knowledge)

        if pending_event:
            context_blocks.append(f"【需要你回应的情境】{pending_event}")

        prompt = "\n\n".join(context_blocks)

        try:
            output = await self.structured.generate(
                CharacterOutput,
                prompt=prompt,
                system=system,
                temperature=0.8,
                extra_context=extra_context,
                max_retries=1,
            )
        except Exception as exc:  # noqa: BLE001
            # 降级：宁可输出不完整的角色，也不能让整个故事中断
            self.obs.warning(
                "人物结构化输出失败，已降级", {"character_id": character_id, "error": str(exc)}
            )
            output = CharacterOutput(
                inner_thought="（推演未能成形）",
                dialogue="……",
                action=Action(type="observe", target="当前场景"),
                emotion="沉思",
            )
        self._persist_memory(character_id, output, use_card=use_card)
        return output

    def display_name(self, character_id: str) -> str:
        """把内部 ID 转成可读人名（注入 prompt，避免对白里出现 ID）。"""
        card = self.cards.get(character_id)
        return card.meta.name if card else character_id

    def _knowledge_block(self, card: CharacterCard, query: str) -> str:
        """按需检索角色知识库（RAG）。"""
        collection = f"knowledge::{card.meta.character_id}"
        hits = self.vectors.search(collection, query or card.meta.name, top_k=3)
        if not hits:
            return ""
        lines = "\n".join(f"- {h.text}" for h in hits)
        return f"【你掌握的相关知识】\n{lines}"

    def _persist_memory(
        self, character_id: str, output: CharacterOutput, use_card: bool = True
    ) -> None:
        """写入记忆。对照组使用独立作用域，避免污染正式角色的记忆。"""
        scope = f"story:{character_id}" if use_card else f"baseline:{character_id}"
        for update in output.memory_updates:
            self.memory.append(
                scope, update.type, update.content, importance=update.importance
            )
