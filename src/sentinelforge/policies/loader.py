"""Typed YAML loader for deterministic policy sets."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import PolicySettings
from sentinelforge.exceptions import PolicyConfigurationError, PolicyValidationError
from sentinelforge.models.json import ensure_json_compatible, json_dumps_canonical
from sentinelforge.policies.models import PolicySet


@dataclass(frozen=True)
class LoadedPolicySet:
    """A strictly validated policy set plus source metadata."""

    policy_set: PolicySet
    content_hash: str
    source_path: str


def load_policy_set(settings: PolicySettings, project_root: Path) -> LoadedPolicySet:
    """Load and validate the configured project-local policy file."""
    policy_path = validate_project_path(
        settings.policy_file,
        project_root,
        purpose="policies.policy_file",
        writable=False,
    )
    loaded = load_policy_set_from_path(policy_path, project_root)
    if len(loaded.policy_set.rules) > settings.maximum_rules:
        msg = f"Policy set exceeds maximum rule count of {settings.maximum_rules}"
        raise PolicyValidationError(msg)
    return loaded


def load_policy_set_from_path(policy_path: Path, project_root: Path) -> LoadedPolicySet:
    """Load and validate a specific project-local policy file."""
    resolved = validate_project_path(
        policy_path,
        project_root,
        purpose="policy file",
        writable=False,
    )
    if not resolved.is_file():
        msg = f"Policy file not found: {_safe_source_path(resolved, project_root)}"
        raise PolicyConfigurationError(msg)
    if resolved.suffix.lower() not in {".yaml", ".yml"}:
        msg = "Policy file must use a .yaml or .yml extension"
        raise PolicyConfigurationError(msg)
    try:
        payload = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        msg = f"Policy YAML is invalid: {_safe_source_path(resolved, project_root)}"
        raise PolicyConfigurationError(msg) from exc
    except OSError as exc:
        msg = f"Could not read policy file: {_safe_source_path(resolved, project_root)}"
        raise PolicyConfigurationError(msg) from exc
    if not isinstance(payload, dict):
        msg = "Policy file must contain a mapping"
        raise PolicyValidationError(msg)
    policy_payload = payload.get("policy_set")
    if not isinstance(policy_payload, dict):
        msg = "Policy file must contain a policy_set object"
        raise PolicyValidationError(msg)
    try:
        ensure_json_compatible(policy_payload, field_name="policy_set")
        policy_set = PolicySet.model_validate(policy_payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Policy validation failed: {exc}"
        raise PolicyValidationError(msg) from exc
    return LoadedPolicySet(
        policy_set=policy_set,
        content_hash=hash_policy_payload(policy_payload),
        source_path=_safe_source_path(resolved, project_root),
    )


def hash_policy_payload(policy_payload: dict[str, Any]) -> str:
    """Return a stable SHA-256 hash for canonical policy content."""
    canonical = json_dumps_canonical(policy_payload)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _safe_source_path(path: Path, project_root: Path) -> str:
    try:
        return str(path.resolve(strict=False).relative_to(project_root.resolve(strict=False)))
    except ValueError:
        return path.name
