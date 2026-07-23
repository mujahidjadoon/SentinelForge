"""State machine, run ID, and deterministic evaluator tests."""

from __future__ import annotations

import re

import pytest

from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.evaluation.task_success import evaluate_task_success
from sentinelforge.exceptions import InvalidRunTransitionError
from sentinelforge.models.enums import EvaluationStatus, RunStatus
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.runtime.state_machine import VALID_TRANSITIONS, transition_run_status
from tests.conftest import valid_task_payload


def test_run_id_generator_format_and_uniqueness() -> None:
    first = generate_run_id()
    second = generate_run_id()

    assert re.fullmatch(r"run-\d{8}t\d{6}z-[a-f0-9]{8}", first)
    assert first != second


def test_all_valid_transitions_pass() -> None:
    for current, targets in VALID_TRANSITIONS.items():
        for target in targets:
            assert transition_run_status(current, target) is target


def test_invalid_transition_fails() -> None:
    with pytest.raises(InvalidRunTransitionError):
        transition_run_status(RunStatus.CREATED, RunStatus.RUNNING)


def test_terminal_states_cannot_transition() -> None:
    for terminal in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.BLOCKED):
        with pytest.raises(InvalidRunTransitionError):
            transition_run_status(terminal, RunStatus.RUNNING)


def test_exact_output_passes() -> None:
    task = AgentTask.model_validate(valid_task_payload())
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    evaluation = evaluate_task_success(task, result)

    assert evaluation.status is EvaluationStatus.PASS
    assert evaluation.score == 1.0


def test_different_output_fails() -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": "different"}
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    evaluation = evaluate_task_success(task, result)

    assert evaluation.status is EvaluationStatus.FAIL
    assert evaluation.score == 0.0


def test_missing_expectation_returns_not_evaluated() -> None:
    payload = valid_task_payload()
    payload.pop("expected_output")
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    evaluation = evaluate_task_success(task, result)

    assert evaluation.status is EvaluationStatus.NOT_EVALUATED
    assert evaluation.score is None


def test_nested_structural_equality_works() -> None:
    payload = valid_task_payload()
    payload["input"] = {"message": "Hello", "nested": {"a": [1, True, None]}}
    payload["expected_output"] = {"message": "Hello"}
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    evaluation = evaluate_task_success(task, result)

    assert evaluation.status is EvaluationStatus.PASS


def test_type_differences_remain_meaningful() -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": 123}
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    evaluation = evaluate_task_success(task, result)

    assert evaluation.status is EvaluationStatus.FAIL
