"""Suite execution engine for Phase 6 evaluations."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.artifact_collector import RunArtifactCollector
from sentinelforge.evaluations.assertions import (
    build_default_assertion_registry,
    evaluate_assertion,
)
from sentinelforge.evaluations.fingerprints import (
    canonical_hash,
    configuration_fingerprint,
    environment_fingerprint,
    evidence_summary,
    policy_outcomes,
    result_fingerprint,
    tool_call_summary,
)
from sentinelforge.evaluations.identifiers import (
    generate_case_result_id,
    generate_evaluation_run_id,
    generate_evaluation_trace_event_id,
)
from sentinelforge.evaluations.loader import (
    EvaluationLoader,
    LoadedEvaluationDataset,
    LoadedEvaluationSuite,
)
from sentinelforge.evaluations.models import (
    EvaluationCaseResult,
    EvaluationRun,
    EvaluationTestCase,
    EvaluationTraceEvent,
)
from sentinelforge.evaluations.regressions import RegressionComparator
from sentinelforge.evaluations.reports import EvaluationReportWriter
from sentinelforge.evaluations.scoring import aggregate_score, case_outcome
from sentinelforge.exceptions import BaselineNotFoundError, EvaluationError
from sentinelforge.models.common import JsonObject, utc_now
from sentinelforge.models.enums import (
    AssertionStatus,
    AuditEventType,
    EvaluationCaseStatus,
    EvaluationOutcome,
    EvaluationRunStatus,
    RunStatus,
    Severity,
)
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.services.application import build_run_manager
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository
from sentinelforge.storage.repositories.run_repository import RunRepository


class EvaluationRunner:
    """Execute suites and persist deterministic evaluation results."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        loader: EvaluationLoader | None = None,
        repository: EvaluationRepository | None = None,
        collector: RunArtifactCollector | None = None,
    ) -> None:
        self.settings = settings
        self.loader = loader or EvaluationLoader(settings)
        self.repository = repository or EvaluationRepository()
        self.collector = collector or RunArtifactCollector()
        self.registry = build_default_assertion_registry()
        self.audit_repository = RunRepository()

    def run_suite(
        self,
        suite_id_or_path: str,
        *,
        baseline_id: str | None = None,
    ) -> tuple[EvaluationRun, str | None]:
        """Run one suite and return the persisted evaluation run and comparison ID."""
        loaded = self.loader.load_suite_reference(suite_id_or_path)
        database = DatabaseManager.from_settings(self.settings)
        database.initialize_schema(
            application_name=self.settings.application.name,
            application_version=self.settings.application.version,
        )
        evaluation_run_id = generate_evaluation_run_id()
        started_at = utc_now()
        selected_baseline = baseline_id
        initial = EvaluationRun(
            evaluation_run_id=evaluation_run_id,
            suite_id=loaded.suite.suite_id,
            suite_version=loaded.suite.version,
            dataset_hashes=[dataset.content_hash for dataset in loaded.datasets],
            status=EvaluationRunStatus.CREATED,
            outcome=EvaluationOutcome.ERROR,
            total_cases=0,
            passed_cases=0,
            failed_cases=0,
            error_cases=0,
            blocked_cases=0,
            total_assertions=0,
            passed_assertions=0,
            failed_assertions=0,
            error_assertions=0,
            score=0.0,
            started_at=started_at,
            environment_fingerprint=environment_fingerprint(self.settings),
            configuration_fingerprint=configuration_fingerprint(self.settings),
            baseline_id=selected_baseline,
            metadata=_run_metadata(loaded),
        )
        comparison_id: str | None = None
        with database.connection() as connection:
            self.repository.register_suite(
                connection,
                loaded.suite,
                content_hash=loaded.content_hash,
                source_path=loaded.source_path_display,
                created_at=started_at,
            )
            self.repository.create_evaluation_run(connection, initial)
            self._trace(
                connection,
                evaluation_run_id,
                "EVALUATION_RUN_STARTED",
                Severity.INFO,
                "Evaluation run started.",
                {"suite_id": loaded.suite.suite_id, "suite_version": loaded.suite.version},
            )

        try:
            manager = build_run_manager(self.settings)
            case_results = self._execute_cases(database, manager, loaded, evaluation_run_id)
            final = self._finalize_run(
                database,
                initial,
                case_results,
                selected_baseline=selected_baseline,
            )
            if selected_baseline is None:
                with database.connection() as connection:
                    try:
                        selected_baseline = self.repository.get_active_baseline(
                            connection,
                            final.suite_id,
                            final.suite_version,
                        ).baseline_id
                    except BaselineNotFoundError:
                        selected_baseline = None
            if selected_baseline is not None:
                with database.connection() as connection:
                    comparison = RegressionComparator(settings=self.settings).compare(
                        connection,
                        evaluation_run_id=final.evaluation_run_id,
                        baseline_id=selected_baseline,
                        persist=True,
                    )
                    comparison_id = comparison.regression_comparison_id
                    final = final.model_copy(update={"baseline_id": selected_baseline})
                    self.repository.update_evaluation_run(connection, final)
                    self._trace(
                        connection,
                        evaluation_run_id,
                        "REGRESSION_COMPARED",
                        Severity.INFO,
                        "Regression comparison completed.",
                        {
                            "regression_comparison_id": comparison_id,
                            "regression_severity": comparison.severity.value,
                        },
                    )
            EvaluationReportWriter(settings=self.settings).write(evaluation_run_id)
            return final, comparison_id
        except Exception as exc:
            failed_at = utc_now()
            failed = initial.model_copy(
                update={
                    "status": EvaluationRunStatus.FAILED,
                    "outcome": EvaluationOutcome.ERROR,
                    "completed_at": failed_at,
                    "duration_ms": _duration_ms(started_at, failed_at),
                    "metadata": {**initial.metadata, "error": exc.__class__.__name__},
                }
            )
            with database.connection() as connection:
                self.repository.update_evaluation_run(connection, failed)
                self._trace(
                    connection,
                    evaluation_run_id,
                    "EVALUATION_RUN_FAILED",
                    Severity.ERROR,
                    "Evaluation run failed.",
                    {"error": exc.__class__.__name__},
                )
                self._audit_evaluation(connection, failed)
            if isinstance(exc, EvaluationError):
                raise
            msg = f"Evaluation run failed: {exc.__class__.__name__}"
            raise EvaluationError(msg) from exc

    def _execute_cases(
        self,
        database: DatabaseManager,
        manager: RunManager,
        loaded: LoadedEvaluationSuite,
        evaluation_run_id: str,
    ) -> list[EvaluationCaseResult]:
        case_results: list[EvaluationCaseResult] = []
        for dataset in loaded.datasets:
            for test_case in dataset.dataset.test_cases:
                case_started_at = utc_now()
                with database.connection() as connection:
                    self._trace(
                        connection,
                        evaluation_run_id,
                        "EVALUATION_CASE_STARTED",
                        Severity.INFO,
                        "Evaluation case started.",
                        {"test_case_id": test_case.test_case_id},
                    )
                if not test_case.enabled:
                    skipped = self._skipped_case(
                        evaluation_run_id,
                        test_case,
                        case_started_at,
                    )
                    with database.connection() as connection:
                        self.repository.create_case_result(connection, skipped)
                        self._trace(
                            connection,
                            evaluation_run_id,
                            "EVALUATION_CASE_COMPLETED",
                            Severity.INFO,
                            "Evaluation case skipped.",
                            {
                                "test_case_id": test_case.test_case_id,
                                "outcome": skipped.outcome.value,
                                "status": skipped.status.value,
                            },
                        )
                    case_results.append(skipped)
                    continue
                task = _agent_task_from_case(test_case, dataset)
                summary = manager.run_task(task)
                with database.connection() as connection:
                    context = self.collector.collect(connection, summary.run_id)
                    assertion_results = [
                        evaluate_assertion(assertion, context, self.registry)
                        for assertion in test_case.assertions
                    ]
                    for result in assertion_results:
                        self._trace(
                            connection,
                            evaluation_run_id,
                            "EVALUATION_ASSERTION_EVALUATED",
                            Severity.INFO
                            if result.status is AssertionStatus.PASSED
                            else Severity.WARNING,
                            "Evaluation assertion evaluated.",
                            {
                                "test_case_id": test_case.test_case_id,
                                "assertion_id": result.assertion_id,
                                "assertion_type": result.assertion_type.value,
                                "status": result.status.value,
                            },
                        )
                    statuses = {
                        result.assertion_id: result.status
                        for result in assertion_results
                    }
                    outcome = case_outcome(
                        test_case.assertions,
                        statuses,
                        blocked_without_expectation=(
                            summary.run_status is RunStatus.BLOCKED
                            and not _case_expects_blocked(test_case)
                        ),
                    )
                    case_status = _case_status(outcome)
                    passed_count = sum(
                        1
                        for result in assertion_results
                        if result.status is AssertionStatus.PASSED
                    )
                    failed_count = sum(
                        1
                        for result in assertion_results
                        if result.status is AssertionStatus.FAILED
                    )
                    error_count = sum(
                        1
                        for result in assertion_results
                        if result.status is AssertionStatus.ERROR
                    )
                    completed_at = utc_now()
                    case_result = EvaluationCaseResult(
                        case_result_id=generate_case_result_id(),
                        evaluation_run_id=evaluation_run_id,
                        test_case_id=test_case.test_case_id,
                        run_id=summary.run_id,
                        trace_id=None if context.trace is None else context.trace.trace_id,
                        status=case_status,
                        outcome=outcome,
                        assertion_results=assertion_results,
                        passed_count=passed_count,
                        failed_count=failed_count,
                        error_count=error_count,
                        started_at=case_started_at,
                        completed_at=completed_at,
                        duration_ms=_duration_ms(case_started_at, completed_at),
                        result_fingerprint=result_fingerprint(context),
                        metadata={
                            "run_status": summary.run_status.value,
                            "policy_outcomes": policy_outcomes(context),
                            "tool_call_summary": tool_call_summary(context),
                            "evidence_summary": evidence_summary(context),
                        },
                    )
                    self.repository.create_case_result(connection, case_result)
                    self._trace(
                        connection,
                        evaluation_run_id,
                        "EVALUATION_CASE_COMPLETED",
                        Severity.INFO
                        if outcome is EvaluationOutcome.PASS
                        else Severity.WARNING,
                        "Evaluation case completed.",
                        {"test_case_id": test_case.test_case_id, "outcome": outcome.value},
                    )
                case_results.append(case_result)
        return case_results

    def _skipped_case(
        self,
        evaluation_run_id: str,
        test_case: EvaluationTestCase,
        started_at: datetime,
    ) -> EvaluationCaseResult:
        completed_at = utc_now()
        return EvaluationCaseResult(
            case_result_id=generate_case_result_id(),
            evaluation_run_id=evaluation_run_id,
            test_case_id=test_case.test_case_id,
            status=EvaluationCaseStatus.SKIPPED,
            outcome=EvaluationOutcome.BLOCKED,
            assertion_results=[],
            passed_count=0,
            failed_count=0,
            error_count=0,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=_duration_ms(started_at, completed_at),
            result_fingerprint=canonical_hash({"skipped": test_case.test_case_id}),
            metadata={"skip_reason": "case disabled by dataset"},
        )

    def _finalize_run(
        self,
        database: DatabaseManager,
        initial: EvaluationRun,
        cases: list[EvaluationCaseResult],
        *,
        selected_baseline: str | None,
    ) -> EvaluationRun:
        completed_at = utc_now()
        all_assertions = [
            assertion
            for case in cases
            for assertion in case.assertion_results
        ]
        passed_assertions = sum(
            1 for assertion in all_assertions if assertion.status is AssertionStatus.PASSED
        )
        failed_assertions = sum(
            1 for assertion in all_assertions if assertion.status is AssertionStatus.FAILED
        )
        error_assertions = sum(
            1 for assertion in all_assertions if assertion.status is AssertionStatus.ERROR
        )
        required_passed = sum(
            1
            for case in cases
            for assertion in case.assertion_results
            if assertion.metadata.get("required") is True
            and assertion.status is AssertionStatus.PASSED
        )
        required_total = sum(
            1
            for case in cases
            for assertion in case.assertion_results
            if assertion.metadata.get("required") is True
        )
        score = aggregate_score(required_passed, required_total)
        outcome = _suite_outcome(cases, score, initial.metadata)
        final = initial.model_copy(
            update={
                "status": EvaluationRunStatus.COMPLETED,
                "outcome": outcome,
                "total_cases": len(cases),
                "passed_cases": sum(1 for case in cases if case.outcome is EvaluationOutcome.PASS),
                "failed_cases": sum(1 for case in cases if case.outcome is EvaluationOutcome.FAIL),
                "error_cases": sum(1 for case in cases if case.outcome is EvaluationOutcome.ERROR),
                "blocked_cases": sum(
                    1 for case in cases if case.outcome is EvaluationOutcome.BLOCKED
                ),
                "total_assertions": len(all_assertions),
                "passed_assertions": passed_assertions,
                "failed_assertions": failed_assertions,
                "error_assertions": error_assertions,
                "score": score,
                "completed_at": completed_at,
                "duration_ms": _duration_ms(initial.started_at, completed_at),
                "baseline_id": selected_baseline,
            }
        )
        with database.connection() as connection:
            self.repository.update_evaluation_run(connection, final)
            self._trace(
                connection,
                final.evaluation_run_id,
                "EVALUATION_RUN_COMPLETED",
                Severity.INFO if outcome is EvaluationOutcome.PASS else Severity.WARNING,
                "Evaluation run completed.",
                {"outcome": outcome.value, "score": score},
            )
            self._audit_evaluation(connection, final)
        return final

    def _trace(
        self,
        connection: sqlite3.Connection,
        evaluation_run_id: str,
        event_type: str,
        severity: Severity,
        message: str,
        attributes: JsonObject,
    ) -> None:
        sequence = self.repository.next_evaluation_trace_sequence(connection, evaluation_run_id)
        self.repository.create_evaluation_trace_event(
            connection,
            EvaluationTraceEvent(
                evaluation_trace_event_id=generate_evaluation_trace_event_id(),
                evaluation_run_id=evaluation_run_id,
                sequence_number=sequence,
                event_type=event_type,
                severity=severity.value,
                message=message,
                attributes=attributes,
                occurred_at=utc_now(),
            ),
        )

    def _audit_evaluation(
        self,
        connection: sqlite3.Connection,
        run: EvaluationRun,
    ) -> None:
        self.audit_repository.record_audit_event(
            connection,
            event_type=AuditEventType.EVALUATION_SUITE_EXECUTED,
            severity=Severity.INFO,
            message="Evaluation suite executed.",
            details=_audit_details(run),
        )
        event_type = {
            EvaluationOutcome.PASS: AuditEventType.EVALUATION_RUN_PASSED,
            EvaluationOutcome.FAIL: AuditEventType.EVALUATION_RUN_FAILED,
            EvaluationOutcome.BLOCKED: AuditEventType.EVALUATION_RUN_FAILED,
            EvaluationOutcome.ERROR: AuditEventType.EVALUATION_RUN_ERROR,
        }[run.outcome]
        severity = Severity.INFO if run.outcome is EvaluationOutcome.PASS else Severity.ERROR
        self.audit_repository.record_audit_event(
            connection,
            event_type=event_type,
            severity=severity,
            message="Evaluation run completed.",
            details=_audit_details(run),
        )


