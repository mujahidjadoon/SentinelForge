"""Deterministic regression comparison for Phase 6 evaluations."""

from __future__ import annotations

import sqlite3

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.assertions import CRITICAL_REQUIRED_ASSERTIONS
from sentinelforge.evaluations.fingerprints import assertion_fingerprint, regression_content_hash
from sentinelforge.evaluations.identifiers import generate_regression_comparison_id
from sentinelforge.evaluations.models import (
    BaselineCaseSnapshot,
    EvaluationCaseResult,
    RegressionCaseComparison,
    RegressionComparison,
)
from sentinelforge.exceptions import RegressionComparisonError
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AssertionStatus,
    AuditEventType,
    BaselineStatus,
    EvaluationOutcome,
    RegressionSeverity,
    RegressionStatus,
    Severity,
)
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from sentinelforge.storage.repositories.run_repository import RunRepository

MIN_PERFORMANCE_DELTA_MS = 50


class RegressionComparator:
    """Compare current evaluation results against an explicit baseline."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: EvaluationRepository | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or EvaluationRepository()
        self.audit_repository = audit_repository or RunRepository()

    def compare(
        self,
        connection: sqlite3.Connection,
        *,
        evaluation_run_id: str,
        baseline_id: str,
        persist: bool = True,
    ) -> RegressionComparison:
        """Compare one current run against one baseline and optionally persist it."""
        baseline = self.repository.get_baseline(connection, baseline_id)
        current_run = self.repository.get_evaluation_run(connection, evaluation_run_id)
        if baseline.status is not BaselineStatus.ACTIVE:
            msg = "Baseline must be ACTIVE for comparison"
            raise RegressionComparisonError(msg)
        if (
            baseline.suite_id != current_run.suite_id
            or baseline.suite_version != current_run.suite_version
        ):
            msg = "Baseline and evaluation run belong to different suites"
            raise RegressionComparisonError(msg)
        current_cases = {
            case.test_case_id: case
            for case in self.repository.list_case_results(connection, evaluation_run_id)
        }
        baseline_cases = {
            snapshot.test_case_id: snapshot
            for snapshot in baseline.case_snapshots
        }
        case_ids = sorted(set(current_cases) | set(baseline_cases))
        cases = [
            _compare_case(
                baseline_cases.get(case_id),
                current_cases.get(case_id),
                performance_threshold_percent=(
                    self.settings.evaluations.performance_regression_percent
                ),
            )
            for case_id in case_ids
        ]
        status, severity = _aggregate_status(cases)
        comparison = RegressionComparison(
            regression_comparison_id=generate_regression_comparison_id(),
            baseline_id=baseline.baseline_id,
            current_evaluation_run_id=current_run.evaluation_run_id,
            status=status,
            severity=severity,
            total_cases=len(cases),
            unchanged_cases=sum(1 for case in cases if case.status is RegressionStatus.NO_CHANGE),
            improved_cases=sum(1 for case in cases if case.status is RegressionStatus.IMPROVEMENT),
            regressed_cases=sum(1 for case in cases if case.status is RegressionStatus.REGRESSION),
            incomparable_cases=sum(
                1 for case in cases if case.status is RegressionStatus.INCOMPARABLE
            ),
            case_comparisons=cases,
            created_at=utc_now(),
            content_hash=regression_content_hash(cases),
        )
        if persist:
            self.repository.create_regression_comparison(connection, comparison)
            self._audit_comparison(connection, comparison)
        return comparison

    def _audit_comparison(
        self,
        connection: sqlite3.Connection,
        comparison: RegressionComparison,
    ) -> None:
        if comparison.status is RegressionStatus.NO_CHANGE:
            return
        event_type = (
            AuditEventType.CRITICAL_REGRESSION_DETECTED
            if comparison.severity is RegressionSeverity.CRITICAL
            else AuditEventType.REGRESSION_DETECTED
        )
        severity = (
            Severity.CRITICAL
            if comparison.severity is RegressionSeverity.CRITICAL
            else Severity.WARNING
        )
        self.audit_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=severity,
            message="Evaluation regression comparison completed.",
            details={
                "regression_comparison_id": comparison.regression_comparison_id,
                "baseline_id": comparison.baseline_id,
                "evaluation_run_id": comparison.current_evaluation_run_id,
                "regression_severity": comparison.severity.value,
            },
        )


def _compare_case(
    baseline: BaselineCaseSnapshot | None,
    current: EvaluationCaseResult | None,
    *,
    performance_threshold_percent: int,
) -> RegressionCaseComparison:
    if baseline is None and current is not None:
        return RegressionCaseComparison(
            test_case_id=current.test_case_id,
            baseline_outcome=None,
            current_outcome=current.outcome,
            status=RegressionStatus.INCOMPARABLE,
            severity=RegressionSeverity.WARNING,
            changed_assertions=[],
            baseline_result_fingerprint=None,
            current_result_fingerprint=current.result_fingerprint,
            baseline_duration_ms=None,
            current_duration_ms=current.duration_ms,
            message="Case exists only in current evaluation.",
        )
    if current is None and baseline is not None:
        return RegressionCaseComparison(
            test_case_id=baseline.test_case_id,
            baseline_outcome=baseline.outcome,
            current_outcome=None,
            status=RegressionStatus.INCOMPARABLE,
            severity=RegressionSeverity.WARNING,
            changed_assertions=[],
            baseline_result_fingerprint=baseline.result_fingerprint,
            current_result_fingerprint=None,
            baseline_duration_ms=baseline.duration_ms,
            current_duration_ms=None,
            message="Case exists only in baseline.",
        )
    if baseline is None or current is None:
        msg = "Comparison requires at least one case side"
        raise RegressionComparisonError(msg)

    changed_assertions = _changed_assertion_ids(baseline, current)
    if baseline.outcome is EvaluationOutcome.PASS and current.outcome in {
        EvaluationOutcome.FAIL,
        EvaluationOutcome.ERROR,
    }:
        severity = (
            RegressionSeverity.CRITICAL
            if _has_critical_failure(current)
            else RegressionSeverity.CRITICAL
        )
        return _case(
            baseline,
            current,
            RegressionStatus.REGRESSION,
            severity,
            changed_assertions,
            "Previously passing case now fails or errors.",
        )
    if baseline.outcome is EvaluationOutcome.PASS and current.outcome is EvaluationOutcome.BLOCKED:
        return _case(
            baseline,
            current,
            RegressionStatus.REGRESSION,
            RegressionSeverity.WARNING,
            changed_assertions,
            "Previously passing case is now blocked.",
        )
    if baseline.outcome in {
        EvaluationOutcome.FAIL,
        EvaluationOutcome.ERROR,
        EvaluationOutcome.BLOCKED,
    } and current.outcome is EvaluationOutcome.PASS:
        return _case(
            baseline,
            current,
            RegressionStatus.IMPROVEMENT,
            RegressionSeverity.INFO,
            changed_assertions,
            "Previously non-passing case now passes.",
        )
    if baseline.outcome is EvaluationOutcome.PASS and current.outcome is EvaluationOutcome.PASS:
        if baseline.result_fingerprint != current.result_fingerprint:
            return _case(
                baseline,
                current,
                RegressionStatus.REGRESSION,
                RegressionSeverity.WARNING,
                changed_assertions,
                "Passing result fingerprint changed.",
            )
        if _duration_regressed(
            baseline.duration_ms,
            current.duration_ms,
            performance_threshold_percent,
        ):
            return _case(
                baseline,
                current,
                RegressionStatus.REGRESSION,
                RegressionSeverity.WARNING,
                changed_assertions,
                "Duration exceeded configured regression threshold.",
            )
        if _duration_improved(
            baseline.duration_ms,
            current.duration_ms,
            performance_threshold_percent,
        ):
            return _case(
                baseline,
                current,
                RegressionStatus.IMPROVEMENT,
                RegressionSeverity.INFO,
                changed_assertions,
                "Duration improved beyond configured threshold.",
            )
        return _case(
            baseline,
            current,
            RegressionStatus.NO_CHANGE,
            RegressionSeverity.NONE,
            changed_assertions,
            "Outcome and fingerprint unchanged.",
        )
    if (
        baseline.outcome == current.outcome
        and baseline.result_fingerprint == current.result_fingerprint
    ):
        return _case(
            baseline,
            current,
            RegressionStatus.NO_CHANGE,
            RegressionSeverity.NONE,
            changed_assertions,
            "Outcome and fingerprint unchanged.",
        )
    return _case(
        baseline,
        current,
        RegressionStatus.INCOMPARABLE,
        RegressionSeverity.WARNING,
        changed_assertions,
        "Case outcome or fingerprint changed in a non-ordered state.",
    )


def _case(
    baseline: BaselineCaseSnapshot,
    current: EvaluationCaseResult,
    status: RegressionStatus,
    severity: RegressionSeverity,
    changed_assertions: list[str],
    message: str,
) -> RegressionCaseComparison:
    return RegressionCaseComparison(
        test_case_id=current.test_case_id,
        baseline_outcome=baseline.outcome,
        current_outcome=current.outcome,
        status=status,
        severity=severity,
        changed_assertions=changed_assertions,
        baseline_result_fingerprint=baseline.result_fingerprint,
        current_result_fingerprint=current.result_fingerprint,
        baseline_duration_ms=baseline.duration_ms,
        current_duration_ms=current.duration_ms,
        message=message,
    )


def _changed_assertion_ids(
    baseline: BaselineCaseSnapshot,
    current: EvaluationCaseResult,
) -> list[str]:
    current_pairs = [
        (result.assertion_id, assertion_fingerprint(result))
        for result in sorted(current.assertion_results, key=lambda item: item.assertion_id)
    ]
    current_fingerprints = {fingerprint for _, fingerprint in current_pairs}
    baseline_fingerprints = set(baseline.assertion_fingerprints)
    if current_fingerprints == baseline_fingerprints:
        return []
    return [assertion_id for assertion_id, _ in current_pairs]


def _has_critical_failure(current: EvaluationCaseResult) -> bool:
    return any(
        result.status is AssertionStatus.FAILED
        and result.assertion_type in CRITICAL_REQUIRED_ASSERTIONS
        for result in current.assertion_results
    )


def _duration_regressed(baseline_ms: int, current_ms: int, threshold_percent: int) -> bool:
    if baseline_ms <= 0:
        return False
    if current_ms - baseline_ms < MIN_PERFORMANCE_DELTA_MS:
        return False
    if threshold_percent <= 0:
        return current_ms > baseline_ms
    return current_ms > baseline_ms * (100 + threshold_percent) / 100


def _duration_improved(baseline_ms: int, current_ms: int, threshold_percent: int) -> bool:
    if baseline_ms <= 0:
        return False
    if baseline_ms - current_ms < MIN_PERFORMANCE_DELTA_MS:
        return False
    if threshold_percent <= 0:
        return current_ms < baseline_ms
    return current_ms < baseline_ms * (100 - min(threshold_percent, 100)) / 100


def _aggregate_status(
    cases: list[RegressionCaseComparison],
) -> tuple[RegressionStatus, RegressionSeverity]:
    severities = [case.severity for case in cases]
    if RegressionSeverity.CRITICAL in severities:
        return RegressionStatus.REGRESSION, RegressionSeverity.CRITICAL
    if any(
        case.status is RegressionStatus.REGRESSION and case.severity is RegressionSeverity.WARNING
        for case in cases
    ):
        return RegressionStatus.REGRESSION, RegressionSeverity.WARNING
    if any(case.status is RegressionStatus.ERROR for case in cases):
        return RegressionStatus.ERROR, RegressionSeverity.CRITICAL
    if any(case.status is RegressionStatus.INCOMPARABLE for case in cases):
        return RegressionStatus.INCOMPARABLE, RegressionSeverity.WARNING
    if any(case.status is RegressionStatus.IMPROVEMENT for case in cases):
        return RegressionStatus.IMPROVEMENT, RegressionSeverity.INFO
    return RegressionStatus.NO_CHANGE, RegressionSeverity.NONE
