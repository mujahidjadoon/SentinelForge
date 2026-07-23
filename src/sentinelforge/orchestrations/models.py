"""Strict Phase 8 controlled orchestration models."""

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
    utc_now,
    validate_safe_identifier,
)
from sentinelforge.models.enums import (
    AgentMessageType,
    AgentMessageVisibility,
    AgentProfileStatus,
    AgentRole,
    AgentTaskStatus,
    OrchestrationFailureCategory,
    OrchestrationOutcome,
    OrchestrationRunStatus,
    TaskFailurePolicy,
    WorkflowEdgeType,
    WorkflowStatus,
)
from sentinelforge.models.json import ensure_json_compatible

FINGERPRINT_PATTERN = re.compile(r"^sha256:[a-f0-9]{64}$")
VERSION_PATTERN = re.compile(r"^[A-Za-z0-9_.:+-]{1,80}$")
PATHLIKE_PATTERN = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,256}$")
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
EXECUTABLE_TEXT = (
    "eval(",
    "exec(",
    "subprocess",
    "os.system",
    "importlib",
    "$(",
    "${",
)
EnumT = TypeVar("EnumT", bound=StrEnum)


class AgentProfile(SentinelBaseModel):
    """Versioned local role/capability profile for an orchestration agent."""

    agent_profile_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    role: AgentRole
    description: str = Field(default="", max_length=2_000)
    status: AgentProfileStatus = AgentProfileStatus.ACTIVE
    system_instructions: str = Field(min_length=1, max_length=10_000)
    allowed_capabilities: list[str] = Field(default_factory=list)
    allowed_tool_names: list[str] = Field(default_factory=list)
    denied_tool_names: list[str] = Field(default_factory=list)
    maximum_tool_calls: int = Field(default=0, ge=0, le=200)
    maximum_attempts: int = Field(default=1, ge=1, le=10)
    maximum_input_characters: int = Field(default=20_000, ge=100, le=1_000_000)
    maximum_output_characters: int = Field(default=10_000, ge=100, le=1_000_000)
    maximum_context_items: int = Field(default=20, ge=1, le=1_000)
    maximum_duration_ms: int = Field(default=300_000, ge=1_000, le=86_400_000)
    requires_evidence: bool = True
    requires_output_validation: bool = True
    created_at: datetime
    content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("agent_profile_id")
    @classmethod
    def validate_profile_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="agent_profile_id")

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _validate_version(value, field_name="agent_profile.version")

    @field_validator("role", mode="before")
    @classmethod
    def validate_role(cls, value: object) -> AgentRole:
        return _parse_enum(value, AgentRole, field_name="role")

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> AgentProfileStatus:
        return _parse_enum(value, AgentProfileStatus, field_name="status")

    @field_validator("system_instructions")
    @classmethod
    def validate_instructions(cls, value: str) -> str:
        _reject_executable_text(value, field_name="system_instructions")
        _reject_sensitive_text(value, field_name="system_instructions")
        return value.strip()

    @field_validator("allowed_capabilities")
    @classmethod
    def validate_capabilities(cls, value: list[str]) -> list[str]:
        return _unique_safe_list(value, field_name="allowed_capabilities")

    @field_validator("allowed_tool_names", "denied_tool_names")
    @classmethod
    def validate_tool_names(cls, value: list[str], info: object) -> list[str]:
        field_name = getattr(info, "field_name", "tool_names")
        return _unique_safe_list([item.strip().lower() for item in value], field_name=field_name)

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="agent_profile.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str | None) -> str | None:
        return None if value is None else validate_fingerprint(value, field_name="content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="agent_profile.metadata")
        return value

    @model_validator(mode="after")
    def validate_profile(self) -> Self:
        if self.role is AgentRole.CUSTOM and not self.metadata.get("custom_profile"):
            msg = "CUSTOM profiles require metadata.custom_profile=true"
            raise ValueError(msg)
        overlap = set(self.allowed_tool_names).intersection(self.denied_tool_names)
        if overlap:
            msg = "denied_tool_names take precedence and must not overlap allowed_tool_names"
            raise ValueError(msg)
        if not self.allowed_tool_names and self.maximum_tool_calls > 0:
            msg = "profiles without allowed tools must set maximum_tool_calls to 0"
            raise ValueError(msg)
        return self


class WorkflowTaskDefinition(SentinelBaseModel):
    """One declared task inside a workflow DAG."""

    task_id: str
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2_000)
    agent_profile_id: str
    required: bool = True
    instructions: str = Field(min_length=1, max_length=10_000)
    input_bindings: JsonObject = Field(default_factory=dict)
    output_contract: JsonObject = Field(default_factory=dict)
    allowed_tool_names: list[str] = Field(default_factory=list)
    maximum_attempts: int = Field(default=1, ge=1, le=10)
    maximum_tool_calls: int = Field(default=0, ge=0, le=200)
    failure_policy: TaskFailurePolicy = TaskFailurePolicy.FAIL_WORKFLOW
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("task_id", "agent_profile_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("instructions")
    @classmethod
    def validate_task_instructions(cls, value: str) -> str:
        _reject_executable_text(value, field_name="instructions")
        _reject_sensitive_text(value, field_name="instructions")
        return value.strip()

    @field_validator("input_bindings", "output_contract", "metadata")
    @classmethod
    def validate_json_fields(cls, value: JsonObject, info: object) -> JsonObject:
        field_name = getattr(info, "field_name", "json field")
        _validate_safe_json(value, field_name=field_name)
        return value

    @field_validator("allowed_tool_names")
    @classmethod
    def validate_allowed_tools(cls, value: list[str]) -> list[str]:
        return _unique_safe_list([item.strip().lower() for item in value], field_name="tool")

    @field_validator("failure_policy", mode="before")
    @classmethod
    def validate_failure_policy(cls, value: object) -> TaskFailurePolicy:
        return _parse_enum(value, TaskFailurePolicy, field_name="failure_policy")

    @model_validator(mode="after")
    def validate_required_policy(self) -> Self:
        if self.required and self.failure_policy is TaskFailurePolicy.SKIP_DEPENDENTS:
            msg = "required tasks cannot use SKIP_DEPENDENTS as their failure policy"
            raise ValueError(msg)
        return self


class WorkflowEdge(SentinelBaseModel):
    """One dependency edge inside a workflow DAG."""

    edge_id: str
    source_task_id: str
    target_task_id: str
    edge_type: WorkflowEdgeType = WorkflowEdgeType.REQUIRES_SUCCESS
    required_output_keys: list[str] = Field(default_factory=list)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("edge_id", "source_task_id", "target_task_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("edge_type", mode="before")
    @classmethod
    def validate_edge_type(cls, value: object) -> WorkflowEdgeType:
        return _parse_enum(value, WorkflowEdgeType, field_name="edge_type")

    @field_validator("required_output_keys")
    @classmethod
    def validate_required_keys(cls, value: list[str]) -> list[str]:
        return _unique_safe_list(value, field_name="required_output_key")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="workflow_edge.metadata")
        return value

    @model_validator(mode="after")
    def validate_not_self_loop(self) -> Self:
        if self.source_task_id == self.target_task_id:
            msg = "workflow edges cannot target the same task"
            raise ValueError(msg)
        return self


class WorkflowDefinition(SentinelBaseModel):
    """Versioned local workflow definition with deterministic DAG validation."""

    workflow_id: str
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2_000)
    status: WorkflowStatus = WorkflowStatus.ACTIVE
    entry_task_id: str
    tasks: list[WorkflowTaskDefinition] = Field(min_length=1)
    edges: list[WorkflowEdge] = Field(default_factory=list)
    maximum_total_tasks: int = Field(default=50, ge=1, le=500)
    maximum_total_tool_calls: int = Field(default=200, ge=0, le=2_000)
    maximum_total_attempts: int = Field(default=100, ge=1, le=1_000)
    maximum_total_messages: int = Field(default=500, ge=0, le=5_000)
    maximum_duration_ms: int = Field(default=3_600_000, ge=1_000, le=86_400_000)
    failure_policy: TaskFailurePolicy = TaskFailurePolicy.FAIL_WORKFLOW
    created_at: datetime
    content_hash: str | None = None
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("workflow_id", "entry_task_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _validate_version(value, field_name="workflow.version")

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> WorkflowStatus:
        return _parse_enum(value, WorkflowStatus, field_name="status")

    @field_validator("failure_policy", mode="before")
    @classmethod
    def validate_failure_policy(cls, value: object) -> TaskFailurePolicy:
        return _parse_enum(value, TaskFailurePolicy, field_name="failure_policy")

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="workflow.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_content_hash(cls, value: str | None) -> str | None:
        return None if value is None else validate_fingerprint(value, field_name="content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="workflow.metadata")
        return value

    @model_validator(mode="after")
    def validate_workflow(self) -> Self:
        task_ids = [task.task_id for task in self.tasks]
        if len(task_ids) != len(set(task_ids)):
            msg = "workflow contains duplicate task IDs"
            raise ValueError(msg)
        if self.entry_task_id not in set(task_ids):
            msg = "workflow entry_task_id does not reference a task"
            raise ValueError(msg)
        if len(self.tasks) > self.maximum_total_tasks:
            msg = "workflow exceeds maximum_total_tasks"
            raise ValueError(msg)
        edge_ids = [edge.edge_id for edge in self.edges]
        if len(edge_ids) != len(set(edge_ids)):
            msg = "workflow contains duplicate edge IDs"
            raise ValueError(msg)
        pairs = [(edge.source_task_id, edge.target_task_id, edge.edge_type) for edge in self.edges]
        if len(pairs) != len(set(pairs)):
            msg = "workflow contains duplicate edges"
            raise ValueError(msg)
        known_tasks = set(task_ids)
        for edge in self.edges:
            if edge.source_task_id not in known_tasks or edge.target_task_id not in known_tasks:
                msg = "workflow contains dangling edge"
                raise ValueError(msg)
            source_contract = self.task_by_id(edge.source_task_id).output_contract
            output_keys = source_contract.get("required_keys", [])
            if output_keys and isinstance(output_keys, list):
                missing = set(edge.required_output_keys).difference(
                    str(item) for item in output_keys
                )
                if missing:
                    msg = f"edge requires undeclared output keys: {sorted(missing)}"
                    raise ValueError(msg)
        _validate_acyclic_and_reachable(self.entry_task_id, task_ids, self.edges)
        return self

    def task_by_id(self, task_id: str) -> WorkflowTaskDefinition:
        """Return a declared workflow task by ID."""
        for task in self.tasks:
            if task.task_id == task_id:
                return task
        msg = f"workflow task not found: {task_id}"
        raise ValueError(msg)


class OrchestrationRequest(SentinelBaseModel):
    """User request for one explicitly selected workflow."""

    workflow_id: str
    workflow_version: str | None = None
    user_task: str = Field(min_length=1, max_length=20_000)
    requested_by: str
    input_references: list[str] = Field(default_factory=list)
    context_references: list[str] = Field(default_factory=list)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("workflow_id", "requested_by")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("workflow_version")
    @classmethod
    def validate_version(cls, value: str | None) -> str | None:
        return None if value is None else _validate_version(value, field_name="workflow_version")

    @field_validator("user_task")
    @classmethod
    def validate_user_task(cls, value: str) -> str:
        _reject_executable_text(value, field_name="user_task")
        _reject_sensitive_text(value, field_name="user_task")
        return value.strip()

    @field_validator("input_references", "context_references")
    @classmethod
    def validate_references(cls, value: list[str], info: object) -> list[str]:
        field_name = getattr(info, "field_name", "reference")
        return [_validate_reference(item, field_name=field_name) for item in value]

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="orchestration_request.metadata")
        return value


class OrchestrationRun(SentinelBaseModel):
    """Persisted orchestration run aggregate."""

    orchestration_run_id: str
    workflow_id: str
    workflow_version: str
    workflow_hash: str
    request: OrchestrationRequest
    request_hash: str
    status: OrchestrationRunStatus
    outcome: OrchestrationOutcome | None = None
    current_task_id: str | None = None
    total_tasks: int = Field(ge=0)
    completed_tasks: int = Field(default=0, ge=0)
    failed_tasks: int = Field(default=0, ge=0)
    blocked_tasks: int = Field(default=0, ge=0)
    skipped_tasks: int = Field(default=0, ge=0)
    total_tool_calls: int = Field(default=0, ge=0)
    total_attempts: int = Field(default=0, ge=0)
    total_messages: int = Field(default=0, ge=0)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    created_by: str
    content_hash: str
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("orchestration_run_id", "workflow_id", "created_by")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "identifier")
        return validate_safe_identifier(value.strip().lower(), field_name=field_name)

    @field_validator("workflow_version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _validate_version(value, field_name="workflow_version")

    @field_validator("workflow_hash", "request_hash", "content_hash")
    @classmethod
    def validate_hashes(cls, value: str, info: object) -> str:
        return validate_fingerprint(value, field_name=getattr(info, "field_name", "hash"))

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> OrchestrationRunStatus:
        return _parse_enum(value, OrchestrationRunStatus, field_name="status")

    @field_validator("outcome", mode="before")
    @classmethod
    def validate_outcome(cls, value: object) -> OrchestrationOutcome | None:
        if value is None:
            return None
        return _parse_enum(value, OrchestrationOutcome, field_name="outcome")

    @field_validator("current_task_id")
    @classmethod
    def validate_current_task_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(value.strip().lower(), field_name="current_task_id")

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="orchestration timestamp")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="orchestration_run.metadata")
        return value


