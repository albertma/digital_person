"""FS-15 连接层 —— SQLite 连接的建立、事务与参数化执行。

这一层**只认连接，不认业务**：

- 不知道有哪些表（DDL 由 model 层登记）
- 不知道业务语义（SQL 由 repo 层提供）
- 只负责：连接生命周期、事务边界、参数化执行、迁移入口

把它单独拎出来的好处：换存储时（SQLite → PostgreSQL），
只需要换掉这一个文件 + repo 层里少量方言差异的 SQL。

## 连接管理

`SqliteConnection` 是**一个数据库文件一条连接**。
`Database` 持有唯一一条连接，所有 repo 复用它——
这样跨模块事务才成立（两个 repo 的写操作落在同一个事务里）。

线程安全靠一把 `RLock`：SQLite 连接本身允许跨线程用
（`check_same_thread=False`），但并发写需要串行化。
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

from digital_person.core.fs.database.database_base import ConnectionBase


class SqliteConnection(ConnectionBase):
    """SQLite 连接（线程安全，参数化查询）。"""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        if db_path not in (":memory:", ""):
            import os

            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # 外键约束默认关闭，必须显式打开，否则级联删除不会生效
        self._conn.execute("PRAGMA foreign_keys = ON")
        # 事务嵌套深度：>0 时 execute 不再自行提交，
        # 否则事务里的中途提交会让 rollback 失效（错误地提交了半成品）
        self._tx_depth = 0
        with self._lock:
            self._conn.commit()

    # ── 执行 ───────────────────────────────────
    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            if self._tx_depth == 0:
                self._conn.commit()
            return cur.rowcount

    def executemany(self, sql: str, seq: Sequence[Sequence[Any]]) -> int:
        with self._lock:
            cur = self._conn.executemany(sql, [tuple(p) for p in seq])
            if self._tx_depth == 0:
                self._conn.commit()
            return cur.rowcount

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[Any]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Any | None:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchone()

    def script(self, ddl: str) -> None:
        with self._lock:
            self._conn.executescript(ddl)
            self._conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """事务上下文：正常结束提交，异常回滚。

        支持嵌套（用 SAVEPOINT），内层失败不影响外层已完成的写入。
        """
        with self._lock:
            outermost = self._tx_depth == 0
            name = f"sp_{self._tx_depth}"
            if outermost:
                self._conn.execute("BEGIN")
            else:
                self._conn.execute(f"SAVEPOINT {name}")
            self._tx_depth += 1
            try:
                yield self._conn
            except Exception:
                self._tx_depth -= 1
                if outermost:
                    self._conn.rollback()
                else:
                    self._conn.execute(f"ROLLBACK TO {name}")
                    self._conn.execute(f"RELEASE {name}")
                raise
            else:
                self._tx_depth -= 1
                if outermost:
                    self._conn.commit()
                else:
                    self._conn.execute(f"RELEASE {name}")

    # ── 元信息 ─────────────────────────────────
    def table_exists(self, name: str) -> bool:
        row = self.query_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (name,)
        )
        return row is not None

    def table_columns(self, name: str) -> list[str]:
        rows = self.query_all(f"PRAGMA table_info({name})")
        return [r["name"] for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
