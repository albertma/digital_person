"""BU-13 人物库 —— 手工录入 + RAG 抽取。"""

from digital_person.core.bu.character_library.character_library import (
    CharacterLibraryService,
)
from digital_person.core.bu.character_library.character_library_base import (
    CharacterLibraryServiceBase,
    DEFAULT_CATEGORIES,
)

__all__ = [
    "CharacterLibraryService",
    "CharacterLibraryServiceBase",
    "DEFAULT_CATEGORIES",
]
