"""Phase 4 policy CLI integration tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import EXIT_POLICY_DENIED, EXIT_SUCCESS
from tests.conftest import clear_sentinelforge_env, write_config

TOOL_CALL_ID_PATTERN = re.compile(r"toolcall-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")


@pytest.fixture()
def policy_cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temporary project root with an explicit test policy."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    document = tmp_path / "datasets" / "documents" / "sentinelforge-overview.txt"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("Tool Gateway policy fixture\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_policy_cli_validate_analyze_simulate_and_lookup(policy_cli_project: Path) -> None:
    runner = CliRunner()
    calc_args = _write_json(
        policy_cli_project,
        "sandbox/args/calculator.json",
        {"expression": "2 + 3"},
    )

    validate = runner.invoke(app, ["policies", "validate"])
    analyze = runner.invoke(app, ["policies", "analyze"])
    show = runner.invoke(app, ["policies", "show"])
    rules = runner.invoke(app, ["policies", "rules"])
    simulate_allow = runner.invoke(
        app,
        ["policies", "simulate", "calculator.execute", "--arguments", str(calc_args)],
    )
    simulate_deny = runner.invoke(
        app,
        [
            "policies",
            "simulate",
            "calculator.execute",
            "--arguments",
            str(calc_args),
            "--agent-id",
            "other-agent",
        ],
    )
    execute = runner.invoke(
        app,
        ["tools", "execute", "calculator.execute", "--arguments", str(calc_args)],
    )

    assert validate.exit_code == EXIT_SUCCESS
    assert "PASS" in validate.output
    assert analyze.exit_code == EXIT_SUCCESS
    assert "Policy Analysis" in analyze.output
    assert show.exit_code == EXIT_SUCCESS
    assert "sentinelforge-test-policy" in show.output
    assert rules.exit_code == EXIT_SUCCESS
    assert "allow-test-tool-agent-tools" in rules.output
    assert simulate_allow.exit_code == EXIT_SUCCESS
    assert "ALLOW" in simulate_allow.output
    assert simulate_deny.exit_code == EXIT_POLICY_DENIED
    assert "DENY" in simulate_deny.output
    assert execute.exit_code == EXIT_SUCCESS

    match = TOOL_CALL_ID_PATTERN.search(execute.output)
    assert match is not None
    tool_call_id = match.group(0)
    decision = runner.invoke(app, ["policy-decisions", "tool-call", tool_call_id])
    decisions = runner.invoke(app, ["policy-decisions", "list"])

    assert decision.exit_code == EXIT_SUCCESS
    assert "ALLOW" in decision.output
    assert decisions.exit_code == EXIT_SUCCESS
    assert "ALLOW" in decisions.output


def _write_json(project_root: Path, relative_path: str, payload: object) -> Path:
    path = project_root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path
