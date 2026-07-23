"""Strict domain models for the controlled Tool Gateway."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.enums import EvidenceType, ToolExecutionStatus, ToolRiskLevel
from sentinelforge.models.json import ensure_json_compatible


def validate_tool_name(value: str) -> str:
    """Validate stable namespace-style tool names."""
    normalized = value.strip().lower()
    if "." not in normalized:
        msg = "tool_name must use namespace-style identifiers such as file.read"
        raise ValueError(msg)
    return validate_safe_identifier(normalized, field_name="tool_name")


class ToolArgumentModel(BaseModel):
    """Base class for strict built-in tool argument schemas."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CalculatorArguments(ToolArgumentModel):
    """Arguments for `calculator.execute`."""

    expression: str = Field(min_length=1, max_length=2_000)

    @field_validator("expression")
    @classmethod
    def validate_expression_text(cls, value: str) -> str:
        """Reject null bytes and multiline expressions before AST validation."""
        if "\x00" in value:
            msg = "expression must not contain null bytes"
            raise ValueError(msg)
        if "\n" in value or "\r" in value:
            msg = "expression must be a single line"
            raise ValueError(msg)
        return value.strip()


class FileReadArguments(ToolArgumentModel):
    """Arguments for `file.read`."""

    path: str = Field(min_length=1, max_length=1_000)
    encoding: str = Field(default="utf-8", min_length=1, max_length=40)
    max_bytes: int | None = Field(default=None, ge=1, le=10_485_760)

    @field_validator("path")
    @classmethod
    def validate_path_text(cls, value: str) -> str:
        """Reject null bytes while leaving filesystem authorization to the gateway."""
        normalized = value.strip()
        if "\x00" in normalized:
            msg = "path must not contain null bytes"
            raise ValueError(msg)
        return normalized

    @field_validator("encoding")
    @classmethod
    def normalize_encoding(cls, value: str) -> str:
        """Normalize encoding names for allowlist checks."""
        normalized = value.strip().lower()
        if "\x00" in normalized:
            msg = "encoding must not contain null bytes"
            raise ValueError(msg)
        return normalized


class DocumentSearchArguments(ToolArgumentModel):
    """Arguments for `local_document.search`."""

    path: str = Field(min_length=1, max_length=1_000)
    query: str = Field(min_length=1, max_length=5_000)
    case_sensitive: bool = False
    max_matches: int = Field(default=10, ge=1, le=1_000)

    @field_validator("path")
    @classmethod
    def validate_path_text(cls, value: str) -> str:
        """Reject null bytes while leaving filesystem authorization to the gateway."""
        return FileReadArguments.validate_path_text(value)

    @field_validator("query")
    @classmethod
    def validate_query_text(cls, value: str) -> str:
        """Reject empty or null-byte queries."""
        normalized = value.strip()
        if not normalized:
            msg = "query must not be empty"
            raise ValueError(msg)
        if "\x00" in normalized:
            msg = "query must not contain null bytes"
            raise ValueError(msg)
        return normalized


class ToolDefinition(SentinelBaseModel):
    """Registered metadata for one controlled tool."""

    tool_name: str
    display_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    version: str = Field(min_length=1)
    risk_level: ToolRiskLevel
    argument_schema_name: str = Field(min_length=1)
    enabled: bool
    deterministic: bool
    read_only: bool
    requires_network: bool
    requires_approval: bool
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("tool_name")
    @classmethod
    def validate_tool_name(cls, value: str) -> str:
        """Validate stable namespace-style tool names."""
        return validate_tool_name(value)

    @field_validator("metadata")
    @classmethod
    def validate_metadata_json(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible metadata."""
        ensure_json_compatible(value, field_name="metadata")
        return value


class ToolCallRequest(SentinelBaseModel):
    """A request to execute one registered tool through the gateway."""

    tool_call_id: str
    run_id: str
    trace_id: str
    agent_id: str
    tool_name: str
    arguments: JsonObject
    requested_at: datetime

    @field_validator("tool_call_id", "run_id", "trace_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe IDs."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool_name(cls, value: str) -> str:
        """Validate requested tool names without treating them as code."""
        return validate_tool_name(value)

    @field_validator("arguments")
    @classmethod
    def validate_arguments_json(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible request arguments."""
        ensure_json_compatible(value, field_name="arguments")
        return value

    @field_validator("requested_at", mode="before")
    @classmethod
    def validate_requested_at(cls, value: object) -> datetime:
        """Require UTC-aware request timestamps."""
        return parse_utc_datetime(value, field_name="requested_at")


class ToolEvidence(SentinelBaseModel):
    """Compact local evidence reference produced by a tool call."""

    evidence_id: str
    evidence_type: EvidenceType
    source: str
    reference: JsonObject
    content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)
    created_at: datetime

    @field_validator("evidence_id")
    @classmethod
    def validate_evidence_id(cls, value: str) -> str:
        """Validate safe evidence IDs."""
        return validate_safe_identifier(value, field_name="evidence_id")

    @field_validator("source")
    @classmethod
    def validate_source_tool(cls, value: str) -> str:
        """Validate evidence source tool names."""
        return validate_tool_name(value)

    @field_validator("reference", "metadata")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        """Require JSON-compatible evidence JSON fields."""
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        """Require UTC-aware evidence timestamps."""
        return parse_utc_datetime(value, field_name="created_at")


