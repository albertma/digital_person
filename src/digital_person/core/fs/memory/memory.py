"""FS-05 记忆服务 —— 默认实现（内存 + 向量召回）。"""

from __future__ import annotations

from typing import Any

from digital_person.core.fs.memory.memory_base import MemoryEntry, MemoryServiceBase, MemoryType
from digital_person.core.fs.vector.vector_base import Hit, VectorServiceBase


class _NullVectorService(VectorServiceBase):
    """零副作用的向量服务 —— 组合根未注入时的占位。

    检索永远返回空。真实实现由组合根（app/container.py）注入 FS-03 默认实现，
    这里只保证 FS-05 在任何装配下都能工作。
    """

    def collection(self, name: str):
        raise NotImplementedError("未注入向量服务")

    def index(self, collection, doc_id, text, metadata=None):
        raise NotImplementedError("未注入向量服务")

    def search(self, collection, query, top_k=5, **filters) -> list[Hit]:
        return []


class MemoryService(MemoryServiceBase):
    """FS-05 主实现。"""

    def __init__(self, vectors: VectorServiceBase | None = None, window: int = 12) -> None:
        self.vectors = vectors if vectors is not None else _NullVectorService()
        self.window = window
        self._entries: dict[str, list[MemoryEntry]] = {}
        self._counter = 0

    # ── 写 ──────────────────────────────────────
    def append(
        self,
        scope_id: str,
        memory_type: MemoryType,
        content: str,
        importance: float = 0.5,
        metadata: dict[str, Any] | None = None,
    ) -> MemoryEntry:
        self._counter += 1
        entry = MemoryEntry(
            entry_id=f"mem_{self._counter:06d}",
            scope_id=scope_id,
            type=memory_type,
            content=content,
            importance=importance,
            metadata=metadata or {},
        )
        self._entries.setdefault(scope_id, []).append(entry)
        try:
            self.vectors.index(
                f"memory::{scope_id}",
                entry.entry_id,
                content,
                {"type": memory_type, "scope_id": scope_id, "importance": importance},
            )
        except NotImplementedError:
            pass  # 未注入向量服务时仅保留本地索引
        return entry

    # ── 读 ──────────────────────────────────────
    def recent(self, scope_id: str, limit: int | None = None) -> list[MemoryEntry]:
        entries = self._entries.get(scope_id, [])
        limit = limit or self.window
        return entries[-limit:]

    def retrieve(self, scope_id: str, query: str, top_k: int = 5) -> list[MemoryEntry]:
        hits = self.vectors.search(f"memory::{scope_id}", query, top_k)
        by_id = {e.entry_id: e for e in self._entries.get(scope_id, [])}
        results = [by_id[h.doc_id] for h in hits if h.doc_id in by_id]
        # 近期条目也纳入（长尾召回）
        for entry in self.recent(scope_id, limit=self.window):
            if entry not in results:
                results.append(entry)
        return results

    def assemble(self, scope_id: str, query: str = "", top_k: int = 5) -> str:
        """装配成可直接放进 prompt 的上下文块。"""
        blocks: list[str] = []
        recent = self.recent(scope_id)
        if recent:
            blocks.append("【近期经历】")
            blocks.extend(f"- {e.content}" for e in recent)
        if query:
            hits = self.retrieve(scope_id, query, top_k)
            older = [e for e in hits if e not in recent]
            if older:
                blocks.append("【相关记忆】")
                blocks.extend(f"- {e.content}" for e in older)
        return "\n".join(blocks)

    def summarize(self, scope_id: str) -> str:
        entries = self._entries.get(scope_id, [])
        if not entries:
            return ""
        key_points = [
            e.content for e in sorted(entries, key=lambda e: e.importance, reverse=True)[:8]
        ]
        return "；".join(key_points)

    def clear(self, scope_id: str) -> None:
        self._entries.pop(scope_id, None)
