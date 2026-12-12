"""BU-10 评测服务 —— 模块封装。"""

from digital_person.core.bu.evaluation.evaluation_base import EvalReport, EvaluationServiceBase
from digital_person.core.bu.evaluation.evaluation import EvaluationService

__all__ = ["EvalReport", "EvaluationService", "EvaluationServiceBase"]
