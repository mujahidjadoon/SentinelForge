"""Phase 1 domain model tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import AgentExecutionStatus, EvaluationStatus, RunStatus
from sentinelforge.models.evaluation import TaskEvaluation
from sentinelforge.models.run import RunRecord
from sentinelforge.models.task import AgentTask
from tests.conftest import valid_task_payload


def test_valid_task_accepted() -> None:
    task = AgentTask.model_validate(valid_task_payload())

    assert task.task_id == "echo-task-001"
    assert task.created_at.tzinfo is not None


def test_empty_task_id_rejected() -> None:
    payload = valid_task_payload()
    payload["task_id"] = ""

    with pytest.raises(ValidationError):
        AgentTask.model_validate(payload)


def test_empty_agent_id_rejected() -> None:
    payload = valid_task_payload()
    payload["agent_id"] = " "

    with pytest.raises(ValidationError):
        AgentTask.model_validate(payload)


def test_unknown_fields_rejected() -> None:
    payload = valid_task_payload()
    payload["unexpected"] = "nope"

    with pytest.raises(ValidationError):
        AgentTask.model_validate(payload)


def test_invalid_timestamp_rejected() -> None:
    payload = valid_task_payload()
    payload["created_at"] = "2026-01-01T00:00:00"

    with pytest.raises(ValidationError):
        AgentTask.model_validate(payload)


def test_non_json_compatible_input_rejected() -> None:
    payload = valid_task_payload()
    payload["input"] = {"message": object()}

    with pytest.raises(ValidationError):
        AgentTask.model_validate(payload)


def test_successful_result_with_error_rejected() -> None:
    started_at = datetime.now(UTC)

    with pytest.raises(ValidationError):
        AgentResult(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=AgentExecutionStatus.SUCCESS,
            output={"message": "Hello"},
            evidence={},
            error="should not be here",
            started_at=started_at,
            completed_at=started_at,
            duration_ms=0,
        )


def test_failed_result_without_error_rejected() -> None:
    started_at = datetime.now(UTC)

    with pytest.raises(ValidationError):
        AgentResult(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=AgentExecutionStatus.FAILURE,
            output={},
            evidence={},
            error=None,
            started_at=started_at,
            completed_at=started_at,
            duration_ms=0,
        )


def test_negative_duration_rejected() -> None:
    started_at = datetime.now(UTC)

    with pytest.raises(ValidationError):
        AgentResult(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=AgentExecutionStatus.SUCCESS,
            output={},
            evidence={},
            error=None,
            started_at=started_at,
            completed_at=started_at,
            duration_ms=-1,
        )


def test_completed_time_before_start_rejected() -> None:
    started_at = datetime.now(UTC)

    with pytest.raises(ValidationError):
        AgentResult(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=AgentExecutionStatus.SUCCESS,
            output={},
            evidence={},
            error=None,
            started_at=started_at,
            completed_at=started_at - timedelta(seconds=1),
            duration_ms=0,
        )


def test_failed_run_requires_reason() -> None:
    with pytest.raises(ValidationError):
        RunRecord(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=RunStatus.FAILED,
            created_at=datetime.now(UTC),
        )


def test_not_evaluated_requires_null_pass_and_score() -> None:
    with pytest.raises(ValidationError):
        TaskEvaluation(
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            passed=False,
            status=EvaluationStatus.NOT_EVALUATED,
            score=0.0,
            reason="No expectation",
            expected_output=None,
            actual_output={},
            evaluated_at=datetime.now(UTC),
        )
