"""Safe identifier generation for policy records."""

from __future__ import annotations

from secrets import token_hex

from sentinelforge.storage.database import utc_iso_now


def _timestamp_fragment() -> str:
    return utc_iso_now().replace("-", "").replace(":", "").replace("Z", "z").lower()


def generate_policy_decision_id() -> str:
    """Return a safe unique policy decision ID."""
    return f"policydecision-{_timestamp_fragment()}-{token_hex(4)}"


def generate_approval_requirement_id() -> str:
    """Return a safe pending approval requirement ID."""
    return f"approvalreq-{_timestamp_fragment()}-{token_hex(4)}"
