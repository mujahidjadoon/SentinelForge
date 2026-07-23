"""Safe identifier generation for approval records."""

from __future__ import annotations

from secrets import token_hex

from sentinelforge.storage.database import utc_iso_now


def _timestamp_fragment() -> str:
    return utc_iso_now().replace("-", "").replace(":", "").replace("Z", "z").lower()


def generate_approval_request_id() -> str:
    """Return a safe unique approval request ID."""
    return f"approval-{_timestamp_fragment()}-{token_hex(4)}"


def generate_approval_decision_id() -> str:
    """Return a safe unique approval decision ID."""
    return f"approvaldecision-{_timestamp_fragment()}-{token_hex(4)}"


def generate_approval_execution_id() -> str:
    """Return a safe unique approval execution ID."""
    return f"approvalexec-{_timestamp_fragment()}-{token_hex(4)}"
