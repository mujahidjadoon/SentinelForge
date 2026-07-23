"""Explicit run lifecycle state transitions."""

from __future__ import annotations

from sentinelforge.exceptions import InvalidRunTransitionError
from sentinelforge.models.enums import RunStatus

VALID_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.CREATED: frozenset({RunStatus.VALIDATING}),
    RunStatus.VALIDATING: frozenset({RunStatus.RUNNING, RunStatus.FAILED, RunStatus.BLOCKED}),
    RunStatus.RUNNING: frozenset({RunStatus.EVALUATING, RunStatus.FAILED, RunStatus.BLOCKED}),
    RunStatus.EVALUATING: frozenset({RunStatus.COMPLETED, RunStatus.FAILED}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.BLOCKED: frozenset(),
}


def transition_run_status(current: RunStatus, target: RunStatus) -> RunStatus:
    """Return target when the transition is valid, otherwise raise."""
    if target not in VALID_TRANSITIONS[current]:
        msg = f"Invalid run transition: {current.value} -> {target.value}"
        raise InvalidRunTransitionError(msg)
    return target
