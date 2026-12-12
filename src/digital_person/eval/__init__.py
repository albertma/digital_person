"""人物保真度评测套件。"""

from digital_person.eval.benchmarks import (
    BenchmarkReport,
    CaseResult,
    EvalCase,
    build_benchmark,
    coverage,
    has_catchphrase,
)
from digital_person.eval.comparator import (
    CaseComparison,
    ComparisonReport,
    compare,
)
from digital_person.eval.runner import BenchmarkRunner

__all__ = [
    "BenchmarkReport",
    "BenchmarkRunner",
    "CaseComparison",
    "CaseResult",
    "ComparisonReport",
    "EvalCase",
    "build_benchmark",
    "compare",
    "coverage",
    "has_catchphrase",
]
