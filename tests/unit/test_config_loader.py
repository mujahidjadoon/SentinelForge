"""Tests for configuration loading and path safety."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from sentinelforge.config.loader import load_settings, validate_project_path
from sentinelforge.exceptions import ConfigValidationError, PathSecurityError
from sentinelforge.models.enums import Environment


def valid_config() -> dict[str, Any]:
    """Return a complete valid Phase 0 config mapping."""
    return {
        "application": {
            "name": "SentinelForge",
            "version": "0.1.0",
            "environment": "development",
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
            "console_enabled": True,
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


def write_config(project_root: Path, config: dict[str, Any]) -> None:
    """Write a test application.yaml under a temporary project root."""
    config_dir = project_root / "configs"
    config_dir.mkdir(parents=True)
    (config_dir / "application.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")


def clear_sentinelforge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove ambient SentinelForge env vars that could affect tests."""
    for key in list(os.environ):
        if key.startswith("SENTINELFORGE_"):
            monkeypatch.delenv(key, raising=False)


def test_loads_valid_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path, valid_config())

    settings = load_settings(tmp_path)

    assert settings.application.name == "SentinelForge"
    assert settings.application.environment is Environment.DEVELOPMENT
    assert settings.database.path == tmp_path / "data" / "sentinelforge.db"


def test_rejects_missing_required_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    config = valid_config()
    del config["application"]["name"]
    write_config(tmp_path, config)

    with pytest.raises(ConfigValidationError):
        load_settings(tmp_path)


def test_rejects_unknown_configuration_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    config = valid_config()
    config["application"]["unexpected"] = "value"
    write_config(tmp_path, config)

    with pytest.raises(ConfigValidationError):
        load_settings(tmp_path)


def test_rejects_paths_outside_project_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    config = valid_config()
    config["paths"]["sandbox_dir"] = "../outside"
    write_config(tmp_path, config)

    with pytest.raises(PathSecurityError):
        load_settings(tmp_path)


def test_accepts_environment_variable_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path, valid_config())
    monkeypatch.setenv("SENTINELFORGE_APPLICATION__ENVIRONMENT", "test")

    settings = load_settings(tmp_path)

    assert settings.application.environment is Environment.TEST


def test_accepts_tracing_environment_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path, valid_config())
    monkeypatch.setenv("SENTINELFORGE_TRACING__DEFAULT_LIST_LIMIT", "7")
    monkeypatch.setenv("SENTINELFORGE_TRACING__EXPORT_DIRECTORY", "sandbox")

    settings = load_settings(tmp_path)

    assert settings.tracing.default_list_limit == 7
    assert settings.tracing.export_directory == tmp_path / "sandbox"


def test_rejects_tracing_export_directory_outside_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    config = valid_config()
    config["tracing"] = {"export_directory": "../outside"}
    write_config(tmp_path, config)

    with pytest.raises(PathSecurityError):
        load_settings(tmp_path)


def test_creates_approved_directories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path, valid_config())

    settings = load_settings(tmp_path)

    assert settings.paths.data_dir.is_dir()
    assert settings.paths.logs_dir.is_dir()
    assert settings.paths.sandbox_dir.is_dir()
    assert settings.paths.reports_dir.is_dir()


def test_validate_project_path_rejects_project_root_as_writable(tmp_path: Path) -> None:
    with pytest.raises(PathSecurityError):
        validate_project_path(tmp_path, tmp_path, purpose="test", writable=True)
