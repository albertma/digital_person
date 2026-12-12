"""BU-04 人物运行时 —— 抽象契约层。

流程：人物卡渲染 → 记忆装配 → 感知过滤 → 结构化生成 → 输出四元组。

三类可替换组件：
- `PersonaRendererBase` —— 人物卡 → System Prompt 的编译器
- `PerceptionFilterBase` —— 防"上帝视角"的可见性裁剪
- `CharacterRuntimeBase` —— 编排以上步骤的运行时

默认实现见 `runtime.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.output import CharacterOutput, Perception
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.fs.memory.memory_base import MemoryServiceBase
from digital_person.core.fs.observability.observability_base import ObservabilityBase
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase
from digital_person.core.fs.vector.vector_base import VectorServiceBase


class PersonaRendererBase(ABC):
    """人物卡 → 结构化 System Prompt。

    这是"像不像本人"的第一道闸门：把卡片编译成明确的指令段落。
    """

    @abstractmethod
    def render(self, card: CharacterCard, include_cross_work: bool = False) -> str:
        """渲染完整人物设定。

        include_cross_work=False（默认）：不渲染「跨作品隔离」类约束。
        混合故事中人物已被授权同框，再渲染这些约束会导致角色无法正常互动。
        """

    @abstractmethod
    def render_minimal(self, card: CharacterCard) -> str:
        """退化 Persona —— 对照组用：只给身份，不给任何人物设定。"""


class PerceptionFilterBase(ABC):
    """感知过滤 —— 防"上帝视角"的可见性裁剪。

    原则：角色只能看到自己应当知道的：所见线索（known_to 含自己）、已确立事实、在场人物。
    """

    @abstractmethod
    def filter(
        self,
        character_id: str,
        known_clues: list[Any],
        facts: list[str],
        present_characters: list[str],
        scene_description: str | None = None,
        recent_events: list[str] | None = None,
    ) -> Perception:
        """裁剪出该角色此刻可见的信息。"""


class CharacterRuntimeBase(ABC):
    """人物运行时契约。"""

    @abstractmethod
    async def respond(
        self,
        character_id: str,
        perception: Perception,
        pending_event: str = "",
        extra_context: list[Any] | None = None,
        use_card: bool = True,
    ) -> CharacterOutput:
        """生成一次人物响应（四元组）。

        use_card=False：对照组模式，只注入身份，不注入人物卡设定。
        """

    @abstractmethod
    def display_name(self, character_id: str) -> str:
        """把内部 ID 转成可读人名（注入 prompt，避免对白里出现 ID）。"""
