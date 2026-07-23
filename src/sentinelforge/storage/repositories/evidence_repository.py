"""Evidence record persistence repository."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    EvidenceNotFoundError,
    ToolPersistenceError,
    ToolSerializationError,
)
from sentinelforge.models.enums import EvidenceType
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.tools.models import ToolEvidence

ModelT = TypeVar("ModelT")


class EvidenceRepository:
    """Persist compact local evidence references."""

    def create_evidence(
        self,
        connection: sqlite3.Connection,
        evidence: ToolEvidence,
        *,
        run_id: str,
        trace_id: str,
        tool_call_id: str,
    ) -> None:
        """Insert one evidence reference."""
        try:
            connection.execute(
                """
                INSERT INTO evidence_records (
                    evidence_id, run_id, trace_id, tool_call_id, evidence_type, source,
                    reference_json, content_hash, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence.evidence_id,
                    run_id,
                    trace_id,
                    tool_call_id,
                    evidence.evidence_type.value,
                    evidence.source,
                    json_dumps_canonical(evidence.reference),
                    evidence.content_hash,
                    json_dumps_canonical(evidence.metadata),
                    _datetime_text_required(evidence.created_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create evidence record: {evidence.evidence_id}"
            raise ToolPersistenceError(msg) from exc

    def get_evidence(self, connection: sqlite3.Connection, evidence_id: str) -> ToolEvidence:
        """Return one evidence record."""
        row = self._fetch_one(connection, evidence_id=evidence_id)
        if row is None:
            msg = f"Evidence not found: {evidence_id}"
            raise EvidenceNotFoundError(msg)
        return _evidence_from_row(row)

    def list_evidence_for_tool_call(
        self,
        connection: sqlite3.Connection,
        tool_call_id: str,
        *,
        limit: int,
    ) -> list[ToolEvidence]:
        """Return evidence for one tool call in deterministic order."""
        return self._list(
            connection,
            where="WHERE tool_call_id = ?",
            params=(tool_call_id,),
            limit=limit,
        )

    def list_evidence_for_run(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        *,
        limit: int,
    ) -> list[ToolEvidence]:
        """Return evidence for one run in deterministic order."""
        return self._list(connection, where="WHERE run_id = ?", params=(run_id,), limit=limit)

    def _fetch_one(
        self,
        connection: sqlite3.Connection,
        *,
        evidence_id: str,
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                """
                SELECT evidence_id, evidence_type, source, reference_json,
                       content_hash, metadata_json, created_at
                FROM evidence_records
                WHERE evidence_id = ?
                """,
                (evidence_id,),
            ).fetchone()
            return cast(sqlite3.Row | None, row)
        except sqlite3.Error as exc:
            msg = f"Could not read evidence record: {evidence_id}"
            raise ToolPersistenceError(msg) from exc

    def _list(
        self,
        connection: sqlite3.Connection,
        *,
        where: str,
        params: tuple[object, ...],
        limit: int,
    ) -> list[ToolEvidence]:
        safe_limit = max(1, limit)
        try:
            rows = connection.execute(
                f"""
                SELECT evidence_id, evidence_type, source, reference_json,
                       content_hash, metadata_json, created_at
                FROM evidence_records
                {where}
                ORDER BY created_at, evidence_id
                LIMIT ?
                """,
                (*params, safe_limit),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list evidence records"
            raise ToolPersistenceError(msg) from exc
        return [_evidence_from_row(row) for row in rows]


def _evidence_from_row(row: sqlite3.Row) -> ToolEvidence:
    return _validated(
        ToolEvidence,
        {
            "evidence_id": row["evidence_id"],
            "evidence_type": EvidenceType(row["evidence_type"]),
            "source": row["source"],
            "reference": _json_object(row["reference_json"]),
            "content_hash": row["content_hash"],
            "metadata": _json_object(row["metadata_json"]),
            "created_at": row["created_at"],
        },
    )


def _json_object(value: str) -> JsonObject:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        msg = "Persisted evidence JSON is malformed"
        raise ToolSerializationError(msg) from exc
    if not isinstance(decoded, dict):
        msg = "Persisted evidence JSON must be an object"
        raise ToolSerializationError(msg)
    try:
        ensure_json_compatible(decoded, field_name="evidence JSON")
    except ValueError as exc:
        msg = "Persisted evidence JSON is not JSON-compatible"
        raise ToolSerializationError(msg) from exc
    return cast(JsonObject, decoded)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted evidence row failed validation: {model_type.__name__}"
        raise ToolSerializationError(msg) from exc


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
