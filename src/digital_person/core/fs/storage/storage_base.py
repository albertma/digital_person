"""FS-04 存储服务 —— 抽象契约层。

关系库 / 图库 / 对象存储的统一仓储契约。
默认的内存实现见 `storage.py`；生产替换为 PostgreSQL 实现即可，业务层无感。

BU 层只依赖本模块的抽象（`StorageBase` / `Repository`），
不依赖具体实现 —— 这是本项目"依赖向下"原则的落点。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

T = TypeVar("T")

# 集合名，如 "character_cards" / "stories" / "events"
Collection = str


class StorageBase(ABC):
    """集合级存储契约 —— BU 层依赖的就是它。"""

    @abstractmethod
    def save(self, collection: Collection, item_id: str, payload: Any) -> Any:
        """写入或覆盖一条记录。"""

    @abstractmethod
    def get(self, collection: Collection, item_id: str) -> Any | None:
        """按 id 读取一条记录，不存在返回 None。"""

    @abstractmethod
    def delete(self, collection: Collection, item_id: str) -> bool:
        """删除一条记录，返回是否命中。"""

    @abstractmethod
    def query(self, collection: Collection, **filters: Any) -> list[Any]:
        """按字段过滤查询；过滤值可为 callable 谓词。"""

    @abstractmethod
    def list_all(self, collection: Collection) -> list[Any]:
        """列出集合全部记录。"""

    @staticmethod
    def new_id(prefix: str = "") -> str:
        """生成带前缀的唯一 id。"""
        import uuid

        return f"{prefix}{uuid.uuid4().hex[:12]}"


class Repository(ABC, Generic[T]):
    """仓储基类 —— 绑定单一集合的类型化仓储。

    与 `StorageBase` 是并列的两种粒度：前者面向「一个领域对象」，
    后者面向「多集合的通用键值存储」。二者方法签名不同，故不互相继承。
    """

    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    @abstractmethod
    def save(self, item: T) -> T: ...

    @abstractmethod
    def get(self, item_id: str) -> T | None: ...

    @abstractmethod
    def delete(self, item_id: str) -> bool: ...

    @abstractmethod
    def query(self, **filters: Any) -> list[T]: ...
