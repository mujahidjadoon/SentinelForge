"""Deterministic literal local document search tool."""

from __future__ import annotations

from pydantic import BaseModel

from sentinelforge.exceptions import DocumentSearchError
from sentinelforge.models.enums import EvidenceType, ToolRiskLevel
from sentinelforge.tools.base import BaseTool, ToolExecutionContext
from sentinelforge.tools.evidence import build_evidence
from sentinelforge.tools.models import (
    DocumentSearchArguments,
    FileReadArguments,
    ToolDefinition,
    ToolExecutionOutput,
)
from sentinelforge.tools.safety import read_text_checked, resolve_safe_text_file


class DocumentSearchTool(BaseTool):
    """Search approved local text documents using literal matching only."""

    @property
    def definition(self) -> ToolDefinition:
        """Return static document-search metadata."""
        return ToolDefinition(
            tool_name="local_document.search",
            display_name="Local Document Search",
            description="Search approved project-local text documents with literal matching.",
            version="1.0.0",
            risk_level=ToolRiskLevel.MEDIUM,
            argument_schema_name="DocumentSearchArguments",
            enabled=True,
            deterministic=True,
            read_only=True,
            requires_network=False,
            requires_approval=False,
            metadata={"phase": "3", "matching": "literal"},
        )

    @property
    def argument_model(self) -> type[BaseModel]:
        """Return document-search argument schema."""
        return DocumentSearchArguments

    def execute(
        self,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> ToolExecutionOutput:
        """Run deterministic literal search over a safe local text file."""
        if not isinstance(arguments, DocumentSearchArguments):
            msg = "local_document.search received invalid argument model"
            raise DocumentSearchError(msg)
        if len(arguments.query) > context.document_search.maximum_query_length:
            msg = "Document search query exceeds configured length"
            raise DocumentSearchError(msg)
        max_matches = min(arguments.max_matches, context.document_search.maximum_matches)
        safe_file = resolve_safe_text_file(
            FileReadArguments(path=arguments.path, encoding="utf-8", max_bytes=None),
            context,
        )
        content = read_text_checked(safe_file)
        query = arguments.query if arguments.case_sensitive else arguments.query.lower()
        matches: list[dict[str, object]] = []
        for line_number, line in enumerate(content.splitlines(), start=1):
            haystack = line if arguments.case_sensitive else line.lower()
            if query in haystack:
                matches.append(
                    {
                        "line_number": line_number,
                        "text": _truncate_line(
                            line,
                            context.document_search.maximum_returned_line_length,
                        ),
                    }
                )
                if len(matches) >= max_matches:
                    break
        truncated = _has_more_matches(
            content,
            query,
            case_sensitive=arguments.case_sensitive,
            already_found=len(matches),
            max_matches=max_matches,
        )
        line_numbers = [
            item["line_number"] for item in matches if isinstance(item["line_number"], int)
        ]
        evidence = build_evidence(
            evidence_type=EvidenceType.DOCUMENT_LINES,
            source=self.definition.tool_name,
            reference={"relative_path": safe_file.relative_path, "line_numbers": line_numbers},
            content="\n".join(str(item["text"]) for item in matches),
            metadata={"match_count": len(matches), "truncated": truncated},
        )
        return ToolExecutionOutput(
            output={
                "query": arguments.query,
                "relative_path": safe_file.relative_path,
                "matches": matches,
                "match_count": len(matches),
                "truncated": truncated,
            },
            evidence=[evidence],
        )


def _truncate_line(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - len("[TRUNCATED]"))] + "[TRUNCATED]"


def _has_more_matches(
    content: str,
    query: str,
    *,
    case_sensitive: bool,
    already_found: int,
    max_matches: int,
) -> bool:
    if already_found < max_matches:
        return False
    total = 0
    for line in content.splitlines():
        haystack = line if case_sensitive else line.lower()
        if query in haystack:
            total += 1
            if total > max_matches:
                return True
    return False
