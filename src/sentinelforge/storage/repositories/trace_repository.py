"""Trace persistence and retrieval repository."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    InvalidSpanRelationshipError,
    InvalidTraceOperationError,
    SpanAlreadyCompletedError,
    SpanNotFoundError,
    TraceAlreadyCompletedError,
    TraceAlreadyFailedError,
    TraceNotFoundError,
    TracePersistenceError,
    TraceSerializationError,
)
from sentinelforge.models.enums import SpanStatus, TraceEventType, TraceStatus
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.models.trace import (
    TraceEvent,
    TraceRecord,
    TraceSpan,
    TraceSummary,
    TraceTimeline,
)

ModelT = TypeVar("ModelT")


class TraceRepository:
    """Persist structured traces without embedding trace SQL in runtime services."""

    def create_trace(self, connection: sqlite3.Connection, trace: TraceRecord) -> None:
        """Insert a root trace record."""
        try:
            connection.execute(
                """
                INSERT INTO traces (
                    trace_id, run_id, task_id, agent_id, status, started_at,
                    completed_at, duration_ms, root_span_id, error_summary, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _trace_values(trace),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create trace: {trace.trace_id}"
            raise TracePersistenceError(msg) from exc

    def update_root_span(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        root_span_id: str,
    ) -> None:
        """Attach the root span after trace insertion avoids circular FK insertion."""
        span = self.get_span(connection, root_span_id)
        if span.trace_id != trace_id or span.parent_span_id is not None:
            msg = "root span must belong to the trace and have no parent"
            raise InvalidSpanRelationshipError(msg)
        try:
            connection.execute(
                "UPDATE traces SET root_span_id = ? WHERE trace_id = ?",
                (root_span_id, trace_id),
            )
        except sqlite3.Error as exc:
            msg = f"Could not attach root span for trace: {trace_id}"
            raise TracePersistenceError(msg) from exc

    def get_trace(self, connection: sqlite3.Connection, trace_id: str) -> TraceRecord:
        """Return one trace or raise TraceNotFoundError."""
        try:
            row = connection.execute(
                """
                SELECT trace_id, run_id, task_id, agent_id, status, started_at,
                       completed_at, duration_ms, root_span_id, error_summary, created_at
                FROM traces
                WHERE trace_id = ?
                """,
                (trace_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read trace: {trace_id}"
            raise TracePersistenceError(msg) from exc
        if row is None:
            msg = f"Trace not found: {trace_id}"
            raise TraceNotFoundError(msg)
        return _trace_from_row(row)

    def get_trace_by_run_id(self, connection: sqlite3.Connection, run_id: str) -> TraceRecord:
        """Return the trace associated with one run."""
        try:
            row = connection.execute(
                """
                SELECT trace_id, run_id, task_id, agent_id, status, started_at,
                       completed_at, duration_ms, root_span_id, error_summary, created_at
                FROM traces
                WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read trace for run: {run_id}"
            raise TracePersistenceError(msg) from exc
        if row is None:
            msg = f"Trace not found for run: {run_id}"
            raise TraceNotFoundError(msg)
        return _trace_from_row(row)

    def create_span(self, connection: sqlite3.Connection, span: TraceSpan) -> None:
        """Insert a span after validating trace and parent relationships."""
        trace = self.get_trace(connection, span.trace_id)
        _raise_if_terminal_trace(trace)
        if span.parent_span_id is not None:
            parent = self.get_span(connection, span.parent_span_id)
            if parent.trace_id != span.trace_id:
                msg = "parent span must belong to the same trace"
                raise InvalidSpanRelationshipError(msg)
            if parent.status in {SpanStatus.COMPLETED, SpanStatus.FAILED}:
                msg = "cannot create child spans under a terminal span"
                raise InvalidSpanRelationshipError(msg)
            if self._would_create_cycle(connection, span_id=span.span_id, parent_id=parent.span_id):
                msg = "span parent relationship would create a cycle"
                raise InvalidSpanRelationshipError(msg)
        try:
            connection.execute(
                """
                INSERT INTO trace_spans (
                    span_id, trace_id, parent_span_id, name, component, operation,
                    status, sequence_number, started_at, completed_at, duration_ms,
                    attributes_json, error, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _span_values(span),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create trace span: {span.span_id}"
            raise TracePersistenceError(msg) from exc

    def get_span(self, connection: sqlite3.Connection, span_id: str) -> TraceSpan:
        """Return one span or raise SpanNotFoundError."""
        try:
            row = connection.execute(
                """
                SELECT span_id, trace_id, parent_span_id, name, component, operation,
                       status, sequence_number, started_at, completed_at, duration_ms,
                       attributes_json, error, created_at
                FROM trace_spans
                WHERE span_id = ?
                """,
                (span_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read trace span: {span_id}"
            raise TracePersistenceError(msg) from exc
        if row is None:
            msg = f"Trace span not found: {span_id}"
            raise SpanNotFoundError(msg)
        return _span_from_row(row)

    def complete_span(
        self,
        connection: sqlite3.Connection,
        *,
        span_id: str,
        completed_at: datetime,
        duration_ms: int,
    ) -> TraceSpan:
        """Mark a running span as completed."""
        span = self.get_span(connection, span_id)
        if span.status is SpanStatus.COMPLETED:
            msg = f"Trace span already completed: {span_id}"
            raise SpanAlreadyCompletedError(msg)
        if span.status is SpanStatus.FAILED:
            msg = f"Trace span already failed: {span_id}"
            raise InvalidTraceOperationError(msg)
        updated = TraceSpan(
            **{
                **span.model_dump(),
                "status": SpanStatus.COMPLETED,
                "completed_at": completed_at,
                "duration_ms": duration_ms,
            }
        )
        self._update_span_state(connection, updated)
        return updated

    def fail_span(
        self,
        connection: sqlite3.Connection,
        *,
        span_id: str,
        completed_at: datetime,
        duration_ms: int,
        error: str,
    ) -> TraceSpan:
        """Mark a running span as failed."""
        span = self.get_span(connection, span_id)
        if span.status is SpanStatus.COMPLETED:
            msg = f"Trace span already completed: {span_id}"
            raise SpanAlreadyCompletedError(msg)
        if span.status is SpanStatus.FAILED:
            msg = f"Trace span already failed: {span_id}"
            raise InvalidTraceOperationError(msg)
        updated = TraceSpan(
            **{
                **span.model_dump(),
                "status": SpanStatus.FAILED,
                "completed_at": completed_at,
                "duration_ms": duration_ms,
                "error": error,
            }
        )
        self._update_span_state(connection, updated)
        return updated

    def append_event(self, connection: sqlite3.Connection, event: TraceEvent) -> None:
        """Append one immutable event to a non-terminal trace."""
        trace = self.get_trace(connection, event.trace_id)
        if trace.run_id != event.run_id:
            msg = "event run_id must match trace run_id"
            raise InvalidTraceOperationError(msg)
        _raise_if_terminal_trace(trace)
        if event.span_id is not None:
            span = self.get_span(connection, event.span_id)
            if span.trace_id != event.trace_id:
                msg = "event span must belong to the same trace"
                raise InvalidTraceOperationError(msg)
        try:
            connection.execute(
                """
                INSERT INTO trace_events (
                    event_id, trace_id, span_id, run_id, sequence_number, event_type,
                    severity, component, message, attributes_json, occurred_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _event_values(event),
            )
        except sqlite3.Error as exc:
            msg = f"Could not append trace event: {event.event_id}"
            raise TracePersistenceError(msg) from exc

    def complete_trace(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        completed_at: datetime,
        duration_ms: int,
    ) -> TraceRecord:
        """Mark an active trace as completed."""
        trace = self.get_trace(connection, trace_id)
        if trace.status is TraceStatus.COMPLETED:
            msg = f"Trace already completed: {trace_id}"
            raise TraceAlreadyCompletedError(msg)
        if trace.status is TraceStatus.FAILED:
            msg = f"Trace already failed: {trace_id}"
            raise TraceAlreadyFailedError(msg)
        updated = TraceRecord(
            **{
                **trace.model_dump(),
                "status": TraceStatus.COMPLETED,
                "completed_at": completed_at,
                "duration_ms": duration_ms,
                "error_summary": None,
            }
        )
        self._update_trace_state(connection, updated)
        return updated

    def fail_trace(
        self,
        connection: sqlite3.Connection,
        *,
        trace_id: str,
        completed_at: datetime,
        duration_ms: int,
        error_summary: str,
    ) -> TraceRecord:
        """Mark an active trace as failed."""
        trace = self.get_trace(connection, trace_id)
        if trace.status is TraceStatus.COMPLETED:
            msg = f"Trace already completed: {trace_id}"
            raise TraceAlreadyCompletedError(msg)
        if trace.status is TraceStatus.FAILED:
            msg = f"Trace already failed: {trace_id}"
            raise TraceAlreadyFailedError(msg)
        updated = TraceRecord(
            **{
                **trace.model_dump(),
                "status": TraceStatus.FAILED,
                "completed_at": completed_at,
                "duration_ms": duration_ms,
                "error_summary": error_summary,
            }
        )
        self._update_trace_state(connection, updated)
        return updated

    def allocate_sequence(self, connection: sqlite3.Connection, trace_id: str) -> int:
        """Return the next event sequence for a trace inside the active transaction."""
        _raise_if_terminal_trace(self.get_trace(connection, trace_id))
        try:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_sequence
                FROM trace_events
                WHERE trace_id = ?
                """,
                (trace_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not allocate trace event sequence: {trace_id}"
            raise TracePersistenceError(msg) from exc
        if row is None:
            msg = f"Could not allocate trace event sequence: {trace_id}"
            raise TracePersistenceError(msg)
        return int(row["next_sequence"])

    def get_timeline(self, connection: sqlite3.Connection, trace_id: str) -> TraceTimeline:
        """Reconstruct one trace timeline in deterministic order."""
        trace = self.get_trace(connection, trace_id)
        try:
            span_rows = connection.execute(
                """
                SELECT span_id, trace_id, parent_span_id, name, component, operation,
                       status, sequence_number, started_at, completed_at, duration_ms,
                       attributes_json, error, created_at
                FROM trace_spans
                WHERE trace_id = ?
                ORDER BY sequence_number, started_at, span_id
                """,
                (trace_id,),
            ).fetchall()
            event_rows = connection.execute(
                """
                SELECT event_id, trace_id, span_id, run_id, sequence_number,
                       event_type, severity, component, message, attributes_json, occurred_at
                FROM trace_events
                WHERE trace_id = ?
                ORDER BY sequence_number, occurred_at, event_id
                """,
                (trace_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not reconstruct trace timeline: {trace_id}"
            raise TracePersistenceError(msg) from exc
        return TraceTimeline(
            trace=trace,
            spans=[_span_from_row(row) for row in span_rows],
            events=[_event_from_row(row) for row in event_rows],
        )

    def list_traces(self, connection: sqlite3.Connection, *, limit: int) -> list[TraceSummary]:
        """Return recent trace summaries in deterministic order."""
        safe_limit = max(1, limit)
        try:
            rows = connection.execute(
                """
                SELECT t.trace_id, t.run_id, t.task_id, t.agent_id, t.status,
                       COUNT(DISTINCT s.span_id) AS span_count,
                       COUNT(DISTINCT e.event_id) AS event_count,
                       COUNT(DISTINCT CASE WHEN s.status = 'FAILED' THEN s.span_id END)
                           AS failed_span_count,
                       t.started_at, t.completed_at, t.duration_ms
                FROM traces t
                LEFT JOIN trace_spans s ON s.trace_id = t.trace_id
                LEFT JOIN trace_events e ON e.trace_id = t.trace_id
                GROUP BY t.trace_id
                ORDER BY t.started_at DESC, t.trace_id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list traces"
            raise TracePersistenceError(msg) from exc
        return [_summary_from_row(row) for row in rows]

    def count_events(self, connection: sqlite3.Connection, trace_id: str) -> int:
        """Return the number of events for one trace."""
        return self._count(connection, table="trace_events", key="trace_id", value=trace_id)

    def count_spans(self, connection: sqlite3.Connection, trace_id: str) -> int:
        """Return the number of spans for one trace."""
        return self._count(connection, table="trace_spans", key="trace_id", value=trace_id)

    def _update_span_state(self, connection: sqlite3.Connection, span: TraceSpan) -> None:
        try:
            connection.execute(
                """
                UPDATE trace_spans
                SET status = ?, completed_at = ?, duration_ms = ?, error = ?
                WHERE span_id = ?
                """,
                (
                    span.status.value,
                    _datetime_text(span.completed_at),
                    span.duration_ms,
                    span.error,
                    span.span_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update trace span: {span.span_id}"
            raise TracePersistenceError(msg) from exc

    def _update_trace_state(self, connection: sqlite3.Connection, trace: TraceRecord) -> None:
        try:
            connection.execute(
                """
                UPDATE traces
                SET status = ?, completed_at = ?, duration_ms = ?, error_summary = ?
                WHERE trace_id = ?
                """,
                (
                    trace.status.value,
                    _datetime_text(trace.completed_at),
                    trace.duration_ms,
                    trace.error_summary,
                    trace.trace_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update trace: {trace.trace_id}"
            raise TracePersistenceError(msg) from exc

    def _would_create_cycle(
        self,
        connection: sqlite3.Connection,
        *,
        span_id: str,
        parent_id: str,
    ) -> bool:
        current_id: str | None = parent_id
        seen: set[str] = set()
        while current_id is not None:
            if current_id == span_id or current_id in seen:
                return True
            seen.add(current_id)
            row = connection.execute(
                "SELECT parent_span_id FROM trace_spans WHERE span_id = ?",
                (current_id,),
            ).fetchone()
            current_id = None if row is None else row["parent_span_id"]
        return False

    @staticmethod
    def _count(
        connection: sqlite3.Connection,
        *,
        table: str,
        key: str,
        value: str,
    ) -> int:
        if table not in {"trace_events", "trace_spans"} or key != "trace_id":
            msg = "invalid trace count query"
            raise TracePersistenceError(msg)
        try:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM {table} WHERE {key} = ?",
                (value,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not count trace records for {value}"
            raise TracePersistenceError(msg) from exc
        if row is None:
            msg = f"Could not count trace records for {value}"
            raise TracePersistenceError(msg)
        return int(row["count"])


def _raise_if_terminal_trace(trace: TraceRecord) -> None:
    if trace.status is TraceStatus.COMPLETED:
        msg = f"Trace already completed: {trace.trace_id}"
        raise TraceAlreadyCompletedError(msg)
    if trace.status is TraceStatus.FAILED:
        msg = f"Trace already failed: {trace.trace_id}"
        raise TraceAlreadyFailedError(msg)


def _trace_values(
    trace: TraceRecord,
) -> tuple[str, str, str, str, str, str, str | None, int | None, str | None, str | None, str]:
    return (
        trace.trace_id,
        trace.run_id,
        trace.task_id,
        trace.agent_id,
        trace.status.value,
        _datetime_text_required(trace.started_at),
        _datetime_text(trace.completed_at),
        trace.duration_ms,
        trace.root_span_id,
        trace.error_summary,
        _datetime_text_required(trace.created_at),
    )


def _span_values(
    span: TraceSpan,
) -> tuple[
    str,
    str,
    str | None,
    str,
    str,
    str,
    str,
    int,
    str,
    str | None,
    int | None,
    str,
    str | None,
    str,
]:
    return (
        span.span_id,
        span.trace_id,
        span.parent_span_id,
        span.name,
        span.component,
        span.operation,
        span.status.value,
        span.sequence_number,
        _datetime_text_required(span.started_at),
        _datetime_text(span.completed_at),
        span.duration_ms,
        json_dumps_canonical(span.attributes),
        span.error,
        _datetime_text_required(span.created_at),
    )


def _event_values(
    event: TraceEvent,
) -> tuple[str, str, str | None, str, int, str, str, str, str, str, str]:
    return (
        event.event_id,
        event.trace_id,
        event.span_id,
        event.run_id,
        event.sequence_number,
        event.event_type.value,
        event.severity,
        event.component,
        event.message,
        json_dumps_canonical(event.attributes),
        _datetime_text_required(event.occurred_at),
    )


def _trace_from_row(row: sqlite3.Row) -> TraceRecord:
    return _validated(
        TraceRecord,
        {
            "trace_id": row["trace_id"],
            "run_id": row["run_id"],
            "task_id": row["task_id"],
            "agent_id": row["agent_id"],
            "status": TraceStatus(row["status"]),
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "root_span_id": row["root_span_id"],
            "error_summary": row["error_summary"],
            "created_at": row["created_at"],
        },
    )


def _span_from_row(row: sqlite3.Row) -> TraceSpan:
    return _validated(
        TraceSpan,
        {
            "span_id": row["span_id"],
            "trace_id": row["trace_id"],
            "parent_span_id": row["parent_span_id"],
            "name": row["name"],
            "component": row["component"],
            "operation": row["operation"],
            "status": SpanStatus(row["status"]),
            "sequence_number": row["sequence_number"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "attributes": _json_object(row["attributes_json"]),
            "error": row["error"],
            "created_at": row["created_at"],
        },
    )


def _event_from_row(row: sqlite3.Row) -> TraceEvent:
    return _validated(
        TraceEvent,
        {
            "event_id": row["event_id"],
            "trace_id": row["trace_id"],
            "span_id": row["span_id"],
            "run_id": row["run_id"],
            "sequence_number": row["sequence_number"],
            "event_type": TraceEventType(row["event_type"]),
            "severity": row["severity"],
            "component": row["component"],
            "message": row["message"],
            "attributes": _json_object(row["attributes_json"]),
            "occurred_at": row["occurred_at"],
        },
    )


def _summary_from_row(row: sqlite3.Row) -> TraceSummary:
    return _validated(
        TraceSummary,
        {
            "trace_id": row["trace_id"],
            "run_id": row["run_id"],
            "task_id": row["task_id"],
            "agent_id": row["agent_id"],
            "status": TraceStatus(row["status"]),
            "span_count": row["span_count"] or 0,
            "event_count": row["event_count"] or 0,
            "failed_span_count": row["failed_span_count"] or 0,
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
        },
    )


def _json_object(value: str) -> JsonObject:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        msg = "Persisted trace JSON is malformed"
        raise TraceSerializationError(msg) from exc
    if not isinstance(decoded, dict):
        msg = "Persisted trace JSON must be an object"
        raise TraceSerializationError(msg)
    try:
        ensure_json_compatible(decoded, field_name="trace JSON")
    except ValueError as exc:
        msg = "Persisted trace JSON is not JSON-compatible"
        raise TraceSerializationError(msg) from exc
    return cast(JsonObject, decoded)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted trace row failed validation: {model_type.__name__}"
        raise TraceSerializationError(msg) from exc


def _datetime_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
