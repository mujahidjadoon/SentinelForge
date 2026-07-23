"""Strict domain models for the Phase 5 human approval gate."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from sentinelforge.approvals.fingerprint import is_valid_fingerprint
from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.enums import (
    ApprovalDecisionType,
    ApprovalExecutionStatus,
    ApprovalStatus,
    PolicyDecisionType,
    ToolRiskLevel,
)
from sentinelforge.models.json import ensure_json_compatible


def _validate_tool_name(value: str) -> str:
    normalized = value.strip().lower()
    if "." not in normalized:
        msg = "tool_name must use namespace-style identifiers such as file.read"
        raise ValueError(msg)
    return validate_safe_identifier(normalized, field_name="tool_name")


class ApprovalRequest(SentinelBaseModel):
    """Durable request created from one policy REQUIRE_APPROVAL decision."""

    approval_request_id: str
    original_run_id: str
    original_trace_id: str
    original_tool_call_id: str
    policy_decision_id: str
    agent_id: str
    tool_name: str
    tool_version: str
    risk_level: ToolRiskLevel
    status: ApprovalStatus
    request_fingerprint: str
    action_summary: str = Field(min_length=1, max_length=1_000)
    sanitized_arguments: JsonObject
    resource_summary: JsonObject
    policy_set_id: str
    policy_set_version: str
    policy_content_hash: str
    winning_rule_id: str | None = None
    reason: str = Field(min_length=1, max_length=1_000)
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    consumed_at: datetime | None = None
    created_by_component: str = Field(min_length=1, max_length=80)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator(
        "approval_request_id",
        "original_run_id",
        "original_trace_id",
        "original_tool_call_id",
        "policy_decision_id",
        "agent_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("policy_set_id", "winning_rule_id")
    @classmethod
    def validate_optional_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool(cls, value: str) -> str:
        return _validate_tool_name(value)

    @field_validator("request_fingerprint")
    @classmethod
    def validate_fingerprint(cls, value: str) -> str:
        if not is_valid_fingerprint(value):
            msg = "request_fingerprint must use sha256:<64 lowercase hex>"
            raise ValueError(msg)
        return value

    @field_validator("sanitized_arguments", "resource_summary", "metadata")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value

    @field_validator("created_at", "expires_at", "decided_at", "consumed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="approval timestamp")

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        if self.expires_at <= self.created_at:
            msg = "expires_at must be after created_at"
            raise ValueError(msg)
        if self.status is ApprovalStatus.PENDING:
            if self.decided_at is not None or self.consumed_at is not None:
                msg = "pending approval requests cannot have decision or consumption timestamps"
                raise ValueError(msg)
        if self.status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
            if self.decided_at is None:
                msg = f"{self.status.value.lower()} approval requests require decided_at"
                raise ValueError(msg)
        if self.status in {ApprovalStatus.CONSUMED, ApprovalStatus.EXECUTION_FAILED}:
            if self.decided_at is None or self.consumed_at is None:
                msg = f"{self.status.value.lower()} approval requests require lifecycle timestamps"
                raise ValueError(msg)
        if self.decided_at is not None and self.decided_at < self.created_at:
            msg = "decided_at must not precede created_at"
            raise ValueError(msg)
        if self.consumed_at is not None:
            baseline = self.decided_at or self.created_at
            if self.consumed_at < baseline:
                msg = "consumed_at must not precede approval decision"
                raise ValueError(msg)
        return self


class ApprovalDecision(SentinelBaseModel):
    """Immutable local human decision for one approval request."""

    approval_decision_id: str
    approval_request_id: str
    decision: ApprovalDecisionType
    reviewer_id: str
    reason: str | None = Field(default=None, max_length=1_000)
    request_fingerprint: str
    decided_at: datetime
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("approval_decision_id", "approval_request_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("reviewer_id")
    @classmethod
    def validate_reviewer_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="reviewer_id")

    @field_validator("request_fingerprint")
    @classmethod
    def validate_fingerprint(cls, value: str) -> str:
        if not is_valid_fingerprint(value):
            msg = "request_fingerprint must use sha256:<64 lowercase hex>"
            raise ValueError(msg)
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="metadata")
        return value

    @field_validator("decided_at", mode="before")
    @classmethod
    def validate_decided_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="decided_at")

    @model_validator(mode="after")
    def validate_reason(self) -> Self:
        if self.decision is ApprovalDecisionType.REJECT and not self.reason:
            msg = "rejection decisions require a reason"
            raise ValueError(msg)
        return self


class ApprovalReviewView(SentinelBaseModel):
    """Sanitized user-facing approval review details."""

    approval_request_id: str
    status: ApprovalStatus
    tool_name: str
    tool_version: str
    risk_level: ToolRiskLevel
    agent_id: str
    action_summary: str
    sanitized_arguments: JsonObject
    resource_summary: JsonObject
    policy_reason: str
    winning_rule_id: str | None
    created_at: datetime
    expires_at: datetime
    request_fingerprint: str

    @classmethod
    def from_request(cls, request: ApprovalRequest) -> Self:
        """Build a review view from a persisted request."""
        return cls(
            approval_request_id=request.approval_request_id,
            status=request.status,
            tool_name=request.tool_name,
            tool_version=request.tool_version,
            risk_level=request.risk_level,
            agent_id=request.agent_id,
            action_summary=request.action_summary,
            sanitized_arguments=request.sanitized_arguments,
            resource_summary=request.resource_summary,
            policy_reason=request.reason,
            winning_rule_id=request.winning_rule_id,
            created_at=request.created_at,
            expires_at=request.expires_at,
            request_fingerprint=request.request_fingerprint,
        )


class ApprovalResumeRequest(SentinelBaseModel):
    """Operator request to resume an approved action without replacement args."""

    approval_request_id: str
    reviewer_or_operator_id: str
    requested_at: datetime

    @field_validator("approval_request_id")
    @classmethod
    def validate_request_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="approval_request_id")

    @field_validator("reviewer_or_operator_id")
    @classmethod
    def validate_operator_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="operator_id")

    @field_validator("requested_at", mode="before")
    @classmethod
    def validate_requested_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="requested_at")


class ApprovalExecutionRecord(SentinelBaseModel):
    """Persisted linkage for one controlled resumed approval execution."""

    approval_execution_id: str
    approval_request_id: str
    approval_decision_id: str
    original_run_id: str
    resumed_run_id: str | None = None
    original_tool_call_id: str
    resumed_tool_call_id: str | None = None
    resumed_trace_id: str | None = None
    status: ApprovalExecutionStatus
    current_policy_decision_id: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    error: str | None = Field(default=None, max_length=1_000)
    created_at: datetime

    @field_validator(
        "approval_execution_id",
        "approval_request_id",
        "approval_decision_id",
        "original_run_id",
        "resumed_run_id",
        "original_tool_call_id",
        "resumed_tool_call_id",
        "resumed_trace_id",
        "current_policy_decision_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("started_at", "completed_at", "created_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="approval execution timestamp")

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        if self.completed_at is not None and self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status is ApprovalExecutionStatus.EXECUTING:
            if self.completed_at is not None or self.duration_ms is not None:
                msg = "executing approval records cannot have completion data"
                raise ValueError(msg)
        if self.status in {
            ApprovalExecutionStatus.SUCCEEDED,
            ApprovalExecutionStatus.FAILED,
            ApprovalExecutionStatus.BLOCKED,
        }:
            if self.completed_at is None or self.duration_ms is None:
                msg = "final approval execution records require completion data"
                raise ValueError(msg)
        if self.status in {ApprovalExecutionStatus.FAILED, ApprovalExecutionStatus.BLOCKED}:
            if not self.error:
                msg = "failed or blocked approval executions require a safe error"
                raise ValueError(msg)
        return self


class ApprovalSummary(SentinelBaseModel):
    """Compact approval list row."""

    approval_request_id: str
    status: ApprovalStatus
    tool_name: str
    risk_level: ToolRiskLevel
    agent_id: str
    created_at: datetime
    expires_at: datetime
    reviewer_id: str | None = None
    decision: ApprovalDecisionType | None = None
    resumed_run_id: str | None = None
    execution_status: ApprovalExecutionStatus | None = None

    @field_validator("approval_request_id", "agent_id", "resumed_run_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool(cls, value: str) -> str:
        return _validate_tool_name(value)

    @field_validator("created_at", "expires_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="approval summary timestamp")


class ApprovedExecutionContext(SentinelBaseModel):
    """Internal proof carried only by the controlled resume coordinator."""

    approval_request_id: str
    approval_decision_id: str
    request_fingerprint: str
    original_policy_decision_id: str
    original_decision: PolicyDecisionType
    operator_id: str

    @field_validator(
        "approval_request_id",
        "approval_decision_id",
        "original_policy_decision_id",
        "operator_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("request_fingerprint")
    @classmethod
    def validate_fingerprint(cls, value: str) -> str:
        if not is_valid_fingerprint(value):
            msg = "request_fingerprint must use sha256:<64 lowercase hex>"
            raise ValueError(msg)
        return value


class ApprovalResumeResult(SentinelBaseModel):
    """Structured result returned by a controlled approval resume."""

    approval_request_id: str
    approval_status: ApprovalStatus
    execution_status: ApprovalExecutionStatus
    original_run_id: str
    resumed_run_id: str
    original_tool_call_id: str
    resumed_tool_call_id: str
    resumed_trace_id: str
    current_policy_decision_id: str | None = None
    current_policy_decision: PolicyDecisionType | None = None
    tool_status: str
    tool_output: JsonObject
    tool_evidence: JsonObject
    error: str | None = None

    @field_validator(
        "approval_request_id",
        "original_run_id",
        "resumed_run_id",
        "original_tool_call_id",
        "resumed_tool_call_id",
        "resumed_trace_id",
        "current_policy_decision_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_output", "tool_evidence")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value
