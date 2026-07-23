"""Approval request, decision, and resumed execution persistence."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalRequest,
    ApprovalSummary,
)
from sentinelforge.exceptions import (
    ApprovalDecisionNotFoundError,
    ApprovalExecutionNotFoundError,
    ApprovalInvalidStateError,
    ApprovalPersistenceError,
    ApprovalReplayError,
    ApprovalRequestNotFoundError,
)
from sentinelforge.models.enums import (
    ApprovalDecisionType,
    ApprovalExecutionStatus,
    ApprovalStatus,
    ToolRiskLevel,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical

ModelT = TypeVar("ModelT")


class ApprovalRepository:
    """Persist immutable approval snapshots and controlled lifecycle updates."""

    def create_request(
        self,
        connection: sqlite3.Connection,
        request: ApprovalRequest,
    ) -> None:
        """Insert one approval request snapshot."""
        try:
            connection.execute(
                """
                INSERT INTO approval_requests (
                    approval_request_id, original_run_id, original_trace_id,
                    original_tool_call_id, policy_decision_id, agent_id, tool_name,
                    tool_version, risk_level, status, request_fingerprint, action_summary,
                    sanitized_arguments_json, resource_summary_json, policy_set_id,
                    policy_set_version, policy_content_hash, winning_rule_id, reason,
                    created_at, expires_at, decided_at, consumed_at, created_by_component,
                    metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _request_values(request),
            )
        except sqlite3.IntegrityError as exc:
            msg = f"Approval request already exists for tool call: {request.original_tool_call_id}"
            raise ApprovalPersistenceError(msg) from exc
        except sqlite3.Error as exc:
            msg = f"Could not create approval request: {request.approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc

    def get_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalRequest:
        """Return one approval request."""
        row = self._get_request_row(
            connection,
            "approval_request_id = ?",
            (approval_request_id,),
        )
        if row is None:
            msg = f"Approval request not found: {approval_request_id}"
            raise ApprovalRequestNotFoundError(msg)
        return _request_from_row(row)

    def get_request_for_tool_call(
        self,
        connection: sqlite3.Connection,
        original_tool_call_id: str,
    ) -> ApprovalRequest:
        """Return the approval request for one original tool-call attempt."""
        row = self._get_request_row(
            connection,
            "original_tool_call_id = ?",
            (original_tool_call_id,),
        )
        if row is None:
            msg = f"Approval request not found for tool call: {original_tool_call_id}"
            raise ApprovalRequestNotFoundError(msg)
        return _request_from_row(row)

    def list_requests(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
        status: ApprovalStatus | None = None,
        run_id: str | None = None,
    ) -> list[ApprovalSummary]:
        """Return approval summaries in deterministic recent order."""
        where_parts: list[str] = []
        params: list[object] = []
        if status is not None:
            where_parts.append("r.status = ?")
            params.append(status.value)
        if run_id is not None:
            where_parts.append("(r.original_run_id = ? OR e.resumed_run_id = ?)")
            params.extend([run_id, run_id])
        where = "" if not where_parts else "WHERE " + " AND ".join(where_parts)
        try:
            rows = connection.execute(
                f"""
                SELECT r.approval_request_id, r.status, r.tool_name, r.risk_level,
                       r.agent_id, r.created_at, r.expires_at, d.reviewer_id,
                       d.decision, e.resumed_run_id, e.status AS execution_status
                FROM approval_requests r
                LEFT JOIN approval_decisions d
                    ON d.approval_request_id = r.approval_request_id
                LEFT JOIN approval_executions e
                    ON e.approval_request_id = r.approval_request_id
                {where}
                ORDER BY r.created_at DESC, r.approval_request_id DESC
                LIMIT ?
                """,
                (*params, max(1, limit)),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list approval requests"
            raise ApprovalPersistenceError(msg) from exc
        return [_summary_from_row(row) for row in rows]

    def create_decision(
        self,
        connection: sqlite3.Connection,
        decision: ApprovalDecision,
    ) -> None:
        """Insert one immutable reviewer decision."""
        try:
            connection.execute(
                """
                INSERT INTO approval_decisions (
                    approval_decision_id, approval_request_id, decision, reviewer_id,
                    reason, request_fingerprint, decided_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _decision_values(decision),
            )
        except sqlite3.IntegrityError as exc:
            msg = f"Approval decision already exists: {decision.approval_request_id}"
            raise ApprovalInvalidStateError(msg) from exc
        except sqlite3.Error as exc:
            msg = f"Could not create approval decision: {decision.approval_decision_id}"
            raise ApprovalPersistenceError(msg) from exc

    def get_decision(
        self,
        connection: sqlite3.Connection,
        approval_decision_id: str,
    ) -> ApprovalDecision:
        """Return one approval decision."""
        row = self._get_decision_row(
            connection,
            "approval_decision_id = ?",
            (approval_decision_id,),
        )
        if row is None:
            msg = f"Approval decision not found: {approval_decision_id}"
            raise ApprovalDecisionNotFoundError(msg)
        return _decision_from_row(row)

    def get_decision_for_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalDecision:
        """Return the one decision for an approval request."""
        row = self._get_decision_row(
            connection,
            "approval_request_id = ?",
            (approval_request_id,),
        )
        if row is None:
            msg = f"Approval decision not found for request: {approval_request_id}"
            raise ApprovalDecisionNotFoundError(msg)
        return _decision_from_row(row)

    def approve_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        decided_at: datetime,
    ) -> ApprovalRequest:
        """Transition a pending request to approved."""
        self._transition_request(
            connection,
            approval_request_id,
            expected_status=ApprovalStatus.PENDING,
            target_status=ApprovalStatus.APPROVED,
            decided_at=decided_at,
        )
        return self.get_request(connection, approval_request_id)

    def reject_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        decided_at: datetime,
    ) -> ApprovalRequest:
        """Transition a pending request to rejected."""
        self._transition_request(
            connection,
            approval_request_id,
            expected_status=ApprovalStatus.PENDING,
            target_status=ApprovalStatus.REJECTED,
            decided_at=decided_at,
        )
        return self.get_request(connection, approval_request_id)

    def cancel_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        cancelled_at: datetime,
    ) -> ApprovalRequest:
        """Transition a pending or approved request to cancelled."""
        try:
            cursor = connection.execute(
                """
                UPDATE approval_requests
                SET status = ?, decided_at = ?
                WHERE approval_request_id = ? AND status IN (?, ?)
                """,
                (
                    ApprovalStatus.CANCELLED.value,
                    _datetime_text_required(cancelled_at),
                    approval_request_id,
                    ApprovalStatus.PENDING.value,
                    ApprovalStatus.APPROVED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not cancel approval request: {approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc
        if cursor.rowcount != 1:
            msg = f"Approval request cannot be cancelled from current state: {approval_request_id}"
            raise ApprovalInvalidStateError(msg)
        return self.get_request(connection, approval_request_id)

    def expire_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        expired_at: datetime,
    ) -> ApprovalRequest:
        """Transition a pending or approved request to expired."""
        try:
            cursor = connection.execute(
                """
                UPDATE approval_requests
                SET status = ?, consumed_at = NULL
                WHERE approval_request_id = ? AND status IN (?, ?) AND expires_at <= ?
                """,
                (
                    ApprovalStatus.EXPIRED.value,
                    approval_request_id,
                    ApprovalStatus.PENDING.value,
                    ApprovalStatus.APPROVED.value,
                    _datetime_text_required(expired_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not expire approval request: {approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc
        if cursor.rowcount != 1:
            msg = f"Approval request is not eligible for expiration: {approval_request_id}"
            raise ApprovalInvalidStateError(msg)
        return self.get_request(connection, approval_request_id)

    def begin_execution(
        self,
        connection: sqlite3.Connection,
        record: ApprovalExecutionRecord,
    ) -> None:
        """Insert the single allowed execution attempt for an approval."""
        try:
            connection.execute(
                """
                INSERT INTO approval_executions (
                    approval_execution_id, approval_request_id, approval_decision_id,
                    original_run_id, resumed_run_id, original_tool_call_id,
                    resumed_tool_call_id, resumed_trace_id, status,
                    current_policy_decision_id, started_at, completed_at, duration_ms,
                    error, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _execution_values(record),
            )
        except sqlite3.IntegrityError as exc:
            msg = f"Approval execution already exists: {record.approval_request_id}"
            raise ApprovalReplayError(msg) from exc
        except sqlite3.Error as exc:
            msg = f"Could not begin approval execution: {record.approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc

    def complete_execution(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        resumed_run_id: str,
        resumed_tool_call_id: str,
        resumed_trace_id: str,
        current_policy_decision_id: str | None,
        completed_at: datetime,
        duration_ms: int,
    ) -> ApprovalExecutionRecord:
        """Mark a resumed execution as successful and consume the approval."""
        record = self._finalize_execution(
            connection,
            approval_request_id,
            status=ApprovalExecutionStatus.SUCCEEDED,
            resumed_run_id=resumed_run_id,
            resumed_tool_call_id=resumed_tool_call_id,
            resumed_trace_id=resumed_trace_id,
            current_policy_decision_id=current_policy_decision_id,
            completed_at=completed_at,
            duration_ms=duration_ms,
            error=None,
        )
        self._set_request_execution_final(
            connection,
            approval_request_id,
            target_status=ApprovalStatus.CONSUMED,
            consumed_at=completed_at,
        )
        return record

    def fail_execution(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        resumed_run_id: str,
        resumed_tool_call_id: str | None,
        resumed_trace_id: str,
        current_policy_decision_id: str | None,
        completed_at: datetime,
        duration_ms: int,
        error: str,
    ) -> ApprovalExecutionRecord:
        """Mark a resumed execution as failed and consume the approval."""
        record = self._finalize_execution(
            connection,
            approval_request_id,
            status=ApprovalExecutionStatus.FAILED,
            resumed_run_id=resumed_run_id,
            resumed_tool_call_id=resumed_tool_call_id,
            resumed_trace_id=resumed_trace_id,
            current_policy_decision_id=current_policy_decision_id,
            completed_at=completed_at,
            duration_ms=duration_ms,
            error=error,
        )
        self._set_request_execution_final(
            connection,
            approval_request_id,
            target_status=ApprovalStatus.EXECUTION_FAILED,
            consumed_at=completed_at,
        )
        return record

    def block_execution(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        resumed_run_id: str,
        resumed_tool_call_id: str | None,
        resumed_trace_id: str,
        current_policy_decision_id: str | None,
        completed_at: datetime,
        duration_ms: int,
        error: str,
    ) -> ApprovalExecutionRecord:
        """Mark a resumed execution as blocked and consume the approval attempt."""
        record = self._finalize_execution(
            connection,
            approval_request_id,
            status=ApprovalExecutionStatus.BLOCKED,
            resumed_run_id=resumed_run_id,
            resumed_tool_call_id=resumed_tool_call_id,
            resumed_trace_id=resumed_trace_id,
            current_policy_decision_id=current_policy_decision_id,
            completed_at=completed_at,
            duration_ms=duration_ms,
            error=error,
        )
        self._set_request_execution_final(
            connection,
            approval_request_id,
            target_status=ApprovalStatus.EXECUTION_FAILED,
            consumed_at=completed_at,
        )
        return record

    def get_execution(
        self,
        connection: sqlite3.Connection,
        approval_execution_id: str,
    ) -> ApprovalExecutionRecord:
        """Return one approval execution record."""
        row = self._get_execution_row(
            connection,
            "approval_execution_id = ?",
            (approval_execution_id,),
        )
        if row is None:
            msg = f"Approval execution not found: {approval_execution_id}"
            raise ApprovalExecutionNotFoundError(msg)
        return _execution_from_row(row)

    def get_execution_for_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
    ) -> ApprovalExecutionRecord:
        """Return the execution record for an approval request."""
        row = self._get_execution_row(
            connection,
            "approval_request_id = ?",
            (approval_request_id,),
        )
        if row is None:
            msg = f"Approval execution not found for request: {approval_request_id}"
            raise ApprovalExecutionNotFoundError(msg)
        return _execution_from_row(row)

    def _get_request_row(
        self,
        connection: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                f"""
                SELECT approval_request_id, original_run_id, original_trace_id,
                       original_tool_call_id, policy_decision_id, agent_id, tool_name,
                       tool_version, risk_level, status, request_fingerprint,
                       action_summary, sanitized_arguments_json, resource_summary_json,
                       policy_set_id, policy_set_version, policy_content_hash,
                       winning_rule_id, reason, created_at, expires_at, decided_at,
                       consumed_at, created_by_component, metadata_json
                FROM approval_requests
                WHERE {where}
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = "Could not read approval request"
            raise ApprovalPersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _get_decision_row(
        self,
        connection: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                f"""
                SELECT approval_decision_id, approval_request_id, decision, reviewer_id,
                       reason, request_fingerprint, decided_at, metadata_json
                FROM approval_decisions
                WHERE {where}
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = "Could not read approval decision"
            raise ApprovalPersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _get_execution_row(
        self,
        connection: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                f"""
                SELECT approval_execution_id, approval_request_id, approval_decision_id,
                       original_run_id, resumed_run_id, original_tool_call_id,
                       resumed_tool_call_id, resumed_trace_id, status,
                       current_policy_decision_id, started_at, completed_at,
                       duration_ms, error, created_at
                FROM approval_executions
                WHERE {where}
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = "Could not read approval execution"
            raise ApprovalPersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _transition_request(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        expected_status: ApprovalStatus,
        target_status: ApprovalStatus,
        decided_at: datetime,
    ) -> None:
        try:
            cursor = connection.execute(
                """
                UPDATE approval_requests
                SET status = ?, decided_at = ?
                WHERE approval_request_id = ? AND status = ?
                """,
                (
                    target_status.value,
                    _datetime_text_required(decided_at),
                    approval_request_id,
                    expected_status.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not transition approval request: {approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc
        if cursor.rowcount != 1:
            msg = (
                f"Approval request cannot transition from expected state "
                f"{expected_status.value}: {approval_request_id}"
            )
            raise ApprovalInvalidStateError(msg)

    def _finalize_execution(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        status: ApprovalExecutionStatus,
        resumed_run_id: str,
        resumed_tool_call_id: str | None,
        resumed_trace_id: str,
        current_policy_decision_id: str | None,
        completed_at: datetime,
        duration_ms: int,
        error: str | None,
    ) -> ApprovalExecutionRecord:
        try:
            cursor = connection.execute(
                """
                UPDATE approval_executions
                SET status = ?, resumed_run_id = ?, resumed_tool_call_id = ?,
                    resumed_trace_id = ?, current_policy_decision_id = ?,
                    completed_at = ?, duration_ms = ?, error = ?
                WHERE approval_request_id = ? AND status = ?
                """,
                (
                    status.value,
                    resumed_run_id,
                    resumed_tool_call_id,
                    resumed_trace_id,
                    current_policy_decision_id,
                    _datetime_text_required(completed_at),
                    duration_ms,
                    error,
                    approval_request_id,
                    ApprovalExecutionStatus.EXECUTING.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not finalize approval execution: {approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc
        if cursor.rowcount != 1:
            msg = f"Approval execution is not active: {approval_request_id}"
            raise ApprovalInvalidStateError(msg)
        return self.get_execution_for_request(connection, approval_request_id)

    def _set_request_execution_final(
        self,
        connection: sqlite3.Connection,
        approval_request_id: str,
        *,
        target_status: ApprovalStatus,
        consumed_at: datetime,
    ) -> None:
        try:
            cursor = connection.execute(
                """
                UPDATE approval_requests
                SET status = ?, consumed_at = ?
                WHERE approval_request_id = ? AND status = ?
                """,
                (
                    target_status.value,
                    _datetime_text_required(consumed_at),
                    approval_request_id,
                    ApprovalStatus.APPROVED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not finalize approval request: {approval_request_id}"
            raise ApprovalPersistenceError(msg) from exc
        if cursor.rowcount != 1:
            msg = f"Approval request cannot be finalized: {approval_request_id}"
            raise ApprovalInvalidStateError(msg)


def _request_values(request: ApprovalRequest) -> tuple[object, ...]:
    return (
        request.approval_request_id,
        request.original_run_id,
        request.original_trace_id,
        request.original_tool_call_id,
        request.policy_decision_id,
        request.agent_id,
        request.tool_name,
        request.tool_version,
        request.risk_level.value,
        request.status.value,
        request.request_fingerprint,
        request.action_summary,
        json_dumps_canonical(request.sanitized_arguments),
        json_dumps_canonical(request.resource_summary),
        request.policy_set_id,
        request.policy_set_version,
        request.policy_content_hash,
        request.winning_rule_id,
        request.reason,
        _datetime_text_required(request.created_at),
        _datetime_text_required(request.expires_at),
        _datetime_text(request.decided_at),
        _datetime_text(request.consumed_at),
        request.created_by_component,
        json_dumps_canonical(request.metadata),
    )


def _decision_values(decision: ApprovalDecision) -> tuple[object, ...]:
    return (
        decision.approval_decision_id,
        decision.approval_request_id,
        decision.decision.value,
        decision.reviewer_id,
        decision.reason,
        decision.request_fingerprint,
        _datetime_text_required(decision.decided_at),
        json_dumps_canonical(decision.metadata),
    )


def _execution_values(record: ApprovalExecutionRecord) -> tuple[object, ...]:
    return (
        record.approval_execution_id,
        record.approval_request_id,
        record.approval_decision_id,
        record.original_run_id,
        record.resumed_run_id,
        record.original_tool_call_id,
        record.resumed_tool_call_id,
        record.resumed_trace_id,
        record.status.value,
        record.current_policy_decision_id,
        _datetime_text_required(record.started_at),
        _datetime_text(record.completed_at),
        record.duration_ms,
        record.error,
        _datetime_text_required(record.created_at),
    )


def _request_from_row(row: sqlite3.Row) -> ApprovalRequest:
    return _validated(
        ApprovalRequest,
        {
            "approval_request_id": row["approval_request_id"],
            "original_run_id": row["original_run_id"],
            "original_trace_id": row["original_trace_id"],
            "original_tool_call_id": row["original_tool_call_id"],
            "policy_decision_id": row["policy_decision_id"],
            "agent_id": row["agent_id"],
            "tool_name": row["tool_name"],
            "tool_version": row["tool_version"],
            "risk_level": ToolRiskLevel(row["risk_level"]),
            "status": ApprovalStatus(row["status"]),
            "request_fingerprint": row["request_fingerprint"],
            "action_summary": row["action_summary"],
            "sanitized_arguments": _json_object(row["sanitized_arguments_json"]),
            "resource_summary": _json_object(row["resource_summary_json"]),
            "policy_set_id": row["policy_set_id"],
            "policy_set_version": row["policy_set_version"],
            "policy_content_hash": row["policy_content_hash"],
            "winning_rule_id": row["winning_rule_id"],
            "reason": row["reason"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "decided_at": row["decided_at"],
            "consumed_at": row["consumed_at"],
            "created_by_component": row["created_by_component"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _decision_from_row(row: sqlite3.Row) -> ApprovalDecision:
    return _validated(
        ApprovalDecision,
        {
            "approval_decision_id": row["approval_decision_id"],
            "approval_request_id": row["approval_request_id"],
            "decision": ApprovalDecisionType(row["decision"]),
            "reviewer_id": row["reviewer_id"],
            "reason": row["reason"],
            "request_fingerprint": row["request_fingerprint"],
            "decided_at": row["decided_at"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _execution_from_row(row: sqlite3.Row) -> ApprovalExecutionRecord:
    return _validated(
        ApprovalExecutionRecord,
        {
            "approval_execution_id": row["approval_execution_id"],
            "approval_request_id": row["approval_request_id"],
            "approval_decision_id": row["approval_decision_id"],
            "original_run_id": row["original_run_id"],
            "resumed_run_id": row["resumed_run_id"],
            "original_tool_call_id": row["original_tool_call_id"],
            "resumed_tool_call_id": row["resumed_tool_call_id"],
            "resumed_trace_id": row["resumed_trace_id"],
            "status": ApprovalExecutionStatus(row["status"]),
            "current_policy_decision_id": row["current_policy_decision_id"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "error": row["error"],
            "created_at": row["created_at"],
        },
    )


def _summary_from_row(row: sqlite3.Row) -> ApprovalSummary:
    return _validated(
        ApprovalSummary,
        {
            "approval_request_id": row["approval_request_id"],
            "status": ApprovalStatus(row["status"]),
            "tool_name": row["tool_name"],
            "risk_level": ToolRiskLevel(row["risk_level"]),
            "agent_id": row["agent_id"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "reviewer_id": row["reviewer_id"],
            "decision": None
            if row["decision"] is None
            else ApprovalDecisionType(row["decision"]),
            "resumed_run_id": row["resumed_run_id"],
            "execution_status": None
            if row["execution_status"] is None
            else ApprovalExecutionStatus(row["execution_status"]),
        },
    )


def _json_object(value: str) -> JsonObject:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        msg = "Persisted approval JSON is malformed"
        raise ApprovalPersistenceError(msg) from exc
    if not isinstance(decoded, dict):
        msg = "Persisted approval JSON must be an object"
        raise ApprovalPersistenceError(msg)
    try:
        ensure_json_compatible(decoded, field_name="approval JSON")
    except ValueError as exc:
        msg = "Persisted approval JSON is not JSON-compatible"
        raise ApprovalPersistenceError(msg) from exc
    return cast(JsonObject, decoded)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted approval row failed validation: {model_type.__name__}"
        raise ApprovalPersistenceError(msg) from exc


def _datetime_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _datetime_text_required(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
