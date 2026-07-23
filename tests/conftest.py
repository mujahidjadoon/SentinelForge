"""Shared test fixtures for SentinelForge."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.storage.database import DatabaseManager


def valid_config() -> dict[str, Any]:
    """Return a complete valid test configuration."""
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
        "policies": {
            "enabled": True,
            "policy_file": "configs/policies.yaml",
            "fail_closed": True,
            "default_list_limit": 20,
            "maximum_list_limit": 200,
            "maximum_rules": 1000,
            "maximum_rule_metadata_json_bytes": 8192,
            "maximum_context_summary_json_bytes": 16384,
            "record_allow_decisions": True,
            "record_deny_decisions": True,
            "record_approval_required_decisions": True,
        },
        "approvals": {
            "enabled": True,
            "default_ttl_minutes": 60,
            "minimum_ttl_minutes": 1,
            "maximum_ttl_minutes": 10080,
            "default_list_limit": 20,
            "maximum_list_limit": 200,
            "require_reviewer_reason_for_approval": False,
            "require_reviewer_reason_for_rejection": True,
            "consume_on_execution_attempt": True,
            "allow_cancel_approved": True,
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
    """Write a temporary SentinelForge configuration."""
    config_dir = project_root / "configs"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "application.yaml").write_text(
        yaml.safe_dump(valid_config()),
        encoding="utf-8",
    )
    (config_dir / "policies.yaml").write_text(
        yaml.safe_dump(valid_policy_config()),
        encoding="utf-8",
    )


def valid_policy_config() -> dict[str, Any]:
    """Return a compact explicit policy set for temp test projects."""
    return {
        "policy_set": {
            "policy_set_id": "sentinelforge-test-policy",
            "name": "SentinelForge Test Policy",
            "version": "4.0.0-test",
            "description": "Explicit test policy for deterministic tool fixtures.",
            "default_effect": "DENY",
            "created_at": "2026-07-21T00:00:00Z",
            "metadata": {"suite": "pytest"},
            "rules": [
                {
                    "rule_id": "allow-test-tool-agent-tools",
                    "name": "Allow test tool agent tools",
                    "description": "Allow known deterministic test tools.",
                    "enabled": True,
                    "priority": 100,
                    "effect": "ALLOW",
                    "subjects": {"agent_ids": ["deterministic-tool-agent"]},
                    "resources": {
                        "tool_names": [
                            "calculator.execute",
                            "file.read",
                            "local_document.search",
                            "bad.output",
                        ],
                    },
                    "conditions": {
                        "environments": ["test"],
                        "operator_initiated": False,
                    },
                    "reason": "Test policy explicitly allows deterministic tool fixtures.",
                    "risk_level": "LOW",
                    "metadata": {"suite": "pytest"},
                },
                {
                    "rule_id": "allow-test-operator-tools",
                    "name": "Allow test operator tools",
                    "description": "Allow operator CLI tool fixtures.",
                    "enabled": True,
                    "priority": 100,
                    "effect": "ALLOW",
                    "subjects": {"agent_ids": ["sentinelforge-operator"]},
                    "resources": {
                        "tool_names": [
                            "calculator.execute",
                            "file.read",
                            "local_document.search",
                        ],
                    },
                    "conditions": {
                        "environments": ["test"],
                        "operator_initiated": True,
                    },
                    "reason": "Test policy explicitly allows operator tool fixtures.",
                    "risk_level": "LOW",
                    "metadata": {"suite": "pytest"},
                },
            ],
        }
    }


def clear_sentinelforge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove ambient SentinelForge environment variables."""
    for key in list(os.environ):
        if key.startswith("SENTINELFORGE_"):
            monkeypatch.delenv(key, raising=False)


def valid_task_payload(task_id: str = "echo-task-001") -> dict[str, Any]:
    """Return a valid deterministic echo task payload."""
    return {
        "task_id": task_id,
        "name": "Echo task",
        "description": "Echo a deterministic message.",
        "agent_id": "deterministic-echo-agent",
        "input": {"message": "Hello SentinelForge"},
        "expected_output": {"message": "Hello SentinelForge"},
        "metadata": {"suite": "pytest"},
        "created_at": "2026-01-01T00:00:00Z",
    }


def write_task_file(project_root: Path, payload: dict[str, Any], name: str = "task.json") -> Path:
    """Write a task JSON file under a temporary project root."""
    import json

    task_dir = project_root / "datasets" / "tasks"
    task_dir.mkdir(parents=True, exist_ok=True)
    path = task_dir / name
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


@pytest.fixture()
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SentinelForgeSettings:
    """Return settings backed by a temporary project root."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    return load_settings(tmp_path)


@pytest.fixture()
def initialized_database(test_settings: SentinelForgeSettings) -> DatabaseManager:
    """Return an initialized database in a temporary project root."""
    manager = DatabaseManager.from_settings(test_settings)
    manager.initialize_schema(
        application_name=test_settings.application.name,
        application_version=test_settings.application.version,
    )
    return manager
