"""Phase 6 CLI integration tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import EXIT_SUCCESS
from tests.conftest import clear_sentinelforge_env, write_config
from tests.unit.test_evaluations_phase6 import _calculator_dataset_payload

EVALUATION_ID_PATTERN = re.compile(r"evaluation-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")
BASELINE_ID_PATTERN = re.compile(r"baseline-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")


@pytest.fixture()
def phase6_cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temp project with a tiny deterministic evaluation suite."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    dataset_root = tmp_path / "datasets" / "evaluations"
    suite_root = tmp_path / "datasets" / "evaluation-suites"
    dataset_root.mkdir(parents=True, exist_ok=True)
    suite_root.mkdir(parents=True, exist_ok=True)
    (dataset_root / "phase6-cli.yaml").write_text(
        yaml.safe_dump(_calculator_dataset_payload()),
        encoding="utf-8",
    )
    (suite_root / "phase6-cli.yaml").write_text(
        yaml.safe_dump(
            {
                "suite_id": "phase6-cli",
                "name": "Phase 6 CLI Suite",
                "version": "1.0.0",
                "description": "Small CLI evaluation suite.",
                "dataset_references": ["datasets/evaluations/phase6-cli.yaml"],
                "required_pass_rate": 100,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_phase6_cli_validate_run_baseline_and_compare(
    phase6_cli_project: Path,
) -> None:
    _ = phase6_cli_project
    runner = CliRunner()

    validate = runner.invoke(
        app,
        ["evaluations", "validate", "datasets/evaluation-suites/phase6-cli.yaml"],
    )
    first_run = runner.invoke(app, ["evaluations", "run", "phase6-cli"])
    evaluation_id = _extract(EVALUATION_ID_PATTERN, first_run.output)
    baseline = runner.invoke(
        app,
        [
            "baselines",
            "create",
            evaluation_id,
            "--created-by",
            "pytest",
            "--reason",
            "CLI baseline",
        ],
    )
    baseline_id = _extract(BASELINE_ID_PATTERN, baseline.output)
    second_run = runner.invoke(app, ["evaluations", "run", "phase6-cli"])
    regressions = runner.invoke(app, ["regressions", "list"])
    baselines = runner.invoke(app, ["baselines", "active", "phase6-cli"])

    assert validate.exit_code == EXIT_SUCCESS
    assert "Validation: PASS" in validate.output
    assert first_run.exit_code == EXIT_SUCCESS
    assert "Outcome: PASS" in first_run.output
    assert baseline.exit_code == EXIT_SUCCESS
    assert baseline_id in baseline.output
    assert second_run.exit_code == EXIT_SUCCESS
    assert "Regression: NONE" in second_run.output
    assert regressions.exit_code == EXIT_SUCCESS
    assert "NO_CHANGE" in regressions.output
    assert baselines.exit_code == EXIT_SUCCESS
    assert baseline_id in baselines.output


def _extract(pattern: re.Pattern[str], output: str) -> str:
    match = pattern.search(output)
    assert match is not None
    return match.group(0)
