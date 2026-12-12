"""BU-01 语料管理 —— 默认实现（存储 + 向量索引）。"""

from __future__ import annotations

import re

from digital_person.core.bu.corpus.corpus_base import COLLECTION, CorpusChunk, CorpusServiceBase
from digital_person.core.fs.storage.storage_base import StorageBase
from digital_person.core.fs.vector.vector_base import VectorServiceBase


class CorpusService(CorpusServiceBase):
    """BU-01 主实现。"""

    def __init__(self, store: StorageBase, vectors: VectorServiceBase) -> None:
        self.store = store
        self.vectors = vectors
        self._counter = 0

    def import_work(
        self,
        work: str,
        text: str,
        author: str | None = None,
        license_note: str | None = None,
        sections: list[str] | None = None,
    ) -> list[CorpusChunk]:
        """导入一部作品并切分为带出处的块。"""
        chunks: list[CorpusChunk] = []
        if sections:
            for i, (title, body) in enumerate(sections):
                chunks.append(self._make_chunk(work, author, title, body, license_note))
        else:
            for i, para in enumerate(self._split_paragraphs(text)):
                chunks.append(self._make_chunk(work, author, f"§{i + 1}", para, license_note))
        for chunk in chunks:
            self.store.save(COLLECTION, chunk.chunk_id, chunk.__dict__)
            self.vectors.index(
                f"corpus::{work}",
                chunk.chunk_id,
                chunk.text,
                {
                    "work": work,
                    "section": chunk.section,
                    "signal": chunk.signal,
                    "source": f"{work} · {chunk.section}",
                },
            )
        return chunks

    def _make_chunk(
        self,
        work: str,
        author: str | None,
        section: str,
        text: str,
        license_note: str | None,
    ) -> CorpusChunk:
        self._counter += 1
        return CorpusChunk(
            chunk_id=f"chunk_{self._counter:05d}",
            work=work,
            author=author,
            section=section,
            text=text.strip(),
            license_note=license_note,
        )

    @staticmethod
    def _split_paragraphs(text: str) -> list[str]:
        parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        return parts or [text.strip()]

    def annotate(self, chunk_id: str, signal: str, mentions: list[str]) -> CorpusChunk:
        raw = self.store.get(COLLECTION, chunk_id)
        if raw is None:
            raise KeyError(chunk_id)
        raw["signal"] = signal
        raw["mentions"] = mentions
        self.store.save(COLLECTION, chunk_id, raw)
        return CorpusChunk(**raw)

    def chunks(self, work: str) -> list[CorpusChunk]:
        rows = self.store.query(COLLECTION, work=work)
        return [CorpusChunk(**r) for r in rows]
