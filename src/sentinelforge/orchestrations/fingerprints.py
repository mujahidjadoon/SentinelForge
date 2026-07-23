"""Canonical fingerprints for Phase 8 orchestration."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from sentinelforge.models.json import json_dumps_canonical

DYNAMIC_KEYS = {
    "agent_message_id",
    "agent_task_id",
    "attempt_id",
    "completed_at",
    "content_hash",
    "created_at",
    "duration_ms",
    "orchestration_event_id",
    "orchestration_result_id",
    "orchestration_run_id",
    "started_at",
}


def canonical_hash(value: object) -> str:
    """Return a canonical sha256 hash for JSON-compatible data."""
    encoded = json_dumps_canonical(_drop_dynamic(value)).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def canonical_json(value: object, *, indent: int | None = None) -> str:
    """Return deterministic JSON for persistence and display."""
    return json.dumps(
        _drop_dynamic(value),
        allow_nan=False,
        sort_keys=True,
        separators=None if indent is not None else (",", ":"),
        indent=indent,
    )


def content_hash_for_loaded_payload(payload: Mapping[str, object]) -> str:
    """Hash a loaded profile or workflow payload excluding declared content_hash."""
    normalized = dict(payload)
    normalized.pop("content_hash", None)
    return canonical_hash(normalized)


def _drop_dynamic(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _drop_dynamic(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in DYNAMIC_KEYS
        }
    if isinstance(value, list | tuple):
        return [_drop_dynamic(item) for item in value]
    return value

