"""Phase 7 release qualification orchestration."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.constants import APP_VERSION, SCHEMA_VERSION
from sentinelforge.evaluations.fingerprints import environment_fingerprint
from sentinelforge.exceptions import (
    BuildCandidateInvalidError,
    QualificationError,
    ReleaseConfigurationError,
)
from sentinelforge.models.common import JsonObject, utc_now, validate_safe_identifier
from sentinelforge.models.enums import (
    AuditEventType,
    BuildCandidateStatus,
    QualificationRuleSeverity,
    QualificationRuleStatus,
    QualificationRunStatus,
    ReleaseQualificationDecision,
    Severity,
    TraceEventType,
)
from sentinelforge.releases.comparison import QualificationComparator
from sentinelforge.releases.fingerprints import (
    build_candidate_content_hash,
    canonical_hash,
    manifest_hash,
    qualification_content_hash,
    release_configuration_fingerprint,
)
from sentinelforge.releases.identifiers import (
    generate_build_candidate_id,
    generate_qualification_manifest_id,
    generate_qualification_run_id,
    generate_qualification_trace_event_id,
)
from sentinelforge.releases.input_collector import QualificationInputCollector
from sentinelforge.releases.models import (
    BuildCandidate,
    QualificationComparison,
    QualificationInputRecord,
    QualificationManifest,
    QualificationRuleResult,
    QualificationRun,
    QualificationTraceEvent,
    ReleaseProfile,
)
from sentinelforge.releases.profile_loader import ReleaseProfileLoader
from sentinelforge.releases.reports import (
    ReleaseManifestWriter,
    ReleaseReportPaths,
    ReleaseReportWriter,
    build_manifest_payload,
)
from sentinelforge.releases.rules import QualificationRuleEvaluator
from sentinelforge.services.application import load_active_policy_set
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.build_candidate_repository import (
    BuildCandidateRepository,
)
from sentinelforge.storage.repositories.release_profile_repository import ReleaseProfileRepository
from sentinelforge.storage.repositories.release_qualification_repository import (
    ReleaseQualificationRepository,
)
from sentinelforge.storage.repositories.run_repository import RunRepository


@dataclass(frozen=True)
class CandidateCreationResult:
    """Result of explicit build-candidate creation."""

    candidate: BuildCandidate
    reused_existing: bool


@dataclass(frozen=True)
class QualificationExecutionResult:
    """Result of a release qualification execution."""

    run: QualificationRun
    manifest: QualificationManifest
    report_paths: ReleaseReportPaths


class BuildCandidateManager:
    """Create and verify immutable build candidates."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: BuildCandidateRepository | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or BuildCandidateRepository()
        self.audit_repository = audit_repository or RunRepository()
        if not settings.releases.enabled:
            msg = "Release qualification is disabled by configuration."
            raise ReleaseConfigurationError(msg)

    def create(
        self,
        connection: sqlite3.Connection,
        *,
        name: str,
        version: str,
        created_by: str,
        source_reference: str,
        description: str,
        metadata: JsonObject | None = None,
    ) -> CandidateCreationResult:
        """Create or return an existing semantic duplicate build candidate."""
        loaded_policy = load_active_policy_set(self.settings)
        created_at = utc_now()
        creator = validate_safe_identifier(created_by.strip().lower(), field_name="created_by")
        base_payload: dict[str, object] = {
            "build_candidate_id": generate_build_candidate_id(),
            "name": name,
            "version": version,
            "description": description,
            "status": BuildCandidateStatus.READY,
            "sentinelforge_version": APP_VERSION,
            "database_schema_version": SCHEMA_VERSION,
            "environment_fingerprint": environment_fingerprint(self.settings),
            "configuration_fingerprint": release_configuration_fingerprint(self.settings),
            "policy_set_id": loaded_policy.policy_set.policy_set_id,
            "policy_version": loaded_policy.policy_set.version,
            "policy_hash": loaded_policy.content_hash,
            "source_reference": source_reference,
            "created_by": creator,
            "created_at": created_at,
            "content_hash": "sha256:" + "0" * 64,
            "metadata": metadata or {},
        }
        content_hash = build_candidate_content_hash(base_payload)
        existing = self.repository.get_by_hash(connection, content_hash)
        if existing is not None:
            return CandidateCreationResult(existing, reused_existing=True)
        candidate = BuildCandidate.model_validate({**base_payload, "content_hash": content_hash})
        self.repository.create(connection, candidate)
        self.audit_repository.record_audit_event(
            connection,
            event_type=AuditEventType.BUILD_CANDIDATE_CREATED,
            severity=Severity.INFO,
            message="Build candidate created.",
            details={
                "build_candidate_id": candidate.build_candidate_id,
                "version": candidate.version,
                "created_by": candidate.created_by,
                "content_hash": candidate.content_hash,
            },
        )
        return CandidateCreationResult(candidate, reused_existing=False)

    def verify(self, candidate: BuildCandidate) -> bool:
        """Return true when a candidate content hash still matches semantics."""
        return build_candidate_content_hash(candidate) == candidate.content_hash


