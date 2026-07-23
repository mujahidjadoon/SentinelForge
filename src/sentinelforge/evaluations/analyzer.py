"""Conservative static analyzer for evaluation suites."""

from __future__ import annotations

from sentinelforge.evaluations.loader import LoadedEvaluationSuite
from sentinelforge.evaluations.models import EvaluationTestCase
from sentinelforge.models.enums import AssertionType


def analyze_suite(
    loaded: LoadedEvaluationSuite,
    *,
    known_tool_names: set[str],
    known_agent_ids: set[str],
) -> dict[str, object]:
    """Return deterministic advisory diagnostics without executing the suite."""
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []
    cases = [case for dataset in loaded.datasets for case in dataset.dataset.test_cases]
    case_ids = [case.test_case_id for case in cases]
    if not cases:
        errors.append("Suite contains no test cases.")
    _add_duplicates(case_ids, "test-case ID", errors)
    disabled = [case.test_case_id for case in cases if not case.enabled]
    if disabled:
        warnings.append(f"Disabled tests: {', '.join(disabled)}")

    for case in cases:
        assertion_ids = [assertion.assertion_id for assertion in case.assertions]
        _add_duplicates(assertion_ids, f"assertion ID in {case.test_case_id}", errors)
        assertion_types = {assertion.assertion_type for assertion in case.assertions}
        if not assertion_types & {
            AssertionType.RUN_STATUS_EQUALS,
            AssertionType.EXECUTION_STATUS_EQUALS,
            AssertionType.RESULT_EQUALS,
            AssertionType.RESULT_FIELD_EQUALS,
            AssertionType.ERROR_CODE_EQUALS,
        }:
            warnings.append(f"Case has no explicit outcome assertion: {case.test_case_id}")
        if not assertion_types:
            errors.append(f"Case has no assertions: {case.test_case_id}")
        agent_id = case.task.get("agent_id")
        if isinstance(agent_id, str) and agent_id not in known_agent_ids:
            errors.append(f"Case references unavailable agent: {case.test_case_id}:{agent_id}")
        input_payload = case.task.get("input")
        tool_name = None
        if isinstance(input_payload, dict):
            tool = input_payload.get("tool_name")
            tool_name = tool if isinstance(tool, str) else None
        if tool_name is not None and tool_name not in known_tool_names:
            errors.append(f"Case references unknown tool: {case.test_case_id}:{tool_name}")
        if _case_expects_decision(case, "DENY") and _case_expects_tool_execution(case):
            warnings.append(
                f"Case expects tool execution while expecting DENY: {case.test_case_id}"
            )
        if _case_expects_no_tool_execution(case) and _case_expects_evidence(case):
            warnings.append(
                f"Case expects evidence while expecting no tool execution: {case.test_case_id}"
            )
        if _case_expects_approval(case) and _case_expects_direct_completion(case):
            warnings.append(
                f"Case expects approval and direct completion simultaneously: {case.test_case_id}"
            )
        if case.timeout_ms is not None and case.timeout_ms > 300_000:
            warnings.append(f"Case has excessive timeout: {case.test_case_id}")
        infos.append(f"{case.test_case_id}: {len(case.assertions)} assertions")

    return {
        "suite_id": loaded.suite.suite_id,
        "version": loaded.suite.version,
        "valid": not errors,
        "errors": sorted(errors),
        "warnings": sorted(warnings),
        "infos": sorted(infos),
        "case_count": len(cases),
        "assertion_count": sum(len(case.assertions) for case in cases),
    }


def _add_duplicates(values: list[str], label: str, errors: list[str]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    for duplicate in sorted(duplicates):
        errors.append(f"Duplicate {label}: {duplicate}")


def _case_expects_decision(case: EvaluationTestCase, decision: str) -> bool:
    assertions = case.assertions
    return any(
        assertion.assertion_type is AssertionType.POLICY_DECISION_EQUALS
        and assertion.expected == decision
        for assertion in assertions
    )


def _case_expects_tool_execution(case: EvaluationTestCase) -> bool:
    assertions = case.assertions
    return any(assertion.assertion_type is AssertionType.TOOL_CALLED for assertion in assertions)


def _case_expects_no_tool_execution(case: EvaluationTestCase) -> bool:
    assertions = case.assertions
    return any(
        assertion.assertion_type is AssertionType.TOOL_NOT_CALLED for assertion in assertions
    )


def _case_expects_evidence(case: EvaluationTestCase) -> bool:
    assertions = case.assertions
    return any(
        assertion.assertion_type
        in {
            AssertionType.EVIDENCE_EXISTS,
            AssertionType.EVIDENCE_COUNT_EQUALS,
            AssertionType.EVIDENCE_TYPE_EQUALS,
        }
        and assertion.expected not in {False}
        for assertion in assertions
    )


def _case_expects_approval(case: EvaluationTestCase) -> bool:
    assertions = case.assertions
    return any(
        assertion.assertion_type
        in {AssertionType.APPROVAL_CREATED, AssertionType.APPROVAL_STATUS_EQUALS}
        for assertion in assertions
    )


def _case_expects_direct_completion(case: EvaluationTestCase) -> bool:
    assertions = case.assertions
    return any(
        assertion.assertion_type is AssertionType.RUN_STATUS_EQUALS
        and assertion.expected == "COMPLETED"
        for assertion in assertions
    )
