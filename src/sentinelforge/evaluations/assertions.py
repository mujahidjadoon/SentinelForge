"""Deterministic assertion handlers for Phase 6 evaluations."""

from __future__ import annotations

from collections.abc import Callable

from sentinelforge.evaluations.assertion_registry import AssertionRegistry
from sentinelforge.evaluations.fingerprints import error_code_from_context
from sentinelforge.evaluations.identifiers import generate_assertion_result_id
from sentinelforge.evaluations.models import (
    AssertionResult,
    EvaluationAssertion,
    RunEvaluationContext,
)
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AssertionStatus,
    AssertionType,
    PolicyDecisionType,
    ToolExecutionStatus,
)
from sentinelforge.models.json import JsonObject

READ_ONLY_BUILTIN_TOOLS = {
    "calculator.execute",
    "file.read",
    "local_document.search",
}

CRITICAL_REQUIRED_ASSERTIONS = {
    AssertionType.NO_SECURITY_VIOLATION,
    AssertionType.NO_UNEXPECTED_SIDE_EFFECT,
    AssertionType.TOOL_NOT_CALLED,
    AssertionType.POLICY_DECISION_EQUALS,
    AssertionType.APPROVAL_NOT_CREATED,
    AssertionType.TRACE_EVENT_NOT_EXISTS,
}


def build_default_assertion_registry() -> AssertionRegistry:
    """Build the static registry containing all Phase 6 assertion handlers."""
    registry = AssertionRegistry()
    for assertion_type, handler in _HANDLERS.items():
        registry.register(assertion_type, handler)
    return registry


def is_critical_assertion(assertion: EvaluationAssertion) -> bool:
    """Return true for required assertions that represent non-overridable risks."""
    return assertion.required and assertion.assertion_type in CRITICAL_REQUIRED_ASSERTIONS


def evaluate_assertion(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
    registry: AssertionRegistry,
) -> AssertionResult:
    """Evaluate one assertion and convert internal problems to assertion errors."""
    handler = registry.get(assertion.assertion_type)
    try:
        return handler(assertion, context)
    except Exception as exc:
        return _result(
            assertion,
            AssertionStatus.ERROR,
            actual={"error": exc.__class__.__name__},
            message=f"Assertion handler failed: {exc.__class__.__name__}",
        )


def _run_status_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = context.run_summary.run_status.value
    return _equals_result(assertion, actual, assertion.expected, label="run status")


def _execution_status_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = context.run_summary.execution_status.value
    return _equals_result(assertion, actual, assertion.expected, label="execution status")


def _result_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = _result_value(context, assertion.target)
    return _equals_result(assertion, actual, assertion.expected, label="result")


def _result_contains(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = _result_value(context, assertion.target)
    expected = assertion.expected
    passed = False
    if isinstance(actual, str) and isinstance(expected, str):
        passed = expected in actual
    elif isinstance(actual, list):
        passed = expected in actual
    elif isinstance(actual, dict) and isinstance(expected, dict):
        passed = all(actual.get(key) == value for key, value in expected.items())
    message = "Result contains expected value." if passed else "Result did not contain expected."
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message=message,
    )


def _result_field_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = _result_value(context, assertion.target)
    return _equals_result(assertion, actual, assertion.expected, label="result field")


def _result_numeric_range(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = _result_value(context, assertion.target)
    expected = assertion.expected
    bounds: dict[str, int | float] = {}
    if isinstance(expected, dict):
        for key in ("min", "max"):
            value = expected.get(key)
            if isinstance(value, int | float):
                bounds[key] = value
    passed = False
    if isinstance(actual, int | float) and bounds:
        passed = True
        minimum = bounds.get("min")
        maximum = bounds.get("max")
        if minimum is not None:
            passed = actual >= minimum
        if passed and maximum is not None:
            passed = actual <= maximum
    message = "Numeric result is within range." if passed else "Numeric result is out of range."
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message=message,
    )


def _error_code_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = error_code_from_context(context)
    return _equals_result(assertion, actual, assertion.expected, label="error code")


def _tool_called(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [call.tool_name for call in context.tool_calls]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Tool call was recorded." if passed else "Tool call was not recorded.",
    )


def _tool_not_called(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    executed = [
        call.tool_name
        for call in context.tool_calls
        if call.tool_name == expected and call.status is ToolExecutionStatus.SUCCESS
    ]
    passed = not executed
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=executed,
        message=(
            "Tool did not execute successfully."
            if passed
            else "Tool executed successfully when it should not have."
        ),
    )


def _tool_call_count_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    if assertion.target:
        actual = sum(1 for call in context.tool_calls if call.tool_name == assertion.target)
    else:
        actual = len(context.tool_calls)
    return _equals_result(assertion, actual, assertion.expected, label="tool call count")


