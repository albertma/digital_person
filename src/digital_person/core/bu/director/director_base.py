"""BU-06 叙事导演 —— 抽象契约层。

铁律：**导演不替角色说话**。它只决定"现在轮到谁、他们想干什么、场景怎么变、
事情的结果是什么、当前节拍是否完成"。

导演的调度依据是三类信息：
1. **人物**——各角色的当前状态（情绪、意图、已掌握的线索）
2. **事件**——已经发生了什么（事件日志摘要）
3. **结构**——故事目标、当前节拍、叙事规则

缺少其中任何一类，多角色故事都会退化为"轮流发言"。

默认实现见 `director.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.output import DirectorDecision
from digital_person.contracts.world import WorldState
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.story_beats.story_beats_base import StoryBeatsServiceBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase


class NarrativeDirectorBase(ABC):
    """叙事导演契约。"""

    @abstractmethod
    async def step(
        self,
        state: WorldState,
        beat_template: str = "default",
        allow_canon_deviation: bool = True,
        user_input: str | None = None,
    ) -> DirectorDecision:
        """产出一次调度决策。

        user_input：用户本轮的介入内容（如在场景里说/做了一件事）。
        导演必须把它纳入调度，否则用户介入对剧情毫无影响。
        """

    @abstractmethod
    async def arbitrate(
        self,
        state: WorldState,
        character_id: str,
        action: Any,
        beat_template: str = "default",
    ) -> dict[str, Any]:
        """裁定一次行动的成败与后果。"""
