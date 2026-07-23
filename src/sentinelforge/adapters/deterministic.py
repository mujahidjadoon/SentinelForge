"""Deterministic built-in demo agent for validating the harness."""

from __future__ import annotations

from datetime import UTC, datetime

from sentinelforge.adapters.base import AgentExecutionContext, BaseAgentAdapter
from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import AgentExecutionStatus
from sentinelforge.models.task import AgentTask

DETERMINISTIC_ECHO_AGENT_ID = "deterministic-echo-agent"


class DeterministicEchoAgent(BaseAgentAdapter):
    """Echo a string message from validated task input without external effects."""

    @property
    def agent_id(self) -> str:
        """Return the stable adapter ID."""
        return DETERMINISTIC_ECHO_AGENT_ID

    @property
    def name(self) -> str:
        """Return a human-readable adapter name."""
        return "Deterministic Echo Agent"

    def execute(
        self,
        task: AgentTask,
        run_id: str,
        context: AgentExecutionContext | None = None,
    ) -> AgentResult:
        """Return input.message as output.message, or a deterministic failure."""
        _ = context
        started_at = datetime.now(UTC)
        message = task.input.get("message")
        if not isinstance(message, str):
            completed_at = datetime.now(UTC)
            return AgentResult(
                run_id=run_id,
                task_id=task.task_id,
                agent_id=self.agent_id,
                status=AgentExecutionStatus.FAILURE,
                output={},
                evidence={
                    "source": "validated_task_input",
                    "field": "message",
                    "requirement": "message must be a string",
                },
                error="Task input must contain a string field named 'message'.",
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )

        completed_at = datetime.now(UTC)
        return AgentResult(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=self.agent_id,
            status=AgentExecutionStatus.SUCCESS,
            output={"message": message},
            evidence={"source": "validated_task_input", "field": "message"},
            error=None,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=_duration_ms(started_at, completed_at),
        )


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    """Return non-negative millisecond duration."""
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
