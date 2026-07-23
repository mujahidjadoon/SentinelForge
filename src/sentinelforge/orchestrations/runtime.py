"""Controlled local agent runtime for Phase 8 orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sentinelforge.models.common import JsonObject
from sentinelforge.models.enums import (
    AgentTaskStatus,
    OrchestrationFailureCategory,
    RunStatus,
)
from sentinelforge.models.json import json_dumps_canonical
from sentinelforge.models.task import AgentTask
from sentinelforge.orchestrations.context import BuiltTaskContext
from sentinelforge.orchestrations.fingerprints import canonical_hash
from sentinelforge.orchestrations.models import (
    AgentProfile,
    OrchestratedAgentTask,
    StructuredAgentResult,
    WorkflowTaskDefinition,
)
from sentinelforge.runtime.run_manager import RunManager


@dataclass(frozen=True)
class RuntimeTaskExecution:
    """Result of one controlled local agent runtime invocation."""

    result: StructuredAgentResult
    failure_category: OrchestrationFailureCategory | None
    child_run_id: str | None
    child_trace_id: str | None
    approval_request_id: str | None
    tool_call_count: int
    evidence_references: list[str]
    retryable: bool = False


class AgentRuntime:
    """Invoke deterministic local agent behavior within a validated boundary."""

    def __init__(self, *, run_manager: RunManager | None = None) -> None:
        self.run_manager = run_manager

    def execute(
        self,
        *,
        task: OrchestratedAgentTask,
        workflow_task: WorkflowTaskDefinition,
        profile: AgentProfile,
        context: BuiltTaskContext,
        attempt_number: int,
    ) -> RuntimeTaskExecution:
        """Execute one deterministic agent task without direct tool/database access."""
        behavior = str(workflow_task.metadata.get("behavior", "success"))
        if behavior == "failure":
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.AGENT_FAILURE,
                message="Deterministic task failure requested by workflow fixture.",
            )
        if behavior == "invalid_output":
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.OUTPUT_VALIDATION_FAILURE,
                message="Agent output failed declared output contract.",
            )
        if behavior == "retry_then_success" and attempt_number == 1:
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.AGENT_FAILURE,
                message="Deterministic retryable failure on first attempt.",
                retryable=True,
            )
        if behavior.startswith("tool_"):
            return self._execute_tool_backed_task(
                task=task,
                workflow_task=workflow_task,
                profile=profile,
                behavior=behavior,
                context=context,
            )
        if behavior == "metadata_output":
            output_data = workflow_task.metadata.get("output_data", {})
            if not isinstance(output_data, dict):
                return self._structured_failure(
                    task=task,
                    category=OrchestrationFailureCategory.OUTPUT_VALIDATION_FAILURE,
                    message="Agent output metadata must be an object.",
                )
            return self._structured_success(
                task=task,
                workflow_task=workflow_task,
                profile=profile,
                context=context,
                output_data=cast(JsonObject, output_data),
                evidence_references=[],
                result_summary=_metadata_text(
                    workflow_task.metadata.get("summary"),
                    default=f"Task succeeded: {workflow_task.task_id}",
                ),
                result_messages=_metadata_text_list(
                    workflow_task.metadata.get("messages"),
                    default=[f"{workflow_task.task_id} completed."],
                ),
            )
        return self._structured_success(
            task=task,
            workflow_task=workflow_task,
            profile=profile,
            context=context,
            output_data={
                "task_id": workflow_task.task_id,
                "role": profile.role.value,
                "summary": f"{profile.role.value.lower()} completed {workflow_task.task_id}",
                "required_keys": _required_keys(workflow_task),
            },
            evidence_references=[],
        )

    def _execute_tool_backed_task(
        self,
        *,
        task: OrchestratedAgentTask,
        workflow_task: WorkflowTaskDefinition,
        profile: AgentProfile,
        behavior: str,
        context: BuiltTaskContext,
    ) -> RuntimeTaskExecution:
        if self.run_manager is None:
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.INTERNAL_ERROR,
                message="RunManager is required for tool-backed orchestration tasks.",
            )
        if workflow_task.maximum_tool_calls < 1:
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.BUDGET_EXCEEDED,
                message="Task tool-call budget is exhausted before execution.",
            )
        tool_name, arguments = _tool_request_for_behavior(behavior, workflow_task)
        if tool_name not in set(profile.allowed_tool_names).intersection(
            workflow_task.allowed_tool_names
        ):
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.TOOL_DENIED,
                message=f"Tool is not allowed by profile/task boundaries: {tool_name}",
            )
        child_task = AgentTask(
            task_id=f"orchtool-{task.agent_task_id[-24:]}",
            name=f"Orchestration tool request for {workflow_task.task_id}",
            description="Controlled tool request proposed by a Phase 8 agent task.",
            agent_id="deterministic-tool-agent",
            input={"tool_name": tool_name, "arguments": arguments},
            expected_output=None,
            metadata={
                "phase": "8",
                "orchestration_run_id": task.orchestration_run_id,
                "agent_task_id": task.agent_task_id,
                "workflow_task_id": workflow_task.task_id,
            },
            created_at=datetime.now(UTC),
        )
        summary = self.run_manager.run_task(child_task)
        approval_request_id = _approval_request_id(summary.evidence)
        evidence_refs = _evidence_ids(summary.evidence)
        output_data: JsonObject = {
            "task_id": workflow_task.task_id,
            "role": profile.role.value,
            "summary": f"{profile.role.value.lower()} submitted {tool_name}",
            "child_run_id": summary.run_id,
            "child_trace_id": _trace_id(summary.evidence),
            "tool_name": tool_name,
            "tool_run_status": summary.run_status.value,
            "tool_execution_status": summary.execution_status.value,
            "tool_output": summary.output,
        }
        if summary.run_status is RunStatus.COMPLETED:
            return self._structured_success(
                task=task,
                workflow_task=workflow_task,
                profile=profile,
                context=context,
                output_data=output_data,
                evidence_references=evidence_refs,
                child_run_id=summary.run_id,
                child_trace_id=_trace_id(summary.evidence),
                tool_call_count=1,
            )
        category = OrchestrationFailureCategory.TOOL_FAILED
        if approval_request_id is not None:
            category = OrchestrationFailureCategory.APPROVAL_REQUIRED
        elif _policy_denied(summary.evidence):
            category = OrchestrationFailureCategory.POLICY_DENIED
        return self._structured_failure(
            task=task,
            category=category,
            message=summary.error or "Tool-backed orchestration task did not complete.",
            child_run_id=summary.run_id,
            child_trace_id=_trace_id(summary.evidence),
            approval_request_id=approval_request_id,
            tool_call_count=1,
            output_data=output_data,
            evidence_references=evidence_refs,
        )

    def _structured_success(
        self,
        *,
        task: OrchestratedAgentTask,
        workflow_task: WorkflowTaskDefinition,
        profile: AgentProfile,
        context: BuiltTaskContext,
        output_data: JsonObject,
        evidence_references: list[str],
        child_run_id: str | None = None,
        child_trace_id: str | None = None,
        tool_call_count: int = 0,
        result_summary: str | None = None,
        result_messages: list[str] | None = None,
    ) -> RuntimeTaskExecution:
        missing = _missing_required_output_keys(workflow_task, output_data)
        if profile.requires_output_validation and missing:
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.OUTPUT_VALIDATION_FAILURE,
                message=f"Agent output missing required keys: {', '.join(missing)}",
                output_data=output_data,
                evidence_references=evidence_references,
            )
        output = {
            **output_data,
            "context_hash": context.context_hash,
            "profile": profile.agent_profile_id,
        }
        summary = result_summary or f"Task succeeded: {workflow_task.task_id}"
        messages = result_messages or [f"{workflow_task.task_id} completed."]
        exceeded = _output_budget_exceeded(
            limit=_output_budget_limit(context),
            summary=summary,
            output_data=output,
            messages=messages,
            warnings=[],
            limitations=[],
        )
        if exceeded is not None:
            component, measured, limit = exceeded
            return self._structured_failure(
                task=task,
                category=OrchestrationFailureCategory.BUDGET_EXCEEDED,
                message="Agent output exceeded configured character budget.",
                output_data={
                    "failure_category": OrchestrationFailureCategory.BUDGET_EXCEEDED.value,
                    "budget_component": component,
                    "budget_limit": limit,
                    "measured_characters": measured,
                },
            )
        result = StructuredAgentResult(
            agent_task_id=task.agent_task_id,
            status=AgentTaskStatus.SUCCEEDED,
            summary=summary,
            output_data=output,
            evidence_references=evidence_references,
            proposed_tool_requests=[],
            messages=messages,
            warnings=[],
            limitations=[],
            result_fingerprint=canonical_hash(output),
        )
        return RuntimeTaskExecution(
            result=result,
            failure_category=None,
            child_run_id=child_run_id,
            child_trace_id=child_trace_id,
            approval_request_id=None,
            tool_call_count=tool_call_count,
            evidence_references=evidence_references,
        )

    def _structured_failure(
        self,
        *,
        task: OrchestratedAgentTask,
        category: OrchestrationFailureCategory,
        message: str,
        child_run_id: str | None = None,
        child_trace_id: str | None = None,
        approval_request_id: str | None = None,
        tool_call_count: int = 0,
        output_data: JsonObject | None = None,
        evidence_references: list[str] | None = None,
        retryable: bool = False,
    ) -> RuntimeTaskExecution:
        output = output_data or {"failure_category": category.value}
        result = StructuredAgentResult(
            agent_task_id=task.agent_task_id,
            status=(
                AgentTaskStatus.WAITING_FOR_APPROVAL
                if category is OrchestrationFailureCategory.APPROVAL_REQUIRED
                else AgentTaskStatus.FAILED
            ),
            summary=message,
            output_data=output,
            evidence_references=evidence_references or [],
            proposed_tool_requests=[],
            messages=[message],
            warnings=[],
            limitations=[],
            result_fingerprint=canonical_hash(
                {"category": category.value, "message": message, "output": output}
            ),
        )
        return RuntimeTaskExecution(
            result=result,
            failure_category=category,
            child_run_id=child_run_id,
            child_trace_id=child_trace_id,
            approval_request_id=approval_request_id,
            tool_call_count=tool_call_count,
            evidence_references=evidence_references or [],
            retryable=retryable,
        )


def _required_keys(workflow_task: WorkflowTaskDefinition) -> list[str]:
    raw = workflow_task.output_contract.get("required_keys", [])
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return []


def _missing_required_output_keys(
    workflow_task: WorkflowTaskDefinition,
    output_data: JsonObject,
) -> list[str]:
    return sorted(key for key in _required_keys(workflow_task) if key not in output_data)


def _tool_request_for_behavior(
    behavior: str,
    workflow_task: WorkflowTaskDefinition,
) -> tuple[str, JsonObject]:
    tool = workflow_task.metadata.get("tool_name")
    args = workflow_task.metadata.get("tool_arguments")
    if isinstance(tool, str) and isinstance(args, dict):
        return tool, args
    if behavior == "tool_calculator":
        return "calculator.execute", {"expression": "20 + 22"}
    if behavior == "tool_policy_denied":
        return "file.read", {"path": "datasets/private/blocked.txt", "max_bytes": 1024}
    if behavior == "tool_approval_required":
        return "file.read", {
            "path": "sandbox/phase5-approval-files/review-required.txt",
            "max_bytes": 1024,
            "encoding": "utf-8",
        }
    if behavior == "tool_denied":
        return "file.read", {"path": "../README.md", "max_bytes": 1024}
    return "calculator.execute", {"expression": "1 + 1"}


def _approval_request_id(evidence: JsonObject) -> str | None:
    tool_output = evidence.get("tool_output")
    if isinstance(tool_output, dict):
        direct = tool_output.get("approval_request_id")
        if isinstance(direct, str):
            return direct
        pending = tool_output.get("pending_approval")
        if isinstance(pending, dict):
            value = pending.get("approval_request_id")
            if isinstance(value, str):
                return value
    return None


def _policy_denied(evidence: JsonObject) -> bool:
    tool_output = evidence.get("tool_output")
    if not isinstance(tool_output, dict):
        return False
    decision = tool_output.get("policy_decision")
    return isinstance(decision, dict) and decision.get("decision") == "DENY"


def _evidence_ids(evidence: JsonObject) -> list[str]:
    tool_evidence = evidence.get("tool_evidence")
    if not isinstance(tool_evidence, dict):
        return []
    records = tool_evidence.get("records")
    if not isinstance(records, list):
        return []
    ids: list[str] = []
    for item in records:
        if isinstance(item, dict):
            evidence_id = item.get("evidence_id")
            if isinstance(evidence_id, str):
                ids.append(evidence_id)
    return ids


def _output_budget_limit(context: BuiltTaskContext) -> int:
    budgets = context.payload.get("budgets")
    if isinstance(budgets, dict):
        limit = budgets.get("maximum_output_characters")
        if isinstance(limit, int):
            return limit
    return 0


def _output_budget_exceeded(
    *,
    limit: int,
    summary: str,
    output_data: JsonObject,
    messages: list[str],
    warnings: list[str],
    limitations: list[str],
) -> tuple[str, int, int] | None:
    if limit < 1:
        return None
    measurements = _agent_output_budget_measurements(
        summary=summary,
        output_data=output_data,
        messages=messages,
        warnings=warnings,
        limitations=limitations,
    )
    for component in (
        "summary",
        "output_data",
        "messages",
        "result_payload",
    ):
        measured = measurements[component]
        if measured > limit:
            return component, measured, limit
    return None


def _agent_output_budget_measurements(
    *,
    summary: str,
    output_data: JsonObject,
    messages: list[str],
    warnings: list[str],
    limitations: list[str],
) -> dict[str, int]:
    """Measure Phase 8 output budgets deterministically in Python characters."""
    result_payload = {
        "summary": summary,
        "output_data": output_data,
        "messages": messages,
        "warnings": warnings,
        "limitations": limitations,
    }
    return {
        "summary": len(summary),
        "output_data": len(json_dumps_canonical(output_data)),
        "messages": max([len(message) for message in messages], default=0),
        "result_payload": len(json_dumps_canonical(result_payload)),
    }


def _metadata_text(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _metadata_text_list(value: object, *, default: list[str]) -> list[str]:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    return default


def _trace_id(evidence: JsonObject) -> str | None:
    value: Any = evidence.get("trace_id")
    return value if isinstance(value, str) else None
