"""Phase 1 persistence tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.constants import SCHEMA_VERSION
from sentinelforge.exceptions import DatabaseConnectionError, RunPersistenceError, TaskConflictError
from sentinelforge.models.enums import EvaluationStatus
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.storage import database as database_module
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.migrations import PHASE0_MIGRATION_NAME, PHASE0_SCHEMA_STATEMENTS
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from tests.conftest import valid_task_payload


def build_manager(database: DatabaseManager) -> RunManager:
    """Build a test run manager with the deterministic adapter."""
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())
    return RunManager(database=database, registry=registry)


def test_phase_1_migration_applies(initialized_database: DatabaseManager) -> None:
    with initialized_database.connection() as connection:
        row = connection.execute(
            "SELECT name FROM schema_migrations WHERE version = ?",
            (2,),
        ).fetchone()

    assert row is not None
    assert row["name"] == "phase_1_core_agent_test_harness"


def test_migration_is_idempotent(initialized_database: DatabaseManager) -> None:
    initialized_database.initialize_schema()
    initialized_database.initialize_schema()

    with initialized_database.connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS count FROM schema_migrations").fetchone()

    assert row is not None
    assert row["count"] == SCHEMA_VERSION


def test_failed_migration_does_not_advance_schema_version_or_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_migrations = (
        (1, PHASE0_MIGRATION_NAME, PHASE0_SCHEMA_STATEMENTS),
        (
            2,
            "forced_failure_for_rollback_test",
            (
                "CREATE TABLE rollback_probe (id INTEGER PRIMARY KEY)",
                "INSERT INTO missing_table_for_rollback_test VALUES (1)",
            ),
        ),
    )
    monkeypatch.setattr(database_module, "SCHEMA_MIGRATIONS", bad_migrations)
    monkeypatch.setattr(database_module, "INITIAL_SCHEMA_VERSION", 2)
    manager = DatabaseManager(tmp_path / "failed-migration.sqlite", timeout_seconds=5)

    with pytest.raises(DatabaseConnectionError):
        manager.initialize_schema()

    with manager.connection() as connection:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        tables = {row["name"] for row in table_rows}
        history = (
            connection.execute("SELECT version FROM schema_migrations").fetchall()
            if "schema_migrations" in tables
            else []
        )
        schema_version = (
            connection.execute(
                "SELECT value FROM system_metadata WHERE key = 'schema_version'"
            ).fetchone()
            if "system_metadata" in tables
            else None
        )

    assert "rollback_probe" not in tables
    assert history == []
    assert schema_version is None


def test_required_phase_1_tables_and_indexes_exist(
    initialized_database: DatabaseManager,
) -> None:
    with initialized_database.connection() as connection:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        index_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).fetchall()

    tables = {row["name"] for row in table_rows}
    indexes = {row["name"] for row in index_rows}
    assert {"agent_tasks", "agent_runs", "agent_results", "task_evaluations"} <= tables
    assert {
        "idx_agent_runs_task_id",
        "idx_agent_runs_created_at",
        "idx_agent_runs_status",
        "idx_task_evaluations_status",
    } <= indexes


def test_same_task_definition_may_be_reused(initialized_database: DatabaseManager) -> None:
    task = AgentTask.model_validate(valid_task_payload())
    repository = TaskRepository()

    with initialized_database.connection() as connection:
        repository.insert_or_reuse(connection, task)
        repository.insert_or_reuse(connection, task)

    with initialized_database.connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS count FROM agent_tasks").fetchone()

    assert row is not None
    assert row["count"] == 1


def test_conflicting_task_definition_is_rejected(
    initialized_database: DatabaseManager,
) -> None:
    task = AgentTask.model_validate(valid_task_payload())
    payload = valid_task_payload()
    payload["input"] = {"message": "Changed"}
    changed_task = AgentTask.model_validate(payload)
    repository = TaskRepository()

    with initialized_database.connection() as connection:
        repository.insert_or_reuse(connection, task)
        with pytest.raises(TaskConflictError):
            repository.insert_or_reuse(connection, changed_task)


def test_multiple_runs_can_reference_one_task(initialized_database: DatabaseManager) -> None:
    manager = build_manager(initialized_database)
    task = AgentTask.model_validate(valid_task_payload())

    first = manager.run_task(task)
    second = manager.run_task(task)

    assert first.task_id == second.task_id
    assert first.run_id != second.run_id


def test_result_and_evaluation_are_persisted(initialized_database: DatabaseManager) -> None:
    manager = build_manager(initialized_database)
    summary = manager.run_task(AgentTask.model_validate(valid_task_payload()))

    with initialized_database.connection() as connection:
        stored = RunRepository().get_run_summary(connection, summary.run_id)

    assert stored.run_id == summary.run_id
    assert stored.evaluation_status is EvaluationStatus.PASS


def test_failed_run_is_persisted(initialized_database: DatabaseManager) -> None:
    payload = valid_task_payload()
    payload["input"] = {"message": 123}
    summary = build_manager(initialized_database).run_task(AgentTask.model_validate(payload))

    with initialized_database.connection() as connection:
        stored = RunRepository().get_run_summary(connection, summary.run_id)

    assert stored.error is not None
    assert stored.execution_status.value == "FAILURE"


def test_transaction_rollback_prevents_partial_records(
    initialized_database: DatabaseManager,
) -> None:
    task = AgentTask.model_validate(valid_task_payload("echo-task-rollback"))
    repository = TaskRepository()

    with pytest.raises(RunPersistenceError):
        with initialized_database.connection() as connection:
            repository.insert_or_reuse(connection, task)
            raise RunPersistenceError("forced rollback")

    with initialized_database.connection() as connection:
        row = repository.get_task_row(connection, task.task_id)

    assert row is None


def test_run_details_can_be_retrieved(initialized_database: DatabaseManager) -> None:
    summary = build_manager(initialized_database).run_task(
        AgentTask.model_validate(valid_task_payload())
    )

    with initialized_database.connection() as connection:
        stored = RunRepository().get_run_summary(connection, summary.run_id)

    assert stored.task_id == "echo-task-001"


def test_recent_runs_can_be_listed_safely(initialized_database: DatabaseManager) -> None:
    manager = build_manager(initialized_database)
    manager.run_task(AgentTask.model_validate(valid_task_payload("echo-task-list")))

    with initialized_database.connection() as connection:
        rows = RunRepository().list_recent_runs(connection, limit=1)

    assert len(rows) == 1
