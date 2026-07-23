"""Deterministic policy rule matching."""

from __future__ import annotations

from sentinelforge.policies.models import (
    PolicyConditions,
    PolicyEvaluationContext,
    PolicyResourceMatcher,
    PolicyRule,
    PolicySubjectMatcher,
)


def rule_matches(rule: PolicyRule, context: PolicyEvaluationContext) -> bool:
    """Return whether an enabled rule matches the trusted policy context."""
    return (
        rule.enabled
        and subject_matches(rule.subjects, context)
        and resource_matches(rule.resources, context)
        and conditions_match(rule.conditions, context)
    )


def subject_matches(matcher: PolicySubjectMatcher, context: PolicyEvaluationContext) -> bool:
    """Match agent identity with explicit wildcard semantics."""
    if matcher.match_any:
        return True
    if not matcher.agent_ids and not matcher.agent_id_prefixes:
        return False
    if context.agent_id in matcher.agent_ids:
        return True
    return any(context.agent_id.startswith(prefix) for prefix in matcher.agent_id_prefixes)


def resource_matches(matcher: PolicyResourceMatcher, context: PolicyEvaluationContext) -> bool:
    """Match built-in tool metadata and normalized file path context."""
    has_selector = any(
        [
            matcher.tool_names,
            matcher.tool_risk_levels,
            matcher.read_only is not None,
            matcher.path_prefixes,
        ]
    )
    if not matcher.match_any and not has_selector:
        return False
    if matcher.tool_names and context.tool_name not in matcher.tool_names:
        return False
    if matcher.tool_risk_levels and context.tool_risk_level not in matcher.tool_risk_levels:
        return False
    if matcher.read_only is not None and context.tool_read_only is not matcher.read_only:
        return False
    if matcher.path_prefixes:
        if context.resolved_relative_path is None:
            return False
        if not any(
            _path_has_prefix(context.resolved_relative_path, prefix)
            for prefix in matcher.path_prefixes
        ):
            return False
    return True


def conditions_match(conditions: PolicyConditions, context: PolicyEvaluationContext) -> bool:
    """Match deterministic typed conditions."""
    if conditions.environments and context.environment not in conditions.environments:
        return False
    for key in conditions.argument_keys_present:
        if key not in context.normalized_arguments:
            return False
    if conditions.maximum_requested_bytes is not None:
        if context.requested_bytes is None:
            return False
        if context.requested_bytes > conditions.maximum_requested_bytes:
            return False
    if conditions.maximum_matches is not None:
        if context.requested_matches is None:
            return False
        if context.requested_matches > conditions.maximum_matches:
            return False
    if conditions.case_sensitive is not None:
        value = context.normalized_arguments.get("case_sensitive")
        if not isinstance(value, bool) or value is not conditions.case_sensitive:
            return False
    if conditions.operator_initiated is not None:
        if context.operator_initiated is not conditions.operator_initiated:
            return False
    return True


def _path_has_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(f"{prefix}/")
