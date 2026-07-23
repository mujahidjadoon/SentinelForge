"""Canonical normalization and fingerprints for Phase 7 releases."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.fingerprints import canonical_hash, canonical_json
from sentinelforge.models.json import JsonObject
from sentinelforge.releases.models import (
    BuildCandidate,
    QualificationComparison,
    QualificationInputRecord,
    QualificationManifest,
    QualificationRuleResult,
    ReleaseProfile,
)

__all__ = [
    "build_candidate_content_hash",
    "canonical_hash",
    "canonical_json",
    "comparison_content_hash",
    "content_hash_for_loaded_profile_payload",
    "manifest_hash",
    "manifest_payload",
    "qualification_content_hash",
    "release_configuration_fingerprint",
    "release_profile_content_hash",
    "rule_result_fingerprint",
]


def release_configuration_fingerprint(settings: SentinelForgeSettings) -> str:
    """Return a safe configuration fingerprint that includes Phase 7 settings."""
    return canonical_hash(
        {
            "application": {
                "name": settings.application.name,
                "version": settings.application.version,
                "environment": settings.application.environment.value,
            },
            "tools": {
                "enabled": settings.tools.enabled,
                "calculator": settings.tools.calculator.model_dump(mode="json"),
                "file_read": {
                    "allowed_encodings": settings.tools.file_read.allowed_encodings,
                    "default_max_bytes": settings.tools.file_read.default_max_bytes,
                    "maximum_max_bytes": settings.tools.file_read.maximum_max_bytes,
                    "blocked_names": settings.tools.file_read.blocked_names,
                },
                "document_search": settings.tools.document_search.model_dump(mode="json"),
            },
            "policies": {
                "enabled": settings.policies.enabled,
                "fail_closed": settings.policies.fail_closed,
                "record_allow_decisions": settings.policies.record_allow_decisions,
                "record_deny_decisions": settings.policies.record_deny_decisions,
                "record_approval_required_decisions": (
                    settings.policies.record_approval_required_decisions
                ),
            },
            "approvals": settings.approvals.model_dump(mode="json"),
            "evaluations": {
                "enabled": settings.evaluations.enabled,
                "maximum_cases_per_suite": settings.evaluations.maximum_cases_per_suite,
                "maximum_assertions_per_case": (
                    settings.evaluations.maximum_assertions_per_case
                ),
                "default_case_timeout_ms": settings.evaluations.default_case_timeout_ms,
                "maximum_case_timeout_ms": settings.evaluations.maximum_case_timeout_ms,
                "default_required_pass_rate": settings.evaluations.default_required_pass_rate,
                "performance_regression_percent": (
                    settings.evaluations.performance_regression_percent
                ),
                "allow_failed_run_baseline": settings.evaluations.allow_failed_run_baseline,
            },
            "releases": {
                "enabled": settings.releases.enabled,
                "default_list_limit": settings.releases.default_list_limit,
                "maximum_list_limit": settings.releases.maximum_list_limit,
                "maximum_rules_per_profile": settings.releases.maximum_rules_per_profile,
                "maximum_evaluation_runs_per_qualification": (
                    settings.releases.maximum_evaluation_runs_per_qualification
                ),
                "maximum_qualification_age_hours": (
                    settings.releases.maximum_qualification_age_hours
                ),
                "require_completed_evaluations": settings.releases.require_completed_evaluations,
                "allow_latest_compatible_selection": (
                    settings.releases.allow_latest_compatible_selection
                ),
                "allow_failed_evaluation_inputs": settings.releases.allow_failed_evaluation_inputs,
                "allow_error_evaluation_inputs": settings.releases.allow_error_evaluation_inputs,
            },
        }
    )


def build_candidate_content_hash(candidate: BuildCandidate | Mapping[str, object]) -> str:
    """Hash immutable candidate semantics without status or runtime IDs."""
    payload = _model_or_mapping(candidate)
    return canonical_hash(
        {
            key: payload[key]
            for key in sorted(payload)
            if key
            not in {
                "build_candidate_id",
                "status",
                "created_at",
                "content_hash",
            }
        }
    )


def release_profile_content_hash(profile: ReleaseProfile | Mapping[str, object]) -> str:
    """Hash immutable release-profile semantics excluding declared content_hash."""
    payload = _model_or_mapping(profile)
    return canonical_hash({key: payload[key] for key in sorted(payload) if key != "content_hash"})


def content_hash_for_loaded_profile_payload(payload: Mapping[str, object]) -> str:
    """Hash a loaded profile payload excluding its declared content_hash."""
    return release_profile_content_hash(payload)


def rule_result_fingerprint(result: QualificationRuleResult | Mapping[str, object]) -> str:
    """Return a stable fingerprint for one qualification rule result."""
    payload = _model_or_mapping(result)
    return canonical_hash(
        {
            key: payload[key]
            for key in sorted(payload)
            if key not in {"rule_result_id", "started_at", "completed_at", "duration_ms"}
        }
    )


def qualification_content_hash(
    run_payload: Mapping[str, object],
    inputs: list[QualificationInputRecord],
    rule_results: list[QualificationRuleResult],
) -> str:
    """Hash the semantic content of a completed qualification run."""
    return canonical_hash(
        {
            "run": {
                key: value
                for key, value in run_payload.items()
                if key not in {"started_at", "completed_at", "duration_ms", "metadata"}
            },
            "inputs": [
                {
                    "input_type": item.input_type,
                    "source_id": item.source_id,
                    "source_hash": item.source_hash,
                }
                for item in sorted(inputs, key=lambda row: (row.input_type, row.source_id))
            ],
            "rule_results": [
                {
                    "rule_id": item.rule_id,
                    "rule_type": item.rule_type.value,
                    "status": item.status.value,
                    "severity": item.severity.value,
                    "result_fingerprint": item.result_fingerprint,
                }
                for item in sorted(rule_results, key=lambda row: row.rule_id)
            ],
        }
    )


def manifest_payload(manifest: QualificationManifest) -> JsonObject:
    """Return canonical manifest payload excluding the manifest_hash field."""
    payload = manifest.model_dump(mode="json")
    payload.pop("manifest_hash", None)
    return payload


def manifest_hash(manifest: QualificationManifest | Mapping[str, object]) -> str:
    """Hash a manifest payload excluding the manifest_hash field."""
    payload = _model_or_mapping(manifest)
    return canonical_hash({key: payload[key] for key in sorted(payload) if key != "manifest_hash"})


def comparison_content_hash(comparison: QualificationComparison | Mapping[str, object]) -> str:
    """Return a stable hash for a qualification comparison."""
    payload = _model_or_mapping(comparison)
    return canonical_hash(
        {
            key: payload[key]
            for key in sorted(payload)
            if key not in {"comparison_id", "created_at", "content_hash"}
        }
    )


def _model_or_mapping(value: object) -> JsonObject:
    if isinstance(value, BaseModel):
        dumped = value.model_dump(mode="json")
        return {str(key): item for key, item in dumped.items()}
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    msg = "value must be a Pydantic model or mapping"
    raise TypeError(msg)
