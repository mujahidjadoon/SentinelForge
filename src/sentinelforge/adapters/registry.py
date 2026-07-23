"""In-memory agent registry with no global mutable state."""

from __future__ import annotations

from dataclasses import dataclass

from sentinelforge.adapters.base import BaseAgentAdapter
from sentinelforge.exceptions import AgentNotFoundError, DuplicateAgentError
from sentinelforge.models.common import validate_safe_identifier


@dataclass(frozen=True)
class RegisteredAgent:
    """Public description of a registered agent adapter."""

    agent_id: str
    name: str


class AgentRegistry:
    """A small injected registry for available agent adapters."""

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgentAdapter] = {}

    def register(self, adapter: BaseAgentAdapter) -> None:
        """Register one adapter, rejecting duplicate or unsafe IDs."""
        agent_id = normalize_agent_id(adapter.agent_id)
        if agent_id in self._agents:
            msg = f"Agent already registered: {agent_id}"
            raise DuplicateAgentError(msg)
        self._agents[agent_id] = adapter

    def get(self, agent_id: str) -> BaseAgentAdapter:
        """Return a registered adapter or raise a clear lookup error."""
        normalized = normalize_agent_id(agent_id)
        try:
            return self._agents[normalized]
        except KeyError as exc:
            msg = f"Registered agent not found: {normalized}"
            raise AgentNotFoundError(msg) from exc

    def contains(self, agent_id: str) -> bool:
        """Return whether the normalized agent ID is registered."""
        try:
            normalized = normalize_agent_id(agent_id)
        except ValueError:
            return False
        return normalized in self._agents

    def list_agents(self) -> list[RegisteredAgent]:
        """Return registered agents in stable sorted order."""
        return [
            RegisteredAgent(agent_id=agent_id, name=adapter.name)
            for agent_id, adapter in sorted(self._agents.items())
        ]


def normalize_agent_id(agent_id: str) -> str:
    """Normalize and validate agent IDs."""
    normalized = agent_id.strip().lower()
    return validate_safe_identifier(normalized, field_name="agent_id")
