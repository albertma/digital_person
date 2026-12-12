"""FS-02 编排引擎 —— 默认实现（自研轻量状态机）。"""

from __future__ import annotations

import inspect
from typing import Any

from digital_person.core.fs.orchestration.orchestration_base import (
    Checkpoint,
    OrchestrationEngineBase,
    Workflow,
)


class OrchestrationEngine(OrchestrationEngineBase):
    """FS-02 主实现。"""

    def __init__(self) -> None:
        self.workflows: dict[str, Workflow] = {}
        self.checkpoints: dict[str, Checkpoint] = {}
        self._counter = 0

    def register(self, workflow: Workflow) -> Workflow:
        self.workflows[workflow.workflow_id] = workflow
        return workflow

    async def invoke(
        self,
        workflow_id: str,
        initial_state: dict[str, Any],
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        """执行工作流。节点可在 state 中返回 `__pause__` 触发 HITL。"""
        workflow = self.workflows[workflow_id]
        instance_id = instance_id or f"run_{self._counter:04d}"
        self._counter += 1

        state = dict(initial_state)
        node = workflow.entry
        steps = 0
        while node and steps < workflow.max_steps:
            steps += 1
            fn = workflow.nodes[node]
            result = fn(state)
            if inspect.isawaitable(result):
                result = await result
            state.update(result or {})
            if state.get("__pause__"):
                # 暂停点必须**写进 checkpoint 的 state**：
                # resume 时要从「下一个节点」继续，而不是从入口重跑。
                state["__paused_at__"] = node
                self.checkpoints[instance_id] = Checkpoint(
                    workflow_id=workflow_id, node=node, state=dict(state), paused=True
                )
                break
            self.checkpoints[instance_id] = Checkpoint(
                workflow_id=workflow_id, node=node, state=dict(state)
            )
            node = workflow.next_node(node)
        state["__instance_id__"] = instance_id
        state["__steps__"] = steps
        return state

    async def resume(
        self, instance_id: str, patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """从 checkpoint 恢复（人工审核后继续）。"""
        checkpoint = self.checkpoints[instance_id]
        state = dict(checkpoint.state)
        state.pop("__pause__", None)
        paused_at = state.pop("__paused_at__", None)
        if patch:
            state.update(patch)
        workflow = self.workflows[checkpoint.workflow_id]
        node = workflow.next_node(paused_at) if paused_at else workflow.entry
        steps = 0
        while node and steps < workflow.max_steps:
            steps += 1
            result = workflow.nodes[node](state)
            if inspect.isawaitable(result):
                result = await result
            state.update(result or {})
            if state.get("__pause__"):
                state["__paused_at__"] = node
                self.checkpoints[instance_id] = Checkpoint(
                    workflow_id=checkpoint.workflow_id,
                    node=node,
                    state=dict(state),
                    paused=True,
                )
                return state
            # 走完的节点也要落 checkpoint——否则 checkpoint 会一直停留在
            # 上一次暂停的状态（paused=True），把已完成的流程当成待办。
            self.checkpoints[instance_id] = Checkpoint(
                workflow_id=checkpoint.workflow_id,
                node=node,
                state=dict(state),
                paused=False,
            )
            node = workflow.next_node(node)
        state["__instance_id__"] = instance_id
        self.checkpoints[instance_id] = Checkpoint(
            workflow_id=checkpoint.workflow_id,
            node=node or "",
            state=dict(state),
            paused=False,
        )
        return state
