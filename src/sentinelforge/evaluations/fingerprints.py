"""Canonical normalization and fingerprints for Phase 6 evaluation."""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections.abc import Mapping

from pydantic import BaseModel

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.constants import APP_VERSION, SCHEMA_VERSION
from sentinelforge.evaluations.models import (
    AssertionResult,
    BaselineCaseSnapshot,
    RegressionCaseComparison,
    RunEvaluationContext,
)
from sentinelforge.models.json import JsonObject, json_dumps_canonical

DYNAMIC_BEHAVIOR_KEYS = {
    "approval_decision_id",
    "approval_execution_id",
    "approval_expires_at",
    "approval_request_id",
    "approval_requirement_id",
    "completed_at",
    "created_at",
    "expires_at",
    "original_run_id",
    "original_tool_call_id",
    "original_trace_id",
    "policy_decision_id",
    "request_fingerprint",
    "requested_at",
    "run_id",
    "span_id",
    "started_at",
    "tool_call_id",
    "trace_id",
}


def canonical_hash(value: object) -> str:
    """Return a canonical `sha256:` hash for JSON-compatible data."""
    encoded = json_dumps_canonical(_to_jsonable(value)).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def canonical_json(value: object, *, indent: int | None = None) -> str:
    """Return deterministic JSON for reports and persistence."""
    return json.dumps(
        _to_jsonable(value),
        allow_nan=False,
        sort_keys=True,
        separators=None if indent is not None else (",", ":"),
        indent=indent,
    )


def content_hash_for_loaded_payload(payload: Mapping[str, object]) -> str:
    """Hash a loaded dataset or suite payload excluding its declared content_hash."""
    normalized = dict(payload)
    normalized.pop("content_hash", None)
    return canonical_hash(normalized)


def result_fingerprint(context: RunEvaluationContext) -> str:
    """Return the stable behavior fingerprint for one child run artifact bundle."""
    summary = context.run_summary
    payload = {
        "run_status": summary.run_status.value,
        "execution_status": summary.execution_status.value,
        "evaluation_status": summary.evaluation_status.value,
        "passed": summary.passed,
        "result": _behavior_value(summary.output),
        "error_code": error_code_from_context(context),
        "tool_calls": [
            {
                "tool_name": call.tool_name,
                "tool_version": call.tool_version,
                "status": call.status.value,
                "arguments": call.arguments,
                "output": _behavior_value(call.output),
                "error": call.error,
            }
            for call in sorted(context.tool_calls, key=lambda item: item.tool_call_id)
        ],
        "policy_decisions": [
            {
                "decision": decision.decision.value,
                "evaluation_status": decision.evaluation_status.value,
                "matched_rule_ids": sorted(decision.matched_rule_ids),
                "winning_rule_id": decision.winning_rule_id,
                "risk_level": decision.risk_level.value,
            }
            for decision in sorted(
                context.policy_decisions,
                key=lambda item: item.policy_decision_id,
            )
        ],
        "approval_summary": [
            {
                "tool_name": request.tool_name,
                "status": request.status.value,
                "risk_level": request.risk_level.value,
                "winning_rule_id": request.winning_rule_id,
            }
            for request in sorted(
                context.approval_requests,
                key=lambda item: item.approval_request_id,
            )
        ],
        "evidence_summary": evidence_summary(context),
        "trace_summary": {
            "status": None if context.trace is None else context.trace.status.value,
            "spans": [
                {
                    "name": span.name,
                    "component": span.component,
                    "operation": span.operation,
                    "status": span.status.value,
                }
                for span in sorted(context.trace_spans, key=lambda item: item.sequence_number)
            ],
            "events": [
                {
                    "event_type": event.event_type.value,
                    "component": event.component,
                    "severity": event.severity,
                }
                for event in sorted(context.trace_events, key=lambda item: item.sequence_number)
            ],
        },
    }
    return canonical_hash(payload)


def assertion_fingerprint(result: AssertionResult) -> str:
    """Return a stable fingerprint for one assertion result."""
    return canonical_hash(
        {
            "assertion_id": result.assertion_id,
            "assertion_type": result.assertion_type.value,
            "status": result.status.value,
            "expected": result.expected,
            "actual": result.actual,
            "message": result.message,
        }
    )


def baseline_content_hash(case_snapshots: list[BaselineCaseSnapshot]) -> str:
    """Return a stable baseline content hash."""
    return canonical_hash(
        {
            "case_snapshots": [
                snapshot.model_dump(mode="json")
                for snapshot in sorted(
                    case_snapshots,
                    key=lambda item: item.test_case_id,
                )
            ]
        }
    )


