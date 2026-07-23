"""Deterministic sequential scheduler for Phase 8 workflows."""

from __future__ import annotations

from dataclasses import dataclass

from sentinelforge.models.enums import AgentTaskStatus, WorkflowEdgeType
from sentinelforge.orchestrations.models import (
    OrchestratedAgentTask,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowTaskDefinition,
)


@dataclass(frozen=True)
class SchedulerDecision:
    """One deterministic scheduler decision."""

    selected_task_id: str | None
    reason: str
    blocked: bool = False
    deadlocked: bool = False


class OrchestrationScheduler:
    """Select the next executable task from a validated workflow."""

    def select_next(
        self,
        workflow: WorkflowDefinition,
        tasks: list[OrchestratedAgentTask],
    ) -> SchedulerDecision:
        """Return the next ready workflow task ID or a terminal scheduler reason."""
        task_state = {task.workflow_task_id: task for task in tasks}
        pending = [
            definition
            for definition in _ordered_workflow_tasks(workflow)
            if task_state[definition.task_id].status
            in {
                AgentTaskStatus.PENDING,
                AgentTaskStatus.WAITING_FOR_DEPENDENCY,
                AgentTaskStatus.READY,
                AgentTaskStatus.BLOCKED,
            }
        ]
        if not pending:
            return SchedulerDecision(selected_task_id=None, reason="no-pending-tasks")
        blocked_approval = [
            task
            for task in tasks
            if task.status is AgentTaskStatus.WAITING_FOR_APPROVAL
        ]
        if blocked_approval:
            return SchedulerDecision(
                selected_task_id=None,
                reason="approval-required",
                blocked=True,
            )
        for definition in pending:
            current = task_state[definition.task_id]
            if current.status is AgentTaskStatus.BLOCKED:
                continue
            if _dependencies_satisfied(workflow, definition.task_id, task_state):
                return SchedulerDecision(selected_task_id=definition.task_id, reason="ready")
        return SchedulerDecision(
            selected_task_id=None,
            reason="dependency-deadlock",
            deadlocked=True,
        )


def dependency_edges(workflow: WorkflowDefinition, task_id: str) -> list[WorkflowEdge]:
    """Return incoming dependency edges for one workflow task."""
    return sorted(
        [edge for edge in workflow.edges if edge.target_task_id == task_id],
        key=lambda edge: edge.edge_id,
    )


def _dependencies_satisfied(
    workflow: WorkflowDefinition,
    task_id: str,
    task_state: dict[str, OrchestratedAgentTask],
) -> bool:
    for edge in dependency_edges(workflow, task_id):
        source = task_state[edge.source_task_id]
        if edge.edge_type is WorkflowEdgeType.REQUIRES_SUCCESS:
            if source.status is not AgentTaskStatus.SUCCEEDED:
                return False
        elif edge.edge_type is WorkflowEdgeType.REQUIRES_COMPLETION:
            if source.status not in {
                AgentTaskStatus.SUCCEEDED,
                AgentTaskStatus.FAILED,
                AgentTaskStatus.SKIPPED,
            }:
                return False
        elif edge.edge_type is WorkflowEdgeType.REVISION:
            if source.status is not AgentTaskStatus.SUCCEEDED:
                return False
        elif edge.edge_type is WorkflowEdgeType.OPTIONAL_CONTEXT:
            if source.status in {AgentTaskStatus.RUNNING, AgentTaskStatus.WAITING_FOR_APPROVAL}:
                return False
    return True


def _ordered_workflow_tasks(workflow: WorkflowDefinition) -> list[WorkflowTaskDefinition]:
    order = {task.task_id: index for index, task in enumerate(workflow.tasks)}
    levels = _task_levels(workflow)
    return sorted(
        workflow.tasks,
        key=lambda task: (levels[task.task_id], order[task.task_id], task.task_id),
    )


def _task_levels(workflow: WorkflowDefinition) -> dict[str, int]:
    levels = {task.task_id: 0 for task in workflow.tasks}
    changed = True
    while changed:
        changed = False
        for edge in sorted(workflow.edges, key=lambda item: item.edge_id):
            next_level = levels[edge.source_task_id] + 1
            if levels[edge.target_task_id] < next_level:
                levels[edge.target_task_id] = next_level
                changed = True
    return levels
