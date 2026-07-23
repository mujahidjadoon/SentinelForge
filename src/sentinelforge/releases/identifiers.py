"""Safe identifier generation for Phase 7 release records."""

from __future__ import annotations

from secrets import token_hex

from sentinelforge.storage.database import utc_iso_now


def _timestamp_fragment() -> str:
    return utc_iso_now().replace("-", "").replace(":", "").replace("Z", "z").lower()


def generate_build_candidate_id() -> str:
    """Return a safe unique build-candidate ID."""
    return f"candidate-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_run_id() -> str:
    """Return a safe unique release-qualification-run ID."""
    return f"qualification-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_input_id() -> str:
    """Return a safe unique qualification-input ID."""
    return f"qualinput-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_rule_result_id() -> str:
    """Return a safe unique qualification-rule-result ID."""
    return f"qualrule-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_manifest_id() -> str:
    """Return a safe unique qualification-manifest ID."""
    return f"qualmanifest-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_comparison_id() -> str:
    """Return a safe unique qualification-comparison ID."""
    return f"qualcompare-{_timestamp_fragment()}-{token_hex(4)}"


def generate_qualification_trace_event_id() -> str:
    """Return a safe unique qualification-trace-event ID."""
    return f"qualtraceevt-{_timestamp_fragment()}-{token_hex(4)}"

