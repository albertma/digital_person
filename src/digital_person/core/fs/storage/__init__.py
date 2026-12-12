"""FS-04 存储服务 —— 模块封装。"""

from digital_person.core.fs.storage.storage_base import Collection, Repository, StorageBase
from digital_person.core.fs.storage.storage import InMemoryStore

__all__ = ["Collection", "InMemoryStore", "Repository", "StorageBase"]
