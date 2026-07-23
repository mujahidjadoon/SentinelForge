"""Pydantic models for SentinelForge configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from sentinelforge.constants import APP_NAME, APP_VERSION
from sentinelforge.models.enums import Environment


class ConfigModel(BaseModel):
    """Base model for configuration sections."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ApplicationSettings(ConfigModel):
    """Application identity and runtime environment."""

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    environment: Environment

    @model_validator(mode="after")
    def validate_identity(self) -> Self:
        """Keep the configured application identity aligned with the package."""
        if self.name != APP_NAME:
            msg = f"application.name must be {APP_NAME!r}"
            raise ValueError(msg)
        if self.version != APP_VERSION:
            msg = f"application.version must be {APP_VERSION!r}"
            raise ValueError(msg)
        return self


class PathSettings(ConfigModel):
    """Approved writable project directories."""

    data_dir: Path
    logs_dir: Path
    sandbox_dir: Path
    reports_dir: Path


class DatabaseSettings(ConfigModel):
    """SQLite database configuration."""

    path: Path
    timeout_seconds: int = Field(gt=0, le=60)


class LoggingSettings(ConfigModel):
    """Standard logging configuration."""

    level: str
    console_enabled: bool
    file_enabled: bool
    file_path: Path

    @field_validator("level", mode="before")
    @classmethod
    def normalize_level(cls, value: object) -> str:
        """Normalize and validate the configured logging level."""
        if not isinstance(value, str):
            msg = "logging.level must be a string"
            raise TypeError(msg)
        level = value.upper()
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in valid_levels:
            msg = f"logging.level must be one of {sorted(valid_levels)}"
            raise ValueError(msg)
        return level


class TracingSettings(ConfigModel):
    """Structured trace recording and export limits."""

    enabled: bool = True
    max_event_message_length: int = Field(default=500, ge=1, le=5_000)
    max_attribute_depth: int = Field(default=5, ge=1, le=20)
    max_attribute_items: int = Field(default=100, ge=1, le=1_000)
    max_attribute_json_bytes: int = Field(default=16_384, ge=128, le=1_048_576)
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    export_directory: Path = Path("reports")

    @model_validator(mode="after")
    def validate_limits(self) -> Self:
        """Keep trace list defaults within the configured maximum."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "tracing.default_list_limit must not exceed tracing.maximum_list_limit"
            raise ValueError(msg)
        return self


class CalculatorToolSettings(ConfigModel):
    """Safety limits for the deterministic calculator tool."""

    maximum_expression_length: int = Field(default=256, ge=1, le=2_000)
    maximum_ast_nodes: int = Field(default=100, ge=1, le=1_000)
    maximum_ast_depth: int = Field(default=20, ge=1, le=100)
    maximum_absolute_number: int = Field(default=1_000_000_000_000, ge=1, le=10**18)
    maximum_exponent: int = Field(default=12, ge=1, le=64)


class FileReadToolSettings(ConfigModel):
    """Safety limits for approved local file reads."""

    allowed_roots: list[Path] = Field(default_factory=lambda: [Path("datasets"), Path("sandbox")])
    allowed_encodings: list[str] = Field(default_factory=lambda: ["utf-8", "utf-8-sig"])
    default_max_bytes: int = Field(default=65_536, ge=1, le=1_048_576)
    maximum_max_bytes: int = Field(default=1_048_576, ge=1, le=10_485_760)
    blocked_names: list[str] = Field(default_factory=lambda: [".env", "sentinelforge.db"])

    @model_validator(mode="after")
    def validate_file_read_limits(self) -> Self:
        """Keep file read defaults and allowlists useful and bounded."""
        if self.default_max_bytes > self.maximum_max_bytes:
            msg = "tools.file_read.default_max_bytes must not exceed maximum_max_bytes"
            raise ValueError(msg)
        if not self.allowed_roots:
            msg = "tools.file_read.allowed_roots must not be empty"
            raise ValueError(msg)
        normalized_encodings = {encoding.lower() for encoding in self.allowed_encodings}
        if not normalized_encodings:
            msg = "tools.file_read.allowed_encodings must not be empty"
            raise ValueError(msg)
        return self


class DocumentSearchToolSettings(ConfigModel):
    """Safety limits for deterministic local document search."""

    maximum_query_length: int = Field(default=500, ge=1, le=5_000)
    default_max_matches: int = Field(default=10, ge=1, le=100)
    maximum_matches: int = Field(default=100, ge=1, le=1_000)
    maximum_returned_line_length: int = Field(default=1_000, ge=1, le=10_000)

    @model_validator(mode="after")
    def validate_search_limits(self) -> Self:
        """Keep document search defaults within the configured maximum."""
        if self.default_max_matches > self.maximum_matches:
            msg = "tools.document_search.default_max_matches must not exceed maximum_matches"
            raise ValueError(msg)
        return self


class ToolsSettings(ConfigModel):
    """Controlled Tool Gateway settings."""

    enabled: bool = True
    maximum_argument_json_bytes: int = Field(default=16_384, ge=128, le=1_048_576)
    maximum_output_json_bytes: int = Field(default=65_536, ge=128, le=10_485_760)
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    calculator: CalculatorToolSettings = Field(default_factory=CalculatorToolSettings)
    file_read: FileReadToolSettings = Field(default_factory=FileReadToolSettings)
    document_search: DocumentSearchToolSettings = Field(
        default_factory=DocumentSearchToolSettings
    )

    @model_validator(mode="after")
    def validate_tool_limits(self) -> Self:
        """Keep tool list defaults within the configured maximum."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "tools.default_list_limit must not exceed tools.maximum_list_limit"
            raise ValueError(msg)
        return self


