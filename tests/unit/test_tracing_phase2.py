"""Phase 2 structured trace unit tests."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelforge.adapters.base import BaseAgentAdapter
from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.exceptions import (
    SpanAlreadyCompletedError,
    TraceAlreadyCompletedError,
    TraceNotFoundError,
    TraceSerializationError,
    TraceSizeLimitError,
)
from sentinelforge.models.common import SAFE_IDENTIFIER_PATTERN, utc_now
from sentinelforge.models.enums import (
    EvaluationStatus,
    RunStatus,
    Severity,
    SpanStatus,
    TraceEventType,
    TraceStatus,
)
from sentinelforge.models.run import RunRecord, RunSummary
from sentinelforge.models.task import AgentTask
from sentinelforge.models.trace import TraceEvent, TraceRecord, TraceSpan
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from sentinelforge.storage.repositories.trace_repository import TraceRepository
from sentinelforge.tracing.export import TraceExporter
from sentinelforge.tracing.identifiers import generate_event_id, generate_span_id, generate_trace_id
from sentinelforge.tracing.recorder import TraceRecorder
from sentinelforge.tracing.sanitizer import REDACTED, SanitizerLimits, TraceSanitizer
from tests.conftest import valid_task_payload


def test_trace_models_accept_valid_records() -> None:
    now = utc_now()
    trace = TraceRecord(
        trace_id="trace-20260101t000000z-abcdef12",
        run_id="run-20260101t000000z-abcdef12",
        task_id="echo-task-001",
        agent_id="deterministic-echo-agent",
        status=TraceStatus.ACTIVE,
        started_at=now,
        created_at=now,
    )
    span = TraceSpan(
        span_id="span-abcdef1234567890",
        trace_id=trace.trace_id,
        parent_span_id=None,
        name="run",
        component="runtime",
        operation="run_task",
        status=SpanStatus.RUNNING,
        sequence_number=1,
        started_at=now,
        attributes={"safe": True},
        created_at=now,
    )
    event = TraceEvent(
        event_id="evt-abcdef1234567890",
        trace_id=trace.trace_id,
        span_id=span.span_id,
        run_id=trace.run_id,
        sequence_number=1,
        event_type=TraceEventType.SPAN_STARTED,
        severity=Severity.INFO.value,
        component="runtime",
        message="Span started.",
        attributes={"safe": True},
        occurred_at=now,
    )

    assert trace.status is TraceStatus.ACTIVE
    assert span.status is SpanStatus.RUNNING
    assert event.event_type is TraceEventType.SPAN_STARTED


def test_trace_models_reject_bad_lifecycle_and_relationships() -> None:
    now = utc_now()

    with pytest.raises(ValidationError):
        TraceRecord(
            trace_id="trace-20260101t000000z-abcdef12",
            run_id="run-20260101t000000z-abcdef12",
            task_id="echo-task-001",
            agent_id="deterministic-echo-agent",
            status=TraceStatus.COMPLETED,
            started_at=now,
            completed_at=now - timedelta(seconds=1),
            duration_ms=1,
            created_at=now,
        )
    with pytest.raises(ValidationError):
        TraceSpan(
            span_id="span-abcdef1234567890",
            trace_id="trace-20260101t000000z-abcdef12",
            parent_span_id="span-abcdef1234567890",
            name="run",
            component="runtime",
            operation="run_task",
            status=SpanStatus.RUNNING,
            sequence_number=1,
            started_at=now,
            created_at=now,
        )
    with pytest.raises(ValidationError):
        TraceEvent(
            event_id="evt-abcdef1234567890",
            trace_id="trace-20260101t000000z-abcdef12",
            run_id="run-20260101t000000z-abcdef12",
            sequence_number=0,
            event_type=TraceEventType.TRACE_STARTED,
            severity=Severity.INFO.value,
            component="runtime",
            message="bad",
            attributes={},
            occurred_at=now,
            unexpected=True,
        )


def test_identifier_generators_are_safe_and_distinct() -> None:
    trace_ids = {generate_trace_id() for _ in range(10)}
    span_ids = {generate_span_id() for _ in range(10)}
    event_ids = {generate_event_id() for _ in range(10)}

    assert len(trace_ids) == 10
    assert len(span_ids) == 10
    assert len(event_ids) == 10
    assert all(SAFE_IDENTIFIER_PATTERN.fullmatch(identifier) for identifier in trace_ids)
    assert all(SAFE_IDENTIFIER_PATTERN.fullmatch(identifier) for identifier in span_ids)
    assert all(SAFE_IDENTIFIER_PATTERN.fullmatch(identifier) for identifier in event_ids)


def test_sanitizer_redacts_and_limits_without_mutating_input() -> None:
    payload: dict[str, object] = {
        "token": "super-secret",
        "nested": {"Api_Key": "abc123", "visible": "ok"},
        "message": "authorization=Bearer-secret value",
        "items": list(range(5)),
        "path": Path("/Users/example/private/project/private.txt"),
    }
    sanitizer = TraceSanitizer(
        SanitizerLimits(max_event_message_length=40, max_attribute_depth=3, max_attribute_items=10)
    )

    first = sanitizer.sanitize_attributes(payload)
    second = sanitizer.sanitize_attributes(payload)

    assert first == second
    assert first["token"] == REDACTED
    assert first["nested"] == {"Api_Key": REDACTED, "visible": "ok"}
    assert first["message"] == f"authorization={REDACTED} value"
    assert "Bearer-secret" not in str(first["message"])
    assert first["items"] == [0, 1, 2, 3, 4]
    assert payload["token"] == "super-secret"

    limited = TraceSanitizer(SanitizerLimits(max_attribute_items=2)).sanitize_attributes(
        {"items": [1, 2, 3]}
    )
    assert limited["items"] == [1, 2, "[TRUNCATED]"]


def test_sanitizer_enforces_serialized_size_limit() -> None:
    sanitizer = TraceSanitizer(SanitizerLimits(max_attribute_json_bytes=128))

    with pytest.raises(TraceSizeLimitError):
        sanitizer.sanitize_attributes({"value": "x" * 500})


def test_repository_records_ordered_timeline_and_terminal_guards(
    initialized_database: DatabaseManager,
) -> None:
    summary = _run_task(initialized_database)
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        trace = repository.get_trace_by_run_id(connection, summary.run_id)
        timeline = repository.get_timeline(connection, trace.trace_id)

        assert trace.status is TraceStatus.COMPLETED
        assert [event.sequence_number for event in timeline.events] == list(
            range(1, len(timeline.events) + 1)
        )
        assert {span.name for span in timeline.spans} >= {
            "run",
            "task_validation",
            "agent_lookup",
            "agent_execution",
            "evaluation",
            "persistence",
            "run_finalization",
        }
        assert repository.count_spans(connection, trace.trace_id) == 7
        assert repository.count_events(connection, trace.trace_id) == len(timeline.events)
        with pytest.raises(TraceAlreadyCompletedError):
            repository.allocate_sequence(connection, trace.trace_id)


def test_separate_traces_have_independent_sequences(initialized_database: DatabaseManager) -> None:
    first = _run_task(initialized_database, task_id="echo-task-001")
    second = _run_task(initialized_database, task_id="echo-task-002")
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        first_events = repository.get_timeline(
            connection,
            repository.get_trace_by_run_id(connection, first.run_id).trace_id,
        ).events
        second_events = repository.get_timeline(
            connection,
            repository.get_trace_by_run_id(connection, second.run_id).trace_id,
        ).events

    assert first_events[0].sequence_number == 1
    assert second_events[0].sequence_number == 1


def test_repository_rejects_child_under_completed_parent(
    initialized_database: DatabaseManager,
) -> None:
    summary = _run_task(initialized_database)
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        trace = repository.get_trace_by_run_id(connection, summary.run_id)
        root_span_id = trace.root_span_id
        assert root_span_id is not None
        with pytest.raises(TraceAlreadyCompletedError):
            repository.create_span(
                connection,
                TraceSpan(
                    span_id="span-deadbeefdeadbeef",
                    trace_id=trace.trace_id,
                    parent_span_id=root_span_id,
                    name="late_child",
                    component="runtime",
                    operation="late",
                    status=SpanStatus.RUNNING,
                    sequence_number=999,
                    started_at=utc_now(),
                    attributes={},
                    created_at=utc_now(),
                ),
            )
        with pytest.raises(SpanAlreadyCompletedError):
            repository.complete_span(
                connection,
                span_id=root_span_id,
                completed_at=utc_now(),
                duration_ms=0,
            )


def test_repository_rollback_prevents_partial_trace(
    initialized_database: DatabaseManager,
) -> None:
    run_id = "run-20260101t000000z-rollback"
    task = _task_model("rollback-task")
    _insert_run_without_trace(initialized_database, task, run_id)

    with pytest.raises(RuntimeError):
        with initialized_database.connection() as connection:
            TraceRecorder().start_trace(
                connection,
                run_id=run_id,
                task_id=task.task_id,
                agent_id=task.agent_id,
            )
            raise RuntimeError("force rollback after trace writes")

    with initialized_database.connection() as connection:
        with pytest.raises(TraceNotFoundError):
            TraceRepository().get_trace_by_run_id(connection, run_id)


def test_corrupt_persisted_trace_json_produces_clear_error(
    initialized_database: DatabaseManager,
) -> None:
    summary = _run_task(initialized_database)
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        trace = repository.get_trace_by_run_id(connection, summary.run_id)
        connection.execute(
            """
            UPDATE trace_spans
            SET attributes_json = ?
            WHERE span_id = (
                SELECT span_id FROM trace_spans WHERE trace_id = ? LIMIT 1
            )
            """,
            ("not-json", trace.trace_id),
        )

    with initialized_database.connection() as connection:
        with pytest.raises(TraceSerializationError):
            repository.get_timeline(connection, trace.trace_id)


def test_context_manager_completes_and_fails_spans(initialized_database: DatabaseManager) -> None:
    trace = _start_active_trace(initialized_database, task_id="context-ok")
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        root_span_id = trace.root_span_id
        assert root_span_id is not None
        with TraceRecorder().span(
            connection=connection,
            trace_id=trace.trace_id,
            parent_span_id=root_span_id,
            name="context_success",
            component="runtime",
            operation="test.success",
        ) as span:
            span_id = span.span_id
        completed = repository.get_span(connection, span_id)

    assert completed.status is SpanStatus.COMPLETED
    assert completed.duration_ms is not None


def test_context_manager_failure_records_safe_error(initialized_database: DatabaseManager) -> None:
    trace = _start_active_trace(initialized_database, task_id="context-fail")
    repository = TraceRepository()
    span_id = ""

    with initialized_database.connection() as connection:
        root_span_id = trace.root_span_id
        assert root_span_id is not None
        with pytest.raises(RuntimeError):
            with TraceRecorder().span(
                connection=connection,
                trace_id=trace.trace_id,
                parent_span_id=root_span_id,
                name="context_failure",
                component="runtime",
                operation="test.failure",
            ) as span:
                span_id = span.span_id
                raise RuntimeError("api_key=super-secret")
        failed = repository.get_span(connection, span_id)
        timeline = repository.get_timeline(connection, trace.trace_id)

    assert failed.status is SpanStatus.FAILED
    assert "super-secret" not in (failed.error or "")
    assert all("super-secret" not in str(event.attributes) for event in timeline.events)


def test_run_manager_evaluation_mismatch_keeps_trace_completed(
    initialized_database: DatabaseManager,
) -> None:
    payload = valid_task_payload("mismatch-task")
    payload["expected_output"] = {"message": "wrong"}
    manager = RunManager(
        database=initialized_database,
        registry=_registry_with(DeterministicEchoAgent()),
    )

    summary = manager.run_task(_task_model_from_payload(payload))

    with initialized_database.connection() as connection:
        timeline = TraceRepository().get_timeline(
            connection,
            TraceRepository().get_trace_by_run_id(connection, summary.run_id).trace_id,
        )
    assert summary.run_status is RunStatus.COMPLETED
    assert summary.evaluation_status is EvaluationStatus.FAIL
    assert timeline.trace.status is TraceStatus.COMPLETED
    evaluation_events = [
        event
        for event in timeline.events
        if event.event_type is TraceEventType.EVALUATION_COMPLETED
    ]
    assert evaluation_events[-1].attributes["evaluation_status"] == "FAIL"


def test_run_manager_unknown_agent_creates_failed_trace(
    initialized_database: DatabaseManager,
) -> None:
    payload = valid_task_payload("unknown-agent-task")
    payload["agent_id"] = "missing-agent"
    manager = RunManager(database=initialized_database, registry=_registry_with())

    summary = manager.run_task(_task_model_from_payload(payload))

    with initialized_database.connection() as connection:
        timeline = TraceRepository().get_timeline(
            connection,
            TraceRepository().get_trace_by_run_id(connection, summary.run_id).trace_id,
        )
    assert summary.run_status is RunStatus.FAILED
    assert timeline.trace.status is TraceStatus.FAILED
    assert any(
        span.name == "agent_lookup" and span.status is SpanStatus.FAILED
        for span in timeline.spans
    )


def test_trace_export_payload_is_sanitized(initialized_database: DatabaseManager) -> None:
    summary = _run_task(initialized_database)
    repository = TraceRepository()

    with initialized_database.connection() as connection:
        timeline = repository.get_timeline(
            connection,
            repository.get_trace_by_run_id(connection, summary.run_id).trace_id,
        )
    payload = TraceExporter().build_payload(timeline)
    encoded = str(payload)

    assert payload["export_schema_version"] == "1.0"
    assert "/Users/example" not in encoded
    assert "super-secret" not in encoded


def test_no_delete_operation_is_exposed() -> None:
    assert not hasattr(TraceRepository(), "delete_trace")


def _run_task(database: DatabaseManager, task_id: str = "echo-task-001") -> RunSummary:
    manager = RunManager(
        database=database,
        registry=_registry_with(DeterministicEchoAgent()),
    )
    return manager.run_task(_task_model(task_id))


def _task_model(task_id: str = "echo-task-001") -> AgentTask:
    return _task_model_from_payload(valid_task_payload(task_id))


def _task_model_from_payload(payload: dict[str, object]) -> AgentTask:
    return AgentTask.model_validate(payload)


def _registry_with(*agents: BaseAgentAdapter) -> AgentRegistry:
    registry = AgentRegistry()
    for agent in agents:
        registry.register(agent)
    return registry


def _insert_run_without_trace(database: DatabaseManager, task: AgentTask, run_id: str) -> None:
    created_at = utc_now()
    record = RunRecord(
        run_id=run_id,
        task_id=task.task_id,
        agent_id=task.agent_id,
        status=RunStatus.CREATED,
        created_at=created_at,
    )
    with database.connection() as connection:
        TaskRepository().insert_or_reuse(connection, task)
        RunRepository().create_run(connection, record)


def _start_active_trace(database: DatabaseManager, task_id: str) -> TraceRecord:
    task = _task_model(task_id)
    run_id = f"run-20260101t000000z-{task_id.replace('-', '')[:8]}"
    _insert_run_without_trace(database, task, run_id)
    with database.connection() as connection:
        return TraceRecorder().start_trace(
            connection,
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
        )
