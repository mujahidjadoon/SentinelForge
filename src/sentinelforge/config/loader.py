"""Configuration loader with local path-safety checks."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from sentinelforge.config.models import (
    DatabaseSettings,
    EvaluationSettings,
    LoggingSettings,
    OrchestrationSettings,
    PathSettings,
    PolicySettings,
    ReleaseSettings,
    SentinelForgeSettings,
    ToolsSettings,
    TracingSettings,
)
from sentinelforge.exceptions import ConfigFileError, ConfigValidationError, PathSecurityError

APPLICATION_CONFIG = Path("configs/application.yaml")
PROJECT_ROOT_ENV = "SENTINELFORGE_PROJECT_ROOT"


def resolve_project_root(project_root: str | Path | None = None) -> Path:
    """Resolve the SentinelForge project root without changing the process cwd."""
    candidate: str | Path | None = project_root or os.environ.get(PROJECT_ROOT_ENV)
    if candidate is not None:
        root = Path(candidate).expanduser().resolve(strict=False)
        if not (root / APPLICATION_CONFIG).is_file():
            msg = f"Project root does not contain {APPLICATION_CONFIG}: {root}"
            raise ConfigFileError(msg)
        return root

    start = Path.cwd().resolve(strict=False)
    for current in (start, *start.parents):
        if (current / APPLICATION_CONFIG).is_file():
            return current

    msg = f"Could not find {APPLICATION_CONFIG} from {start}"
    raise ConfigFileError(msg)


def load_yaml_config(config_path: Path) -> Mapping[str, Any]:
    """Load YAML from disk and require a mapping at the top level."""
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle)
    except OSError as exc:
        msg = f"Could not read configuration file: {config_path}"
        raise ConfigFileError(msg) from exc
    except yaml.YAMLError as exc:
        msg = f"Invalid YAML in configuration file: {config_path}"
        raise ConfigFileError(msg) from exc

    if not isinstance(payload, Mapping):
        msg = f"Configuration file must contain a mapping: {config_path}"
        raise ConfigValidationError(msg)
    return payload


def validate_project_path(
    path_value: str | Path,
    project_root: Path,
    *,
    purpose: str,
    writable: bool,
    allow_project_root: bool = False,
) -> Path:
    """Resolve and validate a path against the project-root trust boundary."""
    root = project_root.expanduser().resolve(strict=False)
    raw_path = Path(path_value).expanduser()

    if any(part == ".." for part in raw_path.parts):
        msg = f"{purpose} may not contain '..' traversal: {path_value}"
        raise PathSecurityError(msg)

    candidate = raw_path if raw_path.is_absolute() else root / raw_path
    resolved = candidate.resolve(strict=False)

    try:
        resolved.relative_to(root)
    except ValueError as exc:
        msg = f"{purpose} must resolve inside project root {root}: {resolved}"
        raise PathSecurityError(msg) from exc

    if writable and not allow_project_root and resolved == root:
        msg = f"{purpose} may not use the project root as a writable target: {root}"
        raise PathSecurityError(msg)

    return resolved


def load_settings(
    project_root: str | Path | None = None,
    *,
    create_directories: bool = True,
) -> SentinelForgeSettings:
    """Load, validate, normalize, and optionally prepare application settings."""
    root = resolve_project_root(project_root)
    config_path = root / APPLICATION_CONFIG
    raw_config = load_yaml_config(config_path)

    try:
        settings = SentinelForgeSettings(**raw_config)
    except ValidationError as exc:
        msg = f"Configuration validation failed for {config_path}: {exc}"
        raise ConfigValidationError(msg) from exc

    settings = normalize_settings_paths(settings, root)

    if create_directories:
        create_approved_directories(settings)

    return settings


def normalize_settings_paths(
    settings: SentinelForgeSettings,
    project_root: Path,
) -> SentinelForgeSettings:
    """Validate and resolve all configured filesystem paths."""
    root = project_root.expanduser().resolve(strict=False)
    path_settings = PathSettings(
        data_dir=validate_project_path(
            settings.paths.data_dir,
            root,
            purpose="paths.data_dir",
            writable=True,
        ),
        logs_dir=validate_project_path(
            settings.paths.logs_dir,
            root,
            purpose="paths.logs_dir",
            writable=True,
        ),
        sandbox_dir=validate_project_path(
            settings.paths.sandbox_dir,
            root,
            purpose="paths.sandbox_dir",
            writable=True,
        ),
        reports_dir=validate_project_path(
            settings.paths.reports_dir,
            root,
            purpose="paths.reports_dir",
            writable=True,
        ),
    )
    database_settings = DatabaseSettings(
        path=validate_project_path(
            settings.database.path,
            root,
            purpose="database.path",
            writable=True,
        ),
        timeout_seconds=settings.database.timeout_seconds,
    )
    logging_settings = LoggingSettings(
        level=settings.logging.level,
        console_enabled=settings.logging.console_enabled,
        file_enabled=settings.logging.file_enabled,
        file_path=validate_project_path(
            settings.logging.file_path,
            root,
            purpose="logging.file_path",
            writable=True,
        ),
    )
    tracing_settings = TracingSettings(
        enabled=settings.tracing.enabled,
        max_event_message_length=settings.tracing.max_event_message_length,
        max_attribute_depth=settings.tracing.max_attribute_depth,
        max_attribute_items=settings.tracing.max_attribute_items,
        max_attribute_json_bytes=settings.tracing.max_attribute_json_bytes,
        default_list_limit=settings.tracing.default_list_limit,
        maximum_list_limit=settings.tracing.maximum_list_limit,
        export_directory=validate_project_path(
            settings.tracing.export_directory,
            root,
            purpose="tracing.export_directory",
            writable=True,
        ),
    )
    allowed_read_roots = [
        validate_project_path(
            root_path,
            root,
            purpose="tools.file_read.allowed_roots",
            writable=False,
        )
        for root_path in settings.tools.file_read.allowed_roots
    ]
    if any(path == root for path in allowed_read_roots):
        msg = "tools.file_read.allowed_roots may not include the project root"
        raise PathSecurityError(msg)
    tools_settings = ToolsSettings(
        enabled=settings.tools.enabled,
        maximum_argument_json_bytes=settings.tools.maximum_argument_json_bytes,
        maximum_output_json_bytes=settings.tools.maximum_output_json_bytes,
        default_list_limit=settings.tools.default_list_limit,
        maximum_list_limit=settings.tools.maximum_list_limit,
        calculator=settings.tools.calculator,
        file_read=settings.tools.file_read.model_copy(
            update={"allowed_roots": allowed_read_roots}
        ),
        document_search=settings.tools.document_search,
    )
    policy_file = validate_project_path(
        settings.policies.policy_file,
        root,
        purpose="policies.policy_file",
        writable=False,
    )
    if policy_file.suffix.lower() not in {".yaml", ".yml"}:
        msg = "policies.policy_file must use a .yaml or .yml extension"
        raise PathSecurityError(msg)
    policy_settings = PolicySettings(
        enabled=settings.policies.enabled,
        policy_file=policy_file,
        fail_closed=settings.policies.fail_closed,
        default_list_limit=settings.policies.default_list_limit,
        maximum_list_limit=settings.policies.maximum_list_limit,
        maximum_rules=settings.policies.maximum_rules,
        maximum_rule_metadata_json_bytes=settings.policies.maximum_rule_metadata_json_bytes,
        maximum_context_summary_json_bytes=settings.policies.maximum_context_summary_json_bytes,
        record_allow_decisions=settings.policies.record_allow_decisions,
        record_deny_decisions=settings.policies.record_deny_decisions,
        record_approval_required_decisions=settings.policies.record_approval_required_decisions,
    )
    evaluation_settings = EvaluationSettings(
        enabled=settings.evaluations.enabled,
        datasets_root=validate_project_path(
            settings.evaluations.datasets_root,
            root,
            purpose="evaluations.datasets_root",
            writable=False,
        ),
        suites_root=validate_project_path(
            settings.evaluations.suites_root,
            root,
            purpose="evaluations.suites_root",
            writable=False,
        ),
        reports_root=validate_project_path(
            settings.evaluations.reports_root,
            root,
            purpose="evaluations.reports_root",
            writable=True,
        ),
        default_list_limit=settings.evaluations.default_list_limit,
        maximum_list_limit=settings.evaluations.maximum_list_limit,
        maximum_cases_per_suite=settings.evaluations.maximum_cases_per_suite,
        maximum_assertions_per_case=settings.evaluations.maximum_assertions_per_case,
        default_case_timeout_ms=settings.evaluations.default_case_timeout_ms,
        maximum_case_timeout_ms=settings.evaluations.maximum_case_timeout_ms,
        default_required_pass_rate=settings.evaluations.default_required_pass_rate,
        performance_regression_percent=settings.evaluations.performance_regression_percent,
        allow_failed_run_baseline=settings.evaluations.allow_failed_run_baseline,
    )
    release_settings = ReleaseSettings(
        enabled=settings.releases.enabled,
        profiles_root=validate_project_path(
            settings.releases.profiles_root,
            root,
            purpose="releases.profiles_root",
            writable=False,
        ),
        reports_root=validate_project_path(
            settings.releases.reports_root,
            root,
            purpose="releases.reports_root",
            writable=True,
        ),
        manifests_root=validate_project_path(
            settings.releases.manifests_root,
            root,
            purpose="releases.manifests_root",
            writable=True,
        ),
        default_list_limit=settings.releases.default_list_limit,
        maximum_list_limit=settings.releases.maximum_list_limit,
        maximum_rules_per_profile=settings.releases.maximum_rules_per_profile,
        maximum_evaluation_runs_per_qualification=(
            settings.releases.maximum_evaluation_runs_per_qualification
        ),
        maximum_qualification_age_hours=settings.releases.maximum_qualification_age_hours,
        require_completed_evaluations=settings.releases.require_completed_evaluations,
        allow_latest_compatible_selection=settings.releases.allow_latest_compatible_selection,
        allow_failed_evaluation_inputs=settings.releases.allow_failed_evaluation_inputs,
        allow_error_evaluation_inputs=settings.releases.allow_error_evaluation_inputs,
    )
    orchestration_settings = OrchestrationSettings(
        enabled=settings.orchestration.enabled,
        agents_root=validate_project_path(
            settings.orchestration.agents_root,
            root,
            purpose="orchestration.agents_root",
            writable=False,
        ),
        workflows_root=validate_project_path(
            settings.orchestration.workflows_root,
            root,
            purpose="orchestration.workflows_root",
            writable=False,
        ),
        maximum_tasks_per_workflow=settings.orchestration.maximum_tasks_per_workflow,
        maximum_edges_per_workflow=settings.orchestration.maximum_edges_per_workflow,
        maximum_attempts_per_task=settings.orchestration.maximum_attempts_per_task,
        maximum_total_attempts=settings.orchestration.maximum_total_attempts,
        maximum_tool_calls_per_task=settings.orchestration.maximum_tool_calls_per_task,
        maximum_total_tool_calls=settings.orchestration.maximum_total_tool_calls,
        maximum_messages_per_task=settings.orchestration.maximum_messages_per_task,
        maximum_total_messages=settings.orchestration.maximum_total_messages,
        maximum_context_items=settings.orchestration.maximum_context_items,
        maximum_input_characters=settings.orchestration.maximum_input_characters,
        maximum_output_characters=settings.orchestration.maximum_output_characters,
        maximum_duration_ms=settings.orchestration.maximum_duration_ms,
        maximum_scheduler_steps=settings.orchestration.maximum_scheduler_steps,
        default_list_limit=settings.orchestration.default_list_limit,
        maximum_list_limit=settings.orchestration.maximum_list_limit,
        allow_parallel_execution=settings.orchestration.allow_parallel_execution,
        allow_dynamic_tasks=settings.orchestration.allow_dynamic_tasks,
        allow_recursive_agents=settings.orchestration.allow_recursive_agents,
    )
    return settings.model_copy(
        update={
            "paths": path_settings,
            "database": database_settings,
            "logging": logging_settings,
            "tracing": tracing_settings,
            "tools": tools_settings,
            "policies": policy_settings,
            "evaluations": evaluation_settings,
            "releases": release_settings,
            "orchestration": orchestration_settings,
            "project_root": root,
        }
    )


def create_approved_directories(settings: SentinelForgeSettings) -> None:
    """Create the approved writable directories needed by Phase 0."""
    directories = {
        settings.paths.data_dir,
        settings.paths.logs_dir,
        settings.paths.sandbox_dir,
        settings.paths.reports_dir,
        settings.tracing.export_directory,
        settings.evaluations.reports_root,
        settings.releases.reports_root,
        settings.releases.manifests_root,
        settings.database.path.parent,
    }
    if settings.logging.file_enabled:
        directories.add(settings.logging.file_path.parent)

    for directory in sorted(directories):
        validate_project_path(
            directory,
            settings.project_root,
            purpose=f"writable directory {directory}",
            writable=True,
        )
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            msg = f"Could not create approved writable directory: {directory}"
            raise ConfigFileError(msg) from exc
