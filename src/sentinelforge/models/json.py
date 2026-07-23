"""JSON-compatible value helpers for strict Pydantic models.

The recursive type alias is intentionally narrow. Pydantic and Python's type
system still require controlled runtime checks for recursion and NaN handling,
so this module centralizes the small amount of validation glue.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from sentinelforge.models.common import JsonObject, JsonValue

__all__ = ["JsonObject", "JsonValue", "ensure_json_compatible", "json_dumps_canonical"]


def ensure_json_compatible(value: JsonValue | None, *, field_name: str) -> JsonValue | None:
    """Reject values that cannot be serialized as strict JSON."""
    if not _is_json_compatible(value):
        msg = f"{field_name} must be JSON-compatible"
        raise ValueError(msg)
    try:
        json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        msg = f"{field_name} must be JSON-compatible"
        raise ValueError(msg) from exc
    return value


def json_dumps_canonical(value: JsonValue | None) -> str:
    """Serialize JSON-compatible data deterministically for storage comparison."""
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _is_json_compatible(value: object) -> bool:
    if value is None or isinstance(value, bool | str | int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(
            isinstance(key, str) and _is_json_compatible(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return all(_is_json_compatible(item) for item in value)
    return False
