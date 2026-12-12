"""BU-01 语料管理 —— 模块封装。"""

from digital_person.core.bu.corpus.corpus_base import COLLECTION, CorpusChunk, CorpusServiceBase
from digital_person.core.bu.corpus.corpus import CorpusService

__all__ = ["COLLECTION", "CorpusChunk", "CorpusService", "CorpusServiceBase"]