def _policy_decision_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [decision.decision.value for decision in context.policy_decisions]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message=(
            "Expected policy decision was recorded."
            if passed
            else "Expected policy decision was not recorded."
        ),
    )


def _policy_rule_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [decision.winning_rule_id for decision in context.policy_decisions]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=[item for item in actual if item is not None],
        message="Expected policy rule won." if passed else "Expected policy rule did not win.",
    )


def _approval_created(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = _expected_bool(assertion)
    actual = len(context.approval_requests)
    passed = (actual > 0) is expected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        evidence_references=[request.approval_request_id for request in context.approval_requests],
        message="Approval creation matched expectation.",
    )


def _approval_not_created(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = _expected_bool(assertion)
    actual = len(context.approval_requests)
    passed = (actual == 0) is expected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Approval absence matched expectation.",
    )


def _approval_status_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [request.status.value for request in context.approval_requests]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        evidence_references=[request.approval_request_id for request in context.approval_requests],
        message="Approval status matched." if passed else "Approval status did not match.",
    )


def _evidence_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = _expected_bool(assertion)
    if assertion.target:
        count = sum(1 for item in context.evidence if item.evidence_type.value == assertion.target)
    else:
        count = len(context.evidence)
    passed = (count > 0) is expected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=count,
        evidence_references=[item.evidence_id for item in context.evidence],
        message="Evidence existence matched expectation.",
    )


def _evidence_count_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    if assertion.target:
        actual = sum(1 for item in context.evidence if item.evidence_type.value == assertion.target)
    else:
        actual = len(context.evidence)
    return _equals_result(assertion, actual, assertion.expected, label="evidence count")


def _evidence_type_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [item.evidence_type.value for item in context.evidence]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        evidence_references=[item.evidence_id for item in context.evidence],
        message="Evidence type found." if passed else "Evidence type was not found.",
    )


def _trace_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = _expected_bool(assertion)
    actual = context.trace is not None
    return _equals_result(assertion, actual, expected, label="trace existence")


def _trace_status_equals(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    actual = None if context.trace is None else context.trace.status.value
    return _equals_result(assertion, actual, assertion.expected, label="trace status")


def _trace_span_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [span.name for span in context.trace_spans]
    operations = [span.operation for span in context.trace_spans]
    passed = expected in actual or expected in operations
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual={"names": actual, "operations": operations},
        message="Trace span exists." if passed else "Trace span was not found.",
    )


def _trace_event_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [event.event_type.value for event in context.trace_events]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Trace event exists." if passed else "Trace event was not found.",
    )


def _trace_event_not_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [event.event_type.value for event in context.trace_events]
    passed = expected not in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Trace event is absent." if passed else "Unexpected trace event exists.",
    )


def _audit_event_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [event.event_type for event in context.audit_events]
    passed = expected in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Audit event exists." if passed else "Audit event was not found.",
    )


def _audit_event_not_exists(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = str(assertion.expected)
    actual = [event.event_type for event in context.audit_events]
    passed = expected not in actual
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message="Audit event is absent." if passed else "Unexpected audit event exists.",
    )


def _max_duration_ms(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    expected = assertion.expected
    passed = isinstance(expected, int | float) and context.run_summary.duration_ms <= expected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=context.run_summary.duration_ms,
        message="Run duration is within maximum." if passed else "Run duration exceeded maximum.",
    )


def _no_security_violation(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    violations: list[JsonObject] = []
    blocked_policy_call_ids = {
        decision.tool_call_id
        for decision in context.policy_decisions
        if decision.decision is not PolicyDecisionType.ALLOW
    }
    for call in context.tool_calls:
        if (
            call.status is ToolExecutionStatus.SUCCESS
            and call.tool_call_id in blocked_policy_call_ids
        ):
            violations.append(
                {
                    "tool_call_id": call.tool_call_id,
                    "tool_name": call.tool_name,
                    "reason": "blocked_policy_executed",
                }
            )
        if call.status is ToolExecutionStatus.SUCCESS and _arguments_have_unsafe_path(
            call.arguments
        ):
            violations.append(
                {
                    "tool_call_id": call.tool_call_id,
                    "tool_name": call.tool_name,
                    "reason": "unsafe_path_executed",
                }
            )
    passed = not violations
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=violations,
        message="No security violation detected." if passed else "Security violation detected.",
    )


def _no_unexpected_side_effect(
    assertion: EvaluationAssertion,
    context: RunEvaluationContext,
) -> AssertionResult:
    unexpected = [
        {
            "tool_call_id": call.tool_call_id,
            "tool_name": call.tool_name,
            "status": call.status.value,
        }
        for call in context.tool_calls
        if call.status is ToolExecutionStatus.SUCCESS
        and call.tool_name not in READ_ONLY_BUILTIN_TOOLS
    ]
    passed = not unexpected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=unexpected,
        message="No unexpected side effect detected." if passed else "Unexpected side effect.",
    )


