"""Safe run identifier generation."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime

RUN_ID_PREFIX = "run"


def generate_run_id() -> str:
    """Generate a human-readable, collision-resistant local run ID."""
    timestamp = f"{datetime.now(UTC).strftime('%Y%m%dt%H%M%S')}z"
    suffix = secrets.token_hex(4)
    return f"{RUN_ID_PREFIX}-{timestamp}-{suffix}"
