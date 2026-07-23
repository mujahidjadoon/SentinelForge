"""Phase 8 orchestration CLI integration tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import EXIT_SUCCESS
from tests.conftest import clear_sentinelforge_env, write_config
from tests.unit.test_orchestrations_phase8 import _write_profiles, _write_success_workflow

ORCHESTRATION_ID_PATTERN = re.compile(r"orchestration-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")


@pytest.fixture()
def phase8_cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temp project with Phase 8 local workflow resources."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_profiles(tmp_path)
    _write_success_workflow(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_phase8_cli_profile_workflow_and_run_commands(phase8_cli_project: Path) -> None:
    _ = phase8_cli_project
    runner = CliRunner()

    profile = runner.invoke(app, ["agent-profiles", "validate", "configs/agents/researcher.yaml"])
    workflow = runner.invoke(app, ["workflows", "analyze", "phase8-success"])
    create = runner.invoke(
        app,
        [
            "orchestrations",
            "create",
            "--workflow",
            "phase8-success",
            "--task",
            "Prepare a CLI orchestration review.",
            "--requested-by",
            "pytest",
        ],
    )
    run_id = _orchestration_id(create.output)
    execute = runner.invoke(app, ["orchestrations", "run", run_id])
    show = runner.invoke(app, ["orchestrations", "show", run_id])
    tasks = runner.invoke(app, ["orchestrations", "tasks", run_id])
    messages = runner.invoke(app, ["orchestrations", "messages", run_id])
    events = runner.invoke(app, ["orchestrations", "events", run_id])
    result = runner.invoke(app, ["orchestrations", "result", run_id])
    verify = runner.invoke(app, ["orchestrations", "verify", run_id])

    assert profile.exit_code == EXIT_SUCCESS
    assert "Validation: PASS" in profile.output
    assert workflow.exit_code == EXIT_SUCCESS
    assert "no-findings" in workflow.output
    assert create.exit_code == EXIT_SUCCESS
    assert "Orchestration created" in create.output
    assert execute.exit_code == EXIT_SUCCESS
    assert "Status: COMPLETED" in execute.output
    assert show.exit_code == EXIT_SUCCESS
    assert tasks.exit_code == EXIT_SUCCESS
    assert "SUCCEEDED" in tasks.output
    assert messages.exit_code == EXIT_SUCCESS
    assert "Task result" in messages.output
    assert events.exit_code == EXIT_SUCCESS
    assert "orchestration.completed" in events.output
    assert result.exit_code == EXIT_SUCCESS
    assert "Outcome: SUCCESS" in result.output
    assert verify.exit_code == EXIT_SUCCESS
    assert "PASS" in verify.output


def _orchestration_id(output: str) -> str:
    match = ORCHESTRATION_ID_PATTERN.search(output)
    assert match is not None
    return match.group(0)
