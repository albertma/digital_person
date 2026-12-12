"""FS-11 配置与特性开关 —— 默认实现（基于 AppConfig）。"""

from __future__ import annotations

from typing import Any

from digital_person.core.fs.feature_flags.feature_flags_base import AppConfig, FeatureFlagsBase


class FeatureFlags(FeatureFlagsBase):
    def __init__(self, config: AppConfig | None = None) -> None:
        self.config = config or AppConfig()

    def get(self, key: str) -> Any:
        return getattr(self.config, key, None)

    def flag(self, name: str, default: bool = False) -> bool:
        value = getattr(self.config, name, None)
        return default if value is None else bool(value)
