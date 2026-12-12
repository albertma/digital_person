"""FS-10 内容安全服务 —— 抽象契约层。

与 BU-05 一致性守卫区分：**安全**管"合不合规"，**一致性**管"像不像本人"。
默认实现见 `content_safety.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from digital_person.contracts.output import SafetyVerdict


class ContentSafetyServiceBase(ABC):
    """内容安全契约。"""

    @abstractmethod
    def check(self, text: str) -> SafetyVerdict:
        """检查输入文本是否合规。"""

    @abstractmethod
    def check_output(self, text: str) -> SafetyVerdict:
        """检查模型输出是否合规。"""
