"""Phase 7 release qualification unit tests."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.baselines import BaselineManager
from sentinelforge.evaluations.runner import EvaluationRunner
from sentinelforge.exceptions import QualificationResourceNotFoundError
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    BuildCandidateStatus,
    QualificationComparisonSeverity,
    QualificationComparisonStatus,
    QualificationRuleStatus,
    ReleaseQualificationDecision,
)
from sentinelforge.releases.engine import BuildCandidateManager, ReleaseQualificationService
from sentinelforge.releases.models import QualificationRule
from sentinelforge.releases.profile_loader import ReleaseProfileLoader
from sentinelforge.releases.reports import ReleaseManifestWriter
from sentinelforge.services.application import register_active_policy_set
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.build_candidate_repository import BuildCandidateRepository
from sentinelforge.storage.repositories.release_qualification_repository import (
    ReleaseQualificationRepository,
)
from sentinelforge.tools.builtins import register_builtin_tool_definitions
from tests.conftest import clear_sentinelforge_env, write_config
from tests.unit.test_evaluations_phase6 import _calculator_dataset_payload


@pytest.fixture()
def phase7_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SentinelForgeSettings:
    """Create a temp project with a Phase 7-compatible suite and profile."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_phase7_suite(tmp_path, suite_id="phase7-core")
    _write_release_profile(tmp_path, profile_id="phase7-test", suite_id="phase7-core")
    monkeypatch.chdir(tmp_path)
    return load_settings(tmp_path)


def test_release_profile_loader_validates_profile_and_release_config(
    phase7_settings: SentinelForgeSettings,
) -> None:
    loaded = ReleaseProfileLoader(phase7_settings).load_profile_reference("phase7-test")
    sanitized = phase7_settings.sanitized_dict()

    assert loaded.profile.profile_id == "phase7-test"
    assert loaded.profile.content_hash == loaded.content_hash
    assert loaded.profile.required_suites == ["phase7-core"]
    assert len(loaded.profile.rules) == 10
    assert sanitized["releases"]["profiles_root"] == "configs/release-profiles"
    assert sanitized["releases"]["reports_root"] == "sandbox/release-reports"
    assert sanitized["releases"]["manifests_root"] == "sandbox/release-manifests"


def test_release_rule_model_rejects_unsafe_review_and_metadata() -> None:
    with pytest.raises(ValidationError):
        QualificationRule.model_validate(
            {
                "rule_id": "critical-review",
                "rule_type": "REQUIRED_SUITE_PASSED",
                "description": "Critical failures cannot be converted to manual review.",
                "severity": "CRITICAL",
                "review_on_failure": True,
                "parameters": {"suite_id": "phase7-core"},
            }
        )

    with pytest.raises(ValidationError):
        QualificationRule.model_validate(
            {
                "rule_id": "secret-metadata",
                "rule_type": "NO_FAILED_CASES",
                "description": "Metadata must not carry secret-like fields.",
                "severity": "BLOCKING",
                "parameters": {},
                "metadata": {"api_token": "redacted"},
            }
        )


def test_release_service_qualifies_and_compares_completed_inputs(
    phase7_settings: SentinelForgeSettings,
) -> None:
    candidate_id, evaluation_run_id = _prepare_candidate_and_regression(phase7_settings)
    service = ReleaseQualificationService(settings=phase7_settings)

    first = service.qualify(
        build_candidate_id=candidate_id,
        profile_reference="phase7-test",
        evaluation_run_ids=[evaluation_run_id],
    )
    second = service.qualify(
        build_candidate_id=candidate_id,
        profile_reference="phase7-test",
        evaluation_run_ids=[evaluation_run_id],
    )

    assert first.run.decision is ReleaseQualificationDecision.QUALIFIED
    assert first.run.status.value == "COMPLETED"
    assert first.report_paths.json_path.is_file()
    assert first.report_paths.markdown_path.is_file()
    assert (
        phase7_settings.releases.manifests_root
        / f"{first.run.qualification_run_id}.manifest.json"
    ).is_file()

    verification = ReleaseManifestWriter(settings=phase7_settings).verify(
        first.run.qualification_run_id
    )
    assert verification.passed is True

    database = DatabaseManager.from_settings(phase7_settings)
    with database.connection() as connection:
        candidate = BuildCandidateRepository().get(connection, candidate_id)
        inputs = ReleaseQualificationRepository().list_inputs(
            connection,
            first.run.qualification_run_id,
        )
        rule_results = ReleaseQualificationRepository().list_rule_results(
            connection,
            first.run.qualification_run_id,
        )
        traces = ReleaseQualificationRepository().list_trace_events(
            connection,
            first.run.qualification_run_id,
        )
        comparison = service.compare(
            connection,
            previous_qualification_run_id=first.run.qualification_run_id,
            current_qualification_run_id=second.run.qualification_run_id,
        )

    assert candidate.status is BuildCandidateStatus.QUALIFIED
    assert {item.input_type for item in inputs} >= {
        "build_candidate",
        "release_profile",
        "evaluation_run",
        "baseline",
        "regression_comparison",
        "policy_set",
        "configuration",
        "environment",
    }
    assert rule_results
    assert all(result.status is QualificationRuleStatus.PASSED for result in rule_results)
    assert {event.event_type for event in traces} >= {
        "QUALIFICATION_RUN_STARTED",
        "QUALIFICATION_INPUT_COLLECTION_COMPLETED",
        "QUALIFICATION_DECISION_CREATED",
        "QUALIFICATION_MANIFEST_CREATED",
        "QUALIFICATION_RUN_COMPLETED",
    }
    assert comparison.status is QualificationComparisonStatus.NO_CHANGE
    assert comparison.severity in {
        QualificationComparisonSeverity.NONE,
        QualificationComparisonSeverity.INFO,
    }


