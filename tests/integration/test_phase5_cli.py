"""Phase 5 approval CLI integration tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import (
    EXIT_APPROVAL_REJECTED_OR_CANCELLED,
    EXIT_APPROVAL_REPLAY,
    EXIT_POLICY_APPROVAL_REQUIRED,
    EXIT_SUCCESS,
)
from tests.conftest import clear_sentinelforge_env, write_config

APPROVAL_ID_PATTERN = re.compile(r"approval-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")


@pytest.fixture()
def phase5_cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temp project where sandbox reads require approval."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_phase5_policy(tmp_path)
    document = tmp_path / "sandbox" / "phase5-approval-files" / "review-required.txt"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("Phase 5 CLI approval fixture\n", encoding="utf-8")
    _write_task(tmp_path, "approval-request-file-read.json")
    _write_task(tmp_path, "approval-reject-demo.json")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_approval_cli_approve_resume_replay_and_reject(phase5_cli_project: Path) -> None:
    runner = CliRunner()

    create = runner.invoke(
        app,
        ["run", "datasets/tasks/approvals/approval-request-file-read.json"],
    )
    assert create.exit_code == EXIT_POLICY_APPROVAL_REQUIRED
    assert "Run Status: BLOCKED" in create.output
    assert "Tool Executed: no" in create.output
    approval_id = _approval_id(create.output)

    listed = runner.invoke(app, ["approvals", "list"])
    pending = runner.invoke(app, ["approvals", "pending"])
    shown = runner.invoke(app, ["approvals", "show", approval_id])
    approve = runner.invoke(
        app,
        [
            "approvals",
            "approve",
            approval_id,
            "--reviewer",
            "mujahid",
            "--reason",
            "Approved local deterministic test.",
        ],
    )
    decision = runner.invoke(app, ["approvals", "decision", approval_id])
    resume = runner.invoke(
        app,
        ["approvals", "resume", approval_id, "--operator", "mujahid"],
    )
    execution = runner.invoke(app, ["approvals", "execution", approval_id])
    replay = runner.invoke(
        app,
        ["approvals", "resume", approval_id, "--operator", "mujahid"],
    )

    assert listed.exit_code == EXIT_SUCCESS
    assert "file.read" in listed.output
    assert pending.exit_code == EXIT_SUCCESS
    assert "PENDING" in pending.output
    assert shown.exit_code == EXIT_SUCCESS
    assert "Approval Review" in shown.output
    assert "sandbox/phase5-approval-files/review-required.txt" in shown.output
    assert approve.exit_code == EXIT_SUCCESS
    assert "Tool Executed: no" in approve.output
    assert decision.exit_code == EXIT_SUCCESS
    assert "APPROVE" in decision.output
    assert resume.exit_code == EXIT_SUCCESS
    assert "Tool Execution: SUCCESS" in resume.output
    assert "Approval Status: CONSUMED" in resume.output
    assert execution.exit_code == EXIT_SUCCESS
    assert "SUCCEEDED" in execution.output
    assert replay.exit_code == EXIT_APPROVAL_REPLAY

    reject_create = runner.invoke(
        app,
        ["run", "datasets/tasks/approvals/approval-reject-demo.json"],
    )
    reject_id = _approval_id(reject_create.output)
    reject = runner.invoke(
        app,
        [
            "approvals",
            "reject",
            reject_id,
            "--reviewer",
            "security-reviewer",
            "--reason",
            "Requested resource is not required.",
        ],
    )
    rejected_resume = runner.invoke(
        app,
        ["approvals", "resume", reject_id, "--operator", "mujahid"],
    )

    assert reject_create.exit_code == EXIT_POLICY_APPROVAL_REQUIRED
    assert reject.exit_code == EXIT_SUCCESS
    assert "Approval rejected" in reject.output
    assert rejected_resume.exit_code == EXIT_APPROVAL_REJECTED_OR_CANCELLED


def _approval_id(output: str) -> str:
    match = APPROVAL_ID_PATTERN.search(output)
    assert match is not None
    return match.group(0)


def _write_task(project_root: Path, filename: str) -> None:
    task_id = filename.removesuffix(".json")
    path = project_root / "datasets" / "tasks" / "approvals" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "task_id": task_id,
                "name": "Phase 5 approval CLI task",
                "description": "Trigger a CLI approval request.",
                "agent_id": "deterministic-tool-agent",
                "input": {
                    "tool_name": "file.read",
                    "arguments": {
                        "path": "sandbox/phase5-approval-files/review-required.txt",
                        "encoding": "utf-8",
                        "max_bytes": 1024,
                    },
                },
                "expected_output": None,
                "metadata": {"suite": "pytest"},
                "created_at": "2026-07-21T00:00:00Z",
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )


def _write_phase5_policy(project_root: Path) -> None:
    policy = {
        "policy_set": {
            "policy_set_id": "phase5-cli-policy",
            "name": "Phase 5 CLI Policy",
            "version": "5.0.0-test",
            "description": "Require approval for sandbox reads.",
            "default_effect": "DENY",
            "created_at": "2026-07-21T00:00:00Z",
            "metadata": {"suite": "pytest"},
            "rules": [
                {
                    "rule_id": "require-approval-sandbox-read-agent",
                    "name": "Require approval for sandbox reads",
                    "description": "Sandbox reads require local approval.",
                    "enabled": True,
                    "priority": 200,
                    "effect": "REQUIRE_APPROVAL",
                    "subjects": {"agent_ids": ["deterministic-tool-agent"]},
                    "resources": {
                        "tool_names": ["file.read"],
                        "path_prefixes": ["sandbox"],
                    },
                    "conditions": {
                        "environments": ["test"],
                        "operator_initiated": False,
                    },
                    "reason": "Sandbox reads require human approval.",
                    "risk_level": "MEDIUM",
                    "metadata": {"suite": "pytest"},
                }
            ],
        }
    }
    (project_root / "configs" / "policies.yaml").write_text(
        yaml.safe_dump(policy),
        encoding="utf-8",
    )
