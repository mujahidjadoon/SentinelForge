"""Safe public identifier generation for controlled tool gateway records."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime


def generate_tool_call_id() -> str:
    """Return a safe, collision-resistant tool-call identifier."""
    timestamp = datetime.now(UTC).strftime("%Y%m%dt%H%M%Sz")
    return f"toolcall-{timestamp}-{secrets.token_hex(4)}"


def generate_evidence_id() -> str:
    """Return a safe, collision-resistant evidence identifier."""
    timestamp = datetime.now(UTC).strftime("%Y%m%dt%H%M%Sz")
    return f"evidence-{timestamp}-{secrets.token_hex(4)}"
