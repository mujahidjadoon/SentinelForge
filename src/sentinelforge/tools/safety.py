"""Centralized deterministic gateway safety checks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sentinelforge.exceptions import (
    BinaryFileError,
    FileAccessDeniedError,
    FileTooLargeError,
    ToolSafetyViolationError,
    UnsupportedEncodingError,
)
from sentinelforge.tools.base import ToolExecutionContext
from sentinelforge.tools.models import FileReadArguments, ToolDefinition

SENSITIVE_PATH_PARTS = {".git", ".idea"}


@dataclass(frozen=True)
class SafeFile:
    """Resolved approved text file metadata."""

    path: Path
    relative_path: str
    size_bytes: int
    encoding: str
    max_bytes: int


def validate_gateway_tool_invariants(definition: ToolDefinition) -> None:
    """Enforce Phase 3 non-negotiable tool metadata requirements."""
    if not definition.enabled:
        msg = f"Tool is disabled: {definition.tool_name}"
        raise ToolSafetyViolationError(msg)
    if not definition.deterministic:
        msg = f"Tool must be deterministic: {definition.tool_name}"
        raise ToolSafetyViolationError(msg)
    if definition.requires_network:
        msg = f"Tool must not require network access: {definition.tool_name}"
        raise ToolSafetyViolationError(msg)


def resolve_safe_text_file(
    arguments: FileReadArguments,
    context: ToolExecutionContext,
) -> SafeFile:
    """Resolve and validate one approved local text file path."""
    allowed_encodings = {encoding.lower() for encoding in context.file_read.allowed_encodings}
    encoding = arguments.encoding.lower()
    if encoding not in allowed_encodings:
        msg = f"Unsupported encoding: {arguments.encoding}"
        raise UnsupportedEncodingError(msg)

    requested_limit = arguments.max_bytes or context.file_read.default_max_bytes
    max_bytes = min(requested_limit, context.file_read.maximum_max_bytes)
    raw_path = Path(arguments.path)
    if raw_path.is_absolute():
        msg = "Path must be relative"
        raise FileAccessDeniedError(msg)
    if any(part == ".." for part in raw_path.parts):
        msg = "Path is outside approved read roots"
        raise FileAccessDeniedError(msg)
    blocked_names = set(context.file_read.blocked_names)
    if any(part in SENSITIVE_PATH_PARTS or part in blocked_names for part in raw_path.parts):
        msg = "Path targets a blocked sensitive location"
        raise FileAccessDeniedError(msg)

    candidate = (context.project_root / raw_path).resolve(strict=False)
    allowed_roots = tuple(root.resolve(strict=False) for root in context.allowed_read_roots)
    if candidate == context.project_root:
        msg = "Project root is not an approved file read target"
        raise FileAccessDeniedError(msg)
    if not any(_is_relative_to(candidate, root) for root in allowed_roots):
        msg = "Path is outside approved read roots"
        raise FileAccessDeniedError(msg)
    if not candidate.exists():
        msg = f"File not found: {arguments.path}"
        raise FileAccessDeniedError(msg)
    resolved = candidate.resolve(strict=True)
    if not any(_is_relative_to(resolved, root) for root in allowed_roots):
        msg = "Path is outside approved read roots"
        raise FileAccessDeniedError(msg)
    if not resolved.is_file():
        msg = "Path must resolve to a regular file"
        raise FileAccessDeniedError(msg)

    size_bytes = resolved.stat().st_size
    if size_bytes > max_bytes:
        msg = f"File exceeds maximum size of {max_bytes} bytes"
        raise FileTooLargeError(msg)

    return SafeFile(
        path=resolved,
        relative_path=_safe_relative_path(resolved, context.project_root),
        size_bytes=size_bytes,
        encoding=encoding,
        max_bytes=max_bytes,
    )


def read_text_checked(safe_file: SafeFile) -> str:
    """Read a prevalidated file and reject likely binary content."""
    data = safe_file.path.read_bytes()
    if len(data) > safe_file.max_bytes:
        msg = f"File exceeds maximum size of {safe_file.max_bytes} bytes"
        raise FileTooLargeError(msg)
    if b"\x00" in data:
        msg = "Binary files are not supported"
        raise BinaryFileError(msg)
    try:
        decoded = data.decode(safe_file.encoding)
    except UnicodeDecodeError as exc:
        msg = f"File is not valid text for encoding: {safe_file.encoding}"
        raise BinaryFileError(msg) from exc
    return decoded.replace("\r\n", "\n").replace("\r", "\n")


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _safe_relative_path(path: Path, project_root: Path) -> str:
    try:
        return str(path.relative_to(project_root))
    except ValueError:
        return path.name
