"""Baseline governance for Phase 6 evaluations."""

from __future__ import annotations

import sqlite3
from typing import cast

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.fingerprints import (
    assertion_fingerprint,
    baseline_content_hash,
)
from sentinelforge.evaluations.identifiers import generate_baseline_id
from sentinelforge.evaluations.models import BaselineCaseSnapshot, BaselineSnapshot
from sentinelforge.exceptions import BaselineCreationRejectedError
from sentinelforge.models.common import JsonObject, utc_now, validate_safe_identifier
from sentinelforge.models.enums import (
    AuditEventType,
    BaselineStatus,
    EvaluationOutcome,
    EvaluationRunStatus,
    Severity,
)
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from sentinelforge.storage.repositories.run_repository import RunRepository


class BaselineManager:
    """Create and invalidate explicit immutable baseline snapshots."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: EvaluationRepository | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or EvaluationRepository()
        self.audit_repository = audit_repository or RunRepository()

    def create_baseline(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
        *,
        created_by: str,
        reason: str,
    ) -> tuple[BaselineSnapshot, bool]:
        """Create a new active baseline from a completed evaluation run."""
        creator = validate_safe_identifier(created_by.strip().lower(), field_name="created_by")
        run = self.repository.get_evaluation_run(connection, evaluation_run_id)
        if run.status is not EvaluationRunStatus.COMPLETED:
            msg = "Baseline source evaluation must be completed"
            raise BaselineCreationRejectedError(msg)
        if (
            run.outcome is not EvaluationOutcome.PASS
            and not self.settings.evaluations.allow_failed_run_baseline
        ):
            msg = "Creating a baseline from a failed evaluation is disabled"
            raise BaselineCreationRejectedError(msg)
        case_results = self.repository.list_case_results(connection, evaluation_run_id)
        case_snapshots = [
            BaselineCaseSnapshot(
                test_case_id=case.test_case_id,
                outcome=case.outcome,
                result_fingerprint=case.result_fingerprint,
                assertion_fingerprints=[
                    assertion_fingerprint(assertion)
                    for assertion in sorted(
                        case.assertion_results,
                        key=lambda item: item.assertion_id,
                    )
                ],
                duration_ms=case.duration_ms,
                run_status=str(case.metadata.get("run_status", "")),
                policy_outcomes=_string_list(case.metadata.get("policy_outcomes")),
                tool_call_summary=_object_list(case.metadata.get("tool_call_summary")),
                evidence_summary=_object_list(case.metadata.get("evidence_summary")),
            )
            for case in sorted(case_results, key=lambda item: item.test_case_id)
        ]
        content_hash = baseline_content_hash(case_snapshots)
        baseline = BaselineSnapshot(
            baseline_id=generate_baseline_id(),
            suite_id=run.suite_id,
            suite_version=run.suite_version,
            source_evaluation_run_id=run.evaluation_run_id,
            status=BaselineStatus.ACTIVE,
            created_by=creator,
            reason=reason,
            created_at=utc_now(),
            content_hash=content_hash,
            case_snapshots=case_snapshots,
            metadata={"case_count": len(case_snapshots)},
        )
        previous_superseded = self.repository.create_baseline(connection, baseline)
        self.audit_repository.record_audit_event(
            connection,
            event_type=AuditEventType.BASELINE_CREATED,
            severity=Severity.INFO,
            message="Evaluation baseline created.",
            details={
                "baseline_id": baseline.baseline_id,
                "evaluation_run_id": run.evaluation_run_id,
                "suite_id": run.suite_id,
                "suite_version": run.suite_version,
                "created_by": creator,
            },
        )
        if previous_superseded:
            self.audit_repository.record_audit_event(
                connection,
                event_type=AuditEventType.BASELINE_SUPERSEDED,
                severity=Severity.INFO,
                message="Previous evaluation baseline superseded.",
                details={
                    "baseline_id": baseline.baseline_id,
                    "suite_id": run.suite_id,
                    "suite_version": run.suite_version,
                    "created_by": creator,
                },
            )
        return baseline, previous_superseded

    def invalidate_baseline(
        self,
        connection: sqlite3.Connection,
        baseline_id: str,
        *,
        created_by: str,
        reason: str,
    ) -> BaselineSnapshot:
        """Invalidate an existing baseline with a local asserted identity."""
        creator = validate_safe_identifier(created_by.strip().lower(), field_name="created_by")
        baseline = self.repository.invalidate_baseline(
            connection,
            baseline_id,
            created_by=creator,
            reason=reason,
        )
        self.audit_repository.record_audit_event(
            connection,
            event_type=AuditEventType.BASELINE_INVALIDATED,
            severity=Severity.WARNING,
            message="Evaluation baseline invalidated.",
            details={
                "baseline_id": baseline.baseline_id,
                "suite_id": baseline.suite_id,
                "suite_version": baseline.suite_version,
                "created_by": creator,
            },
        )
        return baseline


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _object_list(value: object) -> list[JsonObject]:
    if not isinstance(value, list):
        return []
    return [cast(JsonObject, item) for item in value if isinstance(item, dict)]
