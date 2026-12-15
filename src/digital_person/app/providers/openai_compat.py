"""OpenAI 兼容 Provider —— 覆盖 DeepSeek / Qwen(dashscope) / Kimi / Moonshot / 智谱 GLM / vLLM / Ollama 等。

刻意不依赖 openai SDK：用 httpx 直连 `/chat/completions`，减少依赖并让各家差异可控。

## 三个必须处理的现实差异

1. **路径的版本段**：OpenAI 是 ``/v1``，智谱 BigModel 是 ``/paas/v4``。
   见 :meth:`OpenAICompatProvider._endpoint`。
2. **思考型模型（reasoning model）**：GLM-5.3、DeepSeek-reasoner 这类模型
   默认会先生成一大段思维链。实测在 8000 字的抽取任务上：
   开着思考 = 441 秒 / 4.9 万 completion token / 可能被 max_tokens 截断成空结果；
   关掉思考 = 24 秒 / 3000 token / 结果完整。
   所以 :attr:`OpenAICompatProvider.thinking` 默认关掉，
   单次调用可以用 ``request.metadata["thinking"]`` 覆盖。
3. **限流（429）**：coding 套餐的并发额度很低。超时后立刻重试，
   前一个请求还在服务端跑，重试必然撞 429 —— 这会滚成雪崩。
   所以 429 要**单独退避**（见 :meth:`OpenAICompatProvider._retry_delay`）。
   但**配额型 429**（「Token Plan 用量上限」/余额不足）是永久错误，
   直接抛 :class:`PermanentLLMError`，不重试（见 :meth:`_permanent_error`）。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from digital_person.core.fs.llm_gateway import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
    PermanentLLMError,
)


#: 响应体里出现这些字样，说明是配额/余额类永久错误（MiniMax 实测）。
_PERMANENT_MARKERS = (
    "insufficient_balance",
    "余额不足",
    "用量上限",
    "exceeded your current quota",
    "billing",
)

# 常见价格表（美元 / 百万 token），用于成本计量；未列出则按 0 计。
PRICING: dict[str, tuple[float, float]] = {
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "qwen-plus": (0.40, 1.20),
    "qwen-max": (1.60, 3.40),
    "moonshot-v1-8k": (1.20, 3.00),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "glm-5.3": (0.60, 2.20),
}

#: 版本段结尾的正则（``/v1`` ~ ``/v9``）。
_VERSION_SUFFIX = re.compile(r"/v\d+$")


class OpenAICompatProvider(LLMProvider):
    """OpenAI 兼容 /chat/completions 客户端。"""

    def __init__(
        self,
        name: str = "openai-compat",
        api_key: str = "",
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        timeout: float = 120.0,
        max_retries: int = 2,
        enable_json_mode: bool = True,
        thinking: str = "disabled",
        default_max_tokens: int | None = None,
    ) -> None:
        self.name = name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.enable_json_mode = enable_json_mode
        #: 思考型模型的思维链开关：``disabled`` / ``enabled`` / ``auto``。
        #:
        #: 默认 ``disabled``——见模块文档第 2 点。
        #: ``auto`` 表示不下发这个参数，交给服务端自己决定。
        self.thinking = thinking
        #: 输出上限。思考型模型不设上限时可能生成几万 token 的思维链，
        #: 既慢又会把 ``max_tokens`` 预算吃光。
        self.default_max_tokens = default_max_tokens

    # ── 内部 ────────────────────────────────────
    def _endpoint(self) -> str:
        """拼 chat/completions 路径。

        不同服务的版本段不一样：OpenAI 是 ``/v1``，
        智谱 BigModel 是 ``/paas/v4``（或 coding 通道 ``/api/coding/paas/v4``）。
        规则：base_url 已经以版本段（``/v1``~``/v9``）结尾的，
        直接接 ``/chat/completions``；否则按 OpenAI 标准补 ``/v1``。
        """
        if _VERSION_SUFFIX.search(self.base_url):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    def _cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        p_in, p_out = PRICING.get(model, (0.0, 0.0))
        return (prompt_tokens * p_in + completion_tokens * p_out) / 1_000_000

    @staticmethod
    def _messages(request: LLMRequest) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for msg in request.messages:
            messages.append({"role": msg.role, "content": msg.content})
        return messages

    @staticmethod
    def _ensure_json_hint(messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """OpenAI 兼容的 json_object 模式要求 prompt 中出现 "json" 字样。

        这里做通用兜底：若整段对话都未提及 json，则在最后一条 user 消息后补一句。
        """
        blob = " ".join(m.get("content", "") for m in messages).lower()
        if "json" in blob:
            return messages
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "user":
                messages[i] = {
                    **messages[i],
                    "content": f"{messages[i]['content']}\n\n请使用 JSON 格式输出。",
                }
                break
        return messages

    @staticmethod
    def _strip_think(text: str) -> str:
        """剥掉模型拼在正文里的 <think> 思维链。"""
        return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()

    @staticmethod
    def _thinking_payload(mode: str) -> dict[str, str] | None:
        """思考参数形状：GLM-5.x 用 level，旧接口用 type。"""
        if mode in ("enabled", "disabled"):
            return {"type": mode}
        if mode in ("low", "high", "max"):
            return {"level": mode}
        return None

    def _thinking_mode(self, request: LLMRequest) -> str:
        """这次调用要不要开思维链。

        单次调用可以用 ``request.metadata["thinking"]`` 覆盖 provider 默认值——
        「机械抽取」关掉（快且稳），「高层归纳」可以打开（想得更细）。
        """
        mode = request.metadata.get("thinking", self.thinking)
        # 智谱 GLM-5.x 是「始终思考」模型：不能 disabled，
        # 只能用 low / high / max 这类档位。
        if mode not in ("disabled", "enabled", "auto", "low", "high", "max"):
            return self.thinking
        return str(mode)

    @staticmethod
    def _retry_delay(attempt: int, status_code: int | None, retry_after: str | None) -> float:
        """重试前的等待秒数。

        **429 要退得更久**：coding 套餐并发额度低，
        服务端往往还挂着上一个没跑完的请求。
        立刻重试只会再撞一次墙，然后滚成雪崩。
        """
        if status_code == 429:
            if retry_after:
                try:
                    return max(1.0, float(retry_after))
                except ValueError:
                    pass
            return min(30.0, 5.0 * (2**attempt))
        # 超时也要等一等：请求可能还在服务端跑着，
        # 立刻重试等于自己和自己抢并发额度。
        return min(10.0, 1.0 * (2**attempt))

    @staticmethod
    def _permanent_error(status_code: int, body: str) -> bool:
        """这个错误重试有没有意义。

        - 401/402/403：鉴权与付费问题，重试无解；
        - 429 但体里写的是「用量上限 / 余额不足」：是**配额**不是瞬时限流；
        - 404「model no longer available」：模型下架，重试无解。
        """
        if status_code in (401, 402, 403):
            return True
        blob = (body or "")[:400]
        if any(marker in blob for marker in _PERMANENT_MARKERS):
            return True
        if status_code == 404 and "no longer available" in blob:
            return True
        return False

    # ── 对外 ────────────────────────────────────
    async def generate(self, request: LLMRequest) -> LLMResponse:
        import httpx

        model = request.model or self.model
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._messages(request),
            "temperature": request.temperature,
            "stream": False,
        }
        if self.enable_json_mode and request.response_schema:
            payload["response_format"] = {"type": "json_object"}
            payload["messages"] = self._ensure_json_hint(payload["messages"])

        thinking = self._thinking_mode(request)
        thinking_payload = self._thinking_payload(thinking)
        if thinking_payload is not None:
            payload["thinking"] = thinking_payload

        max_tokens = request.max_tokens or self.default_max_tokens
        if max_tokens:
            payload["max_tokens"] = max_tokens

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        last_status: int | None = None
        started = time.time()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(self.max_retries + 1):
                resp = None
                try:
                    resp = await client.post(
                        self._endpoint(), json=payload, headers=headers
                    )
                    if resp.status_code >= 400:
                        last_status = resp.status_code
                        if self._permanent_error(resp.status_code, resp.text):
                            # 401/402/403 与配额上限：重试无意义，立刻失败。
                            # 否则会白等几轮退避，真实原因还埋在堆栈里。
                            raise PermanentLLMError(
                                f"HTTP {resp.status_code}: {resp.text[:300]}"
                            )
                        raise RuntimeError(
                            f"HTTP {resp.status_code}: {resp.text[:300]}"
                        )
                    data = resp.json()
                    break
                except PermanentLLMError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    if attempt == self.max_retries:
                        raise
                    await _sleep(
                        self._retry_delay(
                            attempt,
                            last_status,
                            resp.headers.get("Retry-After") if resp is not None else None,
                        )
                    )
            else:  # pragma: no cover
                raise RuntimeError(f"请求失败: {last_error}")

        choice = data["choices"][0]
        text = choice["message"].get("content") or ""
        # MiniMax-M2.7 等模型会把 <think>…</think> 直接拼进 content。
        # 结构化输出要解析 JSON，思维链混进去会直接失败——先剥掉。
        text = self._strip_think(text)
        # deepseek-reasoner 会把思维链放在 reasoning_content，正文仍在 content
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        return LLMResponse(
            text=text,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=int((time.time() - started) * 1000),
            cost_usd=self._cost(model, prompt_tokens, completion_tokens),
            metadata={
                "provider": self.name,
                "finish_reason": choice.get("finish_reason"),
                "thinking": thinking,
            },
        )


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
