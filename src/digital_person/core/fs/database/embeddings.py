"""FS-15 数据库模块 —— 向量与相似度工具。

资料仓储（`material_repo.py`）与资料存储（`material_store.py`）共用这里的
分词、嵌入与相似度实现，因此单独成一个模块：

- 仓储侧：写分块时算向量、检索时算相似度；
- 存储侧：迁移旧数据时重算向量。

放在数据库模块而不是仓储文件里，是为了让两侧都能 import 而不经由
`material_store/__init__.py`，避免循环依赖。

**必须用进程间稳定的哈希**（`stable_hash`）。内置 ``hash()`` 对字符串带随机盐
（PYTHONHASHSEED），同一个词在不同进程里会落到不同的桶——后果是重启后
同一份资料的向量变了、召回的块变了、抽取结果不可复现。
"""

from __future__ import annotations

import math
import re

from digital_person.core.fs.vector.vector import stable_hash


def _tokenize(text: str) -> list[str]:
    """中英文混合分词：英文按词，中文按字 + 二元组。"""
    lowered = text.lower()
    words = re.findall(r"[a-z0-9']+", lowered)
    chinese = re.findall(r"[一-鿿]", lowered)
    bigrams = ["".join(chinese[i : i + 2]) for i in range(len(chinese) - 1)]
    return words + chinese + bigrams


def embed(text: str, dim: int = 256) -> list[float]:
    """确定性哈希嵌入（hashing trick），L2 归一化。

    没有外部 embedding 服务（打包后不能依赖网络与 GPU），
    因此用词频哈希：确定性、零依赖、够用。
    要换真 embedding，只需替换这一个函数。
    """
    vec = [0.0] * dim
    for token in _tokenize(text):
        vec[stable_hash(token) % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def keyword_overlap(query: str, text: str) -> float:
    """关键词重合度（归一化 Jaccard）。"""
    q = set(_tokenize(query))
    d = set(_tokenize(text))
    if not q or not d:
        return 0.0
    return len(q & d) / len(q | d)
