"""BU-11 蒸馏审核 —— 默认实现（存储化审核记录）。"""

from __future__ import annotations

from typing import Any

from digital_person.core.bu.review.review_base import COLLECTION, ReviewServiceBase
from digital_person.core.fs.storage.storage_base import StorageBase


class ReviewService(ReviewServiceBase):
    """BU-11 主实现。审核意见以 diff 形式记录，便于追溯。"""

    COLLECTION = COLLECTION

    def __init__(self, store: StorageBase) -> None:
        self.store = store

    def comment(
        self,
        card_id: str,
        reviewer: str,
        dimension: str,
        comment: str,
        approved: bool = False,
    ) -> dict[str, Any]:
        record = {
            "review_id": self.store.new_id("rv_"),
            "card_id": card_id,
            "reviewer": reviewer,
            "dimension": dimension,
            "comment": comment,
            "approved": approved,
        }
        self.store.save(self.COLLECTION, record["review_id"], record)
        return record

    def comments(self, card_id: str) -> list[dict[str, Any]]:
        return self.store.query(self.COLLECTION, card_id=card_id)
