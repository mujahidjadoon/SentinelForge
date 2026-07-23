"""Persistence for Phase 7 build candidates."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    BuildCandidateNotFoundError,
    BuildCandidatePersistenceError,
)
from sentinelforge.models.enums import BuildCandidateStatus
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.releases.models import BuildCandidate

ModelT = TypeVar("ModelT")


class BuildCandidateRepository:
    """Persist immutable build-candidate records."""

    def create(self, connection: sqlite3.Connection, candidate: BuildCandidate) -> None:
        """Insert a build candidate."""
        try:
            connection.execute(
                """
                INSERT INTO build_candidates (
                    build_candidate_id, name, version, description, status,
                    sentinelforge_version, database_schema_version,
                    environment_fingerprint, configuration_fingerprint,
                    policy_set_id, policy_version, policy_hash, source_reference,
                    created_by, created_at, content_hash, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _candidate_values(candidate),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create build candidate: {candidate.build_candidate_id}"
            raise BuildCandidatePersistenceError(msg) from exc

    def get(self, connection: sqlite3.Connection, build_candidate_id: str) -> BuildCandidate:
        """Return one build candidate."""
        row = self._get_row(connection, "build_candidate_id = ?", (build_candidate_id,))
        if row is None:
            msg = f"Build candidate not found: {build_candidate_id}"
            raise BuildCandidateNotFoundError(msg)
        return _candidate_from_row(row)

    def get_by_hash(
        self,
        connection: sqlite3.Connection,
        content_hash: str,
    ) -> BuildCandidate | None:
        """Return an existing semantic duplicate candidate, if present."""
        row = self._get_row(connection, "content_hash = ?", (content_hash,))
        return None if row is None else _candidate_from_row(row)

    def list(self, connection: sqlite3.Connection, *, limit: int) -> list[BuildCandidate]:
        """Return recent build candidates."""
        try:
            rows = connection.execute(
                """
                SELECT build_candidate_id, name, version, description, status,
                       sentinelforge_version, database_schema_version,
                       environment_fingerprint, configuration_fingerprint,
                       policy_set_id, policy_version, policy_hash, source_reference,
                       created_by, created_at, content_hash, metadata_json
                FROM build_candidates
                ORDER BY created_at DESC, build_candidate_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list build candidates"
            raise BuildCandidatePersistenceError(msg) from exc
        return [_candidate_from_row(row) for row in rows]

    def mark_ready(
        self,
        connection: sqlite3.Connection,
        build_candidate_id: str,
    ) -> BuildCandidate:
        """Transition a created candidate to ready without changing immutable content."""
        try:
            connection.execute(
                """
                UPDATE build_candidates
                SET status = ?
                WHERE build_candidate_id = ? AND status = ?
                """,
                (
                    BuildCandidateStatus.READY.value,
                    build_candidate_id,
                    BuildCandidateStatus.CREATED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not mark build candidate ready: {build_candidate_id}"
            raise BuildCandidatePersistenceError(msg) from exc
        return self.get(connection, build_candidate_id)

    def update_status(
        self,
        connection: sqlite3.Connection,
        build_candidate_id: str,
        status: BuildCandidateStatus,
    ) -> None:
        """Update only the candidate lifecycle status."""
        try:
            connection.execute(
                "UPDATE build_candidates SET status = ? WHERE build_candidate_id = ?",
                (status.value, build_candidate_id),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update build candidate status: {build_candidate_id}"
            raise BuildCandidatePersistenceError(msg) from exc

    def _get_row(
        self,
        connection: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                f"""
                SELECT build_candidate_id, name, version, description, status,
                       sentinelforge_version, database_schema_version,
                       environment_fingerprint, configuration_fingerprint,
                       policy_set_id, policy_version, policy_hash, source_reference,
                       created_by, created_at, content_hash, metadata_json
                FROM build_candidates
                WHERE {where}
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = "Could not read build candidate"
            raise BuildCandidatePersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)


def _candidate_values(candidate: BuildCandidate) -> tuple[object, ...]:
    return (
        candidate.build_candidate_id,
        candidate.name,
        candidate.version,
        candidate.description,
        candidate.status.value,
        candidate.sentinelforge_version,
        candidate.database_schema_version,
        candidate.environment_fingerprint,
        candidate.configuration_fingerprint,
        candidate.policy_set_id,
        candidate.policy_version,
        candidate.policy_hash,
        candidate.source_reference,
        candidate.created_by,
        _datetime_text_required(candidate.created_at),
        candidate.content_hash,
        json_dumps_canonical(candidate.metadata),
    )


def _candidate_from_row(row: sqlite3.Row) -> BuildCandidate:
    return _validated(
        BuildCandidate,
        {
            "build_candidate_id": row["build_candidate_id"],
            "name": row["name"],
            "version": row["version"],
            "description": row["description"],
            "status": BuildCandidateStatus(row["status"]),
            "sentinelforge_version": row["sentinelforge_version"],
            "database_schema_version": row["database_schema_version"],
            "environment_fingerprint": row["environment_fingerprint"],
            "configuration_fingerprint": row["configuration_fingerprint"],
            "policy_set_id": row["policy_set_id"],
            "policy_version": row["policy_version"],
            "policy_hash": row["policy_hash"],
            "source_reference": row["source_reference"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "content_hash": row["content_hash"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _json_object(value: str) -> JsonObject:
    decoded = json.loads(value)
    ensure_json_compatible(decoded, field_name="candidate JSON")
    if not isinstance(decoded, dict):
        msg = "Persisted candidate JSON must be an object"
        raise BuildCandidatePersistenceError(msg)
    return cast(JsonObject, decoded)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted build-candidate row failed validation: {model_type.__name__}"
        raise BuildCandidatePersistenceError(msg) from exc


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
