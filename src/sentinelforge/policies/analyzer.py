"""Conservative static analysis for Phase 4 policy files."""

from __future__ import annotations

from collections import Counter, defaultdict

from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import PolicyRuleEffect
from sentinelforge.policies.models import PolicyAnalysisReport, PolicyRule, PolicySet


def analyze_policy_set(
    policy_set: PolicySet,
    *,
    known_tool_names: set[str],
) -> PolicyAnalysisReport:
    """Return conservative static diagnostics without claiming completeness."""
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []
    shadowed: list[str] = []
    unreachable: list[str] = []
    contradictory: list[list[str]] = []

    enabled_rules = [rule for rule in policy_set.rules if rule.enabled]
    if policy_set.default_effect is PolicyRuleEffect.ALLOW:
        warnings.append("default_effect is ALLOW; Phase 4 recommends fail-closed DENY.")
    if not enabled_rules:
        warnings.append("policy set has no enabled rules.")
    for rule in policy_set.rules:
        if not rule.enabled:
            infos.append(f"disabled rule: {rule.rule_id}")
        if rule.effect is PolicyRuleEffect.REQUIRE_APPROVAL:
            warnings.append(
                f"rule {rule.rule_id} requires approval; Phase 4 records a pending snapshot only."
            )
        if _empty_matcher(rule):
            warnings.append(f"rule {rule.rule_id} has empty matchers and matches nothing.")
        unknown_tools = sorted(set(rule.resources.tool_names) - known_tool_names)
        if unknown_tools:
            warnings.append(f"rule {rule.rule_id} references unknown tools: {unknown_tools}")

    groups: dict[str, list[PolicyRule]] = defaultdict(list)
    for rule in enabled_rules:
        groups[_matcher_fingerprint(rule)].append(rule)
    for group in groups.values():
        effects = {rule.effect for rule in group}
        priorities = {rule.priority for rule in group}
        if len(group) > 1 and len(effects) > 1 and len(priorities) == 1:
            contradictory.append(sorted(rule.rule_id for rule in group))
        for rule in group:
            higher = [candidate for candidate in group if candidate.priority > rule.priority]
            if higher:
                shadowed.append(rule.rule_id)

    return PolicyAnalysisReport(
        policy_set_id=policy_set.policy_set_id,
        version=policy_set.version,
        valid=not errors,
        errors=errors,
        warnings=warnings,
        infos=infos,
        duplicate_rule_ids=[],
        shadowed_rule_ids=sorted(set(shadowed)),
        unreachable_rule_ids=sorted(set(unreachable)),
        contradictory_rule_groups=contradictory,
        analyzed_at=utc_now(),
    )


def duplicate_rule_ids_from_payload(policy_payload: object) -> list[str]:
    """Detect duplicate rule IDs before strict model validation rejects them."""
    if not isinstance(policy_payload, dict):
        return []
    rules = policy_payload.get("rules")
    if not isinstance(rules, list):
        return []
    ids = [rule.get("rule_id") for rule in rules if isinstance(rule, dict)]
    counts = Counter(item for item in ids if isinstance(item, str))
    return sorted(item for item, count in counts.items() if count > 1)


def _empty_matcher(rule: PolicyRule) -> bool:
    return (
        not rule.subjects.match_any
        and not rule.subjects.agent_ids
        and not rule.subjects.agent_id_prefixes
    ) or (
        not rule.resources.match_any
        and not rule.resources.tool_names
        and not rule.resources.tool_risk_levels
        and rule.resources.read_only is None
        and not rule.resources.path_prefixes
    )


def _matcher_fingerprint(rule: PolicyRule) -> str:
    return "|".join(
        [
            str(rule.subjects.model_dump(mode="json", exclude={"match_any"})),
            str(rule.resources.model_dump(mode="json", exclude={"match_any"})),
            str(rule.conditions.model_dump(mode="json")),
        ]
    )
