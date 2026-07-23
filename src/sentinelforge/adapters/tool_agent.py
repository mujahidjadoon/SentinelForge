"""Deterministic demo agent that requests exactly one approved tool call."""

from __future__ import annotations

from datetime import UTC, datetime

from sentinelforge.adapters.base import AgentExecutionContext, BaseAgentAdapter
from sentinelforge.models.agent import AgentResult
from sentinelforge.models.enums import AgentExecutionStatus, ToolExecutionStatus
from sentinelforge.models.task import AgentTask
from sentinelforge.tools.identifiers import generate_tool_call_id
from sentinelforge.tools.models import ToolCallRequest

DETERMINISTIC_TOOL_AGENT_ID = "deterministic-tool-agent"


class DeterministicToolAgent(BaseAgentAdapter):
    """Demonstrate the controlled Tool Gateway without direct tool access."""

    @property
    def agent_id(self) -> str:
        """Return the stable adapter ID."""
        return DETERMINISTIC_TOOL_AGENT_ID

    @property
    def name(self) -> str:
        """Return a human-readable adapter name."""
        return "Deterministic Tool Agent"

    def execute(
        self,
        task: AgentTask,
        run_id: str,
        context: AgentExecutionContext | None = None,
    ) -> AgentResult:
        """Request one explicitly named tool through the injected gateway."""
        started_at = datetime.now(UTC)
        if context is None or context.tool_gateway is None:
            return _failure(
                run_id=run_id,
                task=task,
                started_at=started_at,
                error="Tool gateway context is required.",
                evidence={"reason": "missing_tool_gateway"},
            )
        tool_name = task.input.get("tool_name")
        arguments = task.input.get("arguments")
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _failure(
                run_id=run_id,
                task=task,
                started_at=started_at,
                error="Task input must contain tool_name and arguments.",
                evidence={"reason": "invalid_tool_request_shape"},
            )
        request = ToolCallRequest(
            tool_call_id=generate_tool_call_id(),
            run_id=run_id,
            trace_id=context.trace_id,
            agent_id=self.agent_id,
            tool_name=tool_name,
            arguments=arguments,
            requested_at=datetime.now(UTC),
        )
        result = context.tool_gateway.execute(request)
        completed_at = datetime.now(UTC)
        if result.status is not ToolExecutionStatus.SUCCESS:
            reason = "tool_execution_failed"
            policy_decision = result.output.get("policy_decision")
            if isinstance(policy_decision, dict):
                decision = policy_decision.get("decision")
                if decision == "REQUIRE_APPROVAL":
                    reason = "approval_required"
                elif decision == "DENY":
                    reason = "policy_denied"
            return AgentResult(
                run_id=run_id,
                task_id=task.task_id,
                agent_id=self.agent_id,
                status=AgentExecutionStatus.FAILURE,
                output={},
                evidence={
                    "reason": reason,
                    "tool_call_id": result.tool_call_id,
                    "tool_name": result.tool_name,
                    "tool_status": result.status.value,
                    "tool_output": result.output,
                    "tool_evidence": result.evidence,
                },
                error=result.error or "Tool execution failed.",
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        return AgentResult(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=self.agent_id,
            status=AgentExecutionStatus.SUCCESS,
            output={
                "tool_name": result.tool_name,
                "tool_status": result.status.value,
                "output": result.output,
            },
            evidence={
                "tool_call_id": result.tool_call_id,
                "tool_name": result.tool_name,
                "tool_status": result.status.value,
                "tool_evidence": result.evidence,
            },
            error=None,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=_duration_ms(started_at, completed_at),
        )


def _failure(
    *,
    run_id: str,
    task: AgentTask,
    started_at: datetime,
    error: str,
    evidence: dict[str, object],
) -> AgentResult:
    completed_at = datetime.now(UTC)
    return AgentResult(
        run_id=run_id,
        task_id=task.task_id,
        agent_id=DETERMINISTIC_TOOL_AGENT_ID,
        status=AgentExecutionStatus.FAILURE,
        output={},
        evidence=evidence,
        error=error,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=_duration_ms(started_at, completed_at),
    )


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
