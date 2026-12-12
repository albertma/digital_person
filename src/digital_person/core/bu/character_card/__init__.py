"""BU-03 人物卡管理 —— 模块封装。"""

from digital_person.core.bu.character_card.character_card_base import COLLECTION, CharacterCardServiceBase
from digital_person.core.bu.character_card.character_card import CharacterCardService

__all__ = ["COLLECTION", "CharacterCardService", "CharacterCardServiceBase"]
