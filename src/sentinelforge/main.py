"""Application startup orchestration."""

from __future__ import annotations

from pathlib import Path

from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.logging.setup import setup_logging
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import AuditEventType, Severity
from sentinelforge.services.application import register_active_policy_set
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.tools.builtins import register_builtin_tool_definitions

STARTUP_MESSAGES = (
    "SentinelForge initialized.",
    "Database connected.",
    "Configuration loaded.",
)


def initialize_application(project_root: str | Path | None = None) -> tuple[str, ...]:
    """Load configuration, initialize storage, configure logging, and audit startup."""
    settings = load_settings(project_root)
    return initialize_with_settings(settings)


def initialize_with_settings(settings: SentinelForgeSettings) -> tuple[str, ...]:
    """Initialize application services using an already validated settings object."""
    logger = setup_logging(settings)
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    with database.connection() as connection:
        timestamp = utc_now()
        register_builtin_tool_definitions(connection, timestamp=timestamp)
        register_active_policy_set(connection, settings, loaded_at=timestamp)
    database.insert_audit_event(
        event_type=AuditEventType.SYSTEM_INITIALIZED,
        severity=Severity.INFO,
        message="SentinelForge initialization completed.",
        details={
            "environment": settings.application.environment.value,
            "local_only": settings.security.local_only,
        },
    )
    logger.debug("SentinelForge initialization completed.")
    return STARTUP_MESSAGES
