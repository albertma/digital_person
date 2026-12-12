"""BU-03 人物卡管理 —— 默认实现（基于仓储落库）。

人物卡以前只活在内存里——进程一退，用户在页面上确认保存的修改就没了。
现在它存在 SQLite 的 `character_cards` 表里（见 `core/fs/database/card_model.py` / `card_repo.py`），
跟着人物库用同一个数据库、同一个连接、同一个事务边界。
"""

from __future__ import annotations

from digital_person.contracts.character import CharacterCard
from digital_person.core.bu.character_card.character_card_base import (
    CharacterCardRepoBase,
    CharacterCardServiceBase,
)


class CharacterCardService(CharacterCardServiceBase):
    """BU-03 主实现。"""

    def __init__(self, repo: CharacterCardRepoBase) -> None:
        self.repo = repo

    # ── 写 ──────────────────────────────────────
    def save(self, card: CharacterCard) -> CharacterCard:
        self.repo.save_card(card)
        return card

    def update(self, card: CharacterCard) -> CharacterCard:
        existing = self.get(card.meta.character_id)
        if existing is None:
            raise KeyError(f"人物卡不存在: {card.meta.character_id}")
        card.meta.version = f"{existing.meta.version}+1"
        return self.save(card)

    def delete(self, character_id: str) -> bool:
        return self.repo.delete_card(character_id)

    # ── 读 ──────────────────────────────────────
    def get(self, character_id: str) -> CharacterCard | None:
        return self.repo.get_card(character_id)

    def require(self, character_id: str) -> CharacterCard:
        card = self.get(character_id)
        if card is None:
            raise KeyError(f"人物卡不存在: {character_id}")
        return card

    def list_by_work(self, work: str) -> list[CharacterCard]:
        return self.repo.list_cards_by_work(work)

    def list_all(self) -> list[CharacterCard]:
        return self.repo.list_cards()

    def get_snapshot(self, character_id: str, snapshot: str) -> CharacterCard | None:
        """按状态快照取人物卡（青年态 / 后期态）。"""
        card = self.get(character_id)
        if card is None:
            return None
        if card.meta.snapshot == snapshot:
            return card
        # 演示实现：以 base_<snapshot> 约定存放变体
        variant = self.get(f"{character_id}#{snapshot}")
        return variant or card
