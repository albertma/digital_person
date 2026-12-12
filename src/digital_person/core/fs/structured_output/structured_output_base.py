"""FS-06 结构化输出服务 —— 抽象契约层。

保证 LLM 输出符合 JSON Schema，并提供「一次带错误反馈的重试修复」。
默认实现见 `structured_output.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, TypeVar

from pydantic import BaseModel

from digital_person.core.fs.llm_gateway.llm_gateway_base import LLMGatewayBase, LLMMessage

T = TypeVar("T", bound=BaseModel)


class StructuredOutputServiceBase(ABC):
    """结构化输出契约。"""

    @abstractmethod
    async def generate(
        self,
        model_cls: type[T],
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.3,
        extra_context: list[LLMMessage] | None = None,
        strict: bool = True,
        max_retries: int = 1,
        metadata: dict[str, Any] | None = None,
    ) -> T:
        """按 schema 生成并校验。

        strict=True：校验失败会带错误反馈重试（最多 max_retries 次），仍失败则抛出异常。
        strict=False：重试后仍失败则宽松构造（填充默认值），保证流程不中断。

        ``metadata`` 透传给 provider——思考型模型用它控制思维链开关
        （``metadata["thinking"] = "disabled" | "enabled"``）。
        """

    @abstractmethod
    async def generate_dict(
        self, schema: dict[str, Any], prompt: str, **kwargs: Any
    ) -> dict[str, Any]:
        """不绑定 pydantic 类时的通用版本。"""
