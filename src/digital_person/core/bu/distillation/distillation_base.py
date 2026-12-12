"""BU-02 人物蒸馏 —— 抽象契约层。

从语料抽取人物卡草稿。维度：性格 / 智商 / 知识 / 经历 / 经验 / 三观 / 表达 / 行为。

铁律：每个特质必须带证据（quote + 出处）；无证据者标记 inferred。
默认实现见 `distillation.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.character import CharacterCard

DIMENSIONS = [
    "core_traits",
    "intellect",
    "knowledge",
    "experience",
    "worldview",
    "expression_style",
    "behavior_style",
]


class DistillationServiceBase(ABC):
    """蒸馏契约。"""

    @abstractmethod
    async def distill(
        self,
        work: str,
        character_name: str,
        author: str | None = None,
        snapshot: str = "canon",
        character_id: str | None = None,
    ) -> CharacterCard:
        """蒸馏出人物卡草稿。"""

    @abstractmethod
    def build_knowledge_index(self, card: CharacterCard) -> int:
        """把人物卡蒸馏出的知识写入 RAG 索引（供运行时按需检索）。"""
