"""Persistence for Phase 7 release profiles."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    ReleaseProfileInvalidError,
    ReleaseProfileNotFoundError,
    ReleaseProfilePersistenceError,
)
from sentinelforge.models.enums import (
    QualificationRuleSeverity,
    QualificationRuleType,
    ReleaseProfileStatus,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.releases.models import QualificationRule, ReleaseProfile

ModelT = TypeVar("ModelT")


class ReleaseProfileRepository:
    """Persist versioned release profile snapshots."""

    def upsert(
        self,
        connection: sqlite3.Connection,
        profile: ReleaseProfile,
        *,
        content_hash: str,
        source_path: str,
        loaded_at: datetime,
    ) -> None:
        """Insert a release profile or reject same-version content drift."""
        existing = self._get_profile_row(
            connection,
            profile_id=profile.profile_id,
            version=profile.version,
        )
        if existing is not None:
            if existing["content_hash"] != content_hash:
                msg = (
                    "Release profile version already exists with different content: "
                    f"{profile.profile_id} {profile.version}"
                )
                raise ReleaseProfileInvalidError(msg)
            return
        try:
            if profile.status is ReleaseProfileStatus.ACTIVE:
                connection.execute(
                    """
                    UPDATE release_profiles
                    SET status = ?
                    WHERE profile_id = ? AND status = ?
                    """,
                    (
                        ReleaseProfileStatus.SUPERSEDED.value,
                        profile.profile_id,
                        ReleaseProfileStatus.ACTIVE.value,
                    ),
                )
            connection.execute(
                """
                INSERT INTO release_profiles (
                    profile_id, version, name, description, status,
                    required_suites_json, required_pass_rate, allow_manual_review,
                    fail_on_rule_error, created_at, loaded_at, content_hash,
                    source_path, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile.profile_id,
                    profile.version,
                    profile.name,
                    profile.description,
                    profile.status.value,
                    json_dumps_canonical({"items": profile.required_suites}),
                    profile.required_pass_rate,
                    1 if profile.allow_manual_review else 0,
                    1 if profile.fail_on_rule_error else 0,
                    _datetime_text_required(profile.created_at),
                    _datetime_text_required(loaded_at),
                    content_hash,
                    source_path,
                    json_dumps_canonical(profile.metadata),
                ),
            )
            for index, rule in enumerate(profile.rules):
                connection.execute(
                    """
                    INSERT INTO release_profile_rules (
                        profile_id, profile_version, rule_id, rule_type,
                        description, severity, required, parameters_json,
                        review_on_failure, metadata_json, rule_order
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile.profile_id,
                        profile.version,
                        rule.rule_id,
                        rule.rule_type.value,
                        rule.description,
                        rule.severity.value,
                        1 if rule.required else 0,
                        json_dumps_canonical(rule.parameters),
                        1 if rule.review_on_failure else 0,
                        json_dumps_canonical(rule.metadata),
                        index,
                    ),
                )
        except sqlite3.Error as exc:
            msg = f"Could not persist release profile: {profile.profile_id}"
            raise ReleaseProfilePersistenceError(msg) from exc

    def get(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
        version: str | None = None,
    ) -> ReleaseProfile:
        """Return a persisted release profile."""
        if version is None:
            row = self._get_active_profile_row(connection, profile_id)
        else:
            row = self._get_profile_row(connection, profile_id=profile_id, version=version)
        if row is None:
            msg = f"Release profile not found: {profile_id}"
            raise ReleaseProfileNotFoundError(msg)
        rules = self.list_rules(connection, profile_id=row["profile_id"], version=row["version"])
        return _profile_from_row(row, rules)

    def list_profiles(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[ReleaseProfile]:
        """Return release profiles in deterministic order."""
        try:
            rows = connection.execute(
                """
                SELECT profile_id, version, name, description, status,
                       required_suites_json, required_pass_rate, allow_manual_review,
                       fail_on_rule_error, created_at, loaded_at, content_hash,
                       source_path, metadata_json
                FROM release_profiles
                ORDER BY profile_id, version
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list release profiles"
            raise ReleaseProfilePersistenceError(msg) from exc
        return [
            _profile_from_row(
                row,
                self.list_rules(connection, profile_id=row["profile_id"], version=row["version"]),
            )
            for row in rows
        ]

    def list_rules(
        self,
        connection: sqlite3.Connection,
        *,
        profile_id: str,
        version: str,
    ) -> list[QualificationRule]:
        """Return persisted profile rules in evaluation order."""
        try:
            rows = connection.execute(
                """
                SELECT rule_id, rule_type, description, severity, required,
                       parameters_json, review_on_failure, metadata_json, rule_order
                FROM release_profile_rules
                WHERE profile_id = ? AND profile_version = ?
                ORDER BY rule_order, rule_id
                """,
                (profile_id, version),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list release profile rules: {profile_id}"
            raise ReleaseProfilePersistenceError(msg) from exc
        return [_rule_from_row(row) for row in rows]

    def supersede(self, connection: sqlite3.Connection, profile_id: str, version: str) -> None:
        """Mark a profile version as superseded."""
        self._set_status(connection, profile_id, version, ReleaseProfileStatus.SUPERSEDED)

    def invalidate(self, connection: sqlite3.Connection, profile_id: str, version: str) -> None:
        """Mark a profile version as invalidated."""
        self._set_status(connection, profile_id, version, ReleaseProfileStatus.INVALIDATED)

    def _set_status(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
        version: str,
        status: ReleaseProfileStatus,
    ) -> None:
        try:
            connection.execute(
                """
                UPDATE release_profiles
                SET status = ?
                WHERE profile_id = ? AND version = ?
                """,
                (status.value, profile_id, version),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update release profile status: {profile_id}"
            raise ReleaseProfilePersistenceError(msg) from exc

    def _get_active_profile_row(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                """
                SELECT profile_id, version, name, description, status,
                       required_suites_json, required_pass_rate, allow_manual_review,
                       fail_on_rule_error, created_at, loaded_at, content_hash,
                       source_path, metadata_json
                FROM release_profiles
                WHERE profile_id = ? AND status = ?
                ORDER BY loaded_at DESC, version DESC
                LIMIT 1
                """,
                (profile_id, ReleaseProfileStatus.ACTIVE.value),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read release profile: {profile_id}"
            raise ReleaseProfilePersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _get_profile_row(
        self,
        connection: sqlite3.Connection,
        *,
        profile_id: str,
        version: str,
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                """
                SELECT profile_id, version, name, description, status,
                       required_suites_json, required_pass_rate, allow_manual_review,
                       fail_on_rule_error, created_at, loaded_at, content_hash,
                       source_path, metadata_json
                FROM release_profiles
                WHERE profile_id = ? AND version = ?
                """,
                (profile_id, version),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read release profile: {profile_id}"
            raise ReleaseProfilePersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)


def _profile_from_row(row: sqlite3.Row, rules: list[QualificationRule]) -> ReleaseProfile:
    return _validated(
        ReleaseProfile,
        {
            "profile_id": row["profile_id"],
            "version": row["version"],
            "name": row["name"],
            "description": row["description"],
            "status": ReleaseProfileStatus(row["status"]),
            "required_suites": _json_items(row["required_suites_json"]),
            "rules": rules,
            "required_pass_rate": row["required_pass_rate"],
            "allow_manual_review": bool(row["allow_manual_review"]),
            "fail_on_rule_error": bool(row["fail_on_rule_error"]),
            "created_at": row["created_at"],
            "content_hash": row["content_hash"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _rule_from_row(row: sqlite3.Row) -> QualificationRule:
    return _validated(
        QualificationRule,
        {
            "rule_id": row["rule_id"],
            "rule_type": QualificationRuleType(row["rule_type"]),
            "description": row["description"],
            "severity": QualificationRuleSeverity(row["severity"]),
            "required": bool(row["required"]),
            "parameters": _json_object(row["parameters_json"]),
            "review_on_failure": bool(row["review_on_failure"]),
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _json_object(value: str) -> JsonObject:
    decoded = json.loads(value)
    ensure_json_compatible(decoded, field_name="release profile JSON")
    if not isinstance(decoded, dict):
        msg = "Persisted release profile JSON must be an object"
        raise ReleaseProfilePersistenceError(msg)
    return cast(JsonObject, decoded)


def _json_items(value: str) -> list[str]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        msg = "Persisted release profile list is malformed"
        raise ReleaseProfilePersistenceError(msg)
    return items


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted release-profile row failed validation: {model_type.__name__}"
        raise ReleaseProfilePersistenceError(msg) from exc


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
