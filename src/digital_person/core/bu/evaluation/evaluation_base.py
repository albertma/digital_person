"""BU-10 评测服务 —— 抽象契约层。

静态评测（不看模型，只看人物卡完备度）与 OOC 率统计。
默认实现见 `evaluation.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from digital_person.contracts.character import CharacterCard


@dataclass
class EvalReport:
    """静态评测报告。"""

    character_id: str
    evidence_coverage: float
    ooc_rate: float
    unknown_dimensions: list[str]
    notes: list[str]

    def summary(self) -> str:
        return (
            f"[{self.character_id}] 证据覆盖率 {self.evidence_coverage:.0%}｜"
            f"OOC 率 {self.ooc_rate:.0%}｜薄弱维度 {', '.join(self.unknown_dimensions) or '无'}"
        )


class EvaluationServiceBase(ABC):
    """评测契约。"""

    @abstractmethod
    def static_eval(self, card: CharacterCard) -> EvalReport:
        """静态评测：不跑模型，只看人物卡本身的完备度。"""

    @abstractmethod
    async def ooc_rate(self, character_id: str, samples: list[Any]) -> float:
        """对一组输出做 OOC 判定，返回违规比例。"""
