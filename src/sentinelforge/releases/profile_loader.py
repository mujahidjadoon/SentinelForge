"""Strict local release-profile loading for Phase 7."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ValidationError

from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    PathSecurityError,
    ReleaseConfigurationError,
    ReleaseProfileInvalidError,
    ReleaseProfileNotFoundError,
)
from sentinelforge.models.common import JsonObject
from sentinelforge.releases.fingerprints import content_hash_for_loaded_profile_payload
from sentinelforge.releases.models import ReleaseProfile

MAX_RELEASE_PROFILE_BYTES = 1_048_576


@dataclass(frozen=True)
class LoadedReleaseProfile:
    """Validated release profile plus source metadata."""

    profile: ReleaseProfile
    source_path: Path
    source_path_display: str
    content_hash: str


class ReleaseProfileLoader:
    """Load local release profiles without executing anything."""

    def __init__(self, settings: SentinelForgeSettings) -> None:
        self.settings = settings
        if not settings.releases.enabled:
            msg = "Release qualification is disabled by configuration."
            raise ReleaseConfigurationError(msg)

    def list_profile_files(self) -> list[Path]:
        """Return release profile files in deterministic order."""
        root = self.settings.releases.profiles_root
        if not root.exists():
            return []
        return sorted(
            path
            for path in root.iterdir()
            if path.is_file() and path.suffix.lower() in {".json", ".yaml", ".yml"}
        )

    def load_profile_path(self, path: str | Path) -> LoadedReleaseProfile:
        """Load one release profile by explicit project-local path."""
        resolved = self._resolve_profile_path(path)
        if not resolved.is_file():
            msg = f"Release profile not found: {_display_path(resolved, self.settings)}"
            raise ReleaseProfileNotFoundError(msg)
        payload = _load_mapping(resolved)
        content_hash = content_hash_for_loaded_profile_payload(payload)
        declared_hash = payload.get("content_hash")
        if declared_hash is not None and declared_hash != content_hash:
            msg = "Release profile content_hash does not match file contents"
            raise ReleaseProfileInvalidError(msg)
        try:
            profile = ReleaseProfile.model_validate({**payload, "content_hash": content_hash})
        except (TypeError, ValidationError, ValueError) as exc:
            msg = f"Release profile validation failed: {resolved.name}: {exc}"
            raise ReleaseProfileInvalidError(msg) from exc
        if len(profile.rules) > self.settings.releases.maximum_rules_per_profile:
            msg = "Release profile exceeds maximum_rules_per_profile"
            raise ReleaseProfileInvalidError(msg)
        return LoadedReleaseProfile(
            profile=profile,
            source_path=resolved,
            source_path_display=_display_path(resolved, self.settings),
            content_hash=content_hash,
        )

    def load_profile_id(self, profile_id: str) -> LoadedReleaseProfile:
        """Load a profile by ID from the configured release profile root."""
        for suffix in (".yaml", ".yml", ".json"):
            candidate = self.settings.releases.profiles_root / f"{profile_id}{suffix}"
            if candidate.is_file():
                return self.load_profile_path(candidate)
        msg = f"Release profile not found: {profile_id}"
        raise ReleaseProfileNotFoundError(msg)

    def load_profile_reference(self, profile_id_or_path: str | Path) -> LoadedReleaseProfile:
        """Load a release profile by ID or local path."""
        text = str(profile_id_or_path)
        if text.endswith((".yaml", ".yml", ".json")) or "/" in text:
            return self.load_profile_path(profile_id_or_path)
        return self.load_profile_id(text)

    def _resolve_profile_path(self, path: str | Path) -> Path:
        raw = Path(path)
        try:
            resolved = validate_project_path(
                raw,
                self.settings.project_root,
                purpose="release profile",
                writable=False,
            )
        except PathSecurityError:
            if raw.is_absolute() or any(part == ".." for part in raw.parts):
                raise
            resolved = validate_project_path(
                self.settings.releases.profiles_root / raw,
                self.settings.project_root,
                purpose="release profile",
                writable=False,
            )
        if resolved.suffix.lower() not in {".json", ".yaml", ".yml"}:
            msg = "release profile files must be .json, .yaml, or .yml"
            raise PathSecurityError(msg)
        try:
            resolved.relative_to(self.settings.releases.profiles_root)
        except ValueError as exc:
            msg = "release profiles must live under releases.profiles_root"
            raise PathSecurityError(msg) from exc
        if resolved.exists():
            return resolved.resolve(strict=True)
        return resolved


def _load_mapping(path: Path) -> JsonObject:
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"Could not read release profile metadata: {path.name}"
        raise ReleaseProfileInvalidError(msg) from exc
    if size > MAX_RELEASE_PROFILE_BYTES:
        msg = "Release profile exceeds maximum size"
        raise ReleaseProfileInvalidError(msg)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"Could not read release profile: {path.name}"
        raise ReleaseProfileInvalidError(msg) from exc
    try:
        if path.suffix.lower() == ".json":
            payload: Any = json.loads(text)
        else:
            payload = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        msg = f"Release profile is not valid {path.suffix.lower().lstrip('.')}: {path.name}"
        raise ReleaseProfileInvalidError(msg) from exc
    if not isinstance(payload, dict):
        msg = "Release profile must contain a mapping"
        raise ReleaseProfileInvalidError(msg)
    return cast(JsonObject, payload)


def _display_path(path: Path, settings: SentinelForgeSettings) -> str:
    try:
        return str(path.relative_to(settings.project_root))
    except ValueError:
        return path.name

