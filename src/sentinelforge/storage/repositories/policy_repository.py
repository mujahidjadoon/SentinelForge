"""Policy-set and policy-decision persistence repositories."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    PolicyDecisionNotFoundError,
    PolicyPersistenceError,
    PolicySetConflictError,
)
from sentinelforge.models.enums import (
    PolicyDecisionType,
    PolicyEvaluationStatus,
    PolicyRuleEffect,
    ToolRiskLevel,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.policies.loader import LoadedPolicySet
from sentinelforge.policies.models import (
    PendingApprovalRequirement,
    PolicyDecision,
    PolicyRule,
    PolicySet,
    PolicySetRecord,
)

ModelT = TypeVar("ModelT")


class PolicyRepository:
    """Persist immutable policy set snapshots and decisions."""

    def register_policy_set(
        self,
        connection: sqlite3.Connection,
        loaded: LoadedPolicySet,
        *,
        loaded_at: datetime,
    ) -> None:
        """Insert a policy set snapshot or reject version/content conflicts."""
        existing = self._get_policy_set_row(
            connection,
            policy_set_id=loaded.policy_set.policy_set_id,
            version=loaded.policy_set.version,
        )
        if existing is not None:
            if existing["content_hash"] != loaded.content_hash:
                msg = (
                    "Policy set version already exists with different content: "
                    f"{loaded.policy_set.policy_set_id} {loaded.policy_set.version}"
                )
                raise PolicySetConflictError(msg)
            return
        try:
            connection.execute(
                """
                INSERT INTO policy_sets (
                    policy_set_id, version, name, description, default_effect,
                    content_hash, source_path, metadata_json, loaded_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    loaded.policy_set.policy_set_id,
                    loaded.policy_set.version,
                    loaded.policy_set.name,
                    loaded.policy_set.description,
                    loaded.policy_set.default_effect.value,
                    loaded.content_hash,
                    loaded.source_path,
                    json_dumps_canonical(loaded.policy_set.metadata),
                    _datetime_text_required(loaded_at),
                    _datetime_text_required(loaded.policy_set.created_at),
                ),
            )
            for rule in loaded.policy_set.rules:
                connection.execute(
                    """
                    INSERT INTO policy_rules (
                        policy_set_id, policy_set_version, rule_id, name, description,
                        enabled, priority, effect, subjects_json, resources_json,
                        conditions_json, reason, risk_level, metadata_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    _rule_values(loaded.policy_set, rule),
                )
        except sqlite3.Error as exc:
            msg = f"Could not register policy set: {loaded.policy_set.policy_set_id}"
            raise PolicyPersistenceError(msg) from exc

    def get_policy_set(
        self,
        connection: sqlite3.Connection,
        policy_set_id: str,
        version: str,
    ) -> PolicySetRecord:
        """Return persisted policy set metadata."""
        row = self._get_policy_set_row(connection, policy_set_id=policy_set_id, version=version)
        if row is None:
            msg = f"Policy set not found: {policy_set_id} {version}"
            raise PolicyDecisionNotFoundError(msg)
        return _policy_set_record_from_row(row)

    def list_policy_sets(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[PolicySetRecord]:
        """Return policy sets in deterministic recent order."""
        try:
            rows = connection.execute(
                """
                SELECT policy_set_id, version, name, description, default_effect,
                       content_hash, source_path, metadata_json, loaded_at, created_at
                FROM policy_sets
                ORDER BY loaded_at DESC, policy_set_id, version
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list policy sets"
            raise PolicyPersistenceError(msg) from exc
        return [_policy_set_record_from_row(row) for row in rows]

    def list_rules(
        self,
        connection: sqlite3.Connection,
        *,
        policy_set_id: str,
        version: str,
        limit: int,
    ) -> list[PolicyRule]:
        """Return stored rule snapshots."""
        try:
            rows = connection.execute(
                """
                SELECT rule_id, name, description, enabled, priority, effect,
                       subjects_json, resources_json, conditions_json, reason,
                       risk_level, metadata_json
                FROM policy_rules
                WHERE policy_set_id = ? AND policy_set_version = ?
                ORDER BY priority DESC, rule_id ASC
                LIMIT ?
                """,
                (policy_set_id, version, max(1, limit)),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list policy rules"
            raise PolicyPersistenceError(msg) from exc
        return [_rule_from_row(row) for row in rows]

    def create_policy_decision(
        self,
        connection: sqlite3.Connection,
        decision: PolicyDecision,
        *,
        created_at: datetime,
    ) -> None:
        """Insert one immutable policy decision."""
        try:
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
                _decision_values(decision, created_at),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create policy decision: {decision.policy_decision_id}"
            raise PolicyPersistenceError(msg) from exc

    def get_policy_decision(
        self,
        connection: sqlite3.Connection,
        policy_decision_id: str,
    ) -> PolicyDecision:
        """Return one persisted policy decision."""
        row = self._get_decision_row(connection, "policy_decision_id = ?", (policy_decision_id,))
        if row is None:
            msg = f"Policy decision not found: {policy_decision_id}"
            raise PolicyDecisionNotFoundError(msg)
        return _decision_from_row(row)

    def get_policy_decision_for_tool_call(
        self,
        connection: sqlite3.Connection,
        tool_call_id: str,
    ) -> PolicyDecision:
        """Return the policy decision for one tool call."""
        row = self._get_decision_row(connection, "tool_call_id = ?", (tool_call_id,))
        if row is None:
            msg = f"Policy decision not found for tool call: {tool_call_id}"
            raise PolicyDecisionNotFoundError(msg)
        return _decision_from_row(row)

    def list_policy_decisions(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[PolicyDecision]:
        """Return recent policy decisions."""
        return self._list_decisions(connection, where="", params=(), limit=limit)

    def list_policy_decisions_for_run(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        *,
        limit: int,
    ) -> list[PolicyDecision]:
        """Return policy decisions for one run."""
        return self._list_decisions(
            connection,
            where="WHERE run_id = ?",
            params=(run_id,),
            limit=limit,
        )

    def _get_policy_set_row(
        self,
        connection: sqlite3.Connection,
        *,
        policy_set_id: str,
        version: str,
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                """
                SELECT policy_set_id, version, name, description, default_effect,
                       content_hash, source_path, metadata_json, loaded_at, created_at
                FROM policy_sets
                WHERE policy_set_id = ? AND version = ?
                """,
                (policy_set_id, version),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read policy set: {policy_set_id}"
            raise PolicyPersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _get_decision_row(
        self,
        connection: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
    ) -> sqlite3.Row | None:
        try:
            row = connection.execute(
                f"""
                SELECT policy_decision_id, run_id, trace_id, tool_call_id,
                       policy_set_id, policy_set_version, policy_content_hash,
                       decision, evaluation_status, matched_rule_ids_json,
                       winning_rule_id, reason, risk_level, context_summary_json,
                       approval_requirement_json, evaluated_at, duration_ms
                FROM policy_decisions
                WHERE {where}
                ORDER BY evaluated_at DESC, policy_decision_id DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = "Could not read policy decision"
            raise PolicyPersistenceError(msg) from exc
        return cast(sqlite3.Row | None, row)

    def _list_decisions(
        self,
        connection: sqlite3.Connection,
        *,
        where: str,
        params: tuple[object, ...],
        limit: int,
    ) -> list[PolicyDecision]:
        try:
            rows = connection.execute(
                f"""
                SELECT policy_decision_id, run_id, trace_id, tool_call_id,
                       policy_set_id, policy_set_version, policy_content_hash,
                       decision, evaluation_status, matched_rule_ids_json,
                       winning_rule_id, reason, risk_level, context_summary_json,
                       approval_requirement_json, evaluated_at, duration_ms
                FROM policy_decisions
                {where}
                ORDER BY evaluated_at DESC, policy_decision_id DESC
                LIMIT ?
                """,
                (*params, max(1, limit)),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list policy decisions"
            raise PolicyPersistenceError(msg) from exc
        return [_decision_from_row(row) for row in rows]


def _rule_values(policy_set: PolicySet, rule: PolicyRule) -> tuple[object, ...]:
    return (
        policy_set.policy_set_id,
        policy_set.version,
        rule.rule_id,
        rule.name,
        rule.description,
        1 if rule.enabled else 0,
        rule.priority,
        rule.effect.value,
        json_dumps_canonical(rule.subjects.model_dump(mode="json")),
        json_dumps_canonical(rule.resources.model_dump(mode="json")),
        json_dumps_canonical(rule.conditions.model_dump(mode="json")),
        rule.reason,
        rule.risk_level.value,
        json_dumps_canonical(rule.metadata),
        _datetime_text_required(policy_set.created_at),
    )


def _decision_values(decision: PolicyDecision, created_at: datetime) -> tuple[object, ...]:
    approval = None
    if decision.approval_requirement is not None:
        approval = json_dumps_canonical(decision.approval_requirement.model_dump(mode="json"))
    return (
        decision.policy_decision_id,
        decision.run_id,
        decision.trace_id,
        decision.tool_call_id,
        decision.policy_set_id,
        decision.policy_set_version,
        decision.policy_content_hash,
        decision.decision.value,
        decision.evaluation_status.value,
        json_dumps_canonical({"items": decision.matched_rule_ids}),
        decision.winning_rule_id,
        decision.reason,
        decision.risk_level.value,
        json_dumps_canonical(decision.context_summary),
        approval,
        _datetime_text_required(decision.evaluated_at),
        decision.duration_ms,
        _datetime_text_required(created_at),
    )


def _policy_set_record_from_row(row: sqlite3.Row) -> PolicySetRecord:
    return _validated(
        PolicySetRecord,
        {
            "policy_set_id": row["policy_set_id"],
            "version": row["version"],
            "name": row["name"],
            "description": row["description"],
            "default_effect": PolicyRuleEffect(row["default_effect"]),
            "content_hash": row["content_hash"],
            "source_path": row["source_path"],
            "metadata": _json_object(row["metadata_json"]),
            "loaded_at": row["loaded_at"],
            "created_at": row["created_at"],
        },
    )


def _rule_from_row(row: sqlite3.Row) -> PolicyRule:
    return _validated(
        PolicyRule,
        {
            "rule_id": row["rule_id"],
            "name": row["name"],
            "description": row["description"],
            "enabled": bool(row["enabled"]),
            "priority": row["priority"],
            "effect": PolicyRuleEffect(row["effect"]),
            "subjects": _json_object(row["subjects_json"]),
            "resources": _json_object(row["resources_json"]),
            "conditions": _json_object(row["conditions_json"]),
            "reason": row["reason"],
            "risk_level": ToolRiskLevel(row["risk_level"]),
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _decision_from_row(row: sqlite3.Row) -> PolicyDecision:
    approval = None
    if row["approval_requirement_json"] is not None:
        approval = PendingApprovalRequirement.model_validate(
            _json_object(row["approval_requirement_json"])
        )
    return _validated(
        PolicyDecision,
        {
            "policy_decision_id": row["policy_decision_id"],
            "run_id": row["run_id"],
            "trace_id": row["trace_id"],
            "tool_call_id": row["tool_call_id"],
            "policy_set_id": row["policy_set_id"],
            "policy_set_version": row["policy_set_version"],
            "policy_content_hash": row["policy_content_hash"],
            "decision": PolicyDecisionType(row["decision"]),
            "evaluation_status": PolicyEvaluationStatus(row["evaluation_status"]),
            "matched_rule_ids": _json_list(row["matched_rule_ids_json"]),
            "winning_rule_id": row["winning_rule_id"],
            "reason": row["reason"],
            "risk_level": ToolRiskLevel(row["risk_level"]),
            "context_summary": _json_object(row["context_summary_json"]),
            "approval_requirement": approval,
            "evaluated_at": row["evaluated_at"],
            "duration_ms": row["duration_ms"],
        },
    )


def _json_object(value: str) -> JsonObject:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        msg = "Persisted policy JSON is malformed"
        raise PolicyPersistenceError(msg) from exc
    if not isinstance(decoded, dict):
        msg = "Persisted policy JSON must be an object"
        raise PolicyPersistenceError(msg)
    try:
        ensure_json_compatible(decoded, field_name="policy JSON")
    except ValueError as exc:
        msg = "Persisted policy JSON is not JSON-compatible"
        raise PolicyPersistenceError(msg) from exc
    return cast(JsonObject, decoded)


def _json_list(value: str) -> list[str]:
    payload = _json_object(value)
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        msg = "Persisted policy JSON list is malformed"
        raise PolicyPersistenceError(msg)
    return items


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted policy row failed validation: {model_type.__name__}"
        raise PolicyPersistenceError(msg) from exc


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
