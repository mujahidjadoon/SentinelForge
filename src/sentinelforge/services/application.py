"""Application service helpers for the Phase 1 harness."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.adapters.tool_agent import DeterministicToolAgent
from sentinelforge.approvals.service import ApprovalService
from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.constants import DEFAULT_TASK_FILE_MAX_BYTES
from sentinelforge.exceptions import (
    PolicyConfigurationError,
    PolicyValidationError,
    TaskValidationError,
)
from sentinelforge.models.common import utc_now
from sentinelforge.models.task import AgentTask
from sentinelforge.orchestrations.service import OrchestrationService
from sentinelforge.policies.engine import PolicyEngine
from sentinelforge.policies.loader import LoadedPolicySet, load_policy_set
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.policy_repository import PolicyRepository
from sentinelforge.tools.builtins import (
    build_builtin_tool_registry,
    register_builtin_tool_definitions,
)
from sentinelforge.tools.gateway import ToolGateway
from sentinelforge.tracing.recorder import TraceRecorder


def build_default_registry() -> AgentRegistry:
    """Build a fresh in-memory registry with built-in deterministic adapters."""
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())
    registry.register(DeterministicToolAgent())
    return registry


def build_tool_gateway(
    settings: SentinelForgeSettings,
    trace_recorder: TraceRecorder,
) -> ToolGateway | None:
    """Build the controlled Tool Gateway when enabled."""
    if not settings.tools.enabled:
        return None
    return ToolGateway(
        registry=build_builtin_tool_registry(),
        settings=settings.tools,
        project_root=settings.project_root,
        trace_recorder=trace_recorder,
        policy_engine=build_policy_engine(settings),
        approval_service=build_approval_service(settings, trace_recorder),
        environment=settings.application.environment,
    )


def build_approval_service(
    settings: SentinelForgeSettings,
    trace_recorder: TraceRecorder | None = None,
) -> ApprovalService | None:
    """Build the human approval service when enabled."""
    if not settings.approvals.enabled:
        return None
    return ApprovalService(settings=settings.approvals, trace_recorder=trace_recorder)


def build_policy_engine(settings: SentinelForgeSettings) -> PolicyEngine:
    """Build the deterministic policy engine or a fail-closed substitute."""
    if not settings.policies.enabled:
        return PolicyEngine.unavailable(
            reason="Policy engine is disabled; failing closed.",
            settings=settings.policies,
        )
    try:
        loaded = load_policy_set(settings.policies, settings.project_root)
    except (PolicyConfigurationError, PolicyValidationError) as exc:
        return PolicyEngine.unavailable(reason=str(exc), settings=settings.policies)
    return PolicyEngine(
        policy_set=loaded.policy_set,
        content_hash=loaded.content_hash,
        settings=settings.policies,
    )


def load_active_policy_set(settings: SentinelForgeSettings) -> LoadedPolicySet:
    """Load the active validated policy-set snapshot."""
    return load_policy_set(settings.policies, settings.project_root)


def register_active_policy_set(
    connection: sqlite3.Connection,
    settings: SentinelForgeSettings,
    *,
    loaded_at: datetime,
) -> None:
    """Persist the active policy-set snapshot when the policy file is valid."""
    if not settings.policies.enabled:
        return
    try:
        loaded = load_active_policy_set(settings)
    except (PolicyConfigurationError, PolicyValidationError):
        return
    PolicyRepository().register_policy_set(connection, loaded, loaded_at=loaded_at)


def build_run_manager(settings: SentinelForgeSettings) -> RunManager:
    """Build a run manager with injected database and registry dependencies."""
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    with database.connection() as connection:
        timestamp = utc_now()
        register_builtin_tool_definitions(connection, timestamp=timestamp)
        register_active_policy_set(connection, settings, loaded_at=timestamp)
    trace_recorder = TraceRecorder.from_settings(settings.tracing)
    tool_gateway = None if trace_recorder is None else build_tool_gateway(settings, trace_recorder)
    return RunManager(
        database=database,
        registry=build_default_registry(),
        trace_recorder=trace_recorder,
        tool_gateway=tool_gateway,
    )


def build_orchestration_service(settings: SentinelForgeSettings) -> OrchestrationService:
    """Build the controlled orchestration service with existing governance wiring."""
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    with database.connection() as connection:
        timestamp = utc_now()
        register_builtin_tool_definitions(connection, timestamp=timestamp)
        register_active_policy_set(connection, settings, loaded_at=timestamp)
    trace_recorder = TraceRecorder.from_settings(settings.tracing) or TraceRecorder()
    tool_gateway = build_tool_gateway(settings, trace_recorder)
    approval_service = build_approval_service(settings, trace_recorder)
    approval_resume = None
    if tool_gateway is not None and approval_service is not None:
        from sentinelforge.approvals.resume import ApprovalResumeCoordinator

        approval_resume = ApprovalResumeCoordinator(
            database=database,
            approval_service=approval_service,
            tool_gateway=tool_gateway,
            trace_recorder=trace_recorder,
        )
    return OrchestrationService(
        settings=settings,
        database=database,
        run_manager=build_run_manager(settings),
        approval_resume=approval_resume,
    )


def load_agent_task_from_file(
    task_file: Path,
    settings: SentinelForgeSettings,
    *,
    max_bytes: int = DEFAULT_TASK_FILE_MAX_BYTES,
) -> AgentTask:
    """Read and validate an untrusted project-local JSON task file."""
    resolved = validate_project_path(
        task_file,
        settings.project_root,
        purpose="task file",
        writable=False,
        allow_project_root=False,
    )
    if resolved.suffix.lower() != ".json":
        msg = "Task files must use the .json extension"
        raise TaskValidationError(msg)
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        msg = f"Could not read task file metadata: {resolved.name}"
        raise TaskValidationError(msg) from exc
    if size > max_bytes:
        msg = f"Task file exceeds maximum size of {max_bytes} bytes"
        raise TaskValidationError(msg)

    try:
        payload: object = json.loads(resolved.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"Task file is not valid JSON: {resolved.name}"
        raise TaskValidationError(msg) from exc
    except OSError as exc:
        msg = f"Could not read task file: {resolved.name}"
        raise TaskValidationError(msg) from exc

    if not isinstance(payload, dict):
        msg = "Task file must contain a JSON object"
        raise TaskValidationError(msg)

    try:
        return AgentTask.model_validate(payload)
    except (TypeError, ValidationError) as exc:
        msg = f"Task validation failed: {exc}"
        raise TaskValidationError(msg) from exc
