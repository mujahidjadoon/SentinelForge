"""Synchronous context manager support for trace spans."""

from __future__ import annotations

import sqlite3
from time import perf_counter
from types import TracebackType
from typing import TYPE_CHECKING, Literal

from sentinelforge.models.enums import TraceEventType
from sentinelforge.models.json import JsonObject
from sentinelforge.models.trace import TraceSpan

if TYPE_CHECKING:
    from sentinelforge.tracing.recorder import TraceRecorder


class TraceSpanContext:
    """Start a span on entry and finish or fail it on exit."""

    def __init__(
        self,
        *,
        recorder: TraceRecorder,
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
    ) -> None:
        self.recorder = recorder
        self.connection = connection
        self.trace_id = trace_id
        self.parent_span_id = parent_span_id
        self.name = name
        self.component = component
        self.operation = operation
        self.attributes = attributes
        self.start_event_type = start_event_type
        self.completion_event_type = completion_event_type
        self.failure_event_type = failure_event_type
        self.span: TraceSpan | None = None
        self._started_monotonic: float | None = None

    def __enter__(self) -> TraceSpan:
        """Start and return the managed span."""
        self._started_monotonic = perf_counter()
        self.span = self.recorder.start_span(
            self.connection,
            trace_id=self.trace_id,
            parent_span_id=self.parent_span_id,
            name=self.name,
            component=self.component,
            operation=self.operation,
            attributes=self.attributes,
            start_event_type=self.start_event_type,
        )
        return self.span

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        """Complete on success, fail on exception, and never suppress errors."""
        _ = exc_type, traceback
        if self.span is None:
            return False
        if exc_value is None:
            self.recorder.complete_span(
                self.connection,
                span_id=self.span.span_id,
                completion_event_type=self.completion_event_type,
                duration_ms=self._duration_ms(),
            )
        else:
            self.recorder.fail_span(
                self.connection,
                span_id=self.span.span_id,
                error=exc_value,
                failure_event_type=self.failure_event_type,
                duration_ms=self._duration_ms(),
            )
        return False

    def _duration_ms(self) -> int | None:
        if self._started_monotonic is None:
            return None
        return max(0, int((perf_counter() - self._started_monotonic) * 1000))
