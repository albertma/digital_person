"""BU-02 人物蒸馏 —— 模块封装。"""

from digital_person.core.bu.distillation.distillation_base import DIMENSIONS, DistillationServiceBase
from digital_person.core.bu.distillation.distillation import DistillationService

__all__ = ["DIMENSIONS", "DistillationService", "DistillationServiceBase"]
