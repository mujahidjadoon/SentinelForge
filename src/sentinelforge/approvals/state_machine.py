"""Explicit approval lifecycle transition rules."""

from __future__ import annotations

from sentinelforge.exceptions import ApprovalInvalidStateError
from sentinelforge.models.enums import ApprovalStatus

TERMINAL_APPROVAL_STATUSES = {
    ApprovalStatus.REJECTED,
    ApprovalStatus.EXPIRED,
    ApprovalStatus.CANCELLED,
    ApprovalStatus.CONSUMED,
    ApprovalStatus.EXECUTION_FAILED,
}

ALLOWED_APPROVAL_TRANSITIONS: dict[ApprovalStatus, set[ApprovalStatus]] = {
    ApprovalStatus.PENDING: {
        ApprovalStatus.APPROVED,
        ApprovalStatus.REJECTED,
        ApprovalStatus.EXPIRED,
        ApprovalStatus.CANCELLED,
    },
    ApprovalStatus.APPROVED: {
        ApprovalStatus.CONSUMED,
        ApprovalStatus.EXPIRED,
        ApprovalStatus.CANCELLED,
        ApprovalStatus.EXECUTION_FAILED,
    },
    ApprovalStatus.REJECTED: set(),
    ApprovalStatus.EXPIRED: set(),
    ApprovalStatus.CANCELLED: set(),
    ApprovalStatus.CONSUMED: set(),
    ApprovalStatus.EXECUTION_FAILED: set(),
}


def transition_approval_status(current: ApprovalStatus, target: ApprovalStatus) -> ApprovalStatus:
    """Validate and return an allowed approval status transition."""
    if target not in ALLOWED_APPROVAL_TRANSITIONS[current]:
        msg = f"Invalid approval transition: {current.value} -> {target.value}"
        raise ApprovalInvalidStateError(msg)
    return target


def is_terminal_approval_status(status: ApprovalStatus) -> bool:
    """Return true when the status cannot transition further."""
    return status in TERMINAL_APPROVAL_STATUSES
