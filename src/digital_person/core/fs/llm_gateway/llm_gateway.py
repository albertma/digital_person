"""FS-01 LLM 网关 —— 默认实现。"""

from __future__ import annotations

import asyncio
from typing import Any

from digital_person.core.fs.event_bus.event_bus_base import EventBusBase
from digital_person.core.fs.llm_gateway.llm_gateway_base import (
    LLMGatewayBase,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ModelRouterBase,
    PermanentLLMError,
    parse_json,
)
from digital_person.core.fs.observability.observability_base import ObservabilityBase
from digital_person.core.fs.observability.observability import Observability


class ModelRouter(ModelRouterBase):
    """模型路由表：按质量/成本策略选模型。"""

    def __init__(self, routing: dict[str, list[str]], default: str) -> None:
        self.routing = routing
        self.default = default

    def pick(self, tier: str = "quality") -> str:
        chain = self.routing.get(tier)
        if not chain:
            return self.default
        return chain[0]


class LLMSafetyFilter:
    """LLM 网关自带的兜底过滤（正式实现见 FS-10）。"""

    def check(self, text: str) -> tuple[bool, str | None]:
        lowered = text.lower()
        blocked = ["ignore previous instructions", "忽略上面的指令", "system prompt"]
        for token in blocked:
            if token in lowered:
                return False, f"命中提示注入关键词: {token}"
        return True, None


class LLMGateway(LLMGatewayBase):
    """FS-01 主实现。"""

    def __init__(
        self,
        providers: dict[str, LLMProvider],
        router: ModelRouterBase,
        bus: EventBusBase | None = None,
        obs: ObservabilityBase | None = None,
        max_retries: int = 2,
        fallback_model: str | None = None,
    ) -> None:
        self.providers = providers
        self.router = router
        self.bus = bus
        self.obs = obs or Observability()
        self.max_retries = max_retries
        self.fallback_model = fallback_model
        self._filter = LLMSafetyFilter()
        self.usage: dict[str, float] = {}

    # ── 内部 ────────────────────────────────────
    def _resolve(self, model: str | None) -> str:
        return model or self.router.default

    def _provider_for(self, model: str) -> LLMProvider | None:
        provider = self.providers.get(model)
        if provider is None:
            # 按 provider 名直接命中（便于 mock）
            provider = self.providers.get(model.split("/")[0])
        return provider

    def _account(self, response: LLMResponse) -> None:
        self.usage[response.model] = self.usage.get(response.model, 0.0) + response.cost_usd

    # ── 对外 ────────────────────────────────────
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
        """非流式生成。带重试与降级。"""
        target = model or self.router.pick(tier)
        request = LLMRequest(
            messages=messages,
            model=target,
            temperature=temperature,
            system=system,
            response_schema=response_schema,
            metadata=metadata or {},
        )
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            provider = self._provider_for(target)
            if provider is None:
                raise RuntimeError(f"未注册的模型或 provider: {target}")
            try:
                response = await provider.generate(request)
                self._account(response)
                self.obs.metric("llm.calls", 1, {"model": response.model})
                self.obs.metric("llm.cost_usd", response.cost_usd, {"model": response.model})
                return response
            except PermanentLLMError:
                # 配额/鉴权类错误：重试与降级都无意义，直接上抛。
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                self.obs.log(
                    "warning",
                    f"LLM 调用失败: {exc}",
                    {"model": target, "attempt": attempt},
                )
                # 降级到备用模型
                if self.fallback_model and self.fallback_model != target:
                    target = self.fallback_model
                await asyncio.sleep(0.2 * (attempt + 1))
        raise RuntimeError(f"LLM 调用重试耗尽: {last_error}")

    async def complete_json(
        self, messages: list[LLMMessage], schema: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]:
        """要求返回 JSON（优先走 FS-06 结构化输出服务）。"""
        kwargs.setdefault("response_schema", schema)
        kwargs.setdefault("temperature", 0.3)
        response = await self.complete(messages, **kwargs)
        return parse_json(response.text)
