"""FS-11 配置与特性开关 —— 抽象契约层。

默认实现见 `feature_flags.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class AppConfig:
    """全局配置。"""

    model_quality: str = "mock-quality"
    model_fast: str = "mock-fast"
    allow_canon_deviation: bool = True
    show_inner_thought: bool = True
    ooc_guard_enabled: bool = True
    max_story_steps: int = 50
    temperature: float = 0.8
    # 人物库 SQLite 路径；空字符串表示使用内存库（测试用）
    db_path: str = ""
    #: 深度扫描走哪条链路。
    #:
    #: ``chapter``（默认）= 章节优先（IS-14）：每章一次调用产出全部维度，
    #: 跨章聚合是规则。调用数少一半，且各章可并行。
    #: ``event`` = 事件优先（IS-13）：事件账本 + 8 次全局归纳。
    #: 保留旧链路是为了迁移期能一键回退。
    scan_pipeline: str = "chapter"
    #: 章节优先链路的章节并发上限。
    #:
    #: 各章互不依赖，理论上可以全并发；但 coding 套餐并发额度低，
    #: 429 会滚成雪崩（实测踩过）。所以必须有上限。
    scan_concurrency: int = 3


class FeatureFlagsBase(ABC):
    """特性开关契约。"""

    @abstractmethod
    def get(self, key: str) -> Any:
        """按名取值。"""

    @abstractmethod
    def flag(self, name: str, default: bool = False) -> bool:
        """按名取布尔开关。"""
