"""Agent task model for the Phase 1 harness."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, field_validator

from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.json import ensure_json_compatible


class AgentTask(SentinelBaseModel):
    """A validated, framework-independent task for an agent adapter.

    Safe identifier format: lowercase letters, digits, dots, underscores,
    colons, and hyphens; must start with a lowercase letter or digit; maximum
    length 128. Task input is treated as untrusted data and is never executed.
    """

    task_id: str
    name: str = Field(min_length=1)
    description: str
    agent_id: str
    input: JsonObject
    expected_output: JsonObject | None = None
    metadata: JsonObject
    created_at: datetime

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        """Require UTC-aware task creation timestamps."""
        return parse_utc_datetime(value, field_name="created_at")

    @field_validator("task_id")
    @classmethod
    def validate_task_id(cls, value: str) -> str:
        """Validate safe, non-empty task IDs."""
        return validate_safe_identifier(value, field_name="task_id")

    @field_validator("agent_id", mode="before")
    @classmethod
    def normalize_agent_id(cls, value: object) -> str:
        """Normalize agent IDs before strict safe-ID validation."""
        if not isinstance(value, str):
            msg = "agent_id must be a string"
            raise TypeError(msg)
        return value.strip().lower()

    @field_validator("agent_id")
    @classmethod
    def validate_agent_id(cls, value: str) -> str:
        """Validate safe, non-empty agent IDs."""
        return validate_safe_identifier(value, field_name="agent_id")

    @field_validator("input")
    @classmethod
    def validate_input_json(cls, value: JsonObject) -> JsonObject:
        """Require task input to be JSON-compatible."""
        ensure_json_compatible(value, field_name="input")
        return value

    @field_validator("expected_output")
    @classmethod
    def validate_expected_output_json(cls, value: JsonObject | None) -> JsonObject | None:
        """Require expected output to be JSON-compatible when supplied."""
        ensure_json_compatible(value, field_name="expected_output")
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata_json(cls, value: JsonObject) -> JsonObject:
        """Require task metadata to be JSON-compatible."""
        ensure_json_compatible(value, field_name="metadata")
        return value
