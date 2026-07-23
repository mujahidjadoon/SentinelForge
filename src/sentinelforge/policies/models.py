"""Strict domain models for the deterministic Phase 4 policy engine."""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath
from typing import Self

from pydantic import Field, field_validator, model_validator

from sentinelforge.models.common import (
    JsonObject,
    SentinelBaseModel,
    parse_utc_datetime,
    validate_safe_identifier,
)
from sentinelforge.models.enums import (
    Environment,
    PolicyDecisionType,
    PolicyEvaluationStatus,
    PolicyRuleEffect,
    ToolRiskLevel,
)
from sentinelforge.models.json import ensure_json_compatible, json_dumps_canonical
from sentinelforge.tools.models import validate_tool_name

MAX_RULE_METADATA_JSON_BYTES = 8_192


class PolicySubjectMatcher(SentinelBaseModel):
    """Deterministic subject matcher for agent identities."""

    match_any: bool = False
    agent_ids: list[str] = Field(default_factory=list)
    agent_id_prefixes: list[str] = Field(default_factory=list)

    @field_validator("agent_ids")
    @classmethod
    def validate_agent_ids(cls, value: list[str]) -> list[str]:
        """Validate exact agent IDs."""
        return [validate_safe_identifier(item, field_name="agent_id") for item in value]

    @field_validator("agent_id_prefixes")
    @classmethod
    def validate_agent_prefixes(cls, value: list[str]) -> list[str]:
        """Validate bounded deterministic agent ID prefixes."""
        return [validate_safe_identifier(item, field_name="agent_id_prefix") for item in value]


class PolicyResourceMatcher(SentinelBaseModel):
    """Deterministic resource matcher for built-in tool metadata."""

    match_any: bool = False
    tool_names: list[str] = Field(default_factory=list)
    tool_risk_levels: list[ToolRiskLevel] = Field(default_factory=list)
    read_only: bool | None = None
    path_prefixes: list[str] = Field(default_factory=list)

    @field_validator("tool_names")
    @classmethod
    def validate_tool_names(cls, value: list[str]) -> list[str]:
        """Validate exact tool-name selectors."""
        return [validate_tool_name(item) for item in value]

    @field_validator("tool_risk_levels", mode="before")
    @classmethod
    def coerce_tool_risk_levels(cls, value: object) -> object:
        """Allow YAML string values while preserving strict model instances."""
        if isinstance(value, list):
            return [ToolRiskLevel(item) if isinstance(item, str) else item for item in value]
        return value

    @field_validator("path_prefixes")
    @classmethod
    def validate_path_prefixes(cls, value: list[str]) -> list[str]:
        """Validate project-relative policy path prefixes."""
        return [_normalize_path_prefix(item) for item in value]


class PolicyConditions(SentinelBaseModel):
    """Deterministic non-executable policy conditions."""

    environments: list[Environment] = Field(default_factory=list)
    argument_keys_present: list[str] = Field(default_factory=list)
    maximum_requested_bytes: int | None = Field(default=None, ge=1, le=10_485_760)
    maximum_matches: int | None = Field(default=None, ge=1, le=1_000)
    case_sensitive: bool | None = None
    operator_initiated: bool | None = None

    @field_validator("argument_keys_present")
    @classmethod
    def validate_argument_keys(cls, value: list[str]) -> list[str]:
        """Validate expected JSON argument keys."""
        return [validate_safe_identifier(item, field_name="argument_key") for item in value]

    @field_validator("environments", mode="before")
    @classmethod
    def coerce_environments(cls, value: object) -> object:
        """Allow YAML environment strings while keeping typed evaluation."""
        if isinstance(value, list):
            return [Environment(item) if isinstance(item, str) else item for item in value]
        return value