class OrchestratedAgentTask(SentinelBaseModel):
    """Persisted execution state for one workflow task in a run."""

    agent_task_id: str
    orchestration_run_id: str
    workflow_task_id: str
    agent_profile_id: str
    agent_profile_version: str
    agent_profile_hash: str
    status: AgentTaskStatus
    attempt_number: int = Field(default=0, ge=0)
    input_context_hash: str | None = None
    output_hash: str | None = None
    failure_policy: TaskFailurePolicy
    waiting_approval_request_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    error_code: str | None = None
    error_message: str | None = Field(default=None, max_length=1_000)
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator(
        "agent_task_id",
        "orchestration_run_id",
        "workflow_task_id",
        "agent_profile_id",
    )
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        return validate_safe_identifier(
            value.strip().lower(),
            field_name=getattr(info, "field_name", "identifier"),
        )

    @field_validator("agent_profile_version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        return _validate_version(value, field_name="agent_profile_version")

    @field_validator("agent_profile_hash", "input_context_hash", "output_hash")
    @classmethod
    def validate_hashes(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        return validate_fingerprint(value, field_name=getattr(info, "field_name", "hash"))

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> AgentTaskStatus:
        return _parse_enum(value, AgentTaskStatus, field_name="status")

    @field_validator("failure_policy", mode="before")
    @classmethod
    def validate_failure_policy(cls, value: object) -> TaskFailurePolicy:
        return _parse_enum(value, TaskFailurePolicy, field_name="failure_policy")

    @field_validator("waiting_approval_request_id")
    @classmethod
    def validate_waiting_approval(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(value.strip().lower(), field_name="approval_request_id")

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="agent task timestamp")

    @field_validator("error_code")
    @classmethod
    def validate_error_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(value.strip().lower(), field_name="error_code")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="agent_task.metadata")
        return value


class AgentTaskAttempt(SentinelBaseModel):
    """Immutable record of one task execution attempt."""

    attempt_id: str
    agent_task_id: str
    attempt_number: int = Field(gt=0)
    status: AgentTaskStatus
    input_hash: str
    output_hash: str | None = None
    tool_call_count: int = Field(default=0, ge=0)
    message_count: int = Field(default=0, ge=0)
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    failure_category: OrchestrationFailureCategory | None = None
    error_code: str | None = None
    error_message: str | None = Field(default=None, max_length=1_000)
    result_fingerprint: str | None = None

    @field_validator("attempt_id", "agent_task_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        return validate_safe_identifier(
            value.strip().lower(),
            field_name=getattr(info, "field_name", "identifier"),
        )

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> AgentTaskStatus:
        return _parse_enum(value, AgentTaskStatus, field_name="status")

    @field_validator("input_hash", "output_hash", "result_fingerprint")
    @classmethod
    def validate_hashes(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        return validate_fingerprint(value, field_name=getattr(info, "field_name", "hash"))

    @field_validator("started_at", "completed_at", mode="before")
    @classmethod
    def validate_timestamps(cls, value: object) -> datetime | None:
        if value is None:
            return None
        return parse_utc_datetime(value, field_name="attempt timestamp")

    @field_validator("failure_category", mode="before")
    @classmethod
    def validate_failure_category(cls, value: object) -> OrchestrationFailureCategory | None:
        if value is None:
            return None
        return _parse_enum(value, OrchestrationFailureCategory, field_name="failure_category")


class AgentMessage(SentinelBaseModel):
    """Immutable structured message between workflow tasks."""

    agent_message_id: str
    orchestration_run_id: str
    source_task_id: str | None = None
    target_task_id: str | None = None
    message_type: AgentMessageType
    visibility: AgentMessageVisibility
    subject: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=10_000)
    evidence_references: list[str] = Field(default_factory=list)
    sequence_number: int = Field(gt=0)
    created_at: datetime = Field(default_factory=utc_now)
    content_hash: str
    metadata: JsonObject = Field(default_factory=dict)

    @field_validator("agent_message_id", "orchestration_run_id", "source_task_id", "target_task_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(
            value.strip().lower(),
            field_name=getattr(info, "field_name", "identifier"),
        )

    @field_validator("message_type", mode="before")
    @classmethod
    def validate_type(cls, value: object) -> AgentMessageType:
        return _parse_enum(value, AgentMessageType, field_name="message_type")

    @field_validator("visibility", mode="before")
    @classmethod
    def validate_visibility(cls, value: object) -> AgentMessageVisibility:
        return _parse_enum(value, AgentMessageVisibility, field_name="visibility")

    @field_validator("subject", "content")
    @classmethod
    def validate_safe_text(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "text")
        _reject_sensitive_text(value, field_name=field_name)
        return value.strip()

    @field_validator("evidence_references")
    @classmethod
    def validate_evidence_refs(cls, value: list[str]) -> list[str]:
        return _unique_safe_list(value, field_name="evidence_reference")

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="agent_message.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="content_hash")

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="agent_message.metadata")
        return value


