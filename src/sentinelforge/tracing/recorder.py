"""Focused synchronous structured trace recorder."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from sentinelforge.config.models import TracingSettings
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    RunStatus,
    Severity,
    SpanStatus,
    TraceEventType,
    TraceStatus,
)
from sentinelforge.models.json import JsonObject
from sentinelforge.models.trace import TraceEvent, TraceRecord, TraceSpan, TraceTimeline
from sentinelforge.storage.repositories.trace_repository import TraceRepository
from sentinelforge.tracing.context import TraceSpanContext
from sentinelforge.tracing.identifiers import generate_event_id, generate_span_id, generate_trace_id
from sentinelforge.tracing.sanitizer import SanitizerLimits, TraceSanitizer


class TraceRecorder:
    """Record deterministic local execution traces using an injected repository."""

    def __init__(
        self,
        *,
        repository: TraceRepository | None = None,
        sanitizer: TraceSanitizer | None = None,
        enabled: bool = True,
    ) -> None:
        self.repository = repository or TraceRepository()
        self.sanitizer = sanitizer or TraceSanitizer()
        self.enabled = enabled

    @classmethod
    def from_settings(cls, settings: TracingSettings) -> TraceRecorder | None:
        """Build a recorder when tracing is enabled."""
        if not settings.enabled:
            return None
        return cls(sanitizer=TraceSanitizer(SanitizerLimits.from_settings(settings)))

    def start_trace(
        self,
        connection: sqlite3.Connection,
        *,
        run_id: str,
        task_id: str,
        agent_id: str,
    ) -> TraceRecord:
        """Create an active trace, root run span, and initial lifecycle events."""
        now = utc_now()
        trace = TraceRecord(
            trace_id=generate_trace_id(),
            run_id=run_id,
            task_id=task_id,
            agent_id=agent_id,
            status=TraceStatus.ACTIVE,
            started_at=now,
            created_at=now,
        )
        self.repository.create_trace(connection, trace)
        self.record_event(
            connection,
            trace_id=trace.trace_id,
            span_id=None,
            event_type=TraceEventType.TRACE_STARTED,
            severity=Severity.INFO,
            component="runtime",
            message="Trace started.",
            attributes={"run_id": run_id, "task_id": task_id, "agent_id": agent_id},
        )
        root_span = self.start_span(
            connection,
            trace_id=trace.trace_id,
            parent_span_id=None,
            name="run",
            component="runtime",
            operation="run_task",
            attributes={"run_id": run_id, "task_id": task_id, "agent_id": agent_id},
        )
        self.repository.update_root_span(
            connection,
            trace_id=trace.trace_id,
            root_span_id=root_span.span_id,
        )
        return TraceRecord(**{**trace.model_dump(), "root_span_id": root_span.span_id})

    def start_span(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        parent_span_id: str | None,
        name: str,
        component: str,
        operation: str,
        attributes: JsonObject | None = None,
        start_event_type: TraceEventType | None = None,
    ) -> TraceSpan:
        """Start a span and record its start event."""
        if start_event_type is not None:
            self.record_event(
                connection,
                trace_id=trace_id,
                span_id=parent_span_id,
                event_type=start_event_type,
                severity=Severity.INFO,
                component=component,
                message=f"{name} started.",
                attributes=attributes,
            )
        sequence_number = self.repository.allocate_sequence(connection, trace_id)
        now = utc_now()
        span = TraceSpan(
            span_id=generate_span_id(),
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            name=name,
            component=component,
            operation=operation,
            status=SpanStatus.RUNNING,
            sequence_number=sequence_number,
            started_at=now,
            attributes=self.sanitizer.sanitize_attributes(attributes),
            created_at=now,
        )
        self.repository.create_span(connection, span)
        self._append_event(
            connection,
            trace_id=trace_id,
            span_id=span.span_id,
            sequence_number=sequence_number,
            event_type=TraceEventType.SPAN_STARTED,
            severity=Severity.INFO,
            component=component,
            message=f"Span started: {name}",
            attributes={
                "span_name": name,
                "operation": operation,
                "parent_span_id": parent_span_id,
            },
        )
        return span

    def complete_span(
        self,
        connection: sqlite3.Connection,
        *,
        span_id: str,
        completion_event_type: TraceEventType | None = None,
        attributes: JsonObject | None = None,
        duration_ms: int | None = None,
    ) -> TraceSpan:
        """Complete an active span and record completion events."""
        span = self.repository.get_span(connection, span_id)
        event_type = completion_event_type or TraceEventType.SPAN_COMPLETED
        if event_type is not TraceEventType.SPAN_COMPLETED:
            self.record_event(
                connection,
                trace_id=span.trace_id,
                span_id=span_id,
                event_type=event_type,
                severity=Severity.INFO,
                component=span.component,
                message=f"{span.name} completed.",
                attributes=attributes,
            )
        completed_at = utc_now()
        completed = self.repository.complete_span(
            connection,
            span_id=span_id,
            completed_at=completed_at,
            duration_ms=_duration_ms(span.started_at, completed_at)
            if duration_ms is None
            else duration_ms,
        )
        self.record_event(
            connection,
            trace_id=span.trace_id,
            span_id=span_id,
            event_type=TraceEventType.SPAN_COMPLETED,
            severity=Severity.INFO,
            component=span.component,
            message=f"Span completed: {span.name}",
            attributes={"span_name": span.name, "duration_ms": completed.duration_ms},
        )
        return completed

    def fail_span(
        self,
        connection: sqlite3.Connection,
        *,
        span_id: str,
        error: object,
        failure_event_type: TraceEventType | None = None,
        attributes: JsonObject | None = None,
        duration_ms: int | None = None,
    ) -> TraceSpan:
        """Fail an active span and record safe failure metadata."""
        span = self.repository.get_span(connection, span_id)
        safe_error = self.sanitizer.sanitize_error(error)
        event_type = failure_event_type or TraceEventType.SPAN_FAILED
        if event_type is not TraceEventType.SPAN_FAILED:
            self.record_event(
                connection,
                trace_id=span.trace_id,
                span_id=span_id,
                event_type=event_type,
                severity=Severity.ERROR,
                component=span.component,
                message=f"{span.name} failed.",
                attributes={**(attributes or {}), "error": safe_error},
            )
        self.record_event(
            connection,
            trace_id=span.trace_id,
            span_id=span_id,
            event_type=TraceEventType.EXCEPTION_RECORDED,
            severity=Severity.ERROR,
            component=span.component,
            message="Exception metadata recorded.",
            attributes={"error": safe_error, "error_type": type(error).__name__},
        )
        completed_at = utc_now()
        failed = self.repository.fail_span(
            connection,
            span_id=span_id,
            completed_at=completed_at,
            duration_ms=_duration_ms(span.started_at, completed_at)
            if duration_ms is None
            else duration_ms,
            error=safe_error,
        )
        self.record_event(
            connection,
            trace_id=span.trace_id,
            span_id=span_id,
            event_type=TraceEventType.SPAN_FAILED,
            severity=Severity.ERROR,
            component=span.component,
            message=f"Span failed: {span.name}",
            attributes={"span_name": span.name, "duration_ms": failed.duration_ms},
        )
        return failed

    def record_run_status(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        span_id: str | None,
        status: RunStatus,
    ) -> None:
        """Record a run status transition event."""
        self.record_event(
            connection,
            trace_id=trace_id,
            span_id=span_id,
            event_type=TraceEventType.RUN_STATUS_CHANGED,
            severity=Severity.INFO,
            component="runtime",
            message=f"Run status changed to {status.value}.",
            attributes={"status": status.value},
        )

    def complete_trace(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
    ) -> TraceRecord:
        """Record final trace completion and mark the trace completed."""
        trace = self.repository.get_trace(connection, trace_id)
        completed_at = utc_now()
        self.record_event(
            connection,
            trace_id=trace_id,
            span_id=trace.root_span_id,
            event_type=TraceEventType.TRACE_COMPLETED,
            severity=Severity.INFO,
            component="runtime",
            message="Trace completed.",
            attributes={"trace_status": TraceStatus.COMPLETED.value},
        )
        return self.repository.complete_trace(
            connection,
            trace_id=trace_id,
            completed_at=completed_at,
            duration_ms=_duration_ms(trace.started_at, completed_at),
        )

    def fail_trace(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        error: object,
    ) -> TraceRecord:
        """Record final trace failure and mark the trace failed."""
        trace = self.repository.get_trace(connection, trace_id)
        safe_error = self.sanitizer.sanitize_error(error)
        completed_at = utc_now()
        self.record_event(
            connection,
            trace_id=trace_id,
            span_id=trace.root_span_id,
            event_type=TraceEventType.TRACE_FAILED,
            severity=Severity.ERROR,
            component="runtime",
            message="Trace failed.",
            attributes={"trace_status": TraceStatus.FAILED.value, "error": safe_error},
        )
        return self.repository.fail_trace(
            connection,
            trace_id=trace_id,
            completed_at=completed_at,
            duration_ms=_duration_ms(trace.started_at, completed_at),
            error_summary=safe_error,
        )

    def record_event(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        span_id: str | None,
        event_type: TraceEventType,
        severity: Severity,
        component: str,
        message: str,
        attributes: JsonObject | None = None,
    ) -> TraceEvent:
        """Append a sanitized event with the next per-trace sequence number."""
        sequence_number = self.repository.allocate_sequence(connection, trace_id)
        return self._append_event(
            connection,
            trace_id=trace_id,
            span_id=span_id,
            sequence_number=sequence_number,
            event_type=event_type,
            severity=severity,
            component=component,
            message=message,
            attributes=attributes,
        )

    def span(
        self,
        *,
        connection: sqlite3.Connection,
        trace_id: str,
        parent_span_id: str | None,
        name: str,
        component: str,
        operation: str,
        attributes: JsonObject | None = None,
        start_event_type: TraceEventType | None = None,
        completion_event_type: TraceEventType | None = None,
        failure_event_type: TraceEventType | None = None,
    ) -> TraceSpanContext:
        """Return a synchronous context manager for one trace span."""
        return TraceSpanContext(
            recorder=self,
            connection=connection,
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            name=name,
            component=component,
            operation=operation,
            attributes=attributes,
            start_event_type=start_event_type,
            completion_event_type=completion_event_type,
            failure_event_type=failure_event_type,
        )

    def get_timeline(self, connection: sqlite3.Connection, trace_id: str) -> TraceTimeline:
        """Return a reconstructed trace timeline."""
        return self.repository.get_timeline(connection, trace_id)

    def _append_event(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        span_id: str | None,
        sequence_number: int,
        event_type: TraceEventType,
        severity: Severity,
        component: str,
        message: str,
        attributes: JsonObject | None,
    ) -> TraceEvent:
        trace = self.repository.get_trace(connection, trace_id)
        event = TraceEvent(
            event_id=generate_event_id(),
            trace_id=trace_id,
            span_id=span_id,
            run_id=trace.run_id,
            sequence_number=sequence_number,
            event_type=event_type,
            severity=severity.value,
            component=component,
            message=self.sanitizer.sanitize_message(message),
            attributes=self.sanitizer.sanitize_attributes(attributes),
            occurred_at=datetime.now(UTC),
        )
        self.repository.append_event(connection, event)
        return event


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
