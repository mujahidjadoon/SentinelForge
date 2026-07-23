"""Typer command-line interface for SentinelForge."""

from __future__ import annotations

import json
import platform
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalResumeRequest,
    ApprovalResumeResult,
    ApprovalReviewView,
    ApprovalSummary,
)
from sentinelforge.approvals.resume import ApprovalResumeCoordinator
from sentinelforge.approvals.service import ApprovalService
from sentinelforge.config.loader import load_settings, validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.constants import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_TASK_FILE_MAX_BYTES,
    EXIT_AGENT_OUTPUT_VALIDATION_FAILED,
    EXIT_AGENT_PROFILE_INVALID,
    EXIT_AGENT_PROFILE_NOT_FOUND,
    EXIT_AGENT_TASK_FAILED,
    EXIT_APPROVAL_CURRENT_POLICY_BLOCKED,
    EXIT_APPROVAL_EXECUTION_FAILED,
    EXIT_APPROVAL_EXPIRED,
    EXIT_APPROVAL_INTEGRITY_FAILURE,
    EXIT_APPROVAL_INTERNAL_ERROR,
    EXIT_APPROVAL_INVALID_STATE,
    EXIT_APPROVAL_NOT_FOUND,
    EXIT_APPROVAL_REJECTED_OR_CANCELLED,
    EXIT_APPROVAL_REPLAY,
    EXIT_BASELINE_CREATION_REJECTED,
    EXIT_BASELINE_INVALID_STATE,
    EXIT_BASELINE_NOT_FOUND,
    EXIT_BUILD_CANDIDATE_INVALID,
    EXIT_BUILD_CANDIDATE_NOT_FOUND,
    EXIT_CRITICAL_QUALIFICATION_DEGRADATION,
    EXIT_CRITICAL_REGRESSION_DETECTED,
    EXIT_EVALUATION_FAILED,
    EXIT_EVALUATION_INTERNAL_ERROR,
    EXIT_EVALUATION_RESOURCE_INVALID,
    EXIT_EVALUATION_RESOURCE_NOT_FOUND,
    EXIT_EVALUATION_RUN_FAILED,
    EXIT_EXECUTION_FAILED,
    EXIT_NOT_FOUND,
    EXIT_ORCHESTRATION_BLOCKED,
    EXIT_ORCHESTRATION_BUDGET_EXCEEDED,
    EXIT_ORCHESTRATION_CANCELED,
    EXIT_ORCHESTRATION_FAILED,
    EXIT_ORCHESTRATION_ILLEGAL_STATE_TRANSITION,
    EXIT_ORCHESTRATION_INTEGRITY_FAILURE,
    EXIT_ORCHESTRATION_INTERNAL_ERROR,
    EXIT_ORCHESTRATION_NOT_FOUND,
    EXIT_ORCHESTRATION_VALIDATION_FAILED,
    EXIT_PERSISTENCE_ERROR,
    EXIT_POLICY_APPROVAL_REQUIRED,
    EXIT_POLICY_DENIED,
    EXIT_POLICY_ERROR,
    EXIT_QUALIFICATION_COMPARISON_DEGRADATION,
    EXIT_QUALIFICATION_COMPARISON_ERROR,
    EXIT_QUALIFICATION_INTERNAL_ERROR,
    EXIT_QUALIFICATION_MANIFEST_INTEGRITY_FAILURE,
    EXIT_QUALIFICATION_REJECTED,
    EXIT_QUALIFICATION_REQUIRES_REVIEW,
    EXIT_QUALIFICATION_RESOURCE_NOT_FOUND,
    EXIT_REGRESSION_COMPARISON_ERROR,
    EXIT_REGRESSION_DETECTED,
    EXIT_RELEASE_PROFILE_INVALID,
    EXIT_RELEASE_PROFILE_NOT_FOUND,
    EXIT_SUCCESS,
    EXIT_TOOL_ARGUMENT_ERROR,
    EXIT_TOOL_BLOCKED,
    EXIT_TOOL_EXECUTION_FAILED,
    EXIT_TOOL_GATEWAY_ERROR,
    EXIT_VALIDATION_ERROR,
    EXIT_WORKFLOW_INVALID,
    EXIT_WORKFLOW_NOT_FOUND,
    MAX_PYTHON_EXCLUSIVE,
    MIN_PYTHON,
    POLICY_OPERATOR_AGENT_ID,
)
from sentinelforge.evaluations.analyzer import analyze_suite
from sentinelforge.evaluations.baselines import BaselineManager
from sentinelforge.evaluations.loader import (
    EvaluationLoader,
    LoadedEvaluationDataset,
    LoadedEvaluationSuite,
)
from sentinelforge.evaluations.models import (
    AssertionResult,
    BaselineSnapshot,
    EvaluationCaseResult,
    EvaluationRun,
    RegressionCaseComparison,
    RegressionComparison,
)
from sentinelforge.evaluations.regressions import RegressionComparator
from sentinelforge.evaluations.reports import EvaluationReportWriter
from sentinelforge.evaluations.runner import EvaluationRunner
from sentinelforge.exceptions import (
    AgentOutputValidationError,
    AgentProfileInvalidError,
    AgentProfileNotFoundError,
    ApprovalAlreadyConsumedError,
    ApprovalCancelledError,
    ApprovalDecisionNotFoundError,
    ApprovalError,
    ApprovalExecutionError,
    ApprovalExecutionNotFoundError,
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalInvalidStateError,
    ApprovalPersistenceError,
    ApprovalRejectedError,
    ApprovalReplayError,
    ApprovalRequestNotFoundError,
    BaselineCreationRejectedError,
    BaselineInvalidStateError,
    BaselineNotFoundError,
    BuildCandidateError,
    BuildCandidateInvalidError,
    BuildCandidateNotFoundError,
    EvaluationDatasetValidationError,
    EvaluationError,
    EvaluationRunNotFoundError,
    EvaluationSuiteNotFoundError,
    EvaluationSuiteValidationError,
    OrchestrationBlockedError,
    OrchestrationBudgetExceededError,
    OrchestrationCanceledError,
    OrchestrationIllegalStateTransitionError,
    OrchestrationIntegrityError,
    OrchestrationRunNotFoundError,
    OrchestrationValidationError,
    PathSecurityError,
    PolicyDecisionNotFoundError,
    PolicyError,
    QualificationComparisonError,
    QualificationError,
    QualificationManifestIntegrityError,
    QualificationReportError,
    QualificationResourceNotFoundError,
    RegressionComparisonError,
    ReleaseConfigurationError,
    ReleaseProfileError,
    ReleaseProfileInvalidError,
    ReleaseProfileNotFoundError,
    ReviewerIdentityError,
    RunNotFoundError,
    RunPersistenceError,
    SentinelForgeError,
    ToolArgumentValidationError,
    ToolCallNotFoundError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPersistenceError,
    ToolSafetyViolationError,
    TraceExportError,
    TraceNotFoundError,
    TracePersistenceError,
    WorkflowInvalidError,
    WorkflowNotFoundError,
)
from sentinelforge.main import initialize_application
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AgentExecutionStatus,
    ApprovalExecutionStatus,
    ApprovalStatus,
    AuditEventType,
    EvaluationOutcome,
    EvaluationRunStatus,
    EvaluationStatus,
    OrchestrationFailureCategory,
    OrchestrationOutcome,
    OrchestrationRunStatus,
    PolicyDecisionType,
    PolicyEvaluationStatus,
    QualificationComparisonSeverity,
    QualificationComparisonStatus,
    RegressionSeverity,
    RegressionStatus,
    ReleaseQualificationDecision,
    RunStatus,
    Severity,
    ToolExecutionStatus,
)
from sentinelforge.models.run import RunRecord, RunSummary
from sentinelforge.models.task import AgentTask
from sentinelforge.models.trace import TraceSpan, TraceTimeline
from sentinelforge.orchestrations.analyzer import analyze_workflow
from sentinelforge.orchestrations.loader import OrchestrationLoader
from sentinelforge.orchestrations.models import (
    AgentMessage,
    AgentProfile,
    AgentTaskAttempt,
    OrchestratedAgentTask,
    OrchestrationRun,
    WorkflowDefinition,
    WorkflowResult,
)
from sentinelforge.policies.analyzer import analyze_policy_set
from sentinelforge.policies.context import build_policy_evaluation_context
from sentinelforge.policies.models import PolicyDecision, PolicyRule, PolicySet, PolicySetRecord
from sentinelforge.releases.analyzer import analyze_release_profile
from sentinelforge.releases.engine import (
    BuildCandidateManager,
    ReleaseQualificationService,
)
from sentinelforge.releases.models import (
    BuildCandidate,
    QualificationComparison,
    QualificationInputRecord,
    QualificationRule,
    QualificationRuleResult,
    QualificationRun,
    ReleaseProfile,
)
from sentinelforge.releases.profile_loader import ReleaseProfileLoader
from sentinelforge.releases.reports import ReleaseManifestWriter, ReleaseReportWriter
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.services.application import (
    build_approval_service,
    build_default_registry,
    build_orchestration_service,
    build_policy_engine,
    build_run_manager,
    build_tool_gateway,
    load_active_policy_set,
    load_agent_task_from_file,
    register_active_policy_set,
)
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.approval_repository import ApprovalRepository
from sentinelforge.storage.repositories.build_candidate_repository import (
    BuildCandidateRepository,
)
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from sentinelforge.storage.repositories.evidence_repository import EvidenceRepository
from sentinelforge.storage.repositories.orchestration_repository import OrchestrationRepository
from sentinelforge.storage.repositories.policy_repository import PolicyRepository
from sentinelforge.storage.repositories.qualification_comparison_repository import (
    QualificationComparisonRepository,
)
from sentinelforge.storage.repositories.release_profile_repository import ReleaseProfileRepository
from sentinelforge.storage.repositories.release_qualification_repository import (
    ReleaseQualificationRepository,
)
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.storage.repositories.trace_repository import TraceRepository
from sentinelforge.tools.base import ToolExecutionContext
from sentinelforge.tools.builtins import (
    build_builtin_tool_registry,
    register_builtin_tool_definitions,
)
from sentinelforge.tools.identifiers import generate_tool_call_id
from sentinelforge.tools.models import (
    ToolCallRequest,
    ToolCallResult,
    ToolDefinition,
    ToolEvidence,
    ToolExecutionRecord,
)
from sentinelforge.tools.safety import validate_gateway_tool_invariants
from sentinelforge.tracing.export import TraceExporter
from sentinelforge.tracing.recorder import TraceRecorder
from sentinelforge.tracing.sanitizer import TraceSanitizer

app = typer.Typer(help="SentinelForge local-first AI agent governance foundation.")
config_app = typer.Typer(help="Configuration commands.")
db_app = typer.Typer(help="Database commands.")
agents_app = typer.Typer(help="Agent registry commands.")
task_app = typer.Typer(help="Task validation commands.")
runs_app = typer.Typer(help="Stored run commands.")
traces_app = typer.Typer(help="Structured trace commands.")
audit_app = typer.Typer(help="Audit event commands.")
tools_app = typer.Typer(help="Controlled tool commands.")
tool_calls_app = typer.Typer(help="Persisted tool-call commands.")
evidence_app = typer.Typer(help="Evidence record commands.")
policies_app = typer.Typer(help="Deterministic policy commands.")
policy_decisions_app = typer.Typer(help="Persisted policy-decision commands.")
approvals_app = typer.Typer(help="Human approval gate commands.")
evaluations_app = typer.Typer(help="Evidence-based evaluation commands.")
baselines_app = typer.Typer(help="Evaluation baseline commands.")
regressions_app = typer.Typer(help="Regression comparison commands.")
candidates_app = typer.Typer(help="Release build-candidate commands.")
release_profiles_app = typer.Typer(help="Release profile commands.")
releases_app = typer.Typer(help="Release qualification commands.")
agent_profiles_app = typer.Typer(help="Controlled orchestration agent profile commands.")
workflows_app = typer.Typer(help="Controlled orchestration workflow commands.")
orchestrations_app = typer.Typer(help="Controlled multi-agent orchestration commands.")
app.add_typer(config_app, name="config")
app.add_typer(db_app, name="db")
app.add_typer(agents_app, name="agents")
app.add_typer(task_app, name="task")
app.add_typer(runs_app, name="runs")
app.add_typer(traces_app, name="traces")
app.add_typer(audit_app, name="audit")
app.add_typer(tools_app, name="tools")
app.add_typer(tool_calls_app, name="tool-calls")
app.add_typer(evidence_app, name="evidence")
app.add_typer(policies_app, name="policies")
app.add_typer(policy_decisions_app, name="policy-decisions")
app.add_typer(approvals_app, name="approvals")
app.add_typer(evaluations_app, name="evaluations")
app.add_typer(baselines_app, name="baselines")
app.add_typer(regressions_app, name="regressions")
app.add_typer(candidates_app, name="candidates")
app.add_typer(release_profiles_app, name="release-profiles")
app.add_typer(releases_app, name="releases")
app.add_typer(agent_profiles_app, name="agent-profiles")
app.add_typer(workflows_app, name="workflows")
app.add_typer(orchestrations_app, name="orchestrations")
console = Console(width=140)


@dataclass(frozen=True)
class DoctorCheck:
    """A single doctor check result."""

    name: str
    passed: bool
    message: str
    critical: bool = True


@app.command()
def version() -> None:
    """Display SentinelForge and runtime version details."""
    table = Table(title="SentinelForge Version")
    table.add_column("Field")
    table.add_column("Value")
    table.add_row("Application", APP_NAME)
    table.add_row("Version", APP_VERSION)
    table.add_row("Python", platform.python_version())
    table.add_row("Platform", platform.platform())
    console.print(table)


@app.command()
def doctor() -> None:
    """Run local environment and configuration health checks."""
    checks = run_doctor_checks()
    table = Table(title="SentinelForge Doctor")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Message")

    for check in checks:
        status = "PASS" if check.passed else "FAIL"
        style = "green" if check.passed else "red"
        table.add_row(check.name, f"[{style}]{status}[/{style}]", check.message)

    console.print(table)

    has_critical_failure = any(check.critical and not check.passed for check in checks)
    if has_critical_failure:
        raise typer.Exit(code=1)


