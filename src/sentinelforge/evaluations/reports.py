"""Deterministic report generation for Phase 6 evaluations."""

from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.fingerprints import canonical_hash, canonical_json
from sentinelforge.exceptions import EvaluationReportError
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.evaluation_repository import EvaluationRepository


@dataclass(frozen=True)
class EvaluationReportPaths:
    """Paths to generated evaluation reports."""

    json_path: Path
    markdown_path: Path
    report_hash: str


class EvaluationReportWriter:
    """Write deterministic JSON and Markdown evaluation reports."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: EvaluationRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or EvaluationRepository()

    def write(
        self,
        evaluation_run_id: str,
        *,
        overwrite: bool = False,
    ) -> EvaluationReportPaths:
        """Write report files for one persisted evaluation run."""
        report_data = self.report_data(evaluation_run_id)
        report_hash = canonical_hash(report_data)
        data_with_hash = {**report_data, "report_hash": report_hash}
        root = self.settings.evaluations.reports_root
        root.mkdir(parents=True, exist_ok=True)
        json_path = root / f"{evaluation_run_id}.json"
        markdown_path = root / f"{evaluation_run_id}.md"
        if not overwrite and (json_path.exists() or markdown_path.exists()):
            return EvaluationReportPaths(
                json_path=json_path,
                markdown_path=markdown_path,
                report_hash=report_hash,
            )
        _atomic_write(json_path, canonical_json(data_with_hash, indent=2) + "\n")
        _atomic_write(markdown_path, _markdown(data_with_hash))
        return EvaluationReportPaths(
            json_path=json_path,
            markdown_path=markdown_path,
            report_hash=report_hash,
        )

    def report_data(self, evaluation_run_id: str) -> dict[str, object]:
        """Build deterministic report data for one persisted evaluation run."""
        try:
            with self._connection() as connection:
                run = self.repository.get_evaluation_run(connection, evaluation_run_id)
                cases = self.repository.list_case_results(connection, evaluation_run_id)
                trace_events = self.repository.list_evaluation_trace_events(
                    connection,
                    evaluation_run_id,
                )
                comparisons = [
                    comparison
                    for comparison in self.repository.list_regression_comparisons(
                        connection,
                        limit=200,
                    )
                    if comparison.current_evaluation_run_id == evaluation_run_id
                ]
        except Exception as exc:
            msg = f"Could not build evaluation report: {evaluation_run_id}"
            raise EvaluationReportError(msg) from exc
        failures = [
            {
                "test_case_id": case.test_case_id,
                "outcome": case.outcome.value,
                "assertions": [
                    {
                        "assertion_id": assertion.assertion_id,
                        "assertion_type": assertion.assertion_type.value,
                        "status": assertion.status.value,
                        "message": assertion.message,
                        "evidence_references": assertion.evidence_references,
                    }
                    for assertion in case.assertion_results
                    if assertion.status.value in {"FAILED", "ERROR"}
                ],
            }
            for case in cases
            if case.outcome.value in {"FAIL", "ERROR", "BLOCKED"}
        ]
        return {
            "evaluation": run.model_dump(mode="json"),
            "suite": {
                "suite_id": run.suite_id,
                "suite_version": run.suite_version,
                "suite_hash": run.metadata.get("suite_hash"),
            },
            "datasets": run.metadata.get("datasets", []),
            "configuration_fingerprint": run.configuration_fingerprint,
            "environment_fingerprint": run.environment_fingerprint,
            "case_summary": [
                {
                    "case_result_id": case.case_result_id,
                    "test_case_id": case.test_case_id,
                    "run_id": case.run_id,
                    "trace_id": case.trace_id,
                    "outcome": case.outcome.value,
                    "status": case.status.value,
                    "result_fingerprint": case.result_fingerprint,
                    "passed_count": case.passed_count,
                    "failed_count": case.failed_count,
                    "error_count": case.error_count,
                }
                for case in cases
            ],
            "assertion_summary": {
                "total": run.total_assertions,
                "passed": run.passed_assertions,
                "failed": run.failed_assertions,
                "errors": run.error_assertions,
            },
            "failures": failures,
            "errors": [item for item in failures if item["outcome"] == "ERROR"],
            "blocked_cases": [item for item in failures if item["outcome"] == "BLOCKED"],
            "evidence_references": sorted(
                {
                    reference
                    for case in cases
                    for assertion in case.assertion_results
                    for reference in assertion.evidence_references
                }
            ),
            "baseline": {"baseline_id": run.baseline_id},
            "regression": [
                comparison.model_dump(mode="json")
                for comparison in sorted(
                    comparisons,
                    key=lambda item: item.regression_comparison_id,
                )
            ],
            "evaluation_trace": [
                event.model_dump(mode="json")
                for event in sorted(trace_events, key=lambda item: item.sequence_number)
            ],
            "limitations": [
                "Deterministic assertions only.",
                "No LLM-as-judge evaluation.",
                "No cloud evaluation service or automatic release blocking.",
                "Reports contain compact evidence references, not full evidence content.",
            ],
        }

    def _connection(self) -> AbstractContextManager[sqlite3.Connection]:
        return DatabaseManager.from_settings(self.settings).connection()


def _atomic_write(path: Path, content: str) -> None:
    temp_path = path.with_name(f".{path.name}.tmp")
    try:
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(path)
    except OSError as exc:
        msg = f"Could not write evaluation report: {path.name}"
        raise EvaluationReportError(msg) from exc


def _markdown(data: dict[str, object]) -> str:
    evaluation = data["evaluation"]
    if not isinstance(evaluation, dict):
        raise EvaluationReportError("Report evaluation payload is malformed")
    cases = data["case_summary"]
    if not isinstance(cases, list):
        raise EvaluationReportError("Report case summary is malformed")
    lines = [
        f"# Evaluation Report: {evaluation['evaluation_run_id']}",
        "",
        f"- Suite: `{evaluation['suite_id']}@{evaluation['suite_version']}`",
        f"- Status: `{evaluation['status']}`",
        f"- Outcome: `{evaluation['outcome']}`",
        f"- Score: `{evaluation['score']:.2f}`",
        f"- Baseline: `{evaluation.get('baseline_id') or ''}`",
        f"- Report Hash: `{data['report_hash']}`",
        "",
        "## Cases",
        "",
        "| Case | Outcome | Run | Trace | Fingerprint |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in cases:
        if isinstance(item, dict):
            lines.append(
                "| "
                f"{item['test_case_id']} | {item['outcome']} | "
                f"{item.get('run_id') or ''} | {item.get('trace_id') or ''} | "
                f"{item['result_fingerprint']} |"
            )
    lines.extend(["", "## Limitations", ""])
    limitations = data["limitations"]
    if isinstance(limitations, list):
        for limitation in limitations:
            lines.append(f"- {limitation}")
    return "\n".join(lines) + "\n"
