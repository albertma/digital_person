"""BU-08 剧情骨架 —— 模块封装。"""

from digital_person.core.bu.story_beats.story_beats_base import (
    COLLECTION,
    DEFAULT_TEMPLATE,
    Beat,
    StoryBeatsServiceBase,
)
from digital_person.core.bu.story_beats.story_beats import StoryBeatsService

__all__ = [
    "COLLECTION",
    "DEFAULT_TEMPLATE",
    "Beat",
    "StoryBeatsService",
    "StoryBeatsServiceBase",
]
