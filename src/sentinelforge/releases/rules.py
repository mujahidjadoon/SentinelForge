"""Deterministic Phase 7 release qualification rules."""

from __future__ import annotations

from datetime import datetime

from sentinelforge.evaluations.models import EvaluationCaseResult, EvaluationRun
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AssertionStatus,
    AssertionType,
    EvaluationOutcome,
    EvaluationRunStatus,
    QualificationRuleStatus,
    QualificationRuleType,
    RegressionSeverity,
    RegressionStatus,
)
from sentinelforge.releases.fingerprints import rule_result_fingerprint
from sentinelforge.releases.identifiers import generate_qualification_rule_result_id
from sentinelforge.releases.input_collector import QualificationContext
from sentinelforge.releases.models import QualificationRule, QualificationRuleResult


class QualificationRuleEvaluator:
    """Evaluate typed qualification rules against a read-only context."""

    def evaluate_all(
        self,
        *,
        qualification_run_id: str,
        context: QualificationContext,
    ) -> list[QualificationRuleResult]:
        """Evaluate all profile rules in deterministic profile order."""
        return [
            self.evaluate(
                qualification_run_id=qualification_run_id,
                context=context,
                rule=rule,
            )
            for rule in context.release_profile.rules
        ]

    def evaluate(
        self,
        *,
        qualification_run_id: str,
        context: QualificationContext,
        rule: QualificationRule,
    ) -> QualificationRuleResult:
        """Evaluate one rule and return a persisted result model."""
        started_at = utc_now()
        try:
            status, expected, actual, message, evidence = _evaluate_rule(context, rule)
            if status is QualificationRuleStatus.FAILED and rule.review_on_failure:
                status = QualificationRuleStatus.REVIEW
                message = f"Rule requires manual review: {message}"
        except Exception as exc:
            status = QualificationRuleStatus.ERROR
            expected = {"rule_type": rule.rule_type.value}
            actual = {"error": exc.__class__.__name__}
            message = f"Rule evaluation failed: {exc.__class__.__name__}"
            evidence = []
        completed_at = utc_now()
        result = QualificationRuleResult(
            rule_result_id=generate_qualification_rule_result_id(),
            qualification_run_id=qualification_run_id,
            rule_id=rule.rule_id,
            rule_type=rule.rule_type,
            status=status,
            severity=rule.severity,
            expected=expected,
            actual=actual,
            message=message,
            evidence_references=evidence,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=_duration_ms(started_at, completed_at),
            result_fingerprint="sha256:" + "0" * 64,
        )
        return result.model_copy(update={"result_fingerprint": rule_result_fingerprint(result)})