def test_missing_evaluation_input_maps_to_qualification_resource_not_found(
    phase7_settings: SentinelForgeSettings,
) -> None:
    candidate_id = _create_candidate(phase7_settings)

    with pytest.raises(QualificationResourceNotFoundError):
        ReleaseQualificationService(settings=phase7_settings).qualify(
            build_candidate_id=candidate_id,
            profile_reference="phase7-test",
            evaluation_run_ids=["evaluation-20260722t000000z-00000000"],
        )


def _prepare_candidate_and_regression(settings: SentinelForgeSettings) -> tuple[str, str]:
    runner = EvaluationRunner(settings=settings)
    first_run, _ = runner.run_suite("phase7-core")
    database = DatabaseManager.from_settings(settings)
    with database.connection() as connection:
        BaselineManager(settings=settings).create_baseline(
            connection,
            first_run.evaluation_run_id,
            created_by="pytest",
            reason="Phase 7 qualification baseline",
        )
    second_run, comparison_id = runner.run_suite("phase7-core")

    assert comparison_id is not None
    assert second_run.baseline_id is not None
    return _create_candidate(settings), second_run.evaluation_run_id


def _create_candidate(settings: SentinelForgeSettings) -> str:
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    with database.connection() as connection:
        timestamp = utc_now()
        register_builtin_tool_definitions(connection, timestamp=timestamp)
        register_active_policy_set(connection, settings, loaded_at=timestamp)
        result = BuildCandidateManager(settings=settings).create(
            connection,
            name="Phase 7 Test Candidate",
            version="0.1.0-test",
            created_by="pytest",
            source_reference="tests/phase7",
            description="Unit-test release candidate.",
        )
    return result.candidate.build_candidate_id


def _write_phase7_suite(project_root: Path, *, suite_id: str) -> None:
    dataset_root = project_root / "datasets" / "evaluations"
    suite_root = project_root / "datasets" / "evaluation-suites"
    dataset_root.mkdir(parents=True, exist_ok=True)
    suite_root.mkdir(parents=True, exist_ok=True)
    payload = _calculator_dataset_payload()
    payload["dataset_id"] = f"{suite_id}-calculator"
    (dataset_root / f"{suite_id}.yaml").write_text(
        yaml.safe_dump(payload),
        encoding="utf-8",
    )
    (suite_root / f"{suite_id}.yaml").write_text(
        yaml.safe_dump(
            {
                "suite_id": suite_id,
                "name": "Phase 7 Test Suite",
                "version": "1.0.0",
                "description": "Small deterministic Phase 7 qualification suite.",
                "dataset_references": [f"datasets/evaluations/{suite_id}.yaml"],
                "required_pass_rate": 100,
            }
        ),
        encoding="utf-8",
    )


def _write_release_profile(project_root: Path, *, profile_id: str, suite_id: str) -> None:
    profile_root = project_root / "configs" / "release-profiles"
    profile_root.mkdir(parents=True, exist_ok=True)
    (profile_root / f"{profile_id}.yaml").write_text(
        yaml.safe_dump(
            {
                "profile_id": profile_id,
                "name": "Phase 7 Test Profile",
                "version": "1.0.0",
                "description": "Minimal release qualification profile for tests.",
                "status": "ACTIVE",
                "required_suites": [suite_id],
                "rules": [
                    {
                        "rule_id": f"{profile_id}-suite-present",
                        "rule_type": "REQUIRED_SUITE_PRESENT",
                        "description": "The required suite must be supplied.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-suite-passed",
                        "rule_type": "REQUIRED_SUITE_PASSED",
                        "description": "The required suite must pass.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-minimum-score",
                        "rule_type": "MINIMUM_SUITE_SCORE",
                        "description": "The suite must score fully.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id, "minimum_score": 100},
                    },
                    {
                        "rule_id": f"{profile_id}-no-failed-cases",
                        "rule_type": "NO_FAILED_CASES",
                        "description": "No case may fail.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-active-baseline",
                        "rule_type": "ACTIVE_BASELINE_REQUIRED",
                        "description": "An active baseline must exist.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-baseline-version",
                        "rule_type": "BASELINE_VERSION_MATCHES",
                        "description": "The active baseline must match the suite version.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id, "suite_version": "1.0.0"},
                    },
                    {
                        "rule_id": f"{profile_id}-no-critical-regression",
                        "rule_type": "NO_CRITICAL_REGRESSION",
                        "description": "Critical regressions block qualification.",
                        "severity": "CRITICAL",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-zero-regressed",
                        "rule_type": "MAXIMUM_REGRESSED_CASES",
                        "description": "No case may regress.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id, "maximum_count": 0},
                    },
                    {
                        "rule_id": f"{profile_id}-evidence-present",
                        "rule_type": "REQUIRED_EVIDENCE_PRESENT",
                        "description": "Evaluation evidence must be present.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                    {
                        "rule_id": f"{profile_id}-trace-integrity",
                        "rule_type": "TRACE_INTEGRITY_REQUIRED",
                        "description": "Evaluation and child traces must be present.",
                        "severity": "BLOCKING",
                        "parameters": {"suite_id": suite_id},
                    },
                ],
                "required_pass_rate": 100,
                "allow_manual_review": True,
                "fail_on_rule_error": True,
                "created_at": "2026-07-22T00:00:00Z",
                "metadata": {"phase": 7, "suite": "pytest"},
            }
        ),
        encoding="utf-8",
    )
