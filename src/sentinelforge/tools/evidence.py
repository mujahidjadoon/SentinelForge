"""Evidence helper functions for controlled tools."""

from __future__ import annotations

import hashlib

from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import EvidenceType
from sentinelforge.models.json import JsonObject
from sentinelforge.tools.identifiers import generate_evidence_id
from sentinelforge.tools.models import ToolEvidence


def sha256_text(value: str) -> str:
    """Return a stable SHA-256 hash label for text content."""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def build_evidence(
    *,
    evidence_type: EvidenceType,
    source: str,
    reference: JsonObject,
    content: str | None,
    metadata: JsonObject,
) -> ToolEvidence:
    """Create a compact evidence reference without duplicating full content."""
    return ToolEvidence(
        evidence_id=generate_evidence_id(),
        evidence_type=evidence_type,
        source=source,
        reference=reference,
        content_hash=None if content is None else sha256_text(content),
        metadata=metadata,
        created_at=utc_now(),
    )
