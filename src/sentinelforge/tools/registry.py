"""Injected in-memory registry for approved built-in tools."""

from __future__ import annotations

from sentinelforge.exceptions import DuplicateToolError, ToolDisabledError, ToolNotFoundError
from sentinelforge.tools.base import BaseTool
from sentinelforge.tools.models import ToolDefinition, validate_tool_name


class ToolRegistry:
    """Small deterministic registry with no dynamic loading."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """Register one approved tool implementation."""
        tool_name = validate_tool_name(tool.definition.tool_name)
        if tool_name in self._tools:
            msg = f"Tool already registered: {tool_name}"
            raise DuplicateToolError(msg)
        self._tools[tool_name] = tool

    def get(self, tool_name: str) -> BaseTool:
        """Resolve an enabled registered tool for execution."""
        normalized = validate_tool_name(tool_name)
        try:
            tool = self._tools[normalized]
        except KeyError as exc:
            msg = f"Registered tool not found: {normalized}"
            raise ToolNotFoundError(msg) from exc
        if not tool.definition.enabled:
            msg = f"Registered tool is disabled: {normalized}"
            raise ToolDisabledError(msg)
        return tool

    def contains(self, tool_name: str) -> bool:
        """Return whether a tool name is registered."""
        try:
            normalized = validate_tool_name(tool_name)
        except ValueError:
            return False
        return normalized in self._tools

    def list_tools(self) -> list[BaseTool]:
        """Return registered tool implementations in stable order."""
        return [tool for _, tool in sorted(self._tools.items())]

    def list_definitions(self) -> list[ToolDefinition]:
        """Return tool definitions in stable order."""
        return [tool.definition for tool in self.list_tools()]
