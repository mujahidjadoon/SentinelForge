"""Run manager lifecycle tests."""

from __future__ import annotations

import pytest

from sentinelforge.adapters.base import BaseAgentAdapter
from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.exceptions import RunPersistenceError
from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import AgentExecutionStatus, EvaluationStatus, RunStatus
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.run_repository import RunRepository
from tests.conftest import valid_task_payload


def registry_with(*agents: BaseAgentAdapter) -> AgentRegistry:
    """Build a registry with supplied adapters."""
    registry = AgentRegistry()
    for agent in agents:
        registry.register(agent)
    return registry


def test_passing_task_completes(initialized_database: DatabaseManager) -> None:
    manager = RunManager(
        database=initialized_database,
        registry=registry_with(DeterministicEchoAgent()),
    )

    summary = manager.run_task(AgentTask.model_validate(valid_task_payload()))

    assert summary.run_status is RunStatus.COMPLETED
    assert summary.execution_status is AgentExecutionStatus.SUCCESS
    assert summary.evaluation_status is EvaluationStatus.PASS


def test_evaluation_mismatch_completes_execution_but_fails_evaluation(
    initialized_database: DatabaseManager,
) -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": "wrong"}
    manager = RunManager(
        database=initialized_database,
        registry=registry_with(DeterministicEchoAgent()),
    )

    summary = manager.run_task(AgentTask.model_validate(payload))

    assert summary.run_status is RunStatus.COMPLETED
    assert summary.execution_status is AgentExecutionStatus.SUCCESS
    assert summary.evaluation_status is EvaluationStatus.FAIL
    assert summary.passed is False


def test_unknown_agent_produces_failed_run(initialized_database: DatabaseManager) -> None:
    payload = valid_task_payload()
    payload["agent_id"] = "unknown-agent"
    manager = RunManager(database=initialized_database, registry=registry_with())

    summary = manager.run_task(AgentTask.model_validate(payload))

    assert summary.run_status is RunStatus.FAILED
    assert summary.execution_status is AgentExecutionStatus.FAILURE
    assert "Registered agent not found" in (summary.error or "")


class RaisingAgent(BaseAgentAdapter):
    """Adapter used to verify exception-to-failed-run behavior."""

    @property
    def agent_id(self) -> str:
        return "raising-agent"

    @property
    def name(self) -> str:
        return "Raising Agent"

    def execute(
        self,
        task: AgentTask,
        run_id: str,
        context: object | None = None,
    ) -> AgentResult:
        _ = task, run_id, context
        raise RuntimeError("secret-ish internal detail")


def test_adapter_failure_produces_auditable_failed_run(
    initialized_database: DatabaseManager,
) -> None:
    payload = valid_task_payload()
    payload["agent_id"] = "raising-agent"
    manager = RunManager(database=initialized_database, registry=registry_with(RaisingAgent()))

    summary = manager.run_task(AgentTask.model_validate(payload))

    with initialized_database.connection() as connection:
        events = connection.execute(
            "SELECT event_type FROM audit_events WHERE details_json LIKE ?",
            (f"%{summary.run_id}%",),
        ).fetchall()
    event_types = {row["event_type"] for row in events}
    assert "run.failed" in event_types
    assert summary.error == "Agent adapter raised RuntimeError."


class FailingRunRepository(RunRepository):
    """Repository that fails before a run can be reported successful."""

    def create_run(self, connection: object, record: object) -> None:
        raise RunPersistenceError("forced persistence failure")


def test_persistence_failure_does_not_report_success(
    initialized_database: DatabaseManager,
) -> None:
    manager = RunManager(
        database=initialized_database,
        registry=registry_with(DeterministicEchoAgent()),
        run_repository=FailingRunRepository(),
    )

    with pytest.raises(RunPersistenceError):
        manager.run_task(AgentTask.model_validate(valid_task_payload()))


def test_repeated_runs_receive_different_run_ids(
    initialized_database: DatabaseManager,
) -> None:
    manager = RunManager(
        database=initialized_database,
        registry=registry_with(DeterministicEchoAgent()),
    )
    task = AgentTask.model_validate(valid_task_payload())

    first = manager.run_task(task)
    second = manager.run_task(task)

    assert first.run_id != second.run_id


def test_summary_distinguishes_execution_and_evaluation(
    initialized_database: DatabaseManager,
) -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": "not the same"}
    manager = RunManager(
        database=initialized_database,
        registry=registry_with(DeterministicEchoAgent()),
    )

    summary = manager.run_task(AgentTask.model_validate(payload))

    assert summary.execution_status is AgentExecutionStatus.SUCCESS
    assert summary.evaluation_status is EvaluationStatus.FAIL
    assert summary.run_status is RunStatus.COMPLETED
