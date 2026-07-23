"""Strict Phase 6 evaluation, baseline, and regression models."""

from __future__ import annotations

import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Self, TypeVar

from pydantic import Field, field_validator, model_validator

from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalRequest,
)
from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    utc_now,
    validate_safe_identifier,
)
from sentinelforge.models.enums import (
    AssertionStatus,
    AssertionType,
    BaselineStatus,
    EvaluationCaseStatus,
    EvaluationOutcome,
    EvaluationRunStatus,
    RegressionSeverity,
    RegressionStatus,
)
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.json import ensure_json_compatible
from sentinelforge.models.run import RunSummary
from sentinelforge.models.trace import TraceEvent, TraceRecord, TraceSpan
from sentinelforge.policies.models import PolicyDecision
from sentinelforge.tools.models import ToolEvidence, ToolExecutionRecord

FINGERPRINT_PATTERN = re.compile(r"^sha256:[a-f0-9]{64}$")
TARGET_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")
SECRET_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
)
EnumT = TypeVar("EnumT", bound=StrEnum)


class EvaluationAssertion(SentinelBaseModel):
    """One explicit deterministic assertion in an evaluation test case."""

    assertion_id: str
    assertion_type: AssertionType
    target: str | None = None
    expected: object = None
    tolerance: float | None = Field(default=None, ge=0.0)
    required: bool = True
    description: str = Field(default="", max_length=1_000)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("assertion_id")
    @classmethod
    def validate_assertion_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="assertion_id")

    @field_validator("assertion_type", mode="before")
    @classmethod
    def validate_assertion_type(cls, value: object) -> AssertionType:
        if isinstance(value, AssertionType):
            return value
        if isinstance(value, str):
            try:
                return AssertionType(value)
            except ValueError as exc:
                msg = f"unknown assertion_type: {value}"
                raise ValueError(msg) from exc
        msg = "assertion_type must be a string"
        raise TypeError(msg)

    @field_validator("target")
    @classmethod
    def validate_target(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not TARGET_PATTERN.fullmatch(normalized):
            msg = "target must be a dotted JSON path or safe identifier"
            raise ValueError(msg)
        return normalized

    @field_validator("expected")
    @classmethod
    def validate_expected_json(cls, value: object) -> object:
        ensure_json_compatible(value, field_name="expected")
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="assertion.metadata")
        return value

    @model_validator(mode="after")
    def validate_assertion_configuration(self) -> Self:
        if self.assertion_type in {
            AssertionType.RESULT_FIELD_EQUALS,
            AssertionType.RESULT_NUMERIC_RANGE,
        } and not self.target:
            msg = f"{self.assertion_type.value} requires target"
            raise ValueError(msg)
        if self.assertion_type is AssertionType.RESULT_NUMERIC_RANGE:
            if not isinstance(self.expected, dict):
                msg = "RESULT_NUMERIC_RANGE expected value must be an object"
                raise ValueError(msg)
            allowed = {"min", "max"}
            if not set(self.expected).issubset(allowed) or not self.expected:
                msg = "RESULT_NUMERIC_RANGE expected value must contain min and/or max"
                raise ValueError(msg)
            for key, value in self.expected.items():
                if key in allowed and not isinstance(value, int | float):
                    msg = "RESULT_NUMERIC_RANGE bounds must be numeric"
                    raise ValueError(msg)
        return self


class EvaluationTestCase(SentinelBaseModel):
    """One deterministic scenario inside an evaluation dataset."""

    test_case_id: str
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2_000)
    task: JsonObject
    assertions: list[EvaluationAssertion] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    timeout_ms: int | None = Field(default=None, ge=1_000, le=900_000)
    enabled: bool = True
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("test_case_id")
    @classmethod
    def validate_test_case_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="test_case_id")

    @field_validator("task", "metadata")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        field_name = getattr(info, "field_name", "json field")
        ensure_json_compatible(value, field_name=field_name)
        _validate_safe_metadata(value, field_name=field_name)
        return value

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        return [validate_safe_identifier(item, field_name="tag") for item in value]

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        assertion_ids = [assertion.assertion_id for assertion in self.assertions]
        if len(assertion_ids) != len(set(assertion_ids)):
            msg = f"duplicate assertion IDs in test case: {self.test_case_id}"
            raise ValueError(msg)
        if "agent_id" not in self.task or "input" not in self.task:
            msg = "task must include agent_id and input"
            raise ValueError(msg)
        if not isinstance(self.task.get("agent_id"), str):
            msg = "task.agent_id must be a string"
            raise ValueError(msg)
        if not isinstance(self.task.get("input"), dict):
            msg = "task.input must be an object"
            raise ValueError(msg)
        _reject_executable_text(self.task)
        return self


