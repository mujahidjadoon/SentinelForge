"""Reusable strict Pydantic model primitives."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TypeAlias

from pydantic import BaseModel, ConfigDict, Field, field_validator

SAFE_IDENTIFIER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")
SAFE_IDENTIFIER_DESCRIPTION = (
    "lowercase letters, digits, dot, underscore, colon, and hyphen; "
    "must start with a lowercase letter or digit; maximum length 128"
)
JsonPrimitive: TypeAlias = str | int | float | bool | None
# Python 3.11 and Pydantic v2 do not handle implicit recursive aliases reliably.
# SentinelForge therefore uses object at the type boundary and enforces the
# recursive JSON contract with explicit validators in sentinelforge.models.json.
JsonValue: TypeAlias = object
JsonObject: TypeAlias = dict[str, JsonValue]


def utc_now() -> datetime:
    """Return a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def parse_utc_datetime(value: object, *, field_name: str) -> datetime:
    """Parse or normalize a timezone-aware datetime to UTC."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            msg = f"{field_name} must be an ISO-8601 datetime"
            raise ValueError(msg) from exc
    else:
        msg = f"{field_name} must be a timezone-aware datetime"
        raise TypeError(msg)

    if parsed.tzinfo is None:
        msg = f"{field_name} must be timezone-aware"
        raise ValueError(msg)
    return parsed.astimezone(UTC)


def validate_safe_identifier(value: str, *, field_name: str) -> str:
    """Validate a stable identifier that is safe for logs and SQLite keys."""
    normalized = value.strip()
    if not normalized:
        msg = f"{field_name} must not be empty"
        raise ValueError(msg)
    if not SAFE_IDENTIFIER_PATTERN.fullmatch(normalized):
        msg = f"{field_name} must use {SAFE_IDENTIFIER_DESCRIPTION}"
        raise ValueError(msg)
    return normalized


class SentinelBaseModel(BaseModel):
    """Strict immutable base model with forbidden unknown fields."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_assignment=True,
    )


class TimestampedModel(SentinelBaseModel):
    """Base model for records that need UTC timestamp normalization."""

    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("created_at")
    @classmethod
    def require_utc(cls, value: datetime) -> datetime:
        """Require timezone-aware timestamps and normalize them to UTC."""
        if value.tzinfo is None:
            msg = "created_at must be timezone-aware"
            raise ValueError(msg)
        return value.astimezone(UTC)
