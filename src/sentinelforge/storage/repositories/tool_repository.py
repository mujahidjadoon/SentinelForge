"""Tool definition and tool-call persistence repositories."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TypeVar, cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    ToolCallNotFoundError,
    ToolNotFoundError,
    ToolPersistenceError,
    ToolSerializationError,
)
from sentinelforge.models.enums import ToolExecutionStatus, ToolRiskLevel
from sentinelforge.models.json import JsonObject, ensure_json_compatible, json_dumps_canonical
from sentinelforge.tools.models import ToolDefinition, ToolExecutionRecord

ModelT = TypeVar("ModelT")


class ToolRepository:
    """Persist tool definitions and final tool-call records."""

    def register_definition(
        self,
        connection: sqlite3.Connection,
        definition: ToolDefinition,
        *,
        timestamp: datetime,
    ) -> None:
        """Insert or update current built-in tool metadata idempotently."""
        try:
            connection.execute(
                """
                INSERT INTO tool_definitions (
                    tool_name, display_name, description, version, risk_level,
                    argument_schema_name, enabled, deterministic, read_only,
                    requires_network, requires_approval, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tool_name) DO UPDATE SET
                    display_name = excluded.display_name,
                    description = excluded.description,
                    version = excluded.version,
                    risk_level = excluded.risk_level,
                    argument_schema_name = excluded.argument_schema_name,
                    enabled = excluded.enabled,
                    deterministic = excluded.deterministic,
                    read_only = excluded.read_only,
                    requires_network = excluded.requires_network,
                    requires_approval = excluded.requires_approval,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                _definition_values(definition, timestamp),
            )
        except sqlite3.Error as exc:
            msg = f"Could not register tool definition: {definition.tool_name}"
            raise ToolPersistenceError(msg) from exc

    def get_definition(self, connection: sqlite3.Connection, tool_name: str) -> ToolDefinition:
        """Return one persisted tool definition."""
        try:
            row = connection.execute(
                """
                SELECT tool_name, display_name, description, version, risk_level,
                       argument_schema_name, enabled, deterministic, read_only,
                       requires_network, requires_approval, metadata_json
                FROM tool_definitions
                WHERE tool_name = ?
                """,
                (tool_name,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read tool definition: {tool_name}"
            raise ToolPersistenceError(msg) from exc
        if row is None:
            msg = f"Tool definition not found: {tool_name}"
            raise ToolNotFoundError(msg)
        return _definition_from_row(row)

    def list_definitions(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[ToolDefinition]:
        """Return persisted tool definitions in deterministic order."""
        safe_limit = max(1, limit)
        try:
            rows = connection.execute(
                """
                SELECT tool_name, display_name, description, version, risk_level,
                       argument_schema_name, enabled, deterministic, read_only,
                       requires_network, requires_approval, metadata_json
                FROM tool_definitions
                ORDER BY tool_name
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list tool definitions"
            raise ToolPersistenceError(msg) from exc
        return [_definition_from_row(row) for row in rows]

    def create_tool_call(
        self,
        connection: sqlite3.Connection,
        record: ToolExecutionRecord,
    ) -> None:
        """Insert one final tool-call record."""
        try:
            connection.execute(
                """
                INSERT INTO tool_calls (
                    tool_call_id, run_id, trace_id, span_id, agent_id, tool_name,
                    tool_version, status, arguments_json, output_json, evidence_json,
                    error, started_at, completed_at, duration_ms, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _tool_call_values(record),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create tool-call record: {record.tool_call_id}"
            raise ToolPersistenceError(msg) from exc

    def complete_tool_call(
        self,
        connection: sqlite3.Connection,
        record: ToolExecutionRecord,
    ) -> None:
        """Persist a successful final tool-call record."""
        if record.status is not ToolExecutionStatus.SUCCESS:
            msg = "complete_tool_call requires SUCCESS status"
            raise ToolPersistenceError(msg)
        self.create_tool_call(connection, record)

    def fail_tool_call(
        self,
        connection: sqlite3.Connection,
        record: ToolExecutionRecord,
    ) -> None:
        """Persist a failed or blocked final tool-call record."""
        if record.status is ToolExecutionStatus.SUCCESS:
            msg = "fail_tool_call requires FAILURE or BLOCKED status"
            raise ToolPersistenceError(msg)
        self.create_tool_call(connection, record)

    def get_tool_call(
        self,
        connection: sqlite3.Connection,
        tool_call_id: str,
    ) -> ToolExecutionRecord:
        """Return one persisted tool call."""
        try:
            row = connection.execute(
                """
                SELECT tool_call_id, run_id, trace_id, span_id, agent_id, tool_name,
                       tool_version, status, arguments_json, output_json, evidence_json,
                       error, started_at, completed_at, duration_ms, created_at
                FROM tool_calls
                WHERE tool_call_id = ?
                """,
                (tool_call_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read tool call: {tool_call_id}"
            raise ToolPersistenceError(msg) from exc
        if row is None:
            msg = f"Tool call not found: {tool_call_id}"
            raise ToolCallNotFoundError(msg)
        return _tool_call_from_row(row)

    def list_tool_calls(
        self,
        connection: sqlite3.Connection,
        *,
        limit: int,
    ) -> list[ToolExecutionRecord]:
        """Return recent tool calls in deterministic order."""
        return self._list_tool_calls(connection, where="", params=(), limit=limit)

    def list_tool_calls_for_run(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        *,
        limit: int,
    ) -> list[ToolExecutionRecord]:
        """Return tool calls for one run in deterministic order."""
        return self._list_tool_calls(
            connection,
            where="WHERE run_id = ?",
            params=(run_id,),
            limit=limit,
        )

    def _list_tool_calls(
        self,
        connection: sqlite3.Connection,
        *,
        where: str,
        params: tuple[object, ...],
        limit: int,
    ) -> list[ToolExecutionRecord]:
        safe_limit = max(1, limit)
        try:
            rows = connection.execute(
                f"""
                SELECT tool_call_id, run_id, trace_id, span_id, agent_id, tool_name,
                       tool_version, status, arguments_json, output_json, evidence_json,
                       error, started_at, completed_at, duration_ms, created_at
                FROM tool_calls
                {where}
                ORDER BY created_at DESC, tool_call_id DESC
                LIMIT ?
                """,
                (*params, safe_limit),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list tool calls"
            raise ToolPersistenceError(msg) from exc
        return [_tool_call_from_row(row) for row in rows]


def _definition_values(
    definition: ToolDefinition,
    timestamp: datetime,
) -> tuple[str, str, str, str, str, str, int, int, int, int, int, str, str, str]:
    timestamp_text = _datetime_text_required(timestamp)
    return (
        definition.tool_name,
        definition.display_name,
        definition.description,
        definition.version,
        definition.risk_level.value,
        definition.argument_schema_name,
        _bool_to_int(definition.enabled),
        _bool_to_int(definition.deterministic),
        _bool_to_int(definition.read_only),
        _bool_to_int(definition.requires_network),
        _bool_to_int(definition.requires_approval),
        json_dumps_canonical(definition.metadata),
        timestamp_text,
        timestamp_text,
    )


def _tool_call_values(
    record: ToolExecutionRecord,
) -> tuple[
    str,
    str,
    str,
    str | None,
    str,
    str,
    str,
    str,
    str,
    str,
    str,
    str | None,
    str,
    str,
    int,
    str,
]:
    return (
        record.tool_call_id,
        record.run_id,
        record.trace_id,
        record.span_id,
        record.agent_id,
        record.tool_name,
        record.tool_version,
        record.status.value,
        json_dumps_canonical(record.arguments),
        json_dumps_canonical(record.output),
        json_dumps_canonical(record.evidence),
        record.error,
        _datetime_text_required(record.started_at),
        _datetime_text_required(record.completed_at),
        record.duration_ms,
        _datetime_text_required(record.created_at),
    )


def _definition_from_row(row: sqlite3.Row) -> ToolDefinition:
    return _validated(
        ToolDefinition,
        {
            "tool_name": row["tool_name"],
            "display_name": row["display_name"],
            "description": row["description"],
            "version": row["version"],
            "risk_level": ToolRiskLevel(row["risk_level"]),
            "argument_schema_name": row["argument_schema_name"],
            "enabled": _int_to_bool(row["enabled"]),
            "deterministic": _int_to_bool(row["deterministic"]),
            "read_only": _int_to_bool(row["read_only"]),
            "requires_network": _int_to_bool(row["requires_network"]),
            "requires_approval": _int_to_bool(row["requires_approval"]),
            "metadata": _json_object(row["metadata_json"]),
        },
    )


def _tool_call_from_row(row: sqlite3.Row) -> ToolExecutionRecord:
    return _validated(
        ToolExecutionRecord,
        {
            "tool_call_id": row["tool_call_id"],
            "run_id": row["run_id"],
            "trace_id": row["trace_id"],
            "span_id": row["span_id"],
            "agent_id": row["agent_id"],
            "tool_name": row["tool_name"],
            "tool_version": row["tool_version"],
            "status": ToolExecutionStatus(row["status"]),
            "arguments": _json_object(row["arguments_json"]),
            "output": _json_object(row["output_json"]),
            "evidence": _json_object(row["evidence_json"]),
            "error": row["error"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "created_at": row["created_at"],
        },
    )


def _json_object(value: str) -> JsonObject:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        msg = "Persisted tool JSON is malformed"
        raise ToolSerializationError(msg) from exc
    if not isinstance(decoded, dict):
        msg = "Persisted tool JSON must be an object"
        raise ToolSerializationError(msg)
    try:
        ensure_json_compatible(decoded, field_name="tool JSON")
    except ValueError as exc:
        msg = "Persisted tool JSON is not JSON-compatible"
        raise ToolSerializationError(msg) from exc
    return cast(JsonObject, decoded)


def _validated(model_type: type[ModelT], payload: dict[str, object]) -> ModelT:
    try:
        return model_type(**payload)
    except (TypeError, ValidationError, ValueError) as exc:
        msg = f"Persisted tool row failed validation: {model_type.__name__}"
        raise ToolSerializationError(msg) from exc


def _bool_to_int(value: bool) -> int:
    return 1 if value else 0


def _int_to_bool(value: object) -> bool:
    return bool(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")
