"""Web 客户端 —— 表现层适配器。

定位：**把 IS-05（框架无关的 API 网关）适配到 HTTP**，不做任何业务编排。
依赖方向：``web → core.integration → core.bu → core.fs``，保持"依赖只能向下"。

技术选型：FastAPI + 零构建单页前端（原生 HTML/JS + SSE）。
理由见 ``docs/web-ui.md``。

前端静态资源与后端代码在同一个 Python 包内（``web/static/``），
由 ``pyproject.toml`` 的 ``package-data`` 随 wheel 一起分发——
因此 ``pip install digital-person`` 后 ``digital-person ui`` 开箱可用。
"""

from digital_person.web.server import create_app, run_server

__all__ = ["create_app", "run_server"]
