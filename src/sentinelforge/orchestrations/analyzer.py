"""Static analyzer for Phase 8 orchestration workflows."""

from __future__ import annotations

from dataclasses import dataclass

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    AgentProfileError,
    WorkflowAnalysisError,
    WorkflowError,
)
from sentinelforge.models.enums import AgentRole, TaskFailurePolicy
from sentinelforge.orchestrations.loader import LoadedWorkflowDefinition, OrchestrationLoader


@dataclass(frozen=True)
class WorkflowAnalysisFinding:
    """One deterministic workflow analyzer finding."""

    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class WorkflowAnalysisResult:
    """Static workflow analysis result."""

    workflow_id: str
    workflow_version: str
    findings: list[WorkflowAnalysisFinding]

    @property
    def error_count(self) -> int:
        return sum(1 for finding in self.findings if finding.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for finding in self.findings if finding.severity == "WARNING")

    @property
    def passed(self) -> bool:
        return self.error_count == 0


def analyze_workflow(
    workflow_id_or_path: str,
    settings: SentinelForgeSettings,
) -> WorkflowAnalysisResult:
    """Load and statically analyze one workflow without executing it."""
    try:
        loaded = OrchestrationLoader(settings).load_workflow_reference(workflow_id_or_path)
    except (WorkflowError, AgentProfileError) as exc:
        return WorkflowAnalysisResult(
            workflow_id=str(workflow_id_or_path),
            workflow_version="unknown",
            findings=[
                WorkflowAnalysisFinding(
                    severity="ERROR",
                    code="workflow-invalid",
                    message=str(exc),
                )
            ],
        )
    except Exception as exc:
        msg = "Workflow analysis failed unexpectedly."
        raise WorkflowAnalysisError(msg) from exc
    return analyze_loaded_workflow(loaded, settings)


def analyze_loaded_workflow(
    loaded: LoadedWorkflowDefinition,
    settings: SentinelForgeSettings,
) -> WorkflowAnalysisResult:
    """Analyze a loaded workflow definition and referenced profiles."""
    workflow = loaded.workflow
    findings: list[WorkflowAnalysisFinding] = []
    if len(workflow.tasks) == 0:
        findings.append(_error("empty-workflow", "Workflow contains no tasks."))
    if len(workflow.tasks) > settings.orchestration.maximum_tasks_per_workflow:
        findings.append(_error("excessive-task-count", "Workflow exceeds global task limit."))
    if len(workflow.edges) > settings.orchestration.maximum_edges_per_workflow:
        findings.append(_error("excessive-edge-count", "Workflow exceeds global edge limit."))
    task_ids = {task.task_id for task in workflow.tasks}
    for task in workflow.tasks:
        profile = loaded.profiles[task.agent_profile_id].profile
        if task.required and task.failure_policy is TaskFailurePolicy.SKIP_DEPENDENTS:
            findings.append(
                _error(
                    "required-task-skippable",
                    f"Required task is configured as skippable: {task.task_id}",
                )
            )
        if profile.role is AgentRole.PLANNER and task.allowed_tool_names:
            findings.append(
                _warning(
                    "planner-tool-permission",
                    f"Planner task has direct tool permissions: {task.task_id}",
                )
            )
        if profile.role is AgentRole.VALIDATOR and not task.output_contract:
            findings.append(
                _warning(
                    "validator-missing-contract",
                    f"Validator task lacks an output contract: {task.task_id}",
                )
            )
        if profile.role is AgentRole.REVIEWER and not profile.requires_evidence:
            findings.append(
                _warning(
                    "reviewer-without-evidence",
                    f"Reviewer profile does not require evidence: {profile.agent_profile_id}",
                )
            )
        broader = set(task.allowed_tool_names).difference(profile.allowed_tool_names)
        if broader:
            findings.append(
                _error(
                    "permission-expansion",
                    f"Task expands profile permissions: {task.task_id}",
                )
            )
        if set(task.allowed_tool_names).intersection(profile.denied_tool_names):
            findings.append(
                _error(
                    "denied-tool-used",
                    f"Task allows a tool denied by profile: {task.task_id}",
                )
            )
    for edge in workflow.edges:
        if edge.source_task_id not in task_ids:
            findings.append(_error("dangling-source", f"Dangling edge source: {edge.edge_id}"))
        if edge.target_task_id not in task_ids:
            findings.append(_error("dangling-target", f"Dangling edge target: {edge.edge_id}"))
        if edge.source_task_id == edge.target_task_id:
            findings.append(_error("self-loop", f"Self-loop edge: {edge.edge_id}"))
    terminal_tasks = sorted(task_ids.difference(edge.source_task_id for edge in workflow.edges))
    if not terminal_tasks:
        findings.append(_error("no-terminal-path", "Workflow has no terminal task."))
    return WorkflowAnalysisResult(
        workflow_id=workflow.workflow_id,
        workflow_version=workflow.version,
        findings=sorted(findings, key=lambda item: (item.severity, item.code, item.message)),
    )


def _error(code: str, message: str) -> WorkflowAnalysisFinding:
    return WorkflowAnalysisFinding(severity="ERROR", code=code, message=message)


def _warning(code: str, message: str) -> WorkflowAnalysisFinding:
    return WorkflowAnalysisFinding(severity="WARNING", code=code, message=message)
