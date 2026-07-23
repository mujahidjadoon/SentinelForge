"""Controlled multi-agent orchestration service."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from sentinelforge.approvals.models import ApprovalResumeRequest
from sentinelforge.approvals.resume import ApprovalResumeCoordinator
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    OrchestrationBlockedError,
    OrchestrationBudgetExceededError,
    OrchestrationCanceledError,
    OrchestrationIntegrityError,
    OrchestrationRunNotFoundError,
    OrchestrationValidationError,
)
from sentinelforge.models.enums import (
    AgentMessageType,
    AgentMessageVisibility,
    AgentTaskStatus,
    AuditEventType,
    OrchestrationFailureCategory,
    OrchestrationOutcome,
    OrchestrationRunStatus,
    Severity,
)
from sentinelforge.models.json import JsonObject, json_dumps_canonical
from sentinelforge.orchestrations.context import OrchestrationContextBuilder
from sentinelforge.orchestrations.fingerprints import canonical_hash
from sentinelforge.orchestrations.identifiers import (
    generate_agent_attempt_id,
    generate_agent_message_id,
    generate_agent_task_id,
    generate_orchestration_event_id,
    generate_orchestration_result_id,
    generate_orchestration_run_id,
)
from sentinelforge.orchestrations.loader import LoadedWorkflowDefinition, OrchestrationLoader
from sentinelforge.orchestrations.models import (
    AgentMessage,
    AgentTaskAttempt,
    OrchestratedAgentTask,
    OrchestrationEvent,
    OrchestrationRequest,
    OrchestrationRun,
    WorkflowResult,
)
from sentinelforge.orchestrations.runtime import AgentRuntime
from sentinelforge.orchestrations.scheduler import OrchestrationScheduler
from sentinelforge.orchestrations.state_machine import (
    transition_run_status,
    transition_task_status,
)
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.orchestration_repository import (
    AgentProfileRepository,
    OrchestrationRepository,
    WorkflowRepository,
)
from sentinelforge.storage.repositories.run_repository import RunRepository


@dataclass(frozen=True)
class OrchestrationRunResult:
    """High-level result returned by create/run/resume/cancel operations."""

    run: OrchestrationRun
    tasks: list[OrchestratedAgentTask]
    result: WorkflowResult | None = None


class OrchestrationService:
    """Coordinate deterministic controlled multi-agent workflow execution."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        database: DatabaseManager,
        run_manager: RunManager | None = None,
        approval_resume: ApprovalResumeCoordinator | None = None,
        loader: OrchestrationLoader | None = None,
        profile_repository: AgentProfileRepository | None = None,
        workflow_repository: WorkflowRepository | None = None,
        orchestration_repository: OrchestrationRepository | None = None,
        scheduler: OrchestrationScheduler | None = None,
        runtime: AgentRuntime | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.loader = loader or OrchestrationLoader(settings)
        self.profile_repository = profile_repository or AgentProfileRepository()
        self.workflow_repository = workflow_repository or WorkflowRepository()
        self.orchestration_repository = orchestration_repository or OrchestrationRepository()
        self.scheduler = scheduler or OrchestrationScheduler()
        self.runtime = runtime or AgentRuntime(run_manager=run_manager)
        self.approval_resume = approval_resume
        self.audit_repository = audit_repository or RunRepository()

    def create_run(
        self,
        *,
        workflow_id: str,
        user_task: str,
        requested_by: str,
        workflow_version: str | None = None,
    ) -> OrchestrationRunResult:
        """Create and validate one orchestration run without executing it."""
        request = OrchestrationRequest(
            workflow_id=workflow_id,
            workflow_version=workflow_version,
            user_task=user_task,
            requested_by=requested_by,
        )
        loaded = self.loader.load_workflow_reference(workflow_id)
        workflow = loaded.workflow
        if workflow_version is not None and workflow.version != workflow_version:
            msg = f"Requested workflow version not found: {workflow_id}@{workflow_version}"
            raise OrchestrationValidationError(msg)
        run_id = generate_orchestration_run_id()
        request_hash = canonical_hash(request.model_dump(mode="json"))
        run = OrchestrationRun(
            orchestration_run_id=run_id,
            workflow_id=workflow.workflow_id,
            workflow_version=workflow.version,
            workflow_hash=loaded.content_hash,
            request=request,
            request_hash=request_hash,
            status=OrchestrationRunStatus.CREATED,
            total_tasks=len(workflow.tasks),
            created_by=requested_by,
            content_hash=canonical_hash(
                {
                    "run_id": run_id,
                    "workflow_hash": loaded.content_hash,
                    "request_hash": request_hash,
                    "status": OrchestrationRunStatus.CREATED.value,
                }
            ),
            metadata={"phase": "8"},
        )
        tasks = self._initial_tasks(run, loaded)
        with self.database.connection() as connection:
            self._register_loaded_workflow(connection, loaded)
            self.orchestration_repository.create_run(connection, run)
            self.orchestration_repository.create_tasks(connection, tasks)
            self._record_event(
                connection,
                run_id,
                None,
                "orchestration.created",
                {"status": "CREATED"},
            )
            self._audit(
                connection,
                AuditEventType.ORCHESTRATION_CREATED,
                Severity.INFO,
                "Orchestration created.",
                run,
            )
            run = self._transition_run(
                connection,
                run,
                OrchestrationRunStatus.VALIDATING,
            )
            self._record_event(
                connection,
                run_id,
                None,
                "orchestration.validation_started",
                {"workflow_id": workflow.workflow_id},
            )
            run = self._transition_run(connection, run, OrchestrationRunStatus.READY)
            self._record_event(
                connection,
                run_id,
                None,
                "orchestration.validation_completed",
                {"status": "READY"},
            )
        return OrchestrationRunResult(run=run, tasks=tasks)

    def run(self, run_id: str, *, resume_blocked: bool = False) -> OrchestrationRunResult:
        """Execute a READY orchestration run sequentially until terminal or blocked."""
        with self.database.connection() as connection:
            active_workflow_task_id: str | None = None
            run = self.orchestration_repository.get_run(connection, run_id)
            if run.status is OrchestrationRunStatus.CANCELED:
                raise OrchestrationCanceledError(f"orchestration run canceled: {run_id}")
            if run.status in {OrchestrationRunStatus.COMPLETED, OrchestrationRunStatus.FAILED}:
                msg = f"orchestration run is terminal and cannot replay: {run_id}"
                raise OrchestrationIntegrityError(msg)
            if run.status is OrchestrationRunStatus.BLOCKED and not resume_blocked:
                raise OrchestrationBlockedError(f"orchestration run is blocked: {run_id}")
            if run.status is OrchestrationRunStatus.RUNNING and not resume_blocked:
                msg = f"orchestration run is already running: {run_id}"
                raise OrchestrationValidationError(msg)
            if run.status not in {
                OrchestrationRunStatus.READY,
                OrchestrationRunStatus.PAUSED,
                OrchestrationRunStatus.BLOCKED,
                OrchestrationRunStatus.RUNNING,
            }:
                msg = f"orchestration run is not executable from {run.status.value}"
                raise OrchestrationValidationError(msg)
            loaded = self.loader.load_workflow_reference(run.workflow_id)
            self._verify_run_integrity(run, loaded)
            if run.status is OrchestrationRunStatus.RUNNING:
                run = run.model_copy(update={"started_at": run.started_at or datetime.now(UTC)})
                self.orchestration_repository.update_run(connection, run)
            else:
                run = self._transition_run(
                    connection,
                    run.model_copy(update={"started_at": run.started_at or datetime.now(UTC)}),
                    OrchestrationRunStatus.RUNNING,
                )
            self._record_event(connection, run_id, None, "orchestration.started", {})
            self._audit(
                connection,
                AuditEventType.ORCHESTRATION_STARTED,
                Severity.INFO,
                "Orchestration started.",
                run,
            )
            try:
                steps = 0
                while True:
                    if steps >= self.settings.orchestration.maximum_scheduler_steps:
                        raise OrchestrationBudgetExceededError(
                            "orchestration scheduler step budget exceeded"
                        )
                    self._ensure_duration_budget(run, loaded)
                    steps += 1
                    tasks = self.orchestration_repository.list_tasks(connection, run_id)
                    decision = self.scheduler.select_next(loaded.workflow, tasks)
                    self._record_event(
                        connection,
                        run_id,
                        None,
                        "scheduler.step",
                        {
                            "step": steps,
                            "reason": decision.reason,
                            "selected_task_id": decision.selected_task_id,
                        },
                    )
                    if decision.blocked:
                        run = self._block_run(connection, run, "approval-required")
                        return OrchestrationRunResult(run=run, tasks=tasks)
                    if decision.deadlocked:
                        return self._fail_run(
                            connection,
                            run,
                            tasks,
                            OrchestrationFailureCategory.DEADLOCK,
                            "Dependency deadlock detected.",
                        )
                    if decision.selected_task_id is None:
                        return self._complete_run(connection, run, tasks)
                    active_workflow_task_id = decision.selected_task_id
                    run, blocked = self._execute_selected_task(
                        connection,
                        loaded=loaded,
                        run=run,
                        workflow_task_id=decision.selected_task_id,
                    )
                    active_workflow_task_id = None
                    if run.status in {
                        OrchestrationRunStatus.COMPLETED,
                        OrchestrationRunStatus.FAILED,
                    }:
                        tasks = self.orchestration_repository.list_tasks(connection, run_id)
                        result = None
                        try:
                            result = self.orchestration_repository.get_result(connection, run_id)
                        except OrchestrationRunNotFoundError:
                            result = None
                        return OrchestrationRunResult(run=run, tasks=tasks, result=result)
                    if blocked:
                        tasks = self.orchestration_repository.list_tasks(connection, run_id)
                        run = self._block_run(connection, run, "approval-required")
                        return OrchestrationRunResult(run=run, tasks=tasks)
            except OrchestrationBudgetExceededError as exc:
                return self._finalize_budget_failure(
                    connection,
                    run_id,
                    active_workflow_task_id=active_workflow_task_id,
                    message=str(exc),
                )
        raise OrchestrationRunNotFoundError(f"Orchestration run not found: {run_id}")

    def resume(self, run_id: str, *, operator_id: str) -> OrchestrationRunResult:
        """Resume a blocked orchestration run through controlled validation."""
        with self.database.connection() as connection:
            run = self.orchestration_repository.get_run(connection, run_id)
            if run.status is not OrchestrationRunStatus.BLOCKED:
                msg = f"orchestration run is not blocked: {run_id}"
                raise OrchestrationValidationError(msg)
            tasks = self.orchestration_repository.list_tasks(connection, run_id)
            waiting = [
                task for task in tasks if task.status is AgentTaskStatus.WAITING_FOR_APPROVAL
            ]
            if not waiting:
                return self.run(run_id, resume_blocked=True)
            task = waiting[0]
            if task.waiting_approval_request_id is None:
                msg = "blocked task is missing approval request linkage"
                raise OrchestrationIntegrityError(msg)
        if self.approval_resume is not None:
            self.approval_resume.resume(
                ApprovalResumeRequest(
                    approval_request_id=task.waiting_approval_request_id,
                    reviewer_or_operator_id=operator_id,
                    requested_at=datetime.now(UTC),
                )
            )
        with self.database.connection() as connection:
            run = self.orchestration_repository.get_run(connection, run_id)
            task = self.orchestration_repository.get_task(connection, task.agent_task_id)
            completed = datetime.now(UTC)
            resumed_status = transition_task_status(task.status, AgentTaskStatus.RUNNING)
            task = task.model_copy(
                update={
                    "status": transition_task_status(
                        resumed_status,
                        AgentTaskStatus.SUCCEEDED,
                    ),
                    "completed_at": completed,
                    "duration_ms": _duration_ms(task.started_at, completed),
                    "output_hash": canonical_hash(
                        {
                            "approval_request_id": task.waiting_approval_request_id,
                            "resumed": True,
                        }
                    ),
                    "waiting_approval_request_id": None,
                }
            )
            self.orchestration_repository.update_task(connection, task)
            self._create_message(
                connection,
                run_id=run_id,
                source_task_id=task.workflow_task_id,
                target_task_id=None,
                message_type=AgentMessageType.STATUS,
                visibility=AgentMessageVisibility.SHARED_WITH_WORKFLOW,
                subject="Approval resumed",
                content=f"Task resumed after approval: {task.workflow_task_id}",
                evidence_references=[],
            )
            run = self._transition_run(connection, run, OrchestrationRunStatus.RUNNING)
            self._record_event(
                connection,
                run_id,
                task.agent_task_id,
                "orchestration.resumed",
                {"approval_resumed": True},
            )
            self._audit(
                connection,
                AuditEventType.ORCHESTRATION_RESUMED,
                Severity.INFO,
                "Orchestration resumed.",
                run,
            )
        return self.run(run_id, resume_blocked=True)

    def cancel(self, run_id: str, *, reason: str) -> OrchestrationRunResult:
        """Cancel a READY/RUNNING/PAUSED/BLOCKED orchestration run."""
        if not reason.strip() or len(reason) > 1_000:
            msg = "cancellation reason must be non-empty and <= 1000 characters"
            raise OrchestrationValidationError(msg)
        with self.database.connection() as connection:
            run = self.orchestration_repository.get_run(connection, run_id)
            if run.status in {
                OrchestrationRunStatus.COMPLETED,
                OrchestrationRunStatus.FAILED,
                OrchestrationRunStatus.CANCELED,
            }:
                msg = f"terminal orchestration run cannot be canceled: {run_id}"
                raise OrchestrationCanceledError(msg)
            now = datetime.now(UTC)
            tasks = self.orchestration_repository.list_tasks(connection, run_id)
            for task in tasks:
                if task.status in {
                    AgentTaskStatus.PENDING,
                    AgentTaskStatus.READY,
                    AgentTaskStatus.WAITING_FOR_DEPENDENCY,
                    AgentTaskStatus.RUNNING,
                    AgentTaskStatus.WAITING_FOR_APPROVAL,
                    AgentTaskStatus.BLOCKED,
                }:
                    target = AgentTaskStatus.CANCELED
                    task = task.model_copy(
                        update={
                            "status": transition_task_status(task.status, target),
                            "completed_at": now,
                            "error_code": "canceled",
                            "error_message": reason.strip(),
                        }
                    )
                    self.orchestration_repository.update_task(connection, task)
            run = run.model_copy(
                update={
                    "status": transition_run_status(run.status, OrchestrationRunStatus.CANCELED),
                    "outcome": OrchestrationOutcome.CANCELED,
                    "completed_at": now,
                    "duration_ms": _duration_ms(run.started_at, now),
                    "content_hash": canonical_hash({"run_id": run_id, "status": "CANCELED"}),
                }
            )
            self.orchestration_repository.update_run(connection, run)
            self._record_event(
                connection,
                run_id,
                None,
                "orchestration.canceled",
                {"reason": reason},
            )
            self._audit(
                connection,
                AuditEventType.ORCHESTRATION_CANCELED,
                Severity.WARNING,
                "Orchestration canceled.",
                run,
                extra={"reason": reason.strip()},
            )
            tasks = self.orchestration_repository.list_tasks(connection, run_id)
        return OrchestrationRunResult(run=run, tasks=tasks)

    def verify(self, run_id: str) -> bool:
        """Verify immutable run/workflow/request hash linkage."""
        with self.database.connection() as connection:
            run = self.orchestration_repository.get_run(connection, run_id)
            loaded = self.loader.load_workflow_reference(run.workflow_id)
            self._verify_run_integrity(run, loaded)
            self._record_event(connection, run_id, None, "orchestration.integrity_verified", {})
        return True

    def _execute_selected_task(
        self,
        connection: sqlite3.Connection,
        *,
        loaded: LoadedWorkflowDefinition,
        run: OrchestrationRun,
        workflow_task_id: str,
    ) -> tuple[OrchestrationRun, bool]:
        workflow_task = loaded.workflow.task_by_id(workflow_task_id)
        task = next(
            item
            for item in self.orchestration_repository.list_tasks(
                connection,
                run.orchestration_run_id,
            )
            if item.workflow_task_id == workflow_task_id
        )
        profile = loaded.profiles[workflow_task.agent_profile_id].profile
        messages = self.orchestration_repository.list_messages(connection, run.orchestration_run_id)
        all_tasks = self.orchestration_repository.list_tasks(connection, run.orchestration_run_id)
        context = OrchestrationContextBuilder(self.settings.orchestration).build(
            run=run,
            workflow=loaded.workflow,
            workflow_task=workflow_task,
            profile=profile,
            tasks=all_tasks,
            messages=messages,
        )
        if context.truncated:
            raise OrchestrationBudgetExceededError(
                "orchestration input context budget exceeded"
            )
        self._ensure_duration_budget(run, loaded)
        self._ensure_budget_available(
            connection,
            run,
            loaded=loaded,
            requested_attempts=1,
            requested_messages=1,
        )
        if _workflow_task_proposes_tool(workflow_task) and workflow_task.maximum_tool_calls > 0:
            self._ensure_budget_available(
                connection,
                run,
                loaded=loaded,
                requested_tool_calls=1,
            )
        if task.status is not AgentTaskStatus.READY:
            task = task.model_copy(
                update={"status": transition_task_status(task.status, AgentTaskStatus.READY)}
            )
            self.orchestration_repository.update_task(connection, task)
        started = datetime.now(UTC)
        task = task.model_copy(
            update={
                "status": transition_task_status(task.status, AgentTaskStatus.RUNNING),
                "attempt_number": task.attempt_number + 1,
                "started_at": task.started_at or started,
                "input_context_hash": context.context_hash,
            }
        )
        self.orchestration_repository.update_task(connection, task)
        attempt = AgentTaskAttempt(
            attempt_id=generate_agent_attempt_id(),
            agent_task_id=task.agent_task_id,
            attempt_number=task.attempt_number,
            status=AgentTaskStatus.RUNNING,
            input_hash=context.context_hash,
            started_at=started,
        )
        self.orchestration_repository.create_attempt(connection, attempt)
        self._record_event(
            connection,
            run.orchestration_run_id,
            task.agent_task_id,
            "agent_task.started",
            {"workflow_task_id": workflow_task_id, "attempt": task.attempt_number},
        )
        if _workflow_task_proposes_tool(workflow_task) and workflow_task.maximum_tool_calls > 0:
            self._ensure_budget_available(
                connection,
                run,
                loaded=loaded,
                requested_tool_calls=1,
            )
        # Child tool-backed runs use the existing RunManager and open their own
        # SQLite connection, so persist the in-flight orchestration state first.
        connection.commit()
        execution = self.runtime.execute(
            task=task,
            workflow_task=workflow_task,
            profile=profile,
            context=context,
            attempt_number=task.attempt_number,
        )
        if execution.failure_category is OrchestrationFailureCategory.BUDGET_EXCEEDED:
            raise OrchestrationBudgetExceededError(execution.result.summary)
        completed = datetime.now(UTC)
        attempt_status = execution.result.status
        attempt = attempt.model_copy(
            update={
                "status": attempt_status,
                "completed_at": completed,
                "duration_ms": _duration_ms(started, completed),
                "failure_category": execution.failure_category,
                "error_code": None
                if execution.failure_category is None
                else execution.failure_category.value.lower(),
                "error_message": None
                if execution.failure_category is None
                else execution.result.summary,
                "output_hash": execution.result.result_fingerprint,
                "result_fingerprint": execution.result.result_fingerprint,
                "tool_call_count": execution.tool_call_count,
                "message_count": 1,
            }
        )
        self.orchestration_repository.update_attempt(connection, attempt)
        if execution.retryable and task.attempt_number < workflow_task.maximum_attempts:
            task = task.model_copy(
                update={"status": transition_task_status(task.status, AgentTaskStatus.READY)}
            )
            self.orchestration_repository.update_task(connection, task)
            self._record_event(
                connection,
                run.orchestration_run_id,
                task.agent_task_id,
                "agent_retry.scheduled",
                {"attempt": task.attempt_number},
            )
            return self._refresh_run_counts(connection, run), False
        task_status = execution.result.status
        updates: dict[str, object] = {
            "status": transition_task_status(task.status, task_status),
            "completed_at": completed
            if task_status
            in {AgentTaskStatus.SUCCEEDED, AgentTaskStatus.FAILED, AgentTaskStatus.BLOCKED}
            else None,
            "duration_ms": _duration_ms(task.started_at, completed),
            "output_hash": execution.result.result_fingerprint,
            "error_code": None
            if execution.failure_category is None
            else execution.failure_category.value.lower(),
            "error_message": None
            if execution.failure_category is None
            else execution.result.summary,
            "waiting_approval_request_id": execution.approval_request_id,
            "metadata": {
                **task.metadata,
                "child_run_id": execution.child_run_id,
                "child_trace_id": execution.child_trace_id,
                "evidence_references": execution.evidence_references,
            },
        }
        task = task.model_copy(update=updates)
        self.orchestration_repository.update_task(connection, task)
        self._create_message(
            connection,
            run_id=run.orchestration_run_id,
            source_task_id=workflow_task_id,
            target_task_id=None,
            message_type=AgentMessageType.RESULT,
            visibility=AgentMessageVisibility.SHARED_WITH_WORKFLOW,
            subject=f"Task result: {workflow_task_id}",
            content=execution.result.summary,
            evidence_references=execution.evidence_references,
        )
        event_name = (
            "agent_task.waiting_for_approval"
            if task_status is AgentTaskStatus.WAITING_FOR_APPROVAL
            else f"agent_task.{task_status.value.lower()}"
        )
        self._record_event(
            connection,
            run.orchestration_run_id,
            task.agent_task_id,
            event_name,
            {
                "workflow_task_id": workflow_task_id,
                "failure_category": None
                if execution.failure_category is None
                else execution.failure_category.value,
                "approval_request_id": execution.approval_request_id,
            },
        )
        if execution.failure_category is not None:
            self._audit_task_failure(connection, run, task, execution.failure_category)
        run = self._refresh_run_counts(connection, run)
        blocked = task_status is AgentTaskStatus.WAITING_FOR_APPROVAL
        if task_status is AgentTaskStatus.FAILED and workflow_task.required:
            failed = self._fail_run(
                connection,
                run,
                self.orchestration_repository.list_tasks(connection, run.orchestration_run_id),
                execution.failure_category or OrchestrationFailureCategory.AGENT_FAILURE,
                execution.result.summary,
            )
            return failed.run, False
        return run, blocked

    def _complete_run(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        tasks: list[OrchestratedAgentTask],
    ) -> OrchestrationRunResult:
        workflow = self.loader.load_workflow_reference(run.workflow_id).workflow
        required_failed = [
            task.workflow_task_id
            for task in tasks
            if workflow.task_by_id(task.workflow_task_id).required
            and task.status is not AgentTaskStatus.SUCCEEDED
        ]
        optional_failed = [
            task.workflow_task_id
            for task in tasks
            if not workflow.task_by_id(task.workflow_task_id).required
            and task.status in {AgentTaskStatus.FAILED, AgentTaskStatus.SKIPPED}
        ]
        if required_failed:
            return self._fail_run(
                connection,
                run,
                tasks,
                OrchestrationFailureCategory.OUTPUT_VALIDATION_FAILURE,
                f"Required tasks did not succeed: {', '.join(required_failed)}",
            )
        outcome = (
            OrchestrationOutcome.PARTIAL_SUCCESS
            if optional_failed
            else OrchestrationOutcome.SUCCESS
        )
        result = self._create_result(connection, run, tasks, outcome)
        now = datetime.now(UTC)
        run = run.model_copy(
            update={
                "status": transition_run_status(run.status, OrchestrationRunStatus.COMPLETED),
                "outcome": outcome,
                "completed_at": now,
                "duration_ms": _duration_ms(run.started_at, now),
                "content_hash": canonical_hash(
                    {"run_id": run.orchestration_run_id, "outcome": outcome.value}
                ),
            }
        )
        run = self._refresh_run_counts(connection, run)
        run = run.model_copy(
            update={"status": OrchestrationRunStatus.COMPLETED, "outcome": outcome}
        )
        self.orchestration_repository.update_run(connection, run)
        self._record_event(
            connection,
            run.orchestration_run_id,
            None,
            "orchestration.completed",
            {"outcome": outcome.value},
        )
        self._audit(
            connection,
            AuditEventType.ORCHESTRATION_COMPLETED,
            Severity.INFO,
            "Orchestration completed.",
            run,
        )
        return OrchestrationRunResult(run=run, tasks=tasks, result=result)

    def _fail_run(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        tasks: list[OrchestratedAgentTask],
        category: OrchestrationFailureCategory,
        message: str,
    ) -> OrchestrationRunResult:
        result = self._create_result(
            connection,
            run,
            tasks,
            OrchestrationOutcome.FAILURE,
            message=message,
            enforce_output_budget=False,
        )
        now = datetime.now(UTC)
        run = run.model_copy(
            update={
                "status": transition_run_status(run.status, OrchestrationRunStatus.FAILED),
                "outcome": OrchestrationOutcome.FAILURE,
                "completed_at": now,
                "duration_ms": _duration_ms(run.started_at, now),
                "content_hash": canonical_hash(
                    {"run_id": run.orchestration_run_id, "category": category.value}
                ),
                "metadata": _failure_run_metadata(run, category, message),
            }
        )
        run = self._refresh_run_counts(connection, run)
        run = run.model_copy(
            update={
                "status": OrchestrationRunStatus.FAILED,
                "outcome": OrchestrationOutcome.FAILURE,
            }
        )
        self.orchestration_repository.update_run(connection, run)
        self._record_event(
            connection,
            run.orchestration_run_id,
            None,
            "orchestration.failed",
            {"failure_category": category.value, "message": message},
        )
        self._audit(
            connection,
            AuditEventType.ORCHESTRATION_FAILED,
            Severity.ERROR,
            "Orchestration failed.",
            run,
            extra={"failure_category": category.value},
        )
        return OrchestrationRunResult(run=run, tasks=tasks, result=result)

    def _block_run(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        reason: str,
    ) -> OrchestrationRun:
        run = self._refresh_run_counts(connection, run)
        run = run.model_copy(
            update={
                "status": transition_run_status(run.status, OrchestrationRunStatus.BLOCKED),
                "outcome": OrchestrationOutcome.BLOCKED,
                "content_hash": canonical_hash(
                    {"run_id": run.orchestration_run_id, "blocked": reason}
                ),
            }
        )
        self.orchestration_repository.update_run(connection, run)
        self._record_event(
            connection,
            run.orchestration_run_id,
            None,
            "orchestration.blocked",
            {"reason": reason},
        )
        self._audit(
            connection,
            AuditEventType.ORCHESTRATION_BLOCKED,
            Severity.WARNING,
            "Orchestration blocked.",
            run,
            extra={"failure_category": OrchestrationFailureCategory.APPROVAL_REQUIRED.value},
        )
        return run

    def _finalize_budget_failure(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        *,
        active_workflow_task_id: str | None,
        message: str,
    ) -> OrchestrationRunResult:
        category = OrchestrationFailureCategory.BUDGET_EXCEEDED
        safe_message = _safe_budget_message(message)
        now = datetime.now(UTC)
        run = self.orchestration_repository.get_run(connection, run_id)
        tasks = self.orchestration_repository.list_tasks(connection, run_id)
        task_ids_to_fail = {
            task.workflow_task_id
            for task in tasks
            if task.status is AgentTaskStatus.RUNNING
        }
        if active_workflow_task_id is not None:
            task_ids_to_fail.add(active_workflow_task_id)
        if not task_ids_to_fail:
            for task in tasks:
                if task.status in _NONTERMINAL_TASK_STATUSES:
                    task_ids_to_fail.add(task.workflow_task_id)
                    break
        diagnostic_hash = canonical_hash(
            {
                "run_id": run_id,
                "failure_category": category.value,
                "message": safe_message,
            }
        )
        for task in tasks:
            if task.workflow_task_id not in task_ids_to_fail:
                continue
            if task.status not in _NONTERMINAL_TASK_STATUSES:
                continue
            failed_task = task.model_copy(
                update={
                    "status": _terminal_failed_task_status(task.status),
                    "completed_at": now,
                    "duration_ms": _duration_ms(task.started_at, now),
                    "output_hash": diagnostic_hash,
                    "error_code": category.value.lower(),
                    "error_message": safe_message,
                    "metadata": {
                        **task.metadata,
                        "failure_category": category.value,
                        "budget_failure": True,
                    },
                }
            )
            self.orchestration_repository.update_task(connection, failed_task)
            attempts = self.orchestration_repository.list_attempts(connection, task.agent_task_id)
            if attempts and attempts[-1].status in _NONTERMINAL_TASK_STATUSES:
                attempt = attempts[-1].model_copy(
                    update={
                        "status": AgentTaskStatus.FAILED,
                        "completed_at": now,
                        "duration_ms": _duration_ms(attempts[-1].started_at, now),
                        "failure_category": category,
                        "error_code": category.value.lower(),
                        "error_message": safe_message,
                        "output_hash": diagnostic_hash,
                        "result_fingerprint": diagnostic_hash,
                    }
                )
                self.orchestration_repository.update_attempt(connection, attempt)
        tasks = self.orchestration_repository.list_tasks(connection, run_id)
        result = self._create_result(
            connection,
            run,
            tasks,
            OrchestrationOutcome.FAILURE,
            message=safe_message,
            enforce_output_budget=False,
        )
        run = self._refresh_run_counts(connection, run, enforce_budgets=False)
        run = run.model_copy(
            update={
                "status": _terminal_failed_run_status(run.status),
                "outcome": OrchestrationOutcome.FAILURE,
                "current_task_id": None,
                "completed_at": now,
                "duration_ms": _duration_ms(run.started_at, now),
                "content_hash": canonical_hash(
                    {
                        "run_id": run_id,
                        "category": category.value,
                        "message": safe_message,
                    }
                ),
                "metadata": {
                    **run.metadata,
                    "error_code": category.value.lower(),
                    "error_message": safe_message,
                    "failure_category": category.value,
                },
            }
        )
        self.orchestration_repository.update_run(connection, run)
        self._record_event(
            connection,
            run_id,
            None,
            "orchestration.budget_exceeded",
            {
                "failure_category": category.value,
                "message": safe_message,
                "active_workflow_task_id": active_workflow_task_id,
            },
        )
        self._audit(
            connection,
            AuditEventType.ORCHESTRATION_BUDGET_EXCEEDED,
            Severity.ERROR,
            "Orchestration budget exceeded.",
            run,
            extra={"failure_category": category.value, "error_message": safe_message},
        )
        tasks = self.orchestration_repository.list_tasks(connection, run_id)
        return OrchestrationRunResult(run=run, tasks=tasks, result=result)

    def _create_result(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        tasks: list[OrchestratedAgentTask],
        outcome: OrchestrationOutcome,
        *,
        message: str | None = None,
        enforce_output_budget: bool = True,
    ) -> WorkflowResult:
        task_results: list[JsonObject] = [
            {
                "workflow_task_id": task.workflow_task_id,
                "status": task.status.value,
                "output_hash": task.output_hash,
                "error_code": task.error_code,
            }
            for task in sorted(tasks, key=lambda item: item.workflow_task_id)
        ]
        failed = [
            task.workflow_task_id
            for task in tasks
            if task.status is AgentTaskStatus.FAILED
        ]
        blocked = [
            task.workflow_task_id
            for task in tasks
            if task.status
            in {AgentTaskStatus.BLOCKED, AgentTaskStatus.WAITING_FOR_APPROVAL}
        ]
        evidence = sorted(
            {
                item
                for task in tasks
                for item in _metadata_list(task, "evidence_references")
            }
        )
        payload = {
            "outcome": outcome.value,
            "tasks": task_results,
            "failed": failed,
            "blocked": blocked,
            "evidence": evidence,
        }
        result = WorkflowResult(
            orchestration_result_id=generate_orchestration_result_id(),
            orchestration_run_id=run.orchestration_run_id,
            outcome=outcome,
            summary=message or f"Workflow completed with outcome {outcome.value}.",
            task_results=task_results,
            evidence_references=evidence,
            failed_tasks=failed,
            blocked_tasks=blocked,
            warnings=[],
            limitations=["Phase 8 executes sequentially and does not create dynamic agents."],
            result_fingerprint=canonical_hash(payload),
        )
        if enforce_output_budget:
            exceeded = _workflow_result_output_budget_exceeded(
                limit=self.settings.orchestration.maximum_output_characters,
                result=result,
            )
            if exceeded is not None:
                component, measured, limit = exceeded
                raise OrchestrationBudgetExceededError(
                    "workflow result output budget exceeded: "
                    f"{component}={measured} limit={limit}"
                )
        try:
            self.orchestration_repository.create_result(connection, result)
        except Exception:
            # Blocked runs can later resume; terminal result creation is one-shot.
            raise
        self._record_event(
            connection,
            run.orchestration_run_id,
            None,
            "orchestration.result_created",
            {"outcome": outcome.value, "result_fingerprint": result.result_fingerprint},
        )
        return result

    def _register_loaded_workflow(
        self,
        connection: sqlite3.Connection,
        loaded: LoadedWorkflowDefinition,
    ) -> None:
        for profile in loaded.profiles.values():
            self.profile_repository.upsert_profile_definition(
                connection,
                profile.profile,
                source_path=profile.source_path_display,
            )
        self.workflow_repository.upsert_workflow_definition(
            connection,
            loaded.workflow,
            source_path=loaded.source_path_display,
        )

    def _initial_tasks(
        self,
        run: OrchestrationRun,
        loaded: LoadedWorkflowDefinition,
    ) -> list[OrchestratedAgentTask]:
        tasks: list[OrchestratedAgentTask] = []
        for definition in loaded.workflow.tasks:
            profile = loaded.profiles[definition.agent_profile_id].profile
            tasks.append(
                OrchestratedAgentTask(
                    agent_task_id=generate_agent_task_id(),
                    orchestration_run_id=run.orchestration_run_id,
                    workflow_task_id=definition.task_id,
                    agent_profile_id=profile.agent_profile_id,
                    agent_profile_version=profile.version,
                    agent_profile_hash=profile.content_hash or canonical_hash(
                        profile.model_dump(mode="json")
                    ),
                    status=AgentTaskStatus.PENDING,
                    failure_policy=definition.failure_policy,
                    metadata={"required": definition.required},
                )
            )
        return tasks

    def _transition_run(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        target: OrchestrationRunStatus,
    ) -> OrchestrationRun:
        updated = run.model_copy(
            update={
                "status": transition_run_status(run.status, target),
                "content_hash": canonical_hash(
                    {
                        "run_id": run.orchestration_run_id,
                        "status": target.value,
                        "workflow_hash": run.workflow_hash,
                        "request_hash": run.request_hash,
                    }
                ),
            }
        )
        self.orchestration_repository.update_run(connection, updated)
        return updated

    def _refresh_run_counts(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        *,
        enforce_budgets: bool = True,
    ) -> OrchestrationRun:
        tasks = self.orchestration_repository.list_tasks(connection, run.orchestration_run_id)
        attempts = [
            attempt
            for task in tasks
            for attempt in self.orchestration_repository.list_attempts(
                connection,
                task.agent_task_id,
            )
        ]
        messages = self.orchestration_repository.list_messages(connection, run.orchestration_run_id)
        updated = run.model_copy(
            update={
                "completed_tasks": sum(
                    1 for task in tasks if task.status is AgentTaskStatus.SUCCEEDED
                ),
                "failed_tasks": sum(1 for task in tasks if task.status is AgentTaskStatus.FAILED),
                "blocked_tasks": sum(
                    1
                    for task in tasks
                    if task.status
                    in {AgentTaskStatus.BLOCKED, AgentTaskStatus.WAITING_FOR_APPROVAL}
                ),
                "skipped_tasks": sum(1 for task in tasks if task.status is AgentTaskStatus.SKIPPED),
                "total_attempts": len(attempts),
                "total_tool_calls": sum(attempt.tool_call_count for attempt in attempts),
                "total_messages": len(messages),
            }
        )
        self.orchestration_repository.update_run(connection, updated)
        if not enforce_budgets:
            return updated
        if updated.total_attempts > self.settings.orchestration.maximum_total_attempts:
            raise OrchestrationBudgetExceededError("orchestration attempt budget exceeded")
        if updated.total_tool_calls > self.settings.orchestration.maximum_total_tool_calls:
            raise OrchestrationBudgetExceededError("orchestration tool-call budget exceeded")
        if updated.total_messages > self.settings.orchestration.maximum_total_messages:
            raise OrchestrationBudgetExceededError("orchestration message budget exceeded")
        return updated

    def _ensure_budget_available(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        *,
        loaded: LoadedWorkflowDefinition,
        requested_attempts: int = 0,
        requested_tool_calls: int = 0,
        requested_messages: int = 0,
    ) -> None:
        counts = self._current_budget_counts(connection, run.orchestration_run_id)
        attempt_limit = min(
            self.settings.orchestration.maximum_total_attempts,
            loaded.workflow.maximum_total_attempts,
        )
        tool_limit = min(
            self.settings.orchestration.maximum_total_tool_calls,
            loaded.workflow.maximum_total_tool_calls,
        )
        message_limit = min(
            self.settings.orchestration.maximum_total_messages,
            loaded.workflow.maximum_total_messages,
        )
        if counts["attempts"] + requested_attempts > attempt_limit:
            raise OrchestrationBudgetExceededError("orchestration attempt budget exceeded")
        if counts["tool_calls"] + requested_tool_calls > tool_limit:
            raise OrchestrationBudgetExceededError("orchestration tool-call budget exceeded")
        if counts["messages"] + requested_messages > message_limit:
            raise OrchestrationBudgetExceededError("orchestration message budget exceeded")

    def _ensure_duration_budget(
        self,
        run: OrchestrationRun,
        loaded: LoadedWorkflowDefinition,
    ) -> None:
        if run.started_at is None:
            return
        limit = min(
            self.settings.orchestration.maximum_duration_ms,
            loaded.workflow.maximum_duration_ms,
        )
        if _duration_ms(run.started_at, datetime.now(UTC)) > limit:
            raise OrchestrationBudgetExceededError("orchestration duration budget exceeded")

    def _current_budget_counts(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> dict[str, int]:
        tasks = self.orchestration_repository.list_tasks(connection, run_id)
        attempts = [
            attempt
            for task in tasks
            for attempt in self.orchestration_repository.list_attempts(
                connection,
                task.agent_task_id,
            )
        ]
        messages = self.orchestration_repository.list_messages(connection, run_id)
        return {
            "attempts": len(attempts),
            "tool_calls": sum(attempt.tool_call_count for attempt in attempts),
            "messages": len(messages),
        }

    def _verify_run_integrity(
        self,
        run: OrchestrationRun,
        loaded: LoadedWorkflowDefinition,
    ) -> None:
        if run.workflow_hash != loaded.content_hash:
            msg = "workflow hash no longer matches the orchestration run"
            raise OrchestrationIntegrityError(msg)
        if run.request_hash != canonical_hash(run.request.model_dump(mode="json")):
            msg = "request hash no longer matches the orchestration run"
            raise OrchestrationIntegrityError(msg)

    def _record_event(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        agent_task_id: str | None,
        event_type: str,
        details: JsonObject,
    ) -> None:
        next_sequence = len(self.orchestration_repository.list_events(connection, run_id)) + 1
        payload = {
            "orchestration_run_id": run_id,
            "agent_task_id": agent_task_id,
            "event_type": event_type,
            "sequence_number": next_sequence,
            "details": details,
        }
        event = OrchestrationEvent(
            orchestration_event_id=generate_orchestration_event_id(),
            orchestration_run_id=run_id,
            agent_task_id=agent_task_id,
            event_type=event_type,
            sequence_number=next_sequence,
            details=details,
            content_hash=canonical_hash(payload),
        )
        self.orchestration_repository.record_event(connection, event)

    def _create_message(
        self,
        connection: sqlite3.Connection,
        *,
        run_id: str,
        source_task_id: str | None,
        target_task_id: str | None,
        message_type: AgentMessageType,
        visibility: AgentMessageVisibility,
        subject: str,
        content: str,
        evidence_references: list[str],
    ) -> AgentMessage:
        sequence = len(self.orchestration_repository.list_messages(connection, run_id)) + 1
        payload = {
            "run_id": run_id,
            "source_task_id": source_task_id,
            "target_task_id": target_task_id,
            "message_type": message_type.value,
            "visibility": visibility.value,
            "subject": subject,
            "content": content,
            "evidence_references": evidence_references,
            "sequence": sequence,
        }
        message = AgentMessage(
            agent_message_id=generate_agent_message_id(),
            orchestration_run_id=run_id,
            source_task_id=source_task_id,
            target_task_id=target_task_id,
            message_type=message_type,
            visibility=visibility,
            subject=subject,
            content=content,
            evidence_references=evidence_references,
            sequence_number=sequence,
            content_hash=canonical_hash(payload),
        )
        self.orchestration_repository.create_message(connection, message)
        self._record_event(
            connection,
            run_id,
            None,
            "agent_message.created",
            {"message_type": message_type.value, "sequence_number": sequence},
        )
        return message

    def _audit(
        self,
        connection: sqlite3.Connection,
        event_type: AuditEventType,
        severity: Severity,
        message: str,
        run: OrchestrationRun,
        *,
        extra: JsonObject | None = None,
    ) -> None:
        details: JsonObject = {
            "orchestration_run_id": run.orchestration_run_id,
            "workflow_id": run.workflow_id,
            "workflow_version": run.workflow_version,
            "workflow_hash": run.workflow_hash,
            "status": run.status.value,
            "outcome": None if run.outcome is None else run.outcome.value,
            "task_count": run.total_tasks,
            "tool_call_count": run.total_tool_calls,
            "attempt_count": run.total_attempts,
            "message_count": run.total_messages,
            "requested_by": run.created_by,
        }
        if extra:
            details.update(extra)
        self.audit_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=severity,
            message=message,
            details=details,
        )

    def _audit_task_failure(
        self,
        connection: sqlite3.Connection,
        run: OrchestrationRun,
        task: OrchestratedAgentTask,
        category: OrchestrationFailureCategory,
    ) -> None:
        event_type = AuditEventType.AGENT_TASK_FAILED
        if category is OrchestrationFailureCategory.POLICY_DENIED:
            event_type = AuditEventType.AGENT_TOOL_DENIED
        elif category is OrchestrationFailureCategory.APPROVAL_REQUIRED:
            event_type = AuditEventType.AGENT_APPROVAL_REQUIRED
        self.audit_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=Severity.WARNING,
            message="Orchestration agent task did not complete successfully.",
            details={
                "orchestration_run_id": run.orchestration_run_id,
                "workflow_id": run.workflow_id,
                "workflow_version": run.workflow_version,
                "agent_task_id": task.agent_task_id,
                "agent_profile_id": task.agent_profile_id,
                "status": task.status.value,
                "failure_category": category.value,
                "approval_request_id": task.waiting_approval_request_id,
            },
        )