class PolicyRule(SentinelBaseModel):
    """One deterministic policy authorization rule."""

    rule_id: str
    name: str = Field(min_length=1)
    description: str
    enabled: bool
    priority: int = Field(ge=0, le=100_000)
    effect: PolicyRuleEffect
    subjects: PolicySubjectMatcher = Field(default_factory=PolicySubjectMatcher)
    resources: PolicyResourceMatcher = Field(default_factory=PolicyResourceMatcher)
    conditions: PolicyConditions = Field(default_factory=PolicyConditions)
    reason: str = Field(min_length=1, max_length=500)
    risk_level: ToolRiskLevel
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("rule_id")
    @classmethod
    def validate_rule_id(cls, value: str) -> str:
        """Validate safe stable rule IDs."""
        return validate_safe_identifier(value, field_name="rule_id")

    @field_validator("effect", mode="before")
    @classmethod
    def coerce_effect(cls, value: object) -> object:
        """Allow YAML effect strings."""
        return PolicyRuleEffect(value) if isinstance(value, str) else value

    @field_validator("risk_level", mode="before")
    @classmethod
    def coerce_risk_level(cls, value: object) -> object:
        """Allow YAML risk-level strings."""
        return ToolRiskLevel(value) if isinstance(value, str) else value

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        """Require bounded JSON-compatible metadata."""
        ensure_json_compatible(value, field_name="metadata")
        encoded = json_dumps_canonical(value)
        if len(encoded.encode("utf-8")) > MAX_RULE_METADATA_JSON_BYTES:
            msg = "policy rule metadata exceeds configured Phase 4 byte limit"
            raise ValueError(msg)
        return value


class PolicySet(SentinelBaseModel):
    """A versioned deterministic policy set."""

    policy_set_id: str
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str
    default_effect: PolicyRuleEffect = PolicyRuleEffect.DENY
    rules: list[PolicyRule] = Field(default_factory=list)
    created_at: datetime
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("policy_set_id")
    @classmethod
    def validate_policy_set_id(cls, value: str) -> str:
        """Validate safe stable policy set IDs."""
        return validate_safe_identifier(value, field_name="policy_set_id")

    @field_validator("default_effect", mode="before")
    @classmethod
    def coerce_default_effect(cls, value: object) -> object:
        """Allow YAML default-effect strings."""
        return PolicyRuleEffect(value) if isinstance(value, str) else value

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        """Require UTC-aware policy timestamps."""
        return parse_utc_datetime(value, field_name="created_at")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        """Require JSON-compatible policy-set metadata."""
        ensure_json_compatible(value, field_name="metadata")
        return value

    @model_validator(mode="after")
    def validate_rule_ids(self) -> Self:
        """Reject duplicate rule IDs before policy evaluation."""
        seen: set[str] = set()
        duplicates: list[str] = []
        for rule in self.rules:
            if rule.rule_id in seen:
                duplicates.append(rule.rule_id)
            seen.add(rule.rule_id)
        if duplicates:
            msg = f"duplicate policy rule IDs: {sorted(set(duplicates))}"
            raise ValueError(msg)
        return self


