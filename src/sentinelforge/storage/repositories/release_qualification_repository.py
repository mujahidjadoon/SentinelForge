"""Persistence for Phase 7 release qualification runs."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    QualificationManifestIntegrityError,
    QualificationPersistenceError,
    QualificationResourceNotFoundError,
)
from sentinelforge.models.enums import (
    QualificationRuleSeverity,
    QualificationRuleStatus,
    QualificationRuleType,
    QualificationRunStatus,
    ReleaseQualificationDecision,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.releases.models import (
    QualificationInputRecord,
    QualificationManifest,
    QualificationRuleResult,
    QualificationRun,
    QualificationTraceEvent,
)

ModelT = TypeVar("ModelT")


class ReleaseQualificationRepository:
    """Persist qualification runs and immutable artifacts."""

    def create_run(self, connection: sqlite3.Connection, run: QualificationRun) -> None:
        """Insert a qualification run."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_runs (
                    qualification_run_id, build_candidate_id, profile_id, profile_version,
                    status, decision, started_at, completed_at, duration_ms, error,
                    qualification_content_hash, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _run_values(run),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create qualification run: {run.qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc

    def update_status(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
        status: QualificationRunStatus,
    ) -> None:
        """Update a non-terminal qualification run status."""
        try:
            connection.execute(
                """
                UPDATE release_qualification_runs
                SET status = ?
                WHERE qualification_run_id = ? AND status NOT IN (?, ?)
                """,
                (
                    status.value,
                    qualification_run_id,
                    QualificationRunStatus.COMPLETED.value,
                    QualificationRunStatus.FAILED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update qualification run: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc

    def complete(
        self,
        connection: sqlite3.Connection,
        run: QualificationRun,
    ) -> None:
        """Complete a qualification run exactly once."""
        if run.decision is None or run.completed_at is None or run.duration_ms is None:
            msg = "completed qualification run requires decision, completed_at, and duration"
            raise QualificationPersistenceError(msg)
        try:
            connection.execute(
                """
                UPDATE release_qualification_runs
                SET status = ?, decision = ?, completed_at = ?, duration_ms = ?,
                    error = NULL, qualification_content_hash = ?, metadata_json = ?
                WHERE qualification_run_id = ? AND status NOT IN (?, ?)
                """,
                (
                    QualificationRunStatus.COMPLETED.value,
                    run.decision.value,
                    _datetime_text_required(run.completed_at),
                    run.duration_ms,
                    run.qualification_content_hash,
                    json_dumps_canonical(run.metadata),
                    run.qualification_run_id,
                    QualificationRunStatus.COMPLETED.value,
                    QualificationRunStatus.FAILED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not complete qualification run: {run.qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc

    def fail(
        self,
        connection: sqlite3.Connection,
        run: QualificationRun,
    ) -> None:
        """Mark a qualification run failed."""
        try:
            connection.execute(
                """
                UPDATE release_qualification_runs
                SET status = ?, decision = ?, completed_at = ?, duration_ms = ?,
                    error = ?, qualification_content_hash = ?, metadata_json = ?
                WHERE qualification_run_id = ? AND status != ?
                """,
                (
                    QualificationRunStatus.FAILED.value,
                    None if run.decision is None else run.decision.value,
                    _datetime_text(run.completed_at),
                    run.duration_ms,
                    run.error,
                    run.qualification_content_hash,
                    json_dumps_canonical(run.metadata),
                    run.qualification_run_id,
                    QualificationRunStatus.COMPLETED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not fail qualification run: {run.qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc

    def get_run(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> QualificationRun:
        """Return one qualification run."""
        row = self._get_run_row(connection, qualification_run_id)
        return _run_from_row(row)

    def list_runs(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[QualificationRun]:
        """Return recent qualification runs."""
        try:
            rows = connection.execute(
                """
                SELECT qualification_run_id, build_candidate_id, profile_id,
                       profile_version, status, decision, started_at, completed_at,
                       duration_ms, error, qualification_content_hash, metadata_json
                FROM release_qualification_runs
                ORDER BY started_at DESC, qualification_run_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list qualification runs"
            raise QualificationPersistenceError(msg) from exc
        return [_run_from_row(row) for row in rows]

    def record_input(
        self,
        connection: sqlite3.Connection,
        record: QualificationInputRecord,
    ) -> None:
        """Record one compact qualification input."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_inputs (
                    qualification_input_id, qualification_run_id, input_type,
                    source_id, source_hash, summary_json, collected_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.qualification_input_id,
                    record.qualification_run_id,
                    record.input_type,
                    record.source_id,
                    record.source_hash,
                    json_dumps_canonical(record.summary),
                    _datetime_text_required(record.collected_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not record qualification input: {record.qualification_input_id}"
            raise QualificationPersistenceError(msg) from exc

    def list_inputs(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> list[QualificationInputRecord]:
        """Return inputs for one qualification run."""
        try:
            rows = connection.execute(
                """
                SELECT qualification_input_id, qualification_run_id, input_type,
                       source_id, source_hash, summary_json, collected_at
                FROM release_qualification_inputs
                WHERE qualification_run_id = ?
                ORDER BY input_type, source_id
                """,
                (qualification_run_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list qualification inputs: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        return [_input_from_row(row) for row in rows]

    def record_rule_result(
        self,
        connection: sqlite3.Connection,
        result: QualificationRuleResult,
    ) -> None:
        """Record one qualification rule result."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_rule_results (
                    rule_result_id, qualification_run_id, rule_id, rule_type,
                    status, severity, expected_json, actual_json, message,
                    evidence_references_json, started_at, completed_at, duration_ms,
                    result_fingerprint
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.rule_result_id,
                    result.qualification_run_id,
                    result.rule_id,
                    result.rule_type.value,
                    result.status.value,
                    result.severity.value,
                    json_dumps_canonical(result.expected),
                    json_dumps_canonical(result.actual),
                    result.message,
                    json_dumps_canonical({"items": result.evidence_references}),
                    _datetime_text_required(result.started_at),
                    _datetime_text_required(result.completed_at),
                    result.duration_ms,
                    result.result_fingerprint,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not record qualification rule result: {result.rule_result_id}"
            raise QualificationPersistenceError(msg) from exc

    def list_rule_results(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> list[QualificationRuleResult]:
        """Return rule results for one qualification run."""
        try:
            rows = connection.execute(
                """
                SELECT rule_result_id, qualification_run_id, rule_id, rule_type,
                       status, severity, expected_json, actual_json, message,
                       evidence_references_json, started_at, completed_at, duration_ms,
                       result_fingerprint
                FROM release_qualification_rule_results
                WHERE qualification_run_id = ?
                ORDER BY rule_id, rule_result_id
                """,
                (qualification_run_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list qualification rule results: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        return [_rule_result_from_row(row) for row in rows]

    def create_manifest(
        self,
        connection: sqlite3.Connection,
        manifest: QualificationManifest,
        *,
        manifest_json: JsonObject,
    ) -> None:
        """Create an immutable manifest record."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_manifests (
                    manifest_id, qualification_run_id, build_candidate_id,
                    profile_id, profile_version, decision, qualification_content_hash,
                    build_candidate_hash, release_profile_hash, evaluation_runs_hash,
                    baseline_hash, regression_hash, policy_hash, configuration_fingerprint,
                    environment_fingerprint, database_schema_version,
                    rule_result_fingerprints_json, manifest_json, created_at, manifest_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    manifest.manifest_id,
                    manifest.qualification_run_id,
                    manifest.build_candidate_id,
                    manifest.profile_id,
                    manifest.profile_version,
                    manifest.decision.value,
                    manifest.qualification_content_hash,
                    manifest.build_candidate_hash,
                    manifest.release_profile_hash,
                    manifest.evaluation_runs_hash,
                    manifest.baseline_hash,
                    manifest.regression_hash,
                    manifest.policy_hash,
                    manifest.configuration_fingerprint,
                    manifest.environment_fingerprint,
                    manifest.database_schema_version,
                    json_dumps_canonical({"items": manifest.rule_result_fingerprints}),
                    json_dumps_canonical(manifest_json),
                    _datetime_text_required(manifest.created_at),
                    manifest.manifest_hash,
                ),
            )
        except sqlite3.IntegrityError as exc:
            msg = f"Qualification manifest already exists: {manifest.qualification_run_id}"
            raise QualificationManifestIntegrityError(msg) from exc
        except sqlite3.Error as exc:
            msg = f"Could not create qualification manifest: {manifest.manifest_id}"
            raise QualificationPersistenceError(msg) from exc

    def get_manifest(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> QualificationManifest:
        """Return the manifest for one qualification run."""
        try:
            row = connection.execute(
                """
                SELECT manifest_id, qualification_run_id, build_candidate_id, profile_id,
                       profile_version, decision, qualification_content_hash,
                       build_candidate_hash, release_profile_hash, evaluation_runs_hash,
                       baseline_hash, regression_hash, policy_hash,
                       configuration_fingerprint, environment_fingerprint,
                       database_schema_version, rule_result_fingerprints_json,
                       created_at, manifest_hash
                FROM release_qualification_manifests
                WHERE qualification_run_id = ?
                """,
                (qualification_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read qualification manifest: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        if row is None:
            msg = f"Qualification manifest not found: {qualification_run_id}"
            raise QualificationResourceNotFoundError(msg)
        return _manifest_from_row(row)

    def get_manifest_payload(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> JsonObject:
        """Return stored manifest JSON for verification."""
        try:
            row = connection.execute(
                """
                SELECT manifest_json
                FROM release_qualification_manifests
                WHERE qualification_run_id = ?
                """,
                (qualification_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read qualification manifest payload: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        if row is None:
            msg = f"Qualification manifest not found: {qualification_run_id}"
            raise QualificationResourceNotFoundError(msg)
        return _json_object(row["manifest_json"])

    def create_trace_event(
        self,
        connection: sqlite3.Connection,
        event: QualificationTraceEvent,
    ) -> None:
        """Append one qualification trace event."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_trace_events (
                    qualification_trace_event_id, qualification_run_id, sequence_number,
                    event_type, severity, message, attributes_json, occurred_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.qualification_trace_event_id,
                    event.qualification_run_id,
                    event.sequence_number,
                    event.event_type,
                    event.severity,
                    event.message,
                    json_dumps_canonical(event.attributes),
                    _datetime_text_required(event.occurred_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create qualification trace event: {event.qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc

    def list_trace_events(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> list[QualificationTraceEvent]:
        """Return qualification trace events in sequence order."""
        try:
            rows = connection.execute(
                """
                SELECT qualification_trace_event_id, qualification_run_id,
                       sequence_number, event_type, severity, message,
                       attributes_json, occurred_at
                FROM release_qualification_trace_events
                WHERE qualification_run_id = ?
                ORDER BY sequence_number, qualification_trace_event_id
                """,
                (qualification_run_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list qualification trace events: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        return [_trace_event_from_row(row) for row in rows]

    def next_trace_sequence(self, connection: sqlite3.Connection, qualification_run_id: str) -> int:
        """Return the next trace sequence number for a qualification run."""
        try:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_sequence
                FROM release_qualification_trace_events
                WHERE qualification_run_id = ?
                """,
                (qualification_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not allocate qualification trace sequence: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        return 1 if row is None else int(row["next_sequence"])

    def _get_run_row(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
    ) -> sqlite3.Row:
        try:
            row = connection.execute(
                """
                SELECT qualification_run_id, build_candidate_id, profile_id,
                       profile_version, status, decision, started_at, completed_at,
                       duration_ms, error, qualification_content_hash, metadata_json
                FROM release_qualification_runs
                WHERE qualification_run_id = ?
                """,
                (qualification_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read qualification run: {qualification_run_id}"
            raise QualificationPersistenceError(msg) from exc
        if row is None:
            msg = f"Qualification run not found: {qualification_run_id}"
            raise QualificationResourceNotFoundError(msg)
        return cast(sqlite3.Row, row)


def _run_values(run: QualificationRun) -> tuple[object, ...]:
    return (
        run.qualification_run_id,
        run.build_candidate_id,
        run.profile_id,
        run.profile_version,
        run.status.value,
        None if run.decision is None else run.decision.value,
        _datetime_text_required(run.started_at),
        _datetime_text(run.completed_at),
        run.duration_ms,
        run.error,
        run.qualification_content_hash,
        json_dumps_canonical(run.metadata),
    )


def _run_from_row(row: sqlite3.Row) -> QualificationRun:
    decision = row["decision"]
    return _validated(
        QualificationRun,
        {
            "qualification_run_id": row["qualification_run_id"],
            "build_candidate_id": row["build_candidate_id"],
            "profile_id": row["profile_id"],
            "profile_version": row["profile_version"],
            "status": QualificationRunStatus(row["status"]),
            "decision": None if decision is None else ReleaseQualificationDecision(decision),
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "error": row["error"],
            "qualification_content_hash": row["qualification_content_hash"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _input_from_row(row: sqlite3.Row) -> QualificationInputRecord:
    return _validated(
        QualificationInputRecord,
        {
            "qualification_input_id": row["qualification_input_id"],
            "qualification_run_id": row["qualification_run_id"],
            "input_type": row["input_type"],
            "source_id": row["source_id"],
            "source_hash": row["source_hash"],
            "summary": _json_object(row["summary_json"]),
            "collected_at": row["collected_at"],
        },
    )


def _rule_result_from_row(row: sqlite3.Row) -> QualificationRuleResult:
    return _validated(
        QualificationRuleResult,
        {
            "rule_result_id": row["rule_result_id"],
            "qualification_run_id": row["qualification_run_id"],
            "rule_id": row["rule_id"],
            "rule_type": QualificationRuleType(row["rule_type"]),
            "status": QualificationRuleStatus(row["status"]),
            "severity": QualificationRuleSeverity(row["severity"]),
            "expected": _json_value(row["expected_json"]),
            "actual": _json_value(row["actual_json"]),
            "message": row["message"],
            "evidence_references": _json_items(row["evidence_references_json"]),
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "result_fingerprint": row["result_fingerprint"],
        },
    )


def _manifest_from_row(row: sqlite3.Row) -> QualificationManifest:
    return _validated(
        QualificationManifest,
        {
            "manifest_id": row["manifest_id"],
            "qualification_run_id": row["qualification_run_id"],
            "build_candidate_id": row["build_candidate_id"],
            "profile_id": row["profile_id"],
            "profile_version": row["profile_version"],
            "decision": ReleaseQualificationDecision(row["decision"]),
            "qualification_content_hash": row["qualification_content_hash"],
            "build_candidate_hash": row["build_candidate_hash"],
            "release_profile_hash": row["release_profile_hash"],
            "evaluation_runs_hash": row["evaluation_runs_hash"],
            "baseline_hash": row["baseline_hash"],
            "regression_hash": row["regression_hash"],
            "policy_hash": row["policy_hash"],
            "configuration_fingerprint": row["configuration_fingerprint"],
            "environment_fingerprint": row["environment_fingerprint"],
            "database_schema_version": row["database_schema_version"],
            "rule_result_fingerprints": _json_items(row["rule_result_fingerprints_json"]),
            "created_at": row["created_at"],
            "manifest_hash": row["manifest_hash"],
        },
    )


def _trace_event_from_row(row: sqlite3.Row) -> QualificationTraceEvent:
    return _validated(
        QualificationTraceEvent,
        {
            "qualification_trace_event_id": row["qualification_trace_event_id"],
            "qualification_run_id": row["qualification_run_id"],
            "sequence_number": row["sequence_number"],
            "event_type": row["event_type"],
            "severity": row["severity"],
            "message": row["message"],
            "attributes": _json_object(row["attributes_json"]),
            "occurred_at": row["occurred_at"],
        },
    )


def _json_value(value: str) -> object:
    decoded = json.loads(value)
    ensure_json_compatible(decoded, field_name="qualification JSON")
    return decoded


def _json_object(value: str) -> JsonObject:
    decoded = _json_value(value)
    if not isinstance(decoded, dict):
        msg = "Persisted qualification JSON must be an object"
        raise QualificationPersistenceError(msg)
    return cast(JsonObject, decoded)


def _json_items(value: str) -> list[str]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        msg = "Persisted qualification list is malformed"
        raise QualificationPersistenceError(msg)
    return items


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted qualification row failed validation: {model_type.__name__}"
        raise QualificationPersistenceError(msg) from exc


def _datetime_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _datetime_text_required(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")

