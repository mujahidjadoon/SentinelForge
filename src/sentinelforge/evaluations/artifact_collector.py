"""Read-only run artifact collection for Phase 6 assertions."""

from __future__ import annotations

import json
import sqlite3
from typing import cast

from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalRequest,
)
from sentinelforge.evaluations.models import AuditRecord, RunEvaluationContext
from sentinelforge.exceptions import (
    ApprovalDecisionNotFoundError,
    ApprovalExecutionNotFoundError,
    EvaluationArtifactCollectionError,
    RunNotFoundError,
    SentinelForgeError,
    TraceNotFoundError,
)
from sentinelforge.models.enums import EvaluationStatus
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.json import JsonObject, ensure_json_compatible
from sentinelforge.storage.repositories.approval_repository import ApprovalRepository
from sentinelforge.storage.repositories.evidence_repository import EvidenceRepository
from sentinelforge.storage.repositories.policy_repository import PolicyRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.storage.repositories.trace_repository import TraceRepository


class RunArtifactCollector:
    """Collect persisted run artifacts without mutating the evaluated run."""

    def __init__(
        self,
        *,
        run_repository: RunRepository | None = None,
        tool_repository: ToolRepository | None = None,
        evidence_repository: EvidenceRepository | None = None,
        policy_repository: PolicyRepository | None = None,
        approval_repository: ApprovalRepository | None = None,
        trace_repository: TraceRepository | None = None,
    ) -> None:
        self.run_repository = run_repository or RunRepository()
        self.tool_repository = tool_repository or ToolRepository()
        self.evidence_repository = evidence_repository or EvidenceRepository()
        self.policy_repository = policy_repository or PolicyRepository()
        self.approval_repository = approval_repository or ApprovalRepository()
        self.trace_repository = trace_repository or TraceRepository()

    def collect(self, connection: sqlite3.Connection, run_id: str) -> RunEvaluationContext:
        """Return a typed artifact bundle for one persisted run."""
        try:
            run_summary = self.run_repository.get_run_summary(connection, run_id)
            task_evaluation = self._get_task_evaluation(connection, run_id)
            tool_calls = self.tool_repository.list_tool_calls_for_run(
                connection,
                run_id,
                limit=10_000,
            )
            evidence = self.evidence_repository.list_evidence_for_run(
                connection,
                run_id,
                limit=10_000,
            )
            policy_decisions = self.policy_repository.list_policy_decisions_for_run(
                connection,
                run_id,
                limit=10_000,
            )
            approval_requests = self._list_approval_requests(connection, run_id)
            approval_decisions = self._list_approval_decisions(connection, approval_requests)
            approval_executions = self._list_approval_executions(connection, approval_requests)
            trace = None
            trace_spans = []
            trace_events = []
            try:
                trace_record = self.trace_repository.get_trace_by_run_id(connection, run_id)
                timeline = self.trace_repository.get_timeline(connection, trace_record.trace_id)
                trace = timeline.trace
                trace_spans = timeline.spans
                trace_events = timeline.events
            except TraceNotFoundError:
                trace = None
            audit_events = self._list_audit_events(connection, run_id)
        except RunNotFoundError:
            raise
        except SentinelForgeError:
            raise
        except (json.JSONDecodeError, sqlite3.Error, ValueError, TypeError) as exc:
            msg = f"Could not collect artifacts for run: {run_id}"
            raise EvaluationArtifactCollectionError(msg) from exc
        return RunEvaluationContext(
            run_summary=run_summary,
            task_evaluation=task_evaluation,
            tool_calls=tool_calls,
            evidence=evidence,
            policy_decisions=policy_decisions,
            approval_requests=approval_requests,
            approval_decisions=approval_decisions,
            approval_executions=approval_executions,
            trace=trace,
            trace_spans=trace_spans,
            trace_events=trace_events,
            audit_events=audit_events,
        )

    def _get_task_evaluation(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> TaskEvaluation | None:
        row = connection.execute(
            """
            SELECT run_id, task_id, passed, status, score, reason, expected_output_json,
                   actual_output_json, evaluated_at
            FROM task_evaluations
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return TaskEvaluation(
            run_id=row["run_id"],
            task_id=row["task_id"],
            passed=None if row["passed"] is None else bool(row["passed"]),
            status=EvaluationStatus(row["status"]),
            score=row["score"],
            reason=row["reason"],
            expected_output=None
            if row["expected_output_json"] is None
            else _json_object(row["expected_output_json"]),
            actual_output=_json_object(row["actual_output_json"]),
            evaluated_at=row["evaluated_at"],
        )

    def _list_approval_requests(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> list[ApprovalRequest]:
        rows = connection.execute(
            """
            SELECT approval_request_id
            FROM approval_requests
            WHERE original_run_id = ?
            UNION
            SELECT approval_request_id
            FROM approval_executions
            WHERE resumed_run_id = ?
            ORDER BY approval_request_id
            """,
            (run_id, run_id),
        ).fetchall()
        return [
            self.approval_repository.get_request(connection, row["approval_request_id"])
            for row in rows
        ]

    def _list_approval_decisions(
        self,
        connection: sqlite3.Connection,
        requests: list[ApprovalRequest],
    ) -> list[ApprovalDecision]:
        decisions: list[ApprovalDecision] = []
        for request in requests:
            try:
                decisions.append(
                    self.approval_repository.get_decision_for_request(
                        connection,
                        request.approval_request_id,
                    )
                )
            except ApprovalDecisionNotFoundError:
                continue
        return sorted(decisions, key=lambda item: item.approval_decision_id)

    def _list_approval_executions(
        self,
        connection: sqlite3.Connection,
        requests: list[ApprovalRequest],
    ) -> list[ApprovalExecutionRecord]:
        executions: list[ApprovalExecutionRecord] = []
        for request in requests:
            try:
                executions.append(
                    self.approval_repository.get_execution_for_request(
                        connection,
                        request.approval_request_id,
                    )
                )
            except ApprovalExecutionNotFoundError:
                continue
        return sorted(executions, key=lambda item: item.approval_execution_id)

    def _list_audit_events(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> list[AuditRecord]:
        rows = connection.execute(
            """
            SELECT id, event_type, severity, message, details_json, created_at
            FROM audit_events
            ORDER BY id
            """
        ).fetchall()
        records: list[AuditRecord] = []
        for row in rows:
            details = _json_object(row["details_json"])
            if details.get("run_id") == run_id:
                records.append(
                    AuditRecord(
                        audit_event_id=row["id"],
                        event_type=row["event_type"],
                        severity=row["severity"],
                        message=row["message"],
                        details=details,
                        created_at=row["created_at"],
                    )
                )
        return records


def _json_object(value: str) -> JsonObject:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        msg = "Persisted artifact JSON must be an object"
        raise EvaluationArtifactCollectionError(msg)
    ensure_json_compatible(decoded, field_name="artifact JSON")
    return cast(JsonObject, decoded)
