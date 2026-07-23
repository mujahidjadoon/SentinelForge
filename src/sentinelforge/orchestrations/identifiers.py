"""Safe identifier generation for Phase 8 orchestration records."""

from __future__ import annotations

from secrets import token_hex

from sentinelforge.storage.database import utc_iso_now


def _timestamp_fragment() -> str:
    return utc_iso_now().replace("-", "").replace(":", "").replace("Z", "z").lower()


def generate_orchestration_run_id() -> str:
    """Return a safe unique orchestration-run ID."""
    return f"orchestration-{_timestamp_fragment()}-{token_hex(4)}"


def generate_agent_task_id() -> str:
    """Return a safe unique orchestration agent-task ID."""
    return f"agenttask-{_timestamp_fragment()}-{token_hex(4)}"


def generate_agent_attempt_id() -> str:
    """Return a safe unique agent-task-attempt ID."""
    return f"agentattempt-{_timestamp_fragment()}-{token_hex(4)}"


def generate_agent_message_id() -> str:
    """Return a safe unique agent-message ID."""
    return f"agentmsg-{_timestamp_fragment()}-{token_hex(4)}"


def generate_orchestration_event_id() -> str:
    """Return a safe unique orchestration-event ID."""
    return f"orchevent-{_timestamp_fragment()}-{token_hex(4)}"


def generate_orchestration_result_id() -> str:
    """Return a safe unique orchestration-result ID."""
    return f"orchresult-{_timestamp_fragment()}-{token_hex(4)}"


def workflow_task_record_id(workflow_id: str, version: str, task_id: str) -> str:
    """Return a stable workflow-task record ID."""
    return f"wftask:{workflow_id}:{version}:{task_id}"


def workflow_edge_record_id(workflow_id: str, version: str, edge_id: str) -> str:
    """Return a stable workflow-edge record ID."""
    return f"wfedge:{workflow_id}:{version}:{edge_id}"

