"""Human approval request service."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from pydantic import BaseModel

from sentinelforge.approvals.fingerprint import (
    ApprovalFingerprintInput,
    compute_approval_fingerprint,
)
from sentinelforge.approvals.identifiers import (
    generate_approval_decision_id,
    generate_approval_request_id,
)
from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalReviewView,
    ApprovalSummary,
)
from sentinelforge.config.models import ApprovalSettings
from sentinelforge.exceptions import (
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalInvalidStateError,
    ApprovalPersistenceError,
    ApprovalRequestNotFoundError,
    ReviewerIdentityError,
    TraceError,
)
from sentinelforge.models.common import utc_now, validate_safe_identifier
from sentinelforge.models.enums import (
    ApprovalDecisionType,
    ApprovalStatus,
    AuditEventType,
    Severity,
    TraceEventType,
)
from sentinelforge.models.json import JsonObject
from sentinelforge.policies.models import PolicyDecision
from sentinelforge.storage.repositories.approval_repository import ApprovalRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.tools.models import ToolCallRequest, ToolDefinition
from sentinelforge.tracing.recorder import TraceRecorder
from sentinelforge.tracing.sanitizer import TraceSanitizer


class ApprovalService:
    """Coordinate durable local human approvals."""

    def __init__(
        self,
        *,
        settings: ApprovalSettings,
        repository: ApprovalRepository | None = None,
        run_repository: RunRepository | None = None,
        sanitizer: TraceSanitizer | None = None,
        trace_recorder: TraceRecorder | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or ApprovalRepository()
        self.run_repository = run_repository or RunRepository()
        self.sanitizer = sanitizer or TraceSanitizer()
        self.trace_recorder = trace_recorder

    def create_request_for_policy_decision(
        self,
        connection: sqlite3.Connection,
        *,
        decision: PolicyDecision,
        definition: ToolDefinition,
        request: ToolCallRequest,
        validated_arguments: BaseModel,
    ) -> ApprovalRequest | None:
        """Create or reuse the durable approval request for one blocked tool call."""
        if not self.settings.enabled:
            return None
        try:
            return self.repository.get_request_for_tool_call(
                connection,
                request.tool_call_id,
            )
        except ApprovalRequestNotFoundError:
            pass

        now = utc_now()
        normalized_arguments = validated_arguments.model_dump(mode="json")
        resolved_relative_path = _string_or_none(
            decision.context_summary.get("resolved_relative_path")
        )
        fingerprint = compute_approval_fingerprint(
            ApprovalFingerprintInput(
                agent_id=request.agent_id,
                tool_name=definition.tool_name,
                tool_version=definition.version,
                normalized_arguments=normalized_arguments,
                original_tool_call_id=request.tool_call_id,
                policy_decision_id=decision.policy_decision_id,
                risk_level=decision.risk_level,
                resolved_relative_path=resolved_relative_path,
            )
        )
        approval_request = ApprovalRequest(
            approval_request_id=generate_approval_request_id(),
            original_run_id=request.run_id,
            original_trace_id=request.trace_id,
            original_tool_call_id=request.tool_call_id,
            policy_decision_id=decision.policy_decision_id,
            agent_id=request.agent_id,
            tool_name=definition.tool_name,
            tool_version=definition.version,
            risk_level=decision.risk_level,
            status=ApprovalStatus.PENDING,
            request_fingerprint=fingerprint,
            action_summary=_action_summary(definition, decision),
            sanitized_arguments=self.sanitizer.sanitize_attributes(normalized_arguments),
            resource_summary=_resource_summary(decision.context_summary),
            policy_set_id=decision.policy_set_id,
            policy_set_version=decision.policy_set_version,
            policy_content_hash=decision.policy_content_hash,
            winning_rule_id=decision.winning_rule_id,
            reason=decision.reason,
            created_at=now,
            expires_at=now + timedelta(minutes=self.settings.default_ttl_minutes),
            created_by_component="tool_gateway",
            metadata={
                "phase": "5",
                "source": "policy.require_approval",
                "fingerprint_inputs": {
                    "resolved_relative_path": resolved_relative_path,
                    "argument_keys": sorted(normalized_arguments),
                },
                "identity_notice": (
                    "Reviewer identity is locally asserted, not enterprise verified."
                ),
            },
        )
        try:
            self.repository.create_request(connection, approval_request)
        except ApprovalPersistenceError:
            return self.repository.get_request_for_tool_call(connection, request.tool_call_id)
        self._audit(
            connection,
            event_type=AuditEventType.APPROVAL_REQUESTED,
            severity=Severity.WARNING,
            message="Approval request created.",
            request=approval_request,
            details={"status": approval_request.status.value},
        )
        self._trace_event(
            connection,
            approval_request,
            event_type=TraceEventType.APPROVAL_REQUEST_CREATED,
            message="Approval request created.",
        )
        self._trace_event(
            connection,
            approval_request,
            event_type=TraceEventType.APPROVAL_REQUEST_PENDING,
            message="Approval request pending.",
        )
        return approval_request

    def get_review_view(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalReviewView:
        """Return sanitized request details for a human reviewer."""
        request = self.get_request(connection, approval_request_id)
        return ApprovalReviewView.from_request(request)

    def get_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalRequest:
        """Load a request and lazily persist expiration when applicable."""
        request = self.repository.get_request(connection, approval_request_id)
        return self.refresh_expiration(connection, request)

    def list_requests(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int | None = None,
        status: ApprovalStatus | None = None,
        run_id: str | None = None,
    ) -> list[ApprovalSummary]:
        """List approval summaries with safe limits."""
        safe_limit = _resolve_limit(
            limit,
            self.settings.default_list_limit,
            self.settings.maximum_list_limit,
        )
        return self.repository.list_requests(
            connection,
            limit=safe_limit,
            status=status,
            run_id=run_id,
        )

    def approve_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        reviewer_id: str,
        reason: str | None = None,
    ) -> tuple[ApprovalRequest, ApprovalDecision]:
        """Record human approval without executing the tool."""
        reviewer = validate_reviewer_id(reviewer_id)
        if self.settings.require_reviewer_reason_for_approval and not reason:
            msg = "approval reason is required by configuration"
            raise ApprovalInvalidStateError(msg)
        request = self.get_request(connection, approval_request_id)
        self._require_pending(request)
        self.validate_request_fingerprint(request)
        decided_at = utc_now()
        decision = ApprovalDecision(
            approval_decision_id=generate_approval_decision_id(),
            approval_request_id=request.approval_request_id,
            decision=ApprovalDecisionType.APPROVE,
            reviewer_id=reviewer,
            reason=reason,
            request_fingerprint=request.request_fingerprint,
            decided_at=decided_at,
            metadata={"identity_notice": "Locally asserted reviewer identity."},
        )
        updated = self.repository.approve_request(
            connection,
            request.approval_request_id,
            decided_at=decided_at,
        )
        self.repository.create_decision(connection, decision)
        self._audit(
            connection,
            event_type=AuditEventType.APPROVAL_APPROVED,
            severity=Severity.INFO,
            message="Approval request approved.",
            request=updated,
            details={"reviewer_id": reviewer, "decision": decision.decision.value},
        )
        self._trace_event(
            connection,
            updated,
            event_type=TraceEventType.APPROVAL_REQUEST_APPROVED,
            message="Approval request approved.",
            attributes={"reviewer_id": reviewer},
        )
        return updated, decision

    def reject_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        reviewer_id: str,
        reason: str,
    ) -> tuple[ApprovalRequest, ApprovalDecision]:
        """Record human rejection without executing the tool."""
        reviewer = validate_reviewer_id(reviewer_id)
        if self.settings.require_reviewer_reason_for_rejection and not reason:
            msg = "rejection reason is required"
            raise ApprovalInvalidStateError(msg)
        request = self.get_request(connection, approval_request_id)
        self._require_pending(request)
        self.validate_request_fingerprint(request)
        decided_at = utc_now()
        decision = ApprovalDecision(
            approval_decision_id=generate_approval_decision_id(),
            approval_request_id=request.approval_request_id,
            decision=ApprovalDecisionType.REJECT,
            reviewer_id=reviewer,
            reason=reason,
            request_fingerprint=request.request_fingerprint,
            decided_at=decided_at,
            metadata={"identity_notice": "Locally asserted reviewer identity."},
        )
        updated = self.repository.reject_request(
            connection,
            request.approval_request_id,
            decided_at=decided_at,
        )
        self.repository.create_decision(connection, decision)
        self._audit(
            connection,
            event_type=AuditEventType.APPROVAL_REJECTED,
            severity=Severity.WARNING,
            message="Approval request rejected.",
            request=updated,
            details={"reviewer_id": reviewer, "decision": decision.decision.value},
        )
        self._trace_event(
            connection,
            updated,
            event_type=TraceEventType.APPROVAL_REQUEST_REJECTED,
            message="Approval request rejected.",
            attributes={"reviewer_id": reviewer},
        )
        return updated, decision

    def cancel_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        reviewer_id: str,
        reason: str,
    ) -> ApprovalRequest:
        """Cancel a pending or approved request without execution."""
        reviewer = validate_reviewer_id(reviewer_id)
        if not reason:
            msg = "cancellation reason is required"
            raise ApprovalInvalidStateError(msg)
        request = self.get_request(connection, approval_request_id)
        if request.status is ApprovalStatus.APPROVED and not self.settings.allow_cancel_approved:
            msg = "approved requests cannot be cancelled by configuration"
            raise ApprovalInvalidStateError(msg)
        if request.status not in {ApprovalStatus.PENDING, ApprovalStatus.APPROVED}:
            msg = f"approval request cannot be cancelled from {request.status.value}"
            raise ApprovalInvalidStateError(msg)
        updated = self.repository.cancel_request(
            connection,
            request.approval_request_id,
            cancelled_at=utc_now(),
        )
        self._audit(
            connection,
            event_type=AuditEventType.APPROVAL_CANCELLED,
            severity=Severity.WARNING,
            message="Approval request cancelled.",
            request=updated,
            details={"reviewer_id": reviewer, "reason": reason},
        )
        self._trace_event(
            connection,
            updated,
            event_type=TraceEventType.APPROVAL_REQUEST_CANCELLED,
            message="Approval request cancelled.",
            attributes={"reviewer_id": reviewer},
        )
        return updated

    def refresh_expiration(
        self,
        connection: sqlite3.Connection,
        request: ApprovalRequest,
    ) -> ApprovalRequest:
        """Persist EXPIRED for pending or approved requests whose TTL elapsed."""
        if request.status not in {ApprovalStatus.PENDING, ApprovalStatus.APPROVED}:
            return request
        now = utc_now()
        if request.expires_at > now:
            return request
        expired = self.repository.expire_request(
            connection,
            request.approval_request_id,
            expired_at=now,
        )
        self._audit(
            connection,
            event_type=AuditEventType.APPROVAL_EXPIRED,
            severity=Severity.WARNING,
            message="Approval request expired.",
            request=expired,
            details={"status": expired.status.value},
        )
        self._trace_event(
            connection,
            expired,
            event_type=TraceEventType.APPROVAL_REQUEST_EXPIRED,
            message="Approval request expired.",
        )
        return expired

    def validate_request_fingerprint(self, request: ApprovalRequest) -> None:
        """Recompute and compare the immutable request fingerprint."""
        resolved_relative_path = _string_or_none(
            request.resource_summary.get("resolved_relative_path")
        )
        fingerprint = compute_approval_fingerprint(
            ApprovalFingerprintInput(
                agent_id=request.agent_id,
                tool_name=request.tool_name,
                tool_version=request.tool_version,
                normalized_arguments=request.sanitized_arguments,
                original_tool_call_id=request.original_tool_call_id,
                policy_decision_id=request.policy_decision_id,
                risk_level=request.risk_level,
                resolved_relative_path=resolved_relative_path,
            )
        )
        if fingerprint != request.request_fingerprint:
            msg = "Approval request fingerprint mismatch"
            raise ApprovalIntegrityError(msg)

    def _require_pending(self, request: ApprovalRequest) -> None:
        if request.status is ApprovalStatus.EXPIRED:
            msg = f"approval request expired: {request.approval_request_id}"
            raise ApprovalExpiredError(msg)
        if request.status is not ApprovalStatus.PENDING:
            msg = f"approval request must be PENDING, got {request.status.value}"
            raise ApprovalInvalidStateError(msg)

    def _audit(
        self,
        connection: sqlite3.Connection,
        *,
        event_type: AuditEventType,
        severity: Severity,
        message: str,
        request: ApprovalRequest,
        details: JsonObject,
    ) -> None:
        self.run_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=severity,
            message=message,
            details={
                "approval_request_id": request.approval_request_id,
                "original_run_id": request.original_run_id,
                "tool_call_id": request.original_tool_call_id,
                "tool_name": request.tool_name,
                **details,
            },
        )

    def _trace_event(
        self,
        connection: sqlite3.Connection,
        request: ApprovalRequest,
        *,
        event_type: TraceEventType,
        message: str,
        attributes: JsonObject | None = None,
    ) -> None:
        if self.trace_recorder is None:
            return
        try:
            self.trace_recorder.record_event(
                connection,
                trace_id=request.original_trace_id,
                span_id=None,
                event_type=event_type,
                severity=Severity.INFO,
                component="approval_service",
                message=message,
                attributes={
                    "approval_request_id": request.approval_request_id,
                    "status": request.status.value,
                    **(attributes or {}),
                },
            )
        except TraceError:
            return


def validate_reviewer_id(value: str) -> str:
    """Validate a locally asserted reviewer/operator identity."""
    try:
        return validate_safe_identifier(value.strip().lower(), field_name="reviewer_id")
    except ValueError as exc:
        msg = (
            "reviewer_id must use lowercase letters, digits, dots, underscores, colons, "
            "or hyphens"
        )
        raise ReviewerIdentityError(msg) from exc


def _action_summary(definition: ToolDefinition, decision: PolicyDecision) -> str:
    resolved_path = _string_or_none(decision.context_summary.get("resolved_relative_path"))
    if resolved_path is not None:
        return f"{definition.tool_name} {resolved_path}"
    return f"{definition.tool_name} request requiring human approval"


def _resource_summary(context_summary: JsonObject) -> JsonObject:
    return {
        "resolved_relative_path": _string_or_none(context_summary.get("resolved_relative_path")),
        "requested_bytes": _int_or_none(context_summary.get("requested_bytes")),
        "requested_matches": _int_or_none(context_summary.get("requested_matches")),
        "argument_keys": context_summary.get("argument_keys", []),
    }


def _string_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) else None


def _resolve_limit(limit: int | None, default: int, maximum: int) -> int:
    safe_limit = default if limit is None else limit
    if safe_limit < 1:
        msg = "approval list limit must be at least 1"
        raise ValueError(msg)
    if safe_limit > maximum:
        msg = f"approval list limit must not exceed {maximum}"
        raise ValueError(msg)
    return safe_limit
