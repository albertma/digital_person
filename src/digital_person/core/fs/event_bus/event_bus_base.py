"""FS-07 事件总线 —— 抽象契约层。

本模块只声明**契约**（类型别名 + 抽象基类），不含具体实现。
默认的进程内实现见 `event_bus.py`。

业务层（BU / IS）应依赖 `EventBusBase`，而不是具体实现，
这样才能把进程内总线替换为 Redis Streams / NATS 而业务代码零改动。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Awaitable, Callable

from digital_person.contracts.events import DomainEvent, EventType

# 订阅者签名：可同步可异步
Handler = Callable[[DomainEvent], Awaitable[None] | None]


class EventBusBase(ABC):
    """事件总线契约：发布 / 订阅 / 历史 / 流式拉取。"""

    @abstractmethod
    def subscribe(self, topic: EventType | str, handler: Handler) -> None:
        """订阅主题。topic 为 "*" 表示通配订阅。"""

    @abstractmethod
    async def publish(self, event: DomainEvent) -> None:
        """发布事件并同步投递给订阅者。"""

    @abstractmethod
    def history(self, story_id: str | None = None) -> list[DomainEvent]:
        """回放历史事件；给定 story_id 时只返回该故事的事件。"""

    @abstractmethod
    async def next_event(self, timeout: float | None = None) -> DomainEvent | None:
        """从队列拉取下一个事件（实时流用）。超时返回 None。"""
