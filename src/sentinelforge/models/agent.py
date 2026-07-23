"""Agent execution result model."""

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
from sentinelforge.models.enums import AgentExecutionStatus
from sentinelforge.models.json import ensure_json_compatible


class AgentResult(SentinelBaseModel):
    """Standard result returned by every Phase 1 agent adapter."""

    run_id: str
    task_id: str
    agent_id: str
    status: AgentExecutionStatus
    output: JsonObject
    evidence: JsonObject
    error: str | None
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        """Require UTC-aware result timestamps."""
        return parse_utc_datetime(value, field_name="result timestamp")

    @field_validator("run_id", "task_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe identifiers used in result records."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("output")
    @classmethod
    def validate_output_json(cls, value: JsonObject) -> JsonObject:
        """Require output to be JSON-compatible."""
        ensure_json_compatible(value, field_name="output")
        return value

    @field_validator("evidence")
    @classmethod
    def validate_evidence_json(cls, value: JsonObject) -> JsonObject:
        """Require evidence to be JSON-compatible."""
        ensure_json_compatible(value, field_name="evidence")
        return value

    @model_validator(mode="after")
    def validate_result_consistency(self) -> Self:
        """Ensure timestamp and error fields match execution status."""
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status is AgentExecutionStatus.SUCCESS and self.error is not None:
            msg = "successful results must not contain an error"
            raise ValueError(msg)
        if self.status is AgentExecutionStatus.FAILURE and not self.error:
            msg = "failed results must contain a clear error"
            raise ValueError(msg)
        return self