class EvaluationDataset(SentinelBaseModel):
    """Versioned collection of deterministic evaluation test cases."""

    dataset_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2_000)
    test_cases: list[EvaluationTestCase] = Field(min_length=1)
    created_at: datetime = Field(default_factory=utc_now)
    content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("dataset_id")
    @classmethod
    def validate_dataset_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="dataset_id")

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str | None) -> str | None:
        if value is not None and not FINGERPRINT_PATTERN.fullmatch(value):
            msg = "content_hash must use sha256:<64 lowercase hex>"
            raise ValueError(msg)
        return value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="dataset.metadata")
        return value

    @model_validator(mode="after")
    def validate_unique_cases(self) -> Self:
        case_ids = [test_case.test_case_id for test_case in self.test_cases]
        if len(case_ids) != len(set(case_ids)):
            msg = f"duplicate test-case IDs in dataset: {self.dataset_id}"
            raise ValueError(msg)
        return self


class EvaluationSuite(SentinelBaseModel):
    """A named suite referencing one or more local evaluation datasets."""

    suite_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2_000)
    dataset_references: list[str] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    required_pass_rate: float = Field(default=100.0, ge=0.0, le=100.0)
    fail_on_critical_regression: bool = True
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("suite_id")
    @classmethod
    def validate_suite_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="suite_id")

    @field_validator("dataset_references")
    @classmethod
    def validate_dataset_references(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for reference in value:
            if reference.startswith("/") or ".." in reference.split("/"):
                msg = "dataset references must be project-relative without traversal"
                raise ValueError(msg)
            if not reference.endswith((".json", ".yaml", ".yml")):
                msg = "dataset references must point to .json, .yaml, or .yml files"
                raise ValueError(msg)
            normalized.append(reference)
        if len(normalized) != len(set(normalized)):
            msg = "suite contains duplicate dataset references"
            raise ValueError(msg)
        return normalized

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        return [validate_safe_identifier(item, field_name="tag") for item in value]

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="suite.metadata")
        return value


class AssertionResult(SentinelBaseModel):
    """Persisted result of one deterministic assertion."""

    assertion_result_id: str
    assertion_id: str
    assertion_type: AssertionType
    status: AssertionStatus
    expected: object
    actual: object
    message: str = Field(max_length=2_000)
    evidence_references: list[str] = Field(default_factory=list)
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("assertion_result_id", "assertion_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("expected", "actual")
    @classmethod
    def validate_json_values(cls, value: object, info: object) -> object:
        field_name = getattr(info, "field_name", "json value")
        ensure_json_compatible(value, field_name=field_name)
        return value

    @field_validator("evidence_references")
    @classmethod
    def validate_evidence_references(cls, value: list[str]) -> list[str]:
        return [validate_safe_identifier(item, field_name="evidence_reference") for item in value]

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="assertion result timestamp")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="assertion_result.metadata")
        return value

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        return self


class EvaluationCaseResult(SentinelBaseModel):
    """Persisted result for one evaluated test case."""

    case_result_id: str
    evaluation_run_id: str
    test_case_id: str
    run_id: str | None = None
    trace_id: str | None = None
    status: EvaluationCaseStatus
    outcome: EvaluationOutcome
    assertion_results: list[AssertionResult] = Field(default_factory=list)
    passed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    result_fingerprint: str
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("case_result_id", "evaluation_run_id", "test_case_id", "run_id", "trace_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="case result timestamp")

    @field_validator("result_fingerprint")
    @classmethod
    def validate_fingerprint(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="result_fingerprint")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="case_result.metadata")
        return value

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        if self.passed_count + self.failed_count + self.error_count != len(
            self.assertion_results
        ):
            msg = "assertion counts must match assertion_results"
            raise ValueError(msg)
        return self


class EvaluationRun(SentinelBaseModel):
    """Persisted suite evaluation run summary."""

    evaluation_run_id: str
    suite_id: str
    suite_version: str
    dataset_hashes: list[str]
    status: EvaluationRunStatus
    outcome: EvaluationOutcome
    total_cases: int = Field(ge=0)
    passed_cases: int = Field(ge=0)
    failed_cases: int = Field(ge=0)
    error_cases: int = Field(ge=0)
    blocked_cases: int = Field(ge=0)
    total_assertions: int = Field(ge=0)
    passed_assertions: int = Field(ge=0)
    failed_assertions: int = Field(ge=0)
    error_assertions: int = Field(ge=0)
    score: float = Field(ge=0.0, le=100.0)
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    environment_fingerprint: str
    configuration_fingerprint: str
    baseline_id: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("evaluation_run_id", "suite_id", "baseline_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("dataset_hashes")
    @classmethod
    def validate_dataset_hashes(cls, value: list[str]) -> list[str]:
        return [validate_fingerprint(item, field_name="dataset_hash") for item in value]

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="evaluation run timestamp")

    @field_validator("environment_fingerprint", "configuration_fingerprint")
    @classmethod
    def validate_fingerprints(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "fingerprint")
        return validate_fingerprint(value, field_name=field_name)

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="evaluation_run.metadata")
        return value

    @model_validator(mode="after")
    def validate_run_counts(self) -> Self:
        if self.passed_cases + self.failed_cases + self.error_cases + self.blocked_cases > (
            self.total_cases
        ):
            msg = "case counts must not exceed total_cases"
            raise ValueError(msg)
        if self.completed_at is not None:
            if self.completed_at < self.started_at:
                msg = "completed_at must not precede started_at"
                raise ValueError(msg)
            if self.duration_ms is None:
                msg = "completed evaluation runs require duration_ms"
                raise ValueError(msg)
        return self


