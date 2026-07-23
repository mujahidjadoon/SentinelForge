"""Idempotent standard-library logging setup."""

from __future__ import annotations

import logging
import time
from logging.handlers import RotatingFileHandler

from sentinelforge.config.models import SentinelForgeSettings

LOGGER_NAME = "sentinelforge"
MANAGED_HANDLER_ATTR = "_sentinelforge_managed"


class UTCFormatter(logging.Formatter):
    """Logging formatter that renders timestamps in UTC."""

    def converter(self, timestamp: float | None) -> time.struct_time:
        """Convert log timestamps to UTC."""
        return time.gmtime(timestamp)


def setup_logging(settings: SentinelForgeSettings) -> logging.Logger:
    """Configure SentinelForge logging without accumulating duplicate handlers."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(settings.logging.level)
    logger.propagate = False

    for handler in list(logger.handlers):
        if getattr(handler, MANAGED_HANDLER_ATTR, False):
            logger.removeHandler(handler)
            handler.close()

    formatter = UTCFormatter(
        fmt="%(asctime)sZ %(name)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    if settings.logging.console_enabled:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.setLevel(settings.logging.level)
        setattr(console_handler, MANAGED_HANDLER_ATTR, True)
        logger.addHandler(console_handler)

    if settings.logging.file_enabled:
        settings.logging.file_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            settings.logging.file_path,
            maxBytes=1_048_576,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(settings.logging.level)
        setattr(file_handler, MANAGED_HANDLER_ATTR, True)
        logger.addHandler(file_handler)

    return logger