class OrchestrationEvent(SentinelBaseModel):
    """Immutable orchestration event with deterministic sequencing."""

    orchestration_event_id: str
    orchestration_run_id: str
    agent_task_id: str | None = None
    event_type: str
    sequence_number: int = Field(gt=0)
    details: JsonObject = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    content_hash: str

    @field_validator("orchestration_event_id", "orchestration_run_id", "agent_task_id")
    @classmethod
    def validate_identifiers(cls, value: str | None, info: object) -> str | None:
        if value is None:
            return None
        return validate_safe_identifier(
            value.strip().lower(),
            field_name=getattr(info, "field_name", "identifier"),
        )

    @field_validator("event_type")
    @classmethod
    def validate_event_type(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="event_type")

    @field_validator("details")
    @classmethod
    def validate_details(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="orchestration_event.details")
        return value

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="orchestration_event.created_at")

    @field_validator("content_hash")
    @classmethod
    def validate_hash(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="content_hash")


class StructuredAgentResult(SentinelBaseModel):
    """Structured result produced by the controlled local agent runtime."""

    agent_task_id: str
    status: AgentTaskStatus
    summary: str = Field(min_length=1, max_length=2_000)
    output_data: JsonObject = Field(default_factory=dict)
    evidence_references: list[str] = Field(default_factory=list)
    proposed_tool_requests: list[JsonObject] = Field(default_factory=list)
    messages: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    result_fingerprint: str

    @field_validator("agent_task_id")
    @classmethod
    def validate_agent_task_id(cls, value: str) -> str:
        return validate_safe_identifier(value.strip().lower(), field_name="agent_task_id")

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: object) -> AgentTaskStatus:
        return _parse_enum(value, AgentTaskStatus, field_name="status")

    @field_validator("output_data")
    @classmethod
    def validate_output(cls, value: JsonObject) -> JsonObject:
        _validate_safe_json(value, field_name="structured_agent_result.output_data")
        return value

    @field_validator("evidence_references")
    @classmethod
    def validate_evidence_refs(cls, value: list[str]) -> list[str]:
        return _unique_safe_list(value, field_name="evidence_reference")

    @field_validator("proposed_tool_requests")
    @classmethod
    def validate_proposals(cls, value: list[JsonObject]) -> list[JsonObject]:
        for proposal in value:
            _validate_safe_json(proposal, field_name="proposed_tool_request")
        return value

    @field_validator("messages", "warnings", "limitations")
    @classmethod
    def validate_text_list(cls, value: list[str], info: object) -> list[str]:
        field_name = getattr(info, "field_name", "text")
        return [_bounded_safe_text(item, field_name=field_name) for item in value]

    @field_validator("result_fingerprint")
    @classmethod
    def validate_result_fingerprint(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="result_fingerprint")


