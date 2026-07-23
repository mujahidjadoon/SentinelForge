"""Bounded context construction for Phase 8 agent tasks."""

from __future__ import annotations

from dataclasses import dataclass

from sentinelforge.config.models import OrchestrationSettings
from sentinelforge.models.common import JsonObject
from sentinelforge.models.enums import AgentMessageVisibility
from sentinelforge.orchestrations.fingerprints import canonical_hash
from sentinelforge.orchestrations.models import (
    AgentMessage,
    AgentProfile,
    OrchestratedAgentTask,
    OrchestrationRun,
    WorkflowDefinition,
    WorkflowTaskDefinition,
)


@dataclass(frozen=True)
class BuiltTaskContext:
    """Bounded context passed to the controlled local agent runtime."""

    payload: JsonObject
    context_hash: str
    truncated: bool


class OrchestrationContextBuilder:
    """Build deterministic bounded task context with explicit provenance."""

    def __init__(self, settings: OrchestrationSettings) -> None:
        self.settings = settings

    def build(
        self,
        *,
        run: OrchestrationRun,
        workflow: WorkflowDefinition,
        workflow_task: WorkflowTaskDefinition,
        profile: AgentProfile,
        tasks: list[OrchestratedAgentTask],
        messages: list[AgentMessage],
    ) -> BuiltTaskContext:
        """Build a bounded context payload for one workflow task."""
        visible_messages = [
            {
                "source_task_id": message.source_task_id,
                "target_task_id": message.target_task_id,
                "message_type": message.message_type.value,
                "subject": message.subject,
                "content": message.content,
                "evidence_references": message.evidence_references,
            }
            for message in sorted(messages, key=lambda item: item.sequence_number)
            if message.visibility
            in {
                AgentMessageVisibility.SHARED_WITH_WORKFLOW,
                AgentMessageVisibility.SHARED_WITH_DEPENDENTS,
            }
            and (
                message.target_task_id in {None, workflow_task.task_id}
                or message.visibility is AgentMessageVisibility.SHARED_WITH_WORKFLOW
            )
        ][: self.settings.maximum_context_items]
        dependency_summaries = [
            {
                "workflow_task_id": task.workflow_task_id,
                "status": task.status.value,
                "output_hash": task.output_hash,
            }
            for task in sorted(tasks, key=lambda item: item.workflow_task_id)
            if task.workflow_task_id != workflow_task.task_id
        ][: self.settings.maximum_context_items]
        payload: JsonObject = {
            "request": {
                "workflow_id": run.request.workflow_id,
                "user_task": run.request.user_task,
                "input_references": run.request.input_references,
                "context_references": run.request.context_references,
            },
            "workflow": {
                "workflow_id": workflow.workflow_id,
                "version": workflow.version,
                "task_id": workflow_task.task_id,
                "task_instructions": workflow_task.instructions,
                "output_contract": workflow_task.output_contract,
                "allowed_tool_names": workflow_task.allowed_tool_names,
            },
            "profile": {
                "agent_profile_id": profile.agent_profile_id,
                "role": profile.role.value,
                "system_instructions": profile.system_instructions,
                "allowed_capabilities": profile.allowed_capabilities,
            },
            "dependencies": dependency_summaries,
            "messages": visible_messages,
            "budgets": {
                "maximum_attempts": workflow_task.maximum_attempts,
                "maximum_tool_calls": workflow_task.maximum_tool_calls,
                "maximum_output_characters": min(
                    profile.maximum_output_characters,
                    self.settings.maximum_output_characters,
                ),
            },
        }
        truncated = False
        rendered = repr(payload)
        if len(rendered) > self.settings.maximum_input_characters:
            payload = {
                **payload,
                "messages": [],
                "truncation": {"messages_removed": True},
            }
            truncated = True
        return BuiltTaskContext(
            payload=payload,
            context_hash=canonical_hash(payload),
            truncated=truncated,
        )
