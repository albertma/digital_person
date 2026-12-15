"""FS-11 配置与特性开关 —— 抽象契约层。

默认实现见 `feature_flags.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import os
from dataclasses import dataclass, field
from typing import Any


def _env_int(name: str, default: int) -> int:
    """读整数环境变量；非法值退回默认。"""
    try:
        return max(1, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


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
    scan_concurrency: int = field(
        default_factory=lambda: _env_int("DIGITAL_PERSON_SCAN_CONCURRENCY", 3)
    )
    #: 每章最多补写几类观察项（模型漏掉的类）。
    #:
    #: 旧逻辑是「空一类补一类」，一章最多补 9 次——
    #: 实际模型经常整类留空（这一章确实没有），补写全落空，
    #: 却把一章的调用数翻了好几倍。默认最多补 2 类。
    scan_kind_retry_limit: int = field(
        default_factory=lambda: _env_int("DIGITAL_PERSON_SCAN_KIND_RETRY", 2)
    )


class FeatureFlagsBase(ABC):
    """特性开关契约。"""

    @abstractmethod
    def get(self, key: str) -> Any:
        """按名取值。"""

    @abstractmethod
    def flag(self, name: str, default: bool = False) -> bool:
        """按名取布尔开关。"""