class BaselineCaseSnapshot(SentinelBaseModel):
    """Compact immutable baseline snapshot for one test case."""

    test_case_id: str
    outcome: EvaluationOutcome
    result_fingerprint: str
    assertion_fingerprints: list[str]
    duration_ms: int = Field(ge=0)
    run_status: str
    policy_outcomes: list[str] = Field(default_factory=list)
    tool_call_summary: list[JsonObject] = Field(default_factory=list)
    evidence_summary: list[JsonObject] = Field(default_factory=list)

    @field_validator("test_case_id")
    @classmethod
    def validate_case_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="test_case_id")

    @field_validator("outcome", mode="before")
    @classmethod
    def validate_outcome(cls, value: object) -> EvaluationOutcome:
        return _parse_enum(value, EvaluationOutcome, field_name="outcome")

    @field_validator("result_fingerprint")
    @classmethod
    def validate_result_fingerprint(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="result_fingerprint")

    @field_validator("assertion_fingerprints")
    @classmethod
    def validate_assertion_fingerprints(cls, value: list[str]) -> list[str]:
        return [
            validate_fingerprint(item, field_name="assertion_fingerprint")
            for item in value
        ]

    @field_validator("tool_call_summary", "evidence_summary")
    @classmethod
    def validate_summary_json(cls, value: list[JsonObject], info: object) -> list[JsonObject]:
        field_name = getattr(info, "field_name", "summary")
        for item in value:
            ensure_json_compatible(item, field_name=field_name)
        return value


class BaselineSnapshot(SentinelBaseModel):
    """Explicit immutable baseline snapshot for a completed suite evaluation."""

    baseline_id: str
    suite_id: str
    suite_version: str
    source_evaluation_run_id: str
    status: BaselineStatus
    created_by: str
    reason: str = Field(min_length=1, max_length=1_000)
    created_at: datetime
    content_hash: str
    case_snapshots: list[BaselineCaseSnapshot] = Field(default_factory=list)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("baseline_id", "suite_id", "source_evaluation_run_id", "created_by")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="baseline.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_metadata(value, field_name="baseline.metadata")
        return value


