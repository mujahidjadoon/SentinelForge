"""Semantic comparison for Phase 7 qualification runs."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

from sentinelforge.exceptions import QualificationComparisonError
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AuditEventType,
    QualificationComparisonSeverity,
    QualificationComparisonStatus,
    QualificationRuleSeverity,
    QualificationRuleStatus,
    ReleaseQualificationDecision,
    Severity,
)
from sentinelforge.releases.fingerprints import comparison_content_hash
from sentinelforge.releases.identifiers import generate_qualification_comparison_id
from sentinelforge.releases.models import QualificationComparison, QualificationRuleResult
from sentinelforge.storage.repositories.qualification_comparison_repository import (
    QualificationComparisonRepository,
)
from sentinelforge.storage.repositories.release_qualification_repository import (
    ReleaseQualificationRepository,
)
from sentinelforge.storage.repositories.run_repository import RunRepository


class QualificationComparator:
    """Compare two completed qualification runs."""

    def __init__(
        self,
        *,
        repository: ReleaseQualificationRepository | None = None,
        comparison_repository: QualificationComparisonRepository | None = None,
        audit_repository: RunRepository | None = None,
    ) -> None:
        self.repository = repository or ReleaseQualificationRepository()
        self.comparison_repository = comparison_repository or QualificationComparisonRepository()
        self.audit_repository = audit_repository or RunRepository()

    def compare(
        self,
        connection: sqlite3.Connection,
        *,
        previous_qualification_run_id: str,
        current_qualification_run_id: str,
        persist: bool = True,
    ) -> QualificationComparison:
        """Compare two qualification runs and optionally persist the result."""
        previous = self.repository.get_run(connection, previous_qualification_run_id)
        current = self.repository.get_run(connection, current_qualification_run_id)
        if previous.decision is None or current.decision is None:
            msg = "Both qualification runs must have terminal decisions"
            raise QualificationComparisonError(msg)
        previous_rules = {
            rule.rule_id: rule
            for rule in self.repository.list_rule_results(connection, previous.qualification_run_id)
        }
        current_rules = {
            rule.rule_id: rule
            for rule in self.repository.list_rule_results(connection, current.qualification_run_id)
        }
        previous_inputs = {
            f"{item.input_type}:{item.source_id}": item.source_hash
            for item in self.repository.list_inputs(connection, previous.qualification_run_id)
        }
        current_inputs = {
            f"{item.input_type}:{item.source_id}": item.source_hash
            for item in self.repository.list_inputs(connection, current.qualification_run_id)
        }

        changed_rules = sorted(
            rule_id
            for rule_id in set(previous_rules) | set(current_rules)
            if previous_rules.get(rule_id) is None
            or current_rules.get(rule_id) is None
            or previous_rules[rule_id].result_fingerprint
            != current_rules[rule_id].result_fingerprint
        )
        changed_inputs = sorted(
            input_id
            for input_id in set(previous_inputs) | set(current_inputs)
            if previous_inputs.get(input_id) != current_inputs.get(input_id)
        )
        previous_failures = _failure_ids(previous_rules)
        current_failures = _failure_ids(current_rules)
        added_failures = sorted(current_failures - previous_failures)
        resolved_failures = sorted(previous_failures - current_failures)

        status, severity = _comparison_status(
            previous_decision=previous.decision,
            current_decision=current.decision,
            same_profile=(
                previous.profile_id == current.profile_id
                and previous.profile_version == current.profile_version
            ),
            added_failures=added_failures,
            resolved_failures=resolved_failures,
            current_rules=current_rules,
            changed_rules=changed_rules,
            changed_inputs=changed_inputs,
        )
        comparison = QualificationComparison(
            comparison_id=generate_qualification_comparison_id(),
            previous_qualification_run_id=previous.qualification_run_id,
            current_qualification_run_id=current.qualification_run_id,
            status=status,
            severity=severity,
            previous_decision=previous.decision,
            current_decision=current.decision,
            changed_rules=changed_rules,
            added_failures=added_failures,
            resolved_failures=resolved_failures,
            changed_inputs=changed_inputs,
            created_at=utc_now(),
            content_hash="sha256:" + "0" * 64,
        )
        comparison = comparison.model_copy(
            update={"content_hash": comparison_content_hash(comparison)}
        )
        if persist:
            self.comparison_repository.create(connection, comparison)
            self._audit(connection, comparison)
        return comparison

    def _audit(self, connection: sqlite3.Connection, comparison: QualificationComparison) -> None:
        if comparison.status is not QualificationComparisonStatus.DEGRADATION:
            return
        self.audit_repository.record_audit_event(
            connection,
            event_type=AuditEventType.RELEASE_QUALIFICATION_DEGRADATION,
            severity=(
                Severity.CRITICAL
                if comparison.severity is QualificationComparisonSeverity.CRITICAL
                else Severity.WARNING
            ),
            message="Release qualification degradation detected.",
            details={
                "comparison_id": comparison.comparison_id,
                "previous_qualification_run_id": comparison.previous_qualification_run_id,
                "current_qualification_run_id": comparison.current_qualification_run_id,
                "severity": comparison.severity.value,
            },
        )


def _failure_ids(rules: Mapping[str, QualificationRuleResult]) -> set[str]:
    failures: set[str] = set()
    for rule_id, rule in rules.items():
        if rule.status in {
            QualificationRuleStatus.FAILED,
            QualificationRuleStatus.ERROR,
            QualificationRuleStatus.REVIEW,
        }:
            failures.add(rule_id)
    return failures


def _comparison_status(
    *,
    previous_decision: ReleaseQualificationDecision,
    current_decision: ReleaseQualificationDecision,
    same_profile: bool,
    added_failures: list[str],
    resolved_failures: list[str],
    current_rules: Mapping[str, QualificationRuleResult],
    changed_rules: list[str],
    changed_inputs: list[str],
) -> tuple[QualificationComparisonStatus, QualificationComparisonSeverity]:
    if not same_profile:
        return (
            QualificationComparisonStatus.INCOMPARABLE,
            QualificationComparisonSeverity.WARNING,
        )
    previous_rank = _decision_rank(previous_decision)
    current_rank = _decision_rank(current_decision)
    if current_rank > previous_rank or added_failures:
        return QualificationComparisonStatus.DEGRADATION, _degradation_severity(
            added_failures,
            current_rules,
            current_decision,
        )
    if current_rank < previous_rank or resolved_failures:
        return QualificationComparisonStatus.IMPROVEMENT, QualificationComparisonSeverity.INFO
    if changed_rules or changed_inputs:
        return QualificationComparisonStatus.NO_CHANGE, QualificationComparisonSeverity.INFO
    return QualificationComparisonStatus.NO_CHANGE, QualificationComparisonSeverity.NONE


def _degradation_severity(
    added_failures: list[str],
    current_rules: Mapping[str, QualificationRuleResult],
    current_decision: ReleaseQualificationDecision,
) -> QualificationComparisonSeverity:
    if current_decision in {
        ReleaseQualificationDecision.REJECTED,
        ReleaseQualificationDecision.ERROR,
    }:
        return QualificationComparisonSeverity.CRITICAL
    for rule_id in added_failures:
        rule = current_rules.get(rule_id)
        if rule is None:
            continue
        if rule.severity in {
            QualificationRuleSeverity.CRITICAL,
            QualificationRuleSeverity.BLOCKING,
        }:
            return QualificationComparisonSeverity.CRITICAL
    return QualificationComparisonSeverity.WARNING


def _decision_rank(decision: ReleaseQualificationDecision) -> int:
    ranks = {
        ReleaseQualificationDecision.QUALIFIED: 0,
        ReleaseQualificationDecision.REQUIRES_REVIEW: 1,
        ReleaseQualificationDecision.REJECTED: 2,
        ReleaseQualificationDecision.ERROR: 3,
    }
    return ranks[decision]
