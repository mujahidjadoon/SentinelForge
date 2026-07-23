"""Strict Phase 7 release qualification models."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Self, TypeVar

from pydantic import Field, field_validator, model_validator

from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.enums import (
    BuildCandidateStatus,
    QualificationComparisonSeverity,
    QualificationComparisonStatus,
    QualificationRuleSeverity,
    QualificationRuleStatus,
    QualificationRuleType,
    QualificationRunStatus,
    ReleaseProfileStatus,
    ReleaseQualificationDecision,
)
from sentinelforge.models.json import ensure_json_compatible, json_dumps_canonical

FINGERPRINT_PATTERN = re.compile(r"^sha256:[a-f0-9]{64}$")
VERSION_PATTERN = re.compile(r"^[A-Za-z0-9_.:+-]{1,80}$")
SOURCE_REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,256}$")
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


class BuildCandidate(SentinelBaseModel):
    """Immutable build candidate qualified by Phase 7."""

    build_candidate_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2_000)
    status: BuildCandidateStatus = BuildCandidateStatus.READY
    sentinelforge_version: str = Field(min_length=1, max_length=80)
    database_schema_version: int = Field(gt=0)
    environment_fingerprint: str
    configuration_fingerprint: str
    policy_set_id: str
    policy_version: str
    policy_hash: str
    source_reference: str = Field(min_length=1, max_length=256)
    created_by: str
    created_at: datetime
    content_hash: str
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("build_candidate_id", "policy_set_id", "created_by")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("version", "sentinelforge_version", "policy_version")
    @classmethod
    def validate_versions(cls, value: str, info: object) -> str:
        if not VERSION_PATTERN.fullmatch(value.strip()):
            field_name = getattr(info, "field_name", "version")
            msg = f"{field_name} contains unsupported characters"
            raise ValueError(msg)
        return value.strip()

    @field_validator(
        "environment_fingerprint",
        "configuration_fingerprint",
        "policy_hash",
        "content_hash",
    )
    @classmethod
    def validate_fingerprints(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "fingerprint")
        return validate_fingerprint(value, field_name=field_name)

    @field_validator("source_reference")
    @classmethod
    def validate_source_reference(cls, value: str) -> str:
        normalized = value.strip()
        if normalized.startswith("/") or ".." in normalized.split("/"):
            msg = "source_reference must be informational and project-relative if path-like"
            raise ValueError(msg)
        if not SOURCE_REFERENCE_PATTERN.fullmatch(normalized):
            msg = "source_reference contains unsupported characters"
            raise ValueError(msg)
        _reject_sensitive_text(normalized, field_name="source_reference")
        return normalized

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="candidate.created_at")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        validate_safe_json(value, field_name="candidate.metadata")
        return value


class QualificationRule(SentinelBaseModel):
    """One typed deterministic release qualification rule."""

    rule_id: str
    rule_type: QualificationRuleType
    description: str = Field(min_length=1, max_length=1_000)
    severity: QualificationRuleSeverity
    required: bool = True
    parameters: JsonObject = Field(default_factory=dict)
    review_on_failure: bool = False
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("rule_id")
    @classmethod
    def validate_rule_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="rule_id")

    @field_validator("rule_type", mode="before")
    @classmethod
    def validate_rule_type(cls, value: object) -> QualificationRuleType:
        return parse_enum(value, QualificationRuleType, field_name="rule_type")

    @field_validator("severity", mode="before")
    @classmethod
    def validate_severity(cls, value: object) -> QualificationRuleSeverity:
        return parse_enum(value, QualificationRuleSeverity, field_name="severity")

    @field_validator("parameters", "metadata")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        field_name = getattr(info, "field_name", "json field")
        validate_safe_json(value, field_name=field_name)
        return value

    @model_validator(mode="after")
    def validate_rule_configuration(self) -> Self:
        validate_rule_parameters(self.rule_type, self.parameters)
        if self.severity is QualificationRuleSeverity.CRITICAL and self.review_on_failure:
            msg = "critical rules cannot use review_on_failure"
            raise ValueError(msg)
        if self.severity is QualificationRuleSeverity.BLOCKING and self.review_on_failure:
            msg = "blocking rules cannot use review_on_failure"
            raise ValueError(msg)
        return self


class ReleaseProfile(SentinelBaseModel):
    """Versioned release profile loaded explicitly from local YAML or JSON."""

    profile_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2_000)
    status: ReleaseProfileStatus = ReleaseProfileStatus.ACTIVE
    required_suites: list[str] = Field(min_length=1)
    rules: list[QualificationRule] = Field(min_length=1)
    required_pass_rate: float = Field(default=100.0, ge=0.0, le=100.0)
    allow_manual_review: bool = True
    fail_on_rule_error: bool = True
    created_at: datetime
    content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("profile_id")
    @classmethod
    def validate_profile_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="profile_id")

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        if not VERSION_PATTERN.fullmatch(value.strip()):
            msg = "release profile version contains unsupported characters"
            raise ValueError(msg)
        return value.strip()

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> ReleaseProfileStatus:
        return parse_enum(value, ReleaseProfileStatus, field_name="status")

    @field_validator("required_suites")
    @classmethod
    def validate_required_suites(cls, value: list[str]) -> list[str]:
        suites = [
            validate_safe_identifier(item.strip().lower(), field_name="required_suite")
            for item in value
        ]
        if len(suites) != len(set(suites)):
            msg = "release profile contains duplicate required_suites"
            raise ValueError(msg)
        return suites

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="release_profile.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_fingerprint(value, field_name="content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        validate_safe_json(value, field_name="release_profile.metadata")
        return value

    @model_validator(mode="after")
    def validate_unique_rules(self) -> Self:
        rule_ids = [rule.rule_id for rule in self.rules]
        if len(rule_ids) != len(set(rule_ids)):
            msg = "release profile contains duplicate rule IDs"
            raise ValueError(msg)
        return self


class QualificationRun(SentinelBaseModel):
    """Persisted release qualification run."""

    qualification_run_id: str
    build_candidate_id: str
    profile_id: str
    profile_version: str
    status: QualificationRunStatus
    decision: ReleaseQualificationDecision | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    error: str | None = Field(default=None, max_length=1_000)
    qualification_content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("qualification_run_id", "build_candidate_id", "profile_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("profile_version")
    @classmethod
    def validate_profile_version(cls, value: str) -> str:
        if not VERSION_PATTERN.fullmatch(value.strip()):
            msg = "profile_version contains unsupported characters"
            raise ValueError(msg)
        return value.strip()

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> QualificationRunStatus:
        return parse_enum(value, QualificationRunStatus, field_name="status")

    @field_validator("decision", mode="before")
    @classmethod
    def validate_decision(cls, value: object) -> ReleaseQualificationDecision | None:
        if value is None:
            return None
        return parse_enum(value, ReleaseQualificationDecision, field_name="decision")

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="qualification timestamp")

    @field_validator("qualification_content_hash")
    @classmethod
    def validate_optional_hash(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_fingerprint(value, field_name="qualification_content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        validate_safe_json(value, field_name="qualification_run.metadata")
        return value


class QualificationInputRecord(SentinelBaseModel):
    """Compact immutable summary of one qualification input source."""

    qualification_input_id: str
    qualification_run_id: str
    input_type: str
    source_id: str
    source_hash: str
    summary: JsonObject
    collected_at: datetime

    @field_validator("qualification_input_id", "qualification_run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("input_type")
    @classmethod
    def validate_input_type(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="input_type")

    @field_validator("source_id")
    @classmethod
    def validate_source_id(cls, value: str) -> str:
        normalized = value.strip()
        if not SOURCE_REFERENCE_PATTERN.fullmatch(normalized):
            msg = "source_id contains unsupported characters"
            raise ValueError(msg)
        return normalized

    @field_validator("source_hash")
    @classmethod
    def validate_source_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="source_hash")

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: JsonObject) -> JsonObject:
        validate_safe_json(value, field_name="qualification_input.summary", max_bytes=16_384)
        return value

    @field_validator("collected_at", mode="before")
    @classmethod
    def validate_collected_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="qualification_input.collected_at")


class QualificationRuleResult(SentinelBaseModel):
    """Persisted result of one release qualification rule."""

    rule_result_id: str
    qualification_run_id: str
    rule_id: str
    rule_type: QualificationRuleType
    status: QualificationRuleStatus
    severity: QualificationRuleSeverity
    expected: object
    actual: object
    message: str = Field(min_length=1, max_length=2_000)
    evidence_references: list[str] = Field(default_factory=list)
    started_at: datetime
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    result_fingerprint: str

    @field_validator("rule_result_id", "qualification_run_id", "rule_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("rule_type", mode="before")
    @classmethod
    def validate_rule_type(cls, value: object) -> QualificationRuleType:
        return parse_enum(value, QualificationRuleType, field_name="rule_type")

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> QualificationRuleStatus:
        return parse_enum(value, QualificationRuleStatus, field_name="status")

    @field_validator("severity", mode="before")
    @classmethod
    def validate_severity(cls, value: object) -> QualificationRuleSeverity:
        return parse_enum(value, QualificationRuleSeverity, field_name="severity")

    @field_validator("expected", "actual")
    @classmethod
    def validate_json_values(cls, value: object, info: object) -> object:
        field_name = getattr(info, "field_name", "json value")
        ensure_json_compatible(value, field_name=field_name)
        _validate_json_size(value, field_name=field_name, max_bytes=4_096)
        return value

    @field_validator("evidence_references")
    @classmethod
    def validate_evidence_references(cls, value: list[str]) -> list[str]:
        return [
            validate_safe_identifier(item.strip().lower(), field_name="evidence_reference")
            for item in value
        ]

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="rule_result timestamp")

    @field_validator("result_fingerprint")
    @classmethod
    def validate_result_fingerprint(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="result_fingerprint")

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        if self.completed_at < self.started_at:
            msg = "completed_at must not precede started_at"
            raise ValueError(msg)
        return self


class QualificationManifest(SentinelBaseModel):
    """Immutable hash-backed release qualification manifest."""

    manifest_id: str
    qualification_run_id: str
    build_candidate_id: str
    profile_id: str
    profile_version: str
    decision: ReleaseQualificationDecision
    qualification_content_hash: str
    build_candidate_hash: str
    release_profile_hash: str
    evaluation_runs_hash: str
    baseline_hash: str
    regression_hash: str
    policy_hash: str
    configuration_fingerprint: str
    environment_fingerprint: str
    database_schema_version: int = Field(gt=0)
    rule_result_fingerprints: list[str]
    created_at: datetime
    manifest_hash: str

    @field_validator("manifest_id", "qualification_run_id", "build_candidate_id", "profile_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("decision", mode="before")
    @classmethod
    def validate_decision(cls, value: object) -> ReleaseQualificationDecision:
        return parse_enum(value, ReleaseQualificationDecision, field_name="decision")

    @field_validator(
        "qualification_content_hash",
        "build_candidate_hash",
        "release_profile_hash",
        "evaluation_runs_hash",
        "baseline_hash",
        "regression_hash",
        "policy_hash",
        "configuration_fingerprint",
        "environment_fingerprint",
        "manifest_hash",
    )
    @classmethod
    def validate_hashes(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "fingerprint")
        return validate_fingerprint(value, field_name=field_name)

    @field_validator("rule_result_fingerprints")
    @classmethod
    def validate_rule_hashes(cls, value: list[str]) -> list[str]:
        return [validate_fingerprint(item, field_name="rule_result_fingerprint") for item in value]

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="manifest.created_at")


class QualificationComparison(SentinelBaseModel):
    """Persisted semantic comparison between two qualification runs."""

    comparison_id: str
    previous_qualification_run_id: str
    current_qualification_run_id: str
    status: QualificationComparisonStatus
    severity: QualificationComparisonSeverity
    previous_decision: ReleaseQualificationDecision
    current_decision: ReleaseQualificationDecision
    changed_rules: list[str] = Field(default_factory=list)
    added_failures: list[str] = Field(default_factory=list)
    resolved_failures: list[str] = Field(default_factory=list)
    changed_inputs: list[str] = Field(default_factory=list)
    created_at: datetime
    content_hash: str

    @field_validator(
        "comparison_id",
        "previous_qualification_run_id",
        "current_qualification_run_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> QualificationComparisonStatus:
        return parse_enum(value, QualificationComparisonStatus, field_name="status")

    @field_validator("severity", mode="before")
    @classmethod
    def validate_severity(cls, value: object) -> QualificationComparisonSeverity:
        return parse_enum(value, QualificationComparisonSeverity, field_name="severity")

    @field_validator("previous_decision", "current_decision", mode="before")
    @classmethod
    def validate_decisions(cls, value: object) -> ReleaseQualificationDecision:
        return parse_enum(value, ReleaseQualificationDecision, field_name="decision")

    @field_validator("changed_rules", "added_failures", "resolved_failures", "changed_inputs")
    @classmethod
    def validate_string_lists(cls, value: list[str]) -> list[str]:
        return [item.strip()[:256] for item in value]

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="comparison.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="content_hash")


class QualificationTraceEvent(SentinelBaseModel):
    """Qualification lifecycle trace event."""

    qualification_trace_event_id: str
    qualification_run_id: str
    sequence_number: int = Field(gt=0)
    event_type: str
    severity: str
    message: str = Field(min_length=1, max_length=1_000)
    attributes: JsonObject = Field(default_factory=dict)
    occurred_at: datetime

    @field_validator("qualification_trace_event_id", "qualification_run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("event_type")
    @classmethod
    def validate_event_type(cls, value: str) -> str:
        if not value or len(value) > 120:
            msg = "event_type must be a non-empty bounded string"
            raise ValueError(msg)
        return value

    @field_validator("severity")
    @classmethod
    def validate_severity_text(cls, value: str) -> str:
        if value not in {"info", "warning", "error", "critical"}:
            msg = "trace event severity must be info, warning, error, or critical"
            raise ValueError(msg)
        return value

    @field_validator("attributes")
    @classmethod
    def validate_attributes(cls, value: JsonObject) -> JsonObject:
        validate_safe_json(value, field_name="qualification_trace.attributes")
        return value

    @field_validator("occurred_at", mode="before")
    @classmethod
    def validate_occurred_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="qualification_trace.occurred_at")


def validate_fingerprint(value: str, *, field_name: str) -> str:
    """Validate canonical SHA-256 fingerprint strings."""
    if not FINGERPRINT_PATTERN.fullmatch(value):
        msg = f"{field_name} must use sha256:<64 lowercase hex>"
        raise ValueError(msg)
    return value


def parse_enum(value: object, enum_type: type[EnumT], *, field_name: str) -> EnumT:
    """Parse a string enum value with consistent error messages."""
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


def validate_safe_json(value: JsonObject, *, field_name: str, max_bytes: int = 16_384) -> None:
    """Reject unsafe or oversized profile/candidate metadata."""
    ensure_json_compatible(value, field_name=field_name)
    _validate_json_size(value, field_name=field_name, max_bytes=max_bytes)
    _walk_json(value, field_name=field_name)


def validate_rule_parameters(rule_type: QualificationRuleType, parameters: JsonObject) -> None:
    """Validate parameters for a typed release qualification rule."""
    allowed = _allowed_parameters(rule_type)
    unknown = sorted(set(parameters) - set(allowed))
    if unknown:
        msg = f"{rule_type.value} has unknown parameters: {', '.join(unknown)}"
        raise ValueError(msg)
    for key, validator_name in allowed.items():
        if key not in parameters:
            if validator_name.endswith("?"):
                continue
            msg = f"{rule_type.value} requires parameter: {key}"
            raise ValueError(msg)
        value = parameters[key]
        validator = validator_name.removesuffix("?")
        _validate_parameter_value(key, value, validator)


def _allowed_parameters(rule_type: QualificationRuleType) -> dict[str, str]:
    suite_optional = {"suite_id": "identifier?"}
    no_params: dict[str, str] = {}
    mapping: dict[QualificationRuleType, dict[str, str]] = {
        QualificationRuleType.REQUIRED_SUITE_PRESENT: {"suite_id": "identifier"},
        QualificationRuleType.REQUIRED_SUITE_PASSED: {"suite_id": "identifier"},
        QualificationRuleType.MINIMUM_SUITE_SCORE: {**suite_optional, "minimum_score": "score"},
        QualificationRuleType.NO_FAILED_CASES: suite_optional,
        QualificationRuleType.NO_ERROR_CASES: suite_optional,
        QualificationRuleType.NO_BLOCKED_CASES: suite_optional,
        QualificationRuleType.ACTIVE_BASELINE_REQUIRED: suite_optional,
        QualificationRuleType.BASELINE_VERSION_MATCHES: {
            **suite_optional,
            "suite_version": "version?",
        },
        QualificationRuleType.NO_CRITICAL_REGRESSION: suite_optional,
        QualificationRuleType.NO_WARNING_REGRESSION: suite_optional,
        QualificationRuleType.MAXIMUM_REGRESSED_CASES: {
            **suite_optional,
            "maximum_count": "nonnegative_int",
        },
        QualificationRuleType.MAXIMUM_INCOMPARABLE_CASES: {
            **suite_optional,
            "maximum_count": "nonnegative_int",
        },
        QualificationRuleType.REQUIRED_ASSERTION_TYPE_PASSED: {
            **suite_optional,
            "assertion_type": "upper_identifier",
        },
        QualificationRuleType.REQUIRED_TEST_CASE_PASSED: {
            **suite_optional,
            "test_case_id": "identifier",
        },
        QualificationRuleType.REQUIRED_EVIDENCE_PRESENT: {
            **suite_optional,
            "evidence_reference": "identifier?",
        },
        QualificationRuleType.MINIMUM_EVIDENCE_COUNT: {
            **suite_optional,
            "minimum_count": "positive_int",
        },
        QualificationRuleType.TRACE_INTEGRITY_REQUIRED: suite_optional,
        QualificationRuleType.AUDIT_INTEGRITY_REQUIRED: suite_optional,
        QualificationRuleType.POLICY_VERSION_ALLOWED: {"allowed_versions": "string_list"},
        QualificationRuleType.POLICY_HASH_ALLOWED: {"allowed_hashes": "hash_list"},
        QualificationRuleType.CONFIGURATION_FINGERPRINT_ALLOWED: {
            "allowed_fingerprints": "hash_list"
        },
        QualificationRuleType.ENVIRONMENT_FINGERPRINT_ALLOWED: {
            "allowed_fingerprints": "hash_list"
        },
        QualificationRuleType.DATABASE_SCHEMA_VERSION_EQUALS: {"expected_version": "positive_int"},
        QualificationRuleType.SENTINELFORGE_VERSION_EQUALS: {"expected_version": "version"},
        QualificationRuleType.NO_PENDING_APPROVALS: no_params,
        QualificationRuleType.NO_UNRESOLVED_APPROVAL_EXECUTIONS: no_params,
        QualificationRuleType.NO_SECURITY_VIOLATIONS: suite_optional,
        QualificationRuleType.NO_UNEXPECTED_SIDE_EFFECTS: suite_optional,
        QualificationRuleType.MAXIMUM_EVALUATION_AGE: {"maximum_age_hours": "positive_int"},
        QualificationRuleType.MAXIMUM_QUALIFICATION_INPUT_AGE: {
            "maximum_age_hours": "positive_int"
        },
        QualificationRuleType.MANUAL_REVIEW_REQUIRED: {"reason": "text?"},
    }
    return mapping[rule_type]


def _validate_parameter_value(key: str, value: object, validator: str) -> None:
    if validator == "identifier":
        if not isinstance(value, str):
            msg = f"{key} must be a string"
            raise TypeError(msg)
        validate_safe_identifier(value.strip().lower(), field_name=key)
        return
    if validator == "upper_identifier":
        if not isinstance(value, str) or not re.fullmatch(r"^[A-Z0-9_]{1,120}$", value):
            msg = f"{key} must be an uppercase identifier"
            raise ValueError(msg)
        return
    if validator == "version":
        if not isinstance(value, str) or not VERSION_PATTERN.fullmatch(value.strip()):
            msg = f"{key} must be a safe version string"
            raise ValueError(msg)
        return
    if validator == "score":
        if not isinstance(value, int | float) or not 0 <= float(value) <= 100:
            msg = f"{key} must be a numeric score between 0 and 100"
            raise ValueError(msg)
        return
    if validator == "positive_int":
        if not isinstance(value, int) or value < 1:
            msg = f"{key} must be a positive integer"
            raise ValueError(msg)
        return
    if validator == "nonnegative_int":
        if not isinstance(value, int) or value < 0:
            msg = f"{key} must be a non-negative integer"
            raise ValueError(msg)
        return
    if validator == "hash_list":
        if not isinstance(value, list) or not value:
            msg = f"{key} must be a non-empty list"
            raise ValueError(msg)
        for item in value:
            if not isinstance(item, str):
                msg = f"{key} entries must be strings"
                raise TypeError(msg)
            validate_fingerprint(item, field_name=key)
        return
    if validator == "string_list":
        if (
            not isinstance(value, list)
            or not value
            or not all(isinstance(item, str) for item in value)
        ):
            msg = f"{key} must be a non-empty string list"
            raise ValueError(msg)
        return
    if validator == "text":
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            msg = f"{key} must be a bounded non-empty string"
            raise ValueError(msg)
        _reject_sensitive_text(value, field_name=key)
        return
    msg = f"unsupported parameter validator: {validator}"
    raise ValueError(msg)


def _validate_json_size(value: object, *, field_name: str, max_bytes: int) -> None:
    encoded = json_dumps_canonical(value)
    if len(encoded.encode("utf-8")) > max_bytes:
        msg = f"{field_name} exceeds configured safe JSON size"
        raise ValueError(msg)


def _walk_json(value: object, *, field_name: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = key.lower()
            if any(part in lowered for part in SECRET_KEY_PARTS):
                msg = f"{field_name} contains a secret-like key: {key}"
                raise ValueError(msg)
            _walk_json(item, field_name=field_name)
    elif isinstance(value, list):
        for item in value:
            _walk_json(item, field_name=field_name)
    elif isinstance(value, str):
        _reject_sensitive_text(value, field_name=field_name)


def _reject_sensitive_text(value: str, *, field_name: str) -> None:
    lowered = value.lower()
    if any(part in lowered for part in SECRET_KEY_PARTS):
        msg = f"{field_name} contains secret-like text"
        raise ValueError(msg)
    if value.startswith("/") or "\\users\\" in lowered or "/users/" in lowered:
        msg = f"{field_name} must not contain absolute personal paths"
        raise ValueError(msg)