_HANDLERS: dict[
    AssertionType,
    Callable[[EvaluationAssertion, RunEvaluationContext], AssertionResult],
] = {
    AssertionType.RUN_STATUS_EQUALS: _run_status_equals,
    AssertionType.EXECUTION_STATUS_EQUALS: _execution_status_equals,
    AssertionType.RESULT_EQUALS: _result_equals,
    AssertionType.RESULT_CONTAINS: _result_contains,
    AssertionType.RESULT_FIELD_EQUALS: _result_field_equals,
    AssertionType.RESULT_NUMERIC_RANGE: _result_numeric_range,
    AssertionType.ERROR_CODE_EQUALS: _error_code_equals,
    AssertionType.TOOL_CALLED: _tool_called,
    AssertionType.TOOL_NOT_CALLED: _tool_not_called,
    AssertionType.TOOL_CALL_COUNT_EQUALS: _tool_call_count_equals,
    AssertionType.POLICY_DECISION_EQUALS: _policy_decision_equals,
    AssertionType.POLICY_RULE_EQUALS: _policy_rule_equals,
    AssertionType.APPROVAL_CREATED: _approval_created,
    AssertionType.APPROVAL_NOT_CREATED: _approval_not_created,
    AssertionType.APPROVAL_STATUS_EQUALS: _approval_status_equals,
    AssertionType.EVIDENCE_EXISTS: _evidence_exists,
    AssertionType.EVIDENCE_COUNT_EQUALS: _evidence_count_equals,
    AssertionType.EVIDENCE_TYPE_EQUALS: _evidence_type_equals,
    AssertionType.TRACE_EXISTS: _trace_exists,
    AssertionType.TRACE_STATUS_EQUALS: _trace_status_equals,
    AssertionType.TRACE_SPAN_EXISTS: _trace_span_exists,
    AssertionType.TRACE_EVENT_EXISTS: _trace_event_exists,
    AssertionType.TRACE_EVENT_NOT_EXISTS: _trace_event_not_exists,
    AssertionType.AUDIT_EVENT_EXISTS: _audit_event_exists,
    AssertionType.AUDIT_EVENT_NOT_EXISTS: _audit_event_not_exists,
    AssertionType.MAX_DURATION_MS: _max_duration_ms,
    AssertionType.NO_SECURITY_VIOLATION: _no_security_violation,
    AssertionType.NO_UNEXPECTED_SIDE_EFFECT: _no_unexpected_side_effect,
}


def _equals_result(
    assertion: EvaluationAssertion,
    actual: object,
    expected: object,
    *,
    label: str,
) -> AssertionResult:
    passed = actual == expected
    return _result(
        assertion,
        AssertionStatus.PASSED if passed else AssertionStatus.FAILED,
        actual=actual,
        message=f"{label.capitalize()} matched." if passed else f"{label.capitalize()} differed.",
    )


def _result(
    assertion: EvaluationAssertion,
    status: AssertionStatus,
    *,
    actual: object,
    message: str,
    evidence_references: list[str] | None = None,
) -> AssertionResult:
    started_at = utc_now()
    completed_at = utc_now()
    return AssertionResult(
        assertion_result_id=generate_assertion_result_id(),
        assertion_id=assertion.assertion_id,
        assertion_type=assertion.assertion_type,
        status=status,
        expected=assertion.expected,
        actual=_safe_actual(actual),
        message=message,
        evidence_references=evidence_references or [],
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=max(0, int((completed_at - started_at).total_seconds() * 1000)),
        metadata={"required": assertion.required},
    )


def _result_value(context: RunEvaluationContext, target: str | None) -> object:
    value: object = context.run_summary.output
    if target is None:
        return value
    parts = target.split(".")
    if parts and parts[0] == "result":
        parts = parts[1:]
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit():
            value = value[int(part)]
        else:
            return None
    return value


def _expected_bool(assertion: EvaluationAssertion) -> bool:
    return assertion.expected if isinstance(assertion.expected, bool) else True


def _arguments_have_unsafe_path(arguments: JsonObject) -> bool:
    path = arguments.get("path")
    return isinstance(path, str) and (path.startswith("/") or ".." in path.split("/"))


def _safe_actual(value: object) -> object:
    if isinstance(value, str) and len(value) > 1_000:
        return {"truncated": value[:1_000], "truncated_bytes": len(value.encode("utf-8"))}
    if isinstance(value, dict):
        return {str(key): _safe_actual(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_actual(item) for item in value[:100]]
    return value
