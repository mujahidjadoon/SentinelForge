"""Tests for SQLite foundation behavior."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
import yaml

from sentinelforge.config.loader import load_settings
from sentinelforge.constants import SCHEMA_VERSION
from sentinelforge.models.enums import AuditEventType, Severity
from sentinelforge.storage.database import DatabaseManager


def valid_config() -> dict[str, Any]:
    """Return a complete valid Phase 0 config mapping."""
    return {
        "application": {
            "name": "SentinelForge",
            "version": "0.1.0",
            "environment": "test",
        },
        "paths": {
            "data_dir": "data",
            "logs_dir": "logs",
            "sandbox_dir": "sandbox",
            "reports_dir": "reports",
        },
        "database": {
            "path": "data/sentinelforge.db",
            "timeout_seconds": 5,
        },
        "logging": {
            "level": "INFO",
            "console_enabled": False,
            "file_enabled": True,
            "file_path": "logs/sentinelforge.log",
        },
        "security": {
            "local_only": True,
            "original_files_read_only": True,
            "deletion_blocked": True,
            "unrestricted_shell_blocked": True,
            "restrict_writes_to_project": True,
            "require_approval_for_sensitive_actions": True,
        },
    }


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DatabaseManager:
    """Create an initialized test database in a temporary project root."""
    for key in list(__import__("os").environ):
        if key.startswith("SENTINELFORGE_"):
            monkeypatch.delenv(key, raising=False)
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / "application.yaml").write_text(yaml.safe_dump(valid_config()), encoding="utf-8")
    settings = load_settings(tmp_path)
    manager = DatabaseManager.from_settings(settings)
    manager.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    return manager


def test_database_initializes(database: DatabaseManager) -> None:
    assert database.path.is_file()


def test_initialization_is_idempotent(database: DatabaseManager) -> None:
    database.initialize_schema()
    database.initialize_schema()

    with database.connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS count FROM schema_migrations").fetchone()

    assert row is not None
    assert row["count"] == SCHEMA_VERSION


def test_required_tables_exist(database: DatabaseManager) -> None:
    with database.connection() as connection:
        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    table_names = {row["name"] for row in rows}
    assert {
        "schema_migrations",
        "system_metadata",
        "audit_events",
        "agent_tasks",
        "agent_runs",
        "agent_results",
        "task_evaluations",
        "traces",
        "trace_spans",
        "trace_events",
        "policy_sets",
        "policy_rules",
        "policy_decisions",
        "approval_requests",
        "approval_decisions",
        "approval_executions",
        "evaluation_suites",
        "evaluation_runs",
        "evaluation_case_results",
        "evaluation_assertion_results",
        "baseline_snapshots",
        "regression_comparisons",
        "regression_case_comparisons",
        "build_candidates",
        "release_profiles",
        "release_profile_rules",
        "release_qualification_runs",
        "release_qualification_inputs",
        "release_qualification_rule_results",
        "release_qualification_manifests",
        "release_qualification_comparisons",
        "release_qualification_trace_events",
        "agent_profiles",
        "workflow_definitions",
        "workflow_tasks",
        "workflow_edges",
        "orchestration_runs",
        "orchestration_agent_tasks",
        "agent_task_attempts",
        "agent_messages",
        "orchestration_events",
        "orchestration_results",
    } <= table_names


def test_foreign_keys_are_enabled(database: DatabaseManager) -> None:
    with database.connection() as connection:
        row = connection.execute("PRAGMA foreign_keys").fetchone()

    assert row is not None
    assert row[0] == 1


def test_metadata_is_stored(database: DatabaseManager) -> None:
    with database.connection() as connection:
        rows = connection.execute("SELECT key, value FROM system_metadata").fetchall()

    metadata = {row["key"]: row["value"] for row in rows}
    assert metadata["application_name"] == "SentinelForge"
    assert metadata["application_version"] == "0.1.0"
    assert metadata["schema_version"] == str(SCHEMA_VERSION)


def test_migration_is_recorded(database: DatabaseManager) -> None:
    with database.connection() as connection:
        row = connection.execute(
            "SELECT version, name FROM schema_migrations WHERE version = ?",
            (1,),
        ).fetchone()

    assert row is not None
    assert row["name"] == "phase_0_project_foundation"

    with database.connection() as connection:
        phase7 = connection.execute(
            "SELECT version, name FROM schema_migrations WHERE version = ?",
            (8,),
        ).fetchone()

    assert phase7 is not None
    assert phase7["name"] == "phase_7_release_qualification_and_quality_gate"

    with database.connection() as connection:
        phase8 = connection.execute(
            "SELECT version, name FROM schema_migrations WHERE version = ?",
            (9,),
        ).fetchone()

    assert phase8 is not None
    assert phase8["name"] == "phase_8_controlled_multi_agent_orchestration"


def test_audit_event_can_be_inserted_and_read(database: DatabaseManager) -> None:
    event_id = database.insert_audit_event(
        event_type=AuditEventType.SYSTEM_INITIALIZED,
        severity=Severity.INFO,
        message="Test event",
        details={"source": "pytest"},
    )

    events = database.fetch_audit_events()

    assert event_id >= 1
    assert events[-1]["event_type"] == "system.initialized"
    assert events[-1]["severity"] == "info"
    assert events[-1]["message"] == "Test event"
    assert events[-1]["details_json"] == '{"source":"pytest"}'


def test_database_uses_parameterized_queries(database: DatabaseManager) -> None:
    with database.connection() as connection:
        row = connection.execute(
            "SELECT value FROM system_metadata WHERE key = ?",
            ("schema_version",),
        ).fetchone()

    assert isinstance(row, sqlite3.Row)
    assert row["value"] == str(SCHEMA_VERSION)
