"""Phase 6 evidence-based evaluation unit tests."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.baselines import BaselineManager
from sentinelforge.evaluations.loader import EvaluationLoader
from sentinelforge.evaluations.runner import EvaluationRunner
from sentinelforge.exceptions import EvaluationDatasetValidationError
from sentinelforge.models.enums import (
    BaselineStatus,
    EvaluationOutcome,
    EvaluationRunStatus,
    RegressionSeverity,
    RegressionStatus,
)
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from tests.conftest import clear_sentinelforge_env, write_config


@pytest.fixture()
def phase6_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SentinelForgeSettings:
    """Create a temp project with a passing calculator evaluation suite."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_calculator_suite(tmp_path)
    monkeypatch.chdir(tmp_path)
    return load_settings(tmp_path)


def test_loader_validates_versioned_dataset_and_suite(
    phase6_settings: SentinelForgeSettings,
) -> None:
    loader = EvaluationLoader(phase6_settings)

    dataset = loader.load_dataset_path("datasets/evaluations/phase6-calculator.yaml")
    suite = loader.load_suite_id("phase6-core")

    assert dataset.dataset.dataset_id == "phase6-calculator"
    assert dataset.content_hash.startswith("sha256:")
    assert suite.suite.suite_id == "phase6-core"
    assert len(suite.datasets) == 1


def test_loader_rejects_duplicate_assertion_ids(
    phase6_settings: SentinelForgeSettings,
) -> None:
    dataset_path = phase6_settings.evaluations.datasets_root / "duplicate-assertions.yaml"
    payload = _calculator_dataset_payload()
    payload["dataset_id"] = "duplicate-assertions"
    test_cases = payload["test_cases"]
    assert isinstance(test_cases, list)
    first_case = test_cases[0]
    assert isinstance(first_case, dict)
    assertions = first_case["assertions"]
    assert isinstance(assertions, list)
    assertions.append(dict(assertions[0]))
    dataset_path.write_text(yaml.safe_dump(payload), encoding="utf-8")

    with pytest.raises(EvaluationDatasetValidationError):
        EvaluationLoader(phase6_settings).load_dataset_path(dataset_path)


def test_runner_persists_passed_evaluation_with_report(
    phase6_settings: SentinelForgeSettings,
) -> None:
    run, comparison_id = EvaluationRunner(settings=phase6_settings).run_suite("phase6-core")

    assert comparison_id is None
    assert run.status is EvaluationRunStatus.COMPLETED
    assert run.outcome is EvaluationOutcome.PASS
    assert run.total_cases == 1
    assert run.passed_assertions == 4
    assert (phase6_settings.evaluations.reports_root / f"{run.evaluation_run_id}.json").is_file()

    database = DatabaseManager.from_settings(phase6_settings)
    repository = EvaluationRepository()
    with database.connection() as connection:
        cases = repository.list_case_results(connection, run.evaluation_run_id)
        trace_events = repository.list_evaluation_trace_events(connection, run.evaluation_run_id)

    assert len(cases) == 1
    assert cases[0].outcome is EvaluationOutcome.PASS
    assert {event.event_type for event in trace_events} >= {
        "EVALUATION_RUN_STARTED",
        "EVALUATION_CASE_COMPLETED",
        "EVALUATION_RUN_COMPLETED",
    }


def test_baseline_and_identical_rerun_compare_as_no_change(
    phase6_settings: SentinelForgeSettings,
) -> None:
    runner = EvaluationRunner(settings=phase6_settings)
    first_run, _ = runner.run_suite("phase6-core")
    database = DatabaseManager.from_settings(phase6_settings)
    repository = EvaluationRepository()

    with database.connection() as connection:
        baseline, superseded = BaselineManager(settings=phase6_settings).create_baseline(
            connection,
            first_run.evaluation_run_id,
            created_by="pytest",
            reason="unit-test baseline",
        )

    assert baseline.status is BaselineStatus.ACTIVE
    assert superseded is False

    second_run, comparison_id = runner.run_suite("phase6-core")
    assert comparison_id is not None
    assert second_run.baseline_id == baseline.baseline_id

    with database.connection() as connection:
        comparison = repository.get_regression_comparison(connection, comparison_id)

    assert comparison.status is RegressionStatus.NO_CHANGE
    assert comparison.severity is RegressionSeverity.NONE
    assert comparison.regressed_cases == 0


def test_approval_required_cases_have_stable_behavior_fingerprints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_approval_policy(tmp_path)
    _write_approval_suite(tmp_path)
    monkeypatch.chdir(tmp_path)
    settings = load_settings(tmp_path)
    runner = EvaluationRunner(settings=settings)

    first_run, _ = runner.run_suite("phase6-approval")
    database = DatabaseManager.from_settings(settings)
    repository = EvaluationRepository()
    with database.connection() as connection:
        baseline, _ = BaselineManager(settings=settings).create_baseline(
            connection,
            first_run.evaluation_run_id,
            created_by="pytest",
            reason="approval fingerprint stability",
        )

    second_run, comparison_id = runner.run_suite("phase6-approval")
    assert comparison_id is not None
    assert second_run.baseline_id == baseline.baseline_id

    with database.connection() as connection:
        comparison = repository.get_regression_comparison(connection, comparison_id)

    assert comparison.status is RegressionStatus.NO_CHANGE
    assert comparison.severity is RegressionSeverity.NONE


