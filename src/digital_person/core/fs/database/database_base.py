"""FS-15 数据库模块 —— 通用数据访问设施（connection / model / repo）。

## 为什么单独一个模块

仓库、连接、表结构这些是**基础设施**，不是某个业务域的私产。
本项目已经有不止一个上层模块要落库：

| 上层模块 | 落什么表 |
|---|---|
| 资料管理（BU-14） | `materials` / `material_chunks` / `material_facts` / `material_characters` |
| 人物库（BU-13） | `characters`（与资料共用） |
| 记忆库（FS-05） | `memories` / `sessions`（规划中） |
| 场景库（BU-12） | `scenarios` / `chapters`（规划中） |

如果每个业务模块自己写连接、自己写 DDL、各自建表，
那么「一个事务里同时写资料和记忆」就做不到——
两个模块各持一个连接，事务边界互相看不见。

所以这里把三件事收进一个模块：

```
┌───────────────────────────────────────────────────────────────┐
│ Database（组装体）                                             │
│   · 持有**唯一连接**——所有 repo 复用它                          │
│   · 模型注册表——各业务模块注册自己的表，DDL 统一汇总             │
│   · repo 注册表——各业务模块注册自己的仓储工厂                    │
│   · transaction()——**跨模块**共享同一个事务边界                 │
├───────────────────────────────────────────────────────────────┤
│ model 层   表定义（DDL）+ 行 ↔ 实体映射 + 登记表                │
│ repo 层    仓储基类：持有连接，提供通用存取能力                  │
│ connection 层  连接生命周期、事务、参数化执行                    │
└───────────────────────────────────────────────────────────────┘
```

业务模块（资料库、记忆库……）只做两件事：
**注册表** + **写自己的 repo**。它们不碰连接、不碰 DDL 汇总。

## 依赖方向

```
BU/IS  →  业务 repo（MaterialRepo）  →  Database  →  SqliteConnection
                     ↑                        ↑
              注册表 + 注册 repo          唯一连接
```

换存储时（SQLite → PostgreSQL）只改 `connection.py` + 少量方言差异的 repo，
业务模块完全不动。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Sequence


class ConnectionBase(ABC):
    """连接层契约 —— 只管连接、事务、执行，不管业务表是什么。"""

    @abstractmethod
    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """执行一条写语句，返回影响行数。"""

    @abstractmethod
    def executemany(self, sql: str, seq: Sequence[Sequence[Any]]) -> int:
        """批量执行。"""

    @abstractmethod
    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[Any]:
        """查询多行，返回行对象序列。"""

    @abstractmethod
    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Any | None:
        """查询单行，没有则返回 None。"""

    @abstractmethod
    def script(self, ddl: str) -> None:
        """执行一段 DDL 脚本（建表 / 建索引 / 迁移）。"""

    @abstractmethod
    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """事务上下文：正常结束提交，抛异常回滚。支持嵌套。"""

    @abstractmethod
    def table_exists(self, name: str) -> bool:
        """表是否存在（迁移判断用）。"""

    @abstractmethod
    def table_columns(self, name: str) -> list[str]:
        """表的列名列表。"""

    @abstractmethod
    def close(self) -> None:
        """关闭连接。"""


class TableDefinition:
    """一张表的定义：名字、DDL、行 ↔ 实体映射。

    业务模块通过它把自己的表**注册**进数据库模块，
    由数据库模块统一汇总 DDL、统一建表。
    """

    __slots__ = ("name", "ddl", "mapper", "indexes")

    def __init__(
        self,
        name: str,
        ddl: str,
        mapper: Callable[[Any], Any] | None = None,
        indexes: Sequence[str] = (),
    ) -> None:
        self.name = name
        self.ddl = ddl
        self.mapper = mapper
        self.indexes = tuple(indexes)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"TableDefinition({self.name})"


class RepoBase(ABC):
    """仓储基类 —— 持有连接，提供通用存取能力。

    业务 repo 继承它，只写自己的 SQL。
    继承基类而不是直接持有连接，是为了保证
    **所有 repo 拿到的是同一个连接**（同一个事务边界）。
    """

    def __init__(self, connection: ConnectionBase) -> None:
        self.db = connection

    # ── 通用存取助手 ───────────────────────────
    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        return self.db.execute(sql, params)

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[Any]:
        return self.db.query_all(sql, params)

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Any | None:
        return self.db.query_one(sql, params)

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """事务上下文 —— 与其他模块共享同一个边界。"""
        with self.db.transaction() as conn:
            yield conn


class DatabaseBase(ABC):
    """数据库模块契约 —— 连接、模型注册、repo 注册、事务。"""

    @abstractmethod
    def register_model(self, definition: TableDefinition) -> None: ...

    @abstractmethod
    def register_repo(self, name: str, factory: Callable[[], RepoBase]) -> None: ...

    @abstractmethod
    def initialize(self) -> None:
        """建表 + 跑迁移。"""

    @abstractmethod
    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """跨模块事务。"""

    @abstractmethod
    def close(self) -> None: ...
