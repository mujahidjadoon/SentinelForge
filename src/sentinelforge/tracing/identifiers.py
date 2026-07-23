"""Safe public identifier generation for structured traces."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime


def generate_trace_id() -> str:
    """Return a safe, human-readable, collision-resistant trace identifier."""
    timestamp = datetime.now(UTC).strftime("%Y%m%dt%H%M%Sz")
    return f"trace-{timestamp}-{secrets.token_hex(4)}"


def generate_span_id() -> str:
    """Return a safe span identifier."""
    return f"span-{secrets.token_hex(8)}"


def generate_event_id() -> str:
    """Return a safe event identifier."""
    return f"evt-{secrets.token_hex(8)}"
