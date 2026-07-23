"""Approval exception re-exports for the Phase 5 package."""

from __future__ import annotations

from sentinelforge.exceptions import (
    ApprovalAlreadyConsumedError,
    ApprovalCancelledError,
    ApprovalCurrentPolicyDeniedError,
    ApprovalDecisionNotFoundError,
    ApprovalError,
    ApprovalExecutionError,
    ApprovalExecutionNotFoundError,
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalInvalidStateError,
    ApprovalPersistenceError,
    ApprovalReplayError,
    ApprovalRequestNotFoundError,
    ApprovalSafetyBlockedError,
    ReviewerIdentityError,
)

__all__ = [
    "ApprovalAlreadyConsumedError",
    "ApprovalCancelledError",
    "ApprovalCurrentPolicyDeniedError",
    "ApprovalDecisionNotFoundError",
    "ApprovalError",
    "ApprovalExecutionError",
    "ApprovalExecutionNotFoundError",
    "ApprovalExpiredError",
    "ApprovalIntegrityError",
    "ApprovalInvalidStateError",
    "ApprovalPersistenceError",
    "ApprovalReplayError",
    "ApprovalRequestNotFoundError",
    "ApprovalSafetyBlockedError",
    "ReviewerIdentityError",
]
