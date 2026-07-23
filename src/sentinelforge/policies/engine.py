"""Deterministic synchronous policy engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sentinelforge.config.models import PolicySettings
from sentinelforge.models.common import JsonObject, utc_now
from sentinelforge.models.enums import (
    PolicyDecisionType,
    PolicyEvaluationStatus,
    PolicyRuleEffect,
    ToolRiskLevel,
)
from sentinelforge.models.json import json_dumps_canonical
from sentinelforge.policies.identifiers import (
    generate_approval_requirement_id,
    generate_policy_decision_id,
)
from sentinelforge.policies.matcher import rule_matches
from sentinelforge.policies.models import (
    PendingApprovalRequirement,
    PolicyDecision,
    PolicyEvaluationContext,
    PolicyRule,
    PolicySet,
)
from sentinelforge.tracing.sanitizer import SanitizerLimits, TraceSanitizer

EFFECT_PRECEDENCE: dict[PolicyRuleEffect, int] = {
    PolicyRuleEffect.DENY: 3,
    PolicyRuleEffect.REQUIRE_APPROVAL: 2,
    PolicyRuleEffect.ALLOW: 1,
}


@dataclass(frozen=True)
class PolicyEngine:
    """Evaluate one injected policy set without external calls."""

    policy_set: PolicySet
    content_hash: str
    settings: PolicySettings
    unavailable_reason: str | None = None

    @classmethod
    def unavailable(cls, *, reason: str, settings: PolicySettings) -> PolicyEngine:
        """Build a fail-closed engine for unavailable policy configuration."""
        return cls(
            policy_set=PolicySet(
                policy_set_id="policy-unavailable",
                name="Unavailable Policy",
                version="unknown",
                description="Policy configuration could not be loaded.",
                default_effect=PolicyRuleEffect.DENY,
                rules=[],
                created_at=utc_now(),
                metadata={"unavailable": True},
            ),
            content_hash="sha256:unavailable",
            settings=settings,
            unavailable_reason=reason,
        )

    def evaluate(self, context: PolicyEvaluationContext, tool_call_id: str) -> PolicyDecision:
        """Evaluate all enabled rules and return exactly one decision."""
        started_at = utc_now()
        if self.unavailable_reason is not None or not self.settings.enabled:
            reason = self.unavailable_reason or "Policy engine is disabled; failing closed."
            return self._decision(
                context=context,
                tool_call_id=tool_call_id,
                decision=PolicyDecisionType.DENY,
                status=PolicyEvaluationStatus.ERROR,
                matched_rules=[],
                winning_rule=None,
                reason=reason,
                started_at=started_at,
                risk_level=ToolRiskLevel.CRITICAL,
            )

        try:
            matched = sorted(
                [rule for rule in self.policy_set.rules if rule_matches(rule, context)],
                key=lambda rule: rule.rule_id,
            )
            if not matched:
                return self._decision(
                    context=context,
                    tool_call_id=tool_call_id,
                    decision=_decision_from_effect(self.policy_set.default_effect),
                    status=PolicyEvaluationStatus.DEFAULTED,
                    matched_rules=[],
                    winning_rule=None,
                    reason=(
                        "No policy rule matched; default "
                        f"{self.policy_set.default_effect.value}."
                    ),
                    started_at=started_at,
                    risk_level=context.tool_risk_level,
                )
            winning_rule = _resolve_conflict(matched)
            return self._decision(
                context=context,
                tool_call_id=tool_call_id,
                decision=_decision_from_effect(winning_rule.effect),
                status=PolicyEvaluationStatus.MATCHED,
                matched_rules=matched,
                winning_rule=winning_rule,
                reason=winning_rule.reason,
                started_at=started_at,
                risk_level=winning_rule.risk_level,
            )
        except Exception as exc:
            return self._decision(
                context=context,
                tool_call_id=tool_call_id,
                decision=PolicyDecisionType.DENY,
                status=PolicyEvaluationStatus.ERROR,
                matched_rules=[],
                winning_rule=None,
                reason=f"Policy evaluation failed closed: {exc.__class__.__name__}",
                started_at=started_at,
                risk_level=ToolRiskLevel.CRITICAL,
            )

    def _decision(
        self,
        *,
        context: PolicyEvaluationContext,
        tool_call_id: str,
        decision: PolicyDecisionType,
        status: PolicyEvaluationStatus,
        matched_rules: list[PolicyRule],
        winning_rule: PolicyRule | None,
        reason: str,
        started_at: datetime,
        risk_level: ToolRiskLevel,
    ) -> PolicyDecision:
        evaluated_at = utc_now()
        policy_decision_id = generate_policy_decision_id()
        context_summary = _context_summary(context)
        _assert_context_size(context_summary, self.settings.maximum_context_summary_json_bytes)
        approval_requirement = None
        if decision is PolicyDecisionType.REQUIRE_APPROVAL:
            approval_requirement = PendingApprovalRequirement(
                approval_requirement_id=generate_approval_requirement_id(),
                policy_decision_id=policy_decision_id,
                tool_call_id=tool_call_id,
                run_id=context.run_id,
                trace_id=context.trace_id,
                agent_id=context.agent_id,
                tool_name=context.tool_name,
                reason=reason,
                risk_level=risk_level,
                requested_action_summary=context_summary,
                created_at=evaluated_at,
            )
        duration_ms = max(0, int((evaluated_at - started_at).total_seconds() * 1000))
        return PolicyDecision(
            policy_decision_id=policy_decision_id,
            run_id=context.run_id,
            trace_id=context.trace_id,
            tool_call_id=tool_call_id,
            policy_set_id=self.policy_set.policy_set_id,
            policy_set_version=self.policy_set.version,
            policy_content_hash=self.content_hash,
            decision=decision,
            evaluation_status=status,
            matched_rule_ids=sorted(rule.rule_id for rule in matched_rules),
            winning_rule_id=None if winning_rule is None else winning_rule.rule_id,
            reason=reason,
            risk_level=risk_level,
            context_summary=context_summary,
            approval_requirement=approval_requirement,
            evaluated_at=evaluated_at,
            duration_ms=duration_ms,
        )


def _resolve_conflict(rules: list[PolicyRule]) -> PolicyRule:
    highest_priority = max(rule.priority for rule in rules)
    candidates = [rule for rule in rules if rule.priority == highest_priority]
    candidates.sort(key=lambda rule: (-EFFECT_PRECEDENCE[rule.effect], rule.rule_id))
    return candidates[0]


def _decision_from_effect(effect: PolicyRuleEffect) -> PolicyDecisionType:
    return PolicyDecisionType(effect.value)


def _context_summary(context: PolicyEvaluationContext) -> JsonObject:
    sanitizer = TraceSanitizer(SanitizerLimits(max_attribute_json_bytes=64_000))
    return sanitizer.sanitize_attributes(
        {
            "run_id": context.run_id,
            "trace_id": context.trace_id,
            "agent_id": context.agent_id,
            "tool_name": context.tool_name,
            "tool_version": context.tool_version,
            "tool_risk_level": context.tool_risk_level.value,
            "tool_read_only": context.tool_read_only,
            "environment": context.environment.value,
            "operator_initiated": context.operator_initiated,
            "argument_keys": sorted(context.normalized_arguments),
            "resolved_relative_path": context.resolved_relative_path,
            "requested_bytes": context.requested_bytes,
            "requested_matches": context.requested_matches,
        }
    )


def _assert_context_size(context_summary: JsonObject, limit: int) -> None:
    encoded = json_dumps_canonical(context_summary)
    if len(encoded.encode("utf-8")) > limit:
        msg = "policy context summary exceeds configured byte limit"
        raise ValueError(msg)
