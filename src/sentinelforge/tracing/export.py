"""Sanitized JSON export support for structured traces."""

from __future__ import annotations

import json
from pathlib import Path

from sentinelforge.config.loader import validate_project_path
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import PathSecurityError, TraceExportError
from sentinelforge.models.common import utc_now
from sentinelforge.models.trace import TraceTimeline
from sentinelforge.tracing.identifiers import generate_event_id

TRACE_EXPORT_SCHEMA_VERSION = "1.0"


class TraceExporter:
    """Build and write deterministic sanitized trace export JSON."""

    def build_payload(self, timeline: TraceTimeline) -> dict[str, object]:
        """Return the public JSON export payload."""
        return {
            "export_schema_version": TRACE_EXPORT_SCHEMA_VERSION,
            "generated_at": utc_now().isoformat().replace("+00:00", "Z"),
            "trace": timeline.trace.model_dump(mode="json"),
            "spans": [span.model_dump(mode="json") for span in timeline.spans],
            "events": [event.model_dump(mode="json") for event in timeline.events],
        }

    def write(
        self,
        *,
        timeline: TraceTimeline,
        output_path: Path,
        settings: SentinelForgeSettings,
        overwrite: bool = False,
    ) -> Path:
        """Atomically write trace JSON under reports/ or sandbox/."""
        resolved = validate_project_path(
            output_path,
            settings.project_root,
            purpose="trace export output",
            writable=True,
        )
        allowed_roots = (
            settings.paths.reports_dir.resolve(strict=False),
            settings.paths.sandbox_dir.resolve(strict=False),
        )
        if not any(_is_relative_to(resolved, root) for root in allowed_roots):
            msg = "Trace exports must be written under reports/ or sandbox/"
            raise PathSecurityError(msg)
        if resolved.exists() and not overwrite:
            msg = f"Trace export already exists: {resolved.name}"
            raise TraceExportError(msg)
        payload = self.build_payload(timeline)
        encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        temporary = resolved.with_name(f".{resolved.name}.{generate_event_id()}.tmp")
        try:
            temporary.write_text(encoded, encoding="utf-8")
            temporary.replace(resolved)
        except OSError as exc:
            msg = f"Could not write trace export: {resolved.name}"
            raise TraceExportError(msg) from exc
        return resolved


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
