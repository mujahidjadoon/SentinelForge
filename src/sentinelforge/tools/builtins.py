"""Built-in controlled tool registration."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.tools.base import BaseTool
from sentinelforge.tools.calculator import CalculatorTool
from sentinelforge.tools.document_search import DocumentSearchTool
from sentinelforge.tools.file_read import FileReadTool
from sentinelforge.tools.registry import ToolRegistry


def builtin_tools() -> list[BaseTool]:
    """Return the exact Phase 3 built-in tools."""
    return [CalculatorTool(), FileReadTool(), DocumentSearchTool()]


def build_builtin_tool_registry() -> ToolRegistry:
    """Build a fresh injected registry with built-in tools only."""
    registry = ToolRegistry()
    for tool in builtin_tools():
        registry.register(tool)
    return registry


def register_builtin_tool_definitions(
    connection: sqlite3.Connection,
    *,
    timestamp: datetime,
) -> None:
    """Persist current built-in tool metadata without changing historical calls."""
    repository = ToolRepository()
    for tool in builtin_tools():
        repository.register_definition(connection, tool.definition, timestamp=timestamp)
