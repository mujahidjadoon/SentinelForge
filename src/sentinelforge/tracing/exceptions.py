"""Compatibility exports for focused tracing exceptions."""

from sentinelforge.exceptions import (
    InvalidSpanRelationshipError,
    InvalidTraceOperationError,
    SpanAlreadyCompletedError,
    SpanNotFoundError,
    TraceAlreadyCompletedError,
    TraceAlreadyFailedError,
    TraceError,
    TraceExportError,
    TraceNotFoundError,
    TracePersistenceError,
    TraceSerializationError,
    TraceSizeLimitError,
)

__all__ = [
    "InvalidSpanRelationshipError",
    "InvalidTraceOperationError",
    "SpanAlreadyCompletedError",
    "SpanNotFoundError",
    "TraceAlreadyCompletedError",
    "TraceAlreadyFailedError",
    "TraceError",
    "TraceExportError",
    "TraceNotFoundError",
    "TracePersistenceError",
    "TraceSerializationError",
    "TraceSizeLimitError",
]
