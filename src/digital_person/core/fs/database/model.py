"""FS-15 模型层 —— 表定义登记簿。

这一层回答两个问题：

1. **有哪些表、DDL 是什么？** → `TableDefinition`
2. **这一行是什么实体？** → `TableDefinition.mapper`

## 登记表（ModelRegistry）

业务模块把自己的表注册进来，数据库模块统一汇总 DDL：

```python
registry = ModelRegistry()
registry.register(MATERIALS_TABLE)
registry.register(MATERIAL_CHUNKS_TABLE)
print(registry.ddl())     # 全部建表语句
```

**为什么要登记，而不是各模块自己建表**：

- 建表顺序有依赖（外键指向），统一汇总才能保证顺序正确；
- 迁移时需要判断"某张表在不在"，登记簿是唯一真相源；
- `Database.initialize()` 只建自己知道的表，不会误建别人的。

## 行 ↔ 实体映射

映射函数跟着表定义走（`mapper`），而不是散落在 repo 里。
这样 repo 只管 SQL，model 只管"这一行是什么"。
"""

from __future__ import annotations

from typing import Any, Iterable

from digital_person.core.fs.database.database_base import TableDefinition


class ModelRegistry:
    """表定义登记簿。"""

    def __init__(self) -> None:
        self._tables: dict[str, TableDefinition] = {}

    # ── 登记 ───────────────────────────────────
    def register(self, definition: TableDefinition) -> TableDefinition:
        """登记一张表（重复登记以最后一次为准）。"""
        self._tables[definition.name] = definition
        return definition

    def register_all(self, definitions: Iterable[TableDefinition]) -> None:
        for definition in definitions:
            self.register(definition)

    # ── 查询 ───────────────────────────────────
    @property
    def tables(self) -> dict[str, TableDefinition]:
        return dict(self._tables)

    @property
    def names(self) -> list[str]:
        return list(self._tables)

    def get(self, name: str) -> TableDefinition | None:
        return self._tables.get(name)

    def mapper(self, name: str):
        """取某张表的行 → 实体映射函数。"""
        definition = self._tables.get(name)
        return definition.mapper if definition else None

    def has(self, name: str) -> bool:
        return name in self._tables

    # ── DDL 汇总 ───────────────────────────────
    def ddl(self) -> str:
        """汇总全部建表语句（按登记顺序）。

        登记顺序即建表顺序——外键指向的表要排在前面，
        所以业务模块注册时要把父表放前面。
        """
        return "\n".join(definition.ddl for definition in self._tables.values())

    def __len__(self) -> int:
        return len(self._tables)

    def __contains__(self, name: object) -> bool:
        return name in self._tables
