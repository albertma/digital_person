"""FS-02 编排引擎 —— 抽象契约层。

状态机式多步 Agent 流程（节点 + 条件边 + checkpoint + human-in-the-loop 暂停）。
接口对齐 LangGraph 的心智模型，未来可平滑替换。
默认实现见 `orchestration.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

NodeFn = Callable[[dict[str, Any]], Any]  # 支持同步与 async 节点


@dataclass
class Checkpoint:
    """流程检查点。"""

    workflow_id: str
    node: str
    state: dict[str, Any]
    paused: bool = False


@dataclass
class Workflow:
    """工作流定义（节点 + 边）。"""

    workflow_id: str
    nodes: dict[str, NodeFn] = field(default_factory=dict)
    edges: dict[str, str] = field(default_factory=dict)
    entry: str = ""
    max_steps: int = 50

    def add_node(self, name: str, fn: NodeFn) -> "Workflow":
        self.nodes[name] = fn
        if not self.entry:
            self.entry = name
        return self

    def add_edge(self, src: str, dst: str) -> "Workflow":
        self.edges[src] = dst
        return self

    def next_node(self, current: str) -> str | None:
        return self.edges.get(current)


class OrchestrationEngineBase(ABC):
    """编排引擎契约。"""

    @abstractmethod
    def register(self, workflow: Workflow) -> Workflow:
        """注册工作流。"""

    @abstractmethod
    async def invoke(
        self,
        workflow_id: str,
        initial_state: dict[str, Any],
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """执行工作流。节点可在 state 中返回 `__pause__` 触发 HITL。"""

    @abstractmethod
    async def resume(
        self, instance_id: str, patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """从 checkpoint 恢复（人工审核后继续）。"""
