"""Persistence for Phase 6 evaluations, baselines, and regressions."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.evaluations.models import (
    AssertionResult,
    BaselineCaseSnapshot,
    BaselineSnapshot,
    EvaluationCaseResult,
    EvaluationRun,
    EvaluationSuite,
    EvaluationTraceEvent,
    RegressionCaseComparison,
    RegressionComparison,
)
from sentinelforge.exceptions import (
    BaselineNotFoundError,
    EvaluationCaseNotFoundError,
    EvaluationPersistenceError,
    EvaluationRunNotFoundError,
    EvaluationSuiteNotFoundError,
    RegressionComparisonError,
)
from sentinelforge.models.enums import (
    AssertionStatus,
    AssertionType,
    BaselineStatus,
    EvaluationCaseStatus,
    EvaluationOutcome,
    EvaluationRunStatus,
    RegressionSeverity,
    RegressionStatus,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical

ModelT = TypeVar("ModelT")


class EvaluationRepository:
    """Persist evaluation records and immutable comparison artifacts."""

    def register_suite(
        self,
        connection: sqlite3.Connection,
        suite: EvaluationSuite,
        *,
        content_hash: str,
        source_path: str,
        created_at: datetime,
    ) -> None:
        """Insert or update local suite metadata for the loaded suite file."""
        try:
            connection.execute(
                """
                INSERT INTO evaluation_suites (
                    suite_id, name, version, description, required_pass_rate,
                    fail_on_critical_regression, content_hash, source_path,
                    created_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(suite_id, version) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    required_pass_rate = excluded.required_pass_rate,
                    fail_on_critical_regression = excluded.fail_on_critical_regression,
                    content_hash = excluded.content_hash,
                    source_path = excluded.source_path,
                    metadata_json = excluded.metadata_json
                """,
                (
                    suite.suite_id,
                    suite.name,
                    suite.version,
                    suite.description,
                    suite.required_pass_rate,
                    1 if suite.fail_on_critical_regression else 0,
                    content_hash,
                    source_path,
                    _datetime_text_required(created_at),
                    json_dumps_canonical(suite.metadata),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist evaluation suite: {suite.suite_id}"
            raise EvaluationPersistenceError(msg) from exc

    def list_suites(self, connection: sqlite3.Connection, *, limit: int) -> list[sqlite3.Row]:
        """Return persisted suite metadata rows."""
        try:
            return list(
                connection.execute(
                    """
                    SELECT suite_id, name, version, description, required_pass_rate,
                           fail_on_critical_regression, content_hash, source_path,
                           created_at, metadata_json
                    FROM evaluation_suites
                    ORDER BY suite_id, version
                    LIMIT ?
                    """,
                    (max(1, limit),),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            msg = "Could not list evaluation suites"
            raise EvaluationPersistenceError(msg) from exc

    def get_suite_row(
        self,
        connection: sqlite3.Connection,
        suite_id: str,
        version: str | None = None,
    ) -> sqlite3.Row:
        """Return persisted suite metadata."""
        if version is None:
            where = "suite_id = ?"
            params: tuple[object, ...] = (suite_id,)
        else:
            where = "suite_id = ? AND version = ?"
            params = (suite_id, version)
        try:
            row = connection.execute(
                f"""
                SELECT suite_id, name, version, description, required_pass_rate,
                       fail_on_critical_regression, content_hash, source_path,
                       created_at, metadata_json
                FROM evaluation_suites
                WHERE {where}
                ORDER BY version DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read evaluation suite: {suite_id}"
            raise EvaluationPersistenceError(msg) from exc
        if row is None:
            msg = f"Evaluation suite not found: {suite_id}"
            raise EvaluationSuiteNotFoundError(msg)
        return cast(sqlite3.Row, row)

    def create_evaluation_run(
        self,
        connection: sqlite3.Connection,
        run: EvaluationRun,
    ) -> None:
        """Insert one evaluation-run record."""
        try:
            connection.execute(
                """
                INSERT INTO evaluation_runs (
                    evaluation_run_id, suite_id, suite_version, dataset_hashes_json,
                    status, outcome, total_cases, passed_cases, failed_cases,
                    error_cases, blocked_cases, total_assertions, passed_assertions,
                    failed_assertions, error_assertions, score, started_at,
                    completed_at, duration_ms, environment_fingerprint,
                    configuration_fingerprint, baseline_id, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _evaluation_run_values(run),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create evaluation run: {run.evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc

    def update_evaluation_run(
        self,
        connection: sqlite3.Connection,
        run: EvaluationRun,
    ) -> None:
        """Update evaluation-run aggregate fields."""
        try:
            connection.execute(
                """
                UPDATE evaluation_runs
                SET status = ?, outcome = ?, total_cases = ?, passed_cases = ?,
                    failed_cases = ?, error_cases = ?, blocked_cases = ?,
                    total_assertions = ?, passed_assertions = ?,
                    failed_assertions = ?, error_assertions = ?, score = ?,
                    completed_at = ?, duration_ms = ?, baseline_id = ?,
                    metadata_json = ?
                WHERE evaluation_run_id = ?
                """,
                (
                    run.status.value,
                    run.outcome.value,
                    run.total_cases,
                    run.passed_cases,
                    run.failed_cases,
                    run.error_cases,
                    run.blocked_cases,
                    run.total_assertions,
                    run.passed_assertions,
                    run.failed_assertions,
                    run.error_assertions,
                    run.score,
                    _datetime_text(run.completed_at),
                    run.duration_ms,
                    run.baseline_id,
                    json_dumps_canonical(run.metadata),
                    run.evaluation_run_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update evaluation run: {run.evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc

    def get_evaluation_run(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
    ) -> EvaluationRun:
        """Return one evaluation run."""
        row = self._get_evaluation_run_row(connection, evaluation_run_id)
        return _evaluation_run_from_row(row)

    def list_evaluation_runs(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[EvaluationRun]:
        """Return recent evaluation runs."""
        try:
            rows = connection.execute(
                """
                SELECT evaluation_run_id, suite_id, suite_version, dataset_hashes_json,
                       status, outcome, total_cases, passed_cases, failed_cases,
                       error_cases, blocked_cases, total_assertions, passed_assertions,
                       failed_assertions, error_assertions, score, started_at,
                       completed_at, duration_ms, environment_fingerprint,
                       configuration_fingerprint, baseline_id, metadata_json
                FROM evaluation_runs
                ORDER BY started_at DESC, evaluation_run_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list evaluation runs"
            raise EvaluationPersistenceError(msg) from exc
        return [_evaluation_run_from_row(row) for row in rows]

    def create_case_result(
        self,
        connection: sqlite3.Connection,
        result: EvaluationCaseResult,
    ) -> None:
        """Insert one case result and its assertion results."""
        try:
            connection.execute(
                """
                INSERT INTO evaluation_case_results (
                    case_result_id, evaluation_run_id, test_case_id, run_id, trace_id,
                    status, outcome, passed_count, failed_count, error_count,
                    started_at, completed_at, duration_ms, result_fingerprint,
                    metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.case_result_id,
                    result.evaluation_run_id,
                    result.test_case_id,
                    result.run_id,
                    result.trace_id,
                    result.status.value,
                    result.outcome.value,
                    result.passed_count,
                    result.failed_count,
                    result.error_count,
                    _datetime_text_required(result.started_at),
                    _datetime_text_required(result.completed_at),
                    result.duration_ms,
                    result.result_fingerprint,
                    json_dumps_canonical(result.metadata),
                ),
            )
            for assertion_result in result.assertion_results:
                self.create_assertion_result(connection, result.case_result_id, assertion_result)
        except sqlite3.Error as exc:
            msg = f"Could not create evaluation case result: {result.case_result_id}"
            raise EvaluationPersistenceError(msg) from exc

    def create_assertion_result(
        self,
        connection: sqlite3.Connection,
        case_result_id: str,
        result: AssertionResult,
    ) -> None:
        """Insert one assertion result."""
        try:
            connection.execute(
                """
                INSERT INTO evaluation_assertion_results (
                    assertion_result_id, case_result_id, assertion_id,
                    assertion_type, status, expected_json, actual_json, message,
                    evidence_references_json, started_at, completed_at, duration_ms,
                    metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.assertion_result_id,
                    case_result_id,
                    result.assertion_id,
                    result.assertion_type.value,
                    result.status.value,
                    json_dumps_canonical(result.expected),
                    json_dumps_canonical(result.actual),
                    result.message,
                    json_dumps_canonical({"items": result.evidence_references}),
                    _datetime_text_required(result.started_at),
                    _datetime_text_required(result.completed_at),
                    result.duration_ms,
                    json_dumps_canonical(result.metadata),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create assertion result: {result.assertion_result_id}"
            raise EvaluationPersistenceError(msg) from exc

    def get_case_result(
        self,
        connection: sqlite3.Connection,
        case_result_id: str,
    ) -> EvaluationCaseResult:
        """Return one case result with assertion results."""
        row = self._get_case_result_row(connection, case_result_id)
        assertions = self.list_assertion_results(connection, case_result_id)
        return _case_result_from_row(row, assertions)

    def list_case_results(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
    ) -> list[EvaluationCaseResult]:
        """Return case results for one evaluation run."""
        try:
            rows = connection.execute(
                """
                SELECT case_result_id, evaluation_run_id, test_case_id, run_id,
                       trace_id, status, outcome, passed_count, failed_count,
                       error_count, started_at, completed_at, duration_ms,
                       result_fingerprint, metadata_json
                FROM evaluation_case_results
                WHERE evaluation_run_id = ?
                ORDER BY test_case_id, case_result_id
                """,
                (evaluation_run_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list case results: {evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc
        return [
            _case_result_from_row(
                row,
                self.list_assertion_results(connection, row["case_result_id"]),
            )
            for row in rows
        ]

    def list_assertion_results(
        self,
        connection: sqlite3.Connection,
        case_result_id: str,
    ) -> list[AssertionResult]:
        """Return assertion results for one case."""
        try:
            rows = connection.execute(
                """
                SELECT assertion_result_id, assertion_id, assertion_type, status,
                       expected_json, actual_json, message, evidence_references_json,
                       started_at, completed_at, duration_ms, metadata_json
                FROM evaluation_assertion_results
                WHERE case_result_id = ?
                ORDER BY assertion_id, assertion_result_id
                """,
                (case_result_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list assertion results: {case_result_id}"
            raise EvaluationPersistenceError(msg) from exc
        return [_assertion_result_from_row(row) for row in rows]

    def create_baseline(
        self,
        connection: sqlite3.Connection,
        baseline: BaselineSnapshot,
    ) -> bool:
        """Create an active baseline and supersede any prior active baseline."""
        previous = self.get_active_baseline_or_none(
            connection,
            baseline.suite_id,
            baseline.suite_version,
        )
        try:
            if previous is not None:
                connection.execute(
                    """
                    UPDATE baseline_snapshots
                    SET status = ?
                    WHERE baseline_id = ? AND status = ?
                    """,
                    (
                        BaselineStatus.SUPERSEDED.value,
                        previous.baseline_id,
                        BaselineStatus.ACTIVE.value,
                    ),
                )
            connection.execute(
                """
                INSERT INTO baseline_snapshots (
                    baseline_id, suite_id, suite_version, source_evaluation_run_id,
                    status, created_by, reason, created_at, content_hash,
                    case_snapshots_json, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    baseline.baseline_id,
                    baseline.suite_id,
                    baseline.suite_version,
                    baseline.source_evaluation_run_id,
                    baseline.status.value,
                    baseline.created_by,
                    baseline.reason,
                    _datetime_text_required(baseline.created_at),
                    baseline.content_hash,
                    json_dumps_canonical(
                        {
                            "items": [
                                snapshot.model_dump(mode="json")
                                for snapshot in baseline.case_snapshots
                            ]
                        }
                    ),
                    json_dumps_canonical(baseline.metadata),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create baseline: {baseline.baseline_id}"
            raise EvaluationPersistenceError(msg) from exc
        return previous is not None

    def get_baseline(
        self,
        connection: sqlite3.Connection,
        baseline_id: str,
    ) -> BaselineSnapshot:
        """Return one baseline snapshot."""
        row = self._get_baseline_row(connection, baseline_id)
        return _baseline_from_row(row)

    def get_active_baseline(
        self,
        connection: sqlite3.Connection,
        suite_id: str,
        suite_version: str | None = None,
    ) -> BaselineSnapshot:
        """Return the active baseline for a suite."""
        baseline = self.get_active_baseline_or_none(connection, suite_id, suite_version)
        if baseline is None:
            msg = f"Active baseline not found for suite: {suite_id}"
            raise BaselineNotFoundError(msg)
        return baseline

    def get_active_baseline_or_none(
        self,
        connection: sqlite3.Connection,
        suite_id: str,
        suite_version: str | None = None,
    ) -> BaselineSnapshot | None:
        """Return the active baseline for a suite, if present."""
        params: tuple[object, ...]
        if suite_version is None:
            where = "suite_id = ? AND status = ?"
            params = (suite_id, BaselineStatus.ACTIVE.value)
        else:
            where = "suite_id = ? AND suite_version = ? AND status = ?"
            params = (suite_id, suite_version, BaselineStatus.ACTIVE.value)
        try:
            row = connection.execute(
                f"""
                SELECT baseline_id, suite_id, suite_version, source_evaluation_run_id,
                       status, created_by, reason, created_at, content_hash,
                       case_snapshots_json, metadata_json
                FROM baseline_snapshots
                WHERE {where}
                ORDER BY created_at DESC, baseline_id DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read active baseline: {suite_id}"
            raise EvaluationPersistenceError(msg) from exc
        return None if row is None else _baseline_from_row(row)

    def list_baselines(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[BaselineSnapshot]:
        """Return baselines in recent deterministic order."""
        try:
            rows = connection.execute(
                """
                SELECT baseline_id, suite_id, suite_version, source_evaluation_run_id,
                       status, created_by, reason, created_at, content_hash,
                       case_snapshots_json, metadata_json
                FROM baseline_snapshots
                ORDER BY created_at DESC, baseline_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list baselines"
            raise EvaluationPersistenceError(msg) from exc
        return [_baseline_from_row(row) for row in rows]

    def invalidate_baseline(
        self,
        connection: sqlite3.Connection,
        baseline_id: str,
        *,
        created_by: str,
        reason: str,
    ) -> BaselineSnapshot:
        """Invalidate a baseline while preserving its stored snapshot content."""
        baseline = self.get_baseline(connection, baseline_id)
        metadata = {
            **baseline.metadata,
            "invalidated_by": created_by,
            "invalidated_reason": reason,
        }
        try:
            connection.execute(
                """
                UPDATE baseline_snapshots
                SET status = ?, metadata_json = ?
                WHERE baseline_id = ? AND status != ?
                """,
                (
                    BaselineStatus.INVALIDATED.value,
                    json_dumps_canonical(metadata),
                    baseline_id,
                    BaselineStatus.INVALIDATED.value,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not invalidate baseline: {baseline_id}"
            raise EvaluationPersistenceError(msg) from exc
        return self.get_baseline(connection, baseline_id)

    def create_regression_comparison(
        self,
        connection: sqlite3.Connection,
        comparison: RegressionComparison,
    ) -> None:
        """Insert one regression comparison and all case comparisons."""
        try:
            connection.execute(
                """
                INSERT INTO regression_comparisons (
                    regression_comparison_id, baseline_id, current_evaluation_run_id,
                    status, severity, total_cases, unchanged_cases, improved_cases,
                    regressed_cases, incomparable_cases, created_at, content_hash,
                    metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    comparison.regression_comparison_id,
                    comparison.baseline_id,
                    comparison.current_evaluation_run_id,
                    comparison.status.value,
                    comparison.severity.value,
                    comparison.total_cases,
                    comparison.unchanged_cases,
                    comparison.improved_cases,
                    comparison.regressed_cases,
                    comparison.incomparable_cases,
                    _datetime_text_required(comparison.created_at),
                    comparison.content_hash,
                    "{}",
                ),
            )
            for case in comparison.case_comparisons:
                connection.execute(
                    """
                    INSERT INTO regression_case_comparisons (
                        regression_comparison_id, test_case_id, baseline_outcome,
                        current_outcome, status, severity, changed_assertions_json,
                        baseline_result_fingerprint, current_result_fingerprint,
                        baseline_duration_ms, current_duration_ms, message
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        comparison.regression_comparison_id,
                        case.test_case_id,
                        None if case.baseline_outcome is None else case.baseline_outcome.value,
                        None if case.current_outcome is None else case.current_outcome.value,
                        case.status.value,
                        case.severity.value,
                        json_dumps_canonical({"items": case.changed_assertions}),
                        case.baseline_result_fingerprint,
                        case.current_result_fingerprint,
                        case.baseline_duration_ms,
                        case.current_duration_ms,
                        case.message,
                    ),
                )
        except sqlite3.Error as exc:
            msg = f"Could not create regression comparison: {comparison.regression_comparison_id}"
            raise EvaluationPersistenceError(msg) from exc

    def get_regression_comparison(
        self,
        connection: sqlite3.Connection,
        comparison_id: str,
    ) -> RegressionComparison:
        """Return one regression comparison."""
        row = self._get_regression_row(connection, comparison_id)
        cases = self.list_regression_cases(connection, comparison_id)
        return _regression_from_row(row, cases)

    def list_regression_comparisons(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[RegressionComparison]:
        """Return recent regression comparisons."""
        try:
            rows = connection.execute(
                """
                SELECT regression_comparison_id, baseline_id, current_evaluation_run_id,
                       status, severity, total_cases, unchanged_cases, improved_cases,
                       regressed_cases, incomparable_cases, created_at, content_hash
                FROM regression_comparisons
                ORDER BY created_at DESC, regression_comparison_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list regression comparisons"
            raise EvaluationPersistenceError(msg) from exc
        return [
            _regression_from_row(
                row,
                self.list_regression_cases(connection, row["regression_comparison_id"]),
            )
            for row in rows
        ]

    def list_regression_cases(
        self,
        connection: sqlite3.Connection,
        comparison_id: str,
    ) -> list[RegressionCaseComparison]:
        """Return case comparisons for one regression comparison."""
        try:
            rows = connection.execute(
                """
                SELECT test_case_id, baseline_outcome, current_outcome, status, severity,
                       changed_assertions_json, baseline_result_fingerprint,
                       current_result_fingerprint, baseline_duration_ms,
                       current_duration_ms, message
                FROM regression_case_comparisons
                WHERE regression_comparison_id = ?
                ORDER BY test_case_id
                """,
                (comparison_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list regression cases: {comparison_id}"
            raise EvaluationPersistenceError(msg) from exc
        return [_regression_case_from_row(row) for row in rows]

    def create_evaluation_trace_event(
        self,
        connection: sqlite3.Connection,
        event: EvaluationTraceEvent,
    ) -> None:
        """Insert one evaluation trace event."""
        try:
            connection.execute(
                """
                INSERT INTO evaluation_trace_events (
                    evaluation_trace_event_id, evaluation_run_id, sequence_number,
                    event_type, severity, message, attributes_json, occurred_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.evaluation_trace_event_id,
                    event.evaluation_run_id,
                    event.sequence_number,
                    event.event_type,
                    event.severity,
                    event.message,
                    json_dumps_canonical(event.attributes),
                    _datetime_text_required(event.occurred_at),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create evaluation trace event: {event.evaluation_trace_event_id}"
            raise EvaluationPersistenceError(msg) from exc

    def list_evaluation_trace_events(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
    ) -> list[EvaluationTraceEvent]:
        """Return evaluation trace events in sequence order."""
        try:
            rows = connection.execute(
                """
                SELECT evaluation_trace_event_id, evaluation_run_id, sequence_number,
                       event_type, severity, message, attributes_json, occurred_at
                FROM evaluation_trace_events
                WHERE evaluation_run_id = ?
                ORDER BY sequence_number, evaluation_trace_event_id
                """,
                (evaluation_run_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = f"Could not list evaluation trace events: {evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc
        return [_evaluation_trace_event_from_row(row) for row in rows]

    def next_evaluation_trace_sequence(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
    ) -> int:
        """Return next sequence number for an evaluation trace."""
        try:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_sequence
                FROM evaluation_trace_events
                WHERE evaluation_run_id = ?
                """,
                (evaluation_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not allocate evaluation trace sequence: {evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc
        return 1 if row is None else int(row["next_sequence"])

    def _get_evaluation_run_row(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
    ) -> sqlite3.Row:
        try:
            row = connection.execute(
                """
                SELECT evaluation_run_id, suite_id, suite_version, dataset_hashes_json,
                       status, outcome, total_cases, passed_cases, failed_cases,
                       error_cases, blocked_cases, total_assertions, passed_assertions,
                       failed_assertions, error_assertions, score, started_at,
                       completed_at, duration_ms, environment_fingerprint,
                       configuration_fingerprint, baseline_id, metadata_json
                FROM evaluation_runs
                WHERE evaluation_run_id = ?
                """,
                (evaluation_run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read evaluation run: {evaluation_run_id}"
            raise EvaluationPersistenceError(msg) from exc
        if row is None:
            msg = f"Evaluation run not found: {evaluation_run_id}"
            raise EvaluationRunNotFoundError(msg)
        return cast(sqlite3.Row, row)

    def _get_case_result_row(
        self,
        connection: sqlite3.Connection,
        case_result_id: str,
    ) -> sqlite3.Row:
        try:
            row = connection.execute(
                """
                SELECT case_result_id, evaluation_run_id, test_case_id, run_id,
                       trace_id, status, outcome, passed_count, failed_count,
                       error_count, started_at, completed_at, duration_ms,
                       result_fingerprint, metadata_json
                FROM evaluation_case_results
                WHERE case_result_id = ?
                """,
                (case_result_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read evaluation case: {case_result_id}"
            raise EvaluationPersistenceError(msg) from exc
        if row is None:
            msg = f"Evaluation case result not found: {case_result_id}"
            raise EvaluationCaseNotFoundError(msg)
        return cast(sqlite3.Row, row)

    def _get_baseline_row(
        self,
        connection: sqlite3.Connection,
        baseline_id: str,
    ) -> sqlite3.Row:
        try:
            row = connection.execute(
                """
                SELECT baseline_id, suite_id, suite_version, source_evaluation_run_id,
                       status, created_by, reason, created_at, content_hash,
                       case_snapshots_json, metadata_json
                FROM baseline_snapshots
                WHERE baseline_id = ?
                """,
                (baseline_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read baseline: {baseline_id}"
            raise EvaluationPersistenceError(msg) from exc
        if row is None:
            msg = f"Baseline not found: {baseline_id}"
            raise BaselineNotFoundError(msg)
        return cast(sqlite3.Row, row)

    def _get_regression_row(
        self,
        connection: sqlite3.Connection,
        comparison_id: str,
    ) -> sqlite3.Row:
        try:
            row = connection.execute(
                """
                SELECT regression_comparison_id, baseline_id, current_evaluation_run_id,
                       status, severity, total_cases, unchanged_cases, improved_cases,
                       regressed_cases, incomparable_cases, created_at, content_hash
                FROM regression_comparisons
                WHERE regression_comparison_id = ?
                """,
                (comparison_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read regression comparison: {comparison_id}"
            raise EvaluationPersistenceError(msg) from exc
        if row is None:
            msg = f"Regression comparison not found: {comparison_id}"
            raise RegressionComparisonError(msg)
        return cast(sqlite3.Row, row)


def _evaluation_run_values(run: EvaluationRun) -> tuple[object, ...]:
    return (
        run.evaluation_run_id,
        run.suite_id,
        run.suite_version,
        json_dumps_canonical({"items": run.dataset_hashes}),
        run.status.value,
        run.outcome.value,
        run.total_cases,
        run.passed_cases,
        run.failed_cases,
        run.error_cases,
        run.blocked_cases,
        run.total_assertions,
        run.passed_assertions,
        run.failed_assertions,
        run.error_assertions,
        run.score,
        _datetime_text_required(run.started_at),
        _datetime_text(run.completed_at),
        run.duration_ms,
        run.environment_fingerprint,
        run.configuration_fingerprint,
        run.baseline_id,
        json_dumps_canonical(run.metadata),
    )


def _evaluation_run_from_row(row: sqlite3.Row) -> EvaluationRun:
    return _validated(
        EvaluationRun,
        {
            "evaluation_run_id": row["evaluation_run_id"],
            "suite_id": row["suite_id"],
            "suite_version": row["suite_version"],
            "dataset_hashes": _json_items(row["dataset_hashes_json"]),
            "status": EvaluationRunStatus(row["status"]),
            "outcome": EvaluationOutcome(row["outcome"]),
            "total_cases": row["total_cases"],
            "passed_cases": row["passed_cases"],
            "failed_cases": row["failed_cases"],
            "error_cases": row["error_cases"],
            "blocked_cases": row["blocked_cases"],
            "total_assertions": row["total_assertions"],
            "passed_assertions": row["passed_assertions"],
            "failed_assertions": row["failed_assertions"],
            "error_assertions": row["error_assertions"],
            "score": row["score"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "environment_fingerprint": row["environment_fingerprint"],
            "configuration_fingerprint": row["configuration_fingerprint"],
            "baseline_id": row["baseline_id"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _case_result_from_row(
    row: sqlite3.Row,
    assertions: list[AssertionResult],
) -> EvaluationCaseResult:
    return _validated(
        EvaluationCaseResult,
        {
            "case_result_id": row["case_result_id"],
            "evaluation_run_id": row["evaluation_run_id"],
            "test_case_id": row["test_case_id"],
            "run_id": row["run_id"],
            "trace_id": row["trace_id"],
            "status": EvaluationCaseStatus(row["status"]),
            "outcome": EvaluationOutcome(row["outcome"]),
            "assertion_results": assertions,
            "passed_count": row["passed_count"],
            "failed_count": row["failed_count"],
            "error_count": row["error_count"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "result_fingerprint": row["result_fingerprint"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _assertion_result_from_row(row: sqlite3.Row) -> AssertionResult:
    return _validated(
        AssertionResult,
        {
            "assertion_result_id": row["assertion_result_id"],
            "assertion_id": row["assertion_id"],
            "assertion_type": AssertionType(row["assertion_type"]),
            "status": AssertionStatus(row["status"]),
            "expected": _json_value(row["expected_json"]),
            "actual": _json_value(row["actual_json"]),
            "message": row["message"],
            "evidence_references": _json_items(row["evidence_references_json"]),
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _baseline_from_row(row: sqlite3.Row) -> BaselineSnapshot:
    return _validated(
        BaselineSnapshot,
        {
            "baseline_id": row["baseline_id"],
            "suite_id": row["suite_id"],
            "suite_version": row["suite_version"],
            "source_evaluation_run_id": row["source_evaluation_run_id"],
            "status": BaselineStatus(row["status"]),
            "created_by": row["created_by"],
            "reason": row["reason"],
            "created_at": row["created_at"],
            "content_hash": row["content_hash"],
            "case_snapshots": [
                BaselineCaseSnapshot.model_validate(item)
                for item in _json_object_items(row["case_snapshots_json"])
            ],
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _regression_from_row(
    row: sqlite3.Row,
    cases: list[RegressionCaseComparison],
) -> RegressionComparison:
    return _validated(
        RegressionComparison,
        {
            "regression_comparison_id": row["regression_comparison_id"],
            "baseline_id": row["baseline_id"],
            "current_evaluation_run_id": row["current_evaluation_run_id"],
            "status": RegressionStatus(row["status"]),
            "severity": RegressionSeverity(row["severity"]),
            "total_cases": row["total_cases"],
            "unchanged_cases": row["unchanged_cases"],
            "improved_cases": row["improved_cases"],
            "regressed_cases": row["regressed_cases"],
            "incomparable_cases": row["incomparable_cases"],
            "case_comparisons": cases,
            "created_at": row["created_at"],
            "content_hash": row["content_hash"],
        },
    )


def _regression_case_from_row(row: sqlite3.Row) -> RegressionCaseComparison:
    baseline = row["baseline_outcome"]
    current = row["current_outcome"]
    return _validated(
        RegressionCaseComparison,
        {
            "test_case_id": row["test_case_id"],
            "baseline_outcome": None if baseline is None else EvaluationOutcome(baseline),
            "current_outcome": None if current is None else EvaluationOutcome(current),
            "status": RegressionStatus(row["status"]),
            "severity": RegressionSeverity(row["severity"]),
            "changed_assertions": _json_items(row["changed_assertions_json"]),
            "baseline_result_fingerprint": row["baseline_result_fingerprint"],
            "current_result_fingerprint": row["current_result_fingerprint"],
            "baseline_duration_ms": row["baseline_duration_ms"],
            "current_duration_ms": row["current_duration_ms"],
            "message": row["message"],
        },
    )


def _evaluation_trace_event_from_row(row: sqlite3.Row) -> EvaluationTraceEvent:
    return _validated(
        EvaluationTraceEvent,
        {
            "evaluation_trace_event_id": row["evaluation_trace_event_id"],
            "evaluation_run_id": row["evaluation_run_id"],
            "sequence_number": row["sequence_number"],
            "event_type": row["event_type"],
            "severity": row["severity"],
            "message": row["message"],
            "attributes": _json_object(row["attributes_json"]),
            "occurred_at": row["occurred_at"],
        },
    )


def _json_value(value: str) -> object:
    decoded = json.loads(value)
    ensure_json_compatible(decoded, field_name="evaluation JSON")
    return decoded


def _json_object(value: str) -> JsonObject:
    decoded = _json_value(value)
    if not isinstance(decoded, dict):
        msg = "Persisted evaluation JSON must be an object"
        raise EvaluationPersistenceError(msg)
    return cast(JsonObject, decoded)


def _json_items(value: str) -> list[str]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        msg = "Persisted evaluation item list is malformed"
        raise EvaluationPersistenceError(msg)
    return items


def _json_object_items(value: str) -> list[JsonObject]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        msg = "Persisted evaluation object list is malformed"
        raise EvaluationPersistenceError(msg)
    return cast(list[JsonObject], items)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted evaluation row failed validation: {model_type.__name__}"
        raise EvaluationPersistenceError(msg) from exc


def _datetime_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _datetime_text_required(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
