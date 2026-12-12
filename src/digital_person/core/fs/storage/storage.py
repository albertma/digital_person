"""FS-04 存储服务 —— 默认实现（内存存储）。"""

from __future__ import annotations

import copy
import uuid
from typing import Any

from digital_person.core.fs.storage.storage_base import Collection, StorageBase


class InMemoryStore(StorageBase):
    """内存存储：同时充当关系库 + 对象存储的最小实现。"""

    def __init__(self) -> None:
        self._data: dict[Collection, dict[str, Any]] = {}

    def _bucket(self, collection: Collection) -> dict[str, Any]:
        return self._data.setdefault(collection, {})

    def save(self, collection: Collection, item_id: str, payload: Any) -> Any:
        self._bucket(collection)[item_id] = copy.deepcopy(payload)
        return payload

    def get(self, collection: Collection, item_id: str) -> Any | None:
        item = self._bucket(collection).get(item_id)
        return copy.deepcopy(item) if item is not None else None

    def delete(self, collection: Collection, item_id: str) -> bool:
        return self._bucket(collection).pop(item_id, None) is not None

    def query(self, collection: Collection, **filters: Any) -> list[Any]:
        results = []
        for item in self._bucket(collection).values():
            if all(_matches(item, key, value) for key, value in filters.items()):
                results.append(copy.deepcopy(item))
        return results

    def list_all(self, collection: Collection) -> list[Any]:
        return list(self._bucket(collection).values())

    @staticmethod
    def new_id(prefix: str = "") -> str:
        return f"{prefix}{uuid.uuid4().hex[:12]}"


def _matches(item: Any, key: str, value: Any) -> bool:
    if isinstance(item, dict):
        candidate = item.get(key)
    else:
        candidate = getattr(item, key, None)
    if callable(value):
        return bool(value(candidate))
    return candidate == value
