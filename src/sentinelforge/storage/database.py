"""Lightweight SQLite database manager."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.constants import APP_NAME, APP_VERSION
from sentinelforge.exceptions import DatabaseConnectionError, DatabaseError
from sentinelforge.models.enums import AuditEventType, Severity
from sentinelforge.storage.migrations import (
    INITIAL_SCHEMA_VERSION,
    SCHEMA_MIGRATIONS,
)


@dataclass(frozen=True)
class DatabaseStatus:
    """Database status details used by the CLI."""

    path: Path
    connected: bool
    journal_mode: str
    foreign_keys_enabled: bool
    schema_version: str
    migration_count: int


def utc_iso_now() -> str:
    """Return an ISO-8601 UTC timestamp suitable for SQLite text storage."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DatabaseManager:
    """Small SQLite manager with explicit schema initialization."""

    def __init__(self, path: Path, timeout_seconds: int) -> None:
        self.path = path
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_settings(cls, settings: SentinelForgeSettings) -> DatabaseManager:
        """Build a database manager from typed settings."""
        return cls(settings.database.path, settings.database.timeout_seconds)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Open a configured SQLite connection and commit or roll back safely."""
        try:
            connection = sqlite3.connect(self.path, timeout=self.timeout_seconds)
        except sqlite3.Error as exc:
            msg = f"Could not connect to SQLite database: {self.path}"
            raise DatabaseConnectionError(msg) from exc

        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {self.timeout_seconds * 1000}")
            connection.execute("PRAGMA journal_mode = WAL")
            yield connection
        except sqlite3.Error as exc:
            connection.rollback()
            msg = f"SQLite operation failed for database: {self.path}"
            raise DatabaseConnectionError(msg) from exc
        except Exception:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def initialize_schema(
        self,
        *,
        application_name: str = APP_NAME,
        application_version: str = APP_VERSION,
    ) -> None:
        """Create all known schema migrations and metadata idempotently."""
        timestamp = utc_iso_now()
        with self.connection() as connection:
            for version, name, statements in SCHEMA_MIGRATIONS:
                for statement in statements:
                    connection.execute(statement)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations (version, name, applied_at)
                    VALUES (?, ?, ?)
                    """,
                    (version, name, timestamp),
                )

            self._upsert_metadata(connection, "application_name", application_name, timestamp)
            self._upsert_metadata(connection, "application_version", application_version, timestamp)
            self._upsert_metadata(
                connection,
                "schema_version",
                str(INITIAL_SCHEMA_VERSION),
                timestamp,
            )

    def insert_audit_event(
        self,
        *,
        event_type: AuditEventType,
        severity: Severity,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> int:
        """Insert an audit event and return its database identifier."""
        details_json = json.dumps(details or {}, sort_keys=True, separators=(",", ":"))
        with self.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO audit_events (event_type, severity, message, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_type.value, severity.value, message, details_json, utc_iso_now()),
            )
            if cursor.lastrowid is None:
                msg = "SQLite did not return an audit event id"
                raise DatabaseError(msg)
            return cursor.lastrowid

    def fetch_audit_events(self) -> list[sqlite3.Row]:
        """Return audit events ordered by insertion id."""
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT id, event_type, severity, message, details_json, created_at
                FROM audit_events
                ORDER BY id
                """
            ).fetchall()
        return list(rows)

    def status(self) -> DatabaseStatus:
        """Collect database connectivity and schema status details."""
        with self.connection() as connection:
            journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
            foreign_keys_enabled = bool(connection.execute("PRAGMA foreign_keys").fetchone()[0])
            schema_version = self._read_metadata(connection, "schema_version") or "uninitialized"
            migration_count = self._count_migrations(connection)

        return DatabaseStatus(
            path=self.path,
            connected=True,
            journal_mode=journal_mode,
            foreign_keys_enabled=foreign_keys_enabled,
            schema_version=schema_version,
            migration_count=migration_count,
        )

    @staticmethod
    def _upsert_metadata(
        connection: sqlite3.Connection,
        key: str,
        value: str,
        updated_at: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO system_metadata (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, updated_at),
        )

    @staticmethod
    def _read_metadata(connection: sqlite3.Connection, key: str) -> str | None:
        try:
            row = connection.execute(
                "SELECT value FROM system_metadata WHERE key = ?",
                (key,),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
        return None if row is None else str(row["value"])

    @staticmethod
    def _count_migrations(connection: sqlite3.Connection) -> int:
        try:
            row = connection.execute("SELECT COUNT(*) AS count FROM schema_migrations").fetchone()
        except sqlite3.OperationalError:
            return 0
        if row is None:
            msg = "Could not read schema migration count"
            raise DatabaseError(msg)
        return int(row["count"])