def _workflow_result_output_budget_exceeded(
    *,
    limit: int,
    result: WorkflowResult,
) -> tuple[str, int, int] | None:
    if limit < 1:
        return None
    aggregate = {
        "summary": result.summary,
        "task_results": result.task_results,
        "evidence_references": result.evidence_references,
        "failed_tasks": result.failed_tasks,
        "blocked_tasks": result.blocked_tasks,
        "warnings": result.warnings,
        "limitations": result.limitations,
    }
    measurements = {
        "workflow_summary": len(result.summary),
        "workflow_result_payload": len(json_dumps_canonical(aggregate)),
    }
    for component, measured in measurements.items():
        if measured > limit:
            return component, measured, limit
    return None


def _duration_ms(started_at: datetime | None, completed_at: datetime) -> int:
    if started_at is None:
        return 0
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


_NONTERMINAL_TASK_STATUSES = {
    AgentTaskStatus.PENDING,
    AgentTaskStatus.READY,
    AgentTaskStatus.RUNNING,
    AgentTaskStatus.WAITING_FOR_DEPENDENCY,
    AgentTaskStatus.WAITING_FOR_APPROVAL,
    AgentTaskStatus.BLOCKED,
}


def _workflow_task_proposes_tool(workflow_task: object) -> bool:
    metadata = getattr(workflow_task, "metadata", {})
    if not isinstance(metadata, dict):
        return False
    behavior = metadata.get("behavior")
    return isinstance(behavior, str) and behavior.startswith("tool_")


