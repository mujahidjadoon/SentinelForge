"""Strict local dataset and suite loading for Phase 6 evaluations."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ValidationError

from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.evaluations.fingerprints import content_hash_for_loaded_payload
from sentinelforge.evaluations.models import EvaluationDataset, EvaluationSuite
from sentinelforge.exceptions import (
    EvaluationConfigurationError,
    EvaluationDatasetNotFoundError,
    EvaluationDatasetValidationError,
    EvaluationSuiteNotFoundError,
    EvaluationSuiteValidationError,
    PathSecurityError,
)
from sentinelforge.models.common import JsonObject

MAX_EVALUATION_RESOURCE_BYTES = 1_048_576


@dataclass(frozen=True)
class LoadedEvaluationDataset:
    """Validated dataset plus source metadata."""

    dataset: EvaluationDataset
    source_path: Path
    source_path_display: str
    content_hash: str


@dataclass(frozen=True)
class LoadedEvaluationSuite:
    """Validated suite plus resolved dataset files."""

    suite: EvaluationSuite
    source_path: Path
    source_path_display: str
    content_hash: str
    datasets: list[LoadedEvaluationDataset]


class EvaluationLoader:
    """Load local evaluation datasets and suites without executing them."""

    def __init__(self, settings: SentinelForgeSettings) -> None:
        self.settings = settings
        if not settings.evaluations.enabled:
            msg = "Evaluation engine is disabled by configuration."
            raise EvaluationConfigurationError(msg)

    def list_dataset_files(self) -> list[Path]:
        """Return dataset files in deterministic order."""
        return _list_resource_files(self.settings.evaluations.datasets_root)

    def list_suite_files(self) -> list[Path]:
        """Return suite files in deterministic order."""
        return _list_resource_files(self.settings.evaluations.suites_root)

    def load_dataset_path(self, path: str | Path) -> LoadedEvaluationDataset:
        """Load one dataset file by project-relative or absolute local path."""
        resolved = self._resolve_resource_path(
            path,
            purpose="evaluation dataset",
            default_root=self.settings.evaluations.datasets_root,
        )
        if not resolved.is_file():
            msg = f"Evaluation dataset not found: {_display_path(resolved, self.settings)}"
            raise EvaluationDatasetNotFoundError(msg)
        payload = _load_mapping(
            resolved,
            "Evaluation dataset",
            EvaluationDatasetValidationError,
        )
        content_hash = content_hash_for_loaded_payload(payload)
        declared_hash = payload.get("content_hash")
        if declared_hash is not None and declared_hash != content_hash:
            msg = "Evaluation dataset content_hash does not match file contents"
            raise EvaluationDatasetValidationError(msg)
        try:
            dataset = EvaluationDataset.model_validate({**payload, "content_hash": content_hash})
        except (TypeError, ValidationError, ValueError) as exc:
            msg = f"Evaluation dataset validation failed: {resolved.name}: {exc}"
            raise EvaluationDatasetValidationError(msg) from exc
        return LoadedEvaluationDataset(
            dataset=dataset,
            source_path=resolved,
            source_path_display=_display_path(resolved, self.settings),
            content_hash=content_hash,
        )

    def load_suite_path(self, path: str | Path) -> LoadedEvaluationSuite:
        """Load one suite file and all referenced datasets."""
        resolved = self._resolve_resource_path(
            path,
            purpose="evaluation suite",
            default_root=self.settings.evaluations.suites_root,
        )
        if not resolved.is_file():
            msg = f"Evaluation suite not found: {_display_path(resolved, self.settings)}"
            raise EvaluationSuiteNotFoundError(msg)
        payload = _load_mapping(
            resolved,
            "Evaluation suite",
            EvaluationSuiteValidationError,
        )
        content_hash = content_hash_for_loaded_payload(payload)
        try:
            suite = EvaluationSuite.model_validate(payload)
        except (TypeError, ValidationError, ValueError) as exc:
            msg = f"Evaluation suite validation failed: {resolved.name}: {exc}"
            raise EvaluationSuiteValidationError(msg) from exc

        datasets = [
            self.load_dataset_path(reference)
            for reference in suite.dataset_references
        ]
        self._validate_suite_contents(suite, datasets)
        return LoadedEvaluationSuite(
            suite=suite,
            source_path=resolved,
            source_path_display=_display_path(resolved, self.settings),
            content_hash=content_hash,
            datasets=datasets,
        )

    def load_suite_id(self, suite_id: str) -> LoadedEvaluationSuite:
        """Load a suite by ID from the configured suite root."""
        for suffix in (".yaml", ".yml", ".json"):
            candidate = self.settings.evaluations.suites_root / f"{suite_id}{suffix}"
            if candidate.is_file():
                return self.load_suite_path(candidate)
        msg = f"Evaluation suite not found: {suite_id}"
        raise EvaluationSuiteNotFoundError(msg)

    def load_suite_reference(self, suite_id_or_path: str | Path) -> LoadedEvaluationSuite:
        """Load a suite by ID or by local path."""
        text = str(suite_id_or_path)
        if text.endswith((".yaml", ".yml", ".json")) or "/" in text:
            return self.load_suite_path(suite_id_or_path)
        return self.load_suite_id(text)

    def _resolve_resource_path(
        self,
        path: str | Path,
        *,
        purpose: str,
        default_root: Path,
    ) -> Path:
        raw = Path(path)
        try:
            resolved = validate_project_path(
                raw,
                self.settings.project_root,
                purpose=purpose,
                writable=False,
            )
        except PathSecurityError:
            if raw.is_absolute() or any(part == ".." for part in raw.parts):
                raise
            resolved = validate_project_path(
                default_root / raw,
                self.settings.project_root,
                purpose=purpose,
                writable=False,
            )
        if resolved.suffix.lower() not in {".json", ".yaml", ".yml"}:
            msg = f"{purpose} files must be .json, .yaml, or .yml"
            raise PathSecurityError(msg)
        if resolved.exists():
            strict = resolved.resolve(strict=True)
            try:
                strict.relative_to(self.settings.project_root)
            except ValueError as exc:
                msg = f"{purpose} resolves outside project root"
                raise PathSecurityError(msg) from exc
            return strict
        return resolved

    def _validate_suite_contents(
        self,
        suite: EvaluationSuite,
        datasets: list[LoadedEvaluationDataset],
    ) -> None:
        test_cases = [case for dataset in datasets for case in dataset.dataset.test_cases]
        if not test_cases:
            msg = "Evaluation suite contains no test cases"
            raise EvaluationSuiteValidationError(msg)
        if len(test_cases) > self.settings.evaluations.maximum_cases_per_suite:
            msg = "Evaluation suite exceeds maximum_cases_per_suite"
            raise EvaluationSuiteValidationError(msg)
        case_ids = [case.test_case_id for case in test_cases]
        if len(case_ids) != len(set(case_ids)):
            msg = "Evaluation suite contains duplicate test-case IDs"
            raise EvaluationSuiteValidationError(msg)
        for case in test_cases:
            if len(case.assertions) > self.settings.evaluations.maximum_assertions_per_case:
                msg = f"Test case exceeds maximum assertions: {case.test_case_id}"
                raise EvaluationSuiteValidationError(msg)
            timeout = case.timeout_ms or self.settings.evaluations.default_case_timeout_ms
            if timeout > self.settings.evaluations.maximum_case_timeout_ms:
                msg = f"Test case timeout exceeds maximum: {case.test_case_id}"
                raise EvaluationSuiteValidationError(msg)
        if suite.required_pass_rate < self.settings.evaluations.default_required_pass_rate:
            msg = "Evaluation suite required_pass_rate is below configured default"
            raise EvaluationSuiteValidationError(msg)


def _list_resource_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(
        path
        for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in {".json", ".yaml", ".yml"}
    )


def _load_mapping(
    path: Path,
    label: str,
    error_type: type[EvaluationDatasetValidationError] | type[EvaluationSuiteValidationError],
) -> JsonObject:
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"Could not read {label.lower()} metadata: {path.name}"
        raise error_type(msg) from exc
    if size > MAX_EVALUATION_RESOURCE_BYTES:
        msg = f"{label} exceeds maximum size"
        raise error_type(msg)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"Could not read {label.lower()}: {path.name}"
        raise error_type(msg) from exc
    try:
        if path.suffix.lower() == ".json":
            payload: Any = json.loads(text)
        else:
            payload = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        msg = f"{label} is not valid {path.suffix.lower().lstrip('.')}: {path.name}"
        raise error_type(msg) from exc
    if not isinstance(payload, dict):
        msg = f"{label} must contain a mapping"
        raise error_type(msg)
    return cast(JsonObject, payload)


def _display_path(path: Path, settings: SentinelForgeSettings) -> str:
    try:
        return str(path.relative_to(settings.project_root))
    except ValueError:
        return path.name
