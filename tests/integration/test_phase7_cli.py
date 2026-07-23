"""Phase 7 CLI integration tests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinelforge.cli import app
from sentinelforge.constants import EXIT_SUCCESS
from tests.conftest import clear_sentinelforge_env, write_config
from tests.unit.test_releases_phase7 import _write_phase7_suite, _write_release_profile

EVALUATION_ID_PATTERN = re.compile(r"evaluation-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")
BASELINE_ID_PATTERN = re.compile(r"baseline-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")
CANDIDATE_ID_PATTERN = re.compile(r"candidate-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")
QUALIFICATION_ID_PATTERN = re.compile(r"qualification-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")
COMPARISON_ID_PATTERN = re.compile(r"qualcompare-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}")


@pytest.fixture()
def phase7_cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prepare a temp project with Phase 7 CLI fixtures."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_phase7_suite(tmp_path, suite_id="phase7-cli")
    _write_release_profile(tmp_path, profile_id="phase7-cli", suite_id="phase7-cli")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_phase7_cli_candidate_qualification_manifest_and_comparison(
    phase7_cli_project: Path,
) -> None:
    _ = phase7_cli_project
    runner = CliRunner()

    validate_profile = runner.invoke(
        app,
        ["release-profiles", "validate", "configs/release-profiles/phase7-cli.yaml"],
    )
    first_run = runner.invoke(app, ["evaluations", "run", "phase7-cli"])
    first_evaluation_id = _extract(EVALUATION_ID_PATTERN, first_run.output)
    baseline = runner.invoke(
        app,
        [
            "baselines",
            "create",
            first_evaluation_id,
            "--created-by",
            "pytest",
            "--reason",
            "Phase 7 CLI baseline",
        ],
    )
    baseline_id = _extract(BASELINE_ID_PATTERN, baseline.output)
    second_run = runner.invoke(app, ["evaluations", "run", "phase7-cli"])
    second_evaluation_id = _extract(EVALUATION_ID_PATTERN, second_run.output)
    candidate = runner.invoke(
        app,
        [
            "candidates",
            "create",
            "--name",
            "Phase 7 CLI Candidate",
            "--version",
            "0.1.0-cli",
            "--created-by",
            "pytest",
            "--source-reference",
            "tests/phase7-cli",
        ],
    )
    candidate_id = _extract(CANDIDATE_ID_PATTERN, candidate.output)
    verify_candidate = runner.invoke(app, ["candidates", "verify", candidate_id])
    first_qualification = runner.invoke(
        app,
        [
            "releases",
            "qualify",
            candidate_id,
            "--profile",
            "phase7-cli",
            "--evaluation-run",
            second_evaluation_id,
        ],
    )
    first_qualification_id = _extract(QUALIFICATION_ID_PATTERN, first_qualification.output)
    verify_manifest = runner.invoke(app, ["releases", "verify", first_qualification_id])
    inputs = runner.invoke(app, ["releases", "inputs", first_qualification_id])
    rules = runner.invoke(app, ["releases", "rules", first_qualification_id])
    report = runner.invoke(app, ["releases", "report", first_qualification_id])
    second_qualification = runner.invoke(
        app,
        [
            "releases",
            "qualify",
            candidate_id,
            "--profile",
            "phase7-cli",
            "--evaluation-run",
            second_evaluation_id,
        ],
    )
    second_qualification_id = _extract(QUALIFICATION_ID_PATTERN, second_qualification.output)
    comparison = runner.invoke(
        app,
        ["releases", "compare", first_qualification_id, second_qualification_id],
    )
    comparison_id = _extract(COMPARISON_ID_PATTERN, comparison.output)
    comparisons = runner.invoke(app, ["releases", "comparisons"])
    comparison_show = runner.invoke(app, ["releases", "comparison-show", comparison_id])

    assert validate_profile.exit_code == EXIT_SUCCESS
    assert "Validation: PASS" in validate_profile.output
    assert first_run.exit_code == EXIT_SUCCESS
    assert baseline.exit_code == EXIT_SUCCESS
    assert baseline_id in baseline.output
    assert second_run.exit_code == EXIT_SUCCESS
    assert "Regression: NONE" in second_run.output
    assert candidate.exit_code == EXIT_SUCCESS
    assert verify_candidate.exit_code == EXIT_SUCCESS
    assert "Build candidate verified" in verify_candidate.output
    assert first_qualification.exit_code == EXIT_SUCCESS
    assert "Decision: QUALIFIED" in first_qualification.output
    assert verify_manifest.exit_code == EXIT_SUCCESS
    assert "manifest integrity verified" in verify_manifest.output
    assert inputs.exit_code == EXIT_SUCCESS
    assert "evaluation_run" in inputs.output
    assert "regression_comparison" in inputs.output
    assert rules.exit_code == EXIT_SUCCESS
    assert "phase7-cli-suite-passed" in rules.output
    assert report.exit_code == EXIT_SUCCESS
    assert "Qualification report available" in report.output
    assert second_qualification.exit_code == EXIT_SUCCESS
    assert comparison.exit_code == EXIT_SUCCESS
    assert "Status: NO_CHANGE" in comparison.output
    assert comparisons.exit_code == EXIT_SUCCESS
    assert "NO_CHANGE" in comparisons.output
    assert comparison_show.exit_code == EXIT_SUCCESS
    assert comparison_id in comparison_show.output


def _extract(pattern: re.Pattern[str], output: str) -> str:
    match = pattern.search(output)
    assert match is not None
    return match.group(0)