def _terminal_failed_task_status(status: AgentTaskStatus) -> AgentTaskStatus:
    if status is AgentTaskStatus.FAILED:
        return AgentTaskStatus.FAILED
    if status is AgentTaskStatus.RUNNING:
        return transition_task_status(status, AgentTaskStatus.FAILED)
    if status is AgentTaskStatus.READY:
        return transition_task_status(
            transition_task_status(status, AgentTaskStatus.RUNNING),
            AgentTaskStatus.FAILED,
        )
    if status in {AgentTaskStatus.PENDING, AgentTaskStatus.WAITING_FOR_DEPENDENCY}:
        return transition_task_status(
            transition_task_status(
                transition_task_status(status, AgentTaskStatus.READY),
                AgentTaskStatus.RUNNING,
            ),
            AgentTaskStatus.FAILED,
        )
    if status is AgentTaskStatus.WAITING_FOR_APPROVAL:
        return transition_task_status(
            transition_task_status(status, AgentTaskStatus.RUNNING),
            AgentTaskStatus.FAILED,
        )
    if status is AgentTaskStatus.BLOCKED:
        return transition_task_status(
            transition_task_status(
                transition_task_status(status, AgentTaskStatus.READY),
                AgentTaskStatus.RUNNING,
            ),
            AgentTaskStatus.FAILED,
        )
    return status


