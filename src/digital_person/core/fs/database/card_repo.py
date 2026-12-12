"""BU-03 人物卡仓储 —— 人物卡的 SQL。

继承数据库模块的 `RepoBase`，因此**拿到的是共享连接**——
和其他业务模块的 repo 天然在同一个事务里。

只写 SQL，不碰业务规则：
- 「保存一张卡」→ 一条 UPSERT
- 「按 id 取卡」→ 一条 SELECT
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.core.fs.database.database_base import RepoBase
from digital_person.core.fs.database.card_model import TABLE_CARDS


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CharacterCardRepo(RepoBase):
    """人物卡仓储。"""

    # ── 写 ──────────────────────────────────────
    def save_card(self, card: CharacterCard) -> CharacterCard:
        """保存（发布 / 更新）人物卡。"""
        payload = card.model_dump(mode="json")
        self.execute(
            f"""
            INSERT INTO {TABLE_CARDS} (character_id, name, version, payload, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET
                name = excluded.name,
                version = excluded.version,
                payload = excluded.payload,
                updated_at = excluded.updated_at
            """,
            (
                card.meta.character_id,
                card.meta.name,
                card.meta.version,
                json.dumps(payload, ensure_ascii=False),
                _now(),
            ),
        )
        return card

    def delete_card(self, character_id: str) -> bool:
        cur = self.execute(
            f"DELETE FROM {TABLE_CARDS} WHERE character_id = ?", (character_id,)
        )
        return cur > 0

    # ── 读 ──────────────────────────────────────
    def get_card(self, character_id: str) -> CharacterCard | None:
        row = self.query_one(
            f"SELECT * FROM {TABLE_CARDS} WHERE character_id = ?", (character_id,)
        )
        if row is None:
            return None
        from digital_person.core.fs.database.card_model import row_to_card

        return row_to_card(row)

    def list_cards(self) -> list[CharacterCard]:
        rows = self.query_all(f"SELECT * FROM {TABLE_CARDS} ORDER BY name")
        from digital_person.core.fs.database.card_model import row_to_card

        return [row_to_card(row) for row in rows]

    def list_cards_by_work(self, work: str) -> list[CharacterCard]:
        """某部作品出的人物。

        来源作品存在卡片的 JSON 里，SQL 侧筛不了，
        所以取回来在 Python 里过滤。
        """
        out: list[CharacterCard] = []
        for card in self.list_cards():
            if work in (card.meta.source_works or []):
                out.append(card)
        return out
