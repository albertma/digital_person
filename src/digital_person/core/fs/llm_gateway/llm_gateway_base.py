"""FS-01 LLM 网关 —— 抽象契约层。

统一模型接入：路由、重试、降级、限流、成本计量、结构化输出委托。
Provider 协议让业务代码完全不感知具体厂商。

- `llm_gateway_base.py`：DTO + Provider 协议 + 网关抽象基类
- `llm_gateway.py`：默认实现（进程内路由 + 重试降级）
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.core.fs.event_bus.event_bus_base import EventBusBase
from digital_person.core.fs.observability.observability_base import ObservabilityBase


class PermanentLLMError(RuntimeError):
    """短时间内重试无意义的调用错误（鉴权失败 / 余额不足 / 配额窗口用尽 / 模型下架）。

    Provider 发现这类错误时应抛它而不是普通异常——
    网关与上层重试循环见到它就直接上抛，不做退避重试。

    典型例子：MiniMax 的 429「已达到 Token Plan 用量上限」。实测它会在
    **几分钟内自己恢复**（是分钟级窗口，不是永久封顶）——但几轮退避
    （几十秒）等不到窗口重置，重试只是把真实原因埋在堆栈末尾。
    语义是「**现在别重试，稍后再试**」：错误消息会明确告诉用户原因。
    """


@dataclass
class LLMMessage:
    role: Literal["system", "user", "assistant"] = "user"
    content: str = ""


@dataclass
class LLMRequest:
    messages: list[LLMMessage]
    model: str | None = None
    temperature: float = 0.7
    max_tokens: int | None = None
    system: str | None = None
    response_schema: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    """Provider 协议 —— 实现它即可接入任意模型。"""

    name: str

    async def generate(self, request: LLMRequest) -> LLMResponse: ...


class ModelRouterBase(ABC):
    """模型路由契约：按质量/成本策略选模型。"""

    @abstractmethod
    def pick(self, tier: str = "quality") -> str:
        """按档位（quality / fast）选出模型名。"""


class LLMGatewayBase(ABC):
    """FS-01 网关契约。"""

    @abstractmethod
    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        system: str | None = None,
        response_schema: dict[str, Any] | None = None,
        tier: str = "quality",
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """非流式生成。实现方需自带重试与降级。"""

    @abstractmethod
    async def complete_json(
        self, messages: list[LLMMessage], schema: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]:
        """要求返回 JSON。"""


def parse_json(text: str) -> dict[str, Any]:
    """宽容 JSON 解析：容忍 ```json 包裹与前后缀文字。"""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"无法从响应中解析 JSON: {text[:200]}")
    return json.loads(cleaned[start : end + 1])
