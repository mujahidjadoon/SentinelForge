"""Phase 2 trace CLI integration tests."""

from __future__ import annotations

import json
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
    """Prepare a temporary project root for trace CLI tests."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_trace_cli_lists_shows_resolves_and_exports(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())
    runner = CliRunner()

    run_result = runner.invoke(app, ["run", str(task_file)])
    run_id = _extract_value(run_result.output, "Run ID")

    list_result = runner.invoke(app, ["traces", "list"])
    assert list_result.exit_code == EXIT_SUCCESS
    assert "echo-task-001" in list_result.output
    assert "COMPLETED" in list_result.output

    run_trace_result = runner.invoke(app, ["traces", "run", run_id])
    assert run_trace_result.exit_code == EXIT_SUCCESS
    assert "Trace Status: COMPLETED" in run_trace_result.output
    trace_id = _extract_value(run_trace_result.output, "Trace ID")

    show_result = runner.invoke(app, ["traces", "show", trace_id])
    assert show_result.exit_code == EXIT_SUCCESS
    assert "Timeline" in show_result.output
    assert "TASK_VALIDATION_STARTED" in show_result.output

    output = cli_project / "reports" / f"{trace_id}.json"
    export_result = runner.invoke(
        app,
        ["traces", "export", trace_id, "--output", str(output)],
    )
    assert export_result.exit_code == EXIT_SUCCESS
    exported = json.loads(output.read_text(encoding="utf-8"))
    assert exported["export_schema_version"] == "1.0"
    assert exported["trace"]["trace_id"] == trace_id
    assert exported["events"][0]["sequence_number"] == 1


def test_trace_cli_failed_run_and_unknown_ids(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["agent_id"] = "unregistered-agent"
    task_file = write_task_file(cli_project, payload)
    runner = CliRunner()

    run_result = runner.invoke(app, ["run", str(task_file)])
    run_id = _extract_value(run_result.output, "Run ID")

    trace_result = runner.invoke(app, ["traces", "run", run_id])
    assert run_result.exit_code == EXIT_EXECUTION_FAILED
    assert trace_result.exit_code == EXIT_SUCCESS
    assert "Trace Status: FAILED" in trace_result.output
    assert "agent_lookup" in trace_result.output

    unknown_trace = runner.invoke(app, ["traces", "show", "trace-20260101t000000z-deadbeef"])
    unknown_run = runner.invoke(app, ["traces", "run", "run-20260101t000000z-deadbeef"])

    assert unknown_trace.exit_code == EXIT_NOT_FOUND
    assert unknown_run.exit_code == EXIT_NOT_FOUND


def test_trace_cli_evaluation_mismatch_exit_code_unchanged(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["expected_output"] = {"message": "wrong"}
    task_file = write_task_file(cli_project, payload)

    run_result = CliRunner().invoke(app, ["run", str(task_file)])

    assert run_result.exit_code == EXIT_EVALUATION_FAILED
    assert "Execution: SUCCESS" in run_result.output
    assert "Evaluation: FAIL" in run_result.output


def test_trace_export_path_and_overwrite_controls(cli_project: Path) -> None:
    task_file = write_task_file(cli_project, valid_task_payload())
    runner = CliRunner()
    run_result = runner.invoke(app, ["run", str(task_file)])
    run_id = _extract_value(run_result.output, "Run ID")
    trace_id = _extract_value(runner.invoke(app, ["traces", "run", run_id]).output, "Trace ID")
    output = cli_project / "reports" / "trace.json"

    first = runner.invoke(app, ["traces", "export", trace_id, "--output", str(output)])
    second = runner.invoke(app, ["traces", "export", trace_id, "--output", str(output)])
    third = runner.invoke(
        app,
        ["traces", "export", trace_id, "--output", str(output), "--overwrite"],
    )
    outside = runner.invoke(
        app,
        ["traces", "export", trace_id, "--output", str(cli_project / "data" / "trace.json")],
    )

    assert first.exit_code == EXIT_SUCCESS
    assert second.exit_code == EXIT_VALIDATION_ERROR
    assert third.exit_code == EXIT_SUCCESS
    assert outside.exit_code == EXIT_VALIDATION_ERROR


def test_exported_trace_does_not_include_secret_like_task_input(cli_project: Path) -> None:
    payload = valid_task_payload()
    payload["input"] = {"message": "api_key=super-secret"}
    payload["expected_output"] = {"message": "api_key=super-secret"}
    task_file = write_task_file(cli_project, payload)
    runner = CliRunner()
    run_result = runner.invoke(app, ["run", str(task_file)])
    run_id = _extract_value(run_result.output, "Run ID")
    trace_id = _extract_value(runner.invoke(app, ["traces", "run", run_id]).output, "Trace ID")
    output = cli_project / "reports" / "secret-trace.json"

    export_result = runner.invoke(app, ["traces", "export", trace_id, "--output", str(output)])

    assert export_result.exit_code == EXIT_SUCCESS
    encoded = output.read_text(encoding="utf-8")
    assert "super-secret" not in encoded


def _extract_value(output: str, label: str) -> str:
    for line in output.splitlines():
        stripped = line.strip().strip("\u2502").strip()
        prefix = f"{label}: "
        if stripped.startswith(prefix):
            return stripped.removeprefix(prefix).strip()
    raise AssertionError(f"{label} not found in CLI output:\n{output}")