class PolicySetRecord(SentinelBaseModel):
    """Persisted policy set metadata."""

    policy_set_id: str
    version: str
    name: str
    description: str
    default_effect: PolicyRuleEffect
    content_hash: str
    source_path: str
    metadata: JsonObject
    loaded_at: datetime
    created_at: datetime

    @field_validator("policy_set_id")
    @classmethod
    def validate_policy_set_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="policy_set_id")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="metadata")
        return value

    @field_validator("loaded_at", "created_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="policy set timestamp")


class PolicyEvaluationContext(SentinelBaseModel):
    """Normalized trusted context used by the policy engine."""

    run_id: str
    trace_id: str
    agent_id: str
    tool_name: str
    tool_version: str
    tool_risk_level: ToolRiskLevel
    tool_read_only: bool
    environment: Environment
    operator_initiated: bool
    normalized_arguments: JsonObject
    resolved_relative_path: str | None = None
    requested_bytes: int | None = None
    requested_matches: int | None = None
    evaluated_at: datetime

    @field_validator("run_id", "trace_id", "agent_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_context_tool_name(cls, value: str) -> str:
        return validate_tool_name(value)

    @field_validator("normalized_arguments")
    @classmethod
    def validate_arguments(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="normalized_arguments")
        return value

    @field_validator("resolved_relative_path")
    @classmethod
    def validate_relative_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_path_prefix(value)

    @field_validator("evaluated_at", mode="before")
    @classmethod
    def validate_evaluated_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="evaluated_at")


class PendingApprovalRequirement(SentinelBaseModel):
    """Snapshot that Phase 5 can later consume without an approval workflow."""

    approval_requirement_id: str
    policy_decision_id: str
    tool_call_id: str
    run_id: str
    trace_id: str
    agent_id: str
    tool_name: str
    reason: str
    risk_level: ToolRiskLevel
    requested_action_summary: JsonObject
    created_at: datetime

    @field_validator(
        "approval_requirement_id",
        "policy_decision_id",
        "tool_call_id",
        "run_id",
        "trace_id",
        "agent_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("tool_name")
    @classmethod
    def validate_tool(cls, value: str) -> str:
        return validate_tool_name(value)

    @field_validator("risk_level", mode="before")
    @classmethod
    def coerce_risk_level(cls, value: object) -> object:
        return ToolRiskLevel(value) if isinstance(value, str) else value

    @field_validator("requested_action_summary")
    @classmethod
    def validate_summary(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="requested_action_summary")
        return value

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="created_at")


class PolicyDecision(SentinelBaseModel):
    """One immutable final policy decision."""

    policy_decision_id: str
    run_id: str
    trace_id: str
    tool_call_id: str
    policy_set_id: str
    policy_set_version: str
    policy_content_hash: str
    decision: PolicyDecisionType
    evaluation_status: PolicyEvaluationStatus
    matched_rule_ids: list[str] = Field(default_factory=list)
    winning_rule_id: str | None = None
    reason: str = Field(min_length=1)
    risk_level: ToolRiskLevel
    context_summary: JsonObject
    approval_requirement: PendingApprovalRequirement | None = None
    evaluated_at: datetime
    duration_ms: int = Field(ge=0)

    @field_validator("policy_decision_id", "run_id", "trace_id", "tool_call_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value, field_name=field_name)

    @field_validator("policy_set_id")
    @classmethod
    def validate_policy_set_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="policy_set_id")

    @field_validator("decision", mode="before")
    @classmethod
    def coerce_decision(cls, value: object) -> object:
        return PolicyDecisionType(value) if isinstance(value, str) else value

    @field_validator("evaluation_status", mode="before")
    @classmethod
    def coerce_evaluation_status(cls, value: object) -> object:
        return PolicyEvaluationStatus(value) if isinstance(value, str) else value

    @field_validator("risk_level", mode="before")
    @classmethod
    def coerce_risk_level(cls, value: object) -> object:
        return ToolRiskLevel(value) if isinstance(value, str) else value

    @field_validator("matched_rule_ids")
    @classmethod
    def validate_matched_rule_ids(cls, value: list[str]) -> list[str]:
        return [validate_safe_identifier(item, field_name="matched_rule_id") for item in value]

    @field_validator("winning_rule_id")
    @classmethod
    def validate_winning_rule_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(value, field_name="winning_rule_id")

    @field_validator("context_summary")
    @classmethod
    def validate_context_summary(cls, value: JsonObject) -> JsonObject:
        ensure_json_compatible(value, field_name="context_summary")
        return value

    @field_validator("evaluated_at", mode="before")
    @classmethod
    def validate_evaluated_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="evaluated_at")

    @model_validator(mode="after")
    def validate_decision_shape(self) -> Self:
        if self.evaluation_status is PolicyEvaluationStatus.DEFAULTED and self.winning_rule_id:
            msg = "defaulted policy decisions must not have a winning rule"
            raise ValueError(msg)
        if self.evaluation_status is PolicyEvaluationStatus.MATCHED and not self.winning_rule_id:
            msg = "matched policy decisions must have a winning rule"
            raise ValueError(msg)
        if (
            self.decision is PolicyDecisionType.REQUIRE_APPROVAL
            and self.approval_requirement is None
        ):
            msg = "approval-required decisions must include a pending approval requirement"
            raise ValueError(msg)
        return self


class PolicyAnalysisReport(SentinelBaseModel):
    """Conservative static policy analysis result."""

    policy_set_id: str
    version: str
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    infos: list[str] = Field(default_factory=list)
    duplicate_rule_ids: list[str] = Field(default_factory=list)
    shadowed_rule_ids: list[str] = Field(default_factory=list)
    unreachable_rule_ids: list[str] = Field(default_factory=list)
    contradictory_rule_groups: list[list[str]] = Field(default_factory=list)
    analyzed_at: datetime

    @field_validator("policy_set_id")
    @classmethod
    def validate_policy_set_id(cls, value: str) -> str:
        return validate_safe_identifier(value, field_name="policy_set_id")

    @field_validator("analyzed_at", mode="before")
    @classmethod
    def validate_analyzed_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="analyzed_at")


def _normalize_path_prefix(value: str) -> str:
    normalized = value.strip().replace("\\", "/").strip("/")
    if not normalized:
        msg = "path prefix must not be empty"
        raise ValueError(msg)
    if value.startswith("/") or value.startswith("~"):
        msg = "path prefix must be project-relative"
        raise ValueError(msg)
    path = PurePosixPath(normalized)
    if any(part in {"", ".", ".."} for part in path.parts):
        msg = "path prefix must not contain traversal or empty segments"
        raise ValueError(msg)
    return str(path)