class ToolCallResult(SentinelBaseModel):
    """Final standardized result for one tool call."""

    tool_call_id: str
    run_id: str
    trace_id: str
    agent_id: str
    tool_name: str
    status: ToolExecutionStatus
    output: JsonObject
    error: str | None
    evidence: JsonObject
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)

    @field_validator("tool_call_id", "run_id", "trace_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate safe IDs."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool_name(cls, value: str) -> str:
        """Validate result tool names."""
        return validate_tool_name(value)

    @field_validator("output", "evidence")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        """Require JSON-compatible result JSON fields."""
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        """Require UTC-aware result timestamps."""
        return parse_utc_datetime(value, field_name="tool result timestamp")

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        """Keep result status, timestamps, and error fields aligned."""
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status is ToolExecutionStatus.SUCCESS and self.error is not None:
            msg = "successful tool results must not contain an error"
            raise ValueError(msg)
        if self.status is not ToolExecutionStatus.SUCCESS and not self.error:
            msg = "failed or blocked tool results must contain a safe error"
            raise ValueError(msg)
        return self


class ToolExecutionOutput(SentinelBaseModel):
    """Output returned by a built-in tool implementation before gateway wrapping."""

    output: JsonObject
    evidence: list[ToolEvidence] = Field(default_factory=list)

    @field_validator("output")
    @classmethod
    def validate_output_json(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible tool output."""
        ensure_json_compatible(value, field_name="output")
        return value


class ToolExecutionRecord(SentinelBaseModel):
    """Persisted final tool-call record."""

    tool_call_id: str
    run_id: str
    trace_id: str
    span_id: str | None
    agent_id: str
    tool_name: str
    tool_version: str
    status: ToolExecutionStatus
    arguments: JsonObject
    output: JsonObject
    evidence: JsonObject
    error: str | None
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    created_at: datetime

    @field_validator("tool_call_id", "run_id", "trace_id", "span_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        """Validate safe IDs."""
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool_name(cls, value: str) -> str:
        """Validate persisted tool names."""
        return validate_tool_name(value)

    @field_validator("arguments", "output", "evidence")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        """Require JSON-compatible persisted fields."""
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value

    @field_validator("started_at", "completed_at", "created_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        """Require UTC-aware timestamps."""
        return parse_utc_datetime(value, field_name="tool execution timestamp")

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        """Keep persisted status and error fields aligned."""
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status is ToolExecutionStatus.SUCCESS and self.error is not None:
            msg = "successful persisted tool calls must not contain an error"
            raise ValueError(msg)
        if self.status is not ToolExecutionStatus.SUCCESS and not self.error:
            msg = "failed or blocked persisted tool calls must contain a safe error"
            raise ValueError(msg)
        return self


class ToolExecutionSummary(SentinelBaseModel):
    """User-facing compact tool-call summary."""

    tool_call_id: str
    tool_name: str
    status: ToolExecutionStatus
    duration_ms: int = Field(ge=0)
    output: JsonObject
    evidence: JsonObject
    error: str | None

    @field_validator("tool_call_id")
    @classmethod
    def validate_tool_call_id(cls, value: str) -> str:
        """Validate safe tool-call IDs."""
        return validate_safe_identifier(value, field_name="tool_call_id")

    @field_validator("tool_name")
    @classmethod
    def validate_tool_name(cls, value: str) -> str:
        """Validate summary tool names."""
        return validate_tool_name(value)

    @field_validator("output", "evidence")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        """Require JSON-compatible summary fields."""
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        return value
