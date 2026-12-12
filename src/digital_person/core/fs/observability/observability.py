"""FS-09 可观测性 —— 默认实现（内存日志 / 指标 / span）。"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Iterator

from digital_person.core.fs.observability.observability_base import ObservabilityBase


class Observability(ObservabilityBase):
    def __init__(self) -> None:
        self.logs: list[dict[str, Any]] = []
        self.metrics: dict[str, list[tuple[float, dict[str, Any]]]] = defaultdict(list)
        self.spans: list[dict[str, Any]] = []
        self._stack: list[str] = []

    # ── 日志 ────────────────────────────────────
    def log(self, level: str, message: str, context: dict[str, Any] | None = None) -> None:
        self.logs.append(
            {"ts": time.time(), "level": level, "message": message, "context": context or {}}
        )

    def debug(self, message: str, context: dict[str, Any] | None = None) -> None:
        self.log("debug", message, context)

    def info(self, message: str, context: dict[str, Any] | None = None) -> None:
        self.log("info", message, context)

    def warning(self, message: str, context: dict[str, Any] | None = None) -> None:
        self.log("warning", message, context)

    def error(self, message: str, context: dict[str, Any] | None = None) -> None:
        self.log("error", message, context)

    # ── 指标 ────────────────────────────────────
    def metric(self, name: str, value: float, tags: dict[str, Any] | None = None) -> None:
        self.metrics[name].append((value, tags or {}))

    def metric_total(self, name: str) -> float:
        return sum(v for v, _ in self.metrics.get(name, []))

    def metric_avg(self, name: str) -> float:
        values = self.metrics.get(name, [])
        return sum(v for v, _ in values) / len(values) if values else 0.0

    # ── trace ───────────────────────────────────
    @contextmanager
    def trace(self, name: str, **attrs: Any) -> Iterator[str]:
        trace_id = uuid.uuid4().hex[:12]
        span = {
            "trace_id": trace_id,
            "name": name,
            "parent": self._stack[-1] if self._stack else None,
            "start": time.time(),
            "attrs": attrs,
        }
        self._stack.append(trace_id)
        self.spans.append(span)
        try:
            yield trace_id
        finally:
            self._stack.pop()
            span["end"] = time.time()
            span["duration_ms"] = int((span["end"] - span["start"]) * 1000)
