"""Trusted policy evaluation context construction."""

from __future__ import annotations

from pydantic import BaseModel

from sentinelforge.constants import POLICY_OPERATOR_AGENT_ID
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import Environment
from sentinelforge.policies.models import PolicyEvaluationContext
from sentinelforge.tools.base import ToolExecutionContext
from sentinelforge.tools.models import (
    DocumentSearchArguments,
    FileReadArguments,
    ToolCallRequest,
    ToolDefinition,
)
from sentinelforge.tools.safety import resolve_safe_text_file


def build_policy_evaluation_context(
    *,
    request: ToolCallRequest,
    definition: ToolDefinition,
    arguments: BaseModel,
    execution_context: ToolExecutionContext,
    environment: Environment,
) -> PolicyEvaluationContext:
    """Build the normalized trusted input consumed by the policy engine."""
    normalized_arguments = arguments.model_dump(mode="json")
    resolved_relative_path = None
    requested_bytes = None
    requested_matches = None

    if isinstance(arguments, FileReadArguments):
        safe_file = resolve_safe_text_file(arguments, execution_context)
        resolved_relative_path = safe_file.relative_path
        requested_bytes = safe_file.max_bytes
    elif isinstance(arguments, DocumentSearchArguments):
        safe_file = resolve_safe_text_file(
            FileReadArguments(path=arguments.path, encoding="utf-8", max_bytes=None),
            execution_context,
        )
        resolved_relative_path = safe_file.relative_path
        requested_bytes = safe_file.max_bytes
        requested_matches = arguments.max_matches

    return PolicyEvaluationContext(
        run_id=request.run_id,
        trace_id=request.trace_id,
        agent_id=request.agent_id,
        tool_name=definition.tool_name,
        tool_version=definition.version,
        tool_risk_level=definition.risk_level,
        tool_read_only=definition.read_only,
        environment=environment,
        operator_initiated=request.agent_id == POLICY_OPERATOR_AGENT_ID,
        normalized_arguments=normalized_arguments,
        resolved_relative_path=resolved_relative_path,
        requested_bytes=requested_bytes,
        requested_matches=requested_matches,
        evaluated_at=utc_now(),
    )