def _agent_task_from_case(
    test_case: EvaluationTestCase,
    dataset: LoadedEvaluationDataset,
) -> AgentTask:
    task_hash = canonical_hash(
        {
            "dataset_id": dataset.dataset.dataset_id,
            "dataset_version": dataset.dataset.version,
            "test_case_id": test_case.test_case_id,
            "task": test_case.task,
        }
    ).removeprefix("sha256:")[:8]
    task_id = f"evaltask-{test_case.test_case_id[:80]}-{task_hash}"
    expected = test_case.task.get("expected_output")
    agent_id = test_case.task.get("agent_id")
    input_payload = test_case.task.get("input")
    if not isinstance(agent_id, str) or not isinstance(input_payload, dict):
        msg = f"Evaluation case task is malformed: {test_case.test_case_id}"
        raise EvaluationError(msg)
    return AgentTask(
        task_id=task_id,
        name=test_case.name,
        description=test_case.description or f"Evaluation case {test_case.test_case_id}",
        agent_id=agent_id,
        input={str(key): value for key, value in input_payload.items()},
        expected_output=expected if isinstance(expected, dict) else None,
        metadata={
            "source": "phase6.evaluation",
            "dataset_id": dataset.dataset.dataset_id,
            "dataset_version": dataset.dataset.version,
            "test_case_id": test_case.test_case_id,
        },
        created_at=dataset.dataset.created_at,
    )


