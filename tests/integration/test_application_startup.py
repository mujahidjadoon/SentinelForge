"""Integration tests for startup and CLI health checks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.config.loader import load_settings
from sentinelforge.constants import SCHEMA_VERSION
from sentinelforge.main import STARTUP_MESSAGES, initialize_application
from sentinelforge.storage.database import DatabaseManager


def valid_config() -> dict[str, Any]:
    """Return a complete valid Phase 0 config mapping."""
    return {
        "application": {
            "name": "SentinelForge",
            "version": "0.1.0",
            "environment": "test",
        },
        "paths": {
            "data_dir": "data",
            "logs_dir": "logs",
            "sandbox_dir": "sandbox",
            "reports_dir": "reports",
        },
        "database": {
            "path": "data/sentinelforge.db",
            "timeout_seconds": 5,
        },
        "logging": {
            "level": "INFO",
            "console_enabled": False,
            "file_enabled": True,
            "file_path": "logs/sentinelforge.log",
        },
        "security": {
            "local_only": True,
            "original_files_read_only": True,
            "deletion_blocked": True,
            "unrestricted_shell_blocked": True,
            "restrict_writes_to_project": True,
            "require_approval_for_sensitive_actions": True,
        },
    }


def write_config(project_root: Path) -> None:
    """Write a temporary project config."""
    config_dir = project_root / "configs"
    config_dir.mkdir()
    (config_dir / "application.yaml").write_text(yaml.safe_dump(valid_config()), encoding="utf-8")


def clear_sentinelforge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove ambient SentinelForge env vars that could affect tests."""
    for key in list(os.environ):
        if key.startswith("SENTINELFORGE_"):
            monkeypatch.delenv(key, raising=False)


def test_application_initializes_successfully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)

    messages = initialize_application(tmp_path)

    assert messages == STARTUP_MESSAGES
    assert (tmp_path / "data" / "sentinelforge.db").is_file()


def test_init_command_outputs_expected_startup_messages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    result = runner.invoke(app, ["init"])

    assert result.exit_code == 0
    assert result.output.strip().splitlines() == list(STARTUP_MESSAGES)


def test_repeated_initialization_does_not_corrupt_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)

    initialize_application(tmp_path)
    initialize_application(tmp_path)

    settings = load_settings(tmp_path)
    status = DatabaseManager.from_settings(settings).status()

    assert status.schema_version == str(SCHEMA_VERSION)
    assert status.migration_count == SCHEMA_VERSION


def test_doctor_command_passes_in_valid_temporary_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "PASS" in result.output
