"""BU-05 一致性守卫 —— 模块封装。"""

from digital_person.core.bu.consistency_guard.consistency_guard_base import SEVERITY_ORDER, ConsistencyGuardBase
from digital_person.core.bu.consistency_guard.consistency_guard import ConsistencyGuard

__all__ = ["SEVERITY_ORDER", "ConsistencyGuard", "ConsistencyGuardBase"]