def _run_metadata(loaded: LoadedEvaluationSuite) -> JsonObject:
    return {
        "suite_hash": loaded.content_hash,
        "suite_source": loaded.source_path_display,
        "required_pass_rate": loaded.suite.required_pass_rate,
        "fail_on_critical_regression": loaded.suite.fail_on_critical_regression,
        "datasets": [
            {
                "dataset_id": dataset.dataset.dataset_id,
                "version": dataset.dataset.version,
                "content_hash": dataset.content_hash,
                "source_path": dataset.source_path_display,
            }
            for dataset in loaded.datasets
        ],
    }


def _case_status(outcome: EvaluationOutcome) -> EvaluationCaseStatus:
    if outcome is EvaluationOutcome.PASS:
        return EvaluationCaseStatus.PASSED
    if outcome is EvaluationOutcome.FAIL:
        return EvaluationCaseStatus.FAILED
    if outcome is EvaluationOutcome.ERROR:
        return EvaluationCaseStatus.ERROR
    return EvaluationCaseStatus.BLOCKED


def _case_expects_blocked(case: EvaluationTestCase) -> bool:
    return any(
        (
            assertion.assertion_type.value == "RUN_STATUS_EQUALS"
            and assertion.expected == "BLOCKED"
        )
        or assertion.assertion_type.value
        in {"APPROVAL_CREATED", "APPROVAL_STATUS_EQUALS"}
        for assertion in case.assertions
    )


def _suite_outcome(
    cases: list[EvaluationCaseResult],
    score: float,
    metadata: JsonObject,
) -> EvaluationOutcome:
    if any(case.outcome is EvaluationOutcome.ERROR for case in cases):
        return EvaluationOutcome.ERROR
    if any(case.outcome is EvaluationOutcome.FAIL for case in cases):
        return EvaluationOutcome.FAIL
    if any(case.outcome is EvaluationOutcome.BLOCKED for case in cases):
        return EvaluationOutcome.BLOCKED
    required_pass_rate = metadata.get("required_pass_rate")
    if isinstance(required_pass_rate, int | float) and score < required_pass_rate:
        return EvaluationOutcome.FAIL
    return EvaluationOutcome.PASS


def _audit_details(run: EvaluationRun) -> JsonObject:
    return {
        "evaluation_run_id": run.evaluation_run_id,
        "suite_id": run.suite_id,
        "suite_version": run.suite_version,
        "outcome": run.outcome.value,
        "score": run.score,
        "baseline_id": run.baseline_id,
    }


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))