class WorkflowResult(SentinelBaseModel):
    """Final deterministic aggregation for one orchestration run."""

    orchestration_result_id: str
    orchestration_run_id: str
    outcome: OrchestrationOutcome
    summary: str = Field(min_length=1, max_length=2_000)
    task_results: list[JsonObject] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    failed_tasks: list[str] = Field(default_factory=list)
    blocked_tasks: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    result_fingerprint: str
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("orchestration_result_id", "orchestration_run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info: object) -> str:
        return validate_safe_identifier(
            value.strip().lower(),
            field_name=getattr(info, "field_name", "identifier"),
        )

    @field_validator("outcome", mode="before")
    @classmethod
    def validate_outcome(cls, value: object) -> OrchestrationOutcome:
        return _parse_enum(value, OrchestrationOutcome, field_name="outcome")

    @field_validator("task_results")
    @classmethod
    def validate_task_results(cls, value: list[JsonObject]) -> list[JsonObject]:
        for item in value:
            _validate_safe_json(item, field_name="task_result")
        return value

    @field_validator("evidence_references", "failed_tasks", "blocked_tasks")
    @classmethod
    def validate_reference_lists(cls, value: list[str], info: object) -> list[str]:
        return _unique_safe_list(value, field_name=getattr(info, "field_name", "reference"))

    @field_validator("warnings", "limitations")
    @classmethod
    def validate_text_list(cls, value: list[str], info: object) -> list[str]:
        field_name = getattr(info, "field_name", "text")
        return [_bounded_safe_text(item, field_name=field_name) for item in value]

    @field_validator("result_fingerprint")
    @classmethod
    def validate_result_fingerprint(cls, value: str) -> str:
        return validate_fingerprint(value, field_name="result_fingerprint")

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, value: object) -> datetime:
        return parse_utc_datetime(value, field_name="workflow_result.created_at")


