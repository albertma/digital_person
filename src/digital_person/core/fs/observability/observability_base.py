"""FS-09 可观测性 —— 抽象契约层。

只声明契约（抽象基类），默认的内存实现见 `observability.py`。
生产可替换为 OpenTelemetry / Prometheus 实现。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Iterator


class ObservabilityBase(ABC):
    """日志 / 指标 / trace 三件套契约。"""

    @abstractmethod
    def log(self, level: str, message: str, context: dict[str, Any] | None = None) -> None:
        """写一条日志。level 取 debug/info/warning/error。"""

    @abstractmethod
    def debug(self, message: str, context: dict[str, Any] | None = None) -> None: ...

    @abstractmethod
    def info(self, message: str, context: dict[str, Any] | None = None) -> None: ...

    @abstractmethod
    def warning(self, message: str, context: dict[str, Any] | None = None) -> None: ...

    @abstractmethod
    def error(self, message: str, context: dict[str, Any] | None = None) -> None: ...

    @abstractmethod
    def metric(self, name: str, value: float, tags: dict[str, Any] | None = None) -> None:
        """记录一个指标观测值。"""

    @abstractmethod
    def metric_total(self, name: str) -> float:
        """指标累计值。"""

    @abstractmethod
    def metric_avg(self, name: str) -> float:
        """指标平均值。"""

    @abstractmethod
    @contextmanager
    def trace(self, name: str, **attrs: Any) -> Iterator[str]:
        """开启一个 span，产出 trace_id。"""
