"""Safe identifier generation for Phase 6 evaluation records."""

from __future__ import annotations

from secrets import token_hex

from sentinelforge.storage.database import utc_iso_now


def _timestamp_fragment() -> str:
    return utc_iso_now().replace("-", "").replace(":", "").replace("Z", "z").lower()


def generate_evaluation_run_id() -> str:
    """Return a safe unique evaluation-run ID."""
    return f"evaluation-{_timestamp_fragment()}-{token_hex(4)}"


def generate_case_result_id() -> str:
    """Return a safe unique evaluation-case-result ID."""
    return f"evalcase-{_timestamp_fragment()}-{token_hex(4)}"


def generate_assertion_result_id() -> str:
    """Return a safe unique assertion-result ID."""
    return f"evalassert-{_timestamp_fragment()}-{token_hex(4)}"


def generate_baseline_id() -> str:
    """Return a safe unique baseline ID."""
    return f"baseline-{_timestamp_fragment()}-{token_hex(4)}"


def generate_regression_comparison_id() -> str:
    """Return a safe unique regression-comparison ID."""
    return f"regression-{_timestamp_fragment()}-{token_hex(4)}"


def generate_evaluation_trace_event_id() -> str:
    """Return a safe unique evaluation-trace-event ID."""
    return f"evaltraceevt-{_timestamp_fragment()}-{token_hex(4)}"
