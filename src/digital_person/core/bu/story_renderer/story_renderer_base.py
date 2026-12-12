"""BU-09 故事渲染与回放 —— 抽象契约层。

把事件日志渲染成剧本式文本 / JSON，供回放与导出。
默认实现见 `story_renderer.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.world import WorldState


class StoryRendererBase(ABC):
    """故事渲染契约。"""

    @abstractmethod
    def render(
        self,
        state: WorldState,
        name_map: dict[str, str] | None = None,
        show_inner_thought: bool = True,
        format: str = "markdown",
    ) -> str:
        """渲染世界状态为可读文本。format 取 markdown / json。"""