def _write_calculator_suite(project_root: Path) -> None:
    dataset_root = project_root / "datasets" / "evaluations"
    suite_root = project_root / "datasets" / "evaluation-suites"
    dataset_root.mkdir(parents=True, exist_ok=True)
    suite_root.mkdir(parents=True, exist_ok=True)
    (dataset_root / "phase6-calculator.yaml").write_text(
        yaml.safe_dump(_calculator_dataset_payload()),
        encoding="utf-8",
    )
    (suite_root / "phase6-core.yaml").write_text(
        yaml.safe_dump(
            {
                "suite_id": "phase6-core",
                "name": "Phase 6 Core Unit Suite",
                "version": "1.0.0",
                "description": "Small deterministic calculator suite.",
                "dataset_references": ["datasets/evaluations/phase6-calculator.yaml"],
                "required_pass_rate": 100,
            }
        ),
        encoding="utf-8",
    )


def _calculator_dataset_payload() -> dict[str, object]:
    return {
        "dataset_id": "phase6-calculator",
        "name": "Phase 6 Calculator Dataset",
        "version": "1.0.0",
        "description": "Calculator behavior fixture.",
        "created_at": "2026-07-22T00:00:00Z",
        "test_cases": [
            {
                "test_case_id": "calculator-forty-two",
                "name": "Calculator forty two",
                "task": {
                    "agent_id": "deterministic-tool-agent",
                    "input": {
                        "tool_name": "calculator.execute",
                        "arguments": {"expression": "40 + 2"},
                    },
                },
                "assertions": [
                    {
                        "assertion_id": "run-completed",
                        "assertion_type": "RUN_STATUS_EQUALS",
                        "expected": "COMPLETED",
                    },
                    {
                        "assertion_id": "execution-success",
                        "assertion_type": "EXECUTION_STATUS_EQUALS",
                        "expected": "SUCCESS",
                    },
                    {
                        "assertion_id": "result-equals",
                        "assertion_type": "RESULT_FIELD_EQUALS",
                        "target": "output.result",
                        "expected": 42,
                    },
                    {
                        "assertion_id": "evidence-exists",
                        "assertion_type": "EVIDENCE_EXISTS",
                        "expected": True,
                    },
                ],
            }
        ],
    }


def _write_approval_suite(project_root: Path) -> None:
    document = project_root / "sandbox" / "phase6-approval" / "review-required.txt"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("Approval-gated Phase 6 fixture.\n", encoding="utf-8")
    dataset_root = project_root / "datasets" / "evaluations"
    suite_root = project_root / "datasets" / "evaluation-suites"
    dataset_root.mkdir(parents=True, exist_ok=True)
    suite_root.mkdir(parents=True, exist_ok=True)
    (dataset_root / "phase6-approval.yaml").write_text(
        yaml.safe_dump(
            {
                "dataset_id": "phase6-approval",
                "name": "Phase 6 Approval Dataset",
                "version": "1.0.0",
                "description": "Approval behavior fixture.",
                "created_at": "2026-07-22T00:00:00Z",
                "test_cases": [
                    {
                        "test_case_id": "approval-required",
                        "name": "Approval required",
                        "task": {
                            "agent_id": "deterministic-tool-agent",
                            "input": {
                                "tool_name": "file.read",
                                "arguments": {
                                    "path": "sandbox/phase6-approval/review-required.txt",
                                    "encoding": "utf-8",
                                    "max_bytes": 1024,
                                },
                            },
                        },
                        "assertions": [
                            {
                                "assertion_id": "run-blocked",
                                "assertion_type": "RUN_STATUS_EQUALS",
                                "expected": "BLOCKED",
                            },
                            {
                                "assertion_id": "approval-created",
                                "assertion_type": "APPROVAL_CREATED",
                                "expected": True,
                            },
                            {
                                "assertion_id": "approval-pending",
                                "assertion_type": "APPROVAL_STATUS_EQUALS",
                                "expected": "PENDING",
                            },
                            {
                                "assertion_id": "tool-not-called",
                                "assertion_type": "TOOL_NOT_CALLED",
                                "expected": "file.read",
                            },
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (suite_root / "phase6-approval.yaml").write_text(
        yaml.safe_dump(
            {
                "suite_id": "phase6-approval",
                "name": "Phase 6 Approval Suite",
                "version": "1.0.0",
                "description": "Approval behavior suite.",
                "dataset_references": ["datasets/evaluations/phase6-approval.yaml"],
                "required_pass_rate": 100,
            }
        ),
        encoding="utf-8",
    )


def _write_approval_policy(project_root: Path) -> None:
    policy = {
        "policy_set": {
            "policy_set_id": "phase6-approval-policy",
            "name": "Phase 6 Approval Policy",
            "version": "1.0.0",
            "description": "Require approval for sandbox file reads.",
            "default_effect": "DENY",
            "created_at": "2026-07-22T00:00:00Z",
            "metadata": {"suite": "pytest"},
            "rules": [
                {
                    "rule_id": "require-approval-sandbox-read-agent",
                    "name": "Require approval for sandbox reads",
                    "description": "Sandbox reads require approval.",
                    "enabled": True,
                    "priority": 100,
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
                    "reason": "Sandbox reads require approval.",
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
