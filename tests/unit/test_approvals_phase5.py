"""Phase 5 human approval gate unit tests."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from sentinelforge.approvals.fingerprint import (
    ApprovalFingerprintInput,
    compute_approval_fingerprint,
)
from sentinelforge.approvals.models import (
    ApprovalDecision,
    ApprovalExecutionRecord,
    ApprovalRequest,
    ApprovalResumeRequest,
)
from sentinelforge.approvals.resume import ApprovalResumeCoordinator
from sentinelforge.approvals.service import ApprovalService
from sentinelforge.approvals.state_machine import transition_approval_status
from sentinelforge.config.loader import load_settings
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    ApprovalAlreadyConsumedError,
    ApprovalInvalidStateError,
    ApprovalReplayError,
)
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AgentExecutionStatus,
    ApprovalDecisionType,
    ApprovalExecutionStatus,
    ApprovalStatus,
    RunStatus,
    ToolExecutionStatus,
    ToolRiskLevel,
)
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.services.application import build_run_manager, build_tool_gateway
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.approval_repository import ApprovalRepository
from sentinelforge.storage.repositories.evidence_repository import EvidenceRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.tracing.recorder import TraceRecorder
from tests.conftest import clear_sentinelforge_env, write_config


def test_approval_models_validate_strict_lifecycle_and_identity() -> None:
    request = _approval_request()
    now = utc_now()

    assert request.status is ApprovalStatus.PENDING
    with pytest.raises(ValidationError):
        ApprovalRequest(**{**request.model_dump(), "unexpected": True})
    with pytest.raises(ValidationError):
        ApprovalRequest(
            **{
                **request.model_dump(),
                "status": ApprovalStatus.APPROVED,
                "decided_at": None,
            }
        )
    with pytest.raises(ValidationError):
        ApprovalRequest(
            **{
                **request.model_dump(),
                "status": ApprovalStatus.CONSUMED,
                "decided_at": now,
                "consumed_at": None,
            }
        )
    with pytest.raises(ValidationError):
        ApprovalDecision(
            approval_decision_id="approvaldecision-20260101t000000z-abcdef12",
            approval_request_id=request.approval_request_id,
            decision=ApprovalDecisionType.REJECT,
            reviewer_id="bad identity",
            reason=None,
            request_fingerprint=request.request_fingerprint,
            decided_at=now,
        )
    with pytest.raises(ValidationError):
        ApprovalExecutionRecord(
            approval_execution_id="approvalexec-20260101t000000z-abcdef12",
            approval_request_id=request.approval_request_id,
            approval_decision_id="approvaldecision-20260101t000000z-abcdef12",
            original_run_id=request.original_run_id,
            original_tool_call_id=request.original_tool_call_id,
            status=ApprovalExecutionStatus.SUCCEEDED,
            started_at=now,
            completed_at=now,
            duration_ms=-1,
            created_at=now,
        )


def test_approval_fingerprint_is_canonical_and_scope_bound() -> None:
    baseline = ApprovalFingerprintInput(
        agent_id="deterministic-tool-agent",
        tool_name="file.read",
        tool_version="1.0.0",
        normalized_arguments={"max_bytes": 64, "path": "sandbox/review.txt"},
        original_tool_call_id="toolcall-20260101t000000z-abcdef12",
        policy_decision_id="policydecision-20260101t000000z-abcdef12",
        risk_level=ToolRiskLevel.MEDIUM,
        resolved_relative_path="sandbox/review.txt",
    )
    reordered = ApprovalFingerprintInput(
        agent_id="deterministic-tool-agent",
        tool_name="file.read",
        tool_version="1.0.0",
        normalized_arguments={"path": "sandbox/review.txt", "max_bytes": 64},
        original_tool_call_id="toolcall-20260101t000000z-abcdef12",
        policy_decision_id="policydecision-20260101t000000z-abcdef12",
        risk_level=ToolRiskLevel.MEDIUM,
        resolved_relative_path="sandbox/review.txt",
    )
    changed_tool = ApprovalFingerprintInput(
        **{**baseline.__dict__, "tool_name": "local_document.search"}
    )
    changed_arguments = ApprovalFingerprintInput(
        **{**baseline.__dict__, "normalized_arguments": {"path": "sandbox/other.txt"}}
    )

    assert compute_approval_fingerprint(baseline) == compute_approval_fingerprint(reordered)
    assert compute_approval_fingerprint(changed_tool) != compute_approval_fingerprint(baseline)
    assert compute_approval_fingerprint(changed_arguments) != compute_approval_fingerprint(
        baseline
    )
    with pytest.raises(ValueError):
        compute_approval_fingerprint(
            ApprovalFingerprintInput(
                **{**baseline.__dict__, "normalized_arguments": {"bad": object()}}
            )
        )


def test_approval_state_machine_rejects_invalid_transitions() -> None:
    assert (
        transition_approval_status(ApprovalStatus.PENDING, ApprovalStatus.APPROVED)
        is ApprovalStatus.APPROVED
    )
    assert (
        transition_approval_status(ApprovalStatus.APPROVED, ApprovalStatus.CONSUMED)
        is ApprovalStatus.CONSUMED
    )
    with pytest.raises(ApprovalInvalidStateError):
        transition_approval_status(ApprovalStatus.REJECTED, ApprovalStatus.APPROVED)


def test_approval_repository_persists_decision_execution_and_blocks_replay(
    initialized_database: DatabaseManager,
) -> None:
    repository = ApprovalRepository()
    request = _approval_request()
    now = utc_now()

    with initialized_database.connection() as connection:
        _insert_policy_shell(connection, request)
        repository.create_request(connection, request)
        loaded = repository.get_request(connection, request.approval_request_id)
        repository.approve_request(
            connection,
            request.approval_request_id,
            decided_at=now,
        )
        decision = ApprovalDecision(
            approval_decision_id="approvaldecision-20260101t000000z-abcdef12",
            approval_request_id=request.approval_request_id,
            decision=ApprovalDecisionType.APPROVE,
            reviewer_id="mujahid",
            reason="Approved for test.",
            request_fingerprint=request.request_fingerprint,
            decided_at=now,
        )
        repository.create_decision(connection, decision)
        with pytest.raises(ApprovalInvalidStateError):
            repository.create_decision(connection, decision)
        _insert_resumed_run_shell(connection)
        execution = ApprovalExecutionRecord(
            approval_execution_id="approvalexec-20260101t000000z-abcdef12",
            approval_request_id=request.approval_request_id,
            approval_decision_id=decision.approval_decision_id,
            original_run_id=request.original_run_id,
            resumed_run_id="run-20260101t000000z-bbbbbbbb",
            original_tool_call_id=request.original_tool_call_id,
            resumed_tool_call_id="toolcall-20260101t000000z-bbbbbbbb",
            resumed_trace_id="trace-20260101t000000z-bbbbbbbb",
            status=ApprovalExecutionStatus.EXECUTING,
            started_at=now,
            created_at=now,
        )
        repository.begin_execution(connection, execution)
        completed = repository.complete_execution(
            connection,
            request.approval_request_id,
            resumed_run_id="run-20260101t000000z-bbbbbbbb",
            resumed_tool_call_id="toolcall-20260101t000000z-bbbbbbbb",
            resumed_trace_id="trace-20260101t000000z-bbbbbbbb",
            current_policy_decision_id=None,
            completed_at=now,
            duration_ms=0,
        )
        with pytest.raises(ApprovalReplayError):
            repository.begin_execution(connection, execution)

    assert loaded.approval_request_id == request.approval_request_id
    assert completed.status is ApprovalExecutionStatus.SUCCEEDED


def test_gateway_creates_durable_request_and_resume_consumes_once(
    phase5_settings: SentinelForgeSettings,
) -> None:
    manager = build_run_manager(phase5_settings)
    summary = manager.run_task(_approval_tool_task())
    approval_id = _approval_id_from_summary(summary.evidence)

    assert summary.run_status is RunStatus.BLOCKED
    assert summary.execution_status is AgentExecutionStatus.FAILURE
    assert approval_id is not None

    database = manager.database
    trace_recorder = TraceRecorder.from_settings(phase5_settings.tracing)
    assert trace_recorder is not None
    approval_service = ApprovalService(
        settings=phase5_settings.approvals,
        trace_recorder=trace_recorder,
    )
    with database.connection() as connection:
        request = ApprovalRepository().get_request(connection, approval_id)
        tool_calls = ToolRepository().list_tool_calls_for_run(connection, summary.run_id, limit=10)
        evidence = EvidenceRepository().list_evidence_for_run(connection, summary.run_id, limit=10)
        approved, decision = approval_service.approve_request(
            connection,
            approval_id,
            reviewer_id="mujahid",
            reason="Approved deterministic test.",
        )

    assert request.status is ApprovalStatus.PENDING
    assert request.original_run_id == summary.run_id
    assert tool_calls[0].status is ToolExecutionStatus.BLOCKED
    assert evidence == []
    assert approved.status is ApprovalStatus.APPROVED
    assert decision.decision is ApprovalDecisionType.APPROVE

    gateway = build_tool_gateway(phase5_settings, trace_recorder)
    assert gateway is not None
    result = ApprovalResumeCoordinator(
        database=database,
        approval_service=approval_service,
        tool_gateway=gateway,
        trace_recorder=trace_recorder,
    ).resume(
        ApprovalResumeRequest(
            approval_request_id=approval_id,
            reviewer_or_operator_id="mujahid",
            requested_at=utc_now(),
        )
    )

    with database.connection() as connection:
        original = RunRepository().get_run_summary(connection, summary.run_id)
        resumed = RunRepository().get_run_summary(connection, result.resumed_run_id)
        final_request = ApprovalRepository().get_request(connection, approval_id)
        execution = ApprovalRepository().get_execution_for_request(connection, approval_id)
        resumed_evidence = EvidenceRepository().list_evidence_for_run(
            connection,
            result.resumed_run_id,
            limit=10,
        )

    assert result.execution_status is ApprovalExecutionStatus.SUCCEEDED
    assert result.approval_status is ApprovalStatus.CONSUMED
    assert result.original_run_id != result.resumed_run_id
    assert original.run_status is RunStatus.BLOCKED
    assert resumed.run_status is RunStatus.COMPLETED
    assert final_request.status is ApprovalStatus.CONSUMED
    assert execution.status is ApprovalExecutionStatus.SUCCEEDED
    assert len(resumed_evidence) == 1

    with pytest.raises(ApprovalAlreadyConsumedError):
        ApprovalResumeCoordinator(
            database=database,
            approval_service=approval_service,
            tool_gateway=gateway,
            trace_recorder=trace_recorder,
        ).resume(
            ApprovalResumeRequest(
                approval_request_id=approval_id,
                reviewer_or_operator_id="mujahid",
                requested_at=utc_now(),
            )
        )


@pytest.fixture()
def phase5_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SentinelForgeSettings:
    clear_sentinelforge_env(monkeypatch)
    write_config(tmp_path)
    _write_phase5_policy(tmp_path)
    document = tmp_path / "sandbox" / "phase5-approval-files" / "review-required.txt"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("Phase 5 approval fixture\n", encoding="utf-8")
    return load_settings(tmp_path)


def _approval_request() -> ApprovalRequest:
    now = utc_now()
    normalized_arguments = {
        "path": "sandbox/review.txt",
        "encoding": "utf-8",
        "max_bytes": 64,
    }
    fingerprint = compute_approval_fingerprint(
        ApprovalFingerprintInput(
            agent_id="deterministic-tool-agent",
            tool_name="file.read",
            tool_version="1.0.0",
            normalized_arguments=normalized_arguments,
            original_tool_call_id="toolcall-20260101t000000z-abcdef12",
            policy_decision_id="policydecision-20260101t000000z-abcdef12",
            risk_level=ToolRiskLevel.MEDIUM,
            resolved_relative_path="sandbox/review.txt",
        )
    )
    return ApprovalRequest(
        approval_request_id="approval-20260101t000000z-abcdef12",
        original_run_id="run-20260101t000000z-abcdef12",
        original_trace_id="trace-20260101t000000z-abcdef12",
        original_tool_call_id="toolcall-20260101t000000z-abcdef12",
        policy_decision_id="policydecision-20260101t000000z-abcdef12",
        agent_id="deterministic-tool-agent",
        tool_name="file.read",
        tool_version="1.0.0",
        risk_level=ToolRiskLevel.MEDIUM,
        status=ApprovalStatus.PENDING,
        request_fingerprint=fingerprint,
        action_summary="file.read sandbox/review.txt",
        sanitized_arguments=normalized_arguments,
        resource_summary={"resolved_relative_path": "sandbox/review.txt"},
        policy_set_id="test-policy",
        policy_set_version="5.0.0-test",
        policy_content_hash="sha256:" + "a" * 64,
        winning_rule_id="require-approval-sandbox-read-agent",
        reason="Sandbox reads require human approval.",
        created_at=now,
        expires_at=now + timedelta(minutes=60),
        created_by_component="tool_gateway",
        metadata={"suite": "pytest"},
    )


def _approval_tool_task() -> AgentTask:
    return AgentTask(
        task_id=f"phase5-approval-{generate_run_id().removeprefix('run-')}",
        name="Phase 5 approval file read",
        description="Trigger a deterministic approval request.",
        agent_id="deterministic-tool-agent",
        input={
            "tool_name": "file.read",
            "arguments": {
                "path": "sandbox/phase5-approval-files/review-required.txt",
                "encoding": "utf-8",
                "max_bytes": 1024,
            },
        },
        expected_output=None,
        metadata={"suite": "pytest"},
        created_at=utc_now(),
    )


def _approval_id_from_summary(evidence: dict[str, object]) -> str | None:
    tool_output = evidence.get("tool_output")
    if not isinstance(tool_output, dict):
        return None
    approval_id = tool_output.get("approval_request_id")
    return approval_id if isinstance(approval_id, str) else None


def _insert_policy_shell(connection: sqlite3.Connection, request: ApprovalRequest) -> None:
    now = utc_now().isoformat().replace("+00:00", "Z")
    connection.execute(
        """
        INSERT INTO agent_tasks (
            task_id, name, description, agent_id, input_json, expected_output_json,
            metadata_json, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "phase5-approval-task",
            "Phase 5 approval task",
            "Foreign key shell.",
            request.agent_id,
            "{}",
            None,
            "{}",
            now,
            now,
        ),
    )
    connection.execute(
        """
        INSERT INTO agent_runs (
            run_id, task_id, agent_id, status, created_at, started_at, completed_at,
            failure_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request.original_run_id,
            "phase5-approval-task",
            request.agent_id,
            "RUNNING",
            now,
            now,
            None,
            None,
        ),
    )
    connection.execute(
        """
        INSERT INTO traces (
            trace_id, run_id, task_id, agent_id, status, started_at, completed_at,
            duration_ms, root_span_id, error_summary, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request.original_trace_id,
            request.original_run_id,
            "phase5-approval-task",
            request.agent_id,
            "ACTIVE",
            now,
            None,
            None,
            None,
            None,
            now,
        ),
    )
    connection.execute(
        """
        INSERT INTO policy_decisions (
            policy_decision_id, run_id, trace_id, tool_call_id, policy_set_id,
            policy_set_version, policy_content_hash, decision, evaluation_status,
            matched_rule_ids_json, winning_rule_id, reason, risk_level,
            context_summary_json, approval_requirement_json, evaluated_at,
            duration_ms, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request.policy_decision_id,
            request.original_run_id,
            request.original_trace_id,
            request.original_tool_call_id,
            request.policy_set_id,
            request.policy_set_version,
            request.policy_content_hash,
            "REQUIRE_APPROVAL",
            "MATCHED",
            '{"items":["require-approval-sandbox-read-agent"]}',
            request.winning_rule_id,
            request.reason,
            request.risk_level.value,
            '{"resolved_relative_path":"sandbox/review.txt"}',
            "{}",
            now,
            0,
            now,
        ),
    )


def _insert_resumed_run_shell(connection: sqlite3.Connection) -> None:
    now = utc_now().isoformat().replace("+00:00", "Z")
    connection.execute(
        """
        INSERT INTO agent_runs (
            run_id, task_id, agent_id, status, created_at, started_at, completed_at,
            failure_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "run-20260101t000000z-bbbbbbbb",
            "phase5-approval-task",
            "deterministic-tool-agent",
            "RUNNING",
            now,
            now,
            None,
            None,
        ),
    )


def _write_phase5_policy(project_root: Path) -> None:
    policy = {
        "policy_set": {
            "policy_set_id": "phase5-test-policy",
            "name": "Phase 5 Test Policy",
            "version": "5.0.0-test",
            "description": "Require approval for sandbox reads.",
            "default_effect": "DENY",
            "created_at": "2026-07-21T00:00:00Z",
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
