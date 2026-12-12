"""BU-07 世界状态 —— 抽象契约层。

场景 / 事实 / 线索 / 事件日志 / 人物状态。

线索的 `known_to` 是感知过滤的数据来源：谁发现了线索，谁才知道它。
人物状态（`CharacterState`）是导演调度人物的依据。

默认实现见 `world_state.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable

from digital_person.contracts.events import DomainEvent
from digital_person.contracts.world import Scene, WorldState
from digital_person.core.fs.event_bus.event_bus_base import EventBusBase
from digital_person.core.fs.storage.storage_base import StorageBase

COLLECTION = "world_states"

# 名称 → character_id 的解析器。由组合根注入（避免 BU-07 反向依赖 BU-05）。
NameResolver = Callable[[str], "str | None"]


class WorldStateServiceBase(ABC):
    """世界状态契约。"""

    @abstractmethod
    def create(
        self,
        story_id: str,
        scene: Scene,
        goal: str | None = None,
        narrative_rules: list[str] | None = None,
        title: str | None = None,
        beat_template: str = "default",
        scenario_id: str | None = None,
        evidence_policy: str = "private",
    ) -> WorldState:
        """创建并初始化一个故事的世界状态。"""

    @abstractmethod
    def save(self, state: WorldState) -> WorldState:
        """持久化世界状态。"""

    @abstractmethod
    def get(self, story_id: str) -> WorldState | None:
        """按故事 id 取世界状态。"""

    @abstractmethod
    def require(self, story_id: str) -> WorldState:
        """按故事 id 取世界状态，不存在则抛 KeyError。"""

    @abstractmethod
    def apply(self, state: WorldState, event: DomainEvent) -> WorldState:
        """把一个领域事件应用到世界状态。"""

    @abstractmethod
    def perceive(self, state: WorldState, character_id: str, recent: int = 5) -> Any:
        """返回该角色此刻可见的信息（供 BU-04 使用）。"""
