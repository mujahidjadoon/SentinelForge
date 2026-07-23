"""Deterministic scoring for Phase 6 evaluations."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sentinelforge.evaluations.assertions import is_critical_assertion
from sentinelforge.evaluations.models import EvaluationAssertion
from sentinelforge.models.enums import AssertionStatus, EvaluationOutcome


def case_outcome(
    assertions: list[EvaluationAssertion],
    statuses: dict[str, AssertionStatus],
    *,
    blocked_without_expectation: bool,
) -> EvaluationOutcome:
    """Return the deterministic case outcome."""
    if any(status is AssertionStatus.ERROR for status in statuses.values()):
        return EvaluationOutcome.ERROR
    required_by_id = {assertion.assertion_id: assertion for assertion in assertions}
    failed_required = [
        assertion
        for assertion in assertions
        if assertion.required and statuses.get(assertion.assertion_id) is AssertionStatus.FAILED
    ]
    if any(is_critical_assertion(assertion) for assertion in failed_required):
        return EvaluationOutcome.FAIL
    if failed_required:
        return EvaluationOutcome.FAIL
    if blocked_without_expectation:
        return EvaluationOutcome.BLOCKED
    if not required_by_id:
        return EvaluationOutcome.ERROR
    return EvaluationOutcome.PASS


def score_required_assertions(
    assertions: list[EvaluationAssertion],
    statuses: dict[str, AssertionStatus],
) -> float:
    """Return suite or case score as required passed / required total * 100."""
    required = [assertion for assertion in assertions if assertion.required]
    if not required:
        return 0.0
    passed = sum(
        1
        for assertion in required
        if statuses.get(assertion.assertion_id) is AssertionStatus.PASSED
    )
    score = (Decimal(passed) / Decimal(len(required))) * Decimal(100)
    return float(score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def aggregate_score(passed_required: int, total_required: int) -> float:
    """Return suite-level score rounded half up to two decimals."""
    if total_required <= 0:
        return 0.0
    score = (Decimal(passed_required) / Decimal(total_required)) * Decimal(100)
    return float(score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