@app.command()
def init() -> None:
    """Initialize SentinelForge local storage and logging."""
    try:
        messages = initialize_application()
    except SentinelForgeError as exc:
        console.print(f"[red]Initialization failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    for message in messages:
        console.print(message)


@config_app.command("show")
def show_config() -> None:
    """Display sanitized validated configuration."""
    try:
        settings = load_settings()
    except SentinelForgeError as exc:
        console.print(f"[red]Configuration failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(json.dumps(settings.sanitized_dict(), indent=2, sort_keys=True))


@db_app.command("status")
def db_status() -> None:
    """Display SQLite status details."""
    try:
        settings = load_settings()
        status = DatabaseManager.from_settings(settings).status()
    except SentinelForgeError as exc:
        console.print(f"[red]Database status failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title="SentinelForge Database")
    table.add_column("Field")
    table.add_column("Value")
    table.add_row("Database path", _display_path(status.path, settings.project_root))
    table.add_row("Connectivity", "connected" if status.connected else "failed")
    table.add_row("Journal mode", status.journal_mode)
    table.add_row("Foreign keys", "enabled" if status.foreign_keys_enabled else "disabled")
    table.add_row("Schema version", status.schema_version)
    table.add_row("Migration count", str(status.migration_count))
    console.print(table)


@agents_app.command("list")
def list_agents() -> None:
    """Display registered Phase 1 agent adapters."""
    registry = build_default_registry()
    table = Table(title="Registered Agents")
    table.add_column("Agent ID")
    table.add_column("Name")
    for agent in registry.list_agents():
        table.add_row(agent.agent_id, agent.name)
    console.print(table)


@task_app.command("validate")
def validate_task(
    task_file: Path,
    max_bytes: Annotated[
        int,
        typer.Option(
            min=1,
            max=DEFAULT_TASK_FILE_MAX_BYTES,
            help="Maximum accepted task JSON size in bytes.",
        ),
    ] = DEFAULT_TASK_FILE_MAX_BYTES,
) -> None:
    """Validate a local JSON task file without executing it."""
    try:
        settings = load_settings()
        task = load_agent_task_from_file(task_file, settings, max_bytes=max_bytes)
    except SentinelForgeError as exc:
        console.print(f"[red]FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc

    console.print("[green]PASS[/green] Task file is valid.")
    console.print(f"Task ID: {task.task_id}")
    console.print(f"Agent: {task.agent_id}")


@app.command("run")
def run_task(
    task_file: Path,
    max_bytes: Annotated[
        int,
        typer.Option(
            min=1,
            max=DEFAULT_TASK_FILE_MAX_BYTES,
            help="Maximum accepted task JSON size in bytes.",
        ),
    ] = DEFAULT_TASK_FILE_MAX_BYTES,
) -> None:
    """Run a validated task through the deterministic Phase 1 harness."""
    try:
        settings = load_settings()
        task = load_agent_task_from_file(task_file, settings, max_bytes=max_bytes)
        manager = build_run_manager(settings)
        summary = manager.run_task(task)
    except RunPersistenceError as exc:
        console.print(f"[red]Persistence failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Run failed before execution:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc

    _print_run_summary(summary)
    raise typer.Exit(code=_exit_code_for_summary(summary))


@runs_app.command("list")
def list_runs(
    limit: Annotated[int, typer.Option(min=1, max=100, help="Maximum recent runs to show.")] = 10,
) -> None:
    """Display recent persisted runs."""
    try:
        settings = load_settings()
        database = DatabaseManager.from_settings(settings)
        database.initialize_schema(
            application_name=settings.application.name,
            application_version=settings.application.version,
        )
        with database.connection() as connection:
            rows = RunRepository().list_recent_runs(connection, limit=limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list runs:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    table = Table(title="Recent Runs")
    table.add_column("Run ID", overflow="fold")
    table.add_column("Task ID", overflow="fold")
    table.add_column("Agent ID", overflow="fold")
    table.add_column("Status")
    table.add_column("Evaluation")
    table.add_column("Created At")
    for row in rows:
        table.add_row(
            row["run_id"],
            row["task_id"],
            row["agent_id"],
            row["status"],
            row["evaluation_status"],
            row["created_at"],
        )
    console.print(table)


@runs_app.command("show")
def show_run(run_id: str) -> None:
    """Display sanitized details for one persisted run."""
    try:
        settings = load_settings()
        database = DatabaseManager.from_settings(settings)
        database.initialize_schema(
            application_name=settings.application.name,
            application_version=settings.application.version,
        )
        with database.connection() as connection:
            summary = RunRepository().get_run_summary(connection, run_id)
    except RunNotFoundError as exc:
        console.print(f"[red]Run not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show run:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    _print_run_summary(summary, detailed=True)


@traces_app.command("list")
def list_traces(
    limit: Annotated[int | None, typer.Option(help="Maximum recent traces to show.")] = None,
) -> None:
    """Display recent structured traces."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tracing.default_list_limit,
            settings.tracing.maximum_list_limit,
        )
        database = DatabaseManager.from_settings(settings)
        database.initialize_schema(
            application_name=settings.application.name,
            application_version=settings.application.version,
        )
        with database.connection() as connection:
            rows = TraceRepository().list_traces(connection, limit=safe_limit)
    except ValueError as exc:
        console.print(f"[red]Invalid trace list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list traces:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    table = Table(title="Recent Traces")
    table.add_column("Trace ID", overflow="fold")
    table.add_column("Run ID", overflow="fold")
    table.add_column("Task ID", overflow="fold")
    table.add_column("Agent ID", overflow="fold")
    table.add_column("Status")
    table.add_column("Spans")
    table.add_column("Events")
    table.add_column("Started At")
    table.add_column("Duration ms")
    for row in rows:
        table.add_row(
            row.trace_id,
            row.run_id,
            row.task_id,
            row.agent_id,
            row.status.value,
            str(row.span_count),
            str(row.event_count),
            _datetime_display(row.started_at),
            "" if row.duration_ms is None else str(row.duration_ms),
        )
    console.print(table)


@traces_app.command("show")
def show_trace(trace_id: str) -> None:
    """Display one structured trace timeline."""
    try:
        timeline = _load_trace_timeline(trace_id=trace_id)
    except TraceNotFoundError as exc:
        console.print(f"[red]Trace not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show trace:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_trace_timeline(timeline)


@traces_app.command("run")
def show_trace_for_run(run_id: str) -> None:
    """Resolve a run ID to its trace and display the timeline."""
    try:
        timeline = _load_trace_timeline(run_id=run_id)
    except TraceNotFoundError as exc:
        console.print(f"[red]Trace not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show trace for run:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_trace_timeline(timeline)


@traces_app.command("export")
def export_trace(
    trace_id: str,
    output: Annotated[Path, typer.Option("--output", "-o", help="Trace JSON output path.")],
    overwrite: Annotated[bool, typer.Option(help="Overwrite an existing export file.")] = False,
) -> None:
    """Export a sanitized trace timeline as JSON."""
    try:
        settings = load_settings()
        timeline = _load_trace_timeline(trace_id=trace_id, settings=settings)
        output_path = TraceExporter().write(
            timeline=timeline,
            output_path=output,
            settings=settings,
            overwrite=overwrite,
        )
    except TraceNotFoundError as exc:
        console.print(f"[red]Trace not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except (PathSecurityError, TraceExportError) as exc:
        console.print(f"[red]Trace export rejected:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not export trace:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    console.print(
        f"[green]Exported trace:[/green] {_display_path(output_path, settings.project_root)}"
    )


@audit_app.command("list")
def list_audit_events(
    limit: Annotated[int | None, typer.Option(help="Maximum recent audit events to show.")] = None,
) -> None:
    """Display recent audit events without expanding full payloads."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tracing.default_list_limit,
            settings.tracing.maximum_list_limit,
        )
        database = DatabaseManager.from_settings(settings)
        with database.connection() as connection:
            rows = RunRepository().list_audit_events(connection, limit=safe_limit)
    except ValueError as exc:
        console.print(f"[red]Invalid audit list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list audit events:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    table = Table(title="Recent Audit Events")
    table.add_column("ID", justify="right")
    table.add_column("Event")
    table.add_column("Severity")
    table.add_column("Message", overflow="fold")
    table.add_column("Created At")
    for row in rows:
        table.add_row(
            str(row["id"]),
            row["event_type"],
            row["severity"],
            _safe_audit_text(row["message"]),
            row["created_at"],
        )
    console.print(table)


@audit_app.command("show")
def show_audit_event(audit_event_id: int) -> None:
    """Display one audit event with bounded sanitized details."""
    try:
        settings = load_settings()
        database = DatabaseManager.from_settings(settings)
        with database.connection() as connection:
            row = RunRepository().get_audit_event(connection, audit_event_id)
    except RunNotFoundError as exc:
        console.print(f"[red]Audit event not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show audit event:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    lines = [
        f"Audit Event ID: {row['id']}",
        f"Event Type: {row['event_type']}",
        f"Severity: {row['severity']}",
        f"Message: {_safe_audit_text(row['message'])}",
        f"Created At: {row['created_at']}",
        f"Details: {_safe_audit_details(row['details_json'])}",
    ]
    console.print(Panel("\n".join(lines), title="Audit Event"))


@audit_app.command("verify")
def verify_audit_events(
    limit: Annotated[
        int | None,
        typer.Option(help="Maximum recent audit events to verify."),
    ] = None,
) -> None:
    """Verify recent audit rows have parseable details and required fields."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tracing.default_list_limit,
            settings.tracing.maximum_list_limit,
        )
        database = DatabaseManager.from_settings(settings)
        with database.connection() as connection:
            checked, invalid = RunRepository().verify_audit_events(
                connection,
                limit=safe_limit,
            )
    except ValueError as exc:
        console.print(f"[red]Invalid audit verification limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not verify audit events:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    if invalid:
        console.print(f"[red]Audit verification: FAIL[/red] invalid={invalid}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR)
    console.print("[green]Audit verification: PASS[/green]")
    console.print(f"Events checked: {checked}")


@tools_app.command("list")
def list_tools(
    limit: Annotated[int | None, typer.Option(help="Maximum tools to show.")] = None,
) -> None:
    """Display registered controlled tools."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tools.default_list_limit,
            settings.tools.maximum_list_limit,
        )
        definitions = _load_tool_definitions(settings, limit=safe_limit)
    except ValueError as exc:
        console.print(f"[red]Invalid tool list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list tools:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    table = Table(title="Controlled Tools")
    table.add_column("Tool Name")
    table.add_column("Version")
    table.add_column("Risk")
    table.add_column("Read Only")
    table.add_column("Network")
    table.add_column("Enabled")
    for definition in definitions:
        table.add_row(
            definition.tool_name,
            definition.version,
            definition.risk_level.value,
            "yes" if definition.read_only else "no",
            "yes" if definition.requires_network else "no",
            "yes" if definition.enabled else "no",
        )
    console.print(table)


@tools_app.command("show")
def show_tool(tool_name: str) -> None:
    """Display sanitized metadata and argument schema for one tool."""
    try:
        registry = build_builtin_tool_registry()
        tool = registry.get(tool_name)
    except ToolNotFoundError as exc:
        console.print(f"[red]Tool not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show tool:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc

    definition = tool.definition
    lines = [
        f"Tool Name: {definition.tool_name}",
        f"Display Name: {definition.display_name}",
        f"Version: {definition.version}",
        f"Risk: {definition.risk_level.value}",
        f"Enabled: {definition.enabled}",
        f"Deterministic: {definition.deterministic}",
        f"Read Only: {definition.read_only}",
        f"Network: {definition.requires_network}",
        f"Requires Approval: {definition.requires_approval}",
        f"Argument Schema: {definition.argument_schema_name}",
        "Metadata:",
        json.dumps(definition.metadata, indent=2, sort_keys=True),
        "Schema:",
        json.dumps(tool.argument_model.model_json_schema(), indent=2, sort_keys=True),
    ]
    console.print(Panel("\n".join(lines), title="Tool Definition"))


@tools_app.command("validate")
def validate_tool_arguments(
    tool_name: str,
    arguments: Annotated[Path, typer.Option("--arguments", "-a", help="JSON arguments file.")],
) -> None:
    """Validate tool arguments without executing the tool."""
    try:
        settings = load_settings()
        payload = _read_arguments_file(arguments, settings)
        tool = build_builtin_tool_registry().get(tool_name)
        tool.argument_model.model_validate(payload)
    except ToolNotFoundError as exc:
        console.print(f"[red]Tool not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except (ToolArgumentValidationError, ValueError) as exc:
        console.print(f"[red]FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_ARGUMENT_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_ARGUMENT_ERROR) from exc
    except Exception as exc:
        console.print(f"[red]FAIL[/red] Tool argument validation failed: {exc}")
        raise typer.Exit(code=EXIT_TOOL_ARGUMENT_ERROR) from exc

    console.print("[green]PASS[/green] Tool arguments are valid.")
    console.print(f"Tool: {tool.definition.tool_name}")


@tools_app.command("execute")
def execute_tool(
    tool_name: str,
    arguments: Annotated[Path, typer.Option("--arguments", "-a", help="JSON arguments file.")],
) -> None:
    """Execute a tool through the controlled gateway as an operator test."""
    try:
        settings = load_settings()
        payload = _read_arguments_file(arguments, settings)
        result = _execute_operator_tool(settings, tool_name=tool_name, arguments=payload)
    except ToolNotFoundError as exc:
        console.print(f"[red]Tool not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except ToolArgumentValidationError as exc:
        console.print(f"[red]Tool arguments invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_ARGUMENT_ERROR) from exc
    except ToolSafetyViolationError as exc:
        console.print(f"[red]Tool blocked:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_BLOCKED) from exc
    except ToolPersistenceError as exc:
        console.print(f"[red]Tool gateway persistence failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_GATEWAY_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Tool execution failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_GATEWAY_ERROR) from exc

    _print_tool_result(result)
    raise typer.Exit(code=_exit_code_for_tool_result(result))


@tool_calls_app.command("list")
def list_tool_calls(
    limit: Annotated[int | None, typer.Option(help="Maximum recent tool calls to show.")] = None,
) -> None:
    """Display persisted tool-call records."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tools.default_list_limit,
            settings.tools.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = ToolRepository().list_tool_calls(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list tool calls:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc

    table = Table(title="Recent Tool Calls")
    table.add_column("Tool Call ID", overflow="fold")
    table.add_column("Run ID", overflow="fold")
    table.add_column("Tool Name")
    table.add_column("Status")
    table.add_column("Duration ms")
    table.add_column("Created At")
    for row in rows:
        table.add_row(
            row.tool_call_id,
            row.run_id,
            row.tool_name,
            row.status.value,
            str(row.duration_ms),
            _datetime_display(row.created_at),
        )
    console.print(table)


@tool_calls_app.command("show")
def show_tool_call(tool_call_id: str) -> None:
    """Display one persisted tool-call record."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            record = ToolRepository().get_tool_call(connection, tool_call_id)
    except ToolCallNotFoundError as exc:
        console.print(f"[red]Tool call not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show tool call:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_tool_call(record)


@evidence_app.command("show")
def show_evidence(evidence_id: str) -> None:
    """Display one compact evidence reference."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            evidence = EvidenceRepository().get_evidence(connection, evidence_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Evidence not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    _print_evidence([evidence], title="Evidence")


@evidence_app.command("run")
def show_evidence_for_run(
    run_id: str,
    limit: Annotated[int | None, typer.Option(help="Maximum evidence records to show.")] = None,
) -> None:
    """Display evidence records associated with one run."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.tools.default_list_limit,
            settings.tools.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvidenceRepository().list_evidence_for_run(
                connection,
                run_id,
                limit=safe_limit,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list evidence:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_evidence(rows, title="Run Evidence")


@policies_app.command("list")
def list_policies(
    limit: Annotated[int | None, typer.Option(help="Maximum policy sets to show.")] = None,
) -> None:
    """Display persisted policy-set snapshots."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.policies.default_list_limit,
            settings.policies.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = PolicyRepository().list_policy_sets(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list policies:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_policy_sets(rows)


@policies_app.command("show")
def show_policy() -> None:
    """Display the active validated policy set from configuration."""
    try:
        settings = load_settings()
        loaded = load_active_policy_set(settings)
    except PolicyError as exc:
        console.print(f"[red]Policy load failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_POLICY_ERROR) from exc
    _print_active_policy(loaded.policy_set, loaded.content_hash, loaded.source_path)


@policies_app.command("rules")
def list_policy_rules(
    limit: Annotated[int | None, typer.Option(help="Maximum policy rules to show.")] = None,
) -> None:
    """Display active policy rules in evaluation order."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.policies.default_list_limit,
            settings.policies.maximum_list_limit,
        )
        loaded = load_active_policy_set(settings)
    except ValueError as exc:
        console.print(f"[red]Invalid policy rule list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except PolicyError as exc:
        console.print(f"[red]Policy load failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_POLICY_ERROR) from exc
    rules = sorted(loaded.policy_set.rules, key=lambda rule: (-rule.priority, rule.rule_id))
    _print_policy_rules(rules[:safe_limit], title="Active Policy Rules")


@policies_app.command("validate")
def validate_policy() -> None:
    """Validate the active policy file and print static diagnostics."""
    try:
        settings = load_settings()
        loaded = load_active_policy_set(settings)
        report = analyze_policy_set(
            loaded.policy_set,
            known_tool_names=_known_tool_names(),
        )
    except PolicyError as exc:
        console.print(f"[red]FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_POLICY_ERROR) from exc
    console.print("[green]PASS[/green] Policy file is valid.")
    _print_policy_analysis(report.model_dump(mode="json"))


@policies_app.command("analyze")
def analyze_policy() -> None:
    """Run conservative static analysis against the active policy set."""
    try:
        settings = load_settings()
        loaded = load_active_policy_set(settings)
        report = analyze_policy_set(
            loaded.policy_set,
            known_tool_names=_known_tool_names(),
        )
    except PolicyError as exc:
        console.print(f"[red]Policy analysis failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_POLICY_ERROR) from exc
    _print_policy_analysis(report.model_dump(mode="json"))


@policies_app.command("simulate")
def simulate_policy(
    tool_name: str,
    arguments: Annotated[Path, typer.Option("--arguments", "-a", help="JSON arguments file.")],
    agent_id: Annotated[
        str,
        typer.Option(help="Agent identity to evaluate against policy."),
    ] = "deterministic-tool-agent",
) -> None:
    """Evaluate policy for one tool request without executing the tool."""
    try:
        settings = load_settings()
        payload = _read_arguments_file(arguments, settings)
        decision = _simulate_policy_decision(
            settings,
            tool_name=tool_name,
            arguments=payload,
            agent_id=agent_id,
        )
    except ToolNotFoundError as exc:
        console.print(f"[red]Tool not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except ToolArgumentValidationError as exc:
        console.print(f"[red]Tool arguments invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_ARGUMENT_ERROR) from exc
    except ToolSafetyViolationError as exc:
        console.print(f"[red]Tool blocked before policy:[/red] {exc}")
        raise typer.Exit(code=EXIT_TOOL_BLOCKED) from exc
    except PolicyError as exc:
        console.print(f"[red]Policy simulation failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_POLICY_ERROR) from exc

    _print_policy_decision(decision, title="Policy Simulation")
    raise typer.Exit(code=_exit_code_for_policy_decision(decision))


@policy_decisions_app.command("list")
def list_policy_decisions(
    limit: Annotated[int | None, typer.Option(help="Maximum policy decisions to show.")] = None,
) -> None:
    """Display recent persisted policy decisions."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.policies.default_list_limit,
            settings.policies.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = PolicyRepository().list_policy_decisions(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list policy decisions:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_policy_decisions(rows, title="Recent Policy Decisions")


@policy_decisions_app.command("show")
def show_policy_decision(policy_decision_id: str) -> None:
    """Display one persisted policy decision."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            decision = PolicyRepository().get_policy_decision(connection, policy_decision_id)
    except PolicyDecisionNotFoundError as exc:
        console.print(f"[red]Policy decision not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show policy decision:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_policy_decision(decision, title="Policy Decision")


@policy_decisions_app.command("tool-call")
def show_policy_decision_for_tool_call(tool_call_id: str) -> None:
    """Resolve a tool-call ID to its persisted policy decision."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            decision = PolicyRepository().get_policy_decision_for_tool_call(
                connection,
                tool_call_id,
            )
    except PolicyDecisionNotFoundError as exc:
        console.print(f"[red]Policy decision not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show policy decision:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_policy_decision(decision, title="Tool Call Policy Decision")


@policy_decisions_app.command("run")
def show_policy_decisions_for_run(
    run_id: str,
    limit: Annotated[int | None, typer.Option(help="Maximum policy decisions to show.")] = None,
) -> None:
    """Display policy decisions associated with one run."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.policies.default_list_limit,
            settings.policies.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = PolicyRepository().list_policy_decisions_for_run(
                connection,
                run_id,
                limit=safe_limit,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list policy decisions:[/red] {exc}")
        raise typer.Exit(code=EXIT_PERSISTENCE_ERROR) from exc
    _print_policy_decisions(rows, title="Run Policy Decisions")


@approvals_app.command("list")
def list_approvals(
    limit: Annotated[int | None, typer.Option(help="Maximum approval requests to show.")] = None,
) -> None:
    """Display persisted approval requests."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            rows = service.list_requests(connection, limit=limit)
    except ValueError as exc:
        console.print(f"[red]Invalid approval list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except ApprovalError as exc:
        console.print(f"[red]Could not list approvals:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list approvals:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_summaries(rows, title="Approval Requests")


@approvals_app.command("pending")
def list_pending_approvals(
    limit: Annotated[int | None, typer.Option(help="Maximum pending requests to show.")] = None,
) -> None:
    """Display active pending approval requests."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            rows = service.list_requests(connection, limit=limit, status=ApprovalStatus.PENDING)
    except ValueError as exc:
        console.print(f"[red]Invalid approval list limit:[/red] {exc}")
        raise typer.Exit(code=EXIT_VALIDATION_ERROR) from exc
    except ApprovalError as exc:
        console.print(f"[red]Could not list pending approvals:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list pending approvals:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_summaries(rows, title="Pending Approval Requests")


@approvals_app.command("show")
def show_approval(approval_request_id: str) -> None:
    """Display sanitized approval review information."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            view = service.get_review_view(connection, approval_request_id)
    except ApprovalError as exc:
        console.print(f"[red]Could not show approval:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show approval:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_review(view)


@approvals_app.command("approve")
def approve_approval(
    approval_request_id: str,
    reviewer: Annotated[str, typer.Option("--reviewer", help="Local reviewer identity.")],
    reason: Annotated[
        str | None,
        typer.Option("--reason", help="Optional approval reason."),
    ] = None,
) -> None:
    """Record an approval decision without executing the tool."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            request, decision = service.approve_request(
                connection,
                approval_request_id,
                reviewer_id=reviewer,
                reason=reason,
            )
    except ApprovalError as exc:
        console.print(f"[red]Approval failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Approval failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_decision(decision)
    console.print("[green]Approval recorded.[/green]")
    console.print(f"Approval Status: {request.status.value}")
    console.print("Tool Executed: no")
    console.print("Use approvals resume to execute through controlled validation.")


@approvals_app.command("reject")
def reject_approval(
    approval_request_id: str,
    reviewer: Annotated[str, typer.Option("--reviewer", help="Local reviewer identity.")],
    reason: Annotated[str, typer.Option("--reason", help="Required rejection reason.")],
) -> None:
    """Record a rejection decision without executing the tool."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            request, decision = service.reject_request(
                connection,
                approval_request_id,
                reviewer_id=reviewer,
                reason=reason,
            )
    except ApprovalError as exc:
        console.print(f"[red]Rejection failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Rejection failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_decision(decision)
    console.print("[green]Approval rejected.[/green]")
    console.print(f"Approval Status: {request.status.value}")
    console.print("Tool Executed: no")


@approvals_app.command("cancel")
def cancel_approval(
    approval_request_id: str,
    reviewer: Annotated[str, typer.Option("--reviewer", help="Local reviewer identity.")],
    reason: Annotated[str, typer.Option("--reason", help="Required cancellation reason.")],
) -> None:
    """Cancel a pending or approved request without execution."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            request = service.cancel_request(
                connection,
                approval_request_id,
                reviewer_id=reviewer,
                reason=reason,
            )
    except ApprovalError as exc:
        console.print(f"[red]Cancellation failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Cancellation failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    console.print("[green]Approval cancelled.[/green]")
    console.print(f"Approval Status: {request.status.value}")
    console.print("Tool Executed: no")


@approvals_app.command("resume")
def resume_approval(
    approval_request_id: str,
    operator: Annotated[str, typer.Option("--operator", help="Local operator identity.")],
) -> None:
    """Execute an approved request through the controlled resume path."""
    try:
        result = _resume_approval_request(
            approval_request_id=approval_request_id,
            operator_id=operator,
        )
    except ApprovalError as exc:
        console.print(f"[red]Approval resume failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except (ToolSafetyViolationError, ToolNotFoundError) as exc:
        console.print(f"[red]Approved execution blocked:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_CURRENT_POLICY_BLOCKED) from exc
    except ToolExecutionError as exc:
        console.print(f"[red]Approved execution failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_EXECUTION_FAILED) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Approval resume failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_resume_result(result)
    if result.execution_status is ApprovalExecutionStatus.SUCCEEDED:
        raise typer.Exit(code=EXIT_SUCCESS)
    if result.execution_status is ApprovalExecutionStatus.BLOCKED:
        raise typer.Exit(code=EXIT_APPROVAL_CURRENT_POLICY_BLOCKED)
    raise typer.Exit(code=EXIT_APPROVAL_EXECUTION_FAILED)


@approvals_app.command("decision")
def show_approval_decision(approval_request_id: str) -> None:
    """Display immutable reviewer decision details."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            service.get_request(connection, approval_request_id)
            decision = ApprovalRepository().get_decision_for_request(
                connection,
                approval_request_id,
            )
    except ApprovalDecisionNotFoundError as exc:
        console.print(f"[red]Approval decision not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INVALID_STATE) from exc
    except ApprovalError as exc:
        console.print(f"[red]Could not show approval decision:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show approval decision:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_decision(decision)


@approvals_app.command("execution")
def show_approval_execution(approval_request_id: str) -> None:
    """Display resumed execution linkage for an approval request."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            service.get_request(connection, approval_request_id)
            execution = ApprovalRepository().get_execution_for_request(
                connection,
                approval_request_id,
            )
    except ApprovalExecutionNotFoundError as exc:
        console.print(f"[red]Approval execution not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INVALID_STATE) from exc
    except ApprovalError as exc:
        console.print(f"[red]Could not show approval execution:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show approval execution:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_execution(execution)


@approvals_app.command("run")
def show_approvals_for_run(
    run_id: str,
    limit: Annotated[int | None, typer.Option(help="Maximum approval requests to show.")] = None,
) -> None:
    """Display approval requests linked to an original or resumed run."""
    try:
        _, database, service = _approval_dependencies()
        with database.connection() as connection:
            rows = service.list_requests(connection, limit=limit, run_id=run_id)
    except ApprovalError as exc:
        console.print(f"[red]Could not list run approvals:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_approval_exception(exc)) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list run approvals:[/red] {exc}")
        raise typer.Exit(code=EXIT_APPROVAL_INTERNAL_ERROR) from exc
    _print_approval_summaries(rows, title="Run Approval Requests")


@evaluations_app.command("datasets")
def list_evaluation_datasets() -> None:
    """List local evaluation dataset files."""
    try:
        settings = load_settings()
        loader = EvaluationLoader(settings)
        rows = [loader.load_dataset_path(path) for path in loader.list_dataset_files()]
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list evaluation datasets:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc

    table = Table(title="Evaluation Datasets")
    table.add_column("Dataset ID")
    table.add_column("Version")
    table.add_column("Cases", justify="right")
    table.add_column("Hash", overflow="fold")
    table.add_column("Source", overflow="fold")
    for row in rows:
        table.add_row(
            row.dataset.dataset_id,
            row.dataset.version,
            str(len(row.dataset.test_cases)),
            row.content_hash,
            row.source_path_display,
        )
    console.print(table)


@evaluations_app.command("validate")
def validate_evaluation_resource(path: Path) -> None:
    """Validate a local evaluation dataset or suite without executing it."""
    try:
        settings = load_settings()
        loader = EvaluationLoader(settings)
        loaded = _load_evaluation_resource(loader, path)
    except (
        EvaluationDatasetValidationError,
        EvaluationSuiteValidationError,
        PathSecurityError,
    ) as exc:
        console.print(f"[red]Validation: FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Validation failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc

    if isinstance(loaded, tuple):
        suite, case_count, assertion_count = loaded
        console.print("[green]Validation: PASS[/green]")
        console.print(f"Suite: {suite.suite.suite_id}@{suite.suite.version}")
        console.print(f"Cases: {case_count}")
        console.print(f"Assertions: {assertion_count}")
    else:
        assertion_count = sum(len(case.assertions) for case in loaded.dataset.test_cases)
        console.print("[green]Validation: PASS[/green]")
        console.print(f"Dataset: {loaded.dataset.dataset_id}@{loaded.dataset.version}")
        console.print(f"Cases: {len(loaded.dataset.test_cases)}")
        console.print(f"Assertions: {assertion_count}")


@evaluations_app.command("analyze")
def analyze_evaluation_suite(suite_id: str) -> None:
    """Run conservative static analysis for a suite without executing it."""
    try:
        settings = load_settings()
        loaded = EvaluationLoader(settings).load_suite_reference(suite_id)
        report = analyze_suite(
            loaded,
            known_tool_names=_known_tool_names(),
            known_agent_ids={agent.agent_id for agent in build_default_registry().list_agents()},
        )
    except (EvaluationSuiteNotFoundError, EvaluationSuiteValidationError) as exc:
        console.print(f"[red]Evaluation analysis failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Evaluation analysis failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc
    _print_evaluation_analysis(report)
    if not report["valid"]:
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID)


@evaluations_app.command("suites")
def list_evaluation_suites() -> None:
    """List local evaluation suites."""
    try:
        settings = load_settings()
        loader = EvaluationLoader(settings)
        rows = [loader.load_suite_path(path) for path in loader.list_suite_files()]
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list evaluation suites:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc

    table = Table(title="Evaluation Suites")
    table.add_column("Suite ID")
    table.add_column("Version")
    table.add_column("Datasets", justify="right")
    table.add_column("Cases", justify="right")
    table.add_column("Hash", overflow="fold")
    for row in rows:
        case_count = sum(len(dataset.dataset.test_cases) for dataset in row.datasets)
        table.add_row(
            row.suite.suite_id,
            row.suite.version,
            str(len(row.datasets)),
            str(case_count),
            row.content_hash,
        )
    console.print(table)


@evaluations_app.command("suite-show")
def show_evaluation_suite(suite_id: str) -> None:
    """Show one evaluation suite."""
    try:
        settings = load_settings()
        loaded = EvaluationLoader(settings).load_suite_reference(suite_id)
    except EvaluationSuiteNotFoundError as exc:
        console.print(f"[red]Evaluation suite not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show suite:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc
    lines = [
        f"Suite: {loaded.suite.suite_id}@{loaded.suite.version}",
        f"Name: {loaded.suite.name}",
        f"Required Pass Rate: {loaded.suite.required_pass_rate:.2f}",
        f"Fail On Critical Regression: {loaded.suite.fail_on_critical_regression}",
        f"Content Hash: {loaded.content_hash}",
        f"Source: {loaded.source_path_display}",
        "Datasets:",
    ]
    for dataset in loaded.datasets:
        lines.append(
            f"  - {dataset.dataset.dataset_id}@{dataset.dataset.version} "
            f"({len(dataset.dataset.test_cases)} cases)"
        )
    console.print(Panel("\n".join(lines), title="Evaluation Suite"))


@evaluations_app.command("run")
def run_evaluation_suite(
    suite_id: str,
    baseline: Annotated[
        str | None,
        typer.Option("--baseline", help="Optional baseline ID for immediate comparison."),
    ] = None,
) -> None:
    """Execute an evaluation suite through the existing SentinelForge runtime."""
    try:
        settings = load_settings()
        run, comparison_id = EvaluationRunner(settings=settings).run_suite(
            suite_id,
            baseline_id=baseline,
        )
        comparison = None
        if comparison_id is not None:
            database = _initialized_database(settings)
            with database.connection() as connection:
                comparison = EvaluationRepository().get_regression_comparison(
                    connection,
                    comparison_id,
                )
    except (EvaluationSuiteNotFoundError, EvaluationSuiteValidationError) as exc:
        console.print(f"[red]Evaluation suite invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_INVALID) from exc
    except EvaluationError as exc:
        console.print(f"[red]Evaluation run failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc

    _print_evaluation_run_result(run, comparison)
    raise typer.Exit(code=_exit_code_for_evaluation_run(run, comparison))


@evaluations_app.command("list")
def list_evaluation_runs(
    limit: Annotated[int | None, typer.Option(help="Maximum evaluation runs to show.")] = None,
) -> None:
    """List persisted evaluation runs."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.evaluations.default_list_limit,
            settings.evaluations.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_evaluation_runs(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list evaluation runs:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc
    _print_evaluation_runs(rows)


@evaluations_app.command("show")
def show_evaluation_run(evaluation_run_id: str) -> None:
    """Show one persisted evaluation run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            run = EvaluationRepository().get_evaluation_run(connection, evaluation_run_id)
            comparisons = [
                comparison
                for comparison in EvaluationRepository().list_regression_comparisons(
                    connection,
                    limit=200,
                )
                if comparison.current_evaluation_run_id == evaluation_run_id
            ]
    except EvaluationRunNotFoundError as exc:
        console.print(f"[red]Evaluation run not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show evaluation run:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc
    _print_evaluation_run_detail(run, comparisons)


@evaluations_app.command("cases")
def list_evaluation_cases(evaluation_run_id: str) -> None:
    """List case results for an evaluation run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_case_results(connection, evaluation_run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list evaluation cases:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc
    _print_evaluation_cases(rows)


@evaluations_app.command("case")
def show_evaluation_case(case_result_id: str) -> None:
    """Show one case result."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            row = EvaluationRepository().get_case_result(connection, case_result_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show evaluation case:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc
    _print_evaluation_case(row)


@evaluations_app.command("assertions")
def list_evaluation_assertions(case_result_id: str) -> None:
    """List assertion results for a case result."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_assertion_results(connection, case_result_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list assertions:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_RESOURCE_NOT_FOUND) from exc
    _print_assertion_results(rows)


@evaluations_app.command("report")
def write_evaluation_report(evaluation_run_id: str) -> None:
    """Generate or show the deterministic report paths for an evaluation run."""
    try:
        settings = load_settings()
        paths = EvaluationReportWriter(settings=settings).write(evaluation_run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not write evaluation report:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc
    console.print("[green]Evaluation report available.[/green]")
    console.print(f"JSON: {_display_path(paths.json_path, settings.project_root)}")
    console.print(f"Markdown: {_display_path(paths.markdown_path, settings.project_root)}")
    console.print(f"Report Hash: {paths.report_hash}")


@baselines_app.command("list")
def list_baselines(
    limit: Annotated[int | None, typer.Option(help="Maximum baselines to show.")] = None,
) -> None:
    """List evaluation baselines."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.evaluations.default_list_limit,
            settings.evaluations.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_baselines(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list baselines:[/red] {exc}")
        raise typer.Exit(code=EXIT_EVALUATION_INTERNAL_ERROR) from exc
    _print_baselines(rows)


@baselines_app.command("show")
def show_baseline(baseline_id: str) -> None:
    """Show one baseline snapshot."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            baseline = EvaluationRepository().get_baseline(connection, baseline_id)
    except BaselineNotFoundError as exc:
        console.print(f"[red]Baseline not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show baseline:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_INVALID_STATE) from exc
    _print_baseline(baseline)


@baselines_app.command("active")
def show_active_baseline(suite_id: str) -> None:
    """Show the active baseline for a suite."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            baseline = EvaluationRepository().get_active_baseline(connection, suite_id)
    except BaselineNotFoundError as exc:
        console.print(f"[red]Baseline not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show active baseline:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_INVALID_STATE) from exc
    _print_baseline(baseline)


@baselines_app.command("create")
def create_baseline(
    evaluation_run_id: str,
    created_by: Annotated[str, typer.Option("--created-by", help="Local asserted identity.")],
    reason: Annotated[str, typer.Option("--reason", help="Reason for baseline creation.")],
) -> None:
    """Create an explicit active baseline from a completed evaluation run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            baseline, superseded = BaselineManager(settings=settings).create_baseline(
                connection,
                evaluation_run_id,
                created_by=created_by,
                reason=reason,
            )
    except BaselineCreationRejectedError as exc:
        console.print(f"[red]Baseline creation rejected:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_CREATION_REJECTED) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not create baseline:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_INVALID_STATE) from exc
    console.print("[green]Baseline created.[/green]")
    console.print(f"Baseline ID: {baseline.baseline_id}")
    console.print(f"Source Evaluation: {baseline.source_evaluation_run_id}")
    console.print(f"Suite: {baseline.suite_id}@{baseline.suite_version}")
    console.print(f"Created by: {baseline.created_by}")
    console.print(f"Previous baseline superseded: {'yes' if superseded else 'no'}")


@baselines_app.command("invalidate")
def invalidate_baseline(
    baseline_id: str,
    created_by: Annotated[str, typer.Option("--created-by", help="Local asserted identity.")],
    reason: Annotated[str, typer.Option("--reason", help="Invalidation reason.")],
) -> None:
    """Invalidate a baseline."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            baseline = BaselineManager(settings=settings).invalidate_baseline(
                connection,
                baseline_id,
                created_by=created_by,
                reason=reason,
            )
    except BaselineNotFoundError as exc:
        console.print(f"[red]Baseline not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_NOT_FOUND) from exc
    except BaselineInvalidStateError as exc:
        console.print(f"[red]Baseline invalid state:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_INVALID_STATE) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not invalidate baseline:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_INVALID_STATE) from exc
    console.print("[green]Baseline invalidated.[/green]")
    console.print(f"Baseline ID: {baseline.baseline_id}")
    console.print(f"Status: {baseline.status.value}")


@regressions_app.command("compare")
def compare_regression(
    evaluation_run_id: str,
    baseline: Annotated[str, typer.Option("--baseline", help="Baseline ID.")],
) -> None:
    """Compare an evaluation run against a baseline."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            comparison = RegressionComparator(settings=settings).compare(
                connection,
                evaluation_run_id=evaluation_run_id,
                baseline_id=baseline,
                persist=True,
            )
    except BaselineNotFoundError as exc:
        console.print(f"[red]Baseline not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BASELINE_NOT_FOUND) from exc
    except RegressionComparisonError as exc:
        console.print(f"[red]Regression comparison failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_REGRESSION_COMPARISON_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Regression comparison failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_REGRESSION_COMPARISON_ERROR) from exc
    _print_regression_comparison(comparison)
    raise typer.Exit(code=_exit_code_for_regression(comparison))


@regressions_app.command("list")
def list_regressions(
    limit: Annotated[int | None, typer.Option(help="Maximum comparisons to show.")] = None,
) -> None:
    """List regression comparisons."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.evaluations.default_list_limit,
            settings.evaluations.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_regression_comparisons(
                connection,
                limit=safe_limit,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list regressions:[/red] {exc}")
        raise typer.Exit(code=EXIT_REGRESSION_COMPARISON_ERROR) from exc
    _print_regression_comparisons(rows)


@regressions_app.command("show")
def show_regression(comparison_id: str) -> None:
    """Show one regression comparison."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            comparison = EvaluationRepository().get_regression_comparison(
                connection,
                comparison_id,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show regression comparison:[/red] {exc}")
        raise typer.Exit(code=EXIT_REGRESSION_COMPARISON_ERROR) from exc
    _print_regression_comparison(comparison)


@regressions_app.command("cases")
def list_regression_cases(comparison_id: str) -> None:
    """List case comparisons for one regression comparison."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = EvaluationRepository().list_regression_cases(connection, comparison_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list regression cases:[/red] {exc}")
        raise typer.Exit(code=EXIT_REGRESSION_COMPARISON_ERROR) from exc
    _print_regression_cases(rows)


@candidates_app.command("create")
def create_build_candidate(
    name: Annotated[str, typer.Option("--name", help="Candidate name.")],
    version: Annotated[str, typer.Option("--version", help="Candidate version.")],
    created_by: Annotated[str, typer.Option("--created-by", help="Local asserted creator.")],
    source_reference: Annotated[
        str,
        typer.Option("--source-reference", help="Informational source reference."),
    ],
    description: Annotated[str, typer.Option("--description", help="Candidate description.")] = "",
) -> None:
    """Create an explicit immutable build candidate."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            result = BuildCandidateManager(settings=settings).create(
                connection,
                name=name,
                version=version,
                created_by=created_by,
                source_reference=source_reference,
                description=description,
            )
    except BuildCandidateInvalidError as exc:
        console.print(f"[red]Build candidate invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_INVALID) from exc
    except (BuildCandidateError, ReleaseConfigurationError, SentinelForgeError) as exc:
        console.print(f"[red]Could not create build candidate:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_build_candidate(result.candidate)
    console.print(f"Reused Existing: {'yes' if result.reused_existing else 'no'}")


@candidates_app.command("list")
def list_build_candidates(
    limit: Annotated[int | None, typer.Option(help="Maximum candidates to show.")] = None,
) -> None:
    """List build candidates."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.releases.default_list_limit,
            settings.releases.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = BuildCandidateRepository().list(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list build candidates:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_build_candidates(rows)


@candidates_app.command("show")
def show_build_candidate(build_candidate_id: str) -> None:
    """Show one build candidate."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            candidate = BuildCandidateRepository().get(connection, build_candidate_id)
    except BuildCandidateNotFoundError as exc:
        console.print(f"[red]Build candidate not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show build candidate:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_build_candidate(candidate)


@candidates_app.command("verify")
def verify_build_candidate(build_candidate_id: str) -> None:
    """Verify one build-candidate content hash."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            candidate = BuildCandidateRepository().get(connection, build_candidate_id)
            passed = BuildCandidateManager(settings=settings).verify(candidate)
    except BuildCandidateNotFoundError as exc:
        console.print(f"[red]Build candidate not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not verify build candidate:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    console.print("[green]PASS[/green] Build candidate verified." if passed else "[red]FAIL[/red]")
    _print_build_candidate(candidate)
    if not passed:
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_INVALID)


@release_profiles_app.command("validate")
def validate_release_profile(path: Path) -> None:
    """Validate and register a local release profile."""
    try:
        settings = load_settings()
        loaded = ReleaseProfileLoader(settings).load_profile_path(path)
        database = _initialized_database(settings)
        with database.connection() as connection:
            ReleaseProfileRepository().upsert(
                connection,
                loaded.profile,
                content_hash=loaded.content_hash,
                source_path=loaded.source_path_display,
                loaded_at=utc_now(),
            )
            RunRepository().record_audit_event(
                connection,
                event_type=AuditEventType.RELEASE_PROFILE_VALIDATED,
                severity=Severity.INFO,
                message="Release profile validated.",
                details={
                    "profile_id": loaded.profile.profile_id,
                    "version": loaded.profile.version,
                    "content_hash": loaded.content_hash,
                },
            )
    except ReleaseProfileNotFoundError as exc:
        console.print(f"[red]Release profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_NOT_FOUND) from exc
    except (ReleaseProfileInvalidError, PathSecurityError) as exc:
        console.print(f"[red]Validation: FAIL[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not validate release profile:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    console.print("[green]Validation: PASS[/green]")
    _print_release_profile(loaded.profile)
    console.print(f"Source: {loaded.source_path_display}")


@release_profiles_app.command("analyze")
def analyze_release_profile_command(profile: str) -> None:
    """Run conservative static analysis for a release profile."""
    try:
        settings = load_settings()
        loaded = ReleaseProfileLoader(settings).load_profile_reference(profile)
        report = analyze_release_profile(loaded, settings=settings)
    except ReleaseProfileNotFoundError as exc:
        console.print(f"[red]Release profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_NOT_FOUND) from exc
    except (ReleaseProfileInvalidError, PathSecurityError) as exc:
        console.print(f"[red]Release profile invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Release profile analysis failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_release_profile_analysis(report)
    if not report["valid"]:
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID)


@release_profiles_app.command("list")
def list_release_profiles(
    limit: Annotated[int | None, typer.Option(help="Maximum profiles to show.")] = None,
) -> None:
    """List local release profiles."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.releases.default_list_limit,
            settings.releases.maximum_list_limit,
        )
        loader = ReleaseProfileLoader(settings)
        rows = [loader.load_profile_path(path).profile for path in loader.list_profile_files()]
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list release profiles:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    _print_release_profiles(rows[:safe_limit])


@release_profiles_app.command("show")
def show_release_profile(profile: str) -> None:
    """Show one release profile."""
    try:
        settings = load_settings()
        loaded = ReleaseProfileLoader(settings).load_profile_reference(profile)
    except ReleaseProfileNotFoundError as exc:
        console.print(f"[red]Release profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show release profile:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    _print_release_profile(loaded.profile)
    console.print(f"Source: {loaded.source_path_display}")


@release_profiles_app.command("rules")
def list_release_profile_rules(profile: str) -> None:
    """List release profile rules."""
    try:
        settings = load_settings()
        loaded = ReleaseProfileLoader(settings).load_profile_reference(profile)
    except ReleaseProfileNotFoundError as exc:
        console.print(f"[red]Release profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list release profile rules:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    _print_release_profile_rules(loaded.profile.rules)


@releases_app.command("qualify")
def qualify_release(
    build_candidate_id: str,
    profile: Annotated[str, typer.Option("--profile", help="Release profile ID or path.")],
    evaluation_runs: Annotated[
        list[str] | None,
        typer.Option("--evaluation-run", help="Explicit completed evaluation run ID."),
    ] = None,
    latest_compatible: Annotated[
        bool,
        typer.Option("--latest-compatible", help="Use deterministic latest compatible runs."),
    ] = False,
) -> None:
    """Qualify a build candidate against explicit evaluation runs."""
    try:
        settings = load_settings()
        result = ReleaseQualificationService(settings=settings).qualify(
            build_candidate_id=build_candidate_id,
            profile_reference=profile,
            evaluation_run_ids=evaluation_runs or [],
            latest_compatible=latest_compatible,
        )
    except BuildCandidateNotFoundError as exc:
        console.print(f"[red]Build candidate not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_NOT_FOUND) from exc
    except BuildCandidateInvalidError as exc:
        console.print(f"[red]Build candidate invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_BUILD_CANDIDATE_INVALID) from exc
    except ReleaseProfileNotFoundError as exc:
        console.print(f"[red]Release profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_NOT_FOUND) from exc
    except ReleaseProfileError as exc:
        console.print(f"[red]Release profile invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_RELEASE_PROFILE_INVALID) from exc
    except QualificationResourceNotFoundError as exc:
        console.print(f"[red]Qualification resource not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    except (ReleaseConfigurationError, QualificationError, SentinelForgeError) as exc:
        console.print(f"[red]Qualification failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_qualification_run(result.run)
    console.print(f"Manifest: {result.manifest.manifest_hash}")
    console.print(
        f"Report JSON: {_display_path(result.report_paths.json_path, settings.project_root)}"
    )
    _exit_for_qualification_decision(result.run.decision)


@releases_app.command("list")
def list_qualifications(
    limit: Annotated[int | None, typer.Option(help="Maximum qualification runs to show.")] = None,
) -> None:
    """List release qualification runs."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.releases.default_list_limit,
            settings.releases.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = ReleaseQualificationRepository().list_runs(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list qualifications:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_qualification_runs(rows)


@releases_app.command("show")
def show_qualification(qualification_run_id: str) -> None:
    """Show one release qualification run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            run = ReleaseQualificationRepository().get_run(connection, qualification_run_id)
    except QualificationResourceNotFoundError as exc:
        console.print(f"[red]Qualification not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show qualification:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    _print_qualification_run(run)


@releases_app.command("inputs")
def list_qualification_inputs(qualification_run_id: str) -> None:
    """List qualification input summaries."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = ReleaseQualificationRepository().list_inputs(connection, qualification_run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list qualification inputs:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    _print_qualification_inputs(rows)


@releases_app.command("rules")
def list_qualification_rules(qualification_run_id: str) -> None:
    """List qualification rule results."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = ReleaseQualificationRepository().list_rule_results(
                connection,
                qualification_run_id,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list qualification rules:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    _print_qualification_rule_results(rows)


@releases_app.command("manifest")
def write_qualification_manifest(qualification_run_id: str) -> None:
    """Write or show the qualification manifest path."""
    try:
        settings = load_settings()
        path = ReleaseManifestWriter(settings=settings).ensure_file(qualification_run_id)
        database = _initialized_database(settings)
        with database.connection() as connection:
            manifest = ReleaseQualificationRepository().get_manifest(
                connection,
                qualification_run_id,
            )
    except SentinelForgeError as exc:
        console.print(f"[red]Could not write qualification manifest:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    console.print("[green]Qualification manifest available.[/green]")
    console.print(f"JSON: {_display_path(path, settings.project_root)}")
    console.print(f"Manifest Hash: {manifest.manifest_hash}")


@releases_app.command("report")
def write_qualification_report(qualification_run_id: str) -> None:
    """Write deterministic JSON and Markdown qualification reports."""
    try:
        settings = load_settings()
        paths = ReleaseReportWriter(settings=settings).write(qualification_run_id)
    except QualificationReportError as exc:
        console.print(f"[red]Could not write qualification report:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR) from exc
    console.print("[green]Qualification report available.[/green]")
    console.print(f"JSON: {_display_path(paths.json_path, settings.project_root)}")
    console.print(f"Markdown: {_display_path(paths.markdown_path, settings.project_root)}")
    console.print(f"Report Hash: {paths.report_hash}")


@releases_app.command("verify")
def verify_qualification_manifest(qualification_run_id: str) -> None:
    """Verify a persisted qualification manifest and its JSON file."""
    try:
        settings = load_settings()
        verification = ReleaseManifestWriter(settings=settings).verify(qualification_run_id)
        database = _initialized_database(settings)
        with database.connection() as connection:
            RunRepository().record_audit_event(
                connection,
                event_type=AuditEventType.RELEASE_MANIFEST_VERIFIED
                if verification.passed
                else AuditEventType.RELEASE_MANIFEST_INVALID,
                severity=Severity.INFO if verification.passed else Severity.ERROR,
                message=verification.message,
                details={
                    "qualification_run_id": qualification_run_id,
                    "manifest_hash": verification.manifest.manifest_hash,
                },
            )
    except QualificationManifestIntegrityError as exc:
        console.print(f"[red]Manifest integrity failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_MANIFEST_INTEGRITY_FAILURE) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not verify qualification manifest:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_RESOURCE_NOT_FOUND) from exc
    status = "[green]PASS[/green]" if verification.passed else "[red]FAIL[/red]"
    console.print(f"{status} {verification.message}")
    console.print(f"Manifest: {_display_path(verification.path, settings.project_root)}")
    if not verification.passed:
        raise typer.Exit(code=EXIT_QUALIFICATION_MANIFEST_INTEGRITY_FAILURE)


@releases_app.command("compare")
def compare_qualifications(
    previous_qualification_run_id: str,
    current_qualification_run_id: str,
) -> None:
    """Compare two release qualification runs."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            comparison = ReleaseQualificationService(settings=settings).compare(
                connection,
                previous_qualification_run_id=previous_qualification_run_id,
                current_qualification_run_id=current_qualification_run_id,
            )
    except QualificationComparisonError as exc:
        console.print(f"[red]Qualification comparison failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_ERROR) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Qualification comparison failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_ERROR) from exc
    _print_qualification_comparison(comparison)
    _exit_for_qualification_comparison(comparison.status, comparison.severity)


@releases_app.command("comparisons")
def list_qualification_comparisons(
    limit: Annotated[int | None, typer.Option(help="Maximum comparisons to show.")] = None,
) -> None:
    """List qualification comparisons."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.releases.default_list_limit,
            settings.releases.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = QualificationComparisonRepository().list(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list qualification comparisons:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_ERROR) from exc
    _print_qualification_comparisons(rows)


@releases_app.command("comparison-show")
def show_qualification_comparison(comparison_id: str) -> None:
    """Show one qualification comparison."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            comparison = QualificationComparisonRepository().get(connection, comparison_id)
    except QualificationComparisonError as exc:
        console.print(f"[red]Qualification comparison not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_ERROR) from exc
    _print_qualification_comparison(comparison)


@agent_profiles_app.command("validate")
def validate_agent_profile(path: Path) -> None:
    """Validate one local orchestration agent profile."""
    try:
        loaded = OrchestrationLoader(load_settings()).load_profile_path(path)
    except AgentProfileNotFoundError as exc:
        console.print(f"[red]Agent profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_NOT_FOUND) from exc
    except (AgentProfileInvalidError, SentinelForgeError) as exc:
        console.print(f"[red]Agent profile invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_INVALID) from exc
    console.print("[green]Validation: PASS[/green]")
    console.print(f"Profile: {loaded.profile.agent_profile_id}@{loaded.profile.version}")
    console.print(f"Role: {loaded.profile.role.value}")
    console.print(f"Hash: {loaded.content_hash}")


@agent_profiles_app.command("analyze")
def analyze_agent_profile(profile_id_or_path: str) -> None:
    """Analyze one local orchestration agent profile without execution."""
    try:
        loaded = OrchestrationLoader(load_settings()).load_profile_reference(profile_id_or_path)
    except AgentProfileNotFoundError as exc:
        console.print(f"[red]Agent profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_NOT_FOUND) from exc
    except (AgentProfileInvalidError, SentinelForgeError) as exc:
        console.print(f"[red]Agent profile invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_INVALID) from exc
    _print_agent_profile(loaded.profile, loaded.content_hash)


@agent_profiles_app.command("list")
def list_agent_profiles() -> None:
    """List local orchestration agent profile files."""
    try:
        loader = OrchestrationLoader(load_settings())
        profiles = [loader.load_profile_path(path).profile for path in loader.list_profile_files()]
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list agent profiles:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_INVALID) from exc
    _print_agent_profiles(profiles)


@agent_profiles_app.command("show")
def show_agent_profile(profile_id: str) -> None:
    """Show one local orchestration agent profile."""
    try:
        loaded = OrchestrationLoader(load_settings()).load_profile_id(profile_id)
    except AgentProfileNotFoundError as exc:
        console.print(f"[red]Agent profile not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show profile:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_PROFILE_INVALID) from exc
    _print_agent_profile(loaded.profile, loaded.content_hash)


@agent_profiles_app.command("verify")
def verify_agent_profile(profile_id: str) -> None:
    """Verify one local profile hash by reloading the source file."""
    show_agent_profile(profile_id)
    console.print("[green]Profile integrity: PASS[/green]")


@workflows_app.command("validate")
def validate_workflow(path: Path) -> None:
    """Validate one local orchestration workflow file."""
    try:
        loaded = OrchestrationLoader(load_settings()).load_workflow_path(path)
    except WorkflowNotFoundError as exc:
        console.print(f"[red]Workflow not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_NOT_FOUND) from exc
    except (WorkflowInvalidError, SentinelForgeError) as exc:
        console.print(f"[red]Workflow invalid:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_INVALID) from exc
    console.print("[green]Validation: PASS[/green]")
    console.print(f"Workflow: {loaded.workflow.workflow_id}@{loaded.workflow.version}")
    console.print(f"Tasks: {len(loaded.workflow.tasks)}")
    console.print(f"Edges: {len(loaded.workflow.edges)}")
    console.print(f"Hash: {loaded.content_hash}")


@workflows_app.command("analyze")
def analyze_workflow_command(workflow_id_or_path: str) -> None:
    """Analyze a local orchestration workflow without executing agents."""
    try:
        result = analyze_workflow(workflow_id_or_path, load_settings())
    except SentinelForgeError as exc:
        console.print(f"[red]Workflow analysis failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_INVALID) from exc
    _print_workflow_analysis(result)
    if not result.passed:
        raise typer.Exit(code=EXIT_WORKFLOW_INVALID)


@workflows_app.command("list")
def list_workflows() -> None:
    """List local orchestration workflow files."""
    try:
        loader = OrchestrationLoader(load_settings())
        workflows = [
            loader.load_workflow_path(path).workflow
            for path in loader.list_workflow_files()
        ]
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list workflows:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_INVALID) from exc
    _print_workflows(workflows)


@workflows_app.command("show")
def show_workflow(workflow_id: str) -> None:
    """Show one local orchestration workflow."""
    try:
        loaded = OrchestrationLoader(load_settings()).load_workflow_id(workflow_id)
    except WorkflowNotFoundError as exc:
        console.print(f"[red]Workflow not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_NOT_FOUND) from exc
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show workflow:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_INVALID) from exc
    _print_workflow(loaded.workflow, loaded.content_hash)


@workflows_app.command("graph")
def graph_workflow(workflow_id: str) -> None:
    """Display a workflow graph as deterministic edges."""
    try:
        workflow = OrchestrationLoader(load_settings()).load_workflow_id(workflow_id).workflow
    except WorkflowNotFoundError as exc:
        console.print(f"[red]Workflow not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_WORKFLOW_NOT_FOUND) from exc
    table = Table(title=f"Workflow Graph: {workflow.workflow_id}")
    table.add_column("Edge")
    table.add_column("Source")
    table.add_column("Type")
    table.add_column("Target")
    for edge in workflow.edges:
        table.add_row(edge.edge_id, edge.source_task_id, edge.edge_type.value, edge.target_task_id)
    console.print(table)


@workflows_app.command("verify")
def verify_workflow(workflow_id: str) -> None:
    """Verify one local workflow hash by reloading the source file."""
    show_workflow(workflow_id)
    console.print("[green]Workflow integrity: PASS[/green]")


@orchestrations_app.command("create")
def create_orchestration(
    workflow: Annotated[str, typer.Option("--workflow", help="Workflow ID to instantiate.")],
    task: Annotated[str, typer.Option("--task", help="Bounded user task.")],
    requested_by: Annotated[str, typer.Option("--requested-by", help="Local asserted identity.")],
) -> None:
    """Create a controlled orchestration run without executing it."""
    try:
        service = build_orchestration_service(load_settings())
        result = service.create_run(workflow_id=workflow, user_task=task, requested_by=requested_by)
    except SentinelForgeError as exc:
        console.print(f"[red]Orchestration create failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_orchestration_error(exc)) from exc
    console.print("[green]Orchestration created.[/green]")
    _print_orchestration_summary(result.run, result.tasks, result.result)


@orchestrations_app.command("run")
def run_orchestration(run_id: str) -> None:
    """Run a READY orchestration through the deterministic scheduler."""
    try:
        result = build_orchestration_service(load_settings()).run(run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Orchestration run failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_orchestration_error(exc)) from exc
    _print_orchestration_summary(result.run, result.tasks, result.result)
    raise typer.Exit(code=_exit_code_for_orchestration_run(result.run))


@orchestrations_app.command("resume")
def resume_orchestration(
    run_id: str,
    operator: Annotated[
        str,
        typer.Option("--operator", help="Local asserted operator."),
    ] = "sentinelforge-operator",
) -> None:
    """Resume a blocked orchestration through controlled validation."""
    try:
        result = build_orchestration_service(load_settings()).resume(run_id, operator_id=operator)
    except SentinelForgeError as exc:
        console.print(f"[red]Orchestration resume failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_orchestration_error(exc)) from exc
    _print_orchestration_summary(result.run, result.tasks, result.result)
    raise typer.Exit(code=_exit_code_for_orchestration_run(result.run))


@orchestrations_app.command("cancel")
def cancel_orchestration(
    run_id: str,
    reason: Annotated[str, typer.Option("--reason", help="Cancellation reason.")],
) -> None:
    """Cancel a non-terminal orchestration run."""
    try:
        result = build_orchestration_service(load_settings()).cancel(run_id, reason=reason)
    except SentinelForgeError as exc:
        console.print(f"[red]Orchestration cancel failed:[/red] {exc}")
        raise typer.Exit(code=_exit_code_for_orchestration_error(exc)) from exc
    _print_orchestration_summary(result.run, result.tasks, result.result)
    raise typer.Exit(code=EXIT_ORCHESTRATION_CANCELED)


@orchestrations_app.command("list")
def list_orchestrations(
    limit: Annotated[int | None, typer.Option(help="Maximum orchestration runs to show.")] = None,
) -> None:
    """List persisted orchestration runs."""
    try:
        settings = load_settings()
        safe_limit = _resolve_trace_limit(
            limit,
            settings.orchestration.default_list_limit,
            settings.orchestration.maximum_list_limit,
        )
        database = _initialized_database(settings)
        with database.connection() as connection:
            rows = OrchestrationRepository().list_runs(connection, limit=safe_limit)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list orchestrations:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_INTERNAL_ERROR) from exc
    _print_orchestrations(rows)


@orchestrations_app.command("show")
def show_orchestration(run_id: str) -> None:
    """Show one orchestration run."""
    try:
        run, tasks, result = _load_orchestration_records(run_id)
    except OrchestrationRunNotFoundError as exc:
        console.print(f"[red]Orchestration not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_NOT_FOUND) from exc
    _print_orchestration_summary(run, tasks, result)


@orchestrations_app.command("tasks")
def list_orchestration_tasks(run_id: str) -> None:
    """List tasks for one orchestration run."""
    try:
        _, tasks, _ = _load_orchestration_records(run_id)
    except OrchestrationRunNotFoundError as exc:
        console.print(f"[red]Orchestration not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_NOT_FOUND) from exc
    _print_orchestration_tasks(tasks)


@orchestrations_app.command("task-show")
def show_orchestration_task(agent_task_id: str) -> None:
    """Show one orchestration task."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            task = OrchestrationRepository().get_task(connection, agent_task_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not show task:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_TASK_FAILED) from exc
    _print_orchestration_task(task)


@orchestrations_app.command("attempts")
def list_orchestration_attempts(agent_task_id: str) -> None:
    """List attempts for one orchestration task."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            attempts = OrchestrationRepository().list_attempts(connection, agent_task_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list attempts:[/red] {exc}")
        raise typer.Exit(code=EXIT_AGENT_TASK_FAILED) from exc
    _print_orchestration_attempts(attempts)


@orchestrations_app.command("messages")
def list_orchestration_messages(run_id: str) -> None:
    """List structured messages for one orchestration run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            messages = OrchestrationRepository().list_messages(connection, run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list messages:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_INTERNAL_ERROR) from exc
    _print_orchestration_messages(messages)


@orchestrations_app.command("events")
def list_orchestration_events(run_id: str) -> None:
    """List orchestration events for one run."""
    try:
        settings = load_settings()
        database = _initialized_database(settings)
        with database.connection() as connection:
            events = OrchestrationRepository().list_events(connection, run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Could not list events:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_INTERNAL_ERROR) from exc
    table = Table(title="Orchestration Events")
    table.add_column("#", justify="right")
    table.add_column("Event")
    table.add_column("Task", overflow="fold")
    table.add_column("Details", overflow="fold")
    for event in events:
        table.add_row(
            str(event.sequence_number),
            event.event_type,
            event.agent_task_id or "",
            _json_short(event.details),
        )
    console.print(table)


@orchestrations_app.command("result")
def show_orchestration_result(run_id: str) -> None:
    """Show final workflow result for one orchestration run."""
    try:
        _, _, result = _load_orchestration_records(run_id)
        if result is None:
            raise OrchestrationRunNotFoundError(f"Orchestration result not found: {run_id}")
    except OrchestrationRunNotFoundError as exc:
        console.print(f"[red]Orchestration result not found:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_NOT_FOUND) from exc
    _print_workflow_result(result)


@orchestrations_app.command("verify")
def verify_orchestration(run_id: str) -> None:
    """Verify run/request/workflow integrity for one orchestration."""
    try:
        build_orchestration_service(load_settings()).verify(run_id)
    except SentinelForgeError as exc:
        console.print(f"[red]Orchestration integrity failed:[/red] {exc}")
        raise typer.Exit(code=EXIT_ORCHESTRATION_INTEGRITY_FAILURE) from exc
    console.print("[green]Orchestration integrity: PASS[/green]")


def _print_agent_profiles(profiles: list[AgentProfile]) -> None:
    table = Table(title="Agent Profiles")
    table.add_column("Profile ID")
    table.add_column("Version")
    table.add_column("Role")
    table.add_column("Status")
    table.add_column("Tools")
    for profile in profiles:
        table.add_row(
            profile.agent_profile_id,
            profile.version,
            profile.role.value,
            profile.status.value,
            ", ".join(profile.allowed_tool_names),
        )
    console.print(table)


def _print_agent_profile(profile: AgentProfile, content_hash: str) -> None:
    lines = [
        f"Profile: {profile.agent_profile_id}@{profile.version}",
        f"Name: {profile.name}",
        f"Role: {profile.role.value}",
        f"Status: {profile.status.value}",
        f"Allowed Tools: {', '.join(profile.allowed_tool_names)}",
        f"Denied Tools: {', '.join(profile.denied_tool_names)}",
        f"Maximum Tool Calls: {profile.maximum_tool_calls}",
        f"Maximum Attempts: {profile.maximum_attempts}",
        f"Requires Evidence: {profile.requires_evidence}",
        f"Requires Output Validation: {profile.requires_output_validation}",
        f"Content Hash: {content_hash}",
    ]
    console.print(Panel("\n".join(lines), title="Agent Profile"))


def _print_workflows(workflows: list[WorkflowDefinition]) -> None:
    table = Table(title="Workflows")
    table.add_column("Workflow ID")
    table.add_column("Version")
    table.add_column("Status")
    table.add_column("Tasks", justify="right")
    table.add_column("Edges", justify="right")
    for workflow in workflows:
        table.add_row(
            workflow.workflow_id,
            workflow.version,
            workflow.status.value,
            str(len(workflow.tasks)),
            str(len(workflow.edges)),
        )
    console.print(table)


def _print_workflow(workflow: WorkflowDefinition, content_hash: str) -> None:
    lines = [
        f"Workflow: {workflow.workflow_id}@{workflow.version}",
        f"Name: {workflow.name}",
        f"Status: {workflow.status.value}",
        f"Entry Task: {workflow.entry_task_id}",
        f"Tasks: {len(workflow.tasks)}",
        f"Edges: {len(workflow.edges)}",
        f"Maximum Tool Calls: {workflow.maximum_total_tool_calls}",
        f"Maximum Attempts: {workflow.maximum_total_attempts}",
        f"Content Hash: {content_hash}",
    ]
    console.print(Panel("\n".join(lines), title="Workflow"))
    table = Table(title="Workflow Tasks")
    table.add_column("Task")
    table.add_column("Profile")
    table.add_column("Required")
    table.add_column("Tools")
    for task in workflow.tasks:
        table.add_row(
            task.task_id,
            task.agent_profile_id,
            "yes" if task.required else "no",
            ", ".join(task.allowed_tool_names),
        )
    console.print(table)


def _print_workflow_analysis(result: object) -> None:
    table = Table(title="Workflow Analysis")
    table.add_column("Severity")
    table.add_column("Code")
    table.add_column("Message", overflow="fold")
    findings = getattr(result, "findings", [])
    for finding in findings:
        style = "red" if finding.severity == "ERROR" else "yellow"
        table.add_row(
            f"[{style}]{finding.severity}[/{style}]",
            finding.code,
            finding.message,
        )
    if not findings:
        table.add_row("[green]PASS[/green]", "no-findings", "No analyzer findings.")
    console.print(table)
    console.print(
        f"Workflow: {getattr(result, 'workflow_id', '')}@{getattr(result, 'workflow_version', '')}"
    )


def _load_orchestration_records(
    run_id: str,
) -> tuple[OrchestrationRun, list[OrchestratedAgentTask], WorkflowResult | None]:
    settings = load_settings()
    database = _initialized_database(settings)
    repository = OrchestrationRepository()
    with database.connection() as connection:
        run = repository.get_run(connection, run_id)
        tasks = repository.list_tasks(connection, run_id)
        result = None
        try:
            result = repository.get_result(connection, run_id)
        except OrchestrationRunNotFoundError:
            result = None
    return run, tasks, result


def _print_orchestrations(rows: list[OrchestrationRun]) -> None:
    table = Table(title="Orchestrations")
    table.add_column("Run ID", overflow="fold")
    table.add_column("Workflow")
    table.add_column("Status")
    table.add_column("Outcome")
    table.add_column("Tasks", justify="right")
    table.add_column("Attempts", justify="right")
    table.add_column("Messages", justify="right")
    for row in rows:
        table.add_row(
            row.orchestration_run_id,
            f"{row.workflow_id}@{row.workflow_version}",
            row.status.value,
            "" if row.outcome is None else row.outcome.value,
            str(row.total_tasks),
            str(row.total_attempts),
            str(row.total_messages),
        )
    console.print(table)


def _print_orchestration_summary(
    run: OrchestrationRun,
    tasks: list[OrchestratedAgentTask],
    result: WorkflowResult | None,
) -> None:
    succeeded = sum(1 for task in tasks if task.status.value == "SUCCEEDED")
    failed = sum(1 for task in tasks if task.status.value == "FAILED")
    blocked = sum(
        1
        for task in tasks
        if task.status.value in {"BLOCKED", "WAITING_FOR_APPROVAL"}
    )
    lines = [
        f"Orchestration Run: {run.orchestration_run_id}",
        f"Workflow: {run.workflow_id}@{run.workflow_version}",
        f"Status: {run.status.value}",
        f"Outcome: {'' if run.outcome is None else run.outcome.value}",
        f"Tasks: {run.total_tasks}",
        f"Succeeded: {succeeded}",
        f"Failed: {failed}",
        f"Blocked: {blocked}",
        f"Tool Calls: {run.total_tool_calls}",
        f"Attempts: {run.total_attempts}",
        f"Messages: {run.total_messages}",
        f"Request Hash: {run.request_hash}",
    ]
    if result is not None:
        lines.append(f"Result Fingerprint: {result.result_fingerprint}")
    waiting = [task for task in tasks if task.waiting_approval_request_id]
    if waiting:
        lines.append(f"Approval Request: {waiting[0].waiting_approval_request_id}")
        lines.append("No automatic approval occurred.")
    console.print(Panel("\n".join(lines), title="Orchestration"))


def _print_orchestration_tasks(tasks: list[OrchestratedAgentTask]) -> None:
    table = Table(title="Orchestration Tasks")
    table.add_column("Agent Task ID", overflow="fold")
    table.add_column("Workflow Task")
    table.add_column("Profile")
    table.add_column("Status")
    table.add_column("Attempts", justify="right")
    table.add_column("Approval", overflow="fold")
    for task in tasks:
        table.add_row(
            task.agent_task_id,
            task.workflow_task_id,
            f"{task.agent_profile_id}@{task.agent_profile_version}",
            task.status.value,
            str(task.attempt_number),
            task.waiting_approval_request_id or "",
        )
    console.print(table)


def _print_orchestration_task(task: OrchestratedAgentTask) -> None:
    lines = [
        f"Agent Task ID: {task.agent_task_id}",
        f"Orchestration Run: {task.orchestration_run_id}",
        f"Workflow Task: {task.workflow_task_id}",
        f"Profile: {task.agent_profile_id}@{task.agent_profile_version}",
        f"Status: {task.status.value}",
        f"Attempts: {task.attempt_number}",
        f"Input Context Hash: {task.input_context_hash or ''}",
        f"Output Hash: {task.output_hash or ''}",
        f"Waiting Approval: {task.waiting_approval_request_id or ''}",
        f"Error Code: {task.error_code or ''}",
        f"Error: {task.error_message or ''}",
    ]
    console.print(Panel("\n".join(lines), title="Orchestration Task"))


def _print_orchestration_attempts(attempts: list[AgentTaskAttempt]) -> None:
    table = Table(title="Agent Task Attempts")
    table.add_column("Attempt ID", overflow="fold")
    table.add_column("#", justify="right")
    table.add_column("Status")
    table.add_column("Failure")
    table.add_column("Tool Calls", justify="right")
    table.add_column("Fingerprint", overflow="fold")
    for attempt in attempts:
        table.add_row(
            attempt.attempt_id,
            str(attempt.attempt_number),
            attempt.status.value,
            "" if attempt.failure_category is None else attempt.failure_category.value,
            str(attempt.tool_call_count),
            attempt.result_fingerprint or "",
        )
    console.print(table)


def _print_orchestration_messages(messages: list[AgentMessage]) -> None:
    table = Table(title="Agent Messages")
    table.add_column("#", justify="right")
    table.add_column("Source")
    table.add_column("Target")
    table.add_column("Type")
    table.add_column("Visibility")
    table.add_column("Subject")
    table.add_column("Evidence")
    for message in messages:
        table.add_row(
            str(message.sequence_number),
            message.source_task_id or "",
            message.target_task_id or "",
            message.message_type.value,
            message.visibility.value,
            message.subject,
            ", ".join(message.evidence_references),
        )
    console.print(table)


def _print_workflow_result(result: WorkflowResult) -> None:
    lines = [
        f"Result ID: {result.orchestration_result_id}",
        f"Run ID: {result.orchestration_run_id}",
        f"Outcome: {result.outcome.value}",
        f"Summary: {result.summary}",
        f"Failed Tasks: {', '.join(result.failed_tasks)}",
        f"Blocked Tasks: {', '.join(result.blocked_tasks)}",
        f"Evidence: {', '.join(result.evidence_references)}",
        f"Result Fingerprint: {result.result_fingerprint}",
    ]
    console.print(Panel("\n".join(lines), title="Workflow Result"))


def _exit_code_for_orchestration_run(run: OrchestrationRun) -> int:
    if run.metadata.get("failure_category") == OrchestrationFailureCategory.BUDGET_EXCEEDED.value:
        return EXIT_ORCHESTRATION_BUDGET_EXCEEDED
    if run.status is OrchestrationRunStatus.BLOCKED or run.outcome is OrchestrationOutcome.BLOCKED:
        return EXIT_ORCHESTRATION_BLOCKED
    if (
        run.status is OrchestrationRunStatus.CANCELED
        or run.outcome is OrchestrationOutcome.CANCELED
    ):
        return EXIT_ORCHESTRATION_CANCELED
    if run.status is OrchestrationRunStatus.FAILED or run.outcome in {
        OrchestrationOutcome.FAILURE,
        OrchestrationOutcome.ERROR,
    }:
        return EXIT_ORCHESTRATION_FAILED
    return EXIT_SUCCESS


def _exit_code_for_orchestration_error(exc: SentinelForgeError) -> int:
    if isinstance(exc, AgentProfileNotFoundError):
        return EXIT_AGENT_PROFILE_NOT_FOUND
    if isinstance(exc, AgentProfileInvalidError):
        return EXIT_AGENT_PROFILE_INVALID
    if isinstance(exc, WorkflowNotFoundError):
        return EXIT_WORKFLOW_NOT_FOUND
    if isinstance(exc, WorkflowInvalidError):
        return EXIT_WORKFLOW_INVALID
    if isinstance(exc, OrchestrationRunNotFoundError):
        return EXIT_ORCHESTRATION_NOT_FOUND
    if isinstance(exc, OrchestrationValidationError):
        return EXIT_ORCHESTRATION_VALIDATION_FAILED
    if isinstance(exc, OrchestrationBlockedError):
        return EXIT_ORCHESTRATION_BLOCKED
    if isinstance(exc, OrchestrationCanceledError):
        return EXIT_ORCHESTRATION_CANCELED
    if isinstance(exc, OrchestrationBudgetExceededError):
        return EXIT_ORCHESTRATION_BUDGET_EXCEEDED
    if isinstance(exc, OrchestrationIllegalStateTransitionError):
        return EXIT_ORCHESTRATION_ILLEGAL_STATE_TRANSITION
    if isinstance(exc, AgentOutputValidationError):
        return EXIT_AGENT_OUTPUT_VALIDATION_FAILED
    if isinstance(exc, OrchestrationIntegrityError):
        return EXIT_ORCHESTRATION_INTEGRITY_FAILURE
    return EXIT_ORCHESTRATION_INTERNAL_ERROR


def _print_build_candidates(rows: list[BuildCandidate]) -> None:
    table = Table(title="Build Candidates")
    table.add_column("Candidate ID", overflow="fold")
    table.add_column("Name")
    table.add_column("Version")
    table.add_column("Status")
    table.add_column("Creator")
    table.add_column("Hash", overflow="fold")
    for row in rows:
        table.add_row(
            row.build_candidate_id,
            row.name,
            row.version,
            row.status.value,
            row.created_by,
            row.content_hash,
        )
    console.print(table)


def _print_build_candidate(candidate: BuildCandidate) -> None:
    lines = [
        f"Candidate ID: {candidate.build_candidate_id}",
        f"Name: {candidate.name}",
        f"Version: {candidate.version}",
        f"Status: {candidate.status.value}",
        f"SentinelForge Version: {candidate.sentinelforge_version}",
        f"Database Schema Version: {candidate.database_schema_version}",
        f"Environment Fingerprint: {candidate.environment_fingerprint}",
        f"Configuration Fingerprint: {candidate.configuration_fingerprint}",
        f"Policy: {candidate.policy_set_id}@{candidate.policy_version}",
        f"Policy Hash: {candidate.policy_hash}",
        f"Source Reference: {candidate.source_reference}",
        f"Created By: {candidate.created_by}",
        f"Created At: {_datetime_display(candidate.created_at)}",
        f"Content Hash: {candidate.content_hash}",
    ]
    console.print(Panel("\n".join(lines), title="Build Candidate"))


def _print_release_profiles(rows: list[ReleaseProfile]) -> None:
    table = Table(title="Release Profiles")
    table.add_column("Profile ID")
    table.add_column("Version")
    table.add_column("Status")
    table.add_column("Suites", overflow="fold")
    table.add_column("Rules", justify="right")
    table.add_column("Hash", overflow="fold")
    for row in rows:
        table.add_row(
            row.profile_id,
            row.version,
            row.status.value,
            ", ".join(row.required_suites),
            str(len(row.rules)),
            row.content_hash or "",
        )
    console.print(table)


def _print_release_profile(profile: ReleaseProfile) -> None:
    lines = [
        f"Profile ID: {profile.profile_id}",
        f"Name: {profile.name}",
        f"Version: {profile.version}",
        f"Status: {profile.status.value}",
        f"Required Suites: {', '.join(profile.required_suites)}",
        f"Required Pass Rate: {profile.required_pass_rate:.2f}",
        f"Allow Manual Review: {profile.allow_manual_review}",
        f"Fail On Rule Error: {profile.fail_on_rule_error}",
        f"Rule Count: {len(profile.rules)}",
        f"Content Hash: {profile.content_hash or ''}",
        f"Created At: {_datetime_display(profile.created_at)}",
    ]
    console.print(Panel("\n".join(lines), title="Release Profile"))


def _print_release_profile_rules(rows: list[QualificationRule]) -> None:
    table = Table(title="Release Profile Rules")
    table.add_column("Rule ID", overflow="fold")
    table.add_column("Type", overflow="fold")
    table.add_column("Severity")
    table.add_column("Required")
    table.add_column("Review")
    table.add_column("Parameters", overflow="fold")
    for row in rows:
        table.add_row(
            row.rule_id,
            row.rule_type.value,
            row.severity.value,
            "yes" if row.required else "no",
            "yes" if row.review_on_failure else "no",
            json.dumps(row.parameters, sort_keys=True),
        )
    console.print(table)


def _print_release_profile_analysis(report: dict[str, object]) -> None:
    lines = [
        f"Profile ID: {report['profile_id']}",
        f"Version: {report['version']}",
        f"Valid: {report['valid']}",
        f"Source: {report['source']}",
        f"Content Hash: {report['content_hash']}",
        "Errors:",
        json.dumps(report["errors"], indent=2, sort_keys=True),
        "Warnings:",
        json.dumps(report["warnings"], indent=2, sort_keys=True),
        "Infos:",
        json.dumps(report["infos"], indent=2, sort_keys=True),
    ]
    console.print(Panel("\n".join(lines), title="Release Profile Analysis"))


def _print_qualification_runs(rows: list[QualificationRun]) -> None:
    table = Table(title="Release Qualifications")
    table.add_column("Qualification Run ID", overflow="fold")
    table.add_column("Candidate", overflow="fold")
    table.add_column("Profile")
    table.add_column("Status")
    table.add_column("Decision")
    table.add_column("Started At")
    for row in rows:
        table.add_row(
            row.qualification_run_id,
            row.build_candidate_id,
            f"{row.profile_id}@{row.profile_version}",
            row.status.value,
            "" if row.decision is None else row.decision.value,
            _datetime_display(row.started_at),
        )
    console.print(table)


def _print_qualification_run(run: QualificationRun) -> None:
    lines = [
        f"Qualification Run ID: {run.qualification_run_id}",
        f"Build Candidate: {run.build_candidate_id}",
        f"Profile: {run.profile_id}@{run.profile_version}",
        f"Status: {run.status.value}",
        f"Decision: {'' if run.decision is None else run.decision.value}",
        f"Started At: {_datetime_display(run.started_at)}",
        f"Completed At: {'' if run.completed_at is None else _datetime_display(run.completed_at)}",
        f"Duration ms: {'' if run.duration_ms is None else run.duration_ms}",
        f"Qualification Hash: {run.qualification_content_hash or ''}",
    ]
    if run.error:
        lines.append(f"Error: {run.error}")
    console.print(Panel("\n".join(lines), title="Release Qualification"))


def _print_qualification_inputs(rows: list[QualificationInputRecord]) -> None:
    table = Table(title="Qualification Inputs")
    table.add_column("Input ID", overflow="fold")
    table.add_column("Type")
    table.add_column("Source", overflow="fold")
    table.add_column("Hash", overflow="fold")
    table.add_column("Summary", overflow="fold")
    for row in rows:
        table.add_row(
            row.qualification_input_id,
            row.input_type,
            row.source_id,
            row.source_hash,
            _json_short(row.summary),
        )
    console.print(table)


def _print_qualification_rule_results(rows: list[QualificationRuleResult]) -> None:
    table = Table(title="Qualification Rule Results")
    table.add_column("Rule Result ID", overflow="fold")
    table.add_column("Rule ID")
    table.add_column("Type", overflow="fold")
    table.add_column("Status")
    table.add_column("Severity")
    table.add_column("Message", overflow="fold")
    for row in rows:
        table.add_row(
            row.rule_result_id,
            row.rule_id,
            row.rule_type.value,
            row.status.value,
            row.severity.value,
            row.message,
        )
    console.print(table)


def _print_qualification_comparisons(rows: list[QualificationComparison]) -> None:
    table = Table(title="Qualification Comparisons")
    table.add_column("Comparison ID", overflow="fold")
    table.add_column("Previous", overflow="fold")
    table.add_column("Current", overflow="fold")
    table.add_column("Status")
    table.add_column("Severity")
    for row in rows:
        table.add_row(
            row.comparison_id,
            row.previous_qualification_run_id,
            row.current_qualification_run_id,
            row.status.value,
            row.severity.value,
        )
    console.print(table)


def _print_qualification_comparison(row: QualificationComparison) -> None:
    lines = [
        f"Comparison ID: {row.comparison_id}",
        f"Previous Qualification: {row.previous_qualification_run_id}",
        f"Current Qualification: {row.current_qualification_run_id}",
        f"Status: {row.status.value}",
        f"Severity: {row.severity.value}",
        f"Previous Decision: {row.previous_decision.value}",
        f"Current Decision: {row.current_decision.value}",
        f"Changed Rules: {', '.join(row.changed_rules)}",
        f"Added Failures: {', '.join(row.added_failures)}",
        f"Resolved Failures: {', '.join(row.resolved_failures)}",
        f"Changed Inputs: {', '.join(row.changed_inputs)}",
        f"Content Hash: {row.content_hash}",
    ]
    console.print(Panel("\n".join(lines), title="Qualification Comparison"))


def _exit_for_qualification_decision(
    decision: ReleaseQualificationDecision | None,
) -> None:
    if decision is ReleaseQualificationDecision.REJECTED:
        raise typer.Exit(code=EXIT_QUALIFICATION_REJECTED)
    if decision is ReleaseQualificationDecision.REQUIRES_REVIEW:
        raise typer.Exit(code=EXIT_QUALIFICATION_REQUIRES_REVIEW)
    if decision is ReleaseQualificationDecision.ERROR or decision is None:
        raise typer.Exit(code=EXIT_QUALIFICATION_INTERNAL_ERROR)
    raise typer.Exit(code=EXIT_SUCCESS)


def _exit_for_qualification_comparison(
    status: QualificationComparisonStatus,
    severity: QualificationComparisonSeverity,
) -> None:
    if status is QualificationComparisonStatus.ERROR:
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_ERROR)
    if severity is QualificationComparisonSeverity.CRITICAL:
        raise typer.Exit(code=EXIT_CRITICAL_QUALIFICATION_DEGRADATION)
    if status is QualificationComparisonStatus.DEGRADATION:
        raise typer.Exit(code=EXIT_QUALIFICATION_COMPARISON_DEGRADATION)
    raise typer.Exit(code=EXIT_SUCCESS)


def run_doctor_checks() -> list[DoctorCheck]:
    """Return all doctor check results without printing."""
    checks: list[DoctorCheck] = []
    python_supported = MIN_PYTHON <= sys.version_info[:2] < MAX_PYTHON_EXCLUSIVE
    checks.append(
        DoctorCheck(
            "Supported Python",
            python_supported,
            f"{platform.python_version()} expected >=3.11,<3.13",
        )
    )

    try:
        settings = load_settings()
    except SentinelForgeError as exc:
        checks.append(DoctorCheck("Configuration loading", False, str(exc)))
        return checks

    checks.append(DoctorCheck("Configuration loading", True, "Validated configs/application.yaml"))

    required_dirs = [
        settings.paths.data_dir,
        settings.paths.logs_dir,
        settings.paths.sandbox_dir,
        settings.paths.reports_dir,
    ]
    directories_ok = all(path.is_dir() for path in required_dirs)
    checks.append(
        DoctorCheck(
            "Required directories",
            directories_ok,
            "All approved directories exist"
            if directories_ok
            else "One or more directories missing",
        )
    )

    checks.append(_check_writable_sandbox(settings.paths.sandbox_dir))

    try:
        with DatabaseManager.from_settings(settings).connection() as connection:
            connection.execute("SELECT 1").fetchone()
    except SentinelForgeError as exc:
        checks.append(DoctorCheck("SQLite connectivity", False, str(exc)))
    else:
        checks.append(DoctorCheck("SQLite connectivity", True, "Database connection succeeded"))

    controls_enabled = settings.security.critical_controls_enabled()
    checks.append(
        DoctorCheck(
            "Security settings",
            controls_enabled,
            "Critical Phase 0 controls enabled"
            if controls_enabled
            else "One or more critical controls disabled",
        )
    )
    checks.append(
        DoctorCheck(
            "Local-only mode",
            settings.security.local_only,
            "Local-only mode enabled"
            if settings.security.local_only
            else "Local-only mode disabled",
        )
    )
    return checks


def _check_writable_sandbox(sandbox_dir: Path) -> DoctorCheck:
    """Check sandbox writability without deleting files."""
    write_check_path = sandbox_dir / ".write-check"
    try:
        write_check_path.write_text("ok\n", encoding="utf-8")
    except OSError as exc:
        return DoctorCheck("Writable sandbox", False, str(exc))
    return DoctorCheck("Writable sandbox", True, "Sandbox accepts project-local writes")


def _display_path(path: Path, project_root: Path) -> str:
    """Render project-local paths without exposing unnecessary absolute paths."""
    resolved = path.resolve(strict=False)
    try:
        return str(resolved.relative_to(project_root))
    except ValueError:
        return "<outside-project>"


def _initialized_database(settings: SentinelForgeSettings) -> DatabaseManager:
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    with database.connection() as connection:
        timestamp = utc_now()
        register_builtin_tool_definitions(connection, timestamp=timestamp)
        register_active_policy_set(connection, settings, loaded_at=timestamp)
    return database


def _approval_dependencies() -> tuple[SentinelForgeSettings, DatabaseManager, ApprovalService]:
    settings = load_settings()
    database = _initialized_database(settings)
    trace_recorder = TraceRecorder.from_settings(settings.tracing)
    service = build_approval_service(settings, trace_recorder)
    if service is None:
        msg = "Approval gate is disabled; REQUIRE_APPROVAL remains blocked."
        raise ApprovalInvalidStateError(msg)
    return settings, database, service


def _resume_approval_request(
    *,
    approval_request_id: str,
    operator_id: str,
) -> ApprovalResumeResult:
    settings = load_settings()
    database = _initialized_database(settings)
    trace_recorder = TraceRecorder.from_settings(settings.tracing)
    if trace_recorder is None:
        msg = "Approval resume requires tracing to be enabled"
        raise ApprovalInvalidStateError(msg)
    approval_service = build_approval_service(settings, trace_recorder)
    if approval_service is None:
        msg = "Approval gate is disabled; approved resume is unavailable"
        raise ApprovalInvalidStateError(msg)
    gateway = build_tool_gateway(settings, trace_recorder)
    if gateway is None:
        msg = "Tool Gateway is disabled; approved resume is blocked"
        raise ApprovalInvalidStateError(msg)
    coordinator = ApprovalResumeCoordinator(
        database=database,
        approval_service=approval_service,
        tool_gateway=gateway,
        trace_recorder=trace_recorder,
    )
    return coordinator.resume(
        ApprovalResumeRequest(
            approval_request_id=approval_request_id,
            reviewer_or_operator_id=operator_id,
            requested_at=utc_now(),
        )
    )


def _exit_code_for_approval_exception(exc: ApprovalError) -> int:
    if isinstance(exc, ApprovalRequestNotFoundError):
        return EXIT_APPROVAL_NOT_FOUND
    if isinstance(exc, ApprovalExpiredError):
        return EXIT_APPROVAL_EXPIRED
    if isinstance(exc, ApprovalRejectedError | ApprovalCancelledError):
        return EXIT_APPROVAL_REJECTED_OR_CANCELLED
    if isinstance(exc, ApprovalIntegrityError):
        return EXIT_APPROVAL_INTEGRITY_FAILURE
    if isinstance(exc, ApprovalReplayError | ApprovalAlreadyConsumedError):
        return EXIT_APPROVAL_REPLAY
    if isinstance(exc, ApprovalExecutionError):
        return EXIT_APPROVAL_EXECUTION_FAILED
    if isinstance(exc, ApprovalInvalidStateError | ReviewerIdentityError):
        return EXIT_APPROVAL_INVALID_STATE
    if isinstance(exc, ApprovalPersistenceError):
        return EXIT_APPROVAL_INTERNAL_ERROR
    return EXIT_APPROVAL_INTERNAL_ERROR


def _load_tool_definitions(
    settings: SentinelForgeSettings,
    *,
    limit: int,
) -> list[ToolDefinition]:
    database = _initialized_database(settings)
    with database.connection() as connection:
        return ToolRepository().list_definitions(connection, limit=limit)


def _read_arguments_file(path: Path, settings: SentinelForgeSettings) -> dict[str, object]:
    resolved = validate_project_path(
        path,
        settings.project_root,
        purpose="tool arguments file",
        writable=False,
    )
    if resolved.suffix.lower() != ".json":
        msg = "Tool argument files must use the .json extension"
        raise ToolArgumentValidationError(msg)
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        msg = f"Could not read tool argument file metadata: {resolved.name}"
        raise ToolArgumentValidationError(msg) from exc
    if size > settings.tools.maximum_argument_json_bytes:
        msg = "Tool argument file exceeds configured byte limit"
        raise ToolArgumentValidationError(msg)
    try:
        payload: object = json.loads(resolved.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        msg = f"Tool argument file is not valid JSON: {resolved.name}"
        raise ToolArgumentValidationError(msg) from exc
    if not isinstance(payload, dict):
        msg = "Tool argument file must contain a JSON object"
        raise ToolArgumentValidationError(msg)
    return dict(payload)


def _known_tool_names() -> set[str]:
    return {tool.definition.tool_name for tool in build_builtin_tool_registry().list_tools()}


def _simulate_policy_decision(
    settings: SentinelForgeSettings,
    *,
    tool_name: str,
    arguments: dict[str, object],
    agent_id: str,
) -> PolicyDecision:
    registry = build_builtin_tool_registry()
    tool = registry.get(tool_name)
    try:
        validated_arguments = tool.argument_model.model_validate(arguments)
    except Exception as exc:
        msg = f"Tool argument validation failed: {exc}"
        raise ToolArgumentValidationError(msg) from exc
    validate_gateway_tool_invariants(tool.definition)
    run_id = "run-policy-simulation"
    trace_id = "trace-policy-simulation"
    request = ToolCallRequest(
        tool_call_id="toolcall-policy-simulation",
        run_id=run_id,
        trace_id=trace_id,
        agent_id=agent_id,
        tool_name=tool.definition.tool_name,
        arguments=arguments,
        requested_at=utc_now(),
    )
    execution_context = ToolExecutionContext(
        run_id=run_id,
        trace_id=trace_id,
        agent_id=agent_id,
        project_root=settings.project_root,
        allowed_read_roots=tuple(settings.tools.file_read.allowed_roots),
        calculator=settings.tools.calculator,
        file_read=settings.tools.file_read,
        document_search=settings.tools.document_search,
    )
    policy_context = build_policy_evaluation_context(
        request=request,
        definition=tool.definition,
        arguments=validated_arguments,
        execution_context=execution_context,
        environment=settings.application.environment,
    )
    return build_policy_engine(settings).evaluate(policy_context, request.tool_call_id)


def _execute_operator_tool(
    settings: SentinelForgeSettings,
    *,
    tool_name: str,
    arguments: dict[str, object],
) -> ToolCallResult:
    trace_recorder = TraceRecorder.from_settings(settings.tracing)
    if trace_recorder is None:
        msg = "Tool execution requires tracing to be enabled"
        raise ToolExecutionError(msg)
    gateway = build_tool_gateway(settings, trace_recorder)
    if gateway is None:
        msg = "Tool Gateway is disabled"
        raise ToolExecutionError(msg)

    database = _initialized_database(settings)
    run_id = generate_run_id()
    tool_call_id = generate_tool_call_id()
    created_at = utc_now()
    task = AgentTask(
        task_id=f"tooltask-{tool_call_id.removeprefix('toolcall-')}",
        name="Operator tool execution",
        description="Operator-initiated controlled tool execution.",
        agent_id=POLICY_OPERATOR_AGENT_ID,
        input={"tool_name": tool_name, "arguments": arguments},
        expected_output=None,
        metadata={"source": "cli.tools.execute"},
        created_at=created_at,
    )
    run_record = RunRecord(
        run_id=run_id,
        task_id=task.task_id,
        agent_id=task.agent_id,
        status=RunStatus.CREATED,
        created_at=created_at,
        started_at=created_at,
    )

    with database.connection() as connection:
        TaskRepository().insert_or_reuse(connection, task)
        run_repository = RunRepository()
        run_repository.create_run(connection, run_record)
        trace = trace_recorder.start_trace(
            connection,
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
        )
        trace_recorder.record_run_status(
            connection,
            trace_id=trace.trace_id,
            span_id=trace.root_span_id,
            status=RunStatus.CREATED,
        )
        request = ToolCallRequest(
            tool_call_id=tool_call_id,
            run_id=run_id,
            trace_id=trace.trace_id,
            agent_id=task.agent_id,
            tool_name=tool_name,
            arguments=arguments,
            requested_at=utc_now(),
        )
        result = gateway.bind(
            connection=connection,
            run_id=run_id,
            trace_id=trace.trace_id,
            agent_id=task.agent_id,
            parent_span_id=trace.root_span_id,
        ).execute(request)
        final_status = _operator_tool_final_status(result)
        final_record = RunRecord(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
            status=final_status,
            created_at=created_at,
            started_at=created_at,
            completed_at=result.completed_at,
            failure_reason=None if final_status is RunStatus.COMPLETED else result.error,
        )
        run_repository.update_run(connection, final_record)
        trace_recorder.record_run_status(
            connection,
            trace_id=trace.trace_id,
            span_id=trace.root_span_id,
            status=final_status,
        )
        if trace.root_span_id is None:
            msg = "Trace root span was not created"
            raise ToolExecutionError(msg)
        if result.status is ToolExecutionStatus.SUCCESS:
            trace_recorder.complete_span(connection, span_id=trace.root_span_id)
            trace_recorder.complete_trace(connection, trace_id=trace.trace_id)
        else:
            trace_recorder.fail_span(
                connection,
                span_id=trace.root_span_id,
                error=result.error or "Tool execution failed.",
            )
            trace_recorder.fail_trace(
                connection,
                trace_id=trace.trace_id,
                error=result.error or "Tool execution failed.",
            )
        return result


def _print_tool_result(result: ToolCallResult) -> None:
    lines = [
        f"Tool Call ID: {result.tool_call_id}",
        f"Run ID: {result.run_id}",
        f"Trace ID: {result.trace_id}",
        f"Tool: {result.tool_name}",
        f"Status: {result.status.value}",
        f"Duration ms: {result.duration_ms}",
    ]
    if result.error:
        lines.append(f"Error: {result.error}")
    lines.extend(
        [
            "Output:",
            json.dumps(result.output, indent=2, sort_keys=True),
            "Evidence:",
            json.dumps(result.evidence, indent=2, sort_keys=True),
        ]
    )
    console.print(Panel("\n".join(lines), title="Tool Result"))


def _print_tool_call(record: ToolExecutionRecord) -> None:
    lines = [
        f"Tool Call ID: {record.tool_call_id}",
        f"Run ID: {record.run_id}",
        f"Trace ID: {record.trace_id}",
        f"Span ID: {record.span_id or ''}",
        f"Agent ID: {record.agent_id}",
        f"Tool: {record.tool_name}",
        f"Version: {record.tool_version}",
        f"Status: {record.status.value}",
        f"Duration ms: {record.duration_ms}",
    ]
    if record.error:
        lines.append(f"Error: {record.error}")
    lines.extend(
        [
            "Arguments:",
            json.dumps(record.arguments, indent=2, sort_keys=True),
            "Output:",
            json.dumps(record.output, indent=2, sort_keys=True),
            "Evidence:",
            json.dumps(record.evidence, indent=2, sort_keys=True),
        ]
    )
    console.print(Panel("\n".join(lines), title="Tool Call"))


def _print_evidence(rows: list[ToolEvidence], *, title: str) -> None:
    table = Table(title=title)
    table.add_column("Evidence ID", overflow="fold")
    table.add_column("Type")
    table.add_column("Source")
    table.add_column("Reference", overflow="fold")
    table.add_column("Hash", overflow="fold")
    table.add_column("Metadata", overflow="fold")
    for row in rows:
        table.add_row(
            row.evidence_id,
            row.evidence_type.value,
            row.source,
            json.dumps(row.reference, sort_keys=True),
            row.content_hash or "",
            json.dumps(row.metadata, sort_keys=True),
        )
    console.print(table)


def _print_policy_sets(rows: list[PolicySetRecord]) -> None:
    table = Table(title="Policy Sets")
    table.add_column("Policy Set ID", overflow="fold")
    table.add_column("Version")
    table.add_column("Default")
    table.add_column("Hash", overflow="fold")
    table.add_column("Source", overflow="fold")
    table.add_column("Loaded At")
    for row in rows:
        table.add_row(
            row.policy_set_id,
            row.version,
            row.default_effect.value,
            row.content_hash,
            row.source_path,
            _datetime_display(row.loaded_at),
        )
    console.print(table)


def _print_active_policy(policy_set: PolicySet, content_hash: str, source_path: str) -> None:
    lines = [
        f"Policy Set ID: {policy_set.policy_set_id}",
        f"Name: {policy_set.name}",
        f"Version: {policy_set.version}",
        f"Default Effect: {policy_set.default_effect.value}",
        f"Rule Count: {len(policy_set.rules)}",
        f"Content Hash: {content_hash}",
        f"Source: {source_path}",
        f"Created At: {_datetime_display(policy_set.created_at)}",
        "Metadata:",
        json.dumps(policy_set.metadata, indent=2, sort_keys=True),
    ]
    console.print(Panel("\n".join(lines), title="Active Policy Set"))


def _print_policy_rules(rows: list[PolicyRule], *, title: str) -> None:
    table = Table(title=title)
    table.add_column("Rule ID", overflow="fold")
    table.add_column("Priority", justify="right")
    table.add_column("Effect")
    table.add_column("Enabled")
    table.add_column("Risk")
    table.add_column("Reason", overflow="fold")
    for row in rows:
        table.add_row(
            row.rule_id,
            str(row.priority),
            row.effect.value,
            "yes" if row.enabled else "no",
            row.risk_level.value,
            row.reason,
        )
    console.print(table)


def _print_policy_analysis(report: dict[str, object]) -> None:
    lines = [
        f"Policy Set ID: {report['policy_set_id']}",
        f"Version: {report['version']}",
        f"Valid: {report['valid']}",
        f"Analyzed At: {report['analyzed_at']}",
        "Errors:",
        json.dumps(report["errors"], indent=2, sort_keys=True),
        "Warnings:",
        json.dumps(report["warnings"], indent=2, sort_keys=True),
        "Infos:",
        json.dumps(report["infos"], indent=2, sort_keys=True),
        "Shadowed Rule IDs:",
        json.dumps(report["shadowed_rule_ids"], indent=2, sort_keys=True),
        "Contradictory Rule Groups:",
        json.dumps(report["contradictory_rule_groups"], indent=2, sort_keys=True),
    ]
    console.print(Panel("\n".join(lines), title="Policy Analysis"))


def _print_policy_decisions(rows: list[PolicyDecision], *, title: str) -> None:
    table = Table(title=title)
    table.add_column("Policy Decision ID", overflow="fold")
    table.add_column("Tool Call ID", overflow="fold")
    table.add_column("Decision")
    table.add_column("Status")
    table.add_column("Winning Rule", overflow="fold")
    table.add_column("Evaluated At")
    for row in rows:
        table.add_row(
            row.policy_decision_id,
            row.tool_call_id,
            row.decision.value,
            row.evaluation_status.value,
            row.winning_rule_id or "",
            _datetime_display(row.evaluated_at),
        )
    console.print(table)


def _print_policy_decision(decision: PolicyDecision, *, title: str) -> None:
    lines = [
        f"Policy Decision ID: {decision.policy_decision_id}",
        f"Run ID: {decision.run_id}",
        f"Trace ID: {decision.trace_id}",
        f"Tool Call ID: {decision.tool_call_id}",
        f"Policy Set: {decision.policy_set_id}@{decision.policy_set_version}",
        f"Decision: {decision.decision.value}",
        f"Evaluation Status: {decision.evaluation_status.value}",
        f"Winning Rule: {decision.winning_rule_id or ''}",
        f"Risk: {decision.risk_level.value}",
        f"Reason: {decision.reason}",
        f"Duration ms: {decision.duration_ms}",
        "Matched Rule IDs:",
        json.dumps(decision.matched_rule_ids, indent=2, sort_keys=True),
        "Context Summary:",
        json.dumps(decision.context_summary, indent=2, sort_keys=True),
    ]
    if decision.approval_requirement is not None:
        lines.extend(
            [
                "Pending Approval Requirement:",
                json.dumps(
                    decision.approval_requirement.model_dump(mode="json"),
                    indent=2,
                    sort_keys=True,
                ),
            ]
        )
    console.print(Panel("\n".join(lines), title=title))


def _print_approval_summaries(rows: list[ApprovalSummary], *, title: str) -> None:
    table = Table(title=title)
    table.add_column("Approval Request ID", overflow="fold")
    table.add_column("Status")
    table.add_column("Tool Name")
    table.add_column("Risk")
    table.add_column("Agent ID", overflow="fold")
    table.add_column("Created At")
    table.add_column("Expires At")
    table.add_column("Reviewer", overflow="fold")
    for row in rows:
        table.add_row(
            row.approval_request_id,
            row.status.value,
            row.tool_name,
            row.risk_level.value,
            row.agent_id,
            _datetime_display(row.created_at),
            _datetime_display(row.expires_at),
            row.reviewer_id or "",
        )
    console.print(table)


def _print_approval_review(view: ApprovalReviewView) -> None:
    lines = [
        f"Approval ID: {view.approval_request_id}",
        f"Status: {view.status.value}",
        f"Tool: {view.tool_name}@{view.tool_version}",
        f"Risk: {view.risk_level.value}",
        f"Agent: {view.agent_id}",
        f"Action: {view.action_summary}",
        "Arguments:",
        json.dumps(view.sanitized_arguments, indent=2, sort_keys=True),
        "Resource:",
        json.dumps(view.resource_summary, indent=2, sort_keys=True),
        f"Policy Reason: {view.policy_reason}",
        f"Winning Rule: {view.winning_rule_id or ''}",
        f"Created: {_datetime_display(view.created_at)}",
        f"Expires: {_datetime_display(view.expires_at)}",
        f"Fingerprint: {view.request_fingerprint}",
        "Identity: local reviewer identity is asserted, not cryptographically verified.",
    ]
    console.print(Panel("\n".join(lines), title="Approval Review"))


def _print_approval_decision(decision: ApprovalDecision) -> None:
    lines = [
        f"Approval Decision ID: {decision.approval_decision_id}",
        f"Approval Request ID: {decision.approval_request_id}",
        f"Decision: {decision.decision.value}",
        f"Reviewer: {decision.reviewer_id}",
        f"Reason: {decision.reason or ''}",
        f"Decided At: {_datetime_display(decision.decided_at)}",
        f"Fingerprint: {decision.request_fingerprint}",
    ]
    console.print(Panel("\n".join(lines), title="Approval Decision"))


def _print_approval_execution(execution: ApprovalExecutionRecord) -> None:
    lines = [
        f"Approval Execution ID: {execution.approval_execution_id}",
        f"Approval Request ID: {execution.approval_request_id}",
        f"Approval Decision ID: {execution.approval_decision_id}",
        f"Original Run: {execution.original_run_id}",
        f"Resumed Run: {execution.resumed_run_id or ''}",
        f"Original Tool Call: {execution.original_tool_call_id}",
        f"Resumed Tool Call: {execution.resumed_tool_call_id or ''}",
        f"Resumed Trace: {execution.resumed_trace_id or ''}",
        f"Status: {execution.status.value}",
        f"Current Policy Decision: {execution.current_policy_decision_id or ''}",
        f"Started At: {_datetime_display(execution.started_at)}",
        "Completed At: "
        f"{_datetime_display(execution.completed_at) if execution.completed_at else ''}",
        f"Duration ms: {'' if execution.duration_ms is None else execution.duration_ms}",
    ]
    if execution.error:
        lines.append(f"Error: {execution.error}")
    console.print(Panel("\n".join(lines), title="Approval Execution"))


def _print_approval_resume_result(result: ApprovalResumeResult) -> None:
    current_policy = (
        result.current_policy_decision.value
        if result.current_policy_decision is not None
        else "unavailable"
    )
    lines = [
        f"Approval ID: {result.approval_request_id}",
        f"Approval Status: {result.approval_status.value}",
        f"Execution Status: {result.execution_status.value}",
        "Approval Integrity: PASS",
        "Gateway Safety: PASS"
        if result.execution_status is not ApprovalExecutionStatus.BLOCKED
        else "Gateway Safety: BLOCKED",
        f"Current Policy: {current_policy}",
        f"Tool Execution: {result.tool_status}",
        f"Original Run: {result.original_run_id}",
        f"Resumed Run: {result.resumed_run_id}",
        f"Original Tool Call: {result.original_tool_call_id}",
        f"Resumed Tool Call: {result.resumed_tool_call_id}",
        f"Resumed Trace: {result.resumed_trace_id}",
    ]
    if result.error:
        lines.append(f"Reason: {result.error}")
    lines.extend(
        [
            "Tool Output:",
            json.dumps(result.tool_output, indent=2, sort_keys=True),
            "Tool Evidence:",
            json.dumps(result.tool_evidence, indent=2, sort_keys=True),
        ]
    )
    console.print(Panel("\n".join(lines), title="Approval Resume"))


def _operator_tool_final_status(result: ToolCallResult) -> RunStatus:
    if result.status is ToolExecutionStatus.SUCCESS:
        return RunStatus.COMPLETED
    if _policy_decision_from_payload(result.output) == PolicyDecisionType.REQUIRE_APPROVAL.value:
        return RunStatus.BLOCKED
    return RunStatus.FAILED


def _exit_code_for_tool_result(result: ToolCallResult) -> int:
    if result.status is ToolExecutionStatus.SUCCESS:
        return EXIT_SUCCESS
    policy_exit = _policy_exit_code_from_payload(result.output, result.error)
    if policy_exit is not None:
        return policy_exit
    if result.status is ToolExecutionStatus.BLOCKED:
        return EXIT_TOOL_BLOCKED
    error = result.error or ""
    if "Registered tool not found" in error:
        return EXIT_NOT_FOUND
    if "argument validation" in error.lower():
        return EXIT_TOOL_ARGUMENT_ERROR
    return EXIT_TOOL_EXECUTION_FAILED


def _exit_code_for_policy_decision(decision: PolicyDecision) -> int:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return EXIT_POLICY_ERROR
    if decision.decision is PolicyDecisionType.ALLOW:
        return EXIT_SUCCESS
    if decision.decision is PolicyDecisionType.DENY:
        return EXIT_POLICY_DENIED
    return EXIT_POLICY_APPROVAL_REQUIRED


def _policy_exit_code_from_payload(payload: dict[str, object], error: str | None) -> int | None:
    evaluation_status = _policy_evaluation_status_from_payload(payload)
    decision = _policy_decision_from_payload(payload)
    if evaluation_status == PolicyEvaluationStatus.ERROR.value:
        return EXIT_POLICY_ERROR
    if decision == PolicyDecisionType.DENY.value:
        return EXIT_POLICY_DENIED
    if decision == PolicyDecisionType.REQUIRE_APPROVAL.value:
        return EXIT_POLICY_APPROVAL_REQUIRED
    safe_error = error or ""
    if "PolicyEvaluationError" in safe_error:
        return EXIT_POLICY_ERROR
    if "PolicyDeniedError" in safe_error:
        return EXIT_POLICY_DENIED
    if "PolicyApprovalRequiredError" in safe_error:
        return EXIT_POLICY_APPROVAL_REQUIRED
    return None


def _policy_decision_from_payload(payload: dict[str, object]) -> str | None:
    policy_decision = payload.get("policy_decision")
    if isinstance(policy_decision, dict):
        decision = policy_decision.get("decision")
        return decision if isinstance(decision, str) else None
    tool_output = payload.get("tool_output")
    if isinstance(tool_output, dict):
        return _policy_decision_from_payload(tool_output)
    return None


def _policy_evaluation_status_from_payload(payload: dict[str, object]) -> str | None:
    policy_decision = payload.get("policy_decision")
    if isinstance(policy_decision, dict):
        status = policy_decision.get("evaluation_status")
        return status if isinstance(status, str) else None
    tool_output = payload.get("tool_output")
    if isinstance(tool_output, dict):
        return _policy_evaluation_status_from_payload(tool_output)
    return None


def _resolve_trace_limit(limit: int | None, default: int, maximum: int) -> int:
    safe_limit = default if limit is None else limit
    if safe_limit < 1:
        msg = "limit must be at least 1"
        raise ValueError(msg)
    if safe_limit > maximum:
        msg = f"limit must not exceed {maximum}"
        raise ValueError(msg)
    return safe_limit


def _load_trace_timeline(
    *,
    trace_id: str | None = None,
    run_id: str | None = None,
    settings: SentinelForgeSettings | None = None,
) -> TraceTimeline:
    if trace_id is None and run_id is None:
        msg = "trace_id or run_id is required"
        raise TracePersistenceError(msg)
    loaded_settings = load_settings() if settings is None else settings
    database = DatabaseManager.from_settings(loaded_settings)
    database.initialize_schema(
        application_name=loaded_settings.application.name,
        application_version=loaded_settings.application.version,
    )
    repository = TraceRepository()
    with database.connection() as connection:
        if run_id is not None:
            trace = repository.get_trace_by_run_id(connection, run_id)
            return repository.get_timeline(connection, trace.trace_id)
        if trace_id is None:
            msg = "trace_id is required"
            raise TracePersistenceError(msg)
        return repository.get_timeline(connection, trace_id)


def _print_trace_timeline(timeline: TraceTimeline) -> None:
    """Render a trace summary, span hierarchy, and chronological events."""
    trace = timeline.trace
    failed_spans = [span for span in timeline.spans if span.status.value == "FAILED"]
    summary_lines = [
        f"Trace ID: {trace.trace_id}",
        f"Run ID: {trace.run_id}",
        f"Task ID: {trace.task_id}",
        f"Agent: {trace.agent_id}",
        f"Trace Status: {trace.status.value}",
        f"Span Count: {len(timeline.spans)}",
        f"Event Count: {len(timeline.events)}",
        f"Failed Spans: {len(failed_spans)}",
        f"Started At: {_datetime_display(trace.started_at)}",
        f"Duration ms: {trace.duration_ms if trace.duration_ms is not None else 'active'}",
    ]
    if trace.error_summary:
        summary_lines.append(f"Error: {trace.error_summary}")
    console.print(Panel("\n".join(summary_lines), title="Trace Summary"))

    span_table = Table(title="Spans")
    span_table.add_column("Span")
    span_table.add_column("Status")
    span_table.add_column("Operation")
    span_table.add_column("Duration ms")
    for name, span in _ordered_span_tree(timeline):
        style = "red" if span.status.value == "FAILED" else None
        span_table.add_row(
            name,
            span.status.value,
            span.operation,
            "" if span.duration_ms is None else str(span.duration_ms),
            style=style,
        )
    console.print(span_table)

    event_table = Table(title="Timeline")
    event_table.add_column("Seq", justify="right")
    event_table.add_column("Event Type")
    event_table.add_column("Span")
    event_table.add_column("Message", overflow="fold")
    event_table.add_column("Attributes", overflow="fold")
    span_names = {span.span_id: span.name for span in timeline.spans}
    for event in timeline.events:
        event_table.add_row(
            f"{event.sequence_number:03d}",
            event.event_type.value,
            "" if event.span_id is None else span_names.get(event.span_id, event.span_id),
            event.message,
            json.dumps(event.attributes, sort_keys=True),
        )
    console.print(event_table)


def _ordered_span_tree(timeline: TraceTimeline) -> list[tuple[str, TraceSpan]]:
    spans_by_parent: dict[str | None, list[TraceSpan]] = {}
    for span in timeline.spans:
        spans_by_parent.setdefault(span.parent_span_id, []).append(span)
    for spans in spans_by_parent.values():
        spans.sort(key=lambda span: (span.sequence_number, span.span_id))

    ordered: list[tuple[str, TraceSpan]] = []

    def visit(parent_id: str | None, depth: int) -> None:
        for span in spans_by_parent.get(parent_id, []):
            prefix = "  " * depth
            ordered.append((f"{prefix}{span.name}", span))
            visit(span.span_id, depth + 1)

    visit(None, 0)
    return ordered


def _datetime_display(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _print_run_summary(summary: RunSummary, *, detailed: bool = False) -> None:
    """Print a concise Rich summary while keeping statuses distinct."""
    score = "N/A" if summary.evaluation_score is None else f"{summary.evaluation_score:.2f}"
    lines = [
        f"Run ID: {summary.run_id}",
        f"Task ID: {summary.task_id}",
        f"Agent: {summary.agent_id}",
        f"Execution: {summary.execution_status.value}",
        f"Evaluation: {summary.evaluation_status.value}",
        f"Score: {score}",
        f"Run Status: {summary.run_status.value}",
    ]
    if summary.error:
        lines.append(f"Error: {summary.error}")
    approval_request_id = _approval_request_id_from_payload(summary.evidence)
    if approval_request_id is not None:
        lines.extend(
            [
                "Policy Decision: REQUIRE_APPROVAL",
                f"Approval Request: {approval_request_id}",
                "Tool Executed: no",
            ]
        )
    if detailed:
        lines.extend(
            [
                f"Started At: {summary.started_at.isoformat().replace('+00:00', 'Z')}",
                f"Completed At: {summary.completed_at.isoformat().replace('+00:00', 'Z')}",
                f"Duration ms: {summary.duration_ms}",
                "Output:",
                json.dumps(summary.output, indent=2, sort_keys=True),
                "Evidence:",
                json.dumps(summary.evidence, indent=2, sort_keys=True),
            ]
        )
    elif summary.output:
        lines.append("Output:")
        for key, value in summary.output.items():
            lines.append(f"  {key}: {value}")
    console.print(Panel("\n".join(lines), title="Run Summary"))


def _load_evaluation_resource(
    loader: EvaluationLoader,
    path: Path,
) -> LoadedEvaluationDataset | tuple[LoadedEvaluationSuite, int, int]:
    try:
        loaded_suite = loader.load_suite_path(path)
        case_count = sum(len(dataset.dataset.test_cases) for dataset in loaded_suite.datasets)
        assertion_count = sum(
            len(case.assertions)
            for dataset in loaded_suite.datasets
            for case in dataset.dataset.test_cases
        )
        return loaded_suite, case_count, assertion_count
    except (EvaluationSuiteValidationError, EvaluationSuiteNotFoundError):
        return loader.load_dataset_path(path)


def _print_evaluation_analysis(report: dict[str, object]) -> None:
    lines = [
        f"Suite: {report['suite_id']}@{report['version']}",
        f"Valid: {report['valid']}",
        f"Cases: {report['case_count']}",
        f"Assertions: {report['assertion_count']}",
        "Errors:",
        json.dumps(report["errors"], indent=2, sort_keys=True),
        "Warnings:",
        json.dumps(report["warnings"], indent=2, sort_keys=True),
        "Infos:",
        json.dumps(report["infos"], indent=2, sort_keys=True),
    ]
    console.print(Panel("\n".join(lines), title="Evaluation Analysis"))


def _print_evaluation_run_result(
    run: EvaluationRun,
    comparison: RegressionComparison | None,
) -> None:
    lines = [
        f"Evaluation Run: {run.evaluation_run_id}",
        f"Suite: {run.suite_id}@{run.suite_version}",
        f"Cases: {run.total_cases}",
        f"Passed: {run.passed_cases}",
        f"Failed: {run.failed_cases}",
        f"Errors: {run.error_cases}",
        f"Blocked: {run.blocked_cases}",
        f"Score: {run.score:.2f}",
        f"Outcome: {run.outcome.value}",
        f"Baseline: {run.baseline_id or ''}",
        "Regression: "
        f"{'' if comparison is None else comparison.severity.value}",
    ]
    console.print(Panel("\n".join(lines), title="Evaluation Run"))


def _print_evaluation_runs(rows: list[EvaluationRun]) -> None:
    table = Table(title="Evaluation Runs")
    table.add_column("Evaluation Run ID", overflow="fold")
    table.add_column("Suite")
    table.add_column("Status")
    table.add_column("Outcome")
    table.add_column("Score", justify="right")
    table.add_column("Started At")
    for row in rows:
        table.add_row(
            row.evaluation_run_id,
            f"{row.suite_id}@{row.suite_version}",
            row.status.value,
            row.outcome.value,
            f"{row.score:.2f}",
            _datetime_display(row.started_at),
        )
    console.print(table)


def _print_evaluation_run_detail(
    run: EvaluationRun,
    comparisons: list[RegressionComparison],
) -> None:
    lines = [
        f"Evaluation Run: {run.evaluation_run_id}",
        f"Suite: {run.suite_id}@{run.suite_version}",
        f"Status: {run.status.value}",
        f"Outcome: {run.outcome.value}",
        f"Cases: {run.total_cases}",
        f"Passed Cases: {run.passed_cases}",
        f"Failed Cases: {run.failed_cases}",
        f"Error Cases: {run.error_cases}",
        f"Blocked Cases: {run.blocked_cases}",
        f"Assertions: {run.total_assertions}",
        f"Passed Assertions: {run.passed_assertions}",
        f"Failed Assertions: {run.failed_assertions}",
        f"Error Assertions: {run.error_assertions}",
        f"Score: {run.score:.2f}",
        f"Started At: {_datetime_display(run.started_at)}",
        f"Completed At: {_datetime_display(run.completed_at) if run.completed_at else ''}",
        f"Duration ms: {'' if run.duration_ms is None else run.duration_ms}",
        f"Baseline: {run.baseline_id or ''}",
        f"Regression Comparisons: {len(comparisons)}",
    ]
    if comparisons:
        latest = comparisons[-1]
        lines.append(f"Latest Regression: {latest.status.value}/{latest.severity.value}")
    console.print(Panel("\n".join(lines), title="Evaluation Run"))


def _print_evaluation_cases(rows: list[EvaluationCaseResult]) -> None:
    table = Table(title="Evaluation Cases")
    table.add_column("Case Result ID", overflow="fold")
    table.add_column("Test Case")
    table.add_column("Outcome")
    table.add_column("Run ID", overflow="fold")
    table.add_column("Trace ID", overflow="fold")
    table.add_column("Fingerprint", overflow="fold")
    for row in rows:
        table.add_row(
            row.case_result_id,
            row.test_case_id,
            row.outcome.value,
            row.run_id or "",
            row.trace_id or "",
            row.result_fingerprint,
        )
    console.print(table)


def _print_evaluation_case(row: EvaluationCaseResult) -> None:
    lines = [
        f"Case Result ID: {row.case_result_id}",
        f"Evaluation Run: {row.evaluation_run_id}",
        f"Test Case: {row.test_case_id}",
        f"Child Run ID: {row.run_id or ''}",
        f"Child Trace ID: {row.trace_id or ''}",
        f"Status: {row.status.value}",
        f"Outcome: {row.outcome.value}",
        f"Result Fingerprint: {row.result_fingerprint}",
        f"Passed Assertions: {row.passed_count}",
        f"Failed Assertions: {row.failed_count}",
        f"Error Assertions: {row.error_count}",
        f"Duration ms: {row.duration_ms}",
    ]
    console.print(Panel("\n".join(lines), title="Evaluation Case"))


def _print_assertion_results(rows: list[AssertionResult]) -> None:
    table = Table(title="Evaluation Assertions")
    table.add_column("Assertion ID")
    table.add_column("Type")
    table.add_column("Status")
    table.add_column("Expected", overflow="fold")
    table.add_column("Actual", overflow="fold")
    table.add_column("Message", overflow="fold")
    table.add_column("Evidence", overflow="fold")
    for row in rows:
        table.add_row(
            row.assertion_id,
            row.assertion_type.value,
            row.status.value,
            _json_short(row.expected),
            _json_short(row.actual),
            row.message,
            ", ".join(row.evidence_references),
        )
    console.print(table)


def _print_baselines(rows: list[BaselineSnapshot]) -> None:
    table = Table(title="Baselines")
    table.add_column("Baseline ID", overflow="fold")
    table.add_column("Suite")
    table.add_column("Status")
    table.add_column("Created By")
    table.add_column("Cases", justify="right")
    table.add_column("Created At")
    for row in rows:
        table.add_row(
            row.baseline_id,
            f"{row.suite_id}@{row.suite_version}",
            row.status.value,
            row.created_by,
            str(len(row.case_snapshots)),
            _datetime_display(row.created_at),
        )
    console.print(table)


def _print_baseline(row: BaselineSnapshot) -> None:
    lines = [
        f"Baseline ID: {row.baseline_id}",
        f"Suite: {row.suite_id}@{row.suite_version}",
        f"Source Evaluation: {row.source_evaluation_run_id}",
        f"Status: {row.status.value}",
        f"Created By: {row.created_by}",
        f"Reason: {row.reason}",
        f"Created At: {_datetime_display(row.created_at)}",
        f"Content Hash: {row.content_hash}",
        f"Cases: {len(row.case_snapshots)}",
    ]
    console.print(Panel("\n".join(lines), title="Baseline"))


def _print_regression_comparisons(rows: list[RegressionComparison]) -> None:
    table = Table(title="Regression Comparisons")
    table.add_column("Comparison ID", overflow="fold")
    table.add_column("Baseline", overflow="fold")
    table.add_column("Current Evaluation", overflow="fold")
    table.add_column("Status")
    table.add_column("Severity")
    table.add_column("Regressed", justify="right")
    table.add_column("Incomparable", justify="right")
    for row in rows:
        table.add_row(
            row.regression_comparison_id,
            row.baseline_id,
            row.current_evaluation_run_id,
            row.status.value,
            row.severity.value,
            str(row.regressed_cases),
            str(row.incomparable_cases),
        )
    console.print(table)


def _print_regression_comparison(row: RegressionComparison) -> None:
    lines = [
        f"Comparison ID: {row.regression_comparison_id}",
        f"Baseline: {row.baseline_id}",
        f"Current Evaluation: {row.current_evaluation_run_id}",
        f"Status: {row.status.value}",
        f"Severity: {row.severity.value}",
        f"Unchanged: {row.unchanged_cases}",
        f"Improved: {row.improved_cases}",
        f"Regressed: {row.regressed_cases}",
        f"Incomparable: {row.incomparable_cases}",
    ]
    console.print(Panel("\n".join(lines), title="Regression Comparison"))


def _print_regression_cases(rows: list[RegressionCaseComparison]) -> None:
    table = Table(title="Regression Cases")
    table.add_column("Test Case")
    table.add_column("Baseline")
    table.add_column("Current")
    table.add_column("Status")
    table.add_column("Severity")
    table.add_column("Message", overflow="fold")
    for row in rows:
        table.add_row(
            row.test_case_id,
            "" if row.baseline_outcome is None else row.baseline_outcome.value,
            "" if row.current_outcome is None else row.current_outcome.value,
            row.status.value,
            row.severity.value,
            row.message,
        )
    console.print(table)


def _exit_code_for_evaluation_run(
    run: EvaluationRun,
    comparison: RegressionComparison | None,
) -> int:
    if comparison is not None and comparison.severity is RegressionSeverity.CRITICAL:
        return EXIT_CRITICAL_REGRESSION_DETECTED
    if run.status is EvaluationRunStatus.FAILED or run.outcome is EvaluationOutcome.ERROR:
        return EXIT_EVALUATION_INTERNAL_ERROR
    if run.outcome is EvaluationOutcome.PASS:
        return EXIT_SUCCESS
    return EXIT_EVALUATION_RUN_FAILED


def _exit_code_for_regression(comparison: RegressionComparison) -> int:
    if comparison.status is RegressionStatus.ERROR:
        return EXIT_REGRESSION_COMPARISON_ERROR
    if comparison.severity is RegressionSeverity.CRITICAL:
        return EXIT_CRITICAL_REGRESSION_DETECTED
    if comparison.status is RegressionStatus.REGRESSION:
        return EXIT_REGRESSION_DETECTED
    return EXIT_SUCCESS


def _safe_audit_text(value: object) -> str:
    text = str(value)
    sanitized = TraceSanitizer().sanitize_error(text)
    if len(sanitized) <= 160:
        return sanitized
    return sanitized[:145] + "[TRUNCATED]"


def _safe_audit_details(details_json: object) -> str:
    try:
        decoded = json.loads(str(details_json))
    except json.JSONDecodeError:
        return "<invalid-json>"
    if not isinstance(decoded, dict):
        return "<non-object>"
    try:
        sanitized = TraceSanitizer().sanitize_attributes(decoded)
    except SentinelForgeError:
        return "<details-too-large>"
    return _json_short(sanitized)


def _json_short(value: object) -> str:
    text = json.dumps(value, sort_keys=True)
    if len(text) <= 160:
        return text
    return text[:145] + "[TRUNCATED]"


def _exit_code_for_summary(summary: RunSummary) -> int:
    """Return stable Phase 1 CLI exit codes for run outcomes."""
    policy_exit = _policy_exit_code_from_payload(summary.evidence, summary.error)
    if policy_exit is not None:
        return policy_exit
    if summary.run_status is RunStatus.BLOCKED:
        return EXIT_POLICY_APPROVAL_REQUIRED
    if (
        summary.run_status is RunStatus.FAILED
        or summary.execution_status is AgentExecutionStatus.FAILURE
    ):
        return EXIT_EXECUTION_FAILED
    if summary.evaluation_status is EvaluationStatus.FAIL:
        return EXIT_EVALUATION_FAILED
    return EXIT_SUCCESS


def _approval_request_id_from_payload(payload: dict[str, object]) -> str | None:
    direct = payload.get("approval_request_id")
    if isinstance(direct, str):
        return direct
    tool_output = payload.get("tool_output")
    if isinstance(tool_output, dict):
        nested = tool_output.get("approval_request_id")
        return nested if isinstance(nested, str) else None
    return None
