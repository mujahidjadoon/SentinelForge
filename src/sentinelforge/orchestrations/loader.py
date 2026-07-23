"""Strict local profile and workflow loading for Phase 8 orchestration."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ValidationError

from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    AgentProfileInvalidError,
    AgentProfileNotFoundError,
    OrchestrationConfigurationError,
    PathSecurityError,
    WorkflowInvalidError,
    WorkflowNotFoundError,
)
from sentinelforge.models.common import JsonObject
from sentinelforge.orchestrations.fingerprints import content_hash_for_loaded_payload
from sentinelforge.orchestrations.models import AgentProfile, WorkflowDefinition

MAX_ORCHESTRATION_RESOURCE_BYTES = 1_048_576


@dataclass(frozen=True)
class LoadedAgentProfile:
    """Validated agent profile plus source metadata."""

    profile: AgentProfile
    source_path: Path
    source_path_display: str
    content_hash: str


@dataclass(frozen=True)
class LoadedWorkflowDefinition:
    """Validated workflow definition plus source metadata."""

    workflow: WorkflowDefinition
    source_path: Path
    source_path_display: str
    content_hash: str
    profiles: dict[str, LoadedAgentProfile]


class OrchestrationLoader:
    """Load local orchestration profiles and workflows without executing them."""

    def __init__(self, settings: SentinelForgeSettings) -> None:
        self.settings = settings
        if not settings.orchestration.enabled:
            msg = "Orchestration is disabled by configuration."
            raise OrchestrationConfigurationError(msg)

    def list_profile_files(self) -> list[Path]:
        """Return agent profile files in deterministic order."""
        return _list_resource_files(self.settings.orchestration.agents_root)

    def list_workflow_files(self) -> list[Path]:
        """Return workflow files in deterministic order."""
        return _list_resource_files(self.settings.orchestration.workflows_root)

    def load_profile_path(self, path: str | Path) -> LoadedAgentProfile:
        """Load one profile file by project-local path."""
        resolved = self._resolve_resource_path(
            path,
            purpose="agent profile",
            default_root=self.settings.orchestration.agents_root,
        )
        if not resolved.is_file():
            msg = f"Agent profile not found: {_display_path(resolved, self.settings)}"
            raise AgentProfileNotFoundError(msg)
        payload = _load_mapping(resolved, "Agent profile", AgentProfileInvalidError)
        content_hash = content_hash_for_loaded_payload(payload)
        declared_hash = payload.get("content_hash")
        if declared_hash is not None and declared_hash != content_hash:
            msg = "Agent profile content_hash does not match file contents"
            raise AgentProfileInvalidError(msg)
        try:
            profile = AgentProfile.model_validate({**payload, "content_hash": content_hash})
        except (TypeError, ValidationError, ValueError) as exc:
            msg = f"Agent profile validation failed: {resolved.name}: {exc}"
            raise AgentProfileInvalidError(msg) from exc
        return LoadedAgentProfile(
            profile=profile,
            source_path=resolved,
            source_path_display=_display_path(resolved, self.settings),
            content_hash=content_hash,
        )

    def load_profile_id(self, profile_id: str) -> LoadedAgentProfile:
        """Load an active profile by ID from the configured profile root."""
        for suffix in (".yaml", ".yml", ".json"):
            candidate = self.settings.orchestration.agents_root / f"{profile_id}{suffix}"
            if candidate.is_file():
                return self.load_profile_path(candidate)
        msg = f"Agent profile not found: {profile_id}"
        raise AgentProfileNotFoundError(msg)

    def load_profile_reference(self, profile_id_or_path: str | Path) -> LoadedAgentProfile:
        """Load an agent profile by ID or path."""
        text = str(profile_id_or_path)
        if text.endswith((".yaml", ".yml", ".json")) or "/" in text:
            return self.load_profile_path(profile_id_or_path)
        return self.load_profile_id(text)

    def load_workflow_path(self, path: str | Path) -> LoadedWorkflowDefinition:
        """Load one workflow file and referenced profiles."""
        resolved = self._resolve_resource_path(
            path,
            purpose="workflow definition",
            default_root=self.settings.orchestration.workflows_root,
        )
        if not resolved.is_file():
            msg = f"Workflow not found: {_display_path(resolved, self.settings)}"
            raise WorkflowNotFoundError(msg)
        payload = _load_mapping(resolved, "Workflow definition", WorkflowInvalidError)
        content_hash = content_hash_for_loaded_payload(payload)
        declared_hash = payload.get("content_hash")
        if declared_hash is not None and declared_hash != content_hash:
            msg = "Workflow content_hash does not match file contents"
            raise WorkflowInvalidError(msg)
        try:
            workflow = WorkflowDefinition.model_validate({**payload, "content_hash": content_hash})
        except (TypeError, ValidationError, ValueError) as exc:
            msg = f"Workflow validation failed: {resolved.name}: {exc}"
            raise WorkflowInvalidError(msg) from exc
        self._validate_global_limits(workflow)
        profiles = self._load_profiles_for_workflow(workflow)
        self._validate_profile_limits(workflow, profiles)
        return LoadedWorkflowDefinition(
            workflow=workflow,
            source_path=resolved,
            source_path_display=_display_path(resolved, self.settings),
            content_hash=content_hash,
            profiles=profiles,
        )

    def load_workflow_id(self, workflow_id: str) -> LoadedWorkflowDefinition:
        """Load a workflow by ID from the configured workflow root."""
        for suffix in (".yaml", ".yml", ".json"):
            candidate = self.settings.orchestration.workflows_root / f"{workflow_id}{suffix}"
            if candidate.is_file():
                return self.load_workflow_path(candidate)
        msg = f"Workflow not found: {workflow_id}"
        raise WorkflowNotFoundError(msg)

    def load_workflow_reference(self, workflow_id_or_path: str | Path) -> LoadedWorkflowDefinition:
        """Load a workflow by ID or local path."""
        text = str(workflow_id_or_path)
        if text.endswith((".yaml", ".yml", ".json")) or "/" in text:
            return self.load_workflow_path(workflow_id_or_path)
        return self.load_workflow_id(text)

    def _load_profiles_for_workflow(
        self,
        workflow: WorkflowDefinition,
    ) -> dict[str, LoadedAgentProfile]:
        profiles: dict[str, LoadedAgentProfile] = {}
        for task in workflow.tasks:
            if task.agent_profile_id not in profiles:
                profiles[task.agent_profile_id] = self.load_profile_id(task.agent_profile_id)
        return profiles

    def _validate_global_limits(self, workflow: WorkflowDefinition) -> None:
        settings = self.settings.orchestration
        if len(workflow.tasks) > settings.maximum_tasks_per_workflow:
            msg = "Workflow exceeds orchestration.maximum_tasks_per_workflow"
            raise WorkflowInvalidError(msg)
        if len(workflow.edges) > settings.maximum_edges_per_workflow:
            msg = "Workflow exceeds orchestration.maximum_edges_per_workflow"
            raise WorkflowInvalidError(msg)
        if workflow.maximum_total_tasks > settings.maximum_tasks_per_workflow:
            msg = "Workflow task limit exceeds global orchestration limit"
            raise WorkflowInvalidError(msg)
        if workflow.maximum_total_attempts > settings.maximum_total_attempts:
            msg = "Workflow attempt limit exceeds global orchestration limit"
            raise WorkflowInvalidError(msg)
        if workflow.maximum_total_tool_calls > settings.maximum_total_tool_calls:
            msg = "Workflow tool-call limit exceeds global orchestration limit"
            raise WorkflowInvalidError(msg)
        if workflow.maximum_total_messages > settings.maximum_total_messages:
            msg = "Workflow message limit exceeds global orchestration limit"
            raise WorkflowInvalidError(msg)
        if workflow.maximum_duration_ms > settings.maximum_duration_ms:
            msg = "Workflow duration limit exceeds global orchestration limit"
            raise WorkflowInvalidError(msg)
        for task in workflow.tasks:
            if task.maximum_attempts > settings.maximum_attempts_per_task:
                msg = f"Task attempt limit exceeds global limit: {task.task_id}"
                raise WorkflowInvalidError(msg)
            if task.maximum_tool_calls > settings.maximum_tool_calls_per_task:
                msg = f"Task tool-call limit exceeds global limit: {task.task_id}"
                raise WorkflowInvalidError(msg)

    def _validate_profile_limits(
        self,
        workflow: WorkflowDefinition,
        profiles: dict[str, LoadedAgentProfile],
    ) -> None:
        available_tools = {"calculator.execute", "file.read", "local_document.search"}
        for task in workflow.tasks:
            profile = profiles[task.agent_profile_id].profile
            allowed = set(task.allowed_tool_names)
            profile_allowed = set(profile.allowed_tool_names)
            denied = set(profile.denied_tool_names)
            if not allowed.issubset(profile_allowed):
                msg = f"Task permissions expand profile permissions: {task.task_id}"
                raise WorkflowInvalidError(msg)
            if allowed.intersection(denied):
                msg = f"Task uses denied profile tools: {task.task_id}"
                raise WorkflowInvalidError(msg)
            if not allowed.issubset(available_tools):
                msg = f"Task references unavailable tool: {task.task_id}"
                raise WorkflowInvalidError(msg)
            if task.maximum_attempts > profile.maximum_attempts:
                msg = f"Task attempt limit expands profile limit: {task.task_id}"
                raise WorkflowInvalidError(msg)
            if task.maximum_tool_calls > profile.maximum_tool_calls:
                msg = f"Task tool-call limit expands profile limit: {task.task_id}"
                raise WorkflowInvalidError(msg)

    def _resolve_resource_path(
        self,
        path: str | Path,
        *,
        purpose: str,
        default_root: Path,
    ) -> Path:
        raw = Path(path)
        try:
            resolved = validate_project_path(
                raw,
                self.settings.project_root,
                purpose=purpose,
                writable=False,
            )
        except PathSecurityError:
            if raw.is_absolute() or any(part == ".." for part in raw.parts):
                raise
            resolved = validate_project_path(
                default_root / raw,
                self.settings.project_root,
                purpose=purpose,
                writable=False,
            )
        if resolved.suffix.lower() not in {".json", ".yaml", ".yml"}:
            msg = f"{purpose} files must be .json, .yaml, or .yml"
            raise PathSecurityError(msg)
        if resolved.exists():
            strict = resolved.resolve(strict=True)
            try:
                strict.relative_to(self.settings.project_root)
            except ValueError as exc:
                msg = f"{purpose} resolves outside project root"
                raise PathSecurityError(msg) from exc
            return strict
        return resolved


def _list_resource_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(
        path
        for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in {".json", ".yaml", ".yml"}
    )


def _load_mapping(
    path: Path,
    label: str,
    error_type: type[AgentProfileInvalidError] | type[WorkflowInvalidError],
) -> JsonObject:
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"Could not read {label.lower()} metadata: {path.name}"
        raise error_type(msg) from exc
    if size > MAX_ORCHESTRATION_RESOURCE_BYTES:
        msg = f"{label} exceeds maximum size"
        raise error_type(msg)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"Could not read {label.lower()}: {path.name}"
        raise error_type(msg) from exc
    try:
        if path.suffix.lower() == ".json":
            payload: Any = json.loads(text)
        else:
            payload = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        msg = f"{label} is not valid {path.suffix.lower().lstrip('.')}: {path.name}"
        raise error_type(msg) from exc
    if not isinstance(payload, dict):
        msg = f"{label} must contain a mapping"
        raise error_type(msg)
    return cast(JsonObject, payload)


def _display_path(path: Path, settings: SentinelForgeSettings) -> str:
    try:
        return str(path.relative_to(settings.project_root))
    except ValueError:
        return path.name