class PolicySettings(ConfigModel):
    """Deterministic policy engine configuration."""

    enabled: bool = True
    policy_file: Path = Path("configs/policies.yaml")
    fail_closed: bool = True
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    maximum_rules: int = Field(default=1_000, ge=1, le=5_000)
    maximum_rule_metadata_json_bytes: int = Field(default=8_192, ge=128, le=1_048_576)
    maximum_context_summary_json_bytes: int = Field(default=16_384, ge=128, le=1_048_576)
    record_allow_decisions: bool = True
    record_deny_decisions: bool = True
    record_approval_required_decisions: bool = True

    @model_validator(mode="after")
    def validate_policy_limits(self) -> Self:
        """Keep policy list defaults within the configured maximum."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "policies.default_list_limit must not exceed policies.maximum_list_limit"
            raise ValueError(msg)
        if not self.fail_closed:
            msg = "policies.fail_closed must remain true in Phase 4"
            raise ValueError(msg)
        return self


class ApprovalSettings(ConfigModel):
    """Human approval gate configuration."""

    enabled: bool = True
    default_ttl_minutes: int = Field(default=60, ge=1, le=10_080)
    minimum_ttl_minutes: int = Field(default=1, ge=1, le=10_080)
    maximum_ttl_minutes: int = Field(default=10_080, ge=1, le=10_080)
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    require_reviewer_reason_for_approval: bool = False
    require_reviewer_reason_for_rejection: bool = True
    consume_on_execution_attempt: bool = True
    allow_cancel_approved: bool = True

    @model_validator(mode="after")
    def validate_approval_limits(self) -> Self:
        """Keep approval TTL and list defaults within configured bounds."""
        if self.minimum_ttl_minutes > self.maximum_ttl_minutes:
            msg = "approvals.minimum_ttl_minutes must not exceed maximum_ttl_minutes"
            raise ValueError(msg)
        if not self.minimum_ttl_minutes <= self.default_ttl_minutes <= self.maximum_ttl_minutes:
            msg = "approvals.default_ttl_minutes must be between minimum and maximum TTL"
            raise ValueError(msg)
        if self.default_list_limit > self.maximum_list_limit:
            msg = "approvals.default_list_limit must not exceed approvals.maximum_list_limit"
            raise ValueError(msg)
        if not self.consume_on_execution_attempt:
            msg = "approvals.consume_on_execution_attempt must remain true in Phase 5"
            raise ValueError(msg)
        return self


class EvaluationSettings(ConfigModel):
    """Evidence-based evaluation and regression engine configuration."""

    enabled: bool = True
    datasets_root: Path = Path("datasets/evaluations")
    suites_root: Path = Path("datasets/evaluation-suites")
    reports_root: Path = Path("sandbox/evaluation-reports")
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    maximum_cases_per_suite: int = Field(default=500, ge=1, le=5_000)
    maximum_assertions_per_case: int = Field(default=100, ge=1, le=500)
    default_case_timeout_ms: int = Field(default=30_000, ge=1_000, le=300_000)
    maximum_case_timeout_ms: int = Field(default=300_000, ge=1_000, le=900_000)
    default_required_pass_rate: int = Field(default=100, ge=0, le=100)
    performance_regression_percent: int = Field(default=25, ge=0, le=1_000)
    allow_failed_run_baseline: bool = False

    @model_validator(mode="after")
    def validate_evaluation_limits(self) -> Self:
        """Keep evaluation defaults within configured hard limits."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "evaluations.default_list_limit must not exceed evaluations.maximum_list_limit"
            raise ValueError(msg)
        if self.default_case_timeout_ms > self.maximum_case_timeout_ms:
            msg = (
                "evaluations.default_case_timeout_ms must not exceed "
                "evaluations.maximum_case_timeout_ms"
            )
            raise ValueError(msg)
        return self


