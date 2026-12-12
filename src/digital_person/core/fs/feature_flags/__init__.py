"""FS-11 配置与特性开关 —— 模块封装。"""

from digital_person.core.fs.feature_flags.feature_flags_base import AppConfig, FeatureFlagsBase
from digital_person.core.fs.feature_flags.feature_flags import FeatureFlags

__all__ = ["AppConfig", "FeatureFlags", "FeatureFlagsBase"]
