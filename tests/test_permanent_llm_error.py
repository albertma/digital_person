"""永久性 LLM 错误（配额 / 鉴权 / 余额）必须**立刻失败**，不得重试。

背景：MiniMax 的 429「已达到 Token Plan 用量上限」是**配额**问题。
旧逻辑把它当瞬时限流：Provider 退避 3 轮（5/10/20 秒）、
网关又降级重试 3 轮——用户等了一分多钟才看到真实原因，
而且它还排在堆栈最后一行。这些都用桩服务器钉死。
"""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from digital_person.app.providers.openai_compat import OpenAICompatProvider
from digital_person.core.fs.llm_gateway import (
    LLMGateway,
    LLMMessage,
    LLMRequest,
    ModelRouter,
    PermanentLLMError,
)
from digital_person.core.fs.observability import Observability


class _StubServer:
    """按脚本回放状态码与响应体的桩 HTTP 服务。"""

    def __init__(self, responses: list[tuple[int, str]]) -> None:
        self.responses = list(responses)
        self.hits: list[str] = []

        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                server.hits.append(self.path)
                status, body = (
                    server.responses.pop(0)
                    if server.responses
                    else (200, "{}")
                )
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def stop(self) -> None:
        self.httpd.shutdown()


def _ok_body() -> str:
    return json.dumps(
        {
            "id": "1",
            "object": "chat.completion",
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    )


@pytest.fixture()
def request_obj() -> LLMRequest:
    return LLMRequest(messages=[LLMMessage(role="user", content="hi")])


@pytest.fixture(autouse=True)
def fast_sleep(monkeypatch):
    """把 Provider 的退避睡眠换成瞬回——真实 429 退避要 5 秒起步。"""
    import digital_person.app.providers.openai_compat as oc

    async def _instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr(oc, "_sleep", _instant)
    # 网关层的退避同样换掉（asyncio.sleep 直接引用，需打到模块属性）
    import digital_person.core.fs.llm_gateway.llm_gateway as gw

    monkeypatch.setattr(gw, "asyncio", type("A", (), {"sleep": staticmethod(_instant)}))


# ── Provider 层 ───────────────────────────────────
@pytest.mark.asyncio
async def test_quota_429_fails_immediately_without_retry(request_obj):
    """MiniMax 的「Token Plan 用量上限」是配额问题——一次都不该重试。"""
    server = _StubServer(
        [
            (
                429,
                '{"type":"error","error":{"type":"rate_limit_error",'
                '"message":"已达到 Token Plan 用量上限：请升级套餐 (2056)"}}',
            )
        ]
    )
    provider = OpenAICompatProvider(
        api_key="k", base_url=server.url, model="m", max_retries=3
    )
    try:
        with pytest.raises(PermanentLLMError, match="用量上限"):
            await provider.generate(request_obj)
        # 只打了一次——重试 3 轮的配置形同虚设才对
        assert len(server.hits) == 1
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_insufficient_balance_402_is_permanent(request_obj):
    server = _StubServer(
        [
            (
                402,
                '{"error":{"message":"Insufficient Balance","type":"insufficient_balance_error"}}',
            )
        ]
    )
    provider = OpenAICompatProvider(
        api_key="k", base_url=server.url, model="m", max_retries=3
    )
    try:
        with pytest.raises(PermanentLLMError):
            await provider.generate(request_obj)
        assert len(server.hits) == 1
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_model_not_found_404_is_permanent(request_obj):
    """模型下架（MiniMax 实测 404 "no longer available"）也不重试。"""
    server = _StubServer(
        [
            (
                404,
                '{"error":{"message":"The model \\"m2.5\\" is no longer available. (2069)"}}',
            )
        ]
    )
    provider = OpenAICompatProvider(
        api_key="k", base_url=server.url, model="m", max_retries=3
    )
    try:
        with pytest.raises(PermanentLLMError):
            await provider.generate(request_obj)
        assert len(server.hits) == 1
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_transient_429_still_retries(request_obj):
    """普通瞬时限流仍然走退避重试——不能一刀切。"""
    server = _StubServer(
        [
            (429, '{"error":{"message":"Requests too fast"}}'),
            (200, _ok_body()),
        ]
    )
    provider = OpenAICompatProvider(
        api_key="k", base_url=server.url, model="m", max_retries=3
    )
    try:
        resp = await provider.generate(request_obj)
        assert resp.text == "ok"
        assert len(server.hits) == 2  # 第一次 429 + 重试成功
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_server_error_still_retries(request_obj):
    server = _StubServer([(500, "oops"), (200, _ok_body())])
    provider = OpenAICompatProvider(
        api_key="k", base_url=server.url, model="m", max_retries=3
    )
    try:
        resp = await provider.generate(request_obj)
        assert resp.text == "ok"
        assert len(server.hits) == 2
    finally:
        server.stop()


# ── 网关层 ─────────────────────────────────────────
@pytest.mark.asyncio
async def test_gateway_does_not_retry_permanent_error(request_obj):
    """网关的重试与降级也要对永久错误直通。"""

    server = _StubServer(
        [
            (
                429,
                '{"error":{"message":"已达到 Token Plan 用量上限：请升级 (2056)"}}',
            )
        ]
    )

    class _Provider(OpenAICompatProvider):
        pass

    provider = _Provider(api_key="k", base_url=server.url, model="m")
    router = ModelRouter(routing={"quality": ["m"]}, default="m")
    gateway = LLMGateway(
        providers={"m": provider}, router=router, obs=Observability(), max_retries=3
    )
    try:
        with pytest.raises(PermanentLLMError, match="用量上限"):
            await gateway.complete(request_obj.messages, model="m")
        assert len(server.hits) == 1
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_gateway_retries_transient_error(request_obj):
    """网关层对普通错误仍保留重试。"""
    server = _StubServer([(500, "oops"), (200, _ok_body())])

    provider = OpenAICompatProvider(api_key="k", base_url=server.url, model="m")
    router = ModelRouter(routing={"quality": ["m"]}, default="m")
    gateway = LLMGateway(
        providers={"m": provider}, router=router, obs=Observability(), max_retries=2
    )
    try:
        text = await gateway.complete(request_obj.messages, model="m")
        assert text.text == "ok"
        assert len(server.hits) == 2
    finally:
        server.stop()