def _terminal_failed_run_status(status: OrchestrationRunStatus) -> OrchestrationRunStatus:
    if status is OrchestrationRunStatus.FAILED:
        return OrchestrationRunStatus.FAILED
    if status is OrchestrationRunStatus.RUNNING:
        return transition_run_status(status, OrchestrationRunStatus.FAILED)
    if status is OrchestrationRunStatus.BLOCKED:
        return transition_run_status(status, OrchestrationRunStatus.FAILED)
    if status in {OrchestrationRunStatus.READY, OrchestrationRunStatus.PAUSED}:
        return transition_run_status(
            transition_run_status(status, OrchestrationRunStatus.RUNNING),
            OrchestrationRunStatus.FAILED,
        )
    if status is OrchestrationRunStatus.VALIDATING:
        return transition_run_status(status, OrchestrationRunStatus.FAILED)
    return status


def _failure_run_metadata(
    run: OrchestrationRun,
    category: OrchestrationFailureCategory,
    message: str,
) -> JsonObject:
    metadata: JsonObject = {
        **run.metadata,
        "error_code": category.value.lower(),
        "failure_category": category.value,
    }
    if category is OrchestrationFailureCategory.BUDGET_EXCEEDED:
        metadata["error_message"] = _safe_budget_message(message)
    return metadata


def _safe_budget_message(message: str) -> str:
    text = " ".join(message.strip().split())
    if not text:
        return "orchestration budget exceeded"
    if len(text) <= 300:
        return text
    return text[:285] + "[TRUNCATED]"


def _metadata_list(task: OrchestratedAgentTask, key: str) -> list[str]:
    value = task.metadata.get(key, [])
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []
