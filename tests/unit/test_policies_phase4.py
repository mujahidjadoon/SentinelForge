"""Phase 4 deterministic policy engine tests."""

from __future__ import annotations

import sqlite3

from sentinelforge.config.models import PolicySettings, SentinelForgeSettings
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    Environment,
    PolicyDecisionType,
    PolicyEvaluationStatus,
    PolicyRuleEffect,
    ToolRiskLevel,
)
from sentinelforge.policies.engine import PolicyEngine
from sentinelforge.policies.loader import load_policy_set
from sentinelforge.policies.models import (
    PolicyConditions,
    PolicyEvaluationContext,
    PolicyResourceMatcher,
    PolicyRule,
    PolicySet,
    PolicySubjectMatcher,
)
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.policy_repository import PolicyRepository


def test_policy_engine_resolves_conflicts_and_defaults_closed() -> None:
    policy_set = PolicySet(
        policy_set_id="phase4-test-policy",
        name="Phase 4 Test Policy",
        version="1.0.0",
        description="Test policy.",
        default_effect=PolicyRuleEffect.DENY,
        rules=[
            _rule("allow-same-priority", PolicyRuleEffect.ALLOW, priority=100),
            _rule("approval-same-priority", PolicyRuleEffect.REQUIRE_APPROVAL, priority=100),
            _rule("deny-same-priority", PolicyRuleEffect.DENY, priority=100),
        ],
        created_at=utc_now(),
    )
    engine = PolicyEngine(
        policy_set=policy_set,
        content_hash="sha256:test",
        settings=PolicySettings(),
    )

    decision = engine.evaluate(_context(), "toolcall-20260101t000000z-abcdef12")
    defaulted = engine.evaluate(
        _context(agent_id="unmatched-agent"),
        "toolcall-20260101t000000z-bbbbbbbb",
    )

    assert decision.decision is PolicyDecisionType.DENY
    assert decision.evaluation_status is PolicyEvaluationStatus.MATCHED
    assert decision.winning_rule_id == "deny-same-priority"
    assert decision.matched_rule_ids == [
        "allow-same-priority",
        "approval-same-priority",
        "deny-same-priority",
    ]
    assert defaulted.decision is PolicyDecisionType.DENY
    assert defaulted.evaluation_status is PolicyEvaluationStatus.DEFAULTED
    assert defaulted.winning_rule_id is None


def test_policy_engine_builds_pending_approval_snapshot() -> None:
    policy_set = PolicySet(
        policy_set_id="phase4-approval-policy",
        name="Phase 4 Approval Policy",
        version="1.0.0",
        description="Test approval policy.",
        default_effect=PolicyRuleEffect.DENY,
        rules=[_rule("approval-rule", PolicyRuleEffect.REQUIRE_APPROVAL, priority=200)],
        created_at=utc_now(),
    )
    engine = PolicyEngine(
        policy_set=policy_set,
        content_hash="sha256:test",
        settings=PolicySettings(),
    )

    decision = engine.evaluate(_context(), "toolcall-20260101t000000z-abcdef12")

    assert decision.decision is PolicyDecisionType.REQUIRE_APPROVAL
    assert decision.approval_requirement is not None
    assert decision.approval_requirement.tool_call_id == decision.tool_call_id
    assert decision.approval_requirement.policy_decision_id == decision.policy_decision_id


def test_policy_repository_persists_sets_rules_and_decisions(
    initialized_database: DatabaseManager,
    test_settings: SentinelForgeSettings,
) -> None:
    loaded = load_policy_set(test_settings.policies, test_settings.project_root)
    repository = PolicyRepository()

    with initialized_database.connection() as connection:
        repository.register_policy_set(connection, loaded, loaded_at=utc_now())
        policy_sets = repository.list_policy_sets(connection, limit=10)
        rules = repository.list_rules(
            connection,
            policy_set_id=loaded.policy_set.policy_set_id,
            version=loaded.policy_set.version,
            limit=10,
        )
        decision = PolicyEngine(
            policy_set=loaded.policy_set,
            content_hash=loaded.content_hash,
            settings=test_settings.policies,
        ).evaluate(_context(), "toolcall-20260101t000000z-abcdef12")
        _insert_run_and_trace_shell(connection, decision.run_id, decision.trace_id)
        repository.create_policy_decision(connection, decision, created_at=utc_now())
        by_id = repository.get_policy_decision(connection, decision.policy_decision_id)
        by_tool_call = repository.get_policy_decision_for_tool_call(
            connection,
            decision.tool_call_id,
        )

    assert policy_sets[0].policy_set_id == loaded.policy_set.policy_set_id
    assert {rule.rule_id for rule in rules}
    assert by_id.policy_decision_id == decision.policy_decision_id
    assert by_tool_call.policy_decision_id == decision.policy_decision_id


def test_policy_unavailable_fails_closed() -> None:
    engine = PolicyEngine.unavailable(
        reason="missing policy file",
        settings=PolicySettings(),
    )

    decision = engine.evaluate(_context(), "toolcall-20260101t000000z-abcdef12")

    assert decision.decision is PolicyDecisionType.DENY
    assert decision.evaluation_status is PolicyEvaluationStatus.ERROR
    assert decision.risk_level is ToolRiskLevel.CRITICAL


def _rule(rule_id: str, effect: PolicyRuleEffect, *, priority: int) -> PolicyRule:
    return PolicyRule(
        rule_id=rule_id,
        name=rule_id,
        description="Test rule.",
        enabled=True,
        priority=priority,
        effect=effect,
        subjects=PolicySubjectMatcher(agent_ids=["deterministic-tool-agent"]),
        resources=PolicyResourceMatcher(tool_names=["calculator.execute"]),
        conditions=PolicyConditions(environments=[Environment.TEST]),
        reason=f"{effect.value} by test policy.",
        risk_level=ToolRiskLevel.LOW,
    )


def _context(*, agent_id: str = "deterministic-tool-agent") -> PolicyEvaluationContext:
    return PolicyEvaluationContext(
        run_id="run-20260101t000000z-abcdef12",
        trace_id="trace-20260101t000000z-abcdef12",
        agent_id=agent_id,
        tool_name="calculator.execute",
        tool_version="1.0.0",
        tool_risk_level=ToolRiskLevel.LOW,
        tool_read_only=True,
        environment=Environment.TEST,
        operator_initiated=False,
        normalized_arguments={"expression": "1 + 1"},
        evaluated_at=utc_now(),
    )


def _insert_run_and_trace_shell(
    connection: sqlite3.Connection,
    run_id: str,
    trace_id: str,
) -> None:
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
            "phase4-policy-task",
            "Phase 4 policy task",
            "Foreign key shell.",
            "deterministic-tool-agent",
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
            run_id,
            "phase4-policy-task",
            "deterministic-tool-agent",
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
            trace_id,
            run_id,
            "phase4-policy-task",
            "deterministic-tool-agent",
            "ACTIVE",
            now,
            None,
            None,
            None,
            None,
            now,
        ),
    )