def validate_fingerprint(value: str, *, field_name: str) -> str:
    """Validate `sha256:<64 lowercase hex>` fingerprints."""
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


def _validate_version(value: str, *, field_name: str) -> str:
    normalized = value.strip()
    if not VERSION_PATTERN.fullmatch(normalized):
        msg = f"{field_name} contains unsupported characters"
        raise ValueError(msg)
    return normalized


def _unique_safe_list(value: list[str], *, field_name: str) -> list[str]:
    normalized = [
        validate_safe_identifier(item.strip().lower(), field_name=field_name)
        for item in value
    ]
    if len(normalized) != len(set(normalized)):
        msg = f"{field_name} contains duplicates"
        raise ValueError(msg)
    return normalized


def _validate_reference(value: str, *, field_name: str) -> str:
    normalized = value.strip()
    if normalized.startswith("/") or ".." in normalized.split("/"):
        msg = f"{field_name} must be project-relative without traversal"
        raise ValueError(msg)
    if not PATHLIKE_PATTERN.fullmatch(normalized):
        msg = f"{field_name} contains unsupported characters"
        raise ValueError(msg)
    _reject_sensitive_text(normalized, field_name=field_name)
    return normalized


def _bounded_safe_text(value: object, *, field_name: str) -> str:
    if not isinstance(value, str):
        msg = f"{field_name} entries must be strings"
        raise TypeError(msg)
    normalized = value.strip()
    if len(normalized) > 1_000:
        msg = f"{field_name} entry exceeds maximum length"
        raise ValueError(msg)
    _reject_sensitive_text(normalized, field_name=field_name)
    return normalized


