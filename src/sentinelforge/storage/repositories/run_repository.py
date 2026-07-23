"""Run/result/evaluation persistence and retrieval."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

from sentinelforge.exceptions import RunNotFoundError, RunPersistenceError
from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import (
    AgentExecutionStatus,
    AuditEventType,
    EvaluationStatus,
    RunStatus,
    Severity,
)
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.json import JsonObject, json_dumps_canonical
from sentinelforge.models.run import RunRecord, RunSummary
from sentinelforge.storage.database import utc_iso_now


class RunRepository:
    """Persist run lifecycle, result, evaluation, and safe audit records."""

    def create_run(self, connection: sqlite3.Connection, record: RunRecord) -> None:
        """Insert an initial run record."""
        try:
            connection.execute(
                """
                INSERT INTO agent_runs (
                    run_id, task_id, agent_id, status, created_at,
                    started_at, completed_at, failure_reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _run_record_values(record),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create run record: {record.run_id}"
            raise RunPersistenceError(msg) from exc

    def update_run(self, connection: sqlite3.Connection, record: RunRecord) -> None:
        """Update lifecycle state for an existing run."""
        try:
            connection.execute(
                """
                UPDATE agent_runs
                SET status = ?, started_at = ?, completed_at = ?, failure_reason = ?
                WHERE run_id = ?
                """,
                (
                    record.status.value,
                    _datetime_text(record.started_at),
                    _datetime_text(record.completed_at),
                    record.failure_reason,
                    record.run_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update run record: {record.run_id}"
            raise RunPersistenceError(msg) from exc

    def insert_result(self, connection: sqlite3.Connection, result: AgentResult) -> None:
        """Insert the one allowed result for a run."""
        try:
            connection.execute(
                """
                INSERT INTO agent_results (
                    run_id, task_id, agent_id, status, output_json,
                    evidence_json, error, started_at, completed_at, duration_ms
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.run_id,
                    result.task_id,
                    result.agent_id,
                    result.status.value,
                    json_dumps_canonical(result.output),
                    json_dumps_canonical(result.evidence),
                    result.error,
                    _datetime_text(result.started_at),
                    _datetime_text(result.completed_at),
                    result.duration_ms,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist agent result for run: {result.run_id}"
            raise RunPersistenceError(msg) from exc

    def insert_evaluation(
        self,
        connection: sqlite3.Connection,
        evaluation: TaskEvaluation,
    ) -> None:
        """Insert the one allowed evaluation for a run."""
        try:
            connection.execute(
                """
                INSERT INTO task_evaluations (
                    run_id, task_id, passed, status, score, reason,
                    expected_output_json, actual_output_json, evaluated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evaluation.run_id,
                    evaluation.task_id,
                    _bool_to_int(evaluation.passed),
                    evaluation.status.value,
                    evaluation.score,
                    evaluation.reason,
                    None
                    if evaluation.expected_output is None
                    else json_dumps_canonical(evaluation.expected_output),
                    json_dumps_canonical(evaluation.actual_output),
                    _datetime_text(evaluation.evaluated_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist task evaluation for run: {evaluation.run_id}"
            raise RunPersistenceError(msg) from exc

    def record_audit_event(
        self,
        connection: sqlite3.Connection,
        *,
        event_type: AuditEventType,
        severity: Severity,
        message: str,
        details: Mapping[str, Any],
    ) -> None:
        """Record a concise audit event without storing full untrusted payloads."""
        try:
            connection.execute(
                """
                INSERT INTO audit_events (event_type, severity, message, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event_type.value,
                    severity.value,
                    message,
                    json.dumps(details, sort_keys=True, separators=(",", ":")),
                    utc_iso_now(),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist audit event for run: {details.get('run_id', '<unknown>')}"
            raise RunPersistenceError(msg) from exc

    def list_recent_runs(self, connection: sqlite3.Connection, *, limit: int) -> list[sqlite3.Row]:
        """Return recent run rows with optional evaluation status."""
        safe_limit = max(1, min(limit, 100))
        try:
            return list(
                connection.execute(
                    """
                    SELECT r.run_id, r.task_id, r.agent_id, r.status,
                           COALESCE(e.status, 'NOT_EVALUATED') AS evaluation_status,
                           r.created_at
                    FROM agent_runs r
                    LEFT JOIN task_evaluations e ON e.run_id = r.run_id
                    ORDER BY r.created_at DESC, r.run_id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            msg = "Could not list recent runs"
            raise RunPersistenceError(msg) from exc

    def list_audit_events(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[sqlite3.Row]:
        """Return recent audit events without expanding stored details."""
        safe_limit = max(1, min(limit, 1_000))
        try:
            return list(
                connection.execute(
                    """
                    SELECT id, event_type, severity, message, details_json, created_at
                    FROM audit_events
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            msg = "Could not list audit events"
            raise RunPersistenceError(msg) from exc

    def get_audit_event(
        self,
        connection: sqlite3.Connection,
        audit_event_id: int,
    ) -> sqlite3.Row:
        """Return one audit event row by stable database identifier."""
        try:
            row = connection.execute(
                """
                SELECT id, event_type, severity, message, details_json, created_at
                FROM audit_events
                WHERE id = ?
                LIMIT 1
                """,
                (audit_event_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read audit event: {audit_event_id}"
            raise RunPersistenceError(msg) from exc
        if row is None:
            msg = f"Audit event not found: {audit_event_id}"
            raise RunNotFoundError(msg)
        return cast(sqlite3.Row, row)

    def verify_audit_events(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> tuple[int, list[int]]:
        """Verify recent audit events have parseable detail JSON and required fields."""
        rows = self.list_audit_events(connection, limit=limit)
        invalid: list[int] = []
        for row in rows:
            try:
                details = json.loads(row["details_json"])
            except json.JSONDecodeError:
                invalid.append(int(row["id"]))
                continue
            if not isinstance(details, dict):
                invalid.append(int(row["id"]))
                continue
            if not row["event_type"] or not row["severity"] or not row["created_at"]:
                invalid.append(int(row["id"]))
        return len(rows), invalid

    def get_run_summary(self, connection: sqlite3.Connection, run_id: str) -> RunSummary:
        """Return a stored run summary or raise RunNotFoundError."""
        try:
            row = connection.execute(
                """
                SELECT r.run_id, r.task_id, r.agent_id, r.status AS run_status,
                       r.created_at,
                       r.failure_reason,
                       ar.status AS execution_status, ar.output_json, ar.evidence_json,
                       ar.error, ar.started_at, ar.completed_at, ar.duration_ms,
                       te.status AS evaluation_status, te.score, te.passed
                FROM agent_runs r
                LEFT JOIN agent_results ar ON ar.run_id = r.run_id
                LEFT JOIN task_evaluations te ON te.run_id = r.run_id
                WHERE r.run_id = ?
                """,
                (run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read run details: {run_id}"
            raise RunPersistenceError(msg) from exc

        if row is None:
            msg = f"Run not found: {run_id}"
            raise RunNotFoundError(msg)

        output: JsonObject = _json_object(row["output_json"])
        evidence: JsonObject = _json_object(row["evidence_json"])
        return RunSummary(
            run_id=row["run_id"],
            task_id=row["task_id"],
            agent_id=row["agent_id"],
            run_status=RunStatus(row["run_status"]),
            execution_status=AgentExecutionStatus(
                row["execution_status"] or AgentExecutionStatus.FAILURE.value
            ),
            evaluation_status=EvaluationStatus(
                row["evaluation_status"] or EvaluationStatus.NOT_EVALUATED.value
            ),
            evaluation_score=row["score"],
            passed=_int_to_bool(row["passed"]),
            output=output,
            evidence=evidence,
            error=row["error"] or row["failure_reason"],
            started_at=row["started_at"] or row["created_at"],
            completed_at=row["completed_at"] or row["created_at"],
            duration_ms=row["duration_ms"] or 0,
        )


def _run_record_values(
    record: RunRecord,
) -> tuple[str, str, str, str, str, str | None, str | None, str | None]:
    return (
        record.run_id,
        record.task_id,
        record.agent_id,
        record.status.value,
        _datetime_text_required(record.created_at),
        _datetime_text(record.started_at),
        _datetime_text(record.completed_at),
        record.failure_reason,
    )


def _datetime_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _bool_to_int(value: bool | None) -> int | None:
    if value is None:
        return None
    return 1 if value else 0


def _int_to_bool(value: object) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _json_object(value: str | None) -> JsonObject:
    if value is None:
        return {}
    decoded = json.loads(value)
    if isinstance(decoded, dict):
        return cast(JsonObject, decoded)
    return {}
