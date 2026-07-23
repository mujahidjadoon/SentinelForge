"""Controlled approval resume coordinator."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from sentinelforge.approvals.identifiers import generate_approval_execution_id
from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalRequest,
    ApprovalResumeRequest,
    ApprovalResumeResult,
    ApprovedExecutionContext,
)
from sentinelforge.approvals.service import ApprovalService, validate_reviewer_id
from sentinelforge.exceptions import (
    ApprovalAlreadyConsumedError,
    ApprovalCancelledError,
    ApprovalExecutionNotFoundError,
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalInvalidStateError,
    ApprovalRejectedError,
    ApprovalReplayError,
    PolicyDecisionNotFoundError,
    ToolExecutionError,
)
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    ApprovalDecisionType,
    ApprovalExecutionStatus,
    ApprovalStatus,
    AuditEventType,
    PolicyDecisionType,
    RunStatus,
    Severity,
    ToolExecutionStatus,
    TraceEventType,
)
from sentinelforge.models.run import RunRecord
from sentinelforge.models.task import AgentTask
from sentinelforge.policies.models import PolicyDecision
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.approval_repository import ApprovalRepository
from sentinelforge.storage.repositories.policy_repository import PolicyRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from sentinelforge.tools.gateway import ToolGateway
from sentinelforge.tools.identifiers import generate_tool_call_id
from sentinelforge.tools.models import ToolCallRequest, ToolCallResult
from sentinelforge.tracing.recorder import TraceRecorder


@dataclass(frozen=True)
class ApprovalResumeCoordinator:
    """Resume approved requests by creating a new run and using the Tool Gateway."""

    database: DatabaseManager
    approval_service: ApprovalService
    tool_gateway: ToolGateway
    trace_recorder: TraceRecorder
    approval_repository: ApprovalRepository = field(default_factory=ApprovalRepository)
    run_repository: RunRepository = field(default_factory=RunRepository)
    task_repository: TaskRepository = field(default_factory=TaskRepository)
    policy_repository: PolicyRepository = field(default_factory=PolicyRepository)

    def resume(self, request: ApprovalResumeRequest) -> ApprovalResumeResult:
        """Execute the immutable approved tool request once through the gateway."""
        operator_id = validate_reviewer_id(request.reviewer_or_operator_id)
        with self.database.connection() as connection:
            approval = self._load_approved_request(connection, request.approval_request_id)
            decision = self._load_approved_decision(connection, approval.approval_request_id)
            self._block_replay_if_present(connection, approval.approval_request_id)
            self.approval_service.validate_request_fingerprint(approval)

            tool = self.tool_gateway.registry.get(approval.tool_name)
            if tool.definition.version != approval.tool_version:
                self._audit_integrity_failure(
                    connection,
                    approval_id=approval.approval_request_id,
                    original_run_id=approval.original_run_id,
                    tool_name=approval.tool_name,
                    reason="tool version changed",
                )
                msg = "Approved tool version no longer matches registered tool version"
                raise ApprovalIntegrityError(msg)
            if tool.definition.risk_level is not approval.risk_level:
                self._audit_integrity_failure(
                    connection,
                    approval_id=approval.approval_request_id,
                    original_run_id=approval.original_run_id,
                    tool_name=approval.tool_name,
                    reason="tool risk level changed",
                )
                msg = "Approved tool risk level no longer matches registered tool risk"
                raise ApprovalIntegrityError(msg)
            try:
                tool.argument_model.model_validate(approval.sanitized_arguments)
            except Exception as exc:
                self._audit_integrity_failure(
                    connection,
                    approval_id=approval.approval_request_id,
                    original_run_id=approval.original_run_id,
                    tool_name=approval.tool_name,
                    reason="stored arguments no longer validate",
                )
                msg = "Stored approval arguments no longer validate"
                raise ApprovalIntegrityError(msg) from exc

            execution_context = ApprovedExecutionContext(
                approval_request_id=approval.approval_request_id,
                approval_decision_id=decision.approval_decision_id,
                request_fingerprint=approval.request_fingerprint,
                original_policy_decision_id=approval.policy_decision_id,
                original_decision=PolicyDecisionType.REQUIRE_APPROVAL,
                operator_id=operator_id,
            )
            resume_state = self._create_resumed_run(
                connection,
                approval=approval,
                operator_id=operator_id,
            )
            self._record_resume_started(connection, approval, resume_state, operator_id)
            self._record_integrity_span(connection, resume_state)
            self.approval_repository.begin_execution(
                connection,
                ApprovalExecutionRecord(
                    approval_execution_id=generate_approval_execution_id(),
                    approval_request_id=approval.approval_request_id,
                    approval_decision_id=decision.approval_decision_id,
                    original_run_id=approval.original_run_id,
                    resumed_run_id=resume_state.run_id,
                    original_tool_call_id=approval.original_tool_call_id,
                    resumed_tool_call_id=resume_state.tool_call_id,
                    resumed_trace_id=resume_state.trace_id,
                    status=ApprovalExecutionStatus.EXECUTING,
                    started_at=resume_state.started_at,
                    created_at=resume_state.started_at,
                )
            )
            self.trace_recorder.record_event(
                connection,
                trace_id=resume_state.trace_id,
                span_id=resume_state.resume_span_id,
                event_type=TraceEventType.APPROVAL_POLICY_REEVALUATION_STARTED,
                severity=Severity.INFO,
                component="approval_service",
                message="Approval policy re-evaluation started.",
                attributes={"approval_request_id": approval.approval_request_id},
            )
            self.trace_recorder.record_event(
                connection,
                trace_id=resume_state.trace_id,
                span_id=resume_state.resume_span_id,
                event_type=TraceEventType.APPROVAL_EXECUTION_STARTED,
                severity=Severity.INFO,
                component="approval_service",
                message="Approval execution started.",
                attributes={"approval_request_id": approval.approval_request_id},
            )
            tool_request = ToolCallRequest(
                tool_call_id=resume_state.tool_call_id,
                run_id=resume_state.run_id,
                trace_id=resume_state.trace_id,
                agent_id=approval.agent_id,
                tool_name=approval.tool_name,
                arguments=approval.sanitized_arguments,
                requested_at=utc_now(),
            )
            result = self.tool_gateway.bind(
                connection=connection,
                run_id=resume_state.run_id,
                trace_id=resume_state.trace_id,
                agent_id=approval.agent_id,
                parent_span_id=resume_state.resume_span_id,
            ).execute_approved(tool_request, execution_context)
            current_decision = self._current_policy_decision(connection, result.tool_call_id)
            return self._finalize_resume(
                connection,
                approval_id=approval.approval_request_id,
                original_run_id=approval.original_run_id,
                original_tool_call_id=approval.original_tool_call_id,
                state=resume_state,
                result=result,
                current_decision=current_decision,
            )

    def _load_approved_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalRequest:
        approval = self.approval_service.get_request(connection, approval_request_id)
        if approval.status is ApprovalStatus.APPROVED:
            return approval
        if approval.status is ApprovalStatus.REJECTED:
            msg = f"approval request rejected: {approval_request_id}"
            raise ApprovalRejectedError(msg)
        if approval.status is ApprovalStatus.CANCELLED:
            msg = f"approval request cancelled: {approval_request_id}"
            raise ApprovalCancelledError(msg)
        if approval.status is ApprovalStatus.EXPIRED:
            msg = f"approval request expired: {approval_request_id}"
            raise ApprovalExpiredError(msg)
        if approval.status in {ApprovalStatus.CONSUMED, ApprovalStatus.EXECUTION_FAILED}:
            msg = f"approval request already consumed: {approval_request_id}"
            raise ApprovalAlreadyConsumedError(msg)
        msg = f"approval request must be APPROVED, got {approval.status.value}"
        raise ApprovalInvalidStateError(msg)

    def _load_approved_decision(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalDecision:
        decision = self.approval_repository.get_decision_for_request(
            connection,
            approval_request_id,
        )
        if decision.decision is not ApprovalDecisionType.APPROVE:
            msg = f"approval request was not approved: {approval_request_id}"
            raise ApprovalInvalidStateError(msg)
        return decision

    def _block_replay_if_present(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> None:
        try:
            self.approval_repository.get_execution_for_request(connection, approval_request_id)
        except ApprovalExecutionNotFoundError:
            return
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.APPROVAL_REPLAY_ATTEMPT_BLOCKED,
            severity=Severity.ERROR,
            message="Approval replay attempt blocked.",
            details={"approval_request_id": approval_request_id},
        )
        msg = f"approval execution already exists: {approval_request_id}"
        raise ApprovalReplayError(msg)

    def _create_resumed_run(
        self,
        connection: sqlite3.Connection,
        *,
        approval: ApprovalRequest,
        operator_id: str,
    ) -> _ResumeState:
        now = utc_now()
        run_id = generate_run_id()
        tool_call_id = generate_tool_call_id()
        task = AgentTask(
            task_id=f"approvaltask-{tool_call_id.removeprefix('toolcall-')}",
            name="Approved tool resume",
            description="Controlled execution of a previously approved tool request.",
            agent_id=approval.agent_id,
            input={
                "approval_request_id": approval.approval_request_id,
                "original_run_id": approval.original_run_id,
                "tool_name": approval.tool_name,
                "arguments": approval.sanitized_arguments,
            },
            expected_output=None,
            metadata={
                "source": "cli.approvals.resume",
                "operator_id": operator_id,
                "original_tool_call_id": approval.original_tool_call_id,
            },
            created_at=now,
        )
        self.task_repository.insert_or_reuse(connection, task)
        self.run_repository.create_run(
            connection,
            RunRecord(
                run_id=run_id,
                task_id=task.task_id,
                agent_id=approval.agent_id,
                status=RunStatus.RUNNING,
                created_at=now,
                started_at=now,
            ),
        )
        trace = self.trace_recorder.start_trace(
            connection,
            run_id=run_id,
            task_id=task.task_id,
            agent_id=approval.agent_id,
        )
        self.trace_recorder.record_run_status(
            connection,
            trace_id=trace.trace_id,
            span_id=trace.root_span_id,
            status=RunStatus.RUNNING,
        )
        if trace.root_span_id is None:
            msg = "Trace root span was not created"
            raise ToolExecutionError(msg)
        resume_span = self.trace_recorder.start_span(
            connection,
            trace_id=trace.trace_id,
            parent_span_id=trace.root_span_id,
            name="approval_resume",
            component="approval_service",
            operation="approval.resume",
            attributes={
                "approval_request_id": approval.approval_request_id,
                "original_run_id": approval.original_run_id,
                "original_tool_call_id": approval.original_tool_call_id,
            },
            start_event_type=TraceEventType.APPROVAL_RESUME_STARTED,
        )
        return _ResumeState(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=approval.agent_id,
            trace_id=trace.trace_id,
            root_span_id=trace.root_span_id,
            resume_span_id=resume_span.span_id,
            tool_call_id=tool_call_id,
            started_at=now,
        )

    def _record_resume_started(
        self,
        connection: sqlite3.Connection,
        approval: ApprovalRequest,
        state: _ResumeState,
        operator_id: str,
    ) -> None:
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.APPROVAL_RESUME_STARTED,
            severity=Severity.INFO,
            message="Approval resume started.",
            details={
                "approval_request_id": approval.approval_request_id,
                "original_run_id": approval.original_run_id,
                "resumed_run_id": state.run_id,
                "tool_call_id": approval.original_tool_call_id,
                "tool_name": approval.tool_name,
                "reviewer_id": operator_id,
            },
        )

    def _record_integrity_span(
        self,
        connection: sqlite3.Connection,
        state: _ResumeState,
    ) -> None:
        integrity_span = self.trace_recorder.start_span(
            connection,
            trace_id=state.trace_id,
            parent_span_id=state.resume_span_id,
            name="approval_integrity_validation",
            component="approval_service",
            operation="approval.validate_integrity",
            start_event_type=TraceEventType.APPROVAL_INTEGRITY_VALIDATION_STARTED,
        )
        self.trace_recorder.complete_span(
            connection,
            span_id=integrity_span.span_id,
            completion_event_type=TraceEventType.APPROVAL_INTEGRITY_VALIDATION_COMPLETED,
            attributes={"integrity": "PASS"},
        )

    def _finalize_resume(
        self,
        connection: sqlite3.Connection,
        *,
        approval_id: str,
        original_run_id: str,
        original_tool_call_id: str,
        state: _ResumeState,
        result: ToolCallResult,
        current_decision: PolicyDecision | None,
    ) -> ApprovalResumeResult:
        completed_at = utc_now()
        current_decision_id = (
            None if current_decision is None else current_decision.policy_decision_id
        )
        current_policy = None if current_decision is None else current_decision.decision
        if result.status is ToolExecutionStatus.SUCCESS:
            execution = self.approval_repository.complete_execution(
                connection,
                approval_id,
                resumed_run_id=state.run_id,
                resumed_tool_call_id=result.tool_call_id,
                resumed_trace_id=result.trace_id,
                current_policy_decision_id=current_decision_id,
                completed_at=completed_at,
                duration_ms=_duration_ms(state.started_at, completed_at),
            )
            self.trace_recorder.record_event(
                connection,
                trace_id=state.trace_id,
                span_id=state.resume_span_id,
                event_type=TraceEventType.APPROVAL_CONSUMED,
                severity=Severity.INFO,
                component="approval_service",
                message="Approval consumed by successful execution.",
                attributes={"approval_request_id": approval_id},
            )
            self._finalize_run_trace(
                connection,
                state,
                status=RunStatus.COMPLETED,
                error=None,
                trace_event=TraceEventType.APPROVAL_EXECUTION_COMPLETED,
            )
            self.run_repository.record_audit_event(
                connection,
                event_type=AuditEventType.APPROVAL_EXECUTION_SUCCEEDED,
                severity=Severity.INFO,
                message="Approved execution succeeded.",
                details={
                    "approval_request_id": approval_id,
                    "original_run_id": original_run_id,
                    "resumed_run_id": state.run_id,
                    "tool_call_id": result.tool_call_id,
                    "tool_name": result.tool_name,
                    "status": execution.status.value,
                },
            )
        elif result.status is ToolExecutionStatus.BLOCKED:
            execution = self.approval_repository.block_execution(
                connection,
                approval_id,
                resumed_run_id=state.run_id,
                resumed_tool_call_id=result.tool_call_id,
                resumed_trace_id=result.trace_id,
                current_policy_decision_id=current_decision_id,
                completed_at=completed_at,
                duration_ms=_duration_ms(state.started_at, completed_at),
                error=result.error or "Approved execution blocked.",
            )
            self._finalize_run_trace(
                connection,
                state,
                status=RunStatus.FAILED,
                error=result.error or "Approved execution blocked.",
                trace_event=TraceEventType.APPROVAL_EXECUTION_BLOCKED,
            )
            self.run_repository.record_audit_event(
                connection,
                event_type=AuditEventType.APPROVAL_EXECUTION_BLOCKED,
                severity=Severity.ERROR,
                message="Approved execution blocked.",
                details={
                    "approval_request_id": approval_id,
                    "original_run_id": original_run_id,
                    "resumed_run_id": state.run_id,
                    "tool_call_id": result.tool_call_id,
                    "tool_name": result.tool_name,
                    "status": execution.status.value,
                },
            )
        else:
            execution = self.approval_repository.fail_execution(
                connection,
                approval_id,
                resumed_run_id=state.run_id,
                resumed_tool_call_id=result.tool_call_id,
                resumed_trace_id=result.trace_id,
                current_policy_decision_id=current_decision_id,
                completed_at=completed_at,
                duration_ms=_duration_ms(state.started_at, completed_at),
                error=result.error or "Approved execution failed.",
            )
            self._finalize_run_trace(
                connection,
                state,
                status=RunStatus.FAILED,
                error=result.error or "Approved execution failed.",
                trace_event=TraceEventType.APPROVAL_EXECUTION_FAILED,
            )
            self.run_repository.record_audit_event(
                connection,
                event_type=AuditEventType.APPROVAL_EXECUTION_FAILED,
                severity=Severity.ERROR,
                message="Approved execution failed.",
                details={
                    "approval_request_id": approval_id,
                    "original_run_id": original_run_id,
                    "resumed_run_id": state.run_id,
                    "tool_call_id": result.tool_call_id,
                    "tool_name": result.tool_name,
                    "status": execution.status.value,
                },
            )
        updated = self.approval_repository.get_request(connection, approval_id)
        return ApprovalResumeResult(
            approval_request_id=approval_id,
            approval_status=updated.status,
            execution_status=execution.status,
            original_run_id=original_run_id,
            resumed_run_id=state.run_id,
            original_tool_call_id=original_tool_call_id,
            resumed_tool_call_id=result.tool_call_id,
            resumed_trace_id=result.trace_id,
            current_policy_decision_id=current_decision_id,
            current_policy_decision=current_policy,
            tool_status=result.status.value,
            tool_output=result.output,
            tool_evidence=result.evidence,
            error=result.error,
        )

    def _finalize_run_trace(
        self,
        connection: sqlite3.Connection,
        state: _ResumeState,
        *,
        status: RunStatus,
        error: str | None,
        trace_event: TraceEventType,
    ) -> None:
        completed_at = utc_now()
        self.run_repository.update_run(
            connection,
            RunRecord(
                run_id=state.run_id,
                task_id=state.task_id,
                agent_id=state.agent_id,
                status=status,
                created_at=state.started_at,
                started_at=state.started_at,
                completed_at=completed_at,
                failure_reason=error if status is RunStatus.FAILED else None,
            ),
        )
        self.trace_recorder.record_run_status(
            connection,
            trace_id=state.trace_id,
            span_id=state.root_span_id,
            status=status,
        )
        if status is RunStatus.COMPLETED:
            self.trace_recorder.complete_span(
                connection,
                span_id=state.resume_span_id,
                completion_event_type=trace_event,
            )
            self.trace_recorder.complete_span(connection, span_id=state.root_span_id)
            self.trace_recorder.complete_trace(connection, trace_id=state.trace_id)
            return
        self.trace_recorder.fail_span(
            connection,
            span_id=state.resume_span_id,
            error=error or "Approved execution failed.",
            failure_event_type=trace_event,
        )
        self.trace_recorder.fail_span(
            connection,
            span_id=state.root_span_id,
            error=error or "Approved execution failed.",
        )
        self.trace_recorder.fail_trace(
            connection,
            trace_id=state.trace_id,
            error=error or "Approved execution failed.",
        )

    def _current_policy_decision(
        self,
        connection: sqlite3.Connection,
        tool_call_id: str,
    ) -> PolicyDecision | None:
        try:
            return self.policy_repository.get_policy_decision_for_tool_call(
                connection,
                tool_call_id,
            )
        except PolicyDecisionNotFoundError:
            return None

    def _audit_integrity_failure(
        self,
        connection: sqlite3.Connection,
        *,
        approval_id: str,
        original_run_id: str,
        tool_name: str,
        reason: str,
    ) -> None:
        self.run_repository.record_audit_event(
            connection,
            event_type=AuditEventType.APPROVAL_INTEGRITY_FAILURE,
            severity=Severity.ERROR,
            message="Approval integrity validation failed.",
            details={
                "approval_request_id": approval_id,
                "original_run_id": original_run_id,
                "tool_name": tool_name,
                "reason": reason,
            },
        )


@dataclass(frozen=True)
class _ResumeState:
    run_id: str
    task_id: str
    agent_id: str
    trace_id: str
    root_span_id: str
    resume_span_id: str
    tool_call_id: str
    started_at: datetime


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
