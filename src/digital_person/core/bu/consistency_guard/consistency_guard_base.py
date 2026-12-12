"""BU-05 一致性守卫（OOC Guard）—— 抽象契约层。

与 BU-04 完全解耦：裁判只看「人物卡 + 待检输出 + 上下文」，
不继承演员的上下文偏见，从而避免"自己给自己打分"。

默认实现见 `consistency_guard.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable

from digital_person.contracts.output import CharacterOutput, OOCVerdict

SEVERITY_ORDER = {"none": 0, "minor": 1, "major": 2}


class ConsistencyGuardBase(ABC):
    """一致性守卫契约。"""

    @abstractmethod
    async def check(
        self,
        character_id: str,
        output: CharacterOutput,
        context: str = "",
    ) -> OOCVerdict:
        """判定一次输出是否 OOC。"""

    @abstractmethod
    async def enforce(
        self,
        character_id: str,
        output: CharacterOutput,
        context: str = "",
        regenerate: Callable[[], Awaitable[CharacterOutput]] | None = None,
    ) -> tuple[CharacterOutput, OOCVerdict]:
        """检查并按需重写。`regenerate` 为可调用对象（由调用方注入重生成逻辑）。"""
