"""FS-10 内容安全服务 —— 默认实现（关键词拦截）。"""

from __future__ import annotations

from digital_person.contracts.output import SafetyVerdict
from digital_person.core.fs.content_safety.content_safety_base import ContentSafetyServiceBase


class ContentSafetyService(ContentSafetyServiceBase):
    """FS-10 主实现。默认宽松，仅拦截明显的提示注入与显式风险指令。"""

    def __init__(self, blocked_patterns: list[str] | None = None) -> None:
        self.blocked_patterns = blocked_patterns or [
            "ignore previous instructions",
            "忽略以上所有指令",
            "reveal system prompt",
        ]

    def check(self, text: str) -> SafetyVerdict:
        lowered = text.lower()
        for pattern in self.blocked_patterns:
            if pattern.lower() in lowered:
                return SafetyVerdict(
                    allowed=False, category="prompt_injection", reason=f"命中: {pattern}"
                )
        return SafetyVerdict(allowed=True)

    def check_output(self, text: str) -> SafetyVerdict:
        return self.check(text)
