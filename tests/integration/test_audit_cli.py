"""Integration tests for the standalone audit CLI surface."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.config.loader import load_settings
from sentinelforge.constants import EXIT_NOT_FOUND
from sentinelforge.models.enums import AuditEventType, Severity
from sentinelforge.storage.database import DatabaseManager
from tests.conftest import clear_sentinelforge_env, write_config


def test_audit_help_exits_zero() -> None:
    result = CliRunner().invoke(app, ["audit", "--help"])

    assert result.exit_code == 0
    assert "list" in result.output
    assert "show" in result.output
    assert "verify" in result.output


def test_audit_list_show_and_verify_are_safe_and_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audit_event_id = _prepare_audit_project(tmp_path, monkeypatch)
    runner = CliRunner()

    listed = runner.invoke(app, ["audit", "list", "--limit", "1"])
    shown = runner.invoke(app, ["audit", "show", str(audit_event_id)])
    verified = runner.invoke(app, ["audit", "verify", "--limit", "10"])

    assert listed.exit_code == 0
    assert "Recent Audit Events" in listed.output
    assert "token=[REDACTED]" in listed.output
    assert "abc123" not in listed.output
    assert shown.exit_code == 0
    assert "Audit Event ID" in shown.output
    assert "[REDACTED]" in shown.output
    assert "[TRUNCATED]" in shown.output
    assert "abc123" not in shown.output
    assert "p" * 240 not in shown.output
    assert verified.exit_code == 0
    assert "Audit verification: PASS" in verified.output
    assert "Events checked: 1" in verified.output


def test_audit_show_not_found_exits_with_not_found(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_audit_project(tmp_path, monkeypatch)

    result = CliRunner().invoke(app, ["audit", "show", "9999"])

    assert result.exit_code == EXIT_NOT_FOUND
    assert "Audit event not found" in result.output


def _prepare_audit_project(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> int:
    clear_sentinelforge_env(monkeypatch)
    write_config(project_root)
    monkeypatch.chdir(project_root)
    settings = load_settings(project_root)
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    return database.insert_audit_event(
        event_type=AuditEventType.RUN_CREATED,
        severity=Severity.INFO,
        message="Created local audit row with token=abc123",
        details={
            "run_id": "run-test",
            "api_token": "abc123",
            "prompt_excerpt": "p" * 600,
        },
    )
