"""Task-definition persistence with conflict detection."""

from __future__ import annotations

import sqlite3
from typing import cast

from sentinelforge.exceptions import RunPersistenceError, TaskConflictError
from sentinelforge.models.json import json_dumps_canonical
from sentinelforge.models.task import AgentTask
from sentinelforge.storage.database import utc_iso_now


class TaskRepository:
    """Persist immutable task definitions safely."""

    def insert_or_reuse(self, connection: sqlite3.Connection, task: AgentTask) -> None:
        """Insert a task, reuse identical content, or reject content conflicts."""
        existing = self.get_task_row(connection, task.task_id)
        serialized = self._serialize_task(task)
        if existing is not None:
            if self._row_matches_task(existing, serialized):
                return
            msg = (
                f"Task ID conflict for {task.task_id}: existing task content differs "
                "from submitted task."
            )
            raise TaskConflictError(msg)

        try:
            connection.execute(
                """
                INSERT INTO agent_tasks (
                    task_id, name, description, agent_id, input_json,
                    expected_output_json, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.name,
                    task.description,
                    task.agent_id,
                    serialized["input_json"],
                    serialized["expected_output_json"],
                    serialized["metadata_json"],
                    task.created_at.isoformat().replace("+00:00", "Z"),
                    utc_iso_now(),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist task definition: {task.task_id}"
            raise RunPersistenceError(msg) from exc

    @staticmethod
    def get_task_row(connection: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
        """Return a stored task row by ID."""
        try:
            row = connection.execute(
                """
                SELECT task_id, name, description, agent_id, input_json,
                       expected_output_json, metadata_json, created_at
                FROM agent_tasks
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            return cast(sqlite3.Row | None, row)
        except sqlite3.Error as exc:
            msg = f"Could not read task definition: {task_id}"
            raise RunPersistenceError(msg) from exc

    @staticmethod
    def _serialize_task(task: AgentTask) -> dict[str, str | None]:
        return {
            "name": task.name,
            "description": task.description,
            "agent_id": task.agent_id,
            "input_json": json_dumps_canonical(task.input),
            "expected_output_json": (
                None if task.expected_output is None else json_dumps_canonical(task.expected_output)
            ),
            "metadata_json": json_dumps_canonical(task.metadata),
            "created_at": task.created_at.isoformat().replace("+00:00", "Z"),
        }

    @staticmethod
    def _row_matches_task(row: sqlite3.Row, serialized: dict[str, str | None]) -> bool:
        return bool(
            row["name"] == serialized["name"]
            and row["description"] == serialized["description"]
            and row["agent_id"] == serialized["agent_id"]
            and row["input_json"] == serialized["input_json"]
            and row["expected_output_json"] == serialized["expected_output_json"]
            and row["metadata_json"] == serialized["metadata_json"]
            and row["created_at"] == serialized["created_at"]
        )