def _validate_safe_json(value: JsonObject, *, field_name: str) -> None:
    ensure_json_compatible(value, field_name=field_name)
    _reject_executable_text(value, field_name=field_name)
    _reject_sensitive_json(value, field_name=field_name)


def _reject_executable_text(value: object, *, field_name: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_executable_text(key, field_name=field_name)
            _reject_executable_text(item, field_name=field_name)
        return
    if isinstance(value, list):
        for item in value:
            _reject_executable_text(item, field_name=field_name)
        return
    if not isinstance(value, str):
        return
    lowered = value.lower()
    if any(token in lowered for token in EXECUTABLE_TEXT):
        msg = f"{field_name} contains unsupported executable text"
        raise ValueError(msg)


def _reject_sensitive_json(value: object, *, field_name: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key).lower()
            if any(part in key_text for part in SECRET_KEY_PARTS):
                msg = f"{field_name} contains sensitive key: {key}"
                raise ValueError(msg)
            _reject_sensitive_json(item, field_name=field_name)
    elif isinstance(value, list):
        for item in value:
            _reject_sensitive_json(item, field_name=field_name)
    elif isinstance(value, str):
        _reject_sensitive_text(value, field_name=field_name)


def _reject_sensitive_text(value: str, *, field_name: str) -> None:
    lowered = value.lower()
    if any(part in lowered for part in SECRET_KEY_PARTS):
        msg = f"{field_name} may not contain secret-like text"
        raise ValueError(msg)


def _validate_acyclic_and_reachable(
    entry_task_id: str,
    task_ids: list[str],
    edges: list[WorkflowEdge],
) -> None:
    graph: dict[str, list[str]] = {task_id: [] for task_id in task_ids}
    for edge in edges:
        graph[edge.source_task_id].append(edge.target_task_id)

    visited: set[str] = set()
    visiting: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            msg = "workflow graph contains a cycle"
            raise ValueError(msg)
        if task_id in visited:
            return
        visiting.add(task_id)
        for target in graph[task_id]:
            visit(target)
        visiting.remove(task_id)
        visited.add(task_id)

    visit(entry_task_id)
    unreachable = set(task_ids).difference(visited)
    if unreachable:
        msg = f"workflow contains unreachable tasks: {sorted(unreachable)}"
        raise ValueError(msg)
