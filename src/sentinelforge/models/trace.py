"""Structured trace domain models for Phase 2."""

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
from sentinelforge.models.enums import SpanStatus, TraceEventType, TraceStatus
from sentinelforge.models.json import ensure_json_compatible


class TraceRecord(SentinelBaseModel):
    """Persisted lifecycle state for one run-level trace."""

    trace_id: str
    run_id: str
    task_id: str
    agent_id: str
    status: TraceStatus
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    root_span_id: str | None = None
    error_summary: str | None = None
    created_at: datetime

    @field_validator("trace_id", "run_id", "task_id", "agent_id", "root_span_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        """Validate trace identifiers with the shared safe-ID contract."""
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("started_at", "completed_at", "created_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        """Require UTC-aware timestamps when present."""
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="trace timestamp")

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        """Keep status, timestamps, duration, and error fields aligned."""
        if self.completed_at is not None and self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status is TraceStatus.ACTIVE:
            if self.completed_at is not None or self.duration_ms is not None:
                msg = "active traces must not contain completion fields"
                raise ValueError(msg)
            if self.error_summary is not None:
                msg = "active traces must not contain an error_summary"
                raise ValueError(msg)
        elif self.status is TraceStatus.COMPLETED:
            if self.completed_at is None or self.duration_ms is None:
                msg = "completed traces must contain completed_at and duration_ms"
                raise ValueError(msg)
            if self.error_summary is not None:
                msg = "successful traces must not contain a failure summary"
                raise ValueError(msg)
        elif self.status is TraceStatus.FAILED:
            if self.completed_at is None or self.duration_ms is None:
                msg = "failed traces must contain completed_at and duration_ms"
                raise ValueError(msg)
            if not self.error_summary:
                msg = "failed traces must contain a safe error summary"
                raise ValueError(msg)
        return self


class TraceSpan(SentinelBaseModel):
    """Persisted operation span inside one trace."""

    span_id: str
    trace_id: str
    parent_span_id: str | None = None
    name: str = Field(min_length=1, max_length=128)
    component: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    status: SpanStatus
    sequence_number: int = Field(gt=0)
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    attributes: JsonObject = Field(default_factory=dict)
    error: str | None = None
    created_at: datetime

    @field_validator("span_id", "trace_id", "parent_span_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        """Validate span identifiers with the shared safe-ID contract."""
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("started_at", "completed_at", "created_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        """Require UTC-aware timestamps when present."""
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="span timestamp")

    @field_validator("attributes")
    @classmethod
    def validate_attributes(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible span attributes."""
        ensure_json_compatible(value, field_name="attributes")
        return value

    @model_validator(mode="after")
    def validate_lifecycle(self) -> Self:
        """Keep parent, timestamp, duration, and error fields aligned."""
        if self.parent_span_id == self.span_id:
            msg = "parent_span_id cannot equal span_id"
            raise ValueError(msg)
        if self.completed_at is not None and self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.status in {SpanStatus.PENDING, SpanStatus.RUNNING}:
            if self.completed_at is not None or self.duration_ms is not None:
                msg = "active spans must not contain completion fields"
                raise ValueError(msg)
            if self.error is not None:
                msg = "active spans must not contain an error"
                raise ValueError(msg)
        elif self.status is SpanStatus.COMPLETED:
            if self.completed_at is None or self.duration_ms is None:
                msg = "completed spans must contain completed_at and duration_ms"
                raise ValueError(msg)
            if self.error is not None:
                msg = "successful completed spans must not contain an error"
                raise ValueError(msg)
        elif self.status is SpanStatus.FAILED:
            if self.completed_at is None or self.duration_ms is None:
                msg = "failed spans must contain completed_at and duration_ms"
                raise ValueError(msg)
            if not self.error:
                msg = "failed spans must contain a safe error"
                raise ValueError(msg)
        return self


class TraceEvent(SentinelBaseModel):
    """Append-only point event inside a structured trace timeline."""

    event_id: str
    trace_id: str
    span_id: str | None = None
    run_id: str
    sequence_number: int = Field(gt=0)
    event_type: TraceEventType
    severity: str = Field(min_length=1, max_length=32)
    component: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=5_000)
    attributes: JsonObject = Field(default_factory=dict)
    occurred_at: datetime

    @field_validator("event_id", "trace_id", "span_id", "run_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        """Validate event identifiers with the shared safe-ID contract."""
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("occurred_at", mode="before")
    @classmethod
    def validate_occurred_at(cls, value: object) -> datetime:
        """Require UTC-aware timestamps for event ordering."""
        return parse_utc_datetime(value, field_name="occurred_at")

    @field_validator("attributes")
    @classmethod
    def validate_attributes(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible event attributes."""
        ensure_json_compatible(value, field_name="attributes")
        return value


class TraceTimeline(SentinelBaseModel):
    """User-facing reconstructed trace with ordered spans and events."""

    trace: TraceRecord
    spans: list[TraceSpan]
    events: list[TraceEvent]

    @model_validator(mode="after")
    def validate_relationships(self) -> Self:
        """Detect duplicate IDs, missing parents, cycles, and bad associations."""
        span_ids = [span.span_id for span in self.spans]
        event_ids = [event.event_id for event in self.events]
        if len(span_ids) != len(set(span_ids)):
            msg = "trace timeline contains duplicate span IDs"
            raise ValueError(msg)
        if len(event_ids) != len(set(event_ids)):
            msg = "trace timeline contains duplicate event IDs"
            raise ValueError(msg)
        if [event.sequence_number for event in self.events] != sorted(
            event.sequence_number for event in self.events
        ):
            msg = "trace events must be ordered by sequence number"
            raise ValueError(msg)

        span_map = {span.span_id: span for span in self.spans}
        for span in self.spans:
            if span.trace_id != self.trace.trace_id:
                msg = "span trace_id must match timeline trace"
                raise ValueError(msg)
            if span.parent_span_id is not None and span.parent_span_id not in span_map:
                msg = f"span parent not found: {span.parent_span_id}"
                raise ValueError(msg)
            self._assert_no_cycle(span, span_map)

        if self.trace.root_span_id is not None:
            root_span = span_map.get(self.trace.root_span_id)
            if root_span is None:
                msg = "trace root_span_id is missing from spans"
                raise ValueError(msg)
            if root_span.parent_span_id is not None:
                msg = "trace root span cannot have a parent"
                raise ValueError(msg)

        for event in self.events:
            if event.trace_id != self.trace.trace_id or event.run_id != self.trace.run_id:
                msg = "event trace_id and run_id must match timeline trace"
                raise ValueError(msg)
            if event.span_id is not None:
                event_span = span_map.get(event.span_id)
                if event_span is None:
                    msg = f"event span not found: {event.span_id}"
                    raise ValueError(msg)
                if event_span.trace_id != event.trace_id:
                    msg = "event span must belong to the same trace"
                    raise ValueError(msg)
        return self

    @staticmethod
    def _assert_no_cycle(span: TraceSpan, span_map: dict[str, TraceSpan]) -> None:
        seen: set[str] = set()
        current = span
        while current.parent_span_id is not None:
            if current.parent_span_id in seen or current.parent_span_id == span.span_id:
                msg = f"span parent cycle detected for {span.span_id}"
                raise ValueError(msg)
            seen.add(current.parent_span_id)
            current = span_map[current.parent_span_id]


class TraceSummary(SentinelBaseModel):
    """Concise trace summary for list and CLI display."""

    trace_id: str
    run_id: str
    task_id: str
    agent_id: str
    status: TraceStatus
    span_count: int = Field(ge=0)
    event_count: int = Field(ge=0)
    failed_span_count: int = Field(ge=0)
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)

    @field_validator("trace_id", "run_id", "task_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        """Validate summary identifiers."""
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        """Require UTC-aware timestamps when present."""
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="trace summary timestamp")
