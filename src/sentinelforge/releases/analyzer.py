"""Static analysis for Phase 7 release profiles."""

from __future__ import annotations

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.loader import EvaluationLoader
from sentinelforge.models.enums import QualificationRuleSeverity, QualificationRuleType
from sentinelforge.releases.profile_loader import LoadedReleaseProfile


def analyze_release_profile(
    loaded: LoadedReleaseProfile,
    *,
    settings: SentinelForgeSettings,
) -> dict[str, object]:
    """Return deterministic static diagnostics for a release profile."""
    profile = loaded.profile
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []

    if not profile.required_suites:
        errors.append("profile must require at least one evaluation suite")
    if not profile.rules:
        errors.append("profile must contain at least one qualification rule")
    if len(profile.rules) > settings.releases.maximum_rules_per_profile:
        errors.append("profile exceeds maximum_rules_per_profile")
    if profile.required_pass_rate < 100 and profile.profile_id in {
        "internal-beta",
        "local-production",
    }:
        warnings.append("strict profiles should require a 100% pass rate")

    suite_ids = _known_suite_ids(settings)
    unsupported = sorted(set(profile.required_suites) - suite_ids)
    if unsupported:
        errors.append(f"unsupported required suites: {', '.join(unsupported)}")

    rule_ids = [rule.rule_id for rule in profile.rules]
    if len(rule_ids) != len(set(rule_ids)):
        errors.append("duplicate rule IDs detected")

    rule_types = {rule.rule_type for rule in profile.rules}
    if QualificationRuleType.ACTIVE_BASELINE_REQUIRED not in rule_types:
        warnings.append("profile does not require an active baseline")
    if QualificationRuleType.REQUIRED_EVIDENCE_PRESENT not in rule_types:
        warnings.append("profile does not require evidence presence")
    if QualificationRuleType.TRACE_INTEGRITY_REQUIRED not in rule_types:
        warnings.append("profile does not require trace integrity")
    if QualificationRuleType.NO_SECURITY_VIOLATIONS not in rule_types:
        warnings.append("profile does not require absence of security violations")
    if QualificationRuleType.MAXIMUM_EVALUATION_AGE not in rule_types:
        warnings.append("profile does not bound evaluation age")

    if profile.profile_id == "local-production":
        _analyze_local_production(profile, rule_types, errors, warnings)

    for rule in profile.rules:
        if (
            not profile.allow_manual_review
            and rule.review_on_failure
            and rule.severity is QualificationRuleSeverity.WARNING
        ):
            warnings.append(
                f"rule {rule.rule_id} requests review but profile disallows manual review"
            )
        if rule.rule_type is QualificationRuleType.MANUAL_REVIEW_REQUIRED and not (
            profile.allow_manual_review
        ):
            errors.append("manual review rule is unreachable when manual review is disabled")

    if not errors and not warnings:
        infos.append("profile is statically valid for local qualification")

    return {
        "profile_id": profile.profile_id,
        "version": profile.version,
        "valid": not errors,
        "source": loaded.source_path_display,
        "content_hash": loaded.content_hash,
        "errors": errors,
        "warnings": warnings,
        "infos": infos,
    }


def _known_suite_ids(settings: SentinelForgeSettings) -> set[str]:
    try:
        loader = EvaluationLoader(settings)
    except Exception:
        return set()
    return {
        loader.load_suite_path(path).suite.suite_id
        for path in loader.list_suite_files()
    }


def _analyze_local_production(
    profile: object,
    rule_types: set[QualificationRuleType],
    errors: list[str],
    warnings: list[str],
) -> None:
    _ = profile
    required = {
        QualificationRuleType.ACTIVE_BASELINE_REQUIRED,
        QualificationRuleType.BASELINE_VERSION_MATCHES,
        QualificationRuleType.NO_CRITICAL_REGRESSION,
        QualificationRuleType.NO_WARNING_REGRESSION,
        QualificationRuleType.MAXIMUM_REGRESSED_CASES,
        QualificationRuleType.MAXIMUM_INCOMPARABLE_CASES,
        QualificationRuleType.POLICY_HASH_ALLOWED,
        QualificationRuleType.CONFIGURATION_FINGERPRINT_ALLOWED,
        QualificationRuleType.ENVIRONMENT_FINGERPRINT_ALLOWED,
        QualificationRuleType.DATABASE_SCHEMA_VERSION_EQUALS,
        QualificationRuleType.NO_PENDING_APPROVALS,
        QualificationRuleType.NO_UNRESOLVED_APPROVAL_EXECUTIONS,
        QualificationRuleType.NO_UNEXPECTED_SIDE_EFFECTS,
    }
    missing = sorted(rule.value for rule in required - rule_types)
    if missing:
        errors.append(f"local-production missing strict rules: {', '.join(missing)}")
    if QualificationRuleType.MANUAL_REVIEW_REQUIRED in rule_types:
        warnings.append("local-production should not require manual review by default")

