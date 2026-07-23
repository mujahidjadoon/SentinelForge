"""Phase 1 CLI integration tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import (
    EXIT_EVALUATION_FAILED,
    EXIT_EXECUTION_FAILED,
    EXIT_NOT_FOUND,
    EXIT_SUCCESS,
    EXIT_VALIDATION_ERROR,
)
from tests.conftest import (
    clear_sentinelforge_env,
    valid_task_payload,
    write_config,
    write_task_file,
)


@pytest.fixture()
def cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temporary project root and chdir into it for CLI tests."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_agents_list_works(cli_project: Path) -> None:
    result = CliRunner().invoke(app, ["agents", "list"])

    assert result.exit_code == 0
    assert "deterministic-echo-agent" in result.output


def test_task_validate_accepts_valid_task(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())

    result = CliRunner().invoke(app, ["task", "validate", str(task_file)])

    assert result.exit_code == 0
    assert "PASS" in result.output


def test_task_validate_rejects_invalid_task(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["task_id"] = "Invalid Uppercase"
    task_file = write_task_file(cli_project, payload)

    result = CliRunner().invoke(app, ["task", "validate", str(task_file)])

    assert result.exit_code == EXIT_VALIDATION_ERROR
    assert "FAIL" in result.output


def test_task_validate_rejects_unsupported_extension(cli_project: Path) -> None:
    path = cli_project / "datasets" / "tasks" / "task.txt"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")

    result = CliRunner().invoke(app, ["task", "validate", str(path)])

    assert result.exit_code == EXIT_VALIDATION_ERROR


def test_run_pass_returns_exit_code_zero(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())

    result = CliRunner().invoke(app, ["run", str(task_file)])

    assert result.exit_code == EXIT_SUCCESS
    assert "Evaluation: PASS" in result.output


def test_run_mismatch_returns_documented_nonzero(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": "wrong"}
    task_file = write_task_file(cli_project, payload)

    result = CliRunner().invoke(app, ["run", str(task_file)])

    assert result.exit_code == EXIT_EVALUATION_FAILED
    assert "Execution: SUCCESS" in result.output
    assert "Evaluation: FAIL" in result.output


def test_no_expectation_behavior_matches_documentation(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload.pop("expected_output")
    task_file = write_task_file(cli_project, payload)

    result = CliRunner().invoke(app, ["run", str(task_file)])

    assert result.exit_code == EXIT_SUCCESS
    assert "Evaluation: NOT_EVALUATED" in result.output


def test_unknown_agent_returns_nonzero_and_does_not_dynamic_load(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["agent_id"] = "unregistered-agent"
    payload["input"] = {
        "message": "Hello SentinelForge",
        "module": "sentinelforge.adapters.deterministic",
    }
    task_file = write_task_file(cli_project, payload)

    result = CliRunner().invoke(app, ["run", str(task_file)])

    assert result.exit_code == EXIT_EXECUTION_FAILED
    assert "Registered agent not found" in result.output
    assert "Execution: FAILURE" in result.output


def test_runs_list_shows_persisted_run(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())
    runner = CliRunner()
    runner.invoke(app, ["run", str(task_file)])

    result = runner.invoke(app, ["runs", "list"])

    assert result.exit_code == 0
    assert "echo-task-001" in result.output


def test_runs_show_returns_details(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())
    runner = CliRunner()
    run_result = runner.invoke(app, ["run", str(task_file)])
    run_id = _extract_run_id(run_result.output)

    result = runner.invoke(app, ["runs", "show", run_id])

    assert result.exit_code == 0
    assert "Evidence:" in result.output
    assert "deterministic-echo-agent" in result.output


def test_unknown_run_returns_nonzero(cli_project: Path) -> None:
    result = CliRunner().invoke(app, ["runs", "show", "run-20260101t000000z-deadbeef"])

    assert result.exit_code == EXIT_NOT_FOUND


def test_existing_phase_0_cli_commands_still_pass(cli_project: Path) -> None:
    runner = CliRunner()

    assert runner.invoke(app, ["version"]).exit_code == 0
    assert runner.invoke(app, ["doctor"]).exit_code == 0
    assert runner.invoke(app, ["init"]).exit_code == 0
    assert runner.invoke(app, ["config", "show"]).exit_code == 0
    assert runner.invoke(app, ["db", "status"]).exit_code == 0


def _extract_run_id(output: str) -> str:
    for line in output.splitlines():
        stripped = line.strip(" │")
        if stripped.startswith("Run ID: "):
            return stripped.removeprefix("Run ID: ").strip()
    raise AssertionError("Run ID not found in CLI output")
