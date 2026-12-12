"""BU-11 蒸馏审核（HITL）—— 抽象契约层。

审核意见以 diff 形式记录，便于追溯。
默认实现见 `review.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

COLLECTION = "review_comments"


class ReviewServiceBase(ABC):
    """审核契约。"""

    @abstractmethod
    def comment(
        self,
        card_id: str,
        reviewer: str,
        dimension: str,
        comment: str,
        approved: bool = False,
    ) -> dict[str, Any]:
        """记录一条审核意见。"""

    @abstractmethod
    def comments(self, card_id: str) -> list[dict[str, Any]]:
        """取某人卡的全部审核意见。"""
