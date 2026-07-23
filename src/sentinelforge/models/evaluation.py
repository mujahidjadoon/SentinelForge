"""Deterministic task evaluation models."""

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
from sentinelforge.models.enums import EvaluationStatus
from sentinelforge.models.json import ensure_json_compatible


class TaskEvaluation(SentinelBaseModel):
    """Result of deterministic Phase 1 task-output evaluation."""

    run_id: str
    task_id: str
    passed: bool | None
    status: EvaluationStatus
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str
    expected_output: JsonObject | None
    actual_output: JsonObject
    evaluated_at: datetime

    @field_validator("evaluated_at", mode="before")
    @classmethod
    def validate_evaluated_at(cls, value: object) -> datetime:
        """Require UTC-aware evaluation timestamps."""
        return parse_utc_datetime(value, field_name="evaluated_at")

    @field_validator("run_id", "task_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe identifiers used in evaluation records."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("expected_output")
    @classmethod
    def validate_expected_json(cls, value: JsonObject | None) -> JsonObject | None:
        """Require expected output to be JSON-compatible when supplied."""
        ensure_json_compatible(value, field_name="expected_output")
        return value

    @field_validator("actual_output")
    @classmethod
    def validate_actual_json(cls, value: JsonObject) -> JsonObject:
        """Require actual output to be JSON-compatible."""
        ensure_json_compatible(value, field_name="actual_output")
        return value

    @model_validator(mode="after")
    def validate_status_consistency(self) -> Self:
        """Keep pass and score fields aligned with the evaluation status."""
        if self.status is EvaluationStatus.PASS:
            if self.passed is not True or self.score != 1.0:
                msg = "PASS evaluations must have passed=True and score=1.0"
                raise ValueError(msg)
        elif self.status is EvaluationStatus.FAIL:
            if self.passed is not False or self.score != 0.0:
                msg = "FAIL evaluations must have passed=False and score=0.0"
                raise ValueError(msg)
        elif self.passed is not None or self.score is not None:
            msg = "NOT_EVALUATED evaluations must have passed=None and score=None"
            raise ValueError(msg)
        return self
