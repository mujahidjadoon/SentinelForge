"""Centralized safe metadata handling for structured traces."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from sentinelforge.config.models import TracingSettings
from sentinelforge.exceptions import TraceSizeLimitError
from sentinelforge.models.json import JsonObject

REDACTED = "[REDACTED]"
TRUNCATED = "[TRUNCATED]"
MAX_SAFE_OBJECT_SUMMARY_LENGTH = 120
SECRET_KEY_PATTERNS = (
    "password",
    "secret",
    "token",
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
)
SECRET_TEXT_PATTERN = re.compile(
    r"\b(password|secret|token|api[_-]?key|authorization|cookie|credential|"
    r"private[_-]?key|access[_-]?key)\b\s*[:=]\s*[^,\s;}]+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SanitizerLimits:
    """Effective trace sanitization limits."""

    max_event_message_length: int = 500
    max_attribute_depth: int = 5
    max_attribute_items: int = 100
    max_attribute_json_bytes: int = 16_384

    @classmethod
    def from_settings(cls, settings: TracingSettings) -> SanitizerLimits:
        """Build limits from typed application tracing settings."""
        return cls(
            max_event_message_length=settings.max_event_message_length,
            max_attribute_depth=settings.max_attribute_depth,
            max_attribute_items=settings.max_attribute_items,
            max_attribute_json_bytes=settings.max_attribute_json_bytes,
        )


class TraceSanitizer:
    """Sanitize trace messages and attributes before persistence/export."""

    def __init__(self, limits: SanitizerLimits | None = None) -> None:
        self.limits = limits or SanitizerLimits()

    def sanitize_message(self, message: object) -> str:
        """Convert a message into a bounded safe string."""
        if not isinstance(message, str):
            message = str(message)
        return _truncate(_redact_secret_text(message), self.limits.max_event_message_length)

    def sanitize_error(self, error: object) -> str:
        """Return safe exception metadata without arguments or stack trace."""
        if isinstance(error, BaseException):
            detail = _truncate(_redact_secret_text(str(error)), 160)
            if not detail:
                return error.__class__.__name__
            return f"{error.__class__.__name__}: {detail}"
        return _truncate(_redact_secret_text(str(error)), 200)

    def sanitize_attributes(self, attributes: Mapping[str, Any] | None) -> JsonObject:
        """Return a sanitized JSON object copy that does not mutate the caller input."""
        sanitized = self._sanitize_value(attributes or {}, depth=0, key_hint=None)
        if not isinstance(sanitized, dict):
            sanitized = {"value": sanitized}
        encoded = json.dumps(sanitized, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > self.limits.max_attribute_json_bytes:
            msg = "trace attributes exceed configured serialized-size limit"
            raise TraceSizeLimitError(msg)
        return cast(JsonObject, sanitized)

    def _sanitize_value(self, value: Any, *, depth: int, key_hint: str | None) -> object:
        if key_hint is not None and _is_secret_key(key_hint):
            return REDACTED
        if depth >= self.limits.max_attribute_depth:
            return TRUNCATED
        if value is None or isinstance(value, bool | int):
            return value
        if isinstance(value, float):
            if value.is_integer():
                return int(value)
            return value if abs(value) != float("inf") and not value != value else str(value)
        if isinstance(value, str):
            return _truncate(_redact_secret_text(value), self.limits.max_event_message_length)
        if isinstance(value, Mapping):
            result: dict[str, object] = {}
            for index, key in enumerate(sorted(value, key=lambda item: str(item))):
                if index >= self.limits.max_attribute_items:
                    result["_truncated"] = True
                    break
                safe_key = _truncate(str(key), 128)
                result[safe_key] = self._sanitize_value(
                    value[key],
                    depth=depth + 1,
                    key_hint=safe_key,
                )
            return result
        if isinstance(value, list | tuple):
            values: list[object] = []
            for index, item in enumerate(value):
                if index >= self.limits.max_attribute_items:
                    values.append(TRUNCATED)
                    break
                values.append(self._sanitize_value(item, depth=depth + 1, key_hint=None))
            return values
        if isinstance(value, set | frozenset):
            values = sorted(value, key=lambda item: repr(item))
            return self._sanitize_value(values, depth=depth, key_hint=key_hint)
        if isinstance(value, Path):
            return {"type": "Path", "name": value.name}
        if callable(value) or isinstance(value, type):
            return {"type": type(value).__name__}
        if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
            return {"type": type(value).__name__}
        return {
            "type": type(value).__name__,
            "summary": _truncate(repr(value), MAX_SAFE_OBJECT_SUMMARY_LENGTH),
        }


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(pattern in lowered for pattern in SECRET_KEY_PATTERNS)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - len(TRUNCATED))] + TRUNCATED


def _redact_secret_text(value: str) -> str:
    return SECRET_TEXT_PATTERN.sub(
        lambda match: f"{match.group(1)}={REDACTED}",
        value,
    )