class RegressionCaseComparison(SentinelBaseModel):
    """Deterministic comparison for one test case."""

    test_case_id: str
    baseline_outcome: EvaluationOutcome | None
    current_outcome: EvaluationOutcome | None
    status: RegressionStatus
    severity: RegressionSeverity
    changed_assertions: list[str] = Field(default_factory=list)
    baseline_result_fingerprint: str | None = None
    current_result_fingerprint: str | None = None
    baseline_duration_ms: int | None = Field(default=None, ge=0)
    current_duration_ms: int | None = Field(default=None, ge=0)
    message: str = Field(max_length=2_000)

    @field_validator("test_case_id")
    @classmethod
    def validate_case_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="test_case_id")

    @field_validator("baseline_outcome", "current_outcome", mode="before")
    @classmethod
    def validate_optional_outcome(cls, value: object) -> EvaluationOutcome | None:
        if value is None:
            return None
        return _parse_enum(value, EvaluationOutcome, field_name="outcome")

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> RegressionStatus:
        return _parse_enum(value, RegressionStatus, field_name="status")

    @field_validator("severity", mode="before")
    @classmethod
    def validate_severity(cls, value: object) -> RegressionSeverity:
        return _parse_enum(value, RegressionSeverity, field_name="severity")

    @field_validator("baseline_result_fingerprint", "current_result_fingerprint")
    @classmethod
    def validate_optional_fingerprints(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        field_name = getattr(info, "field_name", "fingerprint")
        return validate_fingerprint(value, field_name=field_name)

    @field_validator("changed_assertions")
    @classmethod
    def validate_changed_assertions(cls, value: list[str]) -> list[str]:
        return [validate_safe_identifier(item, field_name="assertion_id") for item in value]


class RegressionComparison(SentinelBaseModel):
    """Persisted suite-vs-baseline regression comparison."""

    regression_comparison_id: str
    baseline_id: str
    current_evaluation_run_id: str
    status: RegressionStatus
    severity: RegressionSeverity
    total_cases: int = Field(ge=0)
    unchanged_cases: int = Field(ge=0)
    improved_cases: int = Field(ge=0)
    regressed_cases: int = Field(ge=0)
    incomparable_cases: int = Field(ge=0)
    case_comparisons: list[RegressionCaseComparison]
    created_at: datetime
    content_hash: str

    @field_validator("regression_comparison_id", "baseline_id", "current_evaluation_run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> RegressionStatus:
        return _parse_enum(value, RegressionStatus, field_name="status")

    @field_validator("severity", mode="before")
    @classmethod
    def validate_severity(cls, value: object) -> RegressionSeverity:
        return _parse_enum(value, RegressionSeverity, field_name="severity")

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="regression.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="content_hash")

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        counted = (
            self.unchanged_cases
            + self.improved_cases
            + self.regressed_cases
            + self.incomparable_cases
        )
        if counted != self.total_cases:
            msg = "regression case counts must equal total_cases"
            raise ValueError(msg)
        if counted != len(self.case_comparisons):
            msg = "case_comparisons length must match total_cases"
            raise ValueError(msg)
        return self


class AuditRecord(SentinelBaseModel):
    """Safe audit row included in run artifact collection."""

    audit_event_id: int = Field(ge=1)
    event_type: str
    severity: str
    message: str
    details: JsonObject
    created_at: datetime

    @field_validator("details")
    @classmethod
    def validate_details(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="audit.details")
        return value

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="audit.created_at")


class RunEvaluationContext(SentinelBaseModel):
    """Read-only artifact bundle used by assertion handlers."""

    run_summary: RunSummary
    task_evaluation: TaskEvaluation | None
    tool_calls: list[ToolExecutionRecord]
    evidence: list[ToolEvidence]
    policy_decisions: list[PolicyDecision]
    approval_requests: list[ApprovalRequest]
    approval_decisions: list[ApprovalDecision]
    approval_executions: list[ApprovalExecutionRecord]
    trace: TraceRecord | None
    trace_spans: list[TraceSpan]
    trace_events: list[TraceEvent]
    audit_events: list[AuditRecord]


class EvaluationTraceEvent(SentinelBaseModel):
    """Evaluation-lifecycle event recorded outside child run traces."""

    evaluation_trace_event_id: str
    evaluation_run_id: str
    sequence_number: int = Field(gt=0)
    event_type: str
    severity: str
    message: str = Field(min_length=1, max_length=1_000)
    attributes: JsonObject = Field(default_factory=dict)
    occurred_at: datetime

    @field_validator("evaluation_trace_event_id", "evaluation_run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("attributes")
    @classmethod
    def validate_attributes(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="attributes")
        return value

    @field_validator("occurred_at", mode="before")
    @classmethod
    def validate_occurred_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="occurred_at")


def validate_fingerprint(value: str, *, field_name: str) -> str:
    """Validate canonical SHA-256 fingerprint strings."""
    if not FINGERPRINT_PATTERN.fullmatch(value):
        msg = f"{field_name} must use sha256:<64 lowercase hex>"
        raise ValueError(msg)
    return value


def _parse_enum(value: object, enum_type: type[EnumT], *, field_name: str) -> EnumT:
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError as exc:
            msg = f"unknown {field_name}: {value}"
            raise ValueError(msg) from exc
    msg = f"{field_name} must be a string"
    raise TypeError(msg)


def _validate_safe_metadata(value: object, *, field_name: str) -> None:
    """Reject obvious secrets, absolute paths, and oversized metadata."""
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 16_384:
        msg = f"{field_name} exceeds safe metadata size"
        raise ValueError(msg)
    _walk_metadata(value, field_name=field_name)


def _walk_metadata(value: object, *, field_name: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = key.lower()
            if any(part in lowered for part in SECRET_KEY_PARTS):
                msg = f"{field_name} contains a secret-like key"
                raise ValueError(msg)
            _walk_metadata(item, field_name=field_name)
    elif isinstance(value, list):
        for item in value:
            _walk_metadata(item, field_name=field_name)
    elif isinstance(value, str):
        if value.startswith("/") or value.startswith("~"):
            msg = f"{field_name} must not contain absolute paths"
            raise ValueError(msg)
        if "${" in value or "$(" in value:
            msg = f"{field_name} must not contain interpolation syntax"
            raise ValueError(msg)


def _reject_executable_text(value: object) -> None:
    encoded = json.dumps(value, sort_keys=True)
    blocked = ("eval(", "exec(", "subprocess", "__import__", "importlib", "#!")
    if any(pattern in encoded for pattern in blocked):
        msg = "evaluation task payload must not contain executable code markers"
        raise ValueError(msg)