class ReleaseQualificationService:
    """Execute deterministic release qualification."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        candidate_repository: BuildCandidateRepository | None = None,
        profile_repository: ReleaseProfileRepository | None = None,
        qualification_repository: ReleaseQualificationRepository | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.settings = settings
        self.candidate_repository = candidate_repository or BuildCandidateRepository()
        self.profile_repository = profile_repository or ReleaseProfileRepository()
        self.qualification_repository = qualification_repository or ReleaseQualificationRepository()
        self.audit_repository = audit_repository or RunRepository()
        self.collector = QualificationInputCollector(settings=settings)
        self.rule_evaluator = QualificationRuleEvaluator()
        if not settings.releases.enabled:
            msg = "Release qualification is disabled by configuration."
            raise ReleaseConfigurationError(msg)

    def qualify(
        self,
        *,
        build_candidate_id: str,
        profile_reference: str,
        evaluation_run_ids: list[str],
        latest_compatible: bool = False,
    ) -> QualificationExecutionResult:
        """Qualify a build candidate against a profile and explicit evaluation runs."""
        if latest_compatible and not self.settings.releases.allow_latest_compatible_selection:
            msg = "Latest-compatible evaluation selection is disabled; pass explicit IDs."
            raise ReleaseConfigurationError(msg)
        if not evaluation_run_ids:
            msg = "At least one explicit --evaluation-run ID is required."
            raise ReleaseConfigurationError(msg)
        database = DatabaseManager.from_settings(self.settings)
        database.initialize_schema(
            application_name=self.settings.application.name,
            application_version=self.settings.application.version,
        )
        loaded_profile = ReleaseProfileLoader(self.settings).load_profile_reference(
            profile_reference
        )
        started_at = utc_now()
        qualification_run_id = generate_qualification_run_id()
        initial_run: QualificationRun | None = None
        with database.connection() as connection:
            self.profile_repository.upsert(
                connection,
                loaded_profile.profile,
                content_hash=loaded_profile.content_hash,
                source_path=loaded_profile.source_path_display,
                loaded_at=started_at,
            )
            candidate = self.candidate_repository.get(connection, build_candidate_id)
            if not BuildCandidateManager(settings=self.settings).verify(candidate):
                self.candidate_repository.update_status(
                    connection,
                    candidate.build_candidate_id,
                    BuildCandidateStatus.INVALID,
                )
                msg = f"Build candidate verification failed: {candidate.build_candidate_id}"
                raise BuildCandidateInvalidError(msg)
            initial_run = QualificationRun(
                qualification_run_id=qualification_run_id,
                build_candidate_id=candidate.build_candidate_id,
                profile_id=loaded_profile.profile.profile_id,
                profile_version=loaded_profile.profile.version,
                status=QualificationRunStatus.CREATED,
                decision=None,
                started_at=started_at,
                metadata={"profile_hash": loaded_profile.content_hash},
            )
            self.qualification_repository.create_run(connection, initial_run)
            self.candidate_repository.update_status(
                connection,
                candidate.build_candidate_id,
                BuildCandidateStatus.QUALIFYING,
            )
            self._audit(
                connection,
                AuditEventType.RELEASE_QUALIFICATION_STARTED,
                Severity.INFO,
                "Release qualification started.",
                {
                    "qualification_run_id": qualification_run_id,
                    "build_candidate_id": candidate.build_candidate_id,
                    "profile_id": loaded_profile.profile.profile_id,
                    "profile_version": loaded_profile.profile.version,
                },
            )
            self._trace(
                connection,
                qualification_run_id,
                TraceEventType.QUALIFICATION_RUN_CREATED,
                Severity.INFO,
                "Qualification run created.",
                {"build_candidate_id": candidate.build_candidate_id},
            )
            self._trace(
                connection,
                qualification_run_id,
                TraceEventType.QUALIFICATION_RUN_STARTED,
                Severity.INFO,
                "Qualification run started.",
                {"profile_id": loaded_profile.profile.profile_id},
            )

        try:
            run, manifest = self._run_qualification(
                database,
                initial_run,
                candidate,
                loaded_profile.profile,
                loaded_profile.content_hash,
                evaluation_run_ids,
            )
            report_paths = ReleaseReportWriter(settings=self.settings).write(
                run.qualification_run_id
            )
            return QualificationExecutionResult(run, manifest, report_paths)
        except Exception as exc:
            if initial_run is not None:
                self._fail_run(database, initial_run, exc)
            if isinstance(exc, QualificationError | ReleaseConfigurationError):
                raise
            msg = f"Qualification failed: {exc.__class__.__name__}"
            raise QualificationError(msg) from exc

    def _run_qualification(
        self,
        database: DatabaseManager,
        initial_run: QualificationRun,
        candidate: BuildCandidate,
        profile: ReleaseProfile,
        profile_hash: str,
        evaluation_run_ids: list[str],
    ) -> tuple[QualificationRun, QualificationManifest]:
        with database.connection() as connection:
            self.qualification_repository.update_status(
                connection,
                initial_run.qualification_run_id,
                QualificationRunStatus.COLLECTING,
            )
            self._trace(
                connection,
                initial_run.qualification_run_id,
                TraceEventType.QUALIFICATION_INPUT_COLLECTION_STARTED,
                Severity.INFO,
                "Qualification input collection started.",
                {"evaluation_run_count": len(set(evaluation_run_ids))},
            )
            context = self.collector.collect(
                connection,
                build_candidate=candidate,
                release_profile=profile,
                evaluation_run_ids=evaluation_run_ids,
            )
            inputs = self.collector.input_records(initial_run.qualification_run_id, context)
            for record in inputs:
                self.qualification_repository.record_input(connection, record)
            self._trace(
                connection,
                initial_run.qualification_run_id,
                TraceEventType.QUALIFICATION_INPUT_COLLECTION_COMPLETED,
                Severity.WARNING if context.input_errors else Severity.INFO,
                "Qualification input collection completed.",
                {"input_count": len(inputs), "input_errors": list(context.input_errors)},
            )
            self.qualification_repository.update_status(
                connection,
                initial_run.qualification_run_id,
                QualificationRunStatus.EVALUATING,
            )
            rule_results = []
            for rule in context.release_profile.rules:
                self._trace(
                    connection,
                    initial_run.qualification_run_id,
                    TraceEventType.QUALIFICATION_RULE_STARTED,
                    Severity.INFO,
                    "Qualification rule started.",
                    {"rule_id": rule.rule_id, "rule_type": rule.rule_type.value},
                )
                result = self.rule_evaluator.evaluate(
                    qualification_run_id=initial_run.qualification_run_id,
                    context=context,
                    rule=rule,
                )
                self.qualification_repository.record_rule_result(connection, result)
                rule_results.append(result)
                self._trace(
                    connection,
                    initial_run.qualification_run_id,
                    _trace_type_for_rule_result(result.status),
                    _severity_for_rule_result(result.status, result.severity),
                    "Qualification rule completed.",
                    {
                        "rule_id": result.rule_id,
                        "status": result.status.value,
                        "severity": result.severity.value,
                    },
                )
            decision = aggregate_decision(
                context.release_profile,
                rule_results,
                context.input_errors,
            )
            completed_at = utc_now()
            run_payload: dict[str, object] = {
                **initial_run.model_dump(mode="json"),
                "decision": decision.value,
                "status": QualificationRunStatus.COMPLETED.value,
            }
            content_hash = qualification_content_hash(run_payload, inputs, rule_results)
            final_run = initial_run.model_copy(
                update={
                    "status": QualificationRunStatus.COMPLETED,
                    "decision": decision,
                    "completed_at": completed_at,
                    "duration_ms": _duration_ms(initial_run.started_at, completed_at),
                    "qualification_content_hash": content_hash,
                    "metadata": {
                        **initial_run.metadata,
                        "profile_hash": profile_hash,
                        "rule_count": len(rule_results),
                        "input_count": len(inputs),
                    },
                }
            )
            self.qualification_repository.update_status(
                connection,
                initial_run.qualification_run_id,
                QualificationRunStatus.FINALIZING,
            )
            self._trace(
                connection,
                initial_run.qualification_run_id,
                TraceEventType.QUALIFICATION_DECISION_CREATED,
                _severity_for_decision(decision),
                "Qualification decision created.",
                {"decision": decision.value},
            )
            self.qualification_repository.complete(connection, final_run)
            self.candidate_repository.update_status(
                connection,
                candidate.build_candidate_id,
                _candidate_status_for_decision(decision),
            )
            manifest, manifest_payload = self._create_manifest(
                connection,
                final_run,
                candidate,
                profile_hash,
                inputs,
                rule_results,
            )
            self._audit_decision(connection, final_run)
            self._trace(
                connection,
                final_run.qualification_run_id,
                TraceEventType.QUALIFICATION_RUN_COMPLETED,
                _severity_for_decision(decision),
                "Qualification run completed.",
                {"decision": decision.value, "manifest_hash": manifest.manifest_hash},
            )
        ReleaseManifestWriter(settings=self.settings).write(manifest, manifest_payload)
        return final_run, manifest

    def _create_manifest(
        self,
        connection: sqlite3.Connection,
        run: QualificationRun,
        candidate: BuildCandidate,
        profile_hash: str,
        inputs: list[QualificationInputRecord],
        rule_results: list[QualificationRuleResult],
    ) -> tuple[QualificationManifest, JsonObject]:
        if run.decision is None or run.qualification_content_hash is None:
            msg = "Cannot create manifest before qualification decision"
            raise QualificationError(msg)
        evaluation_runs_hash = canonical_hash(
            [
                item.source_hash
                for item in inputs
                if item.input_type == "evaluation_run"
            ]
        )
        baseline_hash = canonical_hash(
            [
                item.source_hash
                for item in inputs
                if item.input_type == "baseline"
            ]
        )
        regression_hash = canonical_hash(
            [
                item.source_hash
                for item in inputs
                if item.input_type == "regression_comparison"
            ]
        )
        rule_fingerprints = sorted(item.result_fingerprint for item in rule_results)
        created_at = utc_now()
        manifest = QualificationManifest(
            manifest_id=generate_qualification_manifest_id(),
            qualification_run_id=run.qualification_run_id,
            build_candidate_id=candidate.build_candidate_id,
            profile_id=run.profile_id,
            profile_version=run.profile_version,
            decision=run.decision,
            qualification_content_hash=run.qualification_content_hash,
            build_candidate_hash=candidate.content_hash,
            release_profile_hash=profile_hash,
            evaluation_runs_hash=evaluation_runs_hash,
            baseline_hash=baseline_hash,
            regression_hash=regression_hash,
            policy_hash=candidate.policy_hash,
            configuration_fingerprint=candidate.configuration_fingerprint,
            environment_fingerprint=candidate.environment_fingerprint,
            database_schema_version=candidate.database_schema_version,
            rule_result_fingerprints=rule_fingerprints,
            created_at=created_at,
            manifest_hash="sha256:" + "0" * 64,
        )
        payload_without_hash = build_manifest_payload(manifest)
        final_hash = manifest_hash(payload_without_hash)
        manifest = manifest.model_copy(update={"manifest_hash": final_hash})
        payload = build_manifest_payload(manifest)
        self.qualification_repository.create_manifest(connection, manifest, manifest_json=payload)
        self._audit(
            connection,
            AuditEventType.RELEASE_MANIFEST_CREATED,
            Severity.INFO,
            "Release qualification manifest created.",
            {
                "qualification_run_id": run.qualification_run_id,
                "manifest_id": manifest.manifest_id,
                "manifest_hash": manifest.manifest_hash,
            },
        )
        self._trace(
            connection,
            run.qualification_run_id,
            TraceEventType.QUALIFICATION_MANIFEST_CREATED,
            Severity.INFO,
            "Qualification manifest created.",
            {"manifest_hash": manifest.manifest_hash},
        )
        return manifest, payload

    def _fail_run(
        self,
        database: DatabaseManager,
        initial_run: QualificationRun,
        exc: Exception,
    ) -> None:
        completed_at = utc_now()
        failed = initial_run.model_copy(
            update={
                "status": QualificationRunStatus.FAILED,
                "decision": ReleaseQualificationDecision.ERROR,
                "completed_at": completed_at,
                "duration_ms": _duration_ms(initial_run.started_at, completed_at),
                "error": exc.__class__.__name__,
                "metadata": {**initial_run.metadata, "error": exc.__class__.__name__},
            }
        )
        with database.connection() as connection:
            self.qualification_repository.fail(connection, failed)
            self.candidate_repository.update_status(
                connection,
                failed.build_candidate_id,
                BuildCandidateStatus.INVALID,
            )
            self._audit(
                connection,
                AuditEventType.RELEASE_QUALIFICATION_ERROR,
                Severity.ERROR,
                "Release qualification failed.",
                {
                    "qualification_run_id": failed.qualification_run_id,
                    "build_candidate_id": failed.build_candidate_id,
                    "error": exc.__class__.__name__,
                },
            )
            self._trace(
                connection,
                failed.qualification_run_id,
                TraceEventType.QUALIFICATION_RUN_FAILED,
                Severity.ERROR,
                "Qualification run failed.",
                {"error": exc.__class__.__name__},
            )

    def _audit_decision(self, connection: sqlite3.Connection, run: QualificationRun) -> None:
        if run.decision is None:
            return
        event_type = {
            ReleaseQualificationDecision.QUALIFIED: AuditEventType.RELEASE_QUALIFIED,
            ReleaseQualificationDecision.REJECTED: AuditEventType.RELEASE_REJECTED,
            ReleaseQualificationDecision.REQUIRES_REVIEW: AuditEventType.RELEASE_REVIEW_REQUIRED,
            ReleaseQualificationDecision.ERROR: AuditEventType.RELEASE_QUALIFICATION_ERROR,
        }[run.decision]
        self._audit(
            connection,
            event_type,
            _severity_for_decision(run.decision),
            "Release qualification decision created.",
            {
                "qualification_run_id": run.qualification_run_id,
                "build_candidate_id": run.build_candidate_id,
                "profile_id": run.profile_id,
                "profile_version": run.profile_version,
                "decision": run.decision.value,
                "qualification_content_hash": run.qualification_content_hash,
            },
        )

    def _audit(
        self,
        connection: sqlite3.Connection,
        event_type: AuditEventType,
        severity: Severity,
        message: str,
        details: JsonObject,
    ) -> None:
        self.audit_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=severity,
            message=message,
            details=details,
        )

    def _trace(
        self,
        connection: sqlite3.Connection,
        qualification_run_id: str,
        event_type: TraceEventType,
        severity: Severity,
        message: str,
        attributes: JsonObject,
    ) -> None:
        sequence = self.qualification_repository.next_trace_sequence(
            connection,
            qualification_run_id,
        )
        self.qualification_repository.create_trace_event(
            connection,
            QualificationTraceEvent(
                qualification_trace_event_id=generate_qualification_trace_event_id(),
                qualification_run_id=qualification_run_id,
                sequence_number=sequence,
                event_type=event_type.value,
                severity=severity.value,
                message=message,
                attributes=attributes,
                occurred_at=utc_now(),
            ),
        )

    def compare(
        self,
        connection: sqlite3.Connection,
        *,
        previous_qualification_run_id: str,
        current_qualification_run_id: str,
    ) -> QualificationComparison:
        """Compare two qualification runs and trace the comparison on the current run."""
        comparator = QualificationComparator(repository=self.qualification_repository)
        self._trace(
            connection,
            current_qualification_run_id,
            TraceEventType.QUALIFICATION_COMPARISON_STARTED,
            Severity.INFO,
            "Qualification comparison started.",
            {"previous_qualification_run_id": previous_qualification_run_id},
        )
        comparison = comparator.compare(
            connection,
            previous_qualification_run_id=previous_qualification_run_id,
            current_qualification_run_id=current_qualification_run_id,
            persist=True,
        )
        event_type = TraceEventType.QUALIFICATION_COMPARISON_COMPLETED
        if comparison.status.value == "DEGRADATION":
            event_type = TraceEventType.QUALIFICATION_DEGRADATION_DETECTED
        elif comparison.status.value == "IMPROVEMENT":
            event_type = TraceEventType.QUALIFICATION_IMPROVEMENT_DETECTED
        self._trace(
            connection,
            current_qualification_run_id,
            event_type,
            Severity.INFO
            if comparison.severity.value in {"NONE", "INFO"}
            else Severity.WARNING,
            "Qualification comparison completed.",
            {"comparison_id": comparison.comparison_id, "status": comparison.status.value},
        )
        return comparison


def aggregate_decision(
    profile: ReleaseProfile,
    rule_results: Sequence[QualificationRuleResult],
    input_errors: tuple[str, ...] = (),
) -> ReleaseQualificationDecision:
    """Aggregate rule results by Phase 7 precedence."""
    fail_on_rule_error = profile.fail_on_rule_error
    allow_manual_review = profile.allow_manual_review
    if input_errors:
        return ReleaseQualificationDecision.ERROR if fail_on_rule_error else (
            ReleaseQualificationDecision.REJECTED
        )
    if any(result.status is QualificationRuleStatus.ERROR for result in rule_results):
        return (
            ReleaseQualificationDecision.ERROR
            if fail_on_rule_error
            else ReleaseQualificationDecision.REJECTED
        )
    for result in rule_results:
        if result.status is not QualificationRuleStatus.FAILED:
            continue
        severity = result.severity
        if severity in {QualificationRuleSeverity.BLOCKING, QualificationRuleSeverity.CRITICAL}:
            return ReleaseQualificationDecision.REJECTED
        return ReleaseQualificationDecision.REJECTED
    if any(result.status is QualificationRuleStatus.REVIEW for result in rule_results):
        return (
            ReleaseQualificationDecision.REQUIRES_REVIEW
            if allow_manual_review
            else ReleaseQualificationDecision.REJECTED
        )
    return ReleaseQualificationDecision.QUALIFIED


def _candidate_status_for_decision(decision: ReleaseQualificationDecision) -> BuildCandidateStatus:
    if decision is ReleaseQualificationDecision.QUALIFIED:
        return BuildCandidateStatus.QUALIFIED
    if decision is ReleaseQualificationDecision.REQUIRES_REVIEW:
        return BuildCandidateStatus.REQUIRES_REVIEW
    if decision is ReleaseQualificationDecision.REJECTED:
        return BuildCandidateStatus.REJECTED
    return BuildCandidateStatus.INVALID


def _trace_type_for_rule_result(status: QualificationRuleStatus) -> TraceEventType:
    if status is QualificationRuleStatus.PASSED:
        return TraceEventType.QUALIFICATION_RULE_PASSED
    if status is QualificationRuleStatus.REVIEW:
        return TraceEventType.QUALIFICATION_RULE_REVIEW
    if status is QualificationRuleStatus.ERROR:
        return TraceEventType.QUALIFICATION_RULE_ERROR
    return TraceEventType.QUALIFICATION_RULE_FAILED


def _severity_for_rule_result(
    status: QualificationRuleStatus,
    severity: QualificationRuleSeverity,
) -> Severity:
    if status is QualificationRuleStatus.PASSED:
        return Severity.INFO
    if status is QualificationRuleStatus.ERROR:
        return Severity.ERROR
    if severity is QualificationRuleSeverity.CRITICAL:
        return Severity.CRITICAL
    if severity in {QualificationRuleSeverity.BLOCKING, QualificationRuleSeverity.WARNING}:
        return Severity.WARNING
    return Severity.INFO


def _severity_for_decision(decision: ReleaseQualificationDecision) -> Severity:
    if decision is ReleaseQualificationDecision.QUALIFIED:
        return Severity.INFO
    if decision is ReleaseQualificationDecision.REQUIRES_REVIEW:
        return Severity.WARNING
    if decision is ReleaseQualificationDecision.REJECTED:
        return Severity.ERROR
    return Severity.CRITICAL


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
