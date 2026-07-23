"""Phase 3 Tool Gateway CLI integration tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import (
    EXIT_NOT_FOUND,
    EXIT_SUCCESS,
    EXIT_TOOL_ARGUMENT_ERROR,
    EXIT_TOOL_BLOCKED,
    EXIT_TOOL_EXECUTION_FAILED,
)
from tests.conftest import clear_sentinelforge_env, write_config

ID_PATTERNS = {
    "Run ID": re.compile(r"run-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}"),
    "Tool Call ID": re.compile(r"toolcall-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}"),
    "Evidence ID": re.compile(r"evidence-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}"),
}


@pytest.fixture()
def cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temporary project root for Phase 3 CLI tests."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_document(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_tools_list_show_and_validate(cli_project: Path) -> None:
    runner = CliRunner()

    list_result = runner.invoke(app, ["tools", "list"])
    assert list_result.exit_code == EXIT_SUCCESS
    assert "calculator.execute" in list_result.output
    assert "file.read" in list_result.output
    assert "local_document.search" in list_result.output

    for tool_name in ["calculator.execute", "file.read", "local_document.search"]:
        show_result = runner.invoke(app, ["tools", "show", tool_name])
        assert show_result.exit_code == EXIT_SUCCESS
        assert tool_name in show_result.output
        assert "Argument Schema" in show_result.output

    valid_args = _write_json(
        cli_project,
        "sandbox/args/calculator-valid.json",
        {"expression": "2 + 3"},
    )
    invalid_args = _write_json(cli_project, "sandbox/args/calculator-invalid.json", {"nope": 1})

    valid_result = runner.invoke(
        app,
        ["tools", "validate", "calculator.execute", "--arguments", str(valid_args)],
    )
    invalid_result = runner.invoke(
        app,
        ["tools", "validate", "calculator.execute", "--arguments", str(invalid_args)],
    )
    unknown_result = runner.invoke(
        app,
        ["tools", "validate", "system.shell", "--arguments", str(valid_args)],
    )

    assert valid_result.exit_code == EXIT_SUCCESS
    assert "PASS" in valid_result.output
    assert invalid_result.exit_code == EXIT_TOOL_ARGUMENT_ERROR
    assert unknown_result.exit_code == EXIT_NOT_FOUND


def test_tools_execute_persists_tool_calls_evidence_and_trace(cli_project: Path) -> None:
    runner = CliRunner()
    calc_args = _write_json(
        cli_project,
        "sandbox/args/calculator.json",
        {"expression": "12 + 5 * 2"},
    )
    file_args = _write_json(
        cli_project,
        "sandbox/args/file-read.json",
        {"path": "datasets/documents/sentinelforge-overview.txt"},
    )
    search_args = _write_json(
        cli_project,
        "sandbox/args/search.json",
        {
            "path": "datasets/documents/sentinelforge-overview.txt",
            "query": "Tool Gateway",
            "case_sensitive": False,
            "max_matches": 10,
        },
    )

    calc_result = runner.invoke(
        app,
        ["tools", "execute", "calculator.execute", "--arguments", str(calc_args)],
    )
    file_result = runner.invoke(
        app,
        ["tools", "execute", "file.read", "--arguments", str(file_args)],
    )
    search_result = runner.invoke(
        app,
        ["tools", "execute", "local_document.search", "--arguments", str(search_args)],
    )

    assert calc_result.exit_code == EXIT_SUCCESS
    assert '"result": 22' in calc_result.output
    assert file_result.exit_code == EXIT_SUCCESS
    assert "SentinelForge validates local AI agent actions" in file_result.output
    assert search_result.exit_code == EXIT_SUCCESS
    assert "DOCUMENT_LINES" in search_result.output

    run_id = _extract_id(search_result.output, "Run ID")
    tool_call_id = _extract_id(search_result.output, "Tool Call ID")
    evidence_id = _extract_id(search_result.output, "Evidence ID")

    list_result = runner.invoke(app, ["tool-calls", "list"])
    show_result = runner.invoke(app, ["tool-calls", "show", tool_call_id])
    evidence_show = runner.invoke(app, ["evidence", "show", evidence_id])
    evidence_run = runner.invoke(app, ["evidence", "run", run_id])
    trace_run = runner.invoke(app, ["traces", "run", run_id])

    assert list_result.exit_code == EXIT_SUCCESS
    assert "local_document.search" in list_result.output
    assert show_result.exit_code == EXIT_SUCCESS
    assert "local_document.search" in show_result.output
    assert evidence_show.exit_code == EXIT_SUCCESS
    assert "DOCUMENT_LINES" in evidence_show.output
    assert evidence_run.exit_code == EXIT_SUCCESS
    assert "DOCUMENT_LINES" in evidence_run.output
    assert trace_run.exit_code == EXIT_SUCCESS
    assert "tool_call" in trace_run.output
    assert "TOOL_REQUESTED" in trace_run.output


def test_tool_cli_exit_codes_for_failure_categories(cli_project: Path) -> None:
    runner = CliRunner()
    invalid_expression = _write_json(
        cli_project,
        "sandbox/args/invalid-expression.json",
        {"expression": "1 / 0"},
    )
    invalid_schema = _write_json(
        cli_project,
        "sandbox/args/invalid-schema.json",
        {"missing": "expression"},
    )
    traversal = _write_json(cli_project, "sandbox/args/traversal.json", {"path": "../README.md"})
    missing = _write_json(
        cli_project,
        "sandbox/args/missing.json",
        {"path": "datasets/documents/missing.txt"},
    )
    search = _write_json(
        cli_project,
        "sandbox/args/search-ok.json",
        {"path": "datasets/documents/sentinelforge-overview.txt", "query": "Tool Gateway"},
    )

    invalid_expression_result = runner.invoke(
        app,
        ["tools", "execute", "calculator.execute", "--arguments", str(invalid_expression)],
    )
    unknown_tool_result = runner.invoke(
        app,
        ["tools", "execute", "system.shell", "--arguments", str(invalid_expression)],
    )
    invalid_schema_result = runner.invoke(
        app,
        ["tools", "execute", "calculator.execute", "--arguments", str(invalid_schema)],
    )
    traversal_result = runner.invoke(
        app,
        ["tools", "execute", "file.read", "--arguments", str(traversal)],
    )
    missing_result = runner.invoke(
        app,
        ["tools", "execute", "file.read", "--arguments", str(missing)],
    )
    search_result = runner.invoke(
        app,
        ["tools", "execute", "local_document.search", "--arguments", str(search)],
    )
    unknown_tool_call = runner.invoke(
        app,
        ["tool-calls", "show", "toolcall-20260101t000000z-deadbeef"],
    )
    unknown_evidence = runner.invoke(
        app,
        ["evidence", "show", "evidence-20260101t000000z-deadbeef"],
    )

    assert invalid_expression_result.exit_code == EXIT_TOOL_EXECUTION_FAILED
    assert unknown_tool_result.exit_code == EXIT_NOT_FOUND
    assert invalid_schema_result.exit_code == EXIT_TOOL_ARGUMENT_ERROR
    assert traversal_result.exit_code == EXIT_TOOL_BLOCKED
    assert missing_result.exit_code == EXIT_TOOL_BLOCKED
    assert search_result.exit_code == EXIT_SUCCESS
    assert unknown_tool_call.exit_code == EXIT_NOT_FOUND
    assert unknown_evidence.exit_code == EXIT_NOT_FOUND


def _write_document(project_root: Path) -> None:
    path = project_root / "datasets" / "documents" / "sentinelforge-overview.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(
            [
                "1. SentinelForge validates local AI agent actions with deterministic test runs.",
                "2. The core harness keeps task input, agent output, evidence, "
                "and evaluation separate.",
                "3. The Phase 3 Tool Gateway is the only approved path for "
                "built-in tool execution.",
                "4. File reads are restricted to configured project-local roots.",
            ]
        ),
        encoding="utf-8",
    )


def _write_json(project_root: Path, relative_path: str, payload: object) -> Path:
    path = project_root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _extract_id(output: str, label: str) -> str:
    pattern = ID_PATTERNS[label]
    match = pattern.search(output)
    if match is None:
        raise AssertionError(f"{label} not found in output:\n{output}")
    return match.group(0)
