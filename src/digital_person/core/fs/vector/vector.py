"""FS-03 向量服务 —— 集合、写入、检索。

这里放的是**进程间稳定**的哈希嵌入。

为什么不能直接用内置 ``hash()``：
Python 的字符串 ``hash()`` 默认带**随机盐**（PYTHONHASHSEED），
同一个词在不同进程里落到不同的桶里。后果是：

- 同一份资料，重启一次后向量就变了；
- 同样的检索语句，重启前后召回的块不一样；
- 抽取结果因此不可复现，测试也变成随机挂。

所以这里用 ``blake2b`` 自己做稳定哈希——同样的输入永远得到同样的桶。
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

from digital_person.core.fs.vector.vector_base import (
    Document,
    Hit,
    VectorIndexBase,
    VectorServiceBase,
)


def stable_hash(token: str) -> int:
    """进程间稳定的字符串哈希（不用内置 hash——它带随机盐）。"""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


def stable_embed(tokens: list[str], dim: int = 256) -> list[float]:
    """词频哈希向量（hashing trick），L2 归一化。"""
    vec = [0.0] * dim
    for token in tokens:
        vec[stable_hash(token) % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度。"""
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def tokenize(text: str) -> list[str]:
    """中英文混合分词：英文按词，中文按字 + 二元组。"""
    import re

    lowered = text.lower()
    words = re.findall(r"[a-z0-9']+", lowered)
    chinese = re.findall(r"[一-鿿]", lowered)
    bigrams = ["".join(chinese[i : i + 2]) for i in range(len(chinese) - 1)]
    return words + chinese + bigrams


class VectorIndex(VectorIndexBase):
    """内存向量索引（演示用；真实场景走 SQLite RAG 存储）。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self._docs: dict[str, Document] = {}
        self._vectors: dict[str, list[float]] = {}

    def index(
        self, doc_id: str, text: str, metadata: dict[str, Any] | None = None
    ) -> Document:
        """写入或覆盖一条文档。"""
        vector = stable_embed(tokenize(text))
        doc = Document(
            doc_id=doc_id,
            text=text,
            metadata=dict(metadata or {}),
            vector=vector,
        )
        self._docs[doc_id] = doc
        self._vectors[doc_id] = vector
        return doc

    def add(self, doc: Document) -> None:
        """写入一条已构造好的文档。"""
        self._docs[doc.doc_id] = doc
        self._vectors[doc.doc_id] = doc.vector or stable_embed(tokenize(doc.text))

    def search(self, query: str, top_k: int = 5, **filters: Any) -> list[Hit]:
        q_tokens = tokenize(query)
        scored: list[Hit] = []
        for doc_id, _vec in self._vectors.items():
            doc = self._docs[doc_id]
            if filters and not all(
                _match(doc.metadata, k, v) for k, v in filters.items()
            ):
                continue
            d_tokens = tokenize(doc.text)
            d_set = set(d_tokens)
            overlap = len(set(q_tokens) & d_set)
            if overlap == 0:
                continue
            score = overlap / (len(q_tokens) ** 0.5 * (len(d_set) ** 0.5 + 1e-9))
            score += 0.001 * sum(d_tokens.count(t) for t in q_tokens)
            scored.append(Hit(doc.doc_id, doc.text, score, doc.metadata))
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]


def _match(metadata: dict[str, Any], key: str, value: Any) -> bool:
    candidate = metadata.get(key)
    if callable(value):
        return bool(value(candidate))
    return candidate == value


class VectorService(VectorServiceBase):
    """FS-03 门面：管理多个集合。"""

    def __init__(self) -> None:
        self._collections: dict[str, VectorIndex] = {}

    def collection(self, name: str) -> VectorIndex:
        if name not in self._collections:
            self._collections[name] = VectorIndex(name)
        return self._collections[name]

    def index(
        self,
        collection: str,
        doc_id: str,
        text: str,
        metadata: dict[str, Any] | None = None,
    ) -> Document:
        """向指定集合写入文档。"""
        return self.collection(collection).index(doc_id, text, metadata)

    def search(
        self,
        collection: str,
        query: str,
        top_k: int = 5,
        **filters: Any,
    ) -> list[Hit]:
        """在指定集合中检索。"""
        return self.collection(collection).search(query, top_k=top_k, **filters)
