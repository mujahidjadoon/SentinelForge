"""Explicit Phase 8 orchestration state transitions."""

from __future__ import annotations

from sentinelforge.exceptions import OrchestrationIllegalStateTransitionError
from sentinelforge.models.enums import AgentTaskStatus, OrchestrationRunStatus

RUN_TRANSITIONS: dict[OrchestrationRunStatus, set[OrchestrationRunStatus]] = {
    OrchestrationRunStatus.CREATED: {OrchestrationRunStatus.VALIDATING},
    OrchestrationRunStatus.VALIDATING: {
        OrchestrationRunStatus.READY,
        OrchestrationRunStatus.FAILED,
    },
    OrchestrationRunStatus.READY: {
        OrchestrationRunStatus.RUNNING,
        OrchestrationRunStatus.CANCELED,
    },
    OrchestrationRunStatus.RUNNING: {
        OrchestrationRunStatus.PAUSED,
        OrchestrationRunStatus.BLOCKED,
        OrchestrationRunStatus.COMPLETED,
        OrchestrationRunStatus.FAILED,
        OrchestrationRunStatus.CANCELED,
    },
    OrchestrationRunStatus.PAUSED: {
        OrchestrationRunStatus.RUNNING,
        OrchestrationRunStatus.CANCELED,
    },
    OrchestrationRunStatus.BLOCKED: {
        OrchestrationRunStatus.RUNNING,
        OrchestrationRunStatus.FAILED,
        OrchestrationRunStatus.CANCELED,
    },
    OrchestrationRunStatus.COMPLETED: set(),
    OrchestrationRunStatus.FAILED: set(),
    OrchestrationRunStatus.CANCELED: set(),
}

TASK_TRANSITIONS: dict[AgentTaskStatus, set[AgentTaskStatus]] = {
    AgentTaskStatus.PENDING: {
        AgentTaskStatus.WAITING_FOR_DEPENDENCY,
        AgentTaskStatus.READY,
        AgentTaskStatus.CANCELED,
    },
    AgentTaskStatus.WAITING_FOR_DEPENDENCY: {
        AgentTaskStatus.READY,
        AgentTaskStatus.SKIPPED,
        AgentTaskStatus.CANCELED,
        AgentTaskStatus.BLOCKED,
    },
    AgentTaskStatus.READY: {
        AgentTaskStatus.RUNNING,
        AgentTaskStatus.SKIPPED,
        AgentTaskStatus.CANCELED,
    },
    AgentTaskStatus.RUNNING: {
        AgentTaskStatus.READY,
        AgentTaskStatus.SUCCEEDED,
        AgentTaskStatus.FAILED,
        AgentTaskStatus.WAITING_FOR_APPROVAL,
        AgentTaskStatus.BLOCKED,
        AgentTaskStatus.CANCELED,
    },
    AgentTaskStatus.WAITING_FOR_APPROVAL: {
        AgentTaskStatus.RUNNING,
        AgentTaskStatus.BLOCKED,
        AgentTaskStatus.CANCELED,
    },
    AgentTaskStatus.BLOCKED: {AgentTaskStatus.READY, AgentTaskStatus.CANCELED},
    AgentTaskStatus.SUCCEEDED: set(),
    AgentTaskStatus.FAILED: set(),
    AgentTaskStatus.SKIPPED: set(),
    AgentTaskStatus.CANCELED: set(),
}


def transition_run_status(
    current: OrchestrationRunStatus,
    target: OrchestrationRunStatus,
) -> OrchestrationRunStatus:
    """Return target if a run transition is legal, otherwise fail closed."""
    if target not in RUN_TRANSITIONS[current]:
        msg = f"Illegal orchestration run transition: {current.value} -> {target.value}"
        raise OrchestrationIllegalStateTransitionError(msg)
    return target


def transition_task_status(
    current: AgentTaskStatus,
    target: AgentTaskStatus,
) -> AgentTaskStatus:
    """Return target if a task transition is legal, otherwise fail closed."""
    if target not in TASK_TRANSITIONS[current]:
        msg = f"Illegal agent task transition: {current.value} -> {target.value}"
        raise OrchestrationIllegalStateTransitionError(msg)
    return target
