"""FS-07 事件总线 —— 默认实现（进程内发布/订阅）。"""

from __future__ import annotations

import asyncio
from collections import defaultdict

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.core.fs.event_bus.event_bus_base import EventBusBase, Handler


class EventBus(EventBusBase):
    """极简发布/订阅。生产可替换为 Redis Streams / NATS。"""

    def __init__(self) -> None:
        self._subscribers: dict[EventType | str, list[Handler]] = defaultdict(list)
        self._history: list[DomainEvent] = []
        self._queue: asyncio.Queue[DomainEvent] = asyncio.Queue()

    def subscribe(self, topic: EventType | str, handler: Handler) -> None:
        self._subscribers[topic].append(handler)

    async def publish(self, event: DomainEvent) -> None:
        self._history.append(event)
        self._queue.put_nowait(event)
        for handler in self._subscribers.get(event.type, []):
            result = handler(event)
            if asyncio.iscoroutine(result):
                await result
        # 字符串通配订阅
        for handler in list(self._subscribers.get("*", [])):
            result = handler(event)
            if asyncio.iscoroutine(result):
                await result

    def history(self, story_id: str | None = None) -> list[DomainEvent]:
        if story_id is None:
            return list(self._history)
        return [e for e in self._history if e.story_id == story_id]

    async def next_event(self, timeout: float | None = None) -> DomainEvent | None:
        try:
            if timeout is None:
                return await self._queue.get()
            return await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None
