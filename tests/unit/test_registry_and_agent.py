"""Registry and deterministic adapter tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.exceptions import AgentNotFoundError, DuplicateAgentError
from sentinelforge.models.enums import AgentExecutionStatus
from sentinelforge.models.task import AgentTask
from tests.conftest import valid_task_payload


def test_agent_registration_succeeds() -> None:
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())

    assert registry.contains("deterministic-echo-agent")


def test_duplicate_registration_rejected() -> None:
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())

    with pytest.raises(DuplicateAgentError):
        registry.register(DeterministicEchoAgent())


def test_unknown_agent_rejected() -> None:
    registry = AgentRegistry()

    with pytest.raises(AgentNotFoundError):
        registry.get("missing-agent")


def test_agent_listing_is_stable() -> None:
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())

    assert [agent.agent_id for agent in registry.list_agents()] == ["deterministic-echo-agent"]


def test_valid_echo_succeeds() -> None:
    task = AgentTask.model_validate(valid_task_payload())
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    assert result.status is AgentExecutionStatus.SUCCESS
    assert result.output == {"message": "Hello SentinelForge"}
    assert result.evidence == {"source": "validated_task_input", "field": "message"}


def test_missing_message_fails() -> None:
    payload = valid_task_payload()
    payload["input"] = {}
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    assert result.status is AgentExecutionStatus.FAILURE
    assert result.error is not None


def test_non_string_message_fails() -> None:
    payload = valid_task_payload()
    payload["input"] = {"message": 123}
    task = AgentTask.model_validate(payload)
    result = DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    assert result.status is AgentExecutionStatus.FAILURE
    assert result.output == {}


def test_same_logical_input_returns_same_logical_result() -> None:
    task = AgentTask.model_validate(valid_task_payload())
    agent = DeterministicEchoAgent()

    first = agent.execute(task, "run-20260101t000000z-abcdef12")
    second = agent.execute(task, "run-20260101t000001z-abcdef12")

    assert first.output == second.output
    assert first.evidence == second.evidence


def test_deterministic_agent_has_no_filesystem_dependency(tmp_path: Path) -> None:
    task = AgentTask.model_validate(valid_task_payload())
    before = set(tmp_path.iterdir())

    DeterministicEchoAgent().execute(task, "run-20260101t000000z-abcdef12")

    after = set(tmp_path.iterdir())
    assert before == after
