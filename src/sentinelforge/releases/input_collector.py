"""Read-only qualification input collection for Phase 7."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.models import (
    BaselineSnapshot,
    EvaluationCaseResult,
    EvaluationRun,
    EvaluationTraceEvent,
    RegressionComparison,
)
from sentinelforge.exceptions import (
    BaselineNotFoundError,
    EvaluationRunNotFoundError,
    QualificationResourceNotFoundError,
    RegressionComparisonError,
)
from sentinelforge.models.common import JsonObject, utc_now
from sentinelforge.models.enums import BaselineStatus, EvaluationRunStatus
from sentinelforge.models.json import ensure_json_compatible
from sentinelforge.releases.fingerprints import canonical_hash
from sentinelforge.releases.identifiers import generate_qualification_input_id
from sentinelforge.releases.models import (
    BuildCandidate,
    QualificationInputRecord,
    ReleaseProfile,
)
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from sentinelforge.storage.repositories.policy_repository import PolicyRepository


@dataclass(frozen=True)
class QualificationContext:
    """Read-only evidence bundle for release qualification rules."""

    build_candidate: BuildCandidate
    release_profile: ReleaseProfile
    collected_at: datetime
    evaluation_runs: tuple[EvaluationRun, ...]
    cases_by_run: dict[str, list[EvaluationCaseResult]]
    active_baselines_by_suite: dict[str, BaselineSnapshot]
    baselines_by_id: dict[str, BaselineSnapshot]
    regressions_by_run: dict[str, list[RegressionComparison]]
    evaluation_trace_events: dict[str, list[EvaluationTraceEvent]]
    policy_sets: list[JsonObject]
    policy_decisions: list[JsonObject]
    pending_approvals: list[JsonObject]
    unresolved_approval_executions: list[JsonObject]
    evidence_records: list[JsonObject]
    trace_records: list[JsonObject]
    trace_events: list[JsonObject]
    audit_events: list[JsonObject]
    configuration_summary: JsonObject
    environment_summary: JsonObject
    input_errors: tuple[str, ...]

    @property
    def all_cases(self) -> list[EvaluationCaseResult]:
        """Return all case results in deterministic order."""
        return [
            case
            for evaluation_run_id in sorted(self.cases_by_run)
            for case in self.cases_by_run[evaluation_run_id]
        ]


class QualificationInputCollector:
    """Collect deterministic, compact input summaries for a qualification run."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        evaluation_repository: EvaluationRepository | None = None,
    ) -> None:
        self.settings = settings
        self.evaluation_repository = evaluation_repository or EvaluationRepository()

    def collect(
        self,
        connection: sqlite3.Connection,
        *,
        build_candidate: BuildCandidate,
        release_profile: ReleaseProfile,
        evaluation_run_ids: list[str],
    ) -> QualificationContext:
        """Collect read-only qualification context for explicit evaluation IDs."""
        collected_at = utc_now()
        errors: list[str] = []
        try:
            evaluation_runs = [
                self.evaluation_repository.get_evaluation_run(connection, evaluation_run_id)
                for evaluation_run_id in sorted(set(evaluation_run_ids))
            ]
        except EvaluationRunNotFoundError as exc:
            raise QualificationResourceNotFoundError(str(exc)) from exc
        if len(evaluation_runs) > self.settings.releases.maximum_evaluation_runs_per_qualification:
            errors.append("too many evaluation runs supplied")
        for run in evaluation_runs:
            if self.settings.releases.require_completed_evaluations and (
                run.status is not EvaluationRunStatus.COMPLETED
            ):
                errors.append(f"evaluation run is not completed: {run.evaluation_run_id}")

        cases_by_run = {
            run.evaluation_run_id: self.evaluation_repository.list_case_results(
                connection,
                run.evaluation_run_id,
            )
            for run in evaluation_runs
        }
        active_baselines_by_suite = self._active_baselines(connection, evaluation_runs)
        baselines_by_id = self._referenced_baselines(
            connection,
            evaluation_runs,
            active_baselines_by_suite,
            errors,
        )
        regressions_by_run = self._regressions_by_run(connection, evaluation_runs, errors)
        evaluation_trace_events = {
            run.evaluation_run_id: self.evaluation_repository.list_evaluation_trace_events(
                connection,
                run.evaluation_run_id,
            )
            for run in evaluation_runs
        }
        run_ids = sorted(
            {
                case.run_id
                for cases in cases_by_run.values()
                for case in cases
                if case.run_id is not None
            }
        )
        trace_ids = sorted(
            {
                case.trace_id
                for cases in cases_by_run.values()
                for case in cases
                if case.trace_id is not None
            }
        )
        return QualificationContext(
            build_candidate=build_candidate,
            release_profile=release_profile,
            collected_at=collected_at,
            evaluation_runs=tuple(sorted(evaluation_runs, key=lambda item: item.evaluation_run_id)),
            cases_by_run=cases_by_run,
            active_baselines_by_suite=active_baselines_by_suite,
            baselines_by_id=baselines_by_id,
            regressions_by_run=regressions_by_run,
            evaluation_trace_events=evaluation_trace_events,
            policy_sets=self._policy_sets(connection),
            policy_decisions=self._policy_decisions(connection, run_ids, errors),
            pending_approvals=self._approval_requests(connection, run_ids, errors),
            unresolved_approval_executions=self._approval_executions(connection, run_ids, errors),
            evidence_records=self._evidence_records(connection, run_ids, errors),
            trace_records=self._trace_records(connection, run_ids, errors),
            trace_events=self._trace_events(connection, trace_ids, errors),
            audit_events=self._audit_events(connection, run_ids, evaluation_run_ids, errors),
            configuration_summary={
                "configuration_fingerprint": build_candidate.configuration_fingerprint,
                "release_profiles_root": "configured",
                "reports_root": "configured",
                "manifests_root": "configured",
            },
            environment_summary={
                "environment_fingerprint": build_candidate.environment_fingerprint,
                "sentinelforge_version": build_candidate.sentinelforge_version,
                "database_schema_version": build_candidate.database_schema_version,
            },
            input_errors=tuple(sorted(errors)),
        )

    def input_records(
        self,
        qualification_run_id: str,
        context: QualificationContext,
    ) -> list[QualificationInputRecord]:
        """Convert a context into persisted compact input records."""
        records: list[tuple[str, str, JsonObject]] = [
            (
                "build_candidate",
                context.build_candidate.build_candidate_id,
                _candidate_summary(context.build_candidate),
            ),
            (
                "release_profile",
                f"{context.release_profile.profile_id}@{context.release_profile.version}",
                _profile_summary(context.release_profile),
            ),
            ("configuration", "configuration-summary", context.configuration_summary),
            ("environment", "environment-summary", context.environment_summary),
        ]
        for run in context.evaluation_runs:
            records.append(("evaluation_run", run.evaluation_run_id, _evaluation_summary(run)))
        for baseline in sorted(context.baselines_by_id.values(), key=lambda item: item.baseline_id):
            records.append(("baseline", baseline.baseline_id, _baseline_summary(baseline)))
        for comparisons in context.regressions_by_run.values():
            for comparison in comparisons:
                records.append(
                    (
                        "regression_comparison",
                        comparison.regression_comparison_id,
                        _regression_summary(comparison),
                    )
                )
        for policy in context.policy_sets:
            records.append(
                (
                    "policy_set",
                    str(policy["policy_set_id"]) + "@" + str(policy["version"]),
                    policy,
                )
            )
        if context.input_errors:
            records.append(
                (
                    "input_errors",
                    "qualification-input-errors",
                    {"items": list(context.input_errors)},
                )
            )
        return [
            QualificationInputRecord(
                qualification_input_id=generate_qualification_input_id(),
                qualification_run_id=qualification_run_id,
                input_type=input_type,
                source_id=source_id,
                source_hash=canonical_hash(summary),
                summary=summary,
                collected_at=context.collected_at,
            )
            for input_type, source_id, summary in sorted(records, key=lambda row: (row[0], row[1]))
        ]

    def _active_baselines(
        self,
        connection: sqlite3.Connection,
        evaluation_runs: list[EvaluationRun],
    ) -> dict[str, BaselineSnapshot]:
        baselines: dict[str, BaselineSnapshot] = {}
        for run in evaluation_runs:
            try:
                baseline = self.evaluation_repository.get_active_baseline(
                    connection,
                    run.suite_id,
                    run.suite_version,
                )
            except BaselineNotFoundError:
                continue
            if baseline.status is BaselineStatus.ACTIVE:
                baselines[f"{baseline.suite_id}@{baseline.suite_version}"] = baseline
        return baselines

    def _referenced_baselines(
        self,
        connection: sqlite3.Connection,
        evaluation_runs: list[EvaluationRun],
        active_baselines_by_suite: dict[str, BaselineSnapshot],
        errors: list[str],
    ) -> dict[str, BaselineSnapshot]:
        baselines = {
            baseline.baseline_id: baseline
            for baseline in active_baselines_by_suite.values()
        }
        for run in evaluation_runs:
            if run.baseline_id is None:
                continue
            try:
                baseline = self.evaluation_repository.get_baseline(connection, run.baseline_id)
            except BaselineNotFoundError:
                errors.append(f"referenced baseline missing: {run.baseline_id}")
                continue
            baselines[baseline.baseline_id] = baseline
        return baselines

    def _regressions_by_run(
        self,
        connection: sqlite3.Connection,
        evaluation_runs: list[EvaluationRun],
        errors: list[str],
    ) -> dict[str, list[RegressionComparison]]:
        run_ids = {run.evaluation_run_id for run in evaluation_runs}
        by_run: dict[str, list[RegressionComparison]] = {run_id: [] for run_id in run_ids}
        try:
            rows = connection.execute(
                """
                SELECT regression_comparison_id
                FROM regression_comparisons
                WHERE current_evaluation_run_id IN ({})
                ORDER BY current_evaluation_run_id, created_at, regression_comparison_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(sorted(run_ids)),
            ).fetchall() if run_ids else []
        except sqlite3.Error:
            errors.append("could not collect regression comparison rows")
            return by_run
        for row in rows:
            try:
                comparison = self.evaluation_repository.get_regression_comparison(
                    connection,
                    row["regression_comparison_id"],
                )
            except RegressionComparisonError:
                errors.append(f"regression comparison corrupt: {row['regression_comparison_id']}")
                continue
            by_run.setdefault(comparison.current_evaluation_run_id, []).append(comparison)
        return by_run

    def _policy_sets(self, connection: sqlite3.Connection) -> list[JsonObject]:
        return [
            {
                "policy_set_id": row.policy_set_id,
                "version": row.version,
                "content_hash": row.content_hash,
                "default_effect": row.default_effect.value,
            }
            for row in PolicyRepository().list_policy_sets(connection, limit=200)
        ]

    def _policy_decisions(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not run_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT policy_decision_id, run_id, tool_call_id, policy_set_id,
                       policy_set_version, policy_content_hash, decision,
                       evaluation_status, winning_rule_id, risk_level
                FROM policy_decisions
                WHERE run_id IN ({})
                ORDER BY run_id, policy_decision_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(run_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect policy decisions")
            return []
        return [_row_dict(row) for row in rows]

    def _approval_requests(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not run_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT approval_request_id, original_run_id, status, tool_name,
                       risk_level, policy_set_id, policy_set_version, policy_content_hash
                FROM approval_requests
                WHERE original_run_id IN ({}) AND status IN ('PENDING', 'APPROVED')
                ORDER BY original_run_id, approval_request_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(run_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect approval requests")
            return []
        return [_row_dict(row) for row in rows]

    def _approval_executions(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not run_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT approval_execution_id, approval_request_id, original_run_id,
                       resumed_run_id, status, current_policy_decision_id
                FROM approval_executions
                WHERE original_run_id IN ({}) AND status NOT IN ('SUCCEEDED')
                ORDER BY original_run_id, approval_execution_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(run_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect approval executions")
            return []
        return [_row_dict(row) for row in rows]

    def _evidence_records(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not run_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT evidence_id, run_id, trace_id, tool_call_id, evidence_type,
                       source, content_hash, metadata_json
                FROM evidence_records
                WHERE run_id IN ({})
                ORDER BY run_id, evidence_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(run_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect evidence records")
            return []
        return [_row_dict_with_json(row, ("metadata_json",), errors) for row in rows]

    def _trace_records(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not run_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT trace_id, run_id, status, root_span_id, error_summary, created_at
                FROM traces
                WHERE run_id IN ({})
                ORDER BY run_id, trace_id
                """.format(",".join("?" for _ in run_ids)),
                tuple(run_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect trace records")
            return []
        return [_row_dict(row) for row in rows]

    def _trace_events(
        self,
        connection: sqlite3.Connection,
        trace_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        if not trace_ids:
            return []
        try:
            rows = connection.execute(
                """
                SELECT trace_id, event_type, severity, component, message, sequence_number
                FROM trace_events
                WHERE trace_id IN ({})
                ORDER BY trace_id, sequence_number
                """.format(",".join("?" for _ in trace_ids)),
                tuple(trace_ids),
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect trace events")
            return []
        return [_row_dict(row) for row in rows]

    def _audit_events(
        self,
        connection: sqlite3.Connection,
        run_ids: list[str],
        evaluation_run_ids: list[str],
        errors: list[str],
    ) -> list[JsonObject]:
        try:
            rows = connection.execute(
                """
                SELECT id, event_type, severity, message, details_json, created_at
                FROM audit_events
                ORDER BY id
                """
            ).fetchall()
        except sqlite3.Error:
            errors.append("could not collect audit events")
            return []
        wanted = set(run_ids) | set(evaluation_run_ids)
        summaries: list[JsonObject] = []
        for row in rows:
            item = _row_dict_with_json(row, ("details_json",), errors)
            encoded = json.dumps(item, sort_keys=True)
            if any(identifier in encoded for identifier in wanted):
                summaries.append(item)
        return summaries


def _candidate_summary(candidate: BuildCandidate) -> JsonObject:
    return {
        "build_candidate_id": candidate.build_candidate_id,
        "name": candidate.name,
        "version": candidate.version,
        "sentinelforge_version": candidate.sentinelforge_version,
        "database_schema_version": candidate.database_schema_version,
        "environment_fingerprint": candidate.environment_fingerprint,
        "configuration_fingerprint": candidate.configuration_fingerprint,
        "policy_set_id": candidate.policy_set_id,
        "policy_version": candidate.policy_version,
        "policy_hash": candidate.policy_hash,
        "content_hash": candidate.content_hash,
    }


def _profile_summary(profile: ReleaseProfile) -> JsonObject:
    return {
        "profile_id": profile.profile_id,
        "version": profile.version,
        "required_suites": profile.required_suites,
        "rule_ids": [rule.rule_id for rule in profile.rules],
        "required_pass_rate": profile.required_pass_rate,
        "allow_manual_review": profile.allow_manual_review,
        "fail_on_rule_error": profile.fail_on_rule_error,
        "content_hash": profile.content_hash,
    }


def _evaluation_summary(run: EvaluationRun) -> JsonObject:
    return {
        "evaluation_run_id": run.evaluation_run_id,
        "suite_id": run.suite_id,
        "suite_version": run.suite_version,
        "status": run.status.value,
        "outcome": run.outcome.value,
        "score": run.score,
        "total_cases": run.total_cases,
        "failed_cases": run.failed_cases,
        "error_cases": run.error_cases,
        "blocked_cases": run.blocked_cases,
        "baseline_id": run.baseline_id,
        "environment_fingerprint": run.environment_fingerprint,
        "configuration_fingerprint": run.configuration_fingerprint,
        "completed_at": None if run.completed_at is None else run.completed_at.isoformat(),
    }


def _baseline_summary(baseline: BaselineSnapshot) -> JsonObject:
    return {
        "baseline_id": baseline.baseline_id,
        "suite_id": baseline.suite_id,
        "suite_version": baseline.suite_version,
        "source_evaluation_run_id": baseline.source_evaluation_run_id,
        "status": baseline.status.value,
        "content_hash": baseline.content_hash,
        "case_count": len(baseline.case_snapshots),
    }


def _regression_summary(comparison: RegressionComparison) -> JsonObject:
    return {
        "regression_comparison_id": comparison.regression_comparison_id,
        "baseline_id": comparison.baseline_id,
        "current_evaluation_run_id": comparison.current_evaluation_run_id,
        "status": comparison.status.value,
        "severity": comparison.severity.value,
        "regressed_cases": comparison.regressed_cases,
        "incomparable_cases": comparison.incomparable_cases,
        "content_hash": comparison.content_hash,
    }


def _row_dict(row: sqlite3.Row) -> JsonObject:
    return {key: row[key] for key in row.keys()}


def _row_dict_with_json(
    row: sqlite3.Row,
    json_fields: tuple[str, ...],
    errors: list[str],
) -> JsonObject:
    item = _row_dict(row)
    for field in json_fields:
        raw = item.pop(field, "{}")
        try:
            decoded = json.loads(str(raw))
            ensure_json_compatible(decoded, field_name=field)
        except (TypeError, ValueError, json.JSONDecodeError):
            errors.append(f"corrupt JSON in {field}")
            decoded = {}
        item[field.removesuffix("_json")] = decoded
    return item
