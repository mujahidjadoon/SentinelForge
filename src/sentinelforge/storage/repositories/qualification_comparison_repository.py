"""Persistence for Phase 7 release qualification comparisons."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import QualificationComparisonError
from sentinelforge.models.enums import (
    QualificationComparisonSeverity,
    QualificationComparisonStatus,
    ReleaseQualificationDecision,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.releases.models import QualificationComparison

ModelT = TypeVar("ModelT")


class QualificationComparisonRepository:
    """Persist immutable release qualification comparisons."""

    def create(
        self,
        connection: sqlite3.Connection,
        comparison: QualificationComparison,
    ) -> None:
        """Insert one qualification comparison."""
        try:
            connection.execute(
                """
                INSERT INTO release_qualification_comparisons (
                    comparison_id, previous_qualification_run_id,
                    current_qualification_run_id, status, severity,
                    previous_decision, current_decision, changed_rules_json,
                    added_failures_json, resolved_failures_json, changed_inputs_json,
                    created_at, content_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    comparison.comparison_id,
                    comparison.previous_qualification_run_id,
                    comparison.current_qualification_run_id,
                    comparison.status.value,
                    comparison.severity.value,
                    comparison.previous_decision.value,
                    comparison.current_decision.value,
                    json_dumps_canonical({"items": comparison.changed_rules}),
                    json_dumps_canonical({"items": comparison.added_failures}),
                    json_dumps_canonical({"items": comparison.resolved_failures}),
                    json_dumps_canonical({"items": comparison.changed_inputs}),
                    _datetime_text_required(comparison.created_at),
                    comparison.content_hash,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create qualification comparison: {comparison.comparison_id}"
            raise QualificationComparisonError(msg) from exc

    def get(self, connection: sqlite3.Connection, comparison_id: str) -> QualificationComparison:
        """Return one qualification comparison."""
        try:
            row = connection.execute(
                """
                SELECT comparison_id, previous_qualification_run_id,
                       current_qualification_run_id, status, severity,
                       previous_decision, current_decision, changed_rules_json,
                       added_failures_json, resolved_failures_json, changed_inputs_json,
                       created_at, content_hash
                FROM release_qualification_comparisons
                WHERE comparison_id = ?
                """,
                (comparison_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read qualification comparison: {comparison_id}"
            raise QualificationComparisonError(msg) from exc
        if row is None:
            msg = f"Qualification comparison not found: {comparison_id}"
            raise QualificationComparisonError(msg)
        return _comparison_from_row(row)

    def list(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[QualificationComparison]:
        """Return recent qualification comparisons."""
        try:
            rows = connection.execute(
                """
                SELECT comparison_id, previous_qualification_run_id,
                       current_qualification_run_id, status, severity,
                       previous_decision, current_decision, changed_rules_json,
                       added_failures_json, resolved_failures_json, changed_inputs_json,
                       created_at, content_hash
                FROM release_qualification_comparisons
                ORDER BY created_at DESC, comparison_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list qualification comparisons"
            raise QualificationComparisonError(msg) from exc
        return [_comparison_from_row(row) for row in rows]


def _comparison_from_row(row: sqlite3.Row) -> QualificationComparison:
    return _validated(
        QualificationComparison,
        {
            "comparison_id": row["comparison_id"],
            "previous_qualification_run_id": row["previous_qualification_run_id"],
            "current_qualification_run_id": row["current_qualification_run_id"],
            "status": QualificationComparisonStatus(row["status"]),
            "severity": QualificationComparisonSeverity(row["severity"]),
            "previous_decision": ReleaseQualificationDecision(row["previous_decision"]),
            "current_decision": ReleaseQualificationDecision(row["current_decision"]),
            "changed_rules": _json_items(row["changed_rules_json"]),
            "added_failures": _json_items(row["added_failures_json"]),
            "resolved_failures": _json_items(row["resolved_failures_json"]),
            "changed_inputs": _json_items(row["changed_inputs_json"]),
            "created_at": row["created_at"],
            "content_hash": row["content_hash"],
        },
    )


def _json_object(value: str) -> JsonObject:
    decoded = json.loads(value)
    ensure_json_compatible(decoded, field_name="qualification comparison JSON")
    if not isinstance(decoded, dict):
        msg = "Persisted qualification comparison JSON must be an object"
        raise QualificationComparisonError(msg)
    return cast(JsonObject, decoded)


def _json_items(value: str) -> list[str]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        msg = "Persisted qualification comparison list is malformed"
        raise QualificationComparisonError(msg)
    return items


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted qualification comparison row failed validation: {model_type.__name__}"
        raise QualificationComparisonError(msg) from exc


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")

