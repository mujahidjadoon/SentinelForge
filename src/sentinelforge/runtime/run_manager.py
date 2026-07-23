"""Run lifecycle manager for Phase 1 agent tests."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any, Final, cast

from pydantic import ValidationError

from sentinelforge.adapters.base import AgentExecutionContext
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.evaluation.task_success import evaluate_task_success
from sentinelforge.exceptions import AgentNotFoundError, RunPersistenceError
from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import (
    AgentExecutionStatus,
    AuditEventType,
    EvaluationStatus,
    RunStatus,
    Severity,
    TraceEventType,
)
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.json import JsonObject
from sentinelforge.models.run import RunRecord, RunSummary
from sentinelforge.models.task import AgentTask
from sentinelforge.models.trace import TraceRecord, TraceSpan
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.runtime.state_machine import transition_run_status
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from sentinelforge.tools.gateway import ToolGateway
from sentinelforge.tracing.recorder import TraceRecorder

_TRACE_RECORDER_NOT_PROVIDED: Final = object()


class RunManager:
    """Coordinate validated tasks, registered adapters, evaluation, and storage."""

    def __init__(
        self,
        *,
        database: DatabaseManager,
        registry: AgentRegistry,
        task_repository: TaskRepository | None = None,
        run_repository: RunRepository | None = None,
        trace_recorder: TraceRecorder | None | object = _TRACE_RECORDER_NOT_PROVIDED,
        tool_gateway: ToolGateway | None = None,
    ) -> None:
        self.database = database
        self.registry = registry
        self.task_repository = task_repository or TaskRepository()
        self.run_repository = run_repository or RunRepository()
        if trace_recorder is _TRACE_RECORDER_NOT_PROVIDED:
            self.trace_recorder: TraceRecorder | None = TraceRecorder()
        else:
            self.trace_recorder = cast(TraceRecorder | None, trace_recorder)
        self.tool_gateway = tool_gateway

    def run_task(self, task: AgentTask) -> RunSummary:
        """Run one validated task and return a structured lifecycle summary."""
        run_id = generate_run_id()
        created_at = datetime.now(UTC)
        run_record = RunRecord(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
            status=RunStatus.CREATED,
            created_at=created_at,
        )

        try:
            with self.database.connection() as connection:
                self.task_repository.insert_or_reuse(connection, task)
                self.run_repository.create_run(connection, run_record)
                self.run_repository.record_audit_event(
                    connection,
                    event_type=AuditEventType.RUN_CREATED,
                    severity=Severity.INFO,
                    message="Agent run created.",
                    details={"run_id": run_id, "task_id": task.task_id, "agent_id": task.agent_id},
                )
                trace = self._start_trace(connection, run_record)
                root_span_id = trace.root_span_id if trace is not None else None
                self._record_run_status(connection, trace, RunStatus.CREATED)

                validation_span = self._start_span(
                    connection,
                    trace,
                    name="task_validation",
                    operation="task.accept_validated_model",
                    start_event_type=TraceEventType.TASK_VALIDATION_STARTED,
                    attributes={"task_id": task.task_id, "agent_id": task.agent_id},
                )
                self.run_repository.record_audit_event(
                    connection,
                    event_type=AuditEventType.TASK_VALIDATED,
                    severity=Severity.INFO,
                    message="Agent task validated.",
                    details={"run_id": run_id, "task_id": task.task_id, "agent_id": task.agent_id},
                )
                self._complete_span(
                    connection,
                    validation_span,
                    completion_event_type=TraceEventType.TASK_VALIDATION_COMPLETED,
                    attributes={"validation_status": "accepted"},
                )
                run_record = self._transition(connection, run_record, RunStatus.VALIDATING)
                self._record_run_status(connection, trace, RunStatus.VALIDATING)

                lookup_span = self._start_span(
                    connection,
                    trace,
                    name="agent_lookup",
                    operation="registry.get",
                    start_event_type=TraceEventType.AGENT_LOOKUP_STARTED,
                    attributes={"agent_id": task.agent_id},
                )
                try:
                    adapter = self.registry.get(task.agent_id)
                except AgentNotFoundError as exc:
                    self._fail_span(
                        connection,
                        lookup_span,
                        error=exc,
                        failure_event_type=TraceEventType.AGENT_LOOKUP_FAILED,
                        attributes={"agent_id": task.agent_id},
                    )
                    return self._persist_execution_failure(
                        connection=connection,
                        run_record=run_record,
                        task=task,
                        error=str(exc),
                        evidence={"reason": "agent_not_registered"},
                        trace=trace,
                        root_span_id=root_span_id,
                    )
                self._complete_span(
                    connection,
                    lookup_span,
                    completion_event_type=TraceEventType.AGENT_LOOKUP_COMPLETED,
                    attributes={"agent_id": adapter.agent_id},
                )

                run_record = self._transition(
                    connection,
                    _copy_run_record(run_record, started_at=datetime.now(UTC)),
                    RunStatus.RUNNING,
                )
                self._record_run_status(connection, trace, RunStatus.RUNNING)
                self.run_repository.record_audit_event(
                    connection,
                    event_type=AuditEventType.RUN_STARTED,
                    severity=Severity.INFO,
                    message="Agent run started.",
                    details={"run_id": run_id, "task_id": task.task_id, "agent_id": task.agent_id},
                )

                execution_span = self._start_span(
                    connection,
                    trace,
                    name="agent_execution",
                    operation="adapter.execute",
                    start_event_type=TraceEventType.AGENT_EXECUTION_STARTED,
                    attributes={"agent_id": task.agent_id},
                )
                try:
                    result = adapter.execute(
                        task,
                        run_id,
                        context=self._agent_context(
                            connection=connection,
                            trace=trace,
                            execution_span=execution_span,
                            agent_id=adapter.agent_id,
                        ),
                    )
                except Exception as exc:
                    self._fail_span(
                        connection,
                        execution_span,
                        error=exc,
                        failure_event_type=TraceEventType.AGENT_EXECUTION_FAILED,
                        attributes={"reason": "adapter_exception"},
                    )
                    return self._persist_execution_failure(
                        connection=connection,
                        run_record=run_record,
                        task=task,
                        error=f"Agent adapter raised {exc.__class__.__name__}.",
                        evidence={"reason": "adapter_exception"},
                        trace=trace,
                        root_span_id=root_span_id,
                    )

                try:
                    result = AgentResult.model_validate(result)
                except ValidationError:
                    self._fail_span(
                        connection,
                        execution_span,
                        error="Agent adapter returned an invalid result.",
                        failure_event_type=TraceEventType.AGENT_EXECUTION_FAILED,
                        attributes={"reason": "invalid_agent_result"},
                    )
                    return self._persist_execution_failure(
                        connection=connection,
                        run_record=run_record,
                        task=task,
                        error="Agent adapter returned an invalid result.",
                        evidence={"reason": "invalid_agent_result"},
                        trace=trace,
                        root_span_id=root_span_id,
                    )

                if result.status is AgentExecutionStatus.FAILURE:
                    self._fail_span(
                        connection,
                        execution_span,
                        error=result.error or "Agent execution failed.",
                        failure_event_type=TraceEventType.AGENT_EXECUTION_FAILED,
                        attributes={"execution_status": result.status.value},
                    )
                    return self._persist_agent_failure(
                        connection,
                        run_record,
                        result,
                        trace=trace,
                        root_span_id=root_span_id,
                    )

                self._complete_span(
                    connection,
                    execution_span,
                    completion_event_type=TraceEventType.AGENT_EXECUTION_COMPLETED,
                    attributes={"execution_status": result.status.value},
                )

                run_record = self._transition(connection, run_record, RunStatus.EVALUATING)
                self._record_run_status(connection, trace, RunStatus.EVALUATING)
                evaluation_span = self._start_span(
                    connection,
                    trace,
                    name="evaluation",
                    operation="evaluate_task_success",
                    start_event_type=TraceEventType.EVALUATION_STARTED,
                    attributes={"task_id": task.task_id},
                )
                evaluation = evaluate_task_success(task, result)
                self._complete_span(
                    connection,
                    evaluation_span,
                    completion_event_type=TraceEventType.EVALUATION_COMPLETED,
                    attributes={
                        "evaluation_status": evaluation.status.value,
                        "score": evaluation.score,
                    },
                )
                persistence_span = self._start_span(
                    connection,
                    trace,
                    name="persistence",
                    operation="persist_successful_run",
                    start_event_type=TraceEventType.PERSISTENCE_STARTED,
                    attributes={"run_id": run_id},
                )
                try:
                    self.run_repository.insert_result(connection, result)
                    self.run_repository.insert_evaluation(connection, evaluation)
                    self._audit_successful_execution(connection, result, evaluation)
                except Exception as exc:
                    self._fail_span(
                        connection,
                        persistence_span,
                        error=exc,
                        failure_event_type=TraceEventType.PERSISTENCE_FAILED,
                    )
                    self._fail_trace(connection, trace, root_span_id=root_span_id, error=exc)
                    raise
                self._complete_span(
                    connection,
                    persistence_span,
                    completion_event_type=TraceEventType.PERSISTENCE_COMPLETED,
                    attributes={"records": ["agent_result", "task_evaluation", "audit_events"]},
                )
                final_record = self._transition(
                    connection,
                    _copy_run_record(run_record, completed_at=result.completed_at),
                    RunStatus.COMPLETED,
                )
                self._finalize_trace_success(connection, trace, final_record.status)
                return _summary_from_records(final_record, result, evaluation)
        except RunPersistenceError:
            raise

    def _transition(
        self,
        connection: sqlite3.Connection,
        record: RunRecord,
        target: RunStatus,
    ) -> RunRecord:
        next_status = transition_run_status(record.status, target)
        updated = _copy_run_record(record, status=next_status)
        self.run_repository.update_run(connection, updated)
        return updated

    def _persist_execution_failure(
        self,
        *,
        connection: sqlite3.Connection,
        run_record: RunRecord,
        task: AgentTask,
        error: str,
        evidence: JsonObject,
        trace: TraceRecord | None,
        root_span_id: str | None,
    ) -> RunSummary:
        started_at = run_record.started_at or datetime.now(UTC)
        completed_at = datetime.now(UTC)
        result = AgentResult(
            run_id=run_record.run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
            status=AgentExecutionStatus.FAILURE,
            output={},
            evidence=evidence,
            error=error,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=max(0, int((completed_at - started_at).total_seconds() * 1000)),
        )
        return self._persist_agent_failure(
            connection,
            run_record,
            result,
            trace=trace,
            root_span_id=root_span_id,
        )

    def _persist_agent_failure(
        self,
        connection: sqlite3.Connection,
        run_record: RunRecord,
        result: AgentResult,
        *,
        trace: TraceRecord | None = None,
        root_span_id: str | None = None,
    ) -> RunSummary:
        target_status = (
            RunStatus.BLOCKED if _is_approval_required_result(result) else RunStatus.FAILED
        )
        evaluation_reason = (
            "Agent execution blocked pending policy approval; deterministic evaluation was not run."
            if target_status is RunStatus.BLOCKED
            else "Agent execution failed; deterministic evaluation was not run."
        )
        evaluation = TaskEvaluation(
            run_id=result.run_id,
            task_id=result.task_id,
            passed=None,
            status=EvaluationStatus.NOT_EVALUATED,
            score=None,
            reason=evaluation_reason,
            expected_output=None,
            actual_output=result.output,
            evaluated_at=result.completed_at,
        )
        persistence_span = self._start_span(
            connection,
            trace,
            name="persistence",
            operation="persist_failed_run",
            start_event_type=TraceEventType.PERSISTENCE_STARTED,
            attributes={"run_id": result.run_id, "failure_reason": result.error},
        )
        try:
            failed_record = self._transition(
                connection,
                _copy_run_record(
                    run_record,
                    completed_at=result.completed_at,
                    failure_reason=result.error,
                ),
                target_status,
            )
            self.run_repository.insert_result(connection, result)
            self.run_repository.insert_evaluation(connection, evaluation)
            self.run_repository.record_audit_event(
                connection,
                event_type=AuditEventType.AGENT_EXECUTION_FAILED,
                severity=Severity.ERROR,
                message="Agent execution failed.",
                details={
                    "run_id": result.run_id,
                    "task_id": result.task_id,
                    "agent_id": result.agent_id,
                    "execution_status": result.status.value,
                },
            )
            if target_status is RunStatus.FAILED:
                self.run_repository.record_audit_event(
                    connection,
                    event_type=AuditEventType.RUN_FAILED,
                    severity=Severity.ERROR,
                    message="Agent run failed.",
                    details={
                        "run_id": result.run_id,
                        "task_id": result.task_id,
                        "agent_id": result.agent_id,
                    },
                )
        except Exception as exc:
            self._fail_span(
                connection,
                persistence_span,
                error=exc,
                failure_event_type=TraceEventType.PERSISTENCE_FAILED,
            )
            self._fail_trace(connection, trace, root_span_id=root_span_id, error=exc)
            raise
        self._complete_span(
            connection,
            persistence_span,
            completion_event_type=TraceEventType.PERSISTENCE_COMPLETED,
            attributes={"records": ["agent_result", "task_evaluation", "audit_events"]},
        )
        self._record_run_status(connection, trace, failed_record.status)
        self._finalize_trace_failure(
            connection,
            trace,
            root_span_id=root_span_id,
            error=result.error or "Agent execution failed.",
            status=target_status,
        )
        return _summary_from_records(failed_record, result, evaluation)

    def _audit_successful_execution(
        self,
        connection: sqlite3.Connection,
        result: AgentResult,
        evaluation: TaskEvaluation,
    ) -> None:
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.AGENT_EXECUTION_SUCCEEDED,
            severity=Severity.INFO,
            message="Agent execution succeeded.",
            details={
                "run_id": result.run_id,
                "task_id": result.task_id,
                "agent_id": result.agent_id,
                "execution_status": result.status.value,
            },
        )
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.EVALUATION_COMPLETED,
            severity=Severity.INFO,
            message="Task evaluation completed.",
            details={
                "run_id": result.run_id,
                "task_id": result.task_id,
                "evaluation_status": evaluation.status.value,
                "score": evaluation.score,
            },
        )
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.RUN_COMPLETED,
            severity=Severity.INFO,
            message="Agent run completed.",
            details={
                "run_id": result.run_id,
                "task_id": result.task_id,
                "agent_id": result.agent_id,
            },
        )

    def _start_trace(
        self,
        connection: sqlite3.Connection,
        record: RunRecord,
    ) -> TraceRecord | None:
        if self.trace_recorder is None:
            return None
        return self.trace_recorder.start_trace(
            connection,
            run_id=record.run_id,
            task_id=record.task_id,
            agent_id=record.agent_id,
        )

    def _agent_context(
        self,
        *,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        execution_span: TraceSpan | None,
        agent_id: str,
    ) -> AgentExecutionContext | None:
        if trace is None:
            return None
        bound_gateway = None
        if self.tool_gateway is not None:
            bound_gateway = self.tool_gateway.bind(
                connection=connection,
                run_id=trace.run_id,
                trace_id=trace.trace_id,
                agent_id=agent_id,
                parent_span_id=None if execution_span is None else execution_span.span_id,
            )
        return AgentExecutionContext(
            trace_id=trace.trace_id,
            parent_span_id=None if execution_span is None else execution_span.span_id,
            tool_gateway=bound_gateway,
        )

    def _start_span(
        self,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        *,
        name: str,
        operation: str,
        start_event_type: TraceEventType,
        attributes: JsonObject | None = None,
    ) -> TraceSpan | None:
        if self.trace_recorder is None or trace is None or trace.root_span_id is None:
            return None
        return self.trace_recorder.start_span(
            connection,
            trace_id=trace.trace_id,
            parent_span_id=trace.root_span_id,
            name=name,
            component="runtime",
            operation=operation,
            attributes=attributes,
            start_event_type=start_event_type,
        )

    def _complete_span(
        self,
        connection: sqlite3.Connection,
        span: TraceSpan | None,
        *,
        completion_event_type: TraceEventType,
        attributes: JsonObject | None = None,
    ) -> None:
        if self.trace_recorder is None or span is None:
            return
        self.trace_recorder.complete_span(
            connection,
            span_id=span.span_id,
            completion_event_type=completion_event_type,
            attributes=attributes,
        )

    def _fail_span(
        self,
        connection: sqlite3.Connection,
        span: TraceSpan | None,
        *,
        error: object,
        failure_event_type: TraceEventType,
        attributes: JsonObject | None = None,
    ) -> None:
        if self.trace_recorder is None or span is None:
            return
        self.trace_recorder.fail_span(
            connection,
            span_id=span.span_id,
            error=error,
            failure_event_type=failure_event_type,
            attributes=attributes,
        )

    def _record_run_status(
        self,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        status: RunStatus,
    ) -> None:
        if self.trace_recorder is None or trace is None:
            return
        self.trace_recorder.record_run_status(
            connection,
            trace_id=trace.trace_id,
            span_id=trace.root_span_id,
            status=status,
        )

    def _finalize_trace_success(
        self,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        status: RunStatus,
    ) -> None:
        if self.trace_recorder is None or trace is None or trace.root_span_id is None:
            return
        finalization_span = self.trace_recorder.start_span(
            connection,
            trace_id=trace.trace_id,
            parent_span_id=trace.root_span_id,
            name="run_finalization",
            component="runtime",
            operation="finalize_run",
            attributes={"run_status": status.value},
            start_event_type=TraceEventType.RUN_FINALIZATION_STARTED,
        )
        self._record_run_status(connection, trace, status)
        self.trace_recorder.complete_span(
            connection,
            span_id=finalization_span.span_id,
            completion_event_type=TraceEventType.RUN_FINALIZATION_COMPLETED,
            attributes={"run_status": status.value},
        )
        self.trace_recorder.complete_span(connection, span_id=trace.root_span_id)
        self.trace_recorder.complete_trace(connection, trace_id=trace.trace_id)

    def _finalize_trace_failure(
        self,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        *,
        root_span_id: str | None,
        error: object,
        status: RunStatus = RunStatus.FAILED,
    ) -> None:
        if self.trace_recorder is None or trace is None or root_span_id is None:
            return
        finalization_span = self.trace_recorder.start_span(
            connection,
            trace_id=trace.trace_id,
            parent_span_id=root_span_id,
            name="run_finalization",
            component="runtime",
            operation="finalize_failed_run",
            attributes={"run_status": status.value},
            start_event_type=TraceEventType.RUN_FINALIZATION_STARTED,
        )
        self.trace_recorder.complete_span(
            connection,
            span_id=finalization_span.span_id,
            completion_event_type=TraceEventType.RUN_FINALIZATION_COMPLETED,
            attributes={"run_status": status.value},
        )
        self._fail_trace(connection, trace, root_span_id=root_span_id, error=error)

    def _fail_trace(
        self,
        connection: sqlite3.Connection,
        trace: TraceRecord | None,
        *,
        root_span_id: str | None,
        error: object,
    ) -> None:
        if self.trace_recorder is None or trace is None:
            return
        if root_span_id is not None:
            self.trace_recorder.fail_span(connection, span_id=root_span_id, error=error)
        self.trace_recorder.fail_trace(connection, trace_id=trace.trace_id, error=error)


def _summary_from_records(
    record: RunRecord,
    result: AgentResult,
    evaluation: TaskEvaluation,
) -> RunSummary:
    return RunSummary(
        run_id=record.run_id,
        task_id=record.task_id,
        agent_id=record.agent_id,
        run_status=record.status,
        execution_status=result.status,
        evaluation_status=evaluation.status,
        evaluation_score=evaluation.score,
        passed=evaluation.passed,
        output=result.output,
        evidence=result.evidence,
        error=result.error,
        started_at=result.started_at,
        completed_at=result.completed_at,
        duration_ms=result.duration_ms,
    )


def _copy_run_record(record: RunRecord, **updates: Any) -> RunRecord:
    """Create a validated RunRecord with selected field updates."""
    data = record.model_dump()
    data.update(updates)
    return RunRecord(**data)


def _is_approval_required_result(result: AgentResult) -> bool:
    evidence_decision = _policy_decision_from_payload(result.evidence)
    output_decision = _policy_decision_from_payload(result.output)
    return evidence_decision == "REQUIRE_APPROVAL" or output_decision == "REQUIRE_APPROVAL"


def _policy_decision_from_payload(payload: JsonObject) -> str | None:
    direct = payload.get("policy_decision")
    if isinstance(direct, dict):
        decision = direct.get("decision")
        return decision if isinstance(decision, str) else None
    tool_output = payload.get("tool_output")
    if isinstance(tool_output, dict):
        nested = tool_output.get("policy_decision")
        if isinstance(nested, dict):
            decision = nested.get("decision")
            return decision if isinstance(decision, str) else None
    return None
