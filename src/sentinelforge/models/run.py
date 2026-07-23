"""Run lifecycle models for the Phase 1 harness."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.enums import AgentExecutionStatus, EvaluationStatus, RunStatus
from sentinelforge.models.json import ensure_json_compatible


class RunRecord(SentinelBaseModel):
    """Persisted lifecycle state for one agent-harness run."""

    run_id: str
    task_id: str
    agent_id: str
    status: RunStatus
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    failure_reason: str | None = None

    @field_validator("created_at", "started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        """Require UTC-aware timestamps when present."""
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="run timestamp")

    @field_validator("run_id", "task_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe identifiers used in run records."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        """Ensure the persisted run timeline is chronologically sensible."""
        if self.started_at is not None and self.started_at < self.created_at:
            msg = "started_at must not precede created_at"
            raise ValueError(msg)
        if self.completed_at is not None:
            baseline = self.started_at or self.created_at
            if self.completed_at < baseline:
                msg = "completed_at must not precede run start"
                raise ValueError(msg)
        if self.status is RunStatus.FAILED and not self.failure_reason:
            msg = "failed runs must contain a failure_reason"
            raise ValueError(msg)
        return self


class RunSummary(SentinelBaseModel):
    """User-facing summary that separates lifecycle, execution, and evaluation."""

    run_id: str
    task_id: str
    agent_id: str
    run_status: RunStatus
    execution_status: AgentExecutionStatus
    evaluation_status: EvaluationStatus
    evaluation_score: float | None = Field(default=None, ge=0.0, le=1.0)
    passed: bool | None
    output: JsonObject
    evidence: JsonObject
    error: str | None
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        """Require UTC-aware summary timestamps."""
        return parse_utc_datetime(value, field_name="summary timestamp")

    @field_validator("run_id", "task_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe identifiers used in summaries."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("output")
    @classmethod
    def validate_output_json(cls, value: JsonObject) -> JsonObject:
        """Require summary output to be JSON-compatible."""
        ensure_json_compatible(value, field_name="output")
        return value

    @field_validator("evidence")
    @classmethod
    def validate_evidence_json(cls, value: JsonObject) -> JsonObject:
        """Require summary evidence to be JSON-compatible."""
        ensure_json_compatible(value, field_name="evidence")
        return value
