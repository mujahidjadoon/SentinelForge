"""Phase 8 controlled multi-agent orchestration unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from sentinelforge.approvals.service import ApprovalService
from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    OrchestrationIllegalStateTransitionError,
    OrchestrationIntegrityError,
    WorkflowInvalidError,
)
from sentinelforge.models.enums import (
    AgentTaskStatus,
    AuditEventType,
    OrchestrationFailureCategory,
    OrchestrationOutcome,
    OrchestrationRunStatus,
)
from sentinelforge.orchestrations.analyzer import analyze_workflow
from sentinelforge.orchestrations.loader import OrchestrationLoader
from sentinelforge.orchestrations.runtime import (
    _agent_output_budget_measurements,
    _output_budget_exceeded,
)
from sentinelforge.orchestrations.service import OrchestrationRunResult, OrchestrationService
from sentinelforge.orchestrations.state_machine import transition_run_status
from sentinelforge.services.application import build_approval_service, build_orchestration_service
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.orchestration_repository import OrchestrationRepository
from sentinelforge.tracing.recorder import TraceRecorder
from tests.conftest import clear_sentinelforge_env, write_config


@pytest.fixture()
def phase8_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SentinelForgeSettings:
    """Create a temp project with local Phase 8 profiles and workflows."""
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_profiles(tmp_path)
    _write_success_workflow(tmp_path)
    monkeypatch.chdir(tmp_path)
    return load_settings(tmp_path)


def test_loader_analyzer_and_state_machine_validate_workflow(
    phase8_settings: SentinelForgeSettings,
) -> None:
    loader = OrchestrationLoader(phase8_settings)

    loaded = loader.load_workflow_id("phase8-success")
    analysis = analyze_workflow("phase8-success", phase8_settings)

    assert loaded.workflow.workflow_id == "phase8-success"
    assert loaded.content_hash.startswith("sha256:")
    assert set(loaded.profiles) == {"researcher", "reviewer", "summarizer"}
    assert analysis.passed is True
    assert analysis.findings == []

    with pytest.raises(OrchestrationIllegalStateTransitionError):
        transition_run_status(OrchestrationRunStatus.CREATED, OrchestrationRunStatus.COMPLETED)


def test_loader_rejects_cycles(phase8_settings: SentinelForgeSettings) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-cycle",
        tasks=[
            _workflow_task("first", "researcher"),
            _workflow_task("second", "reviewer"),
        ],
        edges=[
            _edge("first-to-second", "first", "second"),
            _edge("second-to-first", "second", "first"),
        ],
    )

    with pytest.raises(WorkflowInvalidError):
        OrchestrationLoader(phase8_settings).load_workflow_id("phase8-cycle")


def test_service_completes_and_persists_sequential_workflow(
    phase8_settings: SentinelForgeSettings,
) -> None:
    database = _initialized_database(phase8_settings)
    service = OrchestrationService(settings=phase8_settings, database=database)

    created = service.create_run(
        workflow_id="phase8-success",
        user_task="Prepare a bounded local review.",
        requested_by="pytest",
    )
    completed = service.run(created.run.orchestration_run_id)

    assert created.run.status is OrchestrationRunStatus.READY
    assert completed.run.status is OrchestrationRunStatus.COMPLETED
    assert completed.run.outcome is OrchestrationOutcome.SUCCESS
    assert {task.status for task in completed.tasks} == {AgentTaskStatus.SUCCEEDED}
    assert completed.result is not None
    assert completed.result.result_fingerprint.startswith("sha256:")

    with database.connection() as connection:
        repository = OrchestrationRepository()
        messages = repository.list_messages(connection, completed.run.orchestration_run_id)
        events = repository.list_events(connection, completed.run.orchestration_run_id)
        result = repository.get_result(connection, completed.run.orchestration_run_id)

    assert len(messages) == 3
    assert result.outcome is OrchestrationOutcome.SUCCESS
    assert {event.event_type for event in events} >= {
        "orchestration.created",
        "orchestration.completed",
        "orchestration.result_created",
    }


def test_service_retries_bounded_task_then_succeeds(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-retry",
        tasks=[
            _workflow_task(
                "implement",
                "implementer",
                behavior="retry_then_success",
                maximum_attempts=2,
            )
        ],
    )
    service = OrchestrationService(
        settings=phase8_settings,
        database=_initialized_database(phase8_settings),
    )

    created = service.create_run(
        workflow_id="phase8-retry",
        user_task="Retry once and finish.",
        requested_by="pytest",
    )
    completed = service.run(created.run.orchestration_run_id)

    assert completed.run.status is OrchestrationRunStatus.COMPLETED
    assert completed.run.total_attempts == 2
    assert completed.tasks[0].attempt_number == 2
    assert completed.tasks[0].status is AgentTaskStatus.SUCCEEDED


def test_service_fails_closed_when_task_requests_unallowed_tool(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-tool-denied",
        tasks=[
            _workflow_task(
                "implement",
                "implementer",
                behavior="tool_denied",
                output_keys=("summary",),
                maximum_tool_calls=1,
            )
        ],
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-tool-denied",
        user_task="Attempt an undeclared tool.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    assert failed.run.status is OrchestrationRunStatus.FAILED
    assert failed.run.outcome is OrchestrationOutcome.FAILURE
    assert failed.tasks[0].error_code == "tool_denied"
    assert failed.run.total_tool_calls == 0


def test_service_rejects_missing_required_output_keys(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-output-invalid",
        tasks=[
            _workflow_task(
                "review",
                "reviewer",
                output_keys=("missing_required_key",),
            )
        ],
    )
    service = OrchestrationService(
        settings=phase8_settings,
        database=_initialized_database(phase8_settings),
    )

    created = service.create_run(
        workflow_id="phase8-output-invalid",
        user_task="Return an incomplete structured result.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    assert failed.run.status is OrchestrationRunStatus.FAILED
    assert failed.tasks[0].error_code == "output_validation_failure"


def test_service_routes_tool_task_through_gateway(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-tool-success",
        tasks=[
            _workflow_task(
                "calculate",
                "implementer",
                behavior="tool_calculator",
                allowed_tools=("calculator.execute",),
                maximum_tool_calls=1,
            )
        ],
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-tool-success",
        user_task="Calculate the deterministic fixture.",
        requested_by="pytest",
    )
    completed = service.run(created.run.orchestration_run_id)

    assert completed.run.status is OrchestrationRunStatus.COMPLETED
    assert completed.run.total_tool_calls == 1
    assert completed.tasks[0].metadata["child_run_id"]
    assert completed.tasks[0].metadata["evidence_references"]


def test_approval_block_and_controlled_resume_complete_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_approval_policy(tmp_path)
    _write_profiles(tmp_path)
    _write_workflow(
        tmp_path,
        workflow_id="phase8-approval",
        tasks=[
            _workflow_task(
                "read",
                "researcher",
                behavior="tool_approval_required",
                allowed_tools=("file.read",),
                maximum_tool_calls=1,
            )
        ],
    )
    document = tmp_path / "sandbox" / "phase5-approval-files" / "review-required.txt"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("Phase 8 approval fixture\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    settings = load_settings(tmp_path)
    service = build_orchestration_service(settings)

    created = service.create_run(
        workflow_id="phase8-approval",
        user_task="Read a sandbox file only after approval.",
        requested_by="pytest",
    )
    blocked = service.run(created.run.orchestration_run_id)
    approval_id = blocked.tasks[0].waiting_approval_request_id

    assert blocked.run.status is OrchestrationRunStatus.BLOCKED
    assert blocked.run.outcome is OrchestrationOutcome.BLOCKED
    assert blocked.tasks[0].status is AgentTaskStatus.WAITING_FOR_APPROVAL
    assert approval_id is not None

    approval_service = build_approval_service(
        settings,
        TraceRecorder.from_settings(settings.tracing),
    )
    assert isinstance(approval_service, ApprovalService)
    with service.database.connection() as connection:
        approval_service.approve_request(
            connection,
            approval_id,
            reviewer_id="mujahid",
            reason="Approved deterministic orchestration test.",
        )

    resumed = service.resume(blocked.run.orchestration_run_id, operator_id="mujahid")

    assert resumed.run.status is OrchestrationRunStatus.COMPLETED
    assert resumed.tasks[0].status is AgentTaskStatus.SUCCEEDED


def test_cancel_marks_pending_tasks_canceled(phase8_settings: SentinelForgeSettings) -> None:
    service = OrchestrationService(
        settings=phase8_settings,
        database=_initialized_database(phase8_settings),
    )
    created = service.create_run(
        workflow_id="phase8-success",
        user_task="Cancel before execution.",
        requested_by="pytest",
    )

    canceled = service.cancel(created.run.orchestration_run_id, reason="No longer needed.")

    assert canceled.run.status is OrchestrationRunStatus.CANCELED
    assert {task.status for task in canceled.tasks} == {AgentTaskStatus.CANCELED}


def test_total_tool_budget_precheck_blocks_second_child_run(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-total-tool-budget",
        tasks=[
            _workflow_task(
                "first-tool",
                "implementer",
                behavior="tool_calculator",
                allowed_tools=("calculator.execute",),
                maximum_tool_calls=1,
            ),
            _workflow_task(
                "second-tool",
                "implementer",
                behavior="tool_calculator",
                allowed_tools=("calculator.execute",),
                maximum_tool_calls=1,
            ),
        ],
        edges=[_edge("first-to-second", "first-tool", "second-tool")],
        maximum_total_tool_calls=1,
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-total-tool-budget",
        user_task="Allow one deterministic calculator call only.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    tasks = _tasks_by_workflow_id(failed)
    counts = _execution_artifact_counts(service.database)
    assert tasks["first-tool"].status is AgentTaskStatus.SUCCEEDED
    assert tasks["second-tool"].status is AgentTaskStatus.FAILED
    assert failed.run.total_tool_calls == 1
    assert counts["child_runs"] == 1
    assert counts["tool_calls"] == 1
    assert counts["evidence_records"] == 1
    assert counts["approval_requests"] == 0
    _assert_budget_failure(service.database, failed, expected_failed_task_id="second-tool")

    with pytest.raises(OrchestrationIntegrityError):
        service.run(created.run.orchestration_run_id)
    assert _execution_artifact_counts(service.database) == counts


def test_per_task_tool_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-per-task-tool-budget",
        tasks=[
            _workflow_task(
                "blocked-tool",
                "implementer",
                behavior="tool_calculator",
                allowed_tools=("calculator.execute",),
                maximum_tool_calls=0,
            )
        ],
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-per-task-tool-budget",
        user_task="Attempt a calculator call with no task budget.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    assert _execution_artifact_counts(service.database) == {
        "child_runs": 0,
        "tool_calls": 0,
        "evidence_records": 0,
        "approval_requests": 0,
    }
    _assert_budget_failure(service.database, failed, expected_failed_task_id="blocked-tool")


def test_message_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-message-budget",
        tasks=[_workflow_task("talk", "researcher")],
        maximum_total_messages=0,
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-message-budget",
        user_task="Produce a result message with no message budget.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    assert failed.run.total_messages == 0
    assert failed.run.total_attempts == 0
    _assert_budget_failure(service.database, failed, expected_failed_task_id="talk")


def test_attempt_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-attempt-budget",
        tasks=[
            _workflow_task("first", "researcher"),
            _workflow_task("second", "reviewer"),
        ],
        edges=[_edge("first-to-second", "first", "second")],
        maximum_total_attempts=1,
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-attempt-budget",
        user_task="Permit only one task attempt.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    tasks = _tasks_by_workflow_id(failed)
    assert tasks["first"].status is AgentTaskStatus.SUCCEEDED
    assert tasks["second"].status is AgentTaskStatus.FAILED
    assert failed.run.total_attempts == 1
    _assert_budget_failure(service.database, failed, expected_failed_task_id="second")


def test_scheduler_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_application_overrides(
        phase8_settings.project_root,
        maximum_scheduler_steps=1,
    )
    settings = load_settings(phase8_settings.project_root)
    _write_workflow(
        settings.project_root,
        workflow_id="phase8-scheduler-budget",
        tasks=[
            _workflow_task("first", "researcher"),
            _workflow_task("second", "reviewer"),
        ],
        edges=[_edge("first-to-second", "first", "second")],
    )
    service = build_orchestration_service(settings)

    created = service.create_run(
        workflow_id="phase8-scheduler-budget",
        user_task="Run more scheduler steps than allowed.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    tasks = _tasks_by_workflow_id(failed)
    assert tasks["first"].status is AgentTaskStatus.SUCCEEDED
    assert tasks["second"].status is AgentTaskStatus.FAILED
    _assert_budget_failure(service.database, failed, expected_failed_task_id="second")


def test_duration_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-duration-budget",
        tasks=[_workflow_task("slow", "researcher")],
        maximum_duration_ms=1_000,
    )
    service = build_orchestration_service(phase8_settings)
    created = service.create_run(
        workflow_id="phase8-duration-budget",
        user_task="Use an already expired orchestration duration budget.",
        requested_by="pytest",
    )
    old_started_at = datetime.now(UTC) - timedelta(seconds=2)
    repository = OrchestrationRepository()
    with service.database.connection() as connection:
        stored = repository.get_run(connection, created.run.orchestration_run_id)
        repository.update_run(
            connection,
            stored.model_copy(update={"started_at": old_started_at}),
        )

    failed = service.run(created.run.orchestration_run_id)

    assert failed.run.duration_ms is not None
    assert failed.run.duration_ms >= 1_000
    _assert_budget_failure(service.database, failed, expected_failed_task_id="slow")


def test_context_input_budget_finalizes_terminal(
    phase8_settings: SentinelForgeSettings,
) -> None:
    _write_application_overrides(
        phase8_settings.project_root,
        maximum_input_characters=1_000,
    )
    settings = load_settings(phase8_settings.project_root)
    _write_workflow(
        settings.project_root,
        workflow_id="phase8-context-budget",
        tasks=[_workflow_task("bounded-context", "researcher")],
    )
    service = build_orchestration_service(settings)

    created = service.create_run(
        workflow_id="phase8-context-budget",
        user_task="review " * 300,
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    assert failed.run.total_attempts == 0
    _assert_budget_failure(
        service.database,
        failed,
        expected_failed_task_id="bounded-context",
    )


def test_output_budget_finalizes_terminal_without_leaking_full_output(
    phase8_settings: SentinelForgeSettings,
) -> None:
    rejected_output = "Z" * 5_000
    _write_profile(
        phase8_settings.project_root,
        "researcher",
        "RESEARCHER",
        maximum_output_characters=500,
    )
    _write_workflow(
        phase8_settings.project_root,
        workflow_id="phase8-output-budget",
        tasks=[
            _workflow_task(
                "oversized-output",
                "researcher",
                behavior="metadata_output",
                metadata={
                    "output_data": {
                        "summary": "bounded summary",
                        "nested": {"items": ["small", {"blob": rejected_output}]},
                    },
                    "summary": "bounded summary",
                    "messages": ["bounded message"],
                },
            )
        ],
    )
    service = build_orchestration_service(phase8_settings)

    created = service.create_run(
        workflow_id="phase8-output-budget",
        user_task="Reject oversized structured output safely.",
        requested_by="pytest",
    )
    failed = service.run(created.run.orchestration_run_id)

    _assert_budget_failure(
        service.database,
        failed,
        expected_failed_task_id="oversized-output",
    )
    combined = _budget_failure_text(service.database, failed)
    assert "Agent output exceeded configured character budget." in combined
    assert rejected_output not in combined


def test_output_budget_boundary_measurements_are_deterministic() -> None:
    summary = "ok"
    output_data = {
        "summary": "ok",
        "nested": {"items": ["alpha", {"unicode": "check \u2713"}]},
    }
    messages = ["done"]
    warnings: list[str] = []
    limitations: list[str] = []
    measurements = _agent_output_budget_measurements(
        summary=summary,
        output_data=output_data,
        messages=messages,
        warnings=warnings,
        limitations=limitations,
    )
    payload_limit = measurements["result_payload"]

    assert (
        _output_budget_exceeded(
            limit=payload_limit - 1,
            summary=summary,
            output_data=output_data,
            messages=messages,
            warnings=warnings,
            limitations=limitations,
        )
        == ("result_payload", payload_limit, payload_limit - 1)
    )
    assert (
        _output_budget_exceeded(
            limit=payload_limit,
            summary=summary,
            output_data=output_data,
            messages=messages,
            warnings=warnings,
            limitations=limitations,
        )
        is None
    )
    assert (
        _output_budget_exceeded(
            limit=payload_limit + 1,
            summary=summary,
            output_data=output_data,
            messages=messages,
            warnings=warnings,
            limitations=limitations,
        )
        is None
    )
    very_large = _output_budget_exceeded(
        limit=1_000,
        summary="ok",
        output_data={"summary": "ok", "nested": {"blob": "x" * 20_000}},
        messages=["done"],
        warnings=[],
        limitations=[],
    )
    assert very_large is not None
    assert very_large[0] == "output_data"


def _write_application_overrides(project_root: Path, **orchestration: Any) -> None:
    path = project_root / "configs" / "application.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config.setdefault("orchestration", {}).update(orchestration)
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")


def _tasks_by_workflow_id(
    result: OrchestrationRunResult,
) -> dict[str, Any]:
    return {task.workflow_task_id: task for task in result.tasks}


def _assert_budget_failure(
    database: DatabaseManager,
    result: OrchestrationRunResult,
    *,
    expected_failed_task_id: str,
) -> None:
    assert result.run.status is OrchestrationRunStatus.FAILED
    assert result.run.outcome is OrchestrationOutcome.FAILURE
    assert result.run.completed_at is not None
    assert result.run.duration_ms is not None
    assert result.run.metadata["failure_category"] == (
        OrchestrationFailureCategory.BUDGET_EXCEEDED.value
    )
    assert result.result is not None
    assert result.result.outcome is OrchestrationOutcome.FAILURE
    assert all(task.status is not AgentTaskStatus.RUNNING for task in result.tasks)
    failed_task = _tasks_by_workflow_id(result)[expected_failed_task_id]
    assert failed_task.status is AgentTaskStatus.FAILED
    assert failed_task.completed_at is not None
    assert failed_task.duration_ms is not None
    assert failed_task.error_code == "budget_exceeded"

    with database.connection() as connection:
        repository = OrchestrationRepository()
        events = repository.list_events(connection, result.run.orchestration_run_id)
        audit_rows = connection.execute(
            """
            SELECT event_type FROM audit_events
            WHERE event_type = ?
            """,
            (AuditEventType.ORCHESTRATION_BUDGET_EXCEEDED.value,),
        ).fetchall()
    assert "orchestration.budget_exceeded" in {event.event_type for event in events}
    assert audit_rows


def _execution_artifact_counts(database: DatabaseManager) -> dict[str, int]:
    with database.connection() as connection:
        child_runs = connection.execute(
            "SELECT COUNT(*) AS count FROM agent_runs WHERE task_id LIKE 'orchtool-%'"
        ).fetchone()
        tool_calls = connection.execute(
            "SELECT COUNT(*) AS count FROM tool_calls"
        ).fetchone()
        evidence = connection.execute(
            "SELECT COUNT(*) AS count FROM evidence_records"
        ).fetchone()
        approvals = connection.execute(
            "SELECT COUNT(*) AS count FROM approval_requests"
        ).fetchone()
    return {
        "child_runs": int(child_runs["count"]),
        "tool_calls": int(tool_calls["count"]),
        "evidence_records": int(evidence["count"]),
        "approval_requests": int(approvals["count"]),
    }


def _budget_failure_text(database: DatabaseManager, result: OrchestrationRunResult) -> str:
    parts = [str(result.run.metadata)]
    if result.result is not None:
        parts.append(result.result.summary)
    parts.extend(str(task.error_message) for task in result.tasks if task.error_message)
    with database.connection() as connection:
        rows = connection.execute(
            """
            SELECT message, details_json FROM audit_events
            WHERE event_type IN (?, ?)
            ORDER BY id
            """,
            (
                AuditEventType.ORCHESTRATION_BUDGET_EXCEEDED.value,
                AuditEventType.ORCHESTRATION_FAILED.value,
            ),
        ).fetchall()
    for row in rows:
        parts.append(str(row["message"]))
        parts.append(str(row["details_json"]))
    return "\n".join(parts)


def _initialized_database(settings: SentinelForgeSettings) -> DatabaseManager:
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    return database


def _write_profiles(project_root: Path) -> None:
    _write_profile(project_root, "researcher", "RESEARCHER", allowed_tools=("file.read",))
    _write_profile(
        project_root,
        "implementer",
        "IMPLEMENTER",
        allowed_tools=("calculator.execute",),
    )
    _write_profile(project_root, "reviewer", "REVIEWER")
    _write_profile(project_root, "summarizer", "SUMMARIZER")


def _write_profile(
    project_root: Path,
    profile_id: str,
    role: str,
    *,
    allowed_tools: tuple[str, ...] = (),
    maximum_output_characters: int = 8_000,
) -> None:
    path = project_root / "configs" / "agents" / f"{profile_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "agent_profile_id": profile_id,
                "name": f"{role.title()} Agent",
                "version": "1.0.0",
                "role": role,
                "description": "Unit-test orchestration profile.",
                "status": "ACTIVE",
                "system_instructions": "Produce bounded deterministic output.",
                "allowed_capabilities": ["analysis"],
                "allowed_tool_names": list(allowed_tools),
                "denied_tool_names": [],
                "maximum_tool_calls": len(allowed_tools),
                "maximum_attempts": 2,
                "maximum_input_characters": 20_000,
                "maximum_output_characters": maximum_output_characters,
                "maximum_context_items": 20,
                "maximum_duration_ms": 300_000,
                "requires_evidence": role == "REVIEWER",
                "requires_output_validation": True,
                "created_at": "2026-07-23T00:00:00Z",
                "metadata": {"phase": 8},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _write_success_workflow(project_root: Path) -> None:
    _write_workflow(
        project_root,
        workflow_id="phase8-success",
        tasks=[
            _workflow_task("research", "researcher"),
            _workflow_task("review", "reviewer"),
            _workflow_task("summarize", "summarizer"),
        ],
        edges=[
            _edge("research-to-review", "research", "review"),
            _edge("review-to-summarize", "review", "summarize"),
        ],
    )


def _write_workflow(
    project_root: Path,
    *,
    workflow_id: str,
    tasks: list[dict[str, Any]],
    edges: list[dict[str, Any]] | None = None,
    maximum_total_tool_calls: int = 10,
    maximum_total_attempts: int = 10,
    maximum_total_messages: int = 20,
    maximum_duration_ms: int = 600_000,
) -> None:
    path = project_root / "configs" / "workflows" / f"{workflow_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "workflow_id": workflow_id,
                "name": workflow_id.replace("-", " ").title(),
                "version": "1.0.0",
                "description": "Unit-test controlled workflow.",
                "status": "ACTIVE",
                "entry_task_id": tasks[0]["task_id"],
                "tasks": tasks,
                "edges": edges or [],
                "maximum_total_tasks": len(tasks),
                "maximum_total_tool_calls": maximum_total_tool_calls,
                "maximum_total_attempts": maximum_total_attempts,
                "maximum_total_messages": maximum_total_messages,
                "maximum_duration_ms": maximum_duration_ms,
                "failure_policy": "FAIL_WORKFLOW",
                "created_at": "2026-07-23T00:00:00Z",
                "metadata": {"phase": 8},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _workflow_task(
    task_id: str,
    profile_id: str,
    *,
    behavior: str = "success",
    allowed_tools: tuple[str, ...] = (),
    output_keys: tuple[str, ...] = ("summary",),
    maximum_attempts: int = 1,
    maximum_tool_calls: int = 0,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    task_metadata = {"behavior": behavior}
    if metadata:
        task_metadata.update(metadata)
    return {
        "task_id": task_id,
        "name": task_id.replace("-", " ").title(),
        "description": "Unit-test workflow task.",
        "agent_profile_id": profile_id,
        "required": True,
        "instructions": "Produce deterministic structured output.",
        "input_bindings": {},
        "output_contract": {"required_keys": list(output_keys)},
        "allowed_tool_names": list(allowed_tools),
        "maximum_attempts": maximum_attempts,
        "maximum_tool_calls": maximum_tool_calls,
        "failure_policy": "FAIL_WORKFLOW",
        "metadata": task_metadata,
    }


def _edge(edge_id: str, source: str, target: str) -> dict[str, Any]:
    return {
        "edge_id": edge_id,
        "source_task_id": source,
        "target_task_id": target,
        "edge_type": "REQUIRES_SUCCESS",
        "required_output_keys": ["summary"],
        "metadata": {},
    }


def _write_approval_policy(project_root: Path) -> None:
    policy = {
        "policy_set": {
            "policy_set_id": "phase8-approval-policy",
            "name": "Phase 8 Approval Policy",
            "version": "8.0.0-test",
            "description": "Require approval for orchestration sandbox reads.",
            "default_effect": "DENY",
            "created_at": "2026-07-23T00:00:00Z",
            "metadata": {"suite": "pytest"},
            "rules": [
                {
                    "rule_id": "require-approval-sandbox-read-agent",
                    "name": "Require approval for sandbox reads",
                    "description": "Sandbox reads require local approval.",
                    "enabled": True,
                    "priority": 200,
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
                    "reason": "Sandbox reads require human approval.",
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
