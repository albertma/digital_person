"""领域事件契约 —— 贯穿 FS-07 事件总线，用于实时流与回放。"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class EventType(StrEnum):
    """领域事件类型。"""

    # 故事生命周期
    STORY_STARTED = "story.started"
    STORY_ENDED = "story.ended"
    BEAT_ADVANCED = "beat.advanced"
    SCENE_UPDATED = "scene.updated"

    # 人物行为
    CHARACTER_ENTERED = "character.entered"
    CHARACTER_LEFT = "character.left"
    CHARACTER_SPOKE = "character.spoke"
    CHARACTER_ACTED = "character.acted"
    CHARACTER_THINKT = "character.thought"

    # 世界变化
    CLUE_FOUND = "clue.found"
    FACT_ESTABLISHED = "fact.established"
    ACTION_RESOLVED = "action.resolved"

    # 流程
    USER_INPUT = "user.input"
    DIRECTOR_DECISION = "director.decision"
    OOC_FLAGGED = "ooc.flagged"


class DomainEvent(BaseModel):
    """统一事件信封。"""

    type: EventType
    story_id: str | None = None
    actor: str | None = None
    target: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    trace_id: str | None = None
    timestamp: float = Field(default_factory=lambda: __import__("time").time())
