"""Base contract for controlled built-in tools."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from sentinelforge.config.models import (
    CalculatorToolSettings,
    DocumentSearchToolSettings,
    FileReadToolSettings,
)
from sentinelforge.tools.models import ToolDefinition, ToolExecutionOutput


@dataclass(frozen=True)
class ToolExecutionContext:
    """Narrow execution context exposed to built-in tools."""

    run_id: str
    trace_id: str
    agent_id: str
    project_root: Path
    allowed_read_roots: tuple[Path, ...]
    calculator: CalculatorToolSettings
    file_read: FileReadToolSettings
    document_search: DocumentSearchToolSettings


class BaseTool(ABC):
    """Synchronous boundary for approved deterministic tools."""

    @property
    @abstractmethod
    def definition(self) -> ToolDefinition:
        """Return static tool metadata."""

    @property
    @abstractmethod
    def argument_model(self) -> type[BaseModel]:
        """Return the strict Pydantic argument model."""

    @abstractmethod
    def execute(
        self,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> ToolExecutionOutput:
        """Execute the tool using only the narrow context."""
