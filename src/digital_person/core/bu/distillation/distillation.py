"""BU-02 人物蒸馏 —— 默认实现（多角度召回 + 维度化抽取）。"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.core.bu.corpus.corpus_base import CorpusServiceBase
from digital_person.core.bu.distillation.distillation_base import DistillationServiceBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase
from digital_person.core.fs.vector.vector_base import VectorServiceBase


class DistillationService(DistillationServiceBase):
    """BU-02 主实现。"""

    def __init__(
        self,
        corpus: CorpusServiceBase,
        vectors: VectorServiceBase,
        structured: StructuredOutputServiceBase,
    ) -> None:
        self.corpus = corpus
        self.vectors = vectors
        self.structured = structured

    async def distill(
        self,
        work: str,
        character_name: str,
        author: str | None = None,
        snapshot: str = "canon",
        character_id: str | None = None,
    ) -> CharacterCard:
        """蒸馏出人物卡草稿。"""
        character_id = character_id or f"{character_name.lower().replace(' ', '_')}_{snapshot}"

        # ① 检索该人物相关语料（多角度召回，避免单一视角）
        queries = [
            character_name,
            f"{character_name} 说话 语气",
            f"{character_name} 推理 观察",
            f"{character_name} 价值观 信念",
            f"{character_name} 习惯 表情",
        ]
        retrieved: dict[str, dict[str, Any]] = {}
        for query in queries:
            for hit in self.vectors.search(f"corpus::{work}", query, top_k=6):
                retrieved.setdefault(hit.doc_id, {"text": hit.text, "meta": hit.metadata})

        evidence_blocks = "\n\n".join(
            f"[{i + 1}] （{v['meta'].get('source', '')}）\n{v['text']}"
            for i, v in enumerate(retrieved.values())
        )

        # ② 维度化抽取
        raw = await self.structured.generate(
            CharacterCard,
            prompt=(
                f"请从以下《{work}》原文片段中蒸馏出人物「{character_name}」的完整人物卡。\n"
                f"作者：{author or '未标注'}\n"
                f"状态快照：{snapshot}\n\n"
                f"【原文片段】\n{evidence_blocks or '（无片段）'}\n\n"
                "要求：\n"
                "1. 只使用片段中出现的信息，不要编造。\n"
                "2. 每个 trait / domain / timeline 事件都必须填 evidence，"
                "quote 填原文片段（可截短），source 填出处。\n"
                "3. 没有证据支撑的判断放到 core_traits.contradictions 或 inference 描述里，"
                "不要伪装成 canon。\n"
                "4. knowledge.notable_ignorance 填人物明确不知道/不擅长的事物（若无则留空）。\n"
                "5. expression_style 要具体到口头禅、称呼、句式；"
                "behavior_style 要具体到微动作与决策模式。\n"
                "6. meta.character_id = '" + character_id + "'，"
                f"meta.name = '{character_name}'，"
                f"meta.source_works = ['{work}']。"
            ),
            system=(
                "【角色：人物蒸馏】\n"
                "你是文学人物分析专家。你的输出必须严格符合给定 schema，"
                "并且每条结论都能在原文片段中找到依据。"
            ),
            temperature=0.3,
        )

        # ③ 证据清洗与置信度标注
        raw = self._normalize_evidence(raw)
        raw.meta.distilled_by = "model"
        return raw

    def _normalize_evidence(self, card: CharacterCard) -> CharacterCard:
        """把无证据的特质标记为 inferred，并把非法 signal 归一。"""
        allowed = {"self_statement", "others_view", "narrator", "behavior_result"}
        groups = [
            card.core_traits.traits,
            card.core_traits.contradictions,
            card.knowledge.domains,
            card.experience.timeline,
        ]
        for group in groups:
            for item in group:
                for ev in item.evidence:
                    if ev.signal not in allowed:
                        ev.signal = "narrator"
                    if not ev.source:
                        ev.source = "未知出处"
                if not item.evidence and hasattr(item, "evidence"):
                    # 无证据 → 标注为推断
                    for ev in item.evidence:
                        ev.strength = "inferred"
        return card

    def build_knowledge_index(self, card: CharacterCard) -> int:
        """把人物卡蒸馏出的知识写入 RAG 索引（供运行时按需检索）。"""
        collection = f"knowledge::{card.meta.character_id}"
        count = 0
        for domain in card.knowledge.domains:
            for ev in domain.evidence:
                self.vectors.index(
                    collection,
                    f"{card.meta.character_id}:{count}",
                    ev.quote,
                    {"source": ev.source, "domain": domain.name, "signal": ev.signal},
                )
                count += 1
        for example in card.speech_examples:
            self.vectors.index(
                collection,
                f"{card.meta.character_id}:speech:{count}",
                f"{example.context}：{example.line}",
                {
                    "source": example.source or "原文",
                    "domain": "表达样本",
                    "signal": "self_statement",
                },
            )
            count += 1
        return count
