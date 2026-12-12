"""Anthropic Provider —— Claude 系列（原生 /v1/messages 接口）。

若未安装 anthropic SDK，则回退为直连 HTTP（同样零依赖）。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from digital_person.core.fs.llm_gateway import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
    PermanentLLMError,
)

PRICING: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-opus-4-1": (15.00, 75.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


class AnthropicProvider(LLMProvider):
    """Claude Provider。"""

    def __init__(
        self,
        name: str = "anthropic",
        api_key: str = "",
        model: str = "claude-sonnet-4-5",
        base_url: str = "https://api.anthropic.com",
        timeout: float = 120.0,
        max_tokens: int = 4096,
        max_retries: int = 2,
    ) -> None:
        self.name = name
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.max_retries = max_retries

    def _cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        p_in, p_out = PRICING.get(model, (0.0, 0.0))
        return (prompt_tokens * p_in + completion_tokens * p_out) / 1_000_000

    async def generate(self, request: LLMRequest) -> LLMResponse:
        import httpx

        model = request.model or self.model
        # Anthropic 的 system 是顶层字段，不在 messages 里
        system_parts = [request.system] if request.system else []
        messages = [
            {"role": "user" if m.role == "user" else "assistant", "content": m.content}
            for m in request.messages
        ]
        if not messages:
            messages = [{"role": "user", "content": ""}]

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens or self.max_tokens,
            "temperature": request.temperature,
            "messages": messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(p for p in system_parts if p)

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        last_error: Exception | None = None
        started = time.time()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(
                        f"{self.base_url}/v1/messages", json=payload, headers=headers
                    )
                    if resp.status_code >= 400:
                        if resp.status_code in (401, 402, 403):
                            # 鉴权/付费类错误重试无意义，直接上抛。
                            raise PermanentLLMError(
                                f"HTTP {resp.status_code}: {resp.text[:300]}"
                            )
                        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                    data = resp.json()
                    break
                except PermanentLLMError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    if attempt == self.max_retries:
                        raise
                    import asyncio

                    await asyncio.sleep(0.5 * (2**attempt))
            else:  # pragma: no cover
                raise RuntimeError(f"请求失败: {last_error}")

        text = "".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        )
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("input_tokens", 0))
        completion_tokens = int(usage.get("output_tokens", 0))
        return LLMResponse(
            text=text,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=int((time.time() - started) * 1000),
            cost_usd=self._cost(model, prompt_tokens, completion_tokens),
            metadata={"provider": self.name, "stop_reason": data.get("stop_reason")},
        )