def _evaluate_rule(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    rule_type = rule.rule_type
    if rule_type is QualificationRuleType.REQUIRED_SUITE_PRESENT:
        return _required_suite_present(context, rule)
    if rule_type is QualificationRuleType.REQUIRED_SUITE_PASSED:
        return _required_suite_passed(context, rule)
    if rule_type is QualificationRuleType.MINIMUM_SUITE_SCORE:
        return _minimum_suite_score(context, rule)
    if rule_type is QualificationRuleType.NO_FAILED_CASES:
        return _case_count_rule(context, rule, "failed_cases")
    if rule_type is QualificationRuleType.NO_ERROR_CASES:
        return _case_count_rule(context, rule, "error_cases")
    if rule_type is QualificationRuleType.NO_BLOCKED_CASES:
        return _case_count_rule(context, rule, "blocked_cases")
    if rule_type is QualificationRuleType.ACTIVE_BASELINE_REQUIRED:
        return _active_baseline_required(context, rule)
    if rule_type is QualificationRuleType.BASELINE_VERSION_MATCHES:
        return _baseline_version_matches(context, rule)
    if rule_type is QualificationRuleType.NO_CRITICAL_REGRESSION:
        return _regression_severity_rule(context, rule, critical_only=True)
    if rule_type is QualificationRuleType.NO_WARNING_REGRESSION:
        return _regression_severity_rule(context, rule, critical_only=False)
    if rule_type is QualificationRuleType.MAXIMUM_REGRESSED_CASES:
        return _maximum_regression_count(context, rule, "regressed_cases")
    if rule_type is QualificationRuleType.MAXIMUM_INCOMPARABLE_CASES:
        return _maximum_regression_count(context, rule, "incomparable_cases")
    if rule_type is QualificationRuleType.REQUIRED_ASSERTION_TYPE_PASSED:
        return _required_assertion_type_passed(context, rule)
    if rule_type is QualificationRuleType.REQUIRED_TEST_CASE_PASSED:
        return _required_test_case_passed(context, rule)
    if rule_type is QualificationRuleType.REQUIRED_EVIDENCE_PRESENT:
        return _required_evidence_present(context, rule)
    if rule_type is QualificationRuleType.MINIMUM_EVIDENCE_COUNT:
        return _minimum_evidence_count(context, rule)
    if rule_type is QualificationRuleType.TRACE_INTEGRITY_REQUIRED:
        return _trace_integrity_required(context, rule)
    if rule_type is QualificationRuleType.AUDIT_INTEGRITY_REQUIRED:
        return _audit_integrity_required(context, rule)
    if rule_type is QualificationRuleType.POLICY_VERSION_ALLOWED:
        return _allowed_value_rule(
            actual_value=context.build_candidate.policy_version,
            allowed=_string_list(rule.parameters["allowed_versions"]),
            label="policy_version",
        )
    if rule_type is QualificationRuleType.POLICY_HASH_ALLOWED:
        return _allowed_value_rule(
            actual_value=context.build_candidate.policy_hash,
            allowed=_string_list(rule.parameters["allowed_hashes"]),
            label="policy_hash",
        )
    if rule_type is QualificationRuleType.CONFIGURATION_FINGERPRINT_ALLOWED:
        return _allowed_value_rule(
            actual_value=context.build_candidate.configuration_fingerprint,
            allowed=_string_list(rule.parameters["allowed_fingerprints"]),
            label="configuration_fingerprint",
        )
    if rule_type is QualificationRuleType.ENVIRONMENT_FINGERPRINT_ALLOWED:
        return _allowed_value_rule(
            actual_value=context.build_candidate.environment_fingerprint,
            allowed=_string_list(rule.parameters["allowed_fingerprints"]),
            label="environment_fingerprint",
        )
    if rule_type is QualificationRuleType.DATABASE_SCHEMA_VERSION_EQUALS:
        expected = _int_param(rule, "expected_version")
        actual = context.build_candidate.database_schema_version
        return _boolean_result(
            actual == expected,
            {"expected_version": expected},
            {"actual": actual},
        )
    if rule_type is QualificationRuleType.SENTINELFORGE_VERSION_EQUALS:
        expected_text = str(rule.parameters["expected_version"])
        actual_text = context.build_candidate.sentinelforge_version
        return _boolean_result(
            actual_text == expected_text,
            {"expected_version": expected_text},
            {"actual": actual_text},
        )
    if rule_type is QualificationRuleType.NO_PENDING_APPROVALS:
        count = len(context.pending_approvals)
        return _boolean_result(count == 0, {"pending_approvals": 0}, {"count": count})
    if rule_type is QualificationRuleType.NO_UNRESOLVED_APPROVAL_EXECUTIONS:
        count = len(context.unresolved_approval_executions)
        return _boolean_result(count == 0, {"unresolved_approval_executions": 0}, {"count": count})
    if rule_type is QualificationRuleType.NO_SECURITY_VIOLATIONS:
        return _assertion_absence_rule(context, rule, AssertionType.NO_SECURITY_VIOLATION)
    if rule_type is QualificationRuleType.NO_UNEXPECTED_SIDE_EFFECTS:
        return _assertion_absence_rule(context, rule, AssertionType.NO_UNEXPECTED_SIDE_EFFECT)
    if rule_type is QualificationRuleType.MAXIMUM_EVALUATION_AGE:
        return _maximum_evaluation_age(context, rule)
    if rule_type is QualificationRuleType.MAXIMUM_QUALIFICATION_INPUT_AGE:
        return _maximum_input_age(context, rule)
    if rule_type is QualificationRuleType.MANUAL_REVIEW_REQUIRED:
        reason = str(rule.parameters.get("reason", "manual review required"))
        return QualificationRuleStatus.REVIEW, {"review": True}, {"reason": reason}, reason, []

def _required_suite_present(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    suite_id = str(rule.parameters["suite_id"])
    present = any(run.suite_id == suite_id for run in context.evaluation_runs)
    return _boolean_result(
        present,
        {"suite_id": suite_id},
        {"present_suites": sorted({run.suite_id for run in context.evaluation_runs})},
    )


def _required_suite_passed(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    suite_id = str(rule.parameters["suite_id"])
    runs = [run for run in context.evaluation_runs if run.suite_id == suite_id]
    passed = bool(runs) and all(
        run.status is EvaluationRunStatus.COMPLETED and run.outcome is EvaluationOutcome.PASS
        for run in runs
    )
    return _boolean_result(
        passed,
        {"suite_id": suite_id, "outcome": "PASS"},
        {"runs": [_run_actual(run) for run in runs]},
    )


def _minimum_suite_score(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    minimum_score = _float_param(rule, "minimum_score")
    runs = _runs_for_rule(context, rule)
    passed = bool(runs) and all(run.score >= minimum_score for run in runs)
    return _boolean_result(
        passed,
        {"minimum_score": minimum_score},
        {"scores": {run.evaluation_run_id: run.score for run in runs}},
    )


def _case_count_rule(
    context: QualificationContext,
    rule: QualificationRule,
    field_name: str,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    runs = _runs_for_rule(context, rule)
    total = sum(int(getattr(run, field_name)) for run in runs)
    return _boolean_result(total == 0, {field_name: 0}, {"count": total})


def _active_baseline_required(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    runs = _runs_for_rule(context, rule)
    missing = [
        f"{run.suite_id}@{run.suite_version}"
        for run in runs
        if f"{run.suite_id}@{run.suite_version}" not in context.active_baselines_by_suite
    ]
    return _boolean_result(
        bool(runs) and not missing,
        {"active_baseline": "required"},
        {"missing": missing, "active": sorted(context.active_baselines_by_suite)},
    )


def _baseline_version_matches(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    expected_version = rule.parameters.get("suite_version")
    runs = _runs_for_rule(context, rule)
    mismatches: list[str] = []
    for run in runs:
        key = f"{run.suite_id}@{run.suite_version}"
        baseline = context.active_baselines_by_suite.get(key)
        if baseline is None:
            mismatches.append(f"{run.suite_id}:missing")
        elif expected_version is not None and baseline.suite_version != expected_version:
            mismatches.append(f"{run.suite_id}:{baseline.suite_version}")
        elif baseline.suite_version != run.suite_version:
            mismatches.append(f"{run.suite_id}:{baseline.suite_version}")
    return _boolean_result(
        bool(runs) and not mismatches,
        {"baseline_suite_version": expected_version or "evaluation suite version"},
        {"mismatches": mismatches},
    )


def _regression_severity_rule(
    context: QualificationContext,
    rule: QualificationRule,
    *,
    critical_only: bool,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    runs = _runs_for_rule(context, rule)
    comparisons = [
        comparison
        for run in runs
        for comparison in context.regressions_by_run.get(run.evaluation_run_id, [])
    ]
    if critical_only:
        bad = [
            comparison
            for comparison in comparisons
            if comparison.severity is RegressionSeverity.CRITICAL
            or comparison.status is RegressionStatus.ERROR
        ]
        label = "critical_regressions"
    else:
        bad = [
            comparison
            for comparison in comparisons
            if comparison.severity in {RegressionSeverity.WARNING, RegressionSeverity.CRITICAL}
            or comparison.status in {RegressionStatus.REGRESSION, RegressionStatus.ERROR}
        ]
        label = "warning_or_critical_regressions"
    return _boolean_result(
        not bad,
        {label: 0},
        {"count": len(bad), "comparison_ids": [item.regression_comparison_id for item in bad]},
    )


def _maximum_regression_count(
    context: QualificationContext,
    rule: QualificationRule,
    field_name: str,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    maximum = _int_param(rule, "maximum_count")
    runs = _runs_for_rule(context, rule)
    count = sum(
        int(getattr(comparison, field_name))
        for run in runs
        for comparison in context.regressions_by_run.get(run.evaluation_run_id, [])
    )
    return _boolean_result(count <= maximum, {field_name: maximum}, {"count": count})


def _required_assertion_type_passed(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    assertion_type = str(rule.parameters["assertion_type"])
    assertions = [
        assertion
        for case in _cases_for_rule(context, rule)
        for assertion in case.assertion_results
        if assertion.assertion_type.value == assertion_type
    ]
    passed = bool(assertions) and all(
        assertion.status in {AssertionStatus.PASSED, AssertionStatus.NOT_APPLICABLE}
        for assertion in assertions
    )
    return _boolean_result(
        passed,
        {"assertion_type": assertion_type, "status": "PASSED"},
        {
            "count": len(assertions),
            "nonpassing": [
                assertion.assertion_id
                for assertion in assertions
                if assertion.status not in {AssertionStatus.PASSED, AssertionStatus.NOT_APPLICABLE}
            ],
        },
        evidence=[ref for assertion in assertions for ref in assertion.evidence_references],
    )


def _required_test_case_passed(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    test_case_id = str(rule.parameters["test_case_id"])
    cases = [case for case in _cases_for_rule(context, rule) if case.test_case_id == test_case_id]
    passed = bool(cases) and all(case.outcome is EvaluationOutcome.PASS for case in cases)
    return _boolean_result(
        passed,
        {"test_case_id": test_case_id, "outcome": "PASS"},
        {
            "cases": [
                {"case_result_id": case.case_result_id, "outcome": case.outcome.value}
                for case in cases
            ]
        },
    )


def _required_evidence_present(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    evidence_reference = rule.parameters.get("evidence_reference")
    refs = _evidence_references(context, rule)
    if evidence_reference is None:
        passed = bool(refs or context.evidence_records)
    else:
        passed = str(evidence_reference) in refs
    return _boolean_result(
        passed,
        {"evidence": evidence_reference or "any"},
        {"evidence_count": len(refs) + len(context.evidence_records)},
        evidence=refs,
    )


def _minimum_evidence_count(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    minimum = _int_param(rule, "minimum_count")
    refs = _evidence_references(context, rule)
    count = len(set(refs)) + len(context.evidence_records)
    return _boolean_result(
        count >= minimum,
        {"minimum_count": minimum},
        {"count": count},
        evidence=refs,
    )


def _trace_integrity_required(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    runs = _runs_for_rule(context, rule)
    missing_eval_events = [
        run.evaluation_run_id
        for run in runs
        if not context.evaluation_trace_events.get(run.evaluation_run_id)
    ]
    cases = _cases_for_rule(context, rule)
    case_trace_ids = {case.trace_id for case in cases if case.trace_id is not None}
    found_trace_ids = {
        str(item["trace_id"])
        for item in context.trace_records
        if item.get("trace_id")
    }
    missing_case_traces = sorted(case_trace_ids - found_trace_ids)
    passed = bool(runs) and not missing_eval_events and not missing_case_traces
    return _boolean_result(
        passed,
        {"evaluation_trace": "present", "case_traces": "present"},
        {
            "missing_evaluation_traces": missing_eval_events,
            "missing_case_traces": missing_case_traces,
        },
    )


def _audit_integrity_required(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    runs = _runs_for_rule(context, rule)
    audit_text = " ".join(str(item) for item in context.audit_events)
    missing = [run.evaluation_run_id for run in runs if run.evaluation_run_id not in audit_text]
    return _boolean_result(
        bool(runs) and not missing,
        {"audit_events": "present"},
        {"missing_evaluation_run_ids": missing, "audit_count": len(context.audit_events)},
    )


def _allowed_value_rule(
    *,
    actual_value: str,
    allowed: list[str],
    label: str,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    return _boolean_result(actual_value in allowed, {label: allowed}, {"actual": actual_value})


def _assertion_absence_rule(
    context: QualificationContext,
    rule: QualificationRule,
    assertion_type: AssertionType,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    assertions = [
        assertion
        for case in _cases_for_rule(context, rule)
        for assertion in case.assertion_results
        if assertion.assertion_type is assertion_type
    ]
    bad = [
        assertion
        for assertion in assertions
        if assertion.status in {AssertionStatus.FAILED, AssertionStatus.ERROR}
    ]
    return _boolean_result(
        not bad,
        {"nonpassing": 0, "assertion_type": assertion_type.value},
        {"nonpassing": [assertion.assertion_id for assertion in bad], "count": len(assertions)},
        evidence=[ref for assertion in assertions for ref in assertion.evidence_references],
    )


def _maximum_evaluation_age(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    maximum = _int_param(rule, "maximum_age_hours")
    ages = {
        run.evaluation_run_id: _age_hours(context.collected_at, run.completed_at)
        for run in context.evaluation_runs
        if run.completed_at is not None
    }
    passed = bool(context.evaluation_runs) and all(age <= maximum for age in ages.values())
    return _boolean_result(passed, {"maximum_age_hours": maximum}, {"ages": ages})


def _maximum_input_age(
    context: QualificationContext,
    rule: QualificationRule,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    maximum = _int_param(rule, "maximum_age_hours")
    timestamps: list[tuple[str, datetime]] = []
    timestamps.extend(
        (run.evaluation_run_id, run.completed_at)
        for run in context.evaluation_runs
        if run.completed_at is not None
    )
    timestamps.extend(
        (baseline.baseline_id, baseline.created_at)
        for baseline in context.baselines_by_id.values()
    )
    timestamps.extend(
        (comparison.regression_comparison_id, comparison.created_at)
        for comparisons in context.regressions_by_run.values()
        for comparison in comparisons
    )
    ages = {
        identifier: _age_hours(context.collected_at, timestamp)
        for identifier, timestamp in timestamps
    }
    passed = bool(timestamps) and all(age <= maximum for age in ages.values())
    return _boolean_result(passed, {"maximum_age_hours": maximum}, {"ages": ages})


def _runs_for_rule(
    context: QualificationContext,
    rule: QualificationRule,
) -> list[EvaluationRun]:
    suite_id = rule.parameters.get("suite_id")
    if suite_id is None:
        return list(context.evaluation_runs)
    return [run for run in context.evaluation_runs if run.suite_id == suite_id]


def _cases_for_rule(
    context: QualificationContext,
    rule: QualificationRule,
) -> list[EvaluationCaseResult]:
    run_ids = {run.evaluation_run_id for run in _runs_for_rule(context, rule)}
    return [
        case
        for evaluation_run_id in sorted(run_ids)
        for case in context.cases_by_run.get(evaluation_run_id, [])
    ]


def _evidence_references(context: QualificationContext, rule: QualificationRule) -> list[str]:
    return sorted(
        {
            reference
            for case in _cases_for_rule(context, rule)
            for assertion in case.assertion_results
            for reference in assertion.evidence_references
        }
    )


def _boolean_result(
    passed: bool,
    expected: object,
    actual: object,
    message: str | None = None,
    evidence: list[str] | None = None,
) -> tuple[QualificationRuleStatus, object, object, str, list[str]]:
    status = QualificationRuleStatus.PASSED if passed else QualificationRuleStatus.FAILED
    result_message = message or ("Rule passed." if passed else "Rule failed.")
    return status, expected, actual, result_message, sorted(set(evidence or []))


def _run_actual(run: EvaluationRun) -> dict[str, object]:
    return {
        "evaluation_run_id": run.evaluation_run_id,
        "status": run.status.value,
        "outcome": run.outcome.value,
        "score": run.score,
    }


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _int_param(rule: QualificationRule, key: str) -> int:
    value = rule.parameters[key]
    if not isinstance(value, int):
        msg = f"{rule.rule_id} parameter {key} must be an integer"
        raise TypeError(msg)
    return value


def _float_param(rule: QualificationRule, key: str) -> float:
    value = rule.parameters[key]
    if not isinstance(value, int | float):
        msg = f"{rule.rule_id} parameter {key} must be numeric"
        raise TypeError(msg)
    return float(value)


def _age_hours(now: datetime, earlier: datetime | None) -> float:
    if earlier is None:
        return 1_000_000_000.0
    return max(0.0, (now - earlier).total_seconds() / 3600)


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
