"""Release qualification manifest and report generation."""

from __future__ import annotations

import json
import sqlite3
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    QualificationReportError,
)
from sentinelforge.models.json import JsonObject, ensure_json_compatible
from sentinelforge.releases.fingerprints import (
    canonical_hash,
    canonical_json,
    manifest_hash,
    manifest_payload,
)
from sentinelforge.releases.models import QualificationManifest
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.build_candidate_repository import (
    BuildCandidateRepository,
)
from sentinelforge.storage.repositories.release_profile_repository import ReleaseProfileRepository
from sentinelforge.storage.repositories.release_qualification_repository import (
    ReleaseQualificationRepository,
)


@dataclass(frozen=True)
class ReleaseReportPaths:
    """Paths to generated release qualification reports."""

    json_path: Path
    markdown_path: Path
    report_hash: str


@dataclass(frozen=True)
class ManifestVerification:
    """Manifest verification result."""

    manifest: QualificationManifest
    passed: bool
    message: str
    path: Path


class ReleaseManifestWriter:
    """Write and verify deterministic qualification manifests."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: ReleaseQualificationRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or ReleaseQualificationRepository()

    def write(
        self,
        manifest: QualificationManifest,
        payload: JsonObject,
        *,
        overwrite: bool = False,
    ) -> Path:
        """Write one immutable manifest file."""
        root = self.settings.releases.manifests_root
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{manifest.qualification_run_id}.manifest.json"
        if path.exists() and not overwrite:
            return path
        _atomic_write(path, canonical_json(payload, indent=2) + "\n", QualificationReportError)
        return path

    def ensure_file(self, qualification_run_id: str) -> Path:
        """Write the stored manifest payload to disk if the file is missing."""
        with self._connection() as connection:
            manifest = self.repository.get_manifest(connection, qualification_run_id)
            payload = self.repository.get_manifest_payload(connection, qualification_run_id)
        return self.write(manifest, payload)

    def verify(self, qualification_run_id: str) -> ManifestVerification:
        """Verify the stored manifest and the manifest file, if present."""
        with self._connection() as connection:
            manifest = self.repository.get_manifest(connection, qualification_run_id)
            payload = self.repository.get_manifest_payload(connection, qualification_run_id)
        expected_hash = manifest.manifest_hash
        stored_payload_hash = canonical_hash(
            {key: payload[key] for key in sorted(payload) if key != "manifest_hash"}
        )
        path = self.settings.releases.manifests_root / f"{qualification_run_id}.manifest.json"
        if stored_payload_hash != expected_hash:
            return ManifestVerification(manifest, False, "stored manifest hash mismatch", path)
        if not path.is_file():
            return ManifestVerification(manifest, False, "manifest file is missing", path)
        try:
            file_payload_raw: object = json.loads(path.read_text(encoding="utf-8"))
            ensure_json_compatible(file_payload_raw, field_name="manifest file")
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return ManifestVerification(manifest, False, "manifest file is invalid JSON", path)
        if not isinstance(file_payload_raw, dict):
            return ManifestVerification(
                manifest,
                False,
                "manifest file must contain an object",
                path,
            )
        file_payload = cast(JsonObject, file_payload_raw)
        file_hash = str(file_payload.get("manifest_hash", ""))
        recalculated = canonical_hash(
            {key: file_payload[key] for key in sorted(file_payload) if key != "manifest_hash"}
        )
        if file_hash != expected_hash or recalculated != expected_hash:
            return ManifestVerification(manifest, False, "manifest file hash mismatch", path)
        return ManifestVerification(manifest, True, "manifest integrity verified", path)

    def _connection(self) -> AbstractContextManager[sqlite3.Connection]:
        return DatabaseManager.from_settings(self.settings).connection()


class ReleaseReportWriter:
    """Write deterministic JSON and Markdown release reports."""

    def __init__(
        self,
        *,
        settings: SentinelForgeSettings,
        repository: ReleaseQualificationRepository | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository or ReleaseQualificationRepository()

    def write(
        self,
        qualification_run_id: str,
        *,
        overwrite: bool = False,
    ) -> ReleaseReportPaths:
        """Write report files for one qualification run."""
        report_data = self.report_data(qualification_run_id)
        report_hash = canonical_hash(report_data)
        data_with_hash = {**report_data, "report_hash": report_hash}
        root = self.settings.releases.reports_root
        root.mkdir(parents=True, exist_ok=True)
        json_path = root / f"{qualification_run_id}.json"
        markdown_path = root / f"{qualification_run_id}.md"
        if not overwrite and (json_path.exists() or markdown_path.exists()):
            return ReleaseReportPaths(json_path, markdown_path, report_hash)
        _atomic_write(
            json_path,
            canonical_json(data_with_hash, indent=2) + "\n",
            QualificationReportError,
        )
        _atomic_write(markdown_path, _markdown(data_with_hash), QualificationReportError)
        return ReleaseReportPaths(json_path, markdown_path, report_hash)

    def report_data(self, qualification_run_id: str) -> dict[str, object]:
        """Build deterministic report data for one persisted qualification run."""
        try:
            with self._connection() as connection:
                run = self.repository.get_run(connection, qualification_run_id)
                candidate = BuildCandidateRepository().get(connection, run.build_candidate_id)
                profile = ReleaseProfileRepository().get(
                    connection,
                    run.profile_id,
                    run.profile_version,
                )
                inputs = self.repository.list_inputs(connection, qualification_run_id)
                rules = self.repository.list_rule_results(connection, qualification_run_id)
                traces = self.repository.list_trace_events(connection, qualification_run_id)
                try:
                    manifest = self.repository.get_manifest(connection, qualification_run_id)
                except Exception:
                    manifest = None
        except Exception as exc:
            msg = f"Could not build release report: {qualification_run_id}"
            raise QualificationReportError(msg) from exc

        blocking = [
            rule.rule_id
            for rule in rules
            if rule.status.value in {"FAILED", "ERROR"}
            and rule.severity.value in {"BLOCKING", "CRITICAL"}
        ]
        review = [rule.rule_id for rule in rules if rule.status.value == "REVIEW"]
        return {
            "qualification": run.model_dump(mode="json"),
            "build_candidate": candidate.model_dump(
                mode="json",
                exclude={"metadata", "created_at"},
            ),
            "release_profile": {
                "profile_id": profile.profile_id,
                "version": profile.version,
                "content_hash": profile.content_hash,
                "required_suites": profile.required_suites,
                "required_pass_rate": profile.required_pass_rate,
                "allow_manual_review": profile.allow_manual_review,
                "fail_on_rule_error": profile.fail_on_rule_error,
            },
            "inputs": [item.model_dump(mode="json") for item in inputs],
            "rule_results": [item.model_dump(mode="json") for item in rules],
            "blocking_rules": blocking,
            "review_rules": review,
            "manifest": None if manifest is None else manifest.model_dump(mode="json"),
            "trace": [event.model_dump(mode="json") for event in traces],
            "limitations": [
                "Local deterministic qualification only.",
                "No deployment, publishing, Git mutation, cloud service, or external API.",
                "Manual review remains terminal and cannot convert blocking failures to qualified.",
                "Manifest hashes are local integrity records, not enterprise digital signatures.",
                (
                    "Reports contain compact references and hashes, not full evidence "
                    "or trace payloads."
                ),
            ],
        }

    def _connection(self) -> AbstractContextManager[sqlite3.Connection]:
        return DatabaseManager.from_settings(self.settings).connection()


def build_manifest_payload(manifest: QualificationManifest) -> JsonObject:
    """Return a persisted JSON manifest including its manifest hash."""
    payload = manifest_payload(manifest)
    computed = manifest_hash(payload)
    return {**payload, "manifest_hash": computed}


def _atomic_write(path: Path, content: str, error_type: type[Exception]) -> None:
    temp_path = path.with_name(f".{path.name}.tmp")
    try:
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(path)
    except OSError as exc:
        msg = f"Could not write release artifact: {path.name}"
        raise error_type(msg) from exc


def _markdown(data: dict[str, object]) -> str:
    qualification = data["qualification"]
    if not isinstance(qualification, dict):
        raise QualificationReportError("Report qualification payload is malformed")
    profile = data["release_profile"]
    if not isinstance(profile, dict):
        raise QualificationReportError("Report profile payload is malformed")
    lines = [
        f"# Release Qualification Report: {qualification['qualification_run_id']}",
        "",
        f"- Candidate: `{qualification['build_candidate_id']}`",
        f"- Profile: `{profile['profile_id']}@{profile['version']}`",
        f"- Decision: `{qualification.get('decision') or 'PENDING'}`",
        f"- Status: `{qualification['status']}`",
        f"- Qualification Hash: `{qualification.get('qualification_content_hash') or ''}`",
        f"- Report Hash: `{data['report_hash']}`",
        "",
        "## Rule Results",
        "",
        "| Rule | Type | Status | Severity | Message |",
        "| --- | --- | --- | --- | --- |",
    ]
    rule_results = data["rule_results"]
    if isinstance(rule_results, list):
        for item in rule_results:
            if isinstance(item, dict):
                lines.append(
                    "| "
                    f"{item['rule_id']} | {item['rule_type']} | {item['status']} | "
                    f"{item['severity']} | {item['message']} |"
                )
    lines.extend(["", "## Inputs", ""])
    inputs = data["inputs"]
    if isinstance(inputs, list):
        for item in inputs:
            if isinstance(item, dict):
                lines.append(
                    f"- `{item['input_type']}` `{item['source_id']}` `{item['source_hash']}`"
                )
    lines.extend(["", "## Limitations", ""])
    limitations = data["limitations"]
    if isinstance(limitations, list):
        for limitation in limitations:
            lines.append(f"- {limitation}")
    return "\n".join(lines) + "\n"