class ReleaseSettings(ConfigModel):
    """Release qualification and quality-gate configuration."""

    enabled: bool = True
    profiles_root: Path = Path("configs/release-profiles")
    reports_root: Path = Path("sandbox/release-reports")
    manifests_root: Path = Path("sandbox/release-manifests")
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    maximum_rules_per_profile: int = Field(default=200, ge=1, le=500)
    maximum_evaluation_runs_per_qualification: int = Field(default=20, ge=1, le=200)
    maximum_qualification_age_hours: int = Field(default=168, ge=1, le=8_760)
    require_completed_evaluations: bool = True
    allow_latest_compatible_selection: bool = False
    allow_failed_evaluation_inputs: bool = False
    allow_error_evaluation_inputs: bool = False

    @model_validator(mode="after")
    def validate_release_limits(self) -> Self:
        """Keep release list defaults and input selection bounded."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "releases.default_list_limit must not exceed releases.maximum_list_limit"
            raise ValueError(msg)
        if not self.require_completed_evaluations:
            msg = "releases.require_completed_evaluations must remain true in Phase 7"
            raise ValueError(msg)
        if self.allow_failed_evaluation_inputs:
            msg = "releases.allow_failed_evaluation_inputs must remain false in Phase 7"
            raise ValueError(msg)
        if self.allow_error_evaluation_inputs:
            msg = "releases.allow_error_evaluation_inputs must remain false in Phase 7"
            raise ValueError(msg)
        return self


class OrchestrationSettings(ConfigModel):
    """Controlled multi-agent orchestration configuration."""

    enabled: bool = True
    agents_root: Path = Path("configs/agents")
    workflows_root: Path = Path("configs/workflows")
    maximum_tasks_per_workflow: int = Field(default=50, ge=1, le=500)
    maximum_edges_per_workflow: int = Field(default=200, ge=0, le=2_000)
    maximum_attempts_per_task: int = Field(default=3, ge=1, le=10)
    maximum_total_attempts: int = Field(default=100, ge=1, le=1_000)
    maximum_tool_calls_per_task: int = Field(default=20, ge=0, le=200)
    maximum_total_tool_calls: int = Field(default=200, ge=0, le=2_000)
    maximum_messages_per_task: int = Field(default=50, ge=0, le=500)
    maximum_total_messages: int = Field(default=500, ge=0, le=5_000)
    maximum_context_items: int = Field(default=100, ge=1, le=1_000)
    maximum_input_characters: int = Field(default=100_000, ge=1_000, le=1_000_000)
    maximum_output_characters: int = Field(default=50_000, ge=1_000, le=1_000_000)
    maximum_duration_ms: int = Field(default=3_600_000, ge=1_000, le=86_400_000)
    maximum_scheduler_steps: int = Field(default=1_000, ge=1, le=100_000)
    default_list_limit: int = Field(default=20, ge=1, le=200)
    maximum_list_limit: int = Field(default=200, ge=1, le=1_000)
    allow_parallel_execution: bool = False
    allow_dynamic_tasks: bool = False
    allow_recursive_agents: bool = False

    @model_validator(mode="after")
    def validate_orchestration_limits(self) -> Self:
        """Keep orchestration defaults bounded and conservative."""
        if self.default_list_limit > self.maximum_list_limit:
            msg = "orchestration.default_list_limit must not exceed maximum_list_limit"
            raise ValueError(msg)
        if self.maximum_attempts_per_task > self.maximum_total_attempts:
            msg = (
                "orchestration.maximum_attempts_per_task must not exceed "
                "maximum_total_attempts"
            )
            raise ValueError(msg)
        if self.maximum_tool_calls_per_task > self.maximum_total_tool_calls:
            msg = (
                "orchestration.maximum_tool_calls_per_task must not exceed "
                "maximum_total_tool_calls"
            )
            raise ValueError(msg)
        if self.maximum_messages_per_task > self.maximum_total_messages:
            msg = (
                "orchestration.maximum_messages_per_task must not exceed "
                "maximum_total_messages"
            )
            raise ValueError(msg)
        if self.allow_parallel_execution:
            msg = "orchestration.allow_parallel_execution must remain false in Phase 8"
            raise ValueError(msg)
        if self.allow_dynamic_tasks:
            msg = "orchestration.allow_dynamic_tasks must remain false in Phase 8"
            raise ValueError(msg)
        if self.allow_recursive_agents:
            msg = "orchestration.allow_recursive_agents must remain false in Phase 8"
            raise ValueError(msg)
        return self


class SecuritySettings(ConfigModel):
    """Mandatory local-first safety switches."""

    local_only: bool
    original_files_read_only: bool
    deletion_blocked: bool
    unrestricted_shell_blocked: bool
    restrict_writes_to_project: bool
    require_approval_for_sensitive_actions: bool

    def critical_controls_enabled(self) -> bool:
        """Return true only when all Phase 0 critical controls are enabled."""
        return (
            self.local_only
            and self.original_files_read_only
            and self.deletion_blocked
            and self.unrestricted_shell_blocked
            and self.restrict_writes_to_project
            and self.require_approval_for_sensitive_actions
        )


class SentinelForgeSettings(BaseSettings):
    """Immutable top-level application settings."""

    application: ApplicationSettings
    paths: PathSettings
    database: DatabaseSettings
    logging: LoggingSettings
    tracing: TracingSettings = Field(default_factory=TracingSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    policies: PolicySettings = Field(default_factory=PolicySettings)
    approvals: ApprovalSettings = Field(default_factory=ApprovalSettings)
    evaluations: EvaluationSettings = Field(default_factory=EvaluationSettings)
    releases: ReleaseSettings = Field(default_factory=ReleaseSettings)
    orchestration: OrchestrationSettings = Field(default_factory=OrchestrationSettings)
    security: SecuritySettings
    project_root: Path = Field(default_factory=Path.cwd, exclude=True)

    model_config = SettingsConfigDict(
        env_prefix="SENTINELFORGE_",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Allow environment variables to override YAML initialization values."""
        return env_settings, init_settings, dotenv_settings, file_secret_settings

    def sanitized_dict(self) -> dict[str, Any]:
        """Return configuration suitable for CLI display."""
        root = self.project_root

        def safe_path(path: Path) -> str:
            resolved = path.resolve(strict=False)
            try:
                return str(resolved.relative_to(root))
            except ValueError:
                return "<outside-project>"

        return {
            "application": self.application.model_dump(mode="json"),
            "paths": {
                "data_dir": safe_path(self.paths.data_dir),
                "logs_dir": safe_path(self.paths.logs_dir),
                "sandbox_dir": safe_path(self.paths.sandbox_dir),
                "reports_dir": safe_path(self.paths.reports_dir),
            },
            "database": {
                "path": safe_path(self.database.path),
                "timeout_seconds": self.database.timeout_seconds,
            },
            "logging": {
                "level": self.logging.level,
                "console_enabled": self.logging.console_enabled,
                "file_enabled": self.logging.file_enabled,
                "file_path": safe_path(self.logging.file_path),
            },
            "tracing": {
                **self.tracing.model_dump(mode="json", exclude={"export_directory"}),
                "export_directory": safe_path(self.tracing.export_directory),
            },
            "tools": {
                **self.tools.model_dump(
                    mode="json",
                    exclude={"file_read": {"allowed_roots"}},
                ),
                "file_read": {
                    **self.tools.file_read.model_dump(
                        mode="json",
                        exclude={"allowed_roots"},
                    ),
                    "allowed_roots": [
                        safe_path(root_path) for root_path in self.tools.file_read.allowed_roots
                    ],
                },
            },
            "policies": {
                **self.policies.model_dump(mode="json", exclude={"policy_file"}),
                "policy_file": safe_path(self.policies.policy_file),
            },
            "approvals": self.approvals.model_dump(mode="json"),
            "evaluations": {
                **self.evaluations.model_dump(
                    mode="json",
                    exclude={"datasets_root", "suites_root", "reports_root"},
                ),
                "datasets_root": safe_path(self.evaluations.datasets_root),
                "suites_root": safe_path(self.evaluations.suites_root),
                "reports_root": safe_path(self.evaluations.reports_root),
            },
            "releases": {
                **self.releases.model_dump(
                    mode="json",
                    exclude={"profiles_root", "reports_root", "manifests_root"},
                ),
                "profiles_root": safe_path(self.releases.profiles_root),
                "reports_root": safe_path(self.releases.reports_root),
                "manifests_root": safe_path(self.releases.manifests_root),
            },
            "orchestration": {
                **self.orchestration.model_dump(
                    mode="json",
                    exclude={"agents_root", "workflows_root"},
                ),
                "agents_root": safe_path(self.orchestration.agents_root),
                "workflows_root": safe_path(self.orchestration.workflows_root),
            },
            "security": self.security.model_dump(mode="json"),
        }
