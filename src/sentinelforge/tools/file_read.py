"""Approved local text file read tool."""

from __future__ import annotations

from pydantic import BaseModel

from sentinelforge.models.enums import EvidenceType, ToolRiskLevel
from sentinelforge.tools.base import BaseTool, ToolExecutionContext
from sentinelforge.tools.evidence import build_evidence
from sentinelforge.tools.models import FileReadArguments, ToolDefinition, ToolExecutionOutput
from sentinelforge.tools.safety import read_text_checked, resolve_safe_text_file


class FileReadTool(BaseTool):
    """Read bounded text from explicitly approved local roots."""

    @property
    def definition(self) -> ToolDefinition:
        """Return static file-read metadata."""
        return ToolDefinition(
            tool_name="file.read",
            display_name="File Read",
            description="Read bounded text from approved project-local roots.",
            version="1.0.0",
            risk_level=ToolRiskLevel.MEDIUM,
            argument_schema_name="FileReadArguments",
            enabled=True,
            deterministic=True,
            read_only=True,
            requires_network=False,
            requires_approval=False,
            metadata={"phase": "3", "returns_content": True},
        )

    @property
    def argument_model(self) -> type[BaseModel]:
        """Return file-read argument schema."""
        return FileReadArguments

    def execute(
        self,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> ToolExecutionOutput:
        """Read a safe local text file."""
        if not isinstance(arguments, FileReadArguments):
            msg = "file.read received invalid argument model"
            raise TypeError(msg)
        safe_file = resolve_safe_text_file(arguments, context)
        content = read_text_checked(safe_file)
        evidence = build_evidence(
            evidence_type=EvidenceType.FILE_CONTENT,
            source=self.definition.tool_name,
            reference={"relative_path": safe_file.relative_path},
            content=content,
            metadata={"size_bytes": safe_file.size_bytes, "encoding": safe_file.encoding},
        )
        return ToolExecutionOutput(
            output={
                "content": content,
                "relative_path": safe_file.relative_path,
                "size_bytes": safe_file.size_bytes,
                "encoding": safe_file.encoding,
            },
            evidence=[evidence],
        )
