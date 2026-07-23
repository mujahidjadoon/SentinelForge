"""Canonical request fingerprinting for human approvals."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sentinelforge.models.enums import ToolRiskLevel
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical

FINGERPRINT_PREFIX = "sha256:"


@dataclass(frozen=True)
class ApprovalFingerprintInput:
    """Immutable approval scope included in the request fingerprint."""

    agent_id: str
    tool_name: str
    tool_version: str
    normalized_arguments: JsonObject
    original_tool_call_id: str
    policy_decision_id: str
    risk_level: ToolRiskLevel | str
    resolved_relative_path: str | None = None

    def canonical_payload(self) -> JsonObject:
        """Return JSON-compatible canonical content for hashing."""
        risk = (
            self.risk_level.value
            if isinstance(self.risk_level, ToolRiskLevel)
            else self.risk_level
        )
        payload: JsonObject = {
            "agent_id": self.agent_id,
            "tool_name": self.tool_name,
            "tool_version": self.tool_version,
            "normalized_arguments": self.normalized_arguments,
            "original_tool_call_id": self.original_tool_call_id,
            "policy_decision_id": self.policy_decision_id,
            "risk_level": risk,
            "resolved_relative_path": self.resolved_relative_path,
        }
        ensure_json_compatible(payload, field_name="approval fingerprint payload")
        return payload


def compute_approval_fingerprint(value: ApprovalFingerprintInput) -> str:
    """Return a deterministic SHA-256 fingerprint label for an approval scope."""
    canonical = json_dumps_canonical(value.canonical_payload())
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{FINGERPRINT_PREFIX}{digest}"


def is_valid_fingerprint(value: str) -> bool:
    """Return true when a value has the documented SHA-256 fingerprint shape."""
    if not value.startswith(FINGERPRINT_PREFIX):
        return False
    hex_part = value.removeprefix(FINGERPRINT_PREFIX)
    return len(hex_part) == 64 and all(character in "0123456789abcdef" for character in hex_part)
