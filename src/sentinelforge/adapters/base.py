"""Base contract for Phase 1 agent adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Protocol

from sentinelforge.models.agent import AgentResult
from sentinelforge.models.task import AgentTask
from sentinelforge.tools.models import ToolCallRequest, ToolCallResult


class AgentToolGateway(Protocol):
    """Narrow gateway interface that can be exposed to an agent adapter."""

    def execute(self, request: ToolCallRequest) -> ToolCallResult:
        """Execute one tool call through the controlled gateway."""


@dataclass(frozen=True)
class AgentExecutionContext:
    """Narrow per-run context exposed to agent adapters."""

    trace_id: str
    parent_span_id: str | None
    tool_gateway: AgentToolGateway | None = None


class BaseAgentAdapter(ABC):
    """Minimal synchronous adapter boundary for harnessed agents.

    Adapters receive only a validated AgentTask and generated run ID. They do
    not receive database handles, filesystem handles, network clients, shells,
    or project settings. This keeps Phase 1 framework-independent and prevents
    dynamic capabilities from being smuggled in through task input.
    """

    @property
    @abstractmethod
    def agent_id(self) -> str:
        """Return the stable normalized agent ID."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Return a human-readable adapter name."""

    @abstractmethod
    def execute(
        self,
        task: AgentTask,
        run_id: str,
        context: AgentExecutionContext | None = None,
    ) -> AgentResult:
        """Execute a validated task and return a validated result."""