def regression_content_hash(case_comparisons: list[RegressionCaseComparison]) -> str:
    """Return a stable regression-comparison content hash."""
    return canonical_hash(
        {
            "case_comparisons": [
                comparison.model_dump(mode="json")
                for comparison in sorted(
                    case_comparisons,
                    key=lambda item: item.test_case_id,
                )
            ]
        }
    )


def environment_fingerprint(settings: SentinelForgeSettings) -> str:
    """Return a safe local environment fingerprint."""
    return canonical_hash(
        {
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
            "sentinelforge_version": APP_VERSION,
            "os_family": platform.system().lower(),
            "architecture": platform.machine().lower(),
            "schema_version": SCHEMA_VERSION,
            "environment": settings.application.environment.value,
        }
    )


def configuration_fingerprint(settings: SentinelForgeSettings) -> str:
    """Return a safe evaluation-relevant configuration fingerprint."""
    return canonical_hash(
        {
            "evaluations": {
                "maximum_cases_per_suite": settings.evaluations.maximum_cases_per_suite,
                "maximum_assertions_per_case": (
                    settings.evaluations.maximum_assertions_per_case
                ),
                "default_case_timeout_ms": settings.evaluations.default_case_timeout_ms,
                "maximum_case_timeout_ms": settings.evaluations.maximum_case_timeout_ms,
                "default_required_pass_rate": settings.evaluations.default_required_pass_rate,
                "performance_regression_percent": (
                    settings.evaluations.performance_regression_percent
                ),
                "allow_failed_run_baseline": settings.evaluations.allow_failed_run_baseline,
            },
            "tools": {
                "enabled": settings.tools.enabled,
                "calculator": settings.tools.calculator.model_dump(mode="json"),
                "file_read": {
                    "allowed_encodings": settings.tools.file_read.allowed_encodings,
                    "default_max_bytes": settings.tools.file_read.default_max_bytes,
                    "maximum_max_bytes": settings.tools.file_read.maximum_max_bytes,
                    "blocked_names": settings.tools.file_read.blocked_names,
                },
                "document_search": settings.tools.document_search.model_dump(mode="json"),
            },
            "policies": {
                "enabled": settings.policies.enabled,
                "fail_closed": settings.policies.fail_closed,
                "record_allow_decisions": settings.policies.record_allow_decisions,
                "record_deny_decisions": settings.policies.record_deny_decisions,
                "record_approval_required_decisions": (
                    settings.policies.record_approval_required_decisions
                ),
            },
            "approvals": settings.approvals.model_dump(mode="json"),
        }
    )


def evidence_summary(context: RunEvaluationContext) -> list[JsonObject]:
    """Return compact evidence references without full content duplication."""
    return [
        {
            "evidence_type": evidence.evidence_type.value,
            "source": evidence.source,
            "reference": evidence.reference,
            "content_hash": evidence.content_hash,
            "metadata": evidence.metadata,
        }
        for evidence in sorted(context.evidence, key=lambda item: item.evidence_id)
    ]


def tool_call_summary(context: RunEvaluationContext) -> list[JsonObject]:
    """Return compact tool-call baseline summary."""
    return [
        {
            "tool_name": call.tool_name,
            "tool_version": call.tool_version,
            "status": call.status.value,
        }
        for call in sorted(context.tool_calls, key=lambda item: item.tool_call_id)
    ]


def policy_outcomes(context: RunEvaluationContext) -> list[str]:
    """Return deterministic policy outcome strings for baseline snapshots."""
    return [
        f"{decision.decision.value}:{decision.winning_rule_id or 'default'}"
        for decision in sorted(
            context.policy_decisions,
            key=lambda item: item.policy_decision_id,
        )
    ]


def error_code_from_context(context: RunEvaluationContext) -> str:
    """Infer a deterministic, coarse error code from a run artifact bundle."""
    summary = context.run_summary
    evidence = summary.evidence
    reason = evidence.get("reason")
    if isinstance(reason, str):
        return reason
    if summary.error is None:
        return "none"
    lowered = summary.error.lower()
    if "approval" in lowered:
        return "approval_required"
    if "policy" in lowered and "deny" in lowered:
        return "policy_denied"
    if "validation" in lowered:
        return "validation_failed"
    if "not found" in lowered:
        return "not_found"
    if "safety" in lowered or "outside approved" in lowered:
        return "safety_blocked"
    return "execution_failed"


def _to_jsonable(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, set | frozenset):
        items = [_to_jsonable(item) for item in value]
        return sorted(items, key=json_dumps_canonical)
    return value


def _behavior_value(value: object) -> object:
    jsonable = _to_jsonable(value)
    if isinstance(jsonable, dict):
        return {
            str(key): _behavior_value(item)
            for key, item in jsonable.items()
            if str(key) not in DYNAMIC_BEHAVIOR_KEYS
        }
    if isinstance(jsonable, list):
        return [_behavior_value(item) for item in jsonable]
    return jsonable
