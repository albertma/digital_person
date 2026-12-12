"""FS-15 数据库模块 —— 组装体。

`Database` 是整个项目**唯一**的数据库入口：

```python
db = Database("~/.digital_person/library.db")

# ① 业务模块注册自己的表
db.register_models(MATERIAL_TABLES)

# ② 业务模块注册自己的仓储
db.register_repo("material", lambda: MaterialRepo(db))

# ③ 统一建表 + 跑迁移
db.initialize()

# ④ 跨模块事务
with db.transaction():
    material_repo.add_material(...)
    memory_repo.add_memory(...)     # 同一个事务，一起提交/回滚
```

## 关键点

- **唯一连接**：所有 repo 共享 `db.connection`。
  换句话说，两个模块的写操作天然在同一个事务里。
- **模型登记簿**：`db.models` 汇总所有业务模块注册的表。
  `initialize()` 只建登记过的表。
- **迁移钩子**：`db.register_migration(fn)` —— 迁移在所有 DDL 之后跑，
  且能拿到连接做判断。
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator, Sequence

from digital_person.core.fs.database.connection import SqliteConnection
from digital_person.core.fs.database.database_base import (
    ConnectionBase,
    DatabaseBase,
    RepoBase,
    TableDefinition,
)
from digital_person.core.fs.database.model import ModelRegistry


class Database(DatabaseBase):
    """数据库组装体 —— 连接 + 模型登记簿 + repo 登记簿。"""

    def __init__(
        self,
        db_path: str = ":memory:",
        connection: ConnectionBase | None = None,
    ) -> None:
        self.connection: ConnectionBase = connection or SqliteConnection(db_path)
        self.models = ModelRegistry()
        self._repo_factories: dict[str, Callable[[], RepoBase]] = {}
        self._repos: dict[str, RepoBase] = {}
        self._migrations: list[Callable[[ConnectionBase], None]] = []
        self._initialized = False

    # ── 属性 ───────────────────────────────────
    @property
    def db_path(self) -> str:
        return getattr(self.connection, "db_path", "")

    # ── 登记 ───────────────────────────────────
    def register_model(self, definition: TableDefinition) -> TableDefinition:
        return self.models.register(definition)

    def register_models(self, definitions: Sequence[TableDefinition]) -> None:
        self.models.register_all(definitions)

    def register_repo(self, name: str, factory: Callable[[], RepoBase]) -> None:
        """登记一个仓储工厂。

        工厂在**首次取用**时才被调用——这样 repo 一定拿到
        本 Database 持有的那一个连接。
        """
        self._repo_factories[name] = factory
        self._repos.pop(name, None)

    def repo(self, name: str) -> RepoBase:
        """按名字取仓储（懒加载 + 缓存）。"""
        if name in self._repos:
            return self._repos[name]
        factory = self._repo_factories.get(name)
        if factory is None:
            raise KeyError(f"未登记的仓储: {name}")
        repo = factory()
        self._repos[name] = repo
        return repo

    def register_migration(self, fn: Callable[[ConnectionBase], None]) -> None:
        """登记一个迁移函数。

        迁移在**全部 DDL 应用之后**执行，这样迁移里可以放心地
        判断"新表在不在""旧结构在不在"。
        """
        self._migrations.append(fn)

    # ── 生命周期 ───────────────────────────────
    def initialize(self) -> None:
        """建表 + 跑迁移（幂等，可重复调用）。"""
        if self._initialized:
            return
        ddl = self.models.ddl()
        if ddl.strip():
            self.connection.script(ddl)
        for migration in self._migrations:
            migration(self.connection)
        self._initialized = True

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """跨模块事务 —— 所有 repo 共享同一个边界。"""
        with self.connection.transaction() as conn:
            yield conn

    def close(self) -> None:
        self.connection.close()

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"Database(path={self.db_path!r}, tables={self.models.names}, "
            f"repos={list(self._repo_factories)})"
        )
